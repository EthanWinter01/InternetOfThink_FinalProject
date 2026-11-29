/* Locale-aware formatting only — no arithmetic on dates or money. Fines and
 * due dates arrive already computed by Postgres. */
import { localeOf } from "../i18n";

export function fmtDate(iso, lang) {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString(localeOf(lang), { day: "numeric", month: "short", year: "numeric" });
}

export function fmtTime(iso, lang) {
  if (!iso) return "—";
  return new Date(iso).toLocaleTimeString(localeOf(lang), { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function fmtNum(v, lang, digits = 2) {
  if (typeof v !== "number" || Number.isNaN(v)) return "—";
  return v.toLocaleString(localeOf(lang), { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function fmtMoney(v, lang) {
  const n = Number(v);
  if (Number.isNaN(n)) return "—";
  return n.toLocaleString(localeOf(lang), { maximumFractionDigits: 2 });
}
