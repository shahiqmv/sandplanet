"""Price help (owner 2026-12-01): the QS looks up what the company has paid
for a thing — vendors, dates and prices — instead of chasing Purchasing."""
import tempfile
from datetime import date
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from . import price_help as ph
from .models import (CostHead, Document, DocumentLine, DocumentRevision,
                     ImportOrder, ImportOrderLine, Item, Quotation,
                     QuotationLine, Site, StockLot, Supplier, User)
from .tests import make_user

D = Decimal


class PriceHelpTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(code="HDR", name="Hudhuranfushi",
                                        status=Site.Status.ACTIVE)
        self.qs = make_user("ph_qs", User.Role.QS)
        self.client = APIClient()
        self.client.force_authenticate(self.qs)
        self.hardware = Supplier.objects.create(name="Island Hardware")
        self.timber = Supplier.objects.create(name="Reef Timber")
        self.screw = Item.objects.create(
            code="ITM-90001", description="Drywall screw 50mm", unit="box")
        self.n = 0

    def bought(self, supplier, desc, rate, on, *, item=None, unit="box",
               status="APPROVED", awarded=True, void=False, currency="MVR",
               gst=True, quote_date=None, qty="10"):
        """A line of a supplier's quotation on a purchase request."""
        self.n += 1
        mr = Document.objects.create(
            doc_type="MR", ref=f"MR-9{self.n:02d}", site=self.site,
            doc_date=on, status="APPROVED", created_by=self.qs)
        rev = DocumentRevision.objects.create(document=mr, rev_label="R0",
                                              payload={}, created_by=self.qs)
        mr_line = DocumentLine.objects.create(
            revision=rev, line_no=1, item=item,
            free_text_desc="" if item else desc, unit=unit,
            qty_required=D(qty))
        pr = Document.objects.create(
            doc_type="PR", ref=f"PR-9{self.n:02d}", site=self.site,
            doc_date=on, status=status, is_void=void, created_by=self.qs)
        q = Quotation.objects.create(
            document=pr, supplier=supplier, created_by=self.qs,
            currency=currency, gst_applicable=gst, quote_date=quote_date)
        return QuotationLine.objects.create(
            quotation=q, line_no=1, supplier_desc=desc, unit=unit,
            qty=D(qty), rate=D(rate), amount=D(qty) * D(rate),
            awarded=awarded, mr_line=mr_line)

    def imported(self, desc, price, on, *, status="AUTHORISED", qty="200"):
        self.n += 1
        doc = Document.objects.create(
            doc_type="IPR", ref=f"IPR-9{self.n:02d}", site=self.site,
            doc_date=on, status=status, created_by=self.qs)
        order = ImportOrder.objects.create(
            document=doc, order_currency="USD", exchange_rate=D("15.42"),
            supplier=Supplier.objects.create(name=f"Guangzhou Fixings {self.n}",
                                             category="INTERNATIONAL"))
        head = CostHead.objects.get_or_create(
            name="Materials", defaults={"sort_order": 1})[0]
        return ImportOrderLine.objects.create(
            order=order, line_no=1, free_text_desc=desc, unit="pcs",
            order_qty=D(qty), unit_price=D(price), cost_head=head)

    def find(self, q, **extra):
        r = self.client.get("/api/v1/tenders/price-help", {"q": q, **extra})
        self.assertEqual(r.status_code, 200, r.data)
        return r.data

    def test_who_sold_it_when_and_for_how_much(self):
        self.bought(self.hardware, "Gypsum screw 2 inch (1000 pcs)", "185.50",
                    date(2026, 10, 12), item=self.screw)
        got = self.find("screw")
        self.assertEqual(got["total"], 1)
        row = got["results"][0]
        self.assertEqual(
            (row["supplier"], row["date"], D(str(row["price"])),
             row["currency"], row["unit"], row["ref"], row["site"],
             row["state"]),
            ("Island Hardware", date(2026, 10, 12), D("185.50"), "MVR",
             "box", "PR-901", "HDR", "Bought"))
        # the supplier's wording, and ours beside it
        self.assertEqual(row["description"], "Gypsum screw 2 inch (1000 pcs)")
        self.assertEqual((row["item"], row["item_code"]),
                         ("Drywall screw 50mm", "ITM-90001"))
        self.assertTrue(row["plus_gst"])

    def test_found_by_either_wording_and_by_the_vendor(self):
        self.bought(self.hardware, "Gypsum fixing 2 inch", "185",
                    date(2026, 10, 12), item=self.screw)
        self.assertEqual(self.find("gypsum")["total"], 1)     # supplier's
        self.assertEqual(self.find("drywall")["total"], 1)    # ours
        self.assertEqual(self.find("island")["total"], 1)     # the vendor
        self.assertEqual(self.find("ITM-90001")["total"], 1)  # the item code

    def test_every_word_must_be_there_and_a_plural_is_its_singular(self):
        self.bought(self.hardware, "Wood screw 50mm", "90", date(2026, 9, 1))
        self.bought(self.hardware, "Wood screw 75mm", "120", date(2026, 9, 2))
        self.bought(self.timber, "Plywood 12mm 8x4", "410", date(2026, 9, 3),
                    unit="sheet")
        self.assertEqual(self.find("screws")["total"], 2)
        self.assertEqual(self.find("screws 75mm")["total"], 1)
        self.assertEqual(self.find("screw plywood")["total"], 0)
        self.assertEqual(ph.words("Boxes of Screws, glass"),
                         ["box", "of", "screw", "glass"])

    def test_newest_first(self):
        self.bought(self.hardware, "Wire nail 2 inch", "30", date(2026, 3, 1))
        self.bought(self.timber, "Wire nail 2 inch", "34", date(2026, 11, 1))
        self.bought(self.hardware, "Wire nail 2 inch", "32", date(2026, 7, 1))
        self.assertEqual([D(str(r["price"])) for r in
                          self.find("nail")["results"]],
                         [D("34"), D("32"), D("30")])

    def test_the_request_dates_a_quote_that_has_no_date_of_its_own(self):
        self.bought(self.hardware, "Masking tape", "12", date(2026, 5, 5))
        self.bought(self.hardware, "Masking tape", "13", date(2026, 5, 9),
                    quote_date=date(2026, 5, 2))
        self.assertEqual([r["date"] for r in self.find("tape")["results"]],
                         [date(2026, 5, 5), date(2026, 5, 2)])

    def test_a_quote_not_yet_approved_is_a_quote_not_a_purchase(self):
        self.bought(self.hardware, "Sand paper", "5", date(2026, 6, 1),
                    status="SUBMITTED")
        self.bought(self.hardware, "Sand paper", "6", date(2026, 6, 2),
                    awarded=False)
        self.assertEqual({r["state"] for r in self.find("sand")["results"]},
                         {"Quoted"})

    def test_a_void_request_and_an_unpriced_line_are_not_prices(self):
        self.bought(self.hardware, "Cable tie", "8", date(2026, 6, 1),
                    void=True)
        self.bought(self.hardware, "Cable tie", "0", date(2026, 6, 2))
        self.assertEqual(self.find("cable")["total"], 0)

    def test_a_dollar_quote_says_so_and_an_unregistered_vendor_adds_no_gst(self):
        self.bought(self.timber, "Marine plywood 18mm", "42",
                    date(2026, 8, 1), currency="USD", gst=False)
        row = self.find("plywood")["results"][0]
        self.assertEqual((row["currency"], row["plus_gst"]), ("USD", False))

    def test_an_import_shows_the_suppliers_price_and_what_it_landed_at(self):
        ln = self.imported("Self drilling screw 4.2x25", "0.0120",
                           date(2026, 4, 1))
        self.imported("Self drilling screw 4.2x32", "0.0150",
                      date(2026, 4, 2), status="DRAFT")
        StockLot.objects.create(
            source_ipr_line=ln, free_text_desc=ln.free_text_desc, unit="pcs",
            qty_received=D("150"), qty_on_hand=D("150"),
            unit_landed_cost=D("0.2400"), received_date=date(2026, 5, 1))
        StockLot.objects.create(
            source_ipr_line=ln, free_text_desc=ln.free_text_desc, unit="pcs",
            qty_received=D("50"), qty_on_hand=D("50"),
            unit_landed_cost=D("0.2800"), received_date=date(2026, 5, 20))
        got = self.find("drilling screw")["results"]
        self.assertEqual([r["state"] for r in got],
                         ["Import quote", "Imported"])
        row = got[1]
        self.assertEqual((row["source"], D(str(row["price"])),
                          row["currency"], row["ref"]),
                         ("IMPORT", D("0.0120"), "USD", ln.order.document.ref))
        # weighted over what was received: (150 × 0.24 + 50 × 0.28) / 200
        self.assertEqual(D(str(row["landed_mvr"])), D("0.25"))
        self.assertIsNone(got[0]["landed_mvr"])               # not received

    def test_local_and_import_in_one_list_or_one_at_a_time(self):
        self.bought(self.hardware, "Hex bolt M10", "4", date(2026, 2, 1))
        self.imported("Hex bolt M10 galvanised", "0.11", date(2026, 6, 1))
        self.bought(self.hardware, "Hex bolt M10", "5", date(2026, 9, 1))
        self.assertEqual([r["source"] for r in self.find("bolt")["results"]],
                         ["LOCAL", "IMPORT", "LOCAL"])
        self.assertEqual(self.find("bolt", source="local")["total"], 2)
        self.assertEqual(self.find("bolt", source="import")["total"], 1)

    def test_a_long_list_comes_a_page_at_a_time(self):
        for i in range(ph.PAGE + 3):
            self.bought(self.hardware, f"Washer M{i}", "1",
                        date(2026, 1, 1 + i % 28))
        first = self.find("washer")
        self.assertEqual((first["total"], len(first["results"]),
                          first["more"]), (ph.PAGE + 3, ph.PAGE, True))
        rest = self.find("washer", offset=ph.PAGE)
        self.assertEqual((len(rest["results"]), rest["more"]), (3, False))
        keys = {r["key"] for r in first["results"] + rest["results"]}
        self.assertEqual(len(keys), ph.PAGE + 3)       # none twice, none lost

    def test_one_letter_is_not_a_search(self):
        self.bought(self.hardware, "Sealant", "20", date(2026, 6, 1))
        self.assertEqual(self.find("s")["results"], [])
        self.assertEqual(self.find("")["results"], [])

    def test_for_those_who_price_and_those_who_already_see_purchases(self):
        self.bought(self.hardware, "Sealant", "20", date(2026, 6, 1))
        for role, code in ((User.Role.DIRECTOR, 200), (User.Role.FINANCE, 200),
                           (User.Role.SIGNATORY, 200), (User.Role.PM, 403),
                           (User.Role.SITE_ENGINEER, 403),
                           (User.Role.SITE_ADMIN, 403)):
            self.client.force_authenticate(make_user(f"ph_{role}", role))
            r = self.client.get("/api/v1/tenders/price-help", {"q": "sealant"})
            self.assertEqual(r.status_code, code, role)

    @override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="price-help-"))
    def test_a_line_leads_to_the_quote_it_came_from(self):
        """Each line names the request or order it came from, and links the
        supplier's own quote — the proforma, for an import — where one is
        filed (owner 2026-12-07)."""
        filed = self.bought(self.hardware, "Hex bolt M12", "6",
                            date(2026, 9, 1))
        filed.quotation.file = SimpleUploadedFile(
            "island-quote.pdf", b"%PDF-1.4 quote", "application/pdf")
        filed.quotation.save(update_fields=["file"])
        self.bought(self.timber, "Hex bolt M12 zinc", "7", date(2026, 9, 2))
        ln = self.imported("Hex bolt M12 galvanised", "0.15",
                           date(2026, 9, 3))
        ln.order.proforma_invoice = SimpleUploadedFile(
            "pi.pdf", b"%PDF-1.4 proforma", "application/pdf")
        ln.order.save(update_fields=["proforma_invoice"])
        rows = {r["supplier"]: r for r in self.find("bolt m12")["results"]}
        local = rows["Island Hardware"]
        self.assertEqual(local["ref"], filed.quotation.document.ref)
        self.assertIn("island-quote", local["file_url"])
        self.assertEqual(local["file_label"], "Supplier quote")
        self.assertIsNone(rows["Reef Timber"]["file_url"])    # none filed
        imp = rows[ln.order.supplier.name]
        self.assertEqual(imp["ref"], ln.order.document.ref)
        self.assertIn("pi", imp["file_url"])
        self.assertEqual(imp["file_label"], "Proforma invoice")

    def test_it_writes_nothing(self):
        ln = self.bought(self.hardware, "Sealant", "20", date(2026, 6, 1))
        before = (QuotationLine.objects.count(), ln.rate)
        self.find("sealant")
        ln.refresh_from_db()
        self.assertEqual((QuotationLine.objects.count(), ln.rate), before)
