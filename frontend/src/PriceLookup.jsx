import { useEffect, useState } from "react";
import { api } from "./api.js";
import { Chip, ghostButton, inputStyle, td, th } from "./ui.jsx";

// Price help (owner 2026-12-01). Pricing a bill, the QS kept chasing
// Purchasing and vendors for the price of small things — screws, nails,
// plywood — that the company buys every week. Those prices are on file: this
// looks them up and shows who sold the thing, when, and for how much.
//
// It only shows. The QS reads the price and decides what to put in the bill.

// Those who price a tender, and those who already read every purchase. The
// server decides; this only saves showing a button that would be refused.
const ROLES = ["QS", "DIRECTOR", "ADMIN", "SIGNATORY", "FINANCE"];

const SOURCES = [["", "All"], ["local", "Local purchases"],
                 ["import", "Imports"]];

const day = (v) => v ? new Date(`${v}T00:00:00`).toLocaleDateString("en-GB",
  { day: "2-digit", month: "short", year: "numeric" }) : "—";

// A screw is a few laari and a sheet of plywood a few hundred rufiyaa: two
// decimals as a rule, up to four where the price itself is that small.
const price = (v) => Number(v).toLocaleString("en-US",
  { minimumFractionDigits: 2, maximumFractionDigits: 4 });
const qty = (v) => v == null ? "" : Number(v).toLocaleString("en-US",
  { maximumFractionDigits: 2 });

const TONE = { Bought: "ok", Imported: "ok", Quoted: "warn",
               "Import quote": "warn" };

// A price is only as good as what is behind it (owner 2026-12-07): a click
// on a line opens the request or import order it came from — the supplier's
// quote with the others it was weighed against — in a new tab, so the bill
// being priced stays where it is. The same address a desktop notification
// uses, so it works from wherever the lookup was opened.
const docHref = (ref) =>
  `${window.location.pathname}#/open/${encodeURIComponent(ref)}`;
const openRow = (r) => window.open(docHref(r.ref), "_blank", "noopener");

export function PriceLookupButton({ me, style, label = "🔎 Price lookup" }) {
  const [open, setOpen] = useState(false);
  if (!ROLES.includes(me?.role)) return null;
  return (
    <>
      <button type="button" style={{ ...ghostButton, ...style }}
              title={"What we have paid for an item: vendors, dates and "
                     + "prices from our purchases"}
              onClick={() => setOpen(true)}>{label}</button>
      {open && <PriceLookup onClose={() => setOpen(false)} />}
    </>
  );
}

export default function PriceLookup({ onClose }) {
  const [q, setQ] = useState("");
  const [source, setSource] = useState("");
  const [data, setData] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const term = q.trim();

  // Typing should not fire a request per keystroke.
  useEffect(() => {
    if (term.length < 2) { setData(null); setErr(null); return undefined; }
    let stale = false;
    const id = setTimeout(() => {
      setBusy(true); setErr(null);
      const p = new URLSearchParams({ q: term });
      if (source) p.set("source", source);
      api(`/tenders/price-help?${p}`)
        .then((r) => { if (!stale) setData(r); })
        .catch((e) => { if (!stale) { setErr(e.message); setData(null); } })
        .finally(() => { if (!stale) setBusy(false); });
    }, 300);
    return () => { stale = true; clearTimeout(id); };
  }, [term, source]);

  useEffect(() => {
    const esc = (e) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [onClose]);

  async function more() {
    setBusy(true);
    try {
      const p = new URLSearchParams({ q: term, offset: data.results.length });
      if (source) p.set("source", source);
      const r = await api(`/tenders/price-help?${p}`);
      setData({ ...r, results: [...data.results, ...r.results] });
    } catch (e) { setErr(e.message); }
    setBusy(false);
  }

  const rows = data?.results || [];
  return (
    <div onClick={onClose}
         style={{ position: "fixed", inset: 0, zIndex: 80, display: "flex",
                  alignItems: "flex-start", justifyContent: "center",
                  background: "rgba(10,20,30,0.45)", padding: 16 }}>
      <div onClick={(e) => e.stopPropagation()} role="dialog"
           aria-label="Price lookup"
           style={{ background: "#fff", borderRadius: 10, marginTop: "4vh",
                    width: "min(1040px, 100%)", maxHeight: "88vh",
                    display: "flex", flexDirection: "column",
                    padding: "14px 18px",
                    boxShadow: "0 12px 40px rgba(0,0,0,0.25)" }}>
        <div style={{ display: "flex", gap: 10, alignItems: "baseline" }}>
          <strong style={{ fontSize: 15, color: "var(--sp-navy)" }}>
            Price lookup</strong>
          <span style={{ fontSize: 12, color: "var(--muted)" }}>
            what we have paid, from our own purchases</span>
          <button style={{ ...ghostButton, padding: "3px 10px", fontSize: 12,
                           marginLeft: "auto" }} onClick={onClose}>✕</button>
        </div>

        <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                      alignItems: "center", margin: "10px 0 6px" }}>
          <input autoFocus value={q} onChange={(e) => setQ(e.target.value)}
                 placeholder="Item, size, brand or vendor — e.g. screw 50mm"
                 aria-label="Search purchases"
                 style={{ ...inputStyle, flex: "1 1 280px" }} />
          {SOURCES.map(([v, label]) => (
            <button key={v} onClick={() => setSource(v)}
                    style={{ padding: "5px 12px", borderRadius: 999,
                             fontSize: 12.5, cursor: "pointer",
                             fontFamily: "inherit",
                             fontWeight: source === v ? 700 : 500,
                             border: `1px solid ${source === v
                               ? "var(--navy)" : "var(--line)"}`,
                             background: source === v
                               ? "var(--navy)" : "transparent",
                             color: source === v ? "#fff" : "var(--muted)" }}>
              {label}</button>))}
        </div>
        <p style={{ fontSize: 12, color: "var(--muted)", margin: "0 0 8px" }}>
          Local prices are the supplier's quoted rate before GST. An import
          shows the supplier's price in the order's currency, and what it
          landed at in MVR once received (freight, duty and clearing in).
          Click a line to open the request or order it came from in a new tab.
        </p>
        {err && <p style={{ color: "#c0392b", fontSize: 12.5,
                            margin: "0 0 6px" }}>{err}</p>}

        <div style={{ overflow: "auto", flex: 1, minHeight: 120 }}>
          {term.length < 2 && (
            <p style={{ fontSize: 13, color: "var(--muted)" }}>
              Type what you are pricing. Every word must match, so add a size
              or a brand to narrow it — "plywood 12mm", "nail 3 inch".</p>)}
          {term.length >= 2 && data && rows.length === 0 && !busy && (
            <p style={{ fontSize: 13, color: "var(--muted)" }}>
              Nothing bought or quoted matches "{term}". Try fewer words, or
              the word a supplier would use.</p>)}
          {rows.length > 0 && (
            <table style={{ width: "100%", borderCollapse: "collapse",
                            opacity: busy ? 0.6 : 1 }}>
              <thead><tr>
                <th style={th}>Date</th>
                <th style={th}>Item</th>
                <th style={th}>Vendor</th>
                <th style={{ ...th, textAlign: "right" }}>Qty</th>
                <th style={{ ...th, textAlign: "right" }}>Unit price</th>
                <th style={th}>From</th>
              </tr></thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.key} onClick={() => openRow(r)}
                      className="pl-row"
                      title={`Open ${r.ref}${r.source === "IMPORT"
                        ? " — the import order"
                        : " — the supplier's quote on the request"}`}
                      style={{ cursor: "pointer" }}>
                    <td style={{ ...td, whiteSpace: "nowrap", width: 96 }}>
                      {day(r.date)}</td>
                    <td style={td}>
                      {r.description}
                      {(r.item || r.spec) && (
                        <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
                          {r.item}{r.item && r.spec ? " · " : ""}{r.spec}
                        </div>)}
                    </td>
                    <td style={td}>{r.supplier}</td>
                    <td style={{ ...td, textAlign: "right",
                                 whiteSpace: "nowrap",
                                 fontVariantNumeric: "tabular-nums" }}>
                      {qty(r.qty)} {r.unit}</td>
                    <td style={{ ...td, textAlign: "right",
                                 whiteSpace: "nowrap",
                                 fontVariantNumeric: "tabular-nums" }}>
                      <strong>{r.currency} {price(r.price)}</strong>
                      {r.unit && <span style={{ color: "var(--muted)" }}>
                        {" "}/ {r.unit}</span>}
                      {(r.plus_gst || r.discount) && (
                        <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
                          {[r.plus_gst ? "plus GST" : "", r.discount]
                            .filter(Boolean).join(" · ")}</div>)}
                      {r.landed_mvr != null && (
                        <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
                          landed MVR {price(r.landed_mvr)}</div>)}
                    </td>
                    <td style={{ ...td, whiteSpace: "nowrap" }}>
                      <Chip tone={TONE[r.state] || "info"}>{r.state}</Chip>
                      <div style={{ fontSize: 11.5, color: "var(--muted)",
                                    marginTop: 2 }}>
                        <a href={docHref(r.ref)} target="_blank"
                           rel="noopener noreferrer"
                           onClick={(e) => e.stopPropagation()}
                           style={{ color: "var(--navy)" }}>{r.ref}</a>
                        {r.site ? ` · ${r.site}` : ""}</div>
                      {r.file_url && (
                        <div style={{ fontSize: 11.5, marginTop: 2 }}>
                          <a href={r.file_url} target="_blank"
                             rel="noopener noreferrer"
                             onClick={(e) => e.stopPropagation()}
                             style={{ color: "var(--navy)" }}>
                            📎 {r.file_label}</a></div>)}
                    </td>
                  </tr>))}
              </tbody>
            </table>)}
        </div>

        {data && rows.length > 0 && (
          <div style={{ display: "flex", alignItems: "center", gap: 12,
                        marginTop: 8, fontSize: 12.5, color: "var(--muted)" }}>
            <span>{rows.length} of {data.total} price
              {data.total === 1 ? "" : "s"}, newest first</span>
            {data.more && (
              <button style={{ ...ghostButton, padding: "3px 12px",
                               fontSize: 12, marginLeft: "auto" }}
                      disabled={busy} onClick={more}>Show more</button>)}
          </div>)}
      </div>
    </div>
  );
}
