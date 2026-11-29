import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // host: true so the kiosk page is reachable from another machine on the
  // LAN, not just from the Pi itself.
  server: { host: true, port: 5173 },
  preview: { host: true, port: 5173 },
});
