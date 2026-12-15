"""The tenders & offers register (owner 2026-09-08).

What it is for: the system held the awarded bills and no record of a single
submission. The rule that makes the record worth having is that a revision is
internal working until it is ISSUED — and an issued one is a submission that
stays on the record whatever is priced afterwards.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from .models import Document, Site, SitePmHistory, Tender, User
from .tests import make_user


class GateMixin:
    """Walking the approval chain, which every issued offer now goes through.

    A price does not leave the building on the QS's say-so: the Director
    reviews it, a signatory clears it, and only then may the QS submit it
    (owner 2026-09-09).
    """

    def make_approvers(self, prefix):
        self.director = make_user(f"{prefix}_dir", User.Role.DIRECTOR)
        self.sig = make_user(f"{prefix}_sig", User.Role.SIGNATORY)

    def clear(self, tid, value="500"):
        """Up to CLEARED, ready to submit."""
        self.client.force_authenticate(self.qs)
        r = self.client.post(f"/api/v1/tenders/{tid}/send-for-approval",
                             {"value": value}, format="json")
        assert r.status_code == 200, r.data
        self.client.force_authenticate(self.director)
        r = self.client.post(f"/api/v1/tenders/{tid}/approve", {},
                             format="json")
        assert r.status_code == 200, r.data
        self.client.force_authenticate(self.sig)
        r = self.client.post(f"/api/v1/tenders/{tid}/approve", {},
                             format="json")
        assert r.status_code == 200, r.data
        self.client.force_authenticate(self.qs)
        return r

    def approve_through(self, tid):
        """From PD_REVIEW to submitted, for an offer already sent up."""
        self.client.force_authenticate(self.director)
        self.client.post(f"/api/v1/tenders/{tid}/approve", {}, format="json")
        self.client.force_authenticate(self.sig)
        self.client.post(f"/api/v1/tenders/{tid}/approve", {}, format="json")
        self.client.force_authenticate(self.qs)
        return self.client.post(f"/api/v1/tenders/{tid}/issue", {},
                                format="json")

    def issue(self, tid, value="500"):
        """The whole road: priced, reviewed, cleared, submitted."""
        self.clear(tid, value)
        return self.client.post(f"/api/v1/tenders/{tid}/issue", {},
                                format="json")


class TenderRegisterTests(GateMixin, TestCase):
    def setUp(self):
        self.site = Site.objects.create(code="SJR", name="Soneva Jani",
                                        status=Site.Status.ACTIVE)
        self.other = Site.objects.create(code="VKR", name="Velaa",
                                         status=Site.Status.ACTIVE)
        self.qs = make_user("td_qs", User.Role.QS)
        self.director = make_user("td_dir", User.Role.DIRECTOR)
        self.sig = make_user("td_sig", User.Role.SIGNATORY)
        self.pm = make_user("td_pm", User.Role.PM, site=self.site)
        SitePmHistory.objects.create(site=self.site, pm_user=self.pm,
                                     from_date=date.today())
        self.other_pm = make_user("td_pm2", User.Role.PM, site=self.other)
        SitePmHistory.objects.create(site=self.other, pm_user=self.other_pm,
                                     from_date=date.today())
        self.sa = make_user("td_sa", User.Role.SITE_ADMIN, site=self.site)
        self.client = APIClient()
        self.client.force_authenticate(self.qs)

    def open_one(self, site=None, **extra):
        body = {"site_id": (site or self.site).id,
                "client_name": "Soneva Fushi Resort",
                "title": "Jetty extension — civil works",
                "enquiry_date": str(date.today()),
                "due_date": str(date.today() + timedelta(days=14))}
        body.update(extra)
        r = self.client.post("/api/v1/tenders", body, format="json")
        assert r.status_code == 201, r.data
        return r.data

    # ---- the reference, which is the point ----------------------------

    def test_the_system_issues_the_reference(self):
        """Nothing was issuing it, so every submission invented its own."""
        a, b = self.open_one(), self.open_one()
        self.assertEqual(a["ref"], "TDR-SJR-001")
        self.assertEqual(b["ref"], "TDR-SJR-002")
        self.assertEqual(self.open_one(site=self.other)["ref"],
                         "TDR-VKR-001")

    def test_a_tender_starts_priceable_at_r0(self):
        t = self.open_one()
        self.assertEqual(t["status"], "DRAFT")
        self.assertEqual(t["rev_label"], "R0")
        self.assertEqual(len(t["revisions"]), 1)
        self.assertFalse(t["revisions"][0]["issued"])

    def test_the_client_comes_from_the_site(self):
        """The site record already knows who it is — SFR and SSR are both
        Bunny Holdings (BVI) Limited (owner 2026-09-09)."""
        self.site.client_name = "Bunny Holdings (BVI) Limited"
        self.site.client_contact = "Attn: Projects"
        self.site.save(update_fields=["client_name", "client_contact"])
        r = self.client.post("/api/v1/tenders",
                             {"site_id": self.site.id, "title": "Jetty"},
                             format="json")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data["client_name"],
                         "Bunny Holdings (BVI) Limited")
        self.assertEqual(r.data["client_contact"], "Attn: Projects")

    def test_a_typed_client_still_wins(self):
        """The party inviting a tender is not always the one on the site."""
        self.site.client_name = "Bunny Holdings (BVI) Limited"
        self.site.save(update_fields=["client_name"])
        r = self.client.post("/api/v1/tenders",
                             {"site_id": self.site.id, "title": "Jetty",
                              "client_name": "Soneva Management Pvt Ltd"},
                             format="json")
        self.assertEqual(r.data["client_name"], "Soneva Management Pvt Ltd")

    def test_a_site_with_no_client_on_file_asks_for_one(self):
        r = self.client.post("/api/v1/tenders",
                             {"site_id": self.site.id, "title": "Jetty"},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("no client on file", r.data["detail"])

    def test_a_client_and_a_title_are_required(self):
        r = self.client.post("/api/v1/tenders",
                             {"site_id": self.site.id, "title": "x"},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("client", r.data["detail"].lower())

    # ---- working vs sending -------------------------------------------

    def test_the_register_shows_when_it_opened_and_how_it_stands(self):
        """'cant figure out when it was created, what the deadline is and
        days since created' (owner 2026-10-18)."""
        from django.utils import timezone

        from .models import Document
        t = self.open_one(due_date=str(date.today() + timedelta(days=5)))
        Document.objects.filter(ref=t["ref"]).update(
            created_at=timezone.now() - timedelta(days=12))
        row = next(r for r in self.client.get("/api/v1/tenders").data
                   if r["id"] == t["id"])
        self.assertEqual(row["opened_on"], date.today() - timedelta(days=12))
        self.assertEqual(row["age_days"], 12)
        self.assertEqual(row["due_in_days"], 5)
        self.assertIsNone(row["waiting_days"])
        # past the deadline while still pricing reads negative
        late = self.open_one(due_date=str(date.today() - timedelta(days=3)))
        row = next(r for r in self.client.get("/api/v1/tenders").data
                   if r["id"] == late["id"])
        self.assertEqual(row["due_in_days"], -3)
        # once submitted the countdown stops; lateness and the wait show
        self.issue(late["id"], "100")
        row = next(r for r in self.client.get("/api/v1/tenders").data
                   if r["id"] == late["id"])
        self.assertIsNone(row["due_in_days"])
        self.assertEqual(row["submitted_late_days"], 3)
        self.assertEqual(row["waiting_days"], 0)

    def test_issuing_a_revision_is_the_submission(self):
        t = self.open_one()
        r = self.issue(t["id"], "125000.00")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["status"], "ISSUED")
        self.assertEqual(str(r.data["value_submitted"]), "125000.00")
        self.assertTrue(r.data["revisions"][0]["issued"])

    def test_an_issued_revision_cannot_be_issued_twice(self):
        t = self.open_one()
        self.issue(t["id"], "100")
        again = self.client.post(f"/api/v1/tenders/{t['id']}/issue", {},
                                 format="json")
        self.assertEqual(again.status_code, 400)
        self.assertIn("already gone to the client",
                      again.data["detail"])

    def test_a_further_price_is_a_further_revision(self):
        t = self.open_one()
        self.issue(t["id"], "100000")
        r = self.client.post(f"/api/v1/tenders/{t['id']}/revision",
                             {"note": "Client cut the scope"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["rev_label"], "R1")
        self.assertEqual(r.data["status"], "DRAFT")   # working again
        # ...and the first submission is untouched on the record.
        r0 = next(x for x in r.data["revisions"] if x["rev_label"] == "R0")
        self.assertTrue(r0["issued"])
        self.assertEqual(r0["value"], "100000.00")
        self.assertEqual(str(r.data["value_submitted"]), "100000.00")

    def test_you_cannot_open_a_revision_on_top_of_unissued_work(self):
        t = self.open_one()
        r = self.client.post(f"/api/v1/tenders/{t['id']}/revision", {},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("not been issued", r.data["detail"])

    def test_a_client_format_offer_needs_their_bill_attached(self):
        """Their file IS the submission — issuing without it would record a
        submission the system cannot produce."""
        t = self.open_one(submit_our_format=False)
        r = self.client.post(f"/api/v1/tenders/{t['id']}/send-for-approval",
                             {"value": "90000"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("upload that file", r.data["detail"].lower())

    def test_a_value_is_required_before_it_goes_up(self):
        """The Director and the signatory are approving a NUMBER."""
        t = self.open_one()
        r = self.client.post(f"/api/v1/tenders/{t['id']}/send-for-approval",
                             {}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("value", r.data["detail"].lower())

    def test_a_priced_bill_must_carry_its_cost_before_it_goes_up(self):
        """The Director and the signatory approve a markup, not just a
        number (owner 2026-09-17). A bill priced with no cost worked on any
        line is sent back; a tender with no bill in the system is not
        gated (a client-format offer priced outside it)."""
        t = self.open_one()
        self.client.post(f"/api/v1/tenders/{t['id']}/boq/items",
                         {"rows": [{"description": "Piling", "unit": "m",
                                    "qty": "100", "rate_combined": "500"}]},
                         format="json")
        r = self.client.post(f"/api/v1/tenders/{t['id']}/send-for-approval",
                             {"value": "50000"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("cost", r.data["detail"].lower())

    def test_a_bill_priced_outside_planet_is_costed_from_a_markup(self):
        """State the markup and each uncosted line's cost is worked back from
        its rate; the rates stay, costed lines stay, the basis says so
        (owner 2026-10-27, TDR-SLP-001)."""
        from .models import BoqItem
        t = self.open_one()
        self.client.post(f"/api/v1/tenders/{t['id']}/boq/items",
                         {"rows": [
                             {"section": "Bill 1", "is_heading": True},
                             {"description": "Piling", "unit": "m",
                              "qty": "100", "rate_combined": "600"},
                             {"description": "Deck", "unit": "m2", "qty": "10",
                              "rate_supply": "120", "rate_install": "115"},
                             {"description": "Kept", "unit": "no", "qty": "1",
                              "unit_cost": "50", "rate_combined": "90"}]},
                         format="json")
        url = f"/api/v1/tenders/{t['id']}/back-cost"
        self.assertEqual(self.client.post(url, {"markup_percent": ""},
                                          format="json").status_code, 400)
        r = self.client.post(url, {"markup_percent": "20",
                                   "labour_markup_percent": "15"},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        got = {i.description: i for i in BoqItem.objects.filter(
            boq__tender_id=t["id"]) if not i.is_heading}
        self.assertEqual(str(got["Piling"].unit_cost), "500.000")
        self.assertEqual(str(got["Deck"].unit_cost), "100.000")
        self.assertEqual(str(got["Deck"].labour_cost), "100.000")
        self.assertEqual(str(got["Kept"].unit_cost), "50.000")     # untouched
        self.assertEqual(str(got["Piling"].rate_total), "600.000")  # rate stays
        self.assertIn("worked back from the rates at 20% markup (labour 15%) "
                      "on 2 lines", r.data["cost_note"])
        # every line now costed, so it can go up
        r = self.client.post(f"/api/v1/tenders/{t['id']}/send-for-approval",
                             {"value": "62440"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)

    def test_the_snapshot_puts_the_markup_in_front_of_the_approvers(self):
        t = self.open_one()
        r = self.client.post(f"/api/v1/tenders/{t['id']}/boq/items",
                             {"rows": [
                                 {"section": "Bill 1", "is_heading": True},
                                 {"description": "Piling", "unit": "m",
                                  "qty": "100", "unit_cost": "400",
                                  "markup_percent": "25",
                                  "rate_combined": "500"},
                                 {"description": "Deck", "unit": "m2",
                                  "qty": "200", "unit_cost": "300",
                                  "rate_combined": "375"}]},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(str(r.data["estimated_cost"]), "100000.000")
        self.assertEqual((r.data["priced_lines"], r.data["costed_lines"]),
                         (2, 2))
        self.client.patch(f"/api/v1/tenders/{t['id']}", {
            "cost_note": "Rates from PO-120", "duration_days": 45,
            "discount_amount": "5000"}, format="json")
        # the value sent up is the sum after the discount: the bill at its
        # full total, with a discount on the terms, is sent back
        r = self.client.post(f"/api/v1/tenders/{t['id']}/send-for-approval",
                             {"value": "125000"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("120,000.00", r.data["detail"])
        r = self.client.post(f"/api/v1/tenders/{t['id']}/send-for-approval",
                             {"value": "120000"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        s = r.data["snapshot"]
        self.assertEqual(str(s["offer_value"]), "120000.00")
        self.assertEqual(str(s["bill_total"]), "125000.000")
        self.assertTrue(s["bill_matches_offer"])
        self.assertEqual(str(s["estimated_cost"]), "100000.000")
        # the markup is what is left after the discount
        self.assertEqual(str(s["markup"]), "20000.000")
        self.assertEqual(str(s["markup_percent"]), "20.0")
        self.assertEqual(str(s["margin_percent"]), "16.7")
        self.assertEqual(str(s["discount"]), "5000.00")
        self.assertEqual(str(s["grand_total"]), "129600.00")  # 8% GST
        self.assertEqual(s["duration_days"], 45)
        self.assertEqual(s["cost_note"], "Rates from PO-120")
        # what the Director sees is what the QS sent
        self.client.force_authenticate(self.director)
        got = self.client.get(f"/api/v1/tenders/{t['id']}").data["snapshot"]
        self.assertEqual(str(got["markup_percent"]), "20.0")
        self.assertEqual(got["costed_lines"], 2)

    # ---- the approval gate ----------------------------------------------

    def test_a_price_walks_the_chain_before_it_leaves_the_building(self):
        """QS prices, Director reviews, signatory clears, QS submits."""
        t = self.open_one()
        r = self.client.post(f"/api/v1/tenders/{t['id']}/send-for-approval",
                             {"value": "125000"}, format="json")
        self.assertEqual(r.data["status"], "PD_REVIEW")
        self.client.force_authenticate(self.director)
        r = self.client.post(f"/api/v1/tenders/{t['id']}/approve", {},
                             format="json")
        self.assertEqual(r.data["status"], "SIGNATORY_REVIEW")
        self.client.force_authenticate(self.sig)
        r = self.client.post(f"/api/v1/tenders/{t['id']}/approve", {},
                             format="json")
        self.assertEqual(r.data["status"], "CLEARED")
        self.client.force_authenticate(self.qs)
        r = self.client.post(f"/api/v1/tenders/{t['id']}/issue", {},
                             format="json")
        self.assertEqual(r.data["status"], "ISSUED")

    def test_the_qs_cannot_submit_an_unapproved_price(self):
        t = self.open_one()
        r = self.client.post(f"/api/v1/tenders/{t['id']}/issue", {},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Send the offer for approval first", r.data["detail"])

    def test_the_signatory_cannot_clear_before_the_director_has_looked(self):
        t = self.open_one()
        self.client.post(f"/api/v1/tenders/{t['id']}/send-for-approval",
                         {"value": "1000"}, format="json")
        self.client.force_authenticate(self.sig)
        r = self.client.post(f"/api/v1/tenders/{t['id']}/approve", {},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Director", r.data["detail"])

    def test_the_qs_cannot_approve_their_own_price(self):
        t = self.open_one()
        self.client.post(f"/api/v1/tenders/{t['id']}/send-for-approval",
                         {"value": "1000"}, format="json")
        r = self.client.post(f"/api/v1/tenders/{t['id']}/approve", {},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Director", r.data["detail"])

    def test_an_approver_sends_it_back_with_a_reason(self):
        t = self.open_one()
        self.client.post(f"/api/v1/tenders/{t['id']}/send-for-approval",
                         {"value": "1000"}, format="json")
        self.client.force_authenticate(self.director)
        bare = self.client.post(f"/api/v1/tenders/{t['id']}/return", {},
                                format="json")
        self.assertEqual(bare.status_code, 400)
        r = self.client.post(f"/api/v1/tenders/{t['id']}/return",
                             {"comment": "Rates look light on piling"},
                             format="json")
        self.assertEqual(r.data["status"], "DRAFT")

    def test_a_further_revision_walks_the_chain_again(self):
        """The gate is on the PRICE, so a new one is a new decision."""
        t = self.open_one()
        self.issue(t["id"], "100000")
        self.client.post(f"/api/v1/tenders/{t['id']}/revision",
                         {"note": "Scope cut"}, format="json")
        blocked = self.client.post(f"/api/v1/tenders/{t['id']}/issue", {},
                                   format="json")
        self.assertEqual(blocked.status_code, 400)
        self.assertIn("Send the offer for approval first",
                      blocked.data["detail"])
        r = self.issue(t["id"], "88000")
        self.assertEqual(r.data["status"], "ISSUED")
        self.assertEqual(str(r.data["value_submitted"]), "88000.00")

    def test_the_approvers_see_it_in_their_queue(self):
        t = self.open_one()
        self.client.post(f"/api/v1/tenders/{t['id']}/send-for-approval",
                         {"value": "1000"}, format="json")
        self.client.force_authenticate(self.director)
        titles = [g["title"] for g in
                  self.client.get("/api/v1/approvals/pending").data["groups"]]
        self.assertIn("To review — tender prices", titles)
        self.client.force_authenticate(self.sig)
        self.client.force_authenticate(self.director)
        self.client.post(f"/api/v1/tenders/{t['id']}/approve", {},
                         format="json")
        self.client.force_authenticate(self.sig)
        titles = [g["title"] for g in
                  self.client.get("/api/v1/approvals/pending").data["groups"]]
        self.assertIn("To clear — tender prices", titles)

    # ---- how it ends ---------------------------------------------------

    def test_an_award_is_recorded_with_their_reference(self):
        t = self.open_one()
        self.issue(t["id"], "125000")
        r = self.client.post(f"/api/v1/tenders/{t['id']}/awarded",
                             {"outcome_ref": "LOA/2026/014",
                              "value_awarded": "119500",
                              "project_code": "JETTY X"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["status"], "AWARDED")
        self.assertEqual(r.data["outcome_ref"], "LOA/2026/014")
        self.assertEqual(str(r.data["value_awarded"]), "119500.00")

    def test_the_award_moves_a_tendering_site_to_awarded(self):
        """The site was opened to tender for this; the client's award is what
        moves it on (owner 2026-09-15). A site already running stays put."""
        from .models import AuditLog
        self.site.status = Site.Status.TENDERING
        self.site.save(update_fields=["status"])
        t = self.open_one()
        self.issue(t["id"], "125000")
        r = self.client.post(f"/api/v1/tenders/{t['id']}/awarded",
                             {"outcome_ref": "LOA/2026/015",
                              "project_code": "JETTY Y"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.site.refresh_from_db()
        self.assertEqual(self.site.status, "AWARDED")
        self.assertIsNotNone(self.site.award_date)
        self.assertTrue(AuditLog.objects.filter(
            entity="site", entity_id=self.site.id, to_state="AWARDED").exists())
        # a second enquiry on the same, now-awarded site leaves it alone
        self.site.status = Site.Status.ACTIVE
        self.site.save(update_fields=["status"])
        t2 = self.open_one()
        self.issue(t2["id"], "5000")
        self.client.post(f"/api/v1/tenders/{t2['id']}/awarded",
                         {"project_code": "JETTY Z"}, format="json")
        self.site.refresh_from_db()
        self.assertEqual(self.site.status, "ACTIVE")

    def test_a_loss_records_the_reason_and_who_won(self):
        t = self.open_one()
        self.issue(t["id"], "125000")
        r = self.client.post(f"/api/v1/tenders/{t['id']}/lost",
                             {"lost_reason": "Price", "lost_to": "Rasheed Co"},
                             format="json")
        self.assertEqual(r.data["status"], "LOST")
        self.assertEqual(r.data["lost_to"], "Rasheed Co")

    def test_an_award_cannot_be_recorded_before_anything_was_sent(self):
        t = self.open_one()
        r = self.client.post(f"/api/v1/tenders/{t['id']}/awarded", {},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Issue the offer", r.data["detail"])

    def test_a_withdrawal_needs_no_submission(self):
        t = self.open_one()
        r = self.client.post(f"/api/v1/tenders/{t['id']}/withdrawn",
                         {"lost_reason": "client cancelled the job"},
                             format="json")
        self.assertEqual(r.data["status"], "WITHDRAWN")

    def test_a_decided_tender_is_closed_to_edits(self):
        t = self.open_one()
        self.client.post(f"/api/v1/tenders/{t['id']}/withdrawn",
                         {"lost_reason": "client cancelled the job"},
                         format="json")
        r = self.client.patch(f"/api/v1/tenders/{t['id']}",
                              {"title": "changed"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("closed", r.data["detail"])

    # ---- who sees it ----------------------------------------------------

    def test_the_signatory_reads_it_and_writes_nothing(self):
        self.open_one()
        self.client.force_authenticate(self.sig)
        self.assertEqual(self.client.get("/api/v1/tenders").status_code, 200)
        r = self.client.post("/api/v1/tenders",
                             {"site_id": self.site.id, "client_name": "X",
                              "title": "Y"}, format="json")
        self.assertEqual(r.status_code, 403)

    def test_a_pm_sees_only_their_own_sites_tenders(self):
        """A tender carries a price we have not won; another resort's PM has
        no business reading it."""
        mine = self.open_one()
        theirs = self.open_one(site=self.other)
        self.client.force_authenticate(self.pm)
        refs = [row["ref"] for row in self.client.get("/api/v1/tenders").data]
        self.assertIn(mine["ref"], refs)
        self.assertNotIn(theirs["ref"], refs)
        self.assertEqual(self.client.get(
            f"/api/v1/tenders/{theirs['id']}").status_code, 404)

    def test_a_site_admin_sees_none_of_it(self):
        self.open_one()
        self.client.force_authenticate(self.sa)
        self.assertEqual(self.client.get("/api/v1/tenders").status_code, 403)

    def test_a_pm_cannot_price_or_issue(self):
        """Called directly, not through the chain helper — that helper
        authenticates as the QS, so routing this through it would have
        stopped testing a PM at all."""
        t = self.open_one()
        self.client.force_authenticate(self.pm)
        for action, body in (("send-for-approval", {"value": "1"}),
                             ("issue", {}), ("revision", {})):
            r = self.client.post(f"/api/v1/tenders/{t['id']}/{action}", body,
                                 format="json")
            self.assertEqual(r.status_code, 403, action)

    def test_the_director_runs_it_too(self):
        t = self.open_one()
        self.client.force_authenticate(self.director)
        r = self.issue(t["id"], "5000")
        self.assertEqual(r.status_code, 200, r.data)

    def test_the_document_underneath_is_a_real_tdr(self):
        t = self.open_one()
        doc = Document.objects.get(ref=t["ref"])
        self.assertEqual(doc.doc_type, "TDR")
        self.assertEqual(Tender.objects.get(pk=t["id"]).document_id, doc.id)


class TenderBoqTests(GateMixin, TestCase):
    """The offer's priced bill, and what an award does with it.

    A BOQ belongs to a project or to a tender, never both and never neither.
    Winning hands it over rather than copying it, so there is never a second
    priced bill to disagree with the first (owner 2026-09-08).
    """

    def setUp(self):
        self.site = Site.objects.create(code="SJR", name="Soneva Jani",
                                        status=Site.Status.ACTIVE)
        self.qs = make_user("tb_qs", User.Role.QS)
        self.make_approvers("tb")
        self.client = APIClient()
        self.client.force_authenticate(self.qs)
        self.t = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Soneva",
            "title": "Jetty extension"}, format="json").data

    def _price(self, amount="50000"):
        return self.client.post(f"/api/v1/tenders/{self.t['id']}/boq/items",
                                {"rows": [{"description": "Piling",
                                           "unit": "m", "qty": "100",
                                           "unit_cost": "1", "rate_combined": "500"}]},
                                format="json")

    def test_a_tender_can_hold_a_priced_bill(self):
        r = self._price()
        self.assertEqual(r.status_code, 200, r.data)
        self.assertTrue(r.data["exists"])
        self.assertEqual(float(r.data["total"]), 50000.0)

    def test_the_bill_belongs_to_the_tender_and_no_project(self):
        from .models import Boq
        self._price()
        boq = Boq.objects.get(tender_id=self.t["id"])
        self.assertIsNone(boq.project_id)

    def test_winning_hands_the_bill_to_the_new_project(self):
        from .models import Boq, Project
        self._price()
        self.issue(self.t["id"], "50000")
        r = self.client.post(f"/api/v1/tenders/{self.t['id']}/awarded",
                             {"outcome_ref": "LOA/9", "value_awarded": "48000",
                              "project_code": "SOUT JT"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["awarded_project"], "SOUT JT")
        p = Project.objects.get(site=self.site, code="SOUT JT")
        self.assertEqual(str(p.contract_value), "48000.00")
        self.assertEqual(p.loa_ref, "LOA/9")
        # The SAME bill, moved — not a copy.
        self.assertEqual(Boq.objects.count(), 1)
        boq = Boq.objects.get()
        self.assertEqual(boq.project_id, p.id)
        self.assertIsNone(boq.tender_id)
        self.assertEqual(float(boq.total), 50000.0)

    def test_an_award_needs_a_project_code(self):
        self._price()
        self.issue(self.t["id"], "50000")
        r = self.client.post(f"/api/v1/tenders/{self.t['id']}/awarded", {},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("code", r.data["detail"].lower())

    def test_a_code_already_used_on_that_site_is_refused(self):
        from .models import Project
        Project.objects.create(site=self.site, code="SOUT JT", title="x",
                               status="ACTIVE")
        self.issue(self.t["id"], "1")
        r = self.client.post(f"/api/v1/tenders/{self.t['id']}/awarded",
                             {"project_code": "SOUT JT"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("already has a project", r.data["detail"])

    def test_a_lost_tender_keeps_its_bill(self):
        """It is how the next enquiry from the same client gets priced."""
        from .models import Boq
        self._price()
        self.issue(self.t["id"], "50000")
        self.client.post(f"/api/v1/tenders/{self.t['id']}/lost",
                         {"lost_reason": "Price"}, format="json")
        boq = Boq.objects.get(tender_id=self.t["id"])
        self.assertEqual(float(boq.total), 50000.0)

    def test_a_closed_tenders_bill_cannot_be_changed(self):
        self._price()
        self.client.post(f"/api/v1/tenders/{self.t['id']}/withdrawn",
                         {"lost_reason": "client cancelled the job"},
                         format="json")
        r = self._price()
        self.assertEqual(r.status_code, 400)
        self.assertIn("closed", r.data["detail"])

    def test_a_bill_cannot_have_two_owners_or_none(self):
        from django.db import IntegrityError, transaction
        from .models import Boq, Project, Tender
        self._price()
        boq = Boq.objects.get()
        p = Project.objects.create(site=self.site, code="P1", title="x",
                                   status="ACTIVE")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                boq.project = p
                boq.save()          # tender still set — two owners
        boq.refresh_from_db()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Boq.objects.create(project=None, tender=None)
        self.assertEqual(Tender.objects.count(), 1)


class TenderProcessTests(GateMixin, TestCase):
    """The process as it is actually run: assigned, visited, queried, priced.

    The query is a TQ, not an RFI — that name is taken twice over in this app
    (contract-stage request for information, and inspection request). A TQ
    carries several numbered questions on one sheet and the client answers
    them one at a time (owner 2026-09-09).
    """

    def setUp(self):
        self.site = Site.objects.create(code="SJR", name="Soneva Jani",
                                        status=Site.Status.ACTIVE)
        self.qs = make_user("tp_qs", User.Role.QS)
        self.make_approvers("tp")
        self.qs2 = make_user("tp_qs2", User.Role.QS)
        self.pm = make_user("tp_pm", User.Role.PM, site=self.site)
        SitePmHistory.objects.create(site=self.site, pm_user=self.pm,
                                     from_date=date.today())
        self.client = APIClient()
        self.client.force_authenticate(self.qs)
        self.t = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Soneva",
            "title": "Jetty extension"}, format="json").data

    def act(self, action, body=None):
        return self.client.post(f"/api/v1/tenders/{self.t['id']}/{action}",
                                body or {}, format="json")


    # ---- whose job it is -------------------------------------------------

    def test_a_tender_is_carried_by_someone(self):
        r = self.act("assign", {"user_id": self.qs2.id})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["assigned_to"], self.qs2.full_name)
        self.assertEqual(self.act("assign", {"user_id": None})
                         .data["assigned_to"], None)

    def test_the_assignee_list_is_not_the_staff_register(self):
        r = self.client.get("/api/v1/tenders/assignees")
        self.assertEqual(r.status_code, 200)
        roles = {p["role"] for p in r.data}
        self.assertTrue(roles <= {"QS", "DIRECTOR", "ADMIN"}, roles)
        self.client.force_authenticate(self.pm)
        self.assertEqual(self.client.get("/api/v1/tenders/assignees")
                         .status_code, 403)

    # ---- the visit -------------------------------------------------------

    def test_a_visit_is_scheduled_then_written_up(self):
        r = self.act("event", {"kind": "VISIT",
                               "scheduled_on": str(date.today()),
                               "attendees": "Shahiq, Malith",
                               "location": "North jetty"})
        self.assertEqual(r.status_code, 200, r.data)
        e = r.data["events"][0]
        self.assertEqual(e["kind"], "VISIT")
        self.assertFalse(e["held"])
        self.assertEqual(e["location"], "North jetty")

        r = self.act("event-record", {"event_id": e["id"],
                                      "held_on": str(date.today()),
                                      "notes": "No barge access at low tide"})
        held = r.data["events"][0]
        self.assertTrue(held["held"])
        self.assertIn("low tide", held["notes"])

    def test_a_meeting_records_who_was_in_the_room(self):
        """A tender meeting is worth little as a record without the client's
        side of the table (owner 2026-09-09)."""
        e = self.act("event", {"kind": "MEETING",
                               "scheduled_on": str(date.today()),
                               "attendees": "Shahiq"}).data["events"][0]
        r = self.act("event-record",
                     {"event_id": e["id"], "held_on": str(date.today()),
                      "client_attendees": "Ms Fathimath, Projects",
                      "notes": "Client to confirm the crane"})
        got = r.data["events"][0]
        self.assertEqual(got["kind"], "MEETING")
        self.assertEqual(got["client_attendees"], "Ms Fathimath, Projects")
        self.assertIn("crane", got["notes"])

    def test_an_event_needs_a_date(self):
        self.assertEqual(self.act("event", {"kind": "VISIT"}).status_code,
                         400)

    def test_a_visit_carries_photos(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        e = self.act("event", {"scheduled_on": str(date.today())}
                     ).data["events"][0]
        self.act("event-record", {"event_id": e["id"],
                                  "held_on": str(date.today())})
        r = self.client.post(
            f"/api/v1/tenders/{self.t['id']}/events/{e['id']}/photo",
            {"file": SimpleUploadedFile("wall.jpg", b"\xff\xd8jpeg",
                                        content_type="image/jpeg")},
            format="multipart")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(len(r.data["events"][0]["photos"]), 1)

    def test_one_that_did_not_happen_can_go_but_a_record_stays(self):
        e = self.act("event", {"scheduled_on": str(date.today())}
                     ).data["events"][0]
        self.assertEqual(self.act("event-cancel", {"event_id": e["id"]})
                         .data["events"], [])
        e2 = self.act("event", {"scheduled_on": str(date.today())}
                      ).data["events"][0]
        self.act("event-record", {"event_id": e2["id"],
                                  "notes": "Held and noted"})
        r = self.act("event-cancel", {"event_id": e2["id"]})
        self.assertEqual(r.status_code, 400)
        self.assertIn("record stays", r.data["detail"])

    # ---- the query sheet -------------------------------------------------

    def test_a_query_carries_several_questions_under_one_reference(self):
        q = self.act("query", {"subject": "Piling"}).data["queries"][0]
        self.assertEqual(q["ref"], "TDR-SJR-001-TQ01")
        self.act("query-question", {"query_id": q["id"],
                                    "question": "Is the crane ours?",
                                    "reference": "Dwg C-101"})
        r = self.act("query-question", {"query_id": q["id"],
                                        "question": "Who pays the ferry?"})
        items = r.data["queries"][0]["items"]
        self.assertEqual([i["number"] for i in items], [1, 2])
        self.assertEqual(items[0]["reference"], "Dwg C-101")

    def test_a_query_needs_a_question_before_it_is_issued(self):
        q = self.act("query", {}).data["queries"][0]
        r = self.act("query-issue", {"query_id": q["id"]})
        self.assertEqual(r.status_code, 400)
        self.assertIn("at least one question", r.data["detail"])

    def test_an_issued_query_is_closed_to_further_questions(self):
        """It is what the client holds; anything further is a new sheet."""
        q = self.act("query", {}).data["queries"][0]
        self.act("query-question", {"query_id": q["id"], "question": "A?"})
        self.act("query-issue", {"query_id": q["id"]})
        r = self.act("query-question", {"query_id": q["id"], "question": "B?"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("is with the client", r.data["detail"])

    def test_answers_land_per_question_not_per_sheet(self):
        """A client commonly answers three of five, and a sheet marked simply
        'answered' would hide that."""
        q = self.act("query", {}).data["queries"][0]
        self.act("query-question", {"query_id": q["id"], "question": "A?"})
        self.act("query-question", {"query_id": q["id"], "question": "B?"})
        q = self.act("query-issue", {"query_id": q["id"]}).data["queries"][0]
        first = q["items"][0]["id"]
        r = self.act("query-answer", {"query_id": q["id"], "item_id": first,
                                      "answer": "Client provides the crane",
                                      "client_ref": "SJ/TQ/014"})
        got = r.data["queries"][0]
        self.assertEqual(got["answered"], 1)
        self.assertEqual(len(got["items"]), 2)
        self.assertTrue(got["items"][0]["is_answered"])
        self.assertFalse(got["items"][1]["is_answered"])
        self.assertEqual(got["client_ref"], "SJ/TQ/014")

    def test_query_sheets_are_numbered_within_the_tender(self):
        self.act("query", {})
        r = self.act("query", {})
        self.assertEqual([q["ref"] for q in r.data["queries"]],
                         ["TDR-SJR-001-TQ01", "TDR-SJR-001-TQ02"])

    def test_the_query_sheet_renders_in_our_format(self):
        from django.template.loader import render_to_string

        from . import tenders as svc
        from .models import TenderQuery
        q = self.act("query", {"subject": "Piling"}).data["queries"][0]
        self.act("query-question", {"query_id": q["id"],
                                    "question": "Is the crane ours?"})
        html = render_to_string(
            "pdf/tender_query.html",
            svc.query_context(TenderQuery.objects.get(pk=q["id"])))
        self.assertIn("TDR-SJR-001-TQ01", html)
        self.assertIn("Is the crane ours?", html)
        self.assertIn("Tender Query", html)

    def test_a_pm_reads_the_queries_but_raises_none(self):
        self.act("query", {"subject": "Piling"})
        self.client.force_authenticate(self.pm)
        got = self.client.get(f"/api/v1/tenders/{self.t['id']}").data
        self.assertEqual(len(got["queries"]), 1)
        self.assertEqual(self.act("query", {}).status_code, 403)

    # ---- the pack --------------------------------------------------------

    def test_the_pack_says_when_the_offer_and_the_bill_disagree(self):
        from . import tenders as svc
        from .models import Tender
        self.client.post(f"/api/v1/tenders/{self.t['id']}/boq/items",
                         {"rows": [{"description": "Excavate", "unit": "m3",
                                    "qty": "100", "unit_cost": "1", "rate_combined": "5"}]},
                         format="json")
        self.issue(self.t["id"], "900")
        ctx = svc.submission_context(Tender.objects.get(pk=self.t["id"]))
        self.assertTrue(ctx["diverges"])
        self.assertEqual(float(ctx["offered"]), 900.0)
        self.assertEqual(float(ctx["bill_total"]), 500.0)

    def test_the_money_stack_follows_the_workbook(self):
        """Sub total, provisional sum, GST, grand total — built on the value
        offered, which is what the client was told (owner 2026-09-09)."""
        from decimal import Decimal

        from . import tenders as svc
        from .models import Tender
        from .models import TenderProvisionalItem
        t = Tender.objects.get(pk=self.t["id"])
        t.value_submitted = Decimal("856898.17")
        t.gst_percent = Decimal("8")
        t.save()
        TenderProvisionalItem.objects.create(
            tender=t, label="Landscaping", amount=Decimal("100000"))
        st = svc.money_stack(t, Decimal("856898.17"))
        self.assertEqual(st["net"], Decimal("956898.17"))
        self.assertEqual(st["gst"], Decimal("76551.85"))
        self.assertEqual(st["grand_total"], Decimal("1033450.02"))

    def test_the_summary_lists_the_bills_in_order(self):
        from . import tenders as svc
        from .models import Tender
        self.client.post(f"/api/v1/tenders/{self.t['id']}/boq/items",
                         {"rows": [
                             {"description": "Preliminaries"},
                             {"description": "Site setup", "unit": "item",
                              "qty": "1", "unit_cost": "1", "rate_combined": "1000"},
                             {"description": "Structural works"},
                             {"description": "Concrete", "unit": "m3",
                              "qty": "10", "unit_cost": "1", "rate_combined": "200"},
                         ]}, format="json")
        ctx = svc.submission_context(Tender.objects.get(pk=self.t["id"]))
        self.assertEqual([(b["no"], b["name"], float(b["amount"]))
                          for b in ctx["bills"]],
                         [(1, "Preliminaries", 1000.0),
                          (2, "Structural works", 2000.0)])

    def test_trade_headings_inside_a_bill_do_not_split_it(self):
        """A real bill is a sheet of trades. The summary is one row per bill,
        so the bill each priced line names is what groups it — not every
        heading above it, which would list forty trades as forty bills."""
        from . import tenders as svc
        from .models import Tender
        self.client.post(f"/api/v1/tenders/{self.t['id']}/boq/items",
                         {"rows": [
                             {"description": "BILL NO. 1"},
                             {"description": "PRELIMINARIES"},
                             {"section": "Preliminaries",
                              "description": "Site setup", "unit": "item",
                              "qty": "1", "unit_cost": "1", "rate_combined": "1000"},
                             {"description": "SERVICES AND FACILITIES"},
                             {"section": "Preliminaries",
                              "description": "Water", "unit": "item",
                              "qty": "1", "unit_cost": "1", "rate_combined": "500"},
                             {"description": "BILL NO. 2"},
                             {"section": "Mechanical Works",
                              "description": "Pumps", "unit": "no",
                              "qty": "2", "unit_cost": "1", "rate_combined": "250"},
                         ]}, format="json")
        ctx = svc.submission_context(Tender.objects.get(pk=self.t["id"]))
        self.assertEqual([(b["no"], b["name"], b["lines"], float(b["amount"]))
                          for b in ctx["bills"]],
                         [(1, "Preliminaries", 2, 1500.0),
                          (2, "Mechanical Works", 1, 500.0)])

    def test_the_bill_on_screen_carries_the_same_summary(self):
        """The summary above the lines is the offer's summary page: the same
        bills, in the same order, adding up to the bill's total — and each
        says where it starts, so the screen can take the reader there."""
        from . import tenders as svc
        from .models import Tender
        r = self.client.post(f"/api/v1/tenders/{self.t['id']}/boq/items",
                             {"rows": [
                                 {"description": "BILL NO. 1"},
                                 {"description": "PRELIMINARIES"},
                                 {"section": "Preliminaries",
                                  "description": "Site setup", "unit": "item",
                                  "qty": "1", "unit_cost": "1",
                                  "rate_combined": "1000"},
                                 {"description": "SERVICES AND FACILITIES"},
                                 {"section": "Preliminaries",
                                  "description": "Water", "unit": "item",
                                  "qty": "1", "unit_cost": "1",
                                  "rate_combined": "500"},
                                 {"description": "BILL NO. 2"},
                                 {"section": "Mechanical Works",
                                  "description": "Pumps", "unit": "no",
                                  "qty": "2", "unit_cost": "1",
                                  "rate_combined": "250"},
                             ]}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        boq = self.client.get(f"/api/v1/tenders/{self.t['id']}/boq").data
        self.assertEqual([(b["no"], b["name"], b["lines"], float(b["amount"]))
                          for b in boq["bills"]],
                         [(1, "Preliminaries", 2, 1500.0),
                          (2, "Mechanical Works", 1, 500.0)])
        self.assertEqual(sum(b["amount"] for b in boq["bills"]), boq["total"])
        ctx = svc.submission_context(Tender.objects.get(pk=self.t["id"]))
        self.assertEqual([(b["no"], b["name"], b["lines"]) for b in ctx["bills"]],
                         [(b["no"], b["name"], b["lines"]) for b in boq["bills"]])
        by_desc = {i["description"]: i["id"] for i in boq["items"]}
        self.assertEqual([b["first_id"] for b in boq["bills"]],
                         [by_desc["Site setup"], by_desc["Pumps"]])

    def test_a_bill_priced_as_supply_and_install_summarises_both(self):
        self.client.post(f"/api/v1/tenders/{self.t['id']}/boq/items",
                         {"rows": [
                             {"description": "Roofing"},
                             {"description": "Sheets", "unit": "m2",
                              "qty": "10", "rate_supply": "30",
                              "rate_install": "12"},
                             {"description": "Ridge", "unit": "m",
                              "qty": "5", "rate_supply": "8",
                              "rate_install": "4"},
                         ]}, format="json")
        boq = self.client.get(f"/api/v1/tenders/{self.t['id']}/boq").data
        (b,) = boq["bills"]
        self.assertEqual((b["name"], float(b["amount_supply"]),
                          float(b["amount_install"]), float(b["amount"])),
                         ("Roofing", 340.0, 140.0, 480.0))

    def test_a_new_tender_starts_with_the_usual_terms(self):
        """Blank boxes on every tender is retyping by another name."""
        from .models import Tender
        t = Tender.objects.get(pk=self.t["id"])
        self.assertIn("40% advance", t.payment_terms)
        self.assertIn("defects liability", t.warranty_terms)
        self.assertEqual(t.validity_days, 30)

    def test_the_terms_are_editable(self):
        r = self.client.patch(f"/api/v1/tenders/{self.t['id']}",
                              {"validity_days": 45,
                               "duration_days": 150,
                               "doc_ref": "SP-BOQ-2026-SJR-OPO-O1",
                               "payment_terms": "50% advance"},
                              format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["validity_days"], 45)
        self.assertEqual(r.data["doc_ref"], "SP-BOQ-2026-SJR-OPO-O1")

    # ---- the discount and the provisional sums ------------------------

    def _patch(self, **body):
        return self.client.patch(f"/api/v1/tenders/{self.t['id']}", body,
                                 format="json")

    def test_a_client_can_be_given_more_than_one_provisional_sum(self):
        """One figure is fine for one allowance and wrong the moment there
        are two — three separate items used to be added together under one
        unexplained line (owner 2026-09-10)."""
        r = self._patch(provisional_items=[
            {"label": "Landscaping", "amount": "60000"},
            {"label": "Signage", "amount": "25000"},
            {"label": "Artwork", "amount": "15000"}])
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual([(p["label"], str(p["amount"]))
                          for p in r.data["provisional_items"]],
                         [("Landscaping", "60000.00"), ("Signage", "25000.00"),
                          ("Artwork", "15000.00")])
        from . import tenders as svc
        from .models import Tender
        st = svc.money_stack(Tender.objects.get(pk=self.t["id"]),
                             Decimal("0"))
        self.assertEqual(st["provisional"], Decimal("100000"))
        self.assertEqual(len(st["provisional_items"]), 3)

    def test_the_list_is_replaced_wholesale(self):
        """The screen edits them as one list; a half-applied list is a wrong
        total on a client-facing offer."""
        self._patch(provisional_items=[{"label": "Landscaping",
                                        "amount": "60000"}])
        r = self._patch(provisional_items=[{"label": "Signage",
                                            "amount": "25000"}])
        self.assertEqual([p["label"] for p in r.data["provisional_items"]],
                         ["Signage"])

    def test_a_blank_row_is_not_an_error(self):
        r = self._patch(provisional_items=[
            {"label": "Landscaping", "amount": "60000"},
            {"label": "", "amount": ""}])
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(len(r.data["provisional_items"]), 1)

    def test_a_provisional_sum_needs_a_description(self):
        r = self._patch(provisional_items=[{"label": "", "amount": "60000"}])
        self.assertEqual(r.status_code, 400)
        self.assertIn("description", r.data["detail"])

    def test_a_lump_sum_discount_comes_off_before_gst(self):
        """Some revisions are won on a discount rather than a re-price. GST
        is charged on what the client actually pays."""
        from . import tenders as svc
        from .models import Tender
        r = self._patch(discount_amount="50000",
                        discount_label="Negotiation discount")
        self.assertEqual(r.status_code, 200, r.data)
        t = Tender.objects.get(pk=self.t["id"])
        # the value offered is the sum after the discount
        t.value_submitted = Decimal("950000")
        t.gst_percent = Decimal("8")
        t.save()
        st = svc.money_stack(t, Decimal("1000000"))
        self.assertEqual(st["subtotal"], Decimal("1000000"))
        self.assertEqual(st["discount"], Decimal("50000"))
        self.assertEqual(st["discount_label"], "Negotiation discount")
        self.assertEqual(st["after_discount"], Decimal("950000"))
        self.assertEqual(st["gst"], Decimal("76000.00"))     # 8% of 950,000
        self.assertEqual(st["grand_total"], Decimal("1026000.00"))

    def test_the_discount_is_taken_off_once(self):
        """An offer sent up at its discounted price printed the discount
        twice: the value was read as the sub total and the discount taken
        off it again (owner 2026-12-15). The value is the sum after the
        discount; the sub total is the value with the discount put back."""
        from . import tenders as svc
        from .models import Tender
        self._patch(discount_amount="12000")
        t = Tender.objects.get(pk=self.t["id"])
        t.value_submitted = Decimal("138000")
        t.gst_percent = Decimal("8")
        t.save()
        t.document.status = "SIGNATORY_REVIEW"
        t.document.save(update_fields=["status"])
        st = svc.money_stack(t, Decimal("150000"))
        self.assertEqual((st["subtotal"], st["discount"],
                          st["after_discount"]),
                         (Decimal("150000"), Decimal("12000"),
                          Decimal("138000")))
        self.assertEqual(st["gst"], Decimal("11040.00"))
        self.assertEqual(st["grand_total"], Decimal("149040.00"))

    def test_a_sum_offered_that_is_not_the_bill_keeps_its_discount(self):
        """A round sum offered off a bill that totals something else: the
        sub total is still the value with the discount put back, and the
        pack says the bill comes to another figure."""
        from . import tenders as svc
        from .models import Tender
        self._patch(discount_amount="5000")
        t = Tender.objects.get(pk=self.t["id"])
        t.value_submitted = Decimal("140000")
        t.save()
        t.document.status = "ISSUED"
        t.document.save(update_fields=["status"])
        st = svc.money_stack(t, Decimal("150300"))
        self.assertEqual((st["subtotal"], st["after_discount"]),
                         (Decimal("145000"), Decimal("140000")))

    def test_while_it_is_being_priced_the_summary_is_worked_from_the_bill(self):
        """A further revision still carries the value the last one went up
        at. Until this one is sent up, the bill and the discount on the
        terms say what it will be."""
        from . import tenders as svc
        from .models import Tender
        self._patch(discount_amount="12000")
        t = Tender.objects.get(pk=self.t["id"])
        t.value_submitted = Decimal("151000")     # the last revision's
        t.save()
        self.assertEqual(t.document.status, "DRAFT")
        st = svc.money_stack(t, Decimal("150000"))
        self.assertEqual((st["subtotal"], st["after_discount"]),
                         (Decimal("150000"), Decimal("138000")))
        # no bill priced here: the value is all there is to go on
        st = svc.money_stack(t, Decimal("0"))
        self.assertEqual(st["after_discount"], Decimal("151000"))

    def test_the_discount_does_not_eat_the_provisional_sums(self):
        """A provisional sum is an allowance to be spent, not our price —
        discounting it would be discounting the client's own money."""
        from . import tenders as svc
        from .models import Tender
        self._patch(discount_amount="50000",
                    provisional_items=[{"label": "Landscaping",
                                        "amount": "100000"}])
        t = Tender.objects.get(pk=self.t["id"])
        t.value_submitted = Decimal("950000")
        t.gst_percent = Decimal("8")
        t.save()
        st = svc.money_stack(t, Decimal("1000000"))
        self.assertEqual(st["net"], Decimal("1050000"))   # 950,000 + 100,000
        self.assertEqual(st["grand_total"], Decimal("1134000.00"))

    def test_a_discount_is_entered_as_a_positive_figure(self):
        r = self._patch(discount_amount="-50000")
        self.assertEqual(r.status_code, 400)
        self.assertIn("comes off", r.data["detail"])

    def test_the_cover_prints_their_reference_when_they_keep_one(self):
        from . import tenders as svc
        from .models import Tender
        t = Tender.objects.get(pk=self.t["id"])
        self.assertEqual(svc.submission_context(t)["ref"], "TDR-SJR-001")
        t.doc_ref = "SP-BOQ-2026-SJR-OPO-O1"
        t.save(update_fields=["doc_ref"])
        ctx = svc.submission_context(Tender.objects.get(pk=t.pk))
        self.assertEqual(ctx["ref"], "SP-BOQ-2026-SJR-OPO-O1")
        self.assertEqual(ctx["system_ref"], "TDR-SJR-001")

    def test_the_cover_and_summary_render(self):
        from django.template.loader import render_to_string

        from . import tenders as svc
        from .models import Tender
        t = Tender.objects.get(pk=self.t["id"])
        t.doc_ref = "SP-BOQ-2026-SJR-OPO-O1"
        t.duration_days = 150
        t.prepared_by = "Sanjula"
        t.save()
        self.client.post(f"/api/v1/tenders/{self.t['id']}/boq/items",
                         {"rows": [
                             {"description": "Preliminaries"},
                             {"description": "Site setup", "unit": "item",
                              "qty": "1", "unit_cost": "1", "rate_combined": "1000"},
                         ]}, format="json")
        html = render_to_string(
            "pdf/tender_submission.html",
            svc.submission_context(Tender.objects.get(pk=t.pk)))
        # Money is grouped: a proposal that prints 1033450.02 for its grand
        # total reads as a spreadsheet dump, not an offer (owner 2026-09-09).
        self.assertIn("1,000.00", html)
        for needle in ["Bill of Quantities and Commercial Proposal",
                       "SP-BOQ-2026-SJR-OPO-O1", "Final Summary",
                       "Preliminaries", "Terms and Conditions",
                       "Acknowledgement", "Sanjula",
                       "150 calendar days", "Grand total"]:
            self.assertIn(needle, html, needle)

    def test_the_pack_renders(self):
        from django.template.loader import render_to_string

        from . import tenders as svc
        from .models import Tender
        self.client.post(f"/api/v1/tenders/{self.t['id']}/boq/items",
                         {"rows": [{"description": "Excavate", "unit": "m3",
                                    "qty": "100", "unit_cost": "1", "rate_combined": "5"}]},
                         format="json")
        self.issue(self.t["id"], "500")
        html = render_to_string(
            "pdf/tender_submission.html",
            svc.submission_context(Tender.objects.get(pk=self.t["id"])))
        self.assertIn("TDR-SJR-001", html)
        self.assertIn("Excavate", html)

    def test_a_clients_own_bill_prints_the_letter_without_our_schedule(self):
        from django.template.loader import render_to_string

        from . import tenders as svc
        from .models import Tender
        t = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Soneva",
            "title": "Spa works", "submit_our_format": False},
            format="json").data
        self.client.post(f"/api/v1/tenders/{t['id']}/boq/items",
                         {"rows": [{"description": "Secret rate", "unit": "m",
                                    "qty": "1", "unit_cost": "1", "rate_combined": "9"}]},
                         format="json")
        html = render_to_string(
            "pdf/tender_submission.html",
            svc.submission_context(Tender.objects.get(pk=t["id"])))
        self.assertIn("on the client's own form", html)
        self.assertNotIn("Secret rate", html)


class TenderDocumentTests(GateMixin, TestCase):
    """The files an enquiry arrives with and produces. The client's own bill
    is the one that matters: where we submit on their form, that file IS the
    submission (owner 2026-09-09)."""

    def setUp(self):
        self.site = Site.objects.create(code="SJR", name="Soneva Jani",
                                        status=Site.Status.ACTIVE)
        self.qs = make_user("tdoc_qs", User.Role.QS)
        self.make_approvers("tdoc")
        self.pm = make_user("tdoc_pm", User.Role.PM, site=self.site)
        SitePmHistory.objects.create(site=self.site, pm_user=self.pm,
                                     from_date=date.today())
        self.client = APIClient()
        self.client.force_authenticate(self.qs)
        self.t = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Soneva",
            "title": "Jetty", "submit_our_format": False}, format="json").data

    def _file(self, name="their-boq.xlsx"):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return SimpleUploadedFile(name, b"x,y\n1,2\n",
                                  content_type="text/csv")

    def _upload(self, kind="TENDER_BILL", name="their-boq.xlsx"):
        return self.client.post(f"/api/v1/tenders/{self.t['id']}/documents",
                                {"file": self._file(name), "kind": kind},
                                format="multipart")

    def test_a_document_can_be_filed_against_a_tender(self):
        r = self._upload(kind="TENDER_ENQUIRY", name="enquiry.pdf")
        self.assertEqual(r.status_code, 201, r.data)
        got = r.data["attachments"][0]
        self.assertEqual(got["file_name"], "enquiry.pdf")
        self.assertEqual(got["kind"], "TENDER_ENQUIRY")
        self.assertFalse(got["issued"])

    def test_their_bill_is_what_unblocks_the_offer(self):
        """The check bites when the price goes up for approval — there is no
        sense putting an offer in front of the Director when the document it
        is made on is missing."""
        def send():
            return self.client.post(
                f"/api/v1/tenders/{self.t['id']}/send-for-approval",
                {"value": "1000"}, format="json")

        blocked = send()
        self.assertEqual(blocked.status_code, 400)
        self.assertIn("upload that file", blocked.data["detail"])
        # An enquiry document is not their bill and must not unblock it.
        self._upload(kind="TENDER_ENQUIRY", name="enquiry.pdf")
        self.assertEqual(send().status_code, 400)
        self._upload(kind="TENDER_BILL")
        self.assertEqual(send().status_code, 200)
        # It is with the Director now, so carry on from there rather than
        # sending it up a second time.
        self.assertEqual(self.approve_through(self.t["id"]).data["status"],
                         "ISSUED")

    def test_a_document_can_be_filed_as_a_link(self):
        """Client tender packs run to gigabytes; a link to where they sit on
        OneDrive or Dropbox is the document, not a copy (owner 2026-09-15)."""
        r = self.client.post(
            f"/api/v1/tenders/{self.t['id']}/documents",
            {"url": "https://1drv.ms/f/s!AbcDef123", "kind": "TENDER_ENQUIRY"},
            format="multipart")
        self.assertEqual(r.status_code, 201, r.data)
        got = r.data["attachments"][0]
        self.assertTrue(got["is_link"])
        self.assertEqual(got["url"], "https://1drv.ms/f/s!AbcDef123")
        self.assertEqual(got["file_name"], "OneDrive link")   # named by host
        named = self.client.post(
            f"/api/v1/tenders/{self.t['id']}/documents",
            {"url": "https://www.dropbox.com/scl/fo/xyz", "kind": "ENCLOSURE",
             "name": "Drawings set B"}, format="multipart")
        self.assertEqual(
            {a["file_name"] for a in named.data["attachments"]},
            {"OneDrive link", "Drawings set B"})

    def test_their_bill_kept_on_a_link_still_unblocks_the_offer(self):
        r = self.client.post(
            f"/api/v1/tenders/{self.t['id']}/documents",
            {"url": "https://www.dropbox.com/s/bill.xlsx", "kind": "TENDER_BILL"},
            format="multipart")
        self.assertEqual(r.status_code, 201, r.data)
        sent = self.client.post(
            f"/api/v1/tenders/{self.t['id']}/send-for-approval",
            {"value": "1000"}, format="json")
        self.assertEqual(sent.status_code, 200, sent.data)

    def test_a_link_must_be_a_web_address_and_not_also_a_file(self):
        bad = self.client.post(
            f"/api/v1/tenders/{self.t['id']}/documents",
            {"url": "C:\\Tenders\\pack.zip", "kind": "TENDER_ENQUIRY"},
            format="multipart")
        self.assertEqual(bad.status_code, 400)
        self.assertIn("https://", bad.data["detail"])
        both = self.client.post(
            f"/api/v1/tenders/{self.t['id']}/documents",
            {"url": "https://1drv.ms/x", "file": self._file(),
             "kind": "TENDER_ENQUIRY"}, format="multipart")
        self.assertEqual(both.status_code, 400)
        none = self.client.post(
            f"/api/v1/tenders/{self.t['id']}/documents",
            {"kind": "TENDER_ENQUIRY"}, format="multipart")
        self.assertEqual(none.status_code, 400)

    def test_a_file_that_went_to_the_client_stays_on_the_record(self):
        r = self._upload(kind="TENDER_BILL")
        att = r.data["attachments"][0]["id"]
        self.issue(self.t["id"], "1000")
        gone = self.client.delete(
            f"/api/v1/tenders/{self.t['id']}/documents/{att}")
        self.assertEqual(gone.status_code, 400)
        self.assertIn("stays on the record", gone.data["detail"])

    def test_a_file_filed_by_mistake_can_go(self):
        r = self._upload(kind="TENDER_ENQUIRY", name="wrong.pdf")
        att = r.data["attachments"][0]["id"]
        gone = self.client.delete(
            f"/api/v1/tenders/{self.t['id']}/documents/{att}")
        self.assertEqual(gone.status_code, 200, gone.data)
        self.assertEqual(gone.data["attachments"], [])

    def test_an_unknown_kind_is_refused(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        r = self.client.post(f"/api/v1/tenders/{self.t['id']}/documents",
                             {"file": SimpleUploadedFile("x.pdf", b"x"),
                              "kind": "PASSPORT_COPY"}, format="multipart")
        self.assertEqual(r.status_code, 400)

    def test_a_pm_reads_the_documents_but_files_none(self):
        self._upload(kind="TENDER_ENQUIRY", name="enquiry.pdf")
        self.client.force_authenticate(self.pm)
        got = self.client.get(f"/api/v1/tenders/{self.t['id']}").data
        self.assertEqual(len(got["attachments"]), 1)
        r = self.client.post(f"/api/v1/tenders/{self.t['id']}/documents",
                             {"file": self._file(), "kind": "TENDER_BILL"},
                             format="multipart")
        self.assertEqual(r.status_code, 403)


class TenderDigestTests(GateMixin, TestCase):
    """The first read of a tender pack: what it asks for, when, on what
    terms, and what to query — a record the QS reads, never something that
    changes the tender by itself (owner 2026-09-16)."""

    FIXTURE = {
        "summary": "Soneva wants a jetty at Jani.",
        "scope": [{"item": "120 m timber jetty", "source": "enquiry.xlsx p.1"}],
        "key_dates": [{"label": "Submission", "as_written": "30 Sept 2026",
                       "iso": "2026-09-30", "source": "enquiry.xlsx p.1"}],
        "submission": {"how": "By email, PDF",
                       "deliverables": [{"item": "Priced bill",
                                         "source": "enquiry.xlsx p.1"}]},
        "commercial": [{"topic": "Performance bond", "detail": "10%",
                        "source": "enquiry.xlsx p.2"}],
        "risks": [{"risk": "Monsoon", "detail": "Works over SW monsoon",
                   "source": "enquiry.xlsx p.2"}],
        "queries": [{"question": "Is the bond bank or insurance?",
                     "reference": "Cl. 4.2", "why": "cost differs"},
                    {"question": "Who supplies the piles?",
                     "reference": "Spec 3.1", "why": "not stated"}],
        "documents_missing": ["Drawing register"],
    }

    def setUp(self):
        from . import tender_digest as dg
        self.site = Site.objects.create(code="SJR", name="Soneva Jani",
                                        status=Site.Status.ACTIVE)
        self.qs = make_user("tdg_qs", User.Role.QS)
        self.make_approvers("tdg")
        self.pm = make_user("tdg_pm", User.Role.PM, site=self.site)
        SitePmHistory.objects.create(site=self.site, pm_user=self.pm,
                                     from_date=date.today())
        self.client = APIClient()
        self.client.force_authenticate(self.qs)
        self.t = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Soneva",
            "title": "Jetty"}, format="json").data
        self.calls = []
        real = dg._call_claude

        def fake(text, model):
            self.calls.append((text, model))
            return dict(self.FIXTURE), {"input": 12000, "output": 900,
                                        "model": model}
        dg._call_claude = fake
        self.addCleanup(setattr, dg, "_call_claude", real)

    def _xlsx(self, name="enquiry.xlsx"):
        import io

        from django.core.files.uploadedfile import SimpleUploadedFile
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "Instructions"
        ws.append(["Tender for a 120 m timber jetty at Soneva Jani"])
        ws.append(["Submission", "30 Sept 2026", "by email as PDF"])
        ws2 = wb.create_sheet("Conditions")
        ws2.append(["Performance bond", "10% of the contract sum"])
        buf = io.BytesIO()
        wb.save(buf)
        return SimpleUploadedFile(
            name, buf.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument"
                         ".spreadsheetml.sheet")

    def _file(self, name, kind="TENDER_ENQUIRY"):
        return self.client.post(f"/api/v1/tenders/{self.t['id']}/documents",
                                {"file": self._xlsx(name), "kind": kind},
                                format="multipart")

    def _url(self, tail=""):
        return f"/api/v1/tenders/{self.t['id']}/digest{tail}"

    def test_the_estimate_lists_what_can_be_read_and_what_cannot(self):
        self._file("enquiry.xlsx")
        self.client.post(f"/api/v1/tenders/{self.t['id']}/documents",
                         {"url": "https://1drv.ms/f/pack", "kind": "ENCLOSURE",
                          "name": "Drawings on OneDrive"}, format="multipart")
        r = self.client.get(self._url())
        self.assertEqual(r.status_code, 200, r.data)
        self.assertIsNone(r.data["digest"])
        est = r.data["estimate"]
        self.assertEqual([d["name"] for d in est["documents"]],
                         ["enquiry.xlsx"])
        self.assertEqual(est["skipped"][0]["name"], "Drawings on OneDrive")
        self.assertIn("link", est["skipped"][0]["why"])
        self.assertIn("approx_usd", est)

    def test_nothing_readable_is_refused_plainly(self):
        r = self.client.post(self._url(), {}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("upload", r.data["detail"].lower())

    def test_reading_the_pack_records_the_digest_and_its_cost(self):
        from .models import TenderDigest
        self._file("enquiry.xlsx")
        r = self.client.post(self._url(), {}, format="json")
        self.assertEqual(r.status_code, 202, r.data)
        d = TenderDigest.objects.get(tender_id=self.t["id"])
        self.assertEqual(d.status, "DONE", d.error)
        self.assertEqual(d.result["summary"], "Soneva wants a jetty at Jani.")
        self.assertEqual([x["name"] for x in d.documents], ["enquiry.xlsx"])
        self.assertEqual(d.input_tokens, 12000)
        self.assertGreater(d.cost_usd, 0)
        # the pack text the model saw is page-marked per document
        text, _model = self.calls[0]
        self.assertIn("DOCUMENT: enquiry.xlsx", text)
        self.assertIn("Performance bond", text)
        got = self.client.get(self._url()).data["digest"]
        self.assertEqual(got["status"], "DONE")
        self.assertEqual(len(got["result"]["queries"]), 2)
        self.assertEqual(got["started_by"], self.qs.full_name)

    def test_a_model_failure_lands_on_the_record_not_a_500(self):
        from . import tender_digest as dg
        from .models import TenderDigest

        def boom(text, model):
            raise dg.ExtractionError("The digest model failed: quota")
        dg._call_claude = boom
        self._file("enquiry.xlsx")
        r = self.client.post(self._url(), {}, format="json")
        self.assertEqual(r.status_code, 202, r.data)
        d = TenderDigest.objects.get(tender_id=self.t["id"])
        self.assertEqual(d.status, "FAILED")
        self.assertIn("quota", d.error)

    def test_ticked_queries_become_one_tq_sheet_without_duplicates(self):
        self._file("enquiry.xlsx")
        self.client.post(self._url(), {}, format="json")
        r = self.client.post(self._url("/raise-queries"), {"picks": [0, 1, 7]},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        queries = r.data["tender"]["queries"]
        self.assertEqual(len(queries), 1)
        self.assertEqual([i["question"] for i in queries[0]["items"]],
                         ["Is the bond bank or insurance?",
                          "Who supplies the piles?"])
        self.assertEqual(queries[0]["items"][0]["reference"], "Cl. 4.2")
        # pressing again adds to the same sheet and does not repeat a question
        again = self.client.post(self._url("/raise-queries"), {"picks": [1]},
                                 format="json")
        self.assertEqual(again.status_code, 200, again.data)
        self.assertEqual(len(again.data["tender"]["queries"]), 1)
        self.assertEqual(len(again.data["tender"]["queries"][0]["items"]), 2)
        self.assertEqual(self.client.get(self._url()).data["digest"]
                         ["raised_query_ref"], r.data["query_ref"])

    def test_a_pm_reads_the_digest_but_cannot_run_one(self):
        self._file("enquiry.xlsx")
        self.client.post(self._url(), {}, format="json")
        self.client.force_authenticate(self.pm)
        self.assertEqual(self.client.get(self._url()).status_code, 200)
        r = self.client.post(self._url(), {}, format="json")
        self.assertEqual(r.status_code, 403)


class TenderWorkingsTests(GateMixin, TestCase):
    """The build-up behind a line's cost: rows of resources, formulas kept
    as typed, labour and material totalled into their legs, each marked up
    to its rate (owner 2026-09-17)."""

    open_one = TenderRegisterTests.open_one

    def setUp(self):
        self.site = Site.objects.create(code="SJR", name="Soneva Jani",
                                        status=Site.Status.ACTIVE)
        self.qs = make_user("twk_qs", User.Role.QS)
        self.make_approvers("twk")
        self.pm = make_user("twk_pm", User.Role.PM, site=self.site)
        SitePmHistory.objects.create(site=self.site, pm_user=self.pm,
                                     from_date=date.today())
        self.client = APIClient()
        self.client.force_authenticate(self.qs)
        self.t = self.open_one()
        r = self.client.post(f"/api/v1/tenders/{self.t['id']}/boq/items",
                             {"rows": [{"section": "Bill 1", "is_heading": True},
                                       {"item_code": "1.1",
                                        "description": "Piling", "unit": "m",
                                        "qty": "100", "rate_combined": "500"}]},
                             format="json")
        self.item = next(i for i in r.data["items"] if not i["is_heading"])
        self.head = next(i for i in r.data["items"] if i["is_heading"])

    def _url(self, item_id=None):
        return (f"/api/v1/tenders/{self.t['id']}/boq/items/"
                f"{item_id or self.item['id']}/workings")

    ROWS = [
        {"kind": "MATERIAL", "description": "Timber pile", "qty": "=10/9",
         "unit": "m", "rate": "38", "waste": "5"},
        {"kind": "PLANT", "description": "Rig, day rate ÷ 40 m",
         "qty": "=1/40", "unit": "day", "rate": "1200", "waste": ""},
        {"kind": "LABOUR", "description": "Crew 4 × 8 h ÷ 40 m",
         "qty": "=32/40", "unit": "h", "rate": "6.20", "waste": "0"},
        {"kind": "MATERIAL", "description": "", "qty": "", "rate": ""},
    ]

    def test_a_working_writes_both_legs_and_their_rates_onto_the_line(self):
        r = self.client.put(self._url(), {"rows": self.ROWS,
                                          "material_markup": "25",
                                          "labour_markup": "40"},
                            format="json")
        self.assertEqual(r.status_code, 200, r.data)
        w = r.data["working"]
        self.assertEqual(len(w["rows"]), 3)                # blank row dropped
        self.assertEqual(w["rows"][0]["qty"], "=10/9")     # formula kept
        # 10/9 × 38 × 1.05 = 44.333 ; 1/40 × 1200 = 30 ; material = 74.333
        self.assertEqual(str(w["rows"][0]["amount"]), "44.333")
        item = next(i for i in r.data["boq"]["items"]
                    if i["id"] == self.item["id"])
        self.assertEqual(item["unit_cost"], "74.333")
        self.assertEqual(item["labour_cost"], "4.960")      # 0.8 × 6.20
        self.assertEqual(item["markup_percent"], "25.00")
        self.assertEqual(item["labour_markup_percent"], "40.00")
        self.assertEqual(item["rate_supply"], "92.916")     # 74.333 × 1.25
        self.assertEqual(item["rate_install"], "6.944")     # 4.96 × 1.40
        self.assertTrue(item["has_working"])
        self.assertTrue(r.data["boq"]["split_rates"])
        got = self.client.get(self._url()).data
        self.assertEqual([x["kind"] for x in got["rows"]],
                         ["MATERIAL", "PLANT", "LABOUR"])
        self.assertEqual(str(got["material_markup"]), "25.00")

    def test_a_bad_cell_is_named_and_nothing_is_written(self):
        rows = [dict(self.ROWS[0], qty="=10/0")]
        r = self.client.put(self._url(), {"rows": rows, "material_markup": 20},
                            format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Timber pile", r.data["detail"])
        self.assertIn("zero", r.data["detail"])
        evil = [dict(self.ROWS[0], qty="__import__('os')")]
        r = self.client.put(self._url(), {"rows": evil, "material_markup": 20},
                            format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.get(self._url()).data["rows"], [])

    def test_a_heading_has_no_working_and_a_pm_only_reads(self):
        r = self.client.put(self._url(self.head["id"]), {"rows": self.ROWS},
                            format="json")
        self.assertEqual(r.status_code, 400)
        self.client.put(self._url(), {"rows": self.ROWS, "material_markup": 20,
                                      "labour_markup": 30}, format="json")
        self.client.force_authenticate(self.pm)
        self.assertEqual(self.client.get(self._url()).status_code, 200)
        r = self.client.put(self._url(), {"rows": []}, format="json")
        self.assertEqual(r.status_code, 403)

    def test_copy_from_finds_a_worked_line_on_another_tender(self):
        self.client.put(self._url(), {"rows": self.ROWS, "material_markup": 20,
                                      "labour_markup": 30}, format="json")
        other = self.open_one(title="Second jetty")
        r = self.client.get(f"/api/v1/tenders/{other['id']}/boq/workings/"
                            "search?q=pil")
        self.assertEqual(r.status_code, 200, r.data)
        hit = r.data["results"][0]
        self.assertEqual(hit["item_id"], self.item["id"])
        self.assertEqual(hit["tender_ref"], self.t["ref"])
        self.assertEqual(hit["rows"], 3)
        self.assertEqual(self.client.get(
            f"/api/v1/tenders/{other['id']}/boq/workings/search?q=zzz")
            .data["results"], [])

    def test_the_snapshot_reads_manpower_off_the_workings(self):
        """Labour rows in hours and days become man-hours; over the
        programme that is an average headcount; the labour cost is what the
        job pays its men (owner 2026-09-17)."""
        rows = self.ROWS + [{"kind": "LABOUR", "description": "Supervisor",
                             "qty": "0.05", "unit": "day", "rate": "60",
                             "waste": ""}]
        self.client.put(self._url(), {"rows": rows, "material_markup": 20,
                                      "labour_markup": 30}, format="json")
        self.client.patch(f"/api/v1/tenders/{self.t['id']}",
                          {"duration_days": 20}, format="json")
        s = self.client.get(f"/api/v1/tenders/{self.t['id']}").data["snapshot"]
        mp = s["manpower"]
        # per m: 0.8 h + 0.05 day × 10 h = 1.3 h; × 100 m = 130 man-hours
        self.assertEqual(str(mp["man_hours"]), "130.00")
        self.assertEqual(str(mp["man_days"]), "13.00")
        self.assertEqual(str(mp["average_men"]), "0.7")   # 13 / 20 days
        self.assertEqual(mp["duration_days"], 20)
        self.assertEqual(mp["hours_per_day"], "10")
        # labour cost per m = 0.8×6.20 + 0.05×60 = 7.96 ; × 100 = 796
        self.assertEqual(str(mp["labour_cost"]), "796.000")
        self.assertEqual(mp["unmeasured_rows"], 0)


class TenderQuoteTests(GateMixin, TestCase):
    """Supplier quotations held on the tender and cited from the workings,
    so the evidence behind a rate is one click away (owner 2026-09-17)."""

    open_one = TenderRegisterTests.open_one

    def setUp(self):
        self.site = Site.objects.create(code="SJR", name="Soneva Jani",
                                        status=Site.Status.ACTIVE)
        self.qs = make_user("tq_qs", User.Role.QS)
        self.make_approvers("tq")
        self.pm = make_user("tq_pm", User.Role.PM, site=self.site)
        SitePmHistory.objects.create(site=self.site, pm_user=self.pm,
                                     from_date=date.today())
        self.client = APIClient()
        self.client.force_authenticate(self.qs)
        self.t = self.open_one()
        r = self.client.post(f"/api/v1/tenders/{self.t['id']}/boq/items",
                             {"rows": [{"item_code": "1.1",
                                        "description": "Piling", "unit": "m",
                                        "qty": "100", "unit_cost": "400",
                                        "rate_combined": "500"}]},
                             format="json")
        self.item = r.data["items"][0]

    def _file(self, name="timber-quote.pdf"):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return SimpleUploadedFile(name, b"%PDF-1.4 quote",
                                  content_type="application/pdf")

    def _url(self, tail=""):
        return f"/api/v1/tenders/{self.t['id']}/quotes{tail}"

    def test_a_quote_is_filed_as_a_file_or_a_link_and_kept_off_the_pack(self):
        r = self.client.post(self._url(), {
            "supplier": "Timber Traders", "reference": "TT/2026/88",
            "quote_date": "2026-09-10",
            # relative, not fixed: a fixed 2026-10-10 expired on the day and
            # failed CI the morning after (2026-10-11)
            "valid_until": (date.today() + timedelta(days=30)).isoformat(),
            "currency": "USD", "file": self._file()}, format="multipart")
        self.assertEqual(r.status_code, 201, r.data)
        q = r.data["quote"]
        self.assertEqual((q["supplier"], q["reference"], q["file_name"]),
                         ("Timber Traders", "TT/2026/88", "timber-quote.pdf"))
        self.assertFalse(q["expired"])
        lk = self.client.post(self._url(), {
            "supplier": "Marine Plant Hire",
            "url": "https://1drv.ms/f/quotes/plant"}, format="multipart")
        self.assertEqual(lk.status_code, 201, lk.data)
        self.assertTrue(lk.data["quote"]["is_link"])
        t = self.client.get(f"/api/v1/tenders/{self.t['id']}").data
        self.assertEqual([x["supplier"] for x in t["quotes"]],
                         ["Marine Plant Hire", "Timber Traders"])
        # not in Documents, and not read by the pack digest
        self.assertEqual(t["attachments"], [])
        est = self.client.get(f"/api/v1/tenders/{self.t['id']}/digest").data
        self.assertEqual(est["estimate"]["documents"], [])
        bad = self.client.post(self._url(), {"supplier": "Nobody"},
                               format="multipart")
        self.assertEqual(bad.status_code, 400)

    def test_a_working_row_cites_a_quote_and_the_quote_lists_the_line(self):
        q = self.client.post(self._url(), {"supplier": "Timber Traders",
                                           "file": self._file()},
                             format="multipart").data["quote"]
        rows = [{"kind": "MATERIAL", "description": "Timber pile",
                 "qty": "1.1", "unit": "m", "rate": "38", "waste": "5",
                 "quote_id": q["id"]}]
        r = self.client.put(
            f"/api/v1/tenders/{self.t['id']}/boq/items/{self.item['id']}"
            "/workings", {"rows": rows, "material_markup": 20}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        row = r.data["working"]["rows"][0]
        self.assertEqual(row["quote_id"], q["id"])
        self.assertEqual(row["quote"]["supplier"], "Timber Traders")
        self.assertTrue(row["quote"]["url"])
        t = self.client.get(f"/api/v1/tenders/{self.t['id']}").data
        self.assertEqual(t["quotes"][0]["used_on"], ["1.1 Piling"])
        # cited: cannot be removed
        gone = self.client.delete(self._url(f"/{q['id']}"))
        self.assertEqual(gone.status_code, 400)
        self.assertIn("cited", gone.data["detail"])
        # a quote from another tender cannot be cited
        other = self.open_one(title="Other")
        q2 = self.client.post(f"/api/v1/tenders/{other['id']}/quotes",
                              {"supplier": "Elsewhere", "file": self._file()},
                              format="multipart").data["quote"]
        rows[0]["quote_id"] = q2["id"]
        r = self.client.put(
            f"/api/v1/tenders/{self.t['id']}/boq/items/{self.item['id']}"
            "/workings", {"rows": rows, "material_markup": 20}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_the_award_hands_the_quotes_to_the_project(self):
        from .models import Project, TenderQuote
        self.client.post(self._url(), {"supplier": "Timber Traders",
                                       "file": self._file()},
                         format="multipart")
        self.issue(self.t["id"], "50000")
        r = self.client.post(f"/api/v1/tenders/{self.t['id']}/awarded",
                             {"project_code": "JETTY Q"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        project = Project.objects.get(code="JETTY Q")
        q = TenderQuote.objects.get(tender_id=self.t["id"])
        self.assertEqual(q.project_id, project.id)
        self.assertEqual(project.tender_quotes.count(), 1)

    def test_an_uncited_quote_can_be_removed_and_a_pm_only_reads(self):
        q = self.client.post(self._url(), {"supplier": "Timber Traders",
                                           "file": self._file()},
                             format="multipart").data["quote"]
        self.client.force_authenticate(self.pm)
        self.assertEqual(self.client.get(self._url()).status_code, 200)
        self.assertEqual(self.client.post(self._url(), {
            "supplier": "X", "file": self._file()},
            format="multipart").status_code, 403)
        self.client.force_authenticate(self.qs)
        gone = self.client.delete(self._url(f"/{q['id']}"))
        self.assertEqual(gone.status_code, 200, gone.data)
        self.assertEqual(gone.data["quotes"], [])
