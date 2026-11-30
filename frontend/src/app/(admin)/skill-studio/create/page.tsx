import { Suspense } from "react";
import { AuthoringCreatePage } from "@/components/skill-studio/authoring-v3/AuthoringCreatePage";

// 新建技能 is the only creation entry; saved drafts, old drafts and old bookmarks all resolve here.
export default function CreateAbilityPage() {
  return <Suspense><AuthoringCreatePage /></Suspense>;
}
