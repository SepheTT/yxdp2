import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
import { setRole } from './entry-audit-test-support';

const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://127.0.0.1/'});
for(const key of ['window','document','navigator','HTMLElement','Element','Node','Event','MutationObserver'])
  Object.defineProperty(globalThis,key,{value:(dom.window as unknown as Record<string,unknown>)[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});

async function main(){
  const {render,screen,fireEvent,cleanup}=await import('@testing-library/react');
  const {PatientRecordAnswer}=await import('./PatientRecordAnswer');
  setRole('member');
  const source={citation:'S1',source_ref:'s',version_id:'v',page_no:27,excerpt:'原文'};
  const opened:string[]=[];
  render(<PatientRecordAnswer result={{kind:'patient_record_qa',engine:'source_qa',qa_run_id:'r',version_id:'v',
    binding_revision:1,status:'complete',answer_body:'**答案** [S1]',answer_segments:[{segment_id:'segment-1',text:'**答案** [S1]'}],
    citations:[source],facts:[]}} onPage={item=>opened.push(item.source_ref)}/>);
  fireEvent.click(screen.getByRole('button',{name:'查看来源S1'}));
  assert.deepEqual(opened,['s']);
  cleanup();
  const transition='病历结构已更新，用药整理正在重建。本次先按病历原文查找。';
  render(<PatientRecordAnswer result={{kind:'patient_record_qa',engine:'source_qa',qa_run_id:'r',version_id:'v',
    binding_revision:1,status:'complete',answer_body:'本次按原文查找。',facts:[],citations:[],
    facts_availability:{reason:'stale_structure',maintenance_status:'running',notice:transition}}} onPage={()=>{}}/>);
  assert.equal(screen.getByRole('status').textContent,transition);
  assert.equal(screen.getByRole('status').closest('details'),null);
  cleanup();
  for (const [kind, reason] of [['timeout','没能在规定时间内查完'], ['verification','未能核对出处'],
      ['capacity','有些内容没查完'], ['reading_consistency','病历有变化'], ['background','这次没能完成回答']]) {
    const result={kind:'patient_record_qa',engine:'source_qa',qa_run_id:'r',version_id:'v',
      binding_revision:1,status:'failed',publication_outcome:'withheld',answer_body:'',citations:[],facts:[],
      failure:{kind,message:'原失败原因'},gaps:[{reason:'原失败原因'}]} as const;
    let retried=0;
    render(<PatientRecordAnswer result={{...result,citations:[],facts:[],gaps:[...result.gaps]}} onPage={()=>{}} onRetry={()=>retried++}/>);
    assert.ok(screen.getByRole('alert').textContent?.includes(reason));
    assert.equal(screen.queryByText('原失败原因'),null);
    assert.equal(screen.queryByText('TimeoutError:'),null);
    assert.equal(screen.queryByText(/未找到足够记载/),null);
    fireEvent.click(screen.getByRole('button',{name:'重试'}));assert.equal(retried,1);
    cleanup();
  }
  for (const status of ['cancelled','insufficient'] as const) {
    render(<PatientRecordAnswer result={{kind:'patient_record_qa',engine:'source_qa',qa_run_id:'r',version_id:'v',
      binding_revision:1,status,publication_outcome:'withheld',answer_body:'',citations:[],facts:[]}} onPage={()=>{}}/>);
    assert.equal(Boolean(screen.queryByText(/未找到足够记载/)),status==='insufficient');
    cleanup();
  }
  const fixture = <PatientRecordAnswer result={{kind:'patient_record_qa',engine:'source_qa',qa_run_id:'r',version_id:'v',
    binding_revision:1,status:'complete',answer_body:'保留的合成回答',citations:[source],model_name:'private-model-name',
    gaps:[{reason:'没有找到对应记录',term:'合成关注点',page_no:27}]}} onPage={()=>{}}/>;
  const paired=render(fixture);
  assert.ok(screen.getByText('第 27 页 · 合成关注点 · 没有找到对应记录'));
  assert.equal(screen.queryByText('技术详情'),null);
  assert.equal(screen.queryByText(/private-model-name/),null);
  setRole('admin');
  paired.rerender(React.cloneElement(fixture,{key:'admin'}));
  const details=screen.getByText('技术详情').closest('details')!;
  assert.equal(screen.queryByText(/private-model-name/),null);
  details.open=true;
  fireEvent(details,new window.Event('toggle'));
  assert.ok(screen.getByText(/private-model-name/));
  assert.ok(screen.getByText('第 27 页 · 合成关注点 · 没有找到对应记录'));
  cleanup();
  console.log('PatientRecordAnswer citation and failure display: passed');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
