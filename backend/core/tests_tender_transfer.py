"""Moving a tender to the sister company (owner 2026-12-15).

The two instances are two databases in production. Here one database plays
both: the bridge is replaced by calls straight into the receiving code, with
the package passed through JSON as it would be on the wire, so what is tested
is what crosses and what each side is left holding.
"""
import json
from decimal import Decimal
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.serializers.json import DjangoJSONEncoder
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from . import peer_auth, tender_transfer
from . import tenders as svc
from .models import (Attachment, AuditLog, BoqItemWorking, Document,
                     Notification,
                     Site, Tender, TenderIssue, TenderProvisionalItem,
                     TenderTransfer, User)
from .tests import make_user

D = Decimal
SECRET = "test-peer-secret-0123456789"
WHY = "The marine works are better offered from the marine company."


def _call(path, payload, timeout=60):
    if path.endswith("/sites"):
        return tender_transfer.sites_payload(), None
    if path.endswith("/receive"):
        return tender_transfer.receive(payload)
    if path.endswith("/package"):
        pkg, err = tender_transfer.package_for(payload)
        if err:
            return None, err
        return json.loads(json.dumps(pkg, cls=DjangoJSONEncoder)), None
    raise AssertionError(path)


def _fetch(path, payload, into, timeout=120):
    held, err = tender_transfer.file_for(payload)
    if err:
        return err
    with held.open("rb") as f:
        into.write(f.read())
    return None


def bridged(fn):
    fn = mock.patch.object(peer_auth, "fetch_peer_file", _fetch)(fn)
    return mock.patch.object(peer_auth, "call_peer", _call)(fn)


# One database cannot be without the site a tender is under, and "the other
# company has no such site" is the case to test. This bridge makes it so:
# what the other company says of its sites leaves KIH out, and while it
# receives, this company's KIH and the references drawn from it answer to
# another code — the package still carries them as KIH, as it would from a
# database of its own. Once the other company holds KIH they stay moved.
HELD = "KIH0"


def _hold(a, b):
    Site.objects.filter(code=a).update(code=b)
    for d in Document.objects.filter(site__code=b, ref__contains=f"-{a}-"):
        Document.objects.filter(pk=d.pk).update(
            ref=d.ref.replace(f"-{a}-", f"-{b}-"))


def _call_apart(path, payload, timeout=60):
    if path.endswith("/sites"):
        out = tender_transfer.sites_payload()
        out["sites"] = [s for s in out["sites"] if s["code"] != "KIH"]
        out["codes"] = [c for c in out["codes"] if c != "KIH"]
        return out, None
    if path.endswith("/receive"):
        _hold("KIH", HELD)
        answer, err = tender_transfer.receive(payload)
        if not Site.objects.filter(code="KIH").exists():
            _hold(HELD, "KIH")
        return answer, err
    pkg, err = _call(path, payload, timeout)
    if pkg and path.endswith("/package"):
        src = pkg["source"]
        src["site_code"] = src["site"]["code"] = "KIH"
        src["ref"] = src["ref"].replace(f"-{HELD}-", "-KIH-")
    return pkg, err


def apart(fn):
    fn = mock.patch.object(peer_auth, "fetch_peer_file", _fetch)(fn)
    return mock.patch.object(peer_auth, "call_peer", _call_apart)(fn)


@override_settings(PEER_AUTH_SECRET=SECRET, PEER_URL="http://peer/api/v1")
class TransferTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(code="KIH", name="Kihavah",
                                        status=Site.Status.ACTIVE)
        self.there = Site.objects.create(code="MRN", name="Marine jetty",
                                         status=Site.Status.ACTIVE)
        self.qs = make_user("tt_qs", User.Role.QS)
        self.director = make_user("tt_dir", User.Role.DIRECTOR)
        self.sig = make_user("tt_sig", User.Role.SIGNATORY)
        self.client = APIClient()
        self.client.force_authenticate(self.qs)
        self.t = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Sample Resort",
            "title": "Jetty repair", "payment_terms": "50% advance"},
            format="json").data
        self.url = f"/api/v1/tenders/{self.t['id']}"
        rows = [
            {"section": "Bill No. 01 - Piling", "description": "Piles",
             "unit": "no", "qty": "10", "unit_cost": "80",
             "rate_combined": "100"},
            {"section": "Bill No. 02 - Deck", "description": "Deck boards",
             "unit": "m2", "qty": "100", "unit_cost": "20",
             "rate_combined": "30"},
        ]
        r = self.client.post(f"{self.url}/boq/items", {"rows": rows},
                             format="json")
        assert r.status_code in (200, 201), r.data
        tender = self.tender()
        first = svc.boq_for(tender).items.filter(is_heading=False).first()
        BoqItemWorking.objects.create(
            item=first, sort_order=1, kind="MATERIAL", description="Timber",
            unit="no", qty_expr="=10", qty=D("10"), rate=D("80"),
            amount=D("800"))
        TenderProvisionalItem.objects.create(
            tender=tender, sort_order=1, label="Dredging", amount=D("500"))
        r = self.client.post(f"{self.url}/documents", {
            "file": SimpleUploadedFile("enquiry.pdf", b"%PDF-1.4 the enquiry",
                                       content_type="application/pdf"),
            "kind": "TENDER_ENQUIRY"}, format="multipart")
        assert r.status_code in (200, 201), r.data

    # ---- helpers -------------------------------------------------------

    def tender(self, pk=None):
        return Tender.objects.select_related("document").get(
            pk=pk or self.t["id"])

    def ask(self, **over):
        self.client.force_authenticate(self.qs)
        return self.client.post(f"{self.url}/transfer", {
            "site_code": "MRN", "reason": WHY, **over}, format="json")

    def decide(self, action, who=None, **body):
        tr = TenderTransfer.objects.filter(tender_id=self.t["id"],
                                           direction="OUT").first()
        self.client.force_authenticate(who or self.sig)
        return self.client.post(
            f"{self.url}/transfer/{tr.id}/{action}", body, format="json")

    def arrived(self):
        return Tender.objects.select_related("document").filter(
            document__site=self.there).first()

    def issue(self, value="4000"):
        self.client.force_authenticate(self.qs)
        r = self.client.post(f"{self.url}/send-for-approval",
                             {"value": value}, format="json")
        assert r.status_code == 200, r.data
        for who in (self.director, self.sig):
            self.client.force_authenticate(who)
            r = self.client.post(f"{self.url}/approve", {}, format="json")
            assert r.status_code == 200, r.data
        self.client.force_authenticate(self.qs)
        r = self.client.post(f"{self.url}/issue", {}, format="json")
        assert r.status_code == 200, r.data

    # ---- asking ----------------------------------------------------------

    @bridged
    def test_the_dialog_is_given_the_other_companys_sites(self):
        p = self.client.get(f"{self.url}/transfer").data
        self.assertIsNone(p["blocked"])
        self.assertIn("MRN", [s["code"] for s in p["sites"]])

    @override_settings(PEER_AUTH_SECRET="", PEER_URL="")
    def test_without_the_bridge_there_is_nothing_to_offer(self):
        p = self.client.get(f"{self.url}/transfer").data
        self.assertIn("not set up", p["blocked"])
        self.assertFalse(self.client.get(self.url).data["transfer"]["enabled"])

    @bridged
    def test_asking_tells_the_signatory_and_changes_nothing(self):
        r = self.ask()
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(self.tender().document.status, "DRAFT")
        self.assertEqual(r.data["transfer"]["pending"]["site_code"], "MRN")
        self.assertTrue(Notification.objects.filter(
            recipient=self.sig, title__contains="your decision").exists())
        self.assertEqual(self.ask().status_code, 400)        # one at a time

    @bridged
    def test_it_needs_a_reason_and_a_site_of_theirs(self):
        self.assertEqual(self.ask(reason="move").status_code, 400)
        r = self.ask(site_code="NOPE")
        self.assertEqual(r.status_code, 400)
        self.assertIn("opened there with the transfer", r.data["detail"])

    # ---- the decision is the signatory's --------------------------------

    @bridged
    def test_only_a_signatory_decides(self):
        self.ask()
        for who in (self.qs, self.director):
            r = self.decide("approve", who=who)
            self.assertEqual(r.status_code, 400)
            self.assertIn("signatory", r.data["detail"])
        self.assertEqual(self.tender().document.status, "DRAFT")
        self.assertIsNone(self.arrived())

    @bridged
    def test_a_signatory_can_decline_and_says_why(self):
        self.ask()
        self.assertEqual(self.decide("decline").status_code, 400)
        r = self.decide("decline", note="Keep it with Sand Planet.")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertIsNone(r.data["transfer"]["pending"])
        self.assertEqual(r.data["transfer"]["declined"]["note"],
                         "Keep it with Sand Planet.")
        self.assertEqual(self.tender().document.status, "DRAFT")
        self.assertEqual(self.ask().status_code, 201)        # and asked again

    @bridged
    def test_the_qs_team_can_cancel_a_request(self):
        self.ask()
        self.assertEqual(self.decide("cancel", who=self.qs).status_code, 200)
        self.assertFalse(TenderTransfer.objects.filter(
            status="REQUESTED").exists())

    # ---- what crosses ------------------------------------------------------

    @bridged
    def test_approval_moves_the_tender_whole_and_closes_this_one(self):
        self.ask()
        r = self.decide("approve")
        self.assertEqual(r.status_code, 200, r.data)
        src, new = self.tender(), self.arrived()
        self.assertEqual(src.document.status, "TRANSFERRED")
        self.assertIn(new.document.ref, src.lost_reason)
        self.assertEqual(r.data["moved"]["ref"], new.document.ref)
        # a tender of the other company's own: its reference, in pricing
        self.assertTrue(new.document.ref.startswith("TDR-MRN-"))
        self.assertEqual(new.document.status, "DRAFT")
        self.assertEqual(new.title, "Jetty repair")
        self.assertEqual(new.payment_terms, "50% advance")
        self.assertEqual(new.assigned_to_id, src.assigned_to_id)
        # the bill, the cost behind it and the workings
        a = list(svc.boq_for(src).items.order_by("sort_order", "id"))
        b = list(svc.boq_for(new).items.order_by("sort_order", "id"))
        self.assertEqual(
            [(i.description, i.qty, i.unit_cost, i.amount) for i in a],
            [(i.description, i.qty, i.unit_cost, i.amount) for i in b])
        self.assertFalse({i.id for i in a} & {i.id for i in b})
        w = BoqItemWorking.objects.get(item__boq__tender=new)
        self.assertEqual((w.description, w.amount), ("Timber", D("800")))
        self.assertEqual(
            list(new.provisional_items.values_list("label", "amount")),
            [("Dredging", D("500"))])
        # the document, with its content, filed under the new reference
        att = Attachment.objects.get(document=new.document,
                                     kind="TENDER_ENQUIRY")
        with att.file.open("rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4 the enquiry")
        self.assertIn(new.document.ref, att.file.name)
        # a record on each side, and in each trail
        out = TenderTransfer.objects.get(tender=src, direction="OUT")
        got = TenderTransfer.objects.get(tender=new, direction="IN")
        self.assertEqual((out.status, out.peer_ref, out.decided_by),
                         ("DONE", new.document.ref, self.sig))
        self.assertEqual((got.peer_ref, got.site_code),
                         (src.document.ref, "KIH"))
        self.assertTrue(AuditLog.objects.filter(
            entity_id=src.id, event="TENDER_TRANSFERRED").exists())
        self.assertTrue(AuditLog.objects.filter(
            entity_id=new.id, event="TENDER_TRANSFERRED_IN").exists())

    @bridged
    def test_a_tender_still_being_priced_goes_on_at_its_revision(self):
        self.ask()
        self.decide("approve")
        new = self.arrived()
        revs = list(new.document.revisions.order_by("id"))
        self.assertEqual([r.rev_label for r in revs], ["R0"])
        self.assertIsNone(revs[0].issued_at)
        self.assertEqual(new.document.current_revision, revs[0])

    @bridged
    def test_an_issued_revision_crosses_as_a_read_only_record(self):
        self.issue()
        src = self.tender()
        self.assertEqual(src.document.status, "ISSUED")
        self.ask()
        r = self.decide("approve")
        self.assertEqual(r.status_code, 200, r.data)
        new = self.arrived()
        revs = list(new.document.revisions.order_by("id"))
        self.assertEqual([r.rev_label for r in revs], ["R0", "R1"])
        # R0 is what the other company sent: issued, and said to be theirs
        self.assertIsNotNone(revs[0].issued_at)
        self.assertEqual(revs[0].payload["transferred_from"]["ref"],
                         src.document.ref)
        self.assertTrue(TenderIssue.objects.filter(
            tender=new, revision=revs[0]).exists())
        # R1 is this company's to price: not issued, nothing submitted
        self.assertIsNone(revs[1].issued_at)
        self.assertEqual(new.document.current_revision, revs[1])
        self.assertIn(src.document.ref, revs[1].payload["note"])
        self.assertEqual(new.document.status, "DRAFT")
        self.assertIsNone(new.value_submitted)
        self.assertIsNone(new.submitted_at)
        self.assertFalse(svc.cleared_for_issue(new))
        # and the screen is told which is which
        self.client.force_authenticate(self.qs)
        shown = self.client.get(f"/api/v1/tenders/{new.id}").data
        self.assertTrue(shown["revisions"][0]["from_company"])
        self.assertIsNone(shown["revisions"][1]["from_company"])
        self.assertEqual(shown["transfer"]["received"]["ref"],
                         src.document.ref)

    # ---- when it does not go through ------------------------------------

    @bridged
    def test_a_file_that_cannot_be_copied_leaves_both_sides_as_they_were(self):
        self.ask()
        with mock.patch.object(peer_auth, "fetch_peer_file",
                               lambda *a, **k: "could not be reached"):
            r = self.decide("approve")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.tender().document.status, "DRAFT")
        self.assertIsNone(self.arrived())
        tr = TenderTransfer.objects.get(direction="OUT")
        self.assertEqual(tr.status, "REQUESTED")             # approve again
        self.assertIn("enquiry.pdf", tr.error)
        self.assertEqual(self.decide("approve").status_code, 200)
        self.assertEqual(self.tender().document.status, "TRANSFERRED")

    @bridged
    def test_a_site_the_other_company_does_not_have(self):
        self.ask()
        self.there.code = "GONE"
        self.there.save()
        r = self.decide("approve")
        self.assertEqual(r.status_code, 400)
        self.assertIn("no site MRN", r.data["detail"])
        self.assertEqual(self.tender().document.status, "DRAFT")

    # ---- opening the tender's own site there ----------------------------

    def describe_site(self):
        Site.objects.filter(pk=self.site.pk).update(
            scope="Jetty and arrival pavilion", client_name="Sample Resort",
            client_address="Baa Atoll", client_tin="1234567GST501",
            client_contact="Ms Client", client_email="client@example.com",
            consultant_name="Sample Consultants", vo_billing="SEPARATE",
            working_hours_from="06:30", working_hours_to="17:00",
            working_days=[1, 2, 3, 4], late_after_min=10,
            contract_value=D("250000"), award_date="2026-01-05",
            start_date="2026-02-01", duration_days=120)

    def opened(self):
        return Site.objects.filter(code="KIH").exclude(pk=self.site.pk).first()

    @apart
    def test_the_dialog_offers_to_open_the_tenders_own_site(self):
        p = self.client.get(f"{self.url}/transfer").data
        self.assertTrue(p["can_open_site"])
        self.assertEqual(p["site"]["code"], "KIH")
        self.assertNotIn("KIH", [s["code"] for s in p["sites"]])

    @bridged
    def test_a_site_they_have_is_picked_not_opened(self):
        p = self.client.get(f"{self.url}/transfer").data
        self.assertFalse(p["can_open_site"])
        self.assertEqual(p["site_note"], "")
        r = self.ask(open_site=True)
        self.assertEqual(r.status_code, 400)
        self.assertIn("already has site KIH", r.data["detail"])

    @bridged
    def test_a_code_held_by_a_closed_site_is_not_opened_again(self):
        Site.objects.filter(pk=self.site.pk).update(status=Site.Status.CLOSED)
        p = self.client.get(f"{self.url}/transfer").data
        self.assertFalse(p["can_open_site"])
        self.assertIn("closed", p["site_note"])
        r = self.ask(open_site=True)
        self.assertEqual(r.status_code, 400)
        self.assertIn("closed", r.data["detail"])

    @apart
    def test_head_office_is_not_opened_in_the_other_company(self):
        Site.objects.filter(pk=self.site.pk).update(is_head_office=True)
        p = self.client.get(f"{self.url}/transfer").data
        self.assertFalse(p["can_open_site"])
        r = self.ask(open_site=True)
        self.assertEqual(r.status_code, 400)
        self.assertIn("Head office", r.data["detail"])
        self.assertFalse(TenderTransfer.objects.exists())

    @apart
    def test_approval_opens_the_site_there_and_the_tender_under_it(self):
        self.describe_site()
        r = self.ask(open_site=True, site_code="")
        self.assertEqual(r.status_code, 201, r.data)
        pending = r.data["transfer"]["pending"]
        self.assertEqual(pending["site_code"], "KIH")
        self.assertTrue(pending["open_site"])
        self.assertTrue(Notification.objects.filter(
            recipient=self.sig, body__contains="open site KIH").exists())
        self.assertIsNone(self.opened())                # nothing until decided
        r = self.decide("approve")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertTrue(r.data["moved"]["site_opened"])
        self.assertTrue(r.data["transfer"]["sent"]["site_opened"])
        new = self.opened()
        self.assertIsNotNone(new)
        # the place, the client and the hours it keeps
        self.assertEqual(new.status, Site.Status.TENDERING)
        self.assertEqual(new.name, "Kihavah")
        self.assertEqual(new.scope, "Jetty and arrival pavilion")
        self.assertEqual(new.client_name, "Sample Resort")
        self.assertEqual(new.client_tin, "1234567GST501")
        self.assertEqual(new.client_email, "client@example.com")
        self.assertEqual(new.consultant_name, "Sample Consultants")
        self.assertEqual(new.vo_billing, "SEPARATE")
        self.assertEqual(str(new.working_hours_from)[:5], "06:30")
        self.assertEqual(str(new.working_hours_to)[:5], "17:00")
        self.assertEqual(new.working_days, [1, 2, 3, 4])
        self.assertEqual(new.late_after_min, 10)
        # not what this company agreed or did there
        self.assertIsNone(new.contract_value)
        self.assertIsNone(new.award_date)
        self.assertIsNone(new.start_date)
        self.assertIsNone(new.duration_days)
        self.assertFalse(new.is_head_office)
        self.assertEqual(new.current_pms(), [])
        log = AuditLog.objects.get(entity="site", entity_id=new.id,
                                   event="SITE_CREATED")
        self.assertEqual(log.actor, self.sig)
        self.assertEqual(log.detail["with_tender"], self.t["ref"])
        # the tender, under it
        moved = Tender.objects.select_related("document").get(
            document__site=new)
        self.assertTrue(moved.document.ref.startswith("TDR-KIH-"))
        self.assertEqual(self.tender().document.status, "TRANSFERRED")
        self.client.force_authenticate(self.qs)
        got = self.client.get(f"/api/v1/tenders/{moved.id}").data
        self.assertTrue(got["transfer"]["received"]["site_opened"])

    @apart
    def test_a_transfer_that_fails_leaves_no_site_behind(self):
        self.ask(open_site=True)
        sites = Site.objects.count()
        with mock.patch.object(peer_auth, "fetch_peer_file",
                               lambda *a, **k: "could not be reached"):
            r = self.decide("approve")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Site.objects.count(), sites)
        self.assertIsNone(self.opened())
        self.assertFalse(AuditLog.objects.filter(
            entity="site", event="SITE_CREATED").exists())
        self.assertEqual(self.tender().document.status, "DRAFT")
        # approved again, it opens the site and goes
        self.assertEqual(self.decide("approve").status_code, 200)
        self.assertIsNotNone(self.opened())

    @bridged
    def test_a_site_opened_there_meanwhile_is_the_one_used(self):
        self.ask()
        tr = TenderTransfer.objects.get(direction="OUT")
        tr.status = "SENDING"
        tr.save()
        sites = Site.objects.count()
        got, err = tender_transfer.receive({
            "tender_id": self.t["id"], "transfer_id": tr.id,
            "site_code": "MRN", "open_site": True, "reason": WHY,
            "actor": peer_auth._profile(self.sig)})
        self.assertIsNone(err)
        self.assertFalse(got["site_opened"])
        self.assertEqual(Site.objects.count(), sites)
        self.assertEqual(self.arrived().document.site, self.there)

    @bridged
    def test_an_answer_lost_on_the_way_back_does_not_open_it_twice(self):
        self.ask()
        tr = TenderTransfer.objects.get(direction="OUT")
        tr.status = "SENDING"
        tr.save()
        ask = {"tender_id": self.t["id"], "transfer_id": tr.id,
               "site_code": "MRN", "reason": WHY,
               "actor": peer_auth._profile(self.sig)}
        one, err = tender_transfer.receive(ask)
        self.assertIsNone(err)
        two, err = tender_transfer.receive(ask)
        self.assertIsNone(err)
        self.assertEqual(one["ref"], two["ref"])
        self.assertEqual(Tender.objects.filter(
            document__site=self.there).count(), 1)

    @bridged
    def test_a_closed_tender_is_not_transferred(self):
        self.client.post(f"{self.url}/outcome", {
            "outcome": "WITHDRAWN", "reason": "Not offering"}, format="json")
        if self.tender().document.status == "DRAFT":      # endpoint differs
            doc = self.tender().document
            doc.status = "WITHDRAWN"
            doc.save()
        r = self.ask()
        self.assertEqual(r.status_code, 400)
        self.assertIn("closed", r.data["detail"])

    # ---- the door between the two ------------------------------------------

    def test_the_peer_endpoints_answer_only_a_signed_request(self):
        anon = APIClient()
        for path in ("sites", "receive", "package", "file"):
            r = anon.post(f"/api/v1/peer/tender-transfer/{path}", {},
                          format="json")
            self.assertEqual(r.status_code, 403, path)

    def test_a_package_is_given_only_while_a_transfer_is_under_way(self):
        body = json.dumps({"tender_id": self.t["id"],
                           "transfer_id": 1}).encode()
        r = APIClient().post(
            "/api/v1/peer/tender-transfer/package", body,
            content_type="application/json",
            HTTP_X_PEER_SIGNATURE=peer_auth.sign_body(body))
        self.assertEqual(r.status_code, 404)
