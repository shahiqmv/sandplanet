"""What accounts asked of the payment entries (2026-12-02): a payment is
dated the day it left the bank, not the day its slip was filed; a purchase
paid to several suppliers is a line on the bank for each; and a payment made
in cash is credited to cash in hand, not to a bank."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.utils import timezone

from . import costing, ledger, posting, vouchers
from .models import (Approval, CompanyBankAccount, CostPosting, Document,
                     JournalEntry, LedgerAccount, Payable, PaymentVoucherLine,
                     User)
from .tests import make_user
from .tests_pr_costing import PrCostingBase
from .tests_vouchers import VoucherBase

TODAY = timezone.localdate()
CHECKED = TODAY - timedelta(days=6)


def checked_earlier(pv_ref, on=CHECKED):
    """The accountant's check, as if it had been given on `on`."""
    at = timezone.now() - timedelta(days=(TODAY - on).days)
    n = Approval.objects.filter(document__ref=pv_ref,
                                action="CHECK").update(acted_at=at)
    assert n == 1, n


class Books:
    """The chart and a bank, for the tests that follow a payment into the
    books."""

    def open_books(self):
        from . import brand
        brand.invalidate()
        self.addCleanup(brand.invalidate)
        self.mvr_bank = CompanyBankAccount.objects.create(
            label="BML MVR", currency="MVR")
        ledger.setup_standard_chart(self.finance)
        self.bank = LedgerAccount.objects.get(bank_account=self.mvr_bank)

    def post(self, rule):
        return posting.run([rule], self.finance, commit=True)[0]

    def entries(self, source):
        return list(JournalEntry.objects.filter(
            kind="AUTO", status="POSTED", source_type=source,
            reversed_by__isnull=True).order_by("date", "id"))


class PurchasePaymentTests(Books, PrCostingBase):
    def setUp(self):
        super().setUp()
        self.accountant = make_user("acct", User.Role.FINANCE)
        self.accountant.extra_roles = ["ACCOUNTANT"]
        self.accountant.save()
        self.open_books()
        self.pr = self.make_pr()
        self.a = self.pr.current_revision.lines.get(vendor="Vendor A")
        self.b = self.pr.current_revision.lines.get(vendor="Vendor B")
        self.b.amount_cash, self.b.amount_credit = D("7000"), None
        self.b.save(update_fields=["amount_cash", "amount_credit"])

    def voucher(self, row, checked=CHECKED, also=()):
        """One supplier on a voucher, checked and approved — or, as vouchers
        were made before each supplier had its own (2026-11-19), several on
        one line."""
        self.client.force_authenticate(self.finance)
        if also:
            made, err = vouchers.create_voucher(
                [self.pr.ref], self.finance,
                bank_account_id=self.mvr_bank.id,
                pr_rows={self.pr.ref: [row.id, *(x.id for x in also)]})
            assert err is None, err
            pv = made.ref
        else:
            r = self.client.post("/api/v1/payment-vouchers", {
                "source_refs": [self.pr.ref],
                "pr_rows": {self.pr.ref: [row.id]},
                "bank_account_id": self.mvr_bank.id}, format="json")
            assert r.status_code == 201, r.data
            pv = r.data["ref"]
        Document.objects.filter(ref=pv).update(debit_account=self.mvr_bank)
        self.act_pv(pv, "submit", self.finance)
        r = self.act_pv(pv, "check", self.accountant)
        assert r.status_code == 200, r.data
        if checked:
            checked_earlier(pv, checked)
        r = self.act_pv(pv, "approve", self.signatory)
        assert r.status_code == 200, r.data
        return pv

    def act_pv(self, pv, action, user, **data):
        self.client.force_authenticate(user)
        return self.client.post(
            f"/api/v1/payment-vouchers/{pv}/actions/{action}", data,
            format="json")

    def pay(self, row, ref="SLIP", **extra):
        self.client.force_authenticate(self.finance)
        return self.client.post(
            f"/api/v1/pr/{self.pr.ref}/vendor-payment",
            {"line_id": row.id, "payment_ref": ref, **extra})

    def paid_rows(self):
        return list(vouchers._live_rows(CostPosting.objects.filter(
            document=self.pr, state="PAID")))

    # ---- the day it is dated ---------------------------------------------

    def test_a_payment_is_dated_the_day_the_accountant_checked_it(self):
        """The transfer is put through the day the voucher is checked; the
        slip is filed whenever the signatory has approved."""
        pv = self.voucher(self.a)
        self.assertEqual(self.pay(self.a).status_code, 200)
        self.assertEqual({r.posted_on for r in self.paid_rows()}, {CHECKED})
        line = PaymentVoucherLine.objects.get(voucher__ref=pv)
        self.assertEqual(line.paid_on, CHECKED)
        # and the voucher says so, for the form to offer
        self.client.force_authenticate(self.finance)
        d = self.client.get(f"/api/v1/payment-vouchers/{pv}").data
        self.assertEqual(d["checked_on"], CHECKED)
        self.assertEqual(d["lines"][0]["paid_on"], CHECKED)

    def test_the_date_given_is_the_date_taken(self):
        self.voucher(self.a)
        on = TODAY - timedelta(days=2)
        self.assertEqual(self.pay(self.a, paid_date=str(on)).status_code, 200)
        self.assertEqual({r.posted_on for r in self.paid_rows()}, {on})

    def test_not_a_day_still_to_come_and_not_nonsense(self):
        self.voucher(self.a)
        r = self.pay(self.a, paid_date=str(TODAY + timedelta(days=1)))
        self.assertEqual(r.status_code, 400)
        self.assertIn("future", r.data["detail"])
        self.assertEqual(self.pay(self.a, paid_date="soon").status_code, 400)
        self.assertEqual(self.paid_rows(), [])

    def test_not_inside_a_closed_period(self):
        self.voucher(self.a)
        ledger.save_settings({"lock_date": str(TODAY - timedelta(days=3))},
                             self.finance)
        r = self.pay(self.a, paid_date=str(CHECKED))
        self.assertEqual(r.status_code, 400)
        self.assertIn("closed", r.data["detail"])
        # said nothing, a check inside the closed period gives way to today
        self.assertEqual(self.pay(self.a).status_code, 200)
        self.assertEqual({r.posted_on for r in self.paid_rows()}, {TODAY})

    def test_with_no_check_it_is_today(self):
        User.objects.filter(pk=self.accountant.pk).update(extra_roles=[])
        self.client.force_authenticate(self.finance)
        r = self.client.post("/api/v1/payment-vouchers", {
            "source_refs": [self.pr.ref],
            "pr_rows": {self.pr.ref: [self.a.id]}}, format="json")
        pv = r.data["ref"]
        self.act_pv(pv, "submit", self.finance)
        self.act_pv(pv, "approve", self.signatory)
        self.assertEqual(self.pay(self.a).status_code, 200)
        self.assertEqual({r.posted_on for r in self.paid_rows()}, {TODAY})

    # ---- the books ------------------------------------------------------------

    def test_each_supplier_is_its_own_line_on_the_bank(self):
        """Two transfers left the bank, so the statement shows two — never
        the request's total in one."""
        self.voucher(self.a)
        self.voucher(self.b)
        self.pay(self.a, "BLAZ-A")
        self.pay(self.b, "BLAZ-B")
        r = self.post("purchases")
        self.assertEqual(r["held"], [])
        e = next(x for x in self.entries("P_PR")
                 if x.source_ref.startswith("PRP"))
        self.assertEqual(e.date, CHECKED)
        bank = sorted((ln.party, ln.credit, ln.description)
                      for ln in e.lines.filter(account=self.bank))
        self.assertEqual(bank, [("Vendor A", D("5000.00"), "BLAZ-A"),
                                ("Vendor B", D("7000.00"), "BLAZ-B")])
        self.assertEqual(ledger.balance_of(self.bank), D("-12000.00"))
        # and again changes nothing
        r = self.post("purchases")
        self.assertEqual((r["post"], r["reverse"]), (0, 0))

    def test_one_voucher_line_for_every_supplier_keeps_each_reference(self):
        """One voucher line pays the request's every supplier, each by its
        own transfer: each supplier's bank line carries its own reference,
        not the last one recorded (accounts 2026-12-05)."""
        pv = self.voucher(self.a, also=[self.b])
        self.assertEqual(PaymentVoucherLine.objects.filter(
            voucher__ref=pv).count(), 1)
        self.assertEqual(self.pay(self.a, "BLAZ-A").status_code, 200)
        self.assertEqual(self.pay(self.b, "BLAZ-B").status_code, 200)
        # the voucher line keeps one reference, the last
        self.assertEqual(PaymentVoucherLine.objects.get(
            voucher__ref=pv).paid_ref, "BLAZ-B")
        r = self.post("purchases")
        self.assertEqual(r["held"], [])
        e = next(x for x in self.entries("P_PR")
                 if x.source_ref.startswith("PRP"))
        bank = sorted((ln.party, ln.description)
                      for ln in e.lines.filter(account=self.bank))
        self.assertEqual(bank, [("Vendor A", "BLAZ-A"),
                                ("Vendor B", "BLAZ-B")])

    def test_a_reference_posted_wrong_is_put_right_without_a_reversal(self):
        """An entry posted before the fix showed the last supplier's
        reference on every line: the next run brings the words up to date
        and leaves the entry, its figures and its number alone."""
        self.voucher(self.a, also=[self.b])
        self.pay(self.a, "BLAZ-A")
        self.pay(self.b, "BLAZ-B")
        self.post("purchases")
        e = next(x for x in self.entries("P_PR")
                 if x.source_ref.startswith("PRP"))
        e.lines.filter(account=self.bank).update(description="BLAZ-B")
        # the preview says so and writes nothing
        r = posting.run(["purchases"], self.finance, commit=False)[0]
        self.assertEqual((r["post"], r["reverse"], r["relabel"]), (0, 0, 1))
        self.assertEqual(set(e.lines.filter(account=self.bank).values_list(
            "description", flat=True)), {"BLAZ-B"})
        r = self.post("purchases")
        self.assertEqual((r["post"], r["reverse"], r["relabel"]), (0, 0, 1))
        self.assertEqual([x.id for x in self.entries("P_PR")
                          if x.source_ref.startswith("PRP")], [e.id])
        self.assertEqual(sorted(e.lines.filter(account=self.bank)
                                .values_list("party", "description")),
                         [("Vendor A", "BLAZ-A"), ("Vendor B", "BLAZ-B")])
        self.assertEqual(self.post("purchases")["relabel"], 0)

    def test_each_voucher_pays_from_its_own_account(self):
        other = CompanyBankAccount.objects.create(label="MIB MVR",
                                                  currency="MVR")
        ledger.sync_bank_accounts(self.finance)
        self.voucher(self.a)
        pv_b = self.voucher(self.b)
        Document.objects.filter(ref=pv_b).update(debit_account=other)
        self.pay(self.a)
        self.pay(self.b)
        self.assertEqual(self.post("purchases")["held"], [])
        self.assertEqual(
            (ledger.balance_of(self.bank), ledger.balance_of(
                LedgerAccount.objects.get(bank_account=other))),
            (D("-5000.00"), D("-7000.00")))

    # ---- a date put right afterwards ---------------------------------------------

    def test_a_payment_recorded_on_the_wrong_day_is_put_on_the_right_one(self):
        pv = self.voucher(self.a, checked=None)
        self.pay(self.a)                    # dated today, the day it was filed
        self.post("purchases")
        e = next(x for x in self.entries("P_PR")
                 if x.source_ref.startswith("PRP"))
        self.assertEqual(e.date, TODAY)
        line = PaymentVoucherLine.objects.get(voucher__ref=pv)
        before = CostPosting.objects.filter(document=self.pr).count()
        # only Finance, and only to a real day
        r = self.act_pv(pv, "payment-date", self.signatory, line_id=line.id,
                        paid_date=str(CHECKED))
        self.assertEqual(r.status_code, 403)
        r = self.act_pv(pv, "payment-date", self.finance, line_id=line.id)
        self.assertEqual(r.status_code, 400)
        r = self.act_pv(pv, "payment-date", self.finance, line_id=line.id,
                        paid_date=str(TODAY))
        self.assertIn("already dated", r.data["detail"])
        r = self.act_pv(pv, "payment-date", self.finance, line_id=line.id,
                        paid_date=str(CHECKED))
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["lines"][0]["paid_on"], CHECKED)
        # nothing was edited: a row off the old day, a row on the new
        self.assertEqual(CostPosting.objects.filter(document=self.pr).count(),
                         before + 2)
        self.assertEqual({r.posted_on for r in self.paid_rows()}, {CHECKED})
        self.assertEqual(costing.document_net(self.pr, "PAID"), D("5000"))
        # the books follow, and the bank is none the worse
        r = self.post("purchases")
        self.assertEqual((r["post"], r["reverse"], r["held"]), (1, 1, []))
        e = next(x for x in self.entries("P_PR")
                 if x.source_ref.startswith("PRP"))
        self.assertEqual(e.date, CHECKED)
        self.assertEqual(ledger.balance_of(self.bank), D("-5000.00"))
        # the payment can still be voided with its voucher
        self.assertIsNone(vouchers._cannot_unpay(line))

    # ---- one line, several suppliers, each paid on its own day ------------------

    def two_on_one_line(self):
        """A voucher line paying two suppliers — as vouchers were made
        before each had its own — one slip filed late and dated the day it
        was filed, the other dated the day the money left."""
        pv = self.voucher(self.a, also=[self.b])
        self.assertEqual(self.pay(self.a, "BLAZ-A",
                                  paid_date=str(TODAY)).status_code, 200)
        self.assertEqual(self.pay(self.b, "BLAZ-B",
                                  paid_date=str(CHECKED)).status_code, 200)
        return pv, PaymentVoucherLine.objects.get(voucher__ref=pv)

    def days(self):
        return {r.document_line.vendor: r.posted_on for r in self.paid_rows()}

    def test_each_supplier_on_a_line_shows_the_day_it_was_paid(self):
        """The line keeps the day its last supplier was paid; the first
        stood on another day and nothing on the voucher said so."""
        pv, line = self.two_on_one_line()
        self.assertEqual(line.paid_on, CHECKED)
        self.client.force_authenticate(self.finance)
        d = self.client.get(f"/api/v1/payment-vouchers/{pv}").data["lines"][0]
        self.assertEqual(d["paid_on"], CHECKED)
        self.assertEqual({r["vendor"]: r["paid_on"] for r in d["vendor_rows"]},
                         {"Vendor A": TODAY, "Vendor B": CHECKED})

    def test_the_line_can_be_put_on_the_day_it_already_shows(self):
        """Accounts wanted every supplier on the day the line showed — the
        last one's — and that is a change: the others are not on it."""
        pv, line = self.two_on_one_line()
        r = self.act_pv(pv, "payment-date", self.finance, line_id=line.id,
                        paid_date=str(CHECKED))
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.days(), {"Vendor A": CHECKED,
                                       "Vendor B": CHECKED})
        self.assertEqual(costing.document_net(self.pr, "PAID"), D("12000"))
        # and now it is where it was asked to be
        r = self.act_pv(pv, "payment-date", self.finance, line_id=line.id,
                        paid_date=str(CHECKED))
        self.assertIn("already dated", r.data["detail"])
        # the books: one entry, on the one day, a bank line for each
        self.post("purchases")
        paid = [x for x in self.entries("P_PR")
                if x.source_ref.startswith("PRP")]
        self.assertEqual([x.date for x in paid], [CHECKED])
        self.assertEqual(ledger.balance_of(self.bank), D("-12000.00"))

    def test_one_suppliers_payment_is_moved_and_the_others_stay(self):
        pv, line = self.two_on_one_line()
        self.post("purchases")
        on = CHECKED - timedelta(days=1)
        r = self.act_pv(pv, "payment-date", self.finance, line_id=line.id,
                        row_id=self.a.id, paid_date=str(on))
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.days(), {"Vendor A": on, "Vendor B": CHECKED})
        self.assertEqual({v["vendor"]: v["paid_on"]
                          for v in r.data["lines"][0]["vendor_rows"]},
                         {"Vendor A": on, "Vendor B": CHECKED})
        # the line was paid the day the last of them was
        line.refresh_from_db()
        self.assertEqual(line.paid_on, CHECKED)
        # the same day again is no change; a supplier not on the line is refused
        r = self.act_pv(pv, "payment-date", self.finance, line_id=line.id,
                        row_id=self.a.id, paid_date=str(on))
        self.assertIn("already dated", r.data["detail"])
        r = self.act_pv(pv, "payment-date", self.finance, line_id=line.id,
                        row_id=999999, paid_date=str(on))
        self.assertEqual(r.status_code, 400)
        # the books follow: each supplier's transfer on its own day
        self.post("purchases")
        paid = [x for x in self.entries("P_PR")
                if x.source_ref.startswith("PRP")]
        self.assertEqual(
            sorted((x.date, l.party) for x in paid
                   for l in x.lines.filter(account=self.bank)),
            [(on, "Vendor A"), (CHECKED, "Vendor B")])
        self.assertEqual(ledger.balance_of(self.bank), D("-12000.00"))

    def test_a_supplier_paid_on_a_line_still_open_can_be_redated(self):
        """The line has no day of its own until its last supplier is paid."""
        pv = self.voucher(self.a, also=[self.b])
        self.pay(self.a, "BLAZ-A", paid_date=str(TODAY))
        line = PaymentVoucherLine.objects.get(voucher__ref=pv)
        self.assertIsNone(line.paid_on)
        r = self.act_pv(pv, "payment-date", self.finance, line_id=line.id,
                        row_id=self.b.id, paid_date=str(CHECKED))
        self.assertEqual(r.status_code, 400)        # B is not paid yet
        r = self.act_pv(pv, "payment-date", self.finance, line_id=line.id,
                        row_id=self.a.id, paid_date=str(CHECKED))
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.days(), {"Vendor A": CHECKED})
        line.refresh_from_db()
        self.assertIsNone(line.paid_on)

    def test_a_line_not_paid_has_no_date_to_change(self):
        pv = self.voucher(self.a)
        line = PaymentVoucherLine.objects.get(voucher__ref=pv)
        r = self.act_pv(pv, "payment-date", self.finance, line_id=line.id,
                        paid_date=str(CHECKED))
        self.assertEqual(r.status_code, 400)
        self.assertIn("Nothing has been paid", r.data["detail"])


class RequisitionPaymentTests(Books, VoucherBase):
    def setUp(self):
        super().setUp()
        self.accountant = make_user("acct", User.Role.FINANCE)
        self.accountant.extra_roles = ["ACCOUNTANT"]
        self.accountant.save()
        self.open_books()

    def approved(self, account=None, amount=3000):
        ref = self.director_approved_pyr(amount=amount, payee="Boat Co")
        pv = self.create_voucher([ref]).data["ref"]
        Document.objects.filter(ref=pv).update(
            debit_account=account or self.mvr_bank)
        self.voucher_action(pv, "submit", self.finance)
        self.voucher_action(pv, "check", self.accountant)
        checked_earlier(pv)
        self.voucher_action(pv, "approve", self.signatory)
        return ref, pv

    def pay(self, ref, **extra):
        self.client.force_authenticate(self.finance)
        r = self.client.post(f"/api/v1/documents/{ref}/actions/pay",
                             {"amount_paid": 3000, "payment_ref": "TRF-1",
                              **extra}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        return Document.objects.get(ref=ref)

    def test_a_requisition_is_dated_by_the_check_too(self):
        ref, pv = self.approved()
        doc = self.pay(ref)
        self.assertEqual(doc.payment_request.paid_date, CHECKED)
        self.assertEqual({r.posted_on for r in CostPosting.objects.filter(
            document=doc, state="PAID")}, {CHECKED})
        self.post("payment_requests")
        self.assertEqual(self.entries("P_PYR")[0].date, CHECKED)

    def test_its_date_put_right_moves_the_requisition_with_it(self):
        ref, pv = self.approved()
        doc = self.pay(ref, paid_date=str(TODAY))
        self.post("payment_requests")
        line = PaymentVoucherLine.objects.get(voucher__ref=pv)
        on = TODAY - timedelta(days=4)
        r = self.voucher_action(pv, "payment-date", self.finance,
                                line_id=line.id, paid_date=str(on))
        self.assertEqual(r.status_code, 200, r.data)
        doc.payment_request.refresh_from_db()
        self.assertEqual(doc.payment_request.paid_date, on)
        self.assertEqual(costing.document_net(doc, "PAID"), D("3000"))
        self.assertEqual(costing.document_net(doc, "INCURRED"), D("3000"))
        r = self.post("payment_requests")
        self.assertEqual((r["post"], r["reverse"]), (1, 1))
        self.assertEqual(self.entries("P_PYR")[0].date, on)
        self.assertEqual(ledger.balance_of(self.bank), D("-3000.00"))

    def test_paid_in_cash_is_out_of_cash_in_hand_not_the_bank(self):
        """A salary handed over in cash never passed through the bank: the
        voucher is paid from cash in hand and the cash book is credited."""
        cash = CompanyBankAccount.objects.create(
            label="Cash in hand", currency="MVR", is_cash=True)
        # it is the chart's own cash account, not one more bank
        self.assertEqual(ledger.sync_bank_accounts(self.finance), 0)
        self.assertFalse(LedgerAccount.objects.filter(
            bank_account=cash).exists())
        ref, pv = self.approved(account=cash)
        self.pay(ref)
        r = self.post("payment_requests")
        self.assertEqual(r["held"], [])
        in_hand = LedgerAccount.objects.get(system_key="CASH_IN_HAND")
        self.assertEqual((ledger.balance_of(in_hand),
                          ledger.balance_of(self.bank)),
                         (D("-3000.00"), D("0")))
        # paid from the bank after all: the account on the voucher is
        # changed and the entry follows
        r = self.voucher_action(pv, "set-debit-account", self.finance,
                                bank_account_id=self.mvr_bank.id)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertFalse(r.data["debit_account"]["is_cash"])
        r = self.post("payment_requests")
        self.assertEqual((r["post"], r["reverse"]), (1, 1))
        self.assertEqual((ledger.balance_of(in_hand),
                          ledger.balance_of(self.bank)),
                         (D("0.00"), D("-3000.00")))

    def test_the_cash_account_is_kept_with_the_bank_accounts(self):
        self.client.force_authenticate(self.finance)
        r = self.client.post("/api/v1/receivables/bank-accounts", {
            "label": "Cash in hand", "currency": "MVR", "is_cash": True,
            "account_name": "CASHBOX", "is_primary": True}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertTrue(r.data["is_cash"])
        # never the account a client is told to pay into — not by a tick,
        # and not for want of another
        self.assertFalse(CompanyBankAccount.objects.get(
            pk=r.data["id"]).is_primary)
        from .pdf import _primary_bank
        CompanyBankAccount.objects.filter(is_cash=False).update(
            is_active=False)
        self.assertNotEqual(_primary_bank().get("account_name"), "CASHBOX")


class PayablePaymentTests(VoucherBase):
    def test_a_payable_is_settled_on_the_day_given(self):
        svc = Document.objects.create(
            doc_type="SVC", ref="SVC-PD-001", status="AUTHORISED",
            site=self.site, doc_date=date.today(), created_by=self.finance)
        p = Payable.objects.create(document=svc, site=self.site,
                                   vendor="Atoll Civil", amount=D("800"))
        self.client.force_authenticate(self.finance)
        pv = self.client.post("/api/v1/payment-vouchers",
                              {"payable_ids": [p.id]}, format="json").data["ref"]
        self.voucher_action(pv, "submit", self.finance)
        self.voucher_action(pv, "approve", self.signatory)
        on = TODAY - timedelta(days=3)
        r = self.voucher_action(pv, "settle-payable", self.finance,
                                payable_id=p.id, payment_ref="T1",
                                paid_date=str(on))
        self.assertEqual(r.status_code, 200, r.data)
        p.refresh_from_db()
        self.assertEqual((p.status, p.settled_on), ("SETTLED", on))
        self.assertEqual({r.posted_on for r in CostPosting.objects.filter(
            document=svc, state="PAID")}, {on})
        # and put right afterwards, the payable moves with its payment
        line = PaymentVoucherLine.objects.get(voucher__ref=pv)
        r = self.voucher_action(pv, "payment-date", self.finance,
                                line_id=line.id, paid_date=str(TODAY))
        self.assertEqual(r.status_code, 200, r.data)
        p.refresh_from_db()
        self.assertEqual(p.settled_on, TODAY)
        self.assertEqual(costing.document_net(svc, "PAID"), D("800"))
