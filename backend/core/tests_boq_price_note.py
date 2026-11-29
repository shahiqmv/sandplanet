"""A bill line with no price of its own says why.

Under the usual conditions an item left unpriced is deemed covered by the
other rates — so a blank against "Electricity for works" says we are paying
for it. The line is answered in its money column instead: By client,
Included, N/A or Excluded. And what the client provides is one list on the
offer: what the QS listed, plus the bill's own By-client lines (owner
2026-11-29).
"""
from decimal import Decimal

from django.template.loader import render_to_string

from . import boq_extract, commercial
from . import tenders as svc
from .models import Boq
from .tests_tender_dual import DualOfferBase

ROWS = [
    {"description": "Preliminaries"},
    {"item_code": "A", "description": "Mobilisation", "unit": "Item",
     "qty": "1", "unit_cost": "4000", "rate_combined": "5000"},
    {"item_code": "B", "description": "Water and electricity for works",
     "unit": "Item", "qty": "1", "price_note": "BY_CLIENT",
     "rate_combined": "99"},                     # a noted line keeps no rate
    {"item_code": "D", "description": "Space for staff accommodation "
     "(By Client)", "unit": "Item", "qty": "1"},
    {"item_code": "F", "description": "Mattress and fans for labours",
     "unit": "Item", "qty": "1", "rate_combined": "Included"},
    {"item_code": "J", "description": "Performance bond (N/A)", "qty": "1"},
    {"item_code": "M", "description": "Site hoarding", "price_note": "EXCLUDED"},
    {"item_code": "S", "description": "As-built drawings (Included)",
     "unit": "Item", "qty": "1", "unit_cost": "400", "rate_combined": "500"},
]


class PriceNoteTests(DualOfferBase):
    def bill(self, tid=None, rows=None):
        self.price(tid, rows or ROWS)
        return Boq.objects.get(tender_id=tid or self.t["id"])

    def notes(self, boq):
        return {i.item_code: i.price_note for i in boq.items.all()
                if not i.is_heading}

    def test_the_note_is_read_however_it_was_written(self):
        t = self.open(currency="USD")
        boq = self.bill(t["id"])
        self.assertEqual(self.notes(boq), {
            "A": "", "B": "BY_CLIENT",       # chosen in the editor
            "D": "BY_CLIENT",                # bracketed after the description
            "F": "INCLUDED",                 # typed where the rate goes
            "J": "NA", "M": "EXCLUDED",
            "S": ""})                        # priced: the bracket is just text
        b = boq.items.get(item_code="B")
        self.assertIsNone(b.rate_supply)
        self.assertEqual(b.price_note_label, "By client")
        # a line with nothing but a description and a note is still an item
        self.assertFalse(boq.items.get(item_code="M").is_heading)
        self.assertEqual(boq.total, Decimal("5500"))
        cs = commercial.cost_summary(list(boq.items.all()))
        self.assertEqual((cs["priced_lines"], cs["costed_lines"]), (2, 2))

    def test_the_offer_prints_the_answer_in_the_amount_column(self):
        t = self.open(currency="USD")
        self.bill(t["id"])
        ctx = svc.submission_context(self.tender(t["id"]))
        cells = {r["item_code"]: r["cells"] for r in ctx["boq_rows"]
                 if not r["is_heading"]}
        self.assertEqual(cells["A"], ["5,000.00", "5,000.00"])
        self.assertEqual(cells["B"], ["", "By client"])
        self.assertEqual(cells["F"], ["", "Included"])
        self.assertEqual(cells["J"], ["", "N/A"])
        self.assertEqual(cells["M"], ["", "Excluded"])
        self.assertEqual(ctx["bill_tot_cells"], ["5,500.00"])
        html = render_to_string("pdf/tender_submission.html", ctx)
        self.assertIn(">By client<", html)

    def test_in_two_currencies_it_is_said_under_each(self):
        self.bill()                              # MVR with USD shown
        ctx = svc.submission_context(self.tender())
        cells = {r["item_code"]: r["cells"] for r in ctx["boq_rows"]
                 if not r["is_heading"]}
        self.assertEqual(cells["B"], ["", "By client", "", "By client"])

    def test_the_editor_gets_the_note_back(self):
        t = self.open(currency="USD")
        self.bill(t["id"])
        items = self.client.get(f"/api/v1/tenders/{t['id']}/boq").data["items"]
        b = next(i for i in items if i["item_code"] == "B")
        self.assertEqual((b["price_note"], b["price_note_label"]),
                         ("BY_CLIENT", "By client"))

    def test_a_captured_note_is_not_flagged_as_a_bad_rate(self):
        row = {"description": "Food supply", "unit": "Item", "qty": "1",
               "rate_combined": "By Client"}
        self.assertEqual(boq_extract.row_warnings(row), [])
        self.assertEqual(boq_extract.row_warnings(
            {**row, "rate_combined": "about 40"}),
            ["rate combined isn't a number", "no rate"])


class ByClientListTests(DualOfferBase):
    def term(self, tid):
        return dict(svc.submission_context(self.tender(tid))["terms"])[
            "By client"]

    def test_the_offer_lists_what_was_entered_and_what_the_bill_says(self):
        t = self.open(currency="USD")
        self.price(t["id"], ROWS)
        r = self.patch({"client_provides": "Power and lighting for the works\n"
                                           "Water and electricity for works"},
                       t["id"])
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["by_client_bill"], [
            "Water and electricity for works",
            "Space for staff accommodation"])
        self.assertEqual(self.term(t["id"]),
                         "• Power and lighting for the works\n"
                         "• Water and electricity for works\n"      # once
                         "• Space for staff accommodation")

    def test_one_entry_reads_as_a_sentence(self):
        t = self.open(currency="USD")
        self.patch({"client_provides": "Power and lighting for the works"},
                   t["id"])
        self.assertEqual(self.term(t["id"]),
                         "Power and lighting for the works")

    def test_a_new_offer_starts_with_the_usual_list(self):
        t = self.open(currency="USD")
        entries = svc.by_client_entries(self.tender(t["id"]))
        self.assertEqual(len(entries), 4)
        self.assertIn("Storage space", entries)
        html = render_to_string("pdf/tender_submission.html",
                                svc.submission_context(self.tender(t["id"])))
        self.assertIn("• Storage space", html)
