"""The approval summary of a tender, as an image (owner 2026-12-10).

The QS team got an offer looked at by sending a screenshot of the Offer tab
on WhatsApp. The summary is that picture made on purpose — price, cost,
markup, revisions, whose step it is, what is still open — as one image sized
for a phone, and a reminder that goes to the approver inside Planet.
"""
from decimal import Decimal

from django.test import TestCase

from . import tender_card
from .models import AuditLog, Notification, User
from .tests import make_user
from .tests_tender_signoff import OfferMixin


class ApprovalCardTests(OfferMixin, TestCase):
    def card(self):
        return tender_card.context(self.tender(), self.qs)

    def url(self, tail):
        return f"/api/v1/tenders/{self.t['id']}/{tail}"

    def test_it_says_what_is_offered_and_whose_step_it_is(self):
        self.act(self.qs, "send-for-approval", {"value": "500"})
        c = self.card()
        self.assertEqual((c["status_label"], c["waiting"]),
                         ("With the Director", True))
        self.assertEqual((c["offer_value"], c["cost"]), ("500.00", "1.00"))
        self.assertTrue(c["markup_percent"].endswith("%"))
        priced, director, signatory = c["steps"]
        self.assertTrue(priced["done"])
        self.assertEqual(priced["who"], "So_Qs")
        self.assertIsNotNone(priced["on"])
        self.assertTrue(director.get("waiting"))
        self.assertFalse(director["done"] or signatory["done"])

    def test_each_approval_is_named_from_the_record(self):
        self.act(self.qs, "send-for-approval", {"value": "500"})
        self.act(self.director, "approve")
        priced, director, signatory = self.card()["steps"]
        self.assertEqual((director["done"], director["who"]),
                         (True, "So_Dir"))
        self.assertTrue(signatory.get("waiting"))
        self.act(self.sig, "approve")
        c = self.card()
        self.assertEqual(c["status_label"], "Cleared to submit")
        self.assertEqual(c["steps"][2]["who"], "So_Sig")

    def test_the_markup_is_kept_with_the_revision_when_it_goes_up(self):
        """So the history can say how the markup moved between revisions."""
        self.act(self.qs, "send-for-approval", {"value": "500"})
        p = self.tender().document.current_revision.payload
        self.assertEqual(Decimal(p["cost"]), Decimal("1"))
        self.assertEqual(Decimal(p["markup_percent"]), Decimal("49900.0"))
        row = self.card()["revisions"][0]
        self.assertEqual((row["label"], row["value"], row["current"],
                          row["state"]),
                         ("R0", "500.00", True, "With the Director"))
        self.assertEqual(row["markup"], "49900.0%")

    def test_what_is_still_open_is_on_it(self):
        # a second line priced under its cost: the bill check has a point
        self.client.post(self.url("boq/items"),
                         {"rows": [{"description": "Loss leader",
                                    "unit": "item", "qty": "1",
                                    "unit_cost": "900",
                                    "rate_combined": "100"}]}, format="json")
        points = self.card()["open_points"]
        self.assertTrue(any("bill-check point" in x for x in points), points)
        # nothing was written to find that out
        self.assertFalse(self.tender().flags.exists())

    def test_the_image_is_a_phone_wide_png(self):
        self.act(self.qs, "send-for-approval", {"value": "500"})
        r = self.client.get(self.url("approval-card.png"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "image/png")
        self.assertEqual(r.content[:8], b"\x89PNG\r\n\x1a\n")
        # width, from the PNG header
        self.assertEqual(int.from_bytes(r.content[16:20], "big"), 1080)
        self.assertEqual(r["Cache-Control"], "no-store")
        self.assertTrue(AuditLog.objects.filter(
            event="TENDER_APPROVAL_CARD").exists())

    def test_only_for_those_who_read_the_tender_and_while_it_is_open(self):
        se = make_user("card_se", User.Role.SITE_ENGINEER, site=self.site)
        self.client.force_authenticate(se)
        self.assertEqual(
            self.client.get(self.url("approval-card.png")).status_code, 403)
        self.client.force_authenticate(self.sig)
        self.assertEqual(
            self.client.get(self.url("approval-card.png")).status_code, 200)
        doc = self.tender().document
        doc.status = "LOST"
        doc.save(update_fields=["status"])
        self.assertEqual(
            self.client.get(self.url("approval-card.png")).status_code, 400)


class RemindApproverTests(OfferMixin, TestCase):
    def remind(self, user=None):
        self.client.force_authenticate(user or self.qs)
        r = self.client.post(f"/api/v1/tenders/{self.t['id']}/remind-approver")
        self.client.force_authenticate(self.qs)
        return r

    def reminders(self, user):
        return Notification.objects.filter(recipient=user,
                                           category="reminder")

    def test_it_goes_to_whoever_holds_the_step(self):
        self.act(self.qs, "send-for-approval", {"value": "500"})
        r = self.remind()
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["reminded"], 1)
        n = self.reminders(self.director).get()
        self.assertIn(self.t["ref"], n.title)
        self.assertIn("review the price", n.title)
        self.assertIn("So_Qs", n.body)
        self.assertFalse(self.reminders(self.sig).exists())
        self.assertTrue(AuditLog.objects.filter(
            event="TENDER_APPROVER_REMINDED").exists())
        # the next step: the signatory's
        self.act(self.director, "approve")
        self.assertEqual(self.remind().status_code, 200)
        self.assertTrue(self.reminders(self.sig).exists())

    def test_at_most_once_an_hour_for_a_step(self):
        self.act(self.qs, "send-for-approval", {"value": "500"})
        self.assertEqual(self.remind().status_code, 200)
        r = self.remind()
        self.assertEqual(r.status_code, 400)
        self.assertIn("reminder went out", r.data["detail"])
        self.assertEqual(self.reminders(self.director).count(), 1)

    def test_nothing_to_remind_when_nobody_is_waiting(self):
        r = self.remind()                         # still being priced
        self.assertEqual(r.status_code, 400)
        self.assertIn("not waiting", r.data["detail"])

    def test_the_qs_team_sends_it_not_an_approver_to_themselves(self):
        self.act(self.qs, "send-for-approval", {"value": "500"})
        self.act(self.director, "approve")
        r = self.remind(self.sig)                 # reads, does not manage
        self.assertEqual(r.status_code, 400)
        # the Director can nudge the signatory
        self.assertEqual(self.remind(self.director).status_code, 200)

    def test_the_approval_record_is_not_disturbed_by_a_reminder(self):
        from . import tenders as svc
        self.act(self.qs, "send-for-approval", {"value": "500"})
        self.act(self.director, "approve")
        self.remind()
        self.assertEqual(svc.signoff(self.tender())["reviewed_by"], "So_Dir")
