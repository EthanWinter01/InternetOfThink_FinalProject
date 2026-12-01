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

esp32/       Sensor node firmware (Arduino/PlatformIO) — LDR, PIR, MG90S
             camera-tilt servo, WS2812B light ring.

webapp/      React + Vite. The patron KIOSK (five screens, driven by
             Supabase Realtime), the librarian DASHBOARD, and an ADMIN tab
             for driving the servo and lights by hand. No backend —
             it talks to Supabase and to the MQTT broker directly. Runs
             fully on Windows.
```

## The rotating camera plane

There is **one servo, an MG90S** (ESP32 GPIO7), and it is not a gate. It
tilts a plane carrying the **camera**, the **MPU6050** and the
**WCMCU-2812B-32 light ring** (ESP32 GPIO17) between −30° and +30° along the runway (0° = level). A book
placed low on the runway can be out of view at 0°, so every scan sweeps:

```
light ring on
for angle in TILT_SWEEP (0, 10, 20, 30, -10, -20, -30):   # ordered to keep total travel small
    walk the servo to angle in small steps              # never one jump: the camera is taped on
    wait until the MPU6050 says the plane arrived or stopped moving
    capture, decode QR locally                          (no DB write)
    stop at the first angle that decodes
handle_scan() once on that frame                        -> one scan_event, as before
walk back to 0°, light off
```

**The servo never jumps.** The camera is stuck to the plane with double-sided tape,
which a fast swing could tear off, so every move is made in small steps: the Pi sends
2° every 60 ms (`TILT_PI_STEP_DEG` / `TILT_PI_STEP_S`) and the firmware walks the
servo 1° every 30 ms (`TILT_STEP_DEG` / `TILT_STEP_MS`) — about 33°/s, so a full 60°
swing takes ~2 s. Both limits apply, so it is gentle from any sender (Admin slider,
scan, tests) and even before the board is re-flashed.

The MPU6050 rides on the plane, so its pitch is the angle the plane
*actually* reached. Both numbers are published (`tilt_cmd`/`tilt_measured` on
`vision/result`, `tilt_deg` on `gateway/vibration`) and stored in InfluxDB, and
the Admin tab shows them side by side. Calibrate once the rig is built: set
`MPU_TILT_AXIS` (the plane gravity swings through as the plane turns: `xz`, `yz` or
`xy`, depending on how the MPU6050 is screwed on), `MPU_TILT_SIGN` and
`MPU_TILT_OFFSET_DEG` so a level plane reads 0°. You don't have to work it out:
`npm run selftest -- --active` (or the Admin tab's servo test) measures all three
planes and prints the three values to paste into the Pi's `.env`. The servo's level
position is `TILT_SERVO_CENTER` (90) in the firmware.

The **Admin** tab (`/admin`) publishes the same `actuator/cmd` messages by
hand: a tilt slider (−30…+30°), light ring on/off + brightness (0–120; each step is
genuinely dimmer — measured with the LDR), and a "Run a scan now" button
(`POST /api/trigger`). Like the
Check tab it has no login, so keep it on the LAN.

### Why the webapp has no server

Dropping Flask left two jobs without a home, and both are solved without
bringing a backend back:

- **Driving the actuators from the Admin tab.** The page publishes the MQTT
  command itself over Mosquitto's WebSocket listener.
- **History charts.** InfluxDB 2.x OSS serves no CORS headers, so a browser
  cannot query it. `ingest_worker.py` mirrors a downsampled copy into a
  Supabase `telemetry` table purely for the charts; InfluxDB is still the
  time-series store and still the answer to requirement 12.

## Dev now, deploy later

- **webapp/**: runs anywhere. `cd webapp && python -m venv .venv && .venv\Scripts\pip install -r requirements.txt && copy .env.example .env && .venv\Scripts\python app.py` then open http://127.0.0.1:5000 — it'll show empty states until a broker/DB exist, which is expected on Windows.
- **raspberry/**: write/edit here, but don't expect it to *run* here — `picamera2`, `board`/`busio` (I2C) all need real hardware. The hardware-touching imports are all lazy (inside functions, not at module top), so the code still imports and syntax-checks cleanly on Windows; `gateway_app.py` itself only runs on the Pi. The Pi runs from a **git checkout**, not a copied folder — see [Running and updating the Pi](#running-and-updating-the-pi) below.
- **esp32/**: open the `code/esp32` folder in VS Code with the PlatformIO extension (config in `esp32/platformio.ini`, source is `esp32/book_checkin_node/main.cpp`), then Upload. Copy `secrets.h.example` to `secrets.h` and fill in your WiFi + the Pi's LAN IP. Libraries are pulled in by `platformio.ini` (`PubSubClient`, `ArduinoJson` v6, `ESP32Servo`, `Adafruit NeoPixel`). Power the servo and the light ring from an external 5 V rail with a common GND — 32 pixels at full white is ~1.9 A, so the firmware caps brightness at 120/255 (`LIGHT_MAX_BRIGHTNESS`). The source is a `.cpp`, so Arduino IDE can't open it directly — use PlatformIO.

## Running and updating the Pi

The Pi runs straight out of a clone of this repo, with the gateway and the
ingest worker as systemd services (start on boot, restart on crash). Scripts
live in `deploy/` at the repo root.

**First time**, on the Pi (`ssh internetofthink@pi-6633103221.local`; the repo
is public, so no GitHub login is needed):

```bash
git clone https://github.com/EthanWinter01/InternetOfThink_FinalProject.git ~/InternetOfThink_FinalProject
bash ~/InternetOfThink_FinalProject/deploy/pi-setup.sh
```

`pi-setup.sh` is safe to re-run and deletes nothing. It reuses the `.env` from
an older `~/book-checkin/raspberry/` copy if there is one, builds the venv,
installs `requirements.txt`, smoke-tests the imports, and starts the services.

**Every update after that** — push from your PC, then on the Pi:

```bash
bash ~/InternetOfThink_FinalProject/deploy/pi-update.sh
```

It does a `git pull --ff-only`, reinstalls requirements only if they changed,
and restarts the services. `.env` and `.venv` are gitignored, so a pull never
touches them. Handy commands: `journalctl -u book-checkin-gateway -f`,
`sudo systemctl restart book-checkin-gateway book-checkin-ingest`.

If you start `gateway_app.py` by hand for debugging, stop the service first
(`sudo systemctl stop book-checkin-gateway`) — both want port 8000 and the camera.

## How a scan starts (book detection)

The **ultrasonic sensor** decides when a book is on the plate, not the PIR (a PIR
sees a warm body moving; a resting book is invisible to it). `raspberry/presence_logic.py`
is a small state machine, fully unit-tested:

| Step | Condition (defaults, all in `config.py` / `.env`) |
|---|---|
| Book placed | distance ≥ 8 mm closer than the empty plate, held 0.6 s |
| Settled → **scan once** | readings within 3 mm of each other for 1.0 s (≈1.6–2.5 s after it lands; waits for the hand to leave) |
| Same book stays | never scanned again |
| Re-armed | plate back at the floor (within 4 mm) for 1.5 s; or the distance steps ≥ 12 mm (a different stack) |

A reading only counts inside a window around the empty-plate distance
(−90 mm … +10 mm), so the sensor's habit of sometimes reporting a near wall (~35 mm)
instead of the plate (~363 mm) is ignored rather than averaged in. Thickness is the
calibrated empty-plate distance minus the median reading, not one raw ping.

**Calibrate the empty plate once** (and again if the sensor is moved): Admin tab →
*Book detection* → **Calibrate empty plate**, with nothing on the plate. It measures
for 8 s, refuses if the readings are unstable, and saves `raspberry/calibration.json`
(gitignored). Until then it falls back to `PLATE_BASELINE_MM` and the Admin tab
warns *Not calibrated*.

### The PIR's job: "did a person just arrive?"

A PIR can't see a book, but a person puts it there. So a book that has settled is
only scanned if the PIR saw someone **arrive** (rising edge, nobody -> someone — never
its 10 s heartbeat) within the last **arrival window**: **5 min by default**, changed
live from the Admin tab (*Scan rules*, 1–10 min; retained topic `system/settings`,
`PIR_WINDOW_S` in `.env` is only the start value). A long window on purpose: people
often stand around a while after placing a book.

- Book settled, nobody seen recently -> the detector waits in `waiting_pir` (shown in the
  Admin tab) and scans the moment the PIR sees someone. If the book is taken away first,
  everything re-arms.
- Before shooting it waits up to `PIR_HAND_CLEAR_S` (4 s) for the PIR to go quiet so a hand
  is not in the picture, then scans anyway — the PIR is twitchy and must never block forever.
- `PIR_GATES_SCAN=false` turns the gate off (the ultrasonic alone decides).
  `PIR_TRIGGERS_SCAN=true` additionally lets a PIR arrival start a scan by itself.
- A passer-by opens the window too; that is the trade-off of a long window.

PIR knobs (HC-SR501): sensitivity counter-clockwise, time-delay fully counter-clockwise;
the Admin PIR test reports the hold time.

## Finding the real title after the QR

The frame that decoded the QR is often crooked or cropped (the camera plane is mechanically
tilted), so for a code that isn't registered yet the title is **not** read from that frame:

1. extra frames are taken at the other tilt angles (`TITLE_SWEEP`, at most `TITLE_SWEEP_MAX`
   beyond the QR frame; skipped if the QR frame already shows a whole, sharp cover);
2. each is scored without any network call (`vision/cover_frame.py`: whole cover in view, large,
   sharp, upright) and the best are straightened — only a cover found at ≥ 20 % of the frame
   is trusted, otherwise the frame goes to OCR unchanged;
3. the best frame is read; if the read is not confident, the next-best is read too — **at most
   two paid OCR calls**, the more confident one is kept.

The frame that was read is saved to `code/logs/title-latest.jpg` (gitignored) so you can look
at the framing. Known copies keep the fast path (`TITLE_SWEEP_ON_KNOWN=true` to change that).
The extra frames add about 8–10 s, only for unregistered QRs.

## Checking that everything works (self-test + logs)

From `code/webapp` on the PC, on the same network as the Pi:

```bash
npm run selftest                        # passive: looks, doesn't touch anything
npm run selftest -- --active            # also moves the servo (gently) and lights the ring at several brightnesses
npm run selftest -- --active --scan     # ...and one test scan (full sweep + QR, nothing saved)
```

**Admin tab: system lock + component tests.** `/admin` has a **system lock (test
mode)**. While it is on, the kiosk shows "temporarily unavailable", the PIR can't
start a scan, and real scans are refused (HTTP 423) — so nothing moves under you.
It releases itself after 30 minutes. Below it, **Test each component** has one
button per part (ESP32, Pi gateway, camera, ultrasonic, tilt servo + MPU6050,
light ring, test scan, PIR, LDR, MPU6050); each says PASS / WARN /
FAIL and what to fix. Tests that move hardware or could trigger a scan need the
lock. The results are published (retained) on `bookcheckin/system/test_report`,
so `npm run selftest` prints them too. The lock is a convenience, not security —
this page has no login. The lock itself is `bookcheckin/system/lock`.
The test logic is `src/lib/hwtests.js`; `node --test scripts/hwtests.test.mjs`
proves it against a simulated rig (no hardware needed).

Each check ends in **PASS / WARN / FAIL / SKIP** with the reason. It covers the
gateway, camera, MPU6050, HC-SR04, MQTT, Supabase and every ESP32 topic. With
`--active` it commands the ESP32 and checks the response *independently*: the
plane's real movement via the MPU6050, the ring via the camera's brightness,
and it prints the `MPU_TILT_*` values to put in the Pi's `.env` if the angles
don't line up. The PIR can't be proven from software — it says what to look at.

Output goes to `code/logs/` (gitignored): `selftest-<time>.log`,
`selftest-latest.json`, and `camera-latest.jpg` (a frame, so the picture can be
looked at).

On the Pi itself:
- `http://<pi>:8000/api/status` — live JSON: when each part last reported.
- `journalctl -u book-checkin-gateway` — a `health:` line every minute
  (`camera=ok mpu=ok hcsr04=… node_light=…`) is a running record of what worked when.
- The ESP32 sends a heartbeat on `bookcheckin/node/status` every 10 s (firmware
  version, Wi-Fi signal, IP, uptime, last reset reason — `BROWNOUT` means the
  supply sagged under the servo / ring). Its serial monitor explains Wi-Fi failures
  in words (`pio device monitor`).

**Flashing the ESP32** (needs it on USB): copy `esp32/book_checkin_node/secrets.h.example`
to `secrets.h`, fill in the Wi-Fi name/password, the Pi's IP and `MQTT_BROKER_HOSTNAME`,
then `cd esp32 && pio run -t upload && pio device monitor`. The ESP32 is **2.4 GHz
only** — a phone hotspot must be on 2.4 GHz ("Extended compatibility" on Samsung)
or it will never find the network.

## Before first run on the Pi

(`deploy/pi-setup.sh` above does steps 4–7 for you; this list is what it automates.)

1. Install Mosquitto: `sudo apt install mosquitto mosquitto-clients`. **By default it only listens on localhost and refuses anonymous network clients** — fine for the Pi's own processes, but the ESP32 connecting over Wi-Fi will get refused forever (`rc=-2`) until you add a listener. You also need a **second, WebSocket listener**: the dashboard is a browser app and browsers cannot open a raw TCP socket, so port 1883 is unreachable from the page. Create `/etc/mosquitto/conf.d/lan.conf`:
   ```
   listener 1883 0.0.0.0
   allow_anonymous true

   # Browsers speak MQTT only over WebSockets — this is what the webapp uses
   # to publish Admin-tab commands and to receive live sensor readings.
   listener 9001 0.0.0.0
   protocol websockets
   ```
   then `sudo systemctl restart mosquitto`. (`allow_anonymous true` is fine for a bench/demo on a trusted network; don't ship it as-is to a public one.)
2. **Set the timezone and check NTP sync** — the Pi 5 has no battery-backed RTC, Raspberry Pi OS may default to a non-Thailand timezone, and a wrong/late clock skews every due-date and fine calculation:
   ```
   sudo timedatectl set-timezone Asia/Bangkok
   timedatectl show -p NTPSynchronized   # should say "yes" before you trust any fine amount
   ```
3. **Create the database.** In the Supabase dashboard, open the SQL Editor and run `code/supabase/schema.sql`. Then copy the project URL and the **secret** key from Project Settings → API into `raspberry/.env`.

   Supabase has two generations of API keys and the dashboard shows whichever the project uses. Either works — just take the right one of the pair:

   | | Pi (`raspberry/.env`) | Browser (`webapp/.env.local`) |
   |---|---|---|
   | new-style | `sb_secret_...` | `sb_publishable_...` |
   | old-style | `service_role` (`eyJ...`) | `anon public` (`eyJ...`) |

   If the dashboard shows a **Project ID** instead of a URL, the URL is `https://<project-id>.supabase.co`.
4. `cd raspberry && python -m venv .venv --system-site-packages` (the `--system-site-packages` flag matters — `picamera2` comes from `apt`, not pip, and a venv without it can't see it) `&& .venv/bin/pip install -r requirements.txt`.
5. `chmod 600 raspberry/.env` — it holds the live Claude API key and the Supabase **service role** key, which bypasses row-level security; the default 644 from a plain `scp` is world-readable on a shared Pi.
6. `python raspberry/gateway_app.py` — starts the camera stream (`:8000/stream`), sensor polling, and the scan pipeline.
7. `python raspberry/ingest_worker.py` — separate process, writes telemetry into InfluxDB (only if `INFLUX_URL`/`INFLUX_TOKEN` are set in `.env` — otherwise it logs one warning and no-ops, so you can stand this up later without anything else breaking).
8. `cd webapp && npm install && cp .env.example .env.local` — fill in the Supabase URL + **anon** key, the broker's WebSocket URL, and the Pi's stream URL. Then `npm run dev` (or `npm run build && npm run preview`) and open `:5173`.

### Row-level security

`schema.sql` ships with RLS **off**, which is what makes the anon key work
out of the box. Understand the trade: with RLS off, anyone who can reach
the project with that key — and it is embedded in the page everyone loads —
can read and write those tables. That is acceptable for a kiosk on a
trusted LAN and nothing else. The policies to turn it on are at the bottom
of `schema.sql`, commented, and the app works unchanged with them enabled.

**Network note**: the ESP32 needs a Wi-Fi network that both (a) it can join with a plain SSID+password (`WiFi.begin()` can't do WPA2-Enterprise/captive portals) and (b) doesn't isolate clients from each other (some campus/eduroam-style networks block device-to-device traffic by design, which would silently prevent the ESP32 from ever reaching the Pi's broker regardless of Mosquitto's config). A phone hotspot or a travel router is the safe default for the bench and the demo.

**Before a public demo**: `raspberry/gateway_app.py`'s `/api/trigger` has no auth and will fire a real Claude API call on every POST — fine for bench testing, but don't leave it reachable on a network anyone else can reach without adding some protection first.

## Secrets

`raspberry/.env` already has the real Claude API key you gave me. **Treat
it as compromised and rotate it** in the Anthropic console once you're
done with initial setup — it was pasted into a chat session, which is
exactly the kind of exposure key-rotation hygiene exists for. `.env` is
gitignored; never commit it.

## Status

Pi side and webapp are both migrated to QR identity + Supabase. Nothing has
been run against real hardware or a live Supabase project yet.

### The five kiosk screens

Each is chosen by one condition, and each ends in a person pressing a button.
A scan on its own never writes anything.

| | Condition | Action |
|---|---|---|
| A | no code decoded | "try again" + live feed. No write |
| B | code decoded, not registered | register — title pre-filled from Claude, editable |
| C | `book_status = available` | borrow — name field → `borrow_copy()` |
| D | `checkout`, not overdue | return — shows borrower + due date → `return_copy()` |
| E | `checkout`, overdue | fine shown → librarian confirms → `return_copy(p_fine_paid := true)` |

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

- The webapp builds clean and serves over HTTP (`npm run build`, 80 modules).

### Not yet verified

- Anything touching real hardware: the camera, HC-SR04, MPU6050, the MG90S tilt servo and its sweep, the WS2812B ring.
- A live Supabase round trip — `db/supabase_rest.py` and the webapp's RPC calls
  are written against the PostgREST API but have not been run against the real
  project yet. **Expect the first end-to-end run to need a fix or two here.**
- MQTT over WebSocket from the browser (needs the 9001 listener above).
- **Reviewed**: an Opus-driven pass read every file looking for races, resource leaks, and security issues. Fixed: a scan with no legible reading (empty plate, failed OCR, a false tag match on bare plate/glare) registering a permanent phantom book that every later failed read collapsed onto — now gated behind `MIN_SCAN_CONFIDENCE`, with a tagged-but-unreadable crop retried once on the full frame instead of giving up; silent background-thread death on the first exception; a double-trigger race between concurrent scans; the gate command being published before its DB transaction committed; an MPU6050 gyro-scale bug (divided by the wrong sensitivity for the configured range) plus torn multi-byte reads; an InfluxDB field-type conflict from whole-number floats; both apps' SQLITE_PATH resolving against the wrong working directory; the fine never actually being stored until payment (so the dashboard's "mark paid" button could never appear) and a payment made a day late being charged a recomputed, larger fine instead of the one quoted; an unauthenticated `pay_fine` message being able to force-close any loan including non-overdue ones; a stored-XSS hole in the dashboard (OCR text written into the DOM unescaped); the Werkzeug debugger being reachable on the LAN; a Flux-injection path in the history endpoint; the camera `<img>` pointing at the viewer's own machine instead of the Pi; and the ESP32's Wi-Fi reconnect logic restarting a connection attempt that was already in progress, plus its MQTT session/QoS not surviving a brief disconnect. Full findings are in the session transcript.
- **Left for you to decide, not auto-fixed**: `/api/trigger`'s lack of auth (see "before a public demo" above), and whether the PIR's new 10s heartbeat re-triggering a scan while someone lingers at the kiosk is desired behavior or should only fire on an actual presence change.
- **Written but not bench-tested** (needs the real hardware): `sensors/hcsr04_sensor.py`, `sensors/mpu6050_sensor.py`, `gateway_app.py`'s camera handling. Expect some iteration once you're wiring this up for real.
- **Needs a decision from you before it's "real"**: the LDR lux-calibration constants in the firmware (flagged `TODO` right there), `MIN_SCAN_CONFIDENCE`'s default of 0.6, and `TITLE_MATCH_COVERAGE` in `decision_engine.py` (0.70, calibrated on a handful of pairs — widen it if the dashboard shows false mismatches).

## Vision pipeline — bench-tested against real book photos

`vision/pipeline.py` has actually been run against real photos from your sample set (not just synthetic/staged test cases) on the Pi, twice, 6 live Claude API calls total. Two real bugs surfaced this way that a code review alone wouldn't have caught:

1. **Haiku vs. Sonnet**: the first round (Haiku, no preprocessing) correctly suppressed 2/3 low-confidence reads, but the third was a confident-sounding **misread** — it called ornate Arabic calligraphy "Mongolian script." Switched the default model to `claude-sonnet-5-5` (`config.py`/`.env` — override with `ANTHROPIC_MODEL` if you want to A/B against Haiku once you have real accuracy numbers for req. 9.1, since Sonnet costs more per call). Second round (Sonnet + preprocessing) got a clean 0.95-confidence read of a real classical fiqh text and two well-reasoned low-confidence suppressions instead of a confident wrong guess.
2. **Forced `tool_choice` isn't supported on this model**: `claude_ocr.py` originally forced `tool_choice: {"type": "tool", ...}` for reliable structured output (works fine on Haiku) — Sonnet returned `400 tool_choice: type "tool" and "any" are not supported for this model`. Fixed by dropping the forced choice and relying on the system prompt instead (`"You must always respond by calling record_book_reading"`), which the existing no-tool-call fallback already handled gracefully.
3. **`max_tokens=256` was silently truncating Sonnet's response**: Sonnet uses extended thinking by default, which spends tokens from the same budget before the tool call — a live response used 444 thinking tokens alone and never reached the tool_use block, so the pipeline treated a real, answerable image as "model did not return a structured reading." Raised to `max_tokens=1024`.

**Preprocessing added** (`vision/preprocess.py`): CLAHE contrast enhancement + a conservative unsharp mask, applied to whatever crop is about to be OCR'd; a `CAMERA_ROTATION_DEGREES` fixed correction for if the rig ends up mounted rotated (separate from `correct_exif_orientation`, which only matters for file-based test photos — picamera2 frames have no EXIF to misread in the first place).

**New `reason_if_unclear` field**: the system prompt now explicitly asks the model to explain, concretely, why a low-confidence read is uncertain (blur, glare, rotation, ornate/ambiguous script, low light) instead of just returning a bare number. In practice this worked well — reasons like "photo is rotated 90°, glare on the gold lettering, letterforms ambiguous" are exactly the kind of qualitative detail requirement 9.2 wants, and they're actionable (e.g. the rotation calls turned out to be genuine — see below, not a pipeline bug).

**One open question from testing, not auto-resolved**: on legible covers, the model sometimes still reports "rotated ~90°" even after EXIF correction — verified against the actual source photos, and on at least one of them the photo is genuinely shot at an angle (not an EXIF-handling bug). Whether `CAMERA_ROTATION_DEGREES` ever needs to be non-zero depends on how the Camera Module 3 actually ends up mounted on the rig — not something to guess at from phone-photo testing.
