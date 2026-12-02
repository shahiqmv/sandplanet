"""The app's seasonal look (owner 2026-12-02).

The same navy band every day of every year is monotonous. Admin picks the
standard theme — a shade of the company's own colour, to be changed from one
year to the next — and may set a seasonal theme between two dates; when the
dates pass, the app is back in the standard one without anyone touching it.

The standard theme sets four colours of the Projects app: the band, its
deeper shade, the accent and the soft fill — and with them the buttons,
headings and highlights of every screen. A seasonal theme dresses the top
band alone, over whichever standard theme is set: tried across the whole
screen, a maroon season turned every button, heading and stamp maroon,
which read heavy and sat beside the red that means overdue (owner
2026-12-02). Neither reaches:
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
    # For a season the four colours are the band's: its two main tones,
    # and the pale accent the tagline and the active tab are written in.
    # The sweep, the pattern and the ribbon under the band are drawn in
    # index.css.
    #
    # Christmas and New Year (owner 2026-12-02): a bright red, not a
    # maroon, with green and white in it.
    "festive": ("Christmas and New Year", "season",
                "Bright red, snow, a green and white ribbon", {
        "primary": "#c8102e", "primary_deep": "#a00d25",
        "accent": "#ffe6b0", "soft": "#fdecee"}),
    "holly": ("Christmas — red and green", "season",
              "Red fading into green, with snow", {
        "primary": "#c8102e", "primary_deep": "#12693a",
        "accent": "#fff1d0", "soft": "#fdecee"}),
    # Ramadan and Eid (owner 2026-12-02): "an Islamic one".
    "ramadan": ("Ramadan", "season", "Night blue with gold stars", {
        "primary": "#2a1f6b", "primary_deep": "#151038",
        "accent": "#e8c97a", "soft": "#eeeafc"}),
    "eid": ("Eid", "season", "Emerald with a gold lattice", {
        "primary": "#0f7a50", "primary_deep": "#0a5236",
        "accent": "#e8c97a", "soft": "#e3f3ea"}),
    "sunset": ("Sunset", "season", "Warm terracotta", {
        "primary": "#8a3f2c", "primary_deep": "#6a2d1e",
        "accent": "#f0a35e", "soft": "#fbeadf"}),
}
DEFAULT = "classic"
# The parameters it is kept in. `app_theme_seasons` is the calendar: a list
# of {theme, from, to}. The three single-season keys are how it was first
# kept (one season at a time) and are still read, so a season set that way
# keeps running.
KEYS = ("app_theme", "app_theme_seasons", "app_theme_season",
        "app_theme_from", "app_theme_to")
MAX_DAYS = 120
MAX_SEASONS = 12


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


def _is(key, kind):
    return THEMES.get(str(key or ""), ("", ""))[1] == kind


def read(params):
    """The settings as kept, made safe: an unknown standard theme is the
    default, and a season with an unknown theme or a date missing or
    backwards is left out."""
    standard = str(params.get("app_theme") or "")
    if not _is(standard, "standard"):
        standard = DEFAULT
    raw = params.get("app_theme_seasons")
    rows = list(raw) if isinstance(raw, list) else []
    if not rows and params.get("app_theme_season"):
        rows = [{"theme": params.get("app_theme_season"),
                 "from": params.get("app_theme_from"),
                 "to": params.get("app_theme_to")}]
    seasons = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        start, end = _day(r.get("from")), _day(r.get("to"))
        if _is(r.get("theme"), "season") and start and end and end >= start:
            seasons.append({"theme": str(r["theme"]), "from": start,
                            "to": end})
    seasons.sort(key=lambda x: x["from"])
    return {"standard": standard, "seasons": seasons}


def active(params, today=None):
    """The look in force today. `colours` are always the standard theme's —
    what the screens wear. Between a season's dates `band` carries the
    season's colours for the top band, `key`/`label` name the season and
    `until` is its last day; outside them there is no `band`."""
    today = today or timezone.localdate()
    s = read(params)
    base = _one(s["standard"])
    for row in s["seasons"]:
        if row["from"] <= today <= row["to"]:
            season = _one(row["theme"])
            return {**season, "colours": base["colours"],
                    "band": season["colours"], "standard": base["key"],
                    "until": row["to"]}
    return {**base, "band": None, "standard": base["key"], "until": None}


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
            "seasons": s["seasons"], "active": active(params)}


def save(data, actor):
    """Set the standard theme and the calendar of seasons. Returns an error
    or None."""
    from . import brand
    from .audit import audit
    from .models import CompanyParameter
    standard = str(data.get("standard") or "")
    if not _is(standard, "standard"):
        return "Pick the standard theme."
    rows = data.get("seasons")
    if rows is None and "season" in data:
        # a window opened before the calendar still sends one season
        rows = ([{"theme": data.get("season"), "from": data.get("from"),
                  "to": data.get("to")}] if data.get("season") else [])
    if not isinstance(rows, list):
        rows = []
    if len(rows) > MAX_SEASONS:
        return f"At most {MAX_SEASONS} seasons can be set ahead."
    seasons = []
    for r in rows:
        if not isinstance(r, dict):
            return "A season needs a theme and its two dates."
        theme = str(r.get("theme") or "")
        if not _is(theme, "season"):
            return "That is not a seasonal theme."
        name = THEMES[theme][0]
        start, end = _day(r.get("from")), _day(r.get("to"))
        if not start or not end:
            return (f"Give {name} its first and last day — it comes off "
                    "by itself after the last.")
        if end < start:
            return f"{name}: the last day is before the first."
        if (end - start).days > MAX_DAYS:
            return (f"{name}: a season runs four months at most — for "
                    "longer, make it the standard theme.")
        seasons.append({"theme": theme, "from": start, "to": end})
    seasons.sort(key=lambda x: x["from"])
    for a, b in zip(seasons, seasons[1:]):
        if b["from"] <= a["to"]:
            return (f"{THEMES[a['theme']][0]} and {THEMES[b['theme']][0]} "
                    "overlap — one season at a time.")
    kept = [{"theme": x["theme"], "from": x["from"].isoformat(),
             "to": x["to"].isoformat()} for x in seasons]
    values = {"app_theme": standard, "app_theme_seasons": kept,
              # the single-season keys are retired once the calendar is saved
              "app_theme_season": "", "app_theme_from": "",
              "app_theme_to": ""}
    for key, value in values.items():
        CompanyParameter.objects.update_or_create(
            key=key, defaults={"value": value})
    brand.invalidate()
    audit("parameter", 0, "APPEARANCE_SET", actor=actor,
          detail={"standard": standard, "seasons": kept})
    return None
