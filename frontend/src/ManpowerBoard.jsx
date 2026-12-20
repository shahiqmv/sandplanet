import { useEffect, useMemo, useState } from "react";
import { api, apiDownload } from "./api.js";
import { Btn, Chip, DayPicker, Eyebrow, Stat, card, ghostButton, inputStyle,
         td, th } from "./ui.jsx";

// Manpower across the company on one page (owner 2026-12-16). The count of
// men at a site lived on each site's own page, so knowing where the company
// stood meant opening every site in turn. One day, every site: on the books,
// at work, away; then the last thirty days, the trades, and what is waiting.
// "At work" is attendance, never the allocation sheets; subcontract men stand
// beside our own, never in with them; and there is no pay on the page.

const num = { ...td, textAlign: "right", fontFamily: "var(--font-mono)" };
const numHead = { ...th, textAlign: "right" };
const dim = { color: "var(--faint)" };
const shortDay = (iso) => new Date(iso + "T00:00").toLocaleDateString("en-GB",
  { day: "numeric", month: "short" });
const longDay = (iso) => new Date(iso + "T00:00").toLocaleDateString("en-GB",
  { weekday: "long", day: "numeric", month: "short", year: "numeric" });
const n0 = (v, color) => (v ? <span style={color ? { color } : null}>{v}</span>
                            : <span style={dim}>–</span>);

function Toggle({ value, onChange, options }) {
  return (
    <span style={{ display: "inline-flex", border: "1px solid #BFD6E6",
                   borderRadius: 8, overflow: "hidden" }}>
      {options.map(([key, label]) => (
        <button key={key} type="button" onClick={() => onChange(key)}
                style={{ border: "none", padding: "4px 11px", fontSize: 12.5,
                         cursor: "pointer", fontFamily: "inherit",
                         background: value === key ? "var(--navy)"
                                                   : "var(--paper)",
                         color: value === key ? "#fff" : "var(--navy)" }}>
          {label}</button>
      ))}
    </span>
  );
}

// ---- site by site ----------------------------------------------------------

function BySite({ data, onOpenSite }) {
  const t = data.total;
  const flag = (r) => r.rest_day ? <Chip tone="info">rest day</Chip>
    : !r.attendance_entered && r.books
      ? <Chip tone="warn">{data.is_today ? "no attendance yet"
                                         : "attendance not entered"}</Chip>
      : null;
  return (
    <div style={{ overflowX: "auto" }}>
      <table style={{ width: "100%", borderCollapse: "collapse",
                      minWidth: 860 }}>
        <thead>
          <tr>
            <th style={th}>Site</th>
            <th style={numHead}>On books</th>
            <th style={numHead}>At work</th>
            <th style={numHead}>Absent</th>
            <th style={numHead}>Sick</th>
            <th style={numHead}>Leave</th>
            <th style={numHead}>Not marked</th>
            <th style={numHead}
                title={"Granted leave by HR and held at head office until "
                       + "back; shown against the site they left."}>
              Away on leave</th>
            <th style={{ ...numHead, borderLeft: "1px solid var(--line)" }}
                title="Subcontract men: on site / at work">
              Subcontract</th>
          </tr>
        </thead>
        <tbody>
          {data.sites.map((r) => (
            <tr key={r.id}>
              <td style={td}>
                {onOpenSite && data.is_today ? (
                  <a href="#" onClick={(e) => { e.preventDefault();
                                                onOpenSite(r.id); }}
                     style={{ fontWeight: 700, color: "var(--navy)" }}
                     title="Open this site's manpower, man by man">
                    {r.code}</a>
                ) : <strong>{r.code}</strong>}
                <span style={{ marginLeft: 8, fontSize: 12.5,
                               color: "var(--muted)" }}>{r.name}</span>
                {r.status === "CLOSED" && (
                  <span style={{ marginLeft: 8 }}>
                    <Chip tone="alert">closed</Chip></span>)}
                <span style={{ marginLeft: 8 }}>{flag(r)}</span>
              </td>
              <td style={{ ...num, fontWeight: 700 }}>{r.books}</td>
              <td style={num}>
                {r.attendance_entered ? n0(r.at_work, "var(--green-fg)")
                                      : <span style={dim}>–</span>}</td>
              <td style={num}>{n0(r.absent, "var(--red-fg)")}</td>
              <td style={num}>{n0(r.sick, "var(--amber-fg)")}</td>
              <td style={num}>{n0(r.leave)}</td>
              <td style={num}>
                {r.rest_day ? <span style={dim}>–</span>
                            : n0(r.not_marked, "var(--amber-fg)")}</td>
              <td style={num}>{n0(r.away)}</td>
              <td style={{ ...num, borderLeft: "1px solid var(--line)" }}>
                {r.sub_books
                  ? <>{r.sub_books}<span style={dim}> / </span>
                      <span style={{ color: "var(--green-fg)" }}>
                        {r.sub_at_work}</span></>
                  : <span style={dim}>–</span>}</td>
            </tr>
          ))}
          {data.sites.length === 0 && (
            <tr><td style={td} colSpan={9}>Nobody is allocated to a site
              yet.</td></tr>)}
          {data.sites.length > 1 && (
            <tr style={{ background: "#F2F7FB", fontWeight: 700 }}>
              <td style={td}>Total</td>
              <td style={num}>{t.books}</td>
              <td style={num}>{t.at_work}</td>
              <td style={num}>{t.absent}</td>
              <td style={num}>{t.sick}</td>
              <td style={num}>{t.leave}</td>
              <td style={num}>{t.not_marked}</td>
              <td style={num}>{t.away}</td>
              <td style={{ ...num, borderLeft: "1px solid var(--line)" }}>
                {t.sub_books} / {t.sub_at_work}</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}

// ---- the last thirty days --------------------------------------------------

function Trend({ data }) {
  const [site, setSite] = useState("all");
  const [hover, setHover] = useState(null);
  const tr = data.trend;
  const s = site === "all" ? tr.all
    : tr.sites[site] || { books: [], at_work: [], sub_at_work: [] };
  const days = tr.days;
  const W = 900, H = 210, L = 38, R = 8, T = 10, B = 26;
  const top = Math.max(1, ...s.books, ...s.at_work, ...s.sub_at_work);
  const scale = Math.ceil(top / 5 / (top > 50 ? 10 : 1)) * (top > 50 ? 10 : 1)
                * 5 || 5;
  const slot = (W - L - R) / days.length;
  const y = (v) => T + (H - T - B) * (1 - v / scale);
  const x = (i) => L + slot * i + slot / 2;
  const line = (vals) => vals.map((v, i) => `${i ? "L" : "M"}${x(i)},${y(v)}`)
    .join(" ");
  const i = hover ?? days.length - 1;
  const friday = (iso) => new Date(iso + "T00:00").getDay() === 5;
  return (
    <div>
      <div style={{ display: "flex", gap: 14, alignItems: "center",
                    flexWrap: "wrap", marginBottom: 6 }}>
        {data.sites.length > 1 && (
          <select value={site} onChange={(e) => setSite(e.target.value)}
                  style={{ ...inputStyle, width: 190, padding: "4px 8px" }}>
            <option value="all">{data.company ? "All sites" : "My sites"}
            </option>
            {data.sites.map((r) => (
              <option key={r.id} value={String(r.id)}>{r.code} — {r.name}
              </option>))}
          </select>
        )}
        <span style={{ fontSize: 12.5, color: "var(--muted)" }}>
          <strong style={{ color: "var(--ink)" }}>{shortDay(days[i])}</strong>
          {" · "}
          <span style={{ color: "var(--navy)" }}>■</span> on the books{" "}
          <strong>{s.books[i] ?? 0}</strong>{" · "}
          <span style={{ color: "var(--sky)" }}>■</span> at work{" "}
          <strong>{s.at_work[i] ?? 0}</strong>{" · "}
          <span style={{ color: "#C58A1B" }}>■</span> subcontract at work{" "}
          <strong>{s.sub_at_work[i] ?? 0}</strong>
        </span>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto",
                                              display: "block" }}
           role="img" aria-label="Men on the books and at work, day by day"
           onMouseLeave={() => setHover(null)}>
        {[0, 1, 2, 3, 4, 5].map((k) => {
          const v = (scale / 5) * k;
          return (
            <g key={k}>
              <line x1={L} x2={W - R} y1={y(v)} y2={y(v)}
                    stroke="var(--row-line)" strokeWidth="1" />
              <text x={L - 6} y={y(v) + 3.5} textAnchor="end" fontSize="10"
                    fill="var(--faint)">{v}</text>
            </g>
          );
        })}
        {days.map((d, k) => (
          <g key={d} onMouseEnter={() => setHover(k)}>
            <rect x={L + slot * k} y={T} width={slot} height={H - T - B}
                  fill={k === hover ? "rgba(41,171,226,.10)"
                        : friday(d) ? "rgba(91,107,120,.07)" : "transparent"} />
            <rect x={L + slot * k + slot * 0.18} width={slot * 0.64}
                  y={y(s.at_work[k] || 0)}
                  height={Math.max(0, H - B - y(s.at_work[k] || 0))}
                  fill="var(--sky)" rx="1.5" />
            {(k % 3 === (days.length - 1) % 3) && (
              <text x={x(k)} y={H - 9} textAnchor="middle" fontSize="10"
                    fill="var(--faint)">{shortDay(d)}</text>)}
          </g>
        ))}
        <path d={line(s.sub_at_work)} fill="none" stroke="#C58A1B"
              strokeWidth="1.6" strokeDasharray="4 3" pointerEvents="none" />
        <path d={line(s.books)} fill="none" stroke="var(--navy)"
              strokeWidth="2" pointerEvents="none" />
      </svg>
      <div style={{ fontSize: 11.5, color: "var(--faint)", marginTop: 2 }}>
        Fridays are shaded. A day with no bar is a day whose attendance was
        not entered, or a rest day.
      </div>
    </div>
  );
}

// ---- by category -----------------------------------------------------------

function ByCategory({ data }) {
  const hasSub = data.total.sub_books > 0;
  const [who, setWho] = useState("direct");
  const [what, setWhat] = useState("books");
  const kind = hasSub ? who : "direct";
  const idx = what === "books" ? 0 : 1;
  const cats = data.categories.filter((c) => c[`${kind}_books`] > 0);
  const sites = data.sites.filter((r) =>
    cats.some((c) => c[kind][String(r.id)]));
  const cellOf = (c, id) => (c[kind][String(id)] || [0, 0])[idx];
  const totalOf = (c) => c[`${kind}_${what === "books" ? "books" : "at_work"}`];
  const groups = ["LABOUR", "STAFF"].map((g) => [g, cats.filter(
    (c) => c.grp === g)]).filter(([, list]) => list.length);
  const sum = (list, f) => list.reduce((a, c) => a + f(c), 0);
  return (
    <div>
      <div style={{ display: "flex", gap: 10, flexWrap: "wrap",
                    marginBottom: 8 }}>
        {hasSub && (
          <Toggle value={who} onChange={setWho}
                  options={[["direct", "Our own men"],
                            ["sub", "Subcontract"]]} />)}
        <Toggle value={what} onChange={setWhat}
                options={[["books", "On books"], ["at_work", "At work"]]} />
      </div>
      <div style={{ overflowX: "auto" }}>
        <table style={{ borderCollapse: "collapse", width: "100%" }}>
          <thead>
            <tr>
              <th style={{ ...th, minWidth: 170 }}>Category</th>
              <th style={numHead}>Total</th>
              {sites.map((r) => (
                <th key={r.id} style={numHead} title={r.name}>{r.code}</th>))}
            </tr>
          </thead>
          <tbody>
            {groups.map(([g, list]) => (
              [
                <tr key={g} style={{ background: "#F2F7FB" }}>
                  <td style={{ ...td, fontWeight: 700, color: "var(--navy)" }}>
                    {data.groups[g] || g}</td>
                  <td style={{ ...num, fontWeight: 700 }}>
                    {sum(list, totalOf)}</td>
                  {sites.map((r) => (
                    <td key={r.id} style={{ ...num, fontWeight: 700 }}>
                      {n0(sum(list, (c) => cellOf(c, r.id)))}</td>))}
                </tr>,
                ...list.map((c) => (
                  <tr key={`${g}-${c.id}`}>
                    <td style={{ ...td, paddingLeft: 18 }}>{c.name}</td>
                    <td style={{ ...num, fontWeight: 700 }}>{totalOf(c)}</td>
                    {sites.map((r) => (
                      <td key={r.id} style={num}>{n0(cellOf(c, r.id))}</td>))}
                  </tr>
                )),
              ]
            ))}
            {cats.length === 0 && (
              <tr><td style={td} colSpan={2 + sites.length}>Nobody to
                show.</td></tr>)}
            {groups.length > 1 && (
              <tr style={{ fontWeight: 700 }}>
                <td style={td}>Total</td>
                <td style={num}>{sum(cats, totalOf)}</td>
                {sites.map((r) => (
                  <td key={r.id} style={num}>
                    {n0(sum(cats, (c) => cellOf(c, r.id)))}</td>))}
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// ---- what is waiting -------------------------------------------------------

function Watch({ lines }) {
  const [open, setOpen] = useState(null);
  const color = { alert: "var(--red-fg)", warn: "var(--amber-fg)",
                  info: "var(--navy)" };
  return (
    <div>
      {lines.map((w) => (
        <div key={w.key} style={{ borderTop: "1px solid var(--row-line)" }}>
          <button type="button" disabled={!w.rows.length}
                  onClick={() => setOpen(open === w.key ? null : w.key)}
                  style={{ display: "flex", width: "100%", gap: 10,
                           alignItems: "center", background: "none",
                           border: "none", padding: "8px 2px", fontSize: 13.5,
                           fontFamily: "inherit", textAlign: "left",
                           cursor: w.rows.length ? "pointer" : "default",
                           color: "var(--ink)" }}>
            <span style={{ minWidth: 34, textAlign: "right", fontWeight: 700,
                           fontFamily: "var(--font-mono)",
                           color: color[w.tone] }}>{w.count}</span>
            <span style={{ flex: 1 }}>{w.label}</span>
            {w.rows.length > 0 && (
              <span style={{ fontSize: 12, color: "var(--muted)" }}>
                {open === w.key ? "hide" : "show"}</span>)}
          </button>
          {open === w.key && (
            <table style={{ width: "100%", borderCollapse: "collapse",
                            margin: "0 0 10px" }}>
              <tbody>
                {w.rows.map((r, k) => (
                  <tr key={k}>
                    <td style={{ ...td, width: 96,
                                 fontFamily: "var(--font-mono)",
                                 fontSize: 12 }}>{r.emp_no}</td>
                    <td style={td}>{r.name}
                      {r.trade && (
                        <span style={{ marginLeft: 8, fontSize: 12,
                                       color: "var(--muted)" }}>{r.trade}
                        </span>)}</td>
                    <td style={{ ...td, width: 60 }}>{r.site}</td>
                    <td style={{ ...td, width: 90, whiteSpace: "nowrap" }}>
                      {r.when ? shortDay(r.when) : ""}</td>
                    <td style={{ ...td, width: 130, fontSize: 12,
                                 color: "var(--red-fg)" }}>{r.note}</td>
                  </tr>
                ))}
                {w.count > w.rows.length && (
                  <tr><td style={{ ...td, ...dim }} colSpan={5}>
                    and {w.count - w.rows.length} more</td></tr>)}
              </tbody>
            </table>
          )}
        </div>
      ))}
    </div>
  );
}

// ---- the page --------------------------------------------------------------

export default function ManpowerBoard({ onOpenSite }) {
  const [day, setDay] = useState("");
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    setBusy(true);
    api(`/manpower/board${day ? `?day=${day}` : ""}`)
      .then((d) => { if (live) { setData(d); setError(null); } })
      .catch((e) => { if (live) setError(e.message); })
      .finally(() => { if (live) setBusy(false); });
    return () => { live = false; };
  }, [day]);

  const marked = useMemo(() => {
    if (!data) return 0;
    const t = data.total;
    return t.books - t.not_marked;
  }, [data]);

  if (error && !data) return <section style={card}>{error}</section>;
  if (!data) return <section style={card}>Loading…</section>;

  const t = data.total;
  const q = `?day=${data.day}`;
  const excel = async () => {
    try { await apiDownload(`/manpower/board${q}&export=xlsx`); }
    catch (e) { setError(e.message); }
  };

  return (
    <div style={{ opacity: busy ? 0.6 : 1, transition: "opacity 120ms" }}>
      <section style={card}>
        <div style={{ display: "flex", alignItems: "center", gap: 12,
                      flexWrap: "wrap" }}>
          <h2 style={{ margin: 0, color: "var(--navy)", fontSize: 18 }}>
            Manpower</h2>
          <span style={{ fontSize: 13, color: "var(--muted)" }}>
            {data.scope} · {longDay(data.day)}</span>
          <span style={{ marginLeft: "auto", display: "flex", gap: 8,
                         alignItems: "center", flexWrap: "wrap" }}>
            <DayPicker value={data.day} max={data.today} onChange={setDay} />
            <a href={`/api/v1/manpower/board${q}&export=pdf`} target="_blank"
               rel="noreferrer"
               style={{ ...ghostButton, textDecoration: "none",
                        color: "var(--navy)", padding: "6px 12px" }}>⬇ PDF</a>
            <Btn variant="secondary" onClick={excel}>⬇ Excel</Btn>
          </span>
        </div>
        {error && <p style={{ color: "var(--red-fg)", fontSize: 13,
                              margin: "8px 0 0" }}>{error}</p>}

        <div style={{ display: "flex", gap: 14, flexWrap: "wrap",
                      marginTop: 18 }}>
          <Stat value={data.strength} label="On the books"
                context={t.away ? `${t.away} of them away on leave`
                                : "our own men"} />
          <Stat value={t.at_work} label="At work" tone="ok"
                context={marked ? `of ${marked} marked` : "nothing marked yet"} />
          <Stat value={t.absent + t.sick} label="Absent or sick"
                tone={t.absent + t.sick ? "alert" : "info"}
                context={`${t.absent} absent · ${t.sick} sick`} />
          <Stat value={t.leave + t.away} label="On leave"
                context={`${t.away} away · ${t.leave} marked on the day`} />
          <Stat value={t.not_marked} label="Not marked"
                tone={data.awaiting.length ? "warn" : "info"}
                context={data.awaiting.length
                  ? `${data.awaiting.length} site${data.awaiting.length === 1
                      ? "" : "s"} still to enter` : "every site has entered"} />
          <Stat value={t.sub_at_work} label="Subcontract at work"
                context={`of ${t.sub_books} on site`} />
        </div>
        {data.awaiting.length > 0 && (
          <p style={{ margin: "14px 0 0", fontSize: 13,
                      color: "var(--amber-fg)" }}>
            Attendance not entered{data.is_today ? " yet" : ""}:{" "}
            {data.awaiting.join(", ")}. Their men are counted as not marked,
            so the figure at work is short by them.</p>
        )}
      </section>

      <section style={{ ...card, marginTop: 14 }}>
        <Eyebrow>Site by site</Eyebrow>
        <BySite data={data} onOpenSite={onOpenSite} />
      </section>

      <section style={{ ...card, marginTop: 14 }}>
        <Eyebrow>The last {data.trend.days.length} days</Eyebrow>
        <Trend data={data} />
      </section>

      <section style={{ ...card, marginTop: 14 }}>
        <Eyebrow>By category</Eyebrow>
        <ByCategory data={data} />
      </section>

      {data.watch && data.watch.length > 0 && (
        <section style={{ ...card, marginTop: 14 }}>
          <Eyebrow>To watch</Eyebrow>
          <Watch lines={data.watch} />
        </section>
      )}
    </div>
  );
}
