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


class OfferMixin(GateMixin):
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


class SignoffTests(OfferMixin, TestCase):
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
        kept = rev.payload["signoff"]
        self.assertEqual((kept["reviewed_by"], kept["approved_by"]),
                         ("So_Dir", "So_Sig"))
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


# a one-pixel PNG, standing in for a signatory's uploaded stamp
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
       b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xcf"
       b"\xc0\xf0\x1f\x00\x05\x00\x01\xff\x89\x99=\x1d\x00\x00\x00\x00IEND"
       b"\xaeB`\x82")


class AcknowledgementTests(OfferMixin, TestCase):
    """Our side of the acknowledgement is the signatory's clearance.

    It printed four blank lines for the company even on a cleared offer
    (owner 2026-11-30)."""

    def setUp(self):
        super().setUp()
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.sig.designation = "Managing Director"
        self.sig.stamp = SimpleUploadedFile("stamp.png", PNG,
                                            content_type="image/png")
        self.sig.save()
        self.addCleanup(lambda: self.sig.stamp.delete(save=False))
        from unittest.mock import patch
        p = patch("core.pdf.company_stamp_bytes", return_value=PNG)
        p.start()
        self.addCleanup(p.stop)

    def ours(self):
        return svc.submission_context(self.tender())["our_sign"]

    def ack(self):
        from django.template.loader import render_to_string
        html = render_to_string("pdf/tender_submission.html",
                                svc.submission_context(self.tender()))
        a = html[html.index('<div class="ackblock">'):]
        return a.split('<div class="page2">')[0]

    def test_our_side_is_blank_until_a_signatory_clears_the_offer(self):
        self.assertIsNone(self.ours())
        self.act(self.qs, "send-for-approval", {"value": "500"})
        self.act(self.director, "approve")
        # the Director's review is not the company's signature
        self.assertIsNone(self.ours())
        self.assertEqual(self.ack().count('<span class="ack-line"></span>'), 8)
        self.assertNotIn("<img", self.ack())

    def test_clearing_it_signs_for_the_company(self):
        from django.utils import timezone
        self.clear(self.t["id"])
        o = self.ours()
        self.assertEqual((o["name"], o["designation"]),
                         ("So_Sig", "Managing Director"))
        self.assertEqual(o["date"],
                         timezone.localdate().strftime("%d %B %Y"))
        self.assertTrue(o["stamp_src"].startswith("data:image/png;base64,"))
        self.assertTrue(o["seal_src"].startswith("data:image/png;base64,"))
        a = self.ack()
        self.assertIn("So_Sig", a)
        self.assertIn("Managing Director", a)
        self.assertEqual(a.count("<img"), 2)
        # the client's side is still theirs to fill
        self.assertEqual(a.count('<span class="ack-line"></span>'), 4)

    def test_a_signatory_with_no_stamp_signs_by_hand(self):
        self.sig.stamp.delete(save=True)
        self.sig.designation = ""
        self.sig.save()
        self.clear(self.t["id"])
        o = self.ours()
        self.assertEqual((o["name"], o["designation"]),
                         ("So_Sig", "Authorised Signatory"))
        # no stamp, and no seal without a signature beside it
        self.assertEqual((o["stamp_src"], o["seal_src"]), ("", ""))
        self.assertNotIn("<img", self.ack())

    def test_pulled_back_it_is_unsigned_again(self):
        self.clear(self.t["id"])
        self.act(self.sig, "return", {"comment": "One more look"})
        self.assertIsNone(self.ours())

    def test_an_issued_offer_keeps_who_signed_it_and_when(self):
        self.clear(self.t["id"])
        self.act(self.qs, "issue")
        kept = self.tender().document.current_revision.payload["signoff"]
        self.assertEqual(kept["approved_by_id"], self.sig.id)
        self.assertEqual(kept["approved_designation"], "Managing Director")
        before = self.ours()
        User.objects.filter(pk=self.sig.pk).update(full_name="Renamed",
                                                   designation="Chairman")
        self.assertEqual(self.ours(), before)
        self.assertEqual(before["name"], "So_Sig")

    def test_an_offer_issued_with_only_the_names_kept_reads_the_trail(self):
        # issued between the names being kept and the signature being kept
        self.clear(self.t["id"])
        self.act(self.qs, "issue")
        t = self.tender()
        rev = t.document.current_revision
        rev.payload = {**rev.payload,
                       "signoff": {"reviewed_by": "So_Dir",
                                   "approved_by": "So_Sig"}}
        rev.save(update_fields=["payload"])
        self.assertEqual(self.ours()["name"], "So_Sig")

    def test_an_offer_issued_before_this_stays_unsigned_as_it_went_out(self):
        self.clear(self.t["id"])
        self.act(self.qs, "issue")
        t = self.tender()
        rev = t.document.current_revision
        rev.payload = {k: v for k, v in rev.payload.items() if k != "signoff"}
        rev.save(update_fields=["payload"])
        self.assertIsNone(self.ours())
        self.assertEqual(self.ack().count('<span class="ack-line"></span>'), 8)


class CoverCompanyTests(OfferMixin, TestCase):
    """The cover carries the company's particulars in one panel.

    They were a line of address and TIN under the letterhead, which already
    prints the address (owner 2026-11-30)."""

    def cover(self):
        from django.template.loader import render_to_string
        html = render_to_string("pdf/tender_submission.html",
                                svc.submission_context(self.tender()))
        c = html[html.index('<div class="cover">'):]
        return c[:c.index('<div class="page2">')]

    def test_the_particulars_are_a_panel_not_a_line_under_the_letterhead(self):
        from .models import CompanyParameter
        for k, v in (("company_legal_name", "Sample Works Pvt Ltd"),
                     ("company_address", "12 Sample Magu, Male'"),
                     ("company_reg_no", "C-0001/2020"),
                     ("company_tin", "1000001GST501")):
            CompanyParameter.objects.update_or_create(key=k, defaults={"value": v})
        c = self.cover()
        self.assertNotIn('class="addr"', c)
        panel = c[c.index('<table class="cinfo">'):]
        panel = panel[:panel.index("</table>")]
        for text in ("Company information", "Sample Works Pvt Ltd",
                     "12 Sample Magu, Male&#x27;", "C-0001/2020",
                     "GST TIN", "1000001GST501"):
            self.assertIn(text, panel)
        # the address is on the cover once, in the panel
        self.assertEqual(c.count("12 Sample Magu"), 1)

    def test_a_company_not_registered_for_gst_shows_a_plain_tin(self):
        from .models import CompanyParameter
        CompanyParameter.objects.update_or_create(
            key="company_tin", defaults={"value": "1000002"})
        c = self.cover()
        self.assertNotIn("GST TIN", c)
        self.assertIn('<td class="k">TIN</td>', c)
