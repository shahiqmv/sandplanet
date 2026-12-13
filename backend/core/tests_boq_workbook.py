"""A tender priced in the client's own Excel files (owner 2026-12-13).

The QS team prices in the client's workbooks — one for each bill, a sheet
for each section, a summary in each and a grand summary over them — and
sends the same files back. Planet reads them as they stand, checks what it
read against the workbook's own figures, and reads them again when the
rates change. The workbooks here are invented.
"""
import io
import json
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook

from . import boq_workbook
from . import tenders as svc
from .models import Attachment, AuditLog, BoqItem, BoqPackage, User
from .tests import make_user
from .tests_boq_packages import Base

D = Decimal
XLSX = ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

SITE = [  # (no, description, qty, unit, rate)
    ("", "EXCAVATION", None, None, None),
    ("A", "Excavate for foundations", 120, "m3", 14.5),
    ("B", "Dispose of surplus", 80, "m3", 6.25),
]
CONCRETE = [
    ("", "IN-SITU CONCRETE", None, None, None),
    ("A", "Pile cap", 40, "m3", 310),
    ("B", "Tie beam", 25.5, "m3", 318.4),
    ("", "REINFORCEMENT", None, None, None),
    ("A", "Pile cap", 3200, "kg", 2.5),
]


def section(wb, sheet, title, lines, extra=()):
    """A section sheet laid out as a client's QS lays one out: titles, the
    header on row 4, a currency line under it, a page total and a
    collection at the foot. Returns the cell its total sits in."""
    ws = wb.create_sheet(sheet)
    ws["C1"], ws["C2"], ws["C3"] = "SAMPLE RESORT", "BILL", title
    for col, h in zip("CDEFGH", ("NO.", "DESCRIPTION", "QTY.", "UNIT",
                                 "RATE", "AMOUNT")):
        ws[f"{col}4"] = h
    ws["G5"] = ws["H5"] = "USD"
    ws["D7"] = title                       # the title again, as a heading
    r, total = 9, D("0")
    for no, desc, qty, unit, rate in lines:
        ws[f"C{r}"], ws[f"D{r}"] = no or None, desc
        if unit:
            ws[f"E{r}"], ws[f"F{r}"], ws[f"G{r}"] = qty, unit, rate
            if rate is not None and qty is not None:
                amount = round(qty * rate, 2)
                ws[f"H{r}"] = amount
                total += D(str(amount))
        r += 2
    for cells in extra:                    # rows the test lays out itself
        for col, v in cells.items():
            ws[f"{col}{r}"] = v
        if isinstance(cells.get("H"), (int, float)):
            total += D(str(cells["H"]))
        r += 2
    ws[f"C{r}"], ws[f"G{r}"], ws[f"H{r}"] = ("Total Carried to Collection",
                                             "USD", float(total))
    ws[f"D{r + 2}"] = title + " (CONT'D..)"
    ws[f"D{r + 4}"] = "COLLECTION"
    ws[f"D{r + 6}"], ws[f"H{r + 6}"] = "Page No. 1", f"=H{r}"
    ws[f"E{r + 8}"] = 12345.67             # a stray figure beside the bill
    return f"'{sheet}'!H{r}", total


def bill(title, sections, prelims=None, tax=None, summary=True):
    """A bill workbook: a fly sheet, a summary and a sheet for each
    section. Returns its bytes."""
    wb = Workbook()
    wb.active.title = "GS.Fly"
    wb.active["B20"] = "GRAND SUMMARY"
    ws = wb.create_sheet("GRAND SUMMARY") if summary else None
    if ws is not None:
        ws["A1"], ws["A2"] = "SAMPLE RESORT DEVELOPMENT", title
        ws["A5"], ws["B5"], ws["E5"] = ("ITEM", "DESCRIPTION",
                                        "TOTAL AMOUNT (USD)")
    r = 7
    for code, name, sheet, lines, extra in sections:
        cell, _total = section(wb, sheet, name, lines, extra)
        if ws is not None:
            ws[f"A{r}"], ws[f"B{r}"], ws[f"E{r}"] = code, name, f"={cell}"
            r += 2
    if ws is not None:
        ws[f"B{r}"], ws[f"E{r}"] = "SUB TOTAL", f"=SUM(E7:E{r - 1})"
        r += 2
        if prelims is not None:
            ws[f"A{r}"], ws[f"B{r}"], ws[f"E{r}"] = (
                "PR", "PRELIMINARIES & GENERAL ITEMS", prelims)
            r += 2
        if tax is not None:
            ws[f"B{r}"], ws[f"E{r}"] = "GST 8%", tax
            r += 2
        ws[f"A{r}"], ws[f"E{r}"] = ("TOTAL CARRIED TO GRAND SUMMARY",
                                    f"=E{r - 4}+E{r - 2}")
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def grand(figures):
    wb = Workbook()
    ws = wb.active
    ws.title = "GRAND SUMMARY"
    ws["A1"], ws["A2"] = "SAMPLE RESORT DEVELOPMENT", "GRAND SUMMARY OF TENDER"
    ws["A5"], ws["B5"], ws["E5"] = "ITEM", "DESCRIPTION", "TOTAL AMOUNT (USD)"
    r = 7
    for no, name, amount in figures:
        ws[f"A{r}"], ws[f"B{r}"], ws[f"E{r}"] = no, name, amount
        r += 2
    ws[f"B{r}"], ws[f"E{r}"] = "GST 8%", 1.0
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def villas(rate=14.5, extra=(), concrete=CONCRETE):
    site = [(a, b, c, d, rate if b == "Excavate for foundations" else e)
            for a, b, c, d, e in SITE]
    return bill("BILL NO. 01 - GUEST VILLAS", [
        ("B", "SECTION B : SITE WORKS", "Sec. B (Site Works)", site, extra),
        ("C", "SECTION C : CONCRETE WORKS", "Sec. C (Concrete Works) ",
         concrete, ()),
    ], prelims=1500, tax=100)


def jetty():
    return bill("BILL NO. 02 - JETTY WORKS", [
        ("B", "SECTION B : PILING", "Sec. B (Piling)",
         [("A", "Driven piles", 60, "No", 950)], ()),
    ])


# Site works 1,740 + 500 · Concrete 12,400 + 8,119.20 + 8,000 · prelims 1,500
VILLAS_TOTAL = D("32259.20")
JETTY_TOTAL = D("57000")


class WorkbookBase(Base):
    def up(self, files, commit=False, choices=None, client=None):
        body = {"files": [SimpleUploadedFile(n, b, content_type=XLSX)
                          for n, b in files]}
        if commit:
            body["commit"] = "1"
        if choices:
            body["choices"] = json.dumps(choices)
        return (client or self.client).post(
            f"{self.url}/boq/workbooks", body, format="multipart")

    def boq(self):
        return svc.boq_for(self.tender())

    def lines(self, name):
        return list(BoqItem.objects.filter(
            boq=self.boq(), package__name=name, is_heading=False).order_by(
            "sort_order"))


class ReadingTests(WorkbookBase):
    def test_looking_writes_nothing_and_says_what_the_files_hold(self):
        r = self.up([("Bill 01 - Villas.xlsx", villas()),
                     ("Bill 02 - Jetty.xlsx", jetty())])
        self.assertEqual(r.status_code, 200, r.data)
        self.assertIsNone(self.boq())
        self.assertFalse(Attachment.objects.filter(kind="TENDER_BILL").exists())
        v, j = r.data["files"]
        self.assertEqual((v["kind"], v["boq_name"], v["into"]),
                         ("bill", "BILL NO. 01 - GUEST VILLAS", None))
        self.assertEqual(
            [(s["name"], s["lines"], s["amount"], s["workbook"], s["agrees"])
             for s in v["sections"]],
            [("SECTION B : SITE WORKS", 2, "2240.00", "2240.00", True),
             ("SECTION C : CONCRETE WORKS", 3, "28519.20", "28519.20", True)])
        self.assertEqual([(a["code"], a["amount"]) for a in v["addons"]],
                         [("PR", "1500.00")])
        self.assertEqual((v["tax"]["rate"], v["tax"]["amount"]),
                         ("8", "100.00"))
        self.assertEqual((v["total"], v["workbook_total"], v["agrees"]),
                         (str(VILLAS_TOTAL), str(VILLAS_TOTAL), True))
        self.assertEqual((j["total"], j["agrees"]), ("57000.00", True))

    def test_a_section_that_does_not_come_to_its_figure_is_said(self):
        """The summary carries what the sheet's own total says; a rate typed
        over since, with the total not recalculated, shows as a difference."""
        wb = villas()
        from openpyxl import load_workbook
        book = load_workbook(io.BytesIO(wb))
        book["Sec. B (Site Works)"]["G11"] = 20      # was 14.5, 120 m3
        out = io.BytesIO()
        book.save(out)
        v = self.up([("Bill 01.xlsx", out.getvalue())]).data["files"][0]
        site = v["sections"][0]
        self.assertEqual((site["amount"], site["workbook"], site["agrees"]),
                         ("2900.00", "2240.00", False))
        self.assertEqual(site["odd_rows"], [11])
        self.assertFalse(v["agrees"])

    def test_what_is_not_a_line_is_not_read_as_one(self):
        """Page totals, the collection, the title repeated, the header on a
        later page and a stray figure beside the schedule."""
        reading = boq_workbook.read(io.BytesIO(villas()), "v.xlsx")
        site = reading["sections"][0]
        self.assertEqual(
            [(r["description"], bool(r.get("is_heading")))
             for r in site["rows"]],
            [("EXCAVATION", True), ("Excavate for foundations", False),
             ("Dispose of surplus", False)])
        self.assertEqual(reading["left_out"], [])

    def test_a_sum_typed_where_there_is_no_rate_is_taken_as_the_sum(self):
        extra = (
            # against an item, and dividing into a rate
            {"C": "C", "D": "Dewatering", "E": 4, "F": "wk", "G": "PS",
             "H": 2000},
            # against an item, and not dividing
            {"C": "D", "D": "Hoarding", "E": 7, "F": "m", "G": "PS",
             "H": 1000},
            # on a line of its own, under the items it covers
            {"G": "PS", "H": 3000},
            # an item the client supplies
            {"C": "E", "D": "Topsoil", "E": 50, "F": "m3", "G": "By Client"},
            # a note, in the unit column
            {"D": "Rates include for working in water", "F": "Note"},
        )
        reading = boq_workbook.read(io.BytesIO(villas(extra=extra)), "v.xlsx")
        site = reading["sections"][0]
        got = {r["description"]: r for r in site["rows"]}
        self.assertEqual((got["Dewatering"]["qty"],
                          got["Dewatering"]["rate_combined"]),
                         (D("4.000"), D("500.000")))
        hoarding = got["Hoarding — sum for 7 m"]
        self.assertEqual((hoarding["qty"], hoarding["unit"],
                          hoarding["rate_combined"]),
                         (D("1"), "Sum", D("1000.000")))
        alone = next(r for r in site["rows"]
                     if r["description"].startswith("Provisional sum"))
        self.assertEqual(alone["rate_combined"], D("3000.000"))
        self.assertEqual(got["Topsoil"]["rate_text"], "By Client")
        self.assertTrue(got["Rates include for working in water"]
                        ["is_heading"])
        self.assertEqual((site["amount"], site["sums"]),
                         (D("8240.000000"), 3))
        self.assertEqual(site["workbook"], D("8240"))

    def test_a_workbook_with_no_bill_in_it_is_said_not_guessed(self):
        wb = Workbook()
        wb.active["A1"] = "Minutes of the pre-bid meeting"
        out = io.BytesIO()
        wb.save(out)
        r = self.up([("Minutes.xlsx", out.getvalue()),
                     ("notes.txt", b"not a workbook")])
        self.assertEqual([f["kind"] for f in r.data["files"]],
                         ["none", "none"])
        r = self.up([("Minutes.xlsx", out.getvalue())], commit=True)
        self.assertEqual(r.status_code, 400)
        self.assertIsNone(self.boq())

    def test_a_bill_with_no_summary_sheet_is_read_without_the_check(self):
        wb = bill("x", [("B", "SECTION B : PILING", "Sec. B (Piling)",
                         [("A", "Driven piles", 60, "No", 950)], ())],
                  summary=False)
        v = self.up([("Piling works.xlsx", wb)]).data["files"][0]
        self.assertEqual((v["boq_name"], v["total"], v["workbook_total"],
                          v["agrees"]),
                         ("Piling works", "57000.00", None, None))
        self.assertEqual(v["sections"][0]["name"], "SECTION B : PILING")


class LoadingTests(WorkbookBase):
    def load(self, **kw):
        r = self.up([("Bill 01 - Villas.xlsx", villas(**kw)),
                     ("Bill 02 - Jetty.xlsx", jetty()),
                     ("Grand Summary.xlsx", grand([
                         ("01", "BILL NO. 01 - GUEST VILLAS",
                          float(VILLAS_TOTAL)),
                         ("02", "BILL NO. 02 - JETTY WORKS", 56000)]))],
                    commit=True)
        self.assertEqual(r.status_code, 200, r.data)
        return r

    def test_each_workbook_becomes_a_boq_and_each_section_a_bill(self):
        r = self.load()
        by = {p["name"]: p for p in r.data["boq"]["packages"]}
        self.assertEqual(list(by), ["BILL NO. 01 - GUEST VILLAS",
                                    "BILL NO. 02 - JETTY WORKS"])
        v = by["BILL NO. 01 - GUEST VILLAS"]
        self.assertEqual(D(str(v["amount"])), VILLAS_TOTAL)
        self.assertEqual([(b["name"], b["lines"]) for b in v["bills"]],
                         [("SECTION B : SITE WORKS", 2),
                          ("SECTION C : CONCRETE WORKS", 3),
                          ("PRELIMINARIES & GENERAL ITEMS", 1)])
        self.assertEqual(D(str(r.data["boq"]["total"])),
                         VILLAS_TOTAL + JETTY_TOTAL)
        prelims = self.lines("BILL NO. 01 - GUEST VILLAS")[-1]
        self.assertEqual((prelims.item_code, prelims.unit, prelims.qty,
                          prelims.rate_supply),
                         ("PR", "Sum", D("1"), D("1500")))

    def test_the_files_are_kept_as_the_tenders_bill_documents(self):
        self.load()
        kept = Attachment.objects.filter(document=self.tender().document,
                                         kind="TENDER_BILL")
        self.assertEqual(sorted(kept.values_list("file_name", flat=True)),
                         ["Bill 01 - Villas.xlsx", "Bill 02 - Jetty.xlsx",
                          "Grand Summary.xlsx"])
        p = BoqPackage.objects.get(name="BILL NO. 02 - JETTY WORKS")
        self.assertEqual((p.source_name, p.source_title),
                         ("Bill 02 - Jetty.xlsx",
                          "BILL NO. 02 - JETTY WORKS"))
        self.assertEqual(p.source_attachment.file_name,
                         "Bill 02 - Jetty.xlsx")

    def test_each_boq_says_how_it_compares_with_the_grand_summary(self):
        r = self.load()
        by = {p["name"]: p["source"]["check"]
              for p in r.data["boq"]["packages"]}
        self.assertTrue(by["BILL NO. 01 - GUEST VILLAS"]["grand"]["agrees"])
        j = by["BILL NO. 02 - JETTY WORKS"]["grand"]
        self.assertEqual((j["amount"], j["agrees"]), ("56000.00", False))

    def test_reading_is_recorded_without_its_figures(self):
        self.load()
        ev = AuditLog.objects.filter(event="BOQ_WORKBOOK_READ").order_by("id")
        self.assertEqual([e.detail["boq"] for e in ev],
                         ["BILL NO. 01 - GUEST VILLAS",
                          "BILL NO. 02 - JETTY WORKS"])
        self.assertEqual((ev[0].detail["lines"], ev[0].detail["new"]),
                         (6, True))
        self.assertNotIn("total", ev[0].detail)

    def test_a_bill_with_lines_in_no_boq_is_not_loaded_over(self):
        self.save(None, [{"section": "Bill 1", "description": "Works",
                          "unit": "LS", "qty": "1", "rate_combined": "10"}])
        self.assertTrue(self.up([("v.xlsx", villas())]).data["blocked"])
        r = self.up([("v.xlsx", villas())], commit=True)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.boq().items.count(), 1)

    def test_only_those_who_price_a_tender_load_its_workbooks(self):
        pm = make_user("wb_pm", User.Role.PM)
        self.client.force_authenticate(pm)
        r = self.up([("v.xlsx", villas())], commit=True)
        self.assertIn(r.status_code, (403, 404))
        self.assertIsNone(self.boq())


class ReadingAgainTests(WorkbookBase):
    def setUp(self):
        super().setUp()
        r = self.up([("Bill 01 - Villas.xlsx", villas())], commit=True)
        self.assertEqual(r.status_code, 200, r.data)
        self.name = "BILL NO. 01 - GUEST VILLAS"

    def test_the_same_workbook_priced_again_updates_its_boq(self):
        before = {i.description + i.unit: i.id for i in self.lines(self.name)}
        look = self.up([("Villas rev 2.xlsx", villas(rate=16))])
        v = look.data["files"][0]
        self.assertEqual(v["into"], BoqPackage.objects.get().id)
        self.assertEqual(
            {k: v["change"][k] for k in ("rates", "quantities", "added",
                                         "removed", "same")},
            {"rates": 1, "quantities": 0, "added": 0, "removed": 0,
             "same": 5})
        self.assertEqual((v["change"]["was"], v["change"]["by"]),
                         (str(VILLAS_TOTAL), "180.00"))
        r = self.up([("Villas rev 2.xlsx", villas(rate=16))], commit=True)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(BoqPackage.objects.count(), 1)
        after = {i.description + i.unit: i.id for i in self.lines(self.name)}
        self.assertEqual(after, before)            # every line is the same line
        self.assertEqual(D(str(r.data["boq"]["total"])),
                         VILLAS_TOTAL + D("180"))
        ev = AuditLog.objects.filter(event="BOQ_WORKBOOK_READ").order_by(
            "id").last()
        self.assertEqual((ev.detail["new"], ev.detail["rates"]), (False, 1))

    def test_the_copy_it_replaces_goes_unless_it_went_to_the_client(self):
        self.up([("Villas rev 2.xlsx", villas(rate=16))], commit=True)
        self.assertEqual(
            list(Attachment.objects.filter(kind="TENDER_BILL").values_list(
                "file_name", flat=True)), ["Villas rev 2.xlsx"])
        # the copy an issued revision carries stays on the record
        from django.utils import timezone
        rev = self.tender().document.current_revision
        rev.issued_at = timezone.now()
        rev.save(update_fields=["issued_at"])
        self.up([("Villas rev 3.xlsx", villas(rate=17))], commit=True)
        self.assertEqual(
            sorted(Attachment.objects.filter(kind="TENDER_BILL").values_list(
                "file_name", flat=True)),
            ["Villas rev 2.xlsx", "Villas rev 3.xlsx"])

    def test_a_line_added_and_a_line_taken_out(self):
        concrete = [c for c in CONCRETE if c[1] != "Tie beam"] + [
            ("B", "Column", 10, "m3", 400)]
        v = self.up([("v.xlsx", villas(concrete=concrete))]).data["files"][0]
        self.assertEqual((v["change"]["added"], v["change"]["removed"]),
                         (1, 1))
        self.up([("v.xlsx", villas(concrete=concrete))], commit=True)
        self.assertEqual(
            [i.description for i in self.lines(self.name)
             if i.section == "SECTION C : CONCRETE WORKS"],
            ["Pile cap", "Pile cap", "Column"])

    def test_two_lines_of_the_same_words_are_told_apart(self):
        """Pile cap in m3 under concrete and in kg under reinforcement."""
        ids = {(i.description, i.unit): i.id for i in self.lines(self.name)}
        concrete = [(a, b, c, d, 3.0 if d == "kg" else e)
                    for a, b, c, d, e in CONCRETE]
        self.up([("v.xlsx", villas(concrete=concrete))], commit=True)
        got = {(i.description, i.unit): i for i in self.lines(self.name)}
        self.assertEqual(got[("Pile cap", "kg")].id, ids[("Pile cap", "kg")])
        self.assertEqual(got[("Pile cap", "kg")].rate_supply, D("3"))
        self.assertEqual(got[("Pile cap", "m3")].rate_supply, D("310"))

    def test_a_cost_worked_in_planet_stays_and_its_markup_follows(self):
        line = next(i for i in self.lines(self.name)
                    if i.description == "Excavate for foundations")
        BoqItem.objects.filter(pk=line.pk).update(unit_cost=D("10"),
                                                  markup_percent=D("45"))
        self.up([("v.xlsx", villas(rate=16))], commit=True)
        line.refresh_from_db()
        self.assertEqual((line.rate_supply, line.unit_cost,
                          line.markup_percent),
                         (D("16"), D("10"), D("60.00")))

    def test_a_workbook_can_be_sent_to_a_boq_by_name_or_left_out(self):
        other = self.add("Jetty")
        r = self.up([("Marine.xlsx", jetty())], commit=True,
                    choices={"Marine.xlsx": {"into": other}})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(len(self.lines("Jetty")), 1)
        r = self.up([("Marine.xlsx", jetty())], commit=True,
                    choices={"Marine.xlsx": {"into": "skip"}})
        self.assertEqual(r.status_code, 400)
        r = self.up([("Marine.xlsx", jetty())], commit=True,
                    choices={"Marine.xlsx": {"into": "new",
                                             "name": "Arrival jetty"}})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(len(self.lines("Arrival jetty")), 1)

    def test_a_closed_tender_is_not_read_over(self):
        doc = self.tender().document
        doc.status = "LOST"
        doc.save(update_fields=["status"])
        r = self.up([("v.xlsx", villas(rate=16))], commit=True)
        self.assertEqual(r.status_code, 400)
