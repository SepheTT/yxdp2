"""Readable text of a saved web page: markup, scripts and site navigation dropped."""
import re
from html.parser import HTMLParser

_SKIP = {"script", "style", "noscript", "head", "nav", "header", "footer", "form", "button", "select", "iframe", "svg", "template"}
_BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "article", "dd", "dt", "ul", "ol", "blockquote", "hr"}
_CHROME = re.compile(r"(?i)(?:^|[\s_-])(?:nav|navbar|menu|header|footer|breadcrumb|toolbar|sidebar|topbar|banner)(?:$|[\s_-])|navigation")
_TABLE = {"table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption", "colgroup", "col"}
_VOID = {"br", "hr", "img", "meta", "link", "input", "area", "base", "col", "embed", "source", "track", "wbr"}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.stack, self.skip = [], [], 0

    def handle_starttag(self, tag, attrs):
        if tag in _BLOCK:
            self.parts.append("\n")
        elif tag in {"td", "th"}:
            self.parts.append(" ")
        if tag in _VOID:
            return
        # Site chrome is marked by its container, not by being a link: a link
        # inside the document body (a listed contraindication) is kept.
        # Inside a table, class names such as "table-header" describe the table.
        in_table = any(t.split("#")[0] == "table" for t in self.stack) or tag in _TABLE
        marker = " ".join(v or "" for k, v in attrs if k in {"class", "id", "role"})
        skip = tag in _SKIP or (not in_table and bool(_CHROME.search(marker)))
        self.stack.append(tag)
        if skip:
            self.skip += 1
            self.stack[-1] = tag + "#skip"

    def handle_endtag(self, tag):
        if tag in _VOID:
            return
        while self.stack:
            top = self.stack.pop()
            if top.endswith("#skip"):
                self.skip -= 1
            if top.split("#")[0] == tag:
                break
        if tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_text(source: str) -> str:
    parser = _Text()
    parser.feed(source)
    parser.close()
    lines = [re.sub(r"[ \t　\xa0]+", " ", line).strip() for line in "".join(parser.parts).split("\n")]
    return "\n".join(line for line in lines if line)
