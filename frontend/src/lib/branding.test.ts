import assert from "node:assert/strict";

import {
  API_BASE,
  DEFAULT_PLATFORM_BRANDING,
  normalizePlatformBranding,
  resolveApiAssetUrl,
} from "./api";

const apiOrigin = new URL(API_BASE).origin;

assert.equal(resolveApiAssetUrl(null), null);
assert.equal(resolveApiAssetUrl("https://assets.example/logo.png"), "https://assets.example/logo.png");
assert.equal(
  resolveApiAssetUrl("/api/v1/branding/login-logo"),
  `${apiOrigin}/api/v1/branding/login-logo`,
);

const legacy = normalizePlatformBranding({
  app_name: "旧部署产品",
  login_logo_url: "/api/v1/branding/login-logo",
});
assert.equal(legacy.app_name, "旧部署产品");
assert.equal(legacy.institution_logo_mode, "custom");
assert.equal(legacy.institution_logo_url, `${apiOrigin}/api/v1/branding/login-logo`);
assert.equal(legacy.login_logo_url, legacy.institution_logo_url);
assert.equal(legacy.product_logo_mode, "default");

const explicitHidden = normalizePlatformBranding({
  app_name: "白标产品",
  institution_logo_mode: "hidden",
  institution_logo_url: "/api/v1/branding/login-logo",
});
assert.equal(explicitHidden.institution_logo_mode, "hidden");
assert.equal(explicitHidden.institution_logo_url, `${apiOrigin}/api/v1/branding/login-logo`);

const invalidModes = normalizePlatformBranding({
  app_name: "",
  institution_logo_mode: "invalid" as never,
  product_logo_mode: "invalid" as never,
});
assert.equal(invalidModes.app_name, DEFAULT_PLATFORM_BRANDING.app_name);
assert.equal(invalidModes.institution_logo_mode, "hidden");
assert.equal(invalidModes.product_logo_mode, "default");

console.log("branding normalization tests passed");
