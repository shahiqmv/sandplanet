"""The Commercial desk (owner 2026-12-02): every project's commercial
position and every claim, for the QS team's own home."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase

from .models import (ClaimDeduction, ProgressClaim, Project, Site,
                     SitePmHistory, Tender, TenderQuery, User, Variation)
from .tests import make_user
from . import tests_commercial as claims
from .tests_commercial import vo_approve, vo_send

D = Decimal


class DeskBase(TestCase):
    """A project with a bill to claim on, and the claim helpers — borrowed
    from the claim tests, not inherited: inheriting would run every one of
    their tests again here."""

    _base_setUp = claims.ProgressClaimTests.setUp
    _create = claims.ProgressClaimTests._create
    _detail = claims.ProgressClaimTests._detail
    _value_pct = claims.ProgressClaimTests._value_pct
    _status = claims.ProgressClaimTests._status

    def setUp(self):
        self._base_setUp()
        # a second job at another resort, with nothing claimed yet
        self.other_site = Site.objects.create(
            code="HDR", name="Hideaway", status=Site.Status.ACTIVE)
        self.other = Project.objects.create(
            site=self.other_site, code="JETTY", title="Arrival jetty",
            contract_value="5000")

    def desk(self, user=None, scope=None):
        self.client.force_authenticate(user or self.qs)
        r = self.client.get("/api/v1/commercial/overview",
                            {"scope": scope} if scope else {})
        self.client.force_authenticate(self.qs)
        return r

    def certified_claim(self, pct):
        c = self._create()
        self._value_pct(c["id"], {"A": pct, "B": pct})
        self._status(c["id"], "SUBMITTED")
        self._status(c["id"], "CERTIFIED")
        return c



class CommercialDeskTests(DeskBase):
    def test_who_may_open_it(self):
        for name, role, ok in (("d_sa", User.Role.SITE_ADMIN, False),
                               ("d_fin", User.Role.FINANCE, False),
                               ("d_pur", User.Role.HO_PURCHASING, False),
                               ("d_sig", User.Role.SIGNATORY, True),
                               ("d_dir", User.Role.DIRECTOR, True)):
            with self.subTest(role=role):
                r = self.desk(make_user(name, role))
                self.assertEqual(r.status_code, 200 if ok else 403)
        # the accountant is a Finance user with the access added
        acct = make_user("d_acct", User.Role.FINANCE)
        acct.extra_roles = ["ACCOUNTANT"]
        acct.save()
        self.assertEqual(self.desk(acct).status_code, 200)

    def test_every_project_and_every_claim(self):
        self.certified_claim("50")
        draft = self._create()
        d = self.desk().data
        self.assertEqual({p["code"] for p in d["projects"]},
                         {"POOLS17", "JETTY"})
        self.assertEqual([(c["project_code"], c["ref"], c["status"])
                          for c in d["claims"]],
                         [("POOLS17", "IPA-01", "CERTIFIED"),
                          ("POOLS17", "IPA-02", "DRAFT")])
        self.assertEqual(d["counts"], {"CERTIFIED": 1, "DRAFT": 1})
        row = next(p for p in d["projects"] if p["code"] == "POOLS17")
        self.assertEqual(row["open"], {"DRAFT": 1, "CERTIFIED": 1})
        self.assertEqual((row["last_claim"]["id"], row["last_claim"]["ref"]),
                         (draft["id"], "IPA-02"))
        empty = next(p for p in d["projects"] if p["code"] == "JETTY")
        self.assertEqual((empty["claims"], empty["last_claim"], empty["open"],
                          empty["has_boq"]), (0, None, {}, False))

    def test_the_figures_are_the_projects_own(self):
        """Nothing is worked out a second way: a row and a claim read what
        the project's Claims tab reads."""
        self.certified_claim("50")
        tab = self.client.get(
            f"/api/v1/projects/{self.project.id}/claims").data
        d = self.desk().data
        row = next(p for p in d["projects"] if p["code"] == "POOLS17")
        for mine, theirs in (("contract_revised", "contract_revised"),
                             ("certified", "certified_revenue"),
                             ("billed", "billed"), ("received", "received"),
                             ("outstanding", "outstanding")):
            self.assertEqual(D(str(row[mine])), D(str(tab["revenue"][theirs])))
        self.assertGreater(D(str(row["outstanding"])), 0)
        claim = d["claims"][0]
        for k in ("net_due", "gst", "total"):
            self.assertEqual(D(str(claim[k])), D(str(tab["claims"][0][k])))

    def test_a_pm_reads_their_own_sites(self):
        pm = make_user("d_pm", User.Role.PM, site=self.other_site)
        SitePmHistory.objects.create(site=self.other_site, pm_user=pm,
                                     from_date=date.today())
        self.certified_claim("50")
        d = self.desk(pm).data
        self.assertEqual([p["code"] for p in d["projects"]], ["JETTY"])
        self.assertEqual(d["claims"], [])

    def test_my_projects_and_the_switch_to_all(self):
        self.certified_claim("50")
        # nobody's yet: there is nothing to switch between
        d = self.desk(scope="mine").data
        self.assertEqual((d["scope"], d["can_scope"], len(d["projects"])),
                         ("all", False, 2))
        self.other.qs = self.qs
        self.other.save(update_fields=["qs"])
        d = self.desk(scope="mine").data
        self.assertEqual((d["scope"], d["can_scope"], d["mine"]),
                         ("mine", True, 1))
        self.assertEqual([p["code"] for p in d["projects"]], ["JETTY"])
        self.assertEqual(d["claims"], [])
        d = self.desk().data
        self.assertEqual((d["scope"], len(d["projects"]), len(d["claims"])),
                         ("all", 2, 1))
        self.assertEqual({p["code"]: p["is_mine"] for p in d["projects"]},
                         {"JETTY": True, "POOLS17": False})
        # another QS has none of their own and reads them all
        d = self.desk(make_user("d_qs2", User.Role.QS), scope="mine").data
        self.assertEqual((d["scope"], d["can_scope"]), ("all", False))


class NeedsAttentionTests(DeskBase):
    """What is waiting on someone, and every variation in one list."""

    def notes(self, user=None, scope=None, group=None):
        d = self.desk(user, scope).data
        return [a for a in d["attention"] if not group or a["group"] == group]

    def variation(self, title="Extra coping"):
        r = self.client.post(
            f"/api/v1/projects/{self.project.id}/variations/create",
            {"title": title, "kind": "ADDITION", "rows": [
                {"item_code": "V1", "description": "Coping stone",
                 "unit": "m", "qty": "40", "rate_supply": "25",
                 "rate_install": "10"}]}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        return r.data["variations"][-1]

    def tender(self, due, **extra):
        r = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Lagoon Resorts",
            "title": "Spa refit", "due_date": due.isoformat(), **extra},
            format="json")
        self.assertEqual(r.status_code, 201, r.data)
        return Tender.objects.get(pk=r.data["id"])

    def test_a_claim_is_listed_for_what_it_waits_on(self):
        c = self._create()
        self._value_pct(c["id"], {"A": "50", "B": "50"})
        got = self.notes(group="claims")
        self.assertEqual([(a["what"], a["text"], a["open"]) for a in got], [
            ("IPA-01", "in draft — to finish and submit",
             {"type": "claim", "project_id": self.project.id,
              "claim_id": c["id"]})])
        self._status(c["id"], "SUBMITTED")
        self.assertEqual([a["text"] for a in self.notes(group="claims")],
                         ["with the Director for clearance"])
        # certified today, no credit period: due today, not yet late
        self._status(c["id"], "CERTIFIED")
        self.assertEqual(self.notes(group="claims"), [])

    def test_a_certified_claim_past_its_due_date(self):
        from django.utils import timezone
        c = self._create()
        self._value_pct(c["id"], {"A": "50", "B": "50"})
        self._status(c["id"], "SUBMITTED")
        self._status(c["id"], "CERTIFIED")
        self.project.client_credit_days = 30
        self.project.save(update_fields=["client_credit_days"])
        ProgressClaim.objects.filter(pk=c["id"]).update(
            certified_at=timezone.now() - timedelta(days=41))
        (a,) = self.notes(group="claims")
        self.assertEqual((a["what"], a["text"], a["days"], a["tone"]),
                         ("IPC-01", "certified and past its due date, not "
                          "paid", 11, "alert"))
        ProgressClaim.objects.filter(pk=c["id"]).update(status="PAID")
        self.assertEqual(self.notes(group="claims"), [])

    def test_an_earlier_back_charge_left_off_a_draft_claim_leads(self):
        """Taken off the certified work on the last claim and missing from
        this one: still deducted, and worth a look before it goes out. A
        charge after GST, raised claim by claim, is the normal case."""
        c1 = self._create()
        self._value_pct(c1["id"], {"A": "50", "B": "50"})
        self.client.post(f"/api/v1/claims/{c1['id']}/deductions", {"rows": [
            {"label": "Hoist hire", "cumulative_amount": "140",
             "before_gst": True},
            {"label": "Materials — June", "cumulative_amount": "90"}]},
            format="json")
        self._status(c1["id"], "SUBMITTED")
        self._status(c1["id"], "CERTIFIED")
        c2 = self._create()
        ClaimDeduction.objects.filter(claim_id=c2["id"]).delete()
        got = self.notes(group="claims")
        self.assertEqual(got[0]["what"], "IPA-02")
        self.assertEqual(
            got[0]["text"],
            "earlier back charge not on this claim's list — Hoist hire")
        self.assertEqual(D(str(got[0]["amount"])), D("140"))
        self.assertEqual([a["text"] for a in got[1:]],
                         ["in draft — to finish and submit"])

    def test_every_variation_and_where_it_stands(self):
        v = self.variation()
        d = self.desk().data
        self.assertEqual(
            [(x["project_code"], x["ref"], x["status"], float(x["amount"]))
             for x in d["variations"]], [("POOLS17", "VO-01", "DRAFT", 1400.0)])
        vo_send(self, v["id"])
        Variation.objects.filter(pk=v["id"]).update(
            sent_at=date.today() - timedelta(days=9))
        d = self.desk().data
        self.assertEqual(d["variation_counts"], {"SUBMITTED": 1})
        self.assertEqual(d["variations"][0]["waiting_days"], 9)
        (a,) = [x for x in d["attention"] if x["group"] == "variations"]
        self.assertEqual((a["what"], a["text"], a["days"], a["open"]),
                         ("VO-01", "with the Employer", 9,
                          {"type": "project", "project_id": self.project.id,
                           "tab": "variations"}))
        vo_approve(self, v["id"])
        d = self.desk().data
        self.assertEqual(d["variations"][0]["status"], "APPROVED")
        self.assertEqual([x for x in d["attention"]
                          if x["group"] == "variations"], [])

    def test_a_variation_waiting_on_the_director_or_to_be_sent(self):
        v = self.variation()
        self.client.post(f"/api/v1/variations/{v['id']}/status",
                         {"status": "PD_PENDING"}, format="json")
        self.assertEqual([a["text"] for a in self.notes(group="variations")],
                         ["with the Director for approval"])
        self.client.force_authenticate(self.director)
        self.client.post(f"/api/v1/variations/{v['id']}/status",
                         {"status": "PD_APPROVED"}, format="json")
        self.assertEqual([a["text"] for a in self.notes(group="variations")],
                         ["approved internally — not yet sent to the "
                          "Employer"])

    def test_a_tender_close_to_its_due_date_or_past_it(self):
        today = date.today()
        late = self.tender(today - timedelta(days=3))
        soon = self.tender(today + timedelta(days=5))
        self.tender(today + timedelta(days=40))            # not yet
        got = self.notes(group="tenders")
        self.assertEqual(
            [(a["what"], a["text"], a["days"], a["open"]) for a in got],
            [(late.document.ref, "past its due date and not yet sent", 3,
              {"type": "tender", "tender_id": late.id}),
             (soon.document.ref, "due in 5 days", None,
              {"type": "tender", "tender_id": soon.id})])
        # the whole list leads with what can lose a tender
        self.assertEqual(self.notes()[0]["what"], late.document.ref)

    def test_a_query_sheet_the_client_has_not_finished_answering(self):
        from django.utils import timezone
        t = self.tender(date.today() + timedelta(days=60))
        act = lambda a, d=None: self.client.post(       # noqa: E731
            f"/api/v1/tenders/{t.id}/{a}", d or {}, format="json")
        qid = act("query", {"subject": "Piling"}).data["queries"][0]["id"]
        for text in ("Is the crane ours?", "Who pays the ferry?"):
            act("query-question", {"query_id": qid, "question": text})
        self.assertEqual(self.notes(group="tenders"), [])   # not sent yet
        self.assertEqual(act("query-issue", {"query_id": qid}).status_code,
                         200)
        TenderQuery.objects.filter(pk=qid).update(
            issued_at=timezone.now() - timedelta(days=6))
        (a,) = self.notes(group="tenders")
        self.assertEqual((a["what"], a["text"], a["days"]),
                         (f"{t.document.ref}-TQ01",
                          "2 of 2 questions unanswered", 6))

    def test_my_projects_keeps_to_my_tenders_too(self):
        other_qs = make_user("d_qs3", User.Role.QS)
        t = self.tender(date.today() + timedelta(days=2))
        self.other.qs = self.qs
        self.other.save(update_fields=["qs"])
        self.assertEqual(self.notes(scope="mine", group="tenders"), [])
        t.assigned_to = self.qs
        t.save(update_fields=["assigned_to"])
        self.assertEqual(len(self.notes(scope="mine", group="tenders")), 1)
        # someone with nothing of their own reads everything
        self.assertEqual(len(self.notes(other_qs, "mine", "tenders")), 1)


class DeadlineTests(DeskBase):
    """The dates the commercial side works to, each read from the record
    that already holds it."""

    def dates(self, kind=None, user=None, scope=None):
        d = self.desk(user, scope).data["deadlines"]
        return [x for x in d if not kind or x["kind"] == kind]

    def claim_to(self, upto, pct="50"):
        """A claim certified for work up to a day."""
        c = self._create()
        self.client.post(f"/api/v1/claims/{c['id']}/meta",
                         {"work_done_upto": upto.isoformat()}, format="json")
        self._value_pct(c["id"], {"A": pct, "B": pct})
        self._status(c["id"], "SUBMITTED")
        self._status(c["id"], "CERTIFIED")
        return c

    def test_a_certified_claim_falls_due_on_the_clients_credit_period(self):
        from django.utils import timezone
        today = timezone.localdate()
        self.project.client_credit_days = 30
        self.project.save(update_fields=["client_credit_days"])
        c = self.claim_to(today - timedelta(days=12))
        ProgressClaim.objects.filter(pk=c["id"]).update(
            certified_at=timezone.now() - timedelta(days=10))
        (d,) = self.dates("payment")
        self.assertEqual(
            (d["what"], d["on"], d["left"], d["open"]),
            ("IPC-01", today + timedelta(days=20), 20,
             {"type": "claim", "project_id": self.project.id,
              "claim_id": c["id"]}))
        self.assertGreater(D(str(d["amount"])), 0)
        ProgressClaim.objects.filter(pk=c["id"]).update(status="PAID")
        self.assertEqual(self.dates("payment"), [])

    def test_the_next_claim_is_a_month_on_from_the_last(self):
        self.assertEqual(self.dates("claim"), [])           # nothing claimed
        self.claim_to(date(2026, 1, 31))
        (d,) = self.dates("claim")
        self.assertEqual((d["what"], d["on"], d["text"], d["open"]),
                         ("Next claim", date(2026, 2, 28),
                          "the last ran to 31 Jan 2026",
                          {"type": "project", "project_id": self.project.id,
                           "tab": "claims"}))
        # once it is being written it is no longer a date to remember
        self._create()
        self.assertEqual(self.dates("claim"), [])

    def test_an_advance_alone_sets_no_claim_cycle(self):
        a = self._create({"claim_type": "ADVANCE"})
        self._status(a["id"], "SUBMITTED")
        self._status(a["id"], "CERTIFIED")
        self.assertEqual(self.dates("claim"), [])

    def test_the_date_for_completion_and_an_extension_of_it(self):
        from . import contract
        self.project.planned_completion = date(2027, 3, 31)
        self.project.liquidated_damages = "0.5% a week"
        self.project.save()
        (d,) = self.dates("completion")
        self.assertEqual((d["on"], d["text"]),
                         (date(2027, 3, 31),
                          "date for completion — damages: 0.5% a week"))
        event, err = contract.log_delay(project=self.project, user=self.qs, data={
            "title": "Barge held by weather", "cause": "WEATHER",
            "started_on": "2026-10-01", "responsibility": "NEUTRAL"})
        self.assertIsNone(err)
        eot, err = contract.create_eot(project=self.project, user=self.qs,
                                       data={"delay_event_ids": [event.id]})
        self.assertIsNone(err)
        eot.revised_completion = date(2027, 4, 20)
        eot.save(update_fields=["revised_completion"])
        (d,) = self.dates("completion")
        self.assertEqual(d["on"], date(2027, 4, 20))
        self.assertIn("as extended", d["text"])
        self.project.actual_completion = date(2027, 4, 2)
        self.project.save()
        self.assertEqual(self.dates("completion"), [])

    def test_defects_liability_and_the_retention_held_against_it(self):
        from django.utils import timezone
        from .models import HandoverDossier
        today = timezone.localdate()
        self.project.defects_liability_months = 12
        self.project.save()
        dossier = HandoverDossier.objects.create(
            project=self.project, created_by=self.qs,
            taking_over_on=date(today.year, today.month, 1))
        (d,) = self.dates("dlp")
        self.assertEqual((d["what"], d["on"], d["amount"]),
                         ("Defects liability ends",
                          date(today.year + 1, today.month, 1), None))
        self.assertEqual(d["open"]["tab"], "handover")
        # over, and nothing held: finished
        dossier.taking_over_on = date(today.year - 2, 1, 15)
        dossier.save()
        self.assertEqual(self.dates("dlp"), [])
        # over, with retention still held: money to ask for
        self.claim_to(today - timedelta(days=40))
        (d,) = self.dates("dlp")
        self.assertEqual(d["text"], "retention still held")
        self.assertEqual(D(str(d["amount"])), D("150"))     # 10% of 1,500
        self.assertLess(d["left"], 0)

    def test_a_unit_handed_over_runs_its_own_period(self):
        from django.utils import timezone
        from .models import ProjectUnit, UnitHandover
        today = timezone.localdate()
        self.project.defects_liability_months = 6
        self.project.save()
        unit = ProjectUnit.objects.create(project=self.project, ref="D-04")
        UnitHandover.objects.create(
            unit=unit, offered_on=today, offered_by=self.qs,
            handed_over_on=date(today.year, today.month, 1))
        (d,) = self.dates("dlp")
        self.assertEqual(d["what"], "Defects liability ends — D-04")
        self.assertEqual(d["open"]["tab"], "units")
        self.assertGreater(d["left"], 150)

    def test_a_cover_about_to_expire(self):
        from django.utils import timezone
        from .models import ProjectBond
        today = timezone.localdate()
        ProjectBond.objects.create(
            project=self.project, kind="PB", status="ISSUED",
            created_by=self.qs,
            insurer="Atoll Insurance", insured_value="300",
            currency="USD", expiry_date=today + timedelta(days=25))
        ProjectBond.objects.create(
            project=self.project, kind="CAR", status="CANCELLED",
            created_by=self.qs,
            expiry_date=today + timedelta(days=5))
        (d,) = self.dates("cover")
        self.assertEqual((d["what"], d["text"], d["left"], d["open"]["tab"]),
                         ("Performance Bond expires", "Atoll Insurance", 25,
                          "bonds"))

    def test_a_delay_at_the_employers_risk_with_no_notice_served(self):
        from . import contract
        data = {"title": "Access to villa 9 not given", "cause": "ACCESS",
                "started_on": "2026-11-10", "responsibility": "EMPLOYER"}
        event, err = contract.log_delay(project=self.project, user=self.qs,
                                        data=data)
        self.assertIsNone(err)
        self.assertEqual(self.dates("notice"), [])    # no clock on the contract
        self.project.notice_period_days = 28
        self.project.save()
        (d,) = self.dates("notice")
        self.assertEqual((d["on"], d["text"], d["open"]),
                         (date(2026, 12, 8), "Access to villa 9 not given",
                          {"type": "page", "page": "contract"}))
        self.assertIn(event.document.ref, d["what"])
        # our own delay carries no notice to serve
        event.responsibility = "CONTRACTOR"
        event.save()
        self.assertEqual(self.dates("notice"), [])

    def test_a_tender_being_priced_has_its_due_date(self):
        due = date.today() + timedelta(days=40)
        r = self.client.post("/api/v1/tenders", {
            "site_id": self.site.id, "client_name": "Lagoon Resorts",
            "title": "Spa refit", "due_date": due.isoformat()}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        (d,) = self.dates("tender")
        self.assertEqual((d["on"], d["left"], d["text"], d["open"]),
                         (due, 40, "submission due — Spa refit",
                          {"type": "tender", "tender_id": r.data["id"]}))
        # in date order with everything else
        self.project.planned_completion = date.today() + timedelta(days=5)
        self.project.save()
        self.assertEqual([x["kind"] for x in self.dates()],
                         ["completion", "tender"])
