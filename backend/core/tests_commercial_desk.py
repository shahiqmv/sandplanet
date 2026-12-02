"""The Commercial desk (owner 2026-12-02): every project's commercial
position and every claim, for the QS team's own home."""
from datetime import date
from decimal import Decimal

from .models import Project, Site, SitePmHistory, User
from .tests import make_user
from .tests_commercial import ProgressClaimTests

D = Decimal


class CommercialDeskTests(ProgressClaimTests):
    def setUp(self):
        super().setUp()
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
