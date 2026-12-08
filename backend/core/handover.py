"""Handover — the dossier, assembled as the job runs.

There was no snag list, no taking-over or making-good record and no handover
pack, and `defects_liability_months` sat on the project unread by anything, so
the DLP clock did not exist (conformance audit 2026-08-28).

The design point, from the external review and confirmed by the owner
(2026-08-29): the dossier is created WITH the project. Records the app already
holds — an approved inspection request, an approved material submittal, a
passed test point — become CANDIDATES for it as they are produced. Handover is
then assembled by construction rather than reconstructed in the last
fortnight, which is when it is always reconstructed badly.
"""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date

from .audit import audit
from .models import (Document, HandoverDossier, HandoverItem,
                     HandoverTransmittal, HandoverTransmittalLine, SnagItem)

RECORDER_ROLES = {"SITE_ADMIN", "SITE_ENGINEER", "PM", "DIRECTOR", "ADMIN",
                  "QS", "PA"}
# Accepting the dossier on the client's behalf, and closing snags, is not a
# data-entry task.
CLOSER_ROLES = {"PM", "DIRECTOR", "ADMIN", "QS"}

# What a resort client asks for, as the starting checklist. Deliberately a
# default rather than a rule — a fit-out job and a pond wall do not owe the
# same pack, and the PM edits it.
DEFAULT_REQUIREMENTS = [
    ("AS_BUILT", "GENERAL", "As-built drawings — architectural"),
    ("AS_BUILT", "MEP", "As-built drawings — MEP"),
    ("INSPECTION", "CIVIL", "Inspection requests — civil / structural"),
    ("INSPECTION", "MEP", "Inspection requests — MEP"),
    ("INSPECTION", "FINISHES", "Inspection requests — finishes"),
    ("INSPECTION", "GENERAL", "Pre-handover checklists"),
    ("TEST", "CIVIL", "Concrete cube test reports"),
    ("TEST", "MEP", "MEP testing & commissioning records"),
    ("TEST", "MEP", "Water pressure / leak test certificates"),
    ("SUBMITTAL", "GENERAL", "Approved material submittals"),
    ("OM_MANUAL", "MEP", "O&M manuals"),
    ("WARRANTY", "GENERAL", "Warranties & guarantees"),
    ("CERTIFICATE", "GENERAL", "Statutory & authority certificates"),
    ("TRAINING", "MEP", "Client training records"),
    ("SPARES", "GENERAL", "Spares & attic stock schedule"),
]

# Which section a finished record naturally belongs in.
DOC_SECTION = {
    "IR": "INSPECTION",
    "MAR": "SUBMITTAL",
    "SD": "SUBMITTAL",
    "MS": "SUBMITTAL",
    "ITP": "TEST",
    # A work checklist, signed on site and verified. A failed one ends
    # FAILED and is never offered.
    "QC": "INSPECTION",
    # Cube tests, compaction, pressure tests: recorded as they happen and
    # PULLED into the pack, not uploaded at the end (owner 2026-08-29).
    "TR": "TEST",
    # The record drawing lands where the pack has been waiting for it.
    "ABD": "AS_BUILT",
}

# A pulled-in record the CLIENT has already approved is accepted on arrival —
# it went to them as a submittal and came back approved; sending it again on
# a handover transmittal would be asking twice (owner 2026-09-03). Internal
# records (an inspection, a test) are ours to hand over, so they stay
# Required until they do.
CLIENT_APPROVED = {"APPROVED", "APPROVED_WITH_COMMENTS"}


def _discipline_of(document):
    text = ((document.current_revision.payload or {}).get("discipline", "")
            if document.current_revision_id else "") or ""
    t = text.lower()
    if "mep" in t or "elec" in t or "plumb" in t or "mech" in t:
        return "MEP"
    if "civil" in t or "struct" in t:
        return "CIVIL"
    if "finish" in t:
        return "FINISHES"
    if "external" in t or "landscap" in t:
        return "EXTERNAL"
    return "GENERAL"


def _client_approved_on(document):
    block = ((document.current_revision.payload or {}).get("client_result")
             or {}) if document.current_revision_id else {}
    return (_as_date(block.get("approval_date"))
            or _as_date(block.get("inspection_date"))
            or timezone.localdate())
ACCEPTED_STATUSES = {"APPROVED", "APPROVED_WITH_COMMENTS", "VERIFIED",
                     "CLOSED", "RECORDED",
                     # A passed test is handover evidence. A failed one is
                     # not, and is deliberately never offered.
                     "PASSED"}


def _as_date(value):
    if isinstance(value, str) and value:
        return parse_date(value)
    return value or None


@transaction.atomic
def open_dossier(project, user, seed=True):
    """Create the dossier, with the standard checklist unless told not to."""
    dossier, created = HandoverDossier.objects.get_or_create(
        project=project, defaults={"created_by": user})
    if created and seed:
        HandoverItem.objects.bulk_create([
            HandoverItem(dossier=dossier, section=section,
                         discipline=discipline, title=title, sort_order=i)
            for i, (section, discipline, title)
            in enumerate(DEFAULT_REQUIREMENTS)])
        audit("project", project.id, "HANDOVER_OPENED", actor=user,
              detail={"items": len(DEFAULT_REQUIREMENTS)})
    return dossier, created


def candidates(dossier, limit=200):
    """Records already produced on this project that belong in the pack and
    are not in it yet. This is what makes the dossier assemble itself."""
    project = dossier.project
    already = set(dossier.items.filter(document__isnull=False)
                  .values_list("document_id", flat=True))
    docs = (Document.objects
            .filter(project=project, doc_type__in=DOC_SECTION.keys(),
                    is_void=False)
            .exclude(id__in=already)
            .order_by("doc_type", "ref")[:limit])
    out = []
    for doc in docs:
        if doc.status not in ACCEPTED_STATUSES:
            continue
        out.append({
            "document_id": doc.id, "ref": doc.ref, "doc_type": doc.doc_type,
            "status": doc.status, "doc_date": doc.doc_date,
            "suggested_section": DOC_SECTION.get(doc.doc_type, "OTHER"),
        })
    return out


@transaction.atomic
def add_item(dossier, data, user, file=None):
    title = (data.get("title") or "").strip()
    document = None
    if data.get("document_id"):
        document = Document.objects.filter(
            pk=data["document_id"], project=dossier.project).first()
        if document is None:
            return None, "That record does not belong to this project."
        if dossier.items.filter(document=document).exists():
            return None, f"{document.ref} is already in the pack."
        title = title or f"{document.doc_type} {document.ref}"
    if not title:
        return None, "What is this document?"

    section = data.get("section")
    if section not in dict(HandoverItem.Section.choices):
        section = (DOC_SECTION.get(document.doc_type, "OTHER")
                   if document else "OTHER")
    from .submittals import TO_CLIENT
    discipline = data.get("discipline") or (
        _discipline_of(document) if document else "GENERAL")
    approved = bool(document and document.doc_type in TO_CLIENT
                    and document.status in CLIENT_APPROVED)
    # The pack was opened with placeholders — "As-built drawings — MEP" —
    # waiting for exactly this record. Fill the placeholder rather than add
    # a second row beside it, or the pack shows the drawing AND still asks
    # for it (owner 2026-09-03). Same discipline only: a second MEP drawing
    # must not quietly fill the architectural slot and stop the pack asking
    # for the architectural set.
    placeholder = None
    if document:
        placeholder = dossier.items.filter(
            section=section, status="REQUIRED", discipline=discipline,
            document__isnull=True, file="").first()
    if placeholder is not None:
        item = placeholder
        item.document = document
        item.reference = (data.get("reference") or document.ref)[:80]
        if data.get("title"):
            item.title = title
    else:
        item = HandoverItem(
            dossier=dossier, section=section, discipline=discipline,
            title=title, reference=(data.get("reference") or "")[:80],
            description=(data.get("description") or "").strip(),
            document=document, file=file,
            notes=(data.get("notes") or "").strip())
    if approved:
        item.status = "ACCEPTED"
        item.provided_on = item.accepted_on = _client_approved_on(document)
        item.provided_by = user
    else:
        # Holding a document is not submitting it. An item with evidence is
        # READY to go on a transmittal; it stays REQUIRED until one is issued
        # (owner 2026-09-01).
        item.status = "REQUIRED"
    item.save()
    audit("project", dossier.project_id, "HANDOVER_ITEM_ADDED", actor=user,
          detail={"section": section, "title": item.title[:80],
                  "document": document.ref if document else "",
                  "accepted_on_pull": approved,
                  "filled_placeholder": placeholder is not None})
    return item, None


@transaction.atomic
def update_item(item, data, user, file=None):
    """Edit an item's own particulars. Its STATUS is not one of them beyond
    the two ends of the scale: submitted/accepted/returned are what happened
    to the document, recorded through a transmittal (owner 2026-09-01)."""
    changed = []
    for field in ("section", "discipline", "title", "reference",
                  "description", "notes"):
        if field in data:
            setattr(item, field, data[field])
            changed.append(field)
    if "status" in data:
        wanted = data["status"]
        if wanted not in HandoverItem.SETTABLE_BY_HAND:
            return item, ("An item becomes submitted, accepted or returned "
                          "through a transmittal — issue one, then record "
                          "what the client said.")
        # Standing a document down to Required/Not applicable while it is out
        # with the client would hide it from the transmittal it is on.
        if item.transmittal_lines.filter(result="",
                                         transmittal__status="ISSUED").exists():
            return item, ("This document is out with the client on "
                          f"{item.transmittal_lines.filter(result='').first().transmittal.ref}"
                          " — record their response first.")
        item.status = wanted
        changed.append("status")
    if file is not None:
        item.file = file
        changed.append("file")
    if changed:
        item.save()
        audit("project", item.dossier.project_id, "HANDOVER_ITEM_UPDATED",
              actor=user, detail={"item": item.title[:60],
                                  "fields": sorted(set(changed))})
    return item, None


def completeness(dossier):
    """How ready the pack is, by section — the number a PM is asked for at
    every progress meeting in the last month of a job."""
    rows = {}
    total = satisfied = returned = 0
    for item in dossier.items.all():
        bucket = rows.setdefault(item.section, {"required": 0, "provided": 0,
                                                "accepted": 0,
                                                "returned": 0})
        if item.status == "NOT_APPLICABLE":
            continue
        bucket["required"] += 1
        total += 1
        if item.is_satisfied:
            bucket["provided"] += 1
            satisfied += 1
        if item.status == "ACCEPTED":
            bucket["accepted"] += 1
        if item.status == "RETURNED":
            bucket["returned"] = bucket.get("returned", 0) + 1
            returned += 1
    for bucket in rows.values():
        bucket["pct"] = (round(100 * bucket["provided"] / bucket["required"])
                         if bucket["required"] else 0)
    accepted = sum(b["accepted"] for b in rows.values())
    return {
        "sections": rows,
        "required": total, "provided": satisfied, "returned": returned,
        "accepted": accepted,
        "pct": round(100 * satisfied / total) if total else 0,
        # What the client has actually signed off, which is the number that
        # matters at taking-over — "provided" only means it left the building.
        "accepted_pct": round(100 * accepted / total) if total else 0,
    }


# ---- transmittals: the act of submission ---------------------------------
#
# A document is not "provided" because somebody ticked it. It is provided when
# it goes to the Engineer under a reference, on a date, with a review period
# running — and it is accepted when they say so.

TRANSMITTAL_EDITOR_ROLES = RECORDER_ROLES
# Issuing to the client, and recording what they said back, is not data entry.
TRANSMITTAL_ISSUER_ROLES = CLOSER_ROLES

# What the client's verdict does to the document.
RESULT_STATUS = {
    "APPROVED": "ACCEPTED",
    # Accepted, but a corrected copy is expected for the record — the same
    # reading the MAR gives it, where Part C closes the comments.
    "APPROVED_WITH_COMMENTS": "ACCEPTED",
    "REJECTED": "RETURNED",
}


def next_transmittal_ref(dossier):
    last = dossier.transmittals.order_by("-seq").first()
    seq = (last.seq if last else 0) + 1
    return seq, f"HO-TR-{seq:02d}"


@transaction.atomic
def create_transmittal(dossier, data, user):
    seq, ref = next_transmittal_ref(dossier)
    t = HandoverTransmittal.objects.create(
        dossier=dossier, seq=seq, ref=ref,
        subject=(data.get("subject") or "").strip(),
        covering_note=(data.get("covering_note") or "").strip(),
        addressed_to=(data.get("addressed_to") or "").strip(),
        organisation=(data.get("organisation") or "").strip(),
        response_days=int(data.get("response_days") or 14),
        created_by=user)
    problem = set_transmittal_items(t, data.get("item_ids") or [], user)
    if problem:
        raise ValueError(problem)
    audit("project", dossier.project_id, "HANDOVER_TRANSMITTAL_CREATED",
          actor=user, detail={"ref": t.ref})
    return t


def submittable(dossier):
    """Documents that can go on a transmittal: owed, evidenced, and not
    already out with the client. A returned one comes back round — that is
    the resubmission."""
    out = set(HandoverTransmittalLine.objects.filter(
        transmittal__dossier=dossier, result="",
        transmittal__status="ISSUED").values_list("item_id", flat=True))
    return [i for i in dossier.items.exclude(status="NOT_APPLICABLE")
            if i.id not in out and i.has_evidence]


def set_transmittal_items(t, item_ids, user):
    """Replace a draft transmittal's contents."""
    if t.status != "DRAFT":
        return "This transmittal has been issued — its contents are fixed."
    allowed = {i.id: i for i in submittable(t.dossier)}
    keep = []
    for n, raw in enumerate(item_ids):
        item = allowed.get(int(raw))
        if item is None:
            continue
        line, _ = HandoverTransmittalLine.objects.get_or_create(
            transmittal=t, item=item,
            defaults={"revision": item.revision, "sort_order": n})
        keep.append(line.id)
    t.lines.exclude(id__in=keep).delete()
    return None


@transaction.atomic
def issue_transmittal(t, data, user):
    if t.status != "DRAFT":
        return "This transmittal has already been issued."
    if not t.lines.exists():
        return "Add at least one document before issuing."
    if not (t.addressed_to or t.organisation):
        return "Say who the transmittal is addressed to."
    t.issued_on = _as_date(data.get("issued_on")) or timezone.localdate()
    t.response_days = int(data.get("response_days") or t.response_days or 14)
    t.response_due_on = t.issued_on + timedelta(days=t.response_days)
    t.issued_by = user
    t.status = "ISSUED"
    t.save()
    for line in t.lines.select_related("item"):
        item = line.item
        # The revision is stamped at issue, not at drafting — the document may
        # have been re-uploaded while the transmittal sat in draft.
        line.revision = item.revision
        line.save(update_fields=["revision"])
        item.status = "SUBMITTED"
        item.provided_on = t.issued_on
        item.provided_by = user
        item.save(update_fields=["status", "provided_on", "provided_by"])
    audit("project", t.dossier.project_id, "HANDOVER_TRANSMITTAL_ISSUED",
          actor=user, detail={"ref": t.ref, "documents": t.lines.count(),
                              "due": str(t.response_due_on)})
    return None


@transaction.atomic
def record_response(line, data, user):
    """What the Engineer said about one document.

    The client has no login here, so this is our record of their decision —
    which is why it carries both who decided and who wrote it down.
    """
    result = data.get("result")
    if result not in RESULT_STATUS:
        return "Choose approved, approved with comments, or rejected."
    if line.transmittal.status == "DRAFT":
        return "This transmittal has not been issued yet."
    line.result = result
    line.result_on = _as_date(data.get("result_on")) or timezone.localdate()
    line.reviewed_by = (data.get("reviewed_by") or "").strip()
    line.position = (data.get("position") or "").strip()
    line.reply_ref = (data.get("reply_ref") or "").strip()
    line.comments = (data.get("comments") or "").strip()
    line.recorded_by = user
    line.recorded_at = timezone.now()
    line.save()

    item = line.item
    item.status = RESULT_STATUS[result]
    if item.status == "ACCEPTED":
        item.accepted_on = line.result_on
    else:
        # Returned: it comes back as the next revision, and is owed again.
        item.accepted_on = None
        item.revision = line.revision + 1
    item.save(update_fields=["status", "accepted_on", "revision"])

    t = line.transmittal
    if t.status == "ISSUED" and not t.lines.filter(result="").exists():
        t.status = "CLOSED"
        t.save(update_fields=["status"])
    audit("project", t.dossier.project_id, "HANDOVER_RESPONSE_RECORDED",
          actor=user, detail={"ref": t.ref, "item": item.title[:60],
                              "result": result})
    return None


def transmittal_pdf_context(t):
    """The transmittal as the Engineer receives it — grouped by section, with
    a receipt block, because a transmittal's whole purpose is to be a thing
    somebody signed for."""
    from .pdf import company_info, logo_src
    sections, current = [], None
    for line in t.lines.select_related("item").order_by(
            "item__section", "sort_order", "id"):
        label = line.item.get_section_display()
        if current is None or current["label"] != label:
            current = {"label": label, "lines": []}
            sections.append(current)
        current["lines"].append(line)
    return {
        "t": t, "lines": list(t.lines.all()), "sections": sections,
        "project": t.dossier.project,
        "subline": f"{t.ref}  ·  {t.dossier.project.code}",
        "logo_src": logo_src(), "co": company_info(),
    }


def transmittal_summary(dossier):
    """What is out with the client, and what is late."""
    rows = []
    for t in dossier.transmittals.prefetch_related("lines"):
        lines = list(t.lines.all())
        rows.append({
            "id": t.id, "ref": t.ref, "status": t.status,
            "documents": len(lines),
            "answered": sum(1 for x in lines if x.result),
            "issued_on": t.issued_on, "due": t.response_due_on,
            "overdue": t.is_overdue,
        })
    return rows


# ---- snags --------------------------------------------------------------

def next_snag_ref(dossier):
    last = dossier.snags.order_by("-id").first()
    n = 1
    if last is not None:
        try:
            n = int(str(last.ref_no).rsplit("-", 1)[-1]) + 1
        except ValueError:
            n = dossier.snags.count() + 1
    return f"SNG-{n:04d}"


@transaction.atomic
def raise_snag(dossier, data, user, photo=None, unit=None):
    if not (data.get("description") or "").strip():
        return None, "What is the defect?"
    if unit is None and data.get("unit_id"):
        unit = dossier.project.units.filter(pk=data.get("unit_id")).first()
    if unit is not None and not (data.get("location") or "").strip():
        data = {**{k: data.get(k) for k in data}, "location": unit.ref}
    if not (data.get("location") or "").strip():
        return None, "Where is it? A snag without a location cannot be found."
    snag = SnagItem.objects.create(
        dossier=dossier, ref_no=next_snag_ref(dossier),
        location=data["location"].strip(),
        discipline=data.get("discipline") or "GENERAL",
        description=data["description"].strip(),
        raised_on=_as_date(data.get("raised_on")) or timezone.localdate(),
        raised_by=user, owner_id=data.get("owner_id") or None,
        owner_note=(data.get("owner_note") or "").strip(),
        due_date=_as_date(data.get("due_date")),
        photo=photo, unit=unit,
        severity=("MAJOR" if str(data.get("severity") or "").upper()
                  == "MAJOR" else "MINOR"),
        # a unit handed over on its own is in ITS defects period from then
        in_dlp=bool(dossier.taking_over_on
                    or (unit is not None
                        and getattr(getattr(unit, "handover", None),
                                    "handed_over_on", None))))
    audit("project", dossier.project_id, "SNAG_RAISED", actor=user,
          detail={"ref": snag.ref_no, "location": snag.location[:60],
                  "in_dlp": snag.in_dlp})
    return snag, None


@transaction.atomic
def update_snag(snag, data, user):
    changed = []
    if "severity" in data and data["severity"] in ("MINOR", "MAJOR"):
        snag.severity = data["severity"]
        changed.append("severity")
    for field in ("status", "location", "description", "discipline",
                  "owner_note", "due_date"):
        if field in data:
            setattr(snag, field, data[field] or None
                    if field == "due_date" else data[field])
            changed.append(field)
    if "owner_id" in data:
        snag.owner_id = data["owner_id"] or None
        changed.append("owner")
    if snag.status == "FIXED" and snag.fixed_on is None:
        snag.fixed_on = timezone.localdate()
        changed.append("fixed_on")
    if snag.status == "CLOSED" and snag.closed_on is None:
        snag.closed_on = timezone.localdate()
        snag.closed_by = user
        changed += ["closed_on", "closed_by"]
    if changed:
        snag.save()
        audit("project", snag.dossier.project_id, "SNAG_UPDATED", actor=user,
              detail={"ref": snag.ref_no, "fields": sorted(set(changed))})
    return snag


def snag_summary(dossier):
    rows = list(dossier.snags.all())
    today = timezone.localdate()
    return {
        "total": len(rows),
        "open": sum(1 for s in rows if s.is_open),
        "overdue": sum(1 for s in rows
                       if s.is_open and s.due_date and s.due_date < today),
        "in_dlp": sum(1 for s in rows if s.in_dlp),
        "closed": sum(1 for s in rows if s.status == "CLOSED"),
    }


@transaction.atomic
def record_milestone(dossier, data, user):
    """Taking-over and making-good. Recording taking-over starts the
    defects-liability clock, which previously did not exist.

    Returns an error, or None. Once the project is going over on Planet's own
    certificate (core/project_handover.py) its date and reference are that
    certificate's, set by the handover itself — not typed over here."""
    if dossier.certificate_status:
        for field in ("taking_over_on", "taking_over_ref"):
            if field not in data:
                continue
            wanted = (_as_date(data[field]) if field == "taking_over_on"
                      else (data[field] or ""))
            if wanted != getattr(dossier, field):
                return ("The project is being handed over on certificate "
                        f"{dossier.certificate_no or 'PHC'} — its date is "
                        "recorded with the handover, above.")
    changed = []
    for field in ("taking_over_on", "making_good_on"):
        if field in data:
            setattr(dossier, field, _as_date(data[field]))
            changed.append(field)
    for field in ("taking_over_ref", "making_good_ref", "notes"):
        if field in data:
            setattr(dossier, field, data[field])
            changed.append(field)
    if "target_date" in data:
        dossier.target_date = _as_date(data["target_date"])
        changed.append("target_date")
    if changed:
        dossier.save()
        audit("project", dossier.project_id, "HANDOVER_MILESTONE",
              actor=user,
              detail={"fields": sorted(changed),
                      "dlp_ends": str(dossier.defects_liability_ends() or "")})
    return None


@transaction.atomic
def set_no_documents(dossier, none_owed, user):
    """Some clients want no as-builts, manuals or certificates — only the
    handover itself (owner 2026-12-08). One step marks every document still
    simply owed as not applicable; documents that already went to the client,
    or came back from them, are left as they are. The other way puts every
    item marked not applicable back on the list."""
    if none_owed:
        items = dossier.items.filter(status="REQUIRED")
        to = "NOT_APPLICABLE"
    else:
        items = dossier.items.filter(status="NOT_APPLICABLE")
        to = "REQUIRED"
    n = items.update(status=to)
    audit("project", dossier.project_id,
          "HANDOVER_NO_DOCUMENTS" if none_owed else "HANDOVER_CHECKLIST_BACK",
          actor=user, detail={"items": n})
    return n
