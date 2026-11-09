import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';

const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://127.0.0.1/'});
for(const key of ['window','document','navigator','HTMLElement','Element','Node','Event','MutationObserver'])
  Object.defineProperty(globalThis,key,{value:(dom.window as unknown as Record<string,unknown>)[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});

async function main(){
  const {render,screen,fireEvent,cleanup}=await import('@testing-library/react');
  const {PatientRecordAnswer}=await import('./PatientRecordAnswer');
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
  for (const reason of ['模型服务当前较慢，本次在规定时间内没有完成。停在写答案这一步。请稍后重试，或把问题拆成几次问。',
                        '回答或引用未通过核验，本次没有发布答案。请稍后重试。',
                        '后台任务出现异常，本次资料问答没有完成。请稍后重试。',
                        '准备这次问题所需的资料用时过长，本次未能完成回答。请把问题拆开；用药问题可按具体药名或药类分别问。',
                        '系统生成的补充查找请求格式不正确，未能继续读取资料。请重试；若仍失败，请联系管理员。']) {
    render(<PatientRecordAnswer result={{kind:'patient_record_qa',engine:'source_qa',qa_run_id:'r',version_id:'v',
      binding_revision:1,status:'failed',answer_body:'',citations:[],facts:[],gaps:[{reason}]}} onPage={()=>{}}/>);
    assert.ok(screen.getByRole('alert').textContent?.includes(reason));
    assert.equal(screen.queryByText('TimeoutError:'),null);
    assert.equal(screen.queryByText(/在本版已查范围内未找到足够/),null);
    cleanup();
  }
  for (const status of ['cancelled','insufficient'] as const) {
    render(<PatientRecordAnswer result={{kind:'patient_record_qa',engine:'source_qa',qa_run_id:'r',version_id:'v',
      binding_revision:1,status,answer_body:'',citations:[],facts:[]}} onPage={()=>{}}/>);
    assert.equal(Boolean(screen.queryByText(/在本版已查范围内未找到足够/)),status==='insufficient');
    cleanup();
  }
  console.log('PatientRecordAnswer citation and failure display: passed');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
