import { useEffect, useMemo, useRef, useState } from "react";
import Discussion from "./Discussion.jsx";
import { api, apiDownload, apiUpload } from "./api.js";
import { PriceLookupButton } from "./PriceLookup.jsx";
import BoqPanel from "./BoqPanel.jsx";
import BillCheckPanel from "./BillCheckPanel.jsx";
import VePanel from "./VePanel.jsx";
import TenderApprovalCard from "./TenderApprovalCard.jsx";
import TenderSplit from "./TenderSplit.jsx";
import TenderTransfer, { TransferNotice } from "./TenderTransfer.jsx";
import ShareMenu, { MenuButton } from "./ShareMenu.jsx";
import { Btn, Chip, buttonStyle, card, ghostButton, inputStyle, td, th }
  from "./ui.jsx";

/* Tenders & offers — the work before there is a project (owner 2026-09-08).
 *
 * BOQs are priced outside the system and used to arrive only once won, so
 * there was no record of what was submitted, under what reference, or what
 * came of it. The rule this screen exists to show: a revision is internal
 * working until it is ISSUED, and an issued one is a submission that stays on
 * the record whatever is priced after it.
 */
const MANAGE = ["QS", "DIRECTOR", "ADMIN"];
const TONE = { DRAFT: "info", PD_REVIEW: "warn", SIGNATORY_REVIEW: "warn",
               CLEARED: "ok", ISSUED: "warn", AWARDED: "ok",
               LOST: "alert", WITHDRAWN: "info", CANCELLED: "info",
               REPLACED: "info", TRANSFERRED: "info" };
const LABEL = { DRAFT: "Pricing", PD_REVIEW: "With the Director",
                SIGNATORY_REVIEW: "With the signatory",
                CLEARED: "Cleared to submit", ISSUED: "Submitted",
                AWARDED: "Awarded", LOST: "Lost", WITHDRAWN: "Withdrawn",
                // split into separate offers at the client's request
                REPLACED: "Replaced",
                // moved to the sister company on a signatory's decision
                TRANSFERRED: "Transferred" };
// Everything before the client has answered.
const OPEN = ["DRAFT", "PD_REVIEW", "SIGNATORY_REVIEW", "CLEARED", "ISSUED"];
const money = (v, ccy) => (v == null ? "—"
  : `${ccy} ${Number(v).toLocaleString(undefined,
      { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
const day = (d) => (d ? String(d).slice(0, 10) : "—");
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;

// Where the tender stands against its deadline — one short line under the
// due date, coloured only when it needs someone (owner 2026-10-18).
function dueNote(r) {
  if (r.due_in_days != null) {
    const n = r.due_in_days;
    if (n < 0) return { text: `${plural(-n, "day")} overdue`, color: "#c0392b" };
    if (n === 0) return { text: "due today", color: "#c0392b" };
    return { text: `in ${plural(n, "day")}`, color: n <= 7 ? "#b26a00" : "var(--muted)" };
  }
  if (r.submitted_on) {
    const late = r.submitted_late_days;
    const sent = late == null ? `sent ${day(r.submitted_on)}`
      : late > 0 ? `sent ${plural(late, "day")} late`
      : "sent on time";
    const wait = r.waiting_days != null
      ? ` · with client ${plural(r.waiting_days, "day")}` : "";
    return { text: sent + wait, color: late > 0 ? "#b26a00" : "var(--muted)" };
  }
  return null;
}

// Sorting the register. The first click on a column sorts it the way that
// column is usually read: a reference or a site from A, the soonest due
// date first, the newest opened first. A second click turns it round.
const SORT_KEY = "planet:tenders-sort";
const SORT_FIRST = { ref: "asc", site: "asc", due: "asc", opened: "desc" };
function readSort() {
  try {
    const [key, dir] = (localStorage.getItem(SORT_KEY) || "").split(":");
    if (SORT_FIRST[key] && ["asc", "desc"].includes(dir)) return { key, dir };
  } catch { /* private window */ }
  return { key: "opened", dir: "desc" };
}

function SortHead({ k, sort, onSort, title, children }) {
  const on = sort.key === k;
  return (
    <th style={{ ...th, cursor: "pointer", userSelect: "none",
                 whiteSpace: "nowrap" }}
        aria-sort={on ? (sort.dir === "asc" ? "ascending" : "descending")
                      : "none"}
        title={title || "Click to sort; click again to reverse"}
        onClick={() => onSort(k)}>
      {children}
      <span aria-hidden="true"
            style={{ marginLeft: 4, fontSize: 10,
                     color: on ? "var(--navy)" : "var(--faint)" }}>
        {on ? (sort.dir === "asc" ? "▲" : "▼") : "↕"}</span>
    </th>
  );
}

export default function TendersPage({ me, sites, initialOpenId, onOpened }) {
  const [rows, setRows] = useState(null);
  // tender id being viewed — one asked for from the Commercial home opens
  // straight away, and is then forgotten so the menu does not reopen it
  const [open, setOpen] = useState(initialOpenId || null);
  // also when the page is already up: an alert for another tender, clicked
  // while one is being read, opens that one
  useEffect(() => {
    if (!initialOpenId) return;
    setOpen(initialOpenId);
    onOpened?.();
  }, [initialOpenId]); // eslint-disable-line react-hooks/exhaustive-deps
  const [adding, setAdding] = useState(false);
  const [onlyOpen, setOnlyOpen] = useState(false);
  const [error, setError] = useState(null);
  const can = MANAGE.includes(me.role);
  // how the register is sorted; kept for the next visit
  const [sort, setSort] = useState(readSort);
  const pickSort = (key) => {
    const next = sort.key !== key ? { key, dir: SORT_FIRST[key] }
      : { key, dir: sort.dir === "asc" ? "desc" : "asc" };
    setSort(next);
    try { localStorage.setItem(SORT_KEY, `${next.key}:${next.dir}`); }
    catch { /* private window */ }
  };

  const load = () => { api(`/tenders${onlyOpen ? "?open=1" : ""}`)
    .then(setRows).catch((e) => setError(e.message)); };
  // NOT useEffect(load, …) when load returns a promise: React treats an
  // effect's return value as the cleanup function and calls it on unmount,
  // so closing the page threw "n is not a function" and took the whole app
  // down with it (owner 2026-09-09). Same trap as AgreementsPanel.
  useEffect(load, [onlyOpen]);

  const live = (rows || []).filter((r) => OPEN.includes(r.status));
  // The register in the order asked for (QS team 2026-12-02: a long list
  // is hard to look through). A tender with no due date goes last whichever
  // way the dates run — an empty date is not the earliest one.
  const sorted = useMemo(() => {
    const list = (rows || []).map((r, i) => [r, i]);
    const dir = sort.dir === "asc" ? 1 : -1;
    const text = (a, b) => String(a || "").localeCompare(String(b || ""),
      undefined, { numeric: true, sensitivity: "base" });
    const by = {
      ref: (a, b) => text(a.ref, b.ref) * dir,
      site: (a, b) => (text(a.site_code, b.site_code) * dir)
        || text(a.ref, b.ref),
      opened: (a, b) => text(a.opened_on, b.opened_on) * dir,
      due: (a, b) => (!a.due_date - !b.due_date)
        || text(a.due_date, b.due_date) * dir,
    }[sort.key];
    if (by) list.sort((x, y) => by(x[0], y[0]) || x[1] - y[1]);
    return list.map((x) => x[0]);
  }, [rows, sort]);
  const outstanding = live.reduce((n, r) =>
    n + (r.status === "ISSUED" ? 1 : 0), 0);
  const overdue = live.filter((r) => r.due_in_days != null
                                     && r.due_in_days < 0).length;
  const dueSoon = live.filter((r) => r.due_in_days != null
                                     && r.due_in_days >= 0
                                     && r.due_in_days <= 7).length;

  // A tender holds a full bill of quantities. It gets the page, not a modal
  // floated over the register (owner 2026-09-09).
  if (open) {
    return <TenderDetail key={open} id={open} me={me} sites={sites}
                         onOpen={setOpen}
                         onClose={() => { setOpen(null); load(); }} />;
  }

  return (
    <section style={card}>
      <div style={{ display: "flex", alignItems: "baseline", gap: 12,
                    flexWrap: "wrap", marginBottom: 4 }}>
        <h2 style={{ margin: 0, color: "var(--sp-navy)", fontSize: 17 }}>
          Tenders &amp; offers</h2>
        {/* "Only live" meant nothing to the person reading it — say what it
            hides (owner 2026-09-09). */}
        <label style={{ fontSize: 12.5, display: "flex", gap: 5,
                        alignItems: "center", marginLeft: "auto" }}
               title="Show only tenders still being priced or waiting on the
                      client's decision, hiding those already awarded, lost
                      or withdrawn.">
          <input type="checkbox" checked={onlyOpen}
                 onChange={(e) => setOnlyOpen(e.target.checked)} />
          Hide awarded, lost &amp; withdrawn
        </label>
        <PriceLookupButton me={me} />
        {can && !adding && (
          <button style={buttonStyle} onClick={() => setAdding(true)}>
            ➕ Open an enquiry</button>)}
      </div>
      <p style={{ color: "var(--muted)", fontSize: 12.5, margin: "0 0 12px" }}>
        {live.length} still open · {outstanding} awaiting the client's
        decision
        {overdue > 0 && <> · <strong style={{ color: "#c0392b" }}>
          {overdue} past the due date</strong></>}
        {dueSoon > 0 && <> · <span style={{ color: "#b26a00" }}>
          {dueSoon} due within 7 days</span></>}. A revision is internal until it is issued — issuing one is
        the submission, and it stays on the record whatever is priced after
        it.
      </p>
      {error && <p style={{ color: "#c0392b", fontSize: 13 }}>{error}</p>}

      {adding && can && (
        <NewTender sites={sites} onDone={(ok) => {
          setAdding(false); if (ok) load(); }} />)}

      <div style={{ overflowX: "auto" }}>
        <table style={{ width: "100%", borderCollapse: "collapse",
                        fontSize: 13 }}>
          <thead><tr>
            <SortHead k="ref" sort={sort} onSort={pickSort}>Reference</SortHead>
            <th style={th}>Works / client</th>
            <SortHead k="site" sort={sort} onSort={pickSort}>Site</SortHead>
            <SortHead k="opened" sort={sort} onSort={pickSort}
                      title="When the tender was opened in Planet, and how long it has been running">
              Opened</SortHead>
            <SortHead k="due" sort={sort} onSort={pickSort}>Due</SortHead>
            <th style={{ ...th, textAlign: "right" }}>Submitted</th>
            <th style={{ ...th, textAlign: "right" }}>Awarded</th>
            <th style={th}>State</th>
          </tr></thead>
          <tbody>
            {sorted.map((r) => (
              <tr key={r.id} onClick={() => setOpen(r.id)}
                  style={{ cursor: "pointer" }}>
                <td style={{ ...td, fontFamily: "var(--font-mono)",
                             fontSize: 12, whiteSpace: "nowrap" }}>
                  {r.ref}
                  <div style={{ color: "var(--muted)" }}>
                    {r.rev_label}{r.submit_our_format ? "" : " · their bill"}</div>
                </td>
                <td style={{ ...td, minWidth: 260 }}>
                  {/* The title is the thing being read, so it leads and gets
                      the room; the client sits under it (owner 2026-09-09). */}
                  <strong>{r.title}</strong>
                  <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
                    {r.client_name}
                    {r.assigned_to ? ` · ${r.assigned_to}` : ""}</div></td>
                <td style={td}>{r.site_code}</td>
                <td style={{ ...td, whiteSpace: "nowrap" }}>
                  {day(r.opened_on)}
                  <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
                    {OPEN.includes(r.status)
                      ? `${plural(r.age_days, "day")} ago`
                      : `ran ${plural(r.age_days, "day")}`}</div></td>
                <td style={{ ...td, whiteSpace: "nowrap" }}>
                  {day(r.due_date)}
                  {(() => {
                    const n = dueNote(r);
                    return n && <div style={{ fontSize: 11.5, color: n.color,
                                              fontWeight: n.color === "#c0392b" ? 600 : 400 }}>
                      {n.text}</div>;
                  })()}</td>
                <td style={{ ...td, textAlign: "right",
                             fontVariantNumeric: "tabular-nums" }}>
                  {money(r.value_submitted, r.currency)}</td>
                <td style={{ ...td, textAlign: "right",
                             fontVariantNumeric: "tabular-nums" }}>
                  {money(r.value_awarded, r.currency)}</td>
                <td style={td}>
                  <Chip tone={TONE[r.status] || "info"}>
                    {LABEL[r.status] || r.status}</Chip>
                  {/* some BOQs awarded, the rest still with the client */}
                  {r.part_awarded && (
                    <> <Chip tone="ok">Part awarded</Chip></>)}
                  {(r.awarded_projects?.length > 0 || r.awarded_project) && (
                    <div style={{ fontSize: 11, color: "var(--muted)" }}>
                      {r.awarded_projects?.length > 0
                        ? r.awarded_projects.join(", ")
                        : r.awarded_project}</div>)}
                </td>
              </tr>))}
            {rows && rows.length === 0 && (
              <tr><td style={td} colSpan={8}>
                No tenders yet.{can ? " Open an enquiry above." : ""}</td></tr>)}
          </tbody>
        </table>
      </div>

    </section>
  );
}

/* The currency an offer is made in. The third kind is for a client who is
 * offered rufiyaa but wants the dollar figures beside them: the bill is still
 * priced in USD and every rufiyaa figure is worked from it at a rate set for
 * that offer (owner 2026-11-25). */
const KIND_OF = (t) => (t.usd_shown ? "MVR_USD" : t.currency || "USD");
const kindBody = (kind, rate) => (kind === "MVR_USD"
  ? { currency: "MVR", usd_shown: true, offer_rate: rate }
  : { currency: kind, usd_shown: false, offer_rate: "" });

function CurrencyKind({ kind, rate, onKind, onRate, disabled, lab }) {
  return (
    <>
      <label style={{ flex: "0 0 190px" }}>
        <span style={lab}>Currency</span>
        <select value={kind} onChange={(e) => onKind(e.target.value)}
                disabled={disabled} style={{ ...inputStyle, width: "100%" }}>
          <option value="USD">USD</option>
          <option value="MVR">MVR</option>
          <option value="MVR_USD">MVR, with USD shown</option>
        </select>
      </label>
      {kind === "MVR_USD" && (
        <label style={{ flex: "0 0 170px" }}>
          <span style={lab}>Exchange rate — MVR per USD</span>
          <input type="number" step="0.01" value={rate} disabled={disabled}
                 onChange={(e) => onRate(e.target.value)} placeholder="22.00"
                 style={{ ...inputStyle, width: "100%" }} />
        </label>)}
    </>
  );
}

function NewTender({ sites, onDone }) {
  const [f, setF] = useState({ site_id: "", client_name: "",
                               client_contact: "", title: "",
                               enquiry_date: "", due_date: "",
                               submit_our_format: true, currency: "USD",
                               offer_rate: "", scope: "" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const set = (k) => (e) => setF({ ...f,
    [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });

  async function save() {
    setBusy(true); setErr(null);
    try {
      await api("/tenders", { method: "POST", body: {
        ...f, ...kindBody(f.currency, f.offer_rate) } });
      onDone(true);
    }
    catch (e) { setErr(e.message); setBusy(false); }
  }
  // Laid out in rows rather than one long line of boxes: a tender title is a
  // sentence ("Construction of Host Accommodation Building — Phase 2"), and
  // it was sharing a row with five other fields (owner 2026-09-09).
  const row = { display: "flex", gap: 10, flexWrap: "wrap",
                alignItems: "flex-end" };
  const lab = { fontSize: 11.5, color: "var(--muted)", display: "block",
                marginBottom: 2, letterSpacing: ".02em" };

  return (
    <div style={{ border: "1px solid var(--sp-border, #d8e1e8)",
                  borderRadius: 8, padding: 14, marginBottom: 14,
                  display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={row}>
        <label style={{ flex: "0 0 190px" }}>
          <span style={lab}>Site</span>
          {/* Picking the site fills the client in: the site record already
              knows who it is (owner 2026-09-09). Still editable — a few
              sites carry no client, and the party inviting a tender is not
              always the one on the site record. */}
          <select value={f.site_id}
                  onChange={(e) => {
                    const picked = (sites || []).find(
                      (s) => String(s.id) === e.target.value);
                    setF({ ...f, site_id: e.target.value,
                           client_name: picked?.client_name || f.client_name,
                           client_contact: picked?.client_contact
                                           || f.client_contact || "" });
                  }}
                  style={{ ...inputStyle, width: "100%" }}>
            <option value="">Choose a site…</option>
            {(sites || []).map((s) => (
              <option key={s.id} value={s.id}>{s.code} — {s.name}</option>))}
          </select>
        </label>
        <label style={{ flex: "1 1 260px" }}>
          <span style={lab}>Client — from the site record, edit if it differs</span>
          <input value={f.client_name} onChange={set("client_name")}
                 placeholder="Who the enquiry came from"
                 style={{ ...inputStyle, width: "100%" }} />
        </label>
      </div>

      {/* Its own row: these run long. */}
      <label>
        <span style={lab}>Title of the works</span>
        <input value={f.title} onChange={set("title")}
               placeholder="e.g. Construction of Host Accommodation Building"
               style={{ ...inputStyle, width: "100%", fontSize: 14 }} />
      </label>

      <div style={row}>
        <label style={{ flex: "0 0 150px" }}>
          <span style={lab}>Enquiry received</span>
          <input type="date" value={f.enquiry_date}
                 onChange={set("enquiry_date")}
                 style={{ ...inputStyle, width: "100%" }} />
        </label>
        <label style={{ flex: "0 0 150px" }}>
          <span style={lab}>Submission due</span>
          <input type="date" value={f.due_date} onChange={set("due_date")}
                 style={{ ...inputStyle, width: "100%" }} />
        </label>
        <CurrencyKind kind={f.currency} rate={f.offer_rate} lab={lab}
                      onKind={(v) => setF({ ...f, currency: v })}
                      onRate={(v) => setF({ ...f, offer_rate: v })} />
        {/* Only the document that goes out. The priced lines are captured
            either way — this picks whether the client receives our rendered
            bill or the file they issued. */}
        <label style={{ flex: "1 1 220px" }}>
          <span style={lab}>Submit on</span>
          <select value={f.submit_our_format ? "ours" : "theirs"}
                  onChange={(e) => setF({ ...f,
                    submit_our_format: e.target.value === "ours" })}
                  style={{ ...inputStyle, width: "100%" }}>
            <option value="ours">our BOQ format</option>
            <option value="theirs">the client's own bill</option>
          </select>
        </label>
      </div>

      <label>
        <span style={lab}>Scope (optional)</span>
        <textarea value={f.scope} onChange={set("scope")} rows={2}
                  placeholder="What the enquiry covers, in a line or two"
                  style={{ ...inputStyle, width: "100%",
                           fontFamily: "inherit" }} />
      </label>

      <div style={{ display: "flex", gap: 8 }}>
        <Btn onClick={save}
             disabled={busy || !f.site_id || !f.client_name.trim()
                       || !f.title.trim()}>
          {busy ? "Saving…" : "Open the enquiry"}</Btn>
        <Btn variant="secondary" onClick={() => onDone(false)}>Cancel</Btn>
      </div>
      {err && <div style={{ color: "#c0392b", fontSize: 12.5 }}>{err}</div>}
    </div>
  );
}

const TABS = [
  ["offer", "Offer"],
  ["documents", "Documents"],
  ["quotes", "Supplier quotes"],
  ["digest", "Pack digest"],
  ["visits", "Visits & meetings"],
  ["queries", "Queries (TQ)"],
  ["proposal", "Proposal terms"],
  ["boq", "Bill of quantities"],
  ["check", "Bill check"],
  ["ve", "Value engineering"],
];

// The tender's own details — title, client, contact, scope and dates — and
// the site it is under (owner 2026-12-02). They were typed once when it was
// opened, with no way to put a wrong one right. The Director or Admin can;
// the server holds the same line, and says why when it refuses.
const DETAIL_ROLES = ["DIRECTOR", "ADMIN"];

function EditDetails({ t, sites, onSaved, onClose }) {
  const [f, setF] = useState({
    title: t.title || "", client_name: t.client_name || "",
    client_contact: t.client_contact || "", scope: t.scope || "",
    enquiry_date: t.enquiry_date || "", due_date: t.due_date || "" });
  const [siteId, setSiteId] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const draft = t.status === "DRAFT";
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const lab = { display: "block", fontSize: 12, color: "var(--muted)",
                marginBottom: 2 };
  async function save() {
    setBusy(true); setErr(null);
    try {
      // only what was changed: an unchanged title is not a change to it
      const body = {};
      Object.keys(f).forEach((k) => {
        if ((f[k] || "") !== (t[k] || "")) body[k] = f[k];
      });
      if (Object.keys(body).length) {
        onSaved(await api(`/tenders/${t.id}`, { method: "PATCH", body }));
      }
      onClose();
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  }
  async function move() {
    const site = sites.find((x) => String(x.id) === String(siteId));
    if (!site || !window.confirm(
      `Move ${t.ref} to ${site.code} — ${site.name}?\n\nIt takes the next `
      + `tender number at ${site.code}. ${t.ref} is retired and not used `
      + "again.")) return;
    setBusy(true); setErr(null);
    try {
      onSaved(await api(`/tenders/${t.id}/move`,
                        { method: "POST", body: { site_id: site.id } }));
      onClose();
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <div style={{ marginTop: 12, padding: "12px 14px", borderRadius: 8,
                  background: "var(--sp-tint,#f5f8fb)",
                  border: "1px solid var(--line)" }}>
      <div style={{ fontWeight: 700, color: "var(--sp-navy)", fontSize: 13.5,
                    marginBottom: 8 }}>Tender details</div>
      {!draft && (
        <p style={{ fontSize: 12.5, color: "#8a6d00", margin: "0 0 8px" }}>
          The title, client and scope print on the offer that has gone up
          for approval — return it to draft to change them. The contact and
          the dates can be changed now.</p>)}
      <div style={{ display: "grid", gap: "8px 14px",
                    gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))" }}>
        <label style={{ gridColumn: "1 / -1" }}>
          <span style={lab}>Title</span>
          <input value={f.title} onChange={set("title")} disabled={!draft}
                 style={{ ...inputStyle, width: "100%" }} /></label>
        <label><span style={lab}>Client</span>
          <input value={f.client_name} onChange={set("client_name")}
                 disabled={!draft} style={{ ...inputStyle, width: "100%" }} />
        </label>
        <label><span style={lab}>Client contact</span>
          <input value={f.client_contact} onChange={set("client_contact")}
                 style={{ ...inputStyle, width: "100%" }} /></label>
        <label><span style={lab}>Enquiry received</span>
          <input type="date" value={f.enquiry_date || ""}
                 onChange={set("enquiry_date")}
                 style={{ ...inputStyle, width: "100%" }} /></label>
        <label><span style={lab}>Submission due</span>
          <input type="date" value={f.due_date || ""}
                 onChange={set("due_date")}
                 style={{ ...inputStyle, width: "100%" }} /></label>
        <label style={{ gridColumn: "1 / -1" }}>
          <span style={lab}>Scope</span>
          <textarea rows={3} value={f.scope} onChange={set("scope")}
                    disabled={!draft}
                    style={{ ...inputStyle, width: "100%",
                             fontFamily: "inherit" }} /></label>
      </div>
      {err && <p style={{ color: "#c0392b", fontSize: 13,
                          margin: "8px 0 0" }}>{err}</p>}
      <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
        <button style={buttonStyle} disabled={busy} onClick={save}>
          {busy ? "Saving…" : "Save details"}</button>
        <button style={ghostButton} disabled={busy} onClick={onClose}>
          Cancel</button>
      </div>
      {/* A tender opened under the wrong site. Its reference is the
          site's, so it is renumbered — only while nothing has gone out. */}
      {draft && (
        <div style={{ marginTop: 12, paddingTop: 10, fontSize: 13,
                      borderTop: "1px solid var(--line)", display: "flex",
                      gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <span>Opened under the wrong site? Move it to</span>
          <select value={siteId} onChange={(e) => setSiteId(e.target.value)}
                  aria-label="Site to move the tender to"
                  style={{ ...inputStyle, width: "auto", maxWidth: 280 }}>
            <option value="">— pick the site —</option>
            {(sites || []).filter((x) => x.id !== t.site_id).map((x) => (
              <option key={x.id} value={x.id}>{x.code} — {x.name}</option>))}
          </select>
          <button style={ghostButton} disabled={busy || !siteId}
                  onClick={move}>Move and renumber</button>
          <span style={{ color: "var(--muted)", fontSize: 12 }}>
            only in draft, before anything has gone to the client</span>
        </div>)}
    </div>
  );
}

function TenderDetail({ id, me, sites, onClose, onOpen }) {
  const [t, setT] = useState(null);
  const [editing, setEditing] = useState(false);
  const [sharing, setSharing] = useState(false);     // the summary image
  const [splitting, setSplitting] = useState(false);
  const [transferring, setTransferring] = useState(false);
  const [withdrawing, setWithdrawing] = useState(false);
  const [reopening, setReopening] = useState(false);
  const [tab, setTab] = useState("offer");
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [value, setValue] = useState("");
  const [note, setNote] = useState("");
  const [ref, setRef] = useState("");
  const can = MANAGE.includes(me.role);

  const load = () => { api(`/tenders/${id}`).then(setT)
    .catch((e) => setErr(e.message)); };
  // Reload on every tab switch: the bill and its workings are saved on
  // their own tab, and the Offer snapshot must show what they now say.
  useEffect(load, [id, tab]);   // eslint-disable-line react-hooks/exhaustive-deps

  async function act(action, body) {
    setBusy(true); setErr(null);
    try {
      const d = await api(`/tenders/${id}/${action}`,
                          { method: "POST", body: body || {} });
      setT(d); setValue(""); setNote(""); setRef("");
      return d;
    } catch (e) { setErr(e.message); return null; }
    finally { setBusy(false); }
  }
  if (!t) return null;
  const live = OPEN.includes(t.status);
  const current = (t.revisions || []).slice(-1)[0];
  // What each tab is carrying, so the work left is visible without opening
  // every one of them (owner 2026-09-09).
  const counts = {
    documents: (t.attachments || []).length,
    visits: (t.events || []).length,
    queries: (t.queries || []).length,
  };
  const openQuestions = (t.queries || []).reduce(
    (n, q) => n + (q.items || []).filter((i) => !i.is_answered).length, 0);

  return (
    <div>
      <div style={card}>
        <div style={{ display: "flex", gap: 10, alignItems: "baseline",
                      flexWrap: "wrap" }}>
          <button style={ghostButton} onClick={onClose}>
            ← All tenders</button>
          <h3 style={{ margin: 0, color: "var(--sp-navy)",
                       fontFamily: "var(--font-mono)" }}>{t.ref}</h3>
          <Chip tone={TONE[t.status] || "info"}>
            {LABEL[t.status] || t.status}</Chip>
          {t.part_awarded && <Chip tone="ok">Part awarded</Chip>}
          {t.assigned_to && (
            <span style={{ fontSize: 12.5, color: "var(--muted)" }}>
              with {t.assigned_to}</span>)}
          <span style={{ marginLeft: "auto", display: "flex", gap: 8,
                         alignItems: "center", flexWrap: "wrap" }}>
            {/* What is done to the whole tender, in one menu; the ways
                of sending it, in the other (owner 2026-12-11). The steps of
                the offer's own flow stay on the Offer tab. */}
            <MenuButton label="Actions" items={[
              ...(DETAIL_ROLES.includes(me.role) && live && !editing ? [{
                label: "Edit details",
                hint: "Title, client, contact, scope, dates and site",
                onClick: () => setEditing(true) }] : []),
              ...(can && ["DRAFT", "ISSUED"].includes(t.status)
                  && !t.part_awarded ? [{
                label: "Split into separate offers",
                hint: "For a client who wants separate quotations",
                onClick: () => setSplitting(true) }] : []),
              ...(can && live && !t.part_awarded && t.transfer?.enabled
                  && !t.transfer?.pending ? [{
                label: `Transfer to ${t.transfer.peer}…`,
                hint: "Moves the whole tender to the sister company — "
                  + "a signatory decides",
                onClick: () => setTransferring(true) }] : []),
              ...(can && live ? [{
                label: "Withdraw this tender…", danger: true,
                hint: "Closes it — when we are not going to offer",
                onClick: () => setWithdrawing(true) }] : []),
              ...(!live && (["WITHDRAWN", "LOST", "REPLACED"]
                .includes(t.status) || t.rest_not_awarded)
                && DETAIL_ROLES.includes(me.role) ? [{
                label: "Reopen this tender…",
                hint: t.rest_not_awarded
                  ? "The BOQs not awarded go back to being with the client"
                  : "Take back an outcome recorded by mistake",
                onClick: () => setReopening(true) }] : []),
            ]} />
            <ShareMenu
              docRef={t.ref}
              pdfHref={current
                ? `/api/v1/tenders/${t.id}/submission.pdf` : null}
              pdfLabel={`${t.part_awarded && current?.issued
                ? "Pack as issued" : t.pack_cleared ? "Submission pack"
                : "Draft pack"} (PDF)`}
              extra={live && current ? [{
                label: "Approval summary (image)",
                hint: "Price, cost, markup and approvals — for the "
                  + "approvers, sized for a phone",
                onClick: () => setSharing(true) }] : []} />
          </span>
        </div>
        <p style={{ margin: "8px 0 2px", fontWeight: 600, fontSize: 16,
                    lineHeight: 1.3 }}>{t.title}</p>
        {t.split_from && (
          <p style={{ margin: "0 0 2px", fontSize: 12.5,
                      color: "var(--muted)" }}>
            Split from{" "}
            <a href="#" onClick={(e) => { e.preventDefault();
                                          onOpen?.(t.split_from.id); }}>
              {t.split_from.ref}</a>
            {t.split_from.rev ? ` ${t.split_from.rev}` : ""} —{" "}
            {t.split_from.title}</p>)}
        {(t.split_into || []).length > 0 && (
          <p style={{ margin: "0 0 2px", fontSize: 12.5,
                      color: "var(--muted)" }}>
            {t.status === "REPLACED" ? "Replaced by" : "Split into"}{" "}
            {t.split_into.map((x, i) => (
              <span key={x.id}>{i > 0 && ", "}
                <a href="#" title={x.title}
                   onClick={(e) => { e.preventDefault(); onOpen?.(x.id); }}>
                  {x.ref}</a>
                {" "}({LABEL[x.status] || x.status})</span>))}</p>)}
        <TransferNotice t={t} me={me} onChanged={setT} />
        <p style={{ margin: 0, color: "var(--muted)", fontSize: 13 }}>
          {t.client_name} · {t.site_code} · opened {day(t.opened_on)} ·
          enquiry {day(t.enquiry_date)} ·
          due {day(t.due_date)} · {t.submit_our_format
            ? "submitted on our bill" : "submitted on the client's bill"}</p>
        {err && <p style={{ color: "#c0392b", fontSize: 13 }}>{err}</p>}
        {editing && (
          <EditDetails t={t} sites={sites} onSaved={setT}
                       onClose={() => setEditing(false)} />)}
        {withdrawing && live && (
          <Withdraw busy={busy} act={act}
                    onClose={() => setWithdrawing(false)} />)}
        {reopening && !live && (
          <Reopen t={t} busy={busy} act={act}
                  onClose={() => setReopening(false)} />)}
        {sharing && <TenderApprovalCard t={t}
                                        onClose={() => setSharing(false)} />}
        {transferring && (
          <TenderTransfer t={t} onClose={() => setTransferring(false)}
                          onDone={setT} />)}
        {splitting && (
          <TenderSplit t={t} onClose={() => setSplitting(false)}
                       onDone={load}
                       onOpenTender={(tid) => { setSplitting(false);
                                                onOpen?.(tid); }} />)}

        <div style={{ display: "flex", gap: 6, marginTop: 12,
                      flexWrap: "wrap" }}>
          {TABS.map(([k, label]) => (
            <button key={k} onClick={() => setTab(k)}
                    style={tab === k ? buttonStyle : ghostButton}>
              {label}
              {counts[k] > 0 && (
                <span style={{ marginLeft: 5, opacity: .75 }}>
                  {counts[k]}</span>)}
              {k === "queries" && openQuestions > 0 && (
                <span style={{ marginLeft: 5, color: "#b35900",
                               fontWeight: 700 }}>
                  · {openQuestions} unanswered</span>)}
            </button>))}
        </div>
      </div>

      {tab === "offer" && (
        <div style={{ ...card, marginTop: 12 }}>
          <Offer t={t} can={can} live={live} current={current} busy={busy}
                 act={act} value={value} setValue={setValue} note={note}
                 setNote={setNote} refText={ref} setRef={setRef} me={me} />
        </div>)}

      {tab === "documents" && (
        <div style={{ ...card, marginTop: 12 }}>
          <Docs t={t} can={can} onChanged={setT} />
        </div>)}

      {tab === "quotes" && (
        <div style={{ ...card, marginTop: 12 }}>
          <Quotes t={t} can={can && live} onChanged={setT} />
        </div>)}

      {tab === "digest" && (
        <div style={{ ...card, marginTop: 12 }}>
          <PackDigest t={t} can={can && live} onChanged={setT} />
        </div>)}

      {tab === "visits" && (
        <div style={{ ...card, marginTop: 12 }}>
          <Visits t={t} can={can && live} busy={busy} act={act}
                  onChanged={setT} />
        </div>)}

      {tab === "queries" && (
        <div style={{ ...card, marginTop: 12 }}>
          <Queries t={t} can={can && live} busy={busy} act={act} />
        </div>)}

      {tab === "proposal" && (
        <div style={{ ...card, marginTop: 12 }}>
          <Proposal t={t} can={can && live} busy={busy} save={
            async (body) => {
              try { setT(await api(`/tenders/${t.id}`,
                                   { method: "PATCH", body })); }
              catch (e) { alert(e.message); }
            }} />
        </div>)}

      {tab === "boq" && (
        <div style={{ marginTop: 12 }}>
          {t.usd_shown && (
            <p style={{ fontSize: 12.5, margin: "0 0 8px", padding: "6px 10px",
                        background: "#f3f7fa", borderRadius: 6 }}>
              Price this bill in <b>USD</b>, as usual. The offer goes out in
              MVR at {Number(t.offer_rate || 0).toFixed(2)} per dollar, with
              the USD rate and amount beside each line
              {t.snapshot?.dual ? <> — the bill comes to{" "}
                <b>{money(t.snapshot.bill_total, "MVR")}</b>{" "}
                ({money(t.snapshot.bill_total_usd, "USD")}).</> : "."}
            </p>)}
          <BoqPanel base={`/tenders/${t.id}`} me={me} onChanged={load} />
        </div>)}
      {tab === "check" && (
        <div style={{ ...card, marginTop: 12 }}>
          <BillCheckPanel tenderId={t.id} onQueried={load}
                          onGoVe={() => setTab("ve")} />
        </div>)}
      {tab === "ve" && (
        <div style={{ ...card, marginTop: 12 }}>
          <VePanel tenderId={t.id} onChanged={load} />
        </div>)}
      {t?.ref && <Discussion threadKey={`ref:${t.ref}`} me={me} />}
    </div>
  );
}

/* The offer itself: its revisions, what has been issued, and how it ends. */
// Withdrawing closes a tender. It was one click with nothing asked, and a
// tender still being priced was withdrawn by a slip of the hand (owner
// 2026-12-02). The button now opens this: what withdrawing does, and a
// reason that has to be typed before it goes through.
// Opened from the header's Actions menu, with the tender's other
// whole-document actions (owner 2026-12-11).
function Withdraw({ busy, act, onClose }) {
  const [why, setWhy] = useState("");
  return (
    <div style={{ padding: "10px 12px", borderRadius: 8, maxWidth: 560,
                  marginTop: 10,
                  background: "#fff8e6", border: "1px solid #f0d58a" }}>
      <div style={{ fontWeight: 700, color: "#8a6d00", fontSize: 13.5 }}>
        Withdraw this tender?</div>
      <p style={{ fontSize: 12.5, margin: "4px 0 8px", color: "#6b5a1e" }}>
        Withdrawing <b>closes</b> it: nothing more can be priced, changed or
        sent, and it leaves the list of open tenders. Only the Director or
        Admin can reopen it. Use it when we are not going to offer — not to
        pause the work.</p>
      <input autoFocus value={why} onChange={(e) => setWhy(e.target.value)}
             placeholder="Why is it being withdrawn?"
             aria-label="Why the tender is being withdrawn"
             style={{ ...inputStyle, width: "100%" }} />
      <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
        <button style={{ ...buttonStyle, background: "#a3271b",
                         opacity: why.trim() ? 1 : 0.5 }}
                disabled={busy || !why.trim()}
                onClick={async () => {
                  if (await act("withdrawn", { lost_reason: why.trim() }))
                    onClose(); }}>
          Withdraw the tender</button>
        <button style={ghostButton} disabled={busy} onClick={onClose}>
          Keep it open</button>
      </div>
    </div>
  );
}

// A tender marked withdrawn or lost by mistake. The Director or Admin takes
// it back: it returns to where it stood and the outcome is cleared.
function Reopen({ t, busy, act, onClose }) {
  const [why, setWhy] = useState("");
  return (
    <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 10,
                  alignItems: "center", fontSize: 13 }}>
      <span>It goes back to where it stood and the{" "}
        {t.status === "AWARDED" ? "answer on the BOQs not awarded"
          : t.status === "LOST" ? "loss" : t.status === "REPLACED"
          ? "split" : "withdrawal"} is cleared.
        {t.status === "AWARDED" && " The awards already made stand."}
        {t.status === "REPLACED" && " The offers split out of it stay as "
          + "they are — withdraw any that are not wanted."}</span>
      <input autoFocus value={why} onChange={(e) => setWhy(e.target.value)}
             placeholder="Why is it being reopened?"
             aria-label="Why the tender is being reopened"
             style={{ ...inputStyle, flex: "1 1 240px" }} />
      <button style={buttonStyle} disabled={busy || !why.trim()}
              onClick={async () => {
                if (await act("reopen", { comment: why.trim() })) onClose();
              }}>Reopen</button>
      <button style={ghostButton} disabled={busy} onClick={onClose}>
        Cancel</button>
    </div>
  );
}

function Offer({ t, can, live, current, busy, act, value, setValue, note,
                 setNote, refText, setRef, me }) {
  const [people, setPeople] = useState([]);
  const [xlsErr, setXlsErr] = useState(null);
  useEffect(() => {
    if (!can) return;
    // Its own endpoint: the user list is admin-only, and a QS assigning a
    // tender has no business reading the whole staff register.
    api("/tenders/assignees").then(setPeople).catch(() => {});
  }, [can]);

  return (
    <>
      <Snapshot t={t} can={can} act={act} busy={busy} />
      <Awards t={t} />

      <h4 style={{ margin: "12px 0 4px", fontSize: 13.5,
                   color: "var(--sp-navy)" }}>Revisions</h4>
      <table style={{ width: "100%", borderCollapse: "collapse",
                      fontSize: 13 }}>
        <thead><tr>
          <th style={th}>Rev</th><th style={th}>Priced by</th>
          <th style={{ ...th, textAlign: "right" }}>Value</th>
          <th style={th}>State</th><th style={th}>Note</th>
          <th style={th}>As issued</th>
        </tr></thead>
        <tbody>
          {(t.revisions || []).map((r) => (
            <tr key={r.id}>
              <td style={{ ...td, fontFamily: "var(--font-mono)" }}>
                {r.rev_label}</td>
              <td style={td}>{r.created_by || "—"}
                <div style={{ fontSize: 11, color: "var(--muted)" }}>
                  {day(r.created_at)}</div></td>
              <td style={{ ...td, textAlign: "right",
                           fontVariantNumeric: "tabular-nums" }}>
                {r.value ? money(r.value, t.currency) : "—"}</td>
              <td style={td}>
                {r.issued && r.from_company
                  ? <Chip tone="info">Issued by {r.from_company}{" "}
                      {day(r.issued_at)}</Chip>
                  : r.issued
                  ? <Chip tone="ok">Issued {day(r.issued_at)}</Chip>
                  : <Chip tone="info">Internal</Chip>}</td>
              <td style={{ ...td, color: "var(--muted)" }}>
                {r.note || "—"}</td>
              <td style={{ ...td, fontSize: 12.5 }}>
                <Kept t={t} r={r} /></td>
            </tr>))}
        </tbody>
      </table>

      <p style={{ margin: "10px 0 0" }}>
        <a href={`/api/v1/tenders/${t.id}/submission.pdf`} target="_blank"
           rel="noreferrer" style={{ fontSize: 13 }}>
          ⬇ {t.part_awarded && current?.issued ? "Pack as issued"
            : t.pack_cleared ? "Submission pack" : "Draft pack"}{" "}
          ({current?.rev_label || "R0"}) — covering letter,
          summary{t.submit_our_format ? " and bill" : ""}</a>
        {t.part_awarded && current?.issued && (
          <span style={{ fontSize: 12, color: "var(--muted)", marginLeft: 8 }}>
            The whole offer as the client was sent it — the BOQs since
            awarded have left the bill here.</span>)}
        {!t.pack_cleared && (
          <span style={{ fontSize: 12, color: "var(--muted)", marginLeft: 8 }}>
            Marked "Draft — not cleared for issue" on every page until a
            signatory clears it.</span>)}
      </p>
      {/* The same pack as a workbook, for the client's own workings. Only
          once cleared: a sheet cannot carry a draft mark nobody can delete. */}
      <p style={{ margin: "6px 0 0", fontSize: 13 }}>
        {t.pack_cleared
          ? <a href="#" onClick={(e) => { e.preventDefault();
              setXlsErr(null);
              apiDownload(`/tenders/${t.id}/submission.xlsx`)
                .catch((x) => setXlsErr(x.message)); }}>
              ⬇ Excel version ({current?.rev_label || "R0"}) — cover, summary,
              terms and the bill, for the client's workings</a>
          : <span style={{ fontSize: 12, color: "var(--muted)" }}>
              The Excel version of the pack is available once a signatory
              has cleared the offer.</span>}
        {xlsErr && (
          <span style={{ color: "#c0392b", fontSize: 12.5, marginLeft: 8 }}>
            {xlsErr}</span>)}
      </p>

      {can && (
        <div style={{ marginTop: 12, display: "flex", gap: 8,
                      alignItems: "center", flexWrap: "wrap" }}>
          <label style={{ fontSize: 12.5 }}>Carried by
            <select value={t.assigned_to_id || ""} disabled={busy}
                    onChange={(e) => act("assign",
                      { user_id: e.target.value || null })}
                    style={{ ...inputStyle, width: 190 }}>
              <option value="">— unassigned —</option>
              {people.map((u) => (
                <option key={u.id} value={u.id}>{u.full_name}</option>))}
            </select>
          </label>
        </div>)}

      {live && (
        <div style={{ marginTop: 14, display: "flex", flexDirection: "column",
                      gap: 10 }}>
          {/* The gate. A price does not leave the building on the QS's
              say-so: the Director reviews it, a signatory clears it, and a
              further revision walks the same road (owner 2026-09-09). */}
          <Gate t={t} me={me} busy={busy} act={act} value={value}
                setValue={setValue} note={note} setNote={setNote} />

          {can && current && current.issued && (
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                          alignItems: "center" }}>
              <input placeholder="Why a new price?" value={note}
                     onChange={(e) => setNote(e.target.value)}
                     style={{ ...inputStyle, flex: "1 1 220px" }} />
              <Btn variant="secondary" disabled={busy}
                   onClick={() => act("revision", { note })}>
                Start a new revision</Btn>
            </div>)}
          {can && t.status === "ISSUED" && (
            (t.award_boqs || []).length > 0
              ? <AwardByBoq t={t} busy={busy} act={act} />
              : <Outcome t={t} busy={busy} act={act} refText={refText}
                         setRef={setRef} note={note} setNote={setNote} />)}
        </div>)}

      {!live && (
        <p style={{ marginTop: 14, fontSize: 13 }}>
          {t.status === "AWARDED" && (t.awards || []).length > 1
            ? `Awarded in ${t.awards.length} parts, ${money(
                t.value_awarded, t.currency)} in all — see the awards above.`
            : t.status === "AWARDED" && t.rest_not_awarded
            ? `Awarded in part at ${money(t.value_awarded, t.currency)}. `
              + `The rest was not awarded${t.lost_to
                ? ` — it went to ${t.lost_to}` : ""}${t.lost_reason
                ? ` (${t.lost_reason})` : ""}.`
            : t.status === "AWARDED"
            ? `Awarded ${day(t.outcome_date)}${t.outcome_ref
                ? ` under ${t.outcome_ref}` : ""} at ${money(
                t.value_awarded, t.currency)}${t.awarded_project
                ? ` — project ${t.awarded_project}` : ""}.`
            : t.status === "LOST"
              ? `Lost ${day(t.outcome_date)}${t.lost_to
                  ? ` to ${t.lost_to}` : ""}${t.lost_reason
                  ? ` — ${t.lost_reason}` : ""}.`
              : t.status === "REPLACED"
                ? `Replaced ${day(t.outcome_date)}${t.lost_reason
                    ? ` — ${t.lost_reason}` : ""} What it issued stays `
                  + "here as the record of what the client was first sent."
                : `Withdrawn ${day(t.outcome_date)}${t.lost_reason
                    ? ` — ${t.lost_reason}` : ""}.`}
        </p>)}
    </>
  );
}

/* What an issued revision said, kept apart from the live bill (owner
 * 2026-12-03). A further price is worked on the same bill, so without the
 * copy the first offer could not be read back once the second was priced.
 * The files are the pack as it went; a copy taken later than the issue says
 * so, because the bill may have been touched in between. */
function Kept({ t, r }) {
  const [err, setErr] = useState(null);
  if (!r.issued) return <span style={{ color: "var(--muted)" }}>—</span>;
  const k = r.kept;
  if (!k) {
    return (
      <span style={{ color: "var(--muted)" }}
            title="This offer went out before copies were kept. One is taken when its next revision is opened, or when it is awarded.">
        not kept yet</span>);
  }
  const base = `/tenders/${t.id}/issues/${r.id}`;
  return (
    <span>
      {k.has_pdf
        ? <a href={`/api/v1${base}/pack.pdf`} target="_blank"
             rel="noreferrer">Pack (PDF)</a>
        : <span style={{ color: "var(--muted)" }}
                title="The bill, terms and totals were kept; the pack file was not.">
            {k.line_count} lines kept</span>}
      {k.has_xlsx && (
        <> · <a href="#" onClick={(e) => { e.preventDefault(); setErr(null);
               apiDownload(`${base}/pack.xlsx`)
                 .catch((x) => setErr(x.message)); }}>Excel</a></>)}
      {!k.at_issue && (
        <div style={{ fontSize: 11, color: "#7a5b12" }}
             title="This offer went out before copies were kept. The copy shows the bill as it stood on this date, which may differ from what was sent if the bill was edited in between.">
          as the bill stood on {day(k.frozen_at)}</div>)}
      {err && <div style={{ color: "#c0392b", fontSize: 11.5 }}>{err}</div>}
    </span>
  );
}

/* An offer of several BOQs (FOH, BOH, MEP): what each comes to, what it is
 * expected to cost and who priced it — so the approver can see where the
 * money and the margin sit (owner 2026-12-13). In the currency the bill is
 * priced in; the discount, provisional sums and GST are the whole offer's. */
function SnapshotBoqs({ rows, cur }) {
  const n = { textAlign: "right", fontVariantNumeric: "tabular-nums",
              whiteSpace: "nowrap", padding: "3px 8px" };
  const l = { textAlign: "left", padding: "3px 8px" };
  const total = rows.reduce((a, r) => a + Number(r.amount || 0), 0);
  return (
    <div style={{ marginTop: 10 }}>
      <div style={{ fontSize: 11, color: "var(--muted)",
                    textTransform: "uppercase", letterSpacing: 0.3 }}>
        BOQs in this offer · {cur}</div>
      <table style={{ borderCollapse: "collapse", fontSize: 12.5,
                      marginTop: 4 }}>
        <thead>
          <tr style={{ color: "var(--muted)", fontSize: 11.5 }}>
            <th style={l}>BOQ</th><th style={n}>Bills</th>
            <th style={n}>Amount</th><th style={n}>Share</th>
            <th style={n}>Est. cost</th><th style={n}>Markup</th>
            <th style={l}>Priced by</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} style={{ borderTop: "1px solid var(--sp-border, #d8e1e8)" }}>
              <td style={{ ...l, fontWeight: 600 }}>{r.name}</td>
              <td style={n}>{r.bills}</td>
              <td style={n}>{r.lines ? money(r.amount, cur) : "—"}</td>
              <td style={n}>{total > 0 && Number(r.amount)
                ? `${(Number(r.amount) / total * 100).toFixed(1)}%` : "—"}</td>
              <td style={n}
                  title={r.costed_lines < r.priced_lines
                    ? `${r.costed_lines} of ${r.priced_lines} lines costed` : ""}>
                {Number(r.estimated_cost) ? money(r.estimated_cost, cur) : "—"}
                {r.costed_lines < r.priced_lines ? " *" : ""}</td>
              <td style={{ ...n, fontWeight: 600,
                           color: r.markup_percent == null ? "var(--muted)"
                             : Number(r.markup_percent) < 0 ? "#c0392b"
                             : Number(r.markup_percent) < 10 ? "#8a6d00"
                             : "#1a7f37" }}>
                {r.markup_percent == null ? "—"
                  : `${Number(r.markup_percent).toFixed(1)}%`}</td>
              <td style={l}>
                {r.assigned_to || "—"}{" "}
                {!r.lines ? <Chip tone="alert">Empty</Chip>
                  : r.priced ? <Chip tone="ok">Priced</Chip>
                  : <Chip tone="info">Being priced</Chip>}</td>
            </tr>))}
        </tbody>
      </table>
    </div>);
}

/* The one-screen picture the Director and the signatory review before
 * approving: what is offered, what it is expected to cost (from the bill's
 * Cost column), the markup, the money the client sees, the terms, and how
 * complete the tender file is (owner 2026-09-17). Cost never prints. */
function Snapshot({ t, can, act, busy }) {
  const s = t.snapshot;
  const [note, setNote] = useState(t.cost_note || "");
  useEffect(() => setNote(t.cost_note || ""), [t.cost_note]);
  if (!s) return null;
  const cur = t.currency;
  const m = (v) => (v == null ? "—" : money(v, cur));
  // An MVR offer priced in USD: the offer and what the client pays are
  // rufiyaa; the cost, the markup and the labour are the dollar side.
  const dual = !!s.dual;
  const c = (v) => (v == null ? "—" : money(v, dual ? "USD" : cur));
  const rateText = dual ? `at ${Number(s.offer_rate).toFixed(2)} MVR per USD` : "";
  const cell = (label, value, extra) => (
    <div style={{ minWidth: 130 }}>
      <div style={{ fontSize: 11, color: "var(--muted)",
                    textTransform: "uppercase", letterSpacing: 0.3 }}>{label}</div>
      <div style={{ fontSize: 14, fontWeight: 600,
                    fontVariantNumeric: "tabular-nums" }}>{value}</div>
      {extra && <div style={{ fontSize: 11, color: "var(--muted)" }}>{extra}</div>}
    </div>);
  const partial = s.costed_lines < s.priced_lines;
  const noCost = s.priced_lines > 0 && s.costed_lines === 0;
  const mkTone = s.markup_percent == null ? "var(--muted)"
    : Number(s.markup_percent) < 0 ? "#c0392b"
    : Number(s.markup_percent) < 10 ? "#8a6d00" : "#1a7f37";
  return (
    <div style={{ border: "1px solid var(--sp-border, #d8e1e8)", borderRadius: 8,
                  padding: 12, background: "#fbfcfd" }}>
      <div style={{ display: "flex", gap: 10, alignItems: "baseline",
                    flexWrap: "wrap" }}>
        <h4 style={{ margin: 0, fontSize: 13.5, color: "var(--sp-navy)" }}>
          Offer snapshot</h4>
        <span style={{ fontSize: 11.5, color: "var(--muted)" }}>
          {s.rev_label || "R0"} · internal — the cost side never prints</span>
        {noCost && <Chip tone="alert">no cost worked on the bill</Chip>}
        {partial && !noCost && (
          <Chip tone="warn">{s.costed_lines} of {s.priced_lines} lines costed</Chip>)}
      </div>
      <div style={{ display: "flex", gap: 22, flexWrap: "wrap", marginTop: 10 }}>
        {cell("Offer value", m(s.offer_value),
              [dual && s.offer_value_usd != null
                 ? `${c(s.offer_value_usd)} ${rateText}` : null,
               s.bill_matches_offer ? null : `bill total ${m(s.bill_total)}`]
                .filter(Boolean).join(" · ") || null)}
        {cell("Estimated cost", s.estimated_cost > 0 || s.costed_lines
              ? c(s.estimated_cost) : "—")}
        <div style={{ minWidth: 150 }}>
          <div style={{ fontSize: 11, color: "var(--muted)",
                        textTransform: "uppercase", letterSpacing: 0.3 }}>Markup</div>
          <div style={{ fontSize: 14, fontWeight: 700, color: mkTone,
                        fontVariantNumeric: "tabular-nums" }}>
            {s.markup_percent == null ? "—"
              : `${Number(s.markup_percent).toFixed(1)}% on cost`}</div>
          <div style={{ fontSize: 11, color: "var(--muted)" }}>
            {s.markup == null ? "" : `${c(s.markup)} · ${Number(s.margin_percent).toFixed(1)}% margin on offer`}
            {dual && s.markup != null ? " · on the USD price" : ""}</div>
        </div>
        {cell("Client pays", m(s.grand_total),
              `${Number(s.discount) ? `less ${s.discount_label} ${m(s.discount)} · ` : ""}`
              + `${Number(s.provisional) ? `provisional ${m(s.provisional)} · ` : ""}`
              + `GST ${Number(s.gst_percent)}% ${m(s.gst)}`
              + `${dual && s.grand_total_usd != null ? ` · ${c(s.grand_total_usd)}` : ""}`)}
        {cell("Programme", s.duration_days ? `${s.duration_days} days` : "—",
              `validity ${s.validity_days || 30} days${s.due_date ? ` · due ${day(s.due_date)}` : ""}`)}
        {s.manpower && cell("Manpower",
              s.manpower.average_men != null
                ? `~${Number(s.manpower.average_men).toFixed(1)} men avg`
                : Number(s.manpower.man_days) > 0 ? `${Number(s.manpower.man_days).toFixed(0)} man-days` : "—",
              `${Number(s.manpower.man_days).toFixed(0)} man-days at ${s.manpower.hours_per_day} h`
              + `${s.manpower.duration_days ? ` over ${s.manpower.duration_days} days` : " · set the programme"}`
              + ` · labour ${c(s.manpower.labour_cost)}`
              + `${s.estimated_cost > 0 && Number(s.manpower.labour_cost) > 0
                  ? ` (${(Number(s.manpower.labour_cost) / Number(s.estimated_cost) * 100).toFixed(0)}% of cost)` : ""}`
              + `${s.manpower.unmeasured_rows ? ` · ${s.manpower.unmeasured_rows} labour row(s) not in h/day` : ""}`)}
        {cell("Tender file", `${s.documents} doc${s.documents === 1 ? "" : "s"}`,
              `${s.visits_held} visit${s.visits_held === 1 ? "" : "s"} held`
              + `${s.visits_planned ? `, ${s.visits_planned} planned` : ""}`
              + ` · TQ ${s.queries_answered}/${s.queries_asked} answered`
              + `${s.digest_read ? " · pack read" : ""}`)}
      </div>
      {s.payment_terms && (
        <div style={{ fontSize: 12, marginTop: 8 }}>
          <span style={{ color: "var(--muted)" }}>Payment terms: </span>
          {s.payment_terms}</div>)}
      {s.packages?.length > 0 && (
        <SnapshotBoqs rows={s.packages} cur={s.cost_currency || cur} />)}
      {s.ve && <VeSnapshot v={s.ve} cur={cur} />}
      {can && t.status === "DRAFT" && s.priced_lines > s.costed_lines && (
        <BackCost t={t} act={act} busy={busy} left={s.priced_lines - s.costed_lines} />)}
      <div style={{ marginTop: 8 }}>
        <div style={{ fontSize: 11, color: "var(--muted)",
                      textTransform: "uppercase", letterSpacing: 0.3 }}>
          Basis of the estimate</div>
        {can && t.status === "DRAFT" ? (
          <textarea rows={2} value={note}
                    placeholder="Where the costs came from, what is assumed, what is at risk — for the Director and the signatory"
                    onChange={(e) => setNote(e.target.value)}
                    onBlur={() => note !== (t.cost_note || "")
                      && api(`/tenders/${t.id}`, { method: "PATCH",
                                                   body: { cost_note: note } })
                        .catch(() => {})}
                    style={{ ...inputStyle, width: "100%", fontFamily: "inherit",
                             marginTop: 3 }} disabled={busy} />
        ) : (
          <div style={{ fontSize: 12.5, whiteSpace: "pre-line" }}>
            {t.cost_note || <span style={{ color: "var(--muted)" }}>—</span>}</div>)}
      </div>
    </div>
  );
}


/* A value-engineering revision, for whoever approves it (owner 2026-12-03):
 * every option with its saving to the client and what it does to our margin,
 * and the margin if the client takes everything offered. The final offer
 * says the options were already approved on the proposal. Internal. */
function VeSnapshot({ v, cur }) {
  const c = v.recon, hs = v.house;
  const n = (x) => (x == null ? "—" : Number(x).toLocaleString(undefined,
    { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
  const pct = (x) => (x?.margin_percent == null ? "—"
    : `${Number(x.margin_percent).toFixed(1)}%`);
  const state = (o) => (o.mode === "INCLUDED" ? "In the price"
    : o.decision === "ACCEPTED" ? "Accepted"
    : o.decision === "DECLINED" ? "Declined" : "Client to choose");
  return (
    <div style={{ marginTop: 10, paddingTop: 8,
                  borderTop: "1px solid var(--sp-border, #d8e1e8)" }}>
      <div style={{ fontSize: 12.5, fontWeight: 600,
                    color: "var(--sp-navy)" }}>
        Value engineering — round {v.round}
        <span style={{ fontWeight: 400, color: "var(--muted)" }}>
          {" "}· {v.role === "FINAL"
            ? `the final offer on what the client took from ${v.proposal_rev}`
            : `the proposal on offer ${v.base_rev}`}</span></div>
      {v.role === "FINAL" && (
        <div style={{ fontSize: 12, marginTop: 3 }}>
          The options below were approved when {v.proposal_rev} went out
          {v.proposal_approved_by
            ? ` (reviewed by ${v.proposal_reviewed_by || "—"}, cleared by ${v.proposal_approved_by})`
            : ""}. What is new here is which of them the client accepted.
        </div>)}
      <div style={{ fontSize: 12.5, marginTop: 4 }}>
        {cur} {n(c.base_total)} on {c.base_rev}
        {Number(c.included) ? ` − ${n(c.included)} included` : ""}
        {c.final && Number(c.accepted) ? ` − ${n(c.accepted)} accepted` : ""}
        {Number(c.other) ? ` ${Number(c.other) < 0 ? "−" : "+"} ${n(Math.abs(c.other))} other changes` : ""}
        {" "}= <b>{n(c.total_now)}</b>
        {!c.final && Number(c.offered)
          ? ` · a further ${n(c.offered)} offered for choice (${n(c.if_all)} if all taken)`
          : ""}</div>
      {hs && (
        <div style={{ fontSize: 12.5, marginTop: 2 }}>
          Margin on price: {pct(hs.before)} before → <b>{pct(hs.now)}</b> now
          {hs.if_all ? ` → ${pct(hs.if_all)} if the client takes every option` : ""}
          <span style={{ color: "var(--muted)" }}> · {hs.currency}</span></div>)}
      <table style={{ borderCollapse: "collapse", fontSize: 12.5,
                      width: "100%", marginTop: 6 }}>
        <thead><tr>
          <th style={th}>Option</th><th style={th} />
          <th style={{ ...th, textAlign: "right" }}>Saving to client</th>
          <th style={{ ...th, textAlign: "right" }}>Our cost down</th>
          <th style={{ ...th, textAlign: "right" }}>Margin given up</th>
          <th style={th}>Figures from</th>
        </tr></thead>
        <tbody>
          {v.options.map((o) => (
            <tr key={o.label}>
              <td style={td}><span style={{ fontFamily: "var(--font-mono)" }}>
                {o.label}</span> {o.title}
                {o.implication && (
                  <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
                    Client gives up: {o.implication}</div>)}</td>
              <td style={{ ...td, whiteSpace: "nowrap" }}>{state(o)}</td>
              <td style={{ ...td, textAlign: "right" }}>{n(o.saving)}</td>
              <td style={{ ...td, textAlign: "right" }}>{n(o.cost_saving)}</td>
              <td style={{ ...td, textAlign: "right" }}>{n(o.margin_given)}</td>
              <td style={{ ...td, fontSize: 11.5 }}>
                {[o.quote && `quote ${o.quote}`, o.evidence]
                  .filter(Boolean).join(" · ") || "—"}</td>
            </tr>))}
        </tbody>
      </table>
    </div>
  );
}


/* A bill priced outside Planet: state the markup and the cost of every
 * uncosted line is worked back from its rate — cost = rate ÷ (1 + markup) —
 * instead of typing a cost on each (owner 2026-10-27). Rates stay as priced. */
function BackCost({ act, busy, left }) {
  const [m, setM] = useState("");
  const [lm, setLm] = useState("");
  return (
    <div style={{ marginTop: 10, padding: "8px 10px", border: "1px dashed #c9a227",
                  borderRadius: 6, background: "#fffbea", fontSize: 12.5 }}>
      <b>Priced outside Planet?</b>{" "}
      <span style={{ color: "var(--muted)" }}>
        Give the markup and the cost of the {left} uncosted line{left === 1 ? "" : "s"} is
        worked back from the rates. The rates do not change.</span>
      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginTop: 6 }}>
        <label>Markup %{" "}
          <input value={m} onChange={(e) => setM(e.target.value)} inputMode="decimal"
                 placeholder="20" style={{ ...inputStyle, width: 70 }} /></label>
        <label>Labour markup %{" "}
          <input value={lm} onChange={(e) => setLm(e.target.value)} inputMode="decimal"
                 placeholder="same" style={{ ...inputStyle, width: 70 }} /></label>
        <Btn disabled={busy || !m.trim()}
             onClick={() => act("back-cost", { markup_percent: m, labour_markup_percent: lm })}>
          Work out the costs</Btn>
      </div>
    </div>
  );
}

/* The awards made out of this offer (owner 2026-12-13). An offer of several
 * BOQs is awarded "packagewise like FOH or BOH or MEP or all together", so
 * it can be behind several projects: each award is listed with the BOQs it
 * took, the letter it came under and the project it made. Shown once there
 * is more to say than the one line an award of everything always had. */
function Awards({ t }) {
  const rows = t.awards || [];
  const left = t.award_boqs || [];
  if (!rows.length || (rows.length === 1 && rows[0].whole
                       && !rows[0].boqs.length)) return null;
  const cur = t.currency;
  const n = { ...td, textAlign: "right", fontVariantNumeric: "tabular-nums",
              whiteSpace: "nowrap" };
  return (
    <div style={{ marginTop: 12 }}>
      <h4 style={{ margin: "0 0 4px", fontSize: 13.5,
                   color: "var(--sp-navy)" }}>Awards</h4>
      <table style={{ width: "100%", borderCollapse: "collapse",
                      fontSize: 13 }}>
        <thead><tr>
          <th style={th}>Awarded</th><th style={th}>BOQs</th>
          <th style={th}>Their reference</th>
          <th style={{ ...th, textAlign: "right" }}>Offered at</th>
          <th style={{ ...th, textAlign: "right" }}>Awarded at</th>
          <th style={th}>Project</th>
        </tr></thead>
        <tbody>
          {rows.map((a) => (
            <tr key={a.id}>
              <td style={{ ...td, whiteSpace: "nowrap" }}>
                {day(a.award_date)}
                <div style={{ fontSize: 11, color: "var(--muted)" }}>
                  {a.rev_label}{a.by ? ` · ${a.by}` : ""}</div></td>
              <td style={{ ...td, fontWeight: 600 }}>
                {a.boqs.length ? a.boqs.join(", ") : "The whole offer"}</td>
              <td style={td}>{a.loa_ref || "—"}</td>
              <td style={n}>{money(a.offered, cur)}
                {Number(a.discount_share) > 0 && (
                  <div style={{ fontSize: 11, color: "var(--muted)" }}
                       title="Its share, by value, of the discount on the whole offer — taken off what is left on this tender">
                    discount share {money(a.discount_share, cur)}</div>)}</td>
              <td style={{ ...n, fontWeight: 600 }}>
                {money(a.value_awarded, cur)}</td>
              <td style={td}>
                <span style={{ fontFamily: "var(--font-mono)" }}>
                  {a.project}</span>
                <div style={{ fontSize: 11, color: "var(--muted)" }}>
                  {a.project_title}</div></td>
            </tr>))}
          {left.length > 0 && (
            <tr>
              <td style={{ ...td, color: "var(--muted)" }}>
                {t.rest_not_awarded ? "Not awarded" : "With the client"}</td>
              <td style={td}>{left.map((b) => b.name).join(", ")}</td>
              <td style={td} />
              <td style={n}>{money(t.award_boqs_total, cur)}</td>
              <td style={n}>—</td>
              <td style={td} />
            </tr>)}
        </tbody>
      </table>
    </div>);
}

/* Recording what the client decided on an offer of several BOQs. The client
 * awards FOH, BOH or MEP on their own, or all together (owner 2026-12-13):
 * tick the BOQs this letter of award covers. They make ONE project, and its
 * bill is their lines; the rest stays here until it is awarded too, or is
 * recorded as not awarded. Every BOQ is ticked to start with, because an
 * award of the whole offer is still the usual one. */
function AwardByBoq({ t, busy, act }) {
  const boqs = t.award_boqs || [];
  const part = (t.awards || []).length > 0;
  const [picked, setPicked] = useState(() => boqs.map((b) => b.id));
  const [code, setCode] = useState("");
  const [title, setTitle] = useState("");
  const [loa, setLoa] = useState("");
  const [on, setOn] = useState("");
  const [value, setValue] = useState("");
  const [why, setWhy] = useState("");
  const [losing, setLosing] = useState(false);
  const ids = boqs.map((b) => b.id).join(",");
  // the list changes after each award: start again from what is left
  useEffect(() => { setPicked(boqs.map((b) => b.id)); setCode("");
                    setTitle(""); setLoa(""); setOn(""); setValue(""); },
            [ids]);   // eslint-disable-line react-hooks/exhaustive-deps
  const chosen = boqs.filter((b) => picked.includes(b.id));
  const all = chosen.length === boqs.length;
  const sum = chosen.reduce((a, b) => a + Number(b.amount || 0), 0);
  // The sum offered is the sum after the discount: an award of some of the
  // BOQs carries its share of the discount, by value, as the server works it.
  const onOffer = boqs.reduce((a, b) => a + Number(b.amount || 0), 0);
  const discount = Number(t.discount_amount || 0);
  const share = all ? discount
    : onOffer > 0 ? Math.round(discount * sum / onOffer * 100) / 100 : 0;
  const names = chosen.map((b) => b.name);
  const said = names.length > 1
    ? `${names.slice(0, -1).join(", ")} and ${names.slice(-1)}` : names[0];
  const autoTitle = (all && !part) ? t.title : `${t.title} — ${said || ""}`;
  const toggle = (id) => setPicked((p) => (p.includes(id)
    ? p.filter((x) => x !== id) : [...p, id]));
  const empty = chosen.find((b) => !b.lines);
  return (
    <div style={{ border: "1px solid var(--sp-border, #d8e1e8)",
                  borderRadius: 8, padding: 12 }}>
      <div style={{ fontWeight: 700, fontSize: 13.5,
                    color: "var(--sp-navy)" }}>
        {part ? "What the client decided on the rest"
          : "What the client decided"}</div>
      <p style={{ fontSize: 12.5, color: "var(--muted)", margin: "3px 0 8px" }}>
        Tick the BOQs this award covers. They become one project with its
        own contract sum and claims; any BOQ left unticked stays on this
        tender, still with the client.</p>
      <table style={{ borderCollapse: "collapse", fontSize: 13 }}>
        <tbody>
          {boqs.map((b) => (
            <tr key={b.id}>
              <td style={{ padding: "3px 10px 3px 0" }}>
                <label style={{ display: "flex", gap: 7, alignItems: "center",
                                cursor: "pointer", fontWeight: 600 }}>
                  <input type="checkbox" checked={picked.includes(b.id)}
                         disabled={busy} onChange={() => toggle(b.id)} />
                  {b.name}</label></td>
              <td style={{ padding: "3px 10px", color: "var(--muted)",
                           fontSize: 12 }}>
                {b.lines ? `${b.bills} bill${b.bills === 1 ? "" : "s"} · ${b.lines} lines`
                  : "nothing priced in it"}</td>
              <td style={{ padding: "3px 0 3px 10px", textAlign: "right",
                           fontVariantNumeric: "tabular-nums" }}>
                {b.lines ? money(b.amount, t.currency) : "—"}</td>
            </tr>))}
          <tr style={{ borderTop: "1px solid var(--sp-border, #d8e1e8)" }}>
            <td style={{ padding: "4px 10px 3px 0", fontSize: 12.5 }}>
              {chosen.length ? (all ? "All of them" : `${chosen.length} of ${boqs.length}`)
                : "None ticked"}</td>
            <td />
            <td style={{ padding: "4px 0 3px 10px", textAlign: "right",
                         fontWeight: 700, fontVariantNumeric: "tabular-nums" }}>
              {money(sum, t.currency)}</td>
          </tr>
        </tbody>
      </table>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 10,
                    alignItems: "flex-end" }}>
        <label style={{ fontSize: 11.5, color: "var(--muted)" }}>
          New project code<br />
          <input value={code} onChange={(e) => setCode(e.target.value)}
                 maxLength={12} placeholder="e.g. SFR FOH"
                 style={{ ...inputStyle, width: 130 }} /></label>
        <label style={{ fontSize: 11.5, color: "var(--muted)",
                        flex: "1 1 240px" }}>
          Project title<br />
          <input value={title} onChange={(e) => setTitle(e.target.value)}
                 placeholder={autoTitle}
                 style={{ ...inputStyle, width: "100%" }} /></label>
        <label style={{ fontSize: 11.5, color: "var(--muted)" }}>
          Their reference (LOA no.)<br />
          <input value={loa} onChange={(e) => setLoa(e.target.value)}
                 style={{ ...inputStyle, width: 160 }} /></label>
        <label style={{ fontSize: 11.5, color: "var(--muted)" }}>
          Date of award<br />
          <input type="date" value={on} onChange={(e) => setOn(e.target.value)}
                 style={{ ...inputStyle, width: 140 }} /></label>
        <label style={{ fontSize: 11.5, color: "var(--muted)" }}>
          Sum awarded ({t.currency})<br />
          <input value={value} onChange={(e) => setValue(e.target.value)}
                 inputMode="decimal"
                 placeholder={sum ? (sum - share).toFixed(2) : "as offered"}
                 title="Leave empty where it is awarded at the sum offered"
                 style={{ ...inputStyle, width: 140, textAlign: "right" }} />
        </label>
      </div>
      {Number(t.discount_amount) > 0 && !all && chosen.length > 0 && (
        <p style={{ fontSize: 12, color: "#7a5b12", margin: "6px 0 0" }}>
          The offer carries a discount of {money(t.discount_amount, t.currency)}{" "}
          on the whole. This award takes its share of it by value —{" "}
          {money(share.toFixed(2), t.currency)} — so at the sum offered it
          is {money((sum - share).toFixed(2), t.currency)}; the rest of the
          discount stays with what is left here. Enter the sum on the letter
          of award if it differs.</p>)}
      {empty && !all && (
        <p style={{ fontSize: 12, color: "#c0392b", margin: "6px 0 0" }}>
          {empty.name} has nothing priced in it — untick it.</p>)}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 10,
                    alignItems: "center" }}>
        <Btn disabled={busy || !code.trim() || !chosen.length
                       || (!!empty && !all)}
             onClick={() => act("awarded", {
               packages: all ? [] : picked, project_code: code.trim(),
               project_title: title.trim(), outcome_ref: loa.trim(),
               ...(on ? { outcome_date: on } : {}),
               ...(value.trim() ? { value_awarded: value.trim() } : {}) })}>
          {all ? (part ? "Award the rest" : "Award all together")
            : `Award ${said || "…"}`}</Btn>
        {!all && chosen.length > 0 && (
          <span style={{ fontSize: 12, color: "var(--muted)" }}>
            {boqs.filter((b) => !picked.includes(b.id)).map((b) => b.name)
              .join(", ")} will stay on this tender.</span>)}
        <span style={{ marginLeft: "auto" }}>
          <Btn variant="secondary" disabled={busy}
               onClick={() => setLosing((v) => !v)}>
            {part ? "The rest was not awarded…" : "Lost…"}</Btn></span>
      </div>
      {losing && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                      marginTop: 8, alignItems: "center" }}>
          <input autoFocus value={why} onChange={(e) => setWhy(e.target.value)}
                 placeholder={part ? "Why was the rest not awarded?" : "Why lost?"}
                 style={{ ...inputStyle, flex: "1 1 240px" }} />
          <Btn variant="secondary" disabled={busy}
               onClick={() => act("lost", { lost_reason: why })}>
            {part ? "Close the tender — the rest was not awarded"
              : "Record as lost"}</Btn>
        </div>)}
    </div>
  );
}

/* Awarding creates the project, so it asks for the code the register will
   read by (SOUT JT, NORTH JT) rather than inventing a serial. */
function Outcome({ t, busy, act, refText, setRef, note, setNote }) {
  const [code, setCode] = useState("");
  return (
    <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                  alignItems: "center" }}>
      <input placeholder="Their reference (LOA no.)" value={refText}
             onChange={(e) => setRef(e.target.value)}
             style={{ ...inputStyle, width: 180 }} />
      <input placeholder="New project code" value={code}
             onChange={(e) => setCode(e.target.value)}
             style={{ ...inputStyle, width: 150 }} />
      <Btn disabled={busy || !code.trim()}
           onClick={() => act("awarded", { outcome_ref: refText,
                                           project_code: code })}>
        Awarded</Btn>
      <Btn variant="secondary" disabled={busy}
           onClick={() => act("lost", { lost_reason: note })}>Lost</Btn>
      <input placeholder="Why lost?" value={note}
             onChange={(e) => setNote(e.target.value)}
             style={{ ...inputStyle, flex: "1 1 160px" }} />
    </div>
  );
}

/* A site visit and a tender meeting are the same shape: put in the diary
 * with a team going, then written up afterwards. A visit's write-up is notes
 * and photos; a meeting's is what was discussed and who from the client was
 * in the room (owner 2026-09-09).
 */
function Visits({ t, can, busy, act, onChanged }) {
  const [add, setAdd] = useState({ kind: "VISIT", scheduled_on: "",
                                   attendees: "", client_attendees: "",
                                   location: "" });
  const [writing, setWriting] = useState(null);
  const [up, setUp] = useState({ held_on: "", attendees: "",
                                 client_attendees: "", notes: "" });
  const [err, setErr] = useState(null);
  const fileRef = useRef(null);
  const [forEvent, setForEvent] = useState(null);

  async function addPhoto(file) {
    if (!file || !forEvent) return;
    setErr(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      onChanged(await apiUpload(`/tenders/${t.id}/events/${forEvent}/photo`,
                                fd));
    } catch (e) { setErr(e.message); }
    finally { if (fileRef.current) fileRef.current.value = ""; }
  }

  return (
    <div>
      <h4 style={{ margin: "0 0 4px", fontSize: 13.5,
                   color: "var(--sp-navy)" }}>Visits &amp; meetings</h4>
      <p style={{ fontSize: 12.5, color: "var(--muted)", margin: "0 0 8px" }}>
        What the estimator saw and what was agreed in the room — access,
        existing conditions, what the drawings do not show. Pricing rests on
        it as much as on the documents.
      </p>
      {err && <p style={{ color: "#c0392b", fontSize: 13 }}>{err}</p>}
      {(t.events || []).length === 0 && (
        <p style={{ fontSize: 12.5, color: "var(--muted)", margin: 0 }}>
          Nothing scheduled yet.</p>)}

      {(t.events || []).map((e) => (
        <div key={e.id} style={{ borderTop: "1px solid var(--sp-border)",
                                 padding: "8px 0", fontSize: 13 }}>
          <div style={{ display: "flex", gap: 8, alignItems: "baseline",
                        flexWrap: "wrap" }}>
            <Chip tone={e.kind === "MEETING" ? "info" : "ok"}>
              {e.kind_label}</Chip>
            <strong>{day(e.held_on || e.scheduled_on)}</strong>
            {e.held
              ? <Chip tone="ok">written up</Chip>
              : <Chip tone="warn">scheduled</Chip>}
            {e.location && <span style={{ color: "var(--muted)" }}>
              {e.location}</span>}
          </div>
          {(e.attendees || e.client_attendees) && (
            <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 2 }}>
              {e.attendees && <>Us: {e.attendees}</>}
              {e.attendees && e.client_attendees ? " · " : ""}
              {e.client_attendees && <>Client: {e.client_attendees}</>}
            </div>)}
          {e.notes && (
            <ul style={{ margin: "4px 0 0", paddingLeft: 18, lineHeight: 1.45 }}>
              {e.notes.split(/\r?\n/).map((l) => l.replace(/^\s*[-•*·]\s*/, "").trim())
                .filter(Boolean).map((l, i) => <li key={i}>{l}</li>)}
            </ul>)}

          {e.photos?.length > 0 && (
            <div style={{ display: "flex", gap: 6, marginTop: 6,
                          flexWrap: "wrap" }}>
              {e.photos.map((ph) => (
                <a key={ph.id} href={ph.url} target="_blank" rel="noreferrer">
                  <img src={ph.url} alt={ph.caption || ph.file_name}
                       style={{ height: 170, width: 226, objectFit: "cover",
                                borderRadius: 6,
                                border: "1px solid var(--sp-border)" }} />
                </a>))}
            </div>)}

          {can && (writing === e.id ? (
            <div style={{ display: "flex", gap: 6, marginTop: 6,
                          flexWrap: "wrap" }}>
              <input type="date" value={up.held_on}
                     onChange={(ev) => setUp({ ...up,
                       held_on: ev.target.value })} style={inputStyle} />
              <input placeholder="Our team" value={up.attendees}
                     onChange={(ev) => setUp({ ...up,
                       attendees: ev.target.value })}
                     style={{ ...inputStyle, width: 150 }} />
              <input placeholder="From the client"
                     value={up.client_attendees}
                     onChange={(ev) => setUp({ ...up,
                       client_attendees: ev.target.value })}
                     style={{ ...inputStyle, width: 150 }} />
              <textarea rows={5} value={up.notes}
                        placeholder={e.kind === "MEETING"
                          ? "One point per line — what was discussed and agreed"
                          : "One point per line — access, existing conditions, constraints, what the drawings do not show"}
                        onChange={(ev) => setUp({ ...up,
                          notes: ev.target.value })}
                        style={{ ...inputStyle, width: "100%",
                                 fontFamily: "inherit" }} />
              <Btn disabled={busy}
                   onClick={() => { act("event-record",
                     { event_id: e.id, ...up }); setWriting(null);
                     setUp({ held_on: "", attendees: "",
                             client_attendees: "", notes: "" }); }}>
                Save the write-up</Btn>
            </div>
          ) : (
            <div style={{ display: "flex", gap: 6, marginTop: 5 }}>
              <button style={{ ...ghostButton, padding: "1px 6px",
                               fontSize: 11 }}
                      onClick={() => { setWriting(e.id);
                        setUp({ held_on: e.held_on || e.scheduled_on || "",
                                attendees: e.attendees || "",
                                client_attendees: e.client_attendees || "",
                                notes: e.notes || "" }); }}>
                {e.held ? "Edit the write-up" : "Write it up"}</button>
              {e.held && (
                <button style={{ ...ghostButton, padding: "1px 6px",
                                 fontSize: 11 }}
                        onClick={() => { setForEvent(e.id);
                                         fileRef.current?.click(); }}>
                  ＋ Photo</button>)}
              {!e.held && (
                <button style={{ ...ghostButton, padding: "1px 6px",
                                 fontSize: 11, color: "#c0392b" }}
                        onClick={() => act("event-cancel",
                                          { event_id: e.id })}>
                  Cancel</button>)}
            </div>))}
        </div>))}

      <input ref={fileRef} type="file" accept="image/*"
             style={{ display: "none" }}
             onChange={(e) => addPhoto(e.target.files[0])} />

      {can && (
        <div style={{ display: "flex", gap: 6, marginTop: 12,
                      flexWrap: "wrap", alignItems: "flex-end" }}>
          <select value={add.kind}
                  onChange={(e) => setAdd({ ...add, kind: e.target.value })}
                  style={{ ...inputStyle, width: 140 }}>
            <option value="VISIT">Site visit</option>
            <option value="MEETING">Tender meeting</option>
          </select>
          <input type="date" value={add.scheduled_on}
                 onChange={(e) => setAdd({ ...add,
                   scheduled_on: e.target.value })} style={inputStyle} />
          <input placeholder="Our team going" value={add.attendees}
                 onChange={(e) => setAdd({ ...add,
                   attendees: e.target.value })}
                 style={{ ...inputStyle, width: 170 }} />
          <input placeholder="Where" value={add.location}
                 onChange={(e) => setAdd({ ...add,
                   location: e.target.value })}
                 style={{ ...inputStyle, width: 140 }} />
          <Btn variant="secondary" disabled={busy || !add.scheduled_on}
               onClick={() => { act("event", add);
                 setAdd({ kind: "VISIT", scheduled_on: "", attendees: "",
                          client_attendees: "", location: "" }); }}>
            Schedule</Btn>
        </div>)}
    </div>
  );
}

/* Tender Queries. NOT an RFI — that name is taken by the contract-stage
 * request for information and by the inspection request. A TQ carries several
 * numbered questions on one sheet, goes to the client under its own reference
 * in our format, and the answers come back against each question, because a
 * client commonly answers three of five (owner 2026-09-09).
 */
function Queries({ t, can, busy, act }) {
  const [openQ, setOpenQ] = useState(null);
  const [subject, setSubject] = useState("");
  const [q, setQ] = useState({ question: "", reference: "" });
  const [answering, setAnswering] = useState(null);
  const [ans, setAns] = useState("");
  const [xlsErr, setXlsErr] = useState(null);
  // A sheet that has not gone out — or has been taken back — can be put
  // right: a question reworded or removed, the subject changed, the whole
  // sheet deleted if the client never had it (owner 2026-12-10).
  const [editing, setEditing] = useState(null);     // question id
  const [edit, setEdit] = useState({ question: "", reference: "" });
  const [subjectOf, setSubjectOf] = useState(null); // sheet id
  const [subjectText, setSubjectText] = useState("");
  const link = { ...ghostButton, padding: "1px 6px", fontSize: 11 };

  function takeBack(qq) {
    const next = `Rev ${qq.revision + 1}`;
    if (!window.confirm(
      `${qq.ref} is with the client. Take it back to correct it?\n\n`
      + `When you issue it again it goes out as ${qq.ref} ${next}, so the `
      + "client can tell it from the one they already hold. Questions "
      + "they have answered keep their wording.")) return;
    act("query-take-back", { query_id: qq.id });
  }
  function removeQuestion(qq, it) {
    if (!window.confirm(`Remove question ${it.number} from ${qq.ref}? `
      + "The questions after it move up.")) return;
    act("query-question-remove", { query_id: qq.id, item_id: it.id });
  }
  function removeSheet(qq) {
    if (!window.confirm(`Delete ${qq.ref} and its `
      + `${plural((qq.items || []).length, "question")}? It has not been `
      + "sent to the client.")) return;
    act("query-remove", { query_id: qq.id });
  }

  return (
    <div>
      <h4 style={{ margin: "0 0 4px", fontSize: 13.5,
                   color: "var(--sp-navy)" }}>Tender queries</h4>
      <p style={{ fontSize: 12.5, color: "var(--muted)", margin: "0 0 8px" }}>
        Questions put to the client during the tender period, several to a
        sheet, issued under our own reference. Their answers are what explain
        why a later revision is priced differently.
      </p>
      {(t.queries || []).length === 0 && (
        <p style={{ fontSize: 12.5, color: "var(--muted)", margin: 0 }}>
          None raised.</p>)}
      {xlsErr && (
        <p style={{ color: "#c0392b", fontSize: 12.5, margin: "0 0 6px" }}>
          {xlsErr}</p>)}

      {(t.queries || []).map((qq) => (
        <div key={qq.id} style={{ borderTop: "1px solid var(--sp-border)",
                                  padding: "8px 0" }}>
          <div style={{ display: "flex", gap: 8, alignItems: "baseline",
                        flexWrap: "wrap" }}>
            <strong style={{ fontFamily: "var(--font-mono)" }}>
              {qq.cited_ref || qq.ref}</strong>
            {subjectOf === qq.id ? (
              <span style={{ display: "inline-flex", gap: 6,
                             flex: "1 1 220px" }}>
                <input value={subjectText} autoFocus
                       placeholder="What the sheet concerns"
                       onChange={(e) => setSubjectText(e.target.value)}
                       style={{ ...inputStyle, flex: 1 }} />
                <button style={link} disabled={busy}
                        onClick={() => { act("query-edit",
                          { query_id: qq.id, subject: subjectText });
                          setSubjectOf(null); }}>Save</button>
                <button style={link}
                        onClick={() => setSubjectOf(null)}>Cancel</button>
              </span>
            ) : (
              <>
                {qq.subject && <span>{qq.subject}</span>}
                {can && !qq.issued && (
                  <button style={link}
                          onClick={() => { setSubjectOf(qq.id);
                            setSubjectText(qq.subject || ""); }}>
                    {qq.subject ? "Edit subject" : "Add a subject"}</button>)}
              </>)}
            {qq.issued
              ? <Chip tone="ok">issued {day(qq.issued_at)}</Chip>
              : qq.sent_before
                ? <Chip tone="warn">taken back — being corrected</Chip>
                : <Chip tone="info">drafting</Chip>}
            <span style={{ fontSize: 12, color: "var(--muted)" }}>
              {qq.answered}/{(qq.items || []).length} answered</span>
            {qq.client_ref && (
              <span style={{ fontSize: 12, color: "var(--muted)" }}>
                their ref {qq.client_ref}</span>)}
            <span style={{ fontSize: 12, marginLeft: "auto", display: "flex",
                           gap: 10 }}>
              <a href={`/api/v1/tenders/${t.id}/queries/${qq.id}.pdf`}
                 target="_blank" rel="noreferrer">⬇ PDF</a>
              {/* for a client who would rather type the answers in */}
              {(qq.items || []).length > 0 && (
                <a href="#" onClick={(e) => { e.preventDefault();
                  setXlsErr(null);
                  apiDownload(`/tenders/${t.id}/queries/${qq.id}.xlsx`)
                    .catch((x) => setXlsErr(x.message)); }}>⬇ Excel</a>)}
            </span>
          </div>

          {(qq.items || []).map((it) => (
            <div key={it.id} style={{ marginTop: 5, paddingLeft: 10,
                                      borderLeft: "2px solid var(--sp-border)",
                                      fontSize: 13 }}>
              {editing === it.id ? (
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap",
                              alignItems: "flex-start" }}>
                  <strong style={{ paddingTop: 6 }}>{it.number}.</strong>
                  <textarea value={edit.question} autoFocus rows={2}
                            onChange={(e) => setEdit({ ...edit,
                              question: e.target.value })}
                            style={{ ...inputStyle, flex: "1 1 260px",
                                     resize: "vertical" }} />
                  <input value={edit.reference}
                         placeholder="Drawing / clause"
                         onChange={(e) => setEdit({ ...edit,
                           reference: e.target.value })}
                         style={{ ...inputStyle, width: 140 }} />
                  <Btn disabled={busy || !edit.question.trim()}
                       onClick={() => { act("query-question-edit",
                         { query_id: qq.id, item_id: it.id, ...edit });
                         setEditing(null); }}>Save</Btn>
                  <Btn variant="ghost" onClick={() => setEditing(null)}>
                    Cancel</Btn>
                </div>
              ) : (
                <div><strong>{it.number}.</strong> {it.question}
                  {it.reference && (
                    <span style={{ color: "var(--muted)", fontSize: 11.5 }}>
                      {" "}(ref {it.reference})</span>)}
                  {can && !qq.issued && !it.answer && (
                    <span style={{ marginLeft: 8, whiteSpace: "nowrap" }}>
                      <button style={link} disabled={busy}
                              onClick={() => { setEditing(it.id);
                                setEdit({ question: it.question,
                                          reference: it.reference || "" }); }}>
                        Edit</button>{" "}
                      <button style={{ ...link, color: "#a3271b" }}
                              disabled={busy}
                              onClick={() => removeQuestion(qq, it)}>
                        Remove</button>
                    </span>)}
                </div>)}
              {it.answer && answering !== it.id
                ? <div style={{ color: "var(--muted)", marginTop: 2 }}>
                    ↳ {it.answer} · {day(it.answered_on)}
                    {can && (
                      <button style={{ ...link, marginLeft: 8 }}
                              title="Correct what was typed for the client's answer"
                              onClick={() => { setAnswering(it.id);
                                setAns(it.answer); }}>
                        Correct the answer</button>)}
                  </div>
                : can && (answering === it.id ? (
                    <div style={{ display: "flex", gap: 6, marginTop: 4 }}>
                      <input value={ans} autoFocus
                             onChange={(e) => setAns(e.target.value)}
                             placeholder="What the client answered"
                             style={{ ...inputStyle, flex: "1 1 200px" }} />
                      <Btn disabled={busy || !ans.trim()}
                           onClick={() => { act("query-answer",
                             { query_id: qq.id, item_id: it.id,
                               answer: ans }); setAnswering(null);
                             setAns(""); }}>Save</Btn>
                      <Btn variant="ghost"
                           onClick={() => { setAnswering(null);
                             setAns(""); }}>Cancel</Btn>
                    </div>
                  ) : (
                    <button style={{ ...ghostButton, padding: "1px 6px",
                                     fontSize: 11, marginTop: 3 }}
                            onClick={() => setAnswering(it.id)}>
                      Record the answer</button>))}
            </div>))}

          {can && !qq.issued && (
            <div style={{ marginTop: 8, display: "flex", gap: 6,
                          flexWrap: "wrap" }}>
              <input placeholder="Another question" value={
                openQ === qq.id ? q.question : ""}
                     onChange={(e) => { setOpenQ(qq.id);
                       setQ({ ...q, question: e.target.value }); }}
                     style={{ ...inputStyle, flex: "1 1 220px" }} />
              <input placeholder="Drawing / clause" value={
                openQ === qq.id ? q.reference : ""}
                     onChange={(e) => { setOpenQ(qq.id);
                       setQ({ ...q, reference: e.target.value }); }}
                     style={{ ...inputStyle, width: 140 }} />
              <Btn variant="secondary"
                   disabled={busy || openQ !== qq.id || !q.question.trim()}
                   onClick={() => { act("query-question",
                     { query_id: qq.id, ...q });
                     setQ({ question: "", reference: "" }); }}>Add</Btn>
              <Btn disabled={busy || !(qq.items || []).length}
                   onClick={() => act("query-issue", { query_id: qq.id })}>
                {qq.sent_before
                  ? `Issue again as Rev ${qq.revision}`
                  : "Issue to the client"}</Btn>
              {!qq.sent_before && (
                <button style={{ ...ghostButton, color: "#a3271b" }}
                        disabled={busy} onClick={() => removeSheet(qq)}>
                  Delete this sheet</button>)}
            </div>)}
          {can && qq.issued && (
            <div style={{ marginTop: 8 }}>
              <button style={{ ...ghostButton, fontSize: 12 }}
                      disabled={busy} onClick={() => takeBack(qq)}
                      title={"Correct a question, remove one or add one, "
                             + "then issue the sheet again as a revision"}>
                ↩ Take back to edit</button>
            </div>)}
        </div>))}

      {can && (
        <div style={{ display: "flex", gap: 6, marginTop: 12,
                      flexWrap: "wrap" }}>
          <input placeholder="Subject of a new query sheet" value={subject}
                 onChange={(e) => setSubject(e.target.value)}
                 style={{ ...inputStyle, flex: "1 1 240px" }} />
          <Btn variant="secondary" disabled={busy}
               onClick={() => { act("query", { subject }); setSubject(""); }}>
            Start a query</Btn>
        </div>)}
    </div>
  );
}

/* Everything the enquiry arrived with and everything it produces. The
 * client's own bill is the one that matters: where we submit on their form
 * that file IS the submission, so the offer cannot be issued until it is
 * here (owner 2026-09-09).
 */
const DOC_KINDS = [
  ["TENDER_ENQUIRY", "Enquiry document"],
  ["TENDER_BILL", "Their bill (the form we submit on)"],
  ["TENDER_ADDENDUM", "Addendum / clarification"],
  ["TENDER_AWARD", "Award letter"],
  ["ENCLOSURE", "Other enclosure"],
];

/* The first read of the pack. Claude drafts, the QS reads; the candidate
 * queries only become a TQ when someone ticks them and raises it
 * (owner 2026-09-16). The read runs on the server in the background, so the
 * tab polls while it is RUNNING. */
function PackDigest({ t, can, onChanged }) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [picked, setPicked] = useState({});
  const [raised, setRaised] = useState(null);

  const load = () => { api(`/tenders/${t.id}/digest`).then(setData)
    .catch((e) => setErr(e.message)); };
  useEffect(load, [t.id]);
  const d = data?.digest;
  const running = d?.status === "RUNNING";
  useEffect(() => {
    if (!running) return undefined;
    const id = setInterval(load, 3000);
    return () => clearInterval(id);
  }, [running, t.id]);

  async function read() {
    setBusy(true); setErr(null); setRaised(null); setPicked({});
    try { setData({ ...data, digest: (await api(`/tenders/${t.id}/digest`,
                                                { method: "POST", body: {} }))
                                       .digest }); }
    catch (e) { setErr(e.message); }
    finally { setBusy(false); }
  }
  async function raise_() {
    const picks = Object.keys(picked).filter((k) => picked[k]).map(Number);
    setBusy(true); setErr(null);
    try {
      const r = await api(`/tenders/${t.id}/digest/raise-queries`,
                          { method: "POST", body: { picks } });
      onChanged(r.tender); setRaised(r.query_ref); setPicked({}); load();
    } catch (e) { setErr(e.message); }
    finally { setBusy(false); }
  }

  const est = data?.estimate;
  const res = d?.result;
  const h = { margin: "12px 0 4px", fontSize: 13, color: "var(--sp-navy)" };
  const src = (s) => s ? <span style={{ fontSize: 11, color: "var(--muted)",
                                        marginLeft: 6 }}>{s}</span> : null;
  const li = { fontSize: 12.5, margin: "2px 0" };
  const nPicked = Object.values(picked).filter(Boolean).length;

  return (
    <div>
      <h4 style={{ margin: "0 0 4px", fontSize: 13.5,
                   color: "var(--sp-navy)" }}>Pack digest</h4>
      <p style={{ fontSize: 12.5, color: "var(--muted)", margin: "0 0 8px" }}>
        A first read of every PDF and Excel file under Documents: what is
        asked for, when and how it is submitted, the commercial terms, the
        risks, and what is unclear enough to query. Drafted by the model;
        check it against the pack before relying on it.
      </p>
      {err && <div style={{ color: "#c0392b", fontSize: 12.5 }}>{err}</div>}

      {est && !running && can && (
        <div style={{ display: "flex", gap: 10, alignItems: "center",
                      flexWrap: "wrap", marginBottom: 8 }}>
          <Btn disabled={busy || !est.documents.length} onClick={read}>
            {d ? "Read the pack again" : "Read the pack"}</Btn>
          <span style={{ fontSize: 12, color: "var(--muted)" }}>
            {est.documents.length} document{est.documents.length === 1 ? "" : "s"}
            {" "}· about USD {est.approx_usd} on {est.model}
          </span>
        </div>)}
      {est?.skipped?.length > 0 && !running && (
        <div style={{ fontSize: 12, color: "#7a5b12", background: "#fff6e5",
                      border: "1px solid #f0d9a8", borderRadius: 6,
                      padding: "6px 10px", marginBottom: 8 }}>
          Not readable here:{" "}
          {est.skipped.map((s) => `${s.name} — ${s.why}`).join("; ")}
        </div>)}

      {running && (
        <p style={{ fontSize: 12.5 }}>
          Reading the pack… this takes a minute or two for a large one. The
          page updates by itself.</p>)}
      {d?.status === "FAILED" && (
        <p style={{ fontSize: 12.5, color: "#c0392b" }}>
          The read failed: {d.error}</p>)}

      {d && !running && (
        <div style={{ fontSize: 11.5, color: "var(--muted)", marginBottom: 6 }}>
          {d.status === "DONE" ? "Read" : "Attempted"} by {d.started_by}
          {d.finished_at ? ` · ${new Date(d.finished_at).toLocaleString()}` : ""}
          {" "}· {d.model}
          {d.cost_usd ? ` · USD ${Number(d.cost_usd).toFixed(2)}` : ""}
          {d.documents?.length
            ? ` · ${d.documents.map((x) => `${x.name} (${x.pages} p.)`).join(", ")}`
            : ""}
        </div>)}

      {res && (
        <div>
          <p style={{ fontSize: 13, margin: "6px 0" }}>{res.summary}</p>

          <h5 style={h}>Scope</h5>
          {res.scope.map((x, i) => <div key={i} style={li}>• {x.item}{src(x.source)}</div>)}

          <h5 style={h}>Key dates</h5>
          {res.key_dates.map((x, i) => (
            <div key={i} style={li}>• <strong>{x.label}:</strong> {x.as_written}
              {x.iso ? <span style={{ fontFamily: "var(--font-mono)", marginLeft: 6 }}>{x.iso}</span> : null}
              {src(x.source)}</div>))}

          <h5 style={h}>Submission</h5>
          <div style={li}>{res.submission.how}</div>
          {res.submission.deliverables.map((x, i) =>
            <div key={i} style={li}>• {x.item}{src(x.source)}</div>)}

          <h5 style={h}>Commercial terms</h5>
          {res.commercial.map((x, i) =>
            <div key={i} style={li}>• <strong>{x.topic}:</strong> {x.detail}{src(x.source)}</div>)}

          <h5 style={h}>Risks</h5>
          {res.risks.map((x, i) =>
            <div key={i} style={li}>• <strong>{x.risk}:</strong> {x.detail}{src(x.source)}</div>)}

          {res.documents_missing?.length > 0 && (
            <>
              <h5 style={h}>Referred to but not in the pack</h5>
              {res.documents_missing.map((x, i) => <div key={i} style={li}>• {x}</div>)}
            </>)}

          <h5 style={h}>Candidate queries</h5>
          {res.queries.length === 0 && (
            <div style={li}>None suggested.</div>)}
          {res.queries.map((x, i) => (
            <label key={i} style={{ ...li, display: "flex", gap: 8,
                                    alignItems: "flex-start" }}>
              {can && <input type="checkbox" checked={!!picked[i]}
                             onChange={(e) => setPicked({ ...picked,
                                                          [i]: e.target.checked })} />}
              <span>{x.question}
                <span style={{ fontSize: 11, color: "var(--muted)", marginLeft: 6 }}>
                  {x.reference}{x.why ? ` · ${x.why}` : ""}</span></span>
            </label>))}
          {can && res.queries.length > 0 && (
            <div style={{ display: "flex", gap: 10, alignItems: "center",
                          marginTop: 8 }}>
              <Btn disabled={busy || !nPicked} onClick={raise_}>
                Raise {nPicked || ""} as a tender query</Btn>
              {d.raised_query_ref && (
                <span style={{ fontSize: 12, color: "var(--muted)" }}>
                  On sheet {d.raised_query_ref} — finish it under Queries (TQ)
                </span>)}
              {raised && <Chip tone="ok">added to {raised}</Chip>}
            </div>)}
        </div>)}
    </div>
  );
}


/* Supplier quotations behind the price. Filed here or from a line's
 * working, cited by working rows, and handed to the project with the bill
 * on award, where the procurement schedule reads them (owner 2026-09-17).
 * Never part of the client's pack. */
export function QuoteForm({ tenderId, onDone, compact }) {
  const [f, setF] = useState({ supplier: "", reference: "", quote_date: "",
                               valid_until: "", currency: "", notes: "",
                               url: "" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const fileRef = useRef(null);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  async function save() {
    setBusy(true); setErr(null);
    try {
      const fd = new FormData();
      Object.entries(f).forEach(([k, v]) => v && fd.append(k, v));
      const file = fileRef.current?.files?.[0];
      if (file) fd.append("file", file);
      const r = await apiUpload(`/tenders/${tenderId}/quotes`, fd);
      onDone(r);
    } catch (e) { setErr(e.message); }
    finally { setBusy(false); }
  }
  const w = compact ? 130 : 170;
  return (
    <div style={{ display: "flex", gap: 6, flexWrap: "wrap",
                  alignItems: "center" }}>
      <input value={f.supplier} onChange={set("supplier")} placeholder="Supplier"
             style={{ ...inputStyle, width: w }} />
      <input value={f.reference} onChange={set("reference")} placeholder="Their ref"
             style={{ ...inputStyle, width: 110 }} />
      <input type="date" value={f.quote_date} onChange={set("quote_date")}
             title="Quote date" style={{ ...inputStyle, width: 140 }} />
      <input type="date" value={f.valid_until} onChange={set("valid_until")}
             title="Valid until" style={{ ...inputStyle, width: 140 }} />
      <input value={f.currency} onChange={set("currency")} placeholder="USD"
             style={{ ...inputStyle, width: 60 }} />
      <input value={f.notes} onChange={set("notes")}
             placeholder="What it covers, exclusions"
             style={{ ...inputStyle, flex: "1 1 180px" }} />
      <input ref={fileRef} type="file" style={{ fontSize: 12 }} />
      <input value={f.url} onChange={set("url")} placeholder="or a link (https://…)"
             style={{ ...inputStyle, width: w }} />
      <Btn disabled={busy || !f.supplier.trim()} onClick={save}>
        {busy ? "Filing…" : "File quote"}</Btn>
      {err && <span style={{ color: "#c0392b", fontSize: 12 }}>{err}</span>}
    </div>
  );
}

function Quotes({ t, can, onChanged }) {
  const [err, setErr] = useState(null);
  const quotes = t.quotes || [];
  async function remove(q) {
    if (!window.confirm(`Remove ${q.supplier}'s quote?`)) return;
    setErr(null);
    try { onChanged(await api(`/tenders/${t.id}/quotes/${q.id}`,
                              { method: "DELETE" })); }
    catch (e) { setErr(e.message); }
  }
  return (
    <div>
      <h4 style={{ margin: "0 0 4px", fontSize: 13.5,
                   color: "var(--sp-navy)" }}>Supplier quotes</h4>
      <p style={{ fontSize: 12.5, color: "var(--muted)", margin: "0 0 8px" }}>
        The quotations behind the rates. Cite them from a line's working so
        the evidence is one click from the price. They go to the project with
        the bill when the tender is won, and never form part of the client's
        pack.
      </p>
      {err && <div style={{ color: "#c0392b", fontSize: 12.5 }}>{err}</div>}
      {quotes.length === 0 && (
        <p style={{ fontSize: 12.5, color: "var(--muted)", margin: 0 }}>
          None filed yet.</p>)}
      {quotes.length > 0 && (
        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
          <thead><tr>
            <th style={th}>Supplier</th><th style={th}>Their ref</th>
            <th style={th}>Dated</th><th style={th}>Valid until</th>
            <th style={th}>Quote</th><th style={th}>Used on</th>
            <th style={th}>Notes</th><th style={th} />
          </tr></thead>
          <tbody>
            {quotes.map((q) => (
              <tr key={q.id}>
                <td style={{ ...td, fontWeight: 600 }}>{q.supplier}
                  {q.currency && <span style={{ fontSize: 11, color: "var(--muted)",
                                                marginLeft: 6 }}>{q.currency}</span>}</td>
                <td style={td}>{q.reference || "—"}</td>
                <td style={td}>{q.quote_date ? day(q.quote_date) : "—"}</td>
                <td style={td}>{q.valid_until ? day(q.valid_until) : "—"}
                  {q.expired && <> <Chip tone="alert">expired</Chip></>}</td>
                <td style={td}>
                  {q.url ? <a href={q.url} target="_blank" rel="noreferrer">
                    {q.is_link ? "🔗 " : "📄 "}{q.file_name}</a> : "—"}</td>
                <td style={{ ...td, fontSize: 12 }}>
                  {q.used_on?.length ? q.used_on.join(" · ")
                    : <span style={{ color: "var(--muted)" }}>not cited yet</span>}</td>
                <td style={{ ...td, fontSize: 12, color: "var(--muted)" }}>{q.notes}</td>
                <td style={td}>
                  {can && (
                    <button style={{ ...ghostButton, padding: "1px 6px", fontSize: 11,
                                     color: "#c0392b" }}
                            onClick={() => remove(q)}>Remove</button>)}</td>
              </tr>))}
          </tbody>
        </table>)}
      {can && (
        <div style={{ marginTop: 10 }}>
          <QuoteForm tenderId={t.id} onDone={(r) => onChanged(r.tender)} />
        </div>)}
    </div>
  );
}


function Docs({ t, can, onChanged }) {
  const [kind, setKind] = useState("TENDER_ENQUIRY");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const fileRef = useRef(null);
  // A client's tender pack can run to gigabytes: filing the OneDrive /
  // Dropbox link instead of the file keeps the server clear (owner 2026-09-15).
  const [linking, setLinking] = useState(false);
  const [link, setLink] = useState({ url: "", name: "" });

  async function addLink() {
    if (!link.url.trim()) { setErr("Paste the link first."); return; }
    setBusy(true); setErr(null);
    try {
      const fd = new FormData();
      fd.append("url", link.url.trim());
      fd.append("name", link.name.trim());
      fd.append("kind", kind);
      onChanged(await apiUpload(`/tenders/${t.id}/documents`, fd));
      setLink({ url: "", name: "" }); setLinking(false);
    } catch (e) { setErr(e.message); }
    finally { setBusy(false); }
  }

  async function upload(file) {
    if (!file) return;
    setBusy(true); setErr(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("kind", kind);
      onChanged(await apiUpload(`/tenders/${t.id}/documents`, fd));
    } catch (e) { setErr(e.message); }
    finally { setBusy(false); if (fileRef.current) fileRef.current.value = ""; }
  }
  async function remove(a) {
    setBusy(true); setErr(null);
    try {
      onChanged(await api(`/tenders/${t.id}/documents/${a.id}`,
                          { method: "DELETE" }));
    } catch (e) { setErr(e.message); }
    finally { setBusy(false); }
  }
  const docs = t.attachments || [];
  const needsBill = !t.submit_our_format
    && !docs.some((a) => a.kind === "TENDER_BILL");

  return (
    <div style={{ marginTop: 18 }}>
      <h4 style={{ margin: "0 0 4px", fontSize: 13.5,
                   color: "var(--sp-navy)" }}>Documents</h4>
      {needsBill && (
        <p style={{ fontSize: 12.5, color: "#b35900", margin: "0 0 6px" }}>
          This offer is submitted on the client's own bill — upload that file
          here before issuing it.
        </p>)}
      {docs.length === 0 && (
        <p style={{ fontSize: 12.5, color: "var(--muted)", margin: 0 }}>
          Nothing filed yet.</p>)}
      {docs.map((a) => (
        <div key={a.id} style={{ borderTop: "1px solid var(--sp-border)",
                                 padding: "5px 0", fontSize: 13,
                                 display: "flex", gap: 8,
                                 alignItems: "baseline", flexWrap: "wrap" }}>
          <a href={a.url} target="_blank" rel="noreferrer">
            {a.is_link ? "🔗 " : ""}{a.file_name}</a>
          <span style={{ color: "var(--muted)", fontSize: 11.5 }}>
            {a.kind_label}{a.is_link ? " · kept elsewhere" : ""}</span>
          {a.issued && <Chip tone="ok">sent to the client</Chip>}
          {can && !a.issued && (
            <button style={{ ...ghostButton, padding: "1px 6px", fontSize: 11,
                             marginLeft: "auto", color: "#c0392b" }}
                    disabled={busy} onClick={() => remove(a)}>Remove</button>)}
        </div>))}
      {can && (
        <div style={{ display: "flex", gap: 6, marginTop: 8,
                      flexWrap: "wrap", alignItems: "center" }}>
          <select value={kind} onChange={(e) => setKind(e.target.value)}
                  style={{ ...inputStyle, width: 230 }}>
            {DOC_KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <Btn variant="secondary" disabled={busy}
               onClick={() => fileRef.current?.click()}>
            {busy ? "Uploading…" : "⬆ Upload"}</Btn>
          <input ref={fileRef} type="file" style={{ display: "none" }}
                 onChange={(e) => upload(e.target.files[0])} />
          <Btn variant="secondary" disabled={busy}
               onClick={() => { setLinking(!linking); setErr(null); }}>
            🔗 Add link</Btn>
        </div>)}
      {can && linking && (
        <div style={{ display: "flex", gap: 6, marginTop: 6, flexWrap: "wrap",
                      alignItems: "center" }}>
          <input value={link.url} placeholder="https://… OneDrive, Dropbox or SharePoint link"
                 onChange={(e) => setLink({ ...link, url: e.target.value })}
                 style={{ ...inputStyle, flex: "1 1 320px" }} />
          <input value={link.name} placeholder="Name (optional)"
                 onChange={(e) => setLink({ ...link, name: e.target.value })}
                 style={{ ...inputStyle, width: 180 }} />
          <Btn disabled={busy} onClick={addLink}>Save link</Btn>
          <span style={{ fontSize: 11.5, color: "var(--muted)", flexBasis: "100%" }}>
            The document stays where it is; the link is filed under this kind.
            Make sure the folder is shared with everyone who needs it.</span>
        </div>)}
      {err && <div style={{ color: "#c0392b", fontSize: 12.5 }}>{err}</div>}
    </div>
  );
}


/* What the cover and the summary print. Taken from the owner's own SJR
 * Operation Office workbook, which is the format these proposals already
 * follow — it was retyped into Excel for every tender (owner 2026-09-09).
 */
function Proposal({ t, can, busy, save }) {
  const [f, setF] = useState({
    doc_ref: t.doc_ref || "", validity_days: t.validity_days ?? 30,
    duration_days: t.duration_days ?? "",
    discount_amount: t.discount_amount ?? "",
    discount_label: t.discount_label || "",
    gst_percent: t.gst_percent ?? 8,
    payment_terms: t.payment_terms || "",
    client_provides: t.client_provides || "",
    exclusions: t.exclusions || "", variations: t.variations || "",
    warranty_terms: t.warranty_terms || "",
    prepared_by: t.prepared_by || "",
  });
  // Reviewed by and Approved by are not typed: they are the Director who
  // reviewed this price and the signatory who cleared it.
  const so = t.signoff || {};
  // The currency and the rate are part of the price: they change while the
  // offer is being priced, not once it has gone up for approval.
  const [kind, setKind] = useState(KIND_OF(t));
  const [rate, setRate] = useState(t.offer_rate ?? "");
  const pricing = t.status === "DRAFT";
  // A client asking for allowances against three separate items used to get
  // them added together under one unexplained line (owner 2026-09-10).
  const [prov, setProv] = useState(
    (t.provisional_items || []).map((p) => ({ label: p.label,
                                              amount: String(p.amount) })));
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const setProvAt = (i, k, v) =>
    setProv(prov.map((r, j) => (j === i ? { ...r, [k]: v } : r)));
  // The five standing terms are not all an offer needs: each client brings
  // its own, so the list below is open-ended (owner 2026-11-29).
  const [extra, setExtra] = useState(
    (t.extra_terms || []).map((x) => ({ label: x.label || "",
                                        text: x.text || "" })));
  const setExtraAt = (i, k, v) =>
    setExtra(extra.map((r, j) => (j === i ? { ...r, [k]: v } : r)));
  // What the client provides: a list, one entry to a line of the stored
  // text. The bill lines answered "By client" join it on the printed offer.
  const [byClient, setByClient] = useState(
    (t.client_provides || "").split("\n").map((x) => x.trim())
      .filter(Boolean));
  const moveExtra = (i, d) => {
    const j = i + d;
    if (j < 0 || j >= extra.length) return;
    const next = extra.slice();
    [next[i], next[j]] = [next[j], next[i]];
    setExtra(next);
  };
  const lab = { fontSize: 11.5, color: "var(--muted)", display: "block",
                marginBottom: 2 };
  const area = { ...inputStyle, width: "100%", fontFamily: "inherit" };
  const provTotal = prov.reduce((n, r) => n + (Number(r.amount) || 0), 0);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <h4 style={{ margin: 0, fontSize: 13.5, color: "var(--sp-navy)" }}>
        Cover and summary</h4>
      <p style={{ fontSize: 12.5, color: "var(--muted)", margin: 0 }}>
        These print on the submission pack. The value you send for approval
        is the offer after any discount: the summary prints the sub total,
        less the discount, to arrive at it — then the provisional sums, GST
        and the grand total.
      </p>

      <div style={{ display: "flex", gap: 10, flexWrap: "wrap",
                    alignItems: "flex-end" }}>
        <CurrencyKind kind={kind} rate={rate} lab={lab}
                      disabled={!can || !pricing}
                      onKind={setKind} onRate={setRate} />
        {kind === "MVR_USD" && (
          <span style={{ fontSize: 12, color: "var(--muted)", flex: "1 1 260px",
                         paddingBottom: 6 }}>
            The bill is priced in USD. The offer prints MVR — each rate at this
            exchange rate — with the USD rate and amount beside it. The
            discount and the provisional sums below are entered in MVR.
            {!pricing && " Fixed with the price once it went up for approval."}
          </span>)}
      </div>

      <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
        <label style={{ flex: "1 1 220px" }}>
          <span style={lab}>Document reference — yours, if you keep one</span>
          <input value={f.doc_ref} onChange={set("doc_ref")} disabled={!can}
                 placeholder={t.ref} style={{ ...inputStyle, width: "100%" }} />
        </label>
        <label style={{ flex: "0 0 120px" }}>
          <span style={lab}>Validity (days)</span>
          <input type="number" value={f.validity_days} disabled={!can}
                 onChange={set("validity_days")}
                 style={{ ...inputStyle, width: "100%" }} />
        </label>
        <label style={{ flex: "0 0 140px" }}>
          <span style={lab}>Duration (days)</span>
          <input type="number" value={f.duration_days} disabled={!can}
                 onChange={set("duration_days")}
                 style={{ ...inputStyle, width: "100%" }} />
        </label>
        <label style={{ flex: "0 0 150px" }}>
          <span style={lab}>Discount ({t.currency})</span>
          <input type="number" value={f.discount_amount} disabled={!can}
                 onChange={set("discount_amount")} placeholder="0.00"
                 style={{ ...inputStyle, width: "100%" }} />
        </label>
        <label style={{ flex: "1 1 190px" }}>
          <span style={lab}>Discount shown as</span>
          <input value={f.discount_label} disabled={!can}
                 onChange={set("discount_label")}
                 placeholder="Discount"
                 style={{ ...inputStyle, width: "100%" }} />
        </label>
        <label style={{ flex: "0 0 110px" }}>
          <span style={lab}>GST %</span>
          <input type="number" value={f.gst_percent} disabled={!can}
                 onChange={set("gst_percent")}
                 style={{ ...inputStyle, width: "100%" }} />
        </label>
      </div>

      <div style={{ border: "1px solid var(--sp-border, #d8e1e8)",
                    borderRadius: 8, padding: 10 }}>
        <div style={{ display: "flex", alignItems: "baseline", gap: 8 }}>
          <strong style={{ fontSize: 12.5, color: "var(--sp-navy)" }}>
            Provisional sums</strong>
          <span style={{ fontSize: 11.5, color: "var(--muted)" }}>
            each prints on its own line of the summary</span>
          {provTotal > 0 && (
            <span style={{ marginLeft: "auto", fontSize: 12.5,
                           fontFamily: "var(--font-mono)" }}>
              {t.currency} {provTotal.toLocaleString("en-US",
                { minimumFractionDigits: 2 })}</span>)}
        </div>
        {prov.map((r, i) => (
          <div key={i} style={{ display: "flex", gap: 8, marginTop: 6 }}>
            <input value={r.label} disabled={!can}
                   onChange={(e) => setProvAt(i, "label", e.target.value)}
                   placeholder="What the allowance is for"
                   style={{ ...inputStyle, flex: 1 }} />
            <input type="number" value={r.amount} disabled={!can}
                   onChange={(e) => setProvAt(i, "amount", e.target.value)}
                   placeholder="0.00"
                   style={{ ...inputStyle, width: 140 }} />
            {can && (
              <Btn variant="ghost"
                   onClick={() => setProv(prov.filter((_, j) => j !== i))}>
                ✕</Btn>)}
          </div>))}
        {can && (
          <div style={{ marginTop: 8 }}>
            <Btn variant="ghost"
                 onClick={() => setProv([...prov, { label: "", amount: "" }])}>
              + Add a provisional sum</Btn>
          </div>)}
        {prov.length === 0 && (
          <p style={{ fontSize: 12, color: "var(--muted)", margin: "6px 0 0" }}>
            None — the offer carries no allowances.</p>)}
      </div>

      <label>
        <span style={lab}>Payment terms</span>
        <textarea value={f.payment_terms} onChange={set("payment_terms")}
                  rows={2} disabled={!can} style={area} />
      </label>

      <div style={{ border: "1px solid var(--sp-border, #d8e1e8)",
                    borderRadius: 8, padding: 10 }}>
        <div style={{ display: "flex", alignItems: "baseline", gap: 8 }}>
          <strong style={{ fontSize: 12.5, color: "var(--sp-navy)" }}>
            By client</strong>
          <span style={{ fontSize: 11.5, color: "var(--muted)" }}>
            what the client provides — one entry each; they print as a list</span>
        </div>
        {byClient.map((x, i) => (
          <div key={i} style={{ display: "flex", gap: 8, marginTop: 6 }}>
            <input value={x} disabled={!can}
                   onChange={(e) => setByClient(byClient.map(
                     (y, j) => (j === i ? e.target.value : y)))}
                   placeholder="e.g. Power and lighting for the works"
                   style={{ ...inputStyle, flex: 1 }} />
            {can && (
              <Btn variant="ghost" title="Remove this entry"
                   onClick={() => setByClient(
                     byClient.filter((_, j) => j !== i))}>✕</Btn>)}
          </div>))}
        {can && (
          <div style={{ marginTop: 8 }}>
            <Btn variant="ghost"
                 onClick={() => setByClient((x) => [...x, ""])}>
              + Add an entry</Btn>
          </div>)}
        {(t.by_client_bill || []).length > 0 && (
          <div style={{ marginTop: 8, fontSize: 12 }}>
            <span style={{ color: "var(--muted)" }}>
              Also printed, from the bill lines marked By client:</span>
            <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
              {t.by_client_bill.map((x, i) => <li key={i}>{x}</li>)}
            </ul>
          </div>)}
        {byClient.length === 0 && !(t.by_client_bill || []).length && (
          <p style={{ fontSize: 12, color: "var(--muted)", margin: "6px 0 0" }}>
            Nothing listed — the offer prints the usual list.</p>)}
      </div>

      {[["exclusions", "Exclusions"],
        ["variations", "Variations"],
        ["warranty_terms", "Warranty / DLP"]].map(([k, label]) => (
        <label key={k}>
          <span style={lab}>{label}</span>
          <textarea value={f[k]} onChange={set(k)} rows={2} disabled={!can}
                    style={area} />
        </label>))}

      <div style={{ border: "1px solid var(--sp-border, #d8e1e8)",
                    borderRadius: 8, padding: 10 }}>
        <div style={{ display: "flex", alignItems: "baseline", gap: 8 }}>
          <strong style={{ fontSize: 12.5, color: "var(--sp-navy)" }}>
            Additional terms</strong>
          <span style={{ fontSize: 11.5, color: "var(--muted)" }}>
            as many as this offer needs — each prints under Terms and
            conditions, after the ones above, in this order</span>
        </div>
        {extra.map((r, i) => (
          <div key={i} style={{ display: "flex", gap: 8, marginTop: 8,
                                alignItems: "flex-start" }}>
            <input value={r.label} disabled={!can}
                   onChange={(e) => setExtraAt(i, "label", e.target.value)}
                   placeholder="Title — e.g. Working hours"
                   style={{ ...inputStyle, flex: "0 0 200px" }} />
            <textarea value={r.text} disabled={!can} rows={2}
                      onChange={(e) => setExtraAt(i, "text", e.target.value)}
                      placeholder="The term, as it should read on the offer"
                      style={{ ...area, flex: 1, width: "auto" }} />
            {can && (
              <span style={{ display: "flex", gap: 2 }}>
                <Btn variant="ghost" title="Move up" disabled={i === 0}
                     onClick={() => moveExtra(i, -1)}>▲</Btn>
                <Btn variant="ghost" title="Move down"
                     disabled={i === extra.length - 1}
                     onClick={() => moveExtra(i, 1)}>▼</Btn>
                <Btn variant="ghost" title="Remove this term"
                     onClick={() => setExtra(extra.filter((_, j) => j !== i))}>
                  ✕</Btn>
              </span>)}
          </div>))}
        {can && (
          <div style={{ marginTop: 8 }}>
            <Btn variant="ghost"
                 onClick={() => setExtra((x) => [...x, { label: "", text: "" }])}>
              + Add a term</Btn>
          </div>)}
        {extra.length === 0 && (
          <p style={{ fontSize: 12, color: "var(--muted)", margin: "6px 0 0" }}>
            None — the offer prints the standing terms only.</p>)}
      </div>

      <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
        <label style={{ flex: "1 1 170px" }}>
          <span style={lab}>Prepared by (QS)</span>
          <input value={f.prepared_by} onChange={set("prepared_by")}
                 disabled={!can} style={{ ...inputStyle, width: "100%" }} />
        </label>
        {[["reviewed_by", "Reviewed by"],
          ["approved_by", "Approved by"]].map(([k, label]) => (
          <label key={k} style={{ flex: "1 1 170px" }}>
            <span style={lab}>{label}</span>
            <input value={so[k] || (so.issued ? "" : "Pending")} readOnly
                   disabled style={{ ...inputStyle, width: "100%" }} />
          </label>))}
      </div>
      <p style={{ fontSize: 12, color: "var(--muted)", margin: "-4px 0 0" }}>
        Reviewed by and Approved by print from the approvals themselves: the
        Director who reviewed this price and the signatory who cleared it.
        Until then the cover says Pending.</p>

      {can && (
        <div>
          <Btn disabled={busy}
               onClick={() => save({ ...f, provisional_items: prov,
                                     client_provides: byClient
                                       .map((x) => x.trim()).filter(Boolean)
                                       .join("\n"),
                                     extra_terms: extra,
                                     ...(pricing ? kindBody(kind, rate) : {}) })}>
            Save these terms</Btn>
        </div>)}
    </div>
  );
}


/* The approval chain, as the person looking at it sees it. Each step shows
 * only to whoever's step it is; everyone else reads where it has got to.
 */
function Gate({ t, me, busy, act, value, setValue, note, setNote }) {
  const isQs = ["QS", "DIRECTOR", "ADMIN"].includes(me.role);
  const step = { DRAFT: 1, PD_REVIEW: 2, SIGNATORY_REVIEW: 3,
                 CLEARED: 4, ISSUED: 5 }[t.status] || 0;
  const steps = [["Priced", 1], ["Director", 2], ["Signatory", 3],
                 ["Cleared", 4], ["Submitted", 5]];

  return (
    <div style={{ border: "1px solid var(--sp-border, #d8e1e8)",
                  borderRadius: 8, padding: 12, display: "flex",
                  flexDirection: "column", gap: 10 }}>
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap",
                    fontSize: 12 }}>
        {steps.map(([label, n]) => (
          <span key={n} style={{
            padding: "2px 9px", borderRadius: 11,
            background: step > n ? "#e7f4ea" : step === n
              ? "var(--sp-navy)" : "#eef2f5",
            color: step === n ? "#fff" : step > n ? "#1a7f37"
              : "var(--muted)",
            fontWeight: step === n ? 700 : 500 }}>
            {step > n ? "✓ " : ""}{label}</span>))}
      </div>

      {t.status === "DRAFT" && isQs && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                      alignItems: "center" }}>
          <input placeholder={`Value being offered (${t.currency})`}
                 type="number" value={value}
                 onChange={(e) => setValue(e.target.value)}
                 style={{ ...inputStyle, width: 220 }} />
          <Btn disabled={busy || !value}
               onClick={() => act("send-for-approval", { value })}>
            Send for approval</Btn>
          <span style={{ fontSize: 12, color: "var(--muted)" }}>
            The Director and a signatory approve this figure before it goes
            out.</span>
          {!t.snapshot?.dual && Number(t.snapshot?.bill_total) > 0 && (
            <span style={{ fontSize: 12, flexBasis: "100%" }}>
              The bill comes to{" "}
              {money(Number(t.snapshot.bill_total).toFixed(2), t.currency)}
              {Number(t.snapshot.discount) > 0 && (<>
                ; less the {t.snapshot.discount_label.toLowerCase() === "discount"
                  ? "discount" : `discount (${t.snapshot.discount_label})`} of{" "}
                {money(t.snapshot.discount, t.currency)} the offer is</>)}
              {Number(t.snapshot.discount) > 0 ? " " : " — offer it at "}
              <button style={{ background: "none", border: 0, padding: 0,
                               color: "var(--sp-navy)", fontWeight: 700,
                               cursor: "pointer", textDecoration: "underline" }}
                      title="Use this figure"
                      onClick={() => setValue(
                        Number(t.snapshot.bill_less_discount).toFixed(2))}>
                {money(Number(t.snapshot.bill_less_discount).toFixed(2),
                       t.currency)}</button>
              {Number(t.snapshot.discount) > 0
                ? ". The value you send up is the sum after the discount; "
                  + "the summary prints the bill's total, the discount, and "
                  + "this figure under them."
                : ", or type the sum being offered."}</span>)}
          {t.snapshot?.dual && Number(t.snapshot.bill_total) > 0 && (
            <span style={{ fontSize: 12, flexBasis: "100%" }}>
              The bill comes to{" "}
              {money(Number(t.snapshot.bill_total).toFixed(2), "MVR")}
              {" "}— {money(t.snapshot.bill_total_usd, "USD")} at{" "}
              {Number(t.snapshot.offer_rate).toFixed(2)} MVR per USD
              {Number(t.snapshot.discount) > 0
                ? `; less the discount of ${money(t.snapshot.discount, "MVR")} the offer is `
                : " — offer it at "}
              <button style={{ background: "none", border: 0, padding: 0,
                               color: "var(--sp-navy)", fontWeight: 700,
                               cursor: "pointer", textDecoration: "underline" }}
                      title="Use this figure"
                      onClick={() => setValue(
                        Number(t.snapshot.bill_less_discount).toFixed(2))}>
                {money(Number(t.snapshot.bill_less_discount).toFixed(2), "MVR")}
              </button>. The rate is approved with the value.</span>)}
        </div>)}

      {t.status === "PD_REVIEW" && (
        ["DIRECTOR", "ADMIN"].includes(me.role) ? (
          <ApproveRow label="Approve the price (Director)" busy={busy}
                      act={act} note={note} setNote={setNote} />
        ) : (
          <span style={{ fontSize: 12.5, color: "var(--muted)" }}>
            Waiting on the Director to review the price.</span>))}

      {t.status === "SIGNATORY_REVIEW" && (
        ["SIGNATORY", "ADMIN"].includes(me.role) ? (
          <ApproveRow label="Clear it to go to the client" busy={busy}
                      act={act} note={note} setNote={setNote} />
        ) : (
          <span style={{ fontSize: 12.5, color: "var(--muted)" }}>
            Approved by the Director; waiting on a signatory to clear it.
          </span>))}

      {t.status === "CLEARED" && isQs && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                      alignItems: "center" }}>
          <Btn disabled={busy} onClick={() => act("issue", {})}>
            Submit to the client</Btn>
          <span style={{ fontSize: 12, color: "var(--muted)" }}>
            Cleared at {t.currency}{" "}
            {Number(t.value_submitted || 0).toLocaleString()}.</span>
        </div>)}
    </div>
  );
}

function ApproveRow({ label, busy, act, note, setNote }) {
  return (
    <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                  alignItems: "center" }}>
      <Btn disabled={busy} onClick={() => act("approve", {})}>{label}</Btn>
      <input placeholder="Reason, to send it back" value={note}
             onChange={(e) => setNote(e.target.value)}
             style={{ ...inputStyle, flex: "1 1 180px" }} />
      <Btn variant="secondary" disabled={busy || !note.trim()}
           onClick={() => act("return", { comment: note })}>
        Send back to the QS</Btn>
    </div>
  );
}
