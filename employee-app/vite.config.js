import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const hub = process.env.HUB_URL || "http://localhost:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": hub,
      "/admin": hub,
      "/health": hub,
      "/ws": { target: hub.replace("http", "ws"), ws: true },
    },
  },
});
