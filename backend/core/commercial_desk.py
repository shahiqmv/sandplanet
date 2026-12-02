"""The Commercial desk (owner 2026-12-02).

The QS team worked from pages spread over the menu: tenders under Sites,
receivables under Finance, and a claim only by way of Sites → the site → the
project → Commercial. There was no list of claims across projects at all.
This is what their own home reads: every project's commercial position on
one row, and every claim on one register.

It reads and nothing else. The figures are the ones each project's own
Claims tab shows — the same valuation, the same revenue summary.
"""
from collections import Counter
from datetime import timedelta

from django.utils import timezone

from . import commercial
from .models import Project, SitePmHistory, Variation

# Those who work the commercial side or sign what comes of it. The
# accountant is a Finance user with the Accountant access added.
ROLES = ("QS", "DIRECTOR", "ADMIN", "SIGNATORY", "PM")
# projects still being built — the ones a date can still be missed on
LIVE = ("AWARDED", "ACTIVE", "ON_HOLD")

# what a project's row counts as still to be done on its claims
OPEN = ("DRAFT", "SUBMITTED", "CERTIFIED")
ORDER = {"ACTIVE": 0, "AWARDED": 1, "ON_HOLD": 2, "POTENTIAL": 3, "CLOSED": 4}
# a variation between being written and the Employer's answer
VO_OPEN = ("DRAFT", "PD_PENDING", "PD_APPROVED", "SUBMITTED")
# a tender still being priced is flagged this many days before it is due
TENDER_DUE_DAYS = 14


def can_use(user):
    return user.role in ROLES or user.has_role("ACCOUNTANT")


def visible_projects(user):
    """A PM reads the projects of the sites they are PM of — the same line
    the project page draws; everyone else here reads every project."""
    qs = Project.objects.select_related("site", "qs", "boq")
    if user.role == "PM":
        sites = SitePmHistory.objects.filter(
            pm_user=user, to_date__isnull=True).values_list("site_id",
                                                            flat=True)
        qs = qs.filter(site_id__in=list(sites))
    return qs


def _claim_row(project, claim, w, currency):
    return {
        "id": claim.id, "project_id": project.id,
        "project_code": project.code, "project_title": project.title,
        "site_code": project.site.code,
        "ref": claim.ref, "claim_type": claim.claim_type,
        "variation_ref": claim.variation.ref if claim.variation_id else None,
        "status": claim.status, "work_done_upto": claim.work_done_upto,
        "certified_at": claim.certified_at, "invoice_no": claim.invoice_no,
        "currency": currency,
        "net_due": w["net_due"], "gst": w["gst"], "total": w["total"],
        "net_to_pay": w["net_to_pay"],
    }


def overview(user, scope="all"):
    """Every project the user may see with its contract sum, what is
    certified, billed and still owed, and its claims — and those claims as
    one list. `scope` "mine" keeps to the projects the user is the assigned
    QS of."""
    projects = list(visible_projects(user))
    mine = [p for p in projects if p.qs_id == user.id]
    if scope == "mine" and mine:
        projects = mine
    else:
        scope = "all"
    projects.sort(key=lambda p: (ORDER.get(p.status, 9), p.site.code, p.code))
    rows, claims, attention = [], [], []
    today = timezone.localdate()
    for p in projects:
        # one valuation of each claim serves its row, the register and the
        # revenue summary — and the chain of claims before it
        cache = {}
        mains = sorted(p.claims.select_related("variation"),
                       key=lambda c: (bool(c.variation_id),
                                      c.variation.seq if c.variation_id else 0,
                                      c.seq))
        rev = commercial.project_revenue_summary(p, _cache=cache)
        currency = rev["currency"]
        own = []
        for c in mains:
            val = commercial.claim_valuation(c, _cache=cache)
            own.append(_claim_row(p, c, val["waterfall"], currency))
            attention += _claim_attention(p, c, val, currency, today)
        claims += own
        last = next((r for r in reversed(own) if not r["variation_ref"]),
                    own[-1] if own else None)
        by = Counter(r["status"] for r in own)
        rows.append({
            "id": p.id, "code": p.code, "title": p.title, "status": p.status,
            "site_code": p.site.code, "site_name": p.site.name,
            "qs": p.qs.full_name if p.qs_id else None,
            "is_mine": p.qs_id == user.id,
            "has_boq": getattr(p, "boq", None) is not None,
            "currency": currency,
            "contract_original": rev["contract_original"],
            "contract_revised": rev["contract_revised"],
            "certified": rev["certified_revenue"],
            "pct_complete": rev["pct_complete"],
            "billed": rev["billed"], "received": rev["received"],
            "outstanding": rev["outstanding"],
            "retention_held": rev["retention_held"],
            "claims": len(own),
            "open": {s: by[s] for s in OPEN if by[s]},
            "last_claim": ({k: last[k] for k in (
                "id", "ref", "status", "work_done_upto", "total")}
                if last else None),
        })
    variations = _variations(projects, today)
    attention += [a for v in variations if (a := _variation_attention(v))]
    attention += _tender_attention(user, scope, today)
    attention.sort(key=lambda a: (a["rank"], -(a["days"] or 0)))
    dates = (_claim_dates(projects, rows, claims, today)
             + _project_dates(projects, rows, today)
             + _tender_dates(user, scope, today))
    dates.sort(key=lambda d: (d["on"], d["kind"], d["what"]))
    return {
        "scope": scope,
        # the switch is for someone who has projects of their own
        "can_scope": bool(mine),
        "mine": len(mine),
        "projects": rows,
        "claims": claims,
        "counts": dict(Counter(c["status"] for c in claims)),
        "variations": variations,
        "variation_counts": dict(Counter(v["status"] for v in variations)),
        "attention": attention,
        "deadlines": dates,
    }


# ---- what is waiting on someone -------------------------------------------
#
# Each entry says what it is, where, why it is on the list and how long it
# has been so, and what to open. `rank` orders the list: what can cost money
# or a tender first, then what is waiting on us, then what waits on others.

def _note(group, rank, tone, what, where, text, open_, days=None,
          amount=None, currency=""):
    return {"group": group, "rank": rank, "tone": tone, "what": what,
            "where": where, "text": text, "days": days, "amount": amount,
            "currency": currency, "open": open_}


def _days(since, today):
    if since is None:
        return None
    if hasattr(since, "hour"):
        since = timezone.localtime(since).date()
    return max((today - since).days, 0)


def _claim_attention(project, claim, val, currency, today):
    from .receivables import due_date
    where = f"{project.code} · {project.site.code}"
    target = {"type": "claim", "project_id": project.id, "claim_id": claim.id}
    w = val["waterfall"]
    out = []
    if claim.status in ("DRAFT", "SUBMITTED"):
        # A back charge taken off the certified work on an earlier claim and
        # left off this one is still deducted — right if it was raised once,
        # a double deduction if this claim re-worded it. Worth a look before
        # the claim goes out. (After-GST charges raised claim by claim are
        # the normal case and are not listed.)
        left = [d for d in val["carried_deductions"]
                if d["before_gst"] or d["kind"] == "WITHHELD"]
        if left:
            names = ", ".join(d["label"] for d in left[:2]) + (
                f" and {len(left) - 2} more" if len(left) > 2 else "")
            out.append(_note(
                "claims", 1, "alert", claim.ref, where,
                f"earlier back charge not on this claim's list — {names}",
                target, amount=sum(d["cumulative"] for d in left),
                currency=currency))
    if claim.status == "DRAFT":
        out.append(_note("claims", 4, "warn", claim.ref, where,
                         "in draft — to finish and submit", target,
                         days=_days(claim.updated_at, today),
                         amount=w["total"], currency=currency))
    elif claim.status == "SUBMITTED":
        out.append(_note("claims", 5, "warn", claim.ref, where,
                         "with the Director for clearance", target,
                         days=_days(claim.updated_at, today),
                         amount=w["total"], currency=currency))
    elif claim.status == "CERTIFIED":
        late = (today - due_date(claim)).days
        if late > 0:
            out.append(_note("claims", 7, "alert", claim.ipc_ref, where,
                             "certified and past its due date, not paid",
                             target, days=late, amount=w["net_to_pay"],
                             currency=currency))
    return out


def _variations(projects, today):
    """Every variation on these projects, as one list."""
    by_id = {p.id: p for p in projects}
    out = []
    for v in (Variation.objects.filter(project_id__in=list(by_id))
              .prefetch_related("items").order_by("project_id", "seq")):
        p = by_id[v.project_id]
        boq = getattr(p, "boq", None)
        # how long it has stood where it stands
        since = {"PD_PENDING": v.updated_at, "PD_APPROVED": v.pd_approved_at,
                 "SUBMITTED": v.sent_at, "DRAFT": v.updated_at}.get(v.status)
        out.append({
            "id": v.id, "project_id": p.id, "project_code": p.code,
            "project_title": p.title, "site_code": p.site.code,
            "ref": v.ref, "title": v.title, "kind": v.kind,
            "status": v.status, "status_label": v.get_status_display(),
            "billing": v.billing, "amount": v.signed_total,
            "currency": boq.currency if boq else "USD",
            "ref_date": v.ref_date, "sent_at": v.sent_at,
            "employer_approved_on": v.employer_approved_on,
            "employer_ref": v.employer_ref,
            "waiting_days": _days(since, today),
        })
    return out


def _variation_attention(v):
    why = {"PD_PENDING": (3, "warn", "with the Director for approval"),
           "PD_APPROVED": (3, "warn", "approved internally — not yet sent "
                                      "to the Employer"),
           "SUBMITTED": (6, "info", "with the Employer"),
           "DRAFT": (4, "info", "in draft")}.get(v["status"])
    if why is None:
        return None
    rank, tone, text = why
    return _note("variations", rank, tone, v["ref"],
                 f"{v['project_code']} · {v['site_code']}", text,
                 {"type": "project", "project_id": v["project_id"],
                  "tab": "variations"},
                 days=v["waiting_days"], amount=v["amount"],
                 currency=v["currency"])


def _tender_attention(user, scope, today):
    """Tenders still being priced with their due date close or past, and
    query sheets sent to a client with questions still unanswered."""
    from . import tenders as svc
    from .models import TenderQuery
    if not svc.can_view(user):
        return []
    qs = svc.visible_to(user).filter(document__status__in=svc.OPEN_STATUSES)
    if scope == "mine":
        qs = qs.filter(assigned_to=user)
    out, ids = [], []
    for t in qs:
        ids.append(t.id)
        doc = t.document
        where = f"{t.client_name} · {doc.site.code}" if doc.site_id \
            else t.client_name
        target = {"type": "tender", "tender_id": t.id}
        if doc.status in svc.WORKING_STATUSES and t.due_date:
            left = (t.due_date - today).days
            if left < 0:
                out.append(_note("tenders", 0, "alert", doc.ref, where,
                                 "past its due date and not yet sent",
                                 target, days=-left))
            elif left <= TENDER_DUE_DAYS:
                out.append(_note(
                    "tenders", 2, "warn", doc.ref, where,
                    "due today" if left == 0 else
                    f"due in {left} day{'' if left == 1 else 's'}", target))
    for q in (TenderQuery.objects.filter(tender_id__in=ids,
                                         issued_at__isnull=False)
              .select_related("tender__document__site")
              .prefetch_related("items")):
        items = list(q.items.all())
        waiting = sum(1 for i in items if not i.is_answered)
        if not waiting:
            continue
        t = q.tender
        out.append(_note(
            "tenders", 8, "info", q.ref,
            f"{t.client_name} · {t.document.site.code}"
            if t.document.site_id else t.client_name,
            f"{waiting} of {len(items)} question"
            f"{'' if len(items) == 1 else 's'} unanswered",
            {"type": "tender", "tender_id": t.id},
            days=_days(q.issued_at, today)))
    return out


# ---- the dates the commercial side works to --------------------------------
#
# One list of every date with money or entitlement hanging on it, each from
# the record that already holds it — nothing is typed in twice. A date that
# has passed stays on the list while the thing it was for is still undone.

def _date(kind, on, what, where, text, open_, today, amount=None,
          currency=""):
    return {"kind": kind, "on": on, "left": (on - today).days, "what": what,
            "where": where, "text": text, "amount": amount,
            "currency": currency, "open": open_}


def _add_months(d, months):
    import calendar
    from datetime import date
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _claim_dates(projects, rows, claims, today):
    """When each certified claim falls due, and when each project's next
    claim is — a month on from the day its last one ran to, the cycle the
    company claims on."""
    from .models import ProgressClaim
    from .receivables import due_date
    by_id = {p.id: p for p in projects}
    out = []
    unpaid = [c["id"] for c in claims if c["status"] == "CERTIFIED"]
    objs = {c.id: c for c in ProgressClaim.objects.filter(
        id__in=unpaid).select_related("project")}
    for c in claims:
        if c["id"] not in objs:
            continue
        claim = objs[c["id"]]
        out.append(_date(
            "payment", due_date(claim), claim.ipc_ref,
            f"{c['project_code']} · {c['site_code']}",
            "payment due on the certified claim"
            + (f" · {c['invoice_no']}" if c["invoice_no"] else ""),
            {"type": "claim", "project_id": c["project_id"],
             "claim_id": c["id"]}, today,
            amount=c["net_to_pay"], currency=c["currency"]))
    for row in rows:
        p = by_id[row["id"]]
        if p.status not in LIVE:
            continue
        mine = [c for c in claims if c["project_id"] == p.id
                and not c["variation_ref"]]
        # one already being written or with the Director is the next claim
        if any(c["status"] in ("DRAFT", "SUBMITTED") for c in mine):
            continue
        ran_to = [c["work_done_upto"] for c in mine
                  if c["claim_type"] != "ADVANCE" and c["work_done_upto"]]
        if not ran_to:
            continue
        last = max(ran_to)
        out.append(_date(
            "claim", _add_months(last, 1), "Next claim",
            f"{p.code} · {p.site.code}",
            f"the last ran to {last.strftime('%d %b %Y')}",
            {"type": "project", "project_id": p.id, "tab": "claims"}, today))
    return out


def _project_dates(projects, rows, today):
    """Completion, the end of defects liability, the covers that expire and
    the notices of delay still to serve."""
    from .models import (DelayEvent, ExtensionOfTime, HandoverDossier,
                         ProjectBond, UnitHandover)
    by_id = {p.id: p for p in projects}
    held = {r["id"]: (r["retention_held"], r["currency"]) for r in rows}
    ids = list(by_id)
    out = []

    def where(p):
        return f"{p.code} · {p.site.code}"

    # the completion date as extended, where an extension of time moved it
    moved = {}
    for e in ExtensionOfTime.objects.filter(
            project_id__in=ids, revised_completion__isnull=False):
        moved[e.project_id] = max(moved.get(e.project_id,
                                            e.revised_completion),
                                  e.revised_completion)
    for p in projects:
        on = moved.get(p.id) or p.planned_completion
        if on and p.status in LIVE and not p.actual_completion:
            out.append(_date(
                "completion", on, "Completion", where(p),
                "date for completion"
                + (" as extended" if p.id in moved else "")
                + (f" — damages: {p.liquidated_damages}"
                   if p.liquidated_damages else ""),
                {"type": "project", "project_id": p.id}, today))

    def retention(p):
        amount, ccy = held.get(p.id, (0, ""))
        return (amount, ccy) if amount and amount > 0 else (None, "")

    # Defects liability: retention is released against it, so a period
    # that has ended stays on the list while retention is still held.
    for d in HandoverDossier.objects.filter(project_id__in=ids):
        p = by_id[d.project_id]
        on = d.defects_liability_ends()
        amount, ccy = retention(p)
        if on and (on >= today or amount):
            out.append(_date(
                "dlp", on, "Defects liability ends", where(p),
                "retention still held" if amount
                else f"taken over {d.taking_over_on.strftime('%d %b %Y')}",
                {"type": "project", "project_id": p.id, "tab": "handover"},
                today, amount=amount, currency=ccy))
    for h in (UnitHandover.objects.filter(unit__project_id__in=ids,
                                          handed_over_on__isnull=False)
              .select_related("unit")):
        p = by_id[h.unit.project_id]
        on = h.defects_liability_ends()
        if on and on >= today:
            out.append(_date(
                "dlp", on, f"Defects liability ends — {h.unit.ref}",
                where(p),
                f"handed over {h.handed_over_on.strftime('%d %b %Y')}",
                {"type": "project", "project_id": p.id, "tab": "units"},
                today))

    for b in ProjectBond.objects.filter(
            project_id__in=ids, expiry_date__isnull=False).exclude(
            status="CANCELLED"):
        p = by_id[b.project_id]
        # an expired cover on a job still running is a cover to renew; on a
        # finished job it is just history
        if b.expiry_date < today and p.status not in LIVE:
            continue
        out.append(_date(
            "cover", b.expiry_date, f"{b.get_kind_display()} expires",
            where(p), b.insurer or b.policy_ref or "policy on file",
            {"type": "project", "project_id": p.id, "tab": "bonds"}, today,
            amount=b.insured_value, currency=b.currency))

    # A delay at the Employer's risk with no notice served: the entitlement
    # lapses on the contract's time bar, counted from the day it began.
    for e in (DelayEvent.objects.filter(
            project_id__in=ids, responsibility="EMPLOYER",
            notice__isnull=True).select_related("document")):
        p = by_id[e.project_id]
        if not p.notice_period_days:
            continue                    # no clock set: none is invented
        out.append(_date(
            "notice", e.started_on + timedelta(days=p.notice_period_days),
            f"Notice of delay to serve — {e.document.ref}", where(p),
            e.title, {"type": "page", "page": "contract"}, today))
    return out


def _tender_dates(user, scope, today):
    from . import tenders as svc
    if not svc.can_view(user):
        return []
    qs = svc.visible_to(user).filter(
        document__status__in=svc.WORKING_STATUSES, due_date__isnull=False)
    if scope == "mine":
        qs = qs.filter(assigned_to=user)
    return [_date("tender", t.due_date, t.document.ref,
                  f"{t.client_name} · {t.document.site.code}"
                  if t.document.site_id else t.client_name,
                  f"submission due — {t.title}",
                  {"type": "tender", "tender_id": t.id}, today)
            for t in qs]
