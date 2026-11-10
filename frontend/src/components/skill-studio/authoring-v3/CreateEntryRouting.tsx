"use client";

import { useEffect, useState, type ReactNode } from "react";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { getAuthoringBridgeAvailability } from "@/lib/api";

export type CreationProcessing = "encounter" | "table" | "material";
type Availability = "loading" | "approved" | "unapproved" | "error";

/** Route before mounting either questionnaire or Bridge, including saved v3 drafts. */
export function CreateEntryRouting({ existingDraft, recordSelected, returnTo, onChoose, children }: {
  existingDraft: boolean;
  recordSelected: boolean;
  returnTo: string;
  onChoose: (processing: CreationProcessing, useQuestions: boolean) => void;
  children: ReactNode;
}) {
  const [availability, setAvailability] = useState<Availability>("loading");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let alive = true;
    setAvailability("loading");
    void getAuthoringBridgeAvailability().then(result => {
      if (alive) setAvailability(result.available ? "approved" : "unapproved");
    }).catch(() => { if (alive) setAvailability("error"); });
    return () => { alive = false; };
  }, [attempt]);

  if ((existingDraft || recordSelected) && availability === "approved") return <>{children}</>;
  const legacyHref = `/skill-studio/create?${new URLSearchParams({ creation: "legacy", returnTo })}`;
  const retry = <Button variant="outline" onClick={() => setAttempt(value => value + 1)}>重新查看</Button>;
  return <><Header breadcrumbs={[{ label: "能力", href: returnTo }, { label: existingDraft ? "继续填写" : "创建能力" }]} />
    <Main className="space-y-4"><Card><CardHeader><CardTitle className="text-base">
      {existingDraft ? "继续填写草稿" : "你想让它做什么？"}
    </CardTitle></CardHeader><CardContent className="space-y-4">
      {existingDraft || recordSelected ? <>
        {availability === "loading" ? <p role="status">正在查看当前系统可用的创建方式…</p> : <>
          <p role="alert">{availability === "unapproved"
            ? "当前系统暂未开放这种创建方式，草稿已保留；可以用原来的方式新建。"
            : "暂时无法确认当前系统是否已开放这种创建方式。草稿已保留，请重新查看，也可以用原来的方式新建。"}</p>
          <div className="flex flex-wrap gap-2"><Button asChild><a href={legacyHref}>用原来的方式新建</a></Button>{retry}</div>
        </>}
      </> : <>
        <p className="text-sm text-muted-foreground">按以后要处理的材料选择；接下来再写具体要求。</p>
        <div className="grid gap-3 md:grid-cols-3">
          <Button variant="outline" className="h-auto whitespace-normal py-4" disabled={availability === "loading"}
            onClick={() => onChoose("encounter", availability === "approved")}>逐条检查病历</Button>
          <Button variant="outline" className="h-auto whitespace-normal py-4" onClick={() => onChoose("table", false)}>逐行检查表格</Button>
          <Button variant="outline" className="h-auto whitespace-normal py-4" onClick={() => onChoose("material", false)}>问答或处理资料/文档</Button>
        </div>
        {availability === "loading" && <p role="status" className="text-sm">正在查看病历检查可用的创建方式…</p>}
        {availability === "unapproved" && <p role="status" className="text-sm text-muted-foreground">当前系统暂未开放新的病历逐条检查创建方式，三类工作都可以用原来的方式新建。</p>}
        {availability === "error" && <div role="status" className="space-y-2"><p className="text-sm">暂时无法确认新的创建方式是否可用。现在选择任一类型，都会使用原来的方式。</p>{retry}</div>}
      </>}
      <Button variant="ghost" asChild><a href={returnTo}>返回</a></Button>
    </CardContent></Card></Main></>;
}
