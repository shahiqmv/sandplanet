import { useEffect, useRef, useState } from "react";
import { ghostButton } from "./ui.jsx";

/* Share — one control, in the same place on a page's header (owner
 * 2026-12-11). The approval summary of a tender first appeared as a button
 * of its own in the middle of the Offer tab, which read as part of the
 * offer rather than as a way of sending it. Sharing is the page's business:
 * a link to it, its PDF, and — where the page has one — something more.
 *
 * Every page that takes this gets Copy link and, where it has one, its PDF;
 * those two are the standard. `extra` is for what only that page has (the
 * tender's summary image): [{ label, hint, onClick }].
 */
export function docLink(ref) {
  // The address a desktop notification opens: it lands on the document
  // itself once the reader is signed in, so a link is safe to send.
  return `${window.location.origin}${window.location.pathname}`
    + `#/open/${encodeURIComponent(ref)}`;
}

/* The header's menus — the standard for a document page (owner
 * 2026-12-11):
 *
 *   Actions ▾   what is done TO the whole document and is not a step in its
 *               everyday flow: edit its details, split it, withdraw it,
 *               reopen it. One place, so a rare action is never a stray
 *               button somewhere on the page.
 *   Share ▾     the ways of sending it: a link, its PDF.
 *
 * The steps of the flow itself — send for approval, approve, issue — stay in
 * the body of the page, where the work is.
 *
 * items: [{ label, hint, onClick | href, danger }]. Nothing to offer, no
 * button.
 */
export function MenuButton({ label, items, said, style }) {
  const [open, setOpen] = useState(false);
  const box = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const away = (e) => {
      if (box.current && !box.current.contains(e.target)) setOpen(false);
    };
    const esc = (e) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away);
                   document.removeEventListener("keydown", esc); };
  }, [open]);

  if (!items.length) return null;
  const item = { display: "block", width: "100%", textAlign: "left",
                 background: "transparent", border: "none", cursor: "pointer",
                 padding: "8px 12px", fontSize: 13, fontFamily: "inherit",
                 color: "var(--sp-navy, #16527E)", textDecoration: "none",
                 boxSizing: "border-box" };
  const hint = { display: "block", fontSize: 11.5, color: "var(--muted)",
                 marginTop: 1 };
  return (
    <span ref={box} style={{ position: "relative", display: "inline-block",
                             ...style }}>
      <button type="button" aria-haspopup="menu" aria-expanded={open}
              style={{ ...ghostButton, padding: "3px 12px", fontSize: 12.5 }}
              onClick={() => setOpen(!open)}>
        {label} ▾</button>
      {said && (
        <span role="status"
              style={{ position: "absolute", right: 0, top: "100%",
                       marginTop: 4, fontSize: 12, whiteSpace: "nowrap",
                       background: "#16222c", color: "#fff", borderRadius: 6,
                       padding: "3px 8px", zIndex: 30 }}>{said}</span>)}
      {open && (
        <div role="menu" className="share-menu"
             style={{ position: "absolute", right: 0, top: "100%",
                      marginTop: 4, minWidth: 240, background: "#fff",
                      border: "1px solid var(--line)", borderRadius: 8,
                      boxShadow: "0 8px 24px rgba(0,0,0,0.14)", zIndex: 30,
                      padding: "4px 0" }}>
          {items.map((x) => {
            const look = x.danger ? { ...item, color: "#a3271b" } : item;
            const inner = (<>{x.label}
              {x.hint && <span style={hint}>{x.hint}</span>}</>);
            return x.href ? (
              <a key={x.label} role="menuitem" href={x.href} target="_blank"
                 rel="noreferrer" style={look}
                 onClick={() => setOpen(false)}>{inner}</a>
            ) : (
              <button key={x.label} type="button" role="menuitem"
                      style={look}
                      onClick={() => { setOpen(false); x.onClick(); }}>
                {inner}</button>);
          })}
        </div>)}
    </span>
  );
}

export default function ShareMenu({ docRef, pdfHref, pdfLabel = "PDF",
                                    extra = [], style }) {
  const [said, setSaid] = useState(null);

  async function copyLink() {
    try {
      await navigator.clipboard.writeText(docLink(docRef));
      setSaid("Link copied");
    } catch { setSaid("Could not copy — select the address bar instead"); }
    setTimeout(() => setSaid(null), 2500);
  }

  return (
    <MenuButton label="Share" said={said} style={style} items={[
      { label: "Copy link", hint: `Opens ${docRef} for anyone signed in`,
        onClick: copyLink },
      ...(pdfHref ? [{ label: pdfLabel, href: pdfHref,
                       hint: "Opens the document to save or send" }] : []),
      ...extra,
    ]} />
  );
}
