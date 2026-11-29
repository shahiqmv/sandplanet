"""Each supplier's account in the books: what was invoiced, what was paid,
and what is left — owed to the supplier, or paid ahead of the invoice
(accounts 2026-11-29).

Read straight from the entries on the payables accounts and on advances to
suppliers, by the party each line names, so it agrees with those accounts to
the laari and covers every entry whoever made it — posted from Planet,
entered on a bill, or journalled by hand. A dollar line carries its dollars
as well as the rufiyaa it stands at. An entry corrected on its own date is
left out together with its reversal.
"""
from collections import OrderedDict

from django.db.models import F, Q, Sum

from . import ledger
from .ledger import BASE, ZERO
from .models import JournalLine, LedgerAccount, Supplier

NOT_NAMED = "(supplier not named)"


def _key(name):
    return " ".join((name or "").lower().split())


def accounts():
    """The accounts a supplier's balance sits on."""
    return list(LedgerAccount.objects.filter(
        Q(type="AP") | Q(system_key="SUPPLIER_ADVANCES"), is_group=False)
        .order_by("code"))


def _lines(as_of=None):
    # An entry and its reversal on the same date are a correction, not a
    # purchase and a payment: the books keep both, the supplier's account
    # shows neither. (Posting from Planet re-posts a changed purchase that
    # way — its order giving way to the invoice — and listing each pair
    # would swell "paid" with sums that were never paid.) A reversal dated
    # another day moved the balance in between, and stays.
    qs = (JournalLine.objects.filter(account__in=accounts(),
                                     entry__status="POSTED")
          .exclude(entry__reversed_by__date=F("entry__date"))
          .exclude(entry__reversal_of__date=F("entry__date")))
    if as_of:
        qs = qs.filter(entry__date__lte=as_of)
    return qs


def balances(as_of=None, q=""):
    """Every supplier with entries: owed (a credit balance) or advance (a
    debit one), in rufiyaa, and in dollars where the entries are."""
    from django.utils import timezone
    as_of = as_of or timezone.localdate()
    sup = {_key(s.name): s for s in Supplier.objects.order_by("is_active",
                                                              "-id")}
    rows = OrderedDict()
    for r in (_lines(as_of).values("party", "currency")
              .annotate(d=Sum("debit"), c=Sum("credit"),
                        fd=Sum("amount_fc", filter=Q(debit__gt=0)),
                        fcr=Sum("amount_fc", filter=Q(credit__gt=0)))
              .order_by("party")):
        name = (r["party"] or "").strip()
        k = _key(name)
        row = rows.get(k)
        if row is None:
            s = sup.get(k)
            row = rows[k] = {
                "party": name or NOT_NAMED, "key": name,
                "supplier": s.id if s else None, "tin": s.tin if s else "",
                "reg_no": s.reg_no if s else "",
                "debit": ZERO, "credit": ZERO, "balance": ZERO,
                "usd_debit": ZERO, "usd_credit": ZERO, "usd_balance": ZERO,
                "has_usd": False}
        row["debit"] += r["d"] or ZERO
        row["credit"] += r["c"] or ZERO
        if (r["currency"] or BASE) == "USD":
            row["has_usd"] = True
            row["usd_debit"] += r["fd"] or ZERO
            row["usd_credit"] += r["fcr"] or ZERO
    words = _key(q).split()
    out, tot = [], {"owed": ZERO, "advance": ZERO, "debit": ZERO,
                    "credit": ZERO, "usd_owed": ZERO, "usd_advance": ZERO}
    for row in rows.values():
        # owed to the supplier is positive; paid ahead of the invoice negative
        row["balance"] = row["credit"] - row["debit"]
        row["usd_balance"] = row["usd_credit"] - row["usd_debit"]
        row["state"] = ("owed" if row["balance"] > 0 else
                        "advance" if row["balance"] < 0 else "settled")
        tot["debit"] += row["debit"]
        tot["credit"] += row["credit"]
        tot["owed" if row["balance"] > 0 else "advance"] += abs(row["balance"])
        tot["usd_owed" if row["usd_balance"] > 0 else "usd_advance"] += abs(
            row["usd_balance"])
        hay = _key(f"{row['party']} {row['tin']} {row['reg_no']}")
        if all(w in hay for w in words):
            out.append(row)
    out.sort(key=lambda r: (-abs(r["balance"]), r["party"].lower()))
    tot["net"] = tot["owed"] - tot["advance"]
    return {"as_of": as_of, "rows": out, "totals": tot,
            "accounts": [{"id": a.id, "code": a.code, "name": a.name}
                         for a in accounts()]}


def statement(party, date_from=None, date_to=None):
    """One supplier's entries in date order with a running balance —
    positive is owed to the supplier."""
    from django.utils import timezone
    date_to = date_to or timezone.localdate()
    date_from = date_from or ledger.books_start()
    name = "" if party == NOT_NAMED else (party or "")
    # the name as any entry spells it: spacing and capitals aside
    names = [p for p in _lines().values_list("party", flat=True).distinct()
             if _key(p) == _key(name)]
    lines = _lines().filter(party__in=names or [name])
    op = lines.filter(entry__date__lt=date_from)
    o = op.aggregate(d=Sum("debit"), c=Sum("credit"))
    ou = op.filter(currency="USD").aggregate(
        d=Sum("amount_fc", filter=Q(debit__gt=0)),
        c=Sum("amount_fc", filter=Q(credit__gt=0)))
    bal = opening = (o["c"] or ZERO) - (o["d"] or ZERO)
    ubal = usd_opening = (ou["c"] or ZERO) - (ou["d"] or ZERO)
    rows, dr, cr, udr, ucr = [], ZERO, ZERO, ZERO, ZERO
    has_usd = bool(usd_opening)
    for ln in (lines.filter(entry__date__gte=date_from,
                            entry__date__lte=date_to)
               .select_related("entry", "account")
               .order_by("entry__date", "entry_id", "line_no")):
        usd = ln.amount_fc if ln.currency == "USD" and ln.amount_fc else None
        bal += ln.credit - ln.debit
        dr += ln.debit
        cr += ln.credit
        if usd is not None:
            has_usd = True
            ubal += usd if ln.credit else -usd
            udr += usd if ln.debit else ZERO
            ucr += usd if ln.credit else ZERO
        rows.append({
            "entry": ln.entry_id, "ref": ln.entry.ref, "date": ln.entry.date,
            "kind": ln.entry.kind, "memo": ln.entry.memo,
            "description": ln.description,
            "account": f"{ln.account.code} {ln.account.name}",
            "debit": ln.debit, "credit": ln.credit, "balance": bal,
            "usd_debit": usd if usd is not None and ln.debit else None,
            "usd_credit": usd if usd is not None and ln.credit else None,
            "usd_balance": ubal, "fx_rate": ln.fx_rate,
        })
    s = (Supplier.objects.filter(name__iexact=name.strip())
         .order_by("-is_active", "id").first()) if name.strip() else None
    return {"party": name.strip() or NOT_NAMED,
            "supplier": ({"id": s.id, "tin": s.tin, "reg_no": s.reg_no,
                          "currency": s.default_currency,
                          "credit_days": s.credit_days} if s else None),
            "date_from": date_from, "date_to": date_to, "has_usd": has_usd,
            "opening": opening, "debit": dr, "credit": cr, "closing": bal,
            "usd_opening": usd_opening, "usd_debit": udr, "usd_credit": ucr,
            "usd_closing": ubal, "rows": rows}
