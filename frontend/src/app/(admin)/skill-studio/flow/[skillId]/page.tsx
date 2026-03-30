"use client";

import { useParams } from "next/navigation";
import WorkflowEditorPage from "@/components/skill-editor/workflow-mode/WorkflowEditorPage";

export default function WorkflowEditPage() {
  const { skillId } = useParams<{ skillId: string }>();
  return <WorkflowEditorPage skillId={skillId} />;
}
