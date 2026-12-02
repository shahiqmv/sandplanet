"""Receivables API (Finance / QS / Director) — invoice due dates, aging
analysis and client statements of account. Read-only reporting over the
certified claims (IPCs) and client receipts."""
from datetime import date

from rest_framework.decorators import (api_view, parser_classes,
                                       permission_classes)
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from . import manual_invoices as mi_svc
from . import receipts as receipts_svc
from . import receivables
from .models import CompanyBankAccount, ManualInvoice, OfficialReceipt, Site

# Who may see the receivables ledger: Finance runs it; the QS owns the
# billing and the Director oversees cash-in (owner 2026-07-24).
# PA (Director's assistant) reads receivables to support the PD; issuing/voiding
# receipts + recording invoices stay with Finance/QS (RECEIPT_ROLES / manual).
RECEIVABLE_ROLES = ("FINANCE", "DIRECTOR", "ADMIN", "QS", "PA",
                    "SIGNATORY")
# Who may issue/void an official receipt + manage bank accounts: Finance.
RECEIPT_ROLES = ("FINANCE", "ADMIN")


def _gate(request):
    if request.user.role not in RECEIVABLE_ROLES:
        return Response({"detail": "Not permitted."}, status=403)
    return None


def _manage_gate(request):
    if request.user.role not in RECEIPT_ROLES:
        return Response({"detail": "Only Finance can issue receipts."},
                        status=403)
    return None


def _parse_date(s):
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def aging(request):
    if (bad := _gate(request)):
        return bad
    as_of = _parse_date(request.query_params.get("as_of"))
    site_id = request.query_params.get("site")
    site_id = int(site_id) if site_id and site_id.isdigit() else None
    return Response(receivables.aging(as_of=as_of, site_id=site_id))


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def clients(request):
    if (bad := _gate(request)):
        return bad
    return Response({"clients": receivables.client_accounts()})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def invoices(request):
    if (bad := _gate(request)):
        return bad
    site_id = request.query_params.get("site")
    site_id = int(site_id) if site_id and site_id.isdigit() else None
    outstanding = request.query_params.get("outstanding") == "1"
    as_of = _parse_date(request.query_params.get("as_of"))
    return Response({"invoices": receivables.invoice_rows(
        site_id=site_id, as_of=as_of, only_outstanding=outstanding)})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def invoice_detail(request, source, pk):
    """One receivable opened up: its figures, receipts and documents."""
    if (bad := _gate(request)):
        return bad
    source = source.upper()
    if source not in ("CLAIM", "MANUAL"):
        return Response({"detail": "Not found."}, status=404)
    d = receivables.invoice_detail(source, pk)
    if d is None:
        return Response({"detail": "Not found."}, status=404)
    return Response(d)


def _get_site(request):
    sid = request.query_params.get("site")
    if not sid or not sid.isdigit():
        return None, Response({"detail": "A client (site) is required."},
                              status=400)
    try:
        return Site.objects.get(pk=int(sid)), None
    except Site.DoesNotExist:
        return None, Response({"detail": "Client not found."}, status=404)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def statement(request):
    if (bad := _gate(request)):
        return bad
    site, err = _get_site(request)
    if err:
        return err
    return Response(receivables.client_statement(
        site,
        date_from=_parse_date(request.query_params.get("from")),
        date_to=_parse_date(request.query_params.get("to"))))


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def statement_pdf(request):
    if (bad := _gate(request)):
        return bad
    site, err = _get_site(request)
    if err:
        return err
    from .pdf import company_info, logo_src
    from .views_commercial import _render_pdf
    stmt = receivables.client_statement(
        site,
        date_from=_parse_date(request.query_params.get("from")),
        date_to=_parse_date(request.query_params.get("to")))
    ctx = {"logo_src": logo_src(), "co": company_info(),
           "stmt": stmt, "currency": "USD"}
    return _render_pdf("pdf/client_statement.html", ctx,
                       f"Statement-{site.code}")


# ---- Company bank accounts (the "account credited" list) -----------------

def _bank_dict(b):
    return {"id": b.id, "label": b.label, "bank_name": b.bank_name,
            "branch": b.branch, "account_name": b.account_name,
            "account_no": b.account_no, "currency": b.currency,
            "swift": b.swift, "iban": b.iban, "is_active": b.is_active,
            "is_primary": b.is_primary, "is_cash": b.is_cash,
            "sort_order": b.sort_order}


BANK_FIELDS = ("label", "bank_name", "branch", "account_name", "account_no",
               "currency", "swift", "iban", "is_active", "is_primary",
               "is_cash", "sort_order")
_BANK_STR = ("label", "bank_name", "branch", "account_name", "account_no",
             "currency", "swift", "iban")


def _apply_primary(bank):
    """A primary account is the invoice 'pay to' — only one at a time, and
    never the cash box."""
    if bank.is_cash and bank.is_primary:
        bank.is_primary = False
        bank.save(update_fields=["is_primary"])
    if bank.is_primary:
        CompanyBankAccount.objects.exclude(pk=bank.pk).filter(
            is_primary=True).update(is_primary=False)


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def bank_accounts(request):
    if request.method == "POST":
        if (bad := _manage_gate(request)):
            return bad
        if not (request.data.get("label") or "").strip():
            return Response({"detail": "Give the account a label."}, status=400)
        b = CompanyBankAccount.objects.create(
            **{f: request.data.get(f, "") for f in _BANK_STR},
            is_active=bool(request.data.get("is_active", True)),
            is_primary=bool(request.data.get("is_primary", False)),
            is_cash=bool(request.data.get("is_cash", False)),
            sort_order=int(request.data.get("sort_order") or 0))
        _apply_primary(b)
        return Response(_bank_dict(b), status=201)
    if (bad := _gate(request)):
        return bad
    active_only = request.query_params.get("active") == "1"
    qs = CompanyBankAccount.objects.all()
    if active_only:
        qs = qs.filter(is_active=True)
    return Response({"accounts": [_bank_dict(b) for b in qs]})


@api_view(["PUT", "DELETE"])
@permission_classes([IsAuthenticated])
def bank_account_detail(request, pk):
    if (bad := _manage_gate(request)):
        return bad
    try:
        b = CompanyBankAccount.objects.get(pk=pk)
    except CompanyBankAccount.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)
    if request.method == "DELETE":
        b.is_active = False          # keep history; just deactivate
        b.is_primary = False
        b.save(update_fields=["is_active", "is_primary"])
        return Response(status=204)
    for f in BANK_FIELDS:
        if f in request.data:
            setattr(b, f, request.data[f])
    b.save()
    _apply_primary(b)
    return Response(_bank_dict(b))


# ---- Official receipts ---------------------------------------------------

@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def receipts(request):
    if request.method == "POST":
        if (bad := _manage_gate(request)):
            return bad
        r, msg = receipts_svc.create_official_receipt(request.data, request.user)
        if msg:
            return Response({"detail": msg}, status=400)
        return Response(receipts_svc.receipt_dict(r), status=201)
    if (bad := _gate(request)):
        return bad
    site_id = request.query_params.get("site")
    site_id = int(site_id) if site_id and site_id.isdigit() else None
    return Response({"receipts": receipts_svc.list_receipts(site_id)})


@api_view(["GET", "DELETE"])
@permission_classes([IsAuthenticated])
def receipt_detail(request, pk):
    try:
        r = OfficialReceipt.objects.select_related("site").get(pk=pk)
    except OfficialReceipt.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)
    if request.method == "DELETE":
        if (bad := _manage_gate(request)):
            return bad
        receipts_svc.delete_official_receipt(r, request.user)
        return Response(status=204)
    if (bad := _gate(request)):
        return bad
    return Response(receipts_svc.receipt_dict(r))


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def receipt_pdf(request, pk):
    if (bad := _gate(request)):
        return bad
    try:
        r = OfficialReceipt.objects.select_related(
            "site", "bank_account").get(pk=pk)
    except OfficialReceipt.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)
    from .views_commercial import _render_pdf
    return _render_pdf("pdf/official_receipt.html",
                       receipts_svc.receipt_pdf_context(r), r.receipt_no)


# ---- Manual invoices (historical + Planet-issued, off the claim flow) -----

def _manual_gate(request):
    if request.user.role not in mi_svc.CREATE_ROLES:
        return Response({"detail": "You can't record client invoices."},
                        status=403)
    return None


@api_view(["GET", "POST"])
@parser_classes([JSONParser, MultiPartParser, FormParser])
@permission_classes([IsAuthenticated])
def manual_invoices(request):
    if request.method == "POST":
        if (bad := _manual_gate(request)):
            return bad
        data = request.data.dict() if hasattr(request.data, "dict") \
            else dict(request.data)
        # Line items ride as a JSON string in a multipart post (alongside the
        # file); a plain JSON post carries them as a real list already.
        if isinstance(data.get("lines"), str):
            import json
            try:
                data["lines"] = json.loads(data["lines"])
            except ValueError:
                data["lines"] = []
        if request.FILES.get("attachment"):
            data["attachment"] = request.FILES["attachment"]
        mi, msg = mi_svc.create_manual_invoice(data, request.user)
        if msg and mi is None:
            return Response({"detail": msg}, status=400)
        if msg:     # saved as a draft, but the submit was refused
            return Response({**mi_svc.manual_invoice_dict(mi, request.user),
                             "detail": msg}, status=201)
        return Response(mi_svc.manual_invoice_dict(mi, request.user),
                        status=201)
    if (bad := _gate(request)):
        return bad
    site_id = request.query_params.get("site")
    site_id = int(site_id) if site_id and site_id.isdigit() else None
    include_void = request.query_params.get("void") == "1"
    return Response({"invoices": mi_svc.list_invoices(
        site_id=site_id, include_void=include_void, user=request.user),
        "deduction_presets": mi_svc.DEDUCTION_PRESETS})


def _form_data(request):
    data = request.data.dict() if hasattr(request.data, "dict") \
        else dict(request.data)
    if isinstance(data.get("lines"), str):
        import json
        try:
            data["lines"] = json.loads(data["lines"])
        except ValueError:
            data["lines"] = []
    if request.FILES.get("attachment"):
        data["attachment"] = request.FILES["attachment"]
    return data


@api_view(["GET", "PATCH", "DELETE"])
@parser_classes([JSONParser, MultiPartParser, FormParser])
@permission_classes([IsAuthenticated])
def manual_invoice_one(request, pk):
    """One manual invoice: open it, change a draft, or discard a draft that
    was never approved (owner 2026-10-31)."""
    try:
        mi = ManualInvoice.objects.select_related("project").get(pk=pk)
    except ManualInvoice.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)
    if request.method == "GET":
        if (bad := _gate(request)):
            return bad
        return Response(mi_svc.manual_invoice_dict(mi, request.user))
    if (bad := _manual_gate(request)):
        return bad
    if request.method == "DELETE":
        msg = mi_svc.delete_draft(mi, request.user)
        if msg:
            return Response({"detail": msg}, status=400)
        return Response(status=204)
    msg = mi_svc.update_manual_invoice(mi, _form_data(request), request.user)
    mi.refresh_from_db()
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(mi_svc.manual_invoice_dict(mi, request.user))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def manual_invoice_step(request, pk, step):
    """Move an invoice along: submit, approve, return (with a note), reopen
    (with a reason) as a revision."""
    try:
        mi = ManualInvoice.objects.select_related("project").get(pk=pk)
    except ManualInvoice.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)
    note = request.data.get("note") or request.data.get("reason") or ""
    if step == "submit":
        msg = mi_svc.submit(mi, request.user)
    elif step == "approve":
        msg = mi_svc.approve(mi, request.user)
    elif step == "return":
        msg = mi_svc.return_invoice(mi, request.user, note)
    elif step == "reopen":
        msg = mi_svc.reopen(mi, request.user, note)
    else:
        return Response({"detail": "Unknown step."}, status=404)
    if msg:
        return Response({"detail": msg}, status=400)
    mi.refresh_from_db()
    return Response(mi_svc.manual_invoice_dict(mi, request.user))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def manual_invoice_void(request, pk):
    if (bad := _manual_gate(request)):
        return bad
    try:
        mi = ManualInvoice.objects.select_related("project").get(pk=pk)
    except ManualInvoice.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)
    msg = mi_svc.void_manual_invoice(mi, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(mi_svc.manual_invoice_dict(mi, request.user))


@api_view(["POST", "DELETE"])
@permission_classes([IsAuthenticated])
def manual_invoice_claim_link(request, pk):
    """Link this invoice to the claim that will take it over (POST {claim_id})
    or undo it (DELETE)."""
    from .models import ProgressClaim

    if (bad := _manual_gate(request)):
        return bad
    try:
        mi = ManualInvoice.objects.select_related(
            "project", "superseded_by").get(pk=pk)
    except ManualInvoice.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)

    if request.method == "DELETE":
        msg = mi_svc.unlink_from_claim(mi, request.user)
    else:
        claim = ProgressClaim.objects.filter(
            pk=request.data.get("claim_id")).select_related("project").first()
        if claim is None:
            return Response({"detail": "Unknown claim."}, status=400)
        msg = mi_svc.link_to_claim(mi, claim, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    mi.refresh_from_db()
    return Response(mi_svc.manual_invoice_dict(mi, request.user))


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def manual_invoice_claims(request, pk):
    """Claims on this invoice's project that it could be linked to."""
    from .models import ProgressClaim

    if (bad := _gate(request)):
        return bad
    try:
        mi = ManualInvoice.objects.select_related("project").get(pk=pk)
    except ManualInvoice.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)
    return Response([
        {"id": c.id, "ref": c.ref, "claim_type": c.claim_type,
         "status": c.status, "invoice_no": c.invoice_no,
         "certified_at": c.certified_at}
        for c in ProgressClaim.objects.filter(
            project=mi.project).order_by("seq")])


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def manual_invoice_pdf(request, pk):
    if (bad := _gate(request)):
        return bad
    try:
        mi = ManualInvoice.objects.select_related(
            "project", "project__site").get(pk=pk)
    except ManualInvoice.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)
    if mi.origin != "ISSUED":
        return Response({"detail": "Only a Planet-issued invoice has a "
                                   "generated PDF."}, status=400)
    from .views_commercial import _render_pdf
    return _render_pdf("pdf/manual_invoice.html",
                       mi_svc.manual_invoice_pdf_context(mi),
                       mi.invoice_no or f"draft-invoice-{mi.id}")
