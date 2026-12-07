"""Price help for the QS pricing a bill (owner 2026-12-01).

Pricing a tender, the QS kept chasing Purchasing and vendors for the price of
small things — screws, nails, plywood — that the company buys every week. The
prices are already on file: every local purchase is a supplier's quotation
entered line by line on its purchase request, and every import order carries
its unit prices. This searches both and says who sold the thing, when, and
for how much.

It reads and nothing else: it prices no line and changes no record.
"""
from decimal import Decimal

from django.db.models import Q
from django.db.models.functions import Coalesce

# Those who price a tender, and those who already read every purchase.
ROLES = ("QS", "DIRECTOR", "ADMIN", "SIGNATORY", "FINANCE")

PAGE = 50
# A PR in one of these has been approved by the Director: the quote on it is
# what was bought, not only what was asked.
BOUGHT = ("APPROVED", "AUTHORISED", "PAYMENT_PROCESSING", "PAID_PO_ISSUED",
          "CLOSED")
ORDERED = ("AUTHORISED", "CLOSED")


def can_use(user):
    return user.role in ROLES


def words(q):
    """The search as words, each of which must be found. A plural is looked
    for by its singular — people type "screws" and suppliers write "screw"."""
    out = []
    for w in (q or "").lower().split()[:6]:
        w = w.strip(",;:()")
        if len(w) > 3:
            if w.endswith(("xes", "ches", "shes", "sses")):
                w = w[:-2]
            elif w.endswith("s") and not w.endswith("ss"):
                w = w[:-1]
        if w:
            out.append(w)
    return out


def _local(ws):
    """Lines of suppliers' quotations on purchase requests."""
    from .models import QuotationLine
    qs = (QuotationLine.objects
          .filter(rate__gt=0, quotation__document__is_void=False)
          .select_related("quotation__supplier", "quotation__document__site",
                          "mr_line__item")
          # Purchasing rarely types the quote's own date; the request's will do
          .annotate(on=Coalesce("quotation__quote_date",
                                "quotation__document__doc_date")))
    for w in ws:
        qs = qs.filter(
            Q(supplier_desc__icontains=w)
            | Q(mr_line__item__description__icontains=w)
            | Q(mr_line__item__brand__icontains=w)
            | Q(mr_line__item__code__iexact=w)
            | Q(mr_line__free_text_desc__icontains=w)
            | Q(quotation__supplier__name__icontains=w))
    return qs.order_by("-on", "-id")


def _imports(ws):
    """Lines of import orders, at the supplier's price in the order's
    currency. A line folded into freight or dropped is left at zero and is
    not a price."""
    from .models import ImportOrderLine
    qs = (ImportOrderLine.objects
          .filter(unit_price__gt=0, order_qty__gt=0,
                  order__document__is_void=False)
          .exclude(order__document__status="CANCELLED")
          .select_related("order__supplier", "order__document__site", "item"))
    for w in ws:
        qs = qs.filter(
            Q(free_text_desc__icontains=w)
            | Q(item__description__icontains=w)
            | Q(item__brand__icontains=w)
            | Q(item__code__iexact=w)
            | Q(spec__icontains=w)
            | Q(order__supplier__name__icontains=w))
    return qs.order_by("-order__document__doc_date", "-id")


def _landed(line_ids):
    """What an imported line cost per unit by the time it reached the store,
    in rufiyaa — freight, duty and clearing in. Known only once received."""
    from .models import StockLot
    got = {}
    for lot in StockLot.objects.filter(source_ipr_line_id__in=line_ids):
        qty, value = got.get(lot.source_ipr_line_id, (Decimal("0"),
                                                      Decimal("0")))
        got[lot.source_ipr_line_id] = (
            qty + lot.qty_received,
            value + lot.qty_received * lot.unit_landed_cost)
    return {k: (value / qty).quantize(Decimal("0.01"))
            for k, (qty, value) in got.items() if qty}


def _url(f):
    """Where to open a filed document, or None. A file the storage cannot
    give a link for is left out rather than failing the whole search."""
    if not f:
        return None
    try:
        return f.url
    except Exception:  # noqa: BLE001 — a link is a nicety, never a failure
        return None


def _local_row(ql):
    q = ql.quotation
    doc = q.document
    item = ql.mr_line.item if ql.mr_line_id and ql.mr_line.item_id else None
    discount = ""
    if q.discount_percent:
        discount = f"less {q.discount_percent:f}".rstrip("0").rstrip(".") + "%"
    elif q.discount_amount:
        discount = "less a discount on the quote"
    return {
        "key": f"L{ql.id}", "source": "LOCAL", "date": ql.on,
        "description": ql.supplier_desc,
        "item": item.description if item else "",
        "item_code": item.code if item else "",
        "unit": ql.unit or (ql.mr_line.unit if ql.mr_line_id else ""),
        "qty": ql.qty, "price": ql.rate,
        "currency": (q.currency or "MVR").upper(),
        "plus_gst": bool(q.gst_applicable), "discount": discount,
        "supplier": q.supplier.name, "ref": doc.ref,
        "site": doc.site.code if doc.site_id else "",
        "state": ("Bought" if ql.awarded and doc.status in BOUGHT
                  else "Quoted"),
        "landed_mvr": None,
        # the supplier's own quote, as Purchasing filed it on the request
        "file_url": _url(q.file), "file_label": "Supplier quote",
    }


def _import_row(ln, landed):
    doc = ln.order.document
    return {
        "key": f"I{ln.id}", "source": "IMPORT", "date": doc.doc_date,
        "description": ln.free_text_desc or (ln.item.description
                                             if ln.item_id else ""),
        "item": ln.item.description if ln.item_id and ln.free_text_desc else "",
        "item_code": ln.item.code if ln.item_id else "",
        "unit": ln.unit or (ln.item.unit if ln.item_id else ""),
        "qty": ln.order_qty, "price": ln.unit_price,
        "currency": (ln.order.order_currency or "USD").upper(),
        "plus_gst": False, "discount": "",
        "supplier": ln.order.supplier.name, "ref": doc.ref,
        "site": doc.site.code if doc.site_id else "",
        "state": "Imported" if doc.status in ORDERED else "Import quote",
        "landed_mvr": landed.get(ln.id),
        "spec": ln.spec,
        # for an import the supplier's quote is its proforma invoice
        "file_url": _url(ln.order.proforma_invoice),
        "file_label": "Proforma invoice",
    }


def search(q, source="", offset=0, limit=PAGE):
    """Prices on file for whatever `q` describes, newest first.

    `source` narrows to "local" purchases or "import" orders. Nothing is
    returned for fewer than two letters: the answer to "s" is every purchase
    the company has made.
    """
    ws = words(q)
    if not ws or len("".join(ws)) < 2:
        return {"results": [], "total": 0, "offset": 0, "more": False}
    offset = max(int(offset or 0), 0)
    take = offset + limit
    rows, total = [], 0
    if source != "import":
        local = _local(ws)
        total += local.count()
        rows += [_local_row(x) for x in local[:take]]
    if source != "local":
        imp = _imports(ws)
        total += imp.count()
        lines = list(imp[:take])
        landed = _landed([x.id for x in lines])
        rows += [_import_row(x, landed) for x in lines]
    # each list is newest first; the two together are put in one order
    rows.sort(key=lambda r: (r["date"].toordinal() if r["date"] else 0),
              reverse=True)
    page = rows[offset:take]
    return {"results": page, "total": total, "offset": offset,
            "more": offset + len(page) < total}
