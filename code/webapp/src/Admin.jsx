/* Staff / bench tool: drive the rotating camera plane by hand.
 *
 *   Camera tilt  MG90S on the ESP32 (GPIO7), -30..+30 deg along the runway
 *   Light ring   WCMCU-2812B-32 (WS2812B) on the same plane
 *
 * Every control publishes on bookcheckin/actuator/cmd, the same channel the
 * Pi's auto-sweep uses. What the ESP32 says it did comes back on
 * node/actuator_state, and the MPU6050 on the plane reports the tilt it
 * actually measured (gateway/vibration -> tilt_deg) — the two are shown side
 * by side so a slipping horn or a stalled servo is visible at a glance.
 *
 * No login, same as the Check tab. Don't expose this page publicly.
 */
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  PIR_WINDOW_DEFAULT_MIN, PIR_WINDOW_MAX_MIN, PIR_WINDOW_MIN_MIN, TILT_MAX, TILT_MIN, TOPICS,
  publishActuator, publishLock, publishSettings, useLiveTelemetry, useSettings, useSystemLock,
} from "./mqtt";
import { Icon, Reveal } from "./components/bits";
import ModeToggle from "./components/ModeToggle";
import ComponentTests from "./ComponentTests";
import { CameraFeed } from "./Kiosk";

// Commanded vs MPU-measured tilt further apart than this gets flagged.
// Keep in step with TILT_TOLERANCE_DEG in raspberry/config.py.
const TILT_TOLERANCE_DEG = 3;
const PRESETS = [-30, -20, -10, 0, 10, 20, 30];
// The ESP32 clamps ring brightness to this (it protects the 5 V rail), so a slider that went
// higher would just be dead travel. Measured with the LDR: every step down is genuinely dimmer.
const LIGHT_MAX = 120;

const STREAM_URL = import.meta.env.VITE_GATEWAY_STREAM_URL || "http://127.0.0.1:8000/stream";
const GATEWAY_URL = import.meta.env.VITE_GATEWAY_URL || new URL(STREAM_URL, window.location.href).origin;

export default function Admin() {
  const { t } = useTranslation();
  const { state, connected } = useLiveTelemetry();
  const lock = useSystemLock();
  const node = state[TOPICS.actuatorState];
  const measured = state[TOPICS.vibration]?.tilt_deg;

  const [tilt, setTilt] = useState(0);
  const [lightOn, setLightOn] = useState(false);
  const [brightness, setBrightness] = useState(120);
  const [trigger, setTrigger] = useState(null);
  const [synced, setSynced] = useState(false);

  // Seed the controls from the board's own report the first time it arrives,
  // so opening the page doesn't show 0 deg while the plane sits at 20.
  useEffect(() => {
    if (!node || synced) return;
    if (typeof node.tilt === "number") setTilt(node.tilt);
    if (typeof node.light_on === "boolean") setLightOn(node.light_on);
    if (typeof node.brightness === "number") setBrightness(node.brightness);
    setSynced(true);
  }, [node, synced]);

  const sendTilt = (deg) => { setTilt(deg); publishActuator({ tilt: deg }); };
  const sendLight = (on, b = brightness) => { setLightOn(on); publishActuator({ light: { on, brightness: b } }); };

  async function runSweep() {
    setTrigger({ tone: "muted", msg: t("admin.scanSending") });
    try {
      const res = await fetch(`${GATEWAY_URL}/api/trigger`, { method: "POST" });
      setTrigger(res.ok
        ? { tone: "ok", msg: t("admin.scanStarted") }
        : res.status === 423
          ? { tone: "warn", msg: t("admin.lockedScan") }
          : { tone: "warn", msg: t("admin.scanBusy") });
    } catch {
      setTrigger({ tone: "err", msg: t("admin.scanUnreachable") });
    }
  }

  const reported = typeof node?.tilt === "number" ? node.tilt : null;
  const gap = typeof measured === "number" && reported != null ? measured - reported : null;
  const off = gap != null && Math.abs(gap) > TILT_TOLERANCE_DEG;

  return (
    <main className="page admin">
      <Reveal className="page-head">
        <div>
          <span className="eyebrow">{t("admin.eyebrow")}</span>
          <h1 className="display">{t("admin.title")}</h1>
          <p className="lead">{t("admin.lead")}</p>
        </div>
        <span className={`chip ${connected ? "chip-live" : "chip-muted"}`}>
          <span className="chip-dot" /> {connected ? t("admin.mqttOn") : t("admin.mqttOff")}
        </span>
      </Reveal>

      {/* ---------- system lock: test mode ---------- */}
      <Reveal className={`panel lockpanel ${lock.locked ? "is-locked" : ""}`}>
        <h2 className="panel-title"><Icon name="lock" /> {t("admin.lock.title")}</h2>
        <p className="muted small">{t("admin.lock.hint")}</p>
        <div className="lock-row">
          <span className={`pill ${lock.locked ? "pill-warn" : "pill-ok"}`}>
            {lock.locked ? t("admin.lock.on", { m: Math.max(1, Math.ceil(lock.secondsLeft / 60)) }) : t("admin.lock.off")}
          </span>
          {lock.locked ? (
            <>
              <button className="btn btn-sm" disabled={!connected} onClick={() => publishLock(true, 30)}>{t("admin.lock.extend")}</button>
              <button className="btn btn-sm btn-primary" disabled={!connected} onClick={() => publishLock(false)}>{t("admin.lock.unlock")}</button>
            </>
          ) : (
            <button className="btn btn-sm btn-primary" disabled={!connected} onClick={() => publishLock(true, 30)}>{t("admin.lock.lock")}</button>
          )}
        </div>
        <ul className="lock-effects muted small">
          <li>{t("admin.lock.e1")}</li>
          <li>{t("admin.lock.e2")}</li>
          <li>{t("admin.lock.e3")}</li>
        </ul>
      </Reveal>

      <div className="admin-grid">
        {/* ---------- camera tilt ---------- */}
        <Reveal className="panel">
          <h2 className="panel-title"><Icon name="tilt" /> {t("admin.tiltTitle")}</h2>
          <p className="muted small">{t("admin.tiltHint")}</p>

          <div className="tilt-row">
            <TiltDial cmd={tilt} measured={measured} />
            <dl className="tilt-read">
              <dt>{t("admin.commanded")}</dt><dd className="num">{tilt}°</dd>
              <dt>{t("admin.reported")}</dt><dd className="num">{reported != null ? `${reported}°` : "—"}</dd>
              <dt>{t("admin.measured")}</dt>
              <dd className={`num ${off ? "bad" : ""}`}>
                {typeof measured === "number" ? `${measured.toFixed(1)}°` : "—"}
                {gap != null && <small> ({gap >= 0 ? "+" : ""}{gap.toFixed(1)}°)</small>}
              </dd>
            </dl>
          </div>
          {off && <div className="banner banner-warn"><Icon name="alert" /> {t("admin.tiltOff", { tol: TILT_TOLERANCE_DEG })}</div>}

          <label className="range">
            <span className="sr-only">{t("admin.tiltTitle")}</span>
            <input
              type="range" min={TILT_MIN} max={TILT_MAX} step={1} value={tilt} disabled={!connected}
              onChange={(e) => setTilt(Number(e.target.value))}
              onPointerUp={(e) => sendTilt(Number(e.currentTarget.value))}
              onKeyUp={(e) => sendTilt(Number(e.currentTarget.value))}
            />
            <span className="range-ends"><span>{TILT_MIN}°</span><span>{TILT_MAX}°</span></span>
          </label>
          <div className="chips" role="group" aria-label={t("admin.presets")}>
            {PRESETS.map((d) => (
              <button key={d} className={`chip-btn ${tilt === d ? "on" : ""}`} aria-pressed={tilt === d}
                      disabled={!connected} onClick={() => sendTilt(d)}>{d}°</button>
            ))}
          </div>
        </Reveal>

        {/* ---------- light ring ---------- */}
        <Reveal className="panel" delay={0.05}>
          <h2 className="panel-title"><Icon name="light" /> {t("admin.lightTitle")}</h2>
          <p className="muted small">{t("admin.lightHint")}</p>
          <button className={`switch ${lightOn ? "on" : ""}`} role="switch" aria-checked={lightOn}
                  disabled={!connected} onClick={() => sendLight(!lightOn)}>
            <span className="switch-knob" />
            <span>{lightOn ? t("admin.on") : t("admin.off")}</span>
          </button>
          <label className="range">
            <span className="range-label">{t("admin.brightness")} <strong className="num">{brightness}</strong></span>
            <input
              type="range" min={0} max={LIGHT_MAX} step={5} value={Math.min(brightness, LIGHT_MAX)} disabled={!connected}
              onChange={(e) => setBrightness(Number(e.target.value))}
              onPointerUp={(e) => sendLight(lightOn, Number(e.currentTarget.value))}
              onKeyUp={(e) => sendLight(lightOn, Number(e.currentTarget.value))}
            />
          </label>
          <p className="muted small">{t("admin.brightnessCap")}</p>
        </Reveal>

        {/* ---------- auto sweep ---------- */}
        <Reveal className="panel" delay={0.1}>
          <h2 className="panel-title"><Icon name="scan" /> {t("admin.scanTitle")}</h2>
          <p className="muted small">{t("admin.scanHint")}</p>
          <div className="actions">
            <button className="btn" disabled={lock.locked} onClick={runSweep}>{t("admin.scanButton")}</button>
          </div>
          {lock.locked && <p className="small tone-warn">{t("admin.lockedScan")}</p>}
          {trigger && <p className={`small tone-${trigger.tone}`}>{trigger.msg}</p>}
        </Reveal>

        {/* ---------- book detection: the ultrasonic decides when a book is there ---------- */}
        <Reveal className="panel" delay={0.17}>
          <h2 className="panel-title"><Icon name="ruler" /> {t("admin.book.title")}</h2>
          <BookDetect payload={state[TOPICS.thickness]} connected={connected} />
        </Reveal>

        {/* ---------- scan rules: how long after someone arrives (PIR) a book may still be scanned ---------- */}
        <Reveal className="panel" delay={0.175}>
          <h2 className="panel-title"><Icon name="clock" /> {t("admin.rules.title")}</h2>
          <ScanRules payload={state[TOPICS.thickness]} connected={connected} />
        </Reveal>

        {/* ---------- test each component ---------- */}
        <Reveal className="panel panel-wide" delay={0.18}>
          <h2 className="panel-title"><Icon name="check" /> {t("admin.tests.title")}</h2>
          <ComponentTests locked={lock.locked} connected={connected} gatewayUrl={GATEWAY_URL} />
        </Reveal>

        {/* ---------- how deeply a new book's cover is read ---------- */}
        <Reveal className="panel panel-wide" delay={0.2}>
          <h2 className="panel-title"><Icon name="light" /> {t("mode.heading")}</h2>
          <p className="muted small">{t("mode.intro")}</p>
          <ModeToggle />
        </Reveal>
      </div>

      <Reveal className="section">
        <h2 className="spine">{t("admin.preview")}</h2>
        <CameraFeed compact />
      </Reveal>
    </main>
  );
}

const BOOK_TONE = { empty: "ok", settling: "warn", scanning: "info", present: "info", waiting_pir: "warn" };

/** The PIR's job: a settled book is only scanned if someone was seen ARRIVING within this window.
 *  The slider publishes on release (retained), the Pi applies it live and clamps it to 1-10 min. */
function ScanRules({ payload, connected }) {
  const { t } = useTranslation();
  const settings = useSettings();
  const fresh = payload && payload.__t && Date.now() - payload.__t < 6000;
  const pir = fresh ? payload.pir : null;
  const fromPi = pir && typeof pir.window_s === "number" ? Math.round(pir.window_s / 60) : null;
  const shared = settings && typeof settings.pir_window_s === "number" ? Math.round(settings.pir_window_s / 60) : null;
  const [minutes, setMinutes] = useState(null);
  const shown = minutes ?? shared ?? fromPi ?? PIR_WINDOW_DEFAULT_MIN;
  const send = (m) => { setMinutes(m); publishSettings({ pir_window_s: m * 60 }); };

  const age = pir && typeof pir.last_arrival_age_s === "number" ? pir.last_arrival_age_s : null;
  const ageText = age == null ? t("admin.rules.never")
    : age < 90 ? t("admin.rules.secondsAgo", { n: Math.round(age) }) : t("admin.rules.minutesAgo", { n: Math.round(age / 60) });

  return (
    <>
      <p className="muted small">{t("admin.rules.hint")}</p>
      <dl className="tilt-read">
        <dt>{t("admin.rules.window")}</dt><dd className="num">{t("admin.rules.minutes", { n: shown })}</dd>
        <dt>{t("admin.rules.lastSeen")}</dt><dd className="num">{pir ? ageText : "—"}</dd>
        <dt>{t("admin.rules.pir")}</dt>
        <dd>{pir ? <span className={`pill pill-${pir.present ? "info" : "neutral"}`}>{t(pir.present ? "admin.rules.high" : "admin.rules.low")}</span> : "—"}</dd>
        <dt>{t("admin.rules.allows")}</dt>
        <dd>{pir ? <span className={`pill pill-${pir.allows ? "ok" : "warn"}`}>{t(pir.allows ? "admin.rules.yes" : "admin.rules.no")}</span> : "—"}</dd>
      </dl>
      {fresh && payload.state === "waiting_pir" && <div className="banner banner-warn"><Icon name="alert" /> {t("admin.rules.waiting")}</div>}
      <label className="range">
        <span className="sr-only">{t("admin.rules.window")}</span>
        <input
          type="range" min={PIR_WINDOW_MIN_MIN} max={PIR_WINDOW_MAX_MIN} step={1} value={shown} disabled={!connected}
          onChange={(e) => setMinutes(Number(e.target.value))}
          onPointerUp={(e) => send(Number(e.currentTarget.value))}
          onKeyUp={(e) => send(Number(e.currentTarget.value))}
        />
        <span className="range-ends"><span>{PIR_WINDOW_MIN_MIN} {t("admin.rules.min")}</span><span>{PIR_WINDOW_MAX_MIN} {t("admin.rules.min")}</span></span>
      </label>
    </>
  );
}

/** The ultrasonic book detector's live state, and the one-button calibration of the empty plate. */
function BookDetect({ payload, connected }) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);
  const fresh = payload && payload.__t && Date.now() - payload.__t < 6000;
  const has = (k) => fresh && typeof payload[k] === "number";

  async function calibrate() {
    if (!window.confirm(t("admin.book.confirm"))) return;
    setBusy(true);
    setMsg({ tone: "muted", text: t("admin.book.calibrating") });
    try {
      const res = await fetch(`${GATEWAY_URL}/api/calibrate`, { method: "POST" });
      const body = await res.json().catch(() => null);
      setMsg(res.ok
        ? { tone: "ok", text: t("admin.book.done", { mm: Number(body.baseline_mm).toFixed(1) }) }
        : { tone: "err", text: body?.reason || `HTTP ${res.status}` });
    } catch {
      setMsg({ tone: "err", text: t("admin.scanUnreachable") });
    }
    setBusy(false);
  }

  return (
    <>
      <p className="muted small">{t("admin.book.hint")}</p>
      <dl className="tilt-read">
        <dt>{t("admin.book.state")}</dt>
        <dd>{fresh && payload.state ? <span className={`pill pill-${BOOK_TONE[payload.state] || "neutral"}`}>{t(`admin.book.states.${payload.state}`)}</span> : "—"}</dd>
        <dt>{t("admin.book.distance")}</dt><dd className="num">{has("mm") ? `${payload.mm.toFixed(0)} mm` : "—"}</dd>
        <dt>{t("admin.book.baseline")}</dt><dd className="num">{has("baseline_mm") ? `${payload.baseline_mm.toFixed(0)} mm` : "—"}</dd>
        <dt>{t("admin.book.thickness")}</dt><dd className="num">{has("thickness_mm") ? `${payload.thickness_mm.toFixed(0)} mm` : "—"}</dd>
      </dl>
      {fresh && payload.calibrated === false && <div className="banner banner-warn"><Icon name="alert" /> {t("admin.book.notCalibrated")}</div>}
      <div className="actions">
        <button className="btn btn-sm" disabled={!connected || busy} onClick={calibrate}>{t("admin.book.calibrate")}</button>
      </div>
      {msg && <p className={`small tone-${msg.tone}`}>{msg.text}</p>}
    </>
  );
}

/** Side view of the plane (0 deg = straight up = level): pink = where it was told to go, ink = where the MPU says it is. */
function TiltDial({ cmd, measured }) {
  const R = 70;
  const arm = (deg) => {
    const a = (deg * Math.PI) / 180;
    return { x2: 50 + R * Math.sin(a), y2: 90 - R * Math.cos(a) };
  };
  const lo = arm(TILT_MIN), hi = arm(TILT_MAX);
  return (
    <svg className="tilt-dial" viewBox="0 12 100 84" aria-hidden="true">
      <path d={`M ${lo.x2} ${lo.y2} A ${R} ${R} 0 0 1 ${hi.x2} ${hi.y2}`} className="dial-arc" />
      <line x1="50" y1="90" x2="50" y2="16" className="dial-base" />
      <line x1="50" y1="90" {...arm(cmd)} className="dial-cmd" />
      {typeof measured === "number" && <line x1="50" y1="90" {...arm(measured)} className="dial-meas" />}
      <circle cx="50" cy="90" r="3.5" className="dial-hub" />
    </svg>
  );
}
