import { useEffect, useRef, useState } from "react";
import { getBrand, nameParts, onBrand } from "./brand.js";
import { api, resetSessionNotice, SESSION_EXPIRED } from "./api.js";
import { decodeView, encodeView } from "./urlState.js";
import BusyBar from "./BusyBar.jsx";
import NewReleaseBanner, { ReleaseNotes } from "./NewReleaseBanner.jsx";
import DPRForm from "./DPRForm.jsx";
import DPRView from "./DPRView.jsx";
import HODashboard from "./HODashboard.jsx";
import ItemsPage from "./ItemsPage.jsx";
import ItemCategoriesPage from "./ItemCategoriesPage.jsx";
import LiveFeedsPage from "./LiveFeedsPage.jsx";
import SubmittalsPage from "./SubmittalsPage.jsx";
import SiteProjects from "./SiteProjects.jsx";
import MyProfilePage from "./MyProfilePage.jsx";
import { StaffRequestQueue } from "./StaffRequests.jsx";
import WorkerCategoriesPage from "./WorkerCategoriesPage.jsx";
import OvertimeRatesPage from "./OvertimeRatesPage.jsx";
import SuppliersPage from "./SuppliersPage.jsx";
import ClearancePage from "./ClearancePage.jsx";
import ShipmentsPage from "./ShipmentsPage.jsx";
import { IrnRegister, SinRegister } from "./StoreRegisters.jsx";
import ImportOrders, { IprView, IprForm, IrnView, ShipmentView, StoreLots,
  ImportPaymentsDue, ImportTracker } from "./ImportOrders.jsx";
import HsePage from "./HsePage.jsx";
import HealthPage from "./HealthPage.jsx";
import QualityPage from "./QualityPage.jsx";
import ContractPage from "./ContractPage.jsx";
import TestingTab from "./TestingTab.jsx";
import NotificationBell from "./NotificationBell.jsx";
import { VesselsPage } from "./Vessels.jsx";
import ClientUsersPage from "./ClientUsersPage.jsx";
import EmployeesPage from "./EmployeesPage.jsx";
import HeadOfficePage from "./HeadOfficePage.jsx";
import AttendanceDevicesPage from "./AttendanceDevicesPage.jsx";
import LeavePage from "./LeavePage.jsx";
import OnboardingPage from "./OnboardingPage.jsx";
import BvRegisterPage from "./BvRegisterPage.jsx";
import AppointmentSignoff from "./AppointmentSignoff.jsx";
import ProcurementSchedulePage from "./ProcurementSchedulePage.jsx";
import UsersPage from "./UsersPage.jsx";
import PayrollRunPage from "./PayrollRunPage.jsx";
import ProgrammePage from "./ProgrammePage.jsx";
import SitesManagePage from "./SitesManagePage.jsx";
import AttendancePage from "./AttendancePage.jsx";
import WorkforcePage from "./WorkforcePage.jsx";
import SubcontractorsPanel from "./SubcontractorsPanel.jsx";
import UnitTrackerPage from "./UnitTrackerPage.jsx";
import DMAPage from "./DMAPage.jsx";
import ManpowerPage from "./ManpowerPage.jsx";
import ManpowerBoard from "./ManpowerBoard.jsx";
import ProjectPage from "./ProjectPage.jsx";
import PaymentRequestForm from "./PaymentRequestForm.jsx";
import PaymentRequestView from "./PaymentRequestView.jsx";
import PaymentRegisterPage from "./PaymentRegisterPage.jsx";
import MyPaymentRequests from "./MyPaymentRequests.jsx";
import MeetingsPage from "./MeetingsPage.jsx";
import CostControlPage from "./CostControlPage.jsx";
import FinanceDashboard from "./FinanceDashboard.jsx";
import CostHeadsPage from "./CostHeadsPage.jsx";
import FleetPage from "./FleetPage.jsx";
import ErrorBoundary from "./ErrorBoundary.jsx";
import CommercialPage from "./CommercialPage.jsx";
import TendersPage from "./TendersPage.jsx";
import ReceivablesPage from "./ReceivablesPage.jsx";
import PmrRegister from "./PmrRegister.jsx";
import PaymentVouchersPage from "./PaymentVouchersPage.jsx";
import PayablesPage from "./PayablesPage.jsx";
import HoCleanupPage from "./HoCleanupPage.jsx";
import PettyCashPage from "./PettyCashPage.jsx";
import StaffCostPage from "./StaffCostPage.jsx";
import FinesPanel, { OffencesPanel } from "./FinesPanel.jsx";
import WarningsPanel from "./WarningsPanel.jsx";
import StockPage from "./StockPage.jsx";
import TransfersPanel from "./TransfersPanel.jsx";
import ToolsPage from "./ToolsPage.jsx";
import PmsPage from "./PmsPage.jsx";
import CompanyPage from "./CompanyPage.jsx";
import ActivityPage from "./ActivityPage.jsx";
import ProfilePage from "./ProfilePage.jsx";
import ApprovalsPage from "./ApprovalsPage.jsx";
import Discussion from "./Discussion.jsx";
import DiscussionBadge from "./DiscussionBadge.jsx";
import HRDashboard from "./HRDashboard.jsx";
import PortfolioPage from "./PortfolioPage.jsx";
import ReportsPage from "./ReportsPage.jsx";

// Grouped menu (owner, 2026-07-08): five top-level groups, trimmed by
// role; approver roles land on the Approvals queue.
const APPROVERS = ["PM", "HO_PURCHASING", "DIRECTOR", "SIGNATORY",
                   "FINANCE", "ADMIN"];
// Company Profile is office-only marketing; MARKETING is a minimal role that
// sees ONLY this section.
const PROFILE_ROLES = ["ADMIN", "DIRECTOR", "SIGNATORY", "MARKETING", "PA"];
// Feature switches from the brand layer: a sister instance turns modules
// off on its Company page (MARINE_BUILD_BRIEF.md §2).
function featureOn(key) {
  const f = getBrand()?.features;
  return !f || f[key] !== false;
}
// Who could reach the overseas import chain before Procurement absorbed the
// Planning tab. Spelled out so widening the GROUP never widens these pages.
const IMPORT_CHAIN = ["HO_PURCHASING", "DIRECTOR", "FINANCE", "ADMIN", "QS",
                      "PA", "SIGNATORY"];
// The authorised signatory signs every rufiyaa out of the company, so they
// READ every module — HR, payroll, procurement, finance, onboarding — and were
// being stopped at half of them (owner 2026-08-16). Read only: each page still
// gates its own buttons, and the backend gates the writes. Deliberately NOT
// widened: Users / Settings / Login & Audit and the master-data editors
// (item + worker categories, OT rates), which are Admin's configuration.
// The commercial side: those who value, claim and price, and those who
// sign what comes of it. The accountant is a Finance user with that access
// added; a PM reads their own sites (the server draws that line).
const COMMERCIAL = ["QS", "DIRECTOR", "ADMIN", "SIGNATORY", "PM",
                    "ACCOUNTANT"];
const COMMERCIAL_MONEY = ["QS", "DIRECTOR", "ADMIN", "SIGNATORY",
                          "ACCOUNTANT"];
// who the server lets read Receivables (views_receivables.RECEIVABLE_ROLES)
const RECEIVABLE_ROLES = ["FINANCE", "DIRECTOR", "ADMIN", "QS", "PA",
                          "SIGNATORY"];
const COMMERCIAL_PAGES = ["commercial", "claims-register",
                          "variations-register", "commercial-deadlines"];
const MANPOWER_ROLES = ["DIRECTOR", "SIGNATORY", "HO_HR", "FINANCE", "ADMIN",
                        "PM"];

const NAV_GROUPS = [
  // Not everything in the queue is an approval (DMA issues, MRs to
  // action, payments) — "My Tasks", not "Approvals" (owner, 2026-07-08)
  // HO_HR and PA get My Tasks for the leave requests they grant: the queue
  // sits on that page, and the menu never offered it to them (owner 2026-11-01).
  { key: "approvals", label: "My Tasks",
    roles: [...APPROVERS, "QS", "PA", "HO_HR"],
    subs: [["approvals", "My Tasks", [...APPROVERS, "HO_HR", "PA"]],
           ["portfolio", "Portfolio", ["DIRECTOR", "ADMIN", "QS",
                                       "SIGNATORY", "PA"]],
           ["cost", "Project Cost", ["DIRECTOR", "FINANCE", "ADMIN", "QS",
                                     "SIGNATORY", "PA"]],
           // Head-Office raisers have no site register to fall back on, so
           // their own payment requests would vanish on submit — this is
           // their tracking view.
           ["my-pyr", "My Payment Requests",
            ["HO_PURCHASING", "HO_HR", "QS", "DIRECTOR", "SIGNATORY",
             "FINANCE", "ADMIN"]]] },
  // Live Feeds lives here rather than as its own tab: it is a view OF sites,
  // and site staff reach their own camera from the same place they reach
  // their site (owner 2026-08-12). Backend scopes it to sites they can see.
  { key: "sitesGrp", label: "Sites", roles: null,
    // Safety sits with Sites and is open to EVERY role on purpose: reporting
    // a near miss must never be gated behind a permission (owner 2026-08-29).
    // The backend scopes what each person sees to their own sites.
    subs: [["sites", "Sites", null],
           ["hse", "Safety", null],
           // Worker health log (SOP-HR-04): open to every role for the same
           // reason — reporting a sick man must never be gated.
           ["health", "Health", null],
           ["quality", "Quality", null],
           // Contract & time: correspondence, delay and entitlement. Site
           // teams log the evidence; only PM/QS/Director decide whose risk
           // a delay is or submit an application (enforced server-side).
           ["contract", "Contract & time",
            ["PM", "DIRECTOR", "ADMIN", "QS", "SIGNATORY", "PA",
             "SITE_ENGINEER", "SITE_ADMIN"]],
           // The all-sites gang register, for the people who do not work
           // from one site's dashboard (owner 2026-09-12).
           ["subcontractors", "Subcontractors",
            ["PM", "DIRECTOR", "ADMIN", "SIGNATORY", "FINANCE", "QS"]],
           ["live-feeds", "Live Feeds", null]] },
  // The QS team's own place (owner 2026-12-02). Their work was spread over
  // the menu — tenders under Sites, a claim only by way of Sites → the site
  // → the project → Commercial — with no list of claims across projects.
  // Every page names its roles: Finance is in the group ONLY for Tenders &
  // Offers, which it could already read where the page used to sit.
  { key: "commercialGrp", label: "Commercial",
    roles: [...COMMERCIAL, "FINANCE"],
    subs: [["commercial", "Commercial Home", COMMERCIAL],
           ["claims-register", "Claims", COMMERCIAL],
           ["variations-register", "Variations", COMMERCIAL],
           ["commercial-deadlines", "Deadlines", COMMERCIAL],
           // What the claims turn into: the QS raises the invoices and
           // knows why one is unpaid (owner 2026-12-02). Only for those
           // who could already open Receivables — a PM cannot, and the
           // page shows every site's debtors.
           ["receivables", "Receivables", COMMERCIAL_MONEY],
           ["invoice-register", "Invoices", COMMERCIAL_MONEY],
           // Offers, before there is a project to put them on. A site PM
           // sees their own site's enquiries — they walked the job (owner
           // 2026-09-08).
           // Finance and the signatory read them; neither prices one
           // (owner 2026-09-30).
           ["tenders", "Tenders & Offers",
            ["QS", "DIRECTOR", "ADMIN", "SIGNATORY", "PM", "FINANCE"]]] },
  { key: "procurement", label: "Procurement",
    // PM is here ONLY for the Procurement Schedule, which used to be its own
    // "Planning" tab. Every page below therefore names its roles explicitly —
    // leaving them null would silently hand PMs the whole import chain, which
    // they have never been able to see. SIGNATORY reads all of it (see above).
    roles: ["HO_PURCHASING", "DIRECTOR", "FINANCE", "ADMIN", "QS", "PA",
            "PM", "SIGNATORY"],
    // QS shares the Director's overseas-procurement authority, so it only sees
    // the import chain (Requests / Orders / Tracker / Store), not domestic
    // purchasing pages (owner 2026-07-14). PA views everything (read-only).
    subs: [["dashboard", "Purchasing Dashboard",
            ["HO_PURCHASING", "DIRECTOR", "FINANCE", "ADMIN", "PA",
             "SIGNATORY"]],
           ["items", "Items",
            ["HO_PURCHASING", "DIRECTOR", "FINANCE", "ADMIN", "PA",
             "SIGNATORY"]],
           ["item-categories", "Item Categories",
            ["HO_PURCHASING", "ADMIN", "PA"]],
           ["pmr-register", "Import Requests", IMPORT_CHAIN],
           ["imports", "International Orders", IMPORT_CHAIN],
           ["import-tracker", "Import Tracker", IMPORT_CHAIN],
           ["shipments", "Shipments", IMPORT_CHAIN],
           ["clearance", "Cargo Clearance", IMPORT_CHAIN],
           ["store", "HO Store", IMPORT_CHAIN],
           // every receipt and store issue, including stock already gone
           // out — the HO Store page lists only what is on the shelf
           // (owner 2026-10-24)
           ["irn-register", "Receipts (IRN)", IMPORT_CHAIN],
           ["sin-register", "Store issues (SIN)", IMPORT_CHAIN],
           ["suppliers", "Suppliers",
            ["HO_PURCHASING", "DIRECTOR", "FINANCE", "ADMIN", "PA",
             "SIGNATORY"]],
           ["procurement-schedule", "Procurement Schedule",
            ["PM", "HO_PURCHASING", "DIRECTOR", "SIGNATORY", "QS", "ADMIN",
             "PA"]]] },
  // The rental fleet (MARINE_BUILD_BRIEF.md §4) — shown only where the
  // rental feature is on (a sister company); featureOn() filters it below.
  { key: "fleet", label: "Fleet", feature: "rental",
    roles: ["RENTAL", "RENTAL_MANAGER", "FINANCE", "SIGNATORY", "ADMIN", "DIRECTOR"],
    subs: [["fleet", "Fleet", null]] },
  { key: "meetingsGrp", label: "Meetings",
    roles: ["DIRECTOR", "ADMIN", "PM", "SITE_ADMIN", "SITE_ENGINEER", "QS",
            "MARKETING", "HO_PURCHASING", "SIGNATORY", "PA"],
    subs: [["meetings", "Meetings", null]] },
  // Management reports: the named ExCom members (me.excom, a pseudo-role
  // here) and site PMs for their own sites — nobody else, Admin included
  // (owner 2026-11-07). The API scopes the sites.
  // Admin reads them as an ExCom member does: nothing is closed to Admin
  // (owner 2026-12-20).
  { key: "reportsGrp", label: "Reports", roles: ["EXCOM", "PM", "ADMIN"],
    subs: [["reports", "Reports", ["EXCOM", "PM", "ADMIN"]]] },
  { key: "finance", label: "Finance",
    roles: ["FINANCE", "SIGNATORY", "ADMIN", "DIRECTOR", "QS", "PA"],
    subs: [["finance-dash", "Dashboard", ["FINANCE", "ADMIN", "SIGNATORY"]],
           ["vouchers", "Payment Vouchers", ["FINANCE", "SIGNATORY",
                                             "ADMIN"]],
           ["payables", "Payables", ["FINANCE", "ADMIN", "SIGNATORY"]],
           ["ho-cleanup", "HO Cost Cleanup", ["FINANCE", "ADMIN"]],
           // The office's own float: the accountant approves, anyone in the
           // office can be its caretaker (owner 2026-12-01). Roles spelled
           // out — every one is already in this group, so nothing widens.
           ["ho-petty-cash", "Head Office Petty Cash",
            ["FINANCE", "ADMIN", "SIGNATORY", "DIRECTOR", "PA"]],
           ["import-payments", "International Payables", ["FINANCE", "ADMIN",
                                                   "SIGNATORY"]],
           // The QS reaches it from Commercial; it was the only page
           // they had here.
           ["receivables", "Receivables", ["FINANCE", "DIRECTOR", "ADMIN",
                                           "PA", "SIGNATORY"]],
           // The chart every posting lands on. Finance and Admin edit it;
           // the Director and a signatory read it (owner 2026-09-07).
           ["cost-heads", "Cost Heads", ["FINANCE", "ADMIN", "DIRECTOR",
                                         "SIGNATORY"]]] },
  { key: "people", label: "People",
    roles: ["HO_HR", "FINANCE", "DIRECTOR", "ADMIN", "PM", "PA", "SIGNATORY"],
    // Manpower across every site on one page (owner 2026-12-16): the
    // Director, the signatories, HR, Finance and Admin read all of it, a PM
    // the sites they are a current PM of. The backend holds the rule.
    subs: [["manpower", "Manpower", MANPOWER_ROLES],
           ["hr", "HR Dashboard", ["HO_HR", "FINANCE", "ADMIN", "PA",
                                   "SIGNATORY"]],
           ["onboarding", "Onboarding", ["HO_HR", "DIRECTOR", "ADMIN", "PM",
                                         "PA", "SIGNATORY"]],
           ["bv-register", "Business Visas", ["HO_HR", "DIRECTOR", "ADMIN",
                                              "PA", "SIGNATORY"]],
           ["appointment-signoff", "Appointment Sign-off",
            ["SIGNATORY", "ADMIN"]],
           ["employees", "Employees", null],
           ["ho-staff", "Head Office", ["HO_HR", "FINANCE", "DIRECTOR",
                                        "ADMIN", "PA", "SIGNATORY"]],
           ["leave", "Worker Leave", ["HO_HR", "FINANCE", "DIRECTOR", "ADMIN",
                                      "PA", "SIGNATORY"]],
           ["attendance-devices", "Attendance Terminals",
            ["HO_HR", "ADMIN", "PA", "DIRECTOR", "FINANCE"]],
           ["worker-categories", "Worker Categories", ["ADMIN", "PA"]],
           // The OT rate feeds every overtime figure on a payroll run, and
           // Finance runs payroll (owner 2026-08-19).
           ["overtime-rates", "Overtime Rates", ["HO_HR", "FINANCE", "ADMIN",
                                                 "PA"]],
           ["payroll", "Payroll", ["HO_HR", "FINANCE", "ADMIN", "PA",
                                   "SIGNATORY"]],
           ["staff-cost", "Staff Cost",
            ["HO_HR", "FINANCE", "DIRECTOR", "ADMIN", "PA", "SIGNATORY"]],
           // Every site's fines, and HR's list of standard offences
           // (owner 2026-09-29). A site's own live on its Workforce page.
           ["fines", "Worker Fines",
            ["HO_HR", "FINANCE", "DIRECTOR", "ADMIN", "PA", "SIGNATORY"]],
           ["fine-offences", "Fine Offences", ["HO_HR", "ADMIN", "PA"]],
           // every site's warning notices, SP-HSE-F02 (owner 2026-10-26)
           ["warnings", "Worker Warnings",
            ["HO_HR", "DIRECTOR", "ADMIN", "PA", "SIGNATORY"]],
           ["pms", "PMs", ["DIRECTOR", "ADMIN", "SIGNATORY"]]] },
  // "Company", not "Admin": Company Profile folds in here, and MARKETING is a
  // minimal role that sees ONLY that page — labelling their whole app "Admin"
  // would be plainly wrong. Every page below still names its own roles, so
  // widening the group to the profile audience exposes nothing else.
  { key: "adminGrp", label: "Company",
    roles: ["DIRECTOR", "ADMIN", ...PROFILE_ROLES],
    subs: [["manage", "Site Setup", ["DIRECTOR", "ADMIN"]],
           ["users", "Users", ["ADMIN"]],
           ["client-portal", "Client Portal", ["ADMIN"]],
           ["company", "Settings", ["ADMIN"]],
           ["activity", "Login & Audit", ["ADMIN"]],
           ["profile", "Company Profile", PROFILE_ROLES]] },
];

function visibleGroups(me) {
  // Extra access (Sales / Rental on top of the primary role) opens those
  // groups too (owner 2026-09-26).
  const mine = [me.role, ...(me.extra_roles || []), ...(me.excom ? ["EXCOM"] : [])];
  const can = (roles) => !roles || roles.some((r) => mine.includes(r));
  return NAV_GROUPS.filter((g) => can(g.roles)).map((g) => ({
    ...g, subs: g.subs.filter(([, , roles]) => can(roles)),
  })).filter((g) => g.subs.length);
}

function landingPage(me) {
  if (["RENTAL", "RENTAL_MANAGER"].includes(me.role)) return "fleet";
  if (me.role === "FINANCE") return "finance-dash";
  if (me.role === "SIGNATORY") return "vouchers";
  if (APPROVERS.includes(me.role)) return "approvals";
  if (me.role === "HO_HR") return "hr";
  if (me.role === "QS") return "commercial";
  if (me.role === "MARKETING") return "profile";
  if (me.role === "PA") return "meetings";   // her main workspace
  return "sites";
}
import { LineDocForm, LineDocView } from "./LineDoc.jsx";
import { QADocView, QAForm, SUBMITTAL_TYPES } from "./QADocs.jsx";
import { MatchingWorkspace } from "./QuotationsPanel.jsx";
import SiteDashboard from "./SiteDashboard.jsx";
import SideNav from "./SideNav.jsx";
import { StatusChip, buttonStyle, card, ghostButton, inputStyle, AppSwitcher } from "./ui.jsx";

function ChangePassword({ forced, onDone }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    if (next !== confirm) { setError("The two new passwords don't match."); return; }
    setBusy(true); setError(null);
    try {
      await api("/auth/change-password", { method: "POST",
        body: { current_password: current, new_password: next } });
      onDone();
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }

  return (
    <div style={{ maxWidth: 380, margin: "10vh auto", padding: "0 16px" }}>
      <form onSubmit={submit} style={card}>
        <h2 style={{ marginTop: 0, color: "var(--sp-navy)" }}>
          {forced ? "Set your password" : "Change password"}</h2>
        {forced && (
          <p style={{ fontSize: 13, color: "#5a6b78", marginTop: 0 }}>
            You signed in with a temporary password. Choose your own to
            continue.
          </p>
        )}
        <label style={{ display: "block", fontSize: 13, marginBottom: 4 }}>
          {forced ? "Temporary password" : "Current password"}</label>
        <input type="password" value={current} autoFocus
               onChange={(e) => setCurrent(e.target.value)} style={inputStyle} />
        <label style={{ display: "block", fontSize: 13, margin: "12px 0 4px" }}>
          New password (min 8 characters)</label>
        <input type="password" value={next}
               onChange={(e) => setNext(e.target.value)} style={inputStyle} />
        <label style={{ display: "block", fontSize: 13, margin: "12px 0 4px" }}>
          Confirm new password</label>
        <input type="password" value={confirm}
               onChange={(e) => setConfirm(e.target.value)} style={inputStyle} />
        {error && <p style={{ color: "#c0392b", fontSize: 13,
                              margin: "12px 0 0" }}>{error}</p>}
        <button type="submit" disabled={busy || !current || next.length < 8}
                style={{ ...buttonStyle, width: "100%", marginTop: 16 }}>
          {busy ? "Saving…" : "Save password"}
        </button>
      </form>
    </div>
  );
}

function BrandBlock() {
  const [b, setB] = useState(getBrand());
  useEffect(() => onBrand(setB), []);
  const [first, rest] = nameParts(b?.name);
  return (<>
    {b?.wordmark_white_url
      ? <img className="brand-logo" src={b.wordmark_white_url} alt={b.name} />
      : <h1 className="brand-name">{first} {rest}</h1>}
    <span className="brand-sub">{b?.tagline || "Project Management"}</span>
  </>);
}

function Login({ onLogin, expired }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onLogin(await api("/auth/login", { method: "POST",
                                         body: { username, password } }));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ maxWidth: 380, margin: "10vh auto", padding: "0 16px" }}>
      <form onSubmit={submit} style={card}>
        <h2 style={{ marginTop: 0, color: "var(--sp-navy)" }}>Sign in</h2>
        {getBrand()?.sso && (
          <p style={{ fontSize: 12.5, color: "var(--muted)", marginTop: -6 }}>
            One sign-in for both apps: use the username and password you have on
            the sister app if you have no account here yet.
          </p>
        )}
        {expired && (
          <p style={{ background: "#fdf8e7", border: "1px solid #e0c66b",
                      borderRadius: 6, padding: "8px 10px", fontSize: 13,
                      color: "#8a6d00", margin: "0 0 12px" }}>
            Your session has expired — sign in again to carry on. Nothing has
            changed about what you can see.
          </p>
        )}
        <label style={{ display: "block", fontSize: 13, marginBottom: 4 }}>
          Username</label>
        <input value={username} onChange={(e) => setUsername(e.target.value)}
               autoFocus style={inputStyle} />
        <label style={{ display: "block", fontSize: 13, margin: "12px 0 4px" }}>
          Password</label>
        <input type="password" value={password}
               onChange={(e) => setPassword(e.target.value)} style={inputStyle} />
        {error && <p style={{ color: "#c0392b", fontSize: 13,
                              margin: "12px 0 0" }}>{error}</p>}
        <button type="submit" disabled={busy}
                style={{ ...buttonStyle, width: "100%", marginTop: 16 }}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </div>
  );
}

// The landing page for most people. A list of codes and names answers "what
// exists" when the question is "where is everyone", so a site is a tile: the
// code, who runs it, and how many are stationed there (owner 2026-08-15).
// Views that ARE a document or a form, as opposed to a page that lists or
// manages things. A document opened from another document keeps the first
// one's origin rather than stacking.
const DOC_MODES = new Set(["dpr-form", "dpr-view", "line-form", "line-view",
  "qa-form", "qa-view", "pyr-form", "pyr-view", "central-pyr-form",
  "ipr-edit", "ipr-view", "irn-view", "shipment-view", "pr-match"]);

const SITE_BANDS = [
  ["ACTIVE", "Active"],
  ["AWARDED", "Awarded — not started"],
  ["TENDERING", "Tendering"],
  ["ON_HOLD", "On hold"],
];
// The accent stripe carries the status, so an active tile spends its room on
// the number instead of a chip.
const SITE_ACCENT = { ACTIVE: "#1a7f37", AWARDED: "#2f6f9f",
                      TENDERING: "#7a5ea8", ON_HOLD: "#b35900" };

function SiteTile({ s, onOpen }) {
  return (
    <button onClick={() => onOpen(s)} title={`${s.code} — ${s.name}`}
      style={{ background: "#fff", cursor: "pointer", textAlign: "center",
               border: "1px solid var(--sp-border)", borderRadius: 10,
               borderTop: `3px solid ${SITE_ACCENT[s.status] || "#8a94a0"}`,
               padding: "6px 5px", display: "flex", flexDirection: "column",
               alignItems: "center", justifyContent: "center", gap: 2,
               font: "inherit", aspectRatio: "1 / 1", overflow: "hidden",
               width: "100%" }}>
      {/* exactly two lines, so a long resort name ellipsises rather than
          being sliced in half by the tile's edge */}
      <div style={{ fontSize: 8.5, color: "#6b7a86", lineHeight: 1.2,
                    height: "2.4em", flexShrink: 0, width: "100%",
                    display: "-webkit-box", WebkitLineClamp: 2,
                    WebkitBoxOrient: "vertical", overflow: "hidden" }}>
        {s.name}
      </div>
      <div style={{ fontWeight: 700, color: "var(--sp-navy)", fontSize: 19,
                    letterSpacing: .5, lineHeight: 1.05, flexShrink: 0 }}>
        {s.code}
      </div>
      <div style={{ fontSize: 8.5, color: "#8a94a0", whiteSpace: "nowrap",
                    overflow: "hidden", textOverflow: "ellipsis",
                    flexShrink: 0, width: "100%" }}>
        {s.pms?.length ? s.pms[0] : "\u00a0"}
      </div>
    </button>
  );
}

function SiteList({ sites, onOpen, onManpower }) {
  const [live, setLive] = useState(null);
  useEffect(() => {
    api("/sites/summary").then((d) => setLive(d.sites)).catch(() => {});
  }, []);
  // The TILES are drawn from /sites/summary, which carries the live workforce
  // count and little else. Everything BEHIND a tile reads the full site record
  // — working hours, client, contract — so open the full one and keep the
  // summary row only as a fallback. Handing the summary row through is what
  // blanked the DPR form on site.working_hours_from (owner 2026-08-17).
  const open = (row) => onOpen(sites.find((s) => s.id === row.id) || row);
  // Fall back to the plain list the moment the summary is unavailable — this
  // is the first screen after signing in and it must never be a blank page.
  const rows = live || sites.map((s) => ({ ...s, workforce: "–", pms: [] }));
  const bands = SITE_BANDS
    .map(([status, title]) => [title, rows.filter((s) => s.status === status)])
    .filter(([, list]) => list.length);
  const rest = rows.filter(
    (s) => !SITE_BANDS.some(([status]) => status === s.status));
  if (rest.length) bands.push(["Other", rest]);

  return (
    <section style={card}>
      <div style={{ display: "flex", alignItems: "baseline", gap: 12,
                    flexWrap: "wrap" }}>
        <h2 style={{ marginTop: 0, color: "var(--sp-navy)", fontSize: 17 }}>
          Sites &amp; projects
        </h2>
        {/* the count on a tile is one site's; every site's men on one page
            is its own page (owner 2026-12-16) */}
        {onManpower && (
          <a href="#" onClick={(e) => { e.preventDefault(); onManpower(); }}
             style={{ marginLeft: "auto", fontSize: 13 }}>
            Manpower across all sites →</a>
        )}
      </div>
      {bands.map(([title, list]) => (
        <div key={title} style={{ marginBottom: 16 }}>
          <div style={{ fontSize: 11, fontWeight: 700, color: "#6b7a86",
                        textTransform: "uppercase", letterSpacing: .5,
                        margin: "0 0 8px" }}>
            {title} <span style={{ fontWeight: 500 }}>({list.length})</span>
          </div>
          {/* clamp, not a fixed minimum: three to a phone row without
              scattering a dozen thumbnails across a desktop. */}
          <div style={{ display: "grid", gap: 7,
                        gridTemplateColumns:
                          "repeat(auto-fill, minmax(clamp(76px, 19vw, 124px),"
                          + " 1fr))" }}>
            {list.map((s) => (
              <SiteTile key={s.id} s={s} onOpen={open} />
            ))}
          </div>
        </div>
      ))}
    </section>
  );
}

export default function App() {
  const [me, setMe] = useState(null);
  const [sites, setSites] = useState([]);
  const [openSite, setOpenSite] = useState(null);
  const [projects, setProjects] = useState([]);
  const [project, setProject] = useState(null);  // selected project (R4)
  const [addingProject, setAddingProject] = useState(false);
  const [pms, setPms] = useState([]);
  const PROJ_EMPTY = { code: "", title: "", loa_date: "", start_date: "",
                       planned_completion: "", pm: "", scope: "" };
  const [projDraft, setProjDraft] = useState(PROJ_EMPTY);
  const [hoPage, setHoPage] = useState("sites");
  // a tender asked for from the Commercial home's attention list
  const [tenderToOpen, setTenderToOpen] = useState(null);
  // ...and a claim's invoice asked for from the claims register
  const [invoiceToOpen, setInvoiceToOpen] = useState(null);
  // Set when a payroll run is opened straight from My Tasks. A PM has no
  // Payroll nav entry and can't list runs, but they must be able to reach the
  // one run that is waiting on them (owner 2026-08-12).
  const [payrollRunId, setPayrollRunId] = useState(null);
  const [fineId, setFineId] = useState(null);   // a fine opened from My Tasks
  const [warningId, setWarningId] = useState(null);   // a warning notice, likewise
  const [healthCaseId, setHealthCaseId] = useState(null);  // a case from My Tasks
  const [inductionId, setInductionId] = useState(null);    // an induction session from My Tasks
  const [checklistId, setChecklistId] = useState(null);    // a work checklist from My Tasks
  const [pscOpenId, setPscOpenId] = useState(null);  // a schedule opened by ref
  const [healthSite, setHealthSite] = useState(null);      // from a site dashboard
  // Set when a voucher is opened straight from My Tasks, so the vouchers page
  // expands it instead of showing the list.
  const [voucherRef, setVoucherRef] = useState(null);
  const [menuOpen, setMenuOpen] = useState(false);
  // Where the menu lives: the vertical rail (default since 2026-09-25) or the
  // old top bar — each user's own choice while both exist.
  const [navMode, setNavMode] = useState(() => {
    try { return localStorage.getItem("planet:nav") || "side"; } catch { return "side"; }
  });
  const [railHidden, setRailHidden] = useState(false);
  function switchNav(mode) {
    setNavMode(mode);
    try { localStorage.setItem("planet:nav", mode); } catch { /* private mode */ }
  }
  const [docView, setDocViewRaw] = useState(null);
  // Every view change goes through here so "close" always has somewhere to
  // go back to. Opening a document, a form or another page FROM a page
  // remembers that page — its tab and all — and closing returns to it.
  // Before this, only a few call sites passed a return target by hand, and
  // everywhere else closing a PYR opened from the Payment Register, a GRN
  // from Stock, a document from Petty Cash… dropped you on the site
  // dashboard (owner 2026-09-17).
  function setDocView(next) {
    setDocViewRaw((cur) => {
      if (!next) return null;
      if (next.back !== undefined) return next;            // caller decided
      // Where we are coming from: a page is itself the way back; a document
      // hands on the page IT came from, so documents never stack.
      let from = cur ? (DOC_MODES.has(cur.mode) ? cur.back || null : cur)
                     : null;
      // Going to a view already on the way back means returning to it, not
      // stacking a second copy: resume the chain from before that view.
      for (let c = from, n = 0; c && n < 8; c = c.back, n += 1) {
        if (c.mode === next.mode) { from = c.back || null; break; }
      }
      return { ...next, back: from };
    });
  }
  // URL <-> view sync (owner 2026-08-28): the address bar now names the
  // view, so refresh stays put, Back/Forward work, and a URL can be opened
  // in a second tab.
  const [pendingUrl, setPendingUrl] = useState(() =>
    decodeView(window.location.hash));
  // Planet Desktop: Chrome/Edge fire this when the app is installable, and we
  // hold on to the event so the offer lives in our own header rather than an
  // address-bar icon nobody notices (owner 2026-08-28).
  const [installPrompt, setInstallPrompt] = useState(null);
  const [showNotes, setShowNotes] = useState(false);
  const [refresh, setRefresh] = useState(0);
  // Which register the HO dashboard is showing. Held here so it survives
  // opening a document and coming back — see HODashboard.
  const [hoTab, setHoTab] = useState("MR");
  const [error, setError] = useState(null);
  const [pendingCount, setPendingCount] = useState(0);

  // Once per sign-in, not on every refresh of `me`: /auth/me is re-fetched
  // after boot, and re-running this after the URL's page had been applied
  // (and pendingUrl cleared) threw a reload back onto the landing page.
  const landedRef = useRef(false);
  useEffect(() => {
    if (!me?.authenticated) { landedRef.current = false; return; }
    if (landedRef.current) return;
    landedRef.current = true;
    // A URL naming a page wins over the role's landing page.
    if (!pendingUrl?.hoPage) setHoPage(landingPage(me));
  }, [me]); // eslint-disable-line react-hooks/exhaustive-deps

  // Escape closes the drawer, and it must never be left open behind a page
  // the user reached some other way (a notification, an approval card).
  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (e) => { if (e.key === "Escape") setMenuOpen(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [menuOpen]);

  useEffect(() => {
    if (!me?.authenticated || !APPROVERS.includes(me.role)) return;
    api("/approvals/pending").then((d) => setPendingCount(d.total))
      .catch(() => {});
  }, [me, refresh]);

  // The session can lapse while the app is open — a 12-hour cookie against a
  // tab somebody leaves up all week. Until now every request simply failed and
  // printed the server's words into whichever panel had asked, with the user's
  // name still in the corner (owner 2026-09-02).
  useEffect(() => {
    const onExpired = () => endSession(true);
    window.addEventListener(SESSION_EXPIRED, onExpired);
    return () => window.removeEventListener(SESSION_EXPIRED, onExpired);
  }, []);

  useEffect(() => {
    // Arriving from the sister app with a handoff token: redeem it for a
    // session here first, then drop it from the address bar.
    const params = new URLSearchParams(window.location.search);
    const sso = params.get("sso");
    const boot = sso
      ? api("/auth/sso", { method: "POST", body: { token: sso } }).catch(() => null)
      : Promise.resolve(null);
    boot.then((u) => {
      if (sso) {
        params.delete("sso");
        const q = params.toString();
        window.history.replaceState(null, "", `${window.location.pathname}${q ? "?" + q : ""}${window.location.hash}`);
      }
      if (u?.authenticated) { setMe(u); return; }
      api("/auth/me").then(setMe).catch(() => setMe({ authenticated: false }));
    });
  }, []);
  // The brand (and with it the app switcher) may arrive after first paint.
  const [brandState, setBrandState] = useState(getBrand());
  useEffect(() => onBrand(setBrandState), []);

  // The trading arm has its own app (TRADING_BUILD_BRIEF.md §5). A Sales
  // sign-in here has nothing to see: send them to /t/ before any project
  // page renders.
  useEffect(() => {
    if (me?.authenticated && ["SALES", "SALES_MANAGER"].includes(me.role)) {
      window.location.replace(import.meta.env.DEV ? "/t.html" : "/t/");
    }
  }, [me]);

  // Apply what the URL asked for, once we are signed in.
  useEffect(() => {
    if (!me?.authenticated || !pendingUrl) return;
    // #/open/<ref> from a desktop notification: resolve the ref to its view.
    if (pendingUrl.openRef) {
      openDoc(pendingUrl.openRef);
      setPendingUrl(null);
      return;
    }
    if (pendingUrl.hoPage) setHoPage(pendingUrl.hoPage);
    // A #/doc/<mode>/<ref> hash decodes to a bare {ref}: the viewers render
    // what they are handed and never fetch, so a link opened cold painted an
    // empty document — and, until today, crashed on its missing lines.
    // Resolve it the way #/open/<ref> is resolved: fetch, then route by type
    // (owner 2026-09-12, PO-139). A view carrying a real document (navigated
    // to, not typed) is applied as before.
    const shell = pendingUrl.docView?.doc;
    if (shell?.ref && !shell.doc_type) {
      openDoc(shell.ref);
      setPendingUrl(null);
      return;
    }
    if (pendingUrl.docView) setDocView(pendingUrl.docView);
    // a site view waits for /sites above; clear the intent either way
    if (!pendingUrl.siteId) setPendingUrl(null);
    else if (openSite?.id === pendingUrl.siteId) setPendingUrl(null);
  }, [me, openSite]); // eslint-disable-line react-hooks/exhaustive-deps

  // Write the current view into the address bar.
  useEffect(() => {
    if (!me?.authenticated || pendingUrl) return;
    const next = encodeView({ hoPage, siteId: openSite?.id, docView });
    if (next !== window.location.hash) {
      window.history.pushState(null, "", next);
    }
  }, [me, hoPage, openSite, docView, pendingUrl]);

  // Install offer, and clearing it once the app is installed.
  useEffect(() => {
    const onPrompt = (e) => { e.preventDefault(); setInstallPrompt(e); };
    const onInstalled = () => setInstallPrompt(null);
    window.addEventListener("beforeinstallprompt", onPrompt);
    window.addEventListener("appinstalled", onInstalled);
    return () => {
      window.removeEventListener("beforeinstallprompt", onPrompt);
      window.removeEventListener("appinstalled", onInstalled);
    };
  }, []);

  // A desktop notification clicked while a window is already open: the
  // service worker focuses that window and tells it where to go, instead of
  // opening a second copy of the app.
  useEffect(() => {
    if (!("serviceWorker" in navigator)) return;
    const onMsg = (e) => {
      if (e.data?.type !== "navigate" || !e.data.url) return;
      const hash = e.data.url.includes("#")
        ? "#" + e.data.url.split("#").slice(1).join("#") : "";
      const v = decodeView(hash);
      if (v?.openRef) openDoc(v.openRef);
    };
    navigator.serviceWorker.addEventListener("message", onMsg);
    return () => navigator.serviceWorker.removeEventListener("message", onMsg);
  }, []);

  // Back / Forward.
  useEffect(() => {
    const onPop = () => {
      const v = decodeView(window.location.hash);
      if (!v) return;
      setDocView(v.docView || null);
      if (v.hoPage) setHoPage(v.hoPage);
      if (v.siteId) {
        setOpenSite((cur) => (cur?.id === v.siteId ? cur
          : sites.find((s) => s.id === v.siteId) || cur));
      } else if (v.docView || v.hoPage) {
        setOpenSite(null);
      }
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, [sites]);

  useEffect(() => {
    if (!me?.authenticated) return;
    api("/sites").then((list) => {
      setSites(list);
      const wanted = pendingUrl?.siteId;
      if (wanted) {
        setOpenSite(list.find((s) => s.id === wanted) || null);
      } else if (me.landing_site_id && !pendingUrl) {
        setOpenSite(list.find((s) => s.id === me.landing_site_id) || null);
      }
    });
  }, [me]);

  useEffect(() => {
    setProjects([]);
    setProject(null);
    if (!openSite) return;
    api(`/sites/${openSite.id}/projects`).then((list) => {
      setProjects(list);
      const active = list.filter((p) => p.status === "ACTIVE");
      if (active.length === 1) setProject(active[0]);
    }).catch(() => {});
  }, [openSite, refresh]);

  async function createProject() {
    try {
      const created = await api(`/sites/${openSite.id}/projects`, {
        method: "POST",
        body: { code: projDraft.code, title: projDraft.title,
                scope: projDraft.scope,
                loa_date: projDraft.loa_date || null,
                start_date: projDraft.start_date || null,
                planned_completion: projDraft.planned_completion || null,
                pm: projDraft.pm || null },
      });
      setAddingProject(false);
      setProjDraft(PROJ_EMPTY);
      setProjects([...projects, created]);
      setProject(created);
      setDocView({ mode: "project", projectId: created.id });
    } catch (e) {
      setError(e.message);
    }
  }

  async function logoutUser() {
    await api("/auth/logout", { method: "POST" });
    endSession();
  }

  function endSession(expired = false) {
    setMe({ authenticated: false, expired });
    setSites([]);
    setOpenSite(null);
    setDocView(null);
  }

  async function openDoc(ref, returnTo = null) {
    setError(null);
    // A rental (rent the company pays) lives in the Finance app, not here.
    // (so does a phone or utility account)
    const own = /^RENT-/i.test(ref || "") ? "rentals" : /^UTL-/i.test(ref || "") ? "utilities" : null;
    if (own) {
      const fin = (getBrand()?.apps || []).find((a) => a.key === "finance");
      if (fin) window.open(`${fin.url}#/${own}/${encodeURIComponent(ref)}`, "_blank", "noopener");
      return;
    }
    try {
      const doc = await api(`/documents/${ref}`);
      // A procurement schedule has no document lines of its own; it opens
      // on its own page, whichever way it was reached.
      if (doc.doc_type === "PSC") {
        setDocView(null);
        setOpenSite(null);
        setPscOpenId(doc.id);
        setHoPage("procurement-schedule");
        return;
      }
      // A tender opens on the tender itself — its offer, bill and
      // approvals — not as a bare form. An approver's alert, and the link
      // sent with an approval summary, both arrive here (owner 2026-12-10).
      if (doc.doc_type === "TDR" && doc.tender_id) {
        setDocView(null);
        setOpenSite(null);
        setTenderToOpen(doc.tender_id);
        setHoPage("tenders");
        return;
      }
      if (doc.doc_type === "IPR") {
        setDocView({ mode: "ipr-view", doc, returnTo });
        return;
      }
      if (doc.doc_type === "IRN") {
        setDocView({ mode: "irn-view", doc, returnTo });
        return;
      }
      const mode = doc.doc_type === "DPR" ? "dpr-view"
                 : ["IR", "TWS", ...SUBMITTAL_TYPES].includes(doc.doc_type)
                   ? "qa-view"
                 : doc.doc_type === "PYR" ? "pyr-view"
                 : "line-view";
      setDocView({ mode, doc, returnTo });
    } catch (e) {
      setError(e.message);
    }
  }

  function resubmitIr(doc) {
    const payload = { ...doc.payload };
    delete payload.client_result;
    delete payload.closure;
    setDocView({ mode: "qa-form", docType: "IR", doc: null,
                 returnTo: docView?.returnTo,
                 prefill: { previous_ir_ref: doc.ref, payload } });
  }

  function createGrn(lmRef) {
    // Open the GRN form without creating anything yet — the reference is only
    // minted when the user saves, so abandoning the form leaves no empty draft.
    setError(null);
    setDocView({ mode: "line-form", docType: "GRN", doc: null,
                 grnLmRef: lmRef || null });
  }

  function bump() {
    setRefresh((n) => n + 1);
  }

  // The site list feeds every site dropdown in the app (tenders, transfers,
  // reports). It loads once at sign-in, so a site created on the Sites page
  // was missing from all of them until a reload (owner 2026-09-15, MDF).
  function reloadSites() {
    api("/sites").then((list) => setSites(list)).catch(() => {});
  }

  // Closing a document returns you to the page you opened it from. Without
  // this, raising a submittal from the submittals page and closing it landed
  // you on the site dashboard, and you had to walk back in
  // (owner 2026-08-30).
  function closeDoc() {
    setDocViewRaw((cur) => cur?.back
      || (cur?.returnTo ? { mode: cur.returnTo, back: null } : null));
    bump();
  }

  if (me === null) return null;

  // PMs get the grouped nav too (Approvals + Sites); site users (Site Admin /
  // Engineer) get a minimal Sites + Meetings nav so they can reach their
  // site's meeting minutes (owner 2026-08-02) — backend already scopes them.
  const showHoNav = me.authenticated && (me.is_ho || me.role === "PM"
                    || me.role === "MARKETING" || me.role === "SITE_ADMIN"
                    || me.role === "SITE_ENGINEER");
  const groups = me.authenticated
    ? visibleGroups(me)
        .filter((g) => !g.feature || featureOn(g.feature))
        .map((g) => ({ ...g, subs: (g.subs || []).filter(([k]) => k !== "profile" || featureOn("profile")) }))
        .filter((g) => g.subs.length > 0)
    : [];
  const activeGroup = groups.find((g) =>
    g.subs.some(([key]) => key === hoPage));

  function openApprovalItem(item) {
    // A variation order is not a Document — it lives on its project's
    // Variations tab, where the Director's approve button is (owner
    // 2026-08-22).
    if (item.doc_type === "VO") {
      setOpenSite(null);
      setDocView({ mode: "project", projectId: item.project_id,
                   tab: "variations" });
      return;
    }
    if (item.doc_type === "DMA") {
      const site = sites.find((s) => s.code === item.site_code);
      if (site) { setOpenSite(site); setDocView({ mode: "dma" }); }
      return;
    }
    // A question on a day's attendance opens that site's register on the day.
    if (item.doc_type === "ATT") {
      const site = sites.find((s) => s.code === item.site_code);
      if (site) { setOpenSite(site);
                  setDocView({ mode: "attendance", tab: "day", day: item.day }); }
      return;
    }
    // A question on a claim: the claim lives on its project's Claims tab.
    if (item.doc_type === "CLAIM") {
      setOpenSite(null);
      setDocView({ mode: "project", projectId: item.project_id,
                   tab: "claims" });
      return;
    }
    // Pending OT is not a document either: it opens the site's attendance
    // page straight onto the OT approval tab (owner 2026-09-03).
    if (item.doc_type === "OT") {
      const site = sites.find((s) => s.code === item.site_code);
      // ...on the OLDEST day that is waiting, not on today.
      if (site) { setOpenSite(site);
                  setDocView({ mode: "attendance", tab: "ot",
                               day: item.oldest_day || undefined }); }
      return;
    }
    // A sickness report is not a Document: it opens on the Health page.
    if (item.doc_type === "HLT") {
      setDocView(null);
      setOpenSite(null);
      setHealthSite(null);
      setHealthCaseId(item.case_id);
      setHoPage("health");
      return;
    }
    // A payroll run is not a Document — sending its label to the document
    // viewer is what made PMs see "Not found." Open the run itself.
    if (item.doc_type === "PAY") {
      setDocView(null);
      setOpenSite(null);
      setPayrollRunId(item.run_id);
      setHoPage("payroll");
      return;
    }
    // A warning notice opens on the site's Workforce → Warnings tab for the
    // site team and its PM; head office on the all-sites page.
    if (item.doc_type === "WARNING") {
      const site = sites.find((s) => s.code === item.site_code);
      setWarningId(item.warning_id);
      if (site && ["PM", "SITE_ADMIN", "SITE_ENGINEER"].includes(me.role)) {
        setOpenSite(site);
        setDocView({ mode: "workforce", tab: "warnings" });
      } else {
        setDocView(null);
        setOpenSite(null);
        setHoPage("warnings");
      }
      return;
    }
    // An induction session lives on the HSE page's Inductions tab.
    if (item.doc_type === "INDUCTION") {
      setInductionId(item.induction_id);
      setDocView(null);
      setOpenSite(null);
      setHoPage("hse");
      return;
    }
    // A work checklist is verified, and its signed sheet uploaded, on the
    // Quality page's Work checklists tab.
    if (item.doc_type === "QC") {
      setChecklistId(item.checklist_id);
      setDocView(null);
      setOpenSite(null);
      setHoPage("quality");
      return;
    }
    // A fine is not a Document either. The site's PM decides it on the
    // site's Workforce → Fines tab; head office on the all-sites page.
    if (item.doc_type === "FINE") {
      const site = sites.find((s) => s.code === item.site_code);
      setFineId(item.fine_id);
      if (site && me.role === "PM") {
        setOpenSite(site);
        setDocView({ mode: "workforce", tab: "fines" });
      } else {
        setDocView(null);
        setOpenSite(null);
        setHoPage("fines");
      }
      return;
    }
    // A payment voucher has no document lines at all — the batch lives in
    // voucher lines — so the document viewer drew a header and nothing else.
    // The signatory tapped Open PV and got a blank page (owner 2026-08-16).
    if (item.doc_type === "PV") {
      setDocView(null);
      setOpenSite(null);
      setVoucherRef(item.ref);
      setHoPage("vouchers");
      return;
    }
    // An import order is authorised on its own screen, not in the document
    // viewer — so tapping it in My Tasks used to land the signatory somewhere
    // with no Authorise button, and they had to go and find the order
    // themselves (owner 2026-08-15).
    if (item.doc_type === "IPR") {
      setOpenSite(null);
      setDocView({ mode: "ipr-view", doc: { ref: item.ref } });
      return;
    }
    // An appointment sign-off is not done in the document viewer either — the
    // signatory has their own limited screen for it, which My Tasks never
    // pointed at (owner 2026-08-15).
    if (item.doc_type === "OBR" && item.status === "IN_PROGRESS") {
      setDocView(null);
      setOpenSite(null);
      setHoPage("appointment-signoff");
      return;
    }
    openDoc(item.ref);
  }

  const mainMax = // The day grid carries 9 columns + gate evidence —
                         // give it the room (owner 2026-08-26).
                         docView?.mode === "attendance" ? 1560
                         : ["workforce", "dma"].includes(docView?.mode)
                         || (!docView && hoPage === "meetings")
                           ? 1160
                         // The salary grid is 17 columns wide — at the 900px
                         // default it hid ~400px of every row behind a
                         // scrollbar, which is no way to check pay (owner
                         // 2026-08-13). maxWidth only caps, so a laptop still
                         // uses its full window.
                         : (!docView && hoPage === "payroll")
                           ? 1800
                         // A tender carries the same bill of quantities the
                         // project page does — section, code, description,
                         // unit, qty, supply and install rates, amount — and
                         // pricing one at 900px is no better here than there
                         // (owner 2026-09-09).
                         : (docView?.mode === "project"
                            || (!docView && hoPage === "procurement-schedule")
                            || (!docView && hoPage === "tenders")
                            || (!docView && COMMERCIAL_PAGES.includes(hoPage)))
                           ? 1500
                         // every site is a column of the category table
                         : (!docView && hoPage === "manpower")
                           ? 1300
                         : (!docView && hoPage === "employees")
                           ? 1300
                         // Nine columns since the application reference and
                         // the BV clock joined them — at 900px the status,
                         // the one people read, sat under the scrollbar
                         // (owner 2026-08-18).
                         : (!docView && ["onboarding",
                                         "bv-register"].includes(hoPage))
                           ? 1500
                         : 900;
  const sideNav = showHoNav && navMode === "side" && !railHidden;

  return (
    <div>
      {/* Mounted once, above everything: it reports any request the app makes,
          wherever it was started from. */}
      <BusyBar />
      {/* Above the header so it is seen, and outside the auth check so a tab
          left open on the sign-in screen can still tell it is stale. */}
      <NewReleaseBanner />
      {showNotes && <ReleaseNotes onClose={() => setShowNotes(false)} />}
      <header className={"topbar" + (showHoNav && navMode === "side" ? " side" : "")}>
        {showHoNav && (
          <button className="navtoggle" aria-label="Menu"
                  aria-expanded={menuOpen}
                  title={navMode === "side" ? (railHidden ? "Show the menu" : "Hide the menu — full width for this page") : "Menu"}
                  onClick={() => {
                    if (navMode === "side" && window.innerWidth > 900) setRailHidden((h) => !h);
                    else setMenuOpen((o) => !o);
                  }}>
            <span aria-hidden="true">{menuOpen ? "✕" : "☰"}</span>
            {!menuOpen && pendingCount > 0 && (
              <span className="nav-badge nav-badge-dot" />
            )}
          </button>
        )}
        <div className="brand"
             onClick={() => { setDocView(null); setHoPage(landingPage(me));
                              if (!me.landing_site_id) setOpenSite(null); }}>
          <BrandBlock />
        </div>
        <AppSwitcher apps={brandState?.apps} current="planet" sso={!!brandState?.sso} />
        {showHoNav && navMode !== "side" && (
          <nav className="navtabs">
            {groups.map((g) => (
              <button key={g.key}
                      className={"navtab" +
                        (activeGroup?.key === g.key && !openSite && !docView
                          ? " active" : "")}
                      onClick={() => { setHoPage(g.subs[0][0]);
                                       setOpenSite(null);
                                       setDocView(null); }}>
                {g.label}
                {g.key === "approvals" && pendingCount > 0 && (
                  <span className="nav-badge">{pendingCount}</span>
                )}
              </button>
            ))}
          </nav>
        )}
        {me.authenticated && (
          <div className="topbar-right">
            <NotificationBell onOpen={(ref, docType) => {
              if (docType === "PV") { setDocView(null); setOpenSite(null);
                                      setHoPage("vouchers"); }
              else openDoc(ref);
            }} />
            {installPrompt && (
              <button className="signout-btn"
                title="Install Sand Planet as a desktop app — its own window and Dock icon"
                onClick={async () => {
                  installPrompt.prompt();
                  await installPrompt.userChoice.catch(() => {});
                  setInstallPrompt(null);
                }}>
                Install app
              </button>
            )}
            {showHoNav && (
              <button className="signout-btn navmode-btn"
                      title={navMode === "side" ? "Put the menu back across the top" : "Move the menu to a rail on the left"}
                      onClick={() => switchNav(navMode === "side" ? "top" : "side")}>
                {navMode === "side" ? "Top menu" : "Side menu"}
              </button>
            )}
            {/* Reachable at any time, not only when a release banner is up. */}
            <button onClick={() => setShowNotes(true)} className="signout-btn"
                    title="What changed in recent releases">
              What&rsquo;s new
            </button>
            {/* Your own name opens your own record — employment, pay,
                payslips. Everyone has one, so it belongs on the person
                rather than in a role-gated nav group. */}
            <button className="user-chip"
                    onClick={() => { setDocView({ mode: "my-record" });
                                     setOpenSite(null); }}
                    title="My employment and salary record"
                    style={{ border: 0, cursor: "pointer",
                             font: "inherit", background: "none" }}>
              <span className="u-name">{me.full_name}</span>
              <span className="u-role">{me.role.replace(/_/g, " ")}</span>
            </button>
            <button className="signout-btn" onClick={logoutUser}>
              Sign out
            </button>
          </div>
        )}
      </header>

      {/* Phone navigation: one tap to any page, instead of tab-then-subtab
          through a header that had nowhere near enough room for either. */}
      {menuOpen && (
        <div className="navdrawer-scrim" onClick={() => setMenuOpen(false)}>
          <nav className="navdrawer" onClick={(e) => e.stopPropagation()}>
            {groups.map((g) => (
              <div key={g.key} className="nd-group">
                <div className="nd-title">
                  {g.label}
                  {g.key === "approvals" && pendingCount > 0 && (
                    <span className="nav-badge">{pendingCount}</span>
                  )}
                </div>
                {g.subs.map(([key, label]) => (
                  // A real link, so ⌘/Ctrl-click and middle-click open the
                  // page in a second tab (owner 2026-08-28). Plain clicks
                  // stay in-app — no reload.
                  <a key={key} href={`#/ho/${key}`}
                     className={"nd-item" + (hoPage === key && !openSite
                                             && !docView ? " on" : "")}
                     onClick={(e) => {
                       if (e.metaKey || e.ctrlKey || e.shiftKey
                           || e.button === 1) return;   // let the browser
                       e.preventDefault();
                       setHoPage(key); setOpenSite(null);
                       setDocView(null); setMenuOpen(false);
                     }}>
                    {label}
                  </a>
                ))}
              </div>
            ))}
          </nav>
        </div>
      )}

      {!me.authenticated ? (
        <Login expired={me.expired}
               onLogin={(u) => { resetSessionNotice(); setMe(u); }} />
      ) : me.must_change_password ? (
        <ChangePassword forced onDone={() =>
          api("/auth/me").then(setMe)} />
      ) : (
        <div className={"shell" + (sideNav ? " with-rail" : "")}>
        {/* questions waiting on you, wherever you are (owner 2026-10-07) */}
        <DiscussionBadge onOpen={openApprovalItem} />
        {sideNav && (
          <SideNav groups={groups} activeKey={activeGroup?.key} hoPage={hoPage}
                   isCurrent={!openSite && !docView} pendingCount={pendingCount}
                   wide={mainMax >= 1300}
                   onGo={(key) => { setHoPage(key); setOpenSite(null); setDocView(null); }} />
        )}
        <main style={{ maxWidth: mainMax,
                       margin: "28px auto", padding: "0 20px" }}>
          {error && <p style={{ color: "#c0392b" }}>{error}</p>}

          {/* On a phone the drawer already lists every page, so this second
              row is redundant there — and it was one of the two rows making
              the header unusable (owner 2026-08-12). Its layout lives in CSS,
              not inline: an inline `display` would outrank the media query
              that hides it. */}
          {!docView && !openSite && activeGroup && !sideNav &&
            activeGroup.subs.length > 1 && (
            <div className="subtabs">
              {activeGroup.subs.map(([key, label]) => (
                <button key={key} onClick={() => setHoPage(key)}
                        style={{
                          ...ghostButton, padding: "4px 14px", fontSize: 13,
                          background: hoPage === key ? "var(--sp-navy)"
                                                     : "#fff",
                          color: hoPage === key ? "#fff" : "var(--sp-navy)",
                        }}>
                  {label}
                </button>
              ))}
            </div>
          )}

          {/* Advance and leave requests waiting on this role — beside the
              other things they have to act on. */}
          {!docView && !openSite && hoPage === "approvals" && (
            <StaffRequestQueue me={me}
                               showEmpty={!APPROVERS.includes(me.role)} />
          )}
          {!docView && !openSite && APPROVERS.includes(me.role) &&
            hoPage === "approvals" && (
            <ApprovalsPage me={me} refresh={refresh}
                           onOpen={openApprovalItem} />
          )}
          {!docView && !openSite &&
            ["DIRECTOR", "FINANCE", "ADMIN", "QS", "SIGNATORY", "PA"]
              .includes(me.role) &&
            hoPage === "cost" && (
            <CostControlPage onOpenDoc={openDoc} me={me} />
          )}
          {!docView && !openSite &&
            ["DIRECTOR", "ADMIN", "QS", "SIGNATORY", "PA"].includes(me.role) &&
            hoPage === "portfolio" && (
            <PortfolioPage refresh={refresh}
                           onOpenProject={(id) => setDocView({
                             mode: "project", projectId: id })} />
          )}
          {!docView && !openSite && MANPOWER_ROLES.includes(me.role) &&
            hoPage === "manpower" && (
            <ManpowerBoard
              onOpenSite={(id) => {
                const site = sites.find((x) => x.id === id);
                if (site) { setOpenSite(site);
                            setDocView({ mode: "manpower" }); }
              }} />
          )}
          {!docView && !openSite &&
            ["HO_HR", "FINANCE", "ADMIN", "PA", "SIGNATORY"].includes(me.role) &&
            hoPage === "hr" && (
            <HRDashboard me={me} refresh={refresh}
              onNewPayment={["HO_HR", "FINANCE", "ADMIN", "PA"].includes(me.role)
                ? () => setDocView({ mode: "central-pyr-form" }) : null} />
          )}

          {docView?.mode === "dpr-form" && (
            <DPRForm site={openSite} existing={docView.doc}
                     projects={projects}
                     onSaved={closeDoc} onCancel={closeDoc} />
          )}
          {docView?.mode === "dpr-view" && (
            <DPRView doc={docView.doc} me={me} onClose={closeDoc}
                     onChanged={bump}
                     onEdit={(doc) => setDocView({ mode: "dpr-form", doc })} />
          )}
          {docView?.mode === "line-form" && (
            <LineDocForm docType={docView.docType} site={openSite}
                         sites={sites} me={me} existing={docView.doc}
                         grnLmRef={docView.grnLmRef}
                         project={project} projects={projects}
                         onSaved={(doc) => { bump();
                           setDocView({ mode: "line-view", doc }); }}
                         onCancel={closeDoc} />
          )}
          {/* The discussion on whatever document is open — every viewer,
              one mount, by reference (owner 2026-10-07: "all across the
              app including DPR"). The panel docks on the right. */}
          {docView?.doc?.ref && ["line-view", "dpr-view", "pyr-view",
                                 "ipr-view", "irn-view", "qa-view",
                                 "shipment-view"].includes(docView.mode) && (
            <Discussion key={docView.doc.ref}
                        threadKey={`ref:${docView.doc.ref}`} me={me} />
          )}
          {docView?.mode === "line-view" && (
            <LineDocView doc={docView.doc} me={me} onClose={closeDoc}
                         onChanged={bump} onOpenDoc={openDoc}
                         onOpenMatch={(doc) => setDocView({
                           mode: "pr-match", doc })}
                         onEdit={(doc) => setDocView({
                           mode: "line-form", docType: doc.doc_type, doc })} />
          )}
          {docView?.mode === "pr-match" && (
            <MatchingWorkspace doc={docView.doc} me={me} onChanged={bump}
                               onClose={() => openDoc(docView.doc.ref)} />
          )}
          {docView?.mode === "shipment-view" && (
            <ShipmentView me={me} refIpr={docView.doc.ref}
                     seq={docView.shipmentSeq}
                     shipmentId={docView.shipmentId} onClose={closeDoc}
                     onOpenDoc={openDoc}
                     onOpenIpr={(ref) =>
                       setDocView({ mode: "ipr-view", doc: { ref } })}
                     onOpenIrn={(ref) =>
                       setDocView({ mode: "irn-view", doc: { ref } })} />
          )}
          {docView?.mode === "ipr-view" && (
            <IprView me={me} refIpr={docView.doc.ref} onClose={closeDoc}
                     onOpenDoc={openDoc}
                     focusShipment={docView.shipmentSeq}
                     onOpenIrn={(ref) =>
                       setDocView({ mode: "irn-view", doc: { ref } })}
                     onEdit={(doc) =>
                       setDocView({ mode: "ipr-edit", doc })} />
          )}
          {docView?.mode === "ipr-edit" && (
            <IprForm me={me} existing={docView.doc}
                     onSaved={(ref) =>
                       setDocView({ mode: "ipr-view", doc: { ref } })}
                     onCancel={() =>
                       setDocView({ mode: "ipr-view",
                                    doc: { ref: docView.doc.ref } })} />
          )}
          {docView?.mode === "irn-view" && (
            <IrnView me={me} refIrn={docView.doc.ref} onClose={closeDoc} />
          )}
          {docView?.mode === "qa-form" && (
            <QAForm docType={docView.docType} site={openSite} project={project}
                    projects={projects}
                    existing={docView.doc} prefill={docView.prefill}
                    onSaved={(doc) => { bump();
                      setDocView({ mode: "qa-view", doc,
                                   returnTo: docView.returnTo }); }}
                    onCancel={closeDoc} />
          )}
          {docView?.mode === "qa-view" && (
            <QADocView doc={docView.doc} me={me} onClose={closeDoc}
                       onChanged={bump} onResubmit={resubmitIr}
                       onEdit={(doc) => setDocView({
                         mode: "qa-form", docType: doc.doc_type, doc,
                         returnTo: docView.returnTo })} />
          )}

          {docView?.mode === "programme" && (
            <ProgrammePage project={docView.project} me={me}
                           onClose={closeDoc} />
          )}
          {docView?.mode === "project" && (
            <ProjectPage projectId={docView.projectId} me={me}
                         initialTab={docView.tab}
                         initialClaimId={docView.claimId}
                         onClose={closeDoc} onOpenDoc={openDoc} />
          )}
          {docView?.mode === "vessels" && (
            <VesselsPage onClose={closeDoc} />
          )}

          {!docView && openSite && (
            <>
              <div style={{ display: "flex", justifyContent: "space-between",
                            alignItems: "baseline", marginBottom: 10 }}>
                <h2 style={{ margin: 0, color: "var(--sp-navy)" }}>
                  {openSite.code} — {openSite.name}{" "}
                  <StatusChip status={openSite.status} />
                </h2>
                {(me.is_ho || me.allocations.length > 1) && (
                  <button onClick={() => setOpenSite(null)} style={ghostButton}>
                    ← All sites
                  </button>
                )}
              </div>

              {/* Projects within the site (R4) — a proper box, with the
                  create action inside it where it belongs. */}
              <SiteProjects
                projects={projects} project={project} onProject={setProject}
                adding={addingProject}
                canAdd={["PM", "DIRECTOR", "ADMIN"].includes(me.role)}
                onAddProject={() => { setAddingProject(true);
                  api("/pms").then(setPms).catch(() => {}); }}
                onOpenProject={() => setDocView({ mode: "project",
                                                 projectId: project.id })} />

              {/* Full project creation (owner: a project deserves more
                  than a one-line form) — dates, PM and scope up front */}
              {addingProject && (
                <section style={{ background: "var(--paper)",
                                  border: "1px dashed var(--line)",
                                  borderRadius: 12, padding: 18,
                                  marginBottom: 16 }}>
                  <h3 style={{ margin: "0 0 12px", color: "var(--navy)",
                               fontSize: 15 }}>
                    New project at {openSite.code}
                  </h3>
                  <div style={{ display: "grid", gap: 10,
                                gridTemplateColumns: "1fr 2fr" }}>
                    <label style={{ fontSize: 13 }}>Project code
                      <input placeholder="e.g. MPOOL" value={projDraft.code}
                             onChange={(e) => setProjDraft({ ...projDraft,
                               code: e.target.value.toUpperCase() })}
                             style={inputStyle} />
                    </label>
                    <label style={{ fontSize: 13 }}>Project title
                      <input placeholder="e.g. Restaurant Pool"
                             value={projDraft.title}
                             onChange={(e) => setProjDraft({ ...projDraft,
                               title: e.target.value })}
                             style={inputStyle} />
                    </label>
                  </div>
                  <div style={{ display: "grid", gap: 10, marginTop: 10,
                                gridTemplateColumns: "1fr 1fr 1fr 1fr" }}>
                    <label style={{ fontSize: 13 }}>LOA date
                      <input type="date" value={projDraft.loa_date}
                             onChange={(e) => setProjDraft({ ...projDraft,
                               loa_date: e.target.value })}
                             style={inputStyle} />
                    </label>
                    <label style={{ fontSize: 13 }}>Start date
                      <input type="date" value={projDraft.start_date}
                             onChange={(e) => setProjDraft({ ...projDraft,
                               start_date: e.target.value })}
                             style={inputStyle} />
                    </label>
                    <label style={{ fontSize: 13 }}>Planned finish
                      <input type="date"
                             value={projDraft.planned_completion}
                             onChange={(e) => setProjDraft({ ...projDraft,
                               planned_completion: e.target.value })}
                             style={inputStyle} />
                    </label>
                    <label style={{ fontSize: 13 }}>Project PM
                      <select value={projDraft.pm}
                              onChange={(e) => setProjDraft({ ...projDraft,
                                pm: e.target.value })}
                              style={inputStyle}>
                        <option value="">— site PM handles it —</option>
                        {pms.map((u) => (
                          <option key={u.id} value={u.id}>
                            {u.full_name}</option>
                        ))}
                      </select>
                    </label>
                  </div>
                  <label style={{ fontSize: 13, display: "block",
                                  marginTop: 10 }}>
                    Scope / general summary
                    <textarea rows={2} value={projDraft.scope}
                              onChange={(e) => setProjDraft({ ...projDraft,
                                scope: e.target.value })}
                              style={{ ...inputStyle, resize: "vertical" }} />
                  </label>
                  <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
                    <button onClick={createProject}
                            disabled={!projDraft.code || !projDraft.title}
                            style={buttonStyle}>
                      Create project
                    </button>
                    <button onClick={() => setAddingProject(false)}
                            style={ghostButton}>Cancel</button>
                    <span style={{ fontSize: 12, color: "var(--faint)",
                                   alignSelf: "center" }}>
                      Programme, manpower requirement and documents are
                      added on the project page after creation.
                    </span>
                  </div>
                </section>
              )}
              <SiteDashboard
                site={openSite} me={me} refresh={refresh} project={project}
                onNewDpr={() => setDocView({ mode: "dpr-form", doc: null })}
                onNewMr={() => setDocView({ mode: "line-form", docType: "MR",
                                            doc: null })}
                onNewQa={(docType) => setDocView({ mode: "qa-form", docType,
                                                   doc: null })}
                onAttendance={(tab, day) => setDocView({ mode: "attendance",
                  tab: typeof tab === "string" ? tab : "day",
                  day: typeof day === "string" ? day : undefined })}
                onHealth={() => { setHealthSite(openSite); setOpenSite(null);
                                  setDocView(null); setHoPage("health"); }}
                onWorkforce={(tab) => setDocView({ mode: "workforce",
                  tab: typeof tab === "string" ? tab : undefined })}
                onUnits={() => setDocView({ mode: "units" })}
                onDma={() => setDocView({ mode: "dma" })}
                onManpower={() => setDocView({ mode: "manpower" })}
                onNewPyr={() => setDocView({ mode: "pyr-form" })}
                onPyrRegister={() => setDocView({ mode: "pyr-register" })}
                onPettyCash={() => setDocView({ mode: "petty-cash" })}
                onStock={() => setDocView({ mode: "stock" })}
                onTesting={() => setDocView({ mode: "testing" })}
                onSubmittals={() => setDocView({ mode: "submittals" })}
                onTools={() => setDocView({ mode: "tools" })}
                onCreateGrn={createGrn}
                onNewPmr={() => setDocView({ mode: "line-form",
                                            docType: "PMR", doc: null })}
                onOpenDoc={openDoc}
                onVessels={() => setDocView({ mode: "vessels" })}
              />
            </>
          )}

          {!docView && !openSite && me.is_ho && hoPage === "dashboard" && (
            <HODashboard me={me} refresh={refresh}
                         tab={hoTab} onTab={setHoTab}
                         onOpenDoc={(ref) => openDoc(ref)}
                         onNewPayment={() => setDocView({
                           mode: "central-pyr-form" })}
                         onPmrRegister={() => setHoPage("pmr-register")}
                         onVessels={() => setDocView({ mode: "vessels" })}
                         onNew={(docType) => setDocView({ mode: "line-form",
                                                          docType, doc: null })} />
          )}
          {!docView && !openSite && me.is_ho && hoPage === "finance-dash" && (
            <FinanceDashboard me={me}
              onVouchers={() => setHoPage("vouchers")}
              onNewPayment={["FINANCE", "ADMIN"].includes(me.role)
                ? () => setDocView({ mode: "central-pyr-form" }) : null} />
          )}
          {!docView && !openSite && me.is_ho && hoPage === "vouchers" && (
            <PaymentVouchersPage me={me} onOpenDoc={openDoc}
                                 openRef={voucherRef} />
          )}
          {!docView && !openSite && me.is_ho && hoPage === "payables" && (
            <PayablesPage me={me} onOpenDoc={openDoc} />
          )}
          {!docView && !openSite && me.is_ho && hoPage === "ho-cleanup" && (
            <HoCleanupPage me={me} onOpenDoc={openDoc} />
          )}
          {!docView && !openSite && me.is_ho && hoPage === "ho-petty-cash" && (
            sites.find((x) => x.is_head_office)
              ? <PettyCashPage site={sites.find((x) => x.is_head_office)}
                               me={me} onOpenDoc={openDoc} />
              : <p style={{ color: "var(--muted)" }}>
                  No Head Office record is set up.</p>
          )}
          {!docView && !openSite && me.is_ho && hoPage === "my-pyr" && (
            <MyPaymentRequests me={me} onOpenDoc={openDoc} />
          )}
          {!docView && !openSite && me.is_ho && hoPage === "manage" && (
            <SitesManagePage me={me} onChanged={bump}
                             onSitesChanged={reloadSites} />
          )}
          {!docView && !openSite && me.is_ho && hoPage === "items" && (
            <ItemsPage me={me} />
          )}
          {/* Open to every role — see the nav note: reporting must not be
              gated. The API scopes the register to the user's own sites. */}
          {!docView && !openSite && hoPage === "reports"
            && (me.excom || ["PM", "ADMIN"].includes(me.role))
            && <ReportsPage />}
          {!docView && !openSite && hoPage === "hse" && (
            <HsePage me={me} sites={sites} key={inductionId || "hse"}
                     initialTab={inductionId ? "inductions" : undefined}
                     inductionId={inductionId} />
          )}
          {!docView && !openSite && hoPage === "health" && (
            <HealthPage me={me} sites={sites} key={healthSite?.id || "all"}
                        site={healthSite} openCaseId={healthCaseId}
                        onOpened={() => setHealthCaseId(null)} />
          )}
          {!docView && !openSite && hoPage === "quality" && (
            <QualityPage me={me} sites={sites} key={checklistId || "quality"}
                         checklistId={checklistId} />
          )}
          {!docView && !openSite && hoPage === "contract" && (
            <ContractPage me={me} sites={sites} />
          )}
          {/* not gated on is_ho — site staff watch their own site's cameras */}
          {!docView && !openSite && hoPage === "live-feeds" && (
            <LiveFeedsPage me={me} />
          )}
          {!docView && !openSite &&
            ["HO_PURCHASING", "ADMIN", "PA"].includes(me.role) &&
            hoPage === "item-categories" && (
            <ItemCategoriesPage me={me} />
          )}
          {!docView && !openSite && me.is_ho &&
            hoPage === "pmr-register" && (
            <PmrRegister onOpenDoc={openDoc} />
          )}
          {!docView && !openSite && me.is_ho && hoPage === "imports" && (
            <ImportOrders me={me} onOpenIpr={(ref) =>
              setDocView({ mode: "ipr-view", doc: { ref } })} />
          )}
          {!docView && !openSite && me.is_ho &&
            hoPage === "import-tracker" && (
            <ImportTracker me={me}
              onOpenIpr={(ref) =>
                setDocView({ mode: "ipr-view", doc: { ref } })}
              onOpenShipment={(ref, sh) =>
                setDocView({ mode: "shipment-view", doc: { ref },
                             shipmentId: sh.id, shipmentSeq: sh.seq })} />
          )}
          {!docView && !openSite && me.is_ho &&
            hoPage === "import-payments" && (
            <ImportPaymentsDue onOpenIpr={(ref) =>
              setDocView({ mode: "ipr-view", doc: { ref } })} />
          )}
          {/* "Invoices" is the same page opened on its register; keyed
              by the page so going from one to the other starts afresh. */}
          {!docView && !openSite && RECEIVABLE_ROLES.includes(me.role) &&
            ["receivables", "invoice-register"].includes(hoPage) && (
            <ReceivablesPage key={hoPage} me={me}
              initialTab={hoPage === "invoice-register" ? "invoices"
                                                        : undefined}
              initialInvoice={invoiceToOpen}
              onOpened={() => setInvoiceToOpen(null)} />
          )}
          {/* Whoever the menu offers Fleet to gets the page: the Rental
              roles, and Rental held as extra access on another role. The
              gate here used to be the Cost Heads one — a QS given Rental
              access saw Fleet in the menu and an empty page (2026-11-24). */}
          {!docView && !openSite &&
            groups.some((g) => g.key === "fleet") &&
            hoPage === "fleet" && (
              <FleetPage />
            )}
          {!docView && !openSite &&
            ["FINANCE", "ADMIN", "DIRECTOR", "SIGNATORY"].includes(me.role) &&
            hoPage === "cost-heads" && (
            <CostHeadsPage me={me} />
          )}
          {/* One mount for both pages, so going from the home to the
              register keeps what was loaded and the filter just set. */}
          {!docView && !openSite
            && [me.role, ...(me.extra_roles || [])]
              .some((r) => COMMERCIAL.includes(r))
            && COMMERCIAL_PAGES.includes(hoPage) && (
            <ErrorBoundary label="Commercial">
              <CommercialPage
                view={{ commercial: "home", "claims-register": "claims",
                        "variations-register": "variations",
                        "commercial-deadlines": "deadlines" }[hoPage]}
                // only to a page this person's menu offers
                onGo={(key) => { if (groups.some((g) =>
                  g.subs.some(([k]) => k === key))) setHoPage(key); }}
                onOpenTender={(id) => { setTenderToOpen(id);
                                        setHoPage("tenders"); }}
                // a claim's invoice, for those who may read Receivables
                onOpenInvoice={RECEIVABLE_ROLES.includes(me.role)
                  ? (claimId) => {
                      setInvoiceToOpen({ source: "claim", id: claimId });
                      setHoPage("invoice-register"); }
                  : undefined}
                onOpenProject={(id, tab, claimId) => setDocView({
                  mode: "project", projectId: id, tab, claimId })} />
            </ErrorBoundary>
          )}
          {!docView && !openSite &&
            ["QS", "DIRECTOR", "ADMIN", "SIGNATORY", "PM", "FINANCE"]
              .includes(me.role) &&
            hoPage === "tenders" && (
            <ErrorBoundary label="Tenders & Offers">
              <TendersPage me={me} sites={sites}
                           initialOpenId={tenderToOpen}
                           onOpened={() => setTenderToOpen(null)} />
            </ErrorBoundary>
          )}
          {!docView && !openSite
            && ["PM", "DIRECTOR", "ADMIN", "SIGNATORY", "FINANCE", "QS"]
              .includes(me.role) && hoPage === "subcontractors" && (
            <ErrorBoundary label="Subcontractors">
              <SubcontractorsPanel me={me} />
            </ErrorBoundary>
          )}
          {!docView && !openSite && me.is_ho && hoPage === "store" && (
            <StoreLots me={me} onOpenIrn={(ref) =>
              setDocView({ mode: "irn-view", doc: { ref } })} />
          )}
          {!docView && !openSite && me.is_ho && hoPage === "irn-register" && (
            <IrnRegister onOpenIrn={(ref) =>
              setDocView({ mode: "irn-view", doc: { ref } })} />
          )}
          {!docView && !openSite && me.is_ho && hoPage === "sin-register" && (
            <SinRegister sites={sites} />
          )}
          {!docView && !openSite && me.is_ho && hoPage === "shipments" && (
            <ShipmentsPage me={me}
              onOpenIpr={(ref) =>
                setDocView({ mode: "ipr-view", doc: { ref } })}
              onOpenShipment={(r) =>
                setDocView({ mode: "shipment-view",
                             doc: { ref: r.primary_ref || r.orders[0]?.ref },
                             shipmentSeq: null, shipmentId: r.id })} />
          )}
          {!docView && !openSite && me.is_ho && hoPage === "clearance" && (
            <ClearancePage me={me} onOpenIpr={(ref, seq) =>
              setDocView(seq != null
                ? { mode: "shipment-view", doc: { ref }, shipmentSeq: seq }
                : { mode: "ipr-view", doc: { ref } })} />
          )}
          {!docView && !openSite && me.is_ho && hoPage === "suppliers" && (
            <SuppliersPage me={me} />
          )}
          {!docView && !openSite && me.is_ho && hoPage === "employees" && (
            <EmployeesPage me={me} sites={sites} />
          )}
          {!docView && !openSite &&
            ["HO_HR", "FINANCE", "DIRECTOR", "ADMIN", "PA",
             "SIGNATORY"].includes(me.role) &&
            hoPage === "ho-staff" && (
            <HeadOfficePage me={me} sites={sites} />
          )}
          {!docView && !openSite &&
            ["HO_HR", "ADMIN", "PA", "DIRECTOR",
             "FINANCE"].includes(me.role) &&
            hoPage === "attendance-devices" && (
            <AttendanceDevicesPage me={me} sites={sites} />
          )}
          {!docView && !openSite &&
            ["HO_HR", "FINANCE", "DIRECTOR", "ADMIN", "PA",
             "SIGNATORY"].includes(me.role) &&
            hoPage === "leave" && (
            <LeavePage me={me} />
          )}
          {!docView && !openSite &&
            ["ADMIN", "PA"].includes(me.role) &&
            hoPage === "worker-categories" && (
            <WorkerCategoriesPage me={me} />
          )}
          {!docView && !openSite &&
            ["HO_HR", "FINANCE", "ADMIN", "PA"].includes(me.role) &&
            hoPage === "overtime-rates" && (
            <OvertimeRatesPage me={me} />
          )}
          {!docView && !openSite && me.role === "ADMIN" &&
            hoPage === "users" && (
            <UsersPage me={me} sites={sites} />
          )}
          {!docView && !openSite && hoPage === "payroll" &&
            (["HO_HR", "FINANCE", "ADMIN", "PA", "SIGNATORY"].includes(me.role)
             || payrollRunId) && (
            <PayrollRunPage me={me} sites={sites} initialRunId={payrollRunId}
              onLeaveRun={() => {
                setPayrollRunId(null);
                bump();                     // the run may have just been acted on
                if (!["HO_HR", "FINANCE", "ADMIN", "PA",
                      "SIGNATORY"].includes(me.role)) {
                  setHoPage("approvals");   // PMs have nowhere else to land
                }
              }} />
          )}
          {!docView && !openSite &&
            ["HO_HR", "FINANCE", "DIRECTOR", "ADMIN", "PA",
             "SIGNATORY"].includes(me.role) &&
            hoPage === "staff-cost" && (
            <StaffCostPage />
          )}
          {!docView && !openSite &&
            hoPage === "fines" && (
            <FinesPanel sites={sites} me={me} openId={fineId} />
          )}
          {!docView && !openSite &&
            hoPage === "warnings" && (
            <WarningsPanel sites={sites} me={me} openId={warningId} />
          )}
          {!docView && !openSite &&
            hoPage === "fine-offences" && (
            <OffencesPanel />
          )}
          {!docView && !openSite &&
            ["HO_HR", "DIRECTOR", "ADMIN", "PM", "PA",
             "SIGNATORY"].includes(me.role) &&
            hoPage === "onboarding" && (
            <OnboardingPage me={me} sites={sites} />
          )}
          {!docView && !openSite &&
            ["HO_HR", "DIRECTOR", "ADMIN", "PA", "SIGNATORY"].includes(me.role) &&
            hoPage === "bv-register" && (
            <BvRegisterPage me={me} />
          )}
          {!docView && !openSite &&
            ["SIGNATORY", "ADMIN"].includes(me.role) &&
            hoPage === "appointment-signoff" && (
            <AppointmentSignoff />
          )}
          {!docView && !openSite &&
            ["PM", "HO_PURCHASING", "DIRECTOR", "SIGNATORY", "QS", "ADMIN", "PA"]
              .includes(me.role) &&
            hoPage === "procurement-schedule" && (
            <ProcurementSchedulePage me={me} sites={sites}
              onOpenDoc={openDoc} openScheduleId={pscOpenId}
              onOpened={() => setPscOpenId(null)} />
          )}
          {!docView && !openSite &&
            ["DIRECTOR", "ADMIN", "PM", "SITE_ADMIN", "SITE_ENGINEER", "QS",
             "MARKETING", "HO_PURCHASING", "SIGNATORY", "PA"].includes(me.role)
            && hoPage === "meetings" && (
            <MeetingsPage me={me} />
          )}
          {docView?.mode === "attendance" && openSite && (
            <AttendancePage site={openSite} me={me} onClose={closeDoc}
                            initialMode={docView.tab || "day"}
                            initialDay={docView.day}
                            initialSub={docView.sub || null} />
          )}
          {docView?.mode === "units" && openSite && (
            <UnitTrackerPage site={openSite} me={me} onClose={closeDoc}
              onOpenProject={(id) => setDocView({ mode: "project",
                                                  projectId: id,
                                                  tab: "units" })} />
          )}
          {docView?.mode === "workforce" && openSite && (
            <WorkforcePage site={openSite} me={me} onClose={closeDoc}
              initialTab={docView.tab} fineId={fineId} warningId={warningId}
              onAttendance={(sub, tab) => setDocView({ mode: "attendance",
                                                       tab: tab || "day",
                                                       sub })} />
          )}
          {docView?.mode === "dma" && openSite && (
            <DMAPage site={openSite} me={me} onClose={closeDoc} />
          )}
          {docView?.mode === "manpower" && openSite && (
            <ManpowerPage site={openSite} onClose={closeDoc} />
          )}
          {docView?.mode === "pyr-form" && openSite && (
            <PaymentRequestForm site={openSite} me={me}
              onSaved={(ref) => { bump(); openDoc(ref); }}
              onCancel={closeDoc} />
          )}
          {docView?.mode === "central-pyr-form" && (
            <PaymentRequestForm sites={sites} me={me}
              onSaved={(ref) => { bump(); openDoc(ref); }}
              onCancel={closeDoc} />
          )}
          {docView?.mode === "pyr-view" && (
            <PaymentRequestView doc={docView.doc} me={me} onClose={closeDoc}
              onChanged={() => openDoc(docView.doc.ref)} />
          )}
          {docView?.mode === "pyr-register" && openSite && (
            <PaymentRegisterPage site={openSite} me={me} onOpenDoc={openDoc}
              onNewPyr={() => setDocView({ mode: "pyr-form" })}
              onClose={closeDoc} />
          )}
          {docView?.mode === "petty-cash" && openSite && (
            <PettyCashPage site={openSite} me={me} onOpenDoc={openDoc}
              onClose={closeDoc} />
          )}
          {docView?.mode === "my-record" && (
            <MyProfilePage />
          )}
          {docView?.mode === "submittals" && openSite && (
            <SubmittalsPage site={openSite} project={project} me={me}
              onOpenDoc={(ref) => openDoc(ref, "submittals")}
              onClose={closeDoc}
              onNewQa={(t) => setDocView({ mode: "qa-form", docType: t,
                                           doc: null,
                                           returnTo: "submittals" })} />
          )}

          {/* Materials & site testing for THIS site. The cross-site register
              (overdue results, failures) stays under Quality — a different
              job for a different person. */}
          {docView?.mode === "testing" && openSite && (
            <section style={{ background: "var(--paper)",
                              border: "1px solid var(--line)",
                              borderRadius: 12, padding: 24 }}>
              <div style={{ display: "flex", alignItems: "baseline",
                            gap: 12, marginBottom: 10 }}>
                <h2 style={{ margin: 0, color: "var(--navy)" }}>
                  Testing — {openSite.code}</h2>
                <button onClick={closeDoc}
                        style={{ marginLeft: "auto", background: "transparent",
                                 border: "1px solid #BFD6E6", borderRadius: 8,
                                 padding: "6px 14px", cursor: "pointer",
                                 fontSize: 13, color: "var(--navy)" }}>
                  ← Back</button>
              </div>
              <TestingTab me={me} sites={sites} siteFilter={openSite.id} />
            </section>
          )}
          {docView?.mode === "stock" && openSite && (
            <>
              <StockPage key={`stock-${refresh}`} site={openSite} me={me}
                         onClose={closeDoc} />
              {/* Transfers sit under the ledger they move: a storeman looking
                  at what is on site is the person sending it elsewhere. The
                  ledger is remounted when one lands, so the on-hand above
                  never contradicts the transfer just actioned below. */}
              <TransfersPanel site={openSite} me={me} sites={sites}
                              onStockMoved={() => setRefresh((n) => n + 1)} />
            </>
          )}
          {docView?.mode === "tools" && openSite && (
            <ToolsPage site={openSite} me={me} onClose={closeDoc} />
          )}
          {!docView && !openSite &&
            ["DIRECTOR", "ADMIN", "SIGNATORY"].includes(me.role) && hoPage === "pms" && (
            <PmsPage me={me} sites={sites} />
          )}
          {!docView && !openSite && me.role === "ADMIN" &&
            hoPage === "company" && (
            <CompanyPage me={me} />
          )}
          {!docView && !openSite && me.role === "ADMIN" &&
            hoPage === "client-portal" && (
            <ClientUsersPage sites={sites} />
          )}
          {!docView && !openSite && me.role === "ADMIN" &&
            hoPage === "activity" && (
            <ActivityPage />
          )}
          {!docView && !openSite && PROFILE_ROLES.includes(me.role) &&
            hoPage === "profile" && (
            <ProfilePage />
          )}
          {!docView && !openSite &&
            (!showHoNav || hoPage === "sites") && (
            <SiteList sites={sites} onOpen={setOpenSite}
                      onManpower={MANPOWER_ROLES.includes(me.role)
                        ? () => setHoPage("manpower") : null} />
          )}
        </main>
        </div>
      )}
    </div>
  );
}
