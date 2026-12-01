import { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";
import ShiftsEditor from "./ShiftsEditor.jsx";
import { twsDefaultDate } from "./QADocs.jsx";
import { Btn, Eyebrow, Icon, IssuedStamp, RefStamp, StampTile, StatusChip,
         buttonStyle, card, ghostButton, inputStyle, td, th }
  from "./ui.jsx";

// The Saturday-to-Friday week that has just finished. Maldives runs Sat–Thu
// with Friday the rest day, so the week ends on a Friday (owner 2026-08-31).
function lastWeek() {
  const iso = (d) => d.toISOString().slice(0, 10);
  const today = new Date();
  const back = (today.getDay() + 1) % 7;          // getDay: Sun 0 … Sat 6
  const thisSat = new Date(today);
  thisSat.setDate(today.getDate() - back);        // the Saturday just gone
  const from = new Date(thisSat);
  from.setDate(thisSat.getDate() - 7);            // the Saturday before it
  const to = new Date(from);
  to.setDate(from.getDate() + 6);                 // its Friday
  return [iso(from), iso(to)];
}

const CAN_SEE_SUBCONTRACTORS = ["SITE_ADMIN", "SITE_ENGINEER", "PM",
                                "DIRECTOR", "ADMIN"];
const CAN_CREATE_DPR = ["SITE_ENGINEER", "SITE_ADMIN", "PM", "DIRECTOR", "ADMIN"];
const CAN_CREATE_MR = ["SITE_ADMIN", "SITE_ENGINEER", "PM", "DIRECTOR", "ADMIN"];

export default function SiteDashboard({ site, me, project, onNewDpr, onNewMr,
                                        onNewQa, onAttendance, onDma,
                                        onManpower, onNewPyr, onPyrRegister,
                                        onPettyCash, onStock, onTools,
                                        onCreateGrn, onNewPmr, onOpenDoc,
                                        onSubmittals,
                                        onWorkforce, onVessels, onUnits,
                                        onTesting, onHealth, refresh }) {
  const [dash, setDash] = useState(null);
  const [showShifts, setShowShifts] = useState(false);
  const [register, setRegister] = useState(null);
  const [mrs, setMrs] = useState([]);
  const [pmrs, setPmrs] = useState([]);
  const [incomingLms, setIncomingLms] = useState([]);
  const [grns, setGrns] = useState([]);
  const [pyrs, setPyrs] = useState([]);
  const [stock, setStock] = useState(null);
  // The report range defaults to the last full Saturday-to-Friday week —
  // the one a client is asking about on a Saturday morning.
  const [repFrom, setRepFrom] = useState(() => lastWeek()[0]);
  const [repTo, setRepTo] = useState(() => lastWeek()[1]);

  const projectParam = project ? `&project=${project.id}` : "";

  // Two loads, not one. Only the DPR/TWS register is project-scoped, but it
  // used to share a callback with the other seven requests — so the moment
  // the project list resolved and projectParam went from "" to "&project=N",
  // every one of them fired a second time. Switching project re-fetched the
  // whole page for the same reason (owner 2026-08-30: the site page is slow).
  const loadSite = useCallback(() => {
    api(`/dashboards/site/${site.id}`).then(setDash);
    api(`/documents/list?site=${site.id}&doc_type=MR`).then(setMrs);
    api(`/documents/list?site=${site.id}&doc_type=PMR`).then(setPmrs)
      .catch(() => setPmrs([]));
    api(`/documents/list?site=${site.id}&doc_type=PYR`).then(setPyrs)
      .catch(() => setPyrs([]));
    api(`/documents/list?site=${site.id}&doc_type=LM&status=DEPARTED`)
      .then(setIncomingLms);
    api(`/documents/list?site=${site.id}&doc_type=GRN`).then(setGrns)
      .catch(() => setGrns([]));
    api(`/stock/${site.id}`).then(setStock).catch(() => setStock(null));
  }, [site.id]);

  const loadRegister = useCallback(() => {
    api(`/registers/dpr-tws?site=${site.id}${projectParam}`)
      .then(setRegister);
  }, [site.id, projectParam]);

  useEffect(loadSite, [loadSite, refresh]);
  useEffect(loadRegister, [loadRegister, refresh]);

  const canCreate = CAN_CREATE_DPR.includes(me.role);
  const canMr = CAN_CREATE_MR.includes(me.role);
  const gaps = register?.rows.filter((r) => r.gap).length || 0;
  // Today's obligations come first (design brief: dashboard order is
  // priority order) — DPR + TWS as stamp tiles
  const dprIssued = dash?.dpr_today &&
    ["ISSUED", "VERIFIED"].includes(dash.dpr_today.status);
  // "Tomorrow's schedule" is a TWS dated for the NEXT working day — the same
  // date "Prepare TWS" defaults to — not today's TWS (owner 2026-07-14).
  const tws = dash?.tws_by_date?.[twsDefaultDate()];
  const twsRef = tws?.ref;

  // Head Office is not a project — no DPR/MR/procurement/etc. Just the office
  // staff's attendance + roster (owner 2026-08-02). HR uses the dedicated
  // "Head Office" page under People; this is the fallback if MLE is opened
  // from the Sites list.
  if (site.is_head_office) {
    return (
      <section style={card}>
        <Eyebrow>Head Office · {site.code}</Eyebrow>
        <p style={{ color: "var(--muted)", fontSize: 13, marginTop: 6 }}>
          Head Office is an office-staff record, not a project — attendance
          and the office's petty cash are kept here.</p>
        <div style={{ display: "flex", gap: 8, marginTop: 10,
                      flexWrap: "wrap" }}>
          <Btn variant="primary" onClick={onAttendance}>
            <Icon name="clock" />Attendance</Btn>
          <Btn variant="secondary" onClick={onWorkforce}>
            <Icon name="users" />Staff</Btn>
          <Btn variant="secondary" onClick={onPettyCash}>
            <Icon name="wallet" />Petty Cash</Btn>
        </div>
      </section>
    );
  }

  return (
    <>
      {showShifts && (
        <div onClick={() => setShowShifts(false)}
             style={{ position: "fixed", inset: 0,
                      background: "rgba(0,0,0,.4)", display: "flex",
                      alignItems: "center", justifyContent: "center",
                      zIndex: 60, padding: 16 }}>
          <div onClick={(e) => e.stopPropagation()}
               style={{ ...card, maxWidth: 640, width: "94vw",
                        maxHeight: "88vh", overflowY: "auto", margin: 0 }}>
            <div style={{ display: "flex", alignItems: "baseline" }}>
              <h2 style={{ margin: 0, color: "var(--sp-navy)",
                           fontSize: 16 }}>
                Shifts — {site.code}</h2>
              <button onClick={() => setShowShifts(false)}
                      style={{ ...ghostButton, marginLeft: "auto" }}>
                Close</button>
            </div>
            <div style={{ marginTop: 10 }}>
              <ShiftsEditor siteId={site.id}
                canEdit={["PM", "DIRECTOR", "ADMIN"].includes(me.role)} />
            </div>
          </div>
        </div>
      )}
      <Eyebrow meta={gaps > 0 ? `${gaps} gap day${gaps === 1 ? "" : "s"} in `
                                + "the last two weeks" : null}
               metaTone="alert">
        Today's obligations
      </Eyebrow>
      <div style={{ display: "flex", gap: 12, flexWrap: "wrap",
                    marginBottom: 14 }}>
        <StampTile title="Daily Progress Report"
          done={!!dash?.dpr_today}
          doneStamp={dash?.dpr_today && (
            <a href="#" onClick={(e) => { e.preventDefault();
                                          onOpenDoc(dash.dpr_today.ref); }}
               style={{ textDecoration: "none" }}>
              <IssuedStamp refText={dash.dpr_today.ref}
                label={dash.dpr_today.status === "VERIFIED" ? "VERIFIED"
                       : dprIssued ? "ISSUED" : "DRAFT"} />
            </a>
          )}
          dueText="Due by end of working day"
          action={canCreate && (
            <Btn variant="primary" onClick={onNewDpr}>Prepare DPR</Btn>
          )} />
        <StampTile title="Tomorrow Work Schedule"
          done={!!twsRef}
          doneStamp={twsRef && (
            <a href="#" onClick={(e) => { e.preventDefault();
                                          onOpenDoc(twsRef); }}
               style={{ textDecoration: "none" }}>
              <IssuedStamp refText={twsRef} />
            </a>
          )}
          dueText="Issue with today's DPR"
          action={canCreate && (
            <Btn variant="primary" onClick={() => onNewQa("TWS")}>
              Prepare TWS</Btn>
          )} />
        <StampTile title="Manpower Allocation"
          done={dash?.dma_today?.status === "ISSUED"}
          doneStamp={dash?.dma_today && (
            <a href="#" onClick={(e) => { e.preventDefault(); onDma(); }}
               style={{ textDecoration: "none" }}>
              <IssuedStamp refText={dash.dma_today.ref} />
            </a>
          )}
          dueText={dash?.dma_today
            ? "Drafted — PM issues the allocation"
            : "Allocate the crew from yesterday's TWS"}
          action={["SITE_ENGINEER", "PM", "DIRECTOR", "ADMIN"].includes(me.role) && (
            <Btn variant="primary" onClick={onDma}>
              {dash?.dma_today ? "Open allocation" : "Allocate manpower"}
            </Btn>
          )} />
      </div>

      <section style={{ ...card, display: "flex", gap: 24, alignItems: "center",
                        flexWrap: "wrap" }}>
        <div style={{ flex: 1, minWidth: 200, fontSize: 12,
                      color: "var(--muted)" }}>
          {dash ? `${dash.unverified_dprs} DPR${dash.unverified_dprs === 1
                    ? "" : "s"} awaiting PM verification` : ""}
        </div>
        <span style={{ display: "flex", gap: 8, flexWrap: "wrap",
                       alignItems: "center" }}>
          {/* Raise a document — navy (authority chain starts here) */}
          {/* One button for the whole submittal family, not one per type.
              There were six here — IR, MAR, SD, MS, the civil menu and Test —
              and the row grew with every module we added. They all live on
              the submittals page now, which is where you raise them and where
              the register is (owner 2026-08-30). */}
          {["SITE_ENGINEER", "SITE_ADMIN", "PM", "DIRECTOR", "ADMIN", "QS"]
            .includes(me.role) && onSubmittals && (
            <Btn variant="navy" onClick={onSubmittals}
                 title="Inspections, material approvals, drawings, method statements, civil submittals and mock-ups">
              <Icon name="clipboard" />Submittals
              {dash?.submittals?.open > 0 && (
                <span style={{ marginLeft: 6, padding: "1px 7px",
                               borderRadius: 999, fontSize: 11.5,
                               fontWeight: 700, background: "rgba(255,255,255,.22)" }}>
                  {dash.submittals.open}
                </span>
              )}
            </Btn>
          )}
          {/* A sample is taken at the pour, by the same person and on the
              same day as an IR — so it is raised from the same place
              (owner 2026-08-29). The cross-site register lives under Quality. */}
          {["SITE_ENGINEER", "PM", "DIRECTOR", "ADMIN"].includes(me.role) && (
            <Btn variant="navy" onClick={onTesting}
                 title="Record a concrete cube, compaction, pressure or other test sample">
              + Test</Btn>
          )}
          {canMr && (
            <Btn variant="navy" onClick={onNewMr}>+ MR</Btn>
          )}
          {["SITE_ENGINEER", "SITE_ADMIN", "PM", "DIRECTOR", "ADMIN"].includes(me.role) && (
            <Btn variant="navy" onClick={onNewPmr}
                 title="Project Material Requisition — request imported material">
              <Icon name="globe" />Import request</Btn>
          )}
          {["SITE_ADMIN", "SITE_ENGINEER", "PM", "DIRECTOR", "ADMIN"].includes(me.role) && (
            <Btn variant="navy" onClick={onNewPyr}>+ Payment</Btn>
          )}
          {/* Site registers — quieter secondary buttons with icons */}
          <span style={{ width: 1, alignSelf: "stretch",
                         background: "var(--line)", margin: "0 4px" }} />
          {["SITE_ADMIN", "SITE_ENGINEER", "PM", "FINANCE", "DIRECTOR", "ADMIN"]
            .includes(me.role) && (
            <Btn variant="secondary" onClick={onPettyCash}>
              <Icon name="wallet" />Petty Cash</Btn>
          )}
          {["SITE_ADMIN", "SITE_ENGINEER", "PM", "DIRECTOR", "ADMIN"].includes(me.role) && (
            <Btn variant="secondary" onClick={onStock}>
              <Icon name="box" />Stock</Btn>
          )}
          {["SITE_ADMIN", "SITE_ENGINEER", "PM", "DIRECTOR", "ADMIN"].includes(me.role) && (
            <Btn variant="secondary" onClick={onTools}>
              <Icon name="wrench" />Tools</Btn>
          )}
          {["SITE_ADMIN", "SITE_ENGINEER", "PM", "FINANCE", "HO_HR", "DIRECTOR", "ADMIN"]
            .includes(me.role) && (
            <Btn variant="secondary" onClick={onAttendance}>
              <Icon name="clock" />Attendance</Btn>
          )}
          {/* Shift timetable: the PM defines his site's shifts here since the
              Sites management page is HO-only (owner 2026-08-25). */}
          {["PM", "DIRECTOR", "ADMIN"].includes(me.role) && (
            <Btn variant="secondary" onClick={() => setShowShifts(true)}>
              <Icon name="clock" />Shifts</Btn>
          )}
          {CAN_SEE_SUBCONTRACTORS.includes(me.role) && (
            <Btn variant="secondary" onClick={() => onWorkforce()}>
              <Icon name="users" />Workforce</Btn>
          )}
          {/* A site that runs gangs touches their page daily, and it sat
              three levels down. Offered only where there is one, so a site
              without never sees it (owner 2026-09-12). */}
          {CAN_SEE_SUBCONTRACTORS.includes(me.role)
            && dash?.subcontract?.gangs > 0 && (
            <Btn variant="secondary" onClick={() => onWorkforce("subcontract")}>
              <Icon name="users" />Subcontractors
              <span style={{ marginLeft: 6, fontWeight: 400, opacity: .8 }}>
                {dash.subcontract.gangs} {dash.subcontract.gangs === 1
                  ? "gang" : "gangs"} · {dash.subcontract.men} men
                {dash.subcontract.valuations_awaiting > 0
                  && ` · ${dash.subcontract.valuations_awaiting} awaiting`}
              </span></Btn>
          )}
          {/* Unit progress opens its own page — the tracker is a report, not
              a dashboard tile (owner 2026-08-23). */}
          {onUnits && (
            <Btn variant="secondary" onClick={onUnits}>
              <Icon name="grid" />Unit Progress</Btn>
          )}
          {onVessels && (
            <Btn variant="secondary" onClick={onVessels}
                 title="Live positions of local vessels (FollowMe)">
              <Icon name="anchor" />Vessels nearby</Btn>
          )}
        </span>
      </section>

      {/* The register itself moved to its own page. Eight submittal types
          on one dashboard meant eight list requests before the page could
          paint, and a list that only ever grows (owner 2026-08-30). What
          stays here is the state of it, which rides along on the dashboard
          request that was already being made. */}
      {dash?.submittals?.total > 0 && onSubmittals && (
        <section style={card}>
          <div style={{ display: "flex", alignItems: "baseline", gap: 12,
                        flexWrap: "wrap" }}>
            <h2 style={{ margin: 0, color: "var(--sp-navy)", fontSize: 15 }}>
              Submittals
            </h2>
            <span style={{ fontSize: 12.5, color: "var(--muted)" }}>
              {dash.submittals.total} on record
              {dash.submittals.open > 0 && (
                <> · <b style={{ color: "var(--amber-fg)" }}>
                  {dash.submittals.open} open</b></>
              )}
              {dash.submittals.with_client > 0 && (
                <> · {dash.submittals.with_client} awaiting the client</>
              )}
            </span>
            <Btn variant="secondary" style={{ marginLeft: "auto" }}
                 onClick={onSubmittals}>Open register</Btn>
          </div>
          <div style={{ display: "flex", gap: 7, flexWrap: "wrap",
                        marginTop: 12 }}>
            {dash.submittals.types.map((t) => (
              <button key={t.doc_type} onClick={onSubmittals}
                      title={t.label}
                      style={{ padding: "5px 12px", borderRadius: 999,
                               fontSize: 12.5, cursor: "pointer",
                               fontFamily: "inherit", color: "var(--muted)",
                               border: "1px solid var(--line)",
                               background: "transparent" }}>
                {t.doc_type} <b style={{ color: "var(--navy)" }}>{t.total}</b>
                {t.open > 0 && (
                  <span style={{ color: "var(--amber-fg)" }}>
                    {" "}· {t.open} open</span>
                )}
              </button>
            ))}
          </div>
        </section>
      )}

      {dash?.manpower && dash.manpower.roster_total > 0 && (
        <section style={card}>
          <div style={{ display: "flex", alignItems: "baseline", gap: 10,
                        flexWrap: "wrap" }}>
            <h2 style={{ margin: 0, color: "var(--navy)", fontSize: 15 }}>
              <Icon name="users" size={15} />Manpower today
            </h2>
            <span style={{ fontSize: 12.5, color: "var(--muted)" }}>
              {dash.manpower.roster_total} on roster
              {dash.manpower.attendance_entered ? (
                <> · <b style={{ color: "var(--green-fg)" }}>
                  {dash.manpower.present} present</b>
                {dash.manpower.absent > 0 && (
                  <> · <b style={{ color: "var(--red-fg)" }}>
                    {dash.manpower.absent} absent/leave</b></>
                )}
                {dash.manpower.allocated != null && (
                  <> · {dash.manpower.allocated} allocated to tasks
                  {dash.manpower.idle > 0 && (
                    <> · <b style={{ color: "var(--amber-fg)" }}>
                      {dash.manpower.idle} idle</b></>
                  )}</>
                )}</>
              ) : " · attendance not entered yet today"}
            </span>
            <a href="#" onClick={(e) => { e.preventDefault(); onManpower(); }}
               style={{ marginLeft: "auto", fontSize: 12.5,
                        color: "var(--navy)" }}>
              Full breakdown →
            </a>
          </div>
          {/* Worker health (SOP-HR-04): what is open, what nobody has
              attended to, and any outbreak — on the page the PM lives on. */}
          {dash?.health && (dash.health.open > 0 || dash.health.alerts?.length > 0
                            || dash.health.repeat > 0) && (
            <div style={{ marginTop: 8, padding: "6px 10px", borderRadius: 6,
                          background: dash.health.alerts?.length || dash.health.overdue
                            ? "#fbeae8" : "#eef4fb",
                          border: `1px solid ${dash.health.alerts?.length || dash.health.overdue
                            ? "#e4b4ae" : "#bcd3e8"}`,
                          fontSize: 13, display: "flex", gap: 10,
                          alignItems: "center", flexWrap: "wrap" }}>
              <b style={{ color: dash.health.alerts?.length || dash.health.overdue
                            ? "#a3271b" : "#16527E" }}>
                🩺 {dash.health.open} health case(s) open
              </b>
              <span style={{ color: "#5a6b78" }}>
                {dash.health.unattended > 0 && `${dash.health.unattended} not yet attended`}
                {dash.health.overdue > 0 && ` (${dash.health.overdue} over 24 h)`}
                {dash.health.referred_out > 0 && ` · ${dash.health.referred_out} with a doctor`}
                {dash.health.repeat > 0 && ` · ${dash.health.repeat} repeat sickness`}
                {dash.health.alerts?.length > 0 && ` · OUTBREAK: ${dash.health.alerts.map((a) => a.label).join(", ")}`}
              </span>
              {onHealth && (
                <Btn variant="primary" style={{ marginLeft: "auto" }} onClick={onHealth}>
                  Health log</Btn>
              )}
            </div>
          )}
          {/* OT waiting on the PM, with what it costs — the PM used to find
              out only by opening the right day (owner 2026-09-03). */}
          {dash?.ot_pending?.rows > 0 && (
            <div style={{ marginTop: 8, padding: "6px 10px", borderRadius: 6,
                          background: "#fff7e0", border: "1px solid #e0c66b",
                          fontSize: 13, display: "flex", gap: 10,
                          alignItems: "center", flexWrap: "wrap" }}>
              <b style={{ color: "#8a6d00" }}>
                ⏱ {dash.ot_pending.rows} OT row(s) awaiting your approval
              </b>
              <span style={{ color: "#5a6b78" }}>
                over {dash.ot_pending.days} day(s)
                {dash.ot_pending.oldest_day
                  && dash.ot_pending.days > 1
                  && ` since ${dash.ot_pending.oldest_day}`}
                {" · "}{Number(dash.ot_pending.hours)} h
                {dash.ot_pending.cost.length > 0 && " · "}
                {dash.ot_pending.cost.map((c) =>
                  `${c.currency} ${Number(c.amount).toLocaleString("en-US",
                    { minimumFractionDigits: 2 })}`).join(" · ")}
              </span>
              <Btn variant="primary" style={{ marginLeft: "auto" }}
                   onClick={() => onAttendance("ot",
                                               dash.ot_pending.oldest_day)}>
                Review &amp; approve</Btn>
            </div>
          )}
          <div style={{ display: "none" }}>
          </div>
          {dash.manpower.dpr_mismatch && (
            <p style={{ fontSize: 12, color: "var(--amber-fg)",
                        margin: "6px 0 0" }}>
              ⚠ Today's DPR reports {dash.manpower.dpr_total} manpower but
              attendance shows {dash.manpower.present} present — worth a
              check before the client asks.
            </p>
          )}
          {dash.manpower.register_gap > 0 && (
            <p style={{ fontSize: 12, color: "var(--amber-fg)",
                        margin: "6px 0 0" }}>
              ⚠ The DPR ({dash.manpower.latest_reported?.date}) reports{" "}
              {dash.manpower.latest_reported?.total} men but the worker
              register holds {dash.manpower.roster_total} —{" "}
              {dash.manpower.register_gap} unregistered. Register the
              subcontract crews or complete the transfers, or they stay
              invisible to attendance, allocation and payroll.
            </p>
          )}
          <div style={{ display: "flex", gap: 18, flexWrap: "wrap",
                        marginTop: 10 }}>
            {dash.manpower.top.map((c) => (
              <div key={c.name} style={{ flex: 1, minWidth: 140 }}>
                <div style={{ fontSize: 12, marginBottom: 2 }}>
                  {c.name}{" "}
                  <span style={{ fontFamily: "var(--font-mono)",
                                 color: "var(--muted)" }}>
                    {dash.manpower.attendance_entered
                      ? `${c.present}/${c.roster}` : c.roster}
                  </span>
                </div>
                <div style={{ background: "var(--row-line)", borderRadius: 4,
                              height: 9 }}>
                  <div style={{ height: 9, borderRadius: 4,
                                width: `${100 * (dash.manpower
                                  .attendance_entered ? c.present : c.roster)
                                  / Math.max(c.roster, 1)}%`,
                                background: "var(--sky)" }} />
                </div>
              </div>
            ))}
            {dash.manpower.others_roster > 0 && (
              <div style={{ fontSize: 12, color: "var(--faint)",
                            alignSelf: "end" }}>
                +{dash.manpower.others_roster} in other categories
              </div>
            )}
          </div>
        </section>
      )}

      {/* Receiving goods is a site responsibility — the boats/GRN section
          is always visible, never lost behind an empty list (owner,
          2026-07-08). The GRN prefills its lines from the manifest. */}
      <section style={{ ...card,
                        background: incomingLms.length ? "#fff8e6"
                                                       : "var(--paper)" }}>
        <div style={{ display: "flex", alignItems: "baseline", gap: 12,
                      flexWrap: "wrap" }}>
          <h2 style={{ marginTop: 0, color: "var(--navy)", fontSize: 15 }}>
            <Icon name="boat" size={15} />Incoming boats &amp; goods receiving
          </h2>
          {canMr && (
            <Btn onClick={() => onCreateGrn()}
                 title="Enter stock already on site (no boat/manifest) — a GRN
that adds your existing quantities to the system"
                 style={{ marginLeft: "auto", padding: "4px 12px",
                          fontSize: 13 }}>
              + Opening stock (GRN)
            </Btn>
          )}
        </div>
        {incomingLms.map((lm) => (
          <div key={lm.ref} style={{ display: "flex", gap: 12,
                                     alignItems: "center", padding: "4px 0",
                                     flexWrap: "wrap" }}>
            <a href="#" onClick={(e) => { e.preventDefault();
                                          onOpenDoc(lm.ref); }}
               style={{ textDecoration: "none" }}>
              <RefStamp>{lm.ref}</RefStamp>
            </a>
            <span style={{ fontSize: 13, color: "var(--muted)" }}>
              {lm.payload?.vessel} · expected {lm.payload?.expected_arrival}
            </span>
            {(() => {
              // A receipt already in progress for this boat: continue it,
              // never start a second one (SJR counted LM-068 three times).
              const live = (grns || []).find((g) => !g.is_void
                && g.payload?.manifest_ref === lm.ref
                && ["DRAFT", "COUNTED"].includes(g.status));
              if (live) {
                return (
                  <Btn variant="secondary" onClick={() => onOpenDoc(live.ref)}
                       style={{ marginLeft: "auto", padding: "4px 12px",
                                fontSize: 13 }}
                       title={live.status === "COUNTED"
                         ? "Counted — waiting for the Site Engineer to verify"
                         : "A draft GRN is open for this manifest"}>
                    {live.status === "COUNTED"
                      ? `${live.ref} counted · awaiting verification`
                      : `Continue ${live.ref}`}
                  </Btn>
                );
              }
              return canMr && (
                <Btn variant="navy" onClick={() => onCreateGrn(lm.ref)}
                     style={{ marginLeft: "auto", padding: "4px 12px",
                              fontSize: 13 }}>
                  Receive → New GRN
                </Btn>
              );
            })()}
          </div>
        ))}
        {incomingLms.length === 0 && (
          <p style={{ fontSize: 13, color: "var(--muted)", margin: 0 }}>
            No manifests in transit right now. When Head Office despatches a
            boat, it appears here — receiving it creates the GRN with the
            manifest's lines pre-filled.
          </p>
        )}

        {grns.length > 0 && (() => {
          // Drafts first so a half-entered opening-stock GRN is easy to find
          // and re-open (owner: teams close drafts and lose their place).
          const sorted = [...grns].sort((a, b) =>
            (a.status === "DRAFT" ? 0 : 1) - (b.status === "DRAFT" ? 0 : 1)
            || b.ref.localeCompare(a.ref));
          const drafts = grns.filter((g) => g.status === "DRAFT").length;
          return (
            <div style={{ marginTop: 14, borderTop: "1px solid var(--sp-border)",
                          paddingTop: 10 }}>
              <div style={{ fontSize: 13, fontWeight: 600, color: "var(--navy)",
                            marginBottom: 6 }}>
                Goods Received Notes
                {drafts > 0 && (
                  <span style={{ marginLeft: 8, fontSize: 12, fontWeight: 500,
                                 color: "#b35900" }}>
                    · {drafts} draft{drafts > 1 ? "s" : ""} to finish</span>
                )}
              </div>
              <table style={{ width: "100%", borderCollapse: "collapse",
                              fontSize: 13 }}>
                <tbody>
                  {sorted.slice(0, 12).map((g) => (
                    <tr key={g.ref} style={g.status === "DRAFT"
                      ? { background: "#fff8e6" } : {}}>
                      <td style={{ ...td, width: 130 }}>
                        <a href="#" onClick={(e) => { e.preventDefault();
                                                      onOpenDoc(g.ref); }}
                           style={{ color: "var(--sp-navy)", fontWeight: 600 }}>
                          {g.ref}</a>
                      </td>
                      <td style={td}>{g.doc_date}</td>
                      <td style={td}>
                        {g.payload?.opening_stock ? "Opening stock"
                         : g.payload?.manifest_ref || ""}</td>
                      <td style={{ ...td, textAlign: "right" }}>
                        {g.status === "DRAFT"
                          ? <span style={{ color: "#b35900", fontWeight: 600 }}>
                              Draft — continue →</span>
                          : <StatusChip status={g.is_void ? "VOID" : g.status} />}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        })()}
      </section>

      {(dash?.materials_in_transit_count > 0 ||
        dash?.pending_materials_count > 0) && (
        <section style={card}>
          <h2 style={{ marginTop: 0, color: "var(--navy)", fontSize: 15 }}>
            <Icon name="truck" size={15} />Materials yet to reach the site
          </h2>
          <div style={{ display: "flex", gap: 24, flexWrap: "wrap" }}>
            <div style={{ flex: 1, minWidth: 240 }}>
              <div style={{ fontSize: 12.5, fontWeight: 700,
                            color: "var(--navy)", marginBottom: 4 }}>
                On the water · {dash.materials_in_transit_count}
              </div>
              {dash.materials_in_transit.map((m, i) => (
                <div key={i} style={{ fontSize: 12.5, padding: "2px 0",
                                      borderTop: "1px solid var(--row-line)",
                                      display: "flex", gap: 8 }}>
                  <span style={{ flex: 1 }}>{m.description}</span>
                  <span style={{ fontFamily: "var(--font-mono)",
                                 color: "var(--muted)" }}>
                    {m.qty} {m.unit}</span>
                </div>
              ))}
              {dash.materials_in_transit_count >
                dash.materials_in_transit.length && (
                <div style={{ fontSize: 11.5, color: "var(--faint)" }}>
                  … and {dash.materials_in_transit_count
                         - dash.materials_in_transit.length} more lines
                </div>
              )}
              {dash.materials_in_transit_count === 0 && (
                <div style={{ fontSize: 12, color: "var(--faint)" }}>
                  nothing in transit</div>
              )}
            </div>
            <div style={{ flex: 1, minWidth: 240 }}>
              <div style={{ fontSize: 12.5, fontWeight: 700,
                            color: "var(--amber-fg)", marginBottom: 4 }}>
                Pending with Head Office · {dash.pending_materials_count}
              </div>
              {dash.pending_materials.map((m, i) => (
                <div key={i} style={{ fontSize: 12.5, padding: "2px 0",
                                      borderTop: "1px solid var(--row-line)",
                                      display: "flex", gap: 8 }}>
                  <span style={{ flex: 1 }}>{m.description}</span>
                  <span style={{ fontFamily: "var(--font-mono)",
                                 color: "var(--muted)" }}>
                    {m.qty} {m.unit}</span>
                </div>
              ))}
              {dash.pending_materials_count >
                dash.pending_materials.length && (
                <div style={{ fontSize: 11.5, color: "var(--faint)" }}>
                  … and {dash.pending_materials_count
                         - dash.pending_materials.length} more lines
                </div>
              )}
              {dash.pending_materials_count === 0 && (
                <div style={{ fontSize: 12, color: "var(--faint)" }}>
                  nothing outstanding</div>
              )}
            </div>
          </div>
        </section>
      )}

      {stock?.balances?.length > 0 && (() => {
        const low = stock.balances.filter((b) => Number(b.on_hand) <= 0);
        return (
          <section style={card}>
            <div style={{ display: "flex", alignItems: "baseline", gap: 10,
                          flexWrap: "wrap" }}>
              <h2 style={{ margin: 0, color: "var(--navy)", fontSize: 15 }}>
                <Icon name="box" size={15} />Site stock</h2>
              <span style={{ fontSize: 12.5, color: "var(--muted)" }}>
                {stock.balances.length} item
                {stock.balances.length === 1 ? "" : "s"} on hand</span>
              <button onClick={onStock}
                      style={{ ...ghostButton, marginLeft: "auto",
                               padding: "2px 12px", fontSize: 12 }}>
                View stock →</button>
            </div>
            {low.length > 0 ? (
              <div style={{ marginTop: 8 }}>
                <div style={{ fontSize: 12.5, fontWeight: 700,
                              color: "var(--red-fg)", marginBottom: 4 }}>
                  ⚠ {low.length} item{low.length === 1 ? "" : "s"} at or below
                  zero — reconcile or replenish
                </div>
                {low.slice(0, 6).map((b) => (
                  <div key={b.item_id}
                       style={{ fontSize: 12.5, padding: "2px 0",
                                borderTop: "1px solid var(--row-line)",
                                display: "flex", gap: 8 }}>
                    <span style={{ flex: 1 }}>{b.description}</span>
                    <span style={{ fontFamily: "var(--font-mono)",
                                   color: Number(b.on_hand) < 0
                                     ? "var(--red-fg)" : "var(--muted)" }}>
                      {b.on_hand} {b.unit}</span>
                  </div>
                ))}
                {low.length > 6 && (
                  <div style={{ fontSize: 11.5, color: "var(--faint)" }}>
                    … and {low.length - 6} more</div>
                )}
              </div>
            ) : (
              <div style={{ fontSize: 12, color: "var(--faint)", marginTop: 6 }}>
                All balances positive.</div>
            )}
          </section>
        );
      })()}

      {mrs.length > 0 && (
        <section style={card}>
          <h2 style={{ marginTop: 0, color: "var(--sp-navy)", fontSize: 15 }}>
            Material Requisitions
          </h2>
          <table style={{ width: "100%", borderCollapse: "collapse" }}>
            <tbody>
              {mrs.slice(0, 8).map((mr) => (
                <tr key={mr.ref}>
                  <td style={{ ...td, width: 130 }}>
                    <a href="#" onClick={(e) => { e.preventDefault();
                                                  onOpenDoc(mr.ref); }}
                       style={{ color: "var(--sp-navy)", fontWeight: 600 }}>
                      {mr.ref}
                    </a>
                  </td>
                  <td style={td}>{mr.doc_date}</td>
                  <td style={td}>{mr.payload?.planned_loading}</td>
                  <td style={{ ...td, textAlign: "right" }}>
                    <StatusChip status={mr.is_void ? "VOID" : mr.status} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {pmrs.length > 0 && (
        <section style={card}>
          <h2 style={{ marginTop: 0, color: "var(--sp-navy)", fontSize: 15 }}>
            <Icon name="globe" size={15} />Import requests (PMR)
          </h2>
          <table style={{ width: "100%", borderCollapse: "collapse" }}>
            <tbody>
              {pmrs.slice(0, 8).map((pmr) => (
                <tr key={pmr.ref}>
                  <td style={{ ...td, width: 130 }}>
                    <a href="#" onClick={(e) => { e.preventDefault();
                                                  onOpenDoc(pmr.ref); }}
                       style={{ color: "var(--sp-navy)", fontWeight: 600 }}>
                      {pmr.ref}
                    </a>
                  </td>
                  <td style={td}>{pmr.doc_date}</td>
                  <td style={td}>{pmr.payload?.discipline}</td>
                  <td style={{ ...td, textAlign: "right" }}>
                    <StatusChip status={pmr.is_void ? "VOID" : pmr.status} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {(pyrs.length > 0 ||
        ["SITE_ADMIN", "SITE_ENGINEER", "PM", "DIRECTOR", "ADMIN"].includes(me.role)) && (
        <PyrRegister pyrs={pyrs} onOpenDoc={onOpenDoc}
                     onOpenRegister={onPyrRegister} />
      )}

      <section style={card}>
        <div style={{ display: "flex", alignItems: "center", gap: 12,
                      flexWrap: "wrap", marginBottom: 10 }}>
          <h2 style={{ margin: 0, color: "var(--sp-navy)", fontSize: 17 }}>
            DPR &amp; TWS Register — last 14 days
            {project && (
              <span style={{ color: "#5a6b78", fontWeight: 400 }}>
                {" "}· {project.code}</span>
            )}
          </h2>
          {/* The report these dailies add up to — the one the sites were
              typing out by hand for the client. It belongs beside the
              documents it summarises, not up among today's obligations,
              which are about today (owner 2026-08-31). */}
          <span style={{ marginLeft: "auto", display: "flex", gap: 6,
                         alignItems: "center", fontSize: 12 }}>
            <span style={{ color: "var(--muted)" }}>Report</span>
            <input type="date" value={repFrom} aria-label="Report from"
                   onChange={(e) => setRepFrom(e.target.value)}
                   style={{ ...inputStyle, padding: "3px 6px", fontSize: 12,
                            width: 130 }} />
            <span style={{ color: "var(--muted)" }}>to</span>
            <input type="date" value={repTo} aria-label="Report to"
                   onChange={(e) => setRepTo(e.target.value)}
                   style={{ ...inputStyle, padding: "3px 6px", fontSize: 12,
                            width: 130 }} />
            <a href={`/api/v1/sites/${site.id}/weekly.pdf?`
                 + [repFrom && `from=${repFrom}`, repTo && `to=${repTo}`,
                    project && `project=${project.id}`]
                   .filter(Boolean).join("&")}
               target="_blank" rel="noreferrer"
               style={{ ...buttonStyle, padding: "4px 12px", fontSize: 12,
                        textDecoration: "none", whiteSpace: "nowrap" }}
               title="Site report with man hours and progress photos, rolled up from these daily reports">
              ⬇ Report
            </a>
          </span>
        </div>
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", borderCollapse: "collapse" }}>
            <thead>
              <tr>
                <th style={th}>Date</th><th style={th}>Day</th>
                <th style={th}>DPR Ref</th><th style={th}>Status</th>
                <th style={th}>TWS Ref</th>
              </tr>
            </thead>
            <tbody>
              {register?.rows.slice().reverse().map((row) => (
                <tr key={row.date}
                    style={row.gap ? { background: "#fdeceb" }
                          : row.due_today ? { background: "#fff8e6" } : {}}>
                  <td style={td}>{row.date}</td>
                  <td style={td}>{row.day}</td>
                  <td style={td}>
                    {row.dpr_ref ? (
                      <a href="#" onClick={(e) => { e.preventDefault();
                                                    onOpenDoc(row.dpr_ref); }}
                         style={{ color: "var(--sp-navy)", fontWeight: 600 }}>
                        {row.dpr_ref}
                      </a>
                    ) : row.gap ? (
                      <span style={{ color: "#c0392b", fontWeight: 600 }}>
                        — missing —
                      </span>
                    ) : row.due_today ? (
                      <span style={{ color: "#b35900" }}>due today</span>
                    ) : "—"}
                  </td>
                  <td style={td}><StatusChip status={row.dpr_status} /></td>
                  <td style={td}>{row.tws_ref || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

    </>
  );
}


// Payment Requests register + pending payments for the site (§5.9, §7.4).
// "Pending" = approved and on its way to payment (owner): a payment
// becomes pending once the site PM approves it — drafts and requests
// still awaiting PM review are not counted.
const PYR_PENDING = ["PM_APPROVED", "DIRECTOR_APPROVED", "AUTHORISED"];
const money = (v) => v == null ? "—"
  : Number(v).toLocaleString("en-US", { minimumFractionDigits: 2 });

// Dashboard card: PENDING payments only (owner). The full list lives on
// the Payment register page, reached by the link.
function PyrRegister({ pyrs, onOpenDoc, onOpenRegister }) {
  const pending = pyrs.filter((p) => PYR_PENDING.includes(p.status));
  const pendingTotal = pending.reduce(
    (a, p) => a + Number(p.payment_request?.amount_requested || 0), 0);
  return (
    <section style={card}>
      <div style={{ display: "flex", alignItems: "baseline", gap: 10,
                    flexWrap: "wrap" }}>
        <h2 style={{ margin: 0, color: "var(--navy)", fontSize: 15 }}>
          <Icon name="card" size={15} />Pending Payments
        </h2>
        {pending.length > 0 && (
          <span style={{ fontSize: 12.5, color: "var(--amber-fg)" }}>
            {pending.length} awaiting approval / payment · MVR
            {" "}{money(pendingTotal)}
          </span>
        )}
        <a href="#" onClick={(e) => { e.preventDefault(); onOpenRegister(); }}
           style={{ marginLeft: "auto", fontSize: 12.5,
                    color: "var(--navy)" }}>
          Payment register →</a>
      </div>
      {pending.length === 0 ? (
        <p style={{ fontSize: 13, color: "var(--muted)", margin: "8px 0 0" }}>
          No payments pending. {pyrs.length > 0
            ? "See the payment register for the full history."
            : "Raise one for boat hire, a subcontractor, permits or other "
              + "non-purchase spend."}
        </p>
      ) : (
        <div style={{ overflowX: "auto", marginTop: 8 }}>
          <table style={{ width: "100%", borderCollapse: "collapse" }}>
            <thead><tr>
              <th style={th}>Ref</th><th style={th}>Date</th>
              <th style={th}>Cost head</th><th style={th}>Payee</th>
              <th style={{ ...th, textAlign: "right" }}>Requested</th>
              <th style={th}>Status</th>
            </tr></thead>
            <tbody>
              {pending.slice(0, 12).map((p) => {
                const pr = p.payment_request || {};
                return (
                  <tr key={p.ref}>
                    <td style={{ ...td, width: 120 }}>
                      <a href="#" onClick={(e) => { e.preventDefault();
                                                    onOpenDoc(p.ref); }}
                         style={{ textDecoration: "none" }}>
                        <RefStamp small>{p.ref}</RefStamp></a>
                    </td>
                    <td style={td}>{p.doc_date}</td>
                    <td style={td}>{pr.cost_head}</td>
                    <td style={td}>{pr.payee}</td>
                    <td style={{ ...td, textAlign: "right",
                                 fontFamily: "var(--font-mono)" }}>
                      {money(pr.amount_requested)}</td>
                    <td style={td}>
                      <StatusChip status={p.status} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
