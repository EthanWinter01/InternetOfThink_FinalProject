/* Three interface languages. Book titles are never translated — they always
 * render in the script they were catalogued in, whatever the UI language. */
import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import en from "./en.json";
import th from "./th.json";
import ar from "./ar.json";

export const LANGS = [
  { code: "th", label: "ไทย", dir: "ltr", locale: "th-TH" },
  { code: "en", label: "EN", dir: "ltr", locale: "en-GB" },
  // Gregorian calendar + Latin digits keep dates and amounts unambiguous next
  // to the BE years and THB figures used everywhere else on the kiosk.
  { code: "ar", label: "عربي", dir: "rtl", locale: "ar-u-ca-gregory-nu-latn" },
];

const KEY = "bookcheckin.lang";

function stored() {
  try { return localStorage.getItem(KEY); } catch { return null; }
}

function applyDocument(code) {
  const lang = LANGS.find((l) => l.code === code) ?? LANGS[0];
  document.documentElement.lang = lang.code;
  document.documentElement.dir = lang.dir;
}

// ?lang=ar in the URL wins (handy for sharing a link or a demo), then the
// remembered choice, then Thai.
const fromUrl = new URLSearchParams(window.location.search).get("lang");
const pickable = (c) => LANGS.some((l) => l.code === c);
const initial = pickable(fromUrl) ? fromUrl : pickable(stored()) ? stored() : "th";

i18n.use(initReactI18next).init({
  resources: { en: { translation: en }, th: { translation: th }, ar: { translation: ar } },
  lng: initial,
  fallbackLng: "en",
  interpolation: { escapeValue: false }, // React already escapes
  returnNull: false,
});

applyDocument(initial);

i18n.on("languageChanged", (code) => {
  applyDocument(code);
  try { localStorage.setItem(KEY, code); } catch { /* private mode: language just isn't remembered */ }
});

export function localeOf(code) {
  return (LANGS.find((l) => l.code === code) ?? LANGS[1]).locale;
}

export default i18n;
