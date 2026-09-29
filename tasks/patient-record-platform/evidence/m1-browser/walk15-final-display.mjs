// Final trial display check: unverified notice, handwriting notice, partial notice (history replay).
import { open, BASE, OUT } from './lib.mjs';
const S = { q10: 'e3cb2cb3-cdf1-48a3-9448-ad02eb9100b7', q02: '2ae92728-c4c9-4d12-a3fb-cd28b0429378' };
const { browser, page } = await open('prp_member_a');
try {
  for (const [k, sid] of Object.entries(S)) {
    await page.goto(`${BASE}/chat/${sid}`); await page.waitForTimeout(4000);
    const text = await page.locator('body').innerText();
    const has = (s) => text.includes(s);
    console.log(k, JSON.stringify({ unverified: has('未经独立核验'), partial: has('部分内容未经核实'),
      handwriting: has('引用原文含未识别的手写内容'), marker: has('手写内容未识别'), viewPage: has('看原页') }));
    await page.screenshot({ path: `${OUT}walk17-${k}.png`, fullPage: true });
  }
} finally { await browser.close(); }
