"""Payroll build — overtime rate master + per-worker resolution + advances."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from . import payroll
from .models import (CostHead, Document, Employee, ManpowerCategory,
                     OvertimeRate, SalaryAdvance, Site, SitePmHistory, User)
from .tests import make_user


class OvertimeRateTests(TestCase):
    def setUp(self):
        self.hr = make_user("hr1", User.Role.HO_HR)
        self.mason = ManpowerCategory.objects.create(
            list_type="DPR", grp="LABOUR", name="Mason", sort_order=10)
        self.client = APIClient()
        self.client.force_authenticate(self.hr)

    def _emp(self, **kw):
        return Employee.objects.create(
            emp_no=kw.pop("emp_no", "EMP-0001"), full_name="Test",
            job_category=self.mason, **kw)

    def test_upsert_and_list_rates(self):
        r = self.client.post("/api/v1/overtime-rates", {
            "category_id": self.mason.id, "currency": "MVR",
            "rate_per_hour": 25, "applies_by_default": True}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        # upsert again updates in place, not duplicates
        self.client.post("/api/v1/overtime-rates", {
            "category_id": self.mason.id, "currency": "MVR",
            "rate_per_hour": 30}, format="json")
        self.assertEqual(OvertimeRate.objects.filter(
            category=self.mason, currency="MVR").count(), 1)
        listing = self.client.get("/api/v1/overtime-rates").data
        mason = next(c for c in listing if c["category_id"] == self.mason.id)
        self.assertEqual(float(mason["rates"]["MVR"]["rate_per_hour"]), 30.0)

    def test_worker_inherits_category_default(self):
        OvertimeRate.objects.create(category=self.mason, currency="MVR",
                                    rate_per_hour=Decimal("25"),
                                    applies_by_default=True)
        emp = self._emp(currency="MVR")  # ot_applies None -> inherit
        self.assertEqual(emp.ot_rate(), Decimal("25"))

    def test_worker_override_off(self):
        OvertimeRate.objects.create(category=self.mason, currency="MVR",
                                    rate_per_hour=Decimal("25"),
                                    applies_by_default=True)
        emp = self._emp(currency="MVR", ot_applies=False)
        self.assertEqual(emp.ot_rate(), Decimal("0"))

    def test_category_default_off_but_worker_on(self):
        OvertimeRate.objects.create(category=self.mason, currency="MVR",
                                    rate_per_hour=Decimal("25"),
                                    applies_by_default=False)
        # inherit -> off
        self.assertEqual(self._emp(emp_no="EMP-0002").ot_rate(), Decimal("0"))
        # explicit on -> gets the rate
        emp = self._emp(emp_no="EMP-0003", ot_applies=True)
        self.assertEqual(emp.ot_rate(), Decimal("25"))

    def test_currency_specific_rate(self):
        OvertimeRate.objects.create(category=self.mason, currency="USD",
                                    rate_per_hour=Decimal("3"),
                                    applies_by_default=True)
        # an MVR worker has no MVR rate -> 0
        self.assertEqual(self._emp(emp_no="EMP-0004", currency="MVR").ot_rate(),
                         Decimal("0"))
        self.assertEqual(self._emp(emp_no="EMP-0005", currency="USD").ot_rate(),
                         Decimal("3"))


class SalaryAdvanceTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(code="VKR", name="Vakkaru",
                                        status=Site.Status.ACTIVE)
        self.sa = make_user("sa1", User.Role.SITE_ADMIN, site=self.site)
        self.pm = make_user("pm1", User.Role.PM, site=self.site)
        SitePmHistory.objects.create(site=self.site, pm_user=self.pm,
                                     from_date=date.today())
        self.head = CostHead.objects.get(name="Transport & Freight")
        self.e1 = Employee.objects.create(emp_no="EMP-0001", full_name="A")
        self.e2 = Employee.objects.create(emp_no="EMP-0002", full_name="B")
        self.client = APIClient()
        self.client.force_authenticate(self.sa)

    def _raise(self):
        return self.client.post("/api/v1/documents", {
            "doc_type": "PYR", "site_id": self.site.id, "payload": {},
            "cost_head_id": self.head.id, "payment_method": "CASH",
            "has_supporting_doc": True,
            "salary_lines": [
                {"employee_id": self.e1.id, "kind": "ADVANCE", "amount": 2000},
                {"employee_id": self.e2.id, "kind": "LOAN", "amount": 6000,
                 "months": 3},
            ],
            "deduct_year": 2026, "deduct_month": 6,
        }, format="json")

    def test_advance_pyr_creates_lines_and_totals(self):
        r = self._raise()
        self.assertEqual(r.status_code, 201, r.data)
        pr = r.data["payment_request"]
        self.assertEqual(pr["payment_type"], "ADVANCE")
        self.assertEqual(float(pr["amount_requested"]), 8000.0)  # 2000 + 6000
        self.assertEqual(len(pr["salary_advances"]), 2)
        self.assertEqual(SalaryAdvance.objects.count(), 2)

    def test_deductions_only_after_paid(self):
        ref = self._raise().data["ref"]
        doc = Document.objects.get(ref=ref)
        # not paid yet -> nothing deducted
        self.assertEqual(payroll.deductions_for(self.e1, 2026, 6),
                         {"advance": Decimal("0"), "loan": Decimal("0")})
        doc.status = "PAID"
        doc.save(update_fields=["status"])
        # advance: full 2000 in June only
        self.assertEqual(payroll.deductions_for(self.e1, 2026, 6)["advance"],
                         Decimal("2000.00"))
        self.assertEqual(payroll.deductions_for(self.e1, 2026, 7)["advance"],
                         Decimal("0"))

    def test_loan_spreads_over_months(self):
        ref = self._raise().data["ref"]
        doc = Document.objects.get(ref=ref)
        doc.status = "PAID"
        doc.save(update_fields=["status"])
        # 6000 / 3 = 2000 per month, June..August
        for m in (6, 7, 8):
            self.assertEqual(payroll.deductions_for(self.e2, 2026, m)["loan"],
                             Decimal("2000.00"))
        self.assertEqual(payroll.deductions_for(self.e2, 2026, 9)["loan"],
                         Decimal("0"))


class PayrollRunTests(TestCase):
    def setUp(self):
        from datetime import date

        from .models import CostPosting, EmployeeSiteAllocation, TimesheetMonth
        self.CostPosting = CostPosting
        self.hr = make_user("hr1", User.Role.HO_HR)
        self.site = Site.objects.create(code="VKR", name="Vakkaru",
                                        status=Site.Status.ACTIVE)
        # Draft salary verification (owner 2026-08-12): HR submits, the site
        # PM verifies, the PD approves, only then may HR lock.
        from .models import SitePmHistory
        self.pm = make_user("pay_pm", User.Role.PM, site=self.site)
        SitePmHistory.objects.create(site=self.site, pm_user=self.pm,
                                     from_date=date(2026, 1, 1))
        self.director = make_user("pay_pd", User.Role.DIRECTOR)
        # A site's payroll can only run once its attendance is locked.
        TimesheetMonth.objects.create(site=self.site, year=2026, month=5,
                                      status="LOCKED")
        self.mason = ManpowerCategory.objects.create(
            list_type="DPR", grp="LABOUR", name="Mason", sort_order=10)
        OvertimeRate.objects.create(category=self.mason, currency="MVR",
                                    rate_per_hour=Decimal("25"),
                                    applies_by_default=True)
        self.emp = Employee.objects.create(
            emp_no="EMP-0001", full_name="Kumar", job_category=self.mason,
            basic_pay=Decimal("6200"), currency="MVR")
        EmployeeSiteAllocation.objects.create(employee=self.emp, site=self.site,
                                              from_date=date(2026, 1, 1))
        self._mark_month(2026, 5)
        self.client = APIClient()
        self.client.force_authenticate(self.hr)

    def _mark_month(self, year, month, emp=None, day_from=1, day_to=31):
        """A full PRESENT register for the month. These cases used to leave
        attendance empty to mean "no absences"; an empty register now pays
        nothing (owner 2026-08-14), so the days have to actually be there."""
        from datetime import date

        from .models import Attendance
        for d in range(day_from, day_to + 1):
            day = date(year, month, d)
            if day.isoweekday() not in self.site.working_days:
                continue        # a rest day is blank in the register, and
                                # marking it would pay 7th-day Friday money
            Attendance.objects.create(employee=emp or self.emp, site=self.site,
                                      day=day, remark="PRESENT",
                                      normal_hours=8)

    def test_generate_prefills_line(self):
        r = self.client.post("/api/v1/payroll/runs", {
            "site_id": self.site.id, "currency": "MVR",
            "year": 2026, "month": 5, "working_days": 31}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        line = r.data["lines"][0]
        self.assertEqual(float(line["basic_pay"]), 6200.0)
        self.assertEqual(float(line["ot_rate"]), 25.0)
        self.assertEqual(float(line["days_worked"]), 31.0)  # no absences
        self.assertEqual(float(line["earned_basic"]), 6200.0)

    def test_site_run_blocked_until_attendance_locked(self):
        # A month whose attendance isn't locked can't be run for the site.
        r = self.client.post("/api/v1/payroll/runs", {
            "site_id": self.site.id, "currency": "MVR",
            "year": 2026, "month": 6, "working_days": 30}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("attendance", r.data["detail"].lower())
        # Lock it, and the run goes through.
        from .models import TimesheetMonth
        TimesheetMonth.objects.create(site=self.site, year=2026, month=6,
                                      status="LOCKED")
        r = self.client.post("/api/v1/payroll/runs", {
            "site_id": self.site.id, "currency": "MVR",
            "year": 2026, "month": 6, "working_days": 30}, format="json")
        self.assertEqual(r.status_code, 201, r.data)

    def test_mid_month_joiner_is_prorated_from_join_date(self):
        from datetime import date
        # Kumar joins 20 May 2026 (a 31-day month) → 12 billable days (20–31),
        # not the full month; the pre-join days are neither worked nor absent.
        self.emp.join_date = date(2026, 5, 20)
        self.emp.save(update_fields=["join_date"])
        # He is marked from the day he joined — the register and the join date
        # agree here, unlike Sahajalal at BVR.
        from .models import Attendance
        Attendance.objects.filter(employee=self.emp,
                                  day__lt=date(2026, 5, 20)).delete()
        r = self.client.post("/api/v1/payroll/runs", {
            "site_id": self.site.id, "currency": "MVR",
            "year": 2026, "month": 5, "working_days": 31}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        line = r.data["lines"][0]
        self.assertEqual(float(line["days_worked"]), 12.0)     # 20..31 inclusive
        # paid pro-rata on the full-month daily rate: 6200/31 × 12 = 2400
        self.assertEqual(float(line["earned_basic"]), 2400.0)

    def test_split_pay_basic_in_usd_remainder_in_mvr(self):
        # A split-pay worker: attendance-based basic in USD (combined USD run),
        # OT + everything else in MVR with the site team (owner 2026-08-06).
        from datetime import date

        from core import payroll
        from core.models import Attendance, EmployeeSiteAllocation
        emp = Employee.objects.create(
            emp_no="EMP-0009", full_name="Split", job_category=self.mason,
            currency="MVR", usd_basic_pay=Decimal("1000"))
        EmployeeSiteAllocation.objects.create(employee=emp, site=self.site,
                                              from_date=date(2026, 1, 1))
        Attendance.objects.create(employee=emp, site=self.site,
                                  day=date(2026, 5, 6), remark="PRESENT",
                                  ot_approved=Decimal("2"))
        # The USD leg is paid on days worked, so he needs the month marked —
        # an unmarked working day is no longer a paid one (owner 2026-08-14).
        for d in range(1, 32):
            day = date(2026, 5, d)
            if d == 6 or day.isoweekday() not in self.site.working_days:
                continue
            Attendance.objects.create(employee=emp, site=self.site, day=day,
                                      remark="PRESENT")
        # site MVR run: no basic, OT in MVR (2h × 25)
        mvr = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=5, working_days=31, actor=self.hr)
        line = mvr.lines.get(employee=emp)
        m = payroll.compute_line(line)
        self.assertEqual(float(line.basic_pay), 0.0)
        self.assertEqual(float(m["earned_basic"]), 0.0)
        self.assertEqual(float(m["ot_pay"]), 50.0)
        self.assertEqual(float(m["net"]), 50.0)
        # combined USD run: basic only, attendance-based (1000/31 × 31 = 1000)
        usd = payroll.generate_run(site=None, currency="USD", year=2026,
                                   month=5, working_days=31, actor=self.hr)
        uline = usd.lines.get(employee=emp)
        um = payroll.compute_line(uline)
        self.assertEqual(float(uline.basic_pay), 1000.0)
        self.assertEqual(float(um["ot_pay"]), 0.0)
        self.assertAlmostEqual(float(um["earned_basic"]), 1000.0, places=1)
        self.assertAlmostEqual(float(um["net"]), 1000.0, places=1)
        # the full-USD gate now also waits on the split worker's site
        self.assertNotIn(self.site.code,
                         payroll.unlocked_sites(2026, 5, currency="USD"))

    def test_edit_and_compute(self):
        run = self.client.post("/api/v1/payroll/runs", {
            "site_id": self.site.id, "year": 2026, "month": 5,
            "working_days": 31}, format="json").data
        line_id = run["lines"][0]["id"]
        # "penalty" is ignored: fines come off through the worker-fine
        # workflow only (owner 2026-09-29).
        r = self.client.patch(f"/api/v1/payroll/lines/{line_id}", {
            "days_worked": 19, "ot_hours": 49, "allowance": 2000,
            "penalty": 500, "fridays_worked": 2}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        d = r.data
        self.assertEqual(float(d["earned_basic"]), 3800.0)   # 6200*19/31
        # A Friday pays 12h × the OT rate, NOT a day of basic (owner
        # 2026-08-12): 2 Fridays × 12h × 25 = 600
        self.assertEqual(float(d["friday_pay"]), 600.0)
        self.assertEqual(float(d["ot_pay"]), 1225.0)         # 49 * 25
        self.assertEqual(float(d["gross"]), 7625.0)          # 3800+600+1225+2000
        self.assertEqual(float(d["penalty"]), 0.0)
        self.assertEqual(float(d["net"]), 7625.0)

    def _approve_chain(self, run_id):
        """HR submits → PM verifies → PD approves, which locks the run and
        raises its PYR (owner 2026-08-15). There is no lock step to press."""
        self.client.post(f"/api/v1/payroll/runs/{run_id}",
                         {"action": "submit"}, format="json")
        self.client.force_authenticate(self.pm)
        self.client.post(f"/api/v1/payroll/runs/{run_id}",
                         {"action": "verify"}, format="json")
        self.client.force_authenticate(self.director)
        self.client.post(f"/api/v1/payroll/runs/{run_id}",
                         {"action": "approve"}, format="json")
        self.client.force_authenticate(self.hr)

    def test_lock_posts_labour_cost(self):
        run = self.client.post("/api/v1/payroll/runs", {
            "site_id": self.site.id, "year": 2026, "month": 5,
            "working_days": 31}, format="json").data
        self._approve_chain(run["id"])
        r = self.client.get(f"/api/v1/payroll/runs/{run['id']}")
        self.assertEqual(r.data["status"], "LOCKED")
        posted = self.CostPosting.objects.filter(
            site=self.site, source="STAFF", staff_year=2026, staff_month=5)
        self.assertTrue(posted.exists())
        # gross for a full month = full basic 6200
        self.assertEqual(float(sum(p.amount for p in posted)), 6200.0)

    def test_locked_line_is_immutable(self):
        run = self.client.post("/api/v1/payroll/runs", {
            "site_id": self.site.id, "year": 2026, "month": 5,
            "working_days": 31}, format="json").data
        line_id = run["lines"][0]["id"]
        self._approve_chain(run["id"])
        r = self.client.patch(f"/api/v1/payroll/lines/{line_id}",
                             {"allowance": 100}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_report_and_payslip_pdf(self):
        run = self.client.post("/api/v1/payroll/runs", {
            "site_id": self.site.id, "year": 2026, "month": 5,
            "working_days": 31}, format="json").data
        line_id = run["lines"][0]["id"]
        r = self.client.get(f"/api/v1/payroll/runs/{run['id']}/report.pdf")
        p = self.client.get(f"/api/v1/payroll/lines/{line_id}/payslip.pdf")
        # 200 with a PDF, or 503 if WeasyPrint is absent on this box
        for resp in (r, p):
            self.assertIn(resp.status_code, (200, 503))
            if resp.status_code == 200:
                self.assertEqual(resp["Content-Type"], "application/pdf")
                self.assertTrue(resp.content[:4] == b"%PDF")


class GenerateMonthTests(TestCase):
    def setUp(self):
        from datetime import date

        from .models import (EmployeeSiteAllocation, TimesheetMonth)
        self.hr = make_user("hr1", User.Role.HO_HR)
        self.cat = ManpowerCategory.objects.create(
            list_type="DPR", grp="LABOUR", name="Mason", sort_order=10)
        self.locked = Site.objects.create(code="VKR", name="Vakkaru",
                                          status=Site.Status.ACTIVE)
        self.open_site = Site.objects.create(code="SJR", name="Soneva Jani",
                                             status=Site.Status.ACTIVE)
        self.ho = Site.objects.create(code="MLE", name="Head Office",
                                      status=Site.Status.ACTIVE,
                                      is_head_office=True)
        for i, site in enumerate((self.locked, self.open_site, self.ho), 1):
            e = Employee.objects.create(emp_no=f"EMP-000{i}", full_name=f"W{i}",
                                        job_category=self.cat,
                                        basic_pay=6000, currency="MVR")
            EmployeeSiteAllocation.objects.create(employee=e, site=site,
                                                  from_date=date(2026, 1, 1))
        self.usd = Employee.objects.create(emp_no="EMP-0009", full_name="Mgr",
                                           job_category=self.cat,
                                           basic_pay=2000, currency="USD")
        EmployeeSiteAllocation.objects.create(employee=self.usd,
                                              site=self.locked,
                                              from_date=date(2026, 1, 1))
        TimesheetMonth.objects.create(site=self.locked, year=2026, month=5,
                                      status="LOCKED")
        TimesheetMonth.objects.create(site=self.ho, year=2026, month=5,
                                      status="LOCKED")
        self.client = APIClient()
        self.client.force_authenticate(self.hr)

    def _lock(self, site):
        from .models import TimesheetMonth
        TimesheetMonth.objects.get_or_create(site=site, year=2026, month=5,
                                             defaults={"status": "LOCKED"})

    def test_blocked_until_every_site_locked(self):
        # SJR is still open -> generation is blocked and lists it
        r = self.client.post("/api/v1/payroll/generate",
                             {"year": 2026, "month": 5}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["unlocked"], ["SJR"])

    def test_generate_all_sites_when_locked(self):
        self._lock(self.open_site)  # now every staffed site is locked
        r = self.client.post("/api/v1/payroll/generate",
                             {"year": 2026, "month": 5}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        made = {c["site"] for c in r.data["created"]}
        # one combined MVR run + one combined USD run — all sites in each
        self.assertEqual(made, {"MVR — all sites", "USD — all sites"})
        from .models import PayrollLine, PayrollRun
        mvr = PayrollRun.objects.get(site__isnull=True, currency="MVR")
        sites = set(PayrollLine.objects.filter(run=mvr)
                    .values_list("site__code", flat=True))
        self.assertEqual(sites, {"VKR", "SJR", "MLE"})  # grouped site-wise

    def test_generate_month_is_idempotent(self):
        self._lock(self.open_site)
        self.client.post("/api/v1/payroll/generate",
                        {"year": 2026, "month": 5}, format="json")
        r = self.client.post("/api/v1/payroll/generate",
                            {"year": 2026, "month": 5}, format="json")
        self.assertEqual(len(r.data["created"]), 0)
        reasons = {s["reason"] for s in r.data["skipped"]}
        self.assertIn("already generated", reasons)

    def test_hr_can_lock_attendance(self):
        r = self.client.post(
            f"/api/v1/timesheets/{self.open_site.id}/2026/5/lock", {},
            format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["status"], "LOCKED")


class FridayPrefillTests(TestCase):
    def setUp(self):
        from datetime import date

        from .models import (Attendance, EmployeeSiteAllocation)
        self.hr = make_user("hr1", User.Role.HO_HR)
        self.site = Site.objects.create(code="VKR", name="Vakkaru",
                                        status=Site.Status.ACTIVE)
        self.emp = Employee.objects.create(emp_no="EMP-0001", full_name="A",
                                           basic_pay=6000, currency="MVR")
        EmployeeSiteAllocation.objects.create(employee=self.emp, site=self.site,
                                              from_date=date(2026, 1, 1))
        # May 2026: 1st is Friday; mark it PRESENT (a worked rest day)
        self.friday = date(2026, 5, 1)
        assert self.friday.isoweekday() == 5
        Attendance.objects.create(employee=self.emp, site=self.site,
                                  day=self.friday, remark="PRESENT")
        # a normal absent day (Sat 2 May)
        Attendance.objects.create(employee=self.emp, site=self.site,
                                  day=date(2026, 5, 2), remark="ABSENT")
        # ...and the rest of the month worked. Unmarked working days are no
        # longer paid (owner 2026-08-14), so the register has to say so.
        for d in range(3, 32):
            day = date(2026, 5, d)
            if day.isoweekday() == 5:
                continue                      # the other Fridays stay blank
            Attendance.objects.create(employee=self.emp, site=self.site,
                                      day=day, remark="PRESENT")
        self.client = APIClient()
        self.client.force_authenticate(self.hr)

    def test_friday_present_prefills_fridays_worked(self):
        from core import payroll
        run = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=5, working_days=31, actor=self.hr)
        line = run.lines.get(employee=self.emp)
        self.assertEqual(line.fridays_worked, 1)     # the worked Friday
        self.assertEqual(float(line.days_worked), 30.0)  # 31 - 1 absent

    def test_register_shows_friday_code_and_totals(self):
        r = self.client.get(
            f"/api/v1/attendance/register?site={self.site.id}&year=2026&month=5")
        self.assertEqual(r.status_code, 200, r.data)
        row = r.data["rows"][0]
        self.assertEqual(row["days"]["1"], "F")   # Friday worked
        self.assertEqual(row["days"]["2"], "A")   # absent
        self.assertEqual(row["fridays"], 1)
        self.assertEqual(row["absent"], 1)
        self.assertEqual(r.data["totals"]["fridays"], 1)

    def test_rest_day_off_clears_record(self):
        # marking OFF on the Friday removes the record
        r = self.client.put("/api/v1/attendance/bulk", {
            "site": self.site.id, "date": "2026-05-01",
            "rows": [{"employee_id": self.emp.id, "remark": "OFF"}]},
            format="json")
        self.assertEqual(r.status_code, 200, r.data)
        from .models import Attendance
        self.assertFalse(Attendance.objects.filter(
            employee=self.emp, day=self.friday).exists())


class PayrollAttendanceReviewTests(TestCase):
    """The pre-run attendance + OT review HR checks before generating."""

    def setUp(self):
        from datetime import date

        from .models import Attendance, EmployeeSiteAllocation, TimesheetMonth
        self.hr = make_user("hr1", User.Role.HO_HR)
        self.pm = make_user("pm1", User.Role.PM)
        self.site = Site.objects.create(code="VKR", name="Vakkaru",
                                        status=Site.Status.ACTIVE)
        self.emp = Employee.objects.create(emp_no="EMP-0001", full_name="Kumar",
                                           basic_pay=6000, currency="MVR")
        EmployeeSiteAllocation.objects.create(employee=self.emp, site=self.site,
                                              from_date=date(2026, 1, 1))
        # Mon 4 May: worked 3h OT; Tue 5 May: absent; Fri 1 May (rest): worked.
        Attendance.objects.create(employee=self.emp, site=self.site,
                                  day=date(2026, 5, 4), remark="PRESENT",
                                  ot_approved=Decimal("3"), ot_approved_by=self.pm)
        Attendance.objects.create(employee=self.emp, site=self.site,
                                  day=date(2026, 5, 5), remark="ABSENT")
        Attendance.objects.create(employee=self.emp, site=self.site,
                                  day=date(2026, 5, 1), remark="PRESENT")
        TimesheetMonth.objects.create(site=self.site, year=2026, month=5,
                                      status="LOCKED")
        self.client = APIClient()
        self.client.force_authenticate(self.hr)

    def test_summary_totals_per_site_and_company_wide(self):
        r = self.client.get(
            "/api/v1/payroll/attendance-summary?year=2026&month=5")
        self.assertEqual(r.status_code, 200, r.data)
        row = next(s for s in r.data["sites"] if s["site_code"] == "VKR")
        self.assertEqual(row["workers"], 1)
        self.assertEqual(row["days_worked"], 1)       # Mon 4 May
        self.assertEqual(row["rest_day_work"], 1)     # Fri 1 May
        self.assertEqual(row["absences"], 1)          # Tue 5 May
        self.assertEqual(float(row["ot_hours"]), 3.0)
        self.assertTrue(row["locked"])
        self.assertEqual(r.data["totals"]["ot_hours"], 3
                         if isinstance(r.data["totals"]["ot_hours"], int)
                         else float(r.data["totals"]["ot_hours"]))
        self.assertTrue(r.data["all_locked"])

    def test_ot_breakdown_lists_days_and_approver(self):
        r = self.client.get("/api/v1/payroll/ot-breakdown?year=2026&month=5")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["worker_count"], 1)
        w = r.data["workers"][0]
        self.assertEqual(w["emp_no"], "EMP-0001")
        self.assertEqual(float(w["total_ot"]), 3.0)
        self.assertEqual(len(w["days"]), 1)
        self.assertEqual(w["days"][0]["day"], "2026-05-04")
        self.assertEqual(w["days"][0]["approved_by"], self.pm.full_name)

    def test_review_is_hr_finance_admin_only(self):
        self.client.force_authenticate(self.pm)
        self.assertEqual(self.client.get(
            "/api/v1/payroll/attendance-summary?year=2026&month=5").status_code,
            403)


class SubcontractorPayrollExclusionTests(TestCase):
    """Acceptance #2 — a subcontract worker is structurally excluded from
    payroll and absent from the HR register (subcontractor module Phase 1)."""

    def setUp(self):
        from .models import (EmployeeSiteAllocation, PayrollLine, PayrollRun,
                             Subcontractor, TimesheetMonth)
        self.PayrollLine, self.PayrollRun = PayrollLine, PayrollRun
        self.hr = make_user("hr1", User.Role.HO_HR)
        self.site = Site.objects.create(code="VKR", name="Vakkaru",
                                        status=Site.Status.ACTIVE)
        TimesheetMonth.objects.create(site=self.site, year=2026, month=5,
                                      status="LOCKED")
        self.mason = ManpowerCategory.objects.create(
            list_type="DPR", grp="LABOUR", name="Mason", sort_order=10)
        self.sub = Subcontractor.objects.create(
            site=self.site, name="Alif Gang", status="APPROVED")
        self.direct = Employee.objects.create(
            emp_no="EMP-0001", full_name="Direct", job_category=self.mason,
            basic_pay=Decimal("6000"), currency="MVR")
        self.subw = Employee.objects.create(
            emp_no="EMP-0002", full_name="SubWorker", job_category=self.mason,
            currency="MVR", engagement_type="SUBCONTRACT", subcontractor=self.sub)
        for e in (self.direct, self.subw):
            EmployeeSiteAllocation.objects.create(
                employee=e, site=self.site, from_date=date(2026, 1, 1))
        self.client = APIClient()
        self.client.force_authenticate(self.hr)

    def test_manager_excludes_subcontract(self):
        ids = set(Employee.objects.payroll_eligible()
                  .values_list("id", flat=True))
        self.assertIn(self.direct.id, ids)
        self.assertNotIn(self.subw.id, ids)

    def _run(self):
        r = self.client.post("/api/v1/payroll/runs", {
            "site_id": self.site.id, "currency": "MVR",
            "year": 2026, "month": 5, "working_days": 31}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        return self.PayrollRun.objects.get(
            site=self.site, currency="MVR", year=2026, month=5)

    def test_payroll_run_has_no_line_for_subcontract(self):
        run = self._run()
        lines = self.PayrollLine.objects.filter(run=run)
        self.assertTrue(lines.filter(employee=self.direct).exists())
        self.assertFalse(lines.filter(employee=self.subw).exists())

    def test_forcing_a_line_for_a_subcontract_worker_raises(self):
        run = self._run()
        with self.assertRaises(ValueError):
            self.PayrollLine.objects.create(run=run, employee=self.subw,
                                            basic_pay=0)

    def test_hr_register_omits_subcontract_unless_opted_in(self):
        data = self.client.get("/api/v1/employees").data
        rows = data.get("results", data) if isinstance(data, dict) else data
        nos = {r["emp_no"] for r in rows}
        self.assertIn("EMP-0001", nos)
        self.assertNotIn("EMP-0002", nos)
        data2 = self.client.get("/api/v1/employees?include_subcontract=1").data
        rows2 = data2.get("results", data2) if isinstance(data2, dict) else data2
        self.assertIn("EMP-0002", {r["emp_no"] for r in rows2})


class FridayOtPolicyTests(TestCase):
    """A worked Friday pays 12h × the worker's OT rate — not a day of basic
    (owner 2026-08-12). Workers with no OT rate earn nothing extra for it,
    and OT hours recorded on the Friday itself are never paid twice."""

    def setUp(self):
        from .models import (Attendance, EmployeeSiteAllocation,
                             ManpowerCategory, OvertimeRate)
        self.hr = make_user("fri_hr", User.Role.HO_HR)
        self.site = Site.objects.create(code="FRI", name="Friday Isle",
                                        status=Site.Status.ACTIVE)
        self.cat = ManpowerCategory.objects.create(
            list_type="DPR", grp="LABOUR", name="Mason", sort_order=10)
        OvertimeRate.objects.create(category=self.cat, currency="MVR",
                                    rate_per_hour=Decimal("25"),
                                    applies_by_default=True)
        self.emp = Employee.objects.create(
            emp_no="EMP-9001", full_name="OT Worker", basic_pay=6200,
            currency="MVR", job_category=self.cat)
        self.plain = Employee.objects.create(
            emp_no="EMP-9002", full_name="No OT Worker", basic_pay=6200,
            currency="MVR")                       # no category → no OT rate
        for e in (self.emp, self.plain):
            EmployeeSiteAllocation.objects.create(
                employee=e, site=self.site, from_date=date(2026, 1, 1))
            # Friday 1 May 2026 worked, with 3h OT also recorded on it
            Attendance.objects.create(employee=e, site=self.site,
                                      day=date(2026, 5, 1), remark="PRESENT",
                                      ot_approved=Decimal("3"))
            # a normal working day with 2h OT
            Attendance.objects.create(employee=e, site=self.site,
                                      day=date(2026, 5, 4), remark="PRESENT",
                                      ot_approved=Decimal("2"))

    def test_friday_pays_twelve_hours_at_the_ot_rate(self):
        from core import payroll
        run = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=5, working_days=31, actor=self.hr)
        line = run.lines.get(employee=self.emp)
        self.assertEqual(line.fridays_worked, 1)
        # the Friday's own 3h OT is excluded — only the working day's 2h count
        self.assertEqual(float(line.ot_hours), 2.0)
        m = payroll.compute_line(line)
        self.assertEqual(float(m["friday_pay"]), 300.0)      # 12 × 25
        self.assertEqual(float(m["ot_pay"]), 50.0)           # 2 × 25

    def test_worker_without_an_ot_rate_gets_nothing_for_friday(self):
        from core import payroll
        run = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=5, working_days=31, actor=self.hr)
        line = run.lines.get(employee=self.plain)
        self.assertEqual(line.fridays_worked, 1)
        self.assertEqual(float(line.ot_rate), 0.0)
        m = payroll.compute_line(line)
        self.assertEqual(float(m["friday_pay"]), 0.0)

    def test_hours_come_from_the_company_parameter(self):
        from core import payroll
        from .models import CompanyParameter
        CompanyParameter.objects.update_or_create(
            key="friday_ot_hours", defaults={"value": "8"})
        run = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=5, working_days=31, actor=self.hr)
        line = run.lines.get(employee=self.emp)
        self.assertEqual(float(payroll.compute_line(line)["friday_pay"]),
                         200.0)                                  # 8 × 25


class PayrollRefreshTests(TestCase):
    """A draft run can be re-pulled from attendance / rates / policy until it
    is locked (owner 2026-08-12: the Friday policy changed after BVR's July
    run was generated, and sites are re-checking attendance)."""

    def setUp(self):
        from .models import (Attendance, EmployeeSiteAllocation,
                             ManpowerCategory, OvertimeRate)
        self.hr = make_user("rf_hr", User.Role.HO_HR)
        self.site = Site.objects.create(code="RFS", name="Refresh Isle",
                                        status=Site.Status.ACTIVE)
        self.cat = ManpowerCategory.objects.create(
            list_type="DPR", grp="LABOUR", name="Mason", sort_order=10)
        OvertimeRate.objects.create(category=self.cat, currency="MVR",
                                    rate_per_hour=Decimal("25"),
                                    applies_by_default=True)
        self.emp = Employee.objects.create(
            emp_no="EMP-7001", full_name="Worker One", basic_pay=6200,
            currency="MVR", job_category=self.cat)
        EmployeeSiteAllocation.objects.create(
            employee=self.emp, site=self.site, from_date=date(2026, 1, 1))
        Attendance.objects.create(employee=self.emp, site=self.site,
                                  day=date(2026, 5, 4), remark="PRESENT",
                                  ot_approved=Decimal("2"))
        self.client = APIClient()
        self.client.force_authenticate(self.hr)

    def _run(self):
        from core import payroll
        return payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                    month=5, working_days=31, actor=self.hr)

    def test_refresh_picks_up_corrected_attendance(self):
        from core import payroll
        from .models import Attendance
        run = self._run()
        line = run.lines.get(employee=self.emp)
        self.assertEqual(float(line.ot_hours), 2.0)
        # the site corrects the day and adds a worked Friday
        Attendance.objects.filter(employee=self.emp,
                                  day=date(2026, 5, 4)).update(
            ot_approved=Decimal("5"))
        Attendance.objects.create(employee=self.emp, site=self.site,
                                  day=date(2026, 5, 1), remark="PRESENT")
        summary, err = payroll.refresh_run(run, self.hr)
        self.assertIsNone(err)
        line.refresh_from_db()
        self.assertEqual(float(line.ot_hours), 5.0)
        self.assertEqual(line.fridays_worked, 1)
        self.assertIn("EMP-7001", summary["changed"])
        self.assertEqual(float(payroll.compute_line(line)["friday_pay"]),
                         300.0)                       # 12h × 25

    def test_refresh_keeps_manual_allowance_but_rereads_the_penalty(self):
        """The allowance is HR's own entry; the penalty is derived from
        approved worker fines, so a typed one does not survive a refresh
        (owner 2026-09-29)."""
        from core import payroll
        run = self._run()
        line = run.lines.get(employee=self.emp)
        line.allowance, line.penalty = Decimal("1500"), Decimal("200")
        line.save()
        payroll.refresh_run(run, self.hr)
        line.refresh_from_db()
        self.assertEqual(line.allowance, Decimal("1500.00"))
        self.assertEqual(line.penalty, Decimal("0.00"))

    def test_refresh_adds_a_newly_eligible_worker(self):
        from core import payroll
        from .models import EmployeeSiteAllocation
        run = self._run()
        newbie = Employee.objects.create(
            emp_no="EMP-7002", full_name="Late Joiner", basic_pay=5000,
            currency="MVR", job_category=self.cat)
        EmployeeSiteAllocation.objects.create(
            employee=newbie, site=self.site, from_date=date(2026, 5, 1))
        summary, err = payroll.refresh_run(run, self.hr)
        self.assertIsNone(err)
        self.assertIn("EMP-7002", summary["added"])
        self.assertTrue(run.lines.filter(employee=newbie).exists())

    def test_refresh_reports_but_keeps_an_ineligible_line(self):
        from core import payroll
        run = self._run()
        self.emp.is_active = False
        self.emp.save(update_fields=["is_active"])
        summary, err = payroll.refresh_run(run, self.hr)
        self.assertEqual(summary["no_longer_eligible"], ["EMP-7001"])
        self.assertTrue(run.lines.filter(employee=self.emp).exists())

    def test_a_worker_moved_to_usd_comes_off_the_mvr_run(self):
        """He is not a leaver — he has moved runs. USD staff are paid on the
        separate combined USD run, so his line here is a phantom that survived
        every refresh because he HAD worked the month (owner 2026-09-02,
        EMP-0600 on SJR July). With no overtime there is nothing of his left
        to pay in rufiyaa."""
        from core import payroll
        from .models import Attendance
        run = self._run()
        self.assertTrue(run.lines.filter(employee=self.emp).exists())
        Attendance.objects.filter(employee=self.emp).update(ot_approved=None)
        self.emp.currency = "USD"
        self.emp.save(update_fields=["currency"])
        summary, err = payroll.refresh_run(run, self.hr)
        self.assertIsNone(err, err)
        self.assertFalse(run.lines.filter(employee=self.emp).exists())
        self.assertIn("EMP-7001", summary["removed"])

    def test_a_usd_worker_with_no_rufiyaa_rate_is_never_added_here(self):
        """His overtime is recorded but his category carries no rufiyaa rate,
        so there is nothing to pay him here — and above all his USD salary
        must not be created as a rufiyaa line (owner 2026-09-05)."""
        from core import payroll
        from .models import OvertimeRate
        run = self._run()
        run.lines.all().delete()                   # he must be re-added, or not
        OvertimeRate.objects.filter(category=self.cat).delete()
        self.emp.currency = "USD"
        self.emp.save(update_fields=["currency"])
        summary, err = payroll.refresh_run(run, self.hr)
        self.assertIsNone(err, err)
        self.assertEqual(summary["added"], [])
        self.assertFalse(run.lines.filter(employee=self.emp).exists())

    def test_a_usd_worker_is_re_added_for_overtime_alone(self):
        """Re-added from scratch he is still overtime-only — no basic."""
        from core import payroll
        run = self._run()
        run.lines.all().delete()
        self.emp.currency = "USD"
        self.emp.save(update_fields=["currency"])
        summary, err = payroll.refresh_run(run, self.hr)
        self.assertIsNone(err, err)
        self.assertEqual(summary["added"], ["EMP-7001"])
        line = run.lines.get(employee=self.emp)
        self.assertEqual((line.basic_pay, line.days_worked, line.ot_hours),
                         (Decimal("0"), Decimal("0"), Decimal("2")))

    def test_a_usd_worker_keeps_his_overtime_line_but_not_his_basic(self):
        """The other half of the same rule (owner 2026-09-05): his salary is
        USD and belongs on the combined run, but the overtime he worked beside
        the rufiyaa crew is rufiyaa and is paid here — as overtime alone."""
        from core import payroll
        run = self._run()
        self.emp.currency = "USD"                  # keeps his 2 approved hours
        self.emp.save(update_fields=["currency"])
        summary, err = payroll.refresh_run(run, self.hr)
        self.assertIsNone(err, err)
        line = run.lines.get(employee=self.emp)
        self.assertEqual((line.basic_pay, line.days_worked, line.fridays_worked),
                         (Decimal("0"), Decimal("0"), 0))
        self.assertEqual((line.ot_hours, line.ot_rate),
                         (Decimal("2"), Decimal("25")))
        money = payroll.compute_line(line)
        self.assertEqual((money["earned_basic"], money["ot_pay"]),
                         (Decimal("0.00"), Decimal("50.00")))

    def test_a_usd_worker_shows_the_rufiyaa_rate_he_is_paid(self):
        """EMP-0060 (2026-09-28): his category pays MVR 25/h and the run pays
        him it, but the employee page asked for his USD rate and said
        "no overtime". Screens read ot_terms(): the rate and its currency."""
        self.emp.currency = "USD"
        self.emp.save(update_fields=["currency"])
        self.assertEqual(self.emp.ot_rate(), Decimal("0"))
        self.assertEqual(self.emp.ot_terms(), (Decimal("25"), "MVR"))
        self.emp.usd_basic_pay = Decimal("900")          # split pay: own terms
        self.emp.employment_type = "PERMANENT"
        self.emp.currency = "MVR"
        self.assertEqual(self.emp.ot_terms(), (Decimal("25"), "MVR"))

    def test_a_line_with_hr_money_on_it_is_never_dropped(self):
        """HR's own entry is theirs to withdraw, not ours."""
        from core import payroll
        from .models import Attendance
        run = self._run()
        line = run.lines.get(employee=self.emp)
        line.allowance = Decimal("500")
        line.save(update_fields=["allowance"])
        # No overtime, so moving him to USD leaves him nothing to be paid
        # here at all (see the two tests below).
        Attendance.objects.filter(employee=self.emp).update(ot_approved=None)
        self.emp.currency = "USD"
        self.emp.save(update_fields=["currency"])
        summary, _ = payroll.refresh_run(run, self.hr)
        self.assertTrue(run.lines.filter(employee=self.emp).exists())
        self.assertEqual(summary["no_longer_eligible"], ["EMP-7001"])

    def test_a_split_pay_worker_stays_on_both_runs(self):
        """Split pay is meant to appear on the MVR run and the USD one."""
        from core import payroll
        run = self._run()
        self.emp.usd_basic_pay = Decimal("900")
        self.emp.employment_type = "PERMANENT"
        self.emp.save(update_fields=["usd_basic_pay", "employment_type"])
        summary, _ = payroll.refresh_run(run, self.hr)
        self.assertTrue(run.lines.filter(employee=self.emp).exists())

    def test_a_leaver_who_worked_the_month_still_keeps_his_line(self):
        """The rule this sits beside, unchanged: deactivating someone must not
        delete the days he actually worked."""
        from core import payroll
        run = self._run()
        self.emp.is_active = False
        self.emp.save(update_fields=["is_active"])
        summary, _ = payroll.refresh_run(run, self.hr)
        self.assertTrue(run.lines.filter(employee=self.emp).exists())
        self.assertEqual(summary["no_longer_eligible"], ["EMP-7001"])

    def test_locked_run_refuses_refresh(self):
        from core import payroll
        run = self._run()
        run.status = "LOCKED"
        run.save(update_fields=["status"])
        summary, err = payroll.refresh_run(run, self.hr)
        self.assertIsNone(summary)
        self.assertIn("locked", err.lower())

    def test_refresh_endpoint(self):
        run = self._run()
        r = self.client.post(f"/api/v1/payroll/runs/{run.id}",
                             {"action": "refresh"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertIn("refresh", r.data)


class PayrollReportFridayColumnTests(TestCase):
    """The register has no Friday-money column, so Friday pay is folded into
    the allowance column — otherwise the printed columns don't add up to
    Gross (owner 2026-08-12)."""

    def setUp(self):
        from .models import (Attendance, EmployeeSiteAllocation,
                             ManpowerCategory, OvertimeRate)
        self.hr = make_user("rep_hr", User.Role.HO_HR)
        self.site = Site.objects.create(code="REP", name="Report Isle",
                                        status=Site.Status.ACTIVE)
        cat = ManpowerCategory.objects.create(
            list_type="DPR", grp="LABOUR", name="Mason", sort_order=10)
        OvertimeRate.objects.create(category=cat, currency="MVR",
                                    rate_per_hour=Decimal("25"),
                                    applies_by_default=True)
        self.emp = Employee.objects.create(
            emp_no="EMP-6001", full_name="Fri Worker", basic_pay=6200,
            currency="MVR", job_category=cat)
        EmployeeSiteAllocation.objects.create(
            employee=self.emp, site=self.site, from_date=date(2026, 1, 1))
        Attendance.objects.create(employee=self.emp, site=self.site,
                                  day=date(2026, 5, 1), remark="PRESENT")
        self.client = APIClient()
        self.client.force_authenticate(self.hr)

    def test_allowance_column_carries_friday_pay(self):
        from core import payroll
        run = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=5, working_days=31, actor=self.hr)
        line = run.lines.get(employee=self.emp)
        line.allowance = Decimal("500")
        line.save()
        money = payroll.compute_line(line)
        self.assertEqual(float(money["friday_pay"]), 300.0)      # 12h × 25
        from core.views_payroll import _line_info
        info = _line_info(line)
        # the register adds friday_pay into allowance, so the printed
        # Earned + Allow. + OT pay reconciles with Gross
        shown_allow = Decimal(info["allowance"]) + Decimal(info["friday_pay"])
        self.assertEqual(float(shown_allow), 800.0)              # 500 + 300
        self.assertEqual(
            float(Decimal(info["earned_basic"]) + shown_allow
                  + Decimal(info["ot_pay"])), float(info["gross"]))


class PayrollVerificationTests(TestCase):
    """Draft salary verification (owner 2026-08-12): HR submits, the site PM
    verifies their own site, the PD approves, and only then may HR lock."""

    def setUp(self):
        from .models import (EmployeeSiteAllocation, ManpowerCategory,
                             SitePmHistory, TimesheetMonth)
        self.hr = make_user("v_hr", User.Role.HO_HR)
        self.site = Site.objects.create(code="VER", name="Verify Isle",
                                        status=Site.Status.ACTIVE)
        TimesheetMonth.objects.create(site=self.site, year=2026, month=5,
                                      status="LOCKED")
        self.pm = make_user("v_pm", User.Role.PM, site=self.site)
        SitePmHistory.objects.create(site=self.site, pm_user=self.pm,
                                     from_date=date(2026, 1, 1))
        self.other_pm = make_user("v_pm2", User.Role.PM)
        self.pd = make_user("v_pd", User.Role.DIRECTOR)
        cat = ManpowerCategory.objects.create(list_type="DPR", grp="LABOUR",
                                              name="Mason", sort_order=10)
        self.emp = Employee.objects.create(
            emp_no="EMP-5001", full_name="Verify Worker", job_category=cat,
            basic_pay=Decimal("6200"), currency="MVR")
        EmployeeSiteAllocation.objects.create(
            employee=self.emp, site=self.site, from_date=date(2026, 1, 1))
        # A register, so the run has real money on it — an approval now raises
        # a PYR for the net, and there is no net without days.
        from .models import Attendance
        for d in range(1, 32):
            day = date(2026, 5, d)
            if day.isoweekday() not in self.site.working_days:
                continue
            Attendance.objects.create(employee=self.emp, site=self.site,
                                      day=day, remark="PRESENT",
                                      normal_hours=8)
        self.client = APIClient()
        self.client.force_authenticate(self.hr)
        self.run = self.client.post("/api/v1/payroll/runs", {
            "site_id": self.site.id, "year": 2026, "month": 5,
            "working_days": 31}, format="json").data
        self.rid = self.run["id"]

    def _post(self, user, action, **body):
        self.client.force_authenticate(user)
        return self.client.post(f"/api/v1/payroll/runs/{self.rid}",
                                {"action": action, **body}, format="json")

    def test_the_directors_approval_locks_the_run_and_raises_the_pyr(self):
        """Approval is the last decision, so it is also the last button: the
        run locks and the payment goes to Finance without anyone remembering
        to press anything (owner 2026-08-15)."""
        self.assertEqual(self.run["status"], "DRAFT")
        self.assertEqual(self._post(self.hr, "submit").data["status"],
                         "PM_REVIEW")
        self.assertEqual(self._post(self.pm, "verify").data["status"],
                         "PD_REVIEW")
        r = self._post(self.pd, "approve")
        self.assertEqual(r.data["status"], "LOCKED")
        self.assertEqual(r.data["verified_by"], self.pm.full_name)
        self.assertEqual(r.data["approved_by"], self.pd.full_name)
        self.assertTrue(r.data["pyr_ref"].startswith("PYR-"))
        from .models import Document, PayrollRun
        doc = Document.objects.get(ref=r.data["pyr_ref"])
        pr = doc.payment_request
        self.assertEqual(doc.status, "DIRECTOR_APPROVED")   # straight to Finance
        self.assertTrue(pr.is_capitalized)   # the run books the cost, not this
        self.assertEqual(pr.origin, "FINANCE")
        run = PayrollRun.objects.get(pk=self.rid)
        net = sum(payroll.compute_line(l)["net"] for l in run.lines.all())
        self.assertEqual(pr.amount_requested, net)

    def test_there_is_no_lock_button_left_to_press(self):
        self.client.force_authenticate(self.hr)
        r = self.client.post(f"/api/v1/payroll/runs/{self.rid}", {},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("automatic", r.data["detail"])

    def test_only_the_sites_own_pm_may_verify(self):
        self._post(self.hr, "submit")
        self.assertEqual(self._post(self.other_pm, "verify").status_code, 403)
        self.assertEqual(self._post(self.pm, "verify").data["status"],
                         "PD_REVIEW")

    def test_pm_cannot_approve_as_the_director(self):
        self._post(self.hr, "submit")
        self._post(self.pm, "verify")
        self.assertEqual(self._post(self.pm, "approve").status_code, 403)

    def test_return_needs_a_reason_and_clears_signoffs(self):
        self._post(self.hr, "submit")
        self._post(self.pm, "verify")
        self.assertEqual(self._post(self.pd, "return").status_code, 400)
        r = self._post(self.pd, "return", reason="OT hours look wrong")
        self.assertEqual(r.data["status"], "RETURNED")
        self.assertIsNone(r.data["verified_by"])
        self.assertEqual(r.data["return_reason"], "OT hours look wrong")

    def test_editing_a_line_sends_it_back_to_draft(self):
        """Before the Director signs. After he does the run is locked, and
        the way in is to reopen it — see PayrollReopenTests."""
        self._post(self.hr, "submit")
        self._post(self.pm, "verify")
        self.client.force_authenticate(self.hr)
        line_id = self.run["lines"][0]["id"]
        self.client.patch(f"/api/v1/payroll/lines/{line_id}",
                          {"allowance": 500}, format="json")
        d = self.client.get(f"/api/v1/payroll/runs/{self.rid}").data
        self.assertEqual(d["status"], "DRAFT")
        self.assertIsNone(d["verified_by"])      # the sign-off is void

    def test_pm_and_pd_can_open_the_run_they_must_verify(self):
        self._post(self.hr, "submit")
        self.client.force_authenticate(self.pm)
        self.assertEqual(
            self.client.get(f"/api/v1/payroll/runs/{self.rid}").status_code, 200)
        self.client.force_authenticate(self.pd)
        self.assertEqual(
            self.client.get(f"/api/v1/payroll/runs/{self.rid}").status_code, 200)
        self.client.force_authenticate(self.other_pm)
        self.assertEqual(
            self.client.get(f"/api/v1/payroll/runs/{self.rid}").status_code, 403)

    def test_usd_run_skips_the_pm_and_goes_to_the_director(self):
        from core import payroll
        run = payroll.generate_run(site=None, currency="USD", year=2026,
                                   month=6, working_days=30, actor=self.hr)
        r, err = payroll.set_run_status(run, "submit", self.hr)
        self.assertIsNone(err)
        self.assertEqual(r.status, "PD_REVIEW")

    def test_pending_queue_shows_the_run_to_pm_then_pd(self):
        self._post(self.hr, "submit")
        self.client.force_authenticate(self.pm)
        groups = self.client.get("/api/v1/approvals/pending").data["groups"]
        self.assertTrue(any("verify" in g["title"].lower() for g in groups))
        self._post(self.pm, "verify")
        self.client.force_authenticate(self.pd)
        groups = self.client.get("/api/v1/approvals/pending").data["groups"]
        self.assertTrue(any("salary" in g["title"].lower() for g in groups))

    def test_queue_row_carries_the_run_id(self):
        """A run isn't a Document, so its `ref` can't be opened by the document
        viewer — PMs got "Not found." until the row carried the id (owner
        2026-08-12). The id is also what keeps two sites' same-month runs from
        colliding in the list."""
        self._post(self.hr, "submit")
        self.client.force_authenticate(self.pm)
        groups = self.client.get("/api/v1/approvals/pending").data["groups"]
        rows = [i for g in groups for i in g["items"]
                if i["doc_type"] == "PAY"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["run_id"], self.rid)
        # and that id opens the run the PM was sent to verify
        self.assertEqual(self.client.get(
            f"/api/v1/payroll/runs/{rows[0]['run_id']}").status_code, 200)

    def test_two_sites_same_month_are_distinguishable(self):
        """Same label, different rows — the UI keys on run_id, so both must be
        present and separable."""
        from core import payroll
        other = Site.objects.create(code="ZZZ", name="Other site",
                                    status=Site.Status.ACTIVE)
        SitePmHistory.objects.create(site=other, pm_user=self.pm,
                                     from_date=date(2026, 1, 1))
        # same period as the fixture run, which is what makes the labels clash
        run2 = payroll.generate_run(site=other, currency="MVR", year=2026,
                                    month=5, working_days=31, actor=self.hr)
        payroll.set_run_status(run2, "submit", self.hr)
        self._post(self.hr, "submit")
        self.client.force_authenticate(self.pm)
        groups = self.client.get("/api/v1/approvals/pending").data["groups"]
        rows = [i for g in groups for i in g["items"]
                if i["doc_type"] == "PAY"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(len({r["ref"] for r in rows}), 1)      # same label…
        self.assertEqual(len({r["run_id"] for r in rows}), 2)   # …distinct ids


class PaidWindowTests(TestCase):
    """Joining, leaving and transferring mid-month (owner 2026-08-13).

    Sites reported full salaries paid to workers who joined mid-July, and to
    workers who had not joined until August. Membership of a run used to be
    "whoever is allocated to this site today", which ignored the month
    entirely in both directions.
    """

    def setUp(self):
        from .models import (EmployeeSiteAllocation, ManpowerCategory,
                             TimesheetMonth)
        self.hr = make_user("w_hr", User.Role.HO_HR)
        self.site = Site.objects.create(code="WIN", name="Window Isle",
                                        status=Site.Status.ACTIVE)
        self.other = Site.objects.create(code="WIN2", name="Other Isle",
                                         status=Site.Status.ACTIVE)
        TimesheetMonth.objects.create(site=self.site, year=2026, month=7,
                                      status="LOCKED")
        self.cat = ManpowerCategory.objects.create(
            list_type="DPR", grp="LABOUR", name="Mason", sort_order=10)
        self.alloc = EmployeeSiteAllocation
        self.client = APIClient()
        self.client.force_authenticate(self.hr)

    def _worker(self, emp_no, from_date, to_date=None, join_date=None,
                site=None, mark=True):
        emp = Employee.objects.filter(emp_no=emp_no).first() or (
            Employee.objects.create(
                emp_no=emp_no, full_name=emp_no, job_category=self.cat,
                basic_pay=Decimal("3100"), currency="MVR",
                join_date=join_date))
        self.alloc.objects.create(employee=emp, site=site or self.site,
                                  from_date=from_date, to_date=to_date)
        if mark:
            self._mark(emp, from_date, to_date, join_date, site or self.site)
        return emp

    def _mark(self, emp, from_date, to_date, join_date, site):
        """Give the worker the register their scenario implies.

        These cases are about the *window*, and used to lean on "no
        attendance at all" to mean "no absences". That is no longer the same
        thing: an empty register now pays nothing, because two BVR men were
        each paid a full month on one (owner 2026-08-14). Marking the days the
        scenario says they worked keeps each test testing what it means to.
        """
        from .models import Attendance

        start = max(from_date, date(2026, 7, 1))
        if join_date:
            start = max(start, join_date)
        end = min(to_date or date(2026, 7, 31), date(2026, 7, 31))
        day = start
        while day <= end:
            if day.isoweekday() in site.working_days:
                Attendance.objects.create(employee=emp, site=site, day=day,
                                          remark="PRESENT", normal_hours=8)
            day += timedelta(days=1)

    def _run(self):
        return payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                    month=7, working_days=31, actor=self.hr)

    def _days(self, run, emp_no):
        line = run.lines.filter(employee__emp_no=emp_no).first()
        return None if line is None else float(line.days_worked)

    def test_full_month_worker_gets_the_whole_month(self):
        self._worker("W-FULL", date(2026, 6, 1))
        self.assertEqual(self._days(self._run(), "W-FULL"), 31.0)

    def test_mid_month_joiner_is_pro_rated_from_the_allocation(self):
        """Allocated on the 16th → 16 payable days (16th–31st), not 31."""
        self._worker("W-MID", date(2026, 7, 16))
        self.assertEqual(self._days(self._run(), "W-MID"), 16.0)

    def test_join_date_wins_when_it_is_later_than_the_allocation(self):
        self._worker("W-JD", date(2026, 7, 1), join_date=date(2026, 7, 22))
        self.assertEqual(self._days(self._run(), "W-JD"), 10.0)

    def test_worker_allocated_next_month_is_not_on_this_run(self):
        """The August joiner who was paid for July."""
        self._worker("W-AUG", date(2026, 8, 12))
        self.assertIsNone(self._days(self._run(), "W-AUG"))

    def test_worker_who_joined_the_company_next_month_is_excluded(self):
        self._worker("W-AUGJD", date(2026, 7, 1), join_date=date(2026, 8, 3))
        self.assertIsNone(self._days(self._run(), "W-AUGJD"))

    def test_mid_month_leaver_is_still_paid_for_the_days_worked(self):
        """Previously dropped from the run entirely — paid nothing."""
        emp = self._worker("W-LEFT", date(2026, 7, 1),
                           to_date=date(2026, 7, 10))
        emp.is_active = False           # leavers get deactivated
        emp.save()
        self.assertEqual(self._days(self._run(), "W-LEFT"), 10.0)

    def test_a_transfer_is_paid_whole_by_the_site_he_ends_the_month_at(self):
        """One run, one payslip: the site he is on at the end of the month
        pays the whole of it, his days from the old site included — and the
        old site's run does not list him (owner 2026-10-06). Before this a
        transfer was split 11 + 20 across two runs."""
        self._worker("W-XFER", date(2026, 7, 1), to_date=date(2026, 7, 11))
        self._worker("W-XFER", date(2026, 7, 12), site=self.other)
        here = self._days(self._run(), "W-XFER")
        there_run = payroll.generate_run(site=self.other, currency="MVR",
                                         year=2026, month=7, working_days=31,
                                         actor=self.hr)
        there = self._days(there_run, "W-XFER")
        self.assertEqual((here, there), (None, 31.0))   # one month, once
        line = there_run.lines.get(employee__emp_no="W-XFER")
        self.assertEqual(line.site_id, self.other.id)
        self.assertEqual([(p["site"], p["days"]) for p in line.site_split],
                         [(self.site.id, "11"), (self.other.id, "20")])

    def test_two_open_allocations_are_settled_by_the_register(self):
        """Hired at SFR, added again at RCM, every mark at SFR: the later
        allocation would have made an idle site his pay site (EMP-0316,
        owner 2026-10-06). The register decides."""
        emp = self._worker("W-TWICE", date(2026, 6, 1))        # marks here
        self.alloc.objects.create(employee=emp, site=self.other,
                                  from_date=date(2026, 6, 5))  # never closed
        self.assertEqual(payroll.pay_site_map(2026, 7).get(emp.id),
                         self.site.id)
        self.assertEqual(self._days(self._run(), "W-TWICE"), 31.0)

    def test_the_cost_of_a_transfer_follows_the_days_to_each_site(self):
        """Paid once, costed where the work was done."""
        from .models import CostPosting
        self._worker("W-COST", date(2026, 7, 1), to_date=date(2026, 7, 11))
        self._worker("W-COST", date(2026, 7, 12), site=self.other)
        run = payroll.generate_run(site=self.other, currency="MVR",
                                   year=2026, month=7, working_days=31,
                                   actor=self.hr)
        run.round_to = 0
        run.save()
        payroll.lock_run(run, self.hr)
        posted = {p.site.code: p.amount for p in CostPosting.objects.filter(
            source="STAFF", staff_year=2026, staff_month=7, amount__gt=0)}
        self.assertEqual(posted[self.site.code], Decimal("1100.00"))   # 11/31
        self.assertEqual(posted[self.other.code], Decimal("2000.00"))  # 20/31

    def test_long_gone_worker_with_an_untidied_allocation_stays_out(self):
        emp = self._worker("W-GONE", date(2025, 1, 1))
        emp.is_active = False
        emp.save()
        self.assertIsNone(self._days(self._run(), "W-GONE"))

    def test_refresh_applies_the_same_window_as_generate(self):
        """The two used to keep their own copy of the rule and drifted."""
        self._worker("W-MID2", date(2026, 7, 16))
        run = self._run()
        run.lines.update(days_worked=Decimal("31"))    # pretend a stale line
        summary, err = payroll.refresh_run(run, self.hr)
        self.assertIsNone(err)
        self.assertEqual(self._days(run, "W-MID2"), 16.0)


class RestDayForfeitTests(TestCase):
    """A rest day is unmarked and normally paid as part of the month, but a
    worker absent most of the week has not earned it (owner 2026-08-13:
    "if worker was absent for more than 3 days during the week then his rest
    day will not be counted as pay day"). EMP-0078 drew 8 days' pay for 5
    days of work in July because three unworked Fridays came free."""

    def setUp(self):
        from .models import (Attendance, EmployeeSiteAllocation,
                             ManpowerCategory, TimesheetMonth)
        self.Att = Attendance
        self.hr = make_user("rd_hr", User.Role.HO_HR)
        # Mon-Thu, Sat, Sun — Friday (5) is the rest day, as at SSR.
        self.site = Site.objects.create(code="RST", name="Rest Isle",
                                        status=Site.Status.ACTIVE,
                                        working_days=[1, 2, 3, 4, 6, 7])
        TimesheetMonth.objects.create(site=self.site, year=2026, month=7,
                                      status="LOCKED")
        cat = ManpowerCategory.objects.create(list_type="DPR", grp="LABOUR",
                                              name="Mason", sort_order=10)
        self.emp = Employee.objects.create(
            emp_no="RD-0001", full_name="Rest Worker", job_category=cat,
            basic_pay=Decimal("3100"), currency="MVR")
        EmployeeSiteAllocation.objects.create(
            employee=self.emp, site=self.site, from_date=date(2026, 7, 1))

    def _mark(self, days, remark):
        for d in days:
            self.Att.objects.create(employee=self.emp, site=self.site,
                                    day=date(2026, 7, d), remark=remark,
                                    normal_hours=8)

    def _days(self):
        d, _, _, _ = payroll._attendance_prefill(self.emp, self.site, 2026, 7,
                                                 31)
        return float(d)

    def test_a_good_attender_keeps_the_unworked_rest_day(self):
        """The whole month bar the Fridays — all 31 days paid."""
        fridays = {3, 10, 17, 24, 31}
        self._mark([d for d in range(1, 32) if d not in fridays], "PRESENT")
        self.assertEqual(self._days(), 31.0)

    def test_a_week_with_three_absences_still_keeps_its_rest_day(self):
        """Three is not 'more than three'."""
        fridays = {3, 10, 17, 24, 31}
        self._mark([d for d in range(1, 32) if d not in fridays], "PRESENT")
        self.Att.objects.filter(day__in=[date(2026, 7, d)
                                         for d in (6, 7, 8)]).update(
            remark="ABSENT")
        self.assertEqual(self._days(), 28.0)     # 31 − 3 absences, Friday kept

    def test_a_week_with_four_absences_forfeits_its_rest_day(self):
        fridays = {3, 10, 17, 24, 31}
        self._mark([d for d in range(1, 32) if d not in fridays], "PRESENT")
        self.Att.objects.filter(day__in=[date(2026, 7, d)
                                         for d in (6, 7, 8, 9)]).update(
            remark="ABSENT")
        # 31 − 4 absences − the 10th (that week's unworked Friday)
        self.assertEqual(self._days(), 26.0)

    def test_a_worked_rest_day_is_never_forfeited(self):
        """If he turned up on the Friday it is his, however the week went."""
        fridays = {3, 10, 17, 24, 31}
        self._mark([d for d in range(1, 32) if d not in fridays], "PRESENT")
        self._mark([10], "PRESENT")              # worked that Friday
        self.Att.objects.filter(day__in=[date(2026, 7, d)
                                         for d in (6, 7, 8, 9)]).update(
            remark="ABSENT")
        self.assertEqual(self._days(), 27.0)     # 32 marked − 4 − 1 unworked

    def test_leave_and_sick_do_not_cost_the_rest_day(self):
        """They already cost the day itself; they are not misconduct."""
        fridays = {3, 10, 17, 24, 31}
        self._mark([d for d in range(1, 32) if d not in fridays], "PRESENT")
        self.Att.objects.filter(day__in=[date(2026, 7, d)
                                         for d in (6, 7, 8, 9)]).update(
            remark="LEAVE")
        self.assertEqual(self._days(), 27.0)     # 31 − 4, Friday kept

    def test_the_limit_is_a_company_parameter(self):
        from .models import CompanyParameter
        fridays = {3, 10, 17, 24, 31}
        self._mark([d for d in range(1, 32) if d not in fridays], "PRESENT")
        self.Att.objects.filter(day__in=[date(2026, 7, d)
                                         for d in (6, 7)]).update(
            remark="ABSENT")
        self.assertEqual(self._days(), 29.0)          # 2 absences, Friday kept
        CompanyParameter.objects.update_or_create(
            key="rest_day_absence_limit", defaults={"value": "1"})
        self.assertEqual(self._days(), 28.0)          # now 2 > 1, Friday gone

    def test_the_pm_can_strike_the_rest_day_for_one_worker(self):
        """EMP-0078's case: absent through the week, so no rest day at all —
        the site PM makes that call, not a global threshold (owner
        2026-08-13)."""
        fridays = {3, 10, 17, 24, 31}
        self._mark([d for d in range(1, 32) if d not in fridays], "PRESENT")
        run = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=7, working_days=31, actor=self.hr)
        line = run.lines.get(employee=self.emp)
        self.assertEqual(float(line.days_worked), 31.0)   # 26 marked + 5 rest
        payroll.set_rest_day_revoked(line, True, self.hr)
        line.refresh_from_db()
        self.assertEqual(float(line.days_worked), 26.0)   # the 5 Fridays gone
        self.assertTrue(line.rest_day_revoked)

    def test_a_refresh_does_not_undo_the_pm_decision(self):
        """The reason it is a flag and not a hand-edited day count."""
        fridays = {3, 10, 17, 24, 31}
        self._mark([d for d in range(1, 32) if d not in fridays], "PRESENT")
        run = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=7, working_days=31, actor=self.hr)
        line = run.lines.get(employee=self.emp)
        payroll.set_rest_day_revoked(line, True, self.hr)
        payroll.refresh_run(run, self.hr)
        line.refresh_from_db()
        self.assertEqual(float(line.days_worked), 26.0)
        self.assertTrue(line.rest_day_revoked)

    def test_restoring_puts_the_rest_days_back(self):
        fridays = {3, 10, 17, 24, 31}
        self._mark([d for d in range(1, 32) if d not in fridays], "PRESENT")
        run = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=7, working_days=31, actor=self.hr)
        line = run.lines.get(employee=self.emp)
        payroll.set_rest_day_revoked(line, True, self.hr)
        payroll.set_rest_day_revoked(line, False, self.hr)
        line.refresh_from_db()
        self.assertEqual(float(line.days_worked), 31.0)
        self.assertFalse(line.rest_day_revoked)

    def test_a_locked_run_cannot_be_touched(self):
        fridays = {3, 10, 17, 24, 31}
        self._mark([d for d in range(1, 32) if d not in fridays], "PRESENT")
        run = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=7, working_days=31, actor=self.hr)
        run.status = "LOCKED"
        run.save(update_fields=["status"])
        line = run.lines.get(employee=self.emp)
        _, err = payroll.set_rest_day_revoked(line, True, self.hr)
        self.assertIsNotNone(err)


class RegisterOutranksPaperworkTests(TestCase):
    """The paid window may not throw away a day the site actually marked.

    BVR's July run came back wrong in both directions (owner 2026-08-14):
    twenty-nine workers carried an allocation `from_date` of 2026-07-12 — the
    day the site was loaded into the app, not the day anyone started — so
    eleven worked days vanished off every one of them; and two men with no
    attendance row at all were each paid a full 31 days.
    """

    def setUp(self):
        from .models import (Attendance, EmployeeSiteAllocation,
                             ManpowerCategory)
        self.Att = Attendance
        self.hr = make_user("reg_hr", User.Role.HO_HR)
        # Fri (5) is the rest day.
        self.site = Site.objects.create(code="REG", name="Register Isle",
                                        status=Site.Status.ACTIVE,
                                        working_days=[1, 2, 3, 4, 6, 7])
        self.other = Site.objects.create(code="RG2", name="Register Two",
                                         status=Site.Status.ACTIVE,
                                         working_days=[1, 2, 3, 4, 6, 7])
        self.cat = ManpowerCategory.objects.create(
            list_type="DPR", grp="LABOUR", name="Mason", sort_order=10)
        self.Alloc = EmployeeSiteAllocation

    def _emp(self, no, **kw):
        return Employee.objects.create(
            emp_no=no, full_name=f"Worker {no}", job_category=self.cat,
            basic_pay=Decimal("3100"), currency="MVR", **kw)

    def _mark(self, emp, days, remark="PRESENT", site=None):
        for d in days:
            self.Att.objects.create(employee=emp, site=site or self.site,
                                    day=date(2026, 7, d), remark=remark,
                                    normal_hours=8)

    def _days(self, emp, site=None):
        d, _, _, _ = payroll._attendance_prefill(
            emp, self.site if site is None else site, 2026, 7, 31)
        return float(d)

    def test_a_late_allocation_does_not_erase_days_already_marked(self):
        """The BVR fault: allocated on the 12th, marked from the 1st."""
        e = self._emp("REG-0001")
        self.Alloc.objects.create(employee=e, site=self.site,
                                  from_date=date(2026, 7, 12))
        self._mark(e, [d for d in range(1, 32) if d not in (3, 10, 17, 24, 31)])
        start, end = payroll.paid_window(e, self.site, 2026, 7)
        self.assertEqual((start, end), (date(2026, 7, 1), date(2026, 7, 31)))
        self.assertEqual(self._days(e), 31.0)

    def test_a_join_date_after_the_month_pays_nothing_but_is_reported(self):
        """Sahajalal: join date 1 August, 28 days of July attendance.

        The join date is HR's record and wins on the money (owner 2026-08-15),
        so nothing is paid — but he keeps his place on the run with the clash
        flagged, because dropping him is how this went unnoticed for a month.
        """
        e = self._emp("REG-0002", join_date=date(2026, 8, 1))
        self.Alloc.objects.create(employee=e, site=self.site,
                                  from_date=date(2026, 7, 12))
        self._mark(e, [d for d in range(1, 29) if d not in (3, 10, 17, 24)])
        self.assertEqual(self._days(e), 0.0)
        run = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=7, working_days=31, actor=self.hr)
        self.assertFalse(run.lines.filter(employee=e).exists())
        flagged = payroll.marked_but_unpayable(self.site, "MVR", 2026, 7)
        self.assertIn("REG-0002", [w["emp_no"] for w in flagged],
                      "a worker the register names must be reported, not "
                      "silently dropped")

    def test_an_empty_register_pays_nothing_rather_than_a_full_month(self):
        """EMP-0404 and EMP-0405 drew MVR 16,500 between them on no rows."""
        e = self._emp("REG-0003")
        self.Alloc.objects.create(employee=e, site=self.site,
                                  from_date=date(2026, 7, 1))
        days, ot, fridays, rest = payroll._attendance_prefill(
            e, self.site, 2026, 7, 31)
        self.assertEqual((float(days), float(ot), fridays, rest), (0.0, 0.0, 0, 0))

    def test_a_genuine_transfer_still_splits_between_the_two_sites(self):
        """The case the clamp was built for must survive the widening: the
        register itself stops at the old site and starts at the new one."""
        e = self._emp("REG-0004")
        self.Alloc.objects.create(employee=e, site=self.site,
                                  from_date=date(2026, 7, 1),
                                  to_date=date(2026, 7, 11))
        self.Alloc.objects.create(employee=e, site=self.other,
                                  from_date=date(2026, 7, 12))
        self._mark(e, [d for d in range(1, 12) if d != 3])
        self._mark(e, [d for d in range(12, 32) if d not in (17, 24, 31)],
                   site=self.other)
        self.assertEqual(payroll.paid_window(e, self.site, 2026, 7),
                         (date(2026, 7, 1), date(2026, 7, 11)))
        self.assertEqual(payroll.paid_window(e, self.other, 2026, 7),
                         (date(2026, 7, 12), date(2026, 7, 31)))
        self.assertEqual(self._days(e) + self._days(e, self.other), 31.0)

    def test_a_stray_mark_at_the_old_site_does_not_double_pay_the_month(self):
        """Widening follows the register, so a wrongly-marked day after a
        transfer is visible as days on both runs — but it is one day, not a
        second month."""
        e = self._emp("REG-0005")
        self.Alloc.objects.create(employee=e, site=self.site,
                                  from_date=date(2026, 7, 1),
                                  to_date=date(2026, 7, 11))
        self._mark(e, list(range(1, 12)) + [20])
        self.assertEqual(payroll.paid_window(e, self.site, 2026, 7),
                         (date(2026, 7, 1), date(2026, 7, 20)))
        self.assertLess(self._days(e), 31.0)

    def test_the_run_reports_what_the_register_holds(self):
        e = self._emp("REG-0006")
        self.Alloc.objects.create(employee=e, site=self.site,
                                  from_date=date(2026, 7, 1))
        self._mark(e, [1, 2, 4, 5])
        self._mark(e, [6, 7], remark="ABSENT")
        run = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=7, working_days=31, actor=self.hr)
        summary = payroll.register_summary(run)
        self.assertEqual(summary[e.id],
                         {"marked": 6, "present": 4, "absent": 2,
                          "joined_after": None})

    def test_generate_run_keeps_a_worker_the_paperwork_would_have_dropped(self):
        """A late-filed allocation loses to the register, and the worker is
        both on the run and paid — no join date is in the way here."""
        e = self._emp("REG-0007")
        self.Alloc.objects.create(employee=e, site=self.site,
                                  from_date=date(2026, 8, 1))
        self._mark(e, [d for d in range(1, 29) if d not in (3, 10, 17, 24)])
        run = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=7, working_days=31, actor=self.hr)
        self.assertEqual(run.lines.count(), 1)
        self.assertGreaterEqual(float(run.lines.first().days_worked), 24.0)


class UnmarkedDaysAreNotWorkedTests(TestCase):
    """Days paid follow the register day by day (owner 2026-08-14).

    "The window minus the days marked absent" paid for days nobody ever
    recorded: three BVR workers with two marks each were on 31 days, and two
    with thirteen marks were on thirty. A rest day is still entitlement and
    is paid blank — that is the one thing a blank day may mean.
    """

    def setUp(self):
        from .models import (Attendance, EmployeeSiteAllocation,
                             ManpowerCategory)
        self.Att = Attendance
        self.hr = make_user("um_hr", User.Role.HO_HR)
        # Fri (5) is the rest day: July 2026 has five of them (3,10,17,24,31)
        # and twenty-six working days.
        self.site = Site.objects.create(code="UNM", name="Unmarked Isle",
                                        status=Site.Status.ACTIVE,
                                        working_days=[1, 2, 3, 4, 6, 7])
        cat = ManpowerCategory.objects.create(list_type="DPR", grp="LABOUR",
                                              name="Mason", sort_order=10)
        self.emp = Employee.objects.create(
            emp_no="UNM-0001", full_name="Worker", job_category=cat,
            basic_pay=Decimal("3100"), currency="MVR")
        EmployeeSiteAllocation.objects.create(
            employee=self.emp, site=self.site, from_date=date(2026, 7, 1))
        self.fridays = {3, 10, 17, 24, 31}

    def _mark(self, days, remark="PRESENT"):
        for d in days:
            self.Att.objects.create(employee=self.emp, site=self.site,
                                    day=date(2026, 7, d), remark=remark,
                                    normal_hours=8)

    def _days(self):
        d, _, _, _ = payroll._attendance_prefill(self.emp, self.site,
                                                 2026, 7, 31)
        return float(d)

    def test_two_marked_days_do_not_pay_a_month(self):
        """EMP-0404's shape: two marks, and 31 days of pay."""
        self._mark([1, 2])
        self.assertEqual(self._days(), 7.0)     # 2 worked + 5 rest days

    def test_half_the_month_unmarked_pays_half_the_month(self):
        """EMP-0314: thirteen marks, paid thirty days."""
        self._mark([d for d in range(1, 14) if d not in self.fridays])
        self.assertEqual(self._days(), 16.0)    # 11 worked + 5 rest days

    def test_a_completely_marked_month_is_unchanged(self):
        """The reassurance: where a site keeps a full register the figure is
        exactly what it always was. SSL's 28 lines did not move a day."""
        self._mark([d for d in range(1, 32) if d not in self.fridays])
        self.assertEqual(self._days(), 31.0)

    def test_absences_still_come_off_a_full_register(self):
        """Absence comes off; sick does not. Sick moved to the paid marks
        after the July run deducted it (owner 2026-08-31)."""
        self._mark([d for d in range(1, 32) if d not in self.fridays])
        self.Att.objects.filter(day=date(2026, 7, 6)).update(remark="ABSENT")
        self.Att.objects.filter(day=date(2026, 7, 7)).update(remark="SICK")
        self.assertEqual(self._days(), 30.0)

    def test_a_half_day_is_half_a_day(self):
        """The cost ledger has always weighted it 0.5; payroll paid it whole."""
        self._mark([d for d in range(1, 32) if d not in self.fridays])
        self.Att.objects.filter(day=date(2026, 7, 6)).update(remark="HALF_DAY")
        self.assertEqual(self._days(), 30.5)

    def test_a_blank_rest_day_is_still_paid(self):
        """The entitlement: nobody marks a Friday, and it is still owed."""
        self._mark([d for d in range(1, 32) if d not in self.fridays])
        self.assertEqual(
            self.Att.objects.filter(employee=self.emp).count(), 26)
        self.assertEqual(self._days(), 31.0)    # the 5 blank Fridays paid

    def test_a_worked_rest_day_survives_a_bad_week(self):
        """He turned up on the Friday, so it is his however the week went —
        the forfeit rule may not take a day he actually worked."""
        self._mark([1, 2, 3])                       # 3 July is a Friday
        self._mark([4, 6, 7, 8], "ABSENT")          # four absences that week
        self.assertGreaterEqual(self._days(), 3.0)
        marked_friday = payroll._attendance_prefill(
            self.emp, self.site, 2026, 7, 31)[2]
        self.assertEqual(marked_friday, 1)

    def test_an_empty_register_pays_nothing_at_all(self):
        """Not even the rest days: nothing says the worker was there."""
        self.assertEqual(self._days(), 0.0)


class JoinDateVersusRegisterTests(TestCase):
    """When the join date and the register disagree, say so (owner 2026-08-14).

    Neither is reliably right. Sahajalal is recorded as joining on 1 August
    with 28 days of July attendance behind him — a bad join date. Hossain
    sharif joined on 5 August and has two July days marked against him — a bad
    mark. The engine pays what the register says; the run reports the clash so
    HR settles it rather than the software guessing.
    """

    def setUp(self):
        from .models import (Attendance, EmployeeSiteAllocation,
                             ManpowerCategory)
        self.Att = Attendance
        self.hr = make_user("jd_hr", User.Role.HO_HR)
        self.site = Site.objects.create(code="JDR", name="Join Isle",
                                        status=Site.Status.ACTIVE,
                                        working_days=[1, 2, 3, 4, 6, 7])
        self.cat = ManpowerCategory.objects.create(
            list_type="DPR", grp="LABOUR", name="Mason", sort_order=10)
        self.Alloc = EmployeeSiteAllocation

    def _worker(self, no, join_date):
        e = Employee.objects.create(
            emp_no=no, full_name=no, job_category=self.cat,
            basic_pay=Decimal("3100"), currency="MVR", join_date=join_date)
        self.Alloc.objects.create(employee=e, site=self.site,
                                  from_date=date(2026, 7, 1))
        return e

    def _run(self):
        return payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                    month=7, working_days=31, actor=self.hr)

    def test_a_join_date_after_the_marks_is_reported(self):
        """MD RONY MIA's shape: marked from the 19th, joined on the 25th. He
        is payable from the 25th so he stays on the run, and the six days
        marked before he joined are flagged rather than paid."""
        e = self._worker("JDR-0001", date(2026, 7, 25))
        for d in range(19, 31):
            self.Att.objects.create(employee=e, site=self.site,
                                    day=date(2026, 7, d), remark="PRESENT")
        run = self._run()
        self.assertTrue(run.lines.filter(employee=e).exists())
        summary = payroll.register_summary(run)
        self.assertEqual(summary[e.id]["joined_after"], "2026-07-25")

    def test_an_agreeing_join_date_is_not_flagged(self):
        e = self._worker("JDR-0002", date(2026, 7, 1))
        for d in range(1, 9):
            self.Att.objects.create(employee=e, site=self.site,
                                    day=date(2026, 7, d), remark="PRESENT")
        summary = payroll.register_summary(self._run())
        self.assertIsNone(summary[e.id]["joined_after"])

    def test_no_join_date_at_all_is_not_a_clash(self):
        """Most of BVR has none; that is a gap, not a contradiction."""
        e = self._worker("JDR-0003", None)
        for d in range(1, 9):
            self.Att.objects.create(employee=e, site=self.site,
                                    day=date(2026, 7, d), remark="PRESENT")
        summary = payroll.register_summary(self._run())
        self.assertIsNone(summary[e.id]["joined_after"])


class JoinDateIsAFloorTests(TestCase):
    """Nothing is paid before the day a man joined (owner 2026-08-15).

    A clerk fixing one worker's 1–2 July row marked two men who had not
    joined until 5 August, because neither had a join date on file at the
    time. Allocation dates are bulk-entered and the register outranks them;
    the join date is HR's own record and outranks the register.
    """

    def setUp(self):
        from .models import (Attendance, EmployeeSiteAllocation,
                             ManpowerCategory)
        self.Att = Attendance
        self.hr = make_user("fl_hr", User.Role.HO_HR)
        self.site = Site.objects.create(code="FLR", name="Floor Isle",
                                        status=Site.Status.ACTIVE,
                                        working_days=[1, 2, 3, 4, 6, 7])
        cat = ManpowerCategory.objects.create(list_type="DPR", grp="LABOUR",
                                              name="Mason", sort_order=10)
        self.cat = cat
        self.Alloc = EmployeeSiteAllocation

    def _worker(self, no, join_date):
        e = Employee.objects.create(
            emp_no=no, full_name=no, job_category=self.cat,
            basic_pay=Decimal("3100"), currency="MVR", join_date=join_date)
        self.Alloc.objects.create(employee=e, site=self.site,
                                  from_date=date(2026, 7, 1))
        return e

    def _mark(self, e, days, remark="PRESENT"):
        for d in days:
            self.Att.objects.create(employee=e, site=self.site,
                                    day=date(2026, 7, d), remark=remark)

    def _days(self, e):
        d, _, _, _ = payroll._attendance_prefill(e, self.site, 2026, 7, 31)
        return float(d)

    def test_marks_before_the_join_date_pay_nothing(self):
        """Hossain sharif: joined 5 August, two stray July marks."""
        e = self._worker("FLR-0001", date(2026, 8, 5))
        self._mark(e, [1, 2])
        self.assertEqual(self._days(e), 0.0)

    def test_a_mid_month_joiner_is_paid_only_from_the_join_date(self):
        e = self._worker("FLR-0002", date(2026, 7, 20))
        self._mark(e, [d for d in range(1, 32) if d not in (3, 10, 17, 24, 31)])
        # 20–31 July: 10 working days marked + the 24th and 31st as rest days
        self.assertEqual(self._days(e), 12.0)

    def test_the_allocation_date_is_still_overruled_by_the_register(self):
        """The BVR fault stays fixed: a late allocation loses to the marks."""
        e = self._worker("FLR-0003", None)
        self.Alloc.objects.filter(employee=e).update(from_date=date(2026, 7, 12))
        self._mark(e, [d for d in range(1, 32) if d not in (3, 10, 17, 24, 31)])
        self.assertEqual(self._days(e), 31.0)

    def test_an_august_joiner_is_off_the_run_but_still_reported(self):
        """He does not belong on a July payroll at all, not even at zero
        (owner 2026-08-15) — but the stray mark is said out loud."""
        e = self._worker("FLR-0004", date(2026, 8, 5))
        self._mark(e, [1, 2])
        run = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=7, working_days=31, actor=self.hr)
        self.assertFalse(run.lines.filter(employee=e).exists())
        flagged = payroll.marked_but_unpayable(self.site, "MVR", 2026, 7)
        self.assertEqual([w["emp_no"] for w in flagged], ["FLR-0004"])
        self.assertEqual(flagged[0]["marked"], 2)
        self.assertEqual(flagged[0]["join_date"], "2026-08-05")

    def test_a_payable_worker_is_not_reported(self):
        e = self._worker("FLR-0005", date(2026, 7, 1))
        self._mark(e, [1, 2, 4, 5])
        payroll.generate_run(site=self.site, currency="MVR", year=2026,
                             month=7, working_days=31, actor=self.hr)
        self.assertEqual(payroll.marked_but_unpayable(self.site, "MVR",
                                                      2026, 7), [])


class ExcludeALineTests(TestCase):
    """A leaver paid off in cash must not be paid twice (owner 2026-08-14)."""

    def setUp(self):
        from .models import EmployeeSiteAllocation, ManpowerCategory
        self.hr = make_user("ex_hr", User.Role.HO_HR)
        self.site = Site.objects.create(code="EXC", name="Exclude Isle",
                                        status=Site.Status.ACTIVE,
                                        working_days=[1, 2, 3, 4, 6, 7])
        cat = ManpowerCategory.objects.create(list_type="DPR", grp="LABOUR",
                                              name="Mason", sort_order=10)
        self.emp = Employee.objects.create(
            emp_no="EXC-0001", full_name="Leaver", job_category=cat,
            basic_pay=Decimal("3100"), currency="MVR")
        EmployeeSiteAllocation.objects.create(
            employee=self.emp, site=self.site, from_date=date(2026, 7, 1))
        from .models import Attendance
        for d in range(1, 32):
            if date(2026, 7, d).isoweekday() == 5:
                continue
            Attendance.objects.create(employee=self.emp, site=self.site,
                                      day=date(2026, 7, d), remark="PRESENT")
        self.run = payroll.generate_run(site=self.site, currency="MVR",
                                        year=2026, month=7, working_days=31,
                                        actor=self.hr)
        self.line = self.run.lines.get(employee=self.emp)

    def test_an_excluded_line_pays_nothing_but_keeps_its_days(self):
        self.assertGreater(payroll.compute_line(self.line)["net"], 0)
        line, err = payroll.set_excluded(
            self.line, True, "paid off in cash on leaving", self.hr)
        self.assertIsNone(err)
        self.assertEqual(float(payroll.compute_line(line)["net"]), 0.0)
        self.assertEqual(float(line.days_worked), 31.0)   # the record stands

    def test_a_reason_is_required(self):
        _, err = payroll.set_excluded(self.line, True, "  ", self.hr)
        self.assertIn("why", err.lower())

    def test_exclusion_survives_a_refresh(self):
        payroll.set_excluded(self.line, True, "final settlement paid", self.hr)
        payroll.refresh_run(self.run, self.hr)
        self.line.refresh_from_db()
        self.assertTrue(self.line.excluded)
        self.assertEqual(float(payroll.compute_line(self.line)["net"]), 0.0)

    def test_it_can_be_put_back(self):
        payroll.set_excluded(self.line, True, "paid off", self.hr)
        line, err = payroll.set_excluded(self.line, False, "", self.hr)
        self.assertIsNone(err)
        self.assertFalse(line.excluded)
        self.assertGreater(payroll.compute_line(line)["net"], 0)


class ExcludeEndpointTests(TestCase):
    """HR takes a settled leaver off the payout through the API."""

    def setUp(self):
        from .models import (Attendance, EmployeeSiteAllocation,
                             ManpowerCategory, TimesheetMonth)
        self.hr = make_user("exq_hr", User.Role.HO_HR)
        self.pm_user = make_user("exq_pm", User.Role.PM)
        self.site = Site.objects.create(code="EXQ", name="Exq Isle",
                                        status=Site.Status.ACTIVE,
                                        working_days=[1, 2, 3, 4, 6, 7])
        TimesheetMonth.objects.create(site=self.site, year=2026, month=7,
                                      status="LOCKED")
        cat = ManpowerCategory.objects.create(list_type="DPR", grp="LABOUR",
                                              name="Mason", sort_order=10)
        emp = Employee.objects.create(
            emp_no="EXQ-0001", full_name="Leaver", job_category=cat,
            basic_pay=Decimal("3100"), currency="MVR")
        EmployeeSiteAllocation.objects.create(employee=emp, site=self.site,
                                              from_date=date(2026, 7, 1))
        for d in range(1, 32):
            if date(2026, 7, d).isoweekday() == 5:
                continue
            Attendance.objects.create(employee=emp, site=self.site,
                                      day=date(2026, 7, d), remark="PRESENT")
        self.run = payroll.generate_run(site=self.site, currency="MVR",
                                        year=2026, month=7, working_days=31,
                                        actor=self.hr)
        self.line = self.run.lines.get(employee=emp)
        self.client = APIClient()

    def test_hr_can_exclude_and_the_run_shows_it(self):
        self.client.force_authenticate(self.hr)
        r = self.client.post(f"/api/v1/payroll/lines/{self.line.id}/exclude",
                             {"excluded": True, "reason": "paid off in cash"},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        row = [x for x in r.data["lines"] if x["id"] == self.line.id][0]
        self.assertTrue(row["excluded"])
        self.assertEqual(row["excluded_reason"], "paid off in cash")
        self.assertEqual(float(row["net"]), 0.0)
        self.assertEqual(float(row["days_worked"]), 31.0)

    def test_a_reason_is_required(self):
        self.client.force_authenticate(self.hr)
        r = self.client.post(f"/api/v1/payroll/lines/{self.line.id}/exclude",
                             {"excluded": True}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_a_pm_may_not_exclude(self):
        self.client.force_authenticate(self.pm_user)
        r = self.client.post(f"/api/v1/payroll/lines/{self.line.id}/exclude",
                             {"excluded": True, "reason": "x"}, format="json")
        self.assertIn(r.status_code, (403,))


class RefreshDropsEmptyStaleLinesTests(TestCase):
    """A refresh clears out a line for someone with no payable day — unless
    HR has put money on it (owner 2026-08-15)."""

    def setUp(self):
        from .models import (Attendance, EmployeeSiteAllocation,
                             ManpowerCategory)
        self.hr = make_user("rm_hr", User.Role.HO_HR)
        self.site = Site.objects.create(code="RMV", name="Remove Isle",
                                        status=Site.Status.ACTIVE,
                                        working_days=[1, 2, 3, 4, 6, 7])
        cat = ManpowerCategory.objects.create(list_type="DPR", grp="LABOUR",
                                              name="Mason", sort_order=10)
        self.emp = Employee.objects.create(
            emp_no="RMV-0001", full_name="Aug Joiner", job_category=cat,
            basic_pay=Decimal("3100"), currency="MVR")
        EmployeeSiteAllocation.objects.create(
            employee=self.emp, site=self.site, from_date=date(2026, 7, 1))
        for d in range(1, 20):
            if date(2026, 7, d).isoweekday() == 5:
                continue
            Attendance.objects.create(employee=self.emp, site=self.site,
                                      day=date(2026, 7, d), remark="PRESENT")
        self.run = payroll.generate_run(site=self.site, currency="MVR",
                                        year=2026, month=7, working_days=31,
                                        actor=self.hr)

    def _make_unpayable(self):
        """Give him an August join date, as the clerk finally did at BVR."""
        self.emp.join_date = date(2026, 8, 5)
        self.emp.save(update_fields=["join_date"])

    def test_an_empty_line_is_removed(self):
        self.assertEqual(self.run.lines.count(), 1)
        self._make_unpayable()
        res, err = payroll.refresh_run(self.run, self.hr)
        self.assertIsNone(err)
        self.assertEqual(res["removed"], ["RMV-0001"])
        self.assertEqual(self.run.lines.count(), 0)
        flagged = payroll.marked_but_unpayable(self.site, "MVR", 2026, 7)
        self.assertEqual([w["emp_no"] for w in flagged], ["RMV-0001"])

    def test_an_outstanding_advance_does_not_keep_the_line(self):
        """`advance` is derived from paid advance PYRs, not typed, and it is
        recovered on the run for the site the man actually worked at."""
        line = self.run.lines.first()
        line.advance = Decimal("2000")
        line.save(update_fields=["advance"])
        self._make_unpayable()
        res, _ = payroll.refresh_run(self.run, self.hr)
        self.assertEqual(res["removed"], ["RMV-0001"])
        self.assertEqual(self.run.lines.count(), 0)

    def test_a_line_hr_has_touched_is_kept_and_reported(self):
        line = self.run.lines.first()
        line.allowance = Decimal("500")
        line.save(update_fields=["allowance"])
        self._make_unpayable()
        res, _ = payroll.refresh_run(self.run, self.hr)
        self.assertEqual(res["removed"], [])
        self.assertEqual(res["no_longer_eligible"], ["RMV-0001"])
        self.assertEqual(self.run.lines.count(), 1)


class NoAllocationWindowTests(TestCase):
    """With no allocation covering the month, the register bounds the window
    at BOTH ends (owner 2026-08-15).

    Rakib Hosen's duplicate record was allocated in August and carried two
    stray July marks. Stretching the window to the month end handed him five
    unworked Fridays on top, so two marked days paid seven.
    """

    def setUp(self):
        from .models import (Attendance, EmployeeSiteAllocation,
                             ManpowerCategory)
        self.Att = Attendance
        self.hr = make_user("nw_hr", User.Role.HO_HR)
        self.site = Site.objects.create(code="NWD", name="No Window Isle",
                                        status=Site.Status.ACTIVE,
                                        working_days=[1, 2, 3, 4, 6, 7])
        cat = ManpowerCategory.objects.create(list_type="DPR", grp="LABOUR",
                                              name="Mason", sort_order=10)
        self.emp = Employee.objects.create(
            emp_no="NWD-0001", full_name="Dup", job_category=cat,
            basic_pay=Decimal("3100"), currency="MVR")
        EmployeeSiteAllocation.objects.create(
            employee=self.emp, site=self.site, from_date=date(2026, 8, 12))

    def _days(self):
        d, _, _, _ = payroll._attendance_prefill(self.emp, self.site,
                                                 2026, 7, 31)
        return float(d)

    def test_two_stray_marks_do_not_pay_a_month(self):
        """1 and 2 July worked, then nothing. The window runs to the 3rd —
        that week's rest day belongs to the days he did work — and stops
        there, nowhere near the 7 days the month-end stretch used to give."""
        for d in (1, 2):
            self.Att.objects.create(employee=self.emp, site=self.site,
                                    day=date(2026, 7, d), remark="PRESENT")
        self.assertEqual(payroll.paid_window(self.emp, self.site, 2026, 7),
                         (date(2026, 7, 1), date(2026, 7, 3)))
        self.assertEqual(self._days(), 3.0)

    def test_a_month_worked_to_the_last_working_day_keeps_its_rest_day(self):
        """MD TAQIR AHAMMED: worked every working day of July and was paid 30,
        because the 31st was a Friday and nobody marks a Friday. The register
        cannot bound the window at a day it never records."""
        for d in range(1, 32):
            if date(2026, 7, d).isoweekday() == 5:
                continue
            self.Att.objects.create(employee=self.emp, site=self.site,
                                    day=date(2026, 7, d), remark="PRESENT")
        self.assertEqual(payroll.paid_window(self.emp, self.site, 2026, 7),
                         (date(2026, 7, 1), date(2026, 7, 31)))
        self.assertEqual(self._days(), 31.0)

    def test_a_real_month_of_work_is_paid_in_full(self):
        """The rescue still works — the register is believed in full, and the
        trailing Friday is his even though no one marks a Friday."""
        for d in range(1, 32):
            if date(2026, 7, d).isoweekday() == 5:
                continue
            self.Att.objects.create(employee=self.emp, site=self.site,
                                    day=date(2026, 7, d), remark="PRESENT")
        self.assertEqual(self._days(), 31.0)


class PayrollRunRefAndPayNoTests(TestCase):
    """A payroll can be cited by number: the run carries PRL-<site>-NNN
    (PRL-USD-NNN for the combined run) and each line a pay number under
    it that is never renumbered (owner 2026-09-17)."""

    def setUp(self):
        from .models import (Attendance, EmployeeSiteAllocation,
                             ManpowerCategory, TimesheetMonth)
        self.hr = make_user("prn_hr", User.Role.HO_HR)
        self.site = Site.objects.create(code="PRN", name="Ref Isle",
                                        status=Site.Status.ACTIVE,
                                        working_days=[1, 2, 3, 4, 6, 7])
        TimesheetMonth.objects.create(site=self.site, year=2026, month=7,
                                      status="LOCKED")
        cat = ManpowerCategory.objects.create(list_type="DPR", grp="LABOUR",
                                              name="Mason", sort_order=10)
        for no in ("PRN-0002", "PRN-0001", "PRN-0003"):
            emp = Employee.objects.create(
                emp_no=no, full_name=f"Worker {no}", job_category=cat,
                basic_pay=Decimal("6000"), currency="MVR")
            EmployeeSiteAllocation.objects.create(
                employee=emp, site=self.site, from_date=date(2026, 7, 1))
            Attendance.objects.create(employee=emp, site=self.site,
                                      day=date(2026, 7, 6), remark="PRESENT")
        self.client = APIClient()
        self.client.force_authenticate(self.hr)

    def _make(self, month=7):
        return self.client.post("/api/v1/payroll/runs", {
            "site_id": self.site.id, "year": 2026, "month": month,
            "working_days": 31}, format="json")

    def test_a_run_is_numbered_per_site_and_its_lines_by_employee(self):
        r = self._make()
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data["ref"], "PRL-PRN-001")
        lines = sorted(r.data["lines"], key=lambda l: l["pay_no"])
        self.assertEqual([(l["emp_no"], l["pay_no"], l["pay_id"]) for l in lines],
                         [("PRN-0001", 1, "PRL-PRN-001-001"),
                          ("PRN-0002", 2, "PRL-PRN-001-002"),
                          ("PRN-0003", 3, "PRL-PRN-001-003")])
        from .models import TimesheetMonth
        TimesheetMonth.objects.create(site=self.site, year=2026, month=8,
                                      status="LOCKED")
        self.assertEqual(self._make(month=8).data["ref"], "PRL-PRN-002")

    def test_the_combined_usd_run_has_its_own_counter(self):
        from core import payroll
        run = payroll.generate_run(site=None, currency="USD", year=2026,
                                   month=7, working_days=31, actor=self.hr)
        self.assertEqual(run.ref, "PRL-USD-001")

    def test_a_line_added_later_takes_the_next_number(self):
        from .models import PayrollLine, PayrollRun
        run = PayrollRun.objects.get(pk=self._make().data["id"])
        self.assertEqual(run.lines.count(), 3)
        run.lines.get(employee__emp_no="PRN-0002").delete()
        late = Employee.objects.create(emp_no="PRN-0004", full_name="Late",
                                       basic_pay=Decimal("6000"))
        line = PayrollLine.objects.create(run=run, employee=late,
                                          site=self.site,
                                          basic_pay=Decimal("6000"))
        # 2 is not reused; the newcomer is 4
        self.assertEqual(line.pay_no, 4)
        self.assertEqual(line.pay_id, "PRL-PRN-001-004")


class PayrollReopenTests(TestCase):
    """Locking is automatic now, so there has to be a way back (2026-08-15).

    Before this, a locked run could never be corrected by anyone in the app —
    and this month alone turned up five separate faults in the figures.
    """

    def setUp(self):
        from .models import (Attendance, EmployeeSiteAllocation,
                             ManpowerCategory, SitePmHistory, TimesheetMonth)
        self.hr = make_user("ro_hr", User.Role.HO_HR)
        self.site = Site.objects.create(code="ROP", name="Reopen Isle",
                                        status=Site.Status.ACTIVE,
                                        working_days=[1, 2, 3, 4, 6, 7])
        TimesheetMonth.objects.create(site=self.site, year=2026, month=7,
                                      status="LOCKED")
        self.pm = make_user("ro_pm", User.Role.PM, site=self.site)
        SitePmHistory.objects.create(site=self.site, pm_user=self.pm,
                                     from_date=date(2026, 1, 1))
        self.pd = make_user("ro_pd", User.Role.DIRECTOR)
        cat = ManpowerCategory.objects.create(list_type="DPR", grp="LABOUR",
                                              name="Mason", sort_order=10)
        emp = Employee.objects.create(
            emp_no="ROP-0001", full_name="Worker", job_category=cat,
            basic_pay=Decimal("6200"), currency="MVR")
        EmployeeSiteAllocation.objects.create(employee=emp, site=self.site,
                                              from_date=date(2026, 7, 1))
        for d in range(1, 32):
            if date(2026, 7, d).isoweekday() == 5:
                continue
            Attendance.objects.create(employee=emp, site=self.site,
                                      day=date(2026, 7, d), remark="PRESENT")
        self.client = APIClient()
        self.client.force_authenticate(self.hr)
        self.run_id = self.client.post("/api/v1/payroll/runs", {
            "site_id": self.site.id, "year": 2026, "month": 7,
            "working_days": 31}, format="json").data["id"]
        self._approve()

    def _approve(self):
        for user, action in ((self.hr, "submit"), (self.pm, "verify"),
                             (self.pd, "approve")):
            self.client.force_authenticate(user)
            self.client.post(f"/api/v1/payroll/runs/{self.run_id}",
                             {"action": action}, format="json")
        self.client.force_authenticate(self.hr)

    def _run(self):
        from .models import PayrollRun
        return PayrollRun.objects.get(pk=self.run_id)

    def test_reopen_returns_it_to_draft_and_cancels_the_pyr(self):
        from .models import CostPosting
        run = self._run()
        self.assertEqual(run.status, "LOCKED")
        ref = run.payment_request.ref
        r = self.client.post(f"/api/v1/payroll/runs/{self.run_id}", {},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        run = self._run()
        self.assertEqual(run.status, "DRAFT")
        self.assertIsNone(run.payment_request_id)
        from .models import Document
        self.assertEqual(Document.objects.get(ref=ref).status, "CANCELLED")
        # the labour cost it posted is reversed, not left standing
        posted = CostPosting.objects.filter(site=self.site, source="STAFF",
                                            staff_year=2026, staff_month=7)
        self.assertEqual(sum(p.amount for p in posted), Decimal("0"))

    def test_it_can_be_corrected_and_approved_again(self):
        self.client.post(f"/api/v1/payroll/runs/{self.run_id}", {},
                         format="json")
        line = self._run().lines.first()
        self.client.patch(f"/api/v1/payroll/lines/{line.id}",
                          {"allowance": 250}, format="json")
        self._approve()
        run = self._run()
        self.assertEqual(run.status, "LOCKED")
        self.assertIsNotNone(run.payment_request_id)

    def test_a_paid_payroll_cannot_be_reopened_behind_the_payment(self):
        run = self._run()
        pr = run.payment_request.payment_request
        pr.amount_paid, pr.paid_date = pr.amount_requested, date(2026, 8, 1)
        pr.save(update_fields=["amount_paid", "paid_date"])
        r = self.client.post(f"/api/v1/payroll/runs/{self.run_id}", {},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("already been paid", r.data["detail"])
        self.assertEqual(self._run().status, "LOCKED")

    def test_an_authorised_payment_blocks_it_too(self):
        from django.utils import timezone
        run = self._run()
        pr = run.payment_request.payment_request
        pr.authorised_at = timezone.now()
        pr.save(update_fields=["authorised_at"])
        r = self.client.post(f"/api/v1/payroll/runs/{self.run_id}", {},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("authorised", r.data["detail"])

    def test_a_pm_may_not_reopen(self):
        self.client.force_authenticate(self.pm)
        r = self.client.post(f"/api/v1/payroll/runs/{self.run_id}", {},
                             format="json")
        self.assertEqual(r.status_code, 403)


class AuthorisedAdvanceIsRecoveredTests(TestCase):
    """An authorised advance is recovered without waiting for the paid stamp.

    PYR-SSL-001 was authorised on 18 July, in cash, for nine men — and was
    still not marked paid in mid-August, so July's payroll was about to pay
    all nine in full while the company held MVR 9,000 of their money. Eleven
    such PYRs were outstanding, MVR 75,650 in all (owner 2026-08-15).
    """

    def setUp(self):
        from .models import (Attendance, Document, EmployeeSiteAllocation,
                             ManpowerCategory, SalaryAdvance, TimesheetMonth)
        self.SalaryAdvance, self.Document = SalaryAdvance, Document
        self.hr = make_user("adv_hr", User.Role.HO_HR)
        self.site = Site.objects.create(code="ADV", name="Advance Isle",
                                        status=Site.Status.ACTIVE,
                                        working_days=[1, 2, 3, 4, 6, 7])
        TimesheetMonth.objects.create(site=self.site, year=2026, month=7,
                                      status="LOCKED")
        cat = ManpowerCategory.objects.create(list_type="DPR", grp="LABOUR",
                                              name="Mason", sort_order=10)
        self.emp = Employee.objects.create(
            emp_no="ADV-0001", full_name="Worker", job_category=cat,
            basic_pay=Decimal("6200"), currency="MVR")
        EmployeeSiteAllocation.objects.create(employee=self.emp, site=self.site,
                                              from_date=date(2026, 7, 1))
        for d in range(1, 32):
            if date(2026, 7, d).isoweekday() == 5:
                continue
            Attendance.objects.create(employee=self.emp, site=self.site,
                                      day=date(2026, 7, d), remark="PRESENT")

    def _advance(self, status, amount="1000", kind="ADVANCE", months=1):
        doc = self.Document.objects.create(
            doc_type="PYR", ref=f"PYR-ADV-{status[:3]}{amount}", site=self.site,
            doc_date=date(2026, 7, 18), status=status, created_by=self.hr)
        self.SalaryAdvance.objects.create(
            employee=self.emp, document=doc, kind=kind,
            amount=Decimal(amount), months=months,
            period_year=2026, period_month=7)
        return doc

    def test_an_authorised_advance_is_recovered(self):
        self._advance("AUTHORISED")
        self.assertEqual(payroll.deductions_for(self.emp, 2026, 7)["advance"],
                         Decimal("1000"))

    def test_a_paid_advance_is_still_recovered(self):
        self._advance("PAID", amount="500")
        self.assertEqual(payroll.deductions_for(self.emp, 2026, 7)["advance"],
                         Decimal("500"))

    def test_one_not_yet_authorised_is_not(self):
        """Approved onto a voucher is not the same as released."""
        self._advance("DIRECTOR_APPROVED", amount="700")
        self.assertEqual(payroll.deductions_for(self.emp, 2026, 7)["advance"],
                         Decimal("0"))

    def test_a_cancelled_one_is_not(self):
        self._advance("CANCELLED", amount="800")
        self.assertEqual(payroll.deductions_for(self.emp, 2026, 7)["advance"],
                         Decimal("0"))

    def test_it_reaches_the_run_and_comes_off_the_net(self):
        self._advance("AUTHORISED", amount="1000")
        run = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=7, working_days=31, actor=self.hr)
        line = run.lines.get(employee=self.emp)
        self.assertEqual(line.advance, Decimal("1000"))
        m = payroll.compute_line(line)
        self.assertEqual(m["gross"] - m["net"], Decimal("1000"))


class ThermalSlipTests(PayrollRunTests):
    """80mm receipt slips for an autocut printer (owner 2026-08-18).

    A thermal printer feeds and cuts at the END OF THE PAGE, so a fixed page
    height would trail blank roll off every slip, for every worker, on every
    run. Each slip is therefore rendered tall and cropped to what was actually
    drawn — these tests pin the width, the fit, and the one-page-per-worker rule
    the autocut depends on.
    """

    def _run(self):
        r = self.client.post("/api/v1/payroll/runs",
                             {"site_id": self.site.id, "year": 2026,
                              "month": 5, "currency": "MVR"}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        return r.data

    @staticmethod
    def _pages(pdf_bytes):
        import fitz
        d = fitz.open("pdf", pdf_bytes)
        out = [(p.cropbox.width, p.cropbox.height, p.mediabox.height)
               for p in d]
        d.close()
        return out

    def test_one_worker_slip_is_receipt_width_and_cut_to_fit(self):
        from core import thermal
        run = self._run()
        line_id = run["lines"][0]["id"]
        r = self.client.get(
            f"/api/v1/payroll/lines/{line_id}/slip-thermal.pdf")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        pages = self._pages(b"".join(r.streaming_content)
                            if r.streaming else r.content)
        self.assertEqual(len(pages), 1)
        w, h, _rendered = pages[0]
        self.assertAlmostEqual(w / thermal.MM, 72, delta=0.5)   # 80mm roll
        # Cut to the slip's own length: far shorter than the tall page it is
        # rendered onto, and not absurdly short. (The page is flattened to an
        # image afterwards, so its mediabox IS the trimmed size — comparing the
        # two boxes no longer tells us anything.)
        self.assertLess(h / thermal.MM, thermal.RENDER_H_MM / 2)
        self.assertGreater(h / thermal.MM, thermal.MIN_H_MM - 1)

    def test_a_whole_run_is_one_page_per_worker(self):
        """What makes the autocut usable: the slips come off separated."""
        from datetime import date
        from .models import Employee, EmployeeSiteAllocation
        second = Employee.objects.create(
            emp_no="EMP-0002", full_name="Nuwan", job_category=self.mason,
            basic_pay=Decimal("5000"), currency="MVR")
        EmployeeSiteAllocation.objects.create(employee=second, site=self.site,
                                              from_date=date(2026, 1, 1))
        self._mark_month(2026, 5, emp=second)
        run = self._run()
        r = self.client.get(
            f"/api/v1/payroll/runs/{run['id']}/slips-thermal.pdf")
        self.assertEqual(r.status_code, 200)
        pages = self._pages(r.content)
        self.assertEqual(len(pages), 2)
        for w, _h, _r in pages:
            self.assertAlmostEqual(w / 2.834645, 72, delta=0.5)

    def test_a_run_renders_as_one_document_and_each_slip_still_cuts_to_fit(self):
        """SJR's 230 slips, rendered a document each, overran the worker's
        five minutes (2026-10-08). They are now pages of one document — and
        each page must still be cropped to ITS slip, in the run's order."""
        import fitz
        from core import thermal
        head = ("<!doctype html><html><head><style>@page { size: 72mm 400mm;"
                " margin: 0 }</style></head><body>")
        short = head + "<p>AAA</p></body></html>"
        long_ = head + "<p>BBB</p>" + "<p>line</p>" * 25 + "</body></html>"
        pdf = thermal.render_slips([short, long_, short])
        d = fitz.open("pdf", pdf)
        heights = [p.cropbox.height for p in d]
        texts = [p.get_text()[:3] for p in d]
        d.close()
        self.assertEqual(len(heights), 3)
        self.assertEqual(texts, ["AAA", "BBB", "AAA"])
        self.assertGreater(heights[1], heights[0] * 2)
        self.assertEqual(heights[0], heights[2])
        # a slip that cannot be combined is still rendered on its own
        pdf = thermal.render_slips([short, "<p>no body tag</p>"])
        self.assertEqual(len(fitz.open("pdf", pdf)), 2)

    def test_the_company_block_is_read_once_per_run_not_per_slip(self):
        """Per slip, the company parameters, the logo look-up and the Friday
        policy cost a quarter of a second a worker on the droplet."""
        from datetime import date

        from .models import Employee, EmployeeSiteAllocation
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        # April: one worker on the run. May: the same man and two more.
        from .models import TimesheetMonth
        self._mark_month(2026, 4, day_to=30)
        TimesheetMonth.objects.create(site=self.site, year=2026, month=4,
                                      status="LOCKED")
        april = self.client.post("/api/v1/payroll/runs", {
            "site_id": self.site.id, "year": 2026, "month": 4,
            "currency": "MVR"}, format="json")
        self.assertEqual(april.status_code, 201, april.data)
        april = april.data
        with CaptureQueriesContext(connection) as one:
            r = self.client.get(
                f"/api/v1/payroll/runs/{april['id']}/slips.escpos")
        self.assertEqual(r["X-Slip-Count"], "1")
        for n in (2, 3):
            e = Employee.objects.create(
                emp_no=f"EMP-000{n}", full_name=f"Worker {n}",
                job_category=self.mason, basic_pay=Decimal("5000"),
                currency="MVR")
            EmployeeSiteAllocation.objects.create(
                employee=e, site=self.site, from_date=date(2026, 1, 1))
            self._mark_month(2026, 5, emp=e)
        run = self._run()
        with CaptureQueriesContext(connection) as three:
            r = self.client.get(
                f"/api/v1/payroll/runs/{run['id']}/slips.escpos")
        self.assertEqual(r["X-Slip-Count"], "3")
        # two more workers may cost a couple of queries, not the whole
        # company block over again
        self.assertLessEqual(len(three.captured_queries)
                             - len(one.captured_queries), 4,
                             (len(one.captured_queries),
                              len(three.captured_queries)))

    def test_a_longer_slip_gets_a_longer_cut(self):
        """The crop must track content, or it is just a fixed page again."""
        run = self._run()
        line_id = run["lines"][0]["id"]
        short = self._pages(self.client.get(
            f"/api/v1/payroll/lines/{line_id}/slip-thermal.pdf").content)[0][1]
        self.client.patch(f"/api/v1/payroll/lines/{line_id}",
                          {"advance": "500", "loan": "250", "penalty": "100",
                           "amount_to_site": "1000"}, format="json")
        long_ = self._pages(self.client.get(
            f"/api/v1/payroll/lines/{line_id}/slip-thermal.pdf").content)[0][1]
        self.assertGreater(long_, short)

    def test_an_excluded_worker_is_not_slipped(self):
        """A leaver settled in cash is off the payout — and off the roll."""
        run = self._run()
        line_id = run["lines"][0]["id"]
        self.client.post(f"/api/v1/payroll/lines/{line_id}/exclude",
                         {"excluded": True, "reason": "settled in cash"},
                         format="json")
        r = self.client.get(
            f"/api/v1/payroll/runs/{run['id']}/slips-thermal.pdf")
        self.assertEqual(r.status_code, 400)
        self.assertIn("No payable lines", r.data["detail"])

    def test_the_a5_slip_still_works(self):
        """Thermal is a second format, not a replacement (owner 2026-08-18)."""
        run = self._run()
        r = self.client.get(
            f"/api/v1/payroll/lines/{run['lines'][0]['id']}/payslip.pdf")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")


class SalarySheetSignoffTests(PayrollRunTests):
    """The sheet must show who prepared, verified and approved it.

    It carried three EMPTY boxes, one of them "CHECKED BY (FINANCE)" — a step
    that is not in this flow at all. HR prepares, the site PM verifies the days,
    the Director approves; Finance pays the PYR that follows and never checks
    the sheet (owner 2026-08-19). Every name and moment was already recorded on
    the run and simply was not printed.
    """

    def _run(self):
        from .models import PayrollRun
        r = self.client.post("/api/v1/payroll/runs",
                             {"site_id": self.site.id, "year": 2026,
                              "month": 5, "currency": "MVR"}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        return PayrollRun.objects.get(pk=r.data["id"])

    def test_a_draft_names_its_preparer_and_leaves_the_rest_to_sign(self):
        from .views_payroll import _signoffs
        rows = _signoffs(self._run())
        self.assertEqual([r["label"][:8] for r in rows],
                         ["PREPARED", "VERIFIED", "APPROVED"])
        self.assertEqual(rows[0]["by"], self.hr)      # who generated it
        self.assertIsNotNone(rows[0]["at"])
        self.assertIsNone(rows[1]["by"])
        self.assertIsNone(rows[2]["by"])

    def test_each_step_lands_in_its_own_box(self):
        from .views_payroll import _signoffs
        run = self._run()
        for actor, action in ((self.hr, "submit"), (self.pm, "verify"),
                              (self.director, "approve")):
            self.client.force_authenticate(actor)
            r = self.client.post(f"/api/v1/payroll/runs/{run.id}",
                                 {"action": action}, format="json")
            self.assertEqual(r.status_code, 200, (action, r.data))
        run.refresh_from_db()
        rows = _signoffs(run)
        self.assertEqual(rows[0]["by"], self.hr)
        self.assertEqual(rows[1]["by"], self.pm)
        self.assertEqual(rows[2]["by"], self.director)
        for row in rows:
            self.assertIsNotNone(row["at"], row["label"])

    def test_the_sheet_prints_the_names_and_drops_finance(self):
        import fitz
        run = self._run()
        for actor, action in ((self.hr, "submit"), (self.pm, "verify"),
                              (self.director, "approve")):
            self.client.force_authenticate(actor)
            self.client.post(f"/api/v1/payroll/runs/{run.id}",
                             {"action": action}, format="json")
        self.client.force_authenticate(self.hr)
        r = self.client.get(f"/api/v1/payroll/runs/{run.id}/report.pdf")
        self.assertEqual(r.status_code, 200)
        doc = fitz.open("pdf", r.content)
        text = "".join(p.get_text() for p in doc)
        doc.close()
        self.assertIn("VERIFIED BY", text)
        self.assertIn(self.pm.full_name, text)
        self.assertIn(self.director.full_name, text)
        self.assertNotIn("FINANCE", text.upper())


class EscposEndpointTests(PayrollRunTests):
    """The office PCs are Windows with no driver for this printer, so the
    SERVER renders ESC/POS and their end only opens a socket (owner 2026-08-19).
    """

    def _run(self):
        from .models import PayrollRun
        r = self.client.post("/api/v1/payroll/runs",
                             {"site_id": self.site.id, "year": 2026,
                              "month": 5, "currency": "MVR"}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        return PayrollRun.objects.get(pk=r.data["id"])

    def test_a_run_downloads_as_a_printable_escpos_job(self):
        run = self._run()
        r = self.client.get(f"/api/v1/payroll/runs/{run.id}/slips.escpos")
        self.assertEqual(r.status_code, 200)
        # a byte stream for a printer — never something a browser should render
        self.assertEqual(r["Content-Type"], "application/octet-stream")
        self.assertIn("attachment", r["Content-Disposition"])
        self.assertIn(".escpos", r["Content-Disposition"])
        job = r.content
        # ESC @ — the Windows sender refuses anything not starting here, which
        # is what stops somebody printing the PDF by mistake
        self.assertEqual(job[:2], b"\x1b@")
        self.assertIn(b"\x1dv0", job)               # GS v 0 — raster image
        self.assertEqual(job.count(b"\x1dV"), 1)    # GS V — one cut per slip
        self.assertEqual(r["X-Slip-Count"], "1")

    def test_one_cut_per_worker(self):
        from datetime import date
        from .models import Employee, EmployeeSiteAllocation
        e = Employee.objects.create(emp_no="EMP-0002", full_name="Nuwan",
                                    job_category=self.mason,
                                    basic_pay=Decimal("5000"), currency="MVR")
        EmployeeSiteAllocation.objects.create(employee=e, site=self.site,
                                              from_date=date(2026, 1, 1))
        self._mark_month(2026, 5, emp=e)
        run = self._run()
        r = self.client.get(f"/api/v1/payroll/runs/{run.id}/slips.escpos")
        self.assertEqual(r["X-Slip-Count"], "2")
        self.assertEqual(r.content.count(b"\x1dV"), 2)

    def test_a_single_worker_can_be_reprinted(self):
        run = self._run()
        line_id = run.lines.first().id
        r = self.client.get(f"/api/v1/payroll/lines/{line_id}/slip.escpos")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content[:2], b"\x1b@")
        self.assertEqual(r["X-Slip-Count"], "1")

    def test_the_raster_is_the_printer_native_width(self):
        """576 dots = 72 bytes per row. Wrong here and every slip is skewed."""
        run = self._run()
        job = self.client.get(
            f"/api/v1/payroll/runs/{run.id}/slips.escpos").content
        i = job.index(b"\x1dv0")
        row_bytes = job[i + 4] | (job[i + 5] << 8)
        self.assertEqual(row_bytes, 72)
        self.assertEqual(row_bytes * 8, 576)

    def test_a_site_pm_cannot_pull_another_sites_slips(self):
        from .models import User
        from .tests import make_user
        run = self._run()
        other = make_user("other_pm", User.Role.PM)
        self.client.force_authenticate(other)
        r = self.client.get(f"/api/v1/payroll/runs/{run.id}/slips.escpos")
        self.assertEqual(r.status_code, 403)


class FinanceRunsPayrollTests(PayrollRunTests):
    """Finance runs payroll alongside HR (owner 2026-08-19).

    They already had the run itself — generate, edit every figure, exclude,
    reopen, lock. What they did not have was the OT RATE table, which is a
    payroll input: every overtime figure on every run comes off it.
    """

    def setUp(self):
        super().setUp()
        from .models import User
        from .tests import make_user
        self.fin = make_user("fin_pay", User.Role.FINANCE)

    def test_finance_can_run_and_edit_payroll(self):
        self.client.force_authenticate(self.fin)
        r = self.client.post("/api/v1/payroll/runs",
                             {"site_id": self.site.id, "year": 2026,
                              "month": 5, "currency": "MVR"}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        line_id = r.data["lines"][0]["id"]
        p = self.client.patch(f"/api/v1/payroll/lines/{line_id}",
                              {"allowance": "250"}, format="json")
        self.assertEqual(p.status_code, 200, p.data)

    def test_finance_can_set_an_overtime_rate(self):
        self.client.force_authenticate(self.fin)
        r = self.client.post("/api/v1/overtime-rates",
                             {"category_id": self.mason.id, "currency": "MVR",
                              "rate_per_hour": "30"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        from .models import OvertimeRate
        self.assertEqual(
            OvertimeRate.objects.get(category=self.mason,
                                     currency="MVR").rate_per_hour,
            Decimal("30"))

    def test_a_site_role_still_cannot_touch_ot_rates(self):
        """Widening to Finance must not widen to everybody."""
        self.client.force_authenticate(self.pm)
        r = self.client.post("/api/v1/overtime-rates",
                             {"category_id": self.mason.id, "currency": "MVR",
                              "rate_per_hour": "99"}, format="json")
        self.assertEqual(r.status_code, 403)

    def test_finance_still_cannot_change_an_employees_salary(self):
        """Separation of duties: the people who pay do not set the amount.
        Left deliberately with HR (owner to decide otherwise)."""
        self.client.force_authenticate(self.fin)
        r = self.client.patch(f"/api/v1/employees/{self.emp.id}",
                              {"basic_pay": "99999"}, format="json")
        self.assertEqual(r.status_code, 403)
        self.emp.refresh_from_db()
        self.assertEqual(self.emp.basic_pay, Decimal("6200"))


class PrinterToolDownloadTests(PayrollRunTests):
    """The office PC gets its printer setup from the app.

    Carrying the files there by hand was the worst part of this: the owner's
    external drive is NTFS (macOS cannot write to it) and mail clients strip
    .cmd attachments (owner 2026-08-19).
    """

    def test_it_serves_a_zip_with_the_files_a_pc_needs(self):
        import io
        import zipfile
        r = self.client.get("/api/v1/payroll/printer-tool.zip")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/zip")
        self.assertIn("attachment", r["Content-Disposition"])
        names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
        # An empty zip is still 22 bytes of footer, so assert on the CONTENTS —
        # it shipped once serving nothing because tools/ was not in the image.
        self.assertIn("Print salary slips.cmd", names)
        self.assertIn("READ ME FIRST.txt", names)
        for n in names:
            self.assertGreater(
                zipfile.ZipFile(io.BytesIO(r.content)).getinfo(n).file_size, 0,
                f"{n} is empty")

    def test_a_site_role_cannot_take_it(self):
        self.client.force_authenticate(self.pm)
        r = self.client.get("/api/v1/payroll/printer-tool.zip")
        self.assertEqual(r.status_code, 403)

    def test_the_cmd_carries_its_own_powershell(self):
        """One file, not two. A .cmd that needed a .ps1 beside it got copied to
        a Desktop on its own and could not run (owner 2026-08-19)."""
        import io
        import zipfile
        r = self.client.get("/api/v1/payroll/printer-tool.zip")
        z = zipfile.ZipFile(io.BytesIO(r.content))
        cmd = z.read("Print salary slips.cmd").decode("utf-8", "replace")
        marker = chr(35) + ":POWERSHELL"
        self.assertIn(marker, cmd)
        # the bootstrap must not match its own marker, or it would slice itself
        self.assertLess(cmd.index("powershell -NoProfile"), cmd.index(marker))
        body = cmd[cmd.index(marker) + len(marker):]
        self.assertEqual(body.count("{"), body.count("}"))
        for needed in ("TcpClient", "374DE290", "$env:SLIPFILE"):
            self.assertIn(needed, body)


class PayrollSheetQueryTests(TestCase):
    """The salary sheet must cost the same to build whether a site has 9
    workers or 229. SJR's took ~700 queries and seconds to open on a site
    link: paid_window was asked per worker and the Friday-OT parameter read
    per line (owner 2026-09-02)."""

    def setUp(self):
        from .models import (Attendance, EmployeeSiteAllocation,
                             ManpowerCategory, OvertimeRate)
        self.hr = make_user("q_hr", User.Role.HO_HR)
        self.site = Site.objects.create(code="QRY", name="Query Isle",
                                        status=Site.Status.ACTIVE)
        cat = ManpowerCategory.objects.create(
            list_type="DPR", grp="LABOUR", name="Mason", sort_order=10)
        OvertimeRate.objects.create(category=cat, currency="MVR",
                                    rate_per_hour=Decimal("25"),
                                    applies_by_default=True)
        self.emps = []
        for i in range(12):
            e = Employee.objects.create(
                emp_no=f"EMP-9{i:03d}", full_name=f"Worker {i}",
                basic_pay=6000, currency="MVR", job_category=cat)
            EmployeeSiteAllocation.objects.create(
                employee=e, site=self.site, from_date=date(2026, 1, 1))
            Attendance.objects.create(employee=e, site=self.site,
                                      day=date(2026, 5, 4), remark="PRESENT")
            self.emps.append(e)
        # one man the register names but who joined after the month
        late = Employee.objects.create(
            emp_no="EMP-9999", full_name="Late Joiner", basic_pay=6000,
            currency="MVR", job_category=cat, join_date=date(2026, 6, 1))
        EmployeeSiteAllocation.objects.create(
            employee=late, site=self.site, from_date=date(2026, 6, 1))
        Attendance.objects.create(employee=late, site=self.site,
                                  day=date(2026, 5, 20), remark="PRESENT")

    def _queries(self, fn):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        with CaptureQueriesContext(connection) as ctx:
            out = fn()
        return out, len(ctx.captured_queries)

    def test_the_sheet_costs_the_same_at_any_headcount(self):
        from core import payroll
        from core.views_payroll import _run_info
        run = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=5, working_days=31, actor=self.hr)
        self.assertEqual(run.lines.count(), 12)
        data, n = self._queries(lambda: _run_info(run))
        self.assertEqual(len(data["lines"]), 12)
        # A flat budget, not "fewer than before": one more line must not be
        # one more query. 20 is generous; the old code took ~3 per line.
        self.assertLess(n, 20, f"{n} queries to build a 12-line sheet")
        self.assertEqual([m["emp_no"] for m in data["marked_but_unpayable"]],
                         ["EMP-9999"])

    def test_marked_but_unpayable_is_a_fixed_number_of_queries(self):
        from core import payroll
        rows, n = self._queries(lambda: payroll.marked_but_unpayable(
            self.site, "MVR", 2026, 5))
        self.assertEqual([r["emp_no"] for r in rows], ["EMP-9999"])
        # +2 since 2026-10-06: the pay-site map (allocations, marks)
        # +1 since 2026-12-12: the last settled day of the men on the sheet,
        # read once for all of them
        self.assertLess(n, 11, f"{n} queries")

    def test_batched_window_agrees_with_the_per_worker_one(self):
        """Same answer whichever way it is asked — including the cases the
        per-worker path was written around: a late-filed allocation, a
        register that outranks the dates, trailing rest days."""
        from core import payroll
        from .models import Attendance, EmployeeSiteAllocation
        # a man whose allocation was filed a month late: register only
        stray = Employee.objects.create(emp_no="EMP-9800", full_name="Stray",
                                        basic_pay=6000, currency="MVR")
        for d in (3, 4, 5, 6):
            Attendance.objects.create(employee=stray, site=self.site,
                                      day=date(2026, 5, d), remark="PRESENT")
        # a transfer: allocated from the 12th, but marked from the 10th
        moved = Employee.objects.create(emp_no="EMP-9801", full_name="Moved",
                                        basic_pay=6000, currency="MVR")
        EmployeeSiteAllocation.objects.create(
            employee=moved, site=self.site, from_date=date(2026, 5, 12))
        for d in (10, 11, 12, 13):
            Attendance.objects.create(employee=moved, site=self.site,
                                      day=date(2026, 5, d), remark="PRESENT")
        people = self.emps + [stray, moved]
        allocs, spans = payroll.window_inputs([e.id for e in people],
                                              self.site, 2026, 5)
        for e in people:
            self.assertEqual(
                payroll.paid_window(e, self.site, 2026, 5),
                payroll.paid_window(e, self.site, 2026, 5,
                                    allocs=allocs[e.id], span=spans[e.id]),
                e.emp_no)


class UnpaidLeaveWholeMonthTests(TestCase):
    """Five SSL men had moved to Vakkaru but were never taken off the SSL
    roster, so the PM marked their whole month leave-no-pay — and each still
    drew the month's four unmarked Fridays (owner 2026-09-03). A week the
    register marks unpaid throughout earns no rest day."""

    def setUp(self):
        from datetime import date

        from .models import Attendance, EmployeeSiteAllocation
        self.hr = make_user("hr_lw", User.Role.HO_HR)
        self.site = Site.objects.create(code="SSL", name="Soneva",
                                        status=Site.Status.ACTIVE)
        self.emp = Employee.objects.create(emp_no="EMP-9001", full_name="Omar",
                                           basic_pay=7000, currency="MVR")
        EmployeeSiteAllocation.objects.create(employee=self.emp, site=self.site,
                                              from_date=date(2026, 1, 1))
        self.fridays = 0
        for d in range(1, 32):
            day = date(2026, 8, d)
            if day.isoweekday() == 5:
                self.fridays += 1              # nobody ever marks a rest day
                continue
            Attendance.objects.create(employee=self.emp, site=self.site,
                                      day=day, remark="LEAVE")

    def _days(self):
        from core import payroll
        run = payroll.generate_run(site=self.site, currency="MVR", year=2026,
                                   month=8, working_days=31, actor=self.hr)
        return float(run.lines.get(employee=self.emp).days_worked)

    def test_a_month_of_leave_without_pay_pays_nothing(self):
        self.assertEqual(self.fridays, 4)
        self.assertEqual(self._days(), 0.0)

    def test_absent_throughout_pays_nothing_either(self):
        from .models import Attendance
        Attendance.objects.filter(employee=self.emp).update(remark="ABSENT")
        self.assertEqual(self._days(), 0.0)

    def test_paid_leave_throughout_is_still_owed_in_full(self):
        # Paid leave and sickness are days he is owed, so the Fridays stand.
        from .models import Attendance
        Attendance.objects.filter(employee=self.emp).update(
            remark="PAID_LEAVE")
        self.assertEqual(self._days(), 31.0)

    def test_a_week_he_worked_keeps_its_rest_day_however_much_leave(self):
        # The 2026-08-13 rule is untouched: leave costs the day itself, never
        # the Friday of a week he was actually here for.
        from datetime import date

        from .models import Attendance
        Attendance.objects.filter(employee=self.emp).update(remark="PRESENT")
        for d in (10, 11, 12, 13):                   # Mon-Thu of one ISO week
            Attendance.objects.filter(employee=self.emp,
                                      day=date(2026, 8, d)).update(
                remark="LEAVE")
        # 31 − 4 days of leave; Friday the 14th is still his, because he
        # worked the Saturday and Sunday of that same week.
        self.assertEqual(self._days(), 27.0)


class UsdSalaryRunTests(TestCase):
    """USD staff are salaried, not marked.

    Engineers, PMs and office staff paid in USD have no site register to
    count. Their month is apportioned by the dates they joined and left, the
    run waits on nobody's attendance lock, and the overtime the few of them do
    work is rufiyaa, earned beside the rufiyaa crew and paid on that site's
    run (owner 2026-09-05).
    """

    def setUp(self):
        from .models import (EmployeeSiteAllocation, ManpowerCategory,
                             OvertimeRate)
        self.hr = make_user("usd_hr", User.Role.HO_HR)
        self.site = Site.objects.create(code="SJR", name="Jani",
                                        status=Site.Status.ACTIVE)
        self.trade = ManpowerCategory.objects.create(
            list_type="DPR", grp="LABOUR", name="Electrician", sort_order=1)
        self.staff = ManpowerCategory.objects.create(
            list_type="DPR", grp="STAFF", name="Project Manager", sort_order=2)
        # Only the trade category has a rufiyaa OT rate; the staff one has none.
        OvertimeRate.objects.create(category=self.trade, currency="MVR",
                                    rate_per_hour=Decimal("25"),
                                    applies_by_default=True)
        self.pm = self._usd("USD-0001", "Salaried PM", self.staff, "1500")
        self.spark = self._usd("USD-0002", "USD Electrician", self.trade, "700")
        for e in (self.pm, self.spark):
            EmployeeSiteAllocation.objects.create(
                employee=e, site=self.site, from_date=date(2026, 1, 1))
        self.client = APIClient()
        self.client.force_authenticate(self.hr)

    def _usd(self, no, name, cat, pay, join=date(2026, 1, 1)):
        return Employee.objects.create(
            emp_no=no, full_name=name, job_category=cat,
            basic_pay=Decimal(pay), currency="USD", join_date=join)

    def _run(self, currency="USD", site=None, year=2026, month=7):
        from core import payroll
        return payroll.generate_run(
            site=site, currency=currency, year=year, month=month,
            working_days=payroll.month_days(year, month), actor=self.hr)

    def test_a_full_month_pays_the_whole_salary_with_no_register(self):
        from .models import Attendance
        self.assertEqual(Attendance.objects.count(), 0)
        run = self._run()
        line = run.lines.get(employee=self.pm)
        self.assertEqual(float(line.days_worked), 31.0)     # all of July
        self.assertEqual(line.ot_hours, Decimal("0"))
        self.assertEqual(line.fridays_worked, 0)
        from core import payroll
        self.assertEqual(payroll.compute_line(line)["earned_basic"],
                         Decimal("1500.00"))

    def test_the_month_is_apportioned_at_both_ends(self):
        joiner = self._usd("USD-0003", "Mid-month joiner", self.staff, "3100",
                           join=date(2026, 7, 11))
        leaver = self._usd("USD-0004", "Mid-month leaver", self.staff, "3100")
        leaver.left_on = date(2026, 7, 10)
        leaver.save()
        run = self._run()
        # 11 July to 31 July inclusive = 21 days; 1 to 10 July = 10 days.
        self.assertEqual(float(run.lines.get(employee=joiner).days_worked), 21.0)
        self.assertEqual(float(run.lines.get(employee=leaver).days_worked), 10.0)

    def test_the_run_needs_no_attendance_lock(self):
        from .models import TimesheetMonth
        self.assertFalse(TimesheetMonth.objects.filter(
            site=self.site, year=2026, month=7, status="LOCKED").exists())
        r = self.client.post("/api/v1/payroll/runs",
                             {"year": 2026, "month": 7, "currency": "USD"},
                             format="json")
        self.assertEqual(r.status_code, 201, r.data)
        # ...while a rufiyaa run still does.
        r = self.client.post("/api/v1/payroll/runs",
                             {"year": 2026, "month": 7, "currency": "MVR",
                              "site_id": self.site.id}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Lock", r.data["detail"])

    def test_overtime_is_rufiyaa_and_lands_on_the_site_run(self):
        from .models import Attendance, TimesheetMonth
        day = date(2026, 7, 6)                      # a Monday
        Attendance.objects.create(employee=self.spark, site=self.site, day=day,
                                  remark="PRESENT", ot_requested=Decimal("4"),
                                  ot_approved=Decimal("4"))
        TimesheetMonth.objects.create(site=self.site, year=2026, month=7,
                                      status="LOCKED")
        usd = self._run()
        mvr = self._run(currency="MVR", site=self.site)
        # His salary: USD, no overtime on it.
        u = usd.lines.get(employee=self.spark)
        self.assertEqual((u.ot_hours, u.fridays_worked, u.ot_rate),
                         (Decimal("0"), 0, Decimal("0")))
        # His overtime: rufiyaa, on his site's run, at the MVR category rate,
        # and carrying no basic — that is on the USD sheet.
        m = mvr.lines.get(employee=self.spark)
        self.assertEqual((m.basic_pay, m.days_worked, m.ot_hours, m.ot_rate),
                         (Decimal("0"), Decimal("0"), Decimal("4"),
                          Decimal("25")))
        from core import payroll
        money = payroll.compute_line(m)
        self.assertEqual((money["earned_basic"], money["ot_pay"]),
                         (Decimal("0.00"), Decimal("100.00")))
        # The salaried PM has no rufiyaa rate, so no rufiyaa line at all.
        self.assertFalse(mvr.lines.filter(employee=self.pm).exists())

    def test_a_rufiyaa_advance_is_recovered_on_the_usd_line_converted(self):
        from . import fx
        from .models import Document, SalaryAdvance
        doc = Document.objects.create(doc_type="PYR", ref="PYR-USD-001",
                                      site=self.site, doc_date=date(2026, 7, 2),
                                      status="PAID", created_by=self.hr)
        SalaryAdvance.objects.create(
            employee=self.pm, document=doc, amount=Decimal("15420"),
            months=1, period_year=2026, period_month=7,
            kind=SalaryAdvance.Kind.ADVANCE)
        line = self._run().lines.get(employee=self.pm)
        self.assertEqual(fx.usd_rate(), Decimal("15.42"))
        self.assertEqual(line.advance, Decimal("1000.00"))   # 15,420 / 15.42

    def _usd_pyr(self, ref, amount, kind, months, year, month):
        from .models import CostHead, Document, PaymentRequest, SalaryAdvance
        doc = Document.objects.create(doc_type="PYR", ref=ref, site=self.site,
                                      doc_date=date(2026, 7, 2), status="PAID",
                                      created_by=self.hr)
        head = CostHead.objects.get_or_create(code="LABOUR", defaults={
            "name": "Labour", "sort_order": 1})[0]
        PaymentRequest.objects.create(
            document=doc, cost_head=head, payee=self.pm.full_name,
            purpose="advance", amount_requested=amount, currency="USD")
        SalaryAdvance.objects.create(
            employee=self.pm, document=doc, amount=amount, months=months,
            period_year=year, period_month=month, kind=kind)
        return doc

    def test_a_dollar_advance_comes_off_dollar_for_dollar(self):
        """A USD 667 advance was coming off as USD 43: every advance was
        converted as if lent in rufiyaa (owner 2026-11-08)."""
        from .models import SalaryAdvance
        self._usd_pyr("PYR-USD-002", Decimal("667"), SalaryAdvance.Kind.ADVANCE,
                      1, 2026, 7)
        self._usd_pyr("PYR-USD-003", Decimal("500"), SalaryAdvance.Kind.LOAN,
                      2, 2026, 7)
        line = self._run().lines.get(employee=self.pm)
        self.assertEqual((line.advance, line.loan),
                         (Decimal("667.00"), Decimal("250.00")))

    def test_the_command_brings_a_drawn_up_run_into_line(self):
        from io import StringIO

        from django.core.management import call_command

        from .models import SalaryAdvance
        self._usd_pyr("PYR-USD-002", Decimal("667"), SalaryAdvance.Kind.ADVANCE,
                      1, 2026, 7)
        run = self._run()
        line = run.lines.get(employee=self.pm)
        # as the old rule left it
        line.advance = Decimal("43.26")
        line.save(update_fields=["advance"])
        out = StringIO()
        call_command("payroll_recompute_deductions", year=2026, month=7,
                     stdout=out)
        self.assertIn("43.26 -> 667.00", out.getvalue())
        line.refresh_from_db()
        self.assertEqual(line.advance, Decimal("43.26"))      # a report only
        call_command("payroll_recompute_deductions", year=2026, month=7,
                     apply=True, stdout=out)
        line.refresh_from_db()
        self.assertEqual(line.advance, Decimal("667.00"))
        # a locked run is left alone
        run.status = "LOCKED"
        run.save(update_fields=["status"])
        line.advance = Decimal("1.00")
        line.save(update_fields=["advance"])
        call_command("payroll_recompute_deductions", year=2026, month=7,
                     apply=True, stdout=out)
        line.refresh_from_db()
        self.assertEqual(line.advance, Decimal("1.00"))



class UsdSalariesAreTransferredPerPersonTests(UsdSalaryRunTests):
    """Every USD salary goes to that person's own account.

    A rufiyaa site run leaves as one payment and one voucher settles it. The
    combined USD run does not: Finance has to be able to pay some people and
    hold others — a missing account, a dispute, someone already settled on the
    way out — so each salary is its own outstanding obligation (owner
    2026-09-10).
    """

    def _approve(self, run):
        """Take a run to the Director's approval, which is where money starts
        moving."""
        from core import payroll
        from .models import SitePmHistory
        Site.objects.get_or_create(
            code="MLE", defaults={"name": "Head Office",
                                  "status": Site.Status.ACTIVE,
                                  "is_head_office": True})
        director = (User.objects.filter(username="usd_pd").first()
                    or make_user("usd_pd", User.Role.DIRECTOR))
        _, err = payroll.set_run_status(run, "submit", self.hr)
        assert err is None, err
        run.refresh_from_db()
        if run.status == "PM_REVIEW":                 # a site run waits on its PM
            pm = make_user("usd_pm", User.Role.PM, site=self.site)
            SitePmHistory.objects.create(site=self.site, pm_user=pm,
                                         from_date=date(2026, 1, 1))
            _, err = payroll.set_run_status(run, "verify", pm)
            assert err is None, err
            run.refresh_from_db()
        _, err = payroll.set_run_status(run, "approve", director)
        assert err is None, err
        run.refresh_from_db()
        return run

    def test_each_person_becomes_their_own_payable(self):
        from .models import Payable
        run = self._approve(self._run())
        self.assertEqual(run.status, "LOCKED")
        payables = Payable.objects.filter(payroll_line__run=run)
        self.assertEqual(payables.count(), 2)
        self.assertEqual(
            {(p.vendor, p.amount) for p in payables},
            {("Salaried PM", Decimal("1500.00")),
             ("USD Electrician", Decimal("700.00"))})
        # they hang off the run's own PYR, which is its authorisation to pay
        self.assertTrue(all(p.document_id == run.payment_request_id
                            for p in payables))

    def test_reopening_withdraws_the_payables_and_re_approval_raises_fresh_ones(self):
        """The August USD run was reopened twice to correct two men's pay;
        each re-approval raised a new PYR but no payables, because every line
        already had one — hanging off the CANCELLED PYR at the old amounts.
        Finance's list never moved (owner 2026-09-14)."""
        from core import payroll
        from .models import Payable
        run = self._approve(self._run())
        old_pyr = run.payment_request
        _, err = payroll.reopen_run(run, self.hr)
        self.assertIsNone(err)
        self.assertFalse(Payable.objects.filter(payroll_line__run=run).exists())
        line = run.lines.get(employee=self.pm)
        line.allowance = Decimal("150")
        line.save(update_fields=["allowance"])
        run = self._approve(run)
        self.assertEqual(run.status, "LOCKED")
        self.assertNotEqual(run.payment_request_id, old_pyr.id)
        payables = Payable.objects.filter(payroll_line__run=run)
        self.assertEqual(payables.count(), 2)
        self.assertEqual(payables.get(payroll_line=line).amount,
                         Decimal("1650.00"))
        self.assertTrue(all(p.document_id == run.payment_request_id
                            for p in payables))

    def test_a_rufiyaa_site_run_still_pays_as_one(self):
        """The site runs are unchanged: one payment, one voucher."""
        from .models import Payable
        run = self._approve(self._run(currency="MVR", site=self.site, month=7))
        self.assertFalse(
            Payable.objects.filter(payroll_line__run=run).exists())

    def test_the_lump_pyr_is_not_offered_to_finance_as_well(self):
        """Two routes to the same money is how it gets paid twice."""
        from core import vouchers
        run = self._approve(self._run())
        refs = [d.ref for d in vouchers.awaiting_voucher()]
        self.assertNotIn(run.payment_request.ref, refs)

    def test_a_salary_payable_is_in_the_currency_of_the_run(self):
        """Hard-coding rufiyaa put a USD salary on a rufiyaa voucher."""
        from core import vouchers
        from .models import Payable
        run = self._approve(self._run())
        p = Payable.objects.filter(payroll_line__run=run).first()
        self.assertEqual(vouchers.payable_currency(p), "USD")

    def test_paying_one_person_settles_only_that_person(self):
        from core import vouchers
        from .models import CostPosting, Payable
        run = self._approve(self._run())
        posted_before = CostPosting.objects.count()
        p = Payable.objects.get(payroll_line__employee=self.pm)
        self.assertIsNone(vouchers.settle_payable(p, self.hr, "TRF-11"))
        p.refresh_from_db()
        self.assertEqual(p.status, "SETTLED")
        self.assertEqual(p.settled_ref, "TRF-11")
        # the run booked the month's labour as Incurred when it locked;
        # paying a person posts his salary as Paid and nothing Incurred, so
        # the month is still counted once (owner 2026-10-12)
        new = CostPosting.objects.order_by("id")[posted_before:]
        self.assertTrue(new)
        self.assertEqual({(x.state, x.payroll_line_id) for x in new},
                         {("PAID", p.payroll_line_id)})
        self.assertEqual(sum(x.amount for x in new), p.amount)
        # the other one is untouched, and the PYR stays open
        other = Payable.objects.get(payroll_line__employee=self.spark)
        self.assertEqual(other.status, "OUTSTANDING")
        run.payment_request.refresh_from_db()
        self.assertNotEqual(run.payment_request.status, "PAID")

    def test_the_run_closes_when_the_last_person_is_paid(self):
        from core import vouchers
        from .models import Payable
        run = self._approve(self._run())
        for p in Payable.objects.filter(payroll_line__run=run):
            vouchers.settle_payable(p, self.hr, "TRF-12")
        run.payment_request.refresh_from_db()
        self.assertEqual(run.payment_request.status, "PAID")

    def test_finance_is_told_who_has_no_account_on_file(self):
        """A salary cannot be transferred without one, and Finance should see
        that on the queue rather than at the bank."""
        self._approve(self._run())
        self.pm.bank_name = "BML"
        self.pm.bank_account_no = "7730000123456"
        self.pm.save(update_fields=["bank_name", "bank_account_no"])
        finance = make_user("usd_fin", User.Role.FINANCE)
        self.client.force_authenticate(finance)
        rows = {r["payee"]: r for r in
                self.client.get("/api/v1/finance/payables").data["payables"]}
        self.assertEqual(rows["Salaried PM"]["group"], "SALARY")
        self.assertTrue(rows["Salaried PM"]["payable_now"])
        self.assertEqual(rows["Salaried PM"]["account_tail"], "3456")
        self.assertEqual(rows["Salaried PM"]["currency"], "USD")
        self.assertFalse(rows["USD Electrician"]["payable_now"])

    def test_a_site_user_cannot_see_where_the_money_goes(self):
        """Account details sit with pay: HR keeps them, Finance uses them."""
        self.pm.bank_account_no = "7730000123456"
        self.pm.save(update_fields=["bank_account_no"])
        se = make_user("usd_se", User.Role.SITE_ENGINEER, site=self.site)
        self.client.force_authenticate(se)
        r = self.client.get(f"/api/v1/employees/{self.pm.id}")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertNotIn("bank_account_no", r.data)
        self.assertNotIn("bank_name", r.data)



class SettlementIsNotTheMonthlyRunTests(TestCase):
    """VKR settled twenty leavers mid-August; the settlement was then counted
    as August's run — "Run made" on the generate table, and "already exists"
    when HR tried to generate the monthly run (owner 2026-09-13)."""

    def setUp(self):
        from .tests import make_user
        from .models import Site, User
        self.site = Site.objects.create(code="STL", name="Settle Isle",
                                        status=Site.Status.ACTIVE)
        self.hr = make_user("stl_hr", User.Role.HO_HR)
        self.client = APIClient()
        self.client.force_authenticate(self.hr)

    def _settlement(self):
        from datetime import date
        from .models import Employee, EmployeeSiteAllocation, PayrollRun
        # the readiness table lists staffed sites only
        emp = Employee.objects.create(emp_no="EMP-8801", full_name="Stays",
                                      currency="MVR", is_active=True,
                                      join_date=date(2026, 1, 1))
        EmployeeSiteAllocation.objects.create(employee=emp, site=self.site,
                                              from_date=date(2026, 1, 1))
        return PayrollRun.objects.create(
            site=self.site, kind="SETTLEMENT", currency="MVR", year=2026,
            month=8, working_days=30, last_working_day=date(2026, 8, 24),
            status="LOCKED", created_by=self.hr)

    def test_a_settlement_alone_is_not_run_made(self):
        self._settlement()
        r = self.client.get("/api/v1/payroll/readiness?year=2026&month=8")
        self.assertEqual(r.status_code, 200, r.data)
        row = [x for x in r.data["sites"] if x["site_code"] == "STL"][0]
        self.assertFalse(row["has_run"])

    def test_the_monthly_run_can_still_be_generated_after_a_settlement(self):
        from .models import TimesheetMonth, PayrollRun
        self._settlement()
        TimesheetMonth.objects.create(site=self.site, year=2026, month=8,
                                      status="LOCKED")
        r = self.client.post("/api/v1/payroll/runs",
                             {"site_id": self.site.id, "year": 2026,
                              "month": 8, "currency": "MVR",
                              "working_days": 30}, format="json")
        self.assertNotEqual(r.status_code, 400, r.data)
        self.assertTrue(PayrollRun.objects.filter(
            site=self.site, year=2026, month=8, kind="MONTHLY").exists())


class CashDenominationTests(PayrollRunTests):
    """Salaries are paid in cash, so the report says which notes to draw —
    counted per pay packet, not on the total (owner 2026-10-03)."""

    def _run(self):
        data = self.client.post("/api/v1/payroll/runs", {
            "site_id": self.site.id, "year": 2026, "month": 5,
            "working_days": 31}, format="json").data
        from .models import PayrollRun
        return PayrollRun.objects.get(pk=data["id"])

    def _second_worker(self):
        from datetime import date

        from .models import EmployeeSiteAllocation
        emp = Employee.objects.create(
            emp_no="EMP-0002", full_name="Rahim", job_category=self.mason,
            basic_pay=Decimal("6200"), currency="MVR")
        EmployeeSiteAllocation.objects.create(employee=emp, site=self.site,
                                              from_date=date(2026, 1, 1))
        self._mark_month(2026, 5, emp=emp)
        return emp

    def test_notes_are_counted_per_packet_not_on_the_total(self):
        from . import payroll
        self._second_worker()
        run = self._run()
        # 6,200 each: the total 12,400 would be twelve 1000s and four 100s,
        # which cannot be split into two packets of 6,200.
        counts = payroll.denominations(run)["site"]["counts"]
        self.assertEqual(counts[1000], 12)
        self.assertEqual(counts[100], 4)
        # A run drawn up before the rounding rule still pays to the laari.
        run.round_to = 0
        run.save()
        run.lines.update(allowance=Decimal("350.50"))
        run = type(run).objects.get(pk=run.pk)
        den = payroll.denominations(run)["site"]
        self.assertEqual(den["counts"][500], 2)
        self.assertEqual(den["counts"][50], 2)
        self.assertEqual(den["packets"], 2)
        self.assertEqual(den["change"], Decimal("1.00"))
        self.assertEqual(den["total"], Decimal("13101.00"))
        value = sum(d * n for d, n in den["counts"].items())
        self.assertEqual(value + den["change"], den["total"])

    def test_a_split_is_two_packets_and_an_excluded_line_none(self):
        from . import payroll
        other = self._second_worker()
        run = self._run()
        line = run.lines.get(employee=self.emp)
        line.amount_to_site = Decimal("4000")
        line.amount_to_office = Decimal("2200")
        line.save()
        gone = run.lines.get(employee=other)
        gone.excluded = True
        gone.save()
        den = payroll.denominations(run)
        self.assertEqual(den["site"]["counts"][1000], 4)
        self.assertEqual(den["site"]["packets"], 1)
        self.assertEqual(den["office"]["counts"][1000], 2)
        self.assertEqual(den["office"]["counts"][100], 2)
        self.assertEqual(den["office"]["total"], Decimal("2200"))

    def test_a_usd_run_has_no_cash_summary(self):
        from . import payroll
        from .models import PayrollRun
        run = PayrollRun(currency="USD", year=2026, month=5)
        self.assertIsNone(payroll.denominations(run))

    def test_the_report_and_the_month_sheet_carry_the_notes(self):
        import fitz
        run = self._run()
        r = self.client.get(f"/api/v1/payroll/runs/{run.id}/report.pdf")
        self.assertEqual(r.status_code, 200)
        doc = fitz.open("pdf", r.content)
        text = "".join(p.get_text() for p in doc)
        doc.close()
        self.assertIn("Cash denominations", text)
        self.assertIn("CASH TO DRAW", text)
        r = self.client.get("/api/v1/payroll/cash.pdf?year=2026&month=5")
        self.assertEqual(r.status_code, 200)
        doc = fitz.open("pdf", r.content)
        text = "".join(p.get_text() for p in doc)
        doc.close()
        self.assertIn("SALARY CASH REQUIREMENT", text)
        self.assertIn("VKR", text)
        self.assertIn("6,200.00", text)

    def test_the_handover_sheet_lists_each_packet_to_sign_for(self):
        """Salaries are handed over in cash; the worker signs against the
        amount (owner 2026-10-08). An excluded man has no row, a split pay
        shows the site part he signs for, a USD run has nothing to sign."""
        import fitz
        from .models import PayrollRun
        emp2 = self._second_worker()
        run = self._run()
        line = run.lines.get(employee=self.emp)
        line.amount_to_site = Decimal("4000")
        line.amount_to_office = Decimal("2200")
        line.save()
        gone = run.lines.get(employee=emp2)
        gone.excluded = True
        gone.save()
        r = self.client.get(f"/api/v1/payroll/runs/{run.id}/handover.pdf")
        self.assertEqual(r.status_code, 200)
        self.assertIn("salary-handover-", r["Content-Disposition"])
        doc = fitz.open("pdf", r.content)
        text = "".join(p.get_text() for p in doc)
        doc.close()
        self.assertIn("SALARY HANDOVER SHEET", text)
        self.assertIn(self.emp.full_name, text)
        self.assertNotIn("Rahim", text)
        self.assertIn("4,000.00", text)
        self.assertIn("2,200.00", text)
        self.assertIn("Via office", text)
        self.assertIn("WITNESSED BY (SITE PM)", text)
        # the site PM prints it on pay day
        self.client.force_authenticate(self.pm)
        self.assertEqual(self.client.get(
            f"/api/v1/payroll/runs/{run.id}/handover.pdf").status_code, 200)
        usd = PayrollRun.objects.create(currency="USD", year=2026, month=5,
                                        working_days=31, created_by=self.hr)
        self.client.force_authenticate(self.hr)
        self.assertEqual(self.client.get(
            f"/api/v1/payroll/runs/{usd.id}/handover.pdf").status_code, 400)

    def test_the_month_sheet_is_not_for_site_roles(self):
        self.client.force_authenticate(self.pm)
        r = self.client.get("/api/v1/payroll/cash.pdf?year=2026&month=5")
        self.assertEqual(r.status_code, 403)
        self.client.force_authenticate(self.hr)
        r = self.client.get("/api/v1/payroll/cash.pdf?year=2026")
        self.assertEqual(r.status_code, 400)


class NetRoundingTests(CashDenominationTests):
    """Cash is paid in notes, so a rufiyaa net is rounded UP to the nearest
    5 (owner 2026-10-03). The few rufiyaa added are shown apart."""

    def test_net_is_rounded_up_and_the_sheet_still_adds_up(self):
        from . import payroll
        run = self._run()
        self.assertEqual(run.round_to, 5)
        line = run.lines.get()
        line.allowance = Decimal("331.26")
        line.advance = Decimal("100")
        line.save()
        m = payroll.compute_line(line)
        self.assertEqual(m["gross"], Decimal("6531.26"))
        self.assertEqual(m["net"], Decimal("6435.00"))
        self.assertEqual(m["rounding"], Decimal("3.74"))
        self.assertEqual(m["gross"] - m["deductions"] + m["rounding"],
                         m["net"])
        den = payroll.denominations(run)["site"]
        self.assertEqual(den["change"], Decimal("0"))
        self.assertEqual(den["counts"][2] + den["counts"][1], 0)

    def test_an_exact_multiple_and_a_nil_pay_are_left_alone(self):
        from . import payroll
        run = self._run()
        line = run.lines.get()
        self.assertEqual(payroll.compute_line(line)["rounding"], Decimal("0"))
        line.advance = Decimal("7000")
        line.save()
        m = payroll.compute_line(line)
        self.assertEqual(m["net"], Decimal("-800.00"))
        self.assertEqual(m["rounding"], Decimal("0"))

    def test_an_earlier_run_is_untouched_until_refreshed(self):
        from . import payroll
        run = self._run()
        type(run).objects.filter(pk=run.pk).update(round_to=0)
        run.refresh_from_db()
        line = run.lines.get()
        line.allowance = Decimal("1.26")
        line.save()
        self.assertEqual(payroll.compute_line(line)["net"],
                         Decimal("6201.26"))
        payroll.refresh_run(run, self.hr)
        run.refresh_from_db()
        self.assertEqual(run.round_to, 5)
        self.assertEqual(payroll.compute_line(run.lines.get())["net"],
                         Decimal("6205.00"))

    def test_the_company_can_change_or_switch_off_the_rounding(self):
        from .models import CompanyParameter
        CompanyParameter.objects.update_or_create(
            key="payroll_round_to", defaults={"value": "0"})
        self.assertEqual(self._run().round_to, 0)

    def test_usd_is_not_rounded_but_a_rufiyaa_settlement_is(self):
        from . import payroll
        from .models import PayrollRun
        self.assertEqual(payroll.run_rounding(
            PayrollRun(currency="USD", year=2026, month=5)), 0)
        self.assertEqual(payroll.run_rounding(
            PayrollRun(currency="USD", kind="SETTLEMENT", year=2026,
                       month=5)), 0)
        # a demobilised man gets a cash packet too (owner 2026-11-14)
        self.assertEqual(payroll.run_rounding(
            PayrollRun(currency="MVR", kind="SETTLEMENT", year=2026,
                       month=5)), 5)

    def test_the_rounding_is_labour_cost_when_the_run_is_locked(self):
        run = self._run()
        line = run.lines.get()
        line.allowance = Decimal("1.26")
        line.save()
        for action, who in (("submit", self.hr), ("verify", self.pm),
                            ("approve", self.director), ("lock", self.hr)):
            self.client.force_authenticate(who)
            r = self.client.post(f"/api/v1/payroll/runs/{run.id}",
                                 {"action": action}, format="json")
            self.assertEqual(r.status_code, 200, r.data)
        posted = sum(p.amount for p in self.CostPosting.objects.filter(
            site=self.site, source="STAFF", amount__gt=0))
        self.assertEqual(posted, Decimal("6205.00"))


class DeductionOnceAMonthTests(PaidWindowTests):
    """The month's advance is recovered once. A transfer is now one line on
    one run (owner 2026-10-06), so this is a safety net: a man who somehow
    has a line on two runs of the month is charged on the first only."""

    def _advance(self, emp, amount="900"):
        from .models import Document, SalaryAdvance
        doc = Document.objects.create(
            doc_type="PYR", ref=f"PYR-ADV-{emp.emp_no}", site=self.site,
            doc_date=date(2026, 7, 2), status="AUTHORISED", created_by=self.hr)
        SalaryAdvance.objects.create(
            employee=emp, document=doc, kind="ADVANCE",
            amount=Decimal(amount), months=1, period_year=2026,
            period_month=7)

    def _line(self, run, emp_no):
        return run.lines.get(employee__emp_no=emp_no)

    def _stray_run(self):
        """A run of the same month with a line nothing generated."""
        from .models import PayrollRun
        return PayrollRun.objects.create(site=self.other, currency="MVR",
                                         year=2026, month=7, working_days=31,
                                         created_by=self.hr)

    def test_a_transfer_is_charged_once_on_its_one_line(self):
        emp = self._worker("W-ADV", date(2026, 7, 1), to_date=date(2026, 7, 11))
        self._worker("W-ADV", date(2026, 7, 12), site=self.other)
        self._advance(emp)
        here = self._run()
        there = payroll.generate_run(site=self.other, currency="MVR",
                                     year=2026, month=7, working_days=31,
                                     actor=self.hr)
        self.assertFalse(here.lines.filter(employee=emp).exists())
        self.assertEqual(self._line(there, "W-ADV").advance, Decimal("900"))

    def test_a_second_line_in_the_month_takes_none(self):
        from .models import PayrollLine
        emp = self._worker("W-ADV2", date(2026, 7, 1))
        self._advance(emp)
        here = self._run()
        self.assertEqual(self._line(here, "W-ADV2").advance, Decimal("900"))
        stray = self._stray_run()
        self.assertEqual(payroll.deductions_on_run(emp, stray)["advance"],
                         Decimal("0"))
        # ...unless the first line is excluded (settled on the way out)
        payroll.set_excluded(self._line(here, "W-ADV2"), True,
                             "settled in cash", self.hr)
        self.assertEqual(payroll.deductions_on_run(emp, stray)["advance"],
                         Decimal("900"))
        PayrollLine.objects.create(run=stray, employee=emp, site=self.other,
                                   basic_pay=Decimal("3100"),
                                   days_worked=Decimal("31"))
        self.assertEqual(payroll.deductions_on_run(emp, here)["advance"],
                         Decimal("900"))

    def test_the_old_sites_run_drops_a_moved_man_on_refresh(self):
        """September's drafts, drawn up under the old rule: refreshing the
        old site's run takes the moved man off it and says so."""
        emp = self._worker("W-MOVED", date(2026, 7, 1))
        self._advance(emp)
        here = self._run()
        self.assertEqual(self._line(here, "W-MOVED").advance, Decimal("900"))
        # moved after the run was drawn up — the transfer closes the old
        # allocation and re-tags his days from the 12th
        from . import merge_employees
        merge_employees.transfer_from(emp, self.other, date(2026, 7, 12),
                                      self.hr)
        summary, err = payroll.refresh_run(here, self.hr)
        self.assertIsNone(err)
        self.assertEqual(summary["moved_to_other_site"], ["W-MOVED"])
        self.assertFalse(here.lines.filter(employee=emp).exists())
        there = payroll.generate_run(site=self.other, currency="MVR",
                                     year=2026, month=7, working_days=31,
                                     actor=self.hr)
        line = self._line(there, "W-MOVED")
        self.assertEqual((line.advance, float(line.days_worked)),
                         (Decimal("900"), 31.0))

    def test_a_moved_mans_hand_entries_stay_and_are_reported(self):
        emp = self._worker("W-HAND", date(2026, 7, 1))
        here = self._run()
        here.lines.filter(employee=emp).update(allowance=Decimal("250"))
        from . import merge_employees
        merge_employees.transfer_from(emp, self.other, date(2026, 7, 12),
                                      self.hr)
        summary, _ = payroll.refresh_run(here, self.hr)
        self.assertEqual(summary["moved_to_other_site"], ["W-HAND"])
        self.assertTrue(here.lines.filter(employee=emp).exists())  # kept
