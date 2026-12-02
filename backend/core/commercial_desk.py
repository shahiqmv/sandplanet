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

from . import commercial
from .models import Project, SitePmHistory

# Those who work the commercial side or sign what comes of it. The
# accountant is a Finance user with the Accountant access added.
ROLES = ("QS", "DIRECTOR", "ADMIN", "SIGNATORY", "PM")

# what a project's row counts as still to be done on its claims
OPEN = ("DRAFT", "SUBMITTED", "CERTIFIED")
ORDER = {"ACTIVE": 0, "AWARDED": 1, "ON_HOLD": 2, "POTENTIAL": 3, "CLOSED": 4}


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
    rows, claims = [], []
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
            w = commercial.claim_valuation(c, _cache=cache)["waterfall"]
            own.append(_claim_row(p, c, w, currency))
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
    return {
        "scope": scope,
        # the switch is for someone who has projects of their own
        "can_scope": bool(mine),
        "mine": len(mine),
        "projects": rows,
        "claims": claims,
        "counts": dict(Counter(c["status"] for c in claims)),
    }
