/* Small shared pieces: the colour-coded ID, status pills, icons, the
 * scroll-reveal wrapper and the client-side QR thumbnail. */
import { useEffect, useState } from "react";
import { motion, useReducedMotion } from "framer-motion";
import { useTranslation } from "react-i18next";
import QRCode from "qrcode";
import { parseBookId } from "../lib/bookid";

/** Same colour coding as the printed cards, so screen and label read as one system. */
export function IdBadge({ id, size = "md" }) {
  const p = parseBookId(id);
  if (!p) return <code className={`id id-${size}`} dir="ltr">{id || "—"}</code>;
  return (
    <code className={`id id-${size}`} dir="ltr" aria-label={id}>
      <span className="id-cu">CU-</span>
      <span className="id-yy">{p.yy}</span>{" "}
      <span className="id-cc">{p.cc}</span>{" "}
      <span className="id-s">{p.s}</span>{" "}
      <span className="id-nnn">{p.nnn}</span>
    </code>
  );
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
  gate: "M4 20V9l8-5 8 5v11M9 20v-6h6v6",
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

/** Title in its own script. dir="auto" lets Arabic run RTL inside an English page. */
export function BookTitle({ title, className = "" }) {
  const { t } = useTranslation();
  if (!title) return <em className={`muted ${className}`}>{t("book.noTitle")}</em>;
  return <span className={`book-title ${className}`} dir="auto">{title}</span>;
}
