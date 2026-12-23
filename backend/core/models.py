from decimal import Decimal

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils.timezone import localdate


class User(AbstractUser):
    """Custom user per design §2 `users`: one role per user, admin-managed."""

    class Role(models.TextChoices):
        SITE_ENGINEER = "SITE_ENGINEER", "Site Engineer"
        SITE_ADMIN = "SITE_ADMIN", "Site Admin / Storekeeper"
        PM = "PM", "Project Manager"
        HO_PURCHASING = "HO_PURCHASING", "HO Purchasing"
        DIRECTOR = "DIRECTOR", "Sr PM / Director, Projects"
        SIGNATORY = "SIGNATORY", "Signatory (Executive Director)"  # R4/M6
        FINANCE = "FINANCE", "Finance"  # verifies & disburses (R4)
        HO_HR = "HO_HR", "HO HR / Payroll"
        QS = "QS", "Quantity Surveyor"  # tenders, contracts, project financials
        ADMIN = "ADMIN", "Admin"
        # Office-only marketing role: sees ONLY the Company Profile module,
        # nothing operational or financial. Deliberately out of HO/site groups.
        MARKETING = "MARKETING", "Marketing"
        # Personal Assistant to the Director of Projects (owner 2026-08-01):
        # runs the meeting module (custodian), does onboarding data entry and
        # keeps the company profile current, and has READ visibility across
        # projects/commercials for coordination. A support role — NOT a
        # purchasing, finance, site-ops or user-admin operator.
        PA = "PA", "Personal Assistant — Director's Office"
        # Trading arm (TRADING_BUILD_BRIEF.md §5): a separate app surface at
        # /t/ on the same backend. Sales roles never see sites; site roles
        # never see trading. Finance, Signatory and Admin see both worlds.
        SALES = "SALES", "Sales — trading inquiries, quotes and orders"
        SALES_MANAGER = "SALES_MANAGER", "Sales Manager — authorises trading quotes and invoices"
        # Heavy-vehicle rental (MARINE_BUILD_BRIEF.md §4): the fleet, the
        # agreements, the daily register; the manager sets rates and issues.
        RENTAL = "RENTAL", "Rental — fleet, agreements and the daily register"
        RENTAL_MANAGER = "RENTAL_MANAGER", "Rental Manager — rates, agreements and invoices"

    # The trading app: who works in it, and who may read it from Finance.
    TRADING_ROLES = {"SALES", "SALES_MANAGER"}
    TRADING_READERS = TRADING_ROLES | {"FINANCE", "SIGNATORY", "ADMIN"}
    # The rental module: who runs the fleet, and who may read it.
    FLEET_ROLES = {"RENTAL", "RENTAL_MANAGER"}
    FLEET_READERS = FLEET_ROLES | {"FINANCE", "SIGNATORY", "ADMIN", "DIRECTOR"}

    # Roles with all-site read scope (spec §3 + R3; SIGNATORY at M6; QS sees
    # the whole project portfolio; PA reads across projects to support the PD)
    HO_ROLES = {"HO_PURCHASING", "DIRECTOR", "SIGNATORY", "FINANCE",
                "HO_HR", "QS", "ADMIN", "PA"}
    SINGLE_SITE_ROLES = {"SITE_ENGINEER", "SITE_ADMIN"}

    role = models.CharField(max_length=20, choices=Role.choices)
    full_name = models.TextField()
    # Set when an admin issues a temporary password by invite email; the user
    # must choose their own password before using the app.
    extra_roles = models.JSONField(default=list, blank=True)   # subset of EXTRA_ROLES
    # The executive committee: the only people who read the management
    # reports company-wide — named people, not a role, because Finance and QS
    # each have several users and only their heads sit on it (owner
    # 2026-11-07). A PM reads their own sites' reports without this.
    excom = models.BooleanField(default=False)
    # Where this account's password lives when it is not here: a user
    # mirrored over the bridge from the sister instance (core/peer_auth.py).
    home_instance = models.CharField(max_length=20, blank=True)
    must_change_password = models.BooleanField(default=False)
    # Mobile (E.164, e.g. +9607xxxxxx) for SMS/WhatsApp approval alerts, and an
    # opt-out if the in-app bell is enough for this user.
    phone = models.CharField(max_length=20, blank=True)
    notify_external = models.BooleanField(default=True)
    # A signatory's digital approval stamp (a stamp/seal image, not a handwritten
    # signature) — uploaded once and applied to letters they approve, e.g. the
    # onboarding Appointment Confirmation (owner 2026-08-04).
    stamp = models.FileField(upload_to="stamps/", null=True, blank=True)
    # The title printed under this user's signature on official letters —
    # e.g. "Managing Director" / "Director" for the two signatories (owner
    # 2026-08-09). Falls back to a role-derived title when blank.
    designation = models.CharField(max_length=80, blank=True)
    # The person behind the login. A User is an account; an Employee is the
    # man on the payroll — the same human held twice, with no thread between
    # them, so their name was typed separately in each and nothing noticed
    # when the two disagreed. One-to-one because two logins onto one employee
    # record is a duplicate account, which is the thing worth refusing
    # (owner 2026-08-30).
    employee = models.OneToOneField(
        "Employee", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="user_account")
    # A short PIN in front of a person's own pay. Site phones and tablets are
    # shared and shoulder-surfed, so opening your own record in front of the
    # crew should not put your wage on the screen (owner 2026-08-30).
    #
    # It is a privacy screen, NOT an authentication boundary: the session is
    # already signed in, so anyone holding the session could reach the API
    # directly. It stops the person standing behind you, which is the actual
    # threat on a site. Hashed with the same hasher as a password, because a
    # four-digit secret in a database column is still a secret people reuse.
    salary_pin = models.CharField(max_length=128, blank=True, default="")
    salary_pin_set_at = models.DateTimeField(null=True, blank=True)
    # employee FK added in M5 (employees module)

    REQUIRED_FIELDS = ["full_name", "role"]

    @property
    def is_ho(self) -> bool:
        return self.role in self.HO_ROLES

    # Access beyond the one primary role: a PM or a purchaser who also does
    # sales, or who also runs the fleet, holds those roles as extras (owner
    # 2026-09-26). Only the trading and fleet roles may be extras — the
    # project workflow keeps one role per user.
    # The accountant checks payment vouchers before they reach a signatory
    # (owner 2026-11-16): a Finance user with this added, not a role of its
    # own, so everything Finance does stays theirs. While any active user
    # holds it, a submitted voucher waits on the accountant; with nobody
    # holding it, submission goes straight to the signatory as before.
    ACCOUNTANT = "ACCOUNTANT"
    # QA/QC is likewise access added to a person's own role (owner
    # 2026-12-02): whoever holds it keeps the work-checklist library, sees
    # every site's checklists and verifies the signed sheets.
    QAQC = "QAQC"
    EXTRA_ROLES = TRADING_ROLES | FLEET_ROLES | {ACCOUNTANT, QAQC}

    @property
    def roles(self) -> set:
        return {self.role, *(self.extra_roles or [])}

    def has_role(self, role) -> bool:
        return role == self.role or role in (self.extra_roles or [])

    def has_any(self, roles) -> bool:
        return bool(self.roles & set(roles))

    @property
    def is_trading(self) -> bool:
        """Works in the trading app (Sales / Sales Manager)."""
        return self.has_any(self.TRADING_ROLES)

    def allocated_site_ids(self):
        """Open allocations only (to_date null)."""
        return list(
            self.site_allocations.filter(to_date__isnull=True).values_list(
                "site_id", flat=True
            )
        )


def default_working_days():
    return [6, 7, 1, 2, 3, 4]


class VoBilling(models.TextChoices):
    CLAIM = "CLAIM", "With the main claims"
    SEPARATE = "SEPARATE", "Claimed separately"


class Site(models.Model):
    """A site IS a project (spec §2). Opened at tender, closed at completion.

    A site used to begin life AWARDED, but the register now opens with the
    enquiry: a site is created to tender for it, and only the client's award
    moves it on (owner 2026-09-15). A site that never wins closes from
    TENDERING directly.
    """

    class Status(models.TextChoices):
        TENDERING = "TENDERING"
        AWARDED = "AWARDED"
        ACTIVE = "ACTIVE"
        ON_HOLD = "ON_HOLD"
        CLOSED = "CLOSED"

    # Valid lifecycle transitions (spec §2.2). CLOSED→ACTIVE = reopen, Admin only.
    TRANSITIONS = {
        Status.TENDERING: {Status.AWARDED, Status.CLOSED},
        Status.AWARDED: {Status.ACTIVE, Status.ON_HOLD},
        Status.ACTIVE: {Status.ON_HOLD, Status.CLOSED},
        Status.ON_HOLD: {Status.ACTIVE, Status.CLOSED},
        Status.CLOSED: {Status.ACTIVE},
    }

    code = models.CharField(max_length=6, unique=True)  # immutable after first doc
    name = models.TextField()
    is_head_office = models.BooleanField(default=False)  # MLE special record
    scope = models.TextField(blank=True)
    contract_value = models.DecimalField(  # sensitive: HO/Admin/assigned PM only
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    # No currency here. What a contract is priced in is agreed with the
    # client case by case and lives on the project's BOQ; a second copy on
    # the site could only ever drift from it, and did — the field sat on its
    # MVR default on every site, never shown in any screen, while every
    # contract was USD, and receivables read it (owner 2026-09-01).
    award_date = models.DateField(null=True, blank=True)
    start_date = models.DateField(null=True, blank=True)
    duration_days = models.IntegerField(null=True, blank=True)
    planned_completion = models.DateField(null=True, blank=True)
    actual_completion = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.TENDERING
    )
    client_name = models.TextField(blank=True)
    client_address = models.TextField(blank=True)
    client_tin = models.CharField(max_length=30, blank=True)  # client GST TIN
    client_contact = models.TextField(blank=True)
    client_designation = models.TextField(blank=True)
    client_phone = models.TextField(blank=True)
    client_email = models.TextField(blank=True)
    # How this client takes variations (owner 2026-11-22): in the main
    # progress claims, or each variation claimed and invoiced on its own.
    # Set once for the site so nobody chooses it VO by VO; a new variation
    # on any of the site's projects starts this way.
    vo_billing = models.CharField(max_length=8, choices=VoBilling.choices,
                                  default=VoBilling.CLAIM)
    consultant_name = models.TextField(blank=True)
    consultant_contact = models.TextField(blank=True)
    working_hours_from = models.TimeField(default="07:00")
    working_hours_to = models.TimeField(default="18:00")
    # ISO dow list; default Sat–Thu, Fri off (decision 5). JSON for SQLite compat.
    working_days = models.JSONField(default=default_working_days)
    # Gate-terminal thresholds (owner 2026-08-25): OT counts from this time —
    # blank means from the official finish; a punch-in later than start +
    # grace is flagged late. Both per site, since head office keeps different
    # hours from the islands.
    ot_counts_from = models.TimeField(null=True, blank=True)
    late_after_min = models.PositiveSmallIntegerField(default=15)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.code} — {self.name}"

    def current_pms(self):
        """Every PM currently assigned to the site. A busy site can carry more
        than one co-PM — they share full PM authority (approvals + alerts). The
        earliest-assigned is treated as the primary (first in the list)."""
        return [
            r.pm_user for r in
            self.pm_history.filter(to_date__isnull=True)
            .order_by("from_date", "id").select_related("pm_user")
        ]

    def current_pm(self):
        """The primary current PM (for display / single-PM callers)."""
        pms = self.current_pms()
        return pms[0] if pms else None

    def is_current_pm(self, user):
        """True if `user` is one of the site's current PMs (co-PMs included)."""
        if user is None or getattr(user, "id", None) is None:
            return False
        return self.pm_history.filter(
            to_date__isnull=True, pm_user=user).exists()


class SitePmHistory(models.Model):
    """Who is/was project PM; latest open row = current (design §2)."""

    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="pm_history")
    pm_user = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="pm_site_history"
    )
    from_date = models.DateField()
    to_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "site PM history"


class UserSiteAllocation(models.Model):
    """SITE_* users: exactly one open row; PM: one or more (design §2)."""

    user = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="site_allocations"
    )
    site = models.ForeignKey(
        Site, on_delete=models.PROTECT, related_name="user_allocations"
    )
    from_date = models.DateField()
    to_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "site", "from_date"], name="uniq_allocation"
            )
        ]


class Holiday(models.Model):
    site = models.ForeignKey(  # NULL = company-wide
        Site, on_delete=models.PROTECT, null=True, blank=True, related_name="holidays"
    )
    day = models.DateField()
    name = models.TextField(blank=True)


class ManpowerCategory(models.Model):
    """Two company-wide lists (decision 4): DPR (fine) and TWS (coarse)."""

    LIST_TYPES = [("DPR", "DPR"), ("TWS", "TWS")]
    GROUPS = [("STAFF", "Staff"), ("LABOUR", "Trades/Labour")]

    list_type = models.CharField(max_length=3, choices=LIST_TYPES)
    grp = models.CharField(max_length=10, choices=GROUPS)
    name = models.TextField()
    sort_order = models.IntegerField()
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "manpower categories"
        constraints = [
            models.UniqueConstraint(
                fields=["list_type", "name"], name="uniq_category_per_list"
            )
        ]
        ordering = ["list_type", "grp", "sort_order"]


class CompanyParameter(models.Model):
    """OT multiplier, hourly-rate divisor, etc. (spec §6A.3)."""

    key = models.CharField(max_length=60, primary_key=True)
    value = models.JSONField()
    description = models.TextField(blank=True)


class AuditLog(models.Model):
    """Append-only (spec §7.2 / NFR). Never updated or deleted in app code;
    on Postgres the app DB role additionally gets no UPDATE/DELETE grant."""

    entity = models.CharField(max_length=30)
    entity_id = models.BigIntegerField()
    event = models.CharField(max_length=40)
    from_state = models.TextField(blank=True)
    to_state = models.TextField(blank=True)
    actor = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True)
    detail = models.JSONField(null=True, blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-at"]


class LoginEvent(models.Model):
    """Sign-in activity for the admin security view — every successful and
    failed sign-in and every sign-out, with the IP + device it came from
    (owner 2026-08-06). Append-only; never holds a password."""

    class Kind(models.TextChoices):
        LOGIN = "LOGIN", "Signed in"
        FAILED = "FAILED", "Failed sign-in"
        LOGOUT = "LOGOUT", "Signed out"

    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                             blank=True, related_name="+")
    username = models.CharField(max_length=150, blank=True)   # as typed
    kind = models.CharField(max_length=10, choices=Kind.choices,
                            default=Kind.LOGIN)
    source = models.CharField(max_length=10, default="WEB")   # WEB / MOBILE
    ip_address = models.CharField(max_length=45, blank=True)
    user_agent = models.CharField(max_length=300, blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-at"]
        indexes = [models.Index(fields=["-at"]),
                   models.Index(fields=["user", "-at"])]


class Notification(models.Model):
    """An alert that a user needs to approve or attend to something. Created on
    the workflow transitions that block a specific person/role; surfaced in-app
    (the bell) and, when the user has a phone + external delivery is
    configured, pushed by SMS/WhatsApp."""

    recipient = models.ForeignKey(User, on_delete=models.CASCADE,
                                  related_name="notifications")
    title = models.CharField(max_length=140)
    body = models.CharField(max_length=300, blank=True)
    doc_ref = models.CharField(max_length=20, blank=True)
    # 3 was sized for PR/LM/PO/GRN. IM30 is four, and a counter row could
    # not even be created for it — the form was unreachable (owner
    # 2026-08-20).
    doc_type = models.CharField(max_length=12, blank=True)
    # the document status this alert was raised for — dedupes re-fires
    doc_status = models.CharField(max_length=30, blank=True)
    category = models.CharField(max_length=20, default="approval")
    read_at = models.DateTimeField(null=True, blank=True)
    external_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["recipient", "read_at"])]


# ===== Documents (design §2, spec §4/§5/§7) =====


class DocCounter(models.Model):
    """Gap-free numbering: row-locked (SELECT FOR UPDATE) at ref issue."""

    doc_type = models.CharField(max_length=12)
    site = models.ForeignKey(  # NULL for global PR/LM
        Site, on_delete=models.PROTECT, null=True, blank=True
    )
    last_no = models.IntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["doc_type", "site"], name="uniq_counter")
        ]


class Document(models.Model):
    class Type(models.TextChoices):
        DPR = "DPR"
        TWS = "TWS"
        IR = "IR"
        MAR = "MAR"
        SD = "SD"    # shop drawing submittal (same workflow as MAR)
        MS = "MS"    # method statement submittal (same workflow as MAR)
        MR = "MR"
        GRN = "GRN"
        PR = "PR"
        LM = "LM"
        PO = "PO"  # purchase order (R2)
        DMA = "DMA"  # daily manpower allocation (R5, internal)
        PYR = "PYR"  # payment request (§5.9, M6)
        PV = "PV"    # payment voucher — batch authorisation (M6d)
        PMR = "PMR"  # project material requisition — imports (§5.10, P1B)
        IPR = "IPR"  # international purchase requisition — the order (§5.10)
        IRN = "IRN"  # import receipt note — count at the HO store (§5.10.8)
        SIN = "SIN"  # store issue note — issue stock to a site (§6D.3, P1B-f)
        SCA = "SCA"  # subcontract agreement (subcontractor module)
        SVC = "SVC"  # subcontract valuation certificate (subcontractor module)
        OBR = "OBR"  # onboarding request — expat recruitment/mobilisation
        PSC = "PSC"  # procurement schedule — per-project planning layer
        MTN = "MTN"  # material transfer note — stock/tools moving site to site
        INC = "INC"  # safety incident / near miss (HSE, 2026-08-29)
        TBT = "TBT"  # toolbox talk — briefing + who attended (HSE)
        PTW = "PTW"  # permit to work — hot work, confined space, height (HSE)
        RAS = "RAS"  # risk assessment — hazards and controls (HSE)
        HSI = "HSI"  # safety inspection — walk round + findings (HSE)
        ITP = "ITP"  # inspection & test plan — hold/witness points (QA/QC)
        NCR = "NCR"  # non-conformance report (QA/QC)
        # Contract & time (2026-08-29). One register, per-kind numbering so a
        # reference reads for itself: RFI-SFR-012, not COR-SFR-012.
        RFI = "RFI"  # request for information
        LTR = "LTR"  # letter / general correspondence
        INS = "INS"  # instruction received
        NTC = "NTC"  # contractual notice
        DLY = "DLY"  # delay event
        EOT = "EOT"  # extension of time application
        TR = "TR"    # material / site test request (QA/QC, 2026-08-29)
        TDR = "TDR"  # tender / offer to a client, pre-award (owner 2026-09-08)
        # Civil submittals — the MAR/SD/MS family, same approval chain
        # (owner 2026-08-30).
        MXD = "MXD"  # concrete mix design
        BBS = "BBS"  # bar bending schedule
        TWD = "TWD"  # temporary works design (formwork, falsework, shoring)
        MOC = "MOC"  # sample / mock-up approval — the agreed benchmark
        ABD = "ABD"  # as-built (record) drawing — reviewed like an SD
        GS = "GS"    # general submittal — any other document for the client
        QC = "QC"    # work checklist — the foreman's signed procedure sheet

    # Per-type state machines (spec §7.1). Void is a flag, not a state.
    TRANSITIONS = {
        # Onboarding case: PM/HR raise → PD (Director) approves → HR processes
        # the visa/permit stages (tracked on the OnboardingCase.stage) → the
        # case completes into a DIRECT employee.
        "OBR": {
            "DRAFT": {"SUBMITTED", "CANCELLED"},
            "SUBMITTED": {"APPROVED", "RETURNED", "REJECTED"},
            "RETURNED": {"SUBMITTED", "CANCELLED"},
            # The Director can also pull an approved / clean in-progress case
            # back to RETURNED for detail edits (owner 2026-08-06).
            "APPROVED": {"IN_PROGRESS", "CANCELLED", "RETURNED"},
            "IN_PROGRESS": {"COMPLETED", "CANCELLED", "RETURNED"},
            "COMPLETED": set(),
            "REJECTED": set(),
            "CANCELLED": set(),
        },
        # Procurement schedule sign-off cycle: PM drafts, Purchasing confirms,
        # the Director (PD) signs off the baseline. A signed schedule reopens to
        # DRAFT for a change batch (already-signed lines stay operational).
        "PSC": {
            "DRAFT": {"SUBMITTED", "CANCELLED"},
            "SUBMITTED": {"CONFIRMED", "DRAFT"},     # Purchasing confirms / returns
            "CONFIRMED": {"SIGNED_OFF", "DRAFT"},    # PD signs off / returns
            "SIGNED_OFF": {"DRAFT", "CANCELLED"},    # reopen for a change batch
            "CANCELLED": set(),
        },
        "DPR": {"DRAFT": {"ISSUED"}, "ISSUED": {"VERIFIED"}},
        "TWS": {"DRAFT": {"ISSUED"}, "ISSUED": {"ACKNOWLEDGED"}},
        "IR": {
            "DRAFT": {"SUBMITTED"},
            "SUBMITTED": {"PM_APPROVED", "DRAFT"},  # DRAFT = returned
            "PM_APPROVED": {"ISSUED"},
            # Client result (recorded in-app by the site team, decision 1)
            "ISSUED": {"APPROVED", "APPROVED_WITH_COMMENTS", "REJECTED"},
            # Part C closure for Approved-with-Comments (spec §5.3)
            "APPROVED_WITH_COMMENTS": {"CLOSED_BY_PM"},
            "CLOSED_BY_PM": {"CLOSED"},
            # REJECTED is terminal: resubmit = NEW IR quoting previous (§4.2)
        },
        "MAR": {
            "DRAFT": {"SUBMITTED"},
            "SUBMITTED": {"PM_APPROVED", "DRAFT"},
            "PM_APPROVED": {"ISSUED"},
            "ISSUED": {"APPROVED", "APPROVED_WITH_COMMENTS",
                       "REVISE_RESUBMIT", "REJECTED"},
            # REVISE_RESUBMIT → new revision, same number, restart at DRAFT
        },
        # Shop Drawing + Method Statement submittals — identical workflow to MAR.
        "SD": {
            "DRAFT": {"SUBMITTED"},
            "SUBMITTED": {"PM_APPROVED", "DRAFT"},
            "PM_APPROVED": {"ISSUED"},
            "ISSUED": {"APPROVED", "APPROVED_WITH_COMMENTS",
                       "REVISE_RESUBMIT", "REJECTED"},
        },
        "MS": {
            "DRAFT": {"SUBMITTED"},
            "SUBMITTED": {"PM_APPROVED", "DRAFT"},
            "PM_APPROVED": {"ISSUED"},
            "ISSUED": {"APPROVED", "APPROVED_WITH_COMMENTS",
                       "REVISE_RESUBMIT", "REJECTED"},
        },
        # Civil submittals ride the same chain: the site prepares, the PM
        # approves, it is issued to the consultant, and the consultant's
        # result comes back on it.
        "MXD": {
            "DRAFT": {"SUBMITTED"},
            "SUBMITTED": {"PM_APPROVED", "DRAFT"},
            "PM_APPROVED": {"ISSUED"},
            "ISSUED": {"APPROVED", "APPROVED_WITH_COMMENTS",
                       "REVISE_RESUBMIT", "REJECTED"},
        },
        "BBS": {
            "DRAFT": {"SUBMITTED"},
            "SUBMITTED": {"PM_APPROVED", "DRAFT"},
            "PM_APPROVED": {"ISSUED"},
            "ISSUED": {"APPROVED", "APPROVED_WITH_COMMENTS",
                       "REVISE_RESUBMIT", "REJECTED"},
        },
        "TWD": {
            "DRAFT": {"SUBMITTED"},
            "SUBMITTED": {"PM_APPROVED", "DRAFT"},
            "PM_APPROVED": {"ISSUED"},
            "ISSUED": {"APPROVED", "APPROVED_WITH_COMMENTS",
                       "REVISE_RESUBMIT", "REJECTED"},
        },
        "MOC": {
            "DRAFT": {"SUBMITTED"},
            "SUBMITTED": {"PM_APPROVED", "DRAFT"},
            "PM_APPROVED": {"ISSUED"},
            "ISSUED": {"APPROVED", "APPROVED_WITH_COMMENTS",
                       "REVISE_RESUBMIT", "REJECTED"},
        },
        "ABD": {
            "DRAFT": {"SUBMITTED"},
            "SUBMITTED": {"PM_APPROVED", "DRAFT"},
            "PM_APPROVED": {"ISSUED"},
            "ISSUED": {"APPROVED", "APPROVED_WITH_COMMENTS",
                       "REVISE_RESUBMIT", "REJECTED"},
        },
        "GS": {
            "DRAFT": {"SUBMITTED"},
            "SUBMITTED": {"PM_APPROVED", "DRAFT"},
            "PM_APPROVED": {"ISSUED"},
            "ISSUED": {"APPROVED", "APPROVED_WITH_COMMENTS",
                       "REVISE_RESUBMIT", "REJECTED"},
        },
        "MR": {
            "DRAFT": {"SUBMITTED"},
            "SUBMITTED": {"PM_APPROVED", "DRAFT"},  # DRAFT = returned
            "PM_APPROVED": {"SENT_TO_HO"},
            # PARTIALLY_ORDERED: a PR covered some items, the rest still need
            # one — the MR stays open for further PRs (owner 2026-07-15).
            "SENT_TO_HO": {"PR_RAISED", "PARTIALLY_ORDERED", "LOADING_PLANNED"},
            "PARTIALLY_ORDERED": {"PARTIALLY_ORDERED", "PR_RAISED",
                                  "LOADING_PLANNED"},
            # PR_RAISED → PARTIALLY_ORDERED: a returned PR handed items back
            # after the MR was already marked fully raised (owner 2026-09-15).
            "PR_RAISED": {"LOADING_PLANNED", "PARTIALLY_ORDERED"},
            "LOADING_PLANNED": {"PARTIALLY_LOADED", "LOADED"},
            "PARTIALLY_LOADED": {"PARTIALLY_LOADED", "LOADED", "CLOSED"},
            "LOADED": {"CLOSED"},
        },
        "PR": {
            # Director approves (award) -> credit POs are drafted and go to the
            # Signatory on their own (see "PO" below); only the CASH side goes
            # to Finance on a payment voucher, where the Signatory's approval
            # authorises it. A fully-credit PR never reaches AUTHORISED — it
            # settles as its POs are issued (owner 2026-08-22).
            "DRAFT": {"SUBMITTED", "CANCELLED"},
            "SUBMITTED": {"APPROVED", "DRAFT", "REJECTED", "CANCELLED"},
            "APPROVED": {"AUTHORISED", "PAYMENT_PROCESSING", "PAID_PO_ISSUED",
                         "DRAFT", "REJECTED"},
            "AUTHORISED": {"PAYMENT_PROCESSING", "PAID_PO_ISSUED", "DRAFT"},
            "PAYMENT_PROCESSING": {"PAID_PO_ISSUED"},
            "PAID_PO_ISSUED": {"CLOSED"},
        },
        # Safety incident. Everything that happened gets REPORTED; what it
        # means is worked out in INVESTIGATING; what changes because of it is
        # a corrective action. An incident cannot close while an action is
        # still open — that guard is in hse.py, not here.
        # A toolbox talk is a record of something that already happened —
        # it is delivered, not approved (owner 2026-08-29: the module is for
        # record purposes; the HSE officer runs the process).
        "TBT": {"RECORDED": {"CANCELLED"}},
        # A permit is live for a window and must be handed back. EXPIRED is
        # not a state anyone sets — it is what an open permit past its end
        # time IS, and the register surfaces it (owner 2026-08-29).
        "PTW": {
            "ISSUED": {"CLOSED", "CANCELLED"},
        },
        "RAS": {"RECORDED": {"SUPERSEDED", "CANCELLED"}},
        "HSI": {"RECORDED": {"CANCELLED"}},
        "ITP": {"RECORDED": {"SUPERSEDED", "CANCELLED"}},
        # A work checklist is printed, signed by hand on site, and the signed
        # sheet uploaded; QA/QC then verifies it. A sheet with a failed check
        # ends FAILED — it is a record, and never handover evidence. A sheet
        # sent back by the verifier returns to PRINTED for a better copy;
        # editing a printed one returns it to DRAFT, because the paper no
        # longer matches (work_checklists.py holds the guards).
        "QC": {
            "DRAFT": {"PRINTED", "CANCELLED"},
            "PRINTED": {"DRAFT", "SIGNED", "CANCELLED"},
            "SIGNED": {"VERIFIED", "FAILED", "PRINTED"},
        },
        # A test is requested, the sample is taken, and results come back —
        # often in stages. Concrete cubes are the reason PARTIAL exists: the
        # 7-day result lands three weeks before the 28-day one, and a request
        # sitting at PARTIAL with a sample older than its final age is the
        # exception the register watches for.
        "TR": {
            "REQUESTED": {"SAMPLED", "CANCELLED"},
            "SAMPLED": {"PARTIAL", "PASSED", "FAILED", "CANCELLED"},
            "PARTIAL": {"PASSED", "FAILED"},
        },
        # Correspondence is OPEN while a reply is owed, CLOSED once it lands
        # or once it never needed one.
        "RFI": {"OPEN": {"ANSWERED", "CLOSED", "CANCELLED"},
                "ANSWERED": {"CLOSED"}},
        "LTR": {"OPEN": {"ANSWERED", "CLOSED", "CANCELLED"},
                "ANSWERED": {"CLOSED"}},
        "INS": {"OPEN": {"ANSWERED", "CLOSED", "CANCELLED"},
                "ANSWERED": {"CLOSED"}},
        "NTC": {"OPEN": {"ANSWERED", "CLOSED", "CANCELLED"},
                "ANSWERED": {"CLOSED"}},
        "DLY": {"OPEN": {"CLOSED", "CANCELLED"}},
        "EOT": {
            "DRAFT": {"SUBMITTED", "CANCELLED"},
            "SUBMITTED": {"AWARDED", "PARTIALLY_AWARDED", "REJECTED",
                          "DRAFT"},
        },
        # A non-conformance is open until somebody decides what happens to
        # the work (the disposition) AND the work is done and verified. The
        # guards for both live in quality.py, not here.
        "NCR": {
            "OPEN": {"IN_PROGRESS", "CLOSED", "CANCELLED"},
            "IN_PROGRESS": {"CLOSED", "OPEN"},
        },
        "INC": {
            "REPORTED": {"INVESTIGATING", "CLOSED", "CANCELLED"},
            "INVESTIGATING": {"ACTIONS_OPEN", "CLOSED", "REPORTED"},
            "ACTIONS_OPEN": {"CLOSED"},
        },
        "LM": {
            "DRAFT": {"LOADING", "DEPARTED"},
            "LOADING": {"DEPARTED"},
            # DEPARTED shown as In Transit; final states set by the site's GRN
            "DEPARTED": {"RECEIVED", "RECEIVED_WITH_SHORTAGE"},
        },
        "GRN": {
            "DRAFT": {"COUNTED"},
            "COUNTED": {"COMPLETE", "SHORTAGE_REPORTED"},
        },
        # A tender is priced, revised and only then issued. Revisions live
        # inside DRAFT — the register's whole point is that an ISSUED revision
        # is a submission and an unissued one is internal working (owner
        # 2026-09-08). The outcome is a state, not a note: a tender ends
        # AWARDED, LOST or WITHDRAWN and nothing else.
        # A price does not leave the building on the QS's say-so: the
        # Director reviews it, then a signatory clears it, and only then may
        # it go to the client. A further revision walks the same road — the
        # gate is on the PRICE, so a new one is a new decision (owner
        # 2026-09-09).
        #
        # PD_REVIEW and SIGNATORY_REVIEW name who is holding it, so the
        # queues read straight off the status. ISSUED means the client has
        # it; anything after that is their answer.
        "TDR": {
            "DRAFT": {"PD_REVIEW", "WITHDRAWN", "CANCELLED", "REPLACED",
                      "TRANSFERRED"},
            "PD_REVIEW": {"SIGNATORY_REVIEW", "DRAFT", "WITHDRAWN",
                          "TRANSFERRED"},
            "SIGNATORY_REVIEW": {"CLEARED", "DRAFT", "PD_REVIEW",
                                 "WITHDRAWN", "TRANSFERRED"},
            # Cleared but not yet sent — the QS still has to issue it.
            "CLEARED": {"ISSUED", "DRAFT", "WITHDRAWN", "TRANSFERRED"},
            # Back to DRAFT to price a further revision; what was issued
            # stays issued on the record either way.
            "ISSUED": {"AWARDED", "LOST", "WITHDRAWN", "DRAFT", "REPLACED",
                       "TRANSFERRED"},
            "AWARDED": {"CLOSED"},
            "LOST": {"CLOSED"},
            "WITHDRAWN": {"CLOSED"},
            # Split into separate offers at the client's request: this one
            # stands as the record of what was first sent (owner 2026-12-11).
            "REPLACED": {"CLOSED"},
            # Moved to the sister company on a signatory's decision: it is
            # offered from there now, and this one stands as the record of
            # the work done and of anything issued here (owner 2026-12-15).
            "TRANSFERRED": {"CLOSED"},
        },
        "PO": {  # generated per awarded credit supplier on PR approval (R2)
            # A purchase order is a commitment, not a payment, so it does not
            # travel through Finance's payment voucher to get signed: the
            # Director awards the PR, which sends the order for signature, and
            # the Signatory's approval issues it. Finance sees it afterwards,
            # as a payable to settle (owner 2026-08-22, 2026-09-06). A local
            # order rests in DRAFT only when it has been handed back.
            # DRAFT→ISSUED is still open for an IMPORT order's PO, whose
            # commitment was authorised on the IPR; a local credit order goes
            # DRAFT→SUBMITTED→ISSUED and the handlers enforce which is which.
            "DRAFT": {"SUBMITTED", "ISSUED", "CANCELLED"},
            "SUBMITTED": {"ISSUED", "DRAFT", "REJECTED"},
            # An issued order often has to change — the supplier is short, an
            # item is unavailable (owner 2026-08-13). Purchasing proposes a new
            # revision and the Director approves EVERY amendment; approve and
            # reject both land back on ISSUED, and which revision is current is
            # what differs. The supplier is never changed by an amendment —
            # that is a different award and belongs on its own PO.
            "ISSUED": {"CLOSED", "AMENDMENT_PENDING"},
            "AMENDMENT_PENDING": {"ISSUED"},
            # Closing is one click next to the others and there was no way
            # back: PO-036 was closed by accident mid-amendment (owner
            # 2026-08-23). An admin can re-open; the handler holds that rule.
            "CLOSED": {"ISSUED"},
        },
        # Subcontract Agreement (subcontractor module): the site raises it,
        # the PM approves, the Director activates. Approved = SVCs may value
        # against it. DRAFT = returned; CANCELLED/REJECTED terminal.
        "SCA": {
            "DRAFT": {"SUBMITTED", "CANCELLED"},
            "SUBMITTED": {"PM_APPROVED", "DRAFT", "REJECTED"},
            "PM_APPROVED": {"APPROVED", "DRAFT", "REJECTED"},
            "APPROVED": {"CLOSED"},
        },
        # Subcontract Valuation Certificate: the site submits work-to-date, the
        # PM verifies the quantities, the Director approves, a Signatory
        # authorises (commits the cost); Finance then settles it on a voucher.
        "SVC": {
            "DRAFT": {"SUBMITTED", "CANCELLED"},
            "SUBMITTED": {"PM_VERIFIED", "DRAFT", "REJECTED"},
            "PM_VERIFIED": {"DIRECTOR_APPROVED", "DRAFT", "REJECTED"},
            "DIRECTOR_APPROVED": {"AUTHORISED", "DRAFT"},
            "AUTHORISED": {"PAID"},
        },
        # Morning allocation off the previous day's TWSs; internal only (R5)
        "DMA": {"DRAFT": {"ISSUED"}},
        # Payment Request (§5.9, §7.1). Commitment posts at AUTHORISED;
        # any approver may Return to DRAFT (§7.5a); Finance may Withdraw
        # authorisation back to DRAFT (§7.5b). CANCELLED/REJECTED terminal.
        "PYR": {
            "DRAFT": {"SUBMITTED", "CANCELLED"},
            # SUBMITTED→DIRECTOR_APPROVED is the central path (no site PM):
            # HO Purchasing/HR Director-approve directly; a Finance-initiated
            # PYR is cleared to voucher at this status without a Director step.
            "SUBMITTED": {"PM_APPROVED", "DIRECTOR_APPROVED", "DRAFT",
                          "REJECTED"},
            "PM_APPROVED": {"DIRECTOR_APPROVED", "DRAFT", "REJECTED"},
            "DIRECTOR_APPROVED": {"AUTHORISED", "DRAFT", "REJECTED"},
            "AUTHORISED": {"PAID", "DRAFT"},  # DRAFT = withdrawal (§7.5b)
            "PAID": {"CLOSED"},
        },
        # Payment Voucher (M6d): Finance batches Director-approved PR/PYR;
        # a signatory approves the voucher (or queries lines). Approval is
        # the commitment point — replaces the per-document authorise step.
        "PV": {
            "DRAFT": {"SUBMITTED", "CANCELLED"},
            "SUBMITTED": {"APPROVED", "DRAFT"},  # DRAFT = returned to Finance
        },
        # Project Material Requisition — the import demand raised at project
        # level, tracked end to end (§5.10.3). Early steps (Site→PM→HO→Director)
        # are manual; the later ladder (Sourcing→Ordered→Received→Closed) is
        # driven by the IPR/IRN/SIN lifecycle in later slices. DRAFT = returned.
        "PMR": {
            "DRAFT": {"SUBMITTED", "CANCELLED"},
            "SUBMITTED": {"PM_APPROVED", "DRAFT", "CANCELLED"},
            "PM_APPROVED": {"HO_REVIEWED", "DRAFT"},
            "HO_REVIEWED": {"SIZED_RELEASED", "DRAFT"},
            "SIZED_RELEASED": {"SOURCING", "DRAFT"},
            "SOURCING": {"ORDERED"},
            "ORDERED": {"RECEIVED"},
            "RECEIVED": {"CLOSED"},
        },
        # International Purchase Requisition — the overseas order (§5.10.4).
        # HO raises it, the Director awards (APPROVED), a signatory authorises
        # it on a Payment Voucher (AUTHORISED = commitment, §6C.2 / D1). The
        # shipment→clearance→receipt lifecycle lands in later slices (-d/-e).
        "IPR": {
            "DRAFT": {"SUBMITTED", "CANCELLED"},
            "SUBMITTED": {"APPROVED", "DRAFT", "CANCELLED"},
            "APPROVED": {"AUTHORISED", "DRAFT"},
            "AUTHORISED": {"CLOSED", "DRAFT"},  # DRAFT = authorisation withdrawn
        },
        # Import Receipt Note — count at the HO store, creates stock lots at
        # landed cost (§5.10.8). Draft while counting; Received posts the lots.
        "IRN": {
            "DRAFT": {"RECEIVED", "CANCELLED"},
        },
        # Store Issue Note — issue store stock to a site (§6D.3, P1B-f). Draft
        # while picking lots; Issued moves stock on-hand → in transit; Received
        # when the site's GRN counts it in (posts INCURRED at landed cost).
        "SIN": {
            "DRAFT": {"ISSUED", "CANCELLED"},
            "ISSUED": {"RECEIVED"},
        },
    }

    doc_type = models.CharField(max_length=3, choices=Type.choices)
    ref = models.CharField(max_length=20, unique=True)  # DPR-SJR-001 / PR-014
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="documents")
    project = models.ForeignKey(  # DPR/TWS/IR/MAR are project-wise (R4)
        "Project", on_delete=models.PROTECT, null=True, blank=True,
        related_name="documents",
    )
    # A cost the site genuinely shares between its projects — site transport,
    # the site office, common freight. It is DECLARED, never inferred: without
    # this flag a null project is merely unknown, and the apportionment that
    # spreads shared cost over the projects would be spreading ignorance
    # (owner 2026-08-29). Set on MR and PYR when the raiser picks "common
    # cost"; apportionment itself happens at reporting time, so the basis can
    # be changed and re-run without touching the ledger.
    shared_cost = models.BooleanField(default=False)
    doc_date = models.DateField()  # the form's principal date
    status = models.CharField(max_length=30, default="DRAFT")
    current_revision = models.ForeignKey(
        "DocumentRevision", on_delete=models.PROTECT, null=True, blank=True,
        related_name="+",
    )
    previous_ir = models.ForeignKey(  # IR resubmission chain (spec §4.2)
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    is_void = models.BooleanField(default=False)
    void_reason = models.TextField(blank=True)
    voided_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    voided_at = models.DateTimeField(null=True, blank=True)
    # Reversing an AUTHORISED payment voucher takes two hands: Finance raises
    # the void request (this is set), a signatory then authorises it (owner
    # 2026-07-16). Null = no pending request.
    void_requested_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_by = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="documents_created"
    )
    supplier = models.ForeignKey(  # POs only (R2)
        "Supplier", on_delete=models.PROTECT, null=True, blank=True,
        related_name="purchase_orders",
    )
    # PVs only: the company bank account the voucher is paid from (owner
    # 2026-07-24). Null on older vouchers until Finance sets it.
    debit_account = models.ForeignKey(
        "CompanyBankAccount", on_delete=models.PROTECT, null=True, blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["doc_type", "site", "doc_date"])]

    def __str__(self):
        return self.ref


class DocumentRevision(models.Model):
    """Immutable snapshot once issued_at is set (spec §7.2)."""

    document = models.ForeignKey(
        Document, on_delete=models.PROTECT, related_name="revisions"
    )
    rev_label = models.CharField(max_length=4, default="R0")
    payload = models.JSONField()  # full form contents (design payload-vs-columns rule)
    is_current = models.BooleanField(default=True)
    issued_at = models.DateTimeField(null=True, blank=True)  # set at issue → locks it
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["document", "rev_label"], name="uniq_revision_label"
            )
        ]


class Approval(models.Model):
    """Every workflow action, immutable (spec §7.2)."""

    document = models.ForeignKey(
        Document, on_delete=models.PROTECT, related_name="approvals"
    )
    revision = models.ForeignKey(
        DocumentRevision, on_delete=models.PROTECT, null=True, blank=True,
        related_name="approvals",
    )
    action = models.CharField(max_length=30)  # SUBMIT/APPROVE/RETURN/ISSUE/VERIFY/...
    result = models.CharField(max_length=40, blank=True)  # client results
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    actor_role = models.CharField(max_length=20)
    comment = models.TextField(blank=True)
    acted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["acted_at"]


def attachment_path(instance, filename):
    ref = instance.document.ref if instance.document else "misc"
    if instance.kind == "GENERATED_PDF":  # design §4: pdf/{ref}/{rev}-{milestone}.pdf
        return f"pdf/{ref}/{filename}"
    return f"attachments/{ref}/{filename}"


class Attachment(models.Model):
    KINDS = [
        ("PHOTO", "Photo"), ("ENCLOSURE", "Enclosure"), ("QUOTATION", "Quotation"),
        ("EVIDENCE", "Evidence"), ("GENERATED_PDF", "Generated PDF"),
        ("PAYMENT_SLIP", "Payment slip / voucher"),
        # An inspection request or a submittal as it came back from the
        # client: the printed form, signed by their inspector or consultant
        # (owner 2026-12-21). Kept beside the document; never merged into
        # the PDF Planet makes, which is ours.
        ("SIGNED_COPY", "Signed copy — as returned by the client"),
        # Onboarding case documents (checklist + processing evidence)
        ("PASSPORT_COPY", "Passport copy"), ("PASSPORT_PHOTO", "Passport photo"),
        ("PASSPORT_OBS", "Passport observation page"), ("CV", "CV"),
        # Tender documents (owner 2026-09-09). The client's own bill is the
        # one that matters most: where we submit on their form, that file IS
        # the submission, so an offer cannot be issued without it.
        ("TENDER_ENQUIRY", "Tender enquiry document"),
        ("TENDER_PREQUAL", "Pre-qualification document"),
        ("TENDER_DRAWING", "Drawing"),
        ("TENDER_SPEC", "Design specification"),
        ("TENDER_BILL", "Tender bill — the client's form"),
        # Issued by the client, usually carrying every bidder's questions and
        # the answers: received and filed, never raised by us.
        ("TENDER_ADDENDUM", "Tender addendum / bulletin"),
        ("TENDER_AWARD", "Award letter"),
        # A supplier's quotation behind a price (owner 2026-09-17): filed
        # on the tender, cited from the workings, never part of the pack.
        ("TENDER_QUOTE", "Supplier quote"),
    ]

    document = models.ForeignKey(
        Document, on_delete=models.PROTECT, null=True, blank=True,
        related_name="attachments",
    )
    revision = models.ForeignKey(
        DocumentRevision, on_delete=models.PROTECT, null=True, blank=True,
        related_name="attachments",
    )
    line = models.ForeignKey(  # a photo tied to one line (free-text MR items)
        "DocumentLine", on_delete=models.CASCADE, null=True, blank=True,
        related_name="attachments",
    )
    # A photo from a tender site visit or meeting. What the estimator saw is
    # as much of the price as his notes are (owner 2026-09-09).
    tender_event = models.ForeignKey(
        "TenderEvent", on_delete=models.CASCADE, null=True, blank=True,
        related_name="photos",
    )
    kind = models.CharField(max_length=20, choices=KINDS)
    file = models.FileField(upload_to=attachment_path, null=True, blank=True)
    # A document kept elsewhere — a client's tender pack on OneDrive or
    # Dropbox runs to gigabytes and would fill the server for nothing, so the
    # record can hold the link instead of the file (owner 2026-09-15). One of
    # `file` / `external_url` is set, never both.
    external_url = models.URLField(max_length=1000, blank=True)
    file_name = models.TextField(blank=True)

    @property
    def href(self):
        """Where the document is opened from, whichever way it is held."""
        if self.external_url:
            return self.external_url
        return self.file.url if self.file else None
    content_type = models.TextField(blank=True)
    size_bytes = models.BigIntegerField(default=0)
    caption = models.TextField(blank=True)  # DPR photo captions
    project_code = models.CharField(  # tags a DPR photo to a project for the
        max_length=20, blank=True)    # scoped client report (owner 2026-07-14)
    uploaded_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)


class MobileDevice(models.Model):
    """A signed-in mobile (PWA) device holding a long-lived, sliding-expiry
    token so approvers stay logged in ~30 days and can be revoked per device
    from the desktop admin (owner 2026-07-14, R6 mobile companion)."""

    IDLE_DAYS = 30

    user = models.ForeignKey(User, on_delete=models.CASCADE,
                             related_name="mobile_devices")
    token = models.CharField(max_length=64, unique=True, db_index=True)
    label = models.CharField(max_length=120, blank=True)   # user-agent hint
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField(auto_now_add=True)
    revoked = models.BooleanField(default=False)

    @property
    def is_active(self):
        from datetime import timedelta

        from django.utils import timezone
        return (not self.revoked and self.last_seen >=
                timezone.now() - timedelta(days=self.IDLE_DAYS))


class ClientUser(models.Model):
    """An external client's login to the read-only Client Portal — a SEPARATE
    principal from the staff `User`, structurally isolated: a client token
    never satisfies a staff endpoint and a staff session never satisfies a
    client endpoint (different auth classes + URL space). Created by HO admin
    only, scoped to the site(s) assigned; no staff role, no write access, no
    self-registration (owner 2026-08-02, client-portal Phase 3)."""

    org_name = models.CharField(max_length=200)
    full_name = models.CharField(max_length=160)
    email = models.EmailField(unique=True)
    password = models.CharField(max_length=128, blank=True)   # Django-hashed
    sites = models.ManyToManyField(Site, related_name="client_users", blank=True)
    is_active = models.BooleanField(default=True)
    must_change_password = models.BooleanField(default=True)
    # What this client sees in the portal — HO admin gates each section (e.g.
    # hide the procurement plan while it's being updated). Default on, so
    # existing clients are unaffected (owner 2026-08-03).
    show_reports = models.BooleanField(default=True)      # daily reports/DMA/LM
    show_programme = models.BooleanField(default=True)
    show_procurement = models.BooleanField(default=True)
    show_gallery = models.BooleanField(default=True)
    show_cameras = models.BooleanField(default=True)
    show_submittals = models.BooleanField(default=True)  # issued MAR/SD/MS
    created_at = models.DateTimeField(auto_now_add=True)
    last_login = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["org_name", "full_name"]

    def set_password(self, raw):
        from django.contrib.auth.hashers import make_password
        self.password = make_password(raw)

    def check_password(self, raw):
        from django.contrib.auth.hashers import check_password
        return bool(raw) and bool(self.password) and \
            check_password(raw, self.password)

    # request.user compatibility for DRF permissions on client endpoints.
    @property
    def is_authenticated(self):
        return True

    def __str__(self):
        return f"{self.full_name} ({self.org_name})"


class ClientSession(models.Model):
    """A Client Portal token — sliding 30-day idle expiry, like a mobile
    device. Revocable by HO admin. Isolated from staff sessions."""

    IDLE_DAYS = 30

    client = models.ForeignKey(ClientUser, on_delete=models.CASCADE,
                               related_name="sessions")
    token = models.CharField(max_length=64, unique=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField(auto_now_add=True)
    revoked = models.BooleanField(default=False)

    @property
    def is_active(self):
        from datetime import timedelta

        from django.utils import timezone
        return (not self.revoked and self.last_seen >=
                timezone.now() - timedelta(days=self.IDLE_DAYS))


class PushSubscription(models.Model):
    """A Web Push (VAPID) endpoint for a user's browser/PWA. One per browser;
    purged on a 404/410 from the push service (R6 mobile, owner 2026-07-14)."""

    PLATFORMS = [("MOBILE", "Planet Mobile"), ("DESKTOP", "Planet Desktop")]

    user = models.ForeignKey(User, on_delete=models.CASCADE,
                             related_name="push_subs")
    # Which app subscribed — a notification must open the app the person is
    # actually running, not send a laptop to the phone UI (owner 2026-08-28).
    platform = models.CharField(max_length=8, choices=PLATFORMS,
                                default="MOBILE")
    endpoint = models.TextField(unique=True)
    p256dh = models.CharField(max_length=200)
    auth = models.CharField(max_length=100)
    label = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_success = models.DateTimeField(null=True, blank=True)


# ===== Item master (spec §5.0) & procurement chain (§5.5–§5.8, §6) =====


class Item(models.Model):
    """Company-wide catalog, owned by HO Purchasing. Units fixed per item;
    a product handled in two units = two catalog entries (spec §5.0)."""

    code = models.CharField(max_length=12, unique=True)  # ITM-00412, server-issued
    description = models.TextField()
    unit = models.CharField(max_length=10)
    category = models.TextField(blank=True)  # trade/discipline
    brand = models.TextField(blank=True)
    # The maker's model or part number — "DHP482", "5806B". A supplier
    # cannot price "Battery Drill, Makita" exactly; the model is what he
    # quotes against, so it is a field of its own and not a word in the
    # description or a remark (owner 2026-12-23).
    model_no = models.CharField(max_length=120, blank=True)
    spec_ref = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    is_major = models.BooleanField(  # a key project material (shows on DPR)
        default=False)
    # Created by a site team when an item was missing from the catalogue —
    # awaiting HO Purchasing review (owner, temporary access).
    is_provisional = models.BooleanField(default=False)
    # Whether each unit is tracked on a site's tools register (a drill, a
    # grinder: one row per unit, with serial and condition) rather than
    # counted in stock (pliers, trowels). None = follow the item's category;
    # True / False = this item's own answer. The category tick alone was too
    # blunt, and switching it off froze every site's register for two months
    # (owner 2026-10-01).
    tracked_tool = models.BooleanField(null=True, blank=True)
    photo = models.FileField(upload_to="items/", null=True, blank=True)
    merged_into = models.ForeignKey(  # duplicate resolution
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.code} — {self.description[:40]}"


class DocumentLine(models.Model):
    """Typed item lines for MR/PR/LM/GRN (design payload-vs-columns rule)."""

    revision = models.ForeignKey(
        DocumentRevision, on_delete=models.CASCADE, related_name="lines"
    )
    line_no = models.IntegerField()
    item = models.ForeignKey(  # NULL only for flagged free-text new items
        Item, on_delete=models.PROTECT, null=True, blank=True, related_name="lines"
    )
    free_text_desc = models.TextField(blank=True)
    unit = models.CharField(max_length=10, blank=True)
    qty_required = models.DecimalField(max_digits=12, decimal_places=2,
                                       null=True, blank=True)
    qty_stock = models.DecimalField(max_digits=12, decimal_places=2,
                                    null=True, blank=True)
    qty_to_order = models.DecimalField(max_digits=12, decimal_places=2,
                                       null=True, blank=True)
    qty_loaded = models.DecimalField(max_digits=12, decimal_places=2,
                                     null=True, blank=True)
    qty_pending = models.DecimalField(max_digits=12, decimal_places=2,
                                      null=True, blank=True)
    qty_manifest = models.DecimalField(max_digits=12, decimal_places=2,
                                       null=True, blank=True)
    qty_received = models.DecimalField(max_digits=12, decimal_places=2,
                                       null=True, blank=True)
    priority = models.CharField(max_length=8, blank=True)  # MR: NORMAL/URGENT
    urgent_reason = models.TextField(blank=True)
    amount_cash = models.DecimalField(max_digits=14, decimal_places=2,
                                      null=True, blank=True)  # PR vendor rows
    amount_credit = models.DecimalField(max_digits=14, decimal_places=2,
                                        null=True, blank=True)
    # GST on a PR vendor row (recoverable input tax, owner 2026-07-13):
    # amount_cash/amount_credit stay NET; this is the tax added for payment.
    gst_amount = models.DecimalField(max_digits=14, decimal_places=2,
                                     null=True, blank=True)
    vendor = models.TextField(blank=True)
    quotation_ref = models.TextField(blank=True)
    payment_terms = models.TextField(blank=True)  # descriptive note
    # Credit period in days for a credit vendor — drives the payable due date at
    # authorisation. Prefilled from the supplier default, overridable per PR.
    credit_days = models.PositiveIntegerField(null=True, blank=True)
    action_taken = models.TextField(blank=True)  # payment slip / voucher no.
    # A PR vendor row paid as an advance now and the balance in cash before
    # the goods are collected: amount_cash is the advance, amount_credit the
    # balance — which is NOT credit and gets no purchase order (owner
    # 2026-10-04).
    balance_before_collection = models.BooleanField(default=False)
    po_ref = models.TextField(blank=True)  # auto-filled at PO generation (R3)
    cost_head = models.ForeignKey(  # PR vendor lines carry a cost head (§6C.1)
        "CostHead", on_delete=models.PROTECT, null=True, blank=True,
        related_name="+")
    purchase_type = models.CharField(max_length=6, blank=True)  # CASH|CREDIT
    # PR vendor row: the currency its amounts are in (blank = MVR, as every
    # row before 2026-10-25 was)
    currency = models.CharField(max_length=3, blank=True)
    # How an MR line is fulfilled (P1B-f): blank = local purchase (PR);
    # "STORE" = issued from HO store stock via a SIN (owner 2026-07-13).
    fulfil_source = models.CharField(max_length=8, blank=True)
    # The PR that has taken this MR line for ordering (owner 2026-07-15): a
    # PR can cover only some of a long MR's items, so each ordered line points
    # to its PR and the rest stay requisitionable for a later PR. Null = still
    # open. Only set on MR lines. A line counts as taken only while its PR is
    # live (not void / cancelled / rejected).
    ordered_pr = models.ForeignKey(
        "Document", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="ordered_mr_lines")
    # An LM/GRN line that carries a store-issued item points back to its SIN
    # line, so the site GRN can receive it and post INCURRED at landed cost in
    # the same combined receipt (owner 2026-07-14, P1B-f3).
    store_issue_line = models.ForeignKey("StoreIssueLine",
                                         on_delete=models.PROTECT, null=True,
                                         blank=True, related_name="+")
    rate = models.DecimalField(max_digits=14, decimal_places=2,  # PO lines (R2)
                               null=True, blank=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2,
                                 null=True, blank=True)
    is_changed = models.BooleanField(default=False)  # MR amendment flag (§5.5 r3)
    # PMR (imports, §5.10.3): free-text spec / model / brand, and the approved
    # MAR reference the line relies on (a blank one raises a soft warning).
    spec = models.TextField(blank=True)
    mar_ref = models.CharField(max_length=20, blank=True)
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["line_no"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(item__isnull=False) | ~models.Q(free_text_desc="")
                ),
                name="line_item_or_free_text",
            )
        ]

    @property
    def description(self):
        return self.item.description if self.item else self.free_text_desc


class DocumentLink(models.Model):
    LINK_TYPES = [("MR_PR", "MR→PR"), ("MR_LM", "MR→LM"), ("PR_LM", "PR→LM"),
                  ("LM_GRN", "LM→GRN"), ("IR_NCR", "IR→NCR"),
                  ("PR_PO", "PR→PO"), ("PO_LM", "PO→LM"),
                  ("PMR_IPR", "PMR→IPR"),
                  ("IPR_CHARGE_PYR", "IPR→charge PYR")]

    from_document = models.ForeignKey(
        Document, on_delete=models.PROTECT, related_name="links_from"
    )
    to_document = models.ForeignKey(
        Document, on_delete=models.PROTECT, related_name="links_to"
    )
    link_type = models.CharField(max_length=16, choices=LINK_TYPES)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["from_document", "to_document", "link_type"],
                name="uniq_document_link",
            )
        ]


class ItemCategory(models.Model):
    """Controlled list of item categories/trades (owner, 2026-07-08) —
    the Item Master's category field selects from these; managed on its
    own page by HO Purchasing."""

    name = models.CharField(max_length=60, unique=True)
    sort_order = models.IntegerField(default=100)
    is_active = models.BooleanField(default=True)
    # Items in a tool category go to the site Tools & Equipment register on GRN
    # (as individual assets), not the consumable stock ledger.
    is_tool = models.BooleanField(default=False)

    class Meta:
        ordering = ["sort_order", "name"]
        verbose_name_plural = "item categories"

    def __str__(self):
        return self.name


class PendingItem(models.Model):
    """Pending Items Log (spec §6): auto-created from LM lines with
    qty_pending > 0; cleared automatically when a later LM ships the item."""

    lm_line = models.ForeignKey(
        DocumentLine, on_delete=models.PROTECT, related_name="pending_items"
    )
    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="pending_items")
    pr_document = models.ForeignKey(Document, on_delete=models.PROTECT,
                                    null=True, blank=True, related_name="+")
    item = models.ForeignKey(Item, on_delete=models.PROTECT,
                             null=True, blank=True, related_name="+")
    free_text_desc = models.TextField(blank=True)
    unit = models.CharField(max_length=10, blank=True)
    qty_pending = models.DecimalField(max_digits=12, decimal_places=2)
    reason = models.TextField(blank=True)  # e.g. Vendor Stock-Out
    action_next = models.TextField(blank=True)
    status = models.CharField(max_length=10, default="PENDING")  # PENDING/CLEARED
    cleared_date = models.DateField(null=True, blank=True)
    cleared_lm = models.ForeignKey(Document, on_delete=models.PROTECT,
                                   null=True, blank=True, related_name="+")
    cleared_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


# ===== Suppliers, quotations, purchase orders (DECISIONS.md R2) =====


class Supplier(models.Model):
    """Supplier contact database, owned by HO Purchasing (R2). Phase 1B adds
    the category/country/currency/incoterm/bank fields the international
    procurement flow needs (§5.10.2); the category filters the supplier
    picker (local purchase vs an overseas order vs a forwarder/clearing agent).
    """

    class Category(models.TextChoices):
        LOCAL = "LOCAL", "Local supplier"
        INTERNATIONAL = "INTERNATIONAL", "International supplier"
        FORWARDER = "FORWARDER", "Freight forwarder"
        CLEARING_AGENT = "CLEARING_AGENT", "Clearing agent"

    name = models.TextField()
    category = models.CharField(max_length=15, choices=Category.choices,
                                default=Category.LOCAL)
    country = models.CharField(max_length=60, blank=True)
    default_currency = models.CharField(max_length=3, blank=True)   # e.g. USD
    default_incoterm = models.CharField(max_length=12, blank=True)  # e.g. FOB
    credit_days = models.PositiveIntegerField(null=True, blank=True)  # default
    #  credit period; prefills a PR vendor line, drives the payable due date
    # The supplier's GST registration (TIN) and business registration number,
    # as printed on their tax invoice. MIRA's input tax statement lists the
    # TIN against every invoice claimed, so accounts need it on the record
    # the purchase was made from (accounts 2026-11-29).
    tin = models.CharField(max_length=40, blank=True)
    reg_no = models.CharField(max_length=40, blank=True)
    contact_person = models.TextField(blank=True)
    phone = models.TextField(blank=True)
    email = models.TextField(blank=True)
    address = models.TextField(blank=True)
    # Bank / remittance details for TT payments — sensitive, shown only to
    # HO Purchasing / Finance / Admin (§5.10.2).
    bank_details = models.TextField(blank=True)
    # The company clears imports through ONE clearing agent at a time (owner
    # 2026-08-24); "Share with clearing agent" emails shipping documents to
    # this supplier. Set via the swap action, which moves the flag atomically.
    is_clearing_agent = models.BooleanField(default=False)
    # Listed in the trading app's own supplier directory (Sales enter their
    # sources themselves, owner 2026-09-24). One directory underneath, so a
    # trading import order rides the same IPR chain; the flag only decides
    # which app shows the supplier.
    is_trading = models.BooleanField(default=False)
    # payment terms live per quotation, not per supplier — terms vary by
    # goods/volume (owner, 2026-07-07)
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["is_clearing_agent"],
                condition=models.Q(is_clearing_agent=True),
                name="one_clearing_agent"),
        ]

    def __str__(self):
        return self.name


class Customer(models.Model):
    """A trading customer — who Sales quote, deliver to and invoice
    (TRADING_BUILD_BRIEF.md §6). Nothing to do with a project's employer:
    projects are keyed to a Site, trading to a Customer, and the two never
    share a screen. Delivery is to the customer's boat at Malé harbour, so
    the record carries the vessel(s) they usually send."""

    name = models.TextField()
    tin = models.CharField(max_length=30, blank=True)       # GST TIN on the tax invoice
    business_reg_no = models.CharField(max_length=40, blank=True)
    billing_address = models.TextField(blank=True)
    island = models.TextField(blank=True)                    # where the goods end up
    vessels = models.TextField(blank=True)                   # boats they collect with
    contact_person = models.TextField(blank=True)
    phone = models.TextField(blank=True)
    email = models.TextField(blank=True)
    default_currency = models.CharField(max_length=3, default="MVR")  # MVR / USD
    credit_days = models.PositiveIntegerField(null=True, blank=True)
    gst_exempt = models.BooleanField(default=False)
    # A customer is who we sell or hire to; a client is who we build for
    # (on the Site). The same company is often both — this says which of our
    # project sites this customer is the client of, so the two records are
    # one party on paper and the customer's details can be taken from the
    # site's client block (owner 2026-09-25).
    project_client = models.ForeignKey("Site", on_delete=models.SET_NULL, null=True,
                                       blank=True, related_name="customer_records")
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


def trading_po_path(instance, filename):
    return f"trading/po/{instance.ref}/{filename}"


def trading_quote_path(instance, filename):
    return f"trading/quotes/{instance.order.ref}/{filename}"


class TradingOrder(models.Model):
    """The trading hub (TRADING_BUILD_BRIEF.md §6): an inquiry that becomes
    a quotation, then a customer order. Everything in the trading arm hangs
    off this row — lines, quotation revisions, later the deliveries and
    invoices. It never carries a site.

    Pre-Won stages derive forward from the work actually done (a supplier
    assigned, a cost entered, a quotation authorised) and an explicit pick
    wins; nothing moves backward (blueprint §6). WON and LOST are terminal
    and set only through won()/lost()."""

    class Stage(models.TextChoices):
        INQUIRY = "INQUIRY"
        SOURCING = "SOURCING"
        PRICING = "PRICING"
        QUOTED = "QUOTED"
        WON = "WON"
        LOST = "LOST"

    STAGE_ORDER = ["INQUIRY", "SOURCING", "PRICING", "QUOTED", "WON"]

    class Via(models.TextChoices):
        EMAIL = "EMAIL"
        PHONE = "PHONE"
        WHATSAPP = "WHATSAPP"
        VISIT = "VISIT"
        OTHER = "OTHER"

    ref = models.CharField(max_length=20, unique=True)           # 2026-IN-001
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT,
                                 related_name="orders")
    title = models.TextField()                                   # what they asked for
    owner = models.ForeignKey(User, on_delete=models.PROTECT,
                              related_name="trading_orders")     # the Sales person
    created_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   related_name="+")
    inquiry_date = models.DateField()
    received_via = models.CharField(max_length=10, choices=Via.choices,
                                    default=Via.EMAIL)
    customer_ref = models.TextField(blank=True)                  # their inquiry / RFQ ref
    stage = models.CharField(max_length=10, choices=Stage.choices,
                             default=Stage.INQUIRY)
    stage_since = models.DateField(null=True, blank=True)
    currency = models.CharField(max_length=3, default="MVR")     # what we quote in
    next_action = models.TextField(blank=True)
    next_action_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    # Commercial terms printed on the quotation — seeded from the company's
    # standard lines when the inquiry is logged, edited on the Quotation tab
    # before a revision is issued (owner 2026-09-24).
    quote_valid_days = models.PositiveIntegerField(default=14)
    payment_terms = models.TextField(blank=True)
    delivery_terms = models.TextField(
        blank=True, default="Delivered to your vessel at Malé harbour")
    lead_time = models.TextField(blank=True)
    incoterm = models.TextField(blank=True)
    extra_terms = models.TextField(blank=True)                   # one term per line
    # Freight to the harbour: what it costs us, and what (if anything) we
    # charge the customer for it. NULL = not charged (absorbed in margin).
    freight_cost = models.DecimalField(max_digits=12, decimal_places=2,
                                       default=0)
    freight_sell = models.DecimalField(max_digits=12, decimal_places=2,
                                       null=True, blank=True)
    # Quotation series (TQ-001) is issued once, on the first revision.
    quote_ref = models.CharField(max_length=20, blank=True)
    # Won: the customer's PO and our sales order number (TSO-001)
    po_number = models.TextField(blank=True)
    po_date = models.DateField(null=True, blank=True)
    po_file = models.FileField(upload_to=trading_po_path, null=True, blank=True)
    so_ref = models.CharField(max_length=20, blank=True)
    won_at = models.DateTimeField(null=True, blank=True)
    won_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                               blank=True, related_name="+")
    lost_reason = models.TextField(blank=True)
    lost_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"{self.ref} {self.title[:40]}"

    @property
    def is_closed(self):
        return self.stage in (self.Stage.WON, self.Stage.LOST)


class TradingLine(models.Model):
    """One pricing-sheet line. Cost is per unit in the supplier's currency;
    `fx` converts it to the order's sell currency (NULL = the company rate
    at calc time). Sell is either an explicit unit price or derived from the
    margin — one of the two is the truth at any moment (blueprint §7.2)."""

    order = models.ForeignKey(TradingOrder, on_delete=models.CASCADE,
                              related_name="lines")
    sr_no = models.PositiveIntegerField()
    section = models.TextField(blank=True)                       # heading the line sits under
    description = models.TextField()                             # the product, one line
    spec = models.TextField(blank=True)                          # its specs, printed in italic below
    item = models.ForeignKey(Item, on_delete=models.PROTECT, null=True,
                             blank=True, related_name="+")
    qty = models.DecimalField(max_digits=12, decimal_places=2, default=1)
    uom = models.CharField(max_length=20, blank=True)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, null=True,
                                 blank=True, related_name="+")
    cost = models.DecimalField(max_digits=14, decimal_places=4, null=True,
                               blank=True)                       # unit, cost_currency
    cost_currency = models.CharField(max_length=3, default="USD")
    fx = models.DecimalField(max_digits=12, decimal_places=6, null=True,
                             blank=True)                         # cost ccy → sell ccy
    margin_percent = models.DecimalField(max_digits=7, decimal_places=2,
                                         null=True, blank=True)
    sell = models.DecimalField(max_digits=14, decimal_places=4, null=True,
                               blank=True)                       # unit sell override
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["sr_no", "id"]


class TradingQuotation(models.Model):
    """A quotation revision: the priced sheet frozen at issue, authorised by
    the Sales Manager before the signed PDF goes out (blueprint §7.3)."""

    class Status(models.TextChoices):
        AWAITING_AUTH = "AWAITING_AUTH"
        AUTHORISED = "AUTHORISED"
        SUPERSEDED = "SUPERSEDED"
        WITHDRAWN = "WITHDRAWN"

    order = models.ForeignKey(TradingOrder, on_delete=models.CASCADE,
                              related_name="quotations")
    revision = models.PositiveIntegerField()
    status = models.CharField(max_length=14, choices=Status.choices,
                              default=Status.AWAITING_AUTH)
    snapshot = models.JSONField(default=dict)
    valid_until = models.DateField(null=True, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    authorised_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                      null=True, blank=True, related_name="+")
    authorised_at = models.DateTimeField(null=True, blank=True)
    pdf = models.FileField(upload_to=trading_quote_path, null=True, blank=True)

    class Meta:
        ordering = ["order_id", "revision"]
        constraints = [models.UniqueConstraint(fields=["order", "revision"],
                                               name="uniq_trading_quote_rev")]

    @property
    def ref(self):
        base = self.order.quote_ref or "SQ-?"
        return base if self.revision == 1 else f"{base}-R{self.revision}"


def trading_dn_path(instance, filename):
    return f"trading/dn/{instance.order.ref}/{filename}"


def trading_inv_path(instance, filename):
    return f"trading/invoices/{instance.order.ref}/{filename}"


def trading_original_path(instance, filename):
    import uuid
    ext = ("." + filename.rsplit(".", 1)[1].lower()[:6]) if "." in filename else ""
    return f"trading/invoices/historic/{uuid.uuid4().hex[:14]}{ext}"


class TradingDelivery(models.Model):
    """A delivery note (TDN series): goods leaving the HO store for the
    customer's vessel at Malé harbour (TRADING_BUILD_BRIEF.md §4). Despatch
    draws the lots reserved to the order and posts cost of sales at landed
    cost; the signed copy comes back as proof; the invoice follows despatch."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT"
        DESPATCHED = "DESPATCHED"
        RECEIVED = "RECEIVED"
        CANCELLED = "CANCELLED"

    order = models.ForeignKey(TradingOrder, on_delete=models.PROTECT,
                              related_name="deliveries")
    ref = models.CharField(max_length=20, unique=True)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.DRAFT)
    delivery_date = models.DateField()
    vessel = models.TextField(blank=True)                    # the customer's boat
    jetty = models.TextField(blank=True, default="Malé harbour")
    receiver = models.TextField(blank=True)                  # who signed on board
    notes = models.TextField(blank=True)
    signed_copy = models.FileField(upload_to=trading_dn_path, null=True, blank=True)
    pdf = models.FileField(upload_to=trading_dn_path, null=True, blank=True)
    invoice = models.ForeignKey("TradingInvoice", on_delete=models.SET_NULL,
                                null=True, blank=True, related_name="deliveries")
    cogs_mvr = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    posting_ids = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    despatched_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                      blank=True, related_name="+")
    despatched_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]

    @property
    def is_live(self):
        return self.status in ("DESPATCHED", "RECEIVED")


class TradingDeliveryLine(models.Model):
    delivery = models.ForeignKey(TradingDelivery, on_delete=models.CASCADE,
                                 related_name="lines")
    line = models.ForeignKey(TradingLine, on_delete=models.PROTECT,
                             related_name="delivery_lines")
    qty = models.DecimalField(max_digits=12, decimal_places=2)
    # cost of sale per unit in MVR (weighted landed cost of the lots drawn);
    # NULL for a service line that never sat in the store
    unit_cost_mvr = models.DecimalField(max_digits=16, decimal_places=4,
                                        null=True, blank=True)
    lots = models.JSONField(default=list, blank=True)   # [{lot, qty, unit_landed}]

    class Meta:
        ordering = ["id"]


class TradingInvoice(models.Model):
    """A tax invoice (TSI series) for one or more despatched deliveries,
    at the quoted prices, with output GST unless the customer is exempt
    (blueprint §7.5: invoices follow deliveries; nothing is invoiced twice)."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT"
        ISSUED = "ISSUED"
        PAID = "PAID"
        VOID = "VOID"

    order = models.ForeignKey(TradingOrder, on_delete=models.PROTECT,
                              related_name="invoices", null=True, blank=True)
    # The customer directly, so an invoice needs no order behind it: a
    # HISTORIC invoice (issued in the old system, still unpaid) is entered
    # here just to be collected — it appears in the aging and the statement
    # and receipts settle it, but it posts no revenue and prints no PDF
    # (owner 2026-09-26).
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT,
                                 related_name="trading_invoices", null=True, blank=True)
    historic = models.BooleanField(default=False)
    description = models.CharField(max_length=200, blank=True)
    ref = models.CharField(max_length=20, unique=True)             # INV-2026-0040
    status = models.CharField(max_length=8, choices=Status.choices,
                              default=Status.DRAFT)
    invoice_date = models.DateField()
    due_date = models.DateField(null=True, blank=True)
    currency = models.CharField(max_length=3, default="MVR")
    includes_freight = models.BooleanField(default=False)
    charges = models.JSONField(default=list, blank=True)    # [{label, amount}]
    snapshot = models.JSONField(default=dict)
    # Advance received on the order and applied to this invoice: the invoice
    # prints "less advance received" and only the balance is payable.
    advance_applied = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    gst_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    gst = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    pdf = models.FileField(upload_to=trading_inv_path, null=True, blank=True)
    # An invoice from before Planet has no PDF of ours — the original was
    # issued elsewhere. A scan of that original can be kept with the record,
    # so whoever chases the money can open what the customer was sent (owner
    # 2026-11-30).
    original = models.FileField(upload_to=trading_original_path, null=True,
                                blank=True)
    posting_ids = models.JSONField(default=list, blank=True)
    void_reason = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    issued_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="+")
    issued_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]

    @property
    def is_live(self):
        return self.status in ("ISSUED", "PAID")


class TradingCreditNote(models.Model):
    """Reduces what is owed on an issued invoice — a return, a shortfall
    agreed, a settlement short-close (blueprint §7.6)."""

    invoice = models.ForeignKey(TradingInvoice, on_delete=models.PROTECT,
                                related_name="credit_notes")
    ref = models.CharField(max_length=20, unique=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2)   # gross, incl. GST
    gst = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    reason = models.TextField()
    posting_ids = models.JSONField(default=list, blank=True)
    issued_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    issued_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]


class ImportOrder(models.Model):
    """IPR typed header (§5.10.4) — one row per IPR document. The order is
    placed in the supplier's currency; a manually agreed exchange rate (D4)
    converts it to MVR when the commitment posts at authorisation."""

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="import_order")
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT,
                                 related_name="import_orders")
    order_currency = models.CharField(max_length=3, default="USD")
    # order currency → MVR (the "agreed exchange-rate basis"); manual per D4
    exchange_rate = models.DecimalField(max_digits=12, decimal_places=4)
    incoterm = models.CharField(max_length=12, blank=True)
    loading_port = models.CharField(max_length=60, blank=True)
    discharge_port = models.CharField(max_length=60, blank=True)
    pi_ref = models.CharField(max_length=40, blank=True)  # proforma invoice no.
    # Order-currency adjustments the supplier quotes on the PI (owner
    # 2026-07-21): a discount off the goods, and freight/handling the supplier
    # bills as a separate line. Order total = Σ line values − discount +
    # freight_handling; they apportion across the lines when the commitment
    # posts, so the committed MVR matches the real order value.
    discount = models.DecimalField(max_digits=14, decimal_places=2,
                                   null=True, blank=True)
    freight_handling = models.DecimalField(max_digits=14, decimal_places=2,
                                           null=True, blank=True)
    # A miscellaneous supplier charge unrelated to shipping (e.g. documentation)
    # billed on the PI even when the supplier doesn't handle freight — added to
    # the order total and apportioned like freight (owner 2026-08-06).
    misc_fee = models.DecimalField(max_digits=14, decimal_places=2,
                                   null=True, blank=True)
    # The supplier's proforma invoice file, uploaded by HO for the Director /
    # Signatory to view before authorising the order (owner 2026-07-13).
    # Raised from a won trading order (TRADING_BUILD_BRIEF.md §5.5): the same
    # purchasing screen and voucher, but every allocation is the trading
    # order's and every posting is in the trading book.
    trading_order = models.ForeignKey("TradingOrder", on_delete=models.PROTECT,
                                      null=True, blank=True,
                                      related_name="import_orders")
    proforma_invoice = models.FileField(upload_to="import-docs/pi/", null=True,
                                        blank=True)
    notes = models.TextField(blank=True)

    def __str__(self):
        return f"IPR {self.document.ref}"


class ImportOrderLine(models.Model):
    """A line on the order: an item, the ordered quantity and unit price (in
    the order currency), and a cost head. Its allocations split the ordered
    quantity between reserving projects and general company stock (§5.10.4)."""

    order = models.ForeignKey(ImportOrder, on_delete=models.CASCADE,
                              related_name="lines")
    line_no = models.IntegerField()
    item = models.ForeignKey(Item, on_delete=models.PROTECT, null=True,
                             blank=True, related_name="+")
    free_text_desc = models.TextField(blank=True)
    unit = models.CharField(max_length=10, blank=True)
    spec = models.TextField(blank=True)
    order_qty = models.DecimalField(max_digits=12, decimal_places=2)
    unit_price = models.DecimalField(max_digits=14, decimal_places=4)  # order ccy
    cost_head = models.ForeignKey("CostHead", on_delete=models.PROTECT,
                                  related_name="+")
    remarks = models.TextField(blank=True)
    # The trading pricing-sheet line this order line buys for, so the sales
    # order can show each line's import status and landed cost.
    trading_line = models.ForeignKey("TradingLine", on_delete=models.SET_NULL,
                                     null=True, blank=True,
                                     related_name="ipr_lines")

    class Meta:
        ordering = ["line_no"]

    @property
    def description(self):
        return self.item.description if self.item else self.free_text_desc

    @property
    def line_value(self):  # in order currency
        return (self.order_qty or 0) * (self.unit_price or 0)


class ImportAllocation(models.Model):
    """How one order line's quantity is shared. A project allocation reserves
    stock to that project (commitment lands on the project's site); a null
    project is the general-stock balance (commitment to the General Stock
    pool). Per line, the allocations must sum to the ordered quantity."""

    line = models.ForeignKey(ImportOrderLine, on_delete=models.CASCADE,
                             related_name="allocations")
    project = models.ForeignKey("Project", on_delete=models.PROTECT, null=True,
                                blank=True, related_name="import_allocations")
    # Reserved to a trading order instead (stock for a customer, never a
    # project; commitment to the stock pool in the trading book).
    trading_order = models.ForeignKey("TradingOrder", on_delete=models.PROTECT,
                                      null=True, blank=True,
                                      related_name="import_allocations")
    qty = models.DecimalField(max_digits=12, decimal_places=2)

    @property
    def is_general_stock(self):
        return self.project_id is None and self.trading_order_id is None


class ImportPaymentMilestone(models.Model):
    """A scheduled part-payment on an import order (§5.10.5). Milestones are
    set in the order currency (a percent or a fixed amount) and must sum to the
    order total. Purchasing marks one DUE when its trigger is met; Finance pays
    it, recording the actual MVR paid and the TT reference. The committed-value
    share posts PAID to the projects/stock; the difference between what was
    actually paid and that committed value is realised FX (never a project)."""

    class Trigger(models.TextChoices):
        ADVANCE = "ADVANCE", "Advance / on order (PI)"
        BL = "BL", "On shipping documents (B/L)"
        ARRIVAL = "ARRIVAL", "On arrival"
        DATE = "DATE", "By date"
        BALANCE = "BALANCE", "Balance / other"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        DUE = "DUE", "Due"                    # trigger met — needs a voucher
        AUTHORISED = "AUTHORISED", "Authorised"  # signatory-approved on a PV
        PAID = "PAID", "Paid"                 # TT executed by Finance

    order = models.ForeignKey(ImportOrder, on_delete=models.CASCADE,
                              related_name="milestones")
    seq = models.IntegerField()
    label = models.CharField(max_length=60)
    trigger = models.CharField(max_length=8, choices=Trigger.choices,
                               default=Trigger.BALANCE)
    percent = models.DecimalField(max_digits=6, decimal_places=3, null=True,
                                  blank=True)
    fixed_amount = models.DecimalField(max_digits=14, decimal_places=2,
                                       null=True, blank=True)  # order currency
    due_date = models.DateField(null=True, blank=True)
    # Credit terms written into the schedule itself (owner 2026-08-23): how
    # many days after its trigger the supplier lets us pay this milestone.
    # Defaults from the supplier's record when the schedule is drawn up and is
    # editable per milestone — "balance 30 days after arrival" lives here,
    # not on a flag somewhere else.
    credit_days = models.PositiveIntegerField(null=True, blank=True)
    fell_due_on = models.DateField(null=True, blank=True)   # stamped at DUE
    pay_by = models.DateField(null=True, blank=True)        # fell_due_on+credit
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.PENDING)
    # the Payment Voucher a signatory approved to authorise this TT — every
    # overseas payment carries its voucher reference for book-keeping (§6C.2)
    voucher = models.ForeignKey("Document", on_delete=models.PROTECT,
                                null=True, blank=True, related_name="+")
    # payment record (Finance)
    tt_ref = models.CharField(max_length=60, blank=True)
    mvr_paid = models.DecimalField(max_digits=14, decimal_places=2, null=True,
                                   blank=True)
    actual_rate = models.DecimalField(max_digits=12, decimal_places=4,
                                      null=True, blank=True)
    paid_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                blank=True, related_name="+")
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    # A balance left unpaid on purpose — a discount, a short delivery —
    # closed by Finance with a reason (owner 2026-10-27).
    closed_amount = models.DecimalField(max_digits=14, decimal_places=2,
                                        null=True, blank=True)
    closed_reason = models.CharField(max_length=300, blank=True)
    closed_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="+")
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["seq"]

    def due_amount(self, order_total):
        """This milestone's value in the order currency."""
        from decimal import Decimal
        if self.fixed_amount is not None:
            return self.fixed_amount
        if self.percent is not None:
            return (order_total * self.percent / Decimal("100")).quantize(
                Decimal("0.01"))
        return Decimal("0")

    # payment proof (Finance uploads the TT advice, §5.10.5 / §5.10.7)
    tt_advice = models.FileField(upload_to="import-docs/tt/", null=True,
                                 blank=True)


class ImportShipment(models.Model):
    """A physical shipment moving an import order to Malé (§5.10.6). An order
    may ship in several parts. Clearing charges recorded here feed the landed
    cost (§5.10.9, apportioned in P1B-e)."""

    class Mode(models.TextChoices):
        SEA = "SEA", "Sea"
        AIR = "AIR", "Air"

    class Status(models.TextChoices):
        BOOKED = "BOOKED", "Booked"
        SHIPPED = "SHIPPED", "Shipped"
        IN_TRANSIT = "IN_TRANSIT", "In transit"
        ARRIVED = "ARRIVED", "Arrived Malé"
        UNDER_CLEARING = "UNDER_CLEARING", "Under clearing"
        CLEARED = "CLEARED", "Cleared"

    # PRIMARY order (owner 2026-08-28: shipments are independent — a
    # supplier clubs several orders, or the forwarder consolidates several
    # suppliers into one container). The LINES define the real cargo and may
    # span many orders; this FK is only the first/primary one, kept non-null
    # so the order-scoped code keeps working.
    ref = models.CharField(max_length=20, null=True, blank=True, unique=True)
    order = models.ForeignKey(ImportOrder, on_delete=models.CASCADE,
                              related_name="shipments")
    seq = models.IntegerField()
    mode = models.CharField(max_length=3, choices=Mode.choices,
                            default=Mode.SEA)
    forwarder = models.ForeignKey(Supplier, on_delete=models.PROTECT,
                                  null=True, blank=True, related_name="+")
    forwarder_name = models.CharField(max_length=120, blank=True)
    # Shipper's local agent (raises the DO/delivery-order invoice) and the
    # clearing agent (settles port charges + import duty on our behalf) — the
    # payees for the shipment's charge PYRs (import-charge-payments).
    shipping_agent = models.ForeignKey(Supplier, on_delete=models.PROTECT,
                                       null=True, blank=True, related_name="+")
    clearing_agent = models.ForeignKey(Supplier, on_delete=models.PROTECT,
                                       null=True, blank=True, related_name="+")
    vessel_flight = models.CharField(max_length=80, blank=True)
    # Live-tracking keys (ShipsGo, D40). Sea registers by carrier SCAC + a
    # booking/master-B/L number (one credit per B/L) or a container number;
    # air by the 11-digit AWB. container_awb holds the container (sea) or the
    # AWB (air); bl_no holds the booking/master-B/L (sea).
    carrier_scac = models.CharField(max_length=8, blank=True)   # sea line, e.g. MSCU
    bl_no = models.CharField(max_length=40, blank=True)         # booking / master B/L
    container_awb = models.CharField(max_length=80, blank=True)
    etd = models.DateField(null=True, blank=True)
    eta = models.DateField(null=True, blank=True)
    tracking_ref = models.CharField(max_length=80, blank=True)
    carrier_link = models.CharField(max_length=300, blank=True)  # ShipsGo live-map URL
    status = models.CharField(max_length=14, choices=Status.choices,
                              default=Status.BOOKED)
    shared_with_agent_at = models.DateTimeField(null=True, blank=True)

    def orders(self):
        """Every ImportOrder with cargo aboard — the primary plus any the
        lines span (consolidation, owner 2026-08-28)."""
        seen, out = set(), []
        for o in ([self.order] if self.order_id else []) + [
                sl.ipr_line.order for sl in
                self.lines.select_related("ipr_line__order__document")]:
            if o.id not in seen:
                seen.add(o.id)
                out.append(o)
        return out
    # freight + insurance to Malé, then local clearing charges (all MVR) —
    # the landed-cost inputs (§5.10.8/9)
    freight = models.DecimalField(max_digits=14, decimal_places=2,
                                  null=True, blank=True)
    insurance = models.DecimalField(max_digits=14, decimal_places=2,
                                    null=True, blank=True)
    customs_duty = models.DecimalField(max_digits=14, decimal_places=2,
                                       null=True, blank=True)
    import_gst = models.DecimalField(max_digits=14, decimal_places=2,
                                     null=True, blank=True)
    port_handling = models.DecimalField(max_digits=14, decimal_places=2,
                                        null=True, blank=True)
    agent_charges = models.DecimalField(max_digits=14, decimal_places=2,
                                        null=True, blank=True)
    local_transport = models.DecimalField(max_digits=14, decimal_places=2,
                                          null=True, blank=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    # Transitions the UI offers; the service is the authority.
    NEXT = {
        "BOOKED": {"SHIPPED"},
        "SHIPPED": {"IN_TRANSIT", "ARRIVED"},
        "IN_TRANSIT": {"ARRIVED"},
        "ARRIVED": {"UNDER_CLEARING"},
        "UNDER_CLEARING": {"CLEARED"},
    }

    class Meta:
        ordering = ["seq"]

    CHARGE_FIELDS = ("freight", "insurance", "customs_duty", "import_gst",
                     "port_handling", "agent_charges", "local_transport")

    @property
    def clearing_total(self):
        from decimal import Decimal
        return sum((getattr(self, f) or Decimal("0"))
                   for f in self.CHARGE_FIELDS)


class ImportShipmentLine(models.Model):
    """Which order-line quantities travel on this shipment (§5.10.6). An order
    may ship in parts; each part draws a quantity from a line's still-to-ship
    balance. When a shipment has no lines (legacy / whole-order shipments) it is
    treated as carrying the full order."""

    shipment = models.ForeignKey(ImportShipment, on_delete=models.CASCADE,
                                 related_name="lines")
    ipr_line = models.ForeignKey(ImportOrderLine, on_delete=models.PROTECT,
                                 related_name="shipment_lines")
    qty = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["shipment", "ipr_line"],
                                    name="uniq_shipment_line"),
        ]


def shipment_invoice_path(instance, filename):
    return (f"import-docs/{instance.shipment.order.document.ref}/"
            f"charge-{instance.kind}-{filename}")


class ShipmentPayment(models.Model):
    """One import charge tagged to a shipment, paid to a specific agent via a
    PYR (import-charge-payments). Purchasing enters the amount + uploads the
    payee's invoice, then raises a PYR that rides the normal approval → voucher
    → payment chain. Freight applies only when a forwarder handles shipping."""

    class Kind(models.TextChoices):
        FREIGHT = "FREIGHT", "Forwarding agent freight"
        DO = "DO", "Delivery-order charges"
        PORT = "PORT", "Port charges"
        DUTY = "DUTY", "Import duty"

    shipment = models.ForeignKey(ImportShipment, on_delete=models.CASCADE,
                                 related_name="payments")
    kind = models.CharField(max_length=8, choices=Kind.choices)
    payee = models.ForeignKey(Supplier, on_delete=models.PROTECT, null=True,
                              blank=True, related_name="+")
    payee_name = models.CharField(max_length=160, blank=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2, null=True,
                                 blank=True)
    currency = models.CharField(max_length=3, default="MVR")
    invoice = models.FileField(upload_to=shipment_invoice_path, null=True,
                               blank=True)
    invoice_ref = models.CharField(max_length=60, blank=True)
    # What this particular charge is for, when a shipment is billed more than
    # once for the same kind: "container shifting", "demurrage 3 days". A port
    # does not bill once and stop (owner 2026-08-30).
    label = models.CharField(max_length=80, blank=True)
    # The PYR raised to pay this charge; its status is the payment status.
    pyr = models.ForeignKey("Document", on_delete=models.SET_NULL, null=True,
                            blank=True, related_name="shipment_payments")
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # No unique constraint on (shipment, kind). A port bills a container
        # more than once — handling, then shifting, then demurrage while it
        # sits — and each invoice needs its own payment. One row per kind
        # meant the second invoice had nowhere to go (owner 2026-08-30).
        ordering = ["kind", "created_at", "id"]

    def __str__(self):
        return f"{self.kind} on shipment {self.shipment_id}"

    def display_label(self):
        return self.label or self.get_kind_display()

    def resolved_payee(self):
        return self.payee.name if self.payee_id else self.payee_name


class ImportChargeCorrection(models.Model):
    """A proposed correction of an AUTHORISED order's commercial charges
    (discount / supplier freight / misc fee) — e.g. the PI included freight
    but the order was authorised without it (owner 2026-08-10). Purchasing
    proposes with a reason, the Director approves, a Signatory authorises;
    applying updates the order, posts the COMMITTED delta and revises the PO
    while shipments and paid milestones stay untouched."""

    class Status(models.TextChoices):
        PENDING_DIRECTOR = "PENDING_DIRECTOR", "Awaiting Director"
        PENDING_SIGNATORY = "PENDING_SIGNATORY", "Awaiting Signatory"
        APPLIED = "APPLIED", "Applied"
        REJECTED = "REJECTED", "Rejected"

    order = models.ForeignKey(ImportOrder, on_delete=models.CASCADE,
                              related_name="charge_corrections")
    # the proposed values (order currency) — each replaces its field outright
    discount = models.DecimalField(max_digits=14, decimal_places=2, null=True,
                                   blank=True)
    freight_handling = models.DecimalField(max_digits=14, decimal_places=2,
                                           null=True, blank=True)
    misc_fee = models.DecimalField(max_digits=14, decimal_places=2, null=True,
                                   blank=True)
    # Order lines that were really supplier freight typed as items (a common
    # entry mistake). Applying folds each into freight_handling: the line is
    # zeroed (never deleted — COMMITTED postings PROTECT it), its shipment
    # manifest rows are removed, and its ledger value respreads across the
    # goods lines. Blocked once the line is on a received IRN.
    # Two different intents, deliberately separate fields. Folding moves a
    # line's value INTO supplier freight, so the order total is unchanged.
    # Dropping takes the item off the order, so the total falls and the
    # still-movable milestones absorb it — a last-minute deletion after part
    # of the order is already paid (owner 2026-09-02, IPR-017).
    fold_line_ids = models.JSONField(default=list, blank=True)
    drop_line_ids = models.JSONField(default=list, blank=True)
    # Quantity / price amendments, the general case removal is the extreme of
    # (owner 2026-09-02: "should you have allowed price and qty also"). Short
    # supply and a repriced PI are what actually happens most; a removal is
    # just an amendment to nothing. Each entry:
    #   {"line_id": n, "order_qty": "30", "unit_price": "420.38",
    #    "allocations": [{"project_id": n or null, "qty": "18"}, ...]}
    # The split is always re-entered, never inferred: guessing which project
    # loses stock is exactly the kind of silent decision that goes unnoticed.
    line_amendments = models.JSONField(default=list, blank=True)
    # Items the supplier ADDED at shipment — the other half of a last-minute
    # change, and until 2026-09-04 the half with nowhere to go. IPR-026 lost
    # five cordless tools (their batteries could not ship) and gained six
    # corded ones plus two part-quantities the supplier billed at a second
    # price. Without them on the order the shipment cannot be received
    # against it, and the invoice the clearing agent holds does not match the
    # order it clears. Each entry:
    #   {"item_id": n or null, "free_text_desc": "...", "unit": "pcs",
    #    "spec": "", "order_qty": "6", "unit_price": "110.84",
    #    "cost_head_id": n, "remarks": "",
    #    "allocations": [{"project_id": n or null, "qty": "6"}]}
    new_lines = models.JSONField(default=list, blank=True)
    reason = models.TextField()
    status = models.CharField(max_length=17, choices=Status.choices,
                              default=Status.PENDING_DIRECTOR)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    director_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    director_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    reject_reason = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Charge correction on order {self.order_id} ({self.status})"


def shipment_doc_path(instance, filename):
    return (f"import-docs/{instance.shipment.order.document.ref}/"
            f"{instance.doc_type}-{filename}")


class ShipmentDocument(models.Model):
    """A typed shipping document on a shipment (§5.10.7). The completeness
    checklist for clearing looks for the required types."""

    class Type(models.TextChoices):
        BL_AWB = "BL_AWB", "Bill of Lading / AWB"
        PACKING_LIST = "PACKING_LIST", "Packing list"
        COMMERCIAL_INVOICE = "COMMERCIAL_INVOICE", "Commercial invoice"
        COO = "COO", "Certificate of origin"
        INSURANCE = "INSURANCE", "Insurance"
        TEST_CERT = "TEST_CERT", "Test certificate"
        PI = "PI", "Proforma invoice"
        OTHER = "OTHER", "Other"

    shipment = models.ForeignKey(ImportShipment, on_delete=models.CASCADE,
                                 related_name="documents")
    doc_type = models.CharField(max_length=20, choices=Type.choices)
    file = models.FileField(upload_to=shipment_doc_path)
    file_name = models.CharField(max_length=200, blank=True)
    notes = models.CharField(max_length=200, blank=True)
    uploaded_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    uploaded_at = models.DateTimeField(auto_now_add=True)


class ShipmentTracking(models.Model):
    """Live carrier tracking for one shipment (D40/D41). Sits behind the
    TrackingProvider adapter — Planet core only reads normalised TrackingEvents
    off this row. One provider registration per shipment (one credit per B/L).
    """

    class Mode(models.TextChoices):
        SEA = "SEA", "Sea"
        AIR = "AIR", "Air"

    class State(models.TextChoices):
        PENDING = "PENDING_REGISTRATION", "Pending registration"
        ACTIVE = "ACTIVE", "Active"
        ARRIVED = "ARRIVED", "Arrived"
        FAILED = "FAILED", "Failed"
        MANUAL = "MANUAL", "Manual"

    shipment = models.OneToOneField(ImportShipment, on_delete=models.CASCADE,
                                    related_name="tracking")
    mode = models.CharField(max_length=3, choices=Mode.choices,
                            default=Mode.SEA)
    provider = models.CharField(max_length=20, default="shipsgo")
    # what we registered on: SCAC + booking/BL / container (sea) or AWB (air)
    carrier_scac = models.CharField(max_length=8, blank=True)
    tracking_key = models.CharField(max_length=80, blank=True)
    provider_tracking_id = models.CharField(max_length=64, blank=True)
    provider_ref = models.CharField(max_length=128, blank=True)  # our reference
    state = models.CharField(max_length=22, choices=State.choices,
                             default=State.PENDING)
    raw_status = models.CharField(max_length=20, blank=True)   # provider status
    current_eta = models.DateTimeField(null=True, blank=True)
    eta_initial = models.DateTimeField(null=True, blank=True)
    map_url = models.CharField(max_length=300, blank=True)
    last_event_at = models.DateTimeField(null=True, blank=True)
    last_polled_at = models.DateTimeField(null=True, blank=True)
    register_attempts = models.IntegerField(default=0)
    credits_consumed = models.BooleanField(default=False)
    last_error = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Tracking {self.shipment_id} ({self.state})"


class TrackingEvent(models.Model):
    """One normalised movement on a ShipmentTracking. Raw provider payload is
    kept verbatim; only the normalised set surfaces on the stakeholder
    timeline. Idempotent on (tracking, provider_event_id)."""

    class Code(models.TextChoices):
        DEPARTED = "DEPARTED", "Departed origin"
        TRANSSHIPMENT = "TRANSSHIPMENT", "Transshipment"
        ARRIVED = "ARRIVED", "Arrived Malé"
        ETA_UPDATED = "ETA_UPDATED", "ETA updated"
        OTHER = "OTHER", "Other"        # stored, admin-only (raw expander)

    class Source(models.TextChoices):
        WEBHOOK = "WEBHOOK", "Webhook"
        POLL = "POLL", "Poll"
        MANUAL = "MANUAL", "Manual"

    tracking = models.ForeignKey(ShipmentTracking, on_delete=models.CASCADE,
                                 related_name="events")
    code = models.CharField(max_length=16, choices=Code.choices)
    provider_event_code = models.CharField(max_length=16, blank=True)  # DEPA…
    provider_event_id = models.CharField(max_length=120, blank=True)
    description = models.CharField(max_length=200, blank=True)
    location = models.CharField(max_length=120, blank=True)
    vessel_flight = models.CharField(max_length=120, blank=True)
    event_time = models.DateTimeField(null=True, blank=True)
    is_actual = models.BooleanField(default=True)   # ACT vs EST
    eta_at_event = models.DateTimeField(null=True, blank=True)
    source = models.CharField(max_length=8, choices=Source.choices,
                              default=Source.WEBHOOK)
    raw = models.JSONField(default=dict, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["event_time", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tracking", "provider_event_id"],
                condition=models.Q(provider_event_id__gt=""),
                name="uniq_tracking_event"),
        ]


class TrackingCarrier(models.Model):
    """An ocean carrier synced verbatim from the tracking provider's list
    (ShipsGo v2 GET /ocean/carriers). The shipment-form dropdown reads this
    table; registration submits the SCAC. Never hand-edited — the daily sync is
    the source of truth, so a name/SCAC always matches the provider exactly."""

    provider = models.CharField(max_length=20, default="shipsgo")
    scac = models.CharField(max_length=8)
    name = models.CharField(max_length=120)
    status = models.CharField(max_length=10, default="ACTIVE")  # ACTIVE/PASSIVE
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["provider", "scac"],
                                    name="uniq_carrier_scac"),
        ]

    def __str__(self):
        return f"{self.name} ({self.scac})"


class ImportReceipt(models.Model):
    """IRN header (§5.10.8) — one per IRN document. Counts a shipment against
    its order at the HO store; posting creates stock lots at landed cost."""

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="import_receipt")
    shipment = models.ForeignKey(ImportShipment, on_delete=models.PROTECT,
                                 related_name="receipts")
    location = models.CharField(max_length=60, blank=True)  # store location
    notes = models.TextField(blank=True)

    @property
    def order(self):
        return self.shipment.order


class ImportReceiptLine(models.Model):
    receipt = models.ForeignKey(ImportReceipt, on_delete=models.CASCADE,
                                related_name="lines")
    ipr_line = models.ForeignKey(ImportOrderLine, on_delete=models.PROTECT,
                                 related_name="receipt_lines")
    expected_qty = models.DecimalField(max_digits=12, decimal_places=2)
    received_qty = models.DecimalField(max_digits=12, decimal_places=2,
                                       null=True, blank=True)
    damaged_qty = models.DecimalField(max_digits=12, decimal_places=2,
                                      null=True, blank=True)
    condition_note = models.TextField(blank=True)

    @property
    def variance(self):
        from decimal import Decimal
        return (self.received_qty or Decimal("0")) - (self.expected_qty
                                                      or Decimal("0"))


class StockLot(models.Model):
    """A valued lot of imported stock in the HO store (§6D.1). Created by an
    IRN at unit landed cost; reserved to a project (from the IPR allocation) or
    general company stock. Stock is a company asset, not project cost — it
    becomes project cost only when issued to site and received (GRN, P1B-f)."""

    item = models.ForeignKey(Item, on_delete=models.PROTECT, null=True,
                             blank=True, related_name="stock_lots")
    free_text_desc = models.TextField(blank=True)
    unit = models.CharField(max_length=10, blank=True)
    # Import-received lots carry their source; opening/manual stock has none.
    source_receipt = models.ForeignKey(ImportReceipt, on_delete=models.PROTECT,
                                        null=True, blank=True,
                                        related_name="lots")
    source_ipr_line = models.ForeignKey(ImportOrderLine,
                                        on_delete=models.PROTECT, null=True,
                                        blank=True, related_name="+")
    # provenance for non-import lots, e.g. "Opening stock" + a note/ref
    origin_note = models.CharField(max_length=120, blank=True)
    # reserved to a trading order: a customer's goods, never issued to a site
    trading_order = models.ForeignKey("TradingOrder", on_delete=models.PROTECT,
                                      null=True, blank=True, related_name="lots")
    # reserved to a project (committed exposure) or null = general stock
    project = models.ForeignKey("Project", on_delete=models.PROTECT, null=True,
                                blank=True, related_name="stock_lots")
    qty_received = models.DecimalField(max_digits=12, decimal_places=2)
    qty_on_hand = models.DecimalField(max_digits=12, decimal_places=2)
    # Issued to a site but not yet received there (§6D.3) — left the store,
    # still a company asset until the site GRN turns it into project cost.
    qty_in_transit = models.DecimalField(max_digits=12, decimal_places=2,
                                         default=0)
    unit_landed_cost = models.DecimalField(max_digits=16, decimal_places=4)
    location = models.CharField(max_length=60, blank=True)
    received_date = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-received_date", "id"]

    @property
    def description(self):
        return self.item.description if self.item_id else self.free_text_desc

    @property
    def source_ref(self):
        """The IRN that brought it in, or a label for opening/manual stock."""
        if self.source_receipt_id:
            return self.source_receipt.document.ref
        return self.origin_note or "Opening stock"

    @property
    def value_on_hand(self):
        return (self.qty_on_hand or 0) * (self.unit_landed_cost or 0)


class StoreIssue(models.Model):
    """SIN typed header (§6D.3) — one row per SIN document. Issues store stock
    to a site (optionally reserved to a project); the value moves from the
    store to *in transit to site*, becoming project cost only at the site
    GRN (§5.10.11, INCURRED at landed cost)."""

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="store_issue")
    to_site = models.ForeignKey(Site, on_delete=models.PROTECT,
                                related_name="store_issues")
    to_project = models.ForeignKey("Project", on_delete=models.PROTECT,
                                   null=True, blank=True,
                                   related_name="store_issues")
    notes = models.TextField(blank=True)
    issued_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="+")
    issued_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"SIN {self.document.ref}"


class StoreIssueLine(models.Model):
    """One lot drawn on a SIN: the source lot, the quantity issued, and the
    unit landed cost snapshot (the value that will INCURRED at the site GRN)."""

    issue = models.ForeignKey(StoreIssue, on_delete=models.CASCADE,
                              related_name="lines")
    lot = models.ForeignKey(StockLot, on_delete=models.PROTECT,
                            related_name="issue_lines")
    qty = models.DecimalField(max_digits=12, decimal_places=2)
    unit_landed_cost = models.DecimalField(max_digits=16, decimal_places=4)
    # How much has been received at site (via a GRN or a direct SIN receipt) —
    # the single guard against posting the cost twice (P1B-f3).
    received_qty = models.DecimalField(max_digits=12, decimal_places=2,
                                       default=0)

    @property
    def value(self):
        return (self.qty or 0) * (self.unit_landed_cost or 0)


def quotation_path(instance, filename):
    # Key by the quotation's own id, not just the supplier: two quotes from the
    # same supplier on one PR with the same filename would otherwise map to the
    # same S3 key and (file_overwrite=True) clobber each other — both then show
    # the one surviving file. pk is set (the file is uploaded after the
    # quotation is created).
    return (f"quotations/{instance.document.ref}/"
            f"q{instance.pk}-{instance.supplier_id}-{filename}")


class Quotation(models.Model):
    """A supplier's quotation captured against a PR, in the supplier's own
    wording; lines are matched manually to MR lines (R2)."""

    document = models.ForeignKey(  # the PR
        Document, on_delete=models.PROTECT, related_name="quotations"
    )
    supplier = models.ForeignKey(
        Supplier, on_delete=models.PROTECT, related_name="quotations"
    )
    quote_ref = models.TextField(blank=True)
    quote_date = models.DateField(null=True, blank=True)
    valid_until = models.DateField(null=True, blank=True)
    payment_terms = models.TextField(blank=True)
    # An advance paid to place or hold the order, as a share of the awarded
    # value. The balance follows the terms: on Cash it is paid before the
    # goods are collected, on Credit it is owed on the supplier's credit
    # period (owner 2026-10-04).
    advance_percent = models.DecimalField(max_digits=5, decimal_places=2,
                                          null=True, blank=True)
    # A supplier's discount, as a % or a lump sum — one or the other (owner
    # 2026-11-01). It comes off the awarded goods before GST, so GST is on
    # what is actually paid; a lump sum on a quote only partly awarded is
    # shared out in proportion (procurement.quotation_discount).
    discount_percent = models.DecimalField(max_digits=5, decimal_places=2,
                                           null=True, blank=True)
    discount_amount = models.DecimalField(max_digits=14, decimal_places=2,
                                          null=True, blank=True)
    # This supplier charges GST — off for unregistered vendors (owner
    # 2026-07-13). Applied at the company rate on the awarded net.
    gst_applicable = models.BooleanField(default=True)
    # Some local suppliers quote in dollars (owner 2026-10-25). The quote's
    # currency rides the PR vendor row, the order, the payable and the
    # voucher; the cost ledger keeps it in that currency.
    currency = models.CharField(max_length=3, default="MVR")
    notes = models.TextField(blank=True)
    file = models.FileField(upload_to=quotation_path, null=True, blank=True)
    # the MR's request for quotation this quote answers, when picked from it
    rfq = models.ForeignKey("MrRfq", on_delete=models.SET_NULL, null=True,
                            blank=True, related_name="quotations")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]


def mr_rfq_quote_path(instance, filename):
    import uuid
    return f"rfq-quotes/{instance.ref}/{uuid.uuid4().hex[:8]}-{filename}"


class MrRfq(models.Model):
    """A request for quotation sent to one supplier for items of an MR
    (owner 2026-10-13). Local purchasing asks before it buys: the RFQ is kept
    on the MR's history, the supplier's quote is uploaded against it, and
    when the PR is prepared Purchasing picks the quote from here instead of
    typing it in again."""
    mr = models.ForeignKey(Document, on_delete=models.CASCADE,
                           related_name="rfqs")
    ref = models.CharField(max_length=24, unique=True)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT,
                                 related_name="rfqs")
    remark = models.TextField(blank=True)        # for the supplier, printed
    created_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    # the supplier's answer
    quote_file = models.FileField(upload_to=mr_rfq_quote_path, null=True,
                                  blank=True)
    quote_ref = models.TextField(blank=True)
    quote_date = models.DateField(null=True, blank=True)
    received_by = models.ForeignKey(User, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name="+")
    received_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class MrRfqLine(models.Model):
    rfq = models.ForeignKey(MrRfq, on_delete=models.CASCADE,
                            related_name="lines")
    mr_line = models.ForeignKey("DocumentLine", on_delete=models.PROTECT,
                                related_name="rfq_lines")
    qty = models.DecimalField(max_digits=12, decimal_places=2, null=True,
                              blank=True)        # as asked, at the time

    class Meta:
        ordering = ["id"]


class QuotationLine(models.Model):
    quotation = models.ForeignKey(
        Quotation, on_delete=models.CASCADE, related_name="lines"
    )
    line_no = models.IntegerField()
    supplier_desc = models.TextField()  # the supplier's wording, verbatim
    unit = models.CharField(max_length=20, blank=True)
    qty = models.DecimalField(max_digits=12, decimal_places=2,
                              null=True, blank=True)
    rate = models.DecimalField(max_digits=14, decimal_places=2,
                               null=True, blank=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2,
                                 null=True, blank=True)
    mr_line = models.ForeignKey(  # the manual match (R2)
        DocumentLine, on_delete=models.PROTECT, null=True, blank=True,
        related_name="quote_matches",
    )
    awarded = models.BooleanField(default=False)
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["line_no"]


# ===== Employees & timesheets (spec §6A, design §2) =====


class EmployeeQuerySet(models.QuerySet):
    def payroll_eligible(self):
        """Only DIRECT employees may ever enter payroll (D-b). Subcontract
        workers are excluded here, at the query level — not by UI hiding — so a
        payroll run is structurally incapable of including one."""
        return self.filter(engagement_type="DIRECT")

    def hr_managed(self):
        """HR owns direct employees only; subcontract workers are absent from
        every HR/Payroll module view (not greyed)."""
        return self.filter(engagement_type="DIRECT")


def passport_holder(passport_no, exclude_pk=None):
    """The employee already holding this passport, if any.

    One passport, one record. The check lives here rather than in a form
    because four different paths create employees — the HR screen, the site's
    own hire batch, subcontractor workers and the onboarding handover — and
    only the first of them was ever checking (owner 2026-08-16).
    """
    pno = (passport_no or "").strip()
    if not pno:
        return None
    qs = Employee.objects.filter(passport_no__iexact=pno)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return qs.first()


class Employee(models.Model):
    """Employee database, maintained by HO HR/Payroll (+Admin). Employees
    are NOT app users (spec §6A.1). passport_no and basic_pay are sensitive:
    HR/Admin only — API-gated, never in site-level exports or logs.

    Direct employees are on payroll; subcontract workers (engagement_type
    SUBCONTRACT) are full site-workforce members for attendance and DPR
    manpower but a complete stranger to payroll (subcontractor module)."""

    class Engagement(models.TextChoices):
        DIRECT = "DIRECT", "Direct (payroll)"
        SUBCONTRACT = "SUBCONTRACT", "Subcontract"

    objects = EmployeeQuerySet.as_manager()

    emp_no = models.CharField(max_length=10, unique=True)  # EMP-0231, server-issued
    full_name = models.TextField()
    photo = models.FileField(upload_to="employees/", null=True, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=10, blank=True)   # Male / Female
    marital_status = models.CharField(max_length=10, blank=True)  # Single/Married
    passport_no = models.TextField(blank=True)          # sensitive
    passport_expiry = models.DateField(null=True, blank=True)
    nationality = models.TextField(blank=True)
    # The language his forms print in beside English — warnings, inductions,
    # PPE sheets (owner 2026-10-26, HSE forms brief C.5). Blank = English.
    preferred_language = models.CharField(max_length=2, blank=True)
    job_category = models.ForeignKey(  # company-wide DPR list (spec §6A.1)
        ManpowerCategory, on_delete=models.PROTECT, null=True, blank=True,
        related_name="employees",
    )
    basic_pay = models.DecimalField(max_digits=12, decimal_places=2,  # sensitive
                                    null=True, blank=True)
    currency = models.CharField(max_length=3, default="MVR")  # MVR / USD
    # A group of workers are paid their attendance-based BASIC in USD while the
    # rest of their pay (OT, allowances, deductions) stays MVR with their site
    # team. When set (>0), the worker's basic runs on the combined USD run and
    # their site MVR line carries no basic (owner 2026-08-06).
    usd_basic_pay = models.DecimalField(max_digits=12, decimal_places=2,
                                        null=True, blank=True)  # sensitive
    # The man's job title as the client should read it — "Site Engineer",
    # "Steel Fixer" — typed by HR, printed on the client's attendance record
    # (owner 2026-09-03). Blank falls back to the category name.
    job_title = models.CharField(max_length=80, blank=True)
    # NULL = inherit the category's OT default; True/False overrides per worker
    ot_applies = models.BooleanField(null=True, blank=True)

    class EmploymentType(models.TextChoices):
        PERMANENT = "PERMANENT", "Permanent"    # on the company work permit
        CONTRACT = "CONTRACT", "Contract"       # temporary hire, no permit

    # Permanent workers (local or foreign) are on the company work permit and
    # get expiry tracking; contract workers are temporary and are not.
    employment_type = models.CharField(
        max_length=10, choices=EmploymentType.choices,
        default=EmploymentType.PERMANENT)
    work_permit_no = models.TextField(blank=True)
    work_permit_expiry = models.DateField(null=True, blank=True)
    # Immigration expiries + visa reference from the govt work-permit report,
    # mirrored so Planet tallies with it (owner 2026-08-06).
    work_visa_number = models.TextField(blank=True)
    medical_expiry = models.DateField(null=True, blank=True)
    insurance_expiry = models.DateField(null=True, blank=True)
    emergency_contact = models.TextField(blank=True)
    # Health profile (SOP-HR-04, owner 2026-10-10). Read and written only
    # through the health log — HR, the Director, Admin and the site's own PM —
    # never on the employee serializer, the portal or audit detail.
    blood_group = models.CharField(max_length=5, blank=True)
    medical_conditions = models.TextField(blank=True)
    allergies = models.TextField(blank=True)
    medication = models.TextField(blank=True)
    # Where the money goes. USD salaries are transferred to each person's own
    # account rather than paid out as one lump, so Finance needs the account
    # per employee to raise the transfer (owner 2026-09-10). Visible to the
    # pay roles only, and kept out of audit detail, like basic pay.
    bank_name = models.CharField(max_length=120, blank=True)
    bank_branch = models.CharField(max_length=120, blank=True)
    bank_account_name = models.CharField(max_length=140, blank=True)
    bank_account_no = models.CharField(max_length=60, blank=True)
    bank_swift = models.CharField(max_length=40, blank=True)   # overseas only
    join_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)  # deactivate, never delete
    # When they actually stopped working, and why. Demobilisation used to
    # record neither: it flipped is_active and closed allocations at
    # date.today(), so a batch approved five days late paid five days too
    # many. VKR's 20 August leavers were recorded on the 29th with a real
    # last day of the 24th (owner 2026-08-30).
    left_on = models.DateField(null=True, blank=True)
    left_reason = models.CharField(max_length=200, blank=True)
    # Workforce classification (subcontractor module). DIRECT = payroll worker;
    # SUBCONTRACT = engaged through a Subcontractor, payroll-excluded, no pay
    # fields. Never renders on client-facing documents (D-a).
    engagement_type = models.CharField(
        max_length=12, choices=Engagement.choices, default=Engagement.DIRECT)
    subcontractor = models.ForeignKey(
        "Subcontractor", on_delete=models.PROTECT, null=True, blank=True,
        related_name="workers")
    # A newly-added subcontract worker awaits PM approval; until then is_active
    # is False so it stays out of every attendance roster + manpower count.
    sub_pending = models.BooleanField(default=False)
    # The agreed monthly figure for a gang worker under a day-work agreement.
    # Men in one category are paid differently — Ocean Nautica's carpenters
    # range 5,397 to 15,000 — so a rate per category was the wrong shape;
    # the day rate is this ÷ the agreement's divisor (owner 2026-09-12).
    # Not basic_pay: he is not on our payroll and never will be through this.
    sub_monthly_rate = models.DecimalField(max_digits=12, decimal_places=2,
                                           null=True, blank=True)
    # A site-added DIRECT hire awaits PM→Director approval; is_active is False
    # (so it's out of every attendance + payroll query) until the Director
    # approves it (site-worker-management tool).
    hire_pending = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        """Refuse a passport already on somebody else's record.

        The last place every path meets. Sites hire their own crews, HR
        onboards expats, subcontractors bring workers and HR keys people in
        directly — and a duplicate is invisible afterwards: it reads as a new
        man with no history, which is how one worker ended up on a payroll run
        twice (owner 2026-08-16).

        Only fires when the number is being set or changed, so the duplicates
        already on file can still be edited and merged. Set
        `_allow_duplicate_passport` on the instance when it is the OTHER
        record that carries the bad number.
        """
        from django.core.exceptions import ValidationError

        pno = (self.passport_no or "").strip()
        if pno and not getattr(self, "_allow_duplicate_passport", False):
            was = (Employee.objects.filter(pk=self.pk)
                   .values_list("passport_no", flat=True).first()
                   if self.pk else None)
            if (was or "").strip().upper() != pno.upper():
                other = passport_holder(pno, exclude_pk=self.pk)
                if other is not None:
                    raise ValidationError(
                        f"Passport {pno} is already on {other.emp_no} "
                        f"{other.full_name}. If this is the same person, use "
                        f"that record so their history stays with them.")
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.emp_no} — {self.full_name}"

    @property
    def is_subcontract(self):
        return self.engagement_type == self.Engagement.SUBCONTRACT

    def current_site_id(self):
        row = self.site_allocations.filter(to_date__isnull=True).first()
        return row.site_id if row else None

    def ot_rate(self, currency=None):
        """The OT rate that applies to this worker (0 if none / not eligible):
        the category+currency rate from the OT master, gated by the per-worker
        override which falls back to the category default.

        `currency` asks for the rate in a currency other than the worker's own.
        A USD-salaried man's overtime is worked alongside the rufiyaa crew and
        paid with them, on the rufiyaa rate for his category (owner
        2026-09-05)."""
        if not self.job_category_id:
            return Decimal("0")
        rate = OvertimeRate.objects.filter(
            category_id=self.job_category_id,
            currency=currency or self.currency).first()
        if rate is None:
            return Decimal("0")
        applies = self.ot_applies
        if applies is None:
            applies = rate.applies_by_default
        return rate.rate_per_hour if applies else Decimal("0")

    def ot_terms(self):
        """(rate, currency) the man's overtime is actually paid at — what
        every screen should show and cost. A USD-salaried man (not split-pay)
        is paid his overtime in rufiyaa on his site's run at his category's
        MVR rate (owner 2026-09-05), so asking for his own-currency rate
        showed "no overtime" for someone who is paid it."""
        own = self.currency or "MVR"
        split = bool(self.usd_basic_pay and self.usd_basic_pay > 0
                     and self.employment_type == "PERMANENT")
        if own == "USD" and not split:
            return self.ot_rate("MVR"), "MVR"
        return self.ot_rate(), own


class Subcontractor(models.Model):
    """A gang/company engaged at a site on an internal contract (subcontractor
    module, D-4). Site-managed — created by the site's SA/SE, activated by
    PM→Director; HR/HO have no management role. Not a system user. Its workers
    are Employees with engagement_type SUBCONTRACT; its cost enters projects via
    Subcontract Valuation Certificates, never payroll."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"            # created by site, not submitted
        PM_APPROVED = "PM_APPROVED", "PM approved"   # awaiting Director
        APPROVED = "APPROVED", "Approved"   # Director approved — SCAs allowed
        ACTIVE = "ACTIVE", "Active"
        SUSPENDED = "SUSPENDED", "Suspended"
        CLOSED = "CLOSED", "Closed"

    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="subcontractors")
    name = models.CharField(max_length=160)             # company / gang name
    registration_no = models.CharField(max_length=60, blank=True)
    address = models.TextField(blank=True)               # for the SCA parties block
    contact_person = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    # The person who signs agreements for the subcontractor (+ their title).
    signatory_name = models.CharField(max_length=120, blank=True)
    signatory_title = models.CharField(max_length=120, blank=True)
    bank_details = models.TextField(blank=True)          # PYR/PV payee
    # Whether this company charges GST. Prefills an agreement's rate; the
    # agreement is what the money is actually computed from.
    gst_registered = models.BooleanField(default=False)
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.DRAFT)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.site.code})"

    @property
    def can_raise_sca(self):
        return self.status in (self.Status.APPROVED, self.Status.ACTIVE)


class SubcontractAgreement(models.Model):
    """SCA typed header — one per SCA document (doc_type SCA), the way
    ImportOrder heads an IPR. The priced scope a subcontractor is engaged on;
    approved PM→Director, after which its work is valued via SVCs. No retention
    (owner). Cost enters projects only through valuations, never here."""

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="subcontract_agreement")
    subcontractor = models.ForeignKey(Subcontractor, on_delete=models.PROTECT,
                                      related_name="agreements")
    project = models.ForeignKey("Project", on_delete=models.PROTECT, null=True,
                                blank=True, related_name="+")
    title = models.CharField(max_length=200)
    currency = models.CharField(max_length=3, default="MVR")
    start_date = models.DateField(null=True, blank=True)     # commencement
    end_date = models.DateField(null=True, blank=True)       # completion
    # Free-text scope narrative for Annexure A (priced lines below = Annexure B).
    scope_of_work = models.TextField(blank=True)
    # How the work is valued. MEASURED prices a scope of work by quantity —
    # the original and still the default. DAYWORK hires labour by the man-day
    # at agreed category rates and charges a markup, valued off the site
    # attendance register at month end (owner 2026-09-10). One basis per
    # agreement: a gang doing both signs two, which is how it is contracted
    # anyway and keeps each certificate reading as one thing.
    basis = models.CharField(max_length=10, default="MEASURED",
                             choices=[("MEASURED", "Measured work"),
                                      ("DAYWORK", "Day work (labour supply)")])
    # The subcontractor's fee on ALL the labour they supply — day rates,
    # overtime and Fridays alike (owner 2026-09-12, from their own sheet:
    # 25/hr becomes 30, 300 a Friday becomes 360).
    markup_percent = models.DecimalField(max_digits=5, decimal_places=2,
                                         default=Decimal("0"))
    # Day work is priced per MAN, not per category: his monthly figure sits
    # on his record and his day rate is that ÷ this divisor. What is common
    # to the whole gang sits here — the hourly rate for extra hours and the
    # flat rate a Friday worked earns regardless of the man's salary.
    day_rate_divisor = models.PositiveSmallIntegerField(default=30)
    ot_rate_per_hour = models.DecimalField(max_digits=10, decimal_places=2,
                                           default=Decimal("0"))
    friday_rate_per_day = models.DecimalField(max_digits=12, decimal_places=2,
                                              default=Decimal("0"))
    # Commercial terms for the agreement document + SVC valuations.
    advance_percent = models.DecimalField(max_digits=5, decimal_places=2,
                                          default=0)   # of price, on signing
    # Optional retention (owner 2026-08-02): 0 = no retention, clause omitted.
    retention_percent = models.DecimalField(max_digits=5, decimal_places=2,
                                            default=0)
    # A GST-registered subcontractor charges it on every certificate, and it
    # is recoverable input tax to us — the same treatment a local purchase
    # gets. 0 = unregistered, which most gangs are (owner 2026-09-09).
    gst_percent = models.DecimalField(max_digits=5, decimal_places=2,
                                      default=0)
    payment_days = models.PositiveIntegerField(null=True, blank=True)  # to pay
    ld_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True,
                                    blank=True)   # liquidated damages per day
    ld_cap_percent = models.DecimalField(max_digits=5, decimal_places=2,
                                         null=True, blank=True)  # LD cap
    # Who signs for the Contractor on THIS agreement (may vary by agreement).
    contractor_signatory_name = models.CharField(max_length=120, blank=True)
    contractor_signatory_title = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)

    def __str__(self):
        return f"SCA {self.document.ref}"

    @property
    def value(self):
        from decimal import Decimal
        return sum((i.amount for i in self.items.all()), Decimal("0"))


class SubcontractScopeItem(models.Model):
    """One priced line of an SCA's scope — qty × the agreed rate. A heading row
    (is_heading) is a section title/preamble carrying no money."""

    agreement = models.ForeignKey(SubcontractAgreement,
                                  on_delete=models.CASCADE, related_name="items")
    sort_order = models.IntegerField(default=0)
    section = models.CharField(max_length=120, blank=True)      # bill / trade
    item_code = models.CharField(max_length=30, blank=True)
    description = models.TextField(blank=True)
    unit = models.CharField(max_length=20, blank=True)
    qty = models.DecimalField(max_digits=14, decimal_places=3, null=True,
                              blank=True)
    rate = models.DecimalField(max_digits=14, decimal_places=2, null=True,
                               blank=True)
    is_heading = models.BooleanField(default=False)

    class Meta:
        ordering = ["sort_order", "id"]

    @property
    def amount(self):
        from decimal import Decimal
        if self.is_heading:
            return Decimal("0")
        return (self.qty or Decimal("0")) * (self.rate or Decimal("0"))


class SubcontractValuation(models.Model):
    """SVC — an interim valuation of a subcontractor's work under an APPROVED
    agreement. Mirrors a client progress claim but pays the subcontractor:
    value work to date per scope line, recover the advance pro-rata, apply
    optional retention and any deductions, and pay the balance. Valuations
    chain by seq — each carries the cumulative forward and pays this cumulative
    less the previous. A Document subtype (doc_type SVC) so it rides the
    approval chain, mobile queue and cost hook. No GST (money OUT to a sub)."""

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="subcontract_valuation")
    agreement = models.ForeignKey(SubcontractAgreement, on_delete=models.PROTECT,
                                  related_name="valuations")
    seq = models.IntegerField(default=1)
    previous = models.ForeignKey("self", on_delete=models.SET_NULL, null=True,
                                 blank=True, related_name="+")
    work_done_upto = models.DateField(null=True, blank=True)
    # Day work values a PERIOD, not a quantity: the month whose attendance it
    # certifies. Periods may not overlap an already-certified valuation on the
    # same agreement, so a man-day is charged once (owner 2026-09-10).
    period_from = models.DateField(null=True, blank=True)
    period_to = models.DateField(null=True, blank=True)
    # Terms snapshotted from the SCA at creation so a certified SVC never shifts.
    advance_percent = models.DecimalField(max_digits=5, decimal_places=2,
                                          default=0)
    retention_percent = models.DecimalField(max_digits=5, decimal_places=2,
                                            default=0)
    markup_percent = models.DecimalField(max_digits=5, decimal_places=2,
                                         default=0)
    # Cumulative deductions to date and a one-off +/- adjustment this period.
    deductions = models.DecimalField(max_digits=16, decimal_places=3, default=0)
    adjustment = models.DecimalField(max_digits=16, decimal_places=3, default=0)
    note = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    authorised_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"SVC {self.document.ref}"


class SubcontractWorkerDay(models.Model):
    """One man on a day-work valuation: what he worked, and at what rate.

    Read off the site attendance register when the valuation is generated and
    then STORED — attendance is the evidence, not the ledger. A late edit to a
    July mark must not quietly rewrite a certificate signed in August; if the
    register really has changed, HR refreshes the valuation, which knocks it
    back to draft so no sign-off outlives its numbers. The rates are stored
    for the same reason: renegotiating a day rate must not rewrite what was
    already certified (owner 2026-09-10).

    Money is derived from these inputs, never stored, so the screen, the
    certificate and the payable can never disagree.
    """

    valuation = models.ForeignKey(SubcontractValuation,
                                  on_delete=models.CASCADE,
                                  related_name="worker_days")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT,
                                 related_name="+")
    job_category = models.ForeignKey("ManpowerCategory",
                                     on_delete=models.PROTECT, null=True,
                                     blank=True, related_name="+")
    days = models.DecimalField(max_digits=6, decimal_places=1,
                               default=Decimal("0"))   # weekdays: present 1, half 0.5
    friday_days = models.DecimalField(max_digits=6, decimal_places=1,
                                      default=Decimal("0"))
    ot_hours = models.DecimalField(max_digits=7, decimal_places=2,
                                   default=Decimal("0"))   # PM-approved only
    # Extra hours on the register the PM has not yet decided on. They are
    # worth nothing here, but they hold the certificate: a period is valued
    # once, so dropping them silently would lose them for good.
    ot_hours_pending = models.DecimalField(max_digits=7, decimal_places=2,
                                           default=Decimal("0"))
    # Snapshots of what he was priced at when the register was read.
    monthly_rate = models.DecimalField(max_digits=12, decimal_places=2,
                                       null=True, blank=True)
    rate_per_day = models.DecimalField(max_digits=12, decimal_places=2,
                                       default=Decimal("0"))
    friday_rate_per_day = models.DecimalField(max_digits=12, decimal_places=2,
                                              default=Decimal("0"))
    ot_rate_per_hour = models.DecimalField(max_digits=10, decimal_places=2,
                                           default=Decimal("0"))

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["valuation", "employee"],
                                    name="uniq_svc_worker_day")
        ]
        ordering = ["job_category__sort_order", "employee__emp_no"]

    @property
    def day_value(self):
        return (self.days or Decimal("0")) * (self.rate_per_day
                                              or Decimal("0"))

    @property
    def friday_value(self):
        return (self.friday_days or Decimal("0")) * (self.friday_rate_per_day
                                                     or Decimal("0"))

    @property
    def ot_value(self):
        return (self.ot_hours or Decimal("0")) * (self.ot_rate_per_hour
                                                  or Decimal("0"))

    @property
    def amount(self):
        """Before markup — the markup is the gang's, applied to the total."""
        return self.day_value + self.friday_value + self.ot_value

    @property
    def priced(self):
        """A man with no monthly rate on his record cannot be valued. He is
        shown, at zero, and blocks certification — valuing him silently at
        nothing is how a gang goes unpaid for a month."""
        return bool(self.rate_per_day)


class SubcontractValuationItem(models.Model):
    """One valued scope line of an SVC — the cumulative quantity of that scope
    item completed to date. This-period = cumulative − the previous SVC's, and
    the rate is read live from the scope item (locked once the SCA is approved).
    """

    valuation = models.ForeignKey(SubcontractValuation,
                                  on_delete=models.CASCADE, related_name="items")
    scope_item = models.ForeignKey(SubcontractScopeItem,
                                   on_delete=models.PROTECT, related_name="+")
    cumulative_qty = models.DecimalField(max_digits=14, decimal_places=3,
                                         default=0)

    class Meta:
        ordering = ["scope_item__sort_order", "id"]


class SiteShift(models.Model):
    """A named working window on a shift site (owner 2026-08-25): Morning /
    Afternoon / Night, each with its own start, end and OT threshold. end <=
    start means the shift runs past midnight; such a day belongs to the date
    the shift STARTS. A site with no shifts keeps its single schedule."""

    site = models.ForeignKey(Site, on_delete=models.CASCADE,
                             related_name="shifts")
    name = models.CharField(max_length=40)
    start = models.TimeField()
    end = models.TimeField()
    # OT counts from here; blank = from the shift's end.
    ot_counts_from = models.TimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["start", "id"]

    @property
    def overnight(self):
        return self.end <= self.start

    def __str__(self):
        return f"{self.site.code} {self.name}"


class EmployeeShiftAssignment(models.Model):
    """Who works which shift, date-scoped like site allocations — stable
    assignments the site team moves when needed; payroll and audits can
    always answer 'what shift was he on that day'. A worker with no open
    assignment simply follows the site's normal hours (mixed staff, owner
    2026-08-25)."""

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE,
                                 related_name="shift_assignments")
    shift = models.ForeignKey(SiteShift, on_delete=models.PROTECT,
                              related_name="assignments")
    from_date = models.DateField()
    to_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-from_date", "-id"]


class EmployeeSiteAllocation(models.Model):
    """Transfer history — payroll must know where each person worked and
    when (spec §6A.1)."""

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT,
                                 related_name="site_allocations")
    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="employee_allocations")
    from_date = models.DateField()
    to_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-from_date"]


class WorkerChangeRequest(models.Model):
    """A BATCH of site-driven changes to a site's DIRECT (salaried) workforce,
    held for approval because salary is involved (site-worker-management tool).
    Approvers act on the whole batch at once (owner: individual approvals would
    swamp them). One kind per batch; the workers are `WorkerChangeItem` lines.

    ADD:      the SA/SE enters new hires (incl. salary); each Employee is
              created inactive+hire_pending and goes live only on Director
              approval. Chain: SUBMITTED → PM_APPROVED → APPROVED (PM, Director).
    REMOVE:   deactivate the workers. Chain: SUBMITTED → APPROVED (site PM).
    TRANSFER: move the workers to `to_site`. Chain: SUBMITTED → APPROVED (PM);
              on approval each open allocation closes and one opens at to_site.
    """

    class Kind(models.TextChoices):
        ADD = "ADD", "Add workers"
        REMOVE = "REMOVE", "Remove workers"
        TRANSFER = "TRANSFER", "Transfer workers"

    class Status(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Submitted"
        PM_APPROVED = "PM_APPROVED", "PM approved"      # ADD only, awaiting Dir
        APPROVED = "APPROVED", "Approved"
        RETURNED = "RETURNED", "Returned"
        REJECTED = "REJECTED", "Rejected"
        CANCELLED = "CANCELLED", "Cancelled"

    kind = models.CharField(max_length=10, choices=Kind.choices)
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.SUBMITTED)
    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="worker_requests")     # home site
    to_site = models.ForeignKey(Site, on_delete=models.PROTECT, null=True,
                                blank=True, related_name="+")    # transfer dest
    reason = models.TextField(blank=True)
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                     blank=True, related_name="+")
    decided_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.kind} ×{self.items.count()} ({self.status})"

    @property
    def is_open(self):
        return self.status in (self.Status.SUBMITTED, self.Status.PM_APPROVED,
                               self.Status.RETURNED)

    @property
    def worker_count(self):
        return self.items.count()


class WorkerChangeItem(models.Model):
    """One worker within a WorkerChangeRequest batch."""

    request = models.ForeignKey(WorkerChangeRequest, on_delete=models.CASCADE,
                                related_name="items")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT,
                                 related_name="change_items")
    # an ADD that brings back a man who left, on his own record (owner
    # 2026-10-21) — not a new employee
    is_rehire = models.BooleanField(default=False)

    class Meta:
        ordering = ["id"]


class SalaryRevision(models.Model):
    """A site PM's performance-based revision of a DIRECT worker's category +
    salary, subject to Director approval. New hires start on an agreed salary
    for a skill; if they don't measure up the PM re-grades them. Once approved,
    the new figures apply to the WHOLE month it was initiated — payroll
    snapshots salary per month, so an existing draft line for that month is
    re-synced to the new pay (owner 2026-07-25)."""

    class Status(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Awaiting PM"
        PM_APPROVED = "PM_APPROVED", "Awaiting Director"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        RETURNED = "RETURNED", "Returned"

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE,
                                 related_name="salary_revisions")
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="+")
    from_category = models.ForeignKey(ManpowerCategory, on_delete=models.PROTECT,
                                      null=True, blank=True, related_name="+")
    to_category = models.ForeignKey(ManpowerCategory, on_delete=models.PROTECT,
                                    null=True, blank=True, related_name="+")
    from_basic_pay = models.DecimalField(max_digits=12, decimal_places=2,
                                         null=True, blank=True)
    to_basic_pay = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="MVR")
    effective_month = models.DateField()          # 1st of the month it applies
    reason = models.TextField(blank=True)          # performance note
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.SUBMITTED)
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                     related_name="+")
    requested_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-requested_at"]

    @property
    def is_open(self):
        return self.status in (self.Status.SUBMITTED, self.Status.PM_APPROVED,
                               self.Status.RETURNED)


class OnboardingCase(models.Model):
    """The typed sidecar on an OBR (onboarding request) Document — an expat
    recruitment/visa/mobilisation case. PM/HR raise it, the Director (PD) is the
    single approval gate, HR processes the visa/permit stages, and on completion
    it hands the person to the Employee DB as a DIRECT hire (onboarding module,
    owner 2026-07-20). Candidate/passport fields are sensitive: HR / PD / the
    destination-site PM only."""

    class Route(models.TextChoices):
        WP = "WP", "Work permit (standard)"
        BV = "BV", "Business visa (urgent)"

    class Category(models.TextChoices):
        SKILLED = "SKILLED", "Skilled"
        UNSKILLED = "UNSKILLED", "Unskilled"
        STAFF = "STAFF", "Staff"

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    primary_key=True, related_name="onboarding")
    # --- candidate (sensitive) ---
    full_name = models.TextField()
    nationality = models.TextField(blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=10, blank=True)
    marital_status = models.CharField(max_length=10, blank=True)  # Single/Married
    passport_no = models.TextField(blank=True)
    old_passport_no = models.TextField(blank=True)   # prior passport (IM30 form)
    passport_expiry = models.DateField(null=True, blank=True)
    category = models.CharField(max_length=10, choices=Category.choices,
                                blank=True)
    trade_designation = models.TextField(blank=True)   # job title / occupation
    job_category = models.ForeignKey(ManpowerCategory, on_delete=models.PROTECT,
                                     null=True, blank=True, related_name="+")
    # Monthly allowances [{type, amount}] in `currency`, shown on the LOA.
    allowances = models.JSONField(default=list, blank=True)
    proposed_salary = models.DecimalField(max_digits=12, decimal_places=2,
                                          null=True, blank=True)
    currency = models.CharField(max_length=3, default="MVR")
    permanent_address = models.TextField(blank=True)
    mobile = models.TextField(blank=True)
    emergency_contact = models.TextField(blank=True)
    mobilisation_date = models.DateField(null=True, blank=True)   # expected
    # --- route ---
    route = models.CharField(max_length=2, choices=Route.choices)
    bv_justification = models.TextField(blank=True)

    class QuotaPool(models.TextChoices):
        SANDPLANET = "SANDPLANET", "Sand Planet"
        MARINE = "MARINE", "Sand Planet Marine"

    # Which company quota the work permit is applied under — the two pools have
    # separate government-portal logins, so HR picks the right one up front.
    quota_pool = models.CharField(max_length=12, choices=QuotaPool.choices,
                                  default=QuotaPool.SANDPLANET)

    class BvPurpose(models.TextChoices):
        RECRUITMENT = "RECRUITMENT", "Recruitment (converts to work permit)"
        SUBCONTRACT = "SUBCONTRACT", "Subcontractor's worker"

    # A business visa is either a recruitment (converts to a work permit + goes
    # on payroll) or a subcontractor's worker who comes for a specific job and
    # leaves — never on payroll, costs to the site, case closes on departure.
    bv_purpose = models.CharField(max_length=12, choices=BvPurpose.choices,
                                  blank=True)
    subcontractor = models.ForeignKey("Subcontractor", on_delete=models.PROTECT,
                                      null=True, blank=True, related_name="+")
    # --- processing (set once approved; the HR track stage machine) ---
    stage = models.CharField(max_length=30, blank=True)
    portal_status = models.CharField(max_length=20, blank=True)  # govt portal
    # The reference the government portal issues when the application is
    # lodged — GSR/2026/27757 and the like. Required to enter an application
    # stage: without it nobody can find the application again on the portal,
    # and HR was tracking these on paper (owner 2026-08-16).
    portal_ref = models.CharField(max_length=60, blank=True)
    # A case can pass through BOTH application stages: a candidate flies in on
    # a business visa and converts to a work permit here, so BV_APPLICATION and
    # WP_APPLICATION are two separate applications with two separate portal
    # references and two separate outcomes. The single pair above described
    # only one of them, so the BV's reference and its APPROVED status followed
    # the case into the WP stage — making an unlodged work-permit application
    # read as approved, and satisfying the gate that is supposed to hold the
    # case there (owner 2026-08-18, on OBR-SJR-006).
    #   {"BV_APPLICATION": {"ref": "GSR/2026/26767", "status": "APPROVED"}, …}
    # portal_ref / portal_status above stay as the CURRENT stage's values.
    portal_by_stage = models.JSONField(default=dict, blank=True)
    # A case can be blocked by something outside the process — the portal
    # answering that the candidate already holds an active visa pending
    # cancellation, say. It must stop, visibly and with the reason on it,
    # rather than sitting at an application stage looking merely slow (owner
    # 2026-08-16).
    hold_reason = models.TextField(blank=True)
    hold_since = models.DateField(null=True, blank=True)
    hold_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                blank=True, related_name="+")
    # When the case entered its current stage. `updated_at` moves on any edit,
    # so it could not answer "how long has this been at the application stage"
    # — the question asked of every case that looks stuck.
    stage_since = models.DateField(null=True, blank=True)
    # Payment stages HR marked "not applicable" so they advance without a fee
    # (e.g. Indian nationals pay no business-visa fee).
    waived_stages = models.JSONField(default=list, blank=True)
    arrived_date = models.DateField(null=True, blank=True)     # starts medical
    medical_due = models.DateField(null=True, blank=True)      # arrival + 14d
    medical_result = models.CharField(max_length=10, blank=True)  # PASS / FAIL
    # The business visa runs from the day it is APPROVED, not the day the man
    # lands — he may not travel for weeks, and those weeks are already gone
    # (owner 2026-08-21). Both are captured at the BV_APPROVED stage.
    bv_approved_date = models.DateField(null=True, blank=True)
    bv_expiry = models.DateField(null=True, blank=True)        # the BV clock
    bv_renewals = models.PositiveIntegerField(default=0)       # capped at 2
    # Most-urgent countdown level already alerted, so daily clock runs don't
    # repeat (medical: T7/T3/OVERDUE; BV expiry: T14/T7/T3/OVERDUE).
    medical_alert = models.CharField(max_length=8, blank=True)
    bv_alert = models.CharField(max_length=8, blank=True)
    # --- handover ---
    employee = models.ForeignKey(Employee, on_delete=models.SET_NULL, null=True,
                                 blank=True, related_name="+")
    # A company signatory signs the case off ONCE (owner 2026-08-08); after
    # that every letter it produces carries the signatory's signature + the
    # company seal. Distinct from the Director's case approval (which starts
    # processing).
    signatory_approved_at = models.DateTimeField(null=True, blank=True)
    signatory_approved_by = models.ForeignKey(User, on_delete=models.SET_NULL,
                                              null=True, blank=True,
                                              related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.document.ref} — {self.full_name}"


class OnboardingFee(models.Model):
    """A fee PYR raised for an onboarding payment stage (deposit / ticket /
    insurance / visa fee). The case can't advance past the stage until this
    PYR is paid; a refundable deposit is capitalized so it posts nothing to the
    cost ledger."""

    case = models.ForeignKey(OnboardingCase, on_delete=models.CASCADE,
                             related_name="fees")
    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="onboarding_fee")  # the PYR
    stage = models.CharField(max_length=30)      # the payment stage it settles
    refundable = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["case", "stage"],
                                    name="uniq_onboarding_fee_per_stage"),
        ]


class OnboardingDocument(models.Model):
    """An HR-uploaded document tagged to an onboarding stage/slot — the deposit
    receipt, air ticket, insurance policy, Work Permit Entry Pass, Business Visa
    Certificate, etc. One current file per slot (re-upload replaces). Finance's
    own payment slip lives on the fee PYR and is surfaced alongside these."""

    case = models.ForeignKey(OnboardingCase, on_delete=models.CASCADE,
                             related_name="documents")
    slot = models.CharField(max_length=24)       # DOC_SLOTS key
    attachment = models.ForeignKey(Attachment, on_delete=models.CASCADE,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL,
                                   related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["case", "slot"],
                                    name="uniq_onboarding_doc_per_slot"),
        ]


class OnboardingLetter(models.Model):
    """A generated official letter for an onboarding case — the Letter of
    Appointment (LOA, work-permit track) or the Sponsor Letter (SPL, business-
    visa track). HR generates it at the relevant stage; the merge fields it was
    built from are stored for the record, the PDF as a GENERATED_PDF attachment
    on the case. Regenerating keeps the old copy and bumps the version."""

    case = models.ForeignKey(OnboardingCase, on_delete=models.CASCADE,
                             related_name="letters")
    # 3 was enough for LOA/SPL/AC/EA and then IM30 was added at four
    # characters, so every IM30 failed on save with "value too long for type
    # character varying(3)" — the form could never be generated at all (owner
    # 2026-08-20). Room now for a longer kind without another migration.
    kind = models.CharField(max_length=12)        # LOA | SPL | AC | EA | IM30
    ref = models.CharField(max_length=20)         # global sequence, e.g. LOA-001
    attachment = models.ForeignKey(Attachment, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")
    fields = models.JSONField(default=dict)       # merge fields it was built from
    version = models.PositiveIntegerField(default=1)
    # The Appointment Confirmation (AC) must be signed by a signatory before it
    # is official: ISSUED = generated, no sign-off needed (LOA/SPL); PENDING =
    # a draft awaiting the signatory's stamp; SIGNED = approved + stamped.
    class Status(models.TextChoices):
        ISSUED = "ISSUED", "Issued"
        PENDING = "PENDING", "Pending signatory"
        SIGNED = "SIGNED", "Signed"
    status = models.CharField(max_length=8, choices=Status.choices,
                              default=Status.ISSUED)
    approved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                    blank=True, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(User, null=True,
                                   on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at"]


class WorkPermitRenewal(models.Model):
    """One record per work-permit renewal — HR picks a number of months and
    the employee's expiry is pushed forward by that much. Keeps an audit
    trail of who renewed, for how long, and the resulting expiry."""

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE,
                                 related_name="permit_renewals")
    months = models.PositiveIntegerField()
    previous_expiry = models.DateField(null=True, blank=True)
    # Set only once the renewal is applied (i.e. the PYR is paid); null while
    # the renewal is pending payment.
    new_expiry = models.DateField(null=True, blank=True)
    note = models.TextField(blank=True)        # e.g. the PYR ref that paid it
    fee = models.DecimalField(max_digits=12, decimal_places=2, null=True,
                              blank=True)       # renewal fee, for the PYR
    # The PYR raised to pay this renewal's fee. The expiry only moves forward
    # once Finance pays that PYR (applied=True).
    document = models.ForeignKey(Document, on_delete=models.SET_NULL,
                                 null=True, blank=True,
                                 related_name="permit_renewals")
    applied = models.BooleanField(default=False)  # expiry actually extended
    applied_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class OvertimeRate(models.Model):
    """Managed OT rates (owner: no hardcoding). One flat rate per hour per job
    category and currency; `applies_by_default` sets whether workers in that
    category get OT unless individually overridden (Employee.ot_applies)."""

    category = models.ForeignKey(ManpowerCategory, on_delete=models.CASCADE,
                                 related_name="ot_rates")
    currency = models.CharField(max_length=3, default="MVR")  # MVR / USD
    rate_per_hour = models.DecimalField(max_digits=10, decimal_places=2)
    applies_by_default = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["category", "currency"],
                                    name="uniq_ot_rate")
        ]


class SalaryAdvance(models.Model):
    """A salary advance or loan for one worker, raised at site inside a PYR
    (payment_type=ADVANCE). Once Finance pays that PYR it becomes a payroll
    deduction — an advance in one hit, a loan spread over `months` installments
    from (period_year, period_month)."""

    class Kind(models.TextChoices):
        ADVANCE = "ADVANCE", "Advance"
        LOAN = "LOAN", "Loan"

    document = models.ForeignKey(Document, on_delete=models.CASCADE,
                                 related_name="salary_advances")  # the PYR
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT,
                                 related_name="salary_advances")
    kind = models.CharField(max_length=8, choices=Kind.choices,
                            default=Kind.ADVANCE)
    amount = models.DecimalField(max_digits=12, decimal_places=2)  # total
    months = models.IntegerField(default=1)  # installments (1 = advance)
    period_year = models.IntegerField()   # first deduction period
    period_month = models.IntegerField()
    created_at = models.DateTimeField(auto_now_add=True)


class PayrollRun(models.Model):
    """A salary run. MVR runs are per site; the USD run is a single combined
    run across all sites (site=NULL) — middle management and above.

    Two kinds. A MONTHLY run pays everyone for a calendar month. A SETTLEMENT
    pays a named batch of demobilised workers everything still owed to them up
    to their last working day, so they can be paid on the way out instead of
    waiting for a month-end run they will not be here for. A settlement is a
    run rather than a thing of its own because it needs every part a run
    already has — the PM/Director chain, the payment voucher, the cost
    posting, the payslip — and none of those should exist twice."""

    class Kind(models.TextChoices):
        MONTHLY = "MONTHLY", "Monthly run"
        SETTLEMENT = "SETTLEMENT", "Final settlement"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        # Draft salary verification (owner 2026-08-12): HR submits, the site
        # PM verifies their own site's figures, the PD approves, and only then
        # may HR/Finance lock (which posts the labour cost). Any line edit or
        # refresh knocks it back to DRAFT so no sign-off outlives the numbers
        # it was given.
        PM_REVIEW = "PM_REVIEW", "With the site PM"
        PD_REVIEW = "PD_REVIEW", "With the Director"
        APPROVED = "APPROVED", "Approved — ready to lock"
        RETURNED = "RETURNED", "Returned to HR"
        LOCKED = "LOCKED", "Locked"

    # DRAFT/RETURNED → PM_REVIEW (or PD_REVIEW for the site-less USD run)
    FLOW = {
        "DRAFT": {"PM_REVIEW", "PD_REVIEW"},
        "RETURNED": {"PM_REVIEW", "PD_REVIEW"},
        "PM_REVIEW": {"PD_REVIEW", "RETURNED", "DRAFT"},
        "PD_REVIEW": {"APPROVED", "RETURNED", "DRAFT"},
        "APPROVED": {"LOCKED", "DRAFT"},
        "LOCKED": set(),
    }

    # PRL-VKR-012 / PRL-USD-003: the run's own reference, issued gap-free
    # from the document counter when the run is generated, so a payroll can
    # be cited, filed and audited by number rather than "August, VKR"
    # (owner 2026-09-17). Each line carries a pay number under it.
    ref = models.CharField(max_length=20, blank=True, db_index=True)
    site = models.ForeignKey(Site, on_delete=models.PROTECT, null=True,
                             blank=True, related_name="payroll_runs")
    kind = models.CharField(max_length=10, choices=Kind.choices,
                            default=Kind.MONTHLY)
    currency = models.CharField(max_length=3, default="MVR")
    year = models.IntegerField()
    month = models.IntegerField()
    working_days = models.IntegerField()  # divisor for pro-rating
    # Cash is handed over in notes: each net pay on the run is rounded UP to
    # a multiple of this (owner 2026-10-03). 0 = paid to the laari, which is
    # every run drawn up before the rule and every USD run.
    round_to = models.PositiveSmallIntegerField(default=0)
    # Settlement only: the day the batch stopped working. It CAPS every
    # line's paid window, which is the one place a stated date outranks the
    # register — the register is what over-counts when demobilisation is
    # filed late, and that is precisely what this date exists to correct.
    last_working_day = models.DateField(null=True, blank=True)
    settlement_reason = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.DRAFT)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   related_name="+")
    submitted_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                     blank=True, related_name="+")
    submitted_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")   # site PM
    verified_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")   # PD
    approved_at = models.DateTimeField(null=True, blank=True)
    return_reason = models.TextField(blank=True)
    # The PYR raised when the Director approves the run. Payroll posts its own
    # labour cost at lock, so this PYR is capitalized — it moves the money and
    # books nothing, or the month would be counted twice (owner 2026-08-15).
    payment_request = models.ForeignKey("Document", on_delete=models.PROTECT,
                                        null=True, blank=True,
                                        related_name="payroll_runs")
    locked_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="+")
    locked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            # One MONTHLY run per site/currency/month. Settlements are
            # excluded: a site can settle more than one batch in a month, and
            # a settlement must be able to sit alongside the monthly run for
            # the same period.
            models.UniqueConstraint(fields=["site", "currency", "year",
                                            "month"], name="uniq_payroll_run",
                                    condition=models.Q(kind="MONTHLY"))
        ]
        ordering = ["-year", "-month"]


class PayrollLine(models.Model):
    """One worker on a run. Inputs are stored; money is derived (see
    core.payroll) so the run screen and payslip agree. basic_pay and ot_rate
    are snapshotted so a later profile change doesn't rewrite history."""

    run = models.ForeignKey(PayrollRun, on_delete=models.CASCADE,
                            related_name="lines")
    # 1, 2, 3… within the run, issued when the line is written and never
    # renumbered; with the run's ref it is the line's pay ID (PRL-VKR-012-007).
    pay_no = models.PositiveIntegerField(null=True, blank=True)
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT,
                                 related_name="payroll_lines")
    # One run pays the whole month, at the site the man is on at its end
    # (owner 2026-10-06). Where he worked at more than one site, this says
    # how the days split, so the cost can follow the work when the run
    # locks: [{"site": id, "days": "11.0", "ot_hours": "4.0", "fridays": 1}].
    site_split = models.JSONField(default=list, blank=True)
    site = models.ForeignKey(Site, on_delete=models.PROTECT, null=True,
                             blank=True, related_name="+")  # worker's site
    basic_pay = models.DecimalField(max_digits=12, decimal_places=2,
                                    default=0)
    ot_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    days_worked = models.DecimalField(max_digits=5, decimal_places=1,
                                      default=0)
    # Half a Friday counts 0.5: a day marked HALF_DAY earns half the flat pay.
    fridays_worked = models.DecimalField(max_digits=4, decimal_places=1,
                                         default=0)
    # The site PM can strike a worker's unworked rest days off their pay when
    # they were absent through the week and plainly did not earn them (owner
    # 2026-08-13, EMP-0078). Kept as a flag rather than a hand-edited day
    # count so "Refresh from attendance" recomputes the days and then reapplies
    # the PM's decision, instead of quietly undoing it.
    rest_day_revoked = models.BooleanField(default=False)
    # A leaver settled in cash on the way out must not be paid a second time
    # by the monthly run. BVR's July run still carried three men who had been
    # paid off in full when they left, because the advance-through-PYR route
    # was not in use yet (owner 2026-08-14). The line is kept and shown, at
    # zero, with the reason on it — deleting it would hide that the man worked
    # the month, which is exactly the kind of silence that caused this.
    excluded = models.BooleanField(default=False)
    excluded_reason = models.CharField(max_length=200, blank=True)
    ot_hours = models.DecimalField(max_digits=7, decimal_places=1, default=0)
    allowance = models.DecimalField(max_digits=12, decimal_places=2,
                                    default=0)  # adhoc allowance / air ticket
    penalty = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    advance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    loan = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    amount_to_site = models.DecimalField(max_digits=12, decimal_places=2,
                                         null=True, blank=True)
    amount_to_office = models.DecimalField(max_digits=12, decimal_places=2,
                                           null=True, blank=True)
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["employee__emp_no"]
        constraints = [
            models.UniqueConstraint(fields=["run", "employee"],
                                    name="uniq_payroll_line")
        ]

    def save(self, *args, **kwargs):
        # Structural payroll exclusion (D-b): a subcontract worker can NEVER
        # get a payroll line, whatever path tries to create one.
        emp = self.employee if self.employee_id else None
        if emp and emp.engagement_type == Employee.Engagement.SUBCONTRACT:
            raise ValueError(
                "A subcontract worker cannot be added to payroll — their cost "
                "goes through a Subcontract Valuation Certificate.")
        # The pay number is issued once, when the line is first written, and
        # never renumbered — a line that goes leaves its number unused.
        if self.pay_no is None and self.run_id:
            from django.db.models import Max
            last = PayrollLine.objects.filter(run_id=self.run_id).aggregate(
                m=Max("pay_no"))["m"] or 0
            self.pay_no = last + 1
        super().save(*args, **kwargs)

    @property
    def pay_id(self):
        if self.pay_no is None:
            return ""
        return (f"{self.run.ref}-{self.pay_no:03d}" if self.run.ref
                else f"#{self.pay_no}")


class TimesheetMonth(models.Model):
    """Month close: PM sign-off locks the site's timesheet; corrections
    need an audited HR reopen (spec §6A.3)."""

    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="timesheet_months")
    year = models.IntegerField()
    month = models.IntegerField()
    status = models.CharField(max_length=10, default="OPEN")  # OPEN/LOCKED
    signed_off_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                      null=True, blank=True, related_name="+")
    signed_off_at = models.DateTimeField(null=True, blank=True)
    reopened_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                    null=True, blank=True, related_name="+")
    reopen_reason = models.TextField(blank=True)
    # Week by week inside the month (PM 2026-11-11): the register is signed
    # off up to and including this date, so a week once reviewed cannot
    # drift while the rest of the month is still being marked, and month
    # end is a look at the last few days rather than thirty. The month lock
    # above is still the close that posts staff cost; this only guards the
    # marks. Moving it back needs a reason, like reopening the month.
    locked_through = models.DateField(null=True, blank=True)
    locked_through_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                          null=True, blank=True,
                                          related_name="+")
    locked_through_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["site", "year", "month"],
                                    name="uniq_timesheet_month")
        ]


class Attendance(models.Model):
    """One row per employee per day at their allocated site (spec §6A.2)."""

    # LEAVE has always meant UNPAID leave — payroll counts it with ABSENT and
    # SICK. PAID_LEAVE is the other kind: a day away that is still owed
    # (owner 2026-08-20). Keeping them as separate marks means the register
    # itself says which was granted, rather than the answer living elsewhere.
    REMARKS = [("PRESENT", "Present"), ("ABSENT", "Absent"), ("SICK", "Sick"),
               ("LEAVE", "Leave (no pay)"), ("PAID_LEAVE", "Leave (paid)"),
               ("HALF_DAY", "Half day")]

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT,
                                 related_name="attendance")
    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="attendance")
    day = models.DateField()
    check_in = models.TimeField(null=True, blank=True)
    check_out = models.TimeField(null=True, blank=True)
    normal_hours = models.DecimalField(max_digits=4, decimal_places=2,
                                       null=True, blank=True)  # computed
    ot_requested = models.DecimalField(max_digits=4, decimal_places=2,
                                       default=0)
    ot_approved = models.DecimalField(max_digits=4, decimal_places=2,  # PM only
                                      null=True, blank=True)
    ot_approved_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                       null=True, blank=True, related_name="+")
    ot_approved_at = models.DateTimeField(null=True, blank=True)
    # Subcontract workers don't take internal OT: any hours beyond the site
    # window are just extra hours worked, recorded here to pass on to the
    # subcontractor. Kept entirely out of the OT request/approval + payroll
    # pipeline (subcontractor module).
    sub_extra_hours = models.DecimalField(max_digits=4, decimal_places=2,
                                          default=0)
    # ...and, like overtime, they count for nothing until the PM has said so.
    # A day-work valuation reads the APPROVED figure; hours still awaiting
    # the PM hold the certificate rather than being quietly dropped, because
    # a period is valued once (owner 2026-09-12). Withdrawn when the clerk
    # changes the hours, exactly as an OT approval is.
    sub_extra_approved = models.DecimalField(max_digits=4, decimal_places=2,
                                             null=True, blank=True)
    sub_extra_approved_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True,
        related_name="+")
    sub_extra_approved_at = models.DateTimeField(null=True, blank=True)
    remark = models.CharField(max_length=12, choices=REMARKS, default="PRESENT")
    # An unexplained absence is exactly the one that must be surfaced: a man
    # absent and not on leave is checked on in person the same morning
    # (SOP-HR-04 §B.18). So an ABSENT mark carries a reason, mandatory
    # (owner 2026-10-10). A SICK mark opens a health case instead.
    ABSENCE_REASONS = [("NO_SHOW", "No show — not in camp / not found"),
                       ("PERSONAL", "Personal or family matter"),
                       ("TRAVEL", "Travelling"),
                       ("OTHER", "Other")]
    absence_reason = models.CharField(max_length=10, choices=ABSENCE_REASONS,
                                      blank=True)
    absence_note = models.CharField(max_length=200, blank=True)
    entered_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   null=True, blank=True, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["employee", "day"],
                                    name="uniq_attendance_day")
        ]
        ordering = ["day"]


# ===== Projects & programmes (DECISIONS.md R4) =====


class Project(models.Model):
    """A client award within a site. Sites host multiple projects, each
    with its own scope, BOQ, programme and timeline (R4). DPR/TWS/IR/MAR
    belong to a project; MR/GRN and the HO chain stay site-wise."""

    class Status(models.TextChoices):
        POTENTIAL = "POTENTIAL", "Potential"   # QS pre-award / tender stage
        AWARDED = "AWARDED", "Awarded"
        ACTIVE = "ACTIVE", "Active"
        ON_HOLD = "ON_HOLD", "On hold"
        CLOSED = "CLOSED", "Closed"

    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="projects")
    # The site whose client this project is billed to, when it is not its
    # own: one job done on one island for two of the owner's companies,
    # each under its own letter of award. Empty = this site's client. The
    # project stays where the work and its cost are; only the money owed
    # moves (owner 2026-12-23). Read through core/billing.py.
    bill_to_site = models.ForeignKey(Site, on_delete=models.PROTECT,
                                     null=True, blank=True,
                                     related_name="billed_projects")
    code = models.CharField(max_length=12)  # short label, e.g. OWV-POOLS
    title = models.TextField()
    scope = models.TextField(blank=True)  # general summary
    boq_ref = models.TextField(blank=True)
    # Contract value is in USD (resort contracts are USD); site MVR costs are
    # converted to USD for the project P&L. Sensitivity rule as for sites.
    contract_value = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True)
    loa_date = models.DateField(null=True, blank=True)  # letter of award
    loa_ref = models.CharField(max_length=60, blank=True)  # LOA reference no.

    # --- Contract terms (owner: QS records these) -----------------------
    class ContractType(models.TextChoices):
        LUMP_SUM = "LUMP_SUM", "Lump sum"
        REMEASUREMENT = "REMEASUREMENT", "Re-measurement"
        COST_PLUS = "COST_PLUS", "Cost plus"

    contract_type = models.CharField(max_length=16,
                                     choices=ContractType.choices, blank=True)
    # payment & money terms
    payment_terms = models.TextField(blank=True)
    # Client credit period (days) — a certified claim's tax invoice falls due
    # this many days after its issue date; drives the receivables aging.
    client_credit_days = models.PositiveIntegerField(null=True, blank=True)
    # Back charges deducted AFTER GST are a payment-side contra, not part of
    # what is certified: some clients want them on the invoice only (owner
    # 2026-10-25, 17POOL IPA-04). Off = the IPC stops at Total with GST; the
    # tax invoice still deducts them.
    ipc_shows_back_charges = models.BooleanField(default=True)
    advance_payment_pct = models.DecimalField(max_digits=5, decimal_places=2,
                                              null=True, blank=True)
    retention_pct = models.DecimalField(max_digits=5, decimal_places=2,
                                        null=True, blank=True)
    retention_release_terms = models.TextField(blank=True)
    # Output GST charged on interim claims (Maldives GST, statutory 8%). Held
    # per project so a zero-rated/exempt contract can override it.
    output_gst_pct = models.DecimalField(max_digits=5, decimal_places=2,
                                         null=True, blank=True)
    # time & penalties
    defects_liability_months = models.PositiveIntegerField(null=True,
                                                           blank=True)
    liquidated_damages = models.TextField(blank=True)  # e.g. 0.5%/week, cap 10%
    # Contract time bars, as CONFIGURATION rather than code: notice periods
    # differ by form, and a module that hard-codes one contract is wrong on
    # every other one (external review, owner 2026-08-29). Days from the date
    # a party became aware. Blank = no clock, and the register says so rather
    # than inventing a deadline.
    notice_period_days = models.PositiveIntegerField(null=True, blank=True)
    rfi_response_days = models.PositiveIntegerField(null=True, blank=True)
    # contract type & basis
    price_escalation = models.TextField(blank=True)
    # bonds & insurance
    performance_bond_pct = models.DecimalField(max_digits=5, decimal_places=2,
                                               null=True, blank=True)
    advance_guarantee = models.TextField(blank=True)
    insurance_details = models.TextField(blank=True)
    # --------------------------------------------------------------------

    pm = models.ForeignKey(  # Project PM — approval routing prefers this
        User, on_delete=models.PROTECT, null=True, blank=True,
        related_name="pm_projects")
    qs = models.ForeignKey(  # assigned Quantity Surveyor — owns the financials
        User, on_delete=models.PROTECT, null=True, blank=True,
        related_name="qs_projects")
    manpower_summary = models.TextField(blank=True)  # e.g. "1 SE, 2 masons…"
    # Planned manpower per month [{"month": "2026-05", "workers": 45}] —
    # the histogram sent to the client with the programme upon award
    manpower_plan = models.JSONField(default=list, blank=True)
    start_date = models.DateField(null=True, blank=True)
    planned_completion = models.DateField(null=True, blank=True)
    actual_completion = models.DateField(null=True, blank=True)
    # Client-facing progress (owner 2026-08-03): the portal shows the
    # programme's duration-weighted % by default; the PM can publish a specific
    # figure (progress_override) and/or a short status note that the client
    # sees. Clearing the override reverts to the computed programme %.
    progress_override = models.DecimalField(max_digits=5, decimal_places=2,
                                            null=True, blank=True)
    progress_note = models.TextField(blank=True)
    progress_updated_at = models.DateTimeField(null=True, blank=True)
    progress_updated_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+")
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.ACTIVE)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["site", "code"],
                                    name="uniq_project_code_per_site")
        ]
        ordering = ["site", "code"]

    def __str__(self):
        return f"{self.site.code}/{self.code} — {self.title[:40]}"


class ProgrammeBaseline(models.Model):
    """A frozen copy of the programme as approved at a point in time.

    Re-importing a revised programme used to delete the previous activities
    outright, so the plan the company committed to was destroyed every time a
    revision arrived (conformance audit 2026-08-28). A baseline is captured
    deliberately, is never edited afterwards, and re-import cannot touch it.

    There can be several: the original contract programme, then a new approved
    baseline after each extension of time is awarded. `superseded_at` closes
    the previous one, so "which programme were we working to in June" always
    has an answer."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE,
                                related_name="baselines")
    rev_no = models.IntegerField()                  # 0 = contract programme
    label = models.TextField(blank=True)            # "Contract", "EOT 1"
    reason = models.TextField(blank=True)           # why it was re-baselined
    captured_at = models.DateTimeField(auto_now_add=True)
    captured_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                    related_name="+")
    superseded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["project", "rev_no"],
                                    name="uniq_baseline_rev_per_project"),
        ]
        ordering = ["project", "-rev_no"]

    @property
    def is_current(self):
        return self.superseded_at is None

    def __str__(self):
        return f"{self.project.code} baseline R{self.rev_no}"


class BaselineActivity(models.Model):
    """One activity as it stood when the baseline was taken. Deliberately a
    flat copy, not a foreign key to the live activity: the live row may be
    renamed, re-dated or deleted by a later revision, and the baseline has to
    survive all three."""

    baseline = models.ForeignKey(ProgrammeBaseline, on_delete=models.CASCADE,
                                 related_name="activities")
    sort_order = models.IntegerField()
    indent = models.IntegerField(default=0)
    name = models.TextField()
    match_key = models.CharField(max_length=200, db_index=True)
    duration_days = models.IntegerField(null=True, blank=True)
    start = models.DateField(null=True, blank=True)
    finish = models.DateField(null=True, blank=True)
    is_milestone = models.BooleanField(default=False)

    class Meta:
        ordering = ["baseline", "sort_order"]


class ProgrammeActivity(models.Model):
    """A row of the project programme (task or milestone). Progress is
    cumulative %-complete to date, updated from issued DPRs (R4)."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE,
                                related_name="activities")
    sort_order = models.IntegerField()
    indent = models.IntegerField(default=0)  # outline level (0 = top)
    name = models.TextField()
    duration_days = models.IntegerField(null=True, blank=True)
    start = models.DateField(null=True, blank=True)
    finish = models.DateField(null=True, blank=True)
    is_milestone = models.BooleanField(default=False)  # 0-day items
    # Comma-separated predecessor activity ids — drives the Gantt's
    # dependency arrows (Phase A of the project workspace)
    predecessors = models.CharField(max_length=200, blank=True)
    progress = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    # When the work really started and finished. `start`/`finish` are the
    # PLAN and get overwritten by each revision; these are fact and never do
    # (owner 2026-08-29). Without them a programme can say a job is late but
    # not when it actually slipped, which is the whole of a delay argument.
    actual_start = models.DateField(null=True, blank=True)
    actual_finish = models.DateField(null=True, blank=True)
    progress_updated_from = models.ForeignKey(  # last DPR that updated it
        Document, on_delete=models.PROTECT, null=True, blank=True,
        related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order"]
        verbose_name_plural = "programme activities"


def bond_quote_path(instance, filename):
    # pk-keyed so two covers with the same filename can't clobber each other
    # on S3 (file_overwrite=True). pk is set — files upload after create.
    return f"bonds/{instance.project_id}/quote-{instance.pk}-{filename}"


def bond_policy_path(instance, filename):
    return f"bonds/{instance.project_id}/policy-{instance.pk}-{filename}"


class ProjectBond(models.Model):
    """A bond / insurance cover on a project (owner 2026-08-03) — Advance
    Payment Bond, Performance Bond, CAR, Third-Party Liability, or Other.
    Which covers a client requires varies, so each carries a `required` flag.
    Lifecycle: the QS records the insurer's quote → raises a PYR for the
    premium → once paid, uploads the issued policy + expiry (tracked for
    renewal). Claims warn (never block) while a REQUIRED cover isn't ISSUED."""

    class Kind(models.TextChoices):
        ADVANCE_PAYMENT_BOND = "APB", "Advance Payment Bond"
        PERFORMANCE_BOND = "PB", "Performance Bond"
        CAR = "CAR", "Contractor's All-Risk Insurance"
        THIRD_PARTY = "TPL", "Third-Party Liability Insurance"
        OTHER = "OTHER", "Other cover"

    class Status(models.TextChoices):
        REQUIRED = "REQUIRED", "Required"
        QUOTED = "QUOTED", "Quoted"
        PAYMENT_RAISED = "PAYMENT_RAISED", "Payment raised"
        PAID = "PAID", "Premium paid"
        ISSUED = "ISSUED", "Policy issued"
        EXPIRED = "EXPIRED", "Expired"
        CANCELLED = "CANCELLED", "Cancelled"

    project = models.ForeignKey(Project, on_delete=models.CASCADE,
                                related_name="bonds")
    kind = models.CharField(max_length=8, choices=Kind.choices)
    required = models.BooleanField(default=True)
    insurer = models.TextField(blank=True)               # insurance company
    insured_value = models.DecimalField(                 # bond / sum-insured
        max_digits=14, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=3, default="MVR")
    # quote
    quote_ref = models.TextField(blank=True)
    quote_date = models.DateField(null=True, blank=True)
    premium = models.DecimalField(max_digits=12, decimal_places=2,
                                  null=True, blank=True)
    quote_file = models.FileField(upload_to=bond_quote_path,
                                  null=True, blank=True)
    # payment (the raised PYR for the premium)
    pyr = models.ForeignKey(Document, on_delete=models.SET_NULL, null=True,
                            blank=True, related_name="+")
    # policy
    policy_ref = models.TextField(blank=True)
    policy_file = models.FileField(upload_to=bond_policy_path,
                                   null=True, blank=True)
    issue_date = models.DateField(null=True, blank=True)
    expiry_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices,
                              default=Status.REQUIRED)
    expiry_alert = models.CharField(max_length=8, blank=True)  # T30/T7/OVERDUE
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["kind", "id"]


class Tender(models.Model):
    """An offer to a client, before there is a project — the typed header on a
    TDR document, the way ImportOrder heads an IPR.

    BOQs are priced by the QS outside the system and only reached it once won,
    so the system held the awarded bills and no record of a single submission:
    not what was sent, in which revision, under what reference, or what came
    of it. That is where the drift in format and numbering came from — nothing
    was issuing the reference, so every submission invented one (owner
    2026-09-08).

    The document underneath carries the reference, the revisions (an ISSUED
    revision is a submission; an unissued one is internal working), the
    attachments and the trail. This header carries the commercial facts.
    """

    class Outcome(models.TextChoices):
        AWARDED = "AWARDED", "Awarded"
        LOST = "LOST", "Lost"
        WITHDRAWN = "WITHDRAWN", "Withdrawn"

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="tender")
    client_name = models.CharField(max_length=160)
    client_contact = models.TextField(blank=True)
    title = models.TextField()
    scope = models.TextField(blank=True)
    enquiry_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)      # submission due
    # Which DOCUMENT goes to the client, and nothing else. The priced lines
    # are captured in full either way — that is what lets the register compare
    # what we offered with what was awarded. When the client insists on their
    # own layout we send their file instead of our rendered bill; the bill is
    # still in here (owner 2026-09-08).
    submit_our_format = models.BooleanField(default=True)
    currency = models.CharField(max_length=3, default="USD")
    # An offer made in rufiyaa with the dollar figures beside it (owner
    # 2026-11-25, Adaaran Club Rannalhi's bill has Rate and Amount columns
    # for both). The bill is still PRICED in USD — that is the cost basis —
    # and every rufiyaa figure is the dollar one at `offer_rate`, a rate the
    # company sets offer by offer because the market rate moves; it is not
    # the official rate the books and reports convert at. MVR is what the
    # client is offered and pays. Only meaningful with currency = MVR.
    usd_shown = models.BooleanField(default=False)
    offer_rate = models.DecimalField(max_digits=9, decimal_places=4,
                                     null=True, blank=True)   # MVR per USD
    # What the issued revision was worth. Stamped at issue so a later revision
    # cannot quietly restate what the client was already sent.
    value_submitted = models.DecimalField(max_digits=14, decimal_places=2,
                                          null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    outcome_date = models.DateField(null=True, blank=True)
    outcome_ref = models.CharField(max_length=60, blank=True)   # their LOA ref
    value_awarded = models.DecimalField(max_digits=14, decimal_places=2,
                                        null=True, blank=True)
    lost_reason = models.TextField(blank=True)
    lost_to = models.CharField(max_length=160, blank=True)   # who won it
    # Set when an award creates the job. The BOQ moves to it rather than being
    # copied, so there is never a second priced bill to disagree with this one.
    awarded_project = models.ForeignKey("Project", on_delete=models.PROTECT,
                                        null=True, blank=True,
                                        related_name="won_from")
    # The QS carrying it. A tender is somebody's job from the day it is
    # opened, and the register is read to see whose (owner 2026-09-09).
    assigned_to = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="tenders")

    # ---- what the commercial proposal prints ---------------------------
    # The owner's own BOQ workbook (SJR Operation Office, R-01) is the format
    # these follow: a cover naming the document, and a summary carrying the
    # bills, the money and the terms the offer is made on. All of it was
    # retyped in Excel each time (owner 2026-09-09).
    #
    # Their own reference convention — SP-BOQ-2026-SJR-OPO-O1 — reads better
    # to a client than a serial, so it is theirs to set; blank falls back to
    # the system reference.
    doc_ref = models.CharField(max_length=60, blank=True)
    validity_days = models.PositiveSmallIntegerField(default=30)
    duration_days = models.PositiveSmallIntegerField(null=True, blank=True)
    payment_terms = models.TextField(blank=True)
    client_provides = models.TextField(blank=True)   # "By Client"
    exclusions = models.TextField(blank=True)
    variations = models.TextField(blank=True)
    warranty_terms = models.TextField(blank=True)    # DLP
    # Further terms, as many as the offer needs: [{"label", "text"}, …] in
    # the order they print, after the standing ones. The five boxes above
    # were all there was, and each client brings terms of its own — working
    # hours, access, liquidated damages, materials on site (owner
    # 2026-11-29).
    extra_terms = models.JSONField(default=list, blank=True)
    # A negotiated lump sum off the offer. Some revisions are won on a
    # discount rather than a re-price, and there was nowhere to say so — it
    # was either buried in a bill or left off the summary entirely (owner
    # 2026-09-10). It comes off before GST, because GST is charged on what the
    # client actually pays.
    discount_amount = models.DecimalField(max_digits=14, decimal_places=2,
                                          null=True, blank=True)
    discount_label = models.CharField(max_length=80, blank=True)
    gst_percent = models.DecimalField(max_digits=5, decimal_places=2,
                                      default=Decimal("8"))
    prepared_by = models.CharField(max_length=120, blank=True)
    reviewed_by = models.CharField(max_length=120, blank=True)
    approved_by = models.CharField(max_length=120, blank=True)
    # The estimate behind the price lives on the bill's lines (BoqItem
    # unit_cost / markup_percent); this is the QS's note on its basis and
    # assumptions, read by the Director and the signatory (owner 2026-09-17).
    cost_note = models.TextField(blank=True)
    # An offer split out of another at the client's request — "make this two
    # quotations, they are two projects with two budgets" (owner 2026-12-11).
    # The offer it came from is closed as REPLACED and keeps what it issued;
    # this says where the bill and the terms were taken from, and at which
    # revision.
    split_from = models.ForeignKey("self", on_delete=models.PROTECT,
                                   null=True, blank=True,
                                   related_name="split_into")
    split_from_rev = models.CharField(max_length=12, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"{self.document.ref} — {self.client_name}"

    @property
    def is_dual(self):
        """Offered in MVR, priced in USD, both printed."""
        return bool(self.usd_shown and self.currency == "MVR"
                    and self.offer_rate)


class TenderTransfer(models.Model):
    """A tender moved between the two companies (owner 2026-12-15).

    Sand Planet and Sandplanet Marine run as two instances with a database
    each, and an enquiry priced in one is sometimes better offered from the
    other. There was no way across, so the bill was typed again there.

    The move is the signatory's decision: the QS team asks for it, saying
    which of the other company's sites it is for and why, and a signatory
    approves or declines. On approval the other instance takes the tender
    whole — bill, costs, workings, terms, documents, quotes, queries, visits
    and every revision — as a draft under a reference of its own, and this
    one is closed as TRANSFERRED. Revisions issued here go across as a
    read-only record of what the client was sent, and by which company.

    One row on each side: OUT where it left, IN where it arrived.
    """

    class Direction(models.TextChoices):
        OUT = "OUT", "Sent to the sister company"
        IN = "IN", "Received from the sister company"

    class Status(models.TextChoices):
        REQUESTED = "REQUESTED", "Waiting for a signatory"
        SENDING = "SENDING", "Being transferred"
        DONE = "DONE", "Transferred"
        DECLINED = "DECLINED", "Declined"
        CANCELLED = "CANCELLED", "Cancelled"

    tender = models.ForeignKey(Tender, on_delete=models.CASCADE,
                               related_name="transfers")
    direction = models.CharField(max_length=3, choices=Direction.choices)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.REQUESTED)
    # The other company: its instance name and the legal name it prints.
    peer_instance = models.CharField(max_length=40, blank=True)
    peer_company = models.CharField(max_length=160, blank=True)
    # OUT: the site of theirs it is to be opened under. IN: the site of
    # theirs it came from.
    site_code = models.CharField(max_length=20, blank=True)
    reason = models.TextField(blank=True)
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                     null=True, blank=True, related_name="+")
    requested_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)
    # The tender on the other side: its reference, its id there, and the
    # revision this one stood at when it crossed.
    peer_ref = models.CharField(max_length=60, blank=True)
    peer_tender_id = models.IntegerField(null=True, blank=True)
    rev_label = models.CharField(max_length=12, blank=True)
    # Why an approved transfer did not go through; cleared when it does.
    error = models.TextField(blank=True)
    # What crossed: rows by kind, and the files.
    detail = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"{self.tender.document.ref} {self.direction} {self.status}"


class TenderProvisionalItem(models.Model):
    """One provisional sum on the offer summary.

    A provisional sum sits outside the priced bills and is added after the
    subtotal, exactly as the workbook does it. It used to be a single figure
    on the tender, which is fine for one allowance and wrong the moment there
    are two — a client asking for provisional sums against three separate
    items got them added together under one unexplained line (owner
    2026-09-10).
    """

    tender = models.ForeignKey(Tender, on_delete=models.CASCADE,
                               related_name="provisional_items")
    sort_order = models.IntegerField(default=0)
    label = models.CharField(max_length=160)
    amount = models.DecimalField(max_digits=14, decimal_places=2,
                                 default=Decimal("0"))

    class Meta:
        ordering = ["sort_order", "id"]

    def __str__(self):
        return f"{self.label} — {self.amount}"


class TenderAward(models.Model):
    """One award the client made out of an offer.

    An offer of several BOQs — FOH, BOH, MEP — is not always awarded in one
    piece: "client award packagewise like FOH or BOH or MEP or all together"
    (owner 2026-12-13). Each award makes a project of the BOQs it names and
    takes their lines to that project's bill; what is left stays on the
    tender, still with the client, until it is awarded too or said to be
    lost. So a tender can be behind several projects, and this is the record
    of each: which BOQs, on which revision, under which letter, at what sum.

    `whole` — the award took everything still on the tender (the only kind
    there was before, and the one that closes it). `offered` is what the
    awarded BOQs came to on the offer, in the offer's currency; the
    `*_share` figures are their part of the offer's lump-sum discount and
    provisional sums, which leave the tender with them so the remainder does
    not carry a discount already given. They are put back when the last of
    the same revision is awarded, so the closed tender reads as the whole
    offer it was."""

    tender = models.ForeignKey(Tender, on_delete=models.CASCADE,
                               related_name="awards")
    project = models.ForeignKey("Project", on_delete=models.PROTECT,
                                related_name="tender_awards")
    revision = models.ForeignKey(DocumentRevision, on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="+")
    whole = models.BooleanField(default=False)
    # [{"name", "bills", "lines", "offered"}] — as they stood when awarded
    boqs = models.JSONField(default=list, blank=True)
    offered = models.DecimalField(max_digits=14, decimal_places=2,
                                  null=True, blank=True)
    discount_share = models.DecimalField(max_digits=14, decimal_places=2,
                                         null=True, blank=True)
    provisional_share = models.DecimalField(max_digits=14, decimal_places=2,
                                            null=True, blank=True)
    # the same, allowance by allowance: [{"id", "label", "share"}]
    provisional_shares = models.JSONField(default=list, blank=True)
    value_awarded = models.DecimalField(max_digits=14, decimal_places=2,
                                        null=True, blank=True)
    award_date = models.DateField(null=True, blank=True)
    loa_ref = models.CharField(max_length=60, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.tender_id} → {self.project_id}"


class TenderEvent(models.Model):
    """A site visit or a tender meeting, scheduled and then written up.

    Both are the same shape of thing: it is arranged for a date with a team
    going, and afterwards what was seen or discussed is written down and the
    photos filed. Half of what a price rests on comes out of these, and it
    lived in the estimator's head (owner 2026-09-09).

    There is no request-and-wait step: the visit is simply scheduled, and
    "held" is the date it actually happened.
    """

    class Kind(models.TextChoices):
        VISIT = "VISIT", "Site visit"
        MEETING = "MEETING", "Tender meeting"

    tender = models.ForeignKey(Tender, on_delete=models.CASCADE,
                               related_name="events")
    kind = models.CharField(max_length=8, choices=Kind.choices,
                            default=Kind.VISIT)
    scheduled_on = models.DateField()
    # Ours, and theirs. A tender meeting is worth little as a record without
    # who from the client was in the room.
    attendees = models.TextField(blank=True)
    client_attendees = models.TextField(blank=True)
    location = models.CharField(max_length=160, blank=True)
    held_on = models.DateField(null=True, blank=True)
    # What was seen, or what was discussed.
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-scheduled_on", "-id"]

    @property
    def is_held(self):
        return self.held_on is not None


class TenderQuote(models.Model):
    """A supplier's quotation held against a tender — the evidence behind
    a rate. Filed from the Supplier quotes tab or from a line's working,
    and cited by working rows so a reviewer can open the quote from the
    sheet (owner 2026-09-17). The file (or link) is an Attachment of kind
    TENDER_QUOTE on the tender's document; it is never part of the pack
    the client sees or the pack digest reads.
    """

    tender = models.ForeignKey(Tender, on_delete=models.CASCADE,
                               related_name="quotes")
    # Set at award: the quotes go to the job with the bill, where the
    # procurement schedule reads them (owner 2026-09-17).
    project = models.ForeignKey("Project", on_delete=models.SET_NULL,
                                null=True, blank=True,
                                related_name="tender_quotes")
    supplier = models.CharField(max_length=160)
    reference = models.CharField(max_length=60, blank=True)   # their ref
    quote_date = models.DateField(null=True, blank=True)
    valid_until = models.DateField(null=True, blank=True)
    currency = models.CharField(max_length=3, blank=True)
    notes = models.TextField(blank=True)   # what it covers, exclusions
    attachment = models.OneToOneField(Attachment, on_delete=models.PROTECT,
                                      null=True, blank=True,
                                      related_name="tender_quote")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]

    @property
    def is_expired(self):
        from datetime import date
        return bool(self.valid_until and self.valid_until < date.today())


class TenderQuery(models.Model):
    """A Tender Query (TQ) — the sheet of questions we put to the client
    during the tender period, and their answers.

    NOT an RFI: this app already uses RFI for the contract-stage request for
    information and IR for an inspection request. A TQ is pre-contract, it
    carries SEVERAL numbered questions on one sheet, it is issued to the
    client under its own reference in our format, and the answers come back
    written against each question — which is the trail explaining why a later
    revision is priced differently (owner 2026-09-09).

    What the client circulates afterwards, collecting every bidder's questions
    and their answers, is a tender ADDENDUM. That is a document received and
    filed, not a query raised.
    """

    tender = models.ForeignKey(Tender, on_delete=models.CASCADE,
                               related_name="queries")
    number = models.PositiveIntegerField()          # 1, 2, 3… per tender
    subject = models.CharField(max_length=200, blank=True)
    raised_on = models.DateField()
    # Set when the sheet goes to the client. Before that it is being drafted
    # and questions can still be added or reworded.
    issued_at = models.DateTimeField(null=True, blank=True)
    responded_on = models.DateField(null=True, blank=True)
    client_ref = models.CharField(max_length=60, blank=True)  # their reply ref
    # How many times the sheet has gone to the client. A sheet taken back to
    # be corrected goes out again under the same reference marked Rev 1,
    # Rev 2… so the client can tell it from the one they already hold
    # (owner 2026-12-10).
    issue_count = models.PositiveSmallIntegerField(default=0)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(fields=["tender", "number"],
                                    name="uniq_tender_query_number"),
        ]

    @property
    def ref(self):
        """Cited to the client as TDR-SJR-001-TQ01."""
        return f"{self.tender.document.ref}-TQ{self.number:02d}"

    @property
    def revision(self):
        """0 for the sheet as first issued; 1, 2… for one sent again after
        being taken back. A sheet being corrected shows the revision it
        will go out as."""
        n = self.issue_count - 1 if self.is_issued else self.issue_count
        return max(n, 0)

    @property
    def cited_ref(self):
        """The reference as the sheet prints it: with its revision, once it
        has one."""
        r = self.revision
        return f"{self.ref} Rev {r}" if r else self.ref

    @property
    def is_issued(self):
        return self.issued_at is not None

    @property
    def answered_count(self):
        return sum(1 for i in self.items.all() if i.is_answered)


class TenderQueryItem(models.Model):
    """One numbered question on a TQ sheet, and the client's answer to it.

    Answers arrive per question, not per sheet — a client commonly answers
    three of five and leaves the rest, and a sheet marked simply "answered"
    would hide that (owner 2026-09-09).
    """

    query = models.ForeignKey(TenderQuery, on_delete=models.CASCADE,
                              related_name="items")
    number = models.PositiveIntegerField()          # 1, 2, 3… on the sheet
    question = models.TextField()
    # Where in the tender documents the question arises — the drawing or
    # clause the client needs to look at to answer it.
    reference = models.CharField(max_length=160, blank=True)
    answer = models.TextField(blank=True)
    answered_on = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(fields=["query", "number"],
                                    name="uniq_tender_query_item_number"),
        ]

    @property
    def is_answered(self):
        return bool(self.answer.strip())


class TenderDigest(models.Model):
    """One reading of a tender's document pack by the model — what the pack
    asks for, when, on what terms, and what is unclear enough to query. A
    record the QS reads, never something that changes the tender by itself
    (owner 2026-09-16). See core/tender_digest.py.
    """

    tender = models.ForeignKey(Tender, on_delete=models.CASCADE,
                               related_name="digests")
    status = models.CharField(max_length=8, default="RUNNING")  # /DONE/FAILED
    model = models.CharField(max_length=60, blank=True)
    started_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    documents = models.JSONField(default=list, blank=True)  # what was read
    skipped = models.JSONField(default=list, blank=True)    # and what not
    result = models.JSONField(null=True, blank=True)
    error = models.TextField(blank=True)
    input_tokens = models.IntegerField(default=0)
    output_tokens = models.IntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=10, decimal_places=4,
                                   null=True, blank=True)
    # The TQ sheet opened from this digest's candidate queries, if any.
    raised_query = models.ForeignKey(TenderQuery, on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name="+")

    class Meta:
        ordering = ["-id"]


def tender_issue_path(instance, filename):
    # The key is the record's own: the store overwrites a repeated name, and
    # two revisions of one tender must never share a file.
    return (f"tender-issues/{instance.tender.document.ref}/"
            f"{instance.key}-{filename}")


class TenderIssue(models.Model):
    """What one revision of an offer said when it went to the client: its
    bill line by line, its terms, its money and the pack itself.

    A tender has ONE live bill, and a further price is worked on that same
    bill. Without this copy an issued revision kept only its total — once the
    bill moved on, nobody could say what the client had been sent line by
    line (owner 2026-12-03). The cost columns are kept too, for the house's
    own comparisons; they are never printed.

    `at_issue` is False where the copy was taken later than the issue — an
    offer sent before copies were kept, frozen when its next revision was
    opened or when it was awarded. The bill may have been touched in between,
    and the screen says so.
    """

    tender = models.ForeignKey(Tender, on_delete=models.CASCADE,
                               related_name="issues")
    revision = models.OneToOneField(DocumentRevision, on_delete=models.PROTECT,
                                    related_name="tender_issue")
    key = models.CharField(max_length=32)
    frozen_at = models.DateTimeField(auto_now_add=True)
    frozen_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="+")
    at_issue = models.BooleanField(default=True)
    currency = models.CharField(max_length=3, default="USD")
    lines = models.JSONField(default=list, blank=True)
    bills = models.JSONField(default=list, blank=True)
    terms = models.JSONField(default=dict, blank=True)
    stack = models.JSONField(default=dict, blank=True)
    # The value-engineering options this revision carried, as they stood.
    ve = models.JSONField(default=dict, blank=True)
    pdf = models.FileField(upload_to=tender_issue_path, null=True, blank=True)
    xlsx = models.FileField(upload_to=tender_issue_path, null=True, blank=True)

    class Meta:
        ordering = ["id"]


class TenderBillCheck(models.Model):
    """One reading of a tender's bill for what does not add up: quantities
    that disagree with each other, work measured nowhere, rates out of line,
    a specification heavier than its use (owner 2026-12-03). The reading
    writes flags; a person accepts or dismisses each. See core/bill_check.py.
    """

    class Kind(models.TextChoices):
        READING = "READING", "Reading of the bill"
        # Other materials, equipment or methods for the lines that carry
        # the money — run on its own, when a cheaper price is wanted
        # (owner 2026-12-04). See core/bill_alternatives.py.
        ALTERNATIVES = "ALTERNATIVES", "Alternatives"

    tender = models.ForeignKey(Tender, on_delete=models.CASCADE,
                               related_name="bill_checks")
    kind = models.CharField(max_length=12, choices=Kind.choices,
                            default=Kind.READING)
    # What an alternatives run covered, in words: the lines carrying most of
    # the offer, one bill, or one line.
    scope = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=8, default="RUNNING")  # /DONE/FAILED
    model = models.CharField(max_length=60, blank=True)
    rev_label = models.CharField(max_length=4, blank=True)
    started_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    lines_read = models.IntegerField(default=0)
    summary = models.TextField(blank=True)
    # What was tested and found to agree — as much a result as the flags.
    sound = models.JSONField(default=list, blank=True)
    steps = models.JSONField(default=list, blank=True)   # the lookups it made
    error = models.TextField(blank=True)
    input_tokens = models.IntegerField(default=0)
    output_tokens = models.IntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=10, decimal_places=4,
                                   null=True, blank=True)

    class Meta:
        ordering = ["-id"]


class TenderFlag(models.Model):
    """One thing on a tender's bill worth a second look — the focus list.

    Raised by a plain rule (`source` RULE: a rate with no quantity, a line
    priced under its cost) or by the model's reading of the bill (CLAUDE).
    A flag changes nothing by itself: the QS accepts it, dismisses it with a
    reason, or puts it to the client as a tender query.
    """

    class Source(models.TextChoices):
        RULE = "RULE", "Rule"
        CLAUDE = "CLAUDE", "Bill check"
        # One bill line and up to three alternatives for it, each with the
        # price evidence Planet found on its own records.
        ALT = "ALT", "Alternatives"

    class Effect(models.TextChoices):
        SAVING = "SAVING", "Could lower the offer"
        RISK = "RISK", "A risk to us"
        QUERY = "QUERY", "To clear up"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        ACCEPTED = "ACCEPTED", "Accepted"
        DISMISSED = "DISMISSED", "Dismissed"

    tender = models.ForeignKey(Tender, on_delete=models.CASCADE,
                               related_name="flags")
    bill_check = models.ForeignKey(TenderBillCheck, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="flags")
    source = models.CharField(max_length=8, choices=Source.choices)
    # A rule's flag is found again by its key each time the bill is read, so
    # a decision made on it stays with it. Blank on the model's flags.
    key = models.CharField(max_length=60, blank=True)
    kind = models.CharField(max_length=12)
    effect = models.CharField(max_length=8, choices=Effect.choices,
                              default=Effect.QUERY)
    confidence = models.CharField(max_length=6, blank=True)  # HIGH/MEDIUM/LOW
    title = models.CharField(max_length=200)
    working = models.TextField(blank=True)    # the arithmetic, shown
    settle = models.TextField(blank=True)     # what would settle it
    # The lines it rests on: their ids, and how they read at the time (a
    # line can be re-priced or removed after the flag was raised).
    item_ids = models.JSONField(default=list, blank=True)
    lines = models.JSONField(default=list, blank=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2, null=True,
                                 blank=True)        # the money that rides on it
    amount_basis = models.CharField(max_length=200, blank=True)
    # The point as a question for the client, where it is one to ask them.
    question = models.TextField(blank=True)
    # source ALT only: what could be used instead — name, what changes, what
    # the client gives up, what to check — and what Planet holds on its
    # price. The model gives no prices.
    alternatives = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.OPEN)
    note = models.TextField(blank=True)
    decided_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    query_item = models.ForeignKey(TenderQueryItem, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]


def tender_ve_path(instance, filename):
    # unique per upload: the store overwrites a repeated name
    import uuid
    return (f"tender-ve/{instance.tender.document.ref}/"
            f"{uuid.uuid4().hex}-{filename}")


class TenderVeRound(models.Model):
    """One round of value engineering on an offer: the client came back on
    an issued price asking for a cheaper one (owner 2026-12-03).

    The round opens the next revision — the PROPOSAL — on the same bill, and
    carries the options worked on it. Options the QS includes are in that
    revision's price; the others are offered for the client to choose, each
    with its saving. Once the client has answered, the accepted ones are
    applied and a FINAL revision goes through the gate again. Where every
    option is included there is nothing to choose and the proposal is the
    final offer. See core/value_engineering.py.
    """

    tender = models.ForeignKey(Tender, on_delete=models.CASCADE,
                               related_name="ve_rounds")
    number = models.PositiveIntegerField(default=1)
    # the offer the client came back on, as it was issued
    base = models.ForeignKey(TenderIssue, on_delete=models.PROTECT,
                             related_name="ve_rounds")
    revision = models.OneToOneField(DocumentRevision, on_delete=models.PROTECT,
                                    related_name="ve_round")
    final_revision = models.OneToOneField(
        DocumentRevision, on_delete=models.PROTECT, null=True, blank=True,
        related_name="ve_final_round")
    requested_on = models.DateField(null=True, blank=True)
    client_ref = models.CharField(max_length=120, blank=True)
    target_saving = models.DecimalField(max_digits=14, decimal_places=2,
                                        null=True, blank=True)
    note = models.TextField(blank=True)          # what the client asked for
    conditions = models.TextField(blank=True)    # printed on the proposal
    # the client's answer: their letter, its reference and date
    decision_ref = models.CharField(max_length=120, blank=True)
    decision_date = models.DateField(null=True, blank=True)
    client_letter = models.FileField(upload_to=tender_ve_path, null=True,
                                     blank=True)
    client_letter_name = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]


class TenderVeOption(models.Model):
    """One value-engineering option — VE-01, VE-02… — a change to named
    lines of the bill with the saving it gives the client, what the client
    gives up for it, and where the new figure comes from.

    `saving` is what the client sees, in the offer's currency. The cost side
    (`cost_saving`, `priced_saving`) is the house's, in the bill's currency,
    and never prints.
    """

    class Kind(models.TextChoices):
        MATERIAL = "MATERIAL", "Alternative material"
        SPEC = "SPEC", "Specification"
        METHOD = "METHOD", "Method of work"
        REMEASURE = "REMEASURE", "Quantity re-measured"
        SCOPE = "SCOPE", "Scope"
        COMMERCIAL = "COMMERCIAL", "Commercial"
        OTHER = "OTHER", "Other"

    class Mode(models.TextChoices):
        INCLUDED = "INCLUDED", "Included in the revised price"
        CHOICE = "CHOICE", "For the client to choose"

    class Status(models.TextChoices):
        LIVE = "LIVE", "In the proposal"
        DROPPED = "DROPPED", "Dropped"

    class Decision(models.TextChoices):
        PENDING = "PENDING", "Awaiting the client"
        ACCEPTED = "ACCEPTED", "Accepted"
        DECLINED = "DECLINED", "Declined"

    round = models.ForeignKey(TenderVeRound, on_delete=models.CASCADE,
                              related_name="options")
    number = models.PositiveIntegerField()         # VE-01… within the tender
    title = models.CharField(max_length=200)
    kind = models.CharField(max_length=12, choices=Kind.choices,
                            default=Kind.MATERIAL)
    description = models.TextField(blank=True)     # what is proposed — prints
    implication = models.TextField(blank=True)     # what the client gives up
    evidence = models.TextField(blank=True)        # where the figure is from
    quote = models.ForeignKey(TenderQuote, on_delete=models.SET_NULL,
                              null=True, blank=True, related_name="ve_options")
    flag = models.ForeignKey(TenderFlag, on_delete=models.SET_NULL, null=True,
                             blank=True, related_name="ve_options")
    mode = models.CharField(max_length=8, choices=Mode.choices,
                            default=Mode.CHOICE)
    status = models.CharField(max_length=8, choices=Status.choices,
                              default=Status.LIVE)
    drop_reason = models.TextField(blank=True)
    # whether its lines are written on the live bill at this moment
    applied = models.BooleanField(default=False)
    saving = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    priced_saving = models.DecimalField(max_digits=16, decimal_places=3,
                                        default=0)
    cost_saving = models.DecimalField(max_digits=16, decimal_places=3,
                                      null=True, blank=True)
    decision = models.CharField(max_length=8, choices=Decision.choices,
                                default=Decision.PENDING)
    decided_on = models.DateField(null=True, blank=True)
    decision_note = models.TextField(blank=True)
    decided_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["number", "id"]

    @property
    def label(self):
        return f"VE-{self.number:02d}"


class TenderVeLine(models.Model):
    """One bill line an option changes: how the line read before (`was`) and
    how the option would have it read (`now`) — description, unit, quantity,
    the two rates, the two costs and their markups, as text. The line itself
    is only written while the option is in force; `was` is what puts it back.
    """

    option = models.ForeignKey(TenderVeOption, on_delete=models.CASCADE,
                               related_name="lines")
    item = models.ForeignKey("BoqItem", on_delete=models.SET_NULL, null=True,
                             blank=True, related_name="ve_lines")
    sort_order = models.IntegerField(default=0)
    item_code = models.CharField(max_length=30, blank=True)
    section = models.CharField(max_length=120, blank=True)
    was = models.JSONField(default=dict, blank=True)
    now = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["sort_order", "id"]


class Boq(models.Model):
    """A project's Bill of Quantities — the priced contract schedule the QS
    progresses interim claims against. One per project; locked once claiming
    starts so the contract baseline can't shift under a live claim.

    `split_rates` records whether the client wants supply (material) and
    installation (labour) priced separately, or as one combined rate."""

    class Meta:
        constraints = [
            # One owner, never two and never none. A BOQ with neither is
            # unreachable; one with both would be two bills claiming to be
            # the same bill.
            models.CheckConstraint(
                condition=(
                    models.Q(project__isnull=False, tender__isnull=True)
                    | models.Q(project__isnull=True, tender__isnull=False)),
                name="boq_has_exactly_one_owner"),
        ]

    class Mode(models.TextChoices):
        CONVENTIONAL = "CONVENTIONAL", "Conventional (flat priced items)"
        UNIT = "UNIT", "Unit-based (per-unit prototype × quantity)"

    # A BOQ belongs to a PROJECT or to a TENDER — exactly one, enforced
    # below. An offer is priced before there is a project, and when it is won
    # the BOQ is handed over rather than copied, so there is never a second
    # priced bill to disagree with this one (owner 2026-09-08).
    project = models.OneToOneField(Project, on_delete=models.CASCADE,
                                   null=True, blank=True, related_name="boq")
    tender = models.OneToOneField("Tender", on_delete=models.CASCADE,
                                  null=True, blank=True, related_name="boq")
    currency = models.CharField(max_length=3, default="USD")  # contracts are USD
    split_rates = models.BooleanField(default=False)  # material + labour columns
    # Conventional = the existing flat priced-item bill (default, unchanged).
    # Unit = each category priced once per unit then × its quantity, plus lump
    # bills — a strictly additive alternative selected per project.
    mode = models.CharField(max_length=14, choices=Mode.choices,
                            default=Mode.CONVENTIONAL)

    class ClaimLevel(models.TextChoices):
        CATEGORY = "CATEGORY", "Per unit (summary categories)"
        DETAIL = "DETAIL", "Per material (build-up quantities)"

    # Unit-mode split-rate BOQs only (owner 2026-08-11, MXR pools): how claims
    # measure. CATEGORY = units delivered/installed × the per-unit rates (the
    # default). DETAIL = the client certifies ACTUAL material quantities used —
    # one claim line per build-up material, contract qty = per-unit qty × the
    # category's unit count, material + labour both valued off that quantity.
    claim_level = models.CharField(max_length=8, choices=ClaimLevel.choices,
                                   default=ClaimLevel.CATEGORY)
    is_locked = models.BooleanField(default=False)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def total(self):
        from decimal import Decimal
        return sum((i.amount for i in self.items.all()), Decimal("0"))

    @property
    def total_supply(self):
        from decimal import Decimal
        return sum((i.amount_supply for i in self.items.all()), Decimal("0"))

    @property
    def total_install(self):
        from decimal import Decimal
        return sum((i.amount_install for i in self.items.all()), Decimal("0"))

    @property
    def contract_value(self):
        """The priced contract total. Conventional → Σ item amounts (as
        `total`). Unit → Σ each category's line total (per-unit × qty, or the
        lump). GST is applied on top at display, not stored here."""
        from decimal import Decimal
        if self.mode != self.Mode.UNIT:
            return self.total
        return sum((c.line_total for c in self.categories.all()), Decimal("0"))


class BoqPackage(models.Model):
    """One of several BOQs inside a bill — FOH, BOH, MEP on a resort tender.

    A large enquiry arrives as several bills of quantities, each with its own
    bills and its own summary, and a grand summary over them all (owner
    2026-12-13). They are kept as named parts of the ONE bill the tender
    owns, not as bills of their own: the offer is still one offer — one
    approval, one discount, one GST line — and everything built on a
    tender's bill (the check, the pack, the award) goes on reading one bill.
    A bill with no packages is exactly what it was before.

    Different people may price different BOQs at the same time, so a save
    writes one package's lines and leaves the others alone."""

    boq = models.ForeignKey(Boq, on_delete=models.CASCADE,
                            related_name="packages")
    name = models.CharField(max_length=80)
    sort_order = models.IntegerField(default=0)
    # Who is pricing it, and whether they have finished. Said, not enforced:
    # nobody is locked out of a colleague's BOQ.
    assigned_to = models.ForeignKey(User, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name="+")
    priced_at = models.DateTimeField(null=True, blank=True)
    priced_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                  blank=True, related_name="+")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    # Where its lines came from, when the BOQ is the client's own workbook
    # priced in Excel and read as it stands (owner 2026-12-13): the file as
    # last read — kept with the tender's documents, because that file is
    # what goes to the client — the title the workbook gives the bill, and
    # how the reading compared with the workbook's own totals. Empty on a
    # BOQ typed or captured in Planet.
    source_attachment = models.ForeignKey(
        "Attachment", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="boq_packages")
    source_name = models.CharField(max_length=255, blank=True)
    source_title = models.CharField(max_length=255, blank=True)
    source_read_at = models.DateTimeField(null=True, blank=True)
    source_read_by = models.ForeignKey(User, on_delete=models.SET_NULL,
                                       null=True, blank=True,
                                       related_name="+")
    source_check = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["sort_order", "id"]

    def __str__(self):
        return self.name


class BoqItem(models.Model):
    """One BOQ line. A priced item carries qty × rate; the rate splits into a
    supply (material) leg and an installation (labour) leg — a combined-rate
    contract simply leaves the labour leg empty and puts the whole rate on
    supply. A heading/preamble row (is_heading) is a section title or note with
    no money. `section` groups items under a bill/trade for subtotals."""

    boq = models.ForeignKey(Boq, on_delete=models.CASCADE, related_name="items")
    # The BOQ this line belongs to, where the bill is divided into several
    # (FOH, BOH, MEP). Null on a bill that is not divided — every bill before
    # 2026-12-13. `sort_order` stays one sequence over the whole bill, with
    # each package's lines together, so anything that reads the bill in order
    # reads it package by package without knowing packages exist.
    package = models.ForeignKey("BoqPackage", on_delete=models.CASCADE,
                                null=True, blank=True, related_name="items")
    # Unit-mode only: the per-unit category this line prices. Null on a
    # conventional BOQ (unchanged).
    category = models.ForeignKey("BoqCategory", on_delete=models.CASCADE,
                                 null=True, blank=True, related_name="items")
    sort_order = models.IntegerField(default=0)
    section = models.CharField(max_length=120, blank=True)  # bill / trade
    item_code = models.CharField(max_length=30, blank=True)  # e.g. A.1.2
    description = models.TextField(blank=True)
    unit = models.CharField(max_length=20, blank=True)
    qty = models.DecimalField(max_digits=14, decimal_places=3, null=True,
                              blank=True)
    rate_supply = models.DecimalField(max_digits=14, decimal_places=3,
                                      null=True, blank=True)   # material
    # The QS's working: what the line is expected to cost per unit and the
    # markup on it. Internal — never printed. Change any of cost, markup and
    # rate on the screen and the others follow: rate = cost × (1 + markup)
    # (owner 2026-09-17).
    unit_cost = models.DecimalField(max_digits=14, decimal_places=3,
                                    null=True, blank=True)
    markup_percent = models.DecimalField(max_digits=7, decimal_places=2,
                                         null=True, blank=True)
    # The labour leg has its own cost and its own markup: on a supply-and-
    # installation-separate offer the two are marked up differently, so one
    # markup for the line was no use (owner 2026-09-17).
    labour_cost = models.DecimalField(max_digits=14, decimal_places=3,
                                      null=True, blank=True)
    labour_markup_percent = models.DecimalField(max_digits=7,
                                                decimal_places=2,
                                                null=True, blank=True)
    rate_install = models.DecimalField(max_digits=14, decimal_places=3,
                                       null=True, blank=True)  # labour
    is_heading = models.BooleanField(default=False)
    # A discount is a lump-sum credit line: its magnitude is entered on the
    # supply leg (positive) and `amount` returns it negative, so it lowers the
    # BOQ total and is claimed by % like any other line (owner 2026-07-27).
    is_discount = models.BooleanField(default=False)

    class PriceNote(models.TextChoices):
        BY_CLIENT = "BY_CLIENT", "By client"
        INCLUDED = "INCLUDED", "Included"
        NA = "NA", "N/A"
        EXCLUDED = "EXCLUDED", "Excluded"

    # Why a line carries no price. A bill item is never left blank: under the
    # usual conditions an unpriced item is deemed covered by the other rates,
    # so a blank against "Electricity for works" says we are paying for it.
    # The item is answered in the money column instead — By client, Included
    # (in our other rates), N/A or Excluded — and has no rate (owner
    # 2026-11-29).
    price_note = models.CharField(max_length=10, blank=True,
                                  choices=PriceNote.choices)
    # The value-engineering option this line is priced on — "VE-02 · LED
    # fittings in place of fluorescent". Set while the option is in force on
    # the bill and carried to the project with the line, so whoever buys or
    # approves the material knows the awarded price rests on the alternative.
    ve_note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["sort_order", "id"]

    @property
    def price_note_label(self):
        return self.get_price_note_display() if self.price_note else ""

    @property
    def rate_total(self):
        from decimal import Decimal
        return (self.rate_supply or Decimal("0")) + (self.rate_install
                                                     or Decimal("0"))

    @property
    def is_costed(self):
        return not self.is_heading and not self.is_discount and (
            self.unit_cost is not None or self.labour_cost is not None)

    @property
    def cost_amount(self):
        """qty × (material cost + labour cost) — nothing for a heading, a
        discount, or a line whose cost was never worked."""
        from decimal import Decimal
        if not self.is_costed:
            return None
        return (self.qty or Decimal("0")) * (
            (self.unit_cost or Decimal("0"))
            + (self.labour_cost or Decimal("0")))

    def _amount(self, rate):
        from decimal import Decimal
        if self.is_heading:
            return Decimal("0")
        return (self.qty or Decimal("0")) * (rate or Decimal("0"))

    @property
    def _discount(self):
        from decimal import Decimal
        return -(self.rate_supply or Decimal("0"))   # negative credit

    @property
    def amount_supply(self):
        return self._discount if self.is_discount else self._amount(
            self.rate_supply)

    @property
    def amount_install(self):
        from decimal import Decimal
        return Decimal("0") if self.is_discount else self._amount(
            self.rate_install)

    @property
    def amount(self):
        return self._discount if self.is_discount else self._amount(
            self.rate_total)



class BoqItemWorking(models.Model):
    """One resource in the build-up behind a bill line's cost: the QS's
    working, kept as they typed it — a cell holds a number or a formula
    ("=1200/40") — with the evaluated figures beside it. Labour rows total
    into the line's labour cost, everything else into its material cost;
    each leg's markup then gives the rate (owner 2026-09-17). Internal,
    never printed; travels with the bill to the project on award.
    """

    class Kind(models.TextChoices):
        MATERIAL = "MATERIAL", "Material"
        LABOUR = "LABOUR", "Labour"
        PLANT = "PLANT", "Plant"
        SUBCONTRACT = "SUBCONTRACT", "Subcontract"
        OTHER = "OTHER", "Other"

    item = models.ForeignKey(BoqItem, on_delete=models.CASCADE,
                             related_name="workings")
    sort_order = models.IntegerField(default=0)
    kind = models.CharField(max_length=12, choices=Kind.choices,
                            default=Kind.MATERIAL)
    description = models.CharField(max_length=200, blank=True)
    unit = models.CharField(max_length=20, blank=True)
    qty_expr = models.CharField(max_length=80, blank=True)   # per unit of item
    rate_expr = models.CharField(max_length=80, blank=True)
    waste_expr = models.CharField(max_length=40, blank=True)  # percent
    qty = models.DecimalField(max_digits=14, decimal_places=4, null=True,
                              blank=True)
    rate = models.DecimalField(max_digits=14, decimal_places=3, null=True,
                               blank=True)
    waste_percent = models.DecimalField(max_digits=7, decimal_places=2,
                                        null=True, blank=True)
    amount = models.DecimalField(max_digits=14, decimal_places=3, null=True,
                                 blank=True)
    # The supplier quote this row's rate came from, if any.
    quote = models.ForeignKey("TenderQuote", on_delete=models.SET_NULL,
                              null=True, blank=True,
                              related_name="working_rows")

    class Meta:
        ordering = ["sort_order", "id"]


class BoqCategory(models.Model):
    """Unit-mode only: a category priced once per unit then multiplied by its
    quantity (e.g. "Category D Villas", 11 no × the per-villa total), or a
    lump-sum bill (Preliminaries, Provisional) carried as a single amount."""

    boq = models.ForeignKey(Boq, on_delete=models.CASCADE,
                            related_name="categories")
    sort_order = models.IntegerField(default=0)
    ref = models.CharField(max_length=20, blank=True)      # summary Ref.
    name = models.CharField(max_length=200)
    unit = models.CharField(max_length=20, blank=True, default="no")
    qty = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    # A lump-sum bill (no per-unit build-up) carries its value here; a priced
    # category leaves this null and builds up from its per-unit items × qty.
    is_lump = models.BooleanField(default=False)
    lump_amount = models.DecimalField(max_digits=14, decimal_places=2,
                                      null=True, blank=True)
    # The AUTHORITATIVE per-unit contract rate from the BOQ summary (e.g.
    # 42,816.31 per villa). The detail works are only a breakdown and often do
    # NOT sum to this (a real BOQ carries prelim/overhead in the summary that
    # isn't itemised), so the contract value must come from here, not Σ items.
    # Null on an older / manually-built category → falls back to Σ items.
    unit_amount = models.DecimalField(max_digits=16, decimal_places=3,
                                      null=True, blank=True)
    # Split per-unit rates (owner 2026-08-10, MXM pool BOQ): the summary prices
    # MATERIAL and WORKMANSHIP separately per unit and the client certifies
    # them independently — material on delivered units, workmanship on
    # installed units. Both set → the category claims two quantities; null →
    # the combined unit_amount path is unchanged.
    unit_amount_supply = models.DecimalField(max_digits=16, decimal_places=3,
                                             null=True, blank=True)
    unit_amount_install = models.DecimalField(max_digits=16, decimal_places=3,
                                              null=True, blank=True)

    class Meta:
        ordering = ["sort_order", "id"]

    @property
    def items_total(self):
        """Sum of the captured detail works — the breakdown (may not reconcile
        with the contract rate)."""
        from decimal import Decimal
        return sum((i.amount for i in self.items.all()), Decimal("0"))

    @property
    def has_split_rates(self):
        """Material and workmanship certified independently per unit."""
        return (self.unit_amount_supply is not None
                or self.unit_amount_install is not None)

    @property
    def per_unit_total(self):
        """The contract per-unit rate: the summary figure when known, else the
        breakdown sum (a manually-built category). Split rates sum to it."""
        from decimal import Decimal
        if self.has_split_rates:
            return ((self.unit_amount_supply or Decimal("0"))
                    + (self.unit_amount_install or Decimal("0")))
        if self.unit_amount is not None:
            return self.unit_amount
        return self.items_total

    @property
    def line_total(self):
        from decimal import Decimal
        if self.is_lump:
            if self.lump_amount is not None:
                return self.lump_amount
            return self.items_total
        return self.per_unit_total * (self.qty or Decimal("0"))


class UnitStage(models.Model):
    """A stage in a unit's life, defined once per BOQ category and weighted.

    Owner 2026-08-23: on a unit-based project everyone — the client, the site
    team, management — needs to know where each villa/pool has got to, and the
    programme is too coarse to answer it. A stage with a weight gives both
    halves of the answer: "Finishes" tells you what is happening, the weighted
    roll-up tells you how far along it is.
    """

    # A ladder belongs to a BOQ category (unit-priced projects) OR straight to
    # a project (owner 2026-08-23: VKR's 17 overwater pools are priced flat
    # but must still be monitored per pool — tracking is a monitoring concern,
    # never a pricing one, and must not touch a locked BOQ).
    category = models.ForeignKey("BoqCategory", on_delete=models.CASCADE,
                                 null=True, blank=True,
                                 related_name="stages")
    project = models.ForeignKey(Project, on_delete=models.CASCADE, null=True,
                                blank=True, related_name="unit_stages")
    sort_order = models.IntegerField(default=0)
    name = models.CharField(max_length=80)
    # Share of the unit this stage represents. Weights are normalised on
    # read, so they need not sum to exactly 100.
    weight = models.DecimalField(max_digits=6, decimal_places=2, default=0)

    class Meta:
        ordering = ["sort_order", "id"]

    def __str__(self):
        return self.name


class ProjectUnit(models.Model):
    """One deliverable unit — a villa, a pool, an apartment.

    Generated from its BOQ category's quantity (D-01…D-11) and renamed by the
    PM to whatever the client calls it. Progress is reported per stage from
    the DPR; `percent` is the weighted roll-up, cached for the board.
    """

    class Status(models.TextChoices):
        NOT_STARTED = "NOT_STARTED", "Not started"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        COMPLETE = "COMPLETE", "Complete"
        ON_HOLD = "ON_HOLD", "On hold"

    project = models.ForeignKey(Project, on_delete=models.CASCADE,
                                related_name="units")
    category = models.ForeignKey("BoqCategory", on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="units")
    sort_order = models.IntegerField(default=0)
    ref = models.CharField(max_length=30)                  # D-01, Villa 214
    name = models.CharField(max_length=120, blank=True)    # client's name
    size = models.CharField(max_length=60, blank=True)     # e.g. 145 m²
    scope = models.TextField(blank=True)
    location = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.NOT_STARTED)
    percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    started_on = models.DateField(null=True, blank=True)
    completed_on = models.DateField(null=True, blank=True)
    target_date = models.DateField(null=True, blank=True)
    hold_reason = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "id"]
        constraints = [models.UniqueConstraint(
            fields=["project", "ref"], name="uniq_project_unit_ref")]

    def __str__(self):
        return f"{self.ref} {self.name}".strip()


class UnitStageProgress(models.Model):
    """Where one unit has got to on one stage — the figure the DPR writes."""

    unit = models.ForeignKey(ProjectUnit, on_delete=models.CASCADE,
                             related_name="stage_progress")
    stage = models.ForeignKey(UnitStage, on_delete=models.CASCADE,
                              related_name="+")
    percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    # The DPR that last moved it — the board says where every figure came
    # from, so the daily report stays the record and does not go stale.
    updated_from = models.ForeignKey(Document, on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name="+")
    updated_on = models.DateField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["stage__sort_order", "id"]
        constraints = [models.UniqueConstraint(
            fields=["unit", "stage"], name="uniq_unit_stage")]


class UnitProgressEvent(models.Model):
    """Every movement of a unit's stage figure, append-only.

    UnitStageProgress holds only where a unit has got to NOW — one row per
    unit and stage, overwritten each time. That answers "how far along is
    V211", which is what the board asks, but it cannot answer "how much did
    V211 move this week", which is what a client asks (owner 2026-08-31).

    Reconstructing it from the DPRs was the obvious alternative and does not
    work: of 106 live progress figures on 17POOL, 104 were typed on the board
    by hand and only 2 came from a DPR. So the movement has to be recorded as
    it happens, which is what this is.

    Append-only, like the cost ledger and the audit log: a figure that was
    reported and later corrected is two events, not one edited row, because
    a client report that quietly rewrites last week's number is worse than
    one that shows the correction.
    """

    unit = models.ForeignKey("ProjectUnit", on_delete=models.CASCADE,
                             related_name="progress_events")
    stage = models.ForeignKey("UnitStage", on_delete=models.CASCADE,
                              related_name="+")
    percent = models.DecimalField(max_digits=5, decimal_places=2)
    # What it moved FROM, so a week's movement needs no lookbehind query.
    previous = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    # The day the work happened (the DPR's date, or the day it was entered),
    # not the moment the row was written — a DPR filed late still belongs to
    # the day it reports on.
    on = models.DateField()
    source = models.ForeignKey(Document, on_delete=models.SET_NULL, null=True,
                               blank=True, related_name="+")
    actor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                              blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["on", "id"]
        indexes = [models.Index(fields=["unit", "on"])]

    def __str__(self):
        return f"{self.unit} {self.stage} → {self.percent}% on {self.on}"


class BoqImport(models.Model):
    """A staging area for importing a BOQ from a client PDF/Excel. The document
    is extracted (pdfplumber/openpyxl + Claude) into draft rows the QS reviews
    and corrects, then commits into the live BOQ — nothing touches the real BOQ
    until confirmed (owner 2026-07-25)."""

    class Status(models.TextChoices):
        # The model is still reading the file. The read runs in the
        # background: a large bill took longer than the web worker's 120 s
        # and came back as a 502 (QS 2026-11-15).
        RUNNING = "RUNNING", "Reading the bill"
        FAILED = "FAILED", "Could not be read"
        DRAFT = "DRAFT", "Under review"
        COMMITTED = "COMMITTED", "Loaded into BOQ"

    class Source(models.TextChoices):
        PDF = "PDF", "PDF"
        XLSX = "XLSX", "Excel"

    # Owned by a project, or by a tender being priced before there is one —
    # exactly one, as the BOQ itself is (owner 2026-09-08).
    project = models.ForeignKey(Project, on_delete=models.CASCADE, null=True,
                                blank=True, related_name="boq_imports")
    tender = models.ForeignKey("Tender", on_delete=models.CASCADE, null=True,
                               blank=True, related_name="boq_imports")
    # The BOQ the capture is for, on a bill divided into several: its rows
    # are loaded into that one and no other.
    package = models.ForeignKey("BoqPackage", on_delete=models.CASCADE,
                                null=True, blank=True, related_name="imports")
    source = models.CharField(max_length=4, choices=Source.choices)
    filename = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.DRAFT)
    rate_mode = models.CharField(max_length=8, blank=True)   # SINGLE / SPLIT
    # Draft rows in the committer's shape: section / item_code / description /
    # unit / qty / rate_supply / rate_install / rate_combined / is_heading.
    rows = models.JSONField(default=list, blank=True)
    # {page_count, model, printed_total, extracted_total, reconciled, note}
    meta = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)          # why a FAILED read failed
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def owner(self):
        """Whichever of the two owns it — what the extraction commits into."""
        return self.project or self.tender

    def __str__(self):
        who = self.project.code if self.project_id else (
            self.tender.document.ref if self.tender_id else "?")
        return f"{who} BOQ import {self.id}"


def _variation_copy_path(instance, filename):
    import uuid
    return (f"variations/{instance.project_id}/"
            f"{uuid.uuid4().hex[:8]}-{filename}")


class Variation(models.Model):
    """A variation order (VO) on a project's contract — an addition or omission
    the QS raises, sends for client approval, and (once approved) claims like
    BOQ items. Approved VOs adjust the contract sum; submitted-not-approved
    ones read as provisions pending approval in the forecast (IPA §D/E)."""

    # Two approvals, not one (owner 2026-08-22): the Director approves the
    # priced draft INTERNALLY, then it goes to the Employer, and only the
    # Employer's approval makes it part of the contract. The old three-state
    # flow let the QS mark a VO "Approved" the moment it was drafted, and four
    # VOs nobody had sent to the client sat in the revised contract sum.
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PD_PENDING = "PD_PENDING", "With PD for approval"
        PD_APPROVED = "PD_APPROVED", "PD approved — ready to send"
        SUBMITTED = "SUBMITTED", "Sent to Employer"
        APPROVED = "APPROVED", "Approved by Employer"
        REJECTED = "REJECTED", "Rejected by Employer"

    class Kind(models.TextChoices):
        ADDITION = "ADDITION", "Addition"
        OMISSION = "OMISSION", "Omission"

    project = models.ForeignKey(Project, on_delete=models.CASCADE,
                                related_name="variations")
    seq = models.IntegerField()
    ref = models.CharField(max_length=20)          # e.g. VO-01
    title = models.TextField(blank=True)
    kind = models.CharField(max_length=8, choices=Kind.choices,
                            default=Kind.ADDITION)
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.DRAFT)
    ref_date = models.DateField(null=True, blank=True)   # client instruction
    # Some clients keep variations out of the main scope's claims and
    # billing (owner 2026-11-22). CLAIM = the approved VO joins the main
    # progress claims and the revised contract sum. SEPARATE = it never
    # enters a main claim; it has its own claim series (ProgressClaim.
    # variation) — application, certificate, invoice — under the contract's
    # retention and advance terms. Defaults from Site.vo_billing; omissions
    # are always CLAIM.
    billing = models.CharField(max_length=8, choices=VoBilling.choices,
                               default=VoBilling.CLAIM)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    # --- the two approvals ---
    pd_approved_by = models.ForeignKey(User, on_delete=models.SET_NULL,
                                       null=True, blank=True, related_name="+")
    pd_approved_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateField(null=True, blank=True)      # to the Employer
    employer_approved_on = models.DateField(null=True, blank=True)
    employer_ref = models.CharField(max_length=120, blank=True)
    # The client's countersigned copy, when there is one (email approval is
    # common, so it is optional).
    employer_copy = models.FileField(upload_to=_variation_copy_path,
                                     blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["seq"]

    @property
    def gross(self):
        from decimal import Decimal
        return sum((i.amount for i in self.items.all()), Decimal("0"))

    @property
    def signed_total(self):
        """Net effect on the contract sum: additions add, omissions subtract."""
        return -self.gross if self.kind == self.Kind.OMISSION else self.gross


class VariationItem(models.Model):
    """A priced line on a variation — same shape as a BOQ line (supply +
    installation, or a combined rate; headings carry no money)."""

    variation = models.ForeignKey(Variation, on_delete=models.CASCADE,
                                  related_name="items")
    sort_order = models.IntegerField(default=0)
    section = models.CharField(max_length=120, blank=True)
    item_code = models.CharField(max_length=30, blank=True)
    description = models.TextField(blank=True)
    unit = models.CharField(max_length=20, blank=True)
    qty = models.DecimalField(max_digits=14, decimal_places=3, null=True,
                              blank=True)
    rate_supply = models.DecimalField(max_digits=14, decimal_places=3,
                                      null=True, blank=True)
    rate_install = models.DecimalField(max_digits=14, decimal_places=3,
                                       null=True, blank=True)
    is_heading = models.BooleanField(default=False)
    # The QS's note against the line — where the rate comes from, what it
    # allows for (owner 2026-12-13). It is the Employer's to read as well:
    # it prints on the variation order. It is not part of the price, so it
    # can be written or corrected at any stage without touching an approval.
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["sort_order", "id"]

    @property
    def rate_total(self):
        from decimal import Decimal
        return (self.rate_supply or Decimal("0")) + (self.rate_install
                                                     or Decimal("0"))

    def _amount(self, rate):
        from decimal import Decimal
        if self.is_heading:
            return Decimal("0")
        return (self.qty or Decimal("0")) * (rate or Decimal("0"))

    @property
    def amount_supply(self):
        return self._amount(self.rate_supply)

    @property
    def amount_install(self):
        return self._amount(self.rate_install)

    @property
    def amount(self):
        return self._amount(self.rate_total)


class ProgressClaim(models.Model):
    """An interim payment application (IPA / IPC) — the QS values work done to
    date against the BOQ + approved variations, applies the contract's advance
    recovery and retention, and claims the balance from the client. Claims
    chain by seq: each carries the cumulative valuation forward, and the amount
    "now due" is this claim's net cumulative less the previous claim's.

    The money terms (advance %, recovery %, retention %, GST %) are snapshotted
    at creation so a signed claim's arithmetic never shifts if the project
    terms are later edited."""

    class Type(models.TextChoices):
        ADVANCE = "ADVANCE", "Advance payment"
        INTERIM = "INTERIM", "Interim"
        RELEASE = "RELEASE", "Retention release"
        FINAL = "FINAL", "Final account"

    class Basis(models.TextChoices):
        PERCENT = "PERCENT", "% complete"       # lump-sum valuation
        MEASURED = "MEASURED", "Measured qty"    # re-measurement valuation

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        SUBMITTED = "SUBMITTED", "Submitted"
        CERTIFIED = "CERTIFIED", "Certified"
        PAID = "PAID", "Paid"
        REJECTED = "REJECTED", "Rejected"

    project = models.ForeignKey(Project, on_delete=models.CASCADE,
                                related_name="claims")
    seq = models.IntegerField()
    ref = models.CharField(max_length=40)          # e.g. IPA-01, VO-02/IPA-01
    # A claim for ONE variation billed outside the main scope (owner
    # 2026-11-22): its own series (seq and `previous` run within the VO),
    # its lines are that VO's items, and the contract's advance % and
    # retention % apply to the VO's value. Blank = a main-contract claim.
    variation = models.ForeignKey(
        "Variation", on_delete=models.PROTECT, null=True, blank=True,
        related_name="claims")
    claim_type = models.CharField(max_length=8, choices=Type.choices,
                                  default=Type.INTERIM)
    basis = models.CharField(max_length=8, choices=Basis.choices,
                             default=Basis.PERCENT)
    work_done_upto = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.DRAFT)
    previous = models.ForeignKey("self", on_delete=models.SET_NULL, null=True,
                                 blank=True, related_name="+")
    # Money terms snapshotted from the project at creation.
    advance_pct = models.DecimalField(max_digits=5, decimal_places=2,
                                      default=0)   # advance as % of contract
    recovery_pct = models.DecimalField(max_digits=5, decimal_places=2,
                                       default=0)  # recovered per work done
    # Per-claim override of the CUMULATIVE advance recovered to date. Null =
    # use the rate formula; set it to recover less on a given claim (the client
    # allows more payable). Later claims catch up so the advance still fully
    # recovers.
    advance_recovered_override = models.DecimalField(
        max_digits=16, decimal_places=3, null=True, blank=True)
    retention_pct = models.DecimalField(max_digits=5, decimal_places=2,
                                        default=0)
    # Per-claim override of the CUMULATIVE retention HELD to date. Null = use the
    # rate formula; set it to pin the exact figure before the claim is certified
    # (owner 2026-07-27).
    retention_held_override = models.DecimalField(
        max_digits=16, decimal_places=3, null=True, blank=True)
    gst_pct = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    # Cumulative header figures the QS enters directly (IPA K2/K3, M2).
    material_on_site = models.DecimalField(max_digits=16, decimal_places=3,
                                           default=0)  # K2
    material_off_site = models.DecimalField(max_digits=16, decimal_places=3,
                                            default=0)  # K3
    retention_released = models.DecimalField(max_digits=16, decimal_places=3,
                                             default=0)  # M2 (cumulative)
    note = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    certified_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                     blank=True, related_name="+")
    certified_at = models.DateTimeField(null=True, blank=True)
    # Sequential tax-invoice number, assigned once the claim is certified (the
    # point a formal GST invoice can be raised for the client). P5.
    invoice_no = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["seq"]
        constraints = [
            models.UniqueConstraint(fields=["project", "seq"],
                                    condition=models.Q(variation__isnull=True),
                                    name="uniq_claim_seq_per_project"),
            models.UniqueConstraint(fields=["variation", "seq"],
                                    condition=models.Q(variation__isnull=False),
                                    name="uniq_claim_seq_per_variation"),
        ]

    def __str__(self):
        return f"{self.project.code}/{self.ref}"

    @property
    def is_certified(self):
        return self.status in (self.Status.CERTIFIED, self.Status.PAID)

    @property
    def ipc_ref(self):
        """Once certified, the application (IPA-NN) becomes the Interim Payment
        Certificate (IPC-NN) — the same document, 1:1 with the application
        (owner 2026-07-27)."""
        r = self.ref or ""
        if "IPA" in r:
            return r.replace("IPA", "IPC")
        if "ipa" in r:
            return r.replace("ipa", "ipc")
        if self.variation_id:
            return f"{self.variation.ref}/IPC-{self.seq:02d}"
        return f"IPC-{self.seq:02d}"


class ProgressClaimItem(models.Model):
    """One valued line within a claim — a cumulative %-complete (lump sum) or a
    cumulative measured quantity (re-measurement) against a BOQ item or an
    approved variation item. The contract price is read live from the linked
    item (both are locked once claiming starts). 'Current' value is derived by
    the service as this cumulative less the previous claim's."""

    class Source(models.TextChoices):
        BOQ = "BOQ", "BOQ"
        VO = "VO", "Variation"
        CAT = "CAT", "Unit category"   # unit-mode BOQ: claim per summary category

    claim = models.ForeignKey(ProgressClaim, on_delete=models.CASCADE,
                              related_name="items")
    source = models.CharField(max_length=3, choices=Source.choices)
    # PROTECT, not CASCADE: a QS unlocked a claimed-against BOQ and re-saved
    # it, which replaces every item wholesale — and took the 120 valued lines
    # of a PAID and a CERTIFIED claim with them, silently. The database now
    # refuses (owner 2026-08-15).
    boq_item = models.ForeignKey(BoqItem, on_delete=models.PROTECT, null=True,
                                 blank=True, related_name="+")
    variation_item = models.ForeignKey(VariationItem, on_delete=models.CASCADE,
                                       null=True, blank=True, related_name="+")
    # Unit-mode BOQ: a claim line is one summary category (priced per unit ×
    # quantity, or a lump bill) instead of a flat BOQ item. Null on the
    # conventional path, which is unchanged.
    boq_category = models.ForeignKey(BoqCategory, on_delete=models.PROTECT,
                                     null=True, blank=True, related_name="+")
    cumulative_pct = models.DecimalField(max_digits=6, decimal_places=2,
                                         null=True, blank=True)   # 0..100
    cumulative_qty = models.DecimalField(max_digits=14, decimal_places=3,
                                         null=True, blank=True)
    # Split-certified unit category only (category.has_split_rates):
    # cumulative_qty then counts units whose MATERIAL is claimed (delivered)
    # and this counts units whose WORKMANSHIP is claimed (installed) — the two
    # progress independently (owner 2026-08-10, MXM pool BOQ).
    cumulative_qty_install = models.DecimalField(max_digits=14,
                                                 decimal_places=3, null=True,
                                                 blank=True)

    class Meta:
        ordering = ["id"]

    @property
    def line(self):
        """The underlying priced item (BOQ item, variation item, or unit
        category)."""
        if self.source == self.Source.BOQ:
            return self.boq_item
        if self.source == self.Source.CAT:
            return self.boq_category
        return self.variation_item


class DeductionPreset(models.Model):
    """A non-inventory preset for a claim back-charge — the client-provided
    items/services deducted from a payment (e.g. diesel, materials, equipment
    rental). A pick-list to save re-typing; deductions themselves stay per-claim
    and free-form (they vary project to project)."""

    name = models.CharField(max_length=120, unique=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=100)

    class Meta:
        ordering = ["sort_order", "name"]

    def __str__(self):
        return self.name


class ClaimDeduction(models.Model):
    """A back-charge line on a claim (client-provided items/services), deducted
    flat — after GST — from the amount payable. Cumulative to date; 'present' is
    this claim's cumulative less the previous claim's line of the same label."""

    claim = models.ForeignKey(ProgressClaim, on_delete=models.CASCADE,
                              related_name="deductions")
    label = models.CharField(max_length=160)
    cumulative_amount = models.DecimalField(max_digits=16, decimal_places=3,
                                            default=0)
    # Most back charges are a GST-inclusive contra taken after GST. Some are
    # netted off the certified work itself, before GST is charged, so they
    # reduce the taxable amount (owner 2026-09-19).
    before_gst = models.BooleanField(default=False)
    # Not every deduction is a back charge. The client also WITHHOLDS a sum
    # against a pending snag or the like — not retention, not a charge —
    # and releases it when the work is done (owner 2026-10-07). It is netted
    # off the certified work like a before-GST line, so lowering its running
    # total on a later claim pays it back by itself; it is shown and
    # reported apart, under its own name.
    class Kind(models.TextChoices):
        BACK_CHARGE = "BACK_CHARGE", "Back charge"
        WITHHELD = "WITHHELD", "Amount withheld"

    kind = models.CharField(max_length=12, choices=Kind.choices,
                            default=Kind.BACK_CHARGE)
    sort_order = models.IntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "id"]

    def __str__(self):
        return f"{self.label}: {self.cumulative_amount}"


class CompanyBankAccount(models.Model):
    """A company bank account, used across the money flows: the 'account
    credited' on an official receipt (money-in) and the 'debit account' a
    payment voucher is paid from (money-out). Seeded from the legacy
    company_bank_* parameters; managed on the Company page. The primary
    account is the remittance ('pay to') account printed on client invoices."""

    label = models.CharField(max_length=80)        # e.g. "BML USD Current"
    bank_name = models.CharField(max_length=120, blank=True)
    branch = models.CharField(max_length=120, blank=True)
    account_name = models.CharField(max_length=120, blank=True)
    account_no = models.CharField(max_length=60, blank=True)
    currency = models.CharField(max_length=3, default="USD")
    swift = models.CharField(max_length=40, blank=True)
    iban = models.CharField(max_length=60, blank=True)
    is_active = models.BooleanField(default=True)
    is_primary = models.BooleanField(default=False)   # 'pay to' on invoices
    # Cash kept in the office, not an account at a bank (accounts
    # 2026-12-02): a voucher paid from it is paid in cash, and the books
    # credit Cash in hand rather than a bank.
    is_cash = models.BooleanField(default=False)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "id"]

    def __str__(self):
        return self.label


class OfficialReceipt(models.Model):
    """A finance-issued official receipt acknowledging money received from a
    client, allocated across one or more tax invoices (progress claims). Each
    allocation is a ClientReceipt line linked back here; a part payment has one
    line, a lump remittance settling several invoices has many."""

    class Method(models.TextChoices):
        TT = "TT", "Telegraphic transfer"
        CHEQUE = "CHEQUE", "Cheque"
        CASH = "CASH", "Cash"
        CARD = "CARD", "Card"
        OTHER = "OTHER", "Other"

    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="official_receipts")   # the client
    receipt_no = models.CharField(max_length=20, unique=True)    # OR-0001
    receipt_date = models.DateField()
    method = models.CharField(max_length=8, choices=Method.choices,
                              default=Method.TT)
    reference = models.CharField(max_length=120, blank=True)     # TT / cheque no
    bank_account = models.ForeignKey(CompanyBankAccount,
                                     on_delete=models.PROTECT, null=True,
                                     blank=True, related_name="+")
    currency = models.CharField(max_length=3, default="USD")
    note = models.TextField(blank=True)
    recorded_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-receipt_date", "-id"]

    @property
    def total(self):
        from decimal import Decimal
        return sum((r.amount for r in self.receipts.all()), Decimal("0"))

    def __str__(self):
        return self.receipt_no


class ClientReceipt(models.Model):
    """Money received from the client against a certified claim (the money-IN
    completion, P4). Contracts are USD, so receipts are USD. A receipt is tied
    to the interim claim (IPA) it settles, and to the project for the revenue
    roll-up. When issued as part of an official receipt it points back to it;
    a standalone quick-record (QS) leaves official_receipt null."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE,
                                related_name="receipts")
    claim = models.ForeignKey(ProgressClaim, on_delete=models.SET_NULL,
                              null=True, blank=True, related_name="receipts")
    # A receipt settles EITHER a progress-claim invoice OR a standalone manual
    # invoice (historical or Planet-issued). Exactly one of claim/manual_invoice
    # is set; project is always the account's project.
    manual_invoice = models.ForeignKey("ManualInvoice",
                                        on_delete=models.SET_NULL, null=True,
                                        blank=True, related_name="receipts")
    official_receipt = models.ForeignKey(OfficialReceipt,
                                         on_delete=models.CASCADE, null=True,
                                         blank=True, related_name="receipts")
    amount = models.DecimalField(max_digits=16, decimal_places=2)  # USD
    currency = models.CharField(max_length=3, default="USD")
    received_on = models.DateField()
    reference = models.CharField(max_length=120, blank=True)  # bank / TT ref
    note = models.TextField(blank=True)
    recorded_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-received_on", "-id"]

    def __str__(self):
        return f"{self.project.code} receipt {self.amount} {self.currency}"


class TradingReceipt(models.Model):
    """Money in from a trading customer, on the company's shared official
    receipt series (OR-nnnn), allocated across that customer's invoices
    oldest-first (blueprint §7.6). Its own table because the project
    receipt is keyed to a site; the number and the printed receipt are the
    same."""

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT,
                                 related_name="receipts")
    receipt_no = models.CharField(max_length=20, unique=True)
    receipt_date = models.DateField()
    method = models.CharField(max_length=8, choices=OfficialReceipt.Method.choices,
                              default="TT")
    reference = models.CharField(max_length=120, blank=True)
    bank_account = models.ForeignKey(CompanyBankAccount, on_delete=models.PROTECT,
                                     null=True, blank=True, related_name="+")
    currency = models.CharField(max_length=3, default="MVR")
    note = models.TextField(blank=True)
    recorded_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-receipt_date", "-id"]

    @property
    def total(self):
        return sum((l.amount for l in self.lines.all()), Decimal("0"))


class TradingReceiptLine(models.Model):
    """One allocation of a receipt: to an issued tax invoice, or — an advance
    paid against the pro-forma before anything is delivered — on account of
    the won order, to be applied to its tax invoices as they issue."""
    receipt = models.ForeignKey(TradingReceipt, on_delete=models.CASCADE,
                                related_name="lines")
    invoice = models.ForeignKey(TradingInvoice, on_delete=models.PROTECT,
                                null=True, blank=True, related_name="receipts")
    order = models.ForeignKey(TradingOrder, on_delete=models.PROTECT,
                              null=True, blank=True, related_name="advance_receipts")
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        ordering = ["id"]


def vehicle_photo_path(instance, filename):
    return f"fleet/{instance.reg_no or instance.id}/{filename}"


def vehicle_doc_path(instance, filename):
    return f"fleet/{instance.vehicle.reg_no or instance.vehicle_id}/docs/{filename}"


class Vehicle(models.Model):
    """A heavy vehicle in the rental fleet (MARINE_BUILD_BRIEF.md §4): its
    rate card, and its cost centre — every running cost it causes posts
    against it, so it earns and spends as one line of the fleet P&L."""

    class Status(models.TextChoices):
        AVAILABLE = "AVAILABLE"
        ON_HIRE = "ON_HIRE"
        MAINTENANCE = "MAINTENANCE"
        OFF_ROAD = "OFF_ROAD"
        DISPOSED = "DISPOSED"

    class FuelBasis(models.TextChoices):
        WITH_FUEL = "WITH_FUEL", "Fuel included in the rate"
        WITHOUT_FUEL = "WITHOUT_FUEL", "Customer supplies fuel"

    reg_no = models.CharField(max_length=30, unique=True)          # registration / plate
    fleet_no = models.CharField(max_length=20, blank=True)          # the company's own number
    vehicle_class = models.CharField(max_length=60)                 # excavator, tipper, crane…
    make = models.CharField(max_length=60, blank=True)
    model = models.CharField(max_length=60, blank=True)
    year = models.PositiveIntegerField(null=True, blank=True)
    capacity = models.CharField(max_length=60, blank=True)          # 20 t, 1.2 m³ bucket…
    engine_no = models.CharField(max_length=60, blank=True)
    chassis_no = models.CharField(max_length=60, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.AVAILABLE)
    photo = models.FileField(upload_to=vehicle_photo_path, null=True, blank=True)
    # Rate card — what the vehicle earns. Daily is the billing basis (owner
    # 2026-09-25); the others cover the odd job.
    rate_currency = models.CharField(max_length=3, default="MVR")
    rate_hourly = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    rate_daily = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    rate_weekly = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    rate_monthly = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    operator_included = models.BooleanField(default=True)
    operator_rate_daily = models.DecimalField(max_digits=12, decimal_places=2,
                                              null=True, blank=True)   # when not included
    minimum_charge_days = models.PositiveIntegerField(default=1)
    fuel_basis = models.CharField(max_length=12, choices=FuelBasis.choices,
                                  default=FuelBasis.WITHOUT_FUEL)
    # Cost centre identity: opening book value and the acquisition, for the
    # fleet P&L; running costs arrive as postings against the vehicle.
    purchase_date = models.DateField(null=True, blank=True)
    purchase_cost = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    hour_meter = models.DecimalField(max_digits=10, decimal_places=1, null=True, blank=True)
    default_operator = models.ForeignKey("Employee", on_delete=models.SET_NULL, null=True,
                                         blank=True, related_name="+")
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["fleet_no", "reg_no"]

    def __str__(self):
        return f"{self.fleet_no or self.reg_no} {self.vehicle_class}"


class VehicleDocument(models.Model):
    """Registration, insurance, roadworthiness, permits — with the expiry
    the fleet is alerted on at 30 and 7 days and when overdue."""

    class Kind(models.TextChoices):
        REGISTRATION = "REGISTRATION", "Registration"
        INSURANCE = "INSURANCE", "Insurance"
        ROADWORTHINESS = "ROADWORTHINESS", "Roadworthiness"
        PERMIT = "PERMIT", "Permit / licence"
        OTHER = "OTHER", "Other"

    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="documents")
    kind = models.CharField(max_length=15, choices=Kind.choices)
    reference = models.CharField(max_length=80, blank=True)         # policy / cert number
    issued_on = models.DateField(null=True, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    file = models.FileField(upload_to=vehicle_doc_path, null=True, blank=True)
    notes = models.TextField(blank=True)
    alert_level = models.CharField(max_length=8, blank=True)         # last alert fired: 30 / 7 / OVERDUE
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["vehicle_id", "kind", "-expires_on"]


def agreement_path(instance, filename):
    return f"fleet/agreements/{instance.ref}/{filename}"


def register_path(instance, filename):
    return f"fleet/register/{instance.agreement.ref}/{filename}"


class RentalAgreement(models.Model):
    """A hire contract with a customer (MARINE_BUILD_BRIEF.md §4): the
    vehicles, their agreed daily rates, the period, the deposit and the
    terms, printed on the company's letterhead. Activation puts the vehicles
    on hire; the daily register runs under it; invoices bill from the
    register."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT"
        ACTIVE = "ACTIVE"
        COMPLETED = "COMPLETED"
        TERMINATED = "TERMINATED"

    class Cycle(models.TextChoices):
        MONTHLY = "MONTHLY", "Monthly, in arrears"
        ON_COMPLETION = "ON_COMPLETION", "On completion of the hire"

    ref = models.CharField(max_length=20, unique=True)                 # 2026-RA-001
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT,
                                 related_name="rental_agreements")
    title = models.TextField(blank=True)                               # the job / site
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.DRAFT)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)                 # NULL = open-ended
    billing_cycle = models.CharField(max_length=14, choices=Cycle.choices,
                                     default=Cycle.MONTHLY)
    currency = models.CharField(max_length=3, default="MVR")
    deposit = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    # Borne by the hirer: mobilisation goes on the hire's first invoice,
    # demobilisation on its last (owner 2026-11-30).
    mobilisation_charge = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    demobilisation_charge = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    # Whether this hire's invoices charge GST. Per agreement, not per
    # customer or per company: a company below the registration threshold
    # charges none, and may register part-way through its hires (owner
    # 2026-11-30). A new agreement starts from whether the company's TIN is
    # a GST TIN.
    charge_gst = models.BooleanField(default=False)
    site_location = models.TextField(blank=True)                        # where the vehicles work
    customer_rep = models.TextField(blank=True)                         # who approves the register
    customer_rep_phone = models.TextField(blank=True)
    customer_po = models.TextField(blank=True)
    payment_terms = models.TextField(blank=True)
    extra_terms = models.TextField(blank=True)                          # one per line
    # The long-form agreement: the company's standard clauses copied here at
    # creation, each {heading, text}, edited per agreement while a draft so
    # what does not apply is struck out (owner 2026-09-25).
    clauses = models.JSONField(default=list, blank=True)
    notes = models.TextField(blank=True)
    pdf = models.FileField(upload_to=agreement_path, null=True, blank=True)
    signed_copy = models.FileField(upload_to=agreement_path, null=True, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    activated_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                     blank=True, related_name="+")
    activated_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    close_reason = models.TextField(blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"{self.ref} {self.customer.name}"


class RentalAgreementVehicle(models.Model):
    """One vehicle on an agreement, at its agreed rate (defaults from the
    rate card; the manager may negotiate it off the card)."""

    agreement = models.ForeignKey(RentalAgreement, on_delete=models.CASCADE,
                                  related_name="vehicles")
    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT,
                                related_name="agreement_lines")
    rate_daily = models.DecimalField(max_digits=12, decimal_places=2)
    operator_included = models.BooleanField(default=True)
    operator_rate_daily = models.DecimalField(max_digits=12, decimal_places=2,
                                              null=True, blank=True)
    from_date = models.DateField(null=True, blank=True)                 # within the agreement
    to_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [models.UniqueConstraint(fields=["agreement", "vehicle"],
                                               name="uniq_agreement_vehicle")]


class HireLog(models.Model):
    """The daily register: one line per vehicle per day under an agreement.
    Worked and standby days bill at the agreed daily rate; breakdown and
    off-hire days do not and count against the vehicle's availability. The
    customer's representative approves the register at their site; a day
    bills only once approved (owner 2026-09-25)."""

    class State(models.TextChoices):
        WORKED = "WORKED", "Worked"
        STANDBY = "STANDBY", "Standby (billable)"
        BREAKDOWN = "BREAKDOWN", "Breakdown"
        OFF_HIRE = "OFF_HIRE", "Off hire"

    BILLABLE = ("WORKED", "STANDBY")

    agreement = models.ForeignKey(RentalAgreement, on_delete=models.PROTECT,
                                  related_name="register")
    line = models.ForeignKey(RentalAgreementVehicle, on_delete=models.PROTECT,
                             related_name="register")
    date = models.DateField()
    state = models.CharField(max_length=10, choices=State.choices, default=State.WORKED)
    hours = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    operator = models.ForeignKey("Employee", on_delete=models.SET_NULL, null=True,
                                 blank=True, related_name="+")
    remarks = models.TextField(blank=True)
    entered_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    entered_at = models.DateTimeField(auto_now=True)
    approved = models.BooleanField(default=False)
    approved_by = models.TextField(blank=True)                          # the customer's rep
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_via = models.CharField(max_length=8, blank=True)           # APP / PAPER
    signed_register = models.FileField(upload_to=register_path, null=True, blank=True)
    invoice = models.ForeignKey("RentalInvoice", on_delete=models.SET_NULL, null=True,
                                blank=True, related_name="days")

    class Meta:
        ordering = ["date", "line_id"]
        constraints = [models.UniqueConstraint(fields=["line", "date"],
                                               name="uniq_hirelog_line_day")]

    @property
    def billable(self):
        return self.state in self.BILLABLE


def rental_inv_path(instance, filename):
    return f"fleet/invoices/{instance.ref}/{filename}"


class RentalInvoice(models.Model):
    """A tax invoice on the company INV series for the approved billable days
    of one agreement over a period (MARINE_BUILD_BRIEF.md §4, phase 5). Each
    register day it bills points back at it, so nothing bills twice; voiding
    frees the days."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT"
        ISSUED = "ISSUED"
        PAID = "PAID"
        VOID = "VOID"

    agreement = models.ForeignKey(RentalAgreement, on_delete=models.PROTECT,
                                  related_name="invoices")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT,
                                 related_name="rental_invoices")
    ref = models.CharField(max_length=20, unique=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.DRAFT)
    invoice_date = models.DateField()
    due_date = models.DateField(null=True, blank=True)
    period_from = models.DateField()
    period_to = models.DateField()
    currency = models.CharField(max_length=3, default="MVR")
    charges = models.JSONField(default=list, blank=True)    # [{kind, label, amount}]
    snapshot = models.JSONField(default=dict)               # customer block + vehicle rows
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    gst_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    gst = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    pdf = models.FileField(upload_to=rental_inv_path, null=True, blank=True)
    posting_ids = models.JSONField(default=list, blank=True)
    void_reason = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    issued_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="+")
    issued_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]

    @property
    def is_live(self):
        return self.status in ("ISSUED", "PAID")


class RentalReceipt(models.Model):
    """Money in from a rental customer on the company's official receipt
    series, allocated across that customer's rental invoices oldest-first.
    Its own table, like the trading receipt, so the rental book stays
    walled; the number and the printed receipt are the company's."""

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT,
                                 related_name="rental_receipts")
    receipt_no = models.CharField(max_length=20, unique=True)
    receipt_date = models.DateField()
    method = models.CharField(max_length=8, choices=OfficialReceipt.Method.choices,
                              default="TT")
    reference = models.CharField(max_length=120, blank=True)
    bank_account = models.ForeignKey(CompanyBankAccount, on_delete=models.PROTECT,
                                     null=True, blank=True, related_name="+")
    currency = models.CharField(max_length=3, default="MVR")
    note = models.TextField(blank=True)
    recorded_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-receipt_date", "-id"]

    @property
    def total(self):
        return sum((l.amount for l in self.lines.all()), Decimal("0"))


class RentalReceiptLine(models.Model):
    receipt = models.ForeignKey(RentalReceipt, on_delete=models.CASCADE, related_name="lines")
    invoice = models.ForeignKey(RentalInvoice, on_delete=models.PROTECT, related_name="receipts")
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        ordering = ["id"]


class MaintenanceJob(models.Model):
    """A job card on a vehicle (MARINE_BUILD_BRIEF.md §4, phase 6): what was
    done, when, by whom, the hour meter and the downtime. The money is not
    typed here — the PYRs for parts and outside work carry the vehicle (and
    this card) and post to its cost centre through the ordinary chain."""

    class Kind(models.TextChoices):
        SERVICE = "SERVICE", "Scheduled service"
        REPAIR = "REPAIR", "Repair"
        INSPECTION = "INSPECTION", "Inspection"
        TYRES = "TYRES", "Tyres / tracks"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        OPEN = "OPEN"
        CLOSED = "CLOSED"

    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, related_name="jobs")
    ref = models.CharField(max_length=20, unique=True)               # YYYY-MJ-001
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.REPAIR)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.OPEN)
    opened_on = models.DateField()
    closed_on = models.DateField(null=True, blank=True)
    hour_meter_at = models.DecimalField(max_digits=10, decimal_places=1, null=True, blank=True)
    description = models.TextField()                                 # the fault / the service due
    work_done = models.TextField(blank=True)
    vendor = models.CharField(max_length=120, blank=True)            # workshop, if outside
    downtime_days = models.PositiveIntegerField(null=True, blank=True)
    next_service_hours = models.DecimalField(max_digits=10, decimal_places=1, null=True, blank=True)
    next_service_date = models.DateField(null=True, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    closed_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True,
                                  related_name="+")

    class Meta:
        ordering = ["-opened_on", "-id"]


class ManualInvoice(models.Model):
    """A client tax invoice recorded directly in Planet, NOT derived from a
    progress claim — so a mid-flight project can be tracked without rebuilding
    its BOQ and past claims. Two kinds:

      * HISTORICAL — an invoice raised before the project came onto Planet:
        back-dated to its real date (so aging is exact), the client's own
        invoice number, record-only (optionally with the actual invoice PDF
        attached). Nothing is printed.
      * ISSUED — an invoice raised on Planet for an off-system (old-way) claim:
        a Planet invoice number and a generated tax-invoice PDF.

    Either way it feeds the same receivables aging / statement / receipts as a
    claim invoice. The account is the project's site (client); contracts are
    USD. Void instead of deleting so the number is never silently reused."""

    class Origin(models.TextChoices):
        HISTORICAL = "HISTORICAL", "Historical (recorded)"
        ISSUED = "ISSUED", "Issued on Planet"

    # Drafted, submitted, approved by a Director; only an approved invoice is
    # owed — receivables, receipts and the books read nothing else. Returned
    # goes back to DRAFT with a note; an approved one with no receipt can be
    # reopened as a revision (owner 2026-10-31).
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        SUBMITTED = "SUBMITTED", "Submitted"
        APPROVED = "APPROVED", "Approved"

    project = models.ForeignKey(Project, on_delete=models.PROTECT,
                                related_name="manual_invoices")
    origin = models.CharField(max_length=10, choices=Origin.choices)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.DRAFT, db_index=True)
    revision = models.IntegerField(default=0)
    return_note = models.TextField(blank=True)
    submitted_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                     blank=True, related_name="+")
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    # client's own, or Planet INV- (blank on an ISSUED draft: the number is
    # given at approval, so a draft never burns one)
    invoice_no = models.CharField(max_length=40, blank=True)
    invoice_date = models.DateField()              # real (back-datable) date
    # When it falls due; blank = due on the invoice date.
    due_date = models.DateField(null=True, blank=True)
    currency = models.CharField(max_length=3, default="USD")
    # The money is built up from the line items: net = Σ lines, GST = net ×
    # gst_pct, amount (total receivable) = net + GST. All three are stored so
    # receivables reads them directly; the service always recomputes them from
    # the lines on save. (Legacy rows may carry only `amount`.)
    gst_pct = models.DecimalField(max_digits=5, decimal_places=2, default=8)
    net_amount = models.DecimalField(max_digits=16, decimal_places=2,
                                     null=True, blank=True)
    gst_amount = models.DecimalField(max_digits=16, decimal_places=2,
                                     null=True, blank=True)
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    description = models.CharField(max_length=300, blank=True)
    note = models.TextField(blank=True)
    # The actual client invoice document (HISTORICAL record-keeping).
    attachment = models.FileField(upload_to="manual-invoices/", null=True,
                                  blank=True)
    is_void = models.BooleanField(default=False)
    # The claim that takes this invoice over. Work is often billed before the
    # claim that covers it can be raised — an advance against a signed LOA,
    # where the bonds and the advance claim take weeks — so the QS invoices
    # it directly. When that claim is finally certified it bills the same
    # money, and without a link the client owes it twice: receivables reads
    # certified claims AND manual invoices. Linking closes this one at the
    # moment the claim is certified (owner 2026-09-01, SFR CASUAL).
    superseded_by = models.ForeignKey(
        "ProgressClaim", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="superseded_invoices")
    superseded_at = models.DateTimeField(null=True, blank=True)
    # The other way round: this invoice IS the billing of (part of) a claim,
    # and the claim issues no invoice of its own. SFR CASUAL's 40% advance
    # (IPA-01) went to the client as two invoices — 20% when the LOA was
    # signed and the balance once the policy documents were in — so the
    # claim carries the certificate and these carry the money (owner
    # 2026-10-24).
    bills_claim = models.ForeignKey(
        "ProgressClaim", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="billing_invoices")
    # The site whose client THIS invoice is addressed to, when it is not the
    # project's. One job, one claim, certified once — and billed to two of
    # the owner's companies, each under its own letter of award: the claim
    # is billed through two invoices and each names its own company (owner
    # 2026-12-23). Empty = the project's client. Read through
    # core/billing.py.
    bill_to_site = models.ForeignKey(
        Site, on_delete=models.PROTECT, null=True, blank=True,
        related_name="billed_invoices")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-invoice_date", "-id"]

    def __str__(self):
        return f"{self.invoice_no} ({self.project.code})"

    @property
    def effective_due_date(self):
        return self.due_date or self.invoice_date


class ManualInvoiceLine(models.Model):
    """One charge on a manual invoice — a project can be billed for several
    unrelated things on one invoice (equipment rental, food provision to other
    contractors, etc.). qty × unit_price builds the line amount; GST is applied
    once on the invoice net, not per line."""

    class Kind(models.TextChoices):
        CHARGE = "CHARGE", "Charge"
        # advance recovery, retention, a back charge: stored NEGATIVE, taken
        # off before GST (the taxable net) or after it (owner 2026-10-31)
        DEDUCTION = "DEDUCTION", "Deduction"

    invoice = models.ForeignKey(ManualInvoice, on_delete=models.CASCADE,
                                related_name="lines")
    kind = models.CharField(max_length=10, choices=Kind.choices,
                            default=Kind.CHARGE)
    before_gst = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)
    description = models.CharField(max_length=300)
    quantity = models.DecimalField(max_digits=14, decimal_places=3,
                                   null=True, blank=True)
    unit_price = models.DecimalField(max_digits=16, decimal_places=2,
                                     null=True, blank=True)
    amount = models.DecimalField(max_digits=16, decimal_places=2)

    class Meta:
        ordering = ["sort_order", "id"]


# ===== Project cost control (§6C) — the Committed/Incurred/Paid ledger =====


class CostHead(models.Model):
    """Company-wide cost head master (§6C.1). is_pool marks the three HO
    pools (General Stock, Foreign Exchange, Stock Adjustment) that are
    never charged to a project — a small, enforceable deviation from the
    Technical Design schema, recorded in DECISIONS.md (M6)."""

    # What the CODE knows a head by. The name used to be the key: nine heads
    # were looked up by their exact text, so renaming "Materials" would have
    # crashed the purchase-order posting and renaming the GST head would have
    # silently stopped GST recovery. The code is fixed and internal; the name
    # is the owner's to change (owner 2026-09-07).
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=60, unique=True)
    sort_order = models.IntegerField(default=100)
    # Where this head's costs land in the books when operations are posted
    # (core/posting.py). Blank = the usual account for the head, if it has
    # one; a head with neither is held back until the accountant maps it.
    ledger_account = models.ForeignKey("LedgerAccount",
                                       on_delete=models.SET_NULL, null=True,
                                       blank=True, related_name="+")
    is_pool = models.BooleanField(default=False)  # HO pool, never a project
    is_active = models.BooleanField(default=True)
    # A head the code depends on: it may be renamed and reordered, never
    # deleted or switched off, because a posting path reaches for it by code.
    is_system = models.BooleanField(default=False)
    # A company running cost — office rent, head-office salaries, licences —
    # that no project causes. It is kept OUT of every site/project cost
    # report and totalled on its own instead, because charging it to whatever
    # site happened to raise the payment misstates that project's cost
    # (owner 2026-09-07).
    overhead = models.BooleanField(default=False)
    # A project-commercial cost head (Insurance & Bonds, …): its payment
    # requests skip the site PM and go straight to the Director for approval,
    # then Finance — never the site payment chain (owner 2026-08-04).
    commercial = models.BooleanField(default=False)
    # A trading-book head (Cost of sales, Revenue, Output GST, delivery). It
    # never appears in a project picker or a project report; the trading arm
    # reaches for it by code (TRADING_BUILD_BRIEF.md §5).
    trading = models.BooleanField(default=False)
    # A rental-book head (vehicle revenue, maintenance, fuel, operator
    # wages, insurance): the fleet's, never a project's.
    rental = models.BooleanField(default=False)

    class Meta:
        ordering = ["sort_order", "name"]

    def __str__(self):
        return self.name


class CostPosting(models.Model):
    """One row per cost event, per state (§6C.2, Technical Design §4A).
    Append-only: never edited; a correction is a new reversal row with a
    negative amount and reversal_of set. The posting service in
    core/costing.py is the ONLY writer."""

    class State(models.TextChoices):
        COMMITTED = "COMMITTED"
        INCURRED = "INCURRED"
        PAID = "PAID"

    class Source(models.TextChoices):
        PR = "PR"
        PYR = "PYR"
        PETTY_CASH = "PETTY_CASH"
        STAFF = "STAFF"
        IPR = "IPR"            # Phase 1B
        STORE_ISSUE = "STORE_ISSUE"  # Phase 1B
        FX = "FX"             # Phase 1B
        STOCK_ADJ = "STOCK_ADJ"      # Phase 1B
        SUBCONTRACT = "SUBCONTRACT"  # subcontractor valuations (SVC)
        SALE = "SALE"                # trading revenue / output GST / credit notes
        RENT = "RENT"                # rent the company pays (core/rent.py)
        UTILITY = "UTILITY"          # phone and utility bills (core/bills.py)

    class Book(models.TextChoices):
        PROJECT = "PROJECT"
        TRADING = "TRADING"
        RENTAL = "RENTAL"      # heavy-vehicle rental: vehicle cost centres

    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="cost_postings")
    cost_head = models.ForeignKey(CostHead, on_delete=models.PROTECT,
                                  related_name="postings")
    # The ledger wall (TRADING_BUILD_BRIEF.md §5): every posting belongs to
    # one book. Project cost control, the portfolio roll-up and the overhead
    # totals read the PROJECT book only; the trading arm's revenue, cost of
    # sales and GST live in TRADING and never reach a project figure.
    book = models.CharField(max_length=8, choices=Book.choices,
                            default=Book.PROJECT, db_index=True)
    # The vehicle cost centre a RENTAL posting belongs to (maintenance,
    # fuel, operator wages, insurance) — never set on a project posting.
    vehicle = models.ForeignKey("Vehicle", on_delete=models.PROTECT, null=True,
                                blank=True, related_name="postings")
    state = models.CharField(max_length=10, choices=State.choices)
    source = models.CharField(max_length=12, choices=Source.choices)
    amount = models.DecimalField(max_digits=14, decimal_places=2)  # -ve = rev
    currency = models.CharField(max_length=3, default="MVR")
    posted_on = models.DateField()
    # Provenance — exactly one of these identifies the source event
    document = models.ForeignKey(Document, on_delete=models.PROTECT,
                                 null=True, blank=True, related_name="+")
    document_line = models.ForeignKey(DocumentLine, on_delete=models.PROTECT,
                                      null=True, blank=True, related_name="+")
    petty_cash_entry = models.ForeignKey("PettyCashEntry",
                                         on_delete=models.PROTECT, null=True,
                                         blank=True, related_name="+")
    ipr_line = models.ForeignKey("ImportOrderLine", on_delete=models.PROTECT,
                                 null=True, blank=True, related_name="+")
    rent_due = models.ForeignKey("RentDue", on_delete=models.PROTECT,
                                 null=True, blank=True,
                                 related_name="cost_postings")
    bill_charge = models.ForeignKey("BillCharge", on_delete=models.PROTECT,
                                    null=True, blank=True,
                                    related_name="cost_postings")
    ipr_milestone = models.ForeignKey("ImportPaymentMilestone",
                                      on_delete=models.PROTECT, null=True,
                                      blank=True, related_name="+")
    # sin_line FK added with its Phase 1B module
    # What created a labour or import posting (owner 2026-10-12). A payroll
    # run's lock and its payment carry the run, a per-person salary transfer
    # the line, an import cleared at Malé its shipment — so a lock replaces
    # the attendance estimate and its OWN earlier posting, never another
    # run's payroll, and a cleared shipment's cost can be kept in step with
    # its landed cost.
    payroll_run = models.ForeignKey("PayrollRun", on_delete=models.PROTECT,
                                    null=True, blank=True,
                                    related_name="cost_postings")
    payroll_line = models.ForeignKey("PayrollLine", on_delete=models.PROTECT,
                                     null=True, blank=True,
                                     related_name="cost_postings")
    import_shipment = models.ForeignKey("ImportShipment",
                                        on_delete=models.PROTECT, null=True,
                                        blank=True,
                                        related_name="cost_postings")
    # The voucher line (one payment, or one part of a payment) a Paid row was
    # posted for, so a part can be reversed alone (owner 2026-10-27).
    voucher_line = models.ForeignKey("PaymentVoucherLine",
                                     on_delete=models.PROTECT, null=True,
                                     blank=True, related_name="postings")
    is_stock_pool = models.BooleanField(default=False)  # HO pool posting
    staff_year = models.IntegerField(null=True, blank=True)
    staff_month = models.IntegerField(null=True, blank=True)
    work_package = models.TextField(blank=True)  # Phase 2 BOQ dimension
    reversal_of = models.ForeignKey("self", on_delete=models.PROTECT,
                                    null=True, blank=True,
                                    related_name="reversals")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["site", "state", "cost_head", "posted_on"]),
            models.Index(fields=["document"]),
        ]


class PaymentRequest(models.Model):
    """PYR cost-bearing fields, typed for querying (§5.9, Technical Design
    §2). The form's descriptive content lives in the document revision
    payload; the money and workflow fields live here. One row per PYR
    document."""

    class Type(models.TextChoices):
        DIRECT = "DIRECT", "Direct payment"
        ADVANCE = "ADVANCE", "Advance"
        REIMBURSEMENT = "REIMBURSEMENT", "Reimbursement"
        PETTY_CASH_REPLENISH = "PETTY_CASH_REPLENISH", "Petty cash replenishment"
        PERMIT_RENEWAL = "PERMIT_RENEWAL", "Work-permit renewal"

    class Method(models.TextChoices):
        BANK = "BANK", "Bank transfer"
        CASH = "CASH", "Cash"
        CHEQUE = "CHEQUE", "Cheque"

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    primary_key=True,
                                    related_name="payment_request")
    # A payment made against a subcontract. Everything paid under an
    # agreement — an up-front advance, an on-account part payment, anything —
    # is netted off the next valuation, so an advance needs no special
    # machinery: it is simply money paid before work was certified (owner
    # 2026-08-13).
    subcontract_agreement = models.ForeignKey(
        "SubcontractAgreement", on_delete=models.PROTECT, null=True,
        blank=True, related_name="payments")
    payment_type = models.CharField(max_length=24, choices=Type.choices,
                                    default=Type.DIRECT)
    # The vehicle cost centre a fleet cost belongs to (a rental cost head
    # requires one) and the job card it was done under, if any
    # (MARINE_BUILD_BRIEF.md §4, phase 6).
    vehicle = models.ForeignKey("Vehicle", on_delete=models.PROTECT, null=True,
                                blank=True, related_name="payment_requests")
    maintenance_job = models.ForeignKey("MaintenanceJob", on_delete=models.SET_NULL,
                                        null=True, blank=True, related_name="payment_requests")
    cost_head = models.ForeignKey(CostHead, on_delete=models.PROTECT,
                                  related_name="payment_requests")
    # A capitalized PYR pays a cost that is recognised elsewhere (an import
    # charge already in the material's landed cost), so it posts NOTHING to the
    # cost ledger — same idea as a salary advance (import-charge-payments).
    is_capitalized = models.BooleanField(default=False)
    # What the money IS, not merely what it was spent on (owner 2026-11-10:
    # head office showed USD 1.9m of "cost" that was mostly dollars bought
    # for rufiyaa, GST handed to MIRA and cheques honouring orders the sites
    # had already booked). A COST request posts to the project ledger as it
    # always did. The other kinds post to a Head Office pool head, which
    # every cost report ignores, or — a PAYABLE_SETTLEMENT — post nothing of
    # their own because the payables they pay post the Paid leg at their
    # own site.
    class Booking(models.TextChoices):
        COST = "COST", "Cost"
        CURRENCY_EXCHANGE = "CURRENCY_EXCHANGE", "Currency exchange"
        GST_SETTLEMENT = "GST_SETTLEMENT", "GST / tax payment"
        PRIOR_PERIOD = "PRIOR_PERIOD", "Prior-period creditor"
        PAYABLE_SETTLEMENT = "PAYABLE_SETTLEMENT", "Settles payables"

    booking = models.CharField(max_length=20, choices=Booking.choices,
                               default=Booking.COST)
    payee = models.TextField()
    payment_method = models.CharField(max_length=16, choices=Method.choices,
                                      default=Method.BANK)
    payee_account = models.TextField(blank=True)
    currency = models.CharField(max_length=3, default="MVR")   # MVR or USD
    # The approval chain (§7.1). Usually set from who raised it (owner
    # 2026-07-31), except COMMERCIAL which is set from the cost head:
    #   SITE       → PM → Director → voucher   (site teams, MVR only)
    #   CENTRAL    → voucher only              (HO Purchasing/HR/QS/Director)
    #   FINANCE    → voucher only              (Accounts-initiated rent/salary)
    #   COMMERCIAL → Director → voucher        (Insurance & Bonds cost head; NO
    #                site PM, whoever raises it — owner 2026-08-04)
    origin = models.CharField(max_length=12, default="SITE")
    amount_requested = models.DecimalField(max_digits=14, decimal_places=2)
    required_by = models.DateField(null=True, blank=True)
    purpose = models.TextField()
    is_urgent = models.BooleanField(default=False)
    urgent_reason = models.TextField(blank=True)
    has_supporting_doc = models.BooleanField(default=False)
    no_doc_reason = models.TextField(blank=True)  # mandatory when no doc
    override_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    # Signatory gate (§7.5) — the commitment point
    authorised_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                      null=True, blank=True, related_name="+")
    authorised_at = models.DateTimeField(null=True, blank=True)
    authorise_note = models.TextField(blank=True)
    authorised_under_threshold = models.BooleanField(default=False)
    # Return for review (§7.5a) — before commitment, posts nothing
    returned_reason = models.CharField(max_length=24, blank=True)
    returned_note = models.TextField(blank=True)
    returned_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    returned_at = models.DateTimeField(null=True, blank=True)
    # Withdrawal of authorisation (§7.5b) — Finance only, posts reversals
    withdrawn_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                     blank=True, related_name="+")
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    withdrawn_reason = models.TextField(blank=True)
    # Finance execution. amount_paid is in `currency`; for a USD request
    # fx_rate is the MVR-per-USD rate applied when paying, so the cost ledger
    # (MVR) receives amount_paid * fx_rate (owner 2026-07-13).
    amount_paid = models.DecimalField(max_digits=14, decimal_places=2,
                                      null=True, blank=True)
    fx_rate = models.DecimalField(max_digits=12, decimal_places=4, null=True,
                                  blank=True)
    paid_date = models.DateField(null=True, blank=True)
    payment_ref = models.TextField(blank=True)
    variance_reason = models.TextField(blank=True)
    paid_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                blank=True, related_name="+")
    # A balance left unpaid on purpose — a discount, a short delivery —
    # closed by Finance with a reason (owner 2026-10-27).
    closed_amount = models.DecimalField(max_digits=14, decimal_places=2,
                                        null=True, blank=True)
    closed_reason = models.CharField(max_length=300, blank=True)
    closed_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="+")
    closed_at = models.DateTimeField(null=True, blank=True)
    # Advances settlement
    is_settled = models.BooleanField(null=True, blank=True)
    settled_at = models.DateTimeField(null=True, blank=True)
    settlement_note = models.TextField(blank=True)
    # The cycle a petty-cash replenishment PYR restores (M6e); null for a
    # normal PYR
    petty_cash_cycle = models.ForeignKey("PettyCashCycle",
                                         on_delete=models.PROTECT, null=True,
                                         blank=True,
                                         related_name="replenishments")

    def __str__(self):
        return f"{self.document.ref} — {self.payee}"


class Payable(models.Model):
    """A credit-purchase obligation created at signatory authorisation of a
    PR, cleared when Finance settles it on terms (§4A). One per credit
    vendor row."""

    # the PR, the SVC or the payroll PYR it arises from — none for a rent due
    document = models.ForeignKey(Document, on_delete=models.PROTECT,
                                 null=True, blank=True,
                                 related_name="payables")
    document_line = models.ForeignKey(DocumentLine, on_delete=models.PROTECT,
                                      null=True, blank=True, related_name="+")
    # A period's rent falling due on something the company rents: raised by
    # the rent module so Finance can put it on a voucher (owner 2026-10-02).
    rent_due = models.OneToOneField("RentDue", on_delete=models.PROTECT,
                                    null=True, blank=True,
                                    related_name="payable")
    # One month's bill on a phone or utility account (core/bills.py).
    bill_charge = models.OneToOneField("BillCharge", on_delete=models.PROTECT,
                                       null=True, blank=True,
                                       related_name="payable")
    # A salary payable: one person, their own bank account. The run's PYR is
    # still the parent document — it is the Director's authorisation to pay
    # the run — but the money leaves per head, so Finance picks the people to
    # pay off the payables queue (owner 2026-09-10).
    payroll_line = models.OneToOneField(
        "PayrollLine", on_delete=models.PROTECT, null=True, blank=True,
        related_name="payable")
    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="payables")
    vendor = models.TextField()
    terms = models.TextField(blank=True)  # e.g. '30 days'
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    # a local purchase owed in dollars is a dollar payable (owner 2026-10-25)
    currency = models.CharField(max_length=3, default="MVR")
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, default="OUTSTANDING")  # /SETTLED
    settled_on = models.DateField(null=True, blank=True)
    settled_ref = models.TextField(blank=True)
    # The payment request Finance applied to this payable when the cheque
    # had been raised as a request instead of a voucher (owner 2026-11-10).
    settled_by_request = models.ForeignKey(
        Document, on_delete=models.PROTECT, null=True, blank=True,
        related_name="settled_payables")
    # A balance left unpaid on purpose — a discount, a short delivery —
    # closed by Finance with a reason (owner 2026-10-27).
    closed_amount = models.DecimalField(max_digits=14, decimal_places=2,
                                        null=True, blank=True)
    closed_reason = models.CharField(max_length=300, blank=True)
    closed_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="+")
    closed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["status", "due_date"])]

    @property
    def ref_label(self):
        """What Finance and the payee both call it."""
        if self.document_id:
            return self.document.ref
        if self.rent_due_id:
            return self.rent_due.contract.ref
        if self.bill_charge_id:
            return self.bill_charge.account.ref
        return f"PAYABLE-{self.id}"

    @property
    def self_raised(self):
        """Raised by a register (rent, a utility bill), not by a document."""
        return bool(self.rent_due_id or self.bill_charge_id)


def rent_agreement_path(instance, filename):
    import uuid
    ext = ("." + filename.rsplit(".", 1)[1].lower()[:6]) if "." in filename else ""
    return f"rent/{uuid.uuid4().hex[:14]}{ext}"


class RentContract(models.Model):
    """Something the company rents and pays for period after period — an
    office, staff accommodation, a warehouse, a yard, a vehicle or vessel on
    hire. Its dues are raised by themselves as each period comes up
    (core/rent.py), so Finance finds them on the payables list and puts them
    on a voucher. (Nothing to do with RentalAgreement, which is what Marine
    hires OUT.)"""

    class Kind(models.TextChoices):
        OFFICE = "OFFICE", "Office"
        ACCOMMODATION = "ACCOMMODATION", "Staff accommodation"
        WAREHOUSE = "WAREHOUSE", "Warehouse / store"
        LAND = "LAND", "Land / yard"
        VEHICLE = "VEHICLE", "Vehicle / vessel"
        EQUIPMENT = "EQUIPMENT", "Equipment"
        OTHER = "OTHER", "Other"

    class Frequency(models.TextChoices):
        MONTHLY = "MONTHLY", "Monthly"
        QUARTERLY = "QUARTERLY", "Quarterly"
        HALF_YEARLY = "HALF_YEARLY", "Half-yearly"
        YEARLY = "YEARLY", "Yearly"

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        ENDED = "ENDED", "Ended"

    MONTHS = {"MONTHLY": 1, "QUARTERLY": 3, "HALF_YEARLY": 6, "YEARLY": 12}

    ref = models.CharField(max_length=20, unique=True)        # RENT-001
    title = models.CharField(max_length=200)                  # what and where
    kind = models.CharField(max_length=14, choices=Kind.choices,
                            default=Kind.OFFICE)
    landlord = models.CharField(max_length=160)
    landlord_tin = models.CharField(max_length=40, blank=True)
    landlord_contact = models.CharField(max_length=200, blank=True)
    payee_account = models.TextField(blank=True)      # where the rent is sent
    # who bears the cost, and under which head
    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="rent_contracts")
    cost_head = models.ForeignKey(CostHead, on_delete=models.PROTECT,
                                  related_name="+")
    currency = models.CharField(max_length=3, default="MVR")
    amount = models.DecimalField(max_digits=14, decimal_places=2)  # per period, before GST
    # agreed changes: [{"from": "2027-01-01", "amount": "16000.00"}]
    steps = models.JSONField(default=list, blank=True)
    gst_applicable = models.BooleanField(default=False)
    frequency = models.CharField(max_length=12, choices=Frequency.choices,
                                 default=Frequency.MONTHLY)
    in_advance = models.BooleanField(default=True)    # due as the period starts
    due_day = models.PositiveSmallIntegerField(null=True, blank=True)  # 1–28
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    # the first period Planet raises; earlier ones were paid outside it
    dues_from = models.DateField()
    lead_days = models.PositiveSmallIntegerField(default=7)
    deposit_amount = models.DecimalField(max_digits=14, decimal_places=2,
                                         null=True, blank=True)
    notes = models.TextField(blank=True)
    agreement = models.FileField(upload_to=rent_agreement_path, null=True,
                                 blank=True)
    status = models.CharField(max_length=8, choices=Status.choices,
                              default=Status.ACTIVE)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["ref"]

    def __str__(self):
        return f"{self.ref} — {self.title}"


class RentDue(models.Model):
    """One period's rent on a contract, raised as it comes up. It carries a
    payable (Payable.rent_due) and its cost postings."""

    class Status(models.TextChoices):
        RAISED = "RAISED", "Due"
        PAID = "PAID", "Paid"
        CANCELLED = "CANCELLED", "Cancelled"

    contract = models.ForeignKey(RentContract, on_delete=models.PROTECT,
                                 related_name="dues")
    period_start = models.DateField()
    period_end = models.DateField()
    due_date = models.DateField()
    currency = models.CharField(max_length=3, default="MVR")
    amount = models.DecimalField(max_digits=14, decimal_places=2)   # before GST
    gst = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=14, decimal_places=2)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.RAISED)
    paid_on = models.DateField(null=True, blank=True)
    paid_ref = models.CharField(max_length=120, blank=True)
    cancel_reason = models.CharField(max_length=300, blank=True)
    raised_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="+")  # None = the daily job
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["contract_id", "period_start"]
        indexes = [models.Index(fields=["contract", "period_start"])]


class BillAccount(models.Model):
    """One account the company is billed on month after month — a mobile
    number, an internet line, an electricity or water meter. The register
    of them is what lets Finance enter a month's bills in one sheet and pay
    a provider's whole batch on one voucher (owner 2026-10-03)."""

    class Kind(models.TextChoices):
        MOBILE = "MOBILE", "Mobile"
        TELEPHONE = "TELEPHONE", "Telephone"
        INTERNET = "INTERNET", "Internet"
        ELECTRICITY = "ELECTRICITY", "Electricity"
        WATER = "WATER", "Water"
        TV = "TV", "Cable TV"
        OTHER = "OTHER", "Other"

    TELECOM = ("MOBILE", "TELEPHONE", "INTERNET", "TV")

    ref = models.CharField(max_length=20, unique=True)        # UTL-001
    provider = models.CharField(max_length=120)       # Dhiraagu, STELCO …
    provider_tin = models.CharField(max_length=40, blank=True)
    kind = models.CharField(max_length=12, choices=Kind.choices)
    account_no = models.CharField(max_length=60)      # the number, the meter
    label = models.CharField(max_length=200, blank=True)   # whose / where
    employee = models.ForeignKey("Employee", on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="+")
    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="bill_accounts")
    cost_head = models.ForeignKey(CostHead, on_delete=models.PROTECT,
                                  related_name="+")
    currency = models.CharField(max_length=3, default="MVR")
    gst_applicable = models.BooleanField(default=False)
    # what the company agreed to bear a month; a bill above it is flagged
    monthly_limit = models.DecimalField(max_digits=12, decimal_places=2,
                                        null=True, blank=True)
    # A prepaid number has no bill: the company buys a recharge, the same
    # each month. There is nothing to run over, so nothing is ever recovered
    # from the person (owner 2026-10-03).
    prepaid = models.BooleanField(default=False)
    fixed_amount = models.DecimalField(max_digits=12, decimal_places=2,
                                       null=True, blank=True)
    due_day = models.PositiveSmallIntegerField(null=True, blank=True)
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["provider", "account_no"]
        constraints = [models.UniqueConstraint(
            fields=["provider", "account_no"], name="bill_account_unique")]

    def __str__(self):
        return f"{self.provider} {self.account_no}"


class BillCharge(models.Model):
    """One month's bill on a BillAccount, as entered from the bill. It
    carries a payable (Payable.bill_charge) and its cost postings."""

    class Status(models.TextChoices):
        RAISED = "RAISED", "To pay"
        PAID = "PAID", "Paid"
        CANCELLED = "CANCELLED", "Cancelled"

    account = models.ForeignKey(BillAccount, on_delete=models.PROTECT,
                                related_name="charges")
    period = models.DateField()                 # first day of the bill month
    bill_no = models.CharField(max_length=60, blank=True)
    bill_date = models.DateField()
    due_date = models.DateField()
    currency = models.CharField(max_length=3, default="MVR")
    amount = models.DecimalField(max_digits=14, decimal_places=2)   # before GST
    gst = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=14, decimal_places=2)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.RAISED)
    paid_on = models.DateField(null=True, blank=True)
    paid_ref = models.CharField(max_length=120, blank=True)
    cancel_reason = models.CharField(max_length=300, blank=True)
    # A phone has a person and an allowance the company bears; what the bill
    # runs over it is the person's, recovered from their salary (owner
    # 2026-10-03). In rufiyaa; the payroll month it comes off is fixed when
    # the bill is entered.
    recover_amount = models.DecimalField(max_digits=12, decimal_places=2,
                                         default=0)
    recover_from = models.ForeignKey("Employee", on_delete=models.PROTECT,
                                     null=True, blank=True,
                                     related_name="bill_recoveries")
    deduct_year = models.PositiveSmallIntegerField(null=True, blank=True)
    deduct_month = models.PositiveSmallIntegerField(null=True, blank=True)
    entered_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-period", "account_id"]
        indexes = [models.Index(fields=["account", "period"]),
                   models.Index(fields=["status", "due_date"])]


class PaymentVoucherLine(models.Model):
    """One requisition on a Payment Voucher (M6d). The signatory approves
    the voucher line by line: approved lines commit their source
    requisition; queried lines return it to its raiser."""

    class Status(models.TextChoices):
        INCLUDED = "INCLUDED"   # on the voucher, awaiting the signatory
        APPROVED = "APPROVED"   # signatory approved → source authorised
        QUERIED = "QUERIED"     # signatory queried → source returned

    voucher = models.ForeignKey(Document, on_delete=models.CASCADE,
                                related_name="voucher_lines")  # the PV
    source_document = models.ForeignKey(
        Document, on_delete=models.PROTECT, null=True, blank=True,
        related_name="voucher_lines_as_source")  # the PR / PYR / IPR
    # an overseas TT (import milestone) batched for signatory authorisation —
    # exactly one of source_document / source_milestone is set per line
    source_milestone = models.ForeignKey(
        "ImportPaymentMilestone", on_delete=models.PROTECT, null=True,
        blank=True, related_name="voucher_lines")
    # A credit-vendor payable pulled onto a voucher to be paid (when due, or
    # early if a vendor withdraws credit) — owner 2026-07-15. Exactly one of
    # source_document / source_milestone / source_payable is set per line.
    source_payable = models.ForeignKey(
        "Payable", on_delete=models.PROTECT, null=True, blank=True,
        related_name="voucher_lines")
    # A voucher is single-currency (owner 2026-07-13): every line on it shares
    # this currency — MVR for PR, the request currency for a PYR, the order
    # currency for an overseas TT.
    currency = models.CharField(max_length=3, default="MVR")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.INCLUDED)
    query_note = models.TextField(blank=True)
    # What the line was for, in words, kept for when the source itself is
    # released. Voiding a voucher lets go of the milestone it held — a voided
    # voucher should have no claim on anything — but the line still has to
    # say what it was, or a void leaves an amount with no subject
    # (owner 2026-08-31, IPR-047).
    source_note = models.CharField(max_length=160, blank=True)
    # Part payment (owner 2026-10-27): a line is one payment — the whole of
    # what is owed, or a part of it, the balance left for a later voucher.
    # For a PR, the cash rows this voucher pays (none listed = all of them).
    pr_rows = models.JSONField(default=list, blank=True)
    # what actually went out on this line, once Finance records it
    paid_amount = models.DecimalField(max_digits=14, decimal_places=2,
                                      null=True, blank=True)
    paid_local = models.DecimalField(max_digits=14, decimal_places=2,
                                     null=True, blank=True)   # MVR of a TT
    paid_on = models.DateField(null=True, blank=True)
    paid_ref = models.CharField(max_length=120, blank=True)
    paid_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        # The order the lines were put on the voucher. Without it the
        # database returns them in whatever order it likes, so the line
        # numbers on a voucher — and which payee a voucher of two spellings
        # is named by — could differ from one reading to the next; it showed
        # as a test that failed one run in several (2026-11-25).
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["voucher", "source_document"],
                                    name="uniq_voucher_source"),
            models.UniqueConstraint(fields=["voucher", "source_milestone"],
                                    name="uniq_voucher_milestone"),
            models.UniqueConstraint(fields=["voucher", "source_payable"],
                                    name="uniq_voucher_payable"),
        ]


# ===== Petty cash — imprest system (§6B, M6e) =============================

class PettyCashFloat(models.Model):
    """One imprest float per site (§6B.1): a fixed amount held by a named
    custodian, replenished by an auto-generated PYR when it runs low."""

    site = models.OneToOneField(Site, on_delete=models.PROTECT,
                                related_name="petty_cash")
    imprest_amount = models.DecimalField(max_digits=12, decimal_places=2)
    custodian = models.ForeignKey(User, on_delete=models.PROTECT,
                                  related_name="petty_cash_floats")
    # replenish when cash in hand falls below this % of the imprest
    trigger_pct = models.IntegerField(default=30)
    per_txn_cap = models.DecimalField(max_digits=10, decimal_places=2,
                                      default=1500)  # larger spend → PYR
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Petty cash — {self.site.code}"


class PettyCashCycle(models.Model):
    """A closed, immutable imprest cycle (§6B.3): opening float, its
    expenses, the replenishment PYR that restored it, closing float."""

    class Status(models.TextChoices):
        OPEN = "OPEN"
        REQUESTED = "REQUESTED"      # replenishment PYR raised, awaiting pay
        REPLENISHED = "REPLENISHED"  # float restored, cycle closed & immutable

    float = models.ForeignKey(PettyCashFloat, on_delete=models.PROTECT,
                              related_name="cycles")
    cycle_no = models.IntegerField()
    opening_float = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.OPEN)
    closing_float = models.DecimalField(max_digits=12, decimal_places=2,
                                        null=True, blank=True)
    opened_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["float", "cycle_no"],
                                    name="uniq_float_cycle")
        ]
        ordering = ["-cycle_no"]

    def __str__(self):
        return f"{self.float.site.code} cycle {self.cycle_no}"


class PettyCashEntry(models.Model):
    """A single petty-cash expense (§6B.2), recorded by the custodian,
    PM-approved (posts Incurred), then reimbursed when the cycle's
    replenishment PYR is paid."""

    class Status(models.TextChoices):
        RECORDED = "RECORDED"          # entered, not yet PM-approved
        APPROVED = "APPROVED"          # PM approved → posted to Incurred cost
        REIMBURSED = "REIMBURSED"      # closed by a paid replenishment PYR
        VOID = "VOID"                  # reversed before reimbursement

    cycle = models.ForeignKey(PettyCashCycle, on_delete=models.PROTECT,
                              related_name="entries")
    entry_date = models.DateField()
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    cost_head = models.ForeignKey(CostHead, on_delete=models.PROTECT,
                                  related_name="petty_cash_entries")
    payee = models.TextField()
    purpose = models.TextField(blank=True)
    receipt = models.FileField(upload_to="petty_cash/", null=True, blank=True)
    has_receipt = models.BooleanField(default=False)
    no_receipt_reason = models.TextField(blank=True)  # mandatory when none
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.RECORDED)
    entered_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   related_name="+")
    approved_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-entry_date", "-id"]


class PettyCashReconciliation(models.Model):
    """A physical cash count against the system balance (§6B.4), with a
    mandatory variance explanation. A custodian handover records both
    outgoing and incoming custodians."""

    float = models.ForeignKey(PettyCashFloat, on_delete=models.PROTECT,
                              related_name="reconciliations")
    recon_date = models.DateField()
    counted_cash = models.DecimalField(max_digits=12, decimal_places=2)
    system_balance = models.DecimalField(max_digits=12, decimal_places=2)
    variance = models.DecimalField(max_digits=12, decimal_places=2)
    explanation = models.TextField(blank=True)
    is_handover = models.BooleanField(default=False)
    outgoing_custodian = models.ForeignKey(User, on_delete=models.PROTECT,
                                           null=True, blank=True,
                                           related_name="+")
    incoming_custodian = models.ForeignKey(User, on_delete=models.PROTECT,
                                           null=True, blank=True,
                                           related_name="+")
    recorded_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                    related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-recon_date", "-id"]


# ===== Site inventory (Phase 1A — simple quantity ledger) =====


class BomItem(models.Model):
    """One line of a project's Bill of Materials — the QUANTITY budget for a
    catalogue item on that project (owner 2026-08-11). The BOM is the control
    document procurement draws against: MR lines and the procurement planner
    source from it, and the variance report compares BOM qty against what has
    been requested, ordered and issued — including items ordered outside the
    BOM entirely. Rows seed from the BOQ's per-unit build-ups (× category
    qty) mapped to Item-Master codes, or are entered manually by the QS."""

    class Source(models.TextChoices):
        BOQ = "BOQ", "Seeded from BOQ"
        MANUAL = "MANUAL", "Manual"

    project = models.ForeignKey(Project, on_delete=models.CASCADE,
                                related_name="bom_items")
    item = models.ForeignKey(Item, on_delete=models.PROTECT,
                             related_name="bom_items")
    qty = models.DecimalField(max_digits=14, decimal_places=3)
    source = models.CharField(max_length=6, choices=Source.choices,
                              default=Source.MANUAL)
    remarks = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["item__code"]
        constraints = [
            models.UniqueConstraint(fields=["project", "item"],
                                    name="uniq_bom_project_item"),
        ]

    def __str__(self):
        return f"{self.project.code} BOM {self.item.code} × {self.qty}"


class StockMovement(models.Model):
    """Append-only site-level inventory ledger. On-hand for a (site, item) is
    the sum of its movement qtys; the movement list is the history. No costing
    or lot tracking — quantities only (that is deferred to Phase 1B).

    RECEIPT (+, raised automatically when a GRN is verified),
    ISSUE   (−, stock handed out to a project),
    ADJUST  (±, a physical-count reconciliation)."""

    class Kind(models.TextChoices):
        RECEIPT = "RECEIPT", "GRN receipt"
        ISSUE = "ISSUE", "Issue to project"
        ADJUST = "ADJUST", "Reconciliation"
        # Site to site (owner 2026-08-16). Two halves of one move, a day or a
        # boat apart: the stock leaves on despatch and lands when the far site
        # has counted it, so it is never on both ledgers at once.
        TRANSFER_OUT = "XFER_OUT", "Transferred out"
        TRANSFER_IN = "XFER_IN", "Transferred in"

    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="stock_movements")
    item = models.ForeignKey(Item, on_delete=models.PROTECT,
                             related_name="stock_movements")
    kind = models.CharField(max_length=8, choices=Kind.choices)
    qty = models.DecimalField(max_digits=12, decimal_places=2)  # signed
    project = models.ForeignKey(  # set on ISSUE
        Project, on_delete=models.PROTECT, null=True, blank=True,
        related_name="stock_issues")
    document = models.ForeignKey(  # the GRN, on RECEIPT
        Document, on_delete=models.PROTECT, null=True, blank=True,
        related_name="+")
    reason = models.TextField(blank=True)  # issue purpose / adjust explanation
    movement_date = models.DateField()
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-movement_date", "-id"]
        indexes = [models.Index(fields=["site", "item"])]


class SiteTransfer(models.Model):
    """MTN — material and tools moving from one site to another.

    Sites used to have no way to hand anything over: stock could only arrive
    from a GRN or the Head Office store, and a tool belonged to whichever site
    it was first recorded at. Splitting a project onto its own site made that
    impossible to work around (owner 2026-08-16).

    The two halves are deliberately separate. Despatch takes the stock off the
    sending site; it lands on the receiving site only when someone there has
    counted it. Between the two it belongs to neither ledger, which is the
    honest position for something on a boat.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        APPROVED = "APPROVED", "Approved to send"
        DESPATCHED = "DESPATCHED", "In transit"
        RECEIVED = "RECEIVED", "Received"
        CANCELLED = "CANCELLED", "Cancelled"

    # document.site is the sending site; the ref carries its code.
    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="site_transfer")
    to_site = models.ForeignKey(Site, on_delete=models.PROTECT,
                                related_name="transfers_in")
    to_project = models.ForeignKey("Project", on_delete=models.PROTECT,
                                   null=True, blank=True, related_name="+")
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.DRAFT)
    reason = models.TextField(blank=True)
    approved_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    despatched_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                      null=True, blank=True, related_name="+")
    despatched_at = models.DateTimeField(null=True, blank=True)
    received_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    received_at = models.DateTimeField(null=True, blank=True)
    receipt_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def from_site(self):
        return self.document.site

    def __str__(self):
        return f"MTN {self.document.ref} → {self.to_site.code}"


class SiteTransferLine(models.Model):
    """One material quantity or one tool on a transfer.

    A tool is a single physical thing, so it moves as itself rather than as a
    quantity — the asset is re-sited on receipt and keeps its history, serial
    number and condition.
    """

    transfer = models.ForeignKey(SiteTransfer, on_delete=models.CASCADE,
                                 related_name="lines")
    item = models.ForeignKey(Item, on_delete=models.PROTECT, null=True,
                             blank=True, related_name="+")
    tool = models.ForeignKey("ToolAsset", on_delete=models.PROTECT, null=True,
                             blank=True, related_name="transfer_lines")
    qty = models.DecimalField(max_digits=12, decimal_places=2, default=1)
    # What the far end actually counted. Null until they have; a shortfall
    # stays visible rather than being quietly written off either side.
    received_qty = models.DecimalField(max_digits=12, decimal_places=2,
                                       null=True, blank=True)
    note = models.TextField(blank=True)

    @property
    def shortage(self):
        if self.received_qty is None:
            return None
        return (self.qty or 0) - self.received_qty

    def __str__(self):
        what = self.tool.name if self.tool_id else (
            self.item.description if self.item_id else "?")
        return f"{what} × {self.qty}"


class SiteMajorMaterial(models.Model):
    """Which catalogue items a SITE treats as major (key) materials for its
    DPR. Major varies with the work a site does — pipe fittings matter on an
    MEP job, not a civil one (owner) — so this is per-site, not a global flag."""

    site = models.ForeignKey(Site, on_delete=models.CASCADE,
                             related_name="major_materials")
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="+")
    added_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                 blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["site", "item"],
                                    name="uniq_site_major_material")
        ]


class ToolAsset(models.Model):
    """One physical tool / machine / piece of equipment at a site. Created on
    site mobilisation (manual) or when a GRN receives an item in a tool
    category (one asset per unit). Site admin fills serial/model and manages
    its condition through the faulty → repair → in-use cycle."""

    class State(models.TextChoices):
        IN_USE = "IN_USE", "In use"
        FAULTY = "FAULTY", "Faulty"
        UNDER_REPAIR = "UNDER_REPAIR", "Under repair"
        RETIRED = "RETIRED", "Retired"

    class Source(models.TextChoices):
        MOBILISATION = "MOBILISATION", "Mobilisation"
        GRN = "GRN", "Received (GRN)"
        MANUAL = "MANUAL", "Added manually"
        STOCK = "STOCK", "Moved from stock"

    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="tools")
    item = models.ForeignKey(  # the catalog item it came from (null = free)
        Item, on_delete=models.PROTECT, null=True, blank=True,
        related_name="tool_assets")
    name = models.TextField()               # snapshot / free-text name
    category = models.TextField(blank=True)  # snapshot of the item category
    serial_no = models.CharField(max_length=80, blank=True)
    model = models.CharField(max_length=80, blank=True)
    brand = models.CharField(max_length=80, blank=True)
    notes = models.TextField(blank=True)
    state = models.CharField(max_length=12, choices=State.choices,
                             default=State.IN_USE)
    state_note = models.TextField(blank=True)  # last fault/repair note
    state_changed_at = models.DateTimeField(null=True, blank=True)
    source = models.CharField(max_length=12, choices=Source.choices,
                              default=Source.MANUAL)
    document = models.ForeignKey(  # the GRN it arrived on
        Document, on_delete=models.PROTECT, null=True, blank=True,
        related_name="+")
    added_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                 blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "id"]
        indexes = [models.Index(fields=["site", "state"])]

    def __str__(self):
        return f"{self.name} @ {self.site.code}"


# ===== Procurement Schedule (per-project planning layer) =====================


class ProcurementSchedule(models.Model):
    """A per-project forward view of key/import materials. The schedule WATCHES
    the execution documents (MAR/IPR/shipment/IRN-GRN) rather than duplicating
    them: once a line is linked, its pipeline status + ETA derive automatically.
    The schedule is a Document subtype (doc_type PSC) so it rides the standard
    sign-off queue — PM drafts, Purchasing confirms, the Director signs off."""

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    primary_key=True,
                                    related_name="procurement_schedule")
    # ONE schedule per SITE, grouped project-wise (owner 2026-10-11): a PM
    # opening one per project made the register, and the client's portal, a
    # nuisance. `site` is the schedule's home; `project` is only the project
    # it was first opened for (legacy, nullable). Lines and sections each
    # carry their own project.
    site = models.ForeignKey(Site, on_delete=models.CASCADE, null=True,
                             blank=True, related_name="procurement_schedules")
    project = models.ForeignKey(Project, on_delete=models.CASCADE, null=True,
                                blank=True,
                                related_name="procurement_schedules")
    # A per-project schedule folded into its site's schedule points here;
    # its old client link keeps working by following the pointer.
    merged_into = models.ForeignKey("self", on_delete=models.SET_NULL,
                                    null=True, blank=True,
                                    related_name="merged_from")
    # The order the site reads its projects in, by priority — project ids,
    # first = top. Projects not listed follow in code order. Set by the site
    # team; a project whose procurement is under control moves down
    # (owner 2026-10-11).
    project_order = models.JSONField(default=list, blank=True)
    baseline_signed_at = models.DateTimeField(null=True, blank=True)
    baseline_signed_by = models.ForeignKey(User, on_delete=models.SET_NULL,
                                           null=True, blank=True,
                                           related_name="+")
    # Unguessable token for the client's read-only live plan link (no login).
    # Empty = no active link; regenerating rotates it (revokes the old URL).
    share_token = models.CharField(max_length=64, blank=True, default="",
                                   db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        home = self.site.code if self.site_id else (
            self.project.code if self.project_id else "?")
        return f"{self.document.ref} — {home}"


class ScheduleSection(models.Model):
    """A grouping of schedule lines matching the client format's sections
    (e.g. "A — Villa Upgrades"). Line serial numbers run per section."""

    schedule = models.ForeignKey(ProcurementSchedule, on_delete=models.CASCADE,
                                 related_name="sections")
    # the project this section's items belong to (site schedule, 2026-10-11)
    project = models.ForeignKey(Project, on_delete=models.PROTECT, null=True,
                                blank=True, related_name="schedule_sections")
    code = models.CharField(max_length=8)          # "A", "B"
    title = models.CharField(max_length=160)        # "Villa Upgrades"
    sort_order = models.IntegerField(default=100)

    class Meta:
        ordering = ["sort_order", "code", "id"]

    def __str__(self):
        return f"{self.code} — {self.title}"


class ScheduleLine(models.Model):
    """One planned material. Planning fields are proposed by the PM and
    commercial fields confirmed by Purchasing; links + manual stages drive the
    derived pipeline and the late-risk engine (built in later phases)."""

    class Supply(models.TextChoices):
        CONTRACTOR = "CONTRACTOR", "Contractor-supplied"
        CLIENT = "CLIENT", "Client-supplied"

    class State(models.TextChoices):
        PROPOSED = "PROPOSED", "Proposed"
        CONFIRMED = "CONFIRMED", "Confirmed"
        SIGNED_OFF = "SIGNED_OFF", "Signed off"
        CANCELLED = "CANCELLED", "Cancelled"

    class Production(models.TextChoices):
        PENDING = "PENDING", "Pending"
        IN_PRODUCTION = "IN_PRODUCTION", "In production"
        COMPLETED = "COMPLETED", "Completed"

    schedule = models.ForeignKey(ProcurementSchedule, on_delete=models.CASCADE,
                                 related_name="lines")
    # the award this item is for — the client reads the plan project-wise
    project = models.ForeignKey(Project, on_delete=models.PROTECT, null=True,
                                blank=True, related_name="schedule_lines")
    section = models.ForeignKey(ScheduleSection, on_delete=models.PROTECT,
                                null=True, blank=True, related_name="lines")
    s_no = models.PositiveIntegerField(default=0)   # auto per section

    # --- planning (PM) ---
    # Optional bundle/group label (e.g. "Deck & Fence Timber", "Pool plumbing").
    # Lines that share a bundle AND a supplier collapse into one expandable
    # summary row in the planner + client plan; blank = a standalone line. Pure
    # presentation — each line stays its own procurable record for IPR/tracking.
    bundle = models.CharField(max_length=120, blank=True)
    category = models.CharField(max_length=80, blank=True)
    # Optional link to the Item Master, so descriptions stay disciplined; the
    # text fields carry the (item-derived or free-typed) values for display.
    item = models.ForeignKey(Item, on_delete=models.SET_NULL, null=True,
                             blank=True, related_name="+")
    description = models.TextField(blank=True)
    make_brand = models.CharField(max_length=120, blank=True)
    # Model / part number: the line's own, taken from the catalogue item
    # when it is linked and typed where it is not (owner 2026-12-23).
    model_no = models.CharField(max_length=120, blank=True)
    specification = models.TextField(blank=True)
    quantity = models.DecimalField(max_digits=12, decimal_places=2,
                                   null=True, blank=True)
    uom = models.CharField(max_length=16, blank=True)     # unit of measure
    trade = models.CharField(max_length=60, blank=True)   # discipline
    supply_by = models.CharField(max_length=12, choices=Supply.choices,
                                 default=Supply.CONTRACTOR)
    required_date = models.DateField(null=True, blank=True)   # required on site
    tds_required = models.BooleanField(default=False)
    remarks = models.TextField(blank=True)
    # A reference image for the material (a product photo / sample shot) so the
    # planner and client plan show what's being procured (owner 2026-08-05).
    reference_image = models.FileField(upload_to="schedule-refs/", null=True,
                                       blank=True)

    # --- commercial (Purchasing; internal-only values) ---
    planned_supplier = models.CharField(max_length=160, blank=True)
    source_country = models.CharField(max_length=60, blank=True)
    estimated_value = models.DecimalField(max_digits=12, decimal_places=2,
                                          null=True, blank=True)
    currency = models.CharField(max_length=3, default="USD")
    # The three legs of a lead time, kept apart because they have different
    # owners and different failure modes: the factory, the forwarder and the
    # clearing agent. A PM's own schedule always splits them; ours folded
    # shipping into a per-country constant buried in code, so nobody could
    # see it or override it for a line (owner 2026-08-29, from a PM's
    # hand-made schedule for Soneva Fushi).
    #
    # `lead_time_days` is the MANUFACTURING leg — the meaning it already had.
    lead_time_days = models.PositiveIntegerField(null=True, blank=True)
    shipping_days = models.PositiveIntegerField(null=True, blank=True)
    clearance_days = models.PositiveIntegerField(null=True, blank=True)
    # The last day the order can go out — ENTERED, not derived. The app cannot
    # know how long a mattress takes out of China in December against a panel
    # board in a normal month: product type, season, a war on a shipping lane
    # and the state of the port all move it, and a date computed from figures
    # the software invented is worse than none, because it reads as
    # authoritative (owner 2026-08-29). The legs above are the PM's own
    # working, and can fill this in on request — but the number is theirs.
    order_by_date = models.DateField(null=True, blank=True)
    # Pre-shipment inspection. Rejecting FF&E after it has reached an island
    # is not a remedy, so the check that matters happens at the factory.
    inspection_required = models.BooleanField(default=False)
    inspection_done_on = models.DateField(null=True, blank=True)
    inspection_note = models.TextField(blank=True)

    # --- links to execution documents (populated in phase 2; nullable) ---
    mar = models.ForeignKey(Document, on_delete=models.SET_NULL, null=True,
                            blank=True, related_name="+")
    ipr = models.ForeignKey(Document, on_delete=models.SET_NULL, null=True,
                            blank=True, related_name="+")   # IPR/PMR order
    shipment = models.ForeignKey("ImportShipment", on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="+")
    grn = models.ForeignKey(Document, on_delete=models.SET_NULL, null=True,
                            blank=True, related_name="+")   # IRN/GRN receipt

    # --- manual stages ---
    production_status = models.CharField(
        max_length=14, choices=Production.choices, default=Production.PENDING)
    # When the material is expected on site — ENTERED by the project team,
    # never computed. The portal used to show a date built from lead-time
    # guesses that nobody had typed and nobody could find (owner 2026-09-03:
    # "better leave ETA to be manually entered"). Blank + shipped → the
    # forwarder's ETA on the shipment block is used, since someone did enter
    # that.
    eta_date = models.DateField(null=True, blank=True)
    # A signed line edited in a reopened change batch. It stays operational
    # (state unchanged) but Purchasing must re-confirm and the Director
    # re-sign it; cleared at sign-off. Without this a batch made only of
    # edits had nothing "proposed" and could never be submitted (BVR,
    # owner 2026-09-03).
    amended_at = models.DateTimeField(null=True, blank=True)
    # CLIENT lines carry a last-client-update stamp (phase 4)
    client_last_update = models.DateField(null=True, blank=True)
    client_update_note = models.CharField(max_length=200, blank=True)
    # CLIENT lines never get a GRN — delivery is marked by hand.
    client_delivered_on = models.DateField(null=True, blank=True)
    # Received without a GRN. Two real cases: work that predates the import
    # module — BAO-LI's HDPE liner arrived and was installed before IPRs
    # existed, with nothing to link and no way to say so — and a local
    # purchase that never passed through a store. Requires a note, because a
    # line closed by hand should say who closed it and why (owner
    # 2026-08-31).
    delivered_on = models.DateField(null=True, blank=True)
    delivered_note = models.CharField(max_length=200, blank=True)
    delivered_by = models.ForeignKey(User, on_delete=models.SET_NULL,
                                     null=True, blank=True,
                                     related_name="+")
    # Watermark for the staleness chase, so the PM isn't nagged daily.
    client_chased_on = models.DateField(null=True, blank=True)

    state = models.CharField(max_length=12, choices=State.choices,
                             default=State.PROPOSED)
    # Watermark of the worst risk level already alerted on, so the daily
    # late-risk sweep fires each escalation once (phase 3).
    risk_alerted = models.CharField(max_length=12, blank=True, default="")

    # --- supplier award decision (Purchasing + PD at IPR) ---
    # The chosen quote is the ScheduleLineQuote with is_awarded=True; these
    # record "went with a new supplier not among the quotes" + who/when/why.
    award_is_new_supplier = models.BooleanField(default=False)
    award_note = models.CharField(max_length=200, blank=True)
    awarded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name="+")
    awarded_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                   related_name="+")

    class Meta:
        ordering = ["section__sort_order", "section__code", "s_no", "id"]


class ScheduleLineQuote(models.Model):
    """A supplier quote gathered during the BOQ stage, attached to a schedule
    line. QS/PM capture these (supplier + price + the quote file) while planning;
    Purchasing + PD weigh them at IPR and award to one (is_awarded) or to a new
    supplier (line.award_is_new_supplier)."""

    line = models.ForeignKey(ScheduleLine, on_delete=models.CASCADE,
                             related_name="quotes")
    supplier_name = models.CharField(max_length=160)
    # Optional link to the Supplier master — BOQ-stage suppliers often aren't
    # registered yet, so the text name is the base; link when they exist.
    supplier = models.ForeignKey(Supplier, on_delete=models.SET_NULL, null=True,
                                 blank=True, related_name="+")
    country = models.CharField(max_length=60, blank=True)
    contact = models.CharField(max_length=120, blank=True)
    quoted_value = models.DecimalField(max_digits=14, decimal_places=2,
                                       null=True, blank=True)
    currency = models.CharField(max_length=3, default="USD")
    lead_time_days = models.PositiveIntegerField(null=True, blank=True)
    valid_until = models.DateField(null=True, blank=True)
    quote_file = models.FileField(upload_to="schedule-quotes/", null=True,
                                  blank=True)
    is_recommended = models.BooleanField(default=False)   # QS's pick
    is_awarded = models.BooleanField(default=False)       # chosen at IPR
    remarks = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_recommended", "quoted_value", "id"]


# ===== Company Profile module (marketing; independent of operational data) ===

def profile_featured_path(instance, filename):
    # Keyed by the entry id (images are uploaded after the entry exists); a
    # replace reuses the same key, which is the intended overwrite.
    return f"profile/{instance.pk}/featured-{filename}"


def profile_gallery_path(instance, filename):
    # Include the gallery row's id so two photos on one entry never collide
    # (S3 file_overwrite=True would otherwise clobber one).
    return f"profile/{instance.entry_id}/g{instance.pk}-{filename}"


class ProfileEntry(models.Model):
    """A project page in the emailed company profile. Marketing copy, NOT linked
    to the operational Project/Site module (decades of pre-Planet work; content
    must not shift when operational records change)."""

    class Status(models.TextChoices):
        ONGOING = "ONGOING", "Ongoing"
        COMPLETED = "COMPLETED", "Completed"

    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.ONGOING)
    sort_order = models.IntegerField(default=0)
    project_name = models.TextField()
    client_display = models.CharField(max_length=80, blank=True)  # amber stamp
    summary = models.TextField(blank=True)                        # 2-4 sentences
    start_label = models.CharField(max_length=20, default="Commenced")
    start_value = models.CharField(max_length=80, blank=True)     # "April 2026"
    featured_image = models.ImageField(upload_to=profile_featured_path,
                                       null=True, blank=True)      # square crop
    completed_at = models.DateField(null=True, blank=True)
    snapshot_locked = models.BooleanField(default=False)          # frozen once done
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "id"]


class ProfileGalleryImage(models.Model):
    """Up to 6 landscape (3:2) photos per profile entry."""
    entry = models.ForeignKey(ProfileEntry, on_delete=models.CASCADE,
                              related_name="gallery")
    image = models.ImageField(upload_to=profile_gallery_path)
    sort_order = models.IntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "id"]


class ProfileStaticAsset(models.Model):
    """A frozen, pre-rendered PDF page (or pages) stitched into the profile
    without re-rendering — the static front matter and the legacy completed
    grid, imported once from the current profile PDF."""

    class Kind(models.TextChoices):
        COVER = "COVER", "Cover"
        STORY = "STORY", "Story"
        CORPORATE = "CORPORATE", "Corporate"
        DIVIDER_ONGOING = "DIVIDER_ONGOING", "Divider — Ongoing"
        DIVIDER_REFS = "DIVIDER_REFS", "Divider — References"
        REFEREES = "REFEREES", "Referees"
        BACK = "BACK", "Back cover"
        COMPLETED_LEGACY = "COMPLETED_LEGACY", "Completed (legacy grid)"

    kind = models.CharField(max_length=20, choices=Kind.choices)
    pdf = models.FileField(upload_to="profile/static/")
    sort_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "id"]


class ProfileReferee(models.Model):
    """An industry reference on the profile's "Trusted by the industry" page —
    editable, so management can add or remove referees without a redeploy."""

    name = models.CharField(max_length=120)
    role = models.CharField(max_length=160, blank=True)
    org = models.CharField(max_length=160, blank=True)
    email = models.CharField(max_length=160, blank=True)
    sort_order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "id"]


def profile_mgmt_path(instance, filename):
    return f"profile/mgmt/{instance.pk or 'new'}-{filename}"


class ProfileManagement(models.Model):
    """A person on the profile's "Key management personnel" page.

    Was a hardcoded list of four in profile_render.py, so adding a director
    meant a code change and a deploy (owner 2026-08-19). Management changes
    more often than the code does.
    """
    name = models.CharField(max_length=120)
    role = models.CharField(max_length=160, blank=True)
    intro = models.TextField(blank=True)
    photo = models.ImageField(upload_to=profile_mgmt_path, null=True,
                              blank=True)
    sort_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "id"]

    def __str__(self):
        return f"{self.name} — {self.role}"


class ProfileCorporateRow(models.Model):
    """One line of the "company at a glance" table.

    Also hardcoded, and it carries figures that move — total staff most of all
    (owner 2026-08-19).
    """
    label = models.CharField(max_length=80)
    value = models.TextField(blank=True)      # may contain <br> between lines
    sort_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "id"]

    def __str__(self):
        return self.label


class ProfileSettings(models.Model):
    """Single row (pk=1) — the profile's own settings.

    The cover photo used to be whichever ongoing project happened to sort
    first, so it changed whenever the project order did (owner 2026-08-19).
    """
    cover_image = models.ImageField(upload_to="profile/cover/", null=True,
                                    blank=True)

    class CoverStyle(models.TextChoices):
        # Photo band on top, white title block below — the original. It reads
        # like the project pages, which is exactly the complaint (owner
        # 2026-08-19): every page in the document has that same rhythm.
        BAND = "BAND", "Photo band with title below"
        # Photo across the whole page, title reversed out of a dark scrim.
        FULL = "FULL", "Full-bleed photo, title over it"
        # Photo across the whole page, title in the sky at the top. For an
        # aerial, where the subject sits low and type at the bottom would
        # cover it.
        TOP = "TOP", "Full-bleed photo, title at the top"

    # TOP by default: the cover photo is an aerial, where the subject sits low
    # in the frame and type at the bottom sits on top of it.
    cover_style = models.CharField(max_length=6, choices=CoverStyle.choices,
                                   default=CoverStyle.TOP)

    class Focus(models.TextChoices):
        LEFT = "LEFT", "Left of the photo"
        CENTER = "CENTER", "Middle of the photo"
        RIGHT = "RIGHT", "Right of the photo"

    # The section dividers show a tall narrow slice of the cover photo, and a
    # centred slice cut through the pool and landed on empty beach. Which part
    # matters is a property of the picture, so it is a setting rather than a
    # guess (owner 2026-08-20).
    divider_focus = models.CharField(max_length=6, choices=Focus.choices,
                                     default=Focus.CENTER)
    vision = models.TextField(blank=True)
    mission = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "profile settings"

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class WorkerLeave(models.Model):
    """A worker away on leave, held at Head Office until they are back.

    A man on leave is not at his site, and leaving him on the site register
    meant the site either marked him present (paying for days not worked) or
    absent (which reads as a discipline problem). So leave MOVES him to MLE for
    its duration and returns him afterwards (owner 2026-08-20).

    Paid or unpaid is the whole difference:
      * PAID   — his MLE days are pre-marked PAID_LEAVE, so payroll pays them
                 without anybody having to remember to mark him.
      * UNPAID — nothing is marked and the site cannot mark him either; the
                 days are blocked so they cannot be paid by accident.

    HR grants it directly and HR marks the return; there is no approval step
    and no entitlement balance — a record of what was granted, nothing more.
    """

    class Kind(models.TextChoices):
        PAID = "PAID", "Paid leave"
        UNPAID = "UNPAID", "Leave without pay"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT,
                                 related_name="leaves")
    kind = models.CharField(max_length=6, choices=Kind.choices)
    from_date = models.DateField()
    to_date = models.DateField()
    reason = models.TextField(blank=True)
    # Where he was, so he can be put back there. Null when he was unallocated.
    from_site = models.ForeignKey(Site, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="leaves_from")
    granted_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   related_name="+")
    granted_at = models.DateTimeField(auto_now_add=True)
    returned_on = models.DateField(null=True, blank=True)
    returned_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-from_date", "-id"]
        indexes = [models.Index(fields=["employee", "from_date"])]

    def __str__(self):
        return f"{self.employee.emp_no} {self.from_date}..{self.to_date}"

    @property
    def is_open(self):
        return self.returned_on is None and self.cancelled_at is None

    @property
    def days(self):
        return (self.to_date - self.from_date).days + 1

    def covers(self, day):
        return self.from_date <= day <= self.to_date


# ===== Meetings (client/site/BD meeting log + minutes + follow-up) =====


class Meeting(models.Model):
    """A meeting record — regular project reviews, prospective-client (BD)
    meetings, or site meetings — kept centrally for the calendar, minutes and
    follow-up. Owned by the PD as custodian (delegatable). A recurring meeting
    forms a series: closing one occurrence can spawn the next and roll its open
    action items forward (owner 2026-07-31)."""

    class Type(models.TextChoices):
        PROJECT = "PROJECT", "Project review"
        PROSPECT = "PROSPECT", "Prospective client (BD)"
        SITE = "SITE", "Site meeting"
        OTHER = "OTHER", "Other / internal"

    class Status(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        HELD = "HELD", "Held"
        CANCELLED = "CANCELLED", "Cancelled"
        POSTPONED = "POSTPONED", "Postponed"

    class Cadence(models.TextChoices):
        ONE_OFF = "ONE_OFF", "One-off"
        WEEKLY = "WEEKLY", "Weekly"
        FORTNIGHTLY = "FORTNIGHTLY", "Fortnightly"
        MONTHLY = "MONTHLY", "Monthly"

    class Location(models.TextChoices):
        OFFICE = "OFFICE", "Head office"
        SITE = "SITE", "At site"
        CLIENT = "CLIENT", "Client's office"
        ONLINE = "ONLINE", "Online"
        OTHER = "OTHER", "Other"

    class Minutes(models.TextChoices):
        NONE = "NONE", "No minutes yet"
        DRAFT = "DRAFT", "Draft"
        FINAL = "FINAL", "Final"

    title = models.CharField(max_length=200)
    meeting_type = models.CharField(max_length=10, choices=Type.choices)
    # A meeting links to a project OR a site; a prospect meeting has neither and
    # names the organisation/contact free-text (not a client yet).
    project = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True,
                                blank=True, related_name="meetings")
    site = models.ForeignKey(Site, on_delete=models.SET_NULL, null=True,
                             blank=True, related_name="meetings")
    org_name = models.CharField(max_length=200, blank=True)   # prospect / other
    org_contact = models.CharField(max_length=160, blank=True)

    scheduled_at = models.DateTimeField()
    duration_minutes = models.PositiveIntegerField(default=60)
    location_kind = models.CharField(max_length=8, choices=Location.choices,
                                     default=Location.OFFICE)
    location_note = models.CharField(max_length=200, blank=True)
    # Join link for an online meeting (Zoom/Meet/Teams…); shown as a clickable
    # "Join" on the meeting and can carry into calendar/notifications.
    meeting_link = models.URLField(max_length=500, blank=True)

    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.SCHEDULED)
    cadence = models.CharField(max_length=12, choices=Cadence.choices,
                               default=Cadence.ONE_OFF)
    # The first meeting of a recurring series; occurrences point back to it.
    series_parent = models.ForeignKey("self", on_delete=models.SET_NULL,
                                      null=True, blank=True,
                                      related_name="occurrences")

    agenda = models.TextField(blank=True)
    minutes = models.TextField(blank=True)
    minutes_status = models.CharField(max_length=6, choices=Minutes.choices,
                                      default=Minutes.NONE)
    notes = models.TextField(blank=True)   # raw notes fed to the minutes drafter

    organiser = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                  blank=True, related_name="meetings_organised")
    # Stamped when the upcoming-meeting reminder has been sent, so it fires
    # once; cleared on reschedule so the moved meeting reminds again.
    reminded_at = models.DateTimeField(null=True, blank=True)
    # Email dispatch tracking. invite_sent_at/minutes_sent_at drive the "last
    # sent" hint + resend; ics_sequence increments on reschedule so a resent
    # calendar invite supersedes the previous one in recipients' calendars.
    invite_sent_at = models.DateTimeField(null=True, blank=True)
    minutes_sent_at = models.DateTimeField(null=True, blank=True)
    ics_sequence = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-scheduled_at", "-id"]

    def __str__(self):
        return f"{self.title} ({self.scheduled_at:%Y-%m-%d})"


class MeetingAttendee(models.Model):
    """Who was invited/attended — an internal Planet user or an external guest
    named free-text (client-side, consultant…). External guests carry an email
    so they can be sent the meeting request + minutes."""

    class Rsvp(models.TextChoices):
        NONE = "NONE", "No reply"
        ACCEPTED = "ACCEPTED", "Accepted"
        DECLINED = "DECLINED", "Declined"
        TENTATIVE = "TENTATIVE", "Tentative"

    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE,
                                related_name="attendees")
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True,
                             blank=True, related_name="+")
    name = models.CharField(max_length=160, blank=True)     # external guest
    email = models.EmailField(blank=True)                   # external guest
    org = models.CharField(max_length=160, blank=True)
    role = models.CharField(max_length=120, blank=True)
    is_external = models.BooleanField(default=False)
    present = models.BooleanField(default=True)
    # RSVP: one-click accept/decline from the invite email (tokened, no login).
    rsvp = models.CharField(max_length=9, choices=Rsvp.choices,
                            default=Rsvp.NONE)
    rsvp_token = models.CharField(max_length=32, blank=True, db_index=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["is_external", "id"]


class MeetingActionItem(models.Model):
    """A follow-up from a meeting — what, who owns it, by when, and its state.
    Owner is an internal user (queued to them) or a free-text external name.
    Open items roll forward into the next occurrence of a series."""

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        DONE = "DONE", "Done"
        CANCELLED = "CANCELLED", "Cancelled"

    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE,
                                related_name="action_items")
    description = models.TextField()
    owner = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                              blank=True, related_name="meeting_actions")
    owner_name = models.CharField(max_length=160, blank=True)  # external owner
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.OPEN)
    # When rolled forward from a prior meeting, the item it came from.
    carried_from = models.ForeignKey("self", on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name="+")
    completed_at = models.DateTimeField(null=True, blank=True)
    sort_order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "id"]

    @property
    def is_open(self):
        return self.status in (self.Status.OPEN, self.Status.IN_PROGRESS)


def meeting_audio_path(instance, filename):
    # Keyed by the recording's own pk so two files with the same name on one
    # meeting don't collide on S3 (file_overwrite=True). pk is set before the
    # file is attached (the record is created first, then the file saved).
    return f"meeting-audio/{instance.meeting_id}/a{instance.pk}-{filename}"


class MeetingAudio(models.Model):
    """An audio recording uploaded against a meeting — the source a set of
    minutes can be written from. Several may be attached (e.g. per session)."""

    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE,
                                related_name="recordings")
    file = models.FileField(upload_to=meeting_audio_path)
    file_name = models.CharField(max_length=255, blank=True)
    content_type = models.CharField(max_length=100, blank=True)
    size_bytes = models.PositiveIntegerField(default=0)
    note = models.CharField(max_length=200, blank=True)
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                    blank=True, related_name="+")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["uploaded_at", "id"]


def meeting_file_path(instance, filename):
    return f"meeting-files/{instance.meeting_id}/f{instance.pk}-{filename}"


class MeetingAttachment(models.Model):
    """A pre-read document attached to a meeting — sent with the invite email so
    attendees get the agenda pack up front (owner 2026-08-08)."""

    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE,
                                related_name="files")
    file = models.FileField(upload_to=meeting_file_path)
    file_name = models.CharField(max_length=255, blank=True)
    content_type = models.CharField(max_length=100, blank=True)
    size_bytes = models.PositiveIntegerField(default=0)
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                    blank=True, related_name="+")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["uploaded_at", "id"]


class MeetingContact(models.Model):
    """A reusable external guest (client, consultant, supplier contact) so the
    same person can be added to meetings without retyping their email — a light
    contact book scoped to the meeting module (owner 2026-08-08)."""

    name = models.CharField(max_length=160)
    email = models.EmailField(blank=True)
    org = models.CharField(max_length=160, blank=True)
    role = models.CharField(max_length=120, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name", "id"]



class Camera(models.Model):
    """A site camera whose stream is relayed to the app (owner 2026-08-12).

    The camera never talks to us directly — it sits on a site LAN behind
    carrier NAT, so a small always-on box at the site pulls its local RTSP and
    PUBLISHES it outward to our MediaMTX relay under `path`. Everything the
    app shows is read back off the relay, which means the app needs no inbound
    route to the site and the camera is never exposed to the internet.

    `stream_key` is what the site box authenticates its publish with; a
    viewer never sees it (viewers get a short-lived signed ticket instead).
    `client_visible` defaults False so registering a camera never silently
    exposes a site to its client — someone has to turn it on."""

    site = models.ForeignKey(Site, on_delete=models.CASCADE,
                             related_name="cameras")
    name = models.CharField(max_length=60)
    # the MediaMTX path this camera publishes to; also the publish username
    path = models.SlugField(max_length=40, unique=True)
    stream_key = models.CharField(max_length=40)
    # PULL mode: where the relay fetches this camera itself, e.g.
    # rtsp://user:pass@site-public-ip:8554/Preview_02_main. Set when the site
    # has a routable address and forwards the port to us — then NOTHING is
    # needed at the site, and the relay connects only while someone watches
    # (owner 2026-08-13: a box per site is not cost-effective). Blank = the
    # site publishes to us instead. Holds a password: admin-only, never in a
    # client payload.
    source_url = models.CharField(max_length=500, blank=True)
    location_note = models.CharField(max_length=160, blank=True)
    is_active = models.BooleanField(default=True)
    client_visible = models.BooleanField(default=False)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["site_id", "name", "id"]

    def __str__(self):
        return f"{self.site.code} · {self.name}"


# ===== Biometric attendance terminals (owner 2026-08-23) =====
#
# Face/fingerprint terminals at the gate on the bigger sites. A punch is
# EVIDENCE that a worker was at the gate — never a day's pay by itself. The raw
# log below is never edited, and the day grid the clerk confirms is derived from
# it, so any figure can be traced back to the punch behind it. Fingerprint
# templates never leave the device: all we ever receive is a numeric user ID
# and a timestamp.

class AttendanceDevice(models.Model):
    """A terminal at a site. ZKTeco's ADMS/push protocol identifies a device by
    its serial number alone, so a serial must be registered here before any of
    its punches are accepted — an unknown serial is refused and logged."""

    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="attendance_devices")
    name = models.CharField(max_length=60)          # "Camp gate"
    serial = models.CharField(max_length=40, unique=True)
    model = models.CharField(max_length=60, blank=True)
    location_note = models.CharField(max_length=120, blank=True)
    is_active = models.BooleanField(default=True)
    # Health, so a dead terminal shows the same morning rather than at month end
    last_seen_at = models.DateTimeField(null=True, blank=True)
    last_punch_at = models.DateTimeField(null=True, blank=True)
    punches_received = models.PositiveIntegerField(default=0)
    registered_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                      null=True, blank=True,
                                      related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["site_id", "name"]

    def __str__(self):
        return f"{self.site.code} · {self.name} ({self.serial})"


class BiometricEnrolment(models.Model):
    """Which device user ID belongs to which worker.

    The ID is the numeric part of the employee number (EMP-0603 -> 603), so
    matching is exact and needs no second numbering scheme. Held explicitly all
    the same: it records who enrolled whom and when, and it is what tells us a
    worker on site has not been enrolled yet.
    """

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE,
                                 related_name="biometric_enrolments")
    device_user_id = models.CharField(max_length=20)
    site = models.ForeignKey(Site, on_delete=models.PROTECT, null=True,
                             blank=True, related_name="+")
    finger_count = models.PositiveSmallIntegerField(default=0)
    face_enrolled = models.BooleanField(default=False)
    card_enrolled = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    enrolled_on = models.DateField(null=True, blank=True)
    enrolled_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    removed_on = models.DateField(null=True, blank=True)
    notes = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["employee__emp_no"]
        constraints = [
            models.UniqueConstraint(
                fields=["device_user_id"],
                condition=models.Q(is_active=True),
                name="uniq_active_device_user_id"),
        ]

    def __str__(self):
        return f"{self.employee.emp_no} -> {self.device_user_id}"


class DevicePunch(models.Model):
    """One punch, exactly as the terminal sent it. Never edited.

    A re-send after a network outage must not double-count, so (device,
    device_user_id, punched_at) is unique — the device may safely repeat itself.
    A line we cannot parse is still stored, because a punch we failed to read is
    the one most worth keeping.
    """

    class Status(models.TextChoices):
        MATCHED = "MATCHED", "Matched to a worker"
        UNKNOWN_ID = "UNKNOWN_ID", "No worker for this ID"
        UNPARSED = "UNPARSED", "Could not be read"

    class Direction(models.TextChoices):
        IN = "IN", "In"
        OUT = "OUT", "Out"
        UNKNOWN = "UNKNOWN", "Not stated"

    device = models.ForeignKey(AttendanceDevice, on_delete=models.PROTECT,
                               related_name="punches")
    device_user_id = models.CharField(max_length=20, blank=True)
    punched_at = models.DateTimeField(null=True, blank=True)
    direction = models.CharField(max_length=8, choices=Direction.choices,
                                 default=Direction.UNKNOWN)
    verify_mode = models.CharField(max_length=16, blank=True)  # face/finger/card
    employee = models.ForeignKey(Employee, on_delete=models.SET_NULL, null=True,
                                 blank=True, related_name="device_punches")
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.MATCHED)
    raw = models.TextField(blank=True)         # the line as received
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-punched_at", "-id"]
        indexes = [
            models.Index(fields=["device", "punched_at"]),
            models.Index(fields=["employee", "punched_at"]),
            models.Index(fields=["status"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["device", "device_user_id", "punched_at"],
                name="uniq_punch_per_device_user_time"),
        ]

    def __str__(self):
        return f"{self.device_user_id} @ {self.punched_at}"


# ===== HSE — safety management (owner 2026-08-29) =====
# The app's entire safety functionality was one checkbox and one free-text box
# on the daily report, and the checkbox failed OPEN: ticking "accident today"
# notified nobody and lived in an unvalidated JSON blob, so a malformed report
# read as "no accident" (conformance audit 2026-08-28). Nothing here is
# derived from that box; it is a register in its own right.


class SafetyIncident(models.Model):
    """What happened, what it meant, and what changed because of it.

    Everything is reported — a near miss is the cheapest lesson available and
    is deliberately the same record as an injury, so reporting one is never a
    bigger decision than reporting the other."""

    class Kind(models.TextChoices):
        NEAR_MISS = "NEAR_MISS", "Near miss"
        FIRST_AID = "FIRST_AID", "First aid"
        MEDICAL = "MEDICAL", "Medical treatment"
        LOST_TIME = "LOST_TIME", "Lost-time injury"
        FATALITY = "FATALITY", "Fatality"
        PROPERTY = "PROPERTY", "Property / plant damage"
        ENVIRONMENTAL = "ENVIRONMENTAL", "Environmental"
        DANGEROUS = "DANGEROUS", "Dangerous occurrence"

    # Kinds that are never closed without an investigation: someone was hurt,
    # or only luck stopped it.
    MUST_INVESTIGATE = {"MEDICAL", "LOST_TIME", "FATALITY", "DANGEROUS"}

    class Severity(models.TextChoices):
        LOW = "LOW", "Low"
        MEDIUM = "MEDIUM", "Medium"
        HIGH = "HIGH", "High"
        CRITICAL = "CRITICAL", "Critical"

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="safety_incident")
    kind = models.CharField(max_length=16, choices=Kind.choices)
    severity = models.CharField(max_length=8, choices=Severity.choices,
                                default=Severity.LOW)
    occurred_at = models.DateTimeField()
    location = models.TextField(blank=True)
    description = models.TextField()
    immediate_action = models.TextField(blank=True)
    # Work stopped / area closed — the fact a client's HSE audit asks for.
    work_stopped = models.BooleanField(default=False)

    reported_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                    related_name="+")
    reported_at = models.DateTimeField(auto_now_add=True)

    # Reportable to the authorities. Recorded as a decision with a date, not
    # inferred from severity, because the duty is a legal one.
    is_reportable = models.BooleanField(default=False)
    reported_to_authority_on = models.DateField(null=True, blank=True)
    authority_reference = models.CharField(max_length=60, blank=True)

    # Investigation
    investigated_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                        null=True, blank=True,
                                        related_name="+")
    investigation_started_at = models.DateTimeField(null=True, blank=True)
    root_cause = models.TextField(blank=True)
    contributing_factors = models.TextField(blank=True)
    lessons = models.TextField(blank=True)

    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="+")

    class Meta:
        ordering = ["-occurred_at"]

    def __str__(self):
        return f"{self.document.ref} — {self.get_kind_display()}"

    @property
    def is_injury(self):
        return self.kind in ("FIRST_AID", "MEDICAL", "LOST_TIME", "FATALITY")


class IncidentPerson(models.Model):
    """Someone involved. An employee where we know them, a free-text name
    where we don't — a subcontractor's man or a third party is still our
    incident."""

    class Involvement(models.TextChoices):
        INJURED = "INJURED", "Injured"
        INVOLVED = "INVOLVED", "Involved"
        WITNESS = "WITNESS", "Witness"

    incident = models.ForeignKey(SafetyIncident, on_delete=models.CASCADE,
                                 related_name="people")
    employee = models.ForeignKey("Employee", on_delete=models.PROTECT,
                                 null=True, blank=True, related_name="+")
    name = models.TextField(blank=True)          # when not an employee
    employer = models.TextField(blank=True)      # subcontractor / third party
    involvement = models.CharField(max_length=10, choices=Involvement.choices,
                                   default=Involvement.INVOLVED)
    injury = models.TextField(blank=True)
    body_part = models.CharField(max_length=60, blank=True)
    treatment = models.TextField(blank=True)
    days_lost = models.IntegerField(default=0)
    returned_to_work_on = models.DateField(null=True, blank=True)

    def display_name(self):
        if self.employee_id:
            return self.employee.full_name
        return self.name or "—"


class CorrectiveAction(models.Model):
    """Something that must change, owned by a person, with a date.

    Deliberately generic over its SOURCE DOCUMENT rather than tied to
    incidents: a non-conformance, a safety inspection and an audit finding all
    raise the same thing, and a company's open-actions list has to be one list
    (owner 2026-08-29). An incident cannot close while one of these is open."""

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        DONE = "DONE", "Done — awaiting verification"
        VERIFIED = "VERIFIED", "Verified closed"
        CANCELLED = "CANCELLED", "Cancelled"

    class Priority(models.TextChoices):
        LOW = "LOW", "Low"
        MEDIUM = "MEDIUM", "Medium"
        HIGH = "HIGH", "High"

    source_document = models.ForeignKey(Document, on_delete=models.CASCADE,
                                        related_name="corrective_actions")
    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="corrective_actions")
    project = models.ForeignKey(Project, on_delete=models.PROTECT, null=True,
                                blank=True, related_name="corrective_actions")
    description = models.TextField()
    # Prevent the same thing happening again, vs. fix this instance of it.
    is_preventive = models.BooleanField(default=False)
    owner = models.ForeignKey(User, on_delete=models.PROTECT,
                              related_name="corrective_actions")
    due_date = models.DateField()
    priority = models.CharField(max_length=8, choices=Priority.choices,
                                default=Priority.MEDIUM)
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.OPEN)

    raised_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                  related_name="+")
    raised_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                     null=True, blank=True, related_name="+")
    completion_note = models.TextField(blank=True)
    # Someone other than the doer confirms it actually happened.
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")

    class Meta:
        ordering = ["due_date", "-priority"]
        indexes = [models.Index(fields=["status", "due_date"])]

    @property
    def is_open(self):
        return self.status in ("OPEN", "IN_PROGRESS", "DONE")

    def days_overdue(self, as_of=None):
        from django.utils import timezone
        as_of = as_of or timezone.localdate()
        if not self.is_open:
            return 0
        return max((as_of - self.due_date).days, 0)


# --- HSE people records: what each worker was told, trained and issued -----
# The records an HSE officer already keeps on the bigger sites, and that a
# resort client's HSE audit asks for first (owner 2026-08-29). These are
# registers, not workflows: the officer is running the process, the app is
# holding the evidence.


def training_cert_path(instance, filename):
    """Unique per record — S3 file_overwrite would otherwise silently replace
    another worker's certificate of the same name."""
    return f"training/{instance.employee_id}/{instance.pk or 'new'}-{filename}"


class ToolboxTalk(models.Model):
    """A briefing given on site, and who was standing there for it."""

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="toolbox_talk")
    topic = models.TextField()
    delivered_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                     related_name="+")
    presenter_name = models.TextField(blank=True)   # if not an app user
    delivered_at = models.DateTimeField()
    duration_min = models.IntegerField(null=True, blank=True)
    location = models.TextField(blank=True)
    key_points = models.TextField(blank=True)

    class Meta:
        ordering = ["-delivered_at"]

    def __str__(self):
        return f"{self.document.ref} — {self.topic[:50]}"


class ToolboxAttendee(models.Model):
    """One person at a talk. An employee where we know them, free text where
    the man belongs to a subcontractor — their attendance is still our record."""

    talk = models.ForeignKey(ToolboxTalk, on_delete=models.CASCADE,
                             related_name="attendees")
    employee = models.ForeignKey("Employee", on_delete=models.PROTECT,
                                 null=True, blank=True, related_name="+")
    name = models.TextField(blank=True)
    employer = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["talk", "employee"],
                condition=models.Q(employee__isnull=False),
                name="uniq_attendee_per_talk"),
        ]

    def display_name(self):
        if self.employee_id:
            return self.employee.full_name
        return self.name or "—"


def induction_sheet_path(instance, filename):
    """Unique per record — S3 file_overwrite would otherwise let two signed
    sheets of the same name replace each other."""
    import uuid
    return (f"hse/inductions/{instance.ref or 'new'}/"
            f"{uuid.uuid4().hex[:12]}.pdf")


class InductionSession(models.Model):
    """A safety induction given on a site, SP-HSE-F01 (owner 2026-10-26, HSE
    forms brief C.1). Printed with the men picked from those not yet
    inducted on the site, signed by them, the trainer and the verifier, and
    uploaded — the upload gives each man his induction on this site. The PM
    verifies the session."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Being prepared"
        PRINTED = "PRINTED", "Printed — signed copy to upload"
        SIGNED = "SIGNED", "Signed copy uploaded — PM to verify"
        VERIFIED = "VERIFIED", "Verified"
        CANCELLED = "CANCELLED", "Cancelled"

    ref = models.CharField(max_length=24, unique=True)
    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="induction_sessions")
    held_on = models.DateField()
    language = models.CharField(max_length=2, blank=True)   # of training
    # anyone, including the resort's or a subcontractor's safety officer
    trainer_name = models.CharField(max_length=120)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.DRAFT)
    # topic numbers the trainer marked Not Applicable on the signed sheet
    topics_na = models.JSONField(default=list, blank=True)
    form_rev = models.CharField(max_length=20, default="F01 Rev 0")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    printed_at = models.DateTimeField(null=True, blank=True)
    signed_copy = models.FileField(upload_to=induction_sheet_path, null=True,
                                   blank=True)
    uploaded_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    uploaded_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    verified_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-held_on", "-id"]

    def __str__(self):
        return f"{self.ref} {self.site.code} {self.held_on}"


class InductionAttendee(models.Model):
    session = models.ForeignKey(InductionSession, on_delete=models.CASCADE,
                                related_name="attendees")
    employee = models.ForeignKey("Employee", on_delete=models.PROTECT,
                                 related_name="+")
    # unticked when uploading if he did not sign on the day
    attended = models.BooleanField(default=True)

    class Meta:
        ordering = ["id"]
        constraints = [models.UniqueConstraint(
            fields=["session", "employee"], name="uniq_induction_attendee")]


class SafetyInduction(models.Model):
    """A worker was inducted onto a site before starting. One per worker per
    site; re-inducting supersedes rather than duplicates."""

    employee = models.ForeignKey("Employee", on_delete=models.PROTECT,
                                 related_name="inductions")
    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="inductions")
    inducted_on = models.DateField()
    inducted_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                    related_name="+")
    topics = models.TextField(blank=True)
    valid_until = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    # the signed session it came from (SP-HSE-F01); blank for one recorded
    # by hand before sessions existed
    session = models.ForeignKey(InductionSession, on_delete=models.SET_NULL,
                                null=True, blank=True, related_name="records")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-inducted_on"]
        indexes = [models.Index(fields=["employee", "site"])]


class TrainingRecord(models.Model):
    """Training and competency, with an expiry. Plant-operator licences are
    the operational risk here, not just the certification one: an expired
    ticket is a man on an excavator he is no longer certified to drive."""

    class Category(models.TextChoices):
        PLANT = "PLANT", "Plant / equipment operator"
        HEIGHT = "HEIGHT", "Working at height"
        CONFINED = "CONFINED", "Confined space"
        LIFTING = "LIFTING", "Lifting / rigging"
        ELECTRICAL = "ELECTRICAL", "Electrical"
        HOT_WORK = "HOT_WORK", "Hot work"
        FIRST_AID = "FIRST_AID", "First aid"
        SCAFFOLD = "SCAFFOLD", "Scaffolding"
        DIVING = "DIVING", "Diving / marine"
        GENERAL = "GENERAL", "General safety"

    employee = models.ForeignKey("Employee", on_delete=models.PROTECT,
                                 related_name="training")
    category = models.CharField(max_length=12, choices=Category.choices,
                                default=Category.GENERAL)
    title = models.TextField()
    issuer = models.TextField(blank=True)
    reference = models.CharField(max_length=60, blank=True)
    issued_on = models.DateField(null=True, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    certificate = models.FileField(upload_to=training_cert_path, null=True,
                                   blank=True)
    notes = models.TextField(blank=True)
    recorded_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                    related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    # Watermark so the expiry sweep does not re-fire the same reminder daily.
    last_alert_stage = models.CharField(max_length=8, blank=True)

    class Meta:
        ordering = ["expires_on", "employee"]
        indexes = [models.Index(fields=["expires_on"])]

    def days_to_expiry(self, as_of=None):
        from django.utils import timezone
        if not self.expires_on:
            return None
        return (self.expires_on - (as_of or timezone.localdate())).days


class PpeIssue(models.Model):
    """PPE handed to a worker. Kept per issue, not as a running balance: the
    question an audit asks is "when was he last given a harness", and a
    balance cannot answer it."""

    employee = models.ForeignKey("Employee", on_delete=models.PROTECT,
                                 related_name="ppe_issues")
    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="ppe_issues")
    item = models.CharField(max_length=80)
    qty = models.IntegerField(default=1)
    issued_on = models.DateField()
    issued_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                  related_name="+")
    replacement = models.BooleanField(default=False)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-issued_on"]
        indexes = [models.Index(fields=["employee", "issued_on"])]


# --- HSE work records: permits, risk assessments, inspections -------------


class WorkPermit(models.Model):
    """Permission to do something dangerous, for a stated window, with stated
    precautions — and handed back when the work is done. An open permit past
    its end time is the exception the register exists to surface."""

    class Kind(models.TextChoices):
        HOT_WORK = "HOT_WORK", "Hot work"
        CONFINED = "CONFINED", "Confined space"
        HEIGHT = "HEIGHT", "Working at height"
        LIFTING = "LIFTING", "Lifting operation"
        EXCAVATION = "EXCAVATION", "Excavation"
        ELECTRICAL = "ELECTRICAL", "Electrical / isolation"
        DIVING = "DIVING", "Diving / marine"
        OTHER = "OTHER", "Other"

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="work_permit")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    location = models.TextField()
    description = models.TextField()
    valid_from = models.DateTimeField()
    valid_to = models.DateTimeField()
    # Free text rather than a fixed checklist: the precautions for hot work in
    # a plant room are not the precautions for hot work on a jetty, and the
    # HSE officer decides them, not the software (owner 2026-08-29).
    precautions = models.TextField(blank=True)
    issued_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                  related_name="+")
    # Who took it on — usually a supervisor, sometimes a subcontractor's man.
    accepted_by_name = models.TextField(blank=True)
    accepted_by_employee = models.ForeignKey("Employee",
                                             on_delete=models.PROTECT,
                                             null=True, blank=True,
                                             related_name="+")
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="+")
    closing_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-valid_from"]

    def is_expired(self, now=None):
        from django.utils import timezone
        return (self.document.status == "ISSUED"
                and self.valid_to < (now or timezone.now()))


class RiskAssessment(models.Model):
    """The hazards in a task and what is done about them. Superseded rather
    than edited once issued, so what the crew was working to on a given day
    stays answerable."""

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="risk_assessment")
    activity = models.TextField()
    assessed_on = models.DateField()
    assessed_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                    related_name="+")
    assessor_name = models.TextField(blank=True)      # the HSE officer
    review_on = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    supersedes = models.ForeignKey("self", on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")

    class Meta:
        ordering = ["-assessed_on"]


class RiskHazard(models.Model):
    """One hazard line. Rating is likelihood x severity on a 5x5 matrix —
    stored, not computed on read, so a later change to the banding cannot
    silently re-rate an assessment that was already issued."""

    BANDS = [(4, "LOW"), (9, "MEDIUM"), (14, "HIGH"), (25, "CRITICAL")]

    assessment = models.ForeignKey(RiskAssessment, on_delete=models.CASCADE,
                                   related_name="hazards")
    hazard = models.TextField()
    who_at_risk = models.TextField(blank=True)
    existing_controls = models.TextField(blank=True)
    likelihood = models.IntegerField(default=1)       # 1..5
    severity = models.IntegerField(default=1)         # 1..5
    rating = models.IntegerField(default=1)
    band = models.CharField(max_length=8, blank=True)
    further_controls = models.TextField(blank=True)
    residual_likelihood = models.IntegerField(null=True, blank=True)
    residual_severity = models.IntegerField(null=True, blank=True)
    residual_rating = models.IntegerField(null=True, blank=True)
    residual_band = models.CharField(max_length=8, blank=True)
    sort_order = models.IntegerField(default=0)

    class Meta:
        ordering = ["assessment", "sort_order"]

    @classmethod
    def band_for(cls, rating):
        for ceiling, name in cls.BANDS:
            if rating <= ceiling:
                return name
        return "CRITICAL"


class SafetyInspection(models.Model):
    """A walk round: what was looked at, what was found, and what had to
    change. Findings become corrective actions on this document, through the
    same register everything else uses."""

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="safety_inspection")
    area = models.TextField()
    inspected_on = models.DateField()
    inspected_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                     related_name="+")
    inspector_name = models.TextField(blank=True)
    # Rows of {item, result: OK|NOT_OK|NA, note} — the checklist an HSE
    # officer already uses, kept as data rather than as a fixed form.
    checklist = models.JSONField(default=list, blank=True)
    summary = models.TextField(blank=True)

    class Meta:
        ordering = ["-inspected_on"]

    def counts(self):
        rows = self.checklist if isinstance(self.checklist, list) else []
        out = {"ok": 0, "not_ok": 0, "na": 0}
        for row in rows:
            key = str((row or {}).get("result", "")).lower()
            if key in ("ok", "not_ok", "na"):
                out[key] += 1
        return out


# ===== QA / QC — inspection & test plans, non-conformance, suppliers =====
# The audit found real submittal and inspection workflows but no NCR register
# and no supplier evaluation, so a quality failure had nowhere to live and a
# supplier who kept causing them was never rated (conformance audit
# 2026-08-28).


class InspectionTestPlan(models.Model):
    """What will be inspected, when, by whom, and against what.

    Superseded rather than edited once issued: a consultant who signed off
    against revision A must still be able to see revision A."""

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="itp")
    title = models.TextField()
    discipline = models.CharField(max_length=60, blank=True)
    prepared_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                    related_name="+")
    prepared_on = models.DateField()
    notes = models.TextField(blank=True)
    supersedes = models.ForeignKey("self", on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")

    class Meta:
        ordering = ["-prepared_on"]


class ItpItem(models.Model):
    """One inspection point.

    The point TYPE is the whole value of an ITP: a hold point stops the work
    until it is signed off, a witness point invites attendance but does not
    stop anything. Getting that distinction into the record is what lets a
    consultant trust the plan."""

    class PointType(models.TextChoices):
        HOLD = "HOLD", "Hold — work stops until signed"
        WITNESS = "WITNESS", "Witness — invited to attend"
        REVIEW = "REVIEW", "Review — records reviewed after"
        MONITOR = "MONITOR", "Monitor — surveillance only"

    class Party(models.TextChoices):
        US = "US", "Us"
        CONSULTANT = "CONSULTANT", "Consultant"
        CLIENT = "CLIENT", "Client"
        THIRD_PARTY = "THIRD_PARTY", "Third party"

    plan = models.ForeignKey(InspectionTestPlan, on_delete=models.CASCADE,
                             related_name="items")
    sort_order = models.IntegerField(default=0)
    activity = models.TextField()
    reference = models.TextField(blank=True)      # spec clause / drawing
    acceptance_criteria = models.TextField(blank=True)
    point_type = models.CharField(max_length=8, choices=PointType.choices,
                                  default=PointType.REVIEW)
    responsible = models.CharField(max_length=12, choices=Party.choices,
                                   default=Party.US)
    frequency = models.CharField(max_length=80, blank=True)
    record_required = models.TextField(blank=True)

    class Meta:
        ordering = ["plan", "sort_order"]


class ItpRecord(models.Model):
    """Evidence that an inspection point was actually carried out."""

    class Result(models.TextChoices):
        PASS = "PASS", "Pass"
        FAIL = "FAIL", "Fail"
        NA = "NA", "Not applicable"

    item = models.ForeignKey(ItpItem, on_delete=models.CASCADE,
                             related_name="records")
    location = models.TextField(blank=True)       # villa 3, grid B-4
    inspected_on = models.DateField()
    inspected_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                     related_name="+")
    inspector_name = models.TextField(blank=True)
    result = models.CharField(max_length=4, choices=Result.choices)
    note = models.TextField(blank=True)
    # The client-facing inspection request this point was signed off through,
    # where one was raised — evidence by linkage, not a second copy of it.
    inspection_request = models.ForeignKey(Document, on_delete=models.SET_NULL,
                                           null=True, blank=True,
                                           related_name="itp_records")

    class Meta:
        ordering = ["-inspected_on"]


class NonConformance(models.Model):
    """Work, material or process that does not meet its requirement.

    Corrective actions hang off the same register the safety module uses, so
    the company's open-actions list stays one list."""

    class Category(models.TextChoices):
        WORKMANSHIP = "WORKMANSHIP", "Workmanship"
        MATERIAL = "MATERIAL", "Material"
        DOCUMENTATION = "DOCUMENTATION", "Documentation"
        PROCESS = "PROCESS", "Process"
        SUPPLIER = "SUPPLIER", "Supplier / subcontractor"

    class Severity(models.TextChoices):
        MINOR = "MINOR", "Minor"
        MAJOR = "MAJOR", "Major"
        CRITICAL = "CRITICAL", "Critical"

    class Disposition(models.TextChoices):
        REWORK = "REWORK", "Rework to specification"
        REPAIR = "REPAIR", "Repair"
        USE_AS_IS = "USE_AS_IS", "Use as is (concession)"
        REGRADE = "REGRADE", "Re-grade / re-use elsewhere"
        REJECT = "REJECT", "Reject / remove"

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="ncr")
    category = models.CharField(max_length=14, choices=Category.choices)
    severity = models.CharField(max_length=8, choices=Severity.choices,
                                default=Severity.MINOR)
    raised_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                  related_name="+")
    raised_on = models.DateField()
    location = models.TextField(blank=True)
    description = models.TextField()
    # What it breaches — the clause, drawing or standard. An NCR without this
    # is an opinion.
    requirement = models.TextField(blank=True)
    # Whose failure it was, where that is someone we buy from.
    supplier = models.ForeignKey("Supplier", on_delete=models.PROTECT,
                                 null=True, blank=True, related_name="ncrs")
    subcontract_agreement = models.ForeignKey(
        "Document", on_delete=models.PROTECT, null=True, blank=True,
        related_name="subcontract_ncrs")

    disposition = models.CharField(max_length=10,
                                   choices=Disposition.choices, blank=True)
    disposition_note = models.TextField(blank=True)
    disposition_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                       null=True, blank=True,
                                       related_name="+")
    disposition_at = models.DateTimeField(null=True, blank=True)
    root_cause = models.TextField(blank=True)
    cost_impact = models.DecimalField(max_digits=14, decimal_places=2,
                                      null=True, blank=True)

    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="+")
    verification_note = models.TextField(blank=True)
    # Where it came from, when a failed check on a signed work checklist
    # raised it: the checklist, and the number of the check on that sheet.
    work_checklist = models.ForeignKey(
        "WorkChecklist", on_delete=models.PROTECT, null=True, blank=True,
        related_name="ncrs")
    work_checklist_check = models.PositiveSmallIntegerField(null=True,
                                                            blank=True)

    class Meta:
        ordering = ["-raised_on"]

    def __str__(self):
        return f"{self.document.ref} — {self.get_category_display()}"


class SupplierEvaluation(models.Model):
    """A periodic rating of a supplier, closing the ISO 9001 gap the audit
    found. Scores are entered by a person; the non-conformance count against
    that supplier is counted by the system, so the rating has evidence beside
    it rather than only an opinion."""

    supplier = models.ForeignKey("Supplier", on_delete=models.CASCADE,
                                 related_name="evaluations")
    period_start = models.DateField()
    period_end = models.DateField()
    quality = models.IntegerField(default=3)          # 1..5
    delivery = models.IntegerField(default=3)
    price = models.IntegerField(default=3)
    responsiveness = models.IntegerField(default=3)
    documentation = models.IntegerField(default=3)
    score = models.DecimalField(max_digits=4, decimal_places=2, default=0)
    band = models.CharField(max_length=12, blank=True)
    ncr_count = models.IntegerField(default=0)
    notes = models.TextField(blank=True)
    evaluated_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                     related_name="+")
    evaluated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-period_end", "supplier"]
        constraints = [
            models.UniqueConstraint(
                fields=["supplier", "period_start", "period_end"],
                name="uniq_supplier_evaluation_period"),
        ]

    @staticmethod
    def band_for(score):
        if score >= 4.5:
            return "PREFERRED"
        if score >= 3.5:
            return "APPROVED"
        if score >= 2.5:
            return "CONDITIONAL"
        return "UNACCEPTABLE"


# ===== Contract & time — correspondence, delay, entitlement =====
# There was no notice document of any kind, no correspondence or RFI register,
# no delay-event log and no time-bar clock. When a client claimed delay we had
# daily reports and photographs but no structured evidence chain — and under a
# FIDIC-derived form, an entitlement not noticed inside its window is an
# entitlement lost (conformance audit 2026-08-28).


class Correspondence(models.Model):
    """One register for letters, RFIs, instructions and notices.

    They share a shape — a party, a direction, a subject, and a clock for the
    reply — so they share a table and a screen. The per-kind document type
    keeps the reference readable: RFI-SFR-012, not COR-SFR-012."""

    class Kind(models.TextChoices):
        RFI = "RFI", "Request for information"
        LTR = "LTR", "Letter"
        INS = "INS", "Instruction"
        NTC = "NTC", "Contractual notice"

    class Direction(models.TextChoices):
        IN = "IN", "Received"
        OUT = "OUT", "Sent"

    class Party(models.TextChoices):
        CLIENT = "CLIENT", "Client / Employer"
        CONSULTANT = "CONSULTANT", "Consultant / Engineer"
        SUBCONTRACTOR = "SUBCONTRACTOR", "Subcontractor"
        SUPPLIER = "SUPPLIER", "Supplier"
        AUTHORITY = "AUTHORITY", "Authority"
        OTHER = "OTHER", "Other"

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="correspondence")
    kind = models.CharField(max_length=4, choices=Kind.choices)
    direction = models.CharField(max_length=3, choices=Direction.choices)
    party = models.CharField(max_length=14, choices=Party.choices,
                             default=Party.CLIENT)
    party_name = models.TextField(blank=True)
    their_ref = models.CharField(max_length=80, blank=True)
    subject = models.TextField()
    body = models.TextField(blank=True)
    dated_on = models.DateField()

    response_required = models.BooleanField(default=True)
    response_due = models.DateField(null=True, blank=True)
    responded_on = models.DateField(null=True, blank=True)
    response_summary = models.TextField(blank=True)
    # The reply, where it is itself a record in this register.
    response_document = models.ForeignKey(Document, on_delete=models.SET_NULL,
                                          null=True, blank=True,
                                          related_name="+")

    # Notice-only. The clause it is served under and the date by which it had
    # to be served for the entitlement to survive.
    clause = models.CharField(max_length=80, blank=True)
    aware_on = models.DateField(null=True, blank=True)
    time_bar_on = models.DateField(null=True, blank=True)

    raised_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                  related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-dated_on", "-id"]
        indexes = [models.Index(fields=["kind", "response_due"])]

    def days_outstanding(self, as_of=None):
        """How long a reply has been owed. Negative = still inside the
        window; positive = late."""
        from django.utils import timezone
        if self.responded_on or not self.response_due:
            return None
        return ((as_of or timezone.localdate()) - self.response_due).days

    def served_late(self):
        """A notice served after its own time bar. Recorded rather than
        blocked: the fact is what matters, and hiding it helps nobody."""
        if not self.time_bar_on:
            return None
        return self.dated_on > self.time_bar_on


class DelayEvent(models.Model):
    """Something that delayed the work, what it hit, and who carries it.

    RESPONSIBILITY is the field that decides entitlement — an employer-risk
    event may buy time and money, a contractor-risk one buys neither, and a
    neutral event (weather) typically buys time only. Recording it at the
    moment it happens is the whole point; deciding it two years later from
    photographs is what loses claims."""

    class Cause(models.TextChoices):
        WEATHER = "WEATHER", "Weather / sea conditions"
        LATE_INFORMATION = "LATE_INFORMATION", "Information late"
        INSTRUCTION = "INSTRUCTION", "Instruction / variation"
        ACCESS = "ACCESS", "Access not given"
        LATE_MATERIAL = "LATE_MATERIAL", "Material late"
        SUBCONTRACTOR = "SUBCONTRACTOR", "Subcontractor"
        AUTHORITY = "AUTHORITY", "Authority / permit"
        OUR_OWN = "OUR_OWN", "Our own resource or method"
        OTHER = "OTHER", "Other"

    class Responsibility(models.TextChoices):
        EMPLOYER = "EMPLOYER", "Employer risk"
        CONTRACTOR = "CONTRACTOR", "Our risk"
        NEUTRAL = "NEUTRAL", "Neutral (shared)"
        UNDECIDED = "UNDECIDED", "Not yet decided"

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="delay_event")
    project = models.ForeignKey(Project, on_delete=models.PROTECT,
                                related_name="delay_events")
    title = models.TextField()
    description = models.TextField(blank=True)
    cause = models.CharField(max_length=17, choices=Cause.choices)
    responsibility = models.CharField(max_length=11,
                                      choices=Responsibility.choices,
                                      default=Responsibility.UNDECIDED)
    started_on = models.DateField()
    ended_on = models.DateField(null=True, blank=True)   # null = still running
    days_lost = models.IntegerField(null=True, blank=True)
    mitigation = models.TextField(blank=True)

    activities = models.ManyToManyField(ProgrammeActivity, blank=True,
                                        related_name="delay_events")
    # Evidence by linkage: the DPR that recorded it, the RFI that went
    # unanswered, the shipment that arrived late. Never a second copy of it.
    evidence = models.ManyToManyField(Document, blank=True,
                                      related_name="evidences_delays")
    notice = models.ForeignKey(Correspondence, on_delete=models.SET_NULL,
                               null=True, blank=True,
                               related_name="delay_events")

    raised_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                  related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-started_on"]

    def duration_days(self, as_of=None):
        from django.utils import timezone
        end = self.ended_on or (as_of or timezone.localdate())
        return max((end - self.started_on).days + 1, 0)


class ExtensionOfTime(models.Model):
    """An application built out of delay events, not typed from memory.

    Awarding one re-baselines the programme, so what the project is measured
    against afterwards is the extended plan — which is the point of having a
    baseline that survives revision."""

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="eot")
    project = models.ForeignKey(Project, on_delete=models.PROTECT,
                                related_name="eot_applications")
    delay_events = models.ManyToManyField(DelayEvent, blank=True,
                                          related_name="eot_applications")
    days_claimed = models.IntegerField(default=0)
    days_awarded = models.IntegerField(null=True, blank=True)
    submitted_on = models.DateField(null=True, blank=True)
    decided_on = models.DateField(null=True, blank=True)
    revised_completion = models.DateField(null=True, blank=True)
    grounds = models.TextField(blank=True)
    decision_note = models.TextField(blank=True)
    baseline = models.ForeignKey("ProgrammeBaseline", on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="+")

    raised_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                  related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


# ===== Handover — the dossier, assembled as the job runs =====
# There was no snag list, no taking-over or making-good record and no handover
# pack; `defects_liability_months` sat on the project and was read by nothing
# (conformance audit 2026-08-28). For a contractor handing villas to a resort,
# this is the part of the job the client experiences most directly.
#
# The dossier is created WITH the project, not at the end of it. Records that
# already exist — an approved inspection request, a passed test, an approved
# submittal — become candidates for it as they are produced, so handover is
# assembled by construction rather than reconstructed from memory in the last
# fortnight (external review, owner 2026-08-29).


def handover_file_path(instance, filename):
    return (f"handover/{instance.dossier.project_id}/"
            f"{instance.pk or 'new'}-{filename}")


def project_handover_path(instance, filename):
    import uuid
    ext = ("." + filename.rsplit(".", 1)[1].lower()[:6]) if "." in filename else ""
    return f"handover/projects/{uuid.uuid4().hex[:14]}{ext}"


class HandoverDossier(models.Model):
    project = models.OneToOneField(Project, on_delete=models.CASCADE,
                                   related_name="handover")
    target_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    # Taking-over and making-good: the milestones the DLP clock hangs off.
    taking_over_on = models.DateField(null=True, blank=True)
    taking_over_ref = models.CharField(max_length=60, blank=True)
    making_good_on = models.DateField(null=True, blank=True)
    making_good_ref = models.CharField(max_length=60, blank=True)

    # The handover certificate for the whole project (owner 2026-12-08):
    # offered → inspected jointly → taken over on a certificate Planet
    # prints, as a unit is handed over on its own. It does not wait for the
    # document pack — what is still owed prints as documents to follow — and
    # a major snag still open holds it. Blank status = not started.
    class CertificateStatus(models.TextChoices):
        OFFERED = "OFFERED", "Offered for handover"
        INSPECTED = "INSPECTED", "Inspected"
        TAKEN_OVER = "TAKEN_OVER", "Taken over"

    certificate_status = models.CharField(
        max_length=12, choices=CertificateStatus.choices, blank=True)
    certificate_no = models.CharField(max_length=30, blank=True)
    offered_on = models.DateField(null=True, blank=True)
    offered_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    proposed_inspection = models.DateField(null=True, blank=True)
    offer_notes = models.TextField(blank=True)
    inspected_on = models.DateField(null=True, blank=True)
    client_attendees = models.TextField(blank=True)
    our_attendees = models.TextField(blank=True)
    inspection_notes = models.TextField(blank=True)
    # the client has no login: who signed for them, in whose words
    client_signatory = models.CharField(max_length=120, blank=True)
    client_position = models.CharField(max_length=120, blank=True)
    signed_copy = models.FileField(upload_to=project_handover_path,
                                   null=True, blank=True)
    taken_over_recorded_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True,
        related_name="+")

    def defects_liability_ends(self):
        """When the DLP runs out — the clock the audit found was never
        started, because nothing read defects_liability_months."""
        months = self.project.defects_liability_months
        if not (self.taking_over_on and months):
            return None
        year = self.taking_over_on.year + (self.taking_over_on.month - 1
                                           + months) // 12
        month = (self.taking_over_on.month - 1 + months) % 12 + 1
        day = min(self.taking_over_on.day, 28)
        from datetime import date as _date
        return _date(year, month, day)


class HandoverItem(models.Model):
    """One thing the client is owed at handover.

    It can POINT at a record the app already holds — an inspection request, a
    material approval, a test plan — or carry an uploaded file for the things
    that arrive as paper: cube test reports, as-built drawings, O&M manuals,
    warranties. Both, where a scan supplements the record."""

    class Section(models.TextChoices):
        AS_BUILT = "AS_BUILT", "As-built drawings"
        INSPECTION = "INSPECTION", "Inspection requests & checklists"
        TEST = "TEST", "Test & commissioning records"
        SUBMITTAL = "SUBMITTAL", "Approved material submittals"
        OM_MANUAL = "OM_MANUAL", "O&M manuals"
        WARRANTY = "WARRANTY", "Warranties & guarantees"
        CERTIFICATE = "CERTIFICATE", "Statutory & authority certificates"
        TRAINING = "TRAINING", "Client training records"
        SPARES = "SPARES", "Spares & attic stock"
        OTHER = "OTHER", "Other"

    class Discipline(models.TextChoices):
        CIVIL = "CIVIL", "Civil / structural"
        MEP = "MEP", "MEP"
        FINISHES = "FINISHES", "Finishes"
        EXTERNAL = "EXTERNAL", "External works"
        GENERAL = "GENERAL", "General"

    # Everything between REQUIRED and NOT_APPLICABLE is DERIVED: an item
    # becomes SUBMITTED by going out on a transmittal and ACCEPTED/RETURNED by
    # the client's recorded response. Staff pick the two ends only — the pack
    # used to let someone choose "Accepted by the client" from a dropdown,
    # which recorded our opinion of the client's opinion (owner 2026-09-01).
    class Status(models.TextChoices):
        REQUIRED = "REQUIRED", "Required — not yet provided"
        SUBMITTED = "SUBMITTED", "Submitted to the client"
        ACCEPTED = "ACCEPTED", "Accepted by the client"
        RETURNED = "RETURNED", "Returned for correction"
        NOT_APPLICABLE = "NOT_APPLICABLE", "Not applicable"

    SETTABLE_BY_HAND = ("REQUIRED", "NOT_APPLICABLE")

    dossier = models.ForeignKey(HandoverDossier, on_delete=models.CASCADE,
                                related_name="items")
    section = models.CharField(max_length=12, choices=Section.choices)
    discipline = models.CharField(max_length=9, choices=Discipline.choices,
                                  default=Discipline.GENERAL)
    title = models.TextField()
    reference = models.CharField(max_length=80, blank=True)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=14, choices=Status.choices,
                              default=Status.REQUIRED)

    # Evidence by linkage, not duplication.
    document = models.ForeignKey(Document, on_delete=models.SET_NULL,
                                 null=True, blank=True,
                                 related_name="handover_items")
    file = models.FileField(upload_to=handover_file_path, null=True,
                            blank=True)

    # The revision currently with the client. A returned document comes back
    # as the next one, which is what a transmittal line records.
    revision = models.IntegerField(default=0)
    provided_on = models.DateField(null=True, blank=True)
    provided_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                    null=True, blank=True, related_name="+")
    accepted_on = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    sort_order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["dossier", "section", "sort_order", "id"]
        indexes = [models.Index(fields=["dossier", "section"])]
        constraints = [
            models.UniqueConstraint(
                fields=["dossier", "document"],
                condition=models.Q(document__isnull=False),
                name="uniq_handover_document_per_dossier"),
        ]

    @property
    def is_satisfied(self):
        """Out of our hands: submitted, accepted, or not owed at all. A
        returned document is NOT satisfied — it is back with us."""
        return self.status in ("SUBMITTED", "ACCEPTED", "NOT_APPLICABLE")

    @property
    def has_evidence(self):
        return bool(self.file) or self.document_id is not None


# The pack was assembled but never SENT: an item's status was a dropdown, so
# "Accepted by the client" recorded our opinion of the client's opinion. There
# was no record that a document had gone anywhere, under what reference, on
# what date, or what came back (owner 2026-09-01).
#
# A transmittal is the act of submission. Documents go to the Engineer in
# numbered batches, the response clock starts, and each document comes back
# with its own result. It is the same shape as the MAR/IR client_result the
# app already speaks, so handover does not invent a second vocabulary.


class HandoverTransmittal(models.Model):
    """A numbered batch of handover documents issued to the client."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft — being assembled"
        ISSUED = "ISSUED", "Issued to the client"
        CLOSED = "CLOSED", "Closed — every document answered"

    dossier = models.ForeignKey(HandoverDossier, on_delete=models.CASCADE,
                                related_name="transmittals")
    seq = models.IntegerField()
    ref = models.CharField(max_length=30)          # HO-TR-01
    status = models.CharField(max_length=8, choices=Status.choices,
                              default=Status.DRAFT)
    subject = models.TextField(blank=True)
    covering_note = models.TextField(blank=True)

    # Who it goes to. The Engineer/Consultant is a person at an organisation,
    # not a user of this app.
    addressed_to = models.CharField(max_length=120, blank=True)
    organisation = models.CharField(max_length=160, blank=True)

    issued_on = models.DateField(null=True, blank=True)
    issued_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="+")
    # The contract's review period. Default rather than rule — it varies by
    # contract, the same way the notice time bars do.
    response_days = models.IntegerField(default=14)
    response_due_on = models.DateField(null=True, blank=True)

    created_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-seq"]
        constraints = [
            models.UniqueConstraint(fields=["dossier", "seq"],
                                    name="uniq_transmittal_seq_per_dossier"),
        ]

    @property
    def is_overdue(self):
        from django.utils import timezone
        return bool(self.status == "ISSUED" and self.response_due_on
                    and self.response_due_on < timezone.localdate()
                    and self.lines.filter(result="").exists())


class HandoverTransmittalLine(models.Model):
    """One document on a transmittal, and what the client said about it."""

    class Result(models.TextChoices):
        APPROVED = "APPROVED", "Approved"
        APPROVED_WITH_COMMENTS = ("APPROVED_WITH_COMMENTS",
                                  "Approved with comments")
        REJECTED = "REJECTED", "Rejected — resubmit"

    transmittal = models.ForeignKey(HandoverTransmittal,
                                    on_delete=models.CASCADE,
                                    related_name="lines")
    item = models.ForeignKey(HandoverItem, on_delete=models.CASCADE,
                             related_name="transmittal_lines")
    # The revision that went out on THIS transmittal — a returned document
    # comes back as the next one, and the pack has to show which was answered.
    revision = models.IntegerField(default=0)
    sort_order = models.IntegerField(default=0)

    # The client's response. Blank until they answer.
    result = models.CharField(max_length=22, choices=Result.choices,
                              blank=True)
    result_on = models.DateField(null=True, blank=True)
    reviewed_by = models.CharField(max_length=120, blank=True)
    position = models.CharField(max_length=120, blank=True)
    reply_ref = models.CharField(max_length=80, blank=True)
    comments = models.TextField(blank=True)
    # Who on OUR side typed it in. The client has no login: the response is
    # hearsay unless we say whose hearsay it is.
    recorded_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    recorded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["transmittal", "sort_order", "id"]
        constraints = [
            models.UniqueConstraint(fields=["transmittal", "item"],
                                    name="uniq_item_per_transmittal"),
        ]

    @property
    def answered(self):
        return bool(self.result)


class SnagItem(models.Model):
    """A defect found at or after handover, with somebody's name on it.

    Separate from a non-conformance: an NCR is work that failed its
    specification during construction, a snag is what the client walks round
    and points at. They behave differently and are counted differently."""

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        FIXED = "FIXED", "Fixed — awaiting check"
        CLOSED = "CLOSED", "Closed"
        REJECTED = "REJECTED", "Not accepted as a defect"

    dossier = models.ForeignKey(HandoverDossier, on_delete=models.CASCADE,
                                related_name="snags")
    ref_no = models.CharField(max_length=20)
    location = models.TextField()
    discipline = models.CharField(max_length=9,
                                  choices=HandoverItem.Discipline.choices,
                                  default=HandoverItem.Discipline.GENERAL)
    description = models.TextField()
    raised_on = models.DateField()
    raised_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                  related_name="+")
    # Who owns the fix — our foreman, or a subcontractor.
    owner = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                              blank=True, related_name="snags")
    owner_note = models.TextField(blank=True)
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.OPEN)
    photo = models.FileField(upload_to=handover_file_path, null=True,
                             blank=True)
    fixed_on = models.DateField(null=True, blank=True)
    closed_on = models.DateField(null=True, blank=True)
    closed_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="+")
    # A snag found during the defects-liability period rather than at
    # taking-over — the distinction the client cares about.
    in_dlp = models.BooleanField(default=False)
    # The unit it was found in, where the project hands over unit by unit —
    # a villa, a pool (owner 2026-10-05). A unit can be handed over with
    # MINOR snags still open; a MAJOR one holds the handover.
    unit = models.ForeignKey("ProjectUnit", on_delete=models.SET_NULL,
                             null=True, blank=True, related_name="snags")
    severity = models.CharField(
        max_length=5, default="MINOR",
        choices=[("MINOR", "Minor"), ("MAJOR", "Major — holds the handover")])

    class Meta:
        ordering = ["dossier", "status", "due_date", "id"]
        constraints = [
            models.UniqueConstraint(fields=["dossier", "ref_no"],
                                    name="uniq_snag_ref_per_dossier"),
        ]

    @property
    def is_open(self):
        return self.status in ("OPEN", "IN_PROGRESS", "FIXED")


# --- Materials & site testing --------------------------------------------
# Cube tests, compaction, pressure tests and the rest were recorded nowhere:
# the reports existed as paper and only reached the app when somebody
# uploaded them into the handover pack at the end. They belong in the record
# as they are produced, so handover can PULL them like any other document
# (owner 2026-08-29).


def test_certificate_path(instance, filename):
    return (f"testing/{instance.test.document.site_id}/"
            f"{instance.pk or 'new'}-{filename}")


class MaterialTest(models.Model):
    """A request for a test, and the sample it was taken from.

    One request can carry several results — concrete cubes are tested at 7
    and 28 days from the same sample, and both belong to the same pour."""

    class Kind(models.TextChoices):
        CUBE = "CUBE", "Concrete cube (compressive strength)"
        SLUMP = "SLUMP", "Slump / workability"
        CORE = "CORE", "Concrete core"
        COMPACTION = "COMPACTION", "Compaction / field density"
        CBR = "CBR", "CBR / bearing"
        SIEVE = "SIEVE", "Sieve / grading"
        STEEL = "STEEL", "Steel tensile / bend"
        PRESSURE = "PRESSURE", "Pressure / leak test"
        WATER = "WATER", "Water quality"
        OTHER = "OTHER", "Other"

    # How long after sampling the defining result is due. Used to flag a
    # sample whose final result never came back.
    FINAL_AGE_DAYS = {"CUBE": 28, "CORE": 7}

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="material_test")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    element = models.TextField()               # "Villa 3 ground floor slab"
    location = models.TextField(blank=True)    # grid reference / chainage
    pour_ref = models.CharField(max_length=60, blank=True)
    grade = models.CharField(max_length=40, blank=True)      # C30/20, MS 25
    quantity = models.CharField(max_length=60, blank=True)   # m3 represented
    spec_reference = models.TextField(blank=True)
    acceptance_criteria = models.TextField(blank=True)
    required_value = models.DecimalField(max_digits=10, decimal_places=2,
                                         null=True, blank=True)
    unit = models.CharField(max_length=20, blank=True)       # N/mm², %, bar

    # A request is raised BEFORE the sample is taken, so the lab or the
    # consultant can attend — `sampled_on` is empty until it actually is
    # (owner 2026-08-29). Retrospective entry is still one step: supply the
    # sampling date on the request and it opens already sampled.
    requested_on = models.DateField(default=localdate)
    required_by = models.DateField(null=True, blank=True)
    sampled_on = models.DateField(null=True, blank=True)
    sampled_note = models.TextField(blank=True)
    lab_name = models.TextField(blank=True)
    witnessed_by = models.TextField(blank=True)   # consultant who attended
    # The inspection-and-test-plan point this satisfies, where there is one.
    itp_item = models.ForeignKey("ItpItem", on_delete=models.SET_NULL,
                                 null=True, blank=True,
                                 related_name="material_tests")
    # The approved mix this concrete was batched from. A strength figure on
    # its own says little — 32 N/mm² is a pass against a C30 mix and a
    # failure against a C40 one, and the consultant will ask which was
    # poured (owner 2026-08-30).
    mix_design = models.ForeignKey("Document", on_delete=models.SET_NULL,
                                   null=True, blank=True,
                                   related_name="tests_from_mix")
    # Raised when a result fails, so the failure has somewhere to go.
    ncr = models.ForeignKey("Document", on_delete=models.SET_NULL, null=True,
                            blank=True, related_name="failed_tests")
    notes = models.TextField(blank=True)
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                     related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-requested_on", "-id"]
        indexes = [models.Index(fields=["kind", "sampled_on"])]

    def final_age_days(self):
        return self.FINAL_AGE_DAYS.get(self.kind)

    def result_due_on(self):
        """Only meaningful once the sample exists — an unsampled request has
        no clock to run."""
        age = self.final_age_days()
        from datetime import timedelta
        if not (age and self.sampled_on):
            return None
        return self.sampled_on + timedelta(days=age)

    def is_overdue(self, as_of=None):
        """Sampled, past the age its defining result is due, and still without
        one. A cube sampled in June with no 28-day result is either a lost
        certificate or a failure nobody chased."""
        from django.utils import timezone
        if self.document.status in ("REQUESTED", "PASSED", "FAILED",
                                    "CANCELLED"):
            return False
        due = self.result_due_on()
        return bool(due and due < (as_of or timezone.localdate()))


class TestResult(models.Model):
    """One result against a request. Several per request is normal."""

    class Outcome(models.TextChoices):
        PASS = "PASS", "Pass"
        FAIL = "FAIL", "Fail"
        PENDING = "PENDING", "Awaited"

    test = models.ForeignKey(MaterialTest, on_delete=models.CASCADE,
                             related_name="results")
    report_ref = models.CharField(max_length=80, blank=True)  # the lab's
    specimen_ref = models.CharField(max_length=60, blank=True)  # cube id
    age_days = models.IntegerField(null=True, blank=True)     # 7 / 28
    tested_on = models.DateField(null=True, blank=True)
    value = models.DecimalField(max_digits=10, decimal_places=2, null=True,
                                blank=True)
    unit = models.CharField(max_length=20, blank=True)
    outcome = models.CharField(max_length=7, choices=Outcome.choices,
                               default=Outcome.PENDING)
    certificate = models.FileField(upload_to=test_certificate_path,
                                   null=True, blank=True)
    remarks = models.TextField(blank=True)
    recorded_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                    related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["test", "age_days", "id"]


class ReleaseNote(models.Model):
    """What changed, in the words of whoever shipped it.

    The banner tells people a new build exists; it cannot tell them why they
    should care. A line per release is cheap to write and is the difference
    between "reload, I suppose" and "the safety module is live" (owner
    2026-08-30)."""

    title = models.CharField(max_length=140)
    body = models.TextField(blank=True)
    released_on = models.DateField()
    # Free text — "HSE", "Quality" — so a reader can see which part moved.
    area = models.CharField(max_length=40, blank=True)
    published_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                     null=True, blank=True,
                                     related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-released_on", "-id"]

    def __str__(self):
        return f"{self.released_on} — {self.title[:60]}"


class StaffRequest(models.Model):
    """Something a person asks the company for: an advance, or leave.

    A request layer in front of machinery that already exists, deliberately.
    An advance already has a money path — an HR-origin PYR that waits for the
    Director and then clears to a Payment Voucher — and leave already has an
    execution path in core.leave. What neither had was the person asking:
    both started with HR raising it on somebody's behalf (owner 2026-08-30).

    So this model carries the ASK and the decision, and hands off. It never
    moves money and never moves a man between sites; it records which PYR and
    which WorkerLeave settled it, so the trail runs from the request through
    to the payment or the roster change.
    """

    class Kind(models.TextChoices):
        ADVANCE = "ADVANCE", "Salary advance"
        # Repaid over months from salary (owner 2026-11-01): the Director
        # approves an amount and a term, a Signatory authorises it, and the
        # payment request is raised for Finance with the loan on it.
        LOAN = "LOAN", "Staff loan"
        LEAVE_ANNUAL = "LEAVE_ANNUAL", "Annual leave"
        LEAVE_EMERGENCY = "LEAVE_EMERGENCY", "Emergency leave"

    class Status(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Waiting for the Director"
        APPROVED = "APPROVED", "Approved"
        DECLINED = "DECLINED", "Declined"
        DONE = "DONE", "Done"
        CANCELLED = "CANCELLED", "Withdrawn"

    LEAVE_KINDS = ("LEAVE_ANNUAL", "LEAVE_EMERGENCY")

    kind = models.CharField(max_length=16, choices=Kind.choices)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.SUBMITTED)
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT,
                                 related_name="staff_requests")
    raised_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                  related_name="+")
    reason = models.TextField(blank=True)

    # Advance. Always recovered in one month (owner 2026-08-30), so there is
    # no instalment count to carry.
    amount = models.DecimalField(max_digits=12, decimal_places=2, null=True,
                                 blank=True)
    # Loan: what was asked (amount above + months), what the Director
    # approved, from which payroll month it is deducted, and the Signatory's
    # authorisation (owner 2026-11-01).
    months = models.IntegerField(null=True, blank=True)
    approved_amount = models.DecimalField(max_digits=12, decimal_places=2,
                                          null=True, blank=True)
    approved_months = models.IntegerField(null=True, blank=True)
    first_year = models.IntegerField(null=True, blank=True)
    first_month = models.IntegerField(null=True, blank=True)
    authorised_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                      null=True, blank=True, related_name="+")
    authorised_at = models.DateTimeField(null=True, blank=True)
    authorisation_note = models.TextField(blank=True)
    # Leave.
    from_date = models.DateField(null=True, blank=True)
    to_date = models.DateField(null=True, blank=True)

    decided_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)

    done_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                blank=True, related_name="+")
    done_at = models.DateTimeField(null=True, blank=True)
    # What settled it: the payment request Finance raised, or the leave HR
    # granted. Either way the trail continues into the existing record.
    payment_request = models.ForeignKey("Document", on_delete=models.SET_NULL,
                                        null=True, blank=True,
                                        related_name="staff_requests")
    worker_leave = models.ForeignKey("WorkerLeave", on_delete=models.SET_NULL,
                                     null=True, blank=True,
                                     related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.kind} — {self.employee.full_name} ({self.status})"

    @property
    def is_leave(self):
        return self.kind in self.LEAVE_KINDS

    @property
    def days(self):
        if self.from_date and self.to_date:
            return (self.to_date - self.from_date).days + 1
        return 0


# ===== Worker fines (owner 2026-09-29) =====
# A worker who breaks a safety rule or the disciplinary code is fined. The
# site team records it, the site PM approves it, and an approved fine is
# deducted on that month's payroll — it is what fills PayrollLine.penalty,
# which is no longer typed in by hand. Deliberately stands alone: not tied to
# an HSE record or anything else (owner, same day).

class FineOffence(models.Model):
    """The company's list of finable offences with a standard amount. HR keeps
    it; a site picks from it (or "Other") so the same breach costs the same
    at every site."""

    class Category(models.TextChoices):
        SAFETY = "SAFETY", "Safety"
        DISCIPLINARY = "DISCIPLINARY", "Disciplinary"
        OTHER = "OTHER", "Other"

    name = models.CharField(max_length=120)
    category = models.CharField(max_length=14, choices=Category.choices,
                                default=Category.SAFETY)
    default_amount = models.DecimalField(max_digits=10, decimal_places=2,
                                         default=0)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["category", "sort_order", "name"]

    def __str__(self):
        return self.name


def fine_evidence_path(instance, filename):
    # Unique per record: S3 file_overwrite would otherwise let two fines'
    # photos replace each other (see ipr-corrections-and-storage).
    import uuid
    ext = ("." + filename.rsplit(".", 1)[1].lower()[:6]) if "." in filename else ""
    return f"fines/{instance.ref or 'new'}/{uuid.uuid4().hex[:12]}{ext}"


def signed_sheet_path(instance, filename):
    """Unique per record: S3 file_overwrite would otherwise let two signed
    sheets of the same name replace each other."""
    import uuid
    return (f"hse/signed/{getattr(instance, 'ref', '') or 'new'}/"
            f"{uuid.uuid4().hex[:12]}.pdf")


class WarningNotice(models.Model):
    """An employee warning notice, SP-HSE-F02 (owner 2026-10-26, HSE forms
    brief C.2).

    Raised by the site team for a direct or subcontract worker, approved by
    the site PM (never the person who raised it), printed, served, and made
    ACTIVE by uploading the signed copy. Kept on the worker's record beside
    fines and deliberately NOT linked to them: a warning never creates a
    fine and a fine never needs a warning (owner 2026-09-29)."""

    class Level(models.TextChoices):
        VERBAL = "VERBAL", "Verbal warning (recorded)"
        FIRST = "FIRST", "First written warning"
        FINAL = "FINAL", "Final written warning"
        REMOVAL = "REMOVAL", "Removal from site"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Awaiting PM approval"
        RETURNED = "RETURNED", "Returned to the site"
        APPROVED = "APPROVED", "Approved — to serve"
        ACTIVE = "ACTIVE", "Served — active"
        CANCELLED = "CANCELLED", "Cancelled"

    ref = models.CharField(max_length=24, unique=True)
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT,
                                 related_name="warnings")
    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="warning_notices")
    incident = models.ForeignKey("SafetyIncident", on_delete=models.SET_NULL,
                                 null=True, blank=True,
                                 related_name="warnings")
    event_date = models.DateField()
    # codes from the form's list (core/hse_warnings.OFFENCES) + free text
    offences = models.JSONField(default=list)
    other_offence = models.CharField(max_length=200, blank=True)
    what_happened = models.TextField()
    corrective_action = models.TextField(blank=True)
    supervisor = models.CharField(max_length=120, blank=True)
    level = models.CharField(max_length=8, choices=Level.choices)
    suggested_level = models.CharField(max_length=8, choices=Level.choices)
    level_reason = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.PENDING)
    raised_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                  related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=300, blank=True)
    # the printed form and its signed copy (the signed-sheet pattern)
    form_rev = models.CharField(max_length=20, default="F02 Rev 0")
    language = models.CharField(max_length=2, blank=True)
    printed_at = models.DateTimeField(null=True, blank=True)
    served_on = models.DateField(null=True, blank=True)
    refused_to_sign = models.BooleanField(default=False)
    witness_name = models.CharField(max_length=120, blank=True)
    signed_copy = models.FileField(upload_to=signed_sheet_path, null=True,
                                   blank=True)
    uploaded_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    uploaded_at = models.DateTimeField(null=True, blank=True)
    # counts toward the next level until this day; kept on file for good
    active_until = models.DateField(null=True, blank=True)
    # a removal opens the existing Remove batch for a direct worker
    removal_batch = models.ForeignKey("WorkerChangeRequest",
                                      on_delete=models.SET_NULL, null=True,
                                      blank=True, related_name="+")
    cancelled_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                     null=True, blank=True, related_name="+")
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-event_date", "-id"]
        indexes = [models.Index(fields=["employee", "status"]),
                   models.Index(fields=["site", "status"])]

    def __str__(self):
        return f"{self.ref} {self.employee.emp_no} {self.level}"


class WorkerFine(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Awaiting PM approval"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        CANCELLED = "CANCELLED", "Cancelled"

    ref = models.CharField(max_length=24, unique=True)
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT,
                                 related_name="fines")
    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="worker_fines")
    offence = models.ForeignKey(FineOffence, on_delete=models.SET_NULL,
                                null=True, blank=True, related_name="fines")
    category = models.CharField(max_length=14,
                                choices=FineOffence.Category.choices)
    violation_date = models.DateField()
    description = models.TextField()
    amount = models.DecimalField(max_digits=10, decimal_places=2)  # MVR
    evidence = models.FileField(upload_to=fine_evidence_path, null=True,
                                blank=True)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.PENDING)
    recorded_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                    related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=300, blank=True)
    # The payroll month it comes off: the month of the breach, or the first
    # month after it whose run is still open to HR when the PM approves.
    deduct_year = models.PositiveIntegerField(null=True, blank=True)
    deduct_month = models.PositiveSmallIntegerField(null=True, blank=True)
    # Set when the run it was deducted on locks — the fine is then spent.
    payroll_line = models.ForeignKey("PayrollLine", on_delete=models.SET_NULL,
                                     null=True, blank=True,
                                     related_name="fines")
    carried_note = models.CharField(max_length=200, blank=True)
    cancelled_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                     blank=True, related_name="+")
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-violation_date", "-id"]
        indexes = [models.Index(fields=["status", "deduct_year",
                                        "deduct_month"]),
                   models.Index(fields=["employee", "status"])]

    def __str__(self):
        return f"{self.ref} {self.employee.emp_no} {self.amount}"


# ===== The books: double-entry general ledger (FINANCE_BUILD_BRIEF.md) =====
# The company's own set of books, opened 1 January 2026 on the audited 2025
# balances (owner 2026-10-02). CostPosting above is a COST ledger — what a
# project cost; this is the accounting one — every entry balanced, posted
# entries permanent, statements in rufiyaa.

class LedgerAccount(models.Model):
    """One account in the chart of accounts. The chart ships with a standard
    set; the company's accounting consultant creates, renames, re-codes and
    re-groups accounts themselves."""

    # QuickBooks' own account types, in its order (owner 2026-10-02: "I
    # actually need QB style accounting"). The auditors keep their copy of
    # the books in QuickBooks, so the chart maps one-to-one onto theirs, and
    # the type alone places an account on the balance sheet or the P&L.
    class Type(models.TextChoices):
        BANK = "BANK", "Bank"
        AR = "AR", "Accounts receivable"
        OTHER_CURRENT_ASSET = "OTHER_CURRENT_ASSET", "Other current assets"
        FIXED_ASSET = "FIXED_ASSET", "Fixed assets"
        OTHER_ASSET = "OTHER_ASSET", "Other assets"
        AP = "AP", "Accounts payable"
        CREDIT_CARD = "CREDIT_CARD", "Credit card"
        OTHER_CURRENT_LIABILITY = ("OTHER_CURRENT_LIABILITY",
                                   "Other current liabilities")
        LONG_TERM_LIABILITY = "LONG_TERM_LIABILITY", "Long term liabilities"
        EQUITY = "EQUITY", "Equity"
        INCOME = "INCOME", "Income"
        COGS = "COGS", "Cost of goods sold"
        EXPENSE = "EXPENSE", "Expenses"
        OTHER_INCOME = "OTHER_INCOME", "Other income"
        OTHER_EXPENSE = "OTHER_EXPENSE", "Other expenses"

    DEBIT_NORMAL = ("BANK", "AR", "OTHER_CURRENT_ASSET", "FIXED_ASSET",
                    "OTHER_ASSET", "COGS", "EXPENSE", "OTHER_EXPENSE")
    BALANCE_SHEET = ("BANK", "AR", "OTHER_CURRENT_ASSET", "FIXED_ASSET",
                     "OTHER_ASSET", "AP", "CREDIT_CARD",
                     "OTHER_CURRENT_LIABILITY", "LONG_TERM_LIABILITY",
                     "EQUITY")

    code = models.CharField(max_length=12, unique=True)
    name = models.CharField(max_length=120)
    type = models.CharField(max_length=24, choices=Type.choices)
    # A sub-account, QuickBooks-style: always the same type as its parent.
    parent = models.ForeignKey("self", on_delete=models.PROTECT, null=True,
                               blank=True, related_name="children")
    # A heading in the chart: holds other accounts, takes no postings.
    is_group = models.BooleanField(default=False)
    # Set on an account held in another currency (a USD bank account): every
    # line on it must carry that currency's own amount beside the rufiyaa.
    currency = models.CharField(max_length=3, blank=True)
    # The role automatic postings look an account up by ("AP_TRADE",
    # "INPUT_GST"). A rule never names a code, so the consultant can rename
    # or re-code the account without breaking it. Blank on ordinary accounts.
    system_key = models.CharField(max_length=40, blank=True)
    bank_account = models.OneToOneField(
        CompanyBankAccount, on_delete=models.PROTECT, null=True, blank=True,
        related_name="ledger_account")
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(
                fields=["system_key"], condition=~models.Q(system_key=""),
                name="uniq_ledger_system_key"),
        ]

    def __str__(self):
        return f"{self.code} {self.name}"

    @property
    def debit_normal(self):
        return self.type in self.DEBIT_NORMAL


class JournalEntry(models.Model):
    """One balanced entry. A draft can be changed; a posted entry never is —
    it is corrected by a reversal, and both stay on the record."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        POSTED = "POSTED", "Posted"

    class Kind(models.TextChoices):
        MANUAL = "MANUAL", "Journal"
        OPENING = "OPENING", "Opening balances"
        REVERSAL = "REVERSAL", "Reversal"
        AUTO = "AUTO", "Posted from operations"
        TXN = "TXN", "Transaction"       # an expense, deposit, transfer…

    ref = models.CharField(max_length=20, blank=True, db_index=True)  # JV-0001 at posting
    date = models.DateField()
    kind = models.CharField(max_length=10, choices=Kind.choices,
                            default=Kind.MANUAL)
    status = models.CharField(max_length=8, choices=Status.choices,
                              default=Status.DRAFT)
    memo = models.TextField(blank=True)
    # What caused an automatic entry, so a number opens its document and the
    # same event is never posted twice.
    source_type = models.CharField(max_length=30, blank=True)
    source_id = models.PositiveIntegerField(null=True, blank=True)
    source_ref = models.CharField(max_length=40, blank=True)
    reversal_of = models.OneToOneField(
        "self", on_delete=models.PROTECT, null=True, blank=True,
        related_name="reversed_by")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    posted_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="+")
    posted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["status", "date"]),
                   models.Index(fields=["source_type", "source_id"])]
        constraints = [
            models.UniqueConstraint(
                fields=["ref"], condition=~models.Q(ref=""),
                name="uniq_journal_ref"),
        ]

    def __str__(self):
        return self.ref or f"draft #{self.pk}"


class JournalLine(models.Model):
    """One side of an entry, in rufiyaa. Exactly one of debit / credit is
    set. A line in another currency keeps its own amount and the rate."""

    entry = models.ForeignKey(JournalEntry, on_delete=models.CASCADE,
                              related_name="lines")
    line_no = models.PositiveIntegerField()
    account = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT,
                                related_name="lines")
    description = models.CharField(max_length=300, blank=True)
    debit = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    credit = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default="MVR")
    amount_fc = models.DecimalField(max_digits=16, decimal_places=2,
                                    null=True, blank=True)
    fx_rate = models.DecimalField(max_digits=14, decimal_places=6,
                                  null=True, blank=True)
    # Where it belongs, so project and site results come out of the same
    # books as the company's.
    site = models.ForeignKey(Site, on_delete=models.PROTECT, null=True,
                             blank=True, related_name="+")
    project = models.ForeignKey(Project, on_delete=models.PROTECT, null=True,
                                blank=True, related_name="+")
    cost_head = models.ForeignKey(CostHead, on_delete=models.PROTECT,
                                  null=True, blank=True, related_name="+")
    party = models.CharField(max_length=160, blank=True)  # customer / supplier / person
    # A line on a bank account: the statement it has been ticked off
    # against. Null = not yet seen on a statement (an outstanding cheque, a
    # deposit in transit).
    cleared_in = models.ForeignKey("BankReconciliation",
                                   on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name="lines")

    class Meta:
        ordering = ["entry_id", "line_no"]
        indexes = [models.Index(fields=["account", "entry"])]


def ledger_txn_path(instance, filename):
    import uuid
    ext = ("." + filename.rsplit(".", 1)[1].lower()[:6]) if "." in filename else ""
    return f"books/{instance.type.lower()}/{uuid.uuid4().hex[:14]}{ext}"


class LedgerTxn(models.Model):
    """A transaction entered on a form, QuickBooks-style — an expense, a
    deposit, a transfer — instead of as debits and credits. The form posts
    the journal for the user. The journal stays permanent: changing a
    transaction reverses its entry and posts a new one, voiding reverses it,
    so the history MIRA requires is kept without the bookkeeper seeing it."""

    class Type(models.TextChoices):
        EXPENSE = "EXPENSE", "Expense"
        DEPOSIT = "DEPOSIT", "Deposit"
        TRANSFER = "TRANSFER", "Transfer"
        # bought or sold on credit, and settling it later
        BILL = "BILL", "Bill"
        BILL_PAY = "BILL_PAY", "Bill payment"
        INVOICE = "INVOICE", "Sales invoice"
        RECEIPT = "RECEIPT", "Payment received"

    class Status(models.TextChoices):
        POSTED = "POSTED", "Posted"
        VOID = "VOID", "Void"

    # SALE, not INV: the tax invoice keeps its own INV-YYYY-NNNN number, which
    # is entered on the form as issued.
    PREFIX = {"EXPENSE": "EXP", "DEPOSIT": "DEP", "TRANSFER": "TRF",
              "BILL": "BILL", "BILL_PAY": "BPAY", "INVOICE": "SALE",
              "RECEIPT": "RCPT"}

    number = models.CharField(max_length=20, unique=True)
    type = models.CharField(max_length=10, choices=Type.choices)
    status = models.CharField(max_length=8, choices=Status.choices,
                              default=Status.POSTED)
    date = models.DateField()
    # paid from (expense) / deposited to (deposit) / transferred from
    account = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT,
                                related_name="txns")
    to_account = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT,
                                   null=True, blank=True, related_name="+")
    party = models.CharField(max_length=160, blank=True)   # payee / received from
    party_tin = models.CharField(max_length=40, blank=True)
    # A bill, an invoice and their payments belong to a supplier or customer
    # in the books, so what is owed can be told per party. (An expense or a
    # deposit just names who.)
    party_ref = models.ForeignKey("LedgerParty", on_delete=models.PROTECT,
                                  null=True, blank=True, related_name="txns")
    due_date = models.DateField(null=True, blank=True)
    # A bill or invoice still unpaid when the books opened. Its amount is
    # already inside the opening balances, so it posts no entry of its own —
    # it is here so the payment has something to be set against.
    is_opening = models.BooleanField(default=False)
    reference = models.CharField(max_length=80, blank=True)  # cheque / transfer / slip
    memo = models.TextField(blank=True)
    currency = models.CharField(max_length=3, default="MVR")
    fx_rate = models.DecimalField(max_digits=14, decimal_places=6, null=True,
                                  blank=True)
    amount = models.DecimalField(max_digits=16, decimal_places=2)   # total, in `currency`
    amount_mvr = models.DecimalField(max_digits=16, decimal_places=2)
    # a transfer between currencies: what arrived, in the other account's own
    amount_to = models.DecimalField(max_digits=16, decimal_places=2,
                                    null=True, blank=True)
    # The supplier's tax invoice — MIRA allows input tax only against a
    # valid one, and the input tax statement lists these particulars.
    tax_invoice_no = models.CharField(max_length=60, blank=True)
    tax_invoice_date = models.DateField(null=True, blank=True)
    tax_invoice_held = models.BooleanField(default=False)
    attachment = models.FileField(upload_to=ledger_txn_path, null=True,
                                  blank=True)
    journal = models.ForeignKey(JournalEntry, on_delete=models.PROTECT,
                                null=True, blank=True, related_name="+")
    void_reason = models.CharField(max_length=300, blank=True)
    # Keyed by hand on a date from which Planet posts this kind of thing
    # itself: whoever entered it confirmed it is not in Planet, so it is not
    # in the books twice (core/books.py planet_guard).
    outside_planet = models.BooleanField(default=False)
    # brought in from a spreadsheet, and which one
    import_batch = models.ForeignKey("LedgerImport", on_delete=models.SET_NULL,
                                     null=True, blank=True,
                                     related_name="txns")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["type", "date"]),
                   models.Index(fields=["account", "date"]),
                   models.Index(fields=["party_ref", "type"])]

    def __str__(self):
        return self.number


class LedgerParty(models.Model):
    """A supplier or a customer as the books know them — QuickBooks' vendor
    and customer lists. Kept apart from Purchasing's supplier database and
    Trading's customers because the books also deal with people neither
    knows (the landlord, the auditor, a client from before PLANET); linked
    to those records where they are the same party, so operations can post
    to the right one."""

    class Kind(models.TextChoices):
        SUPPLIER = "SUPPLIER", "Supplier"
        CUSTOMER = "CUSTOMER", "Customer"

    kind = models.CharField(max_length=8, choices=Kind.choices)
    name = models.CharField(max_length=160)
    tin = models.CharField(max_length=40, blank=True)
    address = models.TextField(blank=True)
    contact = models.CharField(max_length=200, blank=True)
    credit_days = models.PositiveIntegerField(null=True, blank=True)
    currency = models.CharField(max_length=3, blank=True)   # blank = rufiyaa
    supplier = models.ForeignKey(Supplier, on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="+")
    customer = models.ForeignKey(Customer, on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="+")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(
            fields=["kind", "name"], name="ledger_party_kind_name")]

    def __str__(self):
        return self.name


def supplier_invoice_path(instance, filename):
    import uuid
    ext = ("." + filename.rsplit(".", 1)[1].lower()[:6]) if "." in filename else ""
    return f"books/supplier-invoice/{uuid.uuid4().hex[:14]}{ext}"


class SupplierInvoice(models.Model):
    """A supplier's tax invoice for a purchase made through Planet, entered
    by accounts when the paper arrives (accounts 2026-11-29).

    Planet knows a purchase from its order: what was agreed, with whom, and
    what has been paid. The books want the supplier's own document — its
    number and date for the input tax statement, and its figures, which are
    what the purchase really cost when the price moved or a discount was
    given after the order. One invoice belongs to one vendor row of a PR
    (one order); an order delivered in parts has several.

    Never edited: a wrong one is voided and entered again, so the entry it
    posted is reversed, not rewritten."""

    document = models.ForeignKey(Document, on_delete=models.PROTECT,
                                 related_name="supplier_invoices")   # the PR
    document_line = models.ForeignKey(DocumentLine, on_delete=models.PROTECT,
                                      related_name="supplier_invoices")
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, null=True,
                                 blank=True, related_name="invoices")
    # the supplier as the order names it — the party in the books
    vendor = models.CharField(max_length=160)
    invoice_no = models.CharField(max_length=60)
    invoice_date = models.DateField()
    currency = models.CharField(max_length=3, default="MVR")
    net = models.DecimalField(max_digits=14, decimal_places=2)      # before GST
    gst = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=14, decimal_places=2)
    # MIRA allows input tax only against a valid tax invoice. Without one the
    # GST is part of what the goods cost.
    tax_invoice_held = models.BooleanField(default=True)
    # The last invoice of its order: whatever the order said beyond what has
    # been invoiced will not be billed (a price difference or a discount).
    # False while more deliveries, and more invoices, are still to come.
    final = models.BooleanField(default=True)
    note = models.CharField(max_length=300, blank=True)
    attachment = models.FileField(upload_to=supplier_invoice_path, null=True,
                                  blank=True)
    entered_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    is_void = models.BooleanField(default=False)
    void_reason = models.CharField(max_length=300, blank=True)
    voided_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                  blank=True, related_name="+")
    voided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-invoice_date", "-id"]
        indexes = [models.Index(fields=["document_line", "is_void"]),
                   models.Index(fields=["invoice_date"])]

    def __str__(self):
        return f"{self.invoice_no} ({self.vendor})"


class LedgerTxnApply(models.Model):
    """How much of a payment settles which bill or invoice. `amount` is in
    the bill's own currency; `amount_mvr` is what that part of the bill
    stands at in the books, so the payable or receivable clears exactly and
    any difference from the money actually paid is an exchange difference."""

    payment = models.ForeignKey(LedgerTxn, on_delete=models.CASCADE,
                                related_name="applies")
    doc = models.ForeignKey(LedgerTxn, on_delete=models.PROTECT,
                            related_name="applied")
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    amount_mvr = models.DecimalField(max_digits=16, decimal_places=2)

    class Meta:
        ordering = ["payment_id", "id"]


class LedgerTxnLine(models.Model):
    """What the money was for (an expense) or from (a deposit): the account,
    the amount before GST, and how GST applies to it."""

    class Gst(models.TextChoices):
        NONE = "NONE", "No GST"
        STANDARD = "STANDARD", "Standard rated"
        ZERO = "ZERO", "Zero rated"
        EXEMPT = "EXEMPT", "Exempt"
        OUT_OF_SCOPE = "OUT_OF_SCOPE", "Out of scope"

    txn = models.ForeignKey(LedgerTxn, on_delete=models.CASCADE,
                            related_name="lines")
    line_no = models.PositiveIntegerField()
    account = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT,
                                related_name="+")
    description = models.CharField(max_length=300, blank=True)
    amount = models.DecimalField(max_digits=16, decimal_places=2)   # before GST
    gst_treatment = models.CharField(max_length=14, choices=Gst.choices,
                                     default=Gst.NONE)
    gst_rate = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    gst_amount = models.DecimalField(max_digits=16, decimal_places=2,
                                     default=0)
    site = models.ForeignKey(Site, on_delete=models.PROTECT, null=True,
                             blank=True, related_name="+")
    project = models.ForeignKey(Project, on_delete=models.PROTECT, null=True,
                                blank=True, related_name="+")

    class Meta:
        ordering = ["txn_id", "line_no"]


def bank_statement_path(instance, filename):
    import uuid
    ext = ("." + filename.rsplit(".", 1)[1].lower()[:6]) if "." in filename else ""
    return f"books/statements/{uuid.uuid4().hex[:14]}{ext}"


class BankReconciliation(models.Model):
    """A bank or cash account agreed to its statement at a date —
    QuickBooks' Reconcile. The lines ticked off are the ones the bank also
    shows; what is left unticked is outstanding. Finished only when the
    balance the ticks come to equals the statement's. Amounts are in the
    account's own currency."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "In progress"
        DONE = "DONE", "Reconciled"

    account = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT,
                                related_name="reconciliations")
    statement_date = models.DateField()
    statement_balance = models.DecimalField(max_digits=16, decimal_places=2)
    # where the last reconciled statement ended (nil for the first)
    opening_balance = models.DecimalField(max_digits=16, decimal_places=2,
                                          default=0)
    status = models.CharField(max_length=6, choices=Status.choices,
                              default=Status.DRAFT)
    statement_file = models.FileField(upload_to=bank_statement_path,
                                      null=True, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    finished_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-statement_date", "-id"]


class BankStatementLine(models.Model):
    """A line of the bank's own statement, read from the file the bank
    gives. `amount` is signed as the account sees it: money in is positive.
    `matched` is the line in the books it was paired with."""

    reconciliation = models.ForeignKey(BankReconciliation,
                                       on_delete=models.CASCADE,
                                       related_name="statement_lines")
    line_no = models.PositiveIntegerField()
    date = models.DateField()
    description = models.CharField(max_length=300, blank=True)
    reference = models.CharField(max_length=80, blank=True)
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    balance = models.DecimalField(max_digits=16, decimal_places=2, null=True,
                                  blank=True)
    matched = models.ForeignKey(JournalLine, on_delete=models.SET_NULL,
                                null=True, blank=True, related_name="+")

    class Meta:
        ordering = ["reconciliation_id", "line_no"]


def ledger_import_path(instance, filename):
    import uuid
    ext = ("." + filename.rsplit(".", 1)[1].lower()[:6]) if "." in filename else ""
    return f"books/imports/{uuid.uuid4().hex[:14]}{ext}"


class LedgerImport(models.Model):
    """A spreadsheet of transactions brought into the books in one go — how
    the months before PLANET held the operations are caught up. The file is
    kept; the same file is not taken twice; the whole batch can be undone
    (each of its transactions voided) while none has been built on."""

    file = models.FileField(upload_to=ledger_import_path)
    filename = models.CharField(max_length=200)
    sha256 = models.CharField(max_length=64, db_index=True)
    count = models.PositiveIntegerField(default=0)
    total_mvr = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    undone = models.BooleanField(default=False)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


def external_audit_path(instance, filename):
    import uuid
    ext = ("." + filename.rsplit(".", 1)[1].lower()[:6]) if "." in filename else ""
    return f"audits/{uuid.uuid4().hex[:14]}{ext}"


class ExternalAudit(models.Model):
    """One audit of the company by an outside auditor — the yearly audit of
    the financial statements, a tax audit, anything else of the kind. A
    register and a place for its papers; the fee is paid like any other
    payment, on a payment requisition (owner 2026-10-04)."""

    class Kind(models.TextChoices):
        FINANCIAL = "FINANCIAL", "Financial statements audit"
        TAX = "TAX", "Tax audit"
        OTHER = "OTHER", "Other audit"

    class Status(models.TextChoices):
        PLANNED = "PLANNED", "Planned"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        DRAFT = "DRAFT", "Draft received"
        COMPLETED = "COMPLETED", "Report issued"
        CANCELLED = "CANCELLED", "Cancelled"

    class Opinion(models.TextChoices):
        UNMODIFIED = "UNMODIFIED", "Unmodified (clean)"
        QUALIFIED = "QUALIFIED", "Qualified"
        ADVERSE = "ADVERSE", "Adverse"
        DISCLAIMER = "DISCLAIMER", "Disclaimer of opinion"

    ref = models.CharField(max_length=20, unique=True)
    kind = models.CharField(max_length=12, choices=Kind.choices,
                            default=Kind.FINANCIAL)
    title = models.CharField(max_length=200)
    period_start = models.DateField()
    period_end = models.DateField()
    auditor = models.CharField(max_length=160)
    partner = models.CharField(max_length=160, blank=True)
    auditor_contact = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.PLANNED)
    started_on = models.DateField(null=True, blank=True)
    report_date = models.DateField(null=True, blank=True)
    opinion = models.CharField(max_length=12, choices=Opinion.choices,
                               blank=True)
    # for the record only: the fee is paid on a payment requisition
    fee_currency = models.CharField(max_length=3, default="MVR")
    fee_amount = models.DecimalField(max_digits=14, decimal_places=2,
                                     null=True, blank=True)
    payment_ref = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-period_end", "-id"]


class ExternalAuditFile(models.Model):
    """A paper of an audit: the engagement letter, the signed report."""

    class Kind(models.TextChoices):
        ENGAGEMENT = "ENGAGEMENT", "Engagement letter"
        DRAFT = "DRAFT", "Draft report"
        REPORT = "REPORT", "Audit report (final)"
        MANAGEMENT = "MANAGEMENT", "Management letter"
        REPRESENTATION = "REPRESENTATION", "Representation letter"
        INVOICE = "INVOICE", "Auditor's invoice"
        OTHER = "OTHER", "Other"

    audit = models.ForeignKey(ExternalAudit, on_delete=models.CASCADE,
                              related_name="files")
    kind = models.CharField(max_length=16, choices=Kind.choices,
                            default=Kind.OTHER)
    label = models.CharField(max_length=160, blank=True)
    file = models.FileField(upload_to=external_audit_path)
    original_name = models.CharField(max_length=200, blank=True)
    uploaded_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]


def unit_handover_path(instance, filename):
    import uuid
    ext = ("." + filename.rsplit(".", 1)[1].lower()[:6]) if "." in filename else ""
    return f"handover/units/{uuid.uuid4().hex[:14]}{ext}"


class UnitHandover(models.Model):
    """One unit handed to the client on its own — a villa, a pool — as it is
    finished, ahead of the rest of the project (owner 2026-10-05).

    Offered for inspection, inspected jointly with the client, handed over on
    a signed certificate. The unit's defects-liability period runs from ITS
    handover date, not the project's. Retention and claims are untouched.
    """

    class Status(models.TextChoices):
        OFFERED = "OFFERED", "Offered for inspection"
        INSPECTED = "INSPECTED", "Inspected"
        HANDED_OVER = "HANDED_OVER", "Handed over"

    unit = models.OneToOneField(ProjectUnit, on_delete=models.CASCADE,
                                related_name="handover")
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.OFFERED)
    certificate_no = models.CharField(max_length=30, blank=True)
    offered_on = models.DateField()
    offered_by = models.ForeignKey(User, on_delete=models.PROTECT,
                                   related_name="+")
    percent_at_offer = models.DecimalField(max_digits=5, decimal_places=2,
                                           default=0)
    proposed_inspection = models.DateField(null=True, blank=True)
    inspected_on = models.DateField(null=True, blank=True)
    client_attendees = models.TextField(blank=True)
    our_attendees = models.TextField(blank=True)
    inspection_notes = models.TextField(blank=True)
    handed_over_on = models.DateField(null=True, blank=True)
    # the client has no login: who signed for them, in whose words
    client_signatory = models.CharField(max_length=120, blank=True)
    client_position = models.CharField(max_length=120, blank=True)
    signed_copy = models.FileField(upload_to=unit_handover_path, null=True,
                                   blank=True)
    recorded_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def defects_liability_ends(self):
        months = self.unit.project.defects_liability_months
        d = self.handed_over_on
        if not (d and months):
            return None
        import calendar
        from datetime import date as _date
        y, m = divmod(d.month - 1 + months, 12)
        y, m = d.year + y, m + 1
        return _date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


class Comment(models.Model):
    """A line of the discussion that lives on a document — a PYR, an MR, a
    DPR, a claim, a payroll run (owner 2026-10-07).

    A NOTE is for the record. A FOLLOWUP is addressed to people and sits on
    their My Tasks until someone answers it in the thread or the person
    asked marks it answered. A thread never blocks the workflow.

    `thread` is "doc:<id>", "claim:<id>" or "payroll:<id>"; `document` is
    set for the document threads so a document's conversation can be found
    from it directly."""

    class Kind(models.TextChoices):
        NOTE = "NOTE", "Note"
        FOLLOWUP = "FOLLOWUP", "Follow-up"

    thread = models.CharField(max_length=40, db_index=True)
    document = models.ForeignKey(Document, on_delete=models.CASCADE,
                                 null=True, blank=True,
                                 related_name="comments")
    kind = models.CharField(max_length=10, choices=Kind.choices,
                            default=Kind.NOTE)
    body = models.TextField()
    author = models.ForeignKey(User, on_delete=models.PROTECT,
                               related_name="comments")
    reply_to = models.ForeignKey("self", on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="replies")
    status_at = models.CharField(max_length=30, blank=True)   # the document's
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]


class CommentRecipient(models.Model):
    """Who a follow-up was put to, and whether it has been answered."""
    comment = models.ForeignKey(Comment, on_delete=models.CASCADE,
                                related_name="recipients")
    user = models.ForeignKey(User, on_delete=models.CASCADE,
                             related_name="followups")
    answered_at = models.DateTimeField(null=True, blank=True)
    answered_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                    blank=True, related_name="+")
    answer = models.ForeignKey(Comment, on_delete=models.SET_NULL, null=True,
                               blank=True, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["comment", "user"],
                                    name="uniq_comment_recipient"),
        ]


# ---- Worker health log (SOP-HR-04, owner 2026-10-10) -------------------------
#
# Sites are on islands with limited or no medical facilities, so delay can cost
# a life. Every complaint is a case; every action on it is a dated step; the
# ladder (first aid → doctor → Malé → evacuation) is spelt out on the case so
# the Health Focal Point knows what is due. Repeat complaints and clusters of
# the same complaint are computed, not noticed.

def health_file_path(instance, filename):
    import uuid
    return f"health/{instance.case_id}/{uuid.uuid4().hex[:8]}-{filename}"


class SiteMedicalPlan(models.Model):
    """What a site has agreed BEFORE anyone falls ill (SOP-HR-04 §A): who
    holds the sickness hotline, where the nearest doctor is and how long the
    boat takes, which Malé hospital, how a night boat is arranged."""
    site = models.OneToOneField(Site, on_delete=models.CASCADE,
                                related_name="medical_plan")
    focal_point = models.ForeignKey(User, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name="+")
    focal_point_backup = models.CharField(max_length=120, blank=True)
    hotline = models.CharField(max_length=40, blank=True)
    hse_lead = models.CharField(max_length=120, blank=True)
    first_aiders = models.TextField(blank=True)
    nearest_health_centre = models.TextField(blank=True)
    travel_time = models.CharField(max_length=80, blank=True)
    resort_clinic = models.TextField(blank=True)
    male_hospitals = models.TextField(blank=True)
    boat_arrangement = models.TextField(blank=True)
    sick_bay = models.TextField(blank=True)
    emergency_contacts = models.TextField(blank=True)
    # The site safety box the safety induction prints (SP-HSE-F01, owner
    # 2026-10-26): kept beside the medical plan so the resort clinic and the
    # hotline are not entered twice.
    safety_officer = models.CharField(max_length=160, blank=True)
    site_engineer_contact = models.CharField(max_length=160, blank=True)
    admin_officer = models.CharField(max_length=160, blank=True)
    assembly_point = models.TextField(blank=True)
    resort_rules = models.TextField(blank=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)


class HealthCase(models.Model):
    class Complaint(models.TextChoices):
        UNKNOWN = "UNKNOWN", "Not yet recorded"
        FEVER = "FEVER", "Fever / flu-like"
        DENGUE = "DENGUE", "Suspected dengue"
        RESPIRATORY = "RESPIRATORY", "Cough / respiratory"
        STOMACH = "STOMACH", "Diarrhoea / vomiting / stomach"
        SKIN = "SKIN", "Skin / rash"
        HEAT = "HEAT", "Heat illness"
        INJURY = "INJURY", "Injury"
        PAIN = "PAIN", "Pain (back, joint, tooth, head)"
        OTHER = "OTHER", "Other"

    class Source(models.TextChoices):
        REPORT = "REPORT", "Reported on site"
        ATTENDANCE = "ATTENDANCE", "Marked sick on attendance"
        INCIDENT = "INCIDENT", "From an HSE incident"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        CLOSED = "CLOSED", "Closed"

    ref = models.CharField(max_length=24, unique=True, blank=True)
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT,
                                 related_name="health_cases")
    site = models.ForeignKey(Site, on_delete=models.PROTECT,
                             related_name="health_cases")
    reported_on = models.DateField()
    reported_by = models.ForeignKey(User, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name="+")
    complaint = models.CharField(max_length=12, choices=Complaint.choices,
                                 default=Complaint.UNKNOWN)
    symptoms = models.TextField(blank=True)
    started_on = models.DateField(null=True, blank=True)
    temperature = models.DecimalField(max_digits=4, decimal_places=1,
                                      null=True, blank=True)
    red_flag = models.BooleanField(default=False)
    source = models.CharField(max_length=10, choices=Source.choices,
                              default=Source.REPORT)
    incident = models.ForeignKey("SafetyIncident", on_delete=models.SET_NULL,
                                 null=True, blank=True,
                                 related_name="health_cases")
    status = models.CharField(max_length=6, choices=Status.choices,
                              default=Status.OPEN)
    # the doctor's clearance to work; set by the CLEARED step
    fit_on = models.DateField(null=True, blank=True)
    light_duties = models.BooleanField(default=False)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                  blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-reported_on", "-id"]
        indexes = [models.Index(fields=["site", "reported_on"]),
                   models.Index(fields=["employee", "reported_on"])]

    def __str__(self):
        return self.ref


class HealthEvent(models.Model):
    """One step on a case — the referral ladder of SOP-HR-04 §C–F."""
    class Kind(models.TextChoices):
        FIRST_AID = "FIRST_AID", "First aid / OTC medicine on site"
        RESTED = "RESTED", "Rested in camp / sick bay"
        RECHECK = "RECHECK", "Checked again (evening / next morning)"
        DOCTOR = "DOCTOR", "Seen resort doctor / nearest health centre"
        MALE = "MALE", "Referred to Malé"
        EVACUATED = "EVACUATED", "Emergency evacuation"
        ADMITTED = "ADMITTED", "Admitted"
        REPORT = "REPORT", "Doctor's report / prescription / certificate"
        CLEARED = "CLEARED", "Cleared by doctor to return"
        FOLLOW_UP = "FOLLOW_UP", "Follow-up check after return"
        NOTE = "NOTE", "Note"

    # steps that mean the man has been attended to, not merely logged
    ATTENDED = {"FIRST_AID", "RESTED", "DOCTOR", "MALE", "EVACUATED",
                "ADMITTED"}
    REFERRALS = {"DOCTOR", "MALE", "EVACUATED"}

    case = models.ForeignKey(HealthCase, on_delete=models.CASCADE,
                             related_name="events")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    at = models.DateTimeField()
    detail = models.TextField(blank=True)
    facility = models.CharField(max_length=160, blank=True)
    escort = models.CharField(max_length=120, blank=True)
    by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                           blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["at", "id"]


class HealthFile(models.Model):
    """A doctor's report, prescription or medical certificate on a case."""
    case = models.ForeignKey(HealthCase, on_delete=models.CASCADE,
                             related_name="files")
    file = models.FileField(upload_to=health_file_path)
    file_name = models.CharField(max_length=200)
    label = models.CharField(max_length=120, blank=True)
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class HealthAlert(models.Model):
    """A cluster of the same complaint at a site: raised once per window so
    the PM, HR and the Director are told of an outbreak, not nagged daily."""
    site = models.ForeignKey(Site, on_delete=models.CASCADE,
                             related_name="health_alerts")
    complaint = models.CharField(max_length=12)
    window_start = models.DateField()
    window_end = models.DateField()
    count = models.IntegerField()
    raised_at = models.DateTimeField(auto_now_add=True)
    closed_on = models.DateField(null=True, blank=True)


def timelapse_path(instance, filename):
    import uuid
    code = instance.site.code if instance.site_id else "site"
    return f"timelapse/{code}/{uuid.uuid4().hex[:8]}-{filename}"


class TimelapseCamera(models.Model):
    """A time-lapse camera on the register, like the live cameras: the site,
    the project it watches and where it is mounted (owner 2026-10-13: "need
    to be managed like live"). Uploads pick it from a list, so a week can
    never land on a mistyped camera."""
    site = models.ForeignKey(Site, on_delete=models.CASCADE,
                             related_name="timelapse_cameras")
    project = models.ForeignKey("Project", on_delete=models.SET_NULL,
                                null=True, blank=True, related_name="+")
    name = models.CharField(max_length=80)
    location = models.CharField(max_length=200, blank=True)
    # The OneDrive folder the site copies this camera's card files into;
    # Planet imports new files from it every ten minutes (owner 2026-11-07:
    # uploads from the islands kept failing). Blank: upload page only.
    drive_folder = models.CharField(max_length=300, blank=True)
    # retired: off the upload list, its video kept
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["site__code", "name"]
        constraints = [models.UniqueConstraint(
            fields=["site", "name"], name="uniq_timelapse_camera_name")]


class SiteTimelapse(models.Model):
    """One week's video from a site camera (owner 2026-10-13).

    The Brinno construction cameras have no network: they record to an SD
    card and make the time-lapse themselves. Someone on site uploads each
    week's video here; a background job converts it to a standard MP4 and
    joins it onto that camera's one continuous reel (TimelapseReel). The
    weekly pieces are the inputs, not what people watch."""
    class Status(models.TextChoices):
        PENDING = "PENDING", "Waiting to be joined"
        JOINED = "JOINED", "Joined"
        FAILED = "FAILED", "Could not be read"

    site = models.ForeignKey(Site, on_delete=models.CASCADE,
                             related_name="timelapses")
    camera = models.ForeignKey(TimelapseCamera, on_delete=models.PROTECT,
                               related_name="uploads")
    week_from = models.DateField()
    week_to = models.DateField()
    file = models.FileField(upload_to=timelapse_path)
    file_name = models.CharField(max_length=200, blank=True)
    size_bytes = models.BigIntegerField(null=True, blank=True)
    duration_s = models.DecimalField(max_digits=9, decimal_places=2,
                                     null=True, blank=True)
    status = models.CharField(max_length=8, choices=Status.choices,
                              default=Status.PENDING)
    # converted to the reel's standard MP4 (the original is then dropped)
    normalized = models.BooleanField(default=False)
    error = models.CharField(max_length=300, blank=True)
    note = models.CharField(max_length=300, blank=True)
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    # What the file off the card looked like before conversion, so the same
    # clip is refused however it was renamed (owner 2026-11-02). Blank on
    # uploads from before this existed.
    source_fingerprint = models.CharField(max_length=64, blank=True,
                                          default="", db_index=True)

    class Meta:
        ordering = ["-week_from", "-id"]


class TimelapseDriveItem(models.Model):
    """One file Planet has seen in a camera's OneDrive folder, and what it
    did with it. Kept so a file is never imported twice, so a repeat copy is
    named rather than silently skipped, and so a file whose upload Planet
    deleted is not quietly brought back (owner 2026-11-07)."""

    class Status(models.TextChoices):
        SEEN = "SEEN", "Seen, waiting to settle"
        NEEDS_DATES = "NEEDS_DATES", "Waiting for its dates"
        IMPORTED = "IMPORTED", "Imported"
        DUPLICATE = "DUPLICATE", "Repeat of a file already in"
        IGNORED = "IGNORED", "Deleted in Planet, left alone"
        FAILED = "FAILED", "Could not import"

    camera = models.ForeignKey(TimelapseCamera, on_delete=models.CASCADE,
                               related_name="drive_items")
    name = models.CharField(max_length=200)
    size_bytes = models.BigIntegerField(default=0)
    modified_at = models.DateTimeField(null=True, blank=True)
    content_hash = models.CharField(max_length=80, blank=True, db_index=True)
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.SEEN)
    clip = models.ForeignKey(SiteTimelapse, on_delete=models.SET_NULL,
                             null=True, blank=True, related_name="drive_items")
    note = models.CharField(max_length=300, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    # the days the file covers, when the file itself does not say: read
    # from a name like 18_10.MP4, or typed in by the site
    week_from = models.DateField(null=True, blank=True)
    week_to = models.DateField(null=True, blank=True)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    seen_at = models.DateTimeField(auto_now=True)
    done_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-first_seen_at"]
        constraints = [models.UniqueConstraint(fields=["camera", "name"],
                                               name="uniq_drive_item")]


class TimelapseReel(models.Model):
    """A camera's whole time-lapse so far, every week joined in date order
    — the one video the team and the client watch."""
    site = models.ForeignKey(Site, on_delete=models.CASCADE,
                             related_name="timelapse_reels")
    camera = models.OneToOneField(TimelapseCamera, on_delete=models.CASCADE,
                                  related_name="reel")
    file = models.FileField(upload_to=timelapse_path, null=True, blank=True)
    covers_from = models.DateField(null=True, blank=True)
    covers_to = models.DateField(null=True, blank=True)
    weeks = models.IntegerField(default=0)
    duration_s = models.DecimalField(max_digits=9, decimal_places=2,
                                     null=True, blank=True)
    size_bytes = models.BigIntegerField(null=True, blank=True)
    built_at = models.DateTimeField(null=True, blank=True)
    needs_build = models.BooleanField(default=True)
    client_visible = models.BooleanField(default=False)
    # An unguessable public link to this one video, for a client whose portal
    # is not live yet. Blank = not shared (owner 2026-11-01).
    share_token = models.CharField(max_length=64, blank=True, default="",
                                   db_index=True)

    class Meta:
        ordering = ["site__code", "camera__name"]


class ReportAnalysis(models.Model):
    """One question put to Claude about a management report, with its answer
    (owner 2026-11-09). See core/report_ask.py. `thread` points at the first
    question of a follow-up chain; `messages` is the model transcript the
    next follow-up continues from."""
    user = models.ForeignKey(User, on_delete=models.PROTECT,
                             related_name="report_analyses")
    thread = models.ForeignKey("self", on_delete=models.SET_NULL, null=True,
                               blank=True, related_name="followers")
    report_key = models.CharField(max_length=30)
    scope = models.CharField(max_length=20)       # site code or "all"
    start = models.DateField()
    end = models.DateField()
    question = models.TextField()
    status = models.CharField(max_length=8, default="RUNNING")  # /DONE/FAILED
    model = models.CharField(max_length=60, blank=True)
    messages = models.JSONField(default=list, blank=True)
    steps = models.JSONField(default=list, blank=True)
    answer = models.JSONField(null=True, blank=True)
    error = models.TextField(blank=True)
    input_tokens = models.IntegerField(default=0)
    output_tokens = models.IntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=10, decimal_places=4,
                                   null=True, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]


# ===== Work checklists (QA/QC, owner 2026-12-02) =====


def work_checklist_sheet_path(instance, filename):
    """Unique per upload — S3 file_overwrite would otherwise let one signed
    sheet replace another of the same name."""
    import uuid
    return (f"quality/checklists/{instance.document.ref}/"
            f"{uuid.uuid4().hex[:12]}.pdf")


class WorkChecklistTemplate(models.Model):
    """One specialised work in the checklist library — pool tiling, roof
    waterproofing — and the checks its foreman follows.

    `stages` is the whole procedure: [{"name": "Before starting", "checks":
    [{"text": ..., "criterion": ..., "hold": bool}]}]. It is copied onto
    every checklist generated from it, so editing the library never alters a
    sheet already printed; `revision` goes up with each change to the checks
    and prints on the sheet."""

    key = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=160)
    scope = models.TextField(blank=True)
    references = models.TextField(blank=True)     # the standards it follows
    stages = models.JSONField(default=list)
    revision = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)
    updated_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                   blank=True, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "name"]

    def __str__(self):
        return f"{self.name} (rev {self.revision})"


class WorkChecklist(models.Model):
    """A checklist generated for one job — this work, at this place, under
    this foreman. Printed, marked and signed by hand, and the signed sheet
    uploaded: the upload carries the result, and names any check that
    failed so a non-conformance can be raised from it."""

    class Result(models.TextChoices):
        PASS = "PASS", "Passed"
        REMARKS = "REMARKS", "Passed with remarks"
        FAIL = "FAIL", "Failed"

    document = models.OneToOneField(Document, on_delete=models.CASCADE,
                                    related_name="work_checklist")
    template = models.ForeignKey(WorkChecklistTemplate,
                                 on_delete=models.PROTECT,
                                 related_name="checklists")
    # the library entry as it stood when this sheet was generated
    template_revision = models.PositiveIntegerField(default=1)
    work_name = models.CharField(max_length=160)
    scope = models.TextField(blank=True)
    references = models.TextField(blank=True)
    stages = models.JSONField(default=list)
    location = models.TextField()                 # villa 12, main pool
    foreman_name = models.CharField(max_length=120)
    notes = models.TextField(blank=True)
    printed_at = models.DateTimeField(null=True, blank=True)

    signed_copy = models.FileField(upload_to=work_checklist_sheet_path,
                                   null=True, blank=True)
    signed_on = models.DateField(null=True, blank=True)   # the sheet's date
    result = models.CharField(max_length=8, choices=Result.choices,
                              blank=True)
    # [{"no": 12, "note": "..."}] — the check's number on the sheet
    failed_checks = models.JSONField(default=list, blank=True)
    remarks = models.TextField(blank=True)
    uploaded_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    uploaded_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+")
    verified_at = models.DateTimeField(null=True, blank=True)
    # why the verifier sent the last upload back
    return_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-document__doc_date", "-id"]

    def __str__(self):
        return f"{self.document.ref} — {self.work_name}"
