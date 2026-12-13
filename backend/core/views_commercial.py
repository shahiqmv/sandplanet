"""Project commercial API (QS): BOQ. Progress claims + P&L follow in later
slices. Commercial data is contract-sensitive, so access is gated to those who
may see the contract value (HO roles incl. QS, and the assigned PM)."""
from rest_framework import serializers
from rest_framework.decorators import (api_view, parser_classes,
                                       permission_classes)
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from decimal import Decimal

from django.db.models import Count

from . import commercial
from .audit import audit
from .models import (BoqItem, ClientReceipt, ProgressClaim, Project,
                     Variation, VariationItem)
from .views_projects import PROJECT_EDIT_ROLES, _can_view_value


def _get_project(request, pid):
    try:
        p = Project.objects.select_related("site").get(pk=pid)
    except Project.DoesNotExist:
        return None, Response({"detail": "Not found."}, status=404)
    if not _can_view_value(request.user, p):
        return None, Response({"detail": "Not permitted."}, status=403)
    return p, None


def _require_editor(request):
    if request.user.role not in PROJECT_EDIT_ROLES:
        return Response({"detail": "Only the QS / PM edits the BOQ."},
                        status=403)
    return None


class BoqItemSerializer(serializers.ModelSerializer):
    amount = serializers.DecimalField(max_digits=18, decimal_places=3,
                                      read_only=True)
    amount_supply = serializers.DecimalField(max_digits=18, decimal_places=3,
                                             read_only=True)
    amount_install = serializers.DecimalField(max_digits=18, decimal_places=3,
                                              read_only=True)
    rate_total = serializers.DecimalField(max_digits=16, decimal_places=3,
                                          read_only=True)
    cost_amount = serializers.DecimalField(max_digits=18, decimal_places=3,
                                           read_only=True)
    has_working = serializers.SerializerMethodField()

    def get_has_working(self, obj):
        n = getattr(obj, "working_count", None)
        return bool(n) if n is not None else obj.workings.exists()

    class Meta:
        model = BoqItem
        fields = ["id", "sort_order", "section", "item_code", "description",
                  "unit", "qty", "rate_supply", "rate_install", "rate_total",
                  "unit_cost", "markup_percent", "labour_cost",
                  "labour_markup_percent", "cost_amount", "has_working",
                  "is_heading", "is_discount", "amount", "amount_supply",
                  "amount_install", "price_note", "price_note_label",
                  "ve_note", "package"]


def _boq_payload(project, package=None):
    """The bill, for the screen. On a tender whose bill is divided into
    several BOQs the lines sent are those of `package` only — a resort's
    bills run to thousands of lines and a QS works in one BOQ at a time —
    while `packages` always carries every BOQ's summary and the totals are
    always the whole bill's."""
    boq = getattr(project, "boq", None)
    if boq is None:
        return {"exists": False, "currency": "USD", "is_locked": False,
                "split_rates": False, "mode": "CONVENTIONAL", "total": 0,
                "total_supply": 0, "total_install": 0, "contract_value": 0,
                "items": [], "bills": [], "categories": [], "packages": [],
                "package": None}
    # One items fetch for all three totals (the model properties each re-query
    # and iterate — 4 full scans of a 1,500-line BOQ made this endpoint slow,
    # 2026-08-11). Unit mode skips the flat list entirely: the screen reads
    # categories[].items, so serializing all build-ups twice was pure waste.
    is_unit = boq.mode == boq.Mode.UNIT
    # order_by is NOT optional here: an aggregate annotation makes this a
    # GROUP BY query, and Django drops Meta.ordering on those — Postgres then
    # returned every bill's lines in arbitrary order (2026-09-17, all BOQs
    # shown shuffled; the data was never touched).
    items = [] if is_unit else list(
        boq.items.annotate(working_count=Count("workings"))
        .order_by("sort_order", "id"))
    data = {"exists": True, "currency": boq.currency,
            "is_locked": boq.is_locked, "split_rates": boq.split_rates,
            "mode": boq.mode, "claim_level": boq.claim_level,
            "total": sum((i.amount for i in items), Decimal("0")),
            "total_supply": sum((i.amount_supply for i in items),
                                Decimal("0")),
            "total_install": sum((i.amount_install for i in items),
                                 Decimal("0")),
            **commercial.cost_summary(items),
            "categories": []}
    from . import boq_packages
    from .models import Tender
    data["packages"] = boq_packages.summary(boq, items)
    data["package"] = None
    shown = items
    if data["packages"] and isinstance(project, Tender):
        if package is not None and package.boq_id == boq.id:
            data["package"] = package.id
            shown = [i for i in items if i.package_id == package.id]
        else:
            shown = []
    data["items"] = BoqItemSerializer(shown, many=True).data
    # the bills and their totals, for the summary above the lines
    data["bills"] = commercial.bill_summary(shown)
    # conventional contract value = the items total; unit mode overrides below
    data["contract_value"] = data["total"]
    if is_unit:
        data["categories"] = [{
            "id": c.id, "ref": c.ref, "name": c.name, "unit": c.unit,
            "qty": c.qty, "is_lump": c.is_lump,
            "per_unit_total": c.per_unit_total, "line_total": c.line_total,
            # Split-certified categories (material vs workmanship claimed
            # independently) carry the two per-unit contract rates.
            "unit_amount_supply": c.unit_amount_supply,
            "unit_amount_install": c.unit_amount_install,
            "is_split": c.has_split_rates,
            # The captured works' sum — shown against the contract rate so the
            # QS can see where a bill's detail doesn't reconcile.
            "items_total": c.items_total,
            # The works that build up the per-unit rate (empty for lump bills);
            # material and labour rates kept separate, like a conventional BOQ.
            "items": [{"id": i.id, "description": i.description,
                       "unit": i.unit, "qty": i.qty,
                       "rate_material": i.rate_supply, "rate_labour": i.rate_install,
                       "rate": i.rate_total, "amount": i.amount}
                      for i in c.items.all()],
        } for c in boq.categories.prefetch_related("items")]
        # unit contract value = Σ category line totals; a conventional BOQ's
        # equals its items total (already computed above)
        data["contract_value"] = sum(
            (c["line_total"] for c in data["categories"]), Decimal("0"))
    # A job won on a value-engineered offer: the alternatives it was awarded
    # on, for whoever approves or buys the material.
    from .models import Project
    if isinstance(project, Project):
        from . import value_engineering
        data["ve_accepted"] = value_engineering.for_project(project)
    return data


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def boq_detail(request, pid):
    p, err = _get_project(request, pid)
    if err:
        return err
    return Response(_boq_payload(p))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def boq_save(request, pid):
    p, err = _get_project(request, pid)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    boq, msg = commercial.set_boq_items(p, request.data.get("rows") or [],
                                        request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(_boq_payload(p))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def boq_lock(request, pid):
    p, err = _get_project(request, pid)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    _, msg = commercial.set_boq_lock(p, request.data.get("locked", True),
                                     request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(_boq_payload(p))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def boq_claim_level(request, pid):
    """Unit split-rate BOQs: switch how claims measure — per unit summary
    (CATEGORY, default) or per build-up material (DETAIL — the client
    certifies actual quantities used; owner 2026-08-11, MXR). Existing draft
    claims keep their lines; delete + recreate the draft to re-seed."""
    p, err = _get_project(request, pid)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    boq = getattr(p, "boq", None)
    level = request.data.get("level")
    if not boq or boq.mode != "UNIT":
        return Response({"detail": "Only a unit-based BOQ has a claim "
                                   "level."}, status=400)
    if level not in ("CATEGORY", "DETAIL"):
        return Response({"detail": "Unknown claim level."}, status=400)
    boq.claim_level = level
    boq.save(update_fields=["claim_level", "updated_at"])
    audit("project", p.id, "BOQ_CLAIM_LEVEL", actor=request.user,
          detail={"level": level})
    return Response(_boq_payload(p))


@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
def boq_delete(request, pid):
    p, err = _get_project(request, pid)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    _, msg = commercial.delete_boq(p, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    # Re-fetch: the deleted BOQ is still cached on the reverse relation.
    p, _ = _get_project(request, pid)
    return Response(_boq_payload(p))


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
@permission_classes([IsAuthenticated])
def boq_import(request, pid):
    p, err = _get_project(request, pid)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    upload = request.FILES.get("file")
    if not upload:
        return Response({"detail": "Attach the filled BOQ Excel (.xlsx)."},
                        status=400)
    rows, msg = commercial.rows_from_xlsx(upload)
    if msg:
        return Response({"detail": msg}, status=400)
    boq, msg = commercial.import_boq_rows(p, rows, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(_boq_payload(p))


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def boq_template(request, pid):
    from django.http import HttpResponse
    p, err = _get_project(request, pid)
    if err:
        return err
    wb = commercial.template_workbook()
    resp = HttpResponse(content_type="application/vnd.openxmlformats-"
                        "officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = 'attachment; filename="boq-template.xlsx"'
    wb.save(resp)
    return resp


# ---- BOQ capture from PDF / Excel (extract → review → commit) ------------

def _get_import(request, pk):
    """A capture draft, whoever owns it.

    A draft belongs to a project or to a tender. Checking `imp.project`
    unconditionally crashed on a tender's draft — capture worked and the
    commit 500'd (owner 2026-09-08).
    """
    from . import tenders as tender_svc
    from .models import BoqImport
    try:
        imp = (BoqImport.objects
               .select_related("project__site", "tender__document__site")
               .get(pk=pk))
    except BoqImport.DoesNotExist:
        return None, Response({"detail": "Not found."}, status=404)
    if imp.tender_id is not None:
        allowed = (tender_svc.can_view(request.user)
                   and tender_svc.visible_to(request.user)
                   .filter(pk=imp.tender_id).exists())
    else:
        allowed = _can_view_value(request.user, imp.project)
    if not allowed:
        return None, Response({"detail": "Not permitted."}, status=403)
    return imp, None


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser, FormParser])
def boq_import_extract(request, pid):
    """Upload a client BOQ (PDF/Excel) and extract it into a review draft."""
    from . import boq_extract
    p, err = _get_project(request, pid)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    upload = request.FILES.get("file")
    if not upload:
        return Response({"detail": "Attach the BOQ PDF or Excel."}, status=400)
    try:
        imp, msg = boq_extract.run_import(p, upload, request.user)
    except boq_extract.ExtractionError as e:
        return Response({"detail": str(e)}, status=400)
    except Exception as e:               # surface the reason, never a bare 500
        import logging
        logging.getLogger("boq").exception("BOQ capture failed")
        return Response({"detail": f"Capture failed: {e}"}, status=400)
    if msg:
        return Response({"detail": msg}, status=400)
    # 202 while the model is still reading; the page polls capture/draft
    return Response(boq_extract.import_payload(imp),
                    status=202 if imp.status == "RUNNING" else 201)


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
@permission_classes([IsAuthenticated])
def boq_capture_unit(request, pid):
    """Capture a unit-based BOQ (Excel or PDF) → review categories (no commit).
    Separate from the conventional import; the conventional path is untouched."""
    from . import boq_unit_extract as ue
    p, err = _get_project(request, pid)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    upload = request.FILES.get("file")
    if not upload:
        return Response({"detail": "Attach the unit BOQ (Excel or PDF)."},
                        status=400)
    try:
        cats, gst, msg = ue.run_capture(upload)
    except ue.ExtractionError as e:
        return Response({"detail": str(e)}, status=400)
    except Exception as e:               # surface the reason, never a bare 500
        import logging
        logging.getLogger("boq").exception("BOQ unit capture failed")
        return Response({"detail": f"Capture failed: {e}"}, status=400)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response({"categories": cats, "gst_percent": gst,
                     "count": len(cats)})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def boq_commit_unit(request, pid):
    """Commit reviewed unit categories into the project's BOQ (UNIT mode)."""
    from . import boq_unit_extract as ue
    p, err = _get_project(request, pid)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    boq, msg = ue.commit(p, request.data.get("categories") or [], request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response({"ok": True, "mode": boq.mode,
                     "categories": boq.categories.count(),
                     "contract_value": str(boq.contract_value)})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def boq_category_items(request, pid, cat_id):
    """Set a unit category's detail line items (the works that build its per-unit
    rate). The per-unit total then derives from them."""
    from . import boq_unit_extract as ue
    p, err = _get_project(request, pid)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    _, msg = ue.set_category_items(p, cat_id, request.data.get("rows") or [],
                                   request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(_boq_payload(p))


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def boq_import_latest(request, pid):
    """The most recent open (un-committed) import draft for the project."""
    from . import boq_extract
    p, err = _get_project(request, pid)
    if err:
        return err
    imp = boq_extract.latest_import(project=p)
    return Response(boq_extract.import_payload(imp) if imp else None)


@api_view(["PUT", "DELETE"])
@permission_classes([IsAuthenticated])
def boq_import_detail(request, pk):
    from . import boq_extract
    from .models import BoqImport
    imp, err = _get_import(request, pk)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    if request.method == "DELETE":
        imp.delete()
        return Response(status=204)
    if imp.status == BoqImport.Status.COMMITTED:
        return Response({"detail": "This import is already loaded."}, status=400)
    rows = boq_extract.normalise_rows(request.data.get("rows") or [])
    imp.rows = rows
    rec = boq_extract.reconcile(
        rows, [imp.meta.get("printed_total")] if imp.meta.get("printed_total")
        else [])
    imp.meta = {**imp.meta, **rec}
    imp.save(update_fields=["rows", "meta", "updated_at"])
    return Response(boq_extract.import_payload(imp))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def boq_import_commit(request, pk):
    from . import boq_extract
    imp, err = _get_import(request, pk)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    boq, msg = boq_extract.commit(imp, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    # The payload comes from whoever owns the draft — `_boq_payload` reads
    # `.boq` off either.
    return Response(_boq_payload(imp.owner, imp.package))


# ---- Variations (VOs) ---------------------------------------------------

class VariationItemSerializer(serializers.ModelSerializer):
    amount = serializers.DecimalField(max_digits=18, decimal_places=3,
                                      read_only=True)
    amount_supply = serializers.DecimalField(max_digits=18, decimal_places=3,
                                             read_only=True)
    amount_install = serializers.DecimalField(max_digits=18, decimal_places=3,
                                              read_only=True)
    rate_total = serializers.DecimalField(max_digits=16, decimal_places=3,
                                          read_only=True)

    class Meta:
        model = VariationItem
        fields = ["id", "sort_order", "section", "item_code", "description",
                  "unit", "qty", "rate_supply", "rate_install", "rate_total",
                  "is_heading", "remarks", "amount", "amount_supply",
                  "amount_install"]


class VariationSerializer(serializers.ModelSerializer):
    gross = serializers.DecimalField(max_digits=18, decimal_places=2,
                                     read_only=True)
    signed_total = serializers.DecimalField(max_digits=18, decimal_places=2,
                                            read_only=True)
    items = VariationItemSerializer(many=True, read_only=True)

    status_label = serializers.CharField(source="get_status_display",
                                         read_only=True)
    pd_approved_by_name = serializers.CharField(
        source="pd_approved_by.full_name", read_only=True, default=None)
    employer_copy_url = serializers.SerializerMethodField()
    billing_label = serializers.CharField(source="get_billing_display",
                                          read_only=True)
    separate = serializers.SerializerMethodField()

    class Meta:
        model = Variation
        fields = ["id", "seq", "ref", "title", "kind", "status",
                  "status_label", "ref_date", "gross", "signed_total",
                  "pd_approved_by_name", "pd_approved_at", "sent_at",
                  "employer_approved_on", "employer_ref", "employer_copy_url",
                  "billing", "billing_label", "separate",
                  "items"]

    def get_employer_copy_url(self, obj):
        return obj.employer_copy.url if obj.employer_copy else None

    def get_separate(self, obj):
        """Where a variation claimed on its own stands: what is certified,
        what is left, and its claims. `billing_lock` (on every variation)
        says why the choice can no longer change."""
        out = {"billing_lock": commercial.vo_billing_lock(obj)}
        if obj.billing != "SEPARATE":
            return out
        out.update(commercial.vo_claim_position(obj))
        claims = sorted(obj.claims.all(), key=lambda c: c.seq)
        is_open = any(c.status in ("DRAFT", "SUBMITTED") for c in claims)
        approved = obj.status == "APPROVED"
        out["can_claim"] = approved and not is_open
        out["can_advance"] = (approved and not claims and bool(
            obj.project.advance_payment_pct))
        out["claims"] = [{"id": c.id, "ref": c.ref, "status": c.status,
                          "claim_type": c.claim_type,
                          "invoice_no": c.invoice_no} for c in claims]
        return out


def _variations_payload(project):
    vs = project.variations.select_related("project").prefetch_related(
        "items", "claims").all()
    return {
        "currency": (getattr(project, "boq", None).currency
                     if getattr(project, "boq", None) else "USD"),
        "contract": {k: v for k, v in commercial.contract_summary(
            project).items()},
        "vo_billing": project.site.vo_billing,
        "variations": VariationSerializer(vs, many=True).data,
    }


def _get_variation(request, pk):
    try:
        v = Variation.objects.select_related("project__site").get(pk=pk)
    except Variation.DoesNotExist:
        return None, Response({"detail": "Not found."}, status=404)
    if not _can_view_value(request.user, v.project):
        return None, Response({"detail": "Not permitted."}, status=403)
    return v, None


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def variation_list(request, pid):
    p, err = _get_project(request, pid)
    if err:
        return err
    return Response(_variations_payload(p))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def variation_create(request, pid):
    p, err = _get_project(request, pid)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    commercial.create_variation(p, request.data, request.user)
    return Response(_variations_payload(p), status=201)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def variation_items(request, pk):
    v, err = _get_variation(request, pk)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    _, msg = commercial.set_variation_items(v, request.data.get("rows") or [],
                                            request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(_variations_payload(v.project))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def variation_remarks(request, pk):
    """Remarks only — at any stage, without reopening the variation."""
    v, err = _get_variation(request, pk)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    commercial.set_variation_remarks(v, request.data.get("remarks") or [],
                                     request.user)
    return Response(_variations_payload(v.project))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def variation_meta(request, pk):
    v, err = _get_variation(request, pk)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    _, msg = commercial.set_variation_meta(v, request.data, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(_variations_payload(v.project))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def variation_status(request, pk):
    v, err = _get_variation(request, pk)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    _, msg = commercial.set_variation_status(
        v, request.data.get("status"), request.user, request.data)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(_variations_payload(v.project))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser, FormParser])
def variation_employer_copy(request, pk):
    """Attach the Employer's countersigned copy of a variation (optional —
    many clients approve by email)."""
    v, err = _get_variation(request, pk)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    up = request.FILES.get("file")
    if up is None:
        return Response({"detail": "Attach a file."}, status=400)
    v.employer_copy = up
    v.save(update_fields=["employer_copy"])
    return Response(_variations_payload(v.project))


@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
def variation_delete(request, pk):
    v, err = _get_variation(request, pk)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    if v.status != "DRAFT":
        return Response({"detail": "Only a draft variation can be deleted."},
                        status=400)
    if v.claims.exists():
        return Response({"detail": "Claims were raised for this variation "
                                   "— delete them first."}, status=400)
    project = v.project
    v.delete()
    return Response(_variations_payload(project))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def variation_billing(request, pk):
    """Bill a variation with the main claims, or by claims of its own."""
    v, err = _get_variation(request, pk)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    _, msg = commercial.set_variation_billing(
        v, request.data.get("billing"), request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(_variations_payload(v.project))


# ---- Progress claims (interim payment applications) ---------------------

def _claim_meta(claim):
    vo = claim.variation if claim.variation_id else None
    return {
        "id": claim.id, "seq": claim.seq, "ref": claim.ref,
        # a claim for one variation billed outside the main scope
        "variation_id": claim.variation_id,
        "variation_ref": vo.ref if vo else None,
        "variation_title": vo.title if vo else None,
        "claim_type": claim.claim_type, "basis": claim.basis,
        # No longer a hard lock — later claims inherit the basis but the QS
        # may switch it (client demanded site measurements mid-contract,
        # owner 2026-08-11); the flag now only drives the "inherited" hint.
        "basis_inherited": claim.previous_id is not None,
        "status": claim.status, "work_done_upto": claim.work_done_upto,
        "advance_pct": claim.advance_pct, "recovery_pct": claim.recovery_pct,
        "advance_recovered_override": claim.advance_recovered_override,
        "retention_pct": claim.retention_pct,
        "retention_held_override": claim.retention_held_override,
        "gst_pct": claim.gst_pct,
        "material_on_site": claim.material_on_site,
        "material_off_site": claim.material_off_site,
        "retention_released": claim.retention_released,
        "note": claim.note,
        "previous_ref": claim.previous.ref if claim.previous_id else None,
        "certified_at": claim.certified_at,
        "invoice_no": claim.invoice_no,
        # the later claim that stops this one being reopened to amend
        "reopen_blocked_by": (lambda b: b.ref if b else None)(
            commercial.reopen_blocked_by(claim)
            if claim.status == "CERTIFIED"
            else None),
        # billed to the client through these manual invoices instead
        "billed_by": _billed_by(claim),
    }


def _billed_by(claim):
    from django.db.models import Sum

    from .receivables import invoice_links
    out = []
    for m in claim.billing_invoices.filter(is_void=False).order_by(
            "invoice_date", "id"):
        got = (m.receipts.aggregate(s=Sum("amount"))["s"]
               if hasattr(m, "receipts") else None) or 0
        out.append({"id": m.id, "invoice_no": m.invoice_no,
                    "invoice_date": m.invoice_date, "amount": m.amount,
                    "received": got, "currency": m.currency,
                    "pdf_url": invoice_links("MANUAL", m.id, m).get("pdf_url")})
    return out


def _receipt_json(r):
    return {
        "id": r.id, "amount": r.amount, "currency": r.currency,
        "received_on": r.received_on, "reference": r.reference,
        "note": r.note, "claim_ref": r.claim.ref if r.claim_id else None,
        "claim_id": r.claim_id,
        "recorded_by": (r.recorded_by.full_name if r.recorded_by_id else None),
    }


def _claims_payload(project):
    """The claims register: each claim's header plus its net-due / total from
    the waterfall, the contract summary, the money-in position and receipts."""
    # the main series, then each separately claimed variation's own
    claims = sorted(project.claims.select_related("variation"),
                    key=lambda c: (bool(c.variation_id),
                                   c.variation.seq if c.variation_id else 0,
                                   c.seq))
    rows = []
    # One shared valuation cache: each claim in the register is valued once
    # and the previously-certified chains reuse it — a 1,500-line measured
    # BOQ made repeated chain revaluations the page's latency (2026-08-11).
    cache = {}
    for c in claims:
        w = commercial.claim_valuation(c, _cache=cache)["waterfall"]
        rows.append({**_claim_meta(c),
                     "k_gross": w["k_gross"], "net_due": w["net_due"],
                     "gst": w["gst"], "total": w["total"]})
    receipts = project.receipts.all()
    return {
        "currency": (getattr(project, "boq", None).currency
                     if getattr(project, "boq", None) else "USD"),
        "contract": {k: v for k, v in commercial.contract_summary(
            project).items()},
        "can_raise": bool(getattr(project, "boq", None) and (
            project.boq.categories.exists() if project.boq.mode == "UNIT"
            else project.boq.items.exists())),
        "claims": rows,
        # approved variations that are claimed on their own, and what can be
        # raised for each now
        "vo_claimable": [
            {"id": v.id, "ref": v.ref, "title": v.title,
             "can_claim": not any(c.status in ("DRAFT", "SUBMITTED")
                                  for c in v.claims.all()),
             "can_advance": (not v.claims.all()
                             and bool(project.advance_payment_pct))}
            for v in project.variations.filter(
                billing="SEPARATE", status="APPROVED").prefetch_related(
                "claims")],
        "revenue": commercial.project_revenue_summary(project, _cache=cache),
        "receipts": [_receipt_json(r) for r in receipts],
    }


def _claim_detail(claim):
    val = commercial.claim_valuation(claim)
    return {"claim": _claim_meta(claim), **val}


def _get_claim(request, pk):
    try:
        c = ProgressClaim.objects.select_related(
            "project__site", "previous").get(pk=pk)
    except ProgressClaim.DoesNotExist:
        return None, Response({"detail": "Not found."}, status=404)
    if not _can_view_value(request.user, c.project):
        return None, Response({"detail": "Not permitted."}, status=403)
    return c, None


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def commercial_overview(request):
    """The Commercial home and the all-projects claims register."""
    from . import commercial_desk
    if not commercial_desk.can_use(request.user):
        return Response({"detail": "Not permitted."}, status=403)
    scope = "mine" if request.query_params.get("scope") == "mine" else "all"
    return Response(commercial_desk.overview(request.user, scope))


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def claim_list(request, pid):
    p, err = _get_project(request, pid)
    if err:
        return err
    return Response(_claims_payload(p))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def claim_create(request, pid):
    p, err = _get_project(request, pid)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    claim, msg = commercial.create_claim(p, request.data, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    out = _claims_payload(p)
    out["created_id"] = claim.id
    return Response(out, status=201)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def claim_detail(request, pk):
    c, err = _get_claim(request, pk)
    if err:
        return err
    return Response(_claim_detail(c))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def claim_items(request, pk):
    c, err = _get_claim(request, pk)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    _, msg = commercial.set_claim_items(c, request.data.get("rows") or [],
                                        request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(_claim_detail(c))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def claim_meta(request, pk):
    c, err = _get_claim(request, pk)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    _, msg = commercial.set_claim_meta(c, request.data, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(_claim_detail(c))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def claim_deductions(request, pk):
    c, err = _get_claim(request, pk)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    _, msg = commercial.set_claim_deductions(
        c, request.data.get("rows") or [], request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(_claim_detail(c))


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def deduction_presets(request):
    """The non-inventory back-charge pick-list (QS/PM/Director/Admin maintain)."""
    from .models import DeductionPreset
    if request.method == "POST":
        if request.user.role not in PROJECT_EDIT_ROLES:
            return Response({"detail": "Not permitted."}, status=403)
        name = (request.data.get("name") or "").strip()
        if not name:
            return Response({"detail": "A name is required."}, status=400)
        p, _ = DeductionPreset.objects.get_or_create(name=name)
        return Response({"id": p.id, "name": p.name}, status=201)
    return Response([{"id": p.id, "name": p.name}
                     for p in DeductionPreset.objects.filter(is_active=True)])


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def claim_billing(request, pk):
    """Which manual invoices bill this certified claim (owner 2026-10-24).
    POST {invoice_ids, drop_claim_invoice} sets the whole set; an empty list
    unlinks them and the claim bills itself again."""
    from . import manual_invoices as mi_svc
    from .models import ManualInvoice
    c, err = _get_claim(request, pk)
    if err:
        return err
    if request.method == "POST":
        if request.user.role not in mi_svc.CREATE_ROLES:
            return Response({"detail": "QS, Finance or the Director links "
                                       "invoices to a claim."}, status=403)
        ids = [int(i) for i in (request.data.get("invoice_ids") or [])]
        invs = list(ManualInvoice.objects.filter(pk__in=ids,
                                                 project=c.project))
        if len(invs) != len(set(ids)):
            return Response({"detail": "An invoice is not on this project."},
                            status=400)
        msg = mi_svc.bill_claim_by(
            c, invs, request.user,
            drop_claim_invoice=bool(request.data.get("drop_claim_invoice")))
        if msg:
            return Response({"detail": msg}, status=400)
        c.refresh_from_db()
    return Response({**mi_svc.billing_options(c),
                     "can_manage": request.user.role in mi_svc.CREATE_ROLES})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def claim_status(request, pk):
    c, err = _get_claim(request, pk)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    _, msg = commercial.set_claim_status(c, request.data.get("status"),
                                         request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    detail = _claim_detail(c)
    # Warn (never block) if a REQUIRED bond/insurance cover isn't issued yet —
    # the client won't process the claim without it (owner 2026-08-03).
    from . import bonds
    gaps = bonds.required_gaps(c.project) if c.status != "DRAFT" else []
    detail["bond_warning"] = (
        "Required cover not yet issued — " + ", ".join(gaps)
        + ". The client may not process this claim until these are in place."
    ) if gaps else None
    return Response(detail)


@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
def claim_delete(request, pk):
    c, err = _get_claim(request, pk)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    if c.status != "DRAFT":
        return Response({"detail": "Only a draft claim can be deleted."},
                        status=400)
    # Only the newest claim of its series can be removed — earlier ones
    # anchor the chain (a variation claimed on its own has its own series).
    if c.project.claims.filter(variation=c.variation_id,
                               seq__gt=c.seq).exists():
        return Response({"detail": "Delete the later claim(s) first."},
                        status=400)
    project = c.project
    c.delete()
    return Response(_claims_payload(project))


# ---- Client receipts (money-in, P4) -------------------------------------

@api_view(["POST"])
@permission_classes([IsAuthenticated])
def receipt_create(request, pid):
    p, err = _get_project(request, pid)
    if err:
        return err
    if (bad := _require_editor(request)):
        return bad
    _, msg = commercial.record_client_receipt(p, request.data, request.user)
    if msg:
        return Response({"detail": msg}, status=400)
    return Response(_claims_payload(p), status=201)


@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
def receipt_delete(request, pk):
    try:
        r = ClientReceipt.objects.select_related("project__site").get(pk=pk)
    except ClientReceipt.DoesNotExist:
        return Response({"detail": "Not found."}, status=404)
    if not _can_view_value(request.user, r.project):
        return Response({"detail": "Not permitted."}, status=403)
    if (bad := _require_editor(request)):
        return bad
    project = r.project
    commercial.delete_client_receipt(r, request.user)
    return Response(_claims_payload(project))


# ---- Claim / invoice PDFs (P5) ------------------------------------------

def pdf_bytes(template, context):
    """Render a template to PDF bytes (raises if the engine is unavailable).
    Shared by the download responses and the meeting-minutes email."""
    from django.conf import settings
    from django.template.loader import render_to_string
    from weasyprint import HTML
    html = render_to_string(template, context)
    return HTML(string=html, base_url=str(settings.MEDIA_ROOT)).write_pdf()


def _render_pdf(template, context, filename):
    from django.http import HttpResponse
    try:
        pdf = pdf_bytes(template, context)
    except Exception as e:                       # pragma: no cover - env dep
        return Response({"detail": f"PDF engine unavailable: {e}"}, status=500)
    resp = HttpResponse(pdf, content_type="application/pdf")
    # a variation's own claim is "VO-01/IPA-01": no slashes in a file name
    filename = str(filename).replace("/", "-")
    resp["Content-Disposition"] = f'inline; filename="{filename}.pdf"'
    return resp


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def claim_ipa_pdf(request, pk):
    c, err = _get_claim(request, pk)
    if err:
        return err
    if c.status == "DRAFT":
        return Response({"detail": "Submit the claim before printing the "
                                   "application."}, status=400)
    # A certified application prints as the Interim Payment Certificate (IPC).
    tag = f"{c.ipc_ref}-IPC" if c.is_certified else f"{c.ref}-IPA"
    return _render_pdf("pdf/claim_ipa.html",
                       commercial.claim_pdf_context(c),
                       f"{c.project.code}-{tag}")


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def variation_pdf(request, pk):
    """The variation as an official document to send to the client.

    Refused while it is a draft — a variation goes out once it is the price we
    stand behind, the same rule the payment application follows.
    """
    v, err = _get_variation(request, pk)
    if err:
        return err
    if v.status in ("DRAFT", "PD_PENDING"):
        return Response({"detail": "The Director approves the variation "
                                   "internally before it is issued to the "
                                   "client."}, status=400)
    if not v.items.exists():
        return Response({"detail": "This variation has no priced items."},
                        status=400)
    return _render_pdf("pdf/variation_order.html",
                       commercial.variation_pdf_context(v),
                       f"{v.project.code}-{v.ref}")


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def variation_xlsx(request, pk):
    """The variation as a spreadsheet the QS can work in.

    Unlike the PDF this IS offered on a draft — working on the price before it
    is one we stand behind is the whole point of it (owner 2026-09-01). The
    sheet says so on its face, and its money is formulas, so a changed qty or
    rate carries through to the contract sum.
    """
    from django.http import HttpResponse

    from . import variation_export
    v, err = _get_variation(request, pk)
    if err:
        return err
    if not v.items.exists():
        return Response({"detail": "This variation has no priced items."},
                        status=400)
    wb = variation_export.build_variation_xlsx(v)
    resp = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument."
                     "spreadsheetml.sheet")
    fname = f"{v.project.code}-{v.ref}-working.xlsx"
    resp["Content-Disposition"] = f'attachment; filename="{fname}"'
    wb.save(resp)
    return resp


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def claim_invoice_pdf(request, pk):
    c, err = _get_claim(request, pk)
    if err:
        return err
    if c.status not in ("CERTIFIED", "PAID"):
        return Response({"detail": "A tax invoice can be issued once the "
                                   "claim is certified."}, status=400)
    return _render_pdf("pdf/tax_invoice.html",
                       commercial.invoice_pdf_context(c),
                       f"{c.invoice_no or c.ref}")
