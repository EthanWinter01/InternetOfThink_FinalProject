/* The shelf: every registered copy, searchable by title or code. Reads
 * through the same fetchBooks()/fetchOpenLoan() the dashboard and kiosk use.
 * The code is an opaque ID — nothing (category, year, serial) is decoded
 * out of it. */
import { useEffect, useState } from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { useTranslation } from "react-i18next";
import { fetchBooks, fetchOpenLoan } from "./supabase";
import { BookTitle, Icon, IdBadge, QrThumb, Reveal, StatusPill, TitleReadings } from "./components/bits";
import { fmtDate, fmtNum } from "./lib/format";

export default function Catalog() {
  const { t } = useTranslation();
  const reduce = useReducedMotion();
  const [books, setBooks] = useState([]);
  const [q, setQ] = useState("");
  const [selected, setSelected] = useState(null);

  useEffect(() => { fetchBooks().then(setBooks); }, []);

  const needle = q.trim().toLowerCase();
  const shown = books.filter((b) => {
    if (!needle) return true;
    return (b.title ?? "").toLowerCase().includes(needle) ||
      b.bookid.toLowerCase().replace(/\s/g, "").includes(needle.replace(/\s/g, ""));
  });

  return (
    <main className="page catalog">
      <Reveal className="page-head">
        <div>
          <span className="eyebrow">{t("catalog.eyebrow")}</span>
          <h1 className="display">{t("catalog.title")}</h1>
          <p className="lead">{t("catalog.lead")}</p>
        </div>
      </Reveal>

      <Reveal className="filters" delay={0.05}>
        <label className="search">
          <Icon name="search" />
          <input dir="auto" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("catalog.search")} aria-label={t("catalog.search")} />
        </label>
        <span className="muted small">{t("catalog.count", { count: shown.length })}</span>
      </Reveal>

      {shown.length === 0 ? (
        <p className="muted empty">{t("catalog.empty")}</p>
      ) : (
        <motion.ul className="shelf" layout>
          <AnimatePresence>
            {shown.map((b, i) => (
              <motion.li
                key={b.bookid}
                layout
                initial={reduce ? false : { opacity: 0, y: 16 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, scale: 0.96 }}
                transition={{ duration: 0.3, delay: reduce ? 0 : Math.min(i, 12) * 0.03 }}
              >
                <motion.button
                  className="book-card"
                  onClick={() => setSelected(b)}
                  whileHover={reduce ? undefined : { y: -6, rotate: -0.6 }}
                  whileTap={{ scale: 0.98 }}
                >
                  <span className="book-spine" aria-hidden="true" />
                  <span className="book-card-top">
                    <StatusPill value={b.book_status} />
                    <QrThumb value={b.bookid} size={44} />
                  </span>
                  <BookTitle title={b.title} className="book-card-title" />
                  {b.copy_label && <span className="book-card-sub" dir="auto">{b.copy_label}</span>}
                  <IdBadge id={b.bookid} size="sm" />
                </motion.button>
              </motion.li>
            ))}
          </AnimatePresence>
        </motion.ul>
      )}

      <AnimatePresence>
        {selected && <Drawer book={selected} onClose={() => setSelected(null)} />}
      </AnimatePresence>
    </main>
  );
}

function Drawer({ book, onClose }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const [loan, setLoan] = useState(null);
  const rtl = document.documentElement.dir === "rtl";

  useEffect(() => {
    let alive = true;
    if (book.book_status === "checkout") fetchOpenLoan(book.bookid).then((l) => { if (alive) setLoan(l); }).catch(() => {});
    const onKey = (e) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => { alive = false; window.removeEventListener("keydown", onKey); };
  }, [book, onClose]);

  return (
    <>
      <motion.div className="scrim" onClick={onClose} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} />
      <motion.aside
        className="drawer" role="dialog" aria-modal="true" aria-label={book.title ?? book.bookid}
        initial={{ x: rtl ? "-100%" : "100%" }} animate={{ x: 0 }} exit={{ x: rtl ? "-100%" : "100%" }}
        transition={{ type: "spring", stiffness: 320, damping: 34 }}
      >
        <button className="icon-btn drawer-close" onClick={onClose} aria-label={t("common.close")} autoFocus>
          <Icon name="x" />
        </button>
        <div className="drawer-qr"><QrThumb value={book.bookid} size={168} /></div>
        <IdBadge id={book.bookid} size="lg" />
        <BookTitle title={book.title} className="drawer-title" />
        {/* TitleReadings reads a scan_event-shaped object (ocr_title_th etc.);
            the book row names the same four values without the ocr_ prefix,
            since they're what a librarian confirmed, not what one scan read. */}
        <TitleReadings scan={{
          ocr_title_th: book.title_th, ocr_title_en: book.title_en,
          ocr_meaning_th: book.meaning_th, ocr_meaning_en: book.meaning_en,
        }} />
        <dl className="facts-list">
          <dt>{t("book.status")}</dt><dd><StatusPill value={book.book_status} /></dd>
          {book.copy_label && <><dt>{t("book.copyLabel")}</dt><dd dir="auto">{book.copy_label}</dd></>}
          <dt>{t("book.thickness")}</dt><dd>{book.thickness_mm != null ? `${fmtNum(book.thickness_mm, lang, 0)} ${t("common.mm")}` : "—"}</dd>
          <dt>{t("book.registered")}</dt><dd>{fmtDate(book.registered_at, lang)}</dd>
          {loan && <><dt>{t("catalog.loanBy")}</dt><dd dir="auto">{loan.borrower_name}</dd></>}
          {loan && <><dt>{t("catalog.loanDue")}</dt><dd>{fmtDate(loan.due_at, lang)} {loan.days_overdue > 0 && <StatusPill value="overdue" />}</dd></>}
        </dl>
      </motion.aside>
    </>
  );
}
