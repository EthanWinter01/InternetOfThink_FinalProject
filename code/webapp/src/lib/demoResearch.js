/* A real researched record, for demonstrating rich mode without a Pi.
 *
 * Not invented: this is the verbatim output for photo 20260917_114808.jpg in
 * code/eval/research_results.json, trimmed only where a note ran long. It was
 * chosen over the other nineteen because one row exercises all three
 * confidence tiers at once, which is exactly what the screen needs to prove:
 *
 *   title      0.85  cover+web  recovered -- the plain read returned NOTHING
 *                               here (null at 0.20: "ornate Kufic lettering,
 *                               letterforms ambiguous"). Search used the one
 *                               legible fragment, the author line, to find
 *                               the work and corroborate the title.
 *   author     0.88  cover+web  the fragment that made the recovery possible
 *   publisher  0.00  unknown    honestly blank -- "the bottom of the cover
 *                               has a calligraphic logo I could not read"
 *
 * That last line is the one worth pointing at in a demo: rich mode does not
 * become uniformly confident just because search succeeded. It got the title
 * it could corroborate and left alone the field it could not.
 */
export const DEMO_RESEARCH = {
  title: {
    value: "شرح قطر الندى وبل الصدى ومعه كتاب سبيل الهدى",
    confidence: 0.85,
    source: "cover+web",
    evidence_url: "https://waqfeya.com/book.php?bid=9500",
    note: "The cover is photographed sideways and the title is in ornate display calligraphy that is hard to read. The wording matches the smaller subtitle lines on the cover and the catalogue entries for this work.",
  },
  author: {
    value: "ابن هشام الأنصاري (Ibn Hisham al-Ansari)",
    confidence: 0.88,
    source: "cover+web",
    evidence_url: "https://waqfeya.com/book.php?bid=9500",
    note: "The small text on the cover reads as the work of Abu Muhammad ʿAbd Allah Jamal al-Din ibn Hisham al-Ansari. Waqfeya and other catalogues agree.",
  },
  publisher: {
    value: null,
    confidence: 0.0,
    source: "unknown",
    evidence_url: null,
    note: "I could not establish the publisher from this cover. The bottom has a calligraphic logo I could not read, next to a line of small gold text.",
  },
  overall_confidence: 0.6,
  readable: true,
  summary_for_librarian:
    "Ibn Hisham al-Ansari's classic Arabic grammar text, Sharh Qatr al-Nada wa Ball al-Sada, including the companion commentary Subul al-Huda by Muhammad Muhyi al-Din ʿAbd al-Hamid. Title and author are well supported and match several catalogue entries. The publisher could not be established — please check the title page.",
  searches: 5,
  research_latency_s: 30.9,
  model: "claude-sonnet-5-5",
};
