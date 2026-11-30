/* Rich mode's registration fields.
 *
 * Basic mode asks the librarian one question: is this title right? They can
 * only answer from the cover, which they may not be able to read.
 *
 * Rich mode asks the same question but shows its work — where each value came
 * from (the cover, a web search, or both agreeing), how sure it is on that
 * field alone, and a link that backs it. The confidence is deliberately
 * per-field, because that is how the reads actually come back: on one measured
 * cover the title landed at 0.85 with a source while the publisher sat at 0.00
 * with "could not establish". One overall number would have hidden both facts.
 *
 * Every field stays editable. Nothing here is authoritative — it is evidence
 * put in front of a human who presses Save.
 */
import { useTranslation } from "react-i18next";
import { Icon } from "./bits";

/** Buckets match how the measured reads cluster: corroborated fields came
 *  back 0.80-0.92, cover-only guesses 0.20-0.45, and the honest blanks 0.00.
 *  So 0.75 and 0.45 separate "accept", "check this" and "don't trust". */
function tier(c) {
  if (c >= 0.75) return "high";
  if (c >= 0.45) return "mid";
  return "low";
}

function Confidence({ value }) {
  const { t } = useTranslation();
  const pct = Math.round((value ?? 0) * 100);
  return (
    <span className={`conf conf-${tier(value ?? 0)}`} title={t("research.confTip", { pct })}>
      <span className="conf-bar" aria-hidden="true">
        <span className="conf-fill" style={{ width: `${pct}%` }} />
      </span>
      <span className="conf-num">{pct}%</span>
    </span>
  );
}

/** cover / web / cover+web / unknown — said in words, since "cover+web"
 *  (the cover and an independent source agreeing) is the whole reason to
 *  trust a field more than a bare read. */
function Provenance({ source }) {
  const { t } = useTranslation();
  const known = ["cover", "web", "cover+web"].includes(source);
  return (
    <span className={`prov prov-${known ? source.replace("+", "-") : "unknown"}`}>
      <Icon name={source === "cover" ? "scan" : source === "web" ? "light" : "check"} size={12} />
      {t(`research.source.${known ? source.replace("+", "_") : "unknown"}`)}
    </span>
  );
}

function FieldRow({ name, field, value, onChange, placeholder, required = false }) {
  const { t } = useTranslation();
  const f = field ?? {};
  const conf = f.confidence ?? 0;

  return (
    <div className={`rr-field rr-${tier(conf)}`}>
      <div className="rr-head">
        <label className="rr-label" htmlFor={`rr-${name}`}>
          {t(`research.field.${name}`)}
          {required && <span className="rr-req" aria-hidden="true">*</span>}
        </label>
        <div className="rr-badges">
          <Provenance source={f.source ?? "unknown"} />
          <Confidence value={conf} />
        </div>
      </div>

      <input
        id={`rr-${name}`}
        dir="auto"
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
      />

      {/* The note is where the useful caution lives ("this name is printed at
          the top right, but I can't tell if it's the publisher or only the
          sponsor"), so it is shown, not hidden behind a tooltip. */}
      {f.note && (
        <p className="rr-note">
          <Icon name="alert" size={13} /> <span dir="auto">{f.note}</span>
        </p>
      )}

      {f.evidence_url && (
        <a className="rr-src" href={f.evidence_url} target="_blank" rel="noreferrer noopener">
          <Icon name="light" size={13} />
          {t("research.checkSource")}
          <span className="rr-host">{hostOf(f.evidence_url)}</span>
        </a>
      )}
    </div>
  );
}

function hostOf(url) {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

export default function ResearchedRecord({ research, values, onChange }) {
  const { t } = useTranslation();
  const r = research ?? {};

  return (
    <div className="researched">
      {/* An unreadable cover or a failed call is a normal outcome, not an
          error state: the librarian just types the title as they would in
          basic mode. Saying so beats three empty fields at 0%. */}
      {r.readable === false && (
        <div className="banner banner-warn" role="status">
          <Icon name="alert" />
          <span dir="auto">{r.summary_for_librarian || t("research.unreadable")}</span>
        </div>
      )}

      {r.readable !== false && r.summary_for_librarian && (
        <p className="rr-summary" dir="auto">
          <Icon name="light" size={15} /> {r.summary_for_librarian}
        </p>
      )}

      <FieldRow
        name="title" required
        field={r.title} value={values.title}
        onChange={(v) => onChange({ ...values, title: v })}
        placeholder={t("kiosk.b.placeholder")}
      />
      <FieldRow
        name="author"
        field={r.author} value={values.author}
        onChange={(v) => onChange({ ...values, author: v })}
        placeholder={t("research.field.authorPlaceholder")}
      />
      <FieldRow
        name="publisher"
        field={r.publisher} value={values.publisher}
        onChange={(v) => onChange({ ...values, publisher: v })}
        placeholder={t("research.field.publisherPlaceholder")}
      />

      <p className="rr-foot muted">
        {t("research.foot")}
        {typeof r.searches === "number" && r.searches > 0 &&
          ` · ${t("research.searches", { count: r.searches })}`}
        {typeof r.research_latency_s === "number" && r.research_latency_s > 0 &&
          ` · ${r.research_latency_s.toFixed(0)}s`}
      </p>
    </div>
  );
}
