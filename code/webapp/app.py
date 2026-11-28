"""Dashboard (requirement #13): live camera feed (embedded from the
gateway's own stream), current scan + book status from SQLite, and
historical charts from InfluxDB. Runs as its own process — talks to the
gateway only over MQTT and the shared SQLite file, never by importing
raspberry/ code directly, so the two sides can move independently.
"""
from __future__ import annotations
import os
import json
import sqlite3
import threading
import logging
import time
from pathlib import Path
from datetime import datetime

from flask import Flask, jsonify, render_template, request
from dotenv import load_dotenv
import paho.mqtt.client as mqtt

load_dotenv(Path(__file__).parent / ".env")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("webapp")

# Resolved relative to this file, not the process's cwd — "cd webapp &&
# python app.py" vs. running it some other way must not silently point at
# a different, empty database.
_default_sqlite_path = str((Path(__file__).parent / "../raspberry/bookcheckin.db").resolve())
SQLITE_PATH = os.environ.get("SQLITE_PATH", _default_sqlite_path)
WEBAPP_SHARED_SECRET = os.environ.get("WEBAPP_SHARED_SECRET", "")
MQTT_BROKER_HOST = os.environ.get("MQTT_BROKER_HOST", "127.0.0.1")
MQTT_BROKER_PORT = int(os.environ.get("MQTT_BROKER_PORT", "1883"))
INFLUX_URL = os.environ.get("INFLUX_URL", "")
INFLUX_TOKEN = os.environ.get("INFLUX_TOKEN", "")
INFLUX_ORG = os.environ.get("INFLUX_ORG", "bookcheckin")
INFLUX_BUCKET = os.environ.get("INFLUX_BUCKET", "telemetry")
GATEWAY_STREAM_URL = os.environ.get("GATEWAY_STREAM_URL", "http://127.0.0.1:8000/stream")

TOPIC_LIGHT = "bookcheckin/node/light"
TOPIC_PRESENCE = "bookcheckin/node/presence"
TOPIC_THICKNESS = "bookcheckin/gateway/thickness"
TOPIC_VIBRATION = "bookcheckin/gateway/vibration"
TOPIC_VISION_RESULT = "bookcheckin/vision/result"
TOPIC_PAY_FINE = "bookcheckin/webapp/pay_fine"  # control topic, not one of the 6 graded ones

app = Flask(__name__)

# Changes every process restart, so a browser's cached style.css/dashboard.js
# from a previous deploy is never served stale after redeploying + restarting —
# exactly the "tiles show '—' because the HTML and JS versions disagree" bug
# a plain reload (without this) silently hits.
_ASSET_VERSION = str(int(time.time()))

_state_lock = threading.Lock()
_state = {
    "last_light": None,
    "last_presence": None,
    "last_thickness": None,
    "last_vibration": None,
    "last_scan": None,
}


# ---- SQLite (read + the one write this app needs) ----

def get_db():
    conn = sqlite3.connect(SQLITE_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def fetch_books(limit: int = 100):
    # `with conn:` only commits/rolls back — sqlite3.Connection.__exit__
    # does NOT close the connection, so without an explicit close() every
    # request here leaked one open file handle to the GC.
    conn = get_db()
    try:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM book ORDER BY registered_date DESC LIMIT ?", (limit,)
        ).fetchall()]
    except sqlite3.OperationalError:
        return []  # DB not created yet — gateway hasn't run init_db() this session
    finally:
        conn.close()


def fetch_recent_borrows(limit: int = 20):
    conn = get_db()
    try:
        return [dict(r) for r in conn.execute(
            """SELECT b.borrow_id, b.bookid, bk.name, b.borrowdate, b.duedate,
                      b.name_borrow, b.fine, b.borrow_status, bk.book_status
               FROM borrow b JOIN book bk ON bk.bookid = b.bookid
               ORDER BY b.borrow_id DESC LIMIT ?""",
            (limit,),
        ).fetchall()]
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()


# ---- MQTT background subscriber: caches latest readings for /api/state ----

def _on_connect(client, userdata, flags, rc):
    log.info("MQTT connected (rc=%s)", rc)
    for t in (TOPIC_LIGHT, TOPIC_PRESENCE, TOPIC_THICKNESS, TOPIC_VIBRATION, TOPIC_VISION_RESULT):
        client.subscribe(t)


def _on_message(client, userdata, msg):
    try:
        payload = json.loads(msg.payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return
    with _state_lock:
        if msg.topic == TOPIC_LIGHT:
            _state["last_light"] = payload
        elif msg.topic == TOPIC_PRESENCE:
            _state["last_presence"] = payload
        elif msg.topic == TOPIC_THICKNESS:
            _state["last_thickness"] = payload
        elif msg.topic == TOPIC_VIBRATION:
            _state["last_vibration"] = payload
        elif msg.topic == TOPIC_VISION_RESULT:
            _state["last_scan"] = payload


_mqtt_client = mqtt.Client(client_id="webapp-dashboard")
_mqtt_client.on_connect = _on_connect
_mqtt_client.on_message = _on_message
_mqtt_client.reconnect_delay_set(min_delay=1, max_delay=30)


def start_mqtt_background():
    # connect_async + loop_start retries on paho's own thread, so a
    # broker that's down when the webapp starts isn't a permanent "live
    # tiles never populate" state — it connects as soon as the broker is up.
    _mqtt_client.connect_async(MQTT_BROKER_HOST, MQTT_BROKER_PORT, keepalive=60)
    _mqtt_client.loop_start()


# ---- InfluxDB history ----

# (measurement, field) pairs the dashboard is actually allowed to chart.
# query_history() takes both straight from the URL path — an f-string
# built from unvalidated input is trivially breakable out of its quotes
# (Flux has no parameterized-query API), so whitelist instead of escaping.
_HISTORY_WHITELIST = {
    ("node_light", "lux"),
    ("gateway_vibration", "vibration"),
    ("gateway_thickness", "thickness_mm"),
    ("vision_result", "confidence"),
    ("vision_result", "fps"),
}


def query_history(measurement: str, field: str, hours: int = 24):
    if (measurement, field) not in _HISTORY_WHITELIST:
        return []
    if not INFLUX_URL or not INFLUX_TOKEN:
        return []
    hours = max(1, min(hours, 168))  # clamp: 1h .. 7 days
    from influxdb_client import InfluxDBClient

    flux = f'''
    from(bucket: "{INFLUX_BUCKET}")
      |> range(start: -{hours}h)
      |> filter(fn: (r) => r._measurement == "{measurement}" and r._field == "{field}")
      |> aggregateWindow(every: 1m, fn: mean, createEmpty: false)
      |> keep(columns: ["_time", "_value"])
    '''
    with InfluxDBClient(url=INFLUX_URL, token=INFLUX_TOKEN, org=INFLUX_ORG) as client:
        tables = client.query_api().query(flux)
    points = []
    for table in tables:
        for record in table.records:
            points.append({"t": record.get_time().isoformat(), "v": record.get_value()})
    return points


# ---- Routes ----

@app.route("/")
def dashboard():
    return render_template(
        "dashboard.html", gateway_stream_url=GATEWAY_STREAM_URL, asset_version=_ASSET_VERSION,
    )


@app.route("/api/state")
def api_state():
    with _state_lock:
        state = dict(_state)
    return jsonify(state)


@app.route("/api/books")
def api_books():
    return jsonify(fetch_books())


@app.route("/api/borrows")
def api_borrows():
    return jsonify(fetch_recent_borrows())


@app.route("/api/history/<measurement>/<field>")
def api_history(measurement, field):
    try:
        hours = int(request.args.get("hours", "24"))
    except ValueError:
        hours = 24
    return jsonify(query_history(measurement, field, hours))


@app.route("/api/pay_fine/<int:borrow_id>", methods=["POST"])
def api_pay_fine(borrow_id: int):
    """Tells the gateway (over MQTT) that a librarian confirmed payment —
    the gateway owns the DB write + the actuator command, this app just
    signals the intent. The shared secret stops anyone else on the LAN
    from forging this over the (currently anonymous) broker; the gateway
    separately refuses to act on a loan that isn't actually overdue."""
    _mqtt_client.publish(
        TOPIC_PAY_FINE,
        json.dumps({"borrow_id": borrow_id, "secret": WEBAPP_SHARED_SECRET}),
    )
    return jsonify({"requested": True, "borrow_id": borrow_id})


if __name__ == "__main__":
    start_mqtt_background()
    # debug=True on 0.0.0.0 would expose the Werkzeug debugger (an
    # unauthenticated remote-code-execution surface) to anyone on the LAN.
    app.run(host="0.0.0.0", port=5000, debug=False, use_reloader=False)
