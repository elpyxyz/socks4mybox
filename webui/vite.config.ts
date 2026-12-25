import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // While developing, the API is that of the web UI on this machine.
  server: { proxy: { "/api": "http://127.0.0.1:8088" } },
  // The Content-Security-Policy allows no files written into the page itself.
  build: { assetsInlineLimit: 0 },
  test: { environment: "happy-dom" },
});
