"use client";
import { localTime } from "@/lib/local-time";
import {citationLocationLabel} from "@/lib/patient-record-location";
import {PublicationNotice, SegmentPublicationNotice, VerificationStatus, VerificationDetails, reviewText} from "./PublicationNotice";
import {MarkdownRenderer} from "./MarkdownRenderer";
import type { PatientRecordResult, PatientRecordSource } from '@/lib/patient-record-chat';
export function PatientRecordAnswer({result,onPage}:{result:PatientRecordResult;onPage:(source:PatientRecordSource)=>void}) {
  const checklist=result.checklist;
  const gaps=[...new Map((result.gaps||[]).map(gap=>[JSON.stringify([gap.reason,gap.term,gap.page_no]),gap])).values()];
  const issues=result.publication_issues?.map(issue=>issue.verdict==='conflict'?{...issue,verdict:'unknown' as const,reason:`与原文矛盾：${issue.reason}`}:issue);
  const reviewLabels={partial:'部分内容未经核实',not_performed:'未独立语义核查',passed:'语义核验通过',revised:'修订后核验通过',rejected:'语义核验未通过',revision_failed:'修订失败',error:'语义核验未完成'};
  const statusLabels:Record<string,string>={passed:'回答与所引原文已核对',revised:'回答与所引原文已核对',partial:'部分内容未核实，请核对原文',rejected:'回答未通过原文核对，请核对原文',revision_failed:'回答修改未完成，内容未核实，请核对原文',error:'内容核查未完成，请核对原文'};
  const roleLabels:Record<string,string>={answerability:'能否作答判断',generation:'候选生成',semantic_review:'独立语义核验',revision:'修订',semantic_recheck:'重新核验'};
  const citations=new Map((result.citations||[]).map(source=>[source.citation,source]));
  const seenNotices=new Set<string>();
  const pages=new Set<number>();
  const segments=result.answer_segments?.map(segment=>{
    const notices:string[]=[];
    let repeated=false;
    for(const notice of segment.handwriting_notices||[]){
      if(notice==='含手写，见上'){repeated=true;continue;}
      if(seenNotices.has(notice)){repeated=true;continue;}
      seenNotices.add(notice);notices.push(notice);
      const page=notice.match(/第\s*(\d+)\s*页/);
      if(page)pages.add(Number(page[1]));
    }
    if(repeated)notices.push('含手写，见上');
    return {...segment,handwriting_notices:notices};
  });
  const pageText=[...pages].sort((a,b)=>a-b).map(page=>`第 ${page} 页`).join('、');
  const handwritingSummary=result.handwriting_summary||(seenNotices.size?
    `本答案引用的原文中有 ${seenNotices.size} 处未识别的手写内容${pageText?`（${pageText}）`:''}，请核对原页`:'');
  // Keep single-line breaks (e.g. "（1）意识障碍" rows) as Markdown hard breaks instead of
  // pre-wrap, which doubled the spacing of already-rendered block elements.
  const renderBody=(text:string)=><MarkdownRenderer content={text.replace(/([^\n])\n(?!\n)/g,'$1  \n')}
    className="prose prose-sm max-w-none break-words dark:prose-invert [&_table]:block [&_table]:overflow-x-auto"
    citationIds={[...citations.keys()]} onCitationClick={id=>{const source=citations.get(id);if(source)onPage(source);}}/>;
  const renderFacts=(facts:NonNullable<PatientRecordResult['facts']>)=>facts.map(fact=>{
    const seen=new Set<string>();
    const locations=(fact.occurrences||[{ids:[fact.id],sources:fact.sources}]).flatMap(o=>{
      const documented=o.sources.filter(s=>s.record_document_id);
      return documented.length?documented:o.sources.slice(0,1);
    }).filter(s=>{
      const key=`${s.locator?.detail_id ?? s.locators?.map(l=>l.detail_id).join(',') ?? s.page_no}:${s.document_type||'病历文书'}`;
      if(seen.has(key))return false;seen.add(key);return true;
    });
    return <article key={fact.id} className="space-y-1 border-b pb-3">
      <p className="whitespace-pre-wrap">{fact.text}</p>
      {fact.occurrences&&fact.occurrences.length>1?<p>见于：{locations.map(s=>`${citationLocationLabel(s)} ${s.document_type||'病历文书'}`).join('；')}</p>:null}
      {fact.uncertainty?<p>原文冲突／疑似重复：{fact.uncertainty}</p>:null}
      {fact.notice?<p className="text-amber-700">{fact.notice}</p>:null}
      {fact.excerpts?.length?<details><summary className="cursor-pointer">原文摘录</summary>
        {fact.excerpts.map((excerpt,i)=><p key={i} className="whitespace-pre-wrap">{excerpt}</p>)}
      </details>:null}
      {fact.sources.map((source,i)=><button key={`${source.source_ref}-${i}`} className="mr-3 underline" onClick={()=>onPage(source)}>
        第 {result.upload_sequence ?? '—'} 版 · {citationLocationLabel(source)} · {source.locator || source.locators?.length ? "看原文" : "看原页"}
      </button>)}
    </article>;
  });
  return <section className="space-y-3 rounded border p-4" aria-label="病历问答答案">
    {result.facts_availability?.notice ? <p role="status">{result.facts_availability.notice}</p> : null}
    {result.status==='failed' && !result.answer_body && gaps.length ? <p role="alert">{reviewText(gaps[0].reason)}</p> : null}
    <VerificationStatus outcome={result.publication_outcome} issues={issues}
      label={result.publication_outcome==='published_with_notice'||result.publication_outcome==='unverified_with_notice'||result.publication_outcome==='withheld' ? undefined : statusLabels[result.semantic_review||'']}>
      {` · 第 ${result.upload_sequence ?? '—'} 版`}{result.source_metadata?.read_at?` · 读取于 ${localTime(result.source_metadata.read_at)}`:''}
    </VerificationStatus>
    {result.answer_body ? segments?.length ? segments.map(segment=><div key={segment.segment_id}>
      {renderBody(segment.text)}
      <SegmentPublicationNotice segmentId={segment.segment_id} issues={issues}/>
      {segment.handwriting_notices?.map((notice,i)=><p key={i} role="note" className="mt-1 border-l-4 border-amber-500 pl-3 text-sm text-amber-800">{notice}</p>)}
    </div>) : renderBody(result.answer_body) : null}
    {renderFacts(result.facts||[])}
    {result.background?.length?<details><summary className="cursor-pointer">背景</summary>{renderFacts(result.background)}</details>:null}
    {result.other_related?.length?<details><summary className="cursor-pointer">其他相关记载</summary>{renderFacts(result.other_related)}</details>:null}
    {!result.answer_body&&!result.facts?.length&&!['running','failed','cancelled'].includes(result.status || '')?<p>在本版已查范围内未找到足够的、已核实的信息。</p>:null}
    {(result.citations||[]).map(source=><details key={source.citation}>
      <summary className="cursor-pointer">[{source.citation}] {citationLocationLabel(source)} · {source.document_title||source.document_type||'病历文书'} · 原文</summary>
      <blockquote className="whitespace-pre-wrap border-l pl-3">{source.excerpt}</blockquote>
      {source.notice?<p className="text-amber-700">{source.notice}</p>:null}
      <button className="underline" onClick={()=>onPage(source)}>第 {result.upload_sequence ?? '—'} 版 · {citationLocationLabel(source)} · {source.locator || source.locators?.length ? "看原文" : "看原页"}</button>
    </details>)}
    <VerificationDetails>
      {result.publication_outcome==='unverified_with_notice'?<p>尚未确认全部内容都有原文支持，请对照原文与原页。</p>:null}
      {result.comparison?<p>对照测试模型：{result.model_name}</p>:null}
      <p>使用第 {result.upload_sequence ?? '—'} 版{result.uploaded_at?`，上传于 ${localTime(result.uploaded_at)}`:''}</p>
      {result.source_kind==="mda_medcase" ? <p>读取时间：{localTime(result.source_metadata?.read_at)}。{result.source_metadata?.notice}</p> : null}
      {result.status==='partial_minor'?<p>主要查找项已完成，部分次要范围未核实。</p>:null}
      {gaps.length?<div><p>本次有未完成或未核实的范围：</p><ul>{gaps.map((gap,i)=><li key={i}>{reviewText(gap.reason)}{gap.term?`：${gap.term}`:''}{gap.page_no?`（第 ${gap.page_no} 页）`:''}</li>)}</ul></div>:null}
      {result.engine==='source_qa'?<>
        <p>资料问答 · {result.model_name} · {reviewLabels[result.semantic_review||'not_performed']}</p>
        {result.revision_reason?<p>{reviewText(result.revision_reason)}</p>:null}
        <PublicationNotice outcome={result.publication_outcome} issues={issues}/>
        {handwritingSummary?<p>{handwritingSummary}</p>:null}
        {result.answerability_runtime_mode_source?<p>作答设置：{reviewText(result.answerability_runtime_mode_source)}</p>:null}
        {result.reviews?.map((review,i)=><p key={i}>第 {i+1} 次核验：来源支持 {reviewText(review.support_assessment)}；任务完整性 {reviewText(review.task_completeness)}；适用边界 {reviewText(review.applicability_boundary)}</p>)}
        {result.steps?.length?<ul>{result.steps.map((step,i)=><li key={i}>{roleLabels[step.role]||step.role} · {step.model} · 推理模式：{step.thinking==='disabled'?'关闭':step.thinking==='enabled'?'开启':'按模型配置'}{step.thinking_source?`（${reviewText(step.thinking_source)}）`:""} · {step.elapsed_seconds.toFixed(2)} 秒{step.error?` · ${reviewText(step.error)}`:''}</li>)}</ul>:null}
      </>:null}
      {checklist?<>
        <p>整理前已核验：分类 {checklist.counts.classification} 条，原文补充 {checklist.counts.original} 条，纠正 {checklist.counts.corrected} 条；另有 {gaps.length} 项未能核实。</p>
        <details><summary className="cursor-pointer">查找清单</summary>
          <p>追线索 {checklist.followup_rounds} 轮；覆盖跳过 {checklist.skipped.length} 行。</p>
          <ul>{checklist.terms.map((term,i)=><li key={i}>{term.term}（{term.origins.map(o=>o==='system'?'系统展开':o==='user'?'用户重点':'追线索').join('、')}）：命中 {term.hits} 处，读取 {term.read_refs.length} 个片段{term.reason?`；${reviewText(term.reason)}`:''}</li>)}</ul>
          {checklist.skipped.map((skip,i)=><p key={i}>第 {skip.page_no ?? '—'} 页 · 表格第 {(skip.row_no ?? Number(skip.key[3]))+1} 行：{reviewText(skip.reason)}</p>)}
        </details>
      </>:null}
      <p>{result.notice}</p>
    </VerificationDetails>
  </section>;
}
