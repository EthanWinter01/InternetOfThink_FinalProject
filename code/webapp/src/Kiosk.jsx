/* The patron-facing screen. One scan -> one of five states -> one button.
 *
 * Nothing here writes state on its own: every path below ends in a person
 * pressing something. That is the whole reason a misread is now recoverable
 * instead of destructive.
 */
import { useEffect, useState } from "react";
import { SCREEN, useLatestScan } from "./useLatestScan";
import { registerCopy, borrowCopy, returnCopy } from "./supabase";
import { publishGateOpen } from "./mqtt";

const STREAM_URL = import.meta.env.VITE_GATEWAY_STREAM_URL || "http://127.0.0.1:8000/stream";

function CameraFeed() {
  const [failed, setFailed] = useState(false);
  if (failed) {
    return <div className="feed-offline">Camera stream unreachable — check VITE_GATEWAY_STREAM_URL</div>;
  }
  return <img className="feed" src={STREAM_URL} alt="Live camera" onError={() => setFailed(true)} />;
}

export default function Kiosk() {
  const { screen, scan, book, loan, error, setError, dismiss } = useLatestScan();
  const [busy, setBusy] = useState(false);
  const [borrower, setBorrower] = useState("");
  const [title, setTitle] = useState("");
  const [done, setDone] = useState(null);

  // Re-seed the editable fields whenever a new scan arrives.
  useEffect(() => {
    setBorrower("");
    setTitle(scan?.ocr_title ?? "");
    setDone(null);
  }, [scan?.id]);

  async function run(action, successMessage, { openGate = false } = {}) {
    setBusy(true);
    setError(null);
    try {
      await action();
      // Gate opens only after the write has COMMITTED. A failed return must
      // never leave a patron with an open bin and no record.
      if (openGate) publishGateOpen();
      setDone(successMessage);
      // dismiss, not just clear: a finished scan has to be marked handled
      // or the catch-up query would show it again on the next page load.
      setTimeout(dismiss, 3500);
    } catch (e) {
      setError(e.message ?? String(e));
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <main className="kiosk ok">
        <h1>{done}</h1>
        <p className="muted">Returning to the start…</p>
      </main>
    );
  }

  if (screen === SCREEN.IDLE) {
    return (
      <main className="kiosk">
        <h1>Place your book on the plate</h1>
        <p className="muted">Make sure the QR card is facing up and not covering the title.</p>
        <CameraFeed />
      </main>
    );
  }

  return (
    <main className="kiosk">
      {error && <div className="banner err">{error}</div>}

      {/* ---------- A. nothing decoded ---------- */}
      {screen === SCREEN.UNREADABLE && (
        <>
          <h1>We couldn&apos;t read the code</h1>
          <p>
            {scan?.note === "multiple_qr_in_frame"
              ? "More than one code is in view. Please leave just one book on the plate."
              : "Straighten the card so the whole code is flat and visible, then try again."}
          </p>
          <CameraFeed />
          <div className="actions">
            <button onClick={dismiss}>Start over</button>
          </div>
        </>
      )}

      {/* ---------- B. a code we don't know yet ---------- */}
      {screen === SCREEN.REGISTER && (
        <>
          <h1>New book</h1>
          <p>
            Code <code>{scan?.raw_qr}</code> isn&apos;t registered yet. Check the title and save it.
          </p>
          <label>
            Title
            <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Title on the cover" />
          </label>
          {scan?.ocr_title && (
            <p className="muted">
              Suggested by the camera{typeof scan.ocr_confidence === "number" && ` (confidence ${scan.ocr_confidence.toFixed(2)})`} — edit it if it&apos;s wrong.
            </p>
          )}
          <div className="actions">
            <button
              className="primary"
              disabled={busy || !title.trim()}
              onClick={() =>
                run(
                  () => registerCopy({ bookid: scan.raw_qr, title: title.trim(), thickness: scan.thickness_mm }),
                  "Registered. Scan it again to borrow."
                )
              }
            >
              {busy ? "Saving…" : "Save book"}
            </button>
            <button onClick={dismiss}>Cancel</button>
          </div>
        </>
      )}

      {/* ---------- C. available -> borrow ---------- */}
      {screen === SCREEN.BORROW && (
        <>
          <h1>Borrow this book</h1>
          <BookFacts book={book} scan={scan} />
          <label>
            Your name
            <input value={borrower} onChange={(e) => setBorrower(e.target.value)} placeholder="Name" autoFocus />
          </label>
          <p className="muted">Due 7 days from today.</p>
          <div className="actions">
            <button
              className="primary"
              disabled={busy || !borrower.trim()}
              onClick={() =>
                run(
                  () => borrowCopy({ bookid: book.bookid, borrower: borrower.trim() }),
                  "Borrowed. Please take your book."
                )
              }
            >
              {busy ? "Working…" : "Borrow"}
            </button>
            <button onClick={dismiss}>Cancel</button>
          </div>
        </>
      )}

      {/* ---------- D. checked out, on time -> return ---------- */}
      {screen === SCREEN.RETURN && (
        <>
          <h1>Return this book</h1>
          <BookFacts book={book} scan={scan} />
          <p>
            Borrowed by <strong>{loan?.borrower_name}</strong>, due {fmtDate(loan?.due_at)}.
          </p>
          <p className="muted">If that isn&apos;t this book, press Cancel — the card may be on the wrong copy.</p>
          <div className="actions">
            <button
              className="primary"
              disabled={busy}
              onClick={() =>
                run(() => returnCopy({ bookid: book.bookid }), "Returned. The bin is open.", { openGate: true })
              }
            >
              {busy ? "Working…" : "Return"}
            </button>
            <button onClick={dismiss}>Cancel</button>
          </div>
        </>
      )}

      {/* ---------- E. overdue -> pay, then return ---------- */}
      {screen === SCREEN.PAY_FINE && (
        <>
          <h1>This book is overdue</h1>
          <BookFacts book={book} scan={scan} />
          <p>
            Borrowed by <strong>{loan?.borrower_name}</strong>, due {fmtDate(loan?.due_at)}.
          </p>
          <p className="fine">
            {loan?.days_overdue} {loan?.days_overdue === 1 ? "day" : "days"} late — {loan?.fine_due_thb} THB
          </p>
          <p className="muted">A librarian confirms payment before the book can be returned.</p>
          <div className="actions">
            <button
              className="primary"
              disabled={busy}
              onClick={() =>
                run(
                  () => returnCopy({ bookid: book.bookid, finePaid: true }),
                  "Paid and returned. The bin is open.",
                  { openGate: true }
                )
              }
            >
              {busy ? "Working…" : "Payment received — return"}
            </button>
            <button onClick={dismiss}>Cancel</button>
          </div>
        </>
      )}
    </main>
  );
}

function BookFacts({ book, scan }) {
  return (
    <div className="facts">
      <div className="facts-title">{book?.title || <em>no title on file</em>}</div>
      <div className="muted">
        <code>{book?.bookid}</code>
        {book?.copy_label ? ` · ${book.copy_label}` : ""}
        {typeof scan?.thickness_mm === "number" ? ` · measured ${scan.thickness_mm.toFixed(0)} mm` : ""}
      </div>
    </div>
  );
}

function fmtDate(iso) {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString();
}
