"""Thin wrapper around paho-mqtt: one shared client, JSON in/out, a
callback registry keyed by topic so gateway_app.py / ingest_worker.py
don't each hand-roll their own on_message dispatch."""
from __future__ import annotations
import json
import logging
import threading
from typing import Callable

import paho.mqtt.client as mqtt

import config

log = logging.getLogger("mqtt_client")


class BookCheckinMQTT:
    def __init__(self, client_id: str):
        self._client = mqtt.Client(client_id=client_id)
        self._client.on_connect = self._on_connect
        self._client.on_message = self._on_message
        self._client.reconnect_delay_set(min_delay=1, max_delay=30)
        self._handlers: dict[str, list[Callable[[dict], None]]] = {}
        self._topic_qos: dict[str, int] = {}
        self._lock = threading.Lock()

    def connect(self) -> None:
        # connect_async + loop_start retries in the background on paho's
        # own thread, so a broker that isn't up yet at boot doesn't crash
        # the whole gateway process.
        self._client.connect_async(config.MQTT_BROKER_HOST, config.MQTT_BROKER_PORT, keepalive=60)
        self._client.loop_start()

    def _on_connect(self, client, userdata, flags, rc):
        log.info("MQTT connected (rc=%s) to %s:%s", rc, config.MQTT_BROKER_HOST, config.MQTT_BROKER_PORT)
        with self._lock:
            for topic, qos in self._topic_qos.items():
                client.subscribe(topic, qos=qos)

    def _on_message(self, client, userdata, msg):
        with self._lock:
            handlers = list(self._handlers.get(msg.topic, []))
        if not handlers:
            return
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            log.warning("Dropped non-JSON message on %s", msg.topic)
            return
        for handler in handlers:
            try:
                handler(payload)
            except Exception:
                log.exception("Handler for %s raised", msg.topic)

    def on(self, topic: str, handler: Callable[[dict], None], qos: int = 0) -> None:
        with self._lock:
            self._handlers.setdefault(topic, []).append(handler)
            self._topic_qos[topic] = qos
        self._client.subscribe(topic, qos=qos)

    def is_connected(self) -> bool:
        return self._client.is_connected()

    def publish(self, topic: str, payload: dict, qos: int = 0) -> None:
        self._client.publish(topic, json.dumps(payload), qos=qos)

    def disconnect(self) -> None:
        self._client.loop_stop()
        self._client.disconnect()
