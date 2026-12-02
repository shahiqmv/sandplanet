"""Suppliers, quotations, matching, coverage, PO generation (DECISIONS.md R2)."""

from decimal import Decimal

from django.db import transaction
from rest_framework import serializers, viewsets
from rest_framework.decorators import action, api_view, parser_classes
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from .audit import audit
from .models import Document, DocumentLine, Quotation, QuotationLine, Supplier
from .permissions import scoped_site_ids


class IsPurchasingOrReadOnly(BasePermission):
    def has_permission(self, request, view):
        if not request.user.is_authenticated:
            return False
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return True
        return request.user.role in ("HO_PURCHASING", "ADMIN")


BANK_ROLES = ("HO_PURCHASING", "FINANCE", "ADMIN")  # see bank/remittance detail


class SupplierSerializer(serializers.ModelSerializer):
    class Meta:
        model = Supplier
        fields = ["id", "name", "category", "country", "default_currency",
                  "default_incoterm", "credit_days", "tin", "reg_no",
                  "contact_person", "phone",
                  "email", "address", "bank_details", "notes", "is_active",
                  "is_clearing_agent", "is_trading"]
        # only the swap action moves the clearing-agent flag — the company
        # has exactly ONE agent (owner 2026-08-24); the trading tag follows
        # use in the trading app
        read_only_fields = ["is_clearing_agent", "is_trading"]

    def to_representation(self, obj):
        data = super().to_representation(obj)
        request = self.context.get("request")
        # Bank/remittance details are sensitive (§5.10.2) — HO/Finance/Admin only
        if not request or request.user.role not in BANK_ROLES:
            data.pop("bank_details", None)
        return data


class SupplierViewSet(viewsets.ModelViewSet):
    serializer_class = SupplierSerializer
    permission_classes = [IsPurchasingOrReadOnly]
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self):
        qs = Supplier.objects.order_by("name")
        search = self.request.GET.get("search")
        if search:
            qs = qs.filter(name__icontains=search)
        if self.request.GET.get("category"):
            qs = qs.filter(category=self.request.GET["category"])
        if self.request.GET.get("active") != "all":
            qs = qs.filter(is_active=True)
        return qs

    def create(self, request, *args, **kwargs):
        # The same near-duplicate check the trading app makes: one directory,
        # so neither side should type in a copy (owner 2026-11-18).
        from . import suppliers
        confirm = request.data.get("confirm_new") in (True, "true", "1", 1)
        if not confirm:
            found = suppliers.similar(request.data.get("name") or "")
            if found:
                return Response({
                    "detail": "A supplier with a very similar name is "
                              "already on file. Use it, or confirm this is a "
                              "different company.",
                    "similar": suppliers.similar_payload(found)}, status=409)
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        supplier = serializer.save()
        audit("supplier", supplier.id, "SUPPLIER_CREATED",
              actor=self.request.user, detail={"name": supplier.name})

    @action(detail=True, methods=["post"], url_path="clearing-agent")
    def clearing_agent(self, request, pk=None):
        """Make this supplier THE clearing agent (or clear the flag with
        {"set": false}). One agent company-wide — setting it moves the flag
        off whoever held it, in one transaction."""
        supplier = self.get_object()
        want = request.data.get("set", True)
        want = want not in (False, "false", "0", 0)
        with transaction.atomic():
            previous = (Supplier.objects.select_for_update()
                        .filter(is_clearing_agent=True).exclude(pk=supplier.pk)
                        .first())
            if want and previous:
                previous.is_clearing_agent = False
                previous.save(update_fields=["is_clearing_agent",
                                             "updated_at"])
            if supplier.is_clearing_agent != want:
                supplier.is_clearing_agent = want
                supplier.save(update_fields=["is_clearing_agent",
                                             "updated_at"])
        audit("supplier", supplier.id,
              "CLEARING_AGENT_SET" if want else "CLEARING_AGENT_UNSET",
              actor=request.user,
              detail={"name": supplier.name,
                      "previous": previous.name if previous else None})
        return Response(SupplierSerializer(
            supplier, context={"request": request}).data)


class QuotationLineSerializer(serializers.ModelSerializer):
    mr_line_desc = serializers.SerializerMethodField()

    class Meta:
        model = QuotationLine
        fields = ["id", "line_no", "supplier_desc", "unit", "qty", "rate",
                  "amount", "mr_line", "mr_line_desc", "awarded", "remarks"]

    def get_mr_line_desc(self, obj):
        return obj.mr_line.description if obj.mr_line else None


class QuotationSerializer(serializers.ModelSerializer):
    lines = QuotationLineSerializer(many=True, read_only=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    total = serializers.SerializerMethodField()
    discount = serializers.SerializerMethodField()
    awarded = serializers.SerializerMethodField()
    file_url = serializers.SerializerMethodField()
    terms_text = serializers.SerializerMethodField()
    rfq_ref = serializers.CharField(source="rfq.ref", read_only=True,
                                    default=None)

    def get_terms_text(self, obj):
        from .procurement import quotation_terms_text
        return quotation_terms_text(obj)

    class Meta:
        model = Quotation
        fields = ["id", "supplier", "supplier_name", "quote_ref", "quote_date",
                  "valid_until", "payment_terms", "advance_percent",
                  "terms_text", "gst_applicable", "currency", "notes",
                  "discount_percent", "discount_amount", "discount",
                  "awarded", "file_url", "total", "lines", "rfq_ref"]

    def get_total(self, obj):
        return sum((line.amount or 0) for line in obj.lines.all())

    def get_discount(self, obj):
        """The supplier's discount on the whole quote, and the quote after
        it — what to compare suppliers on (owner 2026-11-01)."""
        from .procurement import discount_text, quotation_money
        gross, off, net = quotation_money(obj, list(obj.lines.all()))
        return {"text": discount_text(obj), "amount": off, "net": net}

    def get_awarded(self, obj):
        from .procurement import quotation_money
        gross, off, net = quotation_money(obj)
        return {"gross": gross, "discount": off, "net": net}

    def get_file_url(self, obj):
        if not obj.file:
            return None
        request = self.context.get("request")
        url = obj.file.url
        return request.build_absolute_uri(url) if request else url


def _get_pr(request, ref):
    try:
        pr = Document.objects.get(ref=ref, doc_type="PR", is_void=False)
    except Document.DoesNotExist:
        return None, Response({"detail": "Not found."}, status=404)
    site_ids = scoped_site_ids(request.user)
    if site_ids is not None and pr.site_id not in site_ids:
        return None, Response({"detail": "Not found."}, status=404)
    return pr, None


def _can_edit_quotes(request, pr):
    if request.user.role not in ("HO_PURCHASING", "ADMIN"):
        return Response({"detail": "HO Purchasing manages quotations."},
                        status=403)
    if pr.status not in ("DRAFT", "SUBMITTED"):
        return Response({"detail": "Quotations are editable until the PR is "
                                   "approved."}, status=400)
    return None


def _discount(data, quotation):
    """(percent, amount, error) for the discount entered on a quotation —
    a % or a lump sum, never both; blank clears it."""
    from decimal import Decimal, InvalidOperation

    def num(v):
        if v in (None, ""):
            return None
        try:
            return Decimal(str(v))
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError
    try:
        pct = num(data.get("discount_percent"))
        amt = num(data.get("discount_amount"))
    except ValueError:
        return None, None, "The discount must be a number."
    if pct is not None and amt is not None and pct and amt:
        return None, None, "Give the discount as a % or an amount, not both."
    if pct is not None and pct != 0:
        if not 0 < pct < 100:
            return None, None, "A discount % is more than 0 and under 100."
        return pct.quantize(Decimal("0.01")), None, None
    if amt is not None and amt != 0:
        if amt < 0:
            return None, None, "Enter the discount as a positive amount."
        quoted = sum((ln.amount or 0) for ln in quotation.lines.all())
        if quoted and amt >= quoted:
            return None, None, ("The discount is the whole quote or more — "
                                "check the amount.")
        return None, amt.quantize(Decimal("0.01")), None
    return None, None, None


def _advance_percent(raw):
    """(value, error) for an advance entered on a quotation: blank for none,
    else more than 0 and less than 100 — at 100 it is simply a cash order."""
    from decimal import Decimal, InvalidOperation
    if raw in (None, ""):
        return None, None
    try:
        pct = Decimal(str(raw)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None, "The advance is a percentage."
    if pct == 0:
        return None, None
    if not 0 < pct < 100:
        return None, "The advance is between 0 and 100 percent."
    return pct, None


def _currency(raw, supplier=None):
    """(currency, error) for a quotation: MVR or USD; blank = the
    supplier's own currency (owner 2026-10-25)."""
    from .procurement import LOCAL_CURRENCIES, supplier_currency
    if raw in (None, ""):
        return supplier_currency(supplier), None
    c = str(raw).upper()
    if c not in LOCAL_CURRENCIES:
        return None, "A local quotation is in MVR or USD."
    return c, None


def _guard_currency(pr):
    """Refuse a change that would leave this PR buying in two currencies —
    raise inside the request's transaction so nothing is kept."""
    from .procurement import mixed_currency_error
    msg = mixed_currency_error(pr)
    if msg:
        raise _MixedCurrency(msg)


class _MixedCurrency(Exception):
    pass


def _resync_pr(pr):
    """Vendor summary follows the quotations dynamically (owner request):
    every quotation change rebuilds the PR's vendor rows while it is
    still editable."""
    from .procurement import sync_pr_vendor_rows

    if pr.status in ("DRAFT", "SUBMITTED"):
        sync_pr_vendor_rows(pr)


def _save_quote_lines(quotation, lines_data):
    quotation.lines.all().delete()
    for i, data in enumerate(lines_data, start=1):
        qty = data.get("qty")
        rate = data.get("rate")
        amount = data.get("amount")
        if amount in (None, "") and qty not in (None, "") and \
                rate not in (None, ""):
            amount = Decimal(str(qty)) * Decimal(str(rate))
        mr_line = None
        if data.get("mr_line"):
            mr_line = DocumentLine.objects.get(pk=data["mr_line"])
        QuotationLine.objects.create(
            quotation=quotation, line_no=i,
            supplier_desc=data.get("supplier_desc", ""),
            unit=data.get("unit", ""),
            qty=Decimal(str(qty)) if qty not in (None, "") else None,
            rate=Decimal(str(rate)) if rate not in (None, "") else None,
            amount=Decimal(str(amount)) if amount not in (None, "") else None,
            mr_line=mr_line,
            awarded=bool(data.get("awarded")),
            remarks=data.get("remarks", ""),
        )


@api_view(["GET", "POST"])
def pr_quotations(request, ref):
    pr, err = _get_pr(request, ref)
    if err:
        return err
    if request.method == "GET":
        qs = pr.quotations.select_related("supplier").prefetch_related(
            "lines__mr_line__item")
        return Response(QuotationSerializer(qs, many=True,
                                            context={"request": request}).data)
    err = _can_edit_quotes(request, pr)
    if err:
        return err
    try:
        supplier = Supplier.objects.get(pk=request.data.get("supplier"),
                                        is_active=True)
    except Supplier.DoesNotExist:
        return Response({"detail": "supplier must be an active supplier id."},
                        status=400)
    advance, msg = _advance_percent(request.data.get("advance_percent"))
    if msg:
        return Response({"detail": msg}, status=400)
    ccy, msg = _currency(request.data.get("currency"), supplier)
    if msg:
        return Response({"detail": msg}, status=400)
    try:
        with transaction.atomic():
            quotation = _create_quotation(request, pr, supplier, advance, ccy)
    except _MixedCurrency as e:
        return Response({"detail": str(e)}, status=400)
    audit("quotation", quotation.id, "QUOTATION_ADDED", actor=request.user,
          detail={"pr": pr.ref, "supplier": supplier.name})
    return Response(QuotationSerializer(quotation,
                                        context={"request": request}).data,
                    status=201)


def _create_quotation(request, pr, supplier, advance, ccy):
    quotation = Quotation.objects.create(
        document=pr, supplier=supplier, advance_percent=advance,
        currency=ccy,
        quote_ref=request.data.get("quote_ref", ""),
        quote_date=request.data.get("quote_date") or None,
        valid_until=request.data.get("valid_until") or None,
        payment_terms=request.data.get("payment_terms", ""),
        gst_applicable=bool(request.data.get("gst_applicable", True)),
        notes=request.data.get("notes", ""),
        created_by=request.user,
    )
    _save_quote_lines(quotation, request.data.get("lines") or [])
    _guard_currency(pr)
    _resync_pr(pr)
    return quotation


@api_view(["PATCH", "DELETE"])
def quotation_detail(request, pk):
    try:
        quotation = Quotation.objects.select_related("document",
                                                     "supplier").get(pk=pk)
    except Quotation.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)
    err = _can_edit_quotes(request, quotation.document)
    if err:
        return err
    if request.method == "DELETE":
        pr = quotation.document
        quotation.lines.all().delete()
        quotation.delete()
        _resync_pr(pr)
        audit("quotation", pk, "QUOTATION_REMOVED", actor=request.user)
        return Response(status=204)
    for field in ("quote_ref", "quote_date", "valid_until", "payment_terms",
                  "notes"):
        if field in request.data:
            setattr(quotation, field, request.data[field] or None
                    if field.endswith("date") or field == "valid_until"
                    else request.data[field])
    if "gst_applicable" in request.data:
        quotation.gst_applicable = bool(request.data["gst_applicable"])
    if "advance_percent" in request.data:
        advance, msg = _advance_percent(request.data["advance_percent"])
        if msg:
            return Response({"detail": msg}, status=400)
        quotation.advance_percent = advance
    if "currency" in request.data:
        ccy, msg = _currency(request.data["currency"], quotation.supplier)
        if msg:
            return Response({"detail": msg}, status=400)
        quotation.currency = ccy
    if "discount_percent" in request.data or "discount_amount" in request.data:
        pct, amt, msg = _discount(request.data, quotation)
        if msg:
            return Response({"detail": msg}, status=400)
        was = (quotation.discount_percent, quotation.discount_amount)
        quotation.discount_percent, quotation.discount_amount = pct, amt
        if was != (pct, amt):
            audit("quotation", quotation.id, "QUOTATION_DISCOUNT",
                  actor=request.user,
                  detail={"pr": quotation.document.ref,
                          "supplier": quotation.supplier.name,
                          "percent": str(pct or ""), "amount": str(amt or "")})
    try:
        with transaction.atomic():
            quotation.save()
            if "lines" in request.data:
                _save_quote_lines(quotation, request.data["lines"])
            _guard_currency(quotation.document)
            _resync_pr(quotation.document)
    except _MixedCurrency as e:
        return Response({"detail": str(e)}, status=400)
    return Response(QuotationSerializer(quotation,
                                        context={"request": request}).data)


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
def quotation_file(request, pk):
    try:
        quotation = Quotation.objects.select_related("document").get(pk=pk)
    except Quotation.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)
    err = _can_edit_quotes(request, quotation.document)
    if err:
        return err
    upload = request.FILES.get("file")
    if upload is None:
        return Response({"detail": "file is required."}, status=400)
    quotation.file = upload
    quotation.save(update_fields=["file"])

    # Auto-capture line items from the file when none exist yet (owner UX):
    # digital PDFs parse; scans return nothing and lines are entered manually.
    extracted = 0
    if not quotation.lines.exists() and \
            (upload.name or "").lower().endswith(".pdf"):
        from .quote_extract import extract_quote_lines

        rows = extract_quote_lines(quotation.file)
        for i, row in enumerate(rows, start=1):
            QuotationLine.objects.create(
                quotation=quotation, line_no=i,
                supplier_desc=row["supplier_desc"], unit=row["unit"] or "",
                qty=row["qty"], rate=row["rate"], amount=row["amount"],
                remarks=row.get("remarks", ""),
            )
        extracted = len(rows)
        if extracted:
            _resync_pr(quotation.document)
            audit("quotation", quotation.id, "QUOTATION_LINES_EXTRACTED",
                  actor=request.user, detail={"count": extracted})
    data = QuotationSerializer(quotation, context={"request": request}).data
    data["extracted"] = extracted
    return Response(data)


def pr_coverage_data(pr):
    """Per MR line: how many quote lines match it, and the awarded ones.
    The tally that closes the MR→manifest vacuum (R2)."""
    mr_docs = [link.to_document for link in
               pr.links_from.filter(link_type="MR_PR")
               .select_related("to_document")]
    matches = {}
    for ql in QuotationLine.objects.filter(
        quotation__document=pr, mr_line__isnull=False
    ).select_related("quotation__supplier"):
        matches.setdefault(ql.mr_line_id, []).append(ql)
    # The MR items this PR is responsible for = scoped + quotation-matched
    # (owner 2026-07-15). Only a truly untouched PR (nothing scoped, nothing
    # matched) falls back to the whole MR — so a legacy PR that quoted part of
    # a shared MR shows just its own items, not the entire bill.
    from .procurement import pr_scope_line_ids
    show_ids = pr_scope_line_ids(pr)
    # What the project has already ordered of each item, this request left
    # out. The Director awards on this screen and could not see what the job
    # had bought already — only supplier totals (owner 2026-09-08). Computed
    # once per project, not per row.
    from . import bom as bom_svc
    ordered = {}
    rows = []
    for mr in mr_docs:
        project = mr.project
        if project is not None and project.id not in ordered:
            ordered[project.id] = bom_svc.ordered_by_item(project,
                                                          exclude_pr=pr)
        for line in mr.current_revision.lines.select_related("item"):
            # store-fulfilled lines are covered by a SIN, not a quote (P1B-f3)
            if line.fulfil_source == "STORE":
                continue
            if show_ids and line.id not in show_ids:
                continue
            quote_lines = matches.get(line.id, [])
            rows.append({
                "mr_ref": mr.ref,
                "mr_line_id": line.id,
                "project_code": project.code if project else None,
                "project_title": project.title if project else None,
                "item_id": line.item_id,
                # None (not 0) where there is nothing to say: no project on
                # the MR, or a free-text line with no catalogue item — the
                # screen shows a dash rather than an authoritative "0".
                "ordered_before": (
                    ordered.get(project.id, {}).get(line.item_id)
                    if project is not None and line.item_id else None),
                "description": line.description,
                "unit": line.unit,
                "qty_to_order": line.qty_to_order,
                "quoted_by": [
                    {"supplier": ql.quotation.supplier.name,
                     "qty": ql.qty, "rate": ql.rate, "awarded": ql.awarded}
                    for ql in quote_lines
                ],
                "covered": bool(quote_lines),
                "awarded": any(ql.awarded for ql in quote_lines),
            })
    return rows


@api_view(["GET", "POST"])
def pr_withdraw_award(request, ref):
    """Take awarded items back off one vendor of an approved PR.

    GET  ?line_id=<vendor row>  → that vendor's awarded items, or why not
    POST {line_id, quote_line_ids, reason}"""
    from . import procurement
    pr, err = _get_pr(request, ref)
    if err:
        return err
    if request.user.role not in ("HO_PURCHASING", "ADMIN", "DIRECTOR"):
        return Response({"detail": "Purchasing or the Director withdraws an "
                                   "award."}, status=403)
    src = request.data if request.method == "POST" else request.GET
    try:
        row = pr.current_revision.lines.get(pk=src.get("line_id"))
    except (DocumentLine.DoesNotExist, ValueError, TypeError):
        return Response({"detail": "line_id must be a vendor row of this "
                                   "request."}, status=400)
    if request.method == "GET":
        block = procurement.award_withdrawal_block(pr, row)
        q = procurement.award_quotation(pr, row)
        return Response({
            "vendor": row.vendor, "block": block,
            "credit": "credit" in ((q.payment_terms if q else "") or "").lower(),
            "gst_applicable": bool(q and q.gst_applicable),
            "lines": [] if (block or q is None) else [
                {"id": ln.id, "line_no": ln.line_no,
                 "supplier_desc": ln.supplier_desc, "unit": ln.unit,
                 "qty": ln.qty, "rate": ln.rate, "amount": ln.amount}
                for ln in q.lines.filter(awarded=True).order_by("line_no")],
        })
    out, msg = procurement.withdraw_award(
        pr, row, request.data.get("quote_line_ids") or [],
        request.data.get("reason"), request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(out)


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
def pr_vendor_payment(request, ref):
    """Vendor-specific payment recording (M6d): Finance records the
    slip/voucher ref + slip file, from the Payment Voucher's disbursement
    panel. Disbursement is Finance's role, not Purchasing's. PR status
    auto-advances as vendors settle."""
    pr, err = _get_pr(request, ref)
    if err:
        return err
    if request.user.role not in ("FINANCE", "ADMIN"):
        return Response({"detail": "Finance records vendor payments "
                                   "(on the Payment Voucher)."}, status=403)
    if pr.status not in ("AUTHORISED", "PAYMENT_PROCESSING"):
        return Response({"detail": "Payments are recorded after a signatory "
                                   "has authorised the PR."}, status=400)
    try:
        line = pr.current_revision.lines.get(pk=request.data.get("line_id"))
    except (DocumentLine.DoesNotExist, ValueError, TypeError):
        return Response({"detail": "line_id must be a vendor row of this "
                                   "PR."}, status=400)
    payment_ref = (request.data.get("payment_ref") or "").strip()
    if not payment_ref:
        return Response({"detail": "payment_ref (slip / voucher no.) "
                                   "required."}, status=400)
    # The voucher line that authorised paying this supplier: a PR paid in
    # parts puts each supplier on its own voucher, and one not yet on an
    # approved voucher is not Finance's to pay (owner 2026-10-27).
    from . import vouchers
    pv_line = next((vl for vl in vouchers._live(source_document=pr,
                                                status="APPROVED")
                    if line.id in vouchers.line_pr_rows(vl)), None)
    if (line.amount_cash or 0) > 0 and pv_line is None:
        return Response({"detail": f"{line.vendor} is not on an approved "
                                   "voucher yet."}, status=400)
    # the day the money left the bank, which is not always the day the slip
    # is filed here (accounts 2026-12-02)
    paid_on, bad = vouchers.payment_date(
        request.data.get("paid_date"), pv_line.voucher if pv_line else None)
    if bad:
        return Response({"detail": bad}, status=400)
    line.action_taken = payment_ref
    line.save(update_fields=["action_taken"])

    slip_url = None
    upload = request.FILES.get("file")
    if upload is not None:
        from .models import Attachment

        attachment = Attachment.objects.create(
            document=pr, revision=pr.current_revision, kind="PAYMENT_SLIP",
            file=upload, file_name=upload.name,
            content_type=upload.content_type or "", size_bytes=upload.size,
            caption=line.vendor, uploaded_by=request.user,
        )
        slip_url = request.build_absolute_uri(attachment.file.url)

    from .models import Approval

    Approval.objects.create(
        document=pr, revision=pr.current_revision, action="PAYMENT_RECORDED",
        actor=request.user, actor_role=request.user.role,
        comment=f"{line.vendor}: {payment_ref}",
    )
    # Post the PAID cost leg for this vendor + settle its payable (M6c)
    from .procurement import advance_pr_settlement, post_pr_vendor_paid

    from . import costing
    with costing.for_line(pv_line):
        post_pr_vendor_paid(pr, line, request.user, payment_ref, side="cash",
                            posted_on=paid_on)
    if pv_line is not None:
        # the line is paid once every supplier on it is
        rows = vouchers.line_pr_rows(pv_line)
        done = pr.current_revision.lines.filter(id__in=rows).exclude(
            action_taken="").count()
        if done == len(rows):
            vouchers.mark_line_paid(pv_line, pv_line.amount, request.user,
                                    payment_ref, on=paid_on)
    # status follows the vendor rows (slip for cash, PO for credit)
    old = pr.status
    advance_pr_settlement(pr, request.user)
    pr.refresh_from_db()
    audit("document", pr.id, "VENDOR_PAYMENT_RECORDED", actor=request.user,
          from_state=old, to_state=pr.status,
          detail={"ref": pr.ref, "vendor": line.vendor})
    # Procurement arranges the collection and the loading once a supplier is
    # paid, and heard nothing (owner 2026-11-17)
    from .notify import notify_pr_paid
    notify_pr_paid(pr, line.vendor, payment_ref, request.user,
                   slip=upload is not None, amount=line.amount_cash,
                   currency=vouchers.source_currency(pr))
    from .serializers_documents import DocumentSerializer

    data = DocumentSerializer(pr, context={"request": request}).data
    data["slip_url"] = slip_url
    return Response(data)


@api_view(["POST"])
def pr_credit_terms(request, ref):
    """Update the credit period (days) / terms on a PR's vendor lines while the
    PO/payable isn't created yet — Purchasing/Finance can correct terms right up
    to authorisation (owner 2026-07-15). Once payables exist the terms are
    locked on the payable."""
    pr, err = _get_pr(request, ref)
    if err:
        return err
    if request.user.role not in ("HO_PURCHASING", "FINANCE", "ADMIN"):
        return Response({"detail": "Purchasing or Finance updates credit "
                         "terms."}, status=403)
    if pr.payables.exists():
        return Response({"detail": "The PO/payable is already created — the "
                         "credit terms are locked on the payable."}, status=400)
    rows = request.data.get("rows") or []
    lines = {ln.id: ln for ln in pr.current_revision.lines.all()}
    changed = 0
    for r in rows:
        ln = lines.get(r.get("line_id"))
        if not ln:
            continue
        cd = r.get("credit_days")
        ln.credit_days = int(cd) if str(cd or "").strip().isdigit() else None
        if "payment_terms" in r:
            ln.payment_terms = r.get("payment_terms") or ""
        ln.save(update_fields=["credit_days", "payment_terms"])
        changed += 1
    audit("document", pr.id, "PR_CREDIT_TERMS", actor=request.user,
          detail={"ref": pr.ref, "lines": changed})
    from .serializers_documents import DocumentSerializer
    return Response(DocumentSerializer(pr, context={"request": request}).data)


@api_view(["GET"])
def pr_coverage(request, ref):
    pr, err = _get_pr(request, ref)
    if err:
        return err
    rows = pr_coverage_data(pr)
    return Response({
        "pr": pr.ref,
        "rows": rows,
        "uncovered": [r["description"] for r in rows if not r["covered"]],
        "unawarded": [r["description"] for r in rows if r["covered"]
                      and not r["awarded"]],
    })


@api_view(["POST"])
def pr_release_lines(request, ref):
    """Take MR items off this PR (before approval) so they reopen on the MR for
    a later PR — the escape hatch when a purchaser can't source everything on
    one PR (owner 2026-07-15). `line_ids` empty = every not-yet-awarded item."""
    pr, err = _get_pr(request, ref)
    if err:
        return err
    if request.user.role not in ("HO_PURCHASING", "ADMIN"):
        return Response({"detail": "Only Purchasing changes a PR's items."},
                        status=403)
    from .procurement import release_pr_lines, sync_pr_vendor_rows
    n, msg = release_pr_lines(pr, request.data.get("line_ids") or [],
                              request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    sync_pr_vendor_rows(pr)
    rows = pr_coverage_data(pr)
    return Response({"released": n, "pr": pr.ref, "rows": rows,
                     "uncovered": [r["description"] for r in rows
                                   if not r["covered"]],
                     "unawarded": [r["description"] for r in rows
                                   if r["covered"] and not r["awarded"]]})


@api_view(["POST"])
def pr_sync_vendor_rows(request, ref):
    """Rebuild the PR vendor-summary rows from captured quotations, so the
    Director approves totals backed by item-level detail (R2)."""
    pr, err = _get_pr(request, ref)
    if err:
        return err
    err = _can_edit_quotes(request, pr)
    if err:
        return err
    if pr.status != "DRAFT":
        return Response({"detail": "Sync vendor rows while the PR is a draft."},
                        status=400)
    from .procurement import sync_pr_vendor_rows

    sync_pr_vendor_rows(pr)
    audit("document", pr.id, "PR_VENDOR_ROWS_SYNCED", actor=request.user,
          detail={"ref": pr.ref})
    from .serializers_documents import DocumentSerializer

    return Response(DocumentSerializer(pr, context={"request": request}).data)



# ---- requests for quotation on an MR (owner 2026-10-13) ----------------------

def _get_mr(request, ref):
    try:
        mr = Document.objects.get(ref=ref, doc_type="MR", is_void=False)
    except Document.DoesNotExist:
        return None, Response({"detail": "Not found."}, status=404)
    site_ids = scoped_site_ids(request.user)
    if site_ids is not None and mr.site_id not in site_ids:
        return None, Response({"detail": "Not found."}, status=404)
    return mr, None


def _get_rfq(request, pk):
    from .models import MrRfq
    rfq = MrRfq.objects.select_related("mr__site", "supplier").filter(
        pk=pk).first()
    if rfq is None:
        return None, Response({"detail": "Not found."}, status=404)
    site_ids = scoped_site_ids(request.user)
    if site_ids is not None and rfq.mr.site_id not in site_ids:
        return None, Response({"detail": "Not found."}, status=404)
    return rfq, None


def _rfq_pdf(rfq):
    from django.template.loader import render_to_string

    from . import mr_rfq
    from .pdf import company_info, logo_src
    from .views_payroll import _pdf_response
    ctx = mr_rfq.pdf_context(rfq)
    ctx.update(logo_src=logo_src(), co=company_info())
    return _pdf_response(render_to_string("pdf/procurement_rfq.html", ctx),
                         f"{rfq.ref}.pdf")


@api_view(["GET", "POST"])
def mr_rfqs(request, ref):
    """The MR's RFQs (its history), or a new one: {line_ids, supplier_id |
    supplier_name, remark}. The new RFQ comes back as its record; the PDF
    is at mr-rfqs/<id>/pdf."""
    from . import mr_rfq
    mr, err = _get_mr(request, ref)
    if err:
        return err
    if request.method == "POST":
        rfq, msg = mr_rfq.create(mr, request.data, request.user)
        if msg:
            return Response({"detail": msg}, status=400)
        return Response(mr_rfq.rfq_dict(rfq, request), status=201)
    can = request.user.role in mr_rfq.RFQ_ROLES
    return Response({
        "rfqs": [mr_rfq.rfq_dict(r, request) for r in mr.rfqs.select_related(
            "supplier", "created_by", "received_by", "mr")],
        "can_send": can and mr.status in mr_rfq.OPEN_STATUSES,
        "lines": [{"id": ln.id, "line_no": ln.line_no,
                   "description": (ln.item.description if ln.item_id
                                   else ln.free_text_desc),
                   "unit": ln.unit,
                   "qty": ln.qty_to_order if ln.qty_to_order is not None
                   else ln.qty_required,
                   "ordered_pr": (ln.ordered_pr.ref if ln.ordered_pr_id
                                  else None)}
                  for ln in mr_rfq.orderable_lines(mr)] if can else [],
    })


@api_view(["GET"])
def mr_rfq_pdf(request, pk):
    rfq, err = _get_rfq(request, pk)
    if err:
        return err
    return _rfq_pdf(rfq)


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
def mr_rfq_quote(request, pk):
    """The supplier's quote, uploaded against the RFQ it answers."""
    from . import mr_rfq
    rfq, err = _get_rfq(request, pk)
    if err:
        return err
    msg = mr_rfq.attach_quote(rfq, request.FILES.get("file"), request.data,
                              request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(mr_rfq.rfq_dict(rfq, request))


@api_view(["GET", "POST"])
def pr_rfq_quotes(request, ref):
    """Quotes received against the PR's MRs' RFQs (GET), or take one into
    the PR as its quotation (POST {rfq_id})."""
    from . import mr_rfq
    from .models import MrRfq
    pr, err = _get_pr(request, ref)
    if err:
        return err
    if request.method == "GET":
        return Response([mr_rfq.rfq_dict(r, request)
                         for r in mr_rfq.quotes_for_pr(pr)])
    err = _can_edit_quotes(request, pr)
    if err:
        return err
    rfq = MrRfq.objects.filter(pk=request.data.get("rfq_id")).first()
    if rfq is None:
        return Response({"detail": "Unknown RFQ."}, status=400)
    q, msg = mr_rfq.take_into_pr(pr, rfq, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(QuotationSerializer(q, context={"request": request}).data,
                    status=201)
