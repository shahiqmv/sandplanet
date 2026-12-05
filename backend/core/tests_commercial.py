"""Project commercial (QS) — BOQ (slice 1)."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from .models import Boq, Project, Site, User
from .tests import make_user


def _vo_director(tc):
    """The internal approver. Classes that already make one use it; the rest
    get one on first use."""
    d = getattr(tc, "director", None)
    if d is None:
        d = make_user("vo_dir_auto", User.Role.DIRECTOR)
        tc.director = d
    return d


def vo_send(tc, vid):
    """QS → PD approves internally → QS sends to the Employer. Returns the
    last response (the send). Leaves the client authenticated as the QS."""
    c = tc.client
    c.force_authenticate(tc.qs)
    r = c.post(f"/api/v1/variations/{vid}/status",
               {"status": "PD_PENDING"}, format="json")
    assert r.status_code == 200, r.data
    c.force_authenticate(_vo_director(tc))
    r = c.post(f"/api/v1/variations/{vid}/status",
               {"status": "PD_APPROVED"}, format="json")
    assert r.status_code == 200, r.data
    c.force_authenticate(tc.qs)
    return c.post(f"/api/v1/variations/{vid}/status",
                  {"status": "SUBMITTED"}, format="json")


def vo_approve(tc, vid, on="2026-08-01", ref="CL/VO/1"):
    """...and the Employer approves: recorded with a date and reference.
    Idempotent about the send — a test may already have sent it."""
    from .models import Variation
    if Variation.objects.get(pk=vid).status != "SUBMITTED":
        vo_send(tc, vid)
    tc.client.force_authenticate(tc.qs)
    return tc.client.post(f"/api/v1/variations/{vid}/status",
                          {"status": "APPROVED", "employer_approved_on": on,
                           "employer_ref": ref}, format="json")


class BoqTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(
            code="VKR", name="Vakkaru", status=Site.Status.ACTIVE,
            start_date=date.today() - timedelta(days=90))
        self.project = Project.objects.create(
            site=self.site, code="POOLS17", title="17 Swimming Pools",
            contract_value="500000")
        self.qs = make_user("qs1", User.Role.QS)
        self.se = make_user("se1", User.Role.SITE_ENGINEER, site=self.site)
        self.client = APIClient()

    def _url(self, tail=""):
        return f"/api/v1/projects/{self.project.id}/boq{tail}"

    # A supply (material) + install (labour) split BOQ.
    ROWS = [
        {"section": "Bill 1 — Substructure", "description":
         "Bill 1 — Substructure", "is_heading": True},
        {"section": "Bill 1 — Substructure", "item_code": "1.1",
         "description": "Excavate for foundations", "unit": "m3",
         "qty": "120", "rate_supply": "5.00", "rate_install": "3.50"},
        {"section": "Bill 1 — Substructure", "item_code": "1.2",
         "description": "Mass concrete blinding", "unit": "m3",
         "qty": "35", "rate_supply": "80.00", "rate_install": "15.00"},
    ]

    def test_qs_saves_split_boq_totals(self):
        self.client.force_authenticate(self.qs)
        r = self.client.post(self._url("/items"), {"rows": self.ROWS},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertTrue(r.data["exists"])
        self.assertTrue(r.data["split_rates"])
        self.assertEqual(len(r.data["items"]), 3)
        # supply: 120*5 + 35*80 = 600 + 2800 = 3400
        # labour: 120*3.5 + 35*15 = 420 + 525 = 945 ; total 4345
        self.assertEqual(float(r.data["total_supply"]), 3400.0)
        self.assertEqual(float(r.data["total_install"]), 945.0)
        self.assertEqual(float(r.data["total"]), 4345.0)
        heading = next(i for i in r.data["items"] if i["is_heading"])
        self.assertEqual(float(heading["amount"]), 0.0)

    def test_combined_rate_boq_is_not_split(self):
        self.client.force_authenticate(self.qs)
        rows = [{"item_code": "1.1", "description": "Blockwork", "unit": "m2",
                 "qty": "50", "rate_combined": "20.00"}]
        r = self.client.post(self._url("/items"), {"rows": rows},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertFalse(r.data["split_rates"])
        self.assertEqual(float(r.data["total"]), 1000.0)

    def test_each_leg_carries_its_own_cost_and_markup(self):
        """Supply and labour are marked up differently on a split offer, so
        each leg has its own cost and markup; the estimate is both legs
        (owner 2026-09-17)."""
        self.client.force_authenticate(self.qs)
        rows = [{"item_code": "1.1", "description": "Blockwork", "unit": "m2",
                 "qty": "50", "unit_cost": "16", "markup_percent": "25",
                 "rate_supply": "20.00", "labour_cost": "8",
                 "labour_markup_percent": "50", "rate_install": "12.00"}]
        r = self.client.post(self._url("/items"), {"rows": rows},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertTrue(r.data["split_rates"])
        it = r.data["items"][0]
        self.assertEqual((it["labour_cost"], it["labour_markup_percent"]),
                         ("8.000", "50.00"))
        self.assertEqual(it["cost_amount"], "1200.000")     # 50 × (16 + 8)
        self.assertEqual(str(r.data["estimated_cost"]), "1200.000")
        self.assertEqual(float(r.data["total"]), 1600.0)    # 50 × 32

    def test_a_line_keeps_its_id_and_its_working_across_a_save(self):
        """The save used to delete and recreate every line, so nothing
        could ever hang off one (owner 2026-09-17)."""
        from .models import BoqItemWorking
        self.client.force_authenticate(self.qs)
        r = self.client.post(self._url("/items"), {"rows": [
            {"item_code": "1.1", "description": "Blockwork", "unit": "m2",
             "qty": "50", "rate_combined": "20"},
            {"item_code": "1.2", "description": "Render", "unit": "m2",
             "qty": "50", "rate_combined": "8"}]}, format="json")
        a, b = r.data["items"]
        BoqItemWorking.objects.create(item_id=a["id"], kind="MATERIAL",
                                      description="Blocks", qty_expr="12.5",
                                      rate_expr="1.2", qty=12.5, rate=1.2,
                                      amount=15)
        r2 = self.client.post(self._url("/items"), {"rows": [
            {"id": a["id"], "item_code": "1.1", "description": "Blockwork",
             "unit": "m2", "qty": "60", "rate_combined": "21"},
            {"item_code": "1.3", "description": "Paint", "unit": "m2",
             "qty": "50", "rate_combined": "3"}]}, format="json")
        self.assertEqual(r2.status_code, 200, r2.data)
        ids = {i["item_code"]: i["id"] for i in r2.data["items"]}
        self.assertEqual(ids["1.1"], a["id"])          # kept
        self.assertNotIn("1.2", ids)                     # gone
        self.assertNotEqual(ids["1.3"], b["id"])         # new
        self.assertEqual(BoqItemWorking.objects.filter(
            item_id=a["id"]).count(), 1)
        kept = next(i for i in r2.data["items"] if i["item_code"] == "1.1")
        self.assertEqual(float(kept["qty"]), 60.0)
        self.assertTrue(kept["has_working"])

    def test_the_bill_is_always_read_back_in_its_own_order(self):
        """An aggregate annotation dropped the model's ordering and every
        bill came back shuffled on Postgres (2026-09-17). Rows are saved out
        of id order here so insertion order cannot hide the fault."""
        from .models import BoqItem
        self.client.force_authenticate(self.qs)
        rows = [{"item_code": f"{n}", "description": f"Line {n}", "unit": "m",
                 "qty": "1", "rate_combined": "1"} for n in range(1, 9)]
        self.client.post(self._url("/items"), {"rows": rows}, format="json")
        items = list(BoqItem.objects.order_by("id"))
        for it, so in zip(items, [7, 3, 5, 0, 6, 1, 4, 2]):
            BoqItem.objects.filter(pk=it.pk).update(sort_order=so)
        got = self.client.get(self._url("")).data["items"]
        self.assertEqual([i["sort_order"] for i in got], list(range(8)))

    def test_a_zero_in_labour_does_not_make_the_bill_split(self):
        """TDR-FAR-001: a 0 typed into Labour on one N/A line turned a
        supply-and-installation offer into two columns (owner 2026-09-17)."""
        self.client.force_authenticate(self.qs)
        rows = [{"item_code": "1.1", "description": "Blockwork", "unit": "m2",
                 "qty": "50", "rate_supply": "20.00"},
                {"item_code": "1.2", "description": "Hoarding (N/A)",
                 "unit": "Item", "qty": "1", "rate_supply": "0",
                 "rate_install": "0"}]
        r = self.client.post(self._url("/items"), {"rows": rows},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertFalse(r.data["split_rates"])
        self.assertEqual(float(r.data["total"]), 1000.0)
        self.assertTrue(all(i["rate_install"] is None
                            for i in r.data["items"]))

    def test_save_replaces_previous_lines(self):
        self.client.force_authenticate(self.qs)
        self.client.post(self._url("/items"), {"rows": self.ROWS},
                         format="json")
        r = self.client.post(self._url("/items"), {"rows": [self.ROWS[1]]},
                             format="json")
        self.assertEqual(len(r.data["items"]), 1)
        self.assertEqual(float(r.data["total"]), 1020.0)

    def test_locked_boq_rejects_edits(self):
        self.client.force_authenticate(self.qs)
        self.client.post(self._url("/items"), {"rows": self.ROWS},
                         format="json")
        lk = self.client.post(self._url("/lock"), {"locked": True},
                              format="json")
        self.assertTrue(lk.data["is_locked"])
        r = self.client.post(self._url("/items"), {"rows": self.ROWS},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("locked", r.data["detail"].lower())

    def test_site_staff_cannot_see_or_edit_boq(self):
        self.client.force_authenticate(self.se)
        self.assertEqual(self.client.get(self._url()).status_code, 403)
        self.assertEqual(
            self.client.post(self._url("/items"), {"rows": self.ROWS},
                             format="json").status_code, 403)

    def test_empty_boq_reads_cleanly(self):
        self.client.force_authenticate(self.qs)
        r = self.client.get(self._url())
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.data["exists"])
        self.assertEqual(r.data["items"], [])
        self.assertFalse(Boq.objects.filter(project=self.project).exists())

    def test_delete_removes_a_draft_boq(self):
        self.client.force_authenticate(self.qs)
        self.client.post(self._url("/items"), {"rows": self.ROWS},
                         format="json")
        r = self.client.delete(self._url("/delete"))
        self.assertEqual(r.status_code, 200, r.data)
        self.assertFalse(r.data["exists"])
        self.assertFalse(Boq.objects.filter(project=self.project).exists())

    def test_cannot_delete_a_locked_boq(self):
        self.client.force_authenticate(self.qs)
        self.client.post(self._url("/items"), {"rows": self.ROWS},
                         format="json")
        self.client.post(self._url("/lock"), {"locked": True}, format="json")
        r = self.client.delete(self._url("/delete"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("locked", r.data["detail"].lower())
        self.assertTrue(Boq.objects.filter(project=self.project).exists())

    def test_site_staff_cannot_delete_boq(self):
        self.client.force_authenticate(self.qs)
        self.client.post(self._url("/items"), {"rows": self.ROWS},
                         format="json")
        self.client.force_authenticate(self.se)
        self.assertEqual(self.client.delete(self._url("/delete")).status_code,
                         403)


class VariationTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(
            code="VKR", name="Vakkaru", status=Site.Status.ACTIVE,
            start_date=date.today() - timedelta(days=90))
        self.project = Project.objects.create(
            site=self.site, code="POOLS17", title="17 Swimming Pools",
            contract_value="500000")
        self.qs = make_user("qs1", User.Role.QS)
        self.se = make_user("se1", User.Role.SITE_ENGINEER, site=self.site)
        self.client = APIClient()
        self.client.force_authenticate(self.qs)

    def _create(self, kind="ADDITION"):
        r = self.client.post(
            f"/api/v1/projects/{self.project.id}/variations/create",
            {"title": "Extra pool coping", "kind": kind, "rows": [
                {"item_code": "V1", "description": "Coping stone", "unit": "m",
                 "qty": "40", "rate_supply": "25", "rate_install": "10"}]},
            format="json")
        self.assertEqual(r.status_code, 201, r.data)
        return r.data["variations"][-1]

    def test_addition_adjusts_revised_only_when_approved(self):
        v = self._create("ADDITION")
        self.assertEqual(v["ref"], "VO-01")
        self.assertEqual(float(v["gross"]), 1400.0)   # 40 * (25+10)
        self.assertEqual(float(v["signed_total"]), 1400.0)
        vid = v["id"]
        # submitted → shows as a pending provision, revised unchanged
        r = vo_send(self, vid)
        c = r.data["contract"]
        self.assertEqual(float(c["revised"]), 500000.0)
        self.assertEqual(float(c["pending_net"]), 1400.0)
        self.assertEqual(float(c["forecast"]), 501400.0)
        # approved → folds into the revised contract sum
        r = vo_approve(self, vid)
        c = r.data["contract"]
        self.assertEqual(float(c["revised"]), 501400.0)
        self.assertEqual(float(c["pending_net"]), 0.0)

    def test_variation_order_pdf_shows_the_effect_on_the_contract_sum(self):
        """A variation changes what the client owes, so it leaves the building
        as an official document — and the question it answers is what the
        contract sum becomes if they approve it (owner 2026-08-22)."""
        from django.template.loader import render_to_string

        from core import commercial
        from core.models import Variation
        v = self._create("ADDITION")
        vo_send(self, v['id'])
        obj = Variation.objects.get(pk=v["id"])
        html = render_to_string("pdf/variation_order.html",
                                commercial.variation_pdf_context(obj))
        self.assertIn("VARIATION ORDER", html)
        self.assertIn("VO-01", html)
        self.assertIn("Coping stone", html)
        self.assertIn("Extra pool coping", html)          # the brief
        # Money reads the way the tax invoice does — thousands separated.
        self.assertIn("500,000.00", html)                 # original sum
        self.assertIn("1,400.00", html)                   # this variation
        self.assertIn("501,400.00", html)                 # sum if approved
        self.assertNotIn(">501400.00<", html)
        # Priced with a material/labour split, so the client's QS can check the
        # rates against the contract BOQ.
        self.assertIn("Material", html)
        self.assertIn("Labour", html)
        # Not yet approved — it must not read as agreed.
        self.assertIn("Contract sum if this variation is approved", html)
        self.assertIn("Submitted for the Employer&#x27;s approval", html)
        self.assertNotIn("Revised contract sum", html)

    def test_an_approved_variation_order_reads_as_agreed(self):
        from django.template.loader import render_to_string

        from core import commercial
        from core.models import Variation
        v = self._create("ADDITION")
        vo_approve(self, v["id"])
        obj = Variation.objects.get(pk=v["id"])
        html = render_to_string("pdf/variation_order.html",
                                commercial.variation_pdf_context(obj))
        self.assertIn("Revised contract sum", html)
        self.assertIn("APPROVED", html)
        # Its own value must not be double-counted into "approved to date".
        ctx = commercial.variation_pdf_context(obj)
        self.assertEqual(float(ctx["prior_approved"]), 0.0)
        self.assertEqual(float(ctx["sum_before"]), 500000.0)
        self.assertEqual(float(ctx["sum_after"]), 501400.0)

    def test_the_second_variation_counts_the_first_as_already_approved(self):
        from core import commercial
        from core.models import Variation
        first = self._create("ADDITION")
        vo_approve(self, first["id"])
        second = self._create("ADDITION")
        vo_send(self, second['id'])
        ctx = commercial.variation_pdf_context(
            Variation.objects.get(pk=second["id"]))
        self.assertEqual(float(ctx["prior_approved"]), 1400.0)
        self.assertEqual(float(ctx["sum_before"]), 501400.0)
        self.assertEqual(float(ctx["sum_after"]), 502800.0)

    def test_an_omission_reads_as_a_deduction(self):
        from django.template.loader import render_to_string

        from core import commercial
        from core.models import Variation
        v = self._create("OMISSION")
        vo_send(self, v['id'])
        ctx = commercial.variation_pdf_context(
            Variation.objects.get(pk=v["id"]))
        self.assertEqual(float(ctx["signed_total"]), -1400.0)
        self.assertEqual(float(ctx["sum_after"]), 498600.0)
        html = render_to_string("pdf/variation_order.html", ctx)
        # An omission reads as a deduction in the accounting convention the
        # rest of the client-facing money uses.
        self.assertIn("(1,400.00)", html)
        self.assertIn("498,600.00", html)
        self.assertIn("omitted from the contract", html)

    def test_a_draft_variation_is_not_issued_to_the_client(self):
        v = self._create("ADDITION")
        r = self.client.get(f"/api/v1/variations/{v['id']}/vo.pdf")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Director approves", r.data["detail"])

    def test_a_site_role_cannot_pull_a_variation_order(self):
        v = self._create("ADDITION")
        vo_send(self, v['id'])
        self.client.force_authenticate(self.se)
        r = self.client.get(f"/api/v1/variations/{v['id']}/vo.pdf")
        self.assertEqual(r.status_code, 403)

    def test_the_qs_cannot_approve_internally(self):
        """The internal gate is the Director's. The QS used to be able to
        press Approve on a VO nobody had sent anywhere (owner 2026-08-22)."""
        v = self._create()
        self.client.force_authenticate(self.qs)
        self.client.post(f"/api/v1/variations/{v['id']}/status",
                         {"status": "PD_PENDING"}, format="json")
        r = self.client.post(f"/api/v1/variations/{v['id']}/status",
                             {"status": "PD_APPROVED"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Director", r.data["detail"])
        # ...and cannot jump to the Employer without the PD.
        r = self.client.post(f"/api/v1/variations/{v['id']}/status",
                             {"status": "SUBMITTED"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_employer_approval_is_a_date_and_a_reference_not_a_button(self):
        v = self._create()
        vo_send(self, v["id"])
        r = self.client.post(f"/api/v1/variations/{v['id']}/status",
                             {"status": "APPROVED"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("date", r.data["detail"].lower())
        r = self.client.post(f"/api/v1/variations/{v['id']}/status",
                             {"status": "APPROVED",
                              "employer_approved_on": "2026-08-15"},
                             format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("reference", r.data["detail"].lower())
        r = self.client.post(f"/api/v1/variations/{v['id']}/status",
                             {"status": "APPROVED",
                              "employer_approved_on": "2026-08-15",
                              "employer_ref": "Email 15 Aug, R. Client"},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        vv = next(x for x in r.data["variations"] if x["id"] == v["id"])
        self.assertEqual(vv["status"], "APPROVED")
        self.assertEqual(vv["employer_approved_on"], "2026-08-15")
        self.assertEqual(vv["employer_ref"], "Email 15 Aug, R. Client")
        self.assertTrue(vv["pd_approved_by_name"])

    def test_an_internally_approved_vo_is_not_yet_in_the_contract_sum(self):
        v = self._create()
        self.client.force_authenticate(self.qs)
        self.client.post(f"/api/v1/variations/{v['id']}/status",
                         {"status": "PD_PENDING"}, format="json")
        self.client.force_authenticate(_vo_director(self))
        r = self.client.post(f"/api/v1/variations/{v['id']}/status",
                             {"status": "PD_APPROVED"}, format="json")
        c = r.data["contract"]
        self.assertEqual(float(c["revised"]), 500000.0)     # unchanged
        self.assertEqual(float(c["pending_net"]), 0.0)      # not with client
        self.assertEqual(float(c["internal_net"]), 1400.0)  # ours, unsent

    def test_the_director_sees_the_vo_in_my_tasks_and_on_the_phone_key(self):
        v = self._create()
        self.client.force_authenticate(self.qs)
        self.client.post(f"/api/v1/variations/{v['id']}/status",
                         {"status": "PD_PENDING"}, format="json")
        self.client.force_authenticate(_vo_director(self))
        d = self.client.get("/api/v1/approvals/pending").data
        grp = next((g for g in d["groups"]
                    if g["title"] == "To approve — variation orders (internal)"),
                   None)
        self.assertIsNotNone(grp, [g["title"] for g in d["groups"]])
        self.assertEqual(grp["items"][0]["ref"], "POOLS17 VO-01")
        self.assertEqual(grp["items"][0]["doc_type"], "VO")
        self.assertEqual(grp["items"][0]["project_id"], self.project.id)

    def test_pd_approved_vo_pdf_reads_as_submitted_and_approved_as_employer(self):
        from django.template.loader import render_to_string

        from core import commercial
        from core.models import Variation
        v = self._create()
        # PD approved but NOT yet sent: the client copy says "for approval" —
        # not "submitted", and never the internal label (owner 2026-08-22).
        self.client.force_authenticate(self.qs)
        self.client.post(f"/api/v1/variations/{v['id']}/status",
                         {"status": "PD_PENDING"}, format="json")
        self.client.force_authenticate(_vo_director(self))
        self.client.post(f"/api/v1/variations/{v['id']}/status",
                         {"status": "PD_APPROVED"}, format="json")
        html = render_to_string("pdf/variation_order.html",
            commercial.variation_pdf_context(Variation.objects.get(pk=v["id"])))
        self.assertIn("For the Employer&#x27;s approval", html)
        self.assertNotIn("Submitted", html)
        self.assertNotIn("PD approved", html)
        self.assertNotIn("ready to send", html)
        # Sent: now it says so, with the date.
        self.client.force_authenticate(self.qs)
        r = self.client.post(f"/api/v1/variations/{v['id']}/status",
                             {"status": "SUBMITTED"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        html = render_to_string("pdf/variation_order.html",
            commercial.variation_pdf_context(Variation.objects.get(pk=v["id"])))
        self.assertIn("Submitted for the Employer&#x27;s approval on", html)
        self.assertNotIn("APPROVED BY THE EMPLOYER", html)
        vo_approve(self, v["id"], on="2026-08-15", ref="CL/VO/7")
        html = render_to_string("pdf/variation_order.html",
            commercial.variation_pdf_context(Variation.objects.get(pk=v["id"])))
        self.assertIn("APPROVED BY THE EMPLOYER", html)
        self.assertIn("15 Aug 2026", html)
        self.assertIn("CL/VO/7", html)

    def test_rollback_command_returns_a_never_sent_vo_to_ready_to_send(self):
        from io import StringIO

        from django.core.management import call_command

        from core.models import Variation
        v = self._create()
        vo_approve(self, v["id"])
        out = StringIO()
        call_command("rollback_vo_employer_approval", project="POOLS17",
                     apply=True, stdout=out)
        obj = Variation.objects.get(pk=v["id"])
        self.assertEqual(obj.status, "PD_APPROVED")
        self.assertIsNone(obj.employer_approved_on)
        self.assertIn("Rolled back 1", out.getvalue())

    def test_a_later_vo_names_the_earlier_ones_awaiting_approval(self):
        """Four VOs sent together each read as if it were the first — VO-02
        said nothing of VO-01 and showed the original sum (owner
        2026-08-22). A later VO lists the earlier ones with the Employer and
        gives the anticipated sum if all are approved."""
        from django.template.loader import render_to_string

        from core import commercial
        from core.models import Variation
        first = self._create("ADDITION")                  # 1400
        second = self._create("ADDITION")                 # 1400
        third = self._create("OMISSION")                  # -1400
        for x in (first, second, third):                  # all with the client
            vo_send(self, x["id"])
        v1, v2, v3 = (Variation.objects.get(pk=x["id"])
                      for x in (first, second, third))
        # VO-01: nothing before it.
        c1 = commercial.variation_pdf_context(v1)
        self.assertEqual(c1["prior_pending"], [])
        h1 = render_to_string("pdf/variation_order.html", c1)
        self.assertIn("Contract sum if this variation is approved", h1)
        self.assertNotIn("issued for the Employer", h1)
        # VO-02 sits on VO-01.
        c2 = commercial.variation_pdf_context(v2)
        self.assertEqual(c2["prior_pending_refs"], "VO-01")
        self.assertEqual(float(c2["anticipated"]), 502800.0)   # 500000+1400+1400
        h2 = render_to_string("pdf/variation_order.html", c2)
        self.assertIn("issued for the Employer", h2)
        self.assertIn("VO-01", h2)
        self.assertIn("Anticipated contract sum", h2)
        self.assertIn("502,800.00", h2)
        # VO-03 sits on both, and an omission nets against them.
        c3 = commercial.variation_pdf_context(v3)
        self.assertEqual(c3["prior_pending_refs"], "VO-01, VO-02")
        self.assertEqual(float(c3["anticipated"]), 501400.0)
        # Once VO-01 is approved it moves up into "approved to date" and out
        # of the awaiting line.
        vo_approve(self, first["id"])
        c2b = commercial.variation_pdf_context(
            Variation.objects.get(pk=second["id"]))
        self.assertEqual(float(c2b["prior_approved"]), 1400.0)
        self.assertEqual(c2b["prior_pending_refs"], "")
        # An approved VO never shows the awaiting line — its bottom line is
        # the revised contract sum itself.
        vo_approve(self, second["id"])
        c2c = commercial.variation_pdf_context(
            Variation.objects.get(pk=second["id"]))
        self.assertEqual(c2c["prior_pending"], [])
        self.assertIn("Revised contract sum", render_to_string(
            "pdf/variation_order.html", c2c))

    def test_omission_subtracts(self):
        v = self._create("OMISSION")
        self.assertEqual(float(v["signed_total"]), -1400.0)
        vo_send(self, v['id'])
        r = vo_approve(self, v['id'])
        self.assertEqual(float(r.data["contract"]["revised"]), 498600.0)

    def test_approved_edit_reverts_to_draft_for_reapproval(self):
        # Owner 2026-08-11: an approved VO stays fixable while unclaimed, but
        # editing INVALIDATES the approval — it returns to DRAFT, leaves the
        # revised contract sum, and runs submit → approve again.
        v = self._create()
        vo_approve(self, v["id"])
        r = self.client.post(f"/api/v1/variations/{v['id']}/items",
                             {"rows": [
                                 {"item_code": "V1", "description":
                                  "Coping stone", "unit": "m", "qty": "50",
                                  "rate_supply": "25", "rate_install": "10"}]},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        vv = next(x for x in r.data["variations"] if x["id"] == v["id"])
        self.assertEqual(vv["status"], "DRAFT")               # back for approval
        self.assertEqual(float(vv["gross"]), 1750.0)          # 50 × 35
        self.assertEqual(float(r.data["contract"]["revised"]), 500000.0)
        vo_approve(self, v["id"])                                # re-approve
        r = self.client.get(f"/api/v1/projects/{self.project.id}/variations")
        self.assertEqual(float(r.data["contract"]["revised"]), 501750.0)

    def test_approved_edit_reseeds_draft_claims_and_locks_after_claiming(self):
        from .models import ProgressClaim
        v = self._create()
        vo_approve(self, v["id"])
        self.client.post(f"/api/v1/projects/{self.project.id}/boq/items",
                         {"rows": [{"item_code": "A", "description": "Item A",
                                    "unit": "no", "qty": "10",
                                    "rate_combined": "10"}]}, format="json")
        cid = self.client.post(
            f"/api/v1/projects/{self.project.id}/claims/create", {},
            format="json").data["claims"][-1]["id"]
        claim = ProgressClaim.objects.get(pk=cid)
        self.assertEqual(
            claim.items.filter(variation_item__isnull=False).count(), 1)
        # editing the approved VO drops it to DRAFT; the draft claim's VO
        # lines cascade off and come back when the VO is re-approved
        r = self.client.post(f"/api/v1/variations/{v['id']}/items",
                             {"rows": [
                                 {"item_code": "V1", "description": "Coping",
                                  "unit": "m", "qty": "40",
                                  "rate_supply": "30", "rate_install": "10"},
                                 {"item_code": "V2", "description": "Lights",
                                  "unit": "no", "qty": "10",
                                  "rate_supply": "8", "rate_install": "2"}]},
                             format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(
            claim.items.filter(variation_item__isnull=False).count(), 0)
        vo_approve(self, v["id"])                                # re-approve
        self.assertEqual(
            claim.items.filter(variation_item__isnull=False).count(), 2)
        # claim value against it and submit → the VO is locked
        ci = claim.items.filter(variation_item__isnull=False).first()
        from decimal import Decimal
        ci.cumulative_qty = Decimal("5")
        ci.save()
        claim.status = "SUBMITTED"
        claim.save(update_fields=["status"])
        r = self.client.post(f"/api/v1/variations/{v['id']}/items",
                             {"rows": []}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("correcting variation", r.data["detail"])

    def test_site_staff_cannot_see_variations(self):
        self.client.force_authenticate(self.se)
        r = self.client.get(f"/api/v1/projects/{self.project.id}/variations")
        self.assertEqual(r.status_code, 403)


class ProgressClaimTests(TestCase):
    """The interim claim (IPA) waterfall: BOQ + approved VOs valued to date,
    advance recovery, retention, previous-claim chaining and output GST."""

    def setUp(self):
        self.site = Site.objects.create(
            code="VKR", name="Vakkaru", status=Site.Status.ACTIVE,
            start_date=date.today() - timedelta(days=90))
        # small numbers so the 40% advance actually bites the recovery cap
        self.project = Project.objects.create(
            site=self.site, code="POOLS17", title="17 Swimming Pools",
            contract_value="3000", contract_type="LUMP_SUM",
            advance_payment_pct="40", retention_pct="10", output_gst_pct="8")
        self.qs = make_user("qs1", User.Role.QS)
        self.se = make_user("se1", User.Role.SITE_ENGINEER, site=self.site)
        self.director = make_user("dir1", User.Role.DIRECTOR)
        self.admin = make_user("adm1", User.Role.ADMIN)
        self.client = APIClient()
        self.client.force_authenticate(self.qs)
        # BOQ: A = 100 × 10 = 1000, B = 100 × 20 = 2000  (total 3000)
        self.client.post(
            f"/api/v1/projects/{self.project.id}/boq/items",
            {"rows": [
                {"item_code": "A", "description": "Item A", "unit": "no",
                 "qty": "100", "rate_combined": "10"},
                {"item_code": "B", "description": "Item B", "unit": "no",
                 "qty": "100", "rate_combined": "20"}]},
            format="json")

    def _create(self, data=None):
        r = self.client.post(
            f"/api/v1/projects/{self.project.id}/claims/create",
            data or {}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        return r.data["claims"][-1]

    def _detail(self, cid):
        return self.client.get(f"/api/v1/claims/{cid}").data

    def _value_pct(self, cid, mapping):
        d = self._detail(cid)
        rows = [{"id": ln["id"], "cumulative_pct": mapping[ln["item_code"]]}
                for ln in d["lines"] if ln["item_code"] in mapping]
        return self.client.post(f"/api/v1/claims/{cid}/items",
                                {"rows": rows}, format="json").data

    def _status(self, cid, s):
        # Certifying is the Director's clearance; other moves stay with the QS.
        if s == "CERTIFIED":
            self.client.force_authenticate(self.director)
            r = self.client.post(f"/api/v1/claims/{cid}/status",
                                 {"status": s}, format="json")
            self.client.force_authenticate(self.qs)
            return r
        return self.client.post(f"/api/v1/claims/{cid}/status",
                                {"status": s}, format="json")

    def test_only_director_can_certify_claim(self):
        cid = self._create({"claim_type": "ADVANCE"})["id"]
        self._status(cid, "SUBMITTED")
        # QS submits but cannot clear the IPA.
        r = self.client.post(f"/api/v1/claims/{cid}/status",
                             {"status": "CERTIFIED"}, format="json")
        self.assertIn(r.status_code, (400, 403))
        from .models import ProgressClaim
        self.assertEqual(ProgressClaim.objects.get(pk=cid).status, "SUBMITTED")
        # Director clears it.
        self.client.force_authenticate(self.director)
        r = self.client.post(f"/api/v1/claims/{cid}/status",
                             {"status": "CERTIFIED"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.client.force_authenticate(self.qs)
        c = ProgressClaim.objects.get(pk=cid)
        self.assertEqual(c.status, "CERTIFIED")
        self.assertEqual(c.certified_by_id, self.director.id)

    def test_admin_reopens_certified_claim_to_amend(self):
        from .models import ProgressClaim
        cid = self._create({"claim_type": "ADVANCE"})["id"]
        self._status(cid, "SUBMITTED")
        self._status(cid, "CERTIFIED")          # director certifies
        inv = ProgressClaim.objects.get(pk=cid).invoice_no
        self.assertTrue(inv)
        # the QS cannot reopen a certified claim
        r = self.client.post(f"/api/v1/claims/{cid}/status",
                             {"status": "DRAFT"}, format="json")
        self.assertIn(r.status_code, (400, 403))
        self.assertEqual(ProgressClaim.objects.get(pk=cid).status, "CERTIFIED")
        # an Admin can — and the invoice number is preserved
        self.client.force_authenticate(self.admin)
        r = self.client.post(f"/api/v1/claims/{cid}/status",
                             {"status": "DRAFT"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.client.force_authenticate(self.qs)
        c = ProgressClaim.objects.get(pk=cid)
        self.assertEqual(c.status, "DRAFT")
        self.assertEqual(c.invoice_no, inv)

    def test_a_certified_claim_a_later_one_is_built_on_stays_shut(self):
        """Reopening is refused once a later claim is submitted, certified
        or paid — that claim reads this one's figures (owner 2026-12-05). A
        later claim still in draft follows the change, so it does not stop
        it."""
        from .models import ProgressClaim
        cid = self._create({"claim_type": "ADVANCE"})["id"]
        self._status(cid, "SUBMITTED")
        self._status(cid, "CERTIFIED")
        first = ProgressClaim.objects.get(pk=cid)
        later = ProgressClaim.objects.create(
            project=self.project, ref="IPA-LATER", seq=99,
            claim_type="INTERIM",
            previous=first, status="DRAFT")
        self.client.force_authenticate(self.admin)
        d = self.client.get(f"/api/v1/claims/{cid}").data
        self.assertIsNone(d["claim"]["reopen_blocked_by"])
        for st in ("SUBMITTED", "CERTIFIED", "PAID"):
            ProgressClaim.objects.filter(pk=later.pk).update(status=st)
            d = self.client.get(f"/api/v1/claims/{cid}").data
            self.assertEqual(d["claim"]["reopen_blocked_by"], "IPA-LATER")
            r = self.client.post(f"/api/v1/claims/{cid}/status",
                                 {"status": "DRAFT"}, format="json")
            self.assertEqual(r.status_code, 400)
            self.assertIn("IPA-LATER", r.data["detail"])
            self.assertEqual(ProgressClaim.objects.get(pk=cid).status,
                             "CERTIFIED")
        # the later claim rejected: it no longer stands on this one
        ProgressClaim.objects.filter(pk=later.pk).update(status="REJECTED")
        r = self.client.post(f"/api/v1/claims/{cid}/status",
                             {"status": "DRAFT"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)

    def test_boq_delete_blocked_once_a_claim_exists(self):
        from .models import Boq
        # raise a claim (locks the BOQ), then a Director unlocks it
        self._create()
        self.client.post(f"/api/v1/projects/{self.project.id}/boq/lock",
                         {"locked": False}, format="json")
        r = self.client.delete(
            f"/api/v1/projects/{self.project.id}/boq/delete")
        self.assertEqual(r.status_code, 400)
        self.assertIn("claim", r.data["detail"].lower())
        self.assertTrue(Boq.objects.filter(project=self.project).exists())

    def test_advance_claim_then_interim_recovers_it(self):
        # Advance = 40% of 3000 = 1200; + 8% GST = 1296. No work lines.
        a = self._create({"claim_type": "ADVANCE"})
        self.assertEqual(a["claim_type"], "ADVANCE")
        wa = self._detail(a["id"])["waterfall"]
        self.assertEqual(float(wa["advance_received"]), 1200.0)
        self.assertEqual(float(wa["net_due"]), 1200.0)
        self.assertEqual(float(wa["total"]), 1296.0)
        self.assertEqual(self._detail(a["id"])["lines"], [])   # no work lines
        # it submits + certifies without any valued line
        self.assertEqual(self._status(a["id"], "SUBMITTED").status_code, 200)
        self.assertEqual(self._status(a["id"], "CERTIFIED").status_code, 200)
        # Interim: value work at 50% (k_gross 1500). Recovery = 40%×1500 = 600.
        c = self._create()
        self._value_pct(c["id"], {"A": "50", "B": "50"})
        wc = self._detail(c["id"])["waterfall"]
        self.assertEqual(float(wc["k_gross"]), 1500.0)
        self.assertEqual(float(wc["advance_recovered"]), 600.0)
        self.assertEqual(float(wc["previously_certified"]), 1200.0)
        # net due = work 1500 − recovery 600 − retention 150 = 750
        self.assertEqual(float(wc["net_due"]), 750.0)

    def test_previous_column_carries_from_prior_claim(self):
        # The reported bug: a subsequent claim showed the previous claim's
        # progress as 0. Claim 1 values A at 50% and is certified; claim 2 must
        # report A's previous figure as that locked 50% / 500, not 0.
        c1 = self._create()
        self._value_pct(c1["id"], {"A": "50", "B": "40"})
        self._status(c1["id"], "SUBMITTED")
        self._status(c1["id"], "CERTIFIED")
        c2 = self._create()
        line_a = next(ln for ln in self._detail(c2["id"])["lines"]
                      if ln["item_code"] == "A")
        self.assertEqual(float(line_a["previous_value"]), 500.0)   # 50% × 1000
        self.assertEqual(float(line_a["previous_pct"]), 50.0)

    def test_basis_inherits_but_can_switch_mid_contract(self):
        # A later claim inherits the previous basis, but the QS may switch it
        # (owner 2026-08-11: North Jetty moved from % to site measurements).
        # Prior claims keep valuing by THEIR basis, so the chain stays exact.
        c1 = self._create()
        self.assertEqual(c1["basis"], "PERCENT")
        self._value_pct(c1["id"], {"A": "50"})           # 50% of 1000 = 500
        self._status(c1["id"], "SUBMITTED")
        self._status(c1["id"], "CERTIFIED")
        c2 = self._create()
        d2 = self._detail(c2["id"])["claim"]
        self.assertEqual(d2["basis"], "PERCENT")          # inherited
        self.assertTrue(d2["basis_inherited"])
        r = self.client.post(f"/api/v1/claims/{c2['id']}/meta",
                             {"basis": "MEASURED"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        # measured going forward: A now 70 no cumulative → 700; the previous
        # %-based 500 still reads correctly, current = 200
        d = self._detail(c2["id"])
        row = next(ln for ln in d["lines"] if ln["item_code"] == "A")
        self.client.post(f"/api/v1/claims/{c2['id']}/items",
                         {"rows": [{"id": row["id"],
                                    "cumulative_qty": "70"}]}, format="json")
        d = self._detail(c2["id"])
        row = next(ln for ln in d["lines"] if ln["item_code"] == "A")
        self.assertEqual(float(row["previous_value"]), 500.0)
        self.assertEqual(float(row["cumulative_value"]), 700.0)
        self.assertEqual(float(row["current_value"]), 200.0)
        self.assertEqual(float(row["contract_qty"]), 100.0)  # shown on screen
        self.assertEqual(float(row["rate"]), 10.0)

    def test_previous_value_survives_a_legacy_basis_mismatch(self):
        # Safety net for pre-lock data: even if a chained claim carries a
        # different basis than its predecessor, the previous figure is valued
        # on the PREVIOUS claim's own basis — so it never collapses to 0.
        from .models import ProgressClaim
        c1 = self._create()
        self._value_pct(c1["id"], {"A": "50", "B": "40"})
        self._status(c1["id"], "SUBMITTED")
        self._status(c1["id"], "CERTIFIED")
        c2 = self._create()
        # force the mismatch the API would now refuse
        ProgressClaim.objects.filter(pk=c2["id"]).update(basis="MEASURED")
        line_a = next(ln for ln in self._detail(c2["id"])["lines"]
                      if ln["item_code"] == "A")
        self.assertEqual(float(line_a["previous_value"]), 500.0)

    def test_recovery_can_be_reduced_then_caught_up(self):
        # advance 1200; interim work 50% (k_gross 1500) → formula recovery 600
        self._status(self._create({"claim_type": "ADVANCE"})["id"], "SUBMITTED")
        adv = self.project.claims.get(claim_type="ADVANCE")
        self._status(adv.id, "CERTIFIED")
        c1 = self._create()
        self._value_pct(c1["id"], {"A": "50", "B": "50"})
        # client agrees to recover only 200 on this claim
        self.client.post(f"/api/v1/claims/{c1['id']}/meta",
                         {"advance_recovered_override": "200"}, format="json")
        w1 = self._detail(c1["id"])["waterfall"]
        self.assertEqual(float(w1["advance_recovered"]), 200.0)
        # net due rises vs the 600 default: 1500 − 200 − 150 = 1150
        self.assertEqual(float(w1["net_due"]), 1150.0)
        self._status(c1["id"], "SUBMITTED")
        self._status(c1["id"], "CERTIFIED")
        # next claim (work 100%, k_gross 3000) uses the formula again and
        # catches the deferred recovery up to the full 1200
        c2 = self._create()
        self._value_pct(c2["id"], {"A": "100", "B": "100"})
        w2 = self._detail(c2["id"])["waterfall"]
        self.assertEqual(float(w2["advance_recovered"]), 1200.0)   # cumulative

    def test_back_charge_is_contra_after_gst(self):
        # A back charge is a GST-inclusive client contra: GST is charged on the
        # full certified work, then the back charge is deducted AFTER GST (owner
        # 2026-07-25). It never reduces the taxable value / our output GST.
        c = self._create()
        self._value_pct(c["id"], {"A": "65", "B": "65"})
        r = self.client.post(
            f"/api/v1/claims/{c['id']}/deductions",
            {"rows": [{"label": "Materials from store",
                       "cumulative_amount": "112.52"}]}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        d = self._detail(c["id"])
        w = d["waterfall"]
        self.assertEqual(float(w["deductions_present"]), 112.52)
        # net due (taxable) = gross − advance recovery − retention (NO back charge)
        self.assertEqual(
            round(float(w["net_due"]), 2),
            round(float(w["k_gross"]) - float(w["advance_recovered"])
                  - float(w["retention_held"]), 2))
        # GST is on the full certified work; the back charge comes off after
        self.assertEqual(round(float(w["gst"]), 2),
                         round(float(w["net_due"]) * 8 / 100, 2))
        self.assertEqual(round(float(w["total"]), 2),
                         round(float(w["net_due"]) + float(w["gst"]), 2))
        self.assertEqual(round(float(w["net_to_pay"]), 2),
                         round(float(w["total"]) - 112.52, 2))
        self.assertEqual(d["deduction_lines"][0]["label"], "Materials from store")

    def test_a_project_can_keep_back_charges_off_the_ipc(self):
        """17POOL's client wanted the after-GST back charges off the payment
        certificate but still on the invoice (owner 2026-10-25)."""
        from . import commercial
        from .models import ProgressClaim, Project
        c = self._create()
        self._value_pct(c["id"], {"A": "65", "B": "65"})
        self.client.post(f"/api/v1/claims/{c['id']}/deductions",
                         {"rows": [{"label": "Food Cost",
                                    "cumulative_amount": "112.52"}]},
                         format="json")
        claim = ProgressClaim.objects.get(pk=c["id"])
        w = commercial.claim_valuation(claim)["waterfall"]

        def net_row(rows):
            return next(r for r in rows if r["label"] == "Net amount to pay")
        # default: on both
        ipc = commercial.claim_pdf_context(claim)
        self.assertTrue(any("Food Cost" in r["label"] for r in ipc["summary"]))
        Project.objects.filter(pk=claim.project_id).update(
            ipc_shows_back_charges=False)
        claim = ProgressClaim.objects.get(pk=c["id"])
        ipc = commercial.claim_pdf_context(claim)
        self.assertFalse(any("back charge" in r["label"]
                             for r in ipc["summary"]))
        self.assertEqual(ipc["deductions"], [])
        # the certificate's net is the total with GST
        self.assertEqual(net_row(ipc["summary"])["present"],
                         commercial._fmt_money(w["total"], 3))
        # the invoice still deducts it
        inv = commercial.invoice_pdf_context(claim)
        self.assertTrue(any("Food Cost" in r["label"] for r in inv["summary"]))
        self.assertEqual(float(inv["net_to_pay"]),
                         round(float(w["total"]) - 112.52, 2))

    def test_an_amount_withheld_is_its_own_line_and_is_released_later(self):
        """The client withholds a sum against a pending snag — not retention,
        not a back charge (owner 2026-10-07). It comes off the certified
        work under its own name, and lowering its running total on a later
        claim pays it back by itself."""
        from . import commercial
        from .models import ClaimDeduction, ProgressClaim
        c1 = self._create()
        self._value_pct(c1["id"], {"A": "65", "B": "65"})
        r = self.client.post(
            f"/api/v1/claims/{c1['id']}/deductions",
            {"rows": [{"label": "Hold until snags cleared",
                       "cumulative_amount": "1500", "kind": "WITHHELD"}]},
            format="json")
        self.assertEqual(r.status_code, 200, r.data)
        row = ClaimDeduction.objects.get(claim_id=c1["id"])
        self.assertEqual((row.kind, row.before_gst), ("WITHHELD", True))
        d1 = self._detail(c1["id"])
        w1 = d1["waterfall"]
        self.assertEqual(float(w1["withheld_cumulative"]), 1500.0)
        self.assertEqual(d1["deduction_lines"][0]["kind"], "WITHHELD")
        self.assertEqual(round(float(w1["net_due"]), 2),
                         round(float(w1["k_gross"]) - float(w1["advance_recovered"])
                               - float(w1["retention_held"]) - 1500, 2))
        labels = [x["label"] for x in commercial.claim_payment_summary(
            ProgressClaim.objects.get(pk=c1["id"]))]
        self.assertIn("Less: amount withheld — Hold until snags cleared", labels)
        self.assertFalse(any("back charge" in lb for lb in labels))
        self._status(c1["id"], "SUBMITTED")
        self._status(c1["id"], "CERTIFIED")
        # the next claim carries the line; the snags are cleared, so the QS
        # lowers it to 0 and the 1,500 comes back on this claim
        c2 = self._create()
        d2 = self._detail(c2["id"])
        self.assertEqual([(x["label"], x["kind"], float(x["cumulative"]))
                          for x in d2["deduction_lines"]],
                         [("Hold until snags cleared", "WITHHELD", 1500.0)])
        self._value_pct(c2["id"], {"A": "65", "B": "65"})     # no new work
        self.client.post(
            f"/api/v1/claims/{c2['id']}/deductions",
            {"rows": [{"label": "Hold until snags cleared",
                       "cumulative_amount": "0", "kind": "WITHHELD"}]},
            format="json")
        w2 = self._detail(c2["id"])["waterfall"]
        self.assertEqual(round(float(w2["net_due"]), 2), 1500.0)
        self.assertEqual(float(w2["withheld_cumulative"]), 0.0)

    def test_an_earlier_charge_dropped_from_the_list_is_reported(self):
        """The screen is told what earlier claims deducted that this one's
        list leaves out; putting the earlier name back clears it."""
        c1 = self._create()
        self._value_pct(c1["id"], {"A": "50", "B": "50"})
        self.client.post(
            f"/api/v1/claims/{c1['id']}/deductions",
            {"rows": [{"label": "Hoist hire", "cumulative_amount": "140",
                       "before_gst": True}]}, format="json")
        self._status(c1["id"], "SUBMITTED")
        self._status(c1["id"], "CERTIFIED")
        c2 = self._create()
        self.assertEqual(self._detail(c2["id"])["carried_deductions"], [])
        self._value_pct(c2["id"], {"A": "60", "B": "60"})
        r = self.client.post(
            f"/api/v1/claims/{c2['id']}/deductions",
            {"rows": [{"label": "Plant and machinery",
                       "cumulative_amount": "160", "before_gst": True}]},
            format="json")
        self.assertEqual(r.status_code, 200, r.data)
        got = r.data["carried_deductions"]
        self.assertEqual(
            [(d["label"], float(d["cumulative"]), d["from_ref"])
             for d in got], [("Hoist hire", 140.0, c1["ref"])])
        r = self.client.post(
            f"/api/v1/claims/{c2['id']}/deductions",
            {"rows": [{"label": "hoist hire ", "cumulative_amount": "160",
                       "before_gst": True}]}, format="json")
        self.assertEqual(r.data["carried_deductions"], [])
        self.assertEqual(float(r.data["deduction_lines"][0]["present"]), 20.0)

    def test_one_name_cannot_be_two_lines_of_a_claim(self):
        c = self._create()
        r = self.client.post(
            f"/api/v1/claims/{c['id']}/deductions",
            {"rows": [{"label": "Food", "cumulative_amount": "100"},
                      {"label": " food", "cumulative_amount": "40"}]},
            format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("both called", r.data["detail"])

    def test_a_back_charge_can_be_taken_before_gst(self):
        """Some back charges are netted off the certified work itself, so
        GST is charged on the reduced amount; the rest stay a GST-inclusive
        contra after GST (owner 2026-09-19)."""
        c = self._create()
        self._value_pct(c["id"], {"A": "65", "B": "65"})
        r = self.client.post(
            f"/api/v1/claims/{c['id']}/deductions",
            {"rows": [{"label": "Client-supplied cement",
                       "cumulative_amount": "100", "before_gst": True},
                      {"label": "Materials from store",
                       "cumulative_amount": "50"}]}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        d = self._detail(c["id"])
        w = d["waterfall"]
        self.assertEqual(float(w["deductions_pre_present"]), 100.0)
        self.assertEqual(float(w["deductions_present"]), 50.0)
        # the before-GST charge comes off in the cumulative block, so net
        # now due IS the taxable amount; retention is still on the work done
        self.assertEqual(round(float(w["net_due"]), 2),
                         round(float(w["k_gross"]) - float(w["advance_recovered"])
                               - float(w["retention_held"]) - 100, 2))
        self.assertEqual(float(w["taxable_due"]), float(w["net_due"]))
        # retention is on the work certified net of the before-GST charges
        self.assertEqual(round(float(w["retention_held"]), 3),
                         round((float(w["k_gross"]) - 100) * 10 / 100, 3))
        self.assertEqual(round(float(w["gst"]), 2),
                         round(float(w["net_due"]) * 8 / 100, 2))
        self.assertEqual(round(float(w["total"]), 2),
                         round(float(w["net_due"]) + float(w["gst"]), 2))
        self.assertEqual(round(float(w["net_to_pay"]), 2),
                         round(float(w["total"]) - 50, 2))
        flags = {x["label"]: x["before_gst"] for x in d["deduction_lines"]}
        self.assertEqual(flags, {"Client-supplied cement": True,
                                 "Materials from store": False})
        # the client's payment summary puts each on its side of GST
        from . import commercial
        from .models import ProgressClaim
        labels = [row["label"] for row in commercial.claim_payment_summary(
            ProgressClaim.objects.get(pk=c["id"]))]
        gst_at = next(i for i, l in enumerate(labels) if l.startswith("GST"))
        pre_at = labels.index("Less: back charge — Client-supplied cement")
        self.assertLess(pre_at, labels.index("Retention"))     # above retention
        self.assertLess(labels.index("Retention"), gst_at)
        self.assertNotIn("Taxable amount", labels)
        self.assertGreater(labels.index("Less: back charge — Materials from store"),
                           gst_at)
        # the cumulative figures agree with the present ones on a first claim
        self.assertEqual(float(w["taxable_cumulative"]), float(w["taxable_due"]))
        # the client's tax invoice and the IPA print the same order
        from django.template.loader import render_to_string
        claim = ProgressClaim.objects.get(pk=c["id"])
        for tpl, ctx in (("pdf/tax_invoice.html",
                          commercial.invoice_pdf_context(claim)),
                         ("pdf/claim_ipa.html",
                          commercial.claim_pdf_context(claim))):
            html = render_to_string(tpl, ctx)
            pre = html.index("Client-supplied cement")
            retention = html.index("Retention")
            gst = html.index("GST @ 8%")
            post = html.index("Materials from store")
            self.assertTrue(pre < retention < gst < post, tpl)

    def test_ipa_and_invoice_pdfs_show_advance_and_deductions(self):
        from django.template.loader import render_to_string

        from core import commercial
        from core.models import ProgressClaim
        # advance claim → IPA shows the advance-received line
        a = self._create({"claim_type": "ADVANCE"})
        ac = ProgressClaim.objects.get(pk=a["id"])
        ipa = render_to_string("pdf/claim_ipa.html",
                               commercial.claim_pdf_context(ac))
        self.assertIn("Advance received", ipa)
        # advance invoice figures carry thousands separators like the interim
        # Payment Summary (advance = 40% of 3000 = 1,200.00)
        adv_inv = render_to_string(
            "pdf/tax_invoice.html", commercial.invoice_pdf_context(ac))
        self.assertIn("1,200.00", adv_inv)
        self.assertNotIn(">1200.00<", adv_inv)
        # the 4-column Payment Summary (Contract / Cumulative / Previous /
        # Present) is present
        for col in ("Cumulative", "Previous", "Present"):
            self.assertIn(col, ipa)
        self._status(a["id"], "SUBMITTED")
        self._status(a["id"], "CERTIFIED")
        # interim with a back-charge → IPA + invoice show it + net-to-pay
        c = self._create()
        self._value_pct(c["id"], {"A": "50", "B": "50"})
        self.client.post(
            f"/api/v1/claims/{c['id']}/deductions",
            {"rows": [{"label": "Diesel from store",
                       "cumulative_amount": "112.52"}]}, format="json")
        cc = ProgressClaim.objects.get(pk=c["id"])
        ipa2 = render_to_string("pdf/claim_ipa.html",
                                commercial.claim_pdf_context(cc))
        self.assertIn("Diesel from store", ipa2)
        # back charge is a contra AFTER the certified claim + GST, then net pay
        self.assertIn("Total amount", ipa2)
        self.assertIn("Total with GST", ipa2)
        self.assertIn("Net amount to pay", ipa2)
        # the detailed item-by-item valuation follows the summary sheet
        self.assertIn("Detailed valuation", ipa2)
        self.assertIn("Total value of works", ipa2)
        inv = render_to_string("pdf/tax_invoice.html",
                               commercial.invoice_pdf_context(cc))
        self.assertIn("Diesel from store", inv)
        self.assertIn("Total with GST", inv)

    def test_create_locks_boq_and_seeds_lines(self):
        c = self._create()
        self.assertEqual(c["ref"], "IPA-01")
        self.assertEqual(c["basis"], "PERCENT")     # lump-sum default
        # snapshotted terms
        self.assertEqual(float(c["advance_pct"]), 40.0)
        self.assertEqual(float(c["retention_pct"]), 10.0)
        self.assertEqual(float(c["gst_pct"]), 8.0)
        # BOQ is now locked (baseline frozen)
        boq = self.client.get(
            f"/api/v1/projects/{self.project.id}/boq").data
        self.assertTrue(boq["is_locked"])
        # one claim line per priced item
        self.assertEqual(len(self._detail(c["id"])["lines"]), 2)

    def test_first_claim_waterfall(self):
        c = self._create()
        # A at 50% → 500, B at 25% → 500  (K1 = 1000)
        r = self._value_pct(c["id"], {"A": "50", "B": "25"})
        w = r["waterfall"]
        self.assertEqual(float(w["k1_work_done"]), 1000.0)
        self.assertEqual(float(w["k_gross"]), 1000.0)
        # advance recovery: 40% of 1000 = 400 (cap 1200, not hit)
        self.assertEqual(float(w["advance_recovered"]), 400.0)
        # retention 10% of 1000 = 100 held
        self.assertEqual(float(w["retention_held"]), 100.0)
        # N = 1000 − 400 − 100 = 500 ; nothing previous → Q = 500
        self.assertEqual(float(w["net_cumulative"]), 500.0)
        self.assertEqual(float(w["previously_certified"]), 0.0)
        self.assertEqual(float(w["net_due"]), 500.0)
        # GST 8% of 500 = 40 ; total 540
        self.assertEqual(float(w["gst"]), 40.0)
        self.assertEqual(float(w["total"]), 540.0)

    def test_second_claim_chains_off_the_first(self):
        c1 = self._create()
        self._value_pct(c1["id"], {"A": "50", "B": "25"})
        # a second claim carries the cumulative % forward from the first
        c2 = self._create()
        seeded = {ln["item_code"]: ln["cumulative_pct"]
                  for ln in self._detail(c2["id"])["lines"]}
        self.assertEqual(float(seeded["A"]), 50.0)
        self.assertEqual(float(seeded["B"]), 25.0)
        # bump to A 100% (1000), B 50% (1000) + 200 material on site
        self.client.post(f"/api/v1/claims/{c2['id']}/meta",
                         {"material_on_site": "200"}, format="json")
        r = self._value_pct(c2["id"], {"A": "100", "B": "50"})
        w = r["waterfall"]
        self.assertEqual(float(w["k1_work_done"]), 2000.0)
        self.assertEqual(float(w["k2_material_on_site"]), 200.0)
        self.assertEqual(float(w["k_gross"]), 2200.0)
        self.assertEqual(float(w["advance_recovered"]), 880.0)   # 40% of 2200
        self.assertEqual(float(w["retention_held"]), 220.0)      # 10% of 2200
        self.assertEqual(float(w["net_cumulative"]), 1100.0)
        self.assertEqual(float(w["previously_certified"]), 500.0)  # claim 1 N
        self.assertEqual(float(w["net_due"]), 600.0)             # 1100 − 500
        self.assertEqual(float(w["gst"]), 48.0)
        self.assertEqual(float(w["total"]), 648.0)

    def test_approved_variation_is_claimable(self):
        # add + approve a VO, then a claim should include its line
        v = self.client.post(
            f"/api/v1/projects/{self.project.id}/variations/create",
            {"title": "Extra", "kind": "ADDITION", "rows": [
                {"item_code": "V1", "description": "Extra work", "unit": "no",
                 "qty": "10", "rate_combined": "50"}]}, format="json").data
        vid = v["variations"][-1]["id"]
        vo_send(self, vid)
        vo_approve(self, vid)
        c = self._create()
        lines = self._detail(c["id"])["lines"]
        vo = next(ln for ln in lines if ln["source"] == "VO")
        self.assertEqual(vo["item_code"], "V1")
        r = self._value_pct(c["id"], {"V1": "100"})
        self.assertEqual(float(r["waterfall"]["k4_variations"]), 500.0)

    def test_section_summary_rolls_up_to_bill_headings(self):
        # A BOQ whose bills are heading rows; most priced lines leave their
        # Section box blank, a couple carry a finer sub-tag.
        self.client.post(
            f"/api/v1/projects/{self.project.id}/boq/items", {"rows": [
                {"section": "SUBSTRUCTURE", "is_heading": True},
                {"item_code": "A", "description": "Excavation",
                 "qty": "10", "rate_combined": "5"},          # blank section
                {"item_code": "B", "description": "Concrete",
                 "section": "Concrete Works", "qty": "2",
                 "rate_combined": "100"},                     # sub-tag
                {"section": "SUPERSTRUCTURE", "is_heading": True},
                {"item_code": "C", "description": "Roof",
                 "qty": "1", "rate_combined": "50"}]},        # blank section
            format="json")
        c = self._create()
        self._value_pct(c["id"], {"A": "100", "B": "100", "C": "100"})
        d = self._detail(c["id"])
        secs = {s["section"] for s in d["section_summary"]}
        # blank-section lines inherit their heading; the tagged one keeps it;
        # nothing lands in the "—" bucket
        self.assertEqual(secs, {"SUBSTRUCTURE", "Concrete Works",
                                "SUPERSTRUCTURE"})
        self.assertNotIn("—", secs)
        by_code = {ln["item_code"]: ln["section"] for ln in d["lines"]}
        self.assertEqual(by_code["A"], "SUBSTRUCTURE")   # inherited heading
        self.assertEqual(by_code["B"], "Concrete Works")  # kept its sub-tag
        self.assertEqual(by_code["C"], "SUPERSTRUCTURE")

    def test_measured_basis_uses_quantity(self):
        self.project.contract_type = "REMEASUREMENT"
        self.project.save(update_fields=["contract_type"])
        c = self._create()
        self.assertEqual(c["basis"], "MEASURED")
        d = self._detail(c["id"])
        rows = [{"id": ln["id"], "cumulative_qty": "60"}
                for ln in d["lines"] if ln["item_code"] == "A"]
        r = self.client.post(f"/api/v1/claims/{c['id']}/items",
                             {"rows": rows}, format="json").data
        # 60 × rate 10 = 600
        self.assertEqual(float(r["waterfall"]["k1_work_done"]), 600.0)

    def test_draft_only_editing_and_status_flow(self):
        c = self._create()
        self._value_pct(c["id"], {"A": "50", "B": "25"})
        cid = c["id"]
        self.client.post(f"/api/v1/claims/{cid}/status",
                         {"status": "SUBMITTED"}, format="json")
        # can no longer value a submitted claim
        blocked = self.client.post(f"/api/v1/claims/{cid}/items",
                                   {"rows": []}, format="json")
        self.assertEqual(blocked.status_code, 400)
        r = self._status(cid, "CERTIFIED")   # Director clears it
        self.assertEqual(r.data["claim"]["status"], "CERTIFIED")
        self.assertIsNotNone(r.data["claim"]["certified_at"])

    def test_site_staff_cannot_see_claims(self):
        self._create()
        self.client.force_authenticate(self.se)
        r = self.client.get(f"/api/v1/projects/{self.project.id}/claims")
        self.assertEqual(r.status_code, 403)

    # ---- P4: certified revenue + client receipts --------------------------

    def _certify(self, cid):
        self.client.post(f"/api/v1/claims/{cid}/status",
                         {"status": "SUBMITTED"}, format="json")
        return self._status(cid, "CERTIFIED")   # Director clears it

    def _revenue(self):
        return self.client.get(
            f"/api/v1/projects/{self.project.id}/claims").data["revenue"]

    def test_certified_claim_becomes_project_revenue(self):
        c = self._create()
        self._value_pct(c["id"], {"A": "50", "B": "25"})   # K gross 1000
        r = self._certify(c["id"])
        self.assertEqual(r.data["claim"]["status"], "CERTIFIED")
        rev = self._revenue()
        self.assertEqual(float(rev["certified_revenue"]), 1000.0)  # ex-GST
        self.assertEqual(float(rev["billed"]), 540.0)              # incl GST
        self.assertEqual(float(rev["retention_held"]), 100.0)
        self.assertEqual(float(rev["received"]), 0.0)
        self.assertEqual(float(rev["outstanding"]), 540.0)
        self.assertEqual(rev["claims_certified"], 1)

    def test_draft_claim_is_not_revenue(self):
        c = self._create()
        self._value_pct(c["id"], {"A": "50", "B": "25"})   # left DRAFT
        rev = self._revenue()
        self.assertEqual(float(rev["certified_revenue"]), 0.0)
        self.assertEqual(rev["claims_certified"], 0)

    def test_receipt_reduces_outstanding_and_settles_claim(self):
        c = self._create()
        self._value_pct(c["id"], {"A": "50", "B": "25"})
        self._certify(c["id"])
        url = f"/api/v1/projects/{self.project.id}/receipts"
        self.client.post(url, {"amount": "200", "received_on": "2026-07-16",
                               "claim_id": c["id"], "reference": "TT-1"},
                         format="json")
        rev = self._revenue()
        self.assertEqual(float(rev["received"]), 200.0)
        self.assertEqual(float(rev["outstanding"]), 340.0)
        # settle the balance → claim auto-advances to PAID
        self.client.post(url, {"amount": "340", "received_on": "2026-07-16",
                               "claim_id": c["id"]}, format="json")
        payload = self.client.get(
            f"/api/v1/projects/{self.project.id}/claims").data
        self.assertEqual(float(payload["revenue"]["outstanding"]), 0.0)
        claim = next(x for x in payload["claims"] if x["id"] == c["id"])
        self.assertEqual(claim["status"], "PAID")
        self.assertEqual(len(payload["receipts"]), 2)

    def test_receipt_validation_and_delete(self):
        c = self._create()
        self._value_pct(c["id"], {"A": "50", "B": "25"})
        self._certify(c["id"])
        url = f"/api/v1/projects/{self.project.id}/receipts"
        bad = self.client.post(url, {"amount": "0",
                                     "received_on": "2026-07-16"},
                               format="json")
        self.assertEqual(bad.status_code, 400)
        r = self.client.post(url, {"amount": "540",
                                   "received_on": "2026-07-16"},
                             format="json")
        self.assertEqual(r.status_code, 201)
        rid = r.data["receipts"][0]["id"]
        d = self.client.delete(f"/api/v1/receipts/{rid}/delete")
        self.assertEqual(d.status_code, 200)
        self.assertEqual(float(d.data["revenue"]["received"]), 0.0)

    def test_site_staff_cannot_record_receipt(self):
        self.client.force_authenticate(self.se)
        r = self.client.post(
            f"/api/v1/projects/{self.project.id}/receipts",
            {"amount": "100", "received_on": "2026-07-16"}, format="json")
        self.assertEqual(r.status_code, 403)

    # ---- P5: IPA + tax-invoice PDFs ---------------------------------------

    def test_certifying_assigns_invoice_no_and_pdfs_render(self):
        c = self._create()
        self._value_pct(c["id"], {"A": "50", "B": "25"})
        self._certify(c["id"])
        payload = self.client.get(
            f"/api/v1/projects/{self.project.id}/claims").data
        cl = next(x for x in payload["claims"] if x["id"] == c["id"])
        self.assertTrue(cl["invoice_no"].startswith("INV-"))
        for tail in ("ipa", "invoice"):
            r = self.client.get(f"/api/v1/claims/{c['id']}/{tail}.pdf")
            self.assertEqual(r.status_code, 200, getattr(r, "data", tail))
            self.assertEqual(r["Content-Type"], "application/pdf")

    def test_invoice_pdf_blocked_before_certification(self):
        c = self._create()
        self._value_pct(c["id"], {"A": "50", "B": "25"})   # DRAFT
        r = self.client.get(f"/api/v1/claims/{c['id']}/invoice.pdf")
        self.assertEqual(r.status_code, 400)

    # ---- Retention fix + amount override (owner 2026-07-27) ---------------

    def test_retention_rate_refreshes_on_draft_when_set_late(self):
        # Reproduces the reported bug: a project with NO retention % is set up,
        # a claim is opened (snapshot = 0), THEN the retention % is entered on
        # the project. A draft claim must pick the rate up on the next recalc.
        self.project.retention_pct = None
        self.project.save(update_fields=["retention_pct"])
        c = self._create()
        self.assertEqual(float(self._detail(c["id"])["claim"]["retention_pct"]),
                         0.0)
        # owner enters the retention % on the project afterwards
        self.project.refresh_from_db()
        self.project.retention_pct = "10"
        self.project.save(update_fields=["retention_pct"])
        # valuing the draft refreshes the snapshot → retention now bites
        r = self._value_pct(c["id"], {"A": "50", "B": "50"})   # k_gross 1500
        w = r["waterfall"]
        self.assertEqual(float(self._detail(c["id"])["claim"]["retention_pct"]),
                         10.0)
        self.assertEqual(float(w["retention_held"]), 150.0)    # 10% of 1500

    def test_certified_claim_keeps_frozen_retention_rate(self):
        # A certified claim must NOT drift if the project rate later changes.
        c = self._create()
        self._value_pct(c["id"], {"A": "50", "B": "50"})
        self._certify(c["id"])
        self.project.refresh_from_db()
        self.project.retention_pct = "25"
        self.project.save(update_fields=["retention_pct"])
        w = self._detail(c["id"])["waterfall"]
        self.assertEqual(float(w["retention_held"]), 150.0)    # still 10%

    def test_retention_held_override_pins_amount_then_clears(self):
        c = self._create()
        self._value_pct(c["id"], {"A": "50", "B": "50"})       # held = 150
        self.client.post(f"/api/v1/claims/{c['id']}/meta",
                         {"retention_held_override": "90"}, format="json")
        w = self._detail(c["id"])["waterfall"]
        self.assertEqual(float(w["retention_held"]), 90.0)
        # net cumulative = work 1500 − advance recovery 600 − retention 90 = 810
        # (60 higher than the 750 the 10% rate would give: 150 − 90)
        self.assertEqual(float(w["net_cumulative"]), 810.0)
        # blank clears it → back to the 10% rate formula (150)
        self.client.post(f"/api/v1/claims/{c['id']}/meta",
                         {"retention_held_override": ""}, format="json")
        w = self._detail(c["id"])["waterfall"]
        self.assertEqual(float(w["retention_held"]), 150.0)

    # ---- BOQ discount line (owner 2026-07-27) -----------------------------

    def test_discount_line_lowers_boq_and_accrues_by_percent(self):
        # rebuild the BOQ with a discount line: A 1000 + B 2000 − 300 = 2700
        r = self.client.post(
            f"/api/v1/projects/{self.project.id}/boq/items",
            {"rows": [
                {"item_code": "A", "description": "Item A", "unit": "no",
                 "qty": "100", "rate_combined": "10"},
                {"item_code": "B", "description": "Item B", "unit": "no",
                 "qty": "100", "rate_combined": "20"},
                {"item_code": "DISC", "description": "Trade discount",
                 "is_discount": True, "rate_supply": "300"}]},
            format="json").data
        self.assertEqual(float(r["total"]), 2700.0)
        disc = next(i for i in r["items"] if i["is_discount"])
        self.assertEqual(float(disc["amount"]), -300.0)
        # claim it: work 50% + discount realised 50% → 1500 − 150 = 1350
        c = self._create()
        w = self._value_pct(
            c["id"], {"A": "50", "B": "50", "DISC": "50"})["waterfall"]
        self.assertEqual(float(w["k1_work_done"]), 1350.0)
        self.assertEqual(float(w["k_gross"]), 1350.0)

    def test_discount_line_is_percent_even_on_measured_claim(self):
        self.project.contract_type = "REMEASUREMENT"
        self.project.save(update_fields=["contract_type"])
        self.client.post(
            f"/api/v1/projects/{self.project.id}/boq/items",
            {"rows": [
                {"item_code": "A", "description": "Item A", "unit": "no",
                 "qty": "100", "rate_combined": "10"},
                {"item_code": "DISC", "description": "Trade discount",
                 "is_discount": True, "rate_supply": "100"}]},
            format="json")
        c = self._create()
        self.assertEqual(c["basis"], "MEASURED")
        d = self._detail(c["id"])
        disc = next(ln for ln in d["lines"] if ln["is_discount"])
        # discount is valued by % even here
        rows = [{"id": ln["id"], "cumulative_qty": "50"}
                for ln in d["lines"] if ln["item_code"] == "A"]
        rows.append({"id": disc["id"], "cumulative_pct": "100"})
        w = self.client.post(f"/api/v1/claims/{c['id']}/items",
                             {"rows": rows}, format="json").data["waterfall"]
        # A: 50 × 10 = 500 ; discount fully realised −100 → 400
        self.assertEqual(float(w["k1_work_done"]), 400.0)

    # ---- 3 dp precision: IPA 3 dp, invoice 2 dp (owner 2026-07-27) --------

    def test_ipa_shows_3dp_and_invoice_2dp(self):
        from django.template.loader import render_to_string

        from core import commercial
        from core.models import ProgressClaim
        # a fractional rate so a third decimal actually appears
        self.client.post(
            f"/api/v1/projects/{self.project.id}/boq/items",
            {"rows": [{"item_code": "A", "description": "Item A", "unit": "no",
                       "qty": "3", "rate_combined": "33.333"}]},
            format="json")
        c = self._create()
        self._value_pct(c["id"], {"A": "100"})     # 3 × 33.333 = 99.999
        self._certify(c["id"])
        cc = ProgressClaim.objects.get(pk=c["id"])
        ipa = render_to_string("pdf/claim_ipa.html",
                               commercial.claim_pdf_context(cc))
        self.assertIn("99.999", ipa)               # IPA carries 3 dp
        inv = render_to_string("pdf/tax_invoice.html",
                               commercial.invoice_pdf_context(cc))
        self.assertNotIn("99.999", inv)            # invoice rounds to 2 dp

    # ---- IPA → IPC relabel + LOA reference (owner 2026-07-27) -------------

    def test_ipa_becomes_ipc_on_certification_with_loa_ref(self):
        from django.template.loader import render_to_string

        from core import commercial
        from core.models import ProgressClaim
        self.project.loa_ref = "LOA/2026/017"
        self.project.save(update_fields=["loa_ref"])
        c = self._create()
        self._value_pct(c["id"], {"A": "50", "B": "25"})
        cc = ProgressClaim.objects.get(pk=c["id"])
        # submitted → prints as the Application (IPA)
        self._status(c["id"], "SUBMITTED")
        cc.refresh_from_db()
        app = render_to_string("pdf/claim_ipa.html",
                               commercial.claim_pdf_context(cc))
        self.assertIn("INTERIM PAYMENT APPLICATION", app)
        self.assertIn("LOA/2026/017", app)
        self.assertNotIn("INTERIM PAYMENT CERTIFICATE", app)
        # certified → the same document is issued as the Certificate (IPC)
        self._status(c["id"], "CERTIFIED")
        cc.refresh_from_db()
        ipc = render_to_string("pdf/claim_ipa.html",
                               commercial.claim_pdf_context(cc))
        self.assertIn("INTERIM PAYMENT CERTIFICATE", ipc)
        self.assertIn("IPC-01", ipc)
        self.assertIn("LOA/2026/017", ipc)
        # the tax invoice cites the IPC ref + LOA ref
        inv = render_to_string("pdf/tax_invoice.html",
                               commercial.invoice_pdf_context(cc))
        self.assertIn("IPC-01", inv)
        self.assertIn("LOA/2026/017", inv)
        self.assertEqual(cc.ipc_ref, "IPC-01")

    def test_amount_in_words(self):
        from decimal import Decimal
        from core.commercial import amount_in_words
        self.assertEqual(amount_in_words(Decimal("540.00")),
                         "US Dollars Five hundred forty and 00/100 only")
        self.assertEqual(
            amount_in_words(Decimal("1234.56")),
            "US Dollars One thousand two hundred thirty-four and 56/100 only")


    def test_rollback_leaves_a_claimed_vo_approved(self):
        from io import StringIO

        from django.core.management import call_command

        from core.models import Variation
        self.client.force_authenticate(self.qs)
        r = self.client.post(
            f"/api/v1/projects/{self.project.id}/variations/create",
            {"title": "Extra", "kind": "ADDITION", "rows": [
                {"item_code": "V1", "description": "X", "unit": "m",
                 "qty": "10", "rate_supply": "10"}]}, format="json")
        vid = r.data["variations"][-1]["id"]
        vo_approve(self, vid)
        c = self._create()                      # interim claim seeds VO lines
        self._value_pct(c["id"], {"A": "50", "B": "50"})
        vo_item = next(i for i in self.client.get(
            f"/api/v1/claims/{c['id']}").data["lines"]
            if i.get("source") == "VO")
        self.client.post(f"/api/v1/claims/{c['id']}/value", {"rows": [
            {"line_id": vo_item["id"], "cumulative_pct": "100"}]},
            format="json")
        self._status(c["id"], "SUBMITTED")
        self._status(c["id"], "CERTIFIED")
        out = StringIO()
        call_command("rollback_vo_employer_approval",
                     project=self.project.code, apply=True, stdout=out)
        self.assertEqual(Variation.objects.get(pk=vid).status, "APPROVED")
        self.assertIn("LEFT APPROVED", out.getvalue())


class VoRollbackGuardTests(TestCase):
    """Placeholder kept empty on purpose — the guard test lives on
    ProgressClaimTests, where the claim fixtures are."""


class UnitClaimTests(TestCase):
    """Progress claims against a unit-based BOQ: one line per summary category —
    priced categories valued by units complete, lump bills by %. The
    conventional claim path must be entirely unaffected."""

    def setUp(self):

        from . import boq_unit_extract as ue
        self.site = Site.objects.create(code="SFR", name="Fushi",
                                        status=Site.Status.ACTIVE)
        self.qs = make_user("uc_qs", User.Role.QS)
        self.director = make_user("uc_dir", User.Role.DIRECTOR)
        # Preliminaries 132,512.18 (lump) + 11 villas × 26,491.41 = 423,917.69
        self.project = Project.objects.create(
            site=self.site, code="SFR-01", title="Villa Refurb",
            contract_value="423917.69", contract_type="LUMP_SUM",
            retention_pct="0", output_gst_pct="8")
        self.boq, msg = ue.commit(self.project, ue.normalise([
            {"name": "Preliminaries", "amount_per_unit": 132512.18,
             "is_lump": True},
            {"name": "Category D Villas", "quantity": 11, "unit": "no",
             "amount_per_unit": 26491.41},
        ]), self.qs)
        self.assertIsNone(msg)
        self.client = APIClient()
        self.client.force_authenticate(self.qs)

    def _create(self):
        r = self.client.post(
            f"/api/v1/projects/{self.project.id}/claims/create", {},
            format="json")
        self.assertEqual(r.status_code, 201, r.data)
        return r.data["claims"][-1]

    def _detail(self, cid):
        return self.client.get(f"/api/v1/claims/{cid}").data

    def _value(self, cid, villa_units=None, prelim_pct=None):
        d = self._detail(cid)
        rows = []
        for ln in d["lines"]:
            if ln.get("is_lump") and prelim_pct is not None:
                rows.append({"id": ln["id"], "cumulative_pct": prelim_pct})
            elif not ln.get("is_lump") and villa_units is not None:
                rows.append({"id": ln["id"], "cumulative_qty": villa_units})
        return self.client.post(f"/api/v1/claims/{cid}/items",
                                {"rows": rows}, format="json").data

    def _certify(self, cid):
        self.client.post(f"/api/v1/claims/{cid}/status",
                         {"status": "SUBMITTED"}, format="json")
        self.client.force_authenticate(self.director)
        self.client.post(f"/api/v1/claims/{cid}/status",
                         {"status": "CERTIFIED"}, format="json")
        self.client.force_authenticate(self.qs)

    def test_unit_claim_defaults_to_measured_and_values_by_category(self):
        from decimal import Decimal
        c = self._create()
        self.assertEqual(c["basis"], "MEASURED")   # unit BOQ default
        self._value(c["id"], villa_units="4", prelim_pct="50")
        d = self._detail(c["id"])
        # The villa category (single per-unit line, no detail) claims as one
        # work line by units done; the lump prelim stays a category line by %.
        villa = next(ln for ln in d["lines"] if ln["source"] == "BOQ")
        prelim = next(ln for ln in d["lines"] if ln.get("is_lump"))
        # 4 of 11 villas × 26,491.41 = 105,965.64
        self.assertEqual(Decimal(str(villa["cumulative_value"])),
                         Decimal("26491.41") * 4)
        self.assertEqual(villa["source"], "BOQ")
        self.assertFalse(villa["is_percent_only"])
        # lump bill claimed by %: 50% of 132,512.18 = 66,256.09
        self.assertEqual(Decimal(str(prelim["cumulative_value"])),
                         Decimal("132512.18") / 2)
        self.assertTrue(prelim["is_percent_only"])
        # k gross = both categories together
        self.assertEqual(
            Decimal(str(d["waterfall"]["k_gross"])),
            (Decimal("26491.41") * 4 + Decimal("132512.18") / 2)
            .quantize(Decimal("0.001")))

    def test_unit_claim_chains_previous_units(self):
        from decimal import Decimal
        c1 = self._create()
        self._value(c1["id"], villa_units="4", prelim_pct="50")
        self._certify(c1["id"])
        c2 = self._create()
        d2 = self._detail(c2["id"])
        villa = next(ln for ln in d2["lines"] if ln["source"] == "BOQ")
        # the prior 4 units carry forward as this line's previous figure
        self.assertEqual(Decimal(str(villa["previous_qty"])), Decimal("4"))
        self.assertEqual(Decimal(str(villa["previous_value"])),
                         Decimal("26491.41") * 4)
        # bump to 7 villas: current = 3 × rate, cumulative = 7 × rate
        self._value(c2["id"], villa_units="7")
        d2 = self._detail(c2["id"])
        villa = next(ln for ln in d2["lines"] if ln["source"] == "BOQ")
        self.assertEqual(Decimal(str(villa["current_value"])),
                         Decimal("26491.41") * 3)
        self.assertEqual(Decimal(str(villa["cumulative_value"])),
                         Decimal("26491.41") * 7)

    def test_conventional_claim_still_percent_by_default(self):
        # A conventional BOQ project on the same code path is unaffected: its
        # claim basis still derives from the contract type (here % complete).
        site2 = Site.objects.create(code="VKR", name="Vakkaru",
                                    status=Site.Status.ACTIVE)
        proj = Project.objects.create(site=site2, code="POOLS17",
                                      title="Pools", contract_value="3000",
                                      contract_type="LUMP_SUM")
        self.client.post(
            f"/api/v1/projects/{proj.id}/boq/items",
            {"rows": [{"item_code": "A", "description": "Item A", "unit": "no",
                       "qty": "100", "rate_combined": "10"}]}, format="json")
        r = self.client.post(f"/api/v1/projects/{proj.id}/claims/create", {},
                             format="json")
        self.assertEqual(r.status_code, 201, r.data)
        c = r.data["claims"][-1]
        self.assertEqual(c["basis"], "PERCENT")
        line = self._detail(c["id"])["lines"][0]
        self.assertEqual(line["source"], "BOQ")
        self.assertIsNone(line.get("previous_qty"))


class BoqCannotBeRewrittenUnderAClaimTests(TestCase):
    """A QS unlocked a claimed-against BOQ and re-saved it (owner 2026-08-15).

    Saving replaces every line, and the claim lines pointed at the old ones —
    so a PAID and a CERTIFIED claim lost all 120 of their valued lines
    silently. Three things now stand in the way: the unlock, the save, and the
    database itself.
    """

    def setUp(self):
        from decimal import Decimal

        from .models import (Boq, BoqItem, Project, ProgressClaim,
                             ProgressClaimItem, Site, User)
        from . import commercial
        self.Decimal, self.commercial = Decimal, commercial
        self.User = User
        self.Boq, self.BoqItem = Boq, BoqItem
        self.Claim, self.ClaimItem = ProgressClaim, ProgressClaimItem
        self.qs = make_user("bq_qs", User.Role.QS)
        site = Site.objects.create(code="BQP", name="Boq Isle",
                                   status=Site.Status.ACTIVE)
        self.project = Project.objects.create(
            site=site, code="BQ1", title="Pools",
            contract_value=Decimal("100"))
        self.boq = Boq.objects.create(project=self.project, created_by=self.qs)
        self.item = BoqItem.objects.create(
            boq=self.boq, sort_order=1, item_code="A", description="Mobilise",
            unit="Item", qty=Decimal("1"), rate_supply=Decimal("100"))
        self.claim = ProgressClaim.objects.create(
            project=self.project, seq=1, ref="IPA-01", status="CERTIFIED",
            basis="PERCENT")
        self.ClaimItem.objects.create(claim=self.claim, source="BOQ",
                                      boq_item=self.item,
                                      cumulative_pct=Decimal("50"))

    def _rows(self):
        return [{"item_code": "A", "description": "Mobilise", "unit": "Item",
                 "qty": "1", "rate": "100"}]

    def test_a_claimed_boq_cannot_be_unlocked(self):
        self.boq.is_locked = True
        self.boq.save(update_fields=["is_locked"])
        _, err = self.commercial.set_boq_lock(self.project, False, self.qs)
        self.assertIsNotNone(err)
        self.assertIn("IPA-01", err)
        self.boq.refresh_from_db()
        self.assertTrue(self.boq.is_locked)

    def test_saving_over_a_claimed_boq_is_refused(self):
        """Even unlocked — the lock is not the only thing holding this up."""
        self.boq.is_locked = False
        self.boq.save(update_fields=["is_locked"])
        _, err = self.commercial.set_boq_items(self.project, self._rows(), self.qs)
        self.assertIsNotNone(err)
        self.assertIn("IPA-01", err)
        self.assertEqual(self.claim.items.count(), 1)   # the valuation stands
        self.assertTrue(self.BoqItem.objects.filter(pk=self.item.pk).exists())

    def test_the_database_refuses_to_cascade_a_claimed_item_away(self):
        """The backstop, for any path that has not thought about claims."""
        from django.db.models import ProtectedError
        with self.assertRaises(ProtectedError):
            self.item.delete()
        self.assertEqual(self.claim.items.count(), 1)

    def test_a_draft_claim_does_not_block_the_unlock(self):
        self.claim.status = "DRAFT"
        self.claim.save(update_fields=["status"])
        self.boq.is_locked = True
        self.boq.save(update_fields=["is_locked"])
        _, err = self.commercial.set_boq_lock(self.project, False, self.qs)
        self.assertIsNone(err)

    def test_an_advance_claim_does_not_hold_the_bill_shut(self):
        """It values no line of the bill, so there is nothing for an edit to
        destroy. A bill locked by hand with only its advance claimed could
        not be reopened to enter missing quantities (SFR CASUAL)."""
        self.claim.items.all().delete()
        self.claim.claim_type = "ADVANCE"
        self.claim.status = "PAID"
        self.claim.save(update_fields=["claim_type", "status"])
        self.boq.is_locked = True
        self.boq.save(update_fields=["is_locked"])
        _, err = self.commercial.set_boq_lock(self.project, False, self.qs)
        self.assertIsNone(err)
        self.boq.refresh_from_db()
        self.assertFalse(self.boq.is_locked)
        rows = [{"id": self.item.id, "item_code": "A",
                 "description": "Mobilise", "unit": "Item", "qty": "3",
                 "rate": "100"}]
        boq, err = self.commercial.set_boq_items(self.project, rows, self.qs)
        self.assertIsNone(err)
        self.assertEqual(self.BoqItem.objects.get(pk=self.item.pk).qty,
                         self.Decimal("3"))
        self.assertEqual(self.claim.__class__.objects.get(
            pk=self.claim.pk).status, "PAID")            # the claim stands

    def test_an_unclaimed_boq_still_saves_normally(self):
        self.claim.items.all().delete()
        self.boq.is_locked = False
        self.boq.save(update_fields=["is_locked"])
        boq, err = self.commercial.set_boq_items(self.project, self._rows(), self.qs)
        self.assertIsNone(err)
        self.assertEqual(self.BoqItem.objects.filter(boq=boq).count(), 1)


class BackChargeCumulativeTests(TestCase):
    """A back charge dropped from a later claim must not reappear as money
    owed.

    NORTH JT IPA-03 carried a back charge of 12,316.17 that IPA-04 did not
    repeat. It fell out of the cumulative, so the invoice's "this claim"
    column — taken as cumulative less previous — handed it back, and the
    printed Net amount to pay disagreed with its own amount in words by
    exactly that figure (owner 2026-08-31).

    The gross value is irrelevant here: what is under test is that the
    deductions subtracted from the cumulative are every one raised to date.
    """

    def setUp(self):
        from .models import ClaimDeduction, ProgressClaim

        self.site = Site.objects.create(code="BCC", name="Back charge site",
                                        status=Site.Status.ACTIVE)
        self.project = Project.objects.create(
            site=self.site, code="BC", title="Back charges", status="ACTIVE")
        Boq.objects.create(project=self.project, currency="USD")
        self.ClaimDeduction = ClaimDeduction
        self.ProgressClaim = ProgressClaim

    def _claim(self, seq, previous=None, deductions=()):
        c = self.ProgressClaim.objects.create(
            project=self.project, seq=seq, ref=f"IPA-{seq:02d}",
            claim_type="INTERIM", basis="PERCENT", gst_pct=Decimal("8"),
            previous=previous, status="CERTIFIED")
        for label, amt in deductions:
            self.ClaimDeduction.objects.create(
                claim=c, label=label, cumulative_amount=Decimal(str(amt)))
        return c

    def test_a_dropped_back_charge_does_not_come_back_as_money_owed(self):
        from .commercial import _q2, claim_valuation

        c3 = self._claim(3, deductions=[("July materials", "12316.17")])
        c4 = self._claim(4, previous=c3,
                         deductions=[("August materials", "11988.03")])
        w3 = claim_valuation(c3)["waterfall"]
        w4 = claim_valuation(c4)["waterfall"]
        # The invoice's "this claim" column is the differenced cumulative; it
        # must equal the claim's own net, which is what the words print.
        self.assertEqual(
            _q2(w4["net_to_pay_cumulative"] - w3["net_to_pay_cumulative"]),
            _q2(w4["net_to_pay"]))

    def test_the_cumulative_carries_every_back_charge_to_date(self):
        from .commercial import _q2, claim_valuation

        c3 = self._claim(3, deductions=[("July materials", "12316.17")])
        c4 = self._claim(4, previous=c3,
                         deductions=[("August materials", "11988.03")])
        w4 = claim_valuation(c4)["waterfall"]
        self.assertEqual(
            _q2(w4["total_cumulative"] - w4["net_to_pay_cumulative"]),
            Decimal("24304.20"))

    def test_a_restated_label_is_not_double_counted(self):
        """The convention is that a claim restates a running label with its
        cumulative figure — that must still count once."""
        from .commercial import _q2, claim_valuation

        c3 = self._claim(3, deductions=[("Materials", "10000")])
        c4 = self._claim(4, previous=c3, deductions=[("Materials", "15000")])
        w4 = claim_valuation(c4)["waterfall"]
        self.assertEqual(
            _q2(w4["total_cumulative"] - w4["net_to_pay_cumulative"]),
            Decimal("15000.00"))


class CarriedBackChargeTests(BackChargeCumulativeTests):
    """An earlier back charge a later claim does not restate is still
    deducted — and has to be on the page. A running machinery charge was
    re-worded on the next claim; the old wording stayed deducted beside the
    new one and nothing listed it, so the waterfall came to more than its
    own lines (owner 2026-12-02)."""

    def _claim(self, seq, previous=None, deductions=(), status="CERTIFIED"):
        c = self.ProgressClaim.objects.create(
            project=self.project, seq=seq, ref=f"IPA-{seq:02d}",
            claim_type="INTERIM", basis="PERCENT", gst_pct=Decimal("8"),
            previous=previous, status=status)
        for i, row in enumerate(deductions):
            label, amt, *flags = row
            self.ClaimDeduction.objects.create(
                claim=c, label=label, cumulative_amount=Decimal(str(amt)),
                before_gst="before" in flags or "withheld" in flags,
                kind="WITHHELD" if "withheld" in flags else "BACK_CHARGE",
                sort_order=i)
        return c

    @staticmethod
    def _n(text):
        """A summary figure back as a number: "-" is nil, (1.00) is less."""
        if text == "-":
            return Decimal("0")
        v = Decimal(text.strip("()").replace(",", ""))
        return -v if text.startswith("(") else v

    def _adds_up(self, rows):
        """Each of the summary's three columns comes to its own totals."""
        for col in ("cumulative", "previous", "present"):
            run = Decimal("0")
            for r in rows:
                if r["label"].startswith("GST @"):
                    run = Decimal("0")       # GST is on the total above it
                    gst = self._n(r[col])
                    continue
                if r["style"] == "total" and r["label"] == "Total amount":
                    self.assertEqual(self._n(r[col]), run, (col, r["label"]))
                    total = run
                elif r["style"] == "total":
                    self.assertEqual(self._n(r[col]), total + gst, col)
                    run = total + gst
                elif r["style"] == "net":
                    self.assertEqual(self._n(r[col]), run, (col, r["label"]))
                else:
                    run += self._n(r[col])

    def test_a_reworded_charge_leaves_the_old_one_listed(self):
        from .commercial import claim_payment_summary, claim_valuation

        c2 = self._claim(2, deductions=[("Hoist hire", "1400", "before")])
        c3 = self._claim(3, previous=c2, status="SUBMITTED", deductions=[
            ("Plant and machinery", "1600", "before")])
        val = claim_valuation(c3)
        self.assertEqual(
            [(d["label"], d["cumulative"], d["present"], d["before_gst"],
              d["from_ref"]) for d in val["carried_deductions"]],
            [("Hoist hire", Decimal("1400"), Decimal("0"), True, "IPA-02")])
        # the new wording is a charge of its own: nothing was taken before
        self.assertEqual(val["deduction_lines"][0]["previous"], Decimal("0"))
        # ...and what is listed is what is deducted
        w = val["waterfall"]
        listed = sum(d["cumulative"] for d in
                     val["deduction_lines"] + val["carried_deductions"])
        self.assertEqual(listed, Decimal("3000"))
        self.assertEqual(
            w["net_cumulative"],
            w["k_gross"] + w["advance_received"] - w["advance_recovered"]
            - listed + w["net_retention"])
        rows = claim_payment_summary(c3, dp=3, for_ipc=True)
        row = next(r for r in rows if "Hoist hire" in r["label"])
        self.assertEqual(
            (row["label"], row["cumulative"], row["previous"], row["present"]),
            ("Less: back charge — Hoist hire (IPA-02)", "(1,400.000)",
             "(1,400.000)", "-"))
        labels = [r["label"] for r in rows]
        self.assertEqual(labels.index(row["label"]), labels.index(
            "Less: back charge — Plant and machinery") + 1)
        self._adds_up(rows)

    def test_restating_the_earlier_name_takes_it_off_the_list(self):
        from .commercial import claim_valuation

        c2 = self._claim(2, deductions=[("Hoist hire", "1400", "before")])
        c3 = self._claim(3, previous=c2, deductions=[
            ("Hoist hire", "1600", "before")])
        val = claim_valuation(c3)
        self.assertEqual(val["carried_deductions"], [])
        self.assertEqual(val["deduction_lines"][0]["present"], Decimal("200"))

    def test_monthly_charges_go_on_one_row_and_the_columns_add_up(self):
        """A project back-charged by the month names a new line on every
        claim; the earlier months are one row, not a row a claim."""
        from .commercial import claim_payment_summary, claim_valuation

        c3 = self._claim(3, deductions=[("Materials — June", "1200")])
        c4 = self._claim(4, previous=c3,
                         deductions=[("Materials — July", "900")])
        c5 = self._claim(5, previous=c4,
                         deductions=[("Materials — August", "700")])
        c6 = self._claim(6, previous=c5, status="DRAFT",
                         deductions=[("Materials — September", "400")])
        self.assertEqual([d["from_ref"] for d in
                          claim_valuation(c6)["carried_deductions"]],
                         ["IPA-03", "IPA-04", "IPA-05"])
        # a certificate names the certificates; an application, the claims
        rows = claim_payment_summary(c5, dp=2)
        row = next(r for r in rows if "earlier claims" in r["label"])
        self.assertEqual(
            (row["label"], row["cumulative"], row["previous"], row["present"]),
            ("Less: back charges on earlier claims (IPC-03 and IPC-04)",
             "(2,100.00)", "(2,100.00)", "-"))
        rows = claim_payment_summary(c6, dp=2)
        self.assertIn("Less: back charges on earlier claims (IPA-03 to "
                      "IPA-05)", [r["label"] for r in rows])
        self._adds_up(rows)
        # this claim still takes only its own month
        self.assertEqual(claim_valuation(c6)["waterfall"]["deductions_present"],
                         Decimal("400"))

    def test_a_charge_left_off_one_claim_and_restated_is_taken_once(self):
        from .commercial import _q2, claim_valuation

        c1 = self._claim(1, deductions=[("Diesel", "100")])
        c2 = self._claim(2, previous=c1)
        c3 = self._claim(3, previous=c2, deductions=[("Diesel", "150")])
        self.assertEqual(claim_valuation(c2)["carried_deductions"][0]
                         ["label"], "Diesel")
        v3 = claim_valuation(c3)
        line = v3["deduction_lines"][0]
        self.assertEqual((line["previous"], line["present"]),
                         (Decimal("100"), Decimal("50")))
        self.assertEqual(v3["waterfall"]["deductions_present"], Decimal("50"))
        self.assertEqual(
            _q2(v3["waterfall"]["net_to_pay_cumulative"]
                - claim_valuation(c2)["waterfall"]["net_to_pay_cumulative"]),
            _q2(v3["waterfall"]["net_to_pay"]))

    def test_a_charge_brought_back_to_nothing_is_finished(self):
        from .commercial import claim_valuation

        c1 = self._claim(1, deductions=[("Snag hold", "500", "withheld")])
        c2 = self._claim(2, previous=c1,
                         deductions=[("Snag hold", "0", "withheld")])
        c3 = self._claim(3, previous=c2)
        self.assertEqual(claim_valuation(c3)["carried_deductions"], [])

    def test_a_sum_withheld_and_then_left_off_is_still_held(self):
        """Taking the line off does not release it: lowering its total does."""
        from .commercial import claim_payment_summary, claim_valuation

        c1 = self._claim(1, deductions=[("Snag hold", "500", "withheld")])
        c2 = self._claim(2, previous=c1)
        val = claim_valuation(c2)
        self.assertEqual([(d["label"], d["kind"])
                          for d in val["carried_deductions"]],
                         [("Snag hold", "WITHHELD")])
        rows = claim_payment_summary(c2, dp=2)
        self.assertIn("Less: amount withheld — Snag hold (IPC-01)",
                      [r["label"] for r in rows])
        self._adds_up(rows)


class ClaimBasisHygieneTests(ProgressClaimTests):
    """A claim reads ONE basis. Figures in the other are leftovers, and they
    used to print: IPA-02 on MXR A,C&F showed "200.00 mt" on a %-claim
    beside amounts computed from 88% (owner 2026-09-03)."""

    def _item_id(self, cid, code):
        return next(ln["id"] for ln in self._detail(cid)["lines"]
                    if ln["item_code"] == code)

    def _post_rows(self, cid, rows):
        return self.client.post(f"/api/v1/claims/{cid}/items",
                                {"rows": rows}, format="json")

    def test_done_is_the_percentage_on_a_percent_claim_even_with_a_stale_qty(self):
        from core import commercial
        from django.template.loader import render_to_string
        from .models import ProgressClaim, ProgressClaimItem
        c = self._create()
        self.assertEqual(c["basis"], "PERCENT")
        self._value_pct(c["id"], {"A": "88"})
        ProgressClaimItem.objects.filter(id=self._item_id(c["id"], "A")).update(
            cumulative_qty="200")
        claim = ProgressClaim.objects.get(pk=c["id"])
        line = next(ln for ln in commercial.claim_valuation(claim)["lines"]
                    if ln["item_code"] == "A")
        self.assertEqual(line["done"], "88.00%")
        self.assertIsNone(line["cumulative_qty"])
        html = render_to_string("pdf/claim_ipa.html",
                                commercial.claim_pdf_context(claim))
        self.assertIn("88.00%", html)
        self.assertNotIn("200.00 no", html)
        self.assertEqual(Decimal(str(line["cumulative_value"])), Decimal("880"))

    def test_writing_a_percentage_clears_the_quantity(self):
        from .models import ProgressClaimItem
        c = self._create()
        iid = self._item_id(c["id"], "A")
        ProgressClaimItem.objects.filter(id=iid).update(cumulative_qty="200")
        self._value_pct(c["id"], {"A": "50"})
        ci = ProgressClaimItem.objects.get(pk=iid)
        self.assertEqual(ci.cumulative_pct, Decimal("50"))
        self.assertIsNone(ci.cumulative_qty)

    def test_the_next_claim_carries_only_the_percentage(self):
        from .models import ProgressClaimItem
        c1 = self._create()
        iid = self._item_id(c1["id"], "A")
        self._value_pct(c1["id"], {"A": "40"})
        ProgressClaimItem.objects.filter(id=iid).update(cumulative_qty="200")
        self._status(c1["id"], "SUBMITTED")
        self._status(c1["id"], "CERTIFIED")
        c2 = self._create()
        ci = ProgressClaimItem.objects.get(claim_id=c2["id"],
                                           boq_item__item_code="A")
        self.assertEqual(ci.cumulative_pct, Decimal("40"))
        self.assertIsNone(ci.cumulative_qty)

    def test_switching_a_draft_to_percent_clears_its_quantities(self):
        from .models import ProgressClaimItem
        c1 = self._create({"basis": "MEASURED"})
        self.assertEqual(c1["basis"], "MEASURED")
        iid = self._item_id(c1["id"], "A")
        self._post_rows(c1["id"], [{"id": iid, "cumulative_qty": "30"}])
        self._status(c1["id"], "SUBMITTED"); self._status(c1["id"], "CERTIFIED")
        c2 = self._create()
        iid2 = self._item_id(c2["id"], "A")
        self.assertEqual(ProgressClaimItem.objects.get(pk=iid2).cumulative_qty,
                         Decimal("30"))
        r = self.client.post(f"/api/v1/claims/{c2['id']}/meta",
                             {"basis": "PERCENT"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertIsNone(ProgressClaimItem.objects.get(pk=iid2).cumulative_qty)

    def test_a_measured_claim_shows_the_quantity_and_clears_a_stale_pct(self):
        from core import commercial
        from .models import ProgressClaim, ProgressClaimItem
        c = self._create({"basis": "MEASURED"})
        iid = self._item_id(c["id"], "A")
        ProgressClaimItem.objects.filter(id=iid).update(cumulative_pct="99")
        self._post_rows(c["id"], [{"id": iid, "cumulative_qty": "50"}])
        self.assertIsNone(ProgressClaimItem.objects.get(pk=iid).cumulative_pct)
        line = next(ln for ln in commercial.claim_valuation(
            ProgressClaim.objects.get(pk=c["id"]))["lines"]
            if ln["item_code"] == "A")
        self.assertEqual(line["done"], "50.00 no")
        self.assertEqual(Decimal(str(line["cumulative_value"])), Decimal("500"))

    def test_the_cleanup_command_dry_runs_then_clears(self):
        from io import StringIO
        from django.core.management import call_command
        from .models import ProgressClaimItem
        c = self._create()
        iid = self._item_id(c["id"], "A")
        self._value_pct(c["id"], {"A": "88"})
        ProgressClaimItem.objects.filter(id=iid).update(cumulative_qty="200")
        self._status(c["id"], "SUBMITTED")
        out = StringIO()
        call_command("clear_stale_claim_qty", project="POOLS17",
                     claim=c["ref"], dry_run=True, stdout=out)
        self.assertIn("1 line(s) carry a leftover quantity", out.getvalue())
        self.assertEqual(ProgressClaimItem.objects.get(pk=iid).cumulative_qty,
                         Decimal("200"))
        call_command("clear_stale_claim_qty", project="POOLS17",
                     claim=c["ref"], stdout=StringIO())
        self.assertIsNone(ProgressClaimItem.objects.get(pk=iid).cumulative_qty)
