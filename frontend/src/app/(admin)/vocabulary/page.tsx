"use client";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { VocabularyWorkspace } from "./VocabularyWorkspace";
export default function VocabularyPage() {
  const { user } = useAuth();
  if (!user) return null;
  const allowed =
    user.access_profile !== "chat_first" &&
    (user.role === "admin" ||
      (user.role === "member" && user.is_clinical_reviewer));
  return (
    <>
      <Header fixed breadcrumbs={[{ label: "用药写法词库" }]} />
      <Main>
        <h1 className="mb-4 text-page-title">用药写法词库</h1>
        {allowed ? (
          <VocabularyWorkspace isAdmin={user.role === "admin"} />
        ) : (
          <p>只有管理员和获授权的审核药师可以维护词库。</p>
        )}
      </Main>
    </>
  );
}
