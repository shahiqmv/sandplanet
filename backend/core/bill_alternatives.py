"""Other materials, equipment and methods for the lines that carry the money.

When a cheaper price is wanted — a client asking for a value-engineered
offer, or a price that has to be sharper — the QS wants to know what else
could do the job of the lines where the money sits (owner 2026-12-04). Claude
is good at naming the alternatives, what the client gives up for each and
what has to be checked before one is offered. It is not to be trusted on
Maldives prices or on what a supplier in Malé holds. So it gives no prices:
for each alternative it gives the plain words the company's own records
would use, and Planet looks them up — what the company paid, what it offered
on other bills, and whether a client was offered the same before and took
it. One with nothing on record needs a supplier quote before it is offered.

It is a run of its own, beside the reading of the bill, because it is wanted
less often and can be aimed: the lines carrying most of the offer, one bill,
or one line. Each bill line it covers becomes one flag (source ALT) with up
to three alternatives, decided like any other point: accepted as worth
working, or dismissed with a reason — a dismissed line is not suggested for
again unless the QS asks for that line alone. An alternative becomes an
option on the Value engineering tab, where its figures are entered from the
evidence and nothing reaches the client without something behind it.

The call follows core/bill_check.py: the same key, the same model parameter,
a background thread. It is one turn, with no lookups of its own.
"""
import json
import logging
import threading
from decimal import Decimal

from django.utils import timezone

from . import bill_check as bc
from . import tenders as svc

log = logging.getLogger("bill_alternatives")

TOP_SHARE = Decimal("0.80")      # the lines carrying this much of the money
TOP_MAX = 25                     # and never more lines than this in a run
MAX_ALTS = 3
MAX_SEARCHES = 2
_MAX_OUTPUT_TOKENS = 24000
KINDS = ("MATERIAL", "EQUIPMENT", "SPEC", "METHOD")
DIRECTIONS = ("MUCH_CHEAPER", "USUALLY_CHEAPER", "DEPENDS")


# ---- which lines ----------------------------------------------------------

def _offered(i):
    """A line there is money on: priced, with an amount, and not answered
    by a note such as By client."""
    return (bc._real(i) and not i.price_note
            and (i.amount or bc.ZERO) > 0)


def _section(i):
    return (i.section or "").strip()


def _decided(t):
    """Lines whose alternatives the QS has already decided on."""
    out = set()
    for ids in (t.flags.filter(source="ALT").exclude(status="OPEN")
                .values_list("item_ids", flat=True)):
        out.update(ids or [])
    return out


def _top(pool):
    total = sum((i.amount for i in pool), bc.ZERO)
    picked, run = [], bc.ZERO
    for i in sorted(pool, key=lambda x: x.amount, reverse=True):
        if total <= 0 or len(picked) >= TOP_MAX or run / total >= TOP_SHARE:
            break
        picked.append(i)
        run += i.amount
    return picked


def targets(t, items, section="", item_id=None, decided=None):
    """The lines a run suggests for. Returns (lines, scope in words, error).

    One line is taken as asked, even if its alternatives were decided
    before: asking for it by name is asking again."""
    if item_id:
        try:
            item_id = int(item_id)
        except (TypeError, ValueError):
            return [], "", "That line is not on this bill."
        i = next((x for x in items if x.id == item_id), None)
        if i is None:
            return [], "", "That line is not on this bill."
        if not _offered(i):
            return [], "", ("Alternatives are suggested for a priced line. "
                            "This one has no amount to work from.")
        code = f"{i.item_code} " if i.item_code else ""
        return [i], f"line {code}{(i.description or '')[:80]}".strip(), None
    if decided is None:
        decided = _decided(t)
    pool = [i for i in items if _offered(i) and i.id not in decided]
    section = (section or "").strip()
    if section:
        pool = [i for i in pool if _section(i) == section]
        if not pool:
            return [], "", (f"{section} has no priced line left to suggest "
                            "for.")
        label = f"the larger lines of {section}"
    else:
        label = "the lines carrying most of the offer"
    picked = _top(pool)
    if not picked:
        return [], "", "There is no priced line left to suggest for."
    return picked, label, None


# ---- what it costs, before the button is pressed --------------------------

def _section_sizes(t, items):
    """Characters of the bill text for each bill, read once."""
    by = {}
    for i in items:
        by.setdefault(_section(i), []).append(i)
    return {s: len(bc.bill_text(t, rows)) for s, rows in by.items()}


def _estimate(sizes, picked, model):
    secs = {_section(i) for i in picked}
    tokens_in = sum(sizes.get(s, 0) for s in secs) // 4 + 4000
    tokens_out = 3000 + 500 * len(picked)
    price_in, price_out = bc._PRICES.get(model, bc._PRICES[bc.DEFAULT_MODEL])
    usd = (Decimal(tokens_in) * price_in + Decimal(tokens_out) * price_out) \
        / Decimal(1_000_000)
    return str(usd.quantize(bc.CENT))


def payload(t, items):
    """The run's part of the bill check: its last record, and what each
    choice of lines would cover and cost."""
    latest = (t.bill_checks.filter(kind="ALTERNATIVES")
              .select_related("started_by").first())
    model = bc.model_name()
    out = {"check": bc.check_payload(latest), "model": model, "scopes": []}
    if not items:
        return out
    sizes = _section_sizes(t, items)
    decided = _decided(t)
    picked, _label, err = targets(t, items, decided=decided)
    if not err:
        out["scopes"].append({
            "section": "", "label": "The lines carrying most of the offer",
            "lines": len(picked), "approx_usd": _estimate(sizes, picked,
                                                          model)})
    money = {}
    for i in items:
        if _offered(i):
            money[_section(i)] = money.get(_section(i), bc.ZERO) + i.amount
    for sec in sorted(money, key=lambda s: money[s], reverse=True):
        if not sec:
            continue
        p, _l, e = targets(t, items, section=sec, decided=decided)
        if not e:
            out["scopes"].append({
                "section": sec, "label": sec, "lines": len(p),
                "approx_usd": _estimate(sizes, p, model)})
    one = next((i for i in items if _offered(i)), None)
    out["one_line_usd"] = (_estimate(sizes, [one], model) if one is not None
                           else None)
    return out


# ---- what Claude is given --------------------------------------------------

_SYSTEM = """You are helping the estimating team of Sand Planet, a building \
and marine contractor in the Maldives that works mostly on resort islands, \
find a cheaper way to do the work in a priced bill of quantities. A client \
has asked for a value-engineered price, or the price has to be sharper. A \
quantity surveyor will read what you suggest, get it priced and approved, \
and decide what to offer the client.

For each bill line you are asked about, name up to three alternatives — a \
different material, a different make or model of equipment, a lighter \
specification, or a different method of work — that would do the same job \
for less money. Suggest only what a competent engineer would accept for the \
use the bill describes. Where nothing sensible would do the job for less, \
say nothing for that line; an empty answer for a line is better than a weak \
one.

What the site is like
- Resort islands: salt air and spray, high humidity and heat, strong sun. \
Anything exposed outside or near the sea must stand corrosion — do not \
suggest a lower grade of steel, fixings or coating outside without saying \
so plainly in what the client gives up.
- Nearly everything is imported, shipped to Malé and carried on to the \
island. Something stocked in Malé, or made locally, saves freight and time; \
an item from a single overseas maker carries lead time and risk. Say so \
where it matters.
- Resorts care about finish and brand. Where an alternative is visibly \
different, or a different brand from one named, the client must agree to it.

For each alternative give
- name: a few words the QS reads at a glance.
- kind: MATERIAL, EQUIPMENT, SPEC (the same thing, lighter or smaller) or \
METHOD.
- change: what is proposed, as the client would read it in an offer.
- new_description: the bill line's description as it would read with the \
alternative, in the bill's own style.
- gives_up: what the client gives up — a shorter life or warranty, a \
different look, more upkeep, a different brand, lower capacity. Be honest; \
the client will hold us to it.
- check: what must be confirmed before it is offered — the specification \
clause or drawing that allows it, the Engineer's approval of a submittal, \
fire or structural rating, compatibility with what it connects to, \
availability and lead time in the Maldives.
- cost_direction: MUCH_CHEAPER, USUALLY_CHEAPER or DEPENDS — your general \
sense only.
- searches: one or two plain search phrases of two or three words each, as a \
supplier's quotation or a bill line would word the alternative ("ceramic \
floor tile", "split unit inverter", "galvanised steel"). Planet searches the \
company's own purchases and past offers with these, so use common trade \
words, not brand names. Each phrase must carry the word that sets the \
alternative apart from what the line already describes ("ceramic", not just \
"floor tile"; "gravity shutter", not just "grille") — a search that also \
finds the item already in the bill shows the price of the wrong thing.

Never give a price, a rate or a cost. You do not know prices in the \
Maldives, and the team will not offer a figure without evidence from its \
own records or a supplier's quote.

For each line also write a short note: why the line is worth looking at for \
an alternative (what it is and what drives its cost). Name each line by its \
id as given, #123 → 123.

Lines that are labour only, preliminaries, provisional sums, daywork or \
items the client supplies have no alternative to suggest: leave them out. \
Where the tender documents or a preamble name a make or rule something out, \
respect it, or say in check that the client would have to agree a \
departure from it."""

_FORMAT = {
    "type": "object", "additionalProperties": False,
    "required": ["lines"],
    "properties": {"lines": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["line_id", "note", "alternatives"],
        "properties": {
            "line_id": {"type": "integer"},
            "note": {"type": "string",
                     "description": "Why this line is worth an alternative."},
            "alternatives": {"type": "array", "items": {
                "type": "object", "additionalProperties": False,
                "required": ["name", "kind", "change", "new_description",
                             "gives_up", "check", "cost_direction",
                             "searches"],
                "properties": {
                    "name": {"type": "string"},
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "change": {"type": "string"},
                    "new_description": {"type": "string"},
                    "gives_up": {"type": "string"},
                    "check": {"type": "string"},
                    "cost_direction": {"type": "string",
                                       "enum": list(DIRECTIONS)},
                    "searches": {"type": "array",
                                 "items": {"type": "string"}}}}}}}}},
}


def _digest_text(t):
    """What the tender documents say, as the pack digest read them."""
    d = t.digests.filter(status="DONE").first()
    r = (d.result or {}) if d is not None else {}
    if not r:
        return ""
    out = ["", "WHAT THE TENDER DOCUMENTS SAY (from the pack digest)"]
    if r.get("summary"):
        out.append(r["summary"])
    for s in (r.get("scope") or [])[:30]:
        out.append(f"- {s.get('item', '')}")
    for k in (r.get("risks") or [])[:10]:
        out.append(f"- Risk: {k.get('risk', '')} — {k.get('detail', '')}")
    return "\n".join(out)


def _before_text(user):
    """What clients were offered before, and what they did with it."""
    from . import value_engineering as ve
    rows = ve.library(user, "", limit=30) if user is not None else []
    if not rows:
        return ""
    lines = [f"- {r['title']} ({r['kind_label'].lower()}) on {r['tender_ref']}"
             f" for {r['client']}: {r['outcome'].lower()}" for r in rows]
    return ("\n\nALTERNATIVES OFFERED TO CLIENTS BEFORE, and what they did:\n"
            + "\n".join(lines))


def _reviewed_text(t, picked):
    ids = {i.id for i in picked}
    rows = [f for f in t.flags.filter(source="ALT").exclude(status="OPEN")
            if set(f.item_ids or []) & ids]
    if not rows:
        return ""
    lines = []
    for f in rows:
        names = ", ".join(a.get("name", "") for a in f.alternatives or [])
        lines.append(f"- #{(f.item_ids or [''])[0]}: {names} — "
                     f"{f.get_status_display().lower()}"
                     f"{': ' + f.note if f.note else ''}")
    return ("\n\nALREADY LOOKED AT BY THE QS — do not suggest these again; "
            "where one was dismissed, its reason tells you what to avoid:\n"
            + "\n".join(lines))


def context_text(t, items, picked, user):
    secs = {_section(i) for i in picked}
    bill = bc.bill_text(t, [i for i in items if _section(i) in secs])
    ask = ", ".join(f"#{i.id}" for i in picked)
    return (bill + _digest_text(t) + _before_text(user)
            + _reviewed_text(t, picked)
            + f"\n\nSuggest alternatives for these lines: {ask}")


def _request(client, model, messages):
    """One model turn. Isolated so tests can stand in for the model."""
    with client.beta.messages.stream(
            model=model, max_tokens=_MAX_OUTPUT_TOKENS, system=_SYSTEM,
            thinking={"type": "adaptive"},
            output_config={"effort": "medium",
                           "format": {"type": "json_schema",
                                      "schema": _FORMAT}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=messages) as stream:
        return stream.get_final_message()


# ---- what Planet holds on the price ----------------------------------------

def _same(a, b):
    return " ".join((a or "").lower().split()) == \
        " ".join((b or "").lower().split())


def evidence(t, searches, user, own=""):
    """For one alternative: what the company paid for it, what it offered
    for it on other bills, and whether a client was offered it before. The
    first search that finds a price is the one kept. A past offer worded
    exactly as the line itself (`own`) is the item already in the bill, not
    the alternative, and is passed over."""
    from . import price_help as ph
    from . import value_engineering as ve
    out = {"search": searches[0] if searches else "", "purchases": [],
           "offers": [], "before": []}
    for s in searches:
        got = ph.search(s, limit=4)
        purchases = [{"date": str(r["date"] or ""),
                      "what": (r["description"] or r.get("item")
                               or "")[:160],
                      "unit": r["unit"], "price": svc._s(r["price"]),
                      "currency": r["currency"], "supplier": r["supplier"],
                      "landed_mvr": svc._s(r["landed_mvr"])}
                     for r in got["results"]]
        _n, offered = bc.past_offer_rows(t, s, limit=8)
        offers = [{k: r[k] for k in ("where", "what", "unit", "rate",
                                     "currency")} for r in offered
                  if not _same(r["what"], own)][:4]
        if purchases or offers:
            out.update(search=s, purchases=purchases, offers=offers)
            break
    if user is not None:
        for s in searches:
            rows = ve.library(user, s, limit=3)
            if rows:
                out["before"] = [{"tender_ref": r["tender_ref"],
                                  "client": r["client"], "title": r["title"],
                                  "outcome": r["outcome"],
                                  "saving": svc._s(r["saving"]),
                                  "currency": r["currency"]} for r in rows]
                break
    out["priced"] = bool(out["purchases"] or out["offers"])
    return out


def _text(v, n=None):
    s = " ".join(str(v or "").split()) if n else str(v or "").strip()
    return s[:n] if n else s


def keep(check, data, picked, user):
    """Write the run's suggestions as one flag per bill line. What is still
    open for these lines gives way; what was decided stays."""
    from django.db import transaction

    from .models import TenderFlag
    t = check.tender
    by = {i.id: i for i in picked}
    rows, seen = [], set()
    for ln in (data.get("lines") or [])[:TOP_MAX * 2]:
        i = by.get(ln.get("line_id"))
        if i is None or i.id in seen:
            continue
        alts = []
        for a in (ln.get("alternatives") or [])[:MAX_ALTS]:
            name = _text(a.get("name"), 160)
            if not name:
                continue
            searches = [_text(s, 60) for s in (a.get("searches") or [])
                        if _text(s, 60)][:MAX_SEARCHES]
            alts.append({
                "name": name,
                "kind": a.get("kind") if a.get("kind") in KINDS
                else "MATERIAL",
                "change": _text(a.get("change")),
                "new_description": _text(a.get("new_description"), 255),
                "gives_up": _text(a.get("gives_up")),
                "check": _text(a.get("check")),
                "cost_direction": (a.get("cost_direction")
                                   if a.get("cost_direction") in DIRECTIONS
                                   else "DEPENDS"),
                "searches": searches,
                **evidence(t, searches, user, own=i.description)})
        if not alts:
            continue
        seen.add(i.id)
        rows.append(TenderFlag(
            tender=t, bill_check=check, source="ALT", kind="ALTERNATIVE",
            effect="SAVING", title=_text(i.description, 200) or "Bill line",
            working=_text(ln.get("note")), item_ids=[i.id],
            lines=[bc._line(i)], amount=bc._q2(i.amount),
            amount_basis="the line's amount — what the alternatives work on",
            alternatives=alts))
    with transaction.atomic():
        stale = [f.id for f in t.flags.filter(source="ALT", status="OPEN")
                 if set(f.item_ids or []) & set(by)]
        TenderFlag.objects.filter(pk__in=stale).delete()
        TenderFlag.objects.bulk_create(rows)
    return len(rows)


# ---- the record --------------------------------------------------------------

def start(t, actor, section="", item_id=None, background=True):
    """Open a run's record and run it. Returns (check, error)."""
    from .audit import audit
    from .models import TenderBillCheck
    running = t.bill_checks.filter(status="RUNNING",
                                   kind="ALTERNATIVES").first()
    if running and not bc.is_stale(running):
        return None, "Alternatives are already being worked out for this bill."
    _boq, items = bc.bill_items(t)
    if not items:
        return None, ("There is no bill to work from yet — capture or enter "
                      "it under Bill of quantities first.")
    picked, label, err = targets(t, items, section=section, item_id=item_id)
    if err:
        return None, err
    rev = t.document.current_revision
    c = TenderBillCheck.objects.create(
        tender=t, kind="ALTERNATIVES", scope=label[:200], status="RUNNING",
        model=bc.model_name(), started_by=actor,
        rev_label=rev.rev_label if rev else "", lines_read=len(picked))
    audit("tender", t.id, "TENDER_ALTERNATIVES_STARTED", actor=actor,
          detail={"ref": t.document.ref, "check": c.id,
                  "lines": len(picked), "scope": label[:200]})
    ids = [i.id for i in picked]
    from django.conf import settings
    if background and not getattr(settings, "TESTING", False):
        threading.Thread(target=run, args=(c.id, ids, True),
                         daemon=True).start()
    else:
        run(c.id, ids, False)
        c.refresh_from_db()
    return c, None


def run(check_id, ids, own_thread=True):
    """The whole run. Every outcome lands on the record."""
    from django.db import close_old_connections

    from .models import TenderBillCheck
    if own_thread:
        close_old_connections()
    c = TenderBillCheck.objects.select_related(
        "tender__document", "started_by").get(pk=check_id)
    t = c.tender
    try:
        _boq, items = bc.bill_items(t)
        picked = [i for i in items if i.id in set(ids)]
        if not picked:
            raise bc.CheckError("The lines asked about are no longer on the "
                                "bill.")
        text = context_text(t, items, picked, c.started_by)
        messages = [{"role": "user", "content": [
            {"type": "text", "text": text},
            {"type": "text", "text": "Suggest the alternatives."}]}]
        msg = _request(bc._client(), c.model, messages)
        if msg.stop_reason == "refusal":
            raise bc.CheckError("The model declined to suggest alternatives "
                                "for this bill.")
        if msg.stop_reason == "max_tokens":
            raise bc.CheckError("The answer ran too long to finish. Ask for "
                                "one bill at a time.")
        content = [bc._dump(b) for b in msg.content]
        body = "".join(b.get("text", "") for b in content
                       if b.get("type") == "text")
        try:
            data = json.loads(body)
        except ValueError:
            raise bc.CheckError("The model returned no readable answer.")
        u = msg.usage
        usage = {"input": ((u.input_tokens or 0)
                           + (getattr(u, "cache_creation_input_tokens", 0)
                              or 0)
                           + (getattr(u, "cache_read_input_tokens", 0) or 0)),
                 "output": u.output_tokens or 0,
                 "model": msg.model or c.model}
        c.input_tokens, c.output_tokens = usage["input"], usage["output"]
        c.model = usage["model"]
        c.cost_usd = bc._cost(usage)
        n = keep(c, data, picked, c.started_by)
        c.summary = (f"Alternatives for {n} of the {len(picked)} lines asked "
                     f"about." if n else
                     "Nothing that would do the job for less was found for "
                     "these lines.")
        c.status = "DONE"
    except bc.CheckError as e:
        c.status, c.error = "FAILED", str(e)
    except Exception as e:                       # never leave it RUNNING
        log.exception("Alternatives run %s failed", check_id)
        c.status, c.error = "FAILED", f"The run failed: {e}"
    c.finished_at = timezone.now()
    c.save()
    if own_thread:
        close_old_connections()
