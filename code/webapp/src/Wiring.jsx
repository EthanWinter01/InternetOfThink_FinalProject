/* The whole rig on one page: every wire to the ESP32 and the Pi, then how
 * the boards, website and databases talk over the network.
 *
 * Source of truth is the code, not this page — esp32/book_checkin_node/
 * main.cpp (PIN_*), raspberry/config.py (HCSR04_*), sensors/*.py. If a pin
 * changes there, change ESP and PI below too.
 */
import { useTranslation } from "react-i18next";
import { Reveal } from "./components/bits";

// k = wire kind -> colour. rail = goes to the external 5 V rail, not the board.
// res = inline resistor/divider label drawn mid-wire.
const ESP = [
  { id: "ldr", name: "LDR", sub: "wiring.c.ldr", wires: [
    { c: "3V3", b: "3V3", k: "p33" },
    { c: "OUT", b: "GPIO4", k: "sig" },
    { c: "GND", b: "GND", k: "gnd" },
  ] },
  { id: "pir", name: "PIR", sub: "wiring.c.pir", wires: [
    { c: "VCC", b: "5V", k: "p5" },
    { c: "OUT", b: "GPIO6", k: "sig" },
    { c: "GND", b: "GND", k: "gnd" },
  ] },
  { id: "hw480", name: "HW-480", sub: "wiring.c.hw480", wires: [
    { c: "R", b: "GPIO15", k: "sig", res: "220 Ω" },
    { c: "G", b: "GPIO16", k: "sig", res: "220 Ω" },
    { c: "−", b: "GND", k: "gnd" },
  ] },
  { id: "servo", name: "MG90S", sub: "wiring.c.servo", tag: "wiring.tagMoves", wires: [
    { c: "SIG", b: "GPIO7", k: "sig" },
    { c: "+", rail: true, k: "p5" },
    { c: "−", b: "GND", k: "gnd" },
  ] },
  { id: "ring", name: "WCMCU-2812B-32", sub: "wiring.c.ring", plane: true, wires: [
    { c: "DIN", b: "GPIO17", k: "sig", res: "330 Ω" },
    { c: "5V", rail: true, k: "p5" },
    { c: "GND", b: "GND", k: "gnd" },
  ] },
  { id: "psu", name: "5 V PSU", sub: "wiring.c.psu", wires: [
    { c: "+5V", rail: true, k: "p5" },
    { c: "GND", b: "GND", k: "gnd" },
  ] },
];

const PI = [
  { id: "cam", name: "Camera Module 3", sub: "wiring.c.cam", plane: true, wires: [
    { c: "ribbon", b: "CSI port", k: "csi" },
  ] },
  { id: "mpu", name: "MPU6050", sub: "wiring.c.mpu", plane: true, wires: [
    { c: "VCC", b: "pin 17 · 3V3", k: "p33" },
    { c: "SDA", b: "pin 3 · SDA", k: "i2c" },
    { c: "SCL", b: "pin 5 · SCL", k: "i2c" },
    { c: "GND", b: "pin 6 · GND", k: "gnd" },
  ] },
  { id: "sonar", name: "HC-SR04", sub: "wiring.c.sonar", wires: [
    { c: "VCC", b: "pin 2 · 5V", k: "p5" },
    { c: "TRIG", b: "pin 16 · GPIO23", k: "sig" },
    { c: "ECHO", b: "pin 18 · GPIO24", k: "sig", res: "1k/2k ÷" },
    { c: "GND", b: "pin 20 · GND", k: "gnd" },
  ] },
];

const KINDS = ["sig", "p5", "p33", "gnd", "i2c", "csi"];
const ROW = 26;
const GAP = 24;

/** Stack components top-down; each wire gets a fixed row y. */
function layout(comps, top) {
  let y = top;
  return comps.map((comp) => {
    const n = comp.wires.length;
    const h = Math.max(n * ROW, 52);
    const rows = comp.wires.map((w, i) => ({ ...w, y: y + h / 2 + (i - (n - 1) / 2) * ROW }));
    const out = { ...comp, y0: y, h, rows };
    y += h + GAP;
    return out;
  });
}

function Resistor({ x, y, label }) {
  const d = `M${x - 14} ${y} l3 -5 l4 10 l4 -10 l4 10 l4 -10 l3 5`;
  return (
    <g className="wr-res">
      <rect x={x - 15} y={y - 7} width={30} height={14} className="wr-res-bg" />
      <path d={d} />
      <text x={x} y={y - 10} textAnchor="middle">{label}</text>
    </g>
  );
}

function CompBox({ comp, x, w, side, t }) {
  const nameX = side === "left" ? x + 10 : x + w - 10;
  const anchor = side === "left" ? "start" : "end";
  const pinX = side === "left" ? x + w - 8 : x + 8;
  const pinAnchor = side === "left" ? "end" : "start";
  const mid = comp.y0 + comp.h / 2;
  return (
    <g>
      <rect x={x} y={comp.y0} width={w} height={comp.h} rx={10}
            className={`wr-comp ${comp.plane ? "wr-plane" : ""}`} />
      <text x={nameX} y={mid - 3} textAnchor={anchor} className="wr-name">{comp.name}</text>
      <text x={nameX} y={mid + 13} textAnchor={anchor} className="wr-sub">{t(comp.sub)}</text>
      {(comp.plane || comp.tag) && (
        <text x={nameX} y={comp.y0 - 4} textAnchor={anchor} className="wr-tag">
          {comp.plane ? t("wiring.tagPlane") : t(comp.tag)}
        </text>
      )}
      {comp.rows.map((r) => (
        <text key={r.c} x={pinX} y={r.y + 4} textAnchor={pinAnchor} className="wr-pin">{r.c}</text>
      ))}
    </g>
  );
}

function HardwareDiagram() {
  const { t } = useTranslation();
  const esp = layout(ESP, 70);
  const pi = layout(PI, 70);

  // Columns.
  const cA = { x: 16, w: 206 };       // ESP32 parts
  const railX = 250;
  const bE = { x: 300, w: 170 };      // ESP32 board
  const bP = { x: 730, w: 170 };      // Pi board
  const cE = { x: 980, w: 200 };      // Pi parts

  const espRows = esp.flatMap((c) => c.rows);
  const railRows = espRows.filter((r) => r.rail);
  const railTop = Math.min(...railRows.map((r) => r.y));
  const railBot = Math.max(...railRows.map((r) => r.y));
  const espBottom = esp[esp.length - 1].y0 + esp[esp.length - 1].h + 14;
  const piBottom = pi[pi.length - 1].y0 + pi[pi.length - 1].h + 14;
  const H = Math.max(espBottom, 620) + 30;

  return (
    <svg className="wiring-svg" viewBox={`0 0 1200 ${H}`} role="img" aria-label={t("wiring.hwTitle")}>
      <defs>
        <marker id="wr-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M0 0L10 5L0 10z" className="wr-arrowhead" />
        </marker>
      </defs>

      {/* Boards */}
      <rect x={bE.x} y={30} width={bE.w} height={espBottom - 30} rx={14} className="wr-board" />
      <text x={bE.x + bE.w / 2} y={54} textAnchor="middle" className="wr-board-title">ESP32-S3</text>
      <rect x={bP.x} y={30} width={bP.w} height={piBottom - 30} rx={14} className="wr-board" />
      <text x={bP.x + bP.w / 2} y={54} textAnchor="middle" className="wr-board-title">Raspberry Pi 5</text>

      {/* ESP32 wires */}
      {espRows.map((r, i) => {
        const x2 = r.rail ? railX : bE.x;
        return (
          <g key={`e${i}`}>
            <line x1={cA.x + cA.w} y1={r.y} x2={x2} y2={r.y} className={`wr-wire wr-${r.k}`} />
            {r.rail && <circle cx={railX} cy={r.y} r={4} className="wr-dot wr-p5" />}
            {!r.rail && <text x={bE.x + 8} y={r.y + 4} className="wr-bpin">{r.b}</text>}
            {r.res && <Resistor x={r.k === "sig" && r.c === "DIN" ? 278 : 252} y={r.y} label={r.res} />}
          </g>
        );
      })}
      {/* External 5 V rail */}
      <line x1={railX} y1={railTop} x2={railX} y2={railBot} className="wr-wire wr-p5 wr-rail" />
      <text x={railX} y={espBottom + 18} className="wr-note" textAnchor="middle">↑ {t("wiring.rail")}</text>

      {/* Pi wires */}
      {pi.flatMap((c) => c.rows).map((r, i) => (
        <g key={`p${i}`}>
          <line x1={bP.x + bP.w} y1={r.y} x2={cE.x} y2={r.y} className={`wr-wire wr-${r.k}`} />
          <text x={bP.x + bP.w - 8} y={r.y + 4} textAnchor="end" className="wr-bpin">{r.b}</text>
          {r.res && <Resistor x={940} y={r.y} label={r.res} />}
        </g>
      ))}

      {/* Components (drawn over wire ends) */}
      {esp.map((c) => <CompBox key={c.id} comp={c} x={cA.x} w={cA.w} side="left" t={t} />)}
      {pi.map((c) => <CompBox key={c.id} comp={c} x={cE.x} w={cE.w} side="right" t={t} />)}

      {/* Network link between the boards */}
      <line x1={bE.x + bE.w + 6} y1={110} x2={bP.x - 6} y2={110}
            className="wr-net" markerStart="url(#wr-arrow)" markerEnd="url(#wr-arrow)" />
      <text x={600} y={98} textAnchor="middle" className="wr-net-label">Wi-Fi · MQTT :1883</text>
      <text x={600} y={130} textAnchor="middle" className="wr-note">{t("wiring.netSub")}</text>

      {/* What runs on the Pi */}
      <g>
        <rect x={bP.x} y={piBottom + 30} width={cE.x + cE.w - bP.x} height={150} rx={12} className="wr-info" />
        <text x={bP.x + 16} y={piBottom + 56} className="wr-name">{t("wiring.onPi")}</text>
        {[
          "Mosquitto  —  :1883 TCP (ESP32, Pi)  ·  :9001 WebSocket (browser)",
          "gateway_app.py  —  camera stream + /api/trigger on :8000",
          "gateway_app.py  —  tilt sweep, QR decode, writes scan_event",
          "ingest_worker.py  —  MQTT → InfluxDB (+ Supabase charts)",
        ].map((line, i) => (
          <text key={i} x={bP.x + 16} y={piBottom + 84 + i * 22} className="wr-mono">{line}</text>
        ))}
      </g>
    </svg>
  );
}

function NetworkDiagram() {
  const { t } = useTranslation();
  const node = (x, y, title, sub, cls = "") => (
    <g>
      <rect x={x} y={y} width={190} height={66} rx={12} className={`wr-board ${cls}`} />
      <text x={x + 95} y={y + 28} textAnchor="middle" className="wr-board-title">{title}</text>
      <text x={x + 95} y={y + 48} textAnchor="middle" className="wr-sub">{sub}</text>
    </g>
  );
  const edge = (x1, y1, x2, y2, both = true) => (
    <line x1={x1} y1={y1} x2={x2} y2={y2} className="wr-net"
          markerEnd="url(#wr-arrow2)" markerStart={both ? "url(#wr-arrow2)" : undefined} />
  );
  return (
    <svg className="wiring-svg net" viewBox="0 0 1000 400" role="img" aria-label={t("wiring.netTitle")}>
      <defs>
        <marker id="wr-arrow2" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M0 0L10 5L0 10z" className="wr-arrowhead" />
        </marker>
      </defs>
      {node(30, 167, "ESP32-S3", t("wiring.n.esp"))}
      {node(405, 167, "Raspberry Pi 5", t("wiring.n.pi"), "wr-hub")}
      {node(780, 167, t("wiring.n.webTitle"), t("wiring.n.web"))}
      {node(405, 16, "Supabase", t("wiring.n.supa"))}
      {node(405, 318, "InfluxDB", t("wiring.n.influx"))}

      {edge(222, 200, 403, 200)}
      <text x={312} y={190} textAnchor="middle" className="wr-net-label">MQTT :1883</text>
      <text x={312} y={222} textAnchor="middle" className="wr-note">{t("wiring.e.espPi")}</text>

      {edge(597, 200, 778, 200)}
      <text x={688} y={190} textAnchor="middle" className="wr-net-label">WS :9001 · HTTP :8000</text>
      <text x={688} y={222} textAnchor="middle" className="wr-note">{t("wiring.e.piWeb")}</text>

      {edge(500, 165, 500, 84, false)}
      <text x={510} y={130} className="wr-note">{t("wiring.e.piSupa")}</text>

      {edge(875, 165, 597, 66)}
      <text x={748} y={100} className="wr-note">{t("wiring.e.webSupa")}</text>

      {edge(500, 235, 500, 316, false)}
      <text x={510} y={282} className="wr-note">{t("wiring.e.piInflux")}</text>
    </svg>
  );
}

function PinTable({ title, comps }) {
  const { t } = useTranslation();
  return (
    <div>
      <h3 className="wiring-table-title">{title}</h3>
      <div className="tablewrap">
        <table>
          <thead>
            <tr><th>{t("wiring.col.part")}</th><th>{t("wiring.col.partPin")}</th><th>{t("wiring.col.goesTo")}</th></tr>
          </thead>
          <tbody>
            {comps.flatMap((c) => c.wires.map((w, i) => (
              <tr key={`${c.id}${i}`}>
                <td>{i === 0 ? <strong>{c.name}</strong> : ""}</td>
                <td><code dir="ltr">{w.c}</code></td>
                <td>
                  <span className={`wr-swatch wr-${w.k}`} />
                  <code dir="ltr">{w.rail ? t("wiring.railShort") : w.b}</code>
                  {w.res && <span className="muted small"> · {w.res}</span>}
                </td>
              </tr>
            )))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export default function Wiring() {
  const { t } = useTranslation();
  return (
    <main className="page wiring">
      <Reveal className="page-head">
        <div>
          <span className="eyebrow">{t("wiring.eyebrow")}</span>
          <h1 className="display">{t("wiring.title")}</h1>
          <p className="lead">{t("wiring.lead")}</p>
        </div>
      </Reveal>

      <Reveal className="section">
        <h2 className="spine">{t("wiring.hwTitle")}</h2>
        <div className="wiring-scroll" dir="ltr"><HardwareDiagram /></div>
        <ul className="wiring-legend">
          {KINDS.map((k) => (
            <li key={k}><span className={`wr-swatch wr-${k}`} /> {t(`wiring.k.${k}`)}</li>
          ))}
          <li><span className="wr-swatch wr-plane-swatch" /> {t("wiring.tagPlane")}</li>
        </ul>
      </Reveal>

      <Reveal className="section">
        <h2 className="spine">{t("wiring.netTitle")}</h2>
        <div className="wiring-scroll" dir="ltr"><NetworkDiagram /></div>
      </Reveal>

      <Reveal className="section">
        <h2 className="spine">{t("wiring.tablesTitle")}</h2>
        <div className="two-col">
          <PinTable title="ESP32-S3" comps={ESP} />
          <PinTable title="Raspberry Pi 5" comps={PI} />
        </div>
      </Reveal>

      <Reveal className="section">
        <h2 className="spine spine-err">{t("wiring.notesTitle")}</h2>
        <ul className="wiring-notes">
          {["echo", "power", "hw480", "ring", "slack", "verify"].map((k) => (
            <li key={k}>{t(`wiring.notes.${k}`)}</li>
          ))}
        </ul>
      </Reveal>
    </main>
  );
}
