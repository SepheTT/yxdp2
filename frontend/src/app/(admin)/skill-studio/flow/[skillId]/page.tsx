"use client";

import { useParams, useSearchParams } from "next/navigation";
import WorkflowEditorPage from "@/components/skill-editor/workflow-mode/WorkflowEditorPage";
import { normalizeStudioReturnHref } from "@/lib/skill-studio-navigation";

export default function WorkflowEditPage() {
  const { skillId } = useParams<{ skillId: string }>();
  const searchParams = useSearchParams();
  const returnTo = normalizeStudioReturnHref(searchParams.get("returnTo"));
  const entrySource = searchParams.get("from");
  return <WorkflowEditorPage skillId={skillId} returnTo={returnTo} entrySource={entrySource} />;
}
