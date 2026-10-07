"""Host qualification of generic structured rows; uses the shared passage matcher."""
import json
from copy import deepcopy

from app.services.evidence_floor_service import delivered_sources, REASONS
from app.services.table_finding_evidence import _quote_supported


TABLE_BASIS_PROMPT = (
    "## 表格结果合同（宿主要求）\n"
    '只输出JSON：{"columns":["药品","内容"],"rows":[{"cells":{"药品":"名称","内容":"整理内容"},'
    '"basis":[{"source_ref":"复制工具实际返回的source_ref","quote":"逐字复制该条content中的原文","page_no":1}]}]}。\n'
    "每行的basis与cells并列，不能放进单元格。basis必须是数组，每条至少含source_ref和quote；"
    "source_ref原样复制search_skill_kb/read_skill_kb_section实际返回编号，quote逐字取自同一编号已交付原文。"
    "只写《文件》第N页不能替代basis；无原文依据的行仍需人工。禁止编造引用、页码、剂量或未交付的后文。\n"
    "全书整理必须从document_name + page_no=1开始，按continuation续读到空；检索定位不代表读完整本。"
    "reading_progress只说明已交付范围，不证明条目提取穷尽；预算不足明确标注未读范围。"
)


def table_contract(version):
    raw = (version or {}).get('output_schema_json') or (version or {}).get('output_schema') or {}
    if isinstance(raw, str):
        raw = json.loads(raw)
    contract = raw.get('result_contract') or {}
    return contract.get('kind') == 'json' and contract.get('export_formats') == ['xlsx']


def qualify_table(output, *, registry=None, sources=None, run_id=''):
    value = json.loads(output) if isinstance(output, str) else deepcopy(output)
    if not isinstance(value, dict):
        raise ValueError('structured_table_invalid')
    columns, rows = value.get('columns'), value.get('rows')
    if (not isinstance(columns, list) or not columns or len(columns) > 100
            or any(not isinstance(c, str) or not c.strip() or len(c) > 120 for c in columns)
            or len(set(columns)) != len(columns) or not isinstance(rows, list) or len(rows) > 10000):
        raise ValueError('structured_table_invalid')
    served = delivered_sources(registry) if sources is None else sources
    by_ref = {s['source_ref']: s for s in served}
    safe_rows, findings = [], []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('cells'), dict) or set(row['cells']) != set(columns):
            raise ValueError('structured_table_row_invalid')
        if any(not isinstance(v, (str, int, float, type(None))) or isinstance(v, bool) for v in row['cells'].values()):
            raise ValueError('structured_table_cell_invalid')
        accepted, rejected = [], []
        claims = row.get('basis')
        for claim in claims if isinstance(claims, list) else []:
            source = by_ref.get(str(claim.get('source_ref') or '')) if isinstance(claim, dict) else None
            quote = claim.get('quote') if isinstance(claim, dict) else None
            if (not source or not isinstance(quote, str) or not quote.strip()
                    or not _quote_supported(quote, source['excerpt'])
                    or ('page_no' in claim and claim['page_no'] != source['page_no'])
                    or any(claim[k] != source.get(k) for k in ('document_id', 'document_name') if k in claim)):
                rejected.append({'reason': 'citation_rejected'})
            else:
                accepted.append(dict(kind='kb', source_ref=source['source_ref'], document_id=source['document_id'],
                    document_name=source['document_name'], page_no=source['page_no'], quote=quote))
        # Locators in individual cells are also claims; a valid row ref cannot
        # excuse a fabricated page embedded in one of its requested columns.
        from app.services.table_finding_evidence import child_basis
        _, cell_rejected = child_basis('\n'.join(str(v or '') for v in row['cells'].values()), served, run_id)
        rejected.extend(cell_rejected)
        gaps = (['citation_rejected'] if rejected else []) + ([] if accepted else ['basis_missing'])
        finding = dict(conclusion=f'第{len(safe_rows)+1}行', reason='资料整理行', verdict='需人工' if gaps else '已核对依据',
            require='source_text', basis=accepted, gap_reasons=gaps, review_reasons=[REASONS[g] for g in gaps], rejected_citations=rejected)
        findings.append(finding)
        safe_rows.append(dict(cells=deepcopy(row['cells']), basis=accepted, status=finding['verdict'], review_reasons=finding['review_reasons']))
    table = dict(columns=columns, rows=safe_rows)
    return table, dict(schema_version='evidence_floor/v1', findings=findings, needs_manual=any(f['gap_reasons'] for f in findings))
