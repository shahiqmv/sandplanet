"""Refile the stored PDFs whose "Authorised by" carries a title that is not
the signer's own.

    python manage.py refile_signer_titles
    python manage.py refile_signer_titles --commit --expect <digest> --actor admin

A sales quotation is filed as a PDF when it is authorised, and a trading or
rental tax invoice when it is issued; that file is what is served afterwards.
Until 2026-12-24 the title under the signer's name was the company signee's
("Managing Director") for anyone whose main role was not Sales or Rental
Manager, so the filed copies carry it under other people's names.

Without --commit nothing is written: each filed PDF is read, the document is
rendered again and the two texts are compared. A document is refiled only
when the one line that differs is the title under the signer; any other
difference (a figure, an address, a layout change since it was filed) is
listed and the document left alone. The run prints a digest of what it
would do; --commit refuses unless given that digest, so what is written is
what was read. The superseded copy is kept beside the new one, named in the
audit trail.
"""
import hashlib
import os
from collections import Counter

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError


def _lines(pdf):
    """Every line of text in a PDF, whitespace collapsed."""
    import pymupdf
    out = []
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        for page in doc:
            for ln in page.get_text().splitlines():
                ln = " ".join(ln.split())
                if ln:
                    out.append(ln)
    return out


def _targets():
    """(kind, entity, entity id, event, object, render) for every filed PDF
    that is served as filed."""
    from core import rental, trading
    from core.models import RentalInvoice, TradingInvoice, TradingQuotation
    from core.views_commercial import pdf_bytes
    for q in (TradingQuotation.objects.filter(status="AUTHORISED")
              .exclude(authorised_by=None).exclude(pdf="").exclude(pdf=None)
              .select_related("order", "authorised_by").order_by("id")):
        yield ("quotation", trading.ENTITY, q.order_id, "TQ_PDF_REFILED", q,
               q.authorised_by, lambda q=q: trading.quotation_pdf_bytes(q))
    for inv in (TradingInvoice.objects.filter(status__in=("ISSUED", "PAID"))
                .exclude(issued_by=None).exclude(pdf="").exclude(pdf=None)
                .select_related("order", "issued_by").order_by("id")):
        yield ("trading invoice", trading.ENTITY, inv.order_id or 0, "TSI_PDF_REFILED",
               inv, inv.issued_by,
               lambda inv=inv: pdf_bytes("pdf/trading_tax_invoice.html",
                                         trading.invoice_context(inv)))
    for inv in (RentalInvoice.objects.filter(status__in=("ISSUED", "PAID"))
                .exclude(issued_by=None).exclude(pdf="").exclude(pdf=None)
                .select_related("issued_by").order_by("id")):
        yield ("rental invoice", rental.ENTITY, inv.agreement_id, "RINV_PDF_REFILED",
               inv, inv.issued_by,
               lambda inv=inv: pdf_bytes("pdf/rental_tax_invoice.html",
                                         rental.invoice_context(inv)))


def _compare(old, new, legal):
    """("same" | "title" | "other", line filed, line now, other differences)."""
    a, b = Counter(_lines(old)), Counter(_lines(new))
    gone, came = list((a - b).elements()), list((b - a).elements())
    if not gone and not came:
        return "same", "", "", []
    if (len(gone) == 1 and len(came) == 1
            and (gone[0].endswith("· " + legal) or gone[0] == legal)
            and (came[0].endswith("· " + legal) or came[0] == legal)):
        return "title", gone[0], came[0], []
    return "other", "", "", [f"- {x}" for x in gone[:6]] + [f"+ {x}" for x in came[:6]]


class Command(BaseCommand):
    help = "Refile stored quotation and invoice PDFs with the signer's own title."

    def add_arguments(self, parser):
        parser.add_argument("--commit", action="store_true")
        parser.add_argument("--expect", default="",
                            help="The digest printed by the dry run.")
        parser.add_argument("--actor", default="",
                            help="Username recorded in the audit trail.")

    def handle(self, *args, **o):
        from core.audit import audit
        from core.models import User
        from core.pdf import company_info
        legal = " ".join(company_info()["legal_name"].split())
        actor = None
        if o["commit"]:
            actor = User.objects.filter(username=o["actor"]).first()
            if actor is None:
                raise CommandError("--commit needs --actor, a username on record.")

        plan, counts = [], Counter()
        for kind, entity, eid, event, obj, signer, render in _targets():
            try:
                old = obj.pdf.read()
                obj.pdf.close()
                new = render()
                verdict, was, now, other = _compare(old, new, legal)
            except Exception as e:  # noqa: BLE001
                counts["could not be read"] += 1
                self.stdout.write(f"  ! {kind} {obj.ref}: {type(e).__name__}: {e}")
                continue
            counts[verdict] += 1
            who = signer.full_name or signer.username
            if verdict == "same":
                self.stdout.write(f"  = {kind} {obj.ref}: as filed ({who})")
            elif verdict == "other":
                self.stdout.write(f"  ? {kind} {obj.ref}: differs in more than the "
                                  f"title, left alone ({who})")
                for ln in other:
                    self.stdout.write(f"        {ln[:110]}")
            else:
                self.stdout.write(f"  > {kind} {obj.ref}: {who}: \"{was}\" -> \"{now}\"")
                plan.append((kind, entity, eid, event, obj, old, new, was, now))

        digest = hashlib.sha256("\n".join(
            f"{k}|{obj.ref}|{was}|{now}|{hashlib.sha256(old).hexdigest()}"
            for k, _e, _i, _ev, obj, old, _n, was, now in plan).encode()).hexdigest()[:16]
        self.stdout.write(
            f"To refile: {len(plan)} | as filed: {counts['same']} | differs in more "
            f"than the title: {counts['other']} | could not be read: "
            f"{counts['could not be read']}")
        self.stdout.write(f"digest {digest}")
        if not o["commit"]:
            self.stdout.write("Dry run: nothing written.")
            return
        if o["expect"] != digest:
            raise CommandError("The digest is not the one given: what would be "
                               "written has changed since the dry run. Nothing written.")

        done = 0
        for kind, entity, eid, event, obj, old, new, was, now in plan:
            store, name = obj.pdf.storage, obj.pdf.name
            stem, ext = os.path.splitext(name)
            kept = store.save(f"{stem}.superseded-{hashlib.sha256(old).hexdigest()[:8]}{ext}",
                              ContentFile(old))
            # the same name: the remote store overwrites in place, the local
            # one picks a new name, which the record then takes
            saved = store.save(name, ContentFile(new))
            if saved != name:
                obj.pdf.name = saved
                obj.save(update_fields=["pdf"])
            with store.open(saved) as fh:
                if " ".join(now.split()) not in _lines(fh.read()):
                    raise CommandError(f"{obj.ref}: the refiled copy does not read "
                                       f"as rendered. Stopped; superseded copy at {kept}.")
            audit(entity, eid, event, actor=actor,
                  detail={"ref": obj.ref, "was": was, "now": now, "superseded": kept})
            done += 1
            self.stdout.write(f"  refiled {kind} {obj.ref}; superseded copy {kept}")
        self.stdout.write(self.style.SUCCESS(f"Refiled {done} document(s)."))
