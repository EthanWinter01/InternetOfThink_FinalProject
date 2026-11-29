/* Librarian view: live sensor tiles straight off MQTT, history from the
 * telemetry table, and the current state of every copy and loan.
 *
 * Covers requirement 13 (real-time AND historical). Live values arrive by
 * push now rather than a 3-second poll; history is the downsampled copy
 * ingest_worker mirrors into Supabase, because a page with no backend
 * can't query InfluxDB directly.
 */
import { useEffect, useState } from "react";
import { useLiveTelemetry, TOPICS } from "./mqtt";
import { fetchBooks, fetchRecentLoans, fetchRecentScans, fetchTelemetry } from "./supabase";

const REFRESH_MS = 8000;

export default function Dashboard() {
  const { state, connected } = useLiveTelemetry();
  const [books, setBooks] = useState([]);
  const [loans, setLoans] = useState([]);
  const [scans, setScans] = useState([]);
  const [lux, setLux] = useState([]);
  const [vib, setVib] = useState([]);

  useEffect(() => {
    let alive = true;
    async function load() {
      const [b, l, s, hl, hv] = await Promise.all([
        fetchBooks(),
        fetchRecentLoans(),
        fetchRecentScans(),
        fetchTelemetry("lux"),
        fetchTelemetry("vibration"),
      ]);
      if (!alive) return;
      setBooks(b); setLoans(l); setScans(s); setLux(hl); setVib(hv);
    }
    load();
    const t = setInterval(load, REFRESH_MS);
    return () => { alive = false; clearInterval(t); };
  }, []);

  const light = state[TOPICS.light];
  const presence = state[TOPICS.presence];
  const thickness = state[TOPICS.thickness];
  const vibration = state[TOPICS.vibration];

  return (
    <main className="dash">
      <div className={`banner ${connected ? "ok" : "warn"}`}>
        MQTT {connected ? "connected — tiles are live" : "disconnected — live tiles are stale"}
      </div>

      <section className="tiles">
        <Tile label="Ambient light" value={num(light?.lux)} unit="lux" />
        <Tile label="Presence" value={presence ? (presence.present ? "detected" : "clear") : "—"} />
        <Tile label="Distance (raw)" value={num(thickness?.mm)} unit="mm" />
        <Tile label="Thickness" value={num(thickness?.thickness_mm)} unit="mm" />
        <Tile label="Vibration" value={num(vibration?.vibration)} />
      </section>

      <section className="charts">
        <Spark title="Ambient light — 24h" points={lux} />
        <Spark title="Vibration — 24h" points={vib} />
      </section>

      <section className="panel">
        <h2>Copies ({books.length})</h2>
        <Table
          head={["QR / bookid", "Title", "Status", "Thickness", "Registered"]}
          rows={books.map((b) => [
            <code key="i">{b.bookid}</code>,
            b.title || "—",
            <Status key="s" value={b.book_status} />,
            b.thickness_mm != null ? `${b.thickness_mm.toFixed(0)} mm` : "—",
            fmt(b.registered_at),
          ])}
        />
      </section>

      <section className="panel">
        <h2>Loans</h2>
        <Table
          head={["Copy", "Title", "Borrower", "Due", "Returned", "Fine", "Status"]}
          rows={loans.map((l) => [
            <code key="i">{l.bookid}</code>,
            l.book?.title || "—",
            l.borrower_name,
            fmt(l.due_at),
            l.returned_at ? fmt(l.returned_at) : "—",
            Number(l.fine_thb) > 0 ? `${l.fine_thb} THB` : "—",
            <Status key="s" value={l.borrow_status} />,
          ])}
        />
      </section>

      <section className="panel">
        <h2>Recent scans</h2>
        <p className="muted">
          A <code>title_mismatch</code> note means the cover didn&apos;t match the title on
          file for that QR — most likely the card is resting on the wrong book.
        </p>
        <Table
          head={["When", "Copy", "Raw QR", "Cover read", "Note"]}
          rows={scans.map((s) => [
            fmtTime(s.created_at),
            s.bookid ? <code key="i">{s.bookid}</code> : "—",
            s.raw_qr || "—",
            s.ocr_title || "—",
            s.note ? <Status key="n" value={s.note} /> : "—",
          ])}
        />
      </section>
    </main>
  );
}

function Tile({ label, value, unit }) {
  return (
    <div className="tile">
      <div className="tile-label">{label}</div>
      <div className="tile-value">
        {value}
        {unit && value !== "—" ? <span className="unit"> {unit}</span> : null}
      </div>
    </div>
  );
}

function Status({ value }) {
  const tone =
    value === "available" || value === "close" ? "ok"
    : value === "checkout" || value === "open" ? "warn"
    : "err";
  return <span className={`pill ${tone}`}>{value}</span>;
}

/** Inline SVG sparkline — avoids pulling a chart library in for two lines. */
function Spark({ title, points }) {
  const w = 480, h = 120, pad = 4;
  let path = "";
  if (points.length > 1) {
    const vals = points.map((p) => p.value);
    const min = Math.min(...vals), max = Math.max(...vals);
    const span = max - min || 1;
    path = points
      .map((p, i) => {
        const x = pad + (i / (points.length - 1)) * (w - 2 * pad);
        const y = h - pad - ((p.value - min) / span) * (h - 2 * pad);
        return `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
  }
  return (
    <div className="chart">
      <h3>{title}</h3>
      {points.length > 1 ? (
        <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" role="img" aria-label={title}>
          <path d={path} fill="none" stroke="currentColor" strokeWidth="1.5" />
        </svg>
      ) : (
        <p className="muted">
          No history yet — ingest_worker writes a point every 10s once the sensors are running.
        </p>
      )}
    </div>
  );
}

function Table({ head, rows }) {
  if (!rows.length) return <p className="muted">Nothing yet.</p>;
  return (
    <div className="tablewrap">
      <table>
        <thead><tr>{head.map((h) => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>
          {rows.map((cells, i) => (
            <tr key={i}>{cells.map((c, j) => <td key={j}>{c}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const num = (v) => (typeof v === "number" ? v.toFixed(2) : "—");
const fmt = (iso) => (iso ? new Date(iso).toLocaleDateString() : "—");
const fmtTime = (iso) => (iso ? new Date(iso).toLocaleTimeString() : "—");
