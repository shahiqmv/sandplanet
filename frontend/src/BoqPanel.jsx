import { Fragment, useEffect, useRef, useState } from "react";
import { api, apiUpload } from "./api.js";
import BoqWorkbooks, { WorkbookSource } from "./BoqWorkbooks.jsx";
import { PriceLookupButton } from "./PriceLookup.jsx";
import { QuoteForm } from "./TendersPage.jsx";
import { Chip, Eyebrow, buttonStyle, card, ghostButton, inputStyle, td, th }
  from "./ui.jsx";

const EDIT_ROLES = ["PM", "ADMIN", "DIRECTOR", "QS"];
// BOQ rates and values carry 3 dp (QS working precision, owner 2026-07-27).
const fmt = (v) =>
  Number(v || 0).toLocaleString("en-US", { minimumFractionDigits: 3,
    maximumFractionDigits: 3 });

// Row reordering helpers for the BOQ editors — the backend stores rows in the
// order sent (sort_order = array index), so shuffling the array is all it takes.
const moveRow = (rows, i, dir) => {
  const j = i + dir;
  if (j < 0 || j >= rows.length) return rows;
  const next = rows.slice();
  [next[i], next[j]] = [next[j], next[i]];
  return next;
};
const insertBelow = (rows, i, row) => {
  const next = rows.slice();
  next.splice(i + 1, 0, row);
  return next;
};
const miniBtn = { ...ghostButton, padding: "1px 6px", fontSize: 12,
  lineHeight: 1.3, minWidth: 22 };
// The compact per-row toolbar: move up / down, insert below, delete.
function RowTools({ rows, i, setRows, blank }) {
  return (
    <div style={{ display: "flex", gap: 2 }}>
      <button type="button" title="Move up" disabled={i === 0}
        onClick={() => setRows(moveRow(rows, i, -1))} style={miniBtn}>▲</button>
      <button type="button" title="Move down" disabled={i === rows.length - 1}
        onClick={() => setRows(moveRow(rows, i, 1))} style={miniBtn}>▼</button>
      <button type="button" title="Insert a row below"
        onClick={() => setRows(insertBelow(rows, i, blank()))} style={miniBtn}>＋</button>
      <button type="button" title="Delete row"
        onClick={() => setRows(rows.filter((_, j) => j !== i))}
        style={{ ...miniBtn, color: "#c0392b" }}>×</button>
    </div>
  );
}

// The project's Bill of Quantities — the priced contract schedule the QS runs
// progress claims against. Import from Excel (or edit by hand), reconcile to
// the contract value, then lock it to start claiming.
export default function BoqPanel({ projectId, project, me, base, onChanged }) {
  // Where this bill lives. A tender is priced before there is a project, and
  // an award hands that same bill to the project — so one editor drives both
  // (owner 2026-09-08). Unit mode, claims and locking are project-only and
  // simply never appear on a tender.
  const root = base || `/projects/${projectId}`;
  const onTender = !!base;
  const [boq, setBoq] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(null);   // BOQ-capture review draft
  const [pending, setPending] = useState(null); // an un-committed capture draft
  const [workItem, setWorkItem] = useState(null); // the line whose working is open
  const [unitDraft, setUnitDraft] = useState(null); // reviewed unit categories
  const fileRef = useRef(null);
  const captureRef = useRef(null);
  const unitRef = useRef(null);
  const canEdit = EDIT_ROLES.includes(me.role);
  // A tender's bill may be divided into several BOQs — FOH, BOH, MEP —
  // each with its own bills and summary under a grand summary (owner
  // 2026-12-13). The server says which one its lines are (`boq.package`);
  // none open is the grand summary.
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState(false);
  // the client's own Excel files, where the tender is priced in them
  const [books, setBooks] = useState(false);
  const pkgId = boq?.package || null;
  const q = pkgId ? `?package=${pkgId}` : "";

  function load(id = pkgId) {
    setError(null);
    const at = id ? `?package=${id}` : "";
    api(`${root}/boq${at}`).then(setBoq)
      .catch((e) => setError(e.message));
    api(`${root}/boq/capture/draft${at}`).then(setPending)
      .catch(() => {});
  }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { setBoq(null); load(null); }, [root]);

  // The model reads the bill in the background (a large one takes minutes,
  // longer than a web request may live — QS 2026-11-15). While the import is
  // RUNNING the page asks every few seconds; when it lands the review opens
  // by itself, and a failed read shows its reason.
  const reading = pending?.status === "RUNNING";
  useEffect(() => {
    if (!reading) return undefined;
    const t = setInterval(async () => {
      try {
        const d = await api(`${root}/boq/capture/draft${q}`);
        setPending(d);
        if (d?.status === "DRAFT") setDraft(d);
        if (d?.status === "FAILED") setError(d.error || "The bill could not be read.");
      } catch { /* try again next tick */ }
    }, 4000);
    return () => clearInterval(t);
  }, [reading, root, q]);

  async function dismissFailed() {
    try { await api(`/boq-imports/${pending.id}`, { method: "DELETE" }); } catch { /* */ }
    setPending(null); setError(null);
  }

  async function importFile(file) {
    if (!file) return;
    setError(null); setBusy(true);
    const fd = new FormData();
    fd.append("file", file);
    if (pkgId) fd.append("package", pkgId);
    try {
      const data = await apiUpload(`${root}/boq/import`, fd);
      setBoq(data);
    } catch (e) { setError(e.message); }
    setBusy(false);
  }
  async function captureFile(file) {
    if (!file) return;
    setError(null); setBusy(true);
    const fd = new FormData();
    fd.append("file", file);
    if (pkgId) fd.append("package", pkgId);
    try {
      const d = await apiUpload(`${root}/boq/capture`, fd);
      // RUNNING: the poll above takes over; DRAFT (small bill, read at once):
      // straight to review
      setPending(d);
      if (d?.status === "DRAFT") setDraft(d);
    } catch (e) { setError(e.message); }
    setBusy(false);
  }
  async function captureUnit(file) {
    if (!file) return;
    setError(null); setBusy(true);
    const fd = new FormData();
    fd.append("file", file);
    try {
      setUnitDraft(await apiUpload(
        `/projects/${projectId}/boq/capture-unit`, fd));
    } catch (e) { setError(e.message); }
    setBusy(false);
  }
  async function lock(locked) {
    setError(null); setBusy(true);
    try {
      const data = await api(`${root}/boq/lock`,
        { method: "POST", body: { locked } });
      setBoq(data);
    } catch (e) { setError(e.message); }
    setBusy(false);
  }
  async function delBoq() {
    if (!window.confirm(
      "Delete this draft BOQ and all its lines? This can't be undone — "
      + "you'll need to re-enter or re-capture it.")) return;
    setError(null); setBusy(true);
    try {
      const data = await api(`${root}/boq/delete`,
        { method: "DELETE" });
      setBoq(data); setDraft(null); setUnitDraft(null); setPending(null);
    } catch (e) { setError(e.message); }
    setBusy(false);
  }

  if (error && !boq) return <section style={card}>{error}</section>;
  if (!boq) return <section style={card}>Loading…</section>;

  const isUnit = boq.exists && boq.mode === "UNIT";
  const packages = onTender ? (boq.packages || []) : [];
  const divided = packages.length > 0;
  const pkg = divided ? packages.find((p) => p.id === pkgId) || null : null;
  // On a divided bill the lines belong to a BOQ, so they are worked on with
  // one open; the grand summary is for reading.
  const editable = canEdit && !boq.is_locked && (!divided || !!pkg);
  const canDivide = onTender && canEdit && !boq.is_locked && !isUnit;
  // what the summary, the table and the totals below show: the open BOQ
  const shown = pkg ? { ...boq, total: pkg.amount,
    total_supply: pkg.amount_supply, total_install: pkg.amount_install,
    estimated_cost: pkg.estimated_cost, costed_lines: pkg.costed_lines,
    priced_lines: pkg.priced_lines } : boq;
  // a capture belongs to the BOQ it was read for
  const mine = !divided || (pkg && pending?.package === pkg.id);

  async function pkgCall(path, method, body) {
    setError(null); setBusy(true);
    try {
      const data = await api(`${root}/boq/packages${path}`,
        { method, body });
      setBoq(data);
      if ((data.package || null) !== pkgId) {
        setPending(null);
        api(`${root}/boq/capture/draft${data.package
          ? `?package=${data.package}` : ""}`).then(setPending)
          .catch(() => {});
      }
      setBusy(false);
      return true;
    } catch (e) { setError(e.message); setBusy(false); return false; }
  }
  // Unit BOQs are counted by category; lump-only bills have no BoqItem rows, so
  // items.length would read 0 and (below) hide the Lock button.
  const lineCount = isUnit ? (boq.categories?.length || 0)
    : (boq.exists ? boq.items.length : 0);
  // A tender has nothing to reconcile against: the bill IS the offer, and the
  // contract value only exists once it has been won.
  const contractVal = project && project.contract_value != null
    ? Number(project.contract_value) : null;
  const delta = contractVal != null ? boq.total - contractVal : null;
  const reconciled = delta != null && Math.abs(delta) < 0.5;

  if (editing) {
    return <BoqEditor root={root} boq={shown} pkg={pkg} working={onTender} onDone={(saved) => {
      if (saved) setBoq(saved);
      setEditing(false);
    }} />;
  }

  if (draft) {
    return <BoqCaptureReview draft={draft} onDone={(loaded) => {
      if (loaded) setBoq(loaded);
      setDraft(null); setPending(null);
    }} />;
  }

  if (unitDraft) {
    return <BoqUnitReview projectId={projectId} draft={unitDraft}
      currency={boq.currency} onDone={(done) => {
        setUnitDraft(null); if (done) load();
      }} />;
  }

  return (
    <section style={card}>
      <div style={{ display: "flex", alignItems: "center", gap: 12,
                    flexWrap: "wrap", marginBottom: 6 }}>
        <Eyebrow meta={boq.exists
          ? (divided && !pkg ? `${packages.length} BOQs`
            : `${lineCount} ${isUnit ? "categories" : "lines"}`) : ""}>
          Bill of Quantities{isUnit ? " · unit-based" : ""}
          {pkg ? ` · ${pkg.name}` : ""}
        </Eyebrow>
        {boq.exists && (
          <Chip tone={boq.is_locked ? "alert" : "info"}>
            {boq.is_locked ? "Locked" : "Draft"}</Chip>
        )}
        {boq.exists && boq.split_rates && <Chip tone="info">Supply + Install</Chip>}
        {onTender && boq.exists && shown.costed_lines > 0 && (
          <span style={{ fontSize: 12, color: "var(--muted)" }}
                title="Internal — the QS's working, never printed">
            Est. cost <b>{boq.currency} {fmt(shown.estimated_cost)}</b>
            {Number(shown.estimated_cost) > 0 && (
              <> · markup <b>{fmt((Number(shown.total) - Number(shown.estimated_cost))
                              / Number(shown.estimated_cost) * 100)}%</b></>)}
            {shown.costed_lines < shown.priced_lines
              && <> · {shown.costed_lines} of {shown.priced_lines} lines costed</>}
          </span>)}
        {!onTender && boq.exists && isUnit
          && boq.categories?.some((c) => c.is_split) && (
          <label style={{ fontSize: 12, color: "var(--muted)" }}
                 title="CATEGORY: claim units delivered/installed × the per-unit rates. DETAIL: the client certifies actual material quantities from the build-ups — material and workmanship both derive from each quantity. Delete + recreate an open draft claim after switching.">
            Claims{" "}
            <select value={boq.claim_level || "CATEGORY"} disabled={!canEdit}
                    onChange={async (e) => {
                      try {
                        setBoq(await api(
                          `/projects/${projectId}/boq/claim-level`,
                          { method: "POST",
                            body: { level: e.target.value } }));
                      } catch (err) { setError(err.message); }
                    }}
                    style={{ ...inputStyle, width: 210, padding: "2px 6px",
                             fontSize: 12 }}>
              <option value="CATEGORY">per unit (summary)</option>
              <option value="DETAIL">per material (build-up qty)</option>
            </select>
          </label>
        )}
        {canEdit && (
          <div style={{ marginLeft: "auto", display: "flex", gap: 8,
                        flexWrap: "wrap" }}>
            <PriceLookupButton me={me} style={{ padding: "4px 12px" }} />
            {!isUnit && (
              <a href={`/api/v1${root}/boq/template`}
                 style={{ ...ghostButton, textDecoration: "none",
                          padding: "4px 12px" }}>⬇ Template</a>
            )}
            {canDivide && (
              <button style={{ ...buttonStyle, padding: "4px 12px" }}
                      disabled={busy} onClick={() => setBooks(true)}
                      title={"For a tender priced in the client's own Excel "
                        + "files: read the whole set as it stands — a BOQ "
                        + "for each workbook — and read it again whenever "
                        + "the rates change"}>
                ⬆ Client's Excel files</button>
            )}
            {canDivide && !divided && (
              <button style={{ ...ghostButton, padding: "4px 12px" }}
                      disabled={busy} onClick={() => setAdding(true)}
                      title={"For an enquiry that comes as several BOQs — "
                        + "FOH, BOH, MEP — each with its own bills and "
                        + "summary, under a grand summary"}>
                ⊞ Several BOQs</button>
            )}
            {editable && (
              <>
                {!onTender && (!boq.exists || isUnit) && (
                  <>
                    <button style={{ ...buttonStyle, padding: "4px 12px" }}
                            disabled={busy}
                            onClick={() => unitRef.current?.click()}
                            title={"Capture a unit-based BOQ — works priced per "
                              + "unit (villa/room) × quantity, plus lump bills. "
                              + "Excel gives the cleanest capture (one sheet per "
                              + "bill); PDF also accepted."}>
                      {busy ? "Reading…" : "✦ Unit-based BOQ"}</button>
                    <input ref={unitRef} type="file" accept=".xlsx,.xlsm,.xls,.pdf"
                           style={{ display: "none" }}
                           onChange={(e) => captureUnit(e.target.files[0])} />
                  </>
                )}
                {!isUnit && (
                  <>
                    <button style={{ ...buttonStyle, padding: "4px 12px" }}
                            disabled={busy || reading}
                            onClick={() => captureRef.current?.click()}
                            title={"Extract a client BOQ PDF or Excel into a "
                              + "reviewable draft"}>
                      {reading ? "Reading…" : "✦ Capture from PDF/Excel"}</button>
                    <input ref={captureRef} type="file" accept=".pdf,.xlsx,.xlsm"
                           style={{ display: "none" }}
                           onChange={(e) => captureFile(e.target.files[0])} />
                    <button style={{ ...ghostButton, padding: "4px 12px" }}
                            disabled={busy}
                            onClick={() => fileRef.current?.click()}>
                      ⬆ Import template</button>
                    <input ref={fileRef} type="file" accept=".xlsx"
                           style={{ display: "none" }}
                           onChange={(e) => importFile(e.target.files[0])} />
                    <button style={{ ...ghostButton, padding: "4px 12px" }}
                            onClick={() => setEditing(true)}>
                      ✎ {(pkg ? pkg.rows > 0 : boq.exists)
                        ? "Edit" : "Enter manually"}</button>
                  </>
                )}
              </>
            )}
            {!onTender && boq.exists && !boq.is_locked && lineCount > 0 && (
              <button style={{ ...buttonStyle, padding: "4px 12px" }}
                      disabled={busy} onClick={() => lock(true)}
                      title="Locks the contract baseline so claims can start">
                🔒 Lock BOQ</button>
            )}
            {!onTender && boq.is_locked
              && ["ADMIN", "DIRECTOR"].includes(me.role) && (
              <button style={{ ...ghostButton, padding: "4px 12px" }}
                      disabled={busy} onClick={() => lock(false)}>
                Unlock</button>
            )}
            {boq.exists && !boq.is_locked && !divided && (
              <button style={{ ...ghostButton, padding: "4px 12px",
                        color: "#c0392b", borderColor: "#e2b6b6" }}
                      disabled={busy} onClick={delBoq}
                      title="Delete this draft BOQ so it can be re-entered">
                🗑 Delete BOQ</button>
            )}
          </div>
        )}
      </div>
      {error && <p style={{ color: "#c0392b", fontSize: 13 }}>{error}</p>}
      {busy && <p style={{ color: "#5a6b78", fontSize: 12.5 }}>Uploading…</p>}
      {(divided || adding) && (
        <BoqStrip packages={packages} open={pkgId} currency={boq.currency}
                  total={boq.total} canAdd={canDivide} adding={adding}
                  hasLines={!divided && lineCount > 0} busy={busy}
                  onOpen={(id) => { setRemoving(false); load(id); }}
                  onAdd={() => setAdding(true)}
                  onCancel={() => setAdding(false)}
                  onCreate={async (name) => {
                    if (await pkgCall("", "POST", { name })) setAdding(false);
                  }} />)}
      {pkg && (
        <BoqBar pkg={pkg} packages={packages} canEdit={canDivide} busy={busy}
                removing={removing} setRemoving={setRemoving}
                onEdit={(body) => pkgCall(`/${pkg.id}`, "PUT", body)}
                onRemove={async (body) => {
                  if (await pkgCall(`/${pkg.id}`, "POST", body)) {
                    setRemoving(false);
                  }
                }} />)}
      {pkg && (
        <WorkbookSource source={pkg.source} currency={boq.currency}
                        canRead={canDivide}
                        onReadAgain={() => setBooks(true)} />)}
      {books && (
        <BoqWorkbooks root={root} currency={boq.currency}
                      onClose={() => setBooks(false)}
                      onLoaded={(out) => {
                        setBooks(false); setBoq(out.boq); setPending(null);
                        onChanged?.();
                      }} />)}
      {reading && mine && (
        <div style={{ display: "flex", alignItems: "center", gap: 10,
          padding: "8px 10px", borderRadius: 8, background: "#fff8e6",
          fontSize: 13, marginBottom: 8 }}>
          <span>⏳ Reading <strong>{pending.filename || "the bill"}</strong>
            {pending.meta?.page_count ? ` (${pending.meta.page_count} pages)` : ""}…
            a large BOQ takes a few minutes. The review opens here when it is
            ready; you can leave this page and come back.</span>
        </div>
      )}
      {pending?.status === "FAILED" && editable && mine && (
        <div style={{ display: "flex", alignItems: "center", gap: 10,
          padding: "8px 10px", borderRadius: 8, background: "#fdeceb",
          fontSize: 13, marginBottom: 8 }}>
          <span><strong>{pending.filename || "The bill"}</strong> could not be
            read: {pending.error}</span>
          <button style={{ ...ghostButton, padding: "3px 12px",
            marginLeft: "auto" }} onClick={dismissFailed}>Dismiss</button>
        </div>
      )}

      {pending?.status === "DRAFT" && editable && mine && !draft && (
        <div style={{ display: "flex", alignItems: "center", gap: 10,
          padding: "8px 10px", borderRadius: 8, background: "#eef6f0",
          fontSize: 13, marginBottom: 8 }}>
          <span>A captured draft from <strong>{pending.filename
            || "a file"}</strong> is awaiting review
            ({pending.rows.length} lines).</span>
          <button style={{ ...buttonStyle, padding: "3px 12px",
            marginLeft: "auto" }} onClick={() => setDraft(pending)}>
            Resume review</button>
        </div>
      )}

      {!boq.exists ? (
        <p style={{ color: "var(--muted)", fontSize: 13 }}>
          No BOQ yet.{canEdit ? " Import your priced Excel bill, or enter it "
            + "manually — supply (material) and installation (labour) can be "
            + "separate columns or a single combined rate." : ""}
        </p>
      ) : boq.mode === "UNIT" ? (
        <BoqUnitSummary boq={boq} projectId={projectId} editable={editable}
          onChanged={setBoq} />
      ) : divided && !pkg ? (
        <GrandSummary boq={boq} packages={packages} canEdit={canDivide}
                      busy={busy} onOpen={(id) => load(id)}
                      onOrder={(order) => pkgCall("", "POST", { order })} />
      ) : pkg && pkg.rows === 0 ? (
        <p style={{ color: "var(--muted)", fontSize: 13 }}>
          Nothing in {pkg.name} yet.{editable ? " Capture its bill from the "
            + "client's PDF or Excel, import the filled template, or enter "
            + "it manually — it goes into this BOQ only." : ""}
        </p>
      ) : (
        <>
          <BillSummary boq={shown}
            moveTo={pkg && canDivide
              ? packages.filter((p) => p.id !== pkg.id) : []}
            busy={busy}
            onMove={(first, into) => pkgCall(`/${pkg.id}`, "POST",
              { move_bill: first, into })} />
          <VeAccepted boq={boq} />
          <BoqTable boq={shown} working={onTender}
                    onWork={canEdit || onTender ? setWorkItem : null} />
          {workItem && (
            <WorkingsModal root={root} boq={boq} item={workItem} me={me}
                           canEdit={canEdit}
                           onClose={() => setWorkItem(null)}
                           onSaved={(b) => { setBoq(b); setWorkItem(null); }} />)}
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 24,
                        marginTop: 10, fontSize: 13, flexWrap: "wrap" }}>
            {boq.split_rates && (
              <>
                <span>Supply <strong>{boq.currency} {fmt(shown.total_supply)}</strong></span>
                <span>Install <strong>{boq.currency} {fmt(shown.total_install)}</strong></span>
              </>
            )}
            <span style={{ fontSize: 15 }}>
              {pkg ? `${pkg.name} total` : "BOQ total"}{" "}
              <strong>{boq.currency} {fmt(shown.total)}</strong></span>
            {pkg && (
              <span style={{ color: "var(--muted)" }}>
                all BOQs <strong>{boq.currency} {fmt(boq.total)}</strong>
              </span>)}
          </div>
          {contractVal != null && (
            <p style={{ textAlign: "right", fontSize: 12.5, marginTop: 4,
              color: reconciled ? "#1a7f37" : "#b35900" }}>
              {reconciled ? "✓ reconciles with the contract value"
                : `⚠ contract value is ${boq.currency} ${fmt(contractVal)} — `
                  + `off by ${boq.currency} ${fmt(Math.abs(delta))}`}
            </p>
          )}
        </>
      )}
    </section>
  );
}

const cellIn = { ...inputStyle, padding: "3px 6px", fontSize: 12.5, width: 70 };

// Unit-based BOQ — category summary (per-unit × qty, or lump). A priced
// category expands to the works that build up its per-unit rate.
function BoqUnitSummary({ boq, projectId, editable, onChanged }) {
  const [open, setOpen] = useState(null);
  return (
    <div style={{ overflowX: "auto" }}>
      <table style={{ width: "100%", borderCollapse: "collapse",
                      fontSize: 12.5 }}>
        <thead><tr>
          <th style={{ ...th, width: 44 }}>Ref</th>
          <th style={th}>Description</th>
          <th style={{ ...th, textAlign: "right", width: 90 }}>Qty</th>
          <th style={{ ...th, textAlign: "right", width: 120 }}>Per unit</th>
          <th style={{ ...th, textAlign: "right", width: 130 }}>Amount</th>
          <th style={{ ...th, width: 90 }}></th>
        </tr></thead>
        <tbody>
          {boq.categories.map((c) => (
            <Fragment key={c.id}>
              <tr>
                <td style={td}>{c.ref}</td>
                <td style={td}>{c.name}{c.is_lump && <span style={{
                  color: "var(--muted)", fontSize: 11 }}> · lump sum</span>}</td>
                <td style={{ ...td, textAlign: "right" }}>
                  {c.is_lump ? "—" : `${fmt(c.qty)} ${c.unit}`}</td>
                <td style={{ ...td, textAlign: "right" }}>
                  {c.is_lump ? "—" : fmt(c.per_unit_total)}
                  {c.is_split && (
                    <div style={{ fontSize: 10.5, color: "var(--muted)",
                                  whiteSpace: "nowrap" }}
                         title="Material and workmanship certified separately on claims">
                      M {fmt(c.unit_amount_supply)} + W {fmt(c.unit_amount_install)}
                    </div>)}
                </td>
                <td style={{ ...td, textAlign: "right", fontWeight: 600 }}>
                  {fmt(c.line_total)}</td>
                <td style={{ ...td, textAlign: "right" }}>
                  {!c.is_lump && (
                    <button style={{ ...ghostButton, padding: "2px 8px",
                      fontSize: 11 }}
                      onClick={() => setOpen(open === c.id ? null : c.id)}>
                      {open === c.id ? "▾ Detail" : `▸ Detail`}
                      {c.items?.length > 1 ? ` (${c.items.length})` : ""}
                    </button>)}
                </td>
              </tr>
              {open === c.id && !c.is_lump && (
                <tr><td colSpan={6} style={{ padding: "0 8px 10px",
                  background: "var(--sky-soft)" }}>
                  <CategoryDetail cat={c} projectId={projectId}
                    editable={editable} onChanged={onChanged} />
                </td></tr>)}
            </Fragment>
          ))}
        </tbody>
      </table>
      <div style={{ textAlign: "right", marginTop: 10, fontSize: 15 }}>
        Contract value <strong>{boq.currency} {fmt(boq.contract_value)}</strong>
      </div>
    </div>
  );
}

// The works that build up one category's per-unit rate — view or edit.
function CategoryDetail({ cat, projectId, editable, onChanged }) {
  const blank = () => ({ description: "", unit: "", quantity: "1",
    rate_material: "", rate_labour: "" });
  const start = () => (cat.items?.length
    ? cat.items.map((i) => ({ description: i.description, unit: i.unit,
        quantity: i.qty, rate_material: i.rate_material ?? "",
        rate_labour: i.rate_labour ?? "" }))
    : [blank()]);
  const [rows, setRows] = useState(start);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);

  // material + labour, like a conventional split-rate BOQ line
  const amt = (r) => Number(r.quantity || 0) *
    (Number(r.rate_material || 0) + Number(r.rate_labour || 0));
  const total = rows.reduce((s, r) => s + amt(r), 0);
  const setR = (i, k, v) => setRows((rs) =>
    rs.map((r, j) => j === i ? { ...r, [k]: v } : r));

  async function save() {
    setErr(null); setBusy(true);
    try {
      const data = await api(
        `/projects/${projectId}/boq/categories/${cat.id}/items`,
        { method: "POST", body: { rows: rows.filter((r) =>
          r.description.trim() &&
          (Number(r.rate_material) > 0 || Number(r.rate_labour) > 0)) } });
      onChanged(data);
    } catch (e) { setErr(e.message); }
    setBusy(false);
  }

  return (
    <div style={{ padding: "8px 4px" }}>
      <div style={{ fontSize: 11, color: "var(--muted)", marginBottom: 4 }}>
        Works building the per-{cat.unit || "unit"} rate
        {!editable && " (read-only — BOQ locked)"}</div>
      <table style={{ width: "100%", borderCollapse: "collapse",
        fontSize: 12 }}>
        <thead><tr style={{ color: "var(--muted)" }}>
          <th style={{ ...th, textAlign: "left" }}>Work / item</th>
          <th style={{ ...th, width: 54 }}>Unit</th>
          <th style={{ ...th, textAlign: "right", width: 60 }}>Qty</th>
          <th style={{ ...th, textAlign: "right", width: 84 }}>Material</th>
          <th style={{ ...th, textAlign: "right", width: 84 }}>Labour</th>
          <th style={{ ...th, textAlign: "right", width: 100 }}>Amount</th>
          <th style={{ ...th, width: 108 }}></th>
        </tr></thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              <td style={{ padding: 2 }}>
                <input value={r.description} disabled={!editable}
                  onChange={(e) => setR(i, "description", e.target.value)}
                  style={{ ...inputStyle, width: "100%" }} /></td>
              <td style={{ padding: 2 }}>
                <input value={r.unit} disabled={!editable}
                  onChange={(e) => setR(i, "unit", e.target.value)}
                  style={{ ...inputStyle, width: "100%" }} /></td>
              <td style={{ padding: 2 }}>
                <input type="number" value={r.quantity} disabled={!editable}
                  onChange={(e) => setR(i, "quantity", e.target.value)}
                  style={{ ...inputStyle, width: "100%", textAlign: "right" }} />
              </td>
              <td style={{ padding: 2 }}>
                <input type="number" value={r.rate_material} disabled={!editable}
                  onChange={(e) => setR(i, "rate_material", e.target.value)}
                  style={{ ...inputStyle, width: "100%", textAlign: "right" }} />
              </td>
              <td style={{ padding: 2 }}>
                <input type="number" value={r.rate_labour} disabled={!editable}
                  onChange={(e) => setR(i, "rate_labour", e.target.value)}
                  style={{ ...inputStyle, width: "100%", textAlign: "right" }} />
              </td>
              <td style={{ ...td, textAlign: "right" }}>{fmt(amt(r))}</td>
              <td style={{ padding: 2, textAlign: "center" }}>
                {editable && (
                  <RowTools rows={rows} i={i} setRows={setRows} blank={blank} />
                )}</td>
            </tr>
          ))}
          <tr style={{ fontWeight: 600 }}>
            <td style={td} colSpan={5}>Per-unit total</td>
            <td style={{ ...td, textAlign: "right" }}>{fmt(total)}</td>
            <td style={td}></td>
          </tr>
        </tbody>
      </table>
      {err && <div style={{ color: "var(--red-fg)", fontSize: 12 }}>{err}</div>}
      {editable && (
        <div style={{ display: "flex", gap: 8, marginTop: 6 }}>
          <button style={{ ...ghostButton, padding: "3px 10px", fontSize: 12 }}
            onClick={() => setRows((rs) => [...rs, blank()])}>+ Add work</button>
          <button style={{ ...buttonStyle, padding: "3px 12px", fontSize: 12 }}
            disabled={busy} onClick={save}>
            {busy ? "Saving…" : "Save build-up"}</button>
        </div>)}
    </div>
  );
}

// Review the AI-captured unit categories (editable) before committing.
function BoqUnitReview({ projectId, draft, currency, onDone }) {
  const [cats, setCats] = useState(draft.categories.map((c) => ({ ...c })));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const upd = (i, k, v) => setCats((cs) =>
    cs.map((c, j) => (j === i ? { ...c, [k]: v } : c)));
  // Split-priced rows (material + workmanship per unit): editing either leg
  // keeps the combined amount_per_unit = their sum.
  const isSplit = (c) => !c.is_lump && (c.amount_per_unit_material !== ""
    && c.amount_per_unit_material != null
    || c.amount_per_unit_labour !== "" && c.amount_per_unit_labour != null);
  const updSplit = (i, k, v) => setCats((cs) => cs.map((c, j) => {
    if (j !== i) return c;
    const next = { ...c, [k]: v };
    next.amount_per_unit = String(
      Number(next.amount_per_unit_material || 0)
      + Number(next.amount_per_unit_labour || 0));
    return next;
  }));
  const lineTotal = (c) => c.is_lump ? Number(c.amount_per_unit || 0)
    : Number(c.amount_per_unit || 0) * Number(c.quantity || 0);
  const total = cats.reduce((a, c) => a + lineTotal(c), 0);
  async function commit() {
    setBusy(true); setErr(null);
    try {
      await api(`/projects/${projectId}/boq/commit-unit`,
        { method: "POST", body: { categories: cats } });
      onDone(true);
    } catch (e) { setErr(e.message); setBusy(false); }
  }
  return (
    <section style={card}>
      <div style={{ display: "flex", alignItems: "baseline", gap: 10,
                    flexWrap: "wrap" }}>
        <Eyebrow>Review unit-based BOQ</Eyebrow>
        <span style={{ fontSize: 12.5, color: "var(--muted)" }}>
          {cats.length} categories{draft.gst_percent
            ? ` · GST ${draft.gst_percent}%` : ""} — fix any misread values,
          then import.</span>
      </div>
      {err && <p style={{ color: "#c0392b", fontSize: 13 }}>{err}</p>}
      <div style={{ overflowX: "auto", marginTop: 8 }}>
        <table style={{ width: "100%", borderCollapse: "collapse",
                        fontSize: 12.5 }}>
          <thead><tr>
            <th style={{ ...th, width: 44 }}>Ref</th>
            <th style={th}>Description</th>
            <th style={{ ...th, width: 70 }}>Qty</th>
            <th style={{ ...th, width: 56 }}>Unit</th>
            <th style={{ ...th, textAlign: "right", width: 120 }}>Amount/unit</th>
            <th style={{ ...th, width: 52 }}>Works</th>
            <th style={{ ...th, width: 46 }}>Lump</th>
            <th style={{ ...th, textAlign: "right", width: 130 }}>Line total</th>
          </tr></thead>
          <tbody>
            {cats.map((c, i) => (
              <tr key={i}>
                <td style={td}><input style={cellIn} value={c.ref || ""}
                  onChange={(e) => upd(i, "ref", e.target.value)} /></td>
                <td style={td}><input style={{ ...cellIn, width: "100%" }}
                  value={c.name}
                  onChange={(e) => upd(i, "name", e.target.value)} /></td>
                <td style={td}><input style={cellIn} type="number"
                  disabled={c.is_lump} value={c.is_lump ? 1 : c.quantity}
                  onChange={(e) => upd(i, "quantity", e.target.value)} /></td>
                <td style={td}><input style={cellIn} value={c.unit}
                  onChange={(e) => upd(i, "unit", e.target.value)} /></td>
                <td style={td}>
                  {isSplit(c) ? (
                    <span style={{ whiteSpace: "nowrap" }}
                          title="Material + workmanship per unit — certified separately on claims">
                      <input style={{ ...cellIn, width: 64,
                          textAlign: "right" }} type="number" placeholder="Mat"
                        value={c.amount_per_unit_material || ""}
                        onChange={(e) => updSplit(i, "amount_per_unit_material",
                                                  e.target.value)} />
                      {" + "}
                      <input style={{ ...cellIn, width: 60,
                          textAlign: "right" }} type="number" placeholder="Wm"
                        value={c.amount_per_unit_labour || ""}
                        onChange={(e) => updSplit(i, "amount_per_unit_labour",
                                                  e.target.value)} />
                    </span>
                  ) : (
                    <input style={{ ...cellIn, textAlign: "right" }}
                      type="number" value={c.amount_per_unit}
                      onChange={(e) => upd(i, "amount_per_unit",
                                           e.target.value)} />
                  )}</td>
                <td style={{ ...td, textAlign: "center",
                  color: c.items?.length ? "var(--navy)" : "var(--muted)" }}
                  title="Detail works captured — review/fix after import">
                  {c.items?.length || "—"}</td>
                <td style={{ ...td, textAlign: "center" }}>
                  <input type="checkbox" checked={!!c.is_lump}
                    onChange={(e) => upd(i, "is_lump", e.target.checked)} /></td>
                <td style={{ ...td, textAlign: "right", fontWeight: 600 }}>
                  {fmt(lineTotal(c))}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div style={{ textAlign: "right", marginTop: 10, fontSize: 15 }}>
        Total <strong>{currency} {fmt(total)}</strong></div>
      <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
        <button style={buttonStyle} disabled={busy || !cats.length}
          onClick={commit}>
          {busy ? "Importing…" : `Import ${cats.length} categories`}</button>
        <button style={ghostButton} onClick={() => onDone(false)}>Cancel</button>
      </div>
      <p style={{ fontSize: 12, color: "var(--muted)", marginTop: 8 }}>
        Importing replaces the project's current BOQ and sets it to unit-based
        mode.</p>
    </section>
  );
}

// A line priced on a value-engineering option says so (owner 2026-12-03):
// on the tender while the option is in force, and on the project's bill
// afterwards, where it tells whoever approves or buys the material that the
// awarded price rests on the alternative, not on the original item.
function VeNote({ it }) {
  if (!it.ve_note) return null;
  return (
    <div style={{ marginTop: 2 }}>
      <span title="This line is priced on a value-engineering option"
            style={{ fontSize: 10.5, fontWeight: 700, color: "var(--sp-navy)",
                     border: "1px solid var(--sp-navy)", borderRadius: 3,
                     padding: "0 5px", whiteSpace: "normal" }}>
        {it.ve_note}</span>
    </div>);
}

// The alternatives a job was awarded on, above its bill. They came over with
// the offer: each is what the client agreed to in place of the original, and
// the material approvals and orders for those lines follow it.
function VeAccepted({ boq }) {
  const rows = boq.ve_accepted || [];
  if (!rows.length) return null;
  const go = (id) => document.getElementById(`boq-line-${id}`)
    ?.scrollIntoView({ behavior: "smooth", block: "center" });
  return (
    <div style={{ margin: "4px 0 16px", border: "1px solid var(--line)",
                  borderRadius: 10, padding: "10px 12px" }}>
      <div style={{ fontSize: 12, fontWeight: 700, color: "var(--sp-navy)" }}>
        Awarded on these value-engineering alternatives</div>
      <div style={{ fontSize: 12, color: "var(--muted)", margin: "2px 0 8px" }}>
        The contract price rests on them. Material approvals and orders for
        these lines follow the alternative, not the original item.</div>
      {rows.map((o) => (
        <div key={o.id} style={{ fontSize: 12.5, padding: "6px 0",
                                 borderTop: "1px solid var(--line)" }}>
          <strong style={{ fontFamily: "var(--font-mono)" }}>{o.label}</strong>
          {" "}<strong>{o.title}</strong>
          <span style={{ color: "var(--muted)" }}> · {o.kind_label} ·{" "}
            {o.outcome} · {o.tender_ref}</span>
          {o.description && <div>{o.description}</div>}
          {o.implication && (
            <div><span style={{ color: "var(--muted)" }}>Client gave up: </span>
              {o.implication}</div>)}
          {(o.evidence || o.quote) && (
            <div style={{ color: "var(--muted)" }}>Figures from:{" "}
              {[o.quote && `quote ${o.quote.supplier}`
                  + (o.quote.reference ? ` (${o.quote.reference})` : ""),
                o.evidence].filter(Boolean).join(" · ")}</div>)}
          {o.lines.map((l) => (
            <div key={l.item_code + l.now} style={{ marginTop: 2 }}>
              <button onClick={() => l.item_id && go(l.item_id)}
                      style={{ background: "none", border: 0, padding: 0,
                               cursor: "pointer", color: "var(--sp-navy)",
                               fontFamily: "var(--font-mono)", fontSize: 12 }}>
                {l.item_code || "line"}</button>{" "}
              {l.now !== l.was ? <>{l.was} → <b>{l.now}</b></> : l.now}
              {Number(l.now_qty) !== Number(l.was_qty) && (
                <span style={{ color: "var(--muted)" }}>
                  {" "}· {Number(l.was_qty)} → {Number(l.now_qty)} {l.unit}
                </span>)}
            </div>))}
        </div>))}
    </div>
  );
}

// The bills and what each comes to, above the lines. A long bill showed one
// grand total at the foot of several hundred lines, and nothing to say where
// the money sits (owner 2026-12-02). Grouped by the server the same way the
// offer's summary page prints, so screen and print agree. A bill's name takes
// the reader to where it starts. Nothing to summarise in a bill of one.
// The BOQs of a divided bill, as tabs: the grand summary, then each BOQ.
function BoqStrip({ packages, open, currency, total, canAdd, adding, hasLines,
                    busy, onOpen, onAdd, onCancel, onCreate }) {
  const [name, setName] = useState("");
  const tab = (on) => ({
    padding: "6px 12px", borderRadius: 8, cursor: "pointer", fontSize: 13,
    border: `1px solid ${on ? "var(--navy)" : "var(--line)"}`,
    background: on ? "var(--navy)" : "#fff",
    color: on ? "#fff" : "var(--ink, #1a2530)", fontWeight: on ? 700 : 500,
    textAlign: "left", lineHeight: 1.25 });
  const sub = (on) => ({ display: "block", fontSize: 11, fontWeight: 400,
    color: on ? "rgba(255,255,255,.8)" : "var(--muted)",
    fontVariantNumeric: "tabular-nums" });
  return (
    <div style={{ margin: "6px 0 12px" }}>
      {packages.length > 0 && (
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap",
                      alignItems: "stretch" }}>
          <button type="button" style={tab(!open)} disabled={busy}
                  onClick={() => onOpen(null)}>
            Grand summary
            <span style={sub(!open)}>{currency} {fmt(total)}</span>
          </button>
          {packages.map((p) => (
            <button key={p.id} type="button" style={tab(open === p.id)}
                    disabled={busy} onClick={() => onOpen(p.id)}
                    title={p.assigned_to ? `Priced by ${p.assigned_to}` : ""}>
              {p.priced ? "✓ " : ""}{p.name}
              <span style={sub(open === p.id)}>
                {p.rows ? fmt(p.amount) : "empty"}</span>
            </button>
          ))}
          {canAdd && !adding && (
            <button type="button" disabled={busy} onClick={onAdd}
                    style={{ ...ghostButton, padding: "6px 12px" }}>
              ＋ Add BOQ</button>)}
        </div>
      )}
      {adding && (
        <form onSubmit={(e) => { e.preventDefault(); onCreate(name); }}
              style={{ display: "flex", gap: 8, alignItems: "center",
                       flexWrap: "wrap", marginTop: packages.length ? 8 : 0,
                       padding: "8px 10px", borderRadius: 8,
                       background: "#f4f7fa", fontSize: 13 }}>
          <span>
            {packages.length ? "Name of the new BOQ"
              : hasLines
                ? "The lines already on this bill become the first BOQ. "
                  + "Name it"
                : "Name of the first BOQ"}
          </span>
          <input autoFocus value={name} maxLength={80}
                 placeholder="FOH, BOH, MEP…"
                 onChange={(e) => setName(e.target.value)}
                 style={{ ...inputStyle, width: 220, padding: "4px 8px" }} />
          <button type="submit" disabled={busy || !name.trim()}
                  style={{ ...buttonStyle, padding: "4px 14px" }}>
            {packages.length ? "Add BOQ" : "Divide the bill"}</button>
          <button type="button" style={{ ...ghostButton, padding: "4px 12px" }}
                  onClick={() => { setName(""); onCancel(); }}>Cancel</button>
        </form>
      )}
    </div>
  );
}

// The open BOQ's own line: who prices it, whether they have finished, and
// renaming or removing it.
function BoqBar({ pkg, packages, canEdit, busy, removing, setRemoving, onEdit,
                  onRemove }) {
  const [people, setPeople] = useState([]);
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState(pkg.name);
  const others = packages.filter((p) => p.id !== pkg.id);
  const [what, setWhat] = useState(others.length ? "move" : "keep");
  const [into, setInto] = useState(others[0]?.id || "");
  useEffect(() => {
    if (canEdit) api("/tenders/assignees").then(setPeople).catch(() => {});
  }, [canEdit]);
  useEffect(() => {
    setName(pkg.name); setRenaming(false);
    setWhat(others.length ? "move" : "keep"); setInto(others[0]?.id || "");
  }, [pkg.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const small = { ...ghostButton, padding: "3px 10px", fontSize: 12 };
  return (
    <div style={{ margin: "0 0 10px", padding: "8px 10px", borderRadius: 8,
                  border: "1px solid var(--line)", fontSize: 13 }}>
      <div style={{ display: "flex", gap: 10, alignItems: "center",
                    flexWrap: "wrap" }}>
        {renaming ? (
          <form style={{ display: "flex", gap: 6 }}
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (await onEdit({ name })) setRenaming(false);
                }}>
            <input autoFocus value={name} maxLength={80}
                   onChange={(e) => setName(e.target.value)}
                   style={{ ...inputStyle, width: 200, padding: "3px 8px" }} />
            <button type="submit" style={{ ...buttonStyle, padding: "3px 12px" }}
                    disabled={busy || !name.trim()}>Save</button>
            <button type="button" style={small}
                    onClick={() => { setName(pkg.name); setRenaming(false); }}>
              Cancel</button>
          </form>
        ) : (
          <strong style={{ fontSize: 14 }}>{pkg.name}</strong>
        )}
        <span style={{ color: "var(--muted)" }}>
          {pkg.bills.length} bill{pkg.bills.length === 1 ? "" : "s"} ·{" "}
          {pkg.lines} line{pkg.lines === 1 ? "" : "s"}</span>
        {canEdit ? (
          <label style={{ color: "var(--muted)" }}>Priced by{" "}
            <select value={pkg.assigned_to_id || ""} disabled={busy}
                    onChange={(e) => onEdit({ assigned_to: e.target.value || null })}
                    style={{ ...inputStyle, width: 190, padding: "2px 6px",
                             fontSize: 12.5 }}>
              <option value="">— nobody named —</option>
              {people.map((u) => (
                <option key={u.id} value={u.id}>{u.full_name || u.name}</option>))}
            </select>
          </label>
        ) : pkg.assigned_to && (
          <span style={{ color: "var(--muted)" }}>Priced by {pkg.assigned_to}</span>
        )}
        {pkg.priced
          ? <Chip tone="ok">Priced{pkg.priced_by ? ` · ${pkg.priced_by}` : ""}</Chip>
          : <Chip tone="info">Being priced</Chip>}
        {canEdit && (
          <div style={{ marginLeft: "auto", display: "flex", gap: 6,
                        flexWrap: "wrap" }}>
            <button type="button" style={small} disabled={busy}
                    title={pkg.priced
                      ? "Say this BOQ is still being priced"
                      : "Tell the others this BOQ is priced. It can still "
                        + "be edited."}
                    onClick={() => onEdit({ priced: !pkg.priced })}>
              {pkg.priced ? "Not finished" : "✓ Mark priced"}</button>
            {!renaming && (
              <button type="button" style={small} disabled={busy}
                      onClick={() => setRenaming(true)}>Rename</button>)}
            <button type="button" disabled={busy}
                    style={{ ...small, color: "#c0392b",
                             borderColor: "#e2b6b6" }}
                    onClick={() => (pkg.rows
                      ? setRemoving(!removing)
                      : window.confirm(`Remove the empty BOQ ${pkg.name}?`)
                        && onRemove({}))}>
              Remove BOQ…</button>
          </div>
        )}
      </div>
      {removing && pkg.rows > 0 && (
        <div style={{ marginTop: 8, padding: "8px 10px", borderRadius: 8,
                      background: "#fdf3f2" }}>
          <div style={{ marginBottom: 6 }}>
            <strong>{pkg.name}</strong> holds {pkg.rows} row
            {pkg.rows === 1 ? "" : "s"}. What becomes of them?</div>
          {others.length > 0 && (
            <label style={{ display: "block", marginBottom: 4 }}>
              <input type="radio" checked={what === "move"}
                     onChange={() => setWhat("move")} />{" "}
              Move them into{" "}
              <select value={into} onChange={(e) => setInto(e.target.value)}
                      onFocus={() => setWhat("move")}
                      style={{ ...inputStyle, width: 180, padding: "2px 6px",
                               fontSize: 12.5 }}>
                {others.map((p) => (
                  <option key={p.id} value={p.id}>{p.name}</option>))}
              </select>
            </label>)}
          {others.length === 0 && (
            <label style={{ display: "block", marginBottom: 4 }}>
              <input type="radio" checked={what === "keep"}
                     onChange={() => setWhat("keep")} />{" "}
              Keep them — the bill goes back to one BOQ, with every line
              still on it
            </label>)}
          <label style={{ display: "block", marginBottom: 8 }}>
            <input type="radio" checked={what === "delete"}
                   onChange={() => setWhat("delete")} />{" "}
            Delete them with the BOQ — their costs and workings go too
          </label>
          <button type="button" disabled={busy}
                  style={{ ...buttonStyle, padding: "4px 14px",
                           background: "#c0392b", borderColor: "#c0392b" }}
                  onClick={() => {
                    if (what === "delete" && !window.confirm(
                      `Delete ${pkg.name} and its ${pkg.rows} rows? `
                      + "This cannot be undone.")) return;
                    onRemove(what === "move" ? { lines: "move", into }
                      : { lines: what });
                  }}>
            Remove {pkg.name}</button>{" "}
          <button type="button" style={small}
                  onClick={() => setRemoving(false)}>Cancel</button>
        </div>
      )}
    </div>
  );
}

// The grand summary of a divided bill: one row for each BOQ. The discount,
// provisional sums and GST are the offer's and sit on the Offer tab.
function GrandSummary({ boq, packages, canEdit, busy, onOpen, onOrder }) {
  const split = boq.split_rates;
  const total = Number(boq.total) || 0;
  const money = (v) => (Number(v) ? fmt(v) : "—");
  const num = { ...td, textAlign: "right", whiteSpace: "nowrap",
                fontVariantNumeric: "tabular-nums" };
  const foot = { ...num, fontWeight: 700, borderTop: "2px solid var(--line)" };
  const ids = packages.map((p) => p.id);
  const shift = (i, dir) => {
    const next = ids.slice();
    [next[i], next[i + dir]] = [next[i + dir], next[i]];
    onOrder(next);
  };
  const cost = packages.reduce((a, p) => a + Number(p.estimated_cost || 0), 0);
  const allCosted = packages.every((p) => p.costed_lines === p.priced_lines);
  const pct = (amount, c) => (Number(c) > 0
    ? `${((Number(amount) - Number(c)) / Number(c) * 100).toFixed(1)}%` : "—");
  return (
    <div style={{ margin: "4px 0 8px", border: "1px solid var(--line)",
                  borderRadius: 10, overflow: "hidden" }}>
      <div style={{ padding: "8px 12px", fontSize: 12, fontWeight: 700,
                    letterSpacing: ".04em", textTransform: "uppercase",
                    color: "var(--navy)", background: "#f4f7fa" }}>
        Grand summary · {packages.length} BOQ{packages.length === 1 ? "" : "s"}
      </div>
      <div style={{ overflowX: "auto" }}>
        <table style={{ width: "100%", borderCollapse: "collapse",
                        fontSize: 12.5 }}>
          <thead>
            <tr>
              <th style={{ ...th, width: 40 }}>No</th>
              <th style={th}>BOQ</th>
              <th style={{ ...th, textAlign: "right", width: 54 }}>Bills</th>
              <th style={{ ...th, textAlign: "right", width: 60 }}>Lines</th>
              {split && <th style={{ ...th, textAlign: "right", width: 120 }}>
                Material</th>}
              {split && <th style={{ ...th, textAlign: "right", width: 120 }}>
                Labour</th>}
              <th style={{ ...th, textAlign: "right", width: 140 }}>
                Amount ({boq.currency})</th>
              <th style={{ ...th, textAlign: "right", width: 60 }}>Share</th>
              <th style={{ ...th, textAlign: "right", width: 130 }}
                  title="Internal — never printed">Est. cost</th>
              <th style={{ ...th, textAlign: "right", width: 70 }}
                  title="Internal — never printed">Markup</th>
              <th style={{ ...th, width: 150 }}>Priced by</th>
              {canEdit && <th style={{ ...th, width: 56 }} />}
            </tr>
          </thead>
          <tbody>
            {packages.map((p, i) => (
              <tr key={p.id}>
                <td style={td}>{p.no}</td>
                <td style={td}>
                  <a href="#" title="Open this BOQ"
                     onClick={(e) => { e.preventDefault(); onOpen(p.id); }}
                     style={{ color: "var(--link, var(--sky))",
                              textDecoration: "none", fontWeight: 600 }}>
                    {p.name}</a></td>
                <td style={{ ...num, color: "var(--muted)" }}>{p.bills.length}</td>
                <td style={{ ...num, color: "var(--muted)" }}>{p.lines}</td>
                {split && <td style={num}>{money(p.amount_supply)}</td>}
                {split && <td style={num}>{money(p.amount_install)}</td>}
                <td style={{ ...num, fontWeight: 600 }}>{money(p.amount)}</td>
                <td style={{ ...num, color: "var(--muted)" }}>
                  {total > 0 && Number(p.amount)
                    ? `${(Number(p.amount) / total * 100).toFixed(1)}%` : "—"}
                </td>
                <td style={num}
                    title={p.costed_lines < p.priced_lines
                      ? `${p.costed_lines} of ${p.priced_lines} lines costed`
                      : ""}>
                  {money(p.estimated_cost)}
                  {p.costed_lines < p.priced_lines ? " *" : ""}</td>
                <td style={num}>
                  {p.priced_lines > 0 && p.costed_lines === p.priced_lines
                    ? pct(p.amount, p.estimated_cost) : "—"}</td>
                <td style={td}>
                  {p.assigned_to || <span style={{ color: "var(--muted)" }}>—</span>}
                  {" "}{p.priced
                    ? <Chip tone="ok">Priced</Chip>
                    : p.rows > 0 ? <Chip tone="info">Being priced</Chip>
                      : <Chip tone="alert">Empty</Chip>}</td>
                {canEdit && (
                  <td style={{ ...td, whiteSpace: "nowrap" }}>
                    <button type="button" title="Move up" style={miniBtn}
                            disabled={busy || i === 0}
                            onClick={() => shift(i, -1)}>▲</button>{" "}
                    <button type="button" title="Move down" style={miniBtn}
                            disabled={busy || i === packages.length - 1}
                            onClick={() => shift(i, 1)}>▼</button>
                  </td>)}
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <td style={{ ...foot, textAlign: "left" }} colSpan={4}>
                Total of the BOQs</td>
              {split && <td style={foot}>{fmt(boq.total_supply)}</td>}
              {split && <td style={foot}>{fmt(boq.total_install)}</td>}
              <td style={foot}>{fmt(boq.total)}</td>
              <td style={foot} />
              <td style={foot}>{money(cost)}{allCosted ? "" : " *"}</td>
              <td style={foot}>{allCosted ? pct(boq.total, cost) : "—"}</td>
              <td style={foot} colSpan={canEdit ? 2 : 1} />
            </tr>
          </tfoot>
        </table>
      </div>
      <div style={{ padding: "8px 12px", fontSize: 12, color: "var(--muted)",
                    borderTop: "1px solid var(--line)" }}>
        The discount, provisional sums and GST belong to the whole offer and
        are added once, on the Offer tab. Each BOQ prints with its own
        summary and bills, after the final summary.
        {!allCosted && " * Not every line is costed, so no markup is shown."}
      </div>
    </div>
  );
}

function BillSummary({ boq, moveTo = [], busy, onMove }) {
  const bills = boq.bills || [];
  if (bills.length < 2) return null;
  // A bill loaded under the wrong BOQ is moved to the right one from here,
  // with its lines and what was worked on them (owner 2026-12-13).
  const canMove = moveTo.length > 0 && !!onMove;
  // A project's bill won as several BOQs shows them all: each bill says
  // which BOQ it is in. With one BOQ open on a tender that would only repeat
  // the BOQ's name down the column.
  const part = boq.package ? {} : Object.fromEntries(
    (boq.packages || []).map((p) => [p.id, p.name]));
  const split = boq.split_rates;
  const total = Number(boq.total) || 0;
  const money = (v) => (Number(v) ? fmt(v) : "—");
  const go = (id) => document.getElementById(`boq-line-${id}`)
    ?.scrollIntoView({ behavior: "smooth", block: "center" });
  const num = { ...td, textAlign: "right", whiteSpace: "nowrap",
                fontVariantNumeric: "tabular-nums" };
  const foot = { ...num, fontWeight: 700, borderTop: "2px solid var(--line)",
                 position: "sticky", bottom: 0, background: "#fff" };
  return (
    <div style={{ margin: "4px 0 16px", border: "1px solid var(--line)",
                  borderRadius: 10, overflow: "hidden" }}>
      <div style={{ padding: "8px 12px", fontSize: 12, fontWeight: 700,
                    letterSpacing: ".04em", textTransform: "uppercase",
                    color: "var(--navy)", background: "#f4f7fa" }}>
        Summary · {bills.length} bills
      </div>
      <div style={{ maxHeight: 420, overflow: "auto" }}>
        <table style={{ width: "100%", borderCollapse: "collapse",
                        fontSize: 12.5 }}>
          <thead>
            <tr>
              <th style={{ ...th, width: 40 }}>No</th>
              <th style={th}>Bill</th>
              <th style={{ ...th, textAlign: "right", width: 60 }}>Lines</th>
              {split && <th style={{ ...th, textAlign: "right", width: 130 }}>
                Material</th>}
              {split && <th style={{ ...th, textAlign: "right", width: 130 }}>
                Labour</th>}
              <th style={{ ...th, textAlign: "right", width: 140 }}>
                Amount ({boq.currency})</th>
              <th style={{ ...th, textAlign: "right", width: 64 }}>Share</th>
              {canMove && <th style={{ ...th, width: 150 }} />}
            </tr>
          </thead>
          <tbody>
            {bills.map((b) => (
              <tr key={b.first_id}>
                <td style={td}>{b.no}</td>
                <td style={td}>
                  <a href="#" title="Go to this bill"
                     onClick={(e) => { e.preventDefault(); go(b.first_id); }}
                     style={{ color: "var(--link, var(--sky))",
                              textDecoration: "none", fontWeight: 600 }}>
                    {part[b.package] ? `${part[b.package]} — ` : ""}{b.name}</a></td>
                <td style={{ ...num, color: "var(--muted)" }}>{b.lines}</td>
                {split && <td style={num}>{money(b.amount_supply)}</td>}
                {split && <td style={num}>{money(b.amount_install)}</td>}
                <td style={{ ...num, fontWeight: 600 }}>{money(b.amount)}</td>
                <td style={{ ...num, color: "var(--muted)" }}>
                  {total > 0 && Number(b.amount)
                    ? `${(Number(b.amount) / total * 100).toFixed(1)}%` : "—"}
                </td>
                {canMove && (
                  <td style={{ ...td, textAlign: "right" }}>
                    <select value="" disabled={busy}
                            aria-label={`Move ${b.name} to another BOQ`}
                            title="Move this bill, with its lines, to another BOQ"
                            onChange={(e) => {
                              const into = moveTo.find(
                                (p) => String(p.id) === e.target.value);
                              if (into && window.confirm(
                                `Move "${b.name}" (${b.lines} lines) to `
                                + `${into.name}?`)) onMove(b.first_id, into.id);
                            }}
                            style={{ fontSize: 11.5, padding: "2px 4px",
                                     maxWidth: 140, color: "var(--muted)" }}>
                      <option value="">Move to…</option>
                      {moveTo.map((p) => (
                        <option key={p.id} value={p.id}>{p.name}</option>))}
                    </select></td>)}
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <td style={{ ...foot, textAlign: "left" }} colSpan={3}>Total</td>
              {split && <td style={foot}>{fmt(boq.total_supply)}</td>}
              {split && <td style={foot}>{fmt(boq.total_install)}</td>}
              <td style={foot}>{fmt(boq.total)}</td>
              <td style={foot} />
              {canMove && <td style={foot} />}
            </tr>
          </tfoot>
        </table>
      </div>
    </div>
  );
}

function BoqTable({ boq, working, onWork }) {
  const split = boq.split_rates;
  return (
    <div style={{ overflowX: "auto" }}>
      <table style={{ width: "100%", borderCollapse: "collapse",
                      fontSize: 12.5 }}>
        <thead>
          <tr>
            <th style={{ ...th, width: 54 }}>Code</th>
            <th style={th}>Description</th>
            <th style={{ ...th, width: 44 }}>Unit</th>
            <th style={{ ...th, textAlign: "right", width: 70 }}>Qty</th>
            {working && <th style={{ ...th, textAlign: "right", width: 76,
                                     color: "#8a6d00" }}>
              {split ? "Mat. cost" : "Cost"}</th>}
            {working && <th style={{ ...th, textAlign: "right", width: 62,
                                     color: "#8a6d00" }}>Mk %</th>}
            {split ? (
              <>
                <th style={{ ...th, textAlign: "right" }}>Material</th>
                {working && <th style={{ ...th, textAlign: "right", width: 76,
                                         color: "#8a6d00" }}>Lab. cost</th>}
                {working && <th style={{ ...th, textAlign: "right", width: 62,
                                         color: "#8a6d00" }}>Mk %</th>}
                <th style={{ ...th, textAlign: "right" }}>Labour</th>
              </>
            ) : (
              <th style={{ ...th, textAlign: "right" }}>Rate</th>
            )}
            <th style={{ ...th, textAlign: "right", width: 100 }}>Amount</th>
            {working && <th style={{ ...th, width: 34 }} />}
          </tr>
        </thead>
        <tbody>
          {boq.items.map((it) => it.is_heading ? (
            <tr key={it.id}>
              <td colSpan={(split ? 7 : 6) + (working ? (split ? 5 : 3) : 0)}
                  style={{ ...td, fontWeight: 700, color: "var(--navy)",
                           background: "#f4f7fa" }}>
                {it.item_code ? `${it.item_code}  ` : ""}{it.description
                  || it.section}</td>
            </tr>
          ) : it.is_discount ? (
            <tr key={it.id} id={`boq-line-${it.id}`}>
              <td style={td}>{it.item_code}</td>
              <td style={{ ...td, whiteSpace: "pre-wrap" }}>{it.description}
                <span style={{ marginLeft: 6, fontSize: 10, color: "#8a1f2f",
                  background: "#fde8ec", padding: "0 5px", borderRadius: 8 }}>
                  Discount</span></td>
              <td style={td} colSpan={(split ? 3 : 2) + (working ? (split ? 4 : 2) : 0)} />
              <td style={{ ...td, textAlign: "right", fontWeight: 600,
                           color: "#b0402f" }}>{fmt(it.amount)}</td>
              {working && <td style={td} />}
            </tr>
          ) : it.price_note ? (
            // No price of its own: the line is answered where the money goes.
            <tr key={it.id} id={`boq-line-${it.id}`}>
              <td style={td}>{it.item_code}</td>
              <td style={{ ...td, whiteSpace: "pre-wrap" }}>{it.description}
                <VeNote it={it} /></td>
              <td style={td}>{it.unit}</td>
              <td style={{ ...td, textAlign: "right" }}>
                {it.qty != null ? fmt(it.qty) : ""}</td>
              <td style={td} colSpan={(split ? 2 : 1) + (working ? (split ? 4 : 2) : 0)} />
              <td style={{ ...td, textAlign: "right", fontWeight: 600,
                           color: "var(--muted)", whiteSpace: "nowrap" }}>
                {it.price_note_label}</td>
              {working && <td style={td} />}
            </tr>
          ) : (
            <tr key={it.id} id={`boq-line-${it.id}`}>
              <td style={td}>{it.item_code}</td>
              <td style={{ ...td, whiteSpace: "pre-wrap" }}>{it.description}
                <VeNote it={it} /></td>
              <td style={td}>{it.unit}</td>
              <td style={{ ...td, textAlign: "right" }}>
                {it.qty != null ? fmt(it.qty) : ""}</td>
              {working && <td style={{ ...td, textAlign: "right",
                                       color: "#8a6d00" }}>
                {it.unit_cost != null ? fmt(it.unit_cost) : ""}</td>}
              {working && <td style={{ ...td, textAlign: "right",
                                       color: "#8a6d00" }}>
                {it.markup_percent != null ? `${fmt(it.markup_percent)}%` : ""}</td>}
              {split ? (
                <>
                  <td style={{ ...td, textAlign: "right" }}>
                    {it.rate_supply != null ? fmt(it.rate_supply) : ""}</td>
                  {working && <td style={{ ...td, textAlign: "right",
                                           color: "#8a6d00" }}>
                    {it.labour_cost != null ? fmt(it.labour_cost) : ""}</td>}
                  {working && <td style={{ ...td, textAlign: "right",
                                           color: "#8a6d00" }}>
                    {it.labour_markup_percent != null
                      ? `${fmt(it.labour_markup_percent)}%` : ""}</td>}
                  <td style={{ ...td, textAlign: "right" }}>
                    {it.rate_install != null ? fmt(it.rate_install) : ""}</td>
                </>
              ) : (
                <td style={{ ...td, textAlign: "right" }}>
                  {fmt(it.rate_total)}</td>
              )}
              <td style={{ ...td, textAlign: "right", fontWeight: 600 }}>
                {fmt(it.amount)}</td>
              {working && (
                <td style={{ ...td, textAlign: "center" }}>
                  <button onClick={() => onWork?.(it)}
                          title={it.has_working ? "Open the working behind this rate"
                                                : "Build up the cost of this line"}
                          style={{ ...ghostButton, padding: "0 6px", fontSize: 13,
                                   lineHeight: "20px",
                                   color: it.has_working ? "#1a7f37" : "var(--muted)",
                                   borderColor: it.has_working ? "#1a7f37" : "var(--line)" }}>
                    {it.has_working ? "Σ" : "+"}</button>
                </td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// A lightweight editable grid for manual entry / corrections. Import handles
// the bulk; this is for tweaks and small BOQs.
function BoqEditor({ root, boq, onDone, working, pkg }) {
  const blank = () => ({ section: "", item_code: "", description: "",
    unit: "", qty: "", unit_cost: "", markup_percent: "", rate_supply: "",
    labour_cost: "", labour_markup_percent: "", rate_install: "",
    is_heading: false, is_discount: false, price_note: "" });
  const [rows, setRows] = useState(
    boq.items.length
      ? boq.items.map((i) => ({ id: i.id, section: i.section,
          item_code: i.item_code, description: i.description, unit: i.unit,
          qty: i.qty ?? "", unit_cost: i.unit_cost ?? "",
          markup_percent: i.markup_percent ?? "",
          rate_supply: i.rate_supply ?? "",
          labour_cost: i.labour_cost ?? "",
          labour_markup_percent: i.labour_markup_percent ?? "",
          rate_install: i.rate_install ?? "", is_heading: i.is_heading,
          is_discount: i.is_discount, price_note: i.price_note || "" }))
      : [blank()]);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = (i, k, v) =>
    setRows(rows.map((r, j) => j === i ? { ...r, [k]: v } : r));
  // A line the client provides, or one covered by our other rates, has no
  // price of its own — it is answered in the money column instead of being
  // left blank, which would read as included (owner 2026-11-29).
  const setNote = (i, v) => setRows(rows.map((r, j) => j !== i ? r : (v
    ? { ...r, price_note: v, unit_cost: "", markup_percent: "",
        rate_supply: "", labour_cost: "", labour_markup_percent: "",
        rate_install: "" }
    : { ...r, price_note: "" })));
  // The QS's working. Each leg is one equation — rate = cost × (1 + markup)
  // — so whichever of the three is typed, the others follow. Material and
  // labour have their own cost AND their own markup: on a supply-and-
  // installation-separate offer they are marked up differently (owner
  // 2026-09-17).
  const num = (v) => (v === "" || v == null ? null : Number(v));
  const r3 = (n) => String(Math.round(n * 1000) / 1000);
  const r2 = (n) => String(Math.round(n * 100) / 100);
  const LEGS = { unit_cost: "M", markup_percent: "M", rate_supply: "M",
                 labour_cost: "L", labour_markup_percent: "L",
                 rate_install: "L" };
  const FIELDS = { M: ["unit_cost", "markup_percent", "rate_supply"],
                   L: ["labour_cost", "labour_markup_percent", "rate_install"] };
  const work = (i, k, v) => setRows(rows.map((r, j) => {
    if (j !== i) return r;
    const next = { ...r, [k]: v };
    const [ck, mkk, rk] = FIELDS[LEGS[k]];
    const cost = num(next[ck]), mk = num(next[mkk]), rate = num(next[rk]);
    if (k === ck || k === mkk) {
      if (cost != null && mk != null) next[rk] = r3(cost * (1 + mk / 100));
      else if (k === ck && cost && rate != null)
        next[mkk] = r2((rate / cost - 1) * 100);
    } else if (cost && rate != null) {
      next[mkk] = r2((rate / cost - 1) * 100);
    }
    return next;
  }));

  async function save() {
    setError(null); setBusy(true);
    try {
      // one BOQ of a divided bill is saved on its own: a colleague pricing
      // another is not written over
      const data = await api(`${root}/boq/items`,
        { method: "POST",
          body: pkg ? { rows, package: pkg.id } : { rows } });
      onDone(data);
    } catch (e) { setError(e.message); setBusy(false); }
  }

  return (
    <section style={card}>
      <div style={{ display: "flex", alignItems: "center", gap: 10,
                    marginBottom: 8 }}>
        <Eyebrow>Edit BOQ{pkg ? ` · ${pkg.name}` : ""}</Eyebrow>
        <span style={{ fontSize: 12, color: "var(--muted)" }}>
          Tick <b>H</b> for a bill/section heading. Tick <b>D</b> for a discount
          — enter the amount in Material; it lowers the BOQ total and is claimed
          by % like any line. Leave Labour blank for a combined rate. A line
          with no price of its own is answered under <b>Price</b> — By
          client, Included, N/A or Excluded — and prints that in its amount
          column.
          {working && <> <b>Cost</b> and <b>Mk %</b> are your working and
          never print: on each leg, type any two of cost, markup and rate and
          the third follows.</>}</span>
        <div style={{ marginLeft: "auto", display: "flex", gap: 8 }}>
          <button style={ghostButton} disabled={busy}
                  onClick={() => onDone(null)}>Cancel</button>
          <button style={{ ...buttonStyle, padding: "4px 14px" }}
                  disabled={busy} onClick={save}>
            {busy ? "Saving…" : (pkg ? `Save ${pkg.name}` : "Save BOQ")}</button>
        </div>
      </div>
      {error && <p style={{ color: "#c0392b", fontSize: 13 }}>{error}</p>}
      <div style={{ overflowX: "auto" }}>
        <table style={{ borderCollapse: "collapse", fontSize: 12 }}>
          <thead><tr>
            {["H", "D", "Section", "Code", "Description", "Unit", "Qty",
              "Price",
              ...(working ? ["Mat. cost", "Mk %"] : []),
              working ? "Material rate" : "Material",
              ...(working ? ["Lab. cost", "Mk %"] : []),
              working ? "Labour rate" : "Labour", ""]
              .map((h, i) => <th key={i} style={th}>{h}</th>)}
          </tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                <td style={td}>
                  <input type="checkbox" checked={r.is_heading}
                         title="Heading row" disabled={r.is_discount}
                         onChange={(e) => set(i, "is_heading",
                           e.target.checked)} /></td>
                <td style={td}>
                  <input type="checkbox" checked={r.is_discount}
                         title="Discount line (enter amount in Material)"
                         disabled={r.is_heading}
                         onChange={(e) => set(i, "is_discount",
                           e.target.checked)} /></td>
                <td style={td}><input value={r.section} style={cell(120)}
                  onChange={(e) => set(i, "section", e.target.value)} /></td>
                <td style={td}><input value={r.item_code} style={cell(56)}
                  onChange={(e) => set(i, "item_code", e.target.value)} /></td>
                <td style={td}><input value={r.description} style={cell(280)}
                  onChange={(e) => set(i, "description", e.target.value)} /></td>
                <td style={td}><input value={r.unit} style={cell(50)}
                  disabled={r.is_heading || r.is_discount}
                  onChange={(e) => set(i, "unit", e.target.value)} /></td>
                <td style={td}><input value={r.qty} type="number" style={cell(70)}
                  disabled={r.is_heading || r.is_discount}
                  onChange={(e) => set(i, "qty", e.target.value)} /></td>
                <td style={td}>
                  <select value={r.price_note || ""} style={cell(92)}
                          title="Why the line has no price, if it has none"
                          disabled={r.is_heading || r.is_discount}
                          onChange={(e) => setNote(i, e.target.value)}>
                    <option value="">priced</option>
                    <option value="BY_CLIENT">By client</option>
                    <option value="INCLUDED">Included</option>
                    <option value="NA">N/A</option>
                    <option value="EXCLUDED">Excluded</option>
                  </select></td>
                {working && (
                  <td style={td}><input value={r.unit_cost} type="number"
                    style={{ ...cell(80), background: "#fbf7ea" }}
                    title="Expected cost per unit — internal"
                    disabled={r.is_heading || r.is_discount || !!r.price_note}
                    onChange={(e) => work(i, "unit_cost", e.target.value)} /></td>)}
                {working && (
                  <td style={td}><input value={r.markup_percent} type="number"
                    style={{ ...cell(66), background: "#fbf7ea" }}
                    title="Markup on cost, % — internal"
                    disabled={r.is_heading || r.is_discount || !!r.price_note}
                    onChange={(e) => work(i, "markup_percent", e.target.value)} /></td>)}
                <td style={td}><input value={r.rate_supply} type="number"
                  style={cell(80)} disabled={r.is_heading || !!r.price_note}
                  placeholder={r.is_discount ? "Discount amt" : ""}
                  onChange={(e) => (working ? work : set)(i, "rate_supply",
                                                          e.target.value)} /></td>
                {working && (
                  <td style={td}><input value={r.labour_cost} type="number"
                    style={{ ...cell(80), background: "#fbf7ea" }}
                    title="Expected labour cost per unit — internal"
                    disabled={r.is_heading || r.is_discount || !!r.price_note}
                    onChange={(e) => work(i, "labour_cost", e.target.value)} /></td>)}
                {working && (
                  <td style={td}><input value={r.labour_markup_percent}
                    type="number" style={{ ...cell(66), background: "#fbf7ea" }}
                    title="Markup on labour cost, % — internal"
                    disabled={r.is_heading || r.is_discount || !!r.price_note}
                    onChange={(e) => work(i, "labour_markup_percent",
                                          e.target.value)} /></td>)}
                <td style={td}><input value={r.rate_install} type="number"
                  style={cell(80)}
                  disabled={r.is_heading || r.is_discount || !!r.price_note}
                  onChange={(e) => (working ? work : set)(i, "rate_install",
                                                          e.target.value)} /></td>
                <td style={td}>
                  <RowTools rows={rows} i={i} setRows={setRows} blank={blank} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <button style={{ ...ghostButton, padding: "3px 10px", marginTop: 8 }}
              onClick={() => setRows([...rows, blank()])}>+ row</button>
    </section>
  );
}

const cell = (w) => ({ ...inputStyle, width: w, padding: "3px 5px",
  fontSize: 12 });

/* The build-up behind one line's cost — the QS's working, kept as typed.
 * Each row is a resource per unit of the item; a numeric cell takes a number
 * or a formula (=1200/40). Labour rows total into the labour cost, the rest
 * into the material cost; each leg's markup gives its rate, and Save writes
 * all of it onto the line (owner 2026-09-17). Never printed. */
const KINDS = [["MATERIAL", "Material"], ["LABOUR", "Labour"],
               ["PLANT", "Plant"], ["SUBCONTRACT", "Subcontract"],
               ["OTHER", "Other"]];
const evalCell = (s) => {
  s = String(s ?? "").trim();
  if (!s) return null;
  if (s[0] === "=") s = s.slice(1);
  s = s.replace(/,/g, "");
  if (!/^[\d\s.+\-*/()]+$/.test(s)) return NaN;
  try { const v = Function(`"use strict"; return (${s})`)();
        return Number.isFinite(v) ? v : NaN; } catch { return NaN; }
};
const rowAmount = (r) => {
  const q = evalCell(r.qty), p = evalCell(r.rate), w = evalCell(r.waste) ?? 0;
  if (q == null || p == null) return null;
  if ([q, p, w].some(Number.isNaN)) return NaN;
  return q * p * (1 + w / 100);
};
const blankRow = (kind = "MATERIAL") => ({ kind, description: "", qty: "",
                                           unit: "", rate: "", waste: "",
                                           quote_id: "" });

function WorkingsModal({ root, boq, item, me, canEdit, onClose, onSaved }) {
  const [rows, setRows] = useState(null);
  const [mm, setMm] = useState("");
  const [lm, setLm] = useState("");
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [copying, setCopying] = useState(false);
  const [q, setQ] = useState("");
  const [hits, setHits] = useState([]);
  const [quotes, setQuotes] = useState([]);
  const [filing, setFiling] = useState(false);
  const tbodyRef = useRef(null);
  const tenderId = root.startsWith("/tenders/") ? root.split("/")[2] : null;
  useEffect(() => {
    if (!tenderId) return;
    api(`/tenders/${tenderId}/quotes`).then((r) => setQuotes(r.quotes))
      .catch(() => {});
  }, [tenderId]);

  useEffect(() => {
    api(`${root}/boq/items/${item.id}/workings`).then((w) => {
      setRows(w.rows.length ? w.rows.map((r) => ({ ...r })) : [blankRow()]);
      setMm(w.material_markup ?? item.markup_percent ?? "");
      setLm(w.labour_markup ?? item.labour_markup_percent ?? "");
    }).catch((e) => setErr(e.message));
  }, [root, item.id]);   // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!copying) return undefined;
    const id = setTimeout(() => {
      api(`${root}/boq/workings/search?q=${encodeURIComponent(q)}`)
        .then((r) => setHits(r.results)).catch(() => setHits([]));
    }, 250);
    return () => clearTimeout(id);
  }, [copying, q, root]);

  if (!rows) return null;
  const set = (i, k, v) => setRows(rows.map((r, j) => j === i ? { ...r, [k]: v } : r));
  const add = (after) => {
    const next = [...rows];
    next.splice(after == null ? rows.length : after + 1, 0, blankRow());
    setRows(next);
    setTimeout(() => {
      const trs = tbodyRef.current?.querySelectorAll("tr");
      const tr = trs?.[after == null ? trs.length - 1 : after + 1];
      tr?.querySelector("input")?.focus();
    }, 0);
  };
  const amounts = rows.map(rowAmount);
  const mat = rows.reduce((s, r, i) => r.kind !== "LABOUR" && amounts[i] > 0 ? s + amounts[i] : s, 0);
  const lab = rows.reduce((s, r, i) => r.kind === "LABOUR" && amounts[i] > 0 ? s + amounts[i] : s, 0);
  const hasLab = rows.some((r) => r.kind === "LABOUR");
  const mmN = Number(mm) || 0, lmN = Number(lm) || 0;
  const mRate = mat * (1 + mmN / 100), lRate = lab * (1 + lmN / 100);
  const bad = amounts.some(Number.isNaN);

  async function save() {
    setBusy(true); setErr(null);
    try {
      const r = await api(`${root}/boq/items/${item.id}/workings`, {
        method: "PUT", body: { rows, material_markup: mm === "" ? null : mm,
                               labour_markup: lm === "" ? null : lm } });
      onSaved(r.boq);
    } catch (e) { setErr(e.message); setBusy(false); }
  }
  async function copyFrom(hit) {
    try {
      const w = await api(`/tenders/${hit.tender_id}/boq/items/${hit.item_id}/workings`);
      setRows(w.rows.map((r) => ({ ...r })));
      if (w.material_markup != null) setMm(w.material_markup);
      if (w.labour_markup != null) setLm(w.labour_markup);
      setCopying(false); setQ(""); setHits([]);
    } catch (e) { setErr(e.message); }
  }
  const num = (v) => Number(v).toLocaleString(undefined,
    { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const wcell = (w, extra) => ({ ...inputStyle, width: w, padding: "3px 5px",
                                 fontSize: 12, ...extra });
  const leg = { flex: "1 1 240px", background: "#f6f8fa", borderRadius: 8,
                padding: "8px 12px", fontSize: 12.5 };

  return (
    <div onClick={onClose}
         style={{ position: "fixed", inset: 0, background: "rgba(10,20,30,0.45)",
                  zIndex: 60, display: "flex", alignItems: "center",
                  justifyContent: "center", padding: 16 }}>
      <div onClick={(e) => e.stopPropagation()}
           style={{ background: "#fff", borderRadius: 10, width: "min(960px, 100%)",
                    maxHeight: "92vh", overflow: "auto", padding: "14px 18px",
                    boxShadow: "0 12px 40px rgba(0,0,0,0.25)" }}>
        <div style={{ display: "flex", gap: 10, alignItems: "baseline",
                      flexWrap: "wrap" }}>
          <strong style={{ fontSize: 15, color: "var(--sp-navy)" }}>
            Workings — {item.item_code ? `${item.item_code} ` : ""}{item.description}
          </strong>
          <span style={{ fontSize: 12, color: "var(--muted)" }}>
            per {item.unit || "unit"} · {fmt(item.qty)} {item.unit} in the bill ·
            internal, never prints</span>
          <span style={{ marginLeft: "auto", display: "flex", gap: 6 }}>
            {/* what a resource has cost us before, while its rate is typed */}
            <PriceLookupButton me={me}
                               style={{ padding: "3px 10px", fontSize: 12 }} />
            {canEdit && (
              <button style={{ ...ghostButton, padding: "3px 10px", fontSize: 12 }}
                      onClick={() => setCopying(!copying)}>⧉ Copy working from…</button>)}
            <button style={{ ...ghostButton, padding: "3px 10px", fontSize: 12 }}
                    onClick={onClose}>✕</button>
          </span>
        </div>
        {err && <p style={{ color: "#c0392b", fontSize: 12.5, margin: "6px 0 0" }}>{err}</p>}

        {copying && (
          <div style={{ marginTop: 8, border: "1px solid var(--line)", borderRadius: 8,
                        padding: 8 }}>
            <input autoFocus value={q} onChange={(e) => setQ(e.target.value)}
                   placeholder="Search worked lines across tenders — e.g. piling"
                   style={{ ...inputStyle, width: "100%" }} />
            <div style={{ maxHeight: 180, overflow: "auto", marginTop: 6 }}>
              {hits.map((h) => (
                <div key={h.item_id} onClick={() => copyFrom(h)}
                     style={{ display: "flex", gap: 10, padding: "4px 6px", cursor: "pointer",
                              fontSize: 12.5, borderTop: "1px solid var(--line)" }}>
                  <span style={{ fontFamily: "var(--font-mono)", color: "var(--muted)" }}>{h.tender_ref}</span>
                  <span style={{ flex: 1 }}>{h.item_code ? `${h.item_code} ` : ""}{h.description}</span>
                  <span style={{ color: "var(--muted)" }}>{h.rows} rows · mat {h.unit_cost ?? "—"} · lab {h.labour_cost ?? "—"} / {h.unit}</span>
                </div>))}
              {q && hits.length === 0 && (
                <div style={{ fontSize: 12, color: "var(--muted)", padding: 6 }}>No worked line matches.</div>)}
            </div>
          </div>)}

        <div style={{ overflowX: "auto", marginTop: 10 }}>
          <table style={{ borderCollapse: "collapse", fontSize: 12, width: "100%" }}>
            <thead><tr>
              {["Kind", "Description", `Qty / ${item.unit || "unit"}`, "Unit", "Rate",
                "Waste %", "Amount", "Quote", ""].map((h, i) => (
                <th key={i} style={{ ...th, textAlign: i >= 2 && i <= 6 && i !== 3 ? "right" : "left" }}>{h}</th>))}
            </tr></thead>
            <tbody ref={tbodyRef}>
              {rows.map((r, i) => (
                <tr key={i}>
                  <td style={td}>
                    <select value={r.kind} disabled={!canEdit}
                            onChange={(e) => set(i, "kind", e.target.value)}
                            style={wcell(112, { background: r.kind === "LABOUR" ? "#eeedfe" : "#e1f5ee" })}>
                      {KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                    </select></td>
                  <td style={td}><input value={r.description} disabled={!canEdit}
                    style={wcell("100%")} placeholder="Resource"
                    onChange={(e) => set(i, "description", e.target.value)} /></td>
                  <td style={td}><input value={r.qty} disabled={!canEdit}
                    style={wcell(86, { textAlign: "right", fontFamily: "var(--font-mono)" })}
                    placeholder="=1/40"
                    onChange={(e) => set(i, "qty", e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && canEdit && (e.preventDefault(), add(i))} /></td>
                  <td style={td}><input value={r.unit} disabled={!canEdit}
                    style={wcell(54)} placeholder="h"
                    onChange={(e) => set(i, "unit", e.target.value)} /></td>
                  <td style={td}><input value={r.rate} disabled={!canEdit}
                    style={wcell(86, { textAlign: "right", fontFamily: "var(--font-mono)" })}
                    onChange={(e) => set(i, "rate", e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && canEdit && (e.preventDefault(), add(i))} /></td>
                  <td style={td}><input value={r.waste} disabled={!canEdit}
                    style={wcell(60, { textAlign: "right" })}
                    onChange={(e) => set(i, "waste", e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && canEdit && (e.preventDefault(), add(i))} /></td>
                  <td style={{ ...td, textAlign: "right", fontVariantNumeric: "tabular-nums",
                               color: Number.isNaN(amounts[i]) ? "#c0392b" : undefined }}>
                    {amounts[i] == null ? "" : Number.isNaN(amounts[i]) ? "?" : num(amounts[i])}</td>
                  <td style={{ ...td, whiteSpace: "nowrap" }}>
                    {tenderId && (
                      <select value={r.quote_id || ""} disabled={!canEdit}
                              onChange={(e) => set(i, "quote_id", e.target.value)}
                              title="The supplier quote this rate came from"
                              style={wcell(150)}>
                        <option value="">— no quote —</option>
                        {quotes.map((qq) => (
                          <option key={qq.id} value={qq.id}>
                            {qq.supplier}{qq.reference ? ` · ${qq.reference}` : ""}
                            {qq.expired ? " (expired)" : ""}</option>))}
                      </select>)}
                    {r.quote_id && (() => {
                      const qq = quotes.find((x) => String(x.id) === String(r.quote_id));
                      return qq?.url ? (
                        <a href={qq.url} target="_blank" rel="noreferrer"
                           title={`Open ${qq.supplier}'s quote`}
                           style={{ marginLeft: 4, textDecoration: "none" }}>
                          {qq.is_link ? "🔗" : "📄"}</a>) : null; })()}
                  </td>
                  <td style={td}>
                    {canEdit && (
                      <button title="Remove row" onClick={() => setRows(rows.filter((_, j) => j !== i))}
                              style={{ ...ghostButton, padding: "0 6px", fontSize: 12,
                                       color: "#c0392b" }}>✕</button>)}
                  </td>
                </tr>))}
            </tbody>
          </table>
        </div>
        {canEdit && (
          <div style={{ display: "flex", gap: 10, alignItems: "center", marginTop: 6 }}>
            <button style={{ ...ghostButton, padding: "2px 10px", fontSize: 12 }}
                    onClick={() => add()}>+ Row</button>
            <span style={{ fontSize: 11.5, color: "var(--muted)" }}>
              Enter adds a row below. A cell takes a formula: =1200/40. Labour in h or day
              counts towards the manpower on the offer snapshot.</span>
            {tenderId && (
              <button style={{ ...ghostButton, padding: "2px 10px", fontSize: 12,
                               marginLeft: "auto" }}
                      onClick={() => setFiling(!filing)}>
                {filing ? "Hide" : "＋ File a supplier quote"}</button>)}
          </div>)}
        {filing && tenderId && (
          <div style={{ marginTop: 6, padding: 8, border: "1px solid var(--line)",
                        borderRadius: 8 }}>
            <QuoteForm tenderId={tenderId} compact
                       onDone={(r) => { setQuotes(r.tender.quotes || []);
                                        setFiling(false); }} />
          </div>)}

        <div style={{ display: "flex", gap: 12, flexWrap: "wrap", marginTop: 12 }}>
          <div style={leg}>
            <div style={{ color: "var(--muted)" }}>Material, plant and subcontract</div>
            <div style={{ fontSize: 16, fontWeight: 700 }}>cost / {item.unit || "unit"} {num(mat)}</div>
            <div style={{ display: "flex", gap: 6, alignItems: "center", marginTop: 4 }}>
              markup % <input value={mm} type="number" disabled={!canEdit}
                              onChange={(e) => setMm(e.target.value)}
                              style={wcell(70, { textAlign: "right" })} />
              → Material rate <strong>{num(mRate)}</strong>
            </div>
          </div>
          <div style={{ ...leg, opacity: hasLab ? 1 : 0.6 }}>
            <div style={{ color: "var(--muted)" }}>Labour</div>
            <div style={{ fontSize: 16, fontWeight: 700 }}>cost / {item.unit || "unit"} {num(lab)}</div>
            <div style={{ display: "flex", gap: 6, alignItems: "center", marginTop: 4 }}>
              markup % <input value={lm} type="number" disabled={!canEdit || !hasLab}
                              onChange={(e) => setLm(e.target.value)}
                              style={wcell(70, { textAlign: "right" })} />
              → Labour rate <strong>{num(lRate)}</strong>
            </div>
            {!hasLab && <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
              no labour rows — the line is priced on one rate</div>}
          </div>
        </div>

        <div style={{ display: "flex", gap: 12, alignItems: "center", marginTop: 12,
                      flexWrap: "wrap", fontSize: 12.5 }}>
          <span>Unit cost <strong>{num(mat + lab)}</strong> · combined rate{" "}
            <strong>{num(mRate + lRate)}</strong> · overall markup{" "}
            <strong>{mat + lab ? (((mRate + lRate) / (mat + lab) - 1) * 100).toFixed(1) : "0.0"}%</strong>
            {" "}· line amount <strong>{boq.currency} {num((mRate + lRate) * Number(item.qty || 0))}</strong></span>
          <span style={{ marginLeft: "auto", display: "flex", gap: 8 }}>
            <button style={ghostButton} onClick={onClose}>{canEdit ? "Cancel" : "Close"}</button>
            {canEdit && (
              <button style={{ ...buttonStyle, padding: "5px 14px" }}
                      disabled={busy || bad} onClick={save}
                      title={bad ? "Fix the cells marked ? first" : ""}>
                {busy ? "Saving…" : "Save to line"}</button>)}
          </span>
        </div>
      </div>
    </div>
  );
}

// Review the draft captured from a client PDF/Excel: correct any cell, watch
// the reconciliation banner, then load it into the live BOQ.
function BoqCaptureReview({ draft, onDone }) {
  const clean = (rows) => rows.map((r) => ({
    section: r.section || "", item_code: r.item_code || "",
    description: r.description || "", unit: r.unit || "",
    qty: r.qty ?? "", rate_supply: r.rate_supply ?? "",
    rate_install: r.rate_install ?? "", rate_combined: r.rate_combined ?? "",
    is_heading: !!r.is_heading }));
  const blank = () => ({ section: "", item_code: "", description: "", unit: "",
    qty: "", rate_supply: "", rate_install: "", rate_combined: "",
    is_heading: false });
  const [d, setD] = useState(draft);
  const [rows, setRows] = useState(clean(draft.rows));
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const split = d.rate_mode === "SPLIT";
  const set = (i, k, v) =>
    setRows(rows.map((r, j) => j === i ? { ...r, [k]: v } : r));

  async function save() {
    setError(null); setBusy(true);
    try {
      const upd = await api(`/boq-imports/${d.id}`,
        { method: "PUT", body: { rows } });
      setD(upd); setRows(clean(upd.rows));
    } catch (e) { setError(e.message); }
    setBusy(false);
  }
  async function confirm() {
    setError(null); setBusy(true);
    try {
      await api(`/boq-imports/${d.id}`, { method: "PUT", body: { rows } });
      const boq = await api(`/boq-imports/${d.id}/commit`, { method: "POST" });
      onDone(boq);
    } catch (e) { setError(e.message); setBusy(false); }
  }
  async function discard() {
    if (!window.confirm("Discard this captured draft?")) return;
    try { await api(`/boq-imports/${d.id}`, { method: "DELETE" }); } catch { /* */ }
    onDone(null);
  }

  const m = d.meta || {};
  const priced = rows.filter((r) => !r.is_heading).length;
  const warnCount = (d.rows || []).reduce(
    (s, r) => s + (r.warnings?.length || 0), 0);

  return (
    <section style={card}>
      <div style={{ display: "flex", alignItems: "center", gap: 10,
                    marginBottom: 8, flexWrap: "wrap" }}>
        <Eyebrow meta={d.filename}>Review captured BOQ</Eyebrow>
        <Chip tone="info">{split ? "Supply + Install" : "Single rate"}</Chip>
        <div style={{ marginLeft: "auto", display: "flex", gap: 8 }}>
          <button style={{ ...ghostButton, color: "#c0392b" }} disabled={busy}
                  onClick={discard}>Discard</button>
          <button style={ghostButton} disabled={busy} onClick={save}>
            {busy ? "…" : "Save draft"}</button>
          <button style={{ ...buttonStyle, padding: "4px 14px" }} disabled={busy}
                  onClick={confirm}>Confirm &amp; load into BOQ</button>
        </div>
      </div>

      {/* reconciliation + warnings banner */}
      <div style={{ display: "flex", gap: 16, flexWrap: "wrap", fontSize: 12.5,
        padding: "8px 10px", borderRadius: 8, marginBottom: 8,
        background: m.reconciled === false ? "#fff4e5" : "#eef6f0" }}>
        <span>Extracted total <strong>{fmt(m.extracted_total)}</strong></span>
        {m.printed_total != null && (
          <span>PDF total <strong>{fmt(m.printed_total)}</strong>{" "}
            {m.reconciled === true ? "✓ matches"
              : m.reconciled === false ? "⚠ differs — check for missed lines"
              : ""}</span>
        )}
        {m.printed_total == null && (
          <span style={{ color: "var(--muted)" }}>
            no printed total found to reconcile against</span>
        )}
        <span style={{ marginLeft: "auto" }}>{priced} priced lines ·{" "}
          {warnCount > 0
            ? <strong style={{ color: "#b35900" }}>{warnCount} to check</strong>
            : "no warnings"}</span>
      </div>
      {error && <p style={{ color: "#c0392b", fontSize: 13 }}>{error}</p>}
      <p style={{ fontSize: 12, color: "var(--muted)", margin: "0 0 6px" }}>
        Correct anything the extractor got wrong, then confirm. Nothing touches
        the live BOQ until you load it. Save draft keeps your edits for later.
      </p>

      <div style={{ overflowX: "auto" }}>
        <table style={{ borderCollapse: "collapse", fontSize: 12 }}>
          <thead><tr>
            {["", "Section", "Code", "Description", "Unit", "Qty",
              ...(split ? ["Material", "Labour"] : ["Rate"]), "⚠", ""]
              .map((h, i) => <th key={i} style={th}>{h}</th>)}
          </tr></thead>
          <tbody>
            {rows.map((r, i) => {
              const w = d.rows[i]?.warnings || [];
              return (
                <tr key={i} style={w.length
                  ? { background: "#fff8ef" } : undefined}>
                  <td style={td}>
                    <input type="checkbox" checked={r.is_heading}
                      title="Heading row"
                      onChange={(e) => set(i, "is_heading", e.target.checked)} />
                  </td>
                  <td style={td}><input value={r.section} style={cell(110)}
                    onChange={(e) => set(i, "section", e.target.value)} /></td>
                  <td style={td}><input value={r.item_code} style={cell(52)}
                    onChange={(e) => set(i, "item_code", e.target.value)} /></td>
                  <td style={td}><input value={r.description} style={cell(260)}
                    onChange={(e) => set(i, "description", e.target.value)} /></td>
                  <td style={td}><input value={r.unit} style={cell(46)}
                    disabled={r.is_heading}
                    onChange={(e) => set(i, "unit", e.target.value)} /></td>
                  <td style={td}><input value={r.qty} style={cell(66)}
                    disabled={r.is_heading}
                    onChange={(e) => set(i, "qty", e.target.value)} /></td>
                  {split ? (
                    <>
                      <td style={td}><input value={r.rate_supply} style={cell(74)}
                        disabled={r.is_heading}
                        onChange={(e) => set(i, "rate_supply",
                          e.target.value)} /></td>
                      <td style={td}><input value={r.rate_install} style={cell(74)}
                        disabled={r.is_heading}
                        onChange={(e) => set(i, "rate_install",
                          e.target.value)} /></td>
                    </>
                  ) : (
                    <td style={td}><input value={r.rate_combined} style={cell(74)}
                      disabled={r.is_heading}
                      onChange={(e) => set(i, "rate_combined",
                        e.target.value)} /></td>
                  )}
                  <td style={{ ...td, color: "#b35900", fontSize: 11,
                    maxWidth: 130 }} title={w.join(", ")}>
                    {w.length ? w.join(", ") : ""}</td>
                  <td style={td}>
                    <RowTools rows={rows} i={i} setRows={setRows}
                      blank={blank} /></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <button style={{ ...ghostButton, padding: "3px 10px", marginTop: 8 }}
        onClick={() => setRows([...rows, blank()])}>
        + row</button>
      <span style={{ fontSize: 11, color: "var(--muted)", marginLeft: 10 }}>
        Warnings refresh on Save draft.</span>
    </section>
  );
}
