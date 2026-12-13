"""Several BOQs on one tender (owner 2026-12-13).

A resort enquiry arrives as several bills of quantities — FOH, BOH, MEP —
each with its own bills and its own summary, under a grand summary of them
all, and priced by different people. They are named parts of the tender's
one bill: saved, captured and totalled one at a time, printed one after the
other, and added up once on the grand summary.
"""
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from . import bill_check, boq_packages, commercial, tender_export, tender_split
from . import tenders as svc
from .models import AuditLog, BoqImport, BoqPackage, Site, Tender, User
from .tests import make_user

D = Decimal
PRELIMS = "Bill No. 01 - Preliminaries"
WORKS = "Bill No. 02 - Works"


def rows(scale=1):
    return [
        {"section": PRELIMS, "description": "Mobilisation", "unit": "LS",
         "qty": "1", "unit_cost": str(800 * scale),
         "rate_combined": str(1000 * scale)},
        {"section": WORKS, "description": "Blockwork", "unit": "m2",
         "qty": "100", "unit_cost": str(20 * scale),
         "rate_combined": str(30 * scale)},
    ]


class Base(TestCase):
    def setUp(self):
        self.site = Site.objects.create(code="KIH", name="Kihavah",
                                        status=Site.Status.ACTIVE)
        self.qs = make_user("bp_qs", User.Role.QS)
        self.qs2 = make_user("bp_qs2", User.Role.QS)
        self.client = APIClient()
        self.client.force_authenticate(self.qs)
        self.t = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Sample Resort",
            "title": "Resort construction",
            "payment_terms": "As certified monthly"}, format="json").data
        self.url = f"/api/v1/tenders/{self.t['id']}"

    def tender(self):
        return Tender.objects.select_related("document").get(pk=self.t["id"])

    def add(self, name, client=None):
        r = (client or self.client).post(f"{self.url}/boq/packages",
                                         {"name": name}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        return r.data["package"]

    def save(self, package, data, client=None):
        body = {"rows": data}
        if package:
            body["package"] = package
        return (client or self.client).post(f"{self.url}/boq/items", body,
                                            format="json")

    def three(self):
        """FOH 4,000 · BOH 8,000 · MEP 12,000."""
        ids = [self.add(n) for n in ("FOH", "BOH", "MEP")]
        for n, pid in enumerate(ids, 1):
            r = self.save(pid, rows(n))
            self.assertEqual(r.status_code, 200, r.data)
        return ids


class DividingTests(Base):
    def test_a_bill_nobody_divided_is_as_it_was(self):
        r = self.save(None, rows())
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["packages"], [])
        self.assertEqual(len(r.data["items"]), 2)
        self.assertEqual([b["no"] for b in r.data["bills"]], [1, 2])
        self.assertEqual(D(str(r.data["total"])), D("4000"))

    def test_the_first_boq_takes_the_lines_already_there(self):
        self.save(None, rows())
        foh = self.add("FOH")
        boq = svc.boq_for(self.tender())
        self.assertEqual(boq.items.filter(package_id=foh).count(), 2)
        self.assertEqual(boq.items.filter(package__isnull=True).count(), 0)
        boh = self.add("BOH")
        self.assertEqual(boq.items.filter(package_id=boh).count(), 0)
        a = AuditLog.objects.filter(event="BOQ_PACKAGE_ADDED").order_by("id")
        self.assertEqual([x.detail["lines_taken"] for x in a], [2, 0])

    def test_a_name_is_needed_and_not_given_twice(self):
        self.add("FOH")
        for name in ("", "  ", "foh"):
            r = self.client.post(f"{self.url}/boq/packages", {"name": name},
                                 format="json")
            self.assertEqual(r.status_code, 400, name)

    def test_each_boq_is_saved_on_its_own(self):
        foh, boh, mep = self.three()
        boq = svc.boq_for(self.tender())
        before = list(boq.items.filter(package_id=boh)
                      .values_list("id", "rate_supply"))
        # the FOH bill is re-saved with one line fewer
        r = self.save(foh, rows()[:1])
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(boq.items.filter(package_id=foh).count(), 1)
        self.assertEqual(list(boq.items.filter(package_id=boh)
                              .values_list("id", "rate_supply")), before)
        self.assertEqual(boq.items.filter(package_id=mep).count(), 2)

    def test_the_lines_sent_are_one_boqs_and_the_totals_are_all(self):
        foh, boh, mep = self.three()
        r = self.client.get(f"{self.url}/boq", {"package": boh})
        self.assertEqual(r.data["package"], boh)
        self.assertEqual(len(r.data["items"]), 2)
        self.assertEqual({i["package"] for i in r.data["items"]}, {boh})
        self.assertEqual(D(str(r.data["total"])), D("24000"))
        self.assertEqual([(p["name"], D(str(p["amount"])))
                          for p in r.data["packages"]],
                         [("FOH", D("4000")), ("BOH", D("8000")),
                          ("MEP", D("12000"))])
        # with no BOQ named, the grand summary alone
        r = self.client.get(f"{self.url}/boq")
        self.assertEqual(r.data["items"], [])
        self.assertEqual(len(r.data["packages"]), 3)

    def test_each_boq_numbers_its_own_bills(self):
        self.three()
        r = self.client.get(f"{self.url}/boq")
        for p in r.data["packages"]:
            self.assertEqual([(b["no"], b["name"]) for b in p["bills"]],
                             [(1, PRELIMS), (2, WORKS)])
        # two BOQs side by side, each of one bill with the same name, are
        # still two bills
        t = self.tender()
        boq = svc.boq_for(t)
        groups = commercial.bill_groups(
            boq.items.filter(section=PRELIMS).order_by("sort_order", "id"))
        self.assertEqual(len(groups), 3)

    def test_the_bill_reads_boq_by_boq_in_one_running_order(self):
        foh, boh, mep = self.three()
        # FOH grows after the others were saved
        r = self.save(foh, rows() + [{"section": WORKS,
                                       "description": "Plaster", "unit": "m2",
                                       "qty": "10", "rate_combined": "5"}])
        self.assertEqual(r.status_code, 200, r.data)
        boq = svc.boq_for(self.tender())
        order = list(boq.items.order_by("sort_order", "id")
                     .values_list("package_id", flat=True))
        self.assertEqual(order, [foh] * 3 + [boh] * 2 + [mep] * 2)
        self.assertEqual(sorted(boq.items.values_list("sort_order",
                                                      flat=True)),
                         list(range(7)))

    def test_a_save_that_names_no_boq_is_refused_on_a_divided_bill(self):
        self.three()
        r = self.save(None, rows())
        self.assertEqual(r.status_code, 400)
        self.assertIn("divided", r.data["detail"])
        self.assertEqual(svc.boq_for(self.tender()).items.count(), 6)

    def test_another_tenders_boq_is_not_this_ones(self):
        foh = self.add("FOH")
        other = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Other Resort",
            "title": "Jetty"}, format="json").data
        r = self.client.post(f"/api/v1/tenders/{other['id']}/boq/items",
                             {"rows": rows(), "package": foh}, format="json")
        self.assertEqual(r.status_code, 404)

    def test_a_line_keeps_its_working_through_a_boq_save(self):
        foh = self.add("FOH")
        r = self.save(foh, rows())
        kept = [{**i, "rate_combined": i["rate_supply"]}
                for i in r.data["items"]]
        ids = [i["id"] for i in kept]
        r = self.save(foh, kept)
        self.assertEqual([i["id"] for i in r.data["items"]], ids)

    def test_supply_and_install_is_one_layout_for_the_whole_offer(self):
        foh = self.add("FOH")
        boh = self.add("BOH")
        self.save(foh, [{"section": WORKS, "description": "Tiling",
                         "unit": "m2", "qty": "10", "rate_supply": "20",
                         "rate_install": "5"}])
        r = self.save(boh, rows())
        self.assertTrue(r.data["split_rates"])

    def test_only_those_who_price_a_tender_divide_its_bill(self):
        reader = make_user("bp_sig", User.Role.SIGNATORY)
        c = APIClient()
        c.force_authenticate(reader)
        r = c.post(f"{self.url}/boq/packages", {"name": "FOH"}, format="json")
        self.assertEqual(r.status_code, 403)


class PricingTogetherTests(Base):
    def test_who_prices_it_and_whether_they_have_finished(self):
        foh = self.add("FOH")
        r = self.client.put(f"{self.url}/boq/packages/{foh}",
                            {"assigned_to": self.qs2.id}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["packages"][0]["assigned_to"],
                         self.qs2.full_name)
        self.assertFalse(r.data["packages"][0]["priced"])
        c2 = APIClient()
        c2.force_authenticate(self.qs2)
        r = c2.put(f"{self.url}/boq/packages/{foh}", {"priced": True},
                   format="json")
        self.assertTrue(r.data["packages"][0]["priced"])
        self.assertEqual(r.data["packages"][0]["priced_by"],
                         self.qs2.full_name)
        r = c2.put(f"{self.url}/boq/packages/{foh}", {"priced": False},
                   format="json")
        self.assertFalse(r.data["packages"][0]["priced"])

    def test_rename_and_reorder(self):
        foh, boh, mep = self.three()
        r = self.client.put(f"{self.url}/boq/packages/{foh}",
                            {"name": "Front of House"}, format="json")
        self.assertEqual(r.data["packages"][0]["name"], "Front of House")
        r = self.client.put(f"{self.url}/boq/packages/{boh}",
                            {"name": "front of house"}, format="json")
        self.assertEqual(r.status_code, 400)
        r = self.client.post(f"{self.url}/boq/packages",
                             {"order": [mep, foh, boh]}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual([p["id"] for p in r.data["packages"]],
                         [mep, foh, boh])
        boq = svc.boq_for(self.tender())
        self.assertEqual(list(boq.items.order_by("sort_order", "id")
                              .values_list("package_id", flat=True)),
                         [mep] * 2 + [foh] * 2 + [boh] * 2)
        r = self.client.post(f"{self.url}/boq/packages",
                             {"order": [mep, foh]}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_a_capture_is_read_for_one_boq_and_loaded_into_it(self):
        foh, boh, mep = self.three()
        t = self.tender()
        imp = BoqImport.objects.create(
            tender=t, package_id=boh, source="XLSX", status="DRAFT",
            rows=[{"section": WORKS, "description": "Kitchen fit-out",
                   "unit": "LS", "qty": "1", "rate_combined": "500"}],
            created_by=self.qs)
        # the draft waits on its own BOQ and on no other
        r = self.client.get(f"{self.url}/boq/capture/draft", {"package": boh})
        self.assertEqual(r.data["id"], imp.id)
        self.assertEqual(r.data["package_name"], "BOH")
        r = self.client.get(f"{self.url}/boq/capture/draft", {"package": foh})
        self.assertIsNone(r.data)
        r = self.client.post(f"/api/v1/boq-imports/{imp.id}/commit")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["package"], boh)
        self.assertEqual([i["description"] for i in r.data["items"]],
                         ["Kitchen fit-out"])
        boq = svc.boq_for(t)
        self.assertEqual(boq.items.filter(package_id=foh).count(), 2)
        self.assertEqual(boq.items.filter(package_id=mep).count(), 2)


class RemovingTests(Base):
    def test_an_empty_boq_simply_goes(self):
        foh = self.add("FOH")
        boh = self.add("BOH")
        r = self.client.post(f"{self.url}/boq/packages/{boh}", {},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual([p["id"] for p in r.data["packages"]], [foh])

    def test_one_with_lines_must_be_told_what_becomes_of_them(self):
        foh, boh, mep = self.three()
        r = self.client.post(f"{self.url}/boq/packages/{boh}", {},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(svc.boq_for(self.tender()).items.count(), 6)

    def test_its_lines_can_move_into_another_boq(self):
        foh, boh, mep = self.three()
        r = self.client.post(f"{self.url}/boq/packages/{boh}",
                             {"lines": "move", "into": foh}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual([(p["name"], D(str(p["amount"])))
                          for p in r.data["packages"]],
                         [("FOH", D("12000")), ("MEP", D("12000"))])
        boq = svc.boq_for(self.tender())
        self.assertEqual(list(boq.items.order_by("sort_order", "id")
                              .values_list("package_id", flat=True)),
                         [foh] * 4 + [mep] * 2)

    def test_or_be_deleted_with_it(self):
        foh, boh, mep = self.three()
        r = self.client.post(f"{self.url}/boq/packages/{boh}",
                             {"lines": "delete"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(D(str(r.data["total"])), D("16000"))

    def test_the_last_boq_can_go_and_leave_the_bill_undivided(self):
        foh = self.add("FOH")
        self.save(foh, rows())
        boh = self.add("BOH")
        r = self.client.post(f"{self.url}/boq/packages/{foh}",
                             {"lines": "keep"}, format="json")
        self.assertEqual(r.status_code, 400)        # BOH is still there
        self.client.post(f"{self.url}/boq/packages/{boh}", {}, format="json")
        r = self.client.post(f"{self.url}/boq/packages/{foh}",
                             {"lines": "keep"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["packages"], [])
        self.assertEqual(len(r.data["items"]), 2)
        self.assertFalse(BoqPackage.objects.exists())
        # and it saves as a plain bill again
        self.assertEqual(self.save(None, rows()).status_code, 200)


class OfferTests(Base):
    def test_the_grand_summary_lists_the_boqs_and_each_has_its_own(self):
        self.three()
        ctx = svc.submission_context(self.tender())
        self.assertEqual([(p["no"], p["name"], p["amount"])
                          for p in ctx["packages"]],
                         [(1, "FOH", D("4000")), (2, "BOH", D("8000")),
                          (3, "MEP", D("12000"))])
        for p in ctx["packages"]:
            self.assertEqual([(b["pno"], b["name"]) for b in p["bills"]],
                             [(1, PRELIMS), (2, WORKS)])
            self.assertEqual(len(p["rows"]), 2)
            self.assertEqual(sum((b["amount"] for b in p["bills"]), D("0")),
                             p["amount"])
        self.assertEqual(ctx["bill_total"], D("24000"))
        self.assertEqual(ctx["stack"]["subtotal"], D("24000"))

    def test_the_discount_and_gst_are_on_the_grand_summary_alone(self):
        self.three()
        t = self.tender()
        t.discount_amount = D("1000")
        t.gst_percent = D("8")
        t.save()
        ctx = svc.submission_context(t)
        self.assertEqual(sum((p["amount"] for p in ctx["packages"]), D("0")),
                         D("24000"))
        self.assertEqual(ctx["stack"]["after_discount"], D("23000"))
        self.assertEqual(ctx["stack"]["grand_total"], D("24840.00"))

    def test_the_pack_prints_each_boq(self):
        from django.template.loader import render_to_string
        self.three()
        html = render_to_string("pdf/tender_submission.html",
                                svc.submission_context(self.tender()))
        self.assertIn("BOQ no.", html)
        for name in ("FOH", "BOH", "MEP"):
            self.assertIn(f"{name} — Summary", html)
            self.assertIn(f"Bill of Quantities — {name}", html)
            self.assertIn(f"Total — {name}, carried to the final summary",
                          html)

    def test_an_undivided_offer_prints_as_it_always_has(self):
        from django.template.loader import render_to_string
        self.save(None, rows())
        ctx = svc.submission_context(self.tender())
        self.assertEqual(ctx["packages"], [])
        html = render_to_string("pdf/tender_submission.html", ctx)
        self.assertIn("Bill no.", html)
        self.assertNotIn("BOQ no.", html)
        self.assertNotIn("carried to the final summary", html)

    def test_a_boq_with_nothing_priced_is_left_off_the_offer(self):
        self.three()
        self.add("Landscaping")
        ctx = svc.submission_context(self.tender())
        self.assertEqual([p["name"] for p in ctx["packages"]],
                         ["FOH", "BOH", "MEP"])

    def test_the_excel_pack_has_a_sheet_for_each_boq(self):
        import io

        from openpyxl import load_workbook
        self.three()
        wb = load_workbook(io.BytesIO(
            tender_export.pack_workbook(self.tender())))
        self.assertEqual(wb.sheetnames,
                         ["Cover", "Summary", "Terms", "FOH", "BOH", "MEP"])
        text = [str(c.value) for row in wb["Summary"].iter_rows()
                for c in row if c.value is not None]
        self.assertIn("BOQ no.", text)
        for name in ("FOH", "BOH", "MEP"):
            self.assertIn(f"{name} — Summary", text)
            self.assertIn(f"Total — {name}", text)
            self.assertEqual(wb[name]["A1"].value,
                             f"Bill of Quantities — {name}")

    def test_a_sheet_name_excel_will_take(self):
        used = set()
        self.assertEqual(tender_export._sheet_name("FOH / Villas", used),
                         "FOH   Villas")
        self.assertEqual(tender_export._sheet_name("foh / villas", used),
                         "foh   villas (2)")
        self.assertLessEqual(len(tender_export._sheet_name("x" * 60, used)),
                             31)

    def test_the_approver_sees_what_each_boq_comes_to_and_its_markup(self):
        self.three()
        snap = svc.snapshot(self.tender())
        self.assertEqual([(p["name"], p["amount"], p["estimated_cost"],
                           p["markup_percent"]) for p in snap["packages"]],
                         [("FOH", D("4000"), D("2800"), D("42.9")),
                          ("BOH", D("8000"), D("5600"), D("42.9")),
                          ("MEP", D("12000"), D("8400"), D("42.9"))])

    def test_the_copy_kept_at_issue_says_which_boq_each_line_is_in(self):
        foh, boh, mep = self.three()
        t = self.tender()
        lines = svc.issue_lines(t)
        self.assertEqual([ln["package"] for ln in lines],
                         [foh] * 2 + [boh] * 2 + [mep] * 2)
        bills, _total = svc._bills(svc.boq_for(t))
        self.assertEqual([(b["no"], b["pno"], b["package_name"])
                          for b in bills],
                         [(1, 1, "FOH"), (2, 2, "FOH"), (3, 1, "BOH"),
                          (4, 2, "BOH"), (5, 1, "MEP"), (6, 2, "MEP")])

    def test_award_all_together_keeps_the_boqs_on_the_project_bill(self):
        self.three()
        t = self.tender()
        project, msg = svc.award_to_project(
            t, {"project_code": "RESORT"}, self.qs)
        self.assertIsNone(msg)
        self.assertEqual([p.name for p in project.boq.packages.all()],
                         ["FOH", "BOH", "MEP"])
        self.assertEqual(len(boq_packages.summary(project.boq)), 3)


class OtherReadersTests(Base):
    """What else reads a tender's bill still tells one bill from another
    when two BOQs each have a Bill No. 01."""

    def test_the_bill_check_names_the_boq_of_each_bill(self):
        self.three()
        bills = bill_check.money_map(self.tender())["bills"]
        self.assertEqual(sorted(b["no"] for b in bills), [1, 2, 3, 4, 5, 6])
        self.assertEqual(len({b["name"] for b in bills}), 6)
        self.assertIn(f"MEP — {WORKS}", [b["name"] for b in bills])

    def test_the_split_dialog_names_the_boq_of_each_bill(self):
        self.three()
        bills = tender_split.plan(self.tender())["bills"]
        self.assertEqual([b["no"] for b in bills], [1, 2, 3, 4, 5, 6])
        self.assertEqual(bills[0]["name"], f"FOH — {PRELIMS}")
        self.assertEqual(bills[5]["name"], f"MEP — {WORKS}")

    def test_an_offer_split_off_a_divided_bill_is_a_plain_bill(self):
        self.three()
        made, msg = tender_split.split(self.tender(), {
            "offers": [{"title": "Front of house", "bills": [1, 2]},
                       {"title": "The rest", "bills": [3, 4, 5, 6]}],
            "shared": [], "shared_mode": "VALUE"}, self.qs)
        self.assertIsNone(msg)
        for t in made:
            boq = svc.boq_for(t)
            self.assertFalse(boq.packages.exists())
            self.assertFalse(boq.items.filter(package__isnull=False).exists())
        self.assertEqual(svc.boq_for(made[0]).total, D("4000"))
        self.assertEqual(svc.boq_for(made[1]).total, D("20000"))
