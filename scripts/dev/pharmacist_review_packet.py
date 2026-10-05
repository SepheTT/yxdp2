#!/usr/bin/env python3
"""Export pharmacist spot-check packets without application imports or model calls.

Requires psycopg and Node with @oai/artifact-tool (Codex runtime dependency).
All artifacts, including temporary workbook inputs, stay under OUTPUT_ROOT.
PPI labels join frozen prescription fields.serial to label 序号, never row order.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from html import escape
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid

OUTPUT_ROOT = Path.home() / ".yxdp2/pharmacist-review"
DSN = "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review"
PROFILE = "ppi_table_review/v1"
REVIEW_CHOICES = ["同意", "不同意", "部分同意"]
L7_HEADERS = ["样本", "问题编号", "问题点", "结论", "药师意见", "备注"]
PPI_HEADERS = ["序号", "处方编号", "比较", "Claude判定", "Claude理由", "工作流判定",
               "问题（不合理/需人工）", "指南依据", "已查无问题", "不适用", "工作流建议",
               "13项完整明细", "关键依据缺失", "同类处方结论不一致", "药师意见", "备注"]
CHECK_NAMES = {"indication": "适应证", "conditional_indication": "条件/预防适应证", "drug_choice": "药物选择",
               "dose": "剂量", "frequency": "频次", "route": "途径", "duration": "疗程/供药天数",
               "diluent_admin": "溶媒", "duplicate": "重复用药", "ddi_clopidogrel": "与氯吡格雷相互作用",
               "ddi_other": "其他相互作用", "gastroprotection": "胃黏膜保护", "pediatric_special": "儿童用药"}


def plain(value):
    """Pharmacist-facing wording: no internal jargon."""
    value = text(value).replace("宿主", "系统")
    return re.sub(r"[；;，,]?\s*[（(]?院外/其他处方用药未知[）)]?", "", value).strip()


def not_applicable(check):
    reason = text(check.get("reason"))
    return check.get("assessability") == "not_applicable" or any(
        w in reason for w in ("不适用", "未开具相关药物", "无需溶媒", "无抗栓/NSAIDs"))

# Presentation only: never change the persisted evidence/review verdicts.
STATUS_LABELS = {
    "partial": "部分核对", "verified": "已核对", "unverified": "未核实",
    "source_verified": "出处已核对", "matched": "正文引用已匹配",
    "pending_pharmacist_review": "待药师审核", "unreferenced_mentions": "含未核实内容",
    "not_found": "未找到依据", "not_provided": "未提供", "complete": "完整",
    "transcribed": "已转录", "pending": "待处理", "failed": "失败",
    "running": "处理中", "success": "已完成", "succeeded": "已完成",
    "not_checked": "未检查", "not_applicable": "不适用", "no_concern": "未见可疑",
}
FIELD_STATUS_LABELS = {
    "record_evidence_status": {"verified": "病历原文已核对", "partial": "病历原文部分核对",
                               "unverified": "病历原文未核实"},
    "basis_status": {"verified": "指南出处已核对", "source_verified": "指南出处已核对",
                     "unverified": "指南出处未核实", "not_found": "未找到指南依据"},
    "analysis_completion": {"partial": "分析部分完成", "complete": "分析完成"},
    "ledger_status": {"partial": "台账部分核对", "complete": "台账完整"},
}
STATUS_PATTERN = re.compile(r"(?<![\w])(" + "|".join(
    sorted(STATUS_LABELS, key=len, reverse=True)) + r")(?![\w])")
CITATION_TOKEN = re.compile(
    r"\{(?P<brace_kind>fact|basis):(?P<brace_id>[^{}]+)\}"
    r"|\[(?:(?P<bracket_kind>fact|basis|source):(?P<bracket_id>[^\]]+)"
    r"|(?P<raw_fact>m_[^\]]+))\]"
    r"|(?P<bare_fact>\bm_[a-f0-9]{16,}\b)")
ISSUE_FIELDS = [("problem", "问题点"), ("trigger", "触发条件"),
                ("reasoning", "推理链路"), ("recommendation", "建议")]


def status_label(value, field=None):
    return FIELD_STATUS_LABELS.get(field, {}).get(value, STATUS_LABELS.get(value, "状态未识别"))


def display_text(value):
    """Translate known enums even inside nested gap/quality metadata."""
    return STATUS_PATTERN.sub(lambda m: STATUS_LABELS[m[0]], text(value))


def token_identity(match):
    kind = match["brace_kind"] or match["bracket_kind"] or "fact"
    return ("basis" if kind == "source" else kind,
            match["brace_id"] or match["bracket_id"] or match["raw_fact"] or match["bare_fact"])


def excerpt_identity(ref):
    return tuple(text(v) for v in (
        ref.get("document_id") or ref.get("document_name") or ref.get("document_title"),
        ref.get("page_no"), ref.get("location"), ref.get("excerpt") or ref.get("quote")))


class PacketError(Exception):
    """Only fixed, content-free error codes may cross the CLI boundary."""


def require(condition, code):
    if not condition:
        raise PacketError(code)


def parse_json(value):
    return json.loads(value) if isinstance(value, str) else value


def text(value):
    if value is None or value == "":
        return "未提供"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, indent=2)
    return str(value)


def h(value):
    return escape(text(value), quote=True)


def private_path(path):
    """Reject repo destinations and symlink escapes, including the root itself."""
    path = Path(path).expanduser()
    root = OUTPUT_ROOT.absolute()
    require(root.resolve() == root, "output_root_symlink")
    resolved = path.resolve()
    require(resolved == root or root in resolved.parents, "output_outside_private_root")
    return resolved


def new_packet_dir(kind, destination=None):
    base = private_path(destination or OUTPUT_ROOT)
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(base, 0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    directory = private_path(base / f"{kind}-{stamp}-{uuid.uuid4().hex[:8]}")
    directory.mkdir(mode=0o700)
    return directory


def write_private(path, content):
    path = private_path(path)
    # Exclusive creation avoids overwriting completed pharmacist annotations.
    with path.open("x", encoding="utf-8") as handle:
        os.chmod(path, 0o600)
        handle.write(content)


@contextmanager
def read_database():
    # No app config import: in particular, this script never loads .env.
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(DSN, autocommit=True, row_factory=dict_row,
                         options="-c default_transaction_read_only=on") as conn:
        conn.execute("SET default_transaction_read_only=on")
        require(conn.execute("SHOW default_transaction_read_only").fetchone()[
            "default_transaction_read_only"] == "on", "database_not_read_only")
        with conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            yield conn


def load_l7(conn, path):
    grouped = {}
    seen = set()
    for line in Path(path).expanduser().read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split()
        require(len(parts) == 2, "run_list_shape")
        run_label, run_id = parts
        # The supplied real manifest uses sN-r1 / sN-r2, not repeated sN.
        # Accept that exact attempt suffix as well as a repeated sample label.
        sample = re.sub(r"-r[12]$", "", run_label)
        require(run_id not in seen, "duplicate_run_id")
        seen.add(run_id)
        row = conn.execute("SELECT output_object_json,trace_json FROM general_runs WHERE run_id=%s",
                           (run_id,)).fetchone()
        require(row is not None, "l7_run_missing")
        obj = parse_json(row["output_object_json"])
        require(isinstance(obj, dict) and all(isinstance(obj.get(k), list)
                for k in ("issues", "facts", "ledger", "gaps")), "l7_output_shape")
        if 'label_coverage_summary' not in obj:
            trace = parse_json(row.get('trace_json')) or {}
            steps = trace.get('steps', trace.get('agent_trace', {}).get('steps', []))
            summary = next((s for s in steps if s.get('step') == 'material_label_coverage'), None)
            if summary:
                obj['label_coverage_summary'] = {k:v for k,v in summary.items() if k != 'step'}
        grouped.setdefault(sample, []).append({"run_id": run_id, "run_label": run_label, "report": obj})
    require(bool(grouped), "run_list_empty")
    require(all(len(runs) == 2 for runs in grouped.values()), "two_runs_per_sample_required")
    require(all(runs[0]["report"].get("encounter_ref") == runs[1]["report"].get("encounter_ref")
                for runs in grouped.values()), "l7_sample_identity_mismatch")
    return grouped


def select_l7(runs):
    # More issues wins. On a tie, the later entry in the supplied list wins.
    index = max(range(len(runs)), key=lambda i: (len(runs[i]["report"]["issues"]), i))
    return runs[index], [run for i, run in enumerate(runs) if i != index]


CSS = """
body{font:15px/1.55 system-ui,sans-serif;color:#111;max-width:1080px;margin:24px auto;padding:0 16px}
h1{font-size:24px}h2{font-size:20px;border-bottom:1px solid #aaa}h3{font-size:17px}
p,dd,td,li{white-space:pre-wrap;overflow-wrap:anywhere}dt{font-weight:bold;margin-top:8px}
dd{margin-left:0}table{border-collapse:collapse;width:100%;margin:12px 0}
th,td{border:1px solid #bbb;padding:8px;text-align:left;vertical-align:top}th{background:#eee}
blockquote{margin:8px 0;padding-left:12px;border-left:3px solid #bbb}
.issue{margin:24px 0;border:1px solid #aaa;padding:16px}.review{border:1px solid #333;padding:12px}
.box{display:inline-block;width:12px;height:12px;border:1px solid #111;margin-right:6px}
.choice{display:inline-block;margin-right:24px}.comment{height:68px;border-bottom:1px solid #777}
.warning{font-weight:bold}.status{font-size:13px}.fact{margin:12px 0}
.citation{font-size:13px;white-space:nowrap;margin:0 2px}.footnotes{padding-left:24px}
.footnotes li{margin:12px 0;scroll-margin-top:16px}.footnotes li:target{background:#fff6d8}
details{margin:16px 0;border:1px solid #bbb;padding:12px}summary{cursor:pointer;font-weight:bold}
.technical{font-size:12px;color:#555;border-top:1px solid #bbb;margin-top:24px}
.technical h2{font-size:14px}
@page{size:A4;margin:15mm}@media print{body{margin:0;padding:0;max-width:none;font-size:10pt}
h1,h2,h3,dt{break-after:avoid}tr,.review,blockquote{break-inside:avoid}thead{display:table-header-group}
.issue{padding:10px}h2{margin-top:18px}a{color:#111;text-decoration:none}
details> :not(summary){display:block!important}
details::details-content{display:block;content-visibility:visible!important;height:auto!important}
details{border:0;padding:0}summary{display:block}}
"""


def page(title, body):
    return (f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{h(title)}</title><style>{CSS}</style></head><body>'
            f'<h1>{h(title)}</h1>{body}</body></html>')


def review_box():
    choices = "".join(f'<span class="choice"><span class="box"></span>{v}</span>'
                      for v in REVIEW_CHOICES)
    return f'<div class="review"><b>药师意见：</b>{choices}<p>备注 / 评论：</p><div class="comment"></div></div>'


def table(headers, rows, cell_html=False):
    return ('<table><thead><tr>' + ''.join(f'<th>{h(c)}</th>' for c in headers) +
            '</tr></thead><tbody>' + ''.join('<tr>' + ''.join(f'<td>{c if cell_html else h(c)}</td>'
            for c in row) + '</tr>' for row in rows) + '</tbody></table>')


def status_line(obj):
    labels = {"record_evidence_status": "病历引用状态", "basis_status": "依据状态",
              "clinical_review_status": "临床审核状态", "prose_check": "正文核实状态"}
    return "；".join(f"{label}：{status_label(obj[key], key)}"
                    for key, label in labels.items() if key in obj)


def citation_text(ref, include_identity=True):
    title = ref.get("document_name") or ref.get("document_title") or "文档标题未提供"
    locator = f"第{text(ref.get('page_no'))}页"
    if ref.get("location"):
        locator += "；位置：" + text(ref["location"])
    excerpt = ref.get("excerpt") or ref.get("quote") or "引用原文未提供"
    identity = (ref.get("document_id") or ref.get("source_ref")) if include_identity else None
    return f"{title}；{locator}" + (f" [{identity}]" if identity else "") + f"\n{excerpt}"


class IssueReferences:
    """Local labels resolve tokens; excerpt identity includes source and locator.

    Several fact ids can point at the same original order. Merge their footnote,
    retaining all supplied statuses/quality rather than upgrading verification.
    """
    def __init__(self, issue, facts, prefix):
        self.facts = facts
        self.basis = {r.get("source_ref"): r for r in issue.get("basis_refs", [])}
        self.prefix = prefix
        self.entries = {"fact": [], "basis": []}
        self.aliases = {}
        self.by_excerpt = {}
        for key, _ in ISSUE_FIELDS:
            for match in CITATION_TOKEN.finditer(str(issue.get(key) or "")):
                self.reference(*token_identity(match))
        for identity in issue.get("fact_ids", []):
            self.reference("fact", identity)
        for ref in issue.get("basis_refs", []):
            self.reference("basis", ref.get("source_ref"))

    def reference(self, kind, identity):
        alias = (kind, identity)
        if alias in self.aliases:
            return self.aliases[alias]
        fact = self.facts.get(identity) if kind == "fact" else None
        refs = fact.get("record_refs", []) if fact else []
        if kind == "basis" and identity in self.basis:
            refs = [self.basis[identity]]
        notes = []
        for ref in refs or [None]:
            if ref is not None:
                # Distinct documents/pages with identical text remain distinct.
                key = (kind, *excerpt_identity(ref))
            else:
                key = (kind, "missing", identity)
            note = self.by_excerpt.get(key)
            if note is None:
                number = len(self.entries[kind]) + 1
                note = {"label": ("原文" if kind == "fact" else "指南") + str(number),
                        "anchor": f"{self.prefix}-{kind}-{number}", "ref": ref, "facts": [], "refs": []}
                self.by_excerpt[key] = note
                self.entries[kind].append(note)
            if fact and fact not in note["facts"]:
                note["facts"].append(fact)
            if ref and ref not in note["refs"]:
                note["refs"].append(ref)
            if note not in notes:
                notes.append(note)
        self.aliases[alias] = notes
        return notes

    def labels(self, kind, identity, html=False):
        notes = self.reference(kind, identity)
        if html:
            return "".join(f'<a class="citation" href="#{n["anchor"]}">[{n["label"]}]</a>'
                           for n in notes)
        return "".join(f'[{n["label"]}]' for n in notes)

    def render(self, value, html=False):
        value = display_text(value)
        # Escape only source segments. The only inserted markup is our own link.
        parts, end = [], 0
        for match in CITATION_TOKEN.finditer(value):
            parts.append(escape(value[end:match.start()], quote=True) if html else value[end:match.start()])
            parts.append(self.labels(*token_identity(match), html=html))
            end = match.end()
        parts.append(escape(value[end:], quote=True) if html else value[end:])
        return "".join(parts)

    def footnotes(self, kind, existing=None):
        if not self.entries[kind]:
            missing = "病历事实关联未提供" if kind == "fact" else "指南引用未提供"
            return f'<p class="warning">{missing}</p>'
        items = []
        for note in self.entries[kind]:
            content = f'<b>{note["label"]}</b>'
            ref = note["ref"]
            linked = (existing or {}).get(excerpt_identity(ref)) if ref else None
            if linked:
                index, original = linked
                content += f'<p><a href="#{original["anchor"]}">见问题{index} · {original["label"]}</a></p>'
            elif ref is not None:
                content += f'<blockquote>{self.render(citation_text(ref, False), html=True)}</blockquote>'
            else:
                warning = ("病历原文引用未提供" if note["facts"] else "事实缺失") if kind == "fact" else "依据引用缺失"
                content += f'<p class="warning">{warning}</p>'
                for fact in note["facts"]:
                    content += f'<p>{self.render(fact.get("assertion"), html=True)}</p>'
            statuses = list(dict.fromkeys(status_line(f) for f in note["facts"] if status_line(f)))
            if statuses:
                content += '<p class="status">' + h("；".join(statuses)) + '</p>'
            qualities = []
            for original in note["refs"]:
                quality = {k: original[k] for k in ("quality", "recognition", "scan_origin") if k in original}
                if quality and quality not in qualities:
                    qualities.append(quality)
            for quality in qualities:
                content += f'<details class="status"><summary>技术信息：来源识别质量</summary>{self.render(quality, html=True)}</details>'
            items.append(f'<li id="{note["anchor"]}">{content}</li>')
        return '<ol class="footnotes">' + ''.join(items) + '</ol>'


def issue_text(issue, key, references, html=False):
    value = str(issue.get(key) or "未提供")
    # Mark persisted unverified mentions before replacing tokens at their offsets.
    mentions = [m for m in issue.get("unreferenced_mentions", []) if m.get("field") == key]
    starts = set()
    tokens = list(CITATION_TOKEN.finditer(value))
    for m in mentions:
        start = m.get("start")
        if isinstance(start, int) and 0 <= start < len(value):
            # An annotation inside a token must not corrupt its reference id.
            start = next((token.start() for token in tokens
                          if token.start() <= start < token.end()), start)
            starts.add(start)
    for start in sorted(starts, reverse=True):
        value = value[:start] + "【未核实】" + value[start:]
    return references.render(value, html=html)


def l7_html(sample, primary, secondary):
    report = primary["report"]
    facts = {f["fact_id"]: f for f in report["facts"]}
    body = f'<p>样本：{h(sample)}；问题数：{len(report["issues"])}</p>'
    body += '<h2>说明书覆盖统计</h2>' + label_coverage_html(report)
    body += f'<p class="status">{h(status_line(report))}</p><h2>问题逐项复核</h2>'
    rows, fact_links = [], {}
    for index, issue in enumerate(report["issues"], 1):
        require(bool(issue.get("issue_id")), "issue_id_missing")
        references = IssueReferences(issue, facts, f"issue-{index}")
        body += f'<section class="issue"><h3>问题 {h(issue["issue_id"])}</h3>'
        body += f'<p class="status">{h(status_line(issue))}</p><dl>'
        for key, label in ISSUE_FIELDS:
            body += f'<dt>{label}</dt><dd>{issue_text(issue, key, references, html=True)}</dd>'
        body += '</dl><h3>病历原文</h3>' + references.footnotes("fact")
        body += '<h3>指南引用</h3>' + references.footnotes("basis")
        if not issue.get("basis_refs") and references.entries["basis"]:
            body += '<p class="warning">指南引用未提供</p>'
        body += review_box() + '</section>'
        for (kind, identity), notes in references.aliases.items():
            if kind == "fact" and identity not in fact_links:
                fact_links[identity] = (index, notes)
        rows.append([sample, issue["issue_id"], issue_text(issue, "problem", references),
                     issue_text(issue, "recommendation", references) + "\n" + status_line(issue), "", ""])
    if not report["issues"]:
        body += '<p>无问题条目；仍需核对未检查台账和缺口。</p>'
    # Appendix resolver also prevents legacy tokens leaking through ledger/gaps.
    appendix = IssueReferences({"fact_ids": list(facts)}, facts, "appendix")
    body += '<details class="appendix" id="ledger"><summary>逐药检查台账</summary><div>'
    body += f'<p>台账状态：{h(status_label(report.get("ledger_status"), "ledger_status"))}</p>'
    for label, predicate in [
        ("已检查", lambda v: v not in ("not_checked", "not_applicable")),
        ("未检查（含原因）", lambda v: v == "not_checked"),
        ("不适用（单列）", lambda v: v == "not_applicable")]:
        entries = [e for e in report["ledger"] if predicate(e["verdict"])]
        body += f'<h3>{label}：{len(entries)} 项</h3>'
        ledger_rows = []
        for entry in entries:
            verdict = {"no_concern": "未见可疑", "not_checked": "未检查", "not_applicable": "不适用"}.get(
                entry["verdict"], entry["verdict"].replace("issue:", "见问题 "))
            ledger_rows.append([appendix.render(v, html=True) for v in
                               [entry.get("name"), entry.get("entry_id"), entry.get("source_role"),
                                verdict, entry.get("reason"), entry.get("category_code", "—")]])
        body += table(["药品", "条目编号", "来源", "结论", "原因", "不适用类别"], ledger_rows, cell_html=True)
    body += '</div></details><details class="appendix" id="gaps"><summary>信息缺口</summary><div>'
    body += f'<p>分析完成状态：{h(status_label(report.get("analysis_completion"), "analysis_completion"))}</p>'
    body += table(["缺口代码", "详情", "关联事实"], [[appendix.render(g.get("code"), html=True),
        appendix.render({k: v for k, v in g.items() if k not in ("code", "fact_ids")}, html=True),
        "、".join(appendix.labels("fact", identity, html=True) for identity in g.get("fact_ids", []))]
        for g in report["gaps"]], cell_html=True)
    body += f'<h3>缺失台账条目</h3><p>{appendix.render(report.get("ledger_missing_entries", []), html=True)}</p>'
    body += f'<h3>材料覆盖与分块缺口</h3><p>{appendix.render(report.get("material_coverage", {}), html=True)}</p>'
    body += '</div></details><details class="appendix" id="facts"><summary>全部病历事实（含未关联到问题的事实）</summary><div>'
    # Reuse issue excerpts in the appendix; only previously unseen excerpts are
    # printed here. Keep every fact assertion available for completeness.
    excerpt_links = {}
    for index, notes in fact_links.values():
        for note in notes:
            if note["ref"]:
                excerpt_links.setdefault(excerpt_identity(note["ref"]), (index, note))
    for number, fact in enumerate(report["facts"], 1):
        identity = fact["fact_id"]
        body += f'<div class="fact"><b>事实{number}</b><p>{appendix.render(fact.get("assertion"), html=True)}</p>'
        body += f'<p class="status">{h(status_line(fact))}</p>'
        for note in appendix.reference("fact", identity):
            source = excerpt_identity(note["ref"]) if note["ref"] else None
            if source in excerpt_links:
                index, linked = excerpt_links[source]
                body += f'<p><a href="#{linked["anchor"]}">见问题{index} · {linked["label"]}</a></p>'
            else:
                body += f'<p><a href="#{note["anchor"]}">见{note["label"]}</a></p>'
        body += '</div>'
    body += appendix.footnotes("fact", existing=excerpt_links) + appendix.footnotes("basis") + '</div></details>'
    body += '<footer class="technical"><h2>技术信息</h2>'
    body += f'<p>主运行：{h(primary["run_id"])}（{len(report["issues"])} 项问题）</p>'
    for run in secondary:
        body += f'<p>第二运行：{h(run["run_id"])}（{len(run["report"]["issues"])} 项问题）</p>'
    body += '<p>按问题数选择主运行；同数时取清单较后项。第二运行的问题不合并。</p></footer>'
    return page("L7 住院用药药师抽查", body), rows


def serial_number(value):
    # Numeric serials from Excel may be exported as strings or 1.0.
    require(not isinstance(value, bool), "ppi_serial_invalid")
    if isinstance(value, int) or isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"\d+(?:\.0)?", value.strip()):
        return int(float(value.strip()))
    raise PacketError("ppi_serial_invalid")


def label_coverage_html(report):
    summary = report.get('label_coverage_summary')
    if not summary:
        return '<p>未检查（历史运行未记录说明书覆盖统计）</p>'
    labels = [('drug_total','药物总数'), ('matched_label','匹配到说明书'),
        ('dosage_delivered','交付了剂量小节'), ('no_label','无说明书'),
        ('budget_not_delivered','因预算未交付'), ('lookup_unknown','匹配未完成/未知'),
        ('dosage_partial','剂量小节部分交付')]
    body = table(['统计项','数量'], [[name,summary.get(key,'未检查')] for key,name in labels])
    body += '<p>按药物条目计数；同药多个条目分别统计。部分交付须核对完整性；只提示，不改变结论。</p>'
    if summary.get('expected_complete') is False:
        body += '<p>药物枚举不完整，药物总数为已识别条目数。</p>'
    return body


def compare_ppi(labels, ledger, expected_count=60):
    # Pure host advisory helpers; no app config or .env is loaded.
    import sys
    backend = str(Path(__file__).resolve().parents[2] / 'backend')
    if backend not in sys.path:
        sys.path.insert(0, backend)
    from app.services.evidence_miss_guards import run_annotations, basis_map
    require(isinstance(labels, dict) and isinstance(labels.get("items"), list), "ppi_labels_shape")
    provisional = {}
    for item in labels["items"]:
        seq = serial_number(item.get("序号"))
        require(seq not in provisional, "ppi_label_duplicate")
        require(item.get("判定") in ("合理", "不合理", "需人工"), "ppi_label_verdict_invalid")
        provisional[seq] = item
    require(set(provisional) == set(range(1, expected_count + 1)), "ppi_label_coverage")
    workflow = {}
    keys = set()
    for row in ledger:
        require(row.get("profile") == PROFILE, "ppi_profile_invalid")
        prescription = parse_json(row.get("frozen_input_json"))
        require(isinstance(prescription, dict), "ppi_frozen_input_missing")
        seq = serial_number(prescription.get("fields", {}).get("serial"))
        require(seq in provisional, "ppi_unmatched_workflow_serial")
        require(seq not in workflow and row.get("item_key") not in keys, "ppi_workflow_duplicate")
        require(bool(row.get("item_key")) and row["item_key"] == prescription.get("item_key"),
                "ppi_item_key_mismatch")
        keys.add(row["item_key"])
        workflow[seq] = row, prescription
    records = [(p, (parse_json(r.get('result_json')) or {}).get('result')) for r,p in workflow.values()]
    advisory_summary, inconsistencies = run_annotations(records)
    try:
        categories = {e['id']: e['category'] for e in basis_map()['entries']}
    except Exception:
        categories = {}
    compared = []
    for seq, label in provisional.items():
        row, prescription = workflow.get(seq, ({}, {}))
        envelope = parse_json(row.get("result_json")) or {}
        require(isinstance(envelope, dict), "ppi_result_shape")
        result = envelope.get("result")
        if result is not None:
            require(isinstance(result, dict) and isinstance(result.get("checks"), list), "ppi_result_shape")
        checks = (result or {}).get("checks", [])
        # Mirror saved-result precedence of the existing table-review projection.
        if result and result.get("execution_status") == "skipped_no_ppi":
            verdict = "不适用（无PPI）"
        elif result:
            verdict = result.get("verdict")
            require(verdict in ("合理", "不合理", "需人工"), "ppi_workflow_verdict_invalid")
        elif row.get("status") == "failed":
            verdict = "技术失败"
        elif row and not prescription.get("ppi_medication_ids"):
            verdict = "不适用（无PPI）"
        else:
            verdict = "待处理" if row else "缺少工作流条目"
        comparison = ("一致" if verdict == label["判定"] else "分歧" if verdict in
                      ("合理", "不合理", "需人工", "不适用（无PPI）") else "待比较")
        reasons, problems, ok, na, recommendations, citations = [], [], [], [], [], []
        for check in checks:
            key = text(check.get("check_key"))
            name = CHECK_NAMES.get(key, key)
            verdict_text = text(check.get("verdict"))
            reasons.append(f"[{name}] {verdict_text}：" + plain(check.get("reason")))
            if verdict_text in ("不合理", "需人工"):
                line = f"· {name}（{verdict_text}）：" + plain(check.get("reason"))
                if check.get("gap_reasons"):
                    line += "（缺口：" + plain(check["gap_reasons"]) + "）"
                problems.append(line)
                for ref in check.get("basis", []):
                    cite = f"{name}：" + citation_text(ref)
                    if cite not in citations:
                        citations.append(cite)
            elif not_applicable(check):
                na.append(name)
            else:
                ok.append(name)
            if check.get("recommendation"):
                recommendations.append(f"{name}：" + plain(check["recommendation"]))
        if row.get("error_code"):
            problems.append("· 运行失败：" + text(row["error_code"]))
        if row.get("safe_reason"):
            problems.append("· " + text(row["safe_reason"]))
        if prescription.get("gaps"):
            problems.append("· 处方数据缺口：" + text(prescription["gaps"]))
        compared.append({"serial": seq, "item_key": row.get("item_key"),
            "row": [seq, prescription.get("fields", {}).get("prescription_id", "未提供"),
                    comparison, label["判定"], text(label.get("理由")), verdict,
                    "\n".join(problems) or "无",
                    "\n".join(citations) or ("无（无不合理/需人工项）" if not problems else "未找到指南原文"),
                    ("、".join(ok) + f"（共{len(ok)}项）") if ok else "无",
                    "、".join(na) or "无",
                    "\n".join(recommendations) or "无",
                    "\n".join(reasons) or "未提供工作流明细",
                    ('、'.join(categories.get(k,k) for k in result.get('key_basis_missing', [])) or '无')
                        if result and result.get('key_basis_coverage', {}).get('status') == 'checked' else '未检查',
                    '\n'.join('序号' + '、'.join(map(str,a['serials'])) + '：' + '、'.join(
                        '总结论' if d=='overall' else CHECK_NAMES.get(d,d) for d in a['dimensions'])
                        for a in inconsistencies.get(row.get('item_key'), [])) or
                        ('无' if advisory_summary['consistency_status']=='checked' else '未检查'), "", ""]})
    return sorted(compared, key=lambda item: ({"分歧": 0, "待比较": 1, "一致": 2}[item["row"][2]], item["serial"]))


def load_ppi(conn, run_id):
    rows = conn.execute("""SELECT item_index,item_key,profile,status,frozen_input_json,
        result_json,error_code,safe_reason FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND profile=%s ORDER BY item_index""", (run_id, PROFILE)).fetchall()
    require(bool(rows), "ppi_ledger_missing")
    return rows


def ppi_html(compared, run_id, synthetic=False):
    body = '<p class="warning">合成测试数据</p>' if synthetic else ''
    body += f'<p>工作流运行：{h(run_id)}；处方数：{len(compared)}</p>'
    body += '<p>Claude 为暂定标签；按冻结处方序号与标签序号匹配。分歧优先，其次待比较。</p>'
    for item in compared:
        row = item["row"]
        body += f'<section class="issue"><h2>处方序号 {row[0]} — {h(row[2])}</h2>'
        body += f'<p>处方编号：{h(row[1])}；条目编号：{h(item["item_key"])}</p>'
        body += table(["来源", "判定", "问题 / 理由"], [["Claude（暂定）", row[3], row[4]], ["工作流", row[5], row[6]]])
        body += (f'<h3>指南依据</h3><p>{h(row[7])}</p><p>已查无问题：{h(row[8])}</p><p>不适用：{h(row[9])}</p>'
                 f'<h3>工作流建议</h3><p>{h(row[10])}</p><details><summary>13项完整明细</summary><p>{h(row[11])}</p></details>')
        body += f'<h3>关键依据缺失</h3><p>{h(row[12])}</p><h3>同类处方结论不一致</h3><p>{h(row[13])}</p>'
        body += '<p>提示需药师核对，剂量、疗程等差异可能解释分歧；不改变结论。</p>'
        body += review_box() + '</section>'
    return page("PPI 处方药师比较" + ("（合成测试）" if synthetic else ""), body)


# Embedded builder keeps the reusable generator in one source file. The input
# travels over stdin; neither patient values nor library diagnostics reach stdout.
XLSX_BUILDER = r'''
import fs from "node:fs/promises";
import { Workbook, SpreadsheetFile } from "@oai/artifact-tool";
let input = "";
for await (const chunk of process.stdin) input += chunk;
const spec = JSON.parse(input);
const wb = Workbook.create();
const sheet = wb.worksheets.add(spec.sheet);
const rows = [spec.headers, ...spec.rows];
const cols = spec.headers.length;
const area = sheet.getRangeByIndexes(0, 0, rows.length, cols);
area.values = rows;
area.format.font = {name: "Arial", size: 11};
area.format.wrapText = true;
area.format.verticalAlignment = "top";
const header = sheet.getRangeByIndexes(0, 0, 1, cols);
header.format = {fill: "#334155", font: {name: "Arial", size: 11, bold: true, color: "#FFFFFF"}, rowHeight: 32};
for (let c=0;c<cols;c++) sheet.getRangeByIndexes(0,c,rows.length,1).format.columnWidth = spec.widths[c];
sheet.getRangeByIndexes(0, 1, rows.length, 1).format.numberFormat = "@";
if (rows.length > 1) {
  const review = sheet.getRangeByIndexes(1, spec.reviewColumn, rows.length-1, cols-spec.reviewColumn);
  review.format.fill = "#FFF2CC";
  sheet.getRangeByIndexes(1,spec.reviewColumn,rows.length-1,1).dataValidation = {
    rule: {type: "list", values: ["同意", "不同意", "部分同意"]}
  };
}
area.format.autofitRows();
wb.recalculate();
// Read the authored values without emitting any clinical content.
const inspection = await wb.inspect({kind: "table", range: `${spec.sheet}!A1:B${Math.min(rows.length,4)}`, include: "values", tableMaxRows: 4, tableMaxCols: 2});
if (!inspection.ndjson) throw new Error("workbook_inspection_failed");
// Structural native properties are patched below because their public artifact
// API is not needed for this small static workbook.
const output = await SpreadsheetFile.exportXlsx(wb);
await output.save(spec.output);
if (spec.preview) {
  const preview = await wb.render({sheetName: spec.sheet, range: `A1:${String.fromCharCode(64+cols)}${Math.min(rows.length,4)}`, scale: 1, format: "png"});
  await fs.writeFile(spec.preview, new Uint8Array(await preview.arrayBuffer()));
}
'''


def artifact_modules():
    candidate = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules"
    require((candidate / "@oai/artifact-tool/package.json").is_file(), "artifact_tool_unavailable")
    require(shutil.which("node") is not None, "node_unavailable")
    return candidate


def patch_workbook(path, row_count, col_count):
    """Set native print/filter/pane flags via standard OpenXML, no extra library."""
    import zipfile
    from xml.etree import ElementTree as ET
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    tag = lambda name: "{" + ns + "}" + name
    with zipfile.ZipFile(path) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    root = ET.fromstring(entries["xl/worksheets/sheet1.xml"])
    views = root.find(tag("sheetViews"))
    if views is None:
        views = ET.Element(tag("sheetViews"))
        root.insert(0, views)
    view = views.find(tag("sheetView"))
    if view is None:
        view = ET.SubElement(views, tag("sheetView"), {"workbookViewId": "0"})
    view.set("showGridLines", "0")
    for existing in list(view):
        if existing.tag in (tag("pane"), tag("selection")):
            view.remove(existing)
    ET.SubElement(view, tag("pane"), {"xSplit": "2", "ySplit": "1", "topLeftCell": "C2",
                                         "activePane": "bottomRight", "state": "frozen"})
    data = root.find(tag("sheetData"))
    filter_element = root.find(tag("autoFilter"))
    if filter_element is None:
        filter_element = ET.Element(tag("autoFilter"))
        root.insert(list(root).index(data) + 1, filter_element)
    filter_element.set("ref", f"A1:{chr(64 + col_count)}{row_count + 1}")
    for element in ("pageMargins", "pageSetup"):
        old = root.find(tag(element))
        if old is not None:
            root.remove(old)
    ET.SubElement(root, tag("pageMargins"), {"left": "0.3", "right": "0.3", "top": "0.5",
                                             "bottom": "0.5", "header": "0.2", "footer": "0.2"})
    ET.SubElement(root, tag("pageSetup"), {"paperSize": "9", "orientation": "landscape",
                                           "fitToWidth": "1", "fitToHeight": "0"})
    entries["xl/worksheets/sheet1.xml"] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)


def excel_text(value):
    if not isinstance(value, str):
        return value
    # Excel's format limit is presentation-only: keep full text in HTML and
    # visibly shorten this cell, rather than failing the whole review packet.
    marker = '（已截断；完整内容见HTML复核包）'
    if len(value) > 32766:
        value = value[:32766-len(marker)] + marker
    if value and (value.lstrip().startswith(("=", "+", "-", "@")) or value[0] in "\t\r\n"):
        return "'" + value
    return value


def write_workbook(path, headers, rows, sheet, preview=False):
    path = private_path(path)
    require(not path.exists(), "workbook_already_exists")
    modules = artifact_modules()
    spec = {"sheet": sheet, "headers": headers,
            "rows": [[excel_text(c) for c in row] for row in rows], "output": str(path),
            "reviewColumn": len(headers) - 2,
            "widths": [12, 18, 42, 56, 18, 48] if headers == L7_HEADERS else
                      [9, 18, 10, 12, 40, 12, 60, 50, 30, 24, 36, 70, 40, 40, 18, 30],
            "preview": str(path.with_suffix(".preview.png")) if preview else None}
    # Builder and dependencies link contain no patient data. No temp material
    # escapes the output root, and no library output is relayed to the terminal.
    with tempfile.TemporaryDirectory(prefix=".xlsx-", dir=path.parent) as tmp:
        work = private_path(tmp)
        (work / "node_modules").symlink_to(modules, target_is_directory=True)
        write_private(work / "build.mjs", XLSX_BUILDER)
        result = subprocess.run(["node", str(work / "build.mjs")], input=json.dumps(spec, ensure_ascii=False),
                                text=True, capture_output=True, cwd=work, timeout=120)
        require(result.returncode == 0, "workbook_export_failed")
    os.chmod(path, 0o600)
    if preview:
        os.chmod(path.with_suffix(".preview.png"), 0o600)
    patch_workbook(path, len(rows), len(headers))


def generate_l7(grouped, directory, preview=False):
    rows, paths = [], []
    counts = Counter(samples=len(grouped), source_runs=sum(map(len, grouped.values())))
    for index, (sample, runs) in enumerate(grouped.items(), 1):
        primary, secondary = select_l7(runs)
        html, review_rows = l7_html(sample, primary, secondary)
        path = directory / f"sample-{index:02d}.html"
        write_private(path, html)
        paths.append(str(path))
        rows.extend(review_rows)
        report = primary["report"]
        counts.update(issues=len(report["issues"]), facts=len(report["facts"]),
                      gaps=len(report["gaps"]), ledger=len(report["ledger"]))
        counts.update(Counter(e["verdict"].split(":")[0] for e in report["ledger"]))
    path = directory / "l7-pharmacist-review.xlsx"
    write_workbook(path, L7_HEADERS, rows, "药师复核", preview)
    paths.append(str(path))
    return dict(counts), paths


def main(argv=None):
    parser = argparse.ArgumentParser(description="药师抽查包；仅输出数量和文件路径")
    sub = parser.add_subparsers(dest="command", required=True)
    l7 = sub.add_parser("l7")
    l7.add_argument("--run-list", type=Path, default=Path.home() / ".yxdp2/prp-phase3-gold/l7x-run-ids.txt")
    ppi = sub.add_parser("ppi")
    ppi.add_argument("--labels", type=Path, default=Path.home() / ".yxdp2/ppi-gold/claude-provisional-v1.json")
    source = ppi.add_mutually_exclusive_group(required=True)
    source.add_argument("--run-id")
    source.add_argument("--fixture", type=Path, help="仅用于带 synthetic=true 的合成台账 JSON")
    for command in (l7, ppi):
        command.add_argument("--output-dir", type=Path, default=OUTPUT_ROOT,
                             help="必须位于 ~/.yxdp2/pharmacist-review/ 内；每次创建独立目录")
        command.add_argument("--preview", action="store_true", help="在同一私有目录生成 Excel 预览 PNG")
    args = parser.parse_args(argv)
    # Owner-only mode covers Node-created XLSX files as well as Python files.
    os.umask(0o077)
    try:
        private_path(args.output_dir)
        if args.command == "l7":
            with read_database() as conn:
                grouped = load_l7(conn, args.run_list)
            directory = new_packet_dir("l7", args.output_dir)
            counts, paths = generate_l7(grouped, directory, args.preview)
        else:
            labels = json.loads(args.labels.expanduser().read_text(encoding="utf-8"))
            synthetic = args.fixture is not None
            if synthetic:
                fixture = json.loads(args.fixture.expanduser().read_text(encoding="utf-8"))
                require(fixture.get("synthetic") is True and isinstance(fixture.get("items"), list),
                        "synthetic_fixture_required")
                run_id, ledger = "synthetic-fixture", fixture["items"]
            else:
                run_id = args.run_id
                with read_database() as conn:
                    ledger = load_ppi(conn, run_id)
            compared = compare_ppi(labels, ledger)
            directory = new_packet_dir("ppi-synthetic" if synthetic else "ppi", args.output_dir)
            html_path, xlsx_path = directory / "ppi-comparison.html", directory / "ppi-comparison.xlsx"
            write_private(html_path, ppi_html(compared, run_id, synthetic))
            write_workbook(xlsx_path, PPI_HEADERS, [i["row"] for i in compared],
                           "合成比较" if synthetic else "处方比较", args.preview)
            counts = dict(Counter(i["row"][2] for i in compared))
            counts.update(prescriptions=len(compared), ledger_rows=len(ledger))
            paths = [str(html_path), str(xlsx_path)]
        print(json.dumps({"counts": counts, "output_paths": paths}, ensure_ascii=False))
        return 0
    except PacketError:
        # Codes are defined in this file; never include exception data from DB,
        # JSON parsers, files, or subprocesses (which might contain patient text).
        print(json.dumps({"counts": {"errors": 1}, "output_paths": []}))
        return 1
    except Exception:
        print(json.dumps({"counts": {"errors": 1}, "output_paths": []}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
