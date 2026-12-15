import { useEffect, useState } from "react";
import { api } from "./api.js";
import { Btn, ghostButton, inputStyle } from "./ui.jsx";

/* Move a tender to the sister company (owner 2026-12-15). Sand Planet and
 * Sandplanet Marine are two apps with a database each, and an enquiry priced
 * in one is sometimes better offered from the other — it used to be typed
 * again there.
 *
 * The QS team asks here: which of the other company's sites it is for, and
 * why. Where the other company has no site of the tender's own code, the
 * request can have that site opened there with the transfer. A signatory
 * decides. On approval the other app takes the tender whole
 * as a draft under its own reference, and this one is closed as transferred.
 * Rules live in core/tender_transfer.py.
 */
const day = (v) => (v ? String(v).slice(0, 10) : "—");
// the choice that is not a site of theirs: open this tender's own site there
const OPEN = "+open";

export default function TenderTransfer({ t, onClose, onDone }) {
  const [plan, setPlan] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [site, setSite] = useState("");
  const [reason, setReason] = useState("");

  useEffect(() => {
    api(`/tenders/${t.id}/transfer`).then((p) => {
      setPlan(p);
      // the same site, where the other company has it too
      const same = (p.sites || []).find((s) => s.code === p.site_code);
      setSite(same ? same.code : p.can_open_site ? OPEN : "");
    }).catch((e) => setError(e.message));
  }, [t.id]);

  useEffect(() => {
    const esc = (e) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [onClose]);

  const peer = plan?.peer || t.transfer?.peer || "the sister company";
  const send = () => {
    setBusy(true); setError(null);
    api(`/tenders/${t.id}/transfer`, {
      method: "POST",
      body: site === OPEN
        ? { site_code: plan.site_code, open_site: true, reason }
        : { site_code: site, reason } })
      .then((fresh) => { onDone?.(fresh); onClose(); })
      .catch((e) => setError(e.message))
      .finally(() => setBusy(false));
  };

  return (
    <div onClick={onClose}
         style={{ position: "fixed", inset: 0, zIndex: 80, display: "flex",
                  alignItems: "flex-start", justifyContent: "center",
                  background: "rgba(10,20,30,0.5)",
                  padding: "64px 12px 12px", overflowY: "auto" }}>
      <div onClick={(e) => e.stopPropagation()} role="dialog"
           aria-label={`Transfer to ${peer}`}
           style={{ background: "#fff", borderRadius: 10,
                    width: "min(620px, 100%)", padding: "14px 18px",
                    boxShadow: "0 12px 40px rgba(0,0,0,0.25)" }}>
        <div style={{ display: "flex", gap: 10, alignItems: "baseline" }}>
          <strong style={{ fontSize: 15, color: "var(--sp-navy)" }}>
            Transfer to {peer}</strong>
          <span style={{ fontSize: 12, color: "var(--muted)" }}>{t.ref}</span>
          <button style={{ ...ghostButton, padding: "3px 10px", fontSize: 12,
                           marginLeft: "auto" }} onClick={onClose}>✕</button>
        </div>

        {!plan && !error && (
          <p style={{ fontSize: 13, color: "var(--muted)" }}>
            Asking {peer} for its sites…</p>)}
        {plan?.blocked && (
          <p style={{ fontSize: 13, color: "#8a6d00" }}>{plan.blocked}</p>)}

        {plan && !plan.blocked && (
          <>
            <p style={{ fontSize: 13, margin: "10px 0 6px", lineHeight: 1.45 }}>
              The whole tender goes to {peer} as a draft under a reference of
              its own: the bill with its costs and workings, the terms, the
              documents, quotes, queries, visits and every revision. Anything
              already issued crosses as a read-only record of what the client
              was sent. {peer} prices, approves and issues it from there, and{" "}
              <strong>{t.ref} is closed here as transferred</strong>.</p>
            <p style={{ fontSize: 12.5, margin: "0 0 10px",
                        color: "var(--muted)" }}>
              This is a signatory's decision. Your request goes to them, and
              nothing moves until one approves it.</p>

            <label htmlFor="tt-site" style={{ fontSize: 12.5, fontWeight: 600,
                                              display: "block" }}>
              Site in {peer}</label>
            <select id="tt-site" value={site}
                    onChange={(e) => setSite(e.target.value)}
                    style={{ ...inputStyle, width: "100%", marginBottom: 4 }}>
              <option value="">— choose the site it is for —</option>
              {plan.can_open_site && (
                <option value={OPEN}>
                  {plan.site.code} — {plan.site.name} · open it in {peer}
                </option>)}
              {(plan.sites || []).map((s) => (
                <option key={s.code} value={s.code}>
                  {s.code} — {s.name}{s.client ? ` · ${s.client}` : ""}
                </option>))}
            </select>
            <p style={{ fontSize: 11.5, color: "var(--muted)",
                        margin: "0 0 10px" }}>
              {site === OPEN
                ? `${peer} has no site ${plan.site.code}. On approval it is `
                  + "opened there in tendering, with the name, scope, client "
                  + "and consultant details and working hours it has here. "
                  + "The contract value, dates and people are not copied. "
                  : plan.site_note ? `${plan.site_note} ` : ""}
              The new reference is drawn from the site chosen.</p>

            <label htmlFor="tt-why" style={{ fontSize: 12.5, fontWeight: 600,
                                             display: "block" }}>
              Why it is to be offered from {peer}</label>
            <textarea id="tt-why" rows={3} value={reason}
                      onChange={(e) => setReason(e.target.value)}
                      placeholder="What the signatory needs to know to decide"
                      style={{ ...inputStyle, width: "100%",
                               fontFamily: "inherit" }} />
          </>)}

        {error && (
          <p role="alert" style={{ color: "#c0392b", fontSize: 13 }}>
            {error}</p>)}

        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end",
                      marginTop: 12 }}>
          <button style={ghostButton} onClick={onClose}>Cancel</button>
          {plan && !plan.blocked && (
            <Btn disabled={busy || !site || reason.trim().length < 10}
                 onClick={send}>
              {busy ? "Sending…" : "Ask the signatory"}</Btn>)}
        </div>
      </div>
    </div>);
}

/* What stands at the head of the tender while a transfer is waiting, and
 * after one has been made or refused. The signatory decides from here. */
export function TransferNotice({ t, me, onChanged }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [declining, setDeclining] = useState(false);
  const [note, setNote] = useState("");
  const x = t.transfer || {};
  const decides = ["SIGNATORY", "ADMIN"].includes(me.role);
  const manages = ["QS", "DIRECTOR", "ADMIN"].includes(me.role);
  const line = { margin: "0 0 2px", fontSize: 12.5, color: "var(--muted)" };

  const go = (id, action, body) => {
    setBusy(true); setError(null);
    api(`/tenders/${t.id}/transfer/${id}/${action}`,
        { method: "POST", body: body || {} })
      .then((fresh) => { setDeclining(false); onChanged?.(fresh); })
      .catch((e) => setError(e.message))
      .finally(() => setBusy(false));
  };

  const p = x.pending;
  return (
    <>
      {x.received && (
        <p style={line}>
          Transferred from {x.received.company} — was{" "}
          <span style={{ fontFamily: "var(--font-mono)" }}>
            {x.received.ref}</span>
          {x.received.rev ? ` ${x.received.rev}` : ""} there, moved{" "}
          {day(x.received.decided_at)}
          {x.received.decided_by
            ? ` on ${x.received.decided_by}'s decision` : ""}.
          {x.received.site_opened
            ? ` Site ${x.received.site_code} was opened for it.` : ""}</p>)}
      {x.sent && (
        <p style={line}>
          Transferred to {x.sent.company} as{" "}
          <span style={{ fontFamily: "var(--font-mono)" }}>{x.sent.ref}</span>
          {" "}on {day(x.sent.decided_at)}
          {x.sent.decided_by ? `, approved by ${x.sent.decided_by}` : ""}
          {x.sent.site_opened
            ? `, under site ${x.sent.site_code} opened there for it` : ""}.
          It is priced and issued from there; this is the record of the work
          done here.</p>)}
      {x.declined && (
        <p style={line}>
          A transfer to {x.declined.company} was declined
          {x.declined.decided_by ? ` by ${x.declined.decided_by}` : ""}
          {x.declined.note ? `: ${x.declined.note}` : "."}</p>)}
      {p && (
        <div style={{ border: "1px solid #e6d28a", background: "#fffbea",
                      borderRadius: 8, padding: "8px 12px", margin: "6px 0" }}>
          <p style={{ margin: 0, fontSize: 13, lineHeight: 1.45 }}>
            <strong>Transfer to {p.company} — waiting for a signatory.</strong>
            {" "}{p.requested_by || "The QS team"} asked on{" "}
            {day(p.requested_at)}, for site {p.site_code}
            {p.open_site ? `, to be opened in ${p.company} with it` : ""}.
            {" "}{p.reason}</p>
          {p.error && (
            <p style={{ margin: "4px 0 0", fontSize: 12.5, color: "#c0392b" }}>
              It was approved but did not go through: {p.error} Nothing was
              changed — it can be approved again.</p>)}
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                        marginTop: 8, alignItems: "center" }}>
            {decides && !declining && (
              <>
                <Btn disabled={busy}
                     onClick={() => {
                       if (window.confirm(
                         `Move ${t.ref} to ${p.company}? It is opened there `
                         + "as a draft and closed here as transferred."
                         + (p.open_site
                           ? ` Site ${p.site_code} is opened there for it.`
                           : "")))
                         go(p.id, "approve");
                     }}>
                  {busy ? "Transferring…" : "Approve and transfer"}</Btn>
                <button style={ghostButton} disabled={busy}
                        onClick={() => setDeclining(true)}>Decline…</button>
              </>)}
            {decides && declining && (
              <>
                <input value={note} autoFocus
                       aria-label="Why the transfer is declined"
                       placeholder="Why — the QS team reads it"
                       onChange={(e) => setNote(e.target.value)}
                       style={{ ...inputStyle, flex: "1 1 260px" }} />
                <Btn variant="danger" disabled={busy || !note.trim()}
                     onClick={() => go(p.id, "decline", { note })}>
                  Decline</Btn>
                <button style={ghostButton}
                        onClick={() => setDeclining(false)}>Back</button>
              </>)}
            {manages && !declining && (
              <button style={ghostButton} disabled={busy}
                      onClick={() => go(p.id, "cancel")}>
                Cancel the request</button>)}
            {!decides && !manages && (
              <span style={{ fontSize: 12.5, color: "var(--muted)" }}>
                A signatory approves or declines it.</span>)}
          </div>
          {error && (
            <p role="alert" style={{ margin: "6px 0 0", fontSize: 12.5,
                                     color: "#c0392b" }}>{error}</p>)}
        </div>)}
    </>);
}
