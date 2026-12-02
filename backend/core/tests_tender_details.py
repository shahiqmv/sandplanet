"""A tender's own details, and the site it is under (owner 2026-12-02).
They were typed once when the tender was opened, with no way to put a wrong
one right; the Director or Admin now can."""
from .models import AuditLog, Comment, DocCounter, Document, Site
from .tests import make_user
from .tests_tender_dual import DualOfferBase
from .models import User


class TenderDetailTests(DualOfferBase):
    def setUp(self):
        super().setUp()
        self.tid = self.t["id"]
        self.other = Site.objects.create(code="RNH", name="Rannalhi",
                                         status=Site.Status.ACTIVE)

    def as_director(self):
        self.client.force_authenticate(self.director)

    def move(self, site, tid=None):
        return self.client.post(f"/api/v1/tenders/{tid or self.tid}/move",
                                {"site_id": site.id}, format="json")

    # ---- the details ------------------------------------------------------

    def test_the_qs_does_not_change_the_title_or_the_client(self):
        for body in ({"title": "Roof replacement"},
                     {"client_name": "Someone Else"},
                     {"due_date": "2027-01-15"}):
            with self.subTest(body=body):
                r = self.patch(body)
                self.assertEqual(r.status_code, 400)
                self.assertIn("Director or Admin", r.data["detail"])
        self.assertEqual(self.tender().title, "Water villa upgrade")

    def test_the_qs_still_edits_the_terms(self):
        """...and a screen that sends the details back unchanged with them
        is not refused for it."""
        r = self.patch({"validity_days": 45, "title": "Water villa upgrade",
                        "client_name": "Adaaran"})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.tender().validity_days, 45)

    def test_the_director_puts_the_details_right(self):
        self.as_director()
        r = self.patch({"title": " Main restaurant roof replacement ",
                        "client_name": "Aitken Spence Hotels",
                        "client_contact": "The engineer",
                        "scope": "Roof only",
                        "enquiry_date": "2026-11-20",
                        "due_date": "2026-12-20"})
        self.assertEqual(r.status_code, 200, r.data)
        t = self.tender()
        self.assertEqual((t.title, t.client_name, t.client_contact, t.scope,
                          str(t.enquiry_date), str(t.due_date)),
                         ("Main restaurant roof replacement",
                          "Aitken Spence Hotels", "The engineer", "Roof only",
                          "2026-11-20", "2026-12-20"))
        a = AuditLog.objects.get(entity="tender", entity_id=self.tid,
                                 event="TENDER_DETAILS_CHANGED")
        self.assertEqual(a.actor, self.director)
        self.assertEqual(a.detail["changed"]["title"],
                         ["Water villa upgrade",
                          "Main restaurant roof replacement"])
        self.assertEqual(a.detail["changed"]["scope"], "edited")
        # a date can be taken off again
        self.assertEqual(self.patch({"due_date": ""}).status_code, 200)
        self.assertIsNone(self.tender().due_date)

    def test_a_tender_needs_its_title(self):
        self.as_director()
        r = self.patch({"title": "  "})
        self.assertEqual(r.status_code, 400)
        self.assertIn("client and a title", r.data["detail"])

    def test_what_prints_on_the_offer_waits_for_draft(self):
        """Once it has gone up, the document the approvers read is the one
        that goes out: the title, client and scope change only in draft.
        The dates and the contact are ours and stay open."""
        self.price()
        self.client.post(f"/api/v1/tenders/{self.tid}/send-for-approval",
                         {"value": "11080.69"}, format="json")
        self.as_director()
        r = self.patch({"title": "Something else"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("return it to draft", r.data["detail"])
        r = self.patch({"due_date": "2027-02-01",
                        "client_contact": "New contact"})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(str(self.tender().due_date), "2027-02-01")
        # returned, it can be changed
        self.client.post(f"/api/v1/tenders/{self.tid}/return",
                         {"comment": "wrong title"}, format="json")
        self.assertEqual(self.patch({"title": "Something else"}).status_code,
                         200)

    # ---- the site ---------------------------------------------------------

    def test_a_draft_moves_to_its_own_site_and_takes_a_number_there(self):
        old = self.t["ref"]
        Comment.objects.create(thread=f"ref:{old}", author=self.qs,
                               body="which resort is this for?")
        self.as_director()
        r = self.move(self.other)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual((r.data["ref"], r.data["site_code"]),
                         ("TDR-RNH-001", "RNH"))
        self.assertFalse(Document.objects.filter(ref=old).exists())
        # its discussion came with it
        self.assertTrue(Comment.objects.filter(
            thread="ref:TDR-RNH-001").exists())
        a = AuditLog.objects.get(entity="tender", entity_id=self.tid,
                                 event="TENDER_MOVED")
        self.assertEqual((a.detail["was"], a.detail["was_site"],
                          a.detail["site"]), (old, "ACR", "RNH"))
        # the old number is retired: the next tender there does not get it
        self.client.force_authenticate(self.qs)
        nxt = self.open()
        self.assertNotEqual(nxt["ref"], old)
        self.assertEqual(DocCounter.objects.get(doc_type="TDR",
                                                site=self.site).last_no, 2)

    def test_who_moves_it_and_when(self):
        r = self.move(self.other)                    # the QS
        self.assertEqual(r.status_code, 400)
        self.assertIn("Director or Admin", r.data["detail"])
        self.as_director()
        r = self.move(self.site)
        self.assertIn("already under ACR", r.data["detail"])
        r = self.client.post(f"/api/v1/tenders/{self.tid}/move", {},
                             format="json")
        self.assertIn("Pick the site", r.data["detail"])
        # gone up for approval: its reference is fixed
        self.client.force_authenticate(self.qs)
        self.price()
        self.client.post(f"/api/v1/tenders/{self.tid}/send-for-approval",
                         {"value": "11080.69"}, format="json")
        self.as_director()
        r = self.move(self.other)
        self.assertEqual(r.status_code, 400)
        self.assertIn("only while it is in draft", r.data["detail"])
        self.assertEqual(self.tender().document.site, self.site)

    def test_a_reference_the_client_has_seen_stays(self):
        act = lambda a, d=None: self.client.post(       # noqa: E731
            f"/api/v1/tenders/{self.tid}/{a}", d or {}, format="json")
        qid = act("query", {"subject": "Piling"}).data["queries"][0]["id"]
        act("query-question", {"query_id": qid, "question": "Whose crane?"})
        self.assertEqual(act("query-issue", {"query_id": qid}).status_code,
                         200)
        self.as_director()
        r = self.move(self.other)
        self.assertEqual(r.status_code, 400)
        self.assertIn("already gone to the client", r.data["detail"])

    def test_admin_may_do_both(self):
        self.client.force_authenticate(make_user("td_admin", User.Role.ADMIN))
        self.assertEqual(self.patch({"title": "Renamed"}).status_code, 200)
        self.assertEqual(self.move(self.other).status_code, 200)


class WithdrawAndReopenTests(DualOfferBase):
    """Withdrawing closes a tender. It was one click with nothing asked,
    and a tender still being priced was withdrawn by mistake (owner
    2026-12-02): it now has to be said why, and the Director can take a
    mistaken one back."""

    def setUp(self):
        super().setUp()
        self.tid = self.t["id"]

    def act(self, action, data=None, user=None):
        self.client.force_authenticate(user or self.qs)
        return self.client.post(f"/api/v1/tenders/{self.tid}/{action}",
                                data or {}, format="json")

    def status(self):
        return self.tender().document.status

    def test_withdrawing_has_to_say_why(self):
        r = self.act("withdrawn")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Say why", r.data["detail"])
        self.assertEqual(self.status(), "DRAFT")
        r = self.act("withdrawn", {"lost_reason": "  "})
        self.assertEqual(r.status_code, 400)
        r = self.act("withdrawn", {"lost_reason": "Client shelved the job"})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.status(), "WITHDRAWN")
        a = AuditLog.objects.get(entity="tender", entity_id=self.tid,
                                 event="TENDER_WITHDRAWN")
        self.assertEqual((a.from_state, a.to_state, a.detail["reason"]),
                         ("DRAFT", "WITHDRAWN", "Client shelved the job"))

    def test_the_director_takes_a_mistaken_withdrawal_back(self):
        self.price()
        self.act("withdrawn", {"lost_reason": "wrong button"})
        bill = self.tender().boq.items.count()
        r = self.act("reopen", {"comment": "withdrawn by mistake"})   # the QS
        self.assertEqual(r.status_code, 400)
        self.assertIn("Director or Admin", r.data["detail"])
        r = self.act("reopen", {}, self.director)
        self.assertIn("Say why", r.data["detail"])
        r = self.act("reopen", {"comment": "withdrawn by mistake"},
                     self.director)
        self.assertEqual(r.status_code, 200, r.data)
        t = self.tender()
        self.assertEqual((t.document.status, t.outcome_date, t.lost_reason),
                         ("DRAFT", None, ""))
        self.assertEqual(t.boq.items.count(), bill)       # nothing else moved
        a = AuditLog.objects.get(entity="tender", entity_id=self.tid,
                                 event="TENDER_REOPENED")
        self.assertEqual((a.from_state, a.to_state), ("WITHDRAWN", "DRAFT"))
        # ...and it is a working tender again
        self.assertEqual(self.patch({"validity_days": 60}).status_code, 200)

    def test_one_already_with_the_client_goes_back_to_the_client(self):
        self.price()
        self.clear(self.tid, "11080.69")
        r = self.act("issue", {"submitted_on": "2026-11-20"})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.status(), "ISSUED")
        self.act("lost", {"lost_reason": "price", "lost_to": "Another firm"})
        self.assertEqual(self.status(), "LOST")
        r = self.act("reopen", {"comment": "recorded on the wrong tender"},
                     self.director)
        self.assertEqual(r.status_code, 200, r.data)
        t = self.tender()
        self.assertEqual((t.document.status, t.lost_to), ("ISSUED", ""))

    def test_an_open_tender_is_not_reopened(self):
        r = self.act("reopen", {"comment": "x"}, self.director)
        self.assertEqual(r.status_code, 400)
        self.assertIn("is open", r.data["detail"])
