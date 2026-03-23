"use client";

import { useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import {
  Activity,
  BookOpen,
  FileText,
  Loader2,
  Shield,
} from "lucide-react";
import { useAuth } from "@/lib/auth-context";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1"
).replace(/\/$/, "");

const FEATURE_POINTS = [
  {
    title: "循证输出",
    description: "让每个 findings、建议动作和最终结论都能回到证据来源。",
    icon: Shield,
  },
  {
    title: "任务协同",
    description: "在统一工作台里发起任务、查看进度、回看结构化审查结果。",
    icon: FileText,
  },
  {
    title: "知识沉淀",
    description: "把方法、知识文档和运行记录沉淀成可复用的药学资产。",
    icon: BookOpen,
  },
];

export default function LoginPage() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const router = useRouter();
  const auth = useAuth();

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError("");
    setLoading(true);
    try {
      const resp = await fetch(`${API_BASE}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
      const json = await resp.json();
      if (!resp.ok) {
        setError(json?.detail || json?.error?.message || "登录失败");
        return;
      }
      const data = json?.data ?? json;
      auth.login(data.token, {
        user_id: data.user_id,
        username: data.username,
        display_name: data.display_name,
        role: data.role,
      });
      router.replace("/");
    } catch {
      setError("网络错误，请稍后重试");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="grid min-h-[100dvh] grid-cols-1 bg-background lg:grid-cols-[1.05fr_0.95fr]">
      <section className="relative hidden overflow-hidden border-r border-border bg-[#111315] lg:flex">
        <div className="absolute inset-0 bg-[radial-gradient(circle_at_top_left,rgba(45,212,191,0.18),transparent_34%),radial-gradient(circle_at_bottom_right,rgba(59,130,246,0.12),transparent_28%)]" />
        <div className="absolute left-10 top-10 size-48 rounded-full border border-white/10 bg-white/5 blur-3xl" />
        <div className="absolute bottom-[-72px] right-[-32px] size-72 rounded-full border border-primary/15 bg-primary/10 blur-3xl" />

        <div className="relative z-10 flex w-full flex-col justify-between px-12 py-12 xl:px-20 xl:py-16">
          <div className="flex items-center gap-3">
            <div className="flex size-11 items-center justify-center rounded-[8px] bg-primary text-primary-foreground shadow-sm">
              <Activity className="size-5" />
            </div>
            <div>
              <div className="text-lg font-semibold tracking-tight text-white">MedAI OS</div>
              <div className="text-sm text-white/55">Pharmacy Review Workspace</div>
            </div>
          </div>

          <div className="max-w-[540px] space-y-8">
            <div className="space-y-4">
              <div className="inline-flex items-center rounded-full border border-white/10 bg-white/5 px-3 py-1 text-xs font-medium text-white/70">
                Evidence-constrained Runtime
              </div>
              <div className="space-y-4">
                <h1 className="text-4xl font-semibold leading-[1.1] tracking-tight text-white xl:text-5xl">
                  让每一次药学审查
                  <br />
                  都有证据链可回看
                </h1>
                <p className="max-w-[46ch] text-base leading-relaxed text-white/60">
                  登录后继续管理技能、上传知识、运行病例分析，并把结构化 findings
                  和报告沉淀到同一套工作流里。
                </p>
              </div>
            </div>

            <div className="grid gap-3">
              {FEATURE_POINTS.map((item) => (
                <div
                  key={item.title}
                  className="flex items-start gap-3 rounded-[10px] border border-white/10 bg-white/[0.03] px-4 py-4 backdrop-blur"
                >
                  <div className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-[8px] border border-white/10 bg-white/5 text-white/80">
                    <item.icon className="size-4" />
                  </div>
                  <div className="space-y-1">
                    <div className="text-sm font-medium text-white">{item.title}</div>
                    <p className="text-sm leading-relaxed text-white/55">
                      {item.description}
                    </p>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="max-w-[420px] rounded-[10px] border border-white/10 bg-white/[0.03] px-4 py-4 text-sm leading-relaxed text-white/60">
            “让每一个临床结论都有出处，让每一次审查都有记录。”
          </div>
        </div>
      </section>

      <section className="flex items-center justify-center px-6 py-10 sm:px-10 lg:px-14">
        <div className="w-full max-w-[440px]">
          <div className="mb-8 flex items-center gap-3 lg:hidden">
            <div className="flex size-10 items-center justify-center rounded-[8px] bg-primary text-primary-foreground">
              <Activity className="size-5" />
            </div>
            <div>
              <div className="text-lg font-semibold tracking-tight">MedAI OS</div>
              <div className="text-sm text-muted-foreground">Pharmacy Review Workspace</div>
            </div>
          </div>

          <div className="rounded-[12px] border border-border bg-card p-6 shadow-sm sm:p-8">
            <div className="space-y-2">
              <h2 className="text-2xl font-semibold tracking-tight text-foreground">
                登录工作台
              </h2>
              <p className="text-sm leading-relaxed text-muted-foreground">
                输入你的账号信息以继续。当前版本保持原有登录流程，后续可接入统一认证。
              </p>
            </div>

            <form onSubmit={handleSubmit} className="mt-8 space-y-5">
              <div className="space-y-2">
                <Label htmlFor="username">用户名</Label>
                <Input
                  id="username"
                  type="text"
                  value={username}
                  onChange={(event) => setUsername(event.target.value)}
                  placeholder="请输入用户名"
                  required
                  autoFocus
                  autoComplete="username"
                />
              </div>

              <div className="space-y-2">
                <Label htmlFor="password">密码</Label>
                <Input
                  id="password"
                  type="password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  placeholder="请输入密码"
                  required
                  autoComplete="current-password"
                />
              </div>

              {error ? (
                <div className="rounded-[8px] border border-danger-border bg-danger-bg px-3 py-2 text-sm text-danger-fg">
                  {error}
                </div>
              ) : null}

              <Button type="submit" className="w-full" disabled={loading}>
                {loading ? <Loader2 className="size-4 animate-spin" /> : null}
                {loading ? "登录中..." : "登录"}
              </Button>
            </form>

            <div className="relative mt-6">
              <div className="absolute inset-0 flex items-center">
                <div className="w-full border-t border-border" />
              </div>
              <div className="relative flex justify-center">
                <span className="bg-card px-3 text-xs text-muted-foreground">
                  后续可接入统一认证 / 医院 SSO
                </span>
              </div>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
