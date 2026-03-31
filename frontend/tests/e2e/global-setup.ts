import fs from "node:fs";
import path from "node:path";
import { request, type FullConfig } from "@playwright/test";
import { loadE2EEnv } from "./test-env";

type LoginResponse = {
  data?: {
    token?: string;
    user_id?: string;
  };
};

export default async function globalSetup(config: FullConfig) {
  const cwd = process.cwd();
  const env = loadE2EEnv(cwd);
  const storageDir = path.dirname(env.storageStatePath);
  fs.mkdirSync(storageDir, { recursive: true });
  const origin = new URL(env.baseUrl).origin;

  const writeDebugStorageState = () => {
    fs.writeFileSync(env.storageStatePath, JSON.stringify({
      cookies: [],
      origins: [
        {
          origin,
          localStorage: [
            { name: "user_id", value: env.adminUsername },
          ],
        },
      ],
    }, null, 2));
  };

  if (env.adminPassword) {
    const apiContext = await request.newContext({
      extraHTTPHeaders: {
        "Content-Type": "application/json",
      },
    });

    const response = await apiContext.post(`${env.apiBaseUrl}/auth/login`, {
      data: {
        username: env.adminUsername,
        password: env.adminPassword,
      },
    });

    if (!response.ok()) {
      throw new Error(`Playwright global setup 登录失败: ${response.status()} ${response.statusText()}`);
    }

    const json = await response.json() as LoginResponse;
    const token = json.data?.token;
    const userId = json.data?.user_id ?? env.adminUsername;
    if (!token) {
      throw new Error("Playwright global setup 未从 /auth/login 拿到 token");
    }

    fs.writeFileSync(env.storageStatePath, JSON.stringify({
      cookies: [],
      origins: [
        {
          origin,
          localStorage: [
            { name: "auth_token", value: token },
            { name: "user_id", value: userId },
          ],
        },
      ],
    }, null, 2));
    await apiContext.dispose();
    return;
  }

  if (env.authDebugMode) {
    writeDebugStorageState();
    return;
  }

  const probeContext = await request.newContext({
    extraHTTPHeaders: {
      "X-User-Id": env.adminUsername,
    },
  });
  const probe = await probeContext.get(`${env.apiBaseUrl}/auth/me`);
  await probeContext.dispose();
  if (probe.ok()) {
    writeDebugStorageState();
    return;
  }

  throw new Error(
    "Playwright e2e 需要 INITIAL_ADMIN_PASSWORD/PLAYWRIGHT_ADMIN_PASSWORD，或启用 AUTH_DEBUG_MODE=true。",
  );
}
