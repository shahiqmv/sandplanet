"""Payment Voucher API (M6d). Finance builds and submits vouchers; a
signatory approves or queries them."""
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db.models import Count, Q
from django.utils import timezone

from rest_framework.decorators import api_view
from rest_framework.response import Response

from . import vouchers
from .audit import audit
from .models import Document


def _line_paid(ln):
    """Whether a voucher line is paid — the same rule as _line_info but without
    building the full dict (used by the dashboard's settled count). A line
    is one payment or one part of one (owner 2026-10-27): it is paid when
    its own payment is recorded; before part payment, by its source."""
    if ln.paid_amount is not None:
        return True
    if ln.source_document_id and ln.pr_rows:
        return False    # its own suppliers, not all paid yet
    if ln.source_milestone_id:
        return ln.source_milestone.status == "PAID"
    if ln.source_payable_id:
        return ln.source_payable.status == "SETTLED"
    if ln.source_document_id is None:
        return False                    # released — see _released_line
    src = ln.source_document
    if src.doc_type == "PYR":
        return src.status == "PAID"
    if src.doc_type == "PR" and src.current_revision_id:
        cash_rows = [l for l in src.current_revision.lines.all()
                     if (l.amount_cash or 0) > 0]
        return (all((l.action_taken or "").strip() for l in cash_rows)
                if cash_rows else True)
    return False


def _pv_pay_summary(pv):
    """Cheap paid/settled summary for the Finance dashboard — reads prefetched
    lines, skips the approvals + full line dicts that _voucher_info builds."""
    total = Decimal("0")
    approved = paid = 0
    currency = "MVR"
    for i, ln in enumerate(pv.voucher_lines.all()):
        if i == 0:
            currency = ln.currency
        total += ln.amount or Decimal("0")
        if ln.status != "APPROVED":
            continue
        approved += 1
        if _line_paid(ln):
            paid += 1
    return {"ref": pv.ref, "total": total, "currency": currency,
            "paid": paid, "lines": approved,
            "settled": approved > 0 and paid == approved}


def _released_line(line):
    """A line whose source has been let go.

    Voiding a voucher releases the milestone it held — otherwise the PROTECT
    FK freezes that order's payment schedule for good (IPR-047). The line
    stays on the voided voucher as a record of what was asked for, so it has
    to be readable with nothing behind it (owner 2026-09-01)."""
    note = (line.source_note or "").strip()
    ref, _, purpose = note.partition(" — ")
    if not purpose:                     # a free-form note is all purpose
        ref, purpose = "", note
    return {"line_id": line.id, "ref": ref or "—", "doc_type": "RELEASED",
            "site_code": "HO", "amount": line.amount,
            "currency": line.currency, "status": line.status,
            "query_note": line.query_note, "source_status": "RELEASED",
            "payee": "", "cost_head": "", "purpose": purpose or "Released",
            "paid": False}


def _payable_head(p):
    """The cost head a payable is booked to when it is paid — the rent
    contract's, the bill account's, the subcontract head, the PR row's — so
    the voucher says what the books will (owner 2026-11-19: a phone bill
    printed as "Materials")."""
    if p.payroll_line_id:
        return "Salary"
    if p.rent_due_id and p.rent_due.contract.cost_head_id:
        return p.rent_due.contract.cost_head.name
    if p.bill_charge_id and p.bill_charge.account.cost_head_id:
        return p.bill_charge.account.cost_head.name
    if p.document_id and p.document.doc_type == "SVC":
        from .subcontract import _subcontract_head
        return _subcontract_head().name
    if p.document_line_id and p.document_line.cost_head_id:
        return p.document_line.cost_head.name
    return "Materials"


def _part_info(line):
    """Whether a line pays only part of what is owed, and of how much."""
    from decimal import Decimal as _D
    if line.source_milestone_id:
        full = vouchers.milestone_amount(line.source_milestone)
    elif line.source_payable_id:
        full = line.source_payable.amount
    elif line.source_document_id and line.source_document.doc_type == "PYR":
        full = line.source_document.payment_request.amount_requested
    else:
        return {}
    return {"is_part": (line.amount or _D("0")) < (full or _D("0")),
            "full_amount": full, "paid_amount": line.paid_amount}


def _line_info(line):
    if line.source_milestone_id:
        m = line.source_milestone
        order = m.order
        return {"line_id": line.id, "ref": order.document.ref,
                "doc_type": "MILESTONE", "site_code": "HO",
                "amount": line.amount, "currency": line.currency,
                "status": line.status, "query_note": line.query_note,
                "source_status": m.status,
                "payee": order.supplier.name, "cost_head": "Imports",
                "purpose": m.label, "milestone_label": m.label,
                "pi_ref": order.pi_ref,
                "payment_ref": line.paid_ref or m.tt_ref,
                "mvr_paid": line.paid_local or m.mvr_paid,
                # the TT itself is executed on the Import Payments page
                "paid": _line_paid(line), **_part_info(line)}
    if line.source_payable_id:
        p = line.source_payable
        pay = p.payroll_line if p.payroll_line_id else None
        if pay is not None:
            purpose = (f"Salary {pay.run.year}-{pay.run.month:02d} · "
                       f"{pay.employee.emp_no}")
        elif p.self_raised:
            purpose = f"{p.terms} · due {p.due_date or '—'}"
        else:
            purpose = (f"Credit payable · terms {p.terms or '—'} · due "
                       f"{p.due_date or '—'}")
        return {"line_id": line.id, "ref": p.ref_label,
                "rent_contract": (p.rent_due.contract_id
                                  if p.rent_due_id else None),
                "self_raised": p.self_raised,
                "doc_type": "PAYABLE",
                "site_code": p.site.code if p.site_id else "HO",
                "amount": line.amount, "currency": line.currency,
                "status": line.status, "query_note": line.query_note,
                "source_status": p.status, "payable_id": p.id,
                "is_salary": pay is not None,
                "payee": p.vendor,
                "cost_head": _payable_head(p),
                "purpose": purpose,
                "payment_ref": line.paid_ref or p.settled_ref,
                "slip_url": _payable_slip_url(line),
                "paid": _line_paid(line), **_part_info(line)}
    if line.source_document_id is None:
        return _released_line(line)
    src = line.source_document
    info = {"line_id": line.id, "ref": src.ref, "doc_type": src.doc_type,
            "site_code": src.site.code, "amount": line.amount,
            "currency": line.currency,
            "status": line.status, "query_note": line.query_note,
            "source_status": src.status, "paid": False}
    if src.doc_type == "PYR" and hasattr(src, "payment_request"):
        pr = src.payment_request
        info.update({"payee": pr.payee, "cost_head": pr.cost_head.name,
                     "purpose": pr.purpose, "payment_type": pr.payment_type,
                     "has_supporting_doc": pr.has_supporting_doc,
                     "currency": pr.currency,
                     "payment_method": pr.payment_method,
                     "amount_paid": line.paid_amount or pr.amount_paid,
                     "payment_ref": line.paid_ref or pr.payment_ref,
                     "paid": _line_paid(line), **_part_info(line)})
    if src.doc_type == "PR":
        # Only CASH vendors are paid on the voucher; credit vendors are
        # committed as payables and settled via the payables flow, so they are
        # not shown here as payments (owner 2026-07-16).
        rows = []
        mine = vouchers.line_pr_rows(line)
        for ln in src.current_revision.lines.all():
            cash = ln.amount_cash or 0
            if cash <= 0 or ln.id not in mine:
                continue    # a supplier on another part's voucher
            # an advance carries its share of the row's GST, not all of it
            from .procurement import _gst_share
            gst = _gst_share(ln, cash)
            rows.append({"line_id": ln.id,
                         "vendor": ln.vendor or ln.free_text_desc,
                         "is_advance": (ln.amount_credit or 0) > 0,
                         "amount_cash": cash, "amount_credit": 0,
                         "gst_amount": gst, "gross": cash + gst,
                         "currency": (ln.currency or "MVR"),
                         "is_credit": False, "po_ref": ln.po_ref,
                         "payment_ref": ln.action_taken,
                         "paid": bool((ln.action_taken or "").strip())})
        info.update({
            "payee": ", ".join(r["vendor"] for r in rows if r["vendor"])
                     or "(procurement)",
            "cost_head": "Materials", "purpose": "Procurement",
            "vendor_rows": rows,
            # an all-credit PR has no cash rows — nothing to pay here
            "paid": all(r["paid"] for r in rows)})
    return info


def _line_with_date(line):
    info = _line_info(line)
    info["paid_on"] = line.paid_on
    rows = info.get("vendor_rows")
    if rows:
        # each supplier's own day: one line can pay several, by transfers
        # on different days, and keeps only the last one's
        days = vouchers.supplier_paid_days(line)
        for r in rows:
            r["paid_on"] = days.get(r["line_id"]) if r["paid"] else None
    return info


def _voucher_info(pv):
    lines = [_line_with_date(ln) for ln in pv.voucher_lines.select_related(
        "source_document__site",
        "source_milestone__order__document",
        "source_milestone__order__supplier",
        "source_payable__document", "source_payable__site",
        "source_payable__rent_due__contract",
        "source_payable__bill_charge__account",
        "source_payable__payroll_line__employee",
        "source_payable__payroll_line__run").order_by("id")]
    approved = [ln for ln in lines if ln["status"] == "APPROVED"]
    currency = lines[0]["currency"] if lines else "MVR"
    ba = pv.debit_account
    approvals = list(pv.approvals.select_related("actor")
                     .order_by("acted_at"))
    checked = [a.acted_at for a in approvals if a.action == "CHECK"]
    return {
        "ref": pv.ref, "status": "VOID" if pv.is_void else pv.status,
        # the day the accountant checked it: the day its payments are put
        # through at the bank, so what a payment is dated unless said
        "checked_on": (timezone.localtime(checked[-1]).date()
                       if checked else None),
        # a salary batch has a bank list to download, a supplier voucher doesn't
        "has_salaries": any(ln.get("is_salary") for ln in lines),
        "is_void": pv.is_void, "void_reason": pv.void_reason,
        "debit_account": ({"id": ba.id, "label": ba.label,
                           "bank_name": ba.bank_name, "account_no": ba.account_no,
                           "currency": ba.currency,
                           "is_cash": ba.is_cash} if ba else None),
        "void_requested": bool(pv.void_requested_by_id) and not pv.is_void,
        "void_requested_by": (pv.void_requested_by.full_name
                              if pv.void_requested_by_id else None),
        "doc_date": pv.doc_date,
        "prepared_by": pv.created_by.full_name if pv.created_by else None,
        "currency": currency,
        "total": sum(ln["amount"] for ln in lines),
        "paid_count": sum(1 for ln in approved if ln["paid"]),
        "approved_count": len(approved),
        "settled": bool(approved) and all(ln["paid"] for ln in approved),
        "lines": lines,
        "approvals": [{"action": a.action, "by": a.actor.full_name,
                       "role": a.actor_role, "at": a.acted_at,
                       "comment": a.comment}
                      for a in approvals],
    }


@api_view(["GET"])
def awaiting_voucher(request):
    """Director-approved PR/PYR/IPR and due overseas TT milestones awaiting
    authorisation on a voucher."""
    if request.user.role not in ("FINANCE", "ADMIN", "SIGNATORY"):
        return Response({"detail": "Finance builds vouchers."}, status=403)
    out = []
    for doc in vouchers.awaiting_voucher():
        # When it reached Finance — the Director's approval — beside the day
        # it was raised. A queue of eighteen with no dates cannot be worked
        # oldest first (owner 2026-09-12).
        last = (doc.approvals.filter(action__in=("APPROVE", "CLEAR_TO_VOUCHER"))
                .order_by("-acted_at").first())
        b = vouchers.balance(doc=doc)
        row = {"kind": "DOC", "ref": doc.ref, "doc_type": doc.doc_type,
               "site_code": doc.site.code, "doc_date": doc.doc_date,
               "approved_at": last.acted_at.date() if last else None,
               # what is left to pay — all of it, unless part is already
               # vouchered or paid (owner 2026-10-27)
               "amount": b["balance"], "full_amount": b["full"],
               "paid_so_far": vouchers.paid_so_far(doc=doc),
               "part_paid": b["vouchered"] > 0,
               "whole_only": vouchers.paid_whole(doc=doc),
               "currency": vouchers.source_currency(doc)}
        if doc.doc_type == "PR":
            row["pr_rows"] = [
                {"id": r.id, "vendor": r.vendor or r.free_text_desc,
                 "amount": vouchers.pr_row_amount(r)}
                for r in vouchers.pr_open_rows(doc)]
        if doc.doc_type == "PYR" and hasattr(doc, "payment_request"):
            pr = doc.payment_request
            row.update({"payee": pr.payee, "cost_head": pr.cost_head.name,
                        "purpose": pr.purpose, "origin": pr.origin,
                        "has_supporting_doc": pr.has_supporting_doc})
        else:
            row.update({"payee": "(procurement)", "cost_head": "Materials"})
        out.append(row)
    # Overseas milestones are no longer offered here: they are picked on the
    # International Payables register, one supplier at a time, where the
    # pending balances and pay-by dates are (owner 2026-08-23). The voucher
    # service still accepts milestone_ids — that is what the register posts.
    today = date.today()
    for p in vouchers.awaiting_payables():
        out.append(_payable_row(p, today))
    return Response(out)


def _payable_row(p, today):
    """One outstanding payable as Finance sees it.

    A salary payable names a person, not a vendor, and cannot be transferred
    without an account on file — so the row carries the account it will go to
    and says plainly when there isn't one (owner 2026-09-10). The number is
    shown by its last four digits; the full one belongs on the transfer
    schedule, not on a list screen.
    """
    line = p.payroll_line if p.payroll_line_id else None
    row = {
        "kind": "PAYABLE", "payable_id": p.id,
        "ref": p.ref_label, "doc_type": "PAYABLE",
        "rent_contract": p.rent_due.contract_id if p.rent_due_id else None,
        "self_raised": p.self_raised,
        "site_code": p.site.code if p.site_id else "HO",
        "doc_date": p.due_date, "due_date": p.due_date,
        "overdue": bool(p.due_date and p.due_date < today),
        "amount": vouchers.balance(payable=p)["balance"],
        "full_amount": p.amount,
        "paid_so_far": vouchers.paid_so_far(payable=p),
        "whole_only": vouchers.paid_whole(payable=p),
        "currency": vouchers.payable_currency(p),
        "payee": p.vendor, "group": "SALARY" if line else "CREDIT",
        "cost_head": ("Salary" if line else "Rent" if p.rent_due_id
                      else "Phone / utility bill" if p.bill_charge_id
                      else "Credit payable"),
        "purpose": p.terms if p.self_raised else f"Terms {p.terms or '—'}"}
    if line is None:
        return row
    emp = line.employee
    acct = (emp.bank_account_no or "").strip()
    row.update({
        "emp_no": emp.emp_no,
        "period": f"{line.run.year}-{line.run.month:02d}",
        "bank": emp.bank_name or "",
        "account_tail": acct[-4:] if len(acct) >= 4 else acct,
        "payable_now": bool(acct),
        "cost_head": "Salary",
        "purpose": f"Salary {line.run.year}-{line.run.month:02d}"})
    return row


@api_view(["POST"])
def close_balance(request):
    """Close what is left unpaid with a reason (owner 2026-10-27):
    {kind: DOC|PAYABLE|MILESTONE, ref | id, reason}."""
    from .models import ImportPaymentMilestone, Payable
    if request.user.role not in ("FINANCE", "ADMIN"):
        return Response({"detail": "Finance closes a balance."}, status=403)
    d = request.data
    kind = (d.get("kind") or "").upper()
    target = {}
    if kind == "DOC":
        target["doc"] = Document.objects.filter(ref=d.get("ref"),
                                                is_void=False).first()
    elif kind == "PAYABLE":
        target["payable"] = Payable.objects.filter(pk=d.get("id")).first()
    elif kind == "MILESTONE":
        target["milestone"] = ImportPaymentMilestone.objects.filter(
            pk=d.get("id")).select_related("order__document").first()
    if not target or not next(iter(target.values())):
        return Response({"detail": "Not found."}, status=404)
    err = vouchers.close_balance(request.user, d.get("reason"), **target)
    if err:
        return Response({"detail": err}, status=400)
    return Response({"ok": True})


@api_view(["GET"])
def voucher_transfer_schedule(request, ref):
    """The bank upload list for a voucher's salaries.

    Finance authorises the batch on the voucher and then has to actually make
    the transfers; this is that batch in the shape a bank file wants. It
    carries full account numbers, so it is Finance-only and never a screen.
    """
    from django.http import HttpResponse

    from . import payroll
    if request.user.role not in ("FINANCE", "ADMIN"):
        return Response({"detail": "Finance only."}, status=403)
    pv = Document.objects.filter(doc_type="PV", ref=ref,
                                 is_void=False).first()
    if pv is None:
        return Response({"detail": "No such voucher."}, status=404)
    payables = [ln.source_payable for ln in pv.voucher_lines.select_related(
        "source_payable__payroll_line__employee",
        "source_payable__payroll_line__run").order_by("id")
        if ln.source_payable_id and ln.source_payable.payroll_line_id]
    if not payables:
        return Response({"detail": "This voucher has no salaries on it."},
                        status=400)
    wb = payroll.transfer_schedule(payables)
    resp = HttpResponse(content_type="application/vnd.openxmlformats-"
                        "officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = (
        f'attachment; filename="transfers-{ref}.xlsx"')
    wb.save(resp)
    return resp


@api_view(["GET"])
def payables(request):
    """Outstanding credit payables on their own — the payables page (moved off
    the voucher builder, owner 2026-08-08). Optional ?q search on vendor / ref."""
    if request.user.role not in ("FINANCE", "ADMIN", "SIGNATORY"):
        return Response({"detail": "Finance only."}, status=403)
    today = date.today()
    q = (request.GET.get("q") or "").strip().lower()
    rows = []
    for p in vouchers.awaiting_payables():
        # What we owe is owed under the ORDER, so the order's reference is the
        # one Finance and the vendor both quote. The requisition behind it is
        # kept alongside for traceability (owner 2026-08-22).
        po_ref = (p.document_line.po_ref or "").strip() \
            if p.document_line_id else ""
        ref = po_ref or p.ref_label
        if q and q not in (p.vendor or "").lower() \
                and q not in ref.lower() and q not in p.ref_label.lower() \
                and q not in (p.terms or "").lower():
            continue
        row = _payable_row(p, today)
        row.update({"ref": ref, "po_ref": po_ref, "pr_ref": p.ref_label})
        rows.append(row)
    # one total per currency — USD purchases, rent and salaries sit beside
    # rufiyaa ones, and adding them together meant nothing (owner 2026-10-25)
    totals = {}
    for r in rows:
        c = r.get("currency") or "MVR"
        totals[c] = totals.get(c, Decimal("0")) + Decimal(str(r["amount"] or 0))
    overdue = sum(1 for r in rows if r["overdue"])
    return Response({"payables": rows,
                     "total": totals.get("MVR", Decimal("0")),
                     "totals": totals,
                     "count": len(rows), "overdue": overdue})


@api_view(["POST"])
def payable_due_date(request, pk):
    """Move a payable's due date.

    The date is derived from the vendor's agreed credit period, but a supplier
    withdraws credit, grants an extension, or the terms on the invoice differ
    from the ones recorded — Finance needs to be able to say so rather than
    work around a wrong date (owner 2026-08-22).
    """
    from .models import Payable
    if request.user.role not in ("FINANCE", "ADMIN"):
        return Response({"detail": "Finance sets payment dates."}, status=403)
    p = Payable.objects.filter(pk=pk).first()
    if p is None:
        return Response({"detail": "Not found."}, status=404)
    if p.status != "OUTSTANDING":
        return Response({"detail": f"This payable is already "
                                   f"{p.status.lower()}."}, status=400)
    raw = str(request.data.get("due_date") or "").strip()
    try:
        new_due = date.fromisoformat(raw)
    except ValueError:
        return Response({"detail": "Give a date like 2026-09-15."}, status=400)
    reason = (request.data.get("reason") or "").strip()
    if not reason:
        return Response({"detail": "Say why the date is changing — it is the "
                                   "agreed terms being overridden."},
                        status=400)
    was = p.due_date
    p.due_date = new_due
    p.terms = (f"{p.terms} · due {new_due:%d %b %Y} ({reason})"
               if p.terms else f"Due {new_due:%d %b %Y} ({reason})")
    p.save(update_fields=["due_date", "terms"])
    audit("payable", p.id, "PAYABLE_DUE_DATE_CHANGED", actor=request.user,
          detail={"vendor": p.vendor, "from": str(was), "to": str(new_due),
                  "reason": reason, "document": p.ref_label})
    return Response({"payable_id": p.id, "due_date": p.due_date,
                     "terms": p.terms})


def _status_counts():
    """How many vouchers sit in each state, whatever tab is open — the tabs
    wear the numbers so a signatory sees the queue length without opening it.
    """
    counts = dict(Document.objects.filter(doc_type="PV", is_void=False)
                  .values_list("status").annotate(n=Count("id")))
    return {k: counts.get(k, 0)
            for k in ("DRAFT", "SUBMITTED", "CHECKED", "APPROVED")}


@api_view(["GET", "POST"])
def payment_vouchers(request):
    if request.method == "POST":
        if request.user.role not in ("FINANCE", "ADMIN"):
            return Response({"detail": "Finance builds vouchers."},
                            status=403)
        pvs, err = vouchers.create_vouchers(
            request.data.get("source_refs") or [], request.user,
            milestone_ids=request.data.get("milestone_ids") or [],
            payable_ids=request.data.get("payable_ids") or [],
            bank_account_id=request.data.get("bank_account_id"),
            amounts=request.data.get("amounts") or {},
            pr_rows=request.data.get("pr_rows") or {})
        if err:
            return Response({"detail": err}, status=400)
        # one voucher per payee (owner 2026-11-19): the first is returned as
        # before, and `created` lists them all for the screen to say so
        first = _voucher_info(pvs[0])
        first["created"] = [{"ref": pv.ref, "payee": info["lines"][0]["payee"]
                             if info["lines"] else "",
                             "total": info["total"],
                             "currency": info["currency"]}
                            for pv, info in ((pv, _voucher_info(pv))
                                             for pv in pvs)]
        return Response(first, status=201)
    if request.user.role not in ("FINANCE", "SIGNATORY", "ADMIN"):
        return Response({"detail": "Finance / signatory only."}, status=403)
    qs = Document.objects.filter(doc_type="PV").order_by("-id")
    status = request.GET.get("status")
    if status and status != "all":
        qs = qs.filter(status=status)
    q = (request.GET.get("q") or "").strip()
    if q:
        # by what is on the voucher, not only its own number: the PR / PYR /
        # IPR it pays, the supplier or payee, the transfer reference
        # (owner 2026-10-31)
        on = "voucher_lines__"
        qs = qs.filter(
            Q(ref__icontains=q)
            | Q(**{on + "source_document__ref__icontains": q})
            | Q(**{on + "source_document__payment_request__payee__icontains":
                   q})
            | Q(**{on + "source_milestone__order__document__ref__icontains":
                   q})
            | Q(**{on + "source_milestone__order__supplier__name__icontains":
                   q})
            | Q(**{on + "source_payable__document__ref__icontains": q})
            | Q(**{on + "source_payable__vendor__icontains": q})
            | Q(**{on + "paid_ref__icontains": q})).distinct()
    try:
        limit = min(int(request.GET.get("limit", 25)), 100)
    except (TypeError, ValueError):
        limit = 25
    try:
        offset = max(int(request.GET.get("offset", 0)), 0)
    except (TypeError, ValueError):
        offset = 0
    total = qs.count()
    page = list(qs[offset:offset + limit])
    return Response({
        "vouchers": [_voucher_info(pv) for pv in page],
        "total": total, "offset": offset, "limit": limit,
        "has_more": offset + limit < total,
        "counts": _status_counts(),
        # whether a submitted voucher waits on the accountant (the tabs and
        # the buttons read differently when the company has none)
        "check_required": vouchers.check_required()})


@api_view(["GET"])
def payment_voucher_detail(request, ref):
    try:
        pv = Document.objects.get(ref=ref, doc_type="PV")
    except Document.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)
    if request.user.role not in ("FINANCE", "SIGNATORY", "ADMIN"):
        return Response({"detail": "Finance / signatory only."}, status=403)
    # The counts ride along so the screen can refresh one voucher after
    # working on it — the tabs' numbers included — without reloading the list
    # and losing the reader's place in it (accounts 2026-12-02).
    return Response({**_voucher_info(pv),
                     "check_required": vouchers.check_required(),
                     "counts": _status_counts()})


def _pay_str(li):
    """The payment reference(s) recorded on a line, for the filing PDF."""
    if li["doc_type"] == "PYR":
        return li.get("payment_ref") or ("paid" if li["paid"] else "")
    if li["doc_type"] == "PR":
        refs = [r["payment_ref"] for r in li.get("vendor_rows", [])
                if r.get("paid") and r.get("payment_ref")]
        return ", ".join(refs)
    if li["doc_type"] == "MILESTONE":
        return li.get("payment_ref") or ("paid" if li["paid"] else "")
    return ""


_ONES = ("Zero One Two Three Four Five Six Seven Eight Nine Ten Eleven "
         "Twelve Thirteen Fourteen Fifteen Sixteen Seventeen Eighteen "
         "Nineteen").split()
_TENS = "_ _ Twenty Thirty Forty Fifty Sixty Seventy Eighty Ninety".split()
_WORD_CCY = {"MVR": ("Rufiyaa", "Laari"), "USD": ("US Dollars", "Cents"),
             "EUR": ("Euro", "Cents")}


def _words(n):
    n = int(n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("-" + _ONES[n % 10] if n % 10 else "")
    if n < 1000:
        return (_ONES[n // 100] + " Hundred"
                + (" " + _words(n % 100) if n % 100 else ""))
    for size, name in ((10 ** 9, "Billion"), (10 ** 6, "Million"),
                       (1000, "Thousand")):
        if n >= size:
            return (_words(n // size) + " " + name
                    + (" " + _words(n % size) if n % size else ""))
    return str(n)


def amount_in_words(amount, currency):
    """"Rufiyaa Twenty-Four Thousand Four Hundred Eight and Laari 38 only" —
    the sum in words, as a payment voucher carries it."""
    amount = Decimal(str(amount or 0)).quantize(Decimal("0.01"))
    whole, cents = divmod(int(amount * 100), 100)
    major, minor = _WORD_CCY.get(currency, (currency, "cents"))
    out = f"{major} {_words(whole)}"
    if cents:
        out += f" and {minor} {cents:02d}"
    return out + " only"


def _goods_summary(pr, vendor_line):
    """(quotation no., what was bought) for one supplier on a PR: the
    supplier's quotation reference and the items awarded to them on it."""
    from .models import DocumentLine, Quotation
    from .suppliers import norm
    ln = DocumentLine.objects.filter(pk=vendor_line).first()
    if ln is None:
        return "", ""
    qref = (ln.quotation_ref or "").strip()
    quotes = list(Quotation.objects.filter(document=pr)
                  .select_related("supplier").prefetch_related("lines"))
    want = norm(ln.vendor)
    quote = (next((q for q in quotes if qref and q.quote_ref.strip() == qref),
                  None)
             or next((q for q in quotes if norm(q.supplier.name) == want),
                     None))
    items = []
    if quote is not None:
        for q in quote.lines.all():
            if not q.awarded:
                continue
            qty = (f"{q.qty.normalize():f}" if q.qty is not None else "")
            items.append(f"{q.supplier_desc.strip()}"
                         + (f" × {qty} {q.unit}".rstrip() if qty else ""))
        qref = qref or quote.quote_ref.strip()
    if not items:
        items = [(ln.free_text_desc or "").strip()] if (
            ln.free_text_desc or "").strip() else []
    if len(items) > 4:
        items = items[:4] + [f"+{len(items) - 4} more"]
    return qref, " · ".join(items)


def _pv_pdf_context(pv):
    """The voucher as it prints (owner 2026-11-19): one payee per voucher, so
    the payee is in the header beside the number and the date, with the sum
    in figures and in words; each line says what is being paid for — the
    supplier's quotation and the goods awarded, the PI and milestone, the
    purpose of a request. Who prepared it is in the signature block, not
    the header."""
    from .pdf import _money, _stamp_for, company_info, logo_src

    approvals = list(pv.approvals.select_related("actor"))
    rows, total = [], Decimal("0")
    info = _voucher_info(pv)
    docs = {d.ref: d for d in Document.objects.filter(
        ref__in=[li["ref"] for li in info["lines"]])}
    for li in info["lines"]:
        queried = li["status"] == "QUERIED"
        if not queried:
            total += Decimal(str(li["amount"] or 0))
        base = {"ref": li["ref"], "site": li["site_code"],
                "cost_head": li.get("cost_head", ""), "queried": queried}
        vrows = li.get("vendor_rows") or []
        if li["doc_type"] == "PR" and vrows:
            split = abs(sum(Decimal(str(r["gross"] or 0)) for r in vrows)
                        - Decimal(str(li["amount"] or 0))) <= Decimal("0.01")
            for r in (vrows if split else vrows[:1]):
                qref, goods = _goods_summary(docs.get(li["ref"]), r["line_id"])
                gst = Decimal(str(r.get("gst_amount") or 0))
                notes = []
                if r["is_advance"]:
                    notes.append("advance")
                if gst:
                    notes.append(f"incl. GST {_money(gst)}")
                rows.append({**base, "payee": r["vendor"],
                             "reference": qref,
                             "ref_label": f"Quotation {qref}" if qref else "",
                             "description": goods or "Procurement",
                             "note": " · ".join(notes),
                             "amount": _money((r["gross"] if split
                                               else li["amount"]) or 0),
                             "payment": r.get("payment_ref") or ""})
            continue
        if li["doc_type"] == "MILESTONE":
            reference = li.get("pi_ref") or ""
            description = f"Overseas TT · {li.get('milestone_label') or ''}"
        elif li["doc_type"] == "PAYABLE":
            reference = ""
            description = li.get("purpose", "")
        else:
            reference = ""
            description = li.get("purpose", "")
        rows.append({**base, "payee": li.get("payee", ""),
                     "reference": reference, "description": description,
                     "ref_label": f"PI {reference}" if reference else "",
                     "note": "", "amount": _money(li["amount"] or 0),
                     "payment": _pay_str(li)})
    for i, r in enumerate(rows, 1):
        r["no"] = i
        # requisition, site and the supplier's own reference ride under the
        # description as one quiet line, leaving the width to what is paid
        # for (owner 2026-11-21)
        pay = r["payment"]
        r["source"] = " · ".join(x for x in (
            r["ref"], r["site"], r["ref_label"],
            ("Paid" if pay == "paid" else f"Paid — ref {pay}") if pay else "",
        ) if x)
    payees = []
    for r in rows:
        if r["payee"] and r["payee"] not in payees:
            payees.append(r["payee"])
    salaries = info.get("has_salaries")
    if salaries:
        payee = f"Salaries — {len(rows)} employee{'s' if len(rows) != 1 else ''}"
        for r in rows:
            r["description"] = f"{r['payee']} · {r['description']}"
    elif len(payees) == 1:
        payee = payees[0]
    else:
        # a voucher raised before one payee per voucher: say so, and name
        # the payee on each line
        payee = f"{len(payees)} payees — see each line"
        for r in rows:
            r["description"] = f"{r['payee']} — {r['description']}"
    return {
        "doc": pv, "logo_src": logo_src(), "co": company_info(),
        "lines": rows, "total": _money(total), "settled": info["settled"],
        "currency": info["currency"], "debit_account": pv.debit_account,
        "payee": payee,
        "total_words": amount_in_words(total, info["currency"]),
        "submit_stamp": _stamp_for(approvals, "SUBMIT"),
        "check_stamp": _stamp_for(approvals, "CHECK"),
        "approve_stamp": _stamp_for(approvals, "APPROVE"),
        "generated": date.today().strftime("%d.%m.%Y"),
    }


@api_view(["GET"])
def finance_dashboard(request):
    """Money in motion for Finance (M6f, operational): what needs a voucher,
    vouchers in flight, what is waiting to be paid, outstanding payables, and
    petty-cash floats below their replenishment trigger."""
    if request.user.role not in ("FINANCE", "ADMIN", "SIGNATORY"):
        return Response({"detail": "Finance only."}, status=403)
    from .models import Payable, PettyCashFloat
    from .petty_cash import cash_in_hand

    from . import fx
    from . import imports as ipr_svc
    rate = fx.usd_rate()

    def _mvr(amount, currency):
        amount = Decimal(str(amount or 0))
        return amount * rate if currency == "USD" else amount

    aw = vouchers.awaiting_voucher()
    aw_ms = list(vouchers.awaiting_milestones())
    aw_count = len(aw) + len(aw_ms)
    # A mixed-currency KPI: show the MVR-equivalent of everything awaiting a
    # voucher (USD converted at the company rate).
    aw_total = (
        sum((_mvr(vouchers._source_amount(d), vouchers.source_currency(d))
             for d in aw), Decimal("0"))
        + sum(((m.due_amount(ipr_svc.ipr_order_total(m.order))
                * m.order.exchange_rate) for m in aw_ms), Decimal("0")))
    pvs = Document.objects.filter(doc_type="PV")
    # Approved vouchers still carrying unpaid lines. Iterate with the lines (+ PR
    # cash rows) prefetched and a light settled check — then return only a small
    # preview + a count, not every voucher (the list grew heavy, owner 2026-08-08).
    approved_pvs = (pvs.filter(status="APPROVED").order_by("-id")
                    .prefetch_related(
                        "voucher_lines__source_document__current_revision__lines",
                        "voucher_lines__source_milestone",
                        "voucher_lines__source_payable"))
    to_pay = []
    to_pay_total = Decimal("0")
    for pv in approved_pvs:
        s = _pv_pay_summary(pv)
        if not s["settled"]:
            to_pay.append(s)
            to_pay_total += _mvr(s["total"], s["currency"])
    # In-flight vouchers (draft = still being built, submitted = with the
    # signatory). Any requisition sitting on one drops off "awaiting a voucher",
    # so surfacing these keeps a PR/PYR from silently disappearing into an
    # unfinished voucher (owner 2026-07-31).
    in_flight = []
    for pv in pvs.filter(status__in=vouchers.IN_FLIGHT).order_by(
            "doc_date", "ref"):
        plines = list(pv.voucher_lines.select_related(
            "source_document", "source_payable__document",
            "source_payable__rent_due__contract",
            "source_payable__bill_charge__account",
            "source_milestone__order__document").all())
        holds = []
        for ln in plines:
            if ln.source_document_id:
                holds.append(ln.source_document.ref)
            elif ln.source_payable_id:
                holds.append(ln.source_payable.ref_label)
            elif ln.source_milestone_id:
                holds.append(ln.source_milestone.order.document.ref)
        in_flight.append({
            "ref": pv.ref, "status": pv.status,
            "prepared_by": pv.created_by.full_name if pv.created_by_id else "",
            "doc_date": pv.doc_date,
            "total": sum((ln.amount for ln in plines), Decimal("0")),
            "currency": plines[0].currency if plines else "MVR",
            "holds": holds})
    pyr_pay = Document.objects.filter(doc_type="PYR", status="AUTHORISED")
    pyr_total = sum((_mvr(d.payment_request.amount_requested,
                          d.payment_request.currency) for d in pyr_pay
                     if hasattr(d, "payment_request")), Decimal("0"))
    payables = Payable.objects.filter(status="OUTSTANDING").select_related(
        "payroll_line__run", "rent_due", "bill_charge")
    # in rufiyaa: a USD payable at the company rate, as the PYRs above
    pay_total = sum((_mvr(p.amount, vouchers.payable_currency(p))
                     for p in payables), Decimal("0"))
    floats = []
    for fl in PettyCashFloat.objects.filter(
            is_active=True).select_related("site", "custodian"):
        cih = cash_in_hand(fl)
        trigger = fl.imprest_amount * fl.trigger_pct / 100
        floats.append({"site": fl.site.code, "cash_in_hand": cih,
                       "imprest": fl.imprest_amount,
                       "below_trigger": cih <= trigger,
                       "custodian": fl.custodian.full_name})
    return Response({
        "awaiting_voucher": {"count": aw_count, "total": aw_total},
        "vouchers": {"draft": pvs.filter(status="DRAFT").count(),
                     "submitted": pvs.filter(status="SUBMITTED").count(),
                     "checked": pvs.filter(status="CHECKED").count(),
                     "check_required": vouchers.check_required(),
                     "in_flight": in_flight,
                     "to_pay": to_pay[:10],          # preview only
                     "to_pay_count": len(to_pay),
                     "to_pay_total": to_pay_total},
        "pyr_to_pay": {"count": pyr_pay.count(), "total": pyr_total},
        "payables": {"count": payables.count(), "total": pay_total},
        "petty_cash": floats,
    })


@api_view(["GET"])
def payment_voucher_pdf(request, ref):
    """Letterhead PDF of the voucher for accounting filing (opens inline)."""
    try:
        pv = Document.objects.get(ref=ref, doc_type="PV")
    except Document.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)
    if request.user.role not in ("FINANCE", "SIGNATORY", "ADMIN"):
        return Response({"detail": "Finance / signatory only."}, status=403)
    from django.http import HttpResponse
    try:
        pdf_bytes = _pv_pdf_bytes(pv)
    except Exception:
        return Response({"detail": "PDF engine unavailable on this "
                                   "server."}, status=503)
    resp = HttpResponse(pdf_bytes, content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="{pv.ref}.pdf"'
    return resp


def _pv_pdf_bytes(pv):
    from django.conf import settings
    from django.template.loader import render_to_string
    from weasyprint import HTML

    html = render_to_string("pdf/payment_voucher.html", _pv_pdf_context(pv))
    return HTML(string=html, base_url=str(settings.MEDIA_ROOT)).write_pdf()


FOOTER_PT = 24 * 72 / 25.4   # the letterhead's bottom margin, where the footer sits


def _content_clip(page, fitz):
    """The part of the page worth a picture: full width, from the top down to
    the last line of content — the empty rest of the sheet and the page
    footer are left out (owner 2026-11-16: "just the relevant part")."""
    limit = page.rect.height - FOOTER_PT
    bottom = 0
    boxes = [fitz.Rect(b[:4]) for b in page.get_text("blocks")]
    boxes += [d["rect"] for d in page.get_drawings()]
    boxes += [fitz.Rect(i["bbox"]) for i in page.get_image_info()]
    for r in boxes:
        if r.y0 < limit:
            bottom = max(bottom, min(r.y1, limit))
    if bottom <= 0:
        bottom = limit
    return fitz.Rect(0, 0, page.rect.width, min(bottom + 10, limit))


def _pdf_to_png(pdf_bytes, zoom=2.0):
    """Rasterise a PDF into one PNG, cropped to its content: page one down
    to its last line, with any further pages stacked beneath it so a long
    voucher is still a single picture."""
    import io
    try:
        import pymupdf as fitz
    except ImportError:  # the older import name
        import fitz
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    pages = [page.get_pixmap(matrix=fitz.Matrix(zoom, zoom),
                             clip=_content_clip(page, fitz)) for page in doc]
    if len(pages) == 1:
        return pages[0].tobytes("png")
    from PIL import Image
    images = [Image.open(io.BytesIO(p.tobytes("png"))) for p in pages]
    width = max(i.width for i in images)
    sheet = Image.new("RGB", (width, sum(i.height for i in images)), "white")
    y = 0
    for im in images:
        sheet.paste(im, (0, y))
        y += im.height
    out = io.BytesIO()
    sheet.save(out, format="PNG")
    return out.getvalue()


@api_view(["GET"])
def payment_voucher_png(request, ref):
    """The voucher PDF as a picture. Finance shares a voucher in the payments
    group as a screenshot of the page header, which shows the IPR number and
    the amount and not who is being paid; this is the letterhead voucher
    itself, which the Copy button puts on the clipboard (owner 2026-11-16)."""
    try:
        pv = Document.objects.get(ref=ref, doc_type="PV")
    except Document.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)
    if request.user.role not in ("FINANCE", "SIGNATORY", "ADMIN"):
        return Response({"detail": "Finance / signatory only."}, status=403)
    from django.http import HttpResponse
    try:
        png = _pdf_to_png(_pv_pdf_bytes(pv))
    except Exception:
        return Response({"detail": "PDF engine unavailable on this "
                                   "server."}, status=503)
    resp = HttpResponse(png, content_type="image/png")
    resp["Content-Disposition"] = f'inline; filename="{pv.ref}.png"'
    resp["Cache-Control"] = "no-store"
    return resp


BATCH_APPROVE_MAX = 100


@api_view(["POST"])
def payment_vouchers_batch_approve(request):
    """The signatory approves several vouchers in one go (owner 2026-09-30:
    ninety-six were waiting, approved one modal at a time).

    A batch approves every line — a voucher with a line to query is opened
    and decided on its own, as before. Each voucher is approved in its own
    transaction, so one that cannot go through does not hold the rest back,
    and each is checked against the total the signatory was looking at: a
    voucher that changed since their screen loaded is refused, not approved
    blind."""
    user = request.user
    if user.role not in ("SIGNATORY", "ADMIN"):
        return Response({"detail": "Only a signatory approves a voucher — "
                                   "Finance prepares it."}, status=403)
    items = request.data.get("items") or []
    if not isinstance(items, list) or not items:
        return Response({"detail": "Tick at least one voucher."}, status=400)
    if len(items) > BATCH_APPROVE_MAX:
        return Response({"detail": f"Approve at most {BATCH_APPROVE_MAX} "
                                   "vouchers at a time."}, status=400)
    refs = [str(i.get("ref") or "") for i in items if isinstance(i, dict)]
    if len(refs) != len(items) or len(set(refs)) != len(refs):
        return Response({"detail": "The list of vouchers is not valid."},
                        status=400)
    found = {d.ref: d for d in Document.objects.filter(doc_type="PV",
                                                       ref__in=refs)}
    approved, failed = [], []
    for it in items:
        ref = str(it["ref"])
        pv = found.get(ref)
        if pv is None:
            failed.append({"ref": ref, "detail": "Not found."})
            continue
        info = _voucher_info(pv)
        try:
            seen = Decimal(str(it.get("total")))
        except (InvalidOperation, TypeError, ValueError):
            seen = None
        if (seen is None or seen != Decimal(str(info["total"]))
                or it.get("lines") != len(info["lines"])):
            failed.append({"ref": ref, "detail": "Changed since you loaded "
                           "the list — open it and check."})
            continue
        err = vouchers.approve_voucher(pv, user, queried_ids=[],
                                       note="")
        if err:
            failed.append({"ref": ref, "detail": err})
        else:
            approved.append(ref)
    if approved:
        audit("document", found[approved[0]].id, "PV_BATCH_APPROVED",
              actor=user, detail={"count": len(approved),
                                  "refs": approved[:BATCH_APPROVE_MAX],
                                  "refused": len(failed)})
    return Response({"approved": approved, "failed": failed})


def _slip_caption(line):
    return f"Payable {line.source_payable_id} · line {line.id}"


def _payable_slip_url(line):
    """The slip filed for a payable line of this voucher, if any."""
    from .models import Attachment
    a = (Attachment.objects.filter(document_id=line.voucher_id,
                                   kind="PAYMENT_SLIP",
                                   caption__startswith=_slip_caption(line))
         .order_by("-id").first())
    return a.file.url if a and a.file else None


def _file_payable_slip(pv, line, upload, user):
    """Keep the transfer slip for a payable line, on the voucher. The form
    offered a slip for a payable and the page never sent it — the slips for
    PV-1315's twenty supplier payments were lost (owner 2026-11-01)."""
    from .models import Attachment
    p = line.source_payable
    Attachment.objects.create(
        document=pv, revision=pv.current_revision, kind="PAYMENT_SLIP",
        file=upload, file_name=upload.name[:200],
        content_type=upload.content_type or "", size_bytes=upload.size,
        caption=f"{_slip_caption(line)} · {p.vendor}"[:200],
        uploaded_by=user)
    audit("document", pv.id, "PV_SLIP_FILED", actor=user,
          detail={"ref": pv.ref, "payable": p.id, "vendor": p.vendor})


@api_view(["POST"])
def payment_voucher_action(request, ref, action):
    try:
        pv = Document.objects.get(ref=ref, doc_type="PV")
    except Document.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)
    user = request.user
    if action == "submit":
        if user.role not in ("FINANCE", "ADMIN"):
            return Response({"detail": "Finance submits vouchers."},
                            status=403)
        err = vouchers.submit_voucher(pv, user)
    elif action == "check":
        # the accountant's step (owner 2026-11-16); the service holds the
        # four-eyes rule and the access check
        err = vouchers.check_voucher(pv, user,
                                     note=request.data.get("note", ""))
    elif action == "return":
        err = vouchers.return_voucher(pv, user,
                                      note=request.data.get("note", ""))
    elif action == "approve":
        if user.role not in ("SIGNATORY", "ADMIN"):
            return Response({"detail": "Only a signatory approves a "
                                       "voucher — Finance prepares it."},
                            status=403)
        err = vouchers.approve_voucher(
            pv, user, queried_ids=request.data.get("queried_ids") or [],
            note=request.data.get("note", ""))
    elif action == "cancel":
        if user.role not in ("FINANCE", "ADMIN") or pv.status != "DRAFT":
            return Response({"detail": "Only Finance can cancel a draft "
                                       "voucher."}, status=400)
        pv.status = "CANCELLED"
        pv.save(update_fields=["status", "updated_at"])
        err = None
    elif action == "settle-payable":
        if user.role not in ("FINANCE", "ADMIN"):
            return Response({"detail": "Finance settles payments."},
                            status=403)
        if pv.status != "APPROVED":
            return Response({"detail": "The voucher must be signatory-approved "
                             "before payables are paid."}, status=400)
        line = pv.voucher_lines.filter(
            source_payable_id=request.data.get("payable_id"),
            status="APPROVED").select_related("source_payable").first()
        if not line:
            return Response({"detail": "That payable is not an approved line "
                             "on this voucher."}, status=400)
        if line.paid_amount is not None:
            return Response({"detail": "This part is already paid."},
                            status=400)
        paid_on, err = vouchers.payment_date(request.data.get("paid_date"),
                                             pv, or_today=False)
        if not err:
            err = vouchers.settle_payable(
                line.source_payable, user,
                request.data.get("payment_ref") or "", voucher=pv,
                on=paid_on)
        if not err and request.FILES.get("file"):
            _file_payable_slip(pv, line, request.FILES["file"], user)
    elif action == "payable-slip":
        # a slip for a payable already paid — filed late, or lost before
        if user.role not in ("FINANCE", "ADMIN"):
            return Response({"detail": "Finance files payment slips."},
                            status=403)
        line = pv.voucher_lines.filter(
            source_payable_id=request.data.get("payable_id"),
            status="APPROVED").select_related("source_payable").first()
        if not line:
            return Response({"detail": "That payable is not an approved line "
                             "on this voucher."}, status=400)
        if not request.FILES.get("file"):
            return Response({"detail": "Attach the slip."}, status=400)
        _file_payable_slip(pv, line, request.FILES["file"], user)
        err = None
    elif action == "request-void":
        # Reversing an AUTHORISED voucher is a two-handed move: Finance raises
        # the request (with a reason), a signatory then authorises it
        # (owner 2026-07-16). A draft/submitted voucher is voided directly.
        if user.role not in ("FINANCE", "ADMIN"):
            return Response({"detail": "Finance requests a void."}, status=403)
        if pv.status != "APPROVED":
            return Response({"detail": "Only an authorised voucher needs a void "
                             "request — a draft/submitted one is voided "
                             "directly."}, status=400)
        reason = (request.data.get("reason") or "").strip()
        if not reason:
            return Response({"detail": "A reason for the void is required."},
                            status=400)
        pv.void_requested_by = user
        pv.void_reason = reason
        pv.save(update_fields=["void_requested_by", "void_reason",
                               "updated_at"])
        from . import notify
        notify.notify_void_request(pv, user)
        err = None
    elif action == "decline-void":
        if user.role not in ("SIGNATORY", "ADMIN"):
            return Response({"detail": "Only a signatory can decline a void "
                             "request."}, status=403)
        if not pv.void_requested_by_id:
            return Response({"detail": "There is no void request to decline."},
                            status=400)
        pv.void_requested_by = None
        pv.void_reason = ""
        pv.save(update_fields=["void_requested_by", "void_reason",
                               "updated_at"])
        err = None
    elif action == "void":
        # An AUTHORISED (approved) voucher can only be reversed by a signatory,
        # and only once Finance has requested it. A not-yet-authorised one
        # (draft/submitted) is voided by Finance directly with an explanation.
        if pv.status == "APPROVED":
            if user.role not in ("SIGNATORY", "ADMIN"):
                return Response({"detail": "An authorised voucher can only be "
                                 "voided by a signatory."}, status=403)
            if not pv.void_requested_by_id and user.role != "ADMIN":
                return Response({"detail": "Finance must request the void "
                                 "before it can be authorised."}, status=400)
            reason = pv.void_reason or request.data.get("reason") or ""
        else:
            if user.role not in ("FINANCE", "SIGNATORY", "ADMIN"):
                return Response({"detail": "Only Finance or a signatory can "
                                 "void a voucher."}, status=403)
            reason = request.data.get("reason") or ""
        err = vouchers.void_voucher(pv, user, reason)
    elif action == "payment-date":
        # A payment recorded on the wrong day — the slip filed days after
        # the transfer — put on the day the money left (accounts 2026-12-02)
        if user.role not in ("FINANCE", "ADMIN"):
            return Response({"detail": "Finance corrects a payment's date."},
                            status=403)
        line = pv.voucher_lines.filter(
            pk=request.data.get("line_id") or 0).first()
        if line is None:
            return Response({"detail": "That is not a line on this "
                             "voucher."}, status=400)
        raw = request.data.get("paid_date")
        if not raw:
            return Response({"detail": "Give the date it was paid."},
                            status=400)
        # one supplier of a purchase request paid on this line, or — none
        # named — every payment on it
        row = request.data.get("row_id")
        if row not in (None, ""):
            try:
                row = int(row)
            except (TypeError, ValueError):
                row = 0
            src = line.source_document
            if (src is None or src.doc_type != "PR"
                    or row not in vouchers.line_pr_rows(line)):
                return Response({"detail": "That supplier is not paid on "
                                 "this line."}, status=400)
        else:
            row = None
        paid_on, err = vouchers.payment_date(raw)
        if not err:
            err = vouchers.redate_payment(line, paid_on, user, row=row)
    elif action == "set-debit-account":
        # Record (or back-fill) the account a voucher is paid from — a bank
        # account, or cash in hand — allowed at any status; it doesn't move
        # money (owner 2026-07-24).
        if user.role not in ("FINANCE", "ADMIN"):
            return Response({"detail": "Finance sets the debit account."},
                            status=403)
        _, err = vouchers.set_voucher_debit_account(
            pv, request.data.get("bank_account_id"), user)
    else:
        return Response({"detail": f"Unknown action '{action}'."}, status=400)
    if err:
        return Response({"detail": err}, status=400)
    pv.refresh_from_db()
    return Response(_voucher_info(pv))


# ---- putting a head-office payment where it belongs (owner 2026-11-10) ----

def _finance(request):
    if request.user.role not in ("FINANCE", "ADMIN"):
        return Response({"detail": "Finance reclassifies payments."},
                        status=403)
    return None


def _pyr(ref):
    return Document.objects.filter(ref=ref, doc_type="PYR").select_related(
        "payment_request__cost_head", "site", "project").first()


@api_view(["GET", "POST"])
def pyr_reclassify(request, ref):
    """GET: what the request is now and the choices. POST: change it."""
    from . import reclassify
    from .models import CostHead, Project, Site
    denied = _finance(request)
    if denied:
        return denied
    doc = _pyr(ref)
    if doc is None:
        return Response({"detail": "Not found."}, status=404)
    if request.method == "GET":
        pr = doc.payment_request
        return Response({
            "ref": doc.ref, "booking": pr.booking,
            "cost_head_id": pr.cost_head_id, "site_id": doc.site_id,
            "project_id": doc.project_id, "shared_cost": doc.shared_cost,
            "fixed": reclassify._why_fixed(doc),
            "bookings": [{"key": k, "label": lbl} for k, lbl in
                         (("COST", "A cost"),
                          ("CURRENCY_EXCHANGE", "Currency exchange"),
                          ("GST_SETTLEMENT", "GST / tax payment"),
                          ("PRIOR_PERIOD", "Prior-period creditor"))],
            "heads": reclassify.heads_for_picker(),
            "sites": reclassify.sites_for_picker(),
            "projects": reclassify.projects_for(
                Site.objects.filter(pk=request.GET.get("site")).first()
                or doc.site),
        })
    d = request.data
    head = site = project = None
    if d.get("cost_head_id"):
        head = CostHead.objects.filter(pk=d["cost_head_id"],
                                       is_active=True).first()
        if head is None:
            return Response({"detail": "Pick a cost head."}, status=400)
    if d.get("site_id"):
        site = Site.objects.filter(pk=d["site_id"]).first()
        if site is None:
            return Response({"detail": "Pick a site."}, status=400)
    if d.get("project_id"):
        project = Project.objects.filter(pk=d["project_id"]).first()
        if project is None:
            return Response({"detail": "Pick a project."}, status=400)
    err = reclassify.reclassify(
        doc, request.user, booking=d.get("booking"), cost_head=head,
        site=site, project=project, shared_cost=d.get("shared_cost"),
        reason=d.get("reason") or "")
    if err:
        return Response({"detail": err}, status=400)
    return Response({"ok": True, "ref": doc.ref})


@api_view(["GET", "POST"])
def pyr_apply_to_payables(request, ref):
    """GET: the open payables this request could have paid. POST: it did."""
    from . import reclassify
    denied = _finance(request)
    if denied:
        return denied
    doc = _pyr(ref)
    if doc is None:
        return Response({"detail": "Not found."}, status=404)
    if request.method == "GET":
        pr = doc.payment_request
        return Response({
            "ref": doc.ref, "payee": pr.payee, "currency": pr.currency,
            "paid": pr.amount_paid if pr.amount_paid is not None
            else pr.amount_requested,
            "fixed": reclassify._why_fixed(doc),
            "payables": reclassify.payable_candidates(doc)})
    summary, err = reclassify.apply_to_payables(
        doc, request.data.get("payable_ids") or [], request.user,
        request.data.get("reason") or "")
    if err:
        return Response({"detail": err}, status=400)
    return Response(summary)


@api_view(["GET", "POST"])
def pyr_backlog(request):
    """GET: every head-office request still booked as cost, with what it
    most likely is. POST: reclassify a batch of them as one kind."""
    from . import reclassify
    denied = _finance(request)
    if denied:
        return denied
    if request.method == "GET":
        return Response({"rows": reclassify.backlog()})
    booking = (request.data.get("booking") or "").upper()
    if booking not in reclassify.NON_COST:
        return Response({"detail": "A batch becomes a currency exchange, a "
                                   "tax payment or a prior-period creditor; "
                                   "the rest are done one by one."},
                        status=400)
    reason = request.data.get("reason") or ""
    results = []
    for ref in request.data.get("refs") or []:
        doc = _pyr(ref)
        if doc is None:
            results.append({"ref": ref, "error": "Not found."})
            continue
        err = reclassify.reclassify(doc, request.user, booking=booking,
                                    reason=reason)
        results.append({"ref": ref, "error": err})
    return Response({"results": results,
                     "done": sum(1 for r in results if not r["error"])})
