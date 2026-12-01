/* MQTT straight from the browser, over Mosquitto's WebSocket listener.
 *
 * Browsers can't open a raw TCP socket, so port 1883 is unreachable from
 * here -- this needs the `listener 9001 / protocol websockets` block in
 * mosquitto.conf (see code/README.md).
 *
 * Two jobs:
 *   publishActuator()  Admin tab -> ESP32: camera tilt servo, light ring,
 *                      (see raspberry/mqtt_topics.py)
 *   useLiveTelemetry() live sensor tiles + actuator state, off the broker
 */
import mqtt from "mqtt";
import { useEffect, useState } from "react";

const WS_URL = import.meta.env.VITE_MQTT_WS_URL || "ws://127.0.0.1:9001";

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

/** Mechanical range of the MG90S camera tilt — the ESP32 clamps to this too. */
export const TILT_MIN = -30;
export const TILT_MAX = 30;

let client = null;

export function getClient() {
  if (client) return client;
  client = mqtt.connect(WS_URL, {
    reconnectPeriod: 3000,
    connectTimeout: 5000,
    clientId: `kiosk-web-${Math.random().toString(16).slice(2, 8)}`,
  });
  client.on("error", (err) => console.error("[mqtt]", err.message));
  return client;
}

/** Any subset of:
 *    { tilt: -30..30 }                            camera servo angle, degrees (0 = level); the
 *                                                 servo walks there in small steps, never one jump
 *    { light: { on: bool, brightness: 0-120 } }   WS2812B ring on the camera plane
 *  QoS 1 so a click on the Admin tab isn't silently dropped. */
export function publishActuator(cmd) {
  getClient().publish(
    TOPICS.actuator,
    JSON.stringify({ ...cmd, ts: Date.now() / 1000 }),
    { qos: 1 }
  );
}

/** The admin's "test mode" lock, RETAINED so every page and the Pi see it, even
 *  one that connects later. While it is on, the Pi ignores PIR triggers and
 *  refuses real scans, and the kiosk shows a maintenance screen.
 *  expires_at (epoch s) makes a forgotten lock release itself. */
export function publishLock(locked, minutes = 30, reason = "component testing") {
  const now = Date.now() / 1000;
  getClient().publish(
    TOPICS.lock,
    JSON.stringify({ locked, reason, by: "admin", ts: now, expires_at: locked ? now + minutes * 60 : 0 }),
    { qos: 1, retain: true }
  );
}

/** Scan rules the admin changes live, RETAINED so the Pi gets them after a restart.
 *    { pir_window_s: 60..600 }   how long after the PIR saw someone arrive a settled
 *                                book may still be scanned (the Pi clamps it to 1-10 min) */
export const PIR_WINDOW_MIN_MIN = 1;
export const PIR_WINDOW_MAX_MIN = 10;
export const PIR_WINDOW_DEFAULT_MIN = 5;

export function publishSettings(settings) {
  getClient().publish(TOPICS.settings, JSON.stringify({ ...settings, ts: Date.now() / 1000 }), { qos: 1, retain: true });
}

/** The retained scan rules, or null until they arrive (then the Pi's default applies). */
export function useSettings() {
  const [settings, setSettings] = useState(null);
  useEffect(() => {
    const c = getClient();
    const onConnect = () => c.subscribe(TOPICS.settings, { qos: 1 });
    const onMessage = (topic, buf) => {
      if (topic !== TOPICS.settings) return;
      try { setSettings(JSON.parse(buf.toString())); } catch { /* ignore a malformed message */ }
    };
    if (c.connected) onConnect();
    c.on("connect", onConnect);
    c.on("message", onMessage);
    return () => { c.off("connect", onConnect); c.off("message", onMessage); };
  }, []);
  return settings;
}

/** The last "Component tests" results, retained so they can be read from outside
 *  the browser (webapp/scripts/selftest.mjs prints them). */
export function publishTestReport(report) {
  getClient().publish(TOPICS.testReport, JSON.stringify({ ...report, ts: Date.now() / 1000 }), { qos: 1, retain: true });
}

/** { locked, info, secondsLeft }. Re-evaluated every 10 s so an expired lock
 *  clears on screen without another message arriving. */
export function useSystemLock() {
  const [info, setInfo] = useState(null);
  const [now, setNow] = useState(() => Date.now() / 1000);

  useEffect(() => {
    const c = getClient();
    const onConnect = () => c.subscribe(TOPICS.lock, { qos: 1 });
    const onMessage = (topic, buf) => {
      if (topic !== TOPICS.lock) return;
      try { setInfo(JSON.parse(buf.toString())); } catch { /* ignore a malformed lock */ }
    };
    if (c.connected) onConnect();
    c.on("connect", onConnect);
    c.on("message", onMessage);
    const tick = setInterval(() => setNow(Date.now() / 1000), 10000);
    return () => { c.off("connect", onConnect); c.off("message", onMessage); clearInterval(tick); };
  }, []);

  const secondsLeft = info?.locked ? Math.max(0, Math.round((info.expires_at || 0) - now)) : 0;
  return { locked: secondsLeft > 0, info, secondsLeft };
}

/** Latest payload per topic, for the dashboard's live tiles. Replaces the
 *  old 3-second polling loop -- readings now arrive as they're published.
 *  Every payload object also carries __t, the browser's receipt time (ms), so
 *  callers can tell a fresh reading from a stale one. */
export function useLiveTelemetry() {
  const [state, setState] = useState({});
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    const c = getClient();
    const watched = [
      TOPICS.light,
      TOPICS.presence,
      TOPICS.thickness,
      TOPICS.vibration,
      TOPICS.vision,
      TOPICS.actuatorState,
      TOPICS.nodeStatus,
    ];

    const onConnect = () => {
      setConnected(true);
      watched.forEach((t) => c.subscribe(t));
    };
    const onClose = () => setConnected(false);
    const onMessage = (topic, buf) => {
      let payload;
      try {
        payload = JSON.parse(buf.toString());
      } catch {
        return; // non-JSON on a topic we don't own; ignore rather than crash
      }
      if (payload && typeof payload === "object") payload.__t = Date.now();
      setState((prev) => ({ ...prev, [topic]: payload }));
    };

    if (c.connected) onConnect();
    c.on("connect", onConnect);
    c.on("close", onClose);
    c.on("message", onMessage);

    return () => {
      c.off("connect", onConnect);
      c.off("close", onClose);
      c.off("message", onMessage);
    };
  }, []);

  return { state, connected };
}
