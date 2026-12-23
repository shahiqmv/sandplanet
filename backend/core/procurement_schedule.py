"""Procurement Schedule service (one schedule per SITE, grouped project-wise).

The schedule is a Document subtype (doc_type PSC) that WATCHES the execution
documents rather than duplicating them. This module owns the spine: create the
schedule, propose/confirm/edit lines, and run the sign-off cycle — PM drafts,
Purchasing confirms the commercial fields, the Director (PD) signs off the
baseline. Document linking, the derived pipeline, the late-risk engine, client
lines, values and the client export build on top of this in later phases.
"""
import logging
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from .audit import audit
from .models import (Approval, Document, DocumentRevision, Item, Project,
                     ProcurementSchedule, ScheduleLine, ScheduleSection)
from .numbering import next_ref

log = logging.getLogger(__name__)

# The schedule starts from the commercial side (the QS is its natural
# custodian), but proposing lines isn't locked down — the whole project/
# commercial team can add lines; Purchasing and the PD are the real gates.
PROPOSE_ROLES = ("QS", "PM", "SITE_ENGINEER", "SITE_ADMIN", "DIRECTOR",
                 "ADMIN")                        # who proposes / edits planning
# Two-step control (owner 2026-08-01, "option A"): Purchasing confirms the
# commercial fields, THEN the Director signs off. The whose-turn indicator and
# task-queue routing below make it clear who acts next, so it never looks stuck.
CONFIRM_ROLES = ("HO_PURCHASING", "ADMIN")     # who confirms commercial fields
SIGNOFF_ROLES = ("DIRECTOR", "ADMIN")          # the PD sign-off gate
VIEW_ROLES = ("HO_PURCHASING", "DIRECTOR", "SIGNATORY", "FINANCE", "QS",
              "ADMIN", "PA")                    # HO roles that see all schedules

# Planning fields the PM owns; commercial fields Purchasing owns.
# Country and the three lead legs are PLANNING facts, not commercial ones:
# they come off the consultant's spec and the PM's own schedule, and the PM
# has them before Purchasing is involved. They sat behind the commercial gate
# — role Purchasing AND status Submitted — so on a draft schedule literally
# nobody could enter a country or a lead time, and the order-by date that
# depends on them could never be worked out (owner 2026-08-30).
_PLAN_FIELDS = ("bundle", "category", "description", "make_brand",
                "model_no", "specification", "uom", "trade", "remarks")
# The PM owns the schedule after the QS has built it, and the remark is the
# living part of it — what the client reads, updated as things move. It is
# open to the project team at EVERY stage, submitted, confirmed or signed
# off; the rest of the line still waits for a reopen (owner 2026-10-06).
#
# The model number is open in the same way: it is pinned down while prices
# are being asked for, which is often after the plan is signed, and a
# request for quotation is only as exact as the model on it (owner
# 2026-12-23).
_LIVE_FIELDS = ("remarks", "model_no")
_COMM_FIELDS = ("planned_supplier",)
# Written from both sides — see _apply_sourcing.
_SOURCING_FIELDS = ("source_country",)


def _dec(v):
    if v in (None, ""):
        return None
    try:
        return Decimal(str(v))
    except (InvalidOperation, TypeError, ValueError):
        return None


# ---- transitions (mirrors onboarding/payments) ---------------------------

def _transition(doc, new_status):
    return new_status in Document.TRANSITIONS["PSC"].get(doc.status, set())


def _record(doc, action, user, comment=""):
    Approval.objects.create(
        document=doc, revision=doc.current_revision, action=action,
        actor=user, actor_role=user.role, comment=comment)


def _set_status(doc, new_status, action, user, comment="", notify=True):
    doc.status = new_status
    doc.save(update_fields=["status", "updated_at"])
    _record(doc, action, user, comment=comment)
    if notify:
        _notify(doc, user)


def _notify(doc, actor):
    from .notify import notify_document
    try:
        notify_document(doc, actor)
    except Exception:                       # pragma: no cover - defensive
        log.exception("notify_document(PSC) failed")


# ---- create / fetch ------------------------------------------------------

def live_schedule(site):
    """The site's one live schedule — not voided, not folded into another."""
    return (ProcurementSchedule.objects
            .filter(site=site, merged_into__isnull=True,
                    document__is_void=False)
            .select_related("document", "site")
            .order_by("document__doc_date", "document_id").first())


def site_projects(site):
    """The projects a line on this site's schedule can belong to."""
    return list(site.projects.exclude(status__in=("POTENTIAL", "CLOSED"))
                .order_by("code"))


def get_or_create_schedule(site, actor):
    """ONE schedule per site (owner 2026-10-11), grouped project-wise inside.
    Created lazily by the PM (or HO) on first use. A Project is accepted too,
    for the callers that still think per project: its site is used."""
    if isinstance(site, Project):
        site = site.site
    sched = live_schedule(site)
    if sched:
        return sched, None
    if actor.role not in (*PROPOSE_ROLES, *VIEW_ROLES):
        return None, "Not permitted to open a schedule."
    with transaction.atomic():
        doc = Document.objects.create(
            doc_type="PSC", ref=next_ref("PSC", site), site=site,
            project=None, doc_date=timezone.localdate(), status="DRAFT",
            created_by=actor)
        rev = DocumentRevision.objects.create(
            document=doc, rev_label="R0", payload={}, created_by=actor)
        doc.current_revision = rev
        doc.save(update_fields=["current_revision"])
        sched = ProcurementSchedule.objects.create(document=doc, site=site)
    audit("document", doc.id, "PSC_CREATED", actor=actor,
          detail={"ref": doc.ref, "site": site.code})
    return sched, None


def order_projects(sched, projects):
    """Projects in the site's priority order: those in `project_order` first,
    as listed, then the rest by code."""
    rank = {pid: i for i, pid in enumerate(sched.project_order or [])}
    return sorted(projects, key=lambda p: (rank.get(p.id, len(rank)), p.code))


ORDER_ROLES = PROPOSE_ROLES          # the site team, PM, QS, Director, Admin


def set_project_order(sched, project_ids, actor):
    """The site sets which project reads first. Presentation only — not part
    of the baseline — so it needs no reopen and works at every stage."""
    if actor.role not in ORDER_ROLES:
        return "The site team or the PM orders the projects."
    if sched.document.status == "CANCELLED":
        return "This schedule is cancelled."
    site = sched.site or sched.document.site
    try:
        ids = [int(x) for x in (project_ids or [])]
    except (TypeError, ValueError):
        return "Send the project ids in order."
    if len(set(ids)) != len(ids):
        return "A project is listed twice."
    known = set(Project.objects.filter(site=site, pk__in=ids)
                .values_list("id", flat=True))
    if known != set(ids):
        return "A project in that list is not on this site."
    sched.project_order = ids
    sched.save(update_fields=["project_order", "updated_at"])
    audit("document", sched.document_id, "PSC_PROJECT_ORDER", actor=actor,
          detail={"ref": sched.document.ref, "order": ids})
    return None


def _resolve_project(sched, data, fallback=None):
    """The project a line belongs to: {project_id} on the request, else the
    fallback (the line's current project), else the site's only project.
    Returns (project, error)."""
    site = sched.site or sched.document.site
    pid = data.get("project_id")
    if pid:
        proj = Project.objects.filter(pk=pid, site_id=site.id).first()
        if proj is None:
            return None, "That project is not on this site."
        return proj, None
    if fallback is not None:
        return fallback, None
    if sched.project_id:                 # a legacy per-project schedule
        return sched.project, None
    projects = site_projects(site)
    if len(projects) == 1:
        return projects[0], None
    if not projects:
        return None, ("This site has no project to plan for — open the "
                      "project first.")
    return None, "Choose the project this item belongs to."


def delete_schedule(sched, actor):
    """Admin removes a whole procurement schedule opened in error (e.g. a PM
    created one on the wrong project). Restricted to a DRAFT that is still being
    planned — a schedule that has been submitted, confirmed or signed off may
    have been shared with the client, so it is protected (reopen/cancel first).
    Deleting the PSC document cascades to its lines and quotes. Returns an error
    string, or None on success."""
    doc = sched.document
    if actor.role != "ADMIN":
        return "Only an administrator can delete a procurement schedule."
    if doc.status != "DRAFT":
        return ("Only a draft schedule can be deleted — this one has already "
                "been submitted or signed off. Cancel it instead.")
    ref, site_code = doc.ref, (sched.site.code if sched.site_id else "")
    audit("document", doc.id, "PSC_DELETED", actor=actor,
          detail={"ref": ref, "site": site_code})
    with transaction.atomic():
        # Unwind the protected references by hand. Lines PROTECT their section,
        # so lines (and their cascaded quotes) go first; the schedule's CASCADE
        # then clears the sections. Revisions PROTECT the document and the
        # document PROTECTs its current revision, so drop that pointer and
        # remove the revisions before deleting the document.
        sched.lines.all().delete()
        sched.delete()
        doc.current_revision = None
        doc.save(update_fields=["current_revision"])
        doc.revisions.all().delete()
        doc.delete()
    return None


def _get_section(sched, data, project=None):
    """Resolve or create the line's section from {section_id} or {section_code,
    section_title} — within the line's PROJECT, since the site schedule is
    grouped project-wise and two projects may both have a section "A". A
    supplied section_title always renames the resolved section — so editing
    the title on a line's Edit form updates its section header (the edit form
    sends section_id, which used to skip the rename)."""
    title = (data.get("section_title") or "").strip()

    def _rename(sec):
        if sec and title and sec.title != title:
            sec.title = title
            sec.save(update_fields=["title"])
        return sec

    sid = data.get("section_id")
    if sid:
        sec = sched.sections.filter(pk=sid).first()
        # a section belongs to one project; a line moved to another project
        # takes the same code in that project instead
        if sec and project is not None and sec.project_id \
                and sec.project_id != project.id:
            # that project's own section of the same code keeps ITS title;
            # only a section created afresh takes the old one's
            data = {**data, "section_code": sec.code}
            title, keep = "", sec.title
            sec = None
        else:
            return _rename(sec)
    else:
        keep = ""
    code = (data.get("section_code") or "").strip()
    if not code:
        return None
    pool = sched.sections.filter(code__iexact=code)
    pool = pool.filter(project=project) if project is not None else pool
    sec = pool.first()
    if sec:
        return _rename(sec)
    order = (sched.sections.count() + 1) * 10
    return ScheduleSection.objects.create(schedule=sched, project=project,
                                          code=code.upper(),
                                          title=title or keep or code.upper(),
                                          sort_order=order)


# ---- lines ---------------------------------------------------------------

def add_line(sched, data, actor):
    """PM proposes a new line. Adding to a signed-off schedule reopens a change
    batch (already-signed lines stay operational)."""
    if actor.role not in PROPOSE_ROLES:
        return None, "Only the PM proposes schedule lines."
    doc = sched.document
    if doc.status not in ("DRAFT", "SIGNED_OFF"):
        return None, "The schedule is mid sign-off; wait for the current batch."
    if not (data.get("description") or "").strip():
        return None, "A line needs a description."
    project, err = _resolve_project(sched, data)
    if err:
        return None, err
    section = _get_section(sched, data, project)
    with transaction.atomic():
        if doc.status == "SIGNED_OFF":       # reopen for a change batch
            _set_status(doc, "DRAFT", "REOPEN", actor,
                        comment="Change batch opened", notify=False)
        line = ScheduleLine(schedule=sched, section=section, project=project,
                            supply_by=(data.get("supply_by") or "CONTRACTOR"),
                            created_by=actor)
        _apply_plan(line, data)
        _apply_required(line, data)
        _apply_sourcing(line, data)
        line.save()
        _renumber(section)
    audit("document", doc.id, "PSC_LINE_ADDED", actor=actor,
          detail={"line": line.id})
    return line, None


def seed_from_bom(sched, actor, data=None):
    """Seed the schedule from a project's BOM — the material budget is the
    planner's source document (owner 2026-08-11). One line per BOM item not
    already on the schedule for that project (matched by catalogue item),
    landed in a 'From BOM' section of the project for the PM to
    re-section/date/bundle. Returns (added, err)."""
    if actor.role not in PROPOSE_ROLES:
        return None, "Only the PM proposes schedule lines."
    doc = sched.document
    if doc.status not in ("DRAFT", "SIGNED_OFF"):
        return None, "The schedule is mid sign-off; wait for the current batch."
    project, err = _resolve_project(sched, data or {})
    if err:
        return None, err
    bom = list(project.bom_items.select_related("item")) if project else []
    if not bom:
        return None, ("This project has no BOM yet — build it on the "
                      "project's BOM tab first.")
    existing = set(sched.lines.filter(item__isnull=False, project=project)
                   .values_list("item_id", flat=True))
    todo = [b for b in bom if b.item_id not in existing]
    if not todo:
        return 0, None
    with transaction.atomic():
        if doc.status == "SIGNED_OFF":       # reopen for a change batch
            _set_status(doc, "DRAFT", "REOPEN", actor,
                        comment="Change batch opened", notify=False)
        section = sched.sections.filter(code="BOM", project=project).first()
        if section is None:
            section = ScheduleSection.objects.create(
                schedule=sched, project=project, code="BOM",
                title="From BOM", sort_order=500)
        for b in todo:
            ScheduleLine.objects.create(
                schedule=sched, section=section, project=project, item=b.item,
                description=b.item.description, uom=b.item.unit,
                # what the catalogue knows of the make goes with the item
                make_brand=(b.item.brand or "")[:120],
                model_no=b.item.model_no,
                quantity=b.qty, supply_by="CONTRACTOR", created_by=actor,
                remarks=b.remarks)
        _renumber(section)
    audit("document", doc.id, "PSC_SEEDED_FROM_BOM", actor=actor,
          detail={"added": len(todo)})
    return len(todo), None


def update_line(line, data, actor):
    """PM edits planning fields (while draft); Purchasing edits commercial
    fields (while submitted)."""
    doc = line.schedule.document
    role = actor.role
    if role in PROPOSE_ROLES and doc.status == "DRAFT":
        if line.state in ("CONFIRMED", "SIGNED_OFF") and not line.amended_at:
            line.amended_at = timezone.now()     # a change batch edit
        _apply_plan(line, data)
        _apply_required(line, data)
        _apply_sourcing(line, data)
        if "supply_by" in data and data["supply_by"] in ("CONTRACTOR", "CLIENT"):
            line.supply_by = data["supply_by"]
        if data.get("project_id") and str(data["project_id"]) \
                != str(line.project_id or ""):
            proj, err = _resolve_project(line.schedule, data)
            if err:
                return err
            line.project = proj
            # the section goes with the project (same code, that project)
            data = {**data, "section_id": line.section_id,
                    "section_code": data.get("section_code")
                    or (line.section.code if line.section_id else "")}
        if "section_id" in data or "section_code" in data:
            sec = _get_section(line.schedule, data, line.project)
            if sec and sec.id != line.section_id:
                old = line.section
                line.section = sec
                line.save()
                _renumber(old)
                _renumber(sec)
    elif role in CONFIRM_ROLES and doc.status == "SUBMITTED":
        _apply_commercial(line, data)
    elif role in PROPOSE_ROLES and doc.status != "CANCELLED":
        held = [f for f in (*_PLAN_FIELDS, "item_id", "quantity",
                            "required_date", "tds_required", "supply_by",
                            "section_id", "section_code", "order_by_date")
                if f not in _LIVE_FIELDS and f in data
                and str(data.get(f) or "") != str(getattr(line, f, "") or "")]
        if held or not any(f in data for f in _LIVE_FIELDS):
            return ("At this stage only the model and the remarks can be "
                    "changed — reopen the schedule to change the line "
                    "itself.")
        for f in _LIVE_FIELDS:
            if f in data:
                setattr(line, f, _clipped(f, data.get(f)))
    else:
        return "This line can't be edited at its current stage by your role."
    line.save()
    audit("document", doc.id, "PSC_LINE_EDITED", actor=actor,
          detail={"line": line.id})
    return None


def delete_line(line, actor):
    """PM removes a not-yet-confirmed line while the schedule is a draft."""
    doc = line.schedule.document
    if actor.role not in PROPOSE_ROLES or doc.status != "DRAFT":
        return ("Lines can only be removed by the PM while the schedule is a "
                "draft.")
    if line.state != "PROPOSED":
        return "A confirmed or signed line can't be deleted — cancel it instead."
    section = line.section
    line.delete()
    _renumber(section)
    audit("document", doc.id, "PSC_LINE_DELETED", actor=actor)
    return None


def cancel_line(line, note, actor):
    """Cancelling a signed line needs the Director, with a reason."""
    if actor.role not in SIGNOFF_ROLES:
        return "Only the Director cancels a schedule line."
    if not (note or "").strip():
        return "A reason is required to cancel a line."
    line.state = "CANCELLED"
    line.save(update_fields=["state", "updated_at"])
    audit("document", line.schedule.document_id, "PSC_LINE_CANCELLED",
          actor=actor, detail={"line": line.id, "reason": note})
    return None


SPLIT_ROLES = (*PROPOSE_ROLES, *CONFIRM_ROLES)   # operational, like doc-linking

# Fields a split sibling inherits from its parent line — the material identity +
# planning + commercial values, and the shared MAR/TDS. It does NOT inherit the
# order links (ipr/shipment/grn), production stage, quotes or award — each split
# gets its own IPR and tracks independently.
_SPLIT_COPY = ("project_id", "category", "item_id", "description", "make_brand",
               "model_no", "specification", "uom", "trade", "supply_by",
               "required_date", "tds_required", "remarks", "planned_supplier", "source_country",
               "currency", "lead_time_days", "shipping_days",
               "clearance_days", "order_by_date", "mar_id")


def _split_label(line):
    """A bundle label so the split siblings collapse into one expandable row.
    Reuse the line's existing bundle, else derive one from its identity."""
    if (line.bundle or "").strip():
        return line.bundle.strip()
    base = (line.description or line.make_brand
            or (line.item.description if line.item_id else "")
            or "Split order")
    return " ".join(base.split())[:120]      # single-line, within max_length


def split_line(line, quantities, actor):
    """Split one line's order across several IPRs by dividing it into sibling
    sub-lines that share a bundle (so they roll up into one expandable row).
    Each sub-line links its own IPR / shipment / GRN. Operational — it does NOT
    re-open the sign-off; siblings inherit the parent's state (owner 2026-08-04).
    `quantities` is the full set of resulting quantities; the first stays on this
    line, the rest become new siblings. Returns (created_lines, error)."""
    if actor.role not in SPLIT_ROLES:
        return None, "Not permitted to split a schedule line."
    if line.state == "CANCELLED":
        return None, "A cancelled line can't be split."
    if line.supply_by != "CONTRACTOR":
        return None, ("Only a contractor-supplied line (which is ordered via "
                      "an IPR) can be split.")
    total = line.quantity
    if total is None or total <= 0:
        return None, "Set a quantity on the line before splitting it."
    parts = [_dec(q) for q in (quantities or [])]
    if len(parts) < 2 or any(p is None or p <= 0 for p in parts):
        return None, "Give at least two positive quantities to split into."
    if sum(parts, Decimal("0")) != total:
        return None, (f"The split quantities must add up to {total:g} "
                      f"{line.uom or ''}".strip() + ".")
    label = _split_label(line)
    est = line.estimated_value
    with transaction.atomic():
        # New siblings first, so the parent keeps the rounding remainder of value.
        siblings, given = [], Decimal("0")
        for q in parts[1:]:
            sib = ScheduleLine(schedule=line.schedule, section=line.section,
                               state=line.state, created_by=actor, quantity=q)
            for f in _SPLIT_COPY:
                setattr(sib, f, getattr(line, f))
            sib.bundle = label
            if est is not None:
                sib.estimated_value = (est * q / total).quantize(Decimal("0.01"))
                given += sib.estimated_value
            sib.save()
            siblings.append(sib)
        line.bundle = label
        line.quantity = parts[0]
        if est is not None:
            line.estimated_value = est - given          # remainder to the parent
        line.save()
        _renumber(line.section)
    audit("document", line.schedule.document_id, "PSC_LINE_SPLIT", actor=actor,
          detail={"line": line.id, "into": [s.id for s in siblings],
                  "quantities": [str(p) for p in parts]})
    return [line, *siblings], None


def set_reference_image(line, upload, actor):
    """Attach (or clear) a reference image on a schedule line — a product photo /
    sample shot so the planner and client plan show what's being procured."""
    if actor.role not in (*PROPOSE_ROLES, *CONFIRM_ROLES):
        return "Not permitted to edit this line."
    if upload is None:                           # clear it
        if line.reference_image:
            line.reference_image.delete(save=False)
        line.reference_image = None
        line.save(update_fields=["reference_image"])
        return None
    ctype = (getattr(upload, "content_type", "") or "").lower()
    if not ctype.startswith("image/"):
        return "The reference must be an image (PNG or JPG)."
    if line.reference_image:
        line.reference_image.delete(save=False)
    line.reference_image = upload
    line.save(update_fields=["reference_image"])
    return None


def _clipped(field, value):
    """A typed value, trimmed and no longer than its column."""
    value = (value or "").strip()
    limit = ScheduleLine._meta.get_field(field).max_length
    return value[:limit] if limit else value


def _apply_plan(line, data):
    for f in _PLAN_FIELDS:
        if f in data:
            setattr(line, f, _clipped(f, data.get(f)))


def _apply_required(line, data):
    if "item_id" in data:
        iid = data.get("item_id") or None
        # A stale/deleted catalog link would raise a FK IntegrityError (500) on
        # save. Drop it and keep the line as free-text rather than crash the
        # whole save (owner 2026-08-03 — "difficulty saving at times").
        if iid and not Item.objects.filter(pk=iid).exists():
            iid = None
        line.item_id = iid
    if "quantity" in data:
        line.quantity = _dec(data.get("quantity"))
    if "required_date" in data:
        line.required_date = data.get("required_date") or None
    if "tds_required" in data:
        line.tds_required = bool(data.get("tds_required"))


def _apply_sourcing(line, data):
    """Where it comes from, how long each leg takes, and the date to order by.

    Written from BOTH sides, which is the whole point: the PM plans these off
    the consultant's spec, and Purchasing refines them when a supplier quotes
    a real lead time. Belonging to one branch is what broke them — as
    commercial-only fields they were unreachable on a draft schedule, and
    moving them wholesale to the planning side would have made Purchasing's
    edits vanish silently instead."""
    for f in _SOURCING_FIELDS:
        if f in data:
            setattr(line, f, (data.get(f) or "").strip())
    for field in ("lead_time_days", "shipping_days", "clearance_days"):
        if field in data:
            v = data.get(field)
            setattr(line, field, int(v) if str(v).strip().isdigit() else None)
    if "order_by_date" in data:
        line.order_by_date = data["order_by_date"] or None


def _apply_commercial(line, data):
    for f in _COMM_FIELDS:
        if f in data:
            setattr(line, f, (data.get(f) or "").strip())
    if "estimated_value" in data:
        line.estimated_value = _dec(data.get("estimated_value"))
    if "currency" in data:
        line.currency = (data.get("currency") or "USD")[:3].upper()
    _apply_sourcing(line, data)
    if "inspection_required" in data:
        line.inspection_required = bool(data["inspection_required"])
    if "inspection_done_on" in data:
        line.inspection_done_on = data["inspection_done_on"] or None
    if "inspection_note" in data:
        line.inspection_note = (data.get("inspection_note") or "").strip()


def _renumber(section):
    if not section:
        return
    for i, ln in enumerate(section.lines.exclude(state="CANCELLED")
                           .order_by("s_no", "id"), start=1):
        if ln.s_no != i:
            ln.s_no = i
            ln.save(update_fields=["s_no"])


# ---- sign-off cycle ------------------------------------------------------

def submit(sched, actor):
    """PM sends the draft batch to Purchasing to confirm."""
    doc = sched.document
    if actor.role not in PROPOSE_ROLES:
        return "Only the PM submits the schedule."
    if doc.status != "DRAFT":
        return "Only a draft schedule can be submitted."
    if not _has_batch(sched):
        return "Add at least one proposed line before submitting."
    _set_status(doc, "SUBMITTED", "SUBMIT", actor)
    return None


def _has_batch(sched):
    """Something for Purchasing to look at: a proposed line, a signed line
    edited since reopening, or simply a reopened schedule — a team that
    reopened by mistake must be able to send it back round rather than
    leave it a draft forever."""
    return (sched.lines.filter(state="PROPOSED").exists()
            or sched.lines.filter(amended_at__isnull=False).exists()
            or sched.baseline_signed_at is not None)


def reopen(sched, actor):
    """A proposer reopens a signed-off schedule to change lines — the same
    change-batch add_line opens implicitly, but as an explicit action so the
    team can edit an existing signed-off schedule. Goes back to DRAFT; the
    signed lines stay operational until it's re-submitted and re-signed.

    A schedule sitting with Purchasing or the Director can be taken back
    the same way: the PM owns it and must never be shut out of it (owner
    2026-10-06). Whoever had it is told."""
    doc = sched.document
    if actor.role not in PROPOSE_ROLES:
        return "Only the project team can reopen the schedule for changes."
    if doc.status not in ("SIGNED_OFF", "SUBMITTED", "CONFIRMED"):
        return "Only a submitted or signed-off schedule can be reopened."
    taken_back = doc.status != "SIGNED_OFF"
    _set_status(doc, "DRAFT", "REOPEN", actor,
                comment=("Taken back by the project team for changes"
                         if taken_back else "Reopened for changes"),
                notify=taken_back)
    audit("document", doc.id, "PSC_REOPENED", actor=actor)
    return None


def withdraw_signoff(sched, actor, reason=""):
    """Undo a sign-off that should never have happened.

    The admin account sits in all three role lists, so one person can submit,
    confirm and sign off a plan in under a minute — which is what happened to
    BVR on 2026-09-03, with neither Purchasing nor the Director looking at it
    (owner: "admin did signed off by mistake"). A signed baseline nobody
    reviewed is worse than no baseline: the late-risk sweep alerts on it and
    the client's page presents it as agreed.

    The lines the sign-off approved go back to PROPOSED — the state they held
    before the batch was submitted, since the confirm was part of the same
    mistake — and the baseline stamp goes with them. The document's own status
    is left where it is when the team has already reopened it and is editing;
    a schedule still sitting at SIGNED_OFF returns to DRAFT.

    Refused when the schedule has been signed off more than once: line states
    don't record WHICH sign-off approved them, so undoing all of them would
    quietly unapprove a legitimate earlier baseline.
    """
    doc = sched.document
    if actor.role not in SIGNOFF_ROLES:
        return "Only the Director withdraws a sign-off."
    if not (reason or "").strip():
        return "A reason is required to withdraw a sign-off."
    signs = doc.approvals.filter(action="SIGN_OFF").count()
    if not signs:
        return "This schedule has never been signed off."
    if signs > 1:
        return ("This schedule has been signed off more than once — undoing "
                "them all would unapprove an earlier baseline too. Put the "
                "lines right by hand instead.")
    with transaction.atomic():
        reverted = sched.lines.filter(state="SIGNED_OFF").update(
            state="PROPOSED", amended_at=None, updated_at=timezone.now())
        sched.baseline_signed_at = None
        sched.baseline_signed_by = None
        sched.save(update_fields=["baseline_signed_at", "baseline_signed_by"])
        if doc.status == "SIGNED_OFF":
            _set_status(doc, "DRAFT", "WITHDRAW_SIGNOFF", actor,
                        comment=reason)
        else:
            _record(doc, "WITHDRAW_SIGNOFF", actor, comment=reason)
    audit("document", doc.id, "PSC_SIGNOFF_WITHDRAWN", actor=actor,
          detail={"lines": reverted, "reason": reason})
    return None


def decide(sched, action, actor, note=""):
    """Workflow action dispatch — shared by desktop and mobile."""
    doc = sched.document
    if action == "confirm":
        if actor.role not in CONFIRM_ROLES:
            return "Only Purchasing confirms the schedule."
        if not _transition(doc, "CONFIRMED"):
            return f"Cannot confirm a {doc.status} schedule."
        sched.lines.filter(state="PROPOSED").update(state="CONFIRMED")
        _set_status(doc, "CONFIRMED", "CONFIRM", actor)
        return None
    if action == "sign_off":
        if actor.role not in SIGNOFF_ROLES:
            return "Only the Director signs off the schedule."
        if not _transition(doc, "SIGNED_OFF"):
            return f"Cannot sign off a {doc.status} schedule."
        sched.lines.filter(state="CONFIRMED").update(state="SIGNED_OFF")
        sched.lines.filter(amended_at__isnull=False).update(amended_at=None)
        if sched.baseline_signed_at is None:
            sched.baseline_signed_at = timezone.now()
            sched.baseline_signed_by = actor
            sched.save(update_fields=["baseline_signed_at",
                                      "baseline_signed_by"])
        _set_status(doc, "SIGNED_OFF", "SIGN_OFF", actor)
        return None
    if action == "return":
        if not (note or "").strip():
            return "A reason is required to return the schedule."
        if actor.role in CONFIRM_ROLES and doc.status == "SUBMITTED":
            _set_status(doc, "DRAFT", "RETURN", actor, comment=note)
            return None
        if actor.role in SIGNOFF_ROLES and doc.status == "CONFIRMED":
            _set_status(doc, "DRAFT", "RETURN", actor, comment=note)
            return None
        return "You can't return the schedule at its current stage."
    if action == "cancel":
        if actor.role not in SIGNOFF_ROLES:
            return "Only the Director cancels a schedule."
        if not _transition(doc, "CANCELLED"):
            return f"Cannot cancel a {doc.status} schedule."
        _set_status(doc, "CANCELLED", "CANCEL", actor, comment=note)
        return None
    return "Unknown action."


# ---- serialisation -------------------------------------------------------

def can_see_values(user, sched):
    """Values are internal: HO roles + the project's PM see them; SE/Site-Admin
    don't (mirrors the contract-value rate-visibility norm)."""
    if user.is_ho:
        return True
    if user.role == "PM":
        site = sched.site or (sched.project.site if sched.project_id else None)
        if site is None:
            return False
        return (site.is_current_pm(user)
                or site.projects.filter(pm_id=user.id).exists())
    return False


def _line_tracking(line):
    """Compact live-shipment tracking for a planner line — the linked shipment's
    health, live status, ETA, latest actual movement and the provider's
    live-position link, so planners see the shipment without leaving the
    schedule (owner 2026-08-06). None when the line has no tracked shipment."""
    from . import tracking as trk
    from .models import ShipmentTracking
    from .procurement_pipeline import _shipment_for
    from .tracking_shipsgo import move_label
    sh = _shipment_for(line)
    if sh is None:
        return None
    t = ShipmentTracking.objects.filter(shipment=sh).first()
    if t is None:
        return None
    ev = (t.events.filter(is_actual=True).exclude(code="OTHER")
          .order_by("-event_time", "-id").first()
          or t.events.filter(is_actual=True).order_by("-event_time", "-id")
          .first())
    last = None
    if ev:
        last = {
            "label": (move_label(ev.provider_event_code, t.mode,
                                 ev.code == "TRANSSHIPMENT")
                      if ev.provider_event_code else ev.get_code_display()),
            "location": ev.location, "event_time": ev.event_time}
    return {
        "shipment_id": sh.id, "ipr_ref": line.ipr.ref if line.ipr_id else "",
        "mode": t.mode, "health": trk.health_for(t),
        "live_status": t.raw_status, "current_eta": t.current_eta,
        "map_url": t.map_url, "last_move": last}


def line_dict(line, values=True):
    d = {
        "id": line.id, "s_no": line.s_no,
        "section_id": line.section_id,
        "section_code": line.section.code if line.section_id else "",
        "section_title": line.section.title if line.section_id else "",
        "project_id": line.project_id,
        "project_code": line.project.code if line.project_id else "",
        "bundle": line.bundle,
        "category": line.category, "description": line.description,
        "item_id": line.item_id,
        "item_code": line.item.code if line.item_id else "",
        "make_brand": line.make_brand, "specification": line.specification,
        "model_no": line.model_no,
        "quantity": line.quantity, "uom": line.uom,
        "trade": line.trade, "supply_by": line.supply_by,
        "required_date": line.required_date, "tds_required": line.tds_required,
        "eta_date": line.eta_date, "amended": bool(line.amended_at),
        "remarks": line.remarks, "state": line.state,
        "reference_image": (line.reference_image.url
                            if line.reference_image else ""),
        "production_status": line.production_status,
        "planned_supplier": line.planned_supplier,
        "source_country": line.source_country,
        "lead_time_days": line.lead_time_days,
        "shipping_days": line.shipping_days,
        "clearance_days": line.clearance_days,
        "inspection_required": line.inspection_required,
        "inspection_done_on": line.inspection_done_on,
        "inspection_note": line.inspection_note,
        "client_last_update": line.client_last_update,
        "client_update_note": line.client_update_note,
        "mar_id": line.mar_id, "ipr_id": line.ipr_id,
        "shipment_id": line.shipment_id, "grn_id": line.grn_id,
        "mar_ref": line.mar.ref if line.mar_id else "",
        "ipr_ref": line.ipr.ref if line.ipr_id else "",
        "grn_ref": line.grn.ref if line.grn_id else "",
    }
    from .procurement_pipeline import (client_is_stale, effective_supplier,
                                       line_pipeline, line_risk, line_stage)
    from .procurement_pipeline import lead_legs, suggested_order_by
    d["lead_legs"] = lead_legs(line)
    d["order_by"] = line.order_by_date
    d["suggested_order_by"] = suggested_order_by(line)
    d["pipeline"] = line_pipeline(line)
    d["risk"] = line_risk(line)
    d["stage"] = line_stage(line)
    d["tracking"] = _line_tracking(line)
    # The supplier a line groups under (awarded → IPR → planned). Not a money
    # value — it's the bundle key, so it's exposed to every role.
    d["bundle_supplier"] = effective_supplier(line)
    d["client_delivered_on"] = line.client_delivered_on
    # Received without a GRN — the planner shows the note as the record.
    d["delivered_on"] = line.delivered_on
    d["delivered_note"] = line.delivered_note
    d["delivered_by"] = (line.delivered_by.full_name
                         if line.delivered_by_id else "")
    d["client_stale"] = client_is_stale(line)
    if values:
        d["estimated_value"] = line.estimated_value
        d["currency"] = line.currency
        from .procurement_pipeline import line_ipr_actuals, quote_dict
        d["quotes"] = [quote_dict(q) for q in line.quotes.all()]
        d["award_is_new_supplier"] = line.award_is_new_supplier
        d["award_note"] = line.award_note
        d["awarded_by"] = (line.awarded_by.full_name
                           if line.awarded_by_id else "")
        # Once linked to an IPR, show the order's real supplier / country /
        # value; fall back to the planned/estimated fields otherwise.
        act = line_ipr_actuals(line)
        comm = act["committed"] if act else None
        d["committed"] = comm
        d["ipr_supplier"] = act["supplier"] if act else ""
        d["ipr_country"] = act["country"] if act else ""
        d["variance"] = None
        if (comm and line.estimated_value is not None
                and comm["currency"] == (line.currency or "USD")):
            d["variance"] = comm["value"] - line.estimated_value
    return d


def _share_block(sched, user):
    """The client live-link state for the header control."""
    from .procurement_client import SHARE_ROLES, share_path
    return {"path": share_path(sched), "can_share": user.role in SHARE_ROLES}


def schedule_dict(sched, user):
    doc = sched.document
    values = can_see_values(user, sched)
    lines = list(sched.lines.select_related("section", "item", "mar", "ipr",
                                            "grn", "shipment", "awarded_by",
                                            "project")
                 .prefetch_related("quotes")
                 .exclude(state="CANCELLED"))
    sections = [{"id": s.id, "code": s.code, "title": s.title,
                 "sort_order": s.sort_order, "project_id": s.project_id}
                for s in sched.sections.select_related("project")
                .order_by("sort_order", "id")]
    line_dicts = [line_dict(ln, values=values) for ln in lines]
    counts, risk_counts = {}, {}
    est_total = Decimal("0")
    comm_total = Decimal("0")
    section_est, project_est, progress = {}, {}, {}
    for ln, ld in zip(lines, line_dicts):
        counts[ln.state] = counts.get(ln.state, 0) + 1
        lvl = ld["risk"]["level"]
        risk_counts[lvl] = risk_counts.get(lvl, 0) + 1
        # how far each project's procurement has got, so the site can see
        # which are under control and move them down
        pg = progress.setdefault(ln.project_id or 0, {
            "lines": 0, "ordered": 0, "delivered": 0, "late": 0,
            "at_risk": 0})
        pg["lines"] += 1
        if lvl == "DELIVERED":
            pg["delivered"] += 1
        elif lvl == "LATE":
            pg["late"] += 1
        elif lvl == "AT_RISK":
            pg["at_risk"] += 1
        if ln.ipr_id or lvl == "DELIVERED" or ln.supply_by == "CLIENT":
            pg["ordered"] += 1
        if values:
            ev = ln.estimated_value or Decimal("0")
            est_total += ev
            key = ln.section_id or 0
            section_est[key] = section_est.get(key, Decimal("0")) + ev
            pkey = ln.project_id or 0
            project_est[pkey] = project_est.get(pkey, Decimal("0")) + ev
            comm = ld.get("committed")
            if comm and comm["currency"] == "USD":
                comm_total += comm["value"]
    totals = ({"currency": "USD", "estimated": est_total,
               "committed": comm_total, "sections": section_est,
               "projects": project_est}
              if values else None)
    # Collapse same-bundle + same-supplier lines into expandable summary rows,
    # per section, so the planner (and client plan) stay readable. Standalone
    # lines pass through unchanged.
    from .procurement_grouping import group_rows
    by_sec = {}
    for ld in line_dicts:
        by_sec.setdefault(ld["section_id"] or 0, []).append(ld)
    groups = {str(sid): group_rows(lds, values)
              for sid, lds in by_sec.items()}
    from .tenders import quote_payload
    from .models import TenderQuote
    site = sched.site or doc.site
    # every project the plan can carry: the site's open ones, plus any a
    # line already names (a project closed since keeps its lines readable)
    projects = {p.id: p for p in site_projects(site)}
    for ln in lines:
        if ln.project_id and ln.project_id not in projects:
            projects[ln.project_id] = ln.project
    project_list = order_projects(sched, list(projects.values()))
    tender_quotes = [quote_payload(q) for q in
                     TenderQuote.objects.filter(
                         project_id__in=list(projects)).select_related(
                         "attachment", "created_by", "tender__document",
                         "project")]
    return {
        "id": doc.id, "ref": doc.ref, "status": doc.status,
        "tender_quotes": tender_quotes if values else [],
        "site_code": site.code, "site_id": site.id, "site_name": site.name,
        "projects": [{"id": p.id, "code": p.code, "title": p.title,
                      "status": p.status,
                      "progress": progress.get(p.id)}
                     for p in project_list],
        "can_order_projects": (user.role in ORDER_ROLES
                               and doc.status != "CANCELLED"),
        # kept for older callers: the project it was first opened for
        "project_id": sched.project_id,
        "project_code": sched.project.code if sched.project_id else "",
        "project_title": sched.project.title if sched.project_id else "",
        "baseline_signed_at": sched.baseline_signed_at,
        "baseline_signed_by": (sched.baseline_signed_by.full_name
                               if sched.baseline_signed_by_id else ""),
        "can_edit_plan": user.role in PROPOSE_ROLES and doc.status == "DRAFT",
        "can_reopen": (user.role in PROPOSE_ROLES
                       and doc.status in ("SIGNED_OFF", "SUBMITTED",
                                          "CONFIRMED")),
        "can_edit_remarks": (user.role in PROPOSE_ROLES
                             and doc.status != "CANCELLED"),
        "can_submit": (user.role in PROPOSE_ROLES and doc.status == "DRAFT"
                       and (any(ln.state == "PROPOSED" or ln.amended_at
                                for ln in lines)
                            or sched.baseline_signed_at is not None)),
        "can_confirm": user.role in CONFIRM_ROLES and doc.status == "SUBMITTED",
        "can_sign_off": user.role in SIGNOFF_ROLES and doc.status == "CONFIRMED",
        "can_link": user.role in (*PROPOSE_ROLES, *CONFIRM_ROLES),
        "can_split": user.role in SPLIT_ROLES,
        "can_quote": user.role in (*PROPOSE_ROLES, *CONFIRM_ROLES) and values,
        "can_award": user.role in (*CONFIRM_ROLES, *SIGNOFF_ROLES) and values,
        "share": _share_block(sched, user),
        "show_values": values,
        "line_counts": counts,
        "risk_counts": risk_counts,
        "totals": totals,
        "sections": sections,
        "lines": line_dicts,
        "groups": groups,
        "approvals": [{"action": a.action, "by": a.actor.full_name,
                       "role": a.actor_role, "at": a.acted_at,
                       "comment": a.comment}
                      for a in doc.approvals.select_related("actor")
                      .order_by("acted_at")],
    }


# ---- folding per-project schedules into the site's one ----------------------

def merge_site_schedules(site, actor):
    """Fold every live schedule on a site into ONE (owner 2026-10-11).

    The one with the most lines stays and keeps its reference; every other
    schedule's sections and lines move under it, tagged with the project they
    were planned for, their quotes and links riding along. The folded
    schedule's document is voided and points at the survivor, so an old
    client link still opens the site's plan. Lines keep their state; the
    survivor goes back to DRAFT when it takes on lines Purchasing has not seen,
    so the batch is re-submitted as one. Returns (survivor, folded_refs)."""
    live = list(ProcurementSchedule.objects
                .filter(site=site, merged_into__isnull=True,
                        document__is_void=False)
                .select_related("document", "project"))
    if len(live) < 2:
        return (live[0] if live else None), []
    live.sort(key=lambda s: (-s.lines.count(), s.document.doc_date,
                             s.document_id))
    main, others = live[0], live[1:]
    folded = []
    with transaction.atomic():
        for other in others:
            proj = other.project
            for sec in list(other.sections.order_by("sort_order", "id")):
                order = (main.sections.count() + 1) * 10
                tgt = ScheduleSection.objects.create(
                    schedule=main, project=sec.project or proj, code=sec.code,
                    title=sec.title, sort_order=order)
                sec.lines.update(schedule=main, section=tgt)
                sec.delete()
            # lines that never had a section
            other.lines.update(schedule=main)
            if proj is not None:
                main.lines.filter(project__isnull=True).update(project=proj)
            if not main.share_token and other.share_token:
                main.share_token = other.share_token
                main.save(update_fields=["share_token", "updated_at"])
            other.share_token = ""
            other.merged_into = main
            other.save(update_fields=["share_token", "merged_into",
                                      "updated_at"])
            odoc = other.document
            odoc.is_void = True
            odoc.save(update_fields=["is_void", "updated_at"])
            _record(odoc, "MERGED", actor,
                    comment=f"Folded into {main.document.ref} — one schedule "
                            f"per site")
            audit("document", odoc.id, "PSC_MERGED", actor=actor,
                  detail={"ref": odoc.ref, "into": main.document.ref,
                          "project": proj.code if proj else ""})
            folded.append(odoc.ref)
        doc = main.document
        if doc.status in ("SUBMITTED", "CONFIRMED") and \
                main.lines.filter(state="PROPOSED").exists():
            _set_status(doc, "DRAFT", "REOPEN", actor,
                        comment="Reopened: other projects' schedules folded "
                                "in — submit the site's plan as one",
                        notify=False)
        audit("document", doc.id, "PSC_MERGED_INTO", actor=actor,
              detail={"ref": doc.ref, "folded": folded,
                      "lines": main.lines.count()})
    return main, folded
