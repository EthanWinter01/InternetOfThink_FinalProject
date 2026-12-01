import { createClient } from "@supabase/supabase-js";

const url = import.meta.env.VITE_SUPABASE_URL;
const anonKey = import.meta.env.VITE_SUPABASE_ANON_KEY;

export const configured = Boolean(url && anonKey);

// Still construct a client when unconfigured so imports don't explode; every
// call just fails and the UI shows the setup banner instead of a blank page.
export const supabase = createClient(url || "http://localhost", anonKey || "missing", {
  auth: { persistSession: false },
});

/** The copy with this QR value, or null if it was never registered. */
export async function fetchBook(bookid) {
  const { data, error } = await supabase
    .from("book")
    .select("*")
    .eq("bookid", bookid)
    .maybeSingle();
  if (error) throw error;
  return data;
}

/** The live loan on this copy, with days_overdue and fine already computed
 *  by Postgres -- the browser never calculates a fine itself. */
export async function fetchOpenLoan(bookid) {
  const { data, error } = await supabase
    .from("v_open_loan")
    .select("*")
    .eq("bookid", bookid)
    .maybeSingle();
  if (error) throw error;
  return data;
}

export async function markScanHandled(id) {
  if (!id) return;
  await supabase.from("scan_event").update({ handled: true }).eq("id", id);
}

// ---- state changes: all of them go through the SQL functions, which are
// atomic and enforce the "no closing an unpaid overdue loan" rule ----

/** Register a copy. author/publisher/research are rich mode only and stay
 *  null in basic mode -- the SQL function defaults them, so a basic-mode
 *  call is byte-for-byte the call it always made.
 *
 *  `research` is the whole record as the Pi returned it, stored verbatim so
 *  a librarian can later see WHY a field was accepted, not just what. The
 *  values saved are the ones the human confirmed on screen, which may differ
 *  from what the record proposed -- that is the point of the screen.
 *
 *  title_th/title_en/meaning_th/meaning_en are the Thai-script reading, the
 *  English-letter reading, and a short translation in each language -- shown
 *  editable on the registration screen regardless of mode (rich mode's own
 *  research never computes them, so they start blank there, same as a cover
 *  Claude couldn't read at all in basic mode). Separate from scan_event's
 *  own ocr_title_th etc.: those record what THIS SCAN read; these are what
 *  the librarian actually confirmed, and what the catalog shows. */
export async function registerCopy({
  bookid, title, thickness, author = null, publisher = null, research = null,
  titleTh = null, titleEn = null, meaningTh = null, meaningEn = null,
}) {
  const { data, error } = await supabase.rpc("register_copy", {
    p_bookid: bookid,
    p_title: title,
    p_thickness: thickness ?? null,
    p_author: author?.trim() || null,
    p_publisher: publisher?.trim() || null,
    p_research: research ?? null,
    p_title_th: titleTh?.trim() || null,
    p_title_en: titleEn?.trim() || null,
    p_meaning_th: meaningTh?.trim() || null,
    p_meaning_en: meaningEn?.trim() || null,
  });
  if (error) throw error;
  return data;
}

// ---- cover-reading mode ----
//
//   basic  Claude reads the title off the cover.             ~3s,  ~$0.01
//   rich   ...and corroborates it online, returning author,
//          publisher, a confidence per field and a source.   ~31s, ~$0.19
//
// The setting lives in the database rather than in the browser because the
// Pi is the thing that acts on it, and the two never talk directly. Reading
// it is a plain select; writing goes through an RPC, because anon has no
// UPDATE on app_setting.

/** Current mode. Falls back to "basic" -- the cheap side -- on any error, so
 *  a failed read can never silently opt the kiosk into paid research. */
export async function fetchResearchMode() {
  const { data, error } = await supabase
    .from("app_setting")
    .select("value")
    .eq("key", "research_mode")
    .maybeSingle();
  if (error || !data) return "basic";
  return data.value === "rich" ? "rich" : "basic";
}

export async function setResearchMode(mode) {
  const { data, error } = await supabase.rpc("set_research_mode", { p_mode: mode });
  if (error) throw error;
  return data;
}

export async function borrowCopy({ bookid, borrower }) {
  const { data, error } = await supabase.rpc("borrow_copy", {
    p_bookid: bookid,
    p_borrower: borrower,
  });
  if (error) throw error;
  return data;
}

export async function returnCopy({ bookid, finePaid = false }) {
  const { data, error } = await supabase.rpc("return_copy", {
    p_bookid: bookid,
    p_fine_paid: finePaid,
  });
  if (error) throw error;
  return data;
}

// ---- dashboard reads ----

export async function fetchBooks(limit = 200) {
  const { data } = await supabase
    .from("book")
    .select("*")
    .order("registered_at", { ascending: false })
    .limit(limit);
  return data ?? [];
}

export async function fetchRecentLoans(limit = 30) {
  const { data } = await supabase
    .from("borrow")
    .select("*, book(title)")
    .order("borrow_id", { ascending: false })
    .limit(limit);
  return data ?? [];
}

export async function fetchRecentScans(limit = 20) {
  const { data } = await supabase
    .from("scan_event")
    .select("*")
    .order("created_at", { ascending: false })
    .limit(limit);
  return data ?? [];
}

export async function fetchTelemetry(metric, hours = 24) {
  const since = new Date(Date.now() - hours * 3600_000).toISOString();
  const { data } = await supabase
    .from("telemetry")
    .select("at,value")
    .eq("metric", metric)
    .gte("at", since)
    .order("at", { ascending: true });
  return data ?? [];
}
