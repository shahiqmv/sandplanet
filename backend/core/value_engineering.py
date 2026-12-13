"""Value engineering on an offer (owner 2026-12-03).

A client comes back on an issued offer asking for a cheaper one. The work is
a ROUND: it opens the next revision on the same bill and carries a register
of options — VE-01, VE-02… — each a change to named bill lines, with the
saving it gives the client, what the client gives up for it, and where the
new figure comes from.

    PROPOSAL   the revision the round opened. Options the QS marks INCLUDED
               are written on the bill and are in this revision's price; the
               others are offered for the client's CHOICE, each with its
               saving. It walks the gate — QS, Director, signatory — and goes
               out as a value engineering proposal.
    DECISIONS  the proposal is with the client. Their answer is recorded
               option by option, with their letter.
    FINAL      the accepted options are written on the bill and one more
               revision goes through the gate: original, less what was
               included, less what was accepted, is the final offer.

Where every option is included there is nothing to choose, and the proposal
is the final offer.

The rule the whole thing rests on: the live bill always reads as the offer
the client came back on, with the options in force written over their lines.
An option is put on and taken off the bill by `sync_bill` and by nothing
else, and each line keeps how it read before (`was`), so taking one off puts
the line back exactly. What the client is shown is rates and amounts. Cost
and margin are worked beside them for the house and never print.
"""
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Max, Q

from . import tenders as svc
from .audit import audit
from .models import (TenderFlag, TenderIssue, TenderQuote, TenderVeLine,
                     TenderVeOption, TenderVeRound)

Q3 = Decimal("0.001")
CENT = Decimal("0.01")
ZERO = Decimal("0")

TEXT = ("description", "unit", "price_note")
NUM = ("qty", "rate_supply", "rate_install", "unit_cost", "markup_percent",
       "labour_cost", "labour_markup_percent")
# cost, rate and markup of each leg of a line
LEGS = (("unit_cost", "rate_supply", "markup_percent"),
        ("labour_cost", "rate_install", "labour_markup_percent"))
NOTES = {"BY_CLIENT": "By client", "INCLUDED": "Included", "NA": "N/A",
         "EXCLUDED": "Excluded"}
Live, Dropped = TenderVeOption.Status.LIVE, TenderVeOption.Status.DROPPED
Included, Choice = TenderVeOption.Mode.INCLUDED, TenderVeOption.Mode.CHOICE
Pending = TenderVeOption.Decision.PENDING
Accepted = TenderVeOption.Decision.ACCEPTED
Declined = TenderVeOption.Decision.DECLINED


# ---- plain values --------------------------------------------------------

def _dec(v):
    if v is None or v == "":
        return None
    try:
        d = Decimal(str(v).replace(",", "").strip())
    except Exception:
        return None
    return d if d.is_finite() else None


def _s(v):
    return None if v is None else str(v)


def _read(it):
    """A bill line as the option keeps it: text and figures, as text."""
    out = {k: getattr(it, k) or "" for k in TEXT}
    out.update({k: _s(getattr(it, k)) for k in NUM})
    out["ve_note"] = it.ve_note or ""
    return out


def _amount(vals, rate=None):
    """What the line comes to. With `rate` (an MVR offer priced in USD) it is
    the rufiyaa amount as the offer prints it — each leg converted and
    rounded, then multiplied — otherwise the bill's own."""
    if vals.get("price_note"):
        return ZERO
    q = _dec(vals.get("qty")) or ZERO
    rs, ri = _dec(vals.get("rate_supply")), _dec(vals.get("rate_install"))
    if rate is None:
        return q * ((rs or ZERO) + (ri or ZERO))
    return q * (svc.to_mvr(rs, rate) + svc.to_mvr(ri, rate))


def _rate(vals, rate=None):
    rs, ri = _dec(vals.get("rate_supply")), _dec(vals.get("rate_install"))
    if rs is None and ri is None:
        return None
    if rate is None:
        return (rs or ZERO) + (ri or ZERO)
    return svc.to_mvr(rs, rate) + svc.to_mvr(ri, rate)


def _cost(vals):
    """qty × (material cost + labour cost), or None where no cost is worked."""
    uc, lc = _dec(vals.get("unit_cost")), _dec(vals.get("labour_cost"))
    if uc is None and lc is None:
        return None
    return (_dec(vals.get("qty")) or ZERO) * ((uc or ZERO) + (lc or ZERO))


def _same(a, b):
    for k in TEXT:
        if (a.get(k) or "") != (b.get(k) or ""):
            return False
    return all(_dec(a.get(k)) == _dec(b.get(k)) for k in NUM)


def _proposed(was, d):
    """How the option would have the line read, from what was typed.

    A saving keeps the line's markup: where a new cost is given and no rate,
    the rate is the new cost at the markup the line already carries (owner
    2026-12-03). A rate typed outright is taken as typed, and the markup is
    then whatever that makes it. Returns (values, error)."""
    now = {k: was.get(k) for k in TEXT + NUM}
    for k in ("description", "unit"):
        v = d.get(k)
        if v is not None and str(v).strip():
            now[k] = str(v).strip()
    if d.get("qty") not in (None, ""):
        q = _dec(d.get("qty"))
        if q is None or q < 0:
            return None, "the quantity must be a number, zero or more"
        now["qty"] = _s(q.quantize(Q3, ROUND_HALF_UP))
    note = str(d.get("price_note") or "").strip().upper()
    if note:
        if note not in NOTES:
            return None, "a line is taken out as Excluded or By client"
        # Out of our price: said in the money column, with no rate.
        now.update({"price_note": note, "rate_supply": None,
                    "rate_install": None, "unit_cost": None,
                    "markup_percent": None, "labour_cost": None,
                    "labour_markup_percent": None})
        return now, None
    for cost_k, rate_k, m_k in LEGS:
        was_cost, was_rate = _dec(was.get(cost_k)), _dec(was.get(rate_k))
        was_m = _dec(was.get(m_k))
        cost = was_cost
        if d.get(cost_k) not in (None, ""):
            cost = _dec(d.get(cost_k))
            if cost is None or cost < 0:
                return None, "a cost must be a number, zero or more"
            cost = cost.quantize(Q3, ROUND_HALF_UP)
        rate = was_rate
        if d.get(rate_k) not in (None, ""):
            rate = _dec(d.get(rate_k))
            if rate is None or rate < 0:
                return None, "a rate must be a number, zero or more"
            rate = rate.quantize(Q3, ROUND_HALF_UP)
        elif cost is not None and cost != was_cost:
            if was_m is not None:
                rate = (cost * (1 + was_m / 100)).quantize(Q3, ROUND_HALF_UP)
            elif was_cost and was_rate is not None:
                # costed with no markup on record: keep the same proportion
                rate = (cost * was_rate / was_cost).quantize(Q3,
                                                              ROUND_HALF_UP)
        markup = was_m
        if cost and rate is not None and (cost != was_cost
                                          or rate != was_rate):
            markup = ((rate / cost - 1) * 100).quantize(CENT, ROUND_HALF_UP)
            if abs(markup) >= 100000:
                markup = None
        now[cost_k], now[rate_k], now[m_k] = _s(cost), _s(rate), _s(markup)
    priced = (now["rate_supply"] is not None
              or now["rate_install"] is not None)
    now["price_note"] = "" if priced else (was.get("price_note") or "")
    return now, None


# ---- where a round stands -------------------------------------------------

def rounds(t):
    return list(t.ve_rounds.select_related(
        "revision", "final_revision", "base__revision").order_by("id"))


def round_of(rev):
    """(round, "PROPOSAL" | "FINAL") for a revision a round owns, else
    (None, None)."""
    if rev is None:
        return None, None
    r = TenderVeRound.objects.filter(revision=rev).first()
    if r is not None:
        return r, "PROPOSAL"
    r = TenderVeRound.objects.filter(final_revision=rev).first()
    return (r, "FINAL") if r is not None else (None, None)


def phase(r):
    if r.final_revision_id:
        return "CLOSED" if r.final_revision.issued_at else "FINAL"
    return "DECISIONS" if r.revision.issued_at else "PROPOSAL"


def editable(r):
    """The options can be worked: the proposal is the revision being priced."""
    doc = r.tender.document
    return (phase(r) == "PROPOSAL" and doc.status == "DRAFT"
            and doc.current_revision_id == r.revision_id)


def decidable(r):
    """The client's answer can be recorded: the proposal is with them, or the
    final revision is still being put together."""
    doc = r.tender.document
    p = phase(r)
    if p == "DECISIONS":
        return (doc.status == "ISSUED"
                and doc.current_revision_id == r.revision_id)
    return (p == "FINAL" and doc.status == "DRAFT"
            and doc.current_revision_id == r.final_revision_id)


def live_options(r):
    return [o for o in r.options.all() if o.status == Live]


def _in_force(o, r):
    """Whether the option's lines belong on the bill now."""
    if o.status != Live:
        return False
    if o.mode == Included:
        return True
    return o.decision == Accepted and r.final_revision_id is not None


# ---- the bill -------------------------------------------------------------

def _write(o, line, vals, note):
    it = line.item
    if it is None:
        return
    for k in TEXT:
        setattr(it, k, vals.get(k) or "")
    for k in NUM:
        setattr(it, k, _dec(vals.get(k)))
    it.ve_note = note
    it.save(update_fields=list(TEXT + NUM) + ["ve_note"])


def _apply(o):
    note = f"{o.label} · {o.title}"[:255]
    for line in o.lines.select_related("item"):
        _write(o, line, line.now, note)
    o.applied = True
    o.save(update_fields=["applied"])


def _unapply(o):
    for line in o.lines.select_related("item"):
        _write(o, line, line.was, line.was.get("ve_note") or "")
    o.applied = False
    o.save(update_fields=["applied"])


def sync_bill(r):
    """Put on the bill the options that are in force and take off the ones
    that are not. The only place an option touches the bill."""
    changed = False
    for o in r.options.all():
        want = _in_force(o, r)
        if want and not o.applied:
            _apply(o)
            changed = True
        elif o.applied and not want:
            _unapply(o)
            changed = True
    if changed:
        boq = svc.boq_for(r.tender)
        # an alternative with a labour rate on a bill that had none
        if boq is not None and not boq.split_rates and boq.items.filter(
                rate_install__gt=0).exists():
            boq.split_rates = True
            boq.save(update_fields=["split_rates"])
    return changed


def recompute(o):
    """The option's saving from its lines: to the client in the offer's
    currency, and the house's side in the bill's."""
    rate = svc.offer_rate(o.round.tender)
    saving = priced = ZERO
    cost, any_cost = ZERO, False
    for line in o.lines.all():
        saving += _amount(line.was, rate) - _amount(line.now, rate)
        priced += _amount(line.was) - _amount(line.now)
        a, b = _cost(line.was), _cost(line.now)
        if a is not None or b is not None:
            any_cost = True
            cost += (a or ZERO) - (b or ZERO)
    o.saving = saving.quantize(CENT, ROUND_HALF_UP)
    o.priced_saving = priced.quantize(Q3, ROUND_HALF_UP)
    o.cost_saving = cost.quantize(Q3, ROUND_HALF_UP) if any_cost else None
    o.save(update_fields=["saving", "priced_saving", "cost_saving"])


# ---- opening a round ------------------------------------------------------

def can_open(t):
    """None if a round can be opened now, else why not."""
    doc = t.document
    if doc.status != "ISSUED":
        if doc.status in svc.WORKING_STATUSES:
            return ("A value-engineered price is a further price on an offer "
                    "the client already has. Issue this revision first.")
        return "This tender is closed."
    if svc.boq_for(t) is None:
        return ("This tender has no bill in Planet. Capture the bill under "
                "Bill of quantities first — the options change its lines.")
    for r in rounds(t):
        if phase(r) == "DECISIONS" and decidable(r) and any(
                o.mode == Choice and o.decision == Pending
                for o in live_options(r)):
            return (f"Round {r.number} is still waiting on the client's "
                    "answer. Record what they accepted and declined first.")
    return None


@transaction.atomic
def open_round(t, data, actor):
    msg = can_open(t)
    if msg:
        return None, msg
    cur = t.document.current_revision
    target = _dec(data.get("target_saving"))
    if target is not None and target < 0:
        return None, "The saving asked for cannot be negative."
    note = (data.get("note") or "").strip()
    rev, msg = svc.add_revision(
        t, {"note": ("Value engineering" + (f" — {note}" if note else ""))
            [:300]}, actor)
    if msg:
        return None, msg
    base = TenderIssue.objects.filter(revision=cur).first()
    if base is None:                       # add_revision keeps it; be sure
        return None, "The offer the client came back on was not kept."
    n = (t.ve_rounds.aggregate(m=Max("number"))["m"] or 0) + 1
    r = TenderVeRound.objects.create(
        tender=t, number=n, base=base, revision=rev,
        requested_on=data.get("requested_on") or None,
        client_ref=(data.get("client_ref") or "").strip()[:120],
        target_saving=target, note=note,
        conditions=(data.get("conditions") or DEFAULT_CONDITIONS).strip(),
        created_by=actor)
    audit("tender", t.id, "TENDER_VE_OPENED", actor=actor,
          detail={"ref": t.document.ref, "round": n,
                  "on": cur.rev_label, "rev": rev.rev_label})
    return r, None


DEFAULT_CONDITIONS = (
    "Each option is offered on the description and the quantities given "
    "against it, and may be accepted by itself unless it says otherwise.\n"
    "An alternative material or system is subject to the Engineer's approval "
    "of its submittal before it is ordered.\n"
    "All other rates, terms and conditions of the offer are unchanged.")


def _round(t, round_id):
    return t.ve_rounds.select_related(
        "revision", "final_revision", "base__revision").filter(
        pk=round_id).first()


def save_round(t, round_id, data, actor):
    r = _round(t, round_id)
    if r is None:
        return "That round is not on this tender."
    if not editable(r):
        return ("The round's details are fixed once the proposal has gone "
                "for approval.")
    if "target_saving" in data:
        target = _dec(data.get("target_saving"))
        if target is not None and target < 0:
            return "The saving asked for cannot be negative."
        r.target_saving = target
    if "requested_on" in data:
        r.requested_on = data.get("requested_on") or None
    for k, n in (("client_ref", 120), ("note", 4000), ("conditions", 6000)):
        if k in data:
            setattr(r, k, str(data.get(k) or "").strip()[:n])
    r.save()
    audit("tender", t.id, "TENDER_VE_ROUND_EDITED", actor=actor,
          detail={"ref": t.document.ref, "round": r.number})
    return None


# ---- the options ----------------------------------------------------------

def _option(r, option_id):
    return r.options.filter(pk=option_id).first()


def _taken(r, but=None):
    """{bill line id: the live option of this round that changes it}."""
    out = {}
    for o in r.options.all():
        if o.status != Live or (but is not None and o.id == but.id):
            continue
        for line in o.lines.all():
            if line.item_id:
                out[line.item_id] = o
    return out


def _set_lines(o, r, rows):
    """Replace the option's lines. Its lines are off the bill while this
    runs, so each line is read as it stood before the option."""
    boq = svc.boq_for(r.tender)
    if boq is None:
        return "This tender has no bill to change."
    items = {i.id: i for i in boq.items.all()}
    taken = _taken(r, but=o)
    fresh, seen = [], set()
    for n, row in enumerate(rows or []):
        try:
            it = items.get(int(row.get("item_id")))
        except (TypeError, ValueError):
            it = None
        if it is None:
            return "One of the lines is not on this tender's bill."
        name = it.item_code or (it.description or "")[:40]
        if it.is_heading or it.is_discount:
            return f"{name} is a heading or a discount, not a priced line."
        if it.id in seen:
            return f"{name} is on this option twice."
        seen.add(it.id)
        if it.id in taken:
            return (f"{name} is already changed by {taken[it.id].label}. A "
                    "line sits under one option at a time.")
        was = _read(it)
        now, why = _proposed(was, row.get("now") or row)
        if why:
            return f"{name}: {why}."
        if _same(was, now):
            return (f"{name}: the option changes nothing on this line. "
                    "Change its quantity, cost, rate or description, or take "
                    "the line off the option.")
        fresh.append(TenderVeLine(
            option=o, item=it, sort_order=n, item_code=it.item_code,
            section=it.section, was=was, now=now))
    o.lines.all().delete()
    TenderVeLine.objects.bulk_create(fresh)
    return None


@transaction.atomic
def save_option(t, round_id, option_id, data, actor):
    """Add an option or change one. Returns (option, error)."""
    r = _round(t, round_id)
    if r is None:
        return None, "That round is not on this tender."
    if not editable(r):
        return None, ("The options are fixed once the proposal has gone for "
                      "approval. If it comes back for rework they open again.")
    o = _option(r, option_id) if option_id else None
    if option_id and o is None:
        return None, "That option is not in this round."
    if o is not None and o.status != Live:
        return None, "A dropped option is put back before it is changed."
    title = str(data.get("title") if "title" in data
                else (o.title if o else "")).strip()[:200]
    if not title:
        return None, "Give the option a title — it prints on the proposal."
    kinds = {k for k, _ in TenderVeOption.Kind.choices}
    kind = data.get("kind") or (o.kind if o else TenderVeOption.Kind.MATERIAL)
    if kind not in kinds:
        return None, "Unknown kind of option."
    mode = data.get("mode") or (o.mode if o else Choice)
    if mode not in (Included, Choice):
        return None, "An option is included in the price or left to choose."
    created = o is None
    if created:
        n = (TenderVeOption.objects.filter(round__tender=t)
             .aggregate(m=Max("number"))["m"] or 0) + 1
        o = TenderVeOption(round=r, number=n, created_by=actor)
        if data.get("flag_id"):
            o.flag = TenderFlag.objects.filter(
                tender=t, pk=data.get("flag_id")).first()
    elif o.applied:
        # off the bill while it is changed; sync_bill puts it back as it
        # now reads
        _unapply(o)
    o.title, o.kind, o.mode = title, kind, mode
    for k in ("description", "implication", "evidence"):
        if k in data:
            setattr(o, k, str(data.get(k) or "").strip())
    if "quote_id" in data:
        o.quote = (TenderQuote.objects.filter(
            tender=t, pk=data.get("quote_id")).first()
            if data.get("quote_id") else None)
    o.save()
    if "lines" in data:
        msg = _set_lines(o, r, data.get("lines"))
        if msg:
            transaction.set_rollback(True)
            return None, msg
    recompute(o)
    sync_bill(r)
    audit("tender", t.id,
          "TENDER_VE_OPTION_ADDED" if created else "TENDER_VE_OPTION_EDITED",
          actor=actor, detail={"ref": t.document.ref, "option": o.label,
                               "mode": o.mode, "lines": o.lines.count()})
    return o, None


@transaction.atomic
def drop_option(t, round_id, option_id, data, actor):
    r = _round(t, round_id)
    o = _option(r, option_id) if r is not None else None
    if o is None:
        return "That option is not on this tender."
    if not editable(r):
        return ("An option that has gone for approval or to the client "
                "stays on the record. The client declines it instead.")
    reason = (data.get("reason") or "").strip()
    if not reason:
        return "Say why it is dropped — the reason stays with the option."
    if o.applied:
        _unapply(o)
    o.status, o.drop_reason = Dropped, reason
    o.save(update_fields=["status", "drop_reason"])
    sync_bill(r)
    audit("tender", t.id, "TENDER_VE_OPTION_DROPPED", actor=actor,
          detail={"ref": t.document.ref, "option": o.label})
    return None


@transaction.atomic
def restore_option(t, round_id, option_id, actor):
    r = _round(t, round_id)
    o = _option(r, option_id) if r is not None else None
    if o is None:
        return "That option is not on this tender."
    if not editable(r):
        return "The options are fixed once the proposal has gone up."
    if o.status == Live:
        return None
    taken = _taken(r, but=o)
    for line in o.lines.all():
        if line.item_id in taken:
            return (f"{line.item_code or 'A line'} is now changed by "
                    f"{taken[line.item_id].label}. Take it off one of them.")
    o.status, o.drop_reason = Live, ""
    o.save(update_fields=["status", "drop_reason"])
    sync_bill(r)
    audit("tender", t.id, "TENDER_VE_OPTION_RESTORED", actor=actor,
          detail={"ref": t.document.ref, "option": o.label})
    return None


# ---- the client's answer --------------------------------------------------

@transaction.atomic
def decide(t, round_id, option_id, data, actor):
    from django.utils import timezone
    r = _round(t, round_id)
    o = _option(r, option_id) if r is not None else None
    if o is None:
        return "That option is not on this tender."
    if not decidable(r):
        if phase(r) == "PROPOSAL":
            return ("The proposal has not gone to the client yet — there is "
                    "no answer to record.")
        return ("The client's answers are fixed once the final offer has "
                "gone for approval.")
    if o.status != Live:
        return "A dropped option was never offered."
    if o.mode != Choice:
        return (f"{o.label} was included in the price the client was sent, "
                "not offered for choice.")
    decision = (data.get("decision") or "").upper()
    if decision not in (Accepted, Declined, Pending):
        return "The client accepts an option or declines it."
    o.decision = decision
    o.decision_note = (data.get("note") or "").strip()
    if decision == Pending:
        o.decided_on, o.decided_by = None, None
    else:
        o.decided_on = (data.get("decided_on") or r.decision_date
                        or timezone.localdate())
        o.decided_by = actor
    o.save(update_fields=["decision", "decision_note", "decided_on",
                          "decided_by"])
    sync_bill(r)            # only moves the bill once the final is open
    audit("tender", t.id, "TENDER_VE_DECIDED", actor=actor,
          detail={"ref": t.document.ref, "option": o.label,
                  "decision": decision})
    return None


def record_answer(t, round_id, data, upload, actor):
    """The client's letter: its reference, its date and the file."""
    r = _round(t, round_id)
    if r is None:
        return "That round is not on this tender."
    if phase(r) == "PROPOSAL":
        return "The proposal has not gone to the client yet."
    if "decision_ref" in data:
        r.decision_ref = str(data.get("decision_ref") or "").strip()[:120]
    if "decision_date" in data:
        r.decision_date = data.get("decision_date") or None
    if upload is not None:
        if upload.size > 25 * 1024 * 1024:
            return "That file is over 25 MB."
        r.client_letter_name = (upload.name or "letter")[:200]
        r.client_letter.save(upload.name or "letter", upload, save=False)
    r.save()
    audit("tender", t.id, "TENDER_VE_ANSWER_RECORDED", actor=actor,
          detail={"ref": t.document.ref, "round": r.number,
                  "letter": bool(upload)})
    return None


@transaction.atomic
def open_final(t, round_id, actor):
    """The client has answered: open the final revision with what they
    accepted written on the bill."""
    r = _round(t, round_id)
    if r is None:
        return None, "That round is not on this tender."
    if phase(r) != "DECISIONS":
        return None, ("The final offer is opened once the proposal has gone "
                      "to the client and they have answered.")
    if not decidable(r):
        return None, ("A further revision was opened on this tender outside "
                      "the round.")
    choice = [o for o in live_options(r) if o.mode == Choice]
    waiting = [o.label for o in choice if o.decision == Pending]
    if waiting:
        return None, (", ".join(waiting) + (" is" if len(waiting) == 1
                                            else " are")
                      + " still waiting on the client's answer.")
    taken = [o for o in choice if o.decision == Accepted]
    if not taken:
        return None, (
            "The client took up none of the options offered for choice, so "
            f"{r.revision.rev_label} stands as the offer and there is no "
            "further price to issue.")
    rev, msg = svc.add_revision(
        t, {"note": ("Final offer after value engineering — "
                     + ", ".join(o.label for o in taken) + " accepted")[:300]},
        actor)
    if msg:
        return None, msg
    r.final_revision = rev
    r.save(update_fields=["final_revision"])
    sync_bill(r)
    audit("tender", t.id, "TENDER_VE_FINAL_OPENED", actor=actor,
          detail={"ref": t.document.ref, "round": r.number,
                  "rev": rev.rev_label,
                  "accepted": [o.label for o in taken]})
    return rev, None


# ---- the gate -------------------------------------------------------------

def _problems(o, r):
    """What is missing on an option before it can go to the approvers."""
    out = []
    lines = list(o.lines.all())
    if not lines:
        out.append("no bill line is changed by it")
    if any(line.item_id is None for line in lines):
        out.append("one of its lines is no longer on the bill")
    if not (o.evidence.strip() or o.quote_id):
        out.append("nothing says where its figures come from — a supplier "
                   "quote, a past purchase or a re-measure")
    if not o.description.strip():
        out.append("it has no description for the client to read")
    return out


def ready_for_approval(t):
    """None if the current revision can go up, else why not. Only speaks
    where the revision belongs to a round."""
    r, role = round_of(t.document.current_revision)
    if r is None:
        return None
    if role == "PROPOSAL":
        for o in live_options(r):
            p = _problems(o, r)
            if p:
                return f"{o.label} is not ready: {p[0]}."
    else:
        waiting = [o.label for o in live_options(r)
                   if o.mode == Choice and o.decision == Pending]
        if waiting:
            return (", ".join(waiting) + " still waits on the client's "
                    "answer — the final offer is priced on what they took.")
    return None


# ---- the money ------------------------------------------------------------

def _bill_now(t):
    """The bill's total today in the offer's currency; after an award, when
    the bill has gone to the project, what the last issue said."""
    if svc.boq_for(t) is not None:
        return Decimal(svc.bill_totals(t)[0])
    last = t.issues.order_by("-id").first()
    return Decimal((last.stack or {}).get("bill_total") or 0) if last else ZERO


def reconciliation(r):
    """Original offer, less what value engineering took off, is this offer
    — in the offer's currency, on the bill's totals (before any discount,
    provisional sums and GST). `other` is whatever else moved the bill, so
    the statement always foots."""
    t = r.tender
    final = r.final_revision_id is not None
    opts = live_options(r)
    inc = [o for o in opts if o.mode == Included]
    acc = [o for o in opts if o.mode == Choice and o.decision == Accepted]
    dec = [o for o in opts if o.mode == Choice and o.decision == Declined]
    open_ = [o for o in opts if o.mode == Choice and o.decision != Declined
             and not (final and o.decision == Accepted)]

    def total(xs):
        return sum((o.saving for o in xs), ZERO)

    base = Decimal((r.base.stack or {}).get("bill_total") or 0).quantize(
        CENT, ROUND_HALF_UP)
    now = _bill_now(t).quantize(CENT, ROUND_HALF_UP)
    taken = total(inc) + (total(acc) if final else ZERO)
    # BOQs of the base offer the client has since awarded on their own have
    # left this bill for their projects: said, rather than left to show as
    # an unexplained change.
    gone = sum((a.offered or ZERO for a in t.awards.all()
                if a.revision_id == r.base.revision_id and not a.whole),
               ZERO)
    other = now - (base - gone - taken)
    return {
        "currency": t.currency, "final": final,
        "base_rev": r.base.revision.rev_label, "base_total": base,
        "awarded": gone,
        "included": total(inc), "included_labels": [o.label for o in inc],
        "accepted": total(acc), "accepted_labels": [o.label for o in acc],
        "declined": total(dec), "declined_labels": [o.label for o in dec],
        "other": other if abs(other) >= CENT else ZERO,
        "total_now": now,
        # still on the table: offered, not yet answered or taken up
        "offered": total(open_), "offered_labels": [o.label for o in open_],
        "if_all": now - total(open_) if not final else now,
        "achieved": taken,
        "target_saving": r.target_saving,
    }


def _pct(part, whole):
    return ((part / whole * 100).quantize(Decimal("0.1"), ROUND_HALF_UP)
            if whole else None)


def house(r):
    """The house's side of the round, in the bill's currency: price, cost and
    margin before the round, as the bill stands, and if the client takes
    everything still offered. Never printed."""
    t = r.tender
    boq = svc.boq_for(t)
    if boq is None:
        return None
    from .commercial import cost_summary
    items = list(boq.items.all())
    cs = cost_summary(items)
    price = sum((i.amount for i in items), ZERO)
    cost = cs["estimated_cost"]
    opts = live_options(r)
    on = [o for o in opts if o.applied]
    left = [o for o in opts if not o.applied and o.mode == Choice
            and o.decision != Declined]

    def side(p, c):
        return {"price": p.quantize(CENT, ROUND_HALF_UP),
                "cost": c.quantize(CENT, ROUND_HALF_UP),
                "margin": (p - c).quantize(CENT, ROUND_HALF_UP),
                "margin_percent": _pct(p - c, p) if c > 0 else None,
                "markup_percent": _pct(p - c, c) if c > 0 else None}

    def over(xs, f):
        return sum((getattr(o, f) or ZERO for o in xs), ZERO)

    return {
        "currency": "USD" if svc.offer_rate(t) is not None else t.currency,
        "priced_lines": cs["priced_lines"], "costed_lines": cs["costed_lines"],
        "before": side(price + over(on, "priced_saving"),
                       cost + over(on, "cost_saving")),
        "now": side(price, cost),
        "if_all": (side(price - over(left, "priced_saving"),
                        cost - over(left, "cost_saving")) if left else None),
    }


# ---- for the screen -------------------------------------------------------

def _side(vals, rate):
    out = {k: vals.get(k) for k in TEXT + NUM}
    out["rate"] = _rate(vals, rate)
    out["amount"] = _amount(vals, rate)
    out["price_note_label"] = NOTES.get(vals.get("price_note") or "", "")
    return out


def _line_payload(line, o, rate):
    it = line.item
    in_step = None
    if it is not None:
        in_step = _same(_read(it), line.now if o.applied else line.was)
    return {"id": line.id, "item_id": line.item_id,
            "item_code": line.item_code, "section": line.section,
            # which BOQ of a divided bill (FOH, BOH, MEP) the line is in
            "boq": (it.package.name if it is not None and it.package_id
                    else ""),
            "on_bill": it is not None, "in_step": in_step,
            "was": _side(line.was, rate), "now": _side(line.now, rate),
            "saving": (_amount(line.was, rate)
                       - _amount(line.now, rate)).quantize(CENT,
                                                           ROUND_HALF_UP)}


def option_payload(o, r=None, rate=None):
    r = r or o.round
    lines = [_line_payload(x, o, rate)
             for x in o.lines.select_related("item__package")]
    q = o.quote
    return {
        "id": o.id, "number": o.number, "label": o.label, "title": o.title,
        # the BOQs its lines are in, on a bill divided into several
        "boqs": list(dict.fromkeys(x["boq"] for x in lines if x["boq"])),
        "kind": o.kind, "kind_label": o.get_kind_display(),
        "description": o.description, "implication": o.implication,
        "evidence": o.evidence,
        "quote": ({"id": q.id, "supplier": q.supplier,
                   "reference": q.reference} if q is not None else None),
        "flag_id": o.flag_id,
        "mode": o.mode, "mode_label": o.get_mode_display(),
        "status": o.status, "drop_reason": o.drop_reason,
        "applied": o.applied, "saving": o.saving,
        # the house's side
        "priced_saving": o.priced_saving, "cost_saving": o.cost_saving,
        "margin_given": (o.priced_saving - o.cost_saving
                         if o.cost_saving is not None else None),
        "decision": o.decision, "decision_label": o.get_decision_display(),
        "decided_on": o.decided_on, "decision_note": o.decision_note,
        "decided_by": o.decided_by.full_name if o.decided_by_id else None,
        "lines": lines,
        "problems": (_problems(o, r) if o.status == Live else [])
        + (["a bill line under it has been changed on the bill itself"]
           if o.status == Live and any(x["in_step"] is False for x in lines)
           else []),
    }


def round_payload(r, rate=None):
    return {
        "id": r.id, "number": r.number,
        "base_rev": r.base.revision.rev_label,
        "revision": r.revision.rev_label,
        "revision_issued": r.revision.issued_at,
        "final_revision": (r.final_revision.rev_label
                           if r.final_revision_id else None),
        "final_issued": (r.final_revision.issued_at
                         if r.final_revision_id else None),
        "phase": phase(r), "editable": editable(r),
        "decidable": decidable(r),
        "requested_on": r.requested_on, "client_ref": r.client_ref,
        "target_saving": r.target_saving, "note": r.note,
        "conditions": r.conditions,
        "decision_ref": r.decision_ref, "decision_date": r.decision_date,
        "has_letter": bool(r.client_letter),
        "letter_name": r.client_letter_name,
        "options": (options := [option_payload(o, r, rate)
                                for o in r.options.all()]),
        "by_boq": _by_boq(options),
        "recon": reconciliation(r), "house": house(r),
    }


def _by_boq(options):
    """What the round's live options save in each BOQ of a divided bill
    (FOH, BOH, MEP), in the offer's currency. [] where no line is in one."""
    out = {}
    for o in options:
        if o["status"] != Live:
            continue
        for x in o["lines"]:
            if not x["boq"]:
                continue
            g = out.setdefault(x["boq"], {"boq": x["boq"], "saving": ZERO,
                                          "options": []})
            g["saving"] += x["saving"]
            if o["label"] not in g["options"]:
                g["options"].append(o["label"])
    return list(out.values())


def _bill_lines(t, r, rate):
    """The priced lines an option can change, for the picker."""
    boq = svc.boq_for(t)
    if boq is None:
        return []
    taken = _taken(r)
    part = dict(boq.packages.values_list("id", "name"))
    out = []
    for it in boq.items.all().order_by("sort_order", "id"):
        if it.is_heading or it.is_discount:
            continue
        vals = _read(it)
        o = taken.get(it.id)
        out.append({"id": it.id, "item_code": it.item_code,
                    "section": it.section,
                    "boq": part.get(it.package_id, ""),
                    **_side(vals, rate),
                    "taken_by": o.label if o is not None else None,
                    "taken_by_id": o.id if o is not None else None})
    return out


def payload(t, user):
    rate = svc.offer_rate(t)
    rs = rounds(t)
    doc = t.document
    manage = svc.can_manage(user) and doc.status in svc.OPEN_STATUSES
    why = can_open(t)
    boq = svc.boq_for(t)
    out = {
        "status": doc.status, "currency": t.currency,
        "dual": rate is not None,
        "bill_currency": "USD" if rate is not None else t.currency,
        "split": bool(boq is not None and boq.split_rates),
        "can_manage": manage, "can_open": manage and why is None,
        "why_not": why,
        # the BOQs of a divided bill, in order — the screen groups by them
        "boqs": (list(boq.packages.values_list("name", flat=True))
                 if boq is not None else []),
        "rounds": [round_payload(r, rate) for r in reversed(rs)],
        "bill": [], "quotes": [], "flags": [],
    }
    cur = rs[-1] if rs else None
    if cur is not None and manage and editable(cur):
        out["bill"] = _bill_lines(t, cur, rate)
        out["quotes"] = [{"id": q.id, "supplier": q.supplier,
                          "reference": q.reference}
                         for q in t.quotes.all()]
        out["flags"] = _flag_starts(t)
    return out


def _evidence_text(a):
    """An alternative's price on record, as the option's evidence starts.
    Empty where Planet holds none: then the QS needs a quote."""
    out = []
    for r in (a.get("purchases") or [])[:2]:
        out.append(f"Paid before: {r.get('what')} — {r.get('currency')} "
                   f"{r.get('price')} / {r.get('unit') or 'unit'}, "
                   f"{r.get('supplier')}, {r.get('date')}")
    for r in (a.get("offers") or [])[:2]:
        out.append(f"Offered before on {r.get('where')}: {r.get('what')} at "
                   f"{r.get('currency')} {r.get('rate')} / "
                   f"{r.get('unit') or 'unit'}")
    return "\n".join(out)


_ALT_KIND = {"MATERIAL": "MATERIAL", "EQUIPMENT": "MATERIAL", "SPEC": "SPEC",
             "METHOD": "METHOD"}


def _flag_starts(t):
    """Bill check points that could lower the offer, as places to start an
    option. A point of the reading or a rule is offered once; each
    alternative suggested for a line is offered on its own."""
    used = list(TenderVeOption.objects.filter(
        round__tender=t, flag__isnull=False).exclude(
        status=Dropped).values_list("flag_id", "title"))
    used_flags = {f for f, _t in used}
    used_titles = {(f, (ti or "").strip().lower()) for f, ti in used}
    out = []
    for f in t.flags.filter(effect="SAVING").exclude(status="DISMISSED"):
        if f.source != "ALT":
            if f.id not in used_flags:
                out.append({"id": f.id, "title": f.title, "amount": f.amount,
                            "kind": f.kind, "working": f.working,
                            "item_ids": f.item_ids})
            continue
        code = (f.lines or [{}])[0].get("item_code") or ""
        for a in f.alternatives or []:
            name = (a.get("name") or "").strip()
            if not name or (f.id, name.lower()) in used_titles:
                continue
            out.append({
                "id": f.id, "alt": True, "title": name[:200],
                "line": code, "line_title": f.title, "amount": f.amount,
                "kind": _ALT_KIND.get(a.get("kind"), "MATERIAL"),
                "description": a.get("change") or "",
                "implication": a.get("gives_up") or "",
                "new_description": a.get("new_description") or "",
                "working": _evidence_text(a), "priced": bool(a.get("priced")),
                "item_ids": f.item_ids})
    return out


# ---- what the proposal prints ---------------------------------------------

def _qty(v):
    d = _dec(v)
    return "" if d is None else f"{d.normalize():,f}"


def pack_context(t):
    """The value-engineering pages of the pack, or None where the current
    revision is not a round's. Rates and amounts only — nothing of cost."""
    r, role = round_of(t.document.current_revision)
    if r is None:
        return None
    opts = live_options(r)
    if not opts:
        return None
    rate = svc.offer_rate(t)
    rec = reconciliation(r)
    m = svc._money
    final = role == "FINAL"

    def labels(xs):
        return f" ({', '.join(xs)})" if xs else ""

    rows = [{"label": f"Offer {rec['base_rev']} as issued",
             "amount": m(rec["base_total"])}]
    if rec["included"]:
        rows.append({
            "label": ("Less: value engineering included in "
                      + (r.revision.rev_label if final else "this price")
                      + labels(rec["included_labels"])),
            "amount": f"({m(rec['included'])})"})
    if final and rec["accepted"]:
        rows.append({
            "label": ("Less: options accepted by the client"
                      + labels(rec["accepted_labels"])),
            "amount": f"({m(rec['accepted'])})"})
    if rec["other"]:
        neg = rec["other"] < 0
        rows.append({"label": "Other changes to the bill",
                     "amount": (f"({m(-rec['other'])})" if neg
                                else m(rec["other"]))})
    rows.append({"label": ("Final offer " if final else "This offer ")
                 + t.document.current_revision.rev_label,
                 "amount": m(rec["total_now"]), "strong": True})
    after = []
    if not final and rec["offered"]:
        after = [{"label": ("Further options offered for your choice"
                            + labels(rec["offered_labels"])),
                  "amount": f"({m(rec['offered'])})"},
                 {"label": "If every option is accepted",
                  "amount": m(rec["if_all"]), "strong": True}]

    def state(o):
        if o.mode == Included:
            return "Included in this price", "inc"
        if o.decision == Accepted:
            return "Accepted", "acc"
        if o.decision == Declined:
            return "Declined", "dec"
        return "", "choice"

    def side(vals):
        if vals.get("price_note"):
            return {"qty": _qty(vals.get("qty")), "rate": "",
                    "amount": NOTES.get(vals["price_note"], "")}
        rt = _rate(vals, rate)
        return {"qty": _qty(vals.get("qty")),
                "rate": m(rt) if rt is not None else "",
                "amount": m(_amount(vals, rate))}

    options = []
    for o in opts:
        text, key = state(o)
        lines = []
        for x in o.lines.all():
            was_d = (x.was.get("description") or "").strip()
            now_d = (x.now.get("description") or "").strip()
            lines.append({
                "item_code": x.item_code, "description": was_d,
                "proposed": now_d if now_d != was_d else "",
                "unit": x.now.get("unit") or x.was.get("unit") or "",
                "was": side(x.was), "now": side(x.now),
                "saving": m(_amount(x.was, rate) - _amount(x.now, rate))})
        options.append({
            "id": o.id, "label": o.label, "title": o.title,
            "kind": o.get_kind_display(), "description": o.description,
            "implication": o.implication, "saving": m(o.saving),
            "state": text, "state_key": key, "lines": lines})
    tags = {}
    for o in opts:
        if o.applied:
            for x in o.lines.all():
                if x.item_id:
                    tags[x.item_id] = o.label
    return {
        "round": r.number, "final": final, "currency": t.currency,
        "base_rev": rec["base_rev"],
        "client_ref": r.client_ref, "requested_on": r.requested_on,
        "decision_ref": r.decision_ref, "decision_date": r.decision_date,
        "rows": rows, "after": after, "options": options,
        "has_choice": any(o["state_key"] == "choice" for o in options),
        "conditions": [x.strip() for x in (r.conditions or "").splitlines()
                       if x.strip()],
        "tags": tags,
    }


# ---- what the approvers see -----------------------------------------------

def approval(t):
    """The value-engineering side of the offer snapshot: every option with
    its saving and what it does to the margin, and the margin if the client
    takes them all. Internal."""
    r, role = round_of(t.document.current_revision)
    if r is None:
        return None
    opts = live_options(r)
    if not opts:
        return None
    proposal = r.revision.payload or {}
    sign = proposal.get("signoff") or {}
    return {
        "round": r.number, "role": role,
        "base_rev": r.base.revision.rev_label,
        "proposal_rev": r.revision.rev_label,
        # the final offer rests on options the approvers have already seen
        "proposal_approved_by": (sign.get("approved_by")
                                 if role == "FINAL" else None),
        "proposal_reviewed_by": (sign.get("reviewed_by")
                                 if role == "FINAL" else None),
        "recon": reconciliation(r), "house": house(r),
        "options": [{
            "label": o.label, "title": o.title,
            "kind_label": o.get_kind_display(), "mode": o.mode,
            "decision": o.decision, "saving": o.saving,
            "priced_saving": o.priced_saving, "cost_saving": o.cost_saving,
            "margin_given": (o.priced_saving - o.cost_saving
                             if o.cost_saving is not None else None),
            "evidence": o.evidence,
            "quote": (o.quote.supplier if o.quote_id else None),
            "implication": o.implication} for o in opts],
    }


def kept(t, rev):
    """The options a revision carried, for the copy kept at issue."""
    r, role = round_of(rev)
    if r is None:
        return {}
    rate = svc.offer_rate(t)
    return svc._plain({
        "round": r.number, "role": role,
        "recon": reconciliation(r),
        "options": [option_payload(o, r, rate) for o in r.options.all()],
    })


# ---- after the offer ------------------------------------------------------

def _outcome(o, r):
    if o.mode == Included:
        return "Included in the price"
    return o.get_decision_display()


def library(user, q="", limit=40):
    """Options that went to a client, on any tender this user can read —
    where the next value-engineering job starts from."""
    qs = (TenderVeOption.objects
          .filter(status=Live, round__revision__issued_at__isnull=False,
                  round__tender__in=svc.visible_to(user))
          .select_related("round__tender__document", "round__revision")
          .prefetch_related("lines").order_by("-id"))
    q = (q or "").strip()
    for word in q.split()[:6]:
        qs = qs.filter(Q(title__icontains=word)
                       | Q(description__icontains=word)
                       | Q(implication__icontains=word)
                       | Q(round__tender__client_name__icontains=word)
                       | Q(round__tender__title__icontains=word))
    out = []
    for o in qs[:limit]:
        t = o.round.tender
        out.append({
            "id": o.id, "label": o.label, "title": o.title, "kind": o.kind,
            "kind_label": o.get_kind_display(),
            "description": o.description, "implication": o.implication,
            "saving": o.saving, "currency": t.currency,
            "outcome": _outcome(o, o.round),
            "taken": o.mode == Included or o.decision == Accepted,
            "tender_id": t.id, "tender_ref": t.document.ref,
            "tender_title": t.title, "client": t.client_name,
            "tender_status": t.document.status,
            "issued_on": o.round.revision.issued_at,
            "lines": [{"item_code": x.item_code,
                       "was": (x.was.get("description") or "")[:160],
                       "now": (x.now.get("description") or "")[:160]}
                      for x in o.lines.all()][:6]})
    return out


def for_project(project):
    """The alternatives a job was awarded on: every option in force on the
    bill when it came over from the tender. Whoever approves or buys the
    material reads these before working from the original specification."""
    from django.db.models import Q
    out = []
    opts = (TenderVeOption.objects
            .filter(Q(round__tender__awarded_project=project)
                    | Q(round__tender__awards__project=project),
                    status=Live, applied=True)
            .select_related("round__tender__document", "quote")
            .prefetch_related("lines__item").distinct().order_by("number"))
    mine = getattr(project, "boq", None)
    for o in opts:
        # An offer awarded BOQ by BOQ is behind several projects: an option
        # belongs to the one its lines went to.
        bills = {x.item.boq_id for x in o.lines.all() if x.item_id}
        if bills and (mine is None or mine.id not in bills):
            continue
        q = o.quote
        out.append({
            "id": o.id, "label": o.label, "title": o.title,
            "kind_label": o.get_kind_display(),
            "description": o.description, "implication": o.implication,
            "evidence": o.evidence,
            "quote": ({"supplier": q.supplier, "reference": q.reference}
                      if q is not None else None),
            "tender_ref": o.round.tender.document.ref,
            "outcome": _outcome(o, o.round),
            "lines": [{"item_id": x.item_id, "item_code": x.item_code,
                       "was": x.was.get("description") or "",
                       "now": x.now.get("description") or "",
                       "was_qty": x.was.get("qty"), "now_qty": x.now.get("qty"),
                       "unit": x.now.get("unit") or ""}
                      for x in o.lines.all()]})
    return out
