"""Alternatives for the lines that carry the money (owner 2026-12-04).

A run of its own on the Bill check tab: Claude names other materials,
equipment, lighter specifications or methods for the lines asked about, and
Planet puts beside each what the company paid and offered for it before.
The model is stood in for; the figures are invented.
"""
import json
from datetime import date
from unittest import mock

from . import bill_alternatives as alt
from . import bill_check as bc
from . import price_help as ph
from . import value_engineering as ve
from .models import Tender, TenderBillCheck, TenderFlag
from .tests_bill_check import Base, _turn


def _answer(code, extra=None):
    """The model's answer for the sample bill, by item code."""
    lines = [
        {"line_id": code["4.3"], "note": "Plaster carries the most money.",
         "alternatives": [
             {"name": "Gypsum plaster", "kind": "MATERIAL",
              "change": "Gypsum plaster in place of cement plaster to "
                        "internal walls.",
              "new_description": "Internal gypsum plaster 10 mm",
              "gives_up": "Not for wet areas.",
              "check": "Specification clause on plaster; wet areas.",
              "cost_direction": "USUALLY_CHEAPER",
              "searches": ["gypsum plaster", "plaster gypsum"]},
             {"name": "", "kind": "MATERIAL", "change": "no name",
              "new_description": "", "gives_up": "", "check": "",
              "cost_direction": "DEPENDS", "searches": []},
             {"name": "Thinner coat", "kind": "SPEC",
              "change": "10 mm in place of 13 mm.",
              "new_description": "Internal plaster 10 mm",
              "gives_up": "Less tolerance on uneven blockwork.",
              "check": "Blockwork tolerance.", "cost_direction": "ODD",
              "searches": ["plaster"]}]},
        {"line_id": code["8.2"], "note": "Paint over a large area.",
         "alternatives": [
             {"name": "Local emulsion", "kind": "MATERIAL",
              "change": "A locally stocked emulsion.",
              "new_description": "Emulsion paint, local make",
              "gives_up": "A different brand.",
              "check": "Colour range.", "cost_direction": "MUCH_CHEAPER",
              "searches": ["emulsion paint"]}]},
        # a line nobody asked about is not kept
        {"line_id": 999999, "note": "?", "alternatives": [
            {"name": "Anything", "kind": "OTHER", "change": "",
             "new_description": "", "gives_up": "", "check": "",
             "cost_direction": "DEPENDS", "searches": []}]},
    ]
    return {"lines": lines + (extra or [])}


class AlternativeTests(Base):

    def setUp(self):
        super().setUp()
        self.price()
        self.code = self.ids()
        self.answers = [_answer(self.code)]
        self.seen = []

        def request(_client, _model, messages):
            self.seen.append(json.loads(json.dumps(messages)))
            body = self.answers.pop(0) if self.answers else {"lines": []}
            if body == "REFUSE":
                return _turn([], stop="refusal")
            return _turn([{"type": "text", "text": json.dumps(body)}])

        purchases = {"gypsum plaster": [{
            "date": date(2026, 10, 2), "description": "Gypsum plaster 25kg",
            "item": "", "unit": "bag", "qty": 200, "price": "9.50",
            "currency": "USD", "plus_gst": False, "supplier": "Sample Supply",
            "state": "Received", "landed_mvr": None}]}

        def search(q, source="", offset=0, limit=20):
            rows = purchases.get(q.strip().lower(), [])
            return {"results": rows[:limit], "total": len(rows),
                    "offset": 0, "more": False}

        for target, name, repl in ((alt, "_request", request),
                                   (bc, "_client", lambda: object()),
                                   (ph, "search", search)):
            p = mock.patch.object(target, name, repl)
            p.start()
            self.addCleanup(p.stop)

    def suggest(self, body=None, status=202):
        r = self.client.post(f"{self.url}/bill-check/alternatives",
                             body or {}, format="json")
        self.assertEqual(r.status_code, status, r.data)
        return r.data

    def alts(self, d):
        return {f["title"]: f for f in d["flags"] if f["source"] == "ALT"}

    def asked(self, n=-1):
        return self.seen[n][0]["content"][0]["text"]

    def test_the_choices_are_the_top_lines_and_each_bill(self):
        d = self.client.get(f"{self.url}/bill-check").data["alternatives"]
        self.assertIsNone(d["check"])
        self.assertEqual([(s["section"], s["lines"]) for s in d["scopes"]],
                         [("", 3), ("Masonry", 2), ("Finishes", 1)])
        self.assertTrue(all(float(s["approx_usd"]) > 0 for s in d["scopes"]))
        self.assertTrue(d["one_line_usd"])

    def test_a_run_writes_one_line_each_with_what_planet_holds(self):
        # another tender has offered the paint before
        other = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Other Client",
            "title": "Villas"}, format="json").data
        self.client.post(f"/api/v1/tenders/{other['id']}/boq/items", {"rows": [
            {"section": "Finishes", "item_code": "1", "description":
             "Emulsion paint to walls", "unit": "m2", "qty": "100",
             "rate_combined": "9"},
            # the item already in this bill, worded as it is here, is not
            # a price for the alternative
            {"section": "Finishes", "item_code": "2", "description":
             "Internal plaster", "unit": "m2", "qty": "50",
             "rate_combined": "16"}]}, format="json")
        d = self.suggest()
        c = d["alternatives"]["check"]
        self.assertEqual(c["status"], "DONE")
        self.assertEqual(c["kind"], "ALTERNATIVES")
        self.assertEqual(c["scope"], "the lines carrying most of the offer")
        self.assertEqual(c["summary"],
                         "Alternatives for 2 of the 3 lines asked about.")
        # the reading's record is untouched
        self.assertIsNone(d["check"])
        got = self.alts(d)
        self.assertEqual(set(got), {"Internal plaster", "Internal paint"})
        plaster = got["Internal plaster"]
        self.assertEqual(plaster["effect"], "SAVING")
        self.assertEqual(str(plaster["amount"]), "49500.00")
        self.assertEqual(plaster["working"], "Plaster carries the most money.")
        names = [a["name"] for a in plaster["alternatives"]]
        self.assertEqual(names, ["Gypsum plaster", "Thinner coat"])
        gyp, thin = plaster["alternatives"]
        self.assertTrue(gyp["priced"])
        self.assertEqual(gyp["search"], "gypsum plaster")
        self.assertEqual(gyp["purchases"][0]["supplier"], "Sample Supply")
        self.assertEqual(gyp["purchases"][0]["date"], "2026-10-02")
        self.assertFalse(thin["priced"])
        self.assertEqual(thin["offers"], [])
        self.assertEqual(thin["cost_direction"], "DEPENDS")   # unknown word
        paint = got["Internal paint"]["alternatives"][0]
        self.assertTrue(paint["priced"])
        self.assertEqual(paint["offers"][0]["what"], "Emulsion paint to walls")
        self.assertEqual(paint["purchases"], [])
        # what the model was asked
        text = self.asked()
        # in the bill's own order
        ids = ", ".join(f"#{self.code[k]}" for k in ("4.2", "4.3", "8.2"))
        self.assertIn(f"Suggest alternatives for these lines: {ids}", text)
        self.assertIsNotNone(TenderBillCheck.objects.get().cost_usd)

    def test_one_bill_sends_only_that_bill(self):
        self.answers = [{"lines": []}]
        d = self.suggest({"section": "Finishes"})
        self.assertEqual(d["alternatives"]["check"]["scope"],
                         "the larger lines of Finishes")
        text = self.asked()
        self.assertIn("===== BILL: Finishes =====", text)
        self.assertNotIn("BILL: Masonry", text)
        self.assertIn(f"lines: #{self.code['8.2']}", text)
        self.assertEqual(d["alternatives"]["check"]["summary"],
                         "Nothing that would do the job for less was found "
                         "for these lines.")

    def test_a_dismissed_line_is_left_out_unless_asked_for_by_name(self):
        d = self.suggest()
        plaster = self.alts(d)["Internal plaster"]
        paint_id = self.alts(d)["Internal paint"]["id"]
        self.client.post(f"{self.url}/flags/{plaster['id']}/dismiss",
                         {"note": "client wants cement plaster"},
                         format="json")
        self.answers = [_answer(self.code)]
        d = self.suggest()
        self.assertNotIn(f"#{self.code['4.3']}", self.asked().split(
            "Suggest alternatives for these lines:")[1])
        got = self.alts(d)
        self.assertEqual(got["Internal plaster"]["status"], "DISMISSED")
        # the open line was replaced, not doubled
        self.assertNotEqual(got["Internal paint"]["id"], paint_id)
        self.assertEqual(TenderFlag.objects.filter(source="ALT").count(), 2)
        # the bill's choices no longer count the dismissed line
        scopes = d["alternatives"]["scopes"]
        self.assertEqual(scopes[0]["lines"], 2)
        # asked for by name, it is read again, and told what was decided
        self.answers = [_answer(self.code)]
        d = self.suggest({"item_id": self.code["4.3"]})
        text = self.asked()
        self.assertIn("ALREADY LOOKED AT BY THE QS", text)
        self.assertIn("client wants cement plaster", text)
        statuses = sorted(f["status"] for f in d["flags"]
                          if f["source"] == "ALT"
                          and f["title"] == "Internal plaster")
        self.assertEqual(statuses, ["DISMISSED", "OPEN"])

    def test_a_reading_of_the_bill_leaves_the_alternatives(self):
        self.suggest()
        reading = {"summary": "Sound.", "sound": [], "flags": []}
        with mock.patch.object(bc, "_request", lambda *_a: _turn(
                [{"type": "text", "text": json.dumps(reading)}])):
            r = self.client.post(f"{self.url}/bill-check", {}, format="json")
        self.assertEqual(r.status_code, 202, r.data)
        self.assertEqual(r.data["check"]["kind"], "READING")
        self.assertEqual(r.data["alternatives"]["check"]["kind"],
                         "ALTERNATIVES")
        self.assertEqual(len(self.alts(r.data)), 2)

    def test_a_line_with_nothing_to_work_from_is_refused(self):
        d = self.suggest({"item_id": self.code["9.4"]}, status=400)
        self.assertIn("no amount", d["detail"])
        self.suggest({"item_id": 999999}, status=400)
        self.assertEqual(self.seen, [])

    def test_a_refusal_says_so_and_writes_nothing(self):
        self.answers = ["REFUSE"]
        d = self.suggest()
        self.assertEqual(d["alternatives"]["check"]["status"], "FAILED")
        self.assertIn("declined", d["alternatives"]["check"]["error"])
        self.assertEqual(self.alts(d), {})

    def test_a_reader_cannot_ask(self):
        self.client.force_authenticate(self.sig)
        self.suggest(status=403)
        self.assertEqual(self.seen, [])

    def test_each_alternative_is_a_place_to_start_an_option(self):
        self.suggest()
        t = Tender.objects.get(pk=self.tid)
        starts = [s for s in ve._flag_starts(t) if s.get("alt")]
        self.assertEqual([s["title"] for s in starts],
                         ["Gypsum plaster", "Thinner coat", "Local emulsion"])
        gyp = starts[0]
        self.assertEqual(gyp["line"], "4.3")
        self.assertEqual(gyp["kind"], "MATERIAL")
        self.assertEqual(gyp["implication"], "Not for wet areas.")
        self.assertEqual(gyp["new_description"],
                         "Internal gypsum plaster 10 mm")
        self.assertIn("Paid before: Gypsum plaster 25kg — USD 9.50 / bag, "
                      "Sample Supply, 2026-10-02", gyp["working"])
        # nothing on record: the evidence is left for a quote
        self.assertEqual(starts[1]["working"], "")
        self.assertFalse(starts[1]["priced"])
        self.assertEqual(starts[1]["kind"], "SPEC")
