"""What an issued offer said, and the focus list (owner 2026-12-03).

Two things the value-engineering work stands on. An issued revision keeps
its own copy of the bill, because a further price is worked on the same live
bill and the first one could no longer be read back. And the bill is checked
for what does not add up — by plain rules every time, and by a reading that
writes flags a person accepts, dismisses or puts to the client.
"""
import json
from types import SimpleNamespace
from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from . import bill_check as bc
from .models import (Site, TenderBillCheck, TenderFlag, TenderIssue, User)
from .tests import make_user
from .tests_tenders import GateMixin

ROWS = [
    {"section": "Masonry", "description": "Masonry", "is_heading": True},
    {"section": "Masonry", "item_code": "4.2", "description": "Block wall",
     "unit": "m2", "qty": "1000", "rate_combined": "40", "unit_cost": "30"},
    {"section": "Masonry", "item_code": "4.3", "description":
     "Internal plaster", "unit": "m2", "qty": "3300", "rate_combined": "15",
     "unit_cost": "11"},
    {"section": "Finishes", "item_code": "8.2", "description":
     "Internal paint", "unit": "m2", "qty": "3000", "rate_combined": "13"},
    {"section": "Finishes", "item_code": "9.1", "description": "Skirting",
     "unit": "Item", "rate_combined": "14"},
    {"section": "Finishes", "item_code": "9.2", "description": "Floor trap",
     "unit": "Nos", "qty": "10"},
    {"section": "Finishes", "item_code": "9.3", "description": "Grille",
     "unit": "Nos", "qty": "5", "rate_combined": "100", "unit_cost": "140"},
    {"section": "Finishes", "item_code": "9.4", "description": "Power",
     "unit": "Item", "qty": "1", "price_note": "BY_CLIENT"},
]


class Base(GateMixin, TestCase):
    def setUp(self):
        self.site = Site.objects.create(code="VE1", name="Sample island",
                                        status=Site.Status.ACTIVE)
        self.qs = make_user("ve_qs", User.Role.QS)
        self.make_approvers("ve")
        self.client = APIClient()
        self.client.force_authenticate(self.qs)
        self.t = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Sample Client",
            "title": "Staff block"}, format="json").data
        self.tid = self.t["id"]
        self.url = f"/api/v1/tenders/{self.tid}"

    def price(self, rows=None):
        r = self.client.post(f"{self.url}/boq/items",
                             {"rows": rows or ROWS}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        return r.data

    def ids(self):
        return {i["item_code"]: i["id"] for i in
                self.client.get(f"{self.url}/boq").data["items"]}


class IssueKeptTests(Base):
    """An issued revision keeps what it said."""

    def test_issue_keeps_the_bill_terms_and_money(self):
        self.price()
        r = self.issue(self.tid, "128990")
        self.assertEqual(r.status_code, 200, r.data)
        ti = TenderIssue.objects.get(tender_id=self.tid)
        self.assertTrue(ti.at_issue)
        self.assertEqual(ti.revision.rev_label, "R0")
        plaster = next(x for x in ti.lines if x["item_code"] == "4.3")
        self.assertEqual(plaster["qty"], "3300.000")
        self.assertEqual(plaster["amount"], "49500.000000")
        # the house's side is kept with it
        self.assertEqual(plaster["unit_cost"], "11.000")
        self.assertEqual(ti.terms["validity_days"], 30)
        self.assertEqual(ti.stack["value"], "128990.00")
        # and it shows on the revision
        kept = r.data["revisions"][0]["kept"]
        self.assertTrue(kept["at_issue"])
        self.assertEqual(kept["line_count"], 7)

    def test_a_later_price_does_not_move_what_was_issued(self):
        self.price()
        self.issue(self.tid, "128990")
        rev_id = TenderIssue.objects.get().revision_id
        r = self.client.post(f"{self.url}/revision", {"note": "VE"},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        rows = [dict(x) for x in ROWS]
        rows[2] = {**rows[2], "qty": "2050"}        # plaster re-measured
        self.price(rows)
        got = self.client.get(f"{self.url}/issues/{rev_id}").data
        plaster = next(x for x in got["lines"] if x["item_code"] == "4.3")
        self.assertEqual(plaster["qty"], "3300.000")
        self.assertEqual(TenderIssue.objects.count(), 1)

    def test_an_offer_issued_before_copies_gets_one_when_revised(self):
        self.price()
        self.issue(self.tid, "128990")
        TenderIssue.objects.all().delete()          # as an older offer stands
        self.client.post(f"{self.url}/revision", {"note": "again"},
                         format="json")
        ti = TenderIssue.objects.get()
        self.assertFalse(ti.at_issue)
        self.assertEqual(ti.revision.rev_label, "R0")
        self.assertEqual(len(ti.lines), 8)

    def test_an_award_keeps_the_offer_before_the_bill_leaves(self):
        self.price()
        self.issue(self.tid, "128990")
        TenderIssue.objects.all().delete()
        r = self.client.post(f"{self.url}/awarded", {
            "outcome_ref": "LOA/1", "value_awarded": "128990",
            "project_code": "VE BLK"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        ti = TenderIssue.objects.get()
        self.assertFalse(ti.at_issue)
        self.assertEqual(len(ti.lines), 8)

    def test_the_pack_is_kept_as_a_file(self):
        self.price()
        with mock.patch("core.views_commercial.pdf_bytes",
                        return_value=b"%PDF-as-issued"):
            self.issue(self.tid, "128990")
        ti = TenderIssue.objects.get()
        self.assertTrue(ti.pdf)
        self.assertTrue(ti.xlsx)
        r = self.client.get(f"{self.url}/issues/{ti.revision_id}/pack.pdf")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, b"%PDF-as-issued")
        r = self.client.get(f"{self.url}/issues/{ti.revision_id}/pack.xlsx")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content[:2], b"PK")

    def test_a_failed_print_does_not_stop_the_issue(self):
        self.price()
        with mock.patch("core.views_commercial.pdf_bytes",
                        side_effect=RuntimeError("no engine")), \
                self.assertLogs("tenders", level="ERROR"):
            r = self.issue(self.tid, "128990")
        self.assertEqual(r.status_code, 200, r.data)
        ti = TenderIssue.objects.get()
        self.assertFalse(ti.pdf)
        self.assertEqual(len(ti.lines), 8)
        r = self.client.get(f"{self.url}/issues/{ti.revision_id}/pack.pdf")
        self.assertEqual(r.status_code, 404)

    def test_an_outsider_cannot_read_a_kept_offer(self):
        self.price()
        self.issue(self.tid, "128990")
        rev_id = TenderIssue.objects.get().revision_id
        self.client.force_authenticate(
            make_user("ve_clerk", User.Role.SITE_ADMIN, site=self.site))
        r = self.client.get(f"{self.url}/issues/{rev_id}")
        self.assertEqual(r.status_code, 403)


class RuleTests(Base):
    """What the plain rules find, with no model involved."""

    def flags(self):
        r = self.client.get(f"{self.url}/bill-check")
        self.assertEqual(r.status_code, 200, r.data)
        return r.data

    def test_the_money_map_ranks_the_bill(self):
        self.price()
        d = self.flags()
        self.assertEqual(d["money"]["total"], "129000.00")
        self.assertEqual(d["money"]["top"][0]["item_code"], "4.3")
        self.assertEqual(d["money"]["top"][0]["share"], 38.4)
        self.assertEqual(d["money"]["bills"][0]["name"], "Masonry")
        # plaster 49,500 on a cost of 36,300
        self.assertEqual(d["money"]["top"][0]["markup_percent"], 36.4)

    def test_each_rule_raises_one_flag_listing_its_lines(self):
        self.price()
        by = {f["kind"]: f for f in self.flags()["flags"]}
        self.assertEqual(set(by), {"NO_QTY", "NO_RATE", "BELOW_COST",
                                   "NO_COST"})
        self.assertEqual([x["item_code"] for x in by["NO_QTY"]["lines"]],
                         ["9.1"])
        self.assertEqual([x["item_code"] for x in by["NO_RATE"]["lines"]],
                         ["9.2"])
        # the grille: sold at 100 on a cost of 140, five of them
        self.assertEqual(str(by["BELOW_COST"]["amount"]), "200.00")
        self.assertEqual(by["BELOW_COST"]["effect"], "RISK")
        # paint is a big line with no cost behind it
        self.assertEqual([x["item_code"] for x in by["NO_COST"]["lines"]],
                         ["8.2"])

    def test_a_line_answered_by_client_is_not_a_missing_price(self):
        self.price()
        by = {f["kind"]: f for f in self.flags()["flags"]}
        codes = [x["item_code"] for x in by["NO_RATE"]["lines"]]
        self.assertNotIn("9.4", codes)

    def test_a_fault_put_right_leaves_the_list(self):
        self.price()
        self.flags()
        rows = [dict(x) for x in ROWS]
        rows[4] = {**rows[4], "qty": "120"}
        self.price(rows)
        kinds = {f["kind"] for f in self.flags()["flags"]}
        self.assertNotIn("NO_QTY", kinds)

    def test_a_dismissed_rule_stays_dismissed_until_a_new_line_joins(self):
        self.price()
        f = next(x for x in self.flags()["flags"] if x["kind"] == "NO_QTY")
        r = self.client.post(f"{self.url}/flags/{f['id']}/dismiss",
                             {"note": "rate only"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        again = next(x for x in self.flags()["flags"]
                     if x["kind"] == "NO_QTY")
        self.assertEqual(again["status"], "DISMISSED")
        self.assertEqual(again["note"], "rate only")
        self.assertEqual(again["decided_by"], self.qs.full_name)
        # the same lines saved again by the editor keep their ids
        got = self.client.get(f"{self.url}/boq").data["items"]
        rows = [{**x, "rate_combined": x["rate_supply"]} for x in got]
        rows.append({"section": "Finishes", "item_code": "9.5",
                     "description": "Sign board", "unit": "Item",
                     "rate_combined": "900"})
        self.price(rows)
        again = next(x for x in self.flags()["flags"]
                     if x["kind"] == "NO_QTY")
        self.assertEqual(again["status"], "OPEN")
        self.assertEqual(len(again["lines"]), 2)

    def test_a_reader_sees_the_list_and_decides_nothing(self):
        self.price()
        f = next(x for x in self.flags()["flags"] if x["kind"] == "NO_QTY")
        self.client.force_authenticate(self.sig)
        d = self.flags()
        self.assertFalse(d["can_decide"])
        r = self.client.post(f"{self.url}/flags/{f['id']}/accept", {},
                             format="json")
        self.assertEqual(r.status_code, 403)


def _turn(content, stop="end_turn"):
    """A model turn as the reader receives it."""
    return SimpleNamespace(
        content=content, stop_reason=stop, model="claude-opus-5-5",
        usage=SimpleNamespace(input_tokens=1000, output_tokens=500))


class ReadingTests(Base):
    """The model's reading, with the model stood in for."""

    def setUp(self):
        super().setUp()
        self.price()
        self.code = self.ids()
        self.result = {
            "summary": "A three-storey staff block.",
            "sound": ["Floor tiles agree with the ceilings."],
            "flags": [{
                "kind": "QUANTITY", "effect": "SAVING",
                "confidence": "MEDIUM",
                "title": "Internal plaster is above the wall faces",
                "working": "Walls 1,000 m2 give 2,000 m2 of faces; plaster "
                           "is 3,300 m2.",
                "settle": "Re-measure the plaster.",
                "line_ids": [self.code["4.3"], self.code["4.2"], 999999],
                "amount": "19,500.00", "amount_basis": "1,300 m2 at 15.00",
                "question": "Please confirm the internal plaster area."},
                {"kind": "SPEC", "effect": "SAVING", "confidence": "LOW",
                 "title": "Grille looks heavy for its use",
                 "working": "A rule of thumb.", "settle": "Ask the engineer.",
                 "line_ids": [self.code["9.3"]], "amount": "",
                 "amount_basis": "ignored with no amount", "question": ""}]}
        self.turns = [_turn([{"type": "text",
                              "text": json.dumps(self.result)}])]
        self.seen = []

        def request(_client, _model, messages):
            self.seen.append(json.loads(json.dumps(messages)))
            return self.turns.pop(0)
        for target, repl in (("_request", request),
                             ("_client", lambda: object())):
            p = mock.patch.object(bc, target, repl)
            p.start()
            self.addCleanup(p.stop)

    def read(self):
        r = self.client.post(f"{self.url}/bill-check", {}, format="json")
        self.assertEqual(r.status_code, 202, r.data)
        return r.data

    def claude(self, d):
        return [f for f in d["flags"] if f["source"] == "CLAUDE"]

    def test_the_reading_writes_its_points_as_flags(self):
        d = self.read()
        self.assertEqual(d["check"]["status"], "DONE")
        self.assertEqual(d["check"]["summary"], "A three-storey staff block.")
        self.assertEqual(d["check"]["sound"],
                         ["Floor tiles agree with the ceilings."])
        plaster, grille = self.claude(d)
        self.assertEqual(str(plaster["amount"]), "19500.00")
        self.assertEqual(plaster["amount_basis"], "1,300 m2 at 15.00")
        # a line the model named that is not on the bill is dropped
        self.assertEqual([x["item_code"] for x in plaster["lines"]],
                         ["4.3", "4.2"])
        self.assertIsNone(grille["amount"])
        self.assertEqual(grille["amount_basis"], "")
        c = TenderBillCheck.objects.get()
        self.assertEqual(str(c.cost_usd), "0.0140")

    def test_the_bill_goes_to_the_model_with_ids_costs_and_notes(self):
        self.read()
        text = self.seen[0][0]["content"][0]["text"]
        self.assertIn(f"#{self.code['4.3']} 4.3 Internal plaster | m2 | "
                      "3,300.000 | 15.00 | - | 49,500.00 | 11.00", text)
        self.assertIn("===== BILL: Finishes =====", text)
        self.assertIn("NO QTY", text)
        self.assertIn("[By client]", text)

    def test_a_lookup_is_answered_and_the_reading_goes_on(self):
        self.turns.insert(0, _turn([{
            "type": "tool_use", "id": "tu_1", "name": "past_offers",
            "input": {"search": "internal plaster"}}], stop="tool_use"))
        d = self.read()
        self.assertEqual(d["check"]["status"], "DONE")
        self.assertEqual(d["check"]["steps"],
                         [{"tool": "past_offers",
                           "search": "internal plaster", "found": 0}])
        back = self.seen[1][-1]["content"][0]
        self.assertEqual(back["type"], "tool_result")
        self.assertEqual(back["tool_use_id"], "tu_1")

    def test_past_offers_reads_other_bills_and_never_this_one(self):
        other = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Another Client",
            "title": "Villa"}, format="json").data
        self.client.post(f"/api/v1/tenders/{other['id']}/boq/items", {
            "rows": [{"description": "Internal plaster 13mm", "unit": "m2",
                      "qty": "50", "rate_combined": "12",
                      "unit_cost": "9"}]}, format="json")
        from .models import Tender
        got = json.loads(bc.Tools(Tender.objects.get(pk=self.tid))
                         .past_offers("internal plaster"))
        self.assertEqual(got["found"], 1)
        self.assertEqual(got["rows"][0]["rate"], "12.000")
        self.assertEqual(got["rows"][0]["cost_per_unit"], "9.000")
        self.assertIn(other["ref"], got["rows"][0]["where"])

    def test_a_second_reading_replaces_open_points_and_keeps_decisions(self):
        d = self.read()
        plaster, grille = self.claude(d)
        self.client.post(f"{self.url}/flags/{grille['id']}/dismiss",
                         {"note": "engineer says it stays"}, format="json")
        self.result["flags"] = [self.result["flags"][0]]
        self.result["flags"][0]["title"] = "Plaster above the wall faces"
        self.turns.append(_turn([{"type": "text",
                                  "text": json.dumps(self.result)}]))
        d = self.read()
        titles = {f["title"]: f["status"] for f in self.claude(d)}
        self.assertEqual(titles, {
            "Plaster above the wall faces": "OPEN",
            "Grille looks heavy for its use": "DISMISSED"})
        # and the model is told what was already looked at
        text = self.seen[-1][0]["content"][0]["text"]
        self.assertIn("Grille looks heavy for its use (dismissed: engineer "
                      "says it stays)", text)

    def test_a_point_is_put_to_the_client_as_a_query(self):
        d = self.read()
        plaster = self.claude(d)[0]
        self.assertEqual(plaster["question"],
                         "Please confirm the internal plaster area.")
        r = self.client.post(f"{self.url}/flags/{plaster['id']}/query",
                             {"question": plaster["question"]},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertTrue(r.data["query_ref"])
        f = TenderFlag.objects.get(pk=plaster["id"])
        self.assertEqual(f.status, "ACCEPTED")
        self.assertEqual(f.query_item.question,
                         "Please confirm the internal plaster area.")
        self.assertEqual(f.query_item.reference, "BOQ item 4.3, 4.2")
        # a second point joins the same sheet; the same point is not asked twice
        r = self.client.post(f"{self.url}/flags/{plaster['id']}/query",
                             {"question": "again"}, format="json")
        self.assertEqual(r.status_code, 400)
        grille = self.claude(d)[1]
        r2 = self.client.post(f"{self.url}/flags/{grille['id']}/query",
                              {"question": "Is a lighter grille acceptable?"},
                              format="json")
        self.assertEqual(r2.data["query_ref"], r.data.get("query_ref")
                         or r2.data["query_ref"])
        self.assertEqual(f.query_item.query.items.count(), 2)

    def test_an_awarded_tender_keeps_its_flags_after_the_bill_has_gone(self):
        self.read()
        self.issue(self.tid, "128990")
        r = self.client.post(f"{self.url}/awarded", {
            "outcome_ref": "LOA/2", "value_awarded": "128990",
            "project_code": "VE BLK"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        d = self.client.get(f"{self.url}/bill-check").data
        self.assertFalse(d["exists"])
        self.assertEqual(d["bill_moved_to"], "VE BLK")
        self.assertFalse(d["can_decide"])
        self.assertEqual(len(self.claude(d)), 2)
        # the rules' flags stand as they did; nothing is read from a bill
        # that is no longer here
        self.assertTrue(any(f["source"] == "RULE" for f in d["flags"]))

    def test_a_failed_reading_says_why_and_leaves_the_rules(self):
        self.turns = [_turn([], stop="refusal")]
        d = self.read()
        self.assertEqual(d["check"]["status"], "FAILED")
        self.assertIn("declined", d["check"]["error"])
        self.assertTrue(any(f["source"] == "RULE" for f in d["flags"]))
        self.assertEqual(self.claude(d), [])

    def test_no_key_is_said_plainly(self):
        mock.patch.stopall()
        with mock.patch.dict("os.environ", {}, clear=False) as env:
            env.pop("ANTHROPIC_API_KEY", None)
            d = self.read()
        self.assertEqual(d["check"]["status"], "FAILED")
        self.assertIn("ANTHROPIC_API_KEY", d["check"]["error"])

    def test_an_empty_bill_is_not_sent(self):
        self.client.post(f"{self.url}/boq/items", {"rows": [
            {"description": "Preliminaries", "is_heading": True}]},
            format="json")
        r = self.client.post(f"{self.url}/bill-check", {}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.seen, [])

    def test_a_reader_cannot_start_a_reading(self):
        self.client.force_authenticate(self.sig)
        r = self.client.post(f"{self.url}/bill-check", {}, format="json")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.seen, [])
