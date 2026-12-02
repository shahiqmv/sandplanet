import { useEffect, useState } from "react";
import { api, apiUpload } from "./api.js";
import { loadBrand } from "./brand.js";
import { buttonStyle, card, ghostButton, inputStyle } from "./ui.jsx";

// Company identity (owner, 2026-07-08): logo image file, tax info,
// registration no and address managed in one place — every PDF letterhead
// and footer pulls from here.

const IDENTITY = [
  ["company_legal_name", "Legal name", "Sand Planet Pvt Ltd"],
  ["company_reg_no", "Company registration no", "e.g. C-0123/2015"],
  ["company_tin", "TIN (tax identification no)", ""],
  ["company_address", "Registered address", ""],
  ["company_phone", "Phone", ""],
  ["company_email", "Email", ""],
  ["company_website", "Website", "www.sandplanet.mv"],
  ["company_tagline", "Tagline (external documents)", ""],
];
// The authorised signee printed in the sponsor block of the IM30 visa form.
const SIGNEE = [
  ["company_signee_name", "Authorised signee — name", "e.g. Ahmed Shahiq"],
  ["company_signee_designation", "Signee designation", "e.g. Managing Director"],
  ["company_signee_mobile", "Signee mobile", ""],
];
// Bank accounts are managed as a list below (used for receipts + PVs); the
// primary account is the 'pay to' printed on invoices.
const FIELDS = IDENTITY;
// Fixed operational rates set once at company level.
const SETTINGS = [
  ["wp_monthly_fee", "Work-permit fee — per permit, per month (MVR)", "e.g. 350"],
  // A worked Friday pays this many hours at the worker's OT rate — it does
  // NOT add a day of basic (owner 2026-08-12).
  ["friday_ot_hours", "Friday work — OT hours paid per Friday", "12"],
  // Above this many absences in a week, that week's unworked rest day is not
  // paid (owner 2026-08-13).
  ["rest_day_absence_limit",
   "Rest day forfeited above this many absences in a week", "3"],
  // Worker health log (SOP-HR-04, owner 2026-10-10): who counts as sick
  // again and again, and when a cluster is an outbreak.
  ["health_repeat_cases", "Health — repeat sickness: cases within the window", "3"],
  ["health_repeat_days", "Health — repeat sickness window (days)", "90"],
  ["health_outbreak_cases", "Health — outbreak: same complaint, cases in the window", "5"],
  ["health_outbreak_days", "Health — outbreak window (days)", "7"],
  ["health_outbreak_quiet_days", "Health — outbreak closes after this many days with no new case", "14"],
];
const ALL = [...IDENTITY, ...SIGNEE, ...SETTINGS];


// ---- brand layer (MARINE_BUILD_BRIEF.md §2) ---------------------------------
// The company's name, colours, marks, feature switches and sister apps as
// company parameters. Sand Planet's values are the defaults; a sister
// instance sets its own here and every PDF and screen follows.
const BRAND_TEXT = [["brand_name", "Brand name (app bar)", "SAND PLANET"],
                    ["brand_tagline", "Tagline under the name", "Project Management"],
                    ["brand_short_code", "Short code", "SP"]];
const BRAND_COLOURS = [["primary", "Primary (navy)", "#16527E"], ["primary_deep", "Primary deep", "#0e3a5c"],
                       ["primary_dark", "Gradient dark end", "#0C4E82"], ["heading", "Document headings", "#10344F"],
                       ["accent", "Accent (sky)", "#29ABE2"], ["accent_light", "Gradient light end", "#26A9E0"],
                       ["accent_deep", "Table heads", "#1685CC"], ["soft", "Soft fill (app)", "#dff1fa"],
                       ["soft2", "Section bands", "#E7F1F9"], ["soft3", "Total bands", "#DCEBF8"],
                       ["soft4", "Zebra rows", "#F4F9FD"]];
const BRAND_FILES = [["mark", "Letterhead mark (emblem)"], ["wordmark_white", "White wordmark (app bar)"],
                     ["emblem", "Emblem (icons)"]];
const FEATURES = [["trading", "Trading app (/t/)"], ["rental", "Rental module"], ["profile", "Company Profile"]];

// The app's look (owner 2026-12-02). The same band every day of every year
// is monotonous: Admin picks the standard theme — a shade of the company's
// own colour, to change from year to year — and may put a seasonal one on
// between two dates. It comes off by itself after the last day.
//
// It changes the Projects app's band, accent and highlights. Documents,
// the colours that mean something (red, amber, green), the Finance and
// Trading apps and a sister company's instance are not touched — the last
// is not offered this section at all (the server answers 404).
// A standard theme shows its own band and its own buttons; a season shows
// its band over the buttons of the standard theme picked beside it.
function ThemeCard({ t, on, onPick, under }) {
  const band = t.colours;
  const c = under || t.colours;
  return (
    <button type="button" onClick={onPick} aria-pressed={on}
            title={t.note}
            style={{ padding: 0, border: on ? "2px solid var(--navy)"
                                            : "1px solid var(--line)",
                     borderRadius: 8, background: "#fff", cursor: "pointer",
                     overflow: "hidden", width: 168, textAlign: "left",
                     fontFamily: "inherit" }}>
      {/* a season's band is drawn in index.css (.theme-band[data-band]),
          the same rule the real band uses; the inline gradient is what a
          standard theme, or a season with no drawing, falls back to */}
      <div className="theme-band" data-band={t.key}
           style={{ backgroundImage: t.kind === "season" ? undefined
                      : `linear-gradient(180deg, ${band.primary}, ${band.primary_deep})`,
                    backgroundColor: band.primary,
                    borderBottom: `3px solid ${band.accent}`,
                    color: "#fff", fontSize: 11, fontWeight: 700,
                    letterSpacing: ".1em", padding: "7px 9px" }}>
        SAND PLANET</div>
      <div style={{ padding: "7px 9px", display: "flex", gap: 6,
                    alignItems: "center" }}>
        <span style={{ background: c.primary, color: "#fff", fontSize: 11,
                       padding: "2px 8px", borderRadius: 5 }}>Claims</span>
        <span style={{ background: c.soft, color: c.primary, fontSize: 11,
                       padding: "2px 8px", borderRadius: 5 }}>Sites</span>
      </div>
      <div style={{ padding: "0 9px 8px" }}>
        <div style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)" }}>
          {on ? "● " : ""}{t.label}</div>
        <div style={{ fontSize: 11.5, color: "var(--muted)" }}>{t.note}</div>
      </div>
    </button>
  );
}

function AppearanceSection() {
  const [d, setD] = useState(null);
  const [draft, setDraft] = useState(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);
  const take = (r) => { setD(r); setDraft({ standard: r.standard,
    seasons: (r.seasons || []).map((x) => ({ theme: x.theme,
      from: x.from || "", to: x.to || "" })) }); };
  useEffect(() => { api("/appearance").then(take).catch(() => {}); }, []);
  if (!d || !draft) return null;      // not offered on this instance
  const day = (v) => v ? new Date(`${v}T00:00:00`).toLocaleDateString("en-GB",
    { day: "2-digit", month: "short", year: "numeric" }) : "";
  async function save() {
    setBusy(true); setMsg(null);
    try {
      take(await api("/appearance", { method: "PUT", body: draft }));
      // everyone gets it when they next open the app; this window, now
      await loadBrand();
      setMsg("Saved. People see it the next time they open or reload the app.");
    } catch (e) { setMsg(e.message); } finally { setBusy(false); }
  }
  const standard = d.themes.filter((t) => t.kind === "standard");
  const season = d.themes.filter((t) => t.kind === "season");
  const under = standard.find((x) => x.key === draft.standard)?.colours;
  const setRow = (i, patch) => setDraft({ ...draft, seasons:
    draft.seasons.map((x, j) => (j === i ? { ...x, ...patch } : x)) });
  const today = new Date().toISOString().slice(0, 10);
  const a = d.active;
  return (
    <div style={{ ...card, marginTop: 16 }}>
      <h3 style={{ marginTop: 0 }}>Appearance</h3>
      <p style={{ fontSize: 13, color: "var(--muted)", marginTop: 0 }}>
        The standard theme colours the whole app: band, buttons, headings
        and highlights. A seasonal theme dresses the top band only, over
        the standard one. Neither changes any document, the Finance or
        Trading apps, or the red, amber and green that mean something. In
        force now: <b>{a.label}</b>
        {a.until ? ` — until ${day(a.until)}, then back to the standard `
          + "theme" : ""}.
      </p>
      <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 6 }}>
        Standard theme
        <span style={{ fontWeight: 400, color: "var(--muted)" }}>
          {" "}— the everyday look; change the shade from year to year</span>
      </div>
      <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
        {standard.map((t) => (
          <ThemeCard key={t.key} t={t} on={draft.standard === t.key}
                     onPick={() => setDraft({ ...draft, standard: t.key })} />))}
      </div>
      <div style={{ fontSize: 13, fontWeight: 600, margin: "14px 0 6px" }}>
        Seasons
        <span style={{ fontWeight: 400, color: "var(--muted)" }}>
          {" "}— the top band only. Click one to give it dates; it goes on
          by itself on its first day and comes off after its last.</span>
      </div>
      <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
        {season.map((t) => (
          <ThemeCard key={t.key} t={t} on={false} under={under}
                     onPick={() => setDraft({ ...draft, seasons:
                       [...draft.seasons, { theme: t.key, from: "", to: "" }] })} />))}
      </div>
      {draft.seasons.length > 0 && (
        <div style={{ marginTop: 10 }}>
          {draft.seasons.map((row, i) => {
            const t = season.find((x) => x.key === row.theme);
            const state = !row.from || !row.to ? ""
              : row.to < today ? "over"
              : row.from <= today ? "on now" : "to come";
            return (
              <div key={i} style={{ display: "flex", gap: 10, flexWrap: "wrap",
                                    alignItems: "center", fontSize: 13,
                                    padding: "6px 0",
                                    borderTop: "1px solid var(--row-line)" }}>
                <span className="theme-band" data-band={row.theme}
                      style={{ width: 54, height: 20, borderRadius: 4,
                               backgroundColor: t?.colours.primary,
                               borderBottom: `3px solid ${t?.colours.accent}`,
                               flex: "none" }} />
                <select value={row.theme} aria-label="Season"
                        onChange={(e) => setRow(i, { theme: e.target.value })}
                        style={{ ...inputStyle, width: 230 }}>
                  {season.map((x) => (
                    <option key={x.key} value={x.key}>{x.label}</option>))}
                </select>
                <label>from{" "}
                  <input type="date" value={row.from} aria-label="First day"
                         style={{ ...inputStyle, width: 150 }}
                         onChange={(e) => setRow(i, { from: e.target.value })} />
                </label>
                <label>to{" "}
                  <input type="date" value={row.to} aria-label="Last day"
                         min={row.from || undefined}
                         style={{ ...inputStyle, width: 150 }}
                         onChange={(e) => setRow(i, { to: e.target.value })} />
                </label>
                {state && (
                  <span style={{ fontSize: 12, color: state === "on now"
                                   ? "var(--green-fg)" : "var(--muted)" }}>
                    {state}</span>)}
                <button type="button" style={{ ...ghostButton, padding: "2px 9px",
                                               marginLeft: "auto" }}
                        title="Take this season off the calendar"
                        onClick={() => setDraft({ ...draft, seasons:
                          draft.seasons.filter((_, j) => j !== i) })}>
                  Remove</button>
              </div>);
          })}
        </div>)}
      {msg && <p style={{ fontSize: 13, marginTop: 10 }}>{msg}</p>}
      <button style={{ ...buttonStyle, marginTop: 12 }} onClick={save}
              disabled={busy}>{busy ? "Saving…" : "Save appearance"}</button>
    </div>
  );
}

function BrandSection({ canEdit }) {
  const [vals, setVals] = useState(null);
  const [files, setFiles] = useState({});
  const [features, setFeatures] = useState({ trading: true, rental: false, profile: true });
  const [apps, setApps] = useState([]);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);
  useEffect(() => {
    const keys = [...BRAND_TEXT.map(([k]) => k), ...BRAND_COLOURS.map(([k]) => `brand_${k}`)];
    Promise.all(keys.map((k) => api(`/parameters/${k}`).then((p) => [k, p.value ?? ""]).catch(() => [k, ""])))
      .then((pairs) => setVals(Object.fromEntries(pairs)));
    api("/brand").then((b) => { setFeatures(b.features || {}); setApps((b.apps || []).filter((a) => !["planet", "trading"].includes(a.key))); }).catch(() => {});
    BRAND_FILES.forEach(([k]) => api(`/company/brand/${k}`).then((r) => setFiles((f) => ({ ...f, [k]: r }))).catch(() => {}));
  }, []);
  if (!vals) return null;
  const set = (k) => (e) => setVals({ ...vals, [k]: e.target.value });
  async function save() {
    setBusy(true); setMsg(null);
    try {
      for (const [k, v] of Object.entries(vals)) await api(`/parameters/${k}`, { method: "PUT", body: { value: v } });
      await api("/parameters/features", { method: "PUT", body: { value: features } });
      await api("/parameters/apps", { method: "PUT", body: { value: apps.filter((a) => a.name && a.url) } });
      setMsg("Brand saved — reload to see the app colours; PDFs pick it up within a minute.");
    } catch (e) { setMsg(e.message); } finally { setBusy(false); }
  }
  async function upload(kind, file) {
    const fd = new FormData(); fd.append("file", file);
    try { setFiles({ ...files, [kind]: await apiUpload(`/company/brand/${kind}`, fd) }); }
    catch (e) { setMsg(e.message); }
  }
  return (
    <div style={{ ...card, marginTop: 16 }}>
      <h3 style={{ marginTop: 0 }}>Brand</h3>
      <p style={{ fontSize: 13, color: "var(--muted)", marginTop: 0 }}>
        Name, colours and marks for this company's app and stationery. Leave a colour blank to keep Sand Planet's.
      </p>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: "4px 16px" }}>
        {BRAND_TEXT.map(([k, label, ph]) => (
          <label key={k} style={{ fontSize: 13 }}>{label}
            <input style={{ ...inputStyle, width: "100%" }} value={vals[k] || ""} placeholder={ph} disabled={!canEdit} onChange={set(k)} /></label>
        ))}
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(200px, 1fr))", gap: "4px 16px", marginTop: 8 }}>
        {BRAND_COLOURS.map(([k, label, ph]) => (
          <label key={k} style={{ fontSize: 13, display: "flex", alignItems: "center", gap: 8 }}>
            <input type="color" value={vals[`brand_${k}`] || ph} disabled={!canEdit}
                   onChange={(e) => setVals({ ...vals, [`brand_${k}`]: e.target.value })} style={{ width: 34, height: 28, padding: 0, border: 0 }} />
            <span style={{ flex: 1 }}>{label}<br /><code style={{ fontSize: 11 }}>{vals[`brand_${k}`] || `${ph} (default)`}</code></span>
            {vals[`brand_${k}`] && canEdit && <button className="t-link" type="button" style={{ background: "none", border: 0, cursor: "pointer", color: "var(--sp-navy)" }}
                     onClick={() => setVals({ ...vals, [`brand_${k}`]: "" })}>reset</button>}
          </label>
        ))}
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(240px, 1fr))", gap: 12, marginTop: 12 }}>
        {BRAND_FILES.map(([k, label]) => (
          <div key={k} style={{ fontSize: 13 }}>
            <div>{label}</div>
            {files[k]?.url ? <img src={files[k].url} alt={label} style={{ maxHeight: 40, maxWidth: 200, background: k === "wordmark_white" ? "var(--navy)" : "transparent", padding: 4, borderRadius: 4 }} />
                           : <span style={{ color: "var(--muted)" }}>none — Sand Planet's default</span>}
            {canEdit && <input type="file" accept="image/png,image/jpeg,image/svg+xml" style={{ display: "block", marginTop: 4 }}
                               onChange={(e) => e.target.files[0] && upload(k, e.target.files[0])} />}
          </div>
        ))}
      </div>
      <div style={{ marginTop: 12, fontSize: 13 }}>
        <b>Features</b>{" "}
        {FEATURES.map(([k, label]) => (
          <label key={k} style={{ marginLeft: 14 }}>
            <input type="checkbox" checked={!!features[k]} disabled={!canEdit} onChange={(e) => setFeatures({ ...features, [k]: e.target.checked })} /> {label}
          </label>
        ))}
      </div>
      <div style={{ marginTop: 12, fontSize: 13 }}>
        <b>Sister apps in the switcher</b>
        {apps.map((a, i) => (
          <div key={i} style={{ display: "flex", gap: 8, marginTop: 4 }}>
            <input style={{ ...inputStyle, flex: 1 }} placeholder="Name, e.g. Sandplanet Marine" value={a.name || ""} disabled={!canEdit}
                   onChange={(e) => setApps(apps.map((x, j) => (j === i ? { ...x, name: e.target.value, key: x.key || `app${i}` } : x)))} />
            <input style={{ ...inputStyle, flex: 1 }} placeholder="URL, e.g. /marine/ or https://marine.sandplanet.mv" value={a.url || ""} disabled={!canEdit}
                   onChange={(e) => setApps(apps.map((x, j) => (j === i ? { ...x, url: e.target.value } : x)))} />
            {canEdit && <button type="button" style={ghostButton} onClick={() => setApps(apps.filter((_, j) => j !== i))}>×</button>}
          </div>
        ))}
        {canEdit && <button type="button" style={{ ...ghostButton, marginTop: 6 }} onClick={() => setApps([...apps, { key: `app${apps.length}`, name: "", url: "" }])}>+ sister app</button>}
      </div>
      {msg && <p style={{ fontSize: 13, marginTop: 10 }}>{msg}</p>}
      {canEdit && <button style={{ ...buttonStyle, marginTop: 12 }} onClick={save} disabled={busy}>{busy ? "Saving…" : "Save brand"}</button>}
    </div>
  );
}

export default function CompanyPage({ me }) {
  const [values, setValues] = useState({});
  const [logo, setLogo] = useState(null);       // {url, uploaded}
  const [logoFile, setLogoFile] = useState(null);
  const [stamp, setStamp] = useState(null);     // {url, uploaded}
  const [stampFile, setStampFile] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  // The MVR/USD peg. NOT part of the generic parameter list above: that save
  // is Admin-only and audits as a bland PARAMETER_UPDATED, which would take
  // the rate away from Finance and QS and lose the USD_RATE_UPDATED trail.
  // It keeps its own endpoint (owner 2026-08-13).
  const [fx, setFx] = useState(null);
  const [fxDraft, setFxDraft] = useState("");
  const canSetFx = ["ADMIN", "FINANCE", "QS"].includes(me?.role);

  useEffect(() => {
    Promise.all(ALL.map(([key]) =>
      api(`/parameters/${key}`).then((p) => [key, p.value ?? ""])
        .catch(() => [key, ""])
    )).then((pairs) => setValues(Object.fromEntries(pairs)));
    api("/fx/usd-rate").then((r) => { setFx(r); setFxDraft(String(r.rate)); })
      .catch(() => {});
    api("/company/logo").then(setLogo).catch(() => {});
    api("/company/stamp").then(setStamp).catch(() => {});
  }, []);

  async function save() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      for (const [key] of ALL) {
        await api(`/parameters/${key}`, { method: "PUT",
                                          body: { value: values[key] || "" } });
      }
      if (logoFile) {
        const fd = new FormData();
        fd.append("file", logoFile);
        setLogo(await apiUpload("/company/logo", fd));
        setLogoFile(null);
      }
      if (stampFile) {
        const fd = new FormData();
        fd.append("file", stampFile);
        setStamp(await apiUpload("/company/stamp", fd));
        setStampFile(null);
      }
      setNotice("Company details saved — new PDFs use them immediately "
                + "(already-issued PDFs are archived and stay as printed).");
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ maxWidth: 620 }}>
    <section style={{ ...card, maxWidth: 620 }}>
      <h2 style={{ marginTop: 0, color: "var(--sp-navy)", fontSize: 17 }}>
        Company
      </h2>
      <p style={{ fontSize: 12, color: "#5a6b78", marginTop: -6 }}>
        These details print on every report: the logo on the letterhead;
        legal name, registration no, TIN, address and website in the page
        footer; the full block on external purchase orders.
      </p>

      <div style={{ display: "flex", gap: 16, alignItems: "center",
                    margin: "12px 0", padding: 12,
                    border: "1px solid var(--sp-border)", borderRadius: 8 }}>
        {logo?.url ? (
          <img src={logo.url} alt="Company logo"
               style={{ height: 44, background: "#fff" }} />
        ) : (
          <span style={{ fontSize: 12, color: "#5a6b78" }}>
            Using the built-in stationery logo
          </span>
        )}
        <label style={{ fontSize: 13 }}>
          Replace logo (PNG/JPEG){" "}
          <input type="file" accept="image/png,image/jpeg"
                 onChange={(e) => setLogoFile(e.target.files[0] || null)} />
        </label>
      </div>

      <div style={{ display: "flex", gap: 16, alignItems: "center",
                    margin: "12px 0", padding: 12,
                    border: "1px solid var(--sp-border)", borderRadius: 8 }}>
        {stamp?.url ? (
          <img src={stamp.url} alt="Company stamp"
               style={{ height: 60, background: "#fff" }} />
        ) : (
          <span style={{ fontSize: 12, color: "#5a6b78" }}>
            No company stamp uploaded yet
          </span>
        )}
        <label style={{ fontSize: 13 }}>
          <div style={{ fontWeight: 600, marginBottom: 2 }}>Company stamp
            (round seal)</div>
          <div style={{ fontSize: 11, color: "#5a6b78", marginBottom: 4 }}>
            Overlaid on the IM30 visa form and the Letter of Appointment — use a
            clean PNG with a transparent background.</div>
          <input type="file" accept="image/png,image/jpeg"
                 onChange={(e) => setStampFile(e.target.files[0] || null)} />
        </label>
      </div>

      {IDENTITY.map(([key, label, placeholder]) => (
        <label key={key}
               style={{ display: "block", fontSize: 13, marginBottom: 10 }}>
          {label}
          <input value={values[key] || ""} placeholder={placeholder}
                 onChange={(e) => setValues({ ...values,
                                              [key]: e.target.value })}
                 style={{ ...inputStyle, width: "100%", marginTop: 3 }} />
        </label>
      ))}

      <div style={{ borderTop: "1px solid var(--sp-border)", margin: "16px 0",
                    paddingTop: 12 }}>
        <div style={{ fontWeight: 600, color: "var(--sp-navy)", fontSize: 13.5 }}>
          Authorised signee</div>
        <p style={{ fontSize: 12, color: "#5a6b78", margin: "2px 0 8px" }}>
          Printed in the sponsor block of the IM30 visa form.</p>
        {SIGNEE.map(([key, label, placeholder]) => (
          <label key={key}
                 style={{ display: "block", fontSize: 13, marginBottom: 10 }}>
            {label}
            <input value={values[key] || ""} placeholder={placeholder}
                   onChange={(e) => setValues({ ...values,
                                                [key]: e.target.value })}
                   style={{ ...inputStyle, width: "100%", marginTop: 3 }} />
          </label>
        ))}
      </div>

      <div style={{ borderTop: "1px solid var(--sp-border)", margin: "16px 0",
                    paddingTop: 12 }}>
        <div style={{ fontWeight: 600, color: "var(--sp-navy)", fontSize: 13.5 }}>
          Operational rates</div>
        <p style={{ fontSize: 12, color: "#5a6b78", margin: "2px 0 8px" }}>
          Fixed rates applied company-wide. Batch permit renewals compute each
          worker's fee as the permit rate × the months chosen — HR just picks
          the months.</p>
        {SETTINGS.map(([key, label, placeholder]) => (
          <label key={key} style={{ display: "block", fontSize: 12.5,
                                    marginBottom: 8 }}>
            {label}
            <input type="number" min="0" value={values[key] || ""}
                   placeholder={placeholder}
                   onChange={(e) => setValues({ ...values,
                                                [key]: e.target.value })}
                   style={{ ...inputStyle, width: 200, marginTop: 3 }} />
          </label>
        ))}
      </div>

      {/* Saved on its own, not with the block above: it is the single source
          of truth for every USD figure in the app, and Finance/QS may set it
          while the generic settings save is Admin-only (owner 2026-08-13). */}
      <div style={{ borderTop: "1px solid var(--sp-border)", margin: "16px 0",
                    paddingTop: 12 }}>
        <div style={{ fontWeight: 600, color: "var(--sp-navy)", fontSize: 13.5 }}>
          Exchange rate</div>
        <p style={{ fontSize: 12, color: "#5a6b78", margin: "2px 0 8px" }}>
          MVR per 1 USD — the peg. Nobody enters a rate on a payment: this is
          used for every USD conversion, and it is stored on each payment as it
          is made. Changing it re-converts every reported USD figure across the
          whole portfolio, so it is limited to Admin, Finance and QS and every
          change is recorded.</p>
        <label style={{ display: "block", fontSize: 12.5 }}>
          MVR per 1 USD
          <span style={{ display: "flex", gap: 8, alignItems: "center",
                         marginTop: 3 }}>
            <input type="number" step="0.01" min="0" value={fxDraft}
                   disabled={!canSetFx}
                   onChange={(e) => setFxDraft(e.target.value)}
                   style={{ ...inputStyle, width: 140 }} />
            {canSetFx && (
              <button disabled={busy || !Number(fxDraft)} style={ghostButton}
                      onClick={async () => {
                        setError(null); setNotice(null);
                        try {
                          const r = await api("/fx/usd-rate", {
                            method: "PUT", body: { rate: Number(fxDraft) } });
                          setFx(r); setFxDraft(String(r.rate));
                          setNotice("Exchange rate saved.");
                        } catch (e) { setError(e.message); }
                      }}>Save rate</button>
            )}
            {fx && String(fx.rate) !== fxDraft && (
              <span style={{ fontSize: 11.5, color: "#b35900" }}>
                unsaved — currently {fx.rate}
              </span>
            )}
          </span>
        </label>
        {!canSetFx && (
          <p style={{ fontSize: 11.5, color: "#5a6b78", margin: "4px 0 0" }}>
            Admin, Finance or QS can change this.</p>
        )}
      </div>

      {error && <p style={{ color: "#c0392b", fontSize: 13 }}>{error}</p>}
      {notice && <p style={{ color: "#1a7f37", fontSize: 13 }}>{notice}</p>}
      <button onClick={save} disabled={busy} style={buttonStyle}>
        {busy ? "Saving…" : "Save company details"}
      </button>
    </section>
    <BankAccounts />
    {me.role === "ADMIN" && <AppearanceSection />}
    <BrandSection canEdit={me.role === "ADMIN"} />
    </div>
  );
}

// Receiving bank accounts — the accounts money lands in, selectable as the
// "account credited" when Finance issues an official receipt. Separate from
// the single "pay to" account printed on invoices above.
const BLANK_ACC = { label: "", bank_name: "", branch: "", account_name: "",
  account_no: "", currency: "USD", swift: "", iban: "", is_cash: false };

function BankAccounts() {
  const [accts, setAccts] = useState(null);
  const [draft, setDraft] = useState(null);   // new/edit form or null
  const [error, setError] = useState(null);

  const load = () => api("/receivables/bank-accounts")
    .then((r) => setAccts(r.accounts)).catch((e) => setError(e.message));
  useEffect(() => { load(); }, []);

  async function save() {
    setError(null);
    if (!draft.label.trim()) { setError("Give the account a label."); return; }
    try {
      if (draft.id)
        await api(`/receivables/bank-accounts/${draft.id}`,
          { method: "PUT", body: draft });
      else
        await api("/receivables/bank-accounts", { method: "POST", body: draft });
      setDraft(null); load();
    } catch (e) { setError(e.message); }
  }
  async function deactivate(a) {
    if (!window.confirm(`Deactivate "${a.label}"?`)) return;
    try { await api(`/receivables/bank-accounts/${a.id}`, { method: "DELETE" }); load(); }
    catch (e) { setError(e.message); }
  }
  async function makePrimary(a) {
    try {
      await api(`/receivables/bank-accounts/${a.id}`,
        { method: "PUT", body: { is_primary: true } });
      load();
    } catch (e) { setError(e.message); }
  }

  return (
    <section style={{ ...card, maxWidth: 620, marginTop: 16 }}>
      <h2 style={{ marginTop: 0, color: "var(--sp-navy)", fontSize: 17 }}>
        Bank accounts
      </h2>
      <p style={{ fontSize: 12, color: "#5a6b78", marginTop: -6 }}>
        The company’s bank accounts — picked as the “account credited” on client
        receipts and the “debit account” on payment vouchers. The
        <strong> primary</strong> account is the “pay to” shown on invoices.
        Cash kept in the office is added here too, marked as cash: a voucher
        paid from it is a cash payment, and the books credit Cash in hand
        instead of a bank. Deactivating keeps past documents intact.
      </p>
      {error && <p style={{ color: "#c0392b", fontSize: 13 }}>{error}</p>}

      {accts == null ? <p style={{ fontSize: 13 }}>Loading…</p> : (
        <table style={{ width: "100%", borderCollapse: "collapse",
                        fontSize: 13, margin: "8px 0" }}>
          <tbody>
            {accts.map((a) => (
              <tr key={a.id} style={{ borderTop: "1px solid var(--sp-border)",
                opacity: a.is_active ? 1 : 0.5 }}>
                <td style={{ padding: "6px 4px" }}>
                  <strong>{a.label}</strong>
                  {a.is_primary && <span style={{ fontSize: 10, marginLeft: 6,
                    padding: "1px 6px", borderRadius: 4, background: "#e6f0f7",
                    color: "var(--sp-navy)", fontWeight: 700 }}>PRIMARY</span>}
                  {a.is_cash && <span style={{ fontSize: 10, marginLeft: 6,
                    padding: "1px 6px", borderRadius: 4, background: "#eef5e6",
                    color: "#3d6b1f", fontWeight: 700 }}>CASH</span>}
                  {!a.is_active && <span style={{ fontSize: 11,
                    color: "#5a6b78" }}> (inactive)</span>}
                  <div style={{ fontSize: 11, color: "#5a6b78" }}>
                    {[a.bank_name, a.account_no, a.currency]
                      .filter(Boolean).join(" · ")}</div>
                </td>
                <td style={{ padding: "6px 4px", textAlign: "right",
                             whiteSpace: "nowrap" }}>
                  {a.is_active && !a.is_primary && !a.is_cash && (
                    <button onClick={() => makePrimary(a)}
                      style={linkBtn}>Make primary</button>
                  )}
                  <button onClick={() => setDraft({ ...a })}
                    style={linkBtn}>Edit</button>
                  {a.is_active && (
                    <button onClick={() => deactivate(a)}
                      style={{ ...linkBtn, color: "#c0392b" }}>Deactivate</button>
                  )}
                </td>
              </tr>
            ))}
            {!accts.length && (
              <tr><td style={{ padding: "6px 4px", color: "#5a6b78" }}>
                No bank accounts yet.</td></tr>
            )}
          </tbody>
        </table>
      )}

      {draft ? (
        <div style={{ border: "1px solid var(--sp-border)", borderRadius: 8,
                      padding: 12, marginTop: 8 }}>
          {[["label", "Label (e.g. BML USD Current)"], ["bank_name", "Bank name"],
            ["branch", "Branch"], ["account_name", "Account name"],
            ["account_no", "Account number"], ["currency", "Currency"],
            ["swift", "SWIFT / BIC"], ["iban", "IBAN"]].map(([k, label]) => (
            <label key={k} style={{ display: "block", fontSize: 13,
                                    marginBottom: 8 }}>
              {label}
              <input value={draft[k] || ""}
                onChange={(e) => setDraft({ ...draft, [k]: e.target.value })}
                style={{ ...inputStyle, width: "100%", marginTop: 3 }} />
            </label>
          ))}
          <label style={{ display: "block", fontSize: 13, marginBottom: 10 }}>
            <input type="checkbox" checked={!!draft.is_cash}
              onChange={(e) => setDraft({ ...draft,
                                          is_cash: e.target.checked })} />{" "}
            This is cash kept in the office, not an account at a bank
          </label>
          <button onClick={save} style={buttonStyle}>Save account</button>
          <button onClick={() => setDraft(null)}
            style={{ ...linkBtn, marginLeft: 10 }}>Cancel</button>
        </div>
      ) : (
        <button onClick={() => setDraft({ ...BLANK_ACC })} style={buttonStyle}>
          + Add receiving account</button>
      )}
    </section>
  );
}

const linkBtn = { border: "none", background: "none", cursor: "pointer",
  color: "var(--sp-navy)", fontSize: 13, marginLeft: 8 };
