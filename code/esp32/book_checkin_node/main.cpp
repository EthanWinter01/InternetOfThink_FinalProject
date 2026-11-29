/*
 * ESP32-S3 Sensor Node — Book Check-In
 *
 * Reads LDR (ambient light) + PIR (presence), publishes both over WiFi
 * MQTT, drives the SG90 return gate on command from the Pi's decision
 * engine, and drives a two-colour status LED (red while a scan is in
 * progress, green once it finishes) on the same command channel.
 * MG90S is wired to GPIO7 as a spare — see driveServo() to swap it in.
 *
 * Pin map (confirmed against the ESP32-S3-DevKitC-1 official pinout —
 * see the design artifact's Pin map section):
 *   LDR divider midpoint -> GPIO4  (ADC1_CH3 — ADC1 stays usable with WiFi on)
 *   PIR OUT               -> GPIO6
 *   SG90 signal            -> GPIO5  (LEDC PWM, routes to any GPIO)
 *   MG90S signal (spare)    -> GPIO7
 *   Status LED, red anode   -> GPIO15
 *   Status LED, green anode -> GPIO16
 *   Both servos' power     -> external 5V rail, common GND with the board
 *     (NOT the devkit's own regulator — two servos can brown it out)
 *
 * The status LED is a patron-facing convenience, not the graded
 * actuator (req. #5 excludes LEDs) — that's still the servo gate.
 *
 * Avoid GPIO0/3/45/46 (strapping pins) and GPIO19/20 (native USB) for
 * anything else you add later.
 *
 * Libraries (Arduino Library Manager): PubSubClient, ArduinoJson, ESP32Servo
 */
#include <Arduino.h>
#include <WiFi.h>
#include <ESPmDNS.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <ESP32Servo.h>
#include "secrets.h"

// Forward declarations — a .cpp (unlike an .ino) doesn't auto-generate
// prototypes, and onMqttMessage() calls these before they're defined.
void driveServo(int angle);
void setLed(bool red, bool green);

// ---- Pins ----
constexpr int PIN_LDR = 4;
constexpr int PIN_PIR = 6;
constexpr int PIN_SERVO_GATE = 5;    // SG90
constexpr int PIN_SERVO_SPARE = 7;   // MG90S, unwired to logic by default
constexpr int PIN_LED_RED = 15;
constexpr int PIN_LED_GREEN = 16;

// ---- Topics (must match raspberry/mqtt_topics.py) ----
constexpr char TOPIC_LIGHT[] = "bookcheckin/node/light";
constexpr char TOPIC_PRESENCE[] = "bookcheckin/node/presence";
constexpr char TOPIC_ACTUATOR_CMD[] = "bookcheckin/actuator/cmd";

// ---- Gate servo angles + timed auto-close ----
constexpr int GATE_CLOSED_ANGLE = 0;
constexpr int GATE_OPEN_ANGLE = 90;
constexpr unsigned long GATE_OPEN_DURATION_MS = 2000;

// How long the LED stays green after a scan finishes before going dark
// again, ready to show red on the next one. Red has no timeout — it's
// bounded by the scan itself and a "green" command always follows it.
constexpr unsigned long LED_GREEN_DURATION_MS = 3000;

// ---- Timing ----
constexpr unsigned long LIGHT_PUBLISH_INTERVAL_MS = 2000;
// PIR must read the SAME new value for this long before it's accepted —
// not just "300ms since the last accepted change", which let a single
// noisy sample through immediately.
constexpr unsigned long PIR_STABLE_MS = 300;
// HC-SR501-style PIR modules are known to fire randomly for the first
// 30-60s after power-up while they calibrate — ignore the sensor until then.
constexpr unsigned long PIR_IGNORE_BOOT_MS = 60000;
// Re-announce the current presence state periodically regardless of
// whether it changed, so a state change that happened while MQTT was
// briefly disconnected isn't lost forever once it reconnects.
constexpr unsigned long PIR_HEARTBEAT_MS = 10000;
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
Servo gateServo;

bool lastPirState = false;
bool pirCandidateState = false;
unsigned long pirCandidateSinceMs = 0;
unsigned long lastPirHeartbeatMs = 0;
unsigned long lastLightPublishMs = 0;
// Initialized to "now - interval" (via unsigned wraparound) rather than 0,
// so the very first connectWiFi()/connectMqtt() call in loop() isn't
// blocked by the retry-interval gate for a full interval after boot.
unsigned long lastWifiAttemptMs = 0 - WIFI_RETRY_INTERVAL_MS;
bool wifiBeginIssued = false;
unsigned long lastMqttAttemptMs = 0 - MQTT_RETRY_INTERVAL_MS;

bool gateIsOpen = false;
unsigned long gateOpenedAtMs = 0;

bool ledGreenOn = false;
unsigned long ledGreenOnAtMs = 0;

float estimateLux(int raw) {
  // Placeholder curve, not a real lux meter. Good enough to threshold
  // "dark enough to need supplemental light", bad for an absolute chart
  // until calibrated.
  float frac = raw / 4095.0f;
  return LDR_CAL_K * pow(frac, LDR_CAL_GAMMA);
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
    Serial.println("[wifi] connecting...");
    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    wifiBeginIssued = true;
  } else {
    // ...and after that, nudge the existing attempt instead of
    // restarting it. WiFi.reconnect() reuses the stored credentials.
    Serial.println("[wifi] still not connected, reconnecting...");
    WiFi.reconnect();
  }
}

void onMqttMessage(char* topic, byte* payload, unsigned int length) {
  StaticJsonDocument<128> doc;
  DeserializationError err = deserializeJson(doc, payload, length);
  if (err) {
    Serial.println("[mqtt] bad JSON payload, dropped");
    return;
  }

  if (strcmp(topic, TOPIC_ACTUATOR_CMD) == 0) {
    const char* gate = doc["gate"] | "";
    if (strcmp(gate, "open") == 0) {
      driveServo(GATE_OPEN_ANGLE);
      gateIsOpen = true;
      gateOpenedAtMs = millis();
      Serial.println("[gate] opening");
    } else if (strcmp(gate, "closed") == 0) {
      driveServo(GATE_CLOSED_ANGLE);
      gateIsOpen = false;
      Serial.println("[gate] closing (explicit)");
    }

    const char* led = doc["led"] | "";
    if (strcmp(led, "red") == 0) {
      setLed(true, false);
      ledGreenOn = false;
    } else if (strcmp(led, "green") == 0) {
      setLed(false, true);
      ledGreenOn = true;
      ledGreenOnAtMs = millis();
    }
  }
}

void driveServo(int angle) {
  gateServo.write(angle);
}

void setLed(bool red, bool green) {
  digitalWrite(PIN_LED_RED, red ? HIGH : LOW);
  digitalWrite(PIN_LED_GREEN, green ? HIGH : LOW);
}

// The Pi's LAN IP changes between networks / reboots, so look it up by its
// mDNS name (e.g. "pi-6633103221" -> pi-6633103221.local) instead of
// hard-coding it. Falls back to MQTT_BROKER_IP if the lookup fails (mDNS is
// multicast — some campus/guest networks block it). The lookup blocks for up
// to ~1s, so it only runs when we have no address yet or after repeated
// connect failures, not on every retry.
IPAddress brokerIp;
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
  // (and queues QoS>=1 messages) across a reconnect, so a gate command
  // published while this board is mid-reconnect isn't simply lost.
  if (mqtt.connect("esp32-book-checkin-node", nullptr, nullptr, nullptr, 0, false, nullptr, false)) {
    Serial.println("[mqtt] connected");
    mqtt.subscribe(TOPIC_ACTUATOR_CMD, 1);  // QoS 1: at-least-once for the gate command
  } else {
    Serial.print("[mqtt] failed, rc=");
    Serial.println(mqtt.state());
    mqttFailCount++;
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

  pinMode(PIN_PIR, INPUT);
  pinMode(PIN_LED_RED, OUTPUT);
  pinMode(PIN_LED_GREEN, OUTPUT);
  setLed(false, false);  // dark until the first scan starts
  analogReadResolution(12);  // 0-4095, matches the design doc's ADC assumption

  // LEDC-based PWM via ESP32Servo — works on any GPIO, no fixed servo pin.
  gateServo.setPeriodHertz(50);
  gateServo.attach(PIN_SERVO_GATE, 500, 2400);
  gateServo.write(GATE_CLOSED_ANGLE);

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
      Serial.printf("[debug] t=%lus pir_pin=%d%s ldr_raw=%d wifi=%d mqtt=%d\n",
                    now / 1000, digitalRead(PIN_PIR),
                    now > PIR_IGNORE_BOOT_MS ? "" : " (PIR warming up, ignored)",
                    analogRead(PIN_LDR), WiFi.status() == WL_CONNECTED, mqtt.connected());
    }
    if (mqtt.connected()) publishLight();
  }

  // Gate auto-close — SG90 is a latch, not a held-open door
  if (gateIsOpen && (now - gateOpenedAtMs > GATE_OPEN_DURATION_MS)) {
    driveServo(GATE_CLOSED_ANGLE);
    gateIsOpen = false;
    Serial.println("[gate] auto-closed");
  }

  // LED auto-off — green means "just finished", not "stay lit forever"
  if (ledGreenOn && (now - ledGreenOnAtMs > LED_GREEN_DURATION_MS)) {
    setLed(false, false);
    ledGreenOn = false;
  }
}
