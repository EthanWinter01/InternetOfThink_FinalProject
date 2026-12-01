/* The one manual scan trigger, shared between the Admin tab and the kiosk
 * idle screen — same button, same backend call (POST /api/trigger), so
 * either a librarian testing the Pi or a patron at the service point can
 * force a scan without needing the other page open. */
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { GATEWAY_URL } from "../lib/gateway";
import { Icon } from "./bits";

export default function ScanNowButton({ locked = false }) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [trigger, setTrigger] = useState(null);

  async function run() {
    setBusy(true);
    setTrigger({ tone: "muted", msg: t("admin.scanSending") });
    try {
      const res = await fetch(`${GATEWAY_URL}/api/trigger`, { method: "POST" });
      setTrigger(res.ok
        ? { tone: "ok", msg: t("admin.scanStarted") }
        : res.status === 423
          ? { tone: "warn", msg: t("admin.lockedScan") }
          : { tone: "warn", msg: t("admin.scanBusy") });
    } catch {
      setTrigger({ tone: "err", msg: t("admin.scanUnreachable") });
    }
    setBusy(false);
  }

  return (
    <div className="scan-now-hero">
      <button className="btn-scan" disabled={locked || busy} onClick={run}>
        <Icon name="scan" size={24} />
        {busy ? t("admin.scanSending") : t("admin.scanButton")}
      </button>
      <p className="muted small scan-now-hint">{t("admin.scanHint")}</p>
      {locked && <p className="small tone-warn">{t("admin.lockedScan")}</p>}
      {trigger && <p className={`small tone-${trigger.tone}`}>{trigger.msg}</p>}
    </div>
  );
}
