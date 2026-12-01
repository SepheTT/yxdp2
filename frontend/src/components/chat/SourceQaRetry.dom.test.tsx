import assert from "node:assert/strict";
import React from "react";
import {mock, setRole} from "./entry-audit-test-support";
import {sourceQaRetryOrigin} from "./source-qa-retry";

const old = {version:"source-qa/v2", turn_id:"turn-one", question:"第一问", status:"failed",
  failure:{kind:"background", stage:"retrieving"}, scope:{doc_ids:["d-one"]}};
const final = {status:"failed", terminal:true, mode:"source_qa", message_id:"reply-one", sourceQa:old, events:[]};
const progress = {"default-agent:request-one":{runId:"run-one",status:"failed",events:[],sourceQa:final}};
const history = [
  {id:"first-user-row",role:"user",content:"第一问",parts:[]},
  {id:"reply-one",role:"assistant",content:"旧失败说明",sourceQa:old,parts:[]},
  {id:"later-user-row",role:"user",content:"后续的不同问题",parts:[]},
  {id:"reply-two",role:"assistant",content:"另一个答案",parts:[]},
];

async function main() {
  const posts: Record<string, unknown>[] = [];
  let rejectStatus = 0;
  let disconnect = false;
  const api = require("../../lib/api");
  mock("../../lib/api",{...api, getChatSession:async()=>({messages:history,runProgressByToolCall:progress})});
  globalThis.fetch = async (_url, init) => {
    assert.equal(init?.method,"POST");
    posts.push(JSON.parse(String(init?.body)));
    if (disconnect) throw new TypeError("synthetic offline");
    if (rejectStatus) return new Response('暂时无法处理原请求', { status: rejectStatus });
    return new Response('0:"重试结果"\nd:{"finishReason":"stop"}\n',{headers:{"x-vercel-ai-data-stream":"v1"}});
  };
  const {render,screen,fireEvent,waitFor,cleanup}=await import("@testing-library/react");
  const {ChatView,PendingChatTurnStatus}=await import("./ChatView");
  setRole("member");
  const session = {session_id:"s",session_type:"chat",runtime_kind:"pi_v1",source_qa_enabled:true,message_count:4};
  function mount(withProgress: boolean, messages: unknown = history, recorded: unknown = progress) {
    return render(<ChatView sessionId="s" session={session as never} initialMessages={messages as never}
      initialRunProgressByToolCall={(withProgress ? recorded : {}) as never} models={[]} skills={[]} onSessionUpdate={()=>{}} />);
  }
  assert.equal(sourceQaRetryOrigin(old,history[1],progress),"request-one");
  assert.equal(sourceQaRetryOrigin(old,history[3],progress),undefined);
  assert.equal(sourceQaRetryOrigin(old,history[1],{...progress,"default-agent:duplicate":progress["default-agent:request-one"]}),undefined);

  mount(true);
  assert.equal(screen.getAllByText("未完成 · 未能查完资料").length,1);
  const retry=screen.getByRole("button",{name:"重试"});
  fireEvent.click(retry);fireEvent.click(retry);
  await waitFor(()=>assert.equal(posts.length,1));
  assert.deepEqual(Object.keys(posts[0]).sort(),["client_message_id","content","retry_source_message_id"]);
  assert.equal(posts[0].content,"第一问");
  assert.equal(posts[0].retry_source_message_id,"request-one");
  assert.notEqual(posts[0].client_message_id,"request-one");
  await screen.findByText("重试结果");
  cleanup();

  mount(false);
  fireEvent.click(screen.getByRole("button",{name:"重试"}));
  assert.equal(posts.length,1);
  assert.equal((screen.getByRole("textbox") as HTMLTextAreaElement).value,"第一问");
  assert.ok(screen.getByText("已带入原问题和资料范围，请确认后发送。"));
  fireEvent.click(screen.getByRole("button",{name:"发送消息"}));
  await waitFor(()=>assert.equal(posts.length,2));
  assert.equal(posts[1].retry_source_message_id,undefined);
  assert.equal(posts[1].source_qa_mode,"source_qa");
  assert.deepEqual(posts[1].selected_document_ids,["d-one"]);
  await screen.findByText("重试结果");
  cleanup();

  rejectStatus = 503;
  mount(true);
  fireEvent.click(screen.getByRole("button", {name:"重试"}));
  const networkAlert = await screen.findByRole("alert");
  rejectStatus = 409;
  fireEvent.click(networkAlert.querySelector("button")!);
  await screen.findByRole("button", {name:"重新提问"});
  assert.deepEqual(posts[2], posts[3], "uncertain transport retries reuse the same client ID and original request");
  assert.equal(screen.getAllByText("第一问").length, 1, "explicit rejection removes only the optimistic copy");
  assert.equal(screen.queryByRole("alert"), null);
  fireEvent.click(screen.getByRole("button", {name:"重新提问"}));
  assert.equal((screen.getByRole("textbox") as HTMLTextAreaElement).value, "第一问");
  assert.equal(posts.length, 4);
  cleanup();

  for (const status of [403, 404, 422]) {
    rejectStatus = status;
    mount(true);
    fireEvent.click(screen.getByRole("button", {name:"重试"}));
    await screen.findByRole("button", {name:"重新提问"});
    assert.equal(screen.getAllByText("第一问").length, 1);
    assert.equal(screen.queryByRole("alert"), null);
    cleanup();
  }

  const second = {...old, turn_id:"turn-two", question:"后续的不同问题"};
  const both = [...history.slice(0, -1), {...history[3], sourceQa: second}];
  const bothProgress = {...progress, "default-agent:request-two": {...progress["default-agent:request-one"],
    sourceQa:{...final, message_id:"reply-two", sourceQa:second}}};
  rejectStatus = 0;
  disconnect = true;
  mount(true, both, bothProgress);
  fireEvent.click(screen.getAllByRole("button", {name:"重试"})[0]);
  await screen.findByRole("alert");
  disconnect = false;
  fireEvent.change(screen.getByRole("textbox"), {target:{value:"改问第三个问题"}});
  fireEvent.click(screen.getByRole("button", {name:"发送消息"}));
  await screen.findByText("重试结果");
  assert.equal(posts.at(-1)?.content,"改问第三个问题");
  assert.equal(posts.at(-1)?.retry_source_message_id,undefined);
  assert.equal(screen.getAllByText("第一问").length,1);
  const beforeSecond=posts.length;
  fireEvent.click(screen.getAllByRole("button", {name:"重试"})[1]);
  await waitFor(()=>assert.equal(posts.length,beforeSecond+1));
  assert.equal(posts.at(-1)?.retry_source_message_id,"request-two");
  await waitFor(()=>assert.equal(screen.getAllByText("重试结果").length,2));
  cleanup();

  for (const scope of [{}, undefined]) {
    const withScope=history.map(item=>item.id==='reply-one' ? {...item, sourceQa:{...old,scope}} : item);
    const beforeScope: number = posts.length;
    mount(false, withScope);
    fireEvent.click(screen.getByRole("button", {name:"重试"}));
    assert.ok(screen.getByText(scope ? "已带入原问题和资料范围，请确认后发送。" : "已带入原问题，请重新选择要查的资料。"));
    fireEvent.click(screen.getByRole("button", {name:"发送消息"}));
    if (scope) {
      await screen.findByText("重试结果");
      assert.deepEqual(posts.at(-1)?.selected_document_ids, []);
      assert.deepEqual(posts.at(-1)?.selected_collection_ids, []);
    } else {
      assert.equal(posts.length,beforeScope);
    }
    cleanup();
  }

  render(<PendingChatTurnStatus runtimeKind="pi_v1" status="submitted" lastMessage={{id:"user",role:"user"}}
    requestIsSourceQa runProgressByToolCall={{}} />);
  assert.ok(screen.getByText("进行中 · 等待开始"));
  assert.equal(screen.queryByTestId("pi-execution-rail"),null);
  cleanup();
  console.log("Source QA retry: exact receipt, 403/404/409/422 cleanup, interrupted send recovery and explicit empty scope passed");
}
main().catch(error=>{console.error(error);process.exitCode=1});
