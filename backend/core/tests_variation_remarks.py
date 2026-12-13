"""Remarks against a variation's lines (owner 2026-12-13).

The QS notes where a rate comes from and anything else the line needs said.
The Employer reads the remark too — it prints on the variation order — and
because it is no part of the price it can be written at any stage without
reopening the variation.
"""
from django.template.loader import render_to_string

from . import commercial
from .models import AuditLog, Variation, VariationItem
from .tests import make_user
from .tests_commercial import vo_approve
from .tests_variation_export import _VariationBase, _load


class VariationRemarksTests(_VariationBase):
    def _rows(self, remarks="", qty="40"):
        return [{"item_code": "V1", "description": "Coping stone",
                 "unit": "m", "qty": qty, "rate_supply": "25",
                 "rate_install": "10", "remarks": remarks}]

    def _vo(self, v):
        r = self.client.get(f"/api/v1/projects/{self.project.id}/variations")
        return next(x for x in r.data["variations"] if x["id"] == v["id"])

    def test_a_remark_is_kept_with_its_line(self):
        v = self._create()
        r = self.client.post(f"/api/v1/variations/{v['id']}/items",
                             {"rows": self._rows("  Rate as BOQ item 3.2  ")},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        item = self._vo(v)["items"][0]
        self.assertEqual(item["remarks"], "Rate as BOQ item 3.2")

    def test_a_remark_on_an_approved_variation_leaves_it_approved(self):
        """Saving the lines would send it back to draft; a note must not."""
        v = self._create()
        vo_approve(self, v["id"])
        line = VariationItem.objects.get(variation_id=v["id"])
        r = self.client.post(
            f"/api/v1/variations/{v['id']}/remarks",
            {"remarks": [{"id": line.id, "remarks": "Supplier quote of 2 Nov"}]},
            format="json")
        self.assertEqual(r.status_code, 200, r.data)
        vv = next(x for x in r.data["variations"] if x["id"] == v["id"])
        self.assertEqual(vv["status"], "APPROVED")
        self.assertEqual(float(vv["gross"]), 1400.0)
        self.assertEqual(float(r.data["contract"]["revised"]), 501400.0)
        self.assertEqual(vv["items"][0]["id"], line.id)      # the same line
        self.assertEqual(vv["items"][0]["remarks"], "Supplier quote of 2 Nov")
        self.assertFalse(AuditLog.objects.filter(
            event="VARIATION_REOPENED").exists())
        log = AuditLog.objects.get(event="VARIATION_REMARKS")
        self.assertEqual(log.detail["ref"], vv["ref"])
        self.assertEqual(log.detail["changes"][0]["to"],
                         "Supplier quote of 2 Nov")

    def test_saving_the_same_remarks_records_nothing(self):
        v = self._create()
        line = VariationItem.objects.get(variation_id=v["id"])
        body = {"remarks": [{"id": line.id, "remarks": ""}]}
        self.client.post(f"/api/v1/variations/{v['id']}/remarks", body,
                         format="json")
        self.assertFalse(AuditLog.objects.filter(
            event="VARIATION_REMARKS").exists())

    def test_another_variations_line_is_not_touched(self):
        a, b = self._create(), self._create()
        other = VariationItem.objects.get(variation_id=b["id"])
        r = self.client.post(
            f"/api/v1/variations/{a['id']}/remarks",
            {"remarks": [{"id": other.id, "remarks": "not mine"}]},
            format="json")
        self.assertEqual(r.status_code, 200, r.data)
        other.refresh_from_db()
        self.assertEqual(other.remarks, "")

    def test_only_those_who_edit_the_variation_write_remarks(self):
        v = self._create()
        line = VariationItem.objects.get(variation_id=v["id"])
        self.client.force_authenticate(make_user("fin_rem", "FINANCE"))
        r = self.client.post(
            f"/api/v1/variations/{v['id']}/remarks",
            {"remarks": [{"id": line.id, "remarks": "x"}]}, format="json")
        self.assertIn(r.status_code, (403, 404))
        line.refresh_from_db()
        self.assertEqual(line.remarks, "")

    # ---- what the Employer is sent ---------------------------------------

    def test_the_order_prints_remarks_only_where_there_are_any(self):
        v = self._create()
        ctx = commercial.variation_pdf_context(Variation.objects.get(pk=v["id"]))
        self.assertFalse(ctx["has_remarks"])
        self.assertNotIn("Remarks", render_to_string(
            "pdf/variation_order.html", ctx))
        self.client.post(f"/api/v1/variations/{v['id']}/items",
                         {"rows": self._rows("New rate — quotation attached")},
                         format="json")
        ctx = commercial.variation_pdf_context(Variation.objects.get(pk=v["id"]))
        html = render_to_string("pdf/variation_order.html", ctx)
        self.assertIn("Remarks", html)
        self.assertIn("New rate — quotation attached", html)

    def test_the_working_copy_carries_the_remarks_beside_the_table(self):
        v = self._create()
        self.client.post(f"/api/v1/variations/{v['id']}/items",
                         {"rows": self._rows("Rate as BOQ item 3.2")},
                         format="json")
        ws = _load(Variation.objects.get(pk=v["id"]))
        cells = {c.value: c for row in ws.iter_rows() for c in row
                 if isinstance(c.value, str)}
        self.assertIn("Remarks", cells)
        self.assertIn("Rate as BOQ item 3.2", cells)
        self.assertEqual(cells["Remarks"].column,
                         cells["Rate as BOQ item 3.2"].column)
        self.assertEqual(cells["Remarks"].column, cells["Amount"].column + 1)
