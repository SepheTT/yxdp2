import { redirect } from "next/navigation";

export default function NewWorkflowPage(): never {
  redirect("/skill-studio/create?mode=workflow");
}
