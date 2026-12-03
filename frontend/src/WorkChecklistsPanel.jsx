// Work checklists (owner 2026-12-02). Specialised works — screeds, tiling,
// pool waterproofing and finishes, plant rooms, roofs, thatch — are done to a
// checklist: generated here for one job, printed, handed to the foreman or
// supervisor,
// ticked and signed by hand, and its signed copy uploaded with how it came
// out. The ticks stay on paper; the app keeps the result and any check that
// failed, and a failed check can be raised as a non-conformance. QA/QC (or
// the site's PM) verifies. The library of works is kept by QA/QC, the site
// engineers and the PMs (owner 2026-12-03).
import { Fragment, useCallback, useEffect, useState } from "react";
import { api, apiUpload } from "./api.js";
import { Btn, Chip, card, inputStyle, td, th } from "./ui.jsx";

const fmtDay = (s) => (s ? new Date(String(s).slice(0, 10) + "T00:00").toLocaleDateString(undefined, { day: "2-digit", month: "short", year: "numeric" }) : "");
const TONE = { DRAFT: "info", PRINTED: "warn", SIGNED: "warn", VERIFIED: "ok", FAILED: "alert", CANCELLED: "info" };
const RESULT_TONE = { PASS: "ok", REMARKS: "warn", FAIL: "alert" };
const RESULTS = [["PASS", "Passed"], ["REMARKS", "Passed with remarks"], ["FAIL", "Failed"]];
const SEVERITIES = [["MINOR", "Minor"], ["MAJOR", "Major"], ["CRITICAL", "Critical"]];
const muted = { fontSize: 12.5, color: "var(--muted)" };
const label = { fontSize: 13, display: "block" };
const Err = ({ children }) => (children ? <p style={{ color: "var(--red-fg)", fontSize: 13, margin: "6px 0 0" }}>{children}</p> : null);

function today() {
  const t = new Date();
  return `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, "0")}-${String(t.getDate()).padStart(2, "0")}`;
}

function HoldMark() {
  return <span title="Hold point — the work stops here until the engineer has inspected and initialled"
               style={{ fontSize: 10.5, fontWeight: 700, letterSpacing: ".04em", padding: "1px 6px", borderRadius: 4, marginLeft: 6,
                        background: "var(--amber-bg)", color: "var(--amber-fg)", whiteSpace: "nowrap" }}>HOLD</span>;
}

// The checks of a work, stage by stage. `numbered` rows carry the sheet's
// own numbers; a library work is numbered here the same way.
function Checks({ stages }) {
  let n = 0;
  return (
    <div style={{ display: "grid", gap: 10 }}>
      {stages.map((st, i) => (
        <div key={i}>
          <div style={{ fontWeight: 700, fontSize: 12.5, color: "var(--navy)", marginBottom: 2 }}>{st.name}</div>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12.5 }}>
            <tbody>
              {st.checks.map((ch, j) => {
                n += 1;
                return (
                  <tr key={j}>
                    <td style={{ ...td, padding: "3px 6px", width: 30, color: "var(--muted)", verticalAlign: "top" }}>{ch.no || n}</td>
                    <td style={{ ...td, padding: "3px 6px", verticalAlign: "top" }}>{ch.text}{ch.hold && <HoldMark />}</td>
                    <td style={{ ...td, padding: "3px 6px", width: "42%", color: "var(--muted)", verticalAlign: "top" }}>{ch.criterion}</td>
                  </tr>);
              })}
            </tbody>
          </table>
        </div>))}
    </div>
  );
}

// ------------------------------------------------------------ new checklist
function Details({ sites, siteFilter, works, initial, onSaved, onCancel }) {
  const editing = !!initial;
  const [site, setSite] = useState(initial?.site || siteFilter || (sites.length === 1 ? sites[0].id : ""));
  const [projects, setProjects] = useState([]);
  const [f, setF] = useState({
    template_id: initial?.template_id || "", project_id: initial?.project_id || "",
    location: initial?.location || "", foreman_name: initial?.foreman_name || "",
    work_date: initial?.work_date || today(), notes: initial?.notes || "" });
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setF((p) => ({ ...p, [k]: e.target.value }));
  useEffect(() => {
    if (!site) { setProjects([]); return; }
    api(`/sites/${site}/projects?status=ACTIVE`).then(setProjects).catch(() => setProjects([]));
  }, [site]);
  const work = works.find((w) => String(w.id) === String(f.template_id));
  async function save(e) {
    e.preventDefault(); setBusy(true); setError(null);
    const body = { ...f, project_id: f.project_id || null };
    try {
      onSaved(editing
        ? await api(`/quality/checklists/${initial.id}`, { method: "PATCH", body })
        : await api("/quality/checklists", { method: "POST", body: { ...body, site } }));
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  }
  return (
    <form onSubmit={save} style={{ ...card, background: "var(--sky-soft)", fontSize: 13 }}>
      <b>{editing ? `Change ${initial.ref}` : "New work checklist"}</b>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(230px, 1fr))", gap: "8px 14px", marginTop: 8 }}>
        {!editing && (
          <label style={label}>Site
            <select style={inputStyle} value={site} onChange={(e) => { setSite(e.target.value); setF((p) => ({ ...p, project_id: "" })); }} required>
              <option value="">Choose…</option>
              {sites.map((s) => <option key={s.id} value={s.id}>{s.code} — {s.name}</option>)}
            </select></label>)}
        {!editing && (
          <label style={label}>Work
            <select style={inputStyle} value={f.template_id} onChange={set("template_id")} required>
              <option value="">Choose…</option>
              {works.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
            </select></label>)}
        <label style={label}>Project <span style={muted}>(if the site has more than one)</span>
          <select style={inputStyle} value={f.project_id || ""} onChange={set("project_id")}>
            <option value="">—</option>
            {projects.map((p) => <option key={p.id} value={p.id}>{p.code} — {p.title}</option>)}
          </select></label>
        <label style={label}>Where — the villa, pool or room
          <input style={inputStyle} value={f.location} onChange={set("location")} placeholder="Villa 12 — pool" required /></label>
        <label style={label}>Foreman or supervisor
          <input style={inputStyle} value={f.foreman_name} onChange={set("foreman_name")} required /></label>
        <label style={label}>Date the work starts
          <input type="date" style={inputStyle} value={f.work_date || ""} onChange={set("work_date")} required /></label>
      </div>
      <label style={{ ...label, marginTop: 8 }}>Notes for the foreman or supervisor <span style={muted}>(printed on the sheet)</span>
        <textarea style={{ ...inputStyle, minHeight: 46 }} value={f.notes} onChange={set("notes")} /></label>
      {work && !editing && (
        <div style={{ ...muted, marginTop: 6 }}>
          {work.checks} checks, {work.holds} hold point{work.holds === 1 ? "" : "s"} · revision {work.revision}
          {work.scope ? ` · ${work.scope}` : ""}
        </div>)}
      {editing && initial.status === "PRINTED" && <div style={{ ...muted, marginTop: 6 }}>The sheet has been printed — after a change it must be printed again.</div>}
      <Err>{error}</Err>
      <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
        <Btn type="submit" disabled={busy}>{editing ? "Save" : "Generate the checklist"}</Btn>
        <Btn type="button" variant="secondary" onClick={onCancel}>Cancel</Btn>
      </div>
    </form>
  );
}

// ---------------------------------------------------------- signed sheet in
function UploadForm({ c, onChanged }) {
  const [result, setResult] = useState("");
  const [signedOn, setSignedOn] = useState(today());
  const [failed, setFailed] = useState([]);          // [{no, note}]
  const [remarks, setRemarks] = useState("");
  const [holds, setHolds] = useState(false);
  const [files, setFiles] = useState([]);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const all = c.stages.flatMap((st) => st.checks);
  const taken = new Set(failed.map((x) => String(x.no)));
  const setRow = (i, k, v) => setFailed((rows) => rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)));
  async function upload() {
    if (!result) { setError("Say how the sheet came out."); return; }
    if (!files.length) { setError("Choose the signed sheet — a PDF or a photo of each page."); return; }
    const rows = failed.filter((x) => x.no);
    setBusy(true); setError(null);
    const fd = new FormData();
    [...files].forEach((x) => fd.append("files", x));
    fd.append("result", result);
    fd.append("signed_on", signedOn);
    fd.append("remarks", remarks);
    fd.append("holds_signed", holds ? "true" : "");
    fd.append("failed_checks", JSON.stringify(rows.map((x) => ({ no: Number(x.no), note: x.note || "" }))));
    try { onChanged(await apiUpload(`/quality/checklists/${c.id}/upload`, fd)); }
    catch (e) { setError(e.message); } finally { setBusy(false); }
  }
  return (
    <div style={{ borderTop: "1px solid var(--line)", marginTop: 10, paddingTop: 8 }}>
      <b>Upload the signed sheet</b>
      <div style={muted}>The ticks stay on the paper. Say here how the sheet came out, and name any check marked "No".</div>
      <div style={{ display: "flex", gap: 16, flexWrap: "wrap", alignItems: "flex-end", marginTop: 8 }}>
        <div>
          <div style={{ fontSize: 13 }}>Result</div>
          <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
            {RESULTS.map(([v, l]) => (
              <label key={v} style={{ fontSize: 13 }}>
                <input type="radio" name={`result-${c.id}`} checked={result === v}
                       onChange={() => { setResult(v); if (v === "FAIL" && !failed.length) setFailed([{ no: "", note: "" }]); if (v !== "FAIL") setFailed([]); }} /> {l}</label>))}
          </div>
        </div>
        <label style={label}>Signed on
          <input type="date" style={{ ...inputStyle, width: 160 }} value={signedOn} max={today()} onChange={(e) => setSignedOn(e.target.value)} /></label>
      </div>
      {result === "FAIL" && (
        <div style={{ marginTop: 8 }}>
          <div style={{ fontSize: 13 }}>Checks that failed</div>
          {failed.map((row, i) => (
            <div key={i} style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 4 }}>
              <select style={{ ...inputStyle, width: 340, maxWidth: "100%" }} value={row.no} onChange={(e) => setRow(i, "no", e.target.value)}>
                <option value="">Check number…</option>
                {all.filter((ch) => String(ch.no) === String(row.no) || !taken.has(String(ch.no))).map((ch) => (
                  <option key={ch.no} value={ch.no}>{ch.no}. {ch.text.length > 70 ? `${ch.text.slice(0, 70)}…` : ch.text}</option>))}
              </select>
              <input style={{ ...inputStyle, flex: 1, minWidth: 200 }} value={row.note} placeholder="What was found"
                     onChange={(e) => setRow(i, "note", e.target.value)} />
              <button type="button" onClick={() => setFailed((rows) => rows.filter((_, j) => j !== i))}
                      style={{ background: "none", border: 0, color: "var(--red-fg)", cursor: "pointer" }}>remove</button>
            </div>))}
          <button type="button" onClick={() => setFailed((rows) => [...rows, { no: "", note: "" }])}
                  style={{ background: "none", border: 0, color: "var(--navy)", cursor: "pointer", fontWeight: 600, padding: "4px 0" }}>+ another failed check</button>
        </div>)}
      {result && result !== "PASS" && (
        <label style={{ ...label, marginTop: 8 }}>{result === "REMARKS" ? "Remarks written on the sheet" : "Remarks (optional)"}
          <textarea style={{ ...inputStyle, minHeight: 46 }} value={remarks} onChange={(e) => setRemarks(e.target.value)} /></label>)}
      {c.holds > 0 && result && result !== "FAIL" && (
        <label style={{ fontSize: 13, display: "block", marginTop: 8 }}>
          <input type="checkbox" checked={holds} onChange={(e) => setHolds(e.target.checked)} /> The engineer has initialled {c.holds === 1 ? "the hold point" : `all ${c.holds} hold points`} on the sheet
        </label>)}
      <div style={{ display: "flex", gap: 10, alignItems: "flex-end", marginTop: 8, flexWrap: "wrap" }}>
        <label style={label}>Signed sheet — PDF or a photo of each page
          <input type="file" multiple accept="application/pdf,image/*" onChange={(e) => setFiles(e.target.files)} style={{ display: "block" }} /></label>
        <Btn onClick={upload} disabled={busy}>Upload</Btn>
      </div>
      <Err>{error}</Err>
    </div>
  );
}

function FailedChecks({ c, onChanged }) {
  const [raising, setRaising] = useState(null);       // check no
  const [severity, setSeverity] = useState("MINOR");
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  async function raise(no) {
    setBusy(true); setError(null);
    try {
      onChanged(await api(`/quality/checklists/${c.id}/ncr`, { method: "POST", body: { no, severity } }));
      setRaising(null);
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  }
  return (
    <div style={{ marginTop: 10 }}>
      <b>Checks that failed</b>
      <table style={{ width: "100%", borderCollapse: "collapse", marginTop: 4 }}>
        <tbody>
          {c.failed_checks.map((x) => (
            <tr key={x.no}>
              <td style={{ ...td, padding: "4px 6px", width: 30, verticalAlign: "top" }}>{x.no}</td>
              <td style={{ ...td, padding: "4px 6px", verticalAlign: "top" }}>
                {x.text}
                <div style={muted}>Acceptable when: {x.criterion || "—"}</div>
                {x.note && <div>Found: {x.note}</div>}
              </td>
              <td style={{ ...td, padding: "4px 6px", width: 250, verticalAlign: "top", textAlign: "right" }}>
                {x.ncr_ref ? <Chip tone="alert">{x.ncr_ref}</Chip>
                  : !c.can_raise_ncr ? <span style={muted}>No non-conformance raised</span>
                  : raising === x.no ? (
                    <span style={{ display: "inline-flex", gap: 6, alignItems: "center" }}>
                      <select style={{ ...inputStyle, width: 110 }} value={severity} onChange={(e) => setSeverity(e.target.value)}>
                        {SEVERITIES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                      </select>
                      <Btn onClick={() => raise(x.no)} disabled={busy}>Raise</Btn>
                      <Btn variant="secondary" onClick={() => setRaising(null)}>No</Btn>
                    </span>)
                  : <Btn variant="secondary" onClick={() => { setRaising(x.no); setSeverity("MINOR"); }}>Raise a non-conformance</Btn>}
              </td>
            </tr>))}
        </tbody>
      </table>
      {c.failed_checks.some((x) => x.ncr_ref) && <div style={muted}>A non-conformance is followed up on the Non-conformance tab.</div>}
      <Err>{error}</Err>
    </div>
  );
}

function ChecklistCard({ id, sites, works, onChanged }) {
  const [c, setC] = useState(null);
  const [editing, setEditing] = useState(false);
  const [showChecks, setShowChecks] = useState(false);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    api(`/quality/checklists/${id}`).then(setC).catch((e) => setError(e.message));
  }, [id]);
  useEffect(load, [load]);
  const changed = (row) => { setC(row); onChanged(row); };
  async function act(action, body) {
    setBusy(true); setError(null);
    try { changed(await api(`/quality/checklists/${id}/${action}`, { method: "POST", body: body || {} })); }
    catch (e) { setError(e.message); } finally { setBusy(false); }
  }
  if (!c) return <div style={{ ...card, background: "var(--sky-soft)", fontSize: 13 }}>{error ? <Err>{error}</Err> : "Loading…"}</div>;
  if (editing) {
    return <Details sites={sites} works={works} initial={c} onCancel={() => setEditing(false)}
                    onSaved={(row) => { setEditing(false); changed(row); }} />;
  }
  const dim = { opacity: .65 };
  return (
    <div style={{ ...card, background: "var(--sky-soft)", marginTop: 4, marginBottom: 8, fontSize: 13 }}>
      {c.return_note && (
        <div style={{ background: "var(--amber-bg)", color: "var(--amber-fg)", padding: "6px 10px", borderRadius: 6, marginBottom: 8 }}>
          Sent back for a better copy: {c.return_note}</div>)}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(250px, 1fr))", gap: "2px 16px" }}>
        <div><span style={dim}>Work</span> {c.work_name} <span style={dim}>rev {c.template_revision}</span></div>
        <div><span style={dim}>Where</span> {c.location}</div>
        <div><span style={dim}>Foreman / supervisor</span> {c.foreman_name}</div>
        {c.project_code && <div><span style={dim}>Project</span> {c.project_code}</div>}
        <div><span style={dim}>Generated by</span> {c.created_by}</div>
        {c.uploaded_at && <div><span style={dim}>Signed sheet</span> {c.uploaded_by} · signed {fmtDay(c.signed_on)}</div>}
        {c.verified_at && <div><span style={dim}>Verified</span> {c.verified_by} · {new Date(c.verified_at).toLocaleString()}</div>}
        {c.references && <div style={{ gridColumn: "1 / -1" }}><span style={dim}>Reference</span> {c.references}</div>}
        {c.notes && <div style={{ gridColumn: "1 / -1" }}><span style={dim}>Notes</span> {c.notes}</div>}
        {c.remarks && <div style={{ gridColumn: "1 / -1" }}><span style={dim}>Remarks</span> {c.remarks}</div>}
      </div>

      <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap", marginTop: 10 }}>
        {c.status !== "CANCELLED" && (
          <a href={`/api/v1/quality/checklists/${c.id}/sheet.pdf`} target="_blank" rel="noreferrer" style={{ fontWeight: 600 }}
             onClick={() => { if (c.status === "DRAFT") setTimeout(() => { load(); onChanged(null); }, 1500); }}>
            ⬇ Print the checklist</a>)}
        {c.signed_copy_url && <a href={c.signed_copy_url} target="_blank" rel="noreferrer" style={{ fontWeight: 600 }}>Signed sheet</a>}
        <button type="button" onClick={() => setShowChecks((v) => !v)}
                style={{ background: "none", border: 0, color: "var(--navy)", cursor: "pointer", fontWeight: 600, padding: 0 }}>
          {showChecks ? "Hide" : "Show"} the {c.checks} checks</button>
        {c.can_verify && (
          <Btn onClick={() => act("verify")} disabled={busy}>
            {c.result === "FAIL" ? "Verify — the work failed" : "Verify"}</Btn>)}
        {c.can_verify && (
          <Btn variant="secondary" disabled={busy}
               onClick={() => { const r = window.prompt("Send the signed sheet back? Say what is wrong with it:"); if (r) act("return", { note: r }); }}>
            Send back</Btn>)}
        {c.can_edit && <Btn variant="secondary" onClick={() => setEditing(true)} disabled={busy}>Change</Btn>}
        {c.can_edit && (
          <Btn variant="secondary" disabled={busy}
               onClick={() => { const r = window.prompt("Cancel this checklist? Reason:"); if (r) act("cancel", { reason: r }); }}>
            Cancel checklist</Btn>)}
      </div>
      {c.status === "DRAFT" && c.can_edit && <div style={{ ...muted, marginTop: 6 }}>Print the checklist and hand it to the foreman or supervisor; the signed sheet is uploaded here when the work is done.</div>}
      {c.status === "SIGNED" && !c.can_verify && <div style={{ ...muted, marginTop: 6 }}>Waiting for QA/QC or the site's PM to verify.</div>}
      {showChecks && <div style={{ marginTop: 10, background: "var(--paper)", border: "1px solid var(--line)", borderRadius: 8, padding: 10 }}><Checks stages={c.stages} /></div>}
      {c.failed_checks.length > 0 && <FailedChecks c={c} onChanged={changed} />}
      {c.can_upload && <UploadForm c={c} onChanged={changed} />}
      <Err>{error}</Err>
    </div>
  );
}

// ------------------------------------------------------------------ library
const blankCheck = () => ({ text: "", criterion: "", hold: false });

function WorkEditor({ work, onSaved, onCancel }) {
  const [name, setName] = useState(work?.name || "");
  const [scope, setScope] = useState(work?.scope || "");
  const [references, setReferences] = useState(work?.references || "");
  const [active, setActive] = useState(work ? work.is_active : true);
  const [stages, setStages] = useState(() => (work
    ? work.stages.map((st) => ({ name: st.name, checks: st.checks.map((ch) => ({ ...ch })) }))
    : [{ name: "Before starting", checks: [blankCheck()] }]));
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const setStage = (i, fn) => setStages((all) => all.map((st, j) => (j === i ? fn(st) : st)));
  const setCheck = (i, k, key, val) => setStage(i, (st) => ({ ...st, checks: st.checks.map((ch, m) => (m === k ? { ...ch, [key]: val } : ch)) }));
  const move = (i, k, by) => setStage(i, (st) => {
    const to = k + by;
    if (to < 0 || to >= st.checks.length) return st;
    const checks = [...st.checks];
    [checks[k], checks[to]] = [checks[to], checks[k]];
    return { ...st, checks };
  });
  async function save(e) {
    e.preventDefault(); setBusy(true); setError(null);
    const body = { name, scope, references, is_active: active,
                   stages: stages.map((st) => ({ name: st.name, checks: st.checks.filter((ch) => ch.text.trim()) })).filter((st) => st.checks.length || st.name.trim()) };
    try {
      onSaved(work
        ? await api(`/quality/checklist-templates/${work.id}`, { method: "PUT", body })
        : await api("/quality/checklist-templates", { method: "POST", body }));
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  }
  const link = { background: "none", border: 0, cursor: "pointer", padding: "2px 4px", fontFamily: "inherit" };
  return (
    <form onSubmit={save} style={{ ...card, background: "var(--sky-soft)", fontSize: 13, marginBottom: 10 }}>
      <b>{work ? `Change — ${work.name}` : "Add a work to the library"}</b>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(280px, 1fr))", gap: "8px 14px", marginTop: 8 }}>
        <label style={label}>Name of the work
          <input style={inputStyle} value={name} onChange={(e) => setName(e.target.value)} required /></label>
        <label style={label}>What it covers
          <input style={inputStyle} value={scope} onChange={(e) => setScope(e.target.value)} /></label>
      </div>
      <label style={{ ...label, marginTop: 8 }}>Standards and references <span style={muted}>(printed on the sheet)</span>
        <input style={inputStyle} value={references} onChange={(e) => setReferences(e.target.value)} /></label>
      {stages.map((st, i) => (
        <div key={i} style={{ background: "var(--paper)", border: "1px solid var(--line)", borderRadius: 8, padding: 10, marginTop: 10 }}>
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <input style={{ ...inputStyle, fontWeight: 700, maxWidth: 420 }} value={st.name} placeholder="Stage — e.g. Before starting"
                   onChange={(e) => setStage(i, (s) => ({ ...s, name: e.target.value }))} />
            <button type="button" style={{ ...link, color: "var(--red-fg)", marginLeft: "auto" }}
                    onClick={() => { if (st.checks.every((ch) => !ch.text.trim()) || window.confirm(`Remove the stage "${st.name}" and its checks?`)) setStages((all) => all.filter((_, j) => j !== i)); }}>
              remove stage</button>
          </div>
          {st.checks.map((ch, k) => (
            <div key={k} style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center", marginTop: 6 }}>
              <input style={{ ...inputStyle, flex: "2 1 260px" }} value={ch.text} placeholder="The check"
                     onChange={(e) => setCheck(i, k, "text", e.target.value)} />
              <input style={{ ...inputStyle, flex: "2 1 220px" }} value={ch.criterion || ""} placeholder="Acceptable when…"
                     onChange={(e) => setCheck(i, k, "criterion", e.target.value)} />
              <label style={{ fontSize: 12, whiteSpace: "nowrap" }} title="The work stops here until the engineer has inspected and initialled">
                <input type="checkbox" checked={!!ch.hold} onChange={(e) => setCheck(i, k, "hold", e.target.checked)} /> hold point</label>
              <button type="button" style={link} title="Move up" onClick={() => move(i, k, -1)}>↑</button>
              <button type="button" style={link} title="Move down" onClick={() => move(i, k, 1)}>↓</button>
              <button type="button" style={{ ...link, color: "var(--red-fg)" }}
                      onClick={() => setStage(i, (s) => ({ ...s, checks: s.checks.filter((_, m) => m !== k) }))}>remove</button>
            </div>))}
          <button type="button" style={{ ...link, color: "var(--navy)", fontWeight: 600, marginTop: 6 }}
                  onClick={() => setStage(i, (s) => ({ ...s, checks: [...s.checks, blankCheck()] }))}>+ check</button>
        </div>))}
      <button type="button" style={{ ...link, color: "var(--navy)", fontWeight: 600, marginTop: 8 }}
              onClick={() => setStages((all) => [...all, { name: "", checks: [blankCheck()] }])}>+ stage</button>
      {work && (
        <label style={{ fontSize: 13, display: "block", marginTop: 8 }}>
          <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} /> In use — offered when a checklist is generated
        </label>)}
      {work && <div style={{ ...muted, marginTop: 6 }}>A change to the checks makes revision {work.revision + 1}. Checklists already generated keep the checks they were printed with.</div>}
      <Err>{error}</Err>
      <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
        <Btn type="submit" disabled={busy}>Save</Btn>
        <Btn type="button" variant="secondary" onClick={onCancel}>Cancel</Btn>
      </div>
    </form>
  );
}

function Library({ onBack, onChanged }) {
  const [data, setData] = useState(null);
  const [open, setOpen] = useState(null);
  const [editing, setEditing] = useState(null);       // a work, or "new"
  const [error, setError] = useState(null);
  const load = useCallback(() => {
    api("/quality/checklist-templates?all=1").then(setData).catch((e) => setError(e.message));
  }, []);
  useEffect(load, [load]);
  const saved = () => { setEditing(null); load(); onChanged(); };
  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12, marginBottom: 10 }}>
        <div style={{ ...muted, maxWidth: 720 }}>
          The works a checklist can be generated for, and the checks each one carries. A hold point stops the work until the engineer has inspected and initialled.
          {data?.can_edit ? " You keep this library." : " The library is kept by QA/QC, the site engineers and the PMs."}
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          {data?.can_edit && !editing && <Btn onClick={() => setEditing("new")}>+ Add a work</Btn>}
          <Btn variant="secondary" onClick={onBack}>Back to checklists</Btn>
        </div>
      </div>
      <Err>{error}</Err>
      {editing && <WorkEditor work={editing === "new" ? null : editing} onSaved={saved} onCancel={() => setEditing(null)} />}
      {!data ? <p>Loading…</p> : (
        <table style={{ width: "100%", borderCollapse: "collapse", background: "var(--paper)", border: "1px solid var(--line)", borderRadius: 8, fontSize: 13 }}>
          <thead><tr><th style={th}>Work</th><th style={{ ...th, width: 70 }}>Checks</th><th style={{ ...th, width: 70 }}>Holds</th>
            <th style={{ ...th, width: 70 }}>Revision</th><th style={{ ...th, width: 90 }}>Generated</th><th style={{ ...th, width: 90 }} /></tr></thead>
          <tbody>
            {data.results.map((w) => (
              <Fragment key={w.id}>
                <tr style={{ cursor: "pointer", opacity: w.is_active ? 1 : .55, background: open === w.id ? "var(--sky-soft)" : undefined }}
                    onClick={() => setOpen(open === w.id ? null : w.id)}>
                  <td style={td}><b>{w.name}</b>{!w.is_active && " — not in use"}<div style={muted}>{w.scope}</div></td>
                  <td style={td}>{w.checks}</td><td style={td}>{w.holds}</td><td style={td}>{w.revision}</td><td style={td}>{w.used}</td>
                  <td style={td}>{data.can_edit && (
                    <button type="button" onClick={(e) => { e.stopPropagation(); setEditing(w); window.scrollTo({ top: 0, behavior: "smooth" }); }}
                            style={{ background: "none", border: 0, color: "var(--navy)", cursor: "pointer", fontWeight: 600 }}>Change</button>)}</td>
                </tr>
                {open === w.id && (
                  <tr><td colSpan={6} style={{ ...td, background: "var(--sky-soft)" }}>
                    {w.references && <div style={{ ...muted, marginBottom: 8 }}>Reference: {w.references}</div>}
                    <Checks stages={w.stages} />
                  </td></tr>)}
              </Fragment>))}
          </tbody>
        </table>)}
    </div>
  );
}

// ----------------------------------------------------------------- register
export default function WorkChecklistsPanel({ sites, siteFilter, openId }) {
  const [view, setView] = useState("register");
  const [rows, setRows] = useState(null);
  const [total, setTotal] = useState(0);
  const [lib, setLib] = useState({ results: [], can_edit: false, can_generate: false });
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState(openId || null);
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const [error, setError] = useState(null);
  const loadLib = useCallback(() => {
    api("/quality/checklist-templates").then(setLib).catch(() => {});
  }, []);
  useEffect(loadLib, [loadLib]);
  const load = useCallback(() => {
    const p = new URLSearchParams();
    if (siteFilter) p.set("site", siteFilter);
    if (status) p.set("status", status);
    if (search) p.set("q", search);
    api(`/quality/checklists?${p}`)
      .then((d) => { setRows(d.results); setTotal(d.total); })
      .catch((e) => { setRows([]); setError(e.message); });
  }, [siteFilter, status, search]);
  useEffect(() => { load(); }, [load]);
  // a row that changed is put back in its place; a printed draft reloads
  const replace = (row) => { if (!row) { load(); return; } setRows((rs) => (rs || []).map((r) => (r.id === row.id ? { ...r, ...row } : r))); };

  if (view === "library") return <Library onBack={() => setView("register")} onChanged={loadLib} />;
  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
        <div style={{ ...muted, maxWidth: 720 }}>
          A specialised work is done to its checklist: generate it for the job, print it for the foreman or supervisor, and upload the signed sheet when the work is done.
          QA/QC or the site's PM verifies; a verified sheet goes with the project's handover records.
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          {lib.can_generate && !adding && <Btn onClick={() => setAdding(true)}>+ New checklist</Btn>}
          <Btn variant="secondary" onClick={() => setView("library")}>Library of works</Btn>
        </div>
      </div>
      {adding && (
        <div style={{ marginTop: 10 }}>
          <Details sites={sites || []} siteFilter={siteFilter} works={lib.results} onCancel={() => setAdding(false)}
                   onSaved={(row) => { setAdding(false); setRows((rs) => [row, ...(rs || [])]); setTotal((n) => n + 1); setOpen(row.id); }} />
        </div>)}
      <form onSubmit={(e) => { e.preventDefault(); setSearch(q.trim()); }} style={{ display: "flex", gap: 8, margin: "12px 0", flexWrap: "wrap" }}>
        <select style={{ ...inputStyle, width: 250 }} value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All checklists</option>
          <option value="DRAFT">Being prepared</option>
          <option value="PRINTED">Printed — signed sheet to upload</option>
          <option value="SIGNED">To verify</option>
          <option value="VERIFIED">Verified</option>
          <option value="FAILED">Failed</option>
          <option value="CANCELLED">Cancelled</option>
        </select>
        <input style={{ ...inputStyle, width: 260 }} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search — work, place, name, ref" />
        <Btn type="submit" variant="secondary">Search</Btn>
        {search && <Btn type="button" variant="secondary" onClick={() => { setQ(""); setSearch(""); }}>Clear</Btn>}
      </form>
      <Err>{error}</Err>
      {rows === null ? <p>Loading…</p> : rows.length === 0 ? <p style={{ opacity: .7 }}>{status || search ? "Nothing matches." : "No work checklists yet."}</p> : (
        <table style={{ width: "100%", borderCollapse: "collapse", background: "var(--paper)", border: "1px solid var(--line)", borderRadius: 8, fontSize: 13 }}>
          <thead><tr><th style={th}>Ref</th><th style={th}>Date</th><th style={th}>Site</th><th style={th}>Work</th><th style={th}>Where</th>
            <th style={th}>Foreman / supervisor</th><th style={th}>Status</th><th style={th}>Result</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <Fragment key={r.id}>
                <tr style={{ cursor: "pointer", background: open === r.id ? "var(--sky-soft)" : undefined }} onClick={() => setOpen(open === r.id ? null : r.id)}>
                  <td style={{ ...td, fontWeight: 600, whiteSpace: "nowrap" }}>{r.ref}</td><td style={{ ...td, whiteSpace: "nowrap" }}>{fmtDay(r.work_date)}</td>
                  <td style={td}>{r.site_code}{r.project_code ? ` · ${r.project_code}` : ""}</td>
                  <td style={td}>{r.work_name}</td><td style={td}>{r.location}</td><td style={td}>{r.foreman_name}</td>
                  <td style={td}><Chip tone={TONE[r.status]}>{r.status_label}</Chip></td>
                  <td style={td}>{r.result && <Chip tone={RESULT_TONE[r.result]}>{r.result_label}{r.failed ? ` · ${r.failed}` : ""}</Chip>}</td>
                </tr>
                {open === r.id && (
                  <tr><td colSpan={8} style={{ ...td, padding: 0 }}>
                    <ChecklistCard id={r.id} sites={sites || []} works={lib.results} onChanged={replace} />
                  </td></tr>)}
              </Fragment>))}
          </tbody>
        </table>)}
      {rows && total > rows.length && <p style={muted}>Showing the newest {rows.length} of {total} — search to find an older one.</p>}
    </div>
  );
}
