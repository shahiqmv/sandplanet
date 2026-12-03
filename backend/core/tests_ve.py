"""Value engineering on an offer, from the client's request to the final
price (owner 2026-12-03).

The client comes back on an issued offer. A round opens the next revision;
options change named bill lines; the ones included are in that revision's
price and the others are offered for choice; the client answers; the accepted
ones are written on the bill and a final revision goes through the gate. The
tests hold the rule it all rests on — the bill always reads as the offer the
client came back on with the options in force written over it — and that
nothing of cost reaches the client's pages.
"""
from decimal import Decimal
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import render_to_string
from django.test import TestCase
from rest_framework.test import APIClient

from . import tender_export
from . import tenders as svc
from . import value_engineering as ve
from .models import (BoqItem, Project, Site, Tender, TenderFlag, TenderIssue,
                     TenderVeOption, User)
from .tests import make_user
from .tests_tenders import GateMixin

# 40,000 + 49,500 + 39,000 + 5,000 = 133,500
ROWS = [
    {"section": "Masonry", "description": "Masonry", "is_heading": True},
    {"section": "Masonry", "item_code": "4.2", "description": "Block wall",
     "unit": "m2", "qty": "1000", "rate_combined": "40", "unit_cost": "30"},
    {"section": "Masonry", "item_code": "4.3", "description":
     "Internal plaster", "unit": "m2", "qty": "3300", "rate_combined": "15",
     "unit_cost": "11"},
    {"section": "Finishes", "item_code": "8.2", "description":
     "Internal paint, premium grade", "unit": "m2", "qty": "3000",
     "rate_combined": "13", "unit_cost": "10"},
    {"section": "Finishes", "item_code": "9.3", "description":
     "Light fitting, fluorescent", "unit": "Nos", "qty": "50",
     "rate_combined": "100", "unit_cost": "80", "markup_percent": "25"},
    {"section": "Finishes", "item_code": "9.4", "description": "Power",
     "unit": "Item", "qty": "1", "price_note": "BY_CLIENT"},
]
TOTAL = "133500"


class Base(GateMixin, TestCase):
    def setUp(self):
        self.site = Site.objects.create(code="VE2", name="Sample island",
                                        status=Site.Status.ACTIVE)
        self.qs = make_user("vo_qs", User.Role.QS)
        self.make_approvers("vo")
        self.client = APIClient()
        self.client.force_authenticate(self.qs)
        self.t = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Sample Client",
            "title": "Staff block"}, format="json").data
        self.tid = self.t["id"]
        self.url = f"/api/v1/tenders/{self.tid}"
        r = self.client.post(f"{self.url}/boq/items", {"rows": ROWS},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.ids = {i["item_code"]: i["id"] for i in r.data["items"]}

    # -- the road
    def offered(self):
        """R0 issued — the offer the client comes back on."""
        with mock.patch("core.views_commercial.pdf_bytes",
                        return_value=b"%PDF"):
            r = self.issue(self.tid, TOTAL)
        self.assertEqual(r.status_code, 200, r.data)

    def open(self, **data):
        r = self.client.post(f"{self.url}/ve/open", data, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.rid = r.data["rounds"][0]["id"]
        return r.data

    def add(self, title, lines, mode="CHOICE", **more):
        body = {"title": title, "mode": mode, "lines": lines,
                "description": f"{title}.", "evidence": "Re-measured.",
                **more}
        return self.client.post(f"{self.url}/ve/rounds/{self.rid}/options",
                                body, format="json")

    def option(self, oid, action, **data):
        return self.client.post(
            f"{self.url}/ve/rounds/{self.rid}/options/{oid}/{action}", data,
            format="json")

    def line(self, code, **now):
        return {"item_id": self.ids[code], "now": now}

    def item(self, code):
        return BoqItem.objects.get(pk=self.ids[code])

    def round(self):
        return self.client.get(f"{self.url}/ve").data["rounds"][0]

    def three(self):
        """One included, two for the client to choose."""
        a = self.add("Plaster re-measured", [self.line("4.3", qty="2050")],
                     mode="INCLUDED", kind="REMEASURE")
        b = self.add("LED fittings", [self.line(
            "9.3", unit_cost="60", description="Light fitting, LED")])
        c = self.add("Standard paint", [self.line(
            "8.2", unit_cost="8", description="Internal paint, standard")])
        for r in (a, b, c):
            self.assertEqual(r.status_code, 201, r.data)
        return [r.data["option_id"] for r in (a, b, c)]

    def send(self, value):
        with mock.patch("core.views_commercial.pdf_bytes",
                        return_value=b"%PDF"):
            r = self.issue(self.tid, value)
        self.assertEqual(r.status_code, 200, r.data)


class RoundTests(Base):
    def test_a_round_needs_an_offer_the_client_already_has(self):
        r = self.client.post(f"{self.url}/ve/open", {}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Issue this revision first", r.data["detail"])
        d = self.client.get(f"{self.url}/ve").data
        self.assertFalse(d["can_open"])
        self.assertEqual(d["rounds"], [])
        # an ordinary revision carries nothing of it to the approvers
        self.assertIsNone(self.client.get(self.url).data["snapshot"]["ve"])

    def test_opening_a_round_opens_the_next_revision_on_the_kept_offer(self):
        self.offered()
        d = self.open(client_ref="CL/77", target_saving="20000",
                      note="Asked for a cheaper price")
        rd = d["rounds"][0]
        self.assertEqual((rd["base_rev"], rd["revision"]), ("R0", "R1"))
        self.assertEqual(rd["phase"], "PROPOSAL")
        self.assertTrue(rd["editable"])
        self.assertEqual(Decimal(str(rd["recon"]["base_total"])),
                         Decimal(TOTAL))
        self.assertEqual(d["status"], "DRAFT")
        # the lines an option can change, without the heading
        self.assertEqual(len(d["bill"]), 5)
        self.assertTrue(TenderIssue.objects.filter(
            tender_id=self.tid, revision__rev_label="R0").exists())
        # the default conditions are there to be edited
        r = self.client.patch(f"{self.url}/ve/rounds/{self.rid}",
                              {"conditions": "One.\nTwo."}, format="json")
        self.assertEqual(r.data["rounds"][0]["conditions"], "One.\nTwo.")

    def test_only_those_who_run_a_tender_work_the_options(self):
        self.offered()
        self.open()
        pm = make_user("vo_pm", User.Role.PM)
        self.client.force_authenticate(pm)
        r = self.add("Plaster", [self.line("4.3", qty="2050")])
        self.assertIn(r.status_code, (403, 404))
        self.client.force_authenticate(self.sig)
        self.assertEqual(self.client.get(f"{self.url}/ve").status_code, 200)
        r = self.add("Plaster", [self.line("4.3", qty="2050")])
        self.assertEqual(r.status_code, 403)
        clerk = make_user("vo_clerk", User.Role.SITE_ADMIN)
        self.client.force_authenticate(clerk)
        self.assertEqual(self.client.get(f"{self.url}/ve").status_code, 403)
        self.assertEqual(
            self.client.get("/api/v1/tenders/ve-library").status_code, 403)


class OptionTests(Base):
    def setUp(self):
        super().setUp()
        self.offered()
        self.open()

    def test_an_included_option_is_written_on_the_bill_and_comes_off(self):
        r = self.add("Plaster re-measured", [self.line("4.3", qty="2050")],
                     mode="INCLUDED")
        self.assertEqual(r.status_code, 201, r.data)
        o = r.data["rounds"][0]["options"][0]
        self.assertEqual(o["label"], "VE-01")
        self.assertEqual(Decimal(str(o["saving"])), Decimal("18750"))
        self.assertTrue(o["applied"])
        it = self.item("4.3")
        self.assertEqual(it.qty, Decimal("2050"))
        self.assertEqual(it.ve_note, "VE-01 · Plaster re-measured")
        rec = r.data["rounds"][0]["recon"]
        self.assertEqual(Decimal(str(rec["total_now"])), Decimal("114750"))
        self.assertEqual(Decimal(str(rec["other"])), 0)
        # left to the client instead: the bill reads as it was offered
        r = self.option(o["id"], "save", mode="CHOICE")
        self.assertEqual(r.status_code, 200, r.data)
        it.refresh_from_db()
        self.assertEqual((it.qty, it.ve_note), (Decimal("3300"), ""))
        rec = r.data["rounds"][0]["recon"]
        self.assertEqual(Decimal(str(rec["total_now"])), Decimal(TOTAL))
        self.assertEqual(Decimal(str(rec["offered"])), Decimal("18750"))
        self.assertEqual(Decimal(str(rec["if_all"])), Decimal("114750"))

    def test_a_new_cost_keeps_the_lines_markup(self):
        r = self.add("LED fittings", [self.line("9.3", unit_cost="60")])
        o = r.data["rounds"][0]["options"][0]
        now = o["lines"][0]["now"]
        self.assertEqual(Decimal(now["rate_supply"]), Decimal("75"))
        self.assertEqual(Decimal(now["markup_percent"]), Decimal("25"))
        self.assertEqual(Decimal(str(o["saving"])), Decimal("1250"))
        # the house's side: 50 × 20 less cost, 250 of margin given up
        self.assertEqual(Decimal(str(o["cost_saving"])), Decimal("1000"))
        self.assertEqual(Decimal(str(o["margin_given"])), Decimal("250"))
        # a choice is not on the bill
        self.assertEqual(self.item("9.3").rate_supply, Decimal("100"))

    def test_a_line_with_no_markup_on_record_keeps_its_proportion(self):
        r = self.add("Standard paint", [self.line("8.2", unit_cost="8")])
        now = r.data["rounds"][0]["options"][0]["lines"][0]["now"]
        self.assertEqual(Decimal(now["rate_supply"]), Decimal("10.4"))
        self.assertEqual(Decimal(now["markup_percent"]), Decimal("30"))

    def test_a_rate_typed_outright_is_taken_as_typed(self):
        r = self.add("LED fittings", [self.line(
            "9.3", unit_cost="60", rate_supply="82")])
        now = r.data["rounds"][0]["options"][0]["lines"][0]["now"]
        self.assertEqual(Decimal(now["rate_supply"]), Decimal("82"))
        self.assertEqual(Decimal(now["markup_percent"]), Decimal("36.67"))

    def test_a_line_can_be_taken_out_of_our_price(self):
        r = self.add("Paint by the client", [self.line(
            "8.2", price_note="BY_CLIENT")], mode="INCLUDED", kind="SCOPE")
        o = r.data["rounds"][0]["options"][0]
        self.assertEqual(Decimal(str(o["saving"])), Decimal("39000"))
        it = self.item("8.2")
        self.assertEqual(it.price_note, "BY_CLIENT")
        self.assertIsNone(it.rate_supply)
        self.assertEqual(it.amount, 0)
        self.option(o["id"], "drop", reason="Client will not supply")
        it.refresh_from_db()
        self.assertEqual((it.price_note, it.rate_supply, it.unit_cost),
                         ("", Decimal("13"), Decimal("10")))

    def test_what_an_option_may_not_do(self):
        self.assertEqual(self.add("", [self.line("4.3", qty="1")])
                         .status_code, 400)
        r = self.add("Same again", [self.line("4.3", qty="3300")])
        self.assertIn("changes nothing", r.data["detail"])
        head = BoqItem.objects.get(boq__tender_id=self.tid, is_heading=True)
        r = self.add("Heading", [{"item_id": head.id, "now": {"qty": "1"}}])
        self.assertIn("heading", r.data["detail"])
        r = self.add("Negative", [self.line("4.3", qty="-5")])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.add("Plaster", [self.line("4.3", qty="2050")])
                         .status_code, 201)
        r = self.add("Plaster again", [self.line("4.3", qty="2000")])
        self.assertIn("already changed by VE-01", r.data["detail"])
        # nothing half-made was left behind by the refusals
        self.assertEqual(TenderVeOption.objects.count(), 1)

    def test_a_dropped_option_keeps_its_reason_and_can_come_back(self):
        oid = self.add("Plaster", [self.line("4.3", qty="2050")],
                       mode="INCLUDED").data["option_id"]
        self.assertEqual(self.option(oid, "drop").status_code, 400)
        r = self.option(oid, "drop", reason="Drawings confirm 3,300")
        o = r.data["rounds"][0]["options"][0]
        self.assertEqual((o["status"], o["applied"]), ("DROPPED", False))
        self.assertEqual(self.item("4.3").qty, Decimal("3300"))
        # the line is free for another option, which then blocks the return
        other = self.add("Plaster, second look",
                         [self.line("4.3", qty="2500")]).data["option_id"]
        self.assertEqual(self.option(oid, "restore").status_code, 400)
        self.option(other, "drop", reason="Superseded")
        r = self.option(oid, "restore")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.item("4.3").qty, Decimal("2050"))

    def test_an_option_can_start_from_a_flag_of_the_bill_check(self):
        f = TenderFlag.objects.create(
            tender_id=self.tid, source="CLAUDE", kind="QUANTITY",
            effect="SAVING", title="Plaster against the wall faces",
            item_ids=[self.ids["4.3"]], amount=Decimal("18750"))
        d = self.client.get(f"{self.url}/ve").data
        self.assertEqual([x["id"] for x in d["flags"]], [f.id])
        r = self.add("Plaster re-measured", [self.line("4.3", qty="2050")],
                     flag_id=f.id)
        self.assertEqual(r.data["rounds"][0]["options"][0]["flag_id"], f.id)
        self.assertEqual(r.data["flags"], [])

    def test_a_line_changed_on_the_bill_itself_is_called_out(self):
        self.add("Plaster", [self.line("4.3", qty="2050")], mode="INCLUDED")
        BoqItem.objects.filter(pk=self.ids["4.3"]).update(qty=Decimal("2100"))
        o = self.round()["options"][0]
        self.assertFalse(o["lines"][0]["in_step"])
        self.assertTrue(any("changed on the bill" in p
                            for p in o["problems"]))
        # and the statement still foots: the difference is named
        rec = self.round()["recon"]
        self.assertEqual(Decimal(str(rec["other"])), Decimal("750"))


class GateTests(Base):
    def setUp(self):
        super().setUp()
        self.offered()
        self.open()

    def test_an_option_goes_up_with_where_its_figures_come_from(self):
        oid = self.add("LED fittings", [self.line("9.3", unit_cost="60")],
                       evidence="").data["option_id"]
        r = self.client.post(f"{self.url}/send-for-approval",
                             {"value": TOTAL}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("VE-01 is not ready", r.data["detail"])
        self.option(oid, "save", evidence="Supplier quote Q-1, sample "
                                          "supplier, 60 a fitting")
        r = self.client.post(f"{self.url}/send-for-approval",
                             {"value": TOTAL}, format="json")
        self.assertEqual(r.status_code, 200, r.data)

    def test_options_are_fixed_while_the_proposal_is_with_an_approver(self):
        oid = self.add("Plaster", [self.line("4.3", qty="2050")],
                       mode="INCLUDED").data["option_id"]
        self.client.post(f"{self.url}/send-for-approval",
                         {"value": "114750"}, format="json")
        self.assertEqual(self.option(oid, "save", title="X").status_code, 400)
        self.assertEqual(self.option(oid, "drop", reason="x").status_code,
                         400)
        self.assertEqual(self.add("More", [self.line("8.2", qty="1")])
                         .status_code, 400)
        # sent back for rework: they open again
        self.client.force_authenticate(self.director)
        self.client.post(f"{self.url}/return", {"comment": "Look again"},
                         format="json")
        self.client.force_authenticate(self.qs)
        self.assertEqual(self.option(oid, "save", title="Plaster, measured")
                         .status_code, 200)
        self.assertEqual(self.item("4.3").ve_note,
                         "VE-01 · Plaster, measured")

    def test_the_approvers_see_every_option_and_the_margin_with_them(self):
        self.three()
        s = self.client.get(self.url).data["snapshot"]["ve"]
        self.assertEqual(s["role"], "PROPOSAL")
        self.assertEqual([o["label"] for o in s["options"]],
                         ["VE-01", "VE-02", "VE-03"])
        h = s["house"]
        # before: 133,500 on a cost of 100,300
        self.assertEqual(Decimal(str(h["before"]["price"])),
                         Decimal("133500"))
        self.assertEqual(Decimal(str(h["before"]["cost"])), Decimal("100300"))
        # now: the plaster is off — 18,750 of price, 13,750 of cost
        self.assertEqual(Decimal(str(h["now"]["price"])), Decimal("114750"))
        self.assertEqual(Decimal(str(h["now"]["cost"])), Decimal("86550"))
        # if both choices are taken: 1,250 + 7,800 of price, 1,000 + 6,000
        self.assertEqual(Decimal(str(h["if_all"]["price"])),
                         Decimal("105700"))
        self.assertEqual(Decimal(str(h["if_all"]["cost"])), Decimal("79550"))
        self.assertEqual(Decimal(str(h["if_all"]["margin_percent"])),
                         Decimal("24.7"))


class PackTests(Base):
    def setUp(self):
        super().setUp()
        self.offered()
        self.open(client_ref="CL/77")
        self.three()
        self.t_obj = Tender.objects.get(pk=self.tid)

    def test_the_proposal_prints_the_options_and_how_the_price_came_down(self):
        ctx = svc.submission_context(self.t_obj)
        v = ctx["ve"]
        self.assertEqual(ctx["pack_title"], "Value Engineering Proposal")
        self.assertEqual([r["amount"] for r in v["rows"]],
                         ["133,500.00", "(18,750.00)", "114,750.00"])
        self.assertEqual([r["amount"] for r in v["after"]],
                         ["(9,050.00)", "105,700.00"])
        self.assertEqual([o["state_key"] for o in v["options"]],
                         ["inc", "choice", "choice"])
        self.assertTrue(v["has_choice"])
        # only the option in force is marked on the bill
        self.assertEqual(v["tags"], {self.ids["4.3"]: "VE-01"})
        html = render_to_string("pdf/tender_submission.html", ctx)
        for text in ("Value Engineering Proposal", "VE-02", "LED fittings",
                     "Proposed: Light fitting, LED", "(9,050.00)",
                     "Your decision:", "your reference CL/77",
                     '<span class="vetag">VE-01</span>'):
            self.assertIn(text, html)
        # nothing of the house's side, in the words the client reads
        from django.utils.html import strip_tags
        read = strip_tags(html.split("<body>")[1])
        for word in ("cost", "Cost", "markup", "Markup", "margin", "Margin",
                     "Re-measured.", "100,300", "86,550"):
            self.assertNotIn(word, read)

    def test_the_workbook_carries_the_same_schedule(self):
        from io import BytesIO

        from openpyxl import load_workbook
        wb = load_workbook(BytesIO(tender_export.pack_workbook(self.t_obj)))
        self.assertIn("Value engineering", wb.sheetnames)
        cells = [str(c.value) for row in wb["Value engineering"].iter_rows()
                 for c in row if c.value is not None]
        self.assertTrue(any("VE-03" in c and "Standard paint" in c
                            for c in cells))
        self.assertIn("(18,750.00)", cells)
        self.assertFalse(any("cost" in c.lower() for c in cells))
        bill = [str(c.value) for row in wb["Bill of Quantities"].iter_rows()
                for c in row if c.value is not None]
        self.assertIn("Internal plaster  [VE-01]", bill)

    def test_an_ordinary_offer_prints_no_such_pages(self):
        other = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Other",
            "title": "Other"}, format="json").data
        ctx = svc.submission_context(Tender.objects.get(pk=other["id"]))
        self.assertIsNone(ctx["ve"])
        self.assertEqual(ctx["pack_title"],
                         "Bill of Quantities and Commercial Proposal")
        html = render_to_string("pdf/tender_submission.html", ctx)
        self.assertNotIn("Schedule of options", html)


class FinalTests(Base):
    def setUp(self):
        super().setUp()
        self.offered()
        self.open()
        self.inc, self.led, self.paint = self.three()
        self.send("114750")                 # R1, the proposal, issued

    def test_the_proposal_keeps_its_options_when_it_goes(self):
        ti = TenderIssue.objects.get(tender_id=self.tid,
                                     revision__rev_label="R1")
        self.assertEqual(ti.ve["role"], "PROPOSAL")
        self.assertEqual([o["label"] for o in ti.ve["options"]],
                         ["VE-01", "VE-02", "VE-03"])
        self.assertEqual(ti.ve["recon"]["total_now"], "114750.00")
        rd = self.round()
        self.assertEqual(rd["phase"], "DECISIONS")
        self.assertFalse(rd["editable"])
        self.assertTrue(rd["decidable"])
        # what went out cannot be re-written
        self.assertEqual(self.option(self.led, "save", title="X")
                         .status_code, 400)
        self.assertEqual(self.option(self.led, "drop", reason="x")
                         .status_code, 400)

    def test_the_clients_answer_then_the_final_offer(self):
        # an included option was never theirs to choose
        r = self.option(self.inc, "decide", decision="ACCEPTED")
        self.assertEqual(r.status_code, 400)
        r = self.option(self.led, "decide", decision="ACCEPTED",
                        note="Per their letter")
        self.assertEqual(r.status_code, 200, r.data)
        # recorded, but the bill waits for the final revision
        self.assertEqual(self.item("9.3").rate_supply, Decimal("100"))
        r = self.client.post(f"{self.url}/ve/final", {"round_id": self.rid},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("VE-03 is still waiting", r.data["detail"])
        # a second round cannot start over an unanswered one either
        r = self.client.post(f"{self.url}/ve/open", {}, format="json")
        self.assertIn("still waiting on the client", r.data["detail"])
        self.option(self.paint, "decide", decision="DECLINED")
        r = self.client.post(f"{self.url}/ve/final", {"round_id": self.rid},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        rd = r.data["rounds"][0]
        self.assertEqual((rd["phase"], rd["final_revision"]), ("FINAL", "R2"))
        it = self.item("9.3")
        self.assertEqual((it.rate_supply, it.unit_cost, it.description),
                         (Decimal("75"), Decimal("60"), "Light fitting, LED"))
        self.assertEqual(it.ve_note, "VE-02 · LED fittings")
        self.assertEqual(self.item("8.2").rate_supply, Decimal("13"))
        rec = rd["recon"]
        self.assertEqual(
            [Decimal(str(rec[k])) for k in ("base_total", "included",
                                            "accepted", "other", "total_now")],
            [Decimal("133500"), Decimal("18750"), Decimal("1250"), 0,
             Decimal("113500")])
        # the final pack: the reconciliation, and each option's answer
        ctx = svc.submission_context(Tender.objects.get(pk=self.tid))
        self.assertEqual(ctx["pack_subtitle"],
                         "Final offer after value engineering")
        self.assertEqual([x["amount"] for x in ctx["ve"]["rows"]],
                         ["133,500.00", "(18,750.00)", "(1,250.00)",
                          "113,500.00"])
        self.assertEqual([o["state"] for o in ctx["ve"]["options"]],
                         ["Included in this price", "Accepted", "Declined"])
        self.assertEqual(ctx["ve"]["after"], [])
        # the approver is told the options were approved on the proposal
        s = self.client.get(self.url).data["snapshot"]["ve"]
        self.assertEqual(s["role"], "FINAL")
        self.assertEqual(s["proposal_approved_by"], self.sig.full_name)
        # through the gate again, and the round is closed
        self.send("113500")
        rd = self.round()
        self.assertEqual(rd["phase"], "CLOSED")
        self.assertFalse(rd["decidable"])
        self.assertEqual(self.option(self.paint, "decide",
                                     decision="ACCEPTED").status_code, 400)
        ti = TenderIssue.objects.get(tender_id=self.tid,
                                     revision__rev_label="R2")
        self.assertEqual(ti.ve["role"], "FINAL")

    def test_an_answer_can_change_until_the_final_goes_up(self):
        self.option(self.led, "decide", decision="ACCEPTED")
        self.option(self.paint, "decide", decision="DECLINED")
        self.client.post(f"{self.url}/ve/final", {"round_id": self.rid},
                         format="json")
        self.option(self.paint, "decide", decision="ACCEPTED")
        self.assertEqual(self.item("8.2").rate_supply, Decimal("10.4"))
        self.option(self.led, "decide", decision="DECLINED")
        self.assertEqual(self.item("9.3").rate_supply, Decimal("100"))
        self.assertEqual(self.item("9.3").ve_note, "")
        # an answer taken back holds the final offer
        self.option(self.led, "decide", decision="PENDING")
        r = self.client.post(f"{self.url}/send-for-approval",
                             {"value": "106950"}, format="json")
        self.assertIn("VE-02 still waits", r.data["detail"])
        self.option(self.led, "decide", decision="DECLINED")
        r = self.client.post(f"{self.url}/send-for-approval",
                             {"value": "106950"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.option(self.led, "decide",
                                     decision="ACCEPTED").status_code, 400)

    def test_nothing_taken_up_leaves_the_proposal_as_the_offer(self):
        self.option(self.led, "decide", decision="DECLINED")
        self.option(self.paint, "decide", decision="DECLINED")
        r = self.client.post(f"{self.url}/ve/final", {"round_id": self.rid},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("R1 stands as the offer", r.data["detail"])
        # and the client may come back again: a second round, on R1
        d = self.open()
        self.assertEqual([x["number"] for x in d["rounds"]], [2, 1])
        self.assertEqual(d["rounds"][0]["base_rev"], "R1")
        self.assertEqual(Decimal(str(d["rounds"][0]["recon"]["base_total"])),
                         Decimal("114750"))
        # numbering runs on across the tender
        r = self.add("Paint, one coat less", [self.line("8.2", qty="2000")])
        self.assertEqual(r.data["rounds"][0]["options"][0]["label"], "VE-04")

    def test_the_clients_letter_is_kept_with_the_round(self):
        up = SimpleUploadedFile("answer.pdf", b"%PDF-letter",
                                content_type="application/pdf")
        r = self.client.post(
            f"{self.url}/ve/rounds/{self.rid}/answer",
            {"decision_ref": "CL/91", "decision_date": "2026-12-10",
             "file": up}, format="multipart")
        self.assertEqual(r.status_code, 200, r.data)
        rd = r.data["rounds"][0]
        self.assertEqual((rd["decision_ref"], rd["has_letter"],
                          rd["letter_name"]), ("CL/91", True, "answer.pdf"))
        g = self.client.get(f"{self.url}/ve/rounds/{self.rid}/answer")
        self.assertEqual((g.status_code, g.content), (200, b"%PDF-letter"))
        self.assertIn("inline", g["Content-Disposition"])
        # the answer's date is the date of the decisions made from it
        self.option(self.led, "decide", decision="ACCEPTED")
        self.assertEqual(str(TenderVeOption.objects.get(pk=self.led)
                             .decided_on), "2026-12-10")

    def test_the_award_carries_the_alternatives_to_the_project(self):
        self.option(self.led, "decide", decision="ACCEPTED")
        self.option(self.paint, "decide", decision="DECLINED")
        self.client.post(f"{self.url}/ve/final", {"round_id": self.rid},
                         format="json")
        self.send("113500")
        r = self.client.post(f"{self.url}/awarded", {
            "outcome_ref": "LOA/5", "value_awarded": "113500",
            "project_code": "VE BLK"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        p = Project.objects.get(code="VE BLK")
        admin = make_user("vo_admin", User.Role.ADMIN)
        self.client.force_authenticate(admin)
        d = self.client.get(f"/api/v1/projects/{p.id}/boq").data
        notes = {i["item_code"]: i["ve_note"] for i in d["items"]
                 if i["ve_note"]}
        self.assertEqual(notes, {"4.3": "VE-01 · Plaster re-measured",
                                 "9.3": "VE-02 · LED fittings"})
        self.assertEqual([(o["label"], o["outcome"])
                          for o in d["ve_accepted"]],
                         [("VE-01", "Included in the price"),
                          ("VE-02", "Accepted")])
        self.assertEqual(d["ve_accepted"][1]["lines"][0]["now"],
                         "Light fitting, LED")
        # the tender still reads its round, with the bill gone
        rd = self.client.get(f"{self.url}/ve").data["rounds"][0]
        self.assertEqual(Decimal(str(rd["recon"]["total_now"])),
                         Decimal("113500"))
        self.assertEqual(Decimal(str(rd["recon"]["other"])), 0)


class AllIncludedTests(Base):
    def test_one_revised_price_and_no_menu(self):
        self.offered()
        self.open()
        self.add("Plaster re-measured", [self.line("4.3", qty="2050")],
                 mode="INCLUDED")
        ctx = svc.submission_context(Tender.objects.get(pk=self.tid))
        self.assertFalse(ctx["ve"]["has_choice"])
        self.assertEqual(ctx["ve"]["after"], [])
        self.send("114750")
        rd = self.round()
        self.assertEqual(rd["phase"], "DECISIONS")
        # nothing is waiting on the client, so nothing stands in the way
        d = self.client.get(f"{self.url}/ve").data
        self.assertTrue(d["can_open"])
        r = self.client.post(f"{self.url}/ve/final", {"round_id": self.rid},
                             format="json")
        self.assertIn("R1 stands as the offer", r.data["detail"])


class LibraryTests(Base):
    def test_what_went_to_a_client_can_be_found_again(self):
        self.offered()
        self.open()
        self.three()
        lib = "/api/v1/tenders/ve-library"
        # not until it has gone out
        self.assertEqual(self.client.get(lib).data, [])
        self.send("114750")
        led = TenderVeOption.objects.get(title="LED fittings")
        self.option(led.id, "decide", decision="ACCEPTED")
        rows = self.client.get(lib).data
        self.assertEqual({x["label"] for x in rows},
                         {"VE-01", "VE-02", "VE-03"})
        rows = self.client.get(lib, {"q": "led sample"}).data
        self.assertEqual([(x["label"], x["outcome"], x["taken"])
                          for x in rows], [("VE-02", "Accepted", True)])
        self.assertEqual(rows[0]["lines"][0]["now"], "Light fitting, LED")
        self.assertEqual(rows[0]["client"], "Sample Client")
        # a PM reads the tenders of their own sites only
        pm = make_user("vo_pm2", User.Role.PM)
        self.client.force_authenticate(pm)
        self.assertEqual(self.client.get(lib).data, [])


class DualTests(Base):
    """An MVR offer priced in USD: the client's saving is rufiyaa, as the
    offer prints it; the house's side stays in dollars."""

    def test_the_saving_is_in_the_offers_currency(self):
        r = self.client.patch(self.url, {"currency": "MVR", "usd_shown": True,
                                         "offer_rate": "15.50"},
                              format="json")
        self.assertEqual(r.status_code, 200, r.data)
        with mock.patch("core.views_commercial.pdf_bytes",
                        return_value=b"%PDF"):
            r = self.issue(self.tid, "2069250")       # 133,500 × 15.50
        self.assertEqual(r.status_code, 200, r.data)
        d = self.open()
        self.assertEqual(Decimal(str(d["rounds"][0]["recon"]["base_total"])),
                         Decimal("2069250"))
        self.assertEqual((d["currency"], d["bill_currency"]), ("MVR", "USD"))
        r = self.add("LED fittings", [self.line("9.3", unit_cost="60")],
                     mode="INCLUDED")
        o = r.data["rounds"][0]["options"][0]
        # 50 × (100 − 75) × 15.50
        self.assertEqual(Decimal(str(o["saving"])), Decimal("19375"))
        self.assertEqual(Decimal(str(o["priced_saving"])), Decimal("1250"))
        rd = r.data["rounds"][0]
        self.assertEqual(Decimal(str(rd["recon"]["total_now"])),
                         Decimal("2049875"))
        self.assertEqual(rd["house"]["currency"], "USD")
        self.assertEqual(Decimal(str(rd["house"]["now"]["price"])),
                         Decimal("132250"))
        self.assertEqual(ve.pack_context(Tender.objects.get(pk=self.tid))
                         ["rows"][1]["amount"], "(19,375.00)")
