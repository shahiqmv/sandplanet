import { useEffect, useState } from "react";
import { api } from "./api.js";
import { Btn, ghostButton, inputStyle, td, th } from "./ui.jsx";

/* Split one offer into separate offers (owner 2026-12-11). A client asked
 * for an offer of three bills as two quotations — two of the bills were two
 * projects with two budgets — and the only way was to type them again.
 *
 * Each bill goes to one of the new offers, or is shared between them: the
 * preliminaries usually are. Each new offer is a tender of its own, in
 * draft, with its lines, costs and terms; this one is closed as replaced
 * and keeps what it issued. Rules live in core/tender_split.py.
 */
const SHARED = "S";
const money = (v, ccy) => `${ccy} ${Number(v || 0).toLocaleString(undefined,
  { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
// "Bill No. 02 - Wooden Works - Jetty" → "Wooden Works - Jetty"
const plain = (name) => String(name || "")
  .replace(/^\s*bill\s*(no\.?|number|#)?\s*\d+\s*[-–—:.]?\s*/i, "").trim()
  || String(name || "");
const looksShared = (name) => /prelim|general/i.test(name || "");

export default function TenderSplit({ t, onClose, onDone, onOpenTender }) {
  const [plan, setPlan] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [count, setCount] = useState(2);
  const [where, setWhere] = useState({});      // bill no → offer index | "S"
  const [titles, setTitles] = useState({});    // offer index → typed title
  const [mode, setMode] = useState("VALUE");
  const [made, setMade] = useState(null);

  useEffect(() => {
    api(`/tenders/${t.id}/split`).then((p) => {
      setPlan(p);
      // a start worth correcting: preliminaries shared, then a bill each
      const start = {};
      let next = 0;
      for (const b of p.bills) {
        if (looksShared(b.name)) start[b.no] = SHARED;
        else if (next < 2) { start[b.no] = next; next += 1; }
      }
      setWhere(start);
    }).catch((e) => setError(e.message));
  }, [t.id]);

  useEffect(() => {
    const esc = (e) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [onClose]);

  const shell = (body) => (
    <div onClick={onClose}
         style={{ position: "fixed", inset: 0, zIndex: 80, display: "flex",
                  alignItems: "flex-start", justifyContent: "center",
                  background: "rgba(10,20,30,0.5)",
                  padding: "64px 12px 12px", overflowY: "auto" }}>
      <div onClick={(e) => e.stopPropagation()} role="dialog"
           aria-label="Split into separate offers"
           style={{ background: "#fff", borderRadius: 10,
                    width: "min(760px, 100%)", padding: "14px 18px",
                    boxShadow: "0 12px 40px rgba(0,0,0,0.25)" }}>
        <div style={{ display: "flex", gap: 10, alignItems: "baseline" }}>
          <strong style={{ fontSize: 15, color: "var(--sp-navy)" }}>
            Split into separate offers</strong>
          <span style={{ fontSize: 12, color: "var(--muted)" }}>
            {t.ref}{plan?.rev_label ? ` · ${plan.rev_label}` : ""}</span>
          <button style={{ ...ghostButton, padding: "3px 10px", fontSize: 12,
                           marginLeft: "auto" }} onClick={onClose}>✕</button>
        </div>
        {body}
      </div>
    </div>);

  if (!plan) return shell(
    <p style={{ fontSize: 13, color: error ? "#c0392b" : "var(--muted)" }}>
      {error || "Reading the bill…"}</p>);

  if (made) return shell(<>
    <p style={{ fontSize: 13.5, margin: "10px 0 6px" }}>
      {t.ref} is now closed as replaced. The new offers are drafts — check
      each one, then send it for approval as usual.</p>
    {made.map((m) => (
      <div key={m.id} style={{ display: "flex", gap: 10, alignItems: "center",
                               padding: "6px 0",
                               borderTop: "1px solid var(--line)" }}>
        <strong style={{ fontFamily: "var(--font-mono)" }}>{m.ref}</strong>
        <span style={{ fontSize: 13, flex: 1 }}>{m.title}</span>
        <Btn variant="secondary" onClick={() => onOpenTender(m.id)}>
          Open</Btn>
      </div>))}
    <div style={{ marginTop: 12, textAlign: "right" }}>
      <Btn variant="ghost" onClick={onClose}>Stay on {t.ref}</Btn></div>
  </>);

  if (plan.blocked) return shell(
    <p style={{ fontSize: 13.5, margin: "12px 0 4px" }}>{plan.blocked}</p>);

  const ccy = plan.currency;
  const offers = Array.from({ length: count }, (_, i) => i);
  const own = offers.map((i) => plan.bills.filter((b) => where[b.no] === i));
  const ownValue = own.map((bs) => bs.reduce((n, b) => n + Number(b.amount), 0));
  const totalOwn = ownValue.reduce((a, b) => a + b, 0);
  const sharedBills = plan.bills.filter((b) => where[b.no] === SHARED);
  const sharedValue = sharedBills.reduce((n, b) => n + Number(b.amount), 0);
  const part = (i) => (mode === "FULL" ? 1
    : totalOwn > 0 ? ownValue[i] / totalOwn : 0);
  const title = (i) => (titles[i] != null ? titles[i]
    : own[i].length ? `${t.title} — ${plain(own[i][0].name)}` : "");
  const unplaced = plan.bills.filter((b) => where[b.no] == null);
  const empty = offers.filter((i) => own[i].length === 0);
  const problem = unplaced.length
    ? `Say where this goes: ${unplaced.map((b) => b.name).join(", ")}.`
    : empty.length
      ? `Offer ${empty[0] + 1} has no bill of its own.`
      : offers.some((i) => !title(i).trim())
        ? "Give each offer a title."
        : sharedBills.length && mode === "VALUE"
          && ownValue.some((v) => v <= 0)
          ? "Sharing by value needs each offer's own bills to be priced."
          : null;

  function setOffers(n) {
    // an offer taken away gives its bills back to be placed again
    setWhere((w) => Object.fromEntries(Object.entries(w).filter(
      ([, v]) => v === SHARED || v < n)));
    setCount(n);
  }
  function perBoq() {
    const to = {}, named = {};
    plan.boqs.forEach((b, i) => {
      for (const no of b.bills) to[no] = i;
      named[i] = `${t.title} — ${b.name}`;
    });
    setCount(plan.boqs.length); setWhere(to); setTitles(named);
  }
  async function go() {
    if (!window.confirm(
      `Split ${t.ref} into ${count} separate offers?\n\n`
      + `${t.ref} is closed as replaced and keeps what it has issued. Each `
      + "new offer starts as a draft with its own reference.")) return;
    setBusy(true); setError(null);
    try {
      const r = await api(`/tenders/${t.id}/split`, { method: "POST", body: {
        offers: offers.map((i) => ({ title: title(i).trim(),
                                     bills: own[i].map((b) => b.no) })),
        shared: sharedBills.map((b) => b.no), shared_mode: mode } });
      setMade(r.made);
      onDone?.();
    } catch (e) { setError(e.message); }
    setBusy(false);
  }

  return shell(<>
    <p style={{ fontSize: 12.5, color: "var(--muted)", margin: "6px 0 10px" }}>
      For a client who wants the offer as separate quotations. Each bill
      goes to one offer, or is shared between them. Every new offer is a
      tender of its own — priced, approved and awarded on its own.
    </p>
    {/* A bill divided into several BOQs (FOH, BOH, MEP): the usual split is
        one quotation for each, so it is one step (owner 2026-12-13). The
        client may still award BOQs separately without any split — this is
        for when they want separate quotations to begin with. */}
    {(plan.boqs || []).length > 1 && (
      <div style={{ display: "flex", gap: 10, alignItems: "center",
                    flexWrap: "wrap", margin: "0 0 10px", padding: "7px 10px",
                    background: "#f3f7fa", borderRadius: 6, fontSize: 12.5 }}>
        <span>This offer has {plan.boqs.length} BOQs:{" "}
          {plan.boqs.map((b) => b.name).join(", ")}.</span>
        {plan.boqs.length <= plan.max_offers
          ? <Btn variant="secondary" disabled={busy} onClick={perBoq}>
              One offer per BOQ</Btn>
          : <span style={{ color: "var(--muted)" }}>
              A split makes at most {plan.max_offers} offers.</span>}
      </div>)}

    <table style={{ width: "100%", borderCollapse: "collapse" }}>
      <thead><tr>
        <th style={th}>Bill</th>
        <th style={{ ...th, textAlign: "right" }}>Value</th>
        <th style={{ ...th, width: 230 }}>Goes to</th>
      </tr></thead>
      <tbody>
        {plan.bills.map((b) => (
          <tr key={b.no}>
            <td style={td}>{b.name}
              <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
                {b.lines} line{b.lines === 1 ? "" : "s"}</div></td>
            <td style={{ ...td, textAlign: "right", whiteSpace: "nowrap",
                         fontVariantNumeric: "tabular-nums" }}>
              {money(b.amount, ccy)}</td>
            <td style={td}>
              <select value={where[b.no] ?? ""} style={inputStyle}
                      aria-label={`Where ${b.name} goes`}
                      onChange={(e) => setWhere({ ...where,
                        [b.no]: e.target.value === "" ? undefined
                          : e.target.value === SHARED ? SHARED
                          : Number(e.target.value) })}>
                <option value="">Choose…</option>
                {offers.map((i) => (
                  <option key={i} value={i}>Offer {i + 1}</option>))}
                <option value={SHARED}>Shared between the offers</option>
              </select>
            </td>
          </tr>))}
      </tbody>
    </table>

    {sharedBills.length > 0 && (
      <div style={{ margin: "10px 0 2px", fontSize: 13, display: "flex",
                    gap: 16, flexWrap: "wrap", alignItems: "center" }}>
        <span style={{ color: "var(--muted)" }}>The shared bill is</span>
        <label><input type="radio" name="split-mode" checked={mode === "VALUE"}
                      onChange={() => setMode("VALUE")} />{" "}
          shared by the value of each offer's own bills</label>
        <label><input type="radio" name="split-mode" checked={mode === "FULL"}
                      onChange={() => setMode("FULL")} />{" "}
          copied in full to each offer</label>
      </div>)}

    <h4 style={{ margin: "14px 0 4px", fontSize: 13.5,
                 color: "var(--sp-navy)" }}>The offers this makes</h4>
    {offers.map((i) => {
      const shared = sharedValue * part(i);
      return (
        <div key={i} style={{ borderTop: "1px solid var(--line)",
                              padding: "8px 0" }}>
          <div style={{ display: "flex", gap: 8, alignItems: "center",
                        flexWrap: "wrap" }}>
            <strong style={{ fontSize: 13 }}>Offer {i + 1}</strong>
            <input value={title(i)} placeholder="Title of this offer"
                   aria-label={`Title of offer ${i + 1}`}
                   onChange={(e) => setTitles({ ...titles,
                                                [i]: e.target.value })}
                   style={{ ...inputStyle, flex: "1 1 280px" }} />
          </div>
          <div style={{ fontSize: 12.5, color: "var(--muted)", marginTop: 4 }}>
            {own[i].length === 0 ? "No bill yet." : (<>
              {own[i].map((b) => plain(b.name)).join(" + ")}{" "}
              {money(ownValue[i], ccy)}
              {sharedBills.length > 0 && (<>
                {" "}+ {mode === "FULL" ? "the shared bill in full"
                  : `${(part(i) * 100).toFixed(1)}% of the shared bill`}{" "}
                {money(shared, ccy)}</>)}
              {" "}= <strong style={{ color: "#16222c" }}>
                {money(ownValue[i] + shared, ccy)}</strong>
            </>)}
          </div>
        </div>);
    })}
    <div style={{ display: "flex", gap: 8, marginTop: 4 }}>
      {count < plan.max_offers && count < plan.bills.length && (
        <button style={{ ...ghostButton, fontSize: 12 }}
                onClick={() => setOffers(count + 1)}>+ Another offer</button>)}
      {count > 2 && (
        <button style={{ ...ghostButton, fontSize: 12 }}
                onClick={() => setOffers(count - 1)}>
          − Remove offer {count}</button>)}
    </div>

    <p style={{ fontSize: 12, color: "var(--muted)", margin: "12px 0 0" }}>
      Carried to each offer: its lines with their costs and workings, the
      client, dates and terms.
      {(plan.has_discount || plan.provisional_items > 0)
        && " The discount and provisional sums are shared by value."}
      {" "}The enquiry documents, queries and visits stay on {t.ref}, which
      remains readable. Rates on a shared bill are scaled; its quantities
      stay as written.
    </p>
    {(problem || error) && (
      <p style={{ fontSize: 12.5, color: "#c0392b", margin: "8px 0 0" }}>
        {error || problem}</p>)}
    <div style={{ display: "flex", gap: 8, marginTop: 12,
                  justifyContent: "flex-end" }}>
      <Btn variant="ghost" onClick={onClose}>Cancel</Btn>
      <Btn disabled={busy || !!problem} onClick={go}>
        {busy ? "Splitting…" : `Split into ${count} offers`}</Btn>
    </div>
  </>);
}
