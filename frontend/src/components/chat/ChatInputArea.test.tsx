/**
 * Run with: npx tsx src/components/chat/ChatInputArea.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import type { ChatModel, SkillItem } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "http://127.0.0.1/",
});

Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "HTMLElement", { value: dom.window.HTMLElement, configurable: true });
Object.defineProperty(globalThis, "HTMLInputElement", { value: dom.window.HTMLInputElement, configurable: true });
Object.defineProperty(globalThis, "HTMLTextAreaElement", { value: dom.window.HTMLTextAreaElement, configurable: true });
Object.defineProperty(globalThis, "Element", { value: dom.window.Element, configurable: true });
Object.defineProperty(globalThis, "Node", { value: dom.window.Node, configurable: true });
Object.defineProperty(globalThis, "NodeFilter", { value: dom.window.NodeFilter, configurable: true });
Object.defineProperty(globalThis, "DocumentFragment", { value: dom.window.DocumentFragment, configurable: true });
Object.defineProperty(globalThis, "MutationObserver", { value: dom.window.MutationObserver, configurable: true });
Object.defineProperty(globalThis, "getComputedStyle", {
  value: dom.window.getComputedStyle.bind(dom.window),
  configurable: true,
});
Object.defineProperty(globalThis, "Event", { value: dom.window.Event, configurable: true });
Object.defineProperty(globalThis, "CustomEvent", { value: dom.window.CustomEvent, configurable: true });
Object.defineProperty(globalThis, "FocusEvent", { value: dom.window.FocusEvent, configurable: true });
Object.defineProperty(globalThis, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
  configurable: true,
});
Object.defineProperty(dom.window.HTMLElement.prototype, "scrollIntoView", {
  value() {},
  configurable: true,
});
Object.defineProperty(dom.window.HTMLElement.prototype, "hasPointerCapture", {
  value() {
    return false;
  },
  configurable: true,
});
Object.defineProperty(dom.window.HTMLElement.prototype, "setPointerCapture", {
  value() {},
  configurable: true,
});
Object.defineProperty(dom.window.HTMLElement.prototype, "releasePointerCapture", {
  value() {},
  configurable: true,
});
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({
    matches: false,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
  }),
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

const models: ChatModel[] = [
  { id: "model-default", name: "默认模型", default: true },
  { id: "model-fast", name: "快速模型", default: false },
];

const skills: SkillItem[] = [{
  skill_id: "skill-report",
  skill_name: "报告生成",
  skill_code: "report_generator",
  skill_category: "general",
  applicable_review_type: "prescription" as SkillItem["applicable_review_type"],
  status: "published",
  execution_profile: "general_flexible",
  created_at: "2026-07-24T00:00:00Z",
  updated_at: "2026-07-24T00:00:00Z",
}];

async function main() {
  const { cleanup, fireEvent, render } = await import('@testing-library/react');
  const { ChatInputArea } = await import('./ChatInputArea');
  const { ComposerVerificationControl } = await import('./ComposerVerificationControl');
  let selects: string[] = [], references = 0, documents = 0, keys = 0, submits = 0, removals: string[] = [];
  const base = {
    input: '保留这句原文', onInputChange: () => {}, onSubmit: (e:React.FormEvent) => {e.preventDefault();submits++;},
    onKeyDown: () => {keys++;}, onStop: () => {}, status:'ready', skills,
    onSkillSelect: (id:string) => { selects.push(id); }, attachedFiles:[], onFileSelect:()=>{},
    onRemoveFile:()=>{}, fileInputRef:React.createRef<HTMLInputElement>(), referencedFiles:[],
    onOpenReferencePicker:()=>{references++;}, onRemoveReference:(id:string)=>{removals.push(id);},
    canSubmit:true,hasUploadingFiles:false,allowDocumentPicker:true,onOpenDocumentPicker:()=>{documents++;},
  };
  const renderComposer=(overrides:Partial<React.ComponentProps<typeof ChatInputArea>>={})=>render(<ChatInputArea {...base} {...overrides}/>);
  const view=renderComposer();
  assert.ok(view.getByTestId('chat-composer').classList.contains('rounded-lg'));
  assert.equal(view.queryByRole('button',{name:'更多输入选项'}),null);
  assert.equal(view.queryByRole('button',{name:'工具'}),null);
  fireEvent.click(view.getByRole('button',{name:'添加内容'}));
  assert.ok(view.getByRole('button',{name:/上传本机文件/}));
  assert.ok(view.getByRole('separator'));
  fireEvent.click(view.getByRole('button',{name:/从资料库选/})); assert.equal(references,1);
  fireEvent.click(view.getByRole('button',{name:'添加内容'}));
  fireEvent.click(view.getByRole('button',{name:/只在几份资料里问答/})); assert.equal(documents,1);
  fireEvent.click(view.getByRole('button',{name:'能力'}));
  assert.equal(view.queryByText('用途未填写'),null);assert.equal(view.queryByText('通用任务'),null);
  assert.equal(view.queryByText('general'),null);
  assert.equal(view.queryByText(/编号|更新于|插入能力提示/),null);
  fireEvent.click(view.getByRole('button',{name:/报告生成/}));
  assert.deepEqual(selects,['skill-report']);
  assert.equal((view.getByRole('textbox') as HTMLTextAreaElement).value,'保留这句原文');
  fireEvent.keyDown(view.getByRole('textbox'),{key:'Enter'});assert.equal(keys,1);
  cleanup();

  const categories=renderComposer({skills:[
    ...skills,
    {...skills[0],skill_id:'billing',skill_name:'费用对照',skill_category:'billing',description:'对照收费条目和清单'},
    {...skills[0],skill_id:'tests',skill_name:'检查记录核对',skill_category:'new_internal_category'},
    {...skills[0],skill_id:'empty',skill_name:'资料归整',skill_category:''},
  ]});
  fireEvent.click(categories.getByRole('button',{name:'能力'}));
  for(const label of ['通用任务','用药审查','专病管理','其他','未分类','billing','new_internal_category'])assert.equal(categories.queryByText(label),null);
  for(const name of ['检查记录核对','资料归整'])assert.ok(categories.getByRole('button',{name:new RegExp(`^${name}`)}));
  const search = categories.getByRole('searchbox',{name:'搜索能力'});
  fireEvent.change(search,{target:{value:'收费条目'}});
  assert.ok(categories.getByText('费用对照'));assert.equal(categories.queryByText('报告生成'),null);
  fireEvent.change(search,{target:{value:'检查记录'}});
  assert.ok(categories.getByText('检查记录核对'));assert.equal(categories.queryByText('费用对照'),null);
  fireEvent.change(search,{target:{value:'new_internal_category'}});
  assert.ok(categories.getByText('暂无可用能力'));
  cleanup();

  const tags=renderComposer({selectedSkill:{skillId:'s',name:'报告生成',source:'menu'},referencedFiles:[
    {file_id:'ok',original_name:'可用资料',is_searchable:true,visibility_scope:'personal'},
    {file_id:'parse',original_name:'待解析资料',is_searchable:false,visibility_scope:'personal'},
    {file_id:'missing',original_name:'失效资料',is_searchable:true,visibility_scope:'personal',storage_status:'missing'},
  ]});
  assert.ok(tags.getByText('能力：报告生成'));
  for(const status of ['可检索','解析中','已丢失'])assert.ok(tags.getByText(status));
  assert.equal(tags.getByTestId('chat-composer').contains(tags.getByTestId('composer-context-files')),true);
  assert.ok(tags.getByRole('button',{name:'移除引用 失效资料'}));
  fireEvent.click(tags.getByRole('button',{name:'移除引用 失效资料'}));assert.deepEqual(removals,['missing']);
  assert.equal(tags.queryByRole('button',{name:'抽取结构化事实'}),null);
  cleanup();

  for(const state of ['disabled','uploading','streaming'] as const){
    const busy=renderComposer({disabled:state==='disabled',status:state==='streaming'?'streaming':'ready',hasUploadingFiles:state==='uploading'});
    if(state==='disabled'){
      assert.equal((busy.getByRole('textbox') as HTMLTextAreaElement).disabled,true);
      assert.equal((busy.container.querySelector('input[type=file]') as HTMLInputElement).disabled,true);
      fireEvent.keyDown(busy.getByRole('textbox'),{key:'Enter'});assert.equal(keys,1);
      fireEvent.submit(busy.getByTestId('chat-composer'));assert.equal(submits,0);
    }
    if(state==='streaming')assert.ok(busy.getByRole('button',{name:'停止生成'}));
    else assert.equal((busy.getByRole('button',{name:'发送消息'}) as HTMLButtonElement).disabled,true);
    cleanup();
  }
  const fast=renderComposer({attachedFiles:[{file:new File(['pdf'],'临时.pdf'),batchId:'pdf',fileId:'pdf',uploading:false,parseReady:true,sourceKind:'temporary_chat_pdf'}]});
  assert.ok(fast.getByText('可读取'));assert.equal(fast.queryByText('可检索'),null);cleanup();
  const scanned=renderComposer({attachedFiles:[{file:new File(['scan'],'扫描.pdf'),batchId:'scan',fileId:'scan',uploading:false,parseReady:true,readinessReason:'fast_text_unavailable'}]});
  assert.ok(scanned.getByText('快速读取不足，请上传资料库精确解析'));cleanup();
  const knowledge=renderComposer({allowTemporaryAttachments:false});
  fireEvent.click(knowledge.getByRole('button',{name:'添加内容'}));assert.equal(knowledge.queryByText('上传本机文件'),null);cleanup();
  let mode='source_qa';
  const verification=render(<ComposerVerificationControl mode="source_qa" onChange={v=>{mode=v;}}/>);
  fireEvent.click(verification.getByRole('button',{name:/^回答方式/}));
  assert.equal(verification.getByRole('button',{name:/^直接给出处/}).getAttribute('aria-pressed'),'true');
  fireEvent.click(verification.getByRole('button',{name:/^尝试再核对/}));assert.equal(mode,'enhanced');cleanup();
  const task=render(<ComposerVerificationControl mode="source_qa" onChange={()=>{}} taskReason="task"/>);
  assert.ok(task.getByText('这次按所选材料处理'));assert.equal(task.queryByRole('button'),null);cleanup();
  console.log('ChatInputArea: 11 cases passed, 0 failed');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
