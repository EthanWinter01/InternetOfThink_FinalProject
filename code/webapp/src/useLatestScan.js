/* Holds whatever the kiosk is currently looking at.
 *
 * The Pi inserts a scan_event row per camera trigger and decides nothing;
 * this hook subscribes to those inserts, looks up the copy and any live
 * loan, and resolves which of the five screens should be showing. All the
 * branching that used to live in decision_engine.py is here, in front of
 * a human who can cancel.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { supabase, fetchBook, fetchOpenLoan, markScanHandled } from "./supabase";

// Back to idle if nobody acts. Long enough to read a fine and find a
// wallet, short enough that the next patron isn't looking at a stale book.
const IDLE_AFTER_MS = 60_000;

export const SCREEN = {
  IDLE: "idle",
  UNREADABLE: "unreadable",   // A
  REGISTER: "register",       // B
  BORROW: "borrow",           // C
  RETURN: "return",           // D
  PAY_FINE: "pay_fine",       // E
};

export function useLatestScan() {
  const [screen, setScreen] = useState(SCREEN.IDLE);
  const [scan, setScan] = useState(null);
  const [book, setBook] = useState(null);
  const [loan, setLoan] = useState(null);
  const [error, setError] = useState(null);
  const timerRef = useRef(null);
  // Mirrors the showing scan's id so the idle timer can mark it handled
  // without being re-created (and restarted) every time `scan` changes.
  const scanIdRef = useRef(null);

  const goIdle = useCallback(() => {
    clearTimeout(timerRef.current);
    scanIdRef.current = null;
    setScreen(SCREEN.IDLE);
    setScan(null);
    setBook(null);
    setLoan(null);
    setError(null);
  }, []);

  /** Clear the screen AND retire the scan, so it isn't picked up again by
   *  the catch-up query below. Used by Cancel and by the idle timeout. */
  const dismiss = useCallback(async () => {
    const id = scanIdRef.current;
    goIdle();
    await markScanHandled(id); // after goIdle: the UI shouldn't wait on the network
  }, [goIdle]);

  // Lets the idle timer reach the current dismiss without being a
  // dependency of it (which would restart the timer on every render).
  const dismissRef = useRef(dismiss);
  useEffect(() => { dismissRef.current = dismiss; }, [dismiss]);

  const resolve = useCallback(async (row) => {
    clearTimeout(timerRef.current);
    scanIdRef.current = row.id;
    timerRef.current = setTimeout(() => { dismissRef.current(); }, IDLE_AFTER_MS);

    setScan(row);
    setError(null);
    setBook(null);
    setLoan(null);

    // No bookid and no raw_qr -> the decoder got nothing at all.
    if (!row.bookid && !row.raw_qr) {
      setScreen(SCREEN.UNREADABLE);
      return;
    }

    // A code we could read but have never registered. scan_event.bookid is
    // a foreign key, so an unknown value can only arrive in raw_qr -- which
    // is exactly what separates "register this" from "couldn't read it".
    if (!row.bookid) {
      setScreen(SCREEN.REGISTER);
      return;
    }

    try {
      const [bookRow, loanRow] = await Promise.all([
        fetchBook(row.bookid),
        fetchOpenLoan(row.bookid),
      ]);
      setBook(bookRow);
      setLoan(loanRow);

      if (!bookRow) {
        // Registered between the Pi's lookup and ours, or deleted. Treat as
        // unknown rather than guessing.
        setScreen(SCREEN.REGISTER);
      } else if (bookRow.book_status === "available") {
        setScreen(SCREEN.BORROW);
      } else if (loanRow && loanRow.days_overdue > 0) {
        setScreen(SCREEN.PAY_FINE);
      } else if (loanRow) {
        setScreen(SCREEN.RETURN);
      } else {
        // checkout with no open loan: the data is inconsistent. Say so
        // rather than silently offering an action that will fail.
        setError(
          "This copy is marked checked out but has no open loan. Ask a librarian to fix its status."
        );
        setScreen(SCREEN.UNREADABLE);
      }
    } catch (e) {
      setError(e.message ?? String(e));
      setScreen(SCREEN.UNREADABLE);
    }
  }, [goIdle]);

  useEffect(() => {
    const channel = supabase
      .channel("scan_event_inserts")
      .on(
        "postgres_changes",
        { event: "INSERT", schema: "public", table: "scan_event" },
        (payload) => resolve(payload.new)
      )
      // Rich mode writes the scan twice: once the instant the QR decodes, so
      // the screen reacts immediately, then again ~30s later when the cover
      // research lands. Without this the researched record would never reach
      // the page -- the patron would be left looking at the empty form the
      // first write produced.
      //
      // Guarded on the row we are actually showing: an UPDATE on some other
      // scan (the kiosk marking an older one handled, a background title
      // check on a different book) must not yank this patron's screen away.
      .on(
        "postgres_changes",
        { event: "UPDATE", schema: "public", table: "scan_event" },
        (payload) => {
          if (payload.new?.id === scanIdRef.current) resolve(payload.new);
        }
      )
      .subscribe();

    // Catch up on a scan that landed before this page was listening — a
    // reload, or coming back from another tab. Without this a patron whose
    // book was already scanned stares at "place your book" forever.
    // Bounded to the last two minutes so an abandoned scan from earlier in
    // the day can't greet the next person.
    (async () => {
      const since = new Date(Date.now() - 120_000).toISOString();
      const { data } = await supabase
        .from("scan_event")
        .select("*")
        .eq("handled", false)
        .gte("created_at", since)
        .order("created_at", { ascending: false })
        .limit(1);
      if (data?.length) resolve(data[0]);
    })();

    return () => {
      clearTimeout(timerRef.current);
      supabase.removeChannel(channel);
    };
  }, [resolve]);

  return { screen, scan, book, loan, error, setError, dismiss, goIdle };
}
