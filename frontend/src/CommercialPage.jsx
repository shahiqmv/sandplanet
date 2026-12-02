import { Fragment, useEffect, useMemo, useState } from "react";
import { api } from "./api.js";
import { Chip, Eyebrow, Stat, StatusChip, card, ghostButton, inputStyle, td, th }
  from "./ui.jsx";

// The Commercial desk (owner 2026-12-02). The QS team's work was spread over
// the menu, and a claim was reached only by way of Sites → the site → the
// project → Commercial. This is their own home: every project's commercial
// position on one row, and every claim on every project in one register.
//
// It reads; the work is done where it always was. A row opens the project on
// the tab asked for, and a claim opens as that claim.

const money = (v) => Number(v || 0).toLocaleString("en-US",
  { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const whole = (v) => Number(v || 0).toLocaleString("en-US",
  { maximumFractionDigits: 0 });
const day = (v) => v ? new Date(`${String(v).slice(0, 10)}T00:00:00`)
  .toLocaleDateString("en-GB", { day: "2-digit", month: "short",
                                 year: "numeric" }) : "—";

const CLAIM_TONE = { DRAFT: "info", SUBMITTED: "warn", CERTIFIED: "ok",
                     PAID: "ok", REJECTED: "alert" };
// what each state is waiting on, in the QS's words
const CLAIM_LABEL = { DRAFT: "Draft", SUBMITTED: "With the Director",
                      CERTIFIED: "Certified, unpaid", PAID: "Paid",
                      REJECTED: "Rejected" };
const TYPE_LABEL = { ADVANCE: "Advance", INTERIM: "Interim",
                     RELEASE: "Retention release", FINAL: "Final account" };
const OPEN = ["DRAFT", "SUBMITTED", "CERTIFIED"];

// a variation's two approvals — ours, then the Employer's
const VO_TONE = { DRAFT: "info", PD_PENDING: "warn", PD_APPROVED: "warn",
                  SUBMITTED: "info", APPROVED: "ok", REJECTED: "alert" };
const VO_LABEL = { DRAFT: "Draft", PD_PENDING: "With the Director",
                   PD_APPROVED: "To send to the Employer",
                   SUBMITTED: "With the Employer", APPROVED: "Approved",
                   REJECTED: "Rejected" };
const VO_OPEN = ["DRAFT", "PD_PENDING", "PD_APPROVED", "SUBMITTED"];
const days = (n) => `${n} day${n === 1 ? "" : "s"}`;

const SCOPE_KEY = "planet:commercial-scope";
function readScope() {
  try { return localStorage.getItem(SCOPE_KEY) || "mine"; }
  catch { return "mine"; }
}

const pill = (on) => ({
  padding: "5px 12px", borderRadius: 999, fontSize: 12.5, cursor: "pointer",
  fontFamily: "inherit", fontWeight: on ? 700 : 500,
  border: `1px solid ${on ? "var(--navy)" : "var(--line)"}`,
  background: on ? "var(--navy)" : "transparent",
  color: on ? "#fff" : "var(--muted)" });

// Opening a claim leaves this page and Back returns to it. What was loaded
// and how it was filtered is kept for the return, so the register comes
// back where it was left — and is then read again, for the claim just
// worked on.
const kept = { scope: null, data: null, status: "open", voStatus: "open",
               dueKind: "all", projectId: "", q: "", closed: false };

export default function CommercialPage({ view, onGo, onOpenProject,
                                         onOpenTender, onOpenInvoice }) {
  const [scope, setScope] = useState(readScope);
  const [data, setData] = useState(
    kept.scope === scope ? kept.data : null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  // the register's filters live here so a figure on the home page can set
  // them on its way to the register
  const [status, setStatus] = useState(kept.status);
  const [voStatus, setVoStatus] = useState(kept.voStatus);
  const [dueKind, setDueKind] = useState(kept.dueKind);
  const [projectId, setProjectId] = useState(kept.projectId);
  const [q, setQ] = useState(kept.q);
  const [closed, setClosed] = useState(kept.closed);
  Object.assign(kept, { status, voStatus, dueKind, projectId, q, closed });

  useEffect(() => {
    let stale = false;
    setBusy(true); setError(null);
    api(`/commercial/overview?scope=${scope}`)
      .then((d) => { if (!stale) { setData(d);
                                   Object.assign(kept, { scope, data: d }); } })
      .catch((e) => { if (!stale) setError(e.message); })
      .finally(() => { if (!stale) setBusy(false); });
    return () => { stale = true; };
  }, [scope]);

  function pick(s) {
    setScope(s);
    try { localStorage.setItem(SCOPE_KEY, s); } catch { /* private window */ }
  }

  if (error && !data) return <section style={card}>{error}</section>;
  if (!data) {
    return <section style={{ ...card, color: "var(--muted)" }}>
      Valuing the claims…</section>;
  }

  const switcher = data.can_scope && (
    <span style={{ display: "inline-flex", gap: 6, alignItems: "center" }}>
      <button style={pill(data.scope === "mine")}
              onClick={() => pick("mine")}>My projects · {data.mine}</button>
      <button style={pill(data.scope === "all")}
              onClick={() => pick("all")}>All projects</button>
      {busy && <span style={{ fontSize: 12, color: "var(--muted)" }}>
        loading…</span>}
    </span>);

  const toClaims = (s) => { setStatus(s); setProjectId(""); setQ("");
                            onGo("claims-register"); };
  const toVariations = (s) => { setVoStatus(s); setProjectId(""); setQ("");
                                onGo("variations-register"); };
  // an entry on the attention list opens the thing it is about
  const openNote = (o) => (
    o.type === "claim" ? onOpenProject(o.project_id, "claims", o.claim_id)
    : o.type === "tender" ? onOpenTender(o.tender_id)
    : o.type === "page" ? onGo(o.page)
    : onOpenProject(o.project_id, o.tab));

  if (view === "claims") {
    return <ClaimsRegister data={data} switcher={switcher} busy={busy}
      status={status} setStatus={setStatus} projectId={projectId}
      setProjectId={setProjectId} q={q} setQ={setQ}
      onOpenProject={onOpenProject} onOpenInvoice={onOpenInvoice} />;
  }
  if (view === "variations") {
    return <VariationsRegister data={data} switcher={switcher} busy={busy}
      status={voStatus} setStatus={setVoStatus} projectId={projectId}
      setProjectId={setProjectId} q={q} setQ={setQ}
      onOpenProject={onOpenProject} />;
  }
  if (view === "deadlines") {
    return <Deadlines data={data} switcher={switcher} busy={busy}
      kind={dueKind} setKind={setDueKind} q={q} setQ={setQ}
      onOpen={openNote} />;
  }
  return <Home data={data} switcher={switcher} busy={busy} q={q} setQ={setQ}
    closed={closed} setClosed={setClosed} toClaims={toClaims}
    toVariations={toVariations} openNote={openNote}
    onOpenProject={onOpenProject} />;
}

function Home({ data, switcher, busy, q, setQ, closed, setClosed, toClaims,
                toVariations, openNote, onOpenProject }) {
  const term = q.trim().toLowerCase();
  const nClosed = data.projects.filter((p) => p.status === "CLOSED").length;
  // Site by site (owner 2026-12-02): a QS thinks of a job as the resort it
  // is at. Within a site the projects with a claim to act on lead, then
  // those being claimed, then the rest.
  const weight = (p) => (OPEN.some((s) => p.open[s]) ? 0 : p.claims ? 1 : 2);
  const rows = data.projects.filter((p) =>
    (closed || p.status !== "CLOSED")
    && (!term || `${p.code} ${p.title} ${p.site_code} ${p.site_name} ${p.qs || ""}`
      .toLowerCase().includes(term)));
  const sites = [];
  rows.forEach((p, i) => {
    let g = sites.find((x) => x.code === p.site_code);
    if (!g) sites.push(g = { code: p.site_code, name: p.site_name, rows: [] });
    g.rows.push([weight(p), i, p]);
  });
  sites.sort((a, b) => a.code.localeCompare(b.code));
  sites.forEach((g) => {
    g.rows = g.rows.sort((a, b) => a[0] - b[0] || a[1] - b[1])
      .map((x) => x[2]);
    g.open = g.rows.reduce((n, p) =>
      n + OPEN.reduce((m, st) => m + (p.open[st] || 0), 0), 0);
  });
  const live = data.projects.filter((p) => p.status !== "CLOSED").length;
  const c = data.counts;
  const vc = data.variation_counts || {};
  const voOpen = VO_OPEN.reduce((n, st) => n + (vc[st] || 0), 0);
  const link = { cursor: "pointer" };

  return (
    <>
      <Eyebrow meta={data.scope === "mine" ? "my projects" : "all projects"}>
        Commercial</Eyebrow>
      <section style={{ ...card, display: "flex", gap: 18, flexWrap: "wrap" }}>
        <Stat label="Projects" value={live} tone="info"
              context={data.scope === "mine" ? "where you are the QS"
                                             : "not closed"} />
        <div style={{ flex: 1, minWidth: 130, ...link }}
             title="Open the claims register on these"
             onClick={() => toClaims("DRAFT")}>
          <Stat label="Claims in draft" value={c.DRAFT || 0}
                tone={c.DRAFT ? "warn" : "ok"}
                context={c.DRAFT ? "to finish and submit" : "none"} /></div>
        <div style={{ flex: 1, minWidth: 130, ...link }}
             title="Open the claims register on these"
             onClick={() => toClaims("SUBMITTED")}>
          <Stat label="With the Director" value={c.SUBMITTED || 0}
                tone={c.SUBMITTED ? "warn" : "ok"}
                context={c.SUBMITTED ? "awaiting clearance" : "none"} /></div>
        <div style={{ flex: 1, minWidth: 130, ...link }}
             title="Open the claims register on these"
             onClick={() => toClaims("CERTIFIED")}>
          <Stat label="Certified, unpaid" value={c.CERTIFIED || 0}
                tone={c.CERTIFIED ? "warn" : "ok"}
                context={c.CERTIFIED ? "with the client to pay" : "none"} />
        </div>
        <div style={{ flex: 1, minWidth: 130, ...link }}
             title="Open the variations register on these"
             onClick={() => toVariations("open")}>
          <Stat label="Variations in progress" value={voOpen}
                tone={voOpen ? "warn" : "ok"}
                context={voOpen
                  ? `${vc.SUBMITTED || 0} with the Employer` : "none"} />
        </div>
      </section>

      <Attention notes={data.attention || []} onOpen={openNote} />

      <section style={card}>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap",
                      alignItems: "center", marginBottom: 10 }}>
          <input value={q} onChange={(e) => setQ(e.target.value)}
                 placeholder="Find a project, site or QS"
                 aria-label="Find a project"
                 style={{ ...inputStyle, flex: "1 1 220px", maxWidth: 320 }} />
          {switcher}
          {nClosed > 0 && (
            <label style={{ fontSize: 12.5, color: "var(--muted)",
                            marginLeft: "auto", cursor: "pointer" }}>
              <input type="checkbox" checked={closed}
                     onChange={(e) => setClosed(e.target.checked)} />{" "}
              show {nClosed} closed</label>)}
        </div>
        <div style={{ overflowX: "auto", opacity: busy ? 0.6 : 1 }}>
          <table style={{ width: "100%", borderCollapse: "collapse" }}>
            <thead><tr>
              <th style={th}>Project</th>
              <th style={th}>QS</th>
              <th style={{ ...th, textAlign: "right" }}>Contract</th>
              <th style={{ ...th, textAlign: "right" }}>Certified</th>
              <th style={{ ...th, textAlign: "right" }}>Outstanding</th>
              <th style={th}>Last claim</th>
              <th style={th}>Open</th>
              <th style={th} />
            </tr></thead>
            <tbody>
              {sites.map((g) => (
                <Fragment key={g.code}>
                <tr>
                  <td colSpan={8}
                      style={{ ...td, background: "var(--sky-soft,#eef4f9)",
                               fontWeight: 700, fontSize: 12.5,
                               color: "var(--navy)",
                               borderTop: "2px solid var(--sp-border,#d8e1e8)" }}>
                    {g.code}
                    <span style={{ fontWeight: 500 }}> — {g.name}</span>
                    <span style={{ fontWeight: 400, color: "var(--muted)",
                                   marginLeft: 10, fontSize: 12 }}>
                      {g.rows.length} project{g.rows.length === 1 ? "" : "s"}
                      {g.open > 0 && ` · ${g.open} open claim${
                        g.open === 1 ? "" : "s"}`}</span>
                  </td>
                </tr>
                {g.rows.map((p) => (
                <tr key={p.id}>
                  <td style={{ ...td, maxWidth: 300, cursor: "pointer" }}
                      title="Open the project's claims"
                      onClick={() => onOpenProject(p.id, "claims")}>
                    <div style={{ fontWeight: 600, color: "var(--navy)" }}>
                      {p.code}
                      {p.status !== "ACTIVE" && (
                        <span style={{ marginLeft: 6 }}>
                          <StatusChip status={p.status} /></span>)}
                    </div>
                    <div style={{ fontSize: 12, color: "var(--muted)" }}>
                      {p.title}</div>
                  </td>
                  <td style={{ ...td, fontSize: 12.5 }}>
                    {p.qs || <span style={{ color: "var(--faint)" }}>—</span>}
                  </td>
                  <td style={{ ...td, textAlign: "right", whiteSpace: "nowrap",
                               fontVariantNumeric: "tabular-nums" }}>
                    {Number(p.contract_revised)
                      ? <>{p.currency} {whole(p.contract_revised)}</>
                      : <span style={{ color: "var(--faint)" }}>no value</span>}
                    {Number(p.contract_revised) !== Number(p.contract_original)
                      && Number(p.contract_original) > 0 && (
                      <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
                        was {whole(p.contract_original)}</div>)}
                  </td>
                  <td style={{ ...td, textAlign: "right", whiteSpace: "nowrap",
                               fontVariantNumeric: "tabular-nums" }}>
                    {Number(p.certified) ? whole(p.certified) : "—"}
                    {Number(p.certified) > 0 && (
                      <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
                        {Number(p.pct_complete).toFixed(1)}%</div>)}
                  </td>
                  <td style={{ ...td, textAlign: "right", whiteSpace: "nowrap",
                               fontVariantNumeric: "tabular-nums",
                               fontWeight: Number(p.outstanding) > 0.005
                                 ? 700 : 400,
                               color: Number(p.outstanding) > 0.005
                                 ? "var(--red-fg)" : "inherit" }}>
                    {Math.abs(Number(p.outstanding)) > 0.005
                      ? money(p.outstanding) : "—"}
                  </td>
                  <td style={{ ...td, whiteSpace: "nowrap" }}>
                    {p.last_claim ? (
                      <a href="#" style={{ color: "var(--navy)",
                                           fontWeight: 600 }}
                         onClick={(e) => { e.preventDefault();
                           onOpenProject(p.id, "claims", p.last_claim.id); }}>
                        {p.last_claim.ref}</a>
                    ) : <span style={{ color: "var(--faint)" }}>
                      {p.has_boq ? "none yet" : "no BOQ"}</span>}
                    {p.last_claim && (
                      <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
                        {CLAIM_LABEL[p.last_claim.status]
                          || p.last_claim.status}
                        {p.last_claim.work_done_upto
                          ? ` · to ${day(p.last_claim.work_done_upto)}` : ""}
                      </div>)}
                  </td>
                  <td style={td}>
                    <span style={{ display: "inline-flex", gap: 4,
                                   flexWrap: "wrap" }}>
                      {OPEN.filter((s) => p.open[s]).map((s) => (
                        <Chip key={s} tone={CLAIM_TONE[s]}>
                          {p.open[s]} {CLAIM_LABEL[s].toLowerCase()}</Chip>))}
                    </span>
                  </td>
                  <td style={{ ...td, whiteSpace: "nowrap", textAlign: "right" }}>
                    {[["claims", "Claims"], ["boq", "BOQ"],
                      ["variations", "Variations"]].map(([tab, label]) => (
                      <button key={tab} style={{ ...ghostButton, fontSize: 12,
                                                 padding: "2px 9px",
                                                 marginLeft: 4 }}
                              onClick={() => onOpenProject(p.id, tab)}>
                        {label}</button>))}
                  </td>
                </tr>))}
                </Fragment>))}
              {rows.length === 0 && (
                <tr><td colSpan={8} style={{ ...td, color: "var(--muted)" }}>
                  {term ? `No project matches "${q.trim()}".`
                        : "No projects."}</td></tr>)}
            </tbody>
          </table>
        </div>
        <p style={{ fontSize: 11.5, color: "var(--muted)", margin: "8px 0 0" }}>
          Contract is the revised sum with approved variations; Certified is
          the work certified to date before GST; Outstanding is what has
          been billed on certified claims and not yet received.
        </p>
      </section>
    </>
  );
}

function ClaimsRegister({ data, switcher, busy, status, setStatus, projectId,
                          setProjectId, q, setQ, onOpenProject,
                          onOpenInvoice }) {
  const term = q.trim().toLowerCase();
  const wanted = (c) => status === "all" ? true
    : status === "open" ? OPEN.includes(c.status) : c.status === status;
  const scoped = data.claims.filter((c) =>
    (!projectId || String(c.project_id) === String(projectId))
    && (!term || [c.ref, c.invoice_no, c.project_code, c.project_title,
                  c.site_code, c.variation_ref].filter(Boolean).join(" ")
      .toLowerCase().includes(term)));
  const rows = scoped.filter(wanted);
  const n = (s) => scoped.filter((c) => s === "all" ? true
    : s === "open" ? OPEN.includes(c.status) : c.status === s).length;
  const projects = useMemo(() => data.projects.filter((p) => p.claims > 0),
                           [data]);
  // Site by site, as the home page is (owner 2026-12-02). Within a site a
  // project's claims stand together, its latest first.
  const siteName = useMemo(() => Object.fromEntries(
    data.projects.map((p) => [p.site_code, p.site_name])), [data]);
  const sorted = [...rows].sort((a, b) =>
    a.site_code.localeCompare(b.site_code)
    || a.project_code.localeCompare(b.project_code)
    || a.project_id - b.project_id
    // the main series, then each variation claimed on its own
    || String(a.variation_ref || "").localeCompare(String(b.variation_ref || ""))
    || b.id - a.id);
  const sites = [];
  sorted.forEach((c) => {
    let g = sites[sites.length - 1];
    if (!g || g.code !== c.site_code) {
      sites.push(g = { code: c.site_code, rows: [], totals: {} });
    }
    g.rows.push(c);
    g.totals[c.currency] = (g.totals[c.currency] || 0) + Number(c.total || 0);
  });
  const totals = {};
  rows.forEach((c) => { totals[c.currency] = (totals[c.currency] || 0)
    + Number(c.total || 0); });

  return (
    <>
      <Eyebrow meta={data.scope === "mine" ? "my projects" : "all projects"}>
        Claims</Eyebrow>
      <section style={card}>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                      alignItems: "center", marginBottom: 8 }}>
          {[["open", "Open"], ["DRAFT", "Draft"],
            ["SUBMITTED", "With the Director"],
            ["CERTIFIED", "Certified, unpaid"], ["PAID", "Paid"],
            ["all", "All"]].map(([k, label]) => (
            <button key={k} style={pill(status === k)}
                    onClick={() => setStatus(k)}>
              {label} · {n(k)}</button>))}
        </div>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap",
                      alignItems: "center", marginBottom: 10 }}>
          <input value={q} onChange={(e) => setQ(e.target.value)}
                 placeholder="Claim, invoice number, project or site"
                 aria-label="Find a claim"
                 style={{ ...inputStyle, flex: "1 1 220px", maxWidth: 320 }} />
          <select value={projectId} aria-label="Project"
                  onChange={(e) => setProjectId(e.target.value)}
                  style={{ ...inputStyle, width: "auto", maxWidth: 280 }}>
            <option value="">Every project</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.code} · {p.site_code}</option>))}
          </select>
          {switcher}
        </div>
        <div style={{ overflowX: "auto", opacity: busy ? 0.6 : 1 }}>
          <table style={{ width: "100%", borderCollapse: "collapse" }}>
            <thead><tr>
              <th style={th}>Project</th>
              <th style={th}>Claim</th>
              <th style={th}>Work up to</th>
              <th style={th}>Status</th>
              <th style={{ ...th, textAlign: "right" }}>Net due</th>
              <th style={{ ...th, textAlign: "right" }}>GST</th>
              <th style={{ ...th, textAlign: "right" }}>Total</th>
              <th style={th}>Invoice</th>
            </tr></thead>
            <tbody>
              {sites.map((g) => (
                <Fragment key={g.code}>
                <tr>
                  <td colSpan={8}
                      style={{ ...td, background: "var(--sky-soft,#eef4f9)",
                               fontWeight: 700, fontSize: 12.5,
                               color: "var(--navy)",
                               borderTop: "2px solid var(--sp-border,#d8e1e8)" }}>
                    {g.code}
                    {siteName[g.code] && (
                      <span style={{ fontWeight: 500 }}>
                        {" "}— {siteName[g.code]}</span>)}
                    <span style={{ fontWeight: 400, color: "var(--muted)",
                                   marginLeft: 10, fontSize: 12 }}>
                      {g.rows.length} claim{g.rows.length === 1 ? "" : "s"}
                      {" · "}{Object.entries(g.totals).map(([ccy, v]) =>
                        `${ccy} ${money(v)}`).join(" + ")}</span>
                  </td>
                </tr>
                {g.rows.map((c, i) => (
                <tr key={c.id} style={{ cursor: "pointer" }}
                    title="Open this claim"
                    onClick={() => onOpenProject(c.project_id, "claims", c.id)}>
                  <td style={{ ...td, maxWidth: 260 }}>
                    {/* named once; its other claims follow beneath */}
                    {g.rows[i - 1]?.project_id !== c.project_id && (
                      <span style={{ fontWeight: 600, color: "var(--navy)" }}>
                        {c.project_code}</span>)}
                  </td>
                  <td style={{ ...td, whiteSpace: "nowrap" }}>
                    <span style={{ fontWeight: 600 }}>{c.ref}</span>
                    <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
                      {TYPE_LABEL[c.claim_type] || c.claim_type}
                      {c.variation_ref ? ` · ${c.variation_ref}` : ""}</div>
                  </td>
                  <td style={{ ...td, whiteSpace: "nowrap" }}>
                    {day(c.work_done_upto)}</td>
                  <td style={{ ...td, whiteSpace: "nowrap" }}>
                    <Chip tone={CLAIM_TONE[c.status] || "info"}>
                      {CLAIM_LABEL[c.status] || c.status}</Chip>
                    {c.certified_at && (
                      <div style={{ fontSize: 11.5, color: "var(--muted)",
                                    marginTop: 2 }}>
                        certified {day(c.certified_at)}</div>)}
                  </td>
                  <td style={{ ...td, textAlign: "right", whiteSpace: "nowrap",
                               fontVariantNumeric: "tabular-nums" }}>
                    {money(c.net_due)}</td>
                  <td style={{ ...td, textAlign: "right", whiteSpace: "nowrap",
                               fontVariantNumeric: "tabular-nums",
                               color: "var(--muted)" }}>{money(c.gst)}</td>
                  <td style={{ ...td, textAlign: "right", whiteSpace: "nowrap",
                               fontVariantNumeric: "tabular-nums",
                               fontWeight: 700 }}>
                    {c.currency} {money(c.total)}</td>
                  <td style={{ ...td, whiteSpace: "nowrap", fontSize: 12.5 }}>
                    {/* the invoice itself, in Receivables — for those who
                        may read it; the row still opens the claim */}
                    {c.invoice_no && onOpenInvoice
                      && ["CERTIFIED", "PAID"].includes(c.status) ? (
                      <a href="#" title="Open the invoice in Receivables"
                         style={{ color: "var(--navy)", fontWeight: 600 }}
                         onClick={(e) => { e.preventDefault();
                                           e.stopPropagation();
                                           onOpenInvoice(c.id); }}>
                        {c.invoice_no}</a>
                    ) : (c.invoice_no || "—")}</td>
                </tr>))}
                </Fragment>))}
              {sorted.length === 0 && (
                <tr><td colSpan={8} style={{ ...td, color: "var(--muted)" }}>
                  No claims {status === "open" ? "open"
                    : status === "all" ? "" : `"${CLAIM_LABEL[status]}"`}
                  {term || projectId ? " match this." : "."}</td></tr>)}
            </tbody>
          </table>
        </div>
        {sorted.length > 0 && (
          <p style={{ fontSize: 12, color: "var(--muted)", margin: "8px 0 0" }}>
            {sorted.length} claim{sorted.length === 1 ? "" : "s"} ·{" "}
            {Object.entries(totals).map(([ccy, v]) =>
              `${ccy} ${money(v)}`).join(" + ")} incl. GST. By site and
            project, each project's latest claim first.
          </p>)}
      </section>
    </>
  );
}


// What is waiting on someone (owner 2026-12-02): tenders close to their due
// date, claims to finish or chase, variations between their two approvals.
// The server orders it — what can lose a tender or deduct money twice first.
const NOTE_GROUPS = [["tenders", "Tenders"], ["claims", "Claims"],
                     ["variations", "Variations"]];
const DOT = { alert: "var(--red-fg)", warn: "var(--amber-fg)",
              info: "var(--muted)" };

function Attention({ notes, onOpen }) {
  const [all, setAll] = useState({});
  if (!notes.length) return null;
  return (
    <section style={card}>
      <div style={{ fontWeight: 700, color: "var(--navy)", fontSize: 14,
                    marginBottom: 8 }}>
        Needs attention
        <span style={{ fontWeight: 500, color: "var(--muted)",
                       fontSize: 12.5 }}> · {notes.length}</span>
      </div>
      <div style={{ display: "grid", gap: "6px 28px",
                    gridTemplateColumns:
                      "repeat(auto-fit, minmax(320px, 1fr))" }}>
        {NOTE_GROUPS.map(([key, label]) => {
          const mine = notes.filter((a) => a.group === key);
          if (!mine.length) return null;
          const shown = all[key] ? mine : mine.slice(0, 6);
          return (
            <div key={key}>
              <div style={{ fontSize: 11, color: "var(--muted)",
                            textTransform: "uppercase",
                            letterSpacing: ".04em", marginBottom: 2 }}>
                {label} · {mine.length}</div>
              {shown.map((a, i) => (
                <div key={i} role="button" tabIndex={0}
                     title="Open it"
                     onClick={() => onOpen(a.open)}
                     onKeyDown={(e) => { if (e.key === "Enter") onOpen(a.open); }}
                     style={{ display: "flex", gap: 8, padding: "5px 0",
                              cursor: "pointer", alignItems: "baseline",
                              borderTop: i ? "1px solid var(--row-line)"
                                           : "none" }}>
                  <span aria-hidden="true"
                        style={{ width: 7, height: 7, borderRadius: 7,
                                 flex: "0 0 7px", alignSelf: "center",
                                 background: DOT[a.tone] || DOT.info }} />
                  <span style={{ flex: 1, minWidth: 0, fontSize: 13 }}>
                    <b style={{ color: "var(--navy)" }}>{a.what}</b>
                    <span style={{ color: "var(--muted)", fontSize: 12 }}>
                      {" "}· {a.where}</span>
                    <div style={{ fontSize: 12, color: a.tone === "alert"
                                    ? "var(--red-fg)" : "var(--ink)" }}>
                      {a.text}{a.days ? ` · ${days(a.days)}` : ""}</div>
                  </span>
                  {a.amount != null && (
                    <span style={{ fontSize: 12, whiteSpace: "nowrap",
                                   color: "var(--muted)",
                                   fontVariantNumeric: "tabular-nums" }}>
                      {a.currency} {money(a.amount)}</span>)}
                </div>))}
              {mine.length > 6 && (
                <button style={{ ...ghostButton, fontSize: 12,
                                 padding: "1px 9px", marginTop: 4 }}
                        onClick={() => setAll({ ...all, [key]: !all[key] })}>
                  {all[key] ? "Show fewer" : `Show all ${mine.length}`}
                </button>)}
            </div>);
        })}
      </div>
    </section>
  );
}

// Every variation on every project. A row opens the project on its
// Variations tab, where the approvals and the claim are.
function VariationsRegister({ data, switcher, busy, status, setStatus,
                              projectId, setProjectId, q, setQ,
                              onOpenProject }) {
  const term = q.trim().toLowerCase();
  const all = useMemo(() => data.variations || [], [data]);
  const wanted = (v, s) => s === "all" ? true
    : s === "open" ? VO_OPEN.includes(v.status) : v.status === s;
  const scoped = all.filter((v) =>
    (!projectId || String(v.project_id) === String(projectId))
    && (!term || [v.ref, v.title, v.employer_ref, v.project_code,
                  v.project_title, v.site_code].filter(Boolean).join(" ")
      .toLowerCase().includes(term)));
  const rows = scoped.filter((v) => wanted(v, status));
  const n = (s) => scoped.filter((v) => wanted(v, s)).length;
  const siteName = useMemo(() => Object.fromEntries(
    data.projects.map((p) => [p.site_code, p.site_name])), [data]);
  const projects = useMemo(() => {
    const has = new Set(all.map((v) => v.project_id));
    return data.projects.filter((p) => has.has(p.id));
  }, [data, all]);
  const sorted = [...rows].sort((a, b) =>
    a.site_code.localeCompare(b.site_code)
    || a.project_code.localeCompare(b.project_code)
    || a.project_id - b.project_id || b.id - a.id);
  const sites = [];
  sorted.forEach((v) => {
    let g = sites[sites.length - 1];
    if (!g || g.code !== v.site_code) {
      sites.push(g = { code: v.site_code, rows: [], totals: {} });
    }
    g.rows.push(v);
    g.totals[v.currency] = (g.totals[v.currency] || 0) + Number(v.amount || 0);
  });

  return (
    <>
      <Eyebrow meta={data.scope === "mine" ? "my projects" : "all projects"}>
        Variations</Eyebrow>
      <section style={card}>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                      alignItems: "center", marginBottom: 8 }}>
          {[["open", "In progress"], ["DRAFT", "Draft"],
            ["PD_PENDING", "With the Director"], ["PD_APPROVED", "To send"],
            ["SUBMITTED", "With the Employer"], ["APPROVED", "Approved"],
            ["REJECTED", "Rejected"], ["all", "All"]].map(([k, label]) => (
            <button key={k} style={pill(status === k)}
                    onClick={() => setStatus(k)}>
              {label} · {n(k)}</button>))}
        </div>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap",
                      alignItems: "center", marginBottom: 10 }}>
          <input value={q} onChange={(e) => setQ(e.target.value)}
                 placeholder="Variation, title, Employer's reference or project"
                 aria-label="Find a variation"
                 style={{ ...inputStyle, flex: "1 1 220px", maxWidth: 340 }} />
          <select value={projectId} aria-label="Project"
                  onChange={(e) => setProjectId(e.target.value)}
                  style={{ ...inputStyle, width: "auto", maxWidth: 280 }}>
            <option value="">Every project</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.code} · {p.site_code}</option>))}
          </select>
          {switcher}
        </div>
        <div style={{ overflowX: "auto", opacity: busy ? 0.6 : 1 }}>
          <table style={{ width: "100%", borderCollapse: "collapse" }}>
            <thead><tr>
              <th style={th}>Project</th>
              <th style={th}>Variation</th>
              <th style={th}>Status</th>
              <th style={{ ...th, textAlign: "right" }}>Amount</th>
              <th style={th}>Employer</th>
            </tr></thead>
            <tbody>
              {sites.map((g) => (
                <Fragment key={g.code}>
                <tr>
                  <td colSpan={5}
                      style={{ ...td, background: "var(--sky-soft,#eef4f9)",
                               fontWeight: 700, fontSize: 12.5,
                               color: "var(--navy)",
                               borderTop: "2px solid var(--sp-border,#d8e1e8)" }}>
                    {g.code}
                    {siteName[g.code] && (
                      <span style={{ fontWeight: 500 }}>
                        {" "}— {siteName[g.code]}</span>)}
                    <span style={{ fontWeight: 400, color: "var(--muted)",
                                   marginLeft: 10, fontSize: 12 }}>
                      {g.rows.length} variation{g.rows.length === 1 ? "" : "s"}
                      {" · "}{Object.entries(g.totals).map(([ccy, v]) =>
                        `${ccy} ${money(v)}`).join(" + ")}</span>
                  </td>
                </tr>
                {g.rows.map((v, i) => (
                <tr key={v.id} style={{ cursor: "pointer" }}
                    title="Open the project's variations"
                    onClick={() => onOpenProject(v.project_id, "variations")}>
                  <td style={{ ...td, maxWidth: 220 }}>
                    {g.rows[i - 1]?.project_id !== v.project_id && (
                      <span style={{ fontWeight: 600, color: "var(--navy)" }}>
                        {v.project_code}</span>)}
                  </td>
                  <td style={{ ...td, maxWidth: 420 }}>
                    <span style={{ fontWeight: 600 }}>{v.ref}</span>
                    <span style={{ color: "var(--muted)", fontSize: 12 }}>
                      {" "}· {v.kind === "OMISSION" ? "Omission" : "Addition"}
                      {v.billing === "SEPARATE" ? " · claimed on its own" : ""}
                    </span>
                    {v.title && (
                      <div style={{ fontSize: 12, color: "var(--muted)" }}>
                        {v.title}</div>)}
                  </td>
                  <td style={{ ...td, whiteSpace: "nowrap" }}>
                    <Chip tone={VO_TONE[v.status] || "info"}>
                      {VO_LABEL[v.status] || v.status}</Chip>
                    {VO_OPEN.includes(v.status) && v.waiting_days > 0 && (
                      <div style={{ fontSize: 11.5, color: "var(--muted)",
                                    marginTop: 2 }}>
                        {days(v.waiting_days)}</div>)}
                  </td>
                  <td style={{ ...td, textAlign: "right", whiteSpace: "nowrap",
                               fontVariantNumeric: "tabular-nums",
                               fontWeight: 700,
                               color: Number(v.amount) < 0
                                 ? "var(--red-fg)" : "inherit" }}>
                    {v.currency} {money(v.amount)}</td>
                  <td style={{ ...td, fontSize: 12.5, whiteSpace: "nowrap" }}>
                    {v.employer_ref || (v.sent_at ? "" : "—")}
                    {(v.employer_approved_on || v.sent_at) && (
                      <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
                        {v.employer_approved_on
                          ? `approved ${day(v.employer_approved_on)}`
                          : `sent ${day(v.sent_at)}`}</div>)}
                  </td>
                </tr>))}
                </Fragment>))}
              {sorted.length === 0 && (
                <tr><td colSpan={5} style={{ ...td, color: "var(--muted)" }}>
                  No variations{status === "open" ? " in progress"
                    : status === "all" ? "" : ` "${VO_LABEL[status]}"`}
                  {term || projectId ? " match this." : "."}</td></tr>)}
            </tbody>
          </table>
        </div>
        {sorted.length > 0 && (
          <p style={{ fontSize: 12, color: "var(--muted)", margin: "8px 0 0" }}>
            {sorted.length} variation{sorted.length === 1 ? "" : "s"}. By
            site and project, the latest first. An omission is shown as a
            minus.
          </p>)}
      </section>
    </>
  );
}


// The dates the commercial side works to (owner 2026-12-02): when a tender
// is due, a certified claim falls due, the next claim is, the works are to
// be complete, defects liability ends, a bond or insurance expires, and a
// notice of delay must be served. Each is read from the record that holds
// it. One that has passed stays while what it was for is still undone.
const DUE_KINDS = [["tender", "Tenders"], ["payment", "Payments due"],
                   ["claim", "Next claims"], ["completion", "Completion"],
                   ["dlp", "Defects liability"], ["cover", "Bonds & insurance"],
                   ["notice", "Notices to serve"]];
const DUE_LABEL = { tender: "Tender", payment: "Payment due",
                    claim: "Next claim", completion: "Completion",
                    dlp: "Defects liability", cover: "Bond / insurance",
                    notice: "Notice" };
const DUE_TONE = { tender: "info", payment: "ok", claim: "info",
                   completion: "warn", dlp: "info", cover: "warn",
                   notice: "alert" };
const SPANS = [["Overdue", (n) => n < 0], ["This week", (n) => n >= 0 && n <= 7],
               ["Next 30 days", (n) => n > 7 && n <= 30],
               ["Later", (n) => n > 30]];

function Deadlines({ data, switcher, busy, kind, setKind, q, setQ, onOpen }) {
  const term = q.trim().toLowerCase();
  const all = data.deadlines || [];
  const found = all.filter((d) => !term
    || `${d.what} ${d.where} ${d.text}`.toLowerCase().includes(term));
  const rows = found.filter((d) => kind === "all" || d.kind === kind);
  const n = (k) => found.filter((d) => k === "all" || d.kind === k).length;
  const when = (left) => left === 0 ? "today"
    : left < 0 ? `${days(-left)} overdue` : `in ${days(left)}`;

  return (
    <>
      <Eyebrow meta={data.scope === "mine" ? "my projects" : "all projects"}>
        Deadlines</Eyebrow>
      <section style={card}>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                      alignItems: "center", marginBottom: 8 }}>
          <button style={pill(kind === "all")} onClick={() => setKind("all")}>
            All · {n("all")}</button>
          {DUE_KINDS.filter(([k]) => n(k) > 0 || kind === k).map(([k, label]) => (
            <button key={k} style={pill(kind === k)}
                    onClick={() => setKind(k)}>{label} · {n(k)}</button>))}
        </div>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap",
                      alignItems: "center", marginBottom: 10 }}>
          <input value={q} onChange={(e) => setQ(e.target.value)}
                 placeholder="Project, site, client or reference"
                 aria-label="Find a deadline"
                 style={{ ...inputStyle, flex: "1 1 220px", maxWidth: 320 }} />
          {switcher}
        </div>
        <div style={{ overflowX: "auto", opacity: busy ? 0.6 : 1 }}>
          <table style={{ width: "100%", borderCollapse: "collapse" }}>
            <thead><tr>
              <th style={th}>Date</th>
              <th style={th} />
              <th style={th}>What</th>
              <th style={th}>Project</th>
              <th style={{ ...th, textAlign: "right" }}>Amount</th>
            </tr></thead>
            <tbody>
              {SPANS.map(([label, within]) => {
                const mine = rows.filter((d) => within(d.left));
                if (!mine.length) return null;
                const late = label === "Overdue";
                return (
                  <Fragment key={label}>
                    <tr>
                      <td colSpan={5}
                          style={{ ...td, fontWeight: 700, fontSize: 12.5,
                                   background: late ? "#fdecea"
                                     : "var(--sky-soft,#eef4f9)",
                                   color: late ? "var(--red-fg)"
                                               : "var(--navy)",
                                   borderTop:
                                     "2px solid var(--sp-border,#d8e1e8)" }}>
                        {label}
                        <span style={{ fontWeight: 400, marginLeft: 8,
                                       color: "var(--muted)", fontSize: 12 }}>
                          {mine.length}</span>
                      </td>
                    </tr>
                    {mine.map((d, i) => (
                      <tr key={`${label}-${i}`} style={{ cursor: "pointer" }}
                          title="Open it" onClick={() => onOpen(d.open)}>
                        <td style={{ ...td, whiteSpace: "nowrap" }}>
                          <span style={{ fontWeight: 600 }}>{day(d.on)}</span>
                          <div style={{ fontSize: 11.5,
                                        color: d.left < 0 ? "var(--red-fg)"
                                          : d.left <= 7 ? "var(--amber-fg)"
                                          : "var(--muted)" }}>
                            {when(d.left)}</div>
                        </td>
                        <td style={{ ...td, whiteSpace: "nowrap" }}>
                          <Chip tone={DUE_TONE[d.kind] || "info"}>
                            {DUE_LABEL[d.kind] || d.kind}</Chip></td>
                        <td style={{ ...td, maxWidth: 460 }}>
                          <span style={{ fontWeight: 600,
                                         color: "var(--navy)" }}>{d.what}</span>
                          <div style={{ fontSize: 12, color: "var(--muted)" }}>
                            {d.text}</div>
                        </td>
                        <td style={{ ...td, fontSize: 12.5 }}>{d.where}</td>
                        <td style={{ ...td, textAlign: "right",
                                     whiteSpace: "nowrap",
                                     fontVariantNumeric: "tabular-nums" }}>
                          {d.amount != null
                            ? `${d.currency} ${money(d.amount)}` : ""}</td>
                      </tr>))}
                  </Fragment>);
              })}
              {rows.length === 0 && (
                <tr><td colSpan={5} style={{ ...td, color: "var(--muted)" }}>
                  {term ? `Nothing matches "${q.trim()}".`
                        : "No dates on record."}</td></tr>)}
            </tbody>
          </table>
        </div>
        <p style={{ fontSize: 11.5, color: "var(--muted)", margin: "8px 0 0" }}>
          A payment falls due on the client's credit period from the day
          the claim was certified. The next claim is taken as a month on
          from the day the last one ran to, and drops off once it is being
          written. Completion is the contract date, or the date an
          extension of time moved it to. A notice of delay is counted from
          the day the delay began, on the project's notice period.
        </p>
      </section>
    </>
  );
}
