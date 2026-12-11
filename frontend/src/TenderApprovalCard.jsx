import { useEffect, useState } from "react";
import { API_BASE } from "./brand.js";
import { docLink } from "./ShareMenu.jsx";
import { Btn, ghostButton } from "./ui.jsx";

/* The approval summary of a tender, as an image (owner 2026-12-10).
 *
 * To get an offer looked at, the QS team sent the Director and the
 * signatories a screenshot of the Offer tab on WhatsApp. This is that
 * picture made on purpose — the price, the cost, the markup, the revisions
 * and whose step it is — as one portrait image sized for a phone, with the
 * ways to send it: the phone's share sheet, a copy for WhatsApp Web, or the
 * file. It is the tender's internal snapshot; the image says so on its face.
 * Drawn by core/tender_card.py; opened from the tender's Share menu.
 */
export default function TenderApprovalCard({ t, onClose }) {
  const [blob, setBlob] = useState(null);
  const [url, setUrl] = useState(null);
  const [error, setError] = useState(null);
  const [said, setSaid] = useState(null);
  const rev = t.rev_label || "";
  const name = `${t.ref}${rev ? `-${rev}` : ""}-approval-summary.png`;
  // sent with the image from a phone: what it is, and the way back to it
  const caption = `${t.ref}${rev ? ` ${rev}` : ""} — ${t.title}\n`
    + docLink(t.ref);

  useEffect(() => {
    let gone = false, made = null;
    fetch(`${API_BASE}/tenders/${t.id}/approval-card.png`,
          { credentials: "same-origin" })
      .then(async (r) => {
        if (!r.ok) {
          const d = await r.json().catch(() => null);
          throw new Error(d?.detail || `Could not draw it (${r.status})`);
        }
        return r.blob();
      })
      .then((b) => {
        if (gone) return;
        made = URL.createObjectURL(b);
        setBlob(b); setUrl(made);
      })
      .catch((e) => { if (!gone) setError(e.message); });
    return () => { gone = true; if (made) URL.revokeObjectURL(made); };
  }, [t.id]);

  useEffect(() => {
    const esc = (e) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [onClose]);

  const file = blob ? new File([blob], name, { type: "image/png" }) : null;
  const canShare = !!file && !!navigator.canShare
    && navigator.canShare({ files: [file] });
  const canCopy = !!window.ClipboardItem && !!navigator.clipboard?.write;

  async function share() {
    setSaid(null); setError(null);
    try {
      await navigator.share({ files: [file], text: caption });
    } catch (e) {
      // closing the share sheet is not a failure
      if (e.name !== "AbortError") setError("Could not open sharing here — "
        + "copy the image or download it instead.");
    }
  }
  async function copyImage() {
    setSaid(null); setError(null);
    try {
      await navigator.clipboard.write(
        [new window.ClipboardItem({ "image/png": blob })]);
      setSaid("Image copied — paste it into the chat.");
    } catch {
      setError("This browser would not copy the image — download it instead.");
    }
  }
  function download() {
    const a = document.createElement("a");
    a.href = url; a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
  }
  return (
    <div onClick={onClose}
         style={{ position: "fixed", inset: 0, zIndex: 80, display: "flex",
                  alignItems: "flex-start", justifyContent: "center",
                  background: "rgba(10,20,30,0.5)",
                  // clear of the app's top band on a short screen
                  padding: "64px 12px 12px", overflowY: "auto" }}>
      <div onClick={(e) => e.stopPropagation()} role="dialog"
           aria-label="Approval summary"
           style={{ background: "#fff", borderRadius: 10,
                    width: "min(460px, 100%)", padding: "14px 16px",
                    boxShadow: "0 12px 40px rgba(0,0,0,0.25)" }}>
        <div style={{ display: "flex", gap: 10, alignItems: "baseline" }}>
          <strong style={{ fontSize: 15, color: "var(--sp-navy)" }}>
            Approval summary</strong>
          <span style={{ fontSize: 12, color: "var(--muted)" }}>
            {t.ref}{rev ? ` · ${rev}` : ""}</span>
          <button style={{ ...ghostButton, padding: "3px 10px", fontSize: 12,
                           marginLeft: "auto" }} onClick={onClose}>✕</button>
        </div>
        <p style={{ fontSize: 12, color: "var(--muted)", margin: "6px 0 10px" }}>
          One image to send to the approvers in place of a screenshot. It
          shows cost and margin, so it is for them only — never for the
          client.
        </p>

        <div style={{ background: "#eef2f5", borderRadius: 8, padding: 8,
                      minHeight: 160, display: "flex",
                      justifyContent: "center", alignItems: "center" }}>
          {url
            ? <img src={url} alt={`Approval summary of ${t.ref}`}
                   style={{ width: "100%", maxWidth: 360, height: "auto",
                            borderRadius: 6, display: "block",
                            boxShadow: "0 1px 6px rgba(0,0,0,0.18)" }} />
            : <span style={{ fontSize: 13, color: "var(--muted)" }}>
                {error || "Drawing the summary…"}</span>}
        </div>

        {url && (
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap",
                        marginTop: 10 }}>
            {canShare && <Btn onClick={share}>Share…</Btn>}
            {canCopy && (
              <Btn variant={canShare ? "secondary" : "primary"}
                   onClick={copyImage}>Copy image</Btn>)}
            <Btn variant="secondary" onClick={download}>Download</Btn>
          </div>)}

        {said && <p style={{ fontSize: 12.5, color: "#1a7f37",
                             margin: "10px 0 0" }}>{said}</p>}
        {url && error && <p style={{ fontSize: 12.5, color: "#c0392b",
                                     margin: "10px 0 0" }}>{error}</p>}
      </div>
    </div>
  );
}
