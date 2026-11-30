/* Librarian view: live sensor tiles straight off MQTT, history from the
 * telemetry table, and the current state of every copy and loan.
 *
 * Covers requirement 13 (real-time AND historical). Live values arrive by
 * push; history is the downsampled copy ingest_worker mirrors into
 * Supabase, because a page with no backend can't query InfluxDB directly.
 * Overdue days and fines come from the v_open_loan view — never computed here.
 */
import { useEffect, useMemo, useState } from "react";
import { motion, useReducedMotion } from "framer-motion";
import { useTranslation } from "react-i18next";
import { useLiveTelemetry, TOPICS } from "./mqtt";
import { supabase, fetchBooks, fetchRecentLoans, fetchRecentScans, fetchTelemetry } from "./supabase";
import LineChart from "./components/LineChart";
import ModeToggle from "./components/ModeToggle";
import { BookTitle, Icon, IdBadge, Reveal, StatusPill } from "./components/bits";
import { fmtDate, fmtMoney, fmtNum, fmtTime } from "./lib/format";

const REFRESH_MS = 8000;
const RANGES = [1, 6, 24];

export default function Dashboard() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const { state, connected } = useLiveTelemetry();
  const [books, setBooks] = useState([]);
  const [loans, setLoans] = useState([]);
  const [open, setOpen] = useState([]);
  const [scans, setScans] = useState([]);
  const [lux, setLux] = useState([]);
  const [vib, setVib] = useState([]);
  const [hours, setHours] = useState(24);

  useEffect(() => {
    let alive = true;
    async function load() {
      const [b, l, s, hl, hv, ol] = await Promise.all([
        fetchBooks(),
        fetchRecentLoans(),
        fetchRecentScans(),
        fetchTelemetry("lux"),
        fetchTelemetry("vibration"),
        supabase.from("v_open_loan").select("*").order("due_at", { ascending: true }),
      ]);
      if (!alive) return;
      setBooks(b); setLoans(l); setScans(s); setLux(hl); setVib(hv); setOpen(ol?.data ?? []);
    }
    load();
    const timer = setInterval(load, REFRESH_MS);
    return () => { alive = false; clearInterval(timer); };
  }, []);

  const since = Date.now() - hours * 3600_000;
  const inRange = (pts) => pts.filter((p) => new Date(p.at).getTime() >= since);
  const overdue = open.filter((l) => l.days_overdue > 0);
  const onLoan = books.filter((b) => b.book_status === "checkout").length;

  const light = state[TOPICS.light];
  const presence = state[TOPICS.presence];
  const thickness = state[TOPICS.thickness];
  const vibration = state[TOPICS.vibration];

  return (
    <main className="page dash">
      <Reveal className="page-head">
        <div>
          <span className="eyebrow">{t("dash.eyebrow")}</span>
          <h1 className="display">{t("dash.title")}</h1>
        </div>
        <span className={`chip ${connected ? "chip-live" : "chip-muted"}`}>
          <span className="chip-dot" /> {connected ? t("dash.mqttOn") : t("dash.mqttOff")}
        </span>
      </Reveal>

      <Reveal className="stats" delay={0.05}>
        <Stat label={t("dash.statCopies")} value={books.length} icon="book" />
        <Stat label={t("dash.statOnLoan")} value={onLoan} icon="clock" />
        <Stat label={t("dash.statOverdue")} value={overdue.length} icon="alert" tone={overdue.length ? "err" : ""} />
        <Stat label={t("dash.statScans")} value={scans.length} icon="scan" />
      </Reveal>

      <Reveal className="tiles" delay={0.1}>
        <Tile icon="light" label={t("dash.light")} value={fmtNum(light?.lux, lang, 0)} unit={t("common.lux")} ts={light?.ts} />
        <Tile icon="person" label={t("dash.presence")} ts={presence?.ts}
              value={presence ? (presence.present ? t("dash.detected") : t("dash.clear")) : "—"}
              tone={presence?.present ? "live" : ""} />
        <Tile icon="ruler" label={t("dash.distance")} value={fmtNum(thickness?.mm, lang, 0)} unit={t("common.mm")} ts={thickness?.ts} />
        <Tile icon="book" label={t("dash.thickness")} value={fmtNum(thickness?.thickness_mm, lang, 0)} unit={t("common.mm")} ts={thickness?.ts} />
        <Tile icon="wave" label={t("dash.vibration")} value={fmtNum(vibration?.vibration, lang, 3)} ts={vibration?.ts} />
        <AxesTile v={vibration} lang={lang} label={t("dash.accel")} />
      </Reveal>

      <Reveal className="section" delay={0.05}>
        <div className="section-head">
          <h2 className="spine">{t("dash.chartLight")} · {t("dash.chartVib")}</h2>
          <div className="seg" role="group" aria-label={t("dash.range")}>
            {RANGES.map((h) => (
              <button key={h} className={hours === h ? "on" : ""} aria-pressed={hours === h} onClick={() => setHours(h)}>
                {hours === h && <motion.span layoutId="range-pill" className="seg-pill" />}
                <span className="seg-label">{h}h</span>
              </button>
            ))}
          </div>
        </div>
        <div className="charts">
          <LineChart title={t("dash.chartLight")} unit={t("common.lux")} points={inRange(lux)} digits={0} />
          <LineChart title={t("dash.chartVib")} unit="g" points={inRange(vib)} digits={3} />
        </div>
      </Reveal>

      <div className="two-col wide-first">
        <Reveal className="section">
          <h2 className="spine">{t("dash.openLoans")}</h2>
          <Table
            empty={t("dash.nothing")}
            head={[t("dash.col.copy"), t("dash.col.title"), t("dash.col.borrower"), t("dash.col.due"), t("dash.col.status")]}
            rows={open.map((l) => ({
              key: l.borrow_id,
              tone: l.days_overdue > 0 ? "row-err" : "",
              cells: [
                <IdBadge key="i" id={l.bookid} size="sm" />,
                <BookTitle key="t" title={l.title} />,
                <span key="b" dir="auto">{l.borrower_name}</span>,
                fmtDate(l.due_at, lang),
                <StatusPill key="s" value={l.days_overdue > 0 ? "overdue" : "open"} />,
              ],
            }))}
          />
        </Reveal>

        <Reveal className="section" delay={0.05}>
          <h2 className="spine spine-err">{t("dash.overdue")}</h2>
          <Table
            empty={t("dash.nothing")}
            head={[t("dash.col.copy"), t("dash.col.borrower"), t("dash.col.daysLate"), t("dash.col.fine")]}
            rows={overdue.map((l) => ({
              key: l.borrow_id,
              cells: [
                <IdBadge key="i" id={l.bookid} size="sm" />,
                <span key="b" dir="auto">{l.borrower_name}</span>,
                <span key="d" className="num">{l.days_overdue}</span>,
                <strong key="f" className="num">{fmtMoney(l.fine_due_thb, lang)} {t("common.thb")}</strong>,
              ],
            }))}
          />
        </Reveal>
      </div>

      <Reveal className="section">
        <h2 className="spine">{t("mode.heading")}</h2>
        <p className="muted small">{t("mode.intro")}</p>
        <ModeToggle />
      </Reveal>

      <Reveal className="section">
        <h2 className="spine">{t("dash.scans")}</h2>
        <p className="muted small">{t("dash.mismatchHint")}</p>
        <Table
          empty={t("dash.nothing")}
          head={[t("dash.col.when"), t("dash.col.copy"), t("dash.col.rawQr"), t("dash.col.coverRead"), t("dash.col.note")]}
          rows={scans.map((s) => ({
            key: s.id,
            tone: s.note === "title_mismatch" ? "row-err" : "",
            cells: [
              fmtTime(s.created_at, lang),
              s.bookid ? <IdBadge key="i" id={s.bookid} size="sm" /> : "—",
              s.raw_qr ? <code key="r" dir="ltr">{s.raw_qr}</code> : "—",
              s.ocr_title ? <BookTitle key="o" title={s.ocr_title} /> : "—",
              s.note ? <StatusPill key="n" value={s.note} /> : "—",
            ],
          }))}
        />
      </Reveal>

      <Reveal className="section">
        <h2 className="spine">{t("dash.copies")}</h2>
        <Table
          empty={t("dash.nothing")}
          head={[t("dash.col.copy"), t("dash.col.title"), t("dash.col.status"), t("dash.col.thickness"), t("dash.col.registered")]}
          rows={books.map((b) => ({
            key: b.bookid,
            cells: [
              <IdBadge key="i" id={b.bookid} size="sm" />,
              <BookTitle key="t" title={b.title} />,
              <StatusPill key="s" value={b.book_status} />,
              b.thickness_mm != null ? `${fmtNum(b.thickness_mm, lang, 0)} ${t("common.mm")}` : "—",
              fmtDate(b.registered_at, lang),
            ],
          }))}
        />
      </Reveal>

      <Reveal className="section">
        <h2 className="spine">{t("dash.loanHistory")}</h2>
        <Table
          empty={t("dash.nothing")}
          head={[t("dash.col.copy"), t("dash.col.title"), t("dash.col.borrower"), t("dash.col.due"), t("dash.col.returned"), t("dash.col.fine"), t("dash.col.status")]}
          rows={loans.map((l) => ({
            key: l.borrow_id,
            cells: [
              <IdBadge key="i" id={l.bookid} size="sm" />,
              <BookTitle key="t" title={l.book?.title} />,
              <span key="b" dir="auto">{l.borrower_name}</span>,
              fmtDate(l.due_at, lang),
              l.returned_at ? fmtDate(l.returned_at, lang) : "—",
              Number(l.fine_thb) > 0 ? `${fmtMoney(l.fine_thb, lang)} ${t("common.thb")}` : "—",
              <StatusPill key="s" value={l.borrow_status} />,
            ],
          }))}
        />
      </Reveal>
    </main>
  );
}

function Stat({ label, value, icon, tone = "" }) {
  return (
    <motion.div className={`stat ${tone}`} whileHover={{ y: -3 }}>
      <Icon name={icon} />
      <span className="stat-value">{value}</span>
      <span className="stat-label">{label}</span>
    </motion.div>
  );
}

/** A live tile. `ts` changes on every MQTT message, which replays the pulse. */
function Tile({ icon, label, value, unit, ts, tone = "" }) {
  const reduce = useReducedMotion();
  return (
    <motion.div className={`tile ${tone}`} whileHover={{ y: -4 }} transition={{ type: "spring", stiffness: 300, damping: 20 }}>
      <div className="tile-head">
        <Icon name={icon} size={16} />
        <span className="tile-label">{label}</span>
        {ts && !reduce && <span key={ts} className="tile-pulse" aria-hidden="true" />}
      </div>
      <div className="tile-value">
        {value}
        {unit && value !== "—" ? <span className="unit"> {unit}</span> : null}
      </div>
    </motion.div>
  );
}

/** ax/ay/az as three small bars around zero, so the axes read at a glance. */
function AxesTile({ v, lang, label }) {
  const axes = useMemo(() => [["x", v?.ax], ["y", v?.ay], ["z", v?.az]], [v]);
  return (
    <motion.div className="tile tile-axes" whileHover={{ y: -4 }}>
      <div className="tile-head"><Icon name="axes" size={16} /><span className="tile-label">{label}</span></div>
      <div className="axes" dir="ltr">
        {axes.map(([k, val]) => {
          const pct = typeof val === "number" ? Math.min(50, Math.abs(val) * 50) : 0;
          return (
            <div key={k} className="axis-row">
              <span className="axis-k">{k}</span>
              <span className="axis-track">
                <motion.span className={`axis-bar ${val < 0 ? "neg" : ""}`} animate={{ width: `${pct}%` }} transition={{ duration: 0.4 }} />
              </span>
              <span className="axis-v num">{fmtNum(val, lang, 2)}</span>
            </div>
          );
        })}
      </div>
    </motion.div>
  );
}

function Table({ head, rows, empty }) {
  if (!rows.length) {
    return (
      <div className="empty">
        <svg viewBox="0 0 120 40" aria-hidden="true" className="empty-shelf">
          <rect x="18" y="8" width="9" height="24" rx="2" /><rect x="29" y="4" width="9" height="28" rx="2" />
          <rect x="40" y="12" width="9" height="20" rx="2" transform="rotate(-10 44 32)" />
          <path d="M8 33h104" />
        </svg>
        <p className="muted">{empty}</p>
      </div>
    );
  }
  return (
    <div className="tablewrap">
      <table>
        <thead><tr>{head.map((h) => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.key} className={r.tone}>{r.cells.map((c, j) => <td key={j}>{c}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
