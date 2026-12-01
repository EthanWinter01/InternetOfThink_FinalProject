import { lazy, Suspense, useEffect, useState } from "react";
import { NavLink, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { useTranslation } from "react-i18next";
import Kiosk from "./Kiosk";
import Dashboard from "./Dashboard";
import Catalog from "./Catalog";
import About from "./About";
import Diagnostics from "./Diagnostics";
import Admin from "./Admin";
import Wiring from "./Wiring";
import { configured } from "./supabase";
import { useSystemLock } from "./mqtt";
import { LANGS } from "./i18n";
import { Icon } from "./components/bits";

/* global __DEMO__ */
const DemoStrip = __DEMO__ ? lazy(() => import("./demo/DemoStrip")) : null;

const TABS = [
  ["/kiosk", "nav.kiosk"],
  ["/dashboard", "nav.dashboard"],
  ["/catalog", "nav.catalog"],
  ["/about", "nav.about"],
  ["/wiring", "nav.wiring"],
  ["/check", "nav.check"],
  ["/admin", "nav.admin"],
];

const THEME_KEY = "bookcheckin.theme";
const ROLE_KEY = "bookcheckin.role";
// Tabs a librarian never needs day to day: wiring diagrams, the hardware
// self-test suite, and the architecture write-up are for whoever is building
// or debugging the rig, not for someone checking books in and out.
const DEVELOPER_ONLY_TABS = new Set(["/about", "/wiring", "/check"]);

function useRoleMode() {
  const [role, setRole] = useState(() => {
    try { return localStorage.getItem(ROLE_KEY) === "librarian" ? "librarian" : "developer"; }
    catch { return "developer"; }
  });
  useEffect(() => {
    try { localStorage.setItem(ROLE_KEY, role); } catch { /* private mode */ }
  }, [role]);
  return [role, setRole];
}

function useTheme() {
  const [theme, setTheme] = useState(() => {
    const fromUrl = new URLSearchParams(window.location.search).get("theme");
    if (fromUrl === "light" || fromUrl === "dark") return fromUrl;
    try { return localStorage.getItem(THEME_KEY) || "auto"; } catch { return "auto"; }
  });
  useEffect(() => {
    const el = document.documentElement;
    if (theme === "auto") el.removeAttribute("data-theme"); else el.setAttribute("data-theme", theme);
    try { localStorage.setItem(THEME_KEY, theme); } catch { /* not remembered in private mode */ }
  }, [theme]);
  const isDark = theme === "dark" ||
    (theme === "auto" && typeof matchMedia !== "undefined" && matchMedia("(prefers-color-scheme: dark)").matches);
  return { isDark, toggle: () => setTheme(isDark ? "light" : "dark") };
}

function Brand() {
  const { t } = useTranslation();
  return (
    <NavLink to="/kiosk" className="brand" aria-label={t("app.name")}>
      {/* Three book spines — the pink one is "this copy". */}
      <svg className="brand-mark" viewBox="0 0 32 32" aria-hidden="true">
        <rect x="4" y="7" width="6" height="19" rx="1.5" fill="var(--ink-2)" />
        <rect x="11.5" y="4" width="6" height="22" rx="1.5" fill="var(--pink)" />
        <rect x="19" y="9" width="6" height="17" rx="1.5" transform="rotate(-12 22 26)" fill="var(--gold)" />
        <rect x="2" y="26" width="28" height="2.5" rx="1.25" fill="var(--ink-2)" />
      </svg>
      <span className="brand-text">
        <strong>{t("app.name")}</strong>
        <small>{t("app.tagline")}</small>
      </span>
    </NavLink>
  );
}

function LangSwitch() {
  const { t, i18n } = useTranslation();
  return (
    <div className="seg" role="group" aria-label={t("lang.label")}>
      {LANGS.map((l) => (
        <button key={l.code} lang={l.code} aria-pressed={i18n.language === l.code}
                className={i18n.language === l.code ? "on" : ""} onClick={() => i18n.changeLanguage(l.code)}>
          {i18n.language === l.code && <motion.span layoutId="lang-pill" className="seg-pill" />}
          <span className="seg-label">{l.label}</span>
        </button>
      ))}
    </div>
  );
}

const ROLES = ["developer", "librarian"];

function RoleSwitch({ role, setRole }) {
  const { t } = useTranslation();
  return (
    <div className="seg" role="group" aria-label={t("role.label")}>
      {ROLES.map((r) => (
        <button key={r} aria-pressed={role === r}
                className={role === r ? "on" : ""} onClick={() => setRole(r)}>
          {role === r && <motion.span layoutId="role-pill" className="seg-pill" />}
          <span className="seg-label">{t(`role.${r}`)}</span>
        </button>
      ))}
    </div>
  );
}

export default function App() {
  const { t } = useTranslation();
  const { isDark, toggle } = useTheme();
  const [role, setRole] = useRoleMode();
  const location = useLocation();
  const navigate = useNavigate();
  const reduce = useReducedMotion();
  const lock = useSystemLock();

  const visibleTabs = role === "librarian"
    ? TABS.filter(([to]) => !DEVELOPER_ONLY_TABS.has(to))
    : TABS;

  // A librarian switching modes while sitting on a now-hidden page (or a
  // bookmark pointing at one) would otherwise be stranded with no tab back
  // to it -- send them somewhere the librarian view actually shows.
  useEffect(() => {
    if (role === "librarian" && DEVELOPER_ONLY_TABS.has(location.pathname)) {
      navigate("/kiosk", { replace: true });
    }
  }, [role, location.pathname, navigate]);

  return (
    <div className="app">
      <header className="topbar">
        <Brand />
        <nav className="tabs" aria-label="Main">
          {visibleTabs.map(([to, key]) => (
            <NavLink key={to} to={to} className={({ isActive }) => `tab ${isActive ? "on" : ""}`}>
              {({ isActive }) => (
                <>
                  {t(key)}
                  {isActive && <motion.span layoutId="tab-underline" className="tab-underline" />}
                </>
              )}
            </NavLink>
          ))}
        </nav>
        <div className="topbar-tools">
          <RoleSwitch role={role} setRole={setRole} />
          <LangSwitch />
          <button className="icon-btn" onClick={toggle} aria-label={t("theme.toggle")} title={t("theme.toggle")}>
            <Icon name={isDark ? "sun" : "moon"} />
          </button>
        </div>
      </header>

      {__DEMO__ && <div className="demo-banner">{t("app.demo")}</div>}

      {lock.locked && (
        <div className="lock-banner" role="status">
          <Icon name="lock" size={16} />
          <span>{t("app.locked", { m: Math.max(1, Math.ceil(lock.secondsLeft / 60)) })}</span>
          <NavLink to="/admin">{t("app.lockedLink")}</NavLink>
        </div>
      )}

      {!configured ? (
        <main className="page setup">
          <h1>{t("setup.title")}</h1>
          <p dir="ltr">{t("setup.body")}</p>
          <p className="muted">{t("setup.demo")}</p>
        </main>
      ) : (
        <AnimatePresence mode="wait">
          <motion.div
            key={location.pathname}
            className="route"
            initial={reduce ? false : { opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            exit={reduce ? { opacity: 1 } : { opacity: 0, y: -6 }}
            transition={{ duration: 0.25 }}
          >
            <Routes location={location}>
              <Route path="/kiosk" element={<Kiosk />} />
              <Route path="/dashboard" element={<Dashboard />} />
              <Route path="/catalog" element={<Catalog />} />
              <Route path="/about" element={<About />} />
              <Route path="/wiring" element={<Wiring />} />
              <Route path="/check" element={<Diagnostics />} />
              <Route path="/admin" element={<Admin />} />
              <Route path="*" element={<Navigate to="/kiosk" replace />} />
            </Routes>
          </motion.div>
        </AnimatePresence>
      )}

      {DemoStrip && configured && location.pathname === "/kiosk" && (
        <Suspense fallback={null}><DemoStrip /></Suspense>
      )}
    </div>
  );
}
