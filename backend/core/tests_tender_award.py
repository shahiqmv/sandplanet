"""Awarding an offer BOQ by BOQ, and what follows from it (owner 2026-12-13).

"client award packagewise like FOH or BOH or MEP or all together." An award
names the BOQs it is for and makes one project of them; the rest stays on
the tender, still with the client. A project made of several BOQs is then
claimed BOQ by BOQ. With it: moving a bill from one BOQ to another, one
offer per BOQ in the split, and the bill check and value engineering saying
which BOQ a line is in.
"""
from decimal import Decimal

from . import (bill_check, boq_packages, commercial, tender_split,
               value_engineering)
from . import tenders as svc
from .models import (AuditLog, Boq, BoqItem, Project, ProgressClaim,
                     TenderAward, TenderProvisionalItem, User)
from .tests import make_user
from .tests_boq_packages import PRELIMS, WORKS, Base
from .tests_tenders import GateMixin

D = Decimal


class AwardBase(GateMixin, Base):
    """FOH 4,000 · BOH 8,000 · MEP 12,000 — an offer of 24,000, issued."""

    def setUp(self):
        super().setUp()
        self.make_approvers("aw")
        self.foh, self.boh, self.mep = self.three()

    def out(self, value="24000"):
        r = self.issue(self.t["id"], value)
        self.assertEqual(r.status_code, 200, r.data)
        return r

    def award(self, body):
        return self.client.post(f"{self.url}/awarded", body, format="json")

    def bill(self, owner):
        """[(BOQ name, description)] of the priced lines, in order."""
        boq = Boq.objects.get(**commercial.owner_key(owner))
        return [(i.package.name if i.package_id else "", i.description)
                for i in boq.items.order_by("sort_order", "id")
                if not i.is_heading]


class AllTogetherTests(AwardBase):
    def test_award_all_together_makes_one_project_of_every_boq(self):
        self.out()
        r = self.award({"project_code": "RESORT", "outcome_ref": "LOA-1"})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["status"], "AWARDED")
        self.assertEqual(r.data["awarded_projects"], ["RESORT"])
        p = Project.objects.get(code="RESORT")
        self.assertEqual(p.contract_value, D("24000"))
        self.assertEqual(p.title, "Resort construction")
        self.assertEqual([x.name for x in p.boq.packages.all()],
                         ["FOH", "BOH", "MEP"])
        self.assertEqual(len(boq_packages.summary(p.boq)), 3)
        a = TenderAward.objects.get()
        self.assertTrue(a.whole)
        self.assertEqual([b["name"] for b in a.boqs], ["FOH", "BOH", "MEP"])
        self.assertIsNone(svc.boq_for(self.tender()))

    def test_naming_every_boq_is_the_same_as_naming_none(self):
        self.out()
        r = self.award({"project_code": "RESORT",
                        "packages": [self.mep, self.foh, self.boh]})
        self.assertEqual(r.data["status"], "AWARDED")
        self.assertTrue(TenderAward.objects.get().whole)

    def test_an_award_that_cannot_be_made_leaves_the_tender_as_it_was(self):
        """It used to be marked awarded first and refused second."""
        self.out()
        r = self.award({"outcome_ref": "LOA-1"})          # no project code
        self.assertEqual(r.status_code, 400)
        t = self.tender()
        self.assertEqual(t.document.status, "ISSUED")
        self.assertIsNone(t.value_awarded)
        self.assertFalse(Project.objects.exists())

    def test_a_bill_that_is_not_divided_is_awarded_whole(self):
        one = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Sample Resort",
            "title": "Jetty"}, format="json").data
        self.client.post(f"/api/v1/tenders/{one['id']}/boq/items", {"rows": [
            {"description": "Piling", "unit": "m", "qty": "10",
             "unit_cost": "1", "rate_combined": "50"}]}, format="json")
        self.issue(one["id"], "500")
        url = f"/api/v1/tenders/{one['id']}/awarded"
        r = self.client.post(url, {"project_code": "JT", "packages": [1]},
                             format="json")
        self.assertEqual(r.status_code, 400)
        r = self.client.post(url, {"project_code": "JT"}, format="json")
        self.assertEqual(r.data["status"], "AWARDED")
        p = Project.objects.get(code="JT")
        self.assertEqual(p.contract_value, D("500"))
        self.assertFalse(p.boq.packages.exists())


class OneBoqTests(AwardBase):
    def test_one_boq_goes_to_its_project_and_the_rest_stays(self):
        self.out()
        r = self.award({"project_code": "R-FOH", "packages": [self.foh],
                        "outcome_ref": "LOA-FOH"})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["status"], "ISSUED")
        self.assertTrue(r.data["part_awarded"])
        self.assertEqual(r.data["awarded_projects"], ["R-FOH"])
        self.assertEqual([b["name"] for b in r.data["award_boqs"]],
                         ["BOH", "MEP"])
        p = Project.objects.get(code="R-FOH")
        self.assertEqual(p.title, "Resort construction — FOH")
        self.assertEqual(p.contract_value, D("4000"))
        self.assertEqual(p.loa_ref, "LOA-FOH")
        self.assertEqual(self.bill(p), [("FOH", "Mobilisation"),
                                        ("FOH", "Blockwork")])
        self.assertEqual(p.boq.total, D("4000"))
        t = self.tender()
        self.assertEqual(self.bill(t), [("BOH", "Mobilisation"),
                                        ("BOH", "Blockwork"),
                                        ("MEP", "Mobilisation"),
                                        ("MEP", "Blockwork")])
        self.assertEqual(svc.boq_for(t).total, D("20000"))
        # each bill is laid out again from the top
        for boq in (p.boq, svc.boq_for(t)):
            self.assertEqual(
                list(boq.items.order_by("sort_order").values_list(
                    "sort_order", flat=True)),
                list(range(boq.items.count())))
        a = TenderAward.objects.get()
        self.assertFalse(a.whole)
        self.assertEqual((a.offered, a.value_awarded, a.loa_ref),
                         (D("4000"), D("4000"), "LOA-FOH"))
        self.assertEqual(t.value_awarded, D("4000"))
        ev = AuditLog.objects.filter(event="TENDER_PART_AWARDED").get()
        self.assertEqual(ev.detail["boqs"], ["FOH"])
        self.assertEqual(ev.detail["still_on_offer"], ["BOH", "MEP"])
        # nothing in the trail says what the contract is worth
        self.assertNotIn("4000", str(ev.detail))

    def test_the_lines_are_moved_with_their_costs_not_copied(self):
        self.out()
        before = set(svc.boq_for(self.tender()).items.filter(
            package_id=self.foh).values_list("id", flat=True))
        self.award({"project_code": "R-FOH", "packages": [self.foh]})
        p = Project.objects.get(code="R-FOH")
        self.assertEqual(set(p.boq.items.values_list("id", flat=True)),
                         before)
        self.assertEqual(
            p.boq.items.get(description="Blockwork").unit_cost, D("20"))

    def test_the_sum_awarded_can_differ_from_the_sum_offered(self):
        self.out()
        self.award({"project_code": "R-FOH", "packages": [self.foh],
                    "value_awarded": "3900"})
        self.assertEqual(Project.objects.get(code="R-FOH").contract_value,
                         D("3900"))
        a = TenderAward.objects.get()
        self.assertEqual((a.offered, a.value_awarded),
                         (D("4000"), D("3900")))

    def test_two_boqs_on_one_letter_make_one_project(self):
        self.out()
        r = self.award({"project_code": "R-FM",
                        "packages": [self.mep, self.foh]})
        self.assertEqual(r.data["status"], "ISSUED")
        p = Project.objects.get(code="R-FM")
        self.assertEqual(p.title, "Resort construction — FOH and MEP")
        self.assertEqual(p.contract_value, D("16000"))
        self.assertEqual([x.name for x in p.boq.packages.all()],
                         ["FOH", "MEP"])
        self.assertEqual([b["name"] for b in r.data["award_boqs"]], ["BOH"])

    def test_what_is_left_still_reads_as_one_offer(self):
        """The snapshot and the money are of what is still on offer."""
        self.out()
        r = self.award({"project_code": "R-FOH", "packages": [self.foh]})
        s = r.data["snapshot"]
        self.assertEqual(D(str(s["offer_value"])), D("20000"))
        self.assertEqual(D(str(s["bill_total"])), D("20000"))
        self.assertTrue(s["bill_matches_offer"])
        self.assertEqual([p["name"] for p in s["packages"]], ["BOH", "MEP"])
        # 8% GST on what is left
        self.assertEqual(D(str(s["grand_total"])), D("21600.00"))
        # what the offer went out at is not restated
        self.assertEqual(D(str(r.data["value_submitted"])), D("24000"))

    def test_the_rest_awarded_later_closes_the_tender(self):
        self.out()
        self.award({"project_code": "R-FOH", "packages": [self.foh]})
        r = self.award({"project_code": "R-REST", "outcome_ref": "LOA-2"})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["status"], "AWARDED")
        self.assertFalse(r.data["part_awarded"])
        self.assertEqual(r.data["awarded_projects"], ["R-FOH", "R-REST"])
        self.assertEqual(D(str(r.data["value_awarded"])), D("24000"))
        p = Project.objects.get(code="R-REST")
        self.assertEqual(p.title, "Resort construction — BOH and MEP")
        self.assertEqual(p.contract_value, D("20000"))
        self.assertEqual([x.name for x in p.boq.packages.all()],
                         ["BOH", "MEP"])
        self.assertIsNone(svc.boq_for(self.tender()))
        self.assertEqual([a["boqs"] for a in r.data["awards"]],
                         [["FOH"], ["BOH", "MEP"]])

    def test_one_at_a_time_until_none_is_left(self):
        self.out()
        self.award({"project_code": "R-FOH", "packages": [self.foh]})
        self.award({"project_code": "R-BOH", "packages": [self.boh]})
        r = self.award({"project_code": "R-MEP", "packages": [self.mep]})
        self.assertEqual(r.data["status"], "AWARDED")
        self.assertEqual(
            [str(p.contract_value) for p in Project.objects.order_by("id")],
            ["4000.00", "8000.00", "12000.00"])
        self.assertEqual(D(str(r.data["value_awarded"])), D("24000"))

    def test_a_boq_already_awarded_cannot_be_awarded_again(self):
        self.out()
        self.award({"project_code": "R-FOH", "packages": [self.foh]})
        r = self.award({"project_code": "R-FOH2", "packages": [self.foh]})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Project.objects.count(), 1)

    def test_a_boq_with_nothing_priced_is_not_awarded_on_its_own(self):
        empty = self.add("Landscaping")
        self.out()
        r = self.award({"project_code": "R-LS", "packages": [empty]})
        self.assertEqual(r.status_code, 400)
        self.assertIn("nothing priced", r.data["detail"])
        self.assertFalse(Project.objects.exists())

    def test_it_is_awarded_only_once_it_has_gone_to_the_client(self):
        r = self.award({"project_code": "R-FOH", "packages": [self.foh]})
        self.assertEqual(r.status_code, 400)


class TheRestTests(AwardBase):
    def test_the_rest_lost_closes_it_as_awarded(self):
        self.out()
        self.award({"project_code": "R-FOH", "packages": [self.foh]})
        r = self.client.post(f"{self.url}/lost",
                             {"lost_reason": "Given to another contractor",
                              "lost_to": "Another Co"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["status"], "AWARDED")
        self.assertTrue(r.data["rest_not_awarded"])
        self.assertEqual(r.data["lost_to"], "Another Co")
        self.assertEqual([b["name"] for b in r.data["award_boqs"]],
                         ["BOH", "MEP"])
        self.assertTrue(AuditLog.objects.filter(
            event="TENDER_REST_LOST").exists())
        # the bill that was not awarded stays on the tender, as a lost one's
        self.assertEqual(svc.boq_for(self.tender()).total, D("20000"))

    def test_that_answer_can_be_taken_back(self):
        self.out()
        self.award({"project_code": "R-FOH", "packages": [self.foh]})
        self.client.post(f"{self.url}/lost", {"lost_reason": "x"},
                         format="json")
        self.client.force_authenticate(self.director)
        r = self.client.post(f"{self.url}/reopen",
                             {"comment": "Still being decided"},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["status"], "ISSUED")
        self.assertTrue(r.data["part_awarded"])
        self.assertEqual(r.data["lost_reason"], "")
        # and an award of all of it is still not reopened
        self.client.force_authenticate(self.qs)
        self.award({"project_code": "R-REST"})
        self.client.force_authenticate(self.director)
        r = self.client.post(f"{self.url}/reopen", {"comment": "no"},
                             format="json")
        self.assertEqual(r.status_code, 400)

    def test_a_further_price_starts_from_what_is_left(self):
        self.out()
        self.award({"project_code": "R-FOH", "packages": [self.foh]})
        r = self.client.post(f"{self.url}/revision",
                             {"note": "BOH re-priced"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["status"], "DRAFT")
        self.assertEqual(D(str(r.data["value_submitted"])), D("20000"))
        self.assertEqual(D(str(r.data["snapshot"]["offer_value"])),
                         D("20000"))
        self.assertTrue(r.data["snapshot"]["bill_matches_offer"])

    def test_a_part_awarded_offer_is_not_split(self):
        self.out()
        self.award({"project_code": "R-FOH", "packages": [self.foh]})
        self.assertIn("awarded", tender_split.blocked(self.tender()))


class SharesTests(AwardBase):
    def test_a_part_award_takes_its_share_of_the_discount(self):
        """The discount and the provisional sums are the whole offer's: the
        BOQ that goes takes its share, so the rest does not go on carrying
        what has been given."""
        t = self.tender()
        t.discount_amount, t.discount_label = D("240"), "Goodwill"
        t.save()
        TenderProvisionalItem.objects.create(tender=t, label="Signage",
                                             amount=D("1200"))
        self.out("23760")            # the bill, 24,000, less the discount
        r = self.award({"project_code": "R-FOH", "packages": [self.foh]})
        a = TenderAward.objects.get()
        # FOH is 4,000 of 24,000 — a sixth
        self.assertEqual((a.discount_share, a.provisional_share),
                         (D("40.00"), D("200.00")))
        # awarded at the sum offered: its bills less its share of the discount
        self.assertEqual(a.value_awarded, D("3960.00"))
        self.assertEqual(a.project.contract_value, D("3960.00"))
        self.assertEqual(D(str(r.data["discount_amount"])), D("200.00"))
        self.assertEqual(D(str(r.data["provisional_items"][0]["amount"])),
                         D("1000.00"))
        s = r.data["snapshot"]
        # what is left on offer: 20,000 of bills less the 200 of discount
        self.assertEqual(D(str(s["offer_value"])), D("19800.00"))
        # 20,000 − 200 + 1,000 = 20,800, and 8% GST
        self.assertEqual(D(str(s["grand_total"])), D("22464.00"))

    def test_the_shares_are_put_back_when_the_last_of_it_is_awarded(self):
        """Closed, the tender is the record of the whole offer again."""
        t = self.tender()
        t.discount_amount = D("240")
        t.save()
        item = TenderProvisionalItem.objects.create(
            tender=t, label="Signage", amount=D("1200"))
        self.out("23760")
        self.award({"project_code": "R-FOH", "packages": [self.foh]})
        self.award({"project_code": "R-BOH", "packages": [self.boh]})
        self.assertEqual(self.tender().discount_amount, D("120.00"))
        r = self.award({"project_code": "R-MEP"})
        self.assertEqual(r.data["status"], "AWARDED")
        self.assertEqual(self.tender().discount_amount, D("240.00"))
        item.refresh_from_db()
        self.assertEqual(item.amount, D("1200.00"))
        # the three awards come to the sum offered, to the cent
        self.assertEqual(
            sum(a.value_awarded for a in TenderAward.objects.all()),
            D("23760.00"))
        s = r.data["snapshot"]
        self.assertEqual(D(str(s["offer_value"])), D("23760"))
        # 24,000 − 240 + 1,200, and 8% GST: the offer as it went out
        self.assertEqual(D(str(s["grand_total"])), D("26956.80"))

    def test_an_award_of_everything_shares_nothing_out(self):
        t = self.tender()
        t.discount_amount = D("240")
        t.save()
        self.out("23760")
        self.award({"project_code": "RESORT"})
        self.assertEqual(TenderAward.objects.get().value_awarded,
                         D("23760.00"))
        self.assertIsNone(TenderAward.objects.get().discount_share)
        self.assertEqual(self.tender().discount_amount, D("240"))


class DualCurrencyTests(GateMixin, Base):
    """An MVR offer priced in USD: the BOQ that is awarded becomes a
    rufiyaa bill; what is left on the tender is still priced in dollars."""

    def setUp(self):
        super().setUp()
        self.make_approvers("awd")
        r = self.client.patch(self.url, {"currency": "MVR", "usd_shown": True,
                                         "offer_rate": "20"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.foh, self.boh, self.mep = self.three()

    def test_the_awarded_boq_is_converted_and_the_rest_is_not(self):
        r = self.issue(self.t["id"], "480000")
        self.assertEqual(r.status_code, 200, r.data)
        r = self.client.post(f"{self.url}/awarded", {
            "project_code": "R-FOH", "packages": [self.foh]}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        p = Project.objects.get(code="R-FOH")
        self.assertEqual(p.contract_value, D("80000"))
        self.assertEqual(p.boq.currency, "MVR")
        self.assertEqual(p.boq.items.get(description="Blockwork").rate_supply,
                         D("600"))
        left = svc.boq_for(self.tender())
        self.assertEqual(left.items.get(
            description="Blockwork", package_id=self.boh).rate_supply,
            D("60"))
        self.assertEqual(D(str(r.data["snapshot"]["offer_value"])),
                         D("400000"))
        self.assertTrue(r.data["snapshot"]["bill_matches_offer"])


class ClaimsByBoqTests(AwardBase):
    """A contract of several BOQs is claimed and totalled BOQ by BOQ. Two
    BOQs each have a Bill No. 01, and by name alone they ran together."""

    def claim(self, project):
        Project.objects.filter(pk=project.pk).update(
            advance_payment_pct="0", retention_pct="0", output_gst_pct="0")
        r = self.client.post(f"/api/v1/projects/{project.id}/claims/create",
                             {}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        return ProgressClaim.objects.get(pk=r.data["claims"][-1]["id"])

    def test_each_line_and_bill_says_its_boq(self):
        self.out()
        self.award({"project_code": "RESORT"})
        c = self.claim(Project.objects.get(code="RESORT"))
        val = commercial.claim_valuation(c)
        self.assertEqual([ln["package"] for ln in val["lines"]],
                         ["FOH"] * 2 + ["BOH"] * 2 + ["MEP"] * 2)
        self.assertEqual(
            [(s["package"], s["section"]) for s in val["section_summary"]],
            [(b, s) for b in ("FOH", "BOH", "MEP")
             for s in (PRELIMS, WORKS)])
        self.assertEqual(
            [(g["package"], g["contract"]) for g in val["package_summary"]],
            [("FOH", D("4000")), ("BOH", D("8000")), ("MEP", D("12000"))])

    def test_the_valuation_prints_a_total_for_each_boq(self):
        self.out()
        self.award({"project_code": "RESORT"})
        c = self.claim(Project.objects.get(code="RESORT"))
        ctx = commercial.claim_pdf_context(c)
        secs = ctx["detail_sections"]
        self.assertEqual(len(secs), 6)
        self.assertEqual([s.get("package_head") for s in secs],
                         ["FOH", None, "BOH", None, "MEP", None])
        feet = [s["package_foot"]["contract"] for s in secs
                if s.get("package_foot")]
        self.assertEqual(feet, [D("4000"), D("8000"), D("12000")])
        self.assertEqual(ctx["detail_totals"]["contract"], D("24000"))

    def test_a_project_of_one_boq_is_claimed_as_any_other(self):
        self.out()
        self.award({"project_code": "R-FOH", "packages": [self.foh]})
        c = self.claim(Project.objects.get(code="R-FOH"))
        val = commercial.claim_valuation(c)
        self.assertEqual(val["package_summary"], [])
        self.assertEqual({ln["package"] for ln in val["lines"]}, {""})
        secs, _tot = commercial._valuation_detail(val["lines"])
        self.assertFalse(any(s.get("package_head") for s in secs))


class MoveBillTests(AwardBase):
    def first_id(self, package, name):
        d = self.client.get(f"{self.url}/boq?package={package}").data
        return next(b["first_id"] for b in d["bills"] if b["name"] == name)

    def test_a_bill_moves_to_another_boq_with_its_lines(self):
        r = self.client.post(
            f"{self.url}/boq/packages/{self.foh}",
            {"move_bill": self.first_id(self.foh, WORKS), "into": self.mep},
            format="json")
        self.assertEqual(r.status_code, 200, r.data)
        by = {p["name"]: p for p in r.data["packages"]}
        self.assertEqual((by["FOH"]["lines"], D(str(by["FOH"]["amount"]))),
                         (1, D("1000")))
        self.assertEqual((by["MEP"]["lines"], D(str(by["MEP"]["amount"]))),
                         (3, D("15000")))
        self.assertEqual(D(str(r.data["total"])), D("24000"))
        # the screen is still on the BOQ it was moved out of
        self.assertEqual([i["description"] for i in r.data["items"]
                          if not i["is_heading"]], ["Mobilisation"])
        t = self.tender()
        self.assertEqual(
            list(svc.boq_for(t).items.order_by("sort_order").values_list(
                "sort_order", flat=True)),
            list(range(svc.boq_for(t).items.count())))
        ev = AuditLog.objects.filter(event="BOQ_BILL_MOVED").get()
        self.assertEqual((ev.detail["from"], ev.detail["to"]),
                         ("FOH", "MEP"))

    def test_a_moved_bill_whose_number_is_taken_takes_the_next_one(self):
        """MEP has its own Bill No. 02 - Works: the one moved in must not
        run into it as one bill, nor stand beside it as a second No. 02."""
        self.client.post(
            f"{self.url}/boq/packages/{self.foh}",
            {"move_bill": self.first_id(self.foh, WORKS), "into": self.mep},
            format="json")
        d = self.client.get(f"{self.url}/boq?package={self.mep}").data
        self.assertEqual([(b["name"], b["lines"]) for b in d["bills"]],
                         [(PRELIMS, 1), (WORKS, 1),
                          ("Bill No. 03 - Works", 1)])
        ev = AuditLog.objects.filter(event="BOQ_BILL_MOVED").get()
        self.assertEqual((ev.detail["bill"], ev.detail["renamed"]),
                         (WORKS, "Bill No. 03 - Works"))

    def test_a_moved_bill_whose_number_is_free_keeps_it(self):
        t = self.tender()
        BoqItem.objects.filter(boq=svc.boq_for(t), package_id=self.foh,
                               section=WORKS).update(
            section="Bill No. 07 - Works")
        BoqItem.objects.filter(boq=svc.boq_for(t), package_id=self.foh,
                               is_heading=True, description=WORKS).update(
            description="Bill No. 07 - Works")
        self.client.post(
            f"{self.url}/boq/packages/{self.foh}",
            {"move_bill": self.first_id(self.foh, "Bill No. 07 - Works"),
             "into": self.mep}, format="json")
        d = self.client.get(f"{self.url}/boq?package={self.mep}").data
        self.assertEqual([b["name"] for b in d["bills"]],
                         [PRELIMS, WORKS, "Bill No. 07 - Works"])
        self.assertNotIn("renamed", AuditLog.objects.filter(
            event="BOQ_BILL_MOVED").get().detail)

    def test_it_must_say_where_and_name_a_bill_of_that_boq(self):
        url = f"{self.url}/boq/packages/{self.foh}"
        fid = self.first_id(self.foh, WORKS)
        r = self.client.post(url, {"move_bill": fid, "into": self.foh},
                             format="json")
        self.assertEqual(r.status_code, 400)
        r = self.client.post(url, {"move_bill": fid}, format="json")
        self.assertEqual(r.status_code, 400)
        other = self.first_id(self.boh, WORKS)
        r = self.client.post(url, {"move_bill": other, "into": self.mep},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(svc.boq_for(self.tender()).items.filter(
            package_id=self.foh, is_heading=False).count(), 2)


class OtherReadersTests(AwardBase):
    def test_the_split_can_be_one_offer_per_boq(self):
        plan = tender_split.plan(self.tender())
        self.assertEqual(plan["boqs"], [{"name": "FOH", "bills": [1, 2]},
                                        {"name": "BOH", "bills": [3, 4]},
                                        {"name": "MEP", "bills": [5, 6]}])
        made, msg = tender_split.split(self.tender(), {"offers": [
            {"title": f"Resort construction — {b['name']}",
             "bills": b["bills"]} for b in plan["boqs"]]}, self.qs)
        self.assertIsNone(msg)
        self.assertEqual([svc.boq_for(x).total for x in made],
                         [D("4000"), D("8000"), D("12000")])

    def test_the_bill_check_says_where_the_money_is_boq_by_boq(self):
        t = self.tender()
        money = bill_check.money_map(t)
        self.assertEqual([(b["name"], b["amount"]) for b in money["boqs"]],
                         [("FOH", "4000.00"), ("BOH", "8000.00"),
                          ("MEP", "12000.00")])
        self.assertEqual(money["top"][0]["boq"], "MEP")
        d = bill_check.payload(t, self.qs)
        text = bill_check.bill_text(t, bill_check.bill_items(t)[1])
        self.assertEqual(text.count("########## BOQ:"), 3)
        for f in d["flags"]:
            self.assertIsInstance(f["boqs"], list)

    def test_value_engineering_names_the_boqs(self):
        d = value_engineering.payload(self.tender(), self.qs)
        self.assertEqual(d["boqs"], ["FOH", "BOH", "MEP"])


class PermissionTests(AwardBase):
    def test_only_the_qs_team_records_an_award(self):
        self.out()
        pm = make_user("aw_fin", User.Role.FINANCE)
        self.client.force_authenticate(pm)
        r = self.award({"project_code": "R-FOH", "packages": [self.foh]})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Project.objects.exists())
