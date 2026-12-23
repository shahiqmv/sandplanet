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

So a project can name the site whose client it is billed to. Left empty it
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


def billed_to(qs, site_id, via="project"):
    """`qs` narrowed to what is billed to `site_id`'s client. `via` is the
    path from the row to its project."""
    pre = f"{via}__" if via else ""          # "" = a queryset of projects
    return (qs.annotate(_client_site=Coalesce(f"{pre}bill_to_site_id",
                                              f"{pre}site_id"))
            .filter(_client_site=site_id))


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
