/* Admin tab: test each component on its own.
 *
 * The logic lives in lib/hwtests.js (pure, unit-tested against a simulated rig);
 * this file is only the buttons, the instructions and the results list.
 *
 * Tests that move the servo, light the ring, or could make the Pi start a scan
 * (the PIR one) are only enabled while the admin's system lock is on, so the
 * automation can't fight the test. Each finished test is saved in the browser
 * AND published (retained) on bookcheckin/system/test_report, so the results
 * can be read from outside — `npm run selftest` prints them.
 */
import { useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { publishActuator, publishTestReport, useLiveTelemetry } from "./mqtt";
import { TESTS, createTests } from "./lib/hwtests";
import { Icon } from "./components/bits";

const SAVE_KEY = "bookcheckin.componentTests";
const TONE = { pass: "ok", warn: "warn", fail: "err", running: "info", never: "neutral" };

function loadSaved() {
  try { return JSON.parse(localStorage.getItem(SAVE_KEY)) || {}; } catch { return {}; }
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export default function ComponentTests({ locked, connected, gatewayUrl }) {
  const { t } = useTranslation();
  const { state } = useLiveTelemetry();
  const stateRef = useRef(state);
  stateRef.current = state;

  const [results, setResults] = useState(loadSaved);
  const [running, setRunning] = useState(null);
  const [message, setMessage] = useState("");
  const [ask, setAsk] = useState(null);
  const [copied, setCopied] = useState(false);

  const io = useMemo(() => ({
    latest: (topic) => stateRef.current[topic],
    age: (topic) => { const p = stateRef.current[topic]; return p?.__t ? Date.now() - p.__t : Infinity; },
    sleep,
    async until(fn, ms) {
      const end = Date.now() + ms;
      while (Date.now() < end) { if (fn()) return true; await sleep(100); }
      return !!fn();
    },
    async collect(topic, ms) {
      const out = []; let last = stateRef.current[topic]; const end = Date.now() + ms;
      while (Date.now() < end) {
        await sleep(120);
        const p = stateRef.current[topic];
        if (p && p !== last) { out.push(p); last = p; }
      }
      return out;
    },
    send: publishActuator,
    async http(path, init) {
      const res = await fetch(gatewayUrl + path, { ...init, signal: AbortSignal.timeout(8000) });
      let body = null; try { body = await res.json(); } catch { /* not JSON */ }
      return { status: res.status, body };
    },
    say: setMessage,
    confirm: (q) => new Promise((resolve) => setAsk({ q, resolve })),
  }), [gatewayUrl]);
  const tests = useMemo(() => createTests(io), [io]);

  async function run(id) {
    setRunning(id);
    setResults((r) => ({ ...r, [id]: { status: "running", detail: "", at: Date.now() } }));
    let res;
    try { res = await tests[id](); } catch (e) { res = { status: "fail", detail: `test crashed: ${e.message}` }; }
    setMessage(""); setAsk(null);
    setResults((r) => {
      const next = { ...r, [id]: { ...res, at: Date.now() } };
      try { localStorage.setItem(SAVE_KEY, JSON.stringify(next)); } catch { /* private mode */ }
      publishTestReport({ tests: next });
      return next;
    });
    setRunning(null);
  }

  const allowed = (spec) => connected && !running && (!spec.needsLock || locked);

  async function runAutomatic() {
    for (const spec of TESTS) {
      if (spec.interactive || (spec.needsLock && !locked)) continue;
      await run(spec.id);
    }
  }

  async function copyReport() {
    const lines = TESTS.map((s) => {
      const r = results[s.id];
      return `${(r?.status || "never").toUpperCase().padEnd(7)}${t(`admin.tests.${s.id}.name`)} — ${r?.detail || ""}`;
    });
    try { await navigator.clipboard.writeText(`Component tests ${new Date().toLocaleString()}\n${lines.join("\n")}`); setCopied(true); setTimeout(() => setCopied(false), 2000); }
    catch { /* clipboard blocked */ }
  }

  const answer = (v) => { ask?.resolve(v); setAsk(null); };

  return (
    <>
      <p className="muted small">{t("admin.tests.lead")}</p>
      <div className="actions">
        <button className="btn btn-sm btn-primary" disabled={!connected || !!running} onClick={runAutomatic}>
          {running ? t("admin.tests.runningNow") : t("admin.tests.runAuto")}
        </button>
        <button className="btn btn-sm" onClick={copyReport}>{copied ? t("admin.tests.copied") : t("admin.tests.copy")}</button>
      </div>
      {!locked && <p className="muted small">{t("admin.tests.autoNote")}</p>}

      {(message || ask) && (
        <div className="banner banner-warn test-say" role="status" aria-live="polite">
          <Icon name="alert" />
          <div>
            {message && <div>{message}</div>}
            {ask && (
              <div className="test-ask">
                <strong>{t(`admin.tests.${ask.q}.ask`)}</strong>
                <span className="actions">
                  <button className="btn btn-sm btn-primary" onClick={() => answer(true)}>{t("admin.tests.yes")}</button>
                  <button className="btn btn-sm" onClick={() => answer(false)}>{t("admin.tests.no")}</button>
                </span>
              </div>
            )}
          </div>
        </div>
      )}

      <ul className="tests">
        {TESTS.map((spec) => {
          const r = results[spec.id];
          const st = r?.status || "never";
          return (
            <li key={spec.id} className="test-row">
              <div className="test-head">
                <span className={`pill pill-${TONE[st]}`}>{t(`admin.tests.status.${st}`)}</span>
                <strong>{t(`admin.tests.${spec.id}.name`)}</strong>
                {spec.interactive && <span className="muted small">· {t("admin.tests.hands")}</span>}
                <button className="btn btn-sm test-run" disabled={!allowed(spec)} onClick={() => run(spec.id)}>
                  {running === spec.id ? t("admin.tests.runningNow") : t("admin.tests.run")}
                </button>
              </div>
              <p className="muted small">
                {t(`admin.tests.${spec.id}.what`)}
                {spec.needsLock && !locked ? ` ${t("admin.tests.needsLock")}` : ""}
              </p>
              {r?.detail && <p className="test-detail" dir="ltr">{r.detail}</p>}
              {r?.at && st !== "running" && <p className="muted small" dir="ltr">{new Date(r.at).toLocaleTimeString()}</p>}
            </li>
          );
        })}
      </ul>
    </>
  );
}
