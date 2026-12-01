"""Read-only decision projections; no execution or business judgement here."""
import hashlib
import json
from app.core.database import loads_json


def effective_conclusion(decision, view=None):
    c = (view or {}).get('conclusion') or {}
    if not c.get('edit'):
        return decision['conclusion']
    label = c.get('value') or '待人工判断'
    option = next((o for o in decision['rules']['conclusion']['options'] if o['label'] == label), None)
    return dict(id=option['id'] if option else 'manual' if label == '待人工判断' else 'edited:' + label, label=label, reasons=[c['edit'].get('reason') or '人工改判'])


def review_fingerprint(child, revision):
    return hashlib.sha256(json.dumps([loads_json(child.get('output_object_json'), {}),
        loads_json(child.get('author_result_json'), {}), revision], ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def review_state(child, revision=0):
    saved = (loads_json(child.get('options_json'), {}) or {}).get('_decision_review') or {}
    valid = saved.get('result_hash') == review_fingerprint(child, revision)
    return dict(reviewed=bool(valid and saved.get('completed_at')),
        reviewed_at=saved.get('completed_at') if valid else None,
        reviewed_by=saved.get('completed_by') if valid else None)


def picked(rows, display=None, problem=None):
    from app.services.skill_result_view_service import BUCKET_LABELS
    return [r for r in rows if (not display or (r.get('bucket') == display if display in BUCKET_LABELS else r['display'] == display)) and
            (not problem or bool(((r.get('decision') or {}).get('checks') or {}).get(problem, {}).get('hit_count')))]


def decision_report_blocks(projection):
    conclusions = [[value['label'], value['count']] for value in projection['conclusions'].values()]
    conclusions.extend([['待人工判断', projection['manual']], ['未完成', projection['unfinished']]])
    checks = [[value['label'], value['records'], value['occurrences'], value['unknown_records']]
              for value in projection['checks'].values()]
    return [
        dict(id='decision-summary', kind='overview', title='规则执行概况',
             text=f"共 {projection['total']} 份，已完成 {projection['completed']} 份，"
                  f"其中 {projection['manual']} 份待人工判断，未完成 {projection['unfinished']} 份。"),
        dict(id='decision-conclusions', kind='delivery', title='结论分布', columns=['结论', '份数'], rows=conclusions),
        dict(id='decision-checks', kind='aspects', title='规则命中情况',
             columns=['质控问题', '涉及病历', '出现次数', '尚未核清病历'], rows=checks,
             note='一份病历可能有多种问题，“涉及病历”相加会超过总数。出现次数仅计已确认的次数。'),
    ]


def decision_xlsx(rows, *, rules=None):
    from openpyxl import Workbook
    from app.services.batch_export_presentation import append_row, finish_workbook
    book = Workbook(); sheet = book.active; sheet.title = '明细'
    calculations = {n['id']: n['label'] for n in (rules or {}).get('calculations', []) if n['op'] != 'elapsed'}
    checks = {n['id']: n['label'] for n in (rules or {}).get('checks', [])}
    for r in rows:
        d = r.get('decision') or {}
        calculations.update({n['id']: n['label'] for n in d.get('rules', {}).get('calculations', []) if n['op'] != 'elapsed'})
        checks.update({n['id']: n['label'] for n in d.get('rules', {}).get('checks', [])})
    append_row(sheet, ['住院号 / 对象名', '结论', *calculations.values(), *checks.values(), '待人工原因', '核对状态', '系统原结论', '出处'])
    for r in rows:
        d = r.get('decision') or {}; view = r.get('view') or {}
        scores = d.get('calculations') or {}
        fields = {f['key']: f for f in view.get('fields') or []}
        def score(key):
            edit = fields.get(key) or next((f for f in fields.values() if f['label'] == calculations[key]), {})
            return edit.get('value') if edit.get('edit') else scores.get(key)
        check = d.get('checks') or {}
        reasons = (r.get('effective_conclusion') or d.get('conclusion') or {}).get('reasons') or r.get('reasons') or []
        sources = '\n'.join((s.get('document_name') or '原文') + (f" 第{s['page_no']}页" if s.get('page_no') else '') + '：' + (s.get('quote') or s.get('excerpt') or '') for group in (d.get('source_catalog') or {}).values() for s in group)
        append_row(sheet, [r['label'], r['display'], *[json.dumps(score(k), ensure_ascii=False) if isinstance(score(k), list) else score(k) for k in calculations],
            *[f"{check[k]['hit_count'] if check[k]['hit_count'] is not None else '待人工判断'} 次" + ('；有未核清项' if check[k]['unknown_count'] != 0 else '') if k in check else '' for k in checks],
            '；'.join(reasons), '已核对' if r.get('reviewed') else '未核对', (d.get('conclusion') or {}).get('label'), sources])
    return finish_workbook(book)


def batch_rules(conn, parent_run_id, rows, *, required=False):
    """Keep export columns/zero-count cards even when the selected rows all failed."""
    for row in rows:
        if row.get('decision'):
            return row['decision']['rules']
    from app.core.database import fetch_one
    from app.services.skill_result_view_service import _frozen_child_versions, ResultViewError
    from app.services.decision_rules_lifecycle import read_version_rules
    version_id = _frozen_child_versions(conn, parent_run_id).get('encounter_batch_v1')
    version = fetch_one(conn, 'SELECT skill_id FROM skill_versions WHERE skill_version_id=%s', (version_id,)) if version_id else None
    if not version:
        if required:
            raise ResultViewError('decision_version_unavailable', 409)
        return None
    try:
        rules = read_version_rules(conn, skill_id=version['skill_id'], version_id=version_id)
        if required and rules is None:
            raise ValueError('评分规则不存在')
        return rules
    except ValueError as exc:
        if required:
            raise ResultViewError('decision_rules_unavailable', 409) from exc
        return None


def confirmed_score_summary(rules, result):
    """A subtotal of confirmed deductions, never a substitute for the executor's conclusion.

    Only monotone nonnegative deduction sums can use a known occurrence count when
    some occurrences remain unknown. Other unknown operands remain uncounted.
    """
    from decimal import Decimal
    if result['conclusion']['id'] != 'manual':
        return None
    nodes = {n['id']: n for n in rules['calculations']}
    def known(ref, seen=()):
        value = result['calculations'].get(ref)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return Decimal(str(value))
        if ref.endswith('.hit_count'):
            count = result['checks'].get(ref[:-10], {}).get('hit_count')
            return Decimal(count) if isinstance(count, int) else None
        n = nodes.get(ref)
        if not n or n['op'] != 'sum' or ref in seen or n.get('init', 0) < 0 or any(t.get('weight', 1) < 0 for t in n['terms']):
            return None
        total = Decimal(str(n.get('init', 0)))
        for term in n['terms']:
            v = known(term['ref'], (*seen, ref)) if 'ref' in term else Decimal(str(term['literal']))
            if v is not None:
                if v < 0:
                    return None
                total += v * Decimal(str(term.get('weight', 1)))
        if n.get('max') is not None:
            total = min(total, Decimal(str(n['max'])))
        return total
    for n in reversed(rules['calculations']):
        if n['op'] != 'sum' or n.get('init', 0) <= 0 or not n['terms'] or any(t.get('weight', 1) > 0 for t in n['terms']):
            continue
        deduction = Decimal(0)
        for term in n['terms']:
            v = known(term['ref']) if 'ref' in term else Decimal(str(term['literal']))
            if v is not None and v >= 0:
                deduction -= v * Decimal(str(term.get('weight', 1)))
        provisional = Decimal(str(n['init'])) - deduction
        if n.get('min') is not None:
            provisional = max(provisional, Decimal(str(n['min'])))
        if n.get('max') is not None:
            provisional = min(provisional, Decimal(str(n['max'])))
        return dict(confirmed_deductions=float(deduction), provisional_score=float(provisional),
                    label=n['label'], message='另有内容尚未核清，可能影响等级，暂不能评定。')
    return None
