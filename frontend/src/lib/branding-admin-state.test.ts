import assert from "node:assert/strict";

import { DEFAULT_PLATFORM_BRANDING } from "./api";
import { reconcileBrandImageModesAfterUpload } from "./branding-admin-state";

const serverAfterProductUpload = {
  ...DEFAULT_PLATFORM_BRANDING,
  institution_logo_mode: "custom" as const,
  product_logo_mode: "custom" as const,
};
const productResult = reconcileBrandImageModesAfterUpload(
  "product",
  { institutionLogoMode: "hidden", productLogoMode: "default" },
  serverAfterProductUpload,
);
assert.deepEqual(productResult, {
  institutionLogoMode: "hidden",
  productLogoMode: "custom",
});

const serverAfterInstitutionUpload = {
  ...DEFAULT_PLATFORM_BRANDING,
  institution_logo_mode: "custom" as const,
  product_logo_mode: "default" as const,
};
const institutionResult = reconcileBrandImageModesAfterUpload(
  "institution",
  { institutionLogoMode: "hidden", productLogoMode: "hidden" },
  serverAfterInstitutionUpload,
);
assert.deepEqual(institutionResult, {
  institutionLogoMode: "custom",
  productLogoMode: "hidden",
});

console.log("branding admin upload state tests passed");
