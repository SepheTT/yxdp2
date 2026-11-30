"use client";

import { Suspense } from "react";
import { useParams, useSearchParams } from "next/navigation";
import { PatientWorkspaceView } from "@/components/pharmacist-workstation/PatientWorkspaceView";

export default function PatientWorkspacePage() {
  // useSearchParams 在静态预渲染时需要 Suspense 边界。
  return (
    <Suspense fallback={null}>
      <PatientWorkspaceRoute />
    </Suspense>
  );
}

function PatientWorkspaceRoute() {
  const { encounterId } = useParams<{ encounterId: string }>();
  const search = useSearchParams().toString();
  return <PatientWorkspaceView encounterId={decodeURIComponent(encounterId ?? "")} search={search} />;
}
