import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// The dashboard is served by the FastAPI app at /dashboard/ (npm run build -> dist/).
// During development (npm run dev) API calls are proxied to the backend on port 8000.
export default defineConfig({
  base: "/dashboard/",
  plugins: [react()],
  server: { proxy: { "/api": "http://localhost:8000" } },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: "./src/test/setup.js",
  },
});
