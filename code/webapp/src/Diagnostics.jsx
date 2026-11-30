/* Development tool: proves the web <-> database wiring actually works, and
 * drives the kiosk without needing the Pi or hand-written SQL.
 *
 * It exists because "is the database really connected?" was otherwise only
 * answerable by pasting queries into the Supabase editor — which is slow,
 * and silently mangles right-to-left titles on the way through the
 * clipboard. Every check here hits the same client the real screens use,
 * so a green row means the real screens can do it too.
 */
import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { supabase, configured } from "./supabase";
import { DEMO_RESEARCH } from "./lib/demoResearch";

const DEMO = [
  { bookid: "DEMO-0001", title: "Sahih al-Bukhari", thickness: 42.0, label: "Copy 1" },
  { bookid: "DEMO-0002", title: "Sahih al-Bukhari", thickness: 41.5, label: "Copy 2" },
  { bookid: "DEMO-0003", title: "Sahih al-Bukhari", thickness: 42.3, label: "Copy 3" },
];

export default function Diagnostics() {
  const { t } = useTranslation();
  const [checks, setChecks] = useState([]);
  const [running, setRunning] = useState(false);
  const [log, setLog] = useState([]);
  const [bookid, setBookid] = useState("DEMO-0001");

  const say = useCallback((msg, tone = "ok") => {
    setLog((prev) => [{ msg, tone, at: new Date().toLocaleTimeString() }, ...prev].slice(0, 12));
  }, []);

  const runChecks = useCallback(async () => {
    setRunning(true);
    const results = [];

    const check = async (name, fn) => {
      try {
        const detail = await fn();
        results.push({ name, ok: true, detail });
      } catch (e) {
        results.push({ name, ok: false, detail: e.message ?? String(e) });
      }
      setChecks([...results]);
    };

    await check("Config present", async () => {
      if (!configured) throw new Error("VITE_SUPABASE_URL / VITE_SUPABASE_ANON_KEY missing from .env.local");
      return new URL(import.meta.env.VITE_SUPABASE_URL).hostname;
    });

    // Permission state FIRST. A blocked SELECT and an empty table are
    // indistinguishable over the API -- both return zero rows, no error --
    // so counting rows alone would report a cheerful green while nothing
    // works. diagnose() reads the real grants and policies server-side.
    await check("Table permissions", async () => {
      const { data, error } = await supabase.rpc("diagnose");
      if (error) throw error;
      const broken = (data ?? []).filter(
        (t) => !t.anon_select || (t.rls_enabled && t.policies === 0)
      );
      if (broken.length) {
        throw new Error(
          broken
            .map((t) =>
              !t.anon_select
                ? `${t.table_name}: no SELECT grant`
                : `${t.table_name}: RLS on with no policy — reads silently return nothing`
            )
            .join("; ") + ". Re-run schema.sql."
        );
      }
      return (data ?? [])
        .map((t) => `${t.table_name} (${t.policies} ${t.policies === 1 ? "policy" : "policies"})`)
        .join(", ");
    });

    // app_setting is last because it is the newest: if migration_rich_mode.sql
    // hasn't been run, this is the check that says so, instead of a mode
    // toggle that appears to work and silently stays on basic.
    for (const table of ["book", "borrow", "scan_event", "telemetry", "v_open_loan", "app_setting"]) {
      await check(`Read "${table}"`, async () => {
        const { count, error } = await supabase.from(table).select("*", { count: "exact", head: true });
        if (error) throw error;
        return `${count ?? 0} row${count === 1 ? "" : "s"}`;
      });
    }

    // fine_for() is read-only, so calling it proves the SQL functions were
    // created and are callable without changing anything.
    await check("Call SQL function fine_for()", async () => {
      const { data, error } = await supabase.rpc("fine_for", { p_due_at: new Date().toISOString() });
      if (error) throw error;
      return `returned ${data} (0 = not overdue, correct)`;
    });

    await check("Realtime subscription", async () => {
      return await new Promise((resolve, reject) => {
        const timer = setTimeout(() => {
          supabase.removeChannel(ch);
          reject(new Error("timed out after 8s — check Realtime is enabled for scan_event"));
        }, 8000);
        const ch = supabase
          .channel(`diag-${Math.random().toString(16).slice(2)}`)
          .on("postgres_changes", { event: "INSERT", schema: "public", table: "scan_event" }, () => {})
          .subscribe((status) => {
            if (status === "SUBSCRIBED") {
              clearTimeout(timer);
              supabase.removeChannel(ch);
              resolve("subscribed to scan_event inserts");
            } else if (status === "CHANNEL_ERROR" || status === "TIMED_OUT") {
              clearTimeout(timer);
              supabase.removeChannel(ch);
              reject(new Error(status));
            }
          });
      });
    });

    setRunning(false);
  }, []);

  useEffect(() => { runChecks(); }, [runChecks]);

  // ---- actions that drive the kiosk ----

  async function seedDemo() {
    try {
      for (const d of DEMO) {
        const { error } = await supabase.rpc("register_copy", {
          p_bookid: d.bookid, p_title: d.title, p_thickness: d.thickness, p_copy_label: d.label,
        });
        // Re-seeding is normal; a duplicate key just means it's already there.
        if (error && !/duplicate key/i.test(error.message)) throw error;
      }
      say("Created 3 demo copies sharing one title (DEMO-0001/2/3).");
      runChecks();
    } catch (e) { say(e.message, "err"); }
  }

  async function simulate(kind) {
    const row =
      kind === "unreadable" ? { note: "no_qr_found", thickness_mm: 30 }
      : kind === "two_codes" ? { note: "multiple_qr_in_frame" }
      : kind === "unknown"  ? { raw_qr: `NEW-${Date.now().toString().slice(-5)}`, note: "unknown_qr",
                                ocr_title: "A Book The Camera Just Read", ocr_confidence: 0.82, thickness_mm: 25 }
      // Rich mode writes in two phases, so the rehearsal does too (below).
      : kind === "researched" ? { raw_qr: `NEW-${Date.now().toString().slice(-5)}`,
                                note: "researching", thickness_mm: 25 }
      : { bookid, raw_qr: bookid, thickness_mm: 38 };

    if (kind === "researched") return simulateResearch(row);

    const { error } = await supabase.from("scan_event").insert(row);
    if (error) say(error.message, "err");
    else say(`Scan sent. Switch to the Kiosk tab — the screen should already have changed.`);
  }

  /** Rehearses rich mode end to end without a Pi or an API call.
   *
   *  The timing is the point, not a nicety: the real gateway inserts the
   *  instant the QR decodes and PATCHes the record in ~30s later, so the
   *  kiosk shows the code, then a progress bar, then the sourced record.
   *  Inserting it all at once would look right here and nothing like the
   *  thing being demonstrated. DELAY_MS matches the measured median. */
  async function simulateResearch(row) {
    const DELAY_MS = 8000;   // shortened from the real ~31s, for rehearsal
    const { data, error } = await supabase
      .from("scan_event").insert(row).select("id").single();
    if (error) return say(error.message, "err");

    say(`Phase 1 sent. Switch to the Kiosk tab now — you should see the code and a progress bar. The record lands in ${DELAY_MS / 1000}s.`);
    setTimeout(async () => {
      const { error: e2 } = await supabase.from("scan_event").update({
        ocr_title: DEMO_RESEARCH.title.value,
        ocr_confidence: DEMO_RESEARCH.title.confidence,
        research: DEMO_RESEARCH,
        note: "unknown_qr",
      }).eq("id", data.id);
      say(e2 ? e2.message : "Phase 2 sent — the researched record should have filled itself in.",
          e2 ? "err" : "ok");
    }, DELAY_MS);
  }

  // Both go through DEMO--only SQL functions rather than touching tables:
  // the browser holds no UPDATE or DELETE rights, and the functions refuse
  // any bookid that isn't a demo one.
  async function makeOverdue() {
    const { data, error } = await supabase.rpc("demo_make_overdue", { p_bookid: bookid, p_days: 3 });
    if (error) say(error.message, "err");
    else if (!data) say(`No open loan on ${bookid} — borrow it first, then come back.`, "warn");
    else say(`${bookid} is now 3 days overdue. Send a scan to see the fine screen.`);
  }

  async function clearDemo() {
    const { error } = await supabase.rpc("demo_reset");
    if (error) say(error.message, "err");
    else { say("Demo copies and their loans deleted."); runChecks(); }
  }

  const allOk = checks.length > 0 && checks.every((c) => c.ok);

  return (
    <main className="page dash check">
      <div className={`banner banner-${running ? "warn" : allOk ? "ok" : "err"}`}>
        {running ? "Running checks…"
          : allOk ? "All checks passed — the website is talking to the database."
          : "Something failed. The red row below says what."}
      </div>

      <section className="panel">
        <h2 className="spine">{t("check.title")}</h2>
        <p className="muted">{t("check.lead")}</p>
        <div className="tablewrap">
          <table>
            <thead><tr><th>Check</th><th>Result</th><th>Detail</th></tr></thead>
            <tbody>
              {checks.map((c) => (
                <tr key={c.name}>
                  <td>{c.name}</td>
                  <td><span className={`pill ${c.ok ? "ok" : "err"}`}>{c.ok ? "pass" : "fail"}</span></td>
                  <td style={{ whiteSpace: "normal" }}>{c.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="actions">
          <button onClick={runChecks} disabled={running}>{running ? "Checking…" : "Run again"}</button>
        </div>
      </section>

      <section className="panel">
        <h2 className="spine">{t("check.drive")}</h2>
        <p className="muted">{t("check.driveLead")}</p>

        <div className="actions">
          <button className="primary" onClick={seedDemo}>1. Create 3 demo copies</button>
          <button onClick={clearDemo}>Delete demo data</button>
        </div>

        <label style={{ maxWidth: "22rem", marginTop: "1rem" }}>
          Copy to scan
          <input value={bookid} onChange={(e) => setBookid(e.target.value)} />
        </label>

        <div className="actions">
          <button className="primary" onClick={() => simulate("known")}>2. Scan this copy</button>
          <button onClick={makeOverdue}>3. Make its loan 3 days overdue</button>
        </div>

        <div className="actions">
          <button onClick={() => simulate("unknown")}>Scan an unregistered code</button>
          <button onClick={() => simulate("unreadable")}>Scan with no code</button>
          <button onClick={() => simulate("two_codes")}>Scan with two codes</button>
        </div>

        <div className="actions">
          <button onClick={() => simulate("researched")}>Scan an unregistered code (rich mode)</button>
        </div>
        <p className="muted" style={{ marginTop: ".5rem" }}>
          Rehearses rich mode in two phases, as the Pi really does it: the code
          appears instantly, then the record fills in 8 seconds later (the real
          wait is about 30). Uses a real measured record, photo <code>114808</code>.
          Worth pointing at on camera: the title is 85% and sourced, the author 88%
          and sourced, and the publisher is left <strong>blank at 0%</strong> because
          the bottom of that cover genuinely couldn&apos;t be read — searching did not
          make it pretend otherwise. Basic mode returned <em>nothing at all</em> for
          this book; the search recovered it from the one legible line. No API call
          is made and nothing is spent.
        </p>

        <p className="muted" style={{ marginTop: "1rem" }}>
          The sequence worth seeing: create the demo copies, scan <code>DEMO-0001</code> and
          borrow it, then scan <code>DEMO-0002</code>. The second one offers <strong>Borrow</strong>,
          not Return — a different physical copy of the same title, which is the case the old
          title-based design got wrong.
        </p>
      </section>

      {log.length > 0 && (
        <section className="panel">
          <h2>Activity</h2>
          <div className="tablewrap">
            <table>
              <tbody>
                {log.map((l, i) => (
                  <tr key={i}>
                    <td className="muted">{l.at}</td>
                    <td style={{ whiteSpace: "normal" }}>
                      <span className={`pill ${l.tone}`}>{l.tone === "err" ? "error" : l.tone === "warn" ? "note" : "ok"}</span>{" "}
                      {l.msg}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </main>
  );
}
