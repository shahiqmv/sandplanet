"""Several BOQs inside one bill — FOH, BOH, MEP on a resort tender.

A large enquiry does not arrive as one bill of quantities. It arrives as
several, each with its own bills and its own summary, under a grand summary
of them all; they are priced by different people, and the client may award
them one at a time (owner 2026-12-13).

They are kept as named parts (`BoqPackage`) of the ONE bill a tender owns.
The offer is still one offer: one approval, one revision history, one
discount, one set of provisional sums and one GST line, all on the grand
summary. And every part of the system that reads a tender's bill — the
check, value engineering, the pack, the award — goes on reading one bill, in
one running order, with each BOQ's lines together. A bill nobody has divided
has no packages and is exactly what it was.
"""
from decimal import Decimal

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from .audit import audit
from .models import Boq, BoqItem, BoqPackage, Tender, User

ZERO = Decimal("0")


def _entity(owner):
    return "tender" if isinstance(owner, Tender) else "project"


def _ref(owner):
    doc = getattr(owner, "document", None)
    return doc.ref if doc is not None else getattr(owner, "code", "")


def owner_of(boq):
    return boq.tender if boq.tender_id else boq.project


def find(boq, package_id):
    """The package of this bill with that id, or None. Never another bill's."""
    if boq is None or not package_id:
        return None
    try:
        return boq.packages.filter(pk=int(package_id)).first()
    except (TypeError, ValueError):
        return None


def summary(boq, items=None):
    """Each BOQ of a divided bill: its own bills (the sub summary), its
    total, and the estimate behind it. [] for a bill that is not divided.
    `items` may be passed where the caller has already read every line."""
    from .commercial import bill_summary, cost_summary
    if boq is None:
        return []
    from .boq_workbook import source_payload
    pkgs = list(boq.packages.select_related(
        "assigned_to", "priced_by", "source_read_by", "source_attachment"))
    if not pkgs:
        return []
    if items is None:
        items = list(boq.items.all().order_by("sort_order", "id"))
    by = {}
    for it in items:
        by.setdefault(it.package_id, []).append(it)
    out = []
    for no, p in enumerate(pkgs, 1):
        mine = by.get(p.id, [])
        out.append({
            "id": p.id, "no": no, "name": p.name,
            "lines": sum(1 for i in mine if not i.is_heading),
            "rows": len(mine),
            "amount": sum((i.amount or ZERO for i in mine), ZERO),
            "amount_supply": sum((i.amount_supply or ZERO for i in mine),
                                 ZERO),
            "amount_install": sum((i.amount_install or ZERO for i in mine),
                                  ZERO),
            "bills": bill_summary(mine),
            **cost_summary(mine),
            "assigned_to_id": p.assigned_to_id,
            "assigned_to": (p.assigned_to.full_name if p.assigned_to_id
                            else ""),
            "priced": p.priced_at is not None,
            "priced_at": p.priced_at,
            "priced_by": (p.priced_by.full_name if p.priced_by_id else ""),
            # the client's workbook it was read from, where it was
            "source": source_payload(p),
        })
    return out


def _clean_name(boq, name, but=None):
    name = " ".join(str(name or "").split())[:80]
    if not name:
        return None, "Give the BOQ a name — FOH, BOH, MEP."
    clash = boq.packages.filter(name__iexact=name)
    if but is not None:
        clash = clash.exclude(pk=but.pk)
    if clash.exists():
        return None, f"This bill already has a BOQ named {name}."
    return name, None


def _open(boq):
    if boq.is_locked:
        return "The BOQ is locked — a claim has already started."
    if boq.mode != Boq.Mode.CONVENTIONAL:
        return "A unit-based bill is not divided into BOQs."
    return None


@transaction.atomic
def add(owner, data, actor):
    """Add a BOQ to the bill. The first one takes the lines the bill
    already has — dividing a bill starts by naming what is there.
    Returns (package, error)."""
    from .commercial import owner_key
    boq, _ = Boq.objects.get_or_create(
        **owner_key(owner), defaults={"created_by": actor})
    if (msg := _open(boq)):
        return None, msg
    name, msg = _clean_name(boq, data.get("name"))
    if msg:
        return None, msg
    first = not boq.packages.exists()
    last = boq.packages.aggregate(m=Max("sort_order"))["m"]
    pkg = BoqPackage.objects.create(
        boq=boq, name=name, created_by=actor,
        sort_order=0 if last is None else last + 1)
    taken = 0
    if first:
        taken = boq.items.filter(package__isnull=True).update(package=pkg)
        # a capture still being reviewed was read for the lines now in it
        boq_imports = (owner.boq_imports.filter(package__isnull=True)
                       .exclude(status="COMMITTED"))
        boq_imports.update(package=pkg)
    audit(_entity(owner), owner.id, "BOQ_PACKAGE_ADDED", actor=actor,
          detail={"ref": _ref(owner), "boq": name, "lines_taken": taken})
    return pkg, None


@transaction.atomic
def edit(pkg, data, actor):
    """Rename it, say who is pricing it, or mark its pricing finished."""
    boq = pkg.boq
    owner = owner_of(boq)
    changed = {}
    fields = []
    if "name" in data:
        name, msg = _clean_name(boq, data.get("name"), but=pkg)
        if msg:
            return msg
        if name != pkg.name:
            changed["name"] = {"from": pkg.name, "to": name}
            pkg.name = name
            fields.append("name")
    if "assigned_to" in data:
        uid = data.get("assigned_to") or None
        u = None
        if uid:
            u = User.objects.filter(pk=uid, is_active=True).first()
            if u is None:
                return "That person is not on the system."
        if (u.id if u else None) != pkg.assigned_to_id:
            changed["assigned_to"] = u.full_name if u else None
            pkg.assigned_to = u
            fields.append("assigned_to")
    if "priced" in data:
        want = bool(data.get("priced"))
        if want != (pkg.priced_at is not None):
            pkg.priced_at = timezone.now() if want else None
            pkg.priced_by = actor if want else None
            fields += ["priced_at", "priced_by"]
            changed["priced"] = want
    if fields:
        pkg.save(update_fields=fields)
        audit(_entity(owner), owner.id, "BOQ_PACKAGE_CHANGED", actor=actor,
              detail={"ref": _ref(owner), "boq": pkg.name, **changed})
    return None


@transaction.atomic
def reorder(boq, ids, actor):
    """Put the BOQs in the order given — the order of the grand summary and
    of the bill itself."""
    from .commercial import renumber
    if (msg := _open(boq)):
        return msg
    pkgs = {p.id: p for p in boq.packages.all()}
    try:
        want = [int(i) for i in ids or []]
    except (TypeError, ValueError):
        return "That is not a list of this bill's BOQs."
    if sorted(want) != sorted(pkgs):
        return "That is not a list of this bill's BOQs."
    for n, pid in enumerate(want):
        if pkgs[pid].sort_order != n:
            pkgs[pid].sort_order = n
            pkgs[pid].save(update_fields=["sort_order"])
    renumber(boq)
    owner = owner_of(boq)
    audit(_entity(owner), owner.id, "BOQ_PACKAGES_REORDERED", actor=actor,
          detail={"ref": _ref(owner),
                  "order": [pkgs[pid].name for pid in want]})
    return None


@transaction.atomic
def remove(pkg, data, actor):
    """Take a BOQ off the bill.

    An empty one simply goes. One that holds lines needs to be told what
    becomes of them (`lines`): "move" them into another BOQ (`into`),
    "delete" them, or — for the only BOQ left — "keep" them, which leaves the
    bill undivided again with every line still on it."""
    from .commercial import renumber
    boq = pkg.boq
    if (msg := _open(boq)):
        return msg
    owner = owner_of(boq)
    held = pkg.items.count()
    others = boq.packages.exclude(pk=pkg.pk)
    what = (data.get("lines") or "").strip().lower()
    did = "empty"
    if held:
        if what == "move":
            into = find(boq, data.get("into"))
            if into is None or into.pk == pkg.pk:
                return "Say which BOQ its lines move into."
            top = into.items.aggregate(m=Max("sort_order"))["m"] or 0
            # after the lines already there, in their own order
            for n, it in enumerate(pkg.items.order_by("sort_order", "id"), 1):
                BoqItem.objects.filter(pk=it.pk).update(
                    package=into, sort_order=top + n)
            pkg.imports.exclude(status="COMMITTED").update(package=into)
            did = f"moved to {into.name}"
        elif what == "keep":
            if others.exists():
                return ("Its lines can only be kept as they are when it is "
                        "the last BOQ — move them into another BOQ, or "
                        "delete them.")
            pkg.items.update(package=None)
            pkg.imports.exclude(status="COMMITTED").update(package=None)
            did = "kept, bill no longer divided"
        elif what == "delete":
            from .models import ProgressClaimItem
            if ProgressClaimItem.objects.filter(
                    boq_item__package=pkg).exists():
                return "Its lines have been claimed against."
            pkg.items.all().delete()
            did = "deleted"
        else:
            return (f"{pkg.name} holds {held} lines. Say whether they move "
                    "into another BOQ or are deleted with it.")
    name = pkg.name
    pkg.delete()
    if boq.packages.exists():
        renumber(boq)
    audit(_entity(owner), owner.id, "BOQ_PACKAGE_REMOVED", actor=actor,
          detail={"ref": _ref(owner), "boq": name, "lines": held,
                  "lines_were": did})
    return None


@transaction.atomic
def move_bill(pkg, data, actor):
    """Move one bill of a BOQ into another BOQ — a bill loaded under FOH
    that belongs to MEP. `data["bill"]` is the id of the bill's first priced
    line (`first_id` in the summary) and `data["into"]` the BOQ it goes to.
    The headings that introduce the bill go with it, and it lands after the
    bills already there. Returns an error or None."""
    from .commercial import bill_groups, renumber
    boq = pkg.boq
    if (msg := _open(boq)):
        return msg
    into = find(boq, data.get("into"))
    if into is None or into.pk == pkg.pk:
        return "Say which BOQ the bill moves into."
    try:
        first = int(data.get("bill"))
    except (TypeError, ValueError):
        return "That bill is not in this BOQ."
    rows = list(pkg.items.order_by("sort_order", "id"))
    groups = bill_groups(rows)
    where, name = {}, None
    for n, (bill, lines) in enumerate(groups):
        for it in lines:
            where[it.id] = n
        if lines[0].id == first:
            name, target = bill, n
    if name is None:
        return "That bill is not in this BOQ."
    moving, waiting = [], []         # headings go with the lines they head
    for it in rows:
        if it.is_heading:
            waiting.append(it)
            continue
        if where[it.id] == target:
            moving += waiting + [it]
        waiting = []
    # The bill keeps the number it was given — on a client's bill that is
    # the client's number. Only where the BOQ it goes to already has a bill
    # of that number does it take the next one, so one BOQ never shows two
    # Bill No. 03.
    from .tender_split import _BILL_NO, _renumber
    new_name = name
    if (m := _BILL_NO.match(name)):
        there = {int(x.group(2)) for b, _ in bill_groups(
            list(into.items.order_by("sort_order", "id")))
            if (x := _BILL_NO.match(b))}
        if int(m.group(2)) in there:
            new_name = _renumber(name, max(there) + 1)
    top = into.items.aggregate(m=Max("sort_order"))["m"] or 0
    for n, it in enumerate(moving, 1):
        change = {"package": into, "sort_order": top + n}
        if new_name != name:
            if (it.section or "").strip() == name:
                change["section"] = new_name[:120]
            if it.is_heading and (it.description or "").strip() == name:
                change["description"] = new_name
        BoqItem.objects.filter(pk=it.pk).update(**change)
    renumber(boq)
    owner = owner_of(boq)
    audit(_entity(owner), owner.id, "BOQ_BILL_MOVED", actor=actor,
          detail={"ref": _ref(owner), "bill": name[:120], "from": pkg.name,
                  "to": into.name,
                  **({"renamed": new_name[:120]} if new_name != name else {}),
                  "lines": sum(1 for i in moving if not i.is_heading)})
    return None
