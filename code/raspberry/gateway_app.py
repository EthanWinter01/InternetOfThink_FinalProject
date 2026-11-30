"""Entry point that runs ON THE PI. Serves the MJPEG camera stream (same
pattern as the team's own lab4-app.py), polls HC-SR04/MPU6050 and
publishes their readings, and records a scan_event when the ESP32 node
reports presence.

A scan drives the rotating camera plane: the ESP32's MG90S tilts it
through config.TILT_SWEEP (-30..+30 deg) until a QR decodes, with the WS2812B
light ring on, and the MPU6050 on the plane confirms each angle was
actually reached before a frame is taken. Still exactly one scan_event per
trigger.

It never borrows or returns. Those happen only after a person confirms on
the website, which calls the Postgres functions. This process observes
and reports.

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
from decision_engine import handle_scan
from vision.pipeline import scan_frame

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("gateway_app")

app = Flask(__name__)


@app.after_request
def _cors(resp):
    # The website's Admin tab calls /api/trigger from another origin (the
    # Vite dev server). Same trust level as the endpoint itself: LAN only.
    resp.headers["Access-Control-Allow-Origin"] = "*"
    return resp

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
_mpu_lock = threading.Lock()


# ---- Camera ----

def init_camera() -> None:
    global _picam2
    from picamera2 import Picamera2

    _picam2 = Picamera2()
    # Two streams from one config: "lores" is what the live MJPEG feed
    # reads continuously (small, cheap to encode at ~25fps); "main" is
    # high-res and only ever captured on demand, at trigger time, for QR
    # and OCR.
    #
    # Sizes must match a REAL Camera Module 3 (IMX708) sensor mode. The
    # sensor is 16:9 with modes 4608x2592 / 2304x1296 / 1536x864. The old
    # 2028x1520 was an HQ-Camera (IMX477) size: on the IMX708 it made
    # libcamera crop the binned mode to 4:3 and UPSCALE it — more pixels,
    # no more detail. Pinning `raw` to the sensor mode and `main` to the
    # same size means every pixel is a real one. 2304x1296 is the full
    # field of view, 2x2 binned (less noise in a dim box than full-res).
    sensor_size = config.CAMERA_SENSOR_SIZE
    cfg = _picam2.create_video_configuration(
        main={"size": sensor_size, "format": "XRGB8888"},
        lores={"size": (1280, 720), "format": "XRGB8888"},
        raw={"size": sensor_size},
        buffer_count=3,
    )
    _picam2.configure(cfg)
    _picam2.start()
    time.sleep(config.CAMERA_WARMUP_SECONDS)
    log.info("camera configured: main=%s raw=%s",
             cfg["main"]["size"], cfg.get("raw", {}).get("size"))

    try:
        _picam2.set_controls({"AfMode": 2})  # continuous autofocus, if the module supports it
    except Exception:
        pass

    # Flicker: the WS2812B ring dims by PWM (it's capped below full
    # brightness), and the room lights flicker at 100 Hz on 50 Hz mains.
    # With a rolling shutter, short exposures turn either into dark
    # horizontal bands across the cover/QR card. Manual flicker mode makes
    # auto-exposure only pick exposure times that are whole multiples of
    # CAMERA_FLICKER_PERIOD_US, so each row integrates whole flicker
    # cycles. Default 10000 us covers both 100 Hz mains and LED PWM at
    # 400 Hz+ (10 ms is a multiple of their periods).
    if config.CAMERA_FLICKER_PERIOD_US > 0:
        try:
            _picam2.set_controls({
                "AeFlickerMode": 1,  # libcamera FlickerManual
                "AeFlickerPeriod": config.CAMERA_FLICKER_PERIOD_US,
            })
        except Exception:
            log.warning("flicker avoidance not supported by this libcamera — "
                        "if frames show horizontal bands, raise the light ring "
                        "brightness or update rpicam/libcamera")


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
    """Fire a capture (with the full tilt sweep) without waiting on the
    ESP32's PIR message — the Admin tab's "Run a scan now" button calls
    this. Remove or gate behind auth before a public demo —
    it's unauthenticated. Much cheaper than it used to be (a known QR costs
    nothing), but an unknown code still triggers a paid Claude call."""
    if not _scan_lock.locked():
        threading.Thread(target=capture_and_process, daemon=True).start()
        return jsonify({"triggered": True})
    return jsonify({"triggered": False, "reason": "scan already in progress"}), 409


# ---- Capture + vision + decision ----

def _actuate(**cmd) -> None:
    """One message on actuator/cmd -> ESP32. See mqtt_topics.ACTUATOR_CMD.
    QoS 1: a lost tilt command would mean capturing at the wrong angle."""
    if mqttc is None:
        return
    mqttc.publish(mqtt_topics.ACTUATOR_CMD, {**cmd, "ts": time.time()}, qos=1)


def _publish_led(state: str) -> None:
    """state: "red" (scan in progress) or "green" (scan finished). The
    HW-480 red/green status LED module on top of the box — not a graded actuator (LEDs are
    excluded from req. #5); the graded one is the camera tilt servo."""
    _actuate(led=state)


def read_mpu() -> dict:
    """One MPU6050 sample. Locked because the poll loop and a scan's tilt
    check both read the bus, and interleaved smbus transactions can tear."""
    with _mpu_lock:
        return mpu.read()


def read_tilt_deg() -> float | None:
    """The camera plane's real angle, from the MPU6050 riding on it."""
    if mpu is None:
        return None
    try:
        return mpu.tilt_deg(read_mpu(), axis=config.MPU_TILT_AXIS, offset_deg=config.MPU_TILT_OFFSET_DEG,
                            sign=config.MPU_TILT_SIGN)
    except Exception:
        log.debug("MPU6050 read failed during tilt check")
        return None


def move_tilt(angle: int) -> float | None:
    """Command the MG90S and wait until the MPU6050 agrees the plane got
    there (within TILT_TOLERANCE_DEG), or the timeout passes. Returns the
    last measured angle — None if there is no MPU, in which case we just
    wait the full timeout and trust the servo."""
    _actuate(tilt=angle)
    deadline = time.monotonic() + config.TILT_SETTLE_TIMEOUT_S
    measured = None
    settled_reads = 0
    while time.monotonic() < deadline:
        time.sleep(0.1)
        measured = read_tilt_deg()
        if measured is None:
            continue
        # Two consecutive in-tolerance reads, so a single sample caught
        # mid-swing doesn't count as "arrived".
        settled_reads = settled_reads + 1 if abs(measured - angle) <= config.TILT_TOLERANCE_DEG else 0
        if settled_reads >= 2:
            return measured
    if measured is not None:
        log.warning("tilt %d deg not confirmed: MPU6050 reads %.1f deg (tolerance %.1f)",
                    angle, measured, config.TILT_TOLERANCE_DEG)
    return measured


def sweep_for_qr():
    """Step the camera through TILT_SWEEP until a QR decodes. Returns
    (frame, tilt_cmd, tilt_measured) for the first angle that decoded, or
    for the LAST angle tried if none did (so the "reposition" screen still
    gets a real frame). scan_frame is local and cheap (~0.2 s) — nothing is
    written to the database here."""
    frame = None
    angle = None
    measured = None
    for angle in config.TILT_SWEEP:
        measured = move_tilt(angle)
        try:
            if _picam2 is not None:
                _picam2.autofocus_cycle()  # distance to the cover changes with the angle
        except Exception:
            log.debug("autofocus_cycle unsupported on this camera — continuing without it")
        frame = get_ocr_frame_bgr()
        if frame is None:
            return None, angle, measured
        if scan_frame(frame)["bookid"] is not None:
            log.info("QR found at tilt %d deg (MPU %.1f)", angle, measured if measured is not None else float("nan"))
            break
    return frame, angle, measured


def capture_and_process() -> None:
    if not _scan_lock.acquire(blocking=False):
        log.info("Scan already in progress — dropping this trigger")
        return
    _publish_led("red")
    _actuate(light={"on": True, "brightness": config.SCAN_LIGHT_BRIGHTNESS})
    try:
        range_mm = hcsr04.read_mm() if hcsr04 else None
        thickness_mm = (
            thickness_from_range(config.PLATE_BASELINE_MM, range_mm) if range_mm is not None else None
        )

        frame, tilt_cmd, tilt_measured = sweep_for_qr()
        if frame is None:
            log.warning("Triggered but the camera isn't ready yet")
            return

        # handle_scan records what was seen and decides nothing. An
        # unreadable frame is a normal outcome (the kiosk shows "try
        # again"), not something to suppress before it reaches the DB —
        # those rows are the raw material for the 9.2 write-up.
        result = handle_scan(frame, thickness_mm)
        result["tilt_cmd"] = tilt_cmd
        result["tilt_measured"] = tilt_measured
        mqttc.publish(mqtt_topics.VISION_RESULT, result)
    except Exception:
        log.exception("capture_and_process failed — no vision/result or decision was published for this trigger")
    finally:
        _actuate(tilt=0, light={"on": False})  # back to level
        _publish_led("green")
        _scan_lock.release()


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
                reading = read_mpu()
                reading["vibration"] = mpu.vibration_magnitude(reading)
                reading["tilt_deg"] = mpu.tilt_deg(
                    reading, axis=config.MPU_TILT_AXIS, offset_deg=config.MPU_TILT_OFFSET_DEG,
                    sign=config.MPU_TILT_SIGN,
                )
                reading["ts"] = time.time()
                mqttc.publish(mqtt_topics.GATEWAY_VIBRATION, reading)
        except Exception:
            # An I2C hiccup (loose jumper, brief bus error) shouldn't kill
            # this thread forever — log it and keep polling.
            log.exception("sensor_poll_loop iteration failed — will retry next cycle")
        time.sleep(1.0)


def main() -> None:
    global hcsr04, mpu, mqttc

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

    threading.Thread(target=sensor_poll_loop, daemon=True).start()

    app.run(host="0.0.0.0", port=8000, threaded=True)


if __name__ == "__main__":
    main()
