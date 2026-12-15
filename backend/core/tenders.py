"""Tenders & offers — the work before there is a project.

A BOQ is priced by the QS outside the system and used to reach it only once
won, so the system held 23 priced bills and no record of a single submission.
Nothing issued the reference, so every submission invented its own — which is
where the drift in format and numbering came from (owner 2026-09-08).

The document underneath a tender does the heavy lifting: a gap-free reference
from the same counter as every other register, revisions, attachments and the
workflow trail. What this module adds is the rule that separates working from
sending: **a revision is internal until it is issued, and issuing one is a
submission**. Once issued it is immutable, and a further price is a further
revision — the first submission stays on the record either way.
"""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction

from .audit import audit
from .models import (Document, DocumentRevision, Site, Tender,
                     TenderEvent, TenderQuery, TenderQueryItem, User)
from .numbering import next_ref

# QS prices them and the Director decides; Admin keeps the register. A
# signatory reads every module and writes none. A site PM sees the enquiries
# for their own site — they are the ones who walked the job (owner
# 2026-09-08).
MANAGE_ROLES = ("QS", "DIRECTOR", "ADMIN")
# Finance reads tenders too, and writes nothing — the same footing as the
# signatory, minus the signatory's clearance step (owner 2026-09-30).
VIEW_ROLES = MANAGE_ROLES + ("SIGNATORY", "PM", "FINANCE")
# Everything before the client has answered. Pricing, the approval chain, and
# the spell after it has gone out.
OPEN_STATUSES = ("DRAFT", "PD_REVIEW", "SIGNATORY_REVIEW", "CLEARED",
                 "ISSUED")
# Still being worked on — a bill can be changed and a query raised here.
WORKING_STATUSES = ("DRAFT", "PD_REVIEW", "SIGNATORY_REVIEW", "CLEARED")
DECIDED = {"AWARDED": Tender.Outcome.AWARDED,
           "LOST": Tender.Outcome.LOST,
           "WITHDRAWN": Tender.Outcome.WITHDRAWN}


def can_manage(user):
    return user.role in MANAGE_ROLES


def can_view(user):
    return user.role in VIEW_ROLES


def visible_to(user, qs=None):
    """A PM sees their own site's tenders; everyone else with access sees all.

    Scoping the PM matters: a tender carries a price we have not won yet, and
    a PM at another resort has no business reading it.
    """
    qs = qs if qs is not None else Tender.objects.all()
    qs = qs.select_related("document", "document__site", "awarded_project")
    qs = qs.prefetch_related("awards__project")
    if user.role != "PM":
        return qs
    from .models import SitePmHistory
    sites = SitePmHistory.objects.filter(
        pm_user=user, to_date__isnull=True).values_list("site_id", flat=True)
    return qs.filter(document__site_id__in=list(sites))


def _dec(v):
    if v in (None, ""):
        return None
    try:
        return Decimal(str(v)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _payload(data, base=None):
    """What a revision records about the offer as priced at that moment."""
    out = dict(base or {})
    for k in ("note", "value", "basis", "validity_days", "payment_terms",
              "programme_weeks", "exclusions", "qualifications"):
        if k in data:
            out[k] = data[k]
    return out


@transaction.atomic
def create_tender(data, actor):
    """Open an enquiry. R0 exists from the start — pricing IS a revision."""
    site = Site.objects.filter(pk=data.get("site_id")).first()
    if site is None:
        return None, "Pick the site this enquiry is for."
    # The site knows who the client is — SFR and SSR are both Bunny Holdings
    # (BVI) Limited — so typing it again was work the system could do. Still
    # editable: a few sites have no client on file, and the party who invites
    # a tender is not always the one on the site record (owner 2026-09-09).
    client = (data.get("client_name") or site.client_name or "").strip()
    title = (data.get("title") or "").strip()
    if not client:
        return None, ("This site has no client on file — enter who the "
                      "enquiry came from.")
    if not title:
        return None, "Give the tender a title."
    # checked before the reference is drawn, so a bad rate wastes no number
    probe = Tender(currency="USD")
    msg = _set_currency(probe, {"currency": data.get("currency"),
                                "usd_shown": data.get("usd_shown"),
                                "offer_rate": data.get("offer_rate")})
    if msg:
        return None, msg
    doc = Document.objects.create(
        doc_type="TDR", ref=next_ref("TDR", site), site=site,
        doc_date=data.get("enquiry_date") or date.today(),
        status="DRAFT", created_by=actor)
    rev = DocumentRevision.objects.create(
        document=doc, rev_label="R0", created_by=actor,
        payload=_payload(data))
    doc.current_revision = rev
    doc.save(update_fields=["current_revision"])
    t = Tender.objects.create(
        document=doc, client_name=client[:160], title=title,
        # The usual terms, so a tender starts where the last one ended. Each
        # is editable before it goes out (owner 2026-09-09).
        payment_terms=data.get("payment_terms")
        or DEFAULT_TERMS["payment_terms"],
        client_provides=data.get("client_provides")
        or DEFAULT_TERMS["client_provides"],
        exclusions=data.get("exclusions") or DEFAULT_TERMS["exclusions"],
        variations=data.get("variations") or DEFAULT_TERMS["variations"],
        warranty_terms=data.get("warranty_terms")
        or DEFAULT_TERMS["warranty_terms"],
        client_contact=(data.get("client_contact")
                        or site.client_contact or ""),
        scope=data.get("scope", ""),
        enquiry_date=data.get("enquiry_date") or None,
        due_date=data.get("due_date") or None,
        submit_our_format=bool(data.get("submit_our_format", True)),
        currency=probe.currency, usd_shown=probe.usd_shown,
        offer_rate=probe.offer_rate)
    audit("tender", t.id, "TENDER_OPENED", actor=actor,
          detail={"ref": doc.ref, "site": site.code, "client": t.client_name,
                  "currency": t.currency,
                  **({"offer_rate": str(t.offer_rate)} if t.is_dual else {})})
    return t, None


# The enquiry's own facts: what it is, who it is for and when it is due.
# They were typed once when the tender was opened and there was no way to
# put a wrong one right — a title that named two jobs had to be changed for
# the QS behind the screen (owner 2026-12-02). The Director puts them right,
# or Admin: they are the face the offer is known by, not a working figure.
DETAIL_ROLES = ("DIRECTOR", "ADMIN")
# ...and of those, what prints on the offer. Once it has gone up for
# approval the document the approvers read is the document that goes out,
# so these change only while it is being priced — like the currency.
FACE = ("client_name", "title", "scope")
DETAILS = FACE + ("client_contact", "enquiry_date", "due_date")
DETAIL_NAMES = {"client_name": "client", "title": "title", "scope": "scope",
                "client_contact": "client contact",
                "enquiry_date": "enquiry date", "due_date": "due date"}


def _detail_changes(t, data):
    """{field: (was, now)} for the details `data` would really change."""
    out = {}
    for f in DETAILS:
        if f not in data:
            continue
        raw = data.get(f)
        if f in ("enquiry_date", "due_date"):
            now = str(raw or "")[:10]
            was = getattr(t, f).isoformat() if getattr(t, f) else ""
        else:
            now = (raw or "").strip() if f != "client_contact" else (raw or "")
            if f == "client_name":
                now = now[:160]
            was = getattr(t, f) or ""
        if now != was:
            out[f] = (was, now)
    return out


def edit_tender(t, data, actor):
    """Correct the enquiry's own facts, its terms and its currency. Never
    the reference or the site here — a tender opened under the wrong site
    is moved, and renumbered, by `move_site`."""
    if t.document.status not in OPEN_STATUSES:
        return "This tender is closed — its details cannot be changed."
    details = _detail_changes(t, data)
    if details:
        if actor.role not in DETAIL_ROLES:
            return ("The Director or Admin changes a tender's own details "
                    "— its title, client and dates.")
        face = [DETAIL_NAMES[f] for f in FACE if f in details]
        if face and t.document.status != "DRAFT":
            return (f"The {' and '.join(face)} print on the offer that went "
                    "up for approval — return it to draft to change "
                    f"{'them' if len(face) > 1 else 'it'}.")
        for f, (_was, now) in details.items():
            if f in ("enquiry_date", "due_date"):
                try:
                    setattr(t, f, date.fromisoformat(now) if now else None)
                except ValueError:
                    return f"The {DETAIL_NAMES[f]} is not a date."
            else:
                setattr(t, f, now)
    if "submit_our_format" in data:
        t.submit_our_format = bool(data.get("submit_our_format"))
    was = (t.currency, t.usd_shown, t.offer_rate)
    msg = _set_currency(t, data)
    if msg:
        return msg
    # What the commercial proposal prints.
    # "Reviewed by" and "Approved by" are not typed: the cover takes them
    # from the approvals themselves (signoff, below).
    for f in ("doc_ref", "payment_terms", "client_provides", "exclusions",
              "variations", "warranty_terms", "prepared_by"):
        if f in data:
            setattr(t, f, data.get(f) or "")
    for f in ("validity_days", "duration_days"):
        if f in data:
            try:
                setattr(t, f, int(data[f]) if data[f] not in (None, "")
                        else None)
            except (TypeError, ValueError):
                return f"{f.replace('_', ' ')} must be a number of days."
    if "validity_days" in data and t.validity_days is None:
        t.validity_days = 30
    if "cost_note" in data:
        t.cost_note = data.get("cost_note") or ""
    for f in ("discount_amount", "gst_percent"):
        if f in data:
            v = _dec(data[f])
            if v is None and data[f] not in (None, ""):
                return f"{f.replace('_', ' ')} must be a number."
            setattr(t, f, v if v is not None
                    else (None if f == "discount_amount" else Decimal("0")))
    if (t.discount_amount or Decimal("0")) < 0:
        return "A discount is entered as a positive figure — it comes off."
    if "discount_label" in data:
        t.discount_label = (data.get("discount_label") or "").strip()[:80]
    if not t.client_name.strip() or not t.title.strip():
        return "A tender needs a client and a title."
    if "extra_terms" in data:
        terms, err = clean_extra_terms(data.get("extra_terms"))
        if err:
            return err
        t.extra_terms = terms
    if "provisional_items" in data:
        err = set_provisional_items(t, data.get("provisional_items"))
        if err:
            return err
    t.save()
    audit("tender", t.id, "TENDER_EDITED", actor=actor,
          detail={"ref": t.document.ref})
    if details:
        # what it was and what it is now — the scope and the contact by
        # name only, they run to paragraphs
        audit("tender", t.id, "TENDER_DETAILS_CHANGED", actor=actor,
              detail={"ref": t.document.ref, "changed": {
                  DETAIL_NAMES[f]: ([was, now] if f not in
                                    ("scope", "client_contact") else "edited")
                  for f, (was, now) in details.items()}})
    if was != (t.currency, t.usd_shown, t.offer_rate):
        audit("tender", t.id, "TENDER_CURRENCY_SET", actor=actor,
              detail={"ref": t.document.ref, "currency": t.currency,
                      "usd_shown": t.usd_shown,
                      "offer_rate": str(t.offer_rate or ""),
                      "was": [was[0], was[1], str(was[2] or "")]})
    return None


def clean_extra_terms(rows):
    """(terms, error) — the offer's further terms as [{"label", "text"}].
    A row left wholly blank is dropped; a row with only half of it is asked
    about, because a title with no wording, or wording under no title, would
    print as a mistake on a client's document."""
    out = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        label = str(r.get("label") or "").strip()
        text = str(r.get("text") or "").strip()
        if not label and not text:
            continue
        if not label:
            return None, "Give each additional term a title."
        if not text:
            return None, f"'{label}' has no wording — write the term or remove it."
        out.append({"label": label[:80], "text": text})
    if len(out) > 60:
        return None, "That is more additional terms than one offer can carry."
    return out, None


def set_provisional_items(t, rows):
    """Replace the tender's provisional sums with the rows given.

    Replaced wholesale rather than patched line by line: the screen edits them
    as one list, and a half-applied list is a wrong total on a client-facing
    offer. A row with no label and no amount is a blank the editor left
    behind, not a deletion to argue about.
    """
    from .models import TenderProvisionalItem
    clean = []
    for i, r in enumerate(rows or []):
        label = (r.get("label") or "").strip()
        amount = _dec(r.get("amount"))
        if not label and amount in (None, Decimal("0")):
            continue
        if not label:
            return "Give each provisional sum a description."
        if amount is None:
            return f"'{label}' needs an amount."
        if amount < 0:
            return f"'{label}' cannot be negative."
        clean.append(TenderProvisionalItem(
            tender=t, sort_order=i, label=label[:160], amount=amount))
    with transaction.atomic():
        t.provisional_items.all().delete()
        TenderProvisionalItem.objects.bulk_create(clean)
    return None


@transaction.atomic
def add_revision(t, data, actor):
    """Start a further price. The current revision must already be issued —
    otherwise the QS is simply still working on it and should edit that one."""
    doc = t.document
    if doc.status not in OPEN_STATUSES:
        return None, "This tender is closed."
    cur = doc.current_revision
    if cur is not None and cur.issued_at is None:
        return None, (f"{cur.rev_label} has not been issued yet — price it "
                      "and issue that, rather than opening another.")
    try:
        n = int((cur.rev_label or "R0")[1:]) + 1 if cur else 0
    except (TypeError, ValueError):
        n = doc.revisions.count()
    # The further price is worked on the same bill. What the issued revision
    # said is kept first — an offer sent before copies were kept gets its
    # copy here, at the last moment the bill still reads as it was sent.
    if cur is not None:
        freeze(t, cur, actor, at_issue=False)
    payload = _payload(data, base=(cur.payload if cur else None))
    # Part of the issued offer has been awarded and its BOQs have left for
    # their projects: the further price is for what is still here, and it
    # starts from what that was offered at, not from the whole.
    gone = awarded_off(t)
    if gone and "value" not in data:
        left = still_offered(t, _dec(payload.get("value")))
        if left is not None:
            payload["value"] = str(left)
        if t.value_submitted is not None:
            t.value_submitted = still_offered(t, t.value_submitted)
            t.save(update_fields=["value_submitted"])
    doc.revisions.update(is_current=False)
    rev = DocumentRevision.objects.create(
        document=doc, rev_label=f"R{n}", created_by=actor,
        payload=payload)
    doc.current_revision = rev
    # A further price means we are working again, not that the last
    # submission is undone — it stays issued, on the record. And it walks the
    # approval chain again: the gate is on the PRICE, so a new one is a new
    # decision (owner 2026-09-09).
    doc.status = "DRAFT"
    doc.save(update_fields=["current_revision", "status"])
    audit("tender", t.id, "TENDER_REVISION_ADDED", actor=actor,
          detail={"ref": doc.ref, "rev": rev.rev_label})
    return rev, None


# Who may take each step of the chain. The QS prices and sends; the Director
# reviews the price; a signatory clears it to leave the building (owner
# 2026-09-09).
APPROVAL_CHAIN = {
    "PD_REVIEW": ("DIRECTOR", "SIGNATORY_REVIEW", "TENDER_PD_APPROVED"),
    "SIGNATORY_REVIEW": ("SIGNATORY", "CLEARED", "TENDER_CLEARED"),
}


def _tell(doc, actor):
    """Alert whoever the offer now waits on. Never raises — a notification
    failure must not undo a status change."""
    from .notify import notify_document
    notify_document(doc, actor)


def send_for_approval(t, data, actor):
    """Put the priced offer in front of the Director.

    The value is fixed here rather than at issue: the Director and the
    signatory are approving a NUMBER, and one that could still change
    afterwards would make their approval meaningless.
    """
    doc = t.document
    if doc.status != "DRAFT":
        return "Only a tender being priced can be sent for approval."
    rev = doc.current_revision
    if rev is None:
        return "There is nothing to approve."
    value = _dec(data.get("value"))
    if value is None or value <= 0:
        return "Enter the value being offered before sending it up."
    boq = boq_for(t)
    discount = t.discount_amount or Decimal("0")
    if boq is not None and discount > 0:
        # The value is the price after the discount. Sent up at the bill's
        # full total with a discount on the terms, the summary would add the
        # discount on top of the bill before taking it off.
        bill = Decimal(bill_totals(t, boq)[0]).quantize(CENT, ROUND_HALF_UP)
        if bill > 0 and abs(value - bill) < CENT:
            return (f"The value offered is the sum after the discount. The "
                    f"bill comes to {t.currency} {bill:,.2f}; less the "
                    f"discount of {discount:,.2f} that is "
                    f"{t.currency} {bill - discount:,.2f}. Enter that — or "
                    "take the discount off the Proposal terms if none is "
                    "being given.")
    if boq is not None:
        from .commercial import cost_summary
        cs = cost_summary(list(boq.items.all()))
        if cs["priced_lines"] and not cs["costed_lines"]:
            return ("Work the cost on the bill before sending it up — the "
                    "Director and the signatory approve the markup, not "
                    "just the number. Fill the Cost column on the bill's "
                    "lines (the Rate follows the markup).")
    if not t.submit_our_format and not doc.attachments.filter(
            kind="TENDER_BILL").exists():
        return ("This offer is submitted on the client's own bill — upload "
                "that file under Documents first.")
    if t.usd_shown and not t.is_dual:
        return ("Enter the exchange rate for this offer before sending it "
                "up — the rufiyaa figures are worked from it.")
    # A value-engineering revision goes up with its options finished: each
    # with its lines and with where its figures come from.
    from . import value_engineering
    msg = value_engineering.ready_for_approval(t)
    if msg:
        return msg
    from django.utils import timezone
    rev.payload = {**(rev.payload or {}), "value": str(value),
                   "currency": t.currency,
                   # The date the offer carries. It is fixed here, with the
                   # value: the document the Director and the signatory
                   # approve is the document that goes out, date included
                   # (owner 2026-11-26).
                   "sent_for_approval_on": timezone.localdate().isoformat(),
                   # the rate the approvers see, kept with the revision
                   "offer_rate": str(t.offer_rate) if t.is_dual else ""}
    rev.save(update_fields=["payload"])
    t.value_submitted = value
    t.save(update_fields=["value_submitted"])
    # What the price stood on when it went up, kept with the revision so the
    # history can say how the markup moved from one revision to the next
    # (owner 2026-12-10). Internal, like the snapshot it is read from.
    snap = snapshot(t)
    rev.payload = {**rev.payload,
                   "cost": str(snap["estimated_cost"] or ""),
                   "markup_percent": str(snap["markup_percent"] or ""),
                   "margin_percent": str(snap["margin_percent"] or "")}
    rev.save(update_fields=["payload"])
    doc.status = "PD_REVIEW"
    doc.save(update_fields=["status"])
    _tell(doc, actor)
    audit("tender", t.id, "TENDER_SENT_FOR_APPROVAL", actor=actor,
          detail={"ref": doc.ref, "rev": rev.rev_label,
                  "currency": t.currency,
                  **({"offer_rate": str(t.offer_rate)} if t.is_dual else {})})
    return None


def back_cost(t, data, actor):
    """A bill priced outside Planet: work each uncosted line's cost back from
    its rate at a stated markup — cost = rate ÷ (1 + markup) — so it can go
    to the Director without retyping a cost on every line (owner
    2026-10-27, TDR-SLP-001). The rates are left exactly as priced; lines
    already costed are left alone; the basis says how it was done, so the
    approvers know the markup was stated, not built up."""
    doc = t.document
    if doc.status != "DRAFT":
        return "Only a tender being priced can be costed."
    boq = boq_for(t)
    if boq is None:
        return "This tender has no bill yet."

    def pct(v):
        d = _dec(v)
        return d if d is not None and Decimal("0") <= d < Decimal("1000") \
            else None
    m = pct(data.get("markup_percent"))
    if m is None:
        return "Enter the markup — 20 for 20%."
    raw_lm = data.get("labour_markup_percent")
    lm = m if raw_lm in (None, "") else pct(raw_lm)
    if lm is None:
        return "Enter the labour markup — 15 for 15% — or leave it blank."
    one, q, n = Decimal("1"), Decimal("0.001"), 0
    with transaction.atomic():
        for it in boq.items.all():
            if it.is_heading or it.is_discount or it.is_costed:
                continue
            if it.rate_supply is None and it.rate_install is None:
                continue
            fields = []
            if it.rate_supply is not None:
                it.markup_percent = m
                it.unit_cost = (it.rate_supply / (one + m / 100)).quantize(q)
                fields += ["markup_percent", "unit_cost"]
            if it.rate_install is not None:
                it.labour_markup_percent = lm
                it.labour_cost = (it.rate_install
                                  / (one + lm / 100)).quantize(q)
                fields += ["labour_markup_percent", "labour_cost"]
            it.save(update_fields=fields)
            n += 1
        if not n:
            return "Every priced line already has a cost."
        line = (f"Costs worked back from the rates at {m.normalize():f}% "
                "markup" + (f" (labour {lm.normalize():f}%)" if lm != m
                            else "")
                + f" on {n} line{'s' if n != 1 else ''} — priced outside "
                "Planet.")
        t.cost_note = f"{t.cost_note}\n{line}".strip() if t.cost_note \
            else line
        t.save(update_fields=["cost_note"])
    audit("tender", t.id, "TENDER_COST_BACK_WORKED", actor=actor,
          detail={"ref": doc.ref, "lines": n, "markup": str(m),
                  "labour_markup": str(lm)})
    return None


def approve(t, actor):
    """The Director's review, then the signatory's clearance."""
    doc = t.document
    step = APPROVAL_CHAIN.get(doc.status)
    if step is None:
        return "There is nothing awaiting approval on this tender."
    role, nxt, event = step
    if actor.role not in (role, "ADMIN"):
        who = "the Director" if role == "DIRECTOR" else "a signatory"
        return f"This step is {who}'s."
    doc.status = nxt
    doc.save(update_fields=["status"])
    _tell(doc, actor)
    audit("tender", t.id, event, actor=actor,
          detail={"ref": doc.ref, "rev": _rev_label(doc),
                  "value": str(t.value_submitted or ""),
                  "currency": t.currency})
    return None


def return_for_rework(t, data, actor):
    """Send it back to the QS. Nothing has gone to the client, so there is
    nothing to unwind — only a price to think again about."""
    doc = t.document
    if doc.status not in ("PD_REVIEW", "SIGNATORY_REVIEW", "CLEARED"):
        return "This tender is not with an approver."
    expected = {"PD_REVIEW": "DIRECTOR", "SIGNATORY_REVIEW": "SIGNATORY",
                "CLEARED": "SIGNATORY"}[doc.status]
    if actor.role not in (expected, "ADMIN", "QS"):
        return "Only the approver holding it, or the QS, can pull it back."
    reason = (data.get("comment") or "").strip()
    if not reason:
        return "Say why it is going back."
    doc.status = "DRAFT"
    doc.save(update_fields=["status"])
    audit("tender", t.id, "TENDER_RETURNED", actor=actor,
          detail={"ref": doc.ref, "rev": _rev_label(doc),
                  "reason": reason[:300]})
    return None


@transaction.atomic
def move_site(t, data, actor):
    """Put a tender under the site it belongs to. Its reference is the
    site's — TDR-<site>-NNN — so it takes the next number there and the old
    one is retired, never reused. Only while it is in draft and nothing has
    gone to the client under the old number: after that the reference is
    theirs as much as ours. (Two enquiries for one resort were opened under
    its sister resort and had to be moved behind the screen, owner
    2026-12-02.)"""
    from .models import Comment, Notification, Site
    from .numbering import next_ref
    if actor.role not in DETAIL_ROLES:
        return "The Director or Admin moves a tender to another site."
    doc = t.document
    if doc.status != "DRAFT":
        return ("A tender is moved only while it is in draft — its "
                "reference changes with its site.")
    if (doc.revisions.filter(issued_at__isnull=False).exists()
            or t.queries.filter(issued_at__isnull=False).exists()):
        return ("Something has already gone to the client under "
                f"{doc.ref} — it keeps that reference and its site.")
    site = Site.objects.filter(pk=data.get("site_id") or 0).first()
    if site is None:
        return "Pick the site this tender belongs to."
    if site.id == doc.site_id:
        return f"It is already under {site.code}."
    old, was_site = doc.ref, doc.site.code
    new = next_ref("TDR", site)
    doc.ref, doc.site = new, site
    doc.save(update_fields=["ref", "site", "updated_at"])
    # what points at it by its reference follows it
    Notification.objects.filter(doc_ref=old).update(doc_ref=new)
    Comment.objects.filter(thread=f"ref:{old}").update(thread=f"ref:{new}")
    if old in (t.doc_ref or ""):
        t.doc_ref = t.doc_ref.replace(old, new)
        t.save(update_fields=["doc_ref"])
    audit("tender", t.id, "TENDER_MOVED", actor=actor,
          detail={"ref": new, "was": old, "site": site.code,
                  "was_site": was_site})
    return None


def _rev_label(doc):
    return doc.current_revision.rev_label if doc.current_revision_id else ""


def cleared_for_issue(t):
    """Whether the offer's pack may leave the building as it prints.

    The pack opened as a clean document at every stage, so the file a
    signatory had not yet cleared was already one that could be sent to a
    client (owner 2026-11-30). Until a signatory clears the revision the
    pack is a draft for the approvers to read, and every page says so; the
    clean document exists from clearance on."""
    doc = t.document
    rev = doc.current_revision
    return rev is not None and (rev.issued_at is not None
                                or doc.status == "CLEARED")


def signoff(t):
    """Who reviewed and who approved the revision the offer prints.

    The cover printed two names the QS typed on the offer form, so an offer
    still waiting for a signatory already said "Approved by" with a
    signatory's name under it (owner 2026-11-30). The names are
    now the approvals themselves: the Director who reviewed this price and
    the signatory who cleared it, read from the trail of this revision since
    it was last sent up. A step not yet taken has no name — the cover prints
    "Pending". Sent back for rework, or a further revision opened, and both
    are pending again.

    Once issued, the names are kept on the revision as they went out. An
    offer issued before that prints what its cover carried then — the typed
    names — because the document the client holds does not change.

    Returns {"reviewed_by", "approved_by", "issued"}; a name is "" where
    there is none."""
    doc = t.document
    rev = doc.current_revision
    out = {"reviewed_by": "", "approved_by": "", "issued": False}
    if rev is None:
        return out
    if rev.issued_at is not None:
        kept = (rev.payload or {}).get("signoff")
        if kept is None:
            kept = {"reviewed_by": t.reviewed_by,
                    "approved_by": t.approved_by}
        return {"reviewed_by": kept.get("reviewed_by") or "",
                "approved_by": kept.get("approved_by") or "",
                "issued": True}
    for key, row in _approvals(t, rev).items():
        if row is not None and row.actor_id:
            out[key] = row.actor.full_name or row.actor.username
    return out


def _approvals(t, rev):
    """The trail's rows for the Director's review and the signatory's
    clearance of this revision since it was last sent up — each None where
    that step has not been taken, both None once it has been sent back."""
    from .models import AuditLog
    out = {"reviewed_by": None, "approved_by": None}
    rows = AuditLog.objects.filter(entity="tender", entity_id=t.id)
    sent = (rows.filter(event="TENDER_SENT_FOR_APPROVAL",
                        detail__rev=rev.rev_label).order_by("-id").first())
    if sent is None:
        return out
    since = rows.filter(id__gt=sent.id)
    if since.filter(event="TENDER_RETURNED").exists():
        return out
    for key, event in (("reviewed_by", "TENDER_PD_APPROVED"),
                       ("approved_by", "TENDER_CLEARED")):
        out[key] = (since.filter(event=event).select_related("actor")
                    .order_by("-id").first())
    return out


def _clearer(t, rev):
    """Who cleared this revision, their title and the day, from the trail."""
    from django.utils import timezone
    row = _approvals(t, rev)["approved_by"]
    if row is None or not row.actor_id:
        return None
    u = row.actor
    return {"approved_by_id": u.id,
            "approved_by": u.full_name or u.username,
            "approved_designation": (
                u.designation
                or {"SIGNATORY": "Authorised Signatory",
                    "DIRECTOR": "Director"}.get(u.role, "")),
            "approved_on": timezone.localtime(row.at).date().isoformat()}


def signed_for_company(t):
    """Our side of the acknowledgement on the offer, or None.

    The acknowledgement printed four blank lines for the company even after
    a signatory had cleared the offer, so a cleared pack still had to be
    printed, signed by hand and scanned before it could go out (owner
    2026-11-30). Clearing the offer is the signature: from then on our side
    carries the signatory who cleared it — name, title, the day they cleared
    it — with their signature stamp and the company seal where they have a
    stamp on file; one who has none leaves the signature line to sign by
    hand. Not before clearance, and not on an offer issued before the
    clearance was kept on the revision: that one prints as it went out."""
    from .models import User
    from .pdf import _img_data_uri, company_stamp_data_uri
    doc = t.document
    rev = doc.current_revision
    if rev is None or not cleared_for_issue(t):
        return None
    who = None
    if rev.issued_at is not None:
        kept = (rev.payload or {}).get("signoff")
        if kept is None:
            return None
        if kept.get("approved_by_id"):
            who = kept
    who = who or _clearer(t, rev)
    if who is None:
        return None
    stamp = ""
    signer = User.objects.filter(pk=who["approved_by_id"]).first()
    if signer is not None and signer.stamp:
        try:
            with signer.stamp.open("rb") as fh:
                stamp = _img_data_uri(fh.read())
        except Exception:                # a stamp file that will not open
            stamp = ""
    try:
        on = date.fromisoformat(who.get("approved_on") or "")
    except ValueError:
        on = None
    return {"name": who["approved_by"],
            "designation": who.get("approved_designation") or "",
            "date": on.strftime("%d %B %Y") if on else "",
            "stamp_src": stamp,
            "seal_src": company_stamp_data_uri() if stamp else ""}


@transaction.atomic
def issue_revision(t, data, actor):
    """Send the current revision to the client. This is the submission.

    The revision is stamped issued and becomes immutable; the value goes on
    the header so a later revision cannot restate what the client was already
    sent.
    """
    doc = t.document
    # The gate: a price does not leave the building until the Director has
    # reviewed it and a signatory has cleared it (owner 2026-09-09).
    if doc.status != "CLEARED":
        if doc.status in ("PD_REVIEW", "SIGNATORY_REVIEW"):
            with_who = ("the Director" if doc.status == "PD_REVIEW"
                        else "a signatory")
            return f"This offer is still with {with_who}."
        if doc.status == "DRAFT":
            return ("Send the offer for approval first — the Director and a "
                    "signatory clear the price before it goes out.")
        if doc.status == "ISSUED":
            return ("This offer has already gone to the client. Open a new "
                    "revision to send a further price.")
        return "This tender is closed."
    rev = doc.current_revision
    if rev is None:
        return "There is nothing to issue."
    if rev.issued_at is not None:
        return (f"{rev.rev_label} has already been issued. Open a new "
                "revision to send a further price.")
    # The value was fixed when it went up for approval; that is the figure
    # they approved and it is not re-entered here.
    if not t.value_submitted:
        return "This offer has no approved value on it."
    from django.utils import timezone
    # Who reviewed and approved it goes on the revision with the value, read
    # before the revision is stamped issued.
    names = signoff(t)
    rev.payload = {**(rev.payload or {}), "value": str(t.value_submitted),
                   "signoff": {"reviewed_by": names["reviewed_by"],
                               "approved_by": names["approved_by"],
                               # the signatory, their title and the day:
                               # what our side of the acknowledgement prints
                               **(_clearer(t, rev) or {})}}
    rev.issued_at = timezone.now()
    rev.save(update_fields=["issued_at", "payload"])
    t.submitted_at = rev.issued_at
    t.save(update_fields=["submitted_at"])
    doc.status = "ISSUED"
    doc.save(update_fields=["status"])
    audit("tender", t.id, "TENDER_ISSUED", actor=actor,
          detail={"ref": doc.ref, "rev": rev.rev_label,
                  "currency": t.currency})
    # What went to the client, kept as it went: the bill, the terms, the
    # money and the pack. Taken last, so the pack prints as issued.
    freeze(t, rev, actor)
    return None


# ---- what an issued offer said ------------------------------------------
#
# A tender has one live bill and every further price is worked on it, so an
# issued revision used to keep its total and nothing else: once the bill
# moved on, what the client had been sent could not be read back line by
# line. Each issue now leaves a copy — the lines (with the cost behind them,
# for the house), the terms, the money, and the pack as a file (owner
# 2026-12-03).

def _s(v):
    return None if v is None else str(v)


def _plain(v):
    """A money structure as JSON keeps it: decimals as text."""
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, date):                  # and a datetime, which is one
        return v.isoformat()
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return v


def issue_lines(t, boq=None):
    """The bill as it stands, line by line, as plain values. On an MVR offer
    priced in USD each line carries the rufiyaa rate and amount it prints
    beside the dollar pair."""
    boq = boq if boq is not None else boq_for(t)
    if boq is None:
        return []
    rate = offer_rate(t)
    out = []
    for it in boq.items.all().order_by("sort_order", "id"):
        row = {"id": it.id, "section": it.section, "item_code": it.item_code,
               "description": it.description, "unit": it.unit,
               "qty": _s(it.qty), "rate_supply": _s(it.rate_supply),
               "rate_install": _s(it.rate_install),
               "rate": _s(it.rate_total), "amount": _s(it.amount),
               "is_heading": it.is_heading, "is_discount": it.is_discount,
               "price_note": it.price_note,
               # which BOQ of a divided bill (FOH, BOH, MEP) the line is in
               "package": it.package_id,
               # the house's side — never printed
               "unit_cost": _s(it.unit_cost),
               "markup_percent": _s(it.markup_percent),
               "labour_cost": _s(it.labour_cost),
               "labour_markup_percent": _s(it.labour_markup_percent)}
        if rate is not None:
            m = line_money(it, rate)
            row["offer_rate"] = _s(m["rate"])
            row["offer_amount"] = _s(m["amount"])
        out.append(row)
    return out


def issue_terms(t):
    """The terms the offer went out on."""
    return {"validity_days": t.validity_days,
            "duration_days": t.duration_days,
            "payment_terms": t.payment_terms,
            "client_provides": t.client_provides,
            "exclusions": t.exclusions, "variations": t.variations,
            "warranty_terms": t.warranty_terms,
            "extra_terms": t.extra_terms or [],
            "by_client": _as_list(by_client_entries(t)),
            "currency": t.currency, "usd_shown": t.usd_shown,
            "offer_rate": _s(t.offer_rate),
            "gst_percent": _s(t.gst_percent),
            "submit_our_format": t.submit_our_format}


def freeze(t, rev, actor=None, at_issue=True):
    """Keep what this revision said. Once only: a revision that already has
    its copy keeps the one it has. Returns the copy, or None where there is
    nothing to keep (a revision never issued).

    The pack files are a convenience on top of the record — if the PDF engine
    is not there the lines, terms and money are kept all the same, and the
    issue is never held up for a file."""
    import uuid

    from django.core.files.base import ContentFile

    from .models import TenderIssue
    if rev is None or rev.issued_at is None:
        return None
    kept = TenderIssue.objects.filter(revision=rev).first()
    if kept is not None:
        return kept
    boq = boq_for(t)
    bills, bill_total = _bills(boq, offer_rate(t))
    bill_usd = (sum((b["amount_usd"] for b in bills), Decimal("0"))
                if offer_rate(t) is not None else None)
    ti = TenderIssue(
        tender=t, revision=rev, key=uuid.uuid4().hex, frozen_by=actor,
        at_issue=at_issue, currency=t.currency,
        lines=issue_lines(t, boq), bills=_plain(bills),
        terms=issue_terms(t), ve=_kept_ve(t, rev),
        stack=_plain({**money_stack(t, bill_total, bill_usd),
                      "bill_total": bill_total,
                      "value": (rev.payload or {}).get("value")}))
    ti.save()
    # The pack prints the CURRENT revision, so the files are only taken
    # while this one still is.
    if t.document.current_revision_id == rev.id:
        name = f"{t.document.ref}-{rev.rev_label}"
        try:
            from .views_commercial import pdf_bytes
            ti.pdf.save(f"{name}.pdf", ContentFile(pdf_bytes(
                "pdf/tender_submission.html", submission_context(t))),
                save=False)
        except Exception:                        # the engine, or a bad page
            import logging
            logging.getLogger("tenders").exception(
                "Could not keep the pack PDF of %s", name)
        try:
            from . import tender_export
            ti.xlsx.save(f"{name}.xlsx",
                         ContentFile(tender_export.pack_workbook(t)),
                         save=False)
        except Exception:
            import logging
            logging.getLogger("tenders").exception(
                "Could not keep the pack workbook of %s", name)
        ti.save(update_fields=["pdf", "xlsx"])
    audit("tender", t.id, "TENDER_ISSUE_KEPT", actor=actor,
          detail={"ref": t.document.ref, "rev": rev.rev_label,
                  "lines": len(ti.lines), "at_issue": at_issue,
                  "pdf": bool(ti.pdf), "xlsx": bool(ti.xlsx)})
    return ti


def _kept_ve(t, rev):
    from . import value_engineering
    return value_engineering.kept(t, rev)


def issue_payload(ti, lines=False):
    """A kept offer for the screen. The lines only when asked for — a long
    bill is several hundred rows."""
    if ti is None:
        return None
    out = {"id": ti.id, "rev_label": ti.revision.rev_label,
           "issued_at": ti.revision.issued_at, "frozen_at": ti.frozen_at,
           "at_issue": ti.at_issue, "currency": ti.currency,
           "line_count": sum(1 for r in ti.lines if not r.get("is_heading")),
           "has_pdf": bool(ti.pdf), "has_xlsx": bool(ti.xlsx),
           "bills": ti.bills, "stack": ti.stack, "terms": ti.terms}
    if lines:
        out["lines"] = ti.lines
    return out


def boq_for(t):
    """The tender's BOQ, or None. Created on first save, as a project's is."""
    return getattr(t, "boq", None)


def awarded_off(t):
    """What the BOQs already awarded off the CURRENT revision were offered
    at, while the rest of it is still on the tender.

    An offer of several BOQs can be awarded one BOQ at a time
    (core/tender_award.py). The awarded lines leave for their project, so
    the bill left here is smaller than the value the revision went out at;
    this is the difference, and it is what lets the snapshot and the money
    stack go on describing what is still on offer. Nothing once the tender
    has closed, or once a further revision has been priced for the rest —
    that revision's value is the remainder's own."""
    if not t.pk or boq_for(t) is None:
        return Decimal("0")
    cur = t.document.current_revision_id
    # the value offered is the sum after the discount, so what an award took
    # off it is its BOQs less the share of the discount that went with them
    return sum(((a.offered or Decimal("0")) - (a.discount_share or Decimal("0"))
                for a in t.awards.all()
                if a.revision_id == cur and not a.whole), Decimal("0"))


def still_offered(t, value):
    """`value` — what the current revision offered — less what has been
    awarded off it. None stays None."""
    if value is None:
        return None
    return value - awarded_off(t)


def _bill_to_mvr(boq, rate):
    """Turn a bill priced in USD into the rufiyaa bill that was offered.

    The RATES go over at the offer's rate, each rounded to the laari exactly
    as the offer printed them, so the project's bill totals what the client
    was told. The COST side — the estimate and its build-up — goes over at
    the official rate, because that is what a dollar of cost is in the books
    and what every report converts at (owner 2026-11-25); the markup is then
    restated so cost × (1 + markup) is still the rate. A build-up cell that
    held a formula holds the converted figure afterwards: the formula was in
    dollars.
    """
    from . import fx
    from .models import BoqItemWorking

    official = Decimal(str(fx.usd_rate()))
    q3 = Decimal("0.001")

    def cost(v):
        return None if v is None else (v * official).quantize(q3,
                                                               ROUND_HALF_UP)

    def markup(r, c):
        if r is None or not c:
            return None
        return ((r / c - 1) * 100).quantize(CENT, ROUND_HALF_UP)

    lines = 0
    for it in boq.items.all():
        if it.is_heading:
            continue
        if it.rate_supply is not None:
            it.rate_supply = to_mvr(it.rate_supply, rate)
        if it.rate_install is not None:
            it.rate_install = to_mvr(it.rate_install, rate)
        it.unit_cost, it.labour_cost = cost(it.unit_cost), cost(it.labour_cost)
        if it.unit_cost is not None and not it.is_discount:
            it.markup_percent = markup(it.rate_supply, it.unit_cost)
        if it.labour_cost is not None and not it.is_discount:
            it.labour_markup_percent = markup(it.rate_install, it.labour_cost)
        it.save(update_fields=["rate_supply", "rate_install", "unit_cost",
                               "labour_cost", "markup_percent",
                               "labour_markup_percent"])
        lines += 1
    for w in BoqItemWorking.objects.filter(item__boq=boq):
        if w.rate is not None:
            w.rate = cost(w.rate)
            w.rate_expr = f"{w.rate.normalize():f}"
        w.amount = cost(w.amount)
        w.save(update_fields=["rate", "rate_expr", "amount"])
    for c in boq.categories.all():          # unit-mode bills
        for f in ("lump_amount", "unit_amount", "unit_amount_supply",
                  "unit_amount_install"):
            v = getattr(c, f)
            if v is not None:
                setattr(c, f, to_mvr(v, rate))
        c.save()
    return {"offer_rate": str(rate), "official_rate": str(official),
            "lines_converted": lines}


# ---- an MVR offer priced in USD ---------------------------------------
#
# Some clients are offered rufiyaa but want the dollar figure beside every
# rate and amount (owner 2026-11-25). USD stays the cost basis and the bill
# is priced in it; the rufiyaa face is the dollar one at a rate the company
# sets for that offer — the market rate moves, so it is decided offer by
# offer and approved with the price. It is NOT the official rate
# (`fx.usd_rate`) the books and reports convert at. Rufiyaa is what the
# client is offered and pays, so a change of rate moves the rufiyaa figures
# and leaves the dollar ones alone.
CENT = Decimal("0.01")


def offer_rate(t):
    """MVR per USD on an MVR offer that shows USD too; None on any other."""
    return t.offer_rate if t.is_dual else None


def to_mvr(v, rate):
    """A dollar rate at the offer's rate, to the laari. Rates are converted
    and rounded ONE BY ONE and amounts built from the rounded rate, so qty ×
    the printed rufiyaa rate is the printed rufiyaa amount on every line."""
    return (Decimal(v or 0) * rate).quantize(CENT, ROUND_HALF_UP)


def line_money(it, rate):
    """What one line of an MVR offer priced in USD prints: the rufiyaa rate
    and amount, and the dollar pair they were worked from."""
    usd_rate, usd_amount = it.rate_total, it.amount
    if it.is_heading:
        mvr_rate = mvr_amount = Decimal("0")
    elif it.is_discount:
        mvr_rate = to_mvr(it.rate_supply, rate)
        mvr_amount = -mvr_rate
    else:
        mvr_rate = to_mvr(it.rate_supply, rate) + to_mvr(it.rate_install, rate)
        mvr_amount = (it.qty or Decimal("0")) * mvr_rate
    return {"rate": mvr_rate, "amount": mvr_amount,
            "rate_usd": usd_rate, "amount_usd": usd_amount,
            # the two legs, for a bill priced material and labour apart
            "material": (to_mvr(it.rate_supply, rate)
                         if it.rate_supply is not None else None),
            "labour": (to_mvr(it.rate_install, rate)
                       if it.rate_install is not None else None)}


def _set_currency(t, data):
    """The offer's currency, whether USD is shown beside MVR, and the rate.
    None if fine, else why not. The rate is part of the price, so it changes
    only while the offer is being priced."""
    keys = [k for k in ("currency", "usd_shown", "offer_rate") if k in data]
    if not keys:
        return None
    currency = ((data.get("currency") or "USD").upper()[:3]
                if "currency" in data else t.currency)
    shown = bool(data.get("usd_shown")) if "usd_shown" in data else t.usd_shown
    rate = t.offer_rate
    if "offer_rate" in data:
        raw = data.get("offer_rate")
        try:
            rate = (Decimal(str(raw)).quantize(Decimal("0.0001"))
                    if raw not in (None, "") else None)
        except (InvalidOperation, ValueError, TypeError):
            return "The exchange rate must be a number — rufiyaa per dollar."
    if shown:
        currency = "MVR"        # the dollar figures sit beside a rufiyaa offer
        if rate is None or rate <= 0:
            return ("Enter the exchange rate for this offer — rufiyaa per "
                    "US dollar, for example 22.")
        if rate > 1000:
            return "That exchange rate does not look right."
    else:
        rate = None
    changed = (currency != t.currency or shown != t.usd_shown
               or rate != t.offer_rate)
    if changed and t.pk and t.document.status != "DRAFT":
        return ("The currency and the exchange rate are part of the price "
                "that went up for approval — they change only while the "
                "offer is being priced.")
    t.currency, t.usd_shown, t.offer_rate = currency, shown, rate
    return None


@transaction.atomic
def record_outcome(t, outcome, data, actor):
    """How it ended. Awarded, lost or withdrawn — never left hanging."""
    doc = t.document
    if outcome not in DECIDED:
        return "The outcome must be awarded, lost or withdrawn."
    if doc.status not in OPEN_STATUSES:
        return "This tender already has an outcome."
    if outcome != "WITHDRAWN" and doc.status != "ISSUED":
        return ("Issue the offer before recording what the client decided "
                "about it.")
    # Withdrawing closes the tender, and it was one click with nothing
    # asked: a tender still being priced was withdrawn by a slip of the
    # hand (owner 2026-12-02). It now has to be said why — which a slip
    # cannot do — and the reason stays on the record.
    if outcome == "WITHDRAWN" and not str(data.get("lost_reason") or "").strip():
        return ("Say why the tender is being withdrawn. Withdrawing closes "
                "it: nothing more can be priced, changed or sent.")
    if outcome == "AWARDED":
        # A won offer becomes the job — all of it, or the BOQs the client
        # has awarded (core/tender_award.py). Everything is checked there
        # before anything is written, so an award that cannot be made leaves
        # the tender as it was.
        from . import tender_award
        return tender_award.award(t, data, actor)
    # Some of the offer has already been awarded: this is the client's
    # answer on the REST of it. The tender has made a project, so it closes
    # as awarded, with what was said of the remainder kept beside it.
    part = t.awards.exists()
    was = doc.status
    t.outcome_date = data.get("outcome_date") or date.today()
    if not part:
        t.outcome_ref = (data.get("outcome_ref") or "")[:60]
    t.lost_reason = data.get("lost_reason", "")
    t.lost_to = (data.get("lost_to") or "")[:160]
    t.save()
    to = "AWARDED" if part else outcome
    doc.status = to
    doc.save(update_fields=["status"])
    audit("tender", t.id,
          f"TENDER_REST_{outcome}" if part else f"TENDER_{outcome}",
          actor=actor, from_state=was, to_state=to,
          detail={"ref": doc.ref, "on": str(t.outcome_date),
                  "their_ref": t.outcome_ref,
                  **({"reason": t.lost_reason[:300]}
                     if t.lost_reason else {})})
    return None


@transaction.atomic
def reopen(t, data, actor):
    """Take back an outcome recorded by mistake: a tender marked withdrawn,
    or lost, that is neither. It returns to where it stood — with the client
    if its current revision had been issued, in draft if not — and the
    outcome that was written is cleared. An award is not taken back here:
    it has made a project."""
    if actor.role not in DETAIL_ROLES:
        return "The Director or Admin reopens a tender."
    doc = t.document
    # Awarded in part, and the rest then recorded as not awarded: the BOQs
    # that were not awarded are still on the tender's bill, so that answer
    # can be taken back. The awards already made stand — each is a project.
    rest = doc.status == "AWARDED" and boq_for(t) is not None
    if doc.status == "AWARDED" and not rest:
        return ("An awarded tender has become a project — it is not "
                "reopened.")
    # REPLACED: a split made by mistake. The offers split out of it stay as
    # they are — each is withdrawn on its own if it is not wanted.
    if doc.status not in ("WITHDRAWN", "LOST", "REPLACED") and not rest:
        return "This tender is open."
    reason = str(data.get("comment") or "").strip()
    if not reason:
        return "Say why it is being reopened."
    was = doc.status
    rev = doc.current_revision
    back = "ISSUED" if rev is not None and rev.issued_at else "DRAFT"
    t.outcome_date = None
    if not rest:
        t.outcome_ref = ""
    t.lost_reason = ""
    t.lost_to = ""
    t.save(update_fields=["outcome_date", "outcome_ref", "lost_reason",
                          "lost_to"])
    doc.status = back
    doc.save(update_fields=["status", "updated_at"])
    audit("tender", t.id, "TENDER_REOPENED", actor=actor, from_state=was,
          to_state=back, detail={"ref": doc.ref, "reason": reason[:300]})
    return None


# ---- the submission pack ----------------------------------------------

# The offer's default terms. Lifted from the owner's own SJR Operation Office
# workbook so a new tender starts where the last one ended rather than blank
# (owner 2026-09-09). Each is editable per tender.
DEFAULT_TERMS = {
    "payment_terms": ("40% advance with Letter of Award; 50% on progress "
                      "monthly payment; 5% on completion and handover; 5% "
                      "after the defects liability period"),
    # One entry to a line: "By client" is a list on the offer (owner
    # 2026-11-29).
    "client_provides": ("Transport of materials and workers to site\n"
                        "Accommodation, meals and drinking water for workers\n"
                        "Power and lighting for the works\n"
                        "Storage space"),
    "exclusions": ("Any works, permits or approvals not expressly described "
                   "in this bill of quantities"),
    "variations": ("Any change to scope, quantity or specification will be "
                   "priced and agreed in writing before execution"),
    "warranty_terms": ("12 months defects liability period from the date of "
                       "handover, covering workmanship and installed "
                       "materials"),
}


def _bills(boq, rate=None):
    """The priced bills, in order, for the summary page.

    A client reads a summary before a bill. The owner's workbook lists them as
    Bill No. 1..n with a description and a total, and a captured bill names
    itself on its own lines — every priced row carries its bill in `section`,
    so the section is what groups them. Headings inside a bill are trades, not
    bills. Only where the rows carry no section at all does the last heading
    stand in for the bill name, which is how a hand-typed BOQ of one heading
    per bill reads (owner 2026-09-09).
    """
    if boq is None:
        return [], Decimal("0")
    from .commercial import bill_groups
    rows, total = [], Decimal("0")
    groups = bill_groups(boq.items.all().order_by("sort_order", "id"))
    # A bill divided into several BOQs (FOH, BOH, MEP): each bill says which
    # it is in and its number there (`pno`), which is how it prints. `no`
    # stays one count over the whole offer — it is how a bill is told from
    # another, and two BOQs each have a Bill No. 1.
    names = dict(boq.packages.values_list("id", "name"))
    within = {}
    for no, (name, lines) in enumerate(groups, 1):
        pid = lines[0].package_id
        within[pid] = within.get(pid, 0) + 1
        current = {"no": no, "name": name, "amount": Decimal("0"),
                   "amount_usd": Decimal("0"), "lines": len(lines),
                   "package": pid, "package_name": names.get(pid, ""),
                   "pno": within[pid]}
        rows.append(current)
        for it in lines:
            # `rate` set = an MVR offer priced in USD: the amounts are
            # rufiyaa and each bill carries its dollar total beside it.
            money = line_money(it, rate) if rate is not None else None
            amount = (money["amount"] if money else it.amount) or Decimal("0")
            total += amount
            current["amount"] += amount
            current["amount_usd"] += (money["amount_usd"] if money
                                      else Decimal("0")) or Decimal("0")
    return rows, total


def boq_parts(boq, bills):
    """The BOQs of a divided bill as the offer shows them: each with its own
    bills (its sub summary) and its total, for the grand summary. [] for a
    bill that is not divided. A BOQ with nothing priced in it is left out —
    it has no summary to print — and the rest are numbered as they stand."""
    if boq is None:
        return []
    out = []
    for p in boq.packages.all():
        mine = [b for b in bills if b.get("package") == p.id]
        if not mine:
            continue
        out.append({
            "id": p.id, "no": len(out) + 1, "name": p.name, "bills": mine,
            "amount": sum((b["amount"] for b in mine), Decimal("0")),
            "amount_usd": sum((b["amount_usd"] for b in mine),
                              Decimal("0"))})
    return out


def bill_totals(t, boq=None):
    """(total in the offer's currency, dollar total or None). On an MVR offer
    priced in USD the first is rufiyaa — the sum of the lines as they print,
    not the dollar total times the rate."""
    boq = boq if boq is not None else boq_for(t)
    rate = offer_rate(t)
    if boq is None:
        return Decimal("0"), (Decimal("0") if rate is not None else None)
    if rate is None:
        return boq.total, None
    rows, total = _bills(boq, rate)
    return total, sum((r["amount_usd"] for r in rows), Decimal("0"))


def being_priced(t, bill_total):
    """The offer is in drafting on a priced bill: its figures come from the
    bill, not from the value the last revision went up at."""
    return (Decimal(bill_total or 0) > 0 and t.pk is not None
            and t.document.status == "DRAFT")


def offered_subtotal(t, bill_total):
    """The sub total the summary starts from: the value offered with the
    discount put back, less the BOQs already awarded off this revision — or
    the bill's own total while it is being priced or no value has been
    given."""
    if t.value_submitted is None or being_priced(t, bill_total):
        return Decimal(bill_total or 0)
    return (still_offered(t, t.value_submitted)
            + (t.discount_amount or Decimal("0")))


def money_stack(t, bill_total, bill_total_usd=None):
    """Subtotal, discount, provisional sums, GST, grand total.

    Built on the OFFERED figure, because that is what the client was told; the
    bill's own total is shown beside it when they differ rather than quietly
    reconciled.

    The value offered is the sum AFTER the discount — the price the Director
    and the signatory approve, the figure the markup is read on and the
    contract sum an award carries. The sub total is therefore that value with
    the discount put back, which on an offer that is its bill less a discount
    is the bill's own total, and the discount brings it down to the value.
    Until 2026-12-15 the value was read as the sub total and the discount
    taken off it again, so an offer sent up at its discounted price printed
    the discount twice (owner 2026-12-15).

    While the offer is still being priced there is no value for this
    revision yet — the one on the tender is the last revision's — so the
    stack is worked from the bill: the bill, less the discount.

    The discount comes off the priced work, before the provisional sums are
    added: a provisional sum is an allowance to be spent, not our price, and
    discounting it would be discounting the client's own money. GST is charged
    on what is left, because GST is charged on what the client actually pays
    (owner 2026-09-10).
    """
    discount = t.discount_amount or Decimal("0")
    sub = offered_subtotal(t, bill_total)
    after_discount = sub - discount
    items = [{"label": i.label, "amount": i.amount}
             for i in t.provisional_items.all()]
    prov = sum((i["amount"] for i in items), Decimal("0"))
    net = after_discount + prov
    pct = t.gst_percent or Decimal("0")
    gst = (net * pct / Decimal("100")).quantize(Decimal("0.01"))
    out = {"subtotal": sub,
           "discount": discount,
           "discount_label": t.discount_label or "Discount",
           "after_discount": after_discount,
           "provisional_items": items,
           "provisional": prov, "net": net,
           "gst_percent": pct, "gst": gst, "grand_total": net + gst}
    rate = offer_rate(t)
    if rate is not None:
        # The dollar column of an MVR offer. The discount and the provisional
        # sums are entered in rufiyaa — that is what the client pays — and
        # shown in dollars at the offer's rate; the subtotal is the bill's own
        # dollar total while the offer is the bill, so the column agrees with
        # the bill behind it. Each row is rounded and the column then added
        # up, so it foots.
        def usd(v):
            return (Decimal(v or 0) / rate).quantize(CENT, ROUND_HALF_UP)
        billed = (bill_total_usd is not None
                  and abs(sub - Decimal(bill_total or 0)) < CENT)
        u_sub = (Decimal(bill_total_usd).quantize(CENT, ROUND_HALF_UP)
                 if billed else usd(sub))
        u_disc = usd(discount)
        u_items = [usd(i["amount"]) for i in items]
        u_net = u_sub - u_disc + sum(u_items, Decimal("0"))
        u_gst = (u_net * pct / Decimal("100")).quantize(CENT, ROUND_HALF_UP)
        for i, u in zip(items, u_items):
            i["amount_usd"] = u
        out["usd"] = {"subtotal": u_sub, "discount": u_disc,
                      "after_discount": u_sub - u_disc,
                      "provisional": sum(u_items, Decimal("0")),
                      "net": u_net, "gst": u_gst,
                      "grand_total": u_net + u_gst}
    return out


def snapshot(t):
    """The one-screen picture the Director and the signatory review: what is
    offered, what it is expected to cost, the markup, the money stack the
    client will see, the terms, and how complete the tender file is. Internal
    — the cost side never prints (owner 2026-09-17)."""
    doc = t.document
    boq = boq_for(t)
    rate = offer_rate(t)
    bill_total, bill_usd = bill_totals(t, boq)
    bill_total = Decimal(bill_total).quantize(Decimal("0.001"))
    rev = doc.current_revision
    value = _dec((rev.payload or {}).get("value")) if rev else None
    if value is None:
        value = t.value_submitted
    # an offer awarded in part: what is still on it
    value = still_offered(t, value)
    from .commercial import cost_summary, manpower_summary
    cs = cost_summary(list(boq.items.all())) if boq is not None else {
        "estimated_cost": Decimal("0"), "priced_lines": 0, "costed_lines": 0}
    cost = cs["estimated_cost"]
    # The markup is read on the dollar figures: the bill is priced and
    # costed in USD, and the rufiyaa offer is that price at the offer's rate.
    # The value is the sum after the discount: with the discount put back it
    # is the bill's total where the offer is the bill.
    discount = t.discount_amount or Decimal("0")
    is_bill = value is not None and abs(value + discount - bill_total) < CENT
    value_usd = None
    if rate is not None and value is not None:
        value_usd = (Decimal(bill_usd).quantize(CENT, ROUND_HALF_UP)
                     - (discount / rate).quantize(CENT, ROUND_HALF_UP)
                     if is_bill
                     else (value / rate).quantize(CENT, ROUND_HALF_UP))
    priced = value_usd if rate is not None else value
    markup = markup_pct = margin_pct = None
    if priced is not None and cost > 0:
        markup = (priced - cost).quantize(Decimal("0.001"))
        markup_pct = (markup / cost * 100).quantize(Decimal("0.1"))
        margin_pct = ((markup / priced * 100).quantize(Decimal("0.1"))
                      if priced else None)
    stack = money_stack(t, bill_total, bill_usd)
    items = TenderQueryItem.objects.filter(query__tender=t)
    return {
        "rev_label": rev.rev_label if rev else None,
        "offer_value": value, "bill_total": bill_total,
        # Compared to the cent: the offer is entered to two decimals and a
        # bill of three-decimal quantities and rates rarely totals to a whole
        # cent, so an exact comparison flagged offers that were the bill's
        # own total (seen on a sample offer, 78,415.54 against 78,415.536).
        "bill_matches_offer": (value is None or bill_total == 0 or is_bill),
        # what the bill comes to less the discount: the value to send up
        # where the offer is the bill
        "bill_less_discount": (bill_total - discount).quantize(
            CENT, ROUND_HALF_UP),
        # An MVR offer priced in USD: the rate, and the dollar side.
        "dual": rate is not None, "offer_rate": rate,
        "offer_value_usd": value_usd,
        "bill_total_usd": (Decimal(bill_usd).quantize(CENT, ROUND_HALF_UP)
                           if rate is not None else None),
        "grand_total_usd": (stack["usd"]["grand_total"]
                            if rate is not None else None),
        "cost_currency": (boq.currency if boq is not None else "USD"),
        "estimated_cost": cost, "cost_note": t.cost_note,
        "priced_lines": cs["priced_lines"], "costed_lines": cs["costed_lines"],
        "manpower": manpower_summary(list(boq.items.all()) if boq is not None
                                     else [], t.duration_days),
        "markup": markup, "markup_percent": markup_pct,
        "margin_percent": margin_pct,
        "discount": stack["discount"], "discount_label": stack["discount_label"],
        "provisional": stack["provisional"], "gst_percent": stack["gst_percent"],
        "gst": stack["gst"], "grand_total": stack["grand_total"],
        "duration_days": t.duration_days, "validity_days": t.validity_days,
        "payment_terms": t.payment_terms, "due_date": t.due_date,
        "documents": doc.attachments.exclude(kind="GENERATED_PDF").count(),
        "visits_held": t.events.filter(held_on__isnull=False).count(),
        "visits_planned": t.events.filter(held_on__isnull=True).count(),
        "queries_asked": items.count(),
        "queries_answered": sum(1 for i in items if i.is_answered),
        "digest_read": t.digests.filter(status="DONE").exists(),
        # a value-engineering revision: its options, and the margin with them
        "ve": _ve_approval(t),
        # a bill divided into several BOQs: what each comes to, what it is
        # expected to cost, and who priced it — in the bill's own currency
        "packages": _package_review(boq),
    }


def _package_review(boq):
    from . import boq_packages
    out = []
    for p in boq_packages.summary(boq):
        cost = p["estimated_cost"]
        full = p["priced_lines"] and p["costed_lines"] == p["priced_lines"]
        out.append({
            "id": p["id"], "no": p["no"], "name": p["name"],
            "bills": len(p["bills"]), "lines": p["lines"],
            "amount": p["amount"], "estimated_cost": cost,
            "priced_lines": p["priced_lines"],
            "costed_lines": p["costed_lines"],
            # a markup read off half a BOQ's costs is not that BOQ's markup
            "markup_percent": (((p["amount"] - cost) / cost * 100).quantize(
                Decimal("0.1")) if cost > 0 and full else None),
            "assigned_to": p["assigned_to"], "priced": p["priced"]})
    return out


def _ve_approval(t):
    from . import value_engineering
    return value_engineering.approval(t)


def _money(v):
    """Grouped to thousands. A proposal that prints 1033450.02 for its grand
    total looks like a spreadsheet dump, not an offer (owner 2026-09-09)."""
    return f"{Decimal(v or 0).quantize(Decimal('0.01')):,}"


def _bill_heads(split, dual):
    """The money columns of the printed bill, as (label, width in points).

    A bill priced material and labour apart prints both rates. It used to
    print one Rate column holding the material rate alone, beside an amount
    that included the labour — so qty × rate was not the amount, and a
    labour-only line showed an amount against no rate at all (owner
    2026-11-26)."""
    if dual and split:
        return [("Material (MVR)", 45), ("Labour (MVR)", 45),
                ("Amount (MVR)", 56), ("Material (USD)", 42),
                ("Labour (USD)", 42), ("Amount (USD)", 50)]
    if dual:
        return [("Rate (MVR)", 54), ("Amount (MVR)", 62),
                ("Rate (USD)", 50), ("Amount (USD)", 56)]
    if split:
        return [("Material", 54), ("Labour", 54), ("Amount", 64)]
    return [("Rate", 56), ("Amount", 64)]


def offer_date(t):
    """The date printed on the offer: the day it was sent for approval.

    It used to print the day the enquiry was opened until the offer was
    issued, then the day of issue — so the document the approvers signed off
    was dated weeks before it was priced, and changed its date when it went
    out. The date is now fixed with the value when the offer goes up, and
    stays that for the life of the revision. While an offer is still being
    priced it has no such date yet and a preview carries today's; one sent
    back for rework is being priced again (owner 2026-11-26)."""
    from django.utils import timezone

    from .models import AuditLog
    doc = t.document
    rev = doc.current_revision
    if rev is None:
        return doc.doc_date
    if doc.status == "DRAFT" and rev.issued_at is None:
        return timezone.localdate()
    stamp = (rev.payload or {}).get("sent_for_approval_on")
    if stamp:
        try:
            return date.fromisoformat(stamp)
        except ValueError:
            pass
    # Revisions sent up before the date was kept. One already issued keeps
    # the date its document went out under; one still with an approver takes
    # the day the trail says it was sent.
    if rev.issued_at is not None:
        return timezone.localtime(rev.issued_at).date()
    sent = (AuditLog.objects.filter(entity="tender", entity_id=t.id,
                                    event="TENDER_SENT_FOR_APPROVAL",
                                    detail__rev=rev.rev_label)
            .order_by("-id").first())
    return timezone.localtime(sent.at).date() if sent else doc.doc_date


def by_client_bill_items(boq):
    """The bill lines answered "By client", as they read without the
    bracketed tag the QS used to write after them."""
    import re
    if boq is None:
        return []
    out = []
    for it in boq.items.all().order_by("sort_order", "id"):
        if it.is_heading or it.price_note != "BY_CLIENT":
            continue
        text = re.sub(r"\s*[(\[][^()\[\]]{1,20}[)\]]\s*\.?\s*$", "",
                      (it.description or "").strip()).strip()
        if text:
            out.append(text)
    return out


def by_client_entries(t, boq=None):
    """Everything the client provides, for the offer's terms: what the QS
    listed, then the bill's own "By client" lines that the list does not
    already name. Two places said it before — a sentence in the terms and a
    tag on a bill line — and neither was the whole of it (owner 2026-11-29)."""
    boq = boq if boq is not None else boq_for(t)
    typed = [x.strip() for x in
             (t.client_provides or DEFAULT_TERMS["client_provides"]).splitlines()
             if x.strip()]
    seen = {x.lower().rstrip(".") for x in typed}
    out = list(typed)
    for text in by_client_bill_items(boq):
        key = text.lower().rstrip(".")
        if key not in seen:
            seen.add(key)
            out.append(text)
    return out


def _as_list(entries):
    """One entry reads as a sentence; several print one to a line."""
    return entries[0] if len(entries) == 1 else "\n".join(
        f"\u2022 {x}" for x in entries)


def _heading_text(it):
    """What a heading row prints. A trade heading inside a bill — "3.1 Earth
    Works" — prints its own title. It used to print the name of the bill it
    sits in, because every row carries its bill in `section`: three trades of
    one bill printed as the bill's name three times (TDR-BVR-001, owner
    2026-11-26). The row that opens a bill, whose title is part of the bill's
    name, still prints the name in full ("Bill No. 01 - Preliminaries")."""
    own = (it.description or "").strip()
    bill = (it.section or "").strip()
    if not own or own.lower() in bill.lower():
        return bill or own
    return f"{it.item_code.strip()}  {own}" if (it.item_code or "").strip() else own


def _is_note(it):
    """A heading row that is really a preamble note — a sentence or a
    paragraph, not a title. A captured bill files every unpriced row as a
    heading, general notes included; a note prints as a plain line of the
    bill, in full, and a title as a heading band."""
    if not it.is_heading:
        return False
    own = (it.description or "").strip()
    bill = (it.section or "").strip()
    if not own or own.lower() in bill.lower():
        return False
    return len(own) > 90 or "\n" in own


def _line_fmt(it, rate, split=False):
    """A bill line's money, grouped for print: the named figures, and
    `cells` — the same figures in the order of `_bill_heads`.

    A line with nothing to pay prints blank, not 0.00: a bill carries
    preamble notes and "by client" items among its priced lines, and a column
    of zeros against them read as prices (owner 2026-11-26, TDR-BVR-001)."""
    def f(v):
        return _money(v) if v else ""
    if it.price_note and not it.is_heading:
        # "By client", "Included", "N/A", "Excluded": said where the money
        # would be, in each currency's amount column, with no rate.
        said = it.price_note_label
        n_rate = 2 if split else 1
        cells = [""] * n_rate + [said]
        out = {"rate": "", "amount": said, "cells": cells}
        if rate is not None:
            out.update({"rate_usd": "", "amount_usd": said,
                        "cells": cells + cells})
        return out
    priced = (it.rate_supply is not None or it.rate_install is not None)
    if rate is None:
        out = {"rate": f(it.rate_total) if priced else "",
               "amount": f(it.amount)}
        out["cells"] = ([f(it.rate_supply), f(it.rate_install), out["amount"]]
                        if split else [out["rate"], out["amount"]])
        return out
    m = line_money(it, rate)
    plain = priced and not it.is_discount
    out = {"rate": f(m["rate"]) if plain else "",
           "amount": f(m["amount"]),
           "rate_usd": f(m["rate_usd"]) if plain else "",
           "amount_usd": f(m["amount_usd"])}
    if split:
        legs = plain and not it.is_heading
        out["cells"] = [
            f(m["material"]) if legs else "", f(m["labour"]) if legs else "",
            out["amount"],
            f(it.rate_supply) if legs else "", f(it.rate_install) if legs else "",
            out["amount_usd"]]
    else:
        out["cells"] = [out["rate"], out["amount"],
                        out["rate_usd"], out["amount_usd"]]
    return out


def submission_context(t):
    """Everything the cover, the summary and the bill print."""
    from .commercial import amount_in_words
    from .pdf import _font_dir, company_info, mark_src

    doc = t.document
    rev = doc.current_revision
    boq = boq_for(t)
    rate = offer_rate(t)
    bills, bill_total = _bills(boq, rate)
    bill_usd = (sum((b["amount_usd"] for b in bills), Decimal("0"))
                if rate is not None else None)
    stack = money_stack(t, bill_total, bill_usd)
    split = bool(boq is not None and boq.split_rates)
    heads = _bill_heads(split, rate is not None)
    n_rate = 2 if split else 1          # rate columns before each amount

    def total_cells(amount, amount_usd):
        # The total row: blank under the rates, the total under each amount.
        cells = [""] * (n_rate - 1) + [_money(amount)]
        if rate is not None:
            cells += [""] * n_rate + [_money(amount_usd)]
        return cells
    tot_cells = total_cells(bill_total, bill_usd)

    def fdate(d):
        return d.strftime("%d %B %Y") if d else ""

    names = signoff(t)
    # A value-engineering revision prints its options and how the price came
    # down from the offer before it; its changed lines are marked on the bill.
    from . import value_engineering
    ve = value_engineering.pack_context(t)
    ve_tags = (ve or {}).get("tags") or {}
    terms = [
        ("Offer validity", f"{t.validity_days} days from the date of issue"),
        ("Project duration",
         f"{t.duration_days} calendar days from site handover and receipt of "
         "advance payment" if t.duration_days else ""),
        ("Payment terms", t.payment_terms or DEFAULT_TERMS["payment_terms"]),
        ("Currency",
         (f"This offer is made in Maldivian Rufiyaa (MVR). The US Dollar "
          f"amounts are shown beside them for reference. GST at "
          f"{t.gst_percent:g}% shown separately") if rate is not None else
         f"{t.currency}. GST at {t.gst_percent:g}% shown separately"),
        ("By client", _as_list(by_client_entries(t, boq))),
        ("Exclusions", t.exclusions or DEFAULT_TERMS["exclusions"]),
        ("Variations", t.variations or DEFAULT_TERMS["variations"]),
        ("Warranty / DLP",
         t.warranty_terms or DEFAULT_TERMS["warranty_terms"]),
        # then whatever further terms this offer carries, in their own order
        *[(x.get("label", ""), x.get("text", ""))
          for x in (t.extra_terms or []) if isinstance(x, dict)],
    ]
    bill_rows = ([{
        "is_heading": it.is_heading and not _is_note(it),
        "is_note": _is_note(it),
        "section": _heading_text(it),
        "item_code": it.item_code, "description": it.description,
        "unit": it.unit,
        "qty": (f"{it.qty:,}" if it.qty is not None else ""),
        "ve_tag": ve_tags.get(it.id, ""),
        "package": it.package_id,
        **_line_fmt(it, rate, split),
    } for it in boq.items.all().order_by("sort_order", "id")]
        if boq is not None else [])

    def bill_fmt(b):
        return {**b, "amount_fmt": _money(b["amount"]),
                "usd_fmt": _money(b["amount_usd"])}
    # A bill divided into several BOQs prints a grand summary of the BOQs,
    # then each BOQ with its own summary and its own bills (owner 2026-12-13).
    parts = [{**p, "amount_fmt": _money(p["amount"]),
              "usd_fmt": _money(p["amount_usd"]),
              "bills": [bill_fmt(b) for b in p["bills"]],
              "rows": [r for r in bill_rows if r["package"] == p["id"]],
              "tot_cells": total_cells(p["amount"], p["amount_usd"])}
             for p in boq_parts(boq, bills)]
    return {
        "mark_src": mark_src(), "font_dir": _font_dir(),
        "co": company_info(),
        "packages": parts,
        # The cover's reference: theirs if they keep one, ours otherwise.
        "ref": t.doc_ref or doc.ref,
        "system_ref": doc.ref,
        "rev_label": rev.rev_label if rev else "R0",
        "issue_date": fdate(offer_date(t)),
        "value_words": amount_in_words(stack["grand_total"], t.currency),
        "due_date": fdate(t.due_date),
        "enquiry_date": fdate(t.enquiry_date),
        "tender": t, "doc": doc, "rev": rev, "site": doc.site,
        "boq": boq, "bills": [bill_fmt(b) for b in bills],
        "bill_total": bill_total, "bill_total_fmt": _money(bill_total),
        # An MVR offer priced in USD prints a dollar column beside every
        # rufiyaa one (owner 2026-11-25).
        "dual": rate is not None,
        "bill_total_usd_fmt": _money(bill_usd) if rate is not None else "",
        "stack_usd_fmt": ({k: _money(v) for k, v in stack["usd"].items()}
                          if rate is not None else {}),
        # Pre-formatted so the document does not print a raw decimal at a
        # client. Only the money — the rate, the label and the provisional
        # rows are not amounts and must not go through the formatter.
        "stack_fmt": {k: _money(v) for k, v in stack.items()
                      if k not in ("gst_percent", "discount_label",
                                   "provisional_items", "usd")},
        "prov_rows": [{**p, "amount_fmt": _money(p["amount"]),
                       "usd_fmt": _money(p.get("amount_usd"))}
                      for p in stack["provisional_items"]],
        # The bill itself, with its money already grouped.
        "boq_rows": bill_rows,
        # The bill's money columns and how its rows span them.
        "bill_heads": [{"label": h, "width": w} for h, w in heads],
        "bill_head_span": 3 + len(heads),
        "bill_tot_cells": tot_cells,
        "bill_compact": split and rate is not None,
        "offered": stack["subtotal"],
        "diverges": (t.value_submitted is not None
                     and abs(stack["subtotal"] - bill_total)
                     >= Decimal("0.01")),
        "stack": stack,
        "terms": [(k, v) for k, v in terms if v],
        "prepared_by": (t.prepared_by
                        or (t.assigned_to.full_name if t.assigned_to_id
                            else "")),
        "reviewed_by": names["reviewed_by"],
        "approved_by": names["approved_by"],
        # an approval not yet given says so; an issued offer prints as sent
        "signoff_pending": not names["issued"],
        # not yet cleared by a signatory: every page is marked a draft
        "not_for_issue": not cleared_for_issue(t),
        # A company registered for GST holds a GST TIN; one that is not has
        # a plain TIN, and its cover must not call it a GST number.
        "tin_label": ("GST TIN" if "GST" in (company_info().get("tin") or "")
                      .upper() else "TIN"),
        # our side of the acknowledgement, once a signatory has cleared it
        "our_sign": signed_for_company(t),
        "issued_on": rev.issued_at if rev else None,
        "our_bill": t.submit_our_format,
        "ve": ve,
        "pack_title": ("Value Engineering Proposal"
                       if ve and not ve["final"]
                       else "Bill of Quantities and Commercial Proposal"),
        "pack_subtitle": ("Final offer after value engineering"
                          if ve and ve["final"] else ""),
    }


# ---- what the price rests on ------------------------------------------
#
# A site visit and a tender meeting are the same shape of thing: arranged for
# a date with a team going, then written up afterwards. There is no
# request-and-wait step — that was invented, and is not how it is run (owner
# 2026-09-09).

def schedule_event(t, data, actor):
    """Put a visit or a meeting in the diary."""
    if t.document.status not in OPEN_STATUSES:
        return None, "This tender is closed."
    when = data.get("scheduled_on")
    if not when:
        return None, "When is it?"
    kind = (data.get("kind") or "VISIT").upper()
    if kind not in dict(TenderEvent.Kind.choices):
        return None, "A tender event is a site visit or a meeting."
    e = TenderEvent.objects.create(
        tender=t, kind=kind, scheduled_on=when,
        attendees=data.get("attendees", ""),
        client_attendees=data.get("client_attendees", ""),
        location=(data.get("location") or "")[:160],
        notes=data.get("notes", ""), created_by=actor)
    audit("tender", t.id, "TENDER_EVENT_SCHEDULED", actor=actor,
          detail={"ref": t.document.ref, "kind": kind,
                  "on": str(e.scheduled_on)})
    return e, None


def record_event(t, event_id, data, actor):
    """Write it up afterwards: what was seen, or what was discussed.

    A meeting's value is in the note; a visit's is in the note and the photos.
    Either way it is the half of the price that is not in the drawings.
    """
    e = t.events.filter(pk=event_id).first()
    if e is None:
        return None, "That is not on this tender."
    e.held_on = data.get("held_on") or e.scheduled_on
    for f in ("attendees", "client_attendees", "notes"):
        if f in data:
            setattr(e, f, data.get(f) or "")
    if "location" in data:
        e.location = (data.get("location") or "")[:160]
    e.save()
    audit("tender", t.id, "TENDER_EVENT_RECORDED", actor=actor,
          detail={"ref": t.document.ref, "kind": e.kind,
                  "on": str(e.held_on)})
    return e, None


def cancel_event(t, event_id, actor):
    """One that did not happen. Only before it is written up — a record of a
    meeting that took place is not deleted."""
    e = t.events.filter(pk=event_id).first()
    if e is None:
        return "That is not on this tender."
    if e.is_held:
        return ("This one has been written up. Its record stays; edit the "
                "notes if they are wrong.")
    e.delete()
    return None


# ---- tender queries (TQ) ----------------------------------------------
#
# The sheet of questions put to the client during the tender period. NOT an
# RFI — that name is taken twice over in this app, by the contract-stage
# request for information and by the inspection request. A TQ carries several
# numbered questions, goes out under its own reference in our format, and the
# answers come back written against each question (owner 2026-09-09).

@transaction.atomic
def open_query(t, data, actor):
    """Start a new query sheet. Questions are added to it before it goes."""
    if t.document.status not in OPEN_STATUSES:
        return None, "This tender is closed."
    n = (t.queries.order_by("-number").values_list("number", flat=True)
         .first() or 0) + 1
    q = TenderQuery.objects.create(
        tender=t, number=n, subject=(data.get("subject") or "")[:200],
        raised_on=data.get("raised_on") or date.today(), created_by=actor)
    audit("tender", t.id, "TENDER_QUERY_OPENED", actor=actor,
          detail={"ref": q.ref})
    return q, None


@transaction.atomic
def add_question(t, query_id, data, actor):
    """Put another question on a sheet that has not gone out yet."""
    q = t.queries.filter(pk=query_id).first()
    if q is None:
        return None, "That query is not on this tender."
    if q.is_issued:
        return None, (f"{q.ref} is with the client. Take it back to add to "
                      "it, or open a new query.")
    text = (data.get("question") or "").strip()
    if not text:
        return None, "What is the question?"
    n = (q.items.order_by("-number").values_list("number", flat=True)
         .first() or 0) + 1
    item = TenderQueryItem.objects.create(
        query=q, number=n, question=text,
        reference=(data.get("reference") or "")[:160])
    return item, None


_WITH_CLIENT = ("{ref} is with the client. Take it back to correct it — it "
                "goes out again marked as a revision.")
_ANSWERED = ("The client has answered question {n} — its wording stays, as "
             "what they answered.")


def _draft_item(t, query_id, item_id):
    """The question, on a sheet that can still be changed, or the reason
    not: (query, item, error)."""
    q = t.queries.filter(pk=query_id).first()
    if q is None:
        return None, None, "That query is not on this tender."
    if q.is_issued:
        return q, None, _WITH_CLIENT.format(ref=q.ref)
    item = q.items.filter(pk=item_id).first()
    if item is None:
        return q, None, "That question is not on this query."
    if item.is_answered:
        return q, item, _ANSWERED.format(n=item.number)
    return q, item, None


@transaction.atomic
def edit_question(t, query_id, item_id, data, actor):
    """Reword a question, or change the drawing or clause it cites, on a
    sheet that has not gone out — or has been taken back (owner 2026-12-10:
    a sheet went out with a slip in it and nothing on it could be put
    right)."""
    q, item, msg = _draft_item(t, query_id, item_id)
    if msg:
        return None, msg
    text = (data.get("question") or "").strip()
    if not text:
        return None, "What is the question?"
    item.question = text
    if "reference" in data:
        item.reference = (data.get("reference") or "").strip()[:160]
    item.save(update_fields=["question", "reference"])
    audit("tender", t.id, "TENDER_QUERY_QUESTION_EDITED", actor=actor,
          detail={"ref": q.ref, "question": item.number})
    return item, None


@transaction.atomic
def remove_question(t, query_id, item_id, actor):
    """Take a question off a sheet that can still be changed. Those after
    it move up, so the sheet never prints 1, 2, 4."""
    q, item, msg = _draft_item(t, query_id, item_id)
    if msg:
        return msg
    was = item.number
    _reopen_points(t, [item.id])
    item.delete()
    # upwards in order, so no two ever hold the same number on the way
    for it in q.items.filter(number__gt=was).order_by("number"):
        it.number -= 1
        it.save(update_fields=["number"])
    audit("tender", t.id, "TENDER_QUERY_QUESTION_REMOVED", actor=actor,
          detail={"ref": q.ref, "question": was})
    return None


def _reopen_points(t, item_ids):
    """A bill-check point that was settled by putting it to the client is
    open again once its question is taken off the sheet — otherwise it would
    read as dealt with when nobody is going to be asked."""
    t.flags.filter(query_item_id__in=item_ids, status="ACCEPTED").update(
        status="OPEN", decided_by=None, decided_at=None)


def edit_query(t, query_id, data, actor):
    """Change what a sheet says it concerns, before it goes."""
    q = t.queries.filter(pk=query_id).first()
    if q is None:
        return None, "That query is not on this tender."
    if q.is_issued:
        return None, _WITH_CLIENT.format(ref=q.ref)
    q.subject = (data.get("subject") or "").strip()[:200]
    q.save(update_fields=["subject"])
    return q, None


@transaction.atomic
def reopen_query(t, query_id, actor):
    """Take an issued sheet back to correct it.

    It was final once issued — "questions are not reworded, and anything
    further is a new query" — which left a sheet sent with a slip in it
    beyond repair (owner 2026-12-10). It can now be taken back, corrected
    and issued again. The client may already hold the first one, so the
    next goes out under the same reference marked Rev 1, Rev 2…; and a
    question the client has answered keeps its wording."""
    q = t.queries.filter(pk=query_id).first()
    if q is None:
        return None, "That query is not on this tender."
    if not q.is_issued:
        return None, f"{q.ref} has not been issued."
    if t.document.status not in OPEN_STATUSES:
        return None, "This tender is closed."
    was = q.issued_at
    q.issued_at = None
    q.save(update_fields=["issued_at"])
    audit("tender", t.id, "TENDER_QUERY_TAKEN_BACK", actor=actor,
          detail={"ref": q.ref, "issued": was.date().isoformat(),
                  "next": q.cited_ref,
                  "answered": q.answered_count})
    return q, None


@transaction.atomic
def remove_query(t, query_id, actor):
    """Delete a whole sheet — only one the client has never been sent."""
    q = t.queries.filter(pk=query_id).first()
    if q is None:
        return "That query is not on this tender."
    if q.issue_count or q.is_issued:
        return (f"{q.ref} has been sent to the client, so it stays on the "
                "record. Take it back to correct it.")
    ref, n = q.ref, q.items.count()
    _reopen_points(t, list(q.items.values_list("id", flat=True)))
    q.delete()
    audit("tender", t.id, "TENDER_QUERY_REMOVED", actor=actor,
          detail={"ref": ref, "questions": n})
    return None


def issue_query(t, query_id, actor):
    """Send the sheet. After this it is what the client holds; to correct it
    it is taken back (`reopen_query`) and sent again as a revision."""
    q = t.queries.filter(pk=query_id).first()
    if q is None:
        return None, "That query is not on this tender."
    if q.is_issued:
        return None, f"{q.ref} has already been issued."
    if not q.items.exists():
        return None, "Add at least one question before issuing it."
    from django.utils import timezone
    q.issued_at = timezone.now()
    q.issue_count += 1
    q.save(update_fields=["issued_at", "issue_count"])
    audit("tender", t.id, "TENDER_QUERY_ISSUED", actor=actor,
          detail={"ref": q.cited_ref, "questions": q.items.count()})
    return q, None


def answer_question(t, query_id, item_id, data, actor):
    """Record the client's answer to ONE question.

    Per question, not per sheet: a client commonly answers three of five and
    leaves the rest, and a sheet marked simply "answered" would hide that.
    """
    q = t.queries.filter(pk=query_id).first()
    if q is None:
        return None, "That query is not on this tender."
    item = q.items.filter(pk=item_id).first()
    if item is None:
        return None, "That question is not on this query."
    answer = (data.get("answer") or "").strip()
    if not answer:
        return None, "Enter the client's answer."
    item.answer = answer
    item.answered_on = data.get("answered_on") or date.today()
    item.save(update_fields=["answer", "answered_on"])
    if "client_ref" in data:
        q.client_ref = (data.get("client_ref") or "")[:60]
    q.responded_on = item.answered_on
    q.save(update_fields=["client_ref", "responded_on"])
    audit("tender", t.id, "TENDER_QUERY_ANSWERED", actor=actor,
          detail={"ref": q.ref, "question": item.number})
    return item, None


def assign(t, user_id, actor):
    """Whose job this is. Read off the register far more often than edited."""
    if not user_id:
        t.assigned_to = None
    else:
        u = User.objects.filter(pk=user_id, is_active=True).first()
        if u is None:
            return "That person is not on the system."
        t.assigned_to = u
    t.save(update_fields=["assigned_to"])
    audit("tender", t.id, "TENDER_ASSIGNED", actor=actor,
          detail={"ref": t.document.ref,
                  "to": t.assigned_to.full_name if t.assigned_to else None})
    return None


def query_context(q):
    """What the TQ sheet prints."""
    from .pdf import _font_dir, company_info, mark_src

    t = q.tender
    def fdate(d):
        return d.strftime("%d %b %Y") if d else ""
    return {
        "mark_src": mark_src(), "font_dir": _font_dir(),
        "co": company_info(), "ref": q.cited_ref,
        "issue_date": fdate(q.issued_at.date() if q.issued_at else q.raised_on),
        "q": q, "tender": t, "site": t.document.site,
        "items": list(q.items.all()),
        "tender_ref": t.document.ref,
    }



# ---- supplier quotes -----------------------------------------------------

def add_quote(t, data, upload, actor):
    """File a supplier's quotation on the tender, as an upload or a link."""
    from urllib.parse import urlparse

    from .models import Attachment, TenderQuote
    if t.document.status not in OPEN_STATUSES:
        return None, "This tender is closed."
    supplier = (data.get("supplier") or "").strip()[:160]
    if not supplier:
        return None, "Who is the quote from?"
    link = (data.get("url") or "").strip()
    if upload is None and not link:
        return None, ("Attach the quote as a file, or paste a link to where "
                      "it is kept.")
    if upload is not None and link:
        return None, "File a quote as an upload or as a link, not both."
    doc = t.document
    if link:
        parsed = urlparse(link)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return None, ("That is not a web link. Paste the full https:// "
                          "address.")
        att = Attachment.objects.create(
            document=doc, kind="TENDER_QUOTE", external_url=link,
            file_name=(data.get("name") or "").strip()
            or f"{supplier} quote (link)", content_type="text/uri-list",
            uploaded_by=actor)
    else:
        att = Attachment.objects.create(
            document=doc, kind="TENDER_QUOTE", file=upload,
            file_name=upload.name, content_type=upload.content_type or "",
            size_bytes=upload.size, uploaded_by=actor)
    def _d(key):
        v = (data.get(key) or "").strip() if isinstance(
            data.get(key), str) else data.get(key)
        if not v:
            return None
        try:
            return date.fromisoformat(str(v))
        except ValueError:
            raise ValueError(f"{key.replace('_', ' ')} must be a date "
                             "(YYYY-MM-DD).")
    try:
        quote_date, valid_until = _d("quote_date"), _d("valid_until")
    except ValueError as e:
        att.delete()
        return None, str(e)
    q = TenderQuote.objects.create(
        tender=t, supplier=supplier,
        reference=(data.get("reference") or "").strip()[:60],
        quote_date=quote_date, valid_until=valid_until,
        currency=(data.get("currency") or "").upper()[:3],
        notes=data.get("notes") or "", attachment=att, created_by=actor)
    audit("tender", t.id, "TENDER_QUOTE_FILED", actor=actor,
          detail={"ref": doc.ref, "supplier": supplier,
                  "their_ref": q.reference, "link": bool(link)})
    return q, None


def remove_quote(t, quote_id, actor):
    q = t.quotes.filter(pk=quote_id).first()
    if q is None:
        return "That quote is not on this tender."
    used = q.working_rows.count()
    if used:
        return (f"{q.supplier}'s quote is cited by {used} working row"
                f"{'' if used == 1 else 's'} — take it off those lines "
                "first.")
    att = q.attachment
    q.delete()
    if att is not None:
        att.delete()
    audit("tender", t.id, "TENDER_QUOTE_REMOVED", actor=actor,
          detail={"ref": t.document.ref, "supplier": q.supplier})
    return None


def quote_payload(q):
    from .commercial import quote_brief
    lines = sorted({(w.item.item_code or "") + " " + w.item.description[:40]
                    for w in q.working_rows.select_related("item")})
    return {**quote_brief(q), "tender_ref": q.tender.document.ref,
            "quote_date": q.quote_date,
            "valid_until": q.valid_until, "currency": q.currency,
            "notes": q.notes, "file_name": q.attachment.file_name
            if q.attachment else "", "filed_by": q.created_by.full_name
            if q.created_by_id else "", "filed_at": q.created_at,
            "used_on": lines}
