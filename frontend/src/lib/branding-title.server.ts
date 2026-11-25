import { DEFAULT_PLATFORM_APP_NAME } from "./branding-defaults";

const BRANDING_DEADLINE_MS = 250;

export async function readPlatformTitle(): Promise<string> {
  const base = process.env.API_INTERNAL_URL?.replace(/\/+$/, "");
  if (!base) return DEFAULT_PLATFORM_APP_NAME;
  try {
    const response = await fetch(`${base}/branding`, {
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(BRANDING_DEADLINE_MS),
    });
    if (response.ok) {
      const result: { success?: boolean; data?: { app_name?: unknown } } | null = await response.json();
      const name = result?.success === true && result.data?.app_name;
      if (typeof name === "string" && name.trim()) return name.trim();
    }
  } catch {
    // The metadata deadline or a backend failure should never prevent rendering.
  }
  return DEFAULT_PLATFORM_APP_NAME;
}
