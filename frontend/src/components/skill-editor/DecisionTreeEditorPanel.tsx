"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Loader2, Save } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { Textarea } from "@/components/ui/textarea";
import type { SaveDecisionTreeVersionPayload, SkillVersion } from "@/lib/api";
import { saveDecisionTreeVersion } from "@/lib/api";

type ToastFn = (type: "success" | "error", text: string) => void;

type DecisionTreeCriterion = {
  id: string;
  label: string;
  data_path?: string;
  availability?: string;
  evidence_source?: string;
  resolution_note?: string;
  keywords: string[];
};

type DecisionTreeAction = {
  id: string;
  label: string;
  text: string;
  rank?: string;
};

type DecisionTreeEvidenceGroup = {
  id: string;
  label?: string;
  criterion_ids?: string[];
  aggregation?: Record<string, unknown>;
};

type DecisionTreeBranch = {
  id: string;
  label?: string;
  outcome?: string;
  risk_level?: string;
  action_ids?: string[];
  condition?: unknown;
};

type DecisionTreeConfig = {
  criteria: DecisionTreeCriterion[];
  actions: DecisionTreeAction[];
  evidence_groups: DecisionTreeEvidenceGroup[];
  branches: DecisionTreeBranch[];
  reassessment?: {
    instruction?: string;
  };
};

type CriterionDraft = DecisionTreeCriterion & {
  keywordsText: string;
};

type ActionDraft = DecisionTreeAction;

type ValidationErrors = Record<string, string>;

type DecisionTreeEditorPanelProps = {
  skillId: string;
  version: SkillVersion | null;
  onSaved?: (versionId: string) => void | Promise<void>;
  showToast?: ToastFn;
};

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null ? (value as Record<string, unknown>) : {};
}

function asString(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function asStringArray(value: unknown): string[] {
  return Array.isArray(value)
    ? value.map((item) => String(item ?? "").trim()).filter(Boolean)
    : [];
}

function normalizeKeywords(text: string): string[] {
  const items: string[] = [];
  for (const raw of text.split(/[\n,，]/)) {
    const item = raw.trim();
    if (item && !items.includes(item)) {
      items.push(item);
    }
  }
  return items;
}

function readDecisionTreeConfig(version: SkillVersion | null): DecisionTreeConfig | null {
  const bundle = asRecord(version?.authoring_bundle);
  if (bundle.archetype !== "decision_tree") {
    return null;
  }
  const config = asRecord(bundle.archetype_config);
  const criteria = Array.isArray(config.criteria)
    ? config.criteria.map((raw) => {
        const item = asRecord(raw);
        return {
          id: asString(item.id),
          label: asString(item.label),
          data_path: asString(item.data_path),
          availability: asString(item.availability),
          evidence_source: asString(item.evidence_source),
          resolution_note: asString(item.resolution_note),
          keywords: asStringArray(item.keywords),
        };
      }).filter((item) => item.id)
    : [];
  const actions = Array.isArray(config.actions)
    ? config.actions.map((raw) => {
        const item = asRecord(raw);
        return {
          id: asString(item.id),
          label: asString(item.label),
          text: asString(item.text),
          rank: asString(item.rank),
        };
      }).filter((item) => item.id)
    : [];
  const evidenceGroups = Array.isArray(config.evidence_groups)
    ? config.evidence_groups.map((raw) => {
        const item = asRecord(raw);
        return {
          id: asString(item.id),
          label: asString(item.label),
          criterion_ids: asStringArray(item.criterion_ids),
          aggregation: asRecord(item.aggregation),
        };
      }).filter((item) => item.id)
    : [];
  const branches = Array.isArray(config.branches)
    ? config.branches.map((raw) => {
        const item = asRecord(raw);
        return {
          id: asString(item.id),
          label: asString(item.label),
          outcome: asString(item.outcome),
          risk_level: asString(item.risk_level),
          action_ids: asStringArray(item.action_ids),
          condition: item.condition,
        };
      }).filter((item) => item.id)
    : [];
  return {
    criteria,
    actions,
    evidence_groups: evidenceGroups,
    branches,
    reassessment: asRecord(config.reassessment) as DecisionTreeConfig["reassessment"],
  };
}

function payloadSnapshot(payload: SaveDecisionTreeVersionPayload): string {
  return JSON.stringify(payload);
}

function conditionSummary(condition: unknown): string {
  if (!condition || typeof condition !== "object") {
    return String(condition ?? "");
  }
  try {
    return JSON.stringify(condition);
  } catch {
    return "[condition]";
  }
}

function validateDrafts(
  criteria: CriterionDraft[],
  actions: ActionDraft[],
  reassessmentInstruction: string,
): ValidationErrors {
  const errors: ValidationErrors = {};
  for (const criterion of criteria) {
    if (!criterion.label.trim()) {
      errors[`criterion:${criterion.id}:label`] = "显示名不能为空";
    }
    const keywords = normalizeKeywords(criterion.keywordsText);
    if (keywords.length === 0) {
      errors[`criterion:${criterion.id}:keywords`] = "至少保留 1 个关键词";
    } else if (keywords.length > 24) {
      errors[`criterion:${criterion.id}:keywords`] = "关键词最多 24 个";
    } else {
      const tooLong = keywords.find((item) => item.length > 40);
      if (tooLong) {
        errors[`criterion:${criterion.id}:keywords`] = `单个关键词不能超过 40 字符: ${tooLong.slice(0, 20)}`;
      }
    }
  }
  for (const action of actions) {
    if (!action.label.trim()) {
      errors[`action:${action.id}:label`] = "动作标题不能为空";
    }
    if (!action.text.trim()) {
      errors[`action:${action.id}:text`] = "动作说明不能为空";
    }
  }
  if (!reassessmentInstruction.trim()) {
    errors["reassessment:instruction"] = "复评说明不能为空";
  }
  return errors;
}

export default function DecisionTreeEditorPanel({
  skillId,
  version,
  onSaved,
  showToast,
}: DecisionTreeEditorPanelProps) {
  const config = useMemo(() => readDecisionTreeConfig(version), [version]);
  const [criteriaDraft, setCriteriaDraft] = useState<CriterionDraft[]>([]);
  const [actionsDraft, setActionsDraft] = useState<ActionDraft[]>([]);
  const [reassessmentInstruction, setReassessmentInstruction] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!config) {
      setCriteriaDraft([]);
      setActionsDraft([]);
      setReassessmentInstruction("");
      return;
    }
    setCriteriaDraft(
      config.criteria.map((item) => ({
        ...item,
        keywordsText: item.keywords.join("，"),
      })),
    );
    setActionsDraft(config.actions.map((item) => ({ ...item })));
    setReassessmentInstruction(config.reassessment?.instruction ?? "");
  }, [config, version?.skill_version_id]);

  const payload = useMemo<SaveDecisionTreeVersionPayload | null>(() => {
    if (!version || !config) {
      return null;
    }
    return {
      base_version_id: version.skill_version_id,
      criteria: criteriaDraft.map((item) => ({
        id: item.id,
        label: item.label,
        keywords: normalizeKeywords(item.keywordsText),
      })),
      actions: actionsDraft.map((item) => ({
        id: item.id,
        label: item.label,
        text: item.text,
      })),
      reassessment: {
        instruction: reassessmentInstruction,
      },
      publish: true,
      release_note: "skill-builder phase3b-lite decision_tree light edit",
    };
  }, [actionsDraft, config, criteriaDraft, reassessmentInstruction, version]);

  const validationErrors = useMemo(
    () => validateDrafts(criteriaDraft, actionsDraft, reassessmentInstruction),
    [actionsDraft, criteriaDraft, reassessmentInstruction],
  );
  const hasValidationErrors = Object.keys(validationErrors).length > 0;

  const baselinePayload = useMemo<SaveDecisionTreeVersionPayload | null>(() => {
    if (!version || !config) {
      return null;
    }
    return {
      base_version_id: version.skill_version_id,
      criteria: config.criteria.map((item) => ({
        id: item.id,
        label: item.label,
        keywords: item.keywords,
      })),
      actions: config.actions.map((item) => ({
        id: item.id,
        label: item.label,
        text: item.text,
      })),
      reassessment: {
        instruction: config.reassessment?.instruction ?? "",
      },
      publish: true,
      release_note: "skill-builder phase3b-lite decision_tree light edit",
    };
  }, [config, version]);

  const isDirty = Boolean(payload && baselinePayload && payloadSnapshot(payload) !== payloadSnapshot(baselinePayload));

  const handleSave = useCallback(async () => {
    if (!payload || !version) {
      return;
    }
    if (hasValidationErrors) {
      showToast?.("error", "请先修正决策树字段错误");
      return;
    }
    setSaving(true);
    try {
      const result = await saveDecisionTreeVersion(skillId, payload);
      showToast?.("success", `决策树已保存为新版本: ${result.version_id.slice(0, 8)}`);
      await onSaved?.(result.version_id);
    } catch (err) {
      showToast?.("error", err instanceof Error ? err.message : "决策树保存失败");
    } finally {
      setSaving(false);
    }
  }, [hasValidationErrors, onSaved, payload, showToast, skillId, version]);

  if (!config || !version) {
    return (
      <Card>
        <CardContent className="py-6 text-sm text-muted-foreground">
          当前版本不是 decision_tree archetype。
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader className="py-3">
        <div className="flex items-start justify-between gap-3">
          <div>
            <CardTitle className="text-sm">PPI/SUP 决策树轻编辑</CardTitle>
            <p className="mt-1 text-xs text-muted-foreground">
              仅允许修改条件显示名、关键词、建议动作与复评说明；分支顺序、阈值、表达式和 data_path 由模板保护。
            </p>
          </div>
          <Button
            size="sm"
            className="h-8 shrink-0"
            disabled={!isDirty || saving || hasValidationErrors}
            title={hasValidationErrors ? "请先修正字段错误" : undefined}
            onClick={handleSave}
          >
            {saving ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <Save className="mr-1 h-3.5 w-3.5" />}
            保存新版本
          </Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-5">
        <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
          Phase 3b-lite 是受限编辑器，不是拖拽画布。保存会创建新的已发布版本，旧版本不会被原地改写。
        </div>
        {hasValidationErrors ? (
          <div className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-destructive">
            有 {Object.keys(validationErrors).length} 处字段未通过校验，请修正后再保存。
          </div>
        ) : null}

        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-medium">条件与关键词</h3>
            <Badge variant="outline">{criteriaDraft.length} 条</Badge>
          </div>
          <div className="space-y-3">
            {criteriaDraft.map((criterion, index) => (
              <div key={criterion.id} className="rounded-md border border-border p-3">
                <div className="mb-2 flex flex-wrap items-center gap-2">
                  <Badge variant="secondary">{criterion.id}</Badge>
                  {criterion.availability ? <Badge variant="outline">{criterion.availability}</Badge> : null}
                  {criterion.data_path ? (
                    <code className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">
                      {criterion.data_path}
                    </code>
                  ) : null}
                </div>
                <div className="grid gap-3 md:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]">
                    <div className="space-y-1.5">
                      <label className="text-xs font-medium text-muted-foreground">显示名</label>
                      <Input
                        value={criterion.label}
                        onChange={(event) =>
                          setCriteriaDraft((items) =>
                            items.map((item, itemIndex) =>
                              itemIndex === index ? { ...item, label: event.target.value } : item,
                            ),
                          )
                        }
                      />
                      {validationErrors[`criterion:${criterion.id}:label`] ? (
                        <p className="text-xs text-destructive">
                          {validationErrors[`criterion:${criterion.id}:label`]}
                        </p>
                      ) : null}
                    </div>
                    <div className="space-y-1.5">
                      <label className="text-xs font-medium text-muted-foreground">关键词（逗号或换行分隔）</label>
                      <Textarea
                        rows={2}
                        value={criterion.keywordsText}
                        onChange={(event) =>
                          setCriteriaDraft((items) =>
                            items.map((item, itemIndex) =>
                              itemIndex === index ? { ...item, keywordsText: event.target.value } : item,
                            ),
                          )
                        }
                      />
                      {validationErrors[`criterion:${criterion.id}:keywords`] ? (
                        <p className="text-xs text-destructive">
                          {validationErrors[`criterion:${criterion.id}:keywords`]}
                        </p>
                      ) : null}
                    </div>
                </div>
                {criterion.resolution_note ? (
                  <p className="mt-2 text-xs text-muted-foreground">{criterion.resolution_note}</p>
                ) : null}
              </div>
            ))}
          </div>
        </section>

        <Separator />

        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-medium">建议动作</h3>
            <Badge variant="outline">{actionsDraft.length} 条</Badge>
          </div>
          <div className="space-y-3">
            {actionsDraft.map((action, index) => (
              <div key={action.id} className="rounded-md border border-border p-3">
                <div className="mb-2 flex flex-wrap items-center gap-2">
                  <Badge variant="secondary">{action.id}</Badge>
                  {action.rank ? <Badge variant="outline">{action.rank}</Badge> : null}
                </div>
                <div className="space-y-3">
                    <div className="space-y-1.5">
                      <label className="text-xs font-medium text-muted-foreground">动作标题</label>
                      <Input
                        value={action.label}
                        onChange={(event) =>
                          setActionsDraft((items) =>
                            items.map((item, itemIndex) =>
                              itemIndex === index ? { ...item, label: event.target.value } : item,
                            ),
                          )
                        }
                      />
                      {validationErrors[`action:${action.id}:label`] ? (
                        <p className="text-xs text-destructive">
                          {validationErrors[`action:${action.id}:label`]}
                        </p>
                      ) : null}
                    </div>
                    <div className="space-y-1.5">
                      <label className="text-xs font-medium text-muted-foreground">动作说明</label>
                      <Textarea
                        rows={3}
                        value={action.text}
                        onChange={(event) =>
                          setActionsDraft((items) =>
                            items.map((item, itemIndex) =>
                              itemIndex === index ? { ...item, text: event.target.value } : item,
                            ),
                          )
                        }
                      />
                      {validationErrors[`action:${action.id}:text`] ? (
                        <p className="text-xs text-destructive">
                          {validationErrors[`action:${action.id}:text`]}
                        </p>
                      ) : null}
                    </div>
                </div>
              </div>
            ))}
          </div>
        </section>

        <Separator />

        <section className="space-y-3">
          <h3 className="text-sm font-medium">复评说明</h3>
          <Textarea
            rows={3}
            value={reassessmentInstruction}
            onChange={(event) => setReassessmentInstruction(event.target.value)}
          />
          {validationErrors["reassessment:instruction"] ? (
            <p className="text-xs text-destructive">{validationErrors["reassessment:instruction"]}</p>
          ) : null}
        </section>

        <Separator />

        <section className="space-y-3">
          <h3 className="text-sm font-medium">只读结构</h3>
          <div className="grid gap-3 lg:grid-cols-2">
            <div className="rounded-md border border-border p-3">
              <div className="mb-2 text-xs font-medium text-muted-foreground">证据组与阈值</div>
              <div className="space-y-2">
                {config.evidence_groups.map((group) => (
                  <div key={group.id} className="text-xs">
                    <div className="font-medium text-foreground">{group.label || group.id}</div>
                    <div className="mt-1 text-muted-foreground">
                      {group.criterion_ids?.join(" / ") || "无条件引用"}
                    </div>
                    <code className="mt-1 block max-h-24 overflow-auto whitespace-pre-wrap break-all rounded bg-muted px-2 py-1 text-[11px] text-muted-foreground">
                      {conditionSummary(group.aggregation)}
                    </code>
                  </div>
                ))}
              </div>
            </div>
            <div className="rounded-md border border-border p-3">
              <div className="mb-2 text-xs font-medium text-muted-foreground">分支顺序</div>
              <div className="space-y-2">
                {config.branches.map((branch, index) => (
                  <div key={branch.id} className="text-xs">
                    <div className="flex items-center gap-2">
                      <Badge variant="outline">#{index + 1}</Badge>
                      <span className="font-medium text-foreground">{branch.label || branch.id}</span>
                      {branch.risk_level ? <Badge variant="secondary">{branch.risk_level}</Badge> : null}
                    </div>
                    <div className="mt-1 text-muted-foreground">{branch.outcome}</div>
                    <code className="mt-1 block max-h-24 overflow-auto whitespace-pre-wrap break-all rounded bg-muted px-2 py-1 text-[11px] text-muted-foreground">
                      {conditionSummary(branch.condition)}
                    </code>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </section>
      </CardContent>
    </Card>
  );
}
