/* DEMO MODE ONLY. Stands in for ./mqtt.js: no broker, just plausible
 * readings ticking on the same topics so the live tiles move. Actuator
 * commands from the Admin tab are "applied" to a fake ESP32 here, and the
 * fake MPU6050 tilt eases toward the commanded angle, so the commanded-vs-
 * measured comparison behaves like the real rig. */
import { useEffect, useState } from "react";

export const TOPICS = {
  light: "bookcheckin/node/light",
  presence: "bookcheckin/node/presence",
  thickness: "bookcheckin/gateway/thickness",
  vibration: "bookcheckin/gateway/vibration",
  vision: "bookcheckin/vision/result",
  actuator: "bookcheckin/actuator/cmd",
  actuatorState: "bookcheckin/node/actuator_state",
};

export const TILT_MIN = -30;
export const TILT_MAX = 30;

export function getClient() {
  return { publish() {}, subscribe() {}, on() {}, off() {}, connected: true };
}

const node = { tilt: 0, light_on: false, brightness: 120, led: "off" };
let measuredTilt = 0;

export function publishActuator(cmd) {
  if (typeof cmd.tilt === "number") node.tilt = Math.min(TILT_MAX, Math.max(TILT_MIN, Math.round(cmd.tilt)));
  if (cmd.light) {
    if (typeof cmd.light.on === "boolean") node.light_on = cmd.light.on;
    if (typeof cmd.light.brightness === "number") node.brightness = Math.min(255, Math.max(0, Math.round(cmd.light.brightness)));
  }
  if (cmd.led) node.led = cmd.led;
  window.dispatchEvent(new CustomEvent("demo:actuator"));
}

const r = (a, b) => a + Math.random() * (b - a);

export function useLiveTelemetry() {
  const [state, setState] = useState({});
  useEffect(() => {
    let present = false;
    const tick = () => {
      const ts = Date.now() / 1000;
      if (Math.random() < 0.15) present = !present;
      const range = present ? r(268, 274) : r(298, 302);
      measuredTilt += (node.tilt - measuredTilt) * 0.6;
      const tilt = measuredTilt + r(-0.8, 0.8);
      const rad = (tilt * Math.PI) / 180;
      const ax = Math.sin(rad) + r(-0.02, 0.02), ay = r(-0.03, 0.03), az = Math.cos(rad) + r(-0.02, 0.02);
      setState({
        [TOPICS.light]: { lux: r(310, 340), ts },
        [TOPICS.presence]: { present, ts },
        [TOPICS.thickness]: { mm: range, thickness_mm: Math.max(0, 300 - range), ts },
        [TOPICS.vibration]: { ax, ay, az, vibration: Math.abs(Math.hypot(ax, ay, az) - 1) + r(0, 0.02), tilt_deg: tilt, ts },
        [TOPICS.actuatorState]: { ...node, ts },
      });
    };
    tick();
    const t = setInterval(tick, 900);
    window.addEventListener("demo:actuator", tick);
    return () => { clearInterval(t); window.removeEventListener("demo:actuator", tick); };
  }, []);
  return { state, connected: true };
}
