/* Small shared pieces: the copy ID, status pills, icons, the
 * scroll-reveal wrapper and the client-side QR thumbnail. */
import { useEffect, useState } from "react";
import { motion, useReducedMotion } from "framer-motion";
import { useTranslation } from "react-i18next";
import QRCode from "qrcode";

/** A copy's code, shown exactly as printed. It's an opaque ID — nothing is
 *  read out of its digits (the old CU-YY CC S NNN scheme is retired). */
export function IdBadge({ id, size = "md" }) {
  return <code className={`id id-${size}`} dir="ltr">{id || "—"}</code>;
}

const TONE = {
  available: "ok", close: "ok",
  checkout: "info", open: "info",
  overdue: "err", title_mismatch: "err",
  unknown_qr: "warn", no_qr_found: "warn", multiple_qr_in_frame: "warn", qr_found_but_unreadable: "warn",
};

export function StatusPill({ value }) {
  const { t } = useTranslation();
  if (!value) return <span className="muted">—</span>;
  const tone = TONE[value] ?? "neutral";
  return (
    <span className={`pill pill-${tone}`}>
      <Icon name={tone === "ok" ? "check" : tone === "err" ? "alert" : tone === "warn" ? "dot" : "clock"} size={12} />
      {t(`status.${value}`, { defaultValue: value })}
    </span>
  );
}

const PATHS = {
  check: "M4 12.5l5 5L20 6.5",
  alert: "M12 8v5m0 3.5v.5M10.3 3.9L2.6 17.5A2 2 0 0 0 4.3 20.5h15.4a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z",
  dot: "M12 12m-4 0a4 4 0 1 0 8 0a4 4 0 1 0-8 0",
  clock: "M12 7v5l3 2M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18z",
  sun: "M12 4V2m0 20v-2m8-8h2M2 12h2m13.7-5.7l1.4-1.4M4.9 19.1l1.4-1.4m0-11.4L4.9 4.9m14.2 14.2l-1.4-1.4M12 8a4 4 0 1 0 0 8a4 4 0 0 0 0-8z",
  moon: "M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z",
  light: "M9 18h6m-5 3h4M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2.1h5c0-.9.4-1.6 1-2.1A6 6 0 0 0 12 3z",
  person: "M12 12a4 4 0 1 0 0-8a4 4 0 0 0 0 8zm-7 9a7 7 0 0 1 14 0",
  ruler: "M3 17L17 3l4 4L7 21zM7 13l2 2m1-5l2 2m1-5l2 2",
  wave: "M2 12h3l3-7 4 14 3-9 2 4h5",
  book: "M5 4h10a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3zm0 13a3 3 0 0 1 3-3h10",
  scan: "M4 8V5a1 1 0 0 1 1-1h3m8 0h3a1 1 0 0 1 1 1v3m0 8v3a1 1 0 0 1-1 1h-3m-8 0H5a1 1 0 0 1-1-1v-3M4 12h16",
  axes: "M4 20V4m0 16h16M4 20l9-9",
  search: "M11 4a7 7 0 1 0 0 14a7 7 0 0 0 0-14zm9 16l-4-4",
  x: "M6 6l12 12M18 6L6 18",
  lock: "M7 11V8a5 5 0 0 1 10 0v3M6 11h12v9H6zM12 15v2",
  tilt: "M4 20h16M6 20a10 10 0 0 1 4.5-8.4M12 20L6.5 8.5M14.5 6.5l3-3 3 3",
  sliders: "M4 6h10m4 0h2M4 12h4m4 0h8M4 18h12m4 0h0M14 4v4M8 10v4M16 16v4",
};

export function Icon({ name, size = 18, className = "" }) {
  return (
    <svg className={`icon ${className}`} width={size} height={size} viewBox="0 0 24 24" aria-hidden="true"
         fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d={PATHS[name] ?? PATHS.dot} />
    </svg>
  );
}

/** Fades a block up as it scrolls into view; instant with reduced motion. */
export function Reveal({ children, delay = 0, as = "div", className = "" }) {
  const reduce = useReducedMotion();
  const Tag = motion[as] ?? motion.div;
  return (
    <Tag
      className={className}
      initial={reduce ? false : { opacity: 0, y: 18 }}
      whileInView={{ opacity: 1, y: 0 }}
      viewport={{ once: true, margin: "-40px" }}
      transition={{ duration: 0.5, delay, ease: [0.2, 0.7, 0.2, 1] }}
    >
      {children}
    </Tag>
  );
}

/** QR rendered in the browser from the code itself — no image files needed. */
export function QrThumb({ value, size = 72 }) {
  const [svg, setSvg] = useState("");
  useEffect(() => {
    let alive = true;
    QRCode.toString(String(value ?? ""), { type: "svg", margin: 1, errorCorrectionLevel: "M",
      color: { dark: "#1d1a1c", light: "#ffffff" } })
      .then((s) => { if (alive) setSvg(s); })
      .catch(() => { if (alive) setSvg(""); });
    return () => { alive = false; };
  }, [value]);
  return (
    <span className="qr" style={{ width: size, height: size }} role="img" aria-label={`QR ${value}`}
          // Output of the qrcode library for our own value — not user HTML.
          dangerouslySetInnerHTML={{ __html: svg }} />
  );
}

/** How a scanned title is read aloud and what it means, in Thai and in English
 *  (the cover is usually Arabic). Renders nothing when the scan has none. */
/** How Claude read the title aloud, in Thai and English, plus what it means --
 *  for a librarian who may not read Arabic at all. Was a single muted line,
 *  easy to miss exactly when it matters most; now a card per language so it
 *  reads as a first-class part of the registration screen, not a footnote. */
export function TitleReadings({ scan }) {
  const { t } = useTranslation();
  const rows = [
    ["th", scan?.ocr_title_th, scan?.ocr_meaning_th],
    ["en", scan?.ocr_title_en, scan?.ocr_meaning_en],
  ].filter(([, reading, meaning]) => reading || meaning);
  if (!rows.length) return null;
  return (
    <div className="readings">
      {rows.map(([code, reading, meaning]) => (
        <div key={code} className={`reading-card reading-${code}`}>
          <span className="reading-badge" lang={code} aria-hidden="true">{code.toUpperCase()}</span>
          <div className="reading-body">
            <span className="reading-label">{t(`reading.${code}`)}</span>
            {reading && <p className="reading-text" lang={code} dir="auto">{reading}</p>}
            {meaning && <p className="reading-meaning" lang={code} dir="auto">{meaning}</p>}
          </div>
        </div>
      ))}
    </div>
  );
}

/** Same two cards as TitleReadings, but editable -- the registration screen's
 *  version. Seeded from whatever this scan read (basic mode fills it in;
 *  rich mode's own research never computes these, so they start blank there,
 *  same as a cover Claude couldn't read at all) and always confirmable by
 *  hand before Save, same as the title field.
 *
 *  `values` is {titleTh, titleEn, meaningTh, meaningEn}; `onChange` receives
 *  the whole next object, same calling convention as ResearchedRecord's
 *  onChange, so Kiosk.jsx can hold all of a registration's editable fields
 *  in one state object. */
export function ReadingFields({ values, onChange }) {
  const { t } = useTranslation();
  const set = (key) => (e) => onChange({ ...values, [key]: e.target.value });
  const CARDS = [
    { code: "th", readingKey: "titleTh", meaningKey: "meaningTh" },
    { code: "en", readingKey: "titleEn", meaningKey: "meaningEn" },
  ];
  return (
    <div className="readings readings-editable">
      {CARDS.map(({ code, readingKey, meaningKey }) => (
        <div key={code} className={`reading-card reading-${code}`}>
          <span className="reading-badge" lang={code} aria-hidden="true">{code.toUpperCase()}</span>
          <div className="reading-body">
            <label className="reading-label" htmlFor={`reading-${readingKey}`}>{t(`reading.${code}`)}</label>
            <input
              id={`reading-${readingKey}`} className="reading-input" dir="auto" lang={code}
              value={values[readingKey] ?? ""} onChange={set(readingKey)}
              placeholder={t(`reading.${code}Placeholder`)}
            />
            <label className="reading-label reading-label-sub" htmlFor={`reading-${meaningKey}`}>
              {t(`reading.meaning${code === "th" ? "Th" : "En"}`)}
            </label>
            <input
              id={`reading-${meaningKey}`} className="reading-input reading-input-meaning" dir="auto" lang={code}
              value={values[meaningKey] ?? ""} onChange={set(meaningKey)}
              placeholder={t(`reading.meaning${code === "th" ? "Th" : "En"}Placeholder`)}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

/** Title in its own script. dir="auto" lets Arabic run RTL inside an English page. */
export function BookTitle({ title, className = "" }) {
  const { t } = useTranslation();
  if (!title) return <em className={`muted ${className}`}>{t("book.noTitle")}</em>;
  return <span className={`book-title ${className}`} dir="auto">{title}</span>;
}
