"""Presentation helpers for hospital reports only."""
from __future__ import annotations

import json
import re

from app.schemas.author_shape import AuthorShape, PENDING
from app.services.author_result_service import _basis_source, version_shape as platform_version_shape


def version_shape(version) -> AuthorShape | None:
    if isinstance(version, dict) and version.get('author_shape'):
        # Saved run snapshots can store the validated shape directly.
        shape = platform_version_shape(version)
        if shape is None:
            return AuthorShape.model_validate({'show': 'problems_only', **version['author_shape']})
        return shape
    return platform_version_shape(version)


def with_record_identity(text: str, identity: dict | None) -> str:
    """Keep the host's patient header independently of the formatter's prose."""
    label = identity.get('label') if isinstance(identity, dict) else None
    if isinstance(label, str) and label and label not in text:
        return label + '\n\n' + text
    return text


def failure_text(shape, reason: str = '') -> str:
    """The author's declared shape filled with an agent-execution error.

    A failed or empty arrangement never falls back to the host's generic report:
    every declared label stays in its declared order, so the reader sees the
    same format and knows the agent did not produce its content. A technical
    reason belongs in the run's reasons, not in the report body.
    """
    shape = AuthorShape.model_validate(shape) if isinstance(shape, dict) else shape
    if shape is None:
        return ''
    note = '智能体执行异常：本次未能按作者声明的输出格式生成内容。'
    if reason:
        note += '（' + reason + '）'
    lines = []
    if shape.conclusion:
        lines.append(f'**{shape.conclusion.label}**：{PENDING}')
    for field in shape.fields:
        lines.append(f'**{field.label}**：智能体执行异常，本项未生成。')
    for index, section in enumerate(shape.sections):
        lines.append(f'## {section.title}')
        lines.append(note if index == 0 else '智能体执行异常：本段内容未生成。')
        lines.append('')
    if not lines:
        lines.append(note)
    return '\n'.join(lines).strip()


def with_ledger_sources(authored, report):
    """Retain saved ledger references as consulted material, without citing a conclusion.

    Read-only projection also repairs the display of older stored arrangements.
    Evidence status comes from the saved contract; this does not verify a claim.
    """
    if not isinstance(authored, dict) or not isinstance(report, dict):
        return authored
    refs = {key: dict(value) for key, value in (authored.get('refs') or {}).items()}
    consulted = list(authored.get('consulted_sources') or [])
    for row in report.get('ledger') or []:
        for basis in row.get('basis_refs') or []:
            if not isinstance(basis, dict) or not basis.get('source_ref'):
                continue
            source = _basis_source(basis)
            if not source['quote']:
                continue
            ref_id = next((key for key, ref in refs.items()
                if ref.get('source_ref') == source['source_ref'] and
                   (ref.get('quote') or ref.get('excerpt')) == source['quote']), None)
            if ref_id is None:
                index = 1
                while 'B' + str(index) in refs:
                    index += 1
                ref_id = 'B' + str(index)
                refs[ref_id] = source
            status = row.get('basis_status') or 'unverified'
            prior = refs[ref_id].get('basis_status')
            refs[ref_id]['basis_status'] = prior if prior and prior != 'verified' else status
            if ref_id not in consulted:
                consulted.append(ref_id)
    return {**authored, 'refs': refs, 'consulted_sources': consulted} if consulted else authored


def consulted_section(authored):
    ids = [key for key in authored.get('consulted_sources') or [] if key in (authored.get('refs') or {})]
    if not ids:
        return None
    lines = ['以下资料为本次查阅记录，不表示结论已由这些原文验证。']
    for key in ids:
        ref = authored['refs'][key]
        status = '依据已核对' if ref.get('basis_status') == 'verified' else '未通过依据核对，需人工核实'
        where = ref.get('document_name') or '参考资料'
        if ref.get('page_no'):
            where += f" 第{ref['page_no']}页"
        lines.append(f'{where}：{status}。')
    return dict(key='__consulted_sources', title='本次查阅资料', text='\n'.join(lines),
                sources=ids, cited=False, unverified=False, edit=None)


def report_text_with_sources(author_json: str, delivered_basis: list[dict] | None = None) -> tuple[str, dict]:
    """Build a report body with machine-added [S1] citations and their source map.

    Citations are NOT written by the model in the output-format prompt. They are
    derived from the host-recorded `sources` (which R/F/B ids each section cited)
    and the delivered `refs`. Every used R/F/B is renumbered S1..Sn in order;
    each section gets its own trailing [S..] tags, and a 引用原文 appendix lists
    the original text. Returns (markdown_text, {S1:{source_kind,document_name,
    page_no,quote,...}}).
    """
    try:
        authored = json.loads(author_json) if isinstance(author_json, str) else (author_json or {})
    except ValueError:
        return '', {}
    if not isinstance(authored, dict) or not authored.get('shape'):
        return '', {}
    if authored.get('organized') is False or authored.get('state') == 'not_organized':
        return with_record_identity(failure_text(authored['shape']), authored.get('record_identity')), {}
    refs = dict(authored.get('refs') or {})
    cited_map = authored.get('sources') or {}
    sections = authored.get('sections') or {}
    shape_sections = authored['shape'].get('sections') or []

    consulted = consulted_section(authored)
    if consulted:
        shape_sections = [*shape_sections, consulted]
        sections = {**sections, consulted['key']: consulted['text']}
        cited_map = {**cited_map, consulted['key']: consulted['sources']}

    valid = re.compile(r'[RBF]\d{1,3}')
    section_ids: dict[str, list[str]] = {}
    ordered: list[str] = []
    seen: set[str] = set()
    for sec in shape_sections:
        key = sec.get('key')
        ids = [x for x in (cited_map.get(key) or []) if isinstance(x, str) and valid.fullmatch(x) and x in refs] \
            if isinstance(cited_map, dict) else []
        section_ids[key] = ids
        for ref_id in ids:
            if ref_id not in seen:
                seen.add(ref_id)
                ordered.append(ref_id)

    # Delivery is an audit record, not a conclusion citation. Only sources
    # associated with the accepted result enter the report.
    id_to_s = {ref_id: f"S{i + 1}" for i, ref_id in enumerate(ordered)}
    sources_map: dict[str, dict] = {}
    for ref_id in ordered:
        ref = refs[ref_id]
        sources_map[id_to_s[ref_id]] = {
            'source_kind': ref.get('source_kind'),
            'document_name': ref.get('document_name') or ref.get('title') or '',
            'page_no': ref.get('page_no'),
            'quote': ref.get('quote') or ref.get('excerpt') or '',
            'source_ref': ref.get('source_ref'),
            'location': ref.get('location'),
            'original_source_url': ref.get('original_source_url') or ref.get('original_page_url'),
            'version_id': ref.get('version_id'),
            'parse_run_id': ref.get('parse_run_id'),
            'unit_id': ref.get('unit_id'),
            'basis_status': ref.get('basis_status'),
            'quality': ref.get('quality'),
            'scan_origin': ref.get('scan_origin'),
            'page_handwriting_signal': ref.get('page_handwriting_signal'),
        }

    kind_label = {'record': '病历原文', 'record_fact': '病历事实', 'mda_medcase': '病历原文'}
    lines: list[str] = []
    for sec in shape_sections:
        value = sections.get(sec.get('key'))
        if not isinstance(value, str) or not value.strip():
            continue
        lines.append(f"## {sec.get('title') or sec.get('key')}")
        tags = ' '.join('[' + id_to_s[x] + ']' for x in section_ids.get(sec.get('key'), []))
        lines.append(value.strip() + (' ' + tags if tags else ''))
        lines.append('')
    if ordered:
        lines.append('## 引用原文')
        for ref_id in ordered:
            ref = refs[ref_id]
            label = ('查阅资料：' if ref_id in authored.get('consulted_sources', []) and ref.get('basis_status') != 'verified'
                     else kind_label.get(str(ref.get('source_kind') or ''), '依据'))
            where = str(ref.get('document_name') or '').strip()
            if ref.get('page_no'):
                where = (where + f" 第{ref['page_no']}页").strip()
            header = f"[{id_to_s[ref_id]}] {label}" + (f"（{where}）" if where else '')
            lines.append(header)
            # Quote text is raw record content that itself carries Markdown
            # headings (# ...). Escape a leading run of # so it stays plain text
            # and never joins the report's own heading hierarchy.
            quote_text = str(ref.get('quote') or ref.get('excerpt') or '').strip() or '（本次未取得原文片段）'
            quote_text = re.sub(r'(?m)^(#+)', r'//\1', quote_text)
            lines.append(quote_text)
            lines.append('')
    text = '\n'.join(lines).strip()
    # An empty arranged body is still a failure of the author's format: keep the
    # declared sections and say so instead of returning the host's report.
    if not text:
        text = failure_text(authored.get('shape'))
    if text:
        text = with_record_identity(text, authored.get('record_identity'))
    return text, sources_map
