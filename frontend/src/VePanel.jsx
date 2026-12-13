import { useEffect, useRef, useState } from "react";
import { api, apiUpload } from "./api.js";
import { Btn, Chip, ghostButton, inputStyle, td, th } from "./ui.jsx";

/* Value engineering on an offer (owner 2026-12-03).
 *
 * A client comes back on an issued offer for a cheaper one. A ROUND opens the
 * next revision and carries the options — VE-01, VE-02… — each a change to
 * named lines of the bill, with the saving to the client, what the client
 * gives up, and where the new figure comes from. Options marked "included"
 * are written on the bill and are in the revision's price; the others are
 * offered for the client to choose. Their answer is recorded here, and the
 * accepted options go on the bill in one final revision.
 *
 * The client's side is rates and amounts. Cost and margin are worked beside
 * them for the house and never print.
 */

const KINDS = [["MATERIAL", "Alternative material"], ["SPEC", "Specification"],
               ["METHOD", "Method of work"],
               ["REMEASURE", "Quantity re-measured"], ["SCOPE", "Scope"],
               ["COMMERCIAL", "Commercial"], ["OTHER", "Other"]];
const FLAG_KIND = { QUANTITY: "REMEASURE", SPEC: "SPEC", SCOPE: "SCOPE",
                    RATE: "COMMERCIAL" };
const PHASE = { PROPOSAL: ["Proposal being worked", "info"],
                DECISIONS: ["With the client", "warn"],
                FINAL: ["Final offer being put together", "info"],
                CLOSED: ["Final offer issued", "ok"] };

const num = (v, dp = 2) => (v == null || v === "" ? "—"
  : Number(v).toLocaleString(undefined,
      { minimumFractionDigits: dp, maximumFractionDigits: dp }));
const qty = (v) => (v == null || v === "" ? "—"
  : Number(v).toLocaleString(undefined, { maximumFractionDigits: 3 }));
const neg = (v) => `(${num(v)})`;
const day = (v) => (v ? String(v).slice(0, 10) : "");
const r3 = (v) => Math.round(v * 1000) / 1000;

const h = { margin: "0 0 6px", fontSize: 13.5, color: "var(--sp-navy)" };
const right = { ...td, textAlign: "right", fontVariantNumeric: "tabular-nums",
                whiteSpace: "nowrap" };
const small = { fontSize: 12, color: "var(--muted)" };
const box = { border: "1px solid var(--line, #dfe5ea)", borderRadius: 8,
              padding: "10px 12px" };
const lab = { fontSize: 11.5, color: "var(--muted)", display: "block",
              marginBottom: 2 };
const area = { ...inputStyle, width: "100%", boxSizing: "border-box",
               fontFamily: "inherit" };

/* The rate a new cost gives when none is typed: the line keeps its markup. */
function follow(was, cost, costK, rateK, mK) {
  const wc = was[costK], wr = was[rateK], wm = was[mK];
  if (cost === "" || cost == null || Number(cost) === Number(wc)) return wr;
  if (wm != null) return r3(Number(cost) * (1 + Number(wm) / 100));
  if (Number(wc) && wr != null) return r3(Number(cost) * Number(wr) / Number(wc));
  return wr;
}

export default function VePanel({ tenderId, onChanged }) {
  const [d, setD] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState(null);     // the option being written

  const load = () => api(`/tenders/${tenderId}/ve`).then(setD)
    .catch((e) => setErr(e.message));
  useEffect(() => { load(); }, [tenderId]);   // eslint-disable-line react-hooks/exhaustive-deps

  async function send(path, body, method = "POST") {
    setBusy(true); setErr(null);
    try {
      const r = await api(`/tenders/${tenderId}/ve${path}`, { method, body });
      setD(r); onChanged?.();
      return r;
    } catch (e) { setErr(e.message); return null; }
    finally { setBusy(false); }
  }

  if (!d) {
    return err ? <p style={{ color: "#c0392b", fontSize: 13 }}>{err}</p> : null;
  }
  const cur = d.rounds[0];
  const older = d.rounds.slice(1);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {err && <div style={{ color: "#c0392b", fontSize: 12.5 }}>{err}</div>}

      <section>
        <h4 style={h}>Value engineering</h4>
        <p style={{ ...small, fontSize: 12.5, margin: 0, maxWidth: 780 }}>
          When a client comes back on an offer for a cheaper one, the work is
          done here as options: each changes named lines of the bill and
          carries its saving, what the client gives up for it and where the
          new figure comes from. Options you include are in the revised
          price; the rest are offered for the client to choose. Every new
          cost rests on a supplier quote, a past purchase or a re-measure —
          say which on the option.
        </p>
      </section>

      {(!cur || (cur.phase !== "PROPOSAL" && cur.phase !== "FINAL")) && (
        <OpenRound d={d} busy={busy} send={send} again={!!cur} />)}

      {cur && (
        <Round r={cur} d={d} busy={busy} send={send} draft={draft}
               setDraft={setDraft} tenderId={tenderId} setD={setD}
               setErr={setErr} onChanged={onChanged} />)}

      {older.length > 0 && (
        <details>
          <summary style={{ cursor: "pointer", color: "var(--sp-navy)",
                            fontSize: 13 }}>
            Earlier rounds ({older.length})</summary>
          <div style={{ display: "flex", flexDirection: "column", gap: 14,
                        marginTop: 8 }}>
            {older.map((r) => (
              <Round key={r.id} r={r} d={{ ...d, can_manage: false }}
                     busy={busy} send={send} tenderId={tenderId} past />))}
          </div>
        </details>)}

      <Library onUse={cur?.editable && d.can_manage ? (o) => setDraft({
        id: null, title: o.title, kind: o.kind, mode: "CHOICE",
        description: o.description || "", implication: o.implication || "",
        evidence: "", quote_id: "", lines: [] }) : null} />
    </div>
  );
}

/* ---- opening a round ---------------------------------------------------- */

function OpenRound({ d, busy, send, again }) {
  const [f, setF] = useState({ requested_on: "", client_ref: "",
                               target_saving: "", note: "" });
  const [open, setOpen] = useState(false);
  if (!d.can_manage) {
    return again ? null : (
      <p style={{ fontSize: 13, color: "var(--muted)", margin: 0 }}>
        No value engineering has been worked on this offer.</p>);
  }
  if (!d.can_open) {
    return again ? null
      : <p style={{ fontSize: 13, margin: 0 }}>{d.why_not}</p>;
  }
  if (!open) {
    return (
      <div>
        <Btn disabled={busy} onClick={() => setOpen(true)}>
          {again ? "Open another round" : "Open a value engineering round"}
        </Btn>
        <span style={{ ...small, marginLeft: 10 }}>
          It opens the next revision of the offer. The bill and the price
          stay as they are until you add options.</span>
      </div>);
  }
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  return (
    <div style={{ ...box, maxWidth: 720 }}>
      <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
        <label>
          <span style={lab}>Client asked on</span>
          <input type="date" value={f.requested_on} onChange={set("requested_on")}
                 style={inputStyle} /></label>
        <label>
          <span style={lab}>Their reference</span>
          <input value={f.client_ref} onChange={set("client_ref")}
                 style={{ ...inputStyle, width: 170 }} /></label>
        <label>
          <span style={lab}>Saving asked for ({d.currency}), if they named one</span>
          <input type="number" value={f.target_saving}
                 onChange={set("target_saving")}
                 style={{ ...inputStyle, width: 170 }} /></label>
      </div>
      <label style={{ display: "block", marginTop: 8 }}>
        <span style={lab}>What they asked for</span>
        <textarea rows={2} value={f.note} onChange={set("note")}
                  style={area} /></label>
      <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
        <Btn disabled={busy} onClick={() => send("/open", f)}>Open the round</Btn>
        <Btn variant="secondary" disabled={busy}
             onClick={() => setOpen(false)}>Cancel</Btn>
      </div>
    </div>);
}

/* ---- one round ---------------------------------------------------------- */

function Round({ r, d, busy, send, draft, setDraft, tenderId, setD, setErr,
                 onChanged, past }) {
  const can = d.can_manage && !past;
  const [label, tone] = PHASE[r.phase] || [r.phase, "info"];
  const live = r.options.filter((o) => o.status === "LIVE");
  const dropped = r.options.filter((o) => o.status !== "LIVE");
  const base = `/rounds/${r.id}`;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div style={{ display: "flex", gap: 10, alignItems: "baseline",
                    flexWrap: "wrap" }}>
        <strong style={{ fontSize: 14 }}>Round {r.number}</strong>
        <span style={{ fontSize: 13 }}>
          on offer {r.base_rev} → proposal {r.revision}
          {r.final_revision ? ` → final offer ${r.final_revision}` : ""}</span>
        <Chip tone={tone}>{label}</Chip>
        <span style={small}>
          {[r.requested_on && `asked ${day(r.requested_on)}`,
            r.client_ref && `their ref ${r.client_ref}`,
            r.target_saving != null
              && `asked to save ${d.currency} ${num(r.target_saving)}`]
            .filter(Boolean).join(" · ")}</span>
      </div>
      {r.note && <p style={{ fontSize: 13, margin: 0 }}>{r.note}</p>}

      <Money r={r} d={d} />
      <Next r={r} d={d} can={can} />

      {can && r.editable && !draft && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                      alignItems: "center" }}>
          <Btn disabled={busy} onClick={() => setDraft(blank())}>
            Add an option</Btn>
          <RoundDetails r={r} d={d} busy={busy} send={send} />
        </div>)}

      {can && r.editable && !draft && (d.flags || []).length > 0 && (
        <div style={{ ...box, background: "#fbfcfd" }}>
          <div style={{ fontSize: 12.5, fontWeight: 600, marginBottom: 4 }}>
            From the bill check — points that could lower the offer</div>
          {d.flags.map((f) => (
            <div key={`${f.id}-${f.title}`}
                 style={{ display: "flex", gap: 8, fontSize: 12.5,
                          alignItems: "baseline", padding: "2px 0" }}>
              {f.alt ? (
                <span style={{ flex: 1 }}>
                  <span style={small}>Alternative for {f.line || "a line"}: </span>
                  {f.title}
                  <span style={small}> · {f.line_title}
                    {f.priced ? " · price on record" : " · needs a quote"}</span>
                </span>
              ) : (
              <span style={{ flex: 1 }}>{f.title}
                {f.amount != null && (
                  <span style={small}> · {d.currency} {num(f.amount)} rides
                    on it</span>)}</span>)}
              <button style={{ ...ghostButton, padding: "1px 10px",
                               fontSize: 12 }}
                      onClick={() => setDraft(fromFlag(f, d))}>
                Work it as an option</button>
            </div>))}
        </div>)}

      {draft && can && r.editable && (
        <Editor draft={draft} setDraft={setDraft} r={r} d={d} busy={busy}
                send={send} />)}

      {live.length === 0 && !draft && (
        <p style={{ fontSize: 13, color: "var(--muted)", margin: 0 }}>
          No option yet. Start from the Bill check's focus list, from a
          supplier's alternative quote, or from what a client accepted
          before (below).</p>)}

      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        {live.map((o) => (
          <Option key={o.id} o={o} r={r} d={d} can={can} busy={busy}
                  send={send} base={base} editing={draft?.id === o.id}
                  onEdit={() => setDraft(fromOption(o))} />))}
      </div>

      {(r.phase !== "PROPOSAL") && (
        <Answer r={r} d={d} can={can} busy={busy} send={send}
                tenderId={tenderId} setD={setD} setErr={setErr}
                onChanged={onChanged} />)}

      {dropped.length > 0 && (
        <details>
          <summary style={{ cursor: "pointer", fontSize: 12.5,
                            color: "var(--sp-navy)" }}>
            Dropped ({dropped.length})</summary>
          <div style={{ display: "flex", flexDirection: "column", gap: 8,
                        marginTop: 6 }}>
            {dropped.map((o) => (
              <Option key={o.id} o={o} r={r} d={d} can={can} busy={busy}
                      send={send} base={base} />))}
          </div>
        </details>)}
    </div>
  );
}

/* The two statements: how the price came down (what the client is shown),
 * and what it does to the margin (the house's, never printed). */
function Money({ r, d }) {
  const c = r.recon, hs = r.house, ccy = d.currency;
  const names = (xs) => (xs?.length ? ` (${xs.join(", ")})` : "");
  const rows = [[`Offer ${c.base_rev} as issued`, num(c.base_total)]];
  if (Number(c.included)) {
    rows.push([`Less: included in the price${names(c.included_labels)}`,
               neg(c.included)]);
  }
  if (c.final && Number(c.accepted)) {
    rows.push([`Less: accepted by the client${names(c.accepted_labels)}`,
               neg(c.accepted)]);
  }
  if (Number(c.awarded)) {
    // BOQs of that offer the client has since awarded on their own
    rows.push(["Less: BOQs awarded since, now on their projects",
               neg(c.awarded)]);
  }
  if (Number(c.other)) {
    rows.push(["Other changes to the bill", Number(c.other) < 0
      ? neg(-Number(c.other)) : num(c.other)]);
  }
  rows.push([`${c.final ? "Final offer" : "This offer"} `
             + `${r.final_revision || r.revision} — the bill now`,
             num(c.total_now), true]);
  if (!c.final && Number(c.offered)) {
    rows.push([`Offered for the client's choice${names(c.offered_labels)}`,
               neg(c.offered)]);
    rows.push(["If every option is accepted", num(c.if_all), true]);
  }
  const target = c.target_saving != null ? Number(c.target_saving) : null;
  const possible = Number(c.achieved) + (c.final ? 0 : Number(c.offered));
  const cols = hs ? [["Before the round", hs.before], ["As the bill stands", hs.now],
                     ...(hs.if_all ? [["If all are accepted", hs.if_all]] : [])]
    : [];
  return (
    <div style={{ display: "flex", gap: 14, flexWrap: "wrap",
                  alignItems: "flex-start" }}>
      <div style={{ ...box, flex: "1 1 340px" }}>
        <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 4 }}>
          How the price comes down
          <span style={{ ...small, fontWeight: 400 }}> · {ccy}, on the
            bill's totals — before discount, provisional sums and GST</span>
        </div>
        <table style={{ borderCollapse: "collapse", fontSize: 13,
                        width: "100%" }}>
          <tbody>
            {rows.map(([k, v, strong]) => (
              <tr key={k}>
                <td style={{ ...td, fontWeight: strong ? 700 : 400 }}>{k}</td>
                <td style={{ ...right, fontWeight: strong ? 700 : 400 }}>{v}</td>
              </tr>))}
          </tbody>
        </table>
        {target != null && target > 0 && (
          <div style={{ fontSize: 12, marginTop: 6,
                        color: possible >= target ? "#1a7f37" : "#8a6d00" }}>
            Asked to save {ccy} {num(target)} — in the price so far{" "}
            {num(c.achieved)}
            {!c.final && Number(c.offered) > 0
              ? `, ${num(possible)} if every option is taken` : ""}.</div>)}
        {(r.by_boq || []).length > 0 && (
          <div style={{ fontSize: 12, marginTop: 6 }}>
            <span style={small}>Savings by BOQ: </span>
            {r.by_boq.map((b, i) => (
              <span key={b.boq} title={`Options ${b.options.join(", ")}`}>
                {i > 0 && " · "}<strong>{b.boq}</strong> {num(b.saving)}
              </span>))}
          </div>)}
        {Number(c.other) !== 0 && (
          <div style={{ fontSize: 12, marginTop: 6, color: "#8a6d00" }}>
            The bill has moved by more than the options account for. Either
            it was edited directly, or a line under an option was changed
            on the bill itself.</div>)}
      </div>
      {hs && (
        <div style={{ ...box, flex: "1 1 340px", background: "#fbfcfd" }}>
          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 4 }}>
            What it does to the margin
            <span style={{ ...small, fontWeight: 400 }}> · {hs.currency} ·
              internal, never printed</span>
            {hs.costed_lines < hs.priced_lines && (
              <span style={{ marginLeft: 6 }}>
                <Chip tone="warn">{hs.costed_lines} of {hs.priced_lines} lines
                  costed</Chip></span>)}
          </div>
          <table style={{ borderCollapse: "collapse", fontSize: 13,
                          width: "100%" }}>
            <thead><tr>
              <th style={th} />
              {cols.map(([k]) => (
                <th key={k} style={{ ...th, textAlign: "right" }}>{k}</th>))}
            </tr></thead>
            <tbody>
              {[["Price", "price"], ["Cost", "cost"], ["Margin", "margin"]]
                .map(([k, f]) => (
                  <tr key={f}>
                    <td style={td}>{k}</td>
                    {cols.map(([n, s]) => (
                      <td key={n} style={right}>{num(s[f])}</td>))}
                  </tr>))}
              <tr>
                <td style={{ ...td, fontWeight: 700 }}>Margin on price</td>
                {cols.map(([n, s]) => (
                  <td key={n} style={{ ...right, fontWeight: 700 }}>
                    {s.margin_percent == null ? "—"
                      : `${Number(s.margin_percent).toFixed(1)}%`}</td>))}
              </tr>
            </tbody>
          </table>
        </div>)}
    </div>
  );
}

/* What happens next, said plainly for the stage the round is at. */
function Next({ r, d, can }) {
  const total = `${d.currency} ${num(r.recon.total_now)}`;
  let text = null;
  if (r.phase === "PROPOSAL") {
    text = r.editable
      ? (can ? `When the options are ready, send ${r.revision} for approval on the Offer tab at ${total} — the bill's total with the included options. The draft pack there already prints the options.`
             : "The options are being worked.")
      : `${r.revision} is with the approvers. The options are fixed while it is; if it comes back for rework they open again.`;
  } else if (r.phase === "FINAL") {
    text = r.decidable
      ? `${r.final_revision} carries what the client accepted. Send it for approval on the Offer tab at ${total}. The approvers are shown that the options were already approved on ${r.revision}.`
      : `${r.final_revision} is with the approvers.`;
  } else if (r.phase === "CLOSED") {
    text = `The final offer ${r.final_revision} went to the client on ${day(r.final_issued)}.`;
  }
  return text ? (
    <p style={{ fontSize: 12.5, margin: 0, padding: "6px 10px",
                background: "#f3f7fa", borderRadius: 6 }}>{text}</p>) : null;
}

function RoundDetails({ r, d, busy, send }) {
  const [open, setOpen] = useState(false);
  const [f, setF] = useState(null);
  if (!open) {
    return (
      <button style={{ ...ghostButton, padding: "3px 12px", fontSize: 12.5 }}
              onClick={() => { setF({
                requested_on: r.requested_on || "",
                client_ref: r.client_ref || "",
                target_saving: r.target_saving ?? "", note: r.note || "",
                conditions: r.conditions || "" }); setOpen(true); }}>
        Round details and conditions</button>);
  }
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  return (
    <div style={{ ...box, flexBasis: "100%" }}>
      <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
        <label><span style={lab}>Client asked on</span>
          <input type="date" value={f.requested_on}
                 onChange={set("requested_on")} style={inputStyle} /></label>
        <label><span style={lab}>Their reference</span>
          <input value={f.client_ref} onChange={set("client_ref")}
                 style={{ ...inputStyle, width: 170 }} /></label>
        <label><span style={lab}>Saving asked for ({d.currency})</span>
          <input type="number" value={f.target_saving}
                 onChange={set("target_saving")}
                 style={{ ...inputStyle, width: 150 }} /></label>
      </div>
      <label style={{ display: "block", marginTop: 8 }}>
        <span style={lab}>What they asked for</span>
        <textarea rows={2} value={f.note} onChange={set("note")}
                  style={area} /></label>
      <label style={{ display: "block", marginTop: 8 }}>
        <span style={lab}>Conditions of the options — printed on the
          proposal, one to a line</span>
        <textarea rows={4} value={f.conditions} onChange={set("conditions")}
                  style={area} /></label>
      <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
        <Btn disabled={busy} onClick={async () => {
          if (await send(`/rounds/${r.id}`, f, "PATCH")) setOpen(false); }}>
          Save</Btn>
        <Btn variant="secondary" disabled={busy}
             onClick={() => setOpen(false)}>Cancel</Btn>
      </div>
    </div>);
}

/* ---- one option --------------------------------------------------------- */

function Option({ o, r, d, can, busy, send, base, editing, onEdit }) {
  const [mode, setMode] = useState(null);         // "drop" | "decide"
  const [text, setText] = useState("");
  const ccy = d.currency;
  const live = o.status === "LIVE";
  const path = `${base}/options/${o.id}`;
  if (editing) return null;
  const decided = o.mode === "CHOICE" && o.decision !== "PENDING";

  return (
    <div style={{ ...box, opacity: live ? 1 : .7 }}>
      <div style={{ display: "flex", gap: 8, alignItems: "baseline",
                    flexWrap: "wrap" }}>
        <strong style={{ fontFamily: "var(--font-mono)", fontSize: 13 }}>
          {o.label}</strong>
        <strong style={{ fontSize: 13.5 }}>{o.title}</strong>
        <span style={small}>{o.kind_label}
          {(o.boqs || []).length > 0 ? ` · ${o.boqs.join(", ")}` : ""}</span>
        {live && (o.mode === "INCLUDED"
          ? <Chip tone="ok">Included in the price</Chip>
          : o.decision === "ACCEPTED" ? <Chip tone="ok">Accepted by the client</Chip>
          : o.decision === "DECLINED" ? <Chip tone="alert">Declined by the client</Chip>
          : <Chip tone="warn">For the client to choose</Chip>)}
        {!live && <Chip tone="info">Dropped</Chip>}
        <span style={{ marginLeft: "auto", fontSize: 13.5, fontWeight: 700,
                       fontVariantNumeric: "tabular-nums",
                       whiteSpace: "nowrap" }}>
          saves {ccy} {num(o.saving)}</span>
      </div>

      {o.description && (
        <p style={{ fontSize: 13, margin: "6px 0 0", whiteSpace: "pre-wrap" }}>
          {o.description}</p>)}
      {o.implication && (
        <p style={{ fontSize: 12.5, margin: "4px 0 0" }}>
          <strong>What the client gives up:</strong> {o.implication}</p>)}

      {o.lines.length > 0 && (
        <div style={{ overflowX: "auto", marginTop: 6 }}>
          <table style={{ borderCollapse: "collapse", fontSize: 12.5,
                          width: "100%" }}>
            <thead><tr>
              <th style={th}>Item</th><th style={th}>Description</th>
              <th style={{ ...th, textAlign: "right" }}>Qty</th>
              <th style={{ ...th, textAlign: "right" }}>Rate</th>
              <th style={{ ...th, textAlign: "right" }}>Amount</th>
              <th style={{ ...th, textAlign: "right" }}>Saving</th>
            </tr></thead>
            <tbody>
              {o.lines.map((l) => (
                <tr key={l.id}>
                  <td style={{ ...td, fontFamily: "var(--font-mono)",
                               whiteSpace: "nowrap" }}>{l.item_code || "—"}</td>
                  <td style={td}>{l.was.description}
                    {l.boq && (o.boqs || []).length > 0 && (d.boqs || []).length > 1
                      && <span style={small}> · {l.boq}</span>}
                    {l.now.description !== l.was.description && (
                      <div style={{ color: "var(--sp-navy)" }}>
                        → {l.now.description}</div>)}
                    {!l.on_bill && (
                      <div style={{ color: "#c0392b", fontSize: 11.5 }}>
                        no longer on the bill</div>)}
                    {l.in_step === false && (
                      <div style={{ color: "#8a6d00", fontSize: 11.5 }}>
                        changed on the bill itself since</div>)}
                  </td>
                  <td style={right}><Was a={qty(l.was.qty)} b={qty(l.now.qty)} />
                    {" "}{l.now.unit}</td>
                  <td style={right}>
                    <Was a={num(l.was.rate)}
                         b={l.now.price_note ? l.now.price_note_label
                           : num(l.now.rate)} /></td>
                  <td style={right}>
                    <Was a={num(l.was.amount)} b={num(l.now.amount)} /></td>
                  <td style={{ ...right, fontWeight: 600 }}>{num(l.saving)}</td>
                </tr>))}
            </tbody>
          </table>
        </div>)}

      <div style={{ ...small, marginTop: 6 }}>
        <strong>Where the figures come from:</strong>{" "}
        {o.evidence || (o.quote ? "" : "— not said yet")}
        {o.quote && (
          <> {o.evidence ? "· " : ""}supplier quote {o.quote.supplier}
            {o.quote.reference ? ` (${o.quote.reference})` : ""}</>)}
        {o.cost_saving != null && (
          <> · cost down {d.bill_currency} {num(o.cost_saving)}, margin given
            up {d.bill_currency} {num(o.margin_given)}</>)}
      </div>

      {live && o.problems.length > 0 && r.phase === "PROPOSAL" && (
        <div style={{ fontSize: 12, color: "#8a6d00", marginTop: 4 }}>
          Before it can go for approval: {o.problems.join("; ")}.</div>)}
      {!live && o.drop_reason && (
        <div style={{ ...small, marginTop: 4 }}>Dropped — {o.drop_reason}</div>)}
      {decided && (
        <div style={{ ...small, marginTop: 4 }}>
          {o.decision_label} {day(o.decided_on)}
          {o.decided_by ? ` · recorded by ${o.decided_by}` : ""}
          {o.decision_note ? ` — ${o.decision_note}` : ""}</div>)}

      {can && mode == null && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                      marginTop: 8 }}>
          {live && r.editable && (
            <>
              <Btn variant="secondary" disabled={busy} onClick={onEdit}>
                Edit</Btn>
              <Btn variant="secondary" disabled={busy}
                   title={o.mode === "INCLUDED"
                     ? "Take it out of the price and offer it for the client to choose"
                     : "Write it on the bill — it becomes part of this revision's price"}
                   onClick={() => send(`${path}/save`, {
                     mode: o.mode === "INCLUDED" ? "CHOICE" : "INCLUDED" })}>
                {o.mode === "INCLUDED" ? "Leave it to the client"
                  : "Include in the price"}</Btn>
              <Btn variant="secondary" disabled={busy}
                   onClick={() => { setText(""); setMode("drop"); }}>
                Drop…</Btn>
            </>)}
          {!live && r.editable && (
            <Btn variant="secondary" disabled={busy}
                 onClick={() => send(`${path}/restore`, {})}>Put back</Btn>)}
          {live && r.decidable && o.mode === "CHOICE" && (
            <>
              {o.decision !== "ACCEPTED" && (
                <Btn disabled={busy} onClick={() => {
                  setText(o.decision_note || ""); setMode("ACCEPTED"); }}>
                  Client accepted…</Btn>)}
              {o.decision !== "DECLINED" && (
                <Btn variant="secondary" disabled={busy} onClick={() => {
                  setText(o.decision_note || ""); setMode("DECLINED"); }}>
                  Client declined…</Btn>)}
              {o.decision !== "PENDING" && (
                <Btn variant="secondary" disabled={busy}
                     onClick={() => send(`${path}/decide`,
                                         { decision: "PENDING" })}>
                  Not answered yet</Btn>)}
            </>)}
        </div>)}

      {can && mode != null && (
        <div style={{ marginTop: 8 }}>
          <textarea rows={2} value={text} style={area}
                    onChange={(e) => setText(e.target.value)}
                    placeholder={mode === "drop"
                      ? "Why it is dropped (kept with the option)"
                      : "Anything they said with it — a condition, a clause of their letter (optional)"} />
          <div style={{ display: "flex", gap: 8, marginTop: 6 }}>
            <Btn disabled={busy || (mode === "drop" && !text.trim())}
                 onClick={async () => {
                   const ok = mode === "drop"
                     ? await send(`${path}/drop`, { reason: text })
                     : await send(`${path}/decide`,
                                  { decision: mode, note: text });
                   if (ok) setMode(null); }}>
              {mode === "drop" ? "Drop the option"
                : mode === "ACCEPTED" ? "Record as accepted"
                : "Record as declined"}</Btn>
            <Btn variant="secondary" disabled={busy}
                 onClick={() => setMode(null)}>Cancel</Btn>
          </div>
        </div>)}
    </div>
  );
}

/* A figure that changed shows what it was, struck through, then what it is. */
function Was({ a, b }) {
  if (a === b) return <>{b}</>;
  return (<><span style={{ textDecoration: "line-through",
                           color: "var(--muted)" }}>{a}</span>{" "}{b}</>);
}

/* ---- writing an option -------------------------------------------------- */

const blank = () => ({ id: null, title: "", kind: "MATERIAL", mode: "CHOICE",
                       description: "", implication: "", evidence: "",
                       quote_id: "", lines: [] });

const lineOf = (row, was) => ({
  item_id: row.item_id, item_code: row.item_code, was,
  description: "", qty: "", unit_cost: "", rate_supply: "",
  labour_cost: "", rate_install: "", price_note: "" });

function fromFlag(f, d) {
  const rows = (d.bill || []).filter((b) => (f.item_ids || []).includes(b.id)
    && !b.taken_by);
  if (f.alt) {
    // An alternative from the bill check: its words come with it, the
    // figures do not. The evidence starts from what Planet holds on its
    // price; with nothing on record it stays empty until a quote is in.
    return { ...blank(), title: (f.title || "").slice(0, 200),
             kind: f.kind || "MATERIAL", flag_id: f.id,
             description: f.description || "",
             implication: f.implication || "", evidence: f.working || "",
             lines: rows.map((b) => ({
               ...lineOf({ item_id: b.id, item_code: b.item_code }, b),
               description: f.new_description || "" })) };
  }
  return { ...blank(), title: (f.title || "").slice(0, 200),
           kind: FLAG_KIND[f.kind] || "OTHER", flag_id: f.id,
           evidence: f.working || "",
           lines: rows.map((b) => lineOf({ item_id: b.id,
                                           item_code: b.item_code }, b)) };
}

function fromOption(o) {
  const diff = (l, k) => (Number(l.now[k]) !== Number(l.was[k])
    && l.now[k] != null ? String(Number(l.now[k])) : "");
  return {
    id: o.id, title: o.title, kind: o.kind, mode: o.mode,
    description: o.description || "", implication: o.implication || "",
    evidence: o.evidence || "", quote_id: o.quote?.id || "",
    lines: o.lines.filter((l) => l.on_bill).map((l) => {
      const out = lineOf(l, l.was);
      if (l.now.price_note && l.now.price_note !== l.was.price_note) {
        return { ...out, price_note: l.now.price_note,
                 qty: diff(l, "qty") };
      }
      out.description = l.now.description !== l.was.description
        ? l.now.description : "";
      out.qty = diff(l, "qty");
      out.unit_cost = diff(l, "unit_cost");
      out.labour_cost = diff(l, "labour_cost");
      // a rate is "typed" only where it is not what the cost gives
      for (const [c, rt, m] of [["unit_cost", "rate_supply", "markup_percent"],
                                ["labour_cost", "rate_install",
                                 "labour_markup_percent"]]) {
        const given = follow(l.was, out[c], c, rt, m);
        out[rt] = l.now[rt] != null && Number(l.now[rt]) !== Number(given)
          ? String(Number(l.now[rt])) : "";
      }
      return out;
    }) };
}

function Editor({ draft, setDraft, r, d, busy, send }) {
  const [find, setFind] = useState("");
  const [inBoq, setInBoq] = useState("");     // "" = every BOQ of the bill
  const set = (k) => (e) => setDraft({ ...draft, [k]: e.target.value });
  const setLine = (i, k, v) => setDraft({ ...draft, lines: draft.lines.map(
    (l, n) => (n === i ? { ...l, [k]: v } : l)) });
  const chosen = new Set(draft.lines.map((l) => l.item_id));
  const boqOf = Object.fromEntries((d.bill || []).map((b) => [b.id, b.boq]));
  const words = find.toLowerCase().split(/\s+/).filter(Boolean);
  const hits = words.length ? (d.bill || []).filter((b) => {
    const text = `${b.item_code} ${b.description} ${b.section} ${b.boq || ""}`
      .toLowerCase();
    return !chosen.has(b.id) && (!inBoq || b.boq === inBoq)
      && words.every((w) => text.includes(w));
  }).slice(0, 8) : [];
  const split = d.split;
  const cell = (w) => ({ ...inputStyle, width: w, padding: "3px 6px",
                         fontSize: 12.5 });

  // what each line comes to, in the bill's own currency
  const worked = draft.lines.map((l) => {
    const was = l.was;
    const q = l.qty !== "" ? Number(l.qty) : Number(was.qty || 0);
    const rs = l.rate_supply !== "" ? Number(l.rate_supply)
      : follow(was, l.unit_cost, "unit_cost", "rate_supply", "markup_percent");
    const ri = l.rate_install !== "" ? Number(l.rate_install)
      : follow(was, l.labour_cost, "labour_cost", "rate_install",
               "labour_markup_percent");
    const before = Number(was.qty || 0)
      * (Number(was.rate_supply || 0) + Number(was.rate_install || 0));
    const after = l.price_note ? 0 : q * (Number(rs || 0) + Number(ri || 0));
    return { rs, ri, before, after, saving: before - after };
  });
  const total = worked.reduce((n, w) => n + w.saving, 0);

  async function save() {
    const body = {
      title: draft.title, kind: draft.kind, mode: draft.mode,
      description: draft.description, implication: draft.implication,
      evidence: draft.evidence, quote_id: draft.quote_id || null,
      ...(draft.flag_id ? { flag_id: draft.flag_id } : {}),
      lines: draft.lines.map((l) => ({ item_id: l.item_id, now: {
        description: l.description, qty: l.qty, unit_cost: l.unit_cost,
        rate_supply: l.rate_supply, labour_cost: l.labour_cost,
        rate_install: l.rate_install, price_note: l.price_note } })) };
    const ok = draft.id
      ? await send(`/rounds/${r.id}/options/${draft.id}/save`, body)
      : await send(`/rounds/${r.id}/options`, body);
    if (ok) setDraft(null);
  }

  return (
    <div style={{ ...box, border: "1px solid var(--sp-navy)" }}>
      <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 8 }}>
        {draft.id ? "Edit the option" : "New option"}</div>
      <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
        <label style={{ flex: "1 1 320px" }}>
          <span style={lab}>Title — prints on the proposal</span>
          <input value={draft.title} onChange={set("title")} maxLength={200}
                 placeholder="LED fittings in place of fluorescent"
                 style={{ ...inputStyle, width: "100%",
                          boxSizing: "border-box" }} /></label>
        <label>
          <span style={lab}>Kind</span>
          <select value={draft.kind} onChange={set("kind")} style={inputStyle}>
            {KINDS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select></label>
        <label>
          <span style={lab}>In the proposal as</span>
          <select value={draft.mode} onChange={set("mode")} style={inputStyle}>
            <option value="CHOICE">For the client to choose</option>
            <option value="INCLUDED">Included in the revised price</option>
          </select></label>
      </div>
      <label style={{ display: "block", marginTop: 8 }}>
        <span style={lab}>What is proposed — the client reads this</span>
        <textarea rows={2} value={draft.description}
                  onChange={set("description")} style={area} /></label>
      <label style={{ display: "block", marginTop: 8 }}>
        <span style={lab}>What the client gives up for it — the client reads
          this too (a shorter warranty, a different finish, their own
          supply)</span>
        <textarea rows={2} value={draft.implication}
                  onChange={set("implication")} style={area} /></label>
      <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginTop: 8 }}>
        <label style={{ flex: "1 1 360px" }}>
          <span style={lab}>Where the figures come from — internal. A
            supplier quote, a past purchase, a re-measure</span>
          <textarea rows={2} value={draft.evidence} onChange={set("evidence")}
                    style={area} /></label>
        <label>
          <span style={lab}>Supplier quote on this tender</span>
          <select value={draft.quote_id} onChange={set("quote_id")}
                  style={{ ...inputStyle, maxWidth: 260 }}>
            <option value="">— none —</option>
            {(d.quotes || []).map((q) => (
              <option key={q.id} value={q.id}>
                {q.supplier}{q.reference ? ` (${q.reference})` : ""}</option>))}
          </select></label>
      </div>

      <div style={{ fontSize: 12.5, fontWeight: 600, margin: "12px 0 2px" }}>
        The bill lines it changes
        <span style={{ ...small, fontWeight: 400 }}> · in {d.bill_currency},
          as the bill is priced. Leave a box empty to keep the line as it
          is. Give a new cost and the rate follows at the line&apos;s own
          markup; type a rate to set it yourself.</span></div>
      {draft.lines.length > 0 && (
        <div style={{ overflowX: "auto" }}>
          <table style={{ borderCollapse: "collapse", fontSize: 12.5,
                          width: "100%" }}>
            <thead><tr>
              <th style={th}>Item</th>
              <th style={th}>Description</th>
              <th style={th}>Qty</th>
              <th style={th}>{split ? "Material cost" : "Cost"}</th>
              <th style={th}>{split ? "Material rate" : "Rate"}</th>
              {split && <th style={th}>Labour cost</th>}
              {split && <th style={th}>Labour rate</th>}
              <th style={th}>Take out as</th>
              <th style={{ ...th, textAlign: "right" }}>Saving</th>
              <th style={th} />
            </tr></thead>
            <tbody>
              {draft.lines.map((l, i) => {
                const w = worked[i], out = !!l.price_note;
                return (
                  <tr key={l.item_id}>
                    <td style={{ ...td, fontFamily: "var(--font-mono)",
                                 whiteSpace: "nowrap" }}>
                      {l.item_code || "—"}</td>
                    <td style={{ ...td, minWidth: 220 }}>
                      <div style={small}>{l.was.description}
                        {boqOf[l.item_id] ? ` · ${boqOf[l.item_id]}` : ""}</div>
                      <input value={l.description} disabled={out}
                             placeholder="New description, where the item itself changes"
                             onChange={(e) => setLine(i, "description",
                                                      e.target.value)}
                             style={{ ...cell("100%"),
                                      boxSizing: "border-box" }} /></td>
                    <td style={td}>
                      <input type="number" value={l.qty} style={cell(84)}
                             placeholder={qty(l.was.qty)}
                             onChange={(e) => setLine(i, "qty", e.target.value)} />
                      <div style={small}>{l.was.unit}</div></td>
                    <td style={td}>
                      <input type="number" value={l.unit_cost} disabled={out}
                             style={cell(84)}
                             placeholder={l.was.unit_cost == null ? "no cost"
                               : num(l.was.unit_cost)}
                             onChange={(e) => setLine(i, "unit_cost",
                                                      e.target.value)} /></td>
                    <td style={td}>
                      <input type="number" value={l.rate_supply} disabled={out}
                             style={cell(84)}
                             placeholder={w.rs == null ? "" : num(w.rs)}
                             onChange={(e) => setLine(i, "rate_supply",
                                                      e.target.value)} />
                      <div style={small}>was {num(l.was.rate_supply)}</div></td>
                    {split && (
                      <td style={td}>
                        <input type="number" value={l.labour_cost}
                               disabled={out} style={cell(84)}
                               placeholder={l.was.labour_cost == null
                                 ? "no cost" : num(l.was.labour_cost)}
                               onChange={(e) => setLine(i, "labour_cost",
                                                        e.target.value)} /></td>)}
                    {split && (
                      <td style={td}>
                        <input type="number" value={l.rate_install}
                               disabled={out} style={cell(84)}
                               placeholder={w.ri == null ? "" : num(w.ri)}
                               onChange={(e) => setLine(i, "rate_install",
                                                        e.target.value)} />
                        <div style={small}>was {num(l.was.rate_install)}</div>
                      </td>)}
                    <td style={td}>
                      <select value={l.price_note} style={cell(104)}
                              onChange={(e) => setLine(i, "price_note",
                                                       e.target.value)}>
                        <option value="">— priced —</option>
                        <option value="EXCLUDED">Excluded</option>
                        <option value="BY_CLIENT">By client</option>
                      </select></td>
                    <td style={{ ...right, fontWeight: 600 }}>
                      {num(w.saving)}</td>
                    <td style={td}>
                      <button style={{ ...ghostButton, padding: "0 8px",
                                       fontSize: 12 }}
                              title="Take this line off the option"
                              onClick={() => setDraft({ ...draft,
                                lines: draft.lines.filter((_, n) => n !== i) })}>
                        ✕</button></td>
                  </tr>);
              })}
              <tr>
                <td style={td} colSpan={split ? 8 : 6}>
                  <span style={small}>Saving on these lines, in{" "}
                    {d.bill_currency}{d.dual
                      ? ` — the proposal shows it in ${d.currency} once saved`
                      : ""}</span></td>
                <td style={{ ...right, fontWeight: 700 }}>{num(total)}</td>
                <td style={td} />
              </tr>
            </tbody>
          </table>
        </div>)}

      <div style={{ marginTop: 8, maxWidth: 620 }}>
        <div style={{ display: "flex", gap: 6 }}>
          {/* two BOQs can each have an item A.1 — say which is being looked in */}
          {(d.boqs || []).length > 1 && (
            <select value={inBoq} onChange={(e) => setInBoq(e.target.value)}
                    aria-label="Which BOQ to look in"
                    style={{ ...inputStyle, width: "auto",
                             flex: "0 0 auto" }}>
              <option value="">All BOQs</option>
              {d.boqs.map((b) => <option key={b} value={b}>{b}</option>)}
            </select>)}
          <input value={find} onChange={(e) => setFind(e.target.value)}
                 placeholder="Find a bill line to change — item number or words of its description"
                 style={{ ...inputStyle, flex: "1 1 0", width: "auto",
                          minWidth: 0, boxSizing: "border-box" }} />
        </div>
        {hits.map((b) => (
          <div key={b.id} style={{ display: "flex", gap: 8, fontSize: 12.5,
                                   padding: "3px 2px", alignItems: "baseline",
                                   borderBottom: "1px solid #eef2f5" }}>
            <span style={{ fontFamily: "var(--font-mono)", minWidth: 54 }}>
              {b.item_code || "—"}</span>
            <span style={{ flex: 1 }}>{b.description}
              <span style={small}>{b.boq ? ` · ${b.boq}` : ""} ·{" "}
                {qty(b.qty)} {b.unit} · {d.currency}{" "}
                {num(b.amount)}</span></span>
            {b.taken_by && b.taken_by_id !== draft.id
              ? <span style={small}>under {b.taken_by}</span>
              : <button style={{ ...ghostButton, padding: "0 10px",
                                 fontSize: 12 }}
                        onClick={() => { setDraft({ ...draft, lines: [
                          ...draft.lines, lineOf({ item_id: b.id,
                            item_code: b.item_code }, b)] }); setFind(""); }}>
                  Add</button>}
          </div>))}
        {words.length > 0 && hits.length === 0 && (
          <div style={{ ...small, marginTop: 4 }}>No priced line matches.</div>)}
      </div>

      <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
        <Btn disabled={busy || !draft.title.trim()} onClick={save}>
          {draft.id ? "Save the option" : "Add the option"}</Btn>
        <Btn variant="secondary" disabled={busy}
             onClick={() => setDraft(null)}>Cancel</Btn>
      </div>
    </div>
  );
}

/* ---- the client's answer ------------------------------------------------ */

function Answer({ r, d, can, busy, send, tenderId, setD, setErr, onChanged }) {
  const [f, setF] = useState({ decision_ref: r.decision_ref || "",
                               decision_date: r.decision_date || "" });
  const [saving, setSaving] = useState(false);
  const fileRef = useRef(null);
  const choice = r.options.filter((o) => o.status === "LIVE"
    && o.mode === "CHOICE");
  const waiting = choice.filter((o) => o.decision === "PENDING");
  const taken = choice.filter((o) => o.decision === "ACCEPTED");
  const letter = `/api/v1/tenders/${tenderId}/ve/rounds/${r.id}/answer`;

  async function record() {
    setSaving(true); setErr?.(null);
    try {
      const fd = new FormData();
      fd.append("decision_ref", f.decision_ref);
      fd.append("decision_date", f.decision_date);
      const file = fileRef.current?.files?.[0];
      if (file) fd.append("file", file);
      setD?.(await apiUpload(`/tenders/${tenderId}/ve/rounds/${r.id}/answer`,
                             fd));
      onChanged?.();
    } catch (e) { setErr?.(e.message); }
    finally { setSaving(false);
              if (fileRef.current) fileRef.current.value = ""; }
  }

  return (
    <div style={box}>
      <div style={{ fontSize: 12.5, fontWeight: 600, marginBottom: 6 }}>
        The client&apos;s answer</div>
      {choice.length === 0 ? (
        <p style={{ fontSize: 12.5, margin: 0 }}>
          Every option was included in the price, so there was nothing for
          the client to choose: {r.revision} is the value-engineered offer.
        </p>
      ) : (
        <p style={{ fontSize: 12.5, margin: "0 0 8px" }}>
          {choice.length} option{choice.length === 1 ? " was" : "s were"}{" "}
          offered for choice: {taken.length} accepted,{" "}
          {choice.length - taken.length - waiting.length} declined,{" "}
          {waiting.length} not answered yet. Record each on its option
          above.</p>)}

      {(r.decision_ref || r.decision_date || r.has_letter) && (
        <div style={{ fontSize: 12.5, marginBottom: 6 }}>
          Their letter{r.decision_ref ? ` ${r.decision_ref}` : ""}
          {r.decision_date ? ` of ${day(r.decision_date)}` : ""}
          {r.has_letter && (
            <> · <a href={letter} target="_blank" rel="noreferrer">
              {r.letter_name || "open the file"}</a></>)}
        </div>)}

      {can && r.phase !== "CLOSED" && (
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap",
                      alignItems: "flex-end" }}>
          <label><span style={lab}>Their letter&apos;s reference</span>
            <input value={f.decision_ref} style={{ ...inputStyle, width: 170 }}
                   onChange={(e) => setF({ ...f, decision_ref: e.target.value })} />
          </label>
          <label><span style={lab}>Dated</span>
            <input type="date" value={f.decision_date} style={inputStyle}
                   onChange={(e) => setF({ ...f, decision_date: e.target.value })} />
          </label>
          <label><span style={lab}>The letter or email (PDF or image)</span>
            <input type="file" ref={fileRef} style={{ fontSize: 12.5 }} />
          </label>
          <Btn variant="secondary" disabled={busy || saving} onClick={record}>
            Save their letter</Btn>
        </div>)}

      {can && r.phase === "DECISIONS" && r.decidable && choice.length > 0 && (
        <div style={{ marginTop: 10, display: "flex", gap: 10,
                      alignItems: "center", flexWrap: "wrap" }}>
          <Btn disabled={busy || waiting.length > 0 || taken.length === 0}
               onClick={() => send("/final", { round_id: r.id })}>
            Open the final revision</Btn>
          <span style={small}>
            {waiting.length > 0
              ? "Every option offered needs its answer first."
              : taken.length === 0
                ? `None was taken up, so ${r.revision} stands as the offer — there is no further price to issue.`
                : `It writes ${taken.map((o) => o.label).join(", ")} on the bill and opens the next revision, which goes through approval like any price.`}
          </span>
        </div>)}
      {r.phase === "DECISIONS" && !r.decidable && d.status !== "ISSUED" && (
        <p style={{ ...small, margin: "8px 0 0" }}>
          A further revision was opened on this tender outside the round.</p>)}
    </div>
  );
}

/* ---- what went to clients before ---------------------------------------- */

function Library({ onUse }) {
  const [q, setQ] = useState("");
  const [rows, setRows] = useState(null);
  const [err, setErr] = useState(null);
  const look = () => api(`/tenders/ve-library?q=${encodeURIComponent(q)}`)
    .then(setRows).catch((e) => setErr(e.message));
  return (
    <section>
      <h4 style={h}>What clients were offered before</h4>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                    alignItems: "center" }}>
        <input value={q} onChange={(e) => setQ(e.target.value)}
               onKeyDown={(e) => e.key === "Enter" && look()}
               placeholder="Words of the option, or a client — or leave empty for the latest"
               style={{ ...inputStyle, flex: "1 1 320px", maxWidth: 460 }} />
        <Btn variant="secondary" onClick={look}>Look</Btn>
        <span style={small}>Options that went out on any tender, with what
          the client decided.</span>
      </div>
      {err && <div style={{ color: "#c0392b", fontSize: 12.5 }}>{err}</div>}
      {rows && rows.length === 0 && (
        <p style={{ ...small, fontSize: 12.5, margin: "8px 0 0" }}>
          Nothing found. The list fills as value-engineering proposals go
          out.</p>)}
      {rows && rows.length > 0 && (
        <div style={{ overflowX: "auto", marginTop: 8 }}>
          <table style={{ borderCollapse: "collapse", fontSize: 12.5,
                          width: "100%" }}>
            <thead><tr>
              <th style={th}>Offer</th><th style={th}>Option</th>
              <th style={{ ...th, textAlign: "right" }}>Saving</th>
              <th style={th}>Client</th><th style={th} />
            </tr></thead>
            <tbody>
              {rows.map((o) => (
                <tr key={o.id}>
                  <td style={{ ...td, whiteSpace: "nowrap" }}>
                    <span style={{ fontFamily: "var(--font-mono)" }}>
                      {o.tender_ref}</span>
                    <div style={small}>{o.client} · {day(o.issued_on)}</div></td>
                  <td style={td}><strong>{o.title}</strong>{" "}
                    <span style={small}>{o.kind_label}</span>
                    {o.description && <div>{o.description}</div>}
                    {o.lines.filter((l) => l.now !== l.was).map((l, i) => (
                      <div key={i} style={small}>
                        {l.item_code} {l.was} → {l.now}</div>))}
                    {o.implication && (
                      <div style={small}>Gives up: {o.implication}</div>)}</td>
                  <td style={right}>{o.currency} {num(o.saving)}</td>
                  <td style={td}>
                    <Chip tone={o.taken ? "ok" : o.outcome === "Declined"
                      ? "alert" : "warn"}>{o.outcome}</Chip></td>
                  <td style={td}>
                    {onUse && (
                      <button style={{ ...ghostButton, padding: "1px 10px",
                                       fontSize: 12 }}
                              title="Start a new option here from its wording. The lines and the figures are this bill's own."
                              onClick={() => onUse(o)}>
                        Start from this</button>)}</td>
                </tr>))}
            </tbody>
          </table>
        </div>)}
    </section>
  );
}
