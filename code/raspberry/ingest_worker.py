"""Separate process: subscribes to all 7 topics and is the only thing that
writes telemetry into InfluxDB (requirement #12). Keeping this out of
gateway_app.py means the gateway doesn't block on a slow/unreachable
Influx instance.

It also mirrors a DOWNSAMPLED copy of the same readings into Supabase.
That is not duplicate storage for its own sake: the dashboard is a plain
browser app with no backend, and InfluxDB 2.x OSS serves no CORS headers,
so a page cannot query it directly. Influx keeps the full-rate history;
Supabase keeps one point per metric every TELEMETRY_EVERY_S for the charts.
"""
from __future__ import annotations
import logging
import time

import mqtt_topics
from mqtt_client import BookCheckinMQTT
from db.influx_writer import write_point
from db import supabase_rest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("ingest_worker")

# One chart point per metric per this many seconds. The sensors publish at
# 1 Hz, which is far more than a 24h chart can show and would bloat the
# display cache for no visible benefit.
TELEMETRY_EVERY_S = 10.0
PRUNE_EVERY_S = 3600.0

_last_sent: dict[str, float] = {}


def _chart(metric: str, value) -> None:
    """Forward to Supabase at most once per TELEMETRY_EVERY_S per metric."""
    if value is None:
        return
    now = time.monotonic()
    if now - _last_sent.get(metric, 0.0) < TELEMETRY_EVERY_S:
        return
    _last_sent[metric] = now
    try:
        supabase_rest.insert_telemetry([{"metric": metric, "value": float(value)}])
    except Exception:
        # A chart point is never worth interrupting ingestion for — Influx
        # already has the authoritative copy of this reading.
        log.warning("telemetry -> Supabase failed for %s (Influx copy is unaffected)", metric)


def on_light(payload):
    write_point("node_light", {"lux": payload.get("lux")}, tags={"source": "esp32"})
    _chart("lux", payload.get("lux"))


def on_presence(payload):
    write_point("node_presence", {"present": int(bool(payload.get("present")))}, tags={"source": "esp32"})


def on_thickness(payload):
    write_point("gateway_thickness", {"mm": payload.get("mm")}, tags={"source": "pi"})
    _chart("distance_mm", payload.get("mm"))
    _chart("thickness_mm", payload.get("thickness_mm"))


def on_vibration(payload):
    write_point(
        "gateway_vibration",
        {
            "vibration": payload.get("vibration"),
            "ax": payload.get("ax"), "ay": payload.get("ay"), "az": payload.get("az"),
            "tilt_deg": payload.get("tilt_deg"),
        },
        tags={"source": "pi"},
    )
    _chart("vibration", payload.get("vibration"))
    _chart("tilt_deg", payload.get("tilt_deg"))


def on_vision_result(payload):
    # outcome is a tag, not a field: it's low-cardinality and it's what the
    # 9.1 numbers get grouped by (QR decode rate = known+unknown_qr over all).
    write_point(
        "vision_result",
        {
            "fps": payload.get("fps"),
            "scan_latency_s": payload.get("scan_latency_s"),
            "ocr_latency_s": payload.get("ocr_latency_s"),
            "ocr_confidence": payload.get("ocr_confidence"),
            "thickness_mm": payload.get("thickness_mm"),
            "qr_decoded": int(payload.get("outcome") != "unreadable"),
            # Which sweep angle found the code, and what the MPU6050 says
            # the plane was really at — the commanded-vs-measured record.
            "tilt_cmd": payload.get("tilt_cmd"),
            "tilt_measured": payload.get("tilt_measured"),
        },
        tags={
            "outcome": payload.get("outcome") or "unknown",
            "qr_variant": payload.get("qr_variant") or "none",
            "book_id": payload.get("bookid") or "none",
        },
    )


def on_actuator_cmd(payload):
    """Commands sent (by the Pi's sweep or the Admin tab)."""
    fields = {}
    if "tilt" in payload:
        fields["tilt_cmd"] = payload.get("tilt")
    if isinstance(payload.get("light"), dict) and "on" in payload["light"]:
        fields["light_on"] = int(bool(payload["light"]["on"]))
    if payload.get("led"):
        fields["led_red"] = int(payload["led"] == "red")
        fields["led_green"] = int(payload["led"] == "green")
    if fields:
        write_point("actuator_cmd", fields, tags={"manual": str(bool(payload.get("manual"))).lower()})


def on_actuator_state(payload):
    """What the ESP32 reports it actually set."""
    write_point(
        "actuator_state",
        {
            "tilt": payload.get("tilt"),
            "light_on": int(bool(payload.get("light_on"))),
            "brightness": payload.get("brightness"),
        },
        tags={"source": "esp32", "led": payload.get("led") or "off"},
    )


def main():
    mqttc = BookCheckinMQTT(client_id="ingest-worker")
    mqttc.connect()
    mqttc.on(mqtt_topics.NODE_LIGHT, on_light)
    mqttc.on(mqtt_topics.NODE_PRESENCE, on_presence)
    mqttc.on(mqtt_topics.GATEWAY_THICKNESS, on_thickness)
    mqttc.on(mqtt_topics.GATEWAY_VIBRATION, on_vibration)
    mqttc.on(mqtt_topics.VISION_RESULT, on_vision_result)
    mqttc.on(mqtt_topics.ACTUATOR_CMD, on_actuator_cmd, qos=1)
    mqttc.on(mqtt_topics.NODE_ACTUATOR_STATE, on_actuator_state)

    log.info("ingest_worker subscribed, writing to InfluxDB...")
    while True:
        time.sleep(PRUNE_EVERY_S)
        try:
            supabase_rest.prune_telemetry()
        except Exception:
            log.warning("telemetry prune failed — will retry next hour")


if __name__ == "__main__":
    main()
