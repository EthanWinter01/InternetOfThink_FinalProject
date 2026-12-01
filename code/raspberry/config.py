"""Central config, loaded from .env (see .env.example)."""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
# Switched from Haiku to Sonnet: the cover photos are ornate calligraphic
# titles, not clean printed text, and Haiku's reads were low-confidence
# even on sharp, in-focus images. Sonnet costs more per call — worth
# re-checking against Haiku once you have real accuracy numbers for 9.1,
# since "better" here needs to be measured, not assumed.
ANTHROPIC_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")

MQTT_BROKER_HOST = os.environ.get("MQTT_BROKER_HOST", "127.0.0.1")
MQTT_BROKER_PORT = int(os.environ.get("MQTT_BROKER_PORT", "1883"))

# Supabase (Postgres) holds books and loans. The SERVICE ROLE key bypasses
# RLS and must never be shipped to a browser — keep it here, in a .env that
# is gitignored and chmod 600. The website uses its own anon key.
SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "")

# Read the cover with Claude after a known book's screen is already up, to
# catch a QR card resting on the wrong book. Set false to stop paying for
# per-scan API calls during a long demo.
VERIFY_TITLES = os.environ.get("VERIFY_TITLES", "true").lower() not in ("0", "false", "no")

INFLUX_URL = os.environ.get("INFLUX_URL", "")
INFLUX_TOKEN = os.environ.get("INFLUX_TOKEN", "")
INFLUX_ORG = os.environ.get("INFLUX_ORG", "bookcheckin")
INFLUX_BUCKET = os.environ.get("INFLUX_BUCKET", "telemetry")

# Empty-plate distance of the ultrasonic sensor. Only the FALLBACK: the real value
# is measured by the Admin tab's "Calibrate empty plate" and saved in
# calibration.json (gitignored), which wins whenever it exists.
PLATE_BASELINE_MM = float(os.environ.get("PLATE_BASELINE_MM", "180"))
CALIBRATION_PATH = Path(__file__).parent / "calibration.json"

# ---- Book detection (presence_logic.py) — ultrasonic decides, PIR only wakes ----
# A reading counts only inside [baseline - BOOK_MAX_MM, baseline + BOOK_ABOVE_TOL_MM];
# the sensor's wide cone sometimes reports a near wall (~35 mm) and that is ignored.
BOOK_ENTER_MM = float(os.environ.get("BOOK_ENTER_MM", "8"))     # closer than the floor by this = a book. Thinnest real book ~10+ mm
BOOK_EXIT_MM = float(os.environ.get("BOOK_EXIT_MM", "4"))       # within this of the floor = empty (hysteresis vs ENTER)
BOOK_MAX_MM = float(os.environ.get("BOOK_MAX_MM", "90"))
BOOK_ABOVE_TOL_MM = float(os.environ.get("BOOK_ABOVE_TOL_MM", "10"))
BOOK_PLACED_HOLD_S = float(os.environ.get("BOOK_PLACED_HOLD_S", "0.6"))   # book-like this long before settling starts
BOOK_SETTLE_S = float(os.environ.get("BOOK_SETTLE_S", "1.0"))             # ...then still this long -> scan
BOOK_SETTLE_SPREAD_MM = float(os.environ.get("BOOK_SETTLE_SPREAD_MM", "3"))
BOOK_REARM_EMPTY_S = float(os.environ.get("BOOK_REARM_EMPTY_S", "1.5"))   # plate empty this long before the next scan
BOOK_CHANGE_MM = float(os.environ.get("BOOK_CHANGE_MM", "12"))            # a step this big = a different stack
# The PIR (ESP32) used to start every scan, and its 10 s heartbeat made a scan fire
# every ~10 s while anyone stood there. Default: the PIR only reports "someone is
# here"; the ultrasonic decides there is a book. Set true to also let a PIR RISING
# edge start a scan (heartbeats never do).
PIR_TRIGGERS_SCAN = os.environ.get("PIR_TRIGGERS_SCAN", "false").lower() in ("1", "true", "yes")

# The PIR's job (presence_logic.PirGate): a settled book is only scanned if the PIR saw
# someone ARRIVE within the last PIR_WINDOW_S seconds. A PIR can't see a book, but a
# person puts it there, and people stand around a while afterwards, so the window is
# long. The Admin tab changes it live (1-10 min, retained topic system/settings).
PIR_GATES_SCAN = os.environ.get("PIR_GATES_SCAN", "true").lower() in ("1", "true", "yes")
PIR_WINDOW_S = float(os.environ.get("PIR_WINDOW_S", "300"))
PIR_WINDOW_MIN_S, PIR_WINDOW_MAX_S = 60.0, 600.0
# Before shooting, wait up to this long for the PIR to go quiet so a hand is not in the
# picture; then scan anyway (the PIR is noisy, it must never block a scan forever). 0 = off.
PIR_HAND_CLEAR_S = float(os.environ.get("PIR_HAND_CLEAR_S", "4"))

# After the QR: look for the real title. The QR frame is often crooked/cropped (the camera
# plane is mechanically tilted), so extra frames are taken at these angles, scored cheaply
# (vision/cover_frame.py) and only the best one or two go to the paid OCR read.
TITLE_SWEEP = [int(a) for a in os.environ.get("TITLE_SWEEP", "0,-10,10,20,-20").split(",")]
TITLE_SWEEP_MAX = int(os.environ.get("TITLE_SWEEP_MAX", "4"))             # extra angles tried after the QR frame
TITLE_SWEEP_ON_KNOWN = os.environ.get("TITLE_SWEEP_ON_KNOWN", "false").lower() in ("1", "true", "yes")
TITLE_GOOD_SCORE = float(os.environ.get("TITLE_GOOD_SCORE", "0.85"))     # the QR frame already shows the whole cover: no extra frames
TITLE_FRAME_PATH = Path(__file__).parent.parent / "logs" / "title-latest.jpg"   # the frame that went to OCR, to look at (gitignored)

# Below this, a cover read is treated as "not legible enough to act on":
# it still gets stored on the scan event, but it won't be used to suggest a
# title or to raise a title_mismatch warning. It can no longer cause a
# phantom book — identity comes from the QR now, not from this number.
MIN_SCAN_CONFIDENCE = float(os.environ.get("MIN_SCAN_CONFIDENCE", "0.6"))

# Loan period and fine rate deliberately live in the database, not here —
# see fine_for() and borrow_copy() in code/supabase/schema.sql. One source
# of truth, and the website can't disagree with the gateway about a fine.

# HC-SR04 GPIO pins (BCM numbering) — see code/README.md pin map.
# TRIG drives directly off this pin; ECHO comes back through a voltage
# divider (the sensor's 5V output, this pin's 3.3V-tolerant input).
HCSR04_TRIGGER_PIN = int(os.environ.get("HCSR04_TRIGGER_PIN", "23"))
HCSR04_ECHO_PIN = int(os.environ.get("HCSR04_ECHO_PIN", "24"))

CAMERA_WARMUP_SECONDS = 3

def _size(env: str, default: str) -> tuple[int, int]:
    w, h = os.environ.get(env, default).lower().split("x")
    return int(w), int(h)

# Camera Module 3 (IMX708) sensor mode for the capture stream. Must be a
# real mode: 2304x1296 (full view, 2x2 binned — default) or 4608x2592
# (full resolution, slower, noisier in low light). See init_camera().
CAMERA_SENSOR_SIZE = _size("CAMERA_SENSOR_SIZE", "2304x1296")
# Auto-exposure only picks exposure times that are multiples of this, so
# LED-ring PWM and 100 Hz mains flicker don't band the frame. 0 = off.
CAMERA_FLICKER_PERIOD_US = int(os.environ.get("CAMERA_FLICKER_PERIOD_US", "10000"))

# ---- Cover-OCR image preparation (vision/preprocess.py) ----
# Claude Sonnet 5.5 is a "high-resolution" vision model: it takes images
# up to 2576 px on the long edge and 4784 visual tokens (one token per
# 28x28 px patch) before the API downscales them. We shrink to fit those
# limits ourselves, so what we send is exactly what the model sees.
# Lower these to cut cost per call (e.g. 1568 / 1568 ~= a third of the tokens).
OCR_MAX_LONG_EDGE = int(os.environ.get("OCR_MAX_LONG_EDGE", "2576"))
OCR_MAX_VISUAL_TOKENS = int(os.environ.get("OCR_MAX_VISUAL_TOKENS", "4784"))
# The Pi's ISP already sharpens. Extra unsharp masking on top mostly
# amplifies sensor noise and halos, so it is off by default.
OCR_SHARPEN = os.environ.get("OCR_SHARPEN", "false").lower() in ("1", "true", "yes")

# ---- Rotating camera plane ----
# One MG90S servo (on the ESP32) tilts the plane carrying the camera, the
# WS2812B light ring and the MPU6050 along the runway. A scan tries each
# angle in TILT_SWEEP in turn and stops at the first one where a QR decodes,
# so a book placed low on the runway still gets read. Must stay inside the
# ESP32's TILT_MIN..TILT_MAX (-30..+30). Starts level and widens outward
# in both directions, so the common case (book in the middle) is fastest.
# Ordered to keep the total travel small (0->30, then across to -10, out to -30, home): 120 deg
# instead of the 240 deg of alternating +/-, which matters because the servo moves gently.
TILT_SWEEP = [int(a) for a in os.environ.get("TILT_SWEEP", "0,10,20,30,-10,-20,-30").split(",")]
# The servo never jumps: the Pi (and the firmware too) walk it to a new angle in small steps.
# 2 deg every 60 ms ~ 33 deg/s. The camera is held on with double-sided tape.
TILT_PI_STEP_DEG = int(os.environ.get("TILT_PI_STEP_DEG", "2"))
TILT_PI_STEP_S = float(os.environ.get("TILT_PI_STEP_S", "0.06"))
# The MPU6050 rides on the plane, so its pitch is the angle the plane
# ACTUALLY reached. After each servo move we wait until it is within this
# tolerance of the commanded angle (or the timeout runs out) before
# capturing — a frame taken mid-swing is blurred.
TILT_TOLERANCE_DEG = float(os.environ.get("TILT_TOLERANCE_DEG", "3"))
TILT_SETTLE_TIMEOUT_S = float(os.environ.get("TILT_SETTLE_TIMEOUT_S", "1.5"))
# Which PLANE the plane's rotation swings gravity through depends on how the
# MPU6050 is screwed on: xz, yz or xy. You don't have to work it out: run
# `npm run selftest -- --active` (or the Admin tab's servo test) and it measures
# the swing in all three planes and prints MPU_TILT_AXIS / SIGN / OFFSET to paste here.
MPU_TILT_AXIS = os.environ.get("MPU_TILT_AXIS", "xz")   # rotation plane: xz | yz | xy (legacy x = xz, y = yz)
MPU_TILT_OFFSET_DEG = float(os.environ.get("MPU_TILT_OFFSET_DEG", "0"))
# +1 or -1. The tilt goes both ways now, so the MPU's sign must agree with
# the servo's: command +20 on the Admin tab — if the MPU6050 reads about -20,
# set this to -1.
MPU_TILT_SIGN = -1.0 if os.environ.get("MPU_TILT_SIGN", "1").strip() in ("-1", "-1.0") else 1.0
# Light-ring brightness used during a scan (ESP32 caps it at 120).
SCAN_LIGHT_BRIGHTNESS = int(os.environ.get("SCAN_LIGHT_BRIGHTNESS", "120"))

# 0/90/180/270 — fixed correction if the Camera Module 3 ends up mounted
# rotated relative to the book underneath it. Measure once the rig is
# built; 0 (no-op) is the safe default until then.
CAMERA_ROTATION_DEGREES = int(os.environ.get("CAMERA_ROTATION_DEGREES", "0"))

# Optional: the library's own cataloging spreadsheet (xlsx), turning cover
# OCR into closed-set matching against known titles instead of open
# transcription. Missing file = silent fallback to open transcription,
# nothing else breaks. See vision/catalog.py.
_default_catalog_path = str(Path(__file__).parent / "catalog.xlsx")
CATALOG_PATH = os.environ.get("CATALOG_PATH", _default_catalog_path)
