import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import { setRole } from "./entry-audit-test-support";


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
  setRole("member");
  const {cleanup, render, screen, fireEvent, waitFor} = await import("@testing-library/react");
  const {MessageBubble} = await import("./ChatView");
  const {AppRouterContext} = await import("next/dist/shared/lib/app-router-context.shared-runtime");
  const router={back() {}, forward() {}, push() {}, replace() {}, refresh() {}, async prefetch() {}};
  const renderMessage=(element: React.ReactElement)=>render(<AppRouterContext.Provider value={router as never}>{element}</AppRouterContext.Provider>);
  globalThis.fetch=async()=>{throw new Error("offline test");};
  const {SourceQaSources, isSourceQaInvocation} = await import("./SourceQaSources");
  const {ComposerVerificationControl} = await import("./ComposerVerificationControl");
  const math = '费用 $5，目标 $C_{min}$ 与 $AUC_{0\\sim24h}/MIC$ [S1]，示例代码 `$C_min$`。';
  const {container} = render(<SourceQaSources sessionId="s" value={{version:"source-qa/v2", turn_id:"t",
    status:"success", sources:{S1:{title:"复核资料", page:3}}}} body={math} />);
  assert.match(container.querySelector(".prose")?.textContent ?? "", /费用 \$5，目标 C_min 与 AUC_0~24h\/MIC/);
  assert.equal(container.querySelector("code")?.textContent, "$C_min$");
  assert.ok(screen.getByRole("button", {name:"复核资料 · 第 3 页"}));
  cleanup();
  const longTitle = "用于查证的合成说明书文件名称附带一串很长的生产厂家和用药版本信息.pdf";
  const repeated = Object.fromEntries(Array.from({ length: 4 }, (_, index) => [
    `S${index + 1}`, { title: longTitle, page: index + 1 },
  ]));
  globalThis.fetch = async () => Response.json({ ...repeated.S4, text: "第 4 页的合成原文" });
  render(<SourceQaSources sessionId="s" value={{version:"source-qa/v2", turn_id:"repeated", sources:repeated}}
    body="第一句[S1]。第二句[S2]。第三句[S3]。第四句[S4]。" />);
  const compact = screen.getAllByRole("button", { name: /… · 第 [1-4] 页/ });
  assert.equal(compact.length, 4);
  assert.doesNotMatch(compact.map(button => button.textContent).join(" "), /\.pdf|生产厂家/);
  fireEvent.click(compact[3]);
  assert.ok(await screen.findByText("第 4 页的合成原文"));
  assert.ok(screen.getByRole("region", {name:`原文 · ${longTitle} · 第 4 页`}));
  cleanup();
  const labelTitle = "沙库巴曲缬沙坦钠片";
  const labelCitations = {
    S1: { title: `${labelTitle}-Novartis Farma S.p.A-49mg.pdf`, page: 1 },
    S2: { title: `${labelTitle}-Novartis Farma S.p.A-97mg.pdf`, page: 1 },
    S3: { title: `${labelTitle}-合成厂家-49mg.pdf`, page: 1 },
  };
  globalThis.fetch = async input => {
    if (String(input).includes("/citation-visuals")) return Response.json({state:"not_required", pages:[]});
    assert.ok(String(input).endsWith("/sources/S2"));
    return Response.json({ ...labelCitations.S2, text: "97mg 的合成原文" });
  };
  const sourcesView = render(<SourceQaSources value={{version:"source-qa/v2", turn_id:"specs", sources:labelCitations}}
    sessionId="s" body="第一份[S1]。第二份[S2]。第三份[S3]。" />);
  assert.ok(screen.getByRole("button", {name: `${labelTitle} 49mg · Novartis Farma S.p.A · 第 1 页`}));
  assert.ok(screen.getByRole("button", {name: `${labelTitle} 49mg · 合成厂家 · 第 1 页`}));
  assert.doesNotMatch(sourcesView.container.textContent ?? "", /\.pdf/);
  fireEvent.click(screen.getByRole("button", {name: `${labelTitle} 97mg · 第 1 页`}));
  assert.ok(await screen.findByText("97mg 的合成原文"));
  assert.ok(screen.getByRole("region", {name: `原文 · ${labelCitations.S2.title} · 第 1 页`}));
  cleanup();
  const limits: import("@/lib/runtime-limit-visibility").RuntimeLimitVisibility={visibility_version:1,message:'本次模型调用次数已用完；请缩小范围重新运行。',frozen_ref:null,hits:[{
    code:'model_attempt_cap',raw_codes:['model_attempt_cap'],limit_key:'max_calls',phase:'assess',
    effective_value:5,used:5,attempted:1,reserved:null,measurement:'actual',unit:'calls',source:'frozen',origin:'unknown',
    enforced:true,effect:'incomplete',owner:{turn_id:'t'},constraints:[],unfinished:[{kind:'unread',known:false}],
    next_step:{action:'manual_review',available:false,text:'请补查原文。'},evidence_refs:[]}]};
  render(<SourceQaSources sessionId="s" value={{version:'source-qa/v2',turn_id:'t',status:'failed',sources:{},failure:{kind:'capacity'},runtime_limits:limits}} body="尚未完成"/>);
  assert.ok(screen.getByRole('status').textContent?.includes('请缩小提问范围'));
  assert.equal(screen.queryByText('限额技术详情'),null);
  assert.equal(screen.queryByRole('button',{name:'继续'}),null);cleanup();
  renderMessage(<MessageBubble message={{id:'ordinary',role:'assistant',content:'已保存的答复',
    answerDisplay:{mode:'ordinary',runtime_limits:limits}} as never} sessionId="s" artifactPanelState={{isOpen:false}}/>);
  assert.ok(screen.getByRole('region',{name:'运行限额说明'}));
  assert.ok(screen.getByText('已保存的答复'));cleanup();
  let mode: string | undefined;
  render(<ComposerVerificationControl mode="source_qa" onChange={value => {mode = value;}} />);
  assert.equal(screen.queryByRole("checkbox"), null);
  fireEvent.click(screen.getByRole("button", {name: /^回答方式/}));
  fireEvent.click(screen.getByRole("button", {name: /^尝试再核对/}));
  assert.equal(mode, "enhanced");
  cleanup();
  const labelSource = {title: "甲药片（某甲公司，H00000001）（说明书数据包版本）", locator: "【儿童用药】 · 第 1 条",
    source_type: "label_package", match_label: "通用名一致，规格未对上或未提供",
    package_version: "test-v1", data_license: "未确认（待商务确认）"};
  globalThis.fetch = async () => new Response(JSON.stringify({...labelSource, text: "儿童用药合成原文"}), {status: 200});
  render(<SourceQaSources sessionId="s" value={{version: "source-qa/v2", turn_id: "t", sources: {S1: labelSource}}} body="合成回答[S1]" />);
  fireEvent.click(screen.getByRole("button", {name: /甲药片.*【儿童用药】 · 第 1 条/}));
  await waitFor(() => assert.ok(screen.getByText("儿童用药合成原文")));
  assert.ok(screen.getByRole("region", {name: /【儿童用药】 · 第 1 条/}));
  assert.ok(!document.body.textContent?.includes("数据包 test-v1"));
  assert.ok(document.body.textContent?.includes("说明书数据包版本"));
  assert.ok(document.body.textContent?.includes(labelSource.match_label));
  assert.ok(document.body.textContent?.includes("授权状态：未确认（待商务确认）"));
  assert.ok(!document.body.textContent?.includes("第1页"));
  cleanup();
  globalThis.fetch = async () => new Response(JSON.stringify({detail: "label_source_package_changed"}), {status: 409});
  render(<SourceQaSources sessionId="s" value={{version: "source-qa/v2", turn_id: "t", sources: {S1: labelSource}}} body="合成回答[S1]" />);
  fireEvent.click(screen.getByRole("button", {name: /甲药片/}));
  await waitFor(() => assert.ok(screen.getByText("说明书库版本已变，不能按旧引用展开。")));
  cleanup();
  assert.equal(isSourceQaInvocation({args:{mode:"source_qa"}}),true);
  assert.equal(isSourceQaInvocation({result:JSON.stringify({mode:"source_qa"})}),true);
  assert.equal(isSourceQaInvocation({args:{mode:"enhanced"},result:"{}"}),false);
  assert.equal(isSourceQaInvocation({args:"bad",result:"bad"}),false);
  const degraded={version:"source-qa/v2",turn_id:"t",status:"success",completeness:"answered",sources:{},display:{retrieval_notice:{origin:"host",kind:"ranking_degraded",text:"检索排序服务降级，本次结果可能不完整"}}};
  render(<SourceQaSources value={degraded} sessionId="s" body="原回答" />);
  assert.ok(screen.getByText("有些资料可能没查到。"));
  assert.equal(screen.queryByText("当前依据不足；请结合正文中的缺口补充资料。"),null);
  cleanup();
  render(<SourceQaSources value={{...degraded,display:{}}} sessionId="s" body="原回答" />);
  assert.equal(screen.queryByText("有些资料可能没查到。"),null); cleanup();
  for (const [kind, reason] of [["timeout", "没能在规定时间内查完"], ["verification", "未能核对出处"], ["background", "这次没能完成回答"]]) {
    let retried=0;
    render(<SourceQaSources value={{version:"source-qa/v2",turn_id:"f",status:"failed",failure:{kind},sources:{},technical_details:{error_code:"TimeoutError:"}}} sessionId="s" body="旧失败文案" onRetry={()=>retried++} />);
    assert.equal(screen.getByRole("status").textContent?.includes(reason),true);
    assert.equal(screen.queryByText("旧失败文案"),null);
    assert.equal(screen.queryByText("技术详情"),null);
    assert.equal(screen.queryByText("TimeoutError:"),null);
    fireEvent.click(screen.getByRole("button",{name:"重试"}));assert.equal(retried,1);
    cleanup();
  }
  const message={id:"m",role:"assistant",content:"",parts:[{type:"tool-invocation",toolInvocation:{toolCallId:"t",toolName:"default_agent",args:{mode:"source_qa"},state:"result",result:JSON.stringify({mode:"source_qa",status:"success"})}}]};
  renderMessage(<MessageBubble message={message as never} sessionId="s" artifactPanelState={{isOpen:false}} />);
  assert.ok(screen.getByTestId("source-qa-progress").textContent?.includes("已完成"));
  assert.equal(screen.queryByText("已提交，正在开始"),null);
  cleanup();
  const pending={...message,parts:[{...message.parts[0],toolInvocation:{...message.parts[0].toolInvocation,state:"call",result:undefined}}]};
  renderMessage(<MessageBubble message={pending as never} sessionId="s" artifactPanelState={{isOpen:false}} isStreaming runProgressByToolCall={{t:{runId:"r",events:[{seq:2,event_type:"source_qa_progress",status:"running",label:"生成回答中"}]}}} />);
  assert.equal(screen.queryByText("生成回答中"),null);
  fireEvent.click(screen.getByRole("button",{name:/进行中/}));
  assert.ok(screen.getByText("生成回答中"));
  assert.equal(screen.queryByText("已提交，正在开始"),null);
  cleanup();
  globalThis.fetch=async()=>{throw new Error("offline test");};
  render(<SourceQaSources body="事实[S1]" sessionId="s" value={{version:"source-qa/v1",turn_id:"t",sources:{S1:{title:"fixture",page:1}}}} />);
  fireEvent.click(screen.getByRole("button", {name:"fixture · 第 1 页"}));
  await waitFor(()=>assert.ok(screen.getByText("网络连接失败，请检查连接后重试。")));
  cleanup();
  let sent = 0;
  globalThis.fetch = async () => {sent++; return new Response(JSON.stringify({title:"原文",locator:"段落三",text:"精确原文\n后续条件"}), {status:200});};
  const value={version:"source-qa/v2",turn_id:"t",status:"success",completeness:"partial",question:"原问题",scope:{doc_ids:["d"]},sources:{S1:{title:"原文",locator:"段落三",recognition_notice:"程序识别；人工核验状态未确认"}}};
  render(<SourceQaSources sessionId="s" value={value} body={'正文[S1] `代码[S1]` [链接[S1]](https://example.com)\n\n```txt\n[S1]\n```\n\n未签发[S99]\n\n内容据原件整理，使用时请对照原文。\n[S1] 表头或行列关系尚待核对，以程序识别结果为准。'} />);
  assert.equal(screen.getAllByRole("button",{name:"原文 · 段落三"}).length,1);
  assert.equal(document.querySelectorAll("code button").length,0);
  assert.equal(document.querySelectorAll("a button").length,0);
  let copiedCode: string | undefined;
  Object.defineProperty(navigator,"clipboard",{value:{writeText:async (text:string)=>{copiedCode=text;}},configurable:true});
  const copyCode=document.querySelector('.prose [data-language="txt"] button');
  assert.ok(copyCode, "fenced text uses the shared CodeArtifact renderer");
  fireEvent.click(copyCode);
  await waitFor(()=>assert.equal(copiedCode,"[S1]"));
  assert.equal(screen.queryByRole("button",{name:/S99/}),null);
  assert.ok(!document.body.textContent?.includes("undefined"));
  const cite=screen.getByRole("button",{name:"原文 · 段落三"});
  assert.equal(sent,0);fireEvent.click(cite);
  await waitFor(()=>assert.ok(screen.getByText(/精确原文/)));
  assert.ok(screen.getByText("表头或行列关系还需对照原表。"));
  assert.ok(screen.getByText(/这处出处未能核对/));
  const original=screen.getByRole("region",{name:/原文 · 原文/});
  assert.equal(original.previousElementSibling,cite.closest("p"));
  assert.ok(screen.getByText("这段文字还未确认是否经人工核对，请对照原文。"));
  fireEvent.click(screen.getByRole("button",{name:"收起原文"}));
  assert.equal(document.activeElement,cite);
  assert.equal(sent,1);
  assert.equal(screen.queryByRole("button",{name:"尝试再核对"}),null);
  assert.equal(screen.queryByText(/已预填原问题/),null);
  assert.equal(sent,1);
  cleanup();
  const host={origin:"host",turn_id:"t",allowed_effect:"read_text",external_operations:"not_executed",text:"本次仅生成文本，未执行外部操作。"};
  render(<SourceQaSources sessionId="s" value={{...value,display:{operation_notice:host}}} body="涉密档案不提供复印[S1]" />);
  assert.equal(screen.queryByLabelText("本次操作状态"),null);
  assert.equal(screen.queryAllByText(/回答生成后未再用模型核对/).length,0);
  assert.ok(screen.getByRole("button",{name:"原文 · 段落三"}));cleanup();
  const executed = {...host,external_operations:"executed",text:"已执行外部操作。"};
  render(<SourceQaSources sessionId="s" value={{...value,display:{operation_notice:executed}}} body="结果[S1]" />);
  assert.equal(screen.getByLabelText("本次操作状态").textContent,"已执行外部操作。");
  assert.equal(screen.getByLabelText("本次操作状态").querySelectorAll("button,a").length,0);
  assert.ok(screen.getByRole("button",{name:"原文 · 段落三"}));cleanup();
  render(<SourceQaSources sessionId="s" value={{...value,display:{operation_notice:{...executed,origin:"model"}}}} body="草稿正文[S1]" />);
  assert.equal(screen.queryByLabelText("本次操作状态"),null);cleanup();
  const rangedBody = '体重区间“>23~40 kg”、年龄范围“9~11月龄”[S1]；~~旧文字~~。';
  const rangedView = render(<SourceQaSources sessionId="s" value={value} body={rangedBody} />);
  const rangedResult = rangedView.getByTestId("source-qa-result");
  assert.equal(rangedResult.querySelector(".prose p")?.textContent, rangedBody.replace("~~旧文字~~", "旧文字").replace("[S1]","原文 · 段落三"));
  assert.equal(rangedResult.querySelectorAll("del").length, 1);
  assert.equal(rangedResult.querySelector("del")?.textContent, "旧文字");
  assert.equal(screen.getByRole("button",{name:"原文 · 段落三"}).textContent, "原文 · 段落三");
  cleanup();
  const trailing = {...value, sources:{S1:{title:"资料甲",page:1}, S2:{title:"资料乙",page:2}}};
  const tail = "正文[S1]\n\n出处：\n- [S1] 资料甲 · 第 1 页\n- [S2] 资料乙 · 第 2 页";
  const {prepareSourceQaAnswer, sourceQaCitationLabels, sourceQaLabel} = await import("./source-qa-presentation");
  const samePrefix = "合成的很长的药品通用名称用来验证标题末尾保留剂型";
  const formLabels = sourceQaCitationLabels({
    S1: { title: `${samePrefix}甲片-同一厂家-49/51mg.pdf` },
    S2: { title: `${samePrefix}乙胶囊-同一厂家-49/51mg.pdf` },
    S3: { title: `${samePrefix}甲片-同一厂家-49/51mg.pdf`, page: 2 },
  });
  assert.match(formLabels.get("S1") ?? "", /甲片.*49\/51mg · 原文片段$/);
  assert.match(formLabels.get("S2") ?? "", /乙胶囊.*49\/51mg · 原文片段$/);
  assert.equal(formLabels.get("S3"), formLabels.get("S1")?.replace("原文片段", "第 2 页"));

  const colliding = { S1: {title:"甲.pdf", page:1}, S2: {title:"甲.docx", page:1},
    S3: {title:"甲（资料 1）.pdf", page:1}, S4: {title:"甲（资料 2）.pdf", page:1},
    S5: {title:"甲.pdf", page:2} };
  render(<SourceQaSources sessionId="s" value={{...value, sources:colliding}} body="[S1] [S2] [S3] [S4] [S5]" />);
  const citationLabels = screen.getAllByRole("button").map(button => button.textContent);
  assert.equal(new Set(citationLabels).size, 5);
  assert.deepEqual(citationLabels, ["甲（资料 3） · 第 1 页", "甲（资料 4） · 第 1 页",
    "甲（资料 1） · 第 1 页", "甲（资料 2） · 第 1 页", "甲（资料 3） · 第 2 页"]);
  cleanup();

  const sameButton = {
    S1: {title: "甲.pdf", locator: "第 1 章 · 第 1 页"},
    S2: {title: "甲 · 第 1 章.pdf", page: 1},
    S3: {title: "甲（资料 1） · 第 1 章.pdf", page: 1},
  };
  render(<SourceQaSources sessionId="s" value={{...value, sources: sameButton}} body="[S1] [S2] [S3]" />);
  const chapterLabels = screen.getAllByRole("button").map(button => button.textContent);
  assert.equal(new Set(chapterLabels).size, 3, "different sources must have distinct final button labels");
  assert.deepEqual(chapterLabels, [
    "甲（资料 2） · 第 1 章 · 第 1 页",
    "甲 · 第 1 章（资料 1） · 第 1 页",
    "甲（资料 1） · 第 1 章 · 第 1 页",
  ]);
  cleanup();

  render(<SourceQaSources sessionId="s" value={{...value,
    sources: {S1: {title: "某吸入剂-甲厂-50μg/揿.pdf", page: 1}}}} body="[S1]" />);
  assert.equal(screen.getByRole("button").textContent, "某吸入剂 50μg/揿 · 第 1 页");
  cleanup();

  const doses = sourceQaCitationLabels({
    S1: {title:"某贴剂-甲厂-25μg/小时.pdf"},
    S2: {title:"某贴剂-甲厂-25μg／分钟.pdf"},
    S3: {title:"某贴剂-甲厂-25μg/kg/小时.pdf"},
  });
  assert.deepEqual([...doses.values()], [
    "某贴剂 25μg/小时 · 原文片段", "某贴剂 25μg／分钟 · 原文片段", "某贴剂 25μg/kg/小时 · 原文片段",
  ]);
  assert.equal(sourceQaLabel({title:"文书",page:1,locator:"2026-11-21 · 第 1-2 页 · 第 12 条"}), "文书 · 2026-11-21 · 第 1-2 页 · 第 12 条");
  assert.equal(sourceQaLabel({title:"文书",locator:"sha256:63f932a0000000 · 第 12 条"}), "文书 · 第 12 条");
  const projection = prepareSourceQaAnswer(trailing, tail);
  assert.equal(projection.copy,"正文（资料甲 · 第 1 页）\n\n（资料乙 · 第 2 页）");
  render(<SourceQaSources sessionId="s" value={trailing} body={"| 项目 | 原文 |\n| --- | --- |\n| 术语 | [S1] |"}/>);
  fireEvent.click(screen.getByRole("button",{name:"资料甲 · 第 1 页"}));
  assert.equal(screen.getByRole("region",{name:/原文 · 资料甲/}).previousElementSibling?.tagName,"TABLE");
  cleanup();
  render(<SourceQaSources sessionId="s" value={trailing} body="- 项目[S1]\n- 另一项"/>);
  const listCitation=screen.getByRole("button",{name:"资料甲 · 第 1 页"});
  fireEvent.click(listCitation);
  assert.equal(screen.getByRole("region",{name:/原文 · 资料甲/}).parentElement,listCitation.closest("li"));
  cleanup();
  // Multiple visible references load their own permission list; no automatic
  // selection of the interactive original-text card, even when images coincide.
  const visualPaths: string[] = [];
  const png = new Blob([new Uint8Array([137, 80, 78, 71])], {type:"image/png"});
  const bytes = await png.arrayBuffer();
  const digest = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), v => v.toString(16).padStart(2,"0")).join("");
  globalThis.fetch = async input => {
    const path = String(input);
    visualPaths.push(path);
    if (path.endsWith("/citation-visuals")) {
      const id = path.includes("/S3/") ? "other-frame" : "same-frame";
      return Response.json({state:"required", pages:[{image_id:id,page_no:1,kind:"crop",width:100,height:50,
        sha256:digest,full_page_allowed:false}]});
    }
    return new Response(png);
  };
  const imageView = render(<SourceQaSources sessionId="s" value={{version:"source-qa/v2",turn_id:"images",sources:{
    S1:{title:"资料甲",page:1},S2:{title:"资料甲",page:1},S3:{title:"资料甲",page:1}}}} body="合成结论 [S1][S2][S3]。" />);
  await waitFor(() => assert.equal(imageView.container.querySelectorAll("figure img").length,2));
  const captions = [...imageView.container.querySelectorAll("figcaption")].map(node=>node.textContent || "");
  assert.equal(captions.length,2);
  assert.match(captions[0],/出处 1.*出处 2/);
  assert.match(captions[1],/出处 3/);
  assert.equal(visualPaths.filter(path=>path.endsWith("/citation-visuals")).length,3);
  assert.equal(visualPaths.filter(path=>!path.endsWith("/citation-visuals")).length,2);
  assert.equal(screen.queryByRole("region",{name:/原文 ·/}),null);
  assert.equal(screen.queryByRole("button",{name:"查看整页"}),null);
  cleanup();
  visualPaths.length = 0;
  const grounding = {status:"used" as const, scope:"synthetic", sources:["ref-one", "ref-two", "ref-three"].map(source_ref => ({
    source_ref, document_id:"synthetic-doc", document_name:"合成资料", source_kind:"kb" as const,
    locator_kind:"chunk" as const, page_no:1, usage:"citation" as const,
  }))};
  const ordinary = renderMessage(<MessageBubble message={{id:"plain",role:"assistant",content:"## 标题[3]\n\n结论[1][2]。\n\n再次引用[1]。"} as never}
    sessionId="s" artifactPanelState={{isOpen:false}} knowledgeGrounding={grounding}
    knowledgeSourceOwner={{runtime:"chat",sessionId:"s",messageId:"saved-message"}} />);
  await waitFor(() => assert.equal(ordinary.container.querySelectorAll("figure img").length,2));
  const ordinaryCaptions = [...ordinary.container.querySelectorAll("figcaption")].map(node=>node.textContent || "");
  assert.match(ordinaryCaptions[0],/出处 1.*出处 2/);
  assert.match(ordinaryCaptions[1],/出处 3/);
  assert.equal(visualPaths.filter(path => path.endsWith("/citation-visuals")).length,3);
  assert.ok(visualPaths.filter(path => path.endsWith("/citation-visuals")).every(path=>path.includes("/messages/saved-message/")));
  cleanup();
  visualPaths.length = 0;
  const pinnedResult = {skill_name:"合成技能", run_id:"stored-skill-run", output:"技能结论", output_format:"markdown", knowledge_grounding:grounding};
  const pinned = renderMessage(<MessageBubble message={{id:"pinned",role:"assistant",content:"技能结论",parts:[
    {type:"tool-invocation",toolInvocation:{toolCallId:"pinned-skill",toolName:"run_skill",state:"result",args:{},result:JSON.stringify(pinnedResult)}},
    {type:"text",text:"技能结论"},
  ]} as never} sessionId="s" artifactPanelState={{isOpen:false}} isInitialHistoryMessage />);
  await waitFor(() => assert.equal(pinned.container.querySelectorAll("figure img").length,1));
  assert.match(pinned.container.querySelector("figcaption")?.textContent || "",/出处 1.*出处 2.*出处 3/);
  assert.equal(visualPaths.filter(path => path.endsWith("/citation-visuals")).length,3);
  assert.ok(visualPaths.filter(path => path.endsWith("/citation-visuals")).every(path=>path.includes("/skill-runs/stored-skill-run/")));
  cleanup();
  const paired=<SourceQaSources sessionId="s" value={{version:"source-qa/v2",turn_id:"f",status:"failed",
    failure:{kind:"verification"},technical_details:{error_code:"SourceQaError: synthetic-code"}}} body=""/>;
  render(paired);
  assert.ok(screen.getByText(/未能核对出处/));
  assert.equal(screen.queryByText("技术详情"),null);
  cleanup();
  setRole("admin");
  render(paired);
  const tech=screen.getByText("技术详情").closest("details")!;
  assert.equal(screen.queryByText(/synthetic-code/),null);
  tech.open=true;
  fireEvent(tech,new window.Event("toggle"));
  assert.ok(screen.getByText("SourceQaError: synthetic-code"));
  assert.ok(screen.getByText(/未能核对出处/));
  cleanup();
  console.log("source QA state, AST citations, live-source rendering and explicit enhancement-prefill tests passed");
}
main().catch(error=>{console.error(error);process.exitCode=1;});
