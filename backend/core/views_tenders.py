"""The tenders & offers register — its screens.

Read is wider than write: QS, the Director and Admin run it, a signatory reads
it as they read everything, and a site PM sees the enquiries for their own
site (owner 2026-09-08).
"""
from datetime import date
from urllib.parse import urlparse

from rest_framework.decorators import (api_view, parser_classes,
                                       permission_classes)
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from django.utils import timezone
from rest_framework.response import Response

from . import tender_award, tender_split, tender_transfer
from . import tenders as svc
from .audit import audit


def _kept(r):
    """The copy kept of an issued revision, if there is one."""
    ti = getattr(r, "tender_issue", None)        # none kept for it
    if ti is None:
        return None
    return {"at_issue": ti.at_issue, "frozen_at": ti.frozen_at,
            "has_pdf": bool(ti.pdf), "has_xlsx": bool(ti.xlsx),
            "line_count": sum(1 for x in ti.lines
                              if not x.get("is_heading"))}


def _rev(r):
    return {"id": r.id, "rev_label": r.rev_label,
            "issued_at": r.issued_at, "created_at": r.created_at,
            "created_by": r.created_by.full_name if r.created_by_id else None,
            "note": (r.payload or {}).get("note", ""),
            "value": (r.payload or {}).get("value"),
            # The distinction the register exists for.
            "issued": r.issued_at is not None,
            # a revision that crossed from the sister company: issued by it,
            # kept here as a record (core/tender_transfer.py)
            "from_company": ((r.payload or {}).get("transferred_from")
                             or {}).get("company"),
            # what it said when it went: the bill, the terms and the pack
            "kept": _kept(r) if r.issued_at is not None else None}


def _ageing(t, today=None):
    """When the tender was opened and how it stands against its dates
    (owner 2026-10-18: "cant figure out when it was created, what the
    deadline is and days since created")."""
    today = today or timezone.localdate()

    def as_date(v):
        # a tender just saved still holds the dates as the text sent in
        if isinstance(v, str):
            try:
                return date.fromisoformat(v[:10])
            except ValueError:
                return None
        return v

    due, outcome = as_date(t.due_date), as_date(t.outcome_date)
    status = t.document.status
    opened = timezone.localdate(t.document.created_at)
    submitted = (timezone.localdate(t.submitted_at) if t.submitted_at
                 else None)
    still_open = status in svc.OPEN_STATUSES
    # an open tender ages to today; a decided one stops at its outcome
    end = today if still_open else (outcome or submitted or today)
    return {
        "opened_on": opened,
        "age_days": max((end - opened).days, 0),
        # the deadline only matters while it is still being priced
        "due_in_days": ((due - today).days
                        if due and status in svc.WORKING_STATUSES
                        else None),
        "submitted_on": submitted,
        # positive = sent after the due date
        "submitted_late_days": ((submitted - due).days
                                if submitted and due else None),
        # with the client, waiting for their decision
        "waiting_days": ((today - submitted).days
                         if submitted and status == "ISSUED" else None),
    }


def _row(t, full=False):
    doc = t.document
    out = {
        "id": t.id, "ref": doc.ref, "status": doc.status,
        "site_id": doc.site_id, "site_code": doc.site.code,
        "client_name": t.client_name, "title": t.title,
        "enquiry_date": t.enquiry_date, "due_date": t.due_date,
        "submit_our_format": t.submit_our_format, "currency": t.currency,
        # offered in MVR, priced in USD, both shown — and at what rate
        "usd_shown": t.usd_shown, "offer_rate": t.offer_rate,
        "value_submitted": t.value_submitted,
        "value_awarded": t.value_awarded,
        "submitted_at": t.submitted_at,
        "outcome_date": t.outcome_date, "outcome_ref": t.outcome_ref,
        "lost_reason": t.lost_reason, "lost_to": t.lost_to,
        "rev_label": doc.current_revision.rev_label
        if doc.current_revision_id else None,
        "awarded_project": (t.awarded_project.code
                            if t.awarded_project_id else None),
        # an offer of several BOQs can be behind several projects, and can
        # be awarded in part while the rest is still with the client
        "awarded_projects": [a.project.code for a in t.awards.all()],
        "part_awarded": (doc.status in svc.OPEN_STATUSES
                         and bool(t.awards.all())),
        "assigned_to": (t.assigned_to.full_name if t.assigned_to_id
                        else None),
        "assigned_to_id": t.assigned_to_id,
        **_ageing(t),
    }
    if full:
        out.update({
            "client_contact": t.client_contact, "scope": t.scope,
            # What the cover and summary print.
            "doc_ref": t.doc_ref, "validity_days": t.validity_days,
            "duration_days": t.duration_days,
            "payment_terms": t.payment_terms,
            "client_provides": t.client_provides,
            "exclusions": t.exclusions, "variations": t.variations,
            "warranty_terms": t.warranty_terms,
            "extra_terms": t.extra_terms or [],
            # the bill lines answered "By client" — they print with the
            # By-client list on the offer
            "by_client_bill": svc.by_client_bill_items(svc.boq_for(t)),
            "discount_amount": t.discount_amount,
            "discount_label": t.discount_label,
            "provisional_items": [
                {"label": i.label, "amount": i.amount}
                for i in t.provisional_items.all()],
            "gst_percent": t.gst_percent,
            "prepared_by": t.prepared_by,
            # from the approvals on record, not typed
            "signoff": svc.signoff(t),
            # the pack is a marked draft until a signatory clears it
            "pack_cleared": svc.cleared_for_issue(t),
            "cost_note": t.cost_note,
            # split out of another offer, or split into others
            **tender_split.links(t),
            # moved from or to the sister company, or waiting on a signatory
            **tender_transfer.payload(t),
            # the awards made out of it, and the BOQs still to be awarded
            **tender_award.payload(t),
            "snapshot": svc.snapshot(t),
            "revisions": [_rev(r) for r in
                          doc.revisions.select_related("created_by",
                                                       "tender_issue")
                          .order_by("id")],
            "events": [{"id": e.id, "kind": e.kind,
                        "kind_label": e.get_kind_display(),
                        "scheduled_on": e.scheduled_on,
                        "held_on": e.held_on, "held": e.is_held,
                        "attendees": e.attendees,
                        "client_attendees": e.client_attendees,
                        "location": e.location, "notes": e.notes,
                        "photos": [{"id": a.id, "url": a.file.url
                                    if a.file else None,
                                    "caption": a.caption,
                                    "file_name": a.file_name}
                                   for a in e.photos.all()]}
                       for e in t.events.all()],
            "queries": [{"id": q.id, "number": q.number, "ref": q.ref,
                         # with its revision, once it has been sent twice
                         "cited_ref": q.cited_ref, "revision": q.revision,
                         # never sent: the whole sheet can still be deleted
                         "sent_before": q.issue_count > 0,
                         "subject": q.subject, "raised_on": q.raised_on,
                         "issued_at": q.issued_at, "issued": q.is_issued,
                         "client_ref": q.client_ref,
                         "responded_on": q.responded_on,
                         "answered": q.answered_count,
                         "items": [{"id": i.id, "number": i.number,
                                    "question": i.question,
                                    "reference": i.reference,
                                    "answer": i.answer,
                                    "answered_on": i.answered_on,
                                    "is_answered": i.is_answered}
                                   for i in q.items.all()]}
                        for q in t.queries.prefetch_related("items")],
            "attachments": [{"id": a.id, "kind": a.kind,
                             "kind_label": a.get_kind_display(),
                             "caption": a.caption,
                             "file_name": a.file_name,
                             "uploaded_at": a.created_at,
                             # Part of a submission, so not removable.
                             "issued": bool(a.revision_id
                                            and a.revision.issued_at),
                             "is_link": bool(a.external_url),
                             "url": a.href}
                            for a in doc.attachments.select_related("revision")
                            .exclude(kind__in=("GENERATED_PDF", "TENDER_QUOTE"))
                            .order_by("id")],
            "quotes": [svc.quote_payload(q) for q in
                       t.quotes.select_related("attachment", "created_by")],
        })
    return out


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def tender_assignees(request):
    """Who a tender can be carried by.

    Its own endpoint because the user list is admin-only, and a QS assigning
    a tender has no business reading the whole staff register (owner
    2026-09-09).
    """
    from .models import User
    if not svc.can_manage(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    people = User.objects.filter(is_active=True,
                                 role__in=svc.MANAGE_ROLES).order_by(
        "full_name")
    return Response([{"id": u.id, "full_name": u.full_name, "role": u.role}
                     for u in people])


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def price_help(request):
    """What the company has paid for a thing: vendors, dates and prices from
    local purchases and import orders, for the QS pricing a bill."""
    from . import price_help as ph
    if not ph.can_use(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    try:
        offset = int(request.GET.get("offset") or 0)
    except ValueError:
        offset = 0
    return Response(ph.search(request.GET.get("q"),
                              source=request.GET.get("source") or "",
                              offset=offset))


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def tender_list(request):
    if request.method == "POST":
        if not svc.can_manage(request.user):
            return Response({"detail": "QS, the Director or Admin open a "
                                       "tender."}, status=403)
        t, err = svc.create_tender(request.data, request.user)
        if err:
            return Response({"detail": err}, status=400)
        return Response(_row(t, full=True), status=201)

    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    qs = svc.visible_to(request.user)
    if request.GET.get("site"):
        qs = qs.filter(document__site_id=request.GET["site"])
    if request.GET.get("open") == "1":
        qs = qs.filter(document__status__in=svc.OPEN_STATUSES)
    return Response([_row(t) for t in qs])


def _get(request, pk):
    t = svc.visible_to(request.user).filter(pk=pk).first()
    if t is None:
        return None, Response({"detail": "Tender not found."}, status=404)
    return t, None


@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
def tender_detail(request, pk):
    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    t, err = _get(request, pk)
    if err:
        return err
    if request.method == "PATCH":
        if not svc.can_manage(request.user):
            return Response({"detail": "QS, the Director or Admin edit a "
                                       "tender."}, status=403)
        msg = svc.edit_tender(t, request.data, request.user)
        if msg:
            return Response({"detail": msg}, status=400)
        t.refresh_from_db()
    return Response(_row(t, full=True))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def tender_action(request, pk, action):
    # Approving and returning belong to the Director and the signatory, who
    # do not otherwise run a tender — the service checks which of them each
    # step is for (owner 2026-09-09).
    gated = action in ("approve", "return")
    if not (svc.can_manage(request.user)
            or (gated and request.user.role == "SIGNATORY")):
        return Response({"detail": "QS, the Director or Admin run a tender."},
                        status=403)
    t, err = _get(request, pk)
    if err:
        return err
    if action == "revision":
        _rv, msg = svc.add_revision(t, request.data, request.user)
    elif action == "issue":
        msg = svc.issue_revision(t, request.data, request.user)
    elif action == "event":
        _e, msg = svc.schedule_event(t, request.data, request.user)
    elif action == "event-record":
        _e, msg = svc.record_event(t, request.data.get("event_id"),
                                   request.data, request.user)
    elif action == "event-cancel":
        msg = svc.cancel_event(t, request.data.get("event_id"), request.user)
    elif action == "send-for-approval":
        msg = svc.send_for_approval(t, request.data, request.user)
    elif action == "back-cost":
        msg = svc.back_cost(t, request.data, request.user)
    elif action == "approve":
        msg = svc.approve(t, request.user)
    elif action == "return":
        msg = svc.return_for_rework(t, request.data, request.user)
    elif action == "query":
        _q, msg = svc.open_query(t, request.data, request.user)
    elif action == "query-question":
        _i, msg = svc.add_question(t, request.data.get("query_id"),
                                   request.data, request.user)
    elif action == "query-question-remove":
        msg = svc.remove_question(t, request.data.get("query_id"),
                                  request.data.get("item_id"), request.user)
    elif action == "query-question-edit":
        _i, msg = svc.edit_question(t, request.data.get("query_id"),
                                    request.data.get("item_id"),
                                    request.data, request.user)
    elif action == "query-edit":
        _q, msg = svc.edit_query(t, request.data.get("query_id"),
                                 request.data, request.user)
    elif action == "query-take-back":
        _q, msg = svc.reopen_query(t, request.data.get("query_id"),
                                   request.user)
    elif action == "query-remove":
        msg = svc.remove_query(t, request.data.get("query_id"), request.user)
    elif action == "query-issue":
        _q, msg = svc.issue_query(t, request.data.get("query_id"),
                                  request.user)
    elif action == "query-answer":
        _i, msg = svc.answer_question(t, request.data.get("query_id"),
                                      request.data.get("item_id"),
                                      request.data, request.user)
    elif action == "assign":
        msg = svc.assign(t, request.data.get("user_id"), request.user)
    elif action == "move":
        msg = svc.move_site(t, request.data, request.user)
    elif action == "reopen":
        msg = svc.reopen(t, request.data, request.user)
    elif action in ("awarded", "lost", "withdrawn"):
        msg = svc.record_outcome(t, action.upper(), request.data,
                                 request.user)
    else:
        return Response({"detail": f"Unknown action '{action}'."}, status=400)
    if msg:
        return Response({"detail": msg}, status=400)
    t.refresh_from_db()
    return Response(_row(t, full=True))


# ---- the offer's priced bill ------------------------------------------
#
# The same BOQ the project will have. A tender's bill is captured in full
# whichever format is submitted — that is what lets the register compare what
# we offered with what was awarded — and on an award it is handed to the new
# project rather than copied (owner 2026-09-08).

def _boq_target(request, pk, writing):
    # Reading needs the right to see tenders at all. visible_to() only
    # narrows a PM to their sites, so without this any signed-in role could
    # search tender workings (found 2026-09-30).
    if not svc.can_view(request.user):
        return None, Response({"detail": "Not permitted."}, status=403)
    t = svc.visible_to(request.user).filter(pk=pk).first()
    if t is None:
        return None, Response({"detail": "Tender not found."}, status=404)
    if writing:
        if not svc.can_manage(request.user):
            return None, Response(
                {"detail": "QS, the Director or Admin price a tender."},
                status=403)
        if t.document.status not in svc.OPEN_STATUSES:
            return None, Response(
                {"detail": "This tender is closed — its bill cannot be "
                           "changed."}, status=400)
    return t, None


def _package(request, t, needed=False):
    """(package, error): the BOQ a request names, on a bill divided into
    several (FOH, BOH, MEP). None where it names none. `needed` — the
    request writes lines, so on a divided bill it must say where they go."""
    from . import boq_packages
    boq = svc.boq_for(t)
    raw = request.GET.get("package") or request.data.get("package")
    if raw:
        pkg = boq_packages.find(boq, raw)
        if pkg is None:
            return None, Response(
                {"detail": "That BOQ is not on this tender's bill."},
                status=404)
        return pkg, None
    if needed and boq is not None and boq.packages.exists():
        return None, Response(
            {"detail": "This bill is divided into separate BOQs — open the "
                       "one these lines belong to first."}, status=400)
    return None, None


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def tender_boq(request, pk):
    from .views_commercial import _boq_payload
    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    t, err = _boq_target(request, pk, writing=False)
    if err:
        return err
    pkg, err = _package(request, t)
    if err:
        return err
    return Response(_boq_payload(t, pkg))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def tender_boq_packages(request, pk):
    """Add a BOQ to the tender's bill (the first takes the lines already
    there), or put the BOQs in a new order."""
    from . import boq_packages
    from .views_commercial import _boq_payload
    t, err = _boq_target(request, pk, writing=True)
    if err:
        return err
    if "order" in request.data:
        boq = svc.boq_for(t)
        if boq is None:
            return Response({"detail": "This tender has no bill yet."},
                            status=400)
        msg = boq_packages.reorder(boq, request.data.get("order"),
                                   request.user)
        if msg:
            return Response({"detail": msg}, status=400)
        pkg, _e = _package(request, t)
        return Response(_boq_payload(t, pkg))
    pkg, msg = boq_packages.add(t, request.data, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    t.refresh_from_db()
    return Response(_boq_payload(t, pkg), status=201)


@api_view(["PUT", "POST"])
@permission_classes([IsAuthenticated])
def tender_boq_package(request, pk, package_id):
    """PUT renames a BOQ, says who prices it or marks it priced. POST takes
    it off the bill, with what becomes of its lines — or, with `move_bill`,
    moves one of its bills into another BOQ."""
    from . import boq_packages
    from .views_commercial import _boq_payload
    t, err = _boq_target(request, pk, writing=True)
    if err:
        return err
    pkg = boq_packages.find(svc.boq_for(t), package_id)
    if pkg is None:
        return Response({"detail": "That BOQ is not on this tender's bill."},
                        status=404)
    if request.method == "PUT":
        msg = boq_packages.edit(pkg, request.data, request.user)
        if msg:
            return Response({"detail": msg}, status=400)
        return Response(_boq_payload(t, pkg))
    if "move_bill" in request.data:
        # one bill of this BOQ into another, for a bill loaded in the wrong
        # place — the BOQ itself stays
        msg = boq_packages.move_bill(
            pkg, {"bill": request.data.get("move_bill"),
                  "into": request.data.get("into")}, request.user)
        if msg:
            return Response({"detail": msg}, status=400)
        return Response(_boq_payload(t, pkg))
    msg = boq_packages.remove(pkg, request.data, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    t.refresh_from_db()
    into = boq_packages.find(svc.boq_for(t), request.data.get("into"))
    return Response(_boq_payload(t, into))


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
@permission_classes([IsAuthenticated])
def tender_boq_workbooks(request, pk):
    """The client's own Excel files, priced in Excel, read as they stand: a
    BOQ for each workbook, a bill for each of its sections. Without
    `commit` nothing is written — the answer is what the files hold, how
    that compares with their own totals, and what loading them would change.
    """
    import json

    from . import boq_workbook
    from .views_commercial import _boq_payload
    t, err = _boq_target(request, pk, writing=True)
    if err:
        return err
    uploads = request.FILES.getlist("files")
    try:
        choices = json.loads(request.data.get("choices") or "{}")
    except (TypeError, ValueError):
        choices = {}
    if not isinstance(choices, dict):
        choices = {}
    if str(request.data.get("commit") or "") not in ("1", "true"):
        out, msg = boq_workbook.plan(t, uploads, choices)
        if msg:
            return Response({"detail": msg}, status=400)
        return Response(out)
    out, msg = boq_workbook.load(t, uploads, choices, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    t.refresh_from_db()
    return Response({**out, "boq": _boq_payload(t, None),
                     "tender": _row(t, full=True)})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def tender_boq_save(request, pk):
    from . import commercial
    from .views_commercial import _boq_payload
    t, err = _boq_target(request, pk, writing=True)
    if err:
        return err
    pkg, err = _package(request, t, needed=True)
    if err:
        return err
    _boq, msg = commercial.set_boq_items(t, request.data.get("rows") or [],
                                         request.user, pkg)
    if msg:
        return Response({"detail": msg}, status=400)
    t.refresh_from_db()
    return Response(_boq_payload(t, pkg))


@api_view(["GET", "POST"])
@parser_classes([MultiPartParser, FormParser])
@permission_classes([IsAuthenticated])
def tender_quotes(request, pk):
    """Supplier quotations on the tender. GET lists them; POST files one,
    as an upload or a link."""
    t, err = _boq_target(request, pk, writing=False)
    if err:
        return err
    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    if request.method == "GET":
        return Response({"quotes": [svc.quote_payload(q) for q in
                                    t.quotes.select_related("attachment",
                                                            "created_by")]})
    if not svc.can_manage(request.user):
        return Response({"detail": "QS, the Director or Admin file quotes."},
                        status=403)
    q, msg = svc.add_quote(t, request.data, request.FILES.get("file"),
                           request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response({"quote": svc.quote_payload(q),
                     "tender": _row(t, full=True)}, status=201)


@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
def tender_quote_delete(request, pk, quote_id):
    t, err = _boq_target(request, pk, writing=False)
    if err:
        return err
    if not svc.can_manage(request.user):
        return Response({"detail": "QS, the Director or Admin file quotes."},
                        status=403)
    msg = svc.remove_quote(t, quote_id, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(_row(t, full=True))


@api_view(["GET", "PUT"])
@permission_classes([IsAuthenticated])
def tender_boq_item_workings(request, pk, item_id):
    """The build-up behind one line. GET reads it; PUT replaces it and
    writes the costs, markups and rates it produces onto the line."""
    from . import commercial
    from .models import BoqItem
    from .views_commercial import _boq_payload
    t, err = _boq_target(request, pk, writing=request.method == "PUT")
    if err:
        return err
    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    item = BoqItem.objects.filter(pk=item_id, boq__tender=t).first()
    if item is None:
        return Response({"detail": "That line is not on this bill."},
                        status=404)
    if request.method == "GET":
        return Response(commercial.workings_payload(item))
    _rows, msg = commercial.set_workings(
        item, request.data.get("rows") or [],
        request.data.get("material_markup"),
        request.data.get("labour_markup"), request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    item.refresh_from_db()
    return Response({"working": commercial.workings_payload(item),
                     "boq": _boq_payload(t, item.package)})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def tender_workings_search(request, pk):
    """Lines with a working, for "Copy working from…"."""
    from . import commercial
    t, err = _boq_target(request, pk, writing=False)
    if err:
        return err
    return Response({"results": commercial.search_workings(
        request.GET.get("q"), request.user)})


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
@permission_classes([IsAuthenticated])
def tender_boq_capture(request, pk):
    """Read a bill out of the client's PDF or Excel into a reviewable draft."""
    from . import boq_extract
    t, err = _boq_target(request, pk, writing=True)
    if err:
        return err
    pkg, err = _package(request, t, needed=True)
    if err:
        return err
    upload = request.FILES.get("file")
    if upload is None:
        return Response({"detail": "Attach the bill to read."}, status=400)
    try:
        imp, msg = boq_extract.run_import(t, upload, request.user,
                                          package=pkg)
    except boq_extract.ExtractionError as e:
        return Response({"detail": str(e)}, status=400)
    except Exception as e:               # surface the reason, never a bare 500
        import logging
        logging.getLogger("boq").exception("Tender BOQ capture failed")
        return Response({"detail": f"Capture failed: {e}"}, status=400)
    if msg:
        return Response({"detail": msg}, status=400)
    # 202 while the model is still reading; the page polls capture/draft
    return Response(boq_extract.import_payload(imp),
                    status=202 if imp.status == "RUNNING" else 200)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def tender_boq_draft(request, pk):
    """The capture still waiting to be reviewed, if there is one."""
    from . import boq_extract
    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    t, err = _boq_target(request, pk, writing=False)
    if err:
        return err
    pkg, err = _package(request, t)
    if err:
        return err
    # each BOQ of a divided bill has its own capture waiting for review
    imp = (boq_extract.latest_import(tender=t, package=pkg) if pkg is not None
           else boq_extract.latest_import(tender=t))
    return Response(boq_extract.import_payload(imp) if imp else None)


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def tender_split_view(request, pk):
    """GET: the bills and whether the offer can be split. POST: split it
    into separate offers (core/tender_split.py) — the new tenders come back
    so the screen can go to them."""
    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    t, err = _get(request, pk)
    if err:
        return err
    if request.method == "GET":
        return Response(tender_split.plan(t))
    made, msg = tender_split.split(t, request.data, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response({"made": [{"id": x.id, "ref": x.document.ref,
                               "title": x.title} for x in made]}, status=201)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def tender_approval_card(request, pk):
    """The approval summary as an image, to send to the approvers in place
    of a screenshot (core/tender_card.py). It is the tender's internal
    snapshot, cost and margin included, so it is for whoever already reads
    that in Planet — and nobody else."""
    from django.http import HttpResponse

    from . import tender_card
    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    t, err = _get(request, pk)
    if err:
        return err
    if t.document.status not in svc.OPEN_STATUSES:
        # Once it is awarded the bill has left for the project, and the
        # cost side this would print is no longer here to read.
        return Response({"detail": "The approval summary is for an offer "
                                   "that is still open."}, status=400)
    try:
        data = tender_card.png(t, request.user)
    except Exception:                            # the engine, or a bad page
        import logging
        logging.getLogger("tenders").exception(
            "Could not draw the approval summary of %s", t.document.ref)
        return Response({"detail": "The summary could not be drawn just "
                                   "now. Try again."}, status=503)
    doc = t.document
    rev = doc.current_revision.rev_label if doc.current_revision_id else ""
    audit("tender", t.id, "TENDER_APPROVAL_CARD", actor=request.user,
          detail={"ref": doc.ref, "rev": rev})
    resp = HttpResponse(data, content_type="image/png")
    name = f"{doc.ref}{'-' + rev if rev else ''}-approval-summary.png"
    resp["Content-Disposition"] = f'inline; filename="{name}"'
    resp["Cache-Control"] = "no-store"
    return resp


def _kept_pack(t, kind):
    """The pack as it was issued, where printing it afresh would print
    something the client was never sent: BOQs of the current revision have
    been awarded and have left the tender's bill, so the live bill is only
    what remains. None where the pack is still printed from the bill."""
    from django.http import HttpResponse

    from . import tender_export
    from .models import TenderIssue
    if not svc.awarded_off(t):
        return None
    rev = t.document.current_revision
    ti = TenderIssue.objects.filter(tender=t, revision=rev).first()
    f = getattr(ti, kind, None) if ti is not None else None
    if not f:
        return None
    with f.open("rb") as fh:
        body = fh.read()
    name = f"{t.document.ref}-{rev.rev_label}-as-issued.{kind}"
    if kind == "pdf":
        resp = HttpResponse(body, content_type="application/pdf")
        resp["Content-Disposition"] = f'inline; filename="{name}"'
    else:
        resp = HttpResponse(body, content_type=tender_export.XLSX)
        resp["Content-Disposition"] = f'attachment; filename="{name}"'
    return resp


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def tender_submission_pdf(request, pk):
    """The pack that goes to the client: covering letter, priced summary, and
    the bill where we submit on our own form.

    Available before issue too — the QS and the approvers need to read it —
    with the real reference and revision on it, but until a signatory has
    cleared the offer every page is marked a draft, not for issue.
    """
    from .views_commercial import pdf_bytes
    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    t, err = _boq_target(request, pk, writing=False)
    if err:
        return err
    if t.document.current_revision is None:
        return Response({"detail": "There is nothing to submit yet."},
                        status=400)
    kept = _kept_pack(t, "pdf")
    if kept is not None:
        return kept
    ctx = svc.submission_context(t)
    from django.http import HttpResponse
    try:
        pdf = pdf_bytes("pdf/tender_submission.html", ctx)
    except Exception as e:                       # pragma: no cover - env dep
        return Response({"detail": f"PDF engine unavailable: {e}"},
                        status=500)
    rev = t.document.current_revision.rev_label
    resp = HttpResponse(pdf, content_type="application/pdf")
    kind = "DRAFT" if ctx["not_for_issue"] else "submission"
    resp["Content-Disposition"] = (
        f'inline; filename="{t.document.ref}-{rev}-{kind}.pdf"')
    return resp


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def tender_submission_xlsx(request, pk):
    """The same pack as a workbook, for the client's own workings — the bill
    above all, with its amounts as formulas.

    Not before a signatory has cleared the offer. The draft PDF is there for
    the approvers to read and says DRAFT across every page; a workbook cannot
    carry a mark nobody can delete, so there is no draft of it to hand out
    (owner 2026-12-01).
    """
    from django.http import HttpResponse

    from . import tender_export
    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    t, err = _boq_target(request, pk, writing=False)
    if err:
        return err
    if t.document.current_revision is None:
        return Response({"detail": "There is nothing to submit yet."},
                        status=400)
    if not svc.cleared_for_issue(t):
        return Response({"detail": (
            "The Excel version is available once a signatory has cleared "
            "this offer. Until then the draft pack (PDF) is the preview.")},
            status=400)
    kept = _kept_pack(t, "xlsx")
    if kept is not None:
        return kept
    rev = t.document.current_revision.rev_label
    resp = HttpResponse(tender_export.pack_workbook(t),
                        content_type=tender_export.XLSX)
    resp["Content-Disposition"] = (
        f'attachment; filename="{t.document.ref}-{rev}-submission.xlsx"')
    return resp


def _issue(request, pk, rev_id):
    from .models import TenderIssue
    t, err = _boq_target(request, pk, writing=False)
    if err:
        return None, None, err
    ti = (TenderIssue.objects.select_related("revision")
          .filter(tender=t, revision_id=rev_id).first())
    if ti is None:
        return None, None, Response(
            {"detail": "No copy was kept of that revision."}, status=404)
    return t, ti, None


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def tender_issue(request, pk, rev_id):
    """What an issued revision said: its bill line by line, its terms and
    its money, whatever the live bill reads now."""
    _t, ti, err = _issue(request, pk, rev_id)
    if err:
        return err
    return Response(svc.issue_payload(ti, lines=True))


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def tender_issue_file(request, pk, rev_id, kind):
    """The pack as it went to the client — the file kept at issue, not a
    fresh print of the bill as it stands today."""
    from django.http import HttpResponse

    from . import tender_export
    if kind not in ("pdf", "xlsx"):
        return Response({"detail": "Not found."}, status=404)
    t, ti, err = _issue(request, pk, rev_id)
    if err:
        return err
    f = ti.pdf if kind == "pdf" else ti.xlsx
    if not f:
        return Response({"detail": (
            "The pack file was not kept for this revision. Its bill, terms "
            "and totals were, and can be read on screen.")}, status=404)
    with f.open("rb") as fh:
        body = fh.read()
    name = f"{t.document.ref}-{ti.revision.rev_label}-as-issued.{kind}"
    if kind == "pdf":
        resp = HttpResponse(body, content_type="application/pdf")
        resp["Content-Disposition"] = f'inline; filename="{name}"'
    else:
        resp = HttpResponse(body, content_type=tender_export.XLSX)
        resp["Content-Disposition"] = f'attachment; filename="{name}"'
    return resp


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def tender_bill_check(request, pk):
    """The focus list. GET reads it: where the money is, what the rules
    find, the last reading and what has been decided. POST has the bill
    read again."""
    from . import bill_check as bc
    t, err = _boq_target(request, pk, writing=request.method == "POST")
    if err:
        return err
    if request.method == "POST":
        _c, msg = bc.start(t, request.user)
        if msg:
            return Response({"detail": msg}, status=400)
        return Response(bc.payload(t, request.user), status=202)
    return Response(bc.payload(t, request.user))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def tender_bill_alternatives(request, pk):
    """Have alternatives suggested for the lines that carry the money: the
    lines carrying most of the offer, one bill (`section`) or one line
    (`item_id`). Returns the focus list."""
    from . import bill_alternatives as alt
    from . import bill_check as bc
    t, err = _boq_target(request, pk, writing=True)
    if err:
        return err
    _c, msg = alt.start(t, request.user,
                        section=request.data.get("section") or "",
                        item_id=request.data.get("item_id"))
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(bc.payload(t, request.user), status=202)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def tender_flag_action(request, pk, flag_id, action):
    """Accept a flag, dismiss it, open it again, or put it to the client
    as a tender query."""
    from . import bill_check as bc
    t, err = _boq_target(request, pk, writing=True)
    if err:
        return err
    raised = None
    if action == "query":
        q, msg = bc.raise_query(t, flag_id, request.data.get("question"),
                                request.user)
        raised = q.ref if q else None
    else:
        msg = bc.decide(t, flag_id, action, request.data.get("note"),
                        request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response({**bc.payload(t, request.user), "query_ref": raised})


# ---- value engineering ----------------------------------------------------
#
# A client comes back on an issued offer for a cheaper one. The round, its
# options, the client's answer and the final revision — core/value_engineering.

@api_view(["GET"])
@permission_classes([IsAuthenticated])
def tender_ve(request, pk):
    from . import value_engineering as ve
    t, err = _boq_target(request, pk, writing=False)
    if err:
        return err
    return Response(ve.payload(t, request.user))


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def tender_ve_library(request):
    """Options that went to a client on any tender this user can read."""
    from . import value_engineering as ve
    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    return Response(ve.library(request.user, request.query_params.get("q")))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def tender_ve_action(request, pk, action):
    """Open a round, or open the final revision once the client has
    answered."""
    from . import value_engineering as ve
    t, err = _boq_target(request, pk, writing=True)
    if err:
        return err
    if action == "open":
        _r, msg = ve.open_round(t, request.data, request.user)
    elif action == "final":
        _rev, msg = ve.open_final(t, request.data.get("round_id"),
                                  request.user)
    else:
        return Response({"detail": "Not found."}, status=404)
    if msg:
        return Response({"detail": msg}, status=400)
    t.refresh_from_db()
    return Response(ve.payload(t, request.user))


@api_view(["PATCH"])
@permission_classes([IsAuthenticated])
def tender_ve_round(request, pk, round_id):
    from . import value_engineering as ve
    t, err = _boq_target(request, pk, writing=True)
    if err:
        return err
    msg = ve.save_round(t, round_id, request.data, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(ve.payload(t, request.user))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def tender_ve_options(request, pk, round_id):
    """Add an option to the round."""
    from . import value_engineering as ve
    t, err = _boq_target(request, pk, writing=True)
    if err:
        return err
    o, msg = ve.save_option(t, round_id, None, request.data, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response({**ve.payload(t, request.user), "option_id": o.id},
                    status=201)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def tender_ve_option(request, pk, round_id, option_id, action):
    """Change an option, drop it, put it back, or record the client's
    answer on it."""
    from . import value_engineering as ve
    t, err = _boq_target(request, pk, writing=True)
    if err:
        return err
    if action == "save":
        _o, msg = ve.save_option(t, round_id, option_id, request.data,
                                 request.user)
    elif action == "drop":
        msg = ve.drop_option(t, round_id, option_id, request.data,
                             request.user)
    elif action == "restore":
        msg = ve.restore_option(t, round_id, option_id, request.user)
    elif action == "decide":
        msg = ve.decide(t, round_id, option_id, request.data, request.user)
    else:
        return Response({"detail": "Not found."}, status=404)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(ve.payload(t, request.user))


@api_view(["GET", "POST"])
@parser_classes([MultiPartParser, FormParser])
@permission_classes([IsAuthenticated])
def tender_ve_answer(request, pk, round_id):
    """The client's letter answering the proposal. POST records its
    reference, date and file; GET opens the file."""
    import mimetypes

    from django.http import HttpResponse

    from . import value_engineering as ve
    t, err = _boq_target(request, pk, writing=request.method == "POST")
    if err:
        return err
    if request.method == "POST":
        msg = ve.record_answer(t, round_id, request.data,
                               request.FILES.get("file"), request.user)
        if msg:
            return Response({"detail": msg}, status=400)
        return Response(ve.payload(t, request.user))
    r = t.ve_rounds.filter(pk=round_id).first()
    if r is None or not r.client_letter:
        return Response({"detail": "No letter is on file for this round."},
                        status=404)
    with r.client_letter.open("rb") as fh:
        body = fh.read()
    name = r.client_letter_name or "letter"
    kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
    # only what a browser shows safely is shown; anything else downloads
    inline = kind == "application/pdf" or kind.startswith("image/")
    resp = HttpResponse(body, content_type=kind)
    resp["Content-Disposition"] = (
        f'{"inline" if inline else "attachment"}; '
        f'filename="{name.replace(chr(34), "")}"')
    resp["X-Content-Type-Options"] = "nosniff"
    return resp


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def tender_boq_template(request, pk):
    """The same blank pricing sheet a project hands out."""
    from django.http import HttpResponse

    from . import commercial
    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    t, err = _boq_target(request, pk, writing=False)
    if err:
        return err
    wb = commercial.template_workbook()
    resp = HttpResponse(content_type="application/vnd.openxmlformats-"
                        "officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = 'attachment; filename="boq-template.xlsx"'
    wb.save(resp)
    return resp


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
@permission_classes([IsAuthenticated])
def tender_boq_import(request, pk):
    """Load a filled pricing sheet onto the offer."""
    from . import commercial
    from .views_commercial import _boq_payload
    t, err = _boq_target(request, pk, writing=True)
    if err:
        return err
    upload = request.FILES.get("file")
    if not upload:
        return Response({"detail": "Attach the filled BOQ Excel (.xlsx)."},
                        status=400)
    pkg, err = _package(request, t, needed=True)
    if err:
        return err
    rows, msg = commercial.rows_from_xlsx(upload)
    if msg:
        return Response({"detail": msg}, status=400)
    _boq, msg = commercial.import_boq_rows(t, rows, request.user, pkg)
    if msg:
        return Response({"detail": msg}, status=400)
    t.refresh_from_db()
    return Response(_boq_payload(t, pkg))


# ---- tender documents --------------------------------------------------
#
# Everything the enquiry arrives with and everything it produces: their
# enquiry pack, the bill on their own form where we must submit on it, any
# addenda, and the award letter at the end. The bill is not optional — an
# offer on the client's form cannot be issued until it is here, because that
# file IS the submission (owner 2026-09-09).

TENDER_DOC_KINDS = ("TENDER_ENQUIRY", "TENDER_BILL", "TENDER_ADDENDUM",
                    "TENDER_AWARD", "ENCLOSURE")


def _link_label(parsed):
    """A readable name for a link nobody named: the host, so the list says
    'OneDrive' or 'Dropbox' rather than a 200-character address."""
    host = parsed.netloc.lower()
    for key, label in (("1drv", "OneDrive"), ("onedrive", "OneDrive"),
                       ("sharepoint", "SharePoint"), ("dropbox", "Dropbox"),
                       ("drive.google", "Google Drive"),
                       ("wetransfer", "WeTransfer")):
        if key in host:
            return f"{label} link"
    return f"Link — {host}"


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
@permission_classes([IsAuthenticated])
def tender_documents(request, pk):
    from .models import Attachment
    t, err = _boq_target(request, pk, writing=False)
    if err:
        return err
    if not svc.can_manage(request.user):
        return Response({"detail": "QS, the Director or Admin file tender "
                                   "documents."}, status=403)
    upload = request.FILES.get("file")
    link = (request.data.get("url") or "").strip()
    if upload is None and not link:
        return Response({"detail": "Choose a file to upload, or paste a "
                                   "link to where the document is kept."},
                        status=400)
    if upload is not None and link:
        return Response({"detail": "File a document as an upload or as a "
                                   "link, not both."}, status=400)
    kind = request.data.get("kind") or "TENDER_ENQUIRY"
    if kind not in TENDER_DOC_KINDS:
        return Response({"detail": "Unknown document kind."}, status=400)
    doc = t.document
    if link:
        # A client's tender pack can run to gigabytes; the link to their
        # OneDrive / Dropbox folder is the document, not a copy of it
        # (owner 2026-09-15).
        parsed = urlparse(link)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return Response({"detail": "That is not a web link. Paste the "
                                       "full https:// address."}, status=400)
        name = (request.data.get("name") or "").strip() or _link_label(parsed)
        a = Attachment.objects.create(
            document=doc, revision=doc.current_revision, kind=kind,
            external_url=link, file_name=name, content_type="text/uri-list",
            caption=request.data.get("caption", ""),
            uploaded_by=request.user)
    else:
        a = Attachment.objects.create(
            document=doc, revision=doc.current_revision, kind=kind,
            file=upload, file_name=upload.name,
            content_type=upload.content_type or "", size_bytes=upload.size,
            caption=request.data.get("caption", ""),
            uploaded_by=request.user)
    audit("tender", t.id, "TENDER_DOCUMENT_ADDED", actor=request.user,
          detail={"ref": doc.ref, "kind": kind, "name": a.file_name,
                  "link": bool(link)})
    return Response(_row(t, full=True), status=201)


@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
def tender_document_delete(request, pk, att_id):
    """Remove a document filed by mistake.

    Never one that went out: an attachment stamped with a revision that has
    been ISSUED is part of what the client received, and the record of a
    submission is not edited afterwards.
    """
    t, err = _boq_target(request, pk, writing=False)
    if err:
        return err
    if not svc.can_manage(request.user):
        return Response({"detail": "QS, the Director or Admin file tender "
                                   "documents."}, status=403)
    a = t.document.attachments.filter(pk=att_id).first()
    if a is None:
        return Response({"detail": "That document is not on this tender."},
                        status=404)
    if a.revision_id and a.revision.issued_at is not None:
        return Response({"detail": f"{a.file_name} went to the client with "
                                   f"{a.revision.rev_label} and stays on the "
                                   "record."}, status=400)
    audit("tender", t.id, "TENDER_DOCUMENT_REMOVED", actor=request.user,
          detail={"ref": t.document.ref, "name": a.file_name})
    a.delete()
    return Response(_row(t, full=True))


# ---- the pack digest ---------------------------------------------------

@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def tender_digest(request, pk):
    """GET: the latest reading of the pack, plus what a fresh read would
    cost. POST: read the pack (runs in the background; poll the GET)."""
    from . import tender_digest as dg
    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    t, err = _boq_target(request, pk, writing=False)
    if err:
        return err
    if request.method == "POST":
        if not svc.can_manage(request.user):
            return Response({"detail": "QS, the Director or Admin read the "
                                       "pack."}, status=403)
        d, msg = dg.start(t, request.user)
        if msg:
            return Response({"detail": msg}, status=400)
        return Response({"digest": dg.payload(d)}, status=202)
    latest = t.digests.select_related("started_by").first()
    return Response({"digest": dg.payload(latest),
                     "estimate": dg.estimate(t)})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def tender_digest_raise_queries(request, pk):
    """Turn ticked candidate queries into a TQ sheet."""
    from . import tender_digest as dg
    t, err = _boq_target(request, pk, writing=True)
    if err:
        return err
    d = t.digests.first()
    picks = request.data.get("picks") or []
    try:
        picks = [int(i) for i in picks]
    except (TypeError, ValueError):
        return Response({"detail": "Bad selection."}, status=400)
    q, msg = dg.raise_queries(d, picks, request.user) if d else (
        None, "There is no digest to raise queries from.")
    if msg:
        return Response({"detail": msg}, status=400)
    return Response({"query_ref": q.ref, "tender": _row(t, full=True)})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def tender_query_pdf(request, pk, query_id):
    """The TQ sheet as it goes to the client, in our format under our
    reference. Printable before issue too — it is read before it is sent."""
    from django.http import HttpResponse

    from .views_commercial import pdf_bytes
    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    t, err = _boq_target(request, pk, writing=False)
    if err:
        return err
    q = t.queries.filter(pk=query_id).first()
    if q is None:
        return Response({"detail": "That query is not on this tender."},
                        status=404)
    try:
        pdf = pdf_bytes("pdf/tender_query.html", svc.query_context(q))
    except Exception as e:                       # pragma: no cover - env dep
        return Response({"detail": f"PDF engine unavailable: {e}"},
                        status=500)
    resp = HttpResponse(pdf, content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="{q.ref}.pdf"'
    return resp


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def tender_query_xlsx(request, pk, query_id):
    """The TQ as a workbook: a cover, and the questions with a column for
    the client to type each response in. Some clients would rather answer
    in a sheet than write on a PDF (owner 2026-12-01)."""
    from django.http import HttpResponse

    from . import tender_export
    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    t, err = _boq_target(request, pk, writing=False)
    if err:
        return err
    q = t.queries.filter(pk=query_id).first()
    if q is None:
        return Response({"detail": "That query is not on this tender."},
                        status=404)
    if not q.items.exists():
        return Response({"detail": "This query has no questions yet."},
                        status=400)
    resp = HttpResponse(tender_export.query_workbook(q),
                        content_type=tender_export.XLSX)
    resp["Content-Disposition"] = f'attachment; filename="{q.ref}.xlsx"'
    return resp


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
@permission_classes([IsAuthenticated])
def tender_event_photo(request, pk, event_id):
    """A photo from the visit. What the estimator saw is as much of the price
    as his notes are, and it has to survive past his memory."""
    from .models import Attachment
    t, err = _boq_target(request, pk, writing=False)
    if err:
        return err
    if not svc.can_manage(request.user):
        return Response({"detail": "QS, the Director or Admin record a "
                                   "visit or meeting."}, status=403)
    e = t.events.filter(pk=event_id).first()
    if e is None:
        return Response({"detail": "That is not on this tender."},
                        status=404)
    upload = request.FILES.get("file")
    if upload is None:
        return Response({"detail": "Choose a photo to upload."}, status=400)
    Attachment.objects.create(
        document=t.document, tender_event=e, kind="PHOTO", file=upload,
        file_name=upload.name, content_type=upload.content_type or "",
        size_bytes=upload.size, caption=request.data.get("caption", ""),
        uploaded_by=request.user)
    audit("tender", t.id, "TENDER_EVENT_PHOTO", actor=request.user,
          detail={"ref": t.document.ref, "event": e.id})
    return Response(_row(t, full=True), status=201)


# ---- transfer to the sister company (core/tender_transfer.py) ---------------

@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def tender_transfer_view(request, pk):
    """GET: whether it can go, and the other company's sites. POST: the QS
    team asks for the transfer; a signatory then decides."""
    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    t, err = _get(request, pk)
    if err:
        return err
    if request.method == "GET":
        return Response(tender_transfer.plan(t))
    _tr, msg = tender_transfer.request_transfer(t, request.data, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(_row(t, full=True), status=201)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def tender_transfer_decide(request, pk, transfer_id, action):
    """approve / decline — the signatory's; cancel — the QS team's."""
    if not svc.can_view(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    t, err = _get(request, pk)
    if err:
        return err
    tr = t.transfers.filter(pk=transfer_id, direction="OUT").first()
    if tr is None:
        return Response({"detail": "Transfer request not found."}, status=404)
    moved = None
    if action == "approve":
        moved, msg = tender_transfer.approve(tr, request.user)
    elif action == "decline":
        msg = tender_transfer.decline(tr, request.data, request.user)
    elif action == "cancel":
        msg = tender_transfer.cancel(tr, request.user)
    else:
        return Response({"detail": "Unknown action."}, status=404)
    if msg:
        return Response({"detail": msg}, status=400)
    t = svc.visible_to(request.user).get(pk=t.pk)
    return Response({**_row(t, full=True), "moved": moved})


def _peer_call(request):
    """The body of a request the sister instance signed, or a refusal."""
    import json

    from . import peer_auth
    if not peer_auth.enabled():
        return None, Response({"detail": "Not configured."}, status=404)
    if not peer_auth.signature_ok(
            request.body, request.headers.get("X-Peer-Signature", "")):
        return None, Response({"detail": "Bad signature."}, status=403)
    try:
        return json.loads(request.body.decode() or "{}"), None
    except ValueError:
        return None, Response({"detail": "Not understood."}, status=400)


@api_view(["POST"])
@permission_classes([AllowAny])
def peer_transfer_sites(request):
    data, refusal = _peer_call(request)
    if refusal:
        return refusal
    return Response(tender_transfer.sites_payload())


@api_view(["POST"])
@permission_classes([AllowAny])
def peer_transfer_receive(request):
    data, refusal = _peer_call(request)
    if refusal:
        return refusal
    answer, msg = tender_transfer.receive(data)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(answer, status=201)


@api_view(["POST"])
@permission_classes([AllowAny])
def peer_transfer_package(request):
    data, refusal = _peer_call(request)
    if refusal:
        return refusal
    pkg, msg = tender_transfer.package_for(data)
    if msg:
        return Response({"detail": msg}, status=404)
    return Response(pkg)


@api_view(["POST"])
@permission_classes([AllowAny])
def peer_transfer_file(request):
    from django.http import FileResponse
    data, refusal = _peer_call(request)
    if refusal:
        return refusal
    held, msg = tender_transfer.file_for(data)
    if msg:
        return Response({"detail": msg}, status=404)
    return FileResponse(held.open("rb"),
                        content_type="application/octet-stream")
