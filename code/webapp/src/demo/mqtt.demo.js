/* DEMO MODE ONLY. Stands in for ./mqtt.js: no broker, just plausible
 * readings ticking on the same topics so the live tiles move. */
import { useEffect, useState } from "react";

export const TOPICS = {
  light: "bookcheckin/node/light",
  presence: "bookcheckin/node/presence",
  thickness: "bookcheckin/gateway/thickness",
  vibration: "bookcheckin/gateway/vibration",
  vision: "bookcheckin/vision/result",
  actuator: "bookcheckin/actuator/cmd",
};

export function getClient() {
  return { publish() {}, subscribe() {}, on() {}, off() {}, connected: true };
}

/** No broker in demo mode: announce the gate instead so the UI can show it. */
export function publishGateOpen() {
  window.dispatchEvent(new CustomEvent("demo:gate"));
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
      const ax = r(-0.03, 0.03), ay = r(-0.03, 0.03), az = r(0.97, 1.02);
      setState({
        [TOPICS.light]: { lux: r(310, 340), ts },
        [TOPICS.presence]: { present, ts },
        [TOPICS.thickness]: { mm: range, thickness_mm: Math.max(0, 300 - range), ts },
        [TOPICS.vibration]: { ax, ay, az, vibration: Math.abs(Math.hypot(ax, ay, az) - 1) + r(0, 0.02), ts },
      });
    };
    tick();
    const t = setInterval(tick, 1800);
    return () => clearInterval(t);
  }, []);
  return { state, connected: true };
}
