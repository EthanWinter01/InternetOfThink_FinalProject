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
from flask import Flask, Response, jsonify, request

import config
import mqtt_topics
from mqtt_client import BookCheckinMQTT
from sensors.hcsr04_sensor import HCSR04Sensor
from sensors.mpu6050_sensor import MPU6050Sensor
from decision_engine import handle_scan
from db import supabase_rest
from presence_logic import WAITING_PIR, BookDetector, PirGate, calibrate, load_baseline, save_baseline
from status_board import StatusBoard
from vision import cover_frame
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

# When each part last proved it works — served at /api/status and summarised
# into the journal once a minute (see sensor_poll_loop).
board = StatusBoard()

# Decides "is a book on the plate?" from the ultrasonic distance (see presence_logic.py).
# The empty-plate distance comes from the Admin tab's calibration if there is one.
_saved_baseline = load_baseline(config.CALIBRATION_PATH)
presence = BookDetector(
    _saved_baseline or config.PLATE_BASELINE_MM,
    calibrated=_saved_baseline is not None,
    enter_mm=config.BOOK_ENTER_MM, exit_mm=config.BOOK_EXIT_MM,
    max_book_mm=config.BOOK_MAX_MM, above_tol_mm=config.BOOK_ABOVE_TOL_MM,
    placed_hold_s=config.BOOK_PLACED_HOLD_S, settle_s=config.BOOK_SETTLE_S,
    settle_spread_mm=config.BOOK_SETTLE_SPREAD_MM, rearm_empty_s=config.BOOK_REARM_EMPTY_S,
    change_mm=config.BOOK_CHANGE_MM,
)

# The admin's "test mode" system lock (retained on system/lock). Held as a plain
# dict swapped atomically by the MQTT thread; is_locked() also honours expires_at
# so a lock the admin forgot about releases itself.
_lock_info: dict = {"locked": False}


def is_locked() -> bool:
    info = _lock_info
    return bool(info.get("locked")) and time.time() < float(info.get("expires_at") or 0)


def on_lock(payload: dict) -> None:
    global _lock_info
    _lock_info = payload if isinstance(payload, dict) else {"locked": False}
    left = int(float(_lock_info.get("expires_at") or 0) - time.time())
    log.info("system lock %s (%s)%s", "ON" if is_locked() else "off", _lock_info.get("reason", ""),
             f", expires in {left} s" if is_locked() else "")

# The PIR's job: a settled book is only scanned if someone was seen ARRIVING within the
# last _pir_window_s seconds (set from the Admin tab on the retained system/settings topic).
pir_gate = PirGate()
_pir_window_s = float(min(max(config.PIR_WINDOW_S, config.PIR_WINDOW_MIN_S), config.PIR_WINDOW_MAX_S))


def on_settings(payload: dict) -> None:
    global _pir_window_s
    try:
        value = float(payload["pir_window_s"])
    except (TypeError, ValueError, KeyError):
        return
    _pir_window_s = float(min(max(value, config.PIR_WINDOW_MIN_S), config.PIR_WINDOW_MAX_S))
    log.info("PIR window set to %.0f s (%.0f min)", _pir_window_s, _pir_window_s / 60)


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
            board.mark("camera")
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


@app.route("/api/status")
def status():
    """Everything needed to answer "is the rig working?" in one request:
    when each sensor / the ESP32 last reported, the camera's brightness (so a
    test can see the light ring switch on), MQTT and Supabase state, and the
    last scan. Read-only; used by webapp/scripts/selftest.mjs."""
    extra = {
        "camera": {"has_frame": False},
        "mqtt_connected": bool(mqttc and mqttc.is_connected()),
        "supabase_configured": supabase_rest.enabled(),
        "devices": {"mpu": mpu is not None, "hcsr04": hcsr04 is not None, "camera": _picam2 is not None},
        "config": {
            "tilt_sweep": config.TILT_SWEEP,
            "mpu_axis": config.MPU_TILT_AXIS,
            "mpu_sign": config.MPU_TILT_SIGN,
            "mpu_offset_deg": config.MPU_TILT_OFFSET_DEG,
            "tilt_tolerance_deg": config.TILT_TOLERANCE_DEG,
            "sensor_size": list(config.CAMERA_SENSOR_SIZE),
        },
        "scanning": _scan_lock.locked(),
        "presence": presence.snapshot(),
        "pir": {**pir_gate.snapshot(_pir_window_s), "gates_scan": config.PIR_GATES_SCAN,
                "waiting": presence.state == WAITING_PIR},
        "locked": is_locked(),
        "lock": _lock_info,
    }
    with _latest_frame_lock:
        frame = _latest_frame
    if frame is not None:
        # Subsampled mean over B,G,R: ~1 ms, and enough to see a light ring
        # turn on (selftest compares ring-off vs ring-on).
        extra["camera"] = {
            "has_frame": True,
            "shape": list(frame.shape[:2]),
            "mean_luma": round(float(frame[::8, ::8, :3].mean()), 2),
        }
    return jsonify(board.snapshot(extra))


@app.route("/api/trigger", methods=["POST"])
def manual_trigger():
    """Fire a capture (with the full tilt sweep) without waiting on the
    ESP32's PIR message — the Admin tab's "Run a scan now" button calls
    this. Remove or gate behind auth before a public demo —
    it's unauthenticated. Much cheaper than it used to be (a known QR costs
    nothing), but an unknown code still triggers a paid Claude call."""
    # ?test=1 is the Admin tab's component test: the full tilt sweep + QR decode,
    # but NOTHING is written to the database and no paid OCR call is made. It is
    # allowed whether or not the system is locked. A real scan is refused (423)
    # while the admin's test-mode lock is on.
    test = request.args.get("test") == "1"
    if not test and is_locked():
        return jsonify({"triggered": False, "reason": "system locked for testing"}), 423
    if not _scan_lock.locked():
        threading.Thread(target=capture_and_process, kwargs={"dry_run": test}, daemon=True).start()
        return jsonify({"triggered": True, "test": test})
    return jsonify({"triggered": False, "reason": "scan already in progress"}), 409


@app.route("/api/calibrate", methods=["POST"])
def calibrate_plate():
    """Measure the EMPTY plate for ~8 s and remember the distance as the baseline
    (calibration.json). Refuses unless the readings are clean. The Admin tab's
    "Calibrate empty plate" button calls this, after asking the admin to clear the plate."""
    if hcsr04 is None:
        return jsonify({"ok": False, "reason": "no ultrasonic sensor on this gateway"}), 503
    if _scan_lock.locked():
        return jsonify({"ok": False, "reason": "a scan is running — try again in a few seconds"}), 409
    samples = []
    for _ in range(80):
        samples.append(hcsr04.read_mm())
        time.sleep(0.1)
    result = calibrate(samples)
    if not result["ok"]:
        log.warning("calibration refused: %s", result["reason"])
        return jsonify(result), 422
    save_baseline(config.CALIBRATION_PATH, result)
    presence.set_baseline(result["baseline_mm"], calibrated=True)
    log.info("calibrated: empty plate = %.1f mm (spread %.1f mm, %d samples)",
             result["baseline_mm"], result["spread_mm"], result["valid"])
    return jsonify(result)


# ---- Capture + vision + decision ----

def _actuate(**cmd) -> None:
    """One message on actuator/cmd -> ESP32. See mqtt_topics.ACTUATOR_CMD.
    QoS 1: a lost tilt command would mean capturing at the wrong angle."""
    if mqttc is None:
        return
    mqttc.publish(mqtt_topics.ACTUATOR_CMD, {**cmd, "ts": time.time()}, qos=1)


_tilt_cmd = 0     # the last angle the Pi commanded, used when the board hasn't reported one


def _current_tilt() -> int:
    st = board.last("node_actuator_state")
    if st and isinstance(st.get("tilt"), (int, float)):
        return int(st["tilt"])
    return _tilt_cmd


def _slew_tilt(target: int) -> None:
    """Walk the servo to `target` in small steps (TILT_PI_STEP_DEG every
    TILT_PI_STEP_S, ~33 deg/s) instead of one jump. The camera is held to the
    plane with double-sided tape that a fast swing could tear off. The firmware
    also limits the speed; doing it here too means a scan is gentle even before
    the board has been re-flashed, and the Pi knows how long a move really takes."""
    global _tilt_cmd
    pos = _current_tilt()
    step = max(1, config.TILT_PI_STEP_DEG)
    while pos != target:
        diff = target - pos
        pos += diff if abs(diff) <= step else (step if diff > 0 else -step)
        _actuate(tilt=pos)
        time.sleep(config.TILT_PI_STEP_S)
    _tilt_cmd = target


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
    """Command the MG90S and wait until the plane has ARRIVED or has simply
    STOPPED, then return the angle the MPU6050 measured (None without an MPU).

      arrived  two consecutive reads within TILT_TOLERANCE_DEG of the command
      stopped  after 0.6 s, the last four reads agree to within 1.5 deg — the
               plane is no longer moving, even if it stopped short

    Waiting only for "arrived" cost the full TILT_SETTLE_TIMEOUT_S at every angle
    whenever the plane can't reach the commanded angle (loose horn, weak supply,
    MPU not yet calibrated), turning a 4 s scan into a 25 s one. A plane that
    stops short still gets a frame taken and its measured angle recorded."""
    _slew_tilt(angle)                       # gentle: small steps, never one jump
    t0 = time.monotonic()                   # the settle clock starts once the servo has arrived
    deadline = t0 + config.TILT_SETTLE_TIMEOUT_S
    measured = None
    recent: list[float] = []
    in_tolerance = 0
    while time.monotonic() < deadline:
        time.sleep(0.1)
        measured = read_tilt_deg()
        if measured is None:
            continue
        recent = (recent + [measured])[-4:]
        in_tolerance = in_tolerance + 1 if abs(measured - angle) <= config.TILT_TOLERANCE_DEG else 0
        if in_tolerance >= 2:
            return measured
        if time.monotonic() - t0 >= 0.6 and len(recent) == 4 and max(recent) - min(recent) <= 1.5:
            break
    if measured is not None and abs(measured - angle) > config.TILT_TOLERANCE_DEG:
        log.warning("tilt %d deg: the plane settled at %.1f deg (tolerance %.1f) — it isn't following the "
                    "servo 1:1: horn/linkage, supply, or MPU_TILT_* not calibrated",
                    angle, measured, config.TILT_TOLERANCE_DEG)
    return measured


def _capture_at(angle: int):
    """Tilt to `angle` (gently), refocus, and take one fresh high-resolution frame.
    Returns (frame_or_None, measured_tilt_deg)."""
    measured = move_tilt(angle)
    try:
        if _picam2 is not None:
            _picam2.autofocus_cycle()  # distance to the cover changes with the angle
    except Exception:
        log.debug("autofocus_cycle unsupported on this camera — continuing without it")
    return get_ocr_frame_bgr(), measured


def collect_title_candidates(start_angle: int, qr_frame):
    """After the QR is found: frames likely to show the cover TITLE, best first.

    The frame that decoded the QR is often crooked or cropped (the camera plane is
    mechanically tilted), so a few more are taken at other tilt angles, nearest to the
    current one first. Each is scored cheaply (vision/cover_frame.py: whole cover in
    view, large, sharp, upright) — no network, no OCR money — so the caller can send
    only the best one or two to OCR. Returns [{"frame", "info", "tilt_cmd", "tilt_measured"}]."""
    def entry(frame, angle, measured):
        return {"frame": frame, "info": cover_frame.analyze(frame), "tilt_cmd": angle, "tilt_measured": measured}

    cands = [entry(qr_frame, start_angle, None)]
    if cands[0]["info"]["score"] < config.TITLE_GOOD_SCORE:
        angles = sorted((a for a in config.TITLE_SWEEP if a != start_angle), key=lambda a: abs(a - start_angle))
        for angle in angles[:config.TITLE_SWEEP_MAX]:
            frame, measured = _capture_at(angle)
            if frame is None:
                break
            cands.append(entry(frame, angle, measured))
    cands.sort(key=lambda c: c["info"]["score"], reverse=True)
    log.info("title frames (tilt:score): %s",
             ", ".join(f"{c['tilt_cmd']}:{c['info']['score']:.2f}" for c in cands))
    return cands


def sweep_for_qr():
    """Step the camera through TILT_SWEEP until a QR decodes. Returns
    (frame, tilt_cmd, tilt_measured, qr) for the first angle that decoded, or
    for the LAST angle tried if none did (so the "reposition" screen still
    gets a real frame). `qr` is that frame's scan_frame() result, so callers
    need not decode it again. scan_frame is local — nothing is written to the
    database here."""
    frame = None
    angle = None
    measured = None
    qr = None
    for angle in config.TILT_SWEEP:
        frame, measured = _capture_at(angle)
        if frame is None:
            return None, angle, measured, None
        qr = scan_frame(frame)
        if qr["bookid"] is not None:
            log.info("QR found at tilt %d deg (MPU %.1f)", angle, measured if measured is not None else float("nan"))
            break
    return frame, angle, measured, qr


def capture_and_process(dry_run: bool = False) -> None:
    """One scan. dry_run (the Admin tab's component test) does the whole tilt
    sweep and QR decode but writes nothing and spends no OCR money — it just
    reports what was found in last_scan."""
    if not _scan_lock.acquire(blocking=False):
        log.info("Scan already in progress — dropping this trigger")
        return
    _actuate(light={"on": True, "brightness": config.SCAN_LIGHT_BRIGHTNESS})
    started = time.monotonic()
    summary = None          # recorded in last_scan AFTER the hardware is back at rest (see finally)
    try:
        # Thickness from the filtered, calibrated reading (median of the last ~1.5 s of
        # readings inside the plausibility window) — not one raw ping that may have
        # caught a wall instead of the plate.
        thickness_mm = presence.thickness_mm() if hcsr04 else None

        frame, tilt_cmd, tilt_measured, qr = sweep_for_qr()
        if frame is None:
            log.warning("Triggered but the camera isn't ready yet")
            return

        if dry_run:
            summary = {
                "outcome": "test_decoded" if qr["bookid"] else "test_no_qr",
                "bookid": qr["bookid"], "qr_variant": qr.get("qr_variant"), "qr_reason": qr["qr_reason"],
                "tilt_cmd": tilt_cmd, "tilt_measured": tilt_measured, "test": True,
                "duration_s": round(time.monotonic() - started, 1),
            }
            log.info("TEST scan done in %.1fs: %s at tilt %s", time.monotonic() - started,
                     qr["bookid"] or qr["qr_reason"], tilt_cmd)
            return

        # handle_scan records what was seen and decides nothing. An
        # unreadable frame is a normal outcome (the kiosk shows "try
        # again"), not something to suppress before it reaches the DB —
        # those rows are the raw material for the 9.2 write-up.
        result = handle_scan(frame, thickness_mm,
                             title_frames=lambda: collect_title_candidates(tilt_cmd, frame))
        result["tilt_cmd"] = tilt_cmd
        result["tilt_measured"] = tilt_measured
        mqttc.publish(mqtt_topics.VISION_RESULT, result)
        summary = {
            "outcome": result.get("outcome"), "bookid": result.get("bookid"),
            "qr_variant": result.get("qr_variant"), "qr_reason": result.get("qr_reason"),
            "tilt_cmd": tilt_cmd, "tilt_measured": tilt_measured,
            "duration_s": round(time.monotonic() - started, 1),
        }
        log.info("scan done in %.1fs: outcome=%s tilt=%s variant=%s",
                 time.monotonic() - started, result.get("outcome"), tilt_cmd, result.get("qr_variant"))
    except Exception:
        summary = {"outcome": "error", "duration_s": round(time.monotonic() - started, 1)}
        log.exception("capture_and_process failed — no vision/result or decision was published for this trigger")
    finally:
        try:
            _slew_tilt(0)                      # back to level, gently
        except Exception:
            log.exception("could not return the plane to level")
        _actuate(light={"on": False})
        # Only now say "done": anyone waiting on last_scan (the Admin tab's test scan,
        # selftest) must not start the next hardware test while the plane is still
        # swinging back and the light is still switching off.
        if summary is not None:
            board.set_last_scan(summary)
        _scan_lock.release()


def on_presence(payload: dict) -> None:
    """The ESP32's PIR. Only a RISING edge (nobody -> someone) counts: the board
    re-publishes its current state every 10 s as a heartbeat, and treating each
    "present: true" as a new arrival is what made a scan fire every ~10 s while
    anyone stood there. A PIR can't see a book at all, so it does not decide that
    there is one (the ultrasonic does); its job is to say a PERSON recently arrived,
    and a settled book is only scanned while that is true (pir_gate, presence_loop)."""
    global _last_trigger_ts
    rising = pir_gate.update(bool(payload.get("present")))
    if not rising:
        return
    board.count("pir_arrivals")
    log.info("PIR: someone arrived")
    if not config.PIR_TRIGGERS_SCAN:
        return
    if is_locked():
        board.count("presence_ignored_locked")   # admin is testing: don't scan under their hands
        return
    now = time.time()
    if now - _last_trigger_ts < TRIGGER_COOLDOWN_S:
        return
    _last_trigger_ts = now
    threading.Thread(target=capture_and_process, daemon=True).start()


def _scan_for_book() -> None:
    """The book detector said a book has settled: scan it, then tell the detector
    the scan is over so it can wait for the book to be taken away."""
    try:
        _wait_for_hand_to_leave()
        capture_and_process()
    finally:
        presence.scan_finished()


def _wait_for_hand_to_leave() -> None:
    """Let the PIR go quiet for ~1 s before shooting, so a hand is not in the picture.
    Bounded by PIR_HAND_CLEAR_S: the PIR is twitchy, and a scan must never be blocked
    forever by it. 0 turns this off."""
    limit = config.PIR_HAND_CLEAR_S
    if limit <= 0:
        return
    t0 = time.monotonic()
    while pir_gate.quiet_for_s() < 1.0 and time.monotonic() - t0 < limit:
        time.sleep(0.2)
    if pir_gate.quiet_for_s() < 1.0:
        log.info("PIR still busy after %.0f s — scanning anyway", limit)
        board.count("pir_hand_clear_timeouts")


def _start_book_scan() -> None:
    board.count("book_scans")
    log.info("book settled at %.0f mm (thickness %.0f mm) — scanning",
             presence.snapshot()["settled_mm"] or 0, presence.thickness_mm() or 0)
    threading.Thread(target=_scan_for_book, daemon=True).start()


def presence_loop() -> None:
    """Feeds the ultrasonic distance to the book detector ~10x a second. While the
    admin's test-mode lock is on it is held in reset, so nothing scans under a test."""
    was_locked = False
    while True:
        try:
            if hcsr04 is not None:
                if is_locked():
                    if not was_locked:
                        presence.reset()
                        was_locked = True
                else:
                    was_locked = False
                    event = presence.feed(hcsr04.read_mm())
                    gated = config.PIR_GATES_SCAN
                    if event == "settled":
                        if gated and not pir_gate.allows(_pir_window_s):
                            presence.hold_for_pir()
                            board.count("book_scans_waiting_pir")
                            log.info("book settled, but nobody was seen arriving in the last %.0f min — "
                                     "waiting for the PIR", _pir_window_s / 60)
                        else:
                            _start_book_scan()
                    elif event:
                        log.info("book detector: %s", event)
                    elif presence.state == WAITING_PIR and pir_gate.allows(_pir_window_s):
                        if presence.release():
                            log.info("PIR saw someone arrive — scanning the waiting book")
                            _start_book_scan()
        except Exception:
            board.count("presence_loop_errors")
            log.exception("presence_loop iteration failed — will retry")
        time.sleep(0.1)


# ---- Background sensor polling ----

def _node_marker(key: str):
    """MQTT handler that just notes "the ESP32 said something on this topic"."""
    def handler(payload: dict) -> None:
        board.mark(key, payload)
    return handler


HEALTH_LOG_EVERY_S = 60


def sensor_poll_loop() -> None:
    last_health_log = 0.0
    while True:
        try:
            if hcsr04 is not None:
                range_mm = hcsr04.read_mm()
                if range_mm is None:
                    board.count("hcsr04_no_echo")  # nothing came back: unplugged, or out of range
                else:
                    snap = presence.snapshot()
                    thickness_mm = snap["thickness_mm"] or 0.0
                    board.mark("hcsr04", {"mm": round(range_mm, 1), "thickness_mm": thickness_mm})
                    mqttc.publish(
                        mqtt_topics.GATEWAY_THICKNESS,
                        # "mm" is the RAW sensor-to-surface range (≈ baseline on an
                        # empty plate) — kept raw on purpose so a beam that catches a
                        # wall still shows as jumpy. "thickness_mm" is the filtered,
                        # calibrated book thickness the dashboard should show.
                        {"mm": range_mm, "thickness_mm": thickness_mm, "filtered_mm": snap["filtered_mm"],
                         "baseline_mm": snap["baseline_mm"], "calibrated": snap["calibrated"],
                         "state": snap["state"], "pir": pir_gate.snapshot(_pir_window_s), "ts": time.time()},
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
                board.mark("mpu", {k: round(reading[k], 3) for k in ("ax", "ay", "az", "vibration", "tilt_deg")})
        except Exception:
            # An I2C hiccup (loose jumper, brief bus error) shouldn't kill
            # this thread forever — log it and keep polling.
            board.count("sensor_loop_errors")
            log.exception("sensor_poll_loop iteration failed — will retry next cycle")
        if time.monotonic() - last_health_log >= HEALTH_LOG_EVERY_S:
            last_health_log = time.monotonic()
            ps = presence.snapshot()
            log.info("%s book=%s baseline=%.0fmm%s", board.summary_line(), ps["state"], ps["baseline_mm"],
                     "" if ps["calibrated"] else " (NOT CALIBRATED)")   # a minute-by-minute record in the journal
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
    mqttc.on(mqtt_topics.SYSTEM_LOCK, on_lock, qos=1)   # retained: current state arrives on subscribe
    mqttc.on(mqtt_topics.SYSTEM_SETTINGS, on_settings, qos=1)   # retained: the Admin tab's PIR window
    for topic, key in (
        (mqtt_topics.NODE_LIGHT, "node_light"),
        (mqtt_topics.NODE_PRESENCE, "node_presence"),
        (mqtt_topics.NODE_ACTUATOR_STATE, "node_actuator_state"),
        (mqtt_topics.NODE_STATUS, "node_status"),
    ):
        mqttc.on(topic, _node_marker(key))

    threading.Thread(target=sensor_poll_loop, daemon=True).start()
    threading.Thread(target=presence_loop, daemon=True).start()

    app.run(host="0.0.0.0", port=8000, threaded=True)


if __name__ == "__main__":
    main()
