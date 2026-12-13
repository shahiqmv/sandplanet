import { useEffect, useState } from "react";
import { api } from "./api.js";
import { Btn, Chip, ghostButton, inputStyle, td, th } from "./ui.jsx";

/* The bill check — a tender's focus list (owner 2026-12-03).
 *
 * A bill of several hundred lines is priced line by line and nobody has the
 * time to hold the lines against each other. This tab does, in three views
 * shown one at a time so the page stays short however big the bill is
 * (owner 2026-12-04):
 *
 *   Points in the bill — what plain rules find, and what a reading of the
 *     whole bill finds: quantities that disagree, work measured nowhere,
 *     rates out of line, a specification heavier than its use.
 *   Alternatives — other materials, equipment or methods for the lines that
 *     carry the money. A run of its own, asked for when a cheaper price is
 *     wanted. Claude gives no prices; Planet shows what the company paid and
 *     offered before.
 *   Where the money is — the lines and bills by size.
 *
 * A point is one line until it is opened. Nothing here changes the bill: the
 * QS accepts a point, dismisses it with a reason, or puts it to the client;
 * an alternative is offered from the Value engineering tab.
 */

const EFFECT_TONE = { SAVING: "ok", RISK: "alert", QUERY: "warn" };
const KIND = { QUANTITY: "Quantity", SCOPE: "Scope", RATE: "Rate",
               SPEC: "Specification", UNIT: "Unit", OTHER: "Other",
               NO_QTY: "No quantity", NO_RATE: "No price",
               BELOW_COST: "Under cost", NO_COST: "No cost" };
const CONFIDENCE = { HIGH: "The bill's own figures show it",
                     MEDIUM: "Likely — rests on an assumption",
                     LOW: "Worth a glance" };
const ALT_KIND = { MATERIAL: "Other material", EQUIPMENT: "Other equipment",
                   SPEC: "Lighter specification", METHOD: "Other method" };
const DIRECTION = { MUCH_CHEAPER: "usually much cheaper",
                    USUALLY_CHEAPER: "usually cheaper",
                    DEPENDS: "cheaper depending on the supplier" };

const num = (v, dp = 2) => (v == null || v === "" ? "—"
  : Number(v).toLocaleString(undefined,
      { minimumFractionDigits: dp, maximumFractionDigits: dp }));
const qty = (v) => (v == null || v === "" ? "—"
  : Number(v).toLocaleString(undefined, { maximumFractionDigits: 3 }));
const when = (v) => (v ? new Date(v).toLocaleString() : "");

export default function BillCheckPanel({ tenderId, onQueried, onGoVe }) {
  const [d, setD] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [view, setView] = useState("points");
  const [boq, setBoq] = useState("");          // "" = every BOQ

  const load = () => api(`/tenders/${tenderId}/bill-check`).then(setD)
    .catch((e) => setErr(e.message));
  useEffect(() => { load(); }, [tenderId]);   // eslint-disable-line react-hooks/exhaustive-deps
  const running = d?.check?.status === "RUNNING"
    || d?.alternatives?.check?.status === "RUNNING";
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

  // A bill divided into several BOQs (FOH, BOH, MEP): the whole check can
  // be read one BOQ at a time — its points, its alternatives and where its
  // money is (owner 2026-12-13). The check itself still reads one bill.
  const boqs = d.money?.boqs || [];
  const inBoq = (names) => !boq || (names || []).includes(boq);
  const flags = (d.flags || []).filter((f) => inBoq(f.boqs));
  const points = flags.filter((f) => f.source !== "ALT");
  const alts = flags.filter((f) => f.source === "ALT");
  const openPoints = points.filter((f) => f.status === "OPEN").length;
  const openAlts = alts.filter((f) => f.status === "OPEN").length;
  const suggest = (body) => post("bill-check/alternatives", body)
    .then((r) => { if (r) setView("alts"); return r; });

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                    alignItems: "center" }}>
        <h4 style={{ ...h, margin: "0 8px 0 0" }}>Bill check</h4>
        {[["points", "Points in the bill", openPoints],
          ["alts", "Alternatives", openAlts],
          ["money", "Where the money is", null]].map(([k, label, n]) => (
          <button key={k} style={view === k ? tabOn : tabOff}
                  onClick={() => setView(k)}>
            {label}{n != null ? ` · ${n}` : ""}</button>))}
      </div>
      {boqs.length > 1 && (
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap",
                      alignItems: "center", fontSize: 12.5 }}>
          <span style={{ color: "var(--muted)" }}>Show</span>
          {[["", "All BOQs"], ...boqs.map((b) => [b.name, b.name])]
            .map(([k, label]) => (
              <button key={k || "all"} style={boq === k ? tabOn : tabOff}
                      onClick={() => setBoq(k)}>{label}</button>))}
        </div>)}
      {err && <div style={{ color: "#c0392b", fontSize: 12.5 }}>{err}</div>}
      {!d.exists && d.bill_moved_to && (
        <p style={{ fontSize: 12.5, color: "var(--muted)", margin: 0 }}>
          This tender was awarded and its bill is now project{" "}
          {d.bill_moved_to}&apos;s. What is listed here is as it stood on the
          offer.</p>)}

      {view === "points" && (
        <Points d={d} flags={points} busy={busy} post={post}
                onQueried={onQueried} />)}
      {view === "alts" && (
        <Alternatives d={d} flags={alts} busy={busy} post={post}
                      suggest={suggest} onGoVe={onGoVe} />)}
      {view === "money" && d.exists && (
        <Money d={d} boq={boq} busy={busy} suggest={suggest} />)}
    </div>
  );
}

const h = { margin: "0 0 6px", fontSize: 13.5, color: "var(--sp-navy)" };
const note = { fontSize: 12.5, color: "var(--muted)", margin: "0 0 8px",
               maxWidth: 780 };
const right = { ...td, textAlign: "right", fontVariantNumeric: "tabular-nums",
                whiteSpace: "nowrap" };
const pill = { ...ghostButton, padding: "2px 12px", fontSize: 12.5 };
const pillOn = { ...pill, background: "var(--sp-navy)", color: "#fff",
                 border: "1px solid var(--sp-navy)" };
const tabOff = { ...ghostButton, padding: "5px 14px", fontSize: 13 };
const tabOn = { ...tabOff, background: "var(--sp-navy)", color: "#fff",
                border: "1px solid var(--sp-navy)" };
const small = { fontSize: 11.5, color: "var(--muted)" };

/* "To look at" and "Decided" — shared by both lists. */
function Pills({ show, setShow, open, decided, children }) {
  return (
    <div style={{ display: "flex", gap: 8, alignItems: "center",
                  flexWrap: "wrap", marginBottom: 8 }}>
      <button style={show === "OPEN" ? pillOn : pill}
              onClick={() => setShow("OPEN")}>To look at · {open}</button>
      <button style={show !== "OPEN" ? pillOn : pill}
              onClick={() => setShow("DECIDED")}>Decided · {decided}</button>
      {children}
    </div>);
}

/* What a run cost and who asked for it, in one small line. */
function RunLine({ c, what }) {
  if (!c || c.status === "RUNNING") return null;
  return (
    <div style={{ ...small, marginTop: 6 }}>
      {c.status === "DONE" ? what : "Attempted"} by {c.started_by}
      {c.finished_at ? ` · ${when(c.finished_at)}` : ""}
      {c.rev_label ? ` · ${c.rev_label}` : ""}
      {c.scope ? ` · ${c.scope}` : ` · ${c.lines_read} lines`}
      {" "}· {c.model}
      {c.cost_usd ? ` · USD ${Number(c.cost_usd).toFixed(2)}` : ""}
      {c.steps?.length
        ? ` · ${c.steps.length} price lookup${c.steps.length === 1 ? "" : "s"}`
        : ""}
    </div>);
}

/* ---- points in the bill ------------------------------------------------- */

function Points({ d, flags, busy, post, onQueried }) {
  const [show, setShow] = useState("OPEN");
  const c = d.check;
  const running = c?.status === "RUNNING";
  const ccy = d.money.currency;
  const open = flags.filter((f) => f.status === "OPEN");
  const decided = flags.filter((f) => f.status !== "OPEN");
  const list = show === "OPEN" ? open : decided;
  const sum = (effect) => open.filter((f) => f.effect === effect
    && f.amount != null).reduce((n, f) => n + Number(f.amount), 0);
  return (
    <section>
      <p style={note}>
        Plain rules are read from the bill every time this tab opens. The
        reading goes through the whole bill: quantities that disagree with
        each other, work measured nowhere, rates out of line, a specification
        heavier than its use. It tests the bill against itself — it finds
        what disagrees, not which figure is right, and it does not measure
        drawings. Re-measure what it points at.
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
          Reading the bill… a long one takes a few minutes. The page updates
          by itself.</p>)}
      {c?.status === "FAILED" && (
        <p style={{ fontSize: 12.5, color: "#c0392b", margin: "8px 0 0" }}>
          The reading did not finish: {c.error}</p>)}
      <RunLine c={c} what="Read" />
      {c?.status === "DONE" && c.summary && (
        <p style={{ fontSize: 13, margin: "8px 0 0", maxWidth: 780 }}>
          {c.summary}</p>)}
      {c?.status === "DONE" && c.sound?.length > 0 && (
        <details style={{ marginTop: 6, fontSize: 12.5 }}>
          <summary style={{ cursor: "pointer", color: "var(--sp-navy)" }}>
            Tested and found to agree ({c.sound.length})</summary>
          <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
            {c.sound.map((s, i) => <li key={i}>{s}</li>)}
          </ul>
        </details>)}

      <div style={{ marginTop: 14 }}>
        <Pills show={show} setShow={setShow} open={open.length}
               decided={decided.length}>
          {show === "OPEN" && open.length > 0 && (
            <span style={{ fontSize: 12, color: "var(--muted)",
                           marginLeft: "auto" }}>
              Could lower the offer {ccy} {num(sum("SAVING"))} · at risk{" "}
              {ccy} {num(sum("RISK"))}{" "}
              <span title="Only the points that carry a figure. The figures are what rides on each point, not a saving that has been found.">
                ⓘ</span>
            </span>)}
        </Pills>
        {list.length === 0 && (
          <p style={{ fontSize: 13, color: "var(--muted)", margin: 0 }}>
            {show === "OPEN"
              ? (c?.status === "DONE"
                  ? "Nothing left to look at."
                  : "The rules find nothing on this bill. Read the bill for the cross-checks.")
              : "Nothing has been decided yet."}</p>)}
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          {list.map((f) => (
            <Flag key={f.id} f={f} ccy={ccy} can={d.can_decide} busy={busy}
                  post={post} onQueried={onQueried} />))}
        </div>
      </div>
    </section>);
}

/* One point: a single line until it is opened. */
function Flag({ f, ccy, can, busy, post, onQueried }) {
  const [opened, setOpened] = useState(false);
  return (
    <div style={{ ...cardStyle, opacity: f.status === "DISMISSED" ? .7 : 1 }}>
      <Head opened={opened} toggle={() => setOpened(!opened)}
            amount={f.amount} ccy={ccy} basis={f.amount_basis}>
        <Chip tone={EFFECT_TONE[f.effect] || "info"}>{f.effect_label}</Chip>
        <strong style={{ fontSize: 13 }}>{f.title}</strong>
        <span style={small}>
          {(f.boqs || []).length > 0 ? `${f.boqs.join(", ")} · ` : ""}
          {KIND[f.kind] || f.kind} ·{" "}
          {f.source === "RULE" ? "found by rule" : "from the reading"}</span>
      </Head>
      {opened && (
        <div style={{ marginTop: 6 }}>
          {f.source !== "RULE" && f.confidence && (
            <div style={{ ...small, marginBottom: 4 }}>
              {CONFIDENCE[f.confidence] || f.confidence}
              {f.amount != null && f.amount_basis ? ` · ${f.amount_basis}` : ""}
            </div>)}
          {f.working && (
            <p style={{ fontSize: 13, margin: "0 0 6px",
                        whiteSpace: "pre-wrap" }}>{f.working}</p>)}
          {f.settle && (
            <p style={{ fontSize: 12.5, margin: "0 0 6px" }}>
              <strong>To settle it:</strong> {f.settle}</p>)}
          <Lines lines={f.lines} />
          <Decided f={f} />
          <Decide f={f} can={can} busy={busy} post={post}
                  onQueried={onQueried} ask />
        </div>)}
    </div>);
}

const cardStyle = { border: "1px solid var(--line, #dfe5ea)", borderRadius: 8,
                    padding: "7px 12px" };

/* The always-visible line of a point: click to open it. */
function Head({ opened, toggle, amount, ccy, basis, children }) {
  return (
    <div role="button" tabIndex={0} onClick={toggle}
         onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") {
           e.preventDefault(); toggle(); } }}
         style={{ display: "flex", gap: 8, alignItems: "baseline",
                  flexWrap: "wrap", cursor: "pointer" }}
         aria-expanded={opened}>
      <span style={{ color: "var(--muted)", fontSize: 11, width: 10 }}>
        {opened ? "▾" : "▸"}</span>
      {children}
      {amount != null && (
        <span style={{ marginLeft: "auto", fontSize: 13, fontWeight: 600,
                       fontVariantNumeric: "tabular-nums",
                       whiteSpace: "nowrap" }} title={basis || undefined}>
          {ccy} {num(amount)}</span>)}
    </div>);
}

function Lines({ lines }) {
  const [all, setAll] = useState(false);
  const many = (lines || []).length > 4;
  const shown = many && !all ? lines.slice(0, 4) : (lines || []);
  if (!shown.length) return null;
  return (
    <>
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
      </table>
      {many && (
        <button style={{ ...pill, fontSize: 12, marginBottom: 6 }}
                onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${lines.length} lines`}</button>)}
    </>);
}

function Decided({ f }) {
  if (f.status === "OPEN") return null;
  return (
    <div style={{ fontSize: 12, color: "var(--muted)" }}>
      {f.status === "ACCEPTED" ? "Accepted" : "Dismissed"}
      {f.decided_by ? ` by ${f.decided_by}` : ""}
      {f.decided_at ? ` · ${String(f.decided_at).slice(0, 10)}` : ""}
      {f.note ? ` — ${f.note}` : ""}
      {f.query_ref ? ` · asked on ${f.query_ref}` : ""}
    </div>);
}

/* Accept, dismiss with a reason, put to the client, open again. */
function Decide({ f, can, busy, post, onQueried, ask, extra }) {
  const [mode, setMode] = useState(null);       // "dismiss" | "query"
  const [text, setText] = useState("");
  if (!can) return null;

  async function go() {
    if (mode === "query") {
      const r = await post(`flags/${f.id}/query`, { question: text });
      if (r) { setMode(null); onQueried?.(); }
    } else {
      const r = await post(`flags/${f.id}/dismiss`, { note: text });
      if (r) setMode(null);
    }
  }

  if (mode == null) {
    return (
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 6 }}>
        {f.status === "OPEN" && (
          <Btn disabled={busy} onClick={() => post(`flags/${f.id}/accept`)}
               title="Worth acting on — it stays on the list as accepted">
            Accept</Btn>)}
        {f.status === "OPEN" && (
          <Btn variant="secondary" disabled={busy}
               onClick={() => { setText(""); setMode("dismiss"); }}>
            Dismiss…</Btn>)}
        {ask && !f.query_ref && f.status !== "DISMISSED" && (
          <Btn variant="secondary" disabled={busy}
               onClick={() => { setText(f.question || ""); setMode("query"); }}>
            Ask the client…</Btn>)}
        {f.status !== "OPEN" && (
          <Btn variant="secondary" disabled={busy}
               onClick={() => post(`flags/${f.id}/reopen`)}>
            Open again</Btn>)}
        {extra}
      </div>);
  }
  return (
    <div style={{ marginTop: 6 }}>
      <textarea value={text} onChange={(e) => setText(e.target.value)}
                rows={mode === "query" ? 3 : 2}
                placeholder={mode === "query"
                  ? "The question, as the client should read it — nothing about our costs"
                  : "Why it does not apply (kept with it, and the next run is told)"}
                style={{ ...inputStyle, width: "100%",
                         boxSizing: "border-box", fontFamily: "inherit" }} />
      {mode === "query" && (
        <div style={small}>
          It goes on a query sheet under Queries (TQ), where you finish and
          issue it. Nothing is sent from here.</div>)}
      <div style={{ display: "flex", gap: 8, marginTop: 6 }}>
        <Btn disabled={busy || (mode === "query" && !text.trim())}
             onClick={go}>
          {mode === "query" ? "Add to a query sheet" : "Dismiss"}</Btn>
        <Btn variant="secondary" disabled={busy}
             onClick={() => setMode(null)}>Cancel</Btn>
      </div>
    </div>);
}

/* ---- alternatives -------------------------------------------------------- */

function Alternatives({ d, flags, busy, post, suggest, onGoVe }) {
  const [show, setShow] = useState("OPEN");
  const [priced, setPriced] = useState("all");      // all | priced | quote
  const a = d.alternatives || {};
  const scopes = a.scopes || [];
  const [scope, setScope] = useState("");
  const c = a.check;
  const running = c?.status === "RUNNING";
  const ccy = d.money.currency;
  const open = flags.filter((f) => f.status === "OPEN");
  const decided = flags.filter((f) => f.status !== "OPEN");
  const hasPrice = (f) => (f.alternatives || []).some((x) => x.priced);
  const list = (show === "OPEN" ? open : decided)
    .filter((f) => priced === "all"
      || (priced === "priced" ? hasPrice(f) : !hasPrice(f)))
    .sort((x, y) => Number(y.amount || 0) - Number(x.amount || 0));
  const chosen = scopes.find((s) => s.section === scope) || scopes[0];

  return (
    <section>
      <p style={note}>
        Claude names other materials, equipment, lighter specifications or
        methods for the lines that carry the money — what the client gives
        up for each, and what to check before it is offered. It gives no
        prices. Beside each, Planet shows what the company paid for it and
        offered for it before, and whether a client was offered it before.
        One with nothing on record needs a supplier quote before it can be
        offered. Dismissed lines are not suggested for again unless you ask
        for that line.
      </p>
      {d.can_decide && !running && scopes.length > 0 && (
        <div style={{ display: "flex", gap: 10, alignItems: "center",
                      flexWrap: "wrap" }}>
          <select value={chosen?.section ?? ""}
                  onChange={(e) => setScope(e.target.value)}
                  style={{ ...inputStyle, maxWidth: 420 }}>
            {scopes.map((s) => (
              <option key={s.section || "_top"} value={s.section}>
                {s.label} — {s.lines} line{s.lines === 1 ? "" : "s"}
              </option>))}
          </select>
          <Btn disabled={busy || !chosen}
               onClick={() => suggest({ section: chosen.section })}>
            Suggest alternatives</Btn>
          {chosen && (
            <span style={{ fontSize: 12, color: "var(--muted)" }}>
              about USD {chosen.approx_usd} on {a.model}</span>)}
        </div>)}
      {d.can_decide && !running && (
        <div style={{ ...small, marginTop: 4 }}>
          For one line, use Alternatives beside it under Where the money is
          {a.one_line_usd ? ` (about USD ${a.one_line_usd})` : ""}.</div>)}
      {d.can_decide && !running && d.exists && scopes.length === 0 && (
        <p style={{ fontSize: 12.5, color: "var(--muted)", margin: 0 }}>
          Every priced line has had its alternatives decided. Ask for one
          line again under Where the money is.</p>)}
      {running && (
        <p style={{ fontSize: 12.5, margin: "8px 0 0" }}>
          Working out alternatives for {c.scope}… this takes a minute or two.
          The page updates by itself.</p>)}
      {c?.status === "FAILED" && (
        <p style={{ fontSize: 12.5, color: "#c0392b", margin: "8px 0 0" }}>
          The run did not finish: {c.error}</p>)}
      <RunLine c={c} what="Suggested" />
      {c?.status === "DONE" && c.summary && (
        <p style={{ fontSize: 13, margin: "6px 0 0" }}>{c.summary}</p>)}

      <div style={{ marginTop: 14 }}>
        <Pills show={show} setShow={setShow} open={open.length}
               decided={decided.length}>
          <span style={{ marginLeft: "auto", display: "flex", gap: 6 }}>
            {[["all", "All"], ["priced", "Price on record"],
              ["quote", "Needs a quote"]].map(([k, label]) => (
              <button key={k} style={priced === k ? pillOn : pill}
                      onClick={() => setPriced(k)}>{label}</button>))}
          </span>
        </Pills>
        {list.length === 0 && (
          <p style={{ fontSize: 13, color: "var(--muted)", margin: 0 }}>
            {flags.length === 0
              ? "No alternatives yet. Choose the lines above and ask for them."
              : show === "OPEN" ? "Nothing here to look at."
              : "Nothing has been decided yet."}</p>)}
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          {list.map((f) => (
            <AltLine key={f.id} f={f} ccy={ccy} can={d.can_decide}
                     busy={busy} post={post} suggest={suggest}
                     onGoVe={onGoVe} running={running} />))}
        </div>
      </div>
    </section>);
}

/* One bill line and its alternatives: a single line until opened. */
function AltLine({ f, ccy, can, busy, post, suggest, onGoVe, running }) {
  const [opened, setOpened] = useState(false);
  const line = (f.lines || [])[0] || {};
  const alts = f.alternatives || [];
  const nPriced = alts.filter((x) => x.priced).length;
  return (
    <div style={{ ...cardStyle, opacity: f.status === "DISMISSED" ? .7 : 1 }}>
      <Head opened={opened} toggle={() => setOpened(!opened)}
            amount={f.amount} ccy={ccy} basis={f.amount_basis}>
        <span style={{ fontFamily: "var(--font-mono)", fontSize: 12.5 }}>
          {line.item_code || "—"}</span>
        <strong style={{ fontSize: 13 }}>{f.title}</strong>
        <span style={small}>
          {(f.boqs || []).length > 0 ? `${f.boqs.join(", ")} · ` : ""}
          {alts.length} alternative{alts.length === 1 ? "" : "s"} ·{" "}
          {nPriced ? `${nPriced} with a price on record` : "each needs a quote"}
        </span>
      </Head>
      {opened && (
        <div style={{ marginTop: 6 }}>
          <div style={{ ...small, marginBottom: 6 }}>
            {qty(line.qty)} {line.unit} at {num(line.rate)} · {line.section}
          </div>
          {f.working && (
            <p style={{ fontSize: 13, margin: "0 0 8px" }}>{f.working}</p>)}
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {alts.map((x, n) => <Alt key={n} x={x} />)}
          </div>
          <Decided f={f} />
          <Decide f={f} can={can} busy={busy} post={post}
                  extra={<>
                    {!running && (
                      <Btn variant="secondary" disabled={busy}
                           onClick={() => suggest({ item_id: line.id })}
                           title="Ask again for this line alone">
                        Suggest again</Btn>)}
                    {onGoVe && f.status !== "DISMISSED" && (
                      <Btn variant="secondary" onClick={onGoVe}
                           title="An alternative is offered as an option on the Value engineering tab, under From the bill check">
                        Work one as an option →</Btn>)}
                  </>} />
        </div>)}
    </div>);
}

function Alt({ x }) {
  return (
    <div style={{ borderLeft: "3px solid var(--sky-soft, #cfe6f3)",
                  padding: "2px 0 2px 10px" }}>
      <div style={{ display: "flex", gap: 8, alignItems: "baseline",
                    flexWrap: "wrap" }}>
        <strong style={{ fontSize: 13 }}>{x.name}</strong>
        <span style={small}>{ALT_KIND[x.kind] || x.kind} ·{" "}
          {DIRECTION[x.cost_direction] || ""}</span>
        <span style={{ marginLeft: "auto" }}>
          <Chip tone={x.priced ? "ok" : "warn"}>
            {x.priced ? "Price on record" : "Needs a quote"}</Chip></span>
      </div>
      {x.change && <p style={{ fontSize: 13, margin: "3px 0" }}>{x.change}</p>}
      {x.gives_up && (
        <p style={{ fontSize: 12.5, margin: "0 0 3px" }}>
          <strong>The client gives up:</strong> {x.gives_up}</p>)}
      {x.check && (
        <p style={{ fontSize: 12.5, margin: "0 0 3px" }}>
          <strong>Check before offering:</strong> {x.check}</p>)}
      {x.new_description && (
        <p style={{ ...small, margin: "0 0 3px" }}>
          The bill line would read: {x.new_description}</p>)}
      <Evidence x={x} />
    </div>);
}

function Evidence({ x }) {
  const p = x.purchases || [];
  const o = x.offers || [];
  const b = x.before || [];
  if (!p.length && !o.length && !b.length) {
    return (
      <p style={{ ...small, margin: "2px 0 0" }}>
        Nothing on record for “{x.search || x.name}” — ask a supplier for a
        quote and file it under Supplier quotes.</p>);
  }
  const t = { borderCollapse: "collapse", fontSize: 12, width: "100%",
              margin: "3px 0" };
  return (
    <div style={{ overflowX: "auto" }}>
      {p.length > 0 && (
        <table style={t}>
          <thead><tr>
            <th style={th}>Paid before · “{x.search}”</th>
            <th style={{ ...th, textAlign: "right" }}>Price</th>
            <th style={th}>Supplier</th><th style={th}>Date</th>
          </tr></thead>
          <tbody>{p.map((r, i) => (
            <tr key={i}>
              <td style={td}>{r.what}</td>
              <td style={right}>{r.currency} {num(r.price)} / {r.unit || "unit"}
                {r.landed_mvr ? <div style={small}>landed MVR {num(r.landed_mvr)}</div>
                  : null}</td>
              <td style={td}>{r.supplier}</td>
              <td style={{ ...td, whiteSpace: "nowrap" }}>{r.date}</td>
            </tr>))}</tbody>
        </table>)}
      {o.length > 0 && (
        <table style={t}>
          <thead><tr>
            <th style={th}>Offered before</th>
            <th style={{ ...th, textAlign: "right" }}>Rate</th>
            <th style={th}>Where</th>
          </tr></thead>
          <tbody>{o.map((r, i) => (
            <tr key={i}>
              <td style={td}>{r.what}</td>
              <td style={right}>{r.currency} {num(r.rate)} / {r.unit || "unit"}</td>
              <td style={td}>{r.where}</td>
            </tr>))}</tbody>
        </table>)}
      {b.length > 0 && (
        <div style={{ fontSize: 12, marginTop: 2 }}>
          <strong>Offered to a client before:</strong>{" "}
          {b.map((r) => `${r.title} on ${r.tender_ref} (${r.client}) — ${r.outcome.toLowerCase()}`)
            .join("; ")}</div>)}
    </div>);
}

/* ---- where the money is --------------------------------------------------- */

function Money({ d, boq, busy, suggest }) {
  const ccy = d.money.currency;
  const can = d.can_decide
    && d.alternatives?.check?.status !== "RUNNING";
  const boqs = d.money.boqs || [];
  const top = d.money.top.filter((r) => !boq || r.boq === boq);
  const bills = d.money.bills.filter((b) => !boq || b.boq === boq);
  return (
    <section>
      <p style={note}>
        {d.money.top.length} of {d.money.priced_lines} priced lines carry{" "}
        {d.money.top_share}% of the bill ({ccy} {num(d.money.total)}). A
        saving worth offering is found here first.
        {boq ? ` Showing the ${top.length} of them in ${boq}.` : ""}</p>
      {boqs.length > 1 && (
        <table style={{ borderCollapse: "collapse", fontSize: 12.5,
                        margin: "0 0 10px" }}>
          <tbody>
            {boqs.map((b) => (
              <tr key={b.name} style={{ fontWeight: boq === b.name ? 700 : 400 }}>
                <td style={td}>{b.name}</td>
                <td style={{ ...right, color: "var(--muted)" }}>
                  {b.lines} lines</td>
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
        </table>)}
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
            {can && <th style={th} />}
          </tr></thead>
          <tbody>
            {top.map((r) => (
              <tr key={r.id}>
                <td style={{ ...td, fontFamily: "var(--font-mono)",
                             whiteSpace: "nowrap" }}>
                  {r.item_code || "—"}</td>
                <td style={td}>{r.description}
                  <div style={{ fontSize: 11, color: "var(--muted)" }}>
                    {r.boq ? `${r.boq} · ` : ""}{r.section}</div></td>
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
                {can && (
                  <td style={{ ...td, whiteSpace: "nowrap" }}>
                    <button style={{ ...pill, fontSize: 12 }} disabled={busy}
                            title="Suggest alternatives for this line alone"
                            onClick={() => suggest({ item_id: r.id })}>
                      Alternatives</button></td>)}
              </tr>))}
          </tbody>
        </table>
      </div>
      <details style={{ marginTop: 10, fontSize: 12.5 }}>
        <summary style={{ cursor: "pointer", color: "var(--sp-navy)" }}>
          By bill ({bills.length})</summary>
        <table style={{ borderCollapse: "collapse", fontSize: 12.5,
                        marginTop: 6 }}>
          <tbody>
            {bills.map((b) => (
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
    </section>);
}
