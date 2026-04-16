import { defineConfig } from "@playwright/test";
import { loadE2EEnv } from "./tests/e2e/test-env";

const env = loadE2EEnv(__dirname);

export default defineConfig({
  testDir: "./tests/e2e",
  fullyParallel: true,
  reporter: "list",
  globalSetup: "./tests/e2e/global-setup.ts",
  use: {
    baseURL: env.baseUrl,
    storageState: env.storageStatePath,
    trace: "on-first-retry",
  },
});
