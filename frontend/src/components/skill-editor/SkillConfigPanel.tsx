"use client";

import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import {
  DERIVED_VIEW_OPTIONS,
  REQUIRED_ASSET_OPTIONS,
  REQUIRED_CASE_VIEW_OPTIONS,
} from "./types";
import type {
  DerivedViewName,
  DerivedViewsConfig,
  RequiredAssetName,
  RequiredCaseViewName,
} from "./types";

const REQUIRED_CASE_VIEW_LABELS: Record<RequiredCaseViewName, string> = {
  patient_facts: "patient_facts",
  clinical_typing: "clinical_typing",
  missing_critical_info: "missing_critical_info",
};

const REQUIRED_ASSET_LABELS: Record<RequiredAssetName, string> = {
  reference_kb: "reference_kb",
  rule_assets: "rule_assets",
  data_source: "data_source",
};

const DERIVED_VIEW_LABELS: Record<DerivedViewName, string> = {
  medication_timeline_draft: "medication_timeline_draft",
  risk_event_draft: "risk_event_draft",
  clinical_phase_draft: "clinical_phase_draft",
};

type Props = {
  skillScope: string;
  requiredCaseViews: RequiredCaseViewName[];
  requiredAssets: RequiredAssetName[];
  derivedViews: DerivedViewsConfig;
  onRequiredCaseViewsChange: (value: RequiredCaseViewName[]) => void;
  onRequiredAssetsChange: (value: RequiredAssetName[]) => void;
  onDerivedViewsChange: (value: DerivedViewsConfig) => void;
  saving?: boolean;
};

function toggleItem<T extends string>(items: T[], item: T, checked: boolean): T[] {
  if (checked) {
    return items.includes(item) ? items : [...items, item];
  }
  return items.filter((current) => current !== item);
}

export function SkillConfigPanel({
  skillScope,
  requiredCaseViews,
  requiredAssets,
  derivedViews,
  onRequiredCaseViewsChange,
  onRequiredAssetsChange,
  onDerivedViewsChange,
  saving,
}: Props) {
  const isGeneralScope = skillScope === "general";
  const derivedViewsDisabled = Boolean(saving || !derivedViews.enabled);

  function updateOptionalView(view: DerivedViewName, checked: boolean) {
    const optionalViews = toggleItem(derivedViews.optional_views, view, checked).filter(
      (item) => !derivedViews.required_local_views.includes(item),
    );
    onDerivedViewsChange({
      ...derivedViews,
      optional_views: optionalViews,
    });
  }

  function updateRequiredView(view: DerivedViewName, checked: boolean) {
    const requiredLocalViews = toggleItem(derivedViews.required_local_views, view, checked);
    onDerivedViewsChange({
      ...derivedViews,
      required_local_views: requiredLocalViews,
      optional_views: derivedViews.optional_views.filter((item) => item !== view),
    });
  }

  return (
    <div className="space-y-5">
      <div className="space-y-2">
        <div>
          <p className="text-sm font-medium">病例底座依赖</p>
          <p className="text-xs text-muted-foreground">
            声明这个能力运行时需要哪些稳定病例视图。
          </p>
        </div>
        {isGeneralScope ? (
          <p className="rounded-md border border-dashed border-border px-3 py-2 text-xs text-muted-foreground">
            `general` scope 不使用 `required_case_views`。
          </p>
        ) : (
          <div className="space-y-2 rounded-md border px-3 py-3 border-faint">
            {REQUIRED_CASE_VIEW_OPTIONS.map((view) => {
              const id = `required-case-view-${view}`;
              return (
                <div key={view} className="flex items-center gap-2">
                  <Checkbox
                    id={id}
                    checked={requiredCaseViews.includes(view)}
                    disabled={saving}
                    onCheckedChange={(checked) =>
                      onRequiredCaseViewsChange(
                        toggleItem(requiredCaseViews, view, checked === true),
                      )
                    }
                  />
                  <Label htmlFor={id}>{REQUIRED_CASE_VIEW_LABELS[view]}</Label>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="space-y-2">
        <div>
          <p className="text-sm font-medium">资源依赖</p>
          <p className="text-xs text-muted-foreground">
            声明这个能力运行时依赖哪些资源类型，不等同于运行页一定要手选。
          </p>
        </div>
        <div className="space-y-2 rounded-md border px-3 py-3 border-faint">
          {REQUIRED_ASSET_OPTIONS.map((asset) => {
            const id = `required-asset-${asset}`;
            return (
              <div key={asset} className="flex items-center gap-2">
                <Checkbox
                  id={id}
                  checked={requiredAssets.includes(asset)}
                  disabled={saving}
                  onCheckedChange={(checked) =>
                    onRequiredAssetsChange(
                      toggleItem(requiredAssets, asset, checked === true),
                    )
                  }
                />
                <Label htmlFor={id}>{REQUIRED_ASSET_LABELS[asset]}</Label>
              </div>
            );
          })}
        </div>
      </div>

      <div className="space-y-2">
        <div className="flex items-center justify-between gap-3">
          <div>
            <p className="text-sm font-medium">草案增强 / 派生视图</p>
            <p className="text-xs text-muted-foreground">
              声明本次运行允许或要求生成哪些 run-local 草案视图。
            </p>
          </div>
          <Switch
            checked={derivedViews.enabled}
            disabled={saving}
            onCheckedChange={(checked) =>
              onDerivedViewsChange({
                ...derivedViews,
                enabled: checked,
              })
            }
          />
        </div>

        <div className="space-y-4 rounded-md border px-3 py-3 border-faint">
          {!derivedViews.enabled ? (
            <p className="rounded-md border border-dashed border-border px-3 py-2 text-xs text-muted-foreground">
              当前总开关已关闭，下面的派生视图配置会保留但不会在运行时生效。
            </p>
          ) : null}

          <div className="space-y-2">
            <p className="text-xs font-medium text-muted-foreground">Optional Views</p>
            <div className="space-y-2">
              {DERIVED_VIEW_OPTIONS.map((view) => {
                const id = `optional-derived-view-${view}`;
                return (
                  <div key={view} className="flex items-center gap-2">
                    <Checkbox
                      id={id}
                      checked={derivedViews.optional_views.includes(view)}
                      disabled={derivedViewsDisabled}
                      onCheckedChange={(checked) => updateOptionalView(view, checked === true)}
                    />
                    <Label htmlFor={id}>{DERIVED_VIEW_LABELS[view]}</Label>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="space-y-2">
            <p className="text-xs font-medium text-muted-foreground">Required Local Views</p>
            <div className="space-y-2">
              {DERIVED_VIEW_OPTIONS.map((view) => {
                const id = `required-derived-view-${view}`;
                return (
                  <div key={view} className="flex items-center gap-2">
                    <Checkbox
                      id={id}
                      checked={derivedViews.required_local_views.includes(view)}
                      disabled={derivedViewsDisabled}
                      onCheckedChange={(checked) => updateRequiredView(view, checked === true)}
                    />
                    <Label htmlFor={id}>{DERIVED_VIEW_LABELS[view]}</Label>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
