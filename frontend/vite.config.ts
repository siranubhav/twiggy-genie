import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development the page runs on port 5173 and passes API calls to FastAPI on port 8000.
// Live, FastAPI serves the built page itself, so both share one address.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://127.0.0.1:8000" } },
});
