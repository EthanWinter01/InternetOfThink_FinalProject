"""Entry point that runs ON THE PI. Serves the MJPEG camera stream (same
pattern as the team's own lab4-app.py), polls HC-SR04/MPU6050 and
publishes their readings, and runs the vision + decision pipeline when
the ESP32 node reports presence.

Only runs where picamera2 + real GPIO/I2C exist — i.e. not on the
Windows dev machine. See code/README.md for what to run locally instead.
"""
from __future__ import annotations
import time
import logging
import threading

import cv2
from flask import Flask, Response, jsonify

import config
import mqtt_topics
from mqtt_client import BookCheckinMQTT
from sensors.hcsr04_sensor import HCSR04Sensor, thickness_from_range
from sensors.mpu6050_sensor import MPU6050Sensor
from vision.pipeline import run_vision_pipeline
from decision_engine import handle_scan, confirm_fine_paid
from db import db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("gateway_app")

app = Flask(__name__)

_latest_frame = None
_latest_frame_lock = threading.Lock()
_picam2 = None

hcsr04: HCSR04Sensor | None = None
mpu: MPU6050Sensor | None = None
mqttc: BookCheckinMQTT | None = None

_last_trigger_ts = 0.0
TRIGGER_COOLDOWN_S = 5.0
_scan_lock = threading.Lock()  # non-blocking: a second trigger while one
                                 # scan is still running is dropped, not queued


# ---- Camera ----

def init_camera() -> None:
    global _picam2
    from picamera2 import Picamera2

    _picam2 = Picamera2()
    # Two streams from one config: "lores" is what the live MJPEG feed
    # reads continuously (small, cheap to encode at ~25fps); "main" is
    # high-res and only ever captured on demand, at trigger time, for OCR.
    # Bench testing on phone photos (~4000x3000) read noticeably better
    # than production would have with only the 1280x720 feed resolution
    # this used to also serve as the OCR source — don't repeat that gap.
    cfg = _picam2.create_video_configuration(
        main={"size": (2028, 1520), "format": "XRGB8888"},
        lores={"size": (1280, 720), "format": "XRGB8888"},
        buffer_count=3,
    )
    _picam2.configure(cfg)
    _picam2.start()
    time.sleep(config.CAMERA_WARMUP_SECONDS)
    try:
        _picam2.set_controls({"AfMode": 2})  # continuous autofocus, if the module supports it
    except Exception:
        pass


def _frame_to_bgr(frame):
    """XRGB8888 frames from Picamera2 are already BGR-ordered in the first
    3 channels (same quirk the team's lab4-app.py works around)."""
    if frame.ndim == 3 and frame.shape[2] == 4:
        return frame[..., :3]
    return frame


def frame_reader() -> None:
    """Continuously buffers the LOW-res stream for the live MJPEG feed
    only. OCR never reads from this — see get_ocr_frame_bgr()."""
    global _latest_frame
    while True:
        try:
            frame = _picam2.capture_array("lores")
            with _latest_frame_lock:
                _latest_frame = frame
        except Exception:
            log.exception("frame_reader error")
            time.sleep(0.05)


def get_latest_frame_bgr():
    """The buffered low-res frame, for the live stream."""
    with _latest_frame_lock:
        if _latest_frame is None:
            return None
        frame = _latest_frame.copy()
    return _frame_to_bgr(frame)


def get_ocr_frame_bgr():
    """A FRESH high-res capture, taken right now — not the continuously-
    buffered low-res stream frame. Only called at trigger time; capturing
    this resolution continuously would be wasted CPU the rest of the time."""
    if _picam2 is None:
        return None
    frame = _picam2.capture_array("main")
    return _frame_to_bgr(frame)


def mjpeg_generator():
    while True:
        frame = get_latest_frame_bgr()
        if frame is None:
            time.sleep(0.05)
            continue
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if not ok:
            continue
        yield (b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + buf.tobytes() + b"\r\n")
        time.sleep(0.04)


@app.route("/stream")
def stream():
    return Response(mjpeg_generator(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.route("/health")
def health():
    return jsonify({"ok": True, "has_frame": _latest_frame is not None})


@app.route("/api/trigger", methods=["POST"])
def manual_trigger():
    """Bench-testing convenience: fire a capture without waiting on the
    ESP32's PIR message. Remove or gate behind auth before a public demo
    — it's unauthenticated and will spawn a Claude call on every POST."""
    if not _scan_lock.locked():
        threading.Thread(target=capture_and_process, daemon=True).start()
        return jsonify({"triggered": True})
    return jsonify({"triggered": False, "reason": "scan already in progress"}), 409


# ---- Capture + vision + decision ----

def _publish_led(state: str) -> None:
    """state: "red" (scan in progress) or "green" (scan finished). Rides
    the same actuator/cmd topic/message the gate command uses — the ESP32
    owns both the gate servo and this status LED, so one command channel
    is enough. Not a graded actuator (LEDs are explicitly excluded from
    req. #5) — purely a patron-facing status indicator."""
    if mqttc is None:
        return
    mqttc.publish(mqtt_topics.ACTUATOR_CMD, {"led": state, "ts": time.time()})


def capture_and_process() -> None:
    if not _scan_lock.acquire(blocking=False):
        log.info("Scan already in progress — dropping this trigger")
        return
    _publish_led("red")
    try:
        try:
            if _picam2 is not None:
                _picam2.autofocus_cycle()  # blocks briefly; a stale focus ruins the OCR crop
        except Exception:
            log.debug("autofocus_cycle unsupported on this camera — continuing without it")

        frame = get_ocr_frame_bgr()
        if frame is None:
            log.warning("Triggered but the camera isn't ready yet")
            return

        range_mm = hcsr04.read_mm() if hcsr04 else None
        thickness_mm = (
            thickness_from_range(config.PLATE_BASELINE_MM, range_mm) if range_mm is not None else None
        )

        result = run_vision_pipeline(frame)
        result["thickness_mm"] = thickness_mm
        mqttc.publish(mqtt_topics.VISION_RESULT, result)

        has_reading = bool(result.get("book_id") or result.get("title"))
        confident_enough = (result.get("confidence") or 0.0) >= config.MIN_SCAN_CONFIDENCE
        if not (has_reading and confident_enough):
            # Nothing legible — most likely an empty plate, a failed OCR
            # read, or a tag/cover region the model couldn't read. Log it
            # for the qualitative evaluation (req. 9.2) but don't let it
            # register a phantom book in the DB.
            log.info(
                "scan -> skipped (confidence=%.2f, has_reading=%s) — not written to the DB",
                result.get("confidence") or 0.0, has_reading,
            )
            return

        decision = handle_scan(mqttc, result, thickness_mm)
        log.info("scan -> %s", decision)
    except Exception:
        log.exception("capture_and_process failed — no vision/result or decision was published for this trigger")
    finally:
        _publish_led("green")
        _scan_lock.release()


def on_pay_fine(payload: dict) -> None:
    if config.WEBAPP_SHARED_SECRET and payload.get("secret") != config.WEBAPP_SHARED_SECRET:
        log.warning("pay_fine message with missing/wrong shared secret, ignored")
        return
    borrow_id = payload.get("borrow_id")
    if borrow_id is None:
        return
    result = confirm_fine_paid(mqttc, int(borrow_id))
    log.info("pay_fine -> %s", result)


def on_presence(payload: dict) -> None:
    global _last_trigger_ts
    if not payload.get("present"):
        return
    now = time.time()
    if now - _last_trigger_ts < TRIGGER_COOLDOWN_S:
        return
    _last_trigger_ts = now
    threading.Thread(target=capture_and_process, daemon=True).start()


# ---- Background sensor polling ----

def sensor_poll_loop() -> None:
    while True:
        try:
            if hcsr04 is not None:
                range_mm = hcsr04.read_mm()
                if range_mm is not None:
                    thickness_mm = thickness_from_range(config.PLATE_BASELINE_MM, range_mm)
                    mqttc.publish(
                        mqtt_topics.GATEWAY_THICKNESS,
                        # "mm" is the raw sensor-to-surface range (near
                        # PLATE_BASELINE_MM on an empty plate); "thickness_mm"
                        # is the derived book thickness the dashboard should show.
                        {"mm": range_mm, "thickness_mm": thickness_mm, "ts": time.time()},
                    )
            if mpu is not None:
                reading = mpu.read()
                reading["vibration"] = mpu.vibration_magnitude(reading)
                reading["ts"] = time.time()
                mqttc.publish(mqtt_topics.GATEWAY_VIBRATION, reading)
        except Exception:
            # An I2C hiccup (loose jumper, brief bus error) shouldn't kill
            # this thread forever — log it and keep polling.
            log.exception("sensor_poll_loop iteration failed — will retry next cycle")
        time.sleep(1.0)


def main() -> None:
    global hcsr04, mpu, mqttc

    db.init_db()
    init_camera()
    threading.Thread(target=frame_reader, daemon=True).start()

    try:
        hcsr04 = HCSR04Sensor(trigger_pin=config.HCSR04_TRIGGER_PIN, echo_pin=config.HCSR04_ECHO_PIN)
    except Exception:
        log.exception("HC-SR04 init failed — thickness readings disabled")

    try:
        mpu = MPU6050Sensor()
    except Exception:
        log.exception("MPU6050 init failed — vibration readings disabled")

    mqttc = BookCheckinMQTT(client_id="gateway")
    mqttc.connect()
    mqttc.on(mqtt_topics.NODE_PRESENCE, on_presence)
    mqttc.on(mqtt_topics.WEBAPP_PAY_FINE, on_pay_fine)

    threading.Thread(target=sensor_poll_loop, daemon=True).start()

    app.run(host="0.0.0.0", port=8000, threaded=True)


if __name__ == "__main__":
    main()
