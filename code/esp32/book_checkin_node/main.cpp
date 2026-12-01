/*
 * ESP32-S3 Sensor Node — Book Check-In
 *
 * Reads LDR (ambient light) + PIR (presence) and publishes both over WiFi
 * MQTT. Drives the ROTATING CAMERA PLANE and its light ring on command:
 *
 *   - MG90S servo (the only servo in the build) tilts the camera plane
 *     -30..+30 deg along the runway (0 = level), so a book placed low on the runway still
 *     comes into view. The plane carries the camera, the MPU6050 (the Pi
 *     reads it to confirm the angle actually reached) and the light ring.
 *     The camera is held on by double-sided tape, so the servo never jumps to
 *     a new angle: it walks there in small steps (TILT_STEP_DEG / TILT_STEP_MS).
 *   - WCMCU-2812B-32 (32x WS2812B, white) on the plane lights the cover.
 *
 * Commands arrive on bookcheckin/actuator/cmd from the Pi's auto-sweep and
 * from the website's Admin tab. The board reports what it actually set on
 * bookcheckin/node/actuator_state, and a heartbeat (firmware version, Wi-Fi
 * signal, IP, uptime, reset reason) on bookcheckin/node/status every 10 s.
 *
 * Pin map (ESP32-S3-DevKitC-1):
 *   LDR divider midpoint  -> GPIO4   (ADC1_CH3 — ADC1 stays usable with WiFi on)
 *   PIR OUT               -> GPIO6
 *   MG90S signal          -> GPIO7   (LEDC PWM via ESP32Servo)
 *   WS2812B DIN           -> GPIO17  (330 ohm series resistor recommended)
 *   Servo + light ring power -> external 5V rail, common GND with the board
 *     (NOT the devkit's own regulator — the ring alone can pull >1 A)
 *
 * Avoid GPIO0/3/45/46 (strapping), GPIO19/20 (native USB) and GPIO35-37
 * (octal PSRAM on the N16R8) for anything else you add later.
 *
 * Libraries (platformio.ini): PubSubClient, ArduinoJson v6, ESP32Servo,
 * Adafruit NeoPixel
 */
#include <Arduino.h>
#include <WiFi.h>
#include <esp_system.h>   // esp_reset_reason(): tells us about brownouts
#include <ESPmDNS.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <ESP32Servo.h>
#include <Adafruit_NeoPixel.h>
#include "secrets.h"

// Forward declarations — a .cpp (unlike an .ino) doesn't auto-generate
// prototypes, and onMqttMessage() calls these before they're defined.
void setTilt(int angle);
void setLight(bool on, int brightness);
void tiltUpdate();
void publishActuatorState();
void publishStatus();

// Bump when you flash a change, so the Pi / selftest can tell which build is
// actually running (it's in every node/status heartbeat and the boot banner).
constexpr char FW_VERSION[] = "2026.11.30-slew";

// ---- Pins ----
constexpr int PIN_LDR = 4;
constexpr int PIN_PIR = 6;
constexpr int PIN_SERVO_TILT = 7;    // MG90S
constexpr int PIN_LIGHT_RING = 17;   // WCMCU-2812B-32 DIN

// ---- Topics (must match raspberry/mqtt_topics.py) ----
constexpr char TOPIC_LIGHT[] = "bookcheckin/node/light";
constexpr char TOPIC_PRESENCE[] = "bookcheckin/node/presence";
constexpr char TOPIC_ACTUATOR_CMD[] = "bookcheckin/actuator/cmd";
constexpr char TOPIC_ACTUATOR_STATE[] = "bookcheckin/node/actuator_state";
constexpr char TOPIC_STATUS[] = "bookcheckin/node/status";

// ---- Camera tilt ----
// Mechanical range of the plane. Commands outside it are clamped, never
// obeyed — past ~30 deg the plane hits the box wall.
constexpr int TILT_MIN = -30;
constexpr int TILT_MAX = 30;
// Servo angle that holds the plane level (tilt 0). A servo only takes
// 0-180, so tilt -30..+30 is written as TILT_SERVO_CENTER-30..+30. Adjust
// this if the horn isn't mounted so that 90 is level.
constexpr int TILT_SERVO_CENTER = 90;
// The camera is stuck to the plane with double-sided tape, which a quick swing
// could tear off. So setTilt() only sets a TARGET, and tiltUpdate() walks the
// servo there TILT_STEP_DEG at a time, one step every TILT_STEP_MS:
// 1 deg / 30 ms ~ 33 deg/s, so a full 60 deg swing takes ~1.8 s. Make it
// gentler by lowering the step or raising the interval. Keep
// TILT_SLEW_DEG_S in raspberry/config.py in step with this.
constexpr int TILT_STEP_DEG = 1;
constexpr unsigned long TILT_STEP_MS = 30;

// ---- Light ring ----
constexpr int LIGHT_NUM_PIXELS = 32;
// 32 pixels at full white is ~1.9 A on the 5V rail. Commands above this
// are clamped. Raise it only if the supply is rated for it.
constexpr int LIGHT_MAX_BRIGHTNESS = 120;
constexpr int LIGHT_DEFAULT_BRIGHTNESS = 120;

// ---- Timing ----
constexpr unsigned long LIGHT_PUBLISH_INTERVAL_MS = 2000;
// PIR must read the SAME new value for this long before it's accepted —
// not just "300ms since the last accepted change", which let a single
// noisy sample through immediately. 1 s (was 0.3 s): a person walking past the
// desk is not someone standing at it. The Pi also only reacts to a RISING edge,
// never to the 10 s heartbeat below, which just re-states the current value.
constexpr unsigned long PIR_STABLE_MS = 1000;
// HC-SR501-style PIR modules are known to fire randomly for the first
// 30-60s after power-up while they calibrate — ignore the sensor until then.
constexpr unsigned long PIR_IGNORE_BOOT_MS = 60000;
// Re-announce the current presence state periodically regardless of
// whether it changed, so a state change that happened while MQTT was
// briefly disconnected isn't lost forever once it reconnects.
constexpr unsigned long PIR_HEARTBEAT_MS = 10000;
constexpr unsigned long ACTUATOR_STATE_HEARTBEAT_MS = 10000;
constexpr unsigned long STATUS_HEARTBEAT_MS = 10000;
constexpr unsigned long WIFI_RETRY_INTERVAL_MS = 5000;
constexpr unsigned long MQTT_RETRY_INTERVAL_MS = 3000;

// Bench testing without the Pi: print raw sensor values to Serial every
// LIGHT_PUBLISH_INTERVAL_MS regardless of WiFi/MQTT state. Set false once
// everything is wired and talking to the broker.
constexpr bool DEBUG_SERIAL = true;

// TODO (design log, decision 7): calibrate against known light levels.
// Placeholder maps raw 0-4095 to an approximate lux range — replace the
// two constants once you've measured a couple of reference points.
constexpr float LDR_CAL_K = 500.0f;
constexpr float LDR_CAL_GAMMA = 1.4f;

WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);
Servo tiltServo;
Adafruit_NeoPixel ring(LIGHT_NUM_PIXELS, PIN_LIGHT_RING, NEO_GRB + NEO_KHZ800);

bool lastPirState = false;
bool pirCandidateState = false;
unsigned long pirCandidateSinceMs = 0;
unsigned long lastPirHeartbeatMs = 0;
unsigned long lastLightPublishMs = 0;
unsigned long lastActuatorStateMs = 0;
unsigned long lastStatusMs = 0;
unsigned long mqttConnectCount = 0;   // how many times we (re)connected to the broker
unsigned long mqttFailTotal = 0;      // failed connect attempts since boot
IPAddress brokerIp;                   // where we're connecting (set by resolveBrokerIfNeeded)
// Initialized to "now - interval" (via unsigned wraparound) rather than 0,
// so the very first connectWiFi()/connectMqtt() call in loop() isn't
// blocked by the retry-interval gate for a full interval after boot.
unsigned long lastWifiAttemptMs = 0 - WIFI_RETRY_INTERVAL_MS;
bool wifiBeginIssued = false;
unsigned long lastMqttAttemptMs = 0 - MQTT_RETRY_INTERVAL_MS;

// What the actuators are actually set to — reported on actuator_state.
int tiltAngle = 0;                    // the TARGET: what the last command asked for (this is what gets acknowledged)
int tiltNow = 0;                      // where the servo actually is right now, walking toward tiltAngle
unsigned long lastTiltStepMs = 0;
bool lightOn = false;
int lightBrightness = LIGHT_DEFAULT_BRIGHTNESS;

float estimateLux(int raw) {
  // Placeholder curve, not a real lux meter. Good enough to threshold
  // "dark enough to need supplemental light", bad for an absolute chart
  // until calibrated.
  float frac = raw / 4095.0f;
  return LDR_CAL_K * pow(frac, LDR_CAL_GAMMA);
}

// Plain-language reading of WiFi.status(), because "still not connected" on its
// own never says why. The two that bite hotspot users are NO_SSID_AVAIL and
// CONNECT_FAILED.
const char* wifiStatusHint(wl_status_t st) {
  switch (st) {
    case WL_NO_SSID_AVAIL:   return "SSID not found - wrong name, out of range, or the hotspot is on 5 GHz (ESP32 is 2.4 GHz ONLY)";
    case WL_CONNECT_FAILED:  return "connect failed - wrong password, or the AP refused the board";
    case WL_CONNECTION_LOST: return "connection lost";
    case WL_DISCONNECTED:    return "not associated yet (still trying, or just dropped)";
    case WL_IDLE_STATUS:     return "idle (starting up)";
    default:                 return "other";
  }
}

void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  unsigned long now = millis();
  if (now - lastWifiAttemptMs < WIFI_RETRY_INTERVAL_MS) return;
  lastWifiAttemptMs = now;

  if (!wifiBeginIssued) {
    // First attempt only: calling WiFi.begin() again every retry interval
    // while a connection attempt is still in flight restarts it from
    // scratch, so on a slow AP (hotspot, campus Wi-Fi) it could never
    // finish. Issue begin() exactly once...
    Serial.printf("[wifi] connecting to \"%s\" ...\n", WIFI_SSID);
    WiFi.mode(WIFI_STA);

    // One-time scan (blocks ~2-4 s at boot) so the log shows exactly what
    // the board can see: is the target SSID there, how strong, which channel.
    Serial.println("[wifi] scanning 2.4 GHz networks...");
    int n = WiFi.scanNetworks();
    bool found = false;
    for (int i = 0; i < n; i++) {
      bool match = WiFi.SSID(i) == WIFI_SSID;
      found = found || match;
      Serial.printf("[wifi-scan] %s \"%s\"  rssi=%d dBm  ch=%d\n", match ? "->" : "  ",
                    WiFi.SSID(i).c_str(), WiFi.RSSI(i), WiFi.channel(i));
    }
    if (n <= 0) Serial.println("[wifi-scan] no networks seen at all (antenna/power problem?)");
    else if (!found) Serial.printf("[wifi-scan] \"%s\" NOT in the list (5 GHz-only, hidden, or out of range)\n", WIFI_SSID);
    WiFi.scanDelete();

    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    wifiBeginIssued = true;
  } else {
    // ...and after that, nudge the existing attempt instead of
    // restarting it. WiFi.reconnect() reuses the stored credentials.
    wl_status_t st = WiFi.status();
    Serial.printf("[wifi] still not connected (status %d: %s), reconnecting...\n", (int)st, wifiStatusHint(st));
    WiFi.reconnect();
  }
}

/*
 * actuator/cmd payload — every field optional, any combination allowed:
 *   {"tilt": -30..30}                             camera plane angle, degrees (0 = level) — reached in small steps
 *   {"light": {"on": true, "brightness": 0-120}}  light ring (brightness optional; above 120 is clamped)
 */
void onMqttMessage(char* topic, byte* payload, unsigned int length) {
  if (strcmp(topic, TOPIC_ACTUATOR_CMD) != 0) return;

  StaticJsonDocument<256> doc;
  DeserializationError err = deserializeJson(doc, payload, length);
  if (err) {
    Serial.println("[mqtt] bad JSON payload, dropped");
    return;
  }

  bool changed = false;

  if (doc["tilt"].is<float>()) {  // true for integer JSON numbers too
    setTilt((int)lroundf(doc["tilt"].as<float>()));
    changed = true;
  }

  JsonVariant light = doc["light"];
  if (!light.isNull()) {
    bool on = light["on"] | lightOn;
    int brightness = light["brightness"] | lightBrightness;
    setLight(on, brightness);
    changed = true;
  }

  if (changed) publishActuatorState();
}

void setTilt(int angle) {
  tiltAngle = constrain(angle, TILT_MIN, TILT_MAX);
  Serial.printf("[tilt] target %d deg (now %d) — walking there %d deg per %lu ms\n", tiltAngle, tiltNow, TILT_STEP_DEG, TILT_STEP_MS);
}

// Called from loop(): move the servo one small step toward the target. When it
// arrives, report the final position once.
void tiltUpdate() {
  if (tiltNow == tiltAngle) return;
  unsigned long now = millis();
  if (now - lastTiltStepMs < TILT_STEP_MS) return;
  lastTiltStepMs = now;
  int diff = tiltAngle - tiltNow;
  tiltNow += (abs(diff) <= TILT_STEP_DEG) ? diff : (diff > 0 ? TILT_STEP_DEG : -TILT_STEP_DEG);
  tiltServo.write(TILT_SERVO_CENTER + tiltNow);
  if (tiltNow == tiltAngle) publishActuatorState();
}

void setLight(bool on, int brightness) {
  lightOn = on;
  lightBrightness = constrain(brightness, 0, LIGHT_MAX_BRIGHTNESS);
  if (lightOn) {
    ring.setBrightness(lightBrightness);
    ring.fill(ring.Color(255, 255, 255));
  } else {
    ring.clear();
  }
  ring.show();
  Serial.printf("[light] %s, brightness %d\n", lightOn ? "on" : "off", lightBrightness);
}

const char* resetReasonName() {
  switch (esp_reset_reason()) {
    case ESP_RST_POWERON:  return "poweron";
    case ESP_RST_SW:       return "software";
    case ESP_RST_PANIC:    return "panic";
    case ESP_RST_INT_WDT:  return "int_wdt";
    case ESP_RST_TASK_WDT: return "task_wdt";
    case ESP_RST_WDT:      return "wdt";
    case ESP_RST_BROWNOUT: return "BROWNOUT";   // supply sagged: servo / ring on the board's own 5 V
    case ESP_RST_DEEPSLEEP: return "deepsleep";
    default:               return "other";
  }
}

// Heartbeat for the Pi / selftest: proves the board is on Wi-Fi and the broker,
// says which firmware is running, and carries the clues that matter when it
// misbehaves (signal, reconnects, why it last rebooted).
void publishStatus() {
  if (!mqtt.connected()) return;
  StaticJsonDocument<384> doc;
  doc["fw"] = FW_VERSION;
  doc["uptime_s"] = millis() / 1000;
  doc["rssi"] = WiFi.RSSI();
  doc["ssid"] = WiFi.SSID();
  doc["ip"] = WiFi.localIP().toString();
  doc["broker"] = brokerIp.toString();
  doc["heap"] = ESP.getFreeHeap();
  doc["reset"] = resetReasonName();
  doc["mqtt_connects"] = mqttConnectCount;
  doc["mqtt_fails"] = mqttFailTotal;
  char buf[384];
  size_t n = serializeJson(doc, buf);
  mqtt.publish(TOPIC_STATUS, (const uint8_t*)buf, n, false);
  lastStatusMs = millis();
}

void publishActuatorState() {
  if (!mqtt.connected()) return;
  StaticJsonDocument<160> doc;
  doc["tilt"] = tiltAngle;          // target (what was commanded; acknowledged at once)
  doc["tilt_now"] = tiltNow;        // where the servo is right now, walking toward it
  doc["light_on"] = lightOn;
  doc["brightness"] = lightBrightness;
  char buf[160];
  size_t n = serializeJson(doc, buf);
  // Retained, so a page that opens later still sees the current state.
  mqtt.publish(TOPIC_ACTUATOR_STATE, (const uint8_t*)buf, n, true);
  lastActuatorStateMs = millis();
}

// The Pi's LAN IP changes between networks / reboots, so look it up by its
// mDNS name (e.g. "pi-6633103221" -> pi-6633103221.local) instead of
// hard-coding it. Falls back to MQTT_BROKER_IP if the lookup fails (mDNS is
// multicast — some campus/guest networks block it). The lookup blocks for up
// to ~1s, so it only runs when we have no address yet or after repeated
// connect failures, not on every retry.
bool brokerIpKnown = false;
int mqttFailCount = 0;
bool mdnsStarted = false;

void resolveBrokerIfNeeded() {
  if (brokerIpKnown && mqttFailCount < 3) return;
  mqttFailCount = 0;

  IPAddress fallback;
  fallback.fromString(MQTT_BROKER_IP);
  brokerIp = fallback;
  brokerIpKnown = true;

#ifdef MQTT_BROKER_HOSTNAME
  if (!mdnsStarted) mdnsStarted = MDNS.begin("esp32-book-checkin");
  if (mdnsStarted) {
    IPAddress found = MDNS.queryHost(MQTT_BROKER_HOSTNAME, 1000);
    if (found != IPAddress(0, 0, 0, 0)) {
      brokerIp = found;
      Serial.printf("[mdns] %s.local -> %s\n", MQTT_BROKER_HOSTNAME, found.toString().c_str());
    } else {
      Serial.printf("[mdns] lookup of %s.local failed, using MQTT_BROKER_IP\n", MQTT_BROKER_HOSTNAME);
    }
  }
#endif
  mqtt.setServer(brokerIp, MQTT_BROKER_PORT);
}

void connectMqtt() {
  if (mqtt.connected()) return;
  unsigned long now = millis();
  if (now - lastMqttAttemptMs < MQTT_RETRY_INTERVAL_MS) return;
  lastMqttAttemptMs = now;

  resolveBrokerIfNeeded();
  Serial.printf("[mqtt] connecting to %s (this board: %s)\n",
                brokerIp.toString().c_str(), WiFi.localIP().toString().c_str());
  // cleanSession=false: the broker remembers this client's subscription
  // (and queues QoS>=1 messages) across a reconnect, so a tilt command
  // published while this board is mid-reconnect isn't simply lost.
  if (mqtt.connect("esp32-book-checkin-node", nullptr, nullptr, nullptr, 0, false, nullptr, false)) {
    Serial.println("[mqtt] connected");
    mqttConnectCount++;
    mqtt.subscribe(TOPIC_ACTUATOR_CMD, 1);
    publishStatus();
    publishActuatorState();
  } else {
    Serial.print("[mqtt] failed, rc=");
    Serial.println(mqtt.state());
    mqttFailCount++;
    mqttFailTotal++;
  }
}

void publishLight() {
  int raw = analogRead(PIN_LDR);
  float lux = estimateLux(raw);

  StaticJsonDocument<96> doc;
  doc["raw"] = raw;
  doc["lux"] = lux;
  char buf[96];
  size_t n = serializeJson(doc, buf);
  mqtt.publish(TOPIC_LIGHT, (const uint8_t*)buf, n, false);
}

void publishPresence(bool present) {
  StaticJsonDocument<64> doc;
  doc["present"] = present;
  char buf[64];
  size_t n = serializeJson(doc, buf);
  mqtt.publish(TOPIC_PRESENCE, (const uint8_t*)buf, n, false);
}

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.printf("\n=== Book Check-In node · fw %s · reset: %s ===\n", FW_VERSION, resetReasonName());
  if (esp_reset_reason() == ESP_RST_BROWNOUT) {
    Serial.println("!! last reset was a BROWNOUT: the supply sagged. Power the servo and light ring from the external 5 V rail, share GND, and add a 470-1000 uF capacitor across it.");
  }

  pinMode(PIN_PIR, INPUT);
  analogReadResolution(12);  // 0-4095, matches the design doc's ADC assumption

  ring.begin();
  setLight(false, LIGHT_DEFAULT_BRIGHTNESS);

  // LEDC-based PWM via ESP32Servo — works on any GPIO, no fixed servo pin.
  // MG90S pulse range is ~500-2400 us for 0-180 deg.
  tiltServo.setPeriodHertz(50);
  tiltServo.attach(PIN_SERVO_TILT, 500, 2400);
  tiltServo.write(TILT_SERVO_CENTER);   // start level. (The very first write can't be gentle: the board
  tiltNow = 0;                          // doesn't know where the plane was when it powered up.)
  setTilt(0);

  connectWiFi();
  mqtt.setServer(MQTT_BROKER_IP, MQTT_BROKER_PORT);
  mqtt.setCallback(onMqttMessage);
}

void loop() {
  connectWiFi();
  if (WiFi.status() == WL_CONNECTED) {
    connectMqtt();
    if (mqtt.connected()) {
      mqtt.loop();
    }
  }

  tiltUpdate();    // one small servo step toward the target, if it isn't there yet

  unsigned long now = millis();

  // PIR: ignore the sensor during its post-power-up calibration window,
  // then require a candidate reading to hold steady for PIR_STABLE_MS
  // before accepting it (a single noisy sample no longer flips state
  // immediately), and heartbeat the current state periodically so a
  // change that happened while MQTT was briefly down still gets announced.
  if (now > PIR_IGNORE_BOOT_MS) {
    bool pirRaw = digitalRead(PIN_PIR) == HIGH;
    if (pirRaw != pirCandidateState) {
      pirCandidateState = pirRaw;
      pirCandidateSinceMs = now;
    } else if (pirCandidateState != lastPirState && (now - pirCandidateSinceMs) > PIR_STABLE_MS) {
      lastPirState = pirCandidateState;
      if (DEBUG_SERIAL) Serial.printf("[pir] presence changed -> %s\n", lastPirState ? "PRESENT" : "none");
      if (mqtt.connected()) publishPresence(lastPirState);
    }
  }
  // Debug: report every raw edge on the PIR pin immediately, even during
  // warm-up and even for pulses too short for the debounce above.
  if (DEBUG_SERIAL) {
    static int lastRawPir = -1;
    int rawNow = digitalRead(PIN_PIR);
    if (rawNow != lastRawPir) {
      lastRawPir = rawNow;
      Serial.printf("[pir-raw] pin GPIO%d -> %d\n", PIN_PIR, rawNow);
    }
  }
  if (now - lastPirHeartbeatMs > PIR_HEARTBEAT_MS) {
    lastPirHeartbeatMs = now;
    if (mqtt.connected()) publishPresence(lastPirState);
  }

  // LDR, on a fixed interval
  if (now - lastLightPublishMs > LIGHT_PUBLISH_INTERVAL_MS) {
    lastLightPublishMs = now;
    if (DEBUG_SERIAL) {
      Serial.printf("[debug] t=%lus pir_pin=%d%s ldr_raw=%d tilt=%d->%d light=%d wifi=%d mqtt=%d\n",
                    now / 1000, digitalRead(PIN_PIR),
                    now > PIR_IGNORE_BOOT_MS ? "" : " (PIR warming up, ignored)",
                    analogRead(PIN_LDR), tiltNow, tiltAngle, lightOn,
                    WiFi.status() == WL_CONNECTED, mqtt.connected());
    }
    if (mqtt.connected()) publishLight();
  }

  // Actuator state heartbeat, so the Admin tab recovers after a reconnect.
  if (now - lastActuatorStateMs > ACTUATOR_STATE_HEARTBEAT_MS) {
    publishActuatorState();
    lastActuatorStateMs = now;
  }

  // Status heartbeat: lets the Pi / selftest see this board is alive, which
  // firmware it runs, its Wi-Fi signal, and why it last rebooted.
  if (now - lastStatusMs > STATUS_HEARTBEAT_MS) {
    publishStatus();
    lastStatusMs = now;
  }
}
