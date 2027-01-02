import { defineConfig } from "@playwright/test";
const port = Number(process.env.TEST_WEB_PORT ?? 5173);
if (!Number.isInteger(port) || port < 1 || port > 65535)
  throw Error("Invalid test port");
const baseURL = "http://127.0.0.1:" + port;
export default defineConfig({
  testDir: "e2e",
  outputDir: process.env.TEST_WORK
    ? "test-results/live"
    : "test-results/mocked",
  use: { browserName: "chromium", baseURL, trace: "retain-on-failure" },
  webServer: {
    command: "npm run dev -- --port " + port,
    url: baseURL,
    reuseExistingServer: false,
  },
  projects: [
    {
      name: "mocked",
      testMatch: [
        "dashboard.spec.ts",
        "ci.spec.ts",
        "setup.spec.ts",
        "workers.spec.ts",
        "activity.spec.ts",
      ],
    },
    { name: "live", testMatch: "live-health.spec.ts", timeout: 100000 },
  ],
});
