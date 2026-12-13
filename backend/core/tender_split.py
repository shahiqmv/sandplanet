"""Splitting one offer into separate offers (owner 2026-12-11).

A client came back on an offer of three bills: "make this two quotations —
bills 2 and 3 are two projects with two budgets." There was nothing for it
but to open two new tenders and type the bills again.

A split makes the new offers from the bill as it stands. Each bill goes to
one of them, with its lines, the cost behind them and their workings; a bill
that belongs to all of them — preliminaries — is shared between them by the
value of their own bills, or copied to each in full. Each new offer is a
tender of its own: its own reference, priced, approved, issued and awarded
on its own, because an award makes ONE project and these are to be several.
It starts as a draft, so everything on it can still be changed.

The offer they came from is closed as REPLACED. It is not lost and not
withdrawn, and it keeps every revision it issued: that is the record of what
the client was first sent.
"""
import re
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone

from . import tenders as svc
from .audit import audit
from .commercial import bill_groups
from .models import Boq, BoqItem, BoqItemWorking, TenderProvisionalItem

ZERO = Decimal("0")
MAX_OFFERS = 6
# Where a split can be made from: while it is being priced, or after it has
# gone out. With an approver it is pulled back first — they are reading it.
FROM_STATUSES = ("DRAFT", "ISSUED")
MILLI = Decimal("0.001")
CENT = Decimal("0.01")


def _bills(boq):
    """The bill's lines in their bills, with the headings that introduce
    each: [{"no", "name", "rows": [items in order], "lines", "amount"}]."""
    items = list(boq.items.all().order_by("sort_order", "id"))
    groups = bill_groups(items)
    # which bill each priced row is in
    where = {}
    for no, (_name, lines) in enumerate(groups, 1):
        for it in lines:
            where[it.id] = no
    # On a bill divided into several BOQs two bills may share a name; the
    # dialog says which BOQ each is in (`label`).
    part = dict(boq.packages.values_list("id", "name"))
    out = [{"no": no, "name": name, "rows": [], "lines": len(lines),
            "package": lines[0].package_id,
            "label": (f"{part[lines[0].package_id]} — {name}"
                      if lines[0].package_id in part else name),
            "amount": sum((i.amount or ZERO for i in lines), ZERO)}
           for no, (name, lines) in enumerate(groups, 1)]
    waiting = []                 # headings go with the lines that follow
    for it in items:
        if it.is_heading:
            waiting.append(it)
            continue
        bill = out[where[it.id] - 1]
        bill["rows"] += waiting + [it]
        waiting = []
    return out


def blocked(t):
    """Why this tender cannot be split now, or None."""
    doc = t.document
    if doc.status not in FROM_STATUSES:
        if doc.status in svc.APPROVAL_CHAIN or doc.status == "CLEARED":
            return ("This offer is with an approver. Send it back to "
                    "pricing first, then split it.")
        return "This tender is closed."
    if t.awards.exists():
        return ("Part of this offer has been awarded. What is left is "
                "awarded, re-priced as a further revision or recorded as "
                "lost — it is not split.")
    boq = svc.boq_for(t)
    if boq is None or not boq.items.filter(is_heading=False).exists():
        return "There is no bill on this tender to split."
    if boq.mode != Boq.Mode.CONVENTIONAL \
            or boq.items.filter(category__isnull=False).exists():
        return ("A unit-based bill is not split here — its units and "
                "categories belong together.")
    if len(bill_groups(boq.items.all().order_by("sort_order", "id"))) < 2:
        return ("This offer has one bill. A split needs at least two — "
                "give the lines their bills first.")
    return None


def plan(t):
    """What the split dialog shows: the bills, and whether it can be done."""
    reason = blocked(t)
    boq = svc.boq_for(t)
    rev = t.document.current_revision
    bills = [] if boq is None else _bills(boq)
    # A bill divided into several BOQs (FOH, BOH, MEP): the bills of each,
    # so the dialog can offer "one offer per BOQ" in one step.
    boqs = []
    if boq is not None:
        for p in boq.packages.all():
            nos = [b["no"] for b in bills if b["package"] == p.id]
            if nos:
                boqs.append({"name": p.name, "bills": nos})
    return {
        "boqs": boqs if len(boqs) > 1 else [],
        "ref": t.document.ref, "title": t.title,
        "rev_label": rev.rev_label if rev else "",
        "currency": boq.currency if boq is not None else t.currency,
        "blocked": reason, "max_offers": MAX_OFFERS,
        "bills": [{"no": b["no"], "name": b["label"], "lines": b["lines"],
                   "amount": b["amount"]} for b in bills],
        "has_discount": bool(t.discount_amount),
        "provisional_items": t.provisional_items.count(),
    }


def _read(data, bills):
    """The choices, checked: ([{"title", "bills": {nos}}], {shared nos},
    mode, error)."""
    nos = {b["no"] for b in bills}
    offers = []
    for raw in (data.get("offers") or []):
        title = " ".join(str(raw.get("title") or "").split())
        try:
            own = {int(x) for x in (raw.get("bills") or [])}
        except (TypeError, ValueError):
            return None, None, None, "A bill was not recognised."
        offers.append({"title": title, "bills": own})
    try:
        shared = {int(x) for x in (data.get("shared") or [])}
    except (TypeError, ValueError):
        return None, None, None, "A bill was not recognised."
    mode = str(data.get("shared_mode") or "VALUE").upper()
    if mode not in ("VALUE", "FULL"):
        return None, None, None, "Share by value, or copy in full."
    if len(offers) < 2:
        return None, None, None, "A split makes at least two offers."
    if len(offers) > MAX_OFFERS:
        return None, None, None, f"At most {MAX_OFFERS} offers from a split."
    seen = set(shared)
    for n, o in enumerate(offers, 1):
        if not o["title"]:
            return None, None, None, f"Give offer {n} a title."
        if not o["bills"]:
            return None, None, None, (f"Offer {n} has no bill of its own — "
                                      "give it at least one.")
        if o["bills"] & seen:
            return None, None, None, "A bill can go to one offer only."
        seen |= o["bills"]
    if seen - nos:
        return None, None, None, "A bill was not recognised."
    left = nos - seen
    if left:
        names = ", ".join(b["name"] for b in bills if b["no"] in left)
        return None, None, None, (f"Say where this goes: {names}. Every "
                                  "bill goes to an offer, or is shared.")
    if len({o["title"].lower() for o in offers}) < len(offers):
        return None, None, None, "Give each offer its own title."
    return offers, shared, mode, None


def _shares(offers, bills, shared, mode):
    """Each offer's part of what is shared: by the value of its own bills,
    the parts adding up to the whole exactly."""
    if mode == "FULL" or not shared:
        return [Decimal("1")] * len(offers), None
    by_no = {b["no"]: b["amount"] for b in bills}
    own = [sum((by_no[n] for n in o["bills"]), ZERO) for o in offers]
    total = sum(own, ZERO)
    if total <= 0 or any(v <= 0 for v in own):
        return None, ("Sharing by value needs each offer's own bills to be "
                      "priced. Price them, or copy the shared bill in full "
                      "to each offer.")
    parts = [(v / total).quantize(Decimal("0.000001"), ROUND_HALF_UP)
             for v in own[:-1]]
    parts.append(Decimal("1") - sum(parts, ZERO))
    return parts, None


_BILL_NO = re.compile(r"^(\s*bill\s*(?:no\.?|number|#)?\s*)(\d+)", re.I)


def _renumber(name, no):
    """"Bill No. 03 - Privacy fence" as the second bill of its new offer
    reads "Bill No. 02 - Privacy fence". A name that does not number itself
    is left as it is."""
    m = _BILL_NO.match(name or "")
    if not m:
        return name
    return f"{m.group(1)}{str(no).zfill(len(m.group(2)))}{name[m.end():]}"


def _scaled(v, part):
    return None if v is None else (v * part).quantize(MILLI, ROUND_HALF_UP)


def _copy_bill(boq, bill, new_no, part, order):
    """One bill's rows into a new BOQ. `part` below 1 shares it: the rates
    and the costs behind them are scaled, the quantities stay as the client
    wrote them, and each line's working is scaled with it so the two still
    agree. Returns the next sort order."""
    new_name = _renumber(bill["name"], new_no)
    whole = part == 1
    for it in bill["rows"]:
        section, description = it.section, it.description
        if (section or "").strip() == bill["name"]:
            section = new_name[:120]
        if it.is_heading and (description or "").strip() == bill["name"]:
            description = new_name
        order += 1
        new = BoqItem.objects.create(
            boq=boq, sort_order=order, section=section,
            item_code=it.item_code, description=description, unit=it.unit,
            qty=it.qty,
            rate_supply=it.rate_supply if whole
            else _scaled(it.rate_supply, part),
            rate_install=it.rate_install if whole
            else _scaled(it.rate_install, part),
            unit_cost=it.unit_cost if whole else _scaled(it.unit_cost, part),
            labour_cost=it.labour_cost if whole
            else _scaled(it.labour_cost, part),
            markup_percent=it.markup_percent,
            labour_markup_percent=it.labour_markup_percent,
            is_heading=it.is_heading, is_discount=it.is_discount,
            price_note=it.price_note)
        rows = []
        for w in it.workings.all().order_by("sort_order", "id"):
            qty_expr, qty, amount = w.qty_expr, w.qty, w.amount
            if not whole:
                qty = (None if qty is None
                       else (qty * part).quantize(Decimal("0.0001"),
                                                  ROUND_HALF_UP))
                amount = _scaled(amount, part)
                shown = f"=({(qty_expr or '').lstrip('=').strip()})*{part}"
                # a cell that would not fit keeps the figure, not the sum
                qty_expr = (shown if qty_expr and len(shown) <= 80
                            else ("" if qty is None else str(qty)))
            rows.append(BoqItemWorking(
                item=new, sort_order=w.sort_order, kind=w.kind,
                description=w.description, unit=w.unit, qty_expr=qty_expr,
                rate_expr=w.rate_expr, waste_expr=w.waste_expr, qty=qty,
                rate=w.rate, waste_percent=w.waste_percent, amount=amount))
            # the supplier quote a row cites is filed on the first offer
            # and stays there; the row keeps its figures
        if rows:
            BoqItemWorking.objects.bulk_create(rows)
    return order


@transaction.atomic
def split(t, data, actor):
    """Make the separate offers and close this one as replaced.
    Returns ([new tenders], error)."""
    if not svc.can_manage(actor):
        return None, "The QS team splits an offer."
    reason = blocked(t)
    if reason:
        return None, reason
    src = svc.boq_for(t)
    bills = _bills(src)
    offers, shared, mode, msg = _read(data, bills)
    if msg:
        return None, msg
    parts, msg = _shares(offers, bills, shared, mode)
    if msg:
        return None, msg
    doc = t.document
    rev = doc.current_revision
    rev_label = rev.rev_label if rev else ""
    by_value = mode == "VALUE"
    made = []
    # A lump-sum discount and the allowances the client named belong to the
    # whole offer. Copied to each new one they would be given twice, so they
    # are always shared by the value of each offer's own bills, the last
    # offer taking what is left so the parts add up to the cent.
    value_parts = [_value_part(offers, bills, n) for n in range(len(offers))]
    discount_left = t.discount_amount
    allowances = list(t.provisional_items.all().order_by("sort_order", "id"))
    allowance_left = {p.id: p.amount for p in allowances}
    for n, (o, part) in enumerate(zip(offers, parts)):
        last = n == len(offers) - 1
        new, msg = svc.create_tender({
            "site_id": doc.site_id, "client_name": t.client_name,
            "title": o["title"], "client_contact": t.client_contact,
            "scope": t.scope, "enquiry_date": t.enquiry_date,
            "due_date": t.due_date,
            "submit_our_format": t.submit_our_format,
            "currency": t.currency, "usd_shown": t.usd_shown,
            "offer_rate": t.offer_rate,
            "payment_terms": t.payment_terms,
            "client_provides": t.client_provides,
            "exclusions": t.exclusions, "variations": t.variations,
            "warranty_terms": t.warranty_terms,
            "note": f"Split from {doc.ref}"
                    + (f" {rev_label}" if rev_label else ""),
        }, actor)
        if msg:
            transaction.set_rollback(True)
            return None, msg
        new.validity_days = t.validity_days
        new.duration_days = t.duration_days
        new.extra_terms = t.extra_terms
        new.gst_percent = t.gst_percent
        new.prepared_by = t.prepared_by
        new.cost_note = t.cost_note
        new.assigned_to = t.assigned_to
        new.split_from, new.split_from_rev = t, rev_label
        if t.discount_amount:
            cut = (discount_left if last
                   else (t.discount_amount * value_parts[n]).quantize(
                       CENT, ROUND_HALF_UP))
            discount_left -= cut
            new.discount_amount = cut
            new.discount_label = t.discount_label
        new.save()
        for p in allowances:
            cut = (allowance_left[p.id] if last
                   else (p.amount * value_parts[n]).quantize(CENT,
                                                             ROUND_HALF_UP))
            allowance_left[p.id] -= cut
            TenderProvisionalItem.objects.create(
                tender=new, sort_order=p.sort_order, label=p.label,
                amount=cut)
        boq = Boq.objects.create(
            tender=new, currency=src.currency, split_rates=src.split_rates,
            mode=src.mode, claim_level=src.claim_level, created_by=actor)
        order, new_no = 0, 0
        for b in bills:
            if b["no"] in o["bills"]:
                new_no += 1
                order = _copy_bill(boq, b, new_no, Decimal("1"), order)
            elif b["no"] in shared:
                new_no += 1
                order = _copy_bill(boq, b, new_no, part, order)
        made.append(new)
        audit("tender", new.id, "TENDER_SPLIT_OUT", actor=actor,
              detail={"ref": new.document.ref, "from": doc.ref,
                      "rev": rev_label,
                      "bills": [b["name"][:80] for b in bills
                                if b["no"] in o["bills"]],
                      "shared": ("by value" if by_value else "in full")
                      if shared else "",
                      "part": str(part) if by_value and shared else ""})
    was = doc.status
    refs = ", ".join(x.document.ref for x in made)
    t.outcome_date = timezone.localdate()
    t.lost_reason = (f"Split into separate offers at the client's request: "
                     f"{refs}.")
    t.save(update_fields=["outcome_date", "lost_reason"])
    doc.status = "REPLACED"
    doc.save(update_fields=["status", "updated_at"])
    audit("tender", t.id, "TENDER_SPLIT", actor=actor, from_state=was,
          to_state="REPLACED",
          detail={"ref": doc.ref, "rev": rev_label, "into": refs,
                  "shared": ("by value" if by_value else "in full")
                  if shared else "none"})
    return made, None


def _value_part(offers, bills, n):
    """Offer n's part of the whole by the value of its own bills — for what
    is always shared by value (a discount, an allowance). Equal parts where
    nothing is priced yet."""
    by_no = {b["no"]: b["amount"] for b in bills}
    own = [sum((by_no[x] for x in o["bills"]), ZERO) for o in offers]
    total = sum(own, ZERO)
    if total <= 0:
        return Decimal("1") / len(offers)
    return own[n] / total


def links(t):
    """Where an offer came from and what it became, for the screen."""
    def row(x):
        return {"id": x.id, "ref": x.document.ref, "title": x.title,
                "status": x.document.status}
    out = {"split_from": None, "split_into": []}
    if t.split_from_id:
        out["split_from"] = {**row(t.split_from), "rev": t.split_from_rev}
    out["split_into"] = [row(x) for x in t.split_into.select_related(
        "document").order_by("id")]
    return out
