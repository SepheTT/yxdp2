import type { BrandImageMode, PlatformBranding } from "./api";

export type BrandImageSlot = "institution" | "product";

export type BrandImageModeState = {
  institutionLogoMode: BrandImageMode;
  productLogoMode: BrandImageMode;
};

export function reconcileBrandImageModesAfterUpload(
  slot: BrandImageSlot,
  current: BrandImageModeState,
  uploaded: PlatformBranding,
): BrandImageModeState {
  return {
    institutionLogoMode:
      slot === "institution" ? uploaded.institution_logo_mode : current.institutionLogoMode,
    productLogoMode:
      slot === "product" ? uploaded.product_logo_mode : current.productLogoMode,
  };
}
