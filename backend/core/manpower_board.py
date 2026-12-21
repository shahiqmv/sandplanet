"""Manpower across the company on one page (owner 2026-12-16).

The count of men at a site, who turned up and who did not, lived on each
site's own page: to know where the company stood on a morning somebody had to
open every site in turn. This puts the estate on one screen for a day — site
by site, trade by trade, the last thirty days, and what needs a decision.

Three rules it keeps:
  * "At work" is ATTENDANCE, never the daily allocation sheet — a crew moves
    between tasks in a day and a sum of allocations counts it twice.
  * Subcontract men are counted beside our own, never in with them.
  * No pay. Names, trades and counts only, so the Director and a PM can read
    it like anyone else.

Who reads it (owner): the Director, the signatories, HR, Finance and Admin
see every site; a PM sees the sites they are a current PM of.
"""
from collections import defaultdict
from datetime import date, timedelta

from django.db.models import Q
from django.utils import timezone

from .models import (Attendance, Employee, EmployeeSiteAllocation,
                     ManpowerCategory, OnboardingCase, Site, WorkerChangeRequest,
                     WorkerLeave)

READ_ALL = ("DIRECTOR", "SIGNATORY", "HO_HR", "FINANCE", "ADMIN")
TREND_DAYS = 30
AT_WORK = ("PRESENT", "HALF_DAY")
LEAVE = ("LEAVE", "PAID_LEAVE")
COUNTS = ("books", "at_work", "absent", "sick", "leave", "not_marked")
WATCH_ROWS = 60          # names listed under a watch line


def scope(user):
    """(sites, whole_company) this person may read, or None if it is not
    theirs to read."""
    if user.has_any(READ_ALL):
        return list(Site.objects.order_by("code")), True
    if user.has_role("PM"):
        mine = list(Site.objects.filter(
            pm_history__to_date__isnull=True,
            pm_history__pm_user=user).distinct().order_by("code"))
        return (mine, False) if mine else None
    return None


def can_read(user):
    return scope(user) is not None


# ---- who was where ---------------------------------------------------------

class _Estate:
    """Every man's allocations over a window, so any day in it can be asked
    "which site was he on" without another query."""

    def __init__(self, start, end, site_ids=None):
        self.today = timezone.localdate()
        rows = EmployeeSiteAllocation.objects.filter(
            from_date__lte=end, employee__hire_pending=False,
            employee__sub_pending=False,
        ).filter(Q(to_date__isnull=True) | Q(to_date__gte=start))
        if site_ids is not None:
            # a man who moved between a site of mine and another is still
            # placed on the right one each day: take all his rows
            rows = rows.filter(employee_id__in=EmployeeSiteAllocation.objects
                               .filter(site_id__in=site_ids, from_date__lte=end)
                               .filter(Q(to_date__isnull=True)
                                       | Q(to_date__gte=start))
                               .values("employee_id"))
        self.by_emp = defaultdict(list)
        self.emp = {}
        for a in rows.select_related("employee__job_category").order_by(
                "-from_date", "-id"):
            self.by_emp[a.employee_id].append(a)
            self.emp[a.employee_id] = a.employee

    def site_on(self, emp_id, day):
        """The site he was on the books of that day, or None. A transfer
        leaves both rows covering the day he moved: the later one is where
        he went."""
        emp = self.emp[emp_id]
        for a in self.by_emp[emp_id]:
            if a.from_date > day or (a.to_date and a.to_date < day):
                continue
            if day >= self.today:
                return a.site_id if emp.is_active else None
            # a man since gone was there until his row was closed
            if emp.is_active or a.to_date is not None:
                return a.site_id
            return None
        return None


def _leaves(start, end):
    """Leave granted by HR that covers any day in the window. A man on leave
    is held at head office, so he is counted away from the site he left."""
    return list(WorkerLeave.objects.filter(
        from_date__lte=end, to_date__gte=start, cancelled_at__isnull=True,
    ).select_related("employee__job_category", "from_site"))


def _away_on(leaves, day):
    """{employee id: leave} for the men away on leave that day."""
    out = {}
    for lv in leaves:
        if lv.from_date <= day <= lv.to_date and (
                lv.returned_on is None or lv.returned_on > day):
            out[lv.employee_id] = lv
    return out


def _mark(remark):
    if remark is None:
        return "not_marked"
    if remark in AT_WORK:
        return "at_work"
    if remark in LEAVE:
        return "leave"
    return "sick" if remark == "SICK" else "absent"


def _blank():
    return dict.fromkeys(COUNTS, 0)


# ---- the board -------------------------------------------------------------

def board(user, day=None):
    """The page for one day, or None if this person may not read it."""
    sc = scope(user)
    if sc is None:
        return None
    sites, company = sc
    today = timezone.localdate()
    day = min(day or today, today)
    start = day - timedelta(days=TREND_DAYS - 1)
    site_ids = None if company else [s.id for s in sites]
    in_scope = {s.id for s in sites}
    by_id = {s.id: s for s in sites}
    head_office = next((s.id for s in sites if s.is_head_office), None)

    estate = _Estate(start, day, site_ids)
    leaves = _leaves(start, day)
    marks = defaultdict(dict)                 # day -> {employee: remark}
    att = Attendance.objects.filter(day__gte=start, day__lte=day)
    if site_ids is not None:
        att = att.filter(employee_id__in=list(estate.emp))
    for emp_id, d, remark in att.values_list("employee_id", "day", "remark"):
        marks[d][emp_id] = remark

    # ---- the day itself
    away = _away_on(leaves, day)
    rows = {s.id: {"direct": _blank(), "sub": _blank(), "away": 0}
            for s in sites}
    cats = {}                                 # category id -> cell counts

    def cat_cell(category, engagement, site_id):
        key = category.id if category else 0
        c = cats.setdefault(key, {
            "id": key, "name": category.name if category else "Uncategorised",
            "grp": category.grp if category else "LABOUR",
            "order": category.sort_order if category else 9999,
            "direct": {}, "sub": {}})
        return c[engagement].setdefault(site_id, [0, 0])

    for emp_id, emp in estate.emp.items():
        site_id = estate.site_on(emp_id, day)
        if site_id is None:
            continue
        direct = emp.engagement_type == "DIRECT"
        if direct and emp_id in away:
            home = away[emp_id].from_site_id or site_id
            if home in in_scope:
                rows[home]["away"] += 1
            continue
        if site_id not in in_scope:
            continue
        kind = "direct" if direct else "sub"
        state = _mark(marks[day].get(emp_id))
        rows[site_id][kind]["books"] += 1
        rows[site_id][kind][state] += 1
        cell = cat_cell(emp.job_category, kind, site_id)
        cell[0] += 1
        cell[1] += state == "at_work"

    site_rows = []
    for s in sites:
        r = rows[s.id]
        if not (r["direct"]["books"] or r["sub"]["books"] or r["away"]):
            continue
        # entered once any of the site's own men is marked. A register row
        # alone is not that: a man on paid leave is pre-marked at head
        # office, which said head office had entered when it had not.
        entered = (r["direct"]["books"] != r["direct"]["not_marked"]
                   or r["sub"]["books"] != r["sub"]["not_marked"])
        site_rows.append({
            "id": s.id, "code": s.code, "name": s.name, "status": s.status,
            "is_head_office": s.is_head_office,
            "rest_day": day.isoweekday() not in (s.working_days or []),
            "attendance_entered": entered,
            **r["direct"], "away": r["away"],
            "sub_books": r["sub"]["books"], "sub_at_work": r["sub"]["at_work"],
        })
    site_rows.sort(key=lambda r: (r["is_head_office"], r["status"] != "ACTIVE",
                                  r["code"]))
    total = {k: sum(r[k] for r in site_rows)
             for k in (*COUNTS, "away", "sub_books", "sub_at_work")}

    shown = [r["id"] for r in site_rows]
    categories = []
    for c in sorted(cats.values(), key=lambda c: (c["grp"] != "LABOUR",
                                                  c["order"], c["name"])):
        out = {"id": c["id"], "name": c["name"], "grp": c["grp"]}
        for kind in ("direct", "sub"):
            out[kind] = {str(sid): v for sid, v in c[kind].items()}
            out[f"{kind}_books"] = sum(v[0] for v in c[kind].values())
            out[f"{kind}_at_work"] = sum(v[1] for v in c[kind].values())
        categories.append(out)

    out = {
        "day": day, "today": today, "is_today": day == today,
        "company": company,
        "scope": "All sites" if company else ", ".join(s.code for s in sites),
        "sites": site_rows, "total": total,
        # every direct man the company has, the ones away on leave included
        "strength": total["books"] + total["away"],
        "awaiting": [r["code"] for r in site_rows
                     if not r["attendance_entered"] and not r["rest_day"]
                     and r["books"]],
        "categories": categories,
        "groups": dict(ManpowerCategory.GROUPS),
        "site_order": shown,
        "trend": _trend(estate, leaves, marks, start, day, in_scope,
                        head_office),
    }
    if day == today:
        out["watch"] = _watch(sites, company, by_id, today)
    return out


def _trend(estate, leaves, marks, start, end, in_scope, head_office):
    """Thirty days to the day asked: our own men on the books and at work,
    and the subcontract men at work, for the estate and for each site."""
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    zero = [0] * len(days)
    series = defaultdict(lambda: {"books": list(zero), "at_work": list(zero),
                                  "sub_at_work": list(zero)})
    every = {"books": list(zero), "at_work": list(zero),
             "sub_at_work": list(zero)}
    for i, d in enumerate(days):
        away = _away_on(leaves, d)
        todays = marks[d]
        for emp_id, emp in estate.emp.items():
            site_id = estate.site_on(emp_id, d)
            if site_id is None:
                continue
            direct = emp.engagement_type == "DIRECT"
            at_work = todays.get(emp_id) in AT_WORK
            if direct and emp_id in away:
                home = away[emp_id].from_site_id or site_id
                if home in in_scope:
                    every["books"][i] += 1     # ours, though not at a site
                continue
            if site_id not in in_scope:
                continue
            s = series[site_id]
            if direct:
                s["books"][i] += 1
                every["books"][i] += 1
                s["at_work"][i] += at_work
                every["at_work"][i] += at_work
            else:
                s["sub_at_work"][i] += at_work
                every["sub_at_work"][i] += at_work
    return {"days": days, "all": every,
            "sites": {str(sid): s for sid, s in series.items()}}


# ---- what needs a decision -------------------------------------------------

def _person(emp, site_code="", note="", when=None):
    return {"emp_no": emp.emp_no, "name": emp.full_name,
            "trade": emp.job_category.name if emp.job_category_id else "",
            "site": site_code or "", "note": note, "when": when}


def _line(key, label, rows, tone="info", total=None):
    return {"key": key, "label": label, "tone": tone,
            "count": len(rows) if total is None else total,
            "rows": rows[:WATCH_ROWS]}


def _watch(sites, company, by_id, today):
    """Today only: what is about to change the count, or is wrong with it."""
    from . import onboarding, permits
    ids = None if company else [s.id for s in sites]
    out = []

    def mine(qs, field):
        return qs if ids is None else qs.filter(**{f"{field}__in": ids})

    # permits about to run out: a man without one cannot stay on site
    rows = [{"emp_no": a["emp_no"], "name": a["full_name"], "trade": "",
             "site": a["site_code"] or "", "when": a["work_permit_expiry"],
             "note": ("expired" if a["days"] is not None and a["days"] < 0
                      else "")}
            for a in permits.alerts(site_ids=ids)]
    out.append(_line("permits", "Work permits expiring within 30 days", rows,
                     tone="alert" if any(r["note"] for r in rows) else "warn"))

    # leave: who is due back, and who should already be
    open_leave = mine(WorkerLeave.objects.filter(
        returned_on__isnull=True, cancelled_at__isnull=True,
        from_date__lte=today), "from_site_id").select_related(
        "employee__job_category", "from_site").order_by("to_date")
    overdue, due = [], []
    for lv in open_leave:
        code = lv.from_site.code if lv.from_site_id else ""
        if lv.to_date < today:
            overdue.append(_person(lv.employee, code, when=lv.to_date))
        elif lv.to_date <= today + timedelta(days=7):
            due.append(_person(lv.employee, code, when=lv.to_date))
    out.append(_line("leave_due", "Due back from leave within 7 days", due))
    out.append(_line("leave_overdue", "Leave ended, return not recorded",
                     overdue, tone="alert"))

    # recruits on their way
    cases = mine(OnboardingCase.objects.exclude(
        document__status__in=onboarding.TERMINAL).filter(
        document__is_void=False, arrived_date__isnull=True),
        "document__site_id").select_related("document__site", "job_category")
    coming = [c for c in cases if c.mobilisation_date
              and c.mobilisation_date <= today + timedelta(days=14)]
    coming.sort(key=lambda c: c.mobilisation_date)
    out.append(_line(
        "arriving", "Recruits expected within 14 days",
        [{"emp_no": c.document.ref, "name": c.full_name,
          "trade": (c.job_category.name if c.job_category_id
                    else c.trade_designation),
          "site": c.document.site.code if c.document.site_id else "",
          "when": c.mobilisation_date,
          "note": "date passed" if c.mobilisation_date < today else ""}
         for c in coming]))
    out.append(_line("pipeline", "Recruits in onboarding, not yet arrived",
                     [], total=cases.count()))

    # changes to a site's men waiting for somebody's approval
    waiting = mine(WorkerChangeRequest.objects.filter(
        status__in=("SUBMITTED", "PM_APPROVED")), "site_id").select_related(
        "site", "to_site").order_by("created_at")
    words = {"ADD": "new hires", "REMOVE": "removals", "TRANSFER": "transfer"}
    rows = []
    for w in waiting:
        n = w.items.count()
        rows.append({
            "emp_no": "", "trade": "", "site": w.site.code,
            "name": f"{n} {'man' if n == 1 else 'men'} — {words[w.kind]}"
                    + (f" to {w.to_site.code}" if w.to_site_id else ""),
            "when": timezone.localtime(w.created_at).date(),
            "note": ("with the Director" if w.status == "PM_APPROVED"
                     else "with the PM")})
    out.append(_line("changes", "Hires, removals and transfers waiting for "
                     "approval", rows, tone="warn"))

    # men left on a site that has closed
    closed = [s.id for s in sites if s.status == "CLOSED"]
    stranded = EmployeeSiteAllocation.objects.filter(
        to_date__isnull=True, site_id__in=closed, employee__is_active=True,
    ).select_related("employee__job_category", "site")
    out.append(_line("closed_site", "Still on the books of a closed site",
                     [_person(a.employee, a.site.code) for a in stranded],
                     tone="alert"))

    if company:
        placed = EmployeeSiteAllocation.objects.filter(
            to_date__isnull=True).values("employee_id")
        loose = Employee.objects.hr_managed().filter(
            is_active=True).exclude(id__in=placed).select_related(
            "job_category").order_by("emp_no")
        out.append(_line("no_site", "On the payroll with no site",
                         [_person(e) for e in loose], tone="alert"))
    return [w for w in out if w["count"]]


# ---- the same page as a report (PDF and Excel) ------------------------------

def as_report(b):
    """The board in the shape the management reports print, so the PDF on
    the letterhead and the Excel book need nothing of their own."""
    from .reports import col, kpi, section
    t = b["total"]
    kpis = [kpi("On the books", b["strength"], "int",
                "our own men, those on leave included"),
            kpi("At work", t["at_work"], "int"),
            # six to a row on the page
            kpi("Absent or sick", t["absent"] + t["sick"], "int",
                f"{t['absent']} absent · {t['sick']} sick"),
            kpi("On leave", t["leave"] + t["away"], "int"),
            kpi("Not marked", t["not_marked"], "int"),
            kpi("Subcontract at work", t["sub_at_work"], "int",
                f"of {t['sub_books']} on site")]

    site_cols = [col("site", "Site", wide=True), col("books", "On books", "int"),
                 col("at_work", "At work", "int"), col("absent", "Absent", "int"),
                 col("sick", "Sick", "int"), col("leave", "Leave", "int"),
                 col("not_marked", "Not marked", "int"),
                 col("away", "Away on leave", "int"),
                 col("sub_books", "Subcontract on site", "int"),
                 col("sub_at_work", "Subcontract at work", "int"),
                 col("flag", "")]
    site_rows = [{**r, "site": f"{r['code']} — {r['name']}",
                  "flag": ("rest day" if r["rest_day"]
                           else "" if r["attendance_entered"]
                           else "attendance not entered")}
                 for r in b["sites"]]
    sections = [section(
        "By site", site_cols, site_rows, total={**t, "site": "Total"},
        note="On books is the site's own register that day. Away on leave "
             "are the men HR has granted leave, held at head office and "
             "shown against the site they left.")]

    codes = {r["id"]: r["code"] for r in b["sites"]}
    for kind, title in (("direct", "By category — our own men"),
                        ("sub", "By category — subcontract men")):
        cats = [c for c in b["categories"] if c[f"{kind}_books"]]
        if not cats:
            continue
        cols = [col("name", "Category", wide=True), col("grp", "Group"),
                col("books", "On books", "int"),
                col("at_work", "At work", "int")]
        cols += [col(f"s{sid}", codes[sid], "int") for sid in b["site_order"]]
        rows = []
        for c in cats:
            row = {"name": c["name"], "grp": b["groups"].get(c["grp"], c["grp"]),
                   "books": c[f"{kind}_books"], "at_work": c[f"{kind}_at_work"]}
            for sid in b["site_order"]:
                row[f"s{sid}"] = (c[kind].get(str(sid)) or [None])[0]
            rows.append(row)
        tot = {"name": "Total", "books": sum(r["books"] for r in rows),
               "at_work": sum(r["at_work"] for r in rows)}
        for sid in b["site_order"]:
            tot[f"s{sid}"] = sum(r[f"s{sid}"] or 0 for r in rows)
        sections.append(section(title, cols, rows, total=tot,
                                note="Under each site: the men on its books."))

    tr = b["trend"]
    sections.append(section(
        f"The last {len(tr['days'])} days",
        [col("day", "Day", "date"), col("books", "On the books", "int"),
         col("at_work", "At work", "int"),
         col("sub_at_work", "Subcontract at work", "int")],
        [{"day": d, "books": tr["all"]["books"][i],
          "at_work": tr["all"]["at_work"][i],
          "sub_at_work": tr["all"]["sub_at_work"][i]}
         for i, d in enumerate(tr["days"])]))

    for w in b.get("watch") or []:
        if not w["rows"]:
            continue
        sections.append(section(
            f"{w['label']} ({w['count']})",
            [col("emp_no", "No."), col("name", "Name", wide=True),
             col("trade", "Category"), col("site", "Site"),
             col("when", "Date", "date"), col("note", "")], w["rows"]))

    notes = ["At work is taken from the attendance register, not from the "
             "daily allocation sheets.",
             "Subcontract men are counted beside the company's own and are "
             "in none of the other figures."]
    if b["awaiting"]:
        notes.insert(0, "Attendance not entered when this was run: "
                        + ", ".join(b["awaiting"]) + ".")
    return {"title": "Manpower status", "kpis": kpis, "sections": sections,
            "notes": notes, "scope": b["scope"],
            "period": f"{b['day']:%A %d %b %Y}", "currency": "", "months": 1,
            "key": "manpower-status"}


def parse_day(raw):
    """(day, error). No day given is today; a day ahead is refused."""
    if not raw:
        return timezone.localdate(), None
    try:
        day = date.fromisoformat(str(raw))
    except ValueError:
        return None, "Give the day as YYYY-MM-DD."
    if day > timezone.localdate():
        return None, "That day has not come yet."
    return day, None
