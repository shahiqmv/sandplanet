"""Awarding an offer BOQ by BOQ (owner 2026-12-13).

"client award packagewise like FOH or BOH or MEP or all together."

An offer of several BOQs is one offer until the client answers it, and the
client does not always answer it in one piece. An award therefore names the
BOQs it is for. Each award makes ONE project of them — its own code, its own
letter of award, its own contract sum and its own claims — and takes their
lines to that project's bill, with the BOQs kept as they were priced. BOQs
awarded together, on one letter, go to one project together.

What is not awarded stays on the tender, still with the client: it can be
awarded later, re-priced as a further revision, or said to be lost. The
tender closes as awarded when nothing is left on it, or when the rest is
recorded as not awarded.

The offer's lump-sum discount and its provisional sums are on the grand
summary, not on any BOQ. A part award takes its share of them by value, so
what is left on the tender does not go on carrying a discount that has
already been given — the same rule as a split.
"""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction

from . import tenders as svc
from .audit import audit
from .models import (Boq, BoqItem, BoqPackage, Project, Site, TenderAward,
                     TenderQuote)

ZERO = Decimal("0")
CENT = Decimal("0.01")


def _cents(v):
    return Decimal(v or 0).quantize(CENT, ROUND_HALF_UP)


def on_offer(t):
    """The BOQs still on the tender's bill, each with what it comes to on
    the offer (in the offer's currency). [] where the bill is not divided
    or has gone."""
    boq = svc.boq_for(t)
    if boq is None:
        return []
    bills, _total = svc._bills(boq, svc.offer_rate(t))
    out = []
    for p in boq.packages.all():
        mine = [b for b in bills if b["package"] == p.id]
        out.append({"id": p.id, "name": p.name, "bills": len(mine),
                    "lines": sum(b["lines"] for b in mine),
                    "amount": _cents(sum((b["amount"] for b in mine), ZERO))})
    return out


def payload(t):
    """What the tender page shows of its awards: each one made, and what is
    still with the client."""
    awards = [{
        "id": a.id, "project": a.project.code,
        "project_id": a.project_id, "project_title": a.project.title,
        "whole": a.whole, "boqs": [b.get("name") for b in (a.boqs or [])],
        "rev_label": a.revision.rev_label if a.revision_id else "",
        "offered": a.offered, "discount_share": a.discount_share,
        "provisional_share": a.provisional_share,
        "value_awarded": a.value_awarded, "award_date": a.award_date,
        "loa_ref": a.loa_ref,
        "by": a.created_by.full_name if a.created_by_id else "",
    } for a in t.awards.select_related("project", "revision", "created_by")]
    left = on_offer(t)
    total = sum((b["amount"] for b in left), ZERO)
    return {
        "awards": awards,
        # the BOQs that can still be awarded, one at a time or together
        "award_boqs": left,
        "award_boqs_total": total,
        # closed with part of it awarded: the BOQs above were not
        "rest_not_awarded": (bool(awards) and bool(left)
                             and t.document.status == "AWARDED"),
    }


def _names(boqs):
    names = [b["name"] for b in boqs]
    if len(names) < 2:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _chosen(boq, raw):
    """(the packages an award names, error). None where it names none —
    everything still on the tender."""
    if raw in (None, "", [], ()):
        return None, None
    if boq is None:
        return None, "This tender has no bill to award by BOQ."
    have = {p.id: p for p in boq.packages.all()}
    if not have:
        return None, ("This offer's bill is not divided into BOQs — it is "
                      "awarded whole.")
    try:
        ids = list(dict.fromkeys(int(x) for x in raw))
    except (TypeError, ValueError):
        return None, "A BOQ named in the award is not on this tender."
    if not ids or any(i not in have for i in ids):
        return None, ("A BOQ named in the award is not on this tender — it "
                      "may already have been awarded.")
    # in the order of the bill, whatever order they were ticked in
    return [p for p in have.values() if p.id in ids], None


@transaction.atomic
def award(t, data, actor):
    """Record an award and make its project. Returns an error, or None.

    `data["packages"]` names the BOQs awarded; none named, or every BOQ
    still on the tender, is an award of all that is left and closes the
    tender."""
    doc = t.document
    code = (data.get("project_code") or "").strip()[:12]
    if not code:
        return "Give the new project a code (e.g. SOUT JT)."
    site = doc.site
    if Project.objects.filter(site=site, code=code).exists():
        return f"{site.code} already has a project coded {code}."
    boq = svc.boq_for(t)
    if boq is not None:
        # two people recording two awards at once take their turn
        boq = Boq.objects.select_for_update().get(pk=boq.pk)
    chosen, msg = _chosen(boq, data.get("packages"))
    if msg:
        return msg
    earlier = t.awards.exists()
    rate = svc.offer_rate(t)
    bills, bill_total = svc._bills(boq, rate)
    packages = list(boq.packages.all()) if boq is not None else []
    whole = chosen is None or len(chosen) == len(packages)
    going = packages if whole else chosen
    boqs = []
    for p in going:
        mine = [b for b in bills if b["package"] == p.id]
        if not whole and not mine:
            return (f"{p.name} has nothing priced in it — there is nothing "
                    "of it to award.")
        boqs.append({"name": p.name, "bills": len(mine),
                     "lines": sum(b["lines"] for b in mine),
                     "offered": str(_cents(sum((b["amount"] for b in mine),
                                               ZERO)))})
    offered = (_cents(bill_total) if whole
               else sum((Decimal(b["offered"]) for b in boqs), ZERO))
    value = svc._dec(data.get("value_awarded"))
    if value is not None and value <= 0:
        return "The sum awarded must be more than nothing."
    if value is None:
        # The sum offered is the sum after the discount, so an award at the
        # sum offered carries its share of the discount with it.
        if not whole:
            value = offered - _discount_cut(t, offered, _cents(bill_total))
        elif earlier:
            # what is left of the offer, as it now stands
            left = svc.still_offered(t, t.value_submitted)
            value = (left if left is not None and left > 0
                     else offered - (t.discount_amount or ZERO))
        else:
            value = t.value_submitted
    when = data.get("outcome_date") or date.today()
    their_ref = (data.get("outcome_ref") or "")[:60]
    title = " ".join(str(data.get("project_title") or "").split())
    if not title:
        # named for the BOQs that carry work — an empty one goes along with
        # the bill but is not what the project is
        named = [b for b in boqs if b["lines"]] or boqs
        title = (f"{t.title} — {_names(named)}"
                 if named and (earlier or not whole) else t.title)
    project = Project.objects.create(
        site=site, code=code, title=title, scope=t.scope,
        status=Project.Status.AWARDED, contract_value=value,
        loa_date=when, loa_ref=their_ref)
    cur = doc.current_revision
    if boq is not None and cur is not None and cur.issued_at is not None:
        # Lines are about to leave the tender for the project, where they
        # will be claimed against and varied. The offer keeps its own copy —
        # taken once, so a later award does not take it again with less.
        svc.freeze(t, cur, actor, at_issue=False)
    converted = None
    shares = {"discount": None, "provisional": None, "items": []}
    if boq is not None and whole:
        if rate is not None:
            # The contract is in rufiyaa: the bill the project claims
            # against must carry the rufiyaa rates the client was shown.
            converted = svc._bill_to_mvr(boq, rate)
        boq.currency = t.currency
        boq.tender = None
        boq.project = project
        boq.save(update_fields=["tender", "project", "currency"])
        # the supplier quotes behind the price go with the bill; those that
        # went with an earlier award stay where they went
        quotes = t.quotes.filter(project__isnull=True).update(project=project)
        if earlier:
            _give_back(t, cur)
    elif boq is not None:
        new = _take(boq, going, project, actor)
        if rate is not None:
            converted = svc._bill_to_mvr(new, rate)
        new.currency = t.currency
        new.save(update_fields=["currency"])
        quotes = TenderQuote.objects.filter(
            tender=t, project__isnull=True,
            pk__in=_quotes_cited(new)).update(project=project)
        shares = _share_out(t, offered, _cents(bill_total))
    else:
        quotes = 0
    TenderAward.objects.create(
        tender=t, project=project, revision=cur, whole=whole, boqs=boqs,
        offered=offered, discount_share=shares["discount"],
        provisional_share=shares["provisional"],
        provisional_shares=shares["items"], value_awarded=value,
        award_date=when, loa_ref=their_ref, created_by=actor)
    was = doc.status
    t.value_awarded = (t.value_awarded or ZERO) + value if earlier else value
    if t.awarded_project_id is None:
        t.awarded_project = project
    if whole:
        t.outcome_date, t.outcome_ref = when, their_ref
    t.save()
    if whole:
        doc.status = "AWARDED"
        doc.save(update_fields=["status"])
        audit("tender", t.id, "TENDER_AWARDED", actor=actor,
              from_state=was, to_state="AWARDED",
              detail={"ref": doc.ref, "on": str(when),
                      "their_ref": their_ref,
                      **({"boqs": [b["name"] for b in boqs]}
                         if earlier and boqs else {})})
    else:
        audit("tender", t.id, "TENDER_PART_AWARDED", actor=actor,
              detail={"ref": doc.ref, "on": str(when),
                      "their_ref": their_ref, "project": project.code,
                      "boqs": [b["name"] for b in boqs],
                      "still_on_offer": [p.name for p in packages
                                         if p not in going]})
    audit("tender", t.id, "TENDER_BECAME_PROJECT", actor=actor,
          detail={"ref": doc.ref, "project": project.code,
                  "boq_moved": boq is not None, "quotes": quotes,
                  "currency": t.currency,
                  **({"boqs": [b["name"] for b in boqs]} if boqs else {}),
                  **(converted or {})})
    # The site was opened to tender for this; the client's award is what
    # moves it on (owner 2026-09-15). A site already awarded or active (a
    # second job on a running site) is left where it is.
    if site.status == Site.Status.TENDERING:
        site.status = Site.Status.AWARDED
        site.award_date = site.award_date or when
        site.save(update_fields=["status", "award_date"])
        audit("site", site.id, "SITE_STATUS_CHANGED", actor=actor,
              from_state="TENDERING", to_state="AWARDED",
              detail={"code": site.code, "tender": doc.ref,
                      "reason": f"Awarded by the client — {doc.ref}"})
    return None


def _take(boq, going, project, actor):
    """Move the awarded BOQs out of the tender's bill into a bill of the
    project's own. MOVED, not copied, like a whole award: the lines the
    project claims against are the lines that were offered, with their
    costs and workings. Returns the project's bill."""
    from .commercial import renumber
    new = Boq.objects.create(
        project=project, currency=boq.currency, split_rates=boq.split_rates,
        mode=boq.mode, claim_level=boq.claim_level, created_by=actor)
    ids = [p.id for p in going]
    BoqItem.objects.filter(boq=boq, package_id__in=ids).update(boq=new)
    BoqPackage.objects.filter(boq=boq, pk__in=ids).update(boq=new)
    for b in (new, boq):
        for n, p in enumerate(b.packages.order_by("sort_order", "id")):
            if p.sort_order != n:
                BoqPackage.objects.filter(pk=p.pk).update(sort_order=n)
        renumber(b)
    return new


def _quotes_cited(boq):
    """The supplier quotes the workings of this bill's lines cite."""
    from .models import BoqItemWorking
    return list(BoqItemWorking.objects.filter(
        item__boq=boq, quote__isnull=False).values_list(
            "quote_id", flat=True).distinct())


def _discount_cut(t, offered, bill_total):
    """A part award's share of the offer's discount, by the value of what is
    awarded."""
    if not t.discount_amount or bill_total <= 0 or offered <= 0:
        return ZERO
    part = min(offered / bill_total, Decimal("1"))
    return (t.discount_amount * part).quantize(CENT, ROUND_HALF_UP)


def _share_out(t, offered, bill_total):
    """Take a part award's share of the offer's discount and provisional
    sums off the tender, by the value of what was awarded. Returns the
    shares taken."""
    out = {"discount": None, "provisional": None, "items": []}
    if bill_total <= 0 or offered <= 0:
        return out
    part = min(offered / bill_total, Decimal("1"))
    if t.discount_amount:
        cut = _discount_cut(t, offered, bill_total)
        t.discount_amount -= cut
        out["discount"] = cut
    taken = ZERO
    for p in t.provisional_items.all():
        cut = (p.amount * part).quantize(CENT, ROUND_HALF_UP)
        if cut:
            p.amount -= cut
            p.save(update_fields=["amount"])
            taken += cut
            out["items"].append({"id": p.id, "label": p.label,
                                 "share": str(cut)})
    if taken:
        out["provisional"] = taken
    return out


def _give_back(t, rev):
    """The last of an offer has been awarded and the tender closes. While
    part of it was still on offer its discount and provisional sums were
    the remainder's; closed, it is the record of the whole offer again, so
    the shares its part awards took — on this revision — are put back. An
    offer re-priced for the remainder in between keeps what that revision
    said: its part awards were on an earlier one."""
    items = {p.id: p for p in t.provisional_items.all()}
    for a in t.awards.filter(whole=False, revision=rev):
        if a.discount_share:
            t.discount_amount = (t.discount_amount or ZERO) + a.discount_share
        for row in (a.provisional_shares or []):
            p = items.get(row.get("id"))
            if p is not None:
                p.amount += Decimal(row["share"])
                p.save(update_fields=["amount"])
