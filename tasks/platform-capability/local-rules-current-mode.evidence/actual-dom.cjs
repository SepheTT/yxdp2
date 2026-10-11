// Render a white-listed, masked projection of the actual four reports.
const path=require('node:path'),fs=require('node:fs'),assert=require('node:assert/strict');
const here=__dirname,root=path.resolve(here,'../../..');
const React=require(path.join(root,'frontend/node_modules/react'));
const {renderToStaticMarkup}=require(path.join(root,'frontend/node_modules/react-dom/server'));
const {CheckItemsReport}=require(path.join(root,'frontend/src/components/skill-run/CheckItemsReport.tsx'));
globalThis.React=React;
const reports=JSON.parse(fs.readFileSync(path.join(here,'live-dom-input.json'),'utf8'));
const outcomes=reports.map((report,index)=>{
 const html=renderToStaticMarkup(React.createElement(CheckItemsReport,{report}));
 const rules=report.items.flatMap(item=>item.basis).filter(b=>b.role==='local_rule_original');
 assert.ok(rules.length>0);assert.match(html,/对象原文/);assert.match(html,/本院规则原文/);
 for(const rule of rules)assert.ok(html.includes(`${rule.rule_id} · 技能版本 ${rule.skill_version_id}`));
 const blocks=[...html.matchAll(/<div><p>本院规则原文[\s\S]*?<\/blockquote>([\s\S]*?)<\/div>/g)].map(x=>x[0]);
 assert.equal(blocks.length,rules.length);
 for(const block of blocks)assert.doesNotMatch(block,/第.*页|page=|查看补充原文|下载原文件/);
 const guide=report.items.some(i=>i.basis.some(b=>b.role==='reference_original'));
 if(guide)assert.match(html,/指南·说明书原文/);
 fs.writeFileSync(path.join(here,`actual-report-${index+1}.html`),html);
 return {sample_index:index+1,local_rule_rows:rules.length,guide_separate_label:guide,no_rule_pdf_location:true};
});
fs.writeFileSync(path.join(here,'actual-dom.json'),JSON.stringify({passed:true,samples:outcomes},null,2));
console.log(JSON.stringify({passed:true,samples:reports.length,rule_rows:outcomes.reduce((n,x)=>n+x.local_rule_rows,0)}));
