#!/usr/bin/env node
/* Hardware self-test for the whole rig â€” and a log anyone (including Claude)
 * can read afterwards to see what works.
 *
 *   npm run selftest                       passive: look, don't touch (safe any time)
 *   npm run selftest -- --active           also drive servo and light ring and verify
 *   npm run selftest -- --active --scan    ...and run one test scan (full sweep + QR, nothing saved)
 *
 * --active locks the system (the Admin tab's test mode) while it runs and puts
 * the lock back afterwards, so the PIR can't start a scan under it.
 *   npm run selftest -- --host 10.1.2.3    override the Pi's address
 *   npm run selftest -- --listen 20        listen to the broker longer (seconds, default 14)
 *
 * It reads the Pi's address from webapp/.env (VITE_MQTT_WS_URL, VITE_GATEWAY_STREAM_URL).
 *
 * Writes, under code/logs/ (gitignored):
 *   selftest-YYYYMMDD-HHMMSS.log   one line per check: PASS / WARN / FAIL / SKIP + detail
 *   selftest-latest.json           the same, structured
 *   camera-latest.jpg              a frame from the camera, so the picture can be looked at
 * Exit code is 1 if anything FAILed.
 *
 * What a PASS means is spelled out per check. One thing cannot be proven from
 * software and says so: whether the PIR sees a person â€” it reports the board's
 * last value and tells you what to look at (the Admin tab's PIR test is the
 * interactive version).
 */
import mqtt from "mqtt";
import { PLANES, judgeServo, meanAngle, tiltAbout } from "../src/lib/hwtests.js";   // the same tested logic the Admin tab uses
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const webappDir = path.resolve(here, "..");
const logsDir = path.resolve(webappDir, "..", "logs");

// ------------------------------------------------------------------ args / env
const argv = process.argv.slice(2);
const flag = (n) => argv.includes(`--${n}`);
const opt = (n, d) => { const i = argv.indexOf(`--${n}`); return i >= 0 && argv[i + 1] ? argv[i + 1] : d; };
const ACTIVE = flag("active");
const SCAN = flag("scan");
const LISTEN_S = Number(opt("listen", "14"));

function readEnv() {
  const env = {};
  for (const f of [".env", ".env.local"]) {
    try {
      for (const line of fs.readFileSync(path.join(webappDir, f), "utf8").split(/\r?\n/)) {
        const m = line.match(/^\s*(VITE_[A-Z_]+)\s*=\s*(.*?)\s*$/);
        if (m) env[m[1]] = m[2].replace(/^["']|["']$/g, "");
      }
    } catch { /* file may not exist */ }
  }
  return env;
}
const env = readEnv();
const hostArg = opt("host", null);
const MQTT_WS = hostArg ? `ws://${hostArg}:9001` : env.VITE_MQTT_WS_URL || "ws://127.0.0.1:9001";
const STREAM = hostArg ? `http://${hostArg}:8000/stream` : env.VITE_GATEWAY_STREAM_URL || "http://127.0.0.1:8000/stream";
const GATEWAY = hostArg ? `http://${hostArg}:8000` : env.VITE_GATEWAY_URL || new URL(STREAM).origin;

// ------------------------------------------------------------------ reporting
const checks = [];
const stamp = () => new Date().toLocaleTimeString("en-GB");
function check(name, status, detail = "") {
  checks.push({ name, status, detail, at: new Date().toISOString() });
  const icon = { PASS: "PASS", WARN: "WARN", FAIL: "FAIL", SKIP: "SKIP", INFO: "INFO" }[status];
  console.log(`${icon}  ${name}${detail ? "  â€”  " + detail : ""}`);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const mean = (a) => (a.length ? a.reduce((x, y) => x + y, 0) / a.length : NaN);
const f1 = (x) => (Number.isFinite(x) ? x.toFixed(1) : "n/a");
const deg = (r) => (r * 180) / Math.PI;

async function getJson(url, ms = 6000) {
  const res = await fetch(url, { signal: AbortSignal.timeout(ms) });
  return { status: res.status, body: res.ok ? await res.json() : null };
}

/** First complete JPEG out of the MJPEG stream, or null. */
async function grabFrame(url, ms = 8000) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ms);
  try {
    const res = await fetch(url, { signal: ctrl.signal });
    if (!res.ok) return null;
    let buf = Buffer.alloc(0);
    for await (const chunk of res.body) {
      buf = Buffer.concat([buf, chunk]);
      const s = buf.indexOf(Buffer.from([0xff, 0xd8]));
      if (s >= 0) {
        const e = buf.indexOf(Buffer.from([0xff, 0xd9]), s + 2);
        if (e >= 0) return buf.subarray(s, e + 2);
      }
      if (buf.length > 4_000_000) return null;
    }
    return null;
  } catch { return null; } finally { clearTimeout(timer); ctrl.abort(); }
}

function jpegSize(b) {
  for (let i = 2; i + 9 < b.length; ) {
    if (b[i] !== 0xff) { i++; continue; }
    const m = b[i + 1];
    if (m >= 0xc0 && m <= 0xcf && ![0xc4, 0xc8, 0xcc].includes(m)) return { h: b.readUInt16BE(i + 5), w: b.readUInt16BE(i + 7) };
    i += 2 + b.readUInt16BE(i + 2);
  }
  return null;
}

// ------------------------------------------------------------------ main
console.log(`\nBook Check-In self-test  ${new Date().toISOString()}`);
console.log(`gateway ${GATEWAY}   broker ${MQTT_WS}   mode ${ACTIVE ? "ACTIVE (moves hardware)" : "passive"}${SCAN ? " + scan" : ""}\n`);
fs.mkdirSync(logsDir, { recursive: true });

// ---- 1. gateway over HTTP -----------------------------------------------
let st = null;
try {
  const h = await getJson(`${GATEWAY}/health`);
  check("gateway /health", h.status === 200 ? "PASS" : "FAIL", `HTTP ${h.status} ${JSON.stringify(h.body)}`);
} catch (e) {
  check("gateway /health", "FAIL", `unreachable (${e.cause?.code || e.name}) â€” is the Pi on this network and book-checkin-gateway running?`);
}
try {
  const r = await getJson(`${GATEWAY}/api/status`);
  if (r.status === 404) check("gateway /api/status", "WARN", "404 â€” the Pi runs an older gateway; run deploy/pi-update.sh");
  else if (r.body) { st = r.body; check("gateway /api/status", "PASS", `uptime ${Math.round(st.uptime_s)} s, last scan ${st.last_scan ? st.last_scan.outcome : "none yet"}`); }
} catch { /* already reported via /health */ }

if (st) {
  const p = st.parts;
  const part = (k) => p[k] || { state: "never" };
  const line = (k) => `${part(k).state}${part(k).age_s != null ? ` (${part(k).age_s}s ago)` : ""}`;
  check("camera (Pi)", part("camera").state === "ok" && st.camera?.has_frame ? "PASS" : "FAIL",
    `${line("camera")}, ${st.camera?.shape ? st.camera.shape.join("Ã—") : "no frame"}, mean brightness ${st.camera?.mean_luma ?? "n/a"}`);
  check("MPU6050 (Pi)", part("mpu").state === "ok" ? "PASS" : "FAIL",
    part("mpu").last ? `${line("mpu")} Â· tilt_deg ${part("mpu").last.tilt_deg}Â° Â· vibration ${part("mpu").last.vibration} g` : `${line("mpu")} â€” not wired / not detected`);
  const noEcho = st.counts?.hcsr04_no_echo || 0;
  check("HC-SR04 (Pi)", part("hcsr04").state === "ok" ? "PASS" : "WARN",
    part("hcsr04").last ? `${line("hcsr04")} Â· range ${part("hcsr04").last.mm} mm` : `${line("hcsr04")} Â· ${noEcho} no-echo reads since start â€” wiring (ECHO divider) or nothing in range`);
  if (st.presence) {
    const pr = st.presence;
    const off = Number.isFinite(pr.filtered_mm) ? Math.abs(pr.filtered_mm - pr.baseline_mm) : NaN;   // a book is detected at 8 mm, so >5 is a phantom-scan risk
    const line = `state ${pr.state} Â· empty plate ${pr.baseline_mm} mm Â· now ${pr.filtered_mm ?? "no valid reading"} mm Â· valid ${pr.valid_ratio == null ? "n/a" : Math.round(pr.valid_ratio * 100) + "%"} Â· trigger at â‰¥${pr.enter_mm} mm closer`;
    check("book detection (ultrasonic)",
      !pr.calibrated ? "WARN" : pr.state === "empty" && off > 5 ? "WARN" : pr.valid_ratio != null && pr.valid_ratio < 0.5 ? "WARN" : "PASS",
      !pr.calibrated ? `${line} â€” NOT CALIBRATED: Admin tab â†’ "Calibrate empty plate" with nothing on it`
        : pr.state === "empty" && off > 10 ? `${line} â€” empty-state reading is ${f1(off)} mm off the baseline: recalibrate, or something is on the plate`
        : pr.valid_ratio != null && pr.valid_ratio < 0.5 ? `${line} â€” under half the readings are usable: the beam keeps catching something off-axis`
        : line);
  }
  check("MQTT (Pi â†’ broker)", st.mqtt_connected ? "PASS" : "FAIL", st.mqtt_connected ? "connected" : "gateway is not connected to the broker");
  check("Supabase (Pi)", st.supabase_configured ? "PASS" : "WARN",
    st.supabase_configured ? "configured" : "SUPABASE_URL / SUPABASE_SERVICE_KEY missing in the Pi's .env â€” scans are NOT being recorded");
}
const frame = await grabFrame(STREAM);
if (frame) {
  const f = path.join(logsDir, "camera-latest.jpg");
  fs.writeFileSync(f, frame);
  const sz = jpegSize(frame);
  check("camera stream (/stream)", "PASS", `${Math.round(frame.length / 1024)} KB JPEG${sz ? `, ${sz.w}Ã—${sz.h}` : ""} â†’ ${path.relative(process.cwd(), f)}`);
} else check("camera stream (/stream)", "FAIL", "no JPEG frame within 8 s");

// ---- 2. broker, passive ---------------------------------------------------
const cache = new Map();            // topic -> { p, t, retained }
const counts = new Map();           // topic -> n
const collectors = [];              // temporary listeners: { topic, out }
let client;
try {
  client = mqtt.connect(MQTT_WS, { connectTimeout: 6000, reconnectPeriod: 0, clientId: `selftest-${Math.random().toString(16).slice(2, 8)}` });
  await new Promise((res, rej) => { client.once("connect", res); client.once("error", rej); setTimeout(() => rej(new Error("timeout")), 7000); });
  check("broker (WebSocket :9001)", "PASS", MQTT_WS);
} catch (e) {
  check("broker (WebSocket :9001)", "FAIL", `${MQTT_WS} â€” ${e.message}`);
}

if (client?.connected) {
  client.on("message", (topic, buf, packet) => {
    let p; try { p = JSON.parse(buf.toString()); } catch { return; }
    cache.set(topic, { p, t: Date.now(), retained: packet.retain });
    counts.set(topic, (counts.get(topic) || 0) + 1);
    for (const c of collectors) if (c.topic === topic) c.out.push(p);
  });
  client.subscribe("bookcheckin/#");
  console.log(`â€¦listening to the broker for ${LISTEN_S} s`);
  await sleep(LISTEN_S * 1000);

  const n = (t) => counts.get(t) || 0;
  const last = (t) => cache.get(t)?.p;
  const all = [...(function* () { for (const [t, c] of cache) if (t.startsWith("bookcheckin/")) yield `${t} Ã—${n(t)}${c.retained ? " (retained)" : ""}`; })()];
  check("topics seen", "INFO", all.join(" Â· ") || "none");

  // The admin's test-mode lock, and what the Admin tab's component tests last found.
  const lk = last("bookcheckin/system/lock");
  const lkLeft = lk?.locked ? Math.round((lk.expires_at || 0) - Date.now() / 1000) : 0;
  check("system lock", "INFO", lkLeft > 0 ? `LOCKED for testing (${lk.reason}), ${Math.ceil(lkLeft / 60)} min left â€” kiosk paused, PIR scans ignored`
    : lk?.locked ? "a lock is set but has EXPIRED (treated as unlocked)" : "unlocked â€” normal operation");
  const rep = last("bookcheckin/system/test_report");
  if (rep?.tests) {
    const ageMin = Math.round((Date.now() / 1000 - rep.ts) / 60);
    for (const [id, r] of Object.entries(rep.tests)) {
      check(`admin test Â· ${id}`, "INFO", `${String(r.status).toUpperCase()} â€” ${r.detail || ""} (${ageMin} min ago, from the Admin tab)`);
    }
  } else check("admin component tests", "INFO", "none run yet from the Admin tab");

  // Pi sensors
  const v = last("bookcheckin/gateway/vibration");
  if (n("bookcheckin/gateway/vibration") >= Math.floor(LISTEN_S * 0.5) && v) {
    const g = Math.hypot(v.ax, v.ay, v.az);
    check("accelerometer sanity", g > 0.85 && g < 1.15 ? "PASS" : "WARN", `|a| = ${g.toFixed(3)} g at rest (should be â‰ˆ1.00) Â· vibration ${v.vibration?.toFixed(3)} g`);
  } else check("accelerometer sanity", "FAIL", `only ${n("bookcheckin/gateway/vibration")} gateway/vibration messages in ${LISTEN_S} s`);
  const th = n("bookcheckin/gateway/thickness");
  check("thickness stream", th > 0 ? "PASS" : "WARN", th > 0 ? `${th} readings, last ${f1(last("bookcheckin/gateway/thickness").mm)} mm` : "HC-SR04 produced no valid readings");

  // ESP32
  const nodeTopics = ["light", "presence", "actuator_state", "status"].map((k) => `bookcheckin/node/${k}`);
  const nodeAlive = nodeTopics.some((t) => n(t) > 0 && !cache.get(t)?.retained) || n("bookcheckin/node/light") > 0;
  const retainedOnly = !nodeAlive && cache.has("bookcheckin/node/actuator_state");
  if (!nodeAlive) {
    check("ESP32 online", "FAIL",
      (retainedOnly ? "only an OLD retained actuator_state is on the broker â€” the board has gone quiet. " : "nothing from the board in " + LISTEN_S + " s. ") +
      "Check its power, that it joined a 2.4 GHz network the Pi is on, and its serial monitor ([wifi]/[mqtt] lines).");
  } else {
    const s = last("bookcheckin/node/status");
    if (s) {
      check("ESP32 online", "PASS", `fw ${s.fw} Â· ${s.ip} on "${s.ssid}" Â· RSSI ${s.rssi} dBm Â· up ${s.uptime_s} s Â· broker ${s.broker}`);
      check("ESP32 power", s.reset === "BROWNOUT" ? "FAIL" : "PASS", s.reset === "BROWNOUT"
        ? "last reset was a BROWNOUT â€” the supply sags under the servo/light ring: external 5 V, shared GND, 470â€“1000 ÂµF across it"
        : `last reset: ${s.reset}`);
      check("ESP32 Wi-Fi/MQTT stability", s.rssi < -80 ? "WARN" : s.mqtt_connects > 3 ? "WARN" : "PASS",
        `RSSI ${s.rssi} dBm${s.rssi < -80 ? " (weak)" : ""} Â· broker connects ${s.mqtt_connects}${s.mqtt_connects > 3 ? " (reconnecting repeatedly)" : ""} Â· failed attempts ${s.mqtt_fails}`);
    } else {
      check("ESP32 online", "WARN", "publishing, but no node/status heartbeat â€” it runs the OLD firmware; flash the current build (shows fw version here)");
    }
    const l = last("bookcheckin/node/light");
    if (l) check("LDR (light sensor)", l.raw <= 5 || l.raw >= 4090 ? "WARN" : "PASS",
      `raw ${l.raw} (0â€“4095), â‰ˆ${f1(l.lux)} lux${l.raw <= 5 || l.raw >= 4090 ? " â€” stuck at an extreme: LDR/divider unplugged or shorted" : ""}`);
    else check("LDR (light sensor)", "FAIL", "no node/light messages");
    const pr = last("bookcheckin/node/presence");
    check("PIR (presence)", pr ? "PASS" : "FAIL", pr ? `heartbeat ok, present=${pr.present} â€” cannot be proven here: wave a hand and re-run to see it flip` : "no node/presence messages");
    const as = last("bookcheckin/node/actuator_state");
    check("ESP32 actuator state", as ? "PASS" : "WARN", as ? JSON.stringify(as) : "no node/actuator_state (old firmware?)");
  }

  // ---- 3. active ----------------------------------------------------------
  if (!ACTIVE) {
    check("active tests (servo / light ring)", "SKIP", "not requested â€” run with --active to move the hardware and verify it");
  } else if (!nodeAlive) {
    check("active tests (servo / light ring)", "SKIP", "the ESP32 is not online, so nothing can respond");
  } else if (st?.scanning) {
    check("active tests (servo / light ring)", "SKIP", "a scan is running right now");
  } else {
    const CMD = "bookcheckin/actuator/cmd";
    const send = (o) => client.publish(CMD, JSON.stringify({ ...o, ts: Date.now() / 1000 }), { qos: 1 });
    // Lock the system while hardware moves, so a PIR trigger can't start a scan
    // mid-test. It expires by itself after 10 min even if this script dies.
    const LOCK = "bookcheckin/system/lock";
    const prevLock = last(LOCK);
    const setLock = (o) => client.publish(LOCK, JSON.stringify(o), { qos: 1, retain: true });
    setLock({ locked: true, reason: "selftest", by: "selftest", ts: Date.now() / 1000, expires_at: Date.now() / 1000 + 600 });
    await sleep(800);
    const until = async (fn, ms) => { const e = Date.now() + ms; while (Date.now() < e) { if (fn()) return true; await sleep(100); } return false; };
    const state = () => cache.get("bookcheckin/node/actuator_state")?.p || {};
    const lumaNow = async () => { try { return (await getJson(`${GATEWAY}/api/status`)).body?.camera?.mean_luma; } catch { return undefined; } };
    const avgLuma = async (ms) => { const xs = []; const e = Date.now() + ms; while (Date.now() < e) { const x = await lumaNow(); if (Number.isFinite(x)) xs.push(x); await sleep(300); } return mean(xs); };

    // -- servo + MPU: all three rotation planes are measured and judgeServo() keeps the one that swings ---
    const stepsCmd = [0, 12, -12, 0];
    const meas = [];            // { cmd, echoed, t: {xz,yz,xy}, mag: {...}, piTilt }
    for (const cmd of stepsCmd) {
      send({ tilt: cmd });
      const echoed = await until(() => state().tilt === cmd && Date.now() - cache.get("bookcheckin/node/actuator_state").t < 4000, 3500);
      await sleep(2500);                                   // let the plane stop swinging
      const out = []; const col = { topic: "bookcheckin/gateway/vibration", out }; collectors.push(col);
      await sleep(3500); collectors.splice(collectors.indexOf(col), 1);
      const t = {}, mag = {};
      for (const p of Object.keys(PLANES)) {
        t[p] = meanAngle(out.map((m) => tiltAbout(m, p)));
        mag[p] = mean(out.map((m) => Math.hypot(m[PLANES[p][0]], m[PLANES[p][1]])));
      }
      meas.push({ cmd, echoed, t, mag, piTilt: meanAngle(out.map((m) => m.tilt_deg).filter(Number.isFinite)) });
    }
    const j = judgeServo(meas, st?.config?.tilt_tolerance_deg ?? 3);
    check("servo: ESP32 acknowledges tilt commands", j.echoAll ? "PASS" : "FAIL",
      meas.map((m) => `${m.cmd}Ã‚Â°Ã¢â€ â€™${m.echoed ? "echo ok" : "NO echo"}`).join(", "));
    if (!j.movedOk) {
      check("servo: plane physically moves (seen by MPU6050)", "FAIL",
        `MPU6050 angle changed only ${f1(j.moved)}Ã‚Â° between +12Ã‚Â° and Ã¢Ë†â€™12Ã‚Â° commands in any plane (expected Ã¢â€°Ë†24Ã‚Â°). Servo not moving/powered, horn slipping, or the MPU6050 is not on the plane.`);
    } else {
      const ratioOk = j.ratio > 0.7 && j.ratio < 1.4;
      check("servo: plane physically moves (seen by MPU6050)", ratioOk ? "PASS" : "WARN",
        `MPU6050 saw a ${f1(j.moved)}Ã‚Â° swing for a 24Ã‚Â° command in the ${j.axis} plane (${Math.round(j.ratio * 100)}% Ã¢â‚¬â€ ${ratioOk ? "plane follows the servo about 1:1" : "not 1:1: horn/linkage ratio, slack, or a weak 5 V supply"})`);
      check("servo: plane returns to level", j.returnErr <= 4 ? "PASS" : "WARN",
        `commanded to 0Ã‚Â° twice, the plane ended ${f1(j.returnErr)}Ã‚Â° apart${j.returnErr <= 4 ? "" : " Ã¢â‚¬â€ slack or a slipping horn/linkage: tighten it (no software setting can fix this)"}`);
      check("MPU6050 calibration vs servo", j.calibrated ? "PASS" : "WARN",
        j.calibrated ? `current Pi settings already track the servo (mean error ${f1(j.errNow)}Ã‚Â°)`
          : `Pi reads ${meas.map((m) => `${f1(m.piTilt)}Ã‚Â°`).join("/")} for commands ${stepsCmd.join("/")}Ã‚Â° (mean error ${f1(j.errNow)}Ã‚Â°). Put in the Pi's .env:  MPU_TILT_AXIS=${j.axis}  MPU_TILT_SIGN=${j.sign}  MPU_TILT_OFFSET_DEG=${f1(j.offset)}  then: sudo systemctl restart book-checkin-gateway`);
    }
    send({ tilt: 0 });                                     // rest = level, never "whatever it was"

    // -- light ring: lit, and the brightness scale really dims it (measured with the LDR) -------------
    // The camera's auto-exposure rescales the picture and hides dimming (brightness 5 and 60 look
    // alike to it), so the ESP32's LDR is the instrument: its raw value falls as light rises.
    const ldrMean = async (ms) => { cache.delete("bookcheckin/node/light"); const xs = []; const e = Date.now() + ms; let lastT = 0; while (Date.now() < e) { const c = cache.get("bookcheckin/node/light"); if (c && c.t !== lastT) { lastT = c.t; if (Number.isFinite(c.p.raw)) xs.push(c.p.raw); } await sleep(150); } return mean(xs); };
    const ringTo = async (on, b) => { send({ light: { on, brightness: b } }); const echoed = await until(() => state().light_on === on, 3500); await sleep(1800); return echoed; };
    await ringTo(false, 0);
    const ldrOff = await ldrMean(4500), camOff = await avgLuma(1200);
    const dimEcho = await ringTo(true, 30);
    const ldrDim = await ldrMean(4500);
    const onEcho = await ringTo(true, 100);
    const ldrOn = await ldrMean(4500), camOn = await avgLuma(1200);
    check("light ring: ESP32 acknowledges", dimEcho && onEcho ? "PASS" : "FAIL", dimEcho && onEcho ? "light_on echoed for both brightness levels" : "no echo");
    const dl = ldrOn - ldrOff, camD = camOn - camOff, dir = Math.sign(dl);
    const ringLine = `LDR raw ${f1(ldrOff)} off Ã¢â€ â€™ ${f1(ldrDim)} dim(30) Ã¢â€ â€™ ${f1(ldrOn)} bright(100) Ã‚Â· camera brightness ${f1(camOff)} Ã¢â€ â€™ ${f1(camOn)}`;
    if (!(Math.abs(dl) >= 150)) {
      check("light ring: lights the scene", "WARN", `${ringLine} Ã¢â‚¬â€ the LDR sees no change${camD >= 3 ? " (the camera does, so the scale could not be verified)" : " and neither does the camera: ring unpowered/unplugged, or facing away"}`);
    } else {
      check("light ring: lights the scene", "PASS", ringLine);
      const stepsOk = (ldrDim - ldrOff) * dir >= 60 && (ldrOn - ldrDim) * dir >= 60;
      check("light ring: brightness scale dims it", stepsOk ? "PASS" : "WARN",
        stepsOk ? "off < dim < bright, each step clearly different" : "dim and bright look alike Ã¢â‚¬â€ the brightness scale is not doing anything");
    }
    send({ light: { on: false } });                        // rest = off


    // -- one test scan (full tilt sweep + QR decode; nothing is saved) -------------------
    if (SCAN) {
      try {
        const before = (await getJson(`${GATEWAY}/api/status`)).body?.last_scan?.at ?? 0;
        const r = await fetch(`${GATEWAY}/api/trigger?test=1`, { method: "POST", signal: AbortSignal.timeout(8000) });
        let done = null; const e = Date.now() + 90000;
        while (Date.now() < e && !done) {
          await sleep(2500);
          const ls = (await getJson(`${GATEWAY}/api/status`)).body?.last_scan;
          if (ls && ls.at > before) done = ls;
        }
        const ok = done && done.outcome !== "error";
        check("test scan (tilt sweep + QR, nothing saved)", !ok ? "FAIL" : done.bookid ? "PASS" : "WARN",
          done ? `HTTP ${r.status} Â· ${done.bookid ? "decoded " + done.bookid : "sweep ran, no QR in view (" + done.qr_reason + ")"} Â· last tilt ${done.tilt_cmd}Â° (MPU ${f1(done.tilt_measured)}Â°) Â· ${done.duration_s}s` : "no scan result within 90 s");
      } catch (e) { check("test scan (tilt sweep + QR, nothing saved)", "FAIL", e.message); }
    }
    await sleep(500);
    // Put the lock back the way we found it.
    setLock(prevLock?.locked && (prevLock.expires_at || 0) > Date.now() / 1000
      ? prevLock
      : { locked: false, reason: "selftest finished", by: "selftest", ts: Date.now() / 1000, expires_at: 0 });
    await sleep(300);
  }
  client.end(true);
}

// ------------------------------------------------------------------ write the log
const tally = { PASS: 0, WARN: 0, FAIL: 0, SKIP: 0, INFO: 0 };
for (const c of checks) tally[c.status]++;
const tsFile = new Date().toISOString().replace(/[-:]/g, "").replace("T", "-").slice(0, 15);
const text = [
  `Book Check-In self-test  ${new Date().toISOString()}  (${ACTIVE ? "active" : "passive"}${SCAN ? "+scan" : ""})`,
  `gateway ${GATEWAY}  broker ${MQTT_WS}`,
  "",
  ...checks.map((c) => `${c.status}  ${c.name}${c.detail ? "  â€”  " + c.detail : ""}`),
  "",
  `SUMMARY  pass ${tally.PASS}  warn ${tally.WARN}  fail ${tally.FAIL}  skip ${tally.SKIP}`,
].join("\n");
fs.writeFileSync(path.join(logsDir, `selftest-${tsFile}.log`), text + "\n");
fs.writeFileSync(path.join(logsDir, "selftest-latest.json"), JSON.stringify({
  time: new Date().toISOString(), mode: ACTIVE ? "active" : "passive", scan: SCAN, gateway: GATEWAY, broker: MQTT_WS, summary: tally, checks,
}, null, 2));
// keep the last 30 logs
const olds = fs.readdirSync(logsDir).filter((f) => /^selftest-\d{8}-\d{6}\.log$/.test(f)).sort();
for (const f of olds.slice(0, Math.max(0, olds.length - 30))) fs.unlinkSync(path.join(logsDir, f));

console.log(`\nSUMMARY  pass ${tally.PASS}  warn ${tally.WARN}  fail ${tally.FAIL}  skip ${tally.SKIP}`);
console.log(`log: ${path.relative(process.cwd(), path.join(logsDir, `selftest-${tsFile}.log`))}   json: ${path.relative(process.cwd(), path.join(logsDir, "selftest-latest.json"))}`);
process.exit(tally.FAIL ? 1 : 0);
