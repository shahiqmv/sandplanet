"""Splitting one offer into separate offers (owner 2026-12-11).

A client asked for an offer of three bills as two quotations: two of the
bills were two projects with two budgets. The split makes the new tenders
from the bill as it stands, shares the preliminaries between them by value,
and closes the first as replaced — not lost, not withdrawn.
"""
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from . import commercial, tender_split
from . import tenders as svc
from .models import AuditLog, Site, Tender, User
from .tests import make_user

D = Decimal
PRELIMS = "Bill No. 01 - Preliminaries"
DECK = "Bill No. 02 - Deck"
FENCE = "Bill No. 03 - Fence"


class SplitTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(code="KIH", name="Kihavah",
                                        status=Site.Status.ACTIVE)
        self.qs = make_user("sp_qs", User.Role.QS)
        self.director = make_user("sp_dir", User.Role.DIRECTOR)
        self.client = APIClient()
        self.client.force_authenticate(self.qs)
        self.t = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Sample Resort",
            "title": "Deck and fence replacement",
            "payment_terms": "50% advance, 50% on completion"},
            format="json").data
        self.url = f"/api/v1/tenders/{self.t['id']}"
        rows = [
            {"section": PRELIMS, "description": "Mobilisation",
             "unit": "LS", "qty": "1", "unit_cost": "800",
             "rate_combined": "1000"},
            {"section": DECK, "description": "Deck boards", "unit": "m2",
             "qty": "100", "unit_cost": "20", "rate_combined": "30"},
            {"section": DECK, "description": "Joists", "unit": "m",
             "qty": "50", "unit_cost": "15", "rate_combined": "20"},
            {"section": FENCE, "description": "Fence panels", "unit": "m",
             "qty": "40", "unit_cost": "18", "rate_combined": "25"},
        ]
        r = self.client.post(f"{self.url}/boq/items", {"rows": rows},
                             format="json")
        assert r.status_code in (200, 201), r.data
        # deck 4,000 · fence 1,000 · preliminaries 1,000

    def tender(self, pk=None):
        return Tender.objects.select_related("document").get(
            pk=pk or self.t["id"])

    def do(self, shared_mode="VALUE", shared=(1,), **over):
        body = {"offers": [{"title": "Deck replacement", "bills": [2]},
                           {"title": "Privacy fence", "bills": [3]}],
                "shared": list(shared), "shared_mode": shared_mode, **over}
        return self.client.post(f"{self.url}/split", body, format="json")

    def lines(self, t):
        return list(svc.boq_for(t).items.order_by("sort_order", "id"))

    def bills(self, t):
        return [(name, sum((i.amount or 0 for i in ls), D("0")))
                for name, ls in commercial.bill_groups(self.lines(t))]

    # ---- the plan ------------------------------------------------------

    def test_the_dialog_is_given_the_bills(self):
        p = self.client.get(f"{self.url}/split").data
        self.assertIsNone(p["blocked"])
        self.assertEqual([(b["no"], b["name"], b["lines"]) for b in p["bills"]],
                         [(1, PRELIMS, 1), (2, DECK, 2), (3, FENCE, 1)])

    # ---- the split -------------------------------------------------------

    def test_two_offers_each_with_its_bill_and_its_part_of_the_shared_one(self):
        r = self.do()
        self.assertEqual(r.status_code, 201, r.data)
        deck, fence = [self.tender(x["id"]) for x in r.data["made"]]
        self.assertEqual([x["ref"] for x in r.data["made"]],
                         ["TDR-KIH-002", "TDR-KIH-003"])
        # preliminaries shared 4,000 : 1,000 — and renumbered in each
        self.assertEqual(self.bills(deck),
                         [(PRELIMS, D("800.000")), (DECK, D("4000.000"))])
        self.assertEqual(self.bills(fence),
                         [(PRELIMS, D("200.000")),
                          ("Bill No. 02 - Fence", D("1000.000"))])
        # the quantity stays as the client wrote it; rate and cost scale
        mob = self.lines(fence)[0]
        self.assertEqual((mob.qty, mob.rate_supply, mob.unit_cost),
                         (D("1.000"), D("200.000"), D("160.000")))
        # a bill of its own comes across untouched, cost and all
        panels = self.lines(fence)[1]
        self.assertEqual((panels.qty, panels.rate_supply, panels.unit_cost),
                         (D("40.000"), D("25.000"), D("18.000")))

    def test_each_is_a_draft_tender_of_its_own_carrying_the_terms(self):
        r = self.do()
        deck = self.tender(r.data["made"][0]["id"])
        self.assertEqual((deck.document.status, deck.title,
                          deck.client_name, deck.payment_terms),
                         ("DRAFT", "Deck replacement", "Sample Resort",
                          "50% advance, 50% on completion"))
        self.assertEqual((deck.split_from_id, deck.split_from_rev),
                         (self.t["id"], "R0"))
        d = self.client.get(f"/api/v1/tenders/{deck.id}").data
        self.assertEqual(d["split_from"]["ref"], "TDR-KIH-001")
        self.assertEqual(d["revisions"][0]["note"], "Split from TDR-KIH-001 R0")

    def test_the_first_offer_is_replaced_not_lost(self):
        self.do()
        t = self.tender()
        self.assertEqual(t.document.status, "REPLACED")
        self.assertIn("TDR-KIH-002, TDR-KIH-003", t.lost_reason)
        d = self.client.get(self.url).data
        self.assertEqual([x["ref"] for x in d["split_into"]],
                         ["TDR-KIH-002", "TDR-KIH-003"])
        # its own bill is still there, as it was
        self.assertEqual(len(self.lines(t)), 4)
        self.assertTrue(AuditLog.objects.filter(event="TENDER_SPLIT").exists())
        # and it is closed: no second split
        self.assertEqual(self.do().status_code, 400)

    def test_a_shared_bill_can_be_copied_in_full_instead(self):
        r = self.do(shared_mode="FULL")
        fence = self.tender(r.data["made"][1]["id"])
        self.assertEqual(self.bills(fence)[0], (PRELIMS, D("1000.000")))

    def test_or_the_bill_goes_to_one_offer_whole(self):
        r = self.do(shared=(), offers=[
            {"title": "Deck replacement", "bills": [1, 2]},
            {"title": "Privacy fence", "bills": [3]}])
        self.assertEqual(r.status_code, 201, r.data)
        deck, fence = [self.tender(x["id"]) for x in r.data["made"]]
        self.assertEqual(len(self.bills(deck)), 2)
        self.assertEqual(self.bills(fence),
                         [("Bill No. 01 - Fence", D("1000.000"))])

    def test_a_working_is_scaled_with_its_line(self):
        t = self.tender()
        mob = self.lines(t)[0]
        _w, msg = commercial.set_workings(mob, [
            {"kind": "MATERIAL", "description": "Barge trip", "qty": "=2*200",
             "rate": "2"}], "25", None, self.qs)
        self.assertIsNone(msg)
        r = self.do()
        fence = self.tender(r.data["made"][1]["id"])
        line = self.lines(fence)[0]
        w = line.workings.get()
        self.assertEqual((w.qty, w.rate, w.amount),
                         (D("80.0000"), D("2.000"), D("160.000")))
        # the cell still works as a formula, and still gives that figure
        self.assertEqual(commercial.eval_expr(w.qty_expr), D("80"))
        self.assertEqual(line.unit_cost, D("160.000"))

    def test_a_discount_and_an_allowance_are_shared_to_the_cent(self):
        t = self.tender()
        t.discount_amount = D("100.01")
        t.save(update_fields=["discount_amount"])
        t.provisional_items.create(label="Contingency", amount=D("333.33"),
                                   sort_order=1)
        r = self.do()
        deck, fence = [self.tender(x["id"]) for x in r.data["made"]]
        self.assertEqual(deck.discount_amount + fence.discount_amount,
                         D("100.01"))
        self.assertEqual(deck.discount_amount, D("80.01"))
        self.assertEqual(
            deck.provisional_items.get().amount
            + fence.provisional_items.get().amount, D("333.33"))

    # ---- what it refuses -------------------------------------------------

    def test_every_bill_has_to_go_somewhere_and_each_offer_needs_its_own(self):
        r = self.do(shared=())
        self.assertEqual(r.status_code, 400)
        self.assertIn(PRELIMS, r.data["detail"])
        r = self.do(offers=[{"title": "Deck", "bills": [2, 3]},
                            {"title": "Nothing", "bills": []}])
        self.assertIn("no bill of its own", r.data["detail"])
        r = self.do(offers=[{"title": "Deck", "bills": [2]},
                            {"title": "", "bills": [3]}])
        self.assertIn("title", r.data["detail"])
        self.assertEqual(self.tender().document.status, "DRAFT")
        self.assertEqual(Tender.objects.count(), 1)

    def test_not_while_an_approver_is_reading_it(self):
        self.client.post(f"{self.url}/send-for-approval", {"value": "6000"},
                         format="json")
        r = self.do()
        self.assertEqual(r.status_code, 400)
        self.assertIn("with an approver", r.data["detail"])

    def test_the_qs_team_splits_it(self):
        sig = make_user("sp_sig", User.Role.SIGNATORY)   # reads, never writes
        self.client.force_authenticate(sig)
        r = self.do()
        self.assertEqual(r.status_code, 400)
        self.assertIn("QS team", r.data["detail"])
        self.assertEqual(Tender.objects.count(), 1)

    def test_a_split_made_by_mistake_is_reopened_by_the_director(self):
        self.do()
        self.client.force_authenticate(self.director)
        r = self.client.post(f"{self.url}/reopen",
                             {"comment": "Client changed its mind"},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.tender().document.status, "DRAFT")

    def test_one_bill_is_not_split(self):
        t = self.tender()
        svc.boq_for(t).items.exclude(section=DECK).delete()
        self.assertIn("one bill", tender_split.blocked(t))
