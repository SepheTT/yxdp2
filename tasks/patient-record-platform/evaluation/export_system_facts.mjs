// 用法：node export_system_facts.mjs <输出目录> <样例>=<版本ID> ...
// 通过开发环境 API（管理员会话，只读）导出某版本当前已发布的全部事实，格式与 system-facts-r18 一致，供 score_m4.py 使用。
import fs from 'node:fs';
import { open, BASE } from '../evidence/m1-browser/lib.mjs';
const [outDir, ...pairs] = process.argv.slice(2);
fs.mkdirSync(outDir, { recursive: true });
const { browser, page } = await open('prp_admin');
try {
  await page.goto(`${BASE}/patient-records`);
  for (const pair of pairs) {
    const [sample, version] = pair.split('=');
    const facts = [];
    for (let n = 1; ; n++) {
      const d = await page.evaluate(async (u) => { const t = localStorage.getItem('auth_token');
        const r = await fetch(u, { headers: { Authorization: `Bearer ${t}` } }); if (!r.ok) throw new Error('HTTP ' + r.status); return (await r.json()).data; },
        `/api/v1/patient-records/versions/${version}/facts?page_size=200&page=${n}`);
      for (const f of d.items) facts.push({
        fields: f.fields, fact_id: f.fact_id, page_no: f.sources?.[0]?.page_no ?? null, quality: f.quality,
        sources: (f.sources || []).map((s) => ({ row_no: s.row_no ?? null, excerpt: s.excerpt, page_no: s.page_no, unit_id: s.unit_id, document_type: s.document_type ?? null })),
        dimension: f.dimension, normalized: f.normalized || {}, occurrence_id: f.occurrence_id ?? null });
      if (n * d.page_size >= d.total) break;
    }
    fs.writeFileSync(`${outDir}/${sample}.json`, JSON.stringify(facts, null, 1));
    console.log(sample, version, facts.length, 'facts');
  }
} finally { await browser.close(); }
