export type PublicationIssue={segment_id:string|null;verdict:string;reason:string;missing_evidence:string};
export type PublicationOutcome='verified'|'published_with_notice'|'withheld';
export function publicationNoticeText(issues:PublicationIssue[]=[],segmentId?:string):string {
  const selected=issues.filter(issue=>segmentId===undefined||issue.segment_id===segmentId);
  if(!selected.length)return '';
  if(segmentId!==undefined)return selected.filter(issue=>issue.verdict==='unsupported'||issue.verdict==='unknown')
    .map(issue=>`\n\n【未经核实：${issue.reason}】`).join('');
  return '\n\n【部分内容未经核实】\n'+selected.map(issue=>`${issue.segment_id||'整体'}：${issue.verdict==='conflict'?'与原文矛盾，未显示：':''}${issue.reason}；${issue.missing_evidence}`).join('\n');
}
