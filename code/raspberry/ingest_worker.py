"""Separate process: subscribes to all 6 topics and is the only thing
that writes telemetry into InfluxDB (requirement #12). Keeping this out
of gateway_app.py means the gateway doesn't block on a slow/unreachable
Influx instance.
"""
from __future__ import annotations
import logging
import time

import mqtt_topics
from mqtt_client import BookCheckinMQTT
from db.influx_writer import write_point

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("ingest_worker")


def on_light(payload):
    write_point("node_light", {"lux": payload.get("lux")}, tags={"source": "esp32"})


def on_presence(payload):
    write_point("node_presence", {"present": int(bool(payload.get("present")))}, tags={"source": "esp32"})


def on_thickness(payload):
    write_point("gateway_thickness", {"mm": payload.get("mm")}, tags={"source": "pi"})


def on_vibration(payload):
    write_point(
        "gateway_vibration",
        {
            "vibration": payload.get("vibration"),
            "ax": payload.get("ax"), "ay": payload.get("ay"), "az": payload.get("az"),
        },
        tags={"source": "pi"},
    )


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
        },
        tags={
            "outcome": payload.get("outcome") or "unknown",
            "book_id": payload.get("bookid") or "none",
        },
    )


def on_actuator_cmd(payload):
    write_point("actuator_cmd", {"gate_open": int(payload.get("gate") == "open")})


def main():
    mqttc = BookCheckinMQTT(client_id="ingest-worker")
    mqttc.connect()
    mqttc.on(mqtt_topics.NODE_LIGHT, on_light)
    mqttc.on(mqtt_topics.NODE_PRESENCE, on_presence)
    mqttc.on(mqtt_topics.GATEWAY_THICKNESS, on_thickness)
    mqttc.on(mqtt_topics.GATEWAY_VIBRATION, on_vibration)
    mqttc.on(mqtt_topics.VISION_RESULT, on_vision_result)
    mqttc.on(mqtt_topics.ACTUATOR_CMD, on_actuator_cmd, qos=1)

    log.info("ingest_worker subscribed, writing to InfluxDB...")
    while True:
        time.sleep(60)


if __name__ == "__main__":
    main()
