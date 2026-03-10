"use client";

import { useEffect, useState } from "react";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Slider } from "@/components/ui/slider";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { getAuthToken, getUserId } from "@/lib/api";
import type { ModelConfig } from "./types";

// ─── Types ───────────────────────────────────────────────────────────

type ModelConfigPanelProps = {
  config: ModelConfig;
  onChange: (config: ModelConfig) => void;
};

const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1"
).replace(/\/$/, "");

// ─── Component ───────────────────────────────────────────────────────

export default function ModelConfigPanel({
  config,
  onChange,
}: ModelConfigPanelProps) {
  const [models, setModels] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);

    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };
    const token = getAuthToken();
    if (token) headers["Authorization"] = `Bearer ${token}`;
    const uid = getUserId();
    if (uid) headers["X-User-Id"] = uid;

    fetch(`${API_BASE}/skill-editor/models`, { headers })
      .then((res) => res.json())
      .then((data) => {
        if (cancelled) return;
        // Support both { data: [...] } envelope and raw array
        const list = Array.isArray(data)
          ? data
          : Array.isArray(data?.data)
            ? data.data
            : [];
        setModels(list.map((m: string | { id: string }) => (typeof m === "string" ? m : m.id)));
      })
      .catch(() => {
        if (!cancelled) setModels([]);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, []);

  const update = (partial: Partial<ModelConfig>) => {
    onChange({ ...config, ...partial });
  };

  return (
    <div className="space-y-5">
      {/* Model selector */}
      <div className="space-y-2">
        <Label className="text-sm font-medium">模型</Label>
        {loading ? (
          <div className="h-9 rounded-md border border-zinc-200 flex items-center px-3 text-sm text-zinc-400">
            加载模型列表...
          </div>
        ) : models.length > 0 ? (
          <Select
            value={config.model || undefined}
            onValueChange={(v) => update({ model: v })}
          >
            <SelectTrigger>
              <SelectValue placeholder="选择模型" />
            </SelectTrigger>
            <SelectContent>
              {models.map((m) => (
                <SelectItem key={m} value={m}>
                  {m}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        ) : (
          <Input
            placeholder="输入模型名称，如 qwen3-32b"
            value={config.model}
            onChange={(e) => update({ model: e.target.value })}
          />
        )}
      </div>

      {/* Temperature */}
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <Label className="text-sm font-medium">Temperature</Label>
          <Input
            type="number"
            className="w-20 h-7 text-sm text-right"
            min={0}
            max={2}
            step={0.1}
            value={config.temperature}
            onChange={(e) => {
              const val = parseFloat(e.target.value);
              if (!isNaN(val) && val >= 0 && val <= 2) {
                update({ temperature: Math.round(val * 10) / 10 });
              }
            }}
          />
        </div>
        <Slider
          value={[config.temperature]}
          min={0}
          max={2}
          step={0.1}
          onValueChange={([val]) => update({ temperature: val })}
        />
        <p className="text-xs text-zinc-400">
          越低越确定性，越高越有创造力。推荐 0.3-0.7
        </p>
      </div>

      {/* Max tokens */}
      <div className="space-y-2">
        <Label className="text-sm font-medium">最大 Token 数</Label>
        <Input
          type="number"
          min={256}
          max={16384}
          step={256}
          value={config.max_tokens}
          onChange={(e) => {
            const raw = e.target.value;
            if (raw === "") {
              update({ max_tokens: 256 });
              return;
            }
            const val = parseInt(raw, 10);
            if (!isNaN(val)) {
              update({ max_tokens: Math.min(Math.max(val, 1), 16384) });
            }
          }}
          onBlur={() => {
            if (config.max_tokens < 256) {
              update({ max_tokens: 256 });
            }
          }}
        />
        <p className="text-xs text-zinc-400">
          范围 256 - 16384，建议 2048 - 8192
        </p>
      </div>
    </div>
  );
}
