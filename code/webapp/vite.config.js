import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  // Demo mode (`npm run demo`, or VITE_DEMO=1) swaps the database and MQTT
  // modules for in-memory stand-ins so every screen can be previewed without
  // Supabase or the Pi. The real ./supabase and ./mqtt files are untouched.
  const demo = mode === "demo" || env.VITE_DEMO === "1";
  const here = (p) => fileURLToPath(new URL(p, import.meta.url));

  return {
    plugins: [react()],
    define: { __DEMO__: JSON.stringify(demo) },
    resolve: {
      alias: demo
        ? [
            { find: /^(\.\.?\/)+supabase$/, replacement: here("./src/demo/supabase.demo.js") },
            { find: /^(\.\.?\/)+mqtt$/, replacement: here("./src/demo/mqtt.demo.js") },
          ]
        : [],
    },
    // host: true so the kiosk page is reachable from another machine on the
    // LAN, not just from the Pi itself.
    server: { host: true, port: 5173 },
    preview: { host: true, port: 5173 },
  };
});
