"""Work checklists API (owner 2026-12-02). The rules live in
core/work_checklists.py; the library it starts with in
core/work_checklist_library.py."""
import json

from django.db.models import Count, Q
from django.template.loader import render_to_string
from django.utils import timezone
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from . import work_checklists as svc
from .models import Site, WorkChecklistTemplate

STATUS_LABELS = {
    "DRAFT": "Being prepared",
    "PRINTED": "Printed — signed sheet to upload",
    "SIGNED": "Signed sheet uploaded — to verify",
    "VERIFIED": "Verified",
    "FAILED": "Failed",
    "CANCELLED": "Cancelled",
}


def _who(u):
    return (u.full_name or u.username) if u else ""


# ---- the library -----------------------------------------------------------

def _template(t, used=None):
    return {"id": t.id, "key": t.key, "name": t.name, "scope": t.scope,
            "references": t.references, "stages": t.stages,
            "revision": t.revision, "is_active": t.is_active,
            **svc.counts(t.stages),
            "updated_by": _who(t.updated_by), "updated_at": t.updated_at,
            "used": used if used is not None else t.checklists.count()}


@api_view(["GET", "POST"])
def templates(request):
    user = request.user
    if request.method == "POST":
        t, err = svc.save_template(request.data, user)
        if err:
            return Response({"detail": err}, status=400)
        return Response(_template(t, 0), status=201)
    qs = WorkChecklistTemplate.objects.select_related("updated_by").annotate(
        n_used=Count("checklists"))
    # a work taken out of use is the library keeper's to see, nobody else's
    if not (svc.can_edit_library(user) and request.GET.get("all")):
        qs = qs.filter(is_active=True)
    return Response({
        "results": [_template(t, t.n_used) for t in qs],
        "can_edit": svc.can_edit_library(user),
        "can_generate": user.role in svc.GENERATE_ROLES or svc.is_qaqc(user)})


@api_view(["PUT"])
def template_detail(request, pk):
    t = WorkChecklistTemplate.objects.filter(pk=pk).first()
    if t is None:
        return Response({"detail": "Not found."}, status=404)
    t, err = svc.save_template(request.data, request.user, template=t)
    if err:
        return Response({"detail": err}, status=400)
    return Response(_template(t))


# ---- checklists ------------------------------------------------------------

def _row(c, user, full=False):
    doc = c.document
    n = svc.counts(c.stages)
    row = {
        "id": c.id, "ref": doc.ref, "status": doc.status,
        "status_label": STATUS_LABELS.get(doc.status, doc.status),
        "site": doc.site_id, "site_code": doc.site.code,
        "project_id": doc.project_id,
        "project_code": doc.project.code if doc.project_id else "",
        "work_date": doc.doc_date, "work_name": c.work_name,
        "template_id": c.template_id,
        "template_revision": c.template_revision,
        "location": c.location, "foreman_name": c.foreman_name,
        "checks": n["checks"], "holds": n["holds"],
        "result": c.result,
        "result_label": c.get_result_display() if c.result else "",
        "failed": len(c.failed_checks or []),
        "created_by": _who(doc.created_by),
    }
    if not full:
        return row
    by_no = {r["no"]: r for r in svc.numbered(c.stages)}
    ncrs = {x.work_checklist_check: x.document.ref
            for x in c.ncrs.select_related("document")}
    open_ = doc.status in svc.OPEN_STATUSES
    row.update({
        "scope": c.scope, "references": c.references, "notes": c.notes,
        "stages": [{"name": st.get("name", ""), "checks": [
            r for r in by_no.values() if r["stage"] == st.get("name", "")]}
            for st in c.stages],
        "printed_at": c.printed_at,
        "signed_copy_url": c.signed_copy.url if c.signed_copy else None,
        "signed_on": c.signed_on, "remarks": c.remarks,
        "failed_checks": [{
            "no": f["no"], "note": f.get("note", ""),
            "text": by_no.get(f["no"], {}).get("text", ""),
            "criterion": by_no.get(f["no"], {}).get("criterion", ""),
            "ncr_ref": ncrs.get(f["no"])} for f in c.failed_checks or []],
        "uploaded_by": _who(c.uploaded_by), "uploaded_at": c.uploaded_at,
        "verified_by": _who(c.verified_by), "verified_at": c.verified_at,
        "return_note": c.return_note,
        "can_edit": open_ and svc.can_generate(user, doc.site),
        "can_upload": (doc.status == "PRINTED"
                       and svc.can_generate(user, doc.site)),
        "can_verify": doc.status == "SIGNED" and svc.can_verify(user, c),
        "can_raise_ncr": (doc.status in ("SIGNED", "VERIFIED", "FAILED")
                          and svc.can_raise_ncr(user, c)),
    })
    return row


@api_view(["GET", "POST"])
def checklists(request):
    user = request.user
    if request.method == "POST":
        try:
            site = Site.objects.get(pk=request.data.get("site"))
        except (Site.DoesNotExist, ValueError, TypeError):
            return Response({"detail": "Choose the site."}, status=400)
        c, err = svc.create(user=user, site=site, data=request.data)
        if err:
            return Response({"detail": err}, status=400)
        return Response(_row(c, user, full=True), status=201)
    qs = svc.scoped(user)
    if request.GET.get("site"):
        qs = qs.filter(document__site_id=request.GET["site"])
    if request.GET.get("status"):
        qs = qs.filter(document__status=request.GET["status"])
    q = (request.GET.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(document__ref__icontains=q)
                       | Q(work_name__icontains=q)
                       | Q(location__icontains=q)
                       | Q(foreman_name__icontains=q))
    total = qs.count()
    return Response({"results": [_row(c, user) for c in qs[:300]],
                     "total": total})


def _get(request, pk):
    return svc.scoped(request.user).filter(pk=pk).first()


@api_view(["GET", "PATCH"])
def checklist_detail(request, pk):
    c = _get(request, pk)
    if c is None:
        return Response({"detail": "Not found."}, status=404)
    if request.method == "PATCH":
        err = svc.edit(c, request.data, request.user)
        if err:
            return Response({"detail": err}, status=400)
        c = _get(request, pk)
    return Response(_row(c, request.user, full=True))


def _failed_from(data):
    """The failed checks arrive beside the files, so as a JSON string."""
    raw = data.get("failed_checks")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "[]")
        except ValueError:
            raw = None
    return raw if isinstance(raw, list) else []


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser, JSONParser])
def checklist_action(request, pk, action):
    c = _get(request, pk)
    if c is None:
        return Response({"detail": "Not found."}, status=404)
    d, user = request.data, request.user
    if action == "upload":
        err = svc.upload_signed(c, user, request.FILES.getlist("files"), {
            "result": d.get("result"), "remarks": d.get("remarks"),
            "signed_on": d.get("signed_on"),
            "holds_signed": str(d.get("holds_signed") or "").lower()
            in ("1", "true", "yes", "on"),
            "failed_checks": _failed_from(d)})
    elif action == "verify":
        err = svc.verify(c, user)
    elif action == "return":
        err = svc.send_back(c, user, d.get("note"))
    elif action == "cancel":
        err = svc.cancel(c, user, d.get("reason"))
    elif action == "ncr":
        _ncr, err = svc.raise_ncr(c, user, d)
    else:
        return Response({"detail": "Unknown action."}, status=400)
    if err:
        return Response({"detail": err}, status=400)
    return Response(_row(_get(request, pk), user, full=True))


@api_view(["GET"])
def checklist_pdf(request, pk):
    """The sheet for the foreman: the work's checks in order, a tick box
    for each, and room for the engineer's initials at every hold point."""
    from . import pdf as pdf_mod
    from .views_payroll import _pdf_response
    c = _get(request, pk)
    if c is None:
        return Response({"detail": "Not found."}, status=404)
    doc = c.document
    if doc.status == "CANCELLED":
        return Response({"detail": "This checklist was cancelled."},
                        status=400)
    svc.mark_printed(c, request.user)
    rows = svc.numbered(c.stages)
    form = f"{c.template.key.upper()} · Rev {c.template_revision}"
    ctx = {
        "c": c, "doc": doc, "site": doc.site, "project": doc.project,
        "stages": [{"name": st.get("name", ""), "checks": [
            r for r in rows if r["stage"] == st.get("name", "")]}
            for st in c.stages],
        "holds": any(r.get("hold") for r in rows),
        "generated_by": _who(doc.created_by),
        "footer_doc": f"Work checklist {form}",
        "subline": f"Quality · Work checklist {form}",
        "logo_src": pdf_mod.logo_src(), "co": pdf_mod.company_info(),
        "printed_at": timezone.localtime(),
    }
    return _pdf_response(render_to_string("pdf/work_checklist.html", ctx),
                         f"{doc.ref}-work-checklist.pdf")
