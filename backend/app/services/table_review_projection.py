"""One deterministic business projection for the page and workbook."""
from collections import Counter
from app.core.database import loads_json
from app.services.ppi_review_content import load_content

COUNT_LABELS = {'total': '处方总数', 'drug_lines': '药品行数', 'ppi_lines': 'PPI药品行数',
    'ppi_prescriptions': 'PPI处方数', 'non_ppi_prescriptions': '无PPI处方数',
    'ppi_technical_failures': 'PPI技术失败', 'skipped': '无PPI处方', '合理': '合理', '不合理': '不合理',
    '需人工': '需人工', 'technical_failures': '技术失败', 'pending': '待处理'}


def project(rows):
    rows = list(rows)
    counts = dict.fromkeys(COUNT_LABELS, 0)
    items, departments, doctors, issues = [], {}, {}, Counter()
    unsaved = False
    labels = {c['check_key']: c['title'] for c in load_content()['checks']}
    for row in rows:
        if row['profile'] != 'ppi_table_review/v1':
            continue
        prescription = loads_json(row['frozen_input_json'], {})
        result = (loads_json(row['result_json'], {}) or {}).get('result')
        ppi = bool(prescription['ppi_medication_ids'])
        # Saved canonical result wins over a lost terminal ledger update.
        unsaved = unsaved or result is None
        status = ('skipped' if result and result.get('execution_status') == 'skipped_no_ppi'
                  else result['verdict'] if result else
                  'technical_failures' if row['status'] == 'failed' else 'skipped' if not ppi else 'pending')
        counts['total'] += 1
        counts['drug_lines'] += len(prescription['medications'])
        counts['ppi_lines'] += len(prescription['ppi_medication_ids'])
        counts['ppi_prescriptions'] += int(ppi)
        counts['non_ppi_prescriptions'] += int(not ppi)
        counts['ppi_technical_failures'] += int(ppi and status == 'technical_failures')
        counts[status] += 1
        fields = prescription['fields']
        for groups, key in ((departments, 'department'), (doctors, 'doctor_id')):
            label = fields.get(key) or '未提供'
            group = groups.setdefault(label, dict.fromkeys(['total', 'ppi_prescriptions', 'skipped',
                '合理', '不合理', '需人工', 'technical_failures', 'pending'], 0))
            group['total'] += 1
            group['ppi_prescriptions'] += int(ppi)
            group[status] += 1
        checks = (result or {}).get('checks', [])
        affected = {c['issue_type'] for c in checks if c['verdict'] != '合理'}
        issues.update(affected)  # prescriptions, not check/drug lines
        from app.services.workflow_v2_iteration_store import table_cost_total
        items.append({'item_index': row['item_index'], 'item_key': row['item_key'],
            'fields': fields, 'medications': prescription['medications'], 'status': status,
            'execution_status': row['status'], 'checks': [{**c, 'title': labels.get(c['check_key'], c['check_key'])} for c in checks], 'gaps': prescription['gaps'],
            'error_code': row['error_code'], 'attempt': row['attempt'], 'cost': table_cost_total(row),
            'pharmacist_review_status': 'pending',
            'key_basis_missing': (result or {}).get('key_basis_missing', []),
            'key_basis_coverage': (result or {}).get('key_basis_coverage', {'status': 'not_checked'})})
    from app.services.evidence_miss_guards import annotate_projection
    items, warnings = annotate_projection(rows, items)
    return {'counts': counts, 'items': items, 'unfinished': unsaved, 'evidence_miss_summary': warnings,
        'by_department': [{'label': k, **v} for k, v in sorted(departments.items())],
        'by_doctor': [{'label': k, **v} for k, v in sorted(doctors.items())],
        'by_issue_type': [{'key': k, 'label': labels.get(k, k), 'prescriptions': v} for k, v in sorted(issues.items())]}
