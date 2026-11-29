"""The tax invoices Planet issues are the company's sales: once posting from
Planet has put them in the books they are on the GST return and its output
tax statement, at the figures printed on the invoice (2026-11-29)."""
from datetime import date
from decimal import Decimal as D

from . import gst_return
from .models import (Boq, Customer, ManualInvoice, ProgressClaim, Project,
                     TradingCreditNote, TradingInvoice)
from .tests_posting import ON, PostingBase

AUG = (date(2026, 8, 1), date(2026, 8, 31))
RULES = ("claims", "manual_invoices", "trading_invoices")


class PlanetSalesTests(PostingBase):
    def setUp(self):
        super().setUp()
        self.site.client_name = "Vakkaru Maldives Pvt Ltd"
        self.site.client_tin = "1023344GST501"
        self.site.save()
        self.project = Project.objects.create(
            site=self.site, code="POOLS", title="Pools", status="ACTIVE",
            contract_value=D("100000"), output_gst_pct="8")
        Boq.objects.create(project=self.project, currency="USD")

    def advance_claim(self):
        return ProgressClaim.objects.create(
            project=self.project, seq=1, ref="IPA-01", claim_type="ADVANCE",
            basis="PERCENT", status="CERTIFIED", invoice_no="INV-2026-0001",
            advance_pct=D("10"), gst_pct=D("8"),
            certified_at="2026-08-10T06:00:00Z", created_by=self.finance)

    def invoice(self, **kw):
        base = dict(project=self.project, origin="ISSUED",
                    invoice_no="INV-2026-0002", invoice_date=ON,
                    currency="MVR", gst_pct=D("8"), net_amount=D("5000"),
                    gst_amount=D("400"), amount=D("5400"),
                    created_by=self.finance, status="APPROVED")
        base.update(kw)
        return ManualInvoice.objects.create(**base)

    def trading(self, **kw):
        cust = Customer.objects.create(name="Kuramathi Maldives",
                                       tin="1077001GST501")
        base = dict(customer=cust, ref="INV-2026-0010", status="ISSUED",
                    invoice_date=ON, currency="MVR", subtotal=D("1000"),
                    gst_percent=D("8"), gst=D("80"), total=D("1080"),
                    advance_applied=D("200"), created_by=self.finance)
        base.update(kw)
        return TradingInvoice.objects.create(**base)

    def build(self):
        return gst_return.build(*AUG)

    def box(self, d, n):
        return next(b["amount"] for b in d["boxes"] if b["box"] == n)

    def test_each_kind_of_invoice_is_on_the_statement(self):
        self.advance_claim()
        # a project invoice with a back charge taken after GST: the value of
        # the supply is what the GST was charged on, not what is left to pay
        self.invoice(amount=D("5150"))
        self.trading()
        self.post(*RULES)
        d = self.build()
        rows = {r["invoice_no"]: r for r in d["output"]}
        self.assertEqual(sorted(rows), ["INV-2026-0001", "INV-2026-0002",
                                        "INV-2026-0010"])
        # USD 10,000 advance + 8%, at the 15.42 its entry was posted at
        adv = rows["INV-2026-0001"]
        self.assertEqual((adv["customer_tin"], adv["customer"], adv["date"],
                          adv["standard"], adv["gst"]),
                         ("1023344GST501", "Vakkaru Maldives Pvt Ltd",
                          date(2026, 8, 10), D("154200.00"), D("12336.00")))
        self.assertEqual((rows["INV-2026-0002"]["standard"],
                          rows["INV-2026-0002"]["gst"]),
                         (D("5000.00"), D("400.00")))
        t = rows["INV-2026-0010"]
        self.assertEqual((t["customer_tin"], t["customer"], t["standard"],
                          t["gst"]),
                         ("1077001GST501", "Kuramathi Maldives", D("1000.00"),
                          D("80.00")))
        self.assertEqual(d["output_total"]["standard"], D("160200.00"))
        self.assertEqual(d["output_total"]["output_tax"], D("12816.00"))
        # box 1 is inclusive of GST; box 6 the output tax; box 10 what is owed
        self.assertEqual((self.box(d, 1), self.box(d, 6), self.box(d, 10)),
                         (173016, 12816, 12816))
        # … which is all the GST account holds for the month, so nothing is
        # left among the unexplained entries
        self.assertEqual(d["exact"]["output_tax"], -self.bal("2210"))
        self.assertEqual(d["other_entries"], [])
        self.assertEqual(d["warnings"], [
            "The statements have a column for your taxable activity number "
            "— it is not set yet (company parameter gst_activity_no)."])
        # each opens the entry that put it in the books
        self.assertTrue(all(r["entry"] for r in d["output"]))
        wb = gst_return.output_statement_xlsx(d)
        cells = [c.value for row in wb.active.iter_rows() for c in row]
        for want in ("INV-2026-0001", "1023344GST501", "Kuramathi Maldives"):
            self.assertIn(want, cells)

    def test_only_what_is_in_the_books(self):
        self.advance_claim()
        self.invoice()
        d = self.build()
        self.assertEqual(d["output"], [])
        self.assertIn("2 tax invoices issued from Planet in this period are "
                      "not in the books", " ".join(d["warnings"]))
        self.post("manual_invoices")
        d = self.build()
        self.assertEqual([r["invoice_no"] for r in d["output"]],
                         ["INV-2026-0002"])
        self.assertIn("1 tax invoice issued from Planet in this period is "
                      "not in the books", " ".join(d["warnings"]))
        # another month has none of it
        self.assertEqual(gst_return.build(date(2026, 9, 1),
                                          date(2026, 9, 30))["output"], [])
        # a voided invoice leaves the statement with its entry
        ManualInvoice.objects.update(is_void=True)
        self.post("manual_invoices")
        self.assertEqual(self.build()["output"], [])

    def test_no_gst_charged_is_not_guessed_and_a_missing_tin_is_said(self):
        self.site.client_tin = ""
        self.site.save()
        self.invoice()
        self.invoice(invoice_no="INV-2026-0003", gst_pct=D("0"),
                     gst_amount=D("0"), amount=D("5000"))
        self.post("manual_invoices")
        d = self.build()
        self.assertEqual([r["invoice_no"] for r in d["output"]],
                         ["INV-2026-0002"])
        said = " ".join(d["warnings"])
        self.assertIn("1 invoice issued from Planet charged no GST", said)
        self.assertIn("1 sale on the output tax statement has no customer "
                      "TIN", said)
        self.assertEqual(self.box(d, 1), 5400)

    def test_a_credit_note_is_left_for_the_accountant(self):
        inv = self.trading()
        TradingCreditNote.objects.create(
            invoice=inv, ref="CN-2026-0001", amount=D("108"), gst=D("8"),
            reason="Short delivery", issued_by=self.finance)
        self.post("trading_invoices")
        today = date.today()
        d = gst_return.build(date(2026, 8, 1), today)
        self.assertEqual([r["invoice_no"] for r in d["output"]],
                         ["INV-2026-0010"])
        self.assertEqual(self.box(d, 6), 80)
        self.assertEqual([(x["debit"], "CN-2026-0001" in x["memo"])
                          for x in d["other_entries"]], [(D("8.00"), True)])
