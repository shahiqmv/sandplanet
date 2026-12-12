"""Payroll computation helpers.

Kept separate from the HR views so the monthly run and the payslip share one
source of truth for pay maths. Money is quantised to 2dp at the edges.
"""
import calendar
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from django.db.models import Q, Max, Min

from .audit import audit
from .models import Attendance, CompanyParameter, Employee, SalaryAdvance

TWO = Decimal("0.01")
# LEAVE means leave WITHOUT pay and always has; PAID_LEAVE is the other kind
# and is paid like a worked day (owner 2026-08-20).
#
# SICK is paid. It sat in ABSENT_MARKS and so was deducted, which the sites
# reported after the July run: 55 sick days across 34 men, MVR 11,911 of pay
# withheld from people who were ill. A man granted sick leave is entitled to
# his day (owner 2026-08-31).
ABSENT_MARKS = ("ABSENT", "LEAVE")
PAID_MARKS = ("PRESENT", "PAID_LEAVE", "SICK")
FRIDAY_OT_HOURS_DEFAULT = Decimal("12")
# What a mark on a Friday is worth of the flat Friday pay. They sometimes work
# very little of a Friday, and half a day earns half (owner 2026-11-01).
FRIDAY_WORTH = {"PRESENT": Decimal("1"), "HALF_DAY": Decimal("0.5")}
# A rest day is part of the monthly entitlement and is normally paid even
# though nobody marks it — that is why the register shows a blank there. But a
# worker who was absent most of the week has not earned it: EMP-0078 was paid
# 8 days for 5 days of work in July because three unworked Fridays came free
# (owner 2026-08-13). Above this many ABSENT days in a week, the week's rest
# days are not paid.
REST_DAY_ABSENCE_LIMIT_DEFAULT = 3


def friday_ot_hours():
    """Hours of OT a worked Friday earns (company policy, owner 2026-08-12:
    a Friday pays 12 × the worker's OT rate — NOT an extra day of basic).
    Editable via the `friday_ot_hours` company parameter."""
    try:
        v = (CompanyParameter.objects.get(key="friday_ot_hours").value
             or "").strip()
        return Decimal(v) if v else FRIDAY_OT_HOURS_DEFAULT
    except (CompanyParameter.DoesNotExist, ArithmeticError, ValueError):
        return FRIDAY_OT_HOURS_DEFAULT


def rest_day_absence_limit():
    """Absences in a week above which that week's unworked rest days are not
    paid (owner 2026-08-13). Editable via the `rest_day_absence_limit`
    company parameter, like `friday_ot_hours`."""
    try:
        v = (CompanyParameter.objects.get(
            key="rest_day_absence_limit").value or "").strip()
        return int(v) if v else REST_DAY_ABSENCE_LIMIT_DEFAULT
    except (CompanyParameter.DoesNotExist, TypeError, ValueError):
        return REST_DAY_ABSENCE_LIMIT_DEFAULT


def q(v):
    return Decimal(v).quantize(TWO, rounding=ROUND_HALF_UP)


NET_ROUNDING_DEFAULT = 5


def net_rounding():
    """What a cash salary is rounded up to, in rufiyaa (owner 2026-10-03):
    nearly every site salary is paid in notes, and 4,532.26 cannot be counted
    out. Editable via the `payroll_round_to` company parameter; 0 turns it
    off."""
    try:
        v = (CompanyParameter.objects.get(
            key="payroll_round_to").value or "").strip()
        return max(int(v), 0) if v else NET_ROUNDING_DEFAULT
    except (CompanyParameter.DoesNotExist, TypeError, ValueError):
        return NET_ROUNDING_DEFAULT


def run_rounding(run):
    """The rounding a run takes when it is drawn up or refreshed: every
    rufiyaa run, settlements included — a demobilised man is handed a cash
    packet like anyone else, and 0.83 cannot be made up in notes (owner
    2026-11-14, PRL-SFR-005). USD is transferred to the cent."""
    if run.currency != "MVR":
        return 0
    return net_rounding()


def compute_line(line, fri_hours=None):
    """Derive the money for one PayrollLine from its stored inputs.

    A worked Friday pays `friday_ot_hours` × the worker's OT rate (company
    policy, owner 2026-08-12) — it no longer adds a day of basic. A Friday
    marked HALF_DAY counts 0.5, so half that (owner 2026-11-01). A worker
    with no OT rate therefore earns nothing extra for a Friday, which is the
    owner's explicit choice. OT hours recorded ON a Friday are excluded from
    `ot_hours` at prefill so the day can't be paid twice."""
    if line.excluded:
        # Paid off in cash when he left; the line stays for the record but
        # pays nothing (owner 2026-08-14).
        z = Decimal("0.00")
        return {"daily_rate": z, "earned_basic": z, "friday_pay": z,
                "ot_pay": z, "allowance": z, "gross": z, "deductions": z,
                "rounding": z, "net": z}
    wd = line.run.working_days or 1
    fri_h = friday_ot_hours() if fri_hours is None else Decimal(fri_hours)
    daily = Decimal(line.basic_pay) / Decimal(wd)
    earned_basic = q(daily * Decimal(line.days_worked))
    friday_pay = q(fri_h * Decimal(line.fridays_worked) * Decimal(line.ot_rate))
    ot_pay = q(Decimal(line.ot_hours) * Decimal(line.ot_rate))
    allowance = q(line.allowance)
    gross = q(earned_basic + friday_pay + ot_pay + allowance)
    deductions = q(Decimal(line.penalty) + Decimal(line.advance)
                   + Decimal(line.loan))
    net = q(gross - deductions)
    # Rounded UP to the run's multiple so the pay can be counted out in notes;
    # the few rufiyaa added are the company's, shown apart so the sheet still
    # adds up: gross − deductions + rounding = net.
    rounding = Decimal("0.00")
    step = line.run.round_to or 0
    if step and net > 0:
        # Decimal's // truncates toward zero, so it cannot do the ceiling.
        rounded = q((net / step).to_integral_value(rounding=ROUND_CEILING)
                    * step)
        rounding, net = rounded - net, rounded
    return {
        "daily_rate": q(daily), "earned_basic": earned_basic,
        "friday_pay": friday_pay, "ot_pay": ot_pay, "allowance": allowance,
        "gross": gross, "deductions": deductions, "rounding": rounding,
        "net": net,
    }


def month_days(year, month):
    return calendar.monthrange(year, month)[1]


_UNSET = object()


def settled_floor(employee_ids=None):
    """{employee_id: date} — the last working day of each man's latest LOCKED
    settlement. Everything up to that day was paid on the way out."""
    from .models import PayrollLine, PayrollRun

    rows = PayrollLine.objects.filter(
        run__kind=PayrollRun.Kind.SETTLEMENT, run__status="LOCKED",
        run__last_working_day__isnull=False)
    if employee_ids is not None:
        rows = rows.filter(employee_id__in=list(employee_ids))
    out = {}
    for emp_id, lwd in rows.values_list("employee_id",
                                        "run__last_working_day"):
        if emp_id not in out or lwd > out[emp_id]:
            out[emp_id] = lwd
    return out


def back_after_settlement(floors):
    """Of the settled men in `floors`, the ones taken on again afterwards.

    A settlement closes every allocation the man holds on his last working
    day, so one still open, or running past that day, was made after he was
    settled; so was a join date later than it. The marks alone do not count:
    a register that keeps marking men who have gone is what a late
    demobilisation produces, and the stated last day outranks it
    (owner 2026-08-30). A man who is back is another matter — he was paid to
    his last day and is owed the days he has worked since (HR 2026-12-12:
    EMP-0730, settled at SFR on the 12th of November, at AVM from the 25th,
    and on no November run at all)."""
    from .models import EmployeeSiteAllocation

    back = set()
    if not floors:
        return back
    for emp_id, to_date in EmployeeSiteAllocation.objects.filter(
            employee_id__in=list(floors)).values_list("employee_id",
                                                      "to_date"):
        if to_date is None or to_date > floors[emp_id]:
            back.add(emp_id)
    for emp_id, jd in Employee.objects.filter(
            id__in=list(floors), join_date__isnull=False).values_list(
            "id", "join_date"):
        if jd > floors[emp_id]:
            back.add(emp_id)
    return back


def window_inputs(employee_ids, site, year, month):
    """Everything paid_window needs for a whole run, in two queries.

    paid_window is right per worker and was called per worker: two queries
    each, so a 229-line site paid ~460 queries just to be told who had a
    payable day, and the salary sheet took seconds to open on a site link
    (owner 2026-09-02, SJR). Returns ({emp_id: [allocations]},
    {emp_id: (first_mark, last_mark)}) for paid_window to take instead of
    asking the database itself."""
    from .models import EmployeeSiteAllocation

    ids = list(employee_ids)
    end = date(year, month, month_days(year, month))
    allocs = {i: [] for i in ids}
    if site is not None:
        for a in EmployeeSiteAllocation.objects.filter(
                employee_id__in=ids, site=site, from_date__lte=end):
            allocs[a.employee_id].append(a)
    marks = Attendance.objects.filter(employee_id__in=ids, day__year=year,
                                      day__month=month)
    if site is not None:
        marks = marks.filter(site=site)
    spans = {r["employee_id"]: (r["first"], r["last"]) for r in
             marks.values("employee_id").annotate(first=Min("day"),
                                                   last=Max("day"))}
    return allocs, {i: spans.get(i, (None, None)) for i in ids}


def paid_window(employee, site, year, month, allocs=None, span=None,
                floor=_UNSET):
    """The days of `month` this worker is owed pay for AT THIS SITE.

    `allocs` and `span` are the precomputed inputs from window_inputs; left
    None, the function fetches its own (the per-worker path). `floor` is the
    man's entry in settled_floor, fetched here when it is not passed.

    Bounded by three things, because any of them can start or end mid-month:
      * the month itself,
      * the day they joined the company (`join_date`),
      * the stretch they were allocated to this site.

    Returns (start, end); end < start means they are owed nothing for the
    month — a worker allocated in August has no July window at all.

    Why the allocation matters as much as the join date: a worker who
    transfers on the 12th should be paid by their old site to the 11th and the
    new one from the 12th, and neither should pay a whole month (owner
    2026-08-13, after sites found full salaries paid to mid-month joiners).

    But the paperwork does not outrank the register. Those two dates are
    administrative: BVR's whole workforce carries `from_date` 2026-07-12, the
    day the site was loaded into the app, and Sahajalal carries a join date of
    1 August with 28 days of July attendance against his name. Clamping to
    them alone silently cut a third off an entire site's July pay. So a day
    the site actually marked this worker on is inside the window, whatever the
    dates say — and a genuine transfer still splits cleanly, because the
    register itself stops at the old site and starts at the new one
    (owner 2026-08-14).
    """
    from .models import EmployeeSiteAllocation

    start = date(year, month, 1)
    end = date(year, month, month_days(year, month))

    jd = employee.join_date
    if jd and jd > start:
        start = jd

    empty = False
    if site is not None:
        # the allocation to THIS site overlapping the month; if there are
        # several (transferred away and back), take the widest cover
        if allocs is None:
            allocs = EmployeeSiteAllocation.objects.filter(
                employee=employee, site=site, from_date__lte=end)
        allocs = [a for a in allocs
                  if a.to_date is None or a.to_date >= date(year, month, 1)]
        if not allocs:
            # An empty window — but fall through, never return here: the
            # register below is exactly what rescues a worker whose
            # allocation was filed a month late.
            start, end = end + timedelta(days=1), end
            empty = True
        else:
            a_start = min(a.from_date for a in allocs)
            a_ends = [a.to_date for a in allocs]
            a_end = end if any(e is None for e in a_ends) else max(a_ends)
            start = max(start, a_start)
            end = min(end, a_end)

    work_week = set(site.working_days) if site is not None else {6, 7, 1, 2, 3, 4}
    if span is None:
        marks = Attendance.objects.filter(employee=employee, day__year=year,
                                          day__month=month)
        if site is not None:
            marks = marks.filter(site=site)
        agg = marks.aggregate(first=Min("day"), last=Max("day"))
        span = (agg["first"], agg["last"])
    span = {"first": span[0], "last": span[1]}
    if span["first"]:
        if empty:
            # No allocation covers the month at all, so the register is the
            # ONLY evidence and it bounds the window. Stretching to the month
            # end instead would invent the rest of the month: Rakib Hosen's
            # duplicate record drew 7 days off the 2 marks a clerk left on it,
            # five of them unworked Fridays (owner 2026-08-15).
            #
            # But it cannot bound at a REST day, because nobody ever marks
            # one. MD TAQIR AHAMMED worked every day of July and was paid 30,
            # purely because the 31st was a Friday and so the last mark was
            # the 30th. Walk past the trailing rest days.
            start, end = span["first"], span["last"]
            month_end = date(year, month, month_days(year, month))
            while (end < month_end
                   and (end + timedelta(days=1)).isoweekday() not in work_week):
                end += timedelta(days=1)
        else:
            # min/max, not "or": a late-filed allocation must not cut off days
            # the site plainly marked.
            start = min(start, span["first"])
            end = max(end, span["last"])

    # ...but never back past the join date. Allocation dates are bulk-entered
    # and unreliable, so the register outranks them; the join date is HR's own
    # record and the owner is explicit that nothing before it counts. Marks
    # that fall before it — Hossain sharif picked up 1 and 2 July while a
    # clerk was fixing another man's row, two months before he joined — pay
    # nothing, and the run flags the contradiction so somebody settles which
    # of the two is wrong (owner 2026-08-15).
    if jd and start < jd:
        start = jd
    # ...and never back into days a final settlement has paid. A man settled
    # on the 12th and at work again from the 25th is owed the month from the
    # 13th on, by the ordinary rules; without this his whole month would be
    # counted again, the settled days with it. Only the month the settlement
    # ended in: the months before it stay as they were.
    if floor is _UNSET:
        floor = settled_floor([employee.id]).get(employee.id)
    m_start = date(year, month, 1)
    m_end = date(year, month, month_days(year, month))
    if floor and m_start <= floor <= m_end and start <= floor:
        start = floor + timedelta(days=1)
    return start, end


def pay_site_map(year, month, employee_ids=None):
    """Which site pays each worker for the month: the one he is on at the
    end of it (owner 2026-10-06).

    A man transferred mid-month was on two runs, paid by each for its own
    days — two payslips he could not follow, and recoveries charged twice.
    Now the LAST allocation of the month decides: a transfer on the 12th
    puts his whole month on the new site's run; a man who left the company
    mid-month stays with the site he left from. A man with no allocation in
    the month at all but marked in a register belongs to the site that
    marked him last. Returns {employee_id: site_id}.
    """
    from .models import EmployeeSiteAllocation

    m_start = date(year, month, 1)
    m_end = date(year, month, month_days(year, month))
    allocs = (EmployeeSiteAllocation.objects
              .filter(from_date__lte=m_end)
              .filter(Q(to_date__isnull=True) | Q(to_date__gte=m_start))
              .order_by("employee_id", "from_date", "id"))
    if employee_ids is not None:
        allocs = allocs.filter(employee_id__in=employee_ids)
    out, open_sites, until = {}, {}, {}
    for a in allocs:                      # ordered: the last one wins
        out[a.employee_id] = a.site_id
        if a.to_date is None:
            open_sites.setdefault(a.employee_id, set()).add(a.site_id)
            until[a.employee_id] = None   # still on one: the paperwork holds
        elif a.employee_id not in until:
            until[a.employee_id] = a.to_date
        elif (until[a.employee_id] is not None
              and a.to_date > until[a.employee_id]):
            until[a.employee_id] = a.to_date
    marks = Attendance.objects.filter(day__year=year, day__month=month)
    if employee_ids is not None:
        marks = marks.filter(employee_id__in=employee_ids)
    last_mark = {}
    for r in marks.order_by("employee_id", "day", "id").values(
            "employee_id", "site_id", "day"):
        last_mark[r["employee_id"]] = (r["site_id"], r["day"])
    for emp_id, (site_id, day) in last_mark.items():
        if emp_id not in out:
            out[emp_id] = site_id         # no allocation at all: the register
        elif (len(open_sites.get(emp_id, ())) > 1
              and site_id in open_sites[emp_id]):
            # Two allocations left open — hired twice, never tidied (EMP-0316:
            # added at SFR, added again at RCM, every mark at SFR). The
            # paperwork cannot decide; the register can.
            out[emp_id] = site_id
        elif (until.get(emp_id) is not None and day > until[emp_id]
              and site_id != out[emp_id]):
            # Every allocation he held in the month had closed, and another
            # site marked him after that: he ended the month there, whatever
            # date his new allocation carries. A man taken on again at AVM
            # on the 25th had his allocation dated the 1st of the next
            # month, the day the Director approved it, and so belonged to
            # the site he had left on the 12th (HR 2026-12-12).
            out[emp_id] = site_id
    return out


def month_sites(employee, year, month):
    """Every site the man was allocated to, or marked at, in the month —
    the places his days come from."""
    from .models import EmployeeSiteAllocation, Site

    m_start = date(year, month, 1)
    m_end = date(year, month, month_days(year, month))
    ids = set(EmployeeSiteAllocation.objects.filter(
        employee=employee, from_date__lte=m_end).filter(
        Q(to_date__isnull=True) | Q(to_date__gte=m_start))
        .values_list("site_id", flat=True))
    ids |= set(Attendance.objects.filter(
        employee=employee, day__year=year, day__month=month)
        .values_list("site_id", flat=True))
    return list(Site.objects.filter(id__in=ids).order_by("id"))


def month_prefill(employee, site, year, month, working_days, cap=None):
    """The man's month on the run of his pay site: his days, overtime and
    rest days from EVERY site he worked at, plus the split by site for the
    cost.

    Returns (days, ot, fridays, rest_paid, split). A man who worked at one
    site only comes out exactly as before, split empty. One who worked at
    two is counted in ONE pass over the whole register — the way the
    combined run always counted — not site by site, because the sites'
    windows overlap at the rest days around the move and each would pay
    them. The split is then read off the marks: days in proportion to the
    days each site marked, overtime and Fridays to the site they were
    worked at."""
    sites = month_sites(employee, year, month)
    if len(sites) <= 1:
        days, ot, fridays, rest = _attendance_prefill(
            employee, site, year, month, working_days, cap=cap)
        return days, ot, fridays, rest, []
    days, ot, fridays, rest = _attendance_prefill(
        employee, site, year, month, working_days, cap=cap, all_sites=True)
    start, last = month_window(employee, site, year, month)
    if cap is not None and cap < last:
        last = cap
    week = set((site or sites[0]).working_days)
    ot_by, fri_by = {}, {}
    for a in Attendance.objects.filter(employee=employee, day__gte=start,
                                       day__lte=last):
        if a.remark in FRIDAY_WORTH and a.day.isoweekday() not in week:
            fri_by[a.site_id] = (fri_by.get(a.site_id, Decimal("0"))
                                 + FRIDAY_WORTH[a.remark])
            continue
        ot_by[a.site_id] = ot_by.get(a.site_id, Decimal("0")) + (
            a.ot_approved or 0)
    # The days: each site's own count by its own rules, scaled so they add
    # up to the one-pass total. A clean transfer gives exactly 11 + 20; the
    # overlap at a move (both sites' windows reaching the same rest days)
    # is shared out in proportion rather than paid twice.
    weights = {}
    for s in sites:
        d, _o, _f, _r = _attendance_prefill(employee, s, year, month,
                                            working_days, cap=cap)
        weights[s.id] = d
    total_w = sum(weights.values(), Decimal("0"))
    split, placed = [], Decimal("0")
    for s in sites:
        share = (q(days * weights[s.id] / total_w) if total_w
                 else Decimal("0"))
        if s is sites[-1] and total_w:
            share = days - placed            # the rounding lands on the last
        placed += share
        part = {"site": s.id, "days": f"{share.normalize():f}",
                "ot_hours": f"{ot_by.get(s.id, Decimal('0')).normalize():f}",
                "fridays": float(fri_by.get(s.id, 0))}
        if share or ot_by.get(s.id) or fri_by.get(s.id):
            split.append(part)
    return days, ot, fridays, rest, split


def month_window(employee, site, year, month):
    """(start, end) of the man's payable days in the month, across every
    site — end < start means none. The run's "is he owed anything" test."""
    floor = settled_floor([employee.id]).get(employee.id)
    starts, ends = [], []
    for s in month_sites(employee, year, month) or [site]:
        a, b = paid_window(employee, s, year, month, floor=floor)
        if a <= b:
            starts.append(a)
            ends.append(b)
    if not starts:
        return paid_window(employee, site, year, month, floor=floor)
    return min(starts), max(ends)


def eligible_workers(site, currency, year, month):
    """Who belongs on a run for this site/currency/month.

    Membership is decided by the month, not by today. The old rule — everyone
    *currently* allocated to the site — put an August joiner on the July run
    and, worse, dropped anyone who left mid-month, who would then have been
    paid nothing for days they had actually worked (owner 2026-08-13).

    generate_run and refresh_run must agree on this, so it lives here rather
    than in both: they had already drifted once.
    """
    from django.db.models import Q

    from .models import EmployeeSiteAllocation

    m_start = date(year, month, 1)
    m_end = date(year, month, month_days(year, month))
    # Anyone the site marked during the month worked there, whatever the
    # allocation and join dates claim (owner 2026-08-14) — see paid_window.
    marks = Attendance.objects.filter(day__year=year, day__month=month)
    if site is not None:
        marks = marks.filter(site=site)
    marked_ids = set(marks.values_list("employee_id", flat=True))
    if site is not None:
        allocs = EmployeeSiteAllocation.objects.filter(
            site=site, from_date__lte=m_end).filter(
            Q(to_date__isnull=True) | Q(to_date__gte=m_start))
        # The site he is on at the END of the month pays the whole of it
        # (owner 2026-10-06): a man allocated here but moved on belongs to
        # the other site's run, with his days from here carried over.
        pay_site = pay_site_map(year, month)
        emp_ids = {e for e in
                   (set(allocs.values_list("employee_id", flat=True))
                    | marked_ids)
                   if pay_site.get(e) == site.id}
        # A leaver gets deactivated, so is_active alone would lose them. Keep
        # them when their allocation closed during/after the month; still
        # exclude the long-gone whose allocation was never tidied up.
        left_ids = allocs.filter(to_date__gte=m_start).values_list(
            "employee_id", flat=True)
        # A USD man's overtime is rufiyaa and is paid here, with the crew he
        # worked beside — so he joins his site's run even though his salary is
        # on the combined USD one (owner 2026-09-05). Only when he actually
        # worked overtime this month: a USD man with none has nothing to pay
        # here and belongs wholly to the USD sheet, which is the rule that
        # took EMP-0600 off SJR's rufiyaa run in the first place
        # (owner 2026-09-02). A subquery, so this stays one statement.
        usd_ot_ids = Attendance.objects.filter(
            employee_id__in=emp_ids, day__year=year, day__month=month,
            ot_approved__gt=0, employee__currency="USD").values_list(
            "employee_id", flat=True)
        qs = Employee.objects.payroll_eligible().filter(id__in=emp_ids).filter(
            Q(currency=currency) | Q(id__in=usd_ot_ids)).filter(
            Q(is_active=True) | Q(id__in=left_ids))
    elif currency == "USD":                 # combined USD run
        # full-USD workers + split-pay workers (their USD basic only). A man
        # who left during the month is kept, or his part-month would vanish
        # with his active flag.
        qs = Employee.objects.payroll_eligible().filter(
            Q(is_active=True) | Q(left_on__gte=m_start)).filter(
            Q(currency="USD")
            | Q(usd_basic_pay__gt=0, employment_type="PERMANENT"))
    else:
        qs = Employee.objects.payroll_eligible().filter(
            is_active=True, currency=currency)
    # Nobody is paid for a month they had not joined yet — unless the site
    # marked them in it, which outranks a join date that says otherwise. The
    # USD run never consults the register, so there the join date is the whole
    # of it.
    joined = Q(join_date__isnull=True) | Q(join_date__lte=m_end)
    qs = qs.filter(joined if currency == "USD" else
                   (joined | Q(id__in=marked_ids)))
    # ...and nobody is paid twice. A worker settled in full on the way out is
    # off every monthly run for the periods that settlement covered. This used
    # to be a flag somebody had to remember to tick, and the once it was
    # forgotten BVR's July run paid three men a second time (owner
    # 2026-08-14). A locked settlement's last working day cannot be forgotten.
    #
    # Unless he came back. A man settled part-way through the month and taken
    # on again in it was paid to his last working day and no further, and the
    # month's run is the only place the days since can be paid: men settled
    # in November 2026 and at work again before it ended were on no run for
    # those days (HR 2026-12-12). He returns to the run, and
    # paid_window starts him the day after the settlement. The USD run does
    # not read the register, so there the settlement still closes the month.
    settled = {e: d for e, d in settled_floor().items() if d >= m_start}
    if site is not None:
        back = back_after_settlement(
            {e: d for e, d in settled.items() if d < m_end})
        settled = {e: d for e, d in settled.items() if e not in back}
    return qs.exclude(id__in=list(settled))


def _attendance_prefill(employee, site, year, month, working_days,
                        cap=None, all_sites=False):
    """Days worked (expected − absences), approved OT hours, and Fridays
    (rest days) worked for a worker in a month, from attendance. A rest day is
    any weekday not in the site's working week; being PRESENT on one is the
    7th-day work paid as an extra day.

    A worker is only expected — and paid — inside `paid_window`: days outside
    it are neither worked nor counted absent. The daily rate divisor stays the
    full month (run.working_days), so a part-month worker is paid pro-rata,
    not penalised."""
    from .models import Site

    qs = Attendance.objects.filter(employee=employee, day__year=year,
                                   day__month=month)
    if site is not None and not all_sites:
        qs = qs.filter(site=site)
    site_obj = site
    if site_obj is None:  # combined run — use the worker's current site
        sid = employee.current_site_id()
        site_obj = Site.objects.filter(pk=sid).first() if sid else None
    work_week = set(site_obj.working_days) if site_obj else {6, 7, 1, 2, 3, 4}

    start, last = (month_window(employee, site, year, month) if all_sites
                   else paid_window(employee, site, year, month))
    # A final settlement caps the window at the man's last working day. It is
    # the one place a stated date outranks the register, because a register
    # that keeps marking men after they have gone is exactly what a late
    # demobilisation produces (owner 2026-08-30). Passed in rather than
    # forked: these rules carry a year of corrections about rest days, half
    # days and absent weeks, and a second copy would drift from them.
    if cap is not None and cap < last:
        last = cap

    fridays = Decimal("0")
    ot = Decimal("0")
    marked = {}                      # day -> remark; the day loop below reads
                                     # this, so a blank day stays blank
    absent_by_week = {}              # ISO (year, week) -> genuine absences
    for a in qs:
        if a.day < start or a.day > last:
            continue      # outside the paid window — a stray row from before
                          # they joined, or after they left this site
        marked[a.day] = a.remark
        if a.remark == "ABSENT":
            # Only a genuine absence counts towards forfeiting the rest day —
            # someone on sanctioned leave or off sick should not lose their
            # Friday on top of the day itself (owner 2026-08-13).
            wk = a.day.isocalendar()[:2]
            absent_by_week[wk] = absent_by_week.get(wk, 0) + 1
        is_friday = a.day.isoweekday() not in work_week
        if is_friday and a.remark in FRIDAY_WORTH:
            fridays += FRIDAY_WORTH[a.remark]
            continue        # the flat Friday OT covers the whole day (owner
                            # 2026-08-12) — never add its hours again
        ot += a.ot_approved or 0

    # Day by day, because "the whole window minus the days marked absent"
    # pays for days nobody ever recorded. Three BVR workers with two marks
    # each were being paid 31 days, and two more with thirteen marks were paid
    # thirty (owner 2026-08-14).
    #
    #   working day — paid only if the register says they worked it; a half
    #                 day is half a day, as it already is in the cost ledger
    #                 (staff_cost._day_weight), though payroll had been
    #                 paying it in full;
    #   rest day    — paid as part of the monthly entitlement whether worked
    #                 or not, unless it was itself an absence or the week was
    #                 mostly absence (owner 2026-08-13: EMP-0078 drew 8 days'
    #                 pay for 5 days of work on three free Fridays).
    #
    # Where a site keeps a complete register this lands on exactly the old
    # figure — SSL's 28 lines did not move by a single day.
    # Nothing recorded at all is missing data, not a month of work: two BVR
    # men drew MVR 16,500 between them on an empty register. Not even the rest
    # days are owed, since nothing says they were here (owner 2026-08-14).
    if not marked:
        return Decimal(0), Decimal("0"), 0, 0

    # A week the register itself says he earned nothing in — every working
    # day of it marked absent or leave-without-pay — owes him no rest day
    # either. SSL had five men transferred to Vakkaru but never taken off the
    # SSL roster; the PM marked their whole month leave-no-pay, not one day
    # ABSENT, so the absence rule above never fired and a site the men had
    # left paid them four Fridays each (owner 2026-09-03: "they are marked L
    # throughout in SSL.. yet 4 fridays are counted").
    #
    # Marked unpaid is the whole of it. A blank week is missing data, and the
    # owner's rule there is the opposite one — the rest days stand, because
    # nothing says he was away (2026-08-14) — so a week is only forfeited on
    # the strength of marks somebody actually made. Nor is this the
    # sanctioned-leave rule in reverse (2026-08-13): a man who works his week
    # and takes four days off keeps his Friday exactly as before. What he
    # cannot do is draw a rest day from a week he was not here for at all.
    # Counted in its own pass, because a Friday's ISO week runs on past it to
    # the Saturday and Sunday.
    week_working, week_unpaid = {}, {}
    day = start
    while day <= last:
        if day.isoweekday() in work_week:
            wk = day.isocalendar()[:2]
            week_working[wk] = week_working.get(wk, 0) + 1
            if marked.get(day) in ABSENT_MARKS:
                week_unpaid[wk] = week_unpaid.get(wk, 0) + 1
        day += timedelta(days=1)

    def earned_nothing(wk):
        worked = week_working.get(wk, 0)
        return bool(worked) and week_unpaid.get(wk, 0) == worked

    limit = rest_day_absence_limit()
    days = Decimal(0)
    rest_paid = 0            # unworked rest days the PM may still strike
    day = start
    while day <= last:
        mark = marked.get(day)
        if day.isoweekday() not in work_week:
            if mark == "PRESENT":
                days += 1        # he turned up on his rest day; it is his
                                 # however the rest of the week went
            elif (mark not in ABSENT_MARKS
                    and not earned_nothing(day.isocalendar()[:2])
                    and absent_by_week.get(day.isocalendar()[:2], 0) <= limit):
                days += 1
                if mark is None:
                    rest_paid += 1
        elif mark in PAID_MARKS:
            days += 1            # worked, or away on PAID leave
        elif mark == "HALF_DAY":
            days += Decimal("0.5")
        day += timedelta(days=1)

    return days, ot, fridays, rest_paid


def marked_but_unpayable(site, currency, year, month):
    """Workers the register names for this month who have no payable day.

    A man who joined in August has no business on a July run even at zero
    (owner 2026-08-15) — but he is only ever there because something is wrong,
    so he is reported instead of dropped in silence. That is the whole lesson
    of this month: Sahajalal's 28 days of July went unnoticed precisely
    because a worker could disappear off a run without a word.

    Returns [{"emp_no", "full_name", "marked", "join_date"}].
    """
    from django.db.models import Count

    workers = list(eligible_workers(site, currency, year, month))
    allocs, spans = window_inputs([w.id for w in workers], site, year, month)
    floors = settled_floor([w.id for w in workers])
    marks = Attendance.objects.filter(
        employee_id__in=[w.id for w in workers], day__year=year,
        day__month=month)
    if site is not None:
        marks = marks.filter(site=site)
    counts = dict(marks.values_list("employee_id").annotate(
        n=Count("id")).values_list("employee_id", "n"))
    out = []
    for e in workers:
        w_start, w_end = paid_window(e, site, year, month,
                                     allocs=allocs[e.id], span=spans[e.id],
                                     floor=floors.get(e.id))
        if w_start <= w_end:
            continue
        n = counts.get(e.id, 0)
        if n:
            out.append({"emp_no": e.emp_no, "full_name": e.full_name,
                        "marked": n,
                        "join_date": e.join_date.isoformat()
                        if e.join_date else None})
    return out


def register_summary(run):
    """Per worker on `run`, what the attendance register actually holds for
    the month: {employee_id: {"marked": n, "present": n, "absent": n}}.

    The BVR run paid two men a full month each with no attendance row at all,
    and cut eleven days off everyone else, and nothing on the screen showed
    either. Days paid is a computed number; this is the evidence behind it, so
    a PM can see the two disagree (owner 2026-08-14). One query for the run.
    """
    from django.db.models import Count, Q

    qs = Attendance.objects.filter(
        employee_id__in=run.lines.values_list("employee_id", flat=True),
        day__year=run.year, day__month=run.month)
    if run.site_id:
        # a man paid his whole month here after a transfer was marked at
        # both sites, and both registers are the evidence behind his days
        moved = [ln.employee_id for ln in run.lines.all() if ln.site_split]
        qs = qs.filter(Q(site_id=run.site_id) | Q(employee_id__in=moved))
    rows = qs.values("employee_id").annotate(
        marked=Count("id"),
        present=Count("id", filter=Q(remark="PRESENT")),
        absent=Count("id", filter=Q(remark__in=ABSENT_MARKS)),
        first=Min("day"))
    joined = dict(Employee.objects.filter(
        id__in=run.lines.values_list("employee_id", flat=True)).values_list(
        "id", "join_date"))
    out = {}
    for r in rows:
        jd = joined.get(r["employee_id"])
        # The register and the join date can flatly contradict each other, and
        # neither is reliably right: Sahajalal is down as joining 1 August
        # with 28 days of July behind him, while Hossain sharif joined on the
        # 5th of August and has two July days marked against him. One is a bad
        # join date, the other a bad mark. The engine pays what the register
        # says and says so here, rather than quietly picking a winner — HR
        # fixes the date or the site fixes the mark (owner 2026-08-14).
        out[r["employee_id"]] = {
            "marked": r["marked"], "present": r["present"],
            "absent": r["absent"],
            "joined_after": (jd.isoformat()
                             if jd and r["first"] and jd > r["first"] else None),
        }
    return out


def deductions_on_run(employee, run, usd=False):
    """The month's advance and loan for a worker, on THIS run — or nothing,
    when another run of the same month already carries them.

    A man transferred mid-month is on two site runs, each paid for its own
    days; each asked for his deductions on its own and he was charged the
    advance twice (HR, 2026-10-06). The month's recovery is one amount: the
    first run drawn up takes it, and a run drawn up or refreshed after that
    sees it there and takes none. Refreshing the run that should not carry
    it clears it, because the other run still holds it. An excluded line
    (settled on the way out) does not count as holding it.
    """
    from .models import PayrollLine
    zero = {"advance": Decimal("0"), "loan": Decimal("0")}
    elsewhere = (PayrollLine.objects
                 .filter(employee=employee, run__year=run.year,
                         run__month=run.month, excluded=False)
                 .filter(Q(advance__gt=0) | Q(loan__gt=0))
                 .exclude(run=run))
    if elsewhere.exists():
        return zero
    return deductions_for(employee, run.year, run.month,
                          "USD" if usd else "MVR")


def _usd_deductions(employee, year, month):
    """A USD line's advance and loan, in dollars."""
    return deductions_for(employee, year, month, "USD")


def usd_paid_days(employee, year, month):
    """Days of the month a USD worker is owed — from his dates, not a register.

    USD staff are salaried: engineers, PMs, office staff. They have no site
    register to count and their pay does not move with days marked, so the
    month is theirs unless they joined into it or left out of it, when it is
    apportioned across the calendar days at each end (owner 2026-09-05: "no
    attendance needed for their payroll to run. pay to be calculated based on
    joined date"). Returning calendar days against a run whose working_days is
    the length of the month makes a whole month exactly one salary.
    """
    start = date(year, month, 1)
    end = date(year, month, month_days(year, month))
    if employee.join_date and employee.join_date > start:
        start = employee.join_date
    if employee.left_on and employee.left_on < end:
        end = employee.left_on
    if start > end:
        return Decimal("0")
    return Decimal((end - start).days + 1)


def usd_ot_on_mvr(emp, currency):
    """A USD-salaried worker whose overtime belongs on this rufiyaa run.

    His salary is USD and runs on the combined sheet; the overtime he works
    beside the rufiyaa crew is earned and paid in rufiyaa, on his own site's
    run, at his category's MVR rate (owner 2026-09-05). Entitlement is the
    ordinary one — the category rate and the per-worker override — so a
    manager on a category with no MVR rate is simply not entitled.
    """
    return bool(currency != "USD" and (emp.currency or "MVR") == "USD"
                and not is_split_pay(emp) and emp.ot_rate("MVR") > 0)


def is_split_pay(emp):
    """A worker paid their attendance-based basic in USD, everything else MVR
    with their site team. Permanent staff only (owner 2026-08-06)."""
    return bool(emp.usd_basic_pay and emp.usd_basic_pay > 0
                and emp.employment_type == "PERMANENT")


def issue_run_ref(run):
    """PRL-<site>-NNN for a site run, PRL-USD-NNN for the combined USD run —
    gap-free from the document counter, inside the creating transaction."""
    from .numbering import next_ref
    ref = next_ref("PRL", run.site if run.site_id else None)
    if not run.site_id:
        ref = ref.replace("PRL-", "PRL-USD-", 1)
    run.ref = ref
    run.save(update_fields=["ref"])
    return ref


def generate_run(*, site, currency, year, month, working_days, actor):
    """Create a draft run and a prefilled line per eligible worker. MVR runs are
    scoped to one site; the USD run spans all sites (site=None). Split-pay
    workers (basic in USD) appear in BOTH: a basic-only line on the combined USD
    run and a no-basic line (OT/allowances/deductions) on their site MVR run."""
    from django.db import transaction

    from .models import PayrollLine, PayrollRun

    with transaction.atomic():
        run = PayrollRun.objects.create(
            site=site, currency=currency, year=year, month=month,
            working_days=working_days, created_by=actor)
        run.round_to = run_rounding(run)
        run.save(update_fields=["round_to"])
        issue_run_ref(run)
        workers = list(eligible_workers(site, currency, year, month)
                       .select_related("job_category").order_by("emp_no"))
        allocs, spans = window_inputs([w.id for w in workers], site, year,
                                      month)
        floors = settled_floor([w.id for w in workers])
        for emp in workers:
            if site is not None:
                # his whole month, wherever in it he worked
                w_start, w_end = month_window(emp, site, year, month)
            else:
                w_start, w_end = paid_window(emp, site, year, month,
                                             allocs=allocs[emp.id],
                                             span=spans[emp.id],
                                             floor=floors.get(emp.id))
            if w_start > w_end:
                continue        # no payable day in this month at this site.
                                # If the register names him anyway the run
                                # says so — see marked_but_unpayable.
            split = is_split_pay(emp)
            if (currency != "USD" and (emp.currency or "MVR") == "USD"
                    and not split and not usd_ot_on_mvr(emp, currency)):
                continue        # his pay is all on the USD sheet
            site_split = []
            if currency == "USD":
                days, ot, fridays = (usd_paid_days(emp, year, month),
                                     Decimal("0"), 0)
            else:
                days, ot, fridays, _rest, site_split = month_prefill(
                    emp, site, year, month, working_days)
            # a site run's line belongs to the site that pays it — not to
            # wherever the man happens to be on the day it is drawn up
            line_site = site.id if site is not None else emp.current_site_id()
            if currency == "USD" and split:
                # basic-only, in USD — the rest of his pay is on his site run
                PayrollLine.objects.create(
                    run=run, employee=emp, site_id=line_site, site_split=site_split,
                    basic_pay=emp.usd_basic_pay, ot_rate=Decimal("0"),
                    days_worked=days, ot_hours=Decimal("0"), fridays_worked=0)
            elif currency == "USD":
                # A full-USD salary. Rufiyaa advances and loans are recovered
                # here at the company rate, because he has no rufiyaa line to
                # recover them from unless he happens to work overtime (owner
                # 2026-09-05).
                ded = deductions_on_run(emp, run, usd=True)
                PayrollLine.objects.create(
                    run=run, employee=emp, site_id=line_site, site_split=site_split,
                    basic_pay=emp.basic_pay or 0, ot_rate=Decimal("0"),
                    days_worked=days, ot_hours=Decimal("0"), fridays_worked=0,
                    advance=ded["advance"], loan=ded["loan"])
            elif usd_ot_on_mvr(emp, currency):
                # His overtime only — earned beside the rufiyaa crew and paid
                # with them. No basic: that is on the USD sheet. Deductions
                # are recovered there too, so none here.
                PayrollLine.objects.create(
                    run=run, employee=emp, site_id=line_site, site_split=site_split,
                    basic_pay=Decimal("0"), ot_rate=emp.ot_rate(currency),
                    days_worked=Decimal("0"), ot_hours=ot,
                    fridays_worked=fridays)
            elif currency != "USD" and split:
                # site MVR line: no basic (paid in USD); OT (incl. rest-day
                # hours) + allowances + deductions stay MVR
                ded = deductions_on_run(emp, run)
                PayrollLine.objects.create(
                    run=run, employee=emp, site_id=line_site, site_split=site_split,
                    basic_pay=Decimal("0"), ot_rate=emp.ot_rate(currency),
                    days_worked=days, ot_hours=ot, fridays_worked=0,
                    advance=ded["advance"], loan=ded["loan"])
            else:
                ded = deductions_on_run(emp, run)
                PayrollLine.objects.create(
                    run=run, employee=emp, site_id=line_site, site_split=site_split,
                    basic_pay=emp.basic_pay or 0, ot_rate=emp.ot_rate(currency),
                    days_worked=days, ot_hours=ot, fridays_worked=fridays,
                    advance=ded["advance"], loan=ded["loan"])
        from .fines import apply_fines
        apply_fines(run)                # approved fines → penalty
    return run


def attendance_locked(site, year, month):
    """True if the site's attendance is locked for the month — the gate for
    running that site's payroll on its own (owner 2026-08-05)."""
    from .models import TimesheetMonth
    return TimesheetMonth.objects.filter(
        site=site, year=year, month=month, status="LOCKED").exists()


def unlocked_sites(year, month, currency=None):
    """Active, staffed sites whose attendance is NOT locked for the month.
    A site-wise MVR run is gated only on its own site; the combined USD run is
    gated on every USD-staffed site (pass currency="USD")."""
    from django.db.models import Q

    from .models import EmployeeSiteAllocation, Site, TimesheetMonth

    # Only direct workers gate payroll — a site staffed solely by subcontract
    # workers has no payroll and must not block the run.
    staffed_q = EmployeeSiteAllocation.objects.filter(
        to_date__isnull=True, employee__is_active=True,
        employee__engagement_type="DIRECT")
    if currency == "USD":
        # the USD run also carries split-pay workers' basic, so their sites
        # must be locked too (split pay is permanent-only).
        staffed_q = staffed_q.filter(
            Q(employee__currency="USD")
            | Q(employee__usd_basic_pay__gt=0,
                employee__employment_type="PERMANENT"))
    elif currency:
        staffed_q = staffed_q.filter(employee__currency=currency)
    staffed = set(staffed_q.values_list("site_id", flat=True))
    out = []
    for site in Site.objects.filter(status=Site.Status.ACTIVE,
                                    id__in=staffed).order_by("code"):
        if not TimesheetMonth.objects.filter(site=site, year=year, month=month,
                                             status="LOCKED").exists():
            out.append(site.code)
    return out


def generate_month(year, month, actor):
    """Generate the month's payroll: one all-sites MVR run and one all-sites USD
    run, each grouped site-wise on its report. Hard-gated — every active,
    staffed site must have locked attendance first; otherwise nothing is
    generated and the unlocked sites are returned."""
    from .models import Employee, PayrollRun

    pending = unlocked_sites(year, month)
    if pending:
        return {"blocked": True, "unlocked": pending,
                "created": [], "skipped": []}

    working_days = month_days(year, month)
    created, skipped = [], []
    for currency in ("MVR", "USD"):
        if not Employee.objects.payroll_eligible().filter(
                is_active=True, currency=currency).exists():
            continue
        label = f"{currency} — all sites"
        if PayrollRun.objects.filter(site__isnull=True, currency=currency,
                                     year=year, month=month).exists():
            skipped.append({"site": label, "reason": "already generated"})
            continue
        run = generate_run(site=None, currency=currency, year=year,
                           month=month, working_days=working_days, actor=actor)
        created.append({"site": label, "currency": currency, "run_id": run.id})
    return {"blocked": False, "unlocked": [], "created": created,
            "skipped": skipped, "working_days": working_days}


def _run_pm_ids(run):
    """Current PMs of the run's site (co-PMs share the duty). Empty for the
    site-less combined USD run — it goes straight to the PD."""
    if run.site_id is None:
        return set()
    return {u.id for u in run.site.current_pms()}


def can_act(run, user, action):
    """Whether `user` may perform `action` on `run` right now."""
    role = user.role
    st = run.status
    if action == "submit":
        return role in ("HO_HR", "FINANCE", "ADMIN", "PA") and st in (
            "DRAFT", "RETURNED")
    if action == "verify":                      # the site PM
        return st == "PM_REVIEW" and (
            role == "ADMIN" or user.id in _run_pm_ids(run))
    if action == "approve":                     # the PD
        return st == "PD_REVIEW" and role in ("DIRECTOR", "ADMIN")
    if action == "return":
        return st in ("PM_REVIEW", "PD_REVIEW") and (
            role in ("DIRECTOR", "ADMIN") or user.id in _run_pm_ids(run))
    if action == "reopen":
        return st == "LOCKED" and role in ("HO_HR", "FINANCE", "ADMIN")
    return False


def set_run_status(run, action, actor, reason=""):
    """Move a run through the verification chain (owner 2026-08-12).
    Returns (run, error).

    Approving also raises the payroll PYR and locks the run, in one
    transaction: a run left approved with no payment behind it is the gap this
    was built to close, so a failure anywhere takes the approval with it.
    """
    from django.db import transaction
    from django.utils import timezone

    from .models import PayrollRun
    if run.status == "LOCKED":
        return None, "This run is locked."
    if not can_act(run, actor, action):
        return None, {
            "submit": "Only HR / Finance submits a run for verification.",
            "verify": "Only this site's PM verifies the run.",
            "approve": "Only the Director approves the run.",
            "return": "Only the site PM or the Director returns a run.",
            "lock": "The run must be approved before it can be locked.",
        }.get(action, "Not permitted.")
    if action == "return" and not (reason or "").strip():
        return None, "Give the reason you're returning it."

    if action == "submit":
        target = "PD_REVIEW" if run.site_id is None else "PM_REVIEW"
        run.submitted_by, run.submitted_at = actor, timezone.now()
        run.return_reason = ""
    elif action == "verify":
        target = "PD_REVIEW"
        run.verified_by, run.verified_at = actor, timezone.now()
    elif action == "approve":
        target = "APPROVED"
        run.approved_by, run.approved_at = actor, timezone.now()
    else:                                        # return
        target = "RETURNED"
        run.return_reason = reason.strip()
        run.verified_by = run.verified_at = None
        run.approved_by = run.approved_at = None
    if target not in PayrollRun.FLOW.get(run.status, set()):
        return None, f"Cannot move a {run.status} run to {target}."
    run.status = target
    with transaction.atomic():
        run.save()
    audit("payroll_run", run.id, f"PAYROLL_RUN_{action.upper()}", actor=actor,
          to_state=target, detail={"period": f"{run.year}-{run.month:02d}",
                                   "site": run.site.code if run.site_id
                                   else "ALL", "reason": reason})
    _notify_run(run, action, actor)

    if action == "approve":
        # The Director's approval is the end of the decision-making, so the
        # run stops being editable there and the money starts moving. Locking
        # used to be a button somebody had to remember to press, which left
        # approved runs sitting unposted and unpaid (owner 2026-08-15).
        #
        # A run with nothing payable on it still locks — it has a cost to post
        # of zero and simply needs no payment raising.
        net = sum((compute_line(l)["net"] for l in run.lines.all()),
                  Decimal("0"))
        try:
            with transaction.atomic():
                if net > 0:
                    _, err = raise_payroll_pyr(run, actor)
                    if err:
                        raise ValueError(err)
                    # A USD salary is transferred to the person's own account,
                    # so the run is paid per head rather than as one lump.
                    if run.currency == "USD":
                        _, err = raise_salary_payables(run, actor)
                        if err:
                            raise ValueError(err)
                lock_run(run, actor)
        except ValueError as exc:
            run.status, run.approved_by, run.approved_at = (
                "PD_REVIEW", None, None)
            run.save(update_fields=["status", "approved_by", "approved_at"])
            return None, str(exc)
        run.refresh_from_db()
    return run, None


def discard_run(run, actor):
    """Throw away a run that is still HR's: a settlement generated for the
    wrong batch, a month run raised by mistake. Nothing has been posted or
    paid from a draft, so there is nothing to reverse; the lines go with it
    and a fine on one of them is released back to the man (owner
    2026-11-12 — PRL-SFR-005 could not be undone by anyone)."""
    from django.db import transaction

    from .models import CostPosting, Payable
    if actor.role not in ("HO_HR", "FINANCE", "ADMIN", "PA"):
        return "HR or Finance discards a run."
    if run.status not in ("DRAFT", "RETURNED"):
        return ("Only a draft or returned run can be discarded — this one is "
                f"{run.status.replace('_', ' ').lower()}.")
    if run.payment_request_id:
        return "A payment request was raised on this run; void that first."
    if CostPosting.objects.filter(payroll_run=run).exists() \
            or Payable.objects.filter(payroll_line__run=run).exists():
        return "This run has postings or payables against it and cannot be discarded."
    ref, kind, n = run.ref, run.kind, run.lines.count()
    detail = {"ref": ref, "kind": kind, "site": run.site.code if run.site else "ALL",
              "period": f"{run.year}-{run.month:02d}", "lines": n,
              "last_working_day": (run.last_working_day.isoformat()
                                   if run.last_working_day else None)}
    with transaction.atomic():
        run.lines.all().delete()
        run.delete()
    audit("payroll_run", 0, "PAYROLL_RUN_DISCARDED", actor=actor, detail=detail)
    return None


def reset_to_draft(run, actor, why):
    """Any change to the figures voids the sign-offs (owner 2026-08-12) — an
    approval must never outlive the numbers it was given."""
    if run.status in ("DRAFT", "LOCKED"):
        return run
    run.status = "DRAFT"
    run.verified_by = run.verified_at = None
    run.approved_by = run.approved_at = None
    run.save()
    audit("payroll_run", run.id, "PAYROLL_RUN_REOPENED", actor=actor,
          to_state="DRAFT", detail={"why": why})
    return run


def _notify_run(run, action, actor):
    """Tell whoever the run is now waiting on."""
    from .notify import _role_users, notify_user
    where = run.site.code if run.site_id else "USD (all sites)"
    body = f"{where} · {run.year}-{run.month:02d} · {run.currency}"
    try:
        if run.status == "PM_REVIEW":
            for u in run.site.current_pms():          # every co-PM
                notify_user(u, "Salary draft — verify your site",
                            body=body, category="approval")
        elif run.status == "PD_REVIEW":
            for u in _role_users("DIRECTOR"):
                notify_user(u, "Salary draft — needs your approval",
                            body=body, category="approval")
        elif run.status == "RETURNED":
            for u in _role_users("HO_HR", "FINANCE"):
                notify_user(u, "Salary draft returned",
                            body=f"{body} — {run.return_reason}",
                            category="approval")
        elif run.status == "APPROVED":
            for u in _role_users("HO_HR", "FINANCE"):
                notify_user(u, "Salary draft approved — ready to lock",
                            body=body, category="approval")
    except Exception:                      # pragma: no cover - never block
        pass


def refresh_run(run, actor):
    """Re-prefill a DRAFT run from current attendance, rates and policy.

    Needed whenever something the run was built from changes underneath it —
    a site corrects attendance, an OT rate is fixed, or the Friday policy
    moves (owner 2026-08-12). Attendance-derived and rate fields are
    recomputed; HR's own entries (allowance) are left alone, and the
    penalty is re-read from the approved worker fines.
    Newly eligible workers are added; workers who are no longer eligible are
    reported, never silently dropped, so HR decides."""
    from django.db import transaction

    from .models import PayrollLine

    if run.status == "LOCKED":
        return None, ("This run is locked — reopen it before refreshing.")
    if run.kind == "SETTLEMENT":
        # A settlement is a batch, not a month: nobody joins it on a refresh
        # (owner 2026-11-12).
        from .payroll_settlement import refresh_settlement
        return refresh_settlement(run, actor)
    site, currency = run.site, run.currency
    eligible = {}
    workers = list(eligible_workers(site, currency, run.year,
                                    run.month).select_related("job_category"))
    line_emp_ids = list(run.lines.values_list("employee_id", flat=True))
    allocs, spans = window_inputs(
        {w.id for w in workers} | set(line_emp_ids), site, run.year, run.month)
    floors = settled_floor({w.id for w in workers} | set(line_emp_ids))
    for e in workers:
        # An overlapping allocation is not enough: someone who joined after
        # the month ends has no payable days in it.
        w_start, w_end = paid_window(e, site, run.year, run.month,
                                     allocs=allocs[e.id], span=spans[e.id],
                                     floor=floors.get(e.id))
        if w_start <= w_end:
            eligible[e.id] = e

    changed, added, stale, removed, moved = [], [], [], [], []
    pay_site = pay_site_map(run.year, run.month) if site is not None else {}
    with transaction.atomic():
        # Pay policy is re-read on a refresh, and the rounding is policy.
        if run.round_to != run_rounding(run):
            run.round_to = run_rounding(run)
            run.save(update_fields=["round_to"])
        for line in run.lines.select_related("employee").all():
            emp = line.employee
            if emp.id not in eligible:
                stale.append(emp.emp_no)
                # An empty line for a worker with no payable day is pure
                # noise — an August joiner on a July run (owner 2026-08-15).
                # It goes, and the run still names him in
                # marked_but_unpayable. A line HR has put money on stays put
                # and is reported instead: that is their entry to withdraw,
                # not ours.
                w_start, w_end = paid_window(emp, site, run.year, run.month,
                                             allocs=allocs[emp.id],
                                             span=spans[emp.id],
                                             floor=floors.get(emp.id))
                # Only what a person typed counts as a reason to keep the
                # line. `advance` and `loan` are derived from paid advance
                # PYRs and recomputed on every refresh, so counting them kept
                # KABIR and MD RUBEL on SSL's run at minus 2,000 apiece for a
                # site they never worked at (owner 2026-08-15). Their advance
                # is recovered on the run for the site where they did work.
                # The penalty is derived too — from approved fines — and a
                # fine left behind is carried forward when the run locks.
                empty_line = not any([line.allowance,
                                      line.amount_to_site,
                                      line.amount_to_office])
                # Someone paid in another currency belongs on the OTHER
                # run, not on this one — a site run takes one currency only.
                # Correcting a man from MVR to USD left him sitting on the
                # site's rufiyaa run through every refresh, because he had
                # worked the month and so passed the payable-day test below
                # (owner 2026-09-02, EMP-0600 on SJR July). He is not a
                # leaver; he has simply moved runs, and his days will be paid
                # on the USD one. Split-pay workers are excepted: they are
                # meant to appear on both.
                # Reaching here means eligible_workers has already decided he
                # does not belong on this run — including the USD man whose
                # overtime would have kept him, had he worked any.
                wrong_run = (site is not None and not is_split_pay(emp)
                             and (emp.currency or "MVR") != currency)
                # ...or he ended the month at another site, whose run now
                # pays his whole month, these days included (owner
                # 2026-10-06). A line with HR's own entries on it stays and
                # is reported, so the allowance can be carried over by hand.
                moved_on = (site is not None
                            and pay_site.get(emp.id) not in (None, site.id))
                if moved_on:
                    moved.append(emp.emp_no)
                # Otherwise only when there is genuinely no payable day in
                # the month. "Not eligible" alone is too broad: a leaver whose
                # allocation was never closed is ineligible yet worked the
                # month, and deleting his line would be the very fault this
                # run exposed.
                if empty_line and (wrong_run or moved_on or w_start > w_end):
                    line.delete()
                    removed.append(emp.emp_no)
                continue
            split = is_split_pay(emp)
            site_split = []
            if currency == "USD":
                days, ot, fridays, rest_paid = (
                    usd_paid_days(emp, run.year, run.month), Decimal("0"), 0, 0)
            else:
                days, ot, fridays, rest_paid, site_split = month_prefill(
                    emp, site, run.year, run.month, run.working_days)
            line.site_split = site_split
            if site is not None:
                line.site_id = site.id
            if line.rest_day_revoked:
                days = max(days - rest_paid, 0)
            before = (line.days_worked, line.ot_hours, line.fridays_worked,
                      line.ot_rate, line.basic_pay)
            if currency == "USD" and split:
                line.basic_pay = emp.usd_basic_pay or 0
                line.ot_rate = Decimal("0")
                line.days_worked, line.ot_hours, line.fridays_worked = (
                    days, Decimal("0"), 0)
            elif currency == "USD":
                line.basic_pay = emp.basic_pay or 0
                line.ot_rate = Decimal("0")
                line.days_worked, line.ot_hours, line.fridays_worked = (
                    days, Decimal("0"), 0)
                ded = deductions_on_run(emp, run, usd=True)
                line.advance, line.loan = ded["advance"], ded["loan"]
            elif usd_ot_on_mvr(emp, currency):
                line.basic_pay = Decimal("0")
                line.ot_rate = emp.ot_rate(currency)
                line.days_worked, line.ot_hours, line.fridays_worked = (
                    Decimal("0"), ot, fridays)
            else:
                line.ot_rate = emp.ot_rate(currency)
                line.days_worked, line.ot_hours = days, ot
                if currency != "USD" and split:
                    line.basic_pay, line.fridays_worked = Decimal("0"), 0
                else:
                    line.basic_pay = emp.basic_pay or 0
                    line.fridays_worked = fridays
                ded = deductions_on_run(emp, run)
                line.advance, line.loan = ded["advance"], ded["loan"]
            after = (line.days_worked, line.ot_hours, line.fridays_worked,
                     line.ot_rate, line.basic_pay)
            if before != after:
                changed.append(emp.emp_no)
            line.save()
        have = set(run.lines.values_list("employee_id", flat=True))
        for emp in eligible.values():
            if emp.id in have:
                continue
            # A worker only just added to the run has no PM decision yet.
            usd = (emp.currency or "MVR") == "USD"
            if currency != "USD" and usd and not is_split_pay(emp):
                # His salary is on the USD sheet. He joins this one only for
                # overtime, and only if his category carries a rufiyaa rate —
                # without that guard his USD basic would be created here as a
                # rufiyaa line, which is the phantom EMP-0600 already was
                # (owner 2026-09-02 / 2026-09-05).
                if not usd_ot_on_mvr(emp, currency):
                    continue
                _d, ot, fridays, _rest, site_split = month_prefill(
                    emp, site, run.year, run.month, run.working_days)
                PayrollLine.objects.create(
                    run=run, employee=emp, site_id=site.id,
                    site_split=site_split,
                    basic_pay=Decimal("0"), ot_rate=emp.ot_rate(currency),
                    days_worked=Decimal("0"), ot_hours=ot,
                    fridays_worked=fridays)
                added.append(emp.emp_no)
                continue
            if currency == "USD":
                days, ot, fridays = (usd_paid_days(emp, run.year, run.month),
                                     Decimal("0"), 0)
            else:
                days, ot, fridays, _rest, site_split = month_prefill(
                    emp, site, run.year, run.month, run.working_days)
            if currency == "USD" and is_split_pay(emp):
                PayrollLine.objects.create(
                    run=run, employee=emp, site_id=emp.current_site_id(),
                    basic_pay=emp.usd_basic_pay or 0, ot_rate=Decimal("0"),
                    days_worked=days, ot_hours=Decimal("0"), fridays_worked=0)
                added.append(emp.emp_no)
                continue
            ded = deductions_on_run(emp, run, usd=(currency == "USD"))
            PayrollLine.objects.create(
                run=run, employee=emp,
                site_id=site.id if site is not None else emp.current_site_id(),
                site_split=site_split,
                basic_pay=emp.basic_pay or 0,
                ot_rate=Decimal("0") if currency == "USD"
                else emp.ot_rate(currency),
                days_worked=days, ot_hours=ot, fridays_worked=fridays,
                advance=ded["advance"], loan=ded["loan"])
            added.append(emp.emp_no)
        from .fines import apply_fines
        changed += [e for e in apply_fines(run) if e not in changed]
    if changed or added:
        reset_to_draft(run, actor, "figures refreshed from attendance")
    summary = {"changed": changed, "added": added, "no_longer_eligible": stale,
               "removed": removed, "moved_to_other_site": moved}
    audit("payroll_run", run.id, "PAYROLL_RUN_REFRESHED", actor=actor,
          detail={"period": f"{run.year}-{run.month:02d}",
                  "site": site.code if site else "ALL",
                  "changed": len(changed), "added": len(added),
                  "no_longer_eligible": stale, "removed": removed})
    return summary, None


def cost_split(line, money, gross):
    """{site_id: amount} — where a line's labour cost lands.

    One run pays the man's whole month; the cost still belongs where the
    work was done (owner 2026-10-06). Basic, allowances and the rounding
    follow the days worked at each site; overtime pay follows the hours;
    Friday pay follows the Fridays. A man who worked at one site only costs
    that site the lot, exactly as before. Any rounding remainder stays on
    the paying site so the parts always add up to the gross.
    """
    split = line.site_split or []
    if not split or gross <= 0:
        return {line.site_id: gross}
    tot_days = sum(Decimal(str(p.get("days") or 0)) for p in split)
    tot_ot = sum(Decimal(str(p.get("ot_hours") or 0)) for p in split)
    tot_fri = sum(Decimal(str(p.get("fridays") or 0)) for p in split)
    ot_pay, fri_pay = money["ot_pay"], money["friday_pay"]
    rest = gross - ot_pay - fri_pay             # basic + allowance + rounding
    out = {}
    for p in split:
        amt = Decimal("0")
        if tot_days:
            amt += rest * Decimal(str(p.get("days") or 0)) / tot_days
        if tot_ot:
            amt += ot_pay * Decimal(str(p.get("ot_hours") or 0)) / tot_ot
        if tot_fri:
            amt += fri_pay * Decimal(str(p.get("fridays") or 0)) / tot_fri
        out[p["site"]] = out.get(p["site"], Decimal("0")) + q(amt)
    # what the shares could not place (no days anywhere, or rounding)
    remainder = gross - sum(out.values(), Decimal("0"))
    if remainder:
        out[line.site_id] = out.get(line.site_id, Decimal("0")) + remainder
    return {k: v for k, v in out.items() if v}


def labour_shares(run):
    """Where a run's labour cost belongs: [(site, vehicle, gross, net,
    line)] — a man's gross split across the sites he worked (cost_split)
    after any share that follows the vehicles he ran (operator_allocation).
    `net` is the same slice of what he is actually paid, for the Paid side.
    A line with no site of its own falls to the run's site, else Head
    Office — it used to be dropped, and with it about USD 7,000 of salaries
    (owner 2026-10-12)."""
    import calendar as _cal

    from .fleet_costs import operator_allocation
    from .models import HireLog, Site
    ho = Site.objects.filter(is_head_office=True).first()
    sites = {}
    # Read once per run, not once per line: the Friday hours setting, and
    # who ran a vehicle this month at all (only they can have an operator
    # share). The management reports call this for every run in a period.
    fri_hours = friday_ot_hours()
    first = date(run.year, run.month, 1)
    last = date(run.year, run.month, _cal.monthrange(run.year, run.month)[1])
    operators = set(HireLog.objects.filter(date__range=(first, last))
                    .exclude(state="OFF_HIRE")
                    .values_list("operator_id", flat=True))

    def site_of(site_id):
        sid = site_id or run.site_id or (ho.id if ho else None)
        if sid and sid not in sites:
            sites[sid] = Site.objects.get(pk=sid)
        return sites.get(sid)

    out = []
    for line in run.lines.select_related("site", "employee__job_category"):
        if line.excluded:
            continue
        money = compute_line(line, fri_hours)
        # What the rounding adds is paid out, so it is labour cost too.
        gross = money["gross"] + money["rounding"]
        if gross <= 0:
            continue
        net = money["net"]
        ratio = (net / gross) if gross else Decimal("0")
        rest = gross
        allocated = (operator_allocation(line, gross)
                     if line.employee_id in operators else [])
        for vehicle, share in allocated:
            if share <= 0:
                continue
            out.append((site_of(line.site_id), vehicle, share,
                        (share * ratio).quantize(Decimal("0.01")), line))
            rest -= share
        for site_id, part in cost_split(line, money, rest).items():
            if part <= 0:
                continue
            out.append((site_of(site_id), None, part,
                        (part * ratio).quantize(Decimal("0.01")), line))
    return out


def _post_run_labour(run, actor, state, amount_index, lines=None,
                     posted_on=None, document=None):
    """Post one run's labour, gross (INCURRED, at lock) or net (PAID, when
    the money leaves), per site and vehicle, tagged with the run. `lines`
    limits it to some lines (a per-person salary transfer)."""
    from collections import defaultdict

    from . import costing
    lab = costing.by_code(costing.LABOUR)
    op_head = costing.by_code(costing.RNT_OPERATOR)
    groups = defaultdict(Decimal)
    for site, vehicle, gross, net, line in labour_shares(run):
        if lines is not None and line.id not in lines:
            continue
        key = (site.id if site else None, vehicle.id if vehicle else None,
               line.id if lines is not None else None)
        groups[key] += (gross, net)[amount_index]
    from .models import PayrollLine, Site, Vehicle
    made = []
    for (site_id, vehicle_id, line_id), amount in groups.items():
        if not site_id or amount <= 0:
            continue
        vehicle = Vehicle.objects.get(pk=vehicle_id) if vehicle_id else None
        head = op_head if vehicle else lab
        if head is None:
            continue
        made.append(costing.post(
            site=Site.objects.get(pk=site_id), cost_head=head, state=state,
            source="STAFF", amount=amount, currency=run.currency,
            staff_year=run.year, staff_month=run.month, actor=actor,
            posted_on=posted_on, book="RENTAL" if vehicle else "PROJECT",
            vehicle=vehicle, payroll_run=run, document=document,
            payroll_line=(PayrollLine.objects.get(pk=line_id)
                          if line_id else None)))
    return made


def post_run_incurred(run, actor):
    """The run's labour as INCURRED: replace each site's attendance estimate
    for the month and this run's own earlier posting — never another run's
    (owner 2026-10-12)."""
    from . import staff_cost
    staff_cost.reverse_run_cost(run, actor)
    seen = set()
    for site, _v, _g, _n, _l in labour_shares(run):
        if site and site.id not in seen:
            seen.add(site.id)
            staff_cost.reverse_staff_cost(site, run.year, run.month, actor,
                                          estimates_only=True)
    return _post_run_labour(run, actor, "INCURRED", 0)


def post_run_paid(run, actor, posted_on=None, lines=None, document=None):
    """The run's salaries as PAID when the money leaves — the net actually
    handed over, split by site exactly as the cost was (owner 2026-10-12).
    The run's payment request still posts nothing itself."""
    return _post_run_labour(run, actor, "PAID", 1, lines=lines,
                            posted_on=posted_on, document=document)


def lock_run(run, actor):
    """Freeze the run and post its labour cost — the authoritative actual,
    replacing the M7 estimate for each site it touches."""
    from django.db import transaction
    from django.utils import timezone

    if run.status == "LOCKED":
        return
    with transaction.atomic():
        post_run_incurred(run, actor)
        from .fines import settle_on_lock
        settle_on_lock(run)             # fines on it are spent; strays carry
        run.status = "LOCKED"
        run.locked_by = actor
        run.locked_at = timezone.now()
        run.save(update_fields=["status", "locked_by", "locked_at"])
        if run.kind == "SETTLEMENT":
            # Locking a settlement is the moment the exit becomes a fact: the
            # men are deactivated and their allocations closed on the real
            # last working day, not on whatever day the paperwork landed.
            from .payroll_settlement import apply_settlement
            apply_settlement(run, actor)


# Authorisation on a payment voucher is the commitment point — the cash goes
# out then. Finance's "paid" stamp is bookkeeping that follows, and often
# late: eleven July advance PYRs worth MVR 75,650 were still sitting
# AUTHORISED in mid-August, so payroll was paying those men in full while
# holding an advance it could not see (owner 2026-08-15).
RECOVERABLE_ADVANCE_STATUSES = ("PAID", "AUTHORISED")


def deductions_for(employee, year, month, currency="MVR"):
    """Advance + loan installments due for this worker in this payroll
    period, in the run's `currency`.

    Counted from the moment the PYR is authorised, not when Finance gets round
    to marking it paid (owner 2026-08-15). An advance falls in one period; a
    loan spreads equally over its `months`.

    Each is recovered in the currency it was lent in: a dollar advance on the
    USD run comes off dollar for dollar, a rufiyaa one is converted at the
    company rate (owner 2026-09-05). The conversion used to be applied to
    every advance as if all were rufiyaa, so a USD 667 advance came off as
    USD 43 (owner 2026-11-08)."""
    from . import fx
    period = year * 12 + (month - 1)
    advance = Decimal("0")
    loan = Decimal("0")
    rate = fx.usd_rate()

    def in_run(amount, lent_in):
        if lent_in == currency:
            return q(amount)
        if currency == "USD":
            return q(amount / rate)
        return q(amount * rate)

    rows = SalaryAdvance.objects.filter(
        employee=employee,
        document__status__in=RECOVERABLE_ADVANCE_STATUSES).select_related(
        "document__payment_request")
    for a in rows:
        start = a.period_year * 12 + (a.period_month - 1)
        n = max(a.months, 1)
        if start <= period < start + n:
            pr = getattr(a.document, "payment_request", None)
            lent_in = (pr.currency if pr and pr.currency else "MVR")
            installment = in_run(a.amount / n, lent_in)
            if a.kind == SalaryAdvance.Kind.LOAN:
                loan += installment
            else:
                advance += installment
    # What his phone ran over its allowance: the company paid the provider in
    # rufiyaa, so it is recovered like an advance (owner 2026-10-03).
    from .bills import recoveries_for
    advance += in_run(recoveries_for(employee, year, month), "MVR")
    return {"advance": advance, "loan": loan}


def set_rest_day_revoked(line, revoked, actor):
    """Strike (or restore) a worker's unworked rest days on one payroll line.

    The site PM is the person who knows a worker was absent through the week
    and did not earn the rest day (owner 2026-08-13). Recorded as a decision
    on the line, not a hand-edited day count, so a later "Refresh from
    attendance" recomputes the days and reapplies it rather than silently
    undoing it.

    Deliberately does NOT bounce the run back to HR the way an HR edit does —
    the PM makes this call *during* their own verification, and resetting to
    draft would make it impossible to act on.
    """
    run = line.run
    if run.status == "LOCKED":
        return None, "The run is locked."
    revoked = bool(revoked)
    days, ot, fridays, rest_paid = _attendance_prefill(
        line.employee, run.site, run.year, run.month, run.working_days)
    if revoked:
        days = max(days - rest_paid, 0)
    line.rest_day_revoked = revoked
    line.days_worked = days
    line.save(update_fields=["rest_day_revoked", "days_worked"])
    audit("payroll_line", line.id,
          "REST_DAY_REVOKED" if revoked else "REST_DAY_RESTORED", actor=actor,
          detail={"run": run.id, "emp_no": line.employee.emp_no,
                  "rest_days": rest_paid, "days_now": str(days)})
    return line, None


def set_excluded(line, excluded, reason, actor):
    """Take a worker off a run's payout, or put them back.

    For the man who was paid off in cash when he left and would otherwise be
    paid a second time by the monthly run (owner 2026-08-14). The line is not
    deleted: it keeps its days and its attendance, and simply pays nothing, so
    the record still shows he worked the month and why he was not paid for it.

    Like the rest-day decision, this survives "Refresh from attendance" — it
    is a judgement about the man, not a number derived from the register.
    """
    run = line.run
    if run.status == "LOCKED":
        return None, "The run is locked."
    excluded = bool(excluded)
    if excluded and not (reason or "").strip():
        return None, "Say why this worker is being left off the payout."
    line.excluded = excluded
    line.excluded_reason = (reason or "").strip()[:200] if excluded else ""
    line.save(update_fields=["excluded", "excluded_reason"])
    audit("payroll_line", line.id,
          "PAYROLL_LINE_EXCLUDED" if excluded else "PAYROLL_LINE_RESTORED",
          actor=actor, detail={"run": run.id, "emp_no": line.employee.emp_no,
                               "reason": line.excluded_reason})
    return line, None


def transfer_schedule(payables):
    """The bank list for a batch of salary payables.

    Fifty-five transfers keyed by hand is fifty-five chances to mistype an
    account number. This is the same list the voucher authorises, in the shape
    a bank upload wants, and it carries the FULL account number — which is
    why it is a download for Finance and not a column on a screen.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Transfers"
    headers = ["Emp No", "Beneficiary", "Bank", "Branch", "Account name",
               "Account no", "SWIFT", "Currency", "Amount", "Reference"]
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True)
    total = Decimal("0")
    for p in payables:
        line = p.payroll_line
        emp = line.employee
        period = f"{line.run.year}-{line.run.month:02d}"
        ws.append([emp.emp_no, p.vendor, emp.bank_name, emp.bank_branch,
                   emp.bank_account_name or emp.full_name,
                   emp.bank_account_no, emp.bank_swift, line.run.currency,
                   float(p.amount), f"Salary {period}"])
        total += p.amount
    ws.append([])
    row = ws.max_row + 1
    ws.cell(row=row, column=8, value="Total").font = Font(bold=True)
    ws.cell(row=row, column=9, value=float(total)).font = Font(bold=True)
    for col, width in zip("ABCDEFGHIJ",
                          (10, 28, 18, 18, 28, 24, 14, 10, 14, 18)):
        ws.column_dimensions[col].width = width
    return wb


def settle_salary_payable(payable, actor, ref, on=None):
    """Finance has transferred one person's salary.

    Locking the run already booked the labour as Incurred; this posts the
    person's net as Paid, at the sites his cost went to (owner 2026-10-12).

    When the last one is settled the run's PYR is PAID — there is no lump
    payment to mark off, so it closes when the people do.
    """
    payable.status = "SETTLED"
    payable.settled_on = on or date.today()
    payable.settled_ref = ref or ""
    payable.save(update_fields=["status", "settled_on", "settled_ref"])
    line = payable.payroll_line
    # the money left for this person: his salary is Paid, at his sites
    post_run_paid(line.run, actor, posted_on=payable.settled_on,
                  lines={line.id})
    audit("payroll_run", line.run_id, "SALARY_PAID", actor=actor,
          detail={"employee": line.employee.emp_no, "ref": ref,
                  "period": f"{line.run.year}-{line.run.month:02d}"})
    doc = payable.document
    if doc.payables.filter(payroll_line__isnull=False,
                           status="OUTSTANDING").exists():
        return
    if doc.status != "PAID":
        doc.status = "PAID"
        doc.save(update_fields=["status", "updated_at"])
        audit("document", doc.id, "PAYROLL_FULLY_PAID", actor=actor,
              to_state="PAID")


def raise_salary_payables(run, actor):
    """One payable per person on a USD run.

    A rufiyaa site run leaves as one payment and one voucher settles it. The
    USD run does not: every one of these salaries is transferred to that
    person's own account, so Finance has to be able to pay some people and
    hold others — someone whose account details are missing, someone in
    dispute, someone who has already been settled on the way out (owner
    2026-09-10).

    The run's PYR stays: it is the Director's authorisation to pay the run,
    and it is what the payables hang off. What changes is that the money
    leaves per head, so each head is its own outstanding obligation and
    Finance picks them off the payables queue like any other.
    """
    from .models import Payable

    doc = run.payment_request
    if doc is None:
        return 0, "The run has no payment request to hang the salaries off."
    made = 0
    for line in run.lines.select_related("employee").all():
        if line.excluded or hasattr(line, "payable"):
            continue
        net = compute_line(line)["net"]
        if net <= 0:
            continue
        Payable.objects.create(
            document=doc, site=doc.site, payroll_line=line,
            vendor=line.employee.full_name,
            amount=q(net), due_date=date.today())
        made += 1
    audit("payroll_run", run.id, "PAYROLL_SALARY_PAYABLES_RAISED", actor=actor,
          detail={"ref": doc.ref, "people": made, "currency": run.currency,
                  "period": f"{run.year}-{run.month:02d}"})
    return made, None


def withdraw_salary_payables(run):
    """Drop a run's per-head salary payables that nobody has acted on.

    A payable still OUTSTANDING and on no voucher is only the run's figure
    restated per person; when the run reopens that figure is about to change,
    so the row is deleted rather than left to mislead. One already settled or
    sitting on a voucher is Finance's now and is left alone — the reopen
    guards refuse the reopen in that case anyway.
    """
    from . import vouchers
    from .models import Payable
    stale = Payable.objects.filter(payroll_line__run=run,
                                   status="OUTSTANDING").exclude(
        id__in=vouchers._on_live_payable())
    n, _ = stale.delete()
    return n


def raise_payroll_pyr(run, actor):
    """Raise the payment request that pays a run's workers.

    The Director approving the run IS the approval — a second one on the PYR
    would be the same person signing off the same money twice — so it clears
    straight to a Payment Voucher for the Signatory, the route rent and other
    Finance-initiated payments already take.

    Capitalized on purpose: locking the run posts the labour cost itself, so
    this PYR must post nothing or July would be counted twice (owner
    2026-08-15). It moves the money; the run books the cost.
    """
    from django.db import transaction

    from . import costing
    from .models import Document, DocumentRevision, Site
    from .numbering import next_ref
    from .payments import _set_status, create_payment_request

    if run.payment_request_id:
        return run.payment_request, None
    net = sum((compute_line(l)["net"] for l in run.lines.all()), Decimal("0"))
    if net <= 0:
        return None, "There is nothing to pay on this run."
    head = costing.by_code(costing.LABOUR)
    if head is None:
        return None, "No staff cost head to charge the payroll to."
    # The combined USD run spans every site, so it has none of its own; Head
    # Office pays it.
    site = run.site or Site.objects.filter(is_head_office=True).first()
    if site is None:
        return None, "No site to raise the payment request against."

    to_site = sum((Decimal(l.amount_to_site or 0) for l in run.lines.all()),
                  Decimal("0"))
    to_office = sum((Decimal(l.amount_to_office or 0) for l in run.lines.all()),
                    Decimal("0"))
    period = f"{run.year}-{run.month:02d}"
    label = f"{run.site.code if run.site_id else 'All sites'} {period}"
    purpose = (f"Salaries for {label} — {run.lines.count()} worker(s), "
               f"net {run.currency} {net:,.2f}.")
    if to_site or to_office:
        purpose += (f" Paid at site {run.currency} {to_site:,.2f}; "
                    f"from office {run.currency} {to_office:,.2f}.")

    with transaction.atomic():
        ref = next_ref("PYR", site)
        doc = Document.objects.create(
            doc_type="PYR", ref=ref, site=site, doc_date=date.today(),
            status="DRAFT", created_by=actor)
        rev = DocumentRevision.objects.create(
            document=doc, rev_label="R0", created_by=actor,
            payload={"kind": "payroll", "purpose": purpose,
                     "payroll_run": run.id, "period": period})
        doc.current_revision = rev
        doc.save(update_fields=["current_revision"])
        pr, err = create_payment_request(doc, {
            "cost_head_id": head.id,
            "payee": f"Payroll — {label}",
            "currency": run.currency,
            "amount_requested": net,
            "purpose": purpose,
            "payment_method": "BANK",
            "payment_type": "DIRECT",
            "has_supporting_doc": True,   # the run and its report ARE the doc
        }, actor)
        if err:
            transaction.set_rollback(True)
            return None, err
        pr.is_capitalized = True          # the run posts the cost, not the PYR
        pr.origin = "FINANCE"             # salaries — straight to the voucher
        pr.save(update_fields=["is_capitalized", "origin"])
        _set_status(doc, "SUBMITTED", "SUBMIT", actor, purpose)
        _set_status(doc, "DIRECTOR_APPROVED", "CLEAR_TO_VOUCHER", actor,
                    "Payroll approved by the Director — to Finance for payment")
        run.payment_request = doc
        run.save(update_fields=["payment_request"])
    audit("payroll_run", run.id, "PAYROLL_PYR_RAISED", actor=actor,
          detail={"ref": doc.ref, "amount": str(net),
                  "currency": run.currency, "period": period})
    return doc, None


def reopen_run(run, actor):
    """Unlock a run so its figures can be corrected.

    Locking is automatic now, which makes a way back essential: before, a
    wrong run could sit locked for ever because nothing in the app could
    reopen it. Allowed only while nobody has committed to the money — once
    the Signatory has authorised the PYR or Finance has paid it, the way back
    is to withdraw that payment, not to quietly rewrite the payroll behind it
    (owner 2026-08-15).

    Reverses the labour cost the lock posted and cancels the PYR.
    """
    from django.db import transaction

    from . import staff_cost

    if run.status != "LOCKED":
        return None, "This run is not locked."
    doc = run.payment_request
    if doc is not None:
        pr = getattr(doc, "payment_request", None)
        if pr and pr.paid_date:
            return None, (f"{doc.ref} has already been paid. Withdraw the "
                          "payment first.")
        if pr and pr.authorised_at:
            return None, (f"{doc.ref} is authorised on a payment voucher. "
                          "Withdraw the authorisation first.")
        if doc.status in ("PAID", "CANCELLED"):
            return None, f"{doc.ref} is {doc.status.lower()}."

    with transaction.atomic():
        # this run's labour only — another run of the same month is not
        # this reopen's to undo (owner 2026-10-12)
        staff_cost.reverse_run_cost(run, actor)
        # The per-head salary payables belong to the PYR being cancelled, so
        # they go with it; the next approval raises them afresh at the
        # corrected figures. Left standing, they kept the OLD amounts under a
        # cancelled PYR and the re-approval raised none — Finance's payables
        # list never moved (owner 2026-09-14). The guards above already
        # refuse the reopen once any of this money is authorised or paid.
        withdrawn = withdraw_salary_payables(run)
        from .fines import release_on_reopen
        release_on_reopen(run)          # its fines are owed again, on it
        if doc is not None:
            doc.status = "CANCELLED"
            doc.save(update_fields=["status"])
            run.payment_request = None
        run.status = "DRAFT"
        run.locked_by = None
        run.locked_at = None
        run.save(update_fields=["status", "locked_by", "locked_at",
                                "payment_request"])
    audit("payroll_run", run.id, "PAYROLL_RUN_REOPENED", actor=actor,
          detail={"period": f"{run.year}-{run.month:02d}",
                  "cancelled_pyr": doc.ref if doc else None,
                  "payables_withdrawn": withdrawn})
    return run, None


# --- Cash denominations ---------------------------------------------------
# Nearly every rufiyaa salary is handed over in cash (owner 2026-10-03), so
# Finance has to draw the right NOTES from the bank, not just the right sum.
# The count is made per pay packet, not on the site total: 61 workers owed
# 4,350 each need 61 fifties, where the total alone would ask for none.
CASH_DENOMINATIONS = (1000, 500, 100, 50, 20, 10, 5, 2, 1)


def _packets(line, net):
    """What one worker is handed, and where: (at site, from office).

    With no split entered the whole net is paid at site. Where the run splits
    a worker's pay, each part is its own packet, handed over in its own place.
    """
    to_site = Decimal(line.amount_to_site or 0)
    to_office = Decimal(line.amount_to_office or 0)
    if to_site or to_office:
        return to_site, to_office
    return net, Decimal("0")


def _count_notes(amount, counts):
    """Break one packet into the fewest notes; returns the laari left over."""
    whole = int(amount)
    for d in CASH_DENOMINATIONS:
        n, whole = divmod(whole, d)
        counts[d] += n
    return amount - int(amount)


def denominations(run, lines=None):
    """The notes and coins needed to pay a rufiyaa run in cash.

    None for a USD run: those salaries are transferred to each person's own
    account. Excluded lines and lines with nothing to pay need no packet.
    """
    if run.currency != "MVR":
        return None
    if lines is None:
        lines = run.lines.all()
    fri = friday_ot_hours()
    out = {}
    for key in ("site", "office"):
        out[key] = {"counts": dict.fromkeys(CASH_DENOMINATIONS, 0),
                    "packets": 0, "change": Decimal("0"),
                    "total": Decimal("0")}
    for line in lines:
        if line.excluded:
            continue
        net = compute_line(line, fri)["net"]
        for key, amount in zip(("site", "office"), _packets(line, net)):
            if amount <= 0:
                continue
            part = out[key]
            part["packets"] += 1
            part["total"] += amount
            part["change"] += _count_notes(amount, part["counts"])
    for part in out.values():
        part["rows"] = [{"value": d, "count": part["counts"][d],
                         "amount": Decimal(d * part["counts"][d])}
                        for d in CASH_DENOMINATIONS]
    return out
