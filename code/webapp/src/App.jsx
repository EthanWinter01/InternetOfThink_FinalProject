import { useState } from "react";
import Kiosk from "./Kiosk";
import Dashboard from "./Dashboard";
import { configured } from "./supabase";

export default function App() {
  const [tab, setTab] = useState("kiosk");

  if (!configured) {
    return (
      <main className="kiosk">
        <h1>Not configured yet</h1>
        <p>
          Copy <code>.env.example</code> to <code>.env.local</code> and fill in{" "}
          <code>VITE_SUPABASE_URL</code> and <code>VITE_SUPABASE_ANON_KEY</code>, then restart{" "}
          <code>npm run dev</code>.
        </p>
      </main>
    );
  }

  return (
    <>
      <header className="topbar">
        <strong>Book Check-In</strong>
        <nav>
          <button className={tab === "kiosk" ? "on" : ""} onClick={() => setTab("kiosk")}>
            Kiosk
          </button>
          <button className={tab === "dash" ? "on" : ""} onClick={() => setTab("dash")}>
            Dashboard
          </button>
        </nav>
      </header>
      {tab === "kiosk" ? <Kiosk /> : <Dashboard />}
    </>
  );
}
