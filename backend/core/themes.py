"""The app's seasonal look (owner 2026-12-02).

The same navy band every day of every year is monotonous. Admin picks the
standard theme — a shade of the company's own colour, to be changed from one
year to the next — and may set a seasonal theme between two dates; when the
dates pass, the app is back in the standard one without anyone touching it.

A theme changes four colours of the Projects app's chrome: the band, its
deeper shade, the accent line and the soft fill. It does not reach:
  - documents — a PDF takes the company's colours from the brand layer, and
    a letterhead does not change with the season;
  - the colours that carry meaning — red, amber and green stay what they are;
  - the Finance and Trading apps, which keep their own look, and a sister
    company's instance, which has its own colours and no themes offered.
"""
from datetime import date

from django.utils import timezone

# key: (label, kind, note, {primary, primary_deep, accent, soft})
# `primary` carries white text, so it must stay dark; the test holds every
# theme to that.
THEMES = {
    "classic": ("Classic", "standard", "Navy and sky — the company's own", {
        "primary": "#16527e", "primary_deep": "#0e3a5c",
        "accent": "#29abe2", "soft": "#dff1fa"}),
    "midnight": ("Midnight", "standard", "A deeper navy", {
        "primary": "#123f63", "primary_deep": "#0a2b45",
        "accent": "#3bb4e8", "soft": "#dbeefa"}),
    "azure": ("Azure", "standard", "A brighter blue", {
        "primary": "#1b6398", "primary_deep": "#124a75",
        "accent": "#45c0f0", "soft": "#e0f3fc"}),
    "steel": ("Steel", "standard", "Navy toward grey", {
        "primary": "#2a5573", "primary_deep": "#1b3c54",
        "accent": "#5fb6dc", "soft": "#e2eef5"}),
    "festive": ("Festive", "season", "Maroon and gold", {
        "primary": "#6d1f3a", "primary_deep": "#4f1429",
        "accent": "#d9b65c", "soft": "#f6e9ee"}),
    "evergreen": ("Evergreen", "season", "Deep green and gold", {
        "primary": "#1f5c46", "primary_deep": "#143f30",
        "accent": "#d9b65c", "soft": "#e3f1e6"}),
    "sunset": ("Sunset", "season", "Warm terracotta", {
        "primary": "#8a3f2c", "primary_deep": "#6a2d1e",
        "accent": "#f0a35e", "soft": "#fbeadf"}),
}
DEFAULT = "classic"
# the parameters it is kept in
KEYS = ("app_theme", "app_theme_season", "app_theme_from", "app_theme_to")


def _one(key):
    label, kind, note, colours = THEMES[key]
    return {"key": key, "label": label, "kind": kind, "note": note,
            "colours": dict(colours)}


def catalogue():
    return [_one(k) for k in THEMES]


def _day(value):
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def read(params):
    """The settings as kept, made safe: an unknown theme is the default and
    a season with a date missing or backwards is no season."""
    standard = str(params.get("app_theme") or "")
    if THEMES.get(standard, ("", ""))[1] != "standard":
        standard = DEFAULT
    season = str(params.get("app_theme_season") or "")
    start, end = _day(params.get("app_theme_from")), _day(params.get("app_theme_to"))
    if (THEMES.get(season, ("", ""))[1] != "season" or not start or not end
            or end < start):
        season, start, end = "", None, None
    return {"standard": standard, "season": season, "from": start, "to": end}


def active(params, today=None):
    """The theme in force today: the season's between its dates, else the
    standard one. `until` is the season's last day, where one is running."""
    today = today or timezone.localdate()
    s = read(params)
    if s["season"] and s["from"] <= today <= s["to"]:
        return {**_one(s["season"]), "until": s["to"]}
    return {**_one(s["standard"]), "until": None}


def _params():
    from .models import CompanyParameter
    return {p.key: p.value for p in
            CompanyParameter.objects.filter(key__in=KEYS)}


def settings():
    """What the Company page shows: the choice of themes, what is set, and
    what is in force."""
    params = _params()
    s = read(params)
    return {"themes": catalogue(), "standard": s["standard"],
            "season": s["season"], "from": s["from"], "to": s["to"],
            "active": active(params)}


def save(data, actor):
    """Set the standard theme and the season. Returns an error or None."""
    from . import brand
    from .audit import audit
    from .models import CompanyParameter
    standard = str(data.get("standard") or "")
    if THEMES.get(standard, ("", ""))[1] != "standard":
        return "Pick the standard theme."
    season = str(data.get("season") or "")
    start, end = _day(data.get("from")), _day(data.get("to"))
    if season:
        if THEMES.get(season, ("", ""))[1] != "season":
            return "That is not a seasonal theme."
        if not start or not end:
            return ("Give the seasonal theme its first and last day — it "
                    "comes off by itself after the last.")
        if end < start:
            return "The last day is before the first."
        if (end - start).days > 120:
            return ("A season runs four months at most — for longer, make "
                    "it the standard theme.")
    else:
        start = end = None
    values = {"app_theme": standard, "app_theme_season": season,
              "app_theme_from": start.isoformat() if start else "",
              "app_theme_to": end.isoformat() if end else ""}
    for key, value in values.items():
        CompanyParameter.objects.update_or_create(
            key=key, defaults={"value": value})
    brand.invalidate()
    audit("parameter", 0, "APPEARANCE_SET", actor=actor, detail=values)
    return None
