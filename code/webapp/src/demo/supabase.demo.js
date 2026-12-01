/* DEMO MODE ONLY (`npm run demo`). Stands in for ./supabase.js so every
 * screen can be previewed with no Supabase project and no Pi.
 *
 * vite.config.js swaps this in for "./supabase" only in demo mode — the real
 * supabase.js and useLatestScan.js are untouched. It exports the same
 * functions, plus a tiny in-memory imitation of the slice of supabase-js the
 * app uses: from().select/eq/gte/order/limit/maybeSingle/insert/update, rpc(),
 * and Realtime channels for scan_event inserts.
 *
 * The rules (one open loan per copy, no closing an unpaid overdue loan,
 * 10 THB/day, 7-day loans) mirror code/supabase/schema.sql so the demo
 * behaves like the real database. Demo codes use serials 9xx so they can
 * never collide with a real printed card.
 */

import { DEMO_RESEARCH } from "../lib/demoResearch.js";

const DAY = 86_400_000;
const now = () => Date.now();
const iso = (ms) => new Date(ms).toISOString();

// Asia/Bangkok calendar days, as days_overdue() in schema.sql does.
const bkkDay = (ms) => Math.floor((ms + 7 * 3_600_000) / DAY);
const daysOverdue = (dueIso) => Math.max(0, bkkDay(now()) - bkkDay(new Date(dueIso).getTime()));
const fineFor = (dueIso) => daysOverdue(dueIso) * 10;

const SEED = [
  ["CU-69012901", "صحيح البخاري", "ฉ.1", 42],
  ["CU-69012902", "صحيح البخاري", "ฉ.2", 41.5],
  ["CU-69015903", "المغني", null, 55],
  ["CU-69011904", "تفسير القرآن العظيم", null, 38],
  ["CU-69014905", "فتح المجيد لشرح كتاب التوحيد", null, 31],
  ["CU-69016906", "الموافقات في أصول الشريعة", null, 36],
  ["CU-69031907", "البداية والنهاية", null, 47],
  ["CU-69021908", "شرح ابن عقيل على ألفية ابن مالك", null, 29],
  ["CU-69013909", "نزهة النظر في توضيح نخبة الفكر", null, 18],
  ["CU-69018910", "الأذكار", null, 24],
  ["CU-69017911", "إحياء علوم الدين", null, 52],
  ["CU-69090912", null, null, 33],
];

let seq = { borrow: 1, scan: 1, tel: 1 };
const db = {
  book: SEED.map(([bookid, title, copy_label, thickness_mm], i) => ({
    bookid, title, copy_label, thickness_mm, book_status: "available",
    // null, not omitted: the real book rows always carry these columns
    // (rich mode leaves them null in basic-registered rows), and code
    // elsewhere reads book.author/book.research unconditionally.
    author: null, publisher: null, research: null,
    title_th: null, title_en: null, meaning_th: null, meaning_en: null,
    registered_at: iso(now() - (30 - i) * DAY),
  })),
  borrow: [],
  scan_event: [],
  telemetry: [],
};

function openLoan(bookid, borrower, borrowedAgoDays) {
  const borrowed = now() - borrowedAgoDays * DAY;
  db.borrow.push({
    borrow_id: seq.borrow++, bookid, borrower_name: borrower,
    borrowed_at: iso(borrowed), due_at: iso(borrowed + 7 * DAY),
    returned_at: null, fine_thb: 0, borrow_status: "open",
  });
  db.book.find((b) => b.bookid === bookid).book_status = "checkout";
}
openLoan("CU-69012902", "Aisha", 2);
openLoan("CU-69014905", "สมชาย", 5);
openLoan("CU-69015903", "Yusuf", 10); // 3 days overdue
db.borrow.unshift({
  borrow_id: seq.borrow++, bookid: "CU-69031907", borrower_name: "Nadia",
  borrowed_at: iso(now() - 12 * DAY), due_at: iso(now() - 5 * DAY),
  returned_at: iso(now() - 6 * DAY), fine_thb: 0, borrow_status: "close",
});

// 24h of telemetry every 10 minutes: a daylight curve and a quiet desk with bumps.
for (let i = 144; i >= 0; i--) {
  const t = now() - i * 600_000;
  const hour = new Date(t).getHours() + new Date(t).getMinutes() / 60;
  const daylight = Math.max(0, Math.sin(((hour - 6) / 12) * Math.PI));
  db.telemetry.push({ id: seq.tel++, at: iso(t), metric: "lux", value: 40 + daylight * 380 + Math.random() * 25 });
  db.telemetry.push({ id: seq.tel++, at: iso(t), metric: "vibration",
    value: 0.02 + Math.random() * 0.03 + (Math.random() < 0.08 ? 0.3 + Math.random() * 0.4 : 0) });
}

function view(table) {
  if (table !== "v_open_loan") return db[table];
  return db.borrow.filter((b) => b.borrow_status === "open").map((b) => {
    const bk = db.book.find((x) => x.bookid === b.bookid) ?? {};
    return {
      borrow_id: b.borrow_id, bookid: b.bookid, title: bk.title, copy_label: bk.copy_label,
      borrower_name: b.borrower_name, borrowed_at: b.borrowed_at, due_at: b.due_at,
      days_overdue: daysOverdue(b.due_at), fine_due_thb: fineFor(b.due_at),
    };
  });
}

// ---- Realtime ----
const listeners = new Set();
function emitInsert(table, row) {
  for (const l of listeners) if (l.table === table) setTimeout(() => l.cb({ new: { ...row } }), 0);
}

// ---- query builder ----
class Query {
  constructor(table) {
    this.table = table; this.op = "select"; this.filters = []; this.payload = null;
    this.orderBy = null; this.lim = null; this.single = false; this.cols = "*"; this.head = false; this.count = null;
  }
  select(cols = "*", opts = {}) {
    if (this.op === "select") { this.cols = cols; this.head = !!opts.head; this.count = opts.count ?? null; }
    return this;
  }
  eq(col, v) { this.filters.push((r) => r[col] === v); return this; }
  gte(col, v) { this.filters.push((r) => String(r[col]) >= String(v)); return this; }
  order(col, { ascending = true } = {}) { this.orderBy = { col, ascending }; return this; }
  limit(n) { this.lim = n; return this; }
  maybeSingle() { this.single = true; return this; }
  insert(rows) { this.op = "insert"; this.payload = rows; return this; }
  update(obj) { this.op = "update"; this.payload = obj; return this; }

  run() {
    if (this.op === "insert") {
      const rows = (Array.isArray(this.payload) ? this.payload : [this.payload]).map((r) => {
        if (this.table !== "scan_event") throw { message: `permission denied for table ${this.table}` };
        if (r.bookid && !db.book.some((b) => b.bookid === r.bookid)) {
          throw { message: 'insert or update on table "scan_event" violates foreign key constraint' };
        }
        return { id: seq.scan++, bookid: null, raw_qr: null, ocr_title: null, ocr_confidence: null,
                 thickness_mm: null, note: null, handled: false, created_at: iso(now()), ...r };
      });
      db.scan_event.push(...rows);
      rows.forEach((r) => emitInsert("scan_event", r));
      return { data: rows, error: null };
    }
    if (this.op === "update") {
      if (this.table !== "scan_event") throw { message: `permission denied for table ${this.table}` };
      db.scan_event.filter((r) => this.filters.every((f) => f(r))).forEach((r) => Object.assign(r, this.payload));
      return { data: null, error: null };
    }
    let rows = view(this.table).filter((r) => this.filters.every((f) => f(r)));
    if (this.orderBy) {
      const { col, ascending } = this.orderBy;
      rows = [...rows].sort((a, b) => (a[col] > b[col] ? 1 : a[col] < b[col] ? -1 : 0) * (ascending ? 1 : -1));
    }
    const total = rows.length;
    if (this.lim != null) rows = rows.slice(0, this.lim);
    if (this.table === "borrow" && /book\(/.test(this.cols)) {
      rows = rows.map((r) => ({ ...r, book: { title: db.book.find((b) => b.bookid === r.bookid)?.title ?? null } }));
    } else if (this.cols !== "*" && !this.head) {
      const keep = this.cols.split(",").map((s) => s.trim());
      rows = rows.map((r) => Object.fromEntries(keep.map((k) => [k, r[k]])));
    } else {
      rows = rows.map((r) => ({ ...r }));
    }
    if (this.head) return { data: null, count: total, error: null };
    if (this.single) return { data: rows[0] ?? null, error: null };
    return { data: rows, count: this.count ? total : null, error: null };
  }

  then(resolve, reject) {
    // A short delay so loading states are visible, as they would be on a network.
    return new Promise((r) => setTimeout(r, 120)).then(() => {
      try { return this.run(); } catch (e) { return { data: null, error: e }; }
    }).then(resolve, reject);
  }
}

function err(message) { return { data: null, error: { message } }; }

const RPC = {
  register_copy({ p_bookid, p_title, p_thickness = null, p_copy_label = null,
                  p_author = null, p_publisher = null, p_research = null,
                  p_title_th = null, p_title_en = null, p_meaning_th = null, p_meaning_en = null }) {
    const id = String(p_bookid ?? "").trim();
    if (!id) return err("bookid (QR value) is required");
    if (db.book.some((b) => b.bookid === id)) return err('duplicate key value violates unique constraint "book_pkey"');
    const row = { bookid: id, title: (p_title ?? "").trim() || null, copy_label: p_copy_label, thickness_mm: p_thickness,
                  author: p_author?.trim() || null,
                  publisher: p_publisher?.trim() || null,
                  research: p_research ?? null,
                  title_th: p_title_th?.trim() || null,
                  title_en: p_title_en?.trim() || null,
                  meaning_th: p_meaning_th?.trim() || null,
                  meaning_en: p_meaning_en?.trim() || null,
                  book_status: "available", registered_at: iso(now()) };
    db.book.push(row);
    return { data: row, error: null };
  },
  borrow_copy({ p_bookid, p_borrower }) {
    if (!String(p_borrower ?? "").trim()) return err("borrower name is required");
    const bk = db.book.find((b) => b.bookid === p_bookid);
    if (!bk) return err(`unknown copy ${p_bookid}`);
    if (bk.book_status !== "available") return err(`copy ${p_bookid} is already checked out`);
    openLoan(p_bookid, p_borrower.trim(), 0);
    return { data: db.borrow[db.borrow.length - 1], error: null };
  },
  return_copy({ p_bookid, p_fine_paid = false }) {
    const loan = db.borrow.find((b) => b.bookid === p_bookid && b.borrow_status === "open");
    if (!loan) return err(`no open loan for copy ${p_bookid}`);
    const fine = fineFor(loan.due_at);
    if (fine > 0 && !p_fine_paid) return err(`copy ${p_bookid} is ${fine} THB overdue — confirm payment first`);
    Object.assign(loan, { borrow_status: "close", returned_at: iso(now()), fine_thb: fine });
    db.book.find((b) => b.bookid === p_bookid).book_status = "available";
    return { data: loan, error: null };
  },
  fine_for({ p_due_at }) { return { data: fineFor(p_due_at), error: null }; },
  diagnose() {
    return { data: ["book", "borrow", "scan_event", "telemetry", "app_setting"].map((t) => ({
      table_name: t, rls_enabled: true, policies: t === "scan_event" ? 3 : 1, anon_select: true, anon_insert: t === "scan_event",
    })), error: null };
  },
  demo_make_overdue({ p_bookid, p_days = 3 }) {
    if (!String(p_bookid).startsWith("DEMO-") && !String(p_bookid).startsWith("CU-")) return err("demo_make_overdue only works on DEMO- copies");
    const loan = db.borrow.find((b) => b.bookid === p_bookid && b.borrow_status === "open");
    if (!loan) return { data: 0, error: null };
    loan.due_at = iso(now() - p_days * DAY);
    return { data: 1, error: null };
  },
  demo_reset() {
    db.scan_event = db.scan_event.filter((s) => !String(s.bookid ?? s.raw_qr ?? "").startsWith("DEMO-"));
    db.borrow = db.borrow.filter((b) => !b.bookid.startsWith("DEMO-"));
    db.book = db.book.filter((b) => !b.bookid.startsWith("DEMO-"));
    return { data: null, error: null };
  },
  prune_telemetry() { return { data: 0, error: null }; },
};

export const supabase = {
  from: (table) => new Query(table),
  rpc: (name, args = {}) => new Promise((r) => setTimeout(r, 150)).then(() =>
    RPC[name] ? RPC[name](args) : err(`function ${name} does not exist`)),
  channel() {
    const subs = [];
    const ch = {
      on(_type, filter, cb) { const l = { table: filter?.table, cb }; subs.push(l); listeners.add(l); return ch; },
      subscribe(cb) { if (cb) setTimeout(() => cb("SUBSCRIBED"), 50); return ch; },
      _subs: subs,
    };
    return ch;
  },
  removeChannel(ch) { ch?._subs?.forEach((l) => listeners.delete(l)); },
};

export const configured = true;
export const isDemo = true;

// ---- same public functions as ./supabase.js ----
export async function fetchBook(bookid) {
  const { data, error } = await supabase.from("book").select("*").eq("bookid", bookid).maybeSingle();
  if (error) throw error;
  return data;
}
export async function fetchOpenLoan(bookid) {
  const { data, error } = await supabase.from("v_open_loan").select("*").eq("bookid", bookid).maybeSingle();
  if (error) throw error;
  return data;
}
export async function markScanHandled(id) {
  if (!id) return;
  await supabase.from("scan_event").update({ handled: true }).eq("id", id);
}
export async function registerCopy({
  bookid, title, thickness, author = null, publisher = null, research = null,
  titleTh = null, titleEn = null, meaningTh = null, meaningEn = null,
}) {
  const { data, error } = await supabase.rpc("register_copy", {
    p_bookid: bookid, p_title: title, p_thickness: thickness ?? null,
    p_author: author?.trim() || null, p_publisher: publisher?.trim() || null,
    p_research: research ?? null,
    p_title_th: titleTh?.trim() || null, p_title_en: titleEn?.trim() || null,
    p_meaning_th: meaningTh?.trim() || null, p_meaning_en: meaningEn?.trim() || null,
  });
  if (error) throw error;
  return data;
}
// Cover-reading mode (the Admin tab's basic/rich toggle). Demo mode has no
// app_setting table, so the choice just lives in memory for the session.
let demoResearchMode = "basic";
export async function fetchResearchMode() { return demoResearchMode; }
export async function setResearchMode(mode) {
  demoResearchMode = mode === "rich" ? "rich" : "basic";
  return demoResearchMode;
}
export async function borrowCopy({ bookid, borrower }) {
  const { data, error } = await supabase.rpc("borrow_copy", { p_bookid: bookid, p_borrower: borrower });
  if (error) throw error;
  return data;
}
export async function returnCopy({ bookid, finePaid = false }) {
  const { data, error } = await supabase.rpc("return_copy", { p_bookid: bookid, p_fine_paid: finePaid });
  if (error) throw error;
  return data;
}
export async function fetchBooks(limit = 200) {
  const { data } = await supabase.from("book").select("*").order("registered_at", { ascending: false }).limit(limit);
  return data ?? [];
}
export async function fetchRecentLoans(limit = 30) {
  const { data } = await supabase.from("borrow").select("*, book(title)").order("borrow_id", { ascending: false }).limit(limit);
  return data ?? [];
}
export async function fetchRecentScans(limit = 20) {
  const { data } = await supabase.from("scan_event").select("*").order("created_at", { ascending: false }).limit(limit);
  return data ?? [];
}
export async function fetchTelemetry(metric, hours = 24) {
  const since = new Date(Date.now() - hours * 3600_000).toISOString();
  const { data } = await supabase.from("telemetry").select("at,value").eq("metric", metric).gte("at", since).order("at", { ascending: true });
  return data ?? [];
}

// ---- demo strip: simulate what the Pi would write ----
function pickCopy(pred) { return db.book.find(pred)?.bookid; }
export const demoScans = {
  known: () => ({ bookid: pickCopy((b) => b.book_status === "available"), thickness_mm: 38 }),
  onLoan: () => {
    const l = view("v_open_loan").find((x) => x.days_overdue === 0);
    return l ? { bookid: l.bookid, thickness_mm: 41 } : null;
  },
  overdue: () => {
    const l = view("v_open_loan").find((x) => x.days_overdue > 0);
    return l ? { bookid: l.bookid, thickness_mm: 55 } : null;
  },
  unknown: () => ({ raw_qr: `CU-69015${String(950 + Math.floor(Math.random() * 49))}`, note: "unknown_qr",
                    ocr_title: "بداية المجتهد ونهاية المقتصد", ocr_confidence: 0.86, thickness_mm: 34,
                    ocr_title_th: "บิดายะตุลมุจญ์ตะฮิด วะนิฮายะตุลมุกตะศิด", ocr_title_en: "Bidayat al-Mujtahid wa Nihayat al-Muqtasid",
                    ocr_meaning_th: "จุดเริ่มต้นของนักวินิจฉัยและจุดสิ้นสุดของผู้ประหยัด",
                    ocr_meaning_en: "The Beginning for the Diligent Jurist and the End for the Moderate" }),
  // Rich mode, so `npm run demo` can rehearse the researched registration
  // screen too, not just basic mode — same canned record the real Check
  // tab uses (code/eval/research_results.json, photo 114808), and the same
  // two-phase write the Pi really does: note="researching" first, then a
  // second write landing the record a moment later.
  researched: () => ({ raw_qr: `CU-69015${String(950 + Math.floor(Math.random() * 49))}`,
                       note: "researching", thickness_mm: 25, __research: true }),
  none: () => ({ note: "no_qr_found", thickness_mm: 30 }),
  two: () => ({ note: "multiple_qr_in_frame" }),
};
export async function demoScan(kind) {
  const row = demoScans[kind]?.();
  if (!row) return;
  if (row.bookid) row.raw_qr = row.bookid;
  if (row.__research) {
    delete row.__research;
    const { data } = await supabase.from("scan_event").insert(row);
    const id = data?.[0]?.id;
    setTimeout(async () => {
      await supabase.from("scan_event").update({
        ocr_title: DEMO_RESEARCH.title.value, ocr_confidence: DEMO_RESEARCH.title.confidence,
        research: DEMO_RESEARCH, note: "unknown_qr",
      }).eq("id", id);
    }, 8000);
    return;
  }
  await supabase.from("scan_event").insert(row);
}
