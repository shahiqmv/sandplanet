"""Project commercial — the QS side: BOQ → variations → progress claims.

This is the client-revenue counterpart to the cost-control ledger: the QS
prices the contract (BOQ), values work done progressively, and claims it from
the client. Slice 1 is the BOQ itself.
"""
import ast as _ast
import operator as _op
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Max, Q, Sum

from .audit import audit

ZERO = Decimal("0")
ONE = Decimal("1")
_CENT = Decimal("0.01")
_MIL = Decimal("0.001")


def _q2(v):
    """Round a money figure to 2 dp (bankers' half-up) so the tax invoice and
    amount-in-words agree to the cent."""
    return Decimal(str(v)).quantize(_CENT, rounding=ROUND_HALF_UP)


def _q3(v):
    """Round a BOQ / claim (IPA) money figure to 3 dp — the QS working precision
    (owner 2026-07-27). The tax invoice rounds these back to 2 dp for the client."""
    return Decimal(str(v)).quantize(_MIL, rounding=ROUND_HALF_UP)


# The claim waterfall works at 3 dp; the invoice presentation rounds to 2 dp.
_q = _q3


def _dec(v):
    if v in (None, ""):
        return None
    try:
        return Decimal(str(v))
    except (InvalidOperation, TypeError, ValueError):
        return None


def normalise_header(h):
    """Map a spreadsheet header cell to a canonical BOQ field key. Supply
    (material) and installation (labour) rates map to distinct keys; a lone
    'rate'/'total' column maps to the combined rate."""
    key = str(h or "").strip().lower()
    return {
        "section": "section", "bill": "section", "trade": "section",
        "code": "item_code", "item": "item_code", "item code": "item_code",
        "ref": "item_code", "no": "item_code", "item no": "item_code",
        "description": "description", "desc": "description",
        "unit": "unit", "uom": "unit",
        "qty": "qty", "quantity": "qty",
        "material": "rate_supply", "supply": "rate_supply",
        "supply rate": "rate_supply", "material rate": "rate_supply",
        "labor": "rate_install", "labour": "rate_install",
        "install": "rate_install", "installation": "rate_install",
        "install rate": "rate_install", "labour rate": "rate_install",
        "rate": "rate_combined", "price": "rate_combined",
        "unit rate": "rate_combined", "total": "rate_combined",
        "total rate": "rate_combined",
    }.get(key, "")


# How a line that carries no price says why. Typed in a rate cell of an
# imported or captured bill, or after the description in brackets — which is
# how the QS wrote them before there was anywhere else to (owner 2026-11-29).
_NOTE_WORDS = {
    "by client": "BY_CLIENT", "by the client": "BY_CLIENT",
    "by employer": "BY_CLIENT", "by the employer": "BY_CLIENT",
    "by owner": "BY_CLIENT", "client": "BY_CLIENT",
    "included": "INCLUDED", "incl": "INCLUDED", "incl.": "INCLUDED",
    "inclusive": "INCLUDED",
    "n/a": "NA", "na": "NA", "n.a.": "NA", "not applicable": "NA",
    "excluded": "EXCLUDED", "excl": "EXCLUDED", "excl.": "EXCLUDED",
    "not included": "EXCLUDED",
}
_NOTE_CODES = ("BY_CLIENT", "INCLUDED", "NA", "EXCLUDED")
_NOTE_TAIL = None


def note_from_text(v):
    """The price note a cell's text names, or "". 'By Client' → BY_CLIENT."""
    t = " ".join(str(v or "").strip().lower().split())
    return _NOTE_WORDS.get(t, "")


def note_from_description(desc):
    """The note written in brackets at the end of a description —
    'Water and electricity for works (By Client)'."""
    import re
    global _NOTE_TAIL
    if _NOTE_TAIL is None:
        _NOTE_TAIL = re.compile(r"[(\[]\s*([^()\[\]]{1,20}?)\s*[)\]]\s*\.?\s*$")
    m = _NOTE_TAIL.search(desc or "")
    return note_from_text(m.group(1)) if m else ""


def row_price_note(r, desc=""):
    """Why a row has no price: said outright, typed where the rate goes, or
    bracketed after the description of a line with no rate."""
    said = str(r.get("price_note") or "").strip().upper()
    if said in _NOTE_CODES:
        return said
    for f in ("rate_supply", "rate_install", "rate_combined"):
        note = note_from_text(r.get(f))
        if note:
            return note
    if all(_dec(r.get(f)) is None
           for f in ("rate_supply", "rate_install", "rate_combined")):
        return note_from_description(desc)
    return ""


def _row_items(boq, rows):
    """Turn cleaned dict rows into (unsaved) BoqItem instances. A supply/labour
    split is used when either is present; a lone combined rate goes on the
    supply leg. A row with no qty, rate or unit is treated as a heading."""
    from .models import BoqItem
    out = []
    for i, r in enumerate(rows):
        desc = str(r.get("description") or "").strip()
        section = str(r.get("section") or "").strip()
        code = str(r.get("item_code") or "").strip()
        unit = str(r.get("unit") or "").strip()
        if not (desc or section or code):
            continue
        qty = _dec(r.get("qty"))
        supply = _dec(r.get("rate_supply"))
        install = _dec(r.get("rate_install"))
        if supply is None and install is None:
            supply = _dec(r.get("rate_combined"))   # combined rate → supply leg
        # A line answered "By client", "Included", "N/A" or "Excluded" has no
        # price of its own, and is an item whatever else it lacks.
        note = ("" if r.get("is_heading") or r.get("is_discount")
                else row_price_note(r, desc))
        if note:
            supply = install = None
        has_rate = supply is not None or install is not None
        # A discount is a lump-sum credit: its magnitude sits on the supply leg
        # (entered positive; BoqItem.amount returns it negative) and it is never
        # a heading.
        is_discount = bool(r.get("is_discount"))
        is_heading = (not is_discount) and (bool(r.get("is_heading")) or (
            qty is None and not has_rate and not unit and not note))
        blank = is_heading or bool(note)       # no working behind no price
        item = BoqItem(
            boq=boq, sort_order=i, section=section, item_code=code,
            description=desc, unit=unit, qty=qty, rate_supply=supply,
            rate_install=install, is_heading=is_heading,
            is_discount=is_discount, price_note=note,
            unit_cost=None if blank else _dec(r.get("unit_cost")),
            markup_percent=None if blank
            else _dec(r.get("markup_percent")),
            labour_cost=None if blank else _dec(r.get("labour_cost")),
            labour_markup_percent=None if blank
            else _dec(r.get("labour_markup_percent")))
        # The editor sends the line it is editing; a line that keeps its id
        # keeps everything hanging off it (its workings).
        try:
            item._row_id = int(r.get("id")) if r.get("id") else None
        except (TypeError, ValueError):
            item._row_id = None
        try:
            item._row_package = (int(r.get("package")) if r.get("package")
                                 else None)
        except (TypeError, ValueError):
            item._row_package = None
        out.append(item)
    return out


ITEM_FIELDS = ("sort_order", "section", "item_code", "description", "unit",
               "qty", "rate_supply", "rate_install", "is_heading",
               "is_discount", "unit_cost", "markup_percent", "labour_cost",
               "labour_markup_percent", "price_note")


def _write_items(boq, items, package=None):
    """Write the editor's lines over the bill's, keeping every line whose id
    came back so what hangs off it (its workings) survives the save. The
    save used to delete and recreate every line — nothing could ever be
    attached to one (owner 2026-09-17)."""
    from .models import BoqItem
    # `package` set = one BOQ of a divided bill is being saved: only its own
    # lines are the bill being replaced, and a colleague's BOQ is not read,
    # written or removed.
    scope = (boq.items.all() if package is None
             else boq.items.filter(package=package))
    existing = {i.id: i for i in scope}
    keep = set()
    fresh = []
    for it in items:
        rid = getattr(it, "_row_id", None)
        cur = existing.get(rid) if rid else None
        if cur is None:
            fresh.append(it)
            continue
        it.package_id = cur.package_id      # a line stays in its BOQ
        for f in ITEM_FIELDS:
            setattr(cur, f, getattr(it, f))
        cur.save(update_fields=list(ITEM_FIELDS))
        keep.add(cur.id)
    gone = [i for i in existing.values() if i.id not in keep]
    for i in gone:
        i.delete()
    if fresh:
        BoqItem.objects.bulk_create(fresh)


_NO_PACKAGE = object()


def bill_groups(items):
    """A BOQ's lines gathered into its bills, in order: [(name, [lines])].

    Every priced row carries its bill in `section`, so the section is what
    groups them; headings inside a bill are trades, not bills. Only where the
    rows carry no section at all does the last heading stand in for the bill
    name, which is how a hand-typed BOQ of one heading per bill reads (owner
    2026-09-09). One rule, here, for the offer's summary page and for the
    summary on screen, so the two can never group a bill differently.
    """
    groups, heading = [], ""
    pkg, opening = _NO_PACKAGE, False
    for it in items:
        pid = getattr(it, "package_id", None)
        if pid != pkg:
            # A bill divided into several BOQs (FOH, BOH, MEP): each has its
            # own bills, and "Bill No. 1" of one is not "Bill No. 1" of the
            # next though they are named alike and sit side by side.
            pkg, heading, opening = pid, "", True
        if it.is_heading:
            heading = (it.section or it.description or "").strip()
            continue
        name = (it.section or "").strip() or heading or "Works"
        if opening or not groups or groups[-1][0] != name:
            groups.append((name, []))
            opening = False
        groups[-1][1].append(it)
    return groups


def bill_summary(items):
    """Each bill's total, for the summary above the bill on screen (owner
    2026-12-02): a long BOQ showed one grand total at the foot of several
    hundred lines and nothing to say where the money sits. In the bill's own
    currency, as its lines read. `first_id` is where the bill starts, so the
    screen can take the reader to it."""
    zero = Decimal("0")
    out, no, pkg = [], 0, _NO_PACKAGE
    for name, lines in bill_groups(items):
        pid = getattr(lines[0], "package_id", None)
        if pid != pkg:
            # each BOQ of a divided bill numbers its own bills from 1
            pkg, no = pid, 0
        no += 1
        out.append({
            "no": no, "name": name, "lines": len(lines), "package": pid,
            "first_id": lines[0].id,
            "amount": sum((i.amount or zero for i in lines), zero),
            "amount_supply": sum((i.amount_supply or zero for i in lines),
                                 zero),
            "amount_install": sum((i.amount_install or zero for i in lines),
                                  zero)})
    return out


def cost_summary(items):
    """The estimate the bill carries: qty × unit cost over the lines that
    have one, and how many priced lines do. Coverage is what tells an
    approver whether the markup they see is the whole job's or a part's."""
    priced = [i for i in items if not i.is_heading and not i.is_discount
              and (i.rate_supply is not None or i.rate_install is not None)]
    costed = [i for i in priced if i.is_costed]
    return {"estimated_cost": sum((i.cost_amount for i in costed),
                                  Decimal("0")).quantize(Decimal("0.001")),
            "priced_lines": len(priced), "costed_lines": len(costed)}


def template_workbook():
    """The blank pricing sheet. Nothing in it is project-specific, so a tender
    and a project hand out the same one (owner 2026-09-08)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "BOQ"
    # Supply (Material) + Install (Labour) columns; leave Install blank for a
    # combined-rate contract.
    headers = ["Section", "Code", "Description", "Unit", "Qty",
               "Material", "Labour"]
    ws.append(headers)
    for i, w in enumerate([22, 10, 46, 8, 12, 12, 12], start=1):
        ws.cell(row=1, column=i).font = Font(bold=True)
        ws.column_dimensions[chr(64 + i)].width = w
    ws.append(["Bill 1 \u2014 Substructure", "", "", "", "", "", ""])
    ws.append(["", "1.1", "Excavate for foundations", "m3", "120", "5.00",
               "3.50"])
    ws.append(["", "1.2", "Mass concrete blinding", "m3", "35", "80.00",
               "15.00"])
    ws.freeze_panes = "A2"
    return wb


def rows_from_xlsx(upload):
    """(rows, error) read out of a filled pricing sheet."""
    from openpyxl import load_workbook
    try:
        wb = load_workbook(upload, read_only=True, data_only=True)
    except Exception:
        return None, ("Could not read that file \u2014 save it as .xlsx and "
                      "try again.")
    ws = wb["BOQ"] if "BOQ" in wb.sheetnames else wb.active
    rows_iter = ws.iter_rows(values_only=True)
    header = next(rows_iter, None)
    if not header:
        return None, "The sheet is empty."
    keys = [normalise_header(h) for h in header]
    if "description" not in keys:
        return None, "Need at least a Description column."
    rows = []
    for raw in rows_iter:
        if raw is None or all(c in (None, "") for c in raw):
            continue
        rows.append({k: v for k, v in zip(keys, raw) if k})
    if not rows:
        return None, "No rows found below the header."
    return rows, None


def owner_key(owner):
    """`{project: …}` or `{tender: …}` — a BOQ has exactly one owner, and an
    offer is priced before there is a project to hang it on (owner
    2026-09-08)."""
    from .models import Tender
    return ({"tender": owner} if isinstance(owner, Tender)
            else {"project": owner})


def renumber(boq):
    """One running order over the whole bill, BOQ by BOQ.

    Everything that reads a bill reads it by `sort_order`. On a bill divided
    into several BOQs each is saved on its own and numbers its lines from 0,
    so after a save the order is laid out again: the BOQs in their order,
    each one's lines in the order they were saved in."""
    from .models import BoqItem
    place = {pid: n for n, pid in enumerate(
        boq.packages.values_list("id", flat=True))}
    rows = sorted(boq.items.only("id", "sort_order", "package_id"),
                  key=lambda i: (place.get(i.package_id, -1), i.sort_order,
                                 i.id))
    moved = []
    for n, it in enumerate(rows):
        if it.sort_order != n:
            it.sort_order = n
            moved.append(it)
    if moved:
        BoqItem.objects.bulk_update(moved, ["sort_order"], batch_size=500)


@transaction.atomic
def set_boq_items(owner, rows, actor, package=None):
    """Replace the BOQ's lines. Creates the BOQ on first save; blocked once
    it's locked (a claim has started). Records whether the schedule prices
    supply and installation separately. `owner` is a Project or a Tender.
    On a bill divided into several BOQs `package` names the one being saved,
    and only its lines are replaced. Returns (boq, error)."""
    from .models import Boq, Tender
    from .models import ProgressClaimItem
    boq, _ = Boq.objects.get_or_create(
        **owner_key(owner), defaults={"created_by": actor})
    # Two people may save two BOQs of one bill in the same second; the
    # running order is laid out again after each, so they take turns.
    Boq.objects.select_for_update().filter(pk=boq.pk).first()
    if boq.is_locked:
        return None, "The BOQ is locked — a claim has already started."
    pkgs = list(boq.packages.all())
    if package is not None and package.boq_id != boq.id:
        return None, "That BOQ is not part of this bill."
    if pkgs and package is None and isinstance(owner, Tender):
        # A screen opened before the bill was divided still holds every line
        # and would write them all back over whatever colleagues have since
        # priced in the other BOQs.
        return None, ("This bill is divided into separate BOQs now — say "
                      "which one these lines belong to. Reload the page and "
                      "open the BOQ you are pricing.")
    # Saving replaces every line, so anything already claimed against would be
    # destroyed — and was: a re-save of the 17 Pools BOQ took the valued lines
    # off a PAID and a CERTIFIED claim without a word (owner 2026-08-15).
    # Once work has been claimed the schedule is the agreed baseline, and it
    # changes through a variation, not by editing it underneath the claims.
    claimed = ProgressClaimItem.objects.filter(
        Q(boq_item__boq=boq) | Q(boq_category__boq=boq)).select_related(
        "claim").distinct()
    refs = sorted({ci.claim.ref for ci in claimed})
    if refs:
        return None, (
            "This BOQ has already been claimed against by "
            + ", ".join(refs)
            + ". Saving would replace every line and destroy those "
              "valuations. Raise a variation for the change; or, if the "
              "claim is only a draft, delete it first and re-create it "
              "after.")
    items = _row_items(boq, rows)
    if package is not None:
        for i in items:
            i.package_id = package.id
    elif pkgs:
        # The whole of a divided bill saved at once (a project's bill after
        # award): a new line belongs to the BOQ it says, or else to the BOQ
        # of the line above it.
        own = {p.id for p in pkgs}
        held = dict(boq.items.values_list("id", "package_id"))
        last = pkgs[0].id
        for i in items:
            said = (held.get(getattr(i, "_row_id", None))
                    or getattr(i, "_row_package", None))
            last = said if said in own else last
            i.package_id = last
    # A bill is Supply + Install only when some line actually carries a
    # labour rate. A 0 typed into Labour on an N/A line (TDR-FAR-001) used to
    # flip the whole offer to two columns; a zero is no labour (owner
    # 2026-09-17). A line with labour typed and blanked again is cleared too.
    # The other BOQs of a divided bill count: it is one offer, in one layout.
    split = any(i.rate_install for i in items) or (
        package is not None and boq.items.exclude(package=package)
        .exclude(rate_install__isnull=True).exclude(rate_install=0).exists())
    if not split:
        for i in items:
            i.rate_install = None
    # Saving flat priced items is the conventional path: if this project was on
    # a unit-based BOQ, cleanly convert it back — reset the mode and drop the
    # now-orphan unit categories so contract_value stops summing them.
    fields = []
    if boq.mode != Boq.Mode.CONVENTIONAL:
        boq.categories.all().delete()
        boq.mode = Boq.Mode.CONVENTIONAL
        fields.append("mode")
    _write_items(boq, items, package)
    if pkgs:
        renumber(boq)
    if boq.split_rates != split:
        boq.split_rates = split
        fields.append("split_rates")
    if fields:
        boq.save(update_fields=fields)
    # The audit names whichever owner it was saved against — a tender's bill
    # is not a project's, and filing it under "project" would put an offer we
    # have not won into a project's history.
    entity = "tender" if isinstance(owner, Tender) else "project"
    detail = {"items": len(items), "total": str(boq.total), "split": split}
    if package is not None:
        detail["boq"] = package.name
    audit(entity, owner.id, "BOQ_SAVED", actor=actor, detail=detail)
    return boq, None


def import_boq_rows(owner, rows, actor, package=None):
    """Import BOQ rows (already parsed from the uploaded sheet)."""
    return set_boq_items(owner, rows, actor, package)


def set_boq_lock(project, locked, actor):
    """Lock or unlock the BOQ for editing.

    Unlocking is refused once a claim has been submitted: the lock is the only
    thing standing between a re-save and the valuations, and it was unlocked
    on a project with a PAID and a CERTIFIED claim against it (owner
    2026-08-15). A draft claim is nobody's commitment yet, so it does not
    block — but set_boq_items still will, until that draft is removed.

    An ADVANCE claim does not block either: it is a percentage of the
    contract sum and values no line of the bill. It used to — SFR's CASUAL
    bill was locked by hand, its only claim was the advance, and the QS could
    not unlock it to enter quantities the bill was missing (owner
    2026-11-29).
    """
    from .models import ProgressClaim
    boq = getattr(project, "boq", None)
    if boq is None:
        return None, "There's no BOQ to lock yet."
    if not locked:
        committed = ProgressClaim.objects.filter(
            project=project, variation__isnull=True,
            items__isnull=False).exclude(
            status="DRAFT").distinct().order_by("seq")
        refs = [c.ref for c in committed]
        if refs:
            return None, (
                "This BOQ cannot be unlocked — " + ", ".join(refs)
                + " already value work against it. Changes to a claimed "
                  "schedule go through a variation.")
    boq.is_locked = bool(locked)
    boq.save(update_fields=["is_locked"])
    audit("project", project.id,
          "BOQ_LOCKED" if locked else "BOQ_UNLOCKED", actor=actor)
    return boq, None


def delete_boq(project, actor):
    """Delete a draft BOQ so it can be re-entered (e.g. wrong file uploaded, or
    switching conventional ↔ unit). Blocked once the BOQ is locked or any claim
    exists — those baseline the contract. Returns (True, None) or (None, err)."""
    boq = getattr(project, "boq", None)
    if boq is None:
        return None, "There's no BOQ to delete."
    if boq.is_locked:
        return None, ("The BOQ is locked — unlock it first, and only if no "
                      "claim has been certified against it.")
    if main_claims(project).exists():
        return None, ("A claim already exists on this project — the BOQ can't "
                      "be deleted.")
    mode, total = boq.mode, str(boq.contract_value)
    boq.delete()          # cascades to items and unit categories
    audit("project", project.id, "BOQ_DELETED", actor=actor,
          detail={"mode": mode, "was_total": total})
    return True, None


# ---- Variations (VOs) ----------------------------------------------------

def _variation_items(variation, rows):
    from .models import VariationItem
    out = []
    for i, r in enumerate(rows):
        desc = str(r.get("description") or "").strip()
        section = str(r.get("section") or "").strip()
        code = str(r.get("item_code") or "").strip()
        unit = str(r.get("unit") or "").strip()
        if not (desc or section or code):
            continue
        qty = _dec(r.get("qty"))
        supply = _dec(r.get("rate_supply"))
        install = _dec(r.get("rate_install"))
        if supply is None and install is None:
            supply = _dec(r.get("rate_combined"))
        has_rate = supply is not None or install is not None
        is_heading = bool(r.get("is_heading")) or (
            qty is None and not has_rate and not unit)
        out.append(VariationItem(
            variation=variation, sort_order=i, section=section, item_code=code,
            description=desc, unit=unit, qty=qty, rate_supply=supply,
            rate_install=install, is_heading=is_heading,
            remarks=str(r.get("remarks") or "").strip()))
    return out


def create_variation(project, data, actor):
    from .models import Variation
    seq = (project.variations.aggregate(m=Max("seq"))["m"] or 0) + 1
    kind = data.get("kind") or "ADDITION"
    # the site's way of billing variations (set once for the client), unless
    # this one is set its own; an omission always rides the main claims
    billing = data.get("billing") or project.site.vo_billing
    if billing not in ("CLAIM", "SEPARATE") or kind == "OMISSION":
        billing = "CLAIM"
    v = Variation.objects.create(
        project=project, seq=seq, ref=(data.get("ref") or f"VO-{seq:02d}"),
        title=data.get("title") or "",
        kind=kind, billing=billing,
        ref_date=data.get("ref_date") or None, created_by=actor)
    if data.get("rows"):
        set_variation_items(v, data["rows"], actor)
    audit("project", project.id, "VARIATION_CREATED", actor=actor,
          detail={"ref": v.ref})
    return v, None


def set_variation_items(variation, rows, actor):
    from django.db import transaction
    from .models import ProgressClaimItem, VariationItem
    # Editable in any state: a change to a priced VO simply invalidates
    # whatever approval it had and sends it back to draft. An APPROVED VO
    # (owner 2026-08-11) stays editable only until a claim beyond draft
    # carries it — its item rows CASCADE into claim lines, so past a
    # submitted/certified claim the correction must be a fresh variation.
    approved_edit = variation.status == "APPROVED"
    reopened = variation.status != "DRAFT"
    if approved_edit:
        from django.db.models import Q
        claimed = (ProgressClaimItem.objects
                   .filter(variation_item__variation=variation)
                   .exclude(claim__status__in=("DRAFT", "REJECTED"))
                   .filter(Q(cumulative_pct__gt=0) | Q(cumulative_qty__gt=0)
                           | Q(cumulative_qty_install__gt=0)).exists())
        if claimed:
            return None, ("A submitted or certified claim already carries "
                          "value against this variation — raise a correcting "
                          "variation (addition / omission) instead of "
                          "editing it.")
    items = _variation_items(variation, rows)
    with transaction.atomic():
        variation.items.all().delete()   # cascades draft-claim VO lines only
        VariationItem.objects.bulk_create(items)
        if reopened:
            # Changing a VO invalidates its approval (owner 2026-08-11): it
            # returns to DRAFT, leaves the revised contract sum, and runs the
            # PD → Employer chain again. Draft claims regain its lines on
            # re-approval.
            was = variation.status
            variation.status = "DRAFT"
            variation.pd_approved_by = None
            variation.pd_approved_at = None
            variation.sent_at = None
            variation.save(update_fields=["status", "pd_approved_by",
                                          "pd_approved_at", "sent_at"])
            audit("project", variation.project_id, "VARIATION_REOPENED",
                  actor=actor, detail={"ref": variation.ref,
                                       "reason": f"edited while {was}"})
    audit("project", variation.project_id, "VARIATION_SAVED", actor=actor,
          detail={"ref": variation.ref, "gross": str(variation.gross),
                  "approved_edit": approved_edit})
    return variation, None


def set_variation_remarks(variation, entries, actor):
    """Write the remarks against a variation's lines, and nothing else.

    A remark is a note beside the price — the rate's reference, what it
    allows for — not part of it. Saving the lines sends an approved
    variation back to draft and is refused once a claim carries it, and
    neither should happen because somebody added where a rate came from
    (owner 2026-12-13). So remarks have their own way in: any status, the
    figures untouched, each change on the record. `entries` is
    [{"id": line id, "remarks": text}]; a line that is not this
    variation's is ignored."""
    wanted = {}
    for e in entries or []:
        try:
            wanted[int(e.get("id"))] = str(e.get("remarks") or "").strip()
        except (AttributeError, TypeError, ValueError):
            continue
    changes = []
    for it in variation.items.filter(id__in=list(wanted)):
        text = wanted[it.id]
        if text == (it.remarks or ""):
            continue
        changes.append({"line": it.item_code or it.description[:40],
                        "from": it.remarks, "to": text})
        it.remarks = text
        it.save(update_fields=["remarks"])
    if changes:
        audit("project", variation.project_id, "VARIATION_REMARKS",
              actor=actor, detail={"ref": variation.ref,
                                   "status": variation.status,
                                   "changes": changes})
    return len(changes), None


def set_variation_meta(variation, data, actor):
    """Edit a draft variation's header (title/kind/ref/date)."""
    if variation.status != "DRAFT":
        return None, "Only a draft variation can be edited."
    for f in ("ref", "title", "kind"):
        if f in data:
            setattr(variation, f, data.get(f) or getattr(variation, f))
    if "ref_date" in data:
        variation.ref_date = data.get("ref_date") or None
    if variation.kind == "OMISSION" and variation.billing != "CLAIM":
        if variation.claims.exists():
            return None, ("This variation has claims of its own — it cannot "
                          "become an omission.")
        variation.billing = "CLAIM"
    variation.save(update_fields=["ref", "title", "kind", "ref_date",
                                  "billing"])
    return variation, None


# ---- Variations claimed separately (owner 2026-11-22) --------------------
# Some clients keep variations out of the main scope: not in the main
# claims, not on their invoices. Such a VO (billing=SEPARATE) has a claim
# series of its own — ProgressClaim rows that point at it — which runs the
# usual application → certificate → tax invoice, with the contract's
# retention and advance terms applied to the VO's value.

def main_claims(project):
    """The project's main-contract claims — without the claims of variations
    billed on their own."""
    return project.claims.filter(variation__isnull=True)


def vo_claim_position(variation):
    """Where a separately claimed variation stands: its value, the gross
    certified on its claims to date, and what is left to certify."""
    value = _q2(variation.gross)
    last = (variation.claims.filter(status__in=("CERTIFIED", "PAID"))
            .order_by("-seq").first())
    certified = (_q2(claim_valuation(last)["waterfall"]["k4_variations"])
                 if last else ZERO)
    return {"value": value, "certified": certified,
            "remaining": max(value - certified, ZERO)}


def _vo_claimed(variation):
    """Main-claim lines (any state but rejected) carrying value against a VO."""
    from .models import ProgressClaimItem
    return (ProgressClaimItem.objects
            .filter(variation_item__variation=variation,
                    claim__variation__isnull=True)
            .exclude(claim__status="REJECTED")
            .filter(Q(cumulative_pct__gt=0) | Q(cumulative_qty__gt=0)
                    | Q(cumulative_qty_install__gt=0)))


def vo_billing_lock(variation):
    """Why the billing choice can no longer change, or "" while it can —
    work is claimed one way or the other, never both."""
    if variation.kind == "OMISSION":
        return ("An omission reduces the contract — it stays with the main "
                "claims.")
    if variation.billing == "SEPARATE":
        first = variation.claims.order_by("seq").first()
        if first is not None:
            return (f"{first.ref} has been raised for this variation — "
                    "delete its claims first.")
        return ""
    line = _vo_claimed(variation).select_related("claim").first()
    if line is not None:
        return (f"{line.claim.ref} carries value against this variation — "
                "it is being billed through the main claims.")
    return ""


def _seed_vo_into_drafts(variation):
    """Open draft claims gain an approved VO's lines (idempotent)."""
    from .models import ProgressClaimItem
    for c in main_claims(variation.project).filter(status="DRAFT") \
            .exclude(claim_type="ADVANCE"):
        have = set(c.items.filter(variation_item__variation=variation)
                   .values_list("variation_item_id", flat=True))
        ProgressClaimItem.objects.bulk_create([
            ProgressClaimItem(claim=c, source="VO", variation_item=it)
            for it in variation.items.all()
            if not it.is_heading and it.id not in have])


def set_variation_billing(variation, billing, actor):
    """Move a variation between the main claims and a claim series of its
    own. Allowed at any stage until it has been claimed either way."""
    from .models import ProgressClaimItem
    if billing not in ("CLAIM", "SEPARATE"):
        return None, "Choose how this variation is billed."
    if billing == variation.billing:
        return variation, None
    lock = vo_billing_lock(variation)
    if lock:
        return None, lock
    with transaction.atomic():
        variation.billing = billing
        variation.save(update_fields=["billing", "updated_at"])
        if billing == "SEPARATE":
            # its (empty) lines leave the working main claims; a submitted
            # or certified claim keeps its zero lines as printed
            ProgressClaimItem.objects.filter(
                variation_item__variation=variation,
                claim__variation__isnull=True,
                claim__status="DRAFT").delete()
        elif variation.status == "APPROVED":
            _seed_vo_into_drafts(variation)
    audit("project", variation.project_id, "VARIATION_BILLING", actor=actor,
          detail={"ref": variation.ref, "billing": billing})
    return variation, None


# QS drafts → Director approves internally → sent to the Employer → the
# Employer approves (recorded by the QS with date + reference). Anything
# short of APPROVED can be pulled back to DRAFT for rework.
VARIATION_FLOW = {
    "DRAFT": {"PD_PENDING"},
    "PD_PENDING": {"PD_APPROVED", "DRAFT"},
    "PD_APPROVED": {"SUBMITTED", "DRAFT"},
    "SUBMITTED": {"APPROVED", "REJECTED", "DRAFT"},
    "APPROVED": set(),          # locked once approved (feeds claims)
    "REJECTED": {"DRAFT"},
}
VO_INTERNAL_APPROVERS = ("DIRECTOR", "ADMIN")


def variation_by_queue_ref(ref):
    """Resolve "<project code> VO-NN" (the queue/phone key for a variation,
    which is not a Document) back to the row. Project codes may contain
    spaces; the VO ref never does, so split from the right."""
    from .models import Variation
    code, _, vo_ref = (ref or "").rpartition(" ")
    if not code or not vo_ref:
        return None
    return (Variation.objects.select_related("project__site", "created_by")
            .filter(project__code=code, ref=vo_ref).first())


def set_variation_status(variation, to_status, actor, data=None):
    from django.utils import timezone
    data = data or {}
    allowed = VARIATION_FLOW.get(variation.status, set())
    if to_status not in allowed:
        return None, f"Cannot move a {variation.status} variation to {to_status}."
    if to_status == "PD_PENDING" and not variation.items.exists():
        return None, "Add at least one variation item before sending it to the PD."
    fields = ["status"]
    if to_status == "PD_APPROVED":
        if actor.role not in VO_INTERNAL_APPROVERS:
            return None, "The Director approves a variation internally."
        variation.pd_approved_by = actor
        variation.pd_approved_at = timezone.now()
        fields += ["pd_approved_by", "pd_approved_at"]
    if to_status == "SUBMITTED":
        variation.sent_at = timezone.localdate()
        fields.append("sent_at")
    if to_status == "APPROVED":
        # The Employer's approval is a fact with a date and a reference — not
        # a button. Without them "Approved" says nothing about who agreed.
        from datetime import date as _date
        try:
            on = _date.fromisoformat(str(data.get("employer_approved_on") or ""))
        except ValueError:
            return None, "Enter the date the Employer approved this variation."
        ref = (data.get("employer_ref") or "").strip()
        if not ref:
            return None, ("Enter the Employer's reference — the letter, email "
                          "or instruction that approved it.")
        variation.employer_approved_on = on
        variation.employer_ref = ref
        fields += ["employer_approved_on", "employer_ref"]
    if to_status == "DRAFT":
        # Pulled back for rework: whatever was approved no longer stands.
        variation.pd_approved_by = None
        variation.pd_approved_at = None
        variation.sent_at = None
        fields += ["pd_approved_by", "pd_approved_at", "sent_at"]
    variation.status = to_status
    variation.save(update_fields=fields)
    if to_status == "APPROVED" and variation.billing == "CLAIM":
        # Open draft claims gain this VO's lines (idempotent) — covers both a
        # first approval and a re-approval after an approved-VO edit, so the
        # QS's working claim doesn't need recreating (owner 2026-08-11). A
        # variation claimed separately never enters a main claim.
        _seed_vo_into_drafts(variation)
    elif to_status == "APPROVED":
        # ...and a separately claimed one, edited and re-approved while a
        # claim of its own was in draft, gets its lines back on that claim
        from .models import ProgressClaimItem
        for c in variation.claims.filter(status="DRAFT") \
                .exclude(claim_type="ADVANCE"):
            have = set(c.items.values_list("variation_item_id", flat=True))
            ProgressClaimItem.objects.bulk_create([
                ProgressClaimItem(claim=c, source="VO", variation_item=it)
                for it in variation.items.all()
                if not it.is_heading and it.id not in have])
    audit("project", variation.project_id, f"VARIATION_{to_status}",
          actor=actor, detail={"ref": variation.ref,
                               "note": (data.get("comment") or "")[:300]})
    return variation, None


def contract_summary(project):
    """The IPA contract block: original sum + approved VOs = revised sum;
    submitted-not-approved VOs are provisions in the forecast (IPA §C–E)."""
    from decimal import Decimal
    original = Decimal(str(project.contract_value or 0))
    vos = list(project.variations.exclude(status__in=("DRAFT", "REJECTED"))
               .prefetch_related("items"))

    def signed(status, billing):
        return sum((v.signed_total for v in vos
                    if v.status in status and v.billing == billing),
                   Decimal("0"))

    INTERNAL = ("PD_PENDING", "PD_APPROVED")
    approved_net = signed(("APPROVED",), "CLAIM")
    pending_net = signed(("SUBMITTED",), "CLAIM")
    revised = original + approved_net
    # Variations claimed separately stand beside the contract sum the main
    # claims are valued on, not inside it (owner 2026-11-22). The `_all`
    # figures are the whole job — what the company reads its order book by.
    sep_approved = signed(("APPROVED",), "SEPARATE")
    sep_pending = signed(("SUBMITTED",), "SEPARATE")
    sep_internal = signed(INTERNAL, "SEPARATE")
    internal_net = signed(INTERNAL, "CLAIM")
    return {
        "original": original,
        "approved_net": approved_net,
        "revised": revised,
        "pending_net": pending_net,          # with the Employer
        "internal_net": internal_net,        # not yet sent to the Employer
        "forecast": revised + pending_net,
        "separate_approved": sep_approved,
        "separate_pending": sep_pending,
        "separate_internal": sep_internal,
        "approved_all": approved_net + sep_approved,
        "project_value": revised + sep_approved,
        "pending_all": pending_net + sep_pending,
        "internal_all": internal_net + sep_internal,
        "forecast_all": revised + sep_approved + pending_net + sep_pending,
    }


# ---- Progress claims (interim payment applications / IPCs) ---------------

def create_claim(project, data, actor):
    """Open a new interim claim. Locks the BOQ (the contract baseline is now
    frozen), snapshots the money terms, and pre-populates one line per priced
    BOQ item and approved-variation item — each seeded from the previous
    claim's cumulative valuation so the QS only bumps the figures that moved."""
    from .models import ProgressClaim, ProgressClaimItem
    if data.get("variation_id"):
        return _create_vo_claim(project, data, actor)
    claim_type = data.get("claim_type") or "INTERIM"
    boq = getattr(project, "boq", None)
    is_advance = claim_type == "ADVANCE"
    if is_advance:
        # The advance is a flat % of the contract value — it needs the terms,
        # not a BOQ, and it carries no work lines.
        if not project.contract_value:
            return None, "Set the project's contract value first."
        if not _dec(project.advance_payment_pct):
            return None, ("Set the advance payment % in the project's contract "
                          "terms first.")
    else:
        is_unit = boq is not None and boq.mode == "UNIT"
        has_lines = boq is not None and (
            boq.categories.exists() if is_unit else boq.items.exists())
        if boq is None or not has_lines:
            return None, "Add a BOQ before raising a claim."
        if not boq.is_locked:
            boq.is_locked = True
            boq.save(update_fields=["is_locked"])

    seq = (main_claims(project).aggregate(m=Max("seq"))["m"] or 0) + 1
    previous = main_claims(project).order_by("-seq").first()
    gst = _dec(project.output_gst_pct)
    default_basis = ("MEASURED" if project.contract_type == "REMEASUREMENT"
                     else "PERCENT")
    # A unit-based BOQ is naturally claimed by units complete (e.g. 4 of 11
    # villas), so its default basis is measured — priced categories value by
    # quantity, lump bills always by % (owner 2026-07-30).
    if not is_advance and boq is not None and boq.mode == "UNIT":
        default_basis = "MEASURED"
    claim = ProgressClaim.objects.create(
        project=project, seq=seq, ref=(data.get("ref") or f"IPA-{seq:02d}"),
        claim_type=data.get("claim_type") or "INTERIM",
        # The basis is a contract property: the first claim sets it, every
        # later claim inherits it (a % / measured-qty mix between claims broke
        # the previous-value read — owner 2026-07-30).
        basis=(previous.basis if previous
               else (data.get("basis") or default_basis)),
        work_done_upto=data.get("work_done_upto") or None, previous=previous,
        advance_pct=_dec(project.advance_payment_pct) or ZERO,
        # The recovery rate carries forward from the previous claim (so an
        # agreed rate set once sticks); defaults to the advance % (pro-rata).
        recovery_pct=(previous.recovery_pct if previous
                      else _dec(project.advance_payment_pct) or ZERO),
        retention_pct=_dec(project.retention_pct) or ZERO,
        gst_pct=gst if gst is not None else Decimal("8"),
        material_on_site=(previous.material_on_site if previous else ZERO),
        material_off_site=(previous.material_off_site if previous else ZERO),
        retention_released=(previous.retention_released if previous else ZERO),
        created_by=actor)

    prev_map = {}
    if previous:
        for pci in previous.items.all():
            prev_map[(pci.source, pci.boq_item_id, pci.variation_item_id,
                      pci.boq_category_id)] = pci
    new_items = []
    # An advance claim carries no work lines — its value is the flat advance %.
    if not is_advance and boq and boq.mode == "UNIT":
        # Unit BOQ: one claim line per detail WORK under each bill (valued by
        # units done × its per-unit amount). A lump bill — or a category with
        # no captured detail — stays a single category line. A SPLIT-RATE
        # category claims at category level (units delivered / installed,
        # owner 2026-08-10) — unless the BOQ is set to DETAIL claiming (owner
        # 2026-08-11, MXR): then the client certifies ACTUAL material
        # quantities, one line per build-up material.
        detail_split = boq.claim_level == "DETAIL"
        for cat in boq.categories.all():
            items = list(cat.items.all())
            if items and not cat.is_lump and (not cat.has_split_rates
                                              or detail_split):
                for it in items:
                    pci = prev_map.get(("BOQ", it.id, None, None))
                    new_items.append(ProgressClaimItem(
                        claim=claim, source="BOQ", boq_item=it,
                        **_carry(pci, claim.basis)))
            else:
                pci = prev_map.get(("CAT", None, None, cat.id))
                new_items.append(ProgressClaimItem(
                    claim=claim, source="CAT", boq_category=cat,
                    **_carry(pci, claim.basis)))
    if not is_advance and boq and boq.mode != "UNIT":
        for it in boq.items.all():
            if it.is_heading:
                continue
            pci = prev_map.get(("BOQ", it.id, None, None))
            new_items.append(ProgressClaimItem(
                claim=claim, source="BOQ", boq_item=it,
                **_carry(pci, claim.basis)))
    if not is_advance and boq:
        for v in project.variations.filter(
                status="APPROVED",
                billing="CLAIM").prefetch_related("items"):
            for it in v.items.all():
                if it.is_heading:
                    continue
                pci = prev_map.get(("VO", None, it.id, None))
                new_items.append(ProgressClaimItem(
                    claim=claim, source="VO", variation_item=it,
                    **_carry(pci, claim.basis)))
        ProgressClaimItem.objects.bulk_create(new_items)
    # Carry the previous claim's back-charge lines forward (labels + cumulative
    # to date); the QS bumps the cumulative on the new claim.
    if not is_advance and previous:
        from .models import ClaimDeduction
        ClaimDeduction.objects.bulk_create([
            ClaimDeduction(claim=claim, label=d.label,
                           cumulative_amount=d.cumulative_amount,
                           before_gst=d.before_gst, kind=d.kind,
                           sort_order=d.sort_order)
            for d in previous.deductions.all()])
    audit("project", project.id, "CLAIM_CREATED", actor=actor,
          detail={"ref": claim.ref, "lines": len(new_items)})
    return claim, None


def set_claim_items(claim, rows, actor):
    """Update the cumulative %-complete / measured qty on a draft claim's
    lines. Rows are [{id, cumulative_pct?, cumulative_qty?}]."""
    from .models import ProgressClaimItem
    if claim.status != "DRAFT":
        return None, "Only a draft claim can be valued."
    by_id = {ci.id: ci for ci in claim.items.all()}
    changed = []
    for r in rows:
        ci = by_id.get(r.get("id"))
        if ci is None:
            continue
        if "cumulative_pct" in r:
            ci.cumulative_pct = _dec(r.get("cumulative_pct"))
        if "cumulative_qty" in r:
            ci.cumulative_qty = _dec(r.get("cumulative_qty"))
        if "cumulative_qty_install" in r:
            ci.cumulative_qty_install = _dec(r.get("cumulative_qty_install"))
        # A figure in the other basis is not "also true" — it is left over.
        # Writing a % on a %-claim clears the quantity; writing a quantity on
        # a measured claim clears the % (owner 2026-09-03).
        if claim.basis == "MEASURED":
            if "cumulative_qty" in r or "cumulative_qty_install" in r:
                ci.cumulative_pct = None
        elif "cumulative_pct" in r:
            ci.cumulative_qty = None
            ci.cumulative_qty_install = None
        changed.append(ci)
    if changed:
        ProgressClaimItem.objects.bulk_update(
            changed, ["cumulative_pct", "cumulative_qty",
                      "cumulative_qty_install"])
    # Keep the retention rate current with the project terms while still a draft.
    _refresh_draft_terms(claim)
    claim.save(update_fields=["retention_pct"])
    audit("project", claim.project_id, "CLAIM_VALUED", actor=actor,
          detail={"ref": claim.ref, "lines": len(changed)})
    return claim, None


def set_claim_deductions(claim, rows, actor):
    """Replace a draft claim's back-charge lines. Rows: [{label,
    cumulative_amount}] — free-form (a preset only feeds the pick-list)."""
    from .models import ClaimDeduction
    if claim.status != "DRAFT":
        return None, "Only a draft claim can be edited."
    cleaned, names = [], set()
    for i, r in enumerate(rows or []):
        label = (r.get("label") or "").strip()
        if not label:
            continue
        # A back charge is followed from claim to claim by its name: two
        # lines of one name on a claim cannot both be carried forward.
        if label.lower() in names:
            return None, (f"Two lines are both called \"{label}\". A back "
                          "charge is followed from claim to claim by its "
                          "name — put them on one line, or name them apart.")
        names.add(label.lower())
        kind = ("WITHHELD" if str(r.get("kind") or "").upper() == "WITHHELD"
                else "BACK_CHARGE")
        cleaned.append(ClaimDeduction(
            claim=claim, label=label, kind=kind,
            cumulative_amount=_dec(r.get("cumulative_amount")) or ZERO,
            # a withheld sum always comes off the certified work
            before_gst=kind == "WITHHELD" or str(r.get("before_gst") or "")
            .lower() in ("1", "true", "yes", "before"),
            sort_order=i))
    claim.deductions.all().delete()
    ClaimDeduction.objects.bulk_create(cleaned)
    audit("project", claim.project_id, "CLAIM_DEDUCTIONS", actor=actor,
          detail={"ref": claim.ref, "lines": len(cleaned)})
    return claim, None


def _create_vo_claim(project, data, actor):
    """Open the next claim of a variation billed outside the main scope
    (owner 2026-11-22). The VO is claimed as the contract is, on its own
    value: an optional advance claim (the contract's advance % of the VO),
    then interim claims valuing its items, less recovery of that advance and
    the contract's retention. The series is the VO's own — numbered within
    it, each claim following the VO's previous one."""
    from .models import (ClaimDeduction, ProgressClaim, ProgressClaimItem,
                         Variation)
    v = (Variation.objects.filter(pk=data.get("variation_id"),
                                  project=project).first())
    if v is None:
        return None, "That variation isn't on this project."
    if v.billing != "SEPARATE":
        return None, (f"{v.ref} is billed with the main claims — set it to "
                      "be claimed separately first.")
    if v.status != "APPROVED":
        return None, (f"{v.ref} is not approved by the Employer yet — it "
                      "can be claimed once it is.")
    claim_type = data.get("claim_type") or "INTERIM"
    is_advance = claim_type == "ADVANCE"
    chain = v.claims.order_by("seq")
    previous = chain.last()
    if previous is not None and previous.status in ("DRAFT", "SUBMITTED"):
        return None, (f"{previous.ref} is still open — finish it before "
                      f"raising the next claim for {v.ref}.")
    if is_advance:
        if not _dec(project.advance_payment_pct):
            return None, ("Set the advance payment % in the project's contract "
                          "terms first.")
        if chain.filter(claim_type="ADVANCE").exists():
            return None, f"{v.ref} already has its advance claim."
        if previous is not None:
            return None, (f"The advance for {v.ref} is claimed before its "
                          "work — a claim already exists for it.")
    elif not any(not it.is_heading for it in v.items.all()):
        return None, f"{v.ref} has no priced items to claim."
    seq = (previous.seq if previous else 0) + 1
    gst = _dec(project.output_gst_pct)
    default_basis = ("MEASURED" if project.contract_type == "REMEASUREMENT"
                     else "PERCENT")
    work_prev = chain.exclude(claim_type="ADVANCE").last()
    claim = ProgressClaim.objects.create(
        project=project, variation=v, seq=seq,
        ref=f"{v.ref}/IPA-{seq:02d}"[:40], claim_type=claim_type,
        basis=(work_prev.basis if work_prev
               else (data.get("basis") or default_basis)),
        work_done_upto=data.get("work_done_upto") or None, previous=previous,
        advance_pct=_dec(project.advance_payment_pct) or ZERO,
        recovery_pct=(previous.recovery_pct if previous
                      else _dec(project.advance_payment_pct) or ZERO),
        retention_pct=_dec(project.retention_pct) or ZERO,
        gst_pct=gst if gst is not None else Decimal("8"),
        retention_released=(previous.retention_released if previous
                            else ZERO),
        created_by=actor)
    if not is_advance:
        prev_map = {}
        if previous:
            for pci in previous.items.all():
                prev_map[pci.variation_item_id] = pci
        ProgressClaimItem.objects.bulk_create([
            ProgressClaimItem(claim=claim, source="VO", variation_item=it,
                              **_carry(prev_map.get(it.id), claim.basis))
            for it in v.items.all() if not it.is_heading])
        if previous:
            ClaimDeduction.objects.bulk_create([
                ClaimDeduction(claim=claim, label=d.label,
                               cumulative_amount=d.cumulative_amount,
                               before_gst=d.before_gst, kind=d.kind,
                               sort_order=d.sort_order)
                for d in previous.deductions.all()])
    audit("project", project.id, "CLAIM_CREATED", actor=actor,
          detail={"ref": claim.ref, "type": claim.claim_type,
                  "variation": v.ref})
    return claim, None


def _refresh_draft_terms(claim):
    """Re-snapshot the money terms that are driven by the project's contract
    terms onto a DRAFT claim. Fixes the case where a claim was opened before the
    retention % (or GST) was entered on the project — the snapshot taken at
    creation was 0 and never caught up (owner 2026-07-27). Certified claims keep
    their frozen snapshot untouched."""
    if claim.status != "DRAFT":
        return
    claim.retention_pct = _dec(claim.project.retention_pct) or ZERO


def set_claim_meta(claim, data, actor):
    """Edit a draft claim's header — type, basis, date, and the cumulative
    material-on/off-site and retention-release figures the QS enters direct."""
    if claim.status != "DRAFT":
        return None, "Only a draft claim can be edited."
    # Later claims inherit the previous basis by default, but the client can
    # demand a switch mid-contract (owner 2026-08-11: North Jetty moved from
    # % to site measurements). Safe because every prior claim is revalued by
    # ITS OWN stored basis (the 2026-07-30 mixed-basis fix) — the change is
    # audited rather than blocked.
    if ("basis" in data and claim.previous_id
            and data["basis"] and data["basis"] != claim.basis):
        audit("project", claim.project_id, "CLAIM_BASIS_CHANGED", actor=actor,
              detail={"ref": claim.ref, "from": claim.basis,
                      "to": data["basis"]})
    switched = ("basis" in data and data["basis"]
                and data["basis"] != claim.basis)
    for f in ("ref", "claim_type", "basis", "note"):
        if f in data:
            setattr(claim, f, data.get(f) or getattr(claim, f))
    if switched:
        # The moment IPA-02 moved from measured to %, its quantities became
        # leftovers. Clear them here rather than let them ride.
        clear_other_basis(claim, actor)
    if "work_done_upto" in data:
        claim.work_done_upto = data.get("work_done_upto") or None
    for f in ("material_on_site", "material_off_site", "retention_released"):
        if f in data:
            setattr(claim, f, _dec(data.get(f)) or ZERO)
    if "recovery_pct" in data:
        claim.recovery_pct = _dec(data.get("recovery_pct")) or ZERO
    for f in ("advance_recovered_override", "retention_held_override"):
        if f in data:
            # blank/None clears the override → back to the rate formula
            v = data.get(f)
            setattr(claim, f, _dec(v) if v not in (None, "") else None)
    # Keep the retention rate current with the project terms while still a draft.
    _refresh_draft_terms(claim)
    claim.save()
    return claim, None


CLAIM_FLOW = {
    "DRAFT": {"SUBMITTED"},
    "SUBMITTED": {"CERTIFIED", "REJECTED", "DRAFT"},
    "CERTIFIED": {"PAID", "DRAFT"},   # DRAFT = Admin reopens to amend
    "PAID": set(),
    "REJECTED": {"DRAFT"},
}


def reopen_blocked_by(claim):
    """The later claim that stops a certified claim being reopened, or None
    (owner 2026-12-05). A later claim reads this one live — its previous
    quantities and what was previously certified — so amending this one
    would quietly change a certificate and an invoice the client already
    has. A later claim still in draft (or rejected) follows the change, so
    it does not stop it; one submitted, certified or paid does."""
    from .models import ProgressClaim
    return (ProgressClaim.objects.filter(previous=claim)
            .exclude(status__in=("DRAFT", "REJECTED")).order_by("id").first())


def set_claim_status(claim, to_status, actor):
    from django.utils import timezone
    allowed = CLAIM_FLOW.get(claim.status, set())
    if to_status not in allowed:
        return None, f"Cannot move a {claim.status} claim to {to_status}."
    if (to_status == "SUBMITTED" and claim.claim_type != "ADVANCE"
            and not claim.items.exists()):
        return None, "Value at least one line before submitting the claim."
    # Certifying an IPA is the Director's clearance — the QS prepares and
    # submits, the Director signs it off (owner 2026-07-24).
    if to_status == "CERTIFIED" and actor.role not in ("DIRECTOR", "ADMIN"):
        return None, "Only a Director can certify (clear) a claim."
    # Reopening a certified claim to amend it (e.g. correct a back charge) is an
    # Admin action — the invoice number is kept (owner 2026-07-25).
    if (claim.status == "CERTIFIED" and to_status == "DRAFT"
            and actor.role != "ADMIN"):
        return None, "Only an Admin can reopen a certified claim to amend it."
    if claim.status == "CERTIFIED" and to_status == "DRAFT":
        later = reopen_blocked_by(claim)
        if later is not None:
            return None, (f"{later.ref} has been {later.status.lower()} "
                          f"after {claim.ref} and is built on it — "
                          f"{claim.ref} can no longer be reopened.")
    claim.status = to_status
    fields = ["status"]
    if to_status == "CERTIFIED":
        claim.certified_by = actor
        claim.certified_at = timezone.now()
        fields += ["certified_by", "certified_at"]
        # a claim billed through manual invoices issues none of its own
        if not claim.invoice_no and not claim.billing_invoices.filter(
                is_void=False).exists():
            claim.invoice_no = _next_invoice_no()
            fields.append("invoice_no")
    claim.save(update_fields=fields)
    # An invoice raised ahead of the claim that covers it is closed at the
    # moment that claim is certified — that is when the same money becomes
    # billed a second time, and the link is what stops it. Reopening a claim
    # reopens them with it: an invoice must not sit closed against a
    # certificate that no longer stands (owner 2026-09-01).
    if to_status in ("CERTIFIED", "PAID"):
        claim.superseded_invoices.filter(superseded_at__isnull=True).update(
            superseded_at=timezone.now())
    elif to_status == "DRAFT":
        claim.superseded_invoices.update(superseded_at=None)
    audit("project", claim.project_id, f"CLAIM_{to_status}", actor=actor,
          detail={"ref": claim.ref})
    return claim, None


# Where the variation lines of a claim sit, on a contract of several BOQs.
VO_GROUP = "Variations"


def _heading_map(items):
    """Map each priced item id → the title of the heading row above it, walking
    the schedule in order. Bills are defined by heading rows (the QS ticks a row
    as a bill/section title), so a priced line belongs to the nearest heading
    above it — its own `section` box is an optional finer sub-tag."""
    out, current = {}, ""
    for it in items:                       # Meta ordering: sort_order, id
        if it.is_heading:
            current = (it.section or it.description or "").strip()
        else:
            out[it.id] = current
    return out


def _effective_section(line, source, boq_head, vo_head):
    """A priced line's section for the bill/section rollup: its own Section tag
    if set, otherwise the heading (bill) above it, otherwise '—'."""
    own = (line.section or "").strip()
    if own:
        return own
    heading = (boq_head if source == "BOQ" else vo_head).get(line.id, "")
    return heading or "—"


def _done_label(basis, ln):
    """What the "Done" column says, decided by the CLAIM's basis.

    It used to be decided by which field happened to hold a value: a
    quantity keyed during a measured phase survived the switch to % and was
    printed on a %-basis application beside amounts computed from the
    percentage — 268 lines of IPA-02 on MXR A,C&F read "200.00 mt" against a
    BOQ quantity of 30 (owner 2026-09-03)."""
    def num(v, places=2):
        return f"{(v or ZERO):,.{places}f}"
    measured = basis == "MEASURED" and not ln.get("is_percent_only")
    if measured and ln.get("is_split"):
        return (f"M {num(ln.get('cumulative_qty'))} · "
                f"W {num(ln.get('cumulative_qty_install'))}")
    if measured:
        return (f"{num(ln.get('cumulative_qty'))} {ln.get('unit') or ''}"
                .rstrip())
    if ln.get("cumulative_pct") is None:
        return "—"
    return f"{num(ln['cumulative_pct'])}%"


def _apply_basis_to_lines(basis, lines):
    """Label every line by basis and blank the OTHER basis's figures in the
    dicts, so no renderer — PDF, Excel, portal — can show a stale one."""
    for ln in lines:
        ln["done"] = _done_label(basis, ln)
        if basis != "MEASURED" or ln.get("is_percent_only"):
            for k in ("cumulative_qty", "cumulative_qty_install",
                      "previous_qty", "previous_qty_install"):
                if k in ln:
                    ln[k] = None
    return lines


def _carry(pci, basis):
    """The figures a new claim inherits from the previous one — only the
    ones its basis reads. Copying both let a stale quantity ride from claim
    to claim forever."""
    if pci is None:
        return {"cumulative_pct": None, "cumulative_qty": None,
                "cumulative_qty_install": None}
    if basis == "MEASURED":
        return {"cumulative_pct": pci.cumulative_pct,
                "cumulative_qty": pci.cumulative_qty,
                "cumulative_qty_install": pci.cumulative_qty_install}
    return {"cumulative_pct": pci.cumulative_pct, "cumulative_qty": None,
            "cumulative_qty_install": None}


def clear_other_basis(claim, actor=None):
    """Blank the figures a claim's basis does not read. Returns how many
    lines changed. Money is unaffected: valuation already ignored them."""
    from .models import ProgressClaimItem
    if claim.basis == "MEASURED":
        return 0            # a % on a measured claim serves percent-only lines
    changed = list(ProgressClaimItem.objects.filter(claim=claim).filter(
        Q(cumulative_qty__isnull=False)
        | Q(cumulative_qty_install__isnull=False)))
    for ci in changed:
        ci.cumulative_qty = None
        ci.cumulative_qty_install = None
    if changed:
        ProgressClaimItem.objects.bulk_update(
            changed, ["cumulative_qty", "cumulative_qty_install"])
        audit("project", claim.project_id, "CLAIM_STALE_QTY_CLEARED",
              actor=actor, detail={"ref": claim.ref, "lines": len(changed)})
    return len(changed)


def _cum_value(basis, cum_pct, cum_qty, contract_amount, rate, sign):
    """Cumulative value of a line: qty×rate for re-measurement, else a % of the
    (signed) contract amount for lump-sum."""
    if basis == "MEASURED":
        return (cum_qty or ZERO) * (rate or ZERO) * sign
    return (cum_pct or ZERO) / Decimal("100") * contract_amount


def _deduction_ledger(claim):
    """Every back charge standing against this claim, by label, as its
    latest claim states it: {key: {label, amount, before_gst, kind,
    claim_id, ref, doc_ref, previous}}.

    Each claim restates the running deduction labels with their cumulative
    amounts, so the latest claim carrying a label holds its true figure —
    but a label dropped from a later claim must not be forgotten, which is
    what made a claim's own net and the differenced cumulative disagree.

    `previous` is what the label stood at before this claim — on whichever
    earlier claim last stated it, not only the one just before: a charge
    left off one claim and restated on the next has still been taken once.
    """
    chain, node = [], claim
    while node is not None:
        chain.append(node)
        node = node.previous
    seen = {}
    for c in reversed(chain):                     # oldest first
        own = c is claim
        for d in c.deductions.all():
            key = d.label.strip().lower()
            before = seen.get(key)
            if before and before["claim_id"] == c.id:
                prior = before["previous"]        # the label twice on a claim
            else:
                prior = before["amount"] if own and before else ZERO
            seen[key] = {
                "label": d.label,
                "amount": Decimal(str(d.cumulative_amount or 0)),
                "before_gst": d.before_gst, "kind": d.kind,
                "claim_id": c.id, "ref": c.ref,
                "doc_ref": c.ipc_ref if c.is_certified else c.ref,
                "previous": prior,
            }
    return seen


def _deductions_to_date(claim, before_gst=False, charges_only=False,
                        ledger=None):
    """Every back charge raised on this claim or any earlier one, on one
    side of GST (the latest claim carrying a label decides which side)."""
    if ledger is None:
        ledger = _deduction_ledger(claim)
    return sum((e["amount"] for e in ledger.values()
                if e["before_gst"] == before_gst
                and not (charges_only and e["kind"] == "WITHHELD")), ZERO)


def _carried_deductions(claim, ledger):
    """Back charges an earlier claim raised that this one does not restate.
    They are still deducted in every cumulative figure, so the screen and
    the certificate list them — MXR IPA-03 re-worded a running charge, the
    old wording stayed deducted beside the new one, and nothing on the page
    said so: the waterfall came out more than its own lines (owner
    2026-12-02). A charge an earlier claim brought back to nothing is
    finished and is not listed."""
    return [{"label": e["label"], "cumulative": e["amount"],
             "previous": e["amount"], "present": ZERO,
             "before_gst": e["before_gst"], "kind": e["kind"],
             "from_id": e["claim_id"], "from_ref": e["ref"],
             "from_doc_ref": e["doc_ref"]}
            for e in ledger.values()
            if e["claim_id"] != claim.id and e["amount"] != 0]


def _claim_net(claim, _cache=None):
    """Net cumulative certified (waterfall line N) — used as the 'previously
    certified' figure of the following claim."""
    if claim is None:
        return ZERO
    return claim_valuation(claim, _cache=_cache)["waterfall"]["net_cumulative"]


def claim_valuation(claim, _cache=None):
    """The full IPA waterfall for one claim: per-line previous/current/
    cumulative values, per-section summary, and the header money cascade
    (gross K → advance recovery L → retention M → net N → less previous P →
    net due Q → output GST R → total). Mirrors the owner's Soneva IPA.

    `_cache` (claim.id → result) short-circuits the recursive
    previously-certified chain and lets register/summary views value each
    claim once — a 1,500-line measured BOQ made the repeated chains the
    page's latency (owner 2026-08-11)."""
    if _cache is not None and claim.id in _cache:
        return _cache[claim.id]
    from collections import OrderedDict
    project = claim.project
    original = Decimal(str(project.contract_value or 0))
    revised = contract_summary(project)["revised"]
    # A variation claimed on its own is valued as a small contract of its
    # own: the "contract sum" its advance and its certificate read is the
    # VO's value (owner 2026-11-22).
    own_vo = claim.variation if claim.variation_id else None
    if own_vo is not None:
        original = revised = Decimal(str(own_vo.gross))
    basis = claim.basis

    prev = claim.previous
    prev_map = {}
    if prev:
        for pci in prev.items.all():
            prev_map[(pci.source, pci.boq_item_id, pci.variation_item_id,
                      pci.boq_category_id)] = pci

    # Bill/section rollup: a priced line belongs to the heading (bill) above it
    # unless it carries its own finer Section tag.
    boq = getattr(project, "boq", None)
    boq_head = _heading_map(boq.items.all()) if boq else {}
    # A contract of several BOQs (FOH, BOH, MEP awarded together): each
    # line says which it is in, so the claim is read and totalled BOQ by
    # BOQ — two of them each have a "Bill No. 1", and by name alone the two
    # ran together in the summary (owner 2026-12-13). A bill of one BOQ, or
    # of none, is valued and shown exactly as before.
    part = dict(boq.packages.values_list("id", "name")) if boq else {}
    if len(part) < 2:
        part = {}
    vo_head = {}
    for v in project.variations.filter(status="APPROVED").prefetch_related(
            "items"):
        vo_head.update(_heading_map(v.items.all()))

    k1 = k4 = ZERO
    lines = []
    for ci in claim.items.select_related(
            "boq_item", "boq_item__category", "variation_item",
            "variation_item__variation", "boq_category"):
        line = ci.line
        if line is None:
            continue
        if ci.source == "CAT":
            # Unit-mode category: priced categories value by units complete
            # (qty × per-unit total); lump bills always by % of their amount.
            # A split-rate category (MXM pool BOQ) certifies material and
            # workmanship independently: two measured quantities per line.
            cat = ci.boq_category
            is_lump = cat.is_lump
            split = (not is_lump) and cat.has_split_rates

            def _split_val(qs, qi):
                return ((qs or ZERO) * (cat.unit_amount_supply or ZERO)
                        + (qi or ZERO) * (cat.unit_amount_install or ZERO))

            line_basis = "PERCENT" if is_lump else basis
            rate = cat.per_unit_total          # 0 for a lump bill
            contract_amt = cat.line_total
            pci = prev_map.get(("CAT", None, None, cat.id))
            if split:
                cum_val = _split_val(ci.cumulative_qty,
                                     ci.cumulative_qty_install)
                prev_val = (_split_val(pci.cumulative_qty,
                                       pci.cumulative_qty_install)
                            if pci else ZERO)
            else:
                cum_val = _cum_value(line_basis, ci.cumulative_pct,
                                     ci.cumulative_qty, contract_amt, rate,
                                     ONE)
                prev_basis = ("PERCENT" if is_lump
                              else (prev.basis if prev else line_basis))
                prev_val = (_cum_value(prev_basis, pci.cumulative_pct,
                                       pci.cumulative_qty, contract_amt, rate,
                                       ONE)
                            if pci else ZERO)
            k1 += cum_val
            lines.append({
                "id": ci.id, "source": "CAT",
                "section": "Unit rate categories",
                "item_code": cat.ref, "description": cat.name,
                "unit": ("" if is_lump else cat.unit),
                "contract_qty": (None if is_lump else cat.qty),
                "rate": (None if is_lump else rate),
                "rate_supply": (cat.unit_amount_supply if split else None),
                "rate_install": (cat.unit_amount_install if split else None),
                "contract_amount": contract_amt,
                "cumulative_pct": ci.cumulative_pct,
                "cumulative_qty": ci.cumulative_qty,
                "cumulative_qty_install": (ci.cumulative_qty_install
                                           if split else None),
                "previous_pct": (pci.cumulative_pct if pci else None),
                "previous_qty": (pci.cumulative_qty if pci else None),
                "previous_qty_install": (pci.cumulative_qty_install
                                         if pci and split else None),
                "is_discount": False, "is_lump": is_lump,
                # A lump bill is claimed by % even on a measured claim; a
                # split category always claims by its two quantities.
                "is_percent_only": is_lump,
                "is_split": split,
                "previous_value": prev_val, "current_value": cum_val - prev_val,
                "cumulative_value": cum_val,
            })
            continue
        is_vo = ci.source == "VO"
        omission = is_vo and line.variation.kind == "OMISSION"
        sign = Decimal("-1") if omission else Decimal("1")
        is_discount = getattr(line, "is_discount", False)
        # A unit-BOQ detail work is claimed by units done (villas) × its
        # per-unit amount; its contract runs across the bill's unit quantity,
        # and the bill is the section.
        unit_detail = (ci.source == "BOQ"
                       and getattr(line, "category_id", None))
        line_rs = line_ri = None          # split M/W rates for the display
        if unit_detail:
            cat = line.category
            units = cat.qty or ONE
            if cat.has_split_rates:
                line_rs, line_ri = (line.rate_supply or ZERO,
                                    line.rate_install or ZERO)
                # DETAIL claiming (owner 2026-08-11, MXR): the client
                # certifies ACTUAL material quantities. Rate is per material
                # unit (material + workmanship legs both derive from the one
                # quantity); the contract qty is the per-unit build-up qty ×
                # the category's unit count.
                rate = line.rate_total
                disp_qty = (line.qty or ZERO) * units
                contract_amt = rate * disp_qty
                disp_unit = line.unit
            else:
                rate = line.amount or ZERO          # this work's amount PER unit
                contract_amt = rate * units
                disp_unit, disp_qty = cat.unit, units
            disp_section = (f"Ref {cat.ref} — {cat.name}" if cat.ref
                            else cat.name)
        else:
            rate = line.rate_total
            contract_amt = (line.amount or ZERO) * sign
            disp_unit, disp_qty = line.unit, line.qty
            disp_section = _effective_section(line, ci.source, boq_head, vo_head)
        line_basis = "PERCENT" if is_discount else basis
        cum_val = _cum_value(line_basis, ci.cumulative_pct, ci.cumulative_qty,
                             contract_amt, rate, sign)
        pci = prev_map.get((ci.source, ci.boq_item_id, ci.variation_item_id,
                            ci.boq_category_id))
        # Value the previous claim's cumulative with ITS OWN basis: a prior
        # claim may have been recorded on % while this one is measured-qty (or
        # vice-versa). Using the current basis read the wrong stored field and
        # showed Previous as 0 — so "this claim" over-stated and, against the
        # header's correctly-revalued previous, the net due went negative
        # (owner 2026-07-30).
        prev_basis = ("PERCENT" if is_discount
                      else (prev.basis if prev else line_basis))
        prev_val = (_cum_value(prev_basis, pci.cumulative_pct,
                               pci.cumulative_qty, contract_amt, rate, sign)
                    if pci else ZERO)
        cur_val = cum_val - prev_val
        if is_vo:
            k4 += cum_val
        else:
            k1 += cum_val
        lines.append({
            "id": ci.id, "source": ci.source,
            "package": ("" if not part else VO_GROUP if is_vo
                        else part.get(getattr(line, "package_id", None), "")),
            "section": disp_section,
            "item_code": line.item_code, "description": line.description,
            "unit": disp_unit, "contract_qty": disp_qty, "rate": rate,
            "rate_supply": line_rs, "rate_install": line_ri,
            "contract_amount": contract_amt,
            "cumulative_pct": ci.cumulative_pct,
            "cumulative_qty": ci.cumulative_qty,
            # The previous claim's locked figure for this line, so the QS can
            # see what carried over vs what they've just changed.
            "previous_pct": (pci.cumulative_pct if pci else None),
            "previous_qty": (pci.cumulative_qty if pci else None),
            "is_discount": is_discount,
            # A discount is a lump credit, always claimed by % — never measured.
            "is_percent_only": is_discount,
            "previous_value": prev_val, "current_value": cur_val,
            "cumulative_value": cum_val,
        })

    k2 = Decimal(str(claim.material_on_site or 0))     # material on site
    k3 = Decimal(str(claim.material_off_site or 0))    # material off site
    k_gross = _q(k1 + k2 + k3 + k4)                    # K gross cumulative

    from .models import ProgressClaim
    advance_total = _q(claim.advance_pct / Decimal("100") * original)  # L1
    # The advance is paid on the Advance claim, then recovered pro-rata as work
    # is valued. It rides the cumulative waterfall as +received / −recovered, so
    # each claim's "now due" comes out right (advance received once, recovery
    # nets it back over the interims).
    has_advance = ProgressClaim.objects.filter(
        project=project, variation=claim.variation_id,
        claim_type=ProgressClaim.Type.ADVANCE,
        seq__lte=claim.seq).exists()
    advance_received = advance_total if has_advance else ZERO        # L0
    if claim.advance_recovered_override is not None:                 # L2
        advance_recovered = min(Decimal(str(claim.advance_recovered_override)),
                                advance_total)
    elif own_vo is not None and not has_advance:
        # a variation recovers only the advance paid on it; none was claimed
        advance_recovered = ZERO
    else:
        advance_recovered = min(
            claim.recovery_pct / Decimal("100") * k_gross, advance_total)
    advance_recovered = _q(advance_recovered)
    # Retention held (M1) — the rate on work + on-site material + variations
    # (never on off-site material), net of the back charges taken before GST:
    # the QS's rule is retention on the work certified after those deductions
    # (owner 2026-09-20, MXR). The QS may pin the exact cumulative held amount
    # with an override before the claim is certified (owner 2026-07-27).
    ledger = _deduction_ledger(claim)
    pre_to_date = _deductions_to_date(claim, True, ledger=ledger)
    # A sum the client withholds against a snag is not a reduction of the
    # work: retention stays on the full work value, or releasing the hold
    # would come back short (owner 2026-10-07).
    charges_to_date = _deductions_to_date(claim, True, charges_only=True,
                                          ledger=ledger)
    if claim.retention_held_override is not None:
        retention_held = _q(claim.retention_held_override)
    else:
        retention_held = _q(claim.retention_pct / Decimal("100")
                            * (k1 + k2 + k4 - charges_to_date))
    retention_released = Decimal(str(claim.retention_released or 0))  # M2
    net_retention = retention_released - retention_held              # M

    # Back charges (client-provided items/services) are a SEPARATE, GST-inclusive
    # supply from the client to us; the client settles them by contra against our
    # payment. They are NOT part of our claim, so GST is charged on the full
    # certified work and the back charges come off AFTER GST as a contra (owner
    # 2026-07-25). Cumulative to date; present = this claim's cumulative less
    # what the same label last stood at on an earlier claim.
    # A back charge is either netted off the certified work BEFORE GST (it
    # reduces the taxable amount) or taken AFTER GST as a GST-inclusive
    # contra. Each line says which (owner 2026-09-19).
    deduction_lines = []
    ded_cum = ded_present = ZERO          # after GST (the contra)
    pre_cum = pre_present = ZERO          # before GST (off the taxable amount)
    for d in claim.deductions.all():
        cum = Decimal(str(d.cumulative_amount or 0))
        pv = ledger[d.label.strip().lower()]["previous"]
        deduction_lines.append({"id": d.id, "label": d.label, "previous": pv,
                                "present": cum - pv, "cumulative": cum,
                                "before_gst": d.before_gst, "kind": d.kind})
        if d.before_gst:
            pre_cum += cum
            pre_present += (cum - pv)
        else:
            ded_cum += cum
            ded_present += (cum - pv)

    # Before-GST back charges are netted off in the cumulative block, above
    # retention, so the certificate reads gross → less back charges → less
    # retention → net certified (owner 2026-09-19). Retention is still taken
    # on the work done. "Previously certified" is the prior claim's net on
    # the same definition, so the amount now due is unchanged by the layout.
    net_cumulative = _q(k_gross + advance_received - advance_recovered
                        - pre_to_date + net_retention)  # N (certified, ex GST)
    previously = _claim_net(prev, _cache=_cache)                     # P
    net_due = net_cumulative - previously                           # Q (taxable)
    taxable_due = net_due
    gst = _q(claim.gst_pct / Decimal("100") * net_due)              # R
    total = net_due + gst                        # total with GST (present)
    net_to_pay = total - ded_present             # less post-GST contra
    # Cumulative-to-date counterparts (for the 4-column IPA summary: the
    # "previous" column is the prior claim's cumulative, "present" = the delta).
    taxable_cumulative = net_cumulative
    gst_cumulative = _q(claim.gst_pct / Decimal("100") * net_cumulative)
    total_cumulative = net_cumulative + gst_cumulative
    # ...less EVERY back charge raised to date, not only the labels repeated
    # on this claim. A deduction convention where each claim restates the
    # running labels works until a claim drops one: NORTH JT IPA-03 carried a
    # back charge of 12,316.17 that IPA-04 did not repeat, so it fell out of
    # the cumulative and reappeared as money owed when the invoice took
    # cumulative-less-previous for its "this claim" column — overstating the
    # amount due by exactly that back charge (owner 2026-08-31).
    net_to_pay_cumulative = total_cumulative - _deductions_to_date(
        claim, ledger=ledger)

    secs, packs = OrderedDict(), OrderedDict()
    for ln in lines:
        s = ln["section"] or "—"
        pk = ln.get("package") or ""
        d = secs.setdefault((pk, s), {"package": pk, "section": s,
                                      "previous": ZERO, "current": ZERO,
                                      "cumulative": ZERO})
        d["previous"] += ln["previous_value"]
        d["current"] += ln["current_value"]
        d["cumulative"] += ln["cumulative_value"]
        if part:
            g = packs.setdefault(pk, {"package": pk, "contract": ZERO,
                                      "previous": ZERO, "current": ZERO,
                                      "cumulative": ZERO})
            g["contract"] += ln["contract_amount"]
            g["previous"] += ln["previous_value"]
            g["current"] += ln["current_value"]
            g["cumulative"] += ln["cumulative_value"]

    _apply_basis_to_lines(claim.basis, lines)
    result = {
        "lines": lines,
        "section_summary": list(secs.values()),
        # each BOQ of a contract of several; [] on any other
        "package_summary": list(packs.values()),
        "deduction_lines": deduction_lines,
        # earlier claims' back charges this claim does not restate
        "carried_deductions": _carried_deductions(claim, ledger),
        "waterfall": {
            "original": original, "revised": revised,
            "k1_work_done": k1, "k2_material_on_site": k2,
            "k3_material_off_site": k3, "k4_variations": k4,
            "k_gross": k_gross,
            "advance_total": advance_total,
            "advance_received": advance_received,
            "advance_recovered": advance_recovered,
            "retention_held": retention_held,
            "retention_released": retention_released,
            "net_retention": net_retention,
            "net_cumulative": net_cumulative,
            "previously_certified": previously,
            "net_due": net_due,
            "deductions_pre_present": pre_present,
            "deductions_pre_cumulative": pre_cum,
            "deductions_pre_to_date": pre_to_date,
            "withheld_cumulative": sum(
                (Decimal(str(d.cumulative_amount or 0))
                 for d in claim.deductions.all() if d.kind == "WITHHELD"),
                ZERO),
            "taxable_due": taxable_due,
            "taxable_cumulative": taxable_cumulative,
            "gst": gst, "total": total,
            "gst_cumulative": gst_cumulative,
            "total_cumulative": total_cumulative,
            "deductions_present": ded_present,
            "deductions_cumulative": ded_cum,
            "net_to_pay": net_to_pay,
            "net_to_pay_cumulative": net_to_pay_cumulative,
        },
    }
    if _cache is not None:
        _cache[claim.id] = result
    return result


# ---- Client receipts + project revenue (money-in, P4) --------------------

def record_client_receipt(project, data, actor):
    """Record money received from the client (USD) against a certified claim.
    Fully settling a certified claim marks it Paid. Returns (receipt, error)."""
    from .models import ClientReceipt, ManualInvoice, ProgressClaim
    amt = _dec(data.get("amount"))
    if amt is None or amt <= ZERO:
        return None, "Enter the amount received."
    if not data.get("received_on"):
        return None, "Enter the date the money was received."
    claim = None
    if data.get("claim_id"):
        claim = ProgressClaim.objects.filter(
            pk=data["claim_id"], project=project).first()
        if claim is None:
            return None, "That claim isn't on this project."
    manual = None
    if data.get("manual_invoice_id"):
        manual = ManualInvoice.objects.filter(
            pk=data["manual_invoice_id"], project=project,
            is_void=False, status="APPROVED").first()
        if manual is None:
            return None, "That invoice isn't on this project."
    receipt = ClientReceipt.objects.create(
        project=project, claim=claim, manual_invoice=manual, amount=amt,
        received_on=data["received_on"], reference=data.get("reference") or "",
        note=data.get("note") or "", recorded_by=actor)
    if claim and claim.status == "CERTIFIED":
        due = claim_valuation(claim)["waterfall"]["net_to_pay"]
        got = (ClientReceipt.objects.filter(claim=claim)
               .aggregate(s=Sum("amount"))["s"] or ZERO)
        if got >= due:
            set_claim_status(claim, "PAID", actor)
    audit("project", project.id, "CLIENT_RECEIPT", actor=actor,
          detail={"amount": str(amt), "claim": claim.ref if claim else None})
    return receipt, None


def delete_client_receipt(receipt, actor):
    pid, amt = receipt.project_id, str(receipt.amount)
    receipt.delete()
    audit("project", pid, "CLIENT_RECEIPT_DELETED", actor=actor,
          detail={"amount": amt})
    return None


def vo_claim_revenue(project, _cache=None):
    """The certified claims of variations billed outside the main scope, in
    order within each VO: [{claim, on, value, waterfall, last}] where `value`
    is the gross work that claim added (ex-GST, before retention and
    recovery — the revenue it earns), `on` the day it was certified and
    `last` marks the VO's latest certificate."""
    out = []
    for v in project.variations.filter(billing="SEPARATE"):
        prev = ZERO
        rows = []
        for c in v.claims.filter(
                status__in=("CERTIFIED", "PAID")).order_by("seq"):
            w = claim_valuation(c, _cache=_cache)["waterfall"]
            rows.append({"claim": c, "waterfall": w, "last": False,
                         "value": w["k_gross"] - prev,
                         "on": (c.certified_at.date() if c.certified_at
                                else None)})
            prev = w["k_gross"]
        if rows:
            rows[-1]["last"] = True
        out += rows
    return out


def project_revenue_summary(project, _cache=None):
    """The project's money-in position (USD): certified revenue to date (gross
    value of work certified, ex-GST), amount billed incl GST, retention still
    held, client money received and what's still outstanding."""
    from .models import ClientReceipt
    csum = contract_summary(project)
    certified = list(main_claims(project).filter(
        status__in=["CERTIFIED", "PAID"]).order_by("seq"))
    revenue = billed = gst_billed = retention_held = ZERO
    last = None
    for c in certified:
        w = claim_valuation(c, _cache=_cache)["waterfall"]
        gst_billed += w["gst"]
        billed += w["net_to_pay"]           # after back-charge deductions
        last = w
    if last is not None:
        revenue = last["k_gross"]                       # ex-GST earned revenue
        retention_held = last["retention_held"] - last["retention_released"]
    received = (ClientReceipt.objects.filter(project=project)
                .aggregate(s=Sum("amount"))["s"] or ZERO)
    # Variations claimed separately earn on their own certificates, outside
    # the main claims (owner 2026-11-22).
    vo_revenue = ZERO
    for row in vo_claim_revenue(project, _cache=_cache):
        w = row["waterfall"]
        vo_revenue += row["value"]
        gst_billed += w["gst"]
        billed += w["net_to_pay"]
        if row["last"]:
            retention_held += w["retention_held"] - w["retention_released"]
    revenue += vo_revenue
    revised = csum["project_value"]
    boq = getattr(project, "boq", None)
    return {
        "currency": boq.currency if boq else "USD",
        "contract_original": csum["original"],
        "contract_revised": revised,
        "separate_vo_value": csum["separate_approved"],
        "separate_vo_revenue": vo_revenue,
        "certified_revenue": revenue,
        "gst_billed": gst_billed,
        "retention_held": retention_held,
        "billed": billed,
        "received": received,
        "outstanding": billed - received,
        "pct_complete": (revenue / revised * Decimal("100")
                         if revised else ZERO),
        "claims_certified": len(certified),
    }


# ---- Claim / invoice PDFs (P5) -------------------------------------------

def _next_invoice_no():
    """Sequential tax-invoice number carrying the year, reset each year:
    INV-2026-0001 (owner 2026-07-25). Shared across claim invoices and
    Planet-issued manual invoices so numbers never collide."""
    from django.utils import timezone
    from .models import ManualInvoice, ProgressClaim, RentalInvoice, TradingInvoice
    prefix = f"INV-{timezone.now().year}-"
    # One series for the company: project claim invoices, manual invoices
    # and trading tax invoices (owner 2026-09-25).
    n = (ProgressClaim.objects.filter(invoice_no__startswith=prefix).count()
         + ManualInvoice.objects.filter(invoice_no__startswith=prefix).count()
         + TradingInvoice.objects.filter(ref__startswith=prefix).count()
         + RentalInvoice.objects.filter(ref__startswith=prefix).count()
         + 1)
    while (ProgressClaim.objects.filter(invoice_no=f"{prefix}{n:04d}").exists()
           or ManualInvoice.objects.filter(invoice_no=f"{prefix}{n:04d}").exists()
           or TradingInvoice.objects.filter(ref=f"{prefix}{n:04d}").exists()
           or RentalInvoice.objects.filter(ref=f"{prefix}{n:04d}").exists()):
        n += 1
    return f"{prefix}{n:04d}"


_ONES = ["", "one", "two", "three", "four", "five", "six", "seven", "eight",
         "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen",
         "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy",
         "eighty", "ninety"]


def _under_1000(n):
    if n < 20:
        return _ONES[n]
    if n < 100:
        return (_TENS[n // 10] + ("-" + _ONES[n % 10] if n % 10 else "")).strip()
    return (_ONES[n // 100] + " hundred"
            + (" " + _under_1000(n % 100) if n % 100 else "")).strip()


def amount_in_words(amount, currency="USD"):
    """A money amount as words for the invoice/IPA (e.g. 'US Dollars One
    Thousand Five Hundred and 40/100 only')."""
    amount = Decimal(str(amount or 0))
    whole = int(amount)
    cents = int((amount - whole) * 100)
    groups = [("", 0), (" thousand", 1), (" million", 2), (" billion", 3)]
    parts, rest = [], whole
    chunks = []
    while rest > 0:
        chunks.append(rest % 1000)
        rest //= 1000
    if not chunks:
        chunks = [0]
    for i in range(len(chunks) - 1, -1, -1):
        if chunks[i]:
            parts.append(_under_1000(chunks[i]) + groups[i][0])
    words = " ".join(parts).strip() or "zero"
    words = words[:1].upper() + words[1:]
    name = "US Dollars" if currency == "USD" else currency
    return f"{name} {words} and {cents:02d}/100 only"


def _employer(project):
    """The client (Employer) block for a project's IPA / invoice — held on the
    site (the resort relationship); the site the project is billed to, when
    that is not its own."""
    from .billing import client_site
    return _employer_of(client_site(project))


def _employer_of(s):
    """The client block of a site, as printed on what the client is sent."""
    return {
        "name": s.client_name or s.name,
        "address": s.client_address, "contact": s.client_contact,
        "designation": s.client_designation, "tin": s.client_tin,
        "phone": s.client_phone, "email": s.client_email,
    }


def _fmt_money(v, dp=2):
    q = Decimal(1).scaleb(-dp)                    # 0.01 (dp=2) / 0.001 (dp=3)
    v = Decimal(str(v or 0)).quantize(q, rounding=ROUND_HALF_UP)
    if v == 0:
        return "-"
    return f"({-v:,.{dp}f})" if v < 0 else f"{v:,.{dp}f}"


def _summary_carried(add, carried, certified, one="back charge",
                     many="back charges"):
    """The summary rows for back charges earlier claims raised and this one
    does not restate. They are in every cumulative figure below them, so
    without a row the Cumulative and Previous columns do not add up. One is
    named, with the claim it is from; several go on one row, or a project
    that back-charges by the month would grow its certificate a row a
    claim."""
    if not carried:
        return
    ref = "from_doc_ref" if certified else "from_ref"
    refs = list(dict.fromkeys(d[ref] for d in carried))
    if len(carried) == 1:
        d = carried[0]
        label = f"Less: {one} — {d['label']} ({d[ref]})"
    else:
        span = (refs[0] if len(refs) == 1 else
                f"{refs[0]} and {refs[1]}" if len(refs) == 2 else
                f"{refs[0]} to {refs[-1]}")
        label = f"Less: {many} on earlier claims ({span})"
    total = sum((d["cumulative"] for d in carried), ZERO)
    add(label, ZERO, total, total, sign=-1)


def claim_payment_summary(claim, dp=2, for_ipc=False):
    """The 4-column Payment Summary (Contract / Cumulative / Previous / Present)
    the client's IPC uses — present = this claim's cumulative less the previous
    claim's. Amounts pre-formatted (dash for zero, parens for negatives). The IPA
    shows 3 dp (QS working precision); the tax invoice shows 2 dp."""
    val = claim_valuation(claim)
    w = val["waterfall"]
    wp = (claim_valuation(claim.previous)["waterfall"]
          if claim.previous_id else None)

    def P(key):
        return Decimal(str(wp[key])) if wp else ZERO

    revised = Decimal(str(w["revised"]))
    contract_gst = revised * claim.gst_pct / Decimal("100")
    rows = []
    certified = claim.is_certified
    earlier = _summary_carried

    def add(label, contract, cum, prev, style="", sign=1):
        cum, prev = Decimal(str(cum)) * sign, Decimal(str(prev)) * sign
        rows.append({
            "label": label, "style": style,
            "contract": _fmt_money(Decimal(str(contract)) * sign, dp),
            "cumulative": _fmt_money(cum, dp), "previous": _fmt_money(prev, dp),
            "present": _fmt_money(cum - prev, dp)})

    add("Value of work certified to date", revised, w["k_gross"], P("k_gross"))
    if w["advance_received"]:
        add("Advance received", w["advance_total"], w["advance_received"],
            P("advance_received"))
        add("Less: recovery of advance", ZERO, w["advance_recovered"],
            P("advance_recovered"), sign=-1)
    # Back charges netted off before GST sit above retention, in the
    # cumulative block (owner 2026-09-19).
    for d in val["deduction_lines"]:
        if d["before_gst"] and d.get("kind") != "WITHHELD":
            add(f"Less: back charge — {d['label']}", ZERO, d["cumulative"],
                d["previous"], sign=-1)
    carried = val["carried_deductions"]
    earlier(add, [d for d in carried if d["before_gst"]
                  and d["kind"] != "WITHHELD"], certified)
    # ...then what the client is holding against a snag, released on a
    # later claim by lowering its running total (owner 2026-10-07)
    for d in val["deduction_lines"]:
        if d.get("kind") == "WITHHELD":
            add(f"Less: amount withheld — {d['label']}", ZERO,
                d["cumulative"], d["previous"], sign=-1)
    earlier(add, [d for d in carried if d["kind"] == "WITHHELD"], certified,
            one="amount withheld", many="amounts withheld")
    add("Retention", ZERO, w["retention_held"], P("retention_held"), sign=-1)
    if w["retention_released"]:
        add("Retention released", ZERO, w["retention_released"],
            P("retention_released"))
    add("Total amount", revised, w["net_cumulative"], P("net_cumulative"),
        style="total")
    add(f"GST @ {claim.gst_pct:.0f}%", contract_gst, w["gst_cumulative"],
        P("gst_cumulative"))
    add("Total with GST", revised + contract_gst, w["total_cumulative"],
        P("total_cumulative"), style="total")
    # The rest are a GST-inclusive client contra, deducted after GST — not
    # part of the certified claim above. A project can keep them off its
    # certificate and on the invoice alone (owner 2026-10-25).
    if for_ipc and not claim.project.ipc_shows_back_charges:
        add("Net amount to pay", revised + contract_gst,
            w["total_cumulative"], P("total_cumulative"), style="net")
        return rows
    for d in val["deduction_lines"]:
        if d["before_gst"]:
            continue
        add(f"Less: back charge — {d['label']}", ZERO, d["cumulative"],
            d["previous"], sign=-1)
    earlier(add, [d for d in carried if not d["before_gst"]], certified)
    add("Net amount to pay", revised + contract_gst, w["net_to_pay_cumulative"],
        P("net_to_pay_cumulative"), style="net")
    return rows


def _valuation_detail(lines):
    """Group the priced claim lines into bill/section blocks with per-bill
    subtotals and a grand total — the detailed valuation appended to the IPA
    (its length follows the BOQ). Each line carries contract / % done /
    previous / this-claim / cumulative."""
    from collections import OrderedDict
    secs = OrderedDict()
    tot = {"contract": ZERO, "previous": ZERO, "current": ZERO,
           "cumulative": ZERO}
    for ln in lines:
        key = ln["section"] or ""
        pk = ln.get("package") or ""
        g = secs.setdefault((pk, key), {
            "section": key, "package": pk, "lines": [],
            "contract": ZERO, "previous": ZERO,
            "current": ZERO, "cumulative": ZERO})
        g["lines"].append(ln)
        for k in ("contract", "previous", "current", "cumulative"):
            src = {"contract": "contract_amount", "previous": "previous_value",
                   "current": "current_value",
                   "cumulative": "cumulative_value"}[k]
            g[k] += ln[src]
            tot[k] += ln[src]
    out = list(secs.values())
    # A contract of several BOQs: the first bill of each BOQ carries its
    # name (`package_head`) and the last its total (`package_foot`), so the
    # valuation prints BOQ by BOQ with a total for each.
    run = None
    for i, g in enumerate(out):
        if not g["package"]:
            continue
        if run is None or run["package"] != g["package"]:
            run = {"package": g["package"], "contract": ZERO,
                   "previous": ZERO, "current": ZERO, "cumulative": ZERO}
            g["package_head"] = g["package"]
        for k in ("contract", "previous", "current", "cumulative"):
            run[k] += g[k]
        last = i + 1 == len(out) or out[i + 1]["package"] != g["package"]
        if last:
            g["package_foot"] = run
    return out, tot


def claim_pdf_context(claim):
    """Context for the interim payment application / certificate PDF."""
    from .pdf import company_info, logo_src
    project = claim.project
    val = claim_valuation(claim)
    w = val["waterfall"]
    boq = getattr(project, "boq", None)
    ccy = boq.currency if boq else "USD"
    detail_sections, detail_totals = _valuation_detail(val["lines"])
    # A certified application (IPA) is issued as the Interim Payment Certificate
    # (IPC) — same document + figures, relabelled with the certifier's stamp
    # (owner 2026-07-27).
    certified = claim.is_certified
    doc_ref = claim.ipc_ref if certified else claim.ref
    noun = "Certificate" if certified else "Application"
    return {
        "logo_src": logo_src(), "co": company_info(),
        "claim": claim, "project": project,
        "employer": _employer(project), "currency": ccy,
        "waterfall": w, "approved_vos": w["revised"] - w["original"],
        # a variation claimed on its own: the certificate is valued on the
        # VO's value, not the contract sum (owner 2026-11-22)
        "variation": claim.variation if claim.variation_id else None,
        "lines": val["lines"], "sections": val["section_summary"],
        "detail_sections": detail_sections, "detail_totals": detail_totals,
        "summary": claim_payment_summary(claim, dp=3, for_ipc=True),
        "amount_words": amount_in_words(
            w["net_to_pay"] if project.ipc_shows_back_charges
            else w["total"], ccy),
        # the after-GST back charges, when the certificate leaves them out
        "deductions": (val["deduction_lines"]
                       if project.ipc_shows_back_charges else
                       [d for d in val["deduction_lines"] if d["before_gst"]]),
        "type_label": dict(
            claim.Type.choices).get(claim.claim_type, claim.claim_type),
        "is_certified": certified,
        "doc_title": f"INTERIM PAYMENT {noun.upper()}",
        "doc_no_label": f"{noun} No",
        "doc_ref": doc_ref,
        "loa_ref": project.loa_ref,
        "subline": f"{noun} {doc_ref}  ·  {project.code}",
        # Director's digital certification stamp (shown on the IPC).
        "prepared_by": (claim.created_by.full_name
                        if claim.created_by else ""),
        "certified_name": (claim.certified_by.full_name
                           if claim.certified_by else ""),
        "certified_title": _certifier_title(claim.certified_by),
        "certified_at": claim.certified_at,
    }


def variation_pdf_context(v):
    """Context for the client-facing Variation Order PDF.

    A variation changes what the client owes, so it has to leave the building
    as a document they can file and sign — not a row on our screen (owner
    2026-08-22). The commercial question they are being asked is always the
    same one: what does the contract sum become if I approve this? So the
    contract block runs original → variations already approved → this one →
    the resulting sum.
    """
    from decimal import Decimal

    from .pdf import company_info, logo_src
    project = v.project
    boq = getattr(project, "boq", None)
    ccy = boq.currency if boq else "USD"
    original = Decimal(str(project.contract_value or 0))
    # A variation claimed separately stands outside the contract sum the
    # main claims are valued on: it neither moves that sum nor counts in
    # the build-up shown on the other variations (owner 2026-11-22).
    separate = v.billing == "SEPARATE"
    prior = sum((x.signed_total for x in project.variations.filter(
        status="APPROVED", billing="CLAIM").exclude(pk=v.pk)), Decimal("0"))
    before = original + prior
    this_vo = v.signed_total
    after = before + this_vo
    approved = v.status == v.Status.APPROVED
    # Earlier variations that are with the Employer awaiting approval. Four
    # VOs submitted together each read as if it were the first — VO-02 said
    # nothing of VO-01 and showed the original sum (owner 2026-08-22). Listed
    # by ref so the client sees what this one sits on top of; the bottom line
    # becomes the anticipated sum if all of them are approved. Not shown on an
    # approved VO, whose bottom line is the revised contract sum itself.
    if approved:
        # Variations approved before the date+ref rule carry neither, and
        # formatting a missing date threw — the VO PDF 500'd on three live
        # variations rather than printing without it (owner 2026-09-01).
        when = (f" on {v.employer_approved_on:%d %b %Y}"
                if v.employer_approved_on else "")
        status_note = (
            f"Approved by the Employer{when}"
            + (f" · ref {v.employer_ref}" if v.employer_ref else "")
            + (" — claimed and invoiced separately from the main contract"
               if separate else
               " — this variation forms part of the contract"))
        client_status = "Approved by the Employer"
    elif v.status == v.Status.SUBMITTED:
        when = f" on {v.sent_at:%d %b %Y}" if v.sent_at else ""
        status_note = f"Submitted for the Employer's approval{when}"
        client_status = f"Submitted for approval{when}"
    elif v.status == v.Status.REJECTED:
        status_note = client_status = "Rejected by the Employer"
    else:                                   # PD_APPROVED — about to go out
        status_note = "For the Employer's approval"
        client_status = "For the Employer's approval"
    prior_pending = [] if approved or separate else list(
        project.variations.filter(status__in=("PD_APPROVED", "SUBMITTED"),
                                  billing="CLAIM",
                                  seq__lt=v.seq).order_by("seq"))
    pending_net = sum((x.signed_total for x in prior_pending), Decimal("0"))
    anticipated = before + pending_net + this_vo
    items = list(v.items.all())
    # Show the supply/labour split when the variation is priced that way — the
    # client's QS checks a variation rate against the contract BOQ, and this
    # contract's BOQ carries material and labour separately.
    split = any(i.rate_install for i in items)
    # Sections keep the QS's own grouping; a heading row carries no money.
    sections, current = [], None
    for it in items:
        if current is None or it.section != current["section"]:
            current = {"section": it.section, "lines": [],
                       "total": Decimal("0")}
            sections.append(current)
        current["lines"].append({
            "item": it, "is_heading": it.is_heading,
            "remarks": (it.remarks or "").strip(),
            "qty": ("" if it.is_heading or it.qty is None
                    else f"{it.qty:,.2f}"),
            "rate_supply": _fmt_money(it.rate_supply, 2),
            "rate_install": _fmt_money(it.rate_install, 2),
            "rate_total": _fmt_money(it.rate_total, 2),
            "amount": _fmt_money(it.amount, 2),
        })
        current["total"] += it.amount
    for sec in sections:
        sec["total_f"] = _fmt_money(sec["total"], 2)
    return {
        "split": split,
        "cols": 7 if split else 6,
        # the Remarks column is printed only where a line carries one, so a
        # variation without remarks reads as it always has
        "has_remarks": any((i.remarks or "").strip() for i in items),
        "gross_f": _fmt_money(v.gross, 2),
        "signed_total_f": _fmt_money(this_vo, 2),
        "original_f": _fmt_money(original, 2),
        "prior_approved_f": _fmt_money(prior, 2),
        "sum_before_f": _fmt_money(before, 2),
        "sum_after_f": _fmt_money(after, 2),
        "prior_pending": [{"ref": x.ref, "amount_f": _fmt_money(
            x.signed_total, 2)} for x in prior_pending],
        "prior_pending_refs": ", ".join(x.ref for x in prior_pending),
        "prior_pending_net_f": _fmt_money(pending_net, 2),
        "prior_pending_net": pending_net,
        "anticipated_f": _fmt_money(anticipated, 2),
        "anticipated": anticipated,
        "logo_src": logo_src(), "co": company_info(),
        "v": v, "project": project, "employer": _employer(project),
        "currency": ccy, "sections": sections,
        "is_omission": v.kind == v.Kind.OMISSION,
        "kind_label": v.get_kind_display(),
        "gross": v.gross, "signed_total": this_vo,
        "original": original, "prior_approved": prior,
        "sum_before": before, "sum_after": after,
        "amount_words": amount_in_words(abs(this_vo), ccy),
        "is_approved": approved,
        "separate": separate,
        "employer_approved_on": v.employer_approved_on,
        "employer_ref": v.employer_ref,
        "doc_title": "VARIATION ORDER",
        "subline": f"{v.ref}  ·  {project.code}",
        # The client copy speaks the client's language. "Approved" means the
        # EMPLOYER approved it; the Director's internal approval is what lets
        # it go out and is never printed; and it does not say "submitted"
        # until Send has actually been pressed (owner 2026-08-22).
        "client_status": client_status,
        "status_note": status_note,
        "loa_ref": project.loa_ref,
        "prepared_by": v.created_by.full_name if v.created_by_id else "",
    }


def _claim_scope(claim):
    """The work a claim is for, as its documents name it."""
    if not claim.variation_id:
        return claim.project.title
    v = claim.variation
    title = " ".join((v.title or "").split())
    return (f"Variation Order {v.ref}" + (f" ({title})" if title else "")
            + f" — {claim.project.title}")


def invoice_pdf_context(claim):
    """Context for the client tax invoice PDF (the GST bill for this claim)."""
    from .pdf import company_info, logo_src
    project = claim.project
    val = claim_valuation(claim)
    w = val["waterfall"]
    boq = getattr(project, "boq", None)
    ccy = boq.currency if boq else "USD"
    # The tax invoice is the client's GST bill — round the QS's 3 dp working
    # figures back to the conventional 2 dp so the numbers and amount-in-words
    # agree to the cent (owner 2026-07-27).
    inv_net_to_pay = _q2(w["net_to_pay"])
    return {
        "logo_src": logo_src(), "co": company_info(),
        "claim": claim, "project": project,
        "employer": _employer(project), "currency": ccy,
        "type_label": dict(
            claim.Type.choices).get(claim.claim_type, claim.claim_type),
        "net_due": _q2(w["net_due"]), "gst": _q2(w["gst"]),
        "gst_pct": claim.gst_pct,
        "total": _q2(w["total"]), "deductions": val["deduction_lines"],
        "net_to_pay": inv_net_to_pay,
        # Pre-formatted with thousands separators so the advance invoice's
        # figures match the interim invoice's Payment Summary (owner 2026-07-27).
        "net_due_f": _fmt_money(w["net_due"], 2),
        "gst_f": _fmt_money(w["gst"], 2),
        "net_to_pay_f": _fmt_money(inv_net_to_pay, 2),
        "summary": claim_payment_summary(claim, dp=2),
        "is_advance": claim.claim_type == "ADVANCE",
        "advance_pct": claim.advance_pct,
        # what the invoice is for: the project, or the one variation a
        # separately claimed VO's invoice bills (owner 2026-11-22)
        "scope_label": _claim_scope(claim),
        "advance_of": ("variation value" if claim.variation_id
                       else "contract value"),
        "amount_words": amount_in_words(inv_net_to_pay, ccy),
        "subline": f"Invoice {claim.invoice_no or '—'}",
        # The invoice is raised against the certified IPC and cites the contract
        # LOA (owner 2026-07-27).
        "ipc_ref": claim.ipc_ref,
        "loa_ref": project.loa_ref,
        # Prepared-by (QS) + the Director's digital certification stamp.
        "prepared_by": (claim.created_by.full_name
                        if claim.created_by else ""),
        "certified_name": (claim.certified_by.full_name
                           if claim.certified_by else ""),
        "certified_title": _certifier_title(claim.certified_by),
        "certified_at": claim.certified_at,
    }


def _certifier_title(user):
    """A clean role line for the invoice's digital-authorisation stamp."""
    if not user:
        return ""
    return {"DIRECTOR": "Director, Projects",
            "ADMIN": "Administrator"}.get(
        user.role, user.get_role_display())



# ---- workings: the build-up behind a line's cost ------------------------

_OPS = {_ast.Add: _op.add, _ast.Sub: _op.sub, _ast.Mult: _op.mul,
        _ast.Div: _op.truediv, _ast.USub: _op.neg, _ast.UAdd: _op.pos}


def eval_expr(text):
    """A cell's value: a number, or an arithmetic formula written like a
    spreadsheet cell ("=1200/40", "=8*6.5/40"). Only + - * / and brackets;
    anything else is refused rather than run. Returns Decimal or None for
    blank; raises ValueError for a cell that cannot be read."""
    s = str(text or "").strip()
    if not s:
        return None
    if s.startswith("="):
        s = s[1:].strip()
    s = s.replace(",", "")
    try:
        tree = _ast.parse(s, mode="eval")
    except SyntaxError:
        raise ValueError(f"'{text}' is not a number or a formula.")

    def walk(node):
        if isinstance(node, _ast.Expression):
            return walk(node.body)
        if isinstance(node, _ast.Constant) and isinstance(
                node.value, (int, float)) and not isinstance(node.value, bool):
            return Decimal(str(node.value))
        if isinstance(node, _ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](walk(node.left), walk(node.right))
        if isinstance(node, _ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](walk(node.operand))
        raise ValueError(f"'{text}' is not a number or a formula.")
    try:
        return walk(tree)
    except (ZeroDivisionError, InvalidOperation):
        raise ValueError(f"'{text}' divides by zero.")


def set_workings(item, rows, material_markup, labour_markup, actor):
    """Replace a line's build-up and write what it means onto the line:
    material cost (every non-labour row), labour cost (labour rows), each
    leg's markup, and the rates that follow. Returns (workings, error)."""
    from .models import BoqItemWorking
    if item.is_heading or item.is_discount:
        return None, "A heading or a discount line has no working."
    if item.boq.is_locked:
        return None, "The BOQ is locked — a claim has already started."
    allowed_quotes = set(
        item.boq.tender.quotes.values_list("id", flat=True)
    ) if item.boq.tender_id else set()
    parsed = []
    for n, r in enumerate(rows or []):
        kind = str(r.get("kind") or "MATERIAL").upper()
        if kind not in BoqItemWorking.Kind.values:
            return None, f"Row {n + 1}: unknown kind '{kind}'."
        desc = str(r.get("description") or "").strip()[:200]
        if not desc and not str(r.get("qty") or "").strip():
            continue                                    # a blank row
        try:
            qty = eval_expr(r.get("qty"))
            rate = eval_expr(r.get("rate"))
            waste = eval_expr(r.get("waste"))
        except ValueError as e:
            return None, f"Row {n + 1} ({desc or 'blank'}): {e}"
        amount = None
        if qty is not None and rate is not None:
            amount = (qty * rate * (1 + (waste or Decimal("0")) / 100)
                      ).quantize(Decimal("0.001"))
        quote_id = r.get("quote_id") or None
        if quote_id:
            try:
                quote_id = int(quote_id)
            except (TypeError, ValueError):
                return None, f"Row {n + 1}: bad quote reference."
            if quote_id not in allowed_quotes:
                return None, (f"Row {n + 1}: that quote is not filed on this "
                              "tender.")
        parsed.append(BoqItemWorking(
            item=item, sort_order=n, kind=kind, description=desc,
            quote_id=quote_id,
            unit=str(r.get("unit") or "").strip()[:20],
            qty_expr=str(r.get("qty") or "").strip()[:80],
            rate_expr=str(r.get("rate") or "").strip()[:80],
            waste_expr=str(r.get("waste") or "").strip()[:40],
            qty=qty, rate=rate, waste_percent=waste, amount=amount))
    mm = _dec(material_markup)
    lm = _dec(labour_markup)
    with transaction.atomic():
        item.workings.all().delete()
        BoqItemWorking.objects.bulk_create(parsed)
        mat = sum((w.amount for w in parsed
                   if w.kind != "LABOUR" and w.amount is not None),
                  Decimal("0"))
        lab = sum((w.amount for w in parsed
                   if w.kind == "LABOUR" and w.amount is not None),
                  Decimal("0"))
        has_lab = any(w.kind == "LABOUR" for w in parsed)
        item.unit_cost = mat.quantize(Decimal("0.001")) if parsed else None
        item.labour_cost = (lab.quantize(Decimal("0.001"))
                            if has_lab else None)
        item.markup_percent = mm
        item.labour_markup_percent = lm if has_lab else None
        if item.unit_cost is not None and mm is not None:
            item.rate_supply = (item.unit_cost * (1 + mm / 100)
                                ).quantize(Decimal("0.001"))
        if has_lab and lm is not None:
            item.rate_install = (item.labour_cost * (1 + lm / 100)
                                 ).quantize(Decimal("0.001"))
        elif not has_lab:
            item.rate_install = None
        item.save()
        boq = item.boq
        split = boq.items.filter(rate_install__isnull=False).exclude(
            rate_install=0).exists()
        if boq.split_rates != split:
            boq.split_rates = split
            boq.save(update_fields=["split_rates"])
    from .models import Tender
    owner = boq.tender if boq.tender_id else boq.project
    entity = "tender" if isinstance(owner, Tender) else "project"
    audit(entity, owner.id, "BOQ_WORKING_SAVED", actor=actor,
          detail={"item": item.id, "line": (item.item_code
                                            or item.description[:40]),
                  "rows": len(parsed), "material_cost": str(item.unit_cost),
                  "labour_cost": str(item.labour_cost)})
    return list(item.workings.all()), None


def workings_payload(item):
    return {
        "item_id": item.id, "item_code": item.item_code,
        "description": item.description, "unit": item.unit,
        "qty": item.qty,
        "material_markup": item.markup_percent,
        "labour_markup": item.labour_markup_percent,
        "rows": [{"id": w.id, "kind": w.kind, "description": w.description,
                  "unit": w.unit, "qty": w.qty_expr, "rate": w.rate_expr,
                  "waste": w.waste_expr, "amount": w.amount,
                  "quote_id": w.quote_id,
                  "quote": quote_brief(w.quote) if w.quote_id else None}
                 for w in item.workings.select_related(
                     "quote__attachment")],
    }


def quote_brief(q):
    a = q.attachment
    return {"id": q.id, "supplier": q.supplier, "reference": q.reference,
            "url": a.href if a else None, "is_link": bool(a and a.external_url),
            "expired": q.is_expired}


def search_workings(q, user, limit=20):
    """Lines with a working, across every tender the user can see, matched
    on description — what "Copy working from…" offers. Most recent first,
    so last month's rate for the same item comes up before last year's."""
    from . import tenders as svc
    from .models import BoqItem
    tenders = svc.visible_to(user)
    qs = BoqItem.objects.filter(
        boq__tender__in=tenders, workings__isnull=False).select_related(
        "boq__tender__document").distinct()
    q = (q or "").strip()
    if q:
        for word in q.split()[:4]:
            qs = qs.filter(description__icontains=word)
    out = []
    for it in qs.order_by("-id")[:limit]:
        out.append({"item_id": it.id, "tender_id": it.boq.tender_id,
                    "tender_ref": it.boq.tender.document.ref,
                    "item_code": it.item_code, "description": it.description,
                    "unit": it.unit, "unit_cost": it.unit_cost,
                    "labour_cost": it.labour_cost,
                    "rows": it.workings.count()})
    return out


_HOUR_UNITS = {"h", "hr", "hrs", "hour", "hours", "mh", "man-hour",
               "manhour", "man-hours", "manhours"}
_DAY_UNITS = {"d", "day", "days", "md", "man-day", "manday", "man-days",
              "mandays"}


def hours_per_day():
    from .models import CompanyParameter
    try:
        v = CompanyParameter.objects.get(key="tender_hours_per_day").value
        return Decimal(str(v).strip() or "10")
    except (CompanyParameter.DoesNotExist, InvalidOperation):
        return Decimal("10")


def manpower_summary(items, duration_days=None):
    """What the bill's workings say about men: labour rows in hours or days
    become man-hours per unit, × the line's quantity; over the programme
    that is an average headcount. The labour cost is qty × the line's
    labour cost. A labour row in some other unit (a lump "gang") is counted
    but cannot be turned into hours (owner 2026-09-17)."""
    from .models import BoqItemWorking
    hpd = hours_per_day()
    ids = [i.id for i in items if i.is_costed and (i.qty or 0)]
    qty_of = {i.id: i.qty for i in items}
    hours = Decimal("0")
    unmeasured = 0
    for w in BoqItemWorking.objects.filter(item_id__in=ids, kind="LABOUR"):
        if w.qty is None:
            continue
        u = (w.unit or "").strip().lower()
        if u in _HOUR_UNITS:
            per_unit = w.qty
        elif u in _DAY_UNITS:
            per_unit = w.qty * hpd
        else:
            unmeasured += 1
            continue
        hours += per_unit * qty_of[w.item_id]
    labour_cost = sum(((i.qty or Decimal("0")) * i.labour_cost
                       for i in items if i.is_costed
                       and i.labour_cost is not None), Decimal("0"))
    man_days = (hours / hpd) if hpd else Decimal("0")
    avg = None
    if duration_days and man_days:
        avg = (man_days / Decimal(duration_days)).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP)
    return {"man_hours": hours.quantize(Decimal("0.01")),
            "man_days": man_days.quantize(Decimal("0.01")),
            "average_men": avg, "duration_days": duration_days,
            "hours_per_day": format(hpd.normalize(), "f"),
            "labour_cost": labour_cost.quantize(Decimal("0.001")),
            "unmeasured_rows": unmeasured}
