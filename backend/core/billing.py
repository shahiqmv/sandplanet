"""Who a project is billed to (owner 2026-12-23).

A client is a site: the resort's owning company, its address and its TIN are
held on the site, and every project on the site is billed to it. That is
right until one job is done for two of the owner's companies. Furniture for
the host accommodation of two islands is made in one workshop, on one
island, under two letters of award — one from each island's company — and
each wants its own invoice. A second project on the other site would bill
the right company, but the work is not there: its requisitions cannot name
a project of another site and labour is costed where the men are, so that
project would show revenue with no cost and the first the cost of both.

The owner's answer (2026-12-23) was that only the billing is split: the job
stays ONE project with ONE claim, certified once, and the claim is billed
through two invoices, each addressed to its own company. So an invoice can
name the site whose client it is addressed to (`ManualInvoice.bill_to_site`);
left empty it is the project's.

A project can also name the site whose client it is billed to, for a job
that is one company's throughout but done on another's island. Left empty it
is its own site's, as it always was. The project stays where the work is —
its cost, requisitions and labour are its own site's — and only the
money owed moves: its claims and invoices print the other company, and the
receivable, the receipt, the statement, the GST return and the party in the
books follow.

Everything that asks "whose invoice is this" asks here.
"""
from django.db.models.functions import Coalesce


def client_site(project):
    """The site whose client this project is billed to."""
    return project.bill_to_site if project.bill_to_site_id else project.site


def client_site_id(project):
    return project.bill_to_site_id or project.site_id


def client_name(project):
    s = client_site(project)
    return (s.client_name or "").strip() or s.name


def invoice_client_site(mi):
    """The site whose client a manual invoice is addressed to: its own,
    else the project's."""
    return mi.bill_to_site if mi.bill_to_site_id else client_site(mi.project)


def invoice_client_site_id(mi):
    return mi.bill_to_site_id or client_site_id(mi.project)


def invoice_client_name(mi):
    s = invoice_client_site(mi)
    return (s.client_name or "").strip() or s.name


def receipt_client_name(receipt):
    """Whose money a receipt noted on a project is: the company on the
    invoice it settles, else the project's."""
    if receipt.manual_invoice_id:
        return invoice_client_name(receipt.manual_invoice)
    return client_name(receipt.project)


def billed_to(qs, site_id, via="project", invoice=None):
    """`qs` narrowed to what is billed to `site_id`'s client. `via` is the
    path from the row to its project ("" for projects themselves);
    `invoice` the path to the manual invoice a row may carry ("" when the
    rows ARE manual invoices), whose own choice comes first."""
    pre = f"{via}__" if via else ""
    parts = [f"{pre}bill_to_site_id", f"{pre}site_id"]
    if invoice is not None:
        parts.insert(0, f"{invoice}__bill_to_site_id" if invoice
                     else "bill_to_site_id")
    return qs.annotate(_client_site=Coalesce(*parts)) \
        .filter(_client_site=site_id)


def site_for_invoice(project, site_id):
    """Check a site chosen for an invoice of `project`. Returns (site or
    None, error): None when it is the project's own client, which is
    nothing to record."""
    from .models import Site
    if site_id in (None, "", "null"):
        return None, None
    site = Site.objects.filter(pk=site_id).first()
    if site is None:
        return None, "Choose the client the invoice is addressed to."
    if site.id == client_site_id(project):
        return None, None
    if not (site.client_name or "").strip():
        return None, (f"{site.code} has no client on record — enter the "
                      "client's name and address on that site first.")
    return site, None


def has_invoices(project):
    """Whether anything has been billed on the project: a claim with its
    invoice, or a manual invoice past draft. Once it has, who it is billed
    to is on paper the client holds and is not changed."""
    from .models import ClientReceipt, ManualInvoice, ProgressClaim
    return (ProgressClaim.objects.filter(project=project)
            .exclude(invoice_no="").exists()
            or ManualInvoice.objects.filter(project=project, is_void=False)
            .exclude(status="DRAFT").exists()
            or ClientReceipt.objects.filter(project=project).exists())


def options(project):
    """The other sites a project could be billed to: those with a client."""
    from .models import Site
    return [{"site_id": s.id, "site_code": s.code,
             "client": s.client_name.strip()}
            for s in (Site.objects.exclude(client_name="")
                      .exclude(pk=project.site_id)
                      .filter(is_head_office=False).order_by("code"))
            if s.client_name.strip()]


def invoice_options(project):
    """For an invoice of `project`: the client it goes to unless said
    otherwise, and the other clients it could be addressed to."""
    from .models import Site
    own = client_site(project)
    return {
        "default": {"site_id": own.id, "site_code": own.code,
                    "client": client_name(project)},
        "options": [{"site_id": s.id, "site_code": s.code,
                     "client": s.client_name.strip()}
                    for s in (Site.objects.exclude(client_name="")
                              .exclude(pk=own.id)
                              .filter(is_head_office=False).order_by("code"))
                    if s.client_name.strip()]}
