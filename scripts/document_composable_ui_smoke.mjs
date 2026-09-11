// Real UI + network check. Credentials arrive over stdin, never in captures.
// No request interception, fixtures, automatic question retries or DB writes.
import fs from 'node:fs';
import path from 'node:path';
import {createRequire} from 'node:module';
const require = createRequire(new URL('../frontend/package.json', import.meta.url));
const {chromium} = require('@playwright/test');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const out = path.resolve(process.argv[2]);
fs.mkdirSync(out, {recursive: true});
const save = (name, value) => fs.writeFileSync(path.join(out, name), typeof value === 'string' ? value : JSON.stringify(value, null, 2), {flag:'wx'});
const browser = await chromium.launch({channel:'chrome',headless:true});
const page = await browser.newPage({viewport:{width:1440,height:1050}});
const cdp = await page.context().newCDPSession(page);
await cdp.send('Network.enable');
await cdp.send('Network.setCacheDisabled', {cacheDisabled:true});
page.setDefaultTimeout(60000);
try {
  await page.goto(input.baseUrl + '/login');
  await page.getByPlaceholder('请输入用户名').fill(input.username);
  await page.getByPlaceholder('请输入密码').fill(input.password);
  await page.getByRole('button', {name:'登录',exact:true}).click();
  await page.waitForURL(url => !url.pathname.startsWith('/login'));
  if (input.sessionId) {
    await page.goto(input.baseUrl + '/chat/' + input.sessionId);
  } else {
  await page.goto(input.baseUrl + '/library?file_id=' + input.fileId);
  const creation = page.waitForResponse(r=>r.request().method()==='POST' && r.url().includes('/files/'+input.fileId+'/chat-session'));
  await page.getByTestId('library-document-ask-primary').click();
  const created = await creation;
  save('create-session.json', {status:created.status(),request:created.request().postDataJSON(),response:await created.json()});
  if (!created.ok()) throw new Error('Session creation HTTP '+created.status());
  }
  await page.waitForURL(/\/chat\/[a-z0-9-]+$/);
  const sessionId = new URL(page.url()).pathname.split('/').at(-1);
  save('identity.json', {sessionId,url:page.url(),fileId:input.fileId,startedAt:new Date().toISOString(),capture:'real browser network, not provider wire'});
  console.log('SESSION',sessionId);
  await page.getByTestId('document-source-qa-mode').filter({hasText:'原生资料问答'}).waitFor();
  for (const [index,question] of input.questions.entries()) {
    const started=Date.now();
    const reply=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith(`/sessions/${sessionId}/messages`), {timeout:600000});
    await page.getByRole('textbox',{name:'消息',exact:true}).fill(question);
    await page.getByRole('button',{name:'发送消息',exact:true}).click();
    const response=await reply;
    save(`turn-${index+1}-request.json`,{sessionId,question,body:response.request().postDataJSON(),startedAt:new Date(started).toISOString()});
    save(`turn-${index+1}-sse.txt`,await response.text());
    save(`turn-${index+1}-result.json`,{status:response.status(),elapsedMs:Date.now()-started});
    if(!response.ok()) throw new Error('Message HTTP '+response.status());
    await page.getByRole('button',{name:'发送消息',exact:true}).waitFor();
    save(`turn-${index+1}-dom.txt`,await page.locator('body').innerText());
    await page.screenshot({path:path.join(out,`turn-${index+1}-page.png`),fullPage:true});
    console.log('TURN',index+1,'finished',Date.now()-started,'ms');
  }
  const history=page.waitForResponse(r=>r.status()===200 && r.request().method()==='GET' && new URL(r.url()).pathname.endsWith(`/chat/sessions/${sessionId}`));
  await page.reload();
  save('history.json',await (await history).json());
  await page.getByTestId('document-source-qa-mode').filter({hasText:'原生资料问答'}).waitFor();
  await page.getByTestId('document-answer-feedback').first().waitFor();
  if (input.inspectSources) {
    const sources = page.getByTestId('composable-evidence-source');
    const tables = sources.filter({has:page.getByTestId('controlled-table-readable-view')});
    const source = await tables.count() ? tables.first() : sources.first();
    if (await source.getAttribute('open') === null) {
      await source.locator(':scope > summary').click();
    }
    if (await source.getByTestId('controlled-table-readable-view').count()) {
      await source.getByTestId('controlled-table-readable-view').waitFor();
    }
    save('expanded-source-dom.txt',await source.innerText());
    await page.screenshot({path:path.join(out,'expanded-source-page.png'),fullPage:true});
    const download = page.waitForEvent('download');
    await page.getByRole('button',{name:'导出已发布版本',exact:true}).first().click();
    const artifact = await download;
    await artifact.saveAs(path.join(out,'published-export.txt'));
    save('export-record.json',{suggestedFilename:artifact.suggestedFilename(),at:new Date().toISOString()});
  }
  save('reload-dom.txt',await page.locator('body').innerText());
  await page.screenshot({path:path.join(out,'reload-page.png'),fullPage:true});
  console.log('DONE',page.url());
} catch(error) {
  save('failure.json',{message:String(error),at:new Date().toISOString(),url:page.url()});
  save('failure-dom.txt',await page.locator('body').innerText().catch(()=>''));
  await page.screenshot({path:path.join(out,'failure-page.png'),fullPage:true}).catch(()=>{});
  console.error(String(error));
  process.exitCode=1;
} finally { await browser.close(); }
