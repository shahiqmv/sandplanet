import { useEffect, useRef, useState } from "react";
import { apiUpload } from "./api.js";
import { Btn, Chip, ghostButton, inputStyle, td, th } from "./ui.jsx";

/* The client's own Excel files, priced in Excel (owner 2026-12-13).
 *
 * Most enquiries arrive as the client's bill in Excel — a workbook for each
 * bill, a sheet for each section, a summary in each and a grand summary over
 * them. The QS prices in those files and sends the same files back, so the
 * bill here follows the files: choose the whole set, see what each holds and
 * whether it agrees with its own totals, then load. The same files are read
 * again whenever the rates in them change.
 *
 * Nothing is written until Load is pressed. The reading is exact — no model
 * is involved. Rules live in core/boq_workbook.py.
 */
const num = (v) => (v == null ? "—" : Number(v).toLocaleString(undefined,
  { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const small = { fontSize: 12, color: "var(--muted)" };
const right = { ...td, textAlign: "right", whiteSpace: "nowrap",
                fontVariantNumeric: "tabular-nums" };

function Agrees({ ok }) {
  if (ok == null) return <Chip tone="info">No total to check against</Chip>;
  return ok
    ? <Chip tone="ok">Agrees with the workbook</Chip>
    : <Chip tone="alert">Differs from the workbook</Chip>;
}

export default function BoqWorkbooks({ root, currency, onClose, onLoaded }) {
  const [files, setFiles] = useState([]);       // the File objects chosen
  const [plan, setPlan] = useState(null);
  const [choices, setChoices] = useState({});   // file name → {into, name}
  const [open, setOpen] = useState({});         // file name → sections shown
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const pick = useRef(null);

  useEffect(() => {
    const esc = (e) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [onClose]);

  async function send(list, picked, commit) {
    const fd = new FormData();
    for (const f of list) fd.append("files", f);
    fd.append("choices", JSON.stringify(picked));
    if (commit) fd.append("commit", "1");
    return apiUpload(`${root}/boq/workbooks`, fd);
  }

  async function look(list, picked = choices) {
    if (!list.length) return;
    setBusy(true); setError(null);
    try { setPlan(await send(list, picked, false)); }
    catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }

  function choose(list) {
    const all = [...list];
    setFiles(all); setChoices({}); setPlan(null);
    look(all, {});
  }

  function setChoice(name, change) {
    const next = { ...choices, [name]: { ...(choices[name] || {}), ...change } };
    setChoices(next);
    // where a file goes changes what loading it would do
    if ("into" in change) look(files, next);
  }

  async function load() {
    setBusy(true); setError(null);
    try {
      const out = await send(files, choices, true);
      onLoaded(out);
    } catch (e) { setError(e.message); setBusy(false); }
  }

  const bills = (plan?.files || []).filter((f) => f.kind === "bill");
  const going = bills.filter((f) => !f.skip);
  const differs = going.filter((f) => f.agrees === false
    || f.grand?.agrees === false);

  return (
    <div onClick={onClose}
         style={{ position: "fixed", inset: 0, zIndex: 80, display: "flex",
                  alignItems: "flex-start", justifyContent: "center",
                  background: "rgba(10,20,30,0.5)",
                  padding: "56px 12px 12px", overflowY: "auto" }}>
      <div onClick={(e) => e.stopPropagation()} role="dialog"
           aria-label="Client's Excel files"
           style={{ background: "#fff", borderRadius: 10,
                    width: "min(940px, 100%)", padding: "14px 18px",
                    boxShadow: "0 12px 40px rgba(0,0,0,0.25)" }}>
        <div style={{ display: "flex", gap: 10, alignItems: "baseline" }}>
          <strong style={{ fontSize: 15, color: "var(--sp-navy)" }}>
            Client's Excel files</strong>
          <button style={{ ...ghostButton, padding: "3px 10px", fontSize: 12,
                           marginLeft: "auto" }} onClick={onClose}>✕</button>
        </div>
        <p style={{ fontSize: 12.5, color: "var(--muted)", margin: "6px 0 10px" }}>
          For a tender priced in the client's own workbooks. Choose the whole
          set together — every bill and the grand summary. Each workbook
          becomes a BOQ here and each of its sections a bill, exactly as
          typed, and is checked against the workbook's own totals. When the
          rates change, choose the files again and the BOQs follow.</p>

        <div style={{ display: "flex", gap: 10, alignItems: "center",
                      flexWrap: "wrap" }}>
          <Btn onClick={() => pick.current?.click()} disabled={busy}>
            {files.length ? "Choose other files" : "Choose the files"}</Btn>
          <input ref={pick} type="file" accept=".xlsx,.xlsm" multiple
                 style={{ display: "none" }}
                 onChange={(e) => { choose(e.target.files); e.target.value = ""; }} />
          {busy && <span style={small}>Reading…</span>}
          {!busy && files.length > 0 && plan && (
            <span style={small}>{files.length} file
              {files.length === 1 ? "" : "s"} read · nothing is saved until
              you press Load</span>)}
        </div>

        {error && (
          <div style={{ color: "#c0392b", fontSize: 13, marginTop: 10 }}>
            {error}</div>)}
        {plan?.blocked && (
          <div style={{ marginTop: 10, padding: "8px 10px", borderRadius: 8,
                        background: "#fdf3f2", fontSize: 13 }}>
            {plan.blocked}</div>)}
        {plan?.our_format && bills.length > 0 && (
          <div style={{ marginTop: 10, fontSize: 12.5, color: "#8a6d00" }}>
            This tender is marked as submitted on our own bill. If these
            files are what goes to the client, the Director or Admin can
            change that under Actions → Edit details.</div>)}

        {(plan?.files || []).map((f) => (
          <div key={f.name}
               style={{ marginTop: 12, border: "1px solid #e3e9ee",
                        borderRadius: 8, padding: "10px 12px",
                        opacity: f.skip ? .55 : 1 }}>
            <div style={{ display: "flex", gap: 8, alignItems: "baseline",
                          flexWrap: "wrap" }}>
              <strong style={{ fontSize: 13.5 }}>{f.name}</strong>
              {f.kind === "summary" && <Chip tone="info">Grand summary</Chip>}
              {f.kind === "none" && <Chip tone="alert">Not read</Chip>}
              {f.kind === "bill" && (f.into
                ? <Chip tone="warn">Updates a BOQ</Chip>
                : <Chip tone="ok">New BOQ</Chip>)}
            </div>

            {f.kind === "none" && (
              <div style={{ fontSize: 12.5, marginTop: 4 }}>
                This file {f.why}. Nothing will be taken from it.</div>)}
            {f.kind === "summary" && (
              <div style={{ fontSize: 12.5, marginTop: 4 }}>
                No bill of quantities in it — it is used to check each
                bill's total, and kept with the tender's documents.
                {f.tax?.rate ? ` It carries ${f.tax.label}.` : ""}</div>)}

            {f.kind === "bill" && (<>
              <div style={{ display: "flex", gap: 10, flexWrap: "wrap",
                            alignItems: "center", marginTop: 6,
                            fontSize: 12.5 }}>
                <label>Goes to{" "}
                  <select value={f.skip ? "skip" : (f.into || "new")}
                          disabled={busy}
                          onChange={(e) => setChoice(f.name, {
                            into: e.target.value === "new" || e.target.value === "skip"
                              ? e.target.value : Number(e.target.value) })}
                          style={{ ...inputStyle, width: "auto",
                                   padding: "2px 6px", fontSize: 12.5 }}>
                    <option value="new">a new BOQ</option>
                    {plan.boqs.map((b) => (
                      <option key={b.id} value={b.id}>{b.name} — update it
                      </option>))}
                    <option value="skip">nowhere — leave it out</option>
                  </select></label>
                {!f.into && !f.skip && (
                  <label>named{" "}
                    <input value={choices[f.name]?.name ?? f.boq_name}
                           maxLength={80} disabled={busy}
                           onChange={(e) => setChoice(f.name,
                             { name: e.target.value })}
                           style={{ ...inputStyle, width: 300,
                                    padding: "2px 8px", fontSize: 12.5 }} />
                  </label>)}
              </div>

              <div style={{ display: "flex", gap: 14, flexWrap: "wrap",
                            alignItems: "baseline", marginTop: 8,
                            fontSize: 13 }}>
                <span>{f.sections.length} section
                  {f.sections.length === 1 ? "" : "s"} · {f.lines} lines</span>
                <span><strong>{currency} {num(f.total)}</strong></span>
                <Agrees ok={f.agrees} />
                {f.agrees === false && (
                  <span style={{ color: "#c0392b", fontSize: 12.5 }}>
                    workbook {num(f.workbook_total)}</span>)}
                {f.unpriced > 0 && (
                  <Chip tone="warn">{f.unpriced} line
                    {f.unpriced === 1 ? "" : "s"} with no rate</Chip>)}
              </div>
              {f.grand && (
                <div style={{ fontSize: 12.5, marginTop: 4,
                              color: f.grand.agrees ? "#1a7f37" : "#c0392b" }}>
                  {f.grand.agrees
                    ? `The grand summary carries the same figure for it.`
                    : `The grand summary carries ${currency} `
                      + `${num(f.grand.amount)} for "${f.grand.label}" — `
                      + `not what this file comes to.`}</div>)}
              {f.addons.length > 0 && (
                <div style={{ ...small, marginTop: 4 }}>
                  Added on its summary sheet, each loaded as a bill of one
                  line: {f.addons.map((a) =>
                    `${a.label.split(/ [-(]/)[0]} ${num(a.amount)}`)
                    .join(" · ")}
                  {f.tax ? ` · ${f.tax.label} is left to the offer's own `
                    + "GST line" : ""}</div>)}
              {f.change && (
                <div style={{ fontSize: 12.5, marginTop: 6, padding: "6px 8px",
                              borderRadius: 6, background: "#f6f9fb" }}>
                  Against the BOQ as it stands:{" "}
                  <strong>{f.change.rates}</strong> rate
                  {f.change.rates === 1 ? "" : "s"} changed ·{" "}
                  <strong>{f.change.quantities}</strong> quantit
                  {f.change.quantities === 1 ? "y" : "ies"} changed ·{" "}
                  <strong>{f.change.added}</strong> line
                  {f.change.added === 1 ? "" : "s"} added ·{" "}
                  <strong>{f.change.removed}</strong> removed · total{" "}
                  {Number(f.change.by) === 0 ? "unchanged"
                    : `${Number(f.change.by) > 0 ? "up" : "down"} ${currency} `
                      + num(Math.abs(Number(f.change.by)))}
                  {" "}(was {num(f.change.was)})</div>)}
              {f.left_out.length > 0 && (
                <div style={{ fontSize: 12.5, marginTop: 4, color: "#8a6d00" }}>
                  Sheets left out: {f.left_out.map((s) =>
                    `${s.sheet} (${s.why})`).join("; ")}</div>)}

              <button style={{ ...ghostButton, padding: "1px 10px",
                               fontSize: 12, marginTop: 8 }}
                      onClick={() => setOpen({ ...open, [f.name]: !open[f.name] })}>
                {open[f.name] ? "Hide the sections" : "Show the sections"}
                {f.sections.some((s) => s.agrees === false)
                  ? " — some differ" : ""}</button>
              {open[f.name] && (
                <table style={{ borderCollapse: "collapse", fontSize: 12.5,
                                width: "100%", marginTop: 6 }}>
                  <thead><tr>
                    <th style={th}>Section</th>
                    <th style={{ ...th, textAlign: "right" }}>Lines</th>
                    <th style={{ ...th, textAlign: "right" }}>No rate</th>
                    <th style={{ ...th, textAlign: "right" }}>As read</th>
                    <th style={{ ...th, textAlign: "right" }}>Workbook</th>
                    <th style={th}></th>
                  </tr></thead>
                  <tbody>
                    {f.sections.map((s) => (
                      <tr key={s.sheet}>
                        <td style={td}>{s.name}
                          <div style={small}>sheet {s.sheet}
                            {s.sums ? ` · ${s.sums} entered as a sum` : ""}
                            {s.odd_rows.length
                              ? ` · amount is not qty × rate on row`
                                + `${s.odd_rows.length === 1 ? "" : "s"} `
                                + s.odd_rows.slice(0, 8).join(", ")
                              : ""}</div></td>
                        <td style={right}>{s.lines}</td>
                        <td style={right}>{s.unpriced || ""}</td>
                        <td style={right}>{num(s.amount)}</td>
                        <td style={right}>{num(s.workbook)}</td>
                        <td style={td}>{s.agrees == null ? ""
                          : s.agrees ? <span style={{ color: "#1a7f37" }}>✓</span>
                          : <span style={{ color: "#c0392b" }}>differs</span>}
                        </td>
                      </tr>))}
                  </tbody>
                </table>)}
            </>)}
          </div>))}

        {plan && bills.length > 0 && (
          <div style={{ display: "flex", gap: 10, alignItems: "center",
                        marginTop: 14, flexWrap: "wrap" }}>
            <Btn onClick={load}
                 disabled={busy || !going.length || !!plan.blocked}>
              {busy ? "Working…" : `Load ${going.length} BOQ`
                + `${going.length === 1 ? "" : "s"}`}</Btn>
            <button style={{ ...ghostButton, padding: "4px 12px" }}
                    onClick={onClose}>Cancel</button>
            {differs.length > 0 && (
              <span style={{ fontSize: 12.5, color: "#c0392b" }}>
                {differs.length} file{differs.length === 1 ? "" : "s"} do
                not agree with the workbook's own totals — it can still be
                loaded, and each BOQ will say so.</span>)}
          </div>)}
        {plan && bills.length === 0 && (
          <p style={{ fontSize: 13, marginTop: 12 }}>
            None of these files has a bill of quantities that could be read.
          </p>)}
      </div>
    </div>);
}

/* On a BOQ's own tab: the workbook its lines were read from, and how that
 * reading compared with the workbook's totals. */
export function WorkbookSource({ source, currency, canRead, onReadAgain }) {
  if (!source) return null;
  const c = source.check || {};
  const when = source.read_at ? String(source.read_at).slice(0, 10) : "";
  return (
    <div style={{ display: "flex", gap: 10, alignItems: "baseline",
                  flexWrap: "wrap", fontSize: 12.5, margin: "6px 0 2px",
                  padding: "6px 10px", borderRadius: 8,
                  background: "#f6f9fb" }}>
      <span>Read from{" "}
        {source.href
          ? <a href={source.href} target="_blank" rel="noreferrer">
              {source.file}</a>
          : <strong>{source.file}</strong>}
        <span style={small}> · {when}{source.read_by
          ? ` · ${source.read_by}` : ""}</span></span>
      <Agrees ok={c.agrees} />
      {c.agrees === false && (
        <span style={{ color: "#c0392b" }}>
          read {currency} {num(c.total)}, workbook {num(c.workbook_total)}
        </span>)}
      {c.grand && c.grand.agrees === false && (
        <span style={{ color: "#c0392b" }}>
          grand summary carries {num(c.grand.amount)}</span>)}
      {c.unpriced > 0 && (
        <Chip tone="warn">{c.unpriced} line{c.unpriced === 1 ? "" : "s"}
          {" "}with no rate</Chip>)}
      {canRead && (
        <button style={{ ...ghostButton, padding: "1px 10px", fontSize: 12,
                         marginLeft: "auto" }} onClick={onReadAgain}
                title={"Choose the workbook again after pricing it further "
                  + "— this BOQ follows the file"}>
          Read the files again</button>)}
    </div>);
}
