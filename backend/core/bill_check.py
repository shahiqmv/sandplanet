"""Check a tender's bill for what does not add up — the focus list.

A bill of several hundred lines is priced line by line, and nobody has the
time to hold the lines against each other: the plaster against the walls it
covers, the tile bed a preamble says is "measured separately" against the
bill it was supposed to be measured in, a grille priced at four times the fan
it serves. Those are where an offer is too dear, or where it leaves us
carrying work nobody measured — and they are the first thing wanted when a
client asks for a value-engineered price (owner 2026-12-03).

Two layers fill the list:

  * RULES — certain, instant and free: a rate with no quantity, a quantity
    with no price, a line priced under its own cost, a big line with no cost
    behind it. Read from the bill every time the list is opened.
  * THE READING — Claude reads the whole bill once, cross-checks related
    quantities, looks for scope measured nowhere, rates out of line and
    specifications heavier than their use, and may look up what the company
    has paid and what it has offered before. Each point comes with its
    working shown.

A flag changes nothing by itself. The QS accepts it, dismisses it, or puts
it to the client as a tender query. The reading can only test the bill
against itself — it finds disagreements, not which figure is right — and the
screen says so.

The Claude call follows core/report_ask.py: ANTHROPIC_API_KEY from the
environment, the model from the `bill_check_model` company parameter, a
manual tool loop, and a background thread because a long bill takes minutes.
"""
import json
import logging
import os
import threading
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from . import tenders as svc

log = logging.getLogger("bill_check")

DEFAULT_MODEL = "claude-opus-5-5"
_MAX_OUTPUT_TOKENS = 16000
_MAX_STEPS = 14            # lookups before the model must answer
_STALE_MINUTES = 20
_MAX_LINES = 2500          # a bill longer than this is checked in parts
# Anthropic first-party list price, USD per million tokens.
_PRICES = {
    "claude-opus-5-5": (Decimal("4"), Decimal("20")),
    "claude-opus-5": (Decimal("5"), Decimal("25")),
    "claude-sonnet-5-5": (Decimal("2"), Decimal("10")),
    "claude-sonnet-5": (Decimal("2"), Decimal("10")),
    "claude-fable-5-1": (Decimal("10"), Decimal("50")),
}
ZERO = Decimal("0")
CENT = Decimal("0.01")
# How much of the bill's money the "where the money is" list covers, and the
# most lines it will show to do it.
TOP_SHARE = Decimal("0.80")
TOP_MAX = 25


class CheckError(Exception):
    """A reason the check cannot run, in words for the screen."""


def model_name():
    from .models import CompanyParameter
    try:
        v = CompanyParameter.objects.get(key="bill_check_model").value
        return (v or "").strip() or DEFAULT_MODEL
    except CompanyParameter.DoesNotExist:
        return DEFAULT_MODEL


# ---- the bill, as the check reads it ------------------------------------

def bill_items(t):
    boq = svc.boq_for(t)
    if boq is None:
        return None, []
    return boq, list(boq.items.all().order_by("sort_order", "id"))


def _priced(i):
    return bool(i.rate_total)


def _real(i):
    return not i.is_heading and not i.is_discount


def _unit_cost(i):
    """Material and labour cost of one unit, or None where neither was
    worked."""
    if not i.is_costed:
        return None
    return (i.unit_cost or ZERO) + (i.labour_cost or ZERO)


def _q2(v):
    return Decimal(v or 0).quantize(CENT)


def _line(i):
    """A line as a flag keeps it: enough to read without opening the bill."""
    return {"id": i.id, "item_code": i.item_code, "section": i.section,
            "description": (i.description or "")[:200], "unit": i.unit,
            "qty": svc._s(i.qty), "rate": svc._s(i.rate_total),
            "amount": str(_q2(i.amount))}


def money_map(t, items=None):
    """Where the money is: the bills by size, and the fewest lines that
    carry most of the offer. Read live from the bill."""
    from .commercial import bill_summary
    boq, items = (svc.boq_for(t), items) if items is not None \
        else bill_items(t)
    real = [i for i in items if _real(i) and (i.amount or ZERO) > 0]
    total = sum((i.amount for i in real), ZERO)
    # A bill divided into several BOQs: each bill and each line says which
    # it is in, and the bills are counted over the whole offer.
    part = (dict(boq.packages.values_list("id", "name"))
            if boq is not None else {})
    top, run = [], ZERO
    for i in sorted(real, key=lambda x: x.amount, reverse=True):
        if total <= 0 or len(top) >= TOP_MAX or run / total >= TOP_SHARE:
            break
        run += i.amount
        cost = i.cost_amount
        top.append({
            **_line(i),
            "boq": part.get(i.package_id, ""),
            "share": float((i.amount / total * 100).quantize(Decimal("0.1"))),
            "cum_share": float((run / total * 100).quantize(Decimal("0.1"))),
            "costed": cost is not None,
            "cost": str(_q2(cost)) if cost is not None else None,
            "markup_percent": (float(((i.amount - cost) / cost * 100)
                                     .quantize(Decimal("0.1")))
                               if cost else None)})
    bills = [{"no": n,
              "name": (f"{part[b['package']]} — {b['name']}"
                       if b.get("package") in part else b["name"]),
              "boq": part.get(b.get("package"), ""),
              "lines": b["lines"],
              "first_id": b["first_id"], "amount": str(_q2(b["amount"])),
              "share": (float((b["amount"] / total * 100)
                              .quantize(Decimal("0.1"))) if total else 0)}
             for n, b in enumerate(bill_summary(items), 1)]
    bills.sort(key=lambda b: Decimal(b["amount"]), reverse=True)
    # where the money is, BOQ by BOQ — in the order of the bill
    boqs = []
    for pid, name in part.items():
        mine = [i for i in real if i.package_id == pid]
        amount = sum((i.amount for i in mine), ZERO)
        boqs.append({"name": name, "lines": len(mine),
                     "amount": str(_q2(amount)),
                     "share": (float((amount / total * 100)
                                     .quantize(Decimal("0.1")))
                               if total else 0)})
    return {"currency": boq.currency if boq is not None else "USD",
            "total": str(_q2(total)), "priced_lines": len(real),
            "bills": bills, "top": top, "boqs": boqs,
            "top_share": float((run / total * 100).quantize(Decimal("0.1")))
            if total else 0}


# ---- the rules -----------------------------------------------------------

def rule_specs(items):
    """What the plain rules find on the bill as it stands. One flag per
    rule, listing its lines: forty separate flags for forty rate-only lines
    would bury the list."""
    real = [i for i in items if _real(i)]
    specs = []

    def n_lines(n):
        return f"{n} line{'' if n == 1 else 's'}"

    no_qty = [i for i in real if _priced(i) and not i.qty
              and not i.price_note]
    if no_qty:
        would = sum((i.rate_total for i in no_qty), ZERO)
        specs.append({
            "key": "NO_QTY", "kind": "NO_QTY", "effect": "QUERY",
            "confidence": "HIGH",
            "title": f"{n_lines(len(no_qty))} with a rate and no quantity",
            "working": (
                "Each of these is priced but adds nothing to the total, "
                "because it has no quantity. Either the quantity was missed, "
                "or the line is meant as a rate only."),
            "settle": (
                "Enter the quantity where one was meant. Where the line is a "
                "rate only, or is covered elsewhere, mark it Included, By "
                "client or N/A so the offer says so."),
            "items": no_qty, "amount": would,
            "amount_basis": "the rates added up, as if each were one unit"})

    no_rate = [i for i in real if i.qty and not _priced(i)
               and not i.price_note]
    if no_rate:
        specs.append({
            "key": "NO_RATE", "kind": "NO_RATE", "effect": "RISK",
            "confidence": "HIGH",
            "title": f"{n_lines(len(no_rate))} with a quantity and no price",
            "working": (
                "Each of these has a quantity and no rate, and no note to "
                "say why. As it stands the offer gives them for nothing."),
            "settle": (
                "Price them, or mark each Included, By client, N/A or "
                "Excluded."),
            "items": no_rate, "amount": None, "amount_basis": ""})

    below = [i for i in real if _priced(i) and _unit_cost(i) is not None
             and i.rate_total < _unit_cost(i)]
    if below:
        short = sum(((_unit_cost(i) - i.rate_total) * (i.qty or ZERO)
                     for i in below), ZERO)
        specs.append({
            "key": "BELOW_COST", "kind": "BELOW_COST", "effect": "RISK",
            "confidence": "HIGH",
            "title": f"{n_lines(len(below))} priced under cost",
            "working": (
                "The rate on each of these is lower than the cost entered "
                "behind it (material and labour together)."),
            "settle": (
                "Check the cost and the rate. If the line is deliberately "
                "sold under cost, dismiss this with the reason."),
            "items": below, "amount": short,
            "amount_basis": "cost less rate, times the quantity"})

    # The lines that carry most of the money, with nothing behind the rate.
    money = [i for i in real if (i.amount or ZERO) > 0]
    total = sum((i.amount for i in money), ZERO)
    big, run = [], ZERO
    for i in sorted(money, key=lambda x: x.amount, reverse=True):
        if total <= 0 or len(big) >= TOP_MAX or run / total >= TOP_SHARE:
            break
        run += i.amount
        big.append(i)
    blind = [i for i in big if not i.is_costed]
    if blind and total > 0:
        worth = sum((i.amount for i in blind), ZERO)
        share = (worth / total * 100).quantize(Decimal("0.1"))
        specs.append({
            "key": "NO_COST", "kind": "NO_COST", "effect": "QUERY",
            "confidence": "HIGH",
            "title": (f"{len(blind)} of the {len(big)} biggest lines "
                      f"{'has' if len(blind) == 1 else 'have'} no cost "
                      "behind the rate"),
            "working": (
                f"These lines are {share}% of the bill and carry a rate with "
                "no cost entered, so the margin on them cannot be seen and "
                "nothing can be said about where a saving would come from."),
            "settle": (
                "Enter the cost on each, from its working or a supplier's "
                "quote."),
            "items": blind, "amount": worth,
            "amount_basis": "the amount of the lines with no cost"})
    return specs


def sync_rules(t, items=None):
    """Bring the rule flags in line with the bill as it stands.

    A rule's flag is found again by its key, so what was decided on it
    stays. A decided flag is opened again only when the rule now finds a
    line it had not found when the decision was made."""
    from .models import TenderFlag
    if items is None:
        _boq, items = bill_items(t)
    specs = {s["key"]: s for s in rule_specs(items)}
    have = {f.key: f for f in t.flags.filter(source="RULE")}
    for key, s in specs.items():
        ids = [i.id for i in s["items"]]
        fields = {"kind": s["kind"], "effect": s["effect"],
                  "confidence": s["confidence"], "title": s["title"][:200],
                  "working": s["working"], "settle": s["settle"],
                  "item_ids": ids, "lines": [_line(i) for i in s["items"]],
                  "amount": (_q2(s["amount"]) if s["amount"] is not None
                             else None),
                  "amount_basis": s["amount_basis"]}
        f = have.get(key)
        if f is None:
            TenderFlag.objects.create(tender=t, source="RULE", key=key,
                                      **fields)
            continue
        if f.status != "OPEN" and set(ids) - set(f.item_ids or []):
            f.status = "OPEN"
        for k, v in fields.items():
            setattr(f, k, v)
        f.save()
    for key, f in have.items():
        # The bill no longer has the fault. An open flag has nothing left to
        # say; a decided one stays as the record of the decision.
        if key not in specs and f.status == "OPEN":
            f.delete()


# ---- what Claude is given -------------------------------------------------

_SYSTEM = """You are checking a priced bill of quantities for the estimating \
team of Sand Planet, a building and marine contractor in the Maldives that \
works mostly on resort islands. The bill is a tender the team has priced or \
is pricing. Its descriptions and most of its quantities came from the \
client's consultant; the rates, and the costs behind them, are ours.

The team wants to know where this bill does not add up — before the offer \
goes out, and again when a client asks for a value-engineered price. A \
quantity surveyor will read every point you raise, re-measure or re-price \
what it points at, and decide. They are experienced. What they lack is the \
time to hold several hundred lines against each other. So the useful result \
is a short list of specific points, each one checkable in a minute from the \
figures you show — not advice about estimating in general.

What to look for
- Quantities that disagree with related quantities elsewhere in the bill. \
Finishes follow the surfaces they cover: plaster and paint follow the faces \
of the walls, floor finishes and screeds follow the floor area, ceilings \
follow the floors, formwork and reinforcement follow the concrete, fittings \
follow the number of rooms. Work out what one figure implies for another and \
compare them.
- Work that a description or a preamble calls for and that is measured \
nowhere, or measured for much less than the work it serves — a preamble \
saying something is "measured separately" with no such line; waterproofing \
described for floors and walls with only the floor area measured.
- Rates out of line with their neighbours or with what the item is: the \
same item priced differently with no reason in the description, an accessory \
that costs more than the thing it serves, a rate that looks like a slipped \
decimal point, a markup far from the rest of the bill's.
- A specification heavier than its use — capacity, grade, thickness, brand — \
where a lighter one would do the same job. Say plainly that this is a rule \
of thumb for the engineer to confirm.
- Units that do not fit the item.

The system already lists, by rule, every line with a rate and no quantity, \
every line with a quantity and no price, and every line priced under its \
cost. Do not repeat those as lists. Raise one of them only where you have a \
specific reason beyond the rule — for instance a missing quantity that the \
rest of the bill lets you work out.

How to judge
- You have the bill and no drawings. You can show that two figures \
disagree; you usually cannot say which is right. Say what disagrees, what \
would have to be true for the bill to be right as it stands, and what the \
QS should measure or ask to settle it.
- Show the working with the actual figures and item references, so it can \
be checked without opening anything else. Do the arithmetic carefully and \
check it before you write it down: one wrong sum and the QS stops trusting \
the list.
- Put a money figure on a point where the bill lets you — the quantity in \
doubt times the line's own rate — and say how you got it. Leave the amount \
empty rather than guess.
- Raise a point only if a competent QS would want to look at it. A bill of \
a few hundred lines usually gives somewhere between a handful and twenty. \
Rounding differences, wording and layout are not worth a flag, and a bill \
that is sound should get a short list.
- Direction. SAVING: putting it right would lower the offer — an \
over-measured quantity, a heavy specification, a high rate. These are the \
material for a value-engineered price. RISK: putting it right would cost \
us — work under-measured or measured nowhere, a rate too low. QUERY: it \
needs clearing up and you cannot tell which way it falls.
- Confidence. HIGH: the bill's own figures show an inconsistency. MEDIUM: \
likely, and it rests on an assumption you state. LOW: worth a glance.

Evidence on prices
You have two lookups. price_lookup searches what the company has actually \
been quoted and has bought — supplier, date, unit price. past_offers \
searches the rates the company has offered for similar items on its other \
tenders and projects. Use them for the lines that carry real money where a \
rate or a cost looks out of line, a dozen lookups at most; a search is a few \
plain words ("vinyl flooring", "13mm plaster"), and many will find nothing. \
Prices in the Maldives are well above mainland prices because nearly \
everything is imported and shipped on to the island, so do not judge a rate \
against prices you remember from elsewhere. Without evidence from the bill \
itself or from a lookup, do not flag a rate as too high or too low.

Also say, briefly, what you tested and found to agree. The QS needs to know \
what has been covered as much as what is wrong.

Each line of the bill is given with its id as #123. Name the lines a point \
rests on by those ids. Where a point would be put to the client, write the \
question as the client's consultant can answer it, with no mention of our \
costs or margins; leave it empty where the matter is ours alone."""

_FORMAT = {
    "type": "object", "additionalProperties": False,
    "required": ["summary", "sound", "flags"],
    "properties": {
        "summary": {"type": "string",
                    "description": "Two or three sentences: what kind of "
                                   "bill this is and how it stands."},
        "sound": {"type": "array", "items": {"type": "string"},
                  "description": "Checks that were made and agreed, one "
                                 "short line each."},
        "flags": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["kind", "effect", "confidence", "title", "working",
                         "settle", "line_ids", "amount", "amount_basis",
                         "question"],
            "properties": {
                "kind": {"type": "string",
                         "enum": ["QUANTITY", "SCOPE", "RATE", "SPEC",
                                  "UNIT", "OTHER"]},
                "effect": {"type": "string",
                           "enum": ["SAVING", "RISK", "QUERY"]},
                "confidence": {"type": "string",
                               "enum": ["HIGH", "MEDIUM", "LOW"]},
                "title": {"type": "string",
                          "description": "One line a QS reads at a glance."},
                "working": {"type": "string",
                            "description": "The figures and the arithmetic."},
                "settle": {"type": "string",
                           "description": "What to measure, check or ask."},
                "line_ids": {"type": "array", "items": {"type": "integer"}},
                "amount": {"type": "string",
                           "description": "The money that rides on it, in "
                                          "the bill's currency, digits "
                                          "only; empty if it cannot be "
                                          "worked out from the bill."},
                "amount_basis": {"type": "string",
                                 "description": "How the amount was reached; "
                                                "empty with no amount."},
                "question": {"type": "string",
                             "description": "The point as a question to the "
                                            "client; empty if it is an "
                                            "internal matter."}}}},
    },
}


def _tool(name, description, props, required):
    return {"name": name, "description": description, "strict": True,
            "input_schema": {"type": "object", "properties": props,
                             "required": required,
                             "additionalProperties": False}}


TOOLS = [
    _tool("price_lookup",
          "What the company has been quoted and has bought: lines of "
          "suppliers' quotations on purchase requests, and lines of import "
          "orders with their landed cost in MVR where the goods have "
          "arrived. Every word of the search must be found in the "
          "supplier's wording, the catalogue description or the vendor's "
          "name, so keep it to two or three plain words.",
          {"search": {"type": "string"}}, ["search"]),
    _tool("past_offers",
          "Rates the company has offered for similar items on its other "
          "tenders and on its projects' bills: where, the description, "
          "unit, quantity, rate, and the cost behind the rate where one was "
          "entered. Every word of the search must be found in the line's "
          "description.",
          {"search": {"type": "string"}}, ["search"]),
]


def _n(v, places="0.01"):
    if v is None:
        return ""
    return f"{Decimal(v).quantize(Decimal(places)):,}"


def bill_text(t, items):
    """The bill as the model reads it: every line in order, the headings
    and preamble notes between them, each priced line with its id."""
    boq = svc.boq_for(t)
    ccy = boq.currency if boq is not None else t.currency
    out = [f"TENDER {t.document.ref} — {t.title}",
           f"Client: {t.client_name}. Site: {t.document.site.name}.",
           f"Scope as recorded: {t.scope or 'not recorded'}",
           f"The bill is priced in {ccy}. Columns after the description: "
           "unit | qty | material rate | labour rate | amount | our cost "
           "per unit (material + labour) where one was entered.", ""]
    last_bill = None
    # A bill divided into several BOQs (FOH, BOH, MEP): each is announced,
    # because two of them may each hold a "Bill No. 1" of the same name.
    part = (dict(boq.packages.values_list("id", "name"))
            if boq is not None else {})
    last_boq = None
    for i in items:
        if part and i.package_id != last_boq:
            last_boq, last_bill = i.package_id, None
            out.append(f"########## BOQ: {part.get(i.package_id, '—')} "
                       "##########")
        bill = (i.section or "").strip()
        if bill and bill != last_bill and not i.is_heading:
            out.append(f"===== BILL: {bill} =====")
            last_bill = bill
        code = f"{i.item_code} " if i.item_code else ""
        desc = " ".join((i.description or "").split())
        if i.is_heading:
            out.append(f"-- {code}{i.section or desc}"
                       + (f" — {desc}" if i.section and desc
                          and desc != i.section else ""))
            continue
        if i.is_discount:
            out.append(f"#{i.id} {code}{desc} | DISCOUNT | "
                       f"{_n(i.amount)}")
            continue
        if not _priced(i) and not i.qty and not i.price_note:
            out.append(f"   note: {code}{desc}")       # a preamble line
            continue
        cost = _unit_cost(i)
        said = f" [{i.price_note_label}]" if i.price_note else ""
        out.append(
            f"#{i.id} {code}{desc}{said} | {i.unit or '-'} | "
            f"{_n(i.qty, '0.001') if i.qty is not None else 'NO QTY'} | "
            f"{_n(i.rate_supply) or '-'} | {_n(i.rate_install) or '-'} | "
            f"{_n(i.amount) if i.amount else '-'} | "
            f"{_n(cost) if cost is not None else '-'}")
    return "\n".join(out)


def _decided_text(t):
    """What has already been looked at, so a second reading does not raise
    it again."""
    rows = t.flags.filter(source="CLAUDE").exclude(status="OPEN")
    if not rows:
        return ""
    lines = [f"- {f.title} ({f.get_status_display().lower()}"
             f"{': ' + f.note if f.note else ''})" for f in rows]
    return ("\n\nPoints already reviewed by the QS on an earlier reading — "
            "do not raise these again unless the bill's figures have "
            "changed since:\n" + "\n".join(lines))


class Tools:
    """The lookups the model may make. They read; nothing else."""

    def __init__(self, tender):
        self.tender = tender

    def call(self, name, args):
        fn = {"price_lookup": self.price_lookup,
              "past_offers": self.past_offers}.get(name)
        if fn is None:
            raise CheckError(f"There is no tool called {name}.")
        return fn((args.get("search") or "").strip())

    def price_lookup(self, q):
        from . import price_help as ph
        got = ph.search(q, limit=12)
        rows = [{"date": str(r["date"] or ""), "what": r["description"],
                 "unit": r["unit"], "qty": svc._s(r["qty"]),
                 "price": svc._s(r["price"]), "currency": r["currency"],
                 "plus_gst": r["plus_gst"], "supplier": r["supplier"],
                 "state": r["state"],
                 "landed_mvr_per_unit": svc._s(r["landed_mvr"])}
                for r in got["results"]]
        return json.dumps({"found": got["total"], "rows": rows})

    def past_offers(self, q):
        found, rows = past_offer_rows(self.tender, q)
        return json.dumps({"found": found, "rows": rows})


def past_offer_rows(tender, q, limit=15):
    """Rates the company has offered for items like `q` on its other
    tenders and its projects' bills — never this tender's own. Returns
    (how many match, the newest of them)."""
    from . import price_help as ph
    from .models import BoqItem
    ws = ph.words(q)
    if not ws or len("".join(ws)) < 3:
        return 0, []
    qs = (BoqItem.objects.filter(is_heading=False, is_discount=False)
          .exclude(boq__tender=tender)
          .exclude(rate_supply__isnull=True, rate_install__isnull=True)
          .select_related("boq__tender__document", "boq__project"))
    for w in ws:
        qs = qs.filter(description__icontains=w)
    rows = []
    for i in qs.order_by("-id")[:limit]:
        boq = i.boq
        if boq.tender_id:
            d = boq.tender.document
            where = f"{d.ref} ({d.status.lower()})"
        elif boq.project_id:
            where = f"project {boq.project.code} (awarded)"
        else:
            where = ""
        cost = _unit_cost(i)
        rows.append({"where": where, "what": (i.description or "")[:160],
                     "unit": i.unit, "qty": svc._s(i.qty),
                     "rate": svc._s(i.rate_total),
                     "currency": boq.currency,
                     "cost_per_unit": svc._s(cost)})
    return qs.count(), rows


def _client():
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise CheckError("The bill check needs an ANTHROPIC_API_KEY — ask "
                         "the administrator to set it in the server "
                         "environment.")
    try:
        import anthropic
    except ImportError:                          # pragma: no cover - env dep
        raise CheckError("The anthropic SDK isn't installed on the server.")
    return anthropic.Anthropic(api_key=key)


def _request(client, model, messages):
    """One model turn. Isolated so tests can stand in for the model."""
    with client.beta.messages.stream(
            model=model, max_tokens=_MAX_OUTPUT_TOKENS, system=_SYSTEM,
            thinking={"type": "adaptive"},
            output_config={"effort": "high",
                           "format": {"type": "json_schema",
                                      "schema": _FORMAT}},
            tools=TOOLS,
            # A policy decline reruns on a substitute model rather than
            # leaving the QS with nothing.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=messages) as stream:
        return stream.get_final_message()


def _dump(block):
    if hasattr(block, "model_dump"):
        return block.model_dump(mode="json", exclude_none=True)
    return dict(block) if isinstance(block, dict) else dict(vars(block))


def _read(client, model, tender, text, steps):
    """Drive the lookups to a finished reading. Returns (result, usage)."""
    tools = Tools(tender)
    usage = {"input": 0, "output": 0, "model": model}
    messages = [{"role": "user", "content": [
        # The bill is cached: every lookup round reads it again.
        {"type": "text", "text": text,
         "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": "Check this bill."}]}]
    for _ in range(_MAX_STEPS + 1):
        msg = _request(client, model, messages)
        u = msg.usage
        usage["input"] += ((u.input_tokens or 0)
                           + (getattr(u, "cache_creation_input_tokens", 0) or 0)
                           + (getattr(u, "cache_read_input_tokens", 0) or 0))
        usage["output"] += u.output_tokens or 0
        usage["model"] = msg.model or model
        content = [_dump(b) for b in msg.content]
        messages.append({"role": "assistant", "content": content})
        if msg.stop_reason == "refusal":
            raise CheckError("The model declined to read this bill.")
        if msg.stop_reason == "max_tokens":
            raise CheckError("The reading ran too long to finish. Check the "
                             "bill again; if it happens twice, tell the "
                             "administrator.")
        calls = [b for b in content if b.get("type") == "tool_use"]
        if not calls:
            body = "".join(b.get("text", "") for b in content
                           if b.get("type") == "text")
            try:
                return json.loads(body), usage
            except ValueError:
                raise CheckError("The model returned no readable result.")
        results = []
        for c in calls:
            args = c.get("input") or {}
            step = {"tool": c["name"], "search": args.get("search", "")}
            try:
                out = tools.call(c["name"], dict(args))
                step["found"] = json.loads(out).get("found", 0)
                results.append({"type": "tool_result",
                                "tool_use_id": c["id"], "content": out})
            except CheckError as e:
                step["error"] = str(e)
                results.append({"type": "tool_result",
                                "tool_use_id": c["id"], "content": str(e),
                                "is_error": True})
            except Exception as e:               # a lookup that broke
                log.exception("bill_check tool %s failed", c["name"])
                step["error"] = f"failed: {e}"
                results.append({"type": "tool_result",
                                "tool_use_id": c["id"],
                                "content": f"The lookup failed: {e}",
                                "is_error": True})
            steps.append(step)
        messages.append({"role": "user", "content": results})
    raise CheckError("The reading made more lookups than one check allows. "
                     "Check the bill again.")


def _cost(usage):
    price_in, price_out = _PRICES.get(usage.get("model") or "",
                                      _PRICES[DEFAULT_MODEL])
    return ((Decimal(usage["input"]) * price_in
             + Decimal(usage["output"]) * price_out)
            / Decimal(1_000_000)).quantize(Decimal("0.0001"))


def estimate(t, items=None):
    """What a reading of this bill would cost, shown before the button is
    pressed. The bill is read once and again on each lookup round at the
    cached price, so the input is taken at about twice its size."""
    if items is None:
        _boq, items = bill_items(t)
    model = model_name()
    tokens = len(bill_text(t, items)) // 4 + 2500     # the bill + the brief
    price_in, price_out = _PRICES.get(model, _PRICES[DEFAULT_MODEL])
    usd = (Decimal(tokens * 2) * price_in + Decimal(12000) * price_out) \
        / Decimal(1_000_000)
    return {"lines": sum(1 for i in items if _real(i)),
            "approx_usd": str(usd.quantize(CENT)), "model": model}


# ---- the record ----------------------------------------------------------

def start(t, actor, background=True):
    """Open a check record and run it. Returns (check, error)."""
    from .audit import audit
    from .models import TenderBillCheck
    running = t.bill_checks.filter(status="RUNNING", kind="READING").first()
    if running and not is_stale(running):
        return None, "The bill is already being checked."
    _boq, items = bill_items(t)
    n = sum(1 for i in items if _real(i) and (_priced(i) or i.qty))
    if not n:
        return None, ("There is no bill to check yet — capture or enter it "
                      "under Bill of quantities first.")
    if n > _MAX_LINES:
        return None, (f"This bill has {n} lines, more than one check reads. "
                      "Tell the administrator.")
    rev = t.document.current_revision
    c = TenderBillCheck.objects.create(
        tender=t, status="RUNNING", model=model_name(), started_by=actor,
        rev_label=rev.rev_label if rev else "", lines_read=n)
    audit("tender", t.id, "TENDER_BILL_CHECK_STARTED", actor=actor,
          detail={"ref": t.document.ref, "check": c.id, "lines": n})
    from django.conf import settings
    if background and not getattr(settings, "TESTING", False):
        threading.Thread(target=run, args=(c.id, True), daemon=True).start()
    else:
        run(c.id, False)
        c.refresh_from_db()
    return c, None


def run(check_id, own_thread=True):
    """The whole reading. Every outcome lands on the record."""
    from django.db import close_old_connections

    from .models import TenderBillCheck
    if own_thread:
        close_old_connections()
    c = TenderBillCheck.objects.select_related("tender__document").get(
        pk=check_id)
    t = c.tender
    steps = []
    try:
        _boq, items = bill_items(t)
        text = bill_text(t, items) + _decided_text(t)
        data, usage = _read(_client(), c.model, t, text, steps)
        c.input_tokens = usage["input"]
        c.output_tokens = usage["output"]
        c.model = usage.get("model") or c.model
        c.cost_usd = _cost(usage)
        c.summary = (data.get("summary") or "").strip()
        c.sound = [s for s in (data.get("sound") or []) if s][:40]
        c.status = "DONE"
        keep(c, data.get("flags") or [], items)
    except CheckError as e:
        c.status, c.error = "FAILED", str(e)
    except Exception as e:                       # never leave it RUNNING
        log.exception("Bill check %s failed", check_id)
        c.status, c.error = "FAILED", f"The check failed: {e}"
    c.steps = steps
    c.finished_at = timezone.now()
    c.save()
    if own_thread:
        close_old_connections()


def _amount(v):
    """The model's money figure, or None. It is asked for digits; commas
    and a currency word are forgiven, anything else is no figure."""
    s = "".join(ch for ch in str(v or "") if ch.isdigit() or ch in ".-")
    if not s:
        return None
    try:
        d = Decimal(s).quantize(CENT)
    except (InvalidOperation, ValueError):
        return None
    return d if abs(d) < Decimal("1e11") else None


def keep(check, flags, items):
    """Write the reading's points as flags. The open flags of an earlier
    reading give way to this one's; what a person has accepted or dismissed
    is theirs and stays."""
    from django.db import transaction

    from .models import TenderFlag
    t = check.tender
    by_id = {i.id: i for i in items}
    kinds = {"QUANTITY", "SCOPE", "RATE", "SPEC", "UNIT", "OTHER"}
    rows = []
    for f in flags[:60]:
        title = (f.get("title") or "").strip()
        if not title:
            continue
        ids = [i for i in (f.get("line_ids") or []) if i in by_id]
        amount = _amount(f.get("amount"))
        rows.append(TenderFlag(
            tender=t, bill_check=check, source="CLAUDE",
            kind=f.get("kind") if f.get("kind") in kinds else "OTHER",
            effect=(f.get("effect") if f.get("effect")
                    in ("SAVING", "RISK", "QUERY") else "QUERY"),
            confidence=(f.get("confidence") if f.get("confidence")
                        in ("HIGH", "MEDIUM", "LOW") else ""),
            title=title[:200], working=(f.get("working") or "").strip(),
            settle=(f.get("settle") or "").strip(),
            item_ids=ids, lines=[_line(by_id[i]) for i in ids],
            amount=amount,
            amount_basis=((f.get("amount_basis") or "").strip()[:200]
                          if amount is not None else ""),
            question=(f.get("question") or "").strip()))
    # Out with the old and in with the new together, so a reading that
    # breaks half way leaves the list as it was.
    with transaction.atomic():
        t.flags.filter(source="CLAUDE", status="OPEN").delete()
        TenderFlag.objects.bulk_create(rows)
    return len(rows)


def is_stale(c):
    return (c.status == "RUNNING" and c.started_at
            < timezone.now() - timezone.timedelta(minutes=_STALE_MINUTES))


def check_payload(c):
    if c is None:
        return None
    if is_stale(c):
        c.status, c.error = "FAILED", ("The check did not finish — the "
                                       "server restarted while it ran. "
                                       "Check again.")
        c.finished_at = timezone.now()
        c.save(update_fields=["status", "error", "finished_at"])
    return {"id": c.id, "kind": c.kind, "scope": c.scope,
            "status": c.status, "model": c.model,
            "rev_label": c.rev_label, "lines_read": c.lines_read,
            "started_at": c.started_at, "finished_at": c.finished_at,
            "started_by": c.started_by.full_name if c.started_by else "",
            "summary": c.summary, "sound": c.sound, "steps": c.steps,
            "error": c.error,
            "cost_usd": str(c.cost_usd) if c.cost_usd is not None else None}


def flag_payload(f, where=None):
    """`where` — line id → the name of its BOQ, on a bill divided into
    several: the flag then says which BOQs its lines are in."""
    boqs = []
    if where:
        for ln in (f.lines or []):
            name = where.get(ln.get("id"))
            if name and name not in boqs:
                boqs.append(name)
    return {"id": f.id, "source": f.source, "kind": f.kind, "boqs": boqs,
            "effect": f.effect, "effect_label": f.get_effect_display(),
            "confidence": f.confidence, "title": f.title,
            "working": f.working, "settle": f.settle, "lines": f.lines,
            "amount": f.amount, "amount_basis": f.amount_basis,
            "question": f.question, "alternatives": f.alternatives,
            "status": f.status, "note": f.note,
            "decided_by": f.decided_by.full_name if f.decided_by_id else "",
            "decided_at": f.decided_at,
            "query_ref": (f.query_item.query.ref if f.query_item_id
                          else None)}


def payload(t, user):
    """The focus list: where the money is, what the rules find, what the
    last reading found, and what has been decided."""
    boq, items = bill_items(t)
    if boq is not None:
        # An awarded tender's bill has gone to its project: there is nothing
        # here for the rules to read, and what was flagged stays as it stood.
        sync_rules(t, items)
    flags = list(t.flags.select_related("decided_by", "query_item__query"))
    # What is still to look at first; within that the reading's points
    # ahead of the rules', savings ahead of risks, and the most money first.
    order = {"OPEN": 0, "ACCEPTED": 1, "DISMISSED": 2}
    effect = {"SAVING": 0, "RISK": 1, "QUERY": 2}
    flags.sort(key=lambda f: (order.get(f.status, 9),
                              0 if f.source == "CLAUDE" else 1,
                              effect.get(f.effect, 9),
                              -(f.amount or ZERO), f.id))
    part = (dict(boq.packages.values_list("id", "name"))
            if boq is not None else {})
    where = {i.id: part[i.package_id] for i in items
             if i.package_id in part}
    from . import bill_alternatives as alt
    latest = (t.bill_checks.filter(kind="READING")
              .select_related("started_by").first())
    return {"exists": boq is not None and bool(items),
            "bill_moved_to": (
                ", ".join(dict.fromkeys(
                    [a.project.code for a in t.awards.all()]
                    or [t.awarded_project.code]))
                if boq is None and t.awarded_project_id else None),
            "money": money_map(t, items),
            "flags": [flag_payload(f, where) for f in flags],
            "check": check_payload(latest),
            "estimate": estimate(t, items) if items else None,
            "alternatives": alt.payload(t, items),
            "can_decide": (svc.can_manage(user)
                           and t.document.status in svc.OPEN_STATUSES)}


def decide(t, flag_id, action, note, actor):
    """Accept a flag, dismiss it, or open it again. Returns an error or
    None."""
    from .audit import audit
    f = t.flags.filter(pk=flag_id).first()
    if f is None:
        return "That flag is not on this tender."
    to = {"accept": "ACCEPTED", "dismiss": "DISMISSED",
          "reopen": "OPEN"}.get(action)
    if to is None:
        return "Accept it, dismiss it, or open it again."
    f.status = to
    f.note = (note or "").strip() if to != "OPEN" else f.note
    f.decided_by = actor if to != "OPEN" else None
    f.decided_at = timezone.now() if to != "OPEN" else None
    f.save(update_fields=["status", "note", "decided_by", "decided_at"])
    audit("tender", t.id, "TENDER_FLAG_DECIDED", actor=actor,
          detail={"ref": t.document.ref, "flag": f.id, "title": f.title,
                  "to": to})
    return None


SHEET = "Points arising from the bill check"


def raise_query(t, flag_id, question, actor):
    """Put a flag to the client: a question on a tender query sheet the QS
    finishes and issues under Queries (TQ). Returns (query, error)."""
    from .audit import audit
    f = t.flags.filter(pk=flag_id).first()
    if f is None:
        return None, "That flag is not on this tender."
    if f.query_item_id:
        return None, (f"This is already on {f.query_item.query.ref}.")
    text = (question or "").strip()
    if not text:
        return None, "Write the question as the client should read it."
    q = (t.queries.filter(subject=SHEET, issued_at__isnull=True)
         .order_by("-id").first())
    if q is None:
        q, err = svc.open_query(t, {"subject": SHEET}, actor)
        if err:
            return None, err
    codes = [ln.get("item_code") for ln in (f.lines or [])
             if ln.get("item_code")]
    ref = ", ".join(dict.fromkeys(codes))[:160]
    item, err = svc.add_question(
        t, q.id, {"question": text,
                  "reference": f"BOQ item {ref}" if ref else "BOQ"}, actor)
    if err:
        return None, err
    f.query_item = item
    if f.status == "OPEN":
        f.status, f.decided_by = "ACCEPTED", actor
        f.decided_at = timezone.now()
    f.save(update_fields=["query_item", "status", "decided_by",
                          "decided_at"])
    audit("tender", t.id, "TENDER_FLAG_QUERIED", actor=actor,
          detail={"ref": t.document.ref, "flag": f.id, "query": q.ref})
    return q, None
