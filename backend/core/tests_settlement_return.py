"""A man settled part-way through a month who is at work again before it ends.

The case (HR 2026-12-12): a worker was settled at one site on the 12th of
November with the rest of a demobilised batch, taken on again at another site
on the 25th, and was on no November run. Two rules each kept him off: a locked
settlement took him off every run of the month, and his new allocation was
dated the day the Director approved it — the 1st of December — so the month
still belonged to the site he had left.

November 2026: the 1st is a Sunday; Fridays are the 6th, 13th, 20th and 27th.
"""
from datetime import date
from decimal import Decimal

from django.test import TestCase

from .models import (Attendance, Employee, EmployeeSiteAllocation,
                     ManpowerCategory, OvertimeRate, Site, User)
from .payroll import (eligible_workers, generate_run, lock_run, paid_window,
                      pay_site_map, refresh_run)
from .payroll_settlement import generate_settlement, preview, unpaid_months
from .tests import make_user

WEEK = [6, 7, 1, 2, 3, 4]                    # Sat–Thu, Friday the rest day


class SettledAndBackTests(TestCase):
    def setUp(self):
        self.old = Site.objects.create(code="OLD", name="Old site",
                                       status=Site.Status.ACTIVE,
                                       working_days=WEEK)
        self.new = Site.objects.create(code="NEW", name="New site",
                                       status=Site.Status.ACTIVE,
                                       working_days=WEEK)
        self.hr = make_user("hr_back", User.Role.HO_HR)
        self.cat = ManpowerCategory.objects.create(name="Mason",
                                                   list_type="DPR",
                                                   sort_order=1)
        OvertimeRate.objects.create(category=self.cat, currency="MVR",
                                    rate_per_hour=Decimal("25"),
                                    applies_by_default=True)

    def _worker(self, no, site=None, join=date(2026, 11, 1)):
        e = Employee.objects.create(
            emp_no=no, full_name=f"Worker {no}", basic_pay=Decimal("6000"),
            currency="MVR", job_category=self.cat, join_date=join,
            employment_type="CONTRACT", engagement_type="DIRECT")
        EmployeeSiteAllocation.objects.create(employee=e,
                                              site=site or self.old,
                                              from_date=join)
        return e

    def _mark(self, emp, site, days, remark="PRESENT"):
        for d in days:
            Attendance.objects.create(employee=emp, site=site,
                                      day=date(2026, 11, d), remark=remark,
                                      entered_by=self.hr)

    def _settle(self, emp, day, site=None):
        run, msg = generate_settlement(
            site=site or self.old, employees=[emp],
            last_working_day=date(2026, 11, day), reason="Demobilised",
            actor=self.hr)
        self.assertIsNone(msg, msg)
        lock_run(run, self.hr)
        return run

    def _back(self, emp, site, alloc_from, join=None):
        """Taken on again: active, a new allocation, and the join date the
        site gives him."""
        emp.is_active = True
        emp.left_on = None
        if join:
            emp.join_date = join
        emp.save()
        EmployeeSiteAllocation.objects.create(employee=emp, site=site,
                                              from_date=alloc_from)

    # ---- the case itself -------------------------------------------------

    def _the_case(self):
        emp = self._worker("EMP-R1")
        self._mark(emp, self.old, [1, 2, 3, 4, 5, 7, 8, 9, 10, 11, 12],
                   remark="ABSENT")
        self._settle(emp, 12)
        self._back(emp, self.new, date(2026, 12, 1), join=date(2026, 11, 25))
        self._mark(emp, self.new, [25, 26, 28, 29, 30])
        return emp

    def test_he_is_paid_for_the_days_since_at_the_site_he_came_back_to(self):
        emp = self._the_case()
        self.assertEqual(pay_site_map(2026, 11, [emp.id])[emp.id],
                         self.new.id)
        self.assertIn(emp, list(eligible_workers(self.new, "MVR", 2026, 11)))
        self.assertNotIn(emp,
                         list(eligible_workers(self.old, "MVR", 2026, 11)))
        run = generate_run(site=self.new, currency="MVR", year=2026, month=11,
                           working_days=30, actor=self.hr)
        line = run.lines.get(employee=emp)
        # 25, 26, the Friday between, 28, 29 and 30
        self.assertEqual(line.days_worked, Decimal("6"))
        self.assertEqual(line.site_id, self.new.id)
        self.assertEqual([p["site"] for p in line.site_split], [self.new.id])

    def test_a_refresh_brings_him_onto_a_run_already_drawn_up(self):
        """The runs existed when HR found him missing."""
        other = self._worker("EMP-R2", site=self.new)
        self._mark(other, self.new, [1, 2, 3])
        run = generate_run(site=self.new, currency="MVR", year=2026, month=11,
                           working_days=30, actor=self.hr)
        emp = self._the_case()
        summary, msg = refresh_run(run, self.hr)
        self.assertIsNone(msg, msg)
        self.assertEqual(summary["added"], [emp.emp_no])
        self.assertEqual(run.lines.get(employee=emp).days_worked,
                         Decimal("6"))

    # ---- back at the same site -------------------------------------------

    def _same_site(self):
        emp = self._worker("EMP-R3")
        self._mark(emp, self.old, [1, 2, 3, 4, 5, 7, 8, 9, 10, 11, 12])
        settlement = self._settle(emp, 13)
        self._back(emp, self.old, date(2026, 11, 14))
        self._mark(emp, self.old,
                   [14, 15, 16, 17, 18, 19, 21, 22, 23, 24, 25, 26])
        return emp, settlement

    def test_the_settled_days_are_not_paid_a_second_time(self):
        emp, settlement = self._same_site()
        self._mark(emp, self.old, [28, 29, 30])
        settled = settlement.lines.get(employee=emp).days_worked
        self.assertEqual(settled, Decimal("13"))         # the 1st to the 13th
        self.assertEqual(paid_window(emp, self.old, 2026, 11),
                         (date(2026, 11, 14), date(2026, 11, 30)))
        run = generate_run(site=self.old, currency="MVR", year=2026, month=11,
                           working_days=30, actor=self.hr)
        monthly = run.lines.get(employee=emp).days_worked
        self.assertEqual(monthly, Decimal("17"))         # the 14th to the 30th
        self.assertEqual(settled + monthly, Decimal("30"))

    def test_settled_again_in_the_month_he_is_paid_the_days_between(self):
        """Back on the 14th, gone for good on the 26th, before the month's
        own run: the second settlement is the only thing that can pay him."""
        emp, _first = self._same_site()
        self.assertIn((2026, 11),
                      unpaid_months(emp, self.old, date(2026, 11, 26)))
        row = preview(self.old, [emp], date(2026, 11, 26))[0]
        nov = [m for m in row["months"] if m["month"] == 11][0]
        self.assertEqual(nov["start"], date(2026, 11, 14))
        self.assertEqual(nov["days"], Decimal("13"))     # the 14th to the 26th
        second = self._settle(emp, 26)
        self.assertEqual(second.lines.get(employee=emp).days_worked,
                         Decimal("13"))
        # ...and that closes the month for him: nothing is left for a run
        self.assertNotIn(emp,
                         list(eligible_workers(self.old, "MVR", 2026, 11)))

    # ---- what must not change --------------------------------------------

    def test_a_man_who_has_gone_is_still_off_the_run_whatever_is_marked(self):
        """The stated last day outranks a register that kept marking him."""
        emp = self._worker("EMP-R4")
        self._mark(emp, self.old, [1, 2, 3, 4, 5, 7, 8, 9, 10, 11, 12,
                                   14, 15, 16, 17])
        self._settle(emp, 12)
        self.assertNotIn(emp,
                         list(eligible_workers(self.old, "MVR", 2026, 11)))
        run = generate_run(site=self.old, currency="MVR", year=2026, month=11,
                           working_days=30, actor=self.hr)
        self.assertFalse(run.lines.filter(employee=emp).exists())

    def test_a_month_before_the_settlement_keeps_its_window(self):
        """Only the month the settlement ended in is cut."""
        emp = self._worker("EMP-R5", join=date(2026, 10, 1))
        Attendance.objects.create(employee=emp, site=self.old,
                                  day=date(2026, 10, 5), remark="PRESENT",
                                  entered_by=self.hr)
        self._mark(emp, self.old, [1, 2, 3])
        self._settle(emp, 12)
        start, end = paid_window(emp, self.old, 2026, 10)
        self.assertEqual(start, date(2026, 10, 1))
        self.assertLessEqual(start, end)


class PaySiteFollowsTheRegisterTests(TestCase):
    def setUp(self):
        self.a = Site.objects.create(code="PSA", name="Site A",
                                     status=Site.Status.ACTIVE,
                                     working_days=WEEK)
        self.b = Site.objects.create(code="PSB", name="Site B",
                                     status=Site.Status.ACTIVE,
                                     working_days=WEEK)
        self.hr = make_user("hr_ps", User.Role.HO_HR)
        self.emp = Employee.objects.create(
            emp_no="EMP-P1", full_name="Worker P1", basic_pay=Decimal("6000"),
            currency="MVR", join_date=date(2026, 8, 1),
            employment_type="CONTRACT", engagement_type="DIRECT")
        EmployeeSiteAllocation.objects.create(
            employee=self.emp, site=self.a, from_date=date(2026, 8, 1),
            to_date=date(2026, 11, 12))

    def _mark(self, site, day):
        Attendance.objects.create(employee=self.emp, site=site,
                                  day=date(2026, 11, day), remark="PRESENT",
                                  entered_by=self.hr)

    def test_a_leaver_stays_with_the_site_he_left(self):
        self._mark(self.a, 10)
        self.assertEqual(pay_site_map(2026, 11)[self.emp.id], self.a.id)

    def test_marked_elsewhere_after_his_allocation_closed_he_is_paid_there(self):
        """The new allocation is dated next month; the register is not."""
        self._mark(self.a, 10)
        self._mark(self.b, 25)
        EmployeeSiteAllocation.objects.create(
            employee=self.emp, site=self.b, from_date=date(2026, 12, 1))
        self.assertEqual(pay_site_map(2026, 11)[self.emp.id], self.b.id)

    def test_a_stray_mark_does_not_move_a_man_still_allocated(self):
        EmployeeSiteAllocation.objects.filter(employee=self.emp).update(
            to_date=None)
        self._mark(self.a, 10)
        self._mark(self.b, 25)
        self.assertEqual(pay_site_map(2026, 11)[self.emp.id], self.a.id)

    def test_a_mark_elsewhere_before_he_left_does_not_move_him(self):
        self._mark(self.b, 5)
        self._mark(self.a, 10)
        self.assertEqual(pay_site_map(2026, 11)[self.emp.id], self.a.id)
