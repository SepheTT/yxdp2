import assert from 'node:assert/strict';
import {test} from 'node:test';
import React from 'react';
// @ts-expect-error no server declarations in this workspace
import {renderToStaticMarkup} from 'react-dom/server';
import {EnhancedVerificationStatus, VerificationStatus} from './PublicationNotice';
Object.assign(globalThis,{React});

for (const verification of ['performed','incomplete','unknown',undefined]) {
  for (const outcome of ['verified','published_with_notice','unverified_with_notice','withheld',undefined]) {
    test(`extra review ${verification} and source support ${outcome} remain distinct and consistent`,()=>{
      const html=renderToStaticMarkup(<><EnhancedVerificationStatus verification={verification}/><VerificationStatus outcome={outcome}
        issues={outcome==='published_with_notice'?[{segment_id:'segment-1',verdict:'unknown',reason:'缺原文',missing_evidence:'原文'}]:[]}/></>);
      assert.ok(!html.includes('未经独立核验'));
      assert.ok(!html.includes('模型核查'));
      if(verification==='performed') assert.ok(html.includes('已额外核对，范围见回答中的标记'));
      else if(verification==='incomplete') assert.ok(html.includes('额外核对未完成，请查看原文'));
      else assert.ok(html.includes('尚未确认是否额外核对，请查看原文'));
      if(outcome==='published_with_notice') assert.ok(html.includes('部分内容未核实（1 处），请核对原文'));
      else if(outcome==='verified') assert.ok(html.includes('回答与所引原文已核对'));
      else if(outcome==='withheld') assert.ok(html.includes('内容未发布'));
      else assert.ok(html.includes('尚未确认全部内容都有原文支持'));
    });
  }
}
