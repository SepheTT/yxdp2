import React, { type ReactNode } from 'react';
import type { PublicationIssue } from '@/lib/publication-notice';
export function reviewText(text: string): string {
  const labels:Record<string,string>={complete:'完整',partial:'部分',unsupported:'缺少支持',conflict:'与原文矛盾',unknown:'未核实',within_source_scope:'限于本次资料',overreaches_source_scope:'超出资料支持范围',not_applicable:'不适用',not_answered:'尚未回答'};
  if(labels[text])return labels[text];
  return text.replace(/workset/gi, '本次已读取资料').replace(/evidence[_ ]pool/gi, '证据范围').replace(/segment-(\d+)/g, '第 $1 段');
}
export function VerificationStatus({outcome, issues=[], label, children}:{outcome?:string;issues?:PublicationIssue[];label?:string;children?:ReactNode}) {
  const count=new Set(issues.map((issue,i)=>issue.segment_id || `overall-${i}`)).size;
  const status=label || (outcome==='published_with_notice' ? `部分内容未核实${count ? `（${count} 处）` : ''}，请核对原文` : outcome==='verified' ? '回答与所引原文已核对' : outcome==='withheld' ? '回答未通过原文核对，内容未发布' : '尚未确认全部内容都有原文支持，请核对原文');
  return <p className="text-sm text-muted-foreground" data-testid="verification-status">{status}{children}</p>;
}
export function EnhancedVerificationStatus({verification}:{verification?: string}) {
  return <p className="text-xs text-muted-foreground">增强核验 · {verification === 'performed' ? '已做额外内容核查，具体核实范围见回答标记' : verification === 'incomplete' ? '额外内容核查未完成，请核对原文' : '尚未确认额外内容核查是否完成，请核对原文'}</p>;
}
export function VerificationDetails({children}:{children:ReactNode}) {
  return <details data-testid="verification-details" className="text-sm text-muted-foreground"><summary className="cursor-pointer">核验详情</summary><div className="mt-3 space-y-3">{children}</div></details>;
}
export function PublicationNotice({outcome,issues=[]}:{outcome?:string;issues?:PublicationIssue[]}) {
  if(outcome!=='published_with_notice')return null;
  return <div className="rounded border border-amber-400 p-3 text-amber-950">
    <p className="font-semibold">部分内容未经核实</p>
    <ul className="list-disc pl-5">{issues.map((issue,i)=><li key={i}>{issue.segment_id?`第 ${issue.segment_id.replace('segment-','')} 段`:'整体'}：{issue.verdict==='conflict'?'与原文矛盾，未显示：':''}{reviewText(issue.reason)}；{reviewText(issue.missing_evidence || '')}</li>)}</ul>
  </div>;
}
export function SegmentPublicationNotice({segmentId,issues=[]}:{segmentId:string;issues?:PublicationIssue[]}) {
  const local=issues.filter(issue=>issue.segment_id===segmentId&&issue.verdict!=='conflict');
  if(!local.length)return null;
  return <details data-segment-notice={segmentId} className="mt-1 text-xs text-amber-800">
    <summary className="inline cursor-pointer rounded border border-amber-400 px-1" title={local.map(issue=>reviewText(issue.reason)).join('；')}>未核实</summary>
    <div>{local.map((issue,i)=><p key={i}>{reviewText(issue.reason)}{issue.missing_evidence ? `；需补充：${reviewText(issue.missing_evidence)}` : ''}</p>)}</div>
  </details>;
}
