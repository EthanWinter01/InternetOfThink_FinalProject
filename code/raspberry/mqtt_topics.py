"""The 6 MQTT topics from the design doc. Single source of truth —
import this module instead of retyping topic strings anywhere."""

NODE_LIGHT = "bookcheckin/node/light"          # ESP32 -> broker: {"lux": float, "ts": float}
NODE_PRESENCE = "bookcheckin/node/presence"    # ESP32 -> broker: {"present": bool, "ts": float}

GATEWAY_THICKNESS = "bookcheckin/gateway/thickness"   # Pi -> broker: {"mm": float, "ts": float} (HC-SR04)
GATEWAY_VIBRATION = "bookcheckin/gateway/vibration"   # Pi -> broker: {"ax","ay","az","gx","gy","gz","ts"}

VISION_RESULT = "bookcheckin/vision/result"    # Pi -> broker: scan result, see vision/pipeline.py
# Pi -> broker -> ESP32. Either field may be present on its own:
#   {"gate": "open"|"closed"}      - return gate servo
#   {"led": "red"|"green"}         - status LED: red while a scan is in
#                                     progress, green once it's finished
ACTUATOR_CMD = "bookcheckin/actuator/cmd"

ALL_TOPICS = [
    NODE_LIGHT,
    NODE_PRESENCE,
    GATEWAY_THICKNESS,
    GATEWAY_VIBRATION,
    VISION_RESULT,
    ACTUATOR_CMD,
]

# Webapp -> gateway control topic (a librarian confirming an overdue fine
# was paid). Not one of the 6 graded IoT-source topics above — it carries
# no sensor data, just a UI action — so it's kept out of ALL_TOPICS.
WEBAPP_PAY_FINE = "bookcheckin/webapp/pay_fine"
