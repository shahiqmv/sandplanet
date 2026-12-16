import { useEffect, useState } from "react";
import { BalanceNote, PartAmount, PrRowPicker, closeBalance, partBody, pickedAmount } from "./PartPayment.jsx";
import Discussion from "./Discussion.jsx";
import { raisedVouchers } from "./raisedVouchers.js";
import { api, apiUpload } from "./api.js";
import { Btn, RefStamp, StatusChip, card, ghostButton, inputStyle, td, th }
  from "./ui.jsx";

// Payment Voucher workspace (M6d). Finance batches Director-approved
// requisitions (PR / PYR) onto a voucher; a signatory approves the batch
// or queries individual lines. Approval is the commitment point. After
// approval Finance records the actual disbursements (transfer slip / cheque)
// per line from here, reusing the per-document payment endpoints.
// Import orders (IPR) authorise on the voucher but are paid on the Import
// Payments page (milestones), so they're not settled here.

const money = (v) => v == null ? "—"
  : Number(v).toLocaleString("en-US", { minimumFractionDigits: 2 });
const cur = (v, c) => `${c || "MVR"} ${money(v)}`;

// Finance shares a voucher in the payments group as a screenshot of this
// page, which shows the IPR number and the amount and not who is being paid;
// the PDF is there but nobody opens it to screenshot it (owner 2026-11-16).
// The Copy button fetches the letterhead voucher as a picture and puts it on
// the clipboard, ready to paste into the chat. Where the browser can't take
// an image on the clipboard, the picture is downloaded instead.
async function copyVoucherImage(ref) {
  const fetchBlob = () =>
    fetch(`/api/v1/payment-vouchers/${ref}/png`, { credentials: "include" })
      .then((r) => {
        if (!r.ok) throw new Error(`Couldn't build the picture (${r.status})`);
        return r.blob();
      });
  if (navigator.clipboard && window.ClipboardItem && window.isSecureContext) {
    try {
      // a promise, not a blob: Safari only allows the write when the item is
      // created inside the click, before anything has been awaited
      await navigator.clipboard.write([
        new ClipboardItem({ "image/png": fetchBlob() })]);
      return "Copied";
    } catch { /* no image clipboard here — hand over the file instead */ }
  }
  const blob = await fetchBlob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${ref}.png`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  return "Downloaded";
}

function CopyVoucherButton({ pv }) {
  const [state, setState] = useState("");
  async function go(e) {
    e.stopPropagation();
    setState("…");
    try {
      setState(await copyVoucherImage(pv.ref));
    } catch (err) {
      setState(err.message || "Couldn't copy");
    }
    setTimeout(() => setState(""), 2500);
  }
  return (
    <button type="button" onClick={go} disabled={state === "…"}
      title="Copy the voucher as a picture to paste in a chat"
      style={{ ...ghostButton, fontSize: 13, padding: "3px 10px" }}>
      {state || "📋 Copy"}</button>
  );
}

const mono = { fontFamily: "var(--font-mono)" };
// The voucher's own date. It was in the payload all along and shown nowhere,
// so a page of 574 vouchers gave no sense of when any of them was raised
// (owner 2026-08-29).
// today, as the date inputs write it, on the user's own clock
const todayIso = () => new Date().toLocaleDateString("en-CA");
const shortDate = (d) => (d
  ? new Date(d).toLocaleDateString(undefined,
      { day: "2-digit", month: "short", year: "numeric" })
  : "—");
// A submitted voucher waits on the accountant, a checked one on the
// signatory (owner 2026-11-16). While the company has no accountant, a
// submission lands as checked, so the accountant tab simply stays empty.
const TABS = [["all", "All"], ["DRAFT", "Draft"],
              ["SUBMITTED", "Awaiting accountant"],
              ["CHECKED", "Awaiting signatory"], ["APPROVED", "Approved"]];

// A voucher line's human description varies by source document type
function lineDetail(l) {
  if (l.doc_type === "IPR") return "Overseas order — paid on Import Payments";
  if (l.doc_type === "MILESTONE")
    return `Overseas TT · ${l.milestone_label || l.purpose || ""} `
      + "— paid on Import Payments";
  if (l.doc_type === "PR") return "Procurement — pay each vendor";
  // Voiding a voucher lets go of the milestone it held, so the line is left
  // with only the words of what it was for (owner 2026-09-01).
  if (l.doc_type === "RELEASED")
    return `${l.purpose || "Released"} — released when this voucher was voided`;
  return [l.payee, l.purpose].filter(Boolean).join(" · ");
}

// The same line on the signatory's batch card: WHO is paid comes first, since
// they are deciding without opening the voucher (owner 2026-09-30).
function cardDetail(l) {
  if (l.doc_type === "PR")
    return [l.payee, "Procurement"].filter(Boolean).join(" · ");
  if (l.doc_type === "MILESTONE")
    return [l.payee, `Overseas TT · ${l.milestone_label || l.purpose || ""}`]
      .filter(Boolean).join(" · ");
  return lineDetail(l);
}

// A stable pick key for an awaiting row (docs by ref, milestones by id)
// a line paying part of what is owed says so (owner 2026-10-27)
const partNote = (l) => (l.is_part ? (
  <span style={{ display: "block", fontSize: 10.5, color: "#8a6d00", fontWeight: 600 }}>
    part of {money(l.full_amount)}</span>) : null);

const awKey = (d) => d.kind === "MILESTONE" ? `M:${d.milestone_id}`
  : d.kind === "PAYABLE" ? `P:${d.payable_id}` : d.ref;

// Finding a requisition among the ones awaiting a voucher (owner 2026-11-17:
// Finance scrolled the list for a PR or PYR number). Every word typed must
// appear somewhere on the row: its number (with or without the dashes), the
// payee, the suppliers on a PR, the purpose, the site or the cost head.
const AW_TYPE_LABEL = { PR: "PR", PYR: "PYR", IPR: "IPR", MILESTONE: "TT" };
function awHaystack(d) {
  const ref = String(d.ref || "");
  return [ref, ref.replace(/[-\s]/g, ""), d.payee, d.purpose, d.site_code,
          d.cost_head, d.doc_type,
          ...(d.pr_rows || []).map((r) => r.vendor)]
    .filter(Boolean).join(" ").toLowerCase();
}
function awMatches(d, q) {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const hay = awHaystack(d);
  return words.every((w) => hay.includes(w)
    || hay.includes(w.replace(/[-\s]/g, "")));
}

export default function PaymentVouchersPage({ me, onOpenDoc, openRef }) {
  const isFinance = ["FINANCE", "ADMIN"].includes(me.role);
  const isSignatory = ["SIGNATORY", "ADMIN"].includes(me.role);
  // the accountant: a Finance user with the access added (owner 2026-11-16)
  const holdsAccountant = (me.extra_roles || []).includes("ACCOUNTANT");
  const isAccountant = me.role === "ADMIN" || holdsAccountant;

  const [awaiting, setAwaiting] = useState([]);
  const [awQ, setAwQ] = useState("");            // search the awaiting list
  const [raised, setRaised] = useState(null);    // "3 vouchers raised, …"
  const [awType, setAwType] = useState("all");   // PR / PYR / … filter
  const [vouchers, setVouchers] = useState([]);
  const [vTotal, setVTotal] = useState(0);       // matches on the server
  const [vHasMore, setVHasMore] = useState(false);
  const [vq, setVq] = useState("");              // voucher search box
  const [vSearch, setVSearch] = useState("");    // the search on screen
  const [picked, setPicked] = useState({});     // source ref -> bool
  // part payment (owner 2026-10-27): what this voucher pays of each, and
  // for a PR the suppliers it pays now
  const [partAmt, setPartAmt] = useState({});   // awKey -> amount typed
  const [prPick, setPrPick] = useState({});     // PR ref -> [row ids]
  // Opened straight from My Tasks: expand that voucher rather than dropping
  // the signatory on the list to hunt for it (owner 2026-08-16).
  const [open, setOpen] = useState(openRef || null);
  // A signatory opens on what is waiting for them and Finance on what they
  // are building. "All" put 800 vouchers, approved and paid included, in
  // front of the signatory, who then hunted for the handful to sign (owner
  // 2026-09-17). Approving a voucher drops it off the Awaiting tab; it is
  // found again under Approved.
  const [tab, setTab] = useState(
    me.role === "SIGNATORY" ? "CHECKED"
      : isAccountant && me.role !== "ADMIN" ? "SUBMITTED"
        : isFinance ? "DRAFT" : "all");
  const [counts, setCounts] = useState({});
  const [checkRequired, setCheckRequired] = useState(true);
  const [queries, setQueries] = useState({});    // line_id -> bool
  // Batch approval (owner 2026-09-30): the signatory ticks vouchers on the
  // "Awaiting signatory" tab and approves them together.
  const [ticked, setTicked] = useState({});      // PV ref -> bool
  const [batchResult, setBatchResult] = useState(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [banks, setBanks] = useState([]);        // company bank accounts
  const [debitPick, setDebitPick] = useState(""); // debit account for a new PV

  // Inline payment form: one active target at a time
  const [payKey, setPayKey] = useState(null);    // "pyr:REF" | "pr:REF:LINEID"
  const [payRef, setPayRef] = useState("");
  const [payAmount, setPayAmount] = useState("");
  const [payVariance, setPayVariance] = useState("");
  // The MVR/USD rate is a peg held in Company settings, shown here but never
  // entered per payment (owner 2026-08-13).
  const [companyFx, setCompanyFx] = useState(null);
  const [paySlip, setPaySlip] = useState(null);
  // The day the money left the bank, which the books and the bank
  // reconciliation go by — not the day the slip is filed (accounts
  // 2026-12-02). It opens on the day the accountant checked the voucher.
  const [payDate, setPayDate] = useState("");

  // The signatory's queue loads a full batch at a time, so "select all"
  // covers what is waiting rather than the first screenful.
  const VPAGE = isSignatory && tab === "CHECKED" ? 100 : 25;
  // Load a page of vouchers, filtered server-side by the status tab, or a
  // search (PV, PR, PYR, IPR, supplier, transfer ref) across every status —
  // a search for PR-028 from the Submitted tab must still find its approved
  // voucher. reset=true restarts at the top; otherwise it appends (Load more).
  const loadVouchers = (reset = true, query = vSearch) => {
    const offset = reset ? 0 : vouchers.length;
    const p = new URLSearchParams({ limit: String(VPAGE),
                                    offset: String(offset) });
    if (query) p.set("q", query);
    else if (tab !== "all") p.set("status", tab);
    return api(`/payment-vouchers?${p.toString()}`).then((r) => {
      // a voucher raised since the last page was fetched pushes the rest
      // down one, so the next page can repeat a row already on screen
      const have = new Set(vouchers.map((v) => v.ref));
      setVouchers(reset ? r.vouchers
        : [...vouchers, ...r.vouchers.filter((v) => !have.has(v.ref))]);
      setVTotal(r.total);
      setVHasMore(r.has_more);
      setCounts(r.counts || {});
      if (r.check_required != null) setCheckRequired(r.check_required);
    }).catch((e) => setError(e.message));
  };
  const reload = () => {
    setError(null);
    if (isFinance) {
      api("/finance/awaiting-voucher").then(setAwaiting)
        .catch((e) => setError(e.message));
    }
    loadVouchers(true);
  };
  useEffect(reload, []);
  // After working on ONE voucher — a slip filed, a payment recorded, a date
  // put right, a check or an approval — only that voucher is fetched again
  // and put back where it was. Reloading the list from the top threw away
  // everything brought in with "Load more", so accounts working down the
  // list had to find their place again after every slip (accounts
  // 2026-12-02). A voucher that has left the tab on screen (checked,
  // approved) drops out of it; the tabs' counts come with the voucher.
  const refreshVoucher = (ref = open) => {
    if (!ref) { reload(); return; }
    setError(null);
    if (isFinance) {
      api("/finance/awaiting-voucher").then(setAwaiting)
        .catch((e) => setError(e.message));
    }
    api(`/payment-vouchers/${encodeURIComponent(ref)}`).then((r) => {
      const { counts: n, check_required: check, ...pv } = r;
      const stays = !!vSearch || tab === "all" || pv.status === tab;
      if (!stays && vouchers.some((v) => v.ref === ref))
        setVTotal((t) => Math.max(0, t - 1));
      setVouchers((list) => (stays
        ? list.map((v) => (v.ref === ref ? pv : v))
        : list.filter((v) => v.ref !== ref)));
      // the window still open on it shows what was just done
      setOpenPv((cur) => (cur && cur.ref === ref ? pv : cur));
      if (n) setCounts(n);
      if (check != null) setCheckRequired(check);
    }).catch((e) => setError(e.message));
  };
  // Refetch from the top whenever the status tab changes.
  useEffect(() => {
    setVq(""); setVSearch(""); loadVouchers(true, ""); setTicked({});
  }, [tab]);   // eslint-disable-line
  // The company MVR/USD rate: prefills the field and calibrates the warning.
  useEffect(() => {
    api("/fx/usd-rate").then((r) => {
      setCompanyFx(Number(r.rate));
    }).catch(() => {});
  }, []);
  useEffect(() => {
    if (isFinance)
      api("/receivables/bank-accounts?active=1")
        .then((r) => setBanks(r.accounts)).catch(() => {});
  }, [isFinance]);

  // The voucher on screen. It may not be in the loaded page at all — a
  // signatory following a link from My Tasks to PV-113 of 574 — so it is
  // fetched on its own rather than hoping it was in the first 25.
  const [openPv, setOpenPv] = useState(null);
  useEffect(() => {
    if (!open) { setOpenPv(null); return; }
    const known = vouchers.find((v) => v.ref === open);
    if (known) { setOpenPv(known); return; }
    api(`/payment-vouchers/${encodeURIComponent(open)}`)
      .then((r) => setOpenPv(r || null))
      .catch(() => setOpenPv(null));
  }, [open, vouchers]);

  // Arriving from My Tasks while the page is already mounted must still open
  // the voucher — as a mount-time initial value it did nothing, which is how
  // a signatory ended up looking at the whole list (owner 2026-08-29).
  useEffect(() => {
    if (openRef) openVoucher(openRef);
  }, [openRef]);   // eslint-disable-line react-hooks/exhaustive-deps

  const pickedRows = awaiting.filter((d) => picked[awKey(d)]);
  const pickedTotal = pickedRows.reduce(
    (s, d) => s + pickedAmount(d, partAmt, prPick, awKey), 0);
  const pickedCurrencies = [...new Set(pickedRows.map(
    (d) => d.currency || "MVR"))];
  const mixed = pickedCurrencies.length > 1;
  // Requisitions (PR/PYR/overseas-TT) flow here automatically once approved;
  // credit payables are shown in their own section so Finance can choose which
  // invoice to pay rather than seeing them all queued as pending (owner 07-15).
  const reqAwaiting = awaiting.filter((d) => d.kind !== "PAYABLE");
  const payables = awaiting.filter((d) => d.kind === "PAYABLE");
  const awTypeOf = (d) => (d.kind === "MILESTONE" ? "MILESTONE" : d.doc_type);
  const awTypes = [...new Set(reqAwaiting.map(awTypeOf))].sort();
  const awShown = reqAwaiting.filter((d) =>
    (awType === "all" || awTypeOf(d) === awType) && awMatches(d, awQ));
  // a ticked row the search has hidden is still on the voucher — say so
  const pickedHidden = pickedRows.filter((d) => d.kind !== "PAYABLE"
    && !awShown.includes(d)).length;
  const shown = vouchers;               // already filtered server-side
  const batchMode = isSignatory && tab === "CHECKED";
  // What the signatory can approve: a voucher the accountant has checked,
  // or, while the company has no accountant, a submitted one. This still
  // looked only for SUBMITTED after the accountant step came in, so the
  // batch band found nothing on the "Awaiting signatory" tab and vanished
  // (owner 2026-11-19).
  const approvable = batchMode
    ? shown.filter((pv) => !pv.is_void && (pv.status === "CHECKED"
        || (pv.status === "SUBMITTED" && !checkRequired))) : [];
  const tickedPvs = approvable.filter((pv) => ticked[pv.ref]);
  const tickedTotals = tickedPvs.reduce((acc, pv) => {
    acc[pv.currency] = (acc[pv.currency] || 0) + Number(pv.total || 0);
    return acc;
  }, {});
  const totalsText = Object.entries(tickedTotals)
    .map(([c, v]) => cur(v, c)).join(" + ");
  const allTicked = approvable.length > 0
    && tickedPvs.length === approvable.length;

  const run = async (fn) => {
    setBusy(true); setError(null);
    try { await fn(); } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  };

  const createVoucher = () => run(async () => {
    if (mixed) throw new Error("A voucher must be a single currency — "
      + "deselect one currency.");
    const source_refs = pickedRows.filter(
      (d) => d.kind !== "MILESTONE" && d.kind !== "PAYABLE").map((d) => d.ref);
    const milestone_ids = pickedRows.filter((d) => d.kind === "MILESTONE")
      .map((d) => d.milestone_id);
    const payable_ids = pickedRows.filter((d) => d.kind === "PAYABLE")
      .map((d) => d.payable_id);
    const pv = await api("/payment-vouchers",
              { method: "POST", body: { source_refs, milestone_ids,
                                        payable_ids,
                                        ...partBody(pickedRows, partAmt, prPick, awKey),
                                        bank_account_id: debitPick || null } });
    setRaised(`${raisedVouchers(pv)}. Open each one below to submit it.`);
    setPicked({}); setPartAmt({}); setPrPick({}); setDebitPick(""); reload();
  });

  // Active bank accounts whose currency fits the picked payments.
  const debitOptions = banks.filter(
    (b) => !mixed && (!b.currency || !pickedCurrencies.length
                      || b.currency === pickedCurrencies[0]));

  const voucherAction = (ref, action, body) => run(async () => {
    await api(`/payment-vouchers/${ref}/actions/${action}`,
              { method: "POST", body: body || {} });
    setOpen(null); setQueries({}); setNote(""); refreshVoucher(ref);
  });

  const approveTicked = () => {
    if (!tickedPvs.length) return;
    if (!window.confirm(
      `Approve ${tickedPvs.length} voucher${tickedPvs.length === 1 ? "" : "s"}`
      + ` — ${totalsText}?\n\nEvery line on them is approved. To query a `
      + "line, open that voucher on its own instead.")) return;
    run(async () => {
      const r = await api("/payment-vouchers/batch-approve", {
        method: "POST",
        body: { items: tickedPvs.map((pv) => ({
          ref: pv.ref, total: pv.total, lines: pv.lines.length })) } });
      setBatchResult(r);
      setTicked({});
      reload();
    });
  };

  const approve = (pv) => {
    const queried_ids = pv.lines
      .filter((l) => queries[l.line_id]).map((l) => l.line_id);
    if (queried_ids.length && !note.trim()) {
      setError("Add a note explaining the query before approving.");
      return;
    }
    voucherAction(pv.ref, "approve", { queried_ids, note });
  };

  const voidVoucher = (pv) => {
    const reason = window.prompt(
      `Void ${pv.ref}? This reverses its commitments and returns the `
      + "requisitions to be re-vouchered. Reason:");
    if (reason && reason.trim()) voucherAction(pv.ref, "void", { reason });
  };

  // An authorised (approved) voucher takes two hands: Finance requests the
  // void with a reason, a signatory then authorises (or declines) it.
  // A voucher with payments recorded can be voided too: the payments are
  // reversed first, so its requests can be paid again (owner 2026-10-27).
  const paidNote = (pv) => (pv.paid_count > 0
    ? ` ${pv.paid_count} payment${pv.paid_count === 1 ? " is" : "s are"} already recorded on it — `
      + "they will be reversed (taken off the books), and the Director is told."
    : "");
  const requestVoid = (pv) => {
    const reason = window.prompt(
      `Request to void ${pv.ref}? A signatory must authorise the reversal.${paidNote(pv)} `
      + "Reason:");
    if (reason && reason.trim())
      voucherAction(pv.ref, "request-void", { reason });
  };

  const authoriseVoid = (pv) => {
    if (window.confirm(
      `Authorise the void of ${pv.ref}? This reverses its commitments and `
      + `returns the requisitions to be re-vouchered.${paidNote(pv)}`))
      voucherAction(pv.ref, "void", {});
  };

  const declineVoid = (pv) => {
    if (window.confirm(`Decline the void request on ${pv.ref}?`))
      voucherAction(pv.ref, "decline-void", {});
  };

  // Opening a voucher used to expand it in place, so a signatory scrolled a
  // 574-row page to find the one they had just been sent, worked on it, and
  // scrolled again for the next. It opens in its own window now, and closes
  // itself once the decision is made (owner 2026-08-29).
  const openVoucher = (ref) => {
    setOpen(ref || null);
    setQueries({}); setNote(""); setError(null); cancelPay();
  };
  const closeVoucher = () => openVoucher(null);

  const perms = (pv) => {
    const live = !pv.is_void;   // paid ones too: the void reverses the payments
    return {
      canSubmit: isFinance && pv.status === "DRAFT",
      // the accountant's check sits between submission and the signatory;
      // the preparer may not check their own voucher (the server refuses)
      canCheck: isAccountant && pv.status === "SUBMITTED",
      canApprove: isSignatory && (pv.status === "CHECKED"
        || (pv.status === "SUBMITTED" && !checkRequired)),
      canPay: isFinance && pv.status === "APPROVED",
      // Void (owner 2026-07-16). A submitted-but-unauthorised voucher
      // Finance voids directly with a reason. An authorised one is a
      // two-step: Finance requests the void, a signatory authorises it.
      canVoid: live && ["SUBMITTED", "CHECKED"].includes(pv.status)
        && (isFinance || isSignatory),
      canRequestVoid: live && pv.status === "APPROVED" && isFinance
        && !pv.void_requested,
      canAuthoriseVoid: live && pv.status === "APPROVED" && isSignatory
        && pv.void_requested,
      payable: pv.lines.filter((l) => l.status === "APPROVED"
        && l.doc_type !== "IPR" && l.doc_type !== "MILESTONE"
        && l.doc_type !== "RELEASED"),
    };
  };

  const renderVoucherBody = (pv) => {
    const { canSubmit, canCheck, canApprove, canPay, canVoid,
            canRequestVoid, canAuthoriseVoid, payable } = perms(pv);
    return (
                  <div style={{ padding: "4px 16px 16px" }}>
                    <div style={{ overflowX: "auto" }}>
                      <table style={{ width: "100%",
                                      borderCollapse: "collapse" }}>
                        <thead><tr>
                          {canApprove && <th style={{ ...th, width: 54,
                            textAlign: "center" }}>Query</th>}
                          <th style={th}>Ref</th><th style={th}>Site</th>
                          <th style={th}>Detail</th>
                          <th style={{ ...th, textAlign: "right" }}>
                            Amount ({pv.currency})</th>
                          <th style={th}></th>
                        </tr></thead>
                        <tbody>
                          {pv.lines.map((l) => (
                            <tr key={l.line_id}>
                              {canApprove && (
                                <td style={{ ...td, textAlign: "center" }}>
                                  <input type="checkbox"
                                         checked={!!queries[l.line_id]}
                                         onChange={(e) => setQueries({
                                           ...queries,
                                           [l.line_id]: e.target.checked })} />
                                </td>
                              )}
                              <td style={td}>
                                {l.ref === "—" ? (
                                  <span style={{ color: "var(--muted)" }}>
                                    —</span>
                                ) : (
                                  <a href="#" onClick={(e) => {
                                       e.preventDefault(); onOpenDoc(l.ref); }}
                                     style={{ textDecoration: "none" }}>
                                    <RefStamp small>{l.ref}</RefStamp></a>
                                )}
                              </td>
                              <td style={td}>{l.site_code}</td>
                              <td style={{ ...td, color: (l.doc_type === "IPR"
                                || l.doc_type === "MILESTONE")
                                ? "#8a6d00"
                                : l.doc_type === "RELEASED"
                                ? "var(--muted)" : "inherit" }}>
                                {lineDetail(l)}</td>
                              <td style={{ ...td, textAlign: "right", ...mono }}>
                                {money(l.amount)}{partNote(l)}</td>
                              <td style={td}>
                                {l.status !== "INCLUDED"
                                  ? <StatusChip status={l.status} /> : ""}
                                {l.query_note && (
                                  <div style={{ fontSize: 11.5,
                                                color: "var(--red-fg)" }}>
                                    {l.query_note}</div>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>

                    {canApprove && (
                      <div style={{ marginTop: 12, background: "#fff",
                        border: "1px solid var(--line)", borderRadius: 8,
                        padding: 12 }}>
                        <textarea rows={2} value={note}
                          onChange={(e) => setNote(e.target.value)}
                          placeholder="Note to the raiser for any queried line"
                          style={{ ...inputStyle, width: "100%" }} />
                        <div style={{ display: "flex", gap: 10, marginTop: 10,
                                      alignItems: "center", flexWrap: "wrap" }}>
                          <Btn variant="primary" disabled={busy}
                               onClick={() => approve(pv)}>
                            Approve voucher</Btn>
                          <span style={{ fontSize: 12.5,
                                         color: "var(--muted)" }}>
                            Ticked lines go back to their raiser; the rest are
                            authorised.</span>
                        </div>
                      </div>
                    )}

                    {canCheck && (
                      <div style={{ marginTop: 12, background: "#fff",
                        border: "1px solid var(--line)", borderRadius: 8,
                        padding: 12 }}>
                        <textarea rows={2} value={note}
                          onChange={(e) => setNote(e.target.value)}
                          placeholder="Note (required to return the voucher to the preparer)"
                          style={{ ...inputStyle, width: "100%" }} />
                        <div style={{ display: "flex", gap: 10, marginTop: 10,
                                      alignItems: "center", flexWrap: "wrap" }}>
                          <Btn variant="primary" disabled={busy}
                               onClick={() => voucherAction(pv.ref, "check",
                                                            { note })}>
                            Check — send to signatory</Btn>
                          <Btn variant="secondary" disabled={busy}
                               onClick={() => {
                                 if (!note.trim()) {
                                   setError("Say what needs changing before "
                                            + "returning the voucher.");
                                   return;
                                 }
                                 voucherAction(pv.ref, "return", { note });
                               }}>
                            Return to preparer</Btn>
                          <span style={{ fontSize: 12.5,
                                         color: "var(--muted)" }}>
                            Checked by someone other than the preparer.</span>
                        </div>
                      </div>
                    )}

                    {canSubmit && (
                      <div style={{ display: "flex", gap: 10, marginTop: 12 }}>
                        <Btn variant="primary" disabled={busy}
                             onClick={() => voucherAction(pv.ref, "submit")}>
                          {/* the accountant's own vouchers are checked as
                              they are submitted (owner 2026-11-16) */}
                          {checkRequired && !holdsAccountant
                            ? "Submit to accountant"
                            : "Submit to signatory"}</Btn>
                        <Btn variant="secondary" disabled={busy}
                             onClick={() => voucherAction(pv.ref, "cancel")}>
                          Cancel</Btn>
                      </div>
                    )}

                    {canVoid && (
                      <div style={{ marginTop: 12 }}>
                        <button disabled={busy} onClick={() => voidVoucher(pv)}
                          style={{ ...ghostButton, color: "#c0392b",
                                   borderColor: "#e3b7b0" }}>
                          Void voucher</button>
                      </div>
                    )}
                    {canRequestVoid && (
                      <div style={{ marginTop: 12 }}>
                        <button disabled={busy}
                          onClick={() => requestVoid(pv)}
                          style={{ ...ghostButton, color: "#c0392b",
                                   borderColor: "#e3b7b0" }}>
                          Request void</button>
                        <span style={{ fontSize: 12, color: "var(--muted)",
                                       marginLeft: 10 }}>
                          a signatory must authorise; blocked once any line is
                          paid
                        </span>
                      </div>
                    )}
                    {pv.void_requested && (
                      <div style={{ marginTop: 12, padding: "10px 12px",
                                    background: "#fdf3e7", borderRadius: 8,
                                    border: "1px solid #f0d9b5" }}>
                        <p style={{ margin: 0, fontSize: 13, color: "#8a5a00" }}>
                          Void requested{pv.void_requested_by
                            ? ` by ${pv.void_requested_by}` : ""}
                          {pv.void_reason ? ` — ${pv.void_reason}` : ""}
                        </p>
                        {canAuthoriseVoid && (
                          <div style={{ display: "flex", gap: 10,
                                        marginTop: 10 }}>
                            <button disabled={busy}
                              onClick={() => authoriseVoid(pv)}
                              style={{ ...ghostButton, color: "#c0392b",
                                       borderColor: "#e3b7b0" }}>
                              Authorise void</button>
                            <button disabled={busy}
                              onClick={() => declineVoid(pv)}
                              style={ghostButton}>
                              Decline</button>
                          </div>
                        )}
                      </div>
                    )}
                    {pv.is_void && pv.void_reason && (
                      <p style={{ marginTop: 10, fontSize: 13,
                                  color: "#b0402f" }}>
                        Voided — {pv.void_reason}</p>
                    )}

                    {/* Finance disbursement — record each payment + slip */}
                    {canPay && payable.length > 0 && (
                      <div style={{ marginTop: 14 }}>
                        <h4 style={{ margin: "0 0 4px", fontSize: 14,
                                     color: "var(--navy)" }}>
                          Record payments</h4>
                        {payable.map((l) => (
                          <div key={l.line_id}
                               style={{ borderTop: "1px solid var(--line)",
                                        padding: "10px 0" }}>
                            {l.doc_type === "PYR" && (
                              <PayLinePyr l={l} payKey={payKey}
                                startPay={(k, a) => startPay(k, a,
                                                             pv.checked_on)}
                                paidOn={<PaidOn l={l} busy={busy}
                                  onSave={(on) => redate(pv.ref, l.line_id,
                                                         on)} />}
                                form={payFormFields({ amount: true,
                                  usd: l.currency === "USD",
                                  onSave: () => payPyr(l.ref, l.amount,
                                    l.currency === "USD") })} />
                            )}
                            {l.doc_type === "PR" && (
                              <PayLinePr l={l} payKey={payKey}
                                startPay={(k, a) => startPay(k, a,
                                                             pv.checked_on)}
                                paidOn={<PaidOn l={l} busy={busy}
                                  onSave={(on) => redate(pv.ref, l.line_id,
                                                         on)} />}
                                rowPaidOn={(row) => (
                                  <PaidOn l={row} busy={busy} short
                                    onSave={(on) => redate(pv.ref, l.line_id,
                                                           on, row.line_id)} />)}
                                fields={(row) => payFormFields({
                                  onSave: () => payVendor(l.ref,
                                                          row.line_id) })} />
                            )}
                            {l.doc_type === "PAYABLE" && (
                              <div>
                                <div style={{ display: "flex", gap: 10,
                                  alignItems: "baseline", flexWrap: "wrap" }}>
                                  <strong>{l.payee}</strong>
                                  <span style={{ fontSize: 12.5,
                                    color: "var(--muted)" }}>{l.purpose}</span>
                                  <span style={{ marginLeft: "auto",
                                    fontFamily: "var(--mono, monospace)" }}>
                                    {l.currency || "MVR"} {money(l.amount)}</span>
                                </div>
                                {/* A paid payable says so, as a PR or PYR line
                                    does: twenty "MANAS HARDWARE" rows all
                                    offering Record payment hid the three
                                    still unpaid on PV-1315 (owner 2026-11-01). */}
                                {l.paid ? (
                                  <div style={{ marginTop: 6, fontSize: 13,
                                    display: "flex", gap: 10,
                                    alignItems: "center", flexWrap: "wrap" }}>
                                    <span style={{ color: "var(--green-fg)" }}>
                                      ✓ paid · {l.payment_ref || "—"}</span>
                                    <PaidOn l={l} busy={busy}
                                      onSave={(on) => redate(pv.ref,
                                                             l.line_id, on)} />
                                    {l.slip_url ? (
                                      <a href={l.slip_url} target="_blank"
                                         rel="noreferrer">slip</a>
                                    ) : (
                                      <label style={{ color: "var(--link, var(--sky))",
                                        cursor: "pointer" }}>
                                        Attach slip
                                        <input type="file"
                                          style={{ display: "none" }}
                                          onChange={(e) => e.target.files[0]
                                            && filePayableSlip(pv.ref,
                                              l.payable_id, e.target.files[0])} />
                                      </label>
                                    )}
                                  </div>
                                ) : payKey === `pay:${l.payable_id}`
                                  ? payFormFields({ onSave: () =>
                                      settlePayable(pv.ref, l.payable_id) })
                                  : (
                                    <div style={{ marginTop: 6 }}>
                                      <Btn variant="primary"
                                        onClick={() => startPay(
                                          `pay:${l.payable_id}`, null,
                                          pv.checked_on)}>
                                        Record payment</Btn>
                                    </div>
                                  )}
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                    {canPay && pv.lines.some((l) => (l.doc_type === "IPR"
                      || l.doc_type === "MILESTONE")
                      && l.status === "APPROVED") && (
                      <p style={{ marginTop: 10, fontSize: 12.5,
                                  color: "#8a6d00" }}>
                        Overseas orders and TTs authorised on this voucher are
                        executed on the <strong>Import Payments</strong> page
                        against their milestones, not here.</p>
                    )}

                    {pv.approvals?.length > 0 && (
                      <div style={{ marginTop: 14, paddingTop: 10,
                        borderTop: "1px solid var(--line)" }}>
                        {pv.approvals.map((a, i) => (
                          <div key={i} style={{ fontSize: 12.5,
                            color: "var(--muted)", padding: "2px 0" }}>
                            <strong style={{ color: "var(--navy)" }}>
                              {a.action}</strong> — {a.by} ({a.role})
                            {a.comment ? ` · ${a.comment}` : ""}</div>
                        ))}
                      </div>
                    )}
                  </div>
    );
  };

  // ---- payment recording (reuses the per-document endpoints) ----------
  // No setPayFx here: the per-payment FX field was removed when the rate
  // became a peg in Company settings (owner 2026-08-13) and these two calls
  // were left behind, referencing a setter that does not exist. From a click
  // handler React logs that and carries on, so it sat unnoticed; called from
  // an effect it unmounts the whole tree and the page goes blank, which is
  // how it finally showed itself (2026-08-29).
  const startPay = (key, amount, on) => {
    setPayKey(key); setPayRef(""); setPayVariance("");
    setPayAmount(amount != null ? String(amount) : ""); setPaySlip(null);
    setPayDate(on || todayIso());
  };
  const cancelPay = () => {
    setPayKey(null); setPayRef(""); setPayAmount(""); setPayVariance("");
    setPaySlip(null); setPayDate("");
  };
  // A payment recorded on the wrong day, put on the day the money left.
  // `rowId` names one supplier of a purchase request paid on the line;
  // without it every payment on the line moves.
  const redate = (pvRef, lineId, on, rowId) => run(async () => {
    await api(`/payment-vouchers/${pvRef}/actions/payment-date`,
              { method: "POST", body: { line_id: lineId, paid_date: on,
                                        ...(rowId ? { row_id: rowId } : {}) } });
    refreshVoucher(pvRef);
  });

  const payPyr = (ref, requested, isUsd) => run(async () => {
    if (!payRef.trim()) throw new Error("A payment reference is required.");
    const fd = new FormData();
    fd.append("amount_paid", payAmount || requested);
    fd.append("payment_ref", payRef);
    fd.append("variance_reason", payVariance);
    if (payDate) fd.append("paid_date", payDate);
    if (paySlip) fd.append("file", paySlip);
    await apiUpload(`/documents/${ref}/actions/pay`, fd);
    cancelPay(); refreshVoucher();
  });

  const payVendor = (prRef, lineId) => run(async () => {
    if (!payRef.trim()) throw new Error("A payment reference is required.");
    const fd = new FormData();
    fd.append("line_id", lineId);
    fd.append("payment_ref", payRef);
    if (payDate) fd.append("paid_date", payDate);
    if (paySlip) fd.append("file", paySlip);
    await apiUpload(`/pr/${prRef}/vendor-payment`, fd);
    cancelPay(); refreshVoucher();
  });

  // The slip goes with the payment — it used to be offered and never sent.
  const settlePayable = (pvRef, payableId) => run(async () => {
    if (!payRef.trim()) throw new Error("A payment reference is required.");
    const fd = new FormData();
    fd.append("payable_id", payableId);
    fd.append("payment_ref", payRef);
    if (payDate) fd.append("paid_date", payDate);
    if (paySlip) fd.append("file", paySlip);
    await apiUpload(`/payment-vouchers/${pvRef}/actions/settle-payable`, fd);
    cancelPay(); refreshVoucher(pvRef);
  });
  // A slip for a payable already paid, filed late.
  const filePayableSlip = (pvRef, payableId, file) => run(async () => {
    const fd = new FormData();
    fd.append("payable_id", payableId);
    fd.append("file", file);
    await apiUpload(`/payment-vouchers/${pvRef}/actions/payable-slip`, fd);
    refreshVoucher(pvRef);
  });

  const payFormFields = (opts = {}) => (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 8,
                  alignItems: "center", marginTop: 8, background: "#fff",
                  border: "1px solid var(--line)", borderRadius: 8,
                  padding: 10 }}>
      {opts.amount && (
        <input type="number" value={payAmount}
               onChange={(e) => setPayAmount(e.target.value)}
               placeholder="Amount paid"
               style={{ ...inputStyle, width: 130 }} />
      )}
      {opts.usd && companyFx != null && (
        /* Not an input: the MVR/USD rate is a peg set once in Company
           settings, not a per-payment decision (owner 2026-08-13). It was a
           box, and the converted amount kept getting typed into it. */
        <span style={{ fontSize: 12.5, color: "#556", whiteSpace: "nowrap" }}
              title="The company MVR/USD rate, set in Company settings">
          @ {companyFx} ={" "}
          <strong>MVR {Number(payAmount) > 0
            ? (Number(payAmount) * companyFx)
                .toLocaleString("en-US", { minimumFractionDigits: 2,
                                           maximumFractionDigits: 2 })
            : "—"}</strong>
        </span>
      )}
      <input value={payRef} onChange={(e) => setPayRef(e.target.value)}
             placeholder="Transfer / cheque ref"
             style={{ ...inputStyle, width: 180 }} />
      <label style={{ fontSize: 13, color: "var(--muted)" }}
             title={"The day the money left the bank. The books and the bank "
                    + "reconciliation go by this date, not by the day the "
                    + "slip is filed."}>
        Paid on <input type="date" value={payDate} max={todayIso()}
                       onChange={(e) => setPayDate(e.target.value)}
                       style={{ ...inputStyle, width: 150 }} /></label>
      <label style={{ fontSize: 13, color: "var(--muted)" }}>
        Slip <input type="file"
                    onChange={(e) => setPaySlip(e.target.files[0])} /></label>
      {opts.amount && (
        <input value={payVariance}
               onChange={(e) => setPayVariance(e.target.value)}
               placeholder="Variance reason (if amount differs)"
               style={{ ...inputStyle, width: 230 }} />
      )}
      <Btn variant="primary" disabled={busy} onClick={opts.onSave}>
        Save payment</Btn>
      <button onClick={cancelPay} style={ghostButton}>Cancel</button>
    </div>
  );

  const heading = { margin: 0, color: "var(--navy)", fontSize: 16,
                    fontWeight: 700 };

  // Selected-summary + Create button, shared by both picker sections so a
  // voucher can be raised from the requisition list or the payables list.
  const pickedBar = pickedRows.length > 0 && (
    <span style={{ marginLeft: "auto", display: "flex", gap: 12,
                   alignItems: "center" }}>
      <span style={{ fontSize: 13.5, color: mixed
        ? "var(--red-fg)" : "var(--navy)" }}>
        {pickedRows.length} selected ·{" "}
        {mixed
          ? <strong>mixed currency — pick one of {" "}
              {pickedCurrencies.join(" / ")}</strong>
          : <strong style={mono}>
              {cur(pickedTotal, pickedCurrencies[0])}</strong>}
      </span>
      <select value={debitPick} onChange={(e) => setDebitPick(e.target.value)}
        title="Bank account to pay from"
        style={{ ...inputStyle, padding: "4px 8px", fontSize: 13 }}>
        <option value="">Debit account…</option>
        {debitOptions.map((b) => (
          <option key={b.id} value={b.id}>
            {b.label}{b.currency ? ` (${b.currency})` : ""}</option>
        ))}
      </select>
      <Btn variant="primary" disabled={busy || mixed}
           title="One voucher is raised for each payee"
           onClick={createVoucher}>Create voucher</Btn>
    </span>
  );

  const pickerRow = (d) => {
    const key = awKey(d);
    const isMs = d.kind === "MILESTONE";
    return (
      <tr key={key} style={{ background: picked[key]
        ? "var(--sky-soft)" : "transparent" }}>
        <td style={{ ...td, textAlign: "center" }}>
          <input type="checkbox" checked={!!picked[key]}
                 onChange={(e) => setPicked(
                   { ...picked, [key]: e.target.checked })} />
        </td>
        <td style={td}>
          <a href="#" onClick={(e) => { e.preventDefault();
                                        onOpenDoc(d.ref); }}
             style={{ textDecoration: "none" }}>
            <RefStamp small>{d.ref}</RefStamp></a>
          {isMs && (
            <span style={{ marginLeft: 6, fontSize: 11,
              fontWeight: 600, color: "#8a6d00",
              background: "var(--amber-bg, #fff4e0)",
              padding: "1px 6px", borderRadius: 10 }}>
              overseas TT</span>
          )}
          {d.kind === "PAYABLE" && (
            <span style={{ marginLeft: 6, fontSize: 11,
              fontWeight: 600,
              color: d.overdue ? "#b0402f" : "#5a6b78",
              background: d.overdue ? "#f6e7e3" : "#eef3f7",
              padding: "1px 6px", borderRadius: 10 }}>
              credit payable{d.overdue ? " · overdue"
                : d.due_date ? ` · due ${d.due_date}` : ""}</span>
          )}
        </td>
        <td style={td}>{d.site_code}</td>
        <td style={{ ...td, whiteSpace: "nowrap" }}>{d.doc_date || d.due_date || "—"}</td>
        <td style={{ ...td, whiteSpace: "nowrap" }}>{d.approved_at || "—"}</td>
        <td style={td}>{d.payee}
          {picked[key] && d.doc_type === "PR" && (
            <PrRowPicker row={d} chosen={prPick[d.ref]}
                         onChange={(ids) => setPrPick({ ...prPick, [d.ref]: ids })} />)}
        </td>
        <td style={td}>{d.cost_head}</td>
        <td style={{ ...td, textAlign: "right", ...mono }}>
          {cur(d.amount, d.currency)}
          <BalanceNote row={d} />
          {picked[key] && d.doc_type !== "PR" && (
            <PartAmount row={d} value={partAmt[key] ?? ""}
                        onChange={(v) => setPartAmt({ ...partAmt, [key]: v })} />)}
          {!picked[key] && isFinance && Number(d.paid_so_far) > 0 && (
            <div><a href="#" style={{ fontSize: 11 }}
                    onClick={(e) => { e.preventDefault();
                      run(async () => { if (await closeBalance(d)) reload(); }); }}>
              Close balance</a></div>)}
        </td>
      </tr>
    );
  };

  const pickerHead = (
    <thead><tr>
      <th style={{ ...th, width: 34 }}></th>
      <th style={th}>Ref</th><th style={th}>Site</th>
      <th style={th}>Raised</th><th style={th}>Approved</th>
      <th style={th}>Payee</th><th style={th}>Cost head</th>
      <th style={{ ...th, textAlign: "right" }}>Amount</th>
    </tr></thead>
  );

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div>
        <h2 style={{ margin: 0, color: "var(--navy)", fontSize: 20 }}>
          Payment Vouchers</h2>
        <p style={{ color: "var(--muted)", fontSize: 13.5, margin: "4px 0 0" }}>
          {isSignatory && !isFinance
            ? "Approve a voucher to authorise every payment on it, or query a "
              + "line to send it back for review."
            : "Batch Director-approved requisitions, submit for a signatory to "
              + "approve, then record each payment with its slip."}
        </p>
      </div>

      {error && (
        <p style={{ color: "var(--red-fg)", fontSize: 13.5, margin: 0,
                    background: "var(--red-bg)", padding: "8px 12px",
                    borderRadius: 8 }}>{error}</p>
      )}
      {raised && (
        <p role="status" style={{ fontSize: 13.5, margin: 0,
                    color: "#14532d", background: "#e8f5ec",
                    border: "1px solid #9fd3ae", padding: "8px 12px",
                    borderRadius: 8, display: "flex", gap: 10 }}>
          <span style={{ flex: 1 }}>{raised}</span>
          <button type="button" onClick={() => setRaised(null)}
                  aria-label="Dismiss"
                  style={{ border: "none", background: "transparent",
                           cursor: "pointer", color: "#14532d" }}>✕</button>
        </p>
      )}

      {/* Finance: pick requisitions awaiting a voucher */}
      {isFinance && (
        <section style={{ ...card, margin: 0 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 12,
                        flexWrap: "wrap", marginBottom: 4 }}>
            <h3 style={heading}>Awaiting a voucher</h3>
            <span style={{ fontSize: 13, color: "var(--muted)" }}>
              {awShown.length !== reqAwaiting.length
                ? `${awShown.length} of ${reqAwaiting.length} requisitions`
                : `${reqAwaiting.length} requisition`
                  + (reqAwaiting.length === 1 ? "" : "s")}
            </span>
            {pickedBar}
          </div>
          {reqAwaiting.length > 0 && (
            <div style={{ display: "flex", gap: 8, alignItems: "center",
                          flexWrap: "wrap", margin: "8px 0 10px" }}>
              <input type="search" value={awQ}
                onChange={(e) => setAwQ(e.target.value)}
                placeholder="Search PR / PYR number, payee, supplier, purpose…"
                aria-label="Search requisitions awaiting a voucher"
                style={{ ...inputStyle, flex: "1 1 260px", maxWidth: 420,
                         padding: "6px 10px", fontSize: 13.5 }} />
              {awTypes.length > 1 && [["all", "All"],
                ...awTypes.map((t) => [t, AW_TYPE_LABEL[t] || t])]
                .map(([key, label]) => {
                  const n = key === "all" ? reqAwaiting.length
                    : reqAwaiting.filter((d) => awTypeOf(d) === key).length;
                  const on = awType === key;
                  return (
                    <button key={key} type="button"
                      onClick={() => setAwType(key)}
                      style={{ ...ghostButton, padding: "4px 12px",
                               fontSize: 13,
                               background: on ? "var(--navy)" : "#fff",
                               color: on ? "#fff" : "var(--navy)",
                               borderColor: on ? "var(--navy)"
                                 : "var(--line)" }}>
                      {label} {n}</button>
                  );
                })}
              {(awQ || awType !== "all") && (
                <button type="button" style={{ ...ghostButton,
                  padding: "4px 10px", fontSize: 13 }}
                  onClick={() => { setAwQ(""); setAwType("all"); }}>
                  Clear</button>
              )}
              {pickedHidden > 0 && (
                <span style={{ fontSize: 12.5, color: "#8a6d00" }}>
                  {pickedHidden} ticked row{pickedHidden === 1 ? "" : "s"}
                  {" "}hidden by the search — still on the voucher</span>
              )}
            </div>
          )}
          {reqAwaiting.length === 0 ? (
            <p style={{ fontSize: 13.5, color: "var(--muted)", margin: 0 }}>
              Nothing awaiting a voucher right now.</p>
          ) : awShown.length === 0 ? (
            <p style={{ fontSize: 13.5, color: "var(--muted)", margin: 0 }}>
              Nothing matches{awQ ? ` “${awQ}”` : ""}
              {awType !== "all" ? ` among ${AW_TYPE_LABEL[awType] || awType}s`
                : ""}.</p>
          ) : (
            <div style={{ overflowX: "auto" }}>
              <table style={{ width: "100%", borderCollapse: "collapse" }}>
                {pickerHead}
                <tbody>{awShown.map(pickerRow)}</tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {/* Credit payables moved to their own Finance → Payables page (owner
          2026-08-08) — this page stays focused on the voucher builder + list. */}
      {isFinance && payables.length > 0 && (
        <p style={{ ...card, margin: 0, fontSize: 13, color: "var(--muted)" }}>
          {payables.length} outstanding credit payable
          {payables.length === 1 ? "" : "s"} — settle them on the{" "}
          <strong>Finance → Payables</strong> page.
        </p>
      )}

      {/* Vouchers list + history tabs */}
      <section style={{ ...card, margin: 0 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 12,
                      flexWrap: "wrap", marginBottom: 12 }}>
          <h3 style={heading}>Vouchers</h3>
          <span style={{ fontSize: 12.5, color: "var(--muted)" }}>
            {vSearch ? `${vTotal} found for “${vSearch}”, all statuses`
              : `${vTotal} total`}</span>
          <form onSubmit={(e) => {
                  e.preventDefault();
                  setVSearch(vq.trim()); loadVouchers(true, vq.trim());
                }}
                style={{ display: "flex", gap: 6, marginLeft: "auto" }}>
            <input value={vq} onChange={(e) => setVq(e.target.value)}
                   placeholder="PV, PR, PYR, IPR, supplier, TT ref…"
                   title="Find the voucher that pays a PR, PYR or IPR — or by supplier, payee or transfer reference"
                   style={{ ...inputStyle, padding: "4px 10px", fontSize: 13,
                            width: 230 }} />
            <button type="submit" style={{ ...ghostButton, padding: "4px 12px",
              fontSize: 13 }}>Search</button>
            {vSearch && (
              <button type="button" style={{ ...ghostButton,
                padding: "4px 10px", fontSize: 13 }}
                      onClick={() => {
                        setVq(""); setVSearch(""); loadVouchers(true, "");
                      }}>Clear</button>
            )}
          </form>
          <div style={{ display: "flex", gap: 6 }}>
            {TABS.map(([key, label]) => (
              <button key={key} onClick={() => setTab(key)}
                      style={{ ...ghostButton, padding: "4px 14px",
                               fontSize: 13,
                               background: tab === key
                                 ? "var(--navy)" : "#fff",
                               color: tab === key ? "#fff" : "var(--navy)",
                               borderColor: tab === key
                                 ? "var(--navy)" : "var(--line)" }}>
                {label}{counts[key] != null ? ` ${counts[key]}` : ""}</button>
            ))}
          </div>
        </div>

        {batchResult && (
          <div style={{ border: "1px solid var(--line)", borderRadius: 8,
                        padding: "10px 14px", marginBottom: 12, fontSize: 13.5,
                        background: batchResult.failed.length
                          ? "var(--amber-bg, #fff4e0)" : "var(--green-bg)" }}>
            <strong>{batchResult.approved.length} voucher
              {batchResult.approved.length === 1 ? "" : "s"} approved.</strong>
            {batchResult.failed.length > 0 && (
              <>
                {" "}{batchResult.failed.length} could not be approved and
                {batchResult.failed.length === 1 ? " is" : " are"} still waiting:
                <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                  {batchResult.failed.map((f) => (
                    <li key={f.ref}><strong>{f.ref}</strong> — {f.detail}</li>
                  ))}
                </ul>
              </>
            )}
            <button onClick={() => setBatchResult(null)}
                    style={{ ...ghostButton, padding: "2px 10px", fontSize: 12,
                             marginLeft: 10 }}>Dismiss</button>
          </div>
        )}
        {batchMode && approvable.length > 0 && (
          <div style={{ position: "sticky", top: 62, zIndex: 5,
                        display: "flex", alignItems: "center", gap: 12,
                        flexWrap: "wrap", padding: "10px 14px",
                        marginBottom: 12, borderRadius: 8,
                        border: "1px solid var(--sky)",
                        background: "var(--sky-soft)" }}>
            <label style={{ display: "flex", alignItems: "center", gap: 8,
                            fontSize: 13.5, fontWeight: 600,
                            cursor: "pointer" }}>
              <input type="checkbox" checked={allTicked}
                     style={{ width: 18, height: 18 }}
                     onChange={() => setTicked(allTicked ? {}
                       : Object.fromEntries(approvable.map(
                         (pv) => [pv.ref, true])))} />
              Select all {approvable.length}
              {vHasMore ? ` shown (of ${vTotal})` : ""}
            </label>
            <span style={{ fontSize: 13.5 }}>
              {tickedPvs.length === 0
                ? "Tick the vouchers to approve together."
                : <><strong>{tickedPvs.length} ticked</strong> · <span
                    style={mono}>{totalsText}</span></>}
            </span>
            <span style={{ marginLeft: "auto", display: "flex", gap: 10,
                           alignItems: "center" }}>
              <span style={{ fontSize: 12, color: "var(--muted)" }}>
                To query a line, open that voucher on its own.</span>
              <Btn disabled={busy || tickedPvs.length === 0}
                   onClick={approveTicked}>
                {busy ? "Approving…"
                  : `Approve ${tickedPvs.length || ""} selected`}</Btn>
            </span>
          </div>
        )}

        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          {shown.map((pv) => {
            const { canApprove, canPay } = perms(pv);
            const needsMe = canApprove || (canPay && !pv.settled);
            return (
              <div key={pv.ref} style={{ border: "1px solid var(--line)",
                borderRadius: 10, overflow: "hidden",
                boxShadow: "none",
                borderLeft: needsMe ? "3px solid var(--sky)"
                  : "1px solid var(--line)" }}>
                {/* header */}
                <div style={{ display: "flex", alignItems: "center", gap: 12,
                              cursor: "pointer", flexWrap: "wrap",
                              padding: "12px 16px",
                              background: "transparent" }}
                     onClick={() => openVoucher(pv.ref)}>
                  {batchMode && canApprove ? (
                    <input type="checkbox" checked={!!ticked[pv.ref]}
                           aria-label={`Select ${pv.ref}`}
                           onClick={(e) => e.stopPropagation()}
                           onChange={() => setTicked(
                             { ...ticked, [pv.ref]: !ticked[pv.ref] })}
                           style={{ width: 18, height: 18 }} />
                  ) : (
                    <span style={{ color: "var(--muted)", fontSize: 13,
                                   width: 14 }} aria-hidden="true">›</span>
                  )}
                  <RefStamp>{pv.ref}</RefStamp>
                  <StatusChip status={pv.status} />
                  {pv.status === "APPROVED" && (
                    <span style={{ fontSize: 12.5, padding: "2px 10px",
                      borderRadius: 20, fontWeight: 600,
                      background: pv.settled ? "var(--green-bg)"
                        : "var(--amber-bg, #fff4e0)",
                      color: pv.settled ? "var(--green-fg)" : "#8a6d00" }}>
                      {pv.settled ? "✓ all paid"
                        : `${pv.paid_count}/${pv.approved_count} paid`}</span>
                  )}
                  {needsMe && (
                    <span style={{ fontSize: 12, fontWeight: 700,
                                   color: "var(--link, var(--sky))" }}>
                      {canApprove ? "needs your approval" : "ready to pay"}
                    </span>
                  )}
                  <span style={{ marginLeft: "auto", fontSize: 17,
                                 fontWeight: 700, color: "var(--navy)",
                                 ...mono }}>
                    {cur(pv.total, pv.currency)}</span>
                </div>
                {/* meta strip */}
                <div style={{ display: "flex", gap: 12, alignItems: "center",
                  flexWrap: "wrap", padding: "0 16px 10px 40px",
                  fontSize: 12.5, color: "var(--muted)",
                  background: "transparent" }}>
                  <span style={{ fontWeight: 600, color: "var(--navy)" }}>
                    {shortDate(pv.doc_date)}</span>
                  <span>· {pv.lines.length} line
                    {pv.lines.length === 1 ? "" : "s"}</span>
                  {pv.prepared_by && <span>· prepared by {pv.prepared_by}</span>}
                  <span onClick={(e) => e.stopPropagation()}
                        style={{ display: "flex", alignItems: "center",
                                 gap: 6 }}>
                    · paid from{" "}
                    {isFinance ? (
                      <select
                        value={pv.debit_account ? pv.debit_account.id : ""}
                        onChange={(e) => voucherAction(pv.ref,
                          "set-debit-account",
                          { bank_account_id: e.target.value || null })}
                        style={{ ...inputStyle, padding: "2px 6px",
                                 fontSize: 12 }}>
                        <option value="">— set account —</option>
                        {banks.filter((b) => !b.currency
                          || b.currency === pv.currency).map((b) => (
                          <option key={b.id} value={b.id}>
                            {b.label}{b.currency ? ` (${b.currency})` : ""}
                            {b.is_cash ? " — cash" : ""}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <strong style={{ color: pv.debit_account
                        ? "var(--navy)" : "var(--red-fg)" }}>
                        {pv.debit_account ? pv.debit_account.label
                          : "not set"}</strong>
                    )}
                  </span>
                  <a href={`/api/v1/payment-vouchers/${pv.ref}/pdf`}
                     target="_blank" rel="noreferrer"
                     onClick={(e) => e.stopPropagation()}
                     style={{ marginLeft: "auto" }}>📄 PDF</a>
                </div>
                {/* What the voucher pays, on the card: a signatory ticking a
                    batch must see who and what for without opening each one
                    (owner 2026-09-30). */}
                {batchMode && canApprove && (
                  <div style={{ padding: "0 16px 12px 40px", fontSize: 13,
                                cursor: "pointer" }}
                       onClick={() => openVoucher(pv.ref)}>
                    {pv.lines.slice(0, 4).map((l) => (
                      <div key={l.line_id} style={{ display: "flex", gap: 10,
                        alignItems: "baseline", padding: "2px 0" }}>
                        <span style={{ ...mono, fontSize: 12,
                                       color: "var(--muted)",
                                       whiteSpace: "nowrap" }}>
                          {l.ref} · {l.site_code}</span>
                        <span style={{ flex: 1 }}>{cardDetail(l)}
                          {l.doc_type === "PYR" && l.has_supporting_doc === false
                            && <span style={{ color: "var(--amber-fg)",
                                 fontWeight: 600 }}> · no supporting document</span>}
                        </span>
                        {pv.lines.length > 1 && (
                          <span style={{ ...mono, whiteSpace: "nowrap" }}>
                            {cur(l.amount, l.currency)}</span>
                        )}
                      </div>
                    ))}
                    {pv.lines.length > 4 && (
                      <div style={{ color: "var(--muted)", fontSize: 12.5 }}>
                        + {pv.lines.length - 4} more line
                        {pv.lines.length - 4 === 1 ? "" : "s"} — open to see all
                      </div>
                    )}
                  </div>
                )}

              </div>
            );
          })}
          {shown.length === 0 && (
            <p style={{ fontSize: 13.5, color: "var(--muted)", margin: 0 }}>
              {tab === "CHECKED" && !vq.trim()
                ? "Nothing awaiting a signatory — every submitted voucher has been approved."
                : <>No vouchers{tab === "all" ? "" : ` (${tab.toLowerCase()})`}
                    {vq.trim() ? ` matching “${vq.trim()}”` : ""} yet.</>}
            </p>
          )}
        </div>
        {vHasMore && (
          <div style={{ textAlign: "center", marginTop: 12 }}>
            <Btn variant="ghost" disabled={busy}
                 onClick={() => loadVouchers(false)}>
              Load more ({vouchers.length} of {vTotal})</Btn>
          </div>
        )}
      </section>

      {openPv && (
        <VoucherModal pv={openPv} onClose={closeVoucher} error={error}>
          {renderVoucherBody(openPv)}
        </VoucherModal>
      )}
    </div>
  );
}

// One voucher, on its own, with nothing else on screen. Closing is handled by
// the backdrop, the button and Escape; an action closes it from the outside
// (voucherAction clears `open`), so a decision returns you to the queue.
function VoucherModal({ pv, onClose, error, children }) {
  useEffect(() => {
    const onKey = (e) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = "";
    };
  }, [onClose]);

  return (
    <div onClick={onClose}
         style={{ position: "fixed", inset: 0, zIndex: 300, padding: 20,
                  background: "rgba(16,28,38,.42)", display: "flex",
                  alignItems: "flex-start", justifyContent: "center",
                  overflowY: "auto" }}>
      <div onClick={(e) => e.stopPropagation()}
           role="dialog" aria-modal="true"
           style={{ background: "var(--paper)", borderRadius: 12,
                    width: "100%", maxWidth: 900, margin: "24px 0",
                    boxShadow: "0 18px 60px rgba(16,28,38,.28)",
                    overflow: "hidden" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 12,
                      flexWrap: "wrap", padding: "14px 18px",
                      background: "var(--sky-soft)",
                      borderBottom: "1px solid var(--line)" }}>
          <RefStamp>{pv.ref}</RefStamp>
          <StatusChip status={pv.status} />
          {pv.status === "APPROVED" && (
            <span style={{ fontSize: 12.5, padding: "2px 10px",
              borderRadius: 20, fontWeight: 600,
              background: pv.settled ? "var(--green-bg)"
                : "var(--amber-bg, #fff4e0)",
              color: pv.settled ? "var(--green-fg)" : "#8a6d00" }}>
              {pv.settled ? "\u2713 all paid"
                : `${pv.paid_count}/${pv.approved_count} paid`}</span>
          )}
          <span style={{ fontSize: 12.5, color: "var(--muted)" }}>
            <strong style={{ color: "var(--navy)" }}>
              {shortDate(pv.doc_date)}</strong>
            {" · "}{pv.lines.length} line{pv.lines.length === 1 ? "" : "s"}
            {pv.prepared_by && ` · prepared by ${pv.prepared_by}`}
          </span>
          <span style={{ marginLeft: "auto", display: "flex", gap: 12,
                         alignItems: "center" }}>
            <span style={{ fontSize: 19, fontWeight: 700,
                           color: "var(--navy)", ...mono }}>
              {cur(pv.total, pv.currency)}</span>
            <CopyVoucherButton pv={pv} />
            <a href={`/api/v1/payment-vouchers/${pv.ref}/pdf`}
               target="_blank" rel="noreferrer"
               style={{ fontSize: 13, color: "var(--navy)" }}>📄 PDF</a>
            {/* A salary batch is transferred account by account, so Finance
                needs the bank list, not just the voucher (owner 2026-09-10).
                It carries full account numbers — a download, never a column. */}
            {pv.has_salaries && (
              <a href={`/api/v1/payment-vouchers/${pv.ref}/transfers.xlsx`}
                 style={{ fontSize: 13, color: "var(--navy)" }}>
                ⬇ Transfer list</a>)}
            <Btn variant="ghost" onClick={onClose}>Close</Btn>
          </span>
        </div>
        {error && (
          <p style={{ margin: 0, padding: "10px 18px", fontSize: 13,
                      color: "#a3271b", background: "#f9e8e6" }}>{error}</p>
        )}
        {children}
        {pv?.ref && <Discussion threadKey={`ref:${pv.ref}`} inline />}
      </div>
    </div>
  );
}

// The day a line was paid, and — for a slip filed days after the transfer —
// the way to put it right (accounts 2026-12-02). The books are re-dated on
// their next run.
//
// A purchase request's line can pay several suppliers, each by its own
// transfer on its own day, and the line keeps only the day the last was
// paid. Each supplier then shows its own day with its own way to change it
// (`short`), and the line says so when they differ: accounts saw 12 Nov on
// a line whose other five suppliers stood on the 17th, and could not move
// them because the date they wanted was the one already shown
// (2026-12-16).
function PaidOn({ l, busy, onSave, short }) {
  const [on, setOn] = useState(null);       // null = not editing
  if (!l.paid_on) return null;
  const link = { border: "none", background: "none", padding: 0,
                 cursor: "pointer", color: "var(--link, var(--sky))", fontSize: 12.5,
                 fontFamily: "inherit" };
  // the suppliers of a line, where they were not all paid on one day
  const days = [...new Set((l.vendor_rows || []).map((r) => r.paid_on)
    .filter(Boolean))].sort();
  const several = (l.vendor_rows || []).filter((r) => r.paid_on).length > 1;
  const mixed = days.length > 1;
  if (on == null) return (
    <span style={{ fontSize: 12.5, color: "var(--muted)",
                   whiteSpace: "nowrap" }}>
      {short ? shortDate(l.paid_on)
        : mixed ? `paid ${shortDate(days[0])} to ${shortDate(days[days.length - 1])}`
        : `paid on ${shortDate(l.paid_on)}`}{" · "}
      <button style={link} onClick={() => setOn(mixed ? days[0] : l.paid_on)}
              title={several
                ? "Put every supplier's payment on this line on one day. To "
                  + "move one supplier's, use the date beside it."
                : "The day the money left the bank, if that was not the "
                  + "day shown"}>
        {several ? "change all" : "change date"}</button>
    </span>
  );
  return (
    <span style={{ display: "inline-flex", gap: 6, alignItems: "center",
                   fontSize: 12.5 }}>
      <input type="date" value={on} max={todayIso()}
             onChange={(e) => setOn(e.target.value)}
             style={{ ...inputStyle, padding: "2px 6px", width: 140 }} />
      <button style={link}
              disabled={busy || !on || (on === l.paid_on && !mixed)}
              onClick={async () => { await onSave(on); setOn(null); }}>
        Save</button>
      <button style={{ ...link, color: "var(--muted)" }}
              onClick={() => setOn(null)}>Cancel</button>
    </span>
  );
}

// A single PYR line in the disbursement panel
function PayLinePyr({ l, payKey, startPay, form, paidOn }) {
  const key = `pyr:${l.ref}`;
  return (
    <div>
      <div style={{ display: "flex", gap: 12, alignItems: "center",
                    flexWrap: "wrap" }}>
        <RefStamp small>{l.ref}</RefStamp>
        <span style={{ fontSize: 13.5 }}>{l.payee}</span>
        <span style={{ fontFamily: "var(--font-mono)", fontSize: 13.5,
                       fontWeight: 600 }}>{cur(l.amount, l.currency)}{partNote(l)}</span>
        {l.paid ? (
          <span style={{ marginLeft: "auto", display: "flex", gap: 10,
                         alignItems: "center", flexWrap: "wrap" }}>
            <span style={{ color: "var(--green-fg)", fontSize: 13 }}>
              ✓ paid · {l.payment_ref || "—"}</span>
            {paidOn}
          </span>
        ) : payKey === key ? null : (
          <Btn variant="secondary" style={{ marginLeft: "auto" }}
               onClick={() => startPay(key, l.amount)}>Record payment</Btn>
        )}
      </div>
      {payKey === key && form}
    </div>
  );
}

// A PR line expands to its vendor rows for the disbursement panel
function PayLinePr({ l, payKey, startPay, fields, paidOn, rowPaidOn }) {
  // each supplier's own day, where the line pays more than one
  const each = (l.vendor_rows || []).length > 1;
  return (
    <div>
      <div style={{ display: "flex", gap: 10, alignItems: "center",
                    flexWrap: "wrap" }}>
        <RefStamp small>{l.ref}</RefStamp>
        <span style={{ fontSize: 12.5, color: "var(--muted)" }}>
          procurement · pay each vendor</span>
        <span style={{ marginLeft: "auto" }}>{paidOn}</span>
      </div>
      <table style={{ width: "100%", borderCollapse: "collapse",
                      marginTop: 6 }}>
        <tbody>
          {(l.vendor_rows || []).map((row) => {
            const key = `pr:${l.ref}:${row.line_id}`;
            const net = Number(row.amount_cash || 0)
                      + Number(row.amount_credit || 0);
            const gstv = Number(row.gst_amount || 0);
            const gross = row.gross != null ? Number(row.gross) : net + gstv;
            return (
              <tr key={row.line_id}>
                <td style={{ ...td, borderTop: "none" }}>
                  {row.vendor}
                  <span style={{ fontSize: 11.5, color: "var(--muted)",
                                 marginLeft: 6 }}>
                    {row.is_credit ? "credit" : row.is_advance ? "advance" : "cash"}
                    {row.po_ref ? ` · PO ${row.po_ref}` : ""}</span>
                </td>
                <td style={{ ...td, borderTop: "none", textAlign: "right",
                             fontFamily: "var(--font-mono)" }}>
                  {row.currency || l.currency || "MVR"} {money(gross)}
                  {gstv > 0 && (
                    <div style={{ fontSize: 11, color: "var(--muted)" }}>
                      net {money(net)} + GST {money(gstv)}</div>
                  )}</td>
                <td style={{ ...td, borderTop: "none" }}>
                  {row.paid ? (
                    <span style={{ display: "inline-flex", gap: 10,
                                   alignItems: "center", flexWrap: "wrap" }}>
                      <span style={{ color: "var(--green-fg)", fontSize: 13 }}>
                        ✓ paid · {row.payment_ref}</span>
                      {each && rowPaidOn && rowPaidOn(row)}
                    </span>
                  ) : payKey === key ? (
                    fields(row)
                  ) : (
                    <Btn variant="secondary"
                         onClick={() => startPay(key)}>Record payment</Btn>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
