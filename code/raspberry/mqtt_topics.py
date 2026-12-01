"""The MQTT topics. Single source of truth — import this module instead of
retyping topic strings anywhere (and keep webapp/src/mqtt.js and the
ESP32's main.cpp in step with it)."""

NODE_LIGHT = "bookcheckin/node/light"          # ESP32 -> broker: {"lux": float, "ts": float}
NODE_PRESENCE = "bookcheckin/node/presence"    # ESP32 -> broker: {"present": bool, "ts": float}
# ESP32 -> broker, retained: what the actuators are ACTUALLY set to.
#   {"tilt": int, "tilt_now": int, "light_on": bool, "brightness": int}
# "tilt" is the TARGET (acknowledged at once); "tilt_now" is where the servo really is,
# walking toward it in small steps so the taped-on camera isn't jerked.
NODE_ACTUATOR_STATE = "bookcheckin/node/actuator_state"
# ESP32 -> broker, every 10 s (not retained): the board's own heartbeat.
#   {"fw","uptime_s","rssi","ssid","ip","broker","heap","reset","mqtt_connects","mqtt_fails"}
# "reset":"BROWNOUT" means the supply sagged under the servo / light ring.
NODE_STATUS = "bookcheckin/node/status"

# Website (Admin tab) -> everyone, RETAINED. The "test mode" system lock:
#   {"locked": bool, "reason": str, "by": "admin", "ts": epoch, "expires_at": epoch}
# While locked (and not past expires_at) the gateway ignores PIR triggers and
# refuses real scans, and the kiosk shows a maintenance screen, so an admin can
# exercise each component without the automation moving things underneath them.
# expires_at makes a forgotten lock release itself.
SYSTEM_LOCK = "bookcheckin/system/lock"
# Website (Admin tab) -> everyone, RETAINED: scan rules the admin can change live.
#   {"pir_window_s": 60..600}   how long after the PIR saw someone arrive a settled book
#                               may still be scanned (default 300 = 5 min). The gateway
#                               clamps it to 1-10 min. See presence_logic.PirGate.
SYSTEM_SETTINGS = "bookcheckin/system/settings"
# Website (Admin tab) -> broker, RETAINED: the last "Component tests" results, so
# they can be read from outside the browser (webapp/scripts/selftest.mjs prints them).
SYSTEM_TEST_REPORT = "bookcheckin/system/test_report"

# Pi -> broker: {"mm","thickness_mm","filtered_mm","baseline_mm","calibrated","state",
#   "pir":{"window_s","present","last_arrival_age_s","allows"},"ts"} (HC-SR04 + book detector + PIR gate)
GATEWAY_THICKNESS = "bookcheckin/gateway/thickness"
# Pi -> broker: {"ax","ay","az","gx","gy","gz","vibration","tilt_deg","ts"}
# tilt_deg is the camera plane's measured angle (the MPU6050 rides on it).
GATEWAY_VIBRATION = "bookcheckin/gateway/vibration"

VISION_RESULT = "bookcheckin/vision/result"    # Pi -> broker: scan result, see decision_engine.handle_scan
# -> broker -> ESP32. Every field optional, any combination:
#   {"tilt": -30..30}                            - MG90S camera-plane angle (deg, 0 = level).
#                                                  Pi auto-sweep, or the Admin tab.
#   {"light": {"on": bool, "brightness": 0-120}} - WS2812B ring on the plane (the
#                                                  ESP32 clamps above 120 to protect
#                                                  the 5 V rail). Pi turns it on for
#                                                  a scan; Admin tab by hand.
ACTUATOR_CMD = "bookcheckin/actuator/cmd"

ALL_TOPICS = [
    NODE_LIGHT,
    NODE_PRESENCE,
    NODE_ACTUATOR_STATE,
    NODE_STATUS,
    SYSTEM_LOCK,
    SYSTEM_SETTINGS,
    SYSTEM_TEST_REPORT,
    GATEWAY_THICKNESS,
    GATEWAY_VIBRATION,
    VISION_RESULT,
    ACTUATOR_CMD,
]
