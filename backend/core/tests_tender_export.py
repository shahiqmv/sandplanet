"""Tender documents as Excel (owner 2026-12-01): the query sheet a client
answers in, and the submission pack for the client's own workings."""
from decimal import Decimal
from io import BytesIO

from openpyxl import load_workbook

from . import tenders as svc
from .models import Boq, User
from .tests import make_user
from .tests_tender_dual import DualOfferBase

D = Decimal


def book(resp, results=False):
    """The download as a workbook: its formulas, or (results=True) what a
    reader that calculates nothing shows in their place."""
    return load_workbook(BytesIO(resp.content), data_only=results)


def everything(wb):
    return [v for ws in wb for row in ws.iter_rows(values_only=True)
            for v in row if v is not None]


def rows_of(ws, start):
    return [r for r in ws.iter_rows(min_row=start, values_only=True)]


class QueryWorkbookTests(DualOfferBase):
    def setUp(self):
        super().setUp()
        self.tid = self.t["id"]
        q = self.act("query", {"subject": "Piling"}).data["queries"][0]
        self.qid, self.qref = q["id"], q["ref"]
        self.act("query-question", {"query_id": self.qid,
                                    "question": "Is the crane ours?",
                                    "reference": "Dwg C-101"})
        self.act("query-question", {"query_id": self.qid,
                                    "question": "Who pays the ferry?"})

    def act(self, action, data=None):
        return self.client.post(f"/api/v1/tenders/{self.tid}/{action}",
                                data or {}, format="json")

    def xlsx(self, qid=None):
        return self.client.get(
            f"/api/v1/tenders/{self.tid}/queries/{qid or self.qid}.xlsx")

    def test_a_cover_and_the_questions_with_room_to_answer(self):
        r = self.xlsx()
        self.assertEqual(r.status_code, 200)
        self.assertIn(f'{self.qref}.xlsx', r["Content-Disposition"])
        wb = book(r)
        self.assertEqual(wb.sheetnames, ["Cover", "Queries"])
        cover = everything(wb)
        self.assertIn("TENDER QUERY", cover)
        self.assertIn(self.qref, cover)             # under our reference
        self.assertIn("Adaaran", cover)             # to the client
        ws = wb["Queries"]
        self.assertEqual(rows_of(ws, 4), [
            ("No.", "Query", "Drawing / document reference", "Response",
             "Response date"),
            (1, "Is the crane ours?", "Dwg C-101", None, None),
            (2, "Who pays the ferry?", None, None, None)])
        # the cells to type in are the shaded ones
        self.assertNotEqual(ws["D5"].fill.fgColor.rgb, ws["B5"].fill.fgColor.rgb)

    def test_answers_on_record_are_carried(self):
        """Downloaded again later it is the record of what came back."""
        self.act("query-issue", {"query_id": self.qid})
        item = self.tender().queries.get().items.get(number=2)
        r = self.act("query-answer", {
            "query_id": self.qid, "item_id": item.id,
            "answer": "The resort.", "answered_on": "2026-11-20",
            "client_ref": "ADR/TQ/7"})
        self.assertEqual(r.status_code, 200, r.data)
        wb = book(self.xlsx())
        row = rows_of(wb["Queries"], 6)[0]
        self.assertEqual(row[3], "The resort.")
        self.assertEqual(row[4].date().isoformat(), "2026-11-20")
        self.assertIn("ADR/TQ/7", everything(wb))

    def test_a_question_is_never_run_as_a_formula(self):
        text = '=HYPERLINK("http://example.invalid","Open")'
        self.act("query-question", {"query_id": self.qid, "question": text})
        cell = book(self.xlsx())["Queries"]["B7"]
        self.assertEqual((cell.value, cell.data_type), (text, "s"))

    def test_a_sheet_with_no_questions_is_not_a_document(self):
        q = self.act("query", {}).data["queries"][1]
        r = self.xlsx(q["id"])
        self.assertEqual(r.status_code, 400)
        self.assertIn("no questions", r.data["detail"])

    def test_only_those_who_see_tenders(self):
        self.client.force_authenticate(
            make_user("tx_store", User.Role.SITE_ADMIN))
        self.assertEqual(self.xlsx().status_code, 403)


class PackWorkbookTests(DualOfferBase):
    """A single-currency offer; the dual one is its own class below."""

    ROWS = [
        {"description": "Bill 1 — Works"},
        {"item_code": "1.1", "description": "Remove louvres", "unit": "Nos",
         "qty": "2", "unit_cost": "61.237", "rate_combined": "86.411"},
        {"item_code": "1.2", "description": "Fascia boards", "unit": "m2",
         "qty": "26.8", "unit_cost": "9.173", "rate_combined": "12.345"},
        {"item_code": "1.3", "description": "Water for the works",
         "unit": "Item", "qty": "1", "price_note": "BY_CLIENT"},
    ]
    TOTAL = D("2") * D("86.411") + D("26.8") * D("12.345")     # 503.668

    def setUp(self):
        super().setUp()
        self.tid = self.open(currency="USD")["id"]
        self.price(self.tid, self.ROWS)

    def xlsx(self):
        return self.client.get(f"/api/v1/tenders/{self.tid}/submission.xlsx")

    def cleared(self, value="503.67"):
        self.clear(self.tid, value)
        r = self.xlsx()
        self.assertEqual(r.status_code, 200)
        return r

    def test_not_before_a_signatory_has_cleared_the_offer(self):
        r = self.xlsx()
        self.assertEqual(r.status_code, 400)
        self.assertIn("signatory has cleared", r.data["detail"])
        self.client.post(f"/api/v1/tenders/{self.tid}/send-for-approval",
                         {"value": "503.67"}, format="json")
        self.client.force_authenticate(self.director)
        self.client.post(f"/api/v1/tenders/{self.tid}/approve", {},
                         format="json")
        self.assertEqual(self.xlsx().status_code, 400)   # reviewed only
        self.client.force_authenticate(self.sig)
        self.client.post(f"/api/v1/tenders/{self.tid}/approve", {},
                         format="json")
        r = self.xlsx()
        self.assertEqual(r.status_code, 200)
        ref = self.tender(self.tid).document.ref
        self.assertIn(f"{ref}-R0-submission.xlsx", r["Content-Disposition"])
        self.assertEqual(book(r).sheetnames,
                         ["Cover", "Summary", "Terms", "Bill of Quantities"])

    def test_every_amount_is_quantity_times_rate(self):
        r = self.cleared()
        ws = book(r)["Bill of Quantities"]
        self.assertEqual([c.value for c in ws[4]],
                         ["Item", "Description", "Unit", "Qty", "Rate",
                          "Amount"])
        self.assertEqual(ws["A5"].value, "Bill 1 — Works")
        self.assertEqual((ws["D6"].value, ws["E6"].value, ws["F6"].value),
                         (2, 86.411, "=D6*E6"))
        self.assertEqual(ws["F7"].value, "=D7*E7")
        self.assertEqual((ws["A9"].value, ws["F9"].value),
                         ("Total", "=SUM(F5:F8)"))

    def test_the_amounts_read_where_nothing_calculates(self):
        """A phone's previewer does not work a formula out; it shows what
        the file says the formula came to."""
        ws = book(self.cleared(), results=True)["Bill of Quantities"]
        self.assertEqual(D(str(ws["F6"].value)), D("172.822"))
        self.assertEqual(D(str(ws["F7"].value)), D("330.846"))
        self.assertEqual(D(str(ws["F9"].value)), self.TOTAL)
        self.assertEqual(D(str(ws["F9"].value)),
                         Boq.objects.get(tender_id=self.tid).total)

    def test_a_line_answered_in_words_has_no_formula(self):
        ws = book(self.cleared())["Bill of Quantities"]
        self.assertEqual((ws["B8"].value, ws["E8"].value, ws["F8"].value),
                         ("Water for the works", None, "By client"))

    def test_the_summary_is_the_offer_as_approved(self):
        t = self.tender(self.tid)
        t.gst_percent = D("8")
        t.save(update_fields=["gst_percent"])
        ws = book(self.cleared())["Summary"]
        got = {r[1]: r[2] for r in rows_of(ws, 6) if r[1]}
        stack = svc.money_stack(self.tender(self.tid), self.TOTAL)
        self.assertEqual(D(str(got["Sub total"])), D("503.67"))
        self.assertEqual(D(str(got["GST at 8%"])), stack["gst"])
        self.assertEqual(
            D(str(got["Grand total (USD)"])),
            stack["grand_total"].quantize(D("0.01")))
        # fixed figures — what was approved does not move with the sheet
        self.assertFalse(any(isinstance(v, str) and v.startswith("=")
                             for v in got.values()))

    def test_cost_and_markup_never_leave_the_building(self):
        wb = book(self.cleared(), results=True)
        seen = everything(wb)
        text = " ".join(str(v) for v in seen).lower()
        for word in ("cost", "markup", "margin"):
            self.assertNotIn(word, text)
        for figure in ("61.237", "9.173"):
            self.assertNotIn(figure, text)

    def test_the_cover_names_the_approvals_on_record(self):
        seen = everything(book(self.cleared()))
        self.assertIn("Du_Dir", seen)                # reviewed by
        self.assertIn("Du_Sig", seen)                # approved by
        self.assertTrue(any("signed proposal governs" in str(v)
                            for v in seen))

    def test_a_split_bill_carries_both_rates(self):
        self.price(self.tid, [
            {"description": "Bill 1"},
            {"description": "Tiling", "unit": "m2", "qty": "10",
             "unit_cost": "5", "rate_supply": "12.50",
             "rate_install": "7.50"},
            {"description": "Fix only", "unit": "Nos", "qty": "4",
             "labour_cost": "5", "rate_install": "25"}])
        r = self.cleared("300")
        ws = book(r)["Bill of Quantities"]
        self.assertEqual([c.value for c in ws[4]][4:],
                         ["Material", "Labour", "Amount"])
        self.assertEqual((ws["E6"].value, ws["F6"].value, ws["G6"].value),
                         (12.5, 7.5, "=D6*(E6+F6)"))
        self.assertEqual((ws["E7"].value, ws["F7"].value), (None, 25))
        vals = book(r, results=True)["Bill of Quantities"]
        self.assertEqual((vals["G6"].value, vals["G7"].value,
                          vals["G8"].value), (200, 100, 300))


class DualPackWorkbookTests(DualOfferBase):
    """Offered in MVR with the dollars beside them (RATE = 22)."""

    def setUp(self):
        super().setUp()
        self.price()
        # 2 × 1,901.04 + 26.8 × 271.59
        self.clear(self.t["id"], "11080.69")
        r = self.client.get(f"/api/v1/tenders/{self.t['id']}/submission.xlsx")
        self.assertEqual(r.status_code, 200)
        self.r = r

    def test_each_currency_has_its_rate_and_its_amount(self):
        ws = book(self.r)["Bill of Quantities"]
        self.assertEqual([c.value for c in ws[4]][4:],
                         ["Rate (MVR)", "Amount (MVR)", "Rate (USD)",
                          "Amount (USD)"])
        self.assertEqual(
            (ws["E6"].value, ws["F6"].value, ws["G6"].value, ws["H6"].value),
            (1901.04, "=D6*E6", 86.411, "=D6*G6"))
        vals = book(self.r, results=True)["Bill of Quantities"]
        self.assertEqual(D(str(vals["F6"].value)), D("3802.08"))
        self.assertEqual(D(str(vals["F8"].value)), D("11080.692"))
        self.assertEqual(D(str(vals["H8"].value)), D("503.668"))

    def test_the_summary_shows_both_and_the_rate_is_not_given(self):
        wb = book(self.r, results=True)
        heads = [c.value for c in wb["Summary"][5]]
        self.assertEqual(heads[2:], ["Amount (MVR)", "Amount (USD)"])
        seen = everything(wb)
        # the offer's rate is not printed, as on the PDF
        self.assertFalse(any(isinstance(v, (int, float)) and v == 22
                             for v in seen))
        self.assertNotIn("exchange", " ".join(map(str, seen)).lower())
