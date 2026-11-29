import { useState } from "react";
import Kiosk from "./Kiosk";
import Dashboard from "./Dashboard";
import Diagnostics from "./Diagnostics";
import { configured } from "./supabase";

const TABS = [
  ["kiosk", "Kiosk"],
  ["dash", "Dashboard"],
  ["check", "Check"],
];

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
          {TABS.map(([id, label]) => (
            <button key={id} className={tab === id ? "on" : ""} onClick={() => setTab(id)}>
              {label}
            </button>
          ))}
        </nav>
      </header>
      {tab === "kiosk" ? <Kiosk /> : tab === "dash" ? <Dashboard /> : <Diagnostics />}
    </>
  );
}
