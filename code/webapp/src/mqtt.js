/* MQTT straight from the browser, over Mosquitto's WebSocket listener.
 *
 * Browsers can't open a raw TCP socket, so port 1883 is unreachable from
 * here -- this needs the `listener 9001 / protocol websockets` block in
 * mosquitto.conf (see code/README.md).
 *
 * Two jobs:
 *   publishActuator()  Admin tab -> ESP32: camera tilt servo, light ring,
 *                      status LED (see raspberry/mqtt_topics.py)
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
 *    { tilt: -30..30 }                            camera servo angle, degrees (0 = level)
 *    { light: { on: bool, brightness: 0-255 } }   WS2812B ring on the camera plane
 *    { led: "red"|"green"|"off", manual: true }   status LED on top of the box
 *  QoS 1 so a click on the Admin tab isn't silently dropped. */
export function publishActuator(cmd) {
  getClient().publish(
    TOPICS.actuator,
    JSON.stringify({ ...cmd, ts: Date.now() / 1000 }),
    { qos: 1 }
  );
}

/** Latest payload per topic, for the dashboard's live tiles. Replaces the
 *  old 3-second polling loop -- readings now arrive as they're published. */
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
