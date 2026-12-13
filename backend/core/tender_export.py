"""Tender documents as Excel workbooks (owner 2026-12-01).

Two of them, each the Excel side of a document that already goes out as a PDF:

* the TENDER QUERY. Some clients would rather answer in a sheet than write on
  a PDF. The workbook is a cover — who it is from, who it is to, under what
  reference — and a sheet of the numbered questions with a shaded column to
  type each response in.

* the SUBMISSION PACK. Clients ask for the offer in Excel for their own
  workings, the bill above all. The workbook is the cover, the summary and the
  terms as the PDF prints them, and the bill with every amount a formula
  (quantity × rate), so it can be worked in.

Both are built from the same context the PDF is, so the two can never quietly
disagree — and nothing internal (cost, markup, the offer's exchange rate) is
in that context to leak.
"""
import re
import zipfile
from decimal import Decimal
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

XLSX = ("application/vnd.openxmlformats-officedocument."
        "spreadsheetml.sheet")

# A face every machine has — a phone's previewer falls back to a serif
# where the workbook names none.
_FACE = "Arial"
_WHITE = "FFFFFF"
_INK = "1A2530"
_MUTED = "5B6672"
_FILL_IN = "FFF9DB"          # the cells the client types in
_AMBER = "8A6D00"

_THIN = Side(style="thin", color="C9D9E5")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_TOP = Alignment(horizontal="left", vertical="top", wrap_text=True)
_LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
_RIGHT = Alignment(horizontal="right", vertical="top")
_NUM_TOP = Alignment(horizontal="right", vertical="top")

# Nothing to pay prints blank, as on the PDF; a credit prints in brackets.
_MONEY = '#,##0.00;-#,##0.00;;@'
_FIGURE = Font(name=_FACE, size=10, color=_INK)
_STACK = '#,##0.00;(#,##0.00)'
_RATE = '#,##0.00'


def _hex(token, fallback):
    """A brand colour as openpyxl wants it: six hex digits, no hash."""
    from . import brand
    v = (brand.colour(token) or "").lstrip("#").upper()
    return v if re.fullmatch(r"[0-9A-F]{6}", v) else fallback


def _palette():
    return {"head": _hex("heading", "10344F"),
            "band": _hex("accent_deep", "1685CC"),
            "soft": _hex("soft2", "E7F1F9"),
            "zebra": _hex("soft4", "F4F9FD")}


def _put(ws, row, col, value, *, bold=False, size=10, color=_INK,
         align=_TOP, fill=None, italic=False, border=False):
    """Write TEXT. A question or a description that happens to begin with
    "=" is still a sentence, not a formula to run on the client's machine."""
    c = ws.cell(row=row, column=col, value=value)
    if isinstance(value, str) and c.data_type == "f":
        c.data_type = "s"
    c.font = Font(name=_FACE, bold=bold, size=size, color=color,
                  italic=italic)
    c.alignment = align
    if fill:
        c.fill = PatternFill("solid", fgColor=fill)
    if border:
        c.border = _BORDER
    return c


def _merge(ws, row, c1, c2, value="", lines=None, **style):
    """One value across several columns. A merged cell never grows to fit its
    text, so the row is given the height its lines need."""
    ws.merge_cells(start_row=row, start_column=c1, end_row=row, end_column=c2)
    c = _put(ws, row, c1, value, **style)
    if style.get("border"):
        for i in range(c1, c2 + 1):
            ws.cell(row=row, column=i).border = _BORDER
    if style.get("fill"):
        for i in range(c1, c2 + 1):
            ws.cell(row=row, column=i).fill = PatternFill(
                "solid", fgColor=style["fill"])
    if lines:
        ws.row_dimensions[row].height = max(
            15, lines * (style.get("size", 10) * 1.45))
    return c


def _lines(text, width_chars):
    """How many lines `text` wraps to in a cell about `width_chars` wide."""
    n = 0
    for para in str(text or "").splitlines() or [""]:
        n += max(1, -(-len(para) // max(width_chars, 1)))
    return n


def _logo():
    """The company logo as the PDFs carry it: the one uploaded on the Company
    page, else the bundled one. None if neither can be read as an image."""
    from django.conf import settings
    from django.core.files.storage import default_storage
    try:
        from openpyxl.drawing.image import Image
    except ImportError:                          # no imaging library
        return None
    data = None
    for name in ("company/logo.png", "company/logo.jpg"):
        try:
            if default_storage.exists(name):
                with default_storage.open(name, "rb") as fh:
                    data = fh.read()
                break
        except Exception:
            continue
    if data is None:
        asset = (settings.BASE_DIR / "pdf_templates" / "assets"
                 / "sp-logo.png")
        try:
            data = asset.read_bytes()
        except OSError:
            return None
    try:
        img = Image(BytesIO(data))
    except Exception:
        return None
    if img.height:
        img.width, img.height = int(img.width * 46 / img.height), 46
    return img


def _letterhead(ws, last, co, pal):
    """Logo left, the company's particulars right, a rule under both —
    the letterhead, as far as a sheet can carry one. Returns the next row."""
    img = _logo()
    if img is not None:
        ws.add_image(img, "A1")
    right = Alignment(horizontal="right", vertical="center")
    half = max(2, last // 2 + 1)
    contact = " · ".join(x for x in (
        f"Tel {co['phone']}" if co.get("phone") else "",
        co.get("email") or "",
        f"Reg. {co['reg_no']}" if co.get("reg_no") else "") if x)
    for row, text, bold, size, color in (
            (1, co.get("legal_name") or "", True, 12, pal["head"]),
            (2, co.get("address") or "", False, 8.5, _MUTED),
            (3, contact, False, 8.5, _MUTED)):
        _merge(ws, row, half, last, text, bold=bold, size=size, color=color,
               align=right)
        ws.row_dimensions[row].height = 17
    rule = Side(style="medium", color=pal["head"])
    for i in range(1, last + 1):
        ws.cell(row=3, column=i).border = Border(bottom=rule)
    return 5


def _page(ws, landscape=False, footer="", repeat=None):
    """A sheet that prints on A4 at one page wide."""
    ws.sheet_view.showGridLines = False
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.orientation = "landscape" if landscape else "portrait"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True
    ws.page_margins.left = ws.page_margins.right = 0.5
    ws.page_margins.top = ws.page_margins.bottom = 0.6
    if footer:
        ws.oddFooter.left.text = footer
        ws.oddFooter.left.size = 8
        ws.oddFooter.right.text = "Page &P of &N"
        ws.oddFooter.right.size = 8
    if repeat:
        ws.print_title_rows = f"{repeat}:{repeat}"


def _widths(ws, widths):
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w


def _fields(ws, r, last, rows, pal, key_width=1):
    """Label / value pairs, one to a row."""
    for label, value in rows:
        if value in (None, ""):
            continue
        _merge(ws, r, 1, key_width, label, size=9, color=_MUTED, align=_TOP)
        _merge(ws, r, key_width + 1, last, value, size=10,
               lines=_lines(value, 70))
        r += 1
    return r


# ---- formulas that still read where nothing calculates -----------------
#
# openpyxl writes a formula with no result beside it. Excel works the result
# out on opening, but a previewer does not calculate — a phone, a mail
# client, a chat app — and shows the cell EMPTY: a bill with a blank Amount
# column. Every formula here is written with the figure it comes to, which we
# already hold; Excel still recalculates when the file is opened.

_NO_RESULT = re.compile(
    r'<c r="([A-Z]+[0-9]+)"([^>]*)><f>([^<]*)</f>(?:<v\s*/>|<v></v>)')


class _Book:
    def __init__(self):
        self.wb = Workbook()
        self.results = {}                 # {sheet: {"F12": Decimal}}

    def formula(self, ws, row, col, expr, result):
        c = ws.cell(row=row, column=col, value=f"={expr}")
        c.font = _FIGURE
        self.results.setdefault(ws, {})[c.coordinate] = Decimal(result or 0)
        return c

    def to_bytes(self):
        raw = BytesIO()
        self.wb.save(raw)
        # known only once saved: which file in the package each sheet became
        paths = {ws.path.lstrip("/"): vals
                 for ws, vals in self.results.items()}
        if not paths:
            return raw.getvalue()
        out = BytesIO()
        with zipfile.ZipFile(raw) as src, zipfile.ZipFile(
                out, "w", zipfile.ZIP_DEFLATED) as dst:
            for info in src.infolist():
                body = src.read(info.filename)
                vals = paths.get(info.filename)
                if vals:
                    def fill(m, vals=vals):
                        v = vals.get(m.group(1))
                        if v is None:
                            return m.group(0)
                        return (f'<c r="{m.group(1)}"{m.group(2)}>'
                                f'<f>{m.group(3)}</f><v>{v:f}</v>')
                    body = _NO_RESULT.sub(
                        fill, body.decode("utf-8")).encode("utf-8")
                dst.writestr(info, body)
        return out.getvalue()


# ---- the tender query --------------------------------------------------

def query_workbook(q):
    """TDR-…-TQ01 as a workbook the client answers in. Returns bytes."""
    from .tenders import query_context
    ctx = query_context(q)
    t, co, site = ctx["tender"], ctx["co"], ctx["site"]
    pal = _palette()
    items = ctx["items"]
    book = _Book()

    # -- cover
    ws = book.wb.active
    ws.title = "Cover"
    last = 4
    _widths(ws, [22, 26, 22, 26])
    r = _letterhead(ws, last, co, pal)
    _merge(ws, r, 1, last, "TENDER QUERY", bold=True, size=16,
           color=pal["head"], align=_LEFT)
    ws.row_dimensions[r].height = 26
    r += 2
    project = t.title + (f" — {site.name}" if site else "")
    r = _fields(ws, r, last, [
        ("To", t.client_name),
        ("Attention", t.client_contact),
        ("Project", project),
        ("Subject", q.subject),
    ], pal)
    r += 1
    for i, (label, value) in enumerate((
            ("Query reference", ctx["ref"]),
            ("Tender reference", ctx["tender_ref"]),
            ("Date", ctx["issue_date"]),
            ("Tender due", t.due_date.strftime("%d %b %Y")
             if t.due_date else "—"))):
        _put(ws, r, i + 1, label, bold=True, size=8.5, color=_WHITE,
             fill=pal["head"], align=_CENTER, border=True)
        _put(ws, r + 1, i + 1, value, bold=True, align=_CENTER, border=True)
    ws.row_dimensions[r + 1].height = 20
    r += 3

    n = len(items)
    answered = sum(1 for i in items if i.is_answered)
    letter = (
        "In the course of preparing our tender we should be grateful for "
        "your clarification of the "
        + (f"{n} queries" if n != 1 else "query")
        + " listed on the next sheet"
        + (f", concerning {q.subject}" if q.subject else "") + ". "
        "Our pricing depends on your response, and we should be grateful to "
        "receive it at your earliest convenience.")
    _merge(ws, r, 1, last, "Dear Sir / Madam,")
    r += 1
    _merge(ws, r, 1, last, letter, lines=_lines(letter, 95))
    r += 2

    _merge(ws, r, 1, last, "How to respond", bold=True, size=10,
           color=pal["head"], fill=pal["soft"], align=_LEFT)
    r += 1
    how = ("Please enter your response against each query in the shaded "
           "Response column of the Queries sheet, complete the box below, "
           "and return this workbook to us. Where a response is a drawing "
           "or a document, name it in the Response column and send it with "
           "the workbook.")
    _merge(ws, r, 1, last, how, lines=_lines(how, 95))
    r += 2

    _merge(ws, r, 1, last, f"Response — to be completed by {t.client_name}",
           bold=True, size=10, color=pal["head"], fill=pal["soft"],
           align=_LEFT)
    r += 1
    for label, value in (
            ("Responded by", ""), ("Designation", ""),
            ("Your reference", q.client_ref),
            ("Date of response", q.responded_on.strftime("%d %b %Y")
             if q.responded_on else "")):
        _put(ws, r, 1, label, size=9, color=_MUTED, align=_LEFT, border=True)
        _merge(ws, r, 2, last, value, fill=_FILL_IN, align=_LEFT, border=True)
        ws.row_dimensions[r].height = 20
        r += 1
    if answered:
        r += 1
        _merge(ws, r, 1, last,
               f"Responses on record: {answered} of {n}.", size=9,
               color=_MUTED)
    r += 2
    _merge(ws, r, 1, last, "Yours faithfully,")
    r += 1
    _merge(ws, r, 1, last, f"For and on behalf of {co['legal_name']}",
           bold=True)
    _page(ws, footer=ctx["ref"])

    # -- the questions
    qs = book.wb.create_sheet("Queries")
    _widths(qs, [6, 58, 24, 58, 15])
    _merge(qs, 1, 1, 5, f"{ctx['ref']} — Tender Query", bold=True, size=13,
           color=_WHITE, fill=pal["head"], align=_LEFT)
    qs.row_dimensions[1].height = 24
    _merge(qs, 2, 1, 5,
           f"{project}  ·  {t.client_name}  ·  {ctx['issue_date']}",
           size=9, color=_WHITE, fill=pal["band"], align=_LEFT)
    qs.row_dimensions[2].height = 18
    _merge(qs, 3, 1, 5, "Please type your response in the shaded cells.",
           size=9, color=_AMBER, italic=True, align=_LEFT)
    head = 4
    for i, title in enumerate(("No.", "Query", "Drawing / document reference",
                               "Response", "Response date"), start=1):
        _put(qs, head, i, title, bold=True, size=9, color=_WHITE,
             fill=pal["head"], align=_CENTER, border=True)
    qs.row_dimensions[head].height = 22
    qs.freeze_panes = qs.cell(row=head + 1, column=1)
    r = head + 1
    for it in items:
        _put(qs, r, 1, it.number, bold=True, color=pal["head"],
             align=Alignment(horizontal="center", vertical="top"),
             border=True)
        _put(qs, r, 2, it.question, border=True)
        _put(qs, r, 3, it.reference, size=9, color=_MUTED, border=True)
        _put(qs, r, 4, it.answer, fill=_FILL_IN, border=True)
        d = _put(qs, r, 5, it.answered_on, fill=_FILL_IN, border=True,
                 align=Alignment(horizontal="center", vertical="top"))
        d.number_format = "DD MMM YYYY"
        # No height is set on these rows: Excel then grows a row as the
        # answer is typed, which it stops doing for a row given a height.
        r += 1
    _page(qs, landscape=True, footer=ctx["ref"], repeat=head)
    return book.to_bytes()


# ---- the submission pack -----------------------------------------------

def _qty_format(qty):
    """Two decimals unless the quantity really carries a third."""
    return ('#,##0.00' if qty == qty.quantize(Decimal("0.01"))
            else '#,##0.000')


def pack_workbook(t):
    """The offer's current revision as a workbook. Returns bytes.

    The caller decides whether it may be had at all: an offer no signatory
    has cleared is not one to hand out in a form anyone can retype.
    """
    from .tenders import (_heading_text, _is_note, line_money, offer_rate,
                          submission_context)
    ctx = submission_context(t)
    co, site, boq = ctx["co"], ctx["site"], ctx["boq"]
    stack, dual = ctx["stack"], ctx["dual"]
    rate = offer_rate(t)
    ccy = t.currency
    pal = _palette()
    ident = f"{ctx['ref']}  ·  {ctx['rev_label']}  ·  {ctx['issue_date']}"
    book = _Book()

    # -- cover
    ws = book.wb.active
    ws.title = "Cover"
    last = 3
    _widths(ws, [32, 32, 32])
    r = _letterhead(ws, last, co, pal)
    _merge(ws, r, 1, last, ctx["pack_title"].upper(),
           bold=True, size=14, color=pal["head"], align=_LEFT)
    ws.row_dimensions[r].height = 26
    r += 1
    if ctx.get("pack_subtitle"):
        _merge(ws, r, 1, last, ctx["pack_subtitle"], size=10, color=_MUTED,
               align=_LEFT)
        r += 1
    subject = t.title + (f" at {site.name}, Maldives" if site else "")
    _merge(ws, r, 1, last, subject, bold=True, size=12,
           lines=_lines(subject, 70))
    r += 2
    for label, value in (("Prepared for", t.client_name),
                         ("Prepared by", co["legal_name"])):
        _merge(ws, r, 1, last, label, size=8.5, color=_MUTED)
        _merge(ws, r + 1, 1, last, value, bold=True, size=11)
        r += 3

    def table(heads, values):
        nonlocal r
        for i, h in enumerate(heads, start=1):
            _put(ws, r, i, h, bold=True, size=8.5, color=_WHITE,
                 fill=pal["head"], align=_CENTER, border=True)
            _put(ws, r + 1, i, values[i - 1], align=_CENTER, border=True)
        ws.row_dimensions[r + 1].height = 20
        r += 3

    table(("Document ref no.", "Revision", "Date of issue"),
          (ctx["ref"], ctx["rev_label"], ctx["issue_date"]))
    table(("Prepared by (QS)", "Reviewed by", "Approved by"),
          (ctx["prepared_by"], ctx["reviewed_by"], ctx["approved_by"]))

    _merge(ws, r, 1, last, "Company information", bold=True, size=9,
           color=_WHITE, fill=pal["head"], align=_LEFT, border=True)
    r += 1
    for label, value in (("Company name", co["legal_name"]),
                         ("Registered address", co["address"]),
                         ("Registration no.", co["reg_no"]),
                         (ctx["tin_label"], co["tin"])):
        _put(ws, r, 1, label, size=9, color=_MUTED, align=_LEFT, border=True)
        _merge(ws, r, 2, last, value, align=_LEFT, border=True,
               lines=_lines(value, 60))
        r += 1
    r += 1
    about = (
        f"This workbook is the Excel version of proposal {ctx['ref']} "
        f"{ctx['rev_label']}, provided for the client's own workings. The "
        "signed proposal is the offer: where this workbook and the signed "
        "proposal differ, the signed proposal governs. The Summary sheet "
        "carries the figures as offered. On "
        + ("each BOQ's own sheet " if ctx.get("packages")
           else "the Bill of Quantities sheet ")
        + "each amount is its quantity multiplied by its rate, so the sheet "
        "can be worked in.")
    _merge(ws, r, 1, last, about, size=9, color=_AMBER, fill="FFF7E0",
           lines=_lines(about, 105), border=True)
    r += 2
    confid = (
        "This document is confidential and intended solely for the named "
        "client. It may not be reproduced or disclosed to any third party "
        f"without the written consent of {co['legal_name']}.")
    _merge(ws, r, 1, last, confid, size=8, color=_MUTED, italic=True,
           lines=_lines(confid, 115))
    _page(ws, footer=ident)

    # -- summary: the figures as offered, fixed
    sm = book.wb.create_sheet("Summary")
    cols = [10, 62, 22] + ([20] if dual else [])
    last = len(cols)
    _widths(sm, cols)
    _merge(sm, 1, 1, last, "Final Summary", bold=True, size=13, color=_WHITE,
           fill=pal["head"], align=_LEFT)
    sm.row_dimensions[1].height = 24
    strap = (f"{t.title}" + (f"  |  {site.name}" if site else "")
             + f"  |  Client: {t.client_name}")
    _merge(sm, 2, 1, last, strap, size=9, color=_WHITE, fill=pal["band"],
           align=_LEFT)
    _merge(sm, 3, 1, last, f"Ref: {ctx['ref']}  |  Revision: "
           f"{ctx['rev_label']}  |  Date: {ctx['issue_date']}", size=9,
           color=_MUTED, align=_LEFT)
    head = 5
    parts = ctx.get("packages") or []
    heads = ["BOQ no." if parts else "Bill no.", "Description",
             f"Amount ({ccy})"] + (["Amount (USD)"] if dual else [])
    for i, h in enumerate(heads, start=1):
        _put(sm, head, i, h, bold=True, size=9, color=_WHITE,
             fill=pal["head"], align=_CENTER, border=True)
    sm.row_dimensions[head].height = 22
    r = head + 1
    usd = stack.get("usd") or {}

    def money_row(no, text, amount, amount_usd=None, bold=False, fill=None,
                  credit=False):
        nonlocal r
        _put(sm, r, 1, no, align=_CENTER, border=True, bold=bold, fill=fill)
        _put(sm, r, 2, text, border=True, bold=bold, fill=fill)
        figures = [amount] + ([amount_usd] if dual else [])
        for i, v in enumerate(figures, start=3):
            v = Decimal(v or 0).quantize(Decimal("0.01"))
            c = _put(sm, r, i, -v if credit else v, bold=bold, fill=fill,
                     align=_RIGHT, border=True)
            c.number_format = _STACK
        r += 1

    # several BOQs: the grand summary carries each one's total, and each
    # has its own summary below and its own sheet of bills
    for p in parts:
        money_row(f"{p['no']}.00", p["name"], p["amount"], p["amount_usd"])
    for b in ([] if parts else ctx["bills"]):
        money_row(f"{b['no']}.00", b["name"], b["amount"], b["amount_usd"])
    if not ctx["bills"]:
        money_row("", "Priced bill", stack["subtotal"], usd.get("subtotal"))
    money_row("", "Sub total", stack["subtotal"], usd.get("subtotal"),
              bold=True, fill=pal["zebra"])
    if stack["discount"]:
        money_row("", f"Less: {stack['discount_label']}", stack["discount"],
                  usd.get("discount"), credit=True)
        money_row("", "Sub total after discount", stack["after_discount"],
                  usd.get("after_discount"), bold=True, fill=pal["zebra"])
    for p in stack["provisional_items"]:
        money_row("", f"Provisional sum — {p['label']}", p["amount"],
                  p.get("amount_usd"))
    if stack["gst"]:
        money_row("", f"GST at {stack['gst_percent'].normalize():f}%",
                  stack["gst"],
                  usd.get("gst"))
    money_row("", "Grand total" + ("" if dual else f" ({ccy})"),
              stack["grand_total"], usd.get("grand_total"), bold=True,
              fill=pal["soft"])
    r += 1
    _merge(sm, r, 1, last, ctx["value_words"], italic=True, size=9.5,
           lines=_lines(ctx["value_words"], 100))
    r += 1
    if ctx["diverges"]:
        warn = (f"The sub total above is the sum offered; the priced bill "
                f"totals {ccy} {ctx['bill_total_fmt']}.")
        _merge(sm, r, 1, last, warn, size=9, color=_AMBER)
        r += 1
    for p in parts:
        # each BOQ's own summary: its bills, and the total carried above
        r += 1
        _merge(sm, r, 1, last, f"{p['name']} — Summary", bold=True, size=11,
               color=_WHITE, fill=pal["band"], align=_LEFT)
        r += 1
        for i, h in enumerate(["Bill no."] + heads[1:], start=1):
            _put(sm, r, i, h, bold=True, size=9, color=_WHITE,
                 fill=pal["head"], align=_CENTER, border=True)
        r += 1
        for b in p["bills"]:
            money_row(f"{b['pno']}.00", b["name"], b["amount"],
                      b["amount_usd"])
        money_row("", f"Total — {p['name']}", p["amount"], p["amount_usd"],
                  bold=True, fill=pal["soft"])
    _page(sm, footer=ident)

    # -- terms
    tm = book.wb.create_sheet("Terms")
    _widths(tm, [26, 88])
    _merge(tm, 1, 1, 2, "Terms and Conditions", bold=True, size=13,
           color=_WHITE, fill=pal["head"], align=_LEFT)
    tm.row_dimensions[1].height = 24
    _merge(tm, 2, 1, 2, ident, size=9, color=_MUTED, align=_LEFT)
    r = 4
    for k, v in ctx["terms"]:
        _put(tm, r, 1, k, bold=True, size=9.5, color=pal["head"],
             border=True)
        _put(tm, r, 2, v, border=True)
        r += 1
    _page(tm, footer=ident)

    # -- value engineering: how the price came down, and the options
    if ctx.get("ve"):
        _ve_sheet(book, ctx["ve"], pal, ident)

    # -- the bill, live: one sheet, or one for each BOQ of a divided bill
    if boq is not None and parts:
        lines = list(boq.items.all().order_by("sort_order", "id"))
        used = set()
        for p in parts:
            _bill_sheet(book, ctx, t, boq, rate, pal, ident,
                        _heading_text, _is_note, line_money,
                        items=[i for i in lines if i.package_id == p["id"]],
                        sheet=_sheet_name(p["name"], used),
                        title=f"Bill of Quantities — {p['name']}",
                        totals=[p["amount"], p["amount_usd"]])
    elif boq is not None:
        _bill_sheet(book, ctx, t, boq, rate, pal, ident,
                    _heading_text, _is_note, line_money)
    return book.to_bytes()


def _sheet_name(name, used):
    """A sheet name Excel accepts for a BOQ: none of its seven forbidden
    characters, 31 at most, and not one already taken."""
    base = "".join(" " if ch in "[]:*?/\\" else ch for ch in name).strip()
    base = base.strip("'")[:31] or "BOQ"
    out, n = base, 1
    while out.lower() in used:
        n += 1
        tail = f" ({n})"
        out = base[:31 - len(tail)] + tail
    used.add(out.lower())
    return out


def _ve_sheet(book, ve, pal, ident):
    """The value-engineering pages as a sheet: the reconciliation, then each
    option with the lines it changes. Figures as offered — text, not
    formulas: this is the statement of what was proposed, not a working."""
    ws = book.wb.create_sheet("Value engineering")
    last = 9
    _widths(ws, [9, 46, 8, 11, 13, 15, 11, 13, 15])
    _merge(ws, 1, 1, last, "Value Engineering"
           + (" — Reconciliation" if ve["final"] else " Proposal"),
           bold=True, size=13, color=_WHITE, fill=pal["head"], align=_LEFT)
    ws.row_dimensions[1].height = 24
    _merge(ws, 2, 1, last, ident + f"  ·  on offer {ve['base_rev']}  ·  "
           f"amounts in {ve['currency']}, before any discount, provisional "
           "sums and GST", size=9, color=_WHITE, fill=pal["band"],
           align=_LEFT)
    r = 4
    for row in list(ve["rows"]) + list(ve["after"]):
        strong = bool(row.get("strong"))
        _merge(ws, r, 1, 6, row["label"], bold=strong, border=True,
               fill=pal["soft"] if strong else None, align=_LEFT)
        _merge(ws, r, 7, last, row["amount"], bold=strong, border=True,
               fill=pal["soft"] if strong else None, align=_RIGHT)
        r += 1
    r += 1
    for o in ve["options"]:
        _merge(ws, r, 1, 6, f"{o['label']}  {o['title']}  ({o['kind']})",
               bold=True, color=pal["head"], fill=pal["zebra"], border=True,
               align=_LEFT)
        _merge(ws, r, 7, last, f"Saving {ve['currency']} {o['saving']}",
               bold=True, fill=pal["zebra"], border=True, align=_RIGHT)
        r += 1
        for label, text in (("", o["description"]),
                            ("What changes for you: ", o["implication"])):
            if text:
                _merge(ws, r, 1, last, label + text, size=9.5,
                       lines=_lines(label + text, 150), border=True)
                r += 1
        if o["lines"]:
            for i, h in enumerate(("Item", "Description", "Unit", "Qty",
                                   "Rate", "Amount", "New qty", "New rate",
                                   "New amount"), start=1):
                _put(ws, r, i, h, bold=True, size=8.5, color=_MUTED,
                     align=_CENTER, border=True)
            r += 1
            for ln in o["lines"]:
                desc = ln["description"] + (
                    f"\nProposed: {ln['proposed']}" if ln["proposed"] else "")
                _put(ws, r, 1, ln["item_code"], size=9, border=True)
                _put(ws, r, 2, desc, size=9, border=True)
                _put(ws, r, 3, ln["unit"], size=9, border=True)
                for i, v in enumerate((ln["was"]["qty"], ln["was"]["rate"],
                                       ln["was"]["amount"], ln["now"]["qty"],
                                       ln["now"]["rate"],
                                       ln["now"]["amount"]), start=4):
                    _put(ws, r, i, v, size=9, align=_RIGHT, border=True)
                r += 1
        state = ("Your decision:   [  ] Accept     [  ] Decline"
                 if o["state_key"] == "choice" else o["state"])
        _merge(ws, r, 1, last, state, bold=True, size=9.5, border=True,
               align=_LEFT)
        r += 2
    if ve["conditions"]:
        _merge(ws, r, 1, last, "Conditions of the options", bold=True,
               color=pal["head"], align=_LEFT)
        r += 1
        for n, c in enumerate(ve["conditions"], 1):
            _merge(ws, r, 1, last, f"{n}.  {c}", size=9.5,
                   lines=_lines(c, 150))
            r += 1
    _page(ws, landscape=True, footer=ident)


def _bill_sheet(book, ctx, t, boq, rate, pal, ident, heading_text, is_note,
                line_money, items=None, sheet="Bill of Quantities",
                title="Bill of Quantities", totals=None):
    """The priced bill. Quantity and rate are figures; every amount is
    quantity × rate and the total their sum, so a quantity changed in the
    client's workings carries through. `items`, `sheet`, `title` and
    `totals` make it the sheet of one BOQ of a divided bill."""
    split = bool(boq.split_rates)
    dual = rate is not None
    ccy = t.currency
    ws = book.wb.create_sheet(sheet)
    if items is None:
        items = boq.items.all().order_by("sort_order", "id")

    # Item | Description | Unit | Qty | then, per currency, its rate
    # column(s) and its amount.
    legs = (["Material", "Labour"] if split else ["Rate"])
    suffixes = [f" ({ccy})", " (USD)"] if dual else [""]
    cols = [("Item", 9), ("Description", 62 if not (dual and split) else 50),
            ("Unit", 8), ("Qty", 12)]
    groups = []                 # [(rate columns, amount column)]
    for sfx in suffixes:
        first = len(cols) + 1
        cols += [(f"{leg}{sfx}", 14) for leg in legs]
        cols.append((f"Amount{sfx}", 17))
        groups.append((list(range(first, first + len(legs))), len(cols)))
    last = len(cols)
    _widths(ws, [w for _, w in cols])

    _merge(ws, 1, 1, last, title, bold=True, size=13,
           color=_WHITE, fill=pal["head"], align=_LEFT)
    ws.row_dimensions[1].height = 24
    _merge(ws, 2, 1, last, ident + "  ·  " + (
        "offered in MVR, with the USD amounts beside them" if dual
        else f"all amounts in {ccy}"), size=9, color=_WHITE,
        fill=pal["band"], align=_LEFT)
    head = 4
    for i, (title, _) in enumerate(cols, start=1):
        _put(ws, head, i, title, bold=True, size=9, color=_WHITE,
             fill=pal["head"], align=_CENTER, border=True)
    ws.row_dimensions[head].height = 24
    ws.freeze_panes = ws.cell(row=head + 1, column=1)

    r = first_row = head + 1
    for it in items:
        if it.is_heading and not is_note(it):
            _merge(ws, r, 1, last, heading_text(it), bold=True,
                   color=pal["head"], fill=pal["soft"], align=_LEFT,
                   border=True)
            r += 1
            continue
        note = is_note(it)
        _put(ws, r, 1, it.item_code, size=9, border=True)
        tag = ((ctx.get("ve") or {}).get("tags") or {}).get(it.id)
        _put(ws, r, 2, it.description + (f"  [{tag}]" if tag else ""),
             border=True, italic=note, color=_MUTED if note else _INK)
        for i in range(3, last + 1):
            ws.cell(row=r, column=i).border = _BORDER
        if note:
            r += 1
            continue
        _put(ws, r, 3, it.unit, border=True,
             align=Alignment(horizontal="center", vertical="top"))
        if it.qty is not None:
            q = ws.cell(row=r, column=4, value=it.qty)
            q.font = _FIGURE
            q.number_format = _qty_format(it.qty)
            q.alignment = _NUM_TOP
        # this line's rates and amount, once per currency
        m = line_money(it, rate) if dual else None
        if dual:
            sets = [([m["material"], m["labour"]] if split else [m["rate"]],
                     m["amount"]),
                    ([it.rate_supply, it.rate_install] if split
                     else [it.rate_total], it.amount)]
        else:
            sets = [([it.rate_supply, it.rate_install] if split
                     else [it.rate_total], it.amount)]
        priced = it.rate_supply is not None or it.rate_install is not None
        for (rate_cols, amt_col), (rates, amount) in zip(groups, sets):
            a = ws.cell(row=r, column=amt_col)
            a.font = _FIGURE
            a.alignment = _NUM_TOP
            a.number_format = _MONEY
            if it.price_note:
                # "By client", "Included": said where the money would be
                _put(ws, r, amt_col, it.price_note_label, size=9,
                     color=_MUTED, align=_NUM_TOP, border=True, italic=True)
                continue
            if it.is_discount:
                a.value = amount                 # a credit, not qty × rate
                continue
            if not priced and it.qty is None:
                continue
            if priced:
                for col, v in zip(rate_cols, rates):
                    if v is None:
                        continue
                    c = ws.cell(row=r, column=col, value=v)
                    c.font = _FIGURE
                    c.number_format = _RATE
                    c.alignment = _NUM_TOP
            q_ref = f"D{r}"
            letters = [f"{get_column_letter(c)}{r}" for c in rate_cols]
            expr = (f"{q_ref}*{letters[0]}" if len(letters) == 1
                    else f"{q_ref}*({'+'.join(letters)})")
            book.formula(ws, r, amt_col, expr, amount)
        r += 1

    end = max(r - 1, first_row)
    _merge(ws, r, 1, 4, "Total", bold=True, fill=pal["soft"], border=True,
           align=Alignment(horizontal="right", vertical="center"))
    if totals is None:
        totals = [ctx["bill_total"]]
        if dual:
            totals.append(sum((b["amount_usd"] for b in ctx["bills"]),
                              Decimal("0")))
    for i in range(5, last + 1):
        ws.cell(row=r, column=i).border = _BORDER
        ws.cell(row=r, column=i).fill = PatternFill("solid",
                                                    fgColor=pal["soft"])
    for (_, amt_col), total in zip(groups, totals):
        L = get_column_letter(amt_col)
        c = book.formula(ws, r, amt_col, f"SUM({L}{first_row}:{L}{end})",
                         total)
        c.font = Font(name=_FACE, bold=True, size=10, color=_INK)
        c.number_format = _RATE
        c.alignment = Alignment(horizontal="right", vertical="center")
    ws.row_dimensions[r].height = 20
    _page(ws, landscape=True, footer=ident, repeat=head)
