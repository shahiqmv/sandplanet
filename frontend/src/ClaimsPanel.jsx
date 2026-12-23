import { Fragment, useEffect, useState } from "react";
import { api } from "./api.js";
import Discussion from "./Discussion.jsx";
import { Chip, Eyebrow, buttonStyle, card, ghostButton, inputStyle, td, th }
  from "./ui.jsx";

const EDIT_ROLES = ["PM", "ADMIN", "DIRECTOR", "QS"];
// who links manual invoices to a claim — the people who record them
const BILL_ROLES = ["QS", "FINANCE", "DIRECTOR", "ADMIN"];
// Certifying an IPA is the Director's clearance (the QS prepares + submits).
const CERTIFY_ROLES = ["DIRECTOR", "ADMIN"];
// BOQ + claim (IPA) values carry 3 dp — the QS working precision; the tax
// invoice rounds back to 2 dp on its own PDF. Percentages stay at 2 dp.
const fmt = (v) =>
  Number(v || 0).toLocaleString("en-US", { minimumFractionDigits: 3,
    maximumFractionDigits: 3 });
const pct = (v) =>
  Number(v || 0).toLocaleString("en-US", { minimumFractionDigits: 2,
    maximumFractionDigits: 2 });
const signed = (v) => (Number(v) < 0 ? `(${fmt(-v)})` : fmt(v));
const STATUS_TONE = { DRAFT: "info", SUBMITTED: "info", CERTIFIED: "ok",
  PAID: "ok", REJECTED: "alert" };
const TYPE_LABEL = { ADVANCE: "Advance", INTERIM: "Interim",
  RELEASE: "Retention release", FINAL: "Final account" };

// Progress claims (interim payment applications / IPCs) — the QS values work
// done to date against the BOQ + approved variations and claims the balance,
// applying advance recovery, retention and output GST (the Soneva IPA layout).
export default function ClaimsPanel({ projectId, me, initialOpenId }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [openId, setOpenId] = useState(initialOpenId || null);
  const [busy, setBusy] = useState(false);
  const [receiptForm, setReceiptForm] = useState(null);   // null = closed
  const canEdit = EDIT_ROLES.includes(me.role);
  const canCertify = CERTIFY_ROLES.includes(me.role);

  function load() {
    setError(null);
    api(`/projects/${projectId}/claims`).then(setData)
      .catch((e) => setError(e.message));
  }
  useEffect(load, [projectId]); // eslint-disable-line react-hooks/exhaustive-deps

  // `variationId` raises the next claim of a variation billed outside the
  // main scope — its own series (owner 2026-11-22).
  async function raise(claimType, variationId) {
    setError(null); setBusy(true);
    try {
      const d = await api(`/projects/${projectId}/claims/create`,
        { method: "POST", body: {
          ...(claimType ? { claim_type: claimType } : {}),
          ...(variationId ? { variation_id: variationId } : {}) } });
      setData(d);
      setOpenId(d.created_id);
    } catch (e) { setError(e.message); }
    setBusy(false);
  }

  async function recordReceipt() {
    setError(null); setBusy(true);
    try {
      setData(await api(`/projects/${projectId}/receipts`,
        { method: "POST", body: receiptForm }));
      setReceiptForm(null);
    } catch (e) { setError(e.message); }
    setBusy(false);
  }
  async function delReceipt(id) {
    if (!window.confirm("Delete this receipt?")) return;
    setError(null);
    try { setData(await api(`/receipts/${id}/delete`, { method: "DELETE" })); }
    catch (e) { setError(e.message); }
  }

  if (error && !data) return <section style={card}>{error}</section>;
  if (!data) return <section style={card}>Loading…</section>;
  const ccy = data.currency;
  const rev = data.revenue || {};
  const mainCount = data.claims.filter((c) => !c.variation_id).length;
  const voOptions = (data.vo_claimable || []).flatMap((v) => [
    ...(v.can_advance ? [[`ADVANCE:${v.id}`, `${v.ref} — advance claim`]]
                      : []),
    ...(v.can_claim ? [[`:${v.id}`, `${v.ref} — ${
      (v.title || "").slice(0, 40) || "claim"}`]] : []),
  ]);

  return (
    <section style={card}>
      <div style={{ display: "flex", alignItems: "center", gap: 12,
                    marginBottom: 8 }}>
        <Eyebrow meta={`${data.claims.length}`}>Progress claims</Eyebrow>
        {canEdit && (data.can_raise || voOptions.length > 0) && (
          <span style={{ marginLeft: "auto", display: "flex", gap: 8 }}>
            {/* variations this client takes outside the main scope are
                claimed one by one, each in its own series */}
            {voOptions.length > 0 && (
              <select value="" disabled={busy}
                      title="Raise a claim for a variation that is claimed separately from the main scope"
                      onChange={(e) => {
                        const [type, id] = e.target.value.split(":");
                        if (id) raise(type || null, Number(id));
                      }}
                      style={{ ...ghostButton, padding: "4px 8px" }}>
                <option value="">+ Variation claim…</option>
                {voOptions.map(([val, label]) => (
                  <option key={val} value={val}>{label}</option>))}
              </select>
            )}
            {data.can_raise && mainCount === 0 && (
              <button style={{ ...ghostButton, padding: "4px 12px" }}
                      disabled={busy} onClick={() => raise("ADVANCE")}>
                {busy ? "…" : "+ Advance claim"}</button>
            )}
            {data.can_raise && (
              <button style={{ ...ghostButton, padding: "4px 12px" }}
                      disabled={busy} onClick={() => raise()}>
                {busy ? "…" : "+ New claim"}</button>
            )}
          </span>
        )}
      </div>
      {error && <p style={{ color: "#c0392b", fontSize: 13 }}>{error}</p>}
      {!data.can_raise && (
        <p style={{ color: "var(--muted)", fontSize: 13 }}>
          Enter the BOQ first — claims are valued against it.</p>
      )}

      {/* Money-in position (P4) */}
      {data.claims.length > 0 && (
        <div style={{ display: "flex", gap: 18, flexWrap: "wrap", fontSize: 13,
                      margin: "4px 0 14px", padding: "10px 12px",
                      background: "var(--sp-tint,#f5f8fb)", borderRadius: 8 }}>
          <Fig label={Number(rev.separate_vo_value || 0) !== 0
                 ? "Project value (incl. separate VOs)" : "Revised contract"}
               v={`${ccy} ${fmt(rev.contract_revised)}`} />
          <Fig label="Certified revenue"
               v={`${ccy} ${fmt(rev.certified_revenue)}`}
               sub={`${pct(rev.pct_complete)}% complete · ex-GST`} strong />
          <Fig label="Retention held" v={`${ccy} ${fmt(rev.retention_held)}`} />
          <Fig label="Billed (incl GST)" v={`${ccy} ${fmt(rev.billed)}`} />
          <Fig label="Received" v={`${ccy} ${fmt(rev.received)}`} />
          <Fig label="Outstanding" v={`${ccy} ${fmt(rev.outstanding)}`}
               tone={Number(rev.outstanding) > 0 ? "#b0402f" : undefined}
               strong />
        </div>
      )}

      {data.claims.length === 0 && data.can_raise ? (
        <p style={{ color: "var(--muted)", fontSize: 13 }}>
          No claims yet. Raise the first interim application when work is
          ready to certify.</p>
      ) : data.claims.length > 0 && (
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", borderCollapse: "collapse",
                          fontSize: 13 }}>
            <thead><tr>
              <th style={th}>Ref</th><th style={th}>Type</th>
              <th style={th}>Up to</th><th style={th}>Status</th>
              <th style={{ ...th, textAlign: "right" }}>Net due</th>
              <th style={{ ...th, textAlign: "right" }}>GST</th>
              <th style={{ ...th, textAlign: "right" }}>Total {ccy}</th>
            </tr></thead>
            <tbody>
              {data.claims.map((c) => (
                <Fragment key={c.id}>
                  <tr style={{ cursor: "pointer" }}
                      onClick={() => setOpenId(openId === c.id ? null : c.id)}>
                    <td style={{ ...td, fontWeight: 600, color: "var(--navy)" }}>
                      {openId === c.id ? "▾ " : "▸ "}{c.ref}
                      {c.variation_id && (
                        <div style={{ fontWeight: 400, fontSize: 11,
                                      color: "var(--muted)" }}>
                          Variation claimed separately
                          {c.variation_title ? ` · ${c.variation_title}`
                            : ""}</div>)}</td>
                    <td style={td}>{TYPE_LABEL[c.claim_type] || c.claim_type}</td>
                    <td style={td}>{c.work_done_upto || "—"}</td>
                    <td style={td}>
                      <Chip tone={STATUS_TONE[c.status] || "info"}>
                        {c.status}</Chip></td>
                    <td style={{ ...td, textAlign: "right" }}>
                      {fmt(c.net_due)}</td>
                    <td style={{ ...td, textAlign: "right" }}>{fmt(c.gst)}</td>
                    <td style={{ ...td, textAlign: "right", fontWeight: 700 }}>
                      {fmt(c.total)}</td>
                  </tr>
                  {openId === c.id && (
                    <tr><td colSpan={7} style={{ padding: 0 }}>
                      <ClaimEditor claimId={c.id} ccy={ccy} canEdit={canEdit}
                                   canCertify={canCertify}
                                   isAdmin={me.role === "ADMIN"}
                                   canBill={BILL_ROLES.includes(me.role)}
                                   onChange={(d) => d && setData(d)}
                                   reloadList={load} />
                    </td></tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Client receipts (P4) */}
      {data.claims.length > 0 && (
        <div style={{ marginTop: 16 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <Eyebrow meta={`${data.receipts.length}`}>Client receipts</Eyebrow>
            {canEdit && !receiptForm && (
              <button style={{ ...ghostButton, marginLeft: "auto",
                               padding: "4px 12px" }}
                      onClick={() => setReceiptForm({ amount: "",
                        received_on: "", claim_id: "", reference: "",
                        note: "" })}>+ Record receipt</button>
            )}
          </div>
          {receiptForm && (
            <ReceiptForm form={receiptForm} setForm={setReceiptForm} ccy={ccy}
                         claims={data.claims} busy={busy}
                         onSave={recordReceipt} />
          )}
          {data.receipts.length === 0 ? (
            <p style={{ color: "var(--muted)", fontSize: 13, margin: "6px 0 0" }}>
              No client receipts recorded yet.</p>
          ) : (
            <div style={{ overflowX: "auto" }}>
              <table style={{ width: "100%", borderCollapse: "collapse",
                              fontSize: 13, marginTop: 6 }}>
                <thead><tr>
                  <th style={th}>Date</th><th style={th}>Against</th>
                  <th style={th}>Reference</th>
                  <th style={{ ...th, textAlign: "right" }}>Amount {ccy}</th>
                  <th style={th} />
                </tr></thead>
                <tbody>
                  {data.receipts.map((r) => (
                    <tr key={r.id}>
                      <td style={td}>{r.received_on}</td>
                      <td style={td}>{r.claim_ref || "—"}</td>
                      <td style={td}>{r.reference || "—"}</td>
                      <td style={{ ...td, textAlign: "right",
                                   fontWeight: 600 }}>{fmt(r.amount)}</td>
                      <td style={{ ...td, textAlign: "right" }}>
                        {canEdit && (
                          <button style={{ ...ghostButton, padding: "2px 8px",
                            fontSize: 12, color: "#c0392b" }}
                            onClick={() => delReceipt(r.id)}>delete</button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function Fig({ label, v, sub, strong, tone }) {
  return (
    <div>
      <div style={{ fontSize: 11, color: "var(--muted)",
                    textTransform: "uppercase", letterSpacing: ".04em" }}>
        {label}</div>
      <div style={{ fontWeight: strong ? 700 : 500, fontSize: strong ? 15 : 13,
                    color: tone || (strong ? "var(--navy)" : "inherit") }}>
        {v}</div>
      {sub && <div style={{ fontSize: 11, color: "var(--muted)" }}>{sub}</div>}
    </div>
  );
}

function ReceiptForm({ form, setForm, ccy, claims, busy, onSave }) {
  const set = (k, v) => setForm({ ...form, [k]: v });
  const billable = claims.filter(
    (c) => ["CERTIFIED", "PAID"].includes(c.status));
  return (
    <div style={{ ...card, margin: "8px 0",
                  background: "var(--sp-tint,#f5f8fb)", display: "flex",
                  gap: 8, flexWrap: "wrap", alignItems: "center" }}>
      <input type="number" placeholder={`Amount (${ccy})`} value={form.amount}
             onChange={(e) => set("amount", e.target.value)}
             style={{ ...inputStyle, width: 140 }} />
      <input type="date" value={form.received_on}
             onChange={(e) => set("received_on", e.target.value)}
             style={{ ...inputStyle, width: 150 }} />
      <select value={form.claim_id}
              onChange={(e) => set("claim_id", e.target.value)}
              style={{ ...inputStyle, width: 180 }}>
        <option value="">Against claim… (optional)</option>
        {billable.map((c) => (
          <option key={c.id} value={c.id}>{c.ref}</option>
        ))}
      </select>
      <input placeholder="Bank / TT ref" value={form.reference}
             onChange={(e) => set("reference", e.target.value)}
             style={{ ...inputStyle, width: 160 }} />
      <button style={{ ...buttonStyle, padding: "4px 14px" }} disabled={busy}
              onClick={onSave}>Save receipt</button>
      <button style={ghostButton}
              onClick={() => setForm(null)}>Cancel</button>
    </div>
  );
}

// a column heading that stays put while its table scrolls beneath it
// (its rule is drawn as a shadow: a collapsed table's border scrolls away)
const stuck = { ...th, position: "sticky", top: 0, zIndex: 1,
  background: "var(--sp-tint,#f5f8fb)", borderBottom: "none",
  boxShadow: "inset 0 -2px 0 var(--sky)" };
const sameName = (a, b) => (a || "").trim().toLowerCase()
  === (b || "").trim().toLowerCase();
const numCell = { ...inputStyle, width: 84, padding: "3px 5px", fontSize: 12,
  textAlign: "right" };

function ClaimEditor({ claimId, ccy, canEdit, canCertify, isAdmin, canBill,
                       onChange, reloadList }) {
  const [billing, setBilling] = useState(false);
  const [d, setD] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  // local editable copies
  const [meta, setMeta] = useState(null);
  const [vals, setVals] = useState({});   // line id -> {pct, qty}
  const [deds, putDeds] = useState([]);   // back-charge lines being edited
  // typed and not yet saved — Submit waits for it
  const [dirty, setDirty] = useState(false);
  const setDeds = (rows) => { putDeds(rows); setDirty(true); };
  const [presets, setPresets] = useState([]);

  function hydrate(detail) {
    setD(detail);
    const c = detail.claim;
    setMeta({ claim_type: c.claim_type, basis: c.basis,
      work_done_upto: c.work_done_upto || "",
      material_on_site: c.material_on_site, material_off_site: c.material_off_site,
      retention_released: c.retention_released,
      recovery_pct: c.recovery_pct,
      advance_recovered_override: c.advance_recovered_override ?? "",
      retention_held_override: c.retention_held_override ?? "" });
    const v = {};
    detail.lines.forEach((ln) => {
      v[ln.id] = { pct: ln.cumulative_pct ?? "", qty: ln.cumulative_qty ?? "",
                   qi: ln.cumulative_qty_install ?? "" };
    });
    setVals(v);
    putDeds((detail.deduction_lines || []).map((dl) => ({
      label: dl.label, cumulative_amount: dl.cumulative,
      before_gst: !!dl.before_gst, kind: dl.kind || "BACK_CHARGE" })));
    setDirty(false);
  }
  useEffect(() => {
    api(`/claims/${claimId}`).then(hydrate).catch((e) => setError(e.message));
    api("/deduction-presets").then(setPresets).catch(() => {});
  }, [claimId]);

  if (error && !d) return <div style={{ padding: 12,
    color: "#c0392b" }}>{error}</div>;
  if (!d) return <div style={{ padding: 12, color: "var(--muted)" }}>Loading…</div>;

  const c = d.claim;
  const w = d.waterfall;
  const editable = canEdit && c.status === "DRAFT";
  // back charges earlier claims raised that this claim does not restate —
  // and, of those, the ones the list being edited has not picked up either
  const carried = d.carried_deductions || [];
  // each BOQ of a contract of several; none on any other contract
  const boqs = d.package_summary || [];
  const pending = carried.filter((dl) =>
    !deds.some((row) => sameName(row.label, dl.label)));
  const measured = meta.basis === "MEASURED";
  // A discount line and a unit-BOQ lump bill are always valued by % complete,
  // even on a measured claim (the backend flags them is_percent_only).
  const measuredLine = (ln) =>
    measured && !(ln.is_percent_only ?? ln.is_discount);

  async function save() {
    setError(null); setBusy(true);
    try {
      await api(`/claims/${claimId}/meta`, { method: "POST", body: {
        claim_type: meta.claim_type, basis: meta.basis,
        work_done_upto: meta.work_done_upto || null,
        material_on_site: meta.material_on_site || 0,
        material_off_site: meta.material_off_site || 0,
        retention_released: meta.retention_released || 0,
        recovery_pct: meta.recovery_pct || 0,
        advance_recovered_override: meta.advance_recovered_override,
        retention_held_override: meta.retention_held_override } });
      const rows = d.lines.map((ln) => ({ id: ln.id,
        cumulative_pct: vals[ln.id]?.pct === "" ? null : vals[ln.id]?.pct,
        cumulative_qty: vals[ln.id]?.qty === "" ? null : vals[ln.id]?.qty,
        ...(ln.is_split ? { cumulative_qty_install:
          vals[ln.id]?.qi === "" ? null : vals[ln.id]?.qi } : {}) }));
      await api(`/claims/${claimId}/items`, { method: "POST", body: { rows } });
      await api(`/claims/${claimId}/deductions`, { method: "POST", body: {
        rows: deds.filter((x) => (x.label || "").trim()) } });
      const fresh = await api(`/claims/${claimId}`);
      hydrate(fresh);
      reloadList();
    } catch (e) { setError(e.message); }
    setBusy(false);
  }
  async function status(s) {
    setError(null); setBusy(true);
    try {
      const fresh = await api(`/claims/${claimId}/status`,
        { method: "POST", body: { status: s } });
      hydrate(fresh);
      reloadList();
    } catch (e) { setError(e.message); }
    setBusy(false);
  }
  async function del() {
    setError(null); setBusy(true);
    try {
      const list = await api(`/claims/${claimId}/delete`, { method: "DELETE" });
      onChange(list);
    } catch (e) { setError(e.message); setBusy(false); }
  }

  const setV = (id, k, val) => {
    setVals({ ...vals, [id]: { ...vals[id], [k]: val } }); setDirty(true); };
  const setM = (k, val) => { setMeta({ ...meta, [k]: val }); setDirty(true); };

  return (
    <div style={{ ...card, margin: "6px 0", background: "var(--sp-tint,#f5f8fb)" }}>
      {/* Header meta */}
      <div style={{ display: "flex", gap: 12, flexWrap: "wrap",
                    alignItems: "center", marginBottom: 10, fontSize: 13 }}>
        <strong style={{ color: "var(--navy)" }}>{c.ref}</strong>
        <label>Type{" "}
          <select value={meta.claim_type} disabled={!editable}
                  onChange={(e) => setM("claim_type", e.target.value)}
                  style={{ ...inputStyle, width: 150 }}>
            {Object.entries(TYPE_LABEL).map(([k, v]) =>
              <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <label>Basis{" "}
          <select value={meta.basis} disabled={!editable}
                  onChange={(e) => setM("basis", e.target.value)}
                  style={{ ...inputStyle, width: 140 }}>
            <option value="PERCENT">% complete</option>
            <option value="MEASURED">Measured qty</option>
          </select>
          {(c.basis_inherited ?? c.basis_locked) && (
            <span style={{ marginLeft: 6, fontSize: 11, color: "var(--muted)" }}
                  title="Carried from the previous claim — change it if the client now certifies on the other basis; earlier claims keep their own basis.">
              carried from previous claim</span>)}
        </label>
        <label>Work done up to{" "}
          <input type="date" value={meta.work_done_upto} disabled={!editable}
                 onChange={(e) => setM("work_done_upto", e.target.value)}
                 style={{ ...inputStyle, width: 150 }} />
        </label>
      </div>
      {error && <p style={{ color: "#c0392b", fontSize: 13 }}>{error}</p>}

      {/* The summary first: on a long bill it was a scroll past every
          line to reach it (owner 2026-12-02). */}
      <div style={{ display: "flex", gap: 20, flexWrap: "wrap",
                    margin: "8px 0 14px" }}>
        <div style={{ flex: "1 1 320px", maxWidth: 420 }}>
          <table style={{ width: "100%", borderCollapse: "collapse",
                          fontSize: 13 }}>
            <tbody>
              <W label="Value of work done (BOQ)" v={w.k1_work_done} ccy={ccy} />
              {Number(w.k4_variations) !== 0 &&
                <W label="Variations" v={w.k4_variations} ccy={ccy} />}
              {Number(w.k2_material_on_site) !== 0 &&
                <W label="Material on site" v={w.k2_material_on_site} ccy={ccy} />}
              {Number(w.k3_material_off_site) !== 0 &&
                <W label="Material off site" v={w.k3_material_off_site}
                   ccy={ccy} />}
              <W label="Gross cumulative" v={w.k_gross} ccy={ccy} strong />
              {Number(w.advance_received) !== 0 &&
                <W label="Advance received" v={w.advance_received} ccy={ccy} />}
              <W label="Less advance recovery" v={-w.advance_recovered}
                 ccy={ccy} neg />
              {/* Back charges netted off before GST, above retention */}
              {(d.deduction_lines || []).filter((dl) => dl.before_gst && dl.kind !== "WITHHELD").map((dl, i) => (
                <W key={`pre-${i}`} label={`Less back charge — ${dl.label}`}
                   v={-dl.cumulative} ccy={ccy} neg />
              ))}
              {/* ...and the ones an earlier claim raised that this claim
                  does not restate: still deducted, so still listed */}
              {carried.filter((dl) => dl.before_gst && dl.kind !== "WITHHELD").map((dl, i) => (
                <W key={`cpre-${i}`} label={`Less back charge — ${dl.label}`}
                   from={dl.from_ref} v={-dl.cumulative} ccy={ccy} neg />
              ))}
              {/* what the client holds against a snag; released when its
                  running total comes down (owner 2026-10-07) */}
              {(d.deduction_lines || []).filter((dl) => dl.kind === "WITHHELD").map((dl, i) => (
                <W key={`wh-${i}`} label={`Less amount withheld — ${dl.label}`}
                   v={-dl.cumulative} ccy={ccy} neg />
              ))}
              {carried.filter((dl) => dl.kind === "WITHHELD").map((dl, i) => (
                <W key={`cwh-${i}`} label={`Less amount withheld — ${dl.label}`}
                   from={dl.from_ref} v={-dl.cumulative} ccy={ccy} neg />
              ))}
              <W label="Less retention" v={-w.retention_held} ccy={ccy} neg />
              {Number(w.retention_released) !== 0 &&
                <W label="Add retention released" v={w.retention_released}
                   ccy={ccy} />}
              <W label="Net cumulative certified" v={w.net_cumulative}
                 ccy={ccy} strong />
              <W label="Less previously certified" v={-w.previously_certified}
                 ccy={ccy} neg />
              <W label="Net now due (ex-GST)" v={w.net_due} ccy={ccy} strong />
              <W label={`Output GST @ ${pct(c.gst_pct)}%`} v={w.gst}
                 ccy={ccy} />
              <W label="Total incl. GST" v={w.total} ccy={ccy} strong />
              {/* Back charges: GST-inclusive client contra, after GST */}
              {(d.deduction_lines || []).filter((dl) => !dl.before_gst).map((dl, i) => (
                <W key={i} label={`Less back charge — ${dl.label}`}
                   v={-(dl.present ?? dl.cumulative)} ccy={ccy} neg />
              ))}
              {Number(w.deductions_present) !== 0 &&
                <W label="Net amount to pay" v={w.net_to_pay} ccy={ccy} big />}
            </tbody>
          </table>
          {/* After GST a back charge is taken on the claim that raises it
              and never again, so an earlier one is not a line above — but
              it is in the cumulative on the certificate. */}
          {carried.some((dl) => !dl.before_gst) && (
            <div style={{ fontSize: 11.5, color: "var(--muted)",
                          padding: "6px 6px 0" }}>
              Taken after GST on earlier claims, not again on this one:{" "}
              {carried.filter((dl) => !dl.before_gst).map((dl, i) => (
                <span key={i}>{i > 0 && " · "}{dl.label}{" "}
                  {fmt(dl.cumulative)} ({dl.from_ref})</span>))}
            </div>)}
        </div>
        <div style={{ flex: "1 1 240px", maxHeight: 420, overflowY: "auto" }}>
          <div style={{ fontSize: 11, color: "var(--muted)",
                        textTransform: "uppercase", letterSpacing: ".04em",
                        marginBottom: 4 }}>
            {boqs.length > 0 ? "By BOQ and bill" : "By bill / section"}</div>
          <table style={{ width: "100%", borderCollapse: "collapse",
                          fontSize: 12 }}>
            <thead><tr>
              <th style={stuck}>{boqs.length > 0 ? "BOQ / bill" : "Section"}</th>
              <th style={{ ...stuck, textAlign: "right" }}>This claim</th>
              <th style={{ ...stuck, textAlign: "right" }}>Cumulative</th>
            </tr></thead>
            <tbody>
              {d.section_summary.map((s, i) => {
                // A contract of several BOQs (FOH, BOH, MEP): each BOQ's
                // own total sits above its bills (owner 2026-12-13).
                const g = s.package
                  && s.package !== d.section_summary[i - 1]?.package
                  ? boqs.find((b) => b.package === s.package) : null;
                return (
                  <Fragment key={`${s.package || ""}|${s.section}`}>
                    {g && (
                      <tr style={{ background: "var(--sky-soft,#eef4f9)",
                                   fontWeight: 700, color: "var(--navy)" }}>
                        <td style={td}>{g.package}</td>
                        <td style={{ ...td, textAlign: "right" }}>
                          {fmt(g.current)}</td>
                        <td style={{ ...td, textAlign: "right" }}>
                          {fmt(g.cumulative)}</td>
                      </tr>)}
                    <tr>
                      <td style={{ ...td,
                                   paddingLeft: boqs.length > 0 ? 16 : undefined }}>
                        {s.section}</td>
                      <td style={{ ...td, textAlign: "right" }}>
                        {fmt(s.current)}</td>
                      <td style={{ ...td, textAlign: "right" }}>
                        {fmt(s.cumulative)}</td>
                    </tr>
                  </Fragment>);
              })}
            </tbody>
          </table>
        </div>
      </div>


      {/* The downloads and the approval buttons follow the summary they act
          on, above the lines (owner 2026-12-02). */}
      {/* Documents (P5) */}
      {c.status !== "DRAFT" && (
        <div style={{ display: "flex", gap: 14, margin: "0 0 4px",
                      flexWrap: "wrap", alignItems: "center" }}>
          <a href={`/api/v1/claims/${claimId}/ipa.pdf`} target="_blank"
             rel="noreferrer" style={{ fontSize: 13, color: "var(--navy)",
                                       fontWeight: 600 }}>
            ⬇ {["CERTIFIED", "PAID"].includes(c.status)
              ? "Payment certificate (IPC)" : "Payment application (IPA)"}</a>
          {["CERTIFIED", "PAID"].includes(c.status)
            && !(c.billed_by || []).length && (
            <a href={`/api/v1/claims/${claimId}/invoice.pdf`} target="_blank"
               rel="noreferrer" style={{ fontSize: 13, color: "var(--navy)",
                                         fontWeight: 600 }}>
              ⬇ Tax invoice{c.invoice_no ? ` · ${c.invoice_no}` : ""}</a>
          )}
          {/* billed to the client as manual invoices, not its own (owner
              2026-10-24 — SFR CASUAL's advance went as two invoices) */}
          {(c.billed_by || []).length > 0 && (
            <span style={{ fontSize: 13 }}>
              <span style={{ color: "var(--muted)" }}>Billed as </span>
              {c.billed_by.map((b, i) => {
                const paid = Number(b.received) >= Number(b.amount) - 0.01;
                return (
                  <span key={b.id}>
                    {i > 0 && " · "}
                    {b.pdf_url
                      ? <a href={b.pdf_url} target="_blank" rel="noreferrer"
                           style={{ color: "var(--navy)", fontWeight: 600 }}>
                          ⬇ {b.invoice_no}</a>
                      : <b>{b.invoice_no}</b>}
                    <span style={{ color: paid ? "#1a7f37" : "#b26a00",
                                   fontSize: 12 }}>
                      {" "}({b.currency} {Number(b.amount).toLocaleString(
                        undefined, { minimumFractionDigits: 2 })}
                      {paid ? ", paid" : Number(b.received) > 0
                        ? `, ${Number(b.received).toLocaleString(undefined,
                            { minimumFractionDigits: 2 })} received`
                        : ", outstanding"})</span>
                  </span>);
              })}
            </span>
          )}
          {canBill && ["CERTIFIED", "PAID"].includes(c.status) && (
            <button style={{ ...ghostButton, padding: "2px 10px", fontSize: 12 }}
                    onClick={() => setBilling((v) => !v)}>
              {(c.billed_by || []).length ? "Change billing invoices…"
                : "Billed by manual invoices…"}</button>)}
        </div>
      )}
      {billing && (
        <BillingInvoices claimId={claimId}
          onClose={() => setBilling(false)}
          onSaved={() => { setBilling(false); reloadList?.();
                           api(`/claims/${claimId}`).then(hydrate)
                             .catch(() => {}); }} />)}

      {/* Workflow */}
      {canEdit && (
        <div style={{ display: "flex", gap: 8, margin: "12px 0 14px",
                      flexWrap: "wrap", alignItems: "center" }}>
          {c.status === "DRAFT" && (<>
            {/* Submit now sits above Save: figures typed and not saved
                would be submitted as they were before. */}
            <button style={{ ...buttonStyle, padding: "4px 14px",
                             opacity: dirty ? 0.5 : 1 }}
                    disabled={busy || dirty}
                    title={dirty ? "Save & recalc first — there are unsaved "
                      + "changes" : undefined}
                    onClick={() => status("SUBMITTED")}>
              Submit</button>
            {dirty && (
              <span style={{ fontSize: 12, color: "#b45309" }}>
                unsaved changes — Save &amp; recalc first</span>)}
            <button style={{ ...ghostButton, color: "#c0392b" }}
                    disabled={busy} onClick={del}>Delete</button>
          </>)}
          {c.status === "SUBMITTED" && (<>
            {canCertify ? (<>
              <button style={{ ...buttonStyle, padding: "4px 14px" }}
                      disabled={busy} onClick={() => status("CERTIFIED")}>
                Certify (Director)</button>
              <button style={{ ...ghostButton, color: "#c0392b" }}
                      disabled={busy} onClick={() => status("REJECTED")}>
                Reject</button>
            </>) : (
              <span style={{ fontSize: 12, color: "#8a94a0",
                             alignSelf: "center" }}>
                Awaiting Director clearance</span>
            )}
            <button style={ghostButton} disabled={busy}
                    onClick={() => status("DRAFT")}>Reopen</button>
          </>)}
          {c.status === "CERTIFIED" && (<>
            <button style={{ ...buttonStyle, padding: "4px 14px" }}
                    disabled={busy} onClick={() => status("PAID")}>
              Mark paid</button>
            {isAdmin && c.reopen_blocked_by && (
              <span style={{ fontSize: 12, color: "#8a94a0",
                             alignSelf: "center" }}>
                Can&apos;t be reopened — {c.reopen_blocked_by} is built on it</span>
            )}
            {isAdmin && !c.reopen_blocked_by && (
              <button style={ghostButton} disabled={busy}
                      title={"Reopen this certified claim to amend it (e.g. a "
                        + "back charge). The invoice number is kept."}
                      onClick={() => { if (window.confirm("Reopen this "
                        + "certified claim to amend it? It returns to Draft "
                        + "for editing; the invoice number is kept and it must "
                        + "be re-certified.")) status("DRAFT"); }}>
                Reopen to amend</button>
            )}
          </>)}
          {c.status === "REJECTED" && (
            <button style={ghostButton} disabled={busy}
                    onClick={() => status("DRAFT")}>Reopen</button>
          )}
        </div>
      )}

      {/* Line valuation. A long bill scrolls inside its own frame under
          its headings, so the summary above and Save below stay a short
          scroll away however many lines there are. */}
      <div style={{ overflow: "auto", maxHeight: "72vh" }}>
        <table style={{ width: "100%", borderCollapse: "collapse",
                        fontSize: 12 }}>
          <thead><tr>
            <th style={stuck}>Code</th><th style={stuck}>Description</th>
            {measured && <>
              <th style={{ ...stuck, textAlign: "right" }}
                  title="The BOQ / contract quantity for this line">
                Contract qty</th>
              <th style={{ ...stuck, textAlign: "right" }}>Rate</th>
            </>}
            <th style={{ ...stuck, textAlign: "right" }}>Contract {ccy}</th>
            <th style={{ ...stuck, textAlign: "right" }}>
              {measured ? "Prev qty" : "Prev %"}</th>
            <th style={{ ...stuck, textAlign: "right" }}>
              {measured ? "Qty done" : "% done"}</th>
            <th style={{ ...stuck, textAlign: "right" }}>Previous</th>
            <th style={{ ...stuck, textAlign: "right" }}>This claim</th>
            <th style={{ ...stuck, textAlign: "right" }}>Cumulative</th>
          </tr></thead>
          <tbody>
            {d.lines.map((ln, i) => (
              <Fragment key={ln.id}>
                {/* group header whenever the bill / model section changes —
                    a 1,500-line measured bill is unreadable flat (owner
                    2026-08-11) */}
                {ln.package && ln.package !== d.lines[i - 1]?.package && (
                  <tr>
                    <td colSpan={measured ? 10 : 8}
                        style={{ ...td, background: "var(--navy)",
                                 color: "#fff", fontWeight: 700,
                                 fontSize: 12.5, letterSpacing: ".03em" }}>
                      {ln.package}</td>
                  </tr>
                )}
                {ln.section && (ln.section !== d.lines[i - 1]?.section
                    || (ln.package || "") !== (d.lines[i - 1]?.package || "")) && (
                  <tr>
                    <td colSpan={measured ? 10 : 8}
                        style={{ ...td, background: "var(--sky-soft,#eef4f9)",
                                 fontWeight: 700, fontSize: 12,
                                 color: "var(--navy)",
                                 borderTop: "2px solid var(--sp-border,#d8e1e8)" }}>
                      {ln.section}</td>
                  </tr>
                )}
              <tr>
                <td style={td}>{ln.item_code}
                  {ln.source === "VO" && (
                    <span style={{ marginLeft: 4, fontSize: 10,
                      color: "#8a6d00", background: "#fff4e0",
                      padding: "0 5px", borderRadius: 8 }}>VO</span>)}
                  {ln.is_discount && (
                    <span style={{ marginLeft: 4, fontSize: 10,
                      color: "#8a1f2f", background: "#fde8ec",
                      padding: "0 5px", borderRadius: 8 }}>Discount</span>)}
                </td>
                <td style={{ ...td, maxWidth: 260 }}>{ln.description}</td>
                {measured && <>
                  <td style={{ ...td, textAlign: "right",
                               whiteSpace: "nowrap" }}>
                    {ln.contract_qty != null
                      ? `${fmt(ln.contract_qty)} ${ln.unit || ""}` : "—"}</td>
                  <td style={{ ...td, textAlign: "right" }}>
                    {ln.rate_supply != null
                      ? `M ${fmt(ln.rate_supply)} + W ${fmt(ln.rate_install)}`
                      : ln.rate != null ? fmt(ln.rate) : "—"}</td>
                </>}
                <td style={{ ...td, textAlign: "right" }}>
                  {fmt(ln.contract_amount)}</td>
                <td style={{ ...td, textAlign: "right", color: "var(--muted)" }}>
                  {ln.is_split
                    ? `M ${ln.previous_qty != null ? fmt(ln.previous_qty) : "—"}`
                      + ` · W ${ln.previous_qty_install != null
                        ? fmt(ln.previous_qty_install) : "—"}`
                    : measuredLine(ln)
                    ? (ln.previous_qty != null ? fmt(ln.previous_qty) : "—")
                    : (ln.previous_pct != null
                        ? `${pct(ln.previous_pct)}%` : "—")}
                </td>
                <td style={{ ...td, textAlign: "right" }}>
                  {/* A split category certifies material (delivered units)
                      and workmanship (installed units) independently. */}
                  {ln.is_split ? (editable ? (
                    <span style={{ whiteSpace: "nowrap" }}>
                      <input type="number" style={{ ...numCell, width: 52 }}
                        title={`Material — units delivered (× ${fmt(ln.rate_supply)})`}
                        placeholder="Mat" value={vals[ln.id]?.qty ?? ""}
                        onChange={(e) => setV(ln.id, "qty", e.target.value)} />
                      {" "}
                      <input type="number" style={{ ...numCell, width: 52 }}
                        title={`Workmanship — units installed (× ${fmt(ln.rate_install)})`}
                        placeholder="Inst" value={vals[ln.id]?.qi ?? ""}
                        onChange={(e) => setV(ln.id, "qi", e.target.value)} />
                    </span>
                  ) : `M ${fmt(ln.cumulative_qty)} · W ${fmt(
                        ln.cumulative_qty_install)}`)
                  : editable ? (
                    <input type="number" style={numCell}
                      value={measuredLine(ln) ? (vals[ln.id]?.qty ?? "")
                        : (vals[ln.id]?.pct ?? "")}
                      onChange={(e) => setV(ln.id,
                        measuredLine(ln) ? "qty" : "pct", e.target.value)} />
                  ) : (measuredLine(ln) ? fmt(ln.cumulative_qty)
                    : `${pct(ln.cumulative_pct)}%`)}
                </td>
                <td style={{ ...td, textAlign: "right", color: "var(--muted)" }}>
                  {fmt(ln.previous_value)}</td>
                <td style={{ ...td, textAlign: "right", fontWeight: 600 }}>
                  {fmt(ln.current_value)}</td>
                <td style={{ ...td, textAlign: "right" }}>
                  {fmt(ln.cumulative_value)}</td>
              </tr>
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>

      {/* Manual header figures + save */}
      {editable && (
        <div style={{ display: "flex", gap: 14, flexWrap: "wrap",
                      alignItems: "center", margin: "10px 0", fontSize: 12 }}>
          <label>Material on site{" "}
            <input type="number" style={numCell} value={meta.material_on_site}
              onChange={(e) => setM("material_on_site", e.target.value)} /></label>
          <label>Material off site{" "}
            <input type="number" style={numCell} value={meta.material_off_site}
              onChange={(e) => setM("material_off_site", e.target.value)} /></label>
          <label>Retention released{" "}
            <input type="number" style={numCell} value={meta.retention_released}
              onChange={(e) => setM("retention_released", e.target.value)} /></label>
          <label title={`Retention held override — pin the exact cumulative `
            + `retention held (blank = rate ${pct(c.retention_pct)}% of work). `
            + `Applies before the claim is certified.`}>
            Retention held override{" "}
            <input type="number" style={numCell}
              value={meta.retention_held_override}
              placeholder={fmt(w.retention_held)}
              onChange={(e) => setM("retention_held_override",
                e.target.value)} /></label>
          {Number(c.advance_pct) > 0 && (
            <>
              <label title="Recovery rate — carries forward; set once">
                Recovery %{" "}
                <input type="number" style={numCell} value={meta.recovery_pct}
                  onChange={(e) => setM("recovery_pct", e.target.value)} /></label>
              <label title="Override this claim's cumulative recovery to recover less (blank = use the rate)">
                Recovered override{" "}
                <input type="number" style={numCell}
                  value={meta.advance_recovered_override}
                  placeholder={fmt(w.advance_recovered)}
                  onChange={(e) => setM("advance_recovered_override",
                    e.target.value)} /></label>
            </>
          )}
          <button style={{ ...buttonStyle, padding: "4px 16px" }}
                  disabled={busy} onClick={save}>
            {busy ? "Saving…" : "Save & recalc"}</button>
        </div>
      )}

      {editable && meta.claim_type !== "ADVANCE" && (
        <div style={{ margin: "6px 0 10px", fontSize: 12 }}>
          <div style={{ fontWeight: 600, color: "var(--navy)",
                        marginBottom: 4 }}>
            Back charges and amounts withheld (cumulative)</div>
          <div style={{ fontSize: 11.5, color: "var(--muted)", marginBottom: 4 }}>
            Enter each line as its total to date, earlier claims included;
            this claim deducts the increase. A <b>back charge</b> is a client
            deduction (after GST: a GST-inclusive contra; before GST: netted
            off the certified work). An <b>amount withheld</b> is what the
            client holds against a pending snag — not a charge, not retention —
            always netted off the certified work; lower its total on a later
            claim and the difference is released.</div>
          {deds.map((row, i) => (
            <div key={i} style={{ display: "flex", gap: 6, marginBottom: 4,
                                  alignItems: "center" }}>
              <input list="ded-presets" placeholder="Item / service"
                value={row.label} style={{ ...inputStyle, width: 260 }}
                onChange={(e) => { const n = deds.slice();
                  n[i] = { ...n[i], label: e.target.value }; setDeds(n); }} />
              <input type="number" placeholder="Cumulative"
                value={row.cumulative_amount} style={numCell}
                onChange={(e) => { const n = deds.slice();
                  n[i] = { ...n[i], cumulative_amount: e.target.value };
                  setDeds(n); }} />
              <select value={row.kind || "BACK_CHARGE"}
                style={{ ...inputStyle, width: 128, padding: "3px 6px" }}
                title="A client deduction, or a sum held against a snag"
                onChange={(e) => { const n = deds.slice();
                  n[i] = { ...n[i], kind: e.target.value,
                           before_gst: e.target.value === "WITHHELD"
                             ? true : n[i].before_gst };
                  setDeds(n); }}>
                <option value="BACK_CHARGE">Back charge</option>
                <option value="WITHHELD">Amount withheld</option>
              </select>
              {row.kind !== "WITHHELD" && (
              <select value={row.before_gst ? "before" : "after"}
                style={{ ...inputStyle, width: 112, padding: "3px 6px" }}
                title="Which side of GST this back charge is taken"
                onChange={(e) => { const n = deds.slice();
                  n[i] = { ...n[i], before_gst: e.target.value === "before" };
                  setDeds(n); }}>
                <option value="after">After GST</option>
                <option value="before">Before GST</option>
              </select>)}
              <button style={{ ...ghostButton, padding: "2px 8px" }}
                onClick={() => setDeds(deds.filter((_, j) => j !== i))}>
                ✕</button>
              {/* The figure is the running total. A line carried over from
                  the last claim at the same figure deducts NOTHING on this
                  one — which read as a broken deduction on SFR Villa 42
                  IPA-02 (owner 2026-10-05). Say what this claim takes. */}
              {(() => {
                // what the name stood at before this claim: on this claim's
                // saved line, or on the earlier claim it is continued from
                const prev = Number(
                  (d.deduction_lines || []).find((dl) =>
                    sameName(dl.label, row.label))?.previous
                  || carried.find((dl) =>
                    sameName(dl.label, row.label))?.cumulative || 0);
                // A new name while earlier ones are left off the list is
                // how a running charge gets taken twice: say what it takes.
                if (!prev && pending.length > 0 && (row.label || "").trim()
                    && Number(row.cumulative_amount || 0) > 0) {
                  return (
                    <span style={{ fontSize: 11.5, color: "#b45309" }}>
                      new on this claim · this claim takes all of it
                    </span>);
                }
                if (!prev) return null;
                const now = Number(row.cumulative_amount || 0) - prev;
                return (
                  <span style={{ fontSize: 11.5,
                                 color: now === 0 ? "#b45309" : "var(--muted)" }}>
                    {prev.toLocaleString(undefined, { minimumFractionDigits: 2 })} already
                    deducted on earlier claims · this claim takes{" "}
                    <b>{now.toLocaleString(undefined, { minimumFractionDigits: 2 })}</b>
                    {now === 0 && " — raise the total to deduct more"}
                  </span>);
              })()}
            </div>
          ))}
          <datalist id="ded-presets">
            {presets.map((p) => <option key={p.id} value={p.name} />)}
          </datalist>
          <button style={{ ...ghostButton, padding: "2px 10px" }}
            onClick={() => setDeds([...deds,
              { label: "", cumulative_amount: "", before_gst: false,
                kind: "BACK_CHARGE" }])}>
            + Add line</button>
          <span style={{ marginLeft: 8, color: "var(--muted)" }}>
            (saved with “Save &amp; recalc”)</span>
          {/* What earlier claims deducted that this list leaves out. It
              all stays deducted — which is right for a charge raised once,
              and wrong for a running one re-worded here (MXR IPA-03, owner
              2026-12-02). The screen cannot tell which; it can say so. */}
          {pending.length > 0 && (
            <div style={{ marginTop: 8, padding: "8px 10px", borderRadius: 8,
                          background: "#fff8e6",
                          border: "1px solid #f0d58a" }}>
              <div style={{ fontWeight: 600, color: "#8a6d00" }}>
                Deducted on earlier claims, not on this list</div>
              <div style={{ fontSize: 11.5, color: "#6b5a1e",
                            margin: "2px 0 6px" }}>
                These stay deducted as they stand; nothing more is taken for
                them on this claim. A line above that replaces one of them
                under a new name is taken <b>on top of it</b> — if its total
                already includes the earlier amount, continue the earlier
                line here and set it to 0.</div>
              {pending.map((dl, i) => (
                <div key={i} style={{ display: "flex", gap: 8, flexWrap: "wrap",
                                      alignItems: "center", marginBottom: 3 }}>
                  <b>{dl.label}</b>
                  <span style={{ fontVariantNumeric: "tabular-nums" }}>
                    {ccy} {fmt(dl.cumulative)}</span>
                  <span style={{ color: "#6b5a1e" }}>
                    {dl.kind === "WITHHELD" ? "withheld"
                      : dl.before_gst ? "before GST" : "after GST"}
                    {" · "}from {dl.from_ref}</span>
                  <button style={{ ...ghostButton, padding: "1px 9px",
                                   fontSize: 11.5 }}
                    title={"Adds it to this claim's list at the same total. "
                      + "Raise the total to deduct more, lower it to give "
                      + "some back, or set 0 to close it."}
                    onClick={() => setDeds([...deds, {
                      label: dl.label, cumulative_amount: dl.cumulative,
                      before_gst: !!dl.before_gst,
                      kind: dl.kind || "BACK_CHARGE" }])}>
                    Continue it on this claim</button>
                </div>))}
            </div>)}
        </div>
      )}

      {/* notes and questions on this claim (owner 2026-10-07) */}
      {claimId && <Discussion threadKey={`claim:${claimId}`} />}
    </div>
  );
}

function W({ label, v, ccy, strong, big, neg, from }) {
  return (
    <tr style={{ borderTop: (strong || big) ? "1px solid var(--line,#dce3ea)"
                 : "none" }}>
      <td style={{ padding: "3px 6px", fontWeight: (strong || big) ? 700 : 400,
                   fontSize: big ? 14 : 13 }}>{label}
        {from && (
          <span title={`Raised on ${from} and not restated on this claim — `
                       + "it stays deducted"}
                style={{ marginLeft: 6, fontSize: 10.5, color: "#8a6d00",
                         background: "#fff4e0", padding: "0 6px",
                         borderRadius: 8, whiteSpace: "nowrap" }}>
            from {from}</span>)}
      </td>
      <td style={{ padding: "3px 6px", textAlign: "right",
                   fontWeight: (strong || big) ? 700 : 400,
                   fontSize: big ? 15 : 13,
                   color: neg ? "#b0402f" : (big ? "var(--navy)" : "inherit") }}>
        {ccy} {signed(v)}</td>
    </tr>
  );
}


/* Which manual invoices bill a certified claim (owner 2026-10-24). An
 * advance often goes to the client as more than one invoice — SFR CASUAL's
 * 40% went as 20% at the LOA and the balance later — so the claim keeps its
 * certificate and the invoices carry the money. Their total must match the
 * claim's. */
function BillingInvoices({ claimId, onClose, onSaved }) {
  const [d, setD] = useState(null);
  const [pick, setPick] = useState({});
  const [drop, setDrop] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  useEffect(() => {
    api(`/claims/${claimId}/billing`).then((r) => {
      setD(r);
      const p = {};
      r.invoices.forEach((i) => { if (i.linked) p[i.id] = true; });
      setPick(p);
    }).catch((e) => setError(e.message));
  }, [claimId]);
  if (!d) return <div style={{ ...card, marginTop: 10 }}>{error || "Loading…"}</div>;

  const money = (v) => Number(v || 0).toLocaleString(undefined,
    { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const chosen = d.invoices.filter((i) => pick[i.id]);
  const total = chosen.reduce((s, i) => s + Number(i.amount), 0);
  const diff = total - Number(d.claim_total);
  const matches = chosen.length > 0 && Math.abs(diff) <= 0.05;
  const wasLinked = d.invoices.some((i) => i.linked);

  async function save(ids) {
    setBusy(true); setError(null);
    try {
      await api(`/claims/${claimId}/billing`, { method: "POST",
        body: { invoice_ids: ids, drop_claim_invoice: drop } });
      onSaved();
    } catch (e) { setError(e.message); setBusy(false); }
  }

  return (
    <div style={{ ...card, marginTop: 10, background: "var(--paper, #fafbfc)" }}>
      <div style={{ fontWeight: 600, color: "var(--navy)", marginBottom: 4 }}>
        Manual invoices that bill {d.claim_ref}</div>
      <p style={{ fontSize: 12, color: "var(--muted)", margin: "0 0 8px" }}>
        Tick the invoices the client was actually sent for this claim. The
        claim keeps its certificate; receivables counts these invoices
        instead of the claim, and the claim turns Paid when they are.</p>
      {d.invoices.length === 0 ? (
        <p style={{ fontSize: 13 }}>No manual invoices on this project are
          free to link (void ones, ones a claim took over, and ones billing
          another claim are left out).</p>
      ) : (
        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
          <thead><tr>
            <th style={th} /><th style={th}>Invoice</th><th style={th}>Date</th>
            <th style={th}>Description</th>
            <th style={{ ...th, textAlign: "right" }}>Amount</th>
            <th style={{ ...th, textAlign: "right" }}>Received</th>
          </tr></thead>
          <tbody>
            {d.invoices.map((i) => (
              <tr key={i.id}>
                <td style={td}><input type="checkbox" checked={!!pick[i.id]}
                  onChange={(e) => setPick({ ...pick, [i.id]: e.target.checked })} /></td>
                <td style={{ ...td, fontWeight: 600 }}>{i.invoice_no}</td>
                <td style={td}>{i.invoice_date}</td>
                <td style={td}>{i.description}
                  <div style={{ color: "var(--muted)", fontSize: 11 }}>
                    {i.client}</div></td>
                <td style={{ ...td, textAlign: "right" }}>{i.currency} {money(i.amount)}</td>
                <td style={{ ...td, textAlign: "right" }}>{money(i.received)}</td>
              </tr>))}
          </tbody>
        </table>)}
      <div style={{ fontSize: 13, margin: "8px 0", fontVariantNumeric: "tabular-nums" }}>
        Ticked {money(total)} · claim {money(d.claim_total)}{" "}
        {chosen.length > 0 && (matches
          ? <span style={{ color: "#1a7f37", fontWeight: 600 }}>✓ matches</span>
          : <span style={{ color: "#c0392b", fontWeight: 600 }}>
              {diff > 0 ? `${money(diff)} over` : `${money(-diff)} short`} —
              they must match</span>)}
      </div>
      {d.claim_invoice_no && (
        <label style={{ fontSize: 12.5, display: "flex", gap: 6, marginBottom: 8 }}>
          <input type="checkbox" checked={drop}
                 onChange={(e) => setDrop(e.target.checked)} />
          Withdraw the claim&apos;s own invoice {d.claim_invoice_no} — the
          client never received it (kept in the audit, never reused)</label>)}
      {error && <p style={{ color: "#c0392b", fontSize: 13 }}>{error}</p>}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <button style={buttonStyle} disabled={busy || !matches}
                onClick={() => save(chosen.map((i) => i.id))}>Save</button>
        {wasLinked && (
          <button style={ghostButton} disabled={busy}
                  onClick={() => {
                    if (window.confirm(`Unlink every invoice from ${d.claim_ref}? `
                      + "They stand on their own again and the claim bills itself"
                      + (d.claim_invoice_no ? "." : " with a new invoice number.")))
                      save([]);
                  }}>Unlink all</button>)}
        <button style={ghostButton} onClick={onClose}>Cancel</button>
      </div>
    </div>
  );
}
