/* The patron-facing screen. One scan -> one of five states -> one button.
 *
 * Nothing here writes state on its own: every path below ends in a person
 * pressing something. That is the whole reason a misread is now recoverable
 * instead of destructive. (Screen choice lives in useLatestScan.js and the
 * database calls in supabase.js — both unchanged; this file is presentation.)
 */
import { useEffect, useState } from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { useTranslation } from "react-i18next";
import { SCREEN, useLatestScan } from "./useLatestScan";
import { registerCopy, borrowCopy, returnCopy } from "./supabase";
import { useSystemLock } from "./mqtt";
import { BookTitle, Icon, IdBadge, ReadingFields } from "./components/bits";
import ResearchedRecord from "./components/ResearchedRecord";
import ScanNowButton from "./components/ScanNowButton";
import { fmtDate, fmtMoney } from "./lib/format";

const STREAM_URL = import.meta.env.VITE_GATEWAY_STREAM_URL || "http://127.0.0.1:8000/stream";
// Must match IDLE_AFTER_MS in useLatestScan.js. Display only — the real
// timer lives there.
const IDLE_S = 60;

export function CameraFeed({ compact = false }) {
  const { t } = useTranslation();
  const [failed, setFailed] = useState(false);
  return (
    <figure className={`feed-frame ${compact ? "compact" : ""}`}>
      <span className={`chip ${failed ? "chip-muted" : "chip-live"}`}>
        <span className="chip-dot" /> {failed ? t("kiosk.feedOffline") : t("kiosk.feedLive")}
      </span>
      {failed ? (
        <div className="feed-offline">
          <Icon name="scan" size={36} />
          <span>{t("kiosk.feedOfflineHint")}</span>
        </div>
      ) : (
        <img className="feed" src={STREAM_URL} alt={t("kiosk.feedLive")} onError={() => setFailed(true)} />
      )}
    </figure>
  );
}

/** The idle illustration: a book on the plate and a pink sweep reading its card. */
function ScanSweep() {
  const reduce = useReducedMotion();
  return (
    <div className="sweep" aria-hidden="true">
      <svg viewBox="0 0 240 180">
        <rect x="20" y="150" width="200" height="10" rx="5" className="sweep-plate" />
        <rect x="58" y="34" width="124" height="116" rx="6" className="sweep-book" />
        <rect x="58" y="34" width="14" height="116" rx="3" className="sweep-spine" />
        <rect x="86" y="54" width="70" height="7" rx="3.5" className="sweep-line" />
        <rect x="94" y="68" width="54" height="5" rx="2.5" className="sweep-line soft" />
        <g transform="translate(138 106)">
          <rect width="34" height="34" rx="3" className="sweep-card" />
          {[[4, 4], [20, 4], [4, 20]].map(([x, y]) => (
            <rect key={`${x}${y}`} x={x} y={y} width="10" height="10" rx="1.5" className="sweep-finder" />
          ))}
          <rect x="20" y="20" width="4" height="4" className="sweep-finder" />
          <rect x="26" y="24" width="4" height="6" className="sweep-finder" />
        </g>
      </svg>
      {!reduce && <span className="sweep-beam" />}
    </div>
  );
}

/** A ring that drains over the 60 s before the kiosk goes back to idle. */
function Countdown({ scanId }) {
  const { t } = useTranslation();
  const [left, setLeft] = useState(IDLE_S);
  useEffect(() => {
    setLeft(IDLE_S);
    const started = Date.now();
    const timer = setInterval(() => setLeft(Math.max(0, IDLE_S - Math.floor((Date.now() - started) / 1000))), 250);
    return () => clearInterval(timer);
  }, [scanId]);
  const c = 2 * Math.PI * 15;
  return (
    <div className="countdown" title={t("kiosk.backIn", { s: left })}>
      <svg viewBox="0 0 36 36" aria-hidden="true">
        <circle cx="18" cy="18" r="15" className="cd-track" />
        <circle cx="18" cy="18" r="15" className="cd-fill" strokeDasharray={c} strokeDashoffset={c * (1 - left / IDLE_S)} />
      </svg>
      <span>{t("kiosk.backIn", { s: left })}</span>
    </div>
  );
}

function Screen({ k, tone = "", children }) {
  const reduce = useReducedMotion();
  return (
    <motion.section
      key={k}
      className={`screen ${tone}`}
      initial={reduce ? false : { opacity: 0, y: 24, scale: 0.985 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      exit={reduce ? { opacity: 1 } : { opacity: 0, y: -16 }}
      transition={{ duration: 0.35, ease: [0.2, 0.7, 0.2, 1] }}
    >
      {children}
    </motion.section>
  );
}

export default function Kiosk() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const { screen, scan, book, loan, error, setError, dismiss } = useLatestScan();
  const { locked } = useSystemLock();
  const [busy, setBusy] = useState(false);
  const [borrower, setBorrower] = useState("");
  const [title, setTitle] = useState("");
  const [done, setDone] = useState(null);
  // Rich mode's two extra fields, plus the Thai/English reading + meaning --
  // these last four are independent of basic/rich: both modes show and save
  // them, since both can seed from this SCAN's own ocr_title_th etc. (rich
  // mode's research never computes them, so they simply start blank there,
  // the same as a cover Claude couldn't read at all in basic mode).
  const [extra, setExtra] = useState({
    title: "", author: "", publisher: "",
    titleTh: "", titleEn: "", meaningTh: "", meaningEn: "",
  });

  // A scan carries a research record only when the Pi was in rich mode at
  // the moment it ran. So the screen follows the SCAN, not the current
  // setting -- flipping the toggle must not change how an already-captured
  // scan is displayed.
  const research = scan?.research ?? null;
  // Rich mode's first write lands the moment the QR decodes, carrying no
  // record yet -- the Pi is still searching. The form would be misleading
  // while that is true, so the screen says so instead.
  const researching = scan?.note === "researching";

  // Re-seed the editable fields whenever a new scan arrives -- and again the
  // moment a research record lands on the scan we are already showing, which
  // is a second write under the SAME id. Keying on the id alone would show
  // the researched values never, because the effect would not re-run.
  // Nothing typed is lost: the fields are not editable while researching.
  useEffect(() => {
    setBorrower("");
    const seed = scan?.research ?? null;
    setTitle(seed?.title?.value ?? scan?.ocr_title ?? "");
    setExtra({
      title: seed?.title?.value ?? scan?.ocr_title ?? "",
      author: seed?.author?.value ?? "",
      publisher: seed?.publisher?.value ?? "",
      titleTh: scan?.ocr_title_th ?? "",
      titleEn: scan?.ocr_title_en ?? "",
      meaningTh: scan?.ocr_meaning_th ?? "",
      meaningEn: scan?.ocr_meaning_en ?? "",
    });
    setDone(null);
  }, [scan?.id, Boolean(scan?.research)]);

  // One name for "the title that will be saved", whichever mode drew it.
  const pendingTitle = research ? extra.title : title;

  // No openGate option any more: the servo tilts the camera instead of
  // opening a bin, so a successful return has nothing to actuate.
  async function run(action, successMessage) {
    setBusy(true);
    setError(null);
    try {
      await action();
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

  const working = <>{t("kiosk.working")}</>;
  const key = done ? `done-${scan?.id}` : `${screen}-${scan?.id ?? "none"}`;

  // The admin has the system locked for component testing: the Pi isn't
  // scanning, so show why instead of a screen that can't do anything.
  if (locked) {
    return (
      <main className="page kiosk">
        <Screen k="locked" tone="screen-idle">
          <div className="idle-copy">
            <span className="eyebrow">{t("kiosk.eyebrow")}</span>
            <h1 className="display">{t("kiosk.locked.title")}</h1>
            <p className="lead">{t("kiosk.locked.body")}</p>
          </div>
        </Screen>
      </main>
    );
  }

  return (
    <main className="page kiosk">
      <AnimatePresence mode="wait">
        {done ? (
          <Screen k={key} tone="screen-ok">
            <motion.svg className="done-check" viewBox="0 0 52 52" aria-hidden="true">
              <motion.circle cx="26" cy="26" r="23" initial={{ pathLength: 0 }} animate={{ pathLength: 1 }} transition={{ duration: 0.5 }} />
              <motion.path d="M15 27l7 7 15-16" initial={{ pathLength: 0 }} animate={{ pathLength: 1 }} transition={{ duration: 0.4, delay: 0.35 }} />
            </motion.svg>
            <h1>{done}</h1>
            <p className="muted">{t("kiosk.returning")}</p>
          </Screen>
        ) : screen === SCREEN.IDLE ? (
          <Screen k={key} tone="screen-idle">
            <div className="idle-grid">
              <div className="idle-copy">
                <span className="eyebrow">{t("kiosk.eyebrow")}</span>
                <h1 className="display">{t("kiosk.idleTitle")}</h1>
                <p className="lead">{t("kiosk.idleHint")}</p>
                <ScanNowButton />
                <ol className="steps">
                  {["step1", "step2", "step3"].map((s, i) => (
                    <li key={s} style={{ animationDelay: `${0.15 + i * 0.12}s` }}>
                      <span className="step-n">{i + 1}</span>{t(`kiosk.${s}`)}
                    </li>
                  ))}
                </ol>
              </div>
              <ScanSweep />
            </div>
            <CameraFeed />
          </Screen>
        ) : (
          <Screen k={key} tone={screen === SCREEN.PAY_FINE ? "screen-alert" : ""}>
            <div className="screen-top">
              <span className="eyebrow">
                {screen === SCREEN.UNREADABLE ? "A" : screen === SCREEN.REGISTER ? "B"
                  : screen === SCREEN.BORROW ? "C" : screen === SCREEN.RETURN ? "D" : "E"}
              </span>
              <Countdown scanId={scan?.id} />
            </div>

            {error && <div className="banner banner-err" role="alert"><Icon name="alert" /> {error}</div>}

            {/* ---------- A. nothing decoded ---------- */}
            {screen === SCREEN.UNREADABLE && (
              <>
                <h1>{t("kiosk.a.title")}</h1>
                <p className="lead">{scan?.note === "multiple_qr_in_frame" ? t("kiosk.a.multi") : t("kiosk.a.flat")}</p>
                <CameraFeed compact />
                <div className="actions">
                  <button className="btn btn-primary" onClick={dismiss}>{t("kiosk.a.button")}</button>
                </div>
              </>
            )}

            {/* ---------- B. a code we don't know yet ---------- */}
            {screen === SCREEN.REGISTER && (
              <>
                <h1>{t("kiosk.b.title")}</h1>
                <p className="lead">{t("kiosk.b.body")}</p>
                <div className="catalog-card">
                  <span className="cc-label">{t("kiosk.b.code")}</span>
                  <IdBadge id={scan?.raw_qr} size="lg" />
                </div>
                {/* Rich mode, still searching: the QR is already decoded and
                    on screen, so acknowledge the book and say what is being
                    waited on rather than showing an empty form. */}
                {researching ? (
                  <Researching />
                ) : research ? (
                  <ResearchedRecord research={research} values={extra} onChange={setExtra} />
                ) : (
                  <>
                    <label className="field">
                      <span>{t("kiosk.b.titleLabel")}</span>
                      <input dir="auto" value={title} onChange={(e) => setTitle(e.target.value)} placeholder={t("kiosk.b.placeholder")} />
                    </label>
                    {scan?.ocr_title && (
                      <p className="muted hint">
                        <Icon name="scan" size={14} /> {t("kiosk.b.suggested")}
                        {typeof scan.ocr_confidence === "number" && ` (${t("kiosk.b.confidence", { c: scan.ocr_confidence.toFixed(2) })})`}
                      </p>
                    )}
                  </>
                )}
                {/* Editable in both modes: rich mode's own research never
                    computes these, so they simply start blank there. */}
                {!researching && <ReadingFields values={extra} onChange={setExtra} />}
                <div className="actions">
                  <button
                    className="btn btn-primary"
                    disabled={busy || !pendingTitle.trim()}
                    onClick={() =>
                      run(
                        () => registerCopy({
                          bookid: scan.raw_qr,
                          title: pendingTitle.trim(),
                          thickness: scan.thickness_mm,
                          // Null in basic mode, so the RPC call is unchanged.
                          author: research ? extra.author : null,
                          publisher: research ? extra.publisher : null,
                          research,
                          titleTh: extra.titleTh, titleEn: extra.titleEn,
                          meaningTh: extra.meaningTh, meaningEn: extra.meaningEn,
                        }),
                        t("kiosk.b.done")
                      )
                    }
                  >
                    {busy ? t("kiosk.b.saving") : t("kiosk.b.save")}
                  </button>
                  <button className="btn" onClick={dismiss}>{t("common.cancel")}</button>
                </div>
              </>
            )}

            {/* ---------- C. available -> borrow ---------- */}
            {screen === SCREEN.BORROW && (
              <>
                <h1>{t("kiosk.c.title")}</h1>
                <BookFacts book={book} scan={scan} />
                <label className="field">
                  <span>{t("kiosk.c.nameLabel")}</span>
                  <input dir="auto" value={borrower} onChange={(e) => setBorrower(e.target.value)} placeholder={t("kiosk.c.namePlaceholder")} autoFocus />
                </label>
                <p className="muted hint"><Icon name="clock" size={14} /> {t("kiosk.c.due")}</p>
                <div className="actions">
                  <button
                    className="btn btn-primary"
                    disabled={busy || !borrower.trim()}
                    onClick={() =>
                      run(
                        () => borrowCopy({ bookid: book.bookid, borrower: borrower.trim() }),
                        t("kiosk.c.done")
                      )
                    }
                  >
                    {busy ? working : t("kiosk.c.button")}
                  </button>
                  <button className="btn" onClick={dismiss}>{t("common.cancel")}</button>
                </div>
              </>
            )}

            {/* ---------- D. checked out, on time -> return ---------- */}
            {screen === SCREEN.RETURN && (
              <>
                <h1>{t("kiosk.d.title")}</h1>
                <BookFacts book={book} scan={scan} stamp={<DueStamp due={loan?.due_at} lang={lang} />} />
                <p className="loan-line">
                  {t("kiosk.d.borrowedBy")} <strong dir="auto">{loan?.borrower_name}</strong> · {t("kiosk.d.dueOn")} {fmtDate(loan?.due_at, lang)}
                </p>
                <p className="muted hint"><Icon name="alert" size={14} /> {t("kiosk.d.wrongCard")}</p>
                <div className="actions">
                  <button
                    className="btn btn-primary"
                    disabled={busy}
                    onClick={() =>
                      run(() => returnCopy({ bookid: book.bookid }), t("kiosk.d.done"))
                    }
                  >
                    {busy ? working : t("kiosk.d.button")}
                  </button>
                  <button className="btn" onClick={dismiss}>{t("common.cancel")}</button>
                </div>
              </>
            )}

            {/* ---------- E. overdue -> pay, then return ---------- */}
            {screen === SCREEN.PAY_FINE && (
              <>
                <h1>{t("kiosk.e.title")}</h1>
                <BookFacts book={book} scan={scan} stamp={<DueStamp due={loan?.due_at} lang={lang} overdue />} />
                <p className="loan-line">
                  {t("kiosk.d.borrowedBy")} <strong dir="auto">{loan?.borrower_name}</strong> · {t("kiosk.d.dueOn")} {fmtDate(loan?.due_at, lang)}
                </p>
                <div className="fine">
                  <span className="fine-days">{t("kiosk.e.late", { count: loan?.days_overdue ?? 0 })}</span>
                  <span className="fine-amount">
                    {fmtMoney(loan?.fine_due_thb, lang)} <small>{t("common.thb")}</small>
                  </span>
                </div>
                <p className="muted hint">{t("kiosk.e.librarian")}</p>
                <div className="actions">
                  <button
                    className="btn btn-primary"
                    disabled={busy}
                    onClick={() =>
                      run(
                        () => returnCopy({ bookid: book.bookid, finePaid: true }),
                        t("kiosk.e.done")
                      )
                    }
                  >
                    {busy ? working : t("kiosk.e.button")}
                  </button>
                  <button className="btn" onClick={dismiss}>{t("common.cancel")}</button>
                </div>
              </>
            )}
          </Screen>
        )}
      </AnimatePresence>
    </main>
  );
}

/** Rich mode's wait. The QR is decoded and shown above this; what's still
 *  running is the cover read and the web search, which measured ~31s median
 *  and 45s worst case. The bar is paced to 35s rather than pretending to
 *  track real progress -- there is no progress signal to track, and a fake
 *  one that stalls at 90% is worse than an honest estimate. */
function Researching() {
  const { t } = useTranslation();
  const reduce = useReducedMotion();
  return (
    <div className="researching" role="status" aria-live="polite">
      <div className="rs-bar" aria-hidden="true">
        <motion.span
          className="rs-fill"
          initial={reduce ? { width: "35%" } : { width: "4%" }}
          animate={{ width: "92%" }}
          transition={{ duration: reduce ? 0 : 35, ease: "easeOut" }}
        />
      </div>
      <p className="rs-title">{t("research.working")}</p>
      <p className="muted small">{t("research.workingHint")}</p>
    </div>
  );
}

function DueStamp({ due, lang, overdue = false }) {
  const { t } = useTranslation();
  if (!due) return null;
  return (
    <motion.div className={`stamp ${overdue ? "stamp-overdue" : ""}`}
                initial={{ scale: 1.6, opacity: 0, rotate: -18 }} animate={{ scale: 1, opacity: 1, rotate: -8 }}
                transition={{ type: "spring", stiffness: 260, damping: 16, delay: 0.25 }}>
      <span>{overdue ? t("status.overdue") : t("kiosk.d.dueOn")}</span>
      <strong>{fmtDate(due, lang)}</strong>
    </motion.div>
  );
}

function BookFacts({ book, scan, stamp = null }) {
  const { t } = useTranslation();
  return (
    <div className="catalog-card facts">
      <BookTitle title={book?.title} className="facts-title" />
      <div className="facts-meta">
        <IdBadge id={book?.bookid} />
        {book?.copy_label ? <span dir="auto">· {book.copy_label}</span> : null}
        {typeof scan?.thickness_mm === "number" ? <span>· {t("book.measured", { mm: scan.thickness_mm.toFixed(0) })}</span> : null}
      </div>
      {stamp}
    </div>
  );
}
