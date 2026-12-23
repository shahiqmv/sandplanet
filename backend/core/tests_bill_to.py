"""A project billed to another site's client (owner 2026-12-23): one job done
on one island under two letters of award, one from each island's company.
The work and its cost stay where they are; the invoice, the money owed, the
receipt, the statement and the GST return follow the company billed."""
from datetime import date
from decimal import Decimal as D

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from . import billing, commercial, gst_return, receivables
from .manual_invoices import manual_invoice_pdf_context as invoice_context
from .models import (AuditLog, Boq, CompanyBankAccount, ManualInvoice,
                     ProgressClaim, Project, Site, User)
from .tests import make_user
from .tests_posting import ON, PostingBase

HERE = "Northwind Resorts Pvt Ltd"
THERE = "Southbank Villas Pvt Ltd"


class BillToTests(TestCase):
    def setUp(self):
        self.wks = Site.objects.create(
            code="WKS", name="Workshop Island", status=Site.Status.ACTIVE,
            client_name=HERE, client_address="1 North Quay",
            client_tin="1000001GST501")
        self.isl = Site.objects.create(
            code="ISL", name="Other Island", status=Site.Status.ACTIVE,
            client_name=THERE, client_address="9 South Quay",
            client_tin="1000002GST501")
        self.bare = Site.objects.create(
            code="NEW", name="No Client Yet", status=Site.Status.ACTIVE)
        Site.objects.create(code="MLE", name="Head Office",
                            status=Site.Status.ACTIVE, is_head_office=True,
                            client_name="Ourselves")
        terms = dict(contract_value="10000", advance_payment_pct="20",
                     output_gst_pct="8", client_credit_days=30)
        self.own = Project.objects.create(
            site=self.wks, code="FURN-A", title="Furniture, this island",
            **terms)
        self.other = Project.objects.create(
            site=self.wks, code="FURN-B", title="Furniture, the other island",
            bill_to_site=self.isl, **terms)
        self.qs = make_user("qs1", User.Role.QS)
        self.director = make_user("dir1", User.Role.DIRECTOR)
        self.fin = make_user("fin1", User.Role.FINANCE)
        self.pm = make_user("pm1", User.Role.PM, site=self.wks)
        self.bank = CompanyBankAccount.objects.create(
            label="BML USD", bank_name="Bank of Maldives", currency="USD")
        self.client = APIClient()
        self.client.force_authenticate(self.qs)

    def _invoice(self, project):
        """An advance claim, submitted and certified: a tax invoice."""
        self.client.force_authenticate(self.qs)
        r = self.client.post(f"/api/v1/projects/{project.id}/claims/create",
                             {"claim_type": "ADVANCE"}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        cid = r.data["claims"][-1]["id"]
        self.client.post(f"/api/v1/claims/{cid}/status",
                         {"status": "SUBMITTED"}, format="json")
        self.client.force_authenticate(self.director)
        self.client.post(f"/api/v1/claims/{cid}/status",
                         {"status": "CERTIFIED"}, format="json")
        self.client.force_authenticate(self.qs)
        return ProgressClaim.objects.get(pk=cid)

    def _patch(self, project, user, **body):
        self.client.force_authenticate(user)
        return self.client.patch(f"/api/v1/projects/{project.id}", body,
                                 format="json")

    # ---- what the client is sent ----------------------------------------
    def test_the_invoice_names_the_company_billed(self):
        c = self._invoice(self.other)
        emp = commercial.invoice_pdf_context(c)["employer"]
        self.assertEqual((emp["name"], emp["address"], emp["tin"]),
                         (THERE, "9 South Quay", "1000002GST501"))
        # … and the project beside it, on the same site, its own
        emp = commercial.invoice_pdf_context(self._invoice(self.own))[
            "employer"]
        self.assertEqual((emp["name"], emp["tin"]), (HERE, "1000001GST501"))
        self.client.force_authenticate(self.qs)
        r = self.client.get(f"/api/v1/claims/{c.id}/invoice.pdf")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")

    def test_a_manual_invoice_names_it_too(self):
        mi = ManualInvoice.objects.create(
            project=self.other, origin="ISSUED", invoice_no="INV-T-0001",
            invoice_date=date(2026, 8, 5), currency="USD", gst_pct=D("8"),
            net_amount=D("1000"), gst_amount=D("80"), amount=D("1080"),
            status="APPROVED", created_by=self.qs)
        self.assertEqual(invoice_context(mi)["employer"]["name"], THERE)
        rows = receivables.invoice_rows(site_id=self.isl.id)
        self.assertEqual([r["invoice_no"] for r in rows], ["INV-T-0001"])
        self.assertEqual(receivables.invoice_rows(site_id=self.wks.id), [])

    # ---- where the money is owed -----------------------------------------
    def test_the_money_is_owed_by_the_company_billed(self):
        a, b = self._invoice(self.own), self._invoice(self.other)
        by_client = {c["client"]: c for c in receivables.aging()["clients"]}
        self.assertEqual(sorted(by_client), [HERE, THERE])
        self.assertEqual((by_client[THERE]["site_code"],
                          float(by_client[THERE]["total"])), ("ISL", 2160.0))
        self.assertEqual(float(by_client[HERE]["total"]), 2160.0)
        accounts = {x["client"]: x for x in receivables.client_accounts()}
        self.assertEqual(accounts[THERE]["invoices"], 1)
        # each statement carries its own invoice and not the other's
        there = receivables.client_statement(self.isl)
        self.assertEqual((there["client"], there["client_address"],
                          [r["ref"] for r in there["rows"]]),
                         (THERE, "9 South Quay", [b.invoice_no]))
        here = receivables.client_statement(self.wks)
        self.assertEqual([r["ref"] for r in here["rows"]], [a.invoice_no])
        # the row still says where the work is
        row = receivables.invoice_rows(site_id=self.isl.id)[0]
        self.assertEqual((row["project_code"], row["project_site_code"]),
                         ("FURN-B", "WKS"))
        d = receivables.invoice_detail("CLAIM", b.id)
        self.assertEqual((d["client"], d["site_code"]), (THERE, "ISL"))

    def test_the_receipt_is_that_companys(self):
        b = self._invoice(self.other)
        due = str(receivables.invoiced_amount(b))
        body = {"receipt_date": str(timezone.localdate()), "method": "TT",
                "reference": "FT-T-1", "bank_account": self.bank.id,
                "allocations": [{"claim_id": b.id, "amount": due}]}
        self.client.force_authenticate(self.fin)
        # not a payment from the company whose island the work is on
        r = self.client.post("/api/v1/receivables/receipts",
                             {**body, "site": self.wks.id}, format="json")
        self.assertEqual(r.status_code, 400, r.data)
        r = self.client.post("/api/v1/receivables/receipts",
                             {**body, "site": self.isl.id}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data["client"], THERE)
        self.assertEqual(receivables.aging()["clients"], [])
        there = receivables.client_statement(self.isl)
        self.assertEqual((float(there["billed"]), float(there["received"]),
                          float(there["closing"])), (2160.0, 2160.0, 0.0))

    # ---- saying who is billed --------------------------------------------
    def test_the_qs_says_who_is_billed(self):
        r = self._patch(self.own, self.qs, bill_to_site=self.isl.id)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["billed_to"],
                         {"site_id": self.isl.id, "site_code": "ISL",
                          "client": THERE, "other": True})
        log = AuditLog.objects.get(event="PROJECT_BILL_TO")
        self.assertEqual(log.detail, {"code": "FURN-A", "from": "WKS",
                                      "to": "ISL"})
        # the work has not moved
        self.own.refresh_from_db()
        self.assertEqual(self.own.site_id, self.wks.id)
        # its own site is nothing to record; back to the site's own client
        r = self._patch(self.own, self.qs, bill_to_site=self.wks.id)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertIsNone(r.data["bill_to_site"])
        self.assertFalse(r.data["billed_to"]["other"])

    def test_a_site_with_no_client_cannot_be_billed(self):
        r = self._patch(self.own, self.qs, bill_to_site=self.bare.id)
        self.assertEqual(r.status_code, 400)
        self.assertIn("no client on record", str(r.data))

    def test_the_pm_does_not_change_it_but_still_saves_the_page(self):
        r = self._patch(self.own, self.pm, bill_to_site=self.isl.id)
        self.assertEqual(r.status_code, 400)
        self.assertIn("QS", str(r.data))
        # the value as it stands, sent back with the rest of the form
        r = self._patch(self.other, self.pm, bill_to_site=self.isl.id,
                        scope="Beds and wardrobes")
        self.assertEqual(r.status_code, 200, r.data)

    def test_it_is_fixed_once_invoiced(self):
        self._invoice(self.other)
        r = self._patch(self.other, self.director, bill_to_site=None)
        self.assertEqual(r.status_code, 400)
        self.assertIn("already been invoiced", str(r.data))
        self.other.refresh_from_db()
        self.assertEqual(self.other.bill_to_site_id, self.isl.id)
        # everything else on the project is still open
        r = self._patch(self.other, self.director, scope="Beds")
        self.assertEqual(r.status_code, 200, r.data)

    def test_the_choices_are_the_other_sites_clients(self):
        self.client.force_authenticate(self.qs)
        r = self.client.get(f"/api/v1/projects/{self.other.id}/bill-to")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["own"]["client"], HERE)
        self.assertEqual(r.data["bill_to_site"], self.isl.id)
        # not this site, not one with no client, not head office
        self.assertEqual([o["site_code"] for o in r.data["options"]], ["ISL"])
        self.assertEqual((r.data["can_change"], r.data["locked"]),
                         (True, False))
        self.client.force_authenticate(self.pm)
        r = self.client.get(f"/api/v1/projects/{self.other.id}/bill-to")
        self.assertFalse(r.data["can_change"])

    def test_a_project_left_alone_is_its_own_sites(self):
        self.assertEqual(billing.client_site(self.own), self.wks)
        self.assertEqual(billing.client_name(self.own), HERE)
        self.assertEqual(billing.client_site_id(self.other), self.isl.id)


class SplitBillTests(TestCase):
    """The owner's case: one project, one claim, certified once — and
    billed through two invoices, each addressed to its own company. The
    work, the claim and the revenue stay on the project's site."""

    def setUp(self):
        self.wks = Site.objects.create(
            code="WKS", name="Workshop Island", status=Site.Status.ACTIVE,
            client_name=HERE, client_address="1 North Quay",
            client_tin="1000001GST501")
        self.isl = Site.objects.create(
            code="ISL", name="Other Island", status=Site.Status.ACTIVE,
            client_name=THERE, client_address="9 South Quay",
            client_tin="1000002GST501")
        self.bare = Site.objects.create(
            code="NEW", name="No Client Yet", status=Site.Status.ACTIVE)
        self.project = Project.objects.create(
            site=self.wks, code="FURN", title="Furniture for both islands",
            contract_value="10000", advance_payment_pct="20",
            output_gst_pct="8", client_credit_days=30)
        self.qs = make_user("qs1", User.Role.QS)
        self.director = make_user("dir1", User.Role.DIRECTOR)
        self.fin = make_user("fin1", User.Role.FINANCE)
        self.bank = CompanyBankAccount.objects.create(
            label="BML USD", bank_name="Bank of Maldives", currency="USD")
        self.client = APIClient()
        self.client.force_authenticate(self.qs)

    URL = "/api/v1/receivables/manual-invoices"

    def _invoice(self, amount="1000", **over):
        """Issued on Planet by the QS and approved by a Director."""
        self.client.force_authenticate(self.qs)
        body = {"project_id": self.project.id, "origin": "ISSUED",
                "invoice_date": "2026-08-05", "gst_pct": "8",
                "currency": "USD", "submit": True,
                "lines": [{"description": "Furniture", "amount": amount}]}
        body.update(over)
        r = self.client.post(self.URL, body, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        self.client.force_authenticate(self.director)
        a = self.client.post(f"{self.URL}/{r.data['id']}/approve")
        self.assertEqual(a.status_code, 200, a.data)
        self.client.force_authenticate(self.qs)
        return ManualInvoice.objects.get(pk=r.data["id"])

    def _claim(self):
        r = self.client.post(
            f"/api/v1/projects/{self.project.id}/claims/create",
            {"claim_type": "ADVANCE"}, format="json")
        cid = r.data["claims"][-1]["id"]
        self.client.post(f"/api/v1/claims/{cid}/status",
                         {"status": "SUBMITTED"}, format="json")
        self.client.force_authenticate(self.director)
        self.client.post(f"/api/v1/claims/{cid}/status",
                         {"status": "CERTIFIED"}, format="json")
        self.client.force_authenticate(self.qs)
        return ProgressClaim.objects.get(pk=cid)

    def _split(self):
        """The one claim (2,160 with GST) billed half and half."""
        claim = self._claim()
        ours = self._invoice()
        theirs = self._invoice(bill_to_site=self.isl.id)
        r = self.client.post(
            f"/api/v1/claims/{claim.id}/billing",
            {"invoice_ids": [ours.id, theirs.id],
             "drop_claim_invoice": True}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        return claim, ours, theirs

    def test_each_invoice_names_its_own_company(self):
        claim, ours, theirs = self._split()
        emp = invoice_context(ours)["employer"]
        self.assertEqual((emp["name"], emp["tin"]), (HERE, "1000001GST501"))
        emp = invoice_context(theirs)["employer"]
        self.assertEqual((emp["name"], emp["address"], emp["tin"]),
                         (THERE, "9 South Quay", "1000002GST501"))
        r = self.client.get(f"{self.URL}/{theirs.id}.pdf")
        self.assertEqual((r.status_code, r["Content-Type"]),
                         (200, "application/pdf"))
        # the claim is still one claim of the one project, and its
        # certificate is the project's
        self.assertEqual(ProgressClaim.objects.filter(
            project=self.project).count(), 1)
        self.assertEqual(
            commercial.invoice_pdf_context(claim)["employer"]["name"], HERE)
        # the screen says who each one goes to
        self.client.force_authenticate(self.qs)
        rows = {m["id"]: m for m in self.client.get(self.URL).data["invoices"]}
        self.assertEqual(rows[theirs.id]["billed_to"],
                         {"site_id": self.isl.id, "site_code": "ISL",
                          "client": THERE, "other": True})
        self.assertFalse(rows[ours.id]["billed_to"]["other"])
        opts = self.client.get(f"/api/v1/claims/{claim.id}/billing").data
        self.assertEqual({i["id"]: i["client"] for i in opts["invoices"]},
                         {ours.id: HERE, theirs.id: THERE})

    def test_each_company_owes_its_own_and_the_site_keeps_both(self):
        _, ours, theirs = self._split()
        by_client = {c["client"]: float(c["total"])
                     for c in receivables.aging()["clients"]}
        self.assertEqual(by_client, {HERE: 1080.0, THERE: 1080.0})
        there = receivables.client_statement(self.isl)
        self.assertEqual((there["client"], [r["ref"] for r in there["rows"]]),
                         (THERE, [theirs.invoice_no]))
        here = receivables.client_statement(self.wks)
        self.assertEqual([r["ref"] for r in here["rows"]], [ours.invoice_no])
        # asked by where the work is — the cost centre — the site has both,
        # each under the name it was addressed to; the other site has none
        rows = receivables.invoice_rows(work_site_id=self.wks.id)
        self.assertEqual(
            sorted((r["invoice_no"], r["client"], r["project_site_code"])
                   for r in rows),
            sorted([(ours.invoice_no, HERE, "WKS"),
                    (theirs.invoice_no, THERE, "WKS")]))
        self.assertEqual(receivables.invoice_rows(work_site_id=self.isl.id),
                         [])
        d = receivables.invoice_detail("MANUAL", theirs.id)
        self.assertEqual((d["client"], d["site_code"], d["project_code"]),
                         (THERE, "ISL", "FURN"))

    def test_each_company_pays_its_own_and_the_claim_is_settled(self):
        claim, ours, theirs = self._split()
        body = {"receipt_date": str(timezone.localdate()), "method": "TT",
                "reference": "FT-T-2", "bank_account": self.bank.id}
        self.client.force_authenticate(self.fin)
        r = self.client.post("/api/v1/receivables/receipts", {
            **body, "site": self.wks.id, "allocations": [
                {"manual_invoice_id": theirs.id, "amount": "1080"}]},
            format="json")
        self.assertEqual(r.status_code, 400, r.data)
        for site, mi in ((self.isl, theirs), (self.wks, ours)):
            r = self.client.post("/api/v1/receivables/receipts", {
                **body, "site": site.id, "allocations": [
                    {"manual_invoice_id": mi.id, "amount": "1080"}]},
                format="json")
            self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(receivables.aging()["clients"], [])
        there = receivables.client_statement(self.isl)
        self.assertEqual((float(there["billed"]), float(there["received"])),
                         (1080.0, 1080.0))
        claim.refresh_from_db()
        self.assertEqual(claim.status, "PAID")

    def test_who_it_is_addressed_to_is_checked_and_kept(self):
        self.client.force_authenticate(self.qs)
        draft = {"project_id": self.project.id, "origin": "ISSUED",
                 "invoice_date": "2026-08-05", "gst_pct": "8",
                 "lines": [{"description": "Furniture", "amount": "500"}]}
        r = self.client.post(self.URL, {**draft, "bill_to_site": self.bare.id},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("no client on record", str(r.data))
        # the project's own client is nothing to record
        r = self.client.post(self.URL, {**draft, "bill_to_site": self.wks.id},
                             format="json")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertIsNone(r.data["bill_to_site"])
        r = self.client.post(self.URL, {**draft, "bill_to_site": self.isl.id},
                             format="json")
        self.assertEqual(r.data["bill_to_site"], self.isl.id)
        # a change that does not speak of it leaves it; an empty one
        # puts the invoice back to the project's client
        mid = r.data["id"]
        r = self.client.patch(f"{self.URL}/{mid}", {**draft, "note": "x"},
                              format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["bill_to_site"], self.isl.id)
        r = self.client.patch(f"{self.URL}/{mid}",
                              {**draft, "bill_to_site": ""}, format="json")
        self.assertIsNone(r.data["bill_to_site"])
        # the form is told where an invoice goes and where else it could
        r = self.client.get(f"/api/v1/projects/{self.project.id}/bill-to")
        self.assertEqual(r.data["invoice"]["default"]["client"], HERE)
        self.assertEqual([o["site_code"]
                          for o in r.data["invoice"]["options"]], ["ISL"])


class BillToBooksTests(PostingBase):
    """The GST statement and the books name the company on the invoice."""

    def test_the_gst_statement_names_the_company_billed(self):
        self.site.client_name, self.site.client_tin = HERE, "1000001GST501"
        self.site.save()
        isl = Site.objects.create(
            code="ISL", name="Other Island", status=Site.Status.ACTIVE,
            client_name=THERE, client_tin="1000002GST501")
        project = Project.objects.create(
            site=self.site, code="FURN-B", title="Furniture",
            status="ACTIVE", contract_value=D("100000"), output_gst_pct="8",
            bill_to_site=isl)
        Boq.objects.create(project=project, currency="USD")
        ProgressClaim.objects.create(
            project=project, seq=1, ref="IPA-01", claim_type="ADVANCE",
            basis="PERCENT", status="CERTIFIED", invoice_no="INV-T-0001",
            advance_pct=D("10"), gst_pct=D("8"),
            certified_at="2026-08-10T06:00:00Z", created_by=self.finance)
        self.post("claims")
        d = gst_return.build(date(2026, 8, 1), date(2026, 8, 31))
        row = next(r for r in d["output"] if r["invoice_no"] == "INV-T-0001")
        self.assertEqual((row["customer"], row["customer_tin"]),
                         (THERE, "1000002GST501"))
        from .models import JournalEntry
        entry = JournalEntry.objects.get(source_ref__startswith="CLAIM:")
        self.assertIn(THERE, entry.memo)
        self.assertNotIn(HERE, entry.memo)

    def test_a_split_invoice_is_the_work_sites_revenue_in_the_other_name(self):
        self.site.client_name, self.site.client_tin = HERE, "1000001GST501"
        self.site.save()
        isl = Site.objects.create(
            code="ISL", name="Other Island", status=Site.Status.ACTIVE,
            client_name=THERE, client_tin="1000002GST501")
        project = Project.objects.create(
            site=self.site, code="FURN", title="Furniture", status="ACTIVE",
            contract_value=D("100000"), output_gst_pct="8")
        Boq.objects.create(project=project, currency="MVR")
        ManualInvoice.objects.create(
            project=project, origin="ISSUED", invoice_no="INV-T-0002",
            invoice_date=ON, currency="MVR", gst_pct=D("8"),
            net_amount=D("5000"), gst_amount=D("400"), amount=D("5400"),
            status="APPROVED", created_by=self.finance, bill_to_site=isl)
        self.post("manual_invoices")
        d = gst_return.build(date(2026, 8, 1), date(2026, 8, 31))
        row = next(r for r in d["output"] if r["invoice_no"] == "INV-T-0002")
        self.assertEqual((row["customer"], row["customer_tin"]),
                         (THERE, "1000002GST501"))
        from .models import JournalEntry
        entry = JournalEntry.objects.get(source_ref__startswith="MINV:")
        self.assertIn(THERE, entry.memo)
        # the sale is still the site's where the work is done
        sites = set(entry.lines.exclude(site__isnull=True)
                    .values_list("site__code", flat=True))
        self.assertEqual(sites, {self.site.code})
