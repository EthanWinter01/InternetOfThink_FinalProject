/* Unit tests for src/lib/hwtests.js against a simulated rig.
 *   node --test scripts/hwtests.test.mjs        (from code/webapp)
 * Proves the Admin tab's component tests tell the difference between a rig that
 * works and each way it can fail — no hardware needed. */
import test from "node:test";
import assert from "node:assert/strict";
import { createTests, judgeServo, tiltAbout, wrap180, TOPIC, TESTS } from "../src/lib/hwtests.js";

/** A fake ESP32 + MPU6050 + camera + HC-SR04 + PIR, reacting to commands. */
function rig(opts = {}) {
  const w = {
    tilt: 0, light_on: false, bright: 0, ldrReacts: true, presence: false, ldr: 2000,
    mpuSign: 1, mpuOffset: 0, mpuMoves: true, ack: true, piSign: 1, piOffset: 0, axis: "x",
    xyBase: -140, driftAcc: 0, driftPerMove: 0,
    sonar: [363, 363, 364, 363], piStatus: { ok: true }, vib: 0.02,
    lumaOff: 120, lumaOn: 150, esp: true, fw: true,
    ...opts,
  };
  const mpuAngle = () => (w.mpuMoves ? w.mpuSign * w.tilt : 0) + w.mpuOffset + w.driftAcc;
  const accel = () => {
    const rad = (d) => (d * Math.PI) / 180;
    if (w.axis === "xy") { const a = rad(w.xyBase + mpuAngle()); return { ax: Math.cos(a), ay: Math.sin(a), az: 0.08 }; }   // board on its side
    const a = rad(mpuAngle());
    return w.axis === "y" ? { ax: 0, ay: Math.sin(a), az: Math.cos(a) } : { ax: Math.sin(a), ay: 0, az: Math.cos(a) };
  };
  // The Pi computes tilt_deg from ITS configured plane (default xz), not from whichever plane the MPU really swings in.
  const vibPayload = () => { const a = accel(); return { ...a, vibration: w.vib, tilt_deg: wrap180(w.piSign * tiltAbout(a, w.piAxis || "xz") + w.piOffset) }; };
  // The LDR (raw falls as light rises) sees the ring: 7 counts per brightness step, like the real rig (~7/step measured).
  const ldrRaw = () => w.ldr - (w.ldrReacts && w.light_on ? w.bright * 7 : 0);
  const said = [];
  const io = {
    latest(topic) {
      switch (topic) {
        case TOPIC.actuatorState: return w.esp ? { tilt: w.tilt, light_on: w.light_on, brightness: w.bright } : undefined;
        case TOPIC.vibration: return vibPayload();
        case TOPIC.presence: return w.esp ? { present: w.presence } : undefined;
        case TOPIC.light: return w.esp ? { raw: ldrRaw() } : undefined;
        case TOPIC.nodeStatus: return w.esp && w.fw ? { fw: "t", ip: "1.2.3.4", ssid: "x", rssi: -55, uptime_s: 99, reset: "poweron", mqtt_connects: 1 } : undefined;
        default: return undefined;
      }
    },
    age(topic) { return this.latest(topic) ? 100 : Infinity; },
    async until(fn) { return !!fn(); },
    async collect(topic) {
      if (topic === TOPIC.vibration) return [vibPayload(), vibPayload(), vibPayload()];
      if (topic === TOPIC.thickness) return w.sonar.map((mm) => ({ mm }));
      if (topic === TOPIC.light) return [{ raw: ldrRaw() }, { raw: ldrRaw() }];
      return [];
    },
    send(cmd) {
      if (!w.ack) return;
      if (cmd.tilt !== undefined) { w.tilt = cmd.tilt; w.driftAcc += w.driftPerMove; }   // slack: each move leaves it a little off
      if (cmd.light) { w.light_on = cmd.light.on; if (cmd.light.brightness !== undefined) w.bright = cmd.light.brightness; }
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
  for (const id of ["servo", "ring", "qr", "pir"]) assert.equal(TESTS.find((t) => t.id === id).needsLock, true, id);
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
  assert.match(r.detail, /MPU_TILT_AXIS=xz/);
});

test("servo: MPU swinging in the other plane -> suggests yz", async () => {
  const { tests } = rig({ axis: "y" });
  const r = await tests.servo();
  assert.match(r.detail, /MPU_TILT_AXIS=yz/);
});

test("servo: MPU mounted on its side (gravity in the x-y plane, like the real rig) -> suggests xy and the offset", async () => {
  const { tests } = rig({ axis: "xy" });
  const r = await tests.servo();
  assert.equal(r.status, "warn", r.detail);
  assert.match(r.detail, /MPU_TILT_AXIS=xy/);
  assert.match(r.detail, /MPU_TILT_SIGN=1/);
  assert.match(r.detail, /MPU_TILT_OFFSET_DEG=140\.0/);
});

test("servo: once the Pi is configured for that plane the same rig passes", async () => {
  const { tests } = rig({ axis: "xy", piAxis: "xy", piOffset: 140 });
  const r = await tests.servo();
  assert.equal(r.status, "pass", r.detail);
});

test("servo: a plane with slack that does not come back to the same place -> warns about it", async () => {
  const { tests } = rig({ driftPerMove: 6 });
  const r = await tests.servo();
  assert.equal(r.status, "warn", r.detail);
  assert.match(r.detail, /does NOT return to the same place/);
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

test("servo: leaves the plane level afterwards, even if it started mid-sweep", async () => {
  const { tests, w } = rig({ tilt: 27 });          // e.g. caught during a scan's sweep
  await tests.servo();
  assert.equal(w.tilt, 0);
});

test("ring: leaves the ring OFF afterwards, even if it started on (a scan was running)", async () => {
  const { tests, w } = rig({ light_on: true });
  await tests.ring();
  assert.equal(w.light_on, false);
});

test("judgeServo: calibrated rig has no suggestion needed", () => {
  const meas = [0, 12, -12, 0].map((cmd) => ({ cmd, echoed: true, t: { xz: cmd, yz: 0, xy: 0 }, piTilt: cmd }));
  const j = judgeServo(meas);
  assert.equal(j.movedOk, true); assert.equal(j.calibrated, true); assert.equal(j.axis, "xz"); assert.equal(j.sign, 1);
  assert.equal(j.returnErr, 0);
});

test("judgeServo: angles straddling ±180 are handled", () => {
  const raw = (cmd) => wrap180(178 + cmd);          // 178, 190->-170, 166, 178
  const meas = [0, 12, -12, 0].map((cmd) => ({ cmd, echoed: true, t: { xz: 0, yz: 0, xy: raw(cmd) }, piTilt: cmd }));
  const j = judgeServo(meas);
  assert.equal(j.axis, "xy"); assert.ok(Math.abs(j.moved - 24) < 1e-9, `moved ${j.moved}`);
  assert.ok(Math.abs(j.offset - wrap180(-178)) < 1e-9);
});

test("wrap180", () => {
  assert.equal(wrap180(190), -170); assert.equal(wrap180(-190), 170); assert.equal(wrap180(0), 0); assert.equal(wrap180(360), 0);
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

test("ring: lights up, and every brightness step is brighter -> pass", async () => {
  const r = await rig().tests.ring();
  assert.equal(r.status, "pass", r.detail);
  assert.match(r.detail, /brightness scale works/);
});

test("ring: lights up but dim and bright look alike -> the scale does nothing -> warn", async () => {
  const { w, io, tests } = rig();
  const orig = io.send; io.send = (cmd) => orig.call(io, cmd.light ? { light: { ...cmd.light, brightness: cmd.light.on ? 100 : 0 } } : cmd);   // ESP32 ignores the level
  const r = await tests.ring();
  assert.equal(r.status, "warn", r.detail);
  assert.match(r.detail, /brightness scale is not doing anything/);
});

test("ring: neither LDR nor camera sees any change -> warn", async () => {
  const r = await rig({ ldrReacts: false, lumaOn: 120, lumaOff: 120 }).tests.ring();
  assert.equal(r.status, "warn", r.detail);
  assert.match(r.detail, /no clear change/);
});

test("ring: the camera sees it but the LDR cannot -> says the scale could not be verified", async () => {
  const r = await rig({ ldrReacts: false }).tests.ring();       // camera luma still jumps 120 -> 150
  assert.equal(r.status, "warn", r.detail);
  assert.match(r.detail, /could not be verified/);
});

test("ring: no acknowledgement -> fail", async () => {
  const r = await rig({ ack: false }).tests.ring();
  assert.equal(r.status, "fail");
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
