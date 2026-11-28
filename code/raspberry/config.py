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

# Resolved relative to this file, not the process's cwd — otherwise
# "python gateway_app.py" from a different directory (or a systemd unit
# with its own WorkingDirectory) silently opens/creates a DIFFERENT,
# empty database file and your books "vanish".
_default_sqlite_path = str(Path(__file__).parent / "bookcheckin.db")
SQLITE_PATH = os.environ.get("SQLITE_PATH", _default_sqlite_path)

# Shared with webapp/.env — must match, or pay_fine requests are ignored.
WEBAPP_SHARED_SECRET = os.environ.get("WEBAPP_SHARED_SECRET", "")

INFLUX_URL = os.environ.get("INFLUX_URL", "")
INFLUX_TOKEN = os.environ.get("INFLUX_TOKEN", "")
INFLUX_ORG = os.environ.get("INFLUX_ORG", "bookcheckin")
INFLUX_BUCKET = os.environ.get("INFLUX_BUCKET", "telemetry")

PLATE_BASELINE_MM = float(os.environ.get("PLATE_BASELINE_MM", "180"))

# Below this, a scan is treated as "nothing legible" and never reaches the
# DB — otherwise an empty-plate trigger or a failed OCR read registers a
# permanent phantom "book" (e.g. "AUTO-untitled") that every later failed
# read collapses onto. Tune this against real test scans (req. 9.1/9.2).
MIN_SCAN_CONFIDENCE = float(os.environ.get("MIN_SCAN_CONFIDENCE", "0.6"))

FINE_PER_DAY_THB = 10
LOAN_PERIOD_DAYS = 7

# HC-SR04 GPIO pins (BCM numbering) — see code/README.md pin map.
# TRIG drives directly off this pin; ECHO comes back through a voltage
# divider (the sensor's 5V output, this pin's 3.3V-tolerant input).
HCSR04_TRIGGER_PIN = int(os.environ.get("HCSR04_TRIGGER_PIN", "23"))
HCSR04_ECHO_PIN = int(os.environ.get("HCSR04_ECHO_PIN", "24"))

CAMERA_WARMUP_SECONDS = 3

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
