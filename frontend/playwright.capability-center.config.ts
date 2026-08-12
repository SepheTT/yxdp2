import { defineConfig } from "@playwright/test";
import { loadE2EEnv } from "./tests/e2e/test-env";

process.env.PLAYWRIGHT_BASE_URL ??= "http://127.0.0.1:3102";
const env = loadE2EEnv(__dirname);
const serverUrl = new URL(env.baseUrl);
const serverPort = serverUrl.port || (serverUrl.protocol === "https:" ? "443" : "80");

export default defineConfig({
  testDir: "./tests/e2e",
  testMatch: "capability-center.spec.ts",
  fullyParallel: false,
  reporter: "list",
  outputDir: "test-results/capability-center",
  use: {
    baseURL: env.baseUrl,
    trace: "on-first-retry",
  },
  webServer: {
    command: `FORCE_SKILL_STUDIO=true NEXT_DIST_DIR=.next-dev-e2e npm run dev -- --hostname ${serverUrl.hostname} --port ${serverPort}`,
    url: env.baseUrl,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
