"""PYR (Payment Request) service + workflow (§5.9, §7.1, §7.5).

Chain: Draft → Submitted → PM Approved → Director Approved → Signatory
Authorised → Paid. Commitment posts at authorisation; a return before
authorisation posts nothing; a Finance withdrawal after authorisation
posts reversals. All cost postings go through core.costing.
"""
from datetime import date
from decimal import Decimal

from django.utils import timezone
from rest_framework.response import Response

from . import costing
from .audit import audit
from .models import Approval, CostHead, Document, PaymentRequest

SITE_RAISERS = {"SITE_ADMIN", "SITE_ENGINEER", "PM"}
CENTRAL_RAISERS = {"HO_PURCHASING", "HO_HR", "DIRECTOR", "SIGNATORY", "QS",
                   # the Rental team raises fleet costs (a vehicle's cost centre)
                   # on the Head-Office chain (MARINE_BUILD_BRIEF.md §4, phase 6)
                   "RENTAL", "RENTAL_MANAGER"}
# HR-raised manual PYRs (worker salary advances / welfare) get a Director (PD)
# gate before the voucher — no PM (owner 2026-08-08). PA = the delegated HR
# person, so she raises them too. This is deliberately SEPARATE from the
# onboarding PYR flow, where the PD layer was removed for speed.
HR_RAISERS = {"HO_HR", "PA"}
FINANCE_RAISERS = {"FINANCE"}
RAISER_ROLES = (SITE_RAISERS | CENTRAL_RAISERS | FINANCE_RAISERS
                | HR_RAISERS | {"ADMIN"})
# Anyone who may raise a payment request may raise it in dollars. It used to
# be Head-Office centres only, on the reading that a site pays local vendors in
# rufiyaa (owner 2026-07-13) — but sites do meet dollar invoices, and the rule
# only meant those came in as a rufiyaa figure someone had converted by hand,
# or as a request Head Office had to raise on the site's behalf (owner
# 2026-09-07). MVR stays the default, so a dollar request is always a
# deliberate choice, and the PM / Director / signatory chain still sees it.
USD_RAISERS = RAISER_ROLES
RETURN_REASONS = {"SIGNATORY_DECLINED", "INCORRECT_DETAILS",
                  "MISSING_DOCUMENT", "DUPLICATE", "ON_HOLD", "OTHER"}


def _payroll_run_paid_here(doc):
    """The payroll run this payment request pays as ONE payment — None for a
    run whose salaries go out per person (those post as each is settled)."""
    from .models import PayrollRun
    run = PayrollRun.objects.filter(payment_request=doc).first()
    if run is None or doc.payables.filter(payroll_line__isnull=False).exists():
        return None
    return run


def cost_centre(pr):
    """The ledger dimension a PYR's postings carry: a fleet cost sits in the
    RENTAL book against its vehicle; everything else is a project cost."""
    if pr.vehicle_id:
        return {"vehicle": pr.vehicle, "book": "RENTAL"}
    if pr.booking in ("CURRENCY_EXCHANGE", "GST_SETTLEMENT", "PRIOR_PERIOD"):
        # nobody's cost: a Head Office pool posting, which the cost reports
        # leave out (owner 2026-11-10)
        return {"is_stock_pool": True}
    return {}


def origin_for(role):
    """The approval chain a raiser's role puts a PYR on."""
    if role in FINANCE_RAISERS:
        return "FINANCE"
    if role in SITE_RAISERS:
        return "SITE"
    if role in HR_RAISERS:
        return "HR"       # HR advances / welfare → Director (PD) gate, no PM
    return "CENTRAL"      # HO Purchasing / Director / Signatory / QS / Admin


def _param(key, default):
    from .models import CompanyParameter

    try:
        return CompanyParameter.objects.get(key=key).value
    except CompanyParameter.DoesNotExist:
        return default


def pyr_doc_threshold():
    """Above this a PYR needs an attachment or a PM override (§5.9).
    Default MVR 5,000."""
    return Decimal(str(_param("pyr_doc_threshold", 5000)))


def needs_doc_override(doc, pr):
    """Over the document threshold with no bill attached: someone other than
    the raiser must agree to pay it without one (§5.9). The PM does that for
    a site request, the Director for a Head-Office one, by approving it —
    there was no other way to give an override, so these requests sat in
    draft for good (owner 2026-09-28)."""
    if doc.salary_advances.exists() or pr.payment_type == "PERMIT_RENEWAL":
        return False
    has_doc = pr.has_supporting_doc or doc.attachments.filter(
        kind__in=("EVIDENCE", "QUOTATION", "ENCLOSURE")).exists()
    return (not has_doc and not pr.override_by_id
            and in_rufiyaa(pr.amount_requested, pr.currency) >= pyr_doc_threshold())


def in_rufiyaa(amount, currency):
    """A requested amount as rufiyaa, for rules written in rufiyaa.

    The document threshold compared the raw figure whatever the currency, so a
    USD 400 request — MVR 6,168, well over the limit — read as "under 5,000"
    and needed no bill. It mattered little while only Head Office could raise
    in dollars; it matters now that a site can (owner 2026-09-07).
    """
    if (currency or "MVR") == "MVR":
        return Decimal(amount or 0)
    from . import fx
    return fx.to_mvr(Decimal(amount or 0), currency)


def create_payment_request(doc, data, user):
    """Create the typed PaymentRequest row alongside the PYR document
    (called from document_create). Validation of the supporting-document
    rule happens at submit, not here."""
    # What the money is (owner 2026-11-10). Dollars bought for rufiyaa, GST
    # handed to MIRA or a creditor from before the books is nobody's cost:
    # the request books to the pool head of its kind, which every cost
    # report leaves out. Only head office raises such a request.
    booking = (data.get("booking") or "COST").upper()
    if booking not in ("COST", "CURRENCY_EXCHANGE", "GST_SETTLEMENT",
                       "PRIOR_PERIOD"):
        return None, "That kind of payment is not one a request can be."
    if booking != "COST":
        if not doc.site.is_head_office:
            return None, ("Only head office raises a currency exchange, a "
                          "tax payment or a prior-period creditor. A site's "
                          "payment is a cost.")
        cost_head = costing.by_code(costing.BOOKING_HEADS[booking])
        if cost_head is None:
            return None, "The pool head for that kind of payment is missing."
    else:
        try:
            cost_head = CostHead.objects.get(pk=data.get("cost_head_id"),
                                             is_active=True)
        except CostHead.DoesNotExist:
            return None, "A valid cost head is required."
        if cost_head.is_pool:
            return None, ("That cost head is a Head Office pool, not a "
                          "project head.")
    # A fleet cost head needs its vehicle (the cost centre); a project head
    # never carries one.
    vehicle = job = None
    if cost_head.rental:
        from .models import MaintenanceJob, Vehicle
        vehicle = Vehicle.objects.filter(pk=data.get("vehicle_id"), is_active=True).first()
        if vehicle is None:
            return None, "A fleet cost head needs the vehicle it is for."
        if data.get("maintenance_job_id"):
            job = MaintenanceJob.objects.filter(pk=data["maintenance_job_id"], vehicle=vehicle).first()
            if job is None:
                return None, "That job card is not on this vehicle."
    elif data.get("vehicle_id"):
        return None, "Only a fleet cost head is charged to a vehicle."
    # Salary advance/loan: a worker breakdown drives the amount and payee
    salary_lines = data.get("salary_lines") or []
    # Work-permit renewal: a per-worker fee breakdown drives the amount
    permit_lines = data.get("permit_lines") or []
    payee = (data.get("payee") or "").strip()
    purpose = (data.get("purpose") or "").strip()
    if salary_lines:
        parsed, err = _parse_salary_lines(salary_lines)
        if err:
            return None, err
        amount = sum((ln["amount"] for ln in parsed), Decimal("0"))
        payee = payee or f"Salary advances — {doc.site.code}"
        purpose = purpose or "Staff salary advance / loan"
    elif permit_lines:
        parsed_permits, err = _parse_permit_lines(permit_lines)
        if err:
            return None, err
        amount = sum((ln["fee"] for ln in parsed_permits), Decimal("0"))
        payee = payee or "Work-permit renewals"
        purpose = purpose or "Work-permit renewals"
    else:
        try:
            amount = Decimal(str(data.get("amount_requested") or 0))
        except (TypeError, ValueError):
            return None, "Amount is invalid."
    if amount <= 0:
        return None, "Amount must be greater than zero."
    if not payee:
        return None, "Payee is required."
    if not purpose:
        return None, "Purpose is required."
    # Currency: MVR always allowed; USD only for Head-Office centres.
    currency = (data.get("currency") or "MVR").upper()[:3]
    if currency not in ("MVR", "USD"):
        return None, "Currency must be MVR or USD."
    if currency != "MVR" and user.role not in USD_RAISERS:
        return None, "Your role cannot raise a payment request."
    # A commercial cost head (Insurance & Bonds…) routes to the Director for
    # approval then Finance, skipping the site PM — whoever raises it.
    # A fleet cost goes on the Head-Office chain whoever raises it (a PM who
    # also runs the fleet raises it as Rental, not as site).
    origin = ("COMMERCIAL" if cost_head.commercial
              else "CENTRAL" if cost_head.rental else origin_for(user.role))
    pr = PaymentRequest.objects.create(
        document=doc,
        payment_type="ADVANCE" if salary_lines
        else "PERMIT_RENEWAL" if permit_lines
        else data.get("payment_type", "DIRECT"),
        cost_head=cost_head, booking=booking,
        vehicle=vehicle, maintenance_job=job,
        payee=payee,
        payment_method=data.get("payment_method", "BANK"),
        payee_account=data.get("payee_account", ""),
        currency=currency,
        origin=origin,
        amount_requested=amount,
        required_by=data.get("required_by") or None,
        purpose=purpose,
        is_urgent=bool(data.get("is_urgent")),
        urgent_reason=data.get("urgent_reason", ""),
        has_supporting_doc=bool(data.get("has_supporting_doc")),
        no_doc_reason=data.get("no_doc_reason", ""),
        # Tie the payment to a subcontract so it nets off that subcontractor's
        # next valuation — an advance, a part payment, anything (owner
        # 2026-08-13).
        subcontract_agreement_id=data.get("subcontract_agreement_id") or None,
    )
    if salary_lines:
        _create_salary_advances(doc, parsed, data)
    if permit_lines:
        _create_permit_renewals(doc, parsed_permits, user)
    return pr, None


def _parse_salary_lines(raw):
    """Validate advance/loan lines: {employee_id, kind, amount, months}."""
    from .models import Employee

    out = []
    for ln in raw:
        try:
            emp = Employee.objects.get(pk=ln.get("employee_id"))
        except Employee.DoesNotExist:
            return None, "Unknown employee in a salary-advance line."
        try:
            amt = Decimal(str(ln.get("amount") or 0))
        except (TypeError, ValueError):
            return None, "A salary-advance amount is invalid."
        if amt <= 0:
            return None, "Salary-advance amounts must be positive."
        kind = "LOAN" if ln.get("kind") == "LOAN" else "ADVANCE"
        months = int(ln.get("months") or 1) if kind == "LOAN" else 1
        if months < 1:
            months = 1
        out.append({"employee": emp, "amount": amt, "kind": kind,
                    "months": months})
    if not out:
        return None, "Add at least one worker."
    return out, None


def _parse_permit_lines(raw):
    """Validate permit-renewal lines: {employee_id, months}. The fee is the
    company work-permit monthly rate × months — computed here, never taken from
    the client, so there are no arithmetic errors and no per-line entry."""
    from .models import Employee
    from .permits import monthly_fee

    rate = monthly_fee()
    if rate <= 0:
        return None, ("Set the work-permit monthly fee in Company settings "
                      "before raising a renewal.")
    out = []
    for ln in raw:
        try:
            emp = Employee.objects.get(pk=ln.get("employee_id"))
        except Employee.DoesNotExist:
            return None, "Unknown employee in a permit-renewal line."
        try:
            months = int(ln.get("months") or 0)
        except (TypeError, ValueError):
            return None, "Renewal months must be a whole number."
        if months < 1:
            return None, "Renewal months must be at least 1."
        fee = (rate * months).quantize(Decimal("0.01"))
        out.append({"employee": emp, "months": months, "fee": fee})
    if not out:
        return None, "Select at least one worker to renew."
    return out, None


def _create_permit_renewals(doc, parsed, user):
    """Record each renewal as PENDING against this PYR — the expiries move
    forward only when Finance pays it (see permits.apply_for_document)."""
    from . import permits

    for ln in parsed:
        permits.schedule(ln["employee"], ln["months"], ln["fee"],
                         f"Batch renewal {doc.ref}", user, document=doc)


def _create_salary_advances(doc, parsed, data):
    from .models import SalaryAdvance

    # First deduction period: caller may name it; else the month after the PYR
    y = data.get("deduct_year")
    m = data.get("deduct_month")
    if not (y and m):
        base = doc.doc_date or date.today()
        m = base.month + 1
        y = base.year + (1 if m > 12 else 0)
        m = 1 if m > 12 else m
    for ln in parsed:
        SalaryAdvance.objects.create(
            document=doc, employee=ln["employee"], kind=ln["kind"],
            amount=ln["amount"], months=ln["months"],
            period_year=int(y), period_month=int(m))


def _transition(doc, new_status):
    return new_status in Document.TRANSITIONS["PYR"].get(doc.status, set())

  # noqa: E305


def _record(doc, action, user, comment="", result=""):
    Approval.objects.create(
        document=doc, revision=doc.current_revision, action=action,
        result=result, actor=user, actor_role=user.role, comment=comment)


def _set_status(doc, new_status, action, user, comment=""):
    old = doc.status
    doc.status = new_status
    doc.save(update_fields=["status", "updated_at"])
    _record(doc, action, user, comment=comment)
    audit("document", doc.id, f"PYR_{action}", actor=user,
          from_state=old, to_state=new_status, detail={"ref": doc.ref})
    from .notify import notify_document
    notify_document(doc, user)  # alert whoever it now blocks


def _is_pm_for(user, doc):
    if user.role == "ADMIN":
        return True
    if user.role != "PM":
        return False
    return doc.site.is_current_pm(user)      # any co-PM of the site


# ---- Actions --------------------------------------------------------------

def pyr_action(request, doc, action_name):
    """PYR-specific action dispatcher, called from document_action for PYR
    documents. Returns a Response (error or serialized doc handled by the
    caller); returning None means success."""
    pr = doc.payment_request
    user = request.user
    data = request.data
    comment = data.get("comment", "")

    if action_name == "submit":
        if user.role not in RAISER_ROLES:
            return Response({"detail": "Only the site team raises a PYR."},
                            status=403)
        if not _transition(doc, "SUBMITTED"):
            return Response({"detail": f"Cannot submit from {doc.status}."},
                            status=400)
        # Supporting-document control (§5.9). A salary advance / loan is exempt
        # — its per-worker breakdown IS the record and it just needs approval,
        # so no bill/reason and no over-threshold override (owner 2026-08-08).
        # Keyed on the presence of advance lines, so a generic "Advance" payment
        # (no worker breakdown) still needs a document like any other PYR.
        is_salary_advance = doc.salary_advances.exists()
        # A work-permit renewal has no bill to attach and never will: the fee
        # is the government rate held in Company settings, multiplied by the
        # months the app itself worked out, and the per-worker breakdown IS
        # the record. Demanding a document left HR's batch stranded in draft
        # (owner 2026-08-13).
        is_permit_renewal = pr.payment_type == "PERMIT_RENEWAL"
        exempt_doc = is_salary_advance or is_permit_renewal
        has_doc = pr.has_supporting_doc or doc.attachments.filter(
            kind__in=("EVIDENCE", "QUOTATION", "ENCLOSURE")).exists()
        if not exempt_doc and not has_doc \
                and not pr.no_doc_reason.strip():
            return Response({"detail": "Attach a bill/quotation, or give a "
                                       "reason for no supporting document."},
                            status=400)
        # Over the threshold with no bill: it goes, with its reason, to the
        # person who must agree to pay without one — the site PM (who
        # approves site requests anyway) or, for a Head-Office request that
        # would otherwise clear straight to a voucher, the Director.
        override_needed = needs_doc_override(doc, pr)
        _set_status(doc, "SUBMITTED", "SUBMIT", user, comment)
        if override_needed and pr.origin != "SITE":
            pass                    # waits at SUBMITTED for the Director
        elif pr.origin == "HR" and not pr.is_capitalized and not is_permit_renewal:
            # HR advances / welfare wait for the Director (PD) — no PM, and kept
            # separate from onboarding (which has no PD layer). It stays at
            # SUBMITTED until the Director approves it onto a voucher.
            pass
        elif pr.origin != "SITE" or pr.is_capitalized or is_permit_renewal:
            # Everything else except a plain site PYR skips approval and clears
            # straight to a Payment Voucher for signatory approval: CENTRAL (HO
            # Purchasing, QS, Director…), FINANCE (rent, salaries…), ONBOARDING
            # recruitment fees, COMMERCIAL insurance/bond premiums (owner
            # 2026-08-05 — no PM/Director), capitalized import charges, and
            # work-permit renewals (owner 2026-08-13: a statutory fee at a
            # fixed rate is nobody's decision to approve).
            _set_status(doc, "DIRECTOR_APPROVED", "CLEAR_TO_VOUCHER", user,
                        "No approval step — authorised on a Payment Voucher")
        return None

    if action_name == "approve":
        # Approving a request that has no bill over the threshold IS the
        # override: record who gave it (never the raiser).
        def _override():
            if needs_doc_override(doc, pr):
                pr.override_by = user
                pr.save(update_fields=["override_by"])
        if doc.status == "SUBMITTED":
            if pr.origin == "SITE":
                if not _is_pm_for(user, doc):
                    return Response({"detail": "The site PM approves first."},
                                    status=403)
                _override()
                _set_status(doc, "PM_APPROVED", "PM_APPROVE", user, comment)
                return None
            # Director approval at SUBMITTED — now only a legacy fallback for an
            # old non-site request still sitting here. New CENTRAL / FINANCE /
            # ONBOARDING / COMMERCIAL requests all clear straight to a voucher at
            # submit (no Director step, owner 2026-08-05).
            if user.role not in ("DIRECTOR", "ADMIN"):
                return Response({"detail": "Director approval required."},
                                status=403)
            if doc.created_by_id == user.id and (
                    user.role != "ADMIN" or needs_doc_override(doc, pr)):
                return Response({"detail": "You cannot approve your own "
                                           "request."}, status=403)
            _override()
            _set_status(doc, "DIRECTOR_APPROVED", "DIRECTOR_APPROVE", user,
                        comment)
            return None
        if doc.status == "PM_APPROVED":
            if user.role not in ("DIRECTOR", "ADMIN"):
                return Response({"detail": "Director approval required."},
                                status=403)
            _set_status(doc, "DIRECTOR_APPROVED", "DIRECTOR_APPROVE", user,
                        comment)
            return None
        return Response({"detail": f"Cannot approve from {doc.status}."},
                        status=400)

    if action_name == "authorise":
        # Authorisation now happens ONLY on a Payment Voucher (M6d) — a
        # signatory approves a batch, not each PYR individually.
        return Response({"detail": "Payment requests are authorised on a "
                                   "Payment Voucher (Finance builds it, a "
                                   "signatory approves it)."}, status=400)

    if action_name == "pay":
        if doc.status != "AUTHORISED":
            return Response({"detail": f"Cannot pay from {doc.status}."},
                            status=400)
        if user.role not in ("FINANCE", "ADMIN"):
            return Response({"detail": "Finance executes payment."},
                            status=403)
        # The approved part this payment settles — the whole request, or a
        # part of it with the balance left for a later voucher (owner
        # 2026-10-27). None for a request authorised before part payment.
        from . import vouchers
        line = vouchers.unpaid_line(doc=doc)
        expected = line.amount if line else pr.amount_requested
        try:
            amount_paid = Decimal(str(data.get("amount_paid", expected)))
        except (TypeError, ValueError):
            return Response({"detail": "Amount paid is invalid."}, status=400)
        variance = data.get("variance_reason", "")
        if amount_paid != expected and not variance.strip():
            return Response({"detail": "A variance reason is required when "
                                       "the paid amount differs."}, status=400)
        final = vouchers.is_final(line, doc=doc) if line else True
        before = vouchers.paid_so_far(doc=doc) if line else Decimal("0")
        # the day the money left the bank: as given, else the day the
        # accountant checked the voucher (accounts 2026-12-02)
        paid_on, bad = vouchers.payment_date(
            data.get("paid_date"), line.voucher if line else None)
        if bad:
            return Response({"detail": bad}, status=400)
        # A USD request posts to the (MVR) cost ledger converted at the rate
        # applied when paying — entered, else the company MVR-per-USD rate.
        if pr.currency == "USD":
            from . import fx
            # The MVR/USD rate is a peg — it does not vary by bank or by
            # payment, so nobody enters it per payment (owner 2026-08-13).
            # It came from a box on the pay form, and Finance kept typing the
            # CONVERTED MVR AMOUNT there instead: 18 of 24 USD payments, e.g.
            # 462,600 for a $30,000 payment, which the ledger then multiplied
            # by, booking billions of rufiyaa of phantom project cost. Any
            # fx_rate sent by a client is now ignored outright; the company
            # rate is stored on the request so the conversion stays auditable
            # if the peg ever moves.
            rate = fx.usd_rate()
            pr.fx_rate = rate
            ledger_amount = (amount_paid * rate).quantize(Decimal("0.01"))
        else:
            ledger_amount = amount_paid
        pr.amount_paid = before + amount_paid
        pr.paid_date = paid_on
        pr.payment_ref = data.get("payment_ref", "")
        pr.payment_method = data.get("payment_method", pr.payment_method)
        pr.variance_reason = variance
        pr.paid_by = user
        pr.save(update_fields=["amount_paid", "fx_rate", "paid_date",
                               "payment_ref", "payment_method",
                               "variance_reason", "paid_by"])
        # Finance attaches the transfer slip / cheque copy (owner request)
        slip = getattr(request, "FILES", {}).get("file")
        if slip is not None:
            from .models import Attachment

            Attachment.objects.create(
                document=doc, revision=doc.current_revision,
                kind="PAYMENT_SLIP", file=slip, file_name=slip.name,
                content_type=slip.content_type or "", size_bytes=slip.size,
                caption=pr.payment_ref or "payment slip", uploaded_by=user)
        # every row this payment posts is tagged to its voucher line
        with costing.for_line(line):
            from . import subcontract

            if pr.payment_type == "PETTY_CASH_REPLENISH":
                # The Paid leg is posted per expense (under each entry's cost
                # head) and the float restored — never double-counting the
                # already-Incurred expenses (§6B.3.4, §6C.3.3)
                from . import petty_cash

                petty_cash.on_replenish_paid(doc, user)
            elif doc.salary_advances.exists():
                # A salary advance/loan is a prepayment recouped from payroll — the
                # labour expense is recognised in the payroll month-lock, so this
                # PYR posts nothing to the cost ledger to avoid double counting.
                pass
            elif subcontract.is_advance_prepayment(pr):
                # A subcontract advance is a prepayment recovered from the
                # certificates, and each certificate posts the work it certifies —
                # so the advance itself posts no project cost. Its GST is still
                # recoverable input tax and goes to the pool.
                subcontract.on_advance_paid(doc, pr, user)
            elif pr.is_capitalized and _payroll_run_paid_here(doc):
                # A run's salaries, paid as one payment: the run booked the
                # labour as Incurred when it locked; the money leaving is the
                # Paid side, split by site as the cost was (owner 2026-10-12).
                from . import payroll
                payroll.post_run_paid(_payroll_run_paid_here(doc), user,
                                      posted_on=pr.paid_date, document=doc)
            elif pr.is_capitalized:
                # An import charge already capitalized into the material's landed
                # cost at receipt — the PYR pays the agent but posts nothing here,
                # to avoid double counting (import-charge-payments).
                pass
            elif pr.booking == "PAYABLE_SETTLEMENT":
                # The payables it pays posted the Paid leg at their own
                # site when Finance applied the request (owner 2026-11-10).
                pass
            else:
                costing.post(site=doc.site, cost_head=pr.cost_head, state="PAID",
                             source="PYR", amount=ledger_amount,
                             currency="MVR", document=doc, actor=user,
                             posted_on=pr.paid_date, **cost_centre(pr))
                costing.post(site=doc.site, cost_head=pr.cost_head,
                             state="INCURRED", source="PYR", amount=ledger_amount,
                             currency="MVR", document=doc, actor=user,
                             posted_on=pr.paid_date, **cost_centre(pr))
            # Work-permit renewals extend the expiries only now, on payment
            if final and pr.payment_type == "PERMIT_RENEWAL":
                from . import permits

                permits.apply_for_document(doc, user)
            # An onboarding fee paid clears that stage's gate — tell HR
            if final and hasattr(doc, "onboarding_fee"):
                from . import onboarding

                onboarding.on_fee_paid(doc, user)
            # A bond/insurance premium paid → the cover can now be issued
            from . import bonds

            if final:
                bonds.on_pyr_paid(doc, user)
        if line:
            vouchers.mark_line_paid(line, amount_paid, user,
                                    pr.payment_ref, on=paid_on)
        if final:
            _set_status(doc, "PAID", "PAY", user, comment)
        else:
            # a balance left, or another approved part still to pay
            waiting = vouchers.unpaid_line(doc=doc)
            _set_status(doc, "AUTHORISED" if waiting else "PART_PAID", "PAY",
                        user, comment or f"Part paid {amount_paid:,.2f} of "
                        f"{pr.amount_requested:,.2f}")
        return None

    if action_name == "return":
        if doc.status not in ("SUBMITTED", "PM_APPROVED", "DIRECTOR_APPROVED"):
            return Response({"detail": f"Cannot return from {doc.status}."},
                            status=400)
        reason = data.get("reason_category", "")
        note = data.get("note", "") or comment
        if reason not in RETURN_REASONS or not note.strip():
            return Response({"detail": "A reason category and a note to the "
                                       "raiser are required."}, status=400)
        # Only the approver at (or above) the current stage may return
        if not _may_act_at_stage(user, doc):
            return Response({"detail": "You are not an approver for this "
                                       "PYR at its current stage."},
                            status=403)
        pr.returned_reason = reason
        pr.returned_note = note
        pr.returned_by = user
        pr.returned_at = timezone.now()
        pr.save(update_fields=["returned_reason", "returned_note",
                               "returned_by", "returned_at"])
        # No cost reversal — nothing was committed before authorisation
        _set_status(doc, "DRAFT", "RETURN", user, f"[{reason}] {note}")
        return None

    if action_name == "withdraw-authorisation":
        if doc.status != "AUTHORISED":
            return Response({"detail": "Only an authorised, unpaid PYR can "
                                       "have its authorisation withdrawn."},
                            status=400)
        if user.role not in ("FINANCE", "ADMIN"):
            return Response({"detail": "Finance withdraws authorisation."},
                            status=403)
        note = data.get("note", "") or comment
        if not note.strip():
            return Response({"detail": "A reason note is required."},
                            status=400)
        from . import vouchers
        if vouchers.paid_so_far(doc=doc) > 0:
            return Response({"detail": "Part of it is already paid — void "
                                       "the voucher of the part still to pay "
                                       "instead."}, status=400)
        # its voucher line no longer holds anything: marked queried, so the
        # request counts in full again when it comes back (owner 2026-10-27)
        vouchers._live(source_document=doc, status="APPROVED").update(
            status="QUERIED", query_note=f"Authorisation withdrawn: {note}"[:500])
        pr.withdrawn_by = user
        pr.withdrawn_at = timezone.now()
        pr.withdrawn_reason = note
        pr.save(update_fields=["withdrawn_by", "withdrawn_at",
                               "withdrawn_reason"])
        costing.reverse_document(doc, actor=user)  # reverse the COMMITTED row
        _set_status(doc, "DRAFT", "WITHDRAW_AUTHORISATION", user, note)
        return None

    if action_name == "reject":
        if doc.status not in ("SUBMITTED", "PM_APPROVED", "DIRECTOR_APPROVED"):
            return Response({"detail": f"Cannot reject from {doc.status}."},
                            status=400)
        if not _may_act_at_stage(user, doc):
            return Response({"detail": "Not an approver for this PYR."},
                            status=403)
        _set_status(doc, "REJECTED", "REJECT", user, comment)
        return None

    if action_name == "cancel":
        if doc.status != "DRAFT":
            return Response({"detail": "Only a draft PYR can be cancelled."},
                            status=400)
        if doc.created_by_id != user.id and user.role != "ADMIN":
            return Response({"detail": "Only the raiser cancels a draft."},
                            status=403)
        _set_status(doc, "CANCELLED", "CANCEL", user, comment)
        return None

    return Response({"detail": f"Unknown PYR action '{action_name}'."},
                    status=400)


def _may_act_at_stage(user, doc):
    """Whether the user is an approver for the PYR's current stage (used by
    return/reject, which any current-or-later approver may do)."""
    if user.role == "ADMIN":
        return True
    if doc.status == "SUBMITTED":
        return _is_pm_for(user, doc) or user.role in ("DIRECTOR", "SIGNATORY",
                                                      "FINANCE")
    if doc.status == "PM_APPROVED":
        return user.role in ("DIRECTOR", "SIGNATORY", "FINANCE")
    if doc.status == "DIRECTOR_APPROVED":
        return user.role in ("SIGNATORY", "FINANCE")
    return False
