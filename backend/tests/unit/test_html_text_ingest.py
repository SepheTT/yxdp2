"""Saved web pages are indexed as their readable text, not raw markup."""
import tempfile
import unittest
from pathlib import Path

from app.parsing.html_text import html_text
from app.parsing.non_pdf_parser import parse_non_pdf_document

PAGE = """<!DOCTYPE html><html><head><title>甲硝唑片说明书</title><script>var a='<b>x</b>';</script>
<style>.x{}</style></head><body><nav><a href="/">首页</a></nav>
<ul class="top-menu"><li><a href="/a" onclick="_paq.push(['trackEvent'])">咨询服务</a></li></ul>
<div class="manual"><p>【适应症】 本品用于治疗厌氧菌感染。</p><table class="table-header-wrap"><tr class="table-header"><th>人群</th><th>剂量</th></tr><tr><td>成人</td><td>0.4g&nbsp;每日3次</td></tr></table>
<p>【禁忌】</p><ul><li><a href="/k">严重肾功能不全者禁用</a></li></ul><p>【贮藏】遮光，密封<br>在30℃以下保存。</p><p>详见<a href="/x">链接内文字</a>。</p></div><footer>版权所有</footer></body></html>"""


class HtmlTextTests(unittest.TestCase):
    def test_markup_scripts_and_navigation_are_dropped(self):
        text = html_text(PAGE)
        self.assertEqual(text.split('\n'), ['【适应症】 本品用于治疗厌氧菌感染。', '人群 剂量', '成人 0.4g 每日3次',
                                            '【禁忌】', '严重肾功能不全者禁用', '【贮藏】遮光，密封', '在30℃以下保存。', '详见链接内文字。'])
        for noise in ('<', 'onclick', 'trackEvent', '咨询服务', '首页', '版权所有', 'var a'):
            self.assertNotIn(noise, text)

    def test_ingest_uses_readable_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / '甲硝唑片-远大医药-0.2g.html'
            path.write_text(PAGE, encoding='utf-8')
            parsed = parse_non_pdf_document(path)
        self.assertIn('【贮藏】遮光，密封', parsed.text)
        self.assertNotIn('onclick', parsed.text)


if __name__ == '__main__':
    unittest.main()
