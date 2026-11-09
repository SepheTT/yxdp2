/* Explicitly requested browser test; uses the repository's existing Playwright dependency. */
const {chromium}=require('../../frontend/node_modules/playwright');
const fs=require('node:fs');
const assert=require('node:assert/strict');
const path=require('node:path');
const root=path.resolve(__dirname,'../..');
const output=path.join(root,'output/playwright');
async function run(){
  const address=fs.readFileSync('/tmp/b1-burden-ui/address.txt','utf8');
  const browser=await chromium.launch({channel:'chrome',headless:true});
  const page=await browser.newPage({viewport:{width:1440,height:1100}});
  const errors=[],foreign=[],actions=[];
  page.on('pageerror',e=>errors.push(String(e)));
  page.on('console',m=>{if(m.type()==='error'&&!m.text().includes('favicon'))errors.push(m.text());});
  await page.route('**/*',route=>{if(route.request().url().startsWith(address))return route.continue();foreign.push(route.request().url());return route.abort();});
  try{
    await page.goto(address);
    await page.getByRole('heading',{name:'B1 隔离合成稿工程验收'}).waitFor();
    for(const [kind,total,confirmations,answers] of [['ppi',696,36,88],['lab',578,38,78]]){
      if(kind==='lab')await page.getByRole('combobox',{name:'合成答题包'}).selectOption('lab');
      for(let index=0;index<confirmations;index++){
        const status=page.getByRole('status').filter({hasText:'本次预置候选'});
        await status.filter({hasText:`本次预置候选 ${index+1}/${confirmations}`}).waitFor();
        const opener=page.getByRole('button',{name:'展开本表完整回读与采用名单',exact:true});
        await opener.waitFor();
        assert.equal(await page.getByRole('button',{name:/我确认本表所列回答/}).count(),0,'closed list cannot authorize a table');
        // Observe each changed page before operating its controls.
        const before=await page.locator('main').ariaSnapshot();
        assert.match(before,/展开本表完整回读与采用名单/);
        await opener.click();actions.push({kind,index,action:'open_complete_readback'});
        const preview=page.getByLabel('本表确认预览');await preview.waitFor();
        assert.equal(await preview.getByRole('table',{name:'本表完整采用及例外名单'}).count(),1);
        const title=await page.getByLabel('当前主题表').getByRole('heading',{level:2}).innerText();
        if(title.includes('没有记载')){
          const rows=await preview.getByRole('table').getByRole('row').count();assert.equal(rows,kind==='ppi'?8:10);
          fs.writeFileSync(path.join(output,`b1-burden-${kind}-list.txt`),await preview.ariaSnapshot());
          await preview.scrollIntoViewIfNeeded();
          await page.screenshot({path:path.join(output,`b1-burden-${kind}-desktop.png`)});
          await page.setViewportSize({width:390,height:844});await preview.scrollIntoViewIfNeeded();
          await page.screenshot({path:path.join(output,`b1-burden-${kind}-mobile.png`)});
          await page.setViewportSize({width:1440,height:1100});
        }
        const shape=page.getByRole('heading',{name:'从空白选择结果样式'});
        if(await shape.count()){
          await page.getByRole('combobox',{name:'输出结构',exact:true}).selectOption('row');
          await page.getByRole('combobox',{name:'展示范围',exact:true}).selectOption('all');
          await page.getByRole('button',{name:'添加空白栏目',exact:true}).click();
          await page.getByRole('textbox',{name:'栏目名称 1',exact:true}).fill('合成内容');
          await page.getByRole('button',{name:'我确认输出表回答、出处适用范围、完整名单与样式',exact:true}).click();
        }else await preview.getByRole('button',{name:/我确认本表所列回答/}).click();
        actions.push({kind,index,action:'confirm_one_family',title});
        await status.filter({hasText:`内容确认 ${index+1} 次`}).waitFor();
        if(index<confirmations-1){await page.getByRole('button',{name:'载入下一张预先编写的合成候选表',exact:true}).click();actions.push({kind,index,action:'load_next_authored_candidate'});}
      }
      await page.getByRole('button',{name:'保存完整草稿（隔离工程验收）',exact:true}).click();
      await page.getByRole('status').filter({hasText:'隔离合成完整草稿已保存'}).waitFor();
      const text=await page.getByRole('status').filter({hasText:'本次预置候选'}).innerText();
      assert.match(text,new RegExp(`内容确认 ${confirmations} 次`));assert.match(text,new RegExp(`独立答案 ${answers} 份`));assert.match(text,new RegExp(`覆盖 ${total}/${total}`));
      actions.push({kind,action:'complete_save',observed:text});
      await page.reload();await page.getByRole('status').filter({hasText:'隔离合成完整草稿已保存'}).waitFor();
      await page.screenshot({path:path.join(output,`b1-burden-${kind}-complete.png`)});
      console.log(kind,'browser component path:',confirmations,'content confirmations;',answers,'independent answers;',total,'leaves; complete save and reopen passed');
    }
    assert.deepEqual(foreign,[],'no model, production API or external network request');
    assert.deepEqual(errors,[],'no browser page/console errors');
    fs.writeFileSync(path.join(root,'tasks/b1-authoring/burden-browser-actions.json'),JSON.stringify({evidence:'isolated production components with preauthored synthetic package, not real member or human acceptance',actions,errors,foreign},null,2)+'\n');
  }finally{await browser.close();}
}
run().catch(e=>{console.error(e);process.exitCode=1;});
