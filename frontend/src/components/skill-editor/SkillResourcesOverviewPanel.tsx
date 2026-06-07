"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { ComponentProps, ComponentType } from "react";
import {
  BookOpenText,
  Database,
  Eye,
  FileText,
  FolderArchive,
  Loader2,
  RefreshCw,
  ScrollText,
  ShieldCheck,
  TriangleAlert,
} from "lucide-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { getLibraryFile, getSkillResources, readSkillPackageFile } from "@/lib/api";
import type {
  LibraryFile,
  SkillPackageFile,
  SkillResourceAction,
  SkillResourceGroup,
  SkillResourceItem,
  SkillResourcesResponse,
} from "@/lib/api";
import { LibraryFilePreviewDialog } from "@/components/library/LibraryFilePreviewDialog";

type SkillResourcesOverviewPanelProps = {
  skillId: string;
  className?: string;
  compact?: boolean;
  title?: string;
  description?: string;
};

type GroupMeta = {
  label: string;
  description: string;
  icon: ComponentType<{ className?: string }>;
};

type BadgeVariant = ComponentProps<typeof Badge>["variant"];

const GROUP_META: Record<string, GroupMeta> = {
  kb_document: {
    label: "KB 文档",
    description: "已绑定或可读取的知识库文档。",
    icon: BookOpenText,
  },
  package_file: {
    label: "Package 文件",
    description: "随 portable package 提供的只读资源文件。",
    icon: FolderArchive,
  },
  rule_asset: {
    label: "规则资产",
    description: "当前版本引用的结构化规则资产。",
    icon: ScrollText,
  },
};

const ACTION_LABELS: Record<string, string> = {
  read: "读取",
  bind: "绑定",
  preview: "预览",
  edit: "编辑",
};

const STATE_LABELS: Record<string, string> = {
  ready: "可用",
  empty: "暂无",
  disabled: "禁用",
  blocked: "阻塞",
};

const REASON_LABELS: Record<string, string> = {
  feature_disabled: "功能未开启",
  permission_denied: "权限不足",
  index_not_ready: "索引未就绪",
  package_missing: "未绑定 package",
  package_empty: "package 无文件",
  package_not_visible: "package 不可见",
  bundle_missing: "bundle 路径不存在",
  bundle_empty: "bundle 尚未创建",
  read_only_resource: "只读资源",
  rule_asset_missing: "规则资产缺失",
  rule_not_published: "规则未发布",
  source_file_missing: "原始文件未关联",
};

const PACKAGE_FILE_DESCRIPTIONS: Record<string, string> = {
  "SKILL.md": "技能运行说明，告诉执行器如何按 PPI 表格点评流程工作。",
  "checksums.json": "文件校验清单，用来确认包内文件没有缺失或被改动。",
  "compiled/authoring_bundle.json": "编辑端汇总包，给 Skill Studio 还原作者侧配置和资源关系。",
  "compiled/compiled_dsl.json": "已编译的规则 DSL，是运行时可以直接读取的规则结构。",
  "compiled/launch_contract.json": "启动契约，说明运行这个技能需要什么输入、资源和能力。",
  "compiled/runtime_bundle.json": "运行时总包，实际执行点评时读取的核心配置集合。",
  "dependencies/capabilities.json": "能力依赖清单，说明技能需要哪些平台能力。",
  "dependencies/kb_dependencies.json": "知识库依赖清单，说明需要哪些指南或证据文档支持。",
  "dependencies/package_dependency_report.json": "打包依赖报告，用来排查资源是否齐全、是否可发布。",
  "dependencies/runtime_dependencies.json": "运行时依赖清单，说明执行时需要加载哪些资源。",
  "examples/ppi_table_batch_sample_001.input.json": "示例输入，展示表格批量 PPI 点评要传什么数据。",
  "expected_outputs/ppi_table_batch_sample_001.expected.json": "示例预期输出，用来对照运行结果是否符合预期。",
  "signoff/clinical_signoff.json": "临床确认记录，说明这版规则经过了哪些签署或确认。",
  "skill.pkg.json": "技能包清单，记录包的基本信息、版本和入口文件。",
  "source/authoring_meta.json": "作者侧元数据，记录创建、编辑和来源信息。",
  "source/clinical_dictionaries/administration_constraints.json": "给药限制字典，记录口服、静脉等给药方式的约束。",
  "source/clinical_dictionaries/conditional_indications.json": "条件性适应证字典，描述需要结合病情才能判断的用药理由。",
  "source/clinical_dictionaries/ddi_catalog.json": "药物相互作用字典，列出 PPI 需要重点复核的联用药。",
  "source/clinical_dictionaries/dose_regimens.json": "给药方案字典，整理不同 PPI 的常见剂量、频次和疗程。",
  "source/clinical_dictionaries/dose_table.json": "剂量表，给剂量范围判断提供结构化依据。",
  "source/clinical_dictionaries/drug_classes.json": "药物分类字典，用来识别 PPI、P-CAB 等药物类别。",
  "source/clinical_dictionaries/drug_master.json": "药品主数据，维护药品名称、别名和标准化信息。",
  "source/clinical_dictionaries/gastroprotection_risk_model.json": "胃保护风险模型，帮助判断是否需要预防性抑酸治疗。",
  "source/clinical_dictionaries/hp_eradication_regimens.json": "Hp 根除方案字典，定义抑酸药、铋剂和抗菌药组合要求。",
  "source/clinical_dictionaries/indication_concepts.json": "适应证概念字典，用来识别 GERD、溃疡、出血等用药理由。",
  "source/clinical_dictionaries/negative_boundaries.json": "负向边界字典，说明哪些情况不能误判成合理适应证。",
  "source/clinical_dictionaries/special_population_flags.json": "特殊人群标记，用来识别老人、肝肾功能异常、妊娠哺乳等风险。",
  "source/clinical_dictionaries/special_population_guidance.json": "特殊人群用药建议，辅助判断选药、剂量和监测是否合适。",
  "source/clinical_dictionaries/sup_risk_factors.json": "应激性溃疡预防风险因素，用来判断 SUP 预防是否有依据。",
  "source/facts_contract.json": "事实字段契约，定义运行前要抽取或接收哪些病例事实。",
  "source/input_contract.json": "输入契约，定义外部调用或表格导入需要提供哪些字段。",
  "source/known_limits.md": "已知限制，说明这版技能在哪些场景下不能过度解读。",
  "source/parser_preset.json": "解析预设，配置输入表格或病例字段的解析方式。",
  "source/reasoning_schema.json": "推理结构，规定规则判断时按哪些单元和步骤执行。",
  "source/report_template.json": "报告模板，定义点评结果输出的字段和展示结构。",
  "source/rule_pack.json": "源规则包，汇总 PPI 点评规则、触发条件和建议动作。",
  "source/skill_config.json": "技能配置，定义名称、运行模式、所需资源和产品能力。",
};

const PPI_SINGLE_AGENTIC_PACKAGE_FILE_DESCRIPTIONS: Record<string, string> = {
  "SKILL.md": "Agentic 技能操作手册，规定如何接收处方 JSON、调用查询工具、生成结果并完成校验。",
  "references/database_schema.md": "SQLite 知识库结构说明，解释适应证、剂量、相互作用和证据表如何组织。",
  "references/evidence_policy.md": "证据使用规则，约束哪些结论必须引用说明书、指南或文献原文。",
  "references/output_contract.md": "输出 JSON 契约，定义最终 result.json 的字段、状态和证据结构。",
  "references/ppi_distilled_kb.sqlite": "已蒸馏的 PPI 知识库，保存适应证、剂量、相互作用、给药约束和证据原文。",
  "references/review_dimensions.md": "点评维度和边界说明，定义适应证、用法用量、相互作用和特殊人群如何判断。",
  "scripts/build_ppi_distilled_kb.py": "知识库构建脚本，用源数据重建 ppi_distilled_kb.sqlite，供维护和更新知识库使用。",
  "scripts/ppi_review_tools.py": "运行时查询工具，agent 通过它查询适应证、剂量方案、DDI、给药约束和完整证据。",
  "scripts/validate_result.py": "结果校验脚本，检查 result.json 是否符合输出契约和证据要求。",
  "skill.pkg.json": "Agentic PPI 技能包清单，记录入口文件、版本和打包元信息。",
};

const RULE_ASSET_DESCRIPTIONS: Record<string, string> = {
  "PPI-DDI-001": "检查氯吡格雷是否与奥美拉唑或艾司奥美拉唑同用，提示可能影响抗血小板疗效。",
  "PPI-DDI-002": "检查 PPI 是否与华法林、地高辛、甲氨蝶呤等重点药物同用，提醒复核相互作用管理。",
  "PPI-DOSE-001": "检查 PPI 的剂量、途径、频次、疗程和给药限制是否完整且合理。",
  "PPI-DUP-001": "检查是否重复使用多个 PPI，或 PPI 与 P-CAB 联合导致重复抑酸。",
  "PPI-HP-001": "Hp 根除场景下检查方案是否包含抑酸药、铋剂和两种合适抗菌药。",
  "PPI-IND-001": "检查使用 PPI 时病历里是否有明确适应证或用药理由。",
  "PPI-SEL-001": "针对老人、肝肾功能异常等特殊人群，提醒复核 PPI 选药、剂量和监测要求。",
};

function stateLabel(state: string | undefined | null): string {
  const normalized = String(state || "").trim();
  return STATE_LABELS[normalized] || normalized || "未知";
}

function reasonLabel(reasonCode: string | undefined | null): string | null {
  const normalized = String(reasonCode || "").trim();
  if (!normalized) return null;
  return REASON_LABELS[normalized] || normalized;
}

function stateVariant(state: string | undefined | null): BadgeVariant {
  if (state === "ready") return "success";
  if (state === "blocked") return "danger";
  if (state === "disabled") return "warning";
  return "secondary";
}

function valueText(value: unknown, fallback = "-"): string {
  const text = String(value ?? "").trim();
  return text || fallback;
}

function formatBytes(value: unknown): string {
  const bytes = typeof value === "number" ? value : Number(value || 0);
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function itemTitle(kind: string, item: SkillResourceItem): string {
  if (kind === "kb_document") {
    return valueText(item.title || item.resource_id, "未命名文档");
  }
  if (kind === "package_file") {
    return valueText(item.path || item.filename || item.resource_id, "未命名文件");
  }
  if (kind === "rule_asset") {
    return valueText(item.rule_name || item.rule_code || item.rule_id || item.resource_id, "未命名规则");
  }
  return valueText(item.resource_id, "资源");
}

function itemMeta(kind: string, item: SkillResourceItem): string[] {
  if (kind === "kb_document") {
    return [
      valueText(item.doc_type, ""),
      valueText(item.version_label, ""),
      item.index_status ? `索引 ${valueText(item.index_status)}` : "",
      item.binding_role ? `角色 ${valueText(item.binding_role)}` : "",
      item.enabled === false ? "已停用" : "",
    ].filter(Boolean);
  }
  if (kind === "package_file") {
    return [
      valueText(item.directory, ""),
      valueText(item.extension, ""),
      formatBytes(item.size_bytes),
    ].filter(Boolean);
  }
  if (kind === "rule_asset") {
    return [
      valueText(item.collection_name, ""),
      valueText(item.capability_type, ""),
      item.status ? `状态 ${valueText(item.status)}` : "",
      item.scope ? `范围 ${valueText(item.scope)}` : "",
    ].filter(Boolean);
  }
  return [];
}

function actionSummary(actions: Record<string, SkillResourceAction> | undefined): Array<[string, SkillResourceAction]> {
  if (!actions) return [];
  return Object.entries(actions).sort(([left], [right]) => left.localeCompare(right));
}

function itemIdentity(kind: string, item: SkillResourceItem, title: string): string | null {
  const candidates = [
    kind === "package_file" ? item.path : null,
    kind === "rule_asset" ? item.rule_id : null,
    kind === "kb_document" ? item.resource_id : null,
    item.resource_id,
  ];
  for (const candidate of candidates) {
    const value = valueText(candidate, "");
    if (value && value !== title) return value;
  }
  return null;
}

function resourceString(item: SkillResourceItem, key: string): string {
  return String(item[key] ?? "").trim();
}

function resourceRecord(item: SkillResourceItem, key: string): Record<string, unknown> {
  const value = item[key];
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function formatJson(value: unknown): string {
  try {
    return JSON.stringify(value ?? {}, null, 2);
  } catch {
    return String(value ?? "");
  }
}

function packageFileDescription(item: SkillResourceItem): string {
  const path = resourceString(item, "path");
  const packageId = resourceString(item, "package_id");
  const directory = resourceString(item, "directory");
  const extension = resourceString(item, "extension");
  if (packageId.includes("ppi-single-agentic")) {
    const agenticDescription = PPI_SINGLE_AGENTIC_PACKAGE_FILE_DESCRIPTIONS[path];
    if (agenticDescription) return agenticDescription;
  }
  if (PACKAGE_FILE_DESCRIPTIONS[path]) return PACKAGE_FILE_DESCRIPTIONS[path];
  if (path.startsWith("source/clinical_dictionaries/")) return "临床字典资源，给规则判断提供结构化医学概念和边界。";
  if (path.startsWith("references/") && extension === "sqlite") {
    return "本地 SQLite 知识库，供技能运行时查询结构化知识和证据。";
  }
  if (path.startsWith("references/")) return "参考说明文档，解释运行流程、证据边界或知识库结构。";
  if (path.startsWith("scripts/")) return "工具脚本，供技能运行、结果校验或资源维护时调用。";
  if (path.startsWith("compiled/")) return "编译产物，供运行时或编辑端直接读取。";
  if (path.startsWith("dependencies/")) return "依赖说明文件，用来说明这个技能运行前需要哪些资源。";
  if (path.startsWith("examples/")) return "示例输入文件，用来演示调用这个技能时的数据格式。";
  if (path.startsWith("expected_outputs/")) return "示例输出文件，用来校验技能运行结果是否稳定。";
  if (directory === "source") return "源配置文件，定义技能的输入、规则、推理或报告结构。";
  if (extension) return `${extension.toUpperCase()} 资源文件，供技能按当前路径约定读取对应配置或数据。`;
  return "随包资源文件，供技能编辑、发布或运行时读取对应配置或数据。";
}

function ruleAssetDescription(item: SkillResourceItem): string {
  const ruleCode = resourceString(item, "rule_code");
  if (RULE_ASSET_DESCRIPTIONS[ruleCode]) return RULE_ASSET_DESCRIPTIONS[ruleCode];

  const ruleCard = resourceRecord(item, "rule_card_json");
  const dimension = String(ruleCard.dimension || "").trim();
  if (dimension === "indication") return "适应证规则，用来判断当前 PPI 用药是否有明确临床理由。";
  if (dimension === "dose_route_frequency") return "用法用量规则，用来判断 PPI 医嘱细节是否完整且合理。";
  if (dimension === "duplicate_medication") return "重复用药规则，用来发现重复抑酸或不必要联用。";
  if (dimension === "ddi") return "相互作用规则，用来发现 PPI 与其他药物的重点联用风险。";
  if (dimension === "drug_selection") return "选药规则，用来复核具体 PPI 品种和用药方案是否适合患者。";
  return "结构化点评规则，运行时按它的触发条件、证据要求和建议动作生成判断。";
}

function itemDescription(kind: string, item: SkillResourceItem): string | null {
  if (kind === "package_file") return packageFileDescription(item);
  if (kind === "rule_asset") return ruleAssetDescription(item);
  return null;
}

function canPreviewResource(groupKind: string, item: SkillResourceItem): boolean {
  if (item.actions?.preview?.state !== "ready") return false;
  if (groupKind === "kb_document") return Boolean(resourceString(item, "file_id"));
  if (groupKind === "package_file") {
    return Boolean(resourceString(item, "package_id") && resourceString(item, "path"));
  }
  if (groupKind === "rule_asset") return Boolean(resourceString(item, "rule_id"));
  return false;
}

function ResourcePreviewButton({
  disabled,
  onClick,
  label = "预览文件",
}: {
  disabled?: boolean;
  onClick: () => void;
  label?: string;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 w-7 shrink-0 p-0"
          disabled={disabled}
          aria-label={label}
          onClick={onClick}
        >
          <Eye className="h-3.5 w-3.5" />
        </Button>
      </TooltipTrigger>
      <TooltipContent side="top">{label}</TooltipContent>
    </Tooltip>
  );
}

function ResourceItemRow({
  groupKind,
  item,
  index,
  detailed = false,
  onPreviewItem,
}: {
  groupKind: string;
  item: SkillResourceItem;
  index: number;
  detailed?: boolean;
  onPreviewItem?: (groupKind: string, item: SkillResourceItem) => void;
}) {
  const readAction = item.actions?.read;
  const title = itemTitle(groupKind, item);
  const metaItems = itemMeta(groupKind, item);
  const identity = itemIdentity(groupKind, item, title);
  const description = itemDescription(groupKind, item);
  const previewable = canPreviewResource(groupKind, item);
  const actions = actionSummary(item.actions).filter(
    ([name]) => !(detailed && (name === "read" || (previewable && name === "preview"))),
  );

  return (
    <div className="grid gap-3 px-4 py-3 sm:grid-cols-[minmax(0,1fr)_auto]">
      <div className="min-w-0">
        <div className={cn("text-sm font-medium text-foreground", detailed ? "break-words" : "truncate")} title={title}>
          {title}
        </div>
        {identity ? (
          <div className="mt-1 break-all font-mono text-[11px] leading-4 text-muted-foreground">
            {identity}
          </div>
        ) : null}
        {description ? (
          <p className="mt-1 max-w-4xl text-xs leading-5 text-muted-foreground">
            {description}
          </p>
        ) : null}
        {metaItems.length > 0 ? (
          <div className="mt-1 flex flex-wrap gap-x-2 gap-y-1 text-xs text-muted-foreground">
            {metaItems.map((part) => (
              <span key={`${index}-${part}`}>{part}</span>
            ))}
          </div>
        ) : null}
        {detailed && actions.length > 0 ? (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {actions.map(([name, action]) => {
              const actionReason = reasonLabel(action.reason_code);
              return (
                <Badge
                  key={name}
                  variant={stateVariant(action.state)}
                  className="text-[10px]"
                  title={action.message || actionReason || undefined}
                >
                  {ACTION_LABELS[name] || name}: {stateLabel(action.state)}
                </Badge>
              );
            })}
          </div>
        ) : null}
      </div>
      {readAction || previewable ? (
        <div className="flex items-start justify-end gap-1.5">
          {previewable && onPreviewItem ? (
            <ResourcePreviewButton
              label={
                groupKind === "kb_document"
                  ? "预览原始文档"
                  : groupKind === "rule_asset"
                    ? "预览规则资产"
                    : "预览随包文件"
              }
              onClick={() => onPreviewItem(groupKind, item)}
            />
          ) : null}
          {readAction ? (
            <Badge variant={stateVariant(readAction.state)} className="text-[10px]">
              {stateLabel(readAction.state)}
            </Badge>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function ResourcesGroupDialog({
  group,
  open,
  onOpenChange,
  onPreviewItem,
}: {
  group: SkillResourceGroup | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onPreviewItem: (groupKind: string, item: SkillResourceItem) => void;
}) {
  const [lastGroup, setLastGroup] = useState<SkillResourceGroup | null>(group);

  useEffect(() => {
    if (group) setLastGroup(group);
  }, [group]);

  const renderedGroup = group || lastGroup;
  if (!renderedGroup) return null;
  const meta = GROUP_META[renderedGroup.kind] || {
    label: renderedGroup.kind,
    description: "Skill resource group.",
    icon: Database,
  };
  const reason = reasonLabel(renderedGroup.reason_code);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[90vh] w-[96vw] max-w-none flex-col overflow-hidden sm:max-w-[1120px]">
        <DialogHeader>
          <DialogTitle className="text-base">{meta.label}</DialogTitle>
          <DialogDescription>
            {renderedGroup.message || reason || meta.description} 共 {renderedGroup.count} 项。
          </DialogDescription>
        </DialogHeader>
        <div className="min-h-0 flex-1 overflow-auto rounded-md border border-border-faint">
          {renderedGroup.items.length === 0 ? (
            <div className="px-4 py-6 text-sm text-muted-foreground">该分组暂无可展示资源。</div>
          ) : (
            <div className="divide-y divide-border-faint">
              {renderedGroup.items.map((item, index) => (
                <ResourceItemRow
                  key={String(item.resource_id || `${renderedGroup.kind}-${index}`)}
                  groupKind={renderedGroup.kind}
                  item={item}
                  index={index}
                  detailed
                  onPreviewItem={onPreviewItem}
                />
              ))}
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

function GroupRows({
  group,
  compact,
  onOpenAll,
  onPreviewItem,
}: {
  group: SkillResourceGroup;
  compact?: boolean;
  onOpenAll: (group: SkillResourceGroup) => void;
  onPreviewItem: (groupKind: string, item: SkillResourceItem) => void;
}) {
  const meta = GROUP_META[group.kind] || {
    label: group.kind,
    description: "Skill resource group.",
    icon: Database,
  };
  const Icon = meta.icon;
  const maxItems = compact ? 3 : 5;
  const shownItems = group.items.slice(0, maxItems);
  const hiddenCount = Math.max(0, group.items.length - shownItems.length);
  const reason = reasonLabel(group.reason_code);

  return (
    <section className="rounded-md border border-border-faint bg-background">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border-faint px-4 py-3">
        <div className="flex min-w-0 gap-3">
          <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-secondary">
            <Icon className="h-4 w-4 text-muted-foreground" />
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-medium text-foreground">{meta.label}</h3>
              <Badge variant="secondary" className="text-[10px]">
                {group.count} 项
              </Badge>
              <Badge variant={stateVariant(group.state)} className="text-[10px]">
                {stateLabel(group.state)}
              </Badge>
            </div>
            <p className="mt-1 text-xs leading-5 text-muted-foreground">
              {group.message || reason || meta.description}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap justify-end gap-1.5">
          {group.items.length > 0 ? (
            <Button size="sm" variant="outline" className="h-7 px-2 text-xs" onClick={() => onOpenAll(group)}>
              查看全部
            </Button>
          ) : null}
          {actionSummary(group.actions).map(([name, action]) => {
            const actionReason = reasonLabel(action.reason_code);
            return (
              <Badge key={name} variant={stateVariant(action.state)} className="text-[10px]" title={action.message || actionReason || undefined}>
                {ACTION_LABELS[name] || name}: {stateLabel(action.state)}
              </Badge>
            );
          })}
        </div>
      </div>

      {shownItems.length === 0 ? (
        <div className="px-4 py-4 text-sm text-muted-foreground">
          该分组暂无可展示资源。
        </div>
      ) : (
        <div className="divide-y divide-border-faint">
          {shownItems.map((item, index) => (
            <ResourceItemRow
              key={String(item.resource_id || `${group.kind}-${index}`)}
              groupKind={group.kind}
              item={item}
              index={index}
              onPreviewItem={onPreviewItem}
            />
          ))}
          {hiddenCount > 0 ? (
            <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 text-xs text-muted-foreground">
              <span>当前预览 {shownItems.length} 项，另有 {hiddenCount} 项可查看。</span>
              <Button size="sm" variant="ghost" className="h-7 px-2 text-xs" onClick={() => onOpenAll(group)}>
                查看全部 {group.count} 项
              </Button>
            </div>
          ) : null}
        </div>
      )}
    </section>
  );
}

export function SkillResourcesOverviewPanel({
  skillId,
  className,
  compact = false,
  title = "统一资源视图",
  description = "只读汇总当前 Skill 的 KB、package 文件与规则资产。",
}: SkillResourcesOverviewPanelProps) {
  const [resources, setResources] = useState<SkillResourcesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedGroup, setSelectedGroup] = useState<SkillResourceGroup | null>(null);
  const [packageFilePreview, setPackageFilePreview] = useState<(SkillPackageFile & { content: string }) | null>(
    null,
  );
  const [packageFilePreviewLoading, setPackageFilePreviewLoading] = useState(false);
  const [libraryFilePreview, setLibraryFilePreview] = useState<LibraryFile | null>(null);
  const [libraryFilePreviewLoading, setLibraryFilePreviewLoading] = useState(false);
  const [ruleAssetPreview, setRuleAssetPreview] = useState<SkillResourceItem | null>(null);

  const loadResources = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await getSkillResources(skillId);
      setResources(result);
    } catch (err) {
      setResources(null);
      setError(err instanceof Error ? err.message : "读取资源视图失败");
    } finally {
      setLoading(false);
    }
  }, [skillId]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    void getSkillResources(skillId)
      .then((result) => {
        if (!cancelled) setResources(result);
      })
      .catch((err) => {
        if (!cancelled) {
          setResources(null);
          setError(err instanceof Error ? err.message : "读取资源视图失败");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [skillId]);

  const handlePreviewItem = useCallback(async (groupKind: string, item: SkillResourceItem) => {
    if (groupKind === "kb_document") {
      const fileId = resourceString(item, "file_id");
      if (!fileId) {
        toast.warning("这条 KB 文档没有关联原始文件，暂时不能预览。");
        return;
      }
      setLibraryFilePreview(null);
      setLibraryFilePreviewLoading(true);
      try {
        const file = await getLibraryFile(fileId);
        setLibraryFilePreview(file);
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "加载原始文档预览失败");
      } finally {
        setLibraryFilePreviewLoading(false);
      }
      return;
    }

    if (groupKind === "package_file") {
      const packageId = resourceString(item, "package_id");
      const path = resourceString(item, "path");
      if (!packageId || !path) {
        toast.warning("这条随包文件缺少可读取定位，暂时不能预览。");
        return;
      }
      setPackageFilePreview(null);
      setPackageFilePreviewLoading(true);
      try {
        const file = await readSkillPackageFile(packageId, path);
        setPackageFilePreview(file);
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "读取随包文件失败");
      } finally {
        setPackageFilePreviewLoading(false);
      }
      return;
    }

    if (groupKind === "rule_asset") {
      setRuleAssetPreview(item);
    }
  }, []);

  const totalCount = useMemo(
    () => (resources?.groups || []).reduce((sum, group) => sum + group.count, 0),
    [resources?.groups],
  );

  return (
    <Card className={cn("gap-0 border-border-faint shadow-sm", className)}>
      <CardHeader className="py-3">
        <div className="flex min-w-0 items-start gap-2">
          <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-info-fg" />
          <div className="min-w-0">
            <CardTitle className="text-sm">{title}</CardTitle>
            <CardDescription className="mt-1 leading-5">{description}</CardDescription>
          </div>
        </div>
        <CardAction className="flex items-center gap-2">
          {resources?.version?.version_label ? (
            <Badge variant={resources.version.is_published ? "success" : "secondary"} className="text-[10px]">
              {resources.version.version_label}
            </Badge>
          ) : null}
          <Button size="sm" variant="ghost" className="h-7 px-2 text-xs" onClick={() => void loadResources()} disabled={loading}>
            {loading ? <Loader2 className="mr-1 h-3 w-3 animate-spin" /> : <RefreshCw className="mr-1 h-3 w-3" />}
            刷新
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent className="space-y-3 py-4">
        {loading ? (
          <div className="flex items-center justify-center py-6 text-sm text-muted-foreground">
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            正在读取资源视图...
          </div>
        ) : error ? (
          <div className="flex items-start gap-2 rounded-md border border-danger-border bg-danger-bg px-3 py-3 text-sm text-danger-fg">
            <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" />
            <div className="min-w-0">
              <div className="font-medium">资源视图读取失败</div>
              <div className="mt-1 break-words text-xs">{error}</div>
            </div>
          </div>
        ) : resources ? (
          <>
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <Badge variant="outline" className="text-[10px]">
                schema {resources.schema_version}
              </Badge>
              <span>共 {totalCount} 项资源，按分组只读展示。</span>
            </div>
            <div className="grid gap-3">
              {resources.groups.map((group) => (
                <GroupRows
                  key={group.kind}
                  group={group}
                  compact={compact}
                  onOpenAll={setSelectedGroup}
                  onPreviewItem={handlePreviewItem}
                />
              ))}
            </div>
            <ResourcesGroupDialog
              group={selectedGroup}
              open={Boolean(selectedGroup)}
              onOpenChange={(open) => {
                if (!open) setSelectedGroup(null);
              }}
              onPreviewItem={handlePreviewItem}
            />
            <Dialog
              open={Boolean(packageFilePreview) || packageFilePreviewLoading}
              onOpenChange={(open) => {
                if (!open) {
                  setPackageFilePreview(null);
                  setPackageFilePreviewLoading(false);
                }
              }}
            >
              <DialogContent className="flex max-h-[90vh] w-[96vw] max-w-none flex-col overflow-hidden sm:max-w-[1100px]">
                <DialogHeader>
                  <DialogTitle className="break-all text-base">{packageFilePreview?.path || "随包文件"}</DialogTitle>
                  <DialogDescription>
                    {packageFilePreview
                      ? `${valueText(packageFilePreview.directory, "root")} · ${formatBytes(packageFilePreview.size_bytes)}`
                      : "正在读取随包文件内容。"}
                  </DialogDescription>
                </DialogHeader>
                {packageFilePreviewLoading && !packageFilePreview ? (
                  <div className="flex items-center gap-2 py-8 text-sm text-muted-foreground">
                    <Loader2 className="h-4 w-4 animate-spin" />
                    正在读取文件内容...
                  </div>
                ) : (
                  <pre className="min-h-0 flex-1 overflow-auto whitespace-pre-wrap break-words rounded-md bg-secondary p-4 font-mono text-xs leading-5">
                    {packageFilePreview?.content || ""}
                  </pre>
                )}
              </DialogContent>
            </Dialog>
            <LibraryFilePreviewDialog
              open={Boolean(libraryFilePreview) || libraryFilePreviewLoading}
              onOpenChange={(open) => {
                if (!open) {
                  setLibraryFilePreview(null);
                  setLibraryFilePreviewLoading(false);
                }
              }}
              file={libraryFilePreview}
            />
            <Dialog
              open={Boolean(ruleAssetPreview)}
              onOpenChange={(open) => {
                if (!open) setRuleAssetPreview(null);
              }}
            >
              <DialogContent className="flex max-h-[90vh] w-[96vw] max-w-none flex-col overflow-hidden sm:max-w-[1120px]">
                <DialogHeader>
                  <DialogTitle className="break-all text-base">
                    {ruleAssetPreview ? itemTitle("rule_asset", ruleAssetPreview) : "规则资产"}
                  </DialogTitle>
                  <DialogDescription>
                    {ruleAssetPreview
                      ? `${valueText(ruleAssetPreview.collection_name, "规则集")} · ${valueText(ruleAssetPreview.rule_id)}`
                      : "结构化规则卡预览。"}
                  </DialogDescription>
                </DialogHeader>
                {ruleAssetPreview ? (
                  <div className="min-h-0 flex-1 space-y-4 overflow-auto pr-1">
                    <div className="grid gap-2 text-xs sm:grid-cols-2 lg:grid-cols-4">
                      {[
                        ["规则编码", valueText(ruleAssetPreview.rule_code)],
                        ["严重程度", valueText(ruleAssetPreview.severity)],
                        ["能力类型", valueText(ruleAssetPreview.capability_type)],
                        ["范围", valueText(ruleAssetPreview.scope)],
                        ["状态", valueText(ruleAssetPreview.status)],
                        ["规则集", valueText(ruleAssetPreview.collection_name)],
                      ].map(([label, value]) => (
                        <div key={label} className="rounded-md border border-border-faint bg-background px-3 py-2">
                          <div className="text-muted-foreground">{label}</div>
                          <div className="mt-1 break-words font-medium text-foreground">{value}</div>
                        </div>
                      ))}
                    </div>
                    <pre className="min-h-[360px] overflow-auto whitespace-pre-wrap break-words rounded-md bg-secondary p-4 font-mono text-xs leading-5">
                      {formatJson(ruleAssetPreview.rule_card_json)}
                    </pre>
                  </div>
                ) : null}
              </DialogContent>
            </Dialog>
          </>
        ) : null}
      </CardContent>
    </Card>
  );
}

export default SkillResourcesOverviewPanel;
