"use client";

import { Suspense } from "react";
import { PharmacistWorkstation } from "@/components/pharmacist-workstation/PharmacistWorkstation";

export default function PharmacistWorkstationPage() {
  // useSearchParams 在静态预渲染时需要 Suspense 边界。
  return (
    <Suspense fallback={null}>
      <PharmacistWorkstation />
    </Suspense>
  );
}
