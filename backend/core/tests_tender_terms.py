"""An offer carries as many terms as it needs.

The proposal had five boxes — payment, by client, exclusions, variations,
warranty — and nothing else could be said. Each client brings terms of its
own, so further terms are added to the offer one by one, with no limit, and
print after the standing ones (owner 2026-11-29).
"""
from django.template.loader import render_to_string
from django.test import TestCase
from rest_framework.test import APIClient

from . import tenders as svc
from .models import Site, Tender, User
from .tests import make_user


class ExtraTermsTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(code="HDR", name="Hudhuranfushi",
                                        status=Site.Status.ACTIVE)
        self.qs = make_user("xt_qs", User.Role.QS)
        self.client = APIClient()
        self.client.force_authenticate(self.qs)
        self.t = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Aitken Spence",
            "title": "Water villas"}, format="json").data
        self.url = f"/api/v1/tenders/{self.t['id']}"

    def tender(self):
        return Tender.objects.get(pk=self.t["id"])

    def save(self, rows):
        return self.client.patch(self.url, {"extra_terms": rows},
                                 format="json")

    def test_an_offer_starts_with_none(self):
        self.assertEqual(self.client.get(self.url).data["extra_terms"], [])

    def test_terms_are_added_without_a_limit_and_print_in_their_order(self):
        rows = [{"label": f"Term {i}", "text": f"Wording {i}"}
                for i in range(1, 9)]                        # eight, not five
        r = self.save(rows)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["extra_terms"], rows)
        terms = svc.submission_context(self.tender())["terms"]
        labels = [k for k, _ in terms]
        self.assertEqual(labels[-8:], [f"Term {i}" for i in range(1, 9)])
        # after the standing terms, which are all still there
        self.assertLess(labels.index("Warranty / DLP"), labels.index("Term 1"))
        self.assertIn("Payment terms", labels)

    def test_they_print_on_the_offer_with_their_line_breaks(self):
        self.save([{"label": "Working hours",
                    "text": "08:00 to 18:00 on weekdays.\nNo work on Fridays."}])
        html = render_to_string("pdf/tender_submission.html",
                                svc.submission_context(self.tender()))
        self.assertIn("Working hours", html)
        self.assertIn("08:00 to 18:00 on weekdays.<br>No work on Fridays.",
                      html)

    def test_a_blank_row_is_dropped_and_a_half_row_is_asked_about(self):
        r = self.save([{"label": " ", "text": ""},
                       {"label": "Access", "text": "By resort boat only."}])
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["extra_terms"],
                         [{"label": "Access", "text": "By resort boat only."}])
        r = self.save([{"label": "", "text": "Something with no title"}])
        self.assertEqual(r.status_code, 400)
        self.assertIn("title", r.data["detail"])
        r = self.save([{"label": "Liquidated damages", "text": ""}])
        self.assertEqual(r.status_code, 400)
        self.assertIn("no wording", r.data["detail"])
        # a refused save changes nothing
        self.assertEqual(len(self.tender().extra_terms), 1)

    def test_saving_other_terms_leaves_them_alone_and_they_can_be_removed(self):
        self.save([{"label": "Access", "text": "By resort boat only."}])
        r = self.client.patch(self.url, {"validity_days": 45}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(len(self.tender().extra_terms), 1)
        self.assertEqual(self.save([]).data["extra_terms"], [])
