"""The approval summary of a tender, as an image (owner 2026-12-10).

To get an offer looked at, the QS team was taking a screenshot of the Offer
tab and sending it to the Director and the signatories on WhatsApp. A
screenshot is whatever happened to be on the screen: half a table, no
revision history, nothing to say whose step it is. This draws the same
picture on purpose — what is offered, what it costs, the markup, how the
price moved from revision to revision, who has approved it and who has not,
and what is still open — as one portrait image sized for a phone.

It is the tender's internal snapshot, so it carries cost and margin and says
so on its face: it is for the approvers and never for the client. Anyone who
can read the tender's cost side in Planet can make it. It reads and nothing
else.
"""
from decimal import Decimal

from django.utils import timezone

from . import tenders as svc

# The card is laid out as a phone screen: 360 points wide, text at the sizes
# a phone app uses, drawn at three pixels to the point. WhatsApp shows an
# image at the width of the screen, so the words are read without zooming.
WIDTH_PT = 360
ZOOM = 3
END_MARK = "Made in Planet"

LABEL = {"DRAFT": "Being priced", "PD_REVIEW": "With the Director",
         "SIGNATORY_REVIEW": "With the signatory",
         "CLEARED": "Cleared to submit", "ISSUED": "Submitted",
         "AWARDED": "Awarded", "LOST": "Lost", "WITHDRAWN": "Withdrawn",
         "CANCELLED": "Cancelled", "REPLACED": "Replaced",
         "TRANSFERRED": "Transferred"}
WAITING = ("PD_REVIEW", "SIGNATORY_REVIEW")


def _dec(v):
    try:
        return Decimal(str(v)) if v not in (None, "") else None
    except Exception:  # noqa: BLE001 — a stamp from an older release
        return None


def _money(v, places=2):
    if v is None:
        return "—"
    return f"{Decimal(v):,.{places}f}"


def _pct(v):
    v = _dec(v)
    return f"{v:.1f}%" if v is not None else ""


def _lines(text, limit):
    """The first lines of a block of text, each trimmed, for a card that
    must stay one screen tall."""
    rows = [" ".join(x.split()) for x in (text or "").splitlines()]
    rows = [x for x in rows if x]
    more = len(rows) - limit
    out = [x if len(x) <= 110 else x[:107].rstrip() + "…"
           for x in rows[:limit]]
    return out, max(more, 0)


def _name(u):
    return (u.full_name or u.username) if u is not None else ""


def _as_date(v):
    from datetime import date
    if isinstance(v, str):
        try:
            return date.fromisoformat(v[:10])
        except ValueError:
            return None
    return v


def _kept_markup(r, value):
    """The markup an issued revision went out at, worked from the copy kept
    of its bill — for revisions sent up before the markup was kept with
    them. Only from a copy taken AT issue: one taken later may already hold
    a bill that had moved on, and a markup worked from it would be a guess
    presented as a record."""
    ti = getattr(r, "tender_issue", None)
    if ti is None or not ti.at_issue or value is None:
        return ""
    cost = Decimal("0")
    for ln in ti.lines or []:
        if ln.get("is_heading") or ln.get("is_discount"):
            continue
        unit, labour = _dec(ln.get("unit_cost")), _dec(ln.get("labour_cost"))
        qty = _dec(ln.get("qty"))
        if qty is None or (unit is None and labour is None):
            continue
        cost += qty * ((unit or 0) + (labour or 0))
    rate = _dec((r.payload or {}).get("offer_rate"))
    priced = value / rate if rate else value
    if cost <= 0:
        return ""
    return _pct((priced - cost) / cost * 100)


def revisions(t, snap):
    """Every revision, oldest first: its value, how that moved from the one
    before, the markup it went up at, who priced it and where it stands.

    The value is the one fixed when the revision was sent up. The markup is
    kept from then too, from the day this was built; an older revision that
    was never sent up again shows its value only. The current revision reads
    the live snapshot, which is what the approver is looking at."""
    doc = t.document
    rows, before = [], None
    for r in (doc.revisions.select_related("created_by", "tender_issue")
              .order_by("id")):
        p = r.payload or {}
        current = r.id == doc.current_revision_id
        value = _dec(p.get("value"))
        markup = _pct(p.get("markup_percent"))
        if current:
            value = snap["offer_value"] if snap["offer_value"] is not None \
                else value
            markup = _pct(snap["markup_percent"]) or markup
        if not markup and r.issued_at is not None:
            markup = _kept_markup(r, value)
        change = ""
        if value is not None and before is not None and value != before:
            d = value - before
            change = f"{'+' if d > 0 else '−'}{_money(abs(d), 0)}"
        if r.issued_at is not None:
            state = f"Issued {timezone.localtime(r.issued_at):%d %b}"
        elif current:
            state = LABEL.get(doc.status, doc.status)
        else:
            state = "Superseded"
        rows.append({"label": r.rev_label, "value": _money(value),
                     "has_value": value is not None, "change": change,
                     "markup": markup,
                     "by": _name(r.created_by) if r.created_by_id else "",
                     "on": timezone.localtime(r.created_at).date(),
                     "state": state, "current": current,
                     "note": " ".join((p.get("note") or "").split())[:90]})
        if value is not None:
            before = value
    return rows


def steps(t):
    """Priced, reviewed by the Director, cleared by a signatory — each with
    its name and day from the approval record, or pending."""
    doc = t.document
    rev = doc.current_revision
    out = [{"label": "Priced", "who": "", "on": None, "done": False},
           {"label": "Director's review", "who": "", "on": None,
            "done": False},
           {"label": "Signatory's clearance", "who": "", "on": None,
            "done": False}]
    if rev is None:
        return out
    p = rev.payload or {}
    sent = p.get("sent_for_approval_on")
    out[0].update(who=_name(rev.created_by) if rev.created_by_id else "",
                  on=(_as_date(sent)
                      or timezone.localtime(rev.created_at).date()),
                  done=doc.status != "DRAFT" or rev.issued_at is not None)
    if rev.issued_at is not None:
        so = svc.signoff(t)
        out[1].update(who=so["reviewed_by"], done=bool(so["reviewed_by"]))
        out[2].update(who=so["approved_by"], done=bool(so["approved_by"]))
        return out
    trail = svc._approvals(t, rev)
    for row, key in ((out[1], "reviewed_by"), (out[2], "approved_by")):
        a = trail[key]
        if a is not None:
            row.update(who=_name(a.actor) if a.actor_id else "",
                       on=timezone.localtime(a.at).date(), done=True)
    # the step it is waiting at now
    waiting = {"PD_REVIEW": 1, "SIGNATORY_REVIEW": 2}.get(doc.status)
    if waiting is not None:
        out[waiting]["waiting"] = True
    return out


def open_points(t):
    """What an approver should know is unresolved: points the bill check
    still has open, and questions put to the client and not answered.

    The rule points are worked from the bill as it stands rather than read
    from what the Bill check tab last saved, so a bill nobody has opened that
    tab on is not reported clean. Nothing is written."""
    from . import bill_check
    from .models import TenderQueryItem
    out = []
    try:
        _boq, items = bill_check.bill_items(t)
        decided = set(t.flags.filter(source="RULE").exclude(status="OPEN")
                      .values_list("key", flat=True))
        n = sum(1 for s in bill_check.rule_specs(items)
                if s["key"] not in decided)
        n += t.flags.filter(source="CLAUDE", status="OPEN").count()
    except Exception:  # noqa: BLE001 — the card is not held up for a count
        n = t.flags.filter(status="OPEN").exclude(source="ALT").count()
    if n:
        out.append(f"{n} bill-check point{'' if n == 1 else 's'} open")
    asked = [i for i in TenderQueryItem.objects.filter(
        query__tender=t, query__issued_at__isnull=False)]
    waiting = sum(1 for i in asked if not i.is_answered)
    if waiting:
        out.append(f"{waiting} quer{'y' if waiting == 1 else 'ies'} with the "
                   "client unanswered")
    return out


def context(t, user=None):
    doc = t.document
    snap = svc.snapshot(t)
    rev = doc.current_revision
    today = timezone.localdate()
    due = ""
    if t.due_date and doc.status in svc.WORKING_STATUSES:
        n = (t.due_date - today).days
        due = ("due today" if n == 0
               else f"{n} day{'' if n == 1 else 's'} left" if n > 0
               else f"{-n} day{'' if n == -1 else 's'} overdue")
    ccy = t.currency
    cost_ccy = snap["cost_currency"] or ccy
    priced = (snap["offer_value_usd"] if snap["dual"]
              else snap["offer_value"])
    terms, terms_more = _lines(t.payment_terms, 2)
    basis, basis_more = _lines(t.cost_note, 2)
    return {
        "ref": doc.ref, "rev": rev.rev_label if rev else "",
        "title": " ".join((t.title or "").split()),
        "client": t.client_name, "site": doc.site.code if doc.site_id else "",
        "due_date": t.due_date, "due_note": due,
        "overdue": due.endswith("overdue"),
        "status": doc.status,
        "status_label": LABEL.get(doc.status, doc.status),
        "waiting": doc.status in WAITING,
        "carried_by": _name(t.assigned_to) if t.assigned_to_id else "",
        "currency": ccy, "cost_currency": cost_ccy,
        "offer_value": _money(snap["offer_value"]),
        "has_value": snap["offer_value"] is not None,
        # an MVR offer priced in dollars: the dollar side the markup is on
        "dual": snap["dual"],
        "offer_value_usd": _money(snap["offer_value_usd"]),
        "offer_rate": snap["offer_rate"],
        "cost": _money(snap["estimated_cost"]),
        "has_cost": bool(snap["estimated_cost"]),
        "markup_percent": _pct(snap["markup_percent"]),
        "markup": _money(snap["markup"]),
        "margin_percent": _pct(snap["margin_percent"]),
        "thin": (snap["markup_percent"] is not None
                 and snap["markup_percent"] < 0),
        "costed_lines": snap["costed_lines"],
        "priced_lines": snap["priced_lines"],
        "part_costed": (snap["costed_lines"] or 0) < (snap["priced_lines"]
                                                       or 0),
        "discount": (_money(snap["discount"]) if snap["discount"] else ""),
        "gst_percent": snap["gst_percent"],
        "gst": _money(snap["gst"]) if snap["gst"] else "",
        "grand_total": _money(snap["grand_total"]),
        "priced_on": priced is not None,
        "revisions": revisions(t, snap),
        # a bill divided into several BOQs: what each comes to and its
        # markup, in the currency the bill is priced in
        "packages": [{"name": p["name"],
                      "amount": _money(p["amount"]) if p["lines"] else "—",
                      "markup": _pct(p["markup_percent"]),
                      "who": p["assigned_to"],
                      "note": ("nothing in it yet" if not p["lines"]
                               else "priced" if p["priced"]
                               else "being priced")
                      + ("" if p["costed_lines"] == p["priced_lines"]
                         else f" · {p['costed_lines']} of "
                              f"{p['priced_lines']} lines costed")}
                     for p in snap["packages"]],
        "steps": steps(t),
        "open_points": open_points(t),
        "terms": terms, "terms_more": terms_more,
        "basis": basis, "basis_more": basis_more,
        "made_at": timezone.localtime(),
        "made_by": _name(user) if user is not None else "",
        "end_mark": END_MARK, "width_pt": WIDTH_PT,
    }


def png(t, user=None):
    """The card as PNG bytes, 1080 pixels wide and as tall as its content."""
    import fitz  # PyMuPDF

    from . import pdf as pdf_mod
    from .views_commercial import pdf_bytes
    ctx = {**context(t, user), "logo_src": pdf_mod.logo_src(),
           "co": pdf_mod.company_info()}
    doc = fitz.open(stream=pdf_bytes("pdf/tender_approval_card.html", ctx),
                    filetype="pdf")
    try:
        page = doc[0]
        # The page is cut tall; the card ends at its last line.
        hits = page.search_for(END_MARK)
        bottom = (max(r.y1 for r in hits) + 14) if hits else page.rect.height
        clip = fitz.Rect(0, 0, page.rect.width,
                         min(bottom, page.rect.height))
        pix = page.get_pixmap(matrix=fitz.Matrix(ZOOM, ZOOM), clip=clip,
                              alpha=False)
        return pix.tobytes("png")
    finally:
        doc.close()

