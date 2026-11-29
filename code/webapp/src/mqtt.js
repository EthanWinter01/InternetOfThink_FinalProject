/* MQTT straight from the browser, over Mosquitto's WebSocket listener.
 *
 * Browsers can't open a raw TCP socket, so port 1883 is unreachable from
 * here -- this needs the `listener 9001 / protocol websockets` block in
 * mosquitto.conf (see code/README.md).
 *
 * Two jobs:
 *   publishGateOpen()  after a return is COMMITTED, never before
 *   useLiveTelemetry() live sensor tiles, straight off the broker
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
};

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

/** The ESP32 self-closes the latch after 2s, so there is no "closed"
 *  command to send -- and no way for a stray close to slam a gate that is
 *  mid-open for a different return. QoS 1: losing this message would mean
 *  a patron standing at a locked bin holding a book the DB says is back. */
export function publishGateOpen() {
  getClient().publish(
    TOPICS.actuator,
    JSON.stringify({ gate: "open", ts: Date.now() / 1000 }),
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
