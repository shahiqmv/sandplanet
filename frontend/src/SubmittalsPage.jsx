import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import { QA_LABELS } from "./QADocs.jsx";
import { Btn, StatusChip, card, inputStyle, td, th } from "./ui.jsx";

// The order the work happens in, not alphabetical.
const TYPES = ["IR", "MAR", "SD", "MS", "MXD", "BBS", "TWD", "MOC", "ABD",
               "GS"];

// Short labels for the type filter and the register's Type column — everyone
// on site says "IR" and "MAR" out loud anyway.
const SHORT = {
  IR: "Inspections", MAR: "Materials", SD: "Shop Drawings",
  MS: "Method Statements", MXD: "Mix Designs", BBS: "Bar Bending",
  TWD: "Temporary Works", MOC: "Mock-ups", ABD: "As-Builts",
  GS: "General",
};

// What each one is for, in the words a site engineer would use to choose.
const WHAT = {
  IR: "Ask the client to inspect finished work",
  MAR: "A material or product, for approval before ordering",
  SD: "Shop drawings, for approval before fabrication",
  MS: "How a piece of work will be carried out",
  MXD: "A concrete mix, with its trial results",
  BBS: "Bar schedules for a structural element",
  TWD: "Formwork, falsework, shoring or scaffold design",
  MOC: "A built sample to agree the standard of work",
  ABD: "Record drawings of what was built",
  GS: "Anything else: a calculation, comparison, report or proposal",
};

const STATES = [["", "All"], ["open", "Open"],
                ["with_client", "With client"], ["settled", "Settled"]];

const PAGE = 40;

// What the submittal is about, wherever that particular type keeps it. Every
// type has a different "subject" field; the register is unreadable without it.
function subjectOf(d) {
  const p = d.payload || {};
  return p.work_description || p.material_description || p.drawing_title
    || p.document_title || p.statement_title
    || p.mockup_title || p.title || p.method_title || p.element
    || p.structure || p.description || p.discipline || "";
}

function FilterChip({ on, children, ...props }) {
  return (
    <button {...props}
      style={{ padding: "5px 12px", borderRadius: 999, fontSize: 12.5,
               cursor: "pointer", fontFamily: "inherit",
               fontWeight: on ? 700 : 500,
               border: `1px solid ${on ? "var(--navy)" : "var(--line)"}`,
               background: on ? "var(--navy)" : "transparent",
               color: on ? "#fff" : "var(--muted)" }}>
      {children}
    </button>
  );
}

// One button for every kind of submittal. There was a button per type across
// the top of the page — nine of them, a full line, and one more for each type
// to come (owner 2026-11-30). The list names each type in full and says what
// it is for, which a row of codes never did.
function NewSubmittal({ onPick }) {
  const [open, setOpen] = useState(false);
  const box = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const away = (e) => {
      if (box.current && !box.current.contains(e.target)) setOpen(false);
    };
    const esc = (e) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);
  return (
    <div ref={box} style={{ position: "relative" }}>
      <Btn variant="navy" aria-haspopup="menu" aria-expanded={open}
           onClick={() => setOpen((o) => !o)}>
        + New submittal ▾</Btn>
      {open && (
        <div role="menu"
             style={{ position: "absolute", top: "calc(100% + 6px)", left: 0,
                      zIndex: 40, width: 380, maxWidth: "calc(100vw - 48px)",
                      maxHeight: "70vh", overflowY: "auto",
                      background: "var(--paper)", borderRadius: 12,
                      border: "1px solid var(--line)", padding: 6,
                      boxShadow: "0 8px 28px rgba(24,36,48,.16)" }}>
          {TYPES.map((t) => (
            <button key={t} role="menuitem" className="submittal-pick"
                    onClick={() => { setOpen(false); onPick(t); }}
                    style={{ display: "flex", gap: 10, width: "100%",
                             alignItems: "baseline", textAlign: "left",
                             padding: "8px 10px", border: 0, borderRadius: 8,
                             background: "transparent", cursor: "pointer",
                             fontFamily: "inherit",
                             borderTop: t === "GS"
                               ? "1px solid var(--line)" : 0 }}>
              <span style={{ width: 40, flex: "none", fontWeight: 700,
                             fontSize: 12.5, color: "var(--navy)" }}>{t}</span>
              <span>
                <span style={{ display: "block", fontSize: 13.5,
                               fontWeight: 600, color: "var(--ink, #1c2b36)" }}>
                  {QA_LABELS[t]}</span>
                <span style={{ display: "block", fontSize: 12,
                               color: "var(--muted)", marginTop: 1 }}>
                  {WHAT[t]}</span>
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export default function SubmittalsPage({ site, project, me, onOpenDoc,
                                         onNewQa, onClose }) {
  const [data, setData] = useState(null);
  const [type, setType] = useState("");
  const [state, setState] = useState("");
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(true);
  const canRaise = ["SITE_ENGINEER", "PM", "DIRECTOR", "ADMIN"]
    .includes(me.role);

  // Typing shouldn't fire a request per keystroke against a register that
  // scans payloads.
  useEffect(() => {
    const t = setTimeout(() => { setSearch(q); setOffset(0); }, 350);
    return () => clearTimeout(t);
  }, [q]);

  const load = useCallback(() => {
    setBusy(true);
    const params = new URLSearchParams({ site: site.id, limit: PAGE,
                                         offset });
    if (type) params.set("types", type);
    if (state) params.set("state", state);
    if (search) params.set("q", search);
    if (project) params.set("project", project.id);
    api(`/registers/submittals?${params}`)
      .then(setData)
      .catch(() => setData({ results: [], total: 0 }))
      .finally(() => setBusy(false));
  }, [site.id, project, type, state, search, offset]);

  useEffect(() => { load(); }, [load]);

  const rows = data?.results || [];
  const total = data?.total || 0;
  const counts = data?.counts;
  const countOf = (t) =>
    counts?.types?.find((c) => c.doc_type === t)?.total || 0;

  return (
    <section style={{ ...card, padding: 24 }}>
      <div style={{ display: "flex", alignItems: "baseline", gap: 12,
                    flexWrap: "wrap", marginBottom: 4 }}>
        <h2 style={{ margin: 0, color: "var(--navy)" }}>
          Submittals — {site.code}
        </h2>
        {counts && (
          <span style={{ fontSize: 13, color: "var(--muted)" }}>
            {project ? `${project.code} · ` : ""}{counts.total} on record
            {counts.open > 0 && <> · <b style={{ color: "var(--amber-fg)" }}>
              {counts.open} open</b></>}
            {counts.with_client > 0 && <> · {counts.with_client} with the
              client</>}
          </span>
        )}
        <button onClick={onClose}
                style={{ marginLeft: "auto", background: "transparent",
                         border: "1px solid #BFD6E6", borderRadius: 8,
                         padding: "6px 14px", cursor: "pointer",
                         fontFamily: "inherit", color: "var(--navy)" }}>
          Close
        </button>
      </div>

      {/* One row: raise, narrow by type, narrow by state, search. */}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                    alignItems: "center", margin: "14px 0 14px" }}>
        {canRaise && <NewSubmittal onPick={onNewQa} />}
        <select value={type} aria-label="Type of submittal"
                onChange={(e) => { setType(e.target.value); setOffset(0); }}
                style={{ ...inputStyle, width: "auto", minWidth: 190 }}>
          <option value="">All types{counts ? ` (${counts.total})` : ""}</option>
          {TYPES.map((t) => (
            <option key={t} value={t}>
              {SHORT[t]}{countOf(t) ? ` (${countOf(t)})` : ""}</option>
          ))}
        </select>
        <span style={{ width: 1, height: 20, background: "var(--line)",
                       margin: "0 2px" }} />
        {STATES.map(([v, label]) => (
          <FilterChip key={v} on={state === v}
                      onClick={() => { setState(v); setOffset(0); }}>
            {label}
          </FilterChip>
        ))}
        <input value={q} onChange={(e) => setQ(e.target.value)}
               placeholder="Search reference or content…"
               style={{ ...inputStyle, width: 240, marginLeft: "auto" }} />
      </div>

      {busy && !data && (
        <p style={{ color: "var(--muted)", fontSize: 13.5 }}>Loading…</p>
      )}

      {data && rows.length === 0 && (
        <p style={{ color: "var(--muted)", fontSize: 13.5 }}>
          {total === 0 && !search && !type && !state
            ? "No submittals raised for this site yet."
            : "Nothing matches those filters."}
        </p>
      )}

      {rows.length > 0 && (
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", borderCollapse: "collapse",
                          opacity: busy ? 0.55 : 1 }}>
            <thead>
              <tr>
                <th style={th}>Ref</th>
                <th style={th}>Type</th>
                <th style={th}>Date</th>
                <th style={th}>Project</th>
                <th style={th}>Subject</th>
                <th style={{ ...th, textAlign: "right" }}>Status</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((d) => (
                <tr key={d.ref}>
                  <td style={{ ...td, width: 140 }}>
                    <a href="#" onClick={(e) => { e.preventDefault();
                                                  onOpenDoc(d.ref); }}
                       style={{ color: "var(--sp-navy)", fontWeight: 600 }}>
                      {d.ref}
                    </a>
                  </td>
                  <td style={{ ...td, width: 130, color: "var(--muted)",
                               fontSize: 12.5 }}>
                    {SHORT[d.doc_type] || d.doc_type}
                  </td>
                  <td style={{ ...td, width: 100 }}>{d.doc_date}</td>
                  <td style={{ ...td, width: 90, fontSize: 12.5 }}
                      title={d.project_title || ""}>
                    {d.project_code
                      || <span style={{ color: "var(--faint)" }}>—</span>}
                  </td>
                  <td style={td}>{subjectOf(d).slice(0, 90)}</td>
                  <td style={{ ...td, textAlign: "right",
                               whiteSpace: "nowrap" }}>
                    {(d.attachments || []).some(
                      (a) => a.kind === "SIGNED_COPY") && (
                      <span title="The signed copy is filed"
                            style={{ fontSize: 11.5, color: "#1e7a3c",
                                     marginRight: 8 }}>
                        ✓ signed copy
                      </span>
                    )}
                    <StatusChip status={d.is_void ? "VOID" : d.status} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {total > PAGE && (
        <div style={{ display: "flex", alignItems: "center", gap: 12,
                      marginTop: 14 }}>
          <span style={{ fontSize: 12.5, color: "var(--muted)" }}>
            {offset + 1}–{Math.min(offset + PAGE, total)} of {total}
          </span>
          <span style={{ marginLeft: "auto", display: "flex", gap: 8 }}>
            <Btn variant="secondary" disabled={offset === 0}
                 onClick={() => setOffset(Math.max(offset - PAGE, 0))}>
              Previous</Btn>
            <Btn variant="secondary" disabled={offset + PAGE >= total}
                 onClick={() => setOffset(offset + PAGE)}>
              Next</Btn>
          </span>
        </div>
      )}
    </section>
  );
}
