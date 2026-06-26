"use client";

import { useMemo, useState } from "react";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { useAuth } from "@/lib/auth-context";

type AgentPolicyEditorProps = {
  value: string;
  executionProtocol?: string | null;
  onTextChange: (next: string) => void;
  onPolicyChange: (policy: Record<string, unknown>) => void;
};

function parsePolicy(value: string): Record<string, unknown> {
  try {
    const parsed = JSON.parse(value || "{}");
    return parsed && typeof parsed === "object" && !Array.isArray(parsed)
      ? parsed as Record<string, unknown>
      : {};
  } catch {
    return {};
  }
}

function stringifyPolicy(value: Record<string, unknown>): string {
  return JSON.stringify(value, null, 2);
}

export function AgentPolicyEditor({
  value,
  executionProtocol,
  onTextChange,
  onPolicyChange,
}: AgentPolicyEditorProps): JSX.Element {
  const { user } = useAuth();
  const [error, setError] = useState<string | null>(null);
  const policy = useMemo(() => parsePolicy(value), [value]);
  const showTaskToolsControl = executionProtocol === "tool_runtime_v1";
  const canEditNetworkPolicy = user?.role === "admin";

  function updatePolicy(next: Record<string, unknown>): void {
    const text = stringifyPolicy(next);
    onTextChange(text);
    onPolicyChange(next);
    setError(null);
  }

  function updateNumber(key: string, raw: string): void {
    const next = { ...policy };
    const numeric = Number(raw);
    if (Number.isFinite(numeric) && numeric > 0) {
      next[key] = Math.floor(numeric);
    } else {
      delete next[key];
    }
    updatePolicy(next);
  }

  function updatePaths(raw: string): void {
    const paths = raw
      .split(/[\n,，]+/)
      .map((item) => item.trim())
      .filter(Boolean);
    updatePolicy({ ...policy, allowed_paths: paths });
  }

  function updateBoolean(key: string, checked: boolean): void {
    updatePolicy({ ...policy, [key]: checked });
  }

  return (
    <div className="space-y-3 rounded-md border border-border-faint bg-secondary/40 p-3">
      <div>
        <div className="text-xs font-medium text-foreground">Agent Policy</div>
        <p className="mt-1 text-xs text-muted-foreground">
          常用运行限制可以直接填写；需要保留的其它字段会留在高级 JSON 中。
        </p>
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        <label className="space-y-1.5">
          <span className="text-xs font-medium text-muted-foreground">运行镜像</span>
          <Input
            value={typeof policy.sandbox_image === "string" ? policy.sandbox_image : ""}
            placeholder="skill-runtime:latest"
            onChange={(event) => updatePolicy({ ...policy, sandbox_image: event.target.value })}
          />
        </label>
        <label className="space-y-1.5">
          <span className="text-xs font-medium text-muted-foreground">最大步骤数</span>
          <Input
            inputMode="numeric"
            value={typeof policy.max_steps === "number" ? String(policy.max_steps) : ""}
            placeholder="20"
            onChange={(event) => updateNumber("max_steps", event.target.value)}
          />
        </label>
        <label className="space-y-1.5">
          <span className="text-xs font-medium text-muted-foreground">超时时间（秒）</span>
          <Input
            inputMode="numeric"
            value={typeof policy.timeout_seconds === "number" ? String(policy.timeout_seconds) : ""}
            placeholder="300"
            onChange={(event) => updateNumber("timeout_seconds", event.target.value)}
          />
        </label>
        <div className="space-y-1 rounded-md border border-border-faint bg-background px-3 py-2">
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs font-medium text-muted-foreground">允许脚本执行</span>
            <Switch
              checked={policy.allow_code_execution === true}
              onCheckedChange={(checked) => updateBoolean("allow_code_execution", checked)}
            />
          </div>
          <p className="text-[11px] leading-4 text-muted-foreground">
            控制智能体是否可以在沙箱中执行脚本。
          </p>
        </div>
        <div className="space-y-1 rounded-md border border-border-faint bg-background px-3 py-2">
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs font-medium text-muted-foreground">允许访问互联网</span>
            <Switch
              checked={policy.network_enabled === true}
              disabled={!canEditNetworkPolicy}
              onCheckedChange={(checked) => updateBoolean("network_enabled", checked)}
            />
          </div>
          <p className="text-[11px] leading-4 text-muted-foreground">
            开启后这个 Skill 可以访问公开网页；默认关闭，只在科研、法规、公开资料检索等场景打开。
            {!canEditNetworkPolicy ? " 首轮试点仅管理员可调整。" : ""}
          </p>
        </div>
        {showTaskToolsControl ? (
          <div className="space-y-1 rounded-md border border-border-faint bg-background px-3 py-2 md:col-span-2">
            <div className="flex items-center justify-between gap-3">
              <span className="text-xs font-medium text-muted-foreground">显示任务进度</span>
              <Switch
                checked={policy.task_tools_enabled === true}
                onCheckedChange={(checked) => updateBoolean("task_tools_enabled", checked)}
              />
            </div>
            <p className="text-[11px] leading-4 text-muted-foreground">
              让智能体在运行中创建和更新临时任务，方便查看进度；不会改变证据判断。任务进度会占用执行步骤，复杂任务建议提高最大步骤数。
            </p>
          </div>
        ) : null}
      </div>
      <label className="space-y-1.5">
        <span className="text-xs font-medium text-muted-foreground">允许访问路径</span>
        <Textarea
          rows={2}
          value={Array.isArray(policy.allowed_paths) ? policy.allowed_paths.join("\n") : ""}
          placeholder={"/input\n/work\n/output"}
          onChange={(event) => updatePaths(event.target.value)}
        />
      </label>
      <details className="rounded-md border border-border-faint bg-background px-3 py-2">
        <summary className="cursor-pointer text-xs font-medium text-foreground">
          高级 JSON{!canEditNetworkPolicy ? "（管理员可编辑）" : ""}
        </summary>
        <Textarea
          className="mt-2 resize-none font-mono text-sm"
          rows={6}
          value={value}
          disabled={!canEditNetworkPolicy}
          onChange={(event) => {
            onTextChange(event.target.value);
            setError(null);
          }}
          onBlur={(event) => {
            try {
              const parsed = JSON.parse(event.target.value || "{}");
              if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
                throw new Error("Agent Policy 必须是 JSON 对象");
              }
              onPolicyChange(parsed as Record<string, unknown>);
              setError(null);
            } catch {
              setError("Agent Policy JSON 格式无效");
            }
          }}
        />
      </details>
      {error ? <p className="text-xs text-danger-fg">{error}</p> : null}
    </div>
  );
}
