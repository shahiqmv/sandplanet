import { useCallback, useEffect, useState } from "react";
import { api, apiUpload } from "./api.js";
import { Btn, Chip, ghostButton, inputStyle } from "./ui.jsx";

/* The whole project handed to the client on a certificate Planet prints
 * (owner 2026-12-08) — the unit handover's three steps, for the project:
 * offered → inspected jointly → taken over. The document pack does not hold
 * it: whatever is still owed prints as documents to follow. A major snag
 * still open does hold it. Rules live in core/project_handover.py.
 */
const TONE = { NONE: "info", OFFERED: "warn", INSPECTED: "warn",
               TAKEN_OVER: "ok" };
const today = () => new Date().toLocaleDateString("en-CA");
const lab = { fontSize: 12, fontWeight: 600, color: "#3a4750",
              display: "flex", flexDirection: "column", gap: 3 };
const box = { border: "1px solid var(--line, #d5dde3)", borderRadius: 8,
              padding: "10px 12px", marginTop: 10 };
const row = { display: "flex", gap: 10, flexWrap: "wrap",
              alignItems: "flex-end" };

export default function ProjectHandoverCertificate({ project, onChanged }) {
  const base = `/projects/${project.id}/handover/certificate`;
  const [d, setD] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [offer, setOffer] = useState({ proposed_inspection: "", notes: "" });
  const [insp, setInsp] = useState({ inspected_on: today(),
    client_attendees: "", our_attendees: "", inspection_notes: "" });
  const [ho, setHo] = useState({ taken_over_on: today(),
    client_signatory: "", client_position: "", file: null });

  const load = useCallback(() => api(base).then(setD)
    .catch((e) => setError(e.message)), [base]);
  useEffect(() => { load(); }, [load]);

  async function run(fn) {
    setBusy(true); setError(null);
    try {
      const r = await fn();
      setD(r.certificate);
      onChanged?.();
    } catch (e) { setError(e.message); }
    setBusy(false);
  }
  const post = (action, body) => run(() =>
    api(`${base}/${action}`, { method: "POST", body }));

  function takeOver() {
    const body = { taken_over_on: ho.taken_over_on,
      client_signatory: ho.client_signatory,
      client_position: ho.client_position };
    if (!ho.file) return post("take-over", body);
    const fd = new FormData();
    Object.entries(body).forEach(([k, v]) => fd.append(k, v));
    fd.append("signed_copy", ho.file);
    return run(() => apiUpload(`${base}/take-over`, fd));
  }
  function signedCopy(file) {
    if (!file) return;
    const fd = new FormData();
    fd.append("signed_copy", file);
    run(() => apiUpload(`${base}/signed-copy`, fd));
  }
  function stepBack() {
    const reason = window.prompt(
      d.status === "TAKEN_OVER" ? "Take the handover back — why?"
        : d.status === "INSPECTED" ? "Take the inspection back — why?"
        : "Withdraw the offer — why?");
    if (reason === null) return;
    post("step-back", { reason });
  }

  if (!d) return <p style={{ fontSize: 13 }}>{error || "Loading…"}</p>;
  const can = d.can_record;
  const step = (n, title, done, sub) => (
    <div style={{ display: "flex", alignItems: "baseline", gap: 8 }}>
      <span style={{ color: done ? "#1a7f37" : "#b6c2cc", fontSize: 15 }}>
        {done ? "●" : "○"}</span>
      <strong style={{ fontSize: 13.5, color: "var(--navy)" }}>
        {n}. {title}</strong>
      {sub && <span style={{ fontSize: 12.5, color: "#5a6b78" }}>{sub}</span>}
    </div>);
  const follow = d.documents_to_follow || [];

  return (
    <div style={{ marginBottom: 22 }}>
      <div style={{ display: "flex", alignItems: "baseline", gap: 10,
                    flexWrap: "wrap" }}>
        <h3 style={{ fontSize: 15, margin: 0, color: "var(--navy)" }}>
          Handover certificate</h3>
        <Chip tone={TONE[d.status]}>{d.status_label}</Chip>
        <span style={{ fontSize: 12.5, color: "#5a6b78" }}>
          offer the works, walk them with the client, and print the
          certificate they sign — documents still owed do not hold it</span>
      </div>
      {error && <p style={{ color: "#a3271b", fontSize: 13 }}>{error}</p>}

      <div style={box}>
        {step(1, "Offered for handover", d.status !== "NONE",
              d.offered_on ? `${d.offered_on} by ${d.offered_by}`
                + (d.proposed_inspection
                  ? ` · inspection proposed ${d.proposed_inspection}` : "")
                : "")}
        {d.status === "NONE" && can && (
          <div style={{ ...row, marginTop: 8 }}>
            <label style={lab}>Proposed inspection date
              <input type="date" style={{ ...inputStyle, width: 160 }}
                value={offer.proposed_inspection}
                onChange={(e) => setOffer({ ...offer,
                  proposed_inspection: e.target.value })} /></label>
            <label style={{ ...lab, flex: "1 1 240px" }}>Notes
              <input style={inputStyle} value={offer.notes}
                onChange={(e) => setOffer({ ...offer,
                  notes: e.target.value })} /></label>
            <Btn disabled={busy} onClick={() => post("offer", offer)}>
              Offer for handover</Btn>
          </div>)}
      </div>

      <div style={box}>
        {step(2, "Joint inspection with the client",
              ["INSPECTED", "TAKEN_OVER"].includes(d.status),
              d.inspected_on ? `${d.inspected_on} · ${d.client_attendees}`
                : "")}
        {d.status === "OFFERED" && can && (
          <div style={{ ...row, marginTop: 8 }}>
            <label style={lab}>Inspected on
              <input type="date" style={{ ...inputStyle, width: 150 }}
                value={insp.inspected_on} max={today()}
                onChange={(e) => setInsp({ ...insp,
                  inspected_on: e.target.value })} /></label>
            <label style={{ ...lab, flex: "1 1 200px" }}>
              Who attended for the client
              <input style={inputStyle} value={insp.client_attendees}
                placeholder="Name, position"
                onChange={(e) => setInsp({ ...insp,
                  client_attendees: e.target.value })} /></label>
            <label style={{ ...lab, flex: "1 1 200px" }}>Who attended for us
              <input style={inputStyle} value={insp.our_attendees}
                onChange={(e) => setInsp({ ...insp,
                  our_attendees: e.target.value })} /></label>
            <label style={{ ...lab, flex: "1 1 100%" }}>Notes
              <input style={inputStyle} value={insp.inspection_notes}
                onChange={(e) => setInsp({ ...insp,
                  inspection_notes: e.target.value })} /></label>
            <Btn disabled={busy} onClick={() => post("inspect", insp)}>
              Record the inspection</Btn>
          </div>)}
        {d.status !== "NONE" && (
          <p style={{ fontSize: 12.5, color: "#5a6b78",
                      margin: "6px 0 0 22px" }}>
            {d.snags_open} snag{d.snags_open === 1 ? "" : "s"} open
            {d.snags_major_open.length > 0 && (
              <strong style={{ color: "#a3271b" }}>
                {" "}· major: {d.snags_major_open.join(", ")}</strong>)}
            {" "}— raise them on the Snags tab; minor ones print on the
            certificate, a major one holds the handover.
            {follow.length > 0
              ? ` ${follow.length} document${follow.length === 1 ? "" : "s"}`
                + " still owed will print as documents to follow."
              : " No documents are owed."}
          </p>)}
      </div>

      <div style={box}>
        {step(3, "Taken over by the client", d.status === "TAKEN_OVER",
              d.status === "TAKEN_OVER"
                ? `signed by ${d.client_signatory}`
                  + (d.client_position ? `, ${d.client_position}` : "")
                : "")}
        {d.certificate_no && (
          <div style={{ ...row, margin: "8px 0 0 22px",
                        alignItems: "center" }}>
            <a href={`/api/v1/projects/${project.id}/handover/certificate.pdf`}
               target="_blank" rel="noreferrer"
               style={{ ...ghostButton, textDecoration: "none",
                        fontSize: 12.5 }}>
              ⬇ Certificate {d.certificate_no} (PDF)</a>
            {d.signed_copy_url
              ? <a href={d.signed_copy_url} target="_blank" rel="noreferrer"
                   style={{ fontSize: 12.5 }}>signed copy</a>
              : d.status === "TAKEN_OVER" && can && (
                <label style={{ fontSize: 12.5 }}>Upload the signed copy{" "}
                  <input type="file"
                         onChange={(e) => signedCopy(e.target.files[0])} />
                </label>)}
          </div>)}
        {d.status === "INSPECTED" && d.can_take_over && (<>
          {d.handover_block && (
            <p style={{ fontSize: 12.5, color: "#a3271b",
                        margin: "8px 0 0 22px" }}>{d.handover_block}</p>)}
          <div style={{ ...row, marginTop: 8 }}>
            <label style={lab}>Taken over on
              <input type="date" style={{ ...inputStyle, width: 150 }}
                value={ho.taken_over_on} max={today()}
                onChange={(e) => setHo({ ...ho,
                  taken_over_on: e.target.value })} /></label>
            <label style={{ ...lab, flex: "1 1 180px" }}>
              Signed for the client by
              <input style={inputStyle} value={ho.client_signatory}
                onChange={(e) => setHo({ ...ho,
                  client_signatory: e.target.value })} /></label>
            <label style={{ ...lab, flex: "1 1 150px" }}>Position
              <input style={inputStyle} value={ho.client_position}
                onChange={(e) => setHo({ ...ho,
                  client_position: e.target.value })} /></label>
            <label style={lab}>Signed certificate (optional now)
              <input type="file"
                onChange={(e) => setHo({ ...ho,
                  file: e.target.files[0] || null })} /></label>
            <Btn disabled={busy || !!d.handover_block} onClick={takeOver}>
              Record the handover</Btn>
          </div>
        </>)}
        {d.status === "INSPECTED" && !d.can_take_over && (
          <p style={{ fontSize: 12.5, color: "#5a6b78",
                      margin: "8px 0 0 22px" }}>
            A PM, QS or Director records the taking-over.</p>)}
      </div>

      {d.can_take_over && d.status !== "NONE" && (
        <div style={{ marginTop: 8, textAlign: "right" }}>
          <button style={{ ...ghostButton, fontSize: 12, color: "#a3271b" }}
                  disabled={busy} onClick={stepBack}>
            ↩ {d.status === "TAKEN_OVER" ? "Take the handover back"
              : d.status === "INSPECTED" ? "Take the inspection back"
              : "Withdraw the offer"}</button>
        </div>)}
    </div>
  );
}
