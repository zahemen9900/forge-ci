import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
const target = process.env.FORGE_CI_PROXY_TARGET ?? "http://127.0.0.1:8420";
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/health": target, "/api": target } },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
