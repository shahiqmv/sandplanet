import { useEffect, useState } from "react";
import { api } from "./api.js";
import { Btn, Chip, ghostButton, inputStyle, td, th } from "./ui.jsx";

/* The bill check — a tender's focus list (owner 2026-12-03).
 *
 * A bill of several hundred lines is priced line by line and nobody has the
 * time to hold the lines against each other. This tab does: where the money
 * is, what plain rules find on the bill as it stands, and what a reading of
 * the whole bill finds — quantities that disagree with each other, work
 * measured nowhere, rates out of line, a specification heavier than its use.
 *
 * A flag changes nothing by itself. The QS accepts it, dismisses it, or puts
 * it to the client as a tender query. The reading tests the bill against
 * itself: it finds disagreements, not which figure is right.
 */

const EFFECT_TONE = { SAVING: "ok", RISK: "alert", QUERY: "warn" };
const KIND = { QUANTITY: "Quantity", SCOPE: "Scope", RATE: "Rate",
               SPEC: "Specification", UNIT: "Unit", OTHER: "Other",
               NO_QTY: "No quantity", NO_RATE: "No price",
               BELOW_COST: "Under cost", NO_COST: "No cost" };
const CONFIDENCE = { HIGH: "The bill's own figures show it",
                     MEDIUM: "Likely — rests on an assumption",
                     LOW: "Worth a glance" };

const num = (v, dp = 2) => (v == null || v === "" ? "—"
  : Number(v).toLocaleString(undefined,
      { minimumFractionDigits: dp, maximumFractionDigits: dp }));
const qty = (v) => (v == null || v === "" ? "—"
  : Number(v).toLocaleString(undefined, { maximumFractionDigits: 3 }));

export default function BillCheckPanel({ tenderId, onQueried }) {
  const [d, setD] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [show, setShow] = useState("OPEN");

  const load = () => api(`/tenders/${tenderId}/bill-check`).then(setD)
    .catch((e) => setErr(e.message));
  useEffect(() => { load(); }, [tenderId]);   // eslint-disable-line react-hooks/exhaustive-deps
  const running = d?.check?.status === "RUNNING";
  useEffect(() => {
    if (!running) return undefined;
    const id = setInterval(load, 4000);
    return () => clearInterval(id);
  }, [running, tenderId]);   // eslint-disable-line react-hooks/exhaustive-deps

  async function post(path, body) {
    setBusy(true); setErr(null);
    try {
      const r = await api(`/tenders/${tenderId}/${path}`,
                          { method: "POST", body: body || {} });
      setD(r);
      return r;
    } catch (e) { setErr(e.message); return null; }
    finally { setBusy(false); }
  }

  if (!d) {
    return err ? <p style={{ color: "#c0392b", fontSize: 13 }}>{err}</p>
      : null;
  }
  if (!d.exists && !(d.flags || []).length) {
    return (
      <p style={{ fontSize: 13, color: "var(--muted)", margin: 0 }}>
        {d.bill_moved_to
          ? `This tender was awarded and its bill is now project ${d.bill_moved_to}'s. Nothing was flagged on it here.`
          : "There is no bill on this tender yet. Capture or enter it under Bill of quantities, and the check reads it from there."}
      </p>);
  }

  const ccy = d.money.currency;
  const flags = d.flags || [];
  const open = flags.filter((f) => f.status === "OPEN");
  const decided = flags.filter((f) => f.status !== "OPEN");
  const list = show === "OPEN" ? open : decided;
  const sum = (effect) => open.filter((f) => f.effect === effect
    && f.amount != null).reduce((n, f) => n + Number(f.amount), 0);
  const c = d.check;
  const h = { margin: "0 0 6px", fontSize: 13.5, color: "var(--sp-navy)" };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {err && <div style={{ color: "#c0392b", fontSize: 12.5 }}>{err}</div>}

      {/* ---- the reading ------------------------------------------------ */}
      <section>
        <h4 style={h}>Bill check</h4>
        <p style={{ fontSize: 12.5, color: "var(--muted)", margin: "0 0 8px",
                    maxWidth: 760 }}>
          Plain rules are read from the bill every time this tab opens. The
          reading goes through the whole bill: quantities that disagree with
          each other, work measured nowhere, rates out of line, a
          specification heavier than its use. It tests the bill against
          itself — it finds what disagrees, not which figure is right, and
          it does not measure drawings. Re-measure what it points at.
        </p>
        {d.can_decide && !running && d.estimate && (
          <div style={{ display: "flex", gap: 10, alignItems: "center",
                        flexWrap: "wrap" }}>
            <Btn disabled={busy} onClick={() => post("bill-check")}>
              {c ? "Read the bill again" : "Read the bill"}</Btn>
            <span style={{ fontSize: 12, color: "var(--muted)" }}>
              {d.estimate.lines} lines · about USD {d.estimate.approx_usd} on{" "}
              {d.estimate.model}</span>
          </div>)}
        {running && (
          <p style={{ fontSize: 12.5, margin: "8px 0 0" }}>
            Reading the bill… a long one takes a few minutes. The page
            updates by itself.</p>)}
        {c?.status === "FAILED" && (
          <p style={{ fontSize: 12.5, color: "#c0392b", margin: "8px 0 0" }}>
            The reading did not finish: {c.error}</p>)}
        {c && !running && (
          <div style={{ fontSize: 11.5, color: "var(--muted)", marginTop: 6 }}>
            {c.status === "DONE" ? "Read" : "Attempted"} by {c.started_by}
            {c.finished_at
              ? ` · ${new Date(c.finished_at).toLocaleString()}` : ""}
            {c.rev_label ? ` · ${c.rev_label}` : ""} · {c.lines_read} lines
            {" "}· {c.model}
            {c.cost_usd ? ` · USD ${Number(c.cost_usd).toFixed(2)}` : ""}
            {c.steps?.length
              ? ` · ${c.steps.length} price lookup${c.steps.length === 1 ? "" : "s"}`
              : ""}
          </div>)}
        {c?.status === "DONE" && c.summary && (
          <p style={{ fontSize: 13, margin: "8px 0 0", maxWidth: 760 }}>
            {c.summary}</p>)}
        {c?.status === "DONE" && c.sound?.length > 0 && (
          <details style={{ marginTop: 6, fontSize: 12.5 }}>
            <summary style={{ cursor: "pointer", color: "var(--sp-navy)" }}>
              Tested and found to agree ({c.sound.length})</summary>
            <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
              {c.sound.map((s, i) => <li key={i}>{s}</li>)}
            </ul>
          </details>)}
      </section>

      {/* ---- the flags -------------------------------------------------- */}
      <section>
        <div style={{ display: "flex", gap: 10, alignItems: "center",
                      flexWrap: "wrap", marginBottom: 8 }}>
          <h4 style={{ ...h, margin: 0 }}>Focus list</h4>
          <button style={show === "OPEN" ? pillOn : pill}
                  onClick={() => setShow("OPEN")}>
            To look at · {open.length}</button>
          <button style={show !== "OPEN" ? pillOn : pill}
                  onClick={() => setShow("DECIDED")}>
            Decided · {decided.length}</button>
          {show === "OPEN" && open.length > 0 && (
            <span style={{ fontSize: 12, color: "var(--muted)",
                           marginLeft: "auto" }}>
              Could lower the offer {ccy} {num(sum("SAVING"))} · at risk{" "}
              {ccy} {num(sum("RISK"))}{" "}
              <span title="Only the flags that carry a figure. The figures are what rides on each point, not a saving that has been found.">
                ⓘ</span>
            </span>)}
        </div>
        {list.length === 0 && (
          <p style={{ fontSize: 13, color: "var(--muted)", margin: 0 }}>
            {show === "OPEN"
              ? (c?.status === "DONE"
                  ? "Nothing left to look at."
                  : "The rules find nothing on this bill. Read the bill for the cross-checks.")
              : "Nothing has been decided yet."}</p>)}
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {list.map((f) => (
            <Flag key={f.id} f={f} ccy={ccy} can={d.can_decide} busy={busy}
                  post={post} onQueried={onQueried} />))}
        </div>
      </section>

      {/* ---- where the money is ------------------------------------------ */}
      {!d.exists && d.bill_moved_to && (
        <p style={{ fontSize: 12.5, color: "var(--muted)", margin: 0 }}>
          This tender was awarded and its bill is now project{" "}
          {d.bill_moved_to}&apos;s. The flags above are as they stood on the
          offer.</p>)}
      {d.exists && <section>
        <h4 style={h}>Where the money is</h4>
        <p style={{ fontSize: 12.5, color: "var(--muted)", margin: "0 0 8px" }}>
          {d.money.top.length} of {d.money.priced_lines} priced lines carry{" "}
          {d.money.top_share}% of the bill ({ccy} {num(d.money.total)}).
          A saving worth offering is found here first.</p>
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", borderCollapse: "collapse",
                          fontSize: 12.5 }}>
            <thead><tr>
              <th style={th}>Item</th><th style={th}>Description</th>
              <th style={{ ...th, textAlign: "right" }}>Qty</th>
              <th style={{ ...th, textAlign: "right" }}>Rate</th>
              <th style={{ ...th, textAlign: "right" }}>Amount</th>
              <th style={{ ...th, textAlign: "right" }}>Share</th>
              <th style={{ ...th, textAlign: "right" }}>Running</th>
              <th style={{ ...th, textAlign: "right" }}>Markup</th>
            </tr></thead>
            <tbody>
              {d.money.top.map((r) => (
                <tr key={r.id}>
                  <td style={{ ...td, fontFamily: "var(--font-mono)",
                               whiteSpace: "nowrap" }}>
                    {r.item_code || "—"}</td>
                  <td style={td}>{r.description}
                    <div style={{ fontSize: 11, color: "var(--muted)" }}>
                      {r.section}</div></td>
                  <td style={right}>{qty(r.qty)} {r.unit}</td>
                  <td style={right}>{num(r.rate)}</td>
                  <td style={{ ...right, fontWeight: 600 }}>{num(r.amount)}</td>
                  <td style={right}>{r.share}%</td>
                  <td style={right}>{r.cum_share}%</td>
                  <td style={right}>
                    {r.markup_percent != null ? `${r.markup_percent}%`
                      : <span style={{ color: "#b35900" }}
                              title="No cost is entered behind this rate">
                          no cost</span>}</td>
                </tr>))}
            </tbody>
          </table>
        </div>
        <details style={{ marginTop: 10, fontSize: 12.5 }}>
          <summary style={{ cursor: "pointer", color: "var(--sp-navy)" }}>
            By bill ({d.money.bills.length})</summary>
          <table style={{ borderCollapse: "collapse", fontSize: 12.5,
                          marginTop: 6 }}>
            <tbody>
              {d.money.bills.map((b) => (
                <tr key={b.no}>
                  <td style={td}>{b.name}</td>
                  <td style={right}>{ccy} {num(b.amount)}</td>
                  <td style={right}>{b.share}%</td>
                  <td style={{ ...td, width: 180 }}>
                    <div style={{ height: 8, borderRadius: 4,
                                  background: "var(--sky-soft)" }}>
                      <div style={{ height: 8, borderRadius: 4,
                                    width: `${Math.min(b.share, 100)}%`,
                                    background: "var(--sp-navy)" }} />
                    </div></td>
                </tr>))}
            </tbody>
          </table>
        </details>
      </section>}
    </div>
  );
}

const right = { ...td, textAlign: "right", fontVariantNumeric: "tabular-nums",
                whiteSpace: "nowrap" };
const pill = { ...ghostButton, padding: "2px 12px", fontSize: 12.5 };
const pillOn = { ...pill, background: "var(--sp-navy)", color: "#fff",
                 border: "1px solid var(--sp-navy)" };

function Flag({ f, ccy, can, busy, post, onQueried }) {
  const [mode, setMode] = useState(null);       // "dismiss" | "query"
  const [text, setText] = useState("");
  const [lines, setLines] = useState(false);
  const many = (f.lines || []).length > 4;
  const shown = many && !lines ? f.lines.slice(0, 4) : (f.lines || []);

  async function go() {
    if (mode === "query") {
      const r = await post(`flags/${f.id}/query`, { question: text });
      if (r) { setMode(null); onQueried?.(); }
    } else {
      const r = await post(`flags/${f.id}/dismiss`, { note: text });
      if (r) setMode(null);
    }
  }

  return (
    <div style={{ border: "1px solid var(--line, #dfe5ea)", borderRadius: 8,
                  padding: "10px 12px",
                  opacity: f.status === "DISMISSED" ? .7 : 1 }}>
      <div style={{ display: "flex", gap: 8, alignItems: "baseline",
                    flexWrap: "wrap" }}>
        <Chip tone={EFFECT_TONE[f.effect] || "info"}>{f.effect_label}</Chip>
        <strong style={{ fontSize: 13.5 }}>{f.title}</strong>
        {f.amount != null && (
          <span style={{ marginLeft: "auto", fontSize: 13, fontWeight: 600,
                         fontVariantNumeric: "tabular-nums",
                         whiteSpace: "nowrap" }}
                title={f.amount_basis || undefined}>
            {ccy} {num(f.amount)}</span>)}
      </div>
      <div style={{ fontSize: 11.5, color: "var(--muted)", margin: "3px 0 6px" }}>
        {KIND[f.kind] || f.kind} ·{" "}
        {f.source === "RULE" ? "found by rule" : "from the reading"}
        {f.source !== "RULE" && f.confidence
          ? ` · ${CONFIDENCE[f.confidence] || f.confidence}` : ""}
        {f.amount != null && f.amount_basis ? ` · ${f.amount_basis}` : ""}
      </div>
      {f.working && (
        <p style={{ fontSize: 13, margin: "0 0 6px", whiteSpace: "pre-wrap" }}>
          {f.working}</p>)}
      {f.settle && (
        <p style={{ fontSize: 12.5, margin: "0 0 6px" }}>
          <strong>To settle it:</strong> {f.settle}</p>)}

      {shown.length > 0 && (
        <table style={{ borderCollapse: "collapse", fontSize: 12,
                        margin: "4px 0 6px", width: "100%" }}>
          <tbody>
            {shown.map((l) => (
              <tr key={l.id}>
                <td style={{ ...td, fontFamily: "var(--font-mono)",
                             whiteSpace: "nowrap", width: 70 }}>
                  {l.item_code || "—"}</td>
                <td style={td}>{l.description}
                  <span style={{ color: "var(--muted)" }}> · {l.section}</span>
                </td>
                <td style={right}>{qty(l.qty)} {l.unit}</td>
                <td style={right}>{num(l.rate)}</td>
                <td style={right}>{num(l.amount)}</td>
              </tr>))}
          </tbody>
        </table>)}
      {many && (
        <button style={{ ...ghostButton, padding: "1px 10px", fontSize: 12,
                         marginBottom: 6 }}
                onClick={() => setLines(!lines)}>
          {lines ? "Show fewer" : `Show all ${f.lines.length} lines`}</button>)}

      {f.status !== "OPEN" && (
        <div style={{ fontSize: 12, color: "var(--muted)" }}>
          {f.status === "ACCEPTED" ? "Accepted" : "Dismissed"}
          {f.decided_by ? ` by ${f.decided_by}` : ""}
          {f.decided_at ? ` · ${String(f.decided_at).slice(0, 10)}` : ""}
          {f.note ? ` — ${f.note}` : ""}
          {f.query_ref ? ` · asked on ${f.query_ref}` : ""}
        </div>)}

      {can && mode == null && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                      marginTop: 6 }}>
          {f.status === "OPEN" && (
            <Btn disabled={busy}
                 onClick={() => post(`flags/${f.id}/accept`)}
                 title="Worth acting on — it stays on the list as accepted">
              Accept</Btn>)}
          {f.status === "OPEN" && (
            <Btn variant="secondary" disabled={busy}
                 onClick={() => { setText(""); setMode("dismiss"); }}>
              Dismiss…</Btn>)}
          {!f.query_ref && f.status !== "DISMISSED" && (
            <Btn variant="secondary" disabled={busy}
                 onClick={() => { setText(f.question || ""); setMode("query"); }}>
              Ask the client…</Btn>)}
          {f.status !== "OPEN" && (
            <Btn variant="secondary" disabled={busy}
                 onClick={() => post(`flags/${f.id}/reopen`)}>
              Open again</Btn>)}
        </div>)}

      {can && mode != null && (
        <div style={{ marginTop: 6 }}>
          <textarea value={text} onChange={(e) => setText(e.target.value)}
                    rows={mode === "query" ? 3 : 2}
                    placeholder={mode === "query"
                      ? "The question, as the client should read it — nothing about our costs"
                      : "Why it does not apply (kept with the flag)"}
                    style={{ ...inputStyle, width: "100%",
                             boxSizing: "border-box", fontFamily: "inherit" }} />
          {mode === "query" && (
            <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
              It goes on a query sheet under Queries (TQ), where you finish
              and issue it. Nothing is sent from here.</div>)}
          <div style={{ display: "flex", gap: 8, marginTop: 6 }}>
            <Btn disabled={busy || (mode === "query" && !text.trim())}
                 onClick={go}>
              {mode === "query" ? "Add to a query sheet" : "Dismiss"}</Btn>
            <Btn variant="secondary" disabled={busy}
                 onClick={() => setMode(null)}>Cancel</Btn>
          </div>
        </div>)}
    </div>
  );
}
