"use client";

import { useSearchParams } from "next/navigation";
import WorkflowEditorPage from "@/components/skill-editor/workflow-mode/WorkflowEditorPage";
import { normalizeStudioReturnHref } from "@/lib/skill-studio-navigation";

export default function WorkflowCreatePage() {
  const searchParams = useSearchParams();
  const scope = searchParams.get("scope") === "system" ? "system" : "user";
  const entrySource = searchParams.get("from");
  const returnTo = normalizeStudioReturnHref(searchParams.get("returnTo"));

  return <WorkflowEditorPage initialCreateScope={scope} entrySource={entrySource} returnTo={returnTo} />;
}
