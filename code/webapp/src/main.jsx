import React from "react";
import { createRoot } from "react-dom/client";
import { HashRouter } from "react-router-dom";
import "./i18n";
import App from "./App";
import "./styles.css";

createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    {/* Hash routes: works from `vite preview`, a static folder, or the Pi
        with no server-side rewrite rules. */}
    <HashRouter>
      <App />
    </HashRouter>
  </React.StrictMode>
);
