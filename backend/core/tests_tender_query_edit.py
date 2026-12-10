"""Putting a tender query sheet right (owner 2026-12-10).

A sheet was final once issued, and even a draft could only be added to: a
sheet that went out with a slip in it could not be corrected, and a question
that should not have been asked could not be taken off. A sheet that has not
gone can now be edited freely; one that has can be taken back, corrected and
issued again — marked as a revision, because the client may hold the first.
"""
from django.test import TestCase
from rest_framework.test import APIClient

from .models import AuditLog, Site, TenderFlag, TenderQuery, User
from .tests import make_user


class QueryEditTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(code="HDR", name="Hudhuranfushi",
                                        status=Site.Status.ACTIVE)
        self.qs = make_user("qe_qs", User.Role.QS)
        self.client = APIClient()
        self.client.force_authenticate(self.qs)
        self.t = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Sample Resort",
            "title": "Dive centre lounge"}, format="json").data
        q = self.act("query", {"subject": "Roof"}).data["queries"][0]
        self.qid = q["id"]
        for text in ("1.Specs - send the specifications", "Ground water?",
                     "Which tank connections are live?"):
            self.act("query-question", {"query_id": self.qid,
                                        "question": text})

    def act(self, action, data=None):
        return self.client.post(f"/api/v1/tenders/{self.t['id']}/{action}",
                                data or {}, format="json")

    def sheet(self, r=None):
        r = r or self.client.get(f"/api/v1/tenders/{self.t['id']}")
        return r.data["queries"][0]

    def item(self, n):
        return self.sheet()["items"][n - 1]

    # ---- before it goes ------------------------------------------------

    def test_a_question_is_reworded_before_it_goes(self):
        r = self.act("query-question-edit", {
            "query_id": self.qid, "item_id": self.item(1)["id"],
            "question": "Please send the specifications.",
            "reference": "Dwg A-201"})
        self.assertEqual(r.status_code, 200, r.data)
        first = self.sheet(r)["items"][0]
        self.assertEqual((first["question"], first["reference"]),
                         ("Please send the specifications.", "Dwg A-201"))
        r = self.act("query-question-edit", {
            "query_id": self.qid, "item_id": first["id"], "question": " "})
        self.assertEqual(r.status_code, 400)

    def test_a_question_taken_off_closes_the_gap(self):
        r = self.act("query-question-remove", {
            "query_id": self.qid, "item_id": self.item(2)["id"]})
        self.assertEqual(r.status_code, 200, r.data)
        items = self.sheet(r)["items"]
        self.assertEqual([i["number"] for i in items], [1, 2])
        self.assertEqual(items[1]["question"],
                         "Which tank connections are live?")
        # and the next one added follows on
        r = self.act("query-question", {"query_id": self.qid,
                                        "question": "Working hours?"})
        self.assertEqual(self.sheet(r)["items"][-1]["number"], 3)

    def test_the_subject_is_changed_and_an_unsent_sheet_deleted(self):
        r = self.act("query-edit", {"query_id": self.qid,
                                    "subject": "Roof and glazing"})
        self.assertEqual(self.sheet(r)["subject"], "Roof and glazing")
        self.assertFalse(self.sheet(r)["sent_before"])
        r = self.act("query-remove", {"query_id": self.qid})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["queries"], [])
        self.assertTrue(AuditLog.objects.filter(
            event="TENDER_QUERY_REMOVED").exists())

    # ---- once it has gone ----------------------------------------------

    def test_an_issued_sheet_is_fixed_until_it_is_taken_back(self):
        self.act("query-issue", {"query_id": self.qid})
        first = self.item(1)["id"]
        for action, data in (
                ("query-question-edit", {"item_id": first, "question": "X?"}),
                ("query-question-remove", {"item_id": first}),
                ("query-edit", {"subject": "Other"}),
                ("query-remove", {})):
            r = self.act(action, {"query_id": self.qid, **data})
            self.assertEqual(r.status_code, 400, action)
        self.assertEqual(len(self.sheet()["items"]), 3)

    def test_taken_back_corrected_and_issued_again_as_a_revision(self):
        r = self.act("query-issue", {"query_id": self.qid})
        s = self.sheet(r)
        self.assertEqual((s["cited_ref"], s["revision"]),
                         ("TDR-HDR-001-TQ01", 0))
        r = self.act("query-take-back", {"query_id": self.qid})
        self.assertEqual(r.status_code, 200, r.data)
        s = self.sheet(r)
        self.assertEqual((s["issued"], s["sent_before"], s["revision"]),
                         (False, True, 1))
        # corrected: one reworded, one removed, one added
        self.act("query-question-edit", {
            "query_id": self.qid, "item_id": s["items"][0]["id"],
            "question": "Please send the specifications."})
        self.act("query-question-remove", {
            "query_id": self.qid, "item_id": s["items"][1]["id"]})
        self.act("query-question", {"query_id": self.qid,
                                    "question": "Noise limits?"})
        r = self.act("query-issue", {"query_id": self.qid})
        s = self.sheet(r)
        self.assertEqual((s["issued"], s["cited_ref"]),
                         (True, "TDR-HDR-001-TQ01 Rev 1"))
        self.assertEqual([i["number"] for i in s["items"]], [1, 2, 3])
        # the sheet prints its revision
        from . import tenders as svc
        self.assertEqual(
            svc.query_context(TenderQuery.objects.get(pk=self.qid))["ref"],
            "TDR-HDR-001-TQ01 Rev 1")
        self.assertTrue(AuditLog.objects.filter(
            event="TENDER_QUERY_TAKEN_BACK").exists())

    def test_a_sheet_the_client_has_had_is_never_deleted(self):
        self.act("query-issue", {"query_id": self.qid})
        self.act("query-take-back", {"query_id": self.qid})
        r = self.act("query-remove", {"query_id": self.qid})
        self.assertEqual(r.status_code, 400)
        self.assertIn("stays on the record", r.data["detail"])

    def test_what_the_client_answered_keeps_its_wording(self):
        self.act("query-issue", {"query_id": self.qid})
        answered = self.item(1)["id"]
        self.act("query-answer", {"query_id": self.qid, "item_id": answered,
                                  "answer": "Attached."})
        self.act("query-take-back", {"query_id": self.qid})
        for action in ("query-question-edit", "query-question-remove"):
            r = self.act(action, {"query_id": self.qid, "item_id": answered,
                                  "question": "Changed?"})
            self.assertEqual(r.status_code, 400, action)
            self.assertIn("has answered", r.data["detail"])
        # the unanswered ones can still be corrected
        r = self.act("query-question-remove", {
            "query_id": self.qid, "item_id": self.item(2)["id"]})
        self.assertEqual(r.status_code, 200, r.data)
        # and a mistyped answer is corrected by recording it again
        r = self.act("query-answer", {"query_id": self.qid,
                                      "item_id": answered,
                                      "answer": "Attached, rev B."})
        self.assertEqual(self.sheet(r)["items"][0]["answer"],
                         "Attached, rev B.")

    def test_only_an_issued_sheet_is_taken_back(self):
        r = self.act("query-take-back", {"query_id": self.qid})
        self.assertEqual(r.status_code, 400)

    def test_a_bill_check_point_is_open_again_when_its_question_goes(self):
        from .models import Tender
        t = Tender.objects.get(pk=self.t["id"])
        item_id = self.item(3)["id"]
        f = TenderFlag.objects.create(
            tender=t, source="RULE", key="K", kind="NO_COST",
            title="Asked of the client", status="ACCEPTED",
            query_item_id=item_id)
        self.act("query-question-remove", {"query_id": self.qid,
                                           "item_id": item_id})
        f.refresh_from_db()
        self.assertEqual((f.status, f.query_item_id), ("OPEN", None))
