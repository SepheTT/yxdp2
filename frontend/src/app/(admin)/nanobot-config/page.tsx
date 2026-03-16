"use client";

import { useEffect, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { toast } from "sonner";
import { AlertTriangle } from "lucide-react";
import {
  NanobotConfig,
  NanobotStatus,
  getNanobotConfig,
  getNanobotStatus,
  updateNanobotEnv,
  updateNanobotAgent,
  reloadNanobotConfig,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";

export default function NanobotConfigPage(): JSX.Element {
  const [status, setStatus] = useState<NanobotStatus | null>(null);
  const [config, setConfig] = useState<NanobotConfig | null>(null);
  const [agentMd, setAgentMd] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editingEnv, setEditingEnv] = useState<Record<string, string>>({});

  const adminToken =
    typeof window !== "undefined"
      ? localStorage.getItem("admin_token") || ""
      : "";

  useEffect(() => {
    void loadAll();
  }, []);

  async function loadAll() {
    setLoading(true);
    setError(null);
    try {
      const [s, c] = await Promise.all([
        getNanobotStatus(adminToken),
        getNanobotConfig(adminToken),
      ]);
      setStatus(s);
      setConfig(c);
      setAgentMd(c.agent_md);
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "unknown error";
      setError(`IM 助手功能不可用：${msg}。如需排查请查看后端日志。`);
    } finally {
      setLoading(false);
    }
  }

  async function handleReload() {
    try {
      await reloadNanobotConfig(adminToken);
      toast.success("配置已应用，容器重启中...");
      setTimeout(() => void loadAll(), 3000);
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "unknown error";
      toast.error(`重启失败：${msg}`);
    }
  }

  async function handleSaveEnv(key: string) {
    const value = editingEnv[key];
    if (value === undefined) return;
    try {
      await updateNanobotEnv(adminToken, key, value);
      toast.success(`${key} 已更新`);
      setEditingEnv((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      void loadAll();
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "unknown error";
      toast.error(`更新失败：${msg}`);
    }
  }

  async function handleSaveAgent() {
    try {
      await updateNanobotAgent(adminToken, agentMd);
      toast.success("Agent 配置已保存");
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "unknown error";
      toast.error(`保存失败：${msg}`);
    }
  }

  if (error) {
    return (
      <>
        <Header
          breadcrumbs={[
            { label: "管理", href: "/skills" },
            { label: "IM 助手配置" },
          ]}
        />
        <Main>
          <Alert className="border-amber-200 bg-amber-50 text-amber-800">
            <AlertTriangle className="h-4 w-4" />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        </Main>
      </>
    );
  }

  const envData = config
    ? Object.entries(config.env_vars).map(([key, value]) => ({ key, value }))
    : [];

  return (
    <>
      <Header
        breadcrumbs={[
          { label: "管理", href: "/skills" },
          { label: "IM 助手配置" },
        ]}
      />
      <Main>
        <div className="flex flex-col gap-6">
          {/* Card 1: Container Status */}
          <Card>
            <CardHeader className="flex-row items-center justify-between">
              <CardTitle>容器状态</CardTitle>
              <Button onClick={() => void handleReload()}>应用并重启</Button>
            </CardHeader>
            <CardContent>
              {loading ? (
                <Skeleton className="h-8 w-full" />
              ) : (
                status && (
                  <div className="flex gap-6 items-center">
                    <span>
                      容器：
                      <span className="font-semibold">
                        {status.container_name}
                      </span>
                    </span>
                    {status.running ? (
                      <Badge
                        variant="secondary"
                        className="bg-green-100 text-green-700"
                      >
                        运行中
                      </Badge>
                    ) : (
                      <Badge variant="destructive">已停止</Badge>
                    )}
                    {status.started_at && (
                      <span className="text-muted-foreground">
                        启动时间：{status.started_at}
                      </span>
                    )}
                  </div>
                )
              )}
            </CardContent>
          </Card>

          {/* Card 2: Environment Variables */}
          <Card>
            <CardHeader>
              <CardTitle>环境变量</CardTitle>
            </CardHeader>
            <CardContent>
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
                        <TableCell
                          colSpan={2}
                          className="text-center text-muted-foreground"
                        >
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
                                <span className="text-muted-foreground">
                                  ***
                                </span>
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
                                  <Button
                                    size="sm"
                                    onClick={() =>
                                      void handleSaveEnv(row.key)
                                    }
                                  >
                                    保存
                                  </Button>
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

          {/* Card 3: Agent Config */}
          <Card>
            <CardHeader className="flex-row items-center justify-between">
              <CardTitle>Agent 配置 (agents/main.md)</CardTitle>
              <Button onClick={() => void handleSaveAgent()}>保存</Button>
            </CardHeader>
            <CardContent>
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

          {/* Card 4: MCP Servers (read-only) */}
          {config?.mcp_servers_yaml && (
            <Card>
              <CardHeader>
                <CardTitle>MCP 服务配置 (只读)</CardTitle>
              </CardHeader>
              <CardContent>
                <pre className="m-0 whitespace-pre-wrap">
                  {config.mcp_servers_yaml}
                </pre>
              </CardContent>
            </Card>
          )}
        </div>
      </Main>
    </>
  );
}
