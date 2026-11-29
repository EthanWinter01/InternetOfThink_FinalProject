/* Reads the meaning back out of a collection code: CU-YY CC S NNN.
 *
 *   YY  registration year, Buddhist Era 25YY
 *   CC  main category
 *   S   subject within that category
 *   NNN copy serial, unique across the collection
 *
 * Display only. The code is still an opaque primary key to the database —
 * nothing here is used to look a copy up or decide what a scan means.
 */

export const CATEGORIES = {
  "01": {
    name: { th: "อิสลามศึกษา", en: "Islamic Sciences", ar: "العلوم الإسلامية" },
    subs: {
      "1": { th: "ตัฟซีร/อุลูมุลกุรอาน", en: "Tafsir & Qur'anic Sciences", ar: "التفسير وعلوم القرآن" },
      "2": { th: "หะดีษ", en: "Hadith", ar: "الحديث" },
      "3": { th: "มุศฏอละหฺหะดีษ", en: "Hadith Terminology", ar: "مصطلح الحديث" },
      "4": { th: "อะกีดะฮ์", en: "Aqidah (Creed)", ar: "العقيدة" },
      "5": { th: "ฟิกฮ์", en: "Fiqh (Jurisprudence)", ar: "الفقه" },
      "6": { th: "อุศูลฟิกฮ์", en: "Usul al-Fiqh", ar: "أصول الفقه" },
      "7": { th: "ตะซกิยะฮ์/ตะเศาวุฟ", en: "Tazkiyah & Tasawwuf", ar: "التزكية والتصوف" },
      "8": { th: "ดุอาอ์/ซิกิร", en: "Du'a & Dhikr", ar: "الأدعية والأذكار" },
    },
  },
  "02": {
    name: { th: "ภาษาอาหรับ", en: "Arabic Language", ar: "اللغة العربية" },
    subs: { "1": { th: "นะห์วฺ/ไวยากรณ์", en: "Arabic Grammar (Nahw)", ar: "النحو" } },
  },
  "03": {
    name: { th: "ประวัติศาสตร์", en: "History", ar: "التاريخ" },
    subs: { "1": { th: "สีเราะฮ์/ประวัติศาสตร์", en: "Sirah & History", ar: "السيرة والتاريخ" } },
  },
  "09": {
    name: { th: "ยังไม่ระบุ", en: "Unidentified", ar: "غير محدد" },
    subs: { "0": { th: "ยังไม่ระบุ", en: "Unidentified", ar: "غير محدد" } },
  },
};

const RE = /^CU-(\d{2})(\d{2})(\d)(\d{3})$/;

/** Parts of a collection code, or null for anything else (DEMO-, typos…). */
export function parseBookId(id) {
  const m = RE.exec(String(id ?? "").replace(/\s+/g, ""));
  if (!m) return null;
  const [, yy, cc, s, nnn] = m;
  const cat = CATEGORIES[cc];
  return {
    yy, cc, s, nnn,
    yearBE: 2500 + Number(yy),
    category: cat?.name ?? null,
    subcategory: cat?.subs?.[s] ?? null,
  };
}

/** Localised name, falling back to English, then to nothing. */
export function pick(names, lang) {
  if (!names) return null;
  return names[lang] ?? names.en ?? null;
}
