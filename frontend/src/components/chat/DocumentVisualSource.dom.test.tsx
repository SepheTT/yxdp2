import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import React from "react";
import { JSDOM } from "jsdom";
import type { DocumentAnswerEnvelope } from "@/lib/document-grounded-chat";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {url: "http://127.0.0.1/chat/s"});
for (const [key, value] of Object.entries({window: dom.window, self: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, Element: dom.window.Element,
  Node: dom.window.Node, Event: dom.window.Event, MutationObserver: dom.window.MutationObserver,
  React, IS_REACT_ACT_ENVIRONMENT: true, getComputedStyle: dom.window.getComputedStyle.bind(dom.window)})) {
  Object.defineProperty(globalThis, key, {value, configurable: true, writable: true});
}
Object.defineProperty(globalThis, "localStorage", {value: {getItem: () => "synthetic-token"}, configurable: true});
const key = "visual_page_" + "a".repeat(32);
const envelope = {messageId: "m", answer: {contract_version: "document_visual_page_qa/v1",
  answer_status: "answered", answerability: "direct", answer_text: "图中有两条分支。",
  knowledge_citations: [], raw_block_matches: [{source_key: key, page_no: 5, file_id: "model-forged-file", quote_text: "第5页原图"}]}} as unknown as DocumentAnswerEnvelope;

async function main() {
  const {render, fireEvent, waitFor, cleanup} = await import("@testing-library/react");
  const {DocumentGroundedAnswerCard, ComposableEvidenceActions} = await import("./DocumentGroundedAnswer");
  for (const mode of ["figure", "pdf", "scope-denied", "hash-mismatch"] as const) {
    const urls: string[] = [];
    const bytes = new Uint8Array([1, 2, 3]);
    const hash = "sha256:" + createHash("sha256").update(bytes).digest("hex");
    let objectCount = 0;
    Object.defineProperty(URL, "createObjectURL", {configurable: true, value: () => {objectCount++;return "blob:verified-image";}});
    Object.defineProperty(URL, "revokeObjectURL", {configurable: true, value: () => undefined});
    Object.defineProperty(globalThis, "fetch", {configurable: true, value: async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input); urls.push(url);
      assert.equal(new Headers(init?.headers).get("Authorization"), "Bearer synthetic-token");
      if (url.includes("document-sources")) {
        if (mode === "scope-denied") return new Response(JSON.stringify({detail: "document_version_superseded"}), {status: 409});
        return new Response(JSON.stringify({source_key: key, source_kind: "document_visual_page", source_text: "原图",
          source_file_id: "host-file", source_unit_id: "host-figure", page_no: 5,
          asset_kind: mode === "pdf" ? "full_page" : "figure_crop", asset_hash: mode === "hash-mismatch" ? "sha256:wrong" : hash,
          source_file_sha256: hash}), {status: 200, headers: {"Content-Type": "application/json"}});
      }
      return new Response(bytes, {status: 200, headers: {"Content-Type": mode === "pdf" ? "application/pdf" : "image/png"}});
    }});
    const view = render(<DocumentGroundedAnswerCard sessionId="s" envelope={envelope} feedbackEnabled={false}/>);
    fireEvent.click(view.getByRole("button", {name: "查看原图"}));
    if (mode === "figure") {
      await waitFor(() => assert.ok(view.getByRole("img", {name: "第5页原图"})));
      assert.ok(urls[1].includes("/library/files/host-file/parsed-content/figures/host-figure/asset"));
    } else if (mode === "pdf") {
      await waitFor(() => assert.ok(view.getByTitle("第5页原文")));
      assert.equal(view.getByTitle("第5页原文").getAttribute("src"), "blob:verified-image#page=5");
    } else {
      await waitFor(() => assert.ok(view.queryByText(/原图.*(失败|变化)/)));
      assert.equal(objectCount, 0);
      if (mode === "scope-denied") assert.equal(urls.length, 1);
    }
    assert.ok(urls.every(url => !url.includes("model-forged-file")));
    cleanup();
  }
  const paths: string[] = [];
  const png = new Uint8Array([137,80,78,71]);
  const sha256 = createHash('sha256').update(png).digest('hex');
  globalThis.fetch = async input => {
    const path = String(input); paths.push(path);
    if (path.endsWith('/citation-visuals')) return Response.json({state:'required',pages:[{
      image_id:'one-frame',page_no:5,kind:'full_page',width:100,height:200,sha256,full_page_allowed:true,full_page_sha256:sha256,
    }]});
    return new Response(png,{headers:{'Content-Type':'image/png'}});
  };
  const rawEnvelope = {...envelope,answer:{...envelope.answer,contract_version:'default_agent_kb_decision_v2',raw_block_matches:[
    {source_key:'raw_'+'a'.repeat(32),page_no:5,doc_title:'资料甲',quote_text:'原文一'},
    {source_key:'raw_'+'b'.repeat(32),page_no:5,doc_title:'资料甲',quote_text:'原文二'},
  ]}} as unknown as DocumentAnswerEnvelope;
  const raw = render(<DocumentGroundedAnswerCard sessionId="s" envelope={rawEnvelope} feedbackEnabled={false} allowFullSource={false}/>);
  await waitFor(()=>assert.equal(raw.container.querySelectorAll('figure img').length,1));
  assert.ok(raw.container.querySelector('figure')?.closest('details')?.open);
  assert.match(raw.container.querySelector('figcaption')?.textContent || '',/整页缩略.*出处 1.*出处 2/);
  assert.equal(paths.filter(path=>path.endsWith('/citation-visuals')).length,2);
  assert.ok(paths.every(path=>path.includes('/messages/m/document-sources/raw_')));
  fireEvent.click(raw.getByRole('button',{name:'查看整页'}));
  await waitFor(()=>assert.ok(raw.getByRole('img',{name:'第 5 页完整原图'})));
  assert.ok(paths.some(path=>path.endsWith('?full_page=true')));
  cleanup();
  paths.length = 0;
  const fixture = JSON.parse(readFileSync('../backend/tests/fixtures/chat_evidence_reading_lprd.json','utf8'));
  const publication = {...fixture.publication,status:'published',mode:'controlled_limited_source_explanation'};
  const controlled = {messageId:fixture.message_id,evidenceDisplay:[fixture.expected],publications:[publication],answer:{
    contract_version:'document-source-excerpt-answer/v1',answer_status:'answered',publication,knowledge_citations:[],raw_block_matches:[],
  }} as DocumentAnswerEnvelope;
  const published = render(<ComposableEvidenceActions sessionId="s" envelope={controlled}/>);
  await waitFor(()=>assert.equal(paths.filter(path=>path.endsWith('/citation-visuals')).length,publication.excerpts.length));
  const expected = publication.excerpts.map((excerpt:{source_ref:string})=>`/messages/${fixture.message_id}/controlled-publications/${encodeURIComponent(publication.publication_hash)}/sources/${encodeURIComponent(excerpt.source_ref)}/citation-visuals`);
  assert.deepEqual(paths.filter(path=>path.endsWith('/citation-visuals')).map(path=>path.slice(path.indexOf('/messages/'))).sort(),expected.sort());
  assert.ok(published.getAllByTestId('composable-evidence-group').every(group=>group.hasAttribute('open')));
  cleanup();
  console.log("visual source: image, original PDF, ACL/version refusal and image-hash mismatch passed");
}
main().catch(error => {console.error(error);process.exitCode = 1;});
