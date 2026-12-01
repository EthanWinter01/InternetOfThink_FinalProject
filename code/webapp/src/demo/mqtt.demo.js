/* DEMO MODE ONLY. Stands in for ./mqtt.js: no broker, just plausible
 * readings ticking on the same topics so the live tiles move. Actuator
 * commands from the Admin tab are "applied" to a fake ESP32 here, and the
 * fake MPU6050 tilt eases toward the commanded angle, so the commanded-vs-
 * measured comparison behaves like the real rig. The system lock and test
 * report live in memory. */
import { useEffect, useState } from "react";

export const TOPICS = {
  light: "bookcheckin/node/light",
  presence: "bookcheckin/node/presence",
  thickness: "bookcheckin/gateway/thickness",
  vibration: "bookcheckin/gateway/vibration",
  vision: "bookcheckin/vision/result",
  actuator: "bookcheckin/actuator/cmd",
  actuatorState: "bookcheckin/node/actuator_state",
  nodeStatus: "bookcheckin/node/status",
  lock: "bookcheckin/system/lock",
  settings: "bookcheckin/system/settings",
  testReport: "bookcheckin/system/test_report",
};

export const TILT_MIN = -30;
export const TILT_MAX = 30;
export const PIR_WINDOW_MIN_MIN = 1;
export const PIR_WINDOW_MAX_MIN = 10;
export const PIR_WINDOW_DEFAULT_MIN = 5;

// The demo's "Pi": the PIR window the admin picked, and a person seen 40 s ago.
let settingsInfo = { pir_window_s: PIR_WINDOW_DEFAULT_MIN * 60 };
export function publishSettings(settings) {
  settingsInfo = { ...settingsInfo, ...settings };
  window.dispatchEvent(new CustomEvent("demo:settings"));
}
export function useSettings() {
  const [s, setS] = useState(settingsInfo);
  useEffect(() => {
    const on = () => setS({ ...settingsInfo });
    window.addEventListener("demo:settings", on);
    return () => window.removeEventListener("demo:settings", on);
  }, []);
  return s;
}

export function getClient() {
  return { publish() {}, subscribe() {}, on() {}, off() {}, connected: true };
}

const node = { tilt: 0, light_on: false, brightness: 120 };
let measuredTilt = 0;
let lockInfo = { locked: false };
let lastReport = null;

export function publishActuator(cmd) {
  if (typeof cmd.tilt === "number") node.tilt = Math.min(TILT_MAX, Math.max(TILT_MIN, Math.round(cmd.tilt)));
  if (cmd.light) {
    if (typeof cmd.light.on === "boolean") node.light_on = cmd.light.on;
    if (typeof cmd.light.brightness === "number") node.brightness = Math.min(255, Math.max(0, Math.round(cmd.light.brightness)));
  }
  window.dispatchEvent(new CustomEvent("demo:actuator"));
}

export function publishLock(locked, minutes = 30, reason = "component testing") {
  const now = Date.now() / 1000;
  lockInfo = { locked, reason, by: "admin", ts: now, expires_at: locked ? now + minutes * 60 : 0 };
  window.dispatchEvent(new CustomEvent("demo:lock"));
}

// ?lock=1 starts the demo already locked — for screenshots and recording the video.
try {
  if (new URLSearchParams(window.location.search).get("lock") === "1") {
    const now = Date.now() / 1000;
    lockInfo = { locked: true, reason: "component testing", by: "admin", ts: now, expires_at: now + 1800 };
  }
} catch { /* no window (build-time) */ }

export function publishTestReport(report) {
  lastReport = { ...report, ts: Date.now() / 1000 };
  window.__demoTestReport = lastReport;
}

export function useSystemLock() {
  const [info, setInfo] = useState(lockInfo);
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    const on = () => { setInfo({ ...lockInfo }); setNow(Date.now() / 1000); };
    window.addEventListener("demo:lock", on);
    const tick = setInterval(() => setNow(Date.now() / 1000), 10000);
    return () => { window.removeEventListener("demo:lock", on); clearInterval(tick); };
  }, []);
  const secondsLeft = info?.locked ? Math.max(0, Math.round((info.expires_at || 0) - now)) : 0;
  return { locked: secondsLeft > 0, info, secondsLeft };
}

const r = (a, b) => a + Math.random() * (b - a);
const t0 = Date.now();

export function useLiveTelemetry() {
  const [state, setState] = useState({});
  useEffect(() => {
    let present = false;
    const tick = () => {
      const ts = Date.now() / 1000, __t = Date.now();
      if (Math.random() < 0.15) present = !present;
      const range = present ? r(268, 274) : r(298, 302);
      measuredTilt += (node.tilt - measuredTilt) * 0.6;
      const tilt = measuredTilt + r(-0.8, 0.8);
      const rad = (tilt * Math.PI) / 180;
      const ax = Math.sin(rad) + r(-0.02, 0.02), ay = r(-0.03, 0.03), az = Math.cos(rad) + r(-0.02, 0.02);
      setState({
        [TOPICS.light]: { raw: Math.round(r(1500, 1600)), lux: r(310, 340), ts, __t },
        [TOPICS.presence]: { present, ts, __t },
        [TOPICS.thickness]: { mm: range, thickness_mm: Math.max(0, 300 - range), filtered_mm: range, baseline_mm: 300, calibrated: true, state: present ? "present" : "empty",
          pir: { window_s: settingsInfo.pir_window_s, present, last_arrival_age_s: 40, allows: 40 <= settingsInfo.pir_window_s }, ts, __t },
        [TOPICS.vibration]: { ax, ay, az, vibration: Math.abs(Math.hypot(ax, ay, az) - 1) + r(0, 0.02), tilt_deg: tilt, ts, __t },
        [TOPICS.actuatorState]: { ...node, ts, __t },
        [TOPICS.nodeStatus]: { fw: "demo", uptime_s: Math.round((Date.now() - t0) / 1000), rssi: -58, ssid: "demo", ip: "10.0.0.2", broker: "10.0.0.1", reset: "poweron", mqtt_connects: 1, mqtt_fails: 0, __t },
      });
    };
    tick();
    const t = setInterval(tick, 900);
    window.addEventListener("demo:actuator", tick);
    return () => { clearInterval(t); window.removeEventListener("demo:actuator", tick); };
  }, []);
  return { state, connected: true };
}
