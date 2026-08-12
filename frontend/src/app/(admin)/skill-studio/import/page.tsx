"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { ArrowLeft, ArrowRight, Check, Loader2, RotateCcw } from "lucide-react";
import { toast } from "sonner";

import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { ImportDetectionReport } from "@/components/skill-studio/import/ImportDetectionReport";
import { ImportSourcePicker, type ImportSourceMode } from "@/components/skill-studio/import/ImportSourcePicker";
import { Button } from "@/components/ui/button";
import {
  importLocalSkillPackage,
  importRemoteSkillPackage,
  materializeSkillPackage,
  type PackageMaterializeResult,
  type SkillPackage,
} from "@/lib/api";

type ImportStep = "select" | "detected" | "materializing" | "complete";

type StagedImport = {
  packageData: SkillPackage;
  abilityKind: "skill" | "workflow";
  alreadyStaged: boolean;
};

function editorHref(result: PackageMaterializeResult, abilityKind: "skill" | "workflow"): string {
  if (abilityKind === "workflow" || result.pack_format === "general_workflow_v2") {
    return `/skill-studio/flow/${result.skill_id}?format=general_workflow_v2&version_id=${result.version_id}`;
  }
  return `/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=${result.skill_id}&version_id=${result.version_id}`;
}

export default function SkillStudioImportPage(): JSX.Element {
  const [mode, setMode] = useState<ImportSourceMode>("local");
  const [files, setFiles] = useState<File[]>([]);
  const [remoteUrl, setRemoteUrl] = useState("");
  const [step, setStep] = useState<ImportStep>("select");
  const [detecting, setDetecting] = useState(false);
  const [staged, setStaged] = useState<StagedImport | null>(null);
  const [materialized, setMaterialized] = useState<PackageMaterializeResult | null>(null);

  const canDetect = mode === "local" ? files.length > 0 : remoteUrl.trim().length > 0;
  const incompatible = staged?.packageData.compatibility_status === "incompatible";
  const busy = detecting || step === "materializing";
  const finalEditorHref = useMemo(
    () => materialized && staged ? editorHref(materialized, staged.abilityKind) : "",
    [materialized, staged],
  );

  function reset(): void {
    setStep("select");
    setStaged(null);
    setMaterialized(null);
  }

  async function detect(): Promise<void> {
    if (!canDetect) return;
    setDetecting(true);
    setMaterialized(null);
    try {
      if (mode === "local") {
        const result = await importLocalSkillPackage(files, {
          relative_paths: files.map((file) => file.webkitRelativePath || file.name),
        });
        const abilityKind = result.pack_format === "general_workflow_v2" ? "workflow" : "skill";
        setStaged({ packageData: result.package, abilityKind, alreadyStaged: false });
      } else {
        const result = await importRemoteSkillPackage(remoteUrl.trim());
        setStaged({
          packageData: result.package,
          abilityKind: result.ability_kind,
          alreadyStaged: result.already_staged,
        });
      }
      setStep("detected");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "能力包检测失败");
    } finally {
      setDetecting(false);
    }
  }

  async function materialize(): Promise<void> {
    if (!staged || incompatible) return;
    setStep("materializing");
    try {
      const result = await materializeSkillPackage(staged.packageData.package_id);
      setMaterialized(result);
      setStep("complete");
      toast.success(result.already_materialized ? "已找到对应的个人草稿" : "个人草稿已创建");
    } catch (error) {
      setStep("detected");
      toast.error(error instanceof Error ? error.message : "创建个人草稿失败");
    }
  }

  return (
    <>
      <Header breadcrumbs={[{ label: "能力", href: "/my-skills" }, { label: "创作中心", href: "/skill-studio" }, { label: "导入" }]} />
      <Main className="max-w-[1040px]">
        <div className="mb-7 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-foreground">导入能力</h1>
            <p className="mt-2 text-sm leading-6 text-muted-foreground">
              先检测来源和兼容性，确认后再创建仅你可见的个人草稿。
            </p>
          </div>
          <Button variant="ghost" asChild>
            <Link href="/skill-studio"><ArrowLeft className="size-4" />返回创作中心</Link>
          </Button>
        </div>

        <div className="rounded-md border border-border bg-card">
          <div className="border-b border-faint px-5 py-4">
            <div className="flex flex-wrap items-center gap-3 text-sm">
              {["选择来源", "检测确认", "创建草稿"].map((label, index) => {
                const activeIndex = step === "select" ? 0 : step === "detected" ? 1 : 2;
                const done = index < activeIndex || step === "complete";
                return (
                  <div key={label} className="flex items-center gap-2">
                    {index > 0 ? <span className="h-px w-6 bg-border" /> : null}
                    <span className={`inline-flex size-6 items-center justify-center rounded-full border text-xs ${done ? "border-primary bg-primary text-primary-foreground" : index === activeIndex ? "border-primary text-primary" : "border-border text-muted-foreground"}`}>
                      {done ? <Check className="size-3.5" /> : index + 1}
                    </span>
                    <span className={index === activeIndex ? "font-medium text-foreground" : "text-muted-foreground"}>{label}</span>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="p-5 sm:p-6">
            {step === "select" ? (
              <ImportSourcePicker
                mode={mode}
                onModeChange={(nextMode) => {
                  setMode(nextMode);
                  setFiles([]);
                  setRemoteUrl("");
                }}
                files={files}
                onFilesChange={setFiles}
                remoteUrl={remoteUrl}
                onRemoteUrlChange={setRemoteUrl}
                disabled={busy}
              />
            ) : null}

            {(step === "detected" || step === "materializing") && staged ? (
              <>
                <ImportDetectionReport packageData={staged.packageData} abilityKind={staged.abilityKind} />
                {staged.alreadyStaged ? (
                  <p className="mt-4 text-sm text-muted-foreground">这个来源已检测过，本次复用已有暂存包，不会重复创建。</p>
                ) : null}
              </>
            ) : null}

            {step === "complete" && staged && materialized ? (
              <div className="py-7 text-center">
                <span className="mx-auto flex size-12 items-center justify-center rounded-full bg-success-bg text-success-fg">
                  <Check className="size-6" />
                </span>
                <h2 className="mt-4 text-xl font-semibold text-foreground">个人草稿已准备好</h2>
                <p className="mx-auto mt-2 max-w-xl text-sm leading-6 text-muted-foreground">
                  {staged.abilityKind === "workflow" ? "Workflow" : "Skill"} 已进入你的能力库，仍未发布，不会被其他成员看到或运行。
                </p>
                <div className="mt-6 flex flex-wrap justify-center gap-2">
                  <Button asChild><Link href={finalEditorHref}>继续编辑<ArrowRight className="size-4" /></Link></Button>
                  <Button variant="ghost" asChild><Link href="/my-skills">回到我的能力</Link></Button>
                </div>
              </div>
            ) : null}
          </div>

          {step !== "complete" ? (
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-faint px-5 py-4 sm:px-6">
              <Button variant="ghost" disabled={busy} onClick={reset}>
                <RotateCcw className="size-4" />重新选择
              </Button>
              {step === "select" ? (
                <Button disabled={!canDetect || detecting} onClick={() => void detect()}>
                  {detecting ? <Loader2 className="size-4 animate-spin" /> : null}
                  检测能力包<ArrowRight className="size-4" />
                </Button>
              ) : (
                <Button disabled={busy || incompatible} onClick={() => void materialize()}>
                  {step === "materializing" ? <Loader2 className="size-4 animate-spin" /> : null}
                  {incompatible ? "存在不兼容项" : "确认并创建个人草稿"}
                </Button>
              )}
            </div>
          ) : null}
        </div>
      </Main>
    </>
  );
}
