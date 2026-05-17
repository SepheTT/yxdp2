import { notFound } from "next/navigation";

import { getFeatureFlagsServerSide } from "@/lib/api";
import { CapabilityMatrixClient } from "./CapabilityMatrixClient";

export default async function SkillPlatformCapabilitiesPage() {
  const flags = await getFeatureFlagsServerSide();

  if (!flags.product_registry_v1) {
    notFound();
  }

  return <CapabilityMatrixClient />;
}
