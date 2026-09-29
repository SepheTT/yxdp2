import type { PublicationIssue } from '@/lib/publication-notice';
export function PublicationNotice({outcome,issues=[]}:{outcome?:string;issues?:PublicationIssue[]}) {
  if(outcome!=='published_with_notice')return null;
  return <div role="alert" className="rounded border-2 border-amber-500 bg-amber-50 p-3 text-amber-950">
    <p className="font-semibold">部分内容未经核实</p>
    <ul className="list-disc pl-5">{issues.map((issue,i)=><li key={i}>{issue.segment_id?`第 ${issue.segment_id.replace('segment-','')} 段`:'整体'}：{issue.verdict==='conflict'?'与原文矛盾，未显示：':''}{issue.reason}；{issue.missing_evidence}</li>)}</ul>
  </div>;
}
export function SegmentPublicationNotice({segmentId,issues=[]}:{segmentId:string;issues?:PublicationIssue[]}) {
  const local=issues.filter(issue=>issue.segment_id===segmentId&&issue.verdict!=='conflict');
  if(!local.length)return null;
  return <aside data-segment-notice={segmentId} className="mt-1 border-l-4 border-amber-500 pl-3 text-sm font-medium text-amber-800">
    {local.map((issue,i)=><p key={i}>未经核实：{issue.reason}</p>)}
  </aside>;
}
