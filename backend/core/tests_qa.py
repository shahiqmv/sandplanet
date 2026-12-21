from datetime import date, timedelta

from django.test import TestCase
from rest_framework.test import APIClient

from .models import Site, SitePmHistory, User
from .tests import make_user


class QABase(TestCase):
    def setUp(self):
        self.site = Site.objects.create(
            code="SJR", name="Soneva Jani", status=Site.Status.ACTIVE,
            start_date=date.today() - timedelta(days=60),
        )
        self.se = make_user("se1", User.Role.SITE_ENGINEER, site=self.site)
        self.sa = make_user("sa1", User.Role.SITE_ADMIN, site=self.site)
        self.pm = make_user("pm1", User.Role.PM, site=self.site)
        SitePmHistory.objects.create(site=self.site, pm_user=self.pm,
                                     from_date=date.today())
        self.purchasing = make_user("hop1", User.Role.HO_PURCHASING)
        self.client = APIClient()
        self.client.force_authenticate(self.se)

    def act(self, ref, action, body=None, user=None):
        if user:
            self.client.force_authenticate(user)
        return self.client.post(f"/api/v1/documents/{ref}/actions/{action}",
                                body or {}, format="json")

    def make_ir(self, previous_ir_ref=None):
        self.client.force_authenticate(self.se)
        body = {
            "doc_type": "IR", "site_id": self.site.id,
            "payload": {"discipline": "Civil", "location": "Villa 12",
                        "requested_date": (date.today() + timedelta(days=2))
                        .isoformat(),
                        "requested_time": "10:00",
                        "work_description": "Blockwork second lift, east wall",
                        "work_after": "Plastering", "ref_drawings": "AR-101",
                        "enclosed": True},
        }
        if previous_ir_ref:
            body["previous_ir_ref"] = previous_ir_ref
        r = self.client.post("/api/v1/documents", body, format="json")
        assert r.status_code == 201, r.data
        return r.data

    def ir_to_issued(self):
        ir = self.make_ir()
        self.act(ir["ref"], "submit")
        self.act(ir["ref"], "approve", user=self.pm)
        r = self.act(ir["ref"], "issue", user=self.se)
        assert r.data["status"] == "ISSUED", r.data
        return ir["ref"]

    def make_mar(self):
        self.client.force_authenticate(self.se)
        r = self.client.post("/api/v1/documents", {
            "doc_type": "MAR", "site_id": self.site.id,
            "payload": {"material_description": "Porcelain tile 600x600 grade A",
                        "manufacturer": "RAK Ceramics", "origin": "UAE",
                        "enclosures": {"sample": True, "catalogue": True},
                        "confirms_spec": True},
        }, format="json")
        assert r.status_code == 201, r.data
        return r.data

    def mar_to_issued(self):
        mar = self.make_mar()
        self.act(mar["ref"], "submit")
        self.act(mar["ref"], "approve", user=self.pm)
        r = self.act(mar["ref"], "issue", user=self.se)
        assert r.data["status"] == "ISSUED", r.data
        return mar["ref"]


class IRFlowTests(QABase):
    def test_pm_gate_then_issue(self):
        ir = self.make_ir()
        self.act(ir["ref"], "submit")
        r = self.act(ir["ref"], "issue")  # cannot skip the PM gate
        self.assertEqual(r.status_code, 400)
        r = self.act(ir["ref"], "approve", user=self.se)
        self.assertEqual(r.status_code, 403)  # SE is not the PM
        self.act(ir["ref"], "approve", user=self.pm)
        r = self.act(ir["ref"], "issue", user=self.se)
        self.assertEqual(r.data["status"], "ISSUED")
        # issued revision locked
        self.client.force_authenticate(self.se)
        r = self.client.patch(f"/api/v1/documents/{ir['ref']}",
                              {"payload": {}}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_awc_part_c_closure_cycle(self):
        ref = self.ir_to_issued()
        # HO purchasing cannot record client results
        r = self.act(ref, "record-result", {"result": "APPROVED_WITH_COMMENTS"},
                     user=self.purchasing)
        self.assertEqual(r.status_code, 403)
        r = self.act(ref, "record-result",
                     {"result": "APPROVED_WITH_COMMENTS",
                      "comment": "Fix honeycombing at grid B2",
                      "reviewed_by": "J. Perera", "position": "Resident Engineer"},
                     user=self.se)
        self.assertEqual(r.data["status"], "APPROVED_WITH_COMMENTS")
        self.assertEqual(r.data["payload"]["client_result"]["reviewed_by"],
                         "J. Perera")
        # duplicate result blocked
        r = self.act(ref, "record-result", {"result": "APPROVED"}, user=self.se)
        self.assertEqual(r.status_code, 400)
        # Part C: PM closes with corrective action
        r = self.act(ref, "close", user=self.se)
        self.assertEqual(r.status_code, 403)  # PM only
        r = self.act(ref, "close", {"comment": "Honeycomb repaired with grout"},
                     user=self.pm)
        self.assertEqual(r.data["status"], "CLOSED_BY_PM")
        r = self.act(ref, "client-verify", {"verified_by": "J. Perera"},
                     user=self.se)
        self.assertEqual(r.data["status"], "CLOSED")
        self.assertEqual(r.data["payload"]["closure"]["verified_by"], "J. Perera")
        actions = [a["action"] for a in r.data["approvals"]]
        self.assertEqual(actions, ["SUBMIT", "APPROVE", "ISSUE",
                                   "RESULT_RECORDED", "CLOSE",
                                   "CLIENT_VERIFIED"])

    def test_rejected_ir_resubmitted_under_new_number(self):
        ref = self.ir_to_issued()
        self.act(ref, "record-result", {"result": "REJECTED",
                                        "comment": "Rebar cover inadequate"},
                 user=self.se)
        # cannot chain to a non-rejected IR
        good = self.ir_to_issued()
        r = self.client.post("/api/v1/documents", {
            "doc_type": "IR", "site_id": self.site.id,
            "previous_ir_ref": good,
        }, format="json")
        self.assertEqual(r.status_code, 400)
        # resubmission quotes the rejected one
        ir2 = self.make_ir(previous_ir_ref=ref)
        self.assertEqual(ir2["previous_ir_ref"], ref)
        original = self.client.get(f"/api/v1/documents/{ref}").data
        self.assertEqual(original["resubmitted_as"], ir2["ref"])
        self.assertNotEqual(ir2["ref"], ref)  # new number (spec §4.2)


class SignedCopyTests(QABase):
    """The form as it came back from the client, signed (owner 2026-12-21)."""

    def scan(self, name="scan.pdf"):
        import fitz
        from django.core.files.uploadedfile import SimpleUploadedFile
        pdf = fitz.open()
        pdf.new_page()
        return SimpleUploadedFile(name, pdf.tobytes(),
                                  content_type="application/pdf")

    def photo(self, name="page.png"):
        import io
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        buf = io.BytesIO()
        Image.new("RGB", (60, 80), "white").save(buf, "PNG")
        return SimpleUploadedFile(name, buf.getvalue(),
                                  content_type="image/png")

    def file_it(self, ref, files, user=None):
        self.client.force_authenticate(user or self.se)
        return self.client.post(f"/api/v1/documents/{ref}/signed-copy",
                                {"files": files}, format="multipart")

    def signed(self, data):
        return [a for a in data["attachments"] if a["kind"] == "SIGNED_COPY"]

    def test_not_before_the_client_has_it(self):
        ir = self.make_ir()
        self.assertEqual(self.file_it(ir["ref"], [self.scan()]).status_code,
                         400)
        self.act(ir["ref"], "submit")
        self.act(ir["ref"], "approve", user=self.pm)
        self.assertEqual(self.file_it(ir["ref"], [self.scan()]).status_code,
                         400)

    def test_filed_once_issued_and_after_the_result(self):
        ref = self.ir_to_issued()
        r = self.file_it(ref, [self.scan()])
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(len(self.signed(r.data)), 1)
        self.assertEqual(r.data["status"], "ISSUED")     # filing moves nothing
        self.act(ref, "record-result", {"result": "APPROVED"}, user=self.se)
        # the paper often reaches the office after the result is typed
        r = self.file_it(ref, [self.scan()], user=self.sa)
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(len(self.signed(r.data)), 2)
        self.assertEqual(r.data["status"], "APPROVED")
        names = {a["file_name"] for a in self.signed(r.data)}
        self.assertTrue(all(n.startswith(f"{ref}-R0-signed-") for n in names))

    def test_photos_of_the_pages_become_one_pdf(self):
        import fitz
        from .models import Attachment
        ref = self.ir_to_issued()
        r = self.file_it(ref, [self.photo("p1.png"), self.photo("p2.png")])
        self.assertEqual(r.status_code, 201, r.data)
        att = Attachment.objects.get(document__ref=ref, kind="SIGNED_COPY")
        self.assertEqual(att.content_type, "application/pdf")
        self.assertEqual(len(fitz.open(stream=att.file.read(),
                                       filetype="pdf")), 2)
        self.assertEqual(att.uploaded_by, self.se)

    def test_only_a_pdf_or_photos(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        ref = self.ir_to_issued()
        doc = SimpleUploadedFile("signed.docx", b"x",
                                 content_type="application/msword")
        self.assertEqual(self.file_it(ref, [doc]).status_code, 400)
        self.assertEqual(self.file_it(ref, []).status_code, 400)

    def test_who_files_it(self):
        ref = self.ir_to_issued()
        # Head Office purchasing has no site and does not see the document
        self.assertIn(self.file_it(ref, [self.scan()],
                                   user=self.purchasing).status_code,
                      (403, 404))
        admin = make_user("adm1", User.Role.ADMIN)
        self.assertEqual(self.file_it(ref, [self.scan()],
                                      user=admin).status_code, 201)
        self.assertEqual(self.file_it(ref, [self.scan()],
                                      user=self.pm).status_code, 201)

    def test_a_submittal_takes_one_too_and_it_stays_out_of_the_pdf(self):
        from .pdf import document_pdf_bytes
        from .models import Document
        ref = self.mar_to_issued()
        doc = Document.objects.get(ref=ref)
        before = document_pdf_bytes(doc, doc.current_revision)
        r = self.file_it(ref, [self.scan(), self.scan()])
        self.assertEqual(r.status_code, 201, r.data)
        import fitz
        pages = lambda b: len(fitz.open(stream=b, filetype="pdf"))  # noqa: E731
        self.assertEqual(pages(document_pdf_bytes(doc, doc.current_revision)),
                         pages(before))

    def test_not_on_other_documents(self):
        self.client.force_authenticate(self.se)
        r = self.client.post("/api/v1/documents", {
            "doc_type": "TWS", "site_id": self.site.id, "payload": {},
        }, format="json")
        if r.status_code == 201:
            self.assertEqual(
                self.file_it(r.data["ref"], [self.scan()]).status_code, 400)

    def test_the_wrong_scan_is_taken_off_and_both_are_on_the_trail(self):
        from .models import AuditLog
        ref = self.ir_to_issued()
        r = self.file_it(ref, [self.scan()])
        pk = self.signed(r.data)[0]["id"]
        self.client.force_authenticate(self.purchasing)
        self.assertIn(self.client.delete(
            f"/api/v1/documents/{ref}/signed-copy/{pk}").status_code,
            (403, 404))
        self.client.force_authenticate(self.se)
        r = self.client.delete(f"/api/v1/documents/{ref}/signed-copy/{pk}")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.signed(r.data), [])
        # the PDF Planet made is not a signed copy and is not removed here
        made = [a for a in r.data["attachments"]
                if a["kind"] == "GENERATED_PDF"]
        self.assertTrue(made)
        self.assertEqual(self.client.delete(
            f"/api/v1/documents/{ref}/signed-copy/{made[0]['id']}").status_code,
            404)
        events = list(AuditLog.objects.filter(
            event__startswith="SIGNED_COPY").values_list("event", flat=True))
        self.assertCountEqual(events, ["SIGNED_COPY_FILED",
                                       "SIGNED_COPY_REMOVED"])


class MARFlowTests(QABase):
    def test_rr_revision_same_number_fresh_result(self):
        ref = self.mar_to_issued()
        r = self.act(ref, "record-result",
                     {"result": "REVISE_RESUBMIT",
                      "comment": "Submit water absorption test report",
                      "reviewed_by": "K. Silva"}, user=self.se)
        self.assertEqual(r.data["status"], "REVISE_RESUBMIT")
        # revise: same number, R1, back to draft, result cleared
        r = self.client.post(f"/api/v1/documents/{ref}/revisions")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data["ref"], ref)
        self.assertEqual(r.data["rev_label"], "R1")
        self.assertEqual(r.data["status"], "DRAFT")
        self.assertNotIn("client_result", r.data["payload"])
        # round 2 approves with a recorded approval date
        self.act(ref, "submit")
        self.act(ref, "approve", user=self.pm)
        self.act(ref, "issue", user=self.se)
        r = self.act(ref, "record-result", {"result": "APPROVED",
                                            "reviewed_by": "K. Silva"},
                     user=self.se)
        self.assertEqual(r.data["status"], "APPROVED")
        self.assertEqual(r.data["payload"]["client_result"]["approval_date"],
                         date.today().isoformat())

    def test_invalid_result_rejected(self):
        ref = self.mar_to_issued()
        r = self.act(ref, "record-result", {"result": "MAYBE"}, user=self.se)
        self.assertEqual(r.status_code, 400)


class TWSFlowTests(QABase):
    def make_tws(self, doc_date=None):
        self.client.force_authenticate(self.se)
        return self.client.post("/api/v1/documents", {
            "doc_type": "TWS", "site_id": self.site.id,
            "doc_date": (doc_date or date.today() + timedelta(days=1))
            .isoformat(),
            "payload": {"activities": [{"activity": "Screed pool deck",
                                        "location": "Pool", "trade": "Civil"}],
                        "access_support": "Buggy for material movement"},
        }, format="json")

    def test_issue_and_acknowledge(self):
        tws = self.make_tws().data
        r = self.act(tws["ref"], "issue")
        self.assertEqual(r.data["status"], "ISSUED")
        r = self.act(tws["ref"], "acknowledge",
                     {"acknowledged_by": "Resort duty manager"}, user=self.sa)
        self.assertEqual(r.data["status"], "ACKNOWLEDGED")
        self.assertEqual(r.data["payload"]["acknowledgement"]["acknowledged_by"],
                         "Resort duty manager")

    def test_one_tws_per_day(self):
        self.make_tws()
        r = self.make_tws()
        self.assertEqual(r.status_code, 400)
        self.assertIn("already exists", r.data["detail"])


class MAREnclosureMergeTests(QABase):
    def _mar(self):
        from .models import Document
        return Document.objects.create(
            doc_type="MAR", ref="MAR-SJR-ENC", site=self.site,
            doc_date=date.today(), status="DRAFT", created_by=self.se)

    def _attach(self, doc, caption, name, data, ct):
        from django.core.files.base import ContentFile
        from .models import Attachment
        a = Attachment(document=doc, kind="ENCLOSURE", caption=caption,
                       file_name=name, content_type=ct)
        a.file.save(name, ContentFile(data), save=True)
        return a

    def test_enclosures_merge_after_the_form_with_dividers(self):
        import io
        try:
            import fitz
            from PIL import Image
        except Exception:
            self.skipTest("PyMuPDF/Pillow unavailable")
        from core import pdf
        doc = self._mar()
        p = fitz.open()
        p.new_page()
        p.new_page()                                      # a 2-page PDF TDS
        self._attach(doc, "Technical Data Sheet", "tds.pdf", p.tobytes(),
                     "application/pdf")
        p.close()
        im = Image.new("RGB", (400, 300), (210, 225, 240))
        b = io.BytesIO()
        im.save(b, "PNG")                                 # an image catalogue
        self._attach(doc, "Catalogue", "cat.png", b.getvalue(), "image/png")
        form = fitz.open()
        form.new_page()                                   # a 1-page "MAR form"
        merged = pdf.compile_enclosures(doc, form.tobytes())
        form.close()
        mp = fitz.open(stream=merged, filetype="pdf")
        # 1 form + (divider + 2-page pdf) + (divider + 1 image) = 6
        self.assertEqual(mp.page_count, 6)
        mp.close()

    def test_corrupt_enclosure_is_skipped_not_crashed(self):
        try:
            import fitz
        except Exception:
            self.skipTest("PyMuPDF unavailable")
        from core import pdf
        doc = self._mar()
        self._attach(doc, "Test Report", "bad.pdf",
                     b"not a real pdf at all", "application/pdf")
        form = fitz.open()
        form.new_page()
        merged = pdf.compile_enclosures(doc, form.tobytes())
        form.close()
        self.assertIsNotNone(merged)
        mp = fitz.open(stream=merged, filetype="pdf")
        self.assertGreaterEqual(mp.page_count, 2)   # form + divider, no crash
        mp.close()

    def test_no_enclosures_returns_input_unchanged(self):
        from core import pdf
        doc = self._mar()
        self.assertEqual(pdf.compile_enclosures(doc, b"%PDF-x"), b"%PDF-x")

    def test_oversized_image_enclosure_is_downsampled(self):
        import io
        try:
            import fitz
            from PIL import Image
        except Exception:
            self.skipTest("PyMuPDF/Pillow unavailable")
        from core import pdf
        doc = self._mar()
        im = Image.new("RGB", (3000, 2000), (180, 200, 220))
        b = io.BytesIO()
        im.save(b, "PNG")
        self._attach(doc, "Catalogue", "big.png", b.getvalue(), "image/png")
        form = fitz.open()
        form.new_page()
        merged = pdf.compile_enclosures(doc, form.tobytes())
        form.close()
        mp = fitz.open(stream=merged, filetype="pdf")
        sides = [max(mp.extract_image(img[0])["width"],
                     mp.extract_image(img[0])["height"])
                 for page in mp for img in page.get_images(full=True)]
        mp.close()
        self.assertTrue(sides)                       # the image is embedded
        self.assertLessEqual(max(sides), pdf._IMG_MAX_SIDE)   # capped


class SubmittalFamilyTests(QABase):
    """Shop Drawing (SD) + Method Statement (MS) — same workflow as the MAR."""

    def _make(self, doc_type, payload):
        self.client.force_authenticate(self.se)
        r = self.client.post("/api/v1/documents", {
            "doc_type": doc_type, "site_id": self.site.id, "payload": payload,
        }, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        return r.data

    def _lifecycle(self, doc_type, payload):
        ref = self._make(doc_type, payload)["ref"]
        self.assertTrue(ref.startswith(f"{doc_type}-SJR-"))   # per-site number
        self.act(ref, "submit")
        self.assertEqual(self.act(ref, "approve", user=self.pm).data["status"],
                         "PM_APPROVED")
        self.assertEqual(self.act(ref, "issue", user=self.se).data["status"],
                         "ISSUED")
        # client asks for a revision → new revision, same number, back to Draft
        r = self.act(ref, "record-result",
                     {"result": "REVISE_RESUBMIT", "reviewed_by": "K. Silva"},
                     user=self.se)
        self.assertEqual(r.data["status"], "REVISE_RESUBMIT")
        r = self.client.post(f"/api/v1/documents/{ref}/revisions")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data["ref"], ref)
        self.assertEqual(r.data["rev_label"], "R1")
        self.assertEqual(r.data["status"], "DRAFT")

    def test_shop_drawing_lifecycle(self):
        self._lifecycle("SD", {"drawing_title": "Villa roof truss layout",
                               "drawing_no": "ST-201", "discipline": "Structural",
                               "enclosures": {"shop_drawing": True}})

    def test_method_statement_lifecycle(self):
        self._lifecycle("MS", {"statement_title": "Concrete pour — raft",
                               "activity_scope": "Raft foundation pour",
                               "enclosures": {"method_statement": True}})

    def test_sd_ms_pdfs_render(self):
        from . import pdf
        from .models import Document
        for dt, pl in (("SD", {"drawing_title": "X", "drawing_no": "D1"}),
                       ("MS", {"statement_title": "Y"})):
            doc = Document.objects.get(ref=self._make(dt, pl)["ref"])
            out = pdf.document_pdf_bytes(doc, doc.current_revision)
            self.assertTrue(out and out[:4] == b"%PDF")
