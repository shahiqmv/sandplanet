"""The app's seasonal look (owner 2026-12-02): a standard theme Admin can
change from year to year, a seasonal one between two dates, and nothing of
either on a document, in another app or on a sister company's instance."""
from datetime import date, timedelta

from django.utils import timezone

from . import brand, themes
from .models import AuditLog, CompanyParameter, User
from .tests import BaseCase, make_user


def _luminance(hex_colour):
    def channel(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_with_white(hex_colour):
    return 1.05 / (_luminance(hex_colour) + 0.05)


class ThemeTests(BaseCase):
    def setUp(self):
        super().setUp()
        brand.invalidate()
        self.addCleanup(brand.invalidate)
        self.admin = make_user("th_admin", User.Role.ADMIN)
        self.client.force_authenticate(self.admin)

    def put(self, **data):
        return self.client.put("/api/v1/appearance", data, format="json")

    def theme(self):
        return self.client.get("/api/v1/brand").data["theme"]

    def test_the_app_opens_in_the_classic_theme(self):
        t = self.theme()
        self.assertEqual((t["key"], t["kind"], t["until"]),
                         ("classic", "standard", None))
        self.assertEqual(t["colours"]["primary"], "#16527e")
        r = self.client.get("/api/v1/appearance")
        self.assertEqual((r.data["standard"], r.data["season"]),
                         ("classic", ""))
        kinds = {x["key"]: x["kind"] for x in r.data["themes"]}
        self.assertEqual(kinds["classic"], "standard")
        self.assertIn("season", kinds.values())

    def test_admin_changes_the_standard_shade(self):
        r = self.put(standard="midnight")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["active"]["key"], "midnight")
        self.assertEqual(self.theme()["colours"],
                         themes.THEMES["midnight"][3])
        self.assertTrue(AuditLog.objects.filter(
            event="APPEARANCE_SET", actor=self.admin).exists())

    def test_a_season_runs_between_its_dates_and_comes_off_by_itself(self):
        today = timezone.localdate()
        r = self.put(standard="classic", season="festive",
                     **{"from": str(today - timedelta(days=2)),
                        "to": str(today + timedelta(days=10))})
        self.assertEqual(r.status_code, 200, r.data)
        t = self.theme()
        self.assertEqual((t["key"], t["kind"], t["until"]),
                         ("festive", "season", today + timedelta(days=10)))
        params = brand.brand()["theme_params"]
        last = today + timedelta(days=10)
        self.assertEqual(themes.active(params, last)["key"], "festive")
        self.assertEqual(themes.active(params, last + timedelta(days=1))["key"],
                         "classic")
        self.assertEqual(
            themes.active(params, today - timedelta(days=3))["key"], "classic")

    def test_a_season_set_for_later_waits_for_its_first_day(self):
        today = timezone.localdate()
        self.put(standard="azure", season="evergreen",
                 **{"from": str(today + timedelta(days=5)),
                    "to": str(today + timedelta(days=20))})
        self.assertEqual(self.theme()["key"], "azure")
        r = self.client.get("/api/v1/appearance")
        self.assertEqual((r.data["season"], r.data["active"]["key"]),
                         ("evergreen", "azure"))

    def test_what_is_refused(self):
        day = date(2027, 1, 10)
        for data, why in (
                ({"standard": "festive"}, "standard theme"),
                ({"standard": "nonsense"}, "standard theme"),
                ({"standard": "classic", "season": "midnight",
                  "from": str(day), "to": str(day)}, "not a seasonal"),
                ({"standard": "classic", "season": "festive"}, "first and last"),
                ({"standard": "classic", "season": "festive",
                  "from": str(day), "to": str(day - timedelta(days=1))},
                 "before the first"),
                ({"standard": "classic", "season": "festive",
                  "from": str(day), "to": str(day + timedelta(days=200))},
                 "four months")):
            with self.subTest(data=data):
                r = self.put(**data)
                self.assertEqual(r.status_code, 400)
                self.assertIn(why, r.data["detail"])
        self.assertFalse(CompanyParameter.objects.filter(
            key__startswith="app_theme").exists())

    def test_only_admin_sets_it(self):
        for role in (User.Role.DIRECTOR, User.Role.FINANCE, User.Role.QS):
            self.client.force_authenticate(make_user(f"th_{role}", role))
            self.assertEqual(self.client.get("/api/v1/appearance").status_code,
                             403)
            self.assertEqual(self.put(standard="midnight").status_code, 403)

    def test_a_document_never_wears_the_season(self):
        today = timezone.localdate()
        self.put(standard="steel", season="festive",
                 **{"from": str(today), "to": str(today)})
        self.assertEqual(self.theme()["key"], "festive")
        # the letterhead's colours are the company's, whatever the app wears
        self.assertEqual(brand.colour("primary"), "#16527E")
        self.assertEqual(self.client.get("/api/v1/brand").data["colours"]
                         ["primary"], "#16527E")

    def test_a_sister_company_is_offered_none(self):
        """It spells out its own features and colours; a shade of another
        company's navy has no place on them."""
        CompanyParameter.objects.create(
            key="features", value={"rental": True, "trading": False})
        CompanyParameter.objects.create(key="brand_primary", value="#0F5E5B")
        brand.invalidate()
        d = self.client.get("/api/v1/brand").data
        self.assertFalse(d["features"]["themes"])
        self.assertIsNone(d["theme"])
        self.assertEqual(self.client.get("/api/v1/appearance").status_code, 404)
        self.assertEqual(self.put(standard="midnight").status_code, 404)

    def test_every_theme_carries_white_text_on_its_band(self):
        """The band and the active menu item are white on `primary`; a
        theme too pale for that is not a theme."""
        for key, (_label, kind, _note, colours) in themes.THEMES.items():
            with self.subTest(theme=key):
                self.assertIn(kind, ("standard", "season"))
                self.assertEqual(set(colours), {"primary", "primary_deep",
                                                "accent", "soft"})
                for token in ("primary", "primary_deep"):
                    self.assertGreaterEqual(
                        contrast_with_white(colours[token]), 4.5, token)
                # the soft fill sits under dark text
                self.assertGreater(_luminance(colours["soft"]), 0.75)
