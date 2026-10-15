"""Private table inspection and preview; execution stays on the public V2 path."""
import csv
import json
import re
from collections import defaultdict
from itertools import islice
from pathlib import Path
from openpyxl import load_workbook
from openpyxl.utils.cell import get_column_letter
from fastapi import HTTPException
from app.core.database import loads_json
from app.core.storage import require_local_path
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


def require_workflow(conn, skill_id, version_id, user_id, is_admin, *, allow_draft=False):
    from app.services.skill_run_service import resolve_public_run_target
    from app.services.ppi_review_workflow import qualified_definition
    target = resolve_public_run_target(conn, skill_id, user_id=user_id, is_admin=is_admin, version_id=version_id)
    if not target['can_run'] and allow_draft:
        # The same owner/admin boundary as saved-version Studio preview. This
        # authorizes inspection only; public start still requires publication.
        from app.core.database import fetch_one
        from app.services.user_table_review import qualified_definition as user_table_definition
        from app.services.general_workflow_v2_service import workflow_v2_enabled
        skill=fetch_one(conn,"SELECT * FROM skills WHERE skill_id=%s AND execution_profile='general_flexible'",(skill_id,))
        version=fetch_one(conn,'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',(skill_id,version_id))
        if (skill and version and workflow_v2_enabled() and (is_admin or (skill.get('owner_user_id') or skill.get('updated_by'))==user_id)
                and user_table_definition(loads_json(version.get('compiled_dsl_json'),{}))):
            return {**target,'skill':skill,'version':version}
    if not target['can_run']:
        raise HTTPException(403, target['block_reason'] or 'TABLE_WORKFLOW_NOT_RUNNABLE')
    from app.services.user_table_review import qualified_definition as user_table_definition
    if not (qualified_definition(loads_json(target['version'].get('compiled_dsl_json'), {})) or user_table_definition(loads_json(target['version'].get('compiled_dsl_json'), {}))):
        raise HTTPException(409, 'TABLE_FIXED_WORKFLOW_REQUIRED')
    return target


def file_path(conn, file_id, user_id, is_admin):
    return file_path_and_name(conn, file_id, user_id, is_admin)[0]


def file_path_and_name(conn, file_id, user_id, is_admin):
    from app.services.general_task_service import _resolve_runtime_files
    row = _resolve_runtime_files(conn, [file_id], user_id=user_id, is_admin=is_admin)[0]
    return require_local_path(row), str(row.get('original_name') or '')


def inspect_table(path, sheet=None, *, generic=False, confirmed_header_rows=None):
    """Suggest unambiguous exact aliases; merged headers resolve from their anchor."""
    # A creation-time projection must only access explicitly confirmed rows.
    # The legacy recommendation path below retains its existing behavior.
    if confirmed_header_rows is not None:
        if (len(confirmed_header_rows) not in (1, 2)
                or any(type(r) is not int or r < 1 for r in confirmed_header_rows)
                or list(confirmed_header_rows) != sorted(set(confirmed_header_rows))
                or (len(confirmed_header_rows) == 2
                    and confirmed_header_rows[1] != confirmed_header_rows[0] + 1)):
            raise ValueError('invalid_header_rows')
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
                header_limit = max(confirmed_header_rows) if confirmed_header_rows else 20
                if area.min_row > header_limit and not generic: continue
                for r in range(area.min_row, (area.max_row if generic else min(area.max_row, header_limit)) + 1):
                    for c in range(area.min_col, area.max_col + 1): anchors[r, c] = (area.min_row, area.min_col)
            def value(r, c):
                cell = ws.cell(*anchors.get((r, c), (r, c)))
                return '' if cell.data_type == 'f' else str(cell.value or '').strip()
            def original(r, c):
                cell = ws.cell(*anchors.get((r, c), (r, c)))
                ar, ac = anchors.get((r, c), (r, c))
                return {'coordinate': f'{get_column_letter(c)}{r}',
                        'anchor': f'{get_column_letter(ac)}{ar}',
                        'text': '' if cell.data_type == 'f' or cell.value is None else str(cell.value),
                        'formula': cell.data_type == 'f'}
            width, height = ws.max_column, ws.max_row
        elif path.suffix.lower() in ('.csv', '.tsv'):
            delimiter = '\t' if path.suffix.lower() == '.tsv' else ','
            with path.open(encoding='utf-8-sig', newline='') as handle:
                reader = csv.reader(handle, delimiter=delimiter)
                matrix = list(islice(reader, max(confirmed_header_rows))) if confirmed_header_rows else list(reader)
            sheets = ['TSV' if delimiter == '\t' else 'CSV']
            if confirmed_header_rows and sheet is not None and sheet not in sheets:
                raise ValueError('sheet_not_found')
            sheet = sheets[0]
            width, height = max((len(r) for r in matrix), default=0), len(matrix)
            if height > MAX_ROWS + 20 or width > MAX_COLUMNS: raise ValueError('table_bounds_exceeded')
            def value(r, c): return matrix[r-1][c-1].strip() if c <= len(matrix[r-1]) else ''
            def original(r, c):
                text = matrix[r-1][c-1] if c <= len(matrix[r-1]) else ''
                return {'coordinate': f'{get_column_letter(c)}{r}',
                        'anchor': f'{get_column_letter(c)}{r}', 'text': '' if text.startswith('=') else text,
                        'formula': text.startswith('=')}
        else: raise ValueError('unsupported_table_format')
        if confirmed_header_rows:
            if max(confirmed_header_rows) > height:
                raise ValueError('header_out_of_bounds')
            columns = [{'column': get_column_letter(c),
                        'levels': [original(r, c) for r in confirmed_header_rows]}
                       for c in range(1, width + 1)]
            if not any(v['text'].strip() or v['formula'] for col in columns for v in col['levels']):
                raise ValueError('empty_table')
            return {'sheet': sheet, 'header_rows': list(confirmed_header_rows), 'columns': columns}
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
        if generic:
            # Titles spanning the whole table are not field names. Structural
            # merges, rather than prescription aliases, identify header levels.
            r = next((row for row in range(1, min(height, 20)+1)
                      if any(value(row,c) for c in range(1,width+1))
                      and not (book and any(a.min_row == row and a.max_row == row
                              and a.min_col == 1 and a.max_col == width and width > 1
                              for a in ws.merged_cells.ranges))), None)
            if r is None: raise ValueError('empty_table')
            header_rows = [r]
            if book and any(a.min_row == r and a.max_row == r+1 for a in ws.merged_cells.ranges):
                header_rows.append(r+1)
            elif (book and r < height and any(a.min_row == r and a.max_row == r and a.max_col > a.min_col
                                             for a in ws.merged_cells.ranges)
                  and any(value(r+1,c) for c in range(1,width+1))):
                header_rows.append(r+1)
            values = [next((value(row,c) for row in reversed(header_rows) if value(row,c)), '') for c in range(1,width+1)]
            # Duplicate leaf names use their parent path; unique leaves stay short.
            values = [' / '.join(dict.fromkeys(value(row,c) for row in header_rows if value(row,c)))
                      if v and values.count(v)>1 else v for c,v in enumerate(values,1)]
            fields={}
            mapping={}
            for c,v in enumerate(values,1):
                key=v if v and values.count(v)==1 and v not in fields else 'column_'+get_column_letter(c)
                while key in fields: key='_'+key
                fields[key]=v or get_column_letter(c)
                mapping[key]=get_column_letter(c)
        # Vertical merges distinguish the hospital's two-level header from a title.
        two_level = book and r > 1 and any(a.min_row == r-1 and a.max_row == r for a in ws.merged_cells.ranges)
        recommended_headers = header_rows if generic else [r-1, r] if two_level else [r]
        duplicate_values = {}
        if generic:
            # User-owned values only, no persisted changes or automatic grouping.
            for c, label in enumerate(values, 1):
                if not re.search(r'(号|编号|ID|id)$', label):
                    continue
                occurrences = defaultdict(list)
                for data_row in range(max(recommended_headers)+1, height+1):
                    text = value(data_row, c)
                    if text and not text.startswith('='):
                        occurrences[text].append(data_row)
                repeated = [dict(value=text, rows=rows) for text, rows in occurrences.items() if len(rows)>1]
                if repeated:
                    duplicate_values[get_column_letter(c)] = repeated
        return {'sheets': sheets, 'columns': [{'column': get_column_letter(c), 'label': v}
                for c, v in enumerate(values, 1)], 'fields': fields if generic else FIELD_LABELS,
            **({'duplicate_values': duplicate_values} if generic else {}),
            'mapping': {'sheet': sheet, 'header_rows': recommended_headers,
                'data_start_row': max(recommended_headers)+1, 'column_mapping': mapping, 'mapping_version': 'user-table-coordinates/v1' if generic else 'coordinates/v1', **({'group_key_field':None} if generic else {})}}
    finally:
        if book: book.close()


def preview(conn, *, file_id, mapping, user_id, generic=False, tool_definitions=None):
    if generic:
        from app.services.user_table_review import read_material
        material=read_material(conn,{'file':file_id,'mapping':json.dumps(mapping)},user_id,tool_definitions=tool_definitions)
        stats=material['structure_preview']
        return {'counts':stats,'ready':1<=stats['objects']<=60,'material_hash':table.digest(material),
            'samples':[{'rows':o['row_indices'],'fields':{'分组键':o['group_key'] or ''},'gaps':o['gaps'],'medications':[], 'object_rows':o['rows']} for o in material['objects']]}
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
