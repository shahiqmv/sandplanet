"""Work checklists (owner 2026-12-02): the library of specialised works, a
checklist generated for one job, printed, signed by hand, uploaded with how
it came out, and verified by QA/QC. A failed check raises a
non-conformance; a verified sheet is handover evidence, a failed one never.
"""
import json
from datetime import date, timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from . import handover, work_checklists as svc
from .models import (NonConformance, Project, Site, SitePmHistory, User,
                     WorkChecklist, WorkChecklistTemplate)
from .tests import make_user

MEDIA = __import__("tempfile").mkdtemp(prefix="qc-media-")
TODAY = date.today()
URL = "/api/v1/quality/checklists"
LIB = "/api/v1/quality/checklist-templates"


def photo(name="sheet.jpg"):
    import pymupdf as fitz
    doc = fitz.open()
    page = doc.new_page(width=300, height=420)
    page.insert_text((40, 60), "signed")
    return SimpleUploadedFile(name, page.get_pixmap().tobytes("jpeg"),
                              content_type="image/jpeg")


@override_settings(STORAGES={
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage",
                "OPTIONS": {"location": MEDIA}},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage."
                               "StaticFilesStorage"}})
class ChecklistBase(TestCase):
    def setUp(self):
        self.site = Site.objects.create(code="QC1", name="Lagoon Isle",
                                        status=Site.Status.ACTIVE)
        self.other = Site.objects.create(code="QC2", name="Reef Isle",
                                         status=Site.Status.ACTIVE)
        self.se = make_user("qc_se", User.Role.SITE_ENGINEER, self.site)
        self.pm = make_user("qc_pm", User.Role.PM, self.site)
        SitePmHistory.objects.create(site=self.site, pm_user=self.pm,
                                     from_date=date(2026, 1, 1))
        self.outsider = make_user("qc_se2", User.Role.SITE_ENGINEER,
                                  self.other)
        # QA/QC is access added to a person's own role
        self.qa = make_user("qc_lead", User.Role.SITE_ENGINEER, self.other)
        self.qa.extra_roles = [User.QAQC]
        self.qa.save(update_fields=["extra_roles"])
        self.director = make_user("qc_pd", User.Role.DIRECTOR)
        self.clerk = make_user("qc_sa", User.Role.SITE_ADMIN, self.site)
        self.project = Project.objects.create(
            site=self.site, code="VIL", title="Water villas", status="ACTIVE")
        # a small work of our own, so the tests do not lean on the wording
        # of the library
        self.work = WorkChecklistTemplate.objects.create(
            key="test-deck", name="Timber decking", sort_order=999,
            references="Maker's guide", stages=[
                {"name": "Before starting", "checks": [
                    {"text": "Joists level", "criterion": "Within 3 mm",
                     "hold": False},
                    {"text": "Substructure inspected",
                     "criterion": "Engineer's signature", "hold": True}]},
                {"name": "After the work", "checks": [
                    {"text": "Boards gapped evenly", "criterion": "5 mm gap",
                     "hold": False}]}])
        self.c = APIClient()

    def as_(self, u):
        self.c.force_authenticate(u)
        return self.c

    def make(self, user=None, **extra):
        body = {"site": self.site.id, "template_id": self.work.id,
                "location": "Villa 12 deck", "foreman_name": "Rahim",
                "work_date": str(TODAY), "project_id": self.project.id}
        body.update(extra)
        return self.as_(user or self.se).post(URL, body, format="json")

    def printed(self):
        row = self.make().data
        r = self.as_(self.se).get(f"{URL}/{row['id']}/sheet.pdf")
        self.assertEqual(r.status_code, 200)
        return row["id"]

    def upload(self, cid, user=None, **data):
        body = {"result": "PASS", "holds_signed": "true",
                "signed_on": str(TODAY), "files": [photo()]}
        body.update(data)
        if "failed_checks" in body:
            body["failed_checks"] = json.dumps(body["failed_checks"])
        return self.as_(user or self.se).post(f"{URL}/{cid}/upload", body,
                                              format="multipart")

    def act(self, cid, action, user, **body):
        return self.as_(user).post(f"{URL}/{cid}/{action}", body,
                                   format="json")

    def signed(self, **data):
        cid = self.printed()
        r = self.upload(cid, **data)
        self.assertEqual(r.status_code, 200, r.data)
        return cid


class LibraryTests(ChecklistBase):
    def test_the_library_starts_with_the_specialised_works(self):
        works = WorkChecklistTemplate.objects.exclude(key="test-deck")
        self.assertEqual(works.count(), 10)
        for t in works:
            n = svc.counts(t.stages)
            self.assertGreaterEqual(n["checks"], 15, t.name)
            self.assertGreaterEqual(n["holds"], 1, t.name)
            for row in svc.numbered(t.stages):
                self.assertTrue(row["text"] and row["criterion"], t.name)
        self.assertTrue(works.filter(key="pool_wp").exists())
        self.assertTrue(works.filter(key="thatch").exists())

    def test_everyone_reads_the_library_and_qaqc_keeps_it(self):
        r = self.as_(self.clerk).get(LIB)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.data["can_edit"])
        self.assertTrue(r.data["can_generate"])
        self.assertIn("Timber decking", [t["name"] for t in r.data["results"]])
        body = {"name": "Painting", "stages": [{"name": "Before", "checks": [
            {"text": "Surface dry", "criterion": "Moisture meter reading"}]}]}
        self.assertEqual(self.as_(self.clerk).post(LIB, body, format="json")
                         .status_code, 400)
        self.assertEqual(self.as_(self.clerk).put(
            f"{LIB}/{self.work.id}", body, format="json").status_code, 400)
        r = self.as_(self.qa).post(LIB, body, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual((r.data["revision"], r.data["checks"]), (1, 1))
        self.assertTrue(self.as_(self.qa).get(LIB).data["can_edit"])

    def test_the_site_engineers_and_pms_keep_it_too(self):
        # on some sites the engineer is the QA/QC (owner 2026-12-03)
        stages = [{"name": "Before", "checks": [{"text": "Surface dry"}]}]
        for who, name in ((self.se, "Painting"), (self.pm, "Joinery"),
                          (self.outsider, "Cladding")):
            self.assertTrue(self.as_(who).get(LIB).data["can_edit"])
            r = self.as_(who).post(LIB, {"name": name, "stages": stages},
                                   format="json")
            self.assertEqual(r.status_code, 201, r.data)
        r = self.as_(self.pm).put(f"{LIB}/{self.work.id}", {
            "name": self.work.name, "stages": stages}, format="json")
        self.assertEqual((r.status_code, r.data["revision"],
                          r.data["updated_by"]), (200, 2, "Qc_Pm"))
        # keeping the library is not verifying: that stays with QA/QC and
        # the site's PM
        cid = self.signed()
        self.assertEqual(self.act(cid, "verify", self.se).status_code, 400)

    def test_a_work_needs_a_name_and_a_check(self):
        for body in ({"name": "", "stages": self.work.stages},
                     {"name": "Empty", "stages": []},
                     {"name": "Blank", "stages": [{"name": "A", "checks": [
                         {"text": "  "}]}]},
                     {"name": "No stage name", "stages": [{"checks": [
                         {"text": "x"}]}]}):
            self.assertEqual(self.as_(self.qa).post(LIB, body, format="json")
                             .status_code, 400, body)

    def test_changing_the_checks_is_a_new_revision_and_spares_old_sheets(self):
        cid = self.make().data["id"]
        stages = [{"name": "Before starting", "checks": [
            {"text": "Joists level and fixed", "criterion": "Within 2 mm",
             "hold": True}]}]
        r = self.as_(self.qa).put(f"{LIB}/{self.work.id}", {
            "name": "Timber decking", "stages": stages}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["revision"], 2)
        # a new name alone is not a new revision
        r = self.as_(self.qa).put(f"{LIB}/{self.work.id}", {
            "name": "Timber decks", "stages": stages}, format="json")
        self.assertEqual(r.data["revision"], 2)
        old = self.as_(self.se).get(f"{URL}/{cid}").data
        self.assertEqual((old["template_revision"], old["checks"],
                          old["work_name"]), (1, 3, "Timber decking"))
        new = self.make().data
        self.assertEqual((new["template_revision"], new["checks"]), (2, 1))

    def test_a_work_taken_out_of_use_is_not_offered(self):
        r = self.as_(self.director).put(f"{LIB}/{self.work.id}", {
            "name": self.work.name, "stages": self.work.stages,
            "is_active": False}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        names = [t["name"] for t in self.as_(self.se).get(LIB).data["results"]]
        self.assertNotIn("Timber decking", names)
        self.assertEqual(self.make().status_code, 400)
        kept = self.as_(self.qa).get(f"{LIB}?all=1").data["results"]
        self.assertIn("Timber decking", [t["name"] for t in kept])

    def test_qaqc_is_access_an_admin_can_add(self):
        admin = make_user("qc_admin", User.Role.ADMIN)
        r = self.as_(admin).post(f"/api/v1/users/{self.se.id}/extra-roles",
                                 {"extra_roles": ["QAQC"]}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.se.refresh_from_db()
        self.assertTrue(svc.is_qaqc(self.se))


class GenerateTests(ChecklistBase):
    def test_a_checklist_is_generated_for_one_job(self):
        r = self.make()
        self.assertEqual(r.status_code, 201, r.data)
        d = r.data
        self.assertEqual((d["ref"], d["status"], d["work_name"]),
                         ("QC-QC1-001", "DRAFT", "Timber decking"))
        self.assertEqual((d["checks"], d["holds"], d["project_code"]),
                         (3, 1, "VIL"))
        # the sheet numbers its checks straight through the stages
        nos = [(ch["no"], ch["hold"]) for st in d["stages"]
               for ch in st["checks"]]
        self.assertEqual(nos, [(1, False), (2, True), (3, False)])
        self.assertEqual(self.make().data["ref"], "QC-QC1-002")

    def test_it_says_where_and_under_whom(self):
        self.assertEqual(self.make(location=" ").status_code, 400)
        self.assertEqual(self.make(foreman_name="").status_code, 400)
        self.assertEqual(self.make(template_id=0).status_code, 400)

    def test_only_for_your_own_site_and_its_own_project(self):
        self.assertEqual(self.make(user=self.outsider).status_code, 400)
        elsewhere = Project.objects.create(site=self.other, code="X",
                                           title="Elsewhere", status="ACTIVE")
        self.assertEqual(self.make(project_id=elsewhere.id).status_code, 400)
        self.assertEqual(self.make(project_id=None).status_code, 201)

    def test_a_site_sees_its_own_and_qaqc_sees_every_site(self):
        self.make()
        self.assertEqual(self.as_(self.se).get(URL).data["total"], 1)
        self.assertEqual(self.as_(self.outsider).get(URL).data["total"], 0)
        self.assertEqual(self.as_(self.qa).get(URL).data["total"], 1)
        self.assertEqual(self.as_(self.qa).get(f"{URL}?q=villa 12")
                         .data["total"], 1)
        self.assertEqual(self.as_(self.qa).get(f"{URL}?q=nothing")
                         .data["total"], 0)

    def test_printing_the_sheet_marks_it_printed(self):
        cid = self.printed()
        d = self.as_(self.se).get(f"{URL}/{cid}").data
        self.assertEqual(d["status"], "PRINTED")
        self.assertTrue(d["can_upload"])
        # somebody from another site cannot reach it at all
        self.assertEqual(self.as_(self.outsider).get(f"{URL}/{cid}/sheet.pdf")
                         .status_code, 404)

    def test_a_printed_sheet_that_is_changed_is_printed_again(self):
        cid = self.printed()
        r = self.as_(self.se).patch(f"{URL}/{cid}", {"location": "Villa 14"},
                                    format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual((r.data["status"], r.data["location"],
                          r.data["foreman_name"]),
                         ("DRAFT", "Villa 14", "Rahim"))
        self.assertEqual(self.upload(cid).status_code, 400)

    def test_cancelling_asks_why_and_a_signed_sheet_stands(self):
        cid = self.printed()
        self.assertEqual(self.act(cid, "cancel", self.se).status_code, 400)
        r = self.act(cid, "cancel", self.se, reason="Work postponed")
        self.assertEqual(r.data["status"], "CANCELLED")
        self.assertEqual(self.as_(self.se).get(f"{URL}/{cid}/sheet.pdf")
                         .status_code, 400)
        signed = self.signed()
        self.assertEqual(self.act(signed, "cancel", self.se, reason="x")
                         .status_code, 400)


class SignedSheetTests(ChecklistBase):
    def test_the_sheet_is_printed_before_its_signed_copy_is_taken(self):
        cid = self.make().data["id"]
        self.assertEqual(self.upload(cid).status_code, 400)

    def test_a_passed_sheet_is_uploaded_and_waits_to_be_verified(self):
        cid = self.printed()
        r = self.upload(cid)
        self.assertEqual(r.status_code, 200, r.data)
        d = r.data
        self.assertEqual((d["status"], d["result"], d["failed"]),
                         ("SIGNED", "PASS", 0))
        self.assertTrue(d["signed_copy_url"])
        self.assertFalse(d["can_upload"])
        self.assertEqual(self.upload(cid).status_code, 400)   # already in

    def test_the_upload_says_how_it_came_out(self):
        cid = self.printed()
        self.assertEqual(self.upload(cid, result="").status_code, 400)
        # no files
        self.assertEqual(self.upload(cid, files=[]).status_code, 400)
        # the engineer's initials at the hold point are confirmed
        self.assertEqual(self.upload(cid, holds_signed="").status_code, 400)
        # passed with remarks carries the remarks
        self.assertEqual(self.upload(cid, result="REMARKS").status_code, 400)
        # a failed sheet names its failed checks, by the sheet's numbers
        self.assertEqual(self.upload(cid, result="FAIL").status_code, 400)
        self.assertEqual(self.upload(cid, result="FAIL", failed_checks=[
            {"no": 9}]).status_code, 400)
        # and a sheet with a failed check has not passed
        self.assertEqual(self.upload(cid, failed_checks=[{"no": 1}])
                         .status_code, 400)
        self.assertEqual(self.upload(
            cid, signed_on=str(TODAY + timedelta(days=1))).status_code, 400)
        self.assertEqual(self.as_(self.se).get(f"{URL}/{cid}").data["status"],
                         "PRINTED")
        r = self.upload(cid, result="REMARKS", remarks="Two boards replaced")
        self.assertEqual((r.status_code, r.data["remarks"]),
                         (200, "Two boards replaced"))

    def test_a_failed_sheet_keeps_its_failed_checks(self):
        cid = self.signed(result="FAIL", holds_signed="", failed_checks=[
            {"no": 3, "note": "Gaps of 12 mm at the steps"}, {"no": 1}])
        d = self.as_(self.se).get(f"{URL}/{cid}").data
        self.assertEqual([(f["no"], f["text"]) for f in d["failed_checks"]],
                         [(1, "Joists level"), (3, "Boards gapped evenly")])
        self.assertEqual(d["failed_checks"][1]["note"],
                         "Gaps of 12 mm at the steps")

    def test_qaqc_or_the_sites_pm_verifies(self):
        cid = self.signed()
        self.assertEqual(self.act(cid, "verify", self.se).status_code, 400)
        self.assertFalse(self.as_(self.se).get(f"{URL}/{cid}")
                         .data["can_verify"])
        r = self.act(cid, "verify", self.pm)
        self.assertEqual((r.status_code, r.data["status"]), (200, "VERIFIED"))
        self.assertEqual(r.data["verified_by"], "Qc_Pm")
        other = self.signed()
        self.assertEqual(self.act(other, "verify", self.qa).data["status"],
                         "VERIFIED")

    def test_a_failed_sheet_verifies_as_failed(self):
        cid = self.signed(result="FAIL", failed_checks=[{"no": 2}])
        r = self.act(cid, "verify", self.qa)
        self.assertEqual(r.data["status"], "FAILED")

    def test_a_poor_upload_is_sent_back_for_a_better_one(self):
        cid = self.signed(result="REMARKS", remarks="ok")
        self.assertEqual(self.act(cid, "return", self.qa).status_code, 400)
        self.assertEqual(self.act(cid, "return", self.se, note="x")
                         .status_code, 400)
        r = self.act(cid, "return", self.qa, note="Page 2 is missing")
        self.assertEqual((r.data["status"], r.data["result"],
                          r.data["return_note"]),
                         ("PRINTED", "", "Page 2 is missing"))
        r = self.upload(cid)
        self.assertEqual((r.status_code, r.data["status"],
                          r.data["return_note"]), (200, "SIGNED", ""))


class NcrFromCheckTests(ChecklistBase):
    def test_a_failed_check_raises_a_non_conformance(self):
        cid = self.signed(result="FAIL", failed_checks=[
            {"no": 3, "note": "Gaps of 12 mm at the steps"}])
        r = self.act(cid, "ncr", self.se, no=3, severity="MAJOR")
        self.assertEqual(r.status_code, 200, r.data)
        ref = r.data["failed_checks"][0]["ncr_ref"]
        self.assertTrue(ref.startswith("NCR-QC1-"))
        ncr = NonConformance.objects.get(document__ref=ref)
        self.assertEqual((ncr.category, ncr.severity, ncr.location),
                         ("WORKMANSHIP", "MAJOR", "Villa 12 deck"))
        # the check's own acceptance is the requirement it breached
        self.assertEqual(ncr.requirement, "5 mm gap (Maker's guide)")
        self.assertIn("Boards gapped evenly", ncr.description)
        self.assertIn("Gaps of 12 mm", ncr.description)
        self.assertEqual(ncr.document.project_id, self.project.id)
        listed = self.as_(self.se).get("/api/v1/quality/ncrs").data[0]
        self.assertEqual((listed["checklist_ref"],
                          listed["work_checklist_check"]), ("QC-QC1-001", 3))

    def test_one_per_check_and_only_for_a_check_that_failed(self):
        cid = self.signed(result="FAIL", failed_checks=[{"no": 3}])
        self.assertEqual(self.act(cid, "ncr", self.se, no=1).status_code, 400)
        self.assertEqual(self.act(cid, "ncr", self.se, no=3).status_code, 200)
        self.assertEqual(self.act(cid, "ncr", self.se, no=3).status_code, 400)
        self.assertEqual(NonConformance.objects.count(), 1)

    def test_not_before_the_sheet_is_signed(self):
        cid = self.printed()
        self.assertEqual(self.act(cid, "ncr", self.se, no=1).status_code, 400)


class QueueAndHandoverTests(ChecklistBase):
    def groups(self, user):
        return {g["title"]: g["items"] for g in self.as_(user).get(
            "/api/v1/approvals/pending").data["groups"]}

    def test_a_signed_sheet_is_on_the_verifiers_tasks(self):
        cid = self.signed()
        title = "To verify — work checklists"
        for who in (self.pm, self.qa):
            item = self.groups(who)[title][0]
            self.assertEqual((item["ref"], item["doc_type"],
                              item["checklist_id"]), ("QC-QC1-001", "QC", cid))
        # the Director can verify, but it is not the Director's queue
        self.assertNotIn(title, self.groups(self.director))
        self.assertNotIn(title, self.groups(self.se))
        self.act(cid, "verify", self.pm)
        self.assertNotIn(title, self.groups(self.pm))

    def test_a_sheet_printed_and_not_uploaded_is_chased_after_two_days(self):
        cid = self.printed()
        title = "To upload — signed work checklists"
        self.assertNotIn(title, self.groups(self.se))
        WorkChecklist.objects.filter(pk=cid).update(
            printed_at=timezone.now() - timedelta(hours=49))
        self.assertEqual(self.groups(self.se)[title][0]["ref"], "QC-QC1-001")
        self.assertNotIn(title, self.groups(self.outsider))

    def test_a_checklist_shows_nowhere_else_on_my_tasks(self):
        self.signed()
        for who in (self.se, self.pm, self.director, self.qa):
            for title, items in self.groups(who).items():
                if "work checklists" in title:
                    continue
                self.assertNotIn("QC-QC1-001", [i.get("ref") for i in items],
                                 title)

    def test_a_verified_sheet_is_handover_evidence_and_a_failed_one_is_not(self):
        self.as_(self.pm).post(
            f"/api/v1/projects/{self.project.id}/handover")
        dossier = self.project.handover
        good = self.signed()
        bad = self.signed(result="FAIL", failed_checks=[{"no": 1}])
        self.assertEqual(handover.candidates(dossier), [])
        self.act(good, "verify", self.qa)
        self.act(bad, "verify", self.qa)
        rows = handover.candidates(dossier)
        self.assertEqual([(r["ref"], r["suggested_section"]) for r in rows],
                         [("QC-QC1-001", "INSPECTION")])
