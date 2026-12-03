"""Work checklists — the foreman's signed procedure sheet (owner 2026-12-02).

Specialised work goes wrong in its order, not its materials: a pool tiled
before its pond test, vinyl laid on a damp screed, thatch over a membrane
nobody tested. For each such work the library holds the checks its foreman
follows before, during and after the job, with the points where the work
must stop until the engineer has signed.

A checklist is generated for one job — this work, at this place, under this
foreman — printed, marked and signed by hand on site, and the signed sheet
uploaded. The ticks stay on the paper: the upload records only how it came
out, and names any check that failed, so the site is not asked to type the
sheet twice. A failed check can raise a non-conformance. QA/QC then verifies
the sheet; a verified one is offered to the project's handover dossier, a
failed one never is.

Rules, in one place:
- the library belongs to whoever holds QA/QC access, the Director and Admin;
- a checklist copies its work's checks when it is generated, so editing the
  library never alters a sheet already printed;
- the signed copy is of the PRINTED sheet: a draft is printed first, and a
  printed sheet that is edited goes back to draft;
- nothing here stops the work — the hold points are signed on the paper and
  confirmed at upload.
"""
import re
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date

from . import quality
from .audit import audit
from .models import Project, User, WorkChecklist, WorkChecklistTemplate

QAQC = User.QAQC
# who generates a checklist and uploads its signed sheet: the site team
SITE_ROLES = ("SITE_ADMIN", "SITE_ENGINEER", "PM")
GENERATE_ROLES = SITE_ROLES + ("DIRECTOR", "ADMIN")
LIBRARY_ROLES = ("SITE_ENGINEER", "PM", "DIRECTOR", "ADMIN")
UNSIGNED_HOURS = 48
OPEN_STATUSES = ("DRAFT", "PRINTED")


# ---- who may do what -------------------------------------------------------

def is_qaqc(user):
    return user.has_role(QAQC)


def can_edit_library(user):
    """On some sites the site engineer is the QA/QC, so the engineers and
    the PMs keep the library too (owner 2026-12-03). It is one library for
    the company: a change is a new revision, with who made it on the trail."""
    return is_qaqc(user) or user.role in LIBRARY_ROLES


def site_ids(user):
    """None = every site. QA/QC is a company function, so whoever holds it
    reads every site's checklists whatever their own role is scoped to."""
    if is_qaqc(user):
        return None
    from .permissions import scoped_site_ids
    return scoped_site_ids(user)


def _site_ok(user, site):
    ids = site_ids(user)
    return ids is None or site.id in ids


def can_generate(user, site):
    return ((user.role in GENERATE_ROLES or is_qaqc(user))
            and _site_ok(user, site))


def can_verify(user, c):
    """QA/QC; the site's own PM; the Director; Admin."""
    if is_qaqc(user) or user.role in ("DIRECTOR", "ADMIN"):
        return True
    return user.role == "PM" and c.document.site.is_current_pm(user)


def can_raise_ncr(user, c):
    return ((user.role in quality.RAISER_ROLES or is_qaqc(user))
            and _site_ok(user, c.document.site))


def scoped(user):
    qs = WorkChecklist.objects.select_related(
        "document", "document__site", "document__project",
        "document__created_by", "template", "uploaded_by", "verified_by")
    ids = site_ids(user)
    return qs if ids is None else qs.filter(document__site_id__in=ids)


# ---- the library -----------------------------------------------------------

def clean_stages(stages):
    """(stages, error) — the procedure as the library stores it."""
    out = []
    for st in stages or []:
        name = str((st or {}).get("name") or "").strip()[:80]
        checks = []
        for ch in (st or {}).get("checks") or []:
            text = str((ch or {}).get("text") or "").strip()
            if not text:
                continue
            checks.append({
                "text": text,
                "criterion": str(ch.get("criterion") or "").strip(),
                "hold": bool(ch.get("hold"))})
        if not checks:
            continue
        if not name:
            return None, "Name each stage — before starting, during, after."
        out.append({"name": name, "checks": checks})
    if not out:
        return None, "A checklist needs at least one check."
    return out, None


def numbered(stages):
    """The checks as the sheet numbers them: 1..n straight through the
    stages. That number is what a failed check is named by."""
    rows, no = [], 0
    for st in stages or []:
        for ch in st.get("checks") or []:
            no += 1
            rows.append({"no": no, "stage": st.get("name", ""), **ch})
    return rows


def counts(stages):
    rows = numbered(stages)
    return {"checks": len(rows),
            "holds": sum(1 for r in rows if r.get("hold"))}


def _key_for(name):
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32] or "work"
    key, n = base, 1
    while WorkChecklistTemplate.objects.filter(key=key).exists():
        n += 1
        key = f"{base}-{n}"
    return key


@transaction.atomic
def save_template(data, user, template=None):
    """Add a work to the library, or change one. A change to the checks
    themselves is a new revision; a new name or note is not."""
    if not can_edit_library(user):
        return None, ("The checklist library is kept by QA/QC, the site "
                      "engineers and the PMs.")
    name = (data.get("name") or "").strip()[:160]
    if not name:
        return None, "Name the work."
    stages, err = clean_stages(data.get("stages"))
    if err:
        return None, err
    new = template is None
    t = template or WorkChecklistTemplate(key=_key_for(name))
    changed = (not new) and t.stages != stages
    t.name = name
    t.scope = (data.get("scope") or "").strip()
    t.references = (data.get("references") or "").strip()
    t.stages = stages
    if "is_active" in data:
        t.is_active = bool(data.get("is_active"))
    if new:
        last = WorkChecklistTemplate.objects.order_by("-sort_order").first()
        t.sort_order = (last.sort_order if last else 0) + 10
    if changed:
        t.revision += 1
    t.updated_by = user
    t.save()
    audit("work_checklist_template", t.id,
          "CHECKLIST_WORK_ADDED" if new else "CHECKLIST_WORK_CHANGED",
          actor=user, detail={"work": t.name, "revision": t.revision,
                              "active": t.is_active, **counts(stages)})
    return t, None


# ---- a checklist for one job -----------------------------------------------

def _as_date(value):
    if isinstance(value, str) and value:
        return parse_date(value)
    return value or None


def _details(data, site, current=None):
    """(fields, error) — where, under whom, when, and for which project."""
    location = (data.get("location") or "").strip()
    if not location:
        return None, "Say where the work is — the villa, pool or room."
    foreman = (data.get("foreman_name") or "").strip()[:120]
    if not foreman:
        return None, "Name the foreman or supervisor who will sign it."
    day = _as_date(data.get("work_date")) or (
        current.document.doc_date if current else timezone.localdate())
    project = None
    pid = data.get("project_id") if "project_id" in data else (
        current.document.project_id if current else None)
    if pid:
        project = Project.objects.filter(pk=pid, site=site).first()
        if project is None:
            return None, "That project is not on this site."
    return {"location": location, "foreman_name": foreman, "day": day,
            "project": project,
            "notes": (data.get("notes") or "").strip()}, None


@transaction.atomic
def create(*, user, site, data):
    if not can_generate(user, site):
        return None, "You can generate checklists only for your own site."
    t = WorkChecklistTemplate.objects.filter(
        pk=data.get("template_id") or 0, is_active=True).first()
    if t is None:
        return None, "Choose the work from the library."
    f, err = _details(data, site)
    if err:
        return None, err
    doc = quality._new_document("QC", site, user, f["day"], "DRAFT",
                                f["project"])
    c = WorkChecklist.objects.create(
        document=doc, template=t, template_revision=t.revision,
        work_name=t.name, scope=t.scope, references=t.references,
        stages=t.stages, location=f["location"],
        foreman_name=f["foreman_name"], notes=f["notes"])
    audit("document", doc.id, "CHECKLIST_GENERATED", actor=user,
          to_state="DRAFT",
          detail={"ref": doc.ref, "work": t.name, "revision": t.revision,
                  "location": c.location[:80], **counts(c.stages)})
    return c, None


@transaction.atomic
def edit(c, data, user):
    doc = c.document
    if doc.status not in OPEN_STATUSES:
        return "The signed sheet is in — it stands as it was signed."
    if not can_generate(user, doc.site):
        return "You can change checklists only for your own site."
    f, err = _details({"location": c.location,
                       "foreman_name": c.foreman_name, "notes": c.notes,
                       **data}, doc.site, current=c)
    if err:
        return err
    c.location, c.foreman_name, c.notes = (f["location"], f["foreman_name"],
                                           f["notes"])
    doc.doc_date, doc.project = f["day"], f["project"]
    if doc.status == "PRINTED":       # the printed sheet no longer matches
        doc.status, c.printed_at = "DRAFT", None
    c.save()
    doc.save(update_fields=["doc_date", "project", "status", "updated_at"])
    return None


def mark_printed(c, user):
    doc = c.document
    if doc.status == "DRAFT" and can_generate(user, doc.site):
        doc.status = "PRINTED"
        c.printed_at = timezone.now()
        doc.save(update_fields=["status", "updated_at"])
        c.save(update_fields=["printed_at"])
        audit("document", doc.id, "CHECKLIST_PRINTED", actor=user,
              from_state="DRAFT", to_state="PRINTED", detail={"ref": doc.ref})


def _failed(c, raw):
    """(rows, error) — the failed checks named at upload, against the
    sheet's own numbering."""
    by_no = {r["no"]: r for r in numbered(c.stages)}
    rows, seen = [], set()
    for item in raw or []:
        try:
            no = int((item or {}).get("no"))
        except (TypeError, ValueError):
            return None, "Name each failed check by its number on the sheet."
        if no not in by_no:
            return None, f"There is no check {no} on this sheet."
        if no in seen:
            continue
        seen.add(no)
        rows.append({"no": no,
                     "note": str(item.get("note") or "").strip()[:500]})
    return sorted(rows, key=lambda r: r["no"]), None


@transaction.atomic
def upload_signed(c, user, files, data):
    """The signed sheet completes the checklist. What is recorded is how it
    came out — the ticks themselves stay on the paper."""
    from . import signed_sheets
    doc = c.document
    if doc.status in ("SIGNED", "VERIFIED", "FAILED"):
        return "The signed sheet is already in."
    if doc.status == "CANCELLED":
        return "This checklist was cancelled."
    if not can_generate(user, doc.site):
        return "You can upload sheets only for your own site."
    if doc.status == "DRAFT":
        return "Print the sheet first — the signed copy is that sheet."
    result = data.get("result")
    if result not in dict(WorkChecklist.Result.choices):
        return "Say how it came out: passed, passed with remarks, or failed."
    failed, err = _failed(c, data.get("failed_checks"))
    if err:
        return err
    remarks = (data.get("remarks") or "").strip()
    if result == "FAIL" and not failed:
        return "Name the checks that failed, by their number on the sheet."
    if result != "FAIL" and failed:
        return ("A sheet with a failed check has not passed — record it as "
                "failed.")
    if result == "REMARKS" and not remarks:
        return "Write the remarks the sheet was passed with."
    if (result != "FAIL" and counts(c.stages)["holds"]
            and not data.get("holds_signed")):
        return ("Confirm the engineer has signed every hold point on the "
                "sheet. If one is not signed, that check has failed.")
    signed_on = _as_date(data.get("signed_on")) or timezone.localdate()
    if signed_on > timezone.localdate():
        return "The sheet cannot be signed on a day that has not come."
    pdf, err = signed_sheets.join(files)
    if err:
        return err
    c.signed_copy.save(f"{doc.ref}-signed.pdf", pdf, save=False)
    c.signed_on, c.result = signed_on, result
    c.failed_checks, c.remarks = failed, remarks
    c.uploaded_by, c.uploaded_at = user, timezone.now()
    c.return_note = ""
    c.save()
    doc.status = "SIGNED"
    doc.save(update_fields=["status", "updated_at"])
    audit("document", doc.id, "CHECKLIST_SIGNED", actor=user,
          from_state="PRINTED", to_state="SIGNED",
          detail={"ref": doc.ref, "result": result,
                  "failed": [r["no"] for r in failed]})
    _notify_verifiers(c, user)
    return None


@transaction.atomic
def verify(c, user):
    doc = c.document
    if doc.status != "SIGNED":
        return "Only a checklist with its signed sheet is verified."
    if not can_verify(user, c):
        return "QA/QC or the site's PM verifies a checklist."
    doc.status = "FAILED" if c.result == "FAIL" else "VERIFIED"
    c.verified_by, c.verified_at = user, timezone.now()
    c.save(update_fields=["verified_by", "verified_at"])
    doc.save(update_fields=["status", "updated_at"])
    audit("document", doc.id, "CHECKLIST_VERIFIED", actor=user,
          from_state="SIGNED", to_state=doc.status,
          detail={"ref": doc.ref, "result": c.result})
    return None


@transaction.atomic
def send_back(c, user, note):
    """The upload is not the sheet it should be — unreadable, a page
    missing, a signature missing. It returns to the site for a better one;
    what was recorded with it is cleared."""
    doc = c.document
    if doc.status != "SIGNED":
        return "Only an uploaded sheet waiting for verification is sent back."
    if not can_verify(user, c):
        return "QA/QC or the site's PM verifies a checklist."
    note = (note or "").strip()
    if not note:
        return "Say what is wrong with the sheet, so the site can put it right."
    doc.status = "PRINTED"
    c.return_note = note
    c.result, c.failed_checks, c.remarks = "", [], ""
    c.signed_on = None
    c.save()
    doc.save(update_fields=["status", "updated_at"])
    audit("document", doc.id, "CHECKLIST_SENT_BACK", actor=user,
          from_state="SIGNED", to_state="PRINTED",
          detail={"ref": doc.ref, "note": note[:200]})
    if c.uploaded_by_id and c.uploaded_by_id != user.id:
        from .notify import notify_user
        notify_user(c.uploaded_by, f"Checklist sent back — {doc.ref}",
                    note[:160], doc=doc, category="approval")
    return None


@transaction.atomic
def cancel(c, user, reason):
    doc = c.document
    if doc.status not in OPEN_STATUSES:
        return "A signed checklist stands — it is the record of the work."
    if not can_generate(user, doc.site):
        return "You can cancel checklists only for your own site."
    reason = (reason or "").strip()
    if not reason:
        return "Say why it is cancelled."
    was = doc.status
    doc.status = "CANCELLED"
    c.notes = (c.notes + f"\nCancelled: {reason}").strip()
    c.save(update_fields=["notes"])
    doc.save(update_fields=["status", "updated_at"])
    audit("document", doc.id, "CHECKLIST_CANCELLED", actor=user,
          from_state=was, to_state="CANCELLED",
          detail={"ref": doc.ref, "reason": reason[:200]})
    return None


@transaction.atomic
def raise_ncr(c, user, data):
    """A failed check straight into the non-conformance register, carrying
    the check's own acceptance as the requirement it breached."""
    doc = c.document
    if doc.status not in ("SIGNED", "VERIFIED", "FAILED"):
        return None, "A non-conformance is raised from the signed sheet."
    if not can_raise_ncr(user, c):
        return None, "Not allowed."
    try:
        no = int(data.get("no"))
    except (TypeError, ValueError):
        return None, "Which check?"
    failed = {r["no"]: r for r in c.failed_checks or []}
    if no not in failed:
        return None, f"Check {no} was not recorded as failed on this sheet."
    existing = c.ncrs.filter(work_checklist_check=no).first()
    if existing is not None:
        return None, f"{existing.document.ref} already covers check {no}."
    check = next(r for r in numbered(c.stages) if r["no"] == no)
    note = failed[no].get("note") or ""
    requirement = (check.get("criterion") or check["text"]).strip()
    if c.references:
        requirement += f" ({c.references})"
    ncr, problem = quality.raise_ncr(
        site=doc.site, user=user, project=doc.project,
        data={"category": data.get("category") or "WORKMANSHIP",
              "severity": data.get("severity") or "MINOR",
              "location": c.location,
              "description": (data.get("description") or (
                  f"{c.work_name}, {doc.ref} check {no} failed: "
                  f"{check['text']}." + (f" {note}" if note else ""))),
              "requirement": requirement})
    if problem:
        return None, problem
    ncr.work_checklist, ncr.work_checklist_check = c, no
    ncr.save(update_fields=["work_checklist", "work_checklist_check"])
    audit("document", doc.id, "CHECKLIST_NCR_RAISED", actor=user,
          detail={"ref": doc.ref, "check": no, "ncr": ncr.document.ref})
    return ncr, None


# ---- queues ----------------------------------------------------------------

def _notify_verifiers(c, actor):
    from .notify import notify_user
    doc = c.document
    who = {u.id: u for u in doc.site.current_pms()}
    for u in User.objects.filter(is_active=True).exclude(extra_roles=[]):
        if is_qaqc(u):
            who[u.id] = u
    for u in who.values():
        if u.is_active and u.id != actor.id:
            notify_user(u, f"Checklist to verify — {doc.ref}",
                        f"{doc.site.code} · {c.work_name} · {c.location}"[:160],
                        doc=doc, category="approval")


def to_verify(user):
    """Signed sheets waiting on this person. The Director and Admin can
    verify any, but it is not their queue: it is QA/QC's and the site PM's."""
    if not (is_qaqc(user) or user.role == "PM"):
        return []
    return [c for c in scoped(user).filter(document__status="SIGNED")
            if can_verify(user, c)]


def unsigned_for(user):
    """Sheets printed more than 48 hours ago with no signed copy — the site
    team's to chase."""
    if user.role not in SITE_ROLES:
        return []
    cut = timezone.now() - timedelta(hours=UNSIGNED_HOURS)
    return list(scoped(user).filter(document__status="PRINTED",
                                    printed_at__lte=cut))
