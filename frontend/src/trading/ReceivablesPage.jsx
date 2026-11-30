// Receivables — what trading customers owe, by age; Finance records the
// money that comes in (one receipt, many invoices, oldest first) and any
// customer's statement of account prints from here.
import { Fragment, useEffect, useState } from "react";
import { api, apiUpload } from "../api.js";
import { Btn, Chip, card, inputStyle, td, th } from "../ui.jsx";
import { fmtDate, fmtMoney } from "./shared.jsx";

const METHODS = [["TT", "Telegraphic transfer"], ["CHEQUE", "Cheque"], ["CASH", "Cash"],
                 ["CARD", "Card"], ["OTHER", "Other"]];

function ReceiptForm({ customers, onSaved, onCancel, preset }) {
  const [d, setD] = useState({ customer: preset || "", receipt_date: new Date().toISOString().slice(0, 10),
                               method: "TT", reference: "", bank_account: "", note: "", amount: "" });
  const [info, setInfo] = useState(null);
  const [alloc, setAlloc] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const set = (k) => (e) => setD({ ...d, [k]: e.target.value });

  useEffect(() => {
    if (!d.customer) { setInfo(null); return; }
    api(`/trading/receipts/allocate?customer=${d.customer}&amount=${d.amount || 0}`)
      .then((x) => { setInfo(x); setAlloc(x.allocations); })
      .catch((e) => setError(e.message));
  }, [d.customer, d.amount]);

  const allocated = alloc.reduce((a, x) => a + (Number(x.amount) || 0), 0);
  function setAdvance(orderId, v) {
    setAlloc((rows) => {
      const has = rows.find((r) => r.order_id === orderId);
      const o = info.won_orders.find((w) => w.id === orderId);
      const row = { order_id: orderId, invoice: `Advance — ${o.so_ref}`, amount: v };
      return has ? rows.map((r) => (r.order_id === orderId ? row : r)) : [...rows, row];
    });
  }
  function setAmount(invId, v) {
    setAlloc((rows) => {
      const has = rows.find((r) => r.invoice_id === invId);
      const inv = info.open_invoices.find((i) => i.id === invId);
      const row = { invoice_id: invId, invoice: inv.ref, amount: v, outstanding: inv.outstanding };
      return has ? rows.map((r) => (r.invoice_id === invId ? row : r)) : [...rows, row];
    });
  }

  async function save(e) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onSaved(await api("/trading/receipts", { method: "POST", body: {
        ...d, customer: Number(d.customer), bank_account: d.bank_account || null,
        allocations: alloc.filter((a) => Number(a.amount) > 0) } }));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={save} style={{ ...card, marginBottom: 16 }}>
      <h3 style={{ marginTop: 0 }}>Record a customer payment</h3>
      <div className="t-grid">
        <label className="t-field"><span>Customer</span>
          <select style={inputStyle} value={d.customer} onChange={set("customer")} required autoFocus>
            <option value="">— pick —</option>
            {customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select></label>
        <label className="t-field"><span>Amount received</span>
          <input style={inputStyle} type="number" step="0.01" min="0" value={d.amount} onChange={set("amount")} /></label>
        <label className="t-field"><span>Date</span>
          <input style={inputStyle} type="date" value={d.receipt_date} onChange={set("receipt_date")} required /></label>
        <label className="t-field"><span>How</span>
          <select style={inputStyle} value={d.method} onChange={set("method")}>
            {METHODS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select></label>
        <label className="t-field"><span>Reference (TT / cheque no.)</span>
          <input style={inputStyle} value={d.reference} onChange={set("reference")} /></label>
        <label className="t-field"><span>Into bank account</span>
          <select style={inputStyle} value={d.bank_account} onChange={set("bank_account")}>
            <option value="">—</option>
            {(info?.bank_accounts || []).map((b) => <option key={b.id} value={b.id}>{b.label} ({b.currency})</option>)}
          </select></label>
        <label className="t-field t-field-wide"><span>Note</span>
          <input style={inputStyle} value={d.note} onChange={set("note")} /></label>
      </div>
      {info && (
        <>
          <p className="t-sub">Allocated oldest-first from the amount above; adjust any line.</p>
          {info.open_invoices.length === 0 ? <p className="t-empty">This customer has no open invoices.</p> : (
            <table className="t-table">
              <thead><tr><th style={th}>Invoice</th><th style={th}>Order</th><th style={th}>Due</th>
                <th style={{ ...th, textAlign: "right" }}>Outstanding</th><th style={{ ...th, textAlign: "right" }}>Allocate</th></tr></thead>
              <tbody>
                {info.open_invoices.map((inv) => {
                  const row = alloc.find((a) => a.invoice_id === inv.id);
                  return (
                    <tr key={inv.id}>
                      <td style={td}><b>{inv.ref}</b></td>
                      <td style={td}>{inv.so_ref || inv.order}</td>
                      <td style={td}>{fmtDate(inv.due_date)}</td>
                      <td style={{ ...td, textAlign: "right" }}>{inv.currency} {fmtMoney(inv.outstanding)}</td>
                      <td style={{ ...td, textAlign: "right" }}>
                        <input type="number" step="0.01" min="0" value={row?.amount ?? ""}
                               onChange={(e) => setAmount(inv.id, e.target.value)}
                               style={{ ...inputStyle, width: 120, textAlign: "right", padding: "4px 6px" }} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
          {info.won_orders?.length > 0 && (
            <>
              <p className="t-sub" style={{ marginTop: 10 }}>Or an advance against a pro-forma (on account of the order, applied when its tax invoice issues):</p>
              <table className="t-table">
                <thead><tr><th style={th}>Sales order</th><th style={th}>Inquiry</th>
                  <th style={{ ...th, textAlign: "right" }}>Order value</th><th style={{ ...th, textAlign: "right" }}>Advance so far</th>
                  <th style={{ ...th, textAlign: "right" }}>Advance now</th></tr></thead>
                <tbody>
                  {info.won_orders.map((w) => {
                    const row = alloc.find((a) => a.order_id === w.id);
                    return (
                      <tr key={w.id}>
                        <td style={td}><b>{w.so_ref}</b></td>
                        <td style={td}>{w.ref} · {w.title}</td>
                        <td style={{ ...td, textAlign: "right" }}>{w.currency} {fmtMoney(w.order_total)}</td>
                        <td style={{ ...td, textAlign: "right" }}>{fmtMoney(w.advance_received)}</td>
                        <td style={{ ...td, textAlign: "right" }}>
                          <input type="number" step="0.01" min="0" value={row?.amount ?? ""}
                                 onChange={(e) => setAdvance(w.id, e.target.value)}
                                 style={{ ...inputStyle, width: 120, textAlign: "right", padding: "4px 6px" }} />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </>
          )}
          <div className="t-sub" style={{ marginTop: 6 }}>
            Allocated {fmtMoney(allocated)} of {fmtMoney(d.amount || 0)}
            {Number(d.amount) && Math.abs(allocated - Number(d.amount)) > 0.005 ? " — the difference stays unallocated; adjust the lines." : ""}
          </div>
        </>
      )}
      {error && <p className="t-note t-note-red">{error}</p>}
      <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
        <Btn type="submit" disabled={busy || !d.customer || allocated <= 0}>{busy ? "Saving…" : "Issue official receipt"}</Btn>
        <Btn type="button" variant="secondary" onClick={onCancel}>Cancel</Btn>
      </div>
    </form>
  );
}

// An invoice issued before Planet and still unpaid, entered so the customer's
// statement and the aging show the full picture and receipts can settle it.
function HistoricInvoiceForm({ customers, onSaved, onCancel }) {
  const [d, setD] = useState({ customer: "", ref: "", invoice_date: "", due_date: "", currency: "MVR",
                               subtotal: "", gst: "", received: "", description: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const set = (k) => (e) => setD({ ...d, [k]: e.target.value });
  const total = (Number(d.subtotal) || 0) + (Number(d.gst) || 0);
  async function save(e) {
    e.preventDefault(); setBusy(true); setError(null);
    try { onSaved(await api("/trading/invoices/historic", { method: "POST", body: { ...d, customer: Number(d.customer), due_date: d.due_date || null } })); }
    catch (err) { setError(err.message); } finally { setBusy(false); }
  }
  return (
    <form onSubmit={save} style={{ ...card, marginBottom: 16 }}>
      <h3 style={{ marginTop: 0 }}>Historic invoice — issued before Planet, still unpaid</h3>
      <p className="t-sub" style={{ marginTop: 0 }}>Enters the invoice for collection only: it shows on the customer's statement and the aging and a receipt settles it. No revenue is posted and no PDF is printed — the original invoice stands.</p>
      <div className="t-grid">
        <label className="t-field"><span>Customer</span>
          <select style={inputStyle} value={d.customer} onChange={set("customer")} required autoFocus>
            <option value="">— pick —</option>
            {customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select></label>
        <label className="t-field"><span>Invoice number (as issued)</span><input style={inputStyle} value={d.ref} onChange={set("ref")} required maxLength={20} /></label>
        <label className="t-field"><span>Invoice date</span><input style={inputStyle} type="date" value={d.invoice_date} onChange={set("invoice_date")} required /></label>
        <label className="t-field"><span>Due date (blank = credit days)</span><input style={inputStyle} type="date" value={d.due_date} onChange={set("due_date")} /></label>
        <label className="t-field"><span>Currency</span>
          <select style={inputStyle} value={d.currency} onChange={set("currency")}><option>MVR</option><option>USD</option></select></label>
        <label className="t-field"><span>Amount before GST</span><input style={inputStyle} type="number" step="0.01" min="0" value={d.subtotal} onChange={set("subtotal")} required /></label>
        <label className="t-field"><span>GST on it (0 if none)</span><input style={inputStyle} type="number" step="0.01" min="0" value={d.gst} onChange={set("gst")} /></label>
        <label className="t-field"><span>Already received before Planet</span><input style={inputStyle} type="number" step="0.01" min="0" value={d.received} onChange={set("received")} placeholder="0" /></label>
        <label className="t-field t-field-wide"><span>What it was for</span><input style={inputStyle} value={d.description} onChange={set("description")} maxLength={200} placeholder="e.g. Carpet tiles — Conrad, PI 2026/SO/612" /></label>
      </div>
      <div className="t-sub">Total {fmtMoney(total)} · outstanding {fmtMoney(total - (Number(d.received) || 0))}</div>
      {error && <p className="t-note t-note-red">{error}</p>}
      <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
        <Btn type="submit" disabled={busy || !d.customer || !d.ref || total <= 0}>{busy ? "Saving…" : "Enter invoice"}</Btn>
        <Btn type="button" variant="secondary" onClick={onCancel}>Cancel</Btn>
      </div>
    </form>
  );
}

// A sale delivered before Planet for which no tax invoice was ever issued:
// Planet issues it now — its own number, the lines as sold — and prints the
// delivery note with it (owner 2026-11-30).
const NEW_LINE = { description: "", spec: "", qty: "", uom: "Unit", unit_price: "" };
function PastSaleForm({ customers, gstRate, onSaved, onCancel }) {
  const [d, setD] = useState({ customer: "", delivery_date: "", currency: "USD", title: "", so_ref: "", po_number: "",
                               vessel: "", receiver: "", received: "" });
  const [lines, setLines] = useState([{ ...NEW_LINE }]);
  const [paid, setPaid] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const set = (k) => (e) => setD({ ...d, [k]: e.target.value });
  const setLine = (i, k) => (e) => setLines((ls) => ls.map((l, j) => (j === i ? { ...l, [k]: e.target.value } : l)));
  const cust = customers.find((c) => String(c.id) === String(d.customer));
  const pct = cust?.gst_exempt ? 0 : Number(gstRate) || 0;
  const subtotal = lines.reduce((s, l) => s + Math.round((Number(l.qty) || 0) * (Number(l.unit_price) || 0) * 100) / 100, 0);
  const gst = Math.round(subtotal * pct) / 100;
  const total = subtotal + gst;
  async function save(e) {
    e.preventDefault();
    if (!window.confirm(`Issue a tax invoice for ${d.currency} ${fmtMoney(total)} dated ${fmtDate(d.delivery_date)}? It takes the next invoice number and cannot be edited afterwards, only voided.`)) return;
    setBusy(true); setError(null);
    try {
      onSaved(await api("/trading/invoices/past-sale", { method: "POST", body: {
        ...d, customer: Number(d.customer), invoice_date: d.delivery_date,
        received: paid ? total.toFixed(2) : (d.received || "0"), lines } }));
    } catch (err) { setError(err.message); setBusy(false); }
  }
  return (
    <form onSubmit={save} style={{ ...card, marginBottom: 16 }}>
      <h3 style={{ marginTop: 0 }}>Invoice a past sale — delivered before Planet, never invoiced</h3>
      <p className="t-sub" style={{ marginTop: 0 }}>For an order run on the old system whose tax invoice was never issued. Planet issues the invoice now, with its next number
        and the date the goods were delivered, and prints a delivery note for the same goods. No stock moves. If the invoice <i>was</i> issued at the time, use “Historic invoice” instead and attach the original.</p>
      <div className="t-grid">
        <label className="t-field"><span>Customer</span>
          <select style={inputStyle} value={d.customer} onChange={set("customer")} required autoFocus>
            <option value="">— pick —</option>
            {customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select></label>
        <label className="t-field"><span>Delivered on (the invoice date)</span><input style={inputStyle} type="date" value={d.delivery_date} onChange={set("delivery_date")} required /></label>
        <label className="t-field"><span>Currency</span>
          <select style={inputStyle} value={d.currency} onChange={set("currency")}><option>USD</option><option>MVR</option></select></label>
        <label className="t-field"><span>Sales order / pro-forma no.</span><input style={inputStyle} value={d.so_ref} onChange={set("so_ref")} maxLength={40} placeholder="e.g. 2026/SO/118" /></label>
        <label className="t-field"><span>Customer's PO number</span><input style={inputStyle} value={d.po_number} onChange={set("po_number")} maxLength={60} /></label>
        <label className="t-field t-field-wide"><span>What the order was for (printed on the invoice)</span><input style={inputStyle} value={d.title} onChange={set("title")} maxLength={200} required /></label>
      </div>
      <table className="t-table" style={{ marginTop: 10 }}>
        <thead><tr><th style={th}>Description</th><th style={th}>Specification (optional)</th><th style={{ ...th, width: 90 }}>Qty</th>
          <th style={{ ...th, width: 80 }}>Unit</th><th style={{ ...th, width: 110 }}>Unit price</th><th style={{ ...th, width: 110, textAlign: "right" }}>Amount</th><th style={th} /></tr></thead>
        <tbody>{lines.map((l, i) => (
          <tr key={i}>
            <td style={td}><input style={inputStyle} value={l.description} onChange={setLine(i, "description")} maxLength={300} required /></td>
            <td style={td}><textarea style={{ ...inputStyle, minHeight: 34 }} rows={1} value={l.spec} onChange={setLine(i, "spec")} maxLength={1200} /></td>
            <td style={td}><input style={inputStyle} type="number" step="0.01" min="0" value={l.qty} onChange={setLine(i, "qty")} required /></td>
            <td style={td}><input style={inputStyle} value={l.uom} onChange={setLine(i, "uom")} maxLength={12} /></td>
            <td style={td}><input style={inputStyle} type="number" step="0.0001" min="0" value={l.unit_price} onChange={setLine(i, "unit_price")} required /></td>
            <td style={{ ...td, textAlign: "right" }}>{fmtMoney((Number(l.qty) || 0) * (Number(l.unit_price) || 0))}</td>
            <td style={td}>{lines.length > 1 && <button type="button" className="t-link" onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))}>remove</button>}</td>
          </tr>))}</tbody>
      </table>
      <button type="button" className="t-link" style={{ marginTop: 6 }} onClick={() => setLines((ls) => [...ls, { ...NEW_LINE }])}>+ Add a line</button>
      <div className="t-grid" style={{ marginTop: 10 }}>
        <label className="t-field"><span>Vessel (delivery note, optional)</span><input style={inputStyle} value={d.vessel} onChange={set("vessel")} maxLength={120} /></label>
        <label className="t-field"><span>Received by (delivery note, optional)</span><input style={inputStyle} value={d.receiver} onChange={set("receiver")} maxLength={120} /></label>
        <label className="t-field" style={{ alignSelf: "end" }}><span>Payment</span>
          <span><input type="checkbox" checked={paid} onChange={(e) => setPaid(e.target.checked)} /> Paid in full before Planet</span></label>
        {!paid && <label className="t-field"><span>Already received before Planet</span><input style={inputStyle} type="number" step="0.01" min="0" value={d.received} onChange={set("received")} placeholder="0" /></label>}
      </div>
      <div className="t-sub" style={{ marginTop: 8 }}>Subtotal {fmtMoney(subtotal)} · GST {pct}% {fmtMoney(gst)} · <b>Total {d.currency} {fmtMoney(total)}</b>
        {" · "}{paid ? "nothing outstanding" : `outstanding ${fmtMoney(total - (Number(d.received) || 0))}`}</div>
      {error && <p className="t-note t-note-red">{error}</p>}
      <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
        <Btn type="submit" disabled={busy || !d.customer || !d.delivery_date || !d.title || total <= 0}>{busy ? "Issuing…" : "Issue the invoice"}</Btn>
        <Btn type="button" variant="secondary" onClick={onCancel}>Cancel</Btn>
      </div>
    </form>
  );
}

// One invoice, opened from the list: what it was for, what has come in
// against it, and the invoice itself — our PDF, or for an invoice from before
// Planet the scan of the original, which is attached here (owner 2026-11-30).
function InvoiceView({ id, onClose, onOrder, onChanged }) {
  const [inv, setInv] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setInv(null); setError(null);
    api(`/trading/invoices/${id}`).then(setInv).catch((e) => setError(e.message));
  }, [id]);
  async function attach(file) {
    if (!file) return;
    setBusy(true); setError(null);
    try {
      const fd = new FormData(); fd.append("file", file);
      const next = await apiUpload(`/trading/invoices/${id}/document`, fd);
      setInv((cur) => ({ ...cur, ...next })); onChanged?.();
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  }
  const doc = `/api/v1/trading/invoices/${id}/document`;
  const fact = (label, value) => (
    <div style={{ minWidth: 150 }}>
      <div className="t-sub" style={{ fontSize: 11.5 }}>{label}</div>
      <div>{value || "—"}</div>
    </div>);
  const money = (v) => `${inv.currency} ${fmtMoney(v)}`;
  return (
    <div style={{ ...card, marginBottom: 16 }}>
      <div className="t-page-head">
        <h3 style={{ margin: 0 }}>Invoice {inv?.ref || ""}{inv?.historic ? <span className="t-sub" style={{ fontWeight: 400 }}> · {inv.issued_here ? "a sale from before Planet, invoiced here" : "issued before Planet"}</span> : null}</h3>
        <div className="t-tools">
          {inv?.has_document && <a className="t-btn-link" href={doc} target="_blank" rel="noreferrer">{inv.historic && !inv.issued_here ? "Open the original invoice" : "Open the invoice PDF"}</a>}
          {inv?.issued_here && inv.delivery && <a className="t-btn-link" href={`/api/v1/trading/invoices/${id}/delivery-note`} target="_blank" rel="noreferrer">Delivery note {inv.delivery.ref}</a>}
          {inv && !inv.historic && inv.order_id && <button className="t-link" onClick={() => onOrder(inv)}>Go to the order</button>}
          <button className="t-link" onClick={onClose}>Close</button>
        </div>
      </div>
      {error && <p className="t-note t-note-red">{error}</p>}
      {!inv ? (error ? null : <p>Loading…</p>) : (
        <>
          <div style={{ display: "flex", flexWrap: "wrap", gap: "12px 28px", margin: "10px 0 14px" }}>
            {fact("Customer", <b>{inv.customer_name}</b>)}
            {fact("Customer TIN", inv.customer_tin)}
            {fact("Invoice date", fmtDate(inv.invoice_date))}
            {fact("Due", fmtDate(inv.due_date))}
            {fact(inv.historic ? "Entered by" : "Issued by", inv.historic
              ? `${inv.entered_by || "—"}, ${fmtDate(inv.entered_at)}` : inv.issued_by)}
            {!inv.historic && fact("Order", inv.so_ref)}
            {inv.issued_here && fact("Customer's PO", inv.po_number)}
            {inv.issued_here && inv.delivery && fact("Delivered", `${fmtDate(inv.delivery.date)} · ${inv.delivery.ref}`)}
          </div>
          {inv.description && <p style={{ margin: "0 0 12px" }}>{inv.description}</p>}
          {inv.lines.length > 0 && (
            <table className="t-table" style={{ marginBottom: 12 }}>
              <thead><tr><th style={th}>Item</th><th style={{ ...th, textAlign: "right" }}>Qty</th>
                <th style={{ ...th, textAlign: "right" }}>Rate</th><th style={{ ...th, textAlign: "right" }}>Amount</th></tr></thead>
              <tbody>{inv.lines.map((l, i) => (
                <tr key={i}><td style={td}>{l.description}</td>
                  <td style={{ ...td, textAlign: "right" }}>{l.qty} {l.uom || ""}</td>
                  <td style={{ ...td, textAlign: "right" }}>{l.unit_sell != null ? fmtMoney(l.unit_sell) : ""}</td>
                  <td style={{ ...td, textAlign: "right" }}>{l.amount != null ? fmtMoney(l.amount) : ""}</td></tr>))}</tbody>
            </table>)}
          <table className="t-table" style={{ maxWidth: 520 }}>
            <tbody>
              <tr><td style={td}>Amount before GST</td><td style={{ ...td, textAlign: "right" }}>{money(inv.subtotal)}</td></tr>
              <tr><td style={td}>GST{Number(inv.gst_percent) ? ` @ ${Number(inv.gst_percent)}%` : ""}</td><td style={{ ...td, textAlign: "right" }}>{money(inv.gst)}</td></tr>
              <tr><td style={td}><b>Invoice total</b></td><td style={{ ...td, textAlign: "right" }}><b>{money(inv.total)}</b></td></tr>
              {Number(inv.advance_applied) > 0 && (
                <tr><td style={td}>{inv.historic ? "Received before Planet" : "Advance applied"}</td>
                  <td style={{ ...td, textAlign: "right" }}>− {money(inv.advance_applied)}</td></tr>)}
              {inv.receipts.map((r, i) => (
                <tr key={`r${i}`}><td style={td}>Receipt {r.receipt_no} · {fmtDate(r.date)}{r.reference ? ` · ${r.reference}` : ""}</td>
                  <td style={{ ...td, textAlign: "right" }}>− {money(r.amount)}</td></tr>))}
              {inv.credit_notes.map((c) => (
                <tr key={`c${c.id}`}><td style={td}>Credit note {c.ref} · {c.reason}</td>
                  <td style={{ ...td, textAlign: "right" }}>− {money(c.amount)}</td></tr>))}
              <tr><td style={td}><b>Still to receive</b></td><td style={{ ...td, textAlign: "right" }}><b>{money(inv.outstanding)}</b></td></tr>
            </tbody>
          </table>
          {inv.historic && !inv.issued_here && (
            <div style={{ marginTop: 12 }}>
              {!inv.has_document && <p className="t-sub" style={{ margin: "0 0 6px" }}>
                This invoice was issued before Planet, so Planet holds its figures but not the document. {inv.can_attach
                  ? "Attach a scan or photo of the original and it opens from here." : "Finance or the Sales Manager can attach a scan of the original."}</p>}
              {inv.can_attach && (
                <label className="t-sub" style={{ display: "inline-flex", gap: 8, alignItems: "center" }}>
                  {busy ? "Uploading…" : inv.has_document ? "Replace the original (PDF, JPG or PNG):" : "Attach the original (PDF, JPG or PNG):"}
                  <input type="file" accept=".pdf,.jpg,.jpeg,.png" disabled={busy} onChange={(e) => attach(e.target.files[0])} />
                </label>)}
            </div>)}
        </>
      )}
    </div>
  );
}

function Statement({ customer, onClose, canSend }) {
  const [range, setRange] = useState({ from: "", to: "" });
  const [st, setSt] = useState(null);
  const [sending, setSending] = useState(false);
  const [note, setNote] = useState("");
  const [sent, setSent] = useState(null);
  async function email() {
    if (!window.confirm(`Email this statement (PDF) to ${customer.customer_name}?`)) return;
    setSending(true); setSent(null);
    try {
      const r = await api(`/trading/customers/${customer.customer}/statement/email`, { method: "POST", body: { from: range.from || null, to: range.to || null, note } });
      setSent(r.detail);
    } catch (e) { setSent(e.message); } finally { setSending(false); }
  }
  useEffect(() => {
    const q = new URLSearchParams();
    if (range.from) q.set("from", range.from);
    if (range.to) q.set("to", range.to);
    api(`/trading/customers/${customer.customer}/statement?${q}`).then(setSt).catch(() => setSt(null));
  }, [customer, range]);
  const q = new URLSearchParams({ pdf: "1", ...(range.from ? { from: range.from } : {}), ...(range.to ? { to: range.to } : {}) });
  return (
    <div style={{ ...card, marginBottom: 16 }}>
      <div className="t-page-head">
        <h3 style={{ margin: 0 }}>Statement — {customer.customer_name}</h3>
        <div className="t-tools">
          <input type="date" style={inputStyle} value={range.from} onChange={(e) => setRange({ ...range, from: e.target.value })} />
          <input type="date" style={inputStyle} value={range.to} onChange={(e) => setRange({ ...range, to: e.target.value })} />
          <a className="t-btn-link" href={`/api/v1/trading/customers/${customer.customer}/statement?${q}`} target="_blank" rel="noreferrer">Statement PDF</a>
          <button className="t-link" onClick={onClose}>Close</button>
        </div>
      </div>
      {canSend && (
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", margin: "8px 0 4px" }}>
          <input style={{ ...inputStyle, flex: 1, minWidth: 240 }} placeholder="a line for the email (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
          <Btn variant="secondary" onClick={email} disabled={sending}>{sending ? "Sending…" : "Email to customer"}</Btn>
          {sent && <span className="t-sub">{sent}</span>}
        </div>
      )}
      {!st ? <p>Loading…</p> : (
        <table className="t-table">
          <thead><tr><th style={th}>Date</th><th style={th}>Ref</th><th style={th}>Detail</th>
            <th style={{ ...th, textAlign: "right" }}>Invoiced</th><th style={{ ...th, textAlign: "right" }}>Received / credited</th>
            <th style={{ ...th, textAlign: "right" }}>Balance</th></tr></thead>
          <tbody>
            {st.date_from && <tr><td style={td} colSpan={5}><i>Balance brought forward</i></td><td style={{ ...td, textAlign: "right" }}>{fmtMoney(st.opening)}</td></tr>}
            {st.rows.map((r, i) => (
              <tr key={i}>
                <td style={td}>{fmtDate(r.date)}</td><td style={td}><b>{r.ref}</b></td><td style={td}>{r.detail}</td>
                <td style={{ ...td, textAlign: "right" }}>{r.debit ? fmtMoney(r.debit) : ""}</td>
                <td style={{ ...td, textAlign: "right" }}>{r.credit ? fmtMoney(r.credit) : ""}</td>
                <td style={{ ...td, textAlign: "right" }}>{fmtMoney(r.balance)}</td>
              </tr>
            ))}
            <tr><td style={td} colSpan={5}><b>Balance due</b></td><td style={{ ...td, textAlign: "right" }}><b>{fmtMoney(st.closing)}</b></td></tr>
          </tbody>
        </table>
      )}
    </div>
  );
}

export default function ReceivablesPage({ open }) {
  const [data, setData] = useState(null);
  const [customers, setCustomers] = useState([]);
  const [receipts, setReceipts] = useState([]);
  const [recording, setRecording] = useState(null);      // null | customer id | ""
  const [historic, setHistoric] = useState(false);
  const [pastSale, setPastSale] = useState(false);
  const [statementFor, setStatementFor] = useState(null);
  const [expanded, setExpanded] = useState(null);
  const [viewing, setViewing] = useState(null);          // an invoice id

  function load() {
    api("/trading/receivables").then(setData).catch(() => setData({ customers: [], total: "0" }));
    api("/trading/receipts").then(setReceipts).catch(() => {});
  }
  useEffect(() => {
    load();
    api("/trading/customers").then(setCustomers).catch(() => {});
  }, []);

  if (!data) return <div className="t-page"><p>Loading…</p></div>;
  const B = ["current", "d30", "d60", "d90", "d90plus"];
  const BL = { current: "Not due", d30: "1–30", d60: "31–60", d90: "61–90", d90plus: "90+" };

  return (
    <div className="t-page">
      <div className="t-page-head">
        <h1 className="t-h1">Receivables</h1>
        <div className="t-tools">
          <span className="t-sub">as of {fmtDate(data.as_of)}</span>
          {data.can_receipt && recording === null && <Btn onClick={() => setRecording("")}>+ Record payment</Btn>}
          {data.can_receipt && !historic && <Btn variant="secondary" onClick={() => setHistoric(true)}>+ Historic invoice</Btn>}
          {data.can_receipt && !pastSale && <Btn variant="secondary" onClick={() => setPastSale(true)}>+ Invoice a past sale</Btn>}
        </div>
      </div>
      {historic && <HistoricInvoiceForm customers={customers} onSaved={() => { setHistoric(false); load(); }} onCancel={() => setHistoric(false)} />}
      {pastSale && <PastSaleForm customers={customers} gstRate={data.gst_rate}
                                 onSaved={(inv) => { setPastSale(false); load(); setViewing(inv.id); }} onCancel={() => setPastSale(false)} />}
      {recording !== null && (
        <ReceiptForm customers={customers} preset={recording}
                     onSaved={() => { setRecording(null); load(); }} onCancel={() => setRecording(null)} />
      )}
      {statementFor && <Statement customer={statementFor} canSend={data.can_receipt} onClose={() => setStatementFor(null)} />}
      {viewing && <InvoiceView id={viewing} onClose={() => setViewing(null)} onChanged={load}
                               onOrder={(inv) => open(inv, "invoices")} />}

      {data.customers.length === 0 ? <p className="t-empty">Nothing outstanding and no advances held. Every issued invoice is settled.</p> : (
        <table className="t-table">
          <thead><tr>
            <th style={th}>Customer</th>
            {B.map((b) => <th key={b} style={{ ...th, textAlign: "right" }}>{BL[b]}</th>)}
            <th style={{ ...th, textAlign: "right" }}>Total due</th><th style={th}></th>
          </tr></thead>
          <tbody>
            {data.customers.map((c) => (
              <Fragment key={c.customer}>
                <tr className="t-row-link" onClick={() => setExpanded(expanded === c.customer ? null : c.customer)}>
                  <td style={td}><b>{c.customer_name}</b> <span className="t-sub">{c.currency}</span></td>
                  {B.map((b) => (
                    <td key={b} style={{ ...td, textAlign: "right" }} className={b === "d90plus" && Number(c[b]) ? "t-bad" : ""}>
                      {Number(c[b]) ? fmtMoney(c[b]) : ""}
                    </td>
                  ))}
                  <td style={{ ...td, textAlign: "right" }}><b>{fmtMoney(c.total)}</b>
                    {Number(c.advance_on_account) > 0 && <div className="t-sub">advance held {fmtMoney(c.advance_on_account)}</div>}</td>
                  <td style={{ ...td, whiteSpace: "nowrap" }} onClick={(e) => e.stopPropagation()}>
                    <button className="t-link" onClick={() => setStatementFor(c)}>Statement</button>
                    {data.can_receipt && <> · <button className="t-link" onClick={() => setRecording(String(c.customer))}>Receipt</button></>}
                  </td>
                </tr>
                {expanded === c.customer && c.invoices.map((inv) => (
                  <tr key={inv.id}>
                    <td style={{ ...td, paddingLeft: 28 }}>
                      <button className="t-link" title="Open this invoice" onClick={() => { setViewing(inv.id); window.scrollTo({ top: 0, behavior: "smooth" }); }}><b>{inv.ref}</b></button>
                      <span className="t-sub"> · {inv.so_ref}{inv.historic ? " · before Planet" : ""} · issued {fmtDate(inv.invoice_date)} · due {fmtDate(inv.due_date)}</span>
                      {(!inv.historic || inv.has_document) && <> · <a className="t-link" href={`/api/v1/trading/invoices/${inv.id}/document`} target="_blank" rel="noreferrer">{inv.historic && !inv.issued_here ? "original" : "PDF"}</a></>}
                      {inv.historic && data.can_receipt && <> · <button className="t-link" onClick={async () => {
                        const r = window.prompt(`Void ${inv.ref} — why?`); if (!r) return;
                        try { await api(`/trading/invoices/historic/${inv.id}/void`, { method: "POST", body: { reason: r } }); load(); }
                        catch (e) { window.alert(e.message); }
                      }}>void</button></>}
                    </td>
                    <td style={td} colSpan={5} className="t-sub">
                      {inv.overdue_days > 0 ? <Chip tone="alert">{inv.overdue_days} days overdue</Chip> : <Chip tone="info">not due</Chip>}
                    </td>
                    <td style={{ ...td, textAlign: "right" }}>{fmtMoney(inv.outstanding)} <span className="t-sub">of {fmtMoney(inv.total)}</span></td>
                    <td style={td}></td>
                  </tr>
                ))}
              </Fragment>
            ))}
            <tr><td style={td} colSpan={6}><b>Total receivable</b></td><td style={{ ...td, textAlign: "right" }}><b>{fmtMoney(data.total)}</b></td><td style={td}></td></tr>
          </tbody>
        </table>
      )}

      {(data.past_sales || []).length > 0 && (
        <>
          <h3 style={{ marginTop: 24 }}>Past sales invoiced here</h3>
          <table className="t-table">
            <thead><tr><th style={th}>Invoice</th><th style={th}>Dated</th><th style={th}>Customer</th><th style={th}>For</th>
              <th style={{ ...th, textAlign: "right" }}>Total</th><th style={th}></th></tr></thead>
            <tbody>{data.past_sales.map((s) => (
              <tr key={s.id}>
                <td style={td}><button className="t-link" onClick={() => { setViewing(s.id); window.scrollTo({ top: 0, behavior: "smooth" }); }}><b>{s.ref}</b></button>
                  {s.status === "VOID" && <> <Chip tone="alert">void</Chip></>}</td>
                <td style={td}>{fmtDate(s.invoice_date)}</td><td style={td}>{s.customer_name}</td>
                <td style={td}>{s.description}{s.po_number ? <span className="t-sub"> · PO {s.po_number}</span> : null}</td>
                <td style={{ ...td, textAlign: "right" }}>{s.currency} {fmtMoney(s.total)}
                  <div className="t-sub">{Number(s.outstanding) > 0 ? `${fmtMoney(s.outstanding)} to receive` : "paid"}</div></td>
                <td style={{ ...td, whiteSpace: "nowrap" }}>
                  <a className="t-link" href={`/api/v1/trading/invoices/${s.id}/document`} target="_blank" rel="noreferrer">Invoice</a>
                  {s.dn_ref && <> · <a className="t-link" href={`/api/v1/trading/invoices/${s.id}/delivery-note`} target="_blank" rel="noreferrer">{s.dn_ref}</a></>}</td>
              </tr>))}</tbody>
          </table>
        </>)}

      <h3 style={{ marginTop: 24 }}>Receipts</h3>
      {receipts.length === 0 ? <p className="t-sub">No customer receipts yet.</p> : (
        <table className="t-table">
          <thead><tr><th style={th}>Receipt</th><th style={th}>Date</th><th style={th}>Customer</th><th style={th}>How</th>
            <th style={th}>Settles</th><th style={{ ...th, textAlign: "right" }}>Amount</th><th style={th}></th></tr></thead>
          <tbody>
            {receipts.map((r) => (
              <tr key={r.id}>
                <td style={td}><b>{r.receipt_no}</b></td>
                <td style={td}>{fmtDate(r.receipt_date)}</td>
                <td style={td}>{r.client}</td>
                <td style={td}>{r.method_label}{r.reference ? ` · ${r.reference}` : ""}</td>
                <td style={td}>{r.lines.map((l) => l.invoice_no).join(", ")}</td>
                <td style={{ ...td, textAlign: "right" }}>{r.currency} {fmtMoney(r.total)}</td>
                <td style={{ ...td, whiteSpace: "nowrap" }}>
                  <a className="t-link" href={`/api/v1/trading/receipts/${r.id}`} target="_blank" rel="noreferrer">PDF</a>
                  {data.can_receipt && <> · <button className="t-link" onClick={async () => {
                    if (!window.confirm(`Delete ${r.receipt_no}? The invoices it settled reopen.`)) return;
                    try { await api(`/trading/receipts/${r.id}`, { method: "DELETE" }); load(); }
                    catch (e) { window.alert(e.message); }
                  }}>Delete</button></>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
