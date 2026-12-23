"""Handing the whole project over on a certificate (owner 2026-12-08).

Until now the Taking over tab only RECORDED a date and the reference of a
certificate made somewhere else, and the only paper that went to a client was
a transmittal of handover documents — which needs documents. A job whose
client wants no as-builts, no O&M manuals, nothing but the handover itself
had no way to produce the one document it did need.

This is the unit handover (core/unit_handover.py) for the whole project:
offered for inspection → walked jointly with the client → taken over on a
certificate Planet prints and the client signs. The owner's rules:
  * the document pack does NOT hold the handover — whatever is still owed
    prints on the certificate as documents to follow;
  * a MAJOR snag still open holds it; minor snags go on the certificate;
  * taking over starts the defects-liability clock, exactly as typing the
    date in did; the Making-Good certificate is for later.
"""
from datetime import date

from django.db import transaction
from django.utils import timezone

from . import billing, handover
from .audit import audit

RECORD_ROLES = handover.RECORDER_ROLES    # offer, inspect, file the copy
# Taking over starts the defects clock: the people who could already record
# it, and who take a step back.
TAKE_OVER_ROLES = handover.CLOSER_ROLES


def _date(v):
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)) if v else None
    except ValueError:
        return None


def _text(data, key, limit=None):
    v = str(data.get(key) or "").strip()
    if limit:
        v = " ".join(v.split())[:limit]
    return v


def certificate_number(project):
    return f"PHC-{project.code}"


def open_snags(dossier):
    """Snags still to be put right at handover. One found in the defects
    period of a unit already handed over is that unit's business."""
    return [s for s in dossier.snags.select_related("unit").order_by("id")
            if s.is_open and not s.in_dlp]


def documents_to_follow(dossier):
    """What the pack still owes: everything not accepted and not marked not
    applicable. It does not hold the handover; it prints on the certificate
    so the client signs knowing what is still to come."""
    labels = {"REQUIRED": "To be provided", "SUBMITTED": "With the client for "
              "review", "RETURNED": "Returned — to be resubmitted"}
    return [{"title": i.title, "section": i.get_section_display(),
             "reference": i.reference, "status": i.status,
             "state": labels.get(i.status, i.status)}
            for i in dossier.items.order_by("sort_order", "id")
            if i.status not in ("ACCEPTED", "NOT_APPLICABLE")]


@transaction.atomic
def offer(dossier, data, user):
    if dossier.certificate_status:
        return "The project has already been offered for handover."
    if dossier.taking_over_on:
        return (f"Taking over is already recorded on {dossier.taking_over_on}"
                + (f" ({dossier.taking_over_ref})" if dossier.taking_over_ref
                   else "") + ". Clear that date below to hand over on "
                "Planet's certificate instead.")
    dossier.certificate_status = "OFFERED"
    dossier.offered_on = _date(data.get("offered_on")) or timezone.localdate()
    dossier.offered_by = user
    dossier.proposed_inspection = _date(data.get("proposed_inspection"))
    dossier.offer_notes = _text(data, "notes")
    dossier.save()
    audit("project", dossier.project_id, "PROJECT_OFFERED_FOR_HANDOVER",
          actor=user, detail={"inspection": str(dossier.proposed_inspection
                                                or "")})
    return None


@transaction.atomic
def record_inspection(dossier, data, user):
    """The joint walk-round. It issues the number the certificate carries."""
    if not dossier.certificate_status:
        return "Offer the project for handover first."
    if dossier.certificate_status == "TAKEN_OVER":
        return "The project has already been taken over."
    on = _date(data.get("inspected_on"))
    if on is None:
        return "Give the date of the inspection."
    if on > timezone.localdate():
        return "The inspection date is in the future."
    if dossier.offered_on and on < dossier.offered_on:
        return "The inspection is dated before the offer."
    who = _text(data, "client_attendees")
    if not who:
        return "Say who attended for the client."
    dossier.inspected_on, dossier.client_attendees = on, who
    dossier.our_attendees = _text(data, "our_attendees")
    dossier.inspection_notes = _text(data, "inspection_notes")
    dossier.certificate_status = "INSPECTED"
    if not dossier.certificate_no:
        dossier.certificate_no = certificate_number(dossier.project)
    dossier.save()
    audit("project", dossier.project_id, "PROJECT_HANDOVER_INSPECTED",
          actor=user, detail={"on": str(on),
                              "open_snags": len(open_snags(dossier))})
    return None


def handover_block(dossier):
    """Why the project cannot be taken over now, or None."""
    if dossier.certificate_status in ("", "OFFERED"):
        return "Record the joint inspection first."
    if dossier.certificate_status == "TAKEN_OVER":
        return "The project has already been taken over."
    major = [s.ref_no for s in open_snags(dossier) if s.severity == "MAJOR"]
    if major:
        return ("Major snags are still open: " + ", ".join(major) + ". Close "
                "them, or mark them minor if the client takes the works over "
                "with them.")
    return None


@transaction.atomic
def take_over(dossier, data, user, signed_copy=None):
    """The client has taken the works. The defects period starts here."""
    block = handover_block(dossier)
    if block:
        return block
    on = _date(data.get("taken_over_on"))
    if on is None:
        return "Give the date of handover."
    if on > timezone.localdate():
        return "The handover date is in the future."
    if on < dossier.inspected_on:
        return "The handover is dated before the inspection."
    signer = _text(data, "client_signatory", 120)
    if not signer:
        return "Say who signed for the client."
    dossier.client_signatory = signer
    dossier.client_position = _text(data, "client_position", 120)
    dossier.certificate_status = "TAKEN_OVER"
    dossier.taking_over_on = on
    dossier.taking_over_ref = dossier.certificate_no
    dossier.taken_over_recorded_by = user
    if signed_copy is not None:
        dossier.signed_copy = signed_copy
    dossier.save()
    audit("project", dossier.project_id, "PROJECT_TAKEN_OVER", actor=user,
          detail={"on": str(on), "certificate": dossier.certificate_no,
                  "open_snags": len(open_snags(dossier)),
                  "documents_to_follow": len(documents_to_follow(dossier)),
                  "dlp_ends": str(dossier.defects_liability_ends() or "")})
    return None


@transaction.atomic
def attach_signed_copy(dossier, upload, user):
    if dossier.certificate_status in ("", "OFFERED"):
        return "There is no certificate yet — record the inspection."
    if upload is None:
        return "Choose the signed certificate."
    dossier.signed_copy = upload
    dossier.save(update_fields=["signed_copy"])
    audit("project", dossier.project_id, "PROJECT_HANDOVER_SIGNED_COPY",
          actor=user, detail={"certificate": dossier.certificate_no})
    return None


@transaction.atomic
def step_back(dossier, reason, user):
    """Undo the last step — a handover recorded too early, an offer made by
    mistake. Snags and documents are untouched: they are what they are,
    whatever happens to the paperwork."""
    reason = (reason or "").strip()
    was = dossier.certificate_status
    if not was:
        return "The project has not been offered for handover."
    if not reason:
        return "Say why."
    if was == "TAKEN_OVER":
        dossier.certificate_status = "INSPECTED"
        dossier.taking_over_on = None
        if dossier.taking_over_ref == dossier.certificate_no:
            dossier.taking_over_ref = ""
        dossier.client_signatory = dossier.client_position = ""
        dossier.taken_over_recorded_by = None
    elif was == "INSPECTED":
        dossier.certificate_status = "OFFERED"
        dossier.inspected_on = None
    else:
        dossier.certificate_status = ""
        dossier.offered_on = dossier.proposed_inspection = None
        dossier.offered_by = None
        dossier.offer_notes = ""
    dossier.save()
    audit("project", dossier.project_id, "PROJECT_HANDOVER_STEP_BACK",
          actor=user, detail={"from": was, "reason": reason[:200]})
    return None


def detail(dossier, user):
    """The certificate's state, for the Taking over tab."""
    role = getattr(user, "role", "")
    snags = open_snags(dossier)
    status = dossier.certificate_status
    return {
        "status": status or "NONE",
        "status_label": (dossier.get_certificate_status_display() if status
                         else "Not offered"),
        "certificate_no": dossier.certificate_no,
        "offered_on": dossier.offered_on,
        "offered_by": (dossier.offered_by.full_name if dossier.offered_by_id
                       else ""),
        "proposed_inspection": dossier.proposed_inspection,
        "offer_notes": dossier.offer_notes,
        "inspected_on": dossier.inspected_on,
        "client_attendees": dossier.client_attendees,
        "our_attendees": dossier.our_attendees,
        "inspection_notes": dossier.inspection_notes,
        "client_signatory": dossier.client_signatory,
        "client_position": dossier.client_position,
        "signed_copy_url": (dossier.signed_copy.url if dossier.signed_copy
                            else None),
        "snags_open": len(snags),
        "snags_major_open": [s.ref_no for s in snags
                             if s.severity == "MAJOR"],
        "documents_to_follow": documents_to_follow(dossier),
        "handover_block": handover_block(dossier) if status else None,
        "can_record": role in RECORD_ROLES,
        "can_take_over": role in TAKE_OVER_ROLES,
    }


def pdf_context(dossier):
    project = dossier.project
    site = project.site
    return {
        "d": dossier, "project": project, "site": site,
        "client": billing.client_name(project),
        "snags": open_snags(dossier),
        "documents": documents_to_follow(dossier),
        "units": _units_handed_over(project),
        "dlp_ends": dossier.defects_liability_ends(),
        "dlp_months": project.defects_liability_months,
        "subline": f"{site.code} · {project.code}",
    }


def _units_handed_over(project):
    """Units the client already took on their own, with their certificates —
    the project certificate does not take them over a second time."""
    return [u for u in project.units.select_related("handover").order_by("id")
            if getattr(getattr(u, "handover", None), "status", "")
            == "HANDED_OVER"]
