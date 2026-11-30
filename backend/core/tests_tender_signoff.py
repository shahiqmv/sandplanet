"""The cover's "Reviewed by" and "Approved by" are the approvals themselves.

They were two names typed on the offer form, so an offer still waiting for a
signatory already printed "Approved by" over a signatory's name (owner
2026-11-30). The names now come from the approval trail of the revision; a
step not yet taken prints "Pending".
"""
from django.test import TestCase
from rest_framework.test import APIClient

from . import tenders as svc
from .models import Site, Tender, User
from .tests import make_user
from .tests_tenders import GateMixin


class SignoffTests(GateMixin, TestCase):
    def setUp(self):
        self.site = Site.objects.create(code="HDR", name="Hudhuranfushi",
                                        status=Site.Status.ACTIVE)
        self.qs = make_user("so_qs", User.Role.QS)
        self.make_approvers("so")
        self.client = APIClient()
        self.client.force_authenticate(self.qs)
        self.t = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Aitken Spence",
            "title": "Water villas", "enquiry_date": "2026-10-01"},
            format="json").data
        self.client.post(f"/api/v1/tenders/{self.t['id']}/boq/items",
                         {"rows": [{"description": "Works", "unit": "item",
                                    "qty": "1", "unit_cost": "1",
                                    "rate_combined": "500"}]}, format="json")

    def tender(self):
        return Tender.objects.get(pk=self.t["id"])

    def act(self, user, action, data=None):
        self.client.force_authenticate(user)
        r = self.client.post(f"/api/v1/tenders/{self.t['id']}/{action}",
                             data or {}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.client.force_authenticate(self.qs)
        return r

    def names(self):
        c = svc.submission_context(self.tender())
        return c["reviewed_by"], c["approved_by"], c["signoff_pending"]

    def test_typed_names_do_not_print_and_cannot_be_set(self):
        # as on file from before: the QS had typed both names
        Tender.objects.filter(pk=self.t["id"]).update(
            reviewed_by="Typed Reviewer", approved_by="Typed Approver")
        self.assertEqual(self.names(), ("", "", True))
        r = self.client.patch(f"/api/v1/tenders/{self.t['id']}",
                              {"approved_by": "Someone", "reviewed_by": "X",
                               "prepared_by": "The QS"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        t = self.tender()
        self.assertEqual((t.prepared_by, t.reviewed_by, t.approved_by),
                         ("The QS", "Typed Reviewer", "Typed Approver"))
        self.assertEqual(self.names(), ("", "", True))

    def test_each_name_appears_when_that_approval_is_given(self):
        self.act(self.qs, "send-for-approval", {"value": "500"})
        self.assertEqual(self.names(), ("", "", True))
        self.act(self.director, "approve")
        # with the signatory: reviewed, not yet approved
        self.assertEqual(self.names(), ("So_Dir", "", True))
        r = self.client.get(f"/api/v1/tenders/{self.t['id']}")
        self.assertEqual(r.data["signoff"],
                         {"reviewed_by": "So_Dir", "approved_by": "",
                          "issued": False})
        self.assertNotIn("approved_by", r.data)
        self.act(self.sig, "approve")
        self.assertEqual(self.names(), ("So_Dir", "So_Sig", True))

    def test_the_cover_says_pending_until_then(self):
        self.act(self.qs, "send-for-approval", {"value": "500"})
        self.act(self.director, "approve")
        from django.template.loader import render_to_string
        html = render_to_string("pdf/tender_submission.html",
                                svc.submission_context(self.tender()))
        sign = html[html.index('<table class="sign">'):]
        sign = sign[:sign.index("</table>")]
        self.assertIn("So_Dir", sign)
        self.assertEqual(sign.count("Pending"), 1)
        self.assertNotIn("So_Sig", sign)

    def test_sent_back_for_rework_both_are_pending_again(self):
        self.act(self.qs, "send-for-approval", {"value": "500"})
        self.act(self.director, "approve")
        self.act(self.sig, "return", {"comment": "Check the markup"})
        self.assertEqual(self.names(), ("", "", True))
        # sent up again: the earlier review does not carry over
        self.act(self.qs, "send-for-approval", {"value": "500"})
        self.assertEqual(self.names(), ("", "", True))
        self.act(self.director, "approve")
        self.assertEqual(self.names(), ("So_Dir", "", True))

    def test_an_issued_offer_keeps_the_names_it_went_out_with(self):
        self.clear(self.t["id"])
        self.act(self.qs, "issue")
        rev = self.tender().document.current_revision
        self.assertEqual(rev.payload["signoff"],
                         {"reviewed_by": "So_Dir", "approved_by": "So_Sig"})
        # a later change of name does not restate what the client was sent
        User.objects.filter(pk=self.sig.pk).update(full_name="Renamed")
        self.assertEqual(self.names(), ("So_Dir", "So_Sig", False))

    def test_a_further_revision_starts_with_no_approvals(self):
        self.clear(self.t["id"])
        self.act(self.qs, "issue")
        self.act(self.qs, "revision", {"note": "Re-priced"})
        self.assertEqual(self.names(), ("", "", True))
        self.act(self.qs, "send-for-approval", {"value": "480"})
        self.assertEqual(self.names(), ("", "", True))
        other = make_user("so_dir2", User.Role.DIRECTOR)
        self.act(other, "approve")
        self.assertEqual(self.names(), ("So_Dir2", "", True))

    def test_an_offer_issued_before_this_prints_what_its_cover_carried(self):
        self.clear(self.t["id"])
        self.act(self.qs, "issue")
        t = self.tender()
        rev = t.document.current_revision
        rev.payload = {k: v for k, v in rev.payload.items() if k != "signoff"}
        rev.save(update_fields=["payload"])
        Tender.objects.filter(pk=t.pk).update(reviewed_by="As Typed",
                                              approved_by="")
        # no "Pending" on a document that has already gone out
        self.assertEqual(self.names(), ("As Typed", "", False))

    def pack(self):
        self.client.force_authenticate(self.qs)
        r = self.client.get(f"/api/v1/tenders/{self.t['id']}/submission.pdf")
        self.assertEqual(r.status_code, 200)
        from django.template.loader import render_to_string
        ctx = svc.submission_context(self.tender())
        html = render_to_string("pdf/tender_submission.html", ctx)
        body = html[html.index("<body>"):]
        return ("Not cleared for issue" in body, r["Content-Disposition"],
                self.client.get(
                    f"/api/v1/tenders/{self.t['id']}").data["pack_cleared"])

    def test_the_pack_is_a_marked_draft_until_a_signatory_clears_it(self):
        marked, name, cleared = self.pack()
        self.assertTrue(marked)
        self.assertIn("-R0-DRAFT.pdf", name)
        self.assertFalse(cleared)
        self.act(self.qs, "send-for-approval", {"value": "500"})
        self.assertTrue(self.pack()[0])
        self.act(self.director, "approve")
        # reviewed by the Director is not cleared
        marked, name, cleared = self.pack()
        self.assertTrue(marked)
        self.assertIn("DRAFT", name)
        self.assertFalse(cleared)
        self.act(self.sig, "approve")
        marked, name, cleared = self.pack()
        self.assertFalse(marked)
        self.assertIn("-R0-submission.pdf", name)
        self.assertTrue(cleared)
        self.act(self.qs, "issue")
        self.assertEqual(self.pack()[0], False)

    def test_pulled_back_or_re_priced_it_is_a_draft_again(self):
        self.clear(self.t["id"])
        self.assertFalse(self.pack()[0])
        self.act(self.sig, "return", {"comment": "One more look"})
        self.assertTrue(self.pack()[0])
        self.clear(self.t["id"])
        self.act(self.qs, "issue")
        self.act(self.qs, "revision", {"note": "Re-priced"})
        marked, name, cleared = self.pack()
        self.assertTrue(marked)
        self.assertIn("-R1-DRAFT.pdf", name)
