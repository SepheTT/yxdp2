#!/usr/bin/env node
// Actual current ordinary-Chat page. No question/model call, fixture response,
// route interception or document mutation. Feedback is exercised and cancelled;
// it is a technical check, not a doctor's quality approval.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { chromium } = require('playwright');

(async () => {
  const comparison = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
  const out = path.resolve(process.argv[3]);
  fs.mkdirSync(out, {recursive:true});
  const expected = comparison.publications[0];
  assert(expected && comparison.integrity_verified);
  const browser = await chromium.launch({headless:true, executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  const page = await browser.newPage({viewport:{width:1440,height:1050},acceptDownloads:true});
  const records = {classification:'actual ordinary Chat DOM/history/feedback/export; no model or new user turn',
    session_id:comparison.session_id, message_id:comparison.message_id, requests:[], history:[], feedback:[], errors:[], checks:{}};
  const pending = [];
  page.on('pageerror', e => records.errors.push(String(e)));
  page.on('request', r => { if(r.url().includes('/api/v1/chat/sessions/'+comparison.session_id))
    records.requests.push({method:r.method(),url:r.url(),body:r.method()==='PUT'?r.postData():null}); });
  page.on('response', r => {
    if(!r.url().includes('/api/v1/chat/sessions/'+comparison.session_id))return;
    if(r.request().method()==='GET' && r.url().split('?')[0].endsWith(comparison.session_id))
      pending.push(r.json().then(body=>records.history.push({status:r.status(),body})).catch(()=>{}));
    if(r.request().method()==='PUT' && r.url().includes('/document-feedback'))
      pending.push(r.json().then(body=>records.feedback.push({status:r.status(),body})).catch(()=>{}));
  });
  const selector=`[data-testid="composable-evidence-publication"][data-publication-hash="${expected.publication_hash}"]`;
  try {
    await page.goto('http://127.0.0.1:3000/chat/'+comparison.session_id,{waitUntil:'domcontentloaded',timeout:90000});
    const publication=page.locator(selector); await publication.waitFor({state:'visible',timeout:60000});
    assert.equal(await publication.getAttribute('data-publication-hash'),expected.publication_hash);
    for(const segment of expected.segments)assert((await page.locator('body').innerText()).includes(segment.text));
    records.excerpts=[];
    for(let i=0;i<expected.excerpts.length;i++){
      const e=expected.excerpts[i], unit=publication.locator('[data-testid="composable-evidence-source"]').nth(i),pre=unit.locator('pre').first();
      if(!(await unit.getAttribute('open')!==null))await unit.locator(':scope > summary').click();
      assert.equal(await unit.getAttribute('data-source-ref'),e.source_ref);
      const text=await pre.textContent();
      assert.equal(text,e.source_type==='table_row'&&e.structural_ref?.table_context_binding?.display?'线性原文：\n'+e.text:e.text);
      assert.equal(await pre.getAttribute('data-content-hash'),e.content_hash);
      assert.equal(await pre.locator('a,img,script,style,iframe').count(),0);
      const display=await unit.innerText(),owner=e.document||expected.document;
      assert(display.includes(owner.document_title));assert(display.includes('第 '+e.page_no+' 页'));
      records.excerpts.push({source_ref:e.source_ref,content_hash:e.content_hash,text,display});
    }
    const card=publication.locator('../..'); const feedback=card.getByRole('button',{name:'正确',exact:true});
    assert.equal(await feedback.getAttribute('aria-pressed'),'false');
    await feedback.click(); await page.waitForFunction(() => [...document.querySelectorAll('button')].some(e=>e.textContent==='正确'&&e.getAttribute('aria-pressed')==='true'));
    await feedback.click(); await page.waitForFunction(() => [...document.querySelectorAll('button')].some(e=>e.textContent==='正确'&&e.getAttribute('aria-pressed')==='false'));
    const downloaded=page.waitForEvent('download'); await card.getByRole('button',{name:'导出已发布版本',exact:true}).click();
    const download=await downloaded; await download.saveAs(path.join(out,'published-export.txt'));
    records.export=fs.readFileSync(path.join(out,'published-export.txt'),'utf8');
    // The established export endpoint emits the committed publication body,
    // not the parent Chat's mechanical "资料结果" heading or unrelated prose.
    assert.equal(records.export,expected.body_markdown);
    records.dom_before_reload=await page.locator('body').innerText();
    await page.screenshot({path:path.join(out,'answer-and-full-sources.png'),fullPage:true});
    await page.reload({waitUntil:'domcontentloaded'});await publication.waitFor({state:'visible'});
    assert.equal(await publication.getAttribute('data-publication-hash'),expected.publication_hash);
    for(const segment of expected.segments)assert((await page.locator('body').innerText()).includes(segment.text));
    await Promise.all(pending);
    assert(records.history.length>=2 && records.history.every(r=>r.status===200));
    assert(records.history.every(r=>r.body.messages.some(m=>m.id===comparison.message_id&&m.content===comparison.final_text&&JSON.stringify(m).includes(expected.publication_hash))));
    assert.equal(records.errors.length,0);
    assert.equal(records.requests.filter(r=>r.method==='POST'&&r.url().endsWith('/messages')).length,0);
    assert.equal(records.feedback.filter(r=>r.status===200).length,2);
    assert.equal(await page.locator('[data-testid="controlled-output-mode-selector"]').count(),0);
    records.checks={same_publication:true,all_segments:true,all_full_sources:true,literal_text:true,
      source_identity_page:true,feedback_saved_then_cancelled:true,export_same_publication_body:true,
      reload_same_publication:true,ordinary_chat_no_exclusive_selector:true,no_new_question:true};
    records.passed=true;
  } catch(e){ records.failure=String(e.stack||e);process.exitCode=1; }
  finally {
    await Promise.all(pending);fs.writeFileSync(path.join(out,'page-record.json'),JSON.stringify(records,null,2));
    await browser.close();
  }
  console.log(JSON.stringify({passed:records.passed,checks:records.checks,failure:records.failure}));
})().catch(e=>{console.error(e);process.exitCode=1;});
