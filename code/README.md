# Book Check-In — code

Matches the design artifact: https://claude.ai/artifact/AwVsVZNkbsA5Gek8CWtsPq

Three independent pieces, talking only over MQTT (+ a shared SQLite file
for `raspberry`/`webapp`, since they're meant to run on the same Pi):

## Identity: the QR code, not the cover

Each **physical copy** carries its own printed QR code (resting on the cover
— not glued). That value is the primary key. Three copies of one title are
three rows that share a `title` and differ in `bookid`.

The cover title is still read by Claude, but only to (a) suggest a title
when a new code is first seen and (b) warn when a loose card has ended up on
the wrong book. It is never an identifier. This matters because the two
mechanisms fail in opposite directions: OCR returns a plausible wrong answer
that nothing downstream can detect, while a QR either decodes to exactly the
encoded value or not at all.

```
raspberry/   Gateway + backend — camera, HC-SR04, MPU6050, QR decode,
             Claude OCR, Supabase client, MQTT. Needs picamera2 + real
             GPIO/I2C — only really runs on the Pi 5.

esp32/       Sensor node firmware (Arduino/PlatformIO) — LDR, PIR, SG90 gate,
             red/green status LED.

webapp/      Dashboard — Flask, reads SQLite + InfluxDB, subscribes to MQTT
             for live tiles. Pure Python — this is the one you CAN run
             fully on Windows right now.
```

## Dev now, deploy later

- **webapp/**: runs anywhere. `cd webapp && python -m venv .venv && .venv\Scripts\pip install -r requirements.txt && copy .env.example .env && .venv\Scripts\python app.py` then open http://127.0.0.1:5000 — it'll show empty states until a broker/DB exist, which is expected on Windows.
- **raspberry/**: write/edit here, but don't expect it to *run* here — `picamera2`, `board`/`busio` (I2C) all need real hardware. The hardware-touching imports are all lazy (inside functions, not at module top), so the code still imports and syntax-checks cleanly on Windows; `gateway_app.py` itself only runs on the Pi. Copy the whole `raspberry/` folder over once you're ready to test on the bench:
  ```
  scp -r raspberry internetofthink@pi-6633103221.local:~/book-checkin/
  ```
- **esp32/**: open the `code/esp32` folder in VS Code with the PlatformIO extension (config in `esp32/platformio.ini`, source is `esp32/book_checkin_node/main.cpp`), then Upload. Copy `secrets.h.example` to `secrets.h` and fill in your WiFi + the Pi's LAN IP. Libraries are pulled in by `platformio.ini` (`PubSubClient`, `ArduinoJson` v6, `ESP32Servo`). The source is a `.cpp`, so Arduino IDE can't open it directly — use PlatformIO.

## Before first run on the Pi

1. Install Mosquitto: `sudo apt install mosquitto mosquitto-clients`. **By default it only listens on localhost and refuses anonymous network clients** — fine for the Pi's own processes, but the ESP32 connecting over Wi-Fi will get refused forever (`rc=-2`) until you add a listener. Create `/etc/mosquitto/conf.d/lan.conf`:
   ```
   listener 1883 0.0.0.0
   allow_anonymous true
   ```
   then `sudo systemctl restart mosquitto`. (`allow_anonymous true` is fine for a bench/demo on a trusted network; don't ship it as-is to a public one.)
2. **Set the timezone and check NTP sync** — the Pi 5 has no battery-backed RTC, Raspberry Pi OS may default to a non-Thailand timezone, and a wrong/late clock skews every due-date and fine calculation:
   ```
   sudo timedatectl set-timezone Asia/Bangkok
   timedatectl show -p NTPSynchronized   # should say "yes" before you trust any fine amount
   ```
3. **Create the database.** In the Supabase dashboard, open the SQL Editor and run `code/supabase/schema.sql`. Then copy the project URL and the **service role** key from Project Settings → API into `raspberry/.env`.
4. `cd raspberry && python -m venv .venv --system-site-packages` (the `--system-site-packages` flag matters — `picamera2` comes from `apt`, not pip, and a venv without it can't see it) `&& .venv/bin/pip install -r requirements.txt`.
5. `chmod 600 raspberry/.env` — it holds the live Claude API key and the Supabase **service role** key, which bypasses row-level security; the default 644 from a plain `scp` is world-readable on a shared Pi.
6. `python raspberry/gateway_app.py` — starts the camera stream (`:8000/stream`), sensor polling, and the scan pipeline.
7. `python raspberry/ingest_worker.py` — separate process, writes telemetry into InfluxDB (only if `INFLUX_URL`/`INFLUX_TOKEN` are set in `.env` — otherwise it logs one warning and no-ops, so you can stand this up later without anything else breaking).
8. The webapp is being rewritten against Supabase — see "Status" below.

**Network note**: the ESP32 needs a Wi-Fi network that both (a) it can join with a plain SSID+password (`WiFi.begin()` can't do WPA2-Enterprise/captive portals) and (b) doesn't isolate clients from each other (some campus/eduroam-style networks block device-to-device traffic by design, which would silently prevent the ESP32 from ever reaching the Pi's broker regardless of Mosquitto's config). A phone hotspot or a travel router is the safe default for the bench and the demo.

**Before a public demo**: `raspberry/gateway_app.py`'s `/api/trigger` has no auth and will fire a real Claude API call on every POST — fine for bench testing, but don't leave it reachable on a network anyone else can reach without adding some protection first.

## Secrets

`raspberry/.env` already has the real Claude API key you gave me. **Treat
it as compromised and rotate it** in the Anthropic console once you're
done with initial setup — it was pasted into a chat session, which is
exactly the kind of exposure key-rotation hygiene exists for. `.env` is
gitignored; never commit it.

## Status

**The Pi side is migrated to QR identity + Supabase. The webapp is not yet** —
`webapp/` still reads the old SQLite file and will show empty tables until it
is rewritten around the five kiosk screens. That's the next piece of work.

### What changed, and why

The previous design derived `bookid` from the OCR'd cover title. Measured
against the 49-photo bench set, that resolved correctly **4 times in 49** —
and because `slugify_title()` stripped every non-ASCII character, all 29
untagged Arabic titles collapsed onto the single id `AUTO-UNKNOWN`. It also
could not distinguish copies of one title even in principle, which silently
closed the wrong loan when two copies existed.

Identity is now the QR value. The pieces that implemented the old scheme —
`vision/tag_detector.py`, `db/models.py`, `db/db.py` — are deleted rather
than fixed, and the borrow/return transaction moved into Postgres functions
that the website calls after a human confirms. **A scan no longer changes
any state by itself.**

### Verified

- QR decode against the real tagged-book photos with a printed card composited
  onto the cover: correct value in **~157 ms**, at 0°/15°/35°/90° rotation, on
  both the dark and the low-contrast cream cover.
- Refuses rather than guesses: no card → `no_qr_found`; two cards in frame →
  `multiple_qr_in_frame`. Never picks one at random.
- `handle_scan()` on all three paths (unreadable / unknown QR / known copy),
  including that an unconfigured Supabase does **not** get mistaken for "new
  book" and fire a paid OCR call on every scan.
- The title-mismatch heuristic against 11 real title pairs, covering both the
  dropped-volume-marker case (`الأم` vs `الأم (الجزء الأول)`, must not flag)
  and the shared-first-word case (`صحيح البخاري` vs `صحيح مسلم`, must flag).

### Not yet verified

- Anything touching real hardware: the camera, HC-SR04, MPU6050, the gate servo.
- A live Supabase round trip — `db/supabase_rest.py` is written against the
  PostgREST API but has not been run against the actual project yet.
- **Reviewed**: an Opus-driven pass read every file looking for races, resource leaks, and security issues. Fixed: a scan with no legible reading (empty plate, failed OCR, a false tag match on bare plate/glare) registering a permanent phantom book that every later failed read collapsed onto — now gated behind `MIN_SCAN_CONFIDENCE`, with a tagged-but-unreadable crop retried once on the full frame instead of giving up; silent background-thread death on the first exception; a double-trigger race between concurrent scans; the gate command being published before its DB transaction committed; an MPU6050 gyro-scale bug (divided by the wrong sensitivity for the configured range) plus torn multi-byte reads; an InfluxDB field-type conflict from whole-number floats; both apps' SQLITE_PATH resolving against the wrong working directory; the fine never actually being stored until payment (so the dashboard's "mark paid" button could never appear) and a payment made a day late being charged a recomputed, larger fine instead of the one quoted; an unauthenticated `pay_fine` message being able to force-close any loan including non-overdue ones; a stored-XSS hole in the dashboard (OCR text written into the DOM unescaped); the Werkzeug debugger being reachable on the LAN; a Flux-injection path in the history endpoint; the camera `<img>` pointing at the viewer's own machine instead of the Pi; and the ESP32's Wi-Fi reconnect logic restarting a connection attempt that was already in progress, plus its MQTT session/QoS not surviving a brief disconnect. Full findings are in the session transcript.
- **Left for you to decide, not auto-fixed**: `/api/trigger`'s lack of auth (see "before a public demo" above), and whether the PIR's new 10s heartbeat re-triggering a scan while someone lingers at the kiosk is desired behavior or should only fire on an actual presence change.
- **Written but not bench-tested** (needs the real hardware): `sensors/hcsr04_sensor.py`, `sensors/mpu6050_sensor.py`, `gateway_app.py`'s camera handling, the ESP32 firmware's red/green status LED. Expect some iteration once you're wiring this up for real.
- **Needs a decision from you before it's "real"**: the LDR lux-calibration constants in the firmware (flagged `TODO` right there), `MIN_SCAN_CONFIDENCE`'s default of 0.6, and `TITLE_MATCH_COVERAGE` in `decision_engine.py` (0.70, calibrated on a handful of pairs — widen it if the dashboard shows false mismatches).

## Vision pipeline — bench-tested against real book photos

`vision/pipeline.py` has actually been run against real photos from your sample set (not just synthetic/staged test cases) on the Pi, twice, 6 live Claude API calls total. Two real bugs surfaced this way that a code review alone wouldn't have caught:

1. **Haiku vs. Sonnet**: the first round (Haiku, no preprocessing) correctly suppressed 2/3 low-confidence reads, but the third was a confident-sounding **misread** — it called ornate Arabic calligraphy "Mongolian script." Switched the default model to `claude-sonnet-5-5` (`config.py`/`.env` — override with `ANTHROPIC_MODEL` if you want to A/B against Haiku once you have real accuracy numbers for req. 9.1, since Sonnet costs more per call). Second round (Sonnet + preprocessing) got a clean 0.95-confidence read of a real classical fiqh text and two well-reasoned low-confidence suppressions instead of a confident wrong guess.
2. **Forced `tool_choice` isn't supported on this model**: `claude_ocr.py` originally forced `tool_choice: {"type": "tool", ...}` for reliable structured output (works fine on Haiku) — Sonnet returned `400 tool_choice: type "tool" and "any" are not supported for this model`. Fixed by dropping the forced choice and relying on the system prompt instead (`"You must always respond by calling record_book_reading"`), which the existing no-tool-call fallback already handled gracefully.
3. **`max_tokens=256` was silently truncating Sonnet's response**: Sonnet uses extended thinking by default, which spends tokens from the same budget before the tool call — a live response used 444 thinking tokens alone and never reached the tool_use block, so the pipeline treated a real, answerable image as "model did not return a structured reading." Raised to `max_tokens=1024`.

**Preprocessing added** (`vision/preprocess.py`): CLAHE contrast enhancement + a conservative unsharp mask, applied to whatever crop is about to be OCR'd; a `CAMERA_ROTATION_DEGREES` fixed correction for if the rig ends up mounted rotated (separate from `correct_exif_orientation`, which only matters for file-based test photos — picamera2 frames have no EXIF to misread in the first place).

**New `reason_if_unclear` field**: the system prompt now explicitly asks the model to explain, concretely, why a low-confidence read is uncertain (blur, glare, rotation, ornate/ambiguous script, low light) instead of just returning a bare number. In practice this worked well — reasons like "photo is rotated 90°, glare on the gold lettering, letterforms ambiguous" are exactly the kind of qualitative detail requirement 9.2 wants, and they're actionable (e.g. the rotation calls turned out to be genuine — see below, not a pipeline bug).

**One open question from testing, not auto-resolved**: on legible covers, the model sometimes still reports "rotated ~90°" even after EXIF correction — verified against the actual source photos, and on at least one of them the photo is genuinely shot at an angle (not an EXIF-handling bug). Whether `CAMERA_ROTATION_DEGREES` ever needs to be non-zero depends on how the Camera Module 3 actually ends up mounted on the rig — not something to guess at from phone-photo testing.
