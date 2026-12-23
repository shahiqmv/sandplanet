"""Receivables — the money-in ledger on top of the certified claims (IPCs).

Every certified/paid ProgressClaim carries a tax-invoice number, an amount
(net-to-pay incl. GST from the claim waterfall) and, from the project's client
credit period, a due date. This module turns those into:

  * per-invoice outstanding balances + due dates,
  * an aging analysis (current / 1-30 / 31-60 / 61-90 / 90+ days overdue),
  * a per-client statement of account (invoices raised vs. money received,
    with a running balance).

A "client" is a Site (contracts sit on projects within a site). Contracts are
USD, so receivables are USD — no FX. Read-only: nothing here mutates data.
"""
from datetime import timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from . import billing
from .commercial import _q2, claim_valuation
from .models import ClientReceipt, ManualInvoice, ProgressClaim, Site

ZERO = Decimal("0")


def _today():
    return timezone.localdate()


def invoice_date(claim):
    """The tax-invoice date — when the claim was certified (fallback: raised)."""
    if claim.certified_at:
        return timezone.localtime(claim.certified_at).date()
    return claim.created_at.date() if claim.created_at else _today()


def due_date(claim):
    """When this invoice falls due = issue date + the client's credit period.
    No credit period recorded → due on issue."""
    days = claim.project.client_credit_days or 0
    return invoice_date(claim) + timedelta(days=days)


def invoiced_amount(claim):
    """The invoice value (net to pay incl. GST) from the claim waterfall."""
    return _q2(claim_valuation(claim)["waterfall"]["net_to_pay"])


def _received_by_claim(claim_ids):
    rows = (ClientReceipt.objects.filter(claim_id__in=claim_ids)
            .values("claim_id").annotate(s=Sum("amount")))
    return {r["claim_id"]: (r["s"] or ZERO) for r in rows}


def _received_by_manual(mi_ids):
    rows = (ClientReceipt.objects.filter(manual_invoice_id__in=mi_ids)
            .values("manual_invoice_id").annotate(s=Sum("amount")))
    return {r["manual_invoice_id"]: (r["s"] or ZERO) for r in rows}


def _site_contract_currency(site):
    """The currency a client's statement is drawn in.

    A statement is one client, one column of money, so where a site's
    projects disagree the most common wins and the aging report — which
    splits per (site, currency) — remains the place that shows both."""
    from collections import Counter

    from .models import Project

    # the projects billed to this client, wherever the work is done
    seen = Counter(contract_currency(p) for p in
                   billing.billed_to(Project.objects.all(), site.id, via="")
                   .select_related("boq"))
    if not seen:
        return "USD"
    return seen.most_common(1)[0][0]


def contract_currency(project):
    """What a project's contract is priced in.

    The BOQ, and only the BOQ: what a contract is priced in is agreed with
    the client case by case, so it belongs to the project, not the site. It
    used to be read off Site.currency, which sat on its MVR default on every
    site and was shown in no screen — so every USD claim in the ledger was
    reported as MVR (owner 2026-09-01). A project with no BOQ has no contract
    recorded and nothing billed against it; USD is the house default."""
    boq = getattr(project, "boq", None)
    if boq is not None and boq.currency:
        return boq.currency
    return "USD"


def _invoice_claims(site_id=None, work_site_id=None):
    """Certified/paid claims that carry a tax invoice (the receivables), newest
    invoice first is not needed — callers sort as they wish."""
    qs = (ProgressClaim.objects
          .filter(status__in=["CERTIFIED", "PAID"])
          .exclude(invoice_no="")
          # billed through manual invoices: those are the receivables
          .exclude(billing_invoices__is_void=False)
          .select_related("project", "project__site",
                          "project__bill_to_site"))
    if site_id is not None:
        qs = billing.billed_to(qs, site_id)
    if work_site_id is not None:
        qs = qs.filter(project__site_id=work_site_id)
    return list(qs)


def _manual_invoices(site_id=None, work_site_id=None):
    """Non-void manual invoices (historical + Planet-issued) — receivables that
    didn't come through the claim flow."""
    # A superseded invoice is not dropped from history, but it is no longer
    # owed: the claim that took it over is the receivable, and counting both
    # would have the client owing the same money twice.
    # Only an approved invoice is owed: a draft, one waiting for a Director,
    # or one reopened for a revision is not (owner 2026-10-31).
    qs = (ManualInvoice.objects.filter(is_void=False, status="APPROVED",
                                       superseded_at__isnull=True)
          .select_related("project", "project__site",
                          "project__bill_to_site", "bill_to_site"))
    if site_id is not None:
        # the invoice's own company first, then the project's
        qs = billing.billed_to(qs, site_id, invoice="")
    if work_site_id is not None:
        qs = qs.filter(project__site_id=work_site_id)
    return list(qs)


def invoice_links(source, ident, manual=None):
    """Where an invoice's documents open from. A claim's tax invoice and its
    payment certificate are generated on demand; a Planet-issued manual
    invoice likewise; a historical one only has whatever was scanned in.
    Finance had the ledger line but no way to open the invoice behind it
    (owner 2026-09-30)."""
    if source == "CLAIM":
        return {"pdf_url": f"/api/v1/claims/{ident}/invoice.pdf",
                "ipc_url": f"/api/v1/claims/{ident}/ipa.pdf",
                "attachment_url": None}
    issued = manual is not None and manual.origin == "ISSUED"
    return {"pdf_url": (f"/api/v1/receivables/manual-invoices/{ident}.pdf"
                        if issued else None),
            "ipc_url": None,
            "attachment_url": (manual.attachment.url
                               if manual is not None and manual.attachment
                               else None)}


def invoice_rows(site_id=None, as_of=None, only_outstanding=False,
                 work_site_id=None):
    """One row per tax invoice — from certified claims AND manual invoices —
    with amount / received / outstanding and its aging bucket relative to
    `as_of` (default today).

    `site_id` asks by who OWES it: the client's account, which is what a
    statement, a receipt and the aging by client are about. `work_site_id`
    asks by where the WORK is — the project's own site, its cost centre —
    which is what a report by site means: an invoice addressed to another
    of the owner's companies is still that site's revenue and its money to
    collect (owner 2026-12-23)."""
    as_of = as_of or _today()
    claims = _invoice_claims(site_id, work_site_id)
    manual = _manual_invoices(site_id, work_site_id)
    rc = _received_by_claim([c.id for c in claims])
    rm = _received_by_manual([m.id for m in manual])
    rows = []

    def _add(source, ident, invoice_no, ref, claim_type, project, inv_date,
             dd, amt, got, currency="USD", manual=None):
        out = amt - got
        if only_outstanding and out <= 0:
            return
        overdue = (as_of - dd).days
        rows.append({
            "source": source,
            "claim_id": ident if source == "CLAIM" else None,
            "manual_invoice_id": ident if source == "MANUAL" else None,
            "invoice_no": invoice_no, "ref": ref, "claim_type": claim_type,
            "project_id": project.id, "project_code": project.code,
            "project_title": project.title,
            # the CLIENT's site — the account the money is owed on — which
            # is the project's own unless it is billed to another's
            "site_id": (billing.invoice_client_site_id(manual)
                        if manual is not None
                        else billing.client_site_id(project)),
            "project_site_code": project.site.code,
            "client": (billing.invoice_client_name(manual)
                       if manual is not None
                       else billing.client_name(project)),
            "invoice_date": inv_date, "due_date": dd,
            "days_overdue": max(overdue, 0),
            "amount": amt, "received": got, "outstanding": out,
            "currency": currency,
            "bucket": _bucket(overdue),
            "status": "PAID" if out <= 0 else (
                "OVERDUE" if overdue > 0 else "CURRENT"),
            **invoice_links(source, ident, manual),
        })

    for c in claims:
        # A certified claim bills in the CONTRACT's currency — an MVR project
        # (MRA) must not have its invoices counted as USD (audit 2026-08-28;
        # the manual-invoice path already carried its currency, this one did
        # not). Read from the BOQ: reading it from the site had every claim
        # in the ledger labelled MVR, because no site's currency was ever set
        # off its MVR default (owner 2026-09-01).
        _add("CLAIM", c.id, c.invoice_no, c.ref, c.claim_type, c.project,
             invoice_date(c), due_date(c), invoiced_amount(c),
             _q2(rc.get(c.id, ZERO)),
             currency=contract_currency(c.project))
    for m in manual:
        _add("MANUAL", m.id, m.invoice_no, m.invoice_no, m.origin, m.project,
             m.invoice_date, m.effective_due_date, _q2(m.amount),
             _q2(rm.get(m.id, ZERO)), currency=(m.currency or "USD"),
             manual=m)
    rows.sort(key=lambda r: (r["due_date"], r["invoice_no"]))
    return rows


BUCKETS = ["current", "d1_30", "d31_60", "d61_90", "d90p"]
BUCKET_LABELS = {
    "current": "Not yet due", "d1_30": "1–30 days", "d31_60": "31–60 days",
    "d61_90": "61–90 days", "d90p": "Over 90 days",
}


def _bucket(overdue_days):
    if overdue_days <= 0:
        return "current"
    if overdue_days <= 30:
        return "d1_30"
    if overdue_days <= 60:
        return "d31_60"
    if overdue_days <= 90:
        return "d61_90"
    return "d90p"


def _empty_buckets():
    return {b: ZERO for b in BUCKETS}


def aging(as_of=None, site_id=None):
    """Aging analysis of every outstanding invoice, grouped by client (site),
    with per-bucket columns and a grand total."""
    as_of = as_of or _today()
    rows = invoice_rows(site_id=site_id, as_of=as_of, only_outstanding=True)
    clients = {}
    for r in rows:
        # An MVR project's invoices never mix into USD sums (owner
        # 2026-08-27, the MRA case) — a client row is per (site, currency).
        key = (r["site_id"], r["currency"])
        c = clients.setdefault(key, {
            "site_id": r["site_id"], "currency": r["currency"],
            **_empty_buckets(), "total": ZERO, "invoices": 0})
        c[r["bucket"]] += r["outstanding"]
        c["total"] += r["outstanding"]
        c["invoices"] += 1
    # attach client names + sort by exposure
    sites = {s.id: s for s in Site.objects.filter(
        id__in=[k[0] for k in clients])}
    client_rows = []
    for (sid, _cur), c in clients.items():
        s = sites.get(sid)
        c["client"] = (s.client_name.strip() if s and s.client_name.strip()
                       else (s.name if s else "—"))
        c["site_code"] = s.code if s else "—"
        client_rows.append(c)
    client_rows.sort(key=lambda c: c["total"], reverse=True)
    totals_by_currency = {}
    for c in client_rows:
        t = totals_by_currency.setdefault(
            c["currency"], {**_empty_buckets(), "total": ZERO})
        for b in BUCKETS:
            t[b] += c[b]
        t["total"] += c["total"]
    # `totals` is the headline block: the only currency in play, or the
    # largest exposure when a company bills in more than one (audit
    # 2026-08-28 — it used to assume USD and read zero on an MVR-only book).
    if totals_by_currency:
        lead = max(totals_by_currency,
                   key=lambda c: totals_by_currency[c]["total"])
    else:
        lead = "USD"
    totals = totals_by_currency.get(lead, {**_empty_buckets(), "total": ZERO})
    return {
        "as_of": as_of, "buckets": BUCKETS,
        "bucket_labels": BUCKET_LABELS,
        "clients": client_rows, "totals": totals,
        "totals_currency": lead,
        "totals_by_currency": totals_by_currency,
        "invoice_count": len(rows),
    }


def client_accounts(as_of=None):
    """One row per client (site) with an invoice, showing billed / received /
    outstanding — the picker + overview for statements."""
    as_of = as_of or _today()
    rows = invoice_rows(as_of=as_of)
    accts = {}
    for r in rows:
        a = accts.setdefault((r["site_id"], r["currency"]), {
            "site_id": r["site_id"], "currency": r["currency"],
            "billed": ZERO, "received": ZERO,
            "outstanding": ZERO, "invoices": 0, "overdue": ZERO})
        a["billed"] += r["amount"]
        a["received"] += r["received"]
        a["outstanding"] += r["outstanding"]
        a["invoices"] += 1
        if r["days_overdue"] > 0 and r["outstanding"] > 0:
            a["overdue"] += r["outstanding"]
    sites = {s.id: s for s in Site.objects.filter(
        id__in=[k[0] for k in accts])}
    out = []
    for (sid, _cur), a in accts.items():
        s = sites.get(sid)
        a["client"] = (s.client_name.strip() if s and s.client_name.strip()
                       else (s.name if s else "—"))
        a["site_code"] = s.code if s else "—"
        out.append(a)
    out.sort(key=lambda a: a["outstanding"], reverse=True)
    return out


def client_statement(site, date_from=None, date_to=None):
    """A client's statement of account: invoices raised (debit) and receipts
    (credit) in date order with a running balance, plus an opening balance for
    anything before `date_from`."""
    date_to = date_to or _today()
    claims = [c for c in _invoice_claims(site.id)
              if invoice_date(c) <= date_to]
    manual = [m for m in _manual_invoices(site.id)
              if m.invoice_date <= date_to]
    receipts = list(billing.billed_to(
        ClientReceipt.objects.filter(received_on__lte=date_to), site.id,
        invoice="manual_invoice")
        .select_related("project", "claim", "manual_invoice"))

    txns = []
    for c in claims:
        txns.append({
            "date": invoice_date(c), "kind": "INVOICE",
            "sort": 0, "ref": c.invoice_no or c.ref,
            "project_code": c.project.code,
            "description": f"Tax invoice — {c.ref} "
                           f"({c.get_claim_type_display()})",
            "due_date": due_date(c),
            "debit": invoiced_amount(c), "credit": ZERO,
            "source": "CLAIM", "claim_id": c.id, "manual_invoice_id": None,
            **invoice_links("CLAIM", c.id),
        })
    for m in manual:
        kind = ("Historical invoice" if m.origin == "HISTORICAL"
                else "Tax invoice")
        txns.append({
            "date": m.invoice_date, "kind": "INVOICE",
            "sort": 0, "ref": m.invoice_no,
            "project_code": m.project.code,
            "description": f"{kind} — {m.invoice_no}"
                           + (f" ({m.description})" if m.description else ""),
            "due_date": m.effective_due_date,
            "debit": _q2(m.amount), "credit": ZERO,
            "source": "MANUAL", "claim_id": None, "manual_invoice_id": m.id,
            **invoice_links("MANUAL", m.id, m),
        })
    for rc in receipts:
        ref = rc.reference or (rc.claim.invoice_no if rc.claim else "") \
            or (rc.manual_invoice.invoice_no if rc.manual_invoice_id else "")
        txns.append({
            "date": rc.received_on, "kind": "RECEIPT",
            "sort": 1, "ref": ref,
            "project_code": rc.project.code,
            "description": "Payment received"
                           + (f" — ref {rc.reference}" if rc.reference else ""),
            "due_date": None,
            "debit": ZERO, "credit": _q2(rc.amount),
        })
    txns.sort(key=lambda t: (t["date"], t["sort"], t["ref"]))

    opening = ZERO
    rows = []
    if date_from:
        for t in txns:
            if t["date"] < date_from:
                opening += t["debit"] - t["credit"]
    balance = opening
    billed = received = ZERO
    for t in txns:
        if date_from and t["date"] < date_from:
            continue
        balance += t["debit"] - t["credit"]
        billed += t["debit"]
        received += t["credit"]
        rows.append({**t, "balance": balance})

    client = (site.client_name.strip() if site.client_name.strip()
              else site.name)
    return {
        "site_id": site.id, "site_code": site.code, "client": client,
        # The statement's money is in the contract currency — MVR for an
        # MVR-based project like MRA, USD otherwise (owner 2026-08-27). Taken
        # from the site's own projects rather than the site field, for the
        # same reason as the claim rows above.
        "currency": _site_contract_currency(site),
        "client_address": site.client_address,
        "date_from": date_from, "date_to": date_to,
        "opening": opening, "rows": rows,
        "billed": billed, "received": received, "closing": balance,
    }


def invoice_detail(source, ident):
    """Everything behind one receivable: what was billed and how it was
    arrived at, what has been received against it, and its documents. For a
    claim the figures are the ones printed on its tax invoice."""
    as_of = _today()
    own_site = None          # a manual invoice's own company, when it has one
    if source == "CLAIM":
        c = (ProgressClaim.objects.select_related("project", "project__site",
                                                  "certified_by", "created_by")
             .filter(pk=ident, status__in=["CERTIFIED", "PAID"])
             .exclude(invoice_no="").first())
        if c is None:
            return None
        from .commercial import invoice_pdf_context
        ctx = invoice_pdf_context(c)
        project, amount = c.project, invoiced_amount(c)
        inv_date, dd = invoice_date(c), due_date(c)
        receipts = ClientReceipt.objects.filter(claim=c)
        body = {
            "invoice_no": c.invoice_no, "claim_ref": c.ref,
            "ipc_ref": c.ipc_ref, "type_label": ctx["type_label"],
            "currency": contract_currency(project),
            "net_due": ctx["net_due"], "gst_pct": ctx["gst_pct"],
            "gst": ctx["gst"], "total": ctx["total"],
            "deductions": [{"label": d["label"], "amount": _q2(d["present"])}
                           for d in ctx["deductions"]
                           if not d.get("before_gst")],
            "summary": ctx["summary"], "lines": [],
            "description": "", "origin": "CLAIM",
            "prepared_by": ctx["prepared_by"],
            "certified_by": ctx["certified_name"],
            "certified_at": c.certified_at,
            "superseded_by": None,
        }
    else:
        m = (ManualInvoice.objects.select_related("project", "project__site",
                                                  "created_by",
                                                  "superseded_by",
                                                  "bill_to_site")
             .filter(pk=ident).first())
        if m is None:
            return None
        own_site = billing.invoice_client_site(m)
        project, amount = m.project, _q2(m.amount)
        inv_date, dd = m.invoice_date, m.effective_due_date
        receipts = ClientReceipt.objects.filter(manual_invoice=m)
        body = {
            "invoice_no": m.invoice_no, "claim_ref": None, "ipc_ref": None,
            "type_label": ("Historical invoice" if m.origin == "HISTORICAL"
                           else "Tax invoice"),
            "currency": m.currency or "USD",
            "net_due": m.net_amount, "gst_pct": m.gst_pct,
            "gst": m.gst_amount, "total": amount,
            # a deduction after GST reads under the GST, as on a claim; one
            # before GST is a negative line in the net
            "deductions": [{"label": ln.description, "amount": -ln.amount}
                           for ln in m.lines.all()
                           if ln.kind == "DEDUCTION" and not ln.before_gst],
            "summary": None,
            "lines": [{"description": ln.description, "quantity": ln.quantity,
                       "unit_price": ln.unit_price, "amount": ln.amount,
                       "kind": ln.kind}
                      for ln in m.lines.all()
                      if ln.kind != "DEDUCTION" or ln.before_gst],
            "description": m.description, "origin": m.origin,
            "prepared_by": m.created_by.full_name if m.created_by_id else "",
            "certified_by": "", "certified_at": None,
            "superseded_by": (m.superseded_by.ref if m.superseded_by_id
                              else None),
            "is_void": m.is_void,
        }
    rec = [{"date": r.received_on, "amount": _q2(r.amount),
            "reference": r.reference,
            "receipt_no": (r.official_receipt.receipt_no
                           if r.official_receipt_id else ""),
            "receipt_id": r.official_receipt_id}
           for r in receipts.select_related("official_receipt")
           .order_by("received_on", "id")]
    got = sum((r["amount"] for r in rec), ZERO)
    out = amount - got
    overdue = (as_of - dd).days
    site = own_site or billing.client_site(project)
    body.update({
        "source": source, "id": ident,
        "project_id": project.id, "project_code": project.code,
        "project_title": project.title, "site_code": site.code,
        "client": (site.client_name.strip() if site.client_name.strip()
                   else site.name),
        "invoice_date": inv_date, "due_date": dd,
        "amount": amount, "received": got, "outstanding": out,
        "days_overdue": max(overdue, 0) if out > 0 else 0,
        "status": "PAID" if out <= 0 else (
            "OVERDUE" if overdue > 0 else "CURRENT"),
        "receipts": rec,
        **invoice_links(source, ident, manual=None if source == "CLAIM" else m),
    })
    return body
