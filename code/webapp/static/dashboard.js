const POLL_MS = 3000;

function fmt(v, suffix = "") {
  if (v === null || v === undefined) return "—";
  if (typeof v === "number") return v.toFixed(2) + suffix;
  return String(v) + suffix;
}

// book_id / title / name_borrow all come from OCR or free-text input and
// get interpolated into innerHTML below — escape them, or a cover/sticker
// printed with "<img onerror=...>" runs as script in the librarian's browser.
function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

async function pollState() {
  try {
    const res = await fetch("/api/state");
    const s = await res.json();

    document.getElementById("tile-light").textContent =
      s.last_light ? fmt(s.last_light.lux, " lux") : "—";
    document.getElementById("tile-presence").textContent =
      s.last_presence ? (s.last_presence.present ? "detected" : "clear") : "—";
    // "mm" is the raw sensor-to-surface range — always present once the
    // sensor gets a valid echo, even with no book on the plate, and it's
    // the one to watch to confirm the HC-SR04 itself is alive. "thickness_mm"
    // is mm subtracted from PLATE_BASELINE_MM, which only reads as a real
    // book thickness once the sensor is actually mounted at that baseline
    // distance above the plate — on the bench it's usually just 0.
    document.getElementById("tile-distance").textContent =
      s.last_thickness ? fmt(s.last_thickness.mm, " mm") : "—";
    document.getElementById("tile-thickness").textContent =
      s.last_thickness ? fmt(s.last_thickness.thickness_mm, " mm") : "—";
    document.getElementById("tile-vibration").textContent =
      s.last_vibration ? fmt(s.last_vibration.vibration) : "—";

    const mpu = s.last_vibration;
    document.getElementById("mpu-detail").textContent = mpu
      ? [
          `accel ax: ${fmt(mpu.ax)} g`,
          `accel ay: ${fmt(mpu.ay)} g`,
          `accel az: ${fmt(mpu.az)} g`,
          `gyro  gx: ${fmt(mpu.gx)} deg/s`,
          `gyro  gy: ${fmt(mpu.gy)} deg/s`,
          `gyro  gz: ${fmt(mpu.gz)} deg/s`,
          `vibration (|accel| - 1g): ${fmt(mpu.vibration)}`,
        ].join("\n")
      : "No MPU6050 reading yet.";

    const scan = s.last_scan;
    document.getElementById("last-scan").textContent = scan
      ? [
          `book_id: ${scan.book_id ?? "(none)"}`,
          `title: ${scan.title ?? "(none)"}`,
          `tagged: ${scan.tagged}`,
          `confidence: ${fmt(scan.confidence)}`,
          `thickness: ${fmt(scan.thickness_mm, " mm")}`,
          `fps: ${fmt(scan.fps)}`,
        ].join("\n")
      : "No scan yet.";
  } catch (e) {
    console.error("state poll failed", e);
  }
}

async function pollBooks() {
  try {
    const res = await fetch("/api/books");
    const books = await res.json();
    const tbody = document.querySelector("#table-books tbody");
    tbody.innerHTML = books.map(b => `
      <tr>
        <td>${esc(b.bookid)}</td>
        <td>${esc(b.name ?? "")}</td>
        <td>${b.thickness ? b.thickness.toFixed(1) + " mm" : "—"}</td>
        <td>${esc(b.book_status)}</td>
        <td>${esc((b.registered_date ?? "").slice(0, 10))}</td>
      </tr>`).join("");
  } catch (e) {
    console.error("books poll failed", e);
  }
}

async function payFine(borrowId) {
  await fetch(`/api/pay_fine/${borrowId}`, { method: "POST" });
  pollBorrows();
}

async function pollBorrows() {
  try {
    const res = await fetch("/api/borrows");
    const rows = await res.json();
    const tbody = document.querySelector("#table-borrows tbody");
    tbody.innerHTML = rows.map(r => `
      <tr>
        <td>${esc(r.bookid)}</td>
        <td>${esc(r.name_borrow ?? "")}</td>
        <td>${esc((r.duedate ?? "").slice(0, 10))}</td>
        <td>${r.fine ? r.fine + " THB" : "—"}</td>
        <td>${esc(r.borrow_status)}</td>
        <td>${r.borrow_status === "open" && r.fine > 0
          ? `<button class="pay-fine" onclick="payFine(${Number(r.borrow_id)})">Mark paid</button>`
          : ""}</td>
      </tr>`).join("");
  } catch (e) {
    console.error("borrows poll failed", e);
  }
}

function makeLineChart(ctx, label, color) {
  return new Chart(ctx, {
    type: "line",
    data: { labels: [], datasets: [{ label, data: [], borderColor: color, tension: 0.25, pointRadius: 0 }] },
    options: {
      responsive: true,
      animation: false,
      scales: {
        x: { ticks: { color: "#8b93a0", maxTicksLimit: 6 }, grid: { color: "#2a313c" } },
        y: { ticks: { color: "#8b93a0" }, grid: { color: "#2a313c" } },
      },
      plugins: { legend: { labels: { color: "#8b93a0" } } },
    },
  });
}

let lightChart, vibrationChart;

async function pollHistory() {
  try {
    const [lightPts, vibPts] = await Promise.all([
      fetch("/api/history/node_light/lux").then(r => r.json()),
      fetch("/api/history/gateway_vibration/vibration").then(r => r.json()),
    ]);
    lightChart.data.labels = lightPts.map(p => new Date(p.t).toLocaleTimeString());
    lightChart.data.datasets[0].data = lightPts.map(p => p.v);
    lightChart.update();

    vibrationChart.data.labels = vibPts.map(p => new Date(p.t).toLocaleTimeString());
    vibrationChart.data.datasets[0].data = vibPts.map(p => p.v);
    vibrationChart.update();
  } catch (e) {
    console.error("history poll failed", e);
  }
}

function fixCameraFeedHost() {
  // GATEWAY_STREAM_URL defaults to 127.0.0.1:8000, which only means "the
  // Pi itself" when the dashboard is also being viewed ON the Pi. Anyone
  // opening http://<pi-ip>:5000 from a laptop would otherwise have the
  // <img> point at their OWN machine's port 8000. If the page itself was
  // loaded from a real hostname, reuse that hostname for the stream too.
  const img = document.getElementById("camera-feed");
  if (!img) return;
  try {
    const streamUrl = new URL(img.src);
    const isLoopback = ["127.0.0.1", "localhost"].includes(streamUrl.hostname);
    const pageIsLoopback = ["127.0.0.1", "localhost"].includes(location.hostname);
    if (isLoopback && !pageIsLoopback) {
      streamUrl.hostname = location.hostname;
      img.src = streamUrl.toString();
    }
  } catch (e) {
    console.error("could not fix up camera feed URL", e);
  }
}

window.addEventListener("DOMContentLoaded", () => {
  fixCameraFeedHost();
  // Chart.js loads from a CDN — if a blocker/shield/offline network drops
  // that script, `Chart` is undefined and this throws. It used to throw
  // BEFORE the tile-polling below ever started, so every tile froze at
  // its static placeholder forever with no visible error on the page
  // itself (only in the browser console) — wrapped so a chart failure
  // can't take the whole dashboard down with it.
  try {
    lightChart = makeLineChart(document.getElementById("chart-light"), "lux", "#4fb7a8");
    vibrationChart = makeLineChart(document.getElementById("chart-vibration"), "vibration", "#d98c3d");
  } catch (e) {
    console.error("chart init failed — history charts will stay blank, tiles are unaffected", e);
  }

  pollState(); pollBooks(); pollBorrows(); pollHistory();
  setInterval(pollState, POLL_MS);
  setInterval(pollBooks, POLL_MS * 3);
  setInterval(pollBorrows, POLL_MS * 3);
  setInterval(pollHistory, POLL_MS * 10);
});
