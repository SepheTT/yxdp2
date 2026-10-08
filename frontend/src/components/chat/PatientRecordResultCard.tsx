"use client";
import {citationLocationLabel} from "@/lib/patient-record-location";
import type { PatientRecordResult, PatientRecordSource } from '../../lib/patient-record-chat';
export const RECORD_CATEGORIES:Record<string,string>={basic_info:'基本信息',diagnosis:'诊断',medication_order:'医嘱／用药',lab_result:'检验',exam_report:'检查报告',vital_sign:'生命体征',procedure:'手术／操作',billing:'费用'};
const FIELD_LABELS:Record<string,string>={name:'名称',value:'原值',date:'日期',code:'编码',category:'类别',assertion:'确定性',order_type:'医嘱类型',start_time:'开始时间',stop_time:'停止时间',dose:'剂量',unit:'单位',route:'途径',frequency:'频次',combination:'组合',result:'结果',reference_range:'参考范围',abnormal_flag:'异常标记',report_time:'报告时间',sampling_time:'采样时间',report_id:'报告号',findings:'所见',conclusion:'结论',time:'时间',details:'详情',quantity:'数量',unit_price:'单价',amount:'金额'};
const pageList=(pages?:number[])=>pages?.length?`第 ${pages.join('、')} 页`:'无';

export function PatientRecordResultCard({result,onRead,onPage,onNext}:{result:PatientRecordResult;
  onRead:(source:PatientRecordSource)=>void;onPage:(source:PatientRecordSource)=>void;onNext:()=>void}) {
  type Item=NonNullable<PatientRecordResult['items']>[number];
  const sourceButtons=(source:PatientRecordSource)=><span key={source.source_ref} className="flex gap-3 text-sm">
    <button type="button" className="underline" onClick={()=>onPage(source)}>{citationLocationLabel(source)} · {source.locator || source.locators?.length ? "看原文" : "看原页"}</button>
    <button type="button" className="underline" onClick={()=>onRead(source)}>读原文</button>
    {source.scan_origin?<span className="text-amber-700 dark:text-amber-300">扫描识别，关键内容请看原件</span>:null}
    {source.page_handwriting_signal?<span className="text-amber-700 dark:text-amber-300">本页疑似手写，关键内容请看原件</span>:null}
  </span>;
  const renderItem=(item:Item,index:number,read=false)=><div key={index} className={read?'space-y-2 py-2':'space-y-2 border-t pt-3'}>
    {item.fields?<dl>{Object.entries(item.fields).filter(([,v])=>v!=null).map(([k,v])=><div key={k}><dt className="inline font-medium">{FIELD_LABELS[k]||k}：</dt><dd className="inline whitespace-pre-wrap">{String(v)}</dd></div>)}</dl>:null}
    {!read&&item.quality?<p>质量：{item.quality==='needs_review'?'需要核对':item.quality}</p>:null}
    {!read&&item.notice?<p>{item.notice}</p>:null}
    {item.usage_restrictions?.length?<p role="note">{item.usage_restrictions.join('；')}</p>:null}
    {item.table_header?<div className="whitespace-pre-wrap">表头：{item.table_header}</div>:null}
    {item.text!=null?<div className="whitespace-pre-wrap break-words">{item.text}</div>:null}
    {item.snippet?<p>{item.snippet.before}<mark>{item.snippet.match}</mark>{item.snippet.after}</p>:null}
    {item.sources?.length?item.sources.map(sourceButtons):item.source?sourceButtons(item.source):null}
  </div>;
  const readGroups=new Map<string,Item[]>();
  if(result.tool==='patient_record_read_original') for(const item of result.items||[]) {
    const page=citationLocationLabel(item.source ?? item.sources?.[0] ?? {});
    readGroups.set(page,[...(readGroups.get(page)||[]),item]);
  }
  return <section className="space-y-3 rounded-lg border p-4" aria-label="病历原始记录">
    <p className="text-sm text-muted-foreground">原始记录{result.total!=null?` · 共 ${result.total} 条${result.tool==='patient_record_search'?'合并片段':''}`:''}{result.match_count!=null?` · ${result.match_count} 次命中`:''}（分类与搜索结果尚未经过问答核对）</p>
    {result.tool==='patient_record_overview'&&result.page_count==null&&result.source_kind!=='mda_medcase'?<p role="alert">概况数据未返回，请重试。</p>:null}
    {result.tool==='patient_record_read_original'&&!result.items?.length?<p>所选位置没有可读内容。</p>:null}
    {result.tool==='patient_record_search'&&!result.items?.length?<p>已查范围内没有匹配内容。</p>:null}
    {result.unsearched_pages?.length ? <p role="alert">未搜索页：{result.unsearched_pages.map(p=>`${p.page_no}（${p.error}）`).join('、')}；零命中不代表原页没有记载。</p>:null}
    {result.status==='classification_unavailable'?<p role="alert">分类不可用，可以搜索、读取已完成的原文。</p>:null}
    {result.page_count!=null?<><p>共 {result.page_count} 页；文书目录 {result.directory?.total??0} 项（{result.directory?.document_structure?.status==='complete'?'已完成':'未完成'}）</p>
      <p>失败页：{pageList(result.failed_pages)}；未完成页：{pageList(result.unfinished_pages)}；低可信度页：{pageList(result.low_confidence_pages)}；需核对页：{pageList(result.needs_review_pages)}</p></>:null}
    {result.dimensions?<div className="flex flex-wrap gap-3">{Object.entries(result.dimensions).map(([key,value])=><span key={key}>{RECORD_CATEGORIES[key]||key}：{value.count}（需核对 {value.needs_review}）</span>)}</div>:null}
    {result.tool==='patient_record_read_original'?[...readGroups].map(([page,items])=><section key={page} className="border-t pt-3" aria-label={`${page}原文`}>
      <h3 className="font-medium">{page}</h3>
      {[...new Set(items.map(item=>item.quality).filter(Boolean))].map(quality=><p key={quality}>质量：{quality}</p>)}
      {[...new Set(items.map(item=>item.notice).filter(Boolean))].map(notice=><p key={notice}>{notice}</p>)}
      <div className="divide-y divide-border/50">{items.map((item,index)=>renderItem(item,index,true))}</div>
    </section>):result.items?.map((item,index)=>renderItem(item,index))}
    {result.notice?<p>{result.notice}</p>:null}
    {result.next_cursor!=null||result.continuation?<button type="button" className="underline" onClick={onNext}>继续读取剩余内容</button>:null}
  </section>;
}
