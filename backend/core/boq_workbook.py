"""A tender priced in the client's own Excel files, read as it stands.

Most enquiries arrive as the client's bill of quantities in Excel — one
workbook for each bill (guest accommodation, front of house, back of house,
jetties), a sheet for each section of it, a summary sheet in each workbook
and a grand summary over them all. The QS team prices in those files and
sends the same files back (owner 2026-12-13). Nothing is typed into Planet
line by line, so the bill here has to follow the files, not the other way
round.

The files are read exactly — every sheet that carries a schedule header
(description, quantity, unit, rate, amount) is a section, every row with a
unit is a line — with no model in between, and what was read is checked
against the workbook's own totals: each section against the figure its
summary sheet carries for it, and each workbook against the grand summary.
The same files are read again whenever the rates in them change: a line
that is still there keeps its place on the bill, and the reading says what
moved.

A reading never invents a figure. An amount typed where there is no
quantity and rate (a provisional sum) is taken as that sum; a sheet whose
layout is not recognised is named and left out rather than guessed at.
"""
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from .audit import audit

ZERO = Decimal("0")
MILLI = Decimal("0.001")
CENT = Decimal("0.01")
MAX_FILES = 12
MAX_BYTES = 25 * 1024 * 1024


class NotABill(Exception):
    """The file cannot be read as a workbook at all."""


# ---- cells -------------------------------------------------------------

def _text(v):
    if v is None or isinstance(v, bool):
        return ""
    if isinstance(v, float) and v == int(v):
        v = int(v)
    return " ".join(str(v).split())


def _num(v):
    """A typed or cached number as a Decimal; None for anything else."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, int):
        return Decimal(v)
    if isinstance(v, float):
        try:
            return Decimal(repr(v))
        except InvalidOperation:
            return None
    return None


def _q3(v):
    return None if v is None else v.quantize(MILLI, ROUND_HALF_UP)


def _is_formula(v):
    return isinstance(v, str) and v.startswith("=")


# ---- the schedule header ------------------------------------------------

_CODE = {"NO", "ITEM", "ITEM NO", "ITEM NO.", "REF", "REF NO", "S/N", "SN",
         "SL NO", "SR NO", "SL", "NO."}
_DESC = ("DESCRIPTION", "PARTICULARS", "DESCRIPTION OF WORK",
         "DESCRIPTION OF WORKS", "DESCRIPTION OF ITEM")
_QTY = {"QTY", "QUANTITY", "QTY.", "QNTY"}
_UNIT = {"UNIT", "UNITS", "UOM", "UNIT."}


def _head(v):
    return _text(v).upper().rstrip(".").strip()


def _header(row):
    """The columns of a schedule header row, or None: {field: column index}.
    A sheet is a section of the bill only where a row names the description,
    the quantity, the unit and the money."""
    cols = {}
    for n, v in enumerate(row):
        h = _head(v)
        if not h:
            continue
        if h in _DESC and "desc" not in cols:
            cols["desc"] = n
        elif h in _QTY and "qty" not in cols:
            cols["qty"] = n
        elif h in _UNIT and "unit" not in cols:
            cols["unit"] = n
        elif "RATE" in h:
            if any(w in h for w in ("INSTALL", "LABOUR", "LABOR", "FIX")):
                cols.setdefault("rate_install", n)
            elif any(w in h for w in ("SUPPLY", "MATERIAL")):
                cols.setdefault("rate_supply", n)
            else:
                cols.setdefault("rate", n)
        elif "AMOUNT" in h or h == "TOTAL":
            cols["amount"] = n               # the last one is the line total
        elif h in _CODE and "code" not in cols:
            cols["code"] = n
    money = ("rate" in cols or "rate_supply" in cols or "amount" in cols)
    if not ("desc" in cols and "qty" in cols and "unit" in cols and money):
        return None
    if "rate_supply" in cols and "rate_install" not in cols:
        cols.setdefault("rate", cols.pop("rate_supply"))
    return cols


_TOTAL_ROW = re.compile(
    r"carried (to|forward)|brought forward|^collection\b|^page (no|total)"
    r"|^sub[\s-]*total|^total\b|^grand total|to (grand )?summary$", re.I)
_CONTD = re.compile(r"\(?\s*cont(inue)?['’]?d\.*\s*\)?\s*$", re.I)
_LUMP = re.compile(r"^(p\.?s\.?|p\.?c\.?|prov(isional)?\.?( sum)?|l\.?s\.?"
                   r"|lump ?sum|sum|item)$", re.I)
_NOTE_UNIT = {"note", "notes"}


def _sum_words(rate_words, row):
    kind = ("Provisional sum" if re.match(r"^p\.?s\.?$|^prov", rate_words,
                                          re.I)
            else "Prime cost sum" if re.match(r"^p\.?c\.?$", rate_words, re.I)
            else "Sum")
    return f"{kind} — entered against no item (row {row} of the sheet)"


def _cell(row, n):
    return row[n] if n is not None and n < len(row) else None


def _read_section(values, formulas):
    """One section sheet: (columns, its own title, rows, rows whose amount
    is not quantity × rate), or None where the sheet has no schedule header. `values` and `formulas` are the same rows, as cached
    values and as typed."""
    cols = at = None
    for n, row in enumerate(values[:15]):
        cols = _header(row)
        if cols:
            at = n
            break
    if not cols:
        return None
    # the sheet's own title: the last line of text above the header
    own = ""
    for row in values[:at]:
        words = [_text(v) for v in row if _text(v)]
        if words:
            own = max(words, key=len)
    rows, odd = [], []
    c_desc, c_code = cols["desc"], cols.get("code")
    c_amount = cols.get("amount")
    for n in range(at + 1, len(values)):
        row = values[n]
        typed = formulas[n] if n < len(formulas) else ()
        desc = _text(_cell(row, c_desc))
        code = _text(_cell(row, c_code))
        unit = _text(_cell(row, cols["unit"]))
        qty = _num(_cell(row, cols["qty"]))
        amount = _num(_cell(row, c_amount))
        rate_raw = {k: _cell(row, cols[k])
                    for k in ("rate", "rate_supply", "rate_install")
                    if k in cols}
        rates = {k: _num(v) for k, v in rate_raw.items()}
        rate_words = " ".join(_text(v) for v in rate_raw.values()
                              if isinstance(v, str)).strip()
        label = desc or (code if len(code) > 6 else "")
        if not (label or unit or qty is not None or amount):
            continue
        if _header(row):                     # the header again, on a new page
            continue
        if (not label and not unit and qty is None
                and not any(v is not None for v in rates.values())
                and not (amount is not None and amount != 0)):
            continue                         # the currency line under it
        if label and (_TOTAL_ROW.search(label) or _CONTD.search(label)):
            continue
        has_rate = any(v is not None for v in rates.values())
        amount_typed = (amount is not None and amount != 0
                        and not _is_formula(_cell(typed, c_amount)))
        where = n + 1
        if not unit and qty is None and not has_rate:
            if amount_typed:
                # a sum written straight into the money column — a
                # provisional sum, often on a line of its own under the
                # items it covers, with no words against it
                rows.append({"item_code": code[:30] if code != label else "",
                             "description": desc or label or _sum_words(
                                 rate_words, where),
                             "unit": "Sum", "qty": Decimal("1"),
                             "rate_combined": _q3(amount), "row": where,
                             "lump": True})
            elif label and not (amount is not None and amount != 0):
                rows.append({"description": label, "is_heading": True,
                             "row": where})
            # an amount worked by a formula with nothing measured beside it
            # is a total of the page or the section, not a line
            continue
        if not unit and not label and not has_rate and not amount_typed:
            continue          # a stray figure beside the schedule, not a line
        if (unit.lower() in _NOTE_UNIT and qty is None and not has_rate
                and not amount):
            if label:
                rows.append({"description": label, "is_heading": True,
                             "row": where})
            continue
        line = {"item_code": (code if code != label else "")[:30],
                "description": desc or label, "unit": unit[:20],
                "qty": _q3(qty), "row": where}
        if has_rate and qty is not None:
            for k, v in rates.items():
                if v is not None:
                    line["rate_combined" if k == "rate" else k] = _q3(v)
            worked = qty * sum((v for v in rates.values() if v is not None),
                               ZERO)
            if amount is not None and abs(worked - amount) > Decimal("0.006"):
                odd.append(where)
        elif amount is not None and amount != 0 and not has_rate:
            # priced as a sum: "PS" where the rate goes, the money typed
            line["lump"] = True
            if qty is None or qty == 0:
                line["qty"] = Decimal("1")
                line["rate_combined"] = _q3(amount)
            else:
                each = (amount / qty).quantize(MILLI, ROUND_HALF_UP)
                if each * _q3(qty) == amount:
                    line["rate_combined"] = each
                else:
                    # the sum does not divide into a rate: it is carried
                    # as the sum it is, and the line says what it was for
                    line["description"] = (
                        f"{line['description']} — sum for "
                        f"{_text(float(qty))} {unit}".strip())
                    line["qty"] = Decimal("1")
                    line["unit"] = "Sum"
                    line["rate_combined"] = _q3(amount)
            if not line["unit"]:
                line["unit"] = "Sum"
        elif has_rate:
            for k, v in rates.items():       # a rate-only item
                if v is not None:
                    line["rate_combined" if k == "rate" else k] = _q3(v)
        elif rate_words and not _LUMP.match(rate_words):
            line["rate_text"] = rate_words[:40]    # Included, By client …
        rows.append(line)
    return cols, own, rows, odd


# ---- a workbook ----------------------------------------------------------

_LINK = re.compile(r"^=\s*\+?\s*'?([^'!\[\]]+)'?!\$?([A-Z]{1,3})\$?(\d+)\s*$")
_PURE_SUM = re.compile(
    r"^=\s*(SUM\([^()]*\)|[+\-]?\s*\$?[A-Z]{1,3}\$?\d+(\s*[+\-]\s*\$?"
    r"[A-Z]{1,3}\$?\d+)*)\s*$", re.I)
_TAX = re.compile(r"\b(gst|vat|tax|t-gst)\b", re.I)
_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_BILL_NO = re.compile(r"\bbill\s*(?:no\.?|number|#)?\s*0*(\d+)\b", re.I)


def _col_index(letters):
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def _row_label(row, but):
    """(code, label) of a summary row: its longest text, and a short one
    standing before it."""
    words = [(n, _text(v)) for n, v in enumerate(row)
             if n != but and isinstance(v, str) and _text(v)
             and not _is_formula(v)]
    if not words:
        return "", ""
    at, label = max(words, key=lambda w: len(w[1]))
    code = next((w for n, w in words if n < at and len(w) <= 6), "")
    return code, label


def _amount_column(formulas, names):
    """The column of a summary sheet that carries each section's total: the
    one whose formulas point at the section sheets."""
    hits = {}
    for row in formulas:
        for n, v in enumerate(row):
            if _is_formula(v) and (m := _LINK.match(v)) \
                    and m.group(1).strip() in names:
                hits[n] = hits.get(n, 0) + 1
    return max(hits, key=hits.get) if hits else None


def _read_summary(values, formulas, sheets, names):
    """A bill's own summary sheet: what it carries for each section, the
    sums added below them (preliminaries, contingency), and the tax line."""
    col = _amount_column(formulas, names)
    if col is None:
        return None
    out = {"links": {}, "addons": [], "tax": None, "title": ""}
    for row in values[:6]:
        for v in row:
            if isinstance(v, str) and _BILL_NO.search(v):
                out["title"] = _text(v)
                break
        if out["title"]:
            break
    for n, row in enumerate(formulas):
        typed = _cell(row, col)
        if typed is None:
            continue
        cached = _num(_cell(values[n], col)) if n < len(values) else None
        code, label = _row_label(row, col)
        if _is_formula(typed) and (m := _LINK.match(typed)) \
                and m.group(1).strip() in names:
            sheet = names[m.group(1).strip()]
            # the cell it points at, read from that sheet as last saved
            r, c = int(m.group(3)) - 1, _col_index(m.group(2))
            src = sheets[sheet]["values"]
            there = _num(_cell(src[r], c)) if r < len(src) else None
            out["links"][sheet] = {
                "code": code, "label": label,
                "amount": there if there is not None else cached}
            continue
        if cached is None or not label:
            continue
        if _is_formula(typed) and _PURE_SUM.match(typed):
            continue                          # a subtotal or the total
        if _TAX.search(label):
            pct = _PCT.search(label) or (_PCT.search(typed)
                                         if isinstance(typed, str) else None)
            out["tax"] = {"label": label, "amount": cached,
                          "rate": pct.group(1) if pct else ""}
            continue
        if cached != 0:
            out["addons"].append({"code": code, "label": label,
                                  "amount": cached})
    return out


def _load(fileobj):
    """Every visible sheet twice over — as last calculated and as typed."""
    from openpyxl import load_workbook
    try:
        fileobj.seek(0)
        wv = load_workbook(fileobj, read_only=True, data_only=True)
        fileobj.seek(0)
        wf = load_workbook(fileobj, read_only=True, data_only=False)
    except Exception as e:
        raise NotABill(f"could not be opened as an Excel workbook ({e})")
    sheets, order = {}, []
    typed = {ws.title: ws for ws in wf.worksheets}
    for ws in wv.worksheets:
        if ws.sheet_state != "visible":
            continue
        # a sheet that mis-states its own size would be read short
        ws.reset_dimensions()
        values = [tuple(r) for r in ws.iter_rows(values_only=True)]
        f = typed.get(ws.title)
        if f is not None:
            f.reset_dimensions()
        formulas = ([tuple(r) for r in f.iter_rows(values_only=True)]
                    if f is not None else values)
        sheets[ws.title] = {"values": values, "formulas": formulas}
        order.append(ws.title)
    wv.close()
    wf.close()
    fileobj.seek(0)
    return sheets, order


def _amount_of(row):
    """What the bill will make of a line: quantity × rate, as the bill
    itself works it."""
    if row.get("is_heading") or row.get("rate_text"):
        return ZERO
    rate = sum((row.get(k) or ZERO for k in
                ("rate_combined", "rate_supply", "rate_install")), ZERO)
    return (row.get("qty") or ZERO) * rate


def _stem(name):
    stem = re.sub(r"\.(xlsx|xlsm)$", "", name or "", flags=re.I)
    return " ".join(stem.replace("_", " ").split())


def read(fileobj, name):
    """Read one workbook. Returns a reading:

    kind "bill": its sections with their lines, the sums its summary adds,
    its total, and how each compares with the workbook's own figures.
    kind "summary": no schedule in it — the figures it carries for each
    bill, to check the bills against.
    kind "none": nothing in it could be read; `why` says so.
    """
    try:
        sheets, order = _load(fileobj)
    except NotABill as e:
        return {"name": name, "kind": "none", "why": str(e)}
    names = {t.strip(): t for t in order}
    sections, left = [], []
    for title in order:
        s = sheets[title]
        got = _read_section(s["values"], s["formulas"])
        if got is None:
            continue
        cols, own, rows, odd = got
        if not any(not r.get("is_heading") for r in rows):
            left.append({"sheet": title.strip(),
                         "why": "no measured line in it"})
            continue
        sections.append({"sheet": title, "own": own, "rows": rows,
                         "odd": odd})
    if not sections:
        return _read_grand(name, sheets, order)
    summary = None
    taken = {s["sheet"] for s in sections}
    for title in order:
        if title in taken:
            continue
        summary = _read_summary(sheets[title]["values"],
                                sheets[title]["formulas"], sheets, names)
        if summary:
            break
    links = (summary or {}).get("links", {})
    out_sections, total, theirs, used = [], ZERO, ZERO, set()
    complete = bool(summary)
    for s in sections:
        link = links.get(s["sheet"]) or {}
        label = link.get("label") or s["own"] or s["sheet"].strip()
        label = " ".join(label.split())[:120]
        if label.lower() in used:
            label = f"{label[:120 - len(s['sheet']) - 3]} — {s['sheet']}"[:120]
        used.add(label.lower())
        lines = [r for r in s["rows"] if not r.get("is_heading")]
        # the section's own title, repeated as the first heading, says
        # nothing the bill's name does not
        rows = [r for r in s["rows"]
                if not (r.get("is_heading")
                        and r["description"].lower() in (label.lower(),
                                                         s["own"].lower()))]
        amount = sum((_amount_of(r) for r in lines), ZERO)
        workbook = link.get("amount")
        if workbook is None:
            complete = False
        else:
            theirs += workbook
        total += amount
        out_sections.append({
            "sheet": s["sheet"], "name": label, "code": link.get("code", ""),
            "rows": rows, "lines": len(lines),
            "unpriced": sum(1 for r in lines if not _amount_of(r)
                            and not r.get("rate_text")),
            "sums": sum(1 for r in lines if r.get("lump")),
            "odd": s["odd"][:20], "amount": amount, "workbook": workbook})
    addons = (summary or {}).get("addons", [])
    for a in addons:
        total += _q3(a["amount"])
        theirs += a["amount"]
    for title in order:
        # a long sheet with no schedule header is worth a word; a fly sheet
        # or the summary is not
        if (title not in taken and len(sheets[title]["values"]) > 60
                and _amount_column(sheets[title]["formulas"], names) is None):
            left.append({"sheet": title.strip(),
                         "why": "no schedule header found on it"})
    title = (summary or {}).get("title", "")
    return {"name": name, "kind": "bill", "title": title,
            "suggest": (title or _stem(name))[:80],
            "sections": out_sections, "addons": addons,
            "tax": (summary or {}).get("tax"),
            "total": total, "workbook_total": theirs if complete else None,
            "left_out": left}


def _read_grand(name, sheets, order):
    """A workbook with no schedule in it: a grand summary. Every row that
    carries a figure, to be matched to the bills by number or name."""
    rows = []
    for title in order:
        vals = sheets[title]["values"]
        for row in vals:
            nums = [(n, _num(v)) for n, v in enumerate(row)
                    if _num(v) is not None]
            if not nums:
                continue
            at, amount = nums[-1]                 # the total stands last
            words = [_text(v) for v in row if isinstance(v, str) and _text(v)]
            if not words:
                continue
            label = max(words, key=len)
            code = next((w for w in words if len(w) <= 4 and w != label), "")
            if not code:
                first = next((_num(v) for v in row if v is not None), None)
                if first is not None and first == int(first) and at != 0 \
                        and first != amount:
                    code = str(int(first))
            rows.append({"sheet": title, "code": code, "label": label,
                         "amount": amount})
    if not rows:
        return {"name": name, "kind": "none",
                "why": "no bill of quantities found in it"}
    tax = next((r for r in rows if _TAX.search(r["label"])), None)
    return {"name": name, "kind": "summary", "rows": rows,
            "tax": ({"label": tax["label"], "amount": tax["amount"],
                     "rate": (m.group(1) if (m := _PCT.search(tax["label"]))
                              else "")} if tax else None)}


# ---- matching a reading to the bill already held ---------------------------

def bill_number(text):
    m = _BILL_NO.search(text or "")
    return int(m.group(1)) if m else None


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def match_package(reading, packages):
    """The BOQ on the bill this workbook is a later copy of, or None: the
    one read from a workbook of the same title, or of the same bill number,
    or carrying the name it would be given."""
    title, suggest = _norm(reading.get("title")), _norm(reading.get("suggest"))
    no = bill_number(reading.get("title") or reading.get("suggest"))
    for p in packages:
        if title and _norm(p.source_title) == title:
            return p
    for p in packages:
        if _norm(p.name) in (title, suggest) and _norm(p.name):
            return p
    if no is not None:
        same = [p for p in packages
                if bill_number(p.source_title or p.name) == no]
        if len(same) == 1:
            return same[0]
    return None


def _rows_out(reading):
    """The reading as rows for the bill, in order: each section's lines
    under its name, then the sums the summary adds, each as a bill of one
    line."""
    out = []
    for s in reading["sections"]:
        heading = ""
        for r in s["rows"]:
            row = {"section": s["name"], "description": r["description"],
                   "_heading": heading}
            if r.get("is_heading"):
                row["is_heading"] = True
                heading = r["description"]
                row["_heading"] = ""
            else:
                row.update(item_code=r.get("item_code", ""),
                           unit=r.get("unit", ""), qty=r.get("qty"))
                for k in ("rate_combined", "rate_supply", "rate_install"):
                    if r.get(k) is not None:
                        row[k] = r[k]
                if r.get("rate_text"):
                    row["rate_combined"] = r["rate_text"]
            out.append(row)
    for a in reading["addons"]:
        name = " ".join(a["label"].split())
        out.append({"section": name[:120], "item_code": a["code"][:30],
                    "description": name, "unit": "Sum", "qty": Decimal("1"),
                    "rate_combined": _q3(a["amount"]), "_heading": ""})
    return out


def _key(section, heading, description, unit):
    return (_norm(section), _norm(heading), _norm(description),
            (unit or "").strip().lower())


def _held_keys(items):
    """Each line the BOQ holds, under the key a reading would give it — the
    section, the heading it stands under, its words and its unit, and which
    of several alike it is."""
    seen, out, heading, section = {}, {}, "", None
    for it in items:
        if it.section != section:
            section, heading = it.section, ""
        if it.is_heading:
            heading = it.description
            k = _key(it.section, "", it.description, "") + ("h",)
        else:
            k = _key(it.section, heading, it.description, it.unit) + ("l",)
        n = seen.get(k, 0)
        seen[k] = n + 1
        out[k + (n,)] = it
    return out


def _settle(rows, items):
    """Give each row the id of the line it already is on the bill, and say
    what the reading changes. A line that keeps its id keeps what hangs off
    it — its cost, its place in a value-engineering option."""
    held = _held_keys(items)
    seen, kept = {}, set()
    change = {"added": 0, "removed": 0, "rates": 0, "quantities": 0,
              "same": 0}
    for row in rows:
        head = row.get("is_heading")
        k = (_key(row["section"], "", row["description"], "") + ("h",)
             if head else _key(row["section"], row["_heading"],
                               row["description"], row.get("unit")) + ("l",))
        n = seen.get(k, 0)
        seen[k] = n + 1
        cur = held.get(k + (n,))
        if cur is None:
            if not head:
                change["added"] += 1
            continue
        row["id"] = cur.id
        kept.add(cur.id)
        if head:
            continue
        rate = sum((row[f] for f in ("rate_combined", "rate_supply",
                                     "rate_install")
                    if isinstance(row.get(f), Decimal)), ZERO)
        was = cur.rate_total
        moved = False
        if rate != was:
            change["rates"] += 1
            moved = True
        if (row.get("qty") or ZERO) != (cur.qty or ZERO):
            change["quantities"] += 1
            moved = True
        if not moved:
            change["same"] += 1
        # what the QS worked in Planet stays: the cost of the line, with
        # its markup following the rate now in the file
        if cur.unit_cost is not None:
            row["unit_cost"] = cur.unit_cost
            supply = row.get("rate_combined", row.get("rate_supply"))
            if isinstance(supply, Decimal) and cur.unit_cost:
                row["markup_percent"] = (
                    (supply - cur.unit_cost) / cur.unit_cost * 100
                ).quantize(CENT, ROUND_HALF_UP)
        if cur.labour_cost is not None:
            row["labour_cost"] = cur.labour_cost
            row["labour_markup_percent"] = cur.labour_markup_percent
    change["removed"] = sum(1 for it in items
                            if not it.is_heading and it.id not in kept)
    return change


def _money(v):
    return None if v is None else str(v.quantize(CENT, ROUND_HALF_UP))


def _agrees(ours, theirs, lines):
    """Planet works a line as quantity × rate and the workbook rounds each
    line to the cent, so the two may stand half a cent apart for every
    line. Anything more is a real difference."""
    if theirs is None:
        return None
    return abs(ours - theirs) <= max(CENT, Decimal("0.005") * lines)


def _check(reading):
    """What was read against the workbook's own figures, for the screen."""
    secs = []
    for s in reading["sections"]:
        secs.append({
            "sheet": s["sheet"].strip(), "name": s["name"],
            "lines": s["lines"], "unpriced": s["unpriced"],
            "sums": s["sums"], "odd_rows": s["odd"],
            "amount": _money(s["amount"]), "workbook": _money(s["workbook"]),
            "agrees": _agrees(s["amount"], s["workbook"], s["lines"])})
    lines = sum(s["lines"] for s in reading["sections"])
    return {
        "sections": secs,
        "addons": [{"code": a["code"], "label": a["label"],
                    "amount": _money(a["amount"])}
                   for a in reading["addons"]],
        "tax": ({"label": reading["tax"]["label"],
                 "rate": reading["tax"]["rate"],
                 "amount": _money(reading["tax"]["amount"])}
                if reading.get("tax") else None),
        "lines": lines,
        "unpriced": sum(s["unpriced"] for s in reading["sections"]),
        "total": _money(reading["total"]),
        "workbook_total": _money(reading["workbook_total"]),
        "agrees": _agrees(reading["total"], reading["workbook_total"], lines),
        "left_out": reading["left_out"]}


def _grand_row(grand, reading, name):
    """The grand summary's figure for a bill: the row that names its bill
    number, else its name."""
    if not grand:
        return None
    no = bill_number(reading.get("title") or name)
    want = _norm(name)
    for g in grand:
        hit = None
        for r in g["rows"]:
            if no is not None and bill_number(r["label"]) == no:
                hit = r
                break
        if hit is None and no is not None:
            for r in g["rows"]:
                if r["code"].lstrip("0") == str(no) and r["code"].isdigit():
                    hit = r
        if hit is None and want:
            hit = next((r for r in g["rows"] if _norm(r["label"]) == want),
                       None)
        if hit is not None:
            lines = sum(s["lines"] for s in reading["sections"])
            return {"file": g["name"], "label": hit["label"],
                    "amount": _money(hit["amount"]),
                    "agrees": _agrees(reading["total"], hit["amount"],
                                      lines)}
    return None


# ---- reading a set, and loading it -----------------------------------------

def _readings(uploads):
    if not uploads:
        return None, "Choose the client's Excel files."
    if len(uploads) > MAX_FILES:
        return None, f"Read up to {MAX_FILES} workbooks at a time."
    out = []
    for up in uploads:
        name = getattr(up, "name", "") or "workbook.xlsx"
        if not name.lower().endswith((".xlsx", ".xlsm")):
            out.append({"name": name, "kind": "none",
                        "why": "not an Excel .xlsx file — save an .xls "
                               "file as .xlsx first"})
            continue
        if getattr(up, "size", 0) > MAX_BYTES:
            out.append({"name": name, "kind": "none",
                        "why": "larger than 25 MB"})
            continue
        r = read(up, name)
        r["upload"] = up
        out.append(r)
    return out, None


def _target(boq, reading, choice, packages):
    """(package or None, name, skip): where a workbook goes — the BOQ the
    QS named, else the one it is a later copy of, else a new one."""
    choice = choice or {}
    into = choice.get("into")
    name = " ".join(str(choice.get("name") or reading["suggest"]).split())[:80]
    if into in ("skip", -1, "-1"):
        return None, name, True
    if into in ("new", 0, "0"):
        return None, name, False
    if into:
        try:
            pkg = next((p for p in packages if p.id == int(into)), None)
        except (TypeError, ValueError):
            pkg = None
        if pkg is not None:
            return pkg, pkg.name, False
    pkg = match_package(reading, packages)
    return pkg, (pkg.name if pkg else name), False


def plan(t, uploads, choices=None):
    """Read the files and say what loading them would do — nothing is
    written. Returns (payload, error)."""
    from . import tenders as svc
    readings, msg = _readings(uploads)
    if msg:
        return None, msg
    boq = svc.boq_for(t)
    packages = list(boq.packages.all()) if boq is not None else []
    loose = (boq is not None and not packages
             and boq.items.exists())
    grand = [r for r in readings if r["kind"] == "summary"]
    files = []
    for r in readings:
        row = {"name": r["name"], "kind": r["kind"]}
        if r["kind"] == "none":
            row["why"] = r["why"]
        elif r["kind"] == "summary":
            row["rows"] = len(r["rows"])
            row["tax"] = ({"label": r["tax"]["label"], "rate": r["tax"]["rate"]}
                          if r.get("tax") else None)
        else:
            pkg, name, skip = _target(boq, r, (choices or {}).get(r["name"]),
                                      packages)
            row.update(title=r["title"], boq_name=name, skip=skip,
                       into=pkg.id if pkg else None,
                       **_check(r), grand=_grand_row(grand, r, name))
            if pkg is not None:
                items = list(boq.items.filter(package=pkg).order_by(
                    "sort_order", "id"))
                change = _settle(_rows_out(r), items)
                was = sum((i.amount or ZERO for i in items), ZERO)
                row["change"] = {**change, "was": _money(was),
                                 "by": _money(r["total"] - was)}
        files.append(row)
    return {
        "files": files,
        "boqs": [{"id": p.id, "name": p.name} for p in packages],
        "bills": sum(1 for r in readings if r["kind"] == "bill"),
        "blocked": ("This bill already has lines that are not in a BOQ. "
                    "Press Several BOQs on the Bill tab to name what is "
                    "there first, or clear it." if loose else ""),
        "our_format": bool(t.submit_our_format),
    }, None


def _file(t, upload, actor, caption):
    from .models import Attachment
    doc = t.document
    upload.seek(0)
    return Attachment.objects.create(
        document=doc, revision=doc.current_revision, kind="TENDER_BILL",
        file=upload, file_name=upload.name,
        content_type=upload.content_type or "", size_bytes=upload.size,
        caption=caption, uploaded_by=actor)


def _retire(att):
    """The copy a newer reading replaces is removed — unless it has already
    gone to the client with an issued revision, when it stays on record."""
    if att is None:
        return
    if att.revision_id and att.revision.issued_at is not None:
        return
    att.delete()


@transaction.atomic
def load(t, uploads, choices, actor):
    """Read the files and put them on the tender's bill: a BOQ for each
    workbook, a bill for each of its sections. A workbook read before
    updates the BOQ it made. Returns (summary of what was done, error)."""
    from . import boq_packages, commercial
    from .models import Boq
    readings, msg = _readings(uploads)
    if msg:
        return None, msg
    bills = [r for r in readings if r["kind"] == "bill"]
    if not bills:
        return None, ("None of those files has a bill of quantities that "
                      "could be read.")
    boq, _ = Boq.objects.get_or_create(
        **commercial.owner_key(t), defaults={"created_by": actor})
    Boq.objects.select_for_update().filter(pk=boq.pk).first()
    if boq.is_locked:
        return None, "The BOQ is locked — a claim has already started."
    packages = list(boq.packages.all())
    if not packages and boq.items.exists():
        return None, ("This bill already has lines that are not in a BOQ. "
                      "Press Several BOQs on the Bill tab to name what is "
                      "there first, or clear it.")
    grand = [r for r in readings if r["kind"] == "summary"]
    done, taken = [], set()
    now = timezone.now()
    for r in sorted(bills, key=lambda r: (bill_number(r["title"]) is None,
                                          bill_number(r["title"]) or 0)):
        pkg, name, skip = _target(boq, r, (choices or {}).get(r["name"]),
                                  packages)
        if skip:
            continue
        if pkg is not None and pkg.id in taken:
            return None, (f"Two of the files are both set to update "
                          f"{pkg.name}. Give each its own BOQ.")
        fresh = pkg is None
        if fresh:
            pkg, msg = boq_packages.add(t, {"name": name}, actor)
            if msg:
                return None, f"{r['name']}: {msg}"
            packages.append(pkg)
        taken.add(pkg.id)
        rows = _rows_out(r)
        items = list(boq.items.filter(package=pkg).order_by("sort_order",
                                                            "id"))
        change = _settle(rows, items)
        for row in rows:
            row.pop("_heading", None)
        _b, msg = commercial.set_boq_items(t, rows, actor, pkg)
        if msg:
            return None, f"{r['name']}: {msg}"
        old = pkg.source_attachment
        att = _file(t, r["upload"], actor,
                    f"{pkg.name} — the priced bill as read into Planet")
        check = _check(r)
        check["grand"] = _grand_row(grand, r, pkg.name)
        check["change"] = None if fresh else change
        pkg.source_attachment = att
        pkg.source_name = r["name"][:255]
        pkg.source_title = (r["title"] or "")[:255]
        pkg.source_read_at = now
        pkg.source_read_by = actor
        pkg.source_check = check
        pkg.save(update_fields=["source_attachment", "source_name",
                                "source_title", "source_read_at",
                                "source_read_by", "source_check"])
        if old is not None and old.pk != att.pk:
            _retire(old)
        audit("tender", t.id, "BOQ_WORKBOOK_READ", actor=actor, detail={
            "ref": t.document.ref, "boq": pkg.name, "file": r["name"][:200],
            "new": fresh, "sections": len(r["sections"]),
            "lines": check["lines"] + len(r["addons"]),
            "unpriced": check["unpriced"],
            "agrees": check["agrees"],
            **({} if fresh else {k: change[k] for k in
                                 ("added", "removed", "rates",
                                  "quantities")})})
        done.append({"boq": pkg.name, "id": pkg.id, "new": fresh,
                     "lines": check["lines"] + len(r["addons"])})
    if not done:
        return None, "Every file was set to be left out."
    for g in grand:
        # the grand summary is part of what goes to the client; it is kept
        # with the bills, the last copy read standing for the earlier ones
        for a in t.document.attachments.filter(
                kind="TENDER_BILL", file_name=g["name"][:255]).exclude(
                boq_packages__isnull=False):
            _retire(a)
        _file(t, g["upload"], actor, "Grand summary — as read into Planet")
    return {"done": done}, None


def source_payload(pkg):
    """Where a BOQ's lines came from, for its tab: the workbook, when it
    was read, and how the reading compared with the workbook's figures."""
    if not pkg.source_read_at:
        return None
    att = pkg.source_attachment
    return {
        "file": pkg.source_name, "title": pkg.source_title,
        "read_at": pkg.source_read_at,
        "read_by": (pkg.source_read_by.full_name if pkg.source_read_by_id
                    else ""),
        "attachment_id": att.id if att is not None else None,
        "href": att.href if att is not None else None,
        "check": pkg.source_check or {},
    }
