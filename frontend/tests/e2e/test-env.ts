import fs from "node:fs";
import path from "node:path";

export type E2EEnv = {
  baseUrl: string;
  apiBaseUrl: string;
  adminUsername: string;
  adminPassword: string;
  authDebugMode: boolean;
  storageStatePath: string;
};

function loadEnvFile(envPath: string) {
  if (!fs.existsSync(envPath)) {
    return;
  }

  const content = fs.readFileSync(envPath, "utf8");
  for (const rawLine of content.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) {
      continue;
    }
    const separatorIndex = line.indexOf("=");
    if (separatorIndex <= 0) {
      continue;
    }
    const key = line.slice(0, separatorIndex).trim();
    const value = line.slice(separatorIndex + 1).trim().replace(/^['"]|['"]$/g, "");
    if (!(key in process.env)) {
      process.env[key] = value;
    }
  }
}

export function loadE2EEnv(cwd: string): E2EEnv {
  loadEnvFile(path.join(cwd, ".env.test"));

  const baseUrl = (process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:3000").replace(/\/$/, "");
  const apiBaseUrl = (process.env.PLAYWRIGHT_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1").replace(/\/$/, "");
  const adminUsername = process.env.PLAYWRIGHT_ADMIN_USERNAME
    ?? process.env.INITIAL_ADMIN_USERNAME
    ?? "admin";
  const adminPassword = process.env.PLAYWRIGHT_ADMIN_PASSWORD
    ?? process.env.INITIAL_ADMIN_PASSWORD
    ?? "";
  const authDebugMode = (process.env.AUTH_DEBUG_MODE ?? "false").toLowerCase() === "true";
  const storageStatePath = path.join(cwd, "tests/e2e/.auth/storage-state.json");

  return {
    baseUrl,
    apiBaseUrl,
    adminUsername,
    adminPassword,
    authDebugMode,
    storageStatePath,
  };
}
