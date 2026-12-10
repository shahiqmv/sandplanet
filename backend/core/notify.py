"""Approval / attention notifications.

When a document transitions into a state that blocks a specific person or role,
we create a Notification for each target, surfaced by the in-app bell (and,
once Planet Mobile ships, delivered by web push). Creating a notification must
never break the transition that triggered it, so everything here is wrapped
defensively. (The SMS/WhatsApp delivery track was dropped — superseded by the
mobile companion, owner 2026-07-14.)
"""
import logging

from . import submittals
from .models import Notification, User

log = logging.getLogger(__name__)


def _role_users(*roles):
    return list(User.objects.filter(role__in=roles, is_active=True))


def _accountants():
    from .vouchers import accountants
    return accountants()


def _pm_for(doc):
    """Who to alert as 'the PM' for a document: the project's PM if it belongs to
    a project that has one, otherwise EVERY current site PM (a busy site may have
    co-PMs who share approvals — they all get the alert)."""
    if doc.project_id and getattr(doc.project, "pm_id", None):
        u = User.objects.filter(pk=doc.project.pm_id, is_active=True).first()
        if u:
            return [u]
    if not doc.site_id:
        return []
    return [p for p in doc.site.current_pms() if p.is_active]


def targets_for(doc):
    """(user, hint) pairs who must act on `doc` in its current state. Mirrors
    the per-role 'waiting on you' queue (approvals_pending)."""
    t, s = doc.doc_type, doc.status
    if t in submittals.PM_GATED and s == "SUBMITTED":
        return [(u, "needs your approval") for u in _pm_for(doc)]
    if t == "PYR" and s == "SUBMITTED":
        # Only a site request waits at SUBMITTED — on its PM. Head-Office
        # (CENTRAL) and Finance-raised requests auto-clear past the Director at
        # submit, so nothing waits here for them; the DIRECTOR_APPROVED branch
        # below then pings Finance for the voucher (owner 2026-07-31).
        pr = getattr(doc, "payment_request", None)
        if pr and pr.origin != "SITE":
            # Only a site PYR waits on a PM at SUBMITTED. Everything else
            # (CENTRAL / FINANCE / ONBOARDING / COMMERCIAL) clears straight to
            # Finance's voucher — nothing waits here (the DIRECTOR_APPROVED
            # branch below pings Finance).
            return []
        return [(u, "needs your approval") for u in _pm_for(doc)]
    if t == "PMR" and s == "PM_APPROVED":
        return [(u, "to review") for u in _role_users("HO_PURCHASING")]
    if t == "PMR" and s == "HO_REVIEWED":
        return [(u, "to size & release") for u in _role_users("DIRECTOR")]
    if t == "PMR" and s == "SIZED_RELEASED":
        # sized & released — Purchasing must now place the overseas order
        return [(u, "to order") for u in _role_users("HO_PURCHASING")]
    if t == "SCA" and s == "SUBMITTED":
        return [(u, "needs your approval") for u in _pm_for(doc)]
    if t == "SCA" and s == "PM_APPROVED":
        return [(u, "to activate") for u in _role_users("DIRECTOR")]
    # Subcontract valuation: SE submits → PM verifies → Director approves →
    # Signatory authorises (commits cost) → Finance settles on a voucher.
    if t == "SVC" and s == "SUBMITTED":
        return [(u, "to verify") for u in _pm_for(doc)]
    if t == "SVC" and s == "PM_VERIFIED":
        return [(u, "to approve") for u in _role_users("DIRECTOR")]
    if t == "SVC" and s == "DIRECTOR_APPROVED":
        return [(u, "to authorise") for u in _role_users("SIGNATORY")]
    if t == "DPR" and s == "ISSUED":
        return [(u, "to verify") for u in _pm_for(doc)]
    if t == "GRN" and s == "COUNTED":
        return [(u, "to verify") for u in _pm_for(doc)]
    if t == "PR" and s == "SUBMITTED":
        return [(u, "to award") for u in _role_users("DIRECTOR")]
    if t == "IPR" and s == "SUBMITTED":
        # QS shares the Director's overseas-procurement authority — both award
        return [(u, "to award") for u in _role_users("DIRECTOR", "QS")]
    if t == "PR" and s == "APPROVED":
        return [(u, "awaiting a payment voucher")
                for u in _role_users("FINANCE")]
    if t == "IPR" and s == "APPROVED":
        # placing the order is the commitment, not a payment — a signatory
        # authorises the order directly (no voucher)
        return [(u, "to authorise") for u in _role_users("SIGNATORY")]
    if t == "TDR" and s == "PD_REVIEW":
        # A tender price waits on the Director, then a signatory, before it
        # may go to the client (owner 2026-09-09).
        return [(u, "to review the price") for u in _role_users("DIRECTOR")]
    if t == "TDR" and s == "SIGNATORY_REVIEW":
        return [(u, "to clear for submission")
                for u in _role_users("SIGNATORY")]
    if t == "PO" and s == "SUBMITTED":
        # A local purchase order is the same kind of thing: a commitment the
        # signatory signs directly, not a payment on a voucher (owner
        # 2026-08-22).
        return [(u, "to authorise") for u in _role_users("SIGNATORY")]
    if t == "PYR" and s == "PM_APPROVED":
        return [(u, "needs Director approval") for u in _role_users("DIRECTOR")]
    if t == "PYR" and s == "DIRECTOR_APPROVED":
        return [(u, "awaiting a payment voucher")
                for u in _role_users("FINANCE")]
    if t == "PYR" and s == "AUTHORISED":
        return [(u, "to pay") for u in _role_users("FINANCE")]
    if t == "PV" and s == "SUBMITTED":
        # with the accountant; with nobody holding that access the voucher
        # would have gone to CHECKED on submission, but an accountant who has
        # since left must not leave it unheard — the signatory gets it then
        acc = _accountants()
        if acc:
            return [(u, "to check") for u in acc]
        return [(u, "to approve") for u in _role_users("SIGNATORY")]
    if t == "PV" and s == "CHECKED":
        return [(u, "to approve") for u in _role_users("SIGNATORY")]
    # Onboarding case (OBR): PD (Director) approves; HR processes once approved;
    # a returned case goes back to whoever raised it.
    if t == "OBR" and s == "SUBMITTED":
        return [(u, "needs Director approval") for u in _role_users("DIRECTOR")]
    if t == "OBR" and s == "APPROVED":
        return [(u, "approved — to process") for u in _role_users("HO_HR")]
    if t == "OBR" and s == "RETURNED" and doc.created_by_id:
        return [(doc.created_by, "returned — revise and resubmit")]
    # Procurement schedule (PSC): Purchasing confirms a submitted batch, the
    # Director signs it off; a returned schedule goes back to the PM.
    if t == "PSC" and s == "SUBMITTED":
        return [(u, "to confirm") for u in _role_users("HO_PURCHASING")]
    if t == "PSC" and s == "CONFIRMED":
        return [(u, "to sign off") for u in _role_users("DIRECTOR")]
    if t == "PSC" and s == "DRAFT" and doc.created_by_id:
        return [(doc.created_by, "returned — revise and resubmit")]
    return []


def _body(doc):
    site = doc.site.code if doc.site_id else ""
    parts = [p for p in (site, str(doc.doc_date))
             if p and p != "None"]
    return " · ".join(parts)


def originator_events(doc):
    """(user, message) milestone notifications for the people who RAISED the
    documents involved — the 'track what you raised' feed (R6 §6.2). Approvals,
    returns/rejections (always), client decisions, payment completed, manifest
    departed, and goods received."""
    from .procurement import linked_docs
    t, s = doc.doc_type, doc.status
    out = []

    def creator(d):
        return d.created_by if d and getattr(d, "created_by_id", None) else None

    if t == "LM" and s == "DEPARTED":
        for mr in linked_docs(doc, "MR_LM", "from"):
            u = creator(mr)
            if u:
                out.append((u, f"{mr.ref}: loaded & departed on {doc.ref}."))
    elif t == "GRN" and s == "COMPLETE":
        for lm in linked_docs(doc, "LM_GRN", "from"):
            for mr in linked_docs(lm, "MR_LM", "from"):
                u = creator(mr)
                if u:
                    out.append((u, f"{mr.ref}: goods received on site "
                                f"({doc.ref})."))
    elif t == "PYR" and s == "PAID":
        u = creator(doc)
        if u:
            out.append((u, f"{doc.ref}: payment completed."))

    # The action that just happened, told to the document's own originator.
    last = doc.approvals.select_related("actor").order_by("-acted_at").first()
    u = creator(doc)
    if u and last and last.actor_id != u.id:
        who = last.actor.full_name if last.actor_id else (last.actor_role or "")
        if last.action in ("APPROVE", "AUTHORISE"):
            verb = "authorised" if last.action == "AUTHORISE" else "approved"
            out.append((u, f"{doc.ref} {verb} by {who}."))
        elif last.action in ("RETURN", "REJECT"):
            out.append((u, f"{doc.ref} returned — "
                        f"{last.comment or 'see the document'}."))
        elif last.action == "RESULT_RECORDED":
            out.append((u, f"{doc.ref}: client decision — {s.title()}."
                        + (f" {last.comment}" if last.comment else "")))
    return out


def notify_document(doc, actor=None):
    """Create + dispatch notifications for whoever the document now blocks, and
    the milestone updates for whoever raised the documents involved. Never
    raises — a notification failure must not roll back the transition."""
    def emit(user, title):
        if actor and user.id == actor.id:
            return
        if Notification.objects.filter(
                recipient=user, doc_ref=doc.ref, doc_status=doc.status,
                title=title, read_at__isnull=True).exists():
            return
        n = Notification.objects.create(
            recipient=user, title=title, body=_body(doc), doc_ref=doc.ref,
            doc_type=doc.doc_type, doc_status=doc.status)
        _push(n, user)

    try:
        for user, hint in targets_for(doc):
            emit(user, f"{doc.doc_type} {doc.ref} {hint}")
        for user, message in originator_events(doc):
            emit(user, message)
    except Exception:                       # pragma: no cover - defensive
        log.exception("notify_document failed for %s", getattr(doc, "ref", "?"))


REMIND_EVERY_MINUTES = 60


def remind_approvers(doc, actor):
    """Put a document back in front of whoever it is waiting on (owner
    2026-12-10: the QS team chased tender approvals by screenshot).

    The first alert went out when the document reached this step; it may
    have been read and forgotten, and an alert already read is not sent
    again by `notify_document`. This sends a fresh one, marked a reminder
    and saying who asked — at most once an hour for a document at one step,
    so it stays a nudge. Returns (people reminded, error)."""
    from datetime import timedelta

    from django.utils import timezone
    targets = [(u, hint) for u, hint in targets_for(doc)
               if not actor or u.id != actor.id]
    if not targets:
        return 0, "Nobody else is waiting to act on this."
    since = timezone.now() - timedelta(minutes=REMIND_EVERY_MINUTES)
    last = (Notification.objects.filter(
        doc_ref=doc.ref, doc_status=doc.status, category="reminder",
        created_at__gte=since).order_by("-created_at").first())
    if last is not None:
        again = timezone.localtime(
            last.created_at + timedelta(minutes=REMIND_EVERY_MINUTES))
        return 0, (f"A reminder went out at "
                   f"{timezone.localtime(last.created_at):%H:%M} — another "
                   f"can be sent after {again:%H:%M}.")
    who = (actor.full_name or actor.username) if actor else ""
    for user, hint in targets:
        n = Notification.objects.create(
            recipient=user, category="reminder",
            title=f"Reminder: {doc.ref} is waiting for you {hint}"[:140],
            body=" · ".join(x for x in (_body(doc),
                                        f"asked by {who}" if who else "")
                            if x)[:300],
            doc_ref=doc.ref, doc_type=doc.doc_type, doc_status=doc.status)
        _push(n, user)
    return len(targets), None


def notify_tracking(tracking, result):
    """Milestone-only pushes for a shipment tracking update (D43): departed /
    arrived to the originator + Purchasing (+ dest PM on arrival); ETA slip to
    Purchasing + dest PM; transshipment is timeline-only (no push). Never
    raises — a notification failure must not roll back an event ingest."""
    from .models import TrackingEvent
    try:
        doc = tracking.shipment.order.document
        ref = doc.ref
        purchasing = _role_users("HO_PURCHASING")
        originator = ([doc.created_by] if doc.created_by_id else [])
        pm = _pm_for(doc)
        seen = set()

        def emit(users, title, body):
            for u in users:
                if u and u.id not in seen:
                    seen.add(u.id)
                    notify_user(u, title, body, doc=doc, category="alert")

        for ev in result.get("created", []):
            if ev.code == TrackingEvent.Code.DEPARTED:
                emit(list(purchasing) + originator,
                     f"{ref} — shipment departed origin", ev.description)
            elif ev.code == TrackingEvent.Code.ARRIVED:
                emit(list(purchasing) + pm + originator,
                     f"{ref} — shipment arrived Malé", ev.description)
        if result.get("eta_slipped"):
            eta = tracking.current_eta
            emit(list(purchasing) + pm, f"{ref} — ETA changed",
                 f"New ETA {eta:%Y-%m-%d}" if eta else "ETA updated")
    except Exception:                       # pragma: no cover - defensive
        log.exception("notify_tracking failed")


def notify_tracking_problem(tracking, kind):
    """Failed registration / gone stale → Purchasing only."""
    try:
        doc = tracking.shipment.order.document
        title = (f"{doc.ref} — tracking failed" if kind == "failed"
                 else f"{doc.ref} — tracking has gone stale")
        for u in _role_users("HO_PURCHASING"):
            notify_user(u, title, tracking.last_error or "", doc=doc,
                        category="alert")
    except Exception:                       # pragma: no cover - defensive
        log.exception("notify_tracking_problem failed")


def notify_carrier_sync_failed(error):
    """The ocean-carrier list sync failed — alert admins + Purchasing so they
    know the picklist may be stale (never a silent degrade)."""
    try:
        for u in _role_users("ADMIN", "HO_PURCHASING"):
            notify_user(u, "Shipment carrier list sync failed",
                        (error or "")[:200], category="alert")
    except Exception:                       # pragma: no cover - defensive
        log.exception("notify_carrier_sync_failed failed")


def notify_void_request(pv, actor=None):
    """Tell the signatories that Finance has asked to void an authorised
    voucher, so they can authorise (or decline) the reversal."""
    for user in _role_users("SIGNATORY"):
        if actor and user.id == actor.id:
            continue
        notify_user(
            user, f"PV {pv.ref} — void requested",
            body=pv.void_reason or "", doc=pv, category="approval")


def notify_worker_request(batch):
    """Route a site worker-change batch to whoever it now waits on: the site PM
    for a submitted batch; the Directors for a PM-approved new-hire batch."""
    from .models import WorkerChangeRequest as WCR
    site = batch.site
    n = batch.worker_count
    label = {WCR.Kind.ADD: "new hires", WCR.Kind.REMOVE: "removals",
             WCR.Kind.TRANSFER: "transfers"}.get(batch.kind, "changes")
    body = f"{n} worker(s) · {site.code}"
    if batch.status == WCR.Status.SUBMITTED:
        for pm in site.current_pms():           # every co-PM
            notify_user(pm, f"Worker {label} — needs your approval",
                        body=body, category="approval")
    elif batch.status == WCR.Status.PM_APPROVED:    # ADD awaiting Director
        for user in _role_users("DIRECTOR"):
            notify_user(user, f"New hires ({n}) — activate",
                        body=body, category="approval")
    elif (batch.status == WCR.Status.APPROVED
          and batch.kind == WCR.Kind.TRANSFER and batch.to_site_id):
        # A transfer is approved by the SENDING site's PM, so the receiving
        # site learns nothing until men appear on its roster. Tell them — it is
        # news, not an approval (owner 2026-08-20).
        for pm in batch.to_site.current_pms():
            notify_user(pm, f"{n} worker(s) transferred to {batch.to_site.code}",
                        body=f"From {site.code}", category="info")


def notify_salary_revision(rev):
    """Route a salary revision to whoever it now waits on: the site PM for a
    submitted one, the Directors once PM-approved; on a final decision the
    requester is told the outcome."""
    from .models import SalaryRevision as SR
    body = f"{rev.employee.full_name} · {rev.site.code}"
    if rev.status == SR.Status.SUBMITTED:
        for pm in rev.site.current_pms():        # every co-PM
            notify_user(pm, "Salary revision — needs your approval",
                        body=body, category="approval")
    elif rev.status == SR.Status.PM_APPROVED:
        for user in _role_users("DIRECTOR"):
            notify_user(user, "Salary revision — needs approval",
                        body=body, category="approval")
    elif rev.requested_by_id:
        notify_user(rev.requested_by,
                    f"Salary revision {rev.get_status_display().lower()}",
                    body=body, category="alert")


def notify_subcontractor(sub, actor=None):
    """Route a subcontractor activation forward: PM approval → Directors act
    next; Director activation → tell the creator it's live."""
    from .models import Subcontractor
    body = f"{sub.name} · {sub.site.code}"
    if sub.status == Subcontractor.Status.PM_APPROVED:
        for user in _role_users("DIRECTOR"):
            notify_user(user, f"Subcontractor {sub.name} — activate",
                        body=body, category="approval")
    elif sub.status == Subcontractor.Status.APPROVED:
        if sub.created_by_id and (not actor or sub.created_by_id != actor.id):
            notify_user(sub.created_by, f"Subcontractor {sub.name} — approved",
                        body=body, category="alert")


def notify_pr_paid(pr, vendor, payment_ref, actor, slip=False, amount=None,
                   currency=""):
    """A supplier on a PR has been paid: Procurement hears at once, so the
    collection and the loading can be arranged (owner 2026-11-17 — the team
    found out only by asking Finance). Every HO Purchasing user is told, and
    whoever raised the PR. Says what is still unpaid on the PR, if anything.
    Never raises."""
    try:
        lines = list(pr.current_revision.lines.all()) \
            if pr.current_revision_id else []
        unpaid = [ln.vendor for ln in lines
                  if (ln.amount_cash or 0) > 0 and not ln.action_taken.strip()]
        what = f"{currency} {amount:,.2f} " if amount is not None else ""
        title = f"{pr.ref} paid — {vendor}"
        bits = [f"{what}paid, ref {payment_ref}".strip(),
                "slip attached" if slip else "no slip yet"]
        bits.append("still to pay: " + ", ".join(unpaid[:3])
                    + (f" +{len(unpaid) - 3}" if len(unpaid) > 3 else "")
                    if unpaid else "every supplier on this PR is paid")
        body = " · ".join(bits) + " · arrange collection / loading"
        who = {u.id: u for u in _role_users("HO_PURCHASING")}
        if pr.created_by_id and pr.created_by.is_active:
            who.setdefault(pr.created_by_id, pr.created_by)
        for u in who.values():
            if actor is not None and u.id == actor.id:
                continue
            notify_user(u, title, body=body, doc=pr, category="alert")
    except Exception:                       # pragma: no cover - defensive
        log.exception("notify_pr_paid failed")


def notify_user(user, title, body="", doc=None, category="alert"):
    """Ad-hoc notification (e.g. an import payment falling due).

    Title and body are TRIMMED to the column widths rather than allowed to
    overflow. A notification is an alert, not a record of truth, so a long
    body should cost the tail of a sentence — not the whole message. A
    release announcement with a 950-character body silently notified nobody:
    Postgres refused every insert on varchar(300), and the except below
    turned 39 failures into a quiet "0 of 39" (owner 2026-08-30)."""
    try:
        n = Notification.objects.create(
            recipient=user, title=(title or "")[:140],
            body=(body or "")[:300], category=category,
            doc_ref=getattr(doc, "ref", "") or "",
            doc_type=getattr(doc, "doc_type", "") or "",
            doc_status=getattr(doc, "status", "") or "")
        _push(n, user)
        return n
    except Exception:                       # pragma: no cover - defensive
        log.exception("notify_user failed")
        return None


def _push(notification, user):
    """Best-effort Web Push on top of the in-app record (never raises)."""
    try:
        from .push import dispatch_push
        dispatch_push(notification, user)
    except Exception:                       # pragma: no cover - defensive
        log.exception("push dispatch failed")
