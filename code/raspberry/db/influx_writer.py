"""Telemetry writes to InfluxDB. If INFLUX_TOKEN isn't set yet (early dev,
before Influx is installed on the Pi) every write is a no-op with a one-
time warning instead of a crash."""
from __future__ import annotations
import logging

import config

log = logging.getLogger("influx_writer")

_client = None
_write_api = None
_warned = False


def _get_write_api():
    global _client, _write_api, _warned
    if not config.INFLUX_URL or not config.INFLUX_TOKEN:
        if not _warned:
            log.warning("INFLUX_URL/INFLUX_TOKEN not set — telemetry writes are being skipped.")
            _warned = True
        return None
    if _write_api is None:
        from influxdb_client import InfluxDBClient
        from influxdb_client.client.write_api import SYNCHRONOUS

        _client = InfluxDBClient(url=config.INFLUX_URL, token=config.INFLUX_TOKEN, org=config.INFLUX_ORG)
        _write_api = _client.write_api(write_options=SYNCHRONOUS)
    return _write_api


def write_point(measurement: str, fields: dict, tags: dict | None = None) -> None:
    write_api = _get_write_api()
    if write_api is None:
        return
    from influxdb_client import Point

    point = Point(measurement)
    for k, v in (tags or {}).items():
        point = point.tag(k, v)
    for k, v in fields.items():
        if v is None:
            continue
        # InfluxDB locks a field's type on its first write. ArduinoJson
        # serializes whole-number floats without a decimal point (500.0
        # becomes 500), so an all-int payload can silently fix a field as
        # an integer; a later float value for the same field is then
        # rejected (422 type conflict) and dropped. Normalize int/float
        # to float up front — but not bool, which is itself an int subclass
        # in Python and has its own valid field type in Influx.
        if isinstance(v, bool):
            pass
        elif isinstance(v, int):
            v = float(v)
        point = point.field(k, v)
    write_api.write(bucket=config.INFLUX_BUCKET, record=point)
