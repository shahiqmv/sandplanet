"""The app's seasonal look (owner 2026-12-02): a standard theme Admin can
change from year to year, a seasonal one between two dates, and nothing of
either on a document, in another app or on a sister company's instance."""
from datetime import timedelta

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
        self.today = timezone.localdate()

    def put(self, standard="classic", seasons=None, **extra):
        return self.client.put(
            "/api/v1/appearance",
            {"standard": standard, "seasons": seasons or [], **extra},
            format="json")

    def season(self, theme, start, end):
        """A season from `start` to `end` days from today."""
        return {"theme": theme,
                "from": str(self.today + timedelta(days=start)),
                "to": str(self.today + timedelta(days=end))}

    def theme(self):
        return self.client.get("/api/v1/brand").data["theme"]

    def test_the_app_opens_in_the_classic_theme(self):
        t = self.theme()
        self.assertEqual((t["key"], t["kind"], t["until"], t["band"]),
                         ("classic", "standard", None, None))
        self.assertEqual(t["colours"]["primary"], "#16527e")
        r = self.client.get("/api/v1/appearance")
        self.assertEqual((r.data["standard"], r.data["seasons"]),
                         ("classic", []))
        kinds = {x["key"]: x["kind"] for x in r.data["themes"]}
        self.assertEqual(kinds["classic"], "standard")
        # Christmas and New Year, and Ramadan and Eid, are there to pick
        for key in ("festive", "ramadan", "eid"):
            self.assertEqual(kinds[key], "season")

    def test_admin_changes_the_standard_shade(self):
        r = self.put("midnight")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["active"]["key"], "midnight")
        self.assertEqual(self.theme()["colours"],
                         themes.THEMES["midnight"][3])
        self.assertIsNone(self.theme()["band"])
        self.assertTrue(AuditLog.objects.filter(
            event="APPEARANCE_SET", actor=self.admin).exists())

    def test_a_season_runs_between_its_dates_and_comes_off_by_itself(self):
        r = self.put(seasons=[self.season("festive", -2, 10)])
        self.assertEqual(r.status_code, 200, r.data)
        last = self.today + timedelta(days=10)
        t = self.theme()
        self.assertEqual((t["key"], t["kind"], t["until"]),
                         ("festive", "season", last))
        # the season dresses the band; the screens keep the standard theme
        self.assertEqual(t["band"], themes.THEMES["festive"][3])
        self.assertEqual(t["colours"], themes.THEMES["classic"][3])
        params = brand.brand()["theme_params"]
        self.assertEqual(themes.active(params, last)["key"], "festive")
        self.assertEqual(themes.active(params, last + timedelta(days=1))["key"],
                         "classic")
        self.assertEqual(
            themes.active(params, self.today - timedelta(days=3))["key"],
            "classic")

    def test_the_year_is_set_ahead_season_by_season(self):
        """Christmas now and Ramadan and Eid to come, each with its own
        dates; between them the app is in its standard theme."""
        r = self.put("azure", [self.season("ramadan", 60, 89),
                               self.season("festive", 0, 30),
                               self.season("eid", 90, 96)])
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual([x["theme"] for x in r.data["seasons"]],
                         ["festive", "ramadan", "eid"])      # in date order
        params = brand.brand()["theme_params"]

        def on(days):
            return themes.active(params, self.today + timedelta(days=days))

        self.assertEqual([on(d)["key"] for d in (0, 30, 31, 59, 60, 89, 90,
                                                 96, 97)],
                         ["festive", "festive", "azure", "azure", "ramadan",
                          "ramadan", "eid", "eid", "azure"])
        self.assertEqual(on(70)["colours"], themes.THEMES["azure"][3])
        self.assertEqual(on(70)["band"], themes.THEMES["ramadan"][3])

    def test_a_season_set_for_later_waits_for_its_first_day(self):
        self.put("azure", [self.season("eid", 5, 20)])
        self.assertEqual(self.theme()["key"], "azure")
        self.assertIsNone(self.theme()["band"])
        r = self.client.get("/api/v1/appearance")
        self.assertEqual(([x["theme"] for x in r.data["seasons"]],
                          r.data["active"]["key"]), (["eid"], "azure"))

    def test_a_season_saved_before_the_calendar_keeps_running(self):
        """The first version kept one season in three parameters; one set
        that way is still read, and the old screen's save still works."""
        for key, value in (("app_theme_season", "festive"),
                           ("app_theme_from", str(self.today)),
                           ("app_theme_to", str(self.today + timedelta(days=9)))):
            CompanyParameter.objects.create(key=key, value=value)
        brand.invalidate()
        self.assertEqual(self.theme()["key"], "festive")
        r = self.client.get("/api/v1/appearance")
        self.assertEqual([x["theme"] for x in r.data["seasons"]], ["festive"])
        # a window still open on the old screen sends one season
        r = self.client.put("/api/v1/appearance", {
            "standard": "classic", "season": "ramadan",
            "from": str(self.today), "to": str(self.today)}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.theme()["key"], "ramadan")
        self.assertEqual(CompanyParameter.objects.get(
            key="app_theme_season").value, "")

    def test_what_is_refused(self):
        for seasons, why in (
                ([{"theme": "midnight", "from": "2027-01-10",
                   "to": "2027-01-12"}], "not a seasonal"),
                ([{"theme": "festive"}], "first and last"),
                ([{"theme": "festive", "from": "2027-01-10",
                   "to": "2027-01-09"}], "before the first"),
                ([{"theme": "festive", "from": "2027-01-10",
                   "to": "2027-07-30"}], "four months"),
                ([{"theme": "festive", "from": "2027-01-01",
                   "to": "2027-01-20"},
                  {"theme": "ramadan", "from": "2027-01-20",
                   "to": "2027-02-20"}], "overlap")):
            with self.subTest(seasons=seasons):
                r = self.put(seasons=seasons)
                self.assertEqual(r.status_code, 400)
                self.assertIn(why, r.data["detail"])
        for standard in ("festive", "nonsense"):
            r = self.put(standard)
            self.assertEqual(r.status_code, 400)
            self.assertIn("standard theme", r.data["detail"])
        self.assertFalse(CompanyParameter.objects.filter(
            key__startswith="app_theme").exists())

    def test_only_admin_sets_it(self):
        for role in (User.Role.DIRECTOR, User.Role.FINANCE, User.Role.QS):
            self.client.force_authenticate(make_user(f"th_{role}", role))
            self.assertEqual(self.client.get("/api/v1/appearance").status_code,
                             403)
            self.assertEqual(self.put("midnight").status_code, 403)

    def test_a_document_never_wears_the_season(self):
        self.put("steel", [self.season("festive", 0, 0)])
        self.assertEqual(self.theme()["key"], "festive")
        # the letterhead's colours are the company's, whatever the app wears
        self.assertEqual(brand.colour("primary"), "#16527E")
        self.assertEqual(self.client.get("/api/v1/brand").data["colours"]
                         ["primary"], "#16527E")

    def test_a_season_sits_over_whichever_standard_theme_is_set(self):
        self.put("steel", [self.season("eid", 0, 0)])
        t = self.theme()
        self.assertEqual((t["key"], t["standard"]), ("eid", "steel"))
        self.assertEqual(t["colours"], themes.THEMES["steel"][3])
        self.assertEqual(t["band"]["primary"],
                         themes.THEMES["eid"][3]["primary"])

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
        self.assertEqual(self.put("midnight").status_code, 404)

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

    def test_every_seasons_band_is_drawn_and_carries_white_text(self):
        """A season's band is a sweep of tones laid out in the stylesheet;
        each tone under the white menu must hold it."""
        import re
        from pathlib import Path

        from django.conf import settings
        css = (Path(settings.BASE_DIR).parent / "frontend" / "src"
               / "index.css").read_text()
        for key, (_label, kind, _note, _c) in themes.THEMES.items():
            if kind != "season":
                continue
            with self.subTest(season=key):
                m = re.search(r'html\[data-theme="%s"\] \.topbar,\s*'
                              r'\.theme-band\[data-band="%s"\] \{(.*?)\n\}'
                              % (key, key), css, re.S)
                self.assertIsNotNone(m, "no band drawn for this season")
                # the tones under the menu — not the ribbon beneath them
                under = re.search(r"background:(.*?);", m.group(1), re.S)
                tones = re.findall(r"#[0-9a-fA-F]{6}", under.group(1))
                self.assertGreaterEqual(len(tones), 2)
                for tone in tones:
                    self.assertGreaterEqual(contrast_with_white(tone), 4.5,
                                            tone)
