/* The shelf: every registered copy, filterable by the category and subject
 * encoded in its code. Reads through the same fetchBooks()/fetchOpenLoan()
 * the dashboard and kiosk use. */
import { useEffect, useMemo, useState } from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { useTranslation } from "react-i18next";
import { fetchBooks, fetchOpenLoan } from "./supabase";
import { BookTitle, Icon, IdBadge, QrThumb, Reveal, StatusPill } from "./components/bits";
import { CATEGORIES, parseBookId, pick } from "./lib/bookid";
import { fmtDate, fmtNum } from "./lib/format";

export default function Catalog() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const reduce = useReducedMotion();
  const [books, setBooks] = useState([]);
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("all");
  const [sub, setSub] = useState("all");
  const [selected, setSelected] = useState(null);

  useEffect(() => { fetchBooks().then(setBooks); }, []);

  const parsed = useMemo(() => books.map((b) => ({ ...b, code: parseBookId(b.bookid) })), [books]);

  const presentCats = useMemo(
    () => Object.keys(CATEGORIES).filter((cc) => parsed.some((b) => b.code?.cc === cc)),
    [parsed]
  );
  const presentSubs = useMemo(() => {
    if (cat === "all") return [];
    return Object.keys(CATEGORIES[cat]?.subs ?? {}).filter((s) => parsed.some((b) => b.code?.cc === cat && b.code?.s === s));
  }, [parsed, cat]);

  const shown = parsed.filter((b) => {
    if (cat !== "all" && b.code?.cc !== cat) return false;
    if (sub !== "all" && b.code?.s !== sub) return false;
    const needle = q.trim().toLowerCase();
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
        <div className="chips" role="group">
          <Chip on={cat === "all"} onClick={() => { setCat("all"); setSub("all"); }}>{t("catalog.all")}</Chip>
          {presentCats.map((cc) => (
            <Chip key={cc} on={cat === cc} onClick={() => { setCat(cc); setSub("all"); }}>
              <span className="chip-code">{cc}</span> {pick(CATEGORIES[cc].name, lang)}
            </Chip>
          ))}
        </div>
        <AnimatePresence>
          {presentSubs.length > 1 && (
            <motion.div className="chips chips-sub" role="group" initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }}>
              <Chip on={sub === "all"} onClick={() => setSub("all")}>{t("catalog.all")}</Chip>
              {presentSubs.map((s) => (
                <Chip key={s} on={sub === s} onClick={() => setSub(s)}>
                  <span className="chip-code">{s}</span> {pick(CATEGORIES[cat].subs[s], lang)}
                </Chip>
              ))}
            </motion.div>
          )}
        </AnimatePresence>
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
                  className={`book-card cat-${b.code?.cc ?? "x"}`}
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
                  <span className="book-card-sub">{b.code ? pick(b.code.subcategory, lang) : t("book.unparsed")}</span>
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

function Chip({ on, onClick, children }) {
  return (
    <button className={`chip-btn ${on ? "on" : ""}`} aria-pressed={on} onClick={onClick}>{children}</button>
  );
}

function Drawer({ book, onClose }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const [loan, setLoan] = useState(null);
  const p = book.code;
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
        <dl className="facts-list">
          <dt>{t("book.status")}</dt><dd><StatusPill value={book.book_status} /></dd>
          {p && <><dt>{t("book.category")}</dt><dd>{pick(p.category, lang)}</dd></>}
          {p && <><dt>{t("book.subcategory")}</dt><dd>{pick(p.subcategory, lang)}</dd></>}
          {p && <><dt>{t("book.year")}</dt><dd>{p.yearBE}</dd></>}
          {p && <><dt>{t("book.serial")}</dt><dd className="num">{p.nnn}</dd></>}
          {book.copy_label && <><dt>{t("book.copyLabel")}</dt><dd dir="auto">{book.copy_label}</dd></>}
          <dt>{t("book.thickness")}</dt><dd>{book.thickness_mm != null ? `${fmtNum(book.thickness_mm, lang, 0)} ${t("common.mm")}` : "—"}</dd>
          <dt>{t("book.registered")}</dt><dd>{fmtDate(book.registered_at, lang)}</dd>
          {loan && <><dt>{t("catalog.loanBy")}</dt><dd dir="auto">{loan.borrower_name}</dd></>}
          {loan && <><dt>{t("catalog.loanDue")}</dt><dd>{fmtDate(loan.due_at, lang)} {loan.days_overdue > 0 && <StatusPill value="overdue" />}</dd></>}
        </dl>
        {p && <p className="muted small">{t("catalog.decodeNote")}</p>}
      </motion.aside>
    </>
  );
}
