/* Demo mode only: buttons that write the same scan_event rows the Pi would,
 * so the five kiosk screens can be walked through in a video or a review. */
import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { demoScan } from "./supabase.demo.js";
import { Icon } from "../components/bits";

const KINDS = ["known", "onLoan", "overdue", "unknown", "researched", "none", "two"];

export default function DemoStrip() {
  const { t } = useTranslation();

  // ?scan=overdue (etc.) fires one demo scan on load — for screenshots and
  // for jumping straight to a screen while recording the video.
  useEffect(() => {
    const kind = new URLSearchParams(window.location.search).get("scan");
    if (!KINDS.includes(kind)) return;
    const timer = setTimeout(() => demoScan(kind), 500);
    return () => clearTimeout(timer);
  }, []);

  return (
    <div className="demo-strip" role="toolbar" aria-label={t("demo.strip")}>
      <span className="demo-label"><Icon name="scan" size={14} /> {t("demo.strip")}</span>
      {KINDS.map((k) => (
        <button key={k} onClick={() => demoScan(k)}>{t(`demo.${k}`)}</button>
      ))}
    </div>
  );
}
