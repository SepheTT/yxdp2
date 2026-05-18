"use client";

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  Bot,
  RefreshCcw,
  ShieldCheck,
} from "lucide-react";
import { toast } from "sonner";
import {
  NanobotConfig,
  NanobotStatus,
  getNanobotConfig,
  getNanobotStatus,
  reloadNanobotConfig,
  updateNanobotAgent,
  updateNanobotEnv,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";

export default function NanobotConfigPage(): JSX.Element {
  const [status, setStatus] = useState<NanobotStatus | null>(null);
  const [config, setConfig] = useState<NanobotConfig | null>(null);
  const [agentMd, setAgentMd] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editingEnv, setEditingEnv] = useState<Record<string, string>>({});

  useEffect(() => {
    void loadAll();
  }, []);

  async function loadAll() {
    setLoading(true);
    setError(null);
    try {
      const [nanobotStatus, nanobotConfig] = await Promise.all([
        getNanobotStatus(),
        getNanobotConfig(),
      ]);
      setStatus(nanobotStatus);
      setConfig(nanobotConfig);
      setAgentMd(nanobotConfig.agent_md);
    } catch (unknownError: unknown) {
      const message = unknownError instanceof Error ? unknownError.message : "unknown error";
      setError(`IM 助手功能不可用：${message}。如需排查请查看后端日志。`);
    } finally {
      setLoading(false);
    }
  }

  async function handleReload() {
    try {
      await reloadNanobotConfig();
      toast.success("配置已应用，容器重启中...");
      setTimeout(() => void loadAll(), 3000);
    } catch (unknownError: unknown) {
      const message = unknownError instanceof Error ? unknownError.message : "unknown error";
      toast.error(`重启失败：${message}`);
    }
  }

  async function handleSaveEnv(key: string) {
    const value = editingEnv[key];
    if (value === undefined) return;
    try {
      await updateNanobotEnv(key, value);
      toast.success(`${key} 已更新`);
      setEditingEnv((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      void loadAll();
    } catch (unknownError: unknown) {
      const message = unknownError instanceof Error ? unknownError.message : "unknown error";
      toast.error(`更新失败：${message}`);
    }
  }

  async function handleSaveAgent() {
    try {
      await updateNanobotAgent(agentMd);
      toast.success("Agent 配置已保存");
    } catch (unknownError: unknown) {
      const message = unknownError instanceof Error ? unknownError.message : "unknown error";
      toast.error(`保存失败：${message}`);
    }
  }

  const envData = config ? Object.entries(config.env_vars).map(([key, value]) => ({ key, value })) : [];

  if (error) {
    return (
      <>
        <Header breadcrumbs={[{ label: "管理", href: "/skills" }, { label: "IM 助手配置" }]} />
        <Main>
          <PageSectionCard
            title="IM 助手配置"
            description="后端不可用时，会在这里直接提示真实错误。"
          >
            <div className="px-6 py-6">
              <Alert className="border-warning-border bg-warning-bg text-warning-fg">
                <AlertTriangle className="h-4 w-4" />
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            </div>
          </PageSectionCard>
        </Main>
      </>
    );
  }

  return (
    <>
      <Header breadcrumbs={[{ label: "管理", href: "/skills" }, { label: "IM 助手配置" }]} />
      <Main className="space-y-6">
        <Alert className="border-warning-border bg-warning-bg text-warning-fg">
          <AlertTriangle className="h-4 w-4" />
          <AlertDescription>
            IM 助手配置保存后会影响助手容器的运行配置。请确认当前操作已获授权。
          </AlertDescription>
        </Alert>
        <section className="rounded-lg border border-border bg-card px-6 py-6">
          <div className="grid gap-5 lg:grid-cols-[1.15fr_0.85fr] lg:items-end">
            <div className="space-y-4">
              <Badge variant="outline" className="bg-card">IM 助手</Badge>
              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">IM 助手配置</h1>
                <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                  统一查看助手容器状态、环境变量与 Agent 配置文本，保持现有保存与重启行为。
                </p>
              </div>
              <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                <Badge variant="secondary" className="bg-card">容器 {status?.container_name || "未读取"}</Badge>
                <Badge variant={status?.running ? "success" : "secondary"} className="bg-card">
                  {status?.running ? "运行中" : "已停止"}
                </Badge>
                <Badge variant="secondary" className="bg-card">环境变量 {envData.length} 项</Badge>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-lg border border-border-faint bg-card px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">容器状态</div>
                <div className="mt-2 text-lg font-semibold tracking-tight text-foreground">{status?.running ? "正常运行" : "等待启动"}</div>
                <div className="mt-1 text-xs text-muted-foreground">可直接应用并重启配置。</div>
              </div>
              <div className="rounded-lg border border-border-faint bg-card px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">环境变量</div>
                <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{envData.length}</div>
                <div className="mt-1 text-xs text-muted-foreground">支持逐项内联编辑与保存。</div>
              </div>
              <div className="rounded-lg border border-success-border bg-success-bg px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">配置方式</div>
                <div className="mt-2 text-lg font-semibold tracking-tight text-foreground">文本直改</div>
                <div className="mt-1 text-xs text-muted-foreground">Agent Markdown 与 MCP YAML 分区管理。</div>
              </div>
            </div>
          </div>
        </section>

        <Card className="gap-0 overflow-hidden">
          <CardHeader className="flex-row items-center justify-between border-b border-border-faint bg-secondary">
            <CardTitle className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4" />
              容器状态
            </CardTitle>
            <Button onClick={() => void handleReload()}>
              <RefreshCcw className="mr-2 h-4 w-4" />
              应用并重启
            </Button>
          </CardHeader>
          <CardContent className="pt-6">
            {loading ? (
              <Skeleton className="h-8 w-full" />
            ) : status ? (
              <div className="flex flex-wrap gap-6 items-center">
                <span>
                  容器：
                  <span className="font-semibold">{status.container_name}</span>
                </span>
                {status.running ? <Badge variant="success">运行中</Badge> : <Badge variant="destructive">已停止</Badge>}
                {status.started_at ? <span className="text-muted-foreground">启动时间：{status.started_at}</span> : null}
              </div>
            ) : null}
          </CardContent>
        </Card>

        <Card className="gap-0 overflow-hidden">
          <CardHeader className="border-b border-border-faint bg-secondary">
            <CardTitle>环境变量</CardTitle>
          </CardHeader>
          <CardContent className="pt-6">
            {loading ? (
              <div className="space-y-2">
                <Skeleton className="h-8 w-full" />
                <Skeleton className="h-8 w-full" />
                <Skeleton className="h-8 w-full" />
              </div>
            ) : (
              <Table className="text-sm">
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-[260px]">变量名</TableHead>
                    <TableHead>值</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {envData.length === 0 ? (
                    <TableRow>
                      <TableCell colSpan={2} className="text-center text-muted-foreground">
                        暂无环境变量
                      </TableCell>
                    </TableRow>
                  ) : (
                    envData.map((row) => {
                      const editing = editingEnv[row.key];
                      return (
                        <TableRow key={row.key}>
                          <TableCell>{row.key}</TableCell>
                          <TableCell>
                            {row.value === "***" ? (
                              <span className="text-muted-foreground">***</span>
                            ) : editing !== undefined ? (
                              <div className="flex gap-2 items-center">
                                <Input
                                  className="w-[300px] h-8"
                                  value={editing}
                                  onChange={(e) =>
                                    setEditingEnv((prev) => ({
                                      ...prev,
                                      [row.key]: e.target.value,
                                    }))
                                  }
                                />
                                <Button size="sm" onClick={() => void handleSaveEnv(row.key)}>保存</Button>
                                <Button
                                  size="sm"
                                  variant="outline"
                                  onClick={() =>
                                    setEditingEnv((prev) => {
                                      const next = { ...prev };
                                      delete next[row.key];
                                      return next;
                                    })
                                  }
                                >
                                  取消
                                </Button>
                              </div>
                            ) : (
                              <div className="flex gap-2 items-center">
                                <span>{row.value}</span>
                                <Button
                                  size="sm"
                                  variant="outline"
                                  onClick={() =>
                                    setEditingEnv((prev) => ({
                                      ...prev,
                                      [row.key]: row.value,
                                    }))
                                  }
                                >
                                  编辑
                                </Button>
                              </div>
                            )}
                          </TableCell>
                        </TableRow>
                      );
                    })
                  )}
                </TableBody>
              </Table>
            )}
          </CardContent>
        </Card>

        <Card className="gap-0 overflow-hidden">
          <CardHeader className="flex-row items-center justify-between border-b border-border-faint bg-secondary">
            <CardTitle className="flex items-center gap-2">
              <Bot className="h-4 w-4" />
              Agent 配置 (agents/main.md)
            </CardTitle>
            <Button onClick={() => void handleSaveAgent()}>保存</Button>
          </CardHeader>
          <CardContent className="pt-6">
            {loading ? (
              <Skeleton className="h-[384px] w-full" />
            ) : (
              <Textarea
                rows={16}
                value={agentMd}
                onChange={(e) => setAgentMd(e.target.value)}
                className="font-mono"
              />
            )}
          </CardContent>
        </Card>

        {config?.mcp_servers_yaml ? (
          <Card className="gap-0 overflow-hidden">
            <CardHeader className="border-b border-border-faint bg-secondary">
              <CardTitle>MCP 服务配置 (只读)</CardTitle>
            </CardHeader>
            <CardContent className="pt-6">
              <pre className="m-0 whitespace-pre-wrap">{config.mcp_servers_yaml}</pre>
            </CardContent>
          </Card>
        ) : null}
      </Main>
    </>
  );
}
