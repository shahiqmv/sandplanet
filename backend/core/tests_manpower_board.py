"""Manpower across the company on one page (owner 2026-12-16): who reads it,
what a day counts, and that the page, the thirty days and the paper agree."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from . import manpower_board as mb
from .models import (Attendance, Employee, EmployeeSiteAllocation,
                     ManpowerCategory, Site, SitePmHistory, User)
from .tests import make_user

TODAY = timezone.localdate()
START = date(2025, 1, 1)


class BoardBase(TestCase):
    def setUp(self):
        week = [1, 2, 3, 4, 5, 6, 7]         # no rest day to trip a test on
        self.a = Site.objects.create(code="AAA", name="Site A", working_days=week,
                                     status=Site.Status.ACTIVE)
        self.b = Site.objects.create(code="BBB", name="Site B", working_days=week,
                                     status=Site.Status.ACTIVE)
        self.ho = Site.objects.create(code="MLE", name="Head Office",
                                      working_days=week,
                                      status=Site.Status.ACTIVE,
                                      is_head_office=True)
        self.mason = ManpowerCategory.objects.create(
            list_type="DPR", grp="LABOUR", name="Mason", sort_order=10)
        self.eng = ManpowerCategory.objects.create(
            list_type="DPR", grp="STAFF", name="Engineer", sort_order=5)
        self.director = make_user("dir", User.Role.DIRECTOR)
        self.hr = make_user("hr", User.Role.HO_HR)
        self.pm = make_user("pm", User.Role.PM, site=self.a)
        SitePmHistory.objects.create(site=self.a, pm_user=self.pm,
                                     from_date=START)
        self.n = 0
        self.client = APIClient()

    def man(self, site, cat=None, sub=False, since=START, **kw):
        self.n += 1
        e = Employee.objects.create(
            emp_no=f"EMP-{self.n:04d}", full_name=f"Man {self.n}",
            job_category=cat or self.mason, basic_pay=Decimal("6000"),
            engagement_type="SUBCONTRACT" if sub else "DIRECT",
            join_date=since, **kw)
        if site is not None:
            EmployeeSiteAllocation.objects.create(employee=e, site=site,
                                                  from_date=since)
        return e

    def mark(self, emp, remark="PRESENT", day=TODAY, site=None):
        site = site or emp.site_allocations.filter(
            to_date__isnull=True).first().site
        Attendance.objects.create(employee=emp, site=site, day=day,
                                  remark=remark)

    def get(self, user, **params):
        self.client.force_authenticate(user)
        return self.client.get("/api/v1/manpower/board", params)

    def site_row(self, data, site):
        return next(r for r in data["sites"] if r["id"] == site.id)


class WhoReadsIt(BoardBase):
    def test_head_office_reads_every_site_and_a_pm_his_own(self):
        self.man(self.a)
        self.man(self.b)
        for role in (User.Role.DIRECTOR, User.Role.SIGNATORY, User.Role.HO_HR,
                     User.Role.FINANCE, User.Role.ADMIN):
            r = self.get(make_user(f"u{role}", role))
            self.assertEqual(r.status_code, 200, role)
            self.assertTrue(r.data["company"])
            self.assertEqual({s["code"] for s in r.data["sites"]},
                             {"AAA", "BBB"})
        r = self.get(self.pm)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.data["company"])
        self.assertEqual([s["code"] for s in r.data["sites"]], ["AAA"])
        self.assertEqual(r.data["strength"], 1)

    def test_nobody_else(self):
        for role in (User.Role.SITE_ADMIN, User.Role.SITE_ENGINEER,
                     User.Role.QS, User.Role.HO_PURCHASING):
            r = self.get(make_user(f"u{role}", role, site=self.a))
            self.assertEqual(r.status_code, 403, role)
        # a PM of no site has no site to read
        self.assertEqual(self.get(make_user("pm2", User.Role.PM)).status_code,
                         403)

    def test_no_pay_on_it(self):
        self.man(self.a)
        self.assertNotIn("6000", str(self.get(self.director).data))
        self.assertNotIn("basic_pay", str(self.get(self.director).data))


class TheDay(BoardBase):
    def test_a_site_adds_up(self):
        men = [self.man(self.a) for _ in range(6)]
        self.mark(men[0])
        self.mark(men[1], "HALF_DAY")
        self.mark(men[2], "ABSENT")
        self.mark(men[3], "SICK")
        self.mark(men[4], "LEAVE")
        d = self.get(self.director).data
        row = self.site_row(d, self.a)
        self.assertEqual(
            [row[k] for k in ("books", "at_work", "absent", "sick", "leave",
                              "not_marked")], [6, 2, 1, 1, 1, 1])
        self.assertTrue(row["attendance_entered"])
        self.assertEqual(d["total"]["at_work"], 2)
        self.assertEqual(d["awaiting"], [])

    def test_a_site_with_no_register_is_said_so(self):
        self.man(self.a)
        d = self.get(self.director).data
        self.assertFalse(self.site_row(d, self.a)["attendance_entered"])
        self.assertEqual(d["awaiting"], ["AAA"])
        # on its rest day nothing is owed
        self.a.working_days = [n for n in range(1, 8)
                               if n != TODAY.isoweekday()]
        self.a.save()
        d = self.get(self.director).data
        self.assertTrue(self.site_row(d, self.a)["rest_day"])
        self.assertEqual(d["awaiting"], [])

    def test_subcontract_men_stand_beside_ours(self):
        ours = self.man(self.a)
        gang = [self.man(self.a, sub=True) for _ in range(3)]
        self.mark(ours)
        self.mark(gang[0])
        d = self.get(self.director).data
        row = self.site_row(d, self.a)
        self.assertEqual((row["books"], row["at_work"]), (1, 1))
        self.assertEqual((row["sub_books"], row["sub_at_work"]), (3, 1))
        self.assertEqual(d["strength"], 1)
        cat = d["categories"][0]
        self.assertEqual((cat["direct_books"], cat["sub_books"],
                          cat["sub_at_work"]), (1, 3, 1))

    def test_a_man_on_leave_is_away_from_the_site_he_left(self):
        self.man(self.a)
        gone = self.man(self.a)
        self.client.force_authenticate(self.hr)
        r = self.client.post("/api/v1/leaves", {
            "employee_id": gone.id, "kind": "PAID",
            "from_date": TODAY.isoformat(),
            "to_date": (TODAY + timedelta(days=5)).isoformat()}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        d = self.get(self.director).data
        row = self.site_row(d, self.a)
        self.assertEqual((row["books"], row["away"]), (1, 1))
        # head office holds him and does not count him as one of its own
        self.assertFalse(any(s["id"] == self.ho.id for s in d["sites"]))

        self.assertEqual(d["strength"], 2)
        # his PM still sees him as away
        self.assertEqual(self.site_row(self.get(self.pm).data, self.a)["away"],
                         1)
        due = next(w for w in d["watch"] if w["key"] == "leave_due")
        self.assertEqual(due["rows"][0]["emp_no"], gone.emp_no)
        # the days marked for him at head office do not say that head
        # office has entered its own attendance
        self.man(self.ho)
        d = self.get(self.director).data
        self.assertFalse(self.site_row(d, self.ho)["attendance_entered"])
        self.assertIn("MLE", d["awaiting"])

    def test_a_man_moved_today_is_counted_once_where_he_went(self):
        e = self.man(self.a)
        EmployeeSiteAllocation.objects.filter(employee=e).update(to_date=TODAY)
        EmployeeSiteAllocation.objects.create(employee=e, site=self.b,
                                              from_date=TODAY)
        d = self.get(self.director).data
        self.assertEqual([(s["code"], s["books"]) for s in d["sites"]],
                         [("BBB", 1)])

    def test_men_not_yet_approved_or_gone_are_not_counted(self):
        self.man(self.a)
        self.man(self.a, is_active=False, hire_pending=True)
        left = self.man(self.a)
        left.is_active = False
        left.save()
        EmployeeSiteAllocation.objects.filter(employee=left).update(
            to_date=TODAY - timedelta(days=3))
        d = self.get(self.director).data
        self.assertEqual(self.site_row(d, self.a)["books"], 1)
        # he was there a week ago
        back = self.get(self.director,
                        day=(TODAY - timedelta(days=7)).isoformat()).data
        self.assertEqual(self.site_row(back, self.a)["books"], 2)
        self.assertNotIn("watch", back)

    def test_a_day_ahead_is_refused(self):
        r = self.get(self.director,
                     day=(TODAY + timedelta(days=1)).isoformat())
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.get(self.director, day="soon").status_code, 400)


class CategoriesAndTrend(BoardBase):
    def test_by_category_and_site(self):
        m = [self.man(self.a), self.man(self.a), self.man(self.b)]
        self.man(self.b, cat=self.eng)
        loose = self.man(self.b)
        Employee.objects.filter(pk=loose.pk).update(job_category=None)
        self.mark(m[0])
        self.mark(m[2])
        d = self.get(self.director).data
        cats = {c["name"]: c for c in d["categories"]}
        self.assertEqual(cats["Mason"]["direct"],
                         {str(self.a.id): [2, 1], str(self.b.id): [1, 1]})
        self.assertEqual(cats["Engineer"]["grp"], "STAFF")
        self.assertEqual(cats["Uncategorised"]["direct_books"], 1)
        # trades first, then staff
        self.assertEqual(d["categories"][0]["name"], "Mason")
        self.assertEqual(sum(c["direct_books"] for c in d["categories"]),
                         d["total"]["books"])

    def test_thirty_days(self):
        old = self.man(self.a)
        new = self.man(self.b, since=TODAY - timedelta(days=2))
        gang = self.man(self.a, sub=True)
        yesterday = TODAY - timedelta(days=1)
        self.mark(old, day=yesterday)
        self.mark(gang, day=yesterday)
        self.mark(old)
        self.mark(new, "ABSENT")
        t = self.get(self.director).data["trend"]
        self.assertEqual(len(t["days"]), mb.TREND_DAYS)
        self.assertEqual(t["days"][-1], TODAY)
        self.assertEqual(t["all"]["books"][-4:], [1, 2, 2, 2])
        self.assertEqual(t["all"]["at_work"][-3:], [0, 1, 1])
        self.assertEqual(t["all"]["sub_at_work"][-2:], [1, 0])
        self.assertEqual(t["sites"][str(self.b.id)]["books"][-3:], [1, 1, 1])
        # the last day of the trend is the day on the page
        d = self.get(self.director).data
        self.assertEqual(t["all"]["books"][-1], d["strength"])
        self.assertEqual(t["all"]["at_work"][-1], d["total"]["at_work"])


class WatchAndPaper(BoardBase):
    def test_what_is_waiting(self):
        self.man(self.a, employment_type="PERMANENT", work_permit_no="WP1",
                 work_permit_expiry=TODAY + timedelta(days=10))
        self.man(None)                               # on no site
        self.b.status = Site.Status.CLOSED
        self.b.save()
        self.man(self.b)
        d = self.get(self.director).data
        got = {w["key"]: w["count"] for w in d["watch"]}
        self.assertEqual(got, {"permits": 1, "closed_site": 1, "no_site": 1})
        # a PM is told about his own sites only
        got = {w["key"] for w in self.get(self.pm).data["watch"]}
        self.assertEqual(got, {"permits"})

    def test_the_same_page_on_paper(self):
        e = self.man(self.a)
        self.man(self.a, sub=True)
        self.mark(e)
        b = mb.board(self.director)
        rep = mb.as_report(b)
        self.assertEqual(rep["currency"], "")
        by_site = rep["sections"][0]
        self.assertEqual(by_site["total"]["books"], 1)
        self.assertEqual(by_site["rows"][0]["site"], "AAA — Site A")
        titles = [s["title"] for s in rep["sections"]]
        self.assertIn("By category — our own men", titles)
        self.assertIn("By category — subcontract men", titles)
        r = self.get(self.director, export="xlsx")
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheetml", r["Content-Type"])
        from .reports import pdf_html
        html = pdf_html(rep, self.director)
        self.assertIn("MANPOWER STATUS", html)
        self.assertNotIn("nearest dollar", html)
        self.assertEqual(self.get(self.director, export="doc").status_code,
                         400)
