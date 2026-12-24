import logging
from datetime import date, timedelta

from django.db import transaction
from django.db.models import Q, TextField
from django.db.models.functions import Cast
from django.http import HttpResponse
from django.utils import timezone
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from .audit import audit
from .models import (
    Approval,
    Attachment,
    Document,
    DocumentRevision,
    Holiday,
    Item,
    PendingItem,
    ProgrammeActivity,
    Project,
    Site,
    User,
)
from .numbering import next_ref
from .pdf import generate_pdf
from .permissions import scoped_site_ids
from . import submittals
from .procurement import (
    sync_pr_vendor_rows,
    grn_lines_from_lm,
    link_documents,
    on_grn_verified,
    on_lm_departed,
    on_pr_approved,
    is_local_credit_po,
    issue_po,
    po_commitment,
    po_lm_prefill_lines,
    resolve_refs,
    save_lines,
    validate_mr_lines,
)
from .views_quotes import pr_coverage_data
from .serializers_documents import (
    AttachmentSerializer,
    DocumentSerializer,
    PendingItemSerializer,
)

log = logging.getLogger(__name__)

CREATE_ROLES = {  # spec §3 "can create"
    "DPR": {"SITE_ENGINEER", "SITE_ADMIN", "PM"},
    "TWS": {"SITE_ENGINEER", "PM"},
    "IR": {"SITE_ENGINEER", "PM"},       # SE submits with QA/QC
    "MAR": {"SITE_ENGINEER", "PM"},      # SE submits with QS
    "SD": {"SITE_ENGINEER", "PM"},       # shop drawing submittal
    "MS": {"SITE_ENGINEER", "PM"},       # method statement submittal
    # Civil submittals — same hands as a shop drawing (owner 2026-08-30).
    "MXD": {"SITE_ENGINEER", "PM"},      # concrete mix design
    "BBS": {"SITE_ENGINEER", "PM"},      # bar bending schedule
    "TWD": {"SITE_ENGINEER", "PM"},      # temporary works design
    "MOC": {"SITE_ENGINEER", "PM"},      # sample / mock-up approval
    "ABD": {"SITE_ENGINEER", "PM"},      # as-built drawing
    "GS": {"SITE_ENGINEER", "PM"},       # general submittal
    # Site Engineer has full site-task parity with Site Admin (owner,
    # 2026-07-13): both raise MRs, receive goods, etc.
    "MR": {"SITE_ADMIN", "SITE_ENGINEER", "PM"},
    "GRN": {"SITE_ADMIN", "SITE_ENGINEER", "PM"},
    "PR": {"HO_PURCHASING"},             # Head Office documents
    "LM": {"HO_PURCHASING"},
    "PO": {"HO_PURCHASING"},             # normally auto-generated (R2)
    "DMA": {"SITE_ENGINEER", "PM"},      # SE may prepare; PM issues (R5)
    # Payment request (M6): site teams + Head-Office centres (HO Purchasing,
    # HR, Accounts/Finance) for non-purchase spend (owner 2026-07-13)
    "PYR": {"SITE_ADMIN", "SITE_ENGINEER", "PM", "HO_PURCHASING", "HO_HR",
            "FINANCE", "DIRECTOR", "SIGNATORY", "QS", "PA",   # PA = delegated HR
            "RENTAL", "RENTAL_MANAGER"},                      # fleet costs at HO
    "PMR": {"SITE_ENGINEER", "SITE_ADMIN", "PM"},  # import requirement (§5.10)
    "SCA": {"SITE_ADMIN", "SITE_ENGINEER", "PM"},  # subcontract agreement
}
SITE_TEAM = {"SITE_ENGINEER", "SITE_ADMIN", "PM"}  # record client results (dec. 1)
RESULTS = {  # client results per type (spec §5.3/§5.4)
    "IR": {"APPROVED", "APPROVED_WITH_COMMENTS", "REJECTED"},
    "MAR": {"APPROVED", "APPROVED_WITH_COMMENTS", "REVISE_RESUBMIT", "REJECTED"},
    "SD": {"APPROVED", "APPROVED_WITH_COMMENTS", "REVISE_RESUBMIT", "REJECTED"},
    "MS": {"APPROVED", "APPROVED_WITH_COMMENTS", "REVISE_RESUBMIT", "REJECTED"},
    "MXD": {"APPROVED", "APPROVED_WITH_COMMENTS", "REVISE_RESUBMIT",
            "REJECTED"},
    "BBS": {"APPROVED", "APPROVED_WITH_COMMENTS", "REVISE_RESUBMIT",
            "REJECTED"},
    "TWD": {"APPROVED", "APPROVED_WITH_COMMENTS", "REVISE_RESUBMIT",
            "REJECTED"},
    "MOC": {"APPROVED", "APPROVED_WITH_COMMENTS", "REVISE_RESUBMIT",
            "REJECTED"},
    "ABD": {"APPROVED", "APPROVED_WITH_COMMENTS", "REVISE_RESUBMIT",
            "REJECTED"},
    "GS": {"APPROVED", "APPROVED_WITH_COMMENTS", "REVISE_RESUBMIT",
           "REJECTED"},
}
LINE_TYPES = {"MR", "PR", "LM", "GRN", "PMR"}
MIN_DPR_PHOTOS = 0  # owner (Phase C): no photo floor — attach any number


def _serialize(doc, request):
    data = DocumentSerializer(doc, context={"request": request}).data
    if doc.doc_type == "LM":
        # Purchasing may correct a manifest until a GRN is raised against it
        editable = (
            request.user.role in ("HO_PURCHASING", "ADMIN")
            and not doc.is_void
            and doc.status not in ("RECEIVED", "RECEIVED_WITH_SHORTAGE")
            and not doc.links_to.filter(link_type="LM_GRN").exists())
        data["can_edit_manifest"] = editable
        # How many issued store lines could still be loaded onto this manifest
        if editable:
            from .imports import loadable_store_lines
            data["loadable_store_count"] = len(loadable_store_lines(doc))
        else:
            data["loadable_store_count"] = 0
    if doc.doc_type == "SVC" and hasattr(doc, "subcontract_valuation"):
        # A valuation has no document lines — its content is the priced scope
        # — so the viewer drew a header and nothing else, and the signatory
        # was asked to authorise a blank page (owner 2026-08-16).
        from . import subcontract

        v = doc.subcontract_valuation
        m = subcontract.svc_valuation(v)
        data["valuation"] = {
            "agreement": v.agreement.document.ref,
            "subcontractor": v.agreement.subcontractor.name,
            "seq": v.seq, "work_done_upto": v.work_done_upto,
            "currency": m["currency"],
            "contract_value": m["contract_value"],
            "gross_cumulative": m["gross_cumulative"],
            "previous_gross": m["previous_gross"],
            "retention_held": m["retention_held"],
            "deductions": m["deductions"],
            "paid_to_date": m["paid_to_date"],
            "now_due": m["now_due"],
            "items": [{
                "description": i.scope_item.description,
                "unit": i.scope_item.unit,
                "rate": i.scope_item.rate,
                "contract_qty": i.scope_item.qty,
                "cumulative_qty": i.cumulative_qty,
            } for i in v.items.select_related("scope_item")],
        }
    return data


SCA_VIEW_ROLES = {"SITE_ADMIN", "SITE_ENGINEER", "PM", "DIRECTOR", "SIGNATORY",
                  "FINANCE", "QS", "ADMIN"}  # HR/HO have no subcontract role


def _get_scoped_document(request, ref):
    try:
        doc = Document.objects.select_related("site", "current_revision").get(ref=ref)
    except Document.DoesNotExist:
        return None, Response({"detail": "Not found."}, status=404)
    site_ids = scoped_site_ids(request.user)
    if site_ids is not None and doc.site_id not in site_ids:
        return None, Response({"detail": "Not found."}, status=404)
    if doc.doc_type == "SCA" and request.user.role not in SCA_VIEW_ROLES:
        return None, Response({"detail": "Not found."}, status=404)
    return doc, None


def _is_site_pm(user, site):
    return user.role == User.Role.PM and site.is_current_pm(user)


def _is_pm_for(user, doc):
    """PM gate for a document: the PROJECT PM when the document belongs to
    a project that has one (R4 management round); the site PM always
    remains authorised as fallback."""
    if user.role != User.Role.PM:
        return False
    if doc.project_id and doc.project.pm_id and doc.project.pm_id == user.id:
        return True
    return _is_site_pm(user, doc.site)


# The Director (PD) has full site-operations parity: every task a Site Admin or
# Site Engineer performs, on ANY site (they already have all-site scope as an HO
# role), for the site-raised document types. They remain a NON-purchasing,
# non-finance operator, so procurement/finance docs (PR/LM/PO/PV) are untouched
# — the Director stays read-only there (owner 2026-08-01).
SITE_DOC_TYPES = {"DPR", "TWS", "IR", "MAR", "SD", "MS", "MR", "GRN", "PMR",
                  "SCA", "DMA", "MXD", "BBS", "TWD", "MOC", "ABD", "GS"}


def _can(request, doc_type, roles):
    role = request.user.role
    if role == "ADMIN":
        return True
    if role == "DIRECTOR" and doc_type in SITE_DOC_TYPES:
        return True
    return role in roles


def _previous_revision(doc):
    return (
        doc.revisions.exclude(pk=doc.current_revision_id).order_by("-id").first()
    )


@api_view(["POST"])
def document_create(request):
    doc_type = request.data.get("doc_type")
    if doc_type not in Document.TRANSITIONS:
        return Response({"detail": f"Unsupported doc_type '{doc_type}'."}, status=400)
    try:
        site = Site.objects.get(pk=request.data.get("site_id"))
    except Site.DoesNotExist:
        return Response({"detail": "Unknown site_id."}, status=400)

    site_ids = scoped_site_ids(request.user)
    if site_ids is not None and site.id not in site_ids:
        return Response({"detail": "Not allocated to this site."}, status=403)
    if not _can(request, doc_type, CREATE_ROLES[doc_type]) and not (
            doc_type == "PYR" and request.user.has_any(User.FLEET_ROLES)):
        return Response({"detail": "Role cannot create this document."}, status=403)
    # Lifecycle rules (spec §2.2); MAR/MR may begin at AWARDED (mobilization)
    if site.status == Site.Status.CLOSED:
        return Response({"detail": "Site is closed — no new documents."}, status=400)
    if site.status == Site.Status.TENDERING and doc_type != "TDR":
        return Response({"detail": "This site is still at tender — only "
                                   "tenders and offers can be raised until "
                                   "the client awards it."}, status=400)
    if site.status == Site.Status.ON_HOLD and request.user.role not in ("PM", "ADMIN") \
            and not request.user.is_ho:
        return Response(
            {"detail": "Site on hold — only PM/HO can create documents."}, status=403
        )

    # IR/MAR belong to a project (R4). DPR/TWS are SITE-WIDE — one daily
    # report to the one client per site, each work/planned row tagged with
    # its project (owner, R8 2026-07-08; supersedes R4's per-project DPR).
    PROJECT_TYPES = ("IR", "MAR", "SD", "MS", "PMR",
                     "MXD", "BBS", "TWD", "MOC", "ABD",
                     "GS")                               # per project
    project = None
    if doc_type in PROJECT_TYPES:
        project_id = request.data.get("project_id")
        if project_id:
            try:
                project = Project.objects.get(pk=project_id, site=site)
            except Project.DoesNotExist:
                return Response({"detail": "Unknown project for this site."},
                                status=400)
            if project.status == "CLOSED":
                return Response({"detail": "Project is closed — no new "
                                           "documents."}, status=400)
        elif site.projects.filter(status="ACTIVE").exists():
            return Response({"detail": "Select the project this document "
                                       "belongs to."}, status=400)

    # MR: the header project drives BOM drawdown (owner 2026-08-11) — sites
    # raise separate MRs per project; a requisition that isn't for a project
    # must be DECLARED general site works, never silently blank. The choice
    # is MANDATORY on every MR (owner 2026-08-11, second round).
    if doc_type == "MR":
        project_id = request.data.get("project_id")
        if project_id:
            try:
                project = Project.objects.get(pk=project_id, site=site)
            except Project.DoesNotExist:
                return Response({"detail": "Unknown project for this site."},
                                status=400)
            if project.status == "CLOSED":
                return Response({"detail": "Project is closed — no new "
                                           "documents."}, status=400)
        elif not request.data.get("general_works"):
            return Response({"detail": "Pick the project this MR draws "
                                       "materials for — or mark it General "
                                       "site works."}, status=400)

    # PYR: which job is this money for? Cost is otherwise recorded against the
    # site alone, and on a site running several projects nobody can say later
    # which one it belonged to — 328 site-raised payments had already reached
    # that state by 2026-08-29, growing by the week, because the person who
    # knew stops remembering (owner 2026-08-29). Materials already carry it:
    # an MR names its project and its lines point forward to the PR that
    # ordered them, so 669 of 734 procurement postings resolve on their own.
    # Payments were the hole.
    #
    # One active project = fill it in silently, no extra click. Several = the
    # raiser chooses, or DECLARES it general site works, exactly as an MR
    # does. Onboarding, payroll and petty-cash PYRs are raised on their own
    # paths and are company-level by nature; they never come through here.
    if doc_type == "PYR":
        active = list(site.projects.filter(status="ACTIVE"))
        project_id = request.data.get("project_id")
        if project_id:
            try:
                project = Project.objects.get(pk=project_id, site=site)
            except Project.DoesNotExist:
                return Response({"detail": "Unknown project for this site."},
                                status=400)
            if project.status == "CLOSED":
                return Response({"detail": "Project is closed — no new "
                                           "documents."}, status=400)
        elif not request.data.get("general_works"):
            if len(active) == 1:
                project = active[0]
            elif len(active) > 1:
                return Response({"detail": "Pick the project this payment is "
                                           "for — or mark it General site "
                                           "works."}, status=400)

    doc_date = request.data.get("doc_date") or date.today().isoformat()
    if doc_type == "DMA":
        problem = _check_dma_tasks(site, request.data.get("payload"))
        if problem:
            return Response({"detail": problem}, status=400)
    if doc_type in ("DPR", "TWS", "DMA"):  # one per SITE per day (R8/R5)
        clash = Document.objects.filter(
            doc_type=doc_type, site=site, doc_date=doc_date, is_void=False
        ).first()
        if clash:
            return Response(
                {"detail": f"{clash.ref} already exists for {doc_date}."}, status=400
            )

    # IR resubmission: new number quoting the previous, rejected IR (§4.2)
    previous_ir = None
    if doc_type == "IR" and request.data.get("previous_ir_ref"):
        try:
            previous_ir = Document.objects.get(
                ref=request.data["previous_ir_ref"], doc_type="IR", is_void=False
            )
        except Document.DoesNotExist:
            return Response({"detail": "Unknown previous IR."}, status=400)
        if previous_ir.status != "REJECTED":
            return Response(
                {"detail": f"{previous_ir.ref} is {previous_ir.status} — only a "
                           f"rejected IR is resubmitted under a new number."},
                status=400,
            )
        if previous_ir.site_id != site.id:
            return Response({"detail": "Previous IR is for a different site."},
                            status=400)

    payload = request.data.get("payload") or {}
    lines_data = request.data.get("lines") or []

    # GRN is normally raised FROM a manifest: prefill lines + link (spec §5.6).
    # Without a manifest it captures the site's existing / opening stock, keyed
    # in by the site team (owner, temporary) — no LM link, lines added manually.
    lm = None
    if doc_type == "GRN":
        lm_ref = request.data.get("lm_ref") or payload.get("manifest_ref")
        if lm_ref:
            try:
                lm = Document.objects.get(ref=lm_ref, doc_type="LM",
                                          is_void=False)
            except Document.DoesNotExist:
                return Response({"detail": f"Unknown manifest '{lm_ref}'."},
                                status=400)
            if lm.site_id != site.id:
                return Response({"detail": "Manifest is for a different site."},
                                status=400)
            # One receipt in progress per manifest. The dashboard kept
            # offering "Receive → New GRN" for a manifest whose GRN was
            # already counted and waiting on the engineer, so the site admin
            # counted it three times (SJR, 2026-09-26).
            from .procurement import linked_docs
            live = [g for g in linked_docs(lm, "LM_GRN", "to")
                    if not g.is_void and g.status in ("DRAFT", "COUNTED")]
            if live:
                g = live[0]
                what = ("is a draft — continue it" if g.status == "DRAFT"
                        else "is counted and waiting for the Site Engineer's "
                             "verification")
                return Response(
                    {"detail": f"{lm.ref} is already being received on {g.ref}, "
                               f"which {what}. Open {g.ref} instead of raising "
                               "another GRN.", "grn_ref": g.ref}, status=400)
            if not lines_data:
                lines_data = grn_lines_from_lm(lm)
            else:                       # client sent lines — receive only what's
                from .procurement import grn_offmanifest_line   # on the manifest
                bad = grn_offmanifest_line(lines_data, lm)
                if bad:
                    return Response(
                        {"detail": f"'{bad}' is not on manifest {lm.ref}. A GRN "
                         "can only receive manifested items — ask Purchasing to "
                         "add it to the manifest first."}, status=400)
            payload.setdefault("manifest_ref", lm.ref)
            payload.setdefault("vessel",
                               (lm.current_revision.payload or {}).get(
                                   "vessel", ""))
            payload.setdefault(
                "mr_refs",
                list(lm.links_from.filter(link_type="MR_LM")
                     .values_list("to_document__ref", flat=True)),
            )
        else:
            payload.setdefault("opening_stock", True)

    if doc_type == "MR":
        error = validate_mr_lines(lines_data)
        if error:
            return Response({"detail": error}, status=400)

    # Cross-references arrive as refs, stored as FK links (spec §4.3)
    mr_docs, missing = resolve_refs(request.data.get("mr_refs"), "MR")
    if missing:
        return Response({"detail": f"Unknown MR refs: {sorted(missing)}"}, status=400)
    pr_docs, missing = resolve_refs(request.data.get("pr_refs"), "PR")
    if missing:
        return Response({"detail": f"Unknown PR refs: {sorted(missing)}"}, status=400)
    po_docs, missing = resolve_refs(request.data.get("po_refs"), "PO")
    if missing:
        return Response({"detail": f"Unknown PO refs: {sorted(missing)}"}, status=400)
    # A PR/LM belongs to the same site/project as the MRs it answers
    wrong = [d.ref for d in mr_docs + pr_docs + po_docs if d.site_id != site.id]
    if wrong:
        return Response(
            {"detail": f"References belong to a different site: {wrong}. "
                       f"Pick the site the MR was raised for."}, status=400
        )

    with transaction.atomic():
        ref = next_ref(doc_type, site)  # locks counter until commit — gap-free
        doc = Document.objects.create(
            doc_type=doc_type, ref=ref, site=site, doc_date=doc_date,
            status="DRAFT", created_by=request.user, previous_ir=previous_ir,
            project=project,
            shared_cost=(doc_type in ("MR", "PYR") and project is None
                         and bool(request.data.get("general_works"))),
        )
        revision = DocumentRevision.objects.create(
            document=doc, rev_label="R0", payload=payload, created_by=request.user
        )
        doc.current_revision = revision
        doc.save(update_fields=["current_revision"])
        if doc_type in LINE_TYPES:
            save_lines(revision, lines_data)
        for mr in mr_docs:
            link_documents(doc, mr, "MR_PR" if doc_type == "PR" else "MR_LM")
        if doc_type == "PR" and mr_docs:
            # Take just the chosen MR items for this PR; empty list = whole MR.
            # The rest stay open for a later PR (owner 2026-07-15).
            from .procurement import scope_pr_to_mr_lines
            scope_err = scope_pr_to_mr_lines(
                doc, mr_docs, request.data.get("mr_line_ids") or [])
            if scope_err:
                transaction.set_rollback(True)
                return Response({"detail": scope_err}, status=400)
        for pr in pr_docs:
            link_documents(doc, pr, "PR_LM")
        for po in po_docs:
            link_documents(doc, po, "PO_LM")
        if lm is not None:
            link_documents(doc, lm, "LM_GRN")
        if doc_type == "PYR":  # typed payment-request row alongside (§5.9)
            from .payments import create_payment_request

            pr, pyr_err = create_payment_request(doc, request.data,
                                                 request.user)
            if pyr_err:
                transaction.set_rollback(True)
                return Response({"detail": pyr_err}, status=400)
    audit("document", doc.id, "DOC_CREATED", actor=request.user,
          to_state="DRAFT", detail={"ref": ref})
    return Response(_serialize(doc, request), status=201)


@api_view(["GET", "PATCH"])
def document_detail(request, ref):
    doc, err = _get_scoped_document(request, ref)
    if err:
        return err
    if request.method == "GET":
        return Response(_serialize(doc, request))

    # PATCH — draft revisions only (issued revisions immutable, spec §7.2)
    revision = doc.current_revision
    if doc.is_void or doc.status != "DRAFT" or revision.issued_at is not None:
        return Response({"detail": "Only draft documents can be edited."}, status=400)
    if not _can(request, doc.doc_type, CREATE_ROLES.get(doc.doc_type, set())):
        return Response({"detail": "Role cannot edit this document."}, status=403)
    if "payload" in request.data:
        if doc.doc_type == "DMA":
            problem = _check_dma_tasks(doc.site, request.data["payload"])
            if problem:
                return Response({"detail": problem}, status=400)
        revision.payload = request.data["payload"]
        revision.save(update_fields=["payload"])
    if "lines" in request.data and doc.doc_type in LINE_TYPES:
        if doc.doc_type == "MR":
            error = validate_mr_lines(request.data["lines"])
            if error:
                return Response({"detail": error}, status=400)
        if doc.doc_type == "GRN":       # receive only manifested items
            lm_ref = (revision.payload or {}).get("manifest_ref")
            lm = (Document.objects.filter(ref=lm_ref, doc_type="LM",
                                          is_void=False).first()
                  if lm_ref else None)
            if lm is not None:
                from .procurement import grn_offmanifest_line
                bad = grn_offmanifest_line(request.data["lines"], lm)
                if bad:
                    return Response(
                        {"detail": f"'{bad}' is not on manifest {lm.ref}. A GRN "
                         "can only receive manifested items — ask Purchasing to "
                         "add it to the manifest first."}, status=400)
        save_lines(revision, request.data["lines"],
                   previous_revision=_previous_revision(doc))
    if "doc_date" in request.data and doc.doc_type in ("DPR", "TWS", "DMA"):
        # one per site per day — re-dating a draft must not collide
        clash = Document.objects.filter(
            doc_type=doc.doc_type, site=doc.site,
            doc_date=request.data["doc_date"], is_void=False,
        ).exclude(pk=doc.pk).first()
        if clash:
            return Response(
                {"detail": f"{clash.ref} already exists for that date."},
                status=400)
        doc.doc_date = request.data["doc_date"]
        doc.save(update_fields=["doc_date"])
    elif "doc_date" in request.data:
        doc.doc_date = request.data["doc_date"]
        doc.save(update_fields=["doc_date"])
    doc.refresh_from_db()
    return Response(_serialize(doc, request))


@api_view(["POST"])
def document_revise(request, ref):
    """MR amendment / MAR resubmission: same number, next revision label,
    restarts at Draft; previous revision stays visible (spec §4.2)."""
    doc, err = _get_scoped_document(request, ref)
    if err:
        return err
    if doc.doc_type not in ("MR",) + submittals.TO_CLIENT:
        return Response({"detail": "Only MR/MAR use revisions; IR gets a new "
                                   "number quoting the previous IR."}, status=400)
    if doc.is_void:
        return Response({"detail": "Document is void."}, status=400)
    if doc.status == "DRAFT":
        return Response({"detail": "Document is already an editable draft."},
                        status=400)
    if doc.status == "CLOSED":
        return Response({"detail": "Closed documents cannot be amended."}, status=400)
    if not _can(request, doc.doc_type, CREATE_ROLES.get(doc.doc_type, set())):
        return Response({"detail": "Role cannot amend this document."}, status=403)
    # Lock the MR while a PR is being raised against it — amending recreates its
    # lines and would orphan the PR (owner 2026-07-31). Purchasing must finalise
    # or release the PR first, or the new items go on a separate MR.
    if doc.doc_type == "MR":
        from .procurement import mr_live_pr_refs
        pr_refs = mr_live_pr_refs(doc)
        if pr_refs:
            return Response({"detail":
                f"{', '.join(pr_refs)} is being raised against this MR by "
                f"Purchasing — it can't be amended until that's finalised or "
                f"released. For extra items, raise a new MR."}, status=409)

    old_revision = doc.current_revision
    next_label = f"R{int(old_revision.rev_label[1:]) + 1}"
    with transaction.atomic():
        old_revision.is_current = False
        old_revision.save(update_fields=["is_current"])
        # Carry contractor content; the client's outcome belongs to the old
        # revision only — the new round gets a fresh result (spec §4.2)
        carried = dict(old_revision.payload or {})
        for workflow_key in ("client_result", "closure", "acknowledgement"):
            carried.pop(workflow_key, None)
        new_revision = DocumentRevision.objects.create(
            document=doc, rev_label=next_label,
            payload=carried, created_by=request.user,
        )
        # carry lines over unflagged; edits via PATCH mark is_changed (§5.5 r3)
        save_lines(new_revision, [
            {"item_id": line.item_id, "free_text_desc": line.free_text_desc,
             "unit": line.unit,
             "qty_required": line.qty_required, "qty_stock": line.qty_stock,
             "qty_to_order": line.qty_to_order, "priority": line.priority,
             "urgent_reason": line.urgent_reason, "remarks": line.remarks}
            for line in old_revision.lines.all()
        ])
        old_status = doc.status
        doc.current_revision = new_revision
        doc.status = "DRAFT"
        doc.save(update_fields=["current_revision", "status", "updated_at"])
    audit("document", doc.id, "DOC_REVISED", actor=request.user,
          from_state=old_status, to_state="DRAFT",
          detail={"ref": doc.ref, "rev": next_label})
    return Response(_serialize(doc, request), status=201)


@api_view(["POST"])
def lm_edit(request, ref):
    """Purchasing corrects a Loading Manifest (a data-entry fix) after it has
    left Draft but before the site has raised a GRN against it — the manifest
    still drives the GRN's prefilled counts, so the fix must land first
    (owner 2026-07-13). Edits the current revision in place; a GRN closes it."""
    doc, err = _get_scoped_document(request, ref)
    if err:
        return err
    if doc.doc_type != "LM":
        return Response({"detail": "This edit applies to Loading Manifests."},
                        status=400)
    if request.user.role not in ("HO_PURCHASING", "ADMIN"):
        return Response({"detail": "Head-Office Purchasing edits a manifest."},
                        status=403)
    if doc.is_void:
        return Response({"detail": "Document is void."}, status=400)
    if doc.status in ("RECEIVED", "RECEIVED_WITH_SHORTAGE"):
        return Response({"detail": "The site has received this manifest — it "
                                   "can no longer be edited."}, status=400)
    if doc.links_to.filter(link_type="LM_GRN").exists():
        return Response({"detail": "A GRN has already been raised against this "
                                   "manifest — edit is closed. Ask the site to "
                                   "correct it on the GRN."}, status=400)
    revision = doc.current_revision
    with transaction.atomic():
        if isinstance(request.data.get("payload"), dict):
            revision.payload = {**(revision.payload or {}),
                                **request.data["payload"]}
            revision.save(update_fields=["payload"])
        if "lines" in request.data and doc.doc_type in LINE_TYPES:
            revision.lines.all().delete()
            save_lines(revision, request.data["lines"])
        if request.data.get("doc_date"):
            doc.doc_date = request.data["doc_date"]
            doc.save(update_fields=["doc_date", "updated_at"])
    audit("document", doc.id, "LM_EDITED", actor=request.user,
          detail={"ref": doc.ref})
    doc.refresh_from_db()
    return Response(_serialize(doc, request))


@api_view(["POST"])
def lm_load_store(request, ref):
    """Load the site's issued store items (SINs) onto this Loading Manifest so
    they travel with the purchased goods and are received on one GRN
    (owner 2026-07-14, P1B-f3)."""
    doc, err = _get_scoped_document(request, ref)
    if err:
        return err
    if doc.doc_type != "LM":
        return Response({"detail": "This applies to Loading Manifests."},
                        status=400)
    if request.user.role not in ("HO_PURCHASING", "ADMIN"):
        return Response({"detail": "Head-Office Purchasing loads the "
                                   "manifest."}, status=403)
    if doc.is_void or doc.status in ("RECEIVED", "RECEIVED_WITH_SHORTAGE") \
            or doc.links_to.filter(link_type="LM_GRN").exists():
        return Response({"detail": "This manifest can no longer be edited."},
                        status=400)
    from .imports import load_store_issues_onto_lm
    n = load_store_issues_onto_lm(doc, request.user)
    doc.refresh_from_db()
    data = _serialize(doc, request)
    data["loaded_store_lines"] = n
    return Response(data)


# ===== Workflow actions =====


def _transition(doc, new_status):
    allowed = Document.TRANSITIONS[doc.doc_type].get(doc.status, set())
    return new_status in allowed


def _record(doc, action, request, comment="", result=""):
    Approval.objects.create(
        document=doc, revision=doc.current_revision, action=action,
        result=result, actor=request.user, actor_role=request.user.role,
        comment=comment,
    )


def _apply(request, doc, new_status, action, roles=None, pm_gate=False,
           lock_revision=False, pdf_milestone=None, comment=""):
    if pm_gate:
        if not (_is_pm_for(request.user, doc) or
                request.user.role == "ADMIN"):
            return Response({"detail": "Only the project's PM (or the "
                                       "site's PM) can do this."},
                            status=403)
    elif roles is not None and not _can(request, doc.doc_type, roles):
        return Response({"detail": f"Role cannot {action.lower()} this document."},
                        status=403)
    if not _transition(doc, new_status):
        return Response({"detail": f"Cannot {action.lower()} from {doc.status}."},
                        status=400)
    old = doc.status
    with transaction.atomic():
        if lock_revision and doc.current_revision.issued_at is None:
            doc.current_revision.issued_at = timezone.now()
            doc.current_revision.save(update_fields=["issued_at"])
        doc.status = new_status
        doc.save(update_fields=["status", "updated_at"])
        _record(doc, action, request, comment=comment)
    audit("document", doc.id, f"DOC_{action}", actor=request.user,
          from_state=old, to_state=new_status, detail={"ref": doc.ref})
    from .notify import notify_document
    notify_document(doc, request.user)  # alert whoever it now blocks
    if pdf_milestone:
        generate_pdf(doc, doc.current_revision, pdf_milestone)
    return None


@api_view(["POST"])
def document_action(request, ref, action_name):
    doc, err = _get_scoped_document(request, ref)
    if err:
        return err
    if doc.is_void:
        return Response({"detail": "Document is void."}, status=400)
    if doc.doc_type == "SVC":
        # A valuation's actions live on its own endpoint, which the document
        # viewer does not use — so opening one from My Tasks showed a page
        # with nothing to authorise on it, and the signatory had to go and
        # find it three levels down inside the subcontractor panel (owner
        # 2026-08-16). Delegate rather than duplicate the rules.
        from .subcontract import svc_action

        msg = svc_action(doc.subcontract_valuation, action_name, request.user,
                         note=request.data.get("comment", ""))
        if msg:
            return Response({"detail": msg}, status=400)
        doc.refresh_from_db()
        return Response(_serialize(doc, request))
    if doc.doc_type == "PYR":  # dedicated payment-request workflow (§5.9)
        from .payments import pyr_action

        result = pyr_action(request, doc, action_name)
        if isinstance(result, Response):
            return result
        doc.refresh_from_db()
        return Response(_serialize(doc, request))
    handler = {
        "issue": _do_issue, "verify": _do_verify, "void": _do_void,
        "submit": _do_submit, "approve": _do_approve, "return": _do_return,
        "authorise": _do_authorise,
        "withdraw-authorisation": _do_withdraw,
        "send": _do_send, "depart": _do_depart, "count": _do_count,
        "reopen": _do_reopen, "close": _do_close,
        "record-result": _do_record_result, "client-verify": _do_client_verify,
        "acknowledge": _do_acknowledge,
        "ho-review": _do_ho_review, "size-release": _do_size_release,
        "cancel": _do_cancel,
    }.get(action_name)
    if handler is None:
        return Response({"detail": f"Unknown action '{action_name}'."}, status=400)
    comment = request.data.get("comment", "") if hasattr(request, "data") else ""
    result = handler(request, doc, comment)
    if isinstance(result, Response):
        return result
    doc.refresh_from_db()
    return Response(_serialize(doc, request))


def _do_issue(request, doc, comment):
    if doc.doc_type == "DPR" and MIN_DPR_PHOTOS:
        captioned = doc.attachments.filter(kind="PHOTO").exclude(caption="").count()
        if captioned < MIN_DPR_PHOTOS:
            return Response(
                {"detail": f"DPR needs at least {MIN_DPR_PHOTOS} captioned photos "
                           f"to issue ({captioned} attached)."},
                status=400,
            )
    if doc.doc_type == "DMA":
        # The morning allocation is the PM's call — SE may prepare it,
        # but only the project/site PM issues (R5).
        return _apply(request, doc, "ISSUED", "ISSUE", pm_gate=True,
                      lock_revision=True, pdf_milestone="issue",
                      comment=comment)
    if doc.doc_type == "PO" and is_local_credit_po(doc):
        # A local credit order is issued by the Signatory authorising it, not
        # by Purchasing pushing it out — that signature is the commitment. An
        # IMPORT order's PO is not affected: its commitment was authorised on
        # the IPR, so Purchasing still issues it (owner 2026-08-22).
        return Response({"detail": "Send the order for the signatory's "
                                   "approval; approving it issues it."},
                        status=400)
    if doc.doc_type in ("DPR", "TWS", "IR", "PO") + submittals.TO_CLIENT:
        # DPR/TWS issue from DRAFT; IR/MAR issue after the PM gate (§7.1)
        err = _apply(request, doc, "ISSUED", "ISSUE",
                     roles=CREATE_ROLES[doc.doc_type], lock_revision=True,
                     pdf_milestone="issue", comment=comment)
        if err is None and doc.doc_type == "DPR":
            _update_programme_progress(doc, request.user)
            # Unit-based projects: the same work-done rows carry a unit and
            # stage, so issuing the DPR moves the unit board too. Rows without
            # a unit are untouched — the DPR loses nothing (owner 2026-08-23).
            from . import units as _units
            _units.apply_dpr(doc, request.user)
            _post_dpr_consumption(doc, request.user)
            _raise_incident_from_dpr(doc, request.user)
        return err
    return Response({"detail": "Issue applies to DPR/TWS/IR/MAR/PO/DMA."},
                    status=400)


# Order the queue by the kind of decision rather than by the order the code
# happens to add things. A signatory opened My Tasks to find vouchers, import
# orders and valuations interleaved with everything else their role touched,
# so the decisions holding people up were not the ones at the top (owner
# 2026-08-15). Money first; then the goods chain; then the rest. Within a band
# the existing order stands, so nothing else moves.
QUEUE_BANDS = (
    ("payment voucher", "payment request", "salary", "payroll", "valuation",
     "advance", "welfare", "payments pending", "authorised payment",
     "awaiting a payment"),
    ("import", "purchase order", "procurement", "supplier", "store",
     "mrs at head office"),
)


def queue_band(title):
    """Which band a queue group belongs to — lower sorts first."""
    low = title.lower()
    for i, words in enumerate(QUEUE_BANDS):
        if any(w in low for w in words):
            return i
    return len(QUEUE_BANDS)


def queue_amount(ref, doc_type):
    """What a queued document is worth, for the approver reading the list.

    A signatory's queue said "— — Approve the batch or query lines" three
    times over and nothing else: no amount, no payee, nothing to tell one
    voucher from another without opening all three (owner 2026-08-16). The
    phone had this from the start; the desktop did not.
    """
    from .models import Document, PaymentVoucherLine
    if doc_type == "VO":
        from .commercial import variation_by_queue_ref
        v = variation_by_queue_ref(ref)
        return float(abs(v.signed_total)) if v else None
    try:
        d = Document.objects.get(ref=ref)
    except Document.DoesNotExist:
        return None
    if doc_type == "PR":
        from .procurement import pr_grand_total
        return float(pr_grand_total(d))
    if doc_type == "PYR" and hasattr(d, "payment_request"):
        return float(d.payment_request.amount_requested or 0)
    if doc_type == "PV":
        return float(sum((ln.amount or 0) for ln in
                         PaymentVoucherLine.objects.filter(voucher=d)))
    if doc_type == "IPR" and hasattr(d, "import_order"):
        from .imports import ipr_order_total
        return float(ipr_order_total(d.import_order))
    if doc_type == "PO":
        from .procurement import po_credit_total
        total = po_credit_total(d)
        if not total and d.current_revision_id:
            total = sum((ln.amount or 0) for ln in d.current_revision.lines.all())
        return float(total)
    if doc_type == "SVC" and hasattr(d, "subcontract_valuation"):
        from . import subcontract
        return float(subcontract.svc_valuation(d.subcontract_valuation)
                     ["now_due"])
    return None


def queue_currency(ref, doc_type):
    """What currency `queue_amount` is denominated in.

    The approvals list printed "MVR" in front of every figure, hard-coded in
    the template. An import order is priced in the supplier's currency, and a
    payment request or a voucher can be raised in USD — so a signatory was
    shown "MVR 27,129.80" for an order actually worth USD 27,129.80, a figure
    roughly fifteen times larger than it read (owner 2026-08-30).
    """
    from .models import Document, PaymentVoucherLine

    try:
        d = Document.objects.get(ref=ref)
    except Document.DoesNotExist:
        return "MVR"
    if doc_type == "IPR" and hasattr(d, "import_order"):
        return d.import_order.order_currency or "MVR"
    if doc_type == "PYR" and hasattr(d, "payment_request"):
        return d.payment_request.currency or "MVR"
    if doc_type == "PV":
        line = PaymentVoucherLine.objects.filter(voucher=d).first()
        return (line.currency if line else "MVR") or "MVR"
    if doc_type == "SVC" and hasattr(d, "subcontract_valuation"):
        agreement = d.subcontract_valuation.agreement
        return agreement.currency or "MVR"
    # a local purchase is in the currency it was quoted in (owner
    # 2026-10-25); a PO carries its order's
    if doc_type == "PR":
        from .procurement import pr_currency
        return pr_currency(d)
    if doc_type == "PO" and d.current_revision_id:
        return (d.current_revision.payload or {}).get("currency") or "MVR"
    return "MVR"


MONEY_TYPES = ("PR", "PYR", "PV", "IPR", "SVC")


def pending_groups(user):
    """The per-role 'waiting on you' queue (owner, 2026-07-08): each approver's
    landing page lists exactly the documents blocked on them. Plain helper so
    both the desktop endpoint and the mobile queue can reuse it."""
    site_ids = scoped_site_ids(user)
    groups = []

    def scoped(qs):
        return qs.filter(site_id__in=site_ids) if site_ids is not None else qs

    def rows(qs, hint):
        return [{"ref": d.ref, "doc_type": d.doc_type,
                 "site_code": d.site.code, "project_code":
                 d.project.code if d.project else None,
                 "doc_date": d.doc_date, "status": d.status, "hint": hint}
                for d in qs.select_related("site", "project")[:50]]

    def rows_of(docs, hint):
        """Same shape as rows(), for an already-materialised list."""
        return [{"ref": d.ref, "doc_type": d.doc_type,
                 "site_code": d.site.code, "project_code":
                 d.project.code if d.project else None,
                 "doc_date": d.doc_date, "status": d.status, "hint": hint}
                for d in docs[:50]]

    def add(title, items):
        if items:
            groups.append({"title": title, "items": items})

    base = Document.objects.filter(is_void=False).order_by("doc_date", "id")
    # OT waiting on the PM: one line per site, with what it costs. A queue
    # that lists documents only would never show it (owner 2026-09-03).
    if user.role in ("PM", "ADMIN"):
        from .views_hr import ot_pending_summary
        ot_items = []
        for site in Site.objects.filter(status=Site.Status.ACTIVE).order_by(
                "code"):
            if user.role != "ADMIN" and not site.is_current_pm(user):
                continue
            p = ot_pending_summary(site)
            if not p["rows"]:
                continue
            money = " · ".join(f"{c['currency']} {c['amount']:,.2f}"
                               for c in p["cost"]) or "no OT rate set"
            ot_items.append({
                "ref": f"OT-{site.code}", "doc_type": "OT",
                "site_code": site.code, "site_id": site.id,
                "project_code": "", "status": "AWAITING",
                # the card ages an item by this; for OT it is the oldest
                # day still waiting
                "doc_date": p["oldest_day"],
                "rows": p["rows"], "days": p["days"],
                "oldest_day": p["oldest_day"], "hours": str(p["hours"]),
                "cost": p["cost"],
                "hint": (f"{p['rows']} row(s) over {p['days']} day(s) · "
                         f"{money} — approve on the OT tab"),
            })
        add("OT awaiting approval", ot_items)
    if user.role in ("PM", "ADMIN"):
        mine = [d for d in scoped(base.filter(
                    doc_type__in=submittals.PM_GATED,
                    status="SUBMITTED"))
                .select_related("site", "project", "current_revision")
                if user.role == "ADMIN" or _is_pm_for(user, d)]
        add("To approve — submitted MR / IR / MAR",
            [{"ref": d.ref, "doc_type": d.doc_type, "site_code": d.site.code,
              "project_code": d.project.code if d.project else None,
              "doc_date": d.doc_date, "status": d.status,
              "hint": "PM approval"} for d in mine])
        pyrs = [d for d in scoped(base.filter(
                    doc_type="PYR", status="SUBMITTED",
                    payment_request__origin="SITE"))
                .select_related("site")
                if user.role == "ADMIN" or _is_pm_for(user, d)]
        add("To approve — submitted payment requests",
            [{"ref": d.ref, "doc_type": "PYR", "site_code": d.site.code,
              "project_code": None, "doc_date": d.doc_date,
              "status": d.status, "hint": "PM approval"} for d in pyrs])
        pmrs = [d for d in scoped(base.filter(doc_type="PMR",
                                              status="SUBMITTED"))
                .select_related("site", "project", "current_revision")
                if user.role == "ADMIN" or _is_pm_for(user, d)]
        add("To approve — submitted import requests (PMR)",
            [{"ref": d.ref, "doc_type": "PMR", "site_code": d.site.code,
              "project_code": d.project.code if d.project else None,
              "doc_date": d.doc_date, "status": d.status,
              "hint": "PM approval"} for d in pmrs])
        dprs = [d for d in scoped(base.filter(doc_type="DPR",
                                              status="ISSUED"))
                .select_related("site", "project", "current_revision")
                if user.role == "ADMIN" or _is_pm_for(user, d)]
        add("To verify — issued DPRs",
            [{"ref": d.ref, "doc_type": "DPR", "site_code": d.site.code,
              "project_code": d.project.code if d.project else None,
              "doc_date": d.doc_date, "status": d.status,
              "hint": "PM verification"} for d in dprs])
        dmas = [d for d in scoped(base.filter(doc_type="DMA",
                                              status="DRAFT"))
                .select_related("site")
                if user.role == "ADMIN" or _is_pm_for(user, d)]
        add("To issue — morning manpower allocations",
            [{"ref": d.ref, "doc_type": "DMA", "site_code": d.site.code,
              "project_code": None, "doc_date": d.doc_date,
              "status": d.status, "hint": "PM issues the allocation"}
             for d in dmas])
        scas = [d for d in scoped(base.filter(doc_type="SCA",
                                              status="SUBMITTED"))
                .select_related("site", "project", "current_revision")
                if user.role == "ADMIN" or _is_pm_for(user, d)]
        add("To approve — submitted subcontract agreements",
            [{"ref": d.ref, "doc_type": "SCA", "site_code": d.site.code,
              "project_code": d.project.code if d.project else None,
              "doc_date": d.doc_date, "status": d.status,
              "hint": "PM approval"} for d in scas])
        add("To verify — submitted subcontract valuations",
            rows(scoped(base.filter(doc_type="SVC", status="SUBMITTED")),
                 "PM verifies the certified quantities"))
    if user.role in ("DIRECTOR", "ADMIN"):
        add("To award — submitted PRs",
            rows(scoped(base.filter(doc_type="PR", status="SUBMITTED")),
                 "Director approval awards the suppliers"))
        add("To approve — PM-approved payment requests",
            rows(scoped(base.filter(doc_type="PYR", status="PM_APPROVED")),
                 "Director approval of the requisition"))
        # HR advances / welfare (owner 2026-08-08) DO wait on the Director — a PD
        # gate before the voucher, no PM. Kept separate from onboarding PYRs
        # (no PD layer). Central PYRs have no site, so build rows by hand.
        hr_pyrs = base.filter(doc_type="PYR", status="SUBMITTED",
                              payment_request__origin="HR").select_related("site")
        add("To approve — HR payment requests (advances / welfare)",
            [{"ref": d.ref, "doc_type": "PYR",
              "site_code": d.site.code if d.site_id else "HO",
              "project_code": None, "doc_date": d.doc_date, "status": d.status,
              "hint": "Director (PD) approval"} for d in hr_pyrs])
        # A Head-Office request waiting at SUBMITTED is the Director's. Two
        # kinds, and the row must say which: one over the document threshold
        # with no bill (approving agrees to pay without one), and an old
        # request from before Head-Office requests cleared straight to a
        # voucher. The first version of this band called them all "no
        # supporting document", which two of the three were not
        # (owner 2026-09-30).
        from .payments import needs_doc_override
        waiting = list(base.filter(doc_type="PYR", status="SUBMITTED").exclude(
            payment_request__origin__in=("SITE", "HR")).select_related(
            "site", "payment_request"))

        def ho_row(d, hint):
            return {"ref": d.ref, "doc_type": "PYR",
                    "site_code": d.site.code if d.site_id else "HO",
                    "project_code": None, "doc_date": d.doc_date,
                    "status": d.status, "hint": hint}
        add("To approve — payment requests with no supporting document",
            [ho_row(d, "Over the document limit with no bill — approve to "
                       "pay without one")
             for d in waiting if needs_doc_override(d, d.payment_request)])
        add("To approve — Head Office payment requests",
            [ho_row(d, "Waiting for Director approval — approve to send it "
                       "to Finance, or return it")
             for d in waiting
             if not needs_doc_override(d, d.payment_request)])
        # (Other non-site PYRs — CENTRAL/FINANCE/ONBOARDING/COMMERCIAL — clear
        # straight to Finance's voucher, no Director step, owner 2026-08-05.)
        add("To size & release — reviewed import requests (PMR)",
            rows(scoped(base.filter(doc_type="PMR", status="HO_REVIEWED")),
                 "Size the order (MOQ) and release to sourcing"))
        add("To activate — PM-approved subcontract agreements",
            rows(base.filter(doc_type="SCA", status="PM_APPROVED"),
                 "Director activation of the agreement"))
        add("To approve — verified subcontract valuations",
            rows(base.filter(doc_type="SVC", status="PM_VERIFIED"),
                 "Director approval of the valuation"))
        add("To approve — onboarding requests (expat mobilisation)",
            rows(scoped(base.filter(doc_type="OBR", status="SUBMITTED")),
                 "Director approval to mobilise"))
        add("To sign off — procurement schedules",
            rows(scoped(base.filter(doc_type="PSC", status="CONFIRMED")),
                 "Director signs off the schedule baseline"))
        # An amendment changes an order the supplier already holds, so the
        # Director sees every one (owner 2026-08-13).
        add("To approve — purchase order amendments",
            rows(scoped(base.filter(doc_type="PO",
                                    status="AMENDMENT_PENDING")),
                 "Approve the revised order, or reject and the issued one "
                 "stands"))
        # A variation order waits on the Director's INTERNAL approval before
        # the QS may send it to the Employer (owner 2026-08-22). A Variation
        # is not a Document, so it is listed by hand; the ref is
        # "<project code> VO-NN", which the viewers resolve back.
        from .models import Variation as _Vo
        vos = (_Vo.objects.filter(status="PD_PENDING")
               .select_related("project__site").order_by("project__code",
                                                          "seq"))
        add("To approve — variation orders (internal)", [
            {"ref": f"{v.project.code} {v.ref}", "doc_type": "VO",
             "site_code": v.project.site.code if v.project.site_id else "",
             "project_code": v.project.code, "project_id": v.project_id,
             "vo_id": v.id,
             "doc_date": v.ref_date or v.created_at.date(),
             "status": v.status,
             "hint": "Approve the priced draft, then the QS sends it to the "
                     "Employer"} for v in vos])
    if user.role in ("DIRECTOR", "ADMIN"):
        # A price does not leave the building on the QS's say-so: the
        # Director reviews it, then a signatory clears it (owner 2026-09-09).
        add("To review — tender prices",
            rows(base.filter(doc_type="TDR", status="PD_REVIEW"),
                 "Review the offered price before it goes to the client"))
    if user.role in ("SIGNATORY", "ADMIN"):
        add("To clear — tender prices",
            rows(base.filter(doc_type="TDR", status="SIGNATORY_REVIEW"),
                 "Clear the offer to go to the client"))
    if user.role in ("DIRECTOR", "QS", "ADMIN"):
        # QS shares the Director's overseas-procurement authority (owner
        # 2026-07-12): both award a submitted import order. IPRs are global.
        add("To award — submitted import orders (IPR)",
            rows(base.filter(doc_type="IPR", status="SUBMITTED"),
                 "Award the overseas order (Director / QS)"))
    from .models import ImportChargeCorrection

    def correction_rows(status):
        # `status` is the CORRECTION's, not the order's. Carrying the order's
        # status here made the row look like an ordinary authorised IPR — it
        # matched nothing actionable, so the phone dropped it and the desktop
        # opened a screen with no correction on it (owner 2026-08-15).
        return [{"ref": c.order.document.ref, "doc_type": "IPR",
                 "site_code": c.order.document.site.code, "project_code": None,
                 "doc_date": c.order.document.doc_date,
                 "status": status,
                 "correction_id": c.id,
                 "hint": f"Charge correction: {c.reason}"[:120]}
                for c in ImportChargeCorrection.objects.filter(status=status)
                .select_related("order__document__site")[:50]]
    if user.role in ("DIRECTOR", "QS", "ADMIN"):
        add("To approve — import order charge corrections",
            correction_rows("PENDING_DIRECTOR"))
    if user.role in ("SIGNATORY", "ADMIN"):
        add("To authorise — import order charge corrections",
            correction_rows("PENDING_SIGNATORY"))
    if user.has_role("ACCOUNTANT") or user.role == "ADMIN":
        # The accountant checks a submitted voucher before the signatory
        # sees it (owner 2026-11-16)
        add("To check — payment vouchers",
            [{"ref": pv.ref, "doc_type": "PV", "site_code": "—",
              "project_code": None, "doc_date": pv.doc_date,
              "status": pv.status,
              "hint": "Check the voucher on to the signatory, or return it"}
             for pv in base.filter(doc_type="PV", status="SUBMITTED")[:50]])
    if user.role in ("SIGNATORY", "ADMIN"):
        # The appointment sign-off had a queue of its own inside the
        # onboarding module, so it reached neither My Tasks nor the phone and
        # the signatory had to go looking for it (owner 2026-08-15).
        from .onboarding import cases_to_sign_off
        add("To sign off — onboarding appointments",
            [{"ref": c["case_ref"], "doc_type": "OBR", "site_code": "—",
              "project_code": None, "doc_date": None,
              "status": "IN_PROGRESS",
              "hint": f"{c['candidate_name']} — {c['position'] or 'appointment'}"
                      " · signing stamps the letters"}
             for c in cases_to_sign_off(user)[:50]])
        # Signatory approves whole Payment Vouchers (M6d), not each doc —
        # the ones the accountant has checked, or, while the company has no
        # accountant, the ones submitted (owner 2026-11-16)
        from .vouchers import check_required
        sig_states = ("CHECKED",) if check_required() else ("CHECKED",
                                                              "SUBMITTED")
        add("To approve — payment vouchers",
            [{"ref": pv.ref, "doc_type": "PV", "site_code": "—",
              "project_code": None, "doc_date": pv.doc_date,
              "status": pv.status,
              "hint": "Approve the batch or query lines"}
             for pv in base.filter(doc_type="PV",
                                   status__in=sig_states)[:50]])
        # …and authorises Director-approved import orders (the commitment;
        # placing the order is not a payment, so it carries no voucher)
        add("To authorise — approved import orders (IPR)",
            rows(base.filter(doc_type="IPR", status="APPROVED"),
                 "Authorise the order — posts the MVR commitment"))
        add("To authorise — approved subcontract valuations",
            rows(base.filter(doc_type="SVC", status="DIRECTOR_APPROVED"),
                 "Authorise — commits the cost, raises the payable"))
        # A local purchase order is the same kind of decision: a commitment
        # signed on the order, not a payment on a voucher (owner 2026-08-22).
        add("To authorise — purchase orders",
            rows(base.filter(doc_type="PO", status="SUBMITTED"),
                 "Approve to place the order — commits the cost and raises "
                 "the payable"))
    if user.role in ("HO_PURCHASING", "ADMIN"):
        add("To confirm — procurement schedules",
            rows(scoped(base.filter(doc_type="PSC", status="SUBMITTED")),
                 "Validate suppliers / lead times, then confirm to the Director"))
        add("To action — MRs at Head Office",
            rows(scoped(base.filter(
                doc_type="MR",
                status__in=["SENT_TO_HO", "PARTIALLY_ORDERED"])),
                 "Raise PR or plan loading"))
        # Purchasing tracks its own orders end to end: what has come back to
        # be corrected, and what is sitting with the signatory (owner
        # 2026-08-22).
        # Local credit orders go for signature; an import order's PO was
        # already authorised on its IPR, so Purchasing just issues it.
        draft_pos = list(scoped(base.filter(doc_type="PO", status="DRAFT"))
                         .select_related("site", "project", "current_revision"))
        local = [d for d in draft_pos if is_local_credit_po(d)]
        imported = [d for d in draft_pos if d not in local]
        # A local order goes for signature the moment the Director awards the
        # PR, so this band holds only the ones that came back — returned by
        # the signatory, or pulled back to be corrected (owner 2026-09-06).
        add("To send for approval — returned POs",
            rows_of(local, "Correct the order, then send it back to the "
                           "signatory"))
        add("To issue — import purchase orders",
            rows_of(imported, "Issue to the overseas supplier"))
        add("With the signatory — POs awaiting approval",
            rows(scoped(base.filter(doc_type="PO", status="SUBMITTED")),
                 "Approved orders issue to the supplier"))
        add("To review — PM-approved import requests (PMR)",
            rows(scoped(base.filter(doc_type="PMR", status="PM_APPROVED")),
                 "Review the requirement before the Director sizes it"))
        add("To order — sized & released import requests (PMR)",
            rows(base.filter(doc_type="PMR",
                             status__in=("SIZED_RELEASED", "SOURCING")),
                 "Raise the overseas order (IPR) for this requirement"))
    if user.role in ("FINANCE", "HO_PURCHASING", "ADMIN"):
        add("Payments pending — authorised PRs",
            rows(scoped(base.filter(doc_type="PR",
                                    status__in=("AUTHORISED",
                                                "PAYMENT_PROCESSING"))),
                 "Record vendor payments / PO refs"))
    # Draft salary verification (owner 2026-08-12): a run waits on the site
    # PM, then the PD. PayrollRun isn't a Document, so it's added by hand.
    from .models import PayrollRun

    def payroll_rows(runs, hint):
        # run_id matters: a run is not a Document, so the queue's `ref` is a
        # label, not something the document viewer can open. The UI needs the
        # id to open the run itself — and the id is also what makes each row
        # unique, since two sites' runs for the same month share a ref.
        return [{"ref": f"Payroll {r.year}-{r.month:02d}",
                 "run_id": r.id,
                 "doc_type": "PAY",
                 "site_code": r.site.code if r.site_id else "USD · all sites",
                 "project_code": None, "doc_date": r.created_at.date(),
                 "status": r.status, "hint": hint} for r in runs]
    if user.role in ("PM", "ADMIN"):
        mine = [r for r in PayrollRun.objects.filter(status="PM_REVIEW")
                .select_related("site")
                if user.role == "ADMIN" or r.site_id and r.site.is_current_pm(user)]
        add("To verify — site salary drafts", payroll_rows(
            mine, "Check your site's days, OT and Fridays, then verify"))
    # Worker fines wait on the site PM (the Director for head office or a
    # site with no PM). Not Documents: fine_id opens the site's fines tab.
    if user.role in ("PM", "DIRECTOR", "ADMIN"):
        from .fines import pending_for
        add("To approve — worker fines", [{
            "ref": f.ref, "fine_id": f.id, "doc_type": "FINE",
            "site_code": f.site.code, "project_code": None,
            "doc_date": f.violation_date, "status": "PENDING",
            "amount": f.amount, "currency": "MVR",
            "hint": (f"{f.employee.emp_no} {f.employee.full_name} · "
                     f"{f.offence.name if f.offence_id else f.get_category_display()}")[:120],
        } for f in pending_for(user)[:50]])
    # Warning notices (owner 2026-10-26): the PM approves; the site serves
    # an approved one and uploads the signed copy within 48 hours.
    from . import hse_warnings
    if user.role in ("PM", "DIRECTOR", "ADMIN"):
        add("To approve — warning notices", [{
            "ref": w.ref, "warning_id": w.id, "doc_type": "WARNING",
            "site_code": w.site.code, "project_code": None,
            "doc_date": w.event_date, "status": "PENDING",
            "hint": (f"{w.employee.emp_no} {w.employee.full_name} · "
                     f"{w.get_level_display()}")[:120],
        } for w in hse_warnings.pending_for(user)[:50]])
    # Safety inductions (SP-HSE-F01): the PM verifies a signed session; a
    # printed sheet with no signed copy after 48 hours is the site's to chase.
    from . import hse_inductions
    add("To verify — safety inductions", [{
        "ref": s.ref, "induction_id": s.id, "doc_type": "INDUCTION",
        "site_code": s.site.code, "project_code": None,
        "doc_date": s.held_on, "status": "SIGNED",
        "hint": f"Signed sheet uploaded · trained by {s.trainer_name}"[:120],
    } for s in hse_inductions.to_verify(user)[:50]])
    add("To upload — signed induction sheets", [{
        "ref": s.ref, "induction_id": s.id, "doc_type": "INDUCTION",
        "site_code": s.site.code, "project_code": None,
        "doc_date": s.held_on, "status": "PRINTED",
        "hint": "Printed over 48 hours ago — upload the signed copy",
    } for s in hse_inductions.unsigned_for(user)[:50]])
    # Work checklists (QA/QC): a signed sheet waits on QA/QC or the site's
    # PM; a sheet printed over 48 hours ago with nothing uploaded is the
    # site team's to chase.
    from . import work_checklists
    add("To verify — work checklists", [{
        "ref": c.document.ref, "checklist_id": c.id, "doc_type": "QC",
        "site_code": c.document.site.code,
        "project_code": (c.document.project.code
                         if c.document.project_id else None),
        "doc_date": c.document.doc_date, "status": "SIGNED",
        "hint": (f"{c.work_name} · {c.location} · "
                 f"{c.get_result_display()}")[:120],
    } for c in work_checklists.to_verify(user)[:50]])
    add("To upload — signed work checklists", [{
        "ref": c.document.ref, "checklist_id": c.id, "doc_type": "QC",
        "site_code": c.document.site.code,
        "project_code": (c.document.project.code
                         if c.document.project_id else None),
        "doc_date": c.document.doc_date, "status": "PRINTED",
        "hint": (f"{c.work_name} · {c.location} — printed over 48 hours "
                 "ago, upload the signed sheet")[:120],
    } for c in work_checklists.unsigned_for(user)[:50]])
    add("To serve — warning notices (signed copy not uploaded)", [{
        "ref": w.ref, "warning_id": w.id, "doc_type": "WARNING",
        "site_code": w.site.code, "project_code": None,
        "doc_date": w.event_date, "status": "APPROVED",
        "hint": (f"{w.employee.emp_no} {w.employee.full_name} · print, "
                 "serve, upload the signed copy")[:120],
    } for w in hse_warnings.unserved_for(user)[:50]])
    if user.role in ("DIRECTOR", "ADMIN"):
        add("To approve — salary drafts", payroll_rows(
            PayrollRun.objects.filter(status="PD_REVIEW").select_related("site"),
            "Director approval before HR locks the payroll"))
    if user.role in ("FINANCE", "ADMIN"):
        # Finance builds vouchers from Director-approved requisitions and
        # pays authorised ones (M6d)
        from .vouchers import awaiting_voucher

        awaiting = awaiting_voucher()
        if awaiting:
            add("Awaiting a payment voucher",
                [{"ref": d.ref, "doc_type": d.doc_type,
                  "site_code": d.site.code, "project_code": None,
                  "doc_date": d.doc_date, "status": d.status,
                  "hint": "Add to a payment voucher for the signatory"}
                 for d in awaiting[:50]])
        add("To pay — authorised payment requests",
            rows(scoped(base.filter(doc_type="PYR", status="AUTHORISED")),
                 "Execute payment and record the reference"))
    # Questions put to me on a document, waiting for an answer (owner
    # 2026-10-07). Not a gate: the document moves on without them.
    from .discussion import open_followups
    asks = open_followups(user)
    if asks:
        groups.append({"title": "To answer — questions put to you",
                       "items": asks})
    # Sickness reports nobody has attended to yet (SOP-HR-04: every
    # complaint acted on the same day). Not a document; opens the case.
    from .health import to_attend_items
    sick = to_attend_items(user)
    if sick:
        groups.append({"title": "Health — sickness reports to attend",
                       "items": sick})
    for g in groups:
        for it in g["items"]:
            if it.get("doc_type") in MONEY_TYPES and "amount" not in it:
                it["amount"] = queue_amount(it["ref"], it["doc_type"])
            if it.get("amount") is not None and "currency" not in it:
                it["currency"] = queue_currency(it["ref"], it["doc_type"])
    return sorted(groups, key=lambda g: queue_band(g["title"]))


@api_view(["GET"])
def approvals_pending(request):
    groups = pending_groups(request.user)
    # staff requests sit on My Tasks too, so they count on its badge — a
    # Signatory lands on Payment Vouchers and would not see a loan waiting
    # (owner 2026-11-01)
    from .staff_requests import queue_for
    return Response({"groups": groups,
                     "total": sum(len(g["items"]) for g in groups)
                     + queue_for(request.user).count()})


@api_view(["GET"])
def dma_prefill(request):
    """Task rows for the morning allocation, pulled from the TWSs scheduled
    FOR the given day (issued the previous evening, any project) (R5)."""
    site_id = request.GET.get("site")
    day = request.GET.get("date") or date.today().isoformat()
    site_ids = scoped_site_ids(request.user)
    if site_ids is not None and int(site_id or 0) not in site_ids:
        return Response({"detail": "Not allocated to this site."}, status=403)
    rows = []
    tws_qs = Document.objects.filter(
        doc_type="TWS", site_id=site_id, doc_date=day, is_void=False,
        status__in=("ISSUED", "ACKNOWLEDGED"),
    ).select_related("project", "current_revision")
    for tws in tws_qs:
        fallback = tws.project.code if tws.project else ""  # legacy TWS
        for a in (tws.current_revision.payload or {}).get("activities", []):
            rows.append({
                "task": a.get("activity", ""), "location": a.get("location", ""),
                "category": a.get("trade", ""), "workers": "",
                "remarks": "", "project": a.get("project") or fallback,
                "source": tws.ref,
            })
    return Response({
        "tasks": rows,
        "tws_refs": [t.ref for t in tws_qs],
    })


def _raise_incident_from_dpr(doc, actor):
    """The daily report's safety checkbox used to notify nobody and escalate
    to nothing — it lived in an unvalidated blob, so a malformed report read
    as "no accident" and you could not count incidents without reading every
    DPR by hand (conformance audit 2026-08-28).

    Ticking it now OPENS A REAL INCIDENT: reported, numbered, notified, and
    waiting for an investigation. The site team writes nothing extra; the
    details they already typed become the description."""
    from . import hse

    payload = doc.current_revision.payload or {}
    safety = payload.get("safety")
    if not isinstance(safety, dict) or not safety.get("incident"):
        return None
    # Already raised from this report (a re-issue) — don't duplicate.
    existing = Document.objects.filter(
        doc_type="INC", site=doc.site,
        safety_incident__isnull=False).filter(
        safety_incident__description__startswith=f"[{doc.ref}]").first()
    if existing is not None:
        return existing
    details = (safety.get("details") or "").strip()
    incident, err = hse.create_incident(
        site=doc.site,
        data={
            # Kind and severity are unknown from a checkbox. It opens as a
            # near miss so that nothing is overstated, and the investigation
            # corrects it — an incident that exists gets classified, one that
            # was never raised does not.
            "kind": "NEAR_MISS", "severity": "MEDIUM",
            "occurred_at": timezone.now(),
            "location": "",
            "description": f"[{doc.ref}] {details or 'Reported on the daily report — no detail given.'}",
            "immediate_action": "",
        },
        user=actor, project=doc.project)
    if err:                                 # pragma: no cover - defensive
        log.error("could not raise an incident from %s: %s", doc.ref, err)
        return None
    link_documents(doc, incident.document, "DPR_INC")
    audit("document", doc.id, "INCIDENT_RAISED_FROM_DPR", actor=actor,
          detail={"incident": incident.document.ref})
    return incident.document


def _update_programme_progress(doc, actor):
    """Issued DPR work-done rows carry cumulative %-to-date per programme
    activity — roll each row into ITS OWN project's programme (R8: the
    DPR is site-wide; rows are tagged per project)."""
    for row in (doc.current_revision.payload or {}).get("work_done", []):
        activity_id = row.get("activity_id")
        todate = row.get("progress_todate")
        if not activity_id or todate in (None, ""):
            continue
        try:
            activity = ProgrammeActivity.objects.select_related("project") \
                .get(pk=activity_id, project__site_id=doc.site_id)
        except ProgrammeActivity.DoesNotExist:
            continue
        new_value = max(min(float(todate), 100), 0)
        if float(activity.progress) == new_value:
            continue
        old_value = float(activity.progress)
        activity.progress = new_value
        activity.progress_updated_from = doc
        fields = ["progress", "progress_updated_from"]
        # When work really started and finished, taken from the report that
        # says so rather than typed a second time somewhere else. Nobody
        # remembers to set an actual date; everybody files the DPR (owner
        # 2026-08-29). First reported progress = it had started that day;
        # reaching 100% = it finished. Both can be corrected by hand
        # afterwards, and neither is overwritten once set — a later DPR
        # dropping back below 100 does not un-finish the work.
        if new_value > 0 and activity.actual_start is None:
            activity.actual_start = doc.doc_date
            fields.append("actual_start")
        if new_value >= 100 and activity.actual_finish is None:
            activity.actual_finish = doc.doc_date
            fields.append("actual_finish")
        activity.save(update_fields=fields)
        audit("programme_activity", activity.id, "PROGRESS_UPDATED",
              actor=actor, from_state=str(old_value), to_state=str(new_value),
              detail={"dpr": doc.ref, "activity": activity.name[:80],
                      "actual_start": str(activity.actual_start or ""),
                      "actual_finish": str(activity.actual_finish or "")})


def _post_dpr_consumption(doc, actor):
    """Issued DPR key-material rows loaded from stock carry an item_id and a
    'consumed' figure — post each as an ISSUE so the site stock balance stays
    live from daily reporting. Idempotent: skips if this DPR already posted."""
    from . import stock
    from .models import StockMovement

    if StockMovement.objects.filter(document=doc,
                                    kind=StockMovement.Kind.ISSUE).exists():
        return  # already posted (guards a re-run of the issue transition)
    for row in (doc.current_revision.payload or {}).get("materials", []):
        item_id = row.get("item_id")
        consumed = row.get("consumed")
        if not item_id or consumed in (None, "", 0, "0"):
            continue
        try:
            qty = float(consumed)
        except (TypeError, ValueError):
            continue
        if qty <= 0:
            continue
        try:
            item = Item.objects.get(pk=item_id)
        except Item.DoesNotExist:
            continue
        # Attribute consumption to the row's project tag (owner 2026-08-11:
        # BOM variance reads project-tagged issues; the DPR row's existing
        # phase-2 tag is a project CODE, blank = general works). DPRs are
        # site-wide, so doc.project is never set.
        project = None
        if row.get("project"):
            project = Project.objects.filter(
                code=row["project"], site=doc.site).exclude(
                status="CLOSED").first()
        stock.consume(doc.site, item, qty, project=project, document=doc,
                      actor=actor, movement_date=doc.doc_date,
                      reason=f"Consumed — DPR {doc.ref}")


def _provisional_items(doc):
    """Descriptions of still-provisional catalogue items on an order — site
    additions HO hasn't reviewed yet. Nothing may be ordered until HO approves
    the spelling/category (owner 2026-07-14)."""
    def scan(lines):
        return [ln.item for ln in lines
                if getattr(ln, "item", None) and ln.item.is_provisional
                and getattr(ln, "fulfil_source", "") != "STORE"]
    if doc.doc_type == "IPR":
        return scan(doc.import_order.lines.select_related("item").all())
    if doc.doc_type == "PR":
        out = []
        for link in doc.links_from.filter(link_type="MR_PR") \
                .select_related("to_document__current_revision"):
            rev = link.to_document.current_revision
            if rev:
                out += scan(rev.lines.select_related("item").all())
        return out
    return []


def _do_submit(request, doc, comment):
    roles = {"MR": {"SITE_ADMIN", "SITE_ENGINEER", "PM"},
             "PR": {"HO_PURCHASING"},
             "IR": {"SITE_ENGINEER", "PM"},
             "MAR": {"SITE_ENGINEER", "PM"},
             "SD": {"SITE_ENGINEER", "PM"},
             "MS": {"SITE_ENGINEER", "PM"},
             "PMR": {"SITE_ENGINEER", "SITE_ADMIN", "PM"},
             "SCA": {"SITE_ADMIN", "SITE_ENGINEER", "PM"},
             "PO": {"HO_PURCHASING"},
             "IPR": {"HO_PURCHASING"},
             # Every submittal is submitted by whoever may raise it. Spelling
             # the family out here is what stranded the civil types in DRAFT
             # for a day — they were created and rendered, but no verb knew
             # them (owner 2026-08-30).
             **{t: CREATE_ROLES[t] for t in submittals.TO_CLIENT
                if t in CREATE_ROLES}}.get(doc.doc_type)
    if roles is None:
        return Response({"detail": "Submit applies to MR/PR/IR/MAR/PMR/SCA/"
                                   "PO/IPR."}, status=400)
    if doc.doc_type == "PO" and not is_local_credit_po(doc):
        return Response({"detail": "This order came from an import request — "
                                   "issue it to the supplier directly."},
                        status=400)
    if (doc.doc_type == "SCA" and doc.subcontract_agreement.basis != "DAYWORK"
            and not doc.subcontract_agreement.items.exists()):
        # A day-work agreement has no scope lines by design — its men are
        # priced off their own records (owner 2026-09-12, SCA-SJR-001).
        return Response({"detail": "Add at least one scope line before "
                                   "submitting."}, status=400)
    if doc.doc_type == "PR" and doc.quotations.exists():
        # one purchase currency per request (owner 2026-10-25)
        from .procurement import mixed_currency_error
        if (msg := mixed_currency_error(doc)):
            return Response({"detail": msg}, status=400)
        # Coverage tally (R2): every MR line quoted AND awarded, or an
        # explicit override with a reason.
        rows = pr_coverage_data(doc)
        uncovered = [r["description"] for r in rows if not r["covered"]]
        unawarded = [r["description"] for r in rows
                     if r["covered"] and not r["awarded"]]
        if (uncovered or unawarded) and not request.data.get("allow_uncovered"):
            return Response({
                "detail": "MR lines are not fully quoted/awarded. Match and "
                          "award them, or resubmit with allow_uncovered and "
                          "a reason in the comment.",
                "uncovered": uncovered, "unawarded": unawarded,
            }, status=400)
        if (uncovered or unawarded) and not comment.strip():
            return Response({"detail": "A reason is required to submit with "
                                       "uncovered MR lines."}, status=400)
        # Vendor summary always reflects the quotes at submit time
        sync_pr_vendor_rows(doc)
    if doc.doc_type in ("PR", "IPR"):
        items = _provisional_items(doc)
        pending = sorted({i.description for i in items})
        if pending:
            detail = ("These items are pending catalogue approval — HO "
                      "Purchasing must approve them (Items page) before "
                      "ordering: " + ", ".join(pending[:20]))
            # Discontinued while still pending: the Items page lists live
            # items, so the item cannot be found to approve and the request
            # was stuck with a message that pointed nowhere (PR-585,
            # 2026-12-24 — Discontinue sits beside Approve).
            hidden = sorted({i.description for i in items if not i.is_active})
            if hidden:
                detail += (". Discontinued while still pending, so not "
                           "listed there until Show discontinued is ticked: "
                           + ", ".join(hidden[:20])
                           + " — approve them to order them")
            return Response({
                "detail": detail, "provisional_items": pending,
                "discontinued_items": hidden}, status=400)
    return _apply(request, doc, "SUBMITTED", "SUBMIT", roles=roles,
                  comment=comment)


def _do_approve(request, doc, comment):
    if doc.doc_type in submittals.PM_GATED:  # PM gate
        return _apply(request, doc, "PM_APPROVED", "APPROVE", pm_gate=True,
                      comment=comment)
    if doc.doc_type == "SCA":  # subcontractor module: PM then Director
        if doc.status == "SUBMITTED":
            return _apply(request, doc, "PM_APPROVED", "APPROVE", pm_gate=True,
                          comment=comment)
        return _apply(request, doc, "APPROVED", "APPROVE", roles={"DIRECTOR"},
                      comment=comment)
    if doc.doc_type == "PR":  # Director approval = award (§5.7); NO
        # commitment or PO here — a signatory authorises next (§6C.2, M6c)
        err = _apply(request, doc, "APPROVED", "APPROVE",
                     roles={"DIRECTOR"}, lock_revision=True,
                     pdf_milestone="approved", comment=comment)
        if err is None:
            on_pr_approved(doc, request.user)
        return err
    if doc.doc_type == "IPR":  # Director/QS awards the order; commitment is next
        # (a signatory authorises the order directly, §6C.2). QS has the same
        # overseas-procurement authority as the Director (owner 2026-07-14).
        err = _apply(request, doc, "APPROVED", "APPROVE",
                     roles={"DIRECTOR", "QS"}, comment=comment)
        if err is None:
            from .imports import advance_linked_pmrs
            advance_linked_pmrs(doc, "ORDERED", request.user)
        return err
    return Response({"detail": "Approve applies to MR/PR/IR/MAR/IPR."},
                    status=400)


def _do_authorise(request, doc, comment):
    """A signatory authorises an order — the commitment point. No Payment
    Voucher is raised here: vouchers are strictly for payments, and placing an
    order is not a payment. An overseas TT is vouchered later when it is paid;
    a local credit order becomes a payable Finance settles when it falls due.

    Covers the import order (IPR) and, since 2026-08-22, the local purchase
    order (PO) — which used to be signed inside Finance's voucher, holding
    every order behind a payment run. A PYR is still authorised on a voucher:
    that one really is a payment.
    """
    if doc.doc_type == "PO":
        if not is_local_credit_po(doc):
            return Response({"detail": "This order came from an import "
                                       "request — it is authorised on the "
                                       "IPR, not here."}, status=400)
        if doc.status != "SUBMITTED":
            return Response({"detail": "Only an order sent for approval can "
                                       "be authorised."}, status=400)
        # Resolve what this order commits BEFORE moving it, so a broken link
        # cannot leave an order issued with nothing booked behind it.
        _pr, _ln, msg = po_commitment(doc)
        if msg:
            return Response({"detail": msg}, status=400)
        err = _apply(request, doc, "ISSUED", "AUTHORISE",
                     roles={"SIGNATORY"}, lock_revision=True,
                     pdf_milestone="issue", comment=comment)
        if err is not None:
            return err
        msg = issue_po(doc, request.user)
        if msg:
            return Response({"detail": msg}, status=400)
        return None
    if doc.doc_type == "IPR":
        if doc.status != "APPROVED":
            return Response({"detail": "Only a Director-approved order can be "
                                       "authorised."}, status=400)
        err = _apply(request, doc, "AUTHORISED", "AUTHORISE",
                     roles={"SIGNATORY"}, comment=comment)
        if err is None:
            from .imports import authorise_ipr
            authorise_ipr(doc, request.user)
        return err
    return Response({"detail": "PRs are authorised on a Payment Voucher "
                               "(Finance builds it, a signatory approves "
                               "it)."}, status=400)


def _do_withdraw(request, doc, comment):
    """Finance withdrawal of a PR's authorisation (§7.5b) — reverses the
    COMMITTED postings, cancels payables, returns to Draft."""
    if doc.doc_type not in ("PR", "IPR"):
        return Response({"detail": "Withdraw applies to PR / IPR."}, status=400)
    if not comment.strip():
        return Response({"detail": "A reason is required."}, status=400)
    if doc.doc_type == "PR":
        # Checked before the status rule so the answer names the real
        # obstacle: a signed order is with the supplier, and that is not
        # Finance's to cancel — it is withdrawn or amended on its own (owner
        # 2026-08-22).
        live = Document.objects.filter(
            doc_type="PO", links_from__to_document=doc,
            status__in=("ISSUED", "AMENDMENT_PENDING")).distinct()
        if live.exists():
            refs = ", ".join(sorted(x.ref for x in live))
            return Response({"detail": f"{refs} is already issued to the "
                                       "supplier. Withdraw or amend the order "
                                       "first."}, status=400)
    if doc.status != "AUTHORISED":
        return Response({"detail": "Only an authorised order can have its "
                                   "authorisation withdrawn."}, status=400)
    if doc.doc_type == "IPR":
        from . import imports as ipr_svc
        blocked = ipr_svc.withdraw_blocked(doc)
        if blocked:
            return Response({"detail": blocked}, status=400)
        err = _apply(request, doc, "DRAFT", "WITHDRAW_AUTHORISATION",
                     roles={"SIGNATORY", "ADMIN"}, comment=comment)
        if err is None:
            ipr_svc.reverse_ipr_authorisation(doc, request.user)
        return err
    from . import vouchers
    from .procurement import reverse_pr_authorisation
    if doc.doc_type == "PR" and doc.current_revision_id and \
            doc.current_revision.lines.filter(amount_cash__gt=0).exclude(
                action_taken="").exists():
        return Response({"detail": "A supplier on it is already paid — void "
                                   "that voucher instead."}, status=400)
    err = _apply(request, doc, "DRAFT", "WITHDRAW_AUTHORISATION",
                 roles={"FINANCE"}, comment=comment)
    if err is None:
        reverse_pr_authorisation(doc, request.user)
        # its voucher lines hold nothing now: marked queried, so its
        # suppliers can go on a voucher again (owner 2026-10-27)
        vouchers._live(source_document=doc, status="APPROVED").update(
            status="QUERIED",
            query_note=f"Authorisation withdrawn: {comment}"[:500])
    return err


def _do_return(request, doc, comment):
    """Return with comment → back to Draft (spec §7.2 / §7.5a)."""
    if doc.doc_type == "PO":
        # A signatory hands a local order back to Purchasing (owner
        # 2026-08-22). Purchasing may also pull one back: the award now sends
        # the order for signature on its own, so this is their only chance to
        # correct an order before it is signed (owner 2026-09-06).
        if not comment.strip():
            return Response({"detail": "A comment is required to return."},
                            status=400)
        if doc.status != "SUBMITTED":
            return Response({"detail": "Only an order sent for approval can "
                                       "be returned."}, status=400)
        return _apply(request, doc, "DRAFT", "RETURN",
                      roles={"SIGNATORY", "HO_PURCHASING", "ADMIN"},
                      comment=comment)
    if not comment.strip():
        return Response({"detail": "A comment is required to return."}, status=400)
    if doc.doc_type in ("MR", "IR") + submittals.TO_CLIENT:
        return _apply(request, doc, "DRAFT", "RETURN", pm_gate=True,
                      comment=comment)
    if doc.doc_type == "PMR":
        # Whoever holds it can send it back for rework: PM at Submitted,
        # HO staff at PM-Approved, Director at HO-Reviewed/Sized.
        roles = {"SUBMITTED": {"PM"},
                 "PM_APPROVED": {"HO_PURCHASING"},
                 "HO_REVIEWED": {"DIRECTOR", "QS"},
                 "SIZED_RELEASED": {"DIRECTOR", "QS"}}.get(doc.status, set())
        return _apply(request, doc, "DRAFT", "RETURN", roles=roles,
                      comment=comment)
    if doc.doc_type == "PR":
        # Director returns before authorisation; signatory/Finance return
        # an approved PR (no commitment yet, so nothing to reverse)
        roles = {"DIRECTOR", "SIGNATORY", "FINANCE"} if doc.status == \
            "APPROVED" else {"DIRECTOR"}
        return _apply(request, doc, "DRAFT", "RETURN", roles=roles,
                      comment=comment)
    if doc.doc_type == "IPR":
        # Director/QS returns a submitted order for rework; and a signatory
        # holding an AWARDED one may decline to authorise it and send it back
        # — the counterpart of authorising, which they had no way to do
        # (owner 2026-08-15). Nothing is committed until authorisation, so
        # either way there is nothing to unwind.
        roles = ({"SIGNATORY", "DIRECTOR", "QS"} if doc.status == "APPROVED"
                 else {"DIRECTOR", "QS", "HO_PURCHASING"})
        return _apply(request, doc, "DRAFT", "RETURN", roles=roles,
                      comment=comment)
    if doc.doc_type == "SCA":
        # PM returns a submitted agreement; Director returns a PM-approved one.
        roles = {"SUBMITTED": {"PM"},
                 "PM_APPROVED": {"DIRECTOR"}}.get(doc.status, set())
        return _apply(request, doc, "DRAFT", "RETURN", roles=roles,
                      comment=comment)
    return Response({"detail": "Return applies to MR/PR/IR/MAR/IPR/SCA."},
                    status=400)


def _set_workflow_payload(revision, key, data):
    """Server-controlled, write-once workflow blocks (client result, Part C).
    The contractor's issued content stays immutable; these record the client's
    outcome, which arrives after issue by design (decision 1)."""
    payload = revision.payload or {}
    payload[key] = data
    revision.payload = payload
    revision.save(update_fields=["payload"])


def _do_record_result(request, doc, comment):
    """Site team records the client's result in-app (decision 1)."""
    if doc.doc_type not in RESULTS:
        return Response({"detail": "record-result applies to IR/MAR."}, status=400)
    if request.user.role not in SITE_TEAM and request.user.role != "ADMIN":
        return Response({"detail": "Site team records client results."}, status=403)
    result = (request.data.get("result") or "").upper().replace(" ", "_")
    if result not in RESULTS[doc.doc_type]:
        return Response(
            {"detail": f"result must be one of {sorted(RESULTS[doc.doc_type])}."},
            status=400,
        )
    if (doc.current_revision.payload or {}).get("client_result"):
        return Response({"detail": "A result is already recorded for this "
                                   "revision."}, status=400)
    err = _apply(request, doc, result, "RESULT_RECORDED",
                 roles=SITE_TEAM, comment=comment)
    if err is not None:
        return err
    block = {
        "result": result,
        "comments": comment,
        "recorded_by_user": request.user.full_name,
        "reviewed_by": request.data.get("reviewed_by", ""),
        "position": request.data.get("position", ""),
        "inspection_date": request.data.get("inspection_date", ""),
    }
    if doc.doc_type in submittals.TO_CLIENT and result in (
            "APPROVED", "APPROVED_WITH_COMMENTS"):
        block["approval_date"] = date.today().isoformat()  # spec §5.4
    _set_workflow_payload(doc.current_revision, "client_result", block)
    Approval.objects.filter(document=doc, revision=doc.current_revision,
                            action="RESULT_RECORDED").update(result=result)
    generate_pdf(doc, doc.current_revision, "result")
    return None


def _do_client_verify(request, doc, comment):
    """IR Part C: client verifies the comment closure (recorded in-app)."""
    if doc.doc_type != "IR":
        return Response({"detail": "client-verify applies to IR."}, status=400)
    if request.user.role not in SITE_TEAM and request.user.role != "ADMIN":
        return Response({"detail": "Site team records client verification."},
                        status=403)
    err = _apply(request, doc, "CLOSED", "CLIENT_VERIFIED",
                 roles=SITE_TEAM, comment=comment)
    if err is not None:
        return err
    payload = doc.current_revision.payload or {}
    closure = payload.get("closure", {})
    closure["verified_by"] = request.data.get("verified_by", "")
    closure["verified_date"] = date.today().isoformat()
    _set_workflow_payload(doc.current_revision, "closure", closure)
    generate_pdf(doc, doc.current_revision, "closed")
    return None


def _do_acknowledge(request, doc, comment):
    """TWS client-rep acknowledgement, recorded in-app (decision 1)."""
    if doc.doc_type != "TWS":
        return Response({"detail": "acknowledge applies to TWS."}, status=400)
    if request.user.role not in SITE_TEAM and request.user.role != "ADMIN":
        return Response({"detail": "Site team records acknowledgement."},
                        status=403)
    err = _apply(request, doc, "ACKNOWLEDGED", "ACKNOWLEDGE",
                 roles=SITE_TEAM, comment=comment)
    if err is not None:
        return err
    _set_workflow_payload(doc.current_revision, "acknowledgement", {
        "acknowledged_by": request.data.get("acknowledged_by", ""),
        "date": date.today().isoformat(),
    })
    return None


def _do_send(request, doc, comment):
    """MR: issue to HO Purchasing after PM approval (spec §5.5 r7)."""
    if doc.doc_type != "MR":
        return Response({"detail": "Send applies to MR."}, status=400)
    return _apply(request, doc, "SENT_TO_HO", "SEND",
                  roles={"SITE_ADMIN", "SITE_ENGINEER", "PM"},
                  lock_revision=True, pdf_milestone="sent", comment=comment)


def _do_depart(request, doc, comment):
    """LM departure = crew countersign moment; locks the manifest, creates
    pending items, updates MR statuses (spec §5.8)."""
    if doc.doc_type != "LM":
        return Response({"detail": "Depart applies to LM."}, status=400)
    err = _apply(request, doc, "DEPARTED", "DEPART",
                 roles={"HO_PURCHASING"}, lock_revision=True,
                 pdf_milestone="departed", comment=comment)
    if err is None:
        on_lm_departed(doc, request.user)
    return err


def _grn_blank_received(doc):
    """True if any GRN line has no received figure entered — a blank reads as a
    shortage, so we force a real count (0 for nothing arrived)."""
    return doc.current_revision.lines.filter(qty_received__isnull=True).exists()


_COUNT_BLANK_MSG = ("Enter a received quantity for every item (0 if none "
                    "arrived) before confirming the count.")


def _do_count(request, doc, comment):
    if doc.doc_type != "GRN":
        return Response({"detail": "Count applies to GRN."}, status=400)
    if _grn_blank_received(doc):
        return Response({"detail": _COUNT_BLANK_MSG}, status=400)
    return _apply(request, doc, "COUNTED", "COUNT",
                  roles={"SITE_ADMIN", "SITE_ENGINEER", "PM"}, comment=comment)


def _do_reopen(request, doc, comment):
    """Admin re-opens a wrongly-verified GRN, or a purchase order closed by
    mistake — Close sits beside the other actions and had no way back (owner
    2026-08-23, PO-036)."""
    if doc.doc_type == "PO":
        if request.user.role != "ADMIN":
            return Response({"detail": "Only an admin re-opens a closed "
                                       "order."}, status=403)
        if doc.status != "CLOSED":
            return Response({"detail": "This order is not closed."},
                            status=400)
        if not comment.strip():
            return Response({"detail": "A reason is required."}, status=400)
        return _apply(request, doc, "ISSUED", "REOPEN", roles={"ADMIN"},
                      comment=comment)
    if doc.doc_type != "GRN":
        return Response({"detail": "Re-open applies to a GRN or a PO."},
                        status=400)
    if request.user.role != "ADMIN":
        return Response({"detail": "Only an admin re-opens a GRN."}, status=403)
    from .procurement import reopen_grn
    msg = reopen_grn(doc, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return None


def _do_verify(request, doc, comment):
    if doc.doc_type == "DPR":
        return _apply(request, doc, "VERIFIED", "VERIFY", pm_gate=True,
                      comment=comment)
    if doc.doc_type == "GRN":  # SE/PM verify; immutable afterwards (spec §5.6)
        if not _can(request, "GRN", {"SITE_ENGINEER", "PM"}):
            return Response({"detail": "Only SE/PM can verify a GRN."}, status=403)
        if _grn_blank_received(doc):           # backstop: no blank received
            return Response({"detail": _COUNT_BLANK_MSG}, status=400)
        shortage = any(
            (line.qty_received or 0) < (line.qty_manifest or 0)
            for line in doc.current_revision.lines.all()
        )
        new_status = "SHORTAGE_REPORTED" if shortage else "COMPLETE"
        err = _apply(request, doc, new_status, "VERIFY",
                     roles={"SITE_ENGINEER", "PM"}, lock_revision=True,
                     pdf_milestone="verified", comment=comment)
        if err is None:
            on_grn_verified(doc, request.user)
            if shortage:
                audit("document", doc.id, "GRN_SHORTAGE_REPORTED",
                      actor=request.user,
                      detail={"ref": doc.ref,
                              "reported_at": timezone.now().isoformat()})
        return err
    return Response({"detail": "Verify applies to DPR/GRN."}, status=400)


# PR payments are recorded per vendor row via POST /pr/{ref}/vendor-payment
# (views_quotes.pr_vendor_payment, R3 addendum) — no PR-level action.


def _do_close(request, doc, comment):
    if doc.doc_type == "IR":
        # Part C: corrective action taken, closed by the PM (spec §5.3)
        if not (_is_pm_for(request.user, doc)
                or request.user.role == "ADMIN"):
            return Response({"detail": "Only the project's PM closes Part C."},
                            status=403)
        if not comment.strip():
            return Response({"detail": "Describe the corrective action taken."},
                            status=400)
        err = _apply(request, doc, "CLOSED_BY_PM", "CLOSE", pm_gate=True,
                     comment=comment)
        if err is not None:
            return err
        _set_workflow_payload(doc.current_revision, "closure", {
            "corrective_action": comment,
            "closed_by_pm": request.user.full_name,
            "closed_date": date.today().isoformat(),
        })
        return None
    roles = {"MR": {"SITE_ADMIN", "SITE_ENGINEER", "PM", "HO_PURCHASING"},
             "PR": {"HO_PURCHASING"}, "PO": {"HO_PURCHASING"}}.get(doc.doc_type)
    if roles is None:
        return Response({"detail": "Close applies to MR/PR/PO/IR."}, status=400)
    return _apply(request, doc, "CLOSED", "CLOSE", roles=roles, comment=comment)


def _do_ho_review(request, doc, comment):
    """PMR: HO project staff review a PM-approved requirement (§5.10.3)."""
    if doc.doc_type != "PMR":
        return Response({"detail": "ho-review applies to PMR."}, status=400)
    return _apply(request, doc, "HO_REVIEWED", "HO_REVIEW",
                  roles={"HO_PURCHASING"}, comment=comment)


def _do_size_release(request, doc, comment):
    """PMR: the Director sizes the requirement (order qty may exceed what the
    project asked for, MOQ) and releases it to sourcing (§5.10.3). The per-line
    order sizing + surplus-to-general-stock happens on the IPR (later slice);
    here we record the Director's sizing note and advance the thread."""
    if doc.doc_type != "PMR":
        return Response({"detail": "size-release applies to PMR."}, status=400)
    err = _apply(request, doc, "SIZED_RELEASED", "SIZE_RELEASE",
                 roles={"DIRECTOR", "QS"}, comment=comment)
    if err is None and comment.strip():
        _set_workflow_payload(doc.current_revision, "sizing", {
            "note": comment, "by": request.user.full_name,
            "date": date.today().isoformat(),
        })
    return err


def _do_cancel(request, doc, comment):
    """Cancellation from an early state (no longer needed). PMR: the raising
    team / project PM before ordering. IPR: HO Purchasing before authorisation."""
    if not comment.strip():
        return Response({"detail": "A reason is required to cancel."}, status=400)
    if doc.doc_type == "PMR":
        return _apply(request, doc, "CANCELLED", "CANCEL",
                      roles={"SITE_ENGINEER", "SITE_ADMIN", "PM"},
                      comment=comment)
    if doc.doc_type == "IPR":
        return _apply(request, doc, "CANCELLED", "CANCEL",
                      roles={"HO_PURCHASING"}, comment=comment)
    if doc.doc_type == "SCA":
        return _apply(request, doc, "CANCELLED", "CANCEL",
                      roles={"SITE_ADMIN", "SITE_ENGINEER", "PM"},
                      comment=comment)
    if doc.doc_type == "PO":
        # A returned order that must not go out as it stands — a duplicated
        # award, found at signature (owner 2026-09-12, PO-139). Its lines
        # cannot be edited and re-approving the PR would not re-cut it,
        # because generation leaves alone any vendor whose lines already
        # carry an order. So: cancel the order AND release the award marks on
        # its PR lines, so the PR can be returned, corrected and re-approved,
        # and a clean order is cut. A draft has posted no commitment, so
        # there is nothing to reverse. An import order is cancelled through
        # its IPR, whose signatory approval is the one that counts.
        from .procurement import is_local_credit_po, po_source_pr
        if doc.status != "DRAFT":
            return Response({"detail": "Only a returned (draft) order can be "
                                       "cancelled. A submitted one is "
                                       "returned first."}, status=400)
        if not is_local_credit_po(doc):
            return Response({"detail": "This order came from an import "
                                       "request — cancel the IPR instead."},
                            status=400)
        resp = _apply(request, doc, "CANCELLED", "CANCEL",
                      roles={"HO_PURCHASING"}, comment=comment)
        if doc.status == "CANCELLED":
            pr = po_source_pr(doc)
            released = 0
            if pr is not None and pr.current_revision_id:
                released = pr.current_revision.lines.filter(
                    po_ref=doc.ref).update(po_ref="")
            audit("document", doc.id, "PO_AWARD_RELEASED",
                  actor=request.user,
                  detail={"po": doc.ref, "pr": pr.ref if pr else None,
                          "lines_released": released, "reason": comment})
        return resp
    return Response({"detail": "cancel applies to PMR/IPR/SCA/PO here."},
                    status=400)


def _do_void(request, doc, comment):
    """Void + reissue path (spec §7.2): reason required, number kept."""
    if not (request.user.role == "ADMIN" or _is_site_pm(request.user, doc.site)
            or (doc.doc_type in ("PR", "LM")
                and request.user.role == "HO_PURCHASING")):
        return Response({"detail": "Only PM/Admin (or HO Purchasing for PR/LM) "
                                   "can void."}, status=403)
    reason = (request.data.get("reason") or "").strip()
    if not reason:
        return Response({"detail": "A reason is required to void."}, status=400)
    doc.is_void = True
    doc.void_reason = reason
    doc.voided_by = request.user
    doc.voided_at = timezone.now()
    doc.save(update_fields=["is_void", "void_reason", "voided_by", "voided_at"])
    _record(doc, "VOID", request, comment=reason)
    audit("document", doc.id, "DOC_VOIDED", actor=request.user,
          from_state=doc.status, to_state="VOID", detail={"reason": reason})
    return None


# ===== Attachments =====


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
def document_attachments(request, ref):
    doc, err = _get_scoped_document(request, ref)
    if err:
        return err
    if doc.is_void or doc.status != "DRAFT":
        return Response({"detail": "Attachments only on drafts."}, status=400)
    upload = request.FILES.get("file")
    if upload is None:
        return Response({"detail": "file is required."}, status=400)
    line = None
    line_id = request.data.get("line_id")
    if line_id:  # a photo for one specific line (free-text MR items)
        line = doc.current_revision.lines.filter(pk=line_id).first()
        if line is None:
            return Response({"detail": "Unknown line for this document."},
                            status=400)
    attachment = Attachment.objects.create(
        document=doc, revision=doc.current_revision, line=line,
        kind=request.data.get("kind", "PHOTO"),
        file=upload, file_name=upload.name,
        content_type=upload.content_type or "",
        size_bytes=upload.size, caption=request.data.get("caption", ""),
        project_code=(request.data.get("project") or "").strip(),
        uploaded_by=request.user,
    )
    return Response(AttachmentSerializer(attachment,
                                         context={"request": request}).data,
                    status=201)


@api_view(["DELETE"])
def document_attachment_delete(request, ref, pk):
    """Remove an attachment from a draft — e.g. a photo uploaded by mistake.
    Only while the document is still a draft, same as uploading."""
    doc, err = _get_scoped_document(request, ref)
    if err:
        return err
    if doc.is_void or doc.status != "DRAFT":
        return Response({"detail": "Attachments can only be removed while the "
                                   "document is a draft."}, status=400)
    attachment = doc.attachments.filter(pk=pk).first()
    if attachment is None:
        return Response({"detail": "Attachment not found on this document."},
                        status=404)
    stored = attachment.file
    attachment.delete()
    if stored:
        stored.delete(save=False)   # drop the file from storage too
    return Response(status=204)


# ===== The signed copy =====

# An inspection request is printed, taken to the inspection and signed there
# by the client's inspector; a submittal comes back from the consultant
# stamped and signed. The result is typed into Planet, but the paper itself
# had nowhere to go: files were taken on a draft only, and a document the
# client has is no longer a draft (owner 2026-12-21). From the day it is
# issued the site can file the signed copy against it — with the result, or
# whenever the paper reaches the office.
SIGNED_COPY_STATES = {"ISSUED", "APPROVED", "APPROVED_WITH_COMMENTS",
                      "REVISE_RESUBMIT", "REJECTED", "CLOSED_BY_PM", "CLOSED"}


def _signed_copy_gate(request, doc):
    if doc.doc_type not in submittals.TYPES:
        return Response({"detail": "A signed copy is kept on an inspection "
                                   "request or a submittal."}, status=400)
    if not _can(request, doc.doc_type, SITE_TEAM):
        return Response({"detail": "The site team files the signed copy."},
                        status=403)
    if doc.is_void:
        return Response({"detail": "Document is void."}, status=400)
    return None


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
def document_signed_copy(request, ref):
    """File the signed copy: a scanned PDF, or photos of each page, which
    are joined into one PDF in the order given."""
    from . import signed_sheets
    doc, err = _get_scoped_document(request, ref)
    if err:
        return err
    err = _signed_copy_gate(request, doc)
    if err:
        return err
    if doc.status not in SIGNED_COPY_STATES:
        return Response({"detail": "The signed copy is filed once the "
                                   "document has been issued to the client."},
                        status=400)
    files = request.FILES.getlist("files") or request.FILES.getlist("file")
    pdf, msg = signed_sheets.join(files)
    if msg:
        return Response({"detail": msg}, status=400)
    rev = doc.current_revision
    # a name of its own each time: the store keeps one file per name
    name = (f"{doc.ref}-{rev.rev_label}-signed-"
            f"{timezone.now():%Y%m%d-%H%M%S}.pdf")
    attachment = Attachment(
        document=doc, revision=rev, kind="SIGNED_COPY", file_name=name,
        content_type="application/pdf", size_bytes=pdf.size,
        caption=f"Filed by {request.user.full_name}",
        uploaded_by=request.user)
    attachment.file.save(name, pdf, save=False)
    attachment.save()
    audit("document", doc.id, "SIGNED_COPY_FILED", actor=request.user,
          detail={"ref": doc.ref, "rev": rev.rev_label, "file": name,
                  "from": [f.name for f in files][:12]})
    doc.refresh_from_db()
    return Response(DocumentSerializer(doc, context={"request": request}).data,
                    status=201)


@api_view(["DELETE"])
def document_signed_copy_delete(request, ref, pk):
    """Take a signed copy off — the wrong scan, or another document's."""
    doc, err = _get_scoped_document(request, ref)
    if err:
        return err
    err = _signed_copy_gate(request, doc)
    if err:
        return err
    attachment = doc.attachments.filter(pk=pk, kind="SIGNED_COPY").first()
    if attachment is None:
        return Response({"detail": "No such signed copy on this document."},
                        status=404)
    stored, name = attachment.file, attachment.file_name
    attachment.delete()
    if stored:
        stored.delete(save=False)
    audit("document", doc.id, "SIGNED_COPY_REMOVED", actor=request.user,
          detail={"ref": doc.ref, "file": name})
    doc.refresh_from_db()
    return Response(DocumentSerializer(doc, context={"request": request}).data)


# ===== Lists, registers, dashboards =====


# "Open" = still actionable in the chain (for reference pick-lists)
OPEN_STATUSES = {
    # PARTIALLY_ORDERED is a live "open" MR too — the split-PR feature parks a
    # part-covered MR there, and the loader/registers must still offer it
    # (owner-reported: split MRs vanished from the LM loader, 2026-07-21).
    "MR": ["SENT_TO_HO", "PR_RAISED", "PARTIALLY_ORDERED", "LOADING_PLANNED",
           "PARTIALLY_LOADED"],
    "PR": ["SUBMITTED", "APPROVED", "PAYMENT_PROCESSING", "PAID_PO_ISSUED"],
    # An order mid-amendment is still live work for the chain — the goods are
    # on order and the supplier holds the previous revision (owner 2026-08-13).
    "PO": ["DRAFT", "SUBMITTED", "ISSUED", "AMENDMENT_PENDING"],
    "LM": ["DRAFT", "LOADING", "DEPARTED"],
}

# An MR is the site's own document until it is sent to Head Office; Purchasing
# shouldn't see a site's DRAFT/PM-review stages (owner 2026-07-16). The site
# team and oversight roles (Director/Finance/Admin) still see the full
# lifecycle, including on the site dashboard.
PRE_HO_MR_STATES = ("DRAFT", "SUBMITTED", "PM_APPROVED")


def _ho_mr_floor(qs, user, doc_type):
    if doc_type == "MR" and user.role == "HO_PURCHASING":
        return qs.exclude(status__in=PRE_HO_MR_STATES)
    return qs


@api_view(["GET"])
def documents_list(request):
    qs = Document.objects.select_related("site").order_by("-doc_date", "-id")
    site_ids = scoped_site_ids(request.user)
    if site_ids is not None:
        qs = qs.filter(site_id__in=site_ids)
    qs = _ho_mr_floor(qs, request.user,
                      (request.GET.get("doc_type") or "").upper())
    if request.GET.get("site"):
        qs = qs.filter(site_id=request.GET["site"])
    if request.GET.get("doc_type"):
        qs = qs.filter(doc_type=request.GET["doc_type"])
    if request.GET.get("mine"):
        # "My requests" — what the signed-in user raised, so a Head-Office
        # requester can follow their PYR after it leaves their queue.
        qs = qs.filter(created_by=request.user)
    if request.GET.get("project"):
        qs = qs.filter(project_id=request.GET["project"])
    if request.GET.get("status"):
        qs = qs.filter(status=request.GET["status"])
    if request.GET.get("open"):
        statuses = OPEN_STATUSES.get(request.GET.get("doc_type", ""), None)
        if statuses:
            qs = qs.filter(status__in=statuses, is_void=False)
    if request.GET.get("for_pr"):
        # MRs ready to raise a PR against: reached HO and still have at least
        # one orderable item not yet taken by a live PR. A PR can cover only
        # part of a long MR, so an MR stays offered (as Partially Ordered)
        # until every item has a PR (owner 2026-07-15).
        from .procurement import remaining_mr_lines, active_pr_claimed_line_ids

        claimed = active_pr_claimed_line_ids()
        candidates = qs.filter(
            doc_type="MR", is_void=False,
            status__in=["SENT_TO_HO", "PARTIALLY_ORDERED"]
        ).select_related("current_revision")
        open_ids = [mr.id for mr in candidates
                    if remaining_mr_lines(mr, claimed)]
        qs = qs.filter(id__in=open_ids)
    if request.GET.get("statuses"):
        # the tabs of a paged list ("in progress", "pending", "paid") are
        # chosen here — the browser no longer holds every row to filter
        qs = qs.filter(status__in=[
            x for x in request.GET["statuses"].upper().split(",") if x])
    if request.GET.get("live"):
        qs = qs.filter(is_void=False)
    if "limit" in request.GET:
        # A page at a time, with the count. Without `limit` the list is the
        # newest 200 as before — which is what pickers and dashboard cards
        # want, but cut a long register short: a requester with 383 payment
        # requests saw 200 of them (owner 2026-11-25).
        try:
            limit = min(max(int(request.GET["limit"]), 1), 200)
            offset = max(int(request.GET.get("offset", 0)), 0)
        except ValueError:
            return Response({"detail": "Bad paging."}, status=400)
        return Response({
            "rows": DocumentSerializer(qs[offset:offset + limit], many=True,
                                       context={"request": request}).data,
            "total": qs.count(), "offset": offset, "limit": limit})
    return Response(
        DocumentSerializer(qs[:200], many=True,
                           context={"request": request}).data
    )


@api_view(["GET"])
def mr_export(request, ref):
    """Export an MR's line items to Excel so Purchasing can source them
    (owner, 2026-07-13). Any role that can see the MR may export it."""
    doc, err = _get_scoped_document(request, ref)
    if err:
        return err
    if doc.doc_type != "MR":
        return Response({"detail": "Export applies to MR."}, status=400)
    from openpyxl import Workbook
    from openpyxl.styles import Font

    rev = doc.current_revision
    payload = rev.payload or {}
    wb = Workbook()
    ws = wb.active
    ws.title = doc.ref[:31]
    bold = Font(bold=True)
    ws.append([f"Material Requisition {doc.ref}"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["Site", doc.site.name, "", "Status",
               doc.status.replace("_", " ").title()])
    ws.append(["Trades / section", payload.get("trades_covered", ""), "",
               "Required by", payload.get("required_by", "")])
    ws.append(["Planned loading", payload.get("planned_loading", "")])
    ws.append([])
    headers = ["#", "Item Code", "Description", "Unit", "Required", "In Stock",
               "To Order", "Priority", "Urgent reason", "Remarks"]
    ws.append(headers)
    for cell in ws[ws.max_row]:
        cell.font = bold
    for i, ln in enumerate(rev.lines.select_related("item").all(), 1):
        ws.append([
            i, ln.item.code if ln.item_id else "",
            ln.description, ln.unit,
            float(ln.qty_required or 0), float(ln.qty_stock or 0),
            float(ln.qty_to_order or 0), ln.priority or "",
            ln.urgent_reason or "", ln.remarks or "",
        ])
    widths = [4, 12, 40, 8, 10, 10, 10, 10, 24, 30]
    for col, w in enumerate(widths, 1):
        ws.column_dimensions[ws.cell(row=1, column=col)
                             .column_letter].width = w
    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument"
                     ".spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{doc.ref}.xlsx"'
    wb.save(response)
    return response


def _po_summary(revision, payload):
    """The commercial face of a purchase order.

    Order value is totalled from the lines rather than stored: the lines are
    what the supplier is held to, and a total kept beside them is a total
    that can drift from them."""
    from decimal import Decimal

    total = Decimal("0")
    if revision is not None:
        for line in revision.lines.all():
            total += line.amount or Decimal("0")
    return {
        "supplier": (payload.get("supplier_name") or "").strip(),
        "supplier_contact": (payload.get("supplier_contact") or "").strip(),
        "payment_terms": (payload.get("payment_terms") or "").strip(),
        "currency": (payload.get("currency") or "MVR").strip() or "MVR",
        "order_value": total,
        # Where the order came from: a local quote against a PR, or an
        # overseas import request.
        "source_ref": (payload.get("ipr_ref") or payload.get("pr_ref") or ""),
        "source_kind": ("IMPORT" if payload.get("ipr_ref")
                        else "LOCAL" if payload.get("pr_ref") else ""),
        "expected_delivery": payload.get("expected_delivery") or "",
    }


def _pr_payment_summary(revision, last_paid_at):
    """How far a PR's suppliers are paid in cash: rows with cash to pay, how
    many have a payment recorded, and when the last one went."""
    lines = list(revision.lines.all()) if revision else []
    cash = [ln for ln in lines if (ln.amount_cash or 0) > 0]
    paid = [ln for ln in cash if (ln.action_taken or "").strip()]
    return {"pay_cash_rows": len(cash), "pay_paid_rows": len(paid),
            "pay_last_at": (last_paid_at.date().isoformat()
                            if last_paid_at else None)}


def _register_search(qs, doc_type, q):
    """Narrow a register to the rows matching every word typed.

    The search runs here, not in the browser: the register is drawn a page
    at a time, and a search that only looked through the page on screen
    missed every older document — as the 300-row list it replaces did for
    anything before PR-191 (owner 2026-11-25). A word matches the reference,
    site, status, date, who raised it, anything in the document's own
    details (supplier, vessel, delivery dates…) or a linked reference;
    on the PR register "paid" and "part" also find PRs by how far their
    suppliers are paid."""
    from django.db.models import Exists, OuterRef

    from .models import DocumentLine, DocumentLink

    words = q.lower().split()
    if not words:
        return qs
    qs = qs.annotate(_hay=Cast("current_revision__payload", TextField()),
                     _day=Cast("doc_date", TextField()))
    cash = DocumentLine.objects.filter(
        revision_id=OuterRef("current_revision_id"), amount_cash__gt=0)
    unpaid = cash.filter(action_taken__regex=r"^\s*$")
    paid = cash.exclude(action_taken__regex=r"^\s*$")
    for w in words[:8]:
        cond = (Q(ref__icontains=w) | Q(site__code__icontains=w)
                | Q(status__icontains=w, is_void=False)
                | Q(created_by__full_name__icontains=w)
                | Q(_day__icontains=w) | Q(_hay__icontains=w)
                | Exists(DocumentLink.objects.filter(
                    from_document_id=OuterRef("pk"),
                    to_document__ref__icontains=w))
                | Exists(DocumentLink.objects.filter(
                    to_document_id=OuterRef("pk"),
                    from_document__ref__icontains=w)))
        if w in "void":
            cond |= Q(is_void=True)
        if doc_type == "PR":
            if w in "paid":                       # paid in full or in part
                cond |= Q(Exists(paid), is_void=False)
            elif w in "part-paid":
                cond |= Q(Exists(paid), Exists(unpaid), is_void=False)
        qs = qs.filter(cond)
    return qs


@api_view(["GET"])
def register_generic(request, doc_type):
    """Registers are views over document data (spec §6) — one row per
    document, showing its current revision (older revisions are history you
    see by opening the document, not separate register rows)."""
    doc_type = doc_type.upper()
    if doc_type not in Document.TRANSITIONS:
        return Response({"detail": "Unknown register."}, status=404)
    qs = Document.objects.filter(doc_type=doc_type).select_related(
        "site", "current_revision", "created_by", "previous_ir"
    ).prefetch_related(
        "revisions", "links_from__to_document", "links_to__from_document"
    ).order_by("-id")
    if doc_type in ("PO", "PR"):
        # The order value is summed from the lines, so fetch them with the
        # revisions rather than one query per order — 105 orders would
        # otherwise be 105 extra round trips to draw one column. A PR's
        # suppliers say how far it is paid.
        qs = qs.prefetch_related("revisions__lines")
    site_ids = scoped_site_ids(request.user)
    if site_ids is not None:
        qs = qs.filter(site_id__in=site_ids)
    qs = _ho_mr_floor(qs, request.user, doc_type)
    if request.GET.get("site"):
        qs = qs.filter(site_id=request.GET["site"])
    if request.GET.get("status"):
        qs = qs.filter(status=request.GET["status"])
    qs = _register_search(qs, doc_type, request.GET.get("q") or "")

    # A page at a time. The register used to send its newest 300 rows and
    # stop: with 490 PRs everything before PR-191 was simply not there, and
    # the search box looked only through what had been sent (owner
    # 2026-11-25).
    try:
        limit = min(max(int(request.GET.get("limit", 50)), 1), 200)
        offset = max(int(request.GET.get("offset", 0)), 0)
    except ValueError:
        return Response({"detail": "Bad paging."}, status=400)
    total = qs.count()
    page = list(qs[offset:offset + limit])

    rows = []
    # A purchase order is read by who it is with and what it is worth, and
    # the register showed neither — every row was a reference, a date and a
    # status, so finding one supplier's orders meant opening them one by one
    # (owner 2026-09-01).
    wants_supplier = doc_type == "PO"
    # A PR shows how far its suppliers are paid, and when the last payment
    # went, so Procurement sees at a glance what can be collected (owner
    # 2026-11-17).
    paid_on = {}
    if doc_type == "PR":
        from django.db.models import Max

        from .models import Approval
        paid_on = dict(Approval.objects.filter(
            document__in=[d.id for d in page],
            action="PAYMENT_RECORDED").values("document_id")
            .annotate(last=Max("acted_at")).values_list("document_id", "last"))
    for doc in page:
        # the current revision (prefer the is_current flag; fall back to the FK)
        current = next((r for r in doc.revisions.all() if r.is_current),
                       doc.current_revision)
        revisions = [current]
        links = {}
        for link in doc.links_from.all():
            links.setdefault(link.link_type, []).append(link.to_document.ref)
        for link in doc.links_to.all():
            links.setdefault(link.link_type, []).append(link.from_document.ref)
        for revision in revisions:
            payload = (revision.payload if revision else {}) or {}
            rows.append({
                "ref": doc.ref,
                "rev": revision.rev_label if revision else "R0",
                "is_current_rev": bool(revision and revision.is_current),
                "date": doc.doc_date.isoformat(),
                "site_code": doc.site.code,
                "status": "VOID" if doc.is_void else doc.status,
                "created_by": doc.created_by.full_name,
                "links": links,
                "payload_summary": {
                    k: payload.get(k)
                    for k in ("planned_loading", "trades_covered", "required_by",
                              "vessel", "destination", "expected_arrival",
                              "requested_delivery", "action_taken",
                              "manifest_ref", "discipline", "location",
                              "material_description", "manufacturer")
                    if payload.get(k)
                },
                "prev_ir": doc.previous_ir.ref if doc.previous_ir else None,
                "result": (payload.get("client_result") or {}).get("result"),
                **(_po_summary(revision, payload) if wants_supplier else {}),
                **(_pr_payment_summary(revision, paid_on.get(doc.id))
                   if doc_type == "PR" else {}),
            })
    return Response({"doc_type": doc_type, "rows": rows, "total": total,
                     "offset": offset, "limit": limit})


@api_view(["GET", "PATCH"])
def pending_items(request, pk=None):
    if request.method == "PATCH":
        if request.user.role not in ("HO_PURCHASING", "ADMIN"):
            return Response({"detail": "HO Purchasing edits the pending log."},
                            status=403)
        try:
            row = PendingItem.objects.get(pk=pk)
        except PendingItem.DoesNotExist:
            return Response({"detail": "Not found."}, status=404)
        for field in ("reason", "action_next"):
            if field in request.data:
                setattr(row, field, request.data[field])
        if request.data.get("clear"):  # manual clear with reason (spec §6)
            reason = (request.data.get("cleared_reason") or "").strip()
            if not reason:
                return Response({"detail": "cleared_reason required for manual "
                                           "clear."}, status=400)
            row.status = "CLEARED"
            row.cleared_date = date.today()
            row.cleared_reason = reason
            audit("pending_item", row.id, "PENDING_CLEARED_MANUAL",
                  actor=request.user, detail={"reason": reason})
        row.save()
        return Response(PendingItemSerializer(row).data)

    qs = PendingItem.objects.select_related(
        "site", "item", "pr_document", "cleared_lm",
        "lm_line__revision__document"
    )
    site_ids = scoped_site_ids(request.user)
    if site_ids is not None:
        qs = qs.filter(site_id__in=site_ids)
    if request.GET.get("site"):
        qs = qs.filter(site_id=request.GET["site"])
    if request.GET.get("status"):
        qs = qs.filter(status=request.GET["status"].upper())
    return Response(PendingItemSerializer(qs[:300], many=True).data)


@api_view(["GET"])
def register_dpr_tws(request):
    try:
        site = Site.objects.get(pk=request.GET.get("site"))
    except (Site.DoesNotExist, ValueError, TypeError):
        return Response({"detail": "site parameter required."}, status=400)
    site_ids = scoped_site_ids(request.user)
    if site_ids is not None and site.id not in site_ids:
        return Response({"detail": "Not found."}, status=404)

    today = date.today()
    default_from = today - timedelta(days=13)
    date_from = date.fromisoformat(request.GET.get("from", default_from.isoformat()))
    date_to = min(date.fromisoformat(request.GET.get("to", today.isoformat())), today)

    holidays = set(
        Holiday.objects.filter(site__isnull=True).values_list("day", flat=True)
    ) | set(Holiday.objects.filter(site=site).values_list("day", flat=True))

    # DPR/TWS are site-wide (R8) — the register is one row per working
    # day per SITE; the old per-project filter is ignored.
    doc_qs = Document.objects.filter(
        site=site, doc_type__in=["DPR", "TWS"],
        doc_date__gte=date_from, doc_date__lte=date_to,
    )
    docs = {}
    for d in doc_qs.order_by("id"):
        key = (d.doc_type, d.doc_date)
        # Voided rows remain visible (spec §4.1) but never satisfy the day
        if key not in docs or docs[key].is_void:
            docs[key] = d
    # Gap-flagging: ACTIVE site (spec §2.2), from the earliest active
    # project's start date (dates live on projects — owner), falling back
    # to the site's legacy start date.
    gaps_active = site.status == Site.Status.ACTIVE
    starts = [p.start_date for p in site.projects.filter(status="ACTIVE")
              if p.start_date]
    gap_start = min(starts) if starts else site.start_date
    rows = []
    day = date_from
    while day <= date_to:
        working = day.isoweekday() in (site.working_days or []) and day not in holidays
        if working:
            dpr = docs.get(("DPR", day))
            tws = docs.get(("TWS", day))
            dpr_missing = dpr is None or dpr.is_void
            in_gap_window = (
                gaps_active and gap_start is not None
                and day >= gap_start
            )
            rows.append({
                "date": day.isoformat(),
                "day": day.strftime("%A"),
                "dpr_ref": dpr.ref if dpr else None,
                "dpr_status": "VOID" if dpr and dpr.is_void else
                              (dpr.status if dpr else None),
                "tws_ref": tws.ref if tws and not tws.is_void else None,
                "gap": in_gap_window and dpr_missing and day < today,
                "due_today": day == today and dpr_missing and in_gap_window,
            })
        day += timedelta(days=1)
    return Response({"site": site.code, "rows": rows})


def _health_block(site):
    from . import health
    s = health.summary([site.id])
    return {"open": s["open"], "unattended": s["unattended"],
            "overdue": s["overdue"], "referred_out": s["referred_out"],
            "repeat": s["repeat"], "alerts": s["alerts"]}


@api_view(["GET"])
def dashboard_site(request, site_id):
    try:
        site = Site.objects.get(pk=site_id)
    except Site.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)
    site_ids = scoped_site_ids(request.user)
    if site_ids is not None and site.id not in site_ids:
        return Response({"detail": "Not found."}, status=404)

    today = date.today()
    dpr_today = Document.objects.filter(
        doc_type="DPR", site=site, doc_date=today, is_void=False
    ).first()
    unverified = Document.objects.filter(
        doc_type="DPR", site=site, status="ISSUED", is_void=False
    ).count()
    drafts = Document.objects.filter(
        site=site, status="DRAFT", is_void=False
    ).count()
    incoming_lms = Document.objects.filter(
        doc_type="LM", site=site, status="DEPARTED", is_void=False
    ).count()
    # Morning manpower allocation is a daily site obligation too (owner,
    # 2026-07-08) — surface today's DMA next to the DPR/TWS tiles
    dma_today = Document.objects.filter(
        doc_type="DMA", site=site, doc_date=today, is_void=False
    ).first()
    # TWS is "tomorrow's schedule" — keyed by the day it is FOR (its doc_date).
    # Return a small window by date so the dashboard can ask "is the NEXT
    # schedule day done?" (matching the 3am-aware create default) rather than
    # mistaking today's schedule for tomorrow's (owner 2026-07-14).
    tws_by_date = {
        t.doc_date.isoformat(): {"ref": t.ref, "status": t.status}
        for t in Document.objects.filter(
            doc_type="TWS", site=site, is_void=False,
            doc_date__gte=today - timedelta(days=1),
            doc_date__lte=today + timedelta(days=2))
    }
    # Materials snapshot: what is on the water (departed manifests) and
    # what HO still owes the site (open pending items) — headline, not
    # the full detail (owner, 2026-07-08)
    in_transit = []
    for lm in Document.objects.filter(
            doc_type="LM", site=site, status="DEPARTED", is_void=False
    ).select_related("current_revision"):
        for line in lm.current_revision.lines.all():
            in_transit.append({
                "description": line.description, "unit": line.unit,
                "qty": line.qty_loaded, "lm_ref": lm.ref,
            })
    pending_qs = PendingItem.objects.filter(
        site=site, status="PENDING").select_related("item")
    pending_materials = [{
        "description": p.item.description if p.item else p.free_text_desc,
        "unit": p.unit, "qty": p.qty_pending,
    } for p in pending_qs[:8]]
    # Manpower today (R9): roster vs attendance, idle = present − workers
    # allocated in today's DMA, plus the DPR-vs-attendance accuracy check
    from .views_hr import site_manpower_data

    mp = site_manpower_data(site, today)
    dma_total = None
    if dma_today and dma_today.current_revision:
        dma_total = 0
        for t in (dma_today.current_revision.payload or {}).get("tasks", []):
            try:
                dma_total += int(t.get("workers") or 0)
            except (TypeError, ValueError):
                pass
    idle = None
    if mp["attendance_entered"] and dma_total is not None:
        idle = max(mp["present"] - dma_total, 0)
    dpr_total = None
    if dpr_today and dpr_today.current_revision:
        counts = (dpr_today.current_revision.payload or {}) \
            .get("manpower", {}) or {}
        try:
            dpr_total = sum(int(v or 0) for v in counts.values())
        except (TypeError, ValueError):
            dpr_total = None
    # DPR-vs-register check (owner 2026-08-26, the SFR case): the latest DPR
    # reported 100 men while the register held 59 — ~41 unregistered
    # subcontract/transferred workers invisible to attendance, DMA, payroll
    # and the gate. Surface the gap instead of letting it drift for weeks.
    latest_reported = None
    for d in Document.objects.filter(
            site=site, doc_type="DPR", is_void=False,
            status__in=("ISSUED", "VERIFIED"),
            current_revision__isnull=False).order_by("-doc_date")[:10]:
        counts = (d.current_revision.payload or {}).get("manpower", {}) or {}
        try:
            total = sum(int(v or 0) for v in counts.values())
        except (TypeError, ValueError):
            continue
        if total > 0:
            latest_reported = {"total": total,
                               "date": d.doc_date.isoformat()}
            break
    register_gap = (max(latest_reported["total"] - mp["roster_total"], 0)
                    if latest_reported else 0)
    manpower = {
        "attendance_entered": mp["attendance_entered"],
        "roster_total": mp["roster_total"],
        "latest_reported": latest_reported,
        "register_gap": register_gap,
        "present": mp["present"],
        "absent": mp["absent"],
        "allocated": dma_total,
        "idle": idle,
        "dpr_total": dpr_total,
        "dpr_mismatch": (mp["attendance_entered"] and dpr_total is not None
                         and dpr_total != mp["present"]) or False,
        "top": [{"name": c["name"], "roster": c["roster"],
                 "present": c["present"]}
                for c in mp["categories"][:4]],
        "others_roster": sum(c["roster"] for c in mp["categories"][4:]),
    }
    from .views_hr import ot_pending_summary
    # Whether this site runs gangs, for the dashboard to offer them at all:
    # a site with a subcontractor touches that page daily and had it three
    # levels down; a site without one never sees the tile (owner 2026-09-12).
    from .models import Employee, SubcontractValuation, Subcontractor
    _gangs = Subcontractor.objects.filter(
        site=site, status__in=("APPROVED", "ACTIVE"))
    _sub_block = {
        "gangs": _gangs.count(),
        "men": Employee.objects.filter(
            subcontractor__in=_gangs, engagement_type="SUBCONTRACT",
            is_active=True).count(),
        "valuations_awaiting": SubcontractValuation.objects.filter(
            agreement__subcontractor__in=_gangs, document__is_void=False,
            document__status__in=("SUBMITTED", "PM_VERIFIED",
                                  "DIRECTOR_APPROVED")).count(),
    }

    return Response({
        "subcontract": _sub_block,
        "manpower": manpower,
        # OT waiting on the PM — surfaced here, not found by opening days.
        "ot_pending": ot_pending_summary(site),
        "health": _health_block(site),
        "site": site.code,
        "dpr_today": {"ref": dpr_today.ref, "status": dpr_today.status}
        if dpr_today else None,
        "dma_today": {"ref": dma_today.ref, "status": dma_today.status}
        if dma_today else None,
        "tws_by_date": tws_by_date,
        "unverified_dprs": unverified,
        "open_drafts": drafts,
        "incoming_lms": incoming_lms,
        "materials_in_transit": in_transit[:8],
        "materials_in_transit_count": len(in_transit),
        "pending_materials": pending_materials,
        "pending_materials_count": pending_qs.count(),
        "submittals": submittals.summary(site.id),
    })


@api_view(["GET"])
def register_submittals(request):
    """The site's submittal register — every type, one paged query.

    Replaces the four (soon eight) separate /documents/list calls the site
    dashboard used to fire. Paged, because a busy site is already at 59 and
    a register nobody can page through is a register people re-sort by
    exporting it (owner 2026-08-30)."""
    site_id = request.GET.get("site")
    if not site_id:
        return Response({"detail": "site is required."}, status=400)
    site_ids = scoped_site_ids(request.user)
    if site_ids is not None and int(site_id) not in site_ids:
        return Response({"detail": "Not your site."}, status=403)

    qs = (Document.objects
          .filter(site_id=site_id, doc_type__in=submittals.TYPES)
          .select_related("site", "project", "current_revision")
          .order_by("-doc_date", "-id"))
    types = [t for t in (request.GET.get("types") or "").upper().split(",")
             if t in submittals.TYPES]
    if types:
        qs = qs.filter(doc_type__in=types)
    if request.GET.get("project"):
        qs = qs.filter(project_id=request.GET["project"])
    state = request.GET.get("state")
    if state == "open":
        qs = qs.exclude(status__in=submittals.SETTLED).filter(is_void=False)
    elif state == "with_client":
        qs = qs.filter(status__in=submittals.WITH_CLIENT, is_void=False)
    elif state == "settled":
        qs = qs.filter(status__in=submittals.SETTLED)
    q = (request.GET.get("q") or "").strip()
    if q:
        # People search by the reference they were given verbally, or by the
        # thing the submittal is about — one is a column, the other lives
        # inside the payload, so the payload is matched as text.
        qs = qs.annotate(
            _hay=Cast("current_revision__payload", TextField())
        ).filter(Q(ref__icontains=q) | Q(_hay__icontains=q))

    try:
        limit = min(int(request.GET.get("limit", 40)), 200)
        offset = max(int(request.GET.get("offset", 0)), 0)
    except ValueError:
        return Response({"detail": "Bad paging."}, status=400)
    total = qs.count()
    rows = DocumentSerializer(qs[offset:offset + limit], many=True,
                              context={"request": request}).data
    return Response({"results": rows, "total": total,
                     "offset": offset, "limit": limit,
                     "labels": submittals.LABELS,
                     "counts": submittals.summary(
                         site_id, request.GET.get("project"))})


@api_view(["GET"])
def dashboard_ho(request):
    if not request.user.is_ho:
        return Response({"detail": "HO roles only."}, status=403)
    base = Document.objects.filter(is_void=False)
    pmr = base.filter(doc_type="PMR")
    return Response({
        "mrs_awaiting_action": base.filter(
            doc_type="MR",
            status__in=["SENT_TO_HO", "PARTIALLY_ORDERED"]).count(),
        "prs_awaiting_approval": base.filter(doc_type="PR",
                                             status="SUBMITTED").count(),
        "prs_awaiting_payment": base.filter(
            doc_type="PR", status__in=["APPROVED", "PAYMENT_PROCESSING"]).count(),
        "lms_in_transit": base.filter(doc_type="LM", status="DEPARTED").count(),
        "pending_items_open": PendingItem.objects.filter(status="PENDING").count(),
        "grn_shortages": base.filter(doc_type="GRN",
                                     status="SHORTAGE_REPORTED").count(),
        # Import requests (PMR) in flight (owner 2026-07-14)
        "pmrs_to_review": pmr.filter(status="PM_APPROVED").count(),
        "pmrs_to_size": pmr.filter(status="HO_REVIEWED").count(),
        "pmrs_pending_order": pmr.filter(
            status__in=["SIZED_RELEASED", "SOURCING"]).count(),
    })


@api_view(["GET"])
def dpr_report_pdf(request, ref):
    """On-demand DPR PDF, optionally scoped to one project and/or trade so a
    client can get a filtered slice off the single site DPR (owner 2026-07-14).
    ?project=<code>&trade=<name>; no params = the full report."""
    from django.conf import settings
    from django.template.loader import render_to_string

    from .pdf import _dpr_context

    doc, err = _get_scoped_document(request, ref)
    if err or doc.doc_type != "DPR":
        return err or Response({"detail": "Not a DPR."}, status=400)
    rev = doc.current_revision
    if not rev:
        return Response({"detail": "Nothing to render yet."}, status=400)
    filters = {"project": request.GET.get("project", ""),
               "trade": request.GET.get("trade", "")}
    html = render_to_string("pdf/dpr.html", _dpr_context(doc, rev, filters))
    try:
        from weasyprint import HTML

        pdf = HTML(string=html,
                   base_url=str(settings.MEDIA_ROOT)).write_pdf()
    except Exception:                       # pragma: no cover - engine missing
        return Response({"detail": "PDF engine unavailable."}, status=503)
    scope = "-".join(p for p in (filters["project"], filters["trade"]) if p)
    name = (f"{doc.ref}-{scope}" if scope else doc.ref).replace(" ", "_")
    resp = HttpResponse(pdf, content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="{name}.pdf"'
    return resp


@api_view(["GET"])
def dma_report_pdf(request, ref):
    """On-demand DMA PDF, optionally scoped to one project — a big award run
    by a separate client team gets its own sheet. General (site-wide) rows
    are always included (owner 2026-09-03). ?project=<code>; no param = the
    whole site."""
    from django.conf import settings
    from django.template.loader import render_to_string

    from . import pdf_qa

    doc, err = _get_scoped_document(request, ref)
    if err or doc.doc_type != "DMA":
        return err or Response({"detail": "Not a DMA."}, status=400)
    rev = doc.current_revision
    if not rev:
        return Response({"detail": "Nothing to render yet."}, status=400)
    fp = (request.GET.get("project") or "").strip()
    if fp and not doc.site.projects.filter(code=fp).exists():
        return Response({"detail": f"No project {fp} on {doc.site.code}."},
                        status=400)
    html = render_to_string(
        "pdf/qa_form.html", pdf_qa.dma_context(doc, rev, {"project": fp}))
    try:
        from weasyprint import HTML

        pdf = HTML(string=html,
                   base_url=str(settings.MEDIA_ROOT)).write_pdf()
    except Exception:                       # pragma: no cover - engine missing
        return Response({"detail": "PDF engine unavailable."}, status=503)
    name = f"{doc.ref}-{fp}" if fp else doc.ref
    resp = HttpResponse(pdf, content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="{name}.pdf"'
    return resp


def _check_dma_tasks(site, payload):
    """A DMA row's project is a code of THIS site or blank (general), and a
    unit, if named, belongs to that project. The field was free text, so a
    typo made a project nobody could report on (owner 2026-09-03)."""
    from .models import ProjectUnit
    tasks = (payload or {}).get("tasks") or []
    codes = set(site.projects.values_list("code", flat=True))
    for i, t in enumerate(tasks, 1):
        code = (t.get("project") or "").strip()
        if code and code not in codes:
            return (f"Row {i}: '{code}' is not a project on {site.code}. "
                    f"Pick one from the list, or leave it general.")
        unit_id = t.get("unit_id")
        if unit_id not in (None, ""):
            ok = ProjectUnit.objects.filter(
                pk=unit_id, project__site=site,
                **({"project__code": code} if code else {})).exists()
            if not ok:
                return (f"Row {i}: that unit does not belong to "
                        f"{code or 'a project on this site'}.")
    return None


# ===== Prefill conveniences (design §3) =====


@api_view(["GET"])
def mr_lm_prefill(request, ref):
    doc, err = _get_scoped_document(request, ref)
    if err or doc.doc_type != "MR":
        return err or Response({"detail": "Not an MR."}, status=400)
    rows = []
    for line in doc.current_revision.lines.select_related("item"):
        # Store-fulfilled lines ride the manifest via "Load store items" (they
        # carry their SIN link); pulling them in here as purchase lines would
        # double them up on the LM (owner 2026-07-14).
        if line.fulfil_source == "STORE":
            continue
        rows.append({
            "item_id": line.item_id,
            "free_text_desc": line.free_text_desc,
            "unit": line.unit,
            "qty_loaded": float(line.qty_to_order or line.qty_required or 0),
            "qty_pending": 0,
            "remarks": line.remarks,
        })
    return Response({"mr_ref": doc.ref, "site_id": doc.site_id,
                     "site_code": doc.site.code, "lines": rows})


@api_view(["GET"])
def mr_related(request, ref):
    """PRs raised against this MR and their POs — for LM reference
    pick-lists (owner UX request)."""
    doc, err = _get_scoped_document(request, ref)
    if err or doc.doc_type != "MR":
        return err or Response({"detail": "Not an MR."}, status=400)
    prs = [link.from_document
           for link in doc.links_to.filter(link_type="MR_PR")
           .select_related("from_document")]
    pos = []
    for pr in prs:
        for link in pr.links_to.filter(link_type="PR_PO") \
                .select_related("from_document__supplier"):
            pos.append(link.from_document)
    return Response({
        "mr_ref": doc.ref,
        "prs": [{"ref": pr.ref, "status": pr.status}
                for pr in prs if not pr.is_void],
        "pos": [{"ref": po.ref, "status": po.status,
                 "supplier": po.supplier.name if po.supplier else ""}
                for po in pos if not po.is_void],
    })


@api_view(["GET"])
def po_lm_prefill(request, ref):
    doc, err = _get_scoped_document(request, ref)
    if err or doc.doc_type != "PO":
        return err or Response({"detail": "Not a PO."}, status=400)
    return Response({"po_ref": doc.ref, "site_id": doc.site_id,
                     "lines": po_lm_prefill_lines(doc)})


@api_view(["GET"])
def lm_grn_prefill(request, ref):
    doc, err = _get_scoped_document(request, ref)
    if err or doc.doc_type != "LM":
        return err or Response({"detail": "Not an LM."}, status=400)
    return Response({"lm_ref": doc.ref, "lines": grn_lines_from_lm(doc),
                     "payload": {"manifest_ref": doc.ref,
                                 "vessel": (doc.current_revision.payload or {})
                                 .get("vessel", "")}})


@api_view(["POST"])
def po_amend(request, ref):
    """Propose an amendment to an issued PO (HO Purchasing).

    Body: {reason, lines:[{id?, description, unit, qty_required, rate,
    amount, remarks}]}. Omit a line to drop it from the order.
    """
    from . import po_amend as amend_svc
    doc, err = _get_scoped_document(request, ref)
    if err:
        return err
    if request.user.role not in amend_svc.PROPOSE_ROLES:
        return Response({"detail": "Head-Office Purchasing amends orders."},
                        status=403)
    rev, msg = amend_svc.propose_amendment(
        doc, request.data.get("lines"), request.data.get("reason") or "",
        request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response({"detail": "Sent to the Director for approval.",
                     "revision": rev.rev_label,
                     **_serialize(doc, request)})


@api_view(["POST"])
def po_amend_decision(request, ref):
    """Director approves or rejects a proposed amendment."""
    from . import po_amend as amend_svc
    doc, err = _get_scoped_document(request, ref)
    if err:
        return err
    if request.user.role not in amend_svc.DECIDE_ROLES:
        return Response({"detail": "The Director decides amendments."},
                        status=403)
    approve = bool(request.data.get("approve"))
    _, msg = amend_svc.decide_amendment(doc, approve, request.user,
                                        request.data.get("note") or "")
    if msg:
        return Response({"detail": msg}, status=400)
    return Response({"detail": "Amendment approved." if approve
                     else "Amendment rejected — the issued order stands.",
                     **_serialize(doc, request)})


@api_view(["GET"])
def po_amendment(request, ref):
    """The pending amendment, with before/after lines and what moved."""
    from . import po_amend as amend_svc
    doc, err = _get_scoped_document(request, ref)
    if err:
        return err
    data = amend_svc.amendment_diff(doc)
    if data is None:
        return Response({"detail": "No amendment is waiting on this order."},
                        status=404)
    data["can_decide"] = request.user.role in amend_svc.DECIDE_ROLES
    return Response(data)


@api_view(["GET"])
def dpr_weekly_pdf(request, site_id):
    """The week's site report, rolled up from its daily ones.

    `on=YYYY-MM-DD` picks the week containing that day (default: this week);
    `project=<id>` narrows the activities to one project."""
    from datetime import date as _date

    from django.template.loader import render_to_string

    from . import dpr_weekly, pdf as pdf_mod
    from .models import Project
    from .views_payroll import _pdf_response

    site_ids = scoped_site_ids(request.user)
    if site_ids is not None and int(site_id) not in site_ids:
        return Response({"detail": "Not your site."}, status=403)
    try:
        site = Site.objects.get(pk=site_id)
    except Site.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)

    def _day(key):
        raw = request.GET.get(key)
        if not raw:
            return None, None
        try:
            return _date.fromisoformat(raw), None
        except ValueError:
            return None, Response({"detail": f"{key} must be YYYY-MM-DD."},
                                  status=400)

    on, err = _day("on")
    if err:
        return err
    start, err = _day("from")
    if err:
        return err
    end, err = _day("to")
    if err:
        return err
    if start and end and (end - start).days > 366:
        return Response({"detail": "That range is longer than a year."},
                        status=400)
    project = None
    if request.GET.get("project"):
        project = Project.objects.filter(pk=request.GET["project"],
                                         site=site).first()
        if project is None:
            return Response({"detail": "Unknown project for this site."},
                            status=400)

    ctx = dpr_weekly.build(site, on=on, project=project, start=start,
                           end=end,
                           with_photos=request.GET.get("photos") != "0")
    ctx["logo_src"] = pdf_mod.logo_src()
    ctx["co"] = pdf_mod.company_info()
    ctx["photo_subline"] = (f"{site.code}  |  {ctx['start']:%d %b} – "
                            f"{ctx['end']:%d %b %Y}")
    html = render_to_string("pdf/dpr_weekly.html", ctx)
    return _pdf_response(
        html, f"report-{site.code}-{ctx['start']}-to-{ctx['end']}.pdf")
