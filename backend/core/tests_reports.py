"""Management reports (owner 2026-11-07): read by the named ExCom members
company-wide and by a PM for their own sites; nobody else."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from .models import (AuditLog, Boq, Employee, ManpowerCategory, PayrollLine,
                     PayrollRun, ProgrammeActivity, Project, Site,
                     SitePmHistory, User, Variation, VariationItem)
from .tests import make_user

D = Decimal


class ReportCase(TestCase):
    def setUp(self):
        self.sjr = Site.objects.create(code="SJR", name="Soneva Jani",
                                       status=Site.Status.ACTIVE)
        self.vkr = Site.objects.create(code="VKR", name="Vakkaru",
                                       status=Site.Status.ACTIVE)
        self.director = make_user("rp_pd", User.Role.DIRECTOR)
        self.qs = make_user("rp_qs", User.Role.QS)
        self.fin = make_user("rp_fin", User.Role.FINANCE)
        self.admin = make_user("rp_admin", User.Role.ADMIN)
        for u in (self.director, self.qs):
            u.excom = True
            u.save(update_fields=["excom"])
        self.pm = make_user("rp_pm", User.Role.PM)
        SitePmHistory.objects.create(site=self.sjr, pm_user=self.pm,
                                     from_date=date(2026, 1, 1))
        self.c = APIClient()

    def get(self, user, path, **params):
        self.c.force_authenticate(user)
        return self.c.get(path, params)

    def report(self, user, key, site, start="2026-10-01", end="2026-10-31",
            **extra):
        return self.get(user, f"/api/v1/reports/{key}", site=site,
                        **{"from": start, "to": end}, **extra)


class AccessTests(ReportCase):
    def test_only_excom_pms_and_admin_read_reports(self):
        self.assertEqual(self.get(self.fin, "/api/v1/reports").status_code,
                         403)
        self.assertEqual(self.report(self.fin, "revenue",
                                     self.sjr.id).status_code, 403)

    def test_nothing_is_closed_to_admin(self):
        """Admin reads what an ExCom member does, without being named to the
        committee (owner 2026-12-20)."""
        self.assertFalse(self.admin.excom)
        d = self.get(self.admin, "/api/v1/reports").data
        self.assertTrue(d["company"])
        self.assertEqual([s["code"] for s in d["sites"]], ["SJR", "VKR"])
        self.assertEqual({r["key"] for r in d["reports"]},
                         {r["key"] for r in
                          self.get(self.qs, "/api/v1/reports").data["reports"]})
        self.assertEqual(self.report(self.admin, "revenue",
                                     self.sjr.id).status_code, 200)
        self.assertEqual(self.report(self.admin, "revenue",
                                     "all").status_code, 200)
        from . import reports as rp
        ctx = rp.Context(user=self.admin, sites=[self.sjr], company=True,
                         start=date.today(), end=date.today())
        self.assertTrue(ctx.sees_pay)

    def test_excom_sees_every_site_and_the_company(self):
        d = self.get(self.qs, "/api/v1/reports").data
        self.assertTrue(d["company"])
        self.assertEqual([s["code"] for s in d["sites"]], ["SJR", "VKR"])
        self.assertEqual({r["key"] for r in d["reports"]},
                         {"performance", "pnl", "revenue", "cost", "manpower",
                          "progress", "variations", "aging", "cashflow",
                          "exceptions", "pack"})
        self.assertEqual(self.report(self.qs, "revenue", "all").status_code, 200)

    def test_a_pm_sees_only_their_own_sites_and_nothing_company_wide(self):
        d = self.get(self.pm, "/api/v1/reports").data
        self.assertFalse(d["company"])
        self.assertEqual([s["code"] for s in d["sites"]], ["SJR"])
        self.assertNotIn("cashflow", {r["key"] for r in d["reports"]})
        self.assertEqual(self.report(self.pm, "cashflow", self.sjr.id)
                         .status_code, 400)
        self.assertEqual(self.report(self.pm, "progress", "all").status_code, 403)
        self.assertEqual(self.report(self.pm, "progress", self.vkr.id)
                         .status_code, 400)
        self.assertEqual(self.report(self.pm, "progress", self.sjr.id)
                         .status_code, 200)

    def test_a_pm_who_has_moved_on_loses_the_site(self):
        SitePmHistory.objects.filter(pm_user=self.pm).update(
            to_date=date(2026, 10, 1))
        self.assertEqual(self.get(self.pm, "/api/v1/reports").data["sites"],
                         [])

    def test_every_run_is_audited(self):
        self.report(self.qs, "revenue", "all")
        a = AuditLog.objects.get(event="REPORT_RUN")
        self.assertEqual((a.detail["report"], a.detail["scope"]),
                         ("revenue", "all"))

    def test_bad_periods_are_refused(self):
        self.assertEqual(self.report(self.qs, "revenue", "all", start="x")
                         .status_code, 400)
        self.assertEqual(self.report(self.qs, "revenue", "all",
                                  start="2026-10-31", end="2026-10-01")
                         .status_code, 400)

    def test_only_admin_sets_excom_and_it_is_audited(self):
        self.c.force_authenticate(self.fin)
        self.assertEqual(self.c.post(f"/api/v1/users/{self.fin.id}/excom",
                                     {"on": True}, format="json").status_code,
                         403)
        self.c.force_authenticate(self.admin)
        r = self.c.post(f"/api/v1/users/{self.fin.id}/excom", {"on": True},
                        format="json")
        self.assertTrue(r.data["excom"])
        self.assertTrue(AuditLog.objects.filter(event="USER_EXCOM").exists())
        # a plain edit cannot set it
        self.c.patch(f"/api/v1/users/{self.pm.id}", {"excom": True},
                     format="json")
        self.pm.refresh_from_db()
        self.assertFalse(self.pm.excom)


class RevenueTests(ReportCase):
    def test_contract_variations_and_what_is_with_the_client(self):
        p = Project.objects.create(site=self.sjr, code="P1", title="Villas",
                                   status="ACTIVE",
                                   contract_value=D("100000"))
        Boq.objects.create(project=p, currency="USD")
        for seq, status, rate in ((1, "APPROVED", "5000"),
                                  (2, "SUBMITTED", "2000")):
            v = Variation.objects.create(project=p, seq=seq,
                                         ref=f"VO-0{seq}", title="Extra",
                                         status=status,
                                         sent_at=date(2026, 10, 1))
            VariationItem.objects.create(variation=v, qty=1,
                                         rate_supply=D(rate))
        rep = self.report(self.qs, "revenue", "all").data
        row = rep["sections"][0]["rows"][0]
        self.assertEqual((row["original"], row["approved_vos"], row["revised"],
                          row["pending_vos"]),
                         (D("100000.00"), D("5000.00"), D("105000.00"),
                          D("2000.00")))
        vos = rep["sections"][2]["rows"]
        self.assertEqual([(v["vo"], v["waiting"]) for v in vos],
                         [("VO-02", 30)])

    def test_a_closed_project_with_nothing_on_it_is_left_out(self):
        """BVR's fish pond and kids' club: closed, never certified or paid —
        their contract value is not revenue (owner 2026-11-07)."""
        from .models import ClientReceipt
        for code, status in (("RUN", "ACTIVE"), ("GONE", "CLOSED"),
                             ("DONE", "CLOSED"), ("BID", "POTENTIAL")):
            Project.objects.create(site=self.sjr, code=code, title=code,
                                   status=status, contract_value=D("1000"))
        ClientReceipt.objects.create(
            project=Project.objects.get(code="DONE"), amount=D("500"),
            received_on=date(2026, 9, 1))
        rep = self.report(self.qs, "revenue", "all").data
        rows = rep["sections"][0]["rows"]
        self.assertEqual([r["project"].split(" ")[0] for r in rows],
                         ["DONE", "RUN"])
        self.assertEqual(rep["kpis"][0]["value"], D("2000.00"))

    def test_a_pm_report_holds_only_their_site(self):
        for site, code in ((self.sjr, "A"), (self.vkr, "B")):
            Project.objects.create(site=site, code=code, title=code,
                                   status="ACTIVE",
                                   contract_value=D("1000"))
        rep = self.report(self.pm, "revenue", self.sjr.id).data
        self.assertEqual([r["site"] for r in rep["sections"][0]["rows"]],
                         ["SJR"])


class ManpowerTests(ReportCase):
    def setUp(self):
        super().setUp()
        mason = ManpowerCategory.objects.create(
            list_type="DPR", grp="LABOUR", name="Mason", sort_order=1)
        eng = ManpowerCategory.objects.create(
            list_type="DPR", grp="STAFF", name="Site Engineer", sort_order=2)
        self.run_oct = PayrollRun.objects.create(
            ref="PAY-SJR-2026-10", site=self.sjr, kind="MONTHLY",
            currency="USD", year=2026, month=10, working_days=26, created_by=self.fin,
            status="LOCKED")
        w = Employee.objects.create(emp_no="EMP-9001", full_name="Mason One",
                                    basic_pay=2600, currency="USD",
                                    job_category=mason)
        e = Employee.objects.create(emp_no="EMP-9002", full_name="Eng One",
                                    basic_pay=5200, currency="USD",
                                    job_category=eng)
        # the mason worked 13 days at VKR then 13 at SJR, his OT all at SJR
        PayrollLine.objects.create(
            run=self.run_oct, employee=w, site=self.sjr, basic_pay=2600,
            ot_rate=10, days_worked=26, ot_hours=10,
            site_split=[{"site": self.vkr.id, "days": "13", "ot_hours": "0",
                         "fridays": 0},
                        {"site": self.sjr.id, "days": "13",
                         "ot_hours": "10", "fridays": 0}])
        PayrollLine.objects.create(run=self.run_oct, employee=e,
                                   site=self.sjr, basic_pay=5200,
                                   days_worked=26)

    def test_cost_lands_where_the_work_was_done(self):
        rep = self.report(self.qs, "manpower", "all").data
        by_site = {r["site"][:3]: r for r in rep["sections"][0]["rows"]}
        # mason: basic 2600 split by days, OT 100 to SJR; engineer 5200 at SJR
        self.assertEqual(by_site["VKR"]["cost"], D("1300.00"))
        self.assertEqual(by_site["SJR"]["cost"], D("6600.00"))
        self.assertEqual(by_site["SJR"]["ot_cost"], D("100.00"))
        self.assertEqual(by_site["SJR"]["days"], D("39"))
        self.assertEqual(rep["kpis"][0]["value"], D("7900.00"))

    def test_a_pm_sees_staff_as_one_line_and_no_person(self):
        rep = self.report(self.pm, "manpower", self.sjr.id).data
        titles = [s["title"] for s in rep["sections"]]
        self.assertNotIn("By person", titles)
        self.assertNotIn("By site", titles)
        trades = [r["trade"] for r in rep["sections"][-1]["rows"]]
        self.assertIn("Staff — all grades", trades)
        self.assertNotIn("Site Engineer", trades)

    def test_the_director_sees_people_and_qs_does_not(self):
        pd = self.report(self.director, "manpower", "all").data
        people = next(s for s in pd["sections"] if s["title"] == "By person")
        self.assertEqual(people["rows"][0]["emp_no"], "EMP-9002")
        qs = self.report(self.qs, "manpower", "all").data
        self.assertNotIn("By person", [s["title"] for s in qs["sections"]])

    def test_a_run_not_yet_locked_is_named_not_counted(self):
        PayrollRun.objects.filter(pk=self.run_oct.pk).update(
            status="PD_REVIEW")
        rep = self.report(self.qs, "manpower", "all").data
        self.assertEqual(rep["kpis"][0]["value"], 0)
        self.assertIn("SJR Oct 2026", " ".join(rep["notes"]))


class ProgressTests(ReportCase):
    def test_rating_and_missed_milestones(self):
        end = date(2026, 10, 31)
        p = Project.objects.create(
            site=self.sjr, code="P1", title="Pools", status="ACTIVE",
            start_date=end - timedelta(days=100),
            planned_completion=end + timedelta(days=100))
        ProgrammeActivity.objects.create(project=p, sort_order=1,
                                         name="Shell", duration_days=10,
                                         progress=20)
        ProgrammeActivity.objects.create(
            project=p, sort_order=2, name="Handover A", is_milestone=True,
            finish=date(2026, 10, 15), progress=0)
        rep = self.report(self.qs, "progress", "all").data
        row = rep["sections"][0]["rows"][0]
        self.assertEqual((row["elapsed"], row["progress"], row["rating"],
                          row["missed"]), (50.0, 20.0, "Attention", 1))
        ms = rep["sections"][1]["rows"]
        self.assertEqual([(m["milestone"], m["state"]) for m in ms],
                         [("Handover A", "Missed")])


class ExportTests(ReportCase):
    def test_excel_and_pdf_come_out(self):
        Project.objects.create(site=self.sjr, code="P1", title="Villas",
                               status="ACTIVE", contract_value=D("1000"))
        r = self.report(self.qs, "revenue", "all", export="xlsx")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"PK"))
        r = self.report(self.qs, "progress", self.sjr.id, export="pdf")
        self.assertIn(r.status_code, (200, 503))   # 503: no PDF engine


class CostAndPnlTests(ReportCase):
    """Cost by the owner's rule (2026-11-07): counted when the Signatory
    approves it; payroll when it locks. Revenue as certified."""

    def _post(self, site, source, state, amount, head="MATERIALS", **kw):
        from . import costing
        from .models import CostHead
        h = CostHead.objects.get_or_create(code=head, defaults={
            "name": head.title(), "sort_order": 1})[0]
        return costing.post(site=site, cost_head=h, state=state, source=source,
                            amount=D(amount), currency="MVR",
                            posted_on=date(2026, 10, 10), **kw)

    def test_cost_counts_the_owners_event_and_nothing_twice(self):
        from .models import CostHead
        # a local purchase: committed and incurred at signing, paid later
        self._post(self.sjr, "PR", "COMMITTED", "1542")
        self._post(self.sjr, "PR", "INCURRED", "1542")
        self._post(self.sjr, "PR", "PAID", "1542")
        # payroll: incurred at lock only
        self._post(self.sjr, "STAFF", "INCURRED", "3084", head="LABOUR")
        # a pool row and an overhead never count against a site
        self._post(self.sjr, "PR", "COMMITTED", "999", head="INPUT_GST",
                   is_stock_pool=True)
        oh = CostHead.objects.create(code="OFFICE", name="Office",
                                     sort_order=9, overhead=True)
        from . import costing
        costing.post(site=self.sjr, cost_head=oh, state="COMMITTED",
                     source="PYR", amount=D("1542"), currency="MVR",
                     posted_on=date(2026, 10, 10))
        rep = self.report(self.qs, "cost", "all").data
        k = {x["label"]: x["value"] for x in rep["kpis"]}
        # 1542 + 3084 MVR at 15.42 = USD 300
        self.assertEqual(D(str(k["Cost in period"])), D("300.00"))
        self.assertEqual(D(str(k["Paid in period"])), D("100.00"))
        self.assertEqual(D(str(k["Overheads in period"])), D("100.00"))
        by_source = next(s for s in rep["sections"] if s["title"] == "By source")
        self.assertEqual({r["name"]: D(str(r["cost"])) for r in by_source["rows"]},
                         {"Local purchases": D("100.00"), "Payroll": D("200.00")})

    def test_pnl_matches_work_done_to_cost_of_work_and_holds_the_rest_apart(self):
        from .models import Boq, ProgrammeActivity
        p = Project.objects.create(site=self.sjr, code="P1", title="Villas",
                                   status="ACTIVE", contract_value=D("10000"))
        Boq.objects.create(project=p, currency="USD")
        ProgrammeActivity.objects.create(project=p, sort_order=1, name="Shell",
                                         duration_days=10, progress=20)
        run = PayrollRun.objects.create(
            ref="PAY-SJR-2026-10", site=self.sjr, kind="MONTHLY",
            currency="MVR", year=2026, month=10, working_days=26,
            status="LOCKED", created_by=self.fin)
        # labour: locked USD 500; an estimate for the next month, no run
        self._post(self.sjr, "STAFF", "INCURRED", "7710", head="LABOUR",
                   payroll_run=run)
        self._post(self.sjr, "STAFF", "INCURRED", "1542", head="LABOUR")
        # an import: USD 300 committed, 200 cleared into the store, 50 issued
        self._post(self.sjr, "IPR", "COMMITTED", "4626")
        self._post(self.sjr, "IPR", "INCURRED", "2313")
        self._post(self.sjr, "STORE_ISSUE", "INCURRED", "771")
        rep = self.report(self.qs, "pnl", "all").data
        row = rep["sections"][0]["rows"][0]
        # work done = 20% of 10,000 = 2,000 earned, nothing certified
        self.assertEqual((row["certified_to_date"], row["uncertified"],
                          row["earned"]),
                         (D("0"), D("2000.00"), D("2000.00")))
        # cost of the work: labour 500 + issued 50; stock 150 (200 − 50
        # already stepped down in the ledger), ordered not delivered 100
        self.assertEqual((row["cost_to_date"], row["margin_to_date"]),
                         (D("550.00"), D("1450.00")))
        self.assertEqual((row["stock"], row["undelivered"]),
                         (D("150.00"), D("100.00")))
        lines = {r["line"]: r["amount"] for r in rep["sections"][2]["rows"]}
        self.assertEqual(lines, {"Payroll": D("500.00"),
                                 "Issued from HO store": D("50.00")})
        # the company result and a PM's site view
        self.assertEqual(rep["sections"][3]["total"]["amount"], D("-550.00"))
        rep = self.report(self.pm, "pnl", self.sjr.id).data
        self.assertEqual(len(rep["sections"]), 3)


class OtherReportsRunTests(ReportCase):
    """Every report runs empty and on a little data, company-wide and per
    site, and the pack lays them end to end."""

    def test_all_reports_run_for_excom_and_pm(self):
        for key in ("performance", "variations", "aging", "exceptions"):
            self.assertEqual(self.report(self.qs, key, "all").status_code,
                             200, key)
            self.assertEqual(self.report(self.pm, key, self.sjr.id)
                             .status_code, 200, key)
        for key in ("cashflow", "pack"):
            self.assertEqual(self.report(self.qs, key, "all").status_code,
                             200, key)

    def test_the_pack_is_every_report_as_a_chapter(self):
        rep = self.report(self.qs, "pack", "all").data
        chapters = [s["chapter"] for s in rep["sections"] if s["chapter"]]
        self.assertEqual(chapters[:3], ["Performance analysis",
                                        "Profit and loss", "Revenue analysis"])
        self.assertEqual(len(chapters), 10)
        self.assertEqual(self.report(self.qs, "pack", "all", export="xlsx")
                         .status_code, 200)

    def test_exceptions_find_the_clock_disagreeing_with_the_register(self):
        from datetime import datetime, timezone as tz
        from .models import Attendance, AttendanceDevice, DevicePunch, Employee
        e = Employee.objects.create(emp_no="EMP-0648", full_name="Punched",
                                    basic_pay=1000)
        dev = AttendanceDevice.objects.create(site=self.sjr, name="Gate",
                                              serial="X1", registered_by=self.admin)
        for d, m in ((12, 1), (13, 1)):
            DevicePunch.objects.create(
                device=dev, device_user_id="648", employee=e, status="MATCHED",
                punched_at=datetime(2026, 10, d, 1, 30, tzinfo=tz.utc))
        Attendance.objects.create(employee=e, site=self.vkr,
                                  day=date(2026, 10, 12), remark="PRESENT")
        rep = self.report(self.qs, "exceptions", "all").data
        k = {x["label"]: x["value"] for x in rep["kpis"]}
        self.assertEqual(k["Marked at one site, punched at another"], 1)
        self.assertEqual(k["Punched, not marked"], 1)
        wrong = rep["sections"][0]["rows"][0]
        self.assertEqual((wrong["site"], wrong["punched_at"]), ("VKR", "SJR"))

    def test_cashflow_puts_overdue_in_week_one(self):
        from .models import Payable
        Payable.objects.create(site=self.sjr, vendor="Pipes Ltd",
                               amount=D("1542"), currency="MVR",
                               due_date=date(2026, 9, 1), status="OUTSTANDING")
        rep = self.report(self.qs, "cashflow", "all").data
        wk1 = rep["sections"][0]["rows"][0]
        self.assertEqual(wk1["suppliers"], D("100.00"))
        self.assertEqual(wk1["cumulative"], D("-100.00"))
