import { readFileSync, writeFileSync } from 'node:fs';
import assert from 'node:assert/strict';
import { createYxdpPythonGateway } from '../../../agent-runtime/dist/providers/yxdp-python-gateway.js';
import { validateContract, canonicalSha256 } from '../../../agent-runtime/dist/contracts.js';
import { stripCompletedControlledToolHistory, projectControlledContinuation, isolateControlledReviewRequest, isolateComposableCompletionPreflightRequest } from '../../../agent-runtime/dist/runtime/isolated-review-context.js';
const results=[];
for (const q of ['Q05','Q06','Q07','Q08','Q10']) {
 const message=JSON.parse(readFileSync(new URL(q+'-frozen-tool.json',import.meta.url)));
 const payload={schema_version:'agent-runtime.v1',logical_call_id:'offline-replay',run_id:'offline-replay',session_id:'offline-replay',attempt_id:'offline-replay',grant_id:'offline-replay',task_name:'default_agent_turn_v1',model:{provider:'yxdp-python-gateway',id:'default_agent_turn_v1',api:'yxdp-python-gateway-v1'},options:{maxTokens:16384},context:{messages:[message],tools:[]}};
 // Synthetic identity matches the provider contract; only the frozen carrier is real.
 const schema=JSON.parse(readFileSync('backend/app/contracts/agent-runtime/v1/model-gateway-request.schema.json'));
 payload.model.provider=schema.properties.model.properties.provider.const;
 payload.model.api=schema.properties.model.properties.api.const;
 const local=stripCompletedControlledToolHistory(payload,new Set());
 const projected=isolateComposableCompletionPreflightRequest(isolateControlledReviewRequest(projectControlledContinuation(local)));
 const raw=validateContract('model-gateway-request.schema.json',payload);
 const after=validateContract('model-gateway-request.schema.json',projected);
 const frozen=JSON.parse(message.content[0].text).reviewer_context;
 let dispatches=0;
 const gateway=createYxdpPythonGateway({baseUrl:'http://offline.invalid',serviceToken:'offline-test-only-service-auth-value',modelId:'default_agent_turn_v1',
  authorization:()=>({runId:'offline-replay',sessionId:'offline-replay',attemptId:'offline-replay',grantId:'offline-replay',grantToken:'offline-test-only'}),
  beforeRequest:async request=>isolateComposableCompletionPreflightRequest(isolateControlledReviewRequest(projectControlledContinuation(stripCompletedControlledToolHistory(request,new Set())))),
  fetch:async (_url,init)=>{dispatches++;const dispatched=JSON.parse(init.body);assert.deepEqual(dispatched.context,projected.context);assert.deepEqual(dispatched.options,projected.options);return new Response('',{status:503});}
 });
 const terminal=await gateway.models.completeSimple(gateway.model,{messages:[message],tools:[]});
 assert.equal(dispatches,1,'actual gateway provider must get past the formerly failing local boundary');
 assert.equal(terminal.stopReason,'error','simulated transport refusal must not become approval');
 const entry={q,mocked_dispatches:dispatches,mocked_transport_error:terminal.errorMessage,raw_tool_chars:message.content[0].text.length,raw_valid:raw.valid,projected_valid:after.valid,projected_errors:after.errors,projected_text_chars:projected.context.messages[0].content.length,projected_utf8_bytes:Buffer.byteLength(JSON.stringify(projected)),max_output_tokens:projected.options.maxTokens,tool_contract_version:frozen.tool_contract_version,review_context_hash:frozen.review_context_hash,projected_hash:canonicalSha256(projected),json_review:projected.context.systemPrompt.includes('JSON'),supplier_calls:0};
 results.push(entry); console.log(entry);
 if(raw.valid||!after.valid)process.exitCode=1;
}
writeFileSync(new URL('replay-results.json',import.meta.url),JSON.stringify(results,null,2));
