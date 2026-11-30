/* Component tests for the Admin tab — pure logic, no React and no browser APIs,
 * so the same code runs in the page and in a Node script
 * (scripts/hwtests.test.mjs, and against the real Pi).
 *
 * Everything the tests need from the outside comes through `io`:
 *   io.latest(topic)      newest payload on a topic (or undefined)
 *   io.age(topic)         ms since that payload arrived (Infinity if none)
 *   io.until(fn, ms)      resolves true as soon as fn() is truthy, false on timeout
 *   io.collect(topic, ms) the payloads that arrive during the next `ms`
 *   io.send(cmd)          publish on actuator/cmd
 *   io.http(path, init)   fetch against the Pi gateway -> { status, body }; throws if unreachable
 *   io.say(msg)           show an instruction to the admin while a test runs
 *   io.confirm(question)  ask the admin yes/no (for things software can't see)
 *   io.sleep(ms)
 *
 * Every test returns { status: "pass" | "warn" | "fail", detail }. `detail` is
 * deliberately English technical text (like the Check tab): it is what gets
 * pasted to whoever is debugging.
 */

export const TOPIC = {
  light: "bookcheckin/node/light",
  presence: "bookcheckin/node/presence",
  thickness: "bookcheckin/gateway/thickness",
  vibration: "bookcheckin/gateway/vibration",
  actuatorState: "bookcheckin/node/actuator_state",
  nodeStatus: "bookcheckin/node/status",
};

/** id, whether the test moves/lights something or could trigger a scan (so the
 *  system must be locked first), whether it needs the admin's hands, and
 *  whether "Run automatic tests" includes it. */
export const TESTS = [
  { id: "esp", needsLock: false, interactive: false },
  { id: "pi", needsLock: false, interactive: false },
  { id: "camera", needsLock: false, interactive: false },
  { id: "sonar", needsLock: false, interactive: false },
  { id: "servo", needsLock: true, interactive: false },
  { id: "ring", needsLock: true, interactive: false },
  { id: "led", needsLock: true, interactive: true },
  { id: "qr", needsLock: true, interactive: false },
  { id: "pir", needsLock: true, interactive: true },
  { id: "ldr", needsLock: false, interactive: true },
  { id: "mpu", needsLock: false, interactive: true },
];

export const TILT_STEPS = [0, 12, -12, 0];

const deg = (r) => (r * 180) / Math.PI;
const mean = (a) => (a.length ? a.reduce((x, y) => x + y, 0) / a.length : NaN);
const median = (a) => { const s = [...a].sort((x, y) => x - y); return s.length ? s[Math.floor((s.length - 1) / 2)] : NaN; };
const f1 = (x) => (Number.isFinite(x) ? x.toFixed(1) : "n/a");
const pass = (detail) => ({ status: "pass", detail });
const warn = (detail) => ({ status: "warn", detail });
const fail = (detail) => ({ status: "fail", detail });

/** Tilt of the MPU6050 about the runway axis, from gravity alone. */
export const tiltAbout = (m, axis) =>
  axis === "y" ? deg(Math.atan2(m.ay, Math.hypot(m.ax, m.az))) : deg(Math.atan2(m.ax, Math.hypot(m.ay, m.az)));

/** From the measured steps (cmd 0, +12, −12, 0) decide whether the plane moved,
 *  and what MPU_TILT_* settings would make the Pi's tilt_deg track the servo. */
export function judgeServo(meas, toleranceDeg = 3) {
  const echoAll = meas.every((m) => m.echoed);
  const hi = meas.find((m) => m.cmd === 12), lo = meas.find((m) => m.cmd === -12), zero = meas[0];
  const dx = hi.tx - lo.tx, dy = hi.ty - lo.ty;
  const useY = Math.abs(dy) > Math.abs(dx);
  const d = useY ? dy : dx;
  const moved = Math.abs(d);
  const out = { echoAll, moved, ratio: moved / 24 };
  if (!Number.isFinite(moved) || moved < 6) return { ...out, movedOk: false };
  const sign = d >= 0 ? 1 : -1;
  const raw0 = useY ? zero.ty : zero.tx;
  const errNow = mean(meas.map((m) => Math.abs(m.piTilt - m.cmd)));
  return {
    ...out, movedOk: true, axis: useY ? "y" : "x", sign, offset: -sign * raw0, errNow,
    calibrated: errNow <= toleranceDeg,
  };
}

export function createTests(io) {
  const piStatus = async () => {
    try { return await io.http("/api/status"); } catch (e) { return { status: 0, body: null, error: e }; }
  };
  const nodeAlive = () => io.age(TOPIC.nodeStatus) < 25000 || io.age(TOPIC.light) < 8000;
  const lumaOnce = async () => (await piStatus()).body?.camera?.mean_luma;
  const avgLuma = async (ms) => {
    const xs = []; const end = Date.now() + ms;
    while (Date.now() < end) { const x = await lumaOnce(); if (Number.isFinite(x)) xs.push(x); await io.sleep(300); }
    return mean(xs);
  };
  const needNode = () => (nodeAlive() ? null : fail("the ESP32 is not online — run the ESP32 test first"));

  return {
    /** ESP32 alive, which firmware, Wi-Fi quality, why it last rebooted. */
    async esp() {
      if (!nodeAlive()) await io.until(nodeAlive, 12000);
      if (!nodeAlive()) return fail("no message from the ESP32 in 12 s — power, a 2.4 GHz Wi-Fi the Pi is on, or serial monitor ([wifi]/[mqtt])");
      const s = io.latest(TOPIC.nodeStatus);
      if (!s) return warn("online, but no node/status heartbeat — it runs the OLD firmware; flash the current build");
      const line = `fw ${s.fw} · ${s.ip} on "${s.ssid}" · RSSI ${s.rssi} dBm · up ${s.uptime_s}s · last reset ${s.reset} · MQTT connects ${s.mqtt_connects}`;
      if (s.reset === "BROWNOUT") return fail(`${line} — brownout: external 5 V for servo/ring, shared GND, 470–1000 µF across the rail`);
      if (s.rssi < -80 || s.mqtt_connects > 3) return warn(`${line} — weak signal or reconnecting repeatedly`);
      return pass(line);
    },

    /** Gateway, MQTT, Supabase, MPU, camera as the Pi itself sees them. */
    async pi() {
      const r = await piStatus();
      if (r.status === 404) return warn("gateway answers but has no /api/status — run deploy/pi-update.sh on the Pi");
      if (!r.body) return fail(`gateway unreachable (${r.error?.message || "HTTP " + r.status})`);
      const b = r.body, p = b.parts || {};
      const issues = [];
      if (!b.mqtt_connected) issues.push("gateway not connected to the broker");
      if (p.camera?.state !== "ok") issues.push(`camera ${p.camera?.state}`);
      if (p.mpu?.state !== "ok") issues.push(`MPU6050 ${p.mpu?.state}`);
      const soft = [];
      if (!b.supabase_configured) soft.push("Supabase not configured (scans are NOT recorded)");
      if (p.hcsr04?.state !== "ok") soft.push(`HC-SR04 ${p.hcsr04?.state} (${b.counts?.hcsr04_no_echo || 0} no-echo reads)`);
      const line = `uptime ${Math.round(b.uptime_s)}s · mqtt ${b.mqtt_connected} · camera ${p.camera?.state} · mpu ${p.mpu?.state} · locked ${b.locked}`;
      if (issues.length) return fail(`${line} — ${issues.join("; ")}`);
      if (soft.length) return warn(`${line} — ${soft.join("; ")}`);
      return pass(line);
    },

    /** Camera: frame fresh, size, brightness. */
    async camera() {
      const r = await piStatus();
      if (!r.body) return fail("gateway unreachable");
      const c = r.body.camera || {}, age = r.body.parts?.camera?.age_s;
      if (!c.has_frame || r.body.parts?.camera?.state !== "ok") return fail(`no fresh frame (age ${age}s)`);
      const luma = c.mean_luma;
      const note = luma > 235 ? " — nearly white: overexposed or lens covered by something bright" : luma < 20 ? " — nearly black: lens covered or no light" : "";
      return (note ? warn : pass)(`${c.shape?.join("×")} frame, ${age}s old, mean brightness ${luma}${note}`);
    },

    /** Ultrasonic: valid-read rate and how much the readings jump. */
    async sonar() {
      io.say("Sampling the ultrasonic sensor for 8 s — keep the plate as it is…");
      const mm = (await io.collect(TOPIC.thickness, 8000)).map((p) => p.mm).filter(Number.isFinite);
      io.say("");
      if (!mm.length) return fail("no valid readings in 8 s — no echo: ECHO divider/wiring, or nothing in range (HC-SR04 reads 2–400 cm)");
      const lo = Math.min(...mm), hi = Math.max(...mm), med = median(mm);
      const base = io.latest(TOPIC.thickness)?.baseline_mm;
      const line = `${mm.length} readings · median ${f1(med)} mm · min ${f1(lo)} · max ${f1(hi)} · calibrated empty plate ${f1(base)} mm`;
      if (hi - lo > 50) return warn(`${line} — readings JUMP by ${f1(hi - lo)} mm: the beam is catching something off-axis (the book detector ignores these, but a tube/shroud around the sensor fixes it)`);
      if (med < 40) return warn(`${line} — an object only ${f1(med)} mm away dominates: shroud/relocate the sensor`);
      if (Number.isFinite(base) && Math.abs(med - base) > 15) return warn(`${line} — differs from the calibrated empty plate by ${f1(Math.abs(med - base))} mm: a book is on the plate, or press "Calibrate empty plate" with nothing on it`);
      return pass(line);
    },

    /** Servo: acknowledges commands AND the plane really moves (seen by the MPU6050). */
    async servo() {
      const blocked = needNode(); if (blocked) return blocked;
      const init = io.latest(TOPIC.actuatorState)?.tilt;
      const meas = [];
      for (const cmd of TILT_STEPS) {
        io.say(`Tilting to ${cmd}°…`);
        io.send({ tilt: cmd });
        const echoed = await io.until(() => io.latest(TOPIC.actuatorState)?.tilt === cmd && io.age(TOPIC.actuatorState) < 4000, 3500);
        await io.sleep(1500);                       // let the plane stop swinging
        const s = await io.collect(TOPIC.vibration, 2500);
        meas.push({
          cmd, echoed,
          tx: mean(s.map((m) => tiltAbout(m, "x"))), ty: mean(s.map((m) => tiltAbout(m, "y"))),
          piTilt: mean(s.map((m) => m.tilt_deg)),
        });
      }
      io.send({ tilt: Number.isFinite(init) ? init : 0 });
      io.say("");
      const j = judgeServo(meas);
      const echo = meas.map((m) => `${m.cmd}°:${m.echoed ? "ack" : "NO ack"}`).join(" ");
      if (!j.echoAll) return fail(`ESP32 did not acknowledge every tilt command (${echo})`);
      if (!j.movedOk) return fail(`acknowledged, but the MPU6050 saw only ${f1(j.moved)}° of movement for a 24° swing — servo unpowered/stuck, horn slipping, or the MPU6050 is not on the plane`);
      const calib = j.calibrated
        ? `Pi tilt_deg already tracks the servo (mean error ${f1(j.errNow)}°)`
        : `Pi tilt_deg is off by ${f1(j.errNow)}° — put in the Pi's .env: MPU_TILT_AXIS=${j.axis} MPU_TILT_SIGN=${j.sign} MPU_TILT_OFFSET_DEG=${f1(j.offset)}`;
      const ratioOk = j.ratio > 0.7 && j.ratio < 1.4;
      return (ratioOk && j.calibrated ? pass : warn)(`${echo} · plane swung ${f1(j.moved)}° for 24° (${Math.round(j.ratio * 100)}%)${ratioOk ? "" : " — not 1:1: check linkage/horn"} · ${calib}`);
    },

    /** Light ring: acknowledges AND the camera sees the scene get brighter. */
    async ring() {
      const blocked = needNode(); if (blocked) return blocked;
      const init = io.latest(TOPIC.actuatorState);
      io.say("Light ring off…");
      io.send({ light: { on: false } });
      await io.until(() => io.latest(TOPIC.actuatorState)?.light_on === false, 3000);
      await io.sleep(1800);
      const off = await avgLuma(1500);
      io.say("Light ring on…");
      io.send({ light: { on: true, brightness: 100 } });
      const echoed = await io.until(() => io.latest(TOPIC.actuatorState)?.light_on === true, 3500);
      await io.sleep(2200);
      const on = await avgLuma(1500);
      io.send({ light: { on: !!init?.light_on, brightness: init?.brightness ?? 120 } });
      io.say("");
      if (!echoed) return fail("ESP32 did not acknowledge the light command");
      const d = on - off;
      const line = `scene brightness ${f1(off)} → ${f1(on)} (Δ ${f1(d)})`;
      return d >= 3 ? pass(line) : warn(`${line} — no clear change: ring unpowered/unplugged, facing away, or auto-exposure compensating`);
    },

    /** Status LED: acknowledged by the board, then confirmed by the admin's eyes. */
    async led() {
      const blocked = needNode(); if (blocked) return blocked;
      const init = io.latest(TOPIC.actuatorState);
      const seq = [];
      for (const colour of ["red", "green", "off"]) {
        io.say(`LED: ${colour}…`);
        io.send({ led: colour, manual: true });
        seq.push(`${colour}:${(await io.until(() => io.latest(TOPIC.actuatorState)?.led === colour, 3000)) ? "ack" : "NO ack"}`);
        await io.sleep(1200);
      }
      io.send({ led: init?.led || "off", manual: !!init?.led_manual });
      io.say("");
      if (seq.some((s) => s.endsWith("NO ack"))) return fail(`ESP32 did not acknowledge (${seq.join(" ")})`);
      const saw = await io.confirm("led");
      return saw ? pass(`${seq.join(" ")} · admin confirmed red → green → off`) : fail(`${seq.join(" ")} · admin did NOT see it — HW-480 wiring, resistors, or red/green pins swapped`);
    },

    /** Real end-to-end: tilt sweep + light + camera + QR decode, nothing saved. */
    async qr() {
      io.say("Test scan: sweeping the camera and looking for a QR code — nothing is saved…");
      const before = (await piStatus()).body?.last_scan?.at ?? 0;
      let r;
      try { r = await io.http("/api/trigger?test=1", { method: "POST" }); } catch (e) { io.say(""); return fail(`gateway unreachable (${e.message})`); }
      if (r.status === 409) { io.say(""); return warn("a scan is already running — try again in a few seconds"); }
      if (r.status !== 200) { io.say(""); return fail(`trigger refused: HTTP ${r.status}`); }
      let done = null; const end = Date.now() + 70000;
      while (Date.now() < end && !done) {
        await io.sleep(2000);
        const ls = (await piStatus()).body?.last_scan;
        if (ls && ls.at > before) done = ls;
      }
      io.say("");
      if (!done) return fail("no scan result within 70 s");
      if (done.outcome === "error") return fail(`the scan crashed — see journalctl -u book-checkin-gateway`);
      const line = `${done.duration_s}s · last tilt ${done.tilt_cmd}° (MPU6050 ${f1(done.tilt_measured)}°)`;
      return done.bookid
        ? pass(`decoded ${done.bookid} at tilt ${done.tilt_cmd}° via ${done.qr_variant} · ${line}`)
        : warn(`sweep ran OK but no QR code was found (${done.qr_reason}) — put a card in view to prove decoding · ${line}`);
    },

    /** PIR: does it fire, and how long does it HOLD? (the "too sensitive" numbers) */
    async pir() {
      const blocked = needNode(); if (blocked) return blocked;
      const isHigh = () => io.latest(TOPIC.presence)?.present === true;
      io.say("Step away from the PIR and keep still…");
      const calm = await io.until(() => io.latest(TOPIC.presence)?.present === false, 15000);
      if (!calm) { io.say(""); return warn("PIR reads HIGH even with nobody moving — too sensitive (turn the sensitivity pot counter-clockwise, aim it away from windows/people) or still warming up (needs ~60 s after power-up)"); }
      io.say("Now wave your hand in front of the PIR…");
      const t0 = Date.now();
      const fired = await io.until(isHigh, 20000);
      if (!fired) { io.say(""); return fail("no detection in 20 s — PIR unpowered, wrong pin, or sensitivity turned right down"); }
      const latency = (Date.now() - t0) / 1000, t1 = Date.now();
      io.say("Detected. Now stay completely still — measuring how long it holds…");
      const released = await io.until(() => !isHigh(), 70000);
      io.say("");
      const hold = (Date.now() - t1) / 1000;
      if (!released) return warn(`fired after ${f1(latency)}s but stayed HIGH for over 70 s — time-delay pot at maximum or retrigger mode: turn it fully counter-clockwise`);
      return hold > 15
        ? warn(`fired after ${f1(latency)}s but held HIGH for ${f1(hold)} s after the last movement — turn the time-delay pot counter-clockwise (aim for ≈3–5 s)`)
        : pass(`fired after ${f1(latency)}s, released ${f1(hold)} s after movement stopped`);
    },

    /** LDR: raw value responds when the admin covers it. */
    async ldr() {
      if (!nodeAlive()) return fail("the ESP32 is not online — run the ESP32 test first");
      io.say("Reading the light sensor…");
      const base = median((await io.collect(TOPIC.light, 4500)).map((p) => p.raw).filter(Number.isFinite));
      if (!Number.isFinite(base)) { io.say(""); return fail("no node/light readings"); }
      if (base <= 5 || base >= 4090) { io.say(""); return warn(`raw ${base} is stuck at an extreme — LDR or divider unplugged/shorted`); }
      io.say("Now cover the light sensor with your hand…");
      const changed = await io.until(() => { const r = io.latest(TOPIC.light)?.raw; return Number.isFinite(r) && Math.abs(r - base) > 0.35 * Math.max(base, 200); }, 20000);
      const now = io.latest(TOPIC.light)?.raw;
      io.say("");
      return changed ? pass(`raw ${base} → ${now} when covered`) : fail(`raw stayed at ${now} (was ${base}) — LDR not in the divider, or the wrong ADC pin`);
    },

    /** MPU6050: gravity sane, and a tap shows up as vibration. */
    async mpu() {
      const v = io.latest(TOPIC.vibration);
      if (!v || io.age(TOPIC.vibration) > 5000) return fail("no fresh gateway/vibration — MPU6050 not detected (I2C wiring) or the gateway is down");
      const g = Math.hypot(v.ax, v.ay, v.az);
      if (g < 0.85 || g > 1.15) return warn(`|a| = ${f1(g)} g at rest (should be ≈1.0) — bad reading or the box is moving`);
      io.say("Now tap or shake the box…");
      const hit = await io.until(() => (io.latest(TOPIC.vibration)?.vibration ?? 0) > 0.15, 15000);
      const peak = io.latest(TOPIC.vibration)?.vibration;
      io.say("");
      return hit ? pass(`|a| ${g.toFixed(2)} g at rest · tap registered (vibration ${f1(peak)} g)`) : warn(`|a| ${g.toFixed(2)} g at rest, but no tap above 0.15 g within 15 s (1 reading/s can miss a quick knock — shake for a second)`);
    },
  };
}
