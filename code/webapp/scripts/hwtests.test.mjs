/* Unit tests for src/lib/hwtests.js against a simulated rig.
 *   node --test scripts/hwtests.test.mjs        (from code/webapp)
 * Proves the Admin tab's component tests tell the difference between a rig that
 * works and each way it can fail — no hardware needed. */
import test from "node:test";
import assert from "node:assert/strict";
import { createTests, judgeServo, tiltAbout, TOPIC, TESTS } from "../src/lib/hwtests.js";

/** A fake ESP32 + MPU6050 + camera + HC-SR04 + PIR, reacting to commands. */
function rig(opts = {}) {
  const w = {
    tilt: 0, light_on: false, led: "off", presence: false, ldr: 2000,
    mpuSign: 1, mpuOffset: 0, mpuMoves: true, ack: true, piSign: 1, piOffset: 0, axis: "x",
    sonar: [363, 363, 364, 363], piStatus: { ok: true }, vib: 0.02,
    lumaOff: 120, lumaOn: 150, esp: true, fw: true,
    ...opts,
  };
  const mpuAngle = () => (w.mpuMoves ? w.mpuSign * w.tilt + w.mpuOffset : w.mpuOffset);
  const accel = () => { const a = (mpuAngle() * Math.PI) / 180; return w.axis === "x" ? { ax: Math.sin(a), ay: 0, az: Math.cos(a) } : { ax: 0, ay: Math.sin(a), az: Math.cos(a) }; };
  // The Pi computes tilt_deg from ITS configured axis (default x), not from whichever axis the MPU really responds on.
  const vibPayload = () => { const a = accel(); return { ...a, vibration: w.vib, tilt_deg: w.piSign * tiltAbout(a, w.piAxis || "x") + w.piOffset }; };
  const said = [];
  const io = {
    latest(topic) {
      switch (topic) {
        case TOPIC.actuatorState: return w.esp ? { tilt: w.tilt, light_on: w.light_on, led: w.led, brightness: 100 } : undefined;
        case TOPIC.vibration: return vibPayload();
        case TOPIC.presence: return w.esp ? { present: w.presence } : undefined;
        case TOPIC.light: return w.esp ? { raw: w.ldr } : undefined;
        case TOPIC.nodeStatus: return w.esp && w.fw ? { fw: "t", ip: "1.2.3.4", ssid: "x", rssi: -55, uptime_s: 99, reset: "poweron", mqtt_connects: 1 } : undefined;
        default: return undefined;
      }
    },
    age(topic) { return this.latest(topic) ? 100 : Infinity; },
    async until(fn) { return !!fn(); },
    async collect(topic) {
      if (topic === TOPIC.vibration) return [vibPayload(), vibPayload(), vibPayload()];
      if (topic === TOPIC.thickness) return w.sonar.map((mm) => ({ mm }));
      if (topic === TOPIC.light) return [{ raw: w.ldr }, { raw: w.ldr }];
      return [];
    },
    send(cmd) {
      if (!w.ack) return;
      if (cmd.tilt !== undefined) w.tilt = cmd.tilt;
      if (cmd.light) w.light_on = cmd.light.on;
      if (cmd.led) w.led = cmd.led;
    },
    async http(path) {
      if (path.startsWith("/api/status")) return { status: 200, body: { camera: { has_frame: true, mean_luma: w.light_on ? w.lumaOn : w.lumaOff, shape: [720, 1280] }, parts: { camera: { state: "ok", age_s: 0.1 }, mpu: { state: "ok" }, hcsr04: { state: "ok" } }, mqtt_connected: true, supabase_configured: true, locked: true, uptime_s: 50, counts: {}, last_scan: null, ...w.piStatus } };
      return { status: 404, body: null };
    },
    say(m) {
      said.push(m);
      if (m.includes("wave")) w.presence = true;
      if (m.includes("Step away")) w.presence = false;
      if (m.startsWith("Detected")) w.presence = false;     // the PIR lets go once the hand stops
      if (m.includes("cover")) w.ldr = 400;
    },
    async confirm() { return w.confirm ?? true; },
    async sleep() {},
  };
  return { w, io, tests: createTests(io), said };
}

test("tiltAbout reads the right axis", () => {
  const a = (20 * Math.PI) / 180;
  assert.ok(Math.abs(tiltAbout({ ax: Math.sin(a), ay: 0, az: Math.cos(a) }, "x") - 20) < 1e-9);
  assert.ok(Math.abs(tiltAbout({ ax: 0, ay: Math.sin(a), az: Math.cos(a) }, "y") - 20) < 1e-9);
});

test("TESTS metadata: everything that moves hardware or could trigger a scan needs the lock", () => {
  for (const id of ["servo", "ring", "led", "qr", "pir"]) assert.equal(TESTS.find((t) => t.id === id).needsLock, true, id);
});

test("servo: a healthy, calibrated rig passes", async () => {
  const { tests } = rig();
  const r = await tests.servo();
  assert.equal(r.status, "pass", r.detail);
});

test("servo: MPU mounted inverted + offset -> warns with the exact fix", async () => {
  const { tests } = rig({ mpuSign: -1, mpuOffset: 25 });   // Pi still uses sign +1, offset 0
  const r = await tests.servo();
  assert.equal(r.status, "warn", r.detail);
  assert.match(r.detail, /MPU_TILT_SIGN=-1/);
  assert.match(r.detail, /MPU_TILT_OFFSET_DEG=25\.0/);
  assert.match(r.detail, /MPU_TILT_AXIS=x/);
});

test("servo: MPU on the other axis -> suggests axis y", async () => {
  const { tests } = rig({ axis: "y" });
  const r = await tests.servo();
  assert.match(r.detail, /MPU_TILT_AXIS=y/);
});

test("servo: acknowledges but the plane does not move -> fail", async () => {
  const { tests } = rig({ mpuMoves: false });
  const r = await tests.servo();
  assert.equal(r.status, "fail");
  assert.match(r.detail, /MPU6050 saw only/);
});

test("servo: ESP32 never acknowledges -> fail", async () => {
  const { tests } = rig({ ack: false });
  const r = await tests.servo();
  assert.equal(r.status, "fail");
  assert.match(r.detail, /did not acknowledge/);
});

test("servo: refuses politely when the ESP32 is offline", async () => {
  const { tests } = rig({ esp: false });
  const r = await tests.servo();
  assert.equal(r.status, "fail");
  assert.match(r.detail, /not online/);
});

test("servo: restores the starting tilt afterwards", async () => {
  const { tests, w } = rig({ tilt: 7 });
  await tests.servo();
  assert.equal(w.tilt, 7);
});

test("judgeServo: calibrated rig has no suggestion needed", () => {
  const meas = [0, 12, -12, 0].map((cmd) => ({ cmd, echoed: true, tx: cmd, ty: 0, piTilt: cmd }));
  const j = judgeServo(meas);
  assert.equal(j.movedOk, true); assert.equal(j.calibrated, true); assert.equal(j.axis, "x"); assert.equal(j.sign, 1);
});

test("sonar: steady readings pass", async () => {
  const r = await rig().tests.sonar();
  assert.equal(r.status, "pass");
  assert.match(r.detail, /median 363\.0/);
});

test("sonar: a reading far from the calibrated empty plate warns to recalibrate", async () => {
  const { io, tests } = rig({ sonar: [313, 313, 314, 313] });     // a 50 mm book sits on the plate
  const orig = io.latest; io.latest = (t) => (t === TOPIC.thickness ? { baseline_mm: 363 } : orig.call(io, t));
  const r = await tests.sonar();
  assert.equal(r.status, "warn");
  assert.match(r.detail, /Calibrate empty plate/);
});

test("sonar: readings that jump between near and far warn (the 'swiping' symptom)", async () => {
  const r = await rig({ sonar: [35, 35, 363, 35, 363, 36] }).tests.sonar();
  assert.equal(r.status, "warn");
  assert.match(r.detail, /JUMP/);
});

test("sonar: an object a few cm away dominating warns", async () => {
  const r = await rig({ sonar: [35, 35, 34, 35] }).tests.sonar();
  assert.equal(r.status, "warn");
  assert.match(r.detail, /away dominates/);
});

test("sonar: no valid readings fails", async () => {
  const r = await rig({ sonar: [] }).tests.sonar();
  assert.equal(r.status, "fail");
});

test("ring: acknowledged and brighter in the camera -> pass", async () => {
  const r = await rig().tests.ring();
  assert.equal(r.status, "pass", r.detail);
});

test("ring: acknowledged but the camera sees no change -> warn", async () => {
  const r = await rig({ lumaOn: 120, lumaOff: 120 }).tests.ring();
  assert.equal(r.status, "warn");
});

test("ring: no acknowledgement -> fail", async () => {
  const r = await rig({ ack: false }).tests.ring();
  assert.equal(r.status, "fail");
});

test("led: acknowledged and the admin saw it -> pass; admin did not -> fail", async () => {
  assert.equal((await rig().tests.led()).status, "pass");
  assert.equal((await rig({ confirm: false }).tests.led()).status, "fail");
});

test("pir: fires and releases -> pass; HIGH with nobody there -> warn", async () => {
  const ok = await rig().tests.pir();
  assert.equal(ok.status, "pass", ok.detail);
  // sticky-high PIR: say('Step away') cannot clear it
  const { tests, io, w } = rig();
  const orig = io.say; io.say = (m) => { orig(m); if (m.includes("Step away")) w.presence = true; };
  const sticky = await tests.pir();
  assert.equal(sticky.status, "warn");
  assert.match(sticky.detail, /too sensitive/);
});

test("ldr: changes when covered -> pass; stuck at an extreme -> warn", async () => {
  assert.equal((await rig().tests.ldr()).status, "pass");
  assert.equal((await rig({ ldr: 4095 }).tests.ldr()).status, "warn");
});

test("esp: online -> pass; old firmware -> warn; silent -> fail", async () => {
  assert.equal((await rig().tests.esp()).status, "pass");
  assert.equal((await rig({ fw: false }).tests.esp()).status, "warn");
  assert.equal((await rig({ esp: false }).tests.esp()).status, "fail");
});

test("pi: healthy -> pass; supabase missing -> warn; old gateway -> warn", async () => {
  assert.equal((await rig().tests.pi()).status, "pass");
  assert.equal((await rig({ piStatus: { supabase_configured: false } }).tests.pi()).status, "warn");
  const { io, tests } = rig(); io.http = async () => ({ status: 404, body: null });
  assert.equal((await tests.pi()).status, "warn");
});

test("camera: fresh frame passes; overexposed warns", async () => {
  assert.equal((await rig().tests.camera()).status, "pass");
  assert.equal((await rig({ lumaOff: 250 }).tests.camera()).status, "warn");
});
