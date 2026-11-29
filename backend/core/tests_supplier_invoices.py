"""What the accounts department asked of the books (2026-11-29): a supplier
carries its TIN and registration number; a purchase takes its cost and input
tax from the supplier's own tax invoice; each supplier has a ledger that
tells what is owed and what was paid ahead, in dollars too; and a month's
wages are owed on its last day."""
from datetime import date, datetime, timezone as tz
from decimal import Decimal as D

from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from . import gst_return, ledger, posting, supplier_invoices, supplier_ledger
from .models import (CompanyParameter, DocumentLine, JournalEntry,
                     PayrollLine, PayrollRun, Supplier, SupplierInvoice, User)
from .tests import make_user
from .tests_posting import ON, PostingBase

URL = "/api/v1/ledger/purchase-invoices"


class Base(PostingBase):
    def setUp(self):
        super().setUp()
        self.sonee = Supplier.objects.create(name="Sonee Hardware",
                                             tin="1004567GST501")
        CompanyParameter.objects.update_or_create(
            key="books_posting", defaults={"value": {"on": ["purchases"]}})

    def purchase(self, net="1000", gst="80", vendor="Sonee Hardware",
                 on=ON, currency="MVR"):
        """One vendor row of a PR, authorised: (pr, row)."""
        pr = self.doc("PR")
        ln = DocumentLine.objects.create(
            revision=pr.revisions.first(), line_no=1, vendor=vendor,
            free_text_desc=vendor, amount_credit=D(net), gst_amount=D(gst),
            po_ref="PO-VKR-001")
        self.cost("MATERIALS", net, document=pr, document_line=ln, on=on,
                  currency=currency)
        if D(gst):
            self.cost("INPUT_GST", gst, document=pr, document_line=ln, on=on,
                      site=self.ho, is_stock_pool=True, currency=currency)
        return pr, ln

    def pay(self, pr, ln, net="1000", gst="80", on=date(2026, 8, 12),
            currency="MVR", bank="mvr"):
        self.voucher_for(pr, bank=bank)
        self.cost("MATERIALS", net, state="PAID", document=pr,
                  document_line=ln, on=on, currency=currency)
        if D(gst):
            self.cost("INPUT_GST", gst, state="PAID", document=pr,
                      document_line=ln, on=on, site=self.ho,
                      is_stock_pool=True, currency=currency)

    def enter(self, ln, **kw):
        data = {"line": ln.id, "invoice_no": "INV-501",
                "invoice_date": "2026-08-15", "net": "1000", "gst": "80"}
        data.update(kw)
        return supplier_invoices.enter(data, self.finance)

    def sync(self):
        return self.post("purchases")["purchases"]

    def live(self, prefix):
        return JournalEntry.objects.filter(
            kind="AUTO", source_type="P_PR", reversed_by__isnull=True,
            source_ref__startswith=prefix)


class InvoiceTests(Base):
    def test_the_invoice_takes_the_place_of_the_order(self):
        pr, ln = self.purchase()
        self.sync()
        self.assertEqual((self.bal("5110"), self.bal("1430"),
                          self.bal("2010")),
                         (D("1000.00"), D("80.00"), D("-1080.00")))
        # the supplier billed less than the order: a discount at the counter
        inv, msg = self.enter(ln, net="950", gst="76", note="5% discount")
        self.assertIsNone(msg)
        r = self.sync()
        self.assertEqual((r["post"], r["reverse"], r["held"]), (1, 1, []))
        self.assertEqual((self.bal("5110"), self.bal("1430"),
                          self.bal("2010")),
                         (D("950.00"), D("76.00"), D("-1026.00")))
        e = self.live("PINV:").get()
        self.assertEqual((e.date, e.source_ref),
                         (date(2026, 8, 15), f"PINV:{inv.id}"))
        self.assertIn("INV-501", e.memo)
        self.assertIn(pr.ref, e.memo)
        # the cost keeps the order's site and head; the supplier is named
        cost = e.lines.get(account__code="5110")
        self.assertEqual((cost.site, cost.cost_head.code),
                         (self.site, "MATERIALS"))
        self.assertEqual(e.lines.get(account__code="2010").party,
                         "Sonee Hardware")
        self.assertFalse(self.live("PRI:").exists())
        # the supplier's account shows the invoice — not the order that
        # gave way to it and that order's reversal
        st = supplier_ledger.statement("Sonee Hardware")
        self.assertEqual([(r["debit"], r["credit"]) for r in st["rows"]],
                         [(D("0.00"), D("1026.00"))])
        self.assertEqual((st["debit"], st["closing"]),
                         (D("0.00"), D("1026.00")))
        # and nothing moves on the next run
        r = self.sync()
        self.assertEqual((r["post"], r["reverse"]), (0, 0))

    def test_paid_before_the_invoice_is_an_advance_until_it_comes(self):
        """The accountants' own sequence: the voucher is paid, then the
        goods and the tax invoice arrive."""
        posting.save_settings({"invoice_from": "2026-08-01"}, self.finance)
        pr, ln = self.purchase()
        r = self.sync()
        self.assertEqual(r["post"], 0)       # waits for its invoice
        self.pay(pr, ln)
        self.sync()
        self.assertEqual((self.bal("5110"), self.bal("2010"),
                          self.bal(self.bank)),
                         (D("0.00"), D("1080.00"), D("-1080.00")))
        row = supplier_ledger.balances()["rows"][0]
        self.assertEqual((row["party"], row["state"], row["balance"]),
                         ("Sonee Hardware", "advance", D("-1080.00")))
        self.enter(ln)
        self.sync()
        self.assertEqual((self.bal("5110"), self.bal("1430"),
                          self.bal("2010")),
                         (D("1000.00"), D("80.00"), D("0.00")))
        self.assertEqual(supplier_ledger.balances()["rows"][0]["state"],
                         "settled")

    def test_an_earlier_purchase_stays_at_its_order_until_invoiced(self):
        posting.save_settings({"invoice_from": "2026-09-01"}, self.finance)
        self.purchase()                       # authorised 10 August
        self.assertEqual(self.sync()["post"], 1)
        self.assertEqual(self.bal("5110"), D("1000.00"))
        self.assertEqual(self.c.get("/api/v1/ledger/posting")
                         .data["invoice_from"], date(2026, 9, 1))
        r = self.c.post("/api/v1/ledger/posting",
                        {"invoice_from": "2025-06-01"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_part_deliveries_leave_the_rest_at_the_order(self):
        _pr, ln = self.purchase()
        self.enter(ln, net="400", gst="32", more_to_come="true")
        self.sync()
        # 400 by invoice, the other 600 still at the order's figures
        self.assertEqual((self.bal("5110"), self.bal("1430"),
                          self.bal("2010")),
                         (D("1000.00"), D("80.00"), D("-1080.00")))
        self.assertEqual(self.live("PINV:").count(), 1)
        self.assertEqual(self.live("PRI:").get().lines.get(
            account__code="5110").debit, D("600.00"))
        d = supplier_invoices.purchases({})
        self.assertEqual((d["rows"][0]["state"], d["counts"]["part"]),
                         ("part", 1))
        # the last one closes it, a little under the order
        self.enter(ln, invoice_no="INV-502", net="580", gst="46.40")
        self.sync()
        self.assertEqual((self.bal("5110"), self.bal("2010")),
                         (D("980.00"), D("-1058.40")))
        row = supplier_invoices.purchases({})["rows"][0]
        self.assertEqual((row["state"], row["difference"]),
                         ("invoiced", D("-21.60")))

    def test_gst_without_a_tax_invoice_is_part_of_the_cost(self):
        _pr, ln = self.purchase()
        inv, _ = self.enter(ln, tax_invoice_held="false")
        self.assertFalse(inv.tax_invoice_held)
        self.sync()
        self.assertEqual((self.bal("5110"), self.bal("1430"),
                          self.bal("2010")),
                         (D("1080.00"), D("0.00"), D("-1080.00")))

    def test_the_same_invoice_is_not_entered_twice_and_a_void_undoes_it(self):
        _pr, ln = self.purchase()
        _pr2, ln2 = self.purchase(net="500", gst="40")
        inv, _ = self.enter(ln, net="900", gst="72")
        _, msg = self.enter(ln2, invoice_no="inv-501")
        self.assertIn("already entered", msg)
        # the same number from another supplier is another invoice
        _pr3, ln3 = self.purchase(vendor="Lily Enterprises")
        self.assertIsNone(self.enter(ln3)[1])
        self.sync()
        self.assertEqual(self.bal("5110"), D("900") + D("500") + D("1000"))
        self.assertEqual(supplier_invoices.void(inv, self.finance, ""),
                         "Say why the invoice is being voided.")
        self.assertIsNone(supplier_invoices.void(inv, self.finance,
                                                 "wrong purchase"))
        self.sync()
        # back at the order's figure, the invoice's entry reversed
        self.assertEqual(self.bal("5110"), D("2500.00"))
        self.assertEqual(self.live("PINV:").count(), 1)
        self.assertIsNone(self.enter(ln2, invoice_no="INV-501")[1])

    def test_what_cannot_be_an_invoice(self):
        _pr, ln = self.purchase()
        for kw, said in (
                ({"invoice_no": " "}, "invoice number"),
                ({"invoice_date": ""}, "date on the invoice"),
                ({"invoice_date": "2099-01-01"}, "future"),
                ({"invoice_date": "2025-12-30"}, "books start"),
                ({"net": "0"}, "before GST"),
                ({"net": "abc"}, "not a number"),
                ({"gst": "2000"}, "more than"),
                ({"line": 999999}, "not in Planet's cost ledger")):
            self.assertIn(said, self.enter(ln, **kw)[1], kw)
        self.assertFalse(SupplierInvoice.objects.exists())
        # a closed period takes no invoice dated inside it
        CompanyParameter.objects.update_or_create(
            key="books_lock_date", defaults={"value": "2026-08-31"})
        self.assertIn("closed up to", self.enter(ln)[1])

    def test_a_dollar_purchase_carries_its_dollars(self):
        pr, ln = self.purchase(net="100", gst="0", vendor="Marine Parts Co",
                               currency="USD")
        self.enter(ln, net="100", gst="0")
        self.pay(pr, ln, net="100", gst="0", currency="USD", bank="usd")
        self.sync()
        st = supplier_ledger.statement("Marine Parts Co")
        self.assertTrue(st["has_usd"])
        self.assertEqual((st["usd_credit"], st["usd_debit"], st["credit"],
                          st["closing"], st["usd_closing"]),
                         (D("100.00"), D("100.00"), D("1542.00"), D("0.00"),
                          D("0.00")))
        inv_row = next(r for r in st["rows"] if r["credit"])
        self.assertEqual((inv_row["usd_credit"], inv_row["credit"]),
                         (D("100.00"), D("1542.00")))
        # the payables account's own ledger tells both as well
        led = ledger.account_ledger(self.acc["2010"])
        self.assertEqual((led["fc"], led["fc_credit"], led["fc_closing"]),
                         ("USD", D("100.00"), D("0.00")))
        # and the dollar bank account
        bank = ledger.account_ledger(self.usd)
        self.assertEqual((bank["fc"], bank["fc_closing"], bank["closing"]),
                         ("USD", D("-100.00"), D("-1542.00")))


class ScreenTests(Base):
    def test_the_list_the_entry_and_who_may(self):
        _pr, ln = self.purchase()
        self.purchase(net="300", gst="24", vendor="Lily Enterprises")
        d = self.c.get(URL).data
        self.assertEqual((d["total"], d["counts"]["awaiting"], d["can_edit"]),
                         (2, 2, True))
        row = next(r for r in d["rows"] if r["vendor"] == "Sonee Hardware")
        self.assertEqual((row["tin"], row["total"], row["po_ref"],
                          row["state"]),
                         ("1004567GST501", D("1080.00"), "PO-VKR-001",
                          "awaiting"))
        self.assertEqual(self.c.get(URL, {"q": "lily"}).data["total"], 1)
        r = self.c.post(URL, {
            "line": ln.id, "invoice_no": "INV-77", "invoice_date": "2026-08-15",
            "net": "1000", "gst": "80", "tax_invoice_held": "true",
            "attachment": SimpleUploadedFile("inv.pdf", b"%PDF-1.4 x",
                                             content_type="application/pdf")},
            format="multipart")
        self.assertEqual(r.status_code, 201, r.data)
        # posted at once, the rule being on
        self.assertEqual(self.live("PINV:").count(), 1)
        d = self.c.get(URL, {"state": "invoiced"}).data
        inv = d["rows"][0]["invoices"][0]
        self.assertEqual((d["total"], inv["invoice_no"], bool(inv["entry"]),
                          bool(inv["attachment"])),
                         (1, "INV-77", True, True))
        # the signatory reads; only Finance enters or voids
        sig = APIClient()
        sig.force_authenticate(self.signatory)
        self.assertEqual(sig.get(URL).status_code, 200)
        self.assertFalse(sig.get(URL).data["can_edit"])
        self.assertEqual(sig.post(URL, {"line": ln.id}).status_code, 403)
        self.assertEqual(sig.post(f"{URL}/{inv['id']}/void",
                                  {"reason": "x"}).status_code, 403)
        pm = APIClient()
        pm.force_authenticate(make_user("pm9", User.Role.PM))
        self.assertEqual(pm.get(URL).status_code, 403)
        r = self.c.post(f"{URL}/{inv['id']}/void", {"reason": "wrong figures"},
                        format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.live("PINV:").count(), 0)
        self.assertEqual(self.c.get(URL, {"state": "awaiting"}).data["total"],
                         2)

    def test_the_supplier_carries_its_tin_and_registration(self):
        buyer = APIClient()
        buyer.force_authenticate(make_user("buy", User.Role.HO_PURCHASING))
        r = buyer.post("/api/v1/suppliers", {
            "name": "Reefside Traders", "category": "LOCAL",
            "tin": "1099001GST001", "reg_no": "C-0456/2019"}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        s = Supplier.objects.get(name="Reefside Traders")
        self.assertEqual((s.tin, s.reg_no), ("1099001GST001", "C-0456/2019"))
        # accounts hold the invoice: they may set these two, nothing else
        lily = Supplier.objects.create(name="Lily Enterprises")
        r = self.c.post(f"/api/v1/ledger/suppliers/{lily.id}/tax-details",
                        {"tin": " 1011223GST001 ", "name": "Renamed"},
                        format="json")
        self.assertEqual(r.status_code, 200, r.data)
        lily.refresh_from_db()
        self.assertEqual((lily.tin, lily.name),
                         ("1011223GST001", "Lily Enterprises"))
        self.assertEqual(buyer.post(
            f"/api/v1/ledger/suppliers/{lily.id}/tax-details",
            {"tin": "x"}, format="json").status_code, 403)

    def test_the_supplier_ledger_and_its_export(self):
        pr, ln = self.purchase()
        self.enter(ln)
        self.pay(pr, ln, net="500", gst="40")       # half of it
        _pr2, _ln2 = self.purchase(net="300", gst="24",
                                   vendor="Lily Enterprises")
        self.sync()
        d = self.c.get("/api/v1/ledger/suppliers").data
        by = {r["party"]: r for r in d["rows"]}
        self.assertEqual((by["Sonee Hardware"]["balance"],
                          by["Sonee Hardware"]["tin"],
                          by["Lily Enterprises"]["balance"]),
                         (D("540.00"), "1004567GST501", D("324.00")))
        self.assertEqual((d["totals"]["owed"], d["totals"]["advance"]),
                         (D("864.00"), D("0.00")))
        # … which is what the payables account says
        self.assertEqual(d["totals"]["net"], -self.bal("2010"))
        st = self.c.get("/api/v1/ledger/suppliers/statement",
                        {"party": "sonee  hardware"}).data
        self.assertEqual((len(st["rows"]), st["credit"], st["debit"],
                          st["closing"]),
                         (2, D("1080.00"), D("540.00"), D("540.00")))
        self.assertEqual(st["rows"][-1]["balance"], D("540.00"))
        # as at a day before the payment, the whole invoice... is not there
        # yet either: the invoice is dated the 15th, the payment the 12th
        early = self.c.get("/api/v1/ledger/suppliers",
                           {"as_of": "2026-08-13"}).data
        self.assertEqual({r["party"]: r["balance"] for r in early["rows"]}
                         ["Sonee Hardware"], D("-540.00"))
        for url in ("/api/v1/ledger/suppliers?export=xlsx",
                    "/api/v1/ledger/suppliers/statement?party=Sonee+Hardware"
                    "&export=xlsx",
                    f"/api/v1/ledger/accounts/{self.acc['2010'].id}/ledger"
                    "?export=xlsx"):
            r = self.c.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertIn("spreadsheetml", r["Content-Type"])

    def test_the_invoice_is_on_the_input_tax_statement(self):
        _pr, ln = self.purchase()
        _pr2, ln2 = self.purchase(net="300", gst="24",
                                  vendor="Lily Enterprises")
        self.enter(ln)
        self.enter(ln2, invoice_no="L-9", net="300", gst="24")
        # entered, but not yet in the books: left off, and said
        d = gst_return.build(date(2026, 8, 1), date(2026, 8, 31))
        self.assertEqual(d["input"], [])
        self.assertIn("not in the books yet", " ".join(d["warnings"]))
        self.sync()
        d = gst_return.build(date(2026, 8, 1), date(2026, 8, 31))
        rows = {r["supplier"]: r for r in d["input"]}
        s = rows["Sonee Hardware"]
        self.assertEqual((s["supplier_tin"], s["invoice_no"], s["date"],
                          s["net"], s["gst"]["8"], s["missing_tin"]),
                         ("1004567GST501", "INV-501", date(2026, 8, 15),
                          D("1000.00"), D("80.00"), False))
        self.assertTrue(rows["Lily Enterprises"]["missing_tin"])
        self.assertEqual(d["input_total"]["gst"], D("104.00"))
        self.assertEqual(next(b["amount"] for b in d["boxes"]
                              if b["box"] == 7), 104)
        # nothing of these is left among the unexplained GST entries
        self.assertEqual(d["other_entries"], [])
        # a purchase still at its order's figure is not on the statement
        self.purchase(net="100", gst="8", vendor="Third Co")
        self.sync()
        d = gst_return.build(date(2026, 8, 1), date(2026, 8, 31))
        self.assertEqual(len(d["input"]), 2)
        self.assertEqual(len(d["other_entries"]), 1)
        wb = gst_return.input_statement_xlsx(d)
        cells = [c.value for row in wb.active.iter_rows() for c in row]
        self.assertIn("INV-501", cells)


class WagesTests(PostingBase):
    def run_of(self, month, locked, labour, currency="MVR", **line):
        run = PayrollRun.objects.create(
            ref=f"PAY-VKR-2026-{month:02d}-{currency}", site=self.site,
            kind="MONTHLY", currency=currency, year=2026, month=month,
            working_days=26, status="LOCKED", created_by=self.finance,
            locked_at=datetime(*locked, 9, 0, tzinfo=tz.utc))
        self.cost("LABOUR", labour, source="STAFF", staff_year=2026,
                  staff_month=month, payroll_run=run, currency=currency,
                  on=date(*locked))
        if line:
            emp = self.employee()
            PayrollLine.objects.create(run=run, employee=emp, site=self.site,
                                       basic_pay=12000, **line)
        return run

    def employee(self):
        from .models import Employee
        n = Employee.objects.count() + 1
        return Employee.objects.create(
            emp_no=f"EMP-{n:04d}", full_name=f"Worker {n}", basic_pay=12000,
            currency="MVR", join_date=date(2026, 1, 1))

    def test_a_months_wages_are_owed_on_its_last_day(self):
        run = self.run_of(10, (2026, 11, 6), "90000", advance=D("5000"),
                          loan=D("1000"), penalty=D("200"))
        r = self.post("payroll")["payroll"]
        self.assertEqual((r["post"], r["held"]), (1, []))
        e = JournalEntry.objects.get(source_type="P_STAFF")
        self.assertEqual((e.date, e.source_ref),
                         (date(2026, 10, 31), f"RUN:{run.id}"))
        self.assertIn("October 2026", e.memo)
        # gross to site wages; advances and loans, fines, and the rest owed
        self.assertEqual((self.bal("5130"), self.bal("1350"),
                          self.bal("8010"), self.bal("2140")),
                         (D("90000.00"), D("-6000.00"), D("-200.00"),
                          D("-83800.00")))
        self.assertEqual(e.lines.get(account__code="5130").site, self.site)
        self.assertEqual(self.post("payroll")["payroll"]["post"], 0)

    def test_nothing_before_the_lock_and_a_settlement_on_its_day(self):
        # the timesheet estimate Planet keeps for an open month is not wages
        # in the books
        self.cost("LABOUR", "40000", source="STAFF", staff_year=2026,
                  staff_month=11)
        self.assertEqual(self.post("payroll")["payroll"]["post"], 0)
        self.assertEqual(self.bal("5130"), D("0.00"))
        # a man paid off on the 12th: owed that day, not on the 30th
        self.run_of(11, (2026, 11, 12), "7000")
        self.post("payroll")
        self.assertEqual(JournalEntry.objects.get(source_type="P_STAFF").date,
                         date(2026, 11, 12))

    def test_dollar_wages_carry_their_dollars(self):
        self.run_of(9, (2026, 10, 4), "1000", currency="USD",
                    advance=D("100"))
        self.post("payroll")
        owed = JournalEntry.objects.get(source_type="P_STAFF").lines.get(
            account__code="2140")
        self.assertEqual((owed.credit, owed.currency, owed.amount_fc),
                         (D("13878.00"), "USD", D("900.00")))
        self.assertEqual((self.bal("5130"), self.bal("1350")),
                         (D("15420.00"), D("-1542.00")))
