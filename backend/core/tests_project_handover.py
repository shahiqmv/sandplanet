"""The project handover certificate (owner 2026-12-08).

Some clients want no as-builts, manuals or certificates — only the handover
itself. The Taking over tab only recorded a certificate made elsewhere, and a
transmittal needs documents, so such a job had no way to produce the one paper
it did need. Owner's rules: the pack does not hold the handover (what is owed
prints as documents to follow); a major snag still open does; minor ones go on
the certificate."""
import tempfile
from datetime import date, timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from . import handover
from .models import AuditLog, HandoverDossier, Project, Site, User
from .tests import make_user


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="project-handover-"))
class ProjectHandoverTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(code="PH1", name="Handover island",
                                        status=Site.Status.ACTIVE,
                                        client_name="Lagoon Resort Pvt Ltd")
        self.pm = make_user("pm_ph1", User.Role.PM, site=self.site)
        self.se = make_user("se_ph1", User.Role.SITE_ENGINEER, site=self.site)
        self.project = Project.objects.create(
            site=self.site, code="JTY", title="Jetty repair",
            status="ACTIVE", defects_liability_months=12)
        self.client = APIClient()
        self.client.force_authenticate(self.pm)
        self.url = f"/api/v1/projects/{self.project.id}/handover"
        self.client.post(self.url)
        self.today = timezone.localdate()

    def act(self, action, user=None, **body):
        c = self.client
        if user is not None:
            c = APIClient()
            c.force_authenticate(user)
        return c.post(f"{self.url}/certificate/{action}", body,
                      format="json")

    def dossier(self):
        return HandoverDossier.objects.get(project=self.project)

    def inspected(self):
        self.act("offer")
        r = self.act("inspect", inspected_on=str(self.today),
                     client_attendees="A. Rasheed, resort engineer")
        self.assertEqual(r.status_code, 200, r.data)
        return r

    # ---- the pack is optional ------------------------------------------

    def test_nothing_to_hand_over_but_the_works(self):
        r = self.client.post(f"{self.url}/no-documents", {"none_owed": True},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["completeness"]["required"], 0)
        self.assertTrue(all(i["status"] == "NOT_APPLICABLE"
                            for i in r.data["items"]))
        # and back again
        r = self.client.post(f"{self.url}/no-documents", {"none_owed": False},
                             format="json")
        self.assertEqual(r.data["completeness"]["required"],
                         len(handover.DEFAULT_REQUIREMENTS))

    def test_a_document_already_with_the_client_is_left_alone(self):
        d = self.dossier()
        item = d.items.first()
        item.status = "SUBMITTED"
        item.save(update_fields=["status"])
        self.client.post(f"{self.url}/no-documents", {"none_owed": True},
                         format="json")
        item.refresh_from_db()
        self.assertEqual(item.status, "SUBMITTED")

    def test_only_a_pm_qs_or_director_decides_no_documents_are_owed(self):
        c = APIClient()
        c.force_authenticate(self.se)
        r = c.post(f"{self.url}/no-documents", {"none_owed": True},
                   format="json")
        self.assertEqual(r.status_code, 403)

    # ---- the certificate ------------------------------------------------

    def test_offer_inspect_take_over_starts_the_defects_clock(self):
        r = self.act("offer", user=self.se,
                     proposed_inspection=str(self.today + timedelta(days=3)))
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["certificate"]["status"], "OFFERED")
        # no certificate until the inspection
        self.assertEqual(self.client.get(
            f"{self.url}/certificate.pdf").status_code, 400)
        r = self.act("inspect", user=self.se, inspected_on=str(self.today),
                     client_attendees="A. Rasheed, resort engineer",
                     our_attendees="Site engineer")
        self.assertEqual(r.data["certificate"]["certificate_no"], "PHC-JTY")
        r = self.act("take-over", taken_over_on=str(self.today),
                     client_signatory="A. Rasheed",
                     client_position="Resort engineer")
        self.assertEqual(r.status_code, 200, r.data)
        d = self.dossier()
        self.assertEqual((d.certificate_status, d.taking_over_on,
                          d.taking_over_ref),
                         ("TAKEN_OVER", self.today, "PHC-JTY"))
        self.assertIsNotNone(r.data["dossier"]["dlp_ends"])
        self.assertTrue(AuditLog.objects.filter(
            event="PROJECT_TAKEN_OVER").exists())

    def test_the_pack_does_not_hold_it_and_prints_as_to_follow(self):
        """Every standard document still owed — the handover goes ahead."""
        self.inspected()
        r = self.act("take-over", taken_over_on=str(self.today),
                     client_signatory="A. Rasheed")
        self.assertEqual(r.status_code, 200, r.data)
        follow = r.data["certificate"]["documents_to_follow"]
        self.assertEqual(len(follow), len(handover.DEFAULT_REQUIREMENTS))
        self.assertEqual(follow[0]["state"], "To be provided")

    def test_nothing_to_follow_when_no_documents_are_owed(self):
        self.client.post(f"{self.url}/no-documents", {"none_owed": True},
                         format="json")
        r = self.inspected()
        self.assertEqual(r.data["certificate"]["documents_to_follow"], [])

    def test_a_major_snag_holds_it_a_minor_one_does_not(self):
        self.inspected()
        d = self.dossier()
        snag, _ = handover.raise_snag(d, {"description": "Handrail loose",
                                          "location": "Jetty head",
                                          "severity": "MAJOR"}, self.pm)
        r = self.act("take-over", taken_over_on=str(self.today),
                     client_signatory="A. Rasheed")
        self.assertEqual(r.status_code, 400)
        self.assertIn(snag.ref_no, r.data["detail"])
        handover.update_snag(snag, {"severity": "MINOR"}, self.pm)
        r = self.act("take-over", taken_over_on=str(self.today),
                     client_signatory="A. Rasheed")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["certificate"]["snags_open"], 1)

    def test_the_certificate_prints(self):
        self.inspected()
        handover.raise_snag(self.dossier(), {"description": "Paint touch-up",
                                             "location": "Deck"}, self.pm)
        r = self.client.get(f"{self.url}/certificate.pdf")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")

    def test_the_handover_needs_a_signatory_and_a_sensible_date(self):
        self.inspected()
        r = self.act("take-over", taken_over_on=str(self.today))
        self.assertIn("signed", r.data["detail"])
        r = self.act("take-over", client_signatory="A. Rasheed",
                     taken_over_on=str(self.today + timedelta(days=1)))
        self.assertIn("future", r.data["detail"])
        r = self.act("take-over", client_signatory="A. Rasheed",
                     taken_over_on=str(self.today - timedelta(days=1)))
        self.assertIn("before the inspection", r.data["detail"])

    def test_the_site_offers_and_inspects_a_pm_takes_over(self):
        self.act("offer", user=self.se)
        self.act("inspect", user=self.se, inspected_on=str(self.today),
                 client_attendees="A. Rasheed")
        r = self.act("take-over", user=self.se, taken_over_on=str(self.today),
                     client_signatory="A. Rasheed")
        self.assertEqual(r.status_code, 403)

    def test_a_signed_copy_is_filed(self):
        self.inspected()
        c = self.client.post(
            f"{self.url}/certificate/signed-copy",
            {"signed_copy": SimpleUploadedFile("signed.pdf", b"%PDF-1.4 s",
                                               "application/pdf")},
            format="multipart")
        self.assertEqual(c.status_code, 200, c.data)
        self.assertTrue(c.data["certificate"]["signed_copy_url"])

    def test_a_step_back_undoes_the_taking_over(self):
        self.inspected()
        self.act("take-over", taken_over_on=str(self.today),
                 client_signatory="A. Rasheed")
        self.assertEqual(self.act("step-back").status_code, 400)  # why?
        r = self.act("step-back", reason="Recorded on the wrong project")
        self.assertEqual(r.status_code, 200, r.data)
        d = self.dossier()
        self.assertEqual((d.certificate_status, d.taking_over_on,
                          d.taking_over_ref), ("INSPECTED", None, ""))

    # ---- living with the date typed in by hand ----------------------------

    def test_a_date_typed_in_already_stops_a_second_handover(self):
        self.client.post(f"{self.url}/milestones",
                         {"taking_over_on": "2026-11-01",
                          "taking_over_ref": "TOC-CLIENT-7"}, format="json")
        r = self.act("offer")
        self.assertEqual(r.status_code, 400)
        self.assertIn("TOC-CLIENT-7", r.data["detail"])

    def test_the_certificate_date_is_not_typed_over(self):
        self.inspected()
        self.act("take-over", taken_over_on=str(self.today),
                 client_signatory="A. Rasheed")
        r = self.client.post(f"{self.url}/milestones",
                             {"taking_over_on": "2026-01-01",
                              "taking_over_ref": "PHC-JTY"}, format="json")
        self.assertEqual(r.status_code, 400)
        # the rest of the form still saves, the date sent back unchanged
        r = self.client.post(f"{self.url}/milestones",
                             {"taking_over_on": str(self.today),
                              "taking_over_ref": "PHC-JTY",
                              "target_date": str(date(2026, 12, 31))},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
