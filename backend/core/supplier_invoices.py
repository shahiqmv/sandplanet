"""Suppliers' tax invoices for purchases made through Planet (accounts
2026-11-29).

Planet posts a purchase from its order, when it is authorised. The books
want the supplier's own document: MIRA's input tax statement lists each tax
invoice by its number, date and the supplier's TIN, and what the purchase
really cost is what the invoice says — a price that moved, a discount given
at the counter. So accounts enter the invoice here against the purchase it
is for, and the posting rule (core/posting.py, "Local purchases") takes the
cost and the input tax from it.

A "purchase" is one vendor row of a PR — one supplier, one order — as
Planet's cost ledger holds it: its cost and GST at authorisation, and what
has been paid.
"""
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from django.db.models import Min, Sum
from django.utils import timezone

from . import ledger
from .audit import audit
from .ledger import ZERO, q2
from .models import (CostPosting, DocumentLine, JournalEntry, Supplier,
                     SupplierInvoice)

STATES = ("awaiting", "part", "invoiced")


def _key(name):
    return " ".join((name or "").lower().split())


def _suppliers():
    # one of a name: the active record, and of two the older, wins
    return {_key(s.name): s
            for s in Supplier.objects.order_by("is_active", "-id")}


def _orders(line_ids=None):
    """{vendor row id: what Planet's cost ledger holds for it}."""
    qs = CostPosting.objects.filter(source="PR", document_line__isnull=False,
                                    state__in=("INCURRED", "PAID"))
    if line_ids is not None:
        qs = qs.filter(document_line_id__in=line_ids)
    out = {}
    for r in (qs.values("document_line_id", "document_id", "state",
                        "is_stock_pool", "currency")
              .annotate(s=Sum("amount"), first=Min("posted_on"))):
        o = out.setdefault(r["document_line_id"], {
            "line": r["document_line_id"], "document": r["document_id"],
            "currency": (r["currency"] or "MVR").upper(), "net": ZERO,
            "gst": ZERO, "paid": ZERO, "authorised_on": None})
        if r["state"] == "PAID":
            o["paid"] += r["s"]
        else:
            o["gst" if r["is_stock_pool"] else "net"] += r["s"]
            if o["authorised_on"] is None or r["first"] < o["authorised_on"]:
                o["authorised_on"] = r["first"]
    # a purchase reversed in full is no purchase
    return {k: o for k, o in out.items() if o["net"] > 0}


def _invoice(inv, entries=None):
    j = (entries or {}).get(f"PINV:{inv.id}")
    return {
        "id": inv.id, "invoice_no": inv.invoice_no,
        "invoice_date": inv.invoice_date, "currency": inv.currency,
        "net": inv.net, "gst": inv.gst, "total": inv.total,
        "tax_invoice_held": inv.tax_invoice_held, "final": inv.final,
        "note": inv.note,
        "attachment": inv.attachment.url if inv.attachment else None,
        "entered_by": inv.entered_by.full_name if inv.entered_by_id else "",
        "entered_at": inv.created_at, "is_void": inv.is_void,
        "void_reason": inv.void_reason,
        "entry": j.id if j else None, "entry_ref": j.ref if j else "",
    }


def purchases(params):
    """Planet's purchases and the invoices entered against them, for the
    Purchase invoices page: {rows, total, offset, limit, counts}."""
    orders = _orders()
    lines = {ln.id: ln for ln in DocumentLine.objects.filter(
        id__in=list(orders)).select_related("revision__document__site")}
    by_line = defaultdict(list)
    for inv in (SupplierInvoice.objects.filter(document_line_id__in=list(orders))
                .select_related("entered_by").order_by("invoice_date", "id")):
        by_line[inv.document_line_id].append(inv)
    sup = _suppliers()
    q = _key(params.get("q"))
    want = params.get("state") or ""
    rows, counts = [], {s: 0 for s in STATES}
    owed = {s: defaultdict(lambda: ZERO) for s in STATES}
    for line_id, o in orders.items():
        ln = lines.get(line_id)
        if ln is None:
            continue
        doc = ln.revision.document
        live = [i for i in by_line[line_id] if not i.is_void]
        inv_net = sum((i.net for i in live), ZERO)
        inv_gst = sum((i.gst for i in live), ZERO)
        if not live:
            state = "awaiting"
        elif any(i.final for i in live) or inv_net >= o["net"]:
            state = "invoiced"
        else:
            state = "part"
        vendor = (ln.vendor or "").strip()
        s = sup.get(_key(vendor))
        if q:
            hay = _key(" ".join([vendor, doc.ref, ln.po_ref or "",
                                 doc.site.code if doc.site_id else ""]
                                + [i.invoice_no for i in by_line[line_id]]))
            if not all(w in hay for w in q.split()):
                continue
        counts[state] += 1
        owed[state][o["currency"]] += o["net"] + o["gst"]
        if want in STATES and state != want:
            continue
        total = o["net"] + o["gst"]
        rows.append({
            "line": line_id, "pr": doc.ref, "pr_id": doc.id,
            "site": doc.site.code if doc.site_id else "",
            "vendor": vendor, "supplier": s.id if s else None,
            "tin": s.tin if s else "", "reg_no": s.reg_no if s else "",
            "po_ref": ln.po_ref or "",
            "currency": o["currency"], "net": o["net"], "gst": o["gst"],
            "total": total, "authorised_on": o["authorised_on"],
            "paid": o["paid"], "state": state,
            "invoiced_net": inv_net, "invoiced_gst": inv_gst,
            "invoiced_total": inv_net + inv_gst,
            # what the invoices came to against the order, once it is all in
            "difference": (inv_net + inv_gst - total
                           if state == "invoiced" else None),
            "invoices": by_line[line_id],
        })
    rows.sort(key=lambda r: (r["authorised_on"], r["line"]), reverse=True)
    try:
        limit = max(1, min(int(params.get("limit") or 50), 200))
        offset = max(0, int(params.get("offset") or 0))
    except (TypeError, ValueError):
        limit, offset = 50, 0
    page = rows[offset:offset + limit]
    keys = [f"PINV:{i.id}" for r in page for i in r["invoices"]]
    entries = {j.source_ref: j for j in JournalEntry.objects.filter(
        kind="AUTO", status="POSTED", source_type="P_PR",
        source_ref__in=keys, reversed_by__isnull=True)}
    for r in page:
        r["invoices"] = [_invoice(i, entries) for i in r["invoices"]]
    return {"rows": page, "total": len(rows), "offset": offset,
            "limit": limit, "counts": counts,
            "value": {s: dict(owed[s]) for s in STATES}}


def _flag(v, default=False):
    if v is None or v == "":
        return default
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _money(v, what):
    try:
        d = Decimal(str(v if v not in (None, "") else "0").replace(",", ""))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{what} is not a number.") from None
    return q2(d)


def enter(data, actor, attachment=None):
    """Enter a supplier's tax invoice against a purchase. Returns
    (invoice, error)."""
    try:
        line_id = int(data.get("line"))
    except (TypeError, ValueError):
        return None, "Say which purchase the invoice is for."
    o = _orders([line_id]).get(line_id)
    ln = (DocumentLine.objects.filter(pk=line_id)
          .select_related("revision__document").first())
    if o is None or ln is None:
        return None, ("That purchase is not in Planet's cost ledger — it has "
                      "not been authorised, or it was reversed.")
    number = " ".join(str(data.get("invoice_no") or "").split())[:60]
    if not number:
        return None, "Give the invoice number as the supplier printed it."
    on = ledger._as_date(data.get("invoice_date"))
    if on is None:
        return None, "Give the date on the invoice."
    if on > timezone.localdate():
        return None, "The invoice is dated in the future."
    if (msg := ledger.check_date(on, "AUTO")):
        return None, msg
    try:
        net = _money(data.get("net"), "The amount before GST")
        gst = _money(data.get("gst"), "The GST")
    except ValueError as exc:
        return None, str(exc)
    if net <= 0:
        return None, "Give the invoice amount before GST."
    if gst < 0:
        return None, "GST can't be negative."
    if gst > net:
        return None, "The GST is more than the amount it is charged on."
    vendor = (ln.vendor or "")[:160]
    sup = _suppliers().get(_key(vendor))
    same = SupplierInvoice.objects.filter(is_void=False,
                                          invoice_no__iexact=number)
    for other in same.select_related("document"):
        if _key(other.vendor) == _key(vendor) or (
                sup is not None and other.supplier_id == sup.id):
            return None, (f"Invoice {number} from {vendor.strip()} is already "
                          f"entered, against {other.document.ref}.")
    held = _flag(data.get("tax_invoice_held"), default=gst > 0)
    inv = SupplierInvoice.objects.create(
        document=ln.revision.document, document_line=ln, supplier=sup,
        vendor=vendor, invoice_no=number, invoice_date=on,
        currency=o["currency"], net=net, gst=gst, total=net + gst,
        tax_invoice_held=held if gst else False,
        final=not _flag(data.get("more_to_come")),
        note=str(data.get("note") or "").strip()[:300],
        attachment=attachment, entered_by=actor)
    audit("supplier_invoice", inv.id, "SUPPLIER_INVOICE_ENTERED", actor=actor,
          detail={"pr": inv.document.ref, "vendor": vendor.strip(),
                  "invoice_no": number, "date": on.isoformat(),
                  "total": str(inv.total), "order": str(o["net"] + o["gst"])})
    return inv, None


def void(inv, actor, reason):
    """Take an invoice out — entered against the wrong purchase, or with the
    wrong figures. Its entry is reversed by the posting rule."""
    reason = " ".join(str(reason or "").split())[:300]
    if inv.is_void:
        return "That invoice has already been voided."
    if not reason:
        return "Say why the invoice is being voided."
    if (msg := ledger.check_date(inv.invoice_date, "REVERSAL")):
        return msg
    inv.is_void, inv.void_reason = True, reason
    inv.voided_by, inv.voided_at = actor, timezone.now()
    inv.save(update_fields=["is_void", "void_reason", "voided_by",
                            "voided_at"])
    audit("supplier_invoice", inv.id, "SUPPLIER_INVOICE_VOIDED", actor=actor,
          detail={"pr": inv.document.ref, "invoice_no": inv.invoice_no,
                  "reason": reason})
    return None


def post_now(actor):
    """Carry the change into the books at once, where the purchases rule is
    on. Returns a note for the screen if it could not be."""
    from . import posting
    if "purchases" not in posting.rules_on():
        return ("The Local purchases rule is switched off, so nothing is "
                "posted until it is switched on.")
    try:
        posting.run(["purchases"], actor, commit=True)
    except Exception:                          # noqa: BLE001 — never lose the entry
        return "Saved. It will reach the books with the next posting run."
    return ""
