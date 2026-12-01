/* The Pi gateway's HTTP base. One place, since both the kiosk and the Admin
 * tab now trigger a scan directly, and ComponentTests needs it too. */
const STREAM_URL = import.meta.env.VITE_GATEWAY_STREAM_URL || "http://127.0.0.1:8000/stream";
export const GATEWAY_URL = import.meta.env.VITE_GATEWAY_URL || new URL(STREAM_URL, window.location.href).origin;
