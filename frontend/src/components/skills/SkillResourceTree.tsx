"use client";

import Link from "next/link";
import { FileText, Folder } from "lucide-react";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/shared/EmptyState";
import type { SkillResourceItem, SkillResourcesResponse } from "@/lib/api";

const FILE_SOURCE_LABELS: Record<string, string> = {
  exact_snapshot: "继承自原版本快照", exact_version_bundle: "继承自原版本目录",
  library_file: "已从上传资料复制到能力目录", candidate_text: "本次文字修订",
  host_generated: "平台生成", content_release_bundle: "从内容发布包导入",
};
const INDEX_LABELS: Record<string, string> = {
  success: "成功", queued: "排队中", running: "索引中", pending: "待索引", failed: "失败",
};

type FileNode = { name: string; path: string; item?: SkillResourceItem; children: FileNode[] };

function fileTree(items: SkillResourceItem[]): FileNode[] {
  const roots: FileNode[] = [];
  for (const item of items) {
    const parts = String(item.path || item.filename || "未命名文件").split('/').filter(Boolean);
    let children = roots;
    parts.forEach((name, index) => {
      let node = children.find(child => child.name === name);
      if (!node) {
        node = { name, path: parts.slice(0, index + 1).join('/'), children: [] };
        children.push(node);
      }
      if (index === parts.length - 1) node.item = item;
      children = node.children;
    });
  }
  return roots;
}

function FileRow({ item, name, onOpenFile }: { item: SkillResourceItem; name: string; onOpenFile: (item: SkillResourceItem) => void }) {
  return <div className="flex min-w-0 items-center gap-3 py-2">
    <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
    <div className="min-w-0 flex-1"><p className="break-all text-sm" title={String(item.path)}>{name}</p>
      <p className="text-xs text-muted-foreground">{Number(item.size_bytes || 0).toLocaleString()} 字节</p>
      {item.source_kind && FILE_SOURCE_LABELS[item.source_kind] && <p className="text-xs text-muted-foreground">{FILE_SOURCE_LABELS[item.source_kind]}</p>}
      {item.sha256 && <details className="text-xs text-muted-foreground"><summary className="cursor-pointer">文件校验信息</summary><p className="break-all font-mono">SHA-256: {item.sha256}</p></details>}
    </div>
    {typeof item.content === 'string' ? <Button size="sm" variant="ghost" onClick={() => onOpenFile(item)}>查看</Button> : <span className="text-xs text-muted-foreground">仅文件信息</span>}
  </div>;
}

function Directory({ nodes, onOpenFile }: { nodes: FileNode[]; onOpenFile: (item: SkillResourceItem) => void }) {
  return <>{nodes.map(node => <li key={node.path}>
    {node.item ? <FileRow item={node.item} name={node.name} onOpenFile={onOpenFile} /> : <details open>
      <summary className="cursor-pointer py-2 text-sm">{node.name}/</summary>
      <ul className="ml-2 border-l border-faint pl-5"><Directory nodes={node.children} onOpenFile={onOpenFile} /></ul>
    </details>}
  </li>)}</>;
}

function ResourceRow({ kind, item }: { kind: string; item: SkillResourceItem }) {
  if ([item.actions?.read, item.actions?.preview].some(action => action?.reason_code === 'permission_denied')) {
    return <p className="py-2 text-sm text-muted-foreground">无权查看</p>;
  }
  const readable = item.actions?.read?.state === 'ready';
  const title = String(item.title || item.rule_name || item.rule_code || '未命名资源');
  return <div className="flex min-w-0 items-center gap-3 py-2">
    <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
    <div className="min-w-0 flex-1"><p className="break-all text-sm">{title}</p>
      {kind === 'kb_document' ? <p className="text-xs text-muted-foreground">索引：{INDEX_LABELS[String(item.index_status)] || String(item.index_status || '未知')} · {readable ? '可读' : '不可读'}{item.enabled === false ? ' · 已停用' : ''}</p>
        : <p className="text-xs text-muted-foreground">{kind === 'rule_asset' ? `状态：${item.status === 'published' ? '已发布' : String(item.status || '未知')} · ` : ''}{readable ? '可读' : '不可读'}</p>}
    </div>
    {item.file_id && item.actions?.preview?.state === 'ready' ? <Button asChild size="sm" variant="ghost"><Link href={`/library?file_id=${encodeURIComponent(String(item.file_id))}`}>查看资料</Link></Button> : null}
  </div>;
}

export function SkillResourceTree({ skillName, versionLabel, resources, onOpenFile }: {
  skillName: string; versionLabel: string; resources: SkillResourcesResponse; onOpenFile: (item: SkillResourceItem) => void;
}) {
  const files = resources.groups.find(group => group.kind === 'package_file');
  const packageItems = files?.items || [];
  const scripts = packageItems.filter(item => String(item.path).startsWith('scripts/'));
  const samples = packageItems.filter(item => /^(assets|examples)\//.test(String(item.path)));
  const groups = [
    { kind: 'package_file', label: '文件包目录', items: packageItems, message: files?.message },
    ...[['kb_document', '绑定资料'], ['sample_file', '样例文件'], ['script', '脚本'], ['data_table', '数据表'], ['rule_asset', '规则资产'], ['attached_file', '随附资料']].map(([kind, label]) => {
      const group = resources.groups.find(value => value.kind === kind);
      return { kind, label, items: kind === 'script' ? scripts : kind === 'sample_file' ? [...(group?.items || []), ...samples] : group?.items || [], message: group?.message };
    }),
  ].filter(group => group.kind !== 'attached_file' || group.items.length > 0);
  return <ul aria-label="能力资源目录" className="min-w-0 rounded-md border p-3"><li>
    <details open><summary className="cursor-pointer break-words py-2 text-sm font-medium">{skillName} / {versionLabel}</summary>
      <ul className="ml-2 space-y-1 border-l border-faint pl-5">{groups.map(group => <li key={group.kind}>
        <details open={group.kind === 'package_file' || group.kind === 'kb_document' || group.items.length > 0}>
          <summary className="cursor-pointer py-2 text-sm font-medium"><Folder className="mr-2 inline h-4 w-4 text-muted-foreground" />{group.label}（{group.items.length}）</summary>
          {group.message && <p className="py-1 text-xs text-muted-foreground">{group.message}</p>}
          {group.kind === 'package_file' && group.items.length === 0 ? <EmptyState title="暂时没有可查看的文件" description="该版本未保存目录，或当前账号无法读取。可由创建者进入专业编辑查看配置。" />
            : <ul className="ml-2 border-l border-faint pl-5">{group.kind === 'package_file' ? <Directory nodes={fileTree(group.items)} onOpenFile={onOpenFile} /> : group.items.map((item, index) => <li key={item.resource_id || index}>
              {group.kind === 'script' ? <FileRow item={item} name={String(item.path)} onOpenFile={onOpenFile} /> : item.path ? <p className="py-2 text-sm text-muted-foreground">{String(item.path)} · 见文件包目录</p> : <ResourceRow kind={group.kind} item={item} />}
            </li>)}</ul>}
        </details>
      </li>)}</ul>
    </details>
  </li></ul>;
}
