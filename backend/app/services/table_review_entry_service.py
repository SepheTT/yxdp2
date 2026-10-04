"""Private table inspection and preview; execution stays on the public V2 path."""
import csv
import json
from pathlib import Path
from openpyxl import load_workbook
from openpyxl.utils.cell import get_column_letter
from fastapi import HTTPException
from app.core.database import loads_json
from app.services.table_prescription_material import MAX_ROWS, MAX_COLUMNS
from app.services import table_review_service as table

FIELD_LABELS = {'serial': '序号', 'prescription_id': '处方号', 'prescription_date': '处方日期',
    'patient_id': '患者ID', 'patient_name': '患者姓名', 'gender': '性别', 'age': '年龄',
    'department': '科室', 'doctor_id': '医生工号', 'diagnoses': '诊断',
    **{'medications.' + k: v for k, v in {'raw_name': '药名', 'specification': '规格', 'quantity': '数量',
        'packaging': '包装', 'dose': '剂量', 'frequency': '频次', 'route': '途径', 'amount': '金额',
        'antibiotic_level': '抗菌药等级', 'duration': '疗程', 'diluent': '溶媒',
        'infusion_minutes': '输注时间', 'reconstitution_elapsed_hours': '配制后时间'}.items()}}
ALIASES = {k: [v] for k, v in FIELD_LABELS.items()}
ALIASES.update(prescription_id=['处方号', '处方编号', '处方号码'], prescription_date=['处方日期', '开具日期'],
    doctor_id=['医生工号', '医师工号', '开方医生工号'], diagnoses=['诊断', '诊断名称'],
    **{'medications.raw_name': ['通用名称', '药名', '药品名称', '通用名'],
       'medications.amount': ['金额', '金额（元）', '金额(元)'],
       'medications.frequency': ['给药频次', '频次', '频率'], 'medications.route': ['给药途径', '途径']})


def require_workflow(conn, skill_id, version_id, user_id, is_admin):
    from app.services.skill_run_service import resolve_public_run_target
    from app.services.ppi_review_workflow import qualified_definition
    target = resolve_public_run_target(conn, skill_id, user_id=user_id, is_admin=is_admin, version_id=version_id)
    if not target['can_run']:
        raise HTTPException(403, target['block_reason'] or 'TABLE_WORKFLOW_NOT_RUNNABLE')
    if not qualified_definition(loads_json(target['version'].get('compiled_dsl_json'), {})):
        raise HTTPException(409, 'TABLE_FIXED_WORKFLOW_REQUIRED')
    return target


def file_path(conn, file_id, user_id, is_admin):
    from app.services.general_task_service import _resolve_runtime_files
    return Path(_resolve_runtime_files(conn, [file_id], user_id=user_id, is_admin=is_admin)[0]['stored_path'])


def inspect_table(path, sheet=None):
    """Suggest unambiguous exact aliases; merged headers resolve from their anchor."""
    path = Path(path)
    book = None
    try:
        if path.suffix.lower() == '.xlsx':
            book = load_workbook(path, data_only=False)
            sheets = book.sheetnames
            sheet = sheet or sheets[0]
            if sheet not in sheets: raise ValueError('sheet_not_found')
            ws = book[sheet]
            if ws.max_row > MAX_ROWS + 20 or ws.max_column > MAX_COLUMNS: raise ValueError('table_bounds_exceeded')
            anchors = {}
            for area in ws.merged_cells.ranges:
                if area.min_row > 20: continue
                for r in range(area.min_row, min(area.max_row, 20) + 1):
                    for c in range(area.min_col, area.max_col + 1): anchors[r, c] = (area.min_row, area.min_col)
            def value(r, c):
                cell = ws.cell(*anchors.get((r, c), (r, c)))
                return '' if cell.data_type == 'f' else str(cell.value or '').strip()
            width, height = ws.max_column, ws.max_row
        elif path.suffix.lower() == '.csv':
            with path.open(encoding='utf-8-sig', newline='') as handle: matrix = list(csv.reader(handle))
            sheets = ['CSV']; sheet = 'CSV'
            width, height = max((len(r) for r in matrix), default=0), len(matrix)
            if height > MAX_ROWS + 20 or width > MAX_COLUMNS: raise ValueError('table_bounds_exceeded')
            def value(r, c): return matrix[r-1][c-1].strip() if c <= len(matrix[r-1]) else ''
        else: raise ValueError('unsupported_table_format')
        candidates = []
        for r in range(1, min(height, 20) + 1):
            values = [value(r, c) for c in range(1, width + 1)]
            mapping = {}
            for field, aliases in ALIASES.items():
                hits = [get_column_letter(c) for c, v in enumerate(values, 1) if v in aliases]
                if len(hits) == 1: mapping[field] = hits[0]
            candidates.append((len(mapping), -r, mapping, values))
        if not candidates: raise ValueError('empty_table')
        _, negative_row, mapping, values = max(candidates, key=lambda x: (x[0], x[1]))
        r = -negative_row
        # Vertical merges distinguish the hospital's two-level header from a title.
        two_level = book and r > 1 and any(a.min_row == r-1 and a.max_row == r for a in ws.merged_cells.ranges)
        return {'sheets': sheets, 'columns': [{'column': get_column_letter(c), 'label': v}
                for c, v in enumerate(values, 1)], 'fields': FIELD_LABELS,
            'mapping': {'sheet': sheet, 'header_rows': [r-1, r] if two_level else [r],
                'data_start_row': r+1, 'column_mapping': mapping, 'mapping_version': 'coordinates/v1'}}
    finally:
        if book: book.close()


def preview(conn, *, file_id, mapping, user_id):
    material = table.read_material(conn, {'file': file_id, 'mapping': json.dumps(mapping)}, user_id)
    stats = material['structure_preview']
    allowed = 1 <= stats['prescriptions'] <= 60 and not stats['blocked_prescriptions']
    return {'counts': stats, 'ready': allowed, 'material_hash': table.digest(material),
        'samples': [{'rows': p['row_indices'], 'fields': p['fields'], 'gaps': p['gaps'],
            'medications': [{'row': m['row'], 'fields': m['fields'], 'is_ppi': m['drug_identity']['class'] == 'PPI',
                            'supply_days': m['supply_days']} for m in p['medications']]}
            for p in material['prescriptions']]}


def reuse_mapping(conn, run_id, user_id):
    # Never return prior patient values. The prior run's live resource ACL still applies.
    _, marker = table.authorize(conn, run_id, user_id)
    _, error = table.read_access(conn, run_id, user_id)
    if error: raise HTTPException(403, error)
    return json.loads(marker['inputs']['mapping'])
