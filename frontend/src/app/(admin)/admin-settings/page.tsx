"use client";

import { useEffect, useState, useCallback } from "react";
import {
  type LlmModelInfo,
  type KbUploadApprovalMode,
  getLlmModelInfo,
  updateLlmModel,
  getKbUploadApprovalMode,
  setKbUploadApprovalMode,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { BrainCircuit, Check, ShieldCheck } from "lucide-react";
import { toast } from "sonner";

export default function AdminSettingsPage() {
  const [modelInfo, setModelInfo] = useState<LlmModelInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  // KB upload approval mode
  const [kbApprovalMode, setKbApprovalMode] = useState<KbUploadApprovalMode>("disabled");
  const [savingKbMode, setSavingKbMode] = useState(false);

  const loadModelInfo = useCallback(async () => {
    try {
      const info = await getLlmModelInfo();
      setModelInfo(info);
    } catch {
      toast.error("加载模型配置失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadModelInfo();
    void getKbUploadApprovalMode().then((r) => setKbApprovalMode(r.mode)).catch(() => {});
  }, [loadModelInfo]);

  const handleSelectModel = useCallback(
    async (modelName: string) => {
      if (!modelInfo || modelName === modelInfo.current_model) return;
      setSaving(true);
      try {
        const result = await updateLlmModel(modelName);
        setModelInfo((prev) =>
          prev ? { ...prev, current_model: result.current_model } : prev
        );
        toast.success(`默认模型已切换为 ${result.current_model}`);
      } catch {
        toast.error("切换模型失败");
      } finally {
        setSaving(false);
      }
    },
    [modelInfo]
  );

  return (
    <>
      <Header fixed>
        <div className="flex items-center gap-3">
          <h1 className="text-lg font-semibold">系统设置</h1>
        </div>
      </Header>

      <Main>
        <PageSectionCard
          title="默认 LLM 模型"
          description="选择全局默认的大语言模型。所有新会话和技能执行将使用此模型，除非单独指定。"
        >
          {loading ? (
            <div className="space-y-3">
              <Skeleton className="h-16 w-full" />
              <Skeleton className="h-16 w-full" />
            </div>
          ) : !modelInfo ? (
            <p className="text-sm text-muted-foreground">无法加载模型配置</p>
          ) : modelInfo.available_models.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              未配置可用模型。请在环境变量 CHAT_AVAILABLE_MODELS 中设置。
            </p>
          ) : (
            <div className="space-y-3">
              {modelInfo.available_models.map((model) => {
                const isActive = model === modelInfo.current_model;
                return (
                  <button
                    key={model}
                    type="button"
                    disabled={saving}
                    onClick={() => handleSelectModel(model)}
                    className={`flex w-full items-center justify-between rounded-xl border px-5 py-4 text-left transition-all ${
                      isActive
                        ? "border-primary/50 bg-primary/5 shadow-sm"
                        : "border-border-faint bg-card hover:border-primary/30 hover:bg-secondary"
                    }`}
                  >
                    <div className="flex items-center gap-3">
                      <BrainCircuit
                        className={`size-5 ${isActive ? "text-primary" : "text-muted-foreground"}`}
                      />
                      <div>
                        <div className="text-sm font-medium">{model}</div>
                        {model === modelInfo.env_default && (
                          <span className="text-xs text-muted-foreground">
                            环境变量默认
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      {isActive && (
                        <>
                          <Badge variant="success">当前使用</Badge>
                          <Check className="size-4 text-primary" />
                        </>
                      )}
                    </div>
                  </button>
                );
              })}

              <p className="text-xs text-muted-foreground pt-2">
                切换后立即生效。已有会话如果单独指定了模型，不受此设置影响。
              </p>
            </div>
          )}
        </PageSectionCard>

        {/* KB Upload Approval Mode */}
        <PageSectionCard
          title="KB 上传审批模式"
          description="控制非管理员用户上传知识库文档时是否需要审批。此为全局设置，不按部门区分。"
        >
          <div className="space-y-3">
            {(
              [
                { value: "disabled" as const, label: "关闭审批", desc: "非管理员可直传 personal 和本部门 department 级 KB" },
                { value: "personal_direct" as const, label: "仅允许个人", desc: "非管理员仅可直传 personal 级 KB，不允许提交 department/system" },
                { value: "admin_review" as const, label: "管理员审批", desc: "非管理员上传需管理员审批后才能入库" },
                { value: "department_head_review" as const, label: "部门主管审批", desc: "非管理员上传需同部门主管审批后入库（管理员可兜底审批）" },
              ] as const
            ).map((opt) => {
              const isActive = opt.value === kbApprovalMode;
              return (
                <button
                  key={opt.value}
                  type="button"
                  disabled={savingKbMode}
                  onClick={async () => {
                    if (isActive) return;
                    setSavingKbMode(true);
                    try {
                      const result = await setKbUploadApprovalMode(opt.value);
                      setKbApprovalMode(result.mode);
                      toast.success(`审批模式已切换为「${opt.label}」`);
                    } catch {
                      toast.error("切换失败");
                    } finally {
                      setSavingKbMode(false);
                    }
                  }}
                  className={`flex w-full items-center justify-between rounded-xl border px-5 py-4 text-left transition-all ${
                    isActive
                      ? "border-primary/50 bg-primary/5 shadow-sm"
                      : "border-border-faint bg-card hover:border-primary/30 hover:bg-secondary"
                  }`}
                >
                  <div className="flex items-center gap-3">
                    <ShieldCheck
                      className={`size-5 ${isActive ? "text-primary" : "text-muted-foreground"}`}
                    />
                    <div>
                      <div className="text-sm font-medium">{opt.label}</div>
                      <span className="text-xs text-muted-foreground">{opt.desc}</span>
                    </div>
                  </div>
                  {isActive && (
                    <div className="flex items-center gap-2">
                      <Badge variant="success">当前模式</Badge>
                      <Check className="size-4 text-primary" />
                    </div>
                  )}
                </button>
              );
            })}
            <p className="text-xs text-muted-foreground pt-2">
              切换后仅影响新提交的上传申请。已有待审批申请按提交时的模式继续处理。
            </p>
          </div>
        </PageSectionCard>
      </Main>
    </>
  );
}
