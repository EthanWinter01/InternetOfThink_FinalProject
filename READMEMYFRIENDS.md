# Read me first — what changed, and what you need

Short version: **a book is now identified by a QR code, not by reading its
title.** The database and the website are built and working. The Pi code is
written but has never run on real hardware.

Jump to your bit:
[Hardware / Pi](#if-youre-doing-the-pi-and-hardware) ·
[QR cards](#if-youre-doing-the-qr-cards) ·
[Website design](#if-youre-doing-the-website-design)

---

## Why we changed the design

The old plan was: camera reads the book's **title** off the cover, and that
title becomes the book's ID. Two things killed it.

**1. It didn't work.** We ran the real OCR over the 49 cover photos in
`bulk_ocr_results.txt` and checked what ID each one produced. It got the
right answer **4 times out of 49**. The main culprit was a three-line bug —
the code built the ID by stripping every character that wasn't an English
letter or digit, and an Arabic title has none, so 29 different books all
collapsed onto the same ID, `AUTO-UNKNOWN`.

**2. It couldn't work, even in principle.** If the library has three copies
of one book, the covers are identical. No camera can tell them apart,
because the information simply isn't in the picture. That's not a problem
better OCR could fix.

And it failed *dangerously*. With copies sharing one ID, someone bringing
copy #2 to borrow would be shown the Return screen and have their book
swallowed, silently closing copy #1's loan — while copy #1 was still out
with someone else. No error, no record.

### What we do instead

Every **physical copy** carries a printed QR code. That value is its ID.

The important property isn't that QR is more accurate (though it is — about
157 ms and effectively perfect, versus 5–21 seconds and 8%). It's **how it
fails**:

- **OCR fails open.** It returns a wrong answer that looks completely
  normal. Nothing downstream can detect it, and the database gets corrupted.
- **QR fails closed.** It either decodes to exactly the right value or
  returns nothing. It essentially cannot return a *wrong* value.

So a failure now costs five seconds ("reposition the book") instead of
quietly destroying a loan record.

**The AI part didn't go away** — it just stopped being load-bearing. Claude
still reads the cover, for two jobs it's genuinely good at: suggesting a
title when a new book is registered, and warning if a QR card ends up on the
wrong book. That keeps rubric items 7.2 and 8, and QR detection is a
stronger answer to 7.1 than the colour-threshold code it replaced.

> We also looked at the library's own white stickers (`resource/pic/islamicbookthatalreadyhavetag/`).
> They're Dewey call numbers — `297.2 / ศ312ช / 2565` — which identify a
> *title*, so every copy of a book has the same one. Reading them perfectly
> still wouldn't separate copies. We don't use them.

---

## What's built right now

| Piece | State |
|---|---|
| Database (Supabase/Postgres) | ✅ Working — schema, functions, security |
| Website (React) | ✅ Working — kiosk + dashboard + check tool |
| Pi code (camera, QR, sensors) | ⚠️ Written, **never run on hardware** |
| QR cards | ❌ Not started |
| Accuracy numbers (rubric 9.1) | ❌ Not started |

```
code/
  supabase/schema.sql   the whole database: tables, functions, security
  raspberry/            runs on the Pi: camera, sensors, QR, MQTT
  webapp/               React site: kiosk screens + dashboard
```

### How a scan works, start to finish

```
book on the runway
  → ultrasonic sees it 8+ mm closer than the empty plate, and still for ~1.6–2.5 s
    (the PIR only reports "someone is here"; it can't see a resting book)
  → light ring on; MG90S tilts the camera 0° → ±10° → ±20° → ±30°
    (MPU6050 on the camera plane confirms each angle) until a QR decodes
  → QR decoded  (fast, local, free)
  → Pi writes ONE ROW into the `scan_event` table   ← the Pi stops here
  → website is subscribed, sees the row instantly
  → website shows one of five screens
  → A PERSON PRESSES A BUTTON
  → website calls a database function (borrow / return / register)
```

There is **one servo (MG90S) and no gate**. It rotates the plane that holds
the camera, the MPU6050 and the WS2812B light ring, so a book placed low on
the runway still comes into view. The red/green LED on top of the box is
a single **HW-480** two-colour module (not two LEDs) and is only a status
light. The website's **Admin** tab drives the servo and both
lights by hand.

**The Pi decides nothing.** It reports what it saw. Everything that changes
a loan happens after a human confirms — which is why a misread is now
recoverable instead of destructive.

---

## If you're doing the Pi and hardware

**Your code is `code/raspberry/`.** It is written and the logic is tested,
but it has never talked to real hardware or to the live database. Expect to
fix a few things — that's the job, not a sign something's wrong.

### What changed in your files

| File | What happened |
|---|---|
| `vision/qr_reader.py` | **New.** Decodes the QR. This is the identity step now |
| `vision/tag_detector.py` | **Deleted.** `cv2.QRCodeDetector` finds the code itself |
| `decision_engine.py` | Gutted. Used to do borrow/return/fines; now just writes a `scan_event` |
| `db/supabase_rest.py` | **New.** Talks to Supabase over plain HTTP |
| `db/db.py`, `db/models.py` | **Deleted.** SQLite is gone |
| `gateway_app.py` | Each scan sweeps the camera tilt across −30…+30° until a QR decodes, checking the angle with the MPU6050 |
| `sensors/mpu6050_sensor.py` | Adds `tilt_deg()` — the camera plane's measured angle |
| ESP32 firmware | SG90 gate removed. MG90S on GPIO7 = camera tilt; WS2812B ring on GPIO17; HW-480 red/green module on GPIO15 (R) / GPIO16 (G) |
| `mqtt_client.py` | Unchanged |

### Setup

1. `cp .env.example .env` in `code/raspberry/`, then fill in:
   - `ANTHROPIC_API_KEY`
   - `SUPABASE_URL` — ask for it, it's `https://<project-id>.supabase.co`
   - `SUPABASE_SERVICE_KEY` — the **secret** key (`sb_secret_...`).
     Not the publishable one. Then `chmod 600 .env`.

2. Mosquitto needs **two** listeners now. The second one is new — browsers
   can't speak raw MQTT, and the website's Admin tab publishes servo/light
   commands itself:
   ```
   listener 1883 0.0.0.0
   allow_anonymous true

   listener 9001 0.0.0.0
   protocol websockets
   ```

3. `python gateway_app.py` and `python ingest_worker.py`.

### How to tell if it's working

Open the website's **Check** tab. Press "Scan this copy" — that writes
exactly the kind of `scan_event` row your Pi should produce. **Your target
is making the Pi produce the same thing.** If a real scan makes the kiosk
screen change the way that button does, you're done.

### Known rough edges

- `db/supabase_rest.py` has never made a live request. Most likely place
  for a first-run error.
- Camera, HC-SR04, MPU6050, the MG90S tilt servo and the light ring are all
  untested on hardware. Once the plane is mounted, level it at 0° on the
  Admin tab and set `MPU_TILT_AXIS` / `MPU_TILT_OFFSET_DEG` (and
  `MPU_TILT_SIGN=-1` if +20° reads as −20°) in `.env` so the
  MPU6050 reads 0° too.
- `ingest_worker.py` now writes to **both** InfluxDB (full rate, this is our
  rubric-12 time-series database) and a small Supabase `telemetry` table
  (one point per 10 s, so the website's charts have something to read —
  browsers can't query InfluxDB directly, no CORS).

---

## If you're doing the QR cards

### The one rule

**One unique code per PHYSICAL BOOK — not per title.** Three copies of the
same book get three *different* codes. This is the entire reason we changed
the design; if copies share a code we're back to the original bug.

### Format

- QR content = the book's ID, exactly. Plain text, e.g. `CU-69012001`
- Keep a consistent prefix and zero-pad the numbers
- **Print the ID in readable text under the code.** If the camera struggles
  someone can type it in, and you can sort the cards by hand
- Printed on plain paper — we're not gluing anything to library books

### Size matters more than anything else

We measured decode rate across 240 trials (`code/eval/score_qr.py`, using
your actual PNGs composited onto real covers). Size was the only factor
that really hurt:

| Card width, as a fraction of the camera frame | Decoded |
|---|---|
| 0.08 | 78% |
| **0.12 or more** | **100%** |

Rotation (up to 90°), blur and dim lighting barely mattered — all stayed
above 85%. So: **make the card at least ~12% of the camera's view.** At the
planned camera height a 5 cm card is comfortably over that; a 2 cm one is
not. When in doubt, bigger.

### Placement

Rest it in a **corner** of the cover. Don't cover the title — the system
cross-checks the cover against the title on file to catch a card sitting on
the wrong book, and that check is what makes loose cards safe.

### You don't need the database first

Print the cards, then register them through the website: put a book with a
new code under the camera, the kiosk shows a **"New book"** screen with the
title pre-filled by the AI, correct it if needed, Save. Done.

For testing before the Pi works, the **Check** tab has "Scan an unregistered
code", which shows that same screen.

---

## If you're doing the website design

**Everything is in `code/webapp/` (React + Vite).** It works but looks
plain — deliberately. Styling is your call.

```bash
cd code/webapp
npm install
cp .env.example .env.local     # fill in the Supabase URL + publishable key
npm run dev                    # http://localhost:5173
```

> In `.env.local` use the **publishable** key (`sb_publishable_...`), never
> the secret one — anything in that file ends up inside the page every
> visitor downloads.

### Where things live

| File | What it is |
|---|---|
| `src/styles.css` | **All the styling.** You can probably work entirely in here |
| `src/Kiosk.jsx` | The five patron screens |
| `src/Dashboard.jsx` | Librarian view: tiles, charts, tables |
| `src/Diagnostics.jsx` | The Check tab (a dev tool — doesn't need to be pretty) |
| `src/Admin.jsx` | The Admin tab: camera tilt slider, light ring, status LED, "run a scan" |
| `src/useLatestScan.js` | Decides which screen to show. **Logic — leave alone** |
| `src/supabase.js` | Database calls. **Logic — leave alone** |

### Seeing every screen on demand

You don't need the hardware. Open **two windows** — one on Kiosk, one on
Check — and use the buttons in Check to summon any screen instantly:

| Button | Screen you get |
|---|---|
| Create 3 demo copies, then "Scan this copy" | **Borrow** |
| Borrow it, then scan again | **Return** |
| "Make its loan 3 days overdue", then scan | **Overdue / pay fine** |
| "Scan an unregistered code" | **Register new book** |
| "Scan with no code" / "with two codes" | **Couldn't read it** |

Press "Delete demo data" when you're finished.

### Things worth keeping

Not rules, just the reasoning behind the current shapes:

- **Every screen ends in one obvious button**, plus Cancel. The patron
  should never have to decide what the machine meant.
- **The Return screen shows who borrowed the book and when it was due.**
  That's the safety net for a QR card on the wrong book — someone can
  notice before pressing anything.
- **The screen is a kiosk**, likely touched standing up. Big text, big
  targets.
- Two things will look broken on your laptop and are fine: *"Camera stream
  unreachable"* and *"MQTT disconnected"*. Both need the Pi.

---

## Things that are easy to break by accident

- **A `book` row is one physical copy, not a title.** Copies share a
  `title` and differ in `bookid`.
- **Never derive an ID from a title.** That's the bug we removed.
- **Fines and due dates are calculated in the database**, never in the
  browser. 10 THB/day, 7-day loan — both set in `schema.sql`.
- **The database refuses to close an unpaid overdue loan**, and refuses a
  second open loan on one copy. Those are enforced in SQL on purpose, so a
  UI bug can't get around them.
- **Don't paste Arabic titles into the SQL editor.** Mixing right-to-left
  text with SQL reorders the quotes and commas and the statement arrives
  scrambled. Type titles into the website's form instead — that's fine.

---

## Still to do

1. **QR cards** — nothing on the Pi can be tested without them
2. **First real run on the Pi** — the biggest untested surface
3. **Rubric 9.1 (accuracy)** — mostly done, see below. What's missing is a
   re-run of the QR numbers against *photographed* cards once they're
   printed and the Pi is built.

---

## Requirement 9.1 — the numbers so far

Two scripts, both re-runnable: `python code/eval/score_ocr.py` and
`python code/eval/score_qr.py`.

### ✅ Safe to report: the QR path

`python code/eval/score_qr.py` — 240 trials, real QR images composited onto
real covers, sweeping size, rotation, blur and brightness.

| | |
|---|---|
| Decoded correctly | **94.6%** |
| Decoded a **wrong** value | **0 of 240** |
| Decode time | 0.16–0.28 s (~4–6 fps) |

Ground truth here is sound because we *encoded* the value ourselves — there
is nothing to dispute. **The zero is the headline, not the 94.6%:** a QR
either returns the exact payload or nothing, so every failure is a "please
reposition" costing five seconds, never a misidentified book.

⚠️ Composited, not photographed. Real printed cards under real lighting
will score lower — treat 94.6% as a ceiling and re-run against real
captures once the rig exists. The script takes them unchanged.

### ⚠️ Do NOT report as accuracy: the title OCR

`score_ocr.py` scores the title reads at 32% against `books_manifest.json`.
**That number cannot be called accuracy**, because the manifest titles were
themselves written by AI from the same photographs. Scoring AI against AI
measures agreement, not correctness, and no one should put it on a slide as
an accuracy figure.

What it *does* legitimately show is **instability**: two independent AI
reads of the same 49 covers disagreed on about two thirds of them. For an
identifier that is damning on its own — and it's honest supporting evidence
for the redesign, as long as it's labelled as disagreement.

To get a real accuracy number, someone has to check titles against the
physical books by hand. Fifteen or twenty is plenty for a defensible
sample; `verdict_arabic.csv` already has the columns for it.

Background and measurements, if you want the detail:
`design-review.html` and `system-blueprint.html` (open in a browser).
