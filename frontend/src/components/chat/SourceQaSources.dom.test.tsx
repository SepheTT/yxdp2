import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";


const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "localStorage", { value: dom.window.localStorage, configurable: true });
for (const name of [
  "HTMLElement", "Element", "Node", "NodeFilter", "Event", "CustomEvent", "MutationObserver",
  "DOMRect", "HTMLTextAreaElement", "HTMLInputElement",
]) {
  Object.defineProperty(globalThis, name, {
    value: (dom.window as unknown as Record<string, unknown>)[name],
    configurable: true,
  });
}
Object.defineProperty(globalThis, "getComputedStyle", {
  value: dom.window.getComputedStyle.bind(dom.window),
  configurable: true,
});
Object.defineProperty(globalThis, "requestAnimationFrame", {
  value: (callback: FrameRequestCallback) => window.setTimeout(() => callback(Date.now()), 0),
  configurable: true,
});
Object.defineProperty(globalThis, "cancelAnimationFrame", {
  value: (handle: number) => window.clearTimeout(handle),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });


async function main() {
  const {cleanup, render, screen, fireEvent, waitFor} = await import("@testing-library/react");
  const {MessageBubble} = await import("./ChatView");
  const {AuthProvider} = await import("@/lib/auth-context");
  const {AppRouterContext} = await import("next/dist/shared/lib/app-router-context.shared-runtime");
  const router={back() {}, forward() {}, push() {}, replace() {}, refresh() {}, async prefetch() {}};
  const renderMessage=(element: React.ReactElement)=>render(<AppRouterContext.Provider value={router as never}><AuthProvider>{element}</AuthProvider></AppRouterContext.Provider>);
  globalThis.fetch=async()=>{throw new Error("offline test");};
  const {SourceQaSources, isSourceQaInvocation} = await import("./SourceQaSources");
  const {ComposerVerificationControl} = await import("./ComposerVerificationControl");
  const math = '费用 $5，目标 $C_{min}$ 与 $AUC_{0\\sim24h}/MIC$ [S1]，示例代码 `$C_min$`。';
  const {container} = render(<SourceQaSources sessionId="s" value={{version:"source-qa/v2", turn_id:"t",
    status:"success", sources:{S1:{title:"复核资料", page:3}}}} body={math} />);
  assert.match(container.querySelector(".prose")?.textContent ?? "", /费用 \$5，目标 C_min 与 AUC_0~24h\/MIC/);
  assert.equal(container.querySelector("code")?.textContent, "$C_min$");
  assert.ok(screen.getByRole("button", {name:"查看来源S1"}));
  cleanup();
  const limits={visibility_version:1,message:'本次模型调用次数已用完；请缩小范围重新运行。',frozen_ref:null,hits:[{
    code:'model_attempt_cap',raw_codes:['model_attempt_cap'],limit_key:'max_calls',phase:'assess',
    effective_value:5,used:5,attempted:1,reserved:null,measurement:'actual',unit:'calls',source:'frozen',origin:'unknown',
    enforced:true,effect:'incomplete',owner:{turn_id:'t'},constraints:[],unfinished:[{kind:'unread',known:false}],
    next_step:{action:'manual_review',available:false,text:'请补查原文。'},evidence_refs:[]}]};
  render(<SourceQaSources sessionId="s" value={{version:'source-qa/v2',turn_id:'t',status:'failed',sources:{},runtime_limits:limits}} body="尚未完成"/>);
  assert.ok(screen.getByRole('region',{name:'运行限额说明'}));
  assert.equal(screen.getByText('限额技术详情').closest('details')?.open,false);
  assert.equal(screen.queryByRole('button',{name:'继续'}),null);cleanup();
  renderMessage(<MessageBubble message={{id:'ordinary',role:'assistant',content:'已保存的答复',
    answerDisplay:{mode:'ordinary',runtime_limits:limits}} as never} sessionId="s" artifactPanelState={{isOpen:false}}/>);
  assert.ok(screen.getByRole('region',{name:'运行限额说明'}));
  assert.ok(screen.getByText('已保存的答复'));cleanup();
  let mode: string | undefined;
  render(<ComposerVerificationControl mode="source_qa" onChange={value => {mode = value;}} />);
  assert.equal(screen.queryByRole("checkbox"), null);
  fireEvent.click(screen.getByRole("button", {name: "加强"}));
  assert.equal(mode, "enhanced");
  cleanup();
  const labelSource = {title: "甲药片（某甲公司，H00000001）（说明书数据包版本）", locator: "【儿童用药】 · 第 1 条",
    source_type: "label_package", match_label: "通用名一致，规格未对上或未提供",
    package_version: "test-v1", data_license: "未确认（待商务确认）"};
  globalThis.fetch = async () => new Response(JSON.stringify({...labelSource, text: "儿童用药合成原文"}), {status: 200});
  render(<SourceQaSources sessionId="s" value={{version: "source-qa/v2", turn_id: "t", sources: {S1: labelSource}}} body="合成回答[S1]" />);
  fireEvent.click(screen.getByRole("button", {name: "查看来源S1"}));
  await waitFor(() => assert.ok(screen.getByText("儿童用药合成原文")));
  assert.ok(document.body.textContent?.includes("数据包 test-v1"));
  assert.ok(document.body.textContent?.includes("说明书数据包版本"));
  assert.ok(document.body.textContent?.includes(labelSource.match_label));
  assert.ok(document.body.textContent?.includes("授权状态：未确认（待商务确认）"));
  assert.ok(!document.body.textContent?.includes("第1页"));
  cleanup();
  globalThis.fetch = async () => new Response(JSON.stringify({detail: "label_source_package_changed"}), {status: 409});
  render(<SourceQaSources sessionId="s" value={{version: "source-qa/v2", turn_id: "t", sources: {S1: labelSource}}} body="合成回答[S1]" />);
  fireEvent.click(screen.getByRole("button", {name: "查看来源S1"}));
  await waitFor(() => assert.ok(screen.getByText("说明书库版本已变，不能按旧引用展开。")));
  cleanup();
  assert.equal(isSourceQaInvocation({args:{mode:"source_qa"}}),true);
  assert.equal(isSourceQaInvocation({result:JSON.stringify({mode:"source_qa"})}),true);
  assert.equal(isSourceQaInvocation({args:{mode:"enhanced"},result:"{}"}),false);
  assert.equal(isSourceQaInvocation({args:"bad",result:"bad"}),false);
  const degraded={version:"source-qa/v2",turn_id:"t",status:"success",completeness:"answered",sources:{},display:{retrieval_notice:{origin:"host",kind:"ranking_degraded",text:"检索排序服务降级，本次结果可能不完整"}}};
  render(<SourceQaSources value={degraded} sessionId="s" body="原回答" />);
  assert.equal(screen.getByLabelText("检索状态").textContent,"检索排序服务降级，本次结果可能不完整");
  assert.equal(screen.queryByText("当前依据不足；请结合正文中的缺口补充资料。"),null);
  cleanup();
  render(<SourceQaSources value={{...degraded,display:{}}} sessionId="s" body="原回答" />);
  assert.equal(screen.queryByLabelText("检索状态"),null); cleanup();
  for (const text of ["模型服务当前较慢，本次在规定时间内没有完成。停在写答案这一步。请稍后重试，或把问题拆成几次问。", "回答或引用未通过核验，本次没有发布答案。请稍后重试。", "后台任务出现异常，本次资料问答没有完成。请稍后重试。"]) {
    render(<SourceQaSources value={{version:"source-qa/v2",turn_id:"f",status:"failed",sources:{},technical_details:{error_code:"TimeoutError:"}}} sessionId="s" body={text} />);
    assert.ok(screen.getByText(text));
    const details=screen.getByText("技术详情").closest("details");
    assert.equal(details?.open,false);
    assert.equal(details?.querySelector("pre")?.textContent,"TimeoutError:");
    fireEvent.click(screen.getByText("技术详情"));
    assert.equal(details?.open,true);
    cleanup();
  }
  const message={id:"m",role:"assistant",content:"",parts:[{type:"tool-invocation",toolInvocation:{toolCallId:"t",toolName:"default_agent",args:{mode:"source_qa"},state:"result",result:JSON.stringify({mode:"source_qa",status:"success"})}}]};
  renderMessage(<MessageBubble message={message as never} sessionId="s" artifactPanelState={{isOpen:false}} />);
  assert.ok(screen.getByTestId("source-qa-progress").textContent?.includes("执行过程"));
  assert.equal(screen.queryByText("已提交，正在开始"),null);
  cleanup();
  const pending={...message,parts:[{...message.parts[0],toolInvocation:{...message.parts[0].toolInvocation,state:"call",result:undefined}}]};
  renderMessage(<MessageBubble message={pending as never} sessionId="s" artifactPanelState={{isOpen:false}} isStreaming runProgressByToolCall={{t:{runId:"r",events:[{seq:2,event_type:"source_qa_progress",status:"running",label:"生成回答中"}]}}} />);
  assert.ok(screen.getByTestId("source-qa-progress").textContent?.includes("生成回答中"));
  assert.equal(screen.queryByText("已提交，正在开始"),null);
  cleanup();
  globalThis.fetch=async()=>{throw new Error("offline test");};
  render(<SourceQaSources body="事实[S1]" sessionId="s" value={{version:"source-qa/v1",turn_id:"t",sources:{S1:{title:"fixture",page:1}}}} />);
  fireEvent.click(screen.getByRole("button", {name:"查看来源S1"}));
  await waitFor(()=>assert.ok(screen.getByText("网络连接失败，请检查连接后重试。")));
  cleanup();
  let sent = 0;
  globalThis.fetch = async () => {sent++; return new Response(JSON.stringify({title:"原文",locator:"段落三",text:"精确原文\n后续条件"}), {status:200});};
  const value={version:"source-qa/v2",turn_id:"t",status:"success",completeness:"partial",question:"原问题",scope:{doc_ids:["d"]},sources:{S1:{title:"原文",locator:"段落三",recognition_notice:"程序识别；人工核验状态未确认"}}};
  render(<SourceQaSources sessionId="s" value={value} body={'正文[S1] `代码[S1]` [链接[S1]](https://example.com)\n\n```txt\n[S1]\n```\n\n未签发[S99]'} />);
  assert.equal(screen.getAllByRole("button",{name:"查看来源S1"}).length,1);
  assert.equal(document.querySelectorAll("code button").length,0);
  assert.equal(document.querySelectorAll("a button").length,0);
  assert.equal(screen.queryByRole("button",{name:"查看来源S99"}),null);
  assert.ok(!document.body.textContent?.includes("undefined"));
  fireEvent.click(screen.getByRole("button",{name:"查看来源S1"}));
  await waitFor(()=>assert.ok(screen.getByText(/精确原文/)));
  assert.ok(screen.getByText("程序识别；人工核验状态未确认"));
  assert.equal(sent,1);
  let enhanced: any;
  const listener=(event: Event)=>{enhanced=(event as CustomEvent).detail;};
  window.addEventListener("source-qa-enhance",listener);
  fireEvent.click(screen.getByRole("button",{name:"用增强核验重新回答"}));
  assert.deepEqual(enhanced,{sessionId:"s",question:"原问题",scope:{doc_ids:["d"]}});
  assert.equal(sent,1); // prefilling does not dispatch a hidden model request
  window.removeEventListener("source-qa-enhance",listener);
  cleanup();
  const host={origin:"host",turn_id:"t",allowed_effect:"read_text",external_operations:"not_executed",text:"本次仅生成文本，未执行外部操作。"};
  render(<SourceQaSources sessionId="s" value={{...value,display:{operation_notice:host}}} body="涉密档案不提供复印[S1]" />);
  assert.equal(screen.queryByLabelText("本次操作状态"),null);
  assert.equal(screen.getAllByText(/本回答未经额外模型复核/).length,1);
  assert.ok(screen.getByRole("button",{name:"查看来源S1"}));cleanup();
  const executed = {...host,external_operations:"executed",text:"已执行外部操作。"};
  render(<SourceQaSources sessionId="s" value={{...value,display:{operation_notice:executed}}} body="结果[S1]" />);
  assert.equal(screen.getByLabelText("本次操作状态").textContent,"操作状态 · 已执行外部操作。");
  assert.equal(screen.getByLabelText("本次操作状态").querySelectorAll("button,a").length,0);
  assert.ok(screen.getByRole("button",{name:"查看来源S1"}));cleanup();
  render(<SourceQaSources sessionId="s" value={{...value,display:{operation_notice:{...executed,origin:"model"}}}} body="草稿正文[S1]" />);
  assert.equal(screen.queryByLabelText("本次操作状态"),null);cleanup();
  const rangedBody = '体重区间“>23~40 kg”、年龄范围“9~11月龄”[S1]；~~旧文字~~。';
  const rangedView = render(<SourceQaSources sessionId="s" value={value} body={rangedBody} />);
  const rangedResult = rangedView.getByTestId("source-qa-result");
  assert.equal(rangedResult.querySelector(".prose p")?.textContent, rangedBody.replace("~~旧文字~~", "旧文字"));
  assert.equal(rangedResult.querySelectorAll("del").length, 1);
  assert.equal(rangedResult.querySelector("del")?.textContent, "旧文字");
  assert.equal(screen.getByRole("button",{name:"查看来源S1"}).textContent, "[S1]");
  cleanup();
  console.log("source QA state, AST citations, live-source rendering and explicit enhancement-prefill tests passed");
}
main().catch(error=>{console.error(error);process.exitCode=1;});
