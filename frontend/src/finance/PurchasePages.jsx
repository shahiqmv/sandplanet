// Purchases made through Planet, as the books see them (accounts 2026-11-29):
//
//  · Purchase invoices — each purchase Planet has authorised, and the
//    supplier's tax invoice entered against it when the paper arrives. The
//    invoice's own number, date and figures are what the books and MIRA's
//    input tax statement take.
//  · Supplier ledger — each supplier's account: invoiced, paid, and what is
//    left — owed, or paid ahead of the invoice — in rufiyaa, and in dollars
//    where the entries are in dollars.
import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { api, apiDownload, apiUpload } from "../api.js";
import { Btn, Chip, Pager, card, inputStyle } from "../ui.jsx";
import { amt, fmtDate, money, today } from "./shared.jsx";

const TABS = [["awaiting", "Awaiting the invoice"], ["part", "Part invoiced"],
              ["invoiced", "Invoiced"], ["", "All"]];
const TONE = { awaiting: "warn", part: "info", invoiced: "ok" };
const WORD = { awaiting: "No invoice yet", part: "Part invoiced", invoiced: "Invoiced" };
const num = (v) => Number(v || 0);
const cur = (r) => (r.currency === "MVR" ? "" : `${r.currency} `);

function InvoiceForm({ row, onDone }) {
  const left = Math.max(0, num(row.net) - num(row.invoiced_net));
  const leftGst = Math.max(0, num(row.gst) - num(row.invoiced_gst));
  const [f, setF] = useState({
    invoice_no: "", invoice_date: today(), net: left ? left.toFixed(2) : "",
    gst: leftGst ? leftGst.toFixed(2) : "0.00", held: leftGst > 0, more: false, note: "" });
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  const total = num(f.net) + num(f.gst);
  // against what the order still had to be invoiced
  const diff = total - (left + leftGst);
  async function save() {
    setBusy(true); setError(null);
    try {
      const fd = new FormData();
      fd.append("line", row.line);
      fd.append("invoice_no", f.invoice_no);
      fd.append("invoice_date", f.invoice_date);
      fd.append("net", f.net);
      fd.append("gst", f.gst || "0");
      fd.append("tax_invoice_held", f.held && num(f.gst) > 0 ? "true" : "false");
      fd.append("more_to_come", f.more ? "true" : "false");
      fd.append("note", f.note);
      if (file) fd.append("attachment", file);
      const r = await apiUpload("/ledger/purchase-invoices", fd);
      onDone(r?.note || "");
    } catch (e) { setError(e.message); setBusy(false); }
  }
  const lab = { display: "flex", flexDirection: "column", gap: 3, fontSize: 12, color: "var(--muted)" };
  return (
    <div style={{ borderTop: "1px solid var(--line, #eee7d9)", marginTop: 10, paddingTop: 10 }}>
      <b style={{ fontSize: 13 }}>Enter the supplier's tax invoice</b>
      <div style={{ display: "flex", flexWrap: "wrap", gap: "10px 14px", alignItems: "flex-end", marginTop: 8 }}>
        <label style={lab}>Invoice number
          <input style={{ ...inputStyle, width: 170 }} value={f.invoice_no} onChange={set("invoice_no")} maxLength={60} autoFocus /></label>
        <label style={lab}>Invoice date
          <input type="date" style={{ ...inputStyle, width: 150 }} value={f.invoice_date} max={today()} onChange={set("invoice_date")} /></label>
        <label style={lab}>Amount before GST{row.currency !== "MVR" ? ` (${row.currency})` : ""}
          <input type="number" step="0.01" min="0" style={{ ...inputStyle, width: 140, textAlign: "right" }} value={f.net} onChange={set("net")} /></label>
        <label style={lab}>GST
          <input type="number" step="0.01" min="0" style={{ ...inputStyle, width: 120, textAlign: "right" }} value={f.gst} onChange={set("gst")} /></label>
        <div style={lab}>Invoice total
          <div className="f-num" style={{ padding: "7px 0", fontWeight: 700, color: "var(--ink)", minWidth: 110 }}>{cur(row)}{money(total)}</div></div>
        <label style={lab}>Scan of the invoice
          <input type="file" accept=".pdf,image/*" onChange={(e) => setFile(e.target.files[0] || null)} style={{ fontSize: 12, maxWidth: 220 }} /></label>
      </div>
      <div style={{ display: "flex", flexWrap: "wrap", gap: "6px 22px", marginTop: 10, fontSize: 13 }}>
        <label title="MIRA allows input tax only against a valid tax invoice. Untick where the supplier gave a bill that is not one: its GST is then part of the cost.">
          <input type="checkbox" checked={f.held && num(f.gst) > 0} disabled={!(num(f.gst) > 0)} onChange={set("held")} /> A valid tax invoice is held — claim the GST as input tax</label>
        <label title="Tick when this invoice covers only part of the order and the supplier will bill the rest later.">
          <input type="checkbox" checked={f.more} onChange={set("more")} /> More invoices to come on this purchase</label>
      </div>
      <div style={{ marginTop: 8 }}>
        <input placeholder="Note — why it differs from the order, a discount given…" style={{ ...inputStyle, width: "min(620px, 100%)" }}
               value={f.note} onChange={set("note")} maxLength={300} /></div>
      {!f.more && Math.abs(diff) >= 0.005 && num(f.net) > 0 && (
        <p style={{ fontSize: 12.5, margin: "8px 0 0", color: "var(--muted)" }}>
          {diff < 0 ? "Less" : "More"} than the order by <b style={{ color: "var(--ink)" }}>{cur(row)}{money(Math.abs(diff))}</b> — the
          books take the invoice's figure; the difference stays on record here.</p>)}
      {error && <p className="f-bad" style={{ fontSize: 13 }}>{error}</p>}
      <div style={{ marginTop: 10 }}>
        <Btn disabled={busy || !f.invoice_no.trim() || !f.invoice_date || !(num(f.net) > 0)} onClick={save}>{busy ? "Saving…" : "Save the invoice"}</Btn>
      </div>
    </div>
  );
}

function TaxDetails({ row, onSaved }) {
  const [tin, setTin] = useState(row.tin || "");
  const [reg, setReg] = useState(row.reg_no || "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  async function save() {
    setBusy(true); setError(null);
    try { await api(`/ledger/suppliers/${row.supplier}/tax-details`, { method: "POST", body: { tin, reg_no: reg } }); onSaved(); }
    catch (e) { setError(e.message); setBusy(false); }
  }
  const small = { ...inputStyle, padding: "3px 8px", fontSize: 12.5 };
  return (
    <span style={{ display: "inline-flex", gap: 6, alignItems: "center", flexWrap: "wrap" }} data-not-entry>
      <input placeholder="Supplier's GST TIN" style={{ ...small, width: 160 }} value={tin}
             onChange={(e) => setTin(e.target.value)} maxLength={40} />
      <input placeholder="Business reg. no." style={{ ...small, width: 150 }} value={reg}
             onChange={(e) => setReg(e.target.value)} maxLength={40} />
      <button className="f-link" disabled={busy || (tin.trim() === (row.tin || "") && reg.trim() === (row.reg_no || ""))} onClick={save}>{busy ? "Saving…" : "Save on the supplier"}</button>
      {error && <span className="f-bad" style={{ fontSize: 12 }}>{error}</span>}
    </span>
  );
}

export function PurchaseInvoicesPage({ go, canEdit, openDoc }) {
  const [tab, setTab] = useState("awaiting");
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [d, setD] = useState(null);
  const [open, setOpen] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [note, setNote] = useState("");
  const asked = useRef(0);
  useEffect(() => { const t = setTimeout(() => { setQuery(q.trim()); setOffset(0); }, 300); return () => clearTimeout(t); }, [q]);
  const load = useCallback(() => {
    const n = ++asked.current;
    setBusy(true);
    api(`/ledger/purchase-invoices?state=${tab}&q=${encodeURIComponent(query)}&limit=50&offset=${offset}`)
      .then((x) => { if (n === asked.current) { setD(x); setError(null); } })
      .catch((e) => { if (n === asked.current) setError(e.message); })
      .finally(() => { if (n === asked.current) setBusy(false); });
  }, [tab, query, offset]);
  useEffect(load, [load]);
  async function voidInvoice(inv) {
    const reason = window.prompt(`Void invoice ${inv.invoice_no}? Its entry is reversed and the purchase waits for an invoice again.\n\nWhy is it being voided?`);
    if (!reason || !reason.trim()) return;
    try {
      const r = await api(`/ledger/purchase-invoices/${inv.id}/void`, { method: "POST", body: { reason } });
      setNote(r.note || ""); load();
    } catch (e) { setError(e.message); }
  }
  const counts = d?.counts || {};
  const all = (counts.awaiting || 0) + (counts.part || 0) + (counts.invoiced || 0);
  return (
    <div className="t-page">
      <div className="f-bar">
        <h1 className="t-h1" style={{ margin: 0 }}>Purchase invoices</h1>
        <span className="spacer" />
        <input type="search" placeholder="Search supplier, PR, PO or invoice number" style={{ ...inputStyle, width: 320 }}
               value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <p style={{ fontSize: 13.5, color: "var(--muted)", marginTop: -4, maxWidth: 940 }}>
        Every purchase made through Planet, from the day it was authorised. When the supplier's tax invoice arrives, enter it
        against its purchase: the books take the cost and the input tax from the invoice — its date, its number, its
        figures — and the invoice goes on the GST input tax statement. What was paid before the invoice came shows on the
        supplier's ledger as an advance until then.</p>
      <div className="f-bar" data-not-entry>
        {TABS.map(([k, label]) => (
          <button key={k || "all"} className={"f-sub-item" + (tab === k ? " is-active" : "")}
                  onClick={() => { setTab(k); setOffset(0); setOpen(null); }}>
            {label}{d ? ` · ${k ? counts[k] || 0 : all}` : ""}</button>))}
      </div>
      {note && <p className="t-note t-note-amber" style={{ maxWidth: 900 }}>{note}</p>}
      {error && <p className="f-bad">{error}</p>}
      {!d ? <div style={card}>{error ? "" : "Loading…"}</div> : d.rows.length === 0 ? (
        <div style={card}>{query ? "Nothing matches that search." : tab === "awaiting" ? "No purchase is waiting for its invoice." : "Nothing here yet."}</div>
      ) : (
        <>
          <Pager offset={d.offset} total={d.total} count={d.rows.length} busy={busy} onPage={setOffset} />
          <div style={{ ...card, padding: 0, overflowX: "auto" }}>
            <table className="f-table">
              <thead><tr><th>Authorised</th><th>Supplier</th><th>Purchase</th>
                <th style={{ textAlign: "right" }}>Order before GST</th><th style={{ textAlign: "right" }}>GST</th>
                <th style={{ textAlign: "right" }}>Order total</th><th style={{ textAlign: "right" }}>Paid</th>
                <th style={{ textAlign: "right" }}>Invoiced</th><th /></tr></thead>
              <tbody>{d.rows.map((r) => {
                const live = r.invoices.filter((i) => !i.is_void);
                return (
                  <Fragment key={r.line}>
                    <tr className="f-click" onClick={() => setOpen(open === r.line ? null : r.line)}>
                      <td style={{ whiteSpace: "nowrap" }}>{open === r.line ? "▾ " : "▸ "}{fmtDate(r.authorised_on)}</td>
                      <td><b>{r.vendor || "—"}</b>
                        <div style={{ fontSize: 11.5, color: "var(--muted)" }}>{r.tin ? `TIN ${r.tin}` : r.supplier ? "No TIN on file" : "Not in the supplier list"}{r.reg_no ? ` · Reg. ${r.reg_no}` : ""}</div></td>
                      <td style={{ whiteSpace: "nowrap" }}>{r.pr}{r.po_ref ? ` · ${r.po_ref}` : ""}
                        <div style={{ fontSize: 11.5, color: "var(--muted)" }}>{r.site}</div></td>
                      <td className="f-num">{cur(r)}{money(r.net)}</td><td className="f-num">{amt(r.gst)}</td>
                      <td className="f-num">{cur(r)}{money(r.total)}</td><td className="f-num">{amt(r.paid)}</td>
                      <td className="f-num">{amt(r.invoiced_total)}
                        {r.difference != null && Math.abs(num(r.difference)) >= 0.005 && (
                          <div style={{ fontSize: 11.5, color: "var(--muted)" }}>{num(r.difference) > 0 ? "+" : "−"}{money(Math.abs(num(r.difference)))} on the order</div>)}</td>
                      <td><Chip tone={TONE[r.state]}>{WORD[r.state]}</Chip></td>
                    </tr>
                    {open === r.line && (
                      <tr><td colSpan={9} style={{ background: "#fbfaf6", padding: "12px 16px" }} onClick={(e) => e.stopPropagation()}>
                        <div style={{ display: "flex", flexWrap: "wrap", gap: "6px 18px", fontSize: 13, alignItems: "center" }}>
                          <button className="f-link" onClick={() => openDoc(r.pr)}>Open {r.pr}</button>
                          {r.po_ref && <button className="f-link" onClick={() => openDoc(r.po_ref)}>Open {r.po_ref}</button>}
                          <button className="f-link" onClick={() => go("supplier-ledger", encodeURIComponent(r.vendor))}>Supplier ledger</button>
                          {canEdit && r.supplier && !(r.tin && r.reg_no) && <TaxDetails row={r} onSaved={load} />}
                        </div>
                        {r.invoices.length > 0 && (
                          <table style={{ fontSize: 13, borderCollapse: "collapse", marginTop: 10 }}>
                            <thead><tr style={{ color: "var(--muted)", fontSize: 11.5, textAlign: "left" }}>
                              <th style={{ padding: "2px 14px 2px 0" }}>Invoice</th><th style={{ padding: "2px 14px 2px 0" }}>Date</th>
                              <th style={{ padding: "2px 14px", textAlign: "right" }}>Before GST</th><th style={{ padding: "2px 14px", textAlign: "right" }}>GST</th>
                              <th style={{ padding: "2px 14px", textAlign: "right" }}>Total</th><th style={{ padding: "2px 14px 2px 0" }}>In the books</th><th /></tr></thead>
                            <tbody>{r.invoices.map((i) => (
                              <tr key={i.id} style={i.is_void ? { color: "var(--muted)", textDecoration: "line-through" } : null}>
                                <td style={{ padding: "3px 14px 3px 0", fontWeight: 600 }}>{i.invoice_no}</td>
                                <td style={{ padding: "3px 14px 3px 0", whiteSpace: "nowrap" }}>{fmtDate(i.invoice_date)}</td>
                                <td className="f-num" style={{ padding: "3px 14px" }}>{money(i.net)}</td>
                                <td className="f-num" style={{ padding: "3px 14px" }}>{amt(i.gst)}{num(i.gst) > 0 && !i.tax_invoice_held ? " (in cost)" : ""}</td>
                                <td className="f-num" style={{ padding: "3px 14px" }}>{money(i.total)}</td>
                                <td style={{ padding: "3px 14px 3px 0", textDecoration: "none" }}>
                                  {i.is_void ? `Voided — ${i.void_reason}` : i.entry
                                    ? <button className="f-link" onClick={() => go("journals", String(i.entry))}>{i.entry_ref}</button>
                                    : <span style={{ color: "var(--muted)" }}>not yet</span>}
                                  {!i.is_void && !i.final && <span style={{ color: "var(--muted)" }}> · more to come</span>}
                                  {i.note && !i.is_void && <span style={{ color: "var(--muted)" }}> · {i.note}</span>}</td>
                                <td style={{ padding: "3px 0", whiteSpace: "nowrap", textDecoration: "none" }}>
                                  {i.attachment && <a href={i.attachment} target="_blank" rel="noreferrer" style={{ fontSize: 12.5 }}>Scan</a>}
                                  {canEdit && !i.is_void && <>{i.attachment ? " · " : ""}<button className="f-link" style={{ fontSize: 12.5 }} onClick={() => voidInvoice(i)}>Void</button></>}</td>
                              </tr>))}</tbody>
                          </table>)}
                        {canEdit && r.state !== "invoiced" && (
                          <InvoiceForm key={`${r.line}-${live.length}`} row={r} onDone={(n) => { setNote(n); load(); }} />)}
                        {r.state === "invoiced" && canEdit && (
                          <p style={{ fontSize: 12.5, color: "var(--muted)", margin: "10px 0 0" }}>
                            This purchase is invoiced in full. To change it, void the invoice and enter it again.</p>)}
                      </td></tr>)}
                  </Fragment>);
              })}</tbody>
            </table>
          </div>
          <Pager offset={d.offset} total={d.total} count={d.rows.length} busy={busy} onPage={setOffset} />
        </>
      )}
    </div>
  );
}

// ---- supplier ledger ---------------------------------------------------------

function Statement({ party, go, settings }) {
  const start = settings?.books_start_date;
  const [from, setFrom] = useState(start || `${new Date().getFullYear()}-01-01`);
  const [to, setTo] = useState(today());
  const [st, setSt] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => { if (start) setFrom(start); }, [start]);
  const url = `/ledger/suppliers/statement?party=${encodeURIComponent(party)}&from=${from}&to=${to}`;
  useEffect(() => {
    if (!from || !to) return;
    setSt(null); setError(null);
    api(url).then(setSt).catch((e) => setError(e.message));
  }, [url, from, to]);
  const usd = st?.has_usd;
  const span = 3;
  const side = (v) => (num(v) < 0 ? `${money(-num(v))} adv.` : money(v));
  return (
    <div className="t-page">
      <div className="f-bar">
        <button className="f-link" onClick={() => go("supplier-ledger")}>← All suppliers</button>
        <h1 className="t-h1" style={{ margin: 0 }}>{st?.party || party}</h1>
        <span className="spacer" />
        <Btn variant="secondary" onClick={() => apiDownload(`${url}&export=xlsx`).catch((e) => setError(e.message))}>⬇ Excel</Btn>
      </div>
      <div className="f-bar" data-not-entry>
        <input type="date" style={{ ...inputStyle, width: 150 }} value={from} onChange={(e) => setFrom(e.target.value)} aria-label="From" />
        <span style={{ color: "var(--muted)" }}>to</span>
        <input type="date" style={{ ...inputStyle, width: 150 }} value={to} onChange={(e) => setTo(e.target.value)} aria-label="To" />
        {st?.supplier && <span style={{ fontSize: 13, color: "var(--muted)" }}>
          {st.supplier.tin ? `TIN ${st.supplier.tin}` : "No TIN on file"}{st.supplier.reg_no ? ` · Reg. ${st.supplier.reg_no}` : ""}
          {st.supplier.credit_days != null ? ` · ${st.supplier.credit_days} days credit` : ""}</span>}
      </div>
      {error && <p className="f-bad">{error}</p>}
      {!st ? <div style={card}>{error ? "" : "Loading…"}</div> : (
        <>
          <div style={{ display: "flex", gap: 14, flexWrap: "wrap", marginBottom: 12 }}>
            <div style={{ ...card, minWidth: 220 }}>
              <div style={{ fontSize: 12, color: "var(--muted)" }}>{num(st.closing) < 0 ? "Paid in advance of the invoice" : "Owed to the supplier"} at {fmtDate(st.date_to)}</div>
              <div className="f-num" style={{ fontSize: 20, fontWeight: 800, textAlign: "left" }}>MVR {money(Math.abs(num(st.closing)))}</div>
              {usd && <div className="f-num" style={{ textAlign: "left", color: "var(--muted)" }}>of which USD {money(Math.abs(num(st.usd_closing)))}{num(st.usd_closing) < 0 ? " in advance" : ""}</div>}
            </div>
          </div>
          <div style={{ ...card, padding: 0, overflowX: "auto" }}>
            <table className="f-table">
              <thead>
                {usd && <tr><th colSpan={span} /><th colSpan={3} style={{ textAlign: "center" }}>US dollars</th><th colSpan={3} style={{ textAlign: "center" }}>Rufiyaa</th></tr>}
                <tr><th>Date</th><th>Entry</th><th>Particulars</th>
                  {usd && <><th style={{ textAlign: "right" }}>Payments</th><th style={{ textAlign: "right" }}>Purchases</th><th style={{ textAlign: "right" }}>Balance</th></>}
                  <th style={{ textAlign: "right" }}>Payments</th><th style={{ textAlign: "right" }}>Purchases</th><th style={{ textAlign: "right" }}>Balance</th></tr>
              </thead>
              <tbody>
                <tr className="f-group"><td colSpan={span}>Brought forward at {fmtDate(st.date_from)}</td>
                  {usd && <><td /><td /><td className="f-num">{side(st.usd_opening)}</td></>}
                  <td /><td /><td className="f-num">{side(st.opening)}</td></tr>
                {st.rows.map((r, i) => (
                  <tr key={i} className="f-click" onClick={() => go("journals", String(r.entry))}>
                    <td style={{ whiteSpace: "nowrap" }}>{fmtDate(r.date)}</td>
                    <td style={{ fontFamily: "var(--font-mono)", whiteSpace: "nowrap" }}>{r.ref}</td>
                    <td>{r.memo}{r.kind === "REVERSAL" && <span style={{ color: "var(--muted)" }}> (reversal)</span>}
                      <div style={{ fontSize: 11.5, color: "var(--muted)" }}>{r.account}</div></td>
                    {usd && <><td className="f-num">{amt(r.usd_debit)}</td><td className="f-num">{amt(r.usd_credit)}</td><td className="f-num">{side(r.usd_balance)}</td></>}
                    <td className="f-num">{amt(r.debit)}</td><td className="f-num">{amt(r.credit)}</td><td className="f-num">{side(r.balance)}</td>
                  </tr>))}
                {st.rows.length === 0 && <tr><td colSpan={usd ? 9 : 6} style={{ color: "var(--muted)" }}>No entries in this period.</td></tr>}
                <tr className="f-total"><td colSpan={span}>Carried forward at {fmtDate(st.date_to)}</td>
                  {usd && <><td className="f-num">{money(st.usd_debit)}</td><td className="f-num">{money(st.usd_credit)}</td><td className="f-num">{side(st.usd_closing)}</td></>}
                  <td className="f-num">{money(st.debit)}</td><td className="f-num">{money(st.credit)}</td><td className="f-num">{side(st.closing)}</td></tr>
              </tbody>
            </table>
          </div>
          <p style={{ fontSize: 12, color: "var(--muted)", marginTop: 8 }}>
            The balance is what is owed to the supplier; “adv.” marks a balance paid ahead of the invoice. An entry corrected on
            its own date is left out with its reversal — both stay in the journal. Click a line to open its entry.</p>
        </>
      )}
    </div>
  );
}

export function SupplierLedgerPage({ sub, go, settings }) {
  const [asOf, setAsOf] = useState(today());
  const [q, setQ] = useState("");
  const [show, setShow] = useState("open");
  const [d, setD] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    if (sub || !asOf) return;
    setError(null);
    api(`/ledger/suppliers?as_of=${asOf}`).then(setD).catch((e) => setError(e.message));
  }, [asOf, sub]);
  if (sub) {
    let party = sub;
    try { party = decodeURIComponent(sub); } catch { /* as typed */ }
    return <Statement party={party} go={go} settings={settings} key={party} />;
  }
  const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const rows = (d?.rows || []).filter((r) => (show === "all" || r.state === show || (show === "open" && r.state !== "settled"))
    && words.every((w) => `${r.party} ${r.tin} ${r.reg_no}`.toLowerCase().includes(w)));
  const t = d?.totals;
  const anyUsd = (d?.rows || []).some((r) => r.has_usd);
  const tile = (label, v, sub2) => (
    <div style={{ ...card, minWidth: 210 }}>
      <div style={{ fontSize: 12, color: "var(--muted)" }}>{label}</div>
      <div className="f-num" style={{ fontSize: 20, fontWeight: 800, textAlign: "left" }}>MVR {money(v)}</div>
      {sub2 && <div style={{ fontSize: 12, color: "var(--muted)" }}>{sub2}</div>}
    </div>);
  return (
    <div className="t-page">
      <div className="f-bar">
        <h1 className="t-h1" style={{ margin: 0 }}>Supplier ledger</h1>
        <span className="spacer" />
        <Btn variant="secondary" onClick={() => apiDownload(`/ledger/suppliers?as_of=${asOf}&export=xlsx`).catch((e) => setError(e.message))}>⬇ Excel</Btn>
      </div>
      <div className="f-bar" data-not-entry>
        <span style={{ fontSize: 13, color: "var(--muted)" }}>As at</span>
        <input type="date" style={{ ...inputStyle, width: 150 }} value={asOf} onChange={(e) => setAsOf(e.target.value)} aria-label="As at" />
        <input type="search" placeholder="Search supplier or TIN" style={{ ...inputStyle, width: 260 }} value={q} onChange={(e) => setQ(e.target.value)} />
        {[["open", "With a balance"], ["owed", "Outstanding"], ["advance", "Advances"], ["all", "All"]].map(([k, label]) => (
          <button key={k} className={"f-sub-item" + (show === k ? " is-active" : "")} onClick={() => setShow(k)}>{label}</button>))}
      </div>
      {error && <p className="f-bad">{error}</p>}
      {!d ? <div style={card}>{error ? "" : "Loading…"}</div> : (
        <>
          <div style={{ display: "flex", gap: 14, flexWrap: "wrap", marginBottom: 12 }}>
            {tile("Outstanding to suppliers", t.owed, anyUsd && num(t.usd_owed) ? `of which USD ${money(t.usd_owed)}` : null)}
            {tile("Paid in advance of the invoice", t.advance, anyUsd && num(t.usd_advance) ? `of which USD ${money(t.usd_advance)}` : null)}
            {tile("Net payable in the books", t.net, d.accounts.map((a) => a.code).join(" + "))}
          </div>
          <div style={{ ...card, padding: 0, overflowX: "auto" }}>
            <table className="f-table">
              <thead><tr><th>Supplier</th><th>TIN</th>
                <th style={{ textAlign: "right" }}>Purchases</th><th style={{ textAlign: "right" }}>Payments</th>
                <th style={{ textAlign: "right" }}>Outstanding</th><th style={{ textAlign: "right" }}>Advance</th>
                {anyUsd && <><th style={{ textAlign: "right" }}>Outstanding USD</th><th style={{ textAlign: "right" }}>Advance USD</th></>}</tr></thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.party} className="f-click" onClick={() => go("supplier-ledger", encodeURIComponent(r.party))}>
                    <td style={{ fontWeight: 600 }}>{r.party}{!r.supplier && r.key && <span style={{ fontWeight: 400, fontSize: 11.5, color: "var(--muted)" }}> · not in the supplier list</span>}</td>
                    <td style={{ whiteSpace: "nowrap" }}>{r.tin || <span style={{ color: "var(--muted)" }}>—</span>}</td>
                    <td className="f-num">{amt(r.credit)}</td><td className="f-num">{amt(r.debit)}</td>
                    <td className="f-num">{num(r.balance) > 0 ? money(r.balance) : ""}</td>
                    <td className="f-num">{num(r.balance) < 0 ? money(-num(r.balance)) : ""}</td>
                    {anyUsd && <><td className="f-num">{r.has_usd && num(r.usd_balance) > 0 ? money(r.usd_balance) : ""}</td>
                      <td className="f-num">{r.has_usd && num(r.usd_balance) < 0 ? money(-num(r.usd_balance)) : ""}</td></>}
                  </tr>))}
                {rows.length === 0 && <tr><td colSpan={anyUsd ? 8 : 6} style={{ color: "var(--muted)" }}>No supplier here.</td></tr>}
                <tr className="f-total"><td colSpan={2}>All suppliers (MVR)</td>
                  <td className="f-num">{money(t.credit)}</td><td className="f-num">{money(t.debit)}</td>
                  <td className="f-num">{money(t.owed)}</td><td className="f-num">{money(t.advance)}</td>
                  {anyUsd && <><td className="f-num">{amt(t.usd_owed)}</td><td className="f-num">{amt(t.usd_advance)}</td></>}</tr>
              </tbody>
            </table>
          </div>
          <p style={{ fontSize: 12, color: "var(--muted)", marginTop: 8 }}>
            From the entries on {d.accounts.map((a) => `${a.code} ${a.name}`).join(", ")}, by supplier. A dollar amount is shown
            beside the rufiyaa it stands at in the books. Click a supplier for its ledger.</p>
        </>
      )}
    </div>
  );
}
