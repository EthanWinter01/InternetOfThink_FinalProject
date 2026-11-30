/* The operator's choice of how deeply the kiosk reads a new book's cover.
 *
 * It writes to the database rather than to local state, because the thing
 * that acts on it is the Raspberry Pi, and the Pi and the browser never talk
 * to each other directly. The Pi re-reads the setting at the start of each
 * registration, so a flip here takes effect on the very next new book —
 * without a restart, a deploy, or an SSH session.
 *
 * It is shown with its real cost and latency because that is the entire
 * decision. Rich mode is better on every accuracy measure we took; it is
 * also roughly twenty times the price and ten times the wait, which is why
 * it is a switch rather than the default.
 */
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { fetchResearchMode, setResearchMode } from "../supabase";
import { Icon } from "./bits";

const MODES = ["basic", "rich"];

export default function ModeToggle() {
  const { t } = useTranslation();
  const [mode, setMode] = useState(null);     // null = still loading
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    let alive = true;
    fetchResearchMode().then((m) => { if (alive) setMode(m); });
    return () => { alive = false; };
  }, []);

  async function choose(next) {
    if (next === mode || busy) return;
    setBusy(true);
    setError(null);
    // No optimistic update: this setting spends money, so the UI should show
    // what the database actually holds, not what we hoped it would hold.
    try {
      const saved = await setResearchMode(next);
      setMode(saved);
    } catch (e) {
      setError(e.message ?? String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mode-toggle">
      {error && (
        <div className="banner banner-err" role="alert">
          <Icon name="alert" /> {error}
        </div>
      )}

      <div className="mode-options" role="radiogroup" aria-label={t("mode.heading")}>
        {MODES.map((m) => (
          <button
            key={m}
            type="button"
            role="radio"
            aria-checked={mode === m}
            disabled={busy || mode === null}
            className={`mode-card ${mode === m ? "is-on" : ""}`}
            onClick={() => choose(m)}
          >
            <span className="mode-top">
              <span className="mode-dot" aria-hidden="true" />
              <strong>{t(`mode.${m}.name`)}</strong>
            </span>
            <span className="mode-desc">{t(`mode.${m}.desc`)}</span>
            <span className="mode-cost">
              <span><Icon name="clock" size={13} /> {t(`mode.${m}.time`)}</span>
              <span>{t(`mode.${m}.cost`)}</span>
            </span>
          </button>
        ))}
      </div>

      <p className="muted hint mode-foot">
        <Icon name="alert" size={14} /> {t("mode.foot")}
      </p>
    </div>
  );
}
