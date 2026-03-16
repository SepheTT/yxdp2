"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { toast } from "sonner";
import { Loader2 } from "lucide-react";
import { AuditItem, RunStatus, SkillItem, listAudits, listSkills } from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";

const STATUS_BADGE: Record<string, string> = {
  queued: "",
  running: "bg-blue-100 text-blue-700",
  success: "bg-green-100 text-green-700",
  failed: "",
  blocked: "bg-amber-100 text-amber-700",
};

function StatusBadge({ value }: { value: string }) {
  if (value === "failed") {
    return <Badge variant="destructive">{value}</Badge>;
  }
  const extra = STATUS_BADGE[value] ?? "";
  return (
    <Badge variant="secondary" className={extra}>
      {value}
    </Badge>
  );
}

const ALL_SENTINEL = "__all__";

export default function AuditsPage(): JSX.Element {
  const [items, setItems] = useState<AuditItem[]>([]);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState<RunStatus | "">("");
  const [skillId, setSkillId] = useState<string>("");
  const [dateFrom, setDateFrom] = useState<string>("");
  const [dateTo, setDateTo] = useState<string>("");

  useEffect(() => {
    void Promise.all([loadSkills(), loadAudits()]);
  }, []);

  async function loadSkills(): Promise<void> {
    try {
      const result = await listSkills();
      setSkills(result);
    } catch (error) {
      toast.error(
        error instanceof Error
          ? `加载 Skill 失败: ${error.message}`
          : "加载 Skill 失败"
      );
    }
  }

  async function loadAudits(): Promise<void> {
    setLoading(true);
    try {
      const result = await listAudits({
        status,
        skill_id: skillId || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
      });
      setItems(result);
    } catch (error) {
      toast.error(
        error instanceof Error
          ? `加载审计失败: ${error.message}`
          : "加载审计失败"
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <>
      <Header
        breadcrumbs={[
          { label: "管理", href: "/skills" },
          { label: "运行审计" },
        ]}
      />
      <Main>
        <Card>
          <CardHeader>
            <CardTitle>运行审计（Audit &amp; Trace）</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="flex flex-wrap gap-3 mb-4">
              <Select
                value={status || ALL_SENTINEL}
                onValueChange={(v) =>
                  setStatus(
                    v === ALL_SENTINEL ? "" : (v as RunStatus)
                  )
                }
              >
                <SelectTrigger className="w-[160px]">
                  <SelectValue placeholder="状态" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL_SENTINEL}>全部</SelectItem>
                  <SelectItem value="queued">queued</SelectItem>
                  <SelectItem value="running">running</SelectItem>
                  <SelectItem value="success">success</SelectItem>
                  <SelectItem value="failed">failed</SelectItem>
                  <SelectItem value="blocked">blocked</SelectItem>
                </SelectContent>
              </Select>

              <Select
                value={skillId || ALL_SENTINEL}
                onValueChange={(v) =>
                  setSkillId(v === ALL_SENTINEL ? "" : v)
                }
              >
                <SelectTrigger className="w-[340px]">
                  <SelectValue placeholder="Skill（可选）" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL_SENTINEL}>全部</SelectItem>
                  {skills.map((item) => (
                    <SelectItem key={item.skill_id} value={item.skill_id}>
                      {item.skill_name} ({item.skill_code})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>

              <Input
                type="date"
                className="w-[170px]"
                value={dateFrom}
                onChange={(e) => setDateFrom(e.target.value)}
              />
              <Input
                type="date"
                className="w-[170px]"
                value={dateTo}
                onChange={(e) => setDateTo(e.target.value)}
              />

              <Button
                disabled={loading}
                onClick={() => void loadAudits()}
              >
                {loading && (
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                )}
                查询
              </Button>
              <Button
                variant="outline"
                onClick={() => {
                  setStatus("");
                  setSkillId("");
                  setDateFrom("");
                  setDateTo("");
                  void loadAudits();
                }}
              >
                重置
              </Button>
            </div>

            <p className="text-sm text-muted-foreground mt-0 mb-4">
              Phase 1
              审计视图：用于核对运行状态、证据链接率、模型与提示词哈希，支持问题追踪与回放定位。
            </p>

            <div className="overflow-x-auto">
              <Table className="min-w-[2450px]">
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-[280px]">Run ID</TableHead>
                    <TableHead className="w-[280px]">Case ID</TableHead>
                    <TableHead className="w-[120px]">状态</TableHead>
                    <TableHead className="w-[170px]">模型</TableHead>
                    <TableHead className="w-[260px]">
                      Skill Version
                    </TableHead>
                    <TableHead className="w-[190px]">KB 快照</TableHead>
                    <TableHead className="w-[100px]">Findings</TableHead>
                    <TableHead className="w-[120px]">证据链接率</TableHead>
                    <TableHead className="w-[110px]">Insufficient</TableHead>
                    <TableHead className="w-[220px]">Trace ID</TableHead>
                    <TableHead className="w-[260px]">Prompt Hash</TableHead>
                    <TableHead className="w-[220px]">开始时间</TableHead>
                    <TableHead className="w-[220px]">结束时间</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {items.length === 0 ? (
                    <TableRow>
                      <TableCell
                        colSpan={13}
                        className="text-center text-muted-foreground"
                      >
                        暂无审计记录
                      </TableCell>
                    </TableRow>
                  ) : (
                    items.map((row) => (
                      <TableRow key={row.run_id}>
                        <TableCell>{row.run_id}</TableCell>
                        <TableCell>{row.case_id}</TableCell>
                        <TableCell>
                          <StatusBadge value={row.status} />
                        </TableCell>
                        <TableCell>{row.model_name}</TableCell>
                        <TableCell>
                          {Array.isArray(row.skill_version)
                            ? row.skill_version.join(", ")
                            : "-"}
                        </TableCell>
                        <TableCell>{row.kb_snapshot_id}</TableCell>
                        <TableCell>{row.finding_count}</TableCell>
                        <TableCell>
                          {row.evidence_link_rate === undefined ||
                          row.evidence_link_rate === null
                            ? "-"
                            : row.evidence_link_rate.toFixed(2)}
                        </TableCell>
                        <TableCell>
                          {row.insufficient_judgement_count}
                        </TableCell>
                        <TableCell>{row.retrieval_trace_id}</TableCell>
                        <TableCell>
                          {row.prompt_hash
                            ? `${row.prompt_hash.slice(0, 18)}...`
                            : "-"}
                        </TableCell>
                        <TableCell>{row.started_at}</TableCell>
                        <TableCell>{row.ended_at}</TableCell>
                      </TableRow>
                    ))
                  )}
                </TableBody>
              </Table>
            </div>
          </CardContent>
        </Card>
      </Main>
    </>
  );
}
