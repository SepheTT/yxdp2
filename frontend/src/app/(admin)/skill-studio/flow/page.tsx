import { redirect } from "next/navigation";

// The old flow canvas retired; new batch, per-part and chained work starts in 新建技能.
export default function NewWorkflowPage(): never {
  redirect("/skill-studio/create?retired=flow");
}
