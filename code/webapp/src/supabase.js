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

export async function registerCopy({ bookid, title, thickness }) {
  const { data, error } = await supabase.rpc("register_copy", {
    p_bookid: bookid,
    p_title: title,
    p_thickness: thickness ?? null,
  });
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
