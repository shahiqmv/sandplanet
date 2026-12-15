"""Moving a tender to the sister company (owner 2026-12-15).

Sand Planet and Sandplanet Marine run as two instances of Planet, a database
each, and nothing crossed between them. An enquiry opened and priced in one
is sometimes better offered from the other, and the only way was to open it
again there and type the bill a second time.

A transfer takes the tender across whole. The QS team asks for it — which of
the other company's sites it is for, and why — and a SIGNATORY decides: the
company an offer goes out under is theirs to say. On approval the other
instance pulls the tender over the bridge the two already share
(core/peer_auth.py) and opens it as a draft under a reference of its own:

* the bill with every line, the cost and markup behind it and its workings,
  the BOQs it is divided into, the terms, provisional sums and discount;
* the enquiry documents, supplier quotes, queries and answers, visits and
  meetings, the pack digest, the bill check and its flags, value engineering;
* every revision. One issued here crosses with the copy kept at issue and is
  marked as issued by this company — a read-only record of what the client
  was sent, and by whom. It is not an offer of the other company's.

What does not cross is what belongs to a company: the reference, the
approvals (the other company's Director and signatory approve its offer), and
anything awarded. A tender with an award is not transferred — once there is a
project the route between the two companies is a subcontract.

The tender is opened under one of the other company's sites. Where it has
no site of that code yet, the request can ask for the site to be opened with
the transfer (owner 2026-12-15): on approval the other instance opens it in
tendering from this one's name, scope, client and consultant details and
working hours — not the contract value, the dates, the people or anything
filed under it, which are this company's — and takes the tender under it. A
transfer that fails leaves no site behind.

This side is then closed as TRANSFERRED and keeps everything, as the record
of the work done here. Nothing large is pushed: the receiving side asks for
the package and then for each file, so a failure part-way leaves this tender
exactly as it was and the transfer can be approved again.
"""
import os
import tempfile

from django.core.files import File
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from . import peer_auth
from . import tenders as svc
from .audit import audit
from .models import (Attachment, Boq, BoqCategory, BoqImport, BoqItem,
                     BoqItemWorking, BoqPackage, Document, DocumentRevision,
                     Site, Tender, TenderBillCheck, TenderDigest, TenderEvent,
                     TenderFlag, TenderIssue, TenderProvisionalItem,
                     TenderQuery, TenderQueryItem, TenderQuote,
                     TenderTransfer, TenderVeLine, TenderVeOption,
                     TenderVeRound, User)
from .numbering import next_ref

VERSION = 1
# Who decides. Admin stands in, as on every other approval step.
DECIDE_ROLES = ("SIGNATORY", "ADMIN")
PEER_NAMES = {"planet": "Sandplanet Marine", "marine": "Sand Planet"}
ST = TenderTransfer.Status


class TransferError(Exception):
    """Raised while receiving; its text is what the other side is told."""


def peer_label():
    return PEER_NAMES.get(peer_auth.instance_name(), "the sister company")


def company_name():
    from .pdf import company_info
    return company_info()["legal_name"]


def available():
    from django.conf import settings
    return peer_auth.enabled() and bool(getattr(settings, "PEER_URL", ""))


# ---- what a tender is made of ----------------------------------------------
# In the order it is rebuilt: each kind after everything it points at.

def _collect(t):
    doc = t.document
    return [
        ("Document", Document, Document.objects.filter(pk=doc.pk)),
        ("DocumentRevision", DocumentRevision,
         DocumentRevision.objects.filter(document=doc).order_by("id")),
        ("Tender", Tender, Tender.objects.filter(pk=t.pk)),
        ("TenderEvent", TenderEvent,
         TenderEvent.objects.filter(tender=t).order_by("id")),
        ("Attachment", Attachment,
         Attachment.objects.filter(
             Q(document=doc) | Q(revision__document=doc)
             | Q(tender_event__tender=t)).distinct().order_by("id")),
        ("Boq", Boq, Boq.objects.filter(tender=t).order_by("id")),
        ("BoqPackage", BoqPackage,
         BoqPackage.objects.filter(boq__tender=t).order_by("id")),
        ("BoqCategory", BoqCategory,
         BoqCategory.objects.filter(boq__tender=t).order_by("id")),
        ("BoqItem", BoqItem,
         BoqItem.objects.filter(boq__tender=t).order_by("sort_order", "id")),
        ("TenderQuote", TenderQuote,
         TenderQuote.objects.filter(tender=t).order_by("id")),
        ("BoqItemWorking", BoqItemWorking,
         BoqItemWorking.objects.filter(item__boq__tender=t).order_by("id")),
        ("TenderProvisionalItem", TenderProvisionalItem,
         TenderProvisionalItem.objects.filter(tender=t).order_by("id")),
        ("TenderQuery", TenderQuery,
         TenderQuery.objects.filter(tender=t).order_by("id")),
        ("TenderQueryItem", TenderQueryItem,
         TenderQueryItem.objects.filter(query__tender=t).order_by("id")),
        ("TenderDigest", TenderDigest,
         TenderDigest.objects.filter(tender=t).order_by("id")),
        ("TenderIssue", TenderIssue,
         TenderIssue.objects.filter(tender=t).order_by("id")),
        ("TenderBillCheck", TenderBillCheck,
         TenderBillCheck.objects.filter(tender=t).order_by("id")),
        ("TenderFlag", TenderFlag,
         TenderFlag.objects.filter(tender=t).order_by("id")),
        ("TenderVeRound", TenderVeRound,
         TenderVeRound.objects.filter(tender=t).order_by("id")),
        ("TenderVeOption", TenderVeOption,
         TenderVeOption.objects.filter(round__tender=t).order_by("id")),
        ("TenderVeLine", TenderVeLine,
         TenderVeLine.objects.filter(option__round__tender=t).order_by("id")),
        ("BoqImport", BoqImport,
         BoqImport.objects.filter(tender=t).order_by("id")),
    ]


# The kinds in rebuilding order, and the set of them: a relation to one of
# these is carried across; a relation to anything else is the company's own.
KINDS = [
    ("Document", Document), ("DocumentRevision", DocumentRevision),
    ("Tender", Tender), ("TenderEvent", TenderEvent),
    ("Attachment", Attachment), ("Boq", Boq), ("BoqPackage", BoqPackage),
    ("BoqCategory", BoqCategory), ("BoqItem", BoqItem),
    ("TenderQuote", TenderQuote), ("BoqItemWorking", BoqItemWorking),
    ("TenderProvisionalItem", TenderProvisionalItem),
    ("TenderQuery", TenderQuery), ("TenderQueryItem", TenderQueryItem),
    ("TenderDigest", TenderDigest), ("TenderIssue", TenderIssue),
    ("TenderBillCheck", TenderBillCheck), ("TenderFlag", TenderFlag),
    ("TenderVeRound", TenderVeRound), ("TenderVeOption", TenderVeOption),
    ("TenderVeLine", TenderVeLine), ("BoqImport", BoqImport),
]
OWN = {name for name, _model in KINDS}
FILE_MODELS = {"Attachment": Attachment, "TenderIssue": TenderIssue,
               "TenderVeRound": TenderVeRound}


def _dump(obj):
    """One row as plain values: relations by id, files by name."""
    out = {}
    for f in obj._meta.concrete_fields:
        if f.is_relation:
            out[f.attname] = getattr(obj, f.attname)
        elif isinstance(f, models.FileField):
            held = getattr(obj, f.name)
            out[f.name] = held.name if held else ""
        else:
            v = f.value_from_object(obj)
            if v is None or isinstance(f, models.JSONField) \
                    or isinstance(v, (bool, int, float, str)):
                out[f.name] = v
            else:
                out[f.name] = f.value_to_string(obj)
    return out


# What a site is opened from in the other company: what the place and the
# client are, and the hours it keeps. Not what this company agreed or did
# there — the contract value, the dates, its PMs.
SITE_FIELDS = ("code", "name", "scope", "client_name", "client_address",
               "client_tin", "client_contact", "client_designation",
               "client_phone", "client_email", "vo_billing",
               "consultant_name", "consultant_contact",
               "working_hours_from", "working_hours_to", "working_days",
               "ot_counts_from", "late_after_min")


def _site_card(site):
    row = _dump(site)
    return {k: row.get(k) for k in SITE_FIELDS}


def _filed_as(obj, field):
    if field == "file":
        return os.path.basename(getattr(obj, "file_name", "") or "")
    if field == "client_letter":
        return os.path.basename(getattr(obj, "client_letter_name", "") or "")
    return ""


def export_package(t):
    """Everything the tender is, for the other instance to rebuild."""
    doc = t.document
    rev = doc.current_revision
    rows, files, user_ids = {}, [], set()
    for name, model, qs in _collect(t):
        out = []
        for obj in qs:
            out.append(_dump(obj))
            for f in model._meta.concrete_fields:
                if isinstance(f, models.FileField):
                    held = getattr(obj, f.name)
                    if held:
                        # under the name it was filed with, not the one the
                        # store gave it to keep two uploads apart
                        files.append({"model": name, "id": obj.pk,
                                      "field": f.name,
                                      "name": (_filed_as(obj, f.name)
                                               or os.path.basename(held.name))})
                elif f.is_relation and f.related_model is User:
                    uid = getattr(obj, f.attname)
                    if uid:
                        user_ids.add(uid)
        rows[name] = out
    users = {str(u.id): peer_auth._profile(u)
             for u in User.objects.filter(id__in=user_ids)}
    return {
        "version": VERSION,
        "source": {
            "instance": peer_auth.instance_name(), "company": company_name(),
            "ref": doc.ref, "tender_id": t.id, "status": doc.status,
            "rev_label": rev.rev_label if rev else "",
            "site_code": doc.site.code, "site_name": doc.site.name,
            "site": _site_card(doc.site),
        },
        "users": users, "rows": rows, "files": files,
    }


# ---- asking, and deciding ---------------------------------------------------

def blocked(t):
    """Why this tender cannot be transferred now, or None."""
    if not available():
        return "The bridge to the sister company is not set up."
    doc = t.document
    if doc.status not in svc.OPEN_STATUSES:
        return "This tender is closed."
    if t.awards.exists():
        return ("Part of this offer has been awarded here. What is awarded "
                "is a project of this company — the rest is not moved.")
    return None


def pending(t):
    return t.transfers.filter(direction="OUT",
                              status__in=(ST.REQUESTED, ST.SENDING)).first()


def peer_sites():
    """The other company's name and the sites it could be opened under."""
    data, err = peer_auth.call_peer("peer/tender-transfer/sites", {})
    if err:
        return None, err
    return data, None


def cannot_open(site, there):
    """Why this tender's own site cannot be opened in the other company with
    the transfer, or None. `there` is what it said of its sites."""
    name = there.get("company") or peer_label()
    listed = {s.get("code") for s in there.get("sites") or []}
    if site.code in listed:
        return f"{name} already has site {site.code} — pick it from the list."
    if site.code in set(there.get("codes") or []):
        return (f"{name} has a site {site.code}, and it is closed. Pick "
                "another of its sites, or have that one reopened there.")
    if site.is_head_office:
        return ("Head office is each company's own. Pick the site of "
                f"{name} this tender is for.")
    return None


def plan(t):
    """What the transfer dialog shows."""
    reason = blocked(t)
    own = t.document.site
    out = {"blocked": reason, "peer": peer_label(), "sites": [],
           "site_code": own.code, "ref": t.document.ref,
           "site": {"code": own.code, "name": own.name,
                    "client": own.client_name},
           "can_open_site": False, "site_note": ""}
    if reason:
        return out
    data, err = peer_sites()
    if err:
        out["blocked"] = err
        return out
    out["peer"] = data.get("company") or out["peer"]
    out["sites"] = data.get("sites") or []
    why_not = cannot_open(own, data)
    out["can_open_site"] = why_not is None
    if why_not and not any(s.get("code") == own.code for s in out["sites"]):
        out["site_note"] = why_not
    return out


def request_transfer(t, data, actor):
    """The QS team asks; a signatory is told. Returns (transfer, error)."""
    if not svc.can_manage(actor):
        return None, "The QS team, the Director or Admin ask for a transfer."
    reason = blocked(t)
    if reason:
        return None, reason
    if pending(t):
        return None, "A transfer of this tender is already waiting."
    site_code = str(data.get("site_code") or "").strip()
    why = " ".join(str(data.get("reason") or "").split())
    if len(why) < 10:
        return None, ("Say why it is to be offered from the other company — "
                      "the signatory decides on that.")
    there, err = peer_sites()
    if err:
        return None, err
    doc = t.document
    opening = bool(data.get("open_site"))
    if opening:
        # the tender's own site, opened there as part of the transfer
        site_code = doc.site.code
        why_not = cannot_open(doc.site, there)
        if why_not:
            return None, why_not
    elif not any(s.get("code") == site_code
                 for s in there.get("sites") or []):
        return None, (f"Pick the site of {there.get('company') or peer_label()} "
                      "this tender is for, or have this tender's own site "
                      "opened there with the transfer.")
    rev = doc.current_revision
    tr = TenderTransfer.objects.create(
        tender=t, direction="OUT", status=ST.REQUESTED,
        peer_instance=there.get("instance") or "",
        peer_company=there.get("company") or peer_label(),
        site_code=site_code, reason=why, requested_by=actor,
        rev_label=rev.rev_label if rev else "",
        detail={"open_site": True} if opening else {})
    audit("tender", t.id, "TENDER_TRANSFER_REQUESTED", actor=actor,
          detail={"ref": doc.ref, "to": tr.peer_company, "site": site_code,
                  "open_site": opening, "reason": why[:300]})
    from .notify import _role_users, notify_user
    for u in _role_users("SIGNATORY"):
        notify_user(u, f"{doc.ref}: transfer to {tr.peer_company} — your decision",
                    f"{actor.full_name} asks to move this tender to "
                    f"{tr.peer_company}"
                    + (f", and to open site {site_code} there for it. "
                       if opening else ". ") + why, doc=doc)
    return tr, None


def cancel(tr, actor):
    if not svc.can_manage(actor):
        return "The QS team, the Director or Admin cancel a request."
    if tr.direction != "OUT" or tr.status != ST.REQUESTED:
        return "This request is no longer waiting."
    tr.status = ST.CANCELLED
    tr.decided_by, tr.decided_at = actor, timezone.now()
    tr.save(update_fields=["status", "decided_by", "decided_at"])
    audit("tender", tr.tender_id, "TENDER_TRANSFER_CANCELLED", actor=actor,
          detail={"ref": tr.tender.document.ref, "to": tr.peer_company})
    return None


def decline(tr, data, actor):
    if actor.role not in DECIDE_ROLES:
        return "A signatory decides on a transfer."
    if tr.direction != "OUT" or tr.status != ST.REQUESTED:
        return "This request is no longer waiting."
    note = " ".join(str(data.get("note") or "").split())
    if not note:
        return "Say why — the QS team reads it."
    tr.status = ST.DECLINED
    tr.decided_by, tr.decided_at, tr.decision_note = actor, timezone.now(), note
    tr.save(update_fields=["status", "decided_by", "decided_at",
                           "decision_note"])
    doc = tr.tender.document
    audit("tender", tr.tender_id, "TENDER_TRANSFER_DECLINED", actor=actor,
          detail={"ref": doc.ref, "to": tr.peer_company, "note": note[:300]})
    if tr.requested_by_id:
        from .notify import notify_user
        notify_user(tr.requested_by,
                    f"{doc.ref}: transfer to {tr.peer_company} declined",
                    f"{actor.full_name}: {note}", doc=doc)
    return None


def approve(tr, actor):
    """The signatory's decision: the tender goes across, and this one is
    closed. Returns (answer from the other side, error)."""
    if actor.role not in DECIDE_ROLES:
        return None, "A signatory decides on a transfer."
    if tr.direction != "OUT" or tr.status != ST.REQUESTED:
        return None, "This request is no longer waiting."
    t = tr.tender
    reason = blocked(t)
    if reason:
        return None, reason
    doc = t.document
    rev = doc.current_revision
    opening = bool((tr.detail or {}).get("open_site"))
    # SENDING is what lets the other side ask for the package and the files,
    # and only for this tender, and only while this is going on.
    tr.status, tr.error = ST.SENDING, ""
    tr.rev_label = rev.rev_label if rev else ""
    tr.save(update_fields=["status", "error", "rev_label"])
    answer, err = peer_auth.call_peer("peer/tender-transfer/receive", {
        "tender_id": t.id, "transfer_id": tr.id, "site_code": tr.site_code,
        "reason": tr.reason, "open_site": opening,
        "actor": peer_auth._profile(actor),
        "requested_by": (peer_auth._profile(tr.requested_by)
                         if tr.requested_by_id else None),
    }, timeout=280)
    if err or not (answer or {}).get("ref"):
        # Nothing has changed here: the request waits to be approved again.
        tr.status = ST.REQUESTED
        tr.error = err or "The sister app did not say what it opened."
        tr.save(update_fields=["status", "error"])
        return None, tr.error
    with transaction.atomic():
        was = doc.status
        tr.status = ST.DONE
        tr.decided_by, tr.decided_at = actor, timezone.now()
        tr.peer_ref = answer["ref"]
        tr.peer_tender_id = answer.get("tender_id")
        tr.peer_company = answer.get("company") or tr.peer_company
        tr.detail = {**(answer.get("counts") or {}), "open_site": opening,
                     "site_opened": bool(answer.get("site_opened"))}
        tr.save()
        t.outcome_date = timezone.localdate()
        t.lost_reason = (f"Transferred to {tr.peer_company} as "
                         f"{tr.peer_ref}, on the signatory's decision.")
        t.save(update_fields=["outcome_date", "lost_reason"])
        doc.status = "TRANSFERRED"
        doc.save(update_fields=["status", "updated_at"])
        audit("tender", t.id, "TENDER_TRANSFERRED", actor=actor,
              from_state=was, to_state="TRANSFERRED",
              detail={"ref": doc.ref, "rev": tr.rev_label,
                      "to": tr.peer_company, "as": tr.peer_ref,
                      "site": tr.site_code,
                      "site_opened": bool(answer.get("site_opened")),
                      "reason": tr.reason[:300]})
    from .notify import notify_user
    told = {tr.requested_by, t.assigned_to} - {None, actor}
    for u in told:
        notify_user(u, f"{doc.ref} transferred to {tr.peer_company}",
                    f"It is {tr.peer_ref} there, in pricing"
                    + (f", under site {tr.site_code} opened for it"
                       if answer.get("site_opened") else "")
                    + f". Approved by {actor.full_name}.", doc=doc)
    return answer, None


# ---- the other side: receiving ---------------------------------------------

_STAMPS = ("sent_for_approval_on",)


def _remap(f, old, ctx):
    if old is None:
        return None
    rel = f.related_model.__name__
    if rel == "User":
        new = ctx["users"].get(old)
        return new if new or f.null else ctx["actor"].id
    if rel == "Site":
        return ctx["site"].id
    if rel in OWN:
        new = ctx["ids"].get(rel, {}).get(old)
        if new is None and not f.null:
            raise TransferError(f"A {rel} row points at something that did "
                                "not come with the tender.")
        return new
    # a project, a supplier, a bank account: the other company's own
    return None


def _build(model, row, ctx, **force):
    """One row rebuilt here. Dates the model stamps itself are put back to
    what they were, so the history reads as it happened."""
    kwargs, stamped = {}, {}
    for f in model._meta.concrete_fields:
        if f.primary_key:
            continue
        if f.is_relation:
            kwargs[f.attname] = _remap(f, row.get(f.attname), ctx)
        elif isinstance(f, models.FileField):
            continue                      # asked for afterwards
        elif f.name in row:
            v = row[f.name]
            v = v if v is None or isinstance(f, models.JSONField) \
                else f.to_python(v)
            kwargs[f.name] = v
            if getattr(f, "auto_now_add", False) or getattr(f, "auto_now", False):
                stamped[f.name] = v
    kwargs.update(force)
    obj = model(**kwargs)
    obj.save(force_insert=True)
    keep = {k: v for k, v in stamped.items() if v is not None and k not in force}
    if keep:
        model.objects.filter(pk=obj.pk).update(**keep)
    return obj


def _import(pkg, site, actor, fetch, saved, by=None):
    """Rebuild the tender here as a draft. `fetch(entry, into)` writes one
    file into an open file and returns an error or None; `saved` collects
    what has been stored, so a failure can take it away again. `by` is who
    asked for the transfer — the further revision is theirs to price."""
    src = pkg["source"]
    rows = pkg["rows"]
    ctx = {"site": site, "actor": actor, "ids": {}, "users": {}}
    for old, profile in (pkg.get("users") or {}).items():
        u = peer_auth.mirror(profile, actor=actor)
        ctx["users"][int(old)] = u.id if u is not None else None
    from_co = {"company": src["company"], "ref": src["ref"],
               "instance": src["instance"]}
    counts = {}
    doc_row = rows["Document"][0]
    old_current = doc_row.get("current_revision_id")
    for name, model in KINDS:
        made = ctx["ids"].setdefault(name, {})
        for row in rows.get(name, []):
            force = {}
            if name == "Document":
                force = {"ref": next_ref("TDR", site), "site_id": site.id,
                         "status": "DRAFT", "project_id": None,
                         "current_revision_id": None, "previous_ir_id": None,
                         "is_void": False, "void_reason": "",
                         "voided_by_id": None, "voided_at": None,
                         "void_requested_by_id": None}
            elif name == "DocumentRevision":
                force = {"payload": {**(row.get("payload") or {}),
                                     "transferred_from": from_co},
                         "is_current": False}
            elif name == "Tender":
                # what this company has not done: submitted, decided, signed
                force = {"awarded_project_id": None, "split_from_id": None,
                         "split_from_rev": "", "value_submitted": None,
                         "submitted_at": None, "outcome_date": None,
                         "outcome_ref": "", "value_awarded": None,
                         "lost_reason": "", "lost_to": "",
                         # their own reference convention names the company
                         "doc_ref": "", "reviewed_by": "", "approved_by": ""}
            elif name == "Boq":
                force = {"project_id": None, "is_locked": False}
            elif name == "TenderFlag":
                items = ctx["ids"].get("BoqItem", {})
                force = {"item_ids": [items[i] for i in (row.get("item_ids") or [])
                                      if i in items]}
            obj = _build(model, row, ctx, **force)
            made[row["id"]] = obj.pk
        counts[name] = len(made)
    doc = Document.objects.get(pk=ctx["ids"]["Document"][doc_row["id"]])
    t = Tender.objects.get(document=doc)

    # The working revision. One still being priced goes on being priced
    # here. One already issued is the other company's submission: it stays
    # as the record, and a further revision is opened for this company's.
    cur = DocumentRevision.objects.filter(
        pk=ctx["ids"]["DocumentRevision"].get(old_current)).first()
    note = (f"Transferred from {src['company']} {src['ref']}"
            + (f" {src['rev_label']}" if src.get("rev_label") else ""))
    if cur is None or cur.issued_at is not None:
        try:
            n = int((cur.rev_label or "R0")[1:]) + 1 if cur else 0
        except (TypeError, ValueError):
            n = doc.revisions.count()
        base = {k: v for k, v in ((cur.payload if cur else None) or {}).items()
                if k not in _STAMPS and k != "transferred_from"}
        cur = DocumentRevision.objects.create(
            document=doc, rev_label=f"R{n}", created_by=by or actor,
            payload={**base, "note": note})
    else:
        cur.payload = {**{k: v for k, v in (cur.payload or {}).items()
                          if k not in _STAMPS and k != "transferred_from"},
                       "transferred_note": note}
    cur.is_current = True
    cur.save()
    doc.current_revision = cur
    doc.save(update_fields=["current_revision"])

    # The files, one at a time, each asked for from where it is kept.
    for entry in pkg.get("files") or []:
        model = FILE_MODELS.get(entry["model"])
        new_id = ctx["ids"].get(entry["model"], {}).get(entry["id"])
        if model is None or new_id is None:
            continue
        obj = model.objects.get(pk=new_id)
        with tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024) as tmp:
            err = fetch(entry, tmp)
            if err:
                raise TransferError(f"{entry['name']}: {err}")
            tmp.seek(0)
            held = getattr(obj, entry["field"])
            held.save(entry["name"], File(tmp), save=False)
        saved.append((held.storage, held.name))
        model.objects.filter(pk=obj.pk).update(**{entry["field"]: held.name})
    counts["files"] = len(pkg.get("files") or [])
    return t, cur, counts


def _open_site(card, src, actor):
    """This company's own record of a site the other one tendered for: in
    tendering, with nobody assigned and nothing agreed."""
    kwargs = {}
    for f in Site._meta.concrete_fields:
        v = card.get(f.name) if f.name in SITE_FIELDS else None
        if v is None:
            continue                      # the model's own default
        kwargs[f.name] = v if isinstance(f, models.JSONField) else f.to_python(v)
    site = Site.objects.create(status=Site.Status.TENDERING,
                               is_head_office=False, **kwargs)
    audit("site", site.id, "SITE_CREATED", actor=actor, to_state=site.status,
          detail={"code": site.code, "from": src["company"],
                  "with_tender": src["ref"]})
    return site


def receive(data):
    """The sister instance has had a transfer approved and asks this one to
    take the tender. Returns (answer, error)."""
    src_tender, src_transfer = data.get("tender_id"), data.get("transfer_id")
    peer = None
    # Asked twice — the first answer was lost on the way back — the tender
    # is not opened a second time.
    pkg, err = peer_auth.call_peer("peer/tender-transfer/package", {
        "tender_id": src_tender, "transfer_id": src_transfer}, timeout=120)
    if err:
        return None, err
    if (pkg or {}).get("version") != VERSION:
        return None, ("The two apps are on different versions of the "
                      "transfer. Update both, then approve it again.")
    src = pkg["source"]
    peer = src["instance"]
    done = TenderTransfer.objects.filter(
        direction="IN", status=ST.DONE, peer_instance=peer,
        peer_tender_id=src_tender).select_related("tender__document").first()
    if done is not None:
        return {"ref": done.tender.document.ref, "tender_id": done.tender_id,
                "company": company_name(), "counts": done.detail,
                "site_opened": bool((done.detail or {}).get("site_opened"))
                }, None
    code = str(data.get("site_code") or "")
    site = Site.objects.filter(code=code).first()
    # Asked to open it, and somebody has opened it here since: that one.
    opening = site is None and bool(data.get("open_site"))
    card = src.get("site") or {}
    if site is None and not opening:
        return None, (f"{company_name()} has no site {code}. Open it under "
                      "Site Setup there, then approve the transfer again.")
    if opening and (card.get("code") != code or not card.get("name")):
        return None, (f"The details of site {code} did not come with the "
                      "tender. Update both apps, then approve it again.")
    actor = peer_auth.mirror(data.get("actor") or {})
    if actor is None:
        return None, (f"The signatory's account is switched off in "
                      f"{company_name()}.")
    asker = (peer_auth.mirror(data["requested_by"], actor=actor)
             if data.get("requested_by") else None)

    def fetch(entry, into):
        return peer_auth.fetch_peer_file("peer/tender-transfer/file", {
            "tender_id": src_tender, "transfer_id": src_transfer,
            "model": entry["model"], "id": entry["id"],
            "field": entry["field"]}, into)

    saved = []
    try:
        with transaction.atomic():
            # inside, so a transfer that fails leaves no site behind
            if opening:
                site = _open_site(card, src, actor)
            t, rev, counts = _import(pkg, site, actor, fetch, saved,
                                     by=asker)
            counts["site_opened"] = opening
            doc = t.document
            TenderTransfer.objects.create(
                tender=t, direction="IN", status=ST.DONE,
                peer_instance=peer, peer_company=src["company"],
                site_code=src["site_code"], reason=data.get("reason") or "",
                requested_by=asker, decided_by=actor,
                decided_at=timezone.now(), peer_ref=src["ref"],
                peer_tender_id=src_tender,
                rev_label=src.get("rev_label") or "", detail=counts)
            audit("tender", t.id, "TENDER_TRANSFERRED_IN", actor=actor,
                  detail={"ref": doc.ref, "from": src["company"],
                          "was": src["ref"], "rev": src.get("rev_label", ""),
                          "site": site.code, "site_opened": opening,
                          "working_rev": rev.rev_label,
                          "reason": (data.get("reason") or "")[:300],
                          "lines": counts.get("BoqItem", 0),
                          "files": counts.get("files", 0)})
    except TransferError as exc:
        _discard(saved)
        return None, str(exc)
    except Exception:
        _discard(saved)
        raise
    from .notify import _role_users, notify_user
    told = set(_role_users("QS", "DIRECTOR"))
    if t.assigned_to_id:
        told.add(t.assigned_to)
    for u in told:
        notify_user(u, f"{doc.ref}: received from {src['company']}",
                    f"{t.title[:120]} — was {src['ref']} there. It is in "
                    f"pricing here; decided by {actor.full_name}."
                    + (f" Site {site.code} was opened for it from "
                       f"{src['company']}'s record — check its details "
                       "under Site Setup." if opening else ""), doc=doc)
    return {"ref": doc.ref, "tender_id": t.id, "company": company_name(),
            "site_opened": opening, "counts": counts}, None


def _discard(saved):
    for storage, name in saved:
        try:
            storage.delete(name)
        except Exception:               # pragma: no cover - best effort
            pass


# ---- the side it leaves: answering what the other side asks for -------------

def _sending(data):
    """The tender a transfer in progress is for, or None."""
    tr = TenderTransfer.objects.filter(
        pk=data.get("transfer_id"), tender_id=data.get("tender_id"),
        direction="OUT", status=ST.SENDING).select_related(
        "tender__document__site").first()
    return tr.tender if tr is not None else None


def package_for(data):
    t = _sending(data)
    if t is None:
        return None, "No transfer of that tender is under way."
    return export_package(t), None


def file_for(data):
    """The file field asked for, if it belongs to the tender in transit."""
    t = _sending(data)
    if t is None:
        return None, "No transfer of that tender is under way."
    model = FILE_MODELS.get(data.get("model"))
    field = str(data.get("field") or "")
    if model is None or field not in {
            f.name for f in model._meta.concrete_fields
            if isinstance(f, models.FileField)}:
        return None, "Not a file of a tender."
    qs = next(q for n, _m, q in _collect(t) if n == data.get("model"))
    obj = qs.filter(pk=data.get("id")).first()
    held = getattr(obj, field, None) if obj is not None else None
    if not held:
        return None, "That file is not part of this tender."
    return held, None


def sites_payload():
    """The sites a tender can be opened under, and every code in use — a
    closed site still holds its code."""
    return {"instance": peer_auth.instance_name(), "company": company_name(),
            "codes": list(Site.objects.order_by("code")
                          .values_list("code", flat=True)),
            "sites": [{"code": s.code, "name": s.name,
                       "client": s.client_name}
                      for s in Site.objects.exclude(
                          status=getattr(Site.Status, "CLOSED", "CLOSED"))
                      .order_by("code")]}


# ---- for the screen ----------------------------------------------------------

def _person(u):
    return u.full_name if u is not None else None


def payload(t):
    """Where a tender came from, where it went, and what is waiting."""
    out = {"transfer": {"enabled": available(), "peer": peer_label(),
                        "pending": None, "sent": None, "received": None,
                        "declined": None}}
    box = out["transfer"]
    for tr in t.transfers.select_related("requested_by", "decided_by"):
        row = {"id": tr.id, "company": tr.peer_company, "ref": tr.peer_ref,
               "site_code": tr.site_code, "reason": tr.reason,
               "rev": tr.rev_label, "requested_by": _person(tr.requested_by),
               "requested_at": tr.requested_at,
               "decided_by": _person(tr.decided_by),
               "decided_at": tr.decided_at, "note": tr.decision_note,
               "error": tr.error,
               "open_site": bool((tr.detail or {}).get("open_site")),
               "site_opened": bool((tr.detail or {}).get("site_opened"))}
        if tr.direction == "IN":
            box["received"] = box["received"] or row
        elif tr.status in (ST.REQUESTED, ST.SENDING):
            box["pending"] = box["pending"] or row
        elif tr.status == ST.DONE:
            box["sent"] = box["sent"] or row
        elif tr.status == ST.DECLINED and box["declined"] is None:
            box["declined"] = row
    # a refusal is worth showing only until something else has happened
    if box["pending"] or box["sent"]:
        box["declined"] = None
    return out
