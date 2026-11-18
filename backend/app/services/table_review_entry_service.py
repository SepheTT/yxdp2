"""Private table inspection and preview; execution stays on the public V2 path."""
import csv
import json
import re
from itertools import islice
from pathlib import Path
from openpyxl import load_workbook
from openpyxl.utils.cell import get_column_letter
from fastapi import HTTPException
from app.core.database import loads_json
from app.core.storage import require_local_path
from app.services.table_prescription_material import MAX_ROWS, MAX_COLUMNS
from app.services import table_review_service as table

def require_workflow(conn, skill_id, version_id, user_id, is_admin, *, allow_draft=False):
    from app.services.skill_run_service import resolve_public_run_target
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
    if not (user_table_definition(loads_json(target['version'].get('compiled_dsl_json'), {}))):
        raise HTTPException(409, 'TABLE_FIXED_WORKFLOW_REQUIRED')
    return target


def file_path(conn, file_id, user_id, is_admin):
    return file_path_and_name(conn, file_id, user_id, is_admin)[0]


def file_path_and_name(conn, file_id, user_id, is_admin):
    from app.services.general_task_service import _resolve_runtime_files
    row = _resolve_runtime_files(conn, [file_id], user_id=user_id, is_admin=is_admin)[0]
    return require_local_path(row), str(row.get('original_name') or '')


def inspect_table(path, sheet=None, *, generic=True, confirmed_header_rows=None):
    """Inspect user columns; merged headers resolve from their source anchor."""
    # A creation-time projection must only access explicitly confirmed rows.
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
                for r in range(area.min_row, area.max_row + 1):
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
        recommended_headers = header_rows
        # Repeats alone do not make rows one object: an operator's number repeats across
        # unrelated objects. A grouping is offered only when an identifier column says so,
        # by blank rows continuing the row above or, failing that, by every value standing
        # in one consecutive run. Continuation ranks first, then an identifier over a
        # running count (1, 2, 3...), then the finest grouping.
        data_rows = [r for r in range(max(recommended_headers)+1, height+1)
                     if any(value(r, c) for c in range(1, width+1))]
        def runs(c):
            found, seen, continued = [], set(), False
            for row in data_rows:
                text = value(row, c)
                if original(row, c)['formula']:
                    return None
                if found and text in ('', found[-1][0]):
                    found[-1][1].append(row)
                    continued = continued or not text
                elif not text or text in seen:
                    return None
                else:
                    seen.add(text)
                    found.append((text, [row]))
            return found, continued
        group_suggestion, best = None, None
        for c, label in enumerate(values, 1):
            if not re.search(r'(号|编号|ID|id)$', label) or not (column := runs(c)):
                continue
            found, continued = column
            example = max(found, key=lambda run: len(run[1]), default=None)
            if not example or len(example[1]) < 2:
                continue
            counter = all(v.isascii() and v.isdigit() for v, _ in found) and [int(v) for v, _ in found] == list(
                range(int(found[0][0]), int(found[0][0]) + len(found)))
            rank = (continued, not counter, len(found))
            if best is None or rank > best:
                best = rank
                group_suggestion = dict(column=get_column_letter(c), value=example[0], rows=example[1],
                                        continuation=continued)
        return {'sheets': sheets, 'columns': [{'column': get_column_letter(c), 'label': v}
                for c, v in enumerate(values, 1)], 'fields': fields,
            'group_suggestion': group_suggestion,
            'mapping': {'sheet': sheet, 'header_rows': recommended_headers,
                'data_start_row': max(recommended_headers)+1, 'column_mapping': mapping, 'mapping_version': 'user-table-coordinates/v1', 'group_key_field': None}}
    finally:
        if book: book.close()


def preview(conn, *, file_id, mapping, user_id, generic=True, tool_definitions=None):
    from app.services.user_table_review import read_material
    material=read_material(conn,{'file':file_id,'mapping':json.dumps(mapping)},user_id,tool_definitions=tool_definitions)
    stats=material['structure_preview']
    from app.schemas.skill_runs import BATCH_OBJECT_MAX
    # ready is structural readiness only. No current skill owner persists an
    # authoritative required-column declaration; do not infer one from a prompt.
    return {'counts':stats,'ready':1<=stats['objects']<=BATCH_OBJECT_MAX,
        'column_requirements_status':'not_declared',
        'input_completeness_notice':'本技能未声明必要列，尚未核对所需信息是否齐全。请按技能要求核对原表。',
        'material_hash':table.digest(material),
        'samples':[{'rows':o['row_indices'],'fields':{'分组键':o['group_key'] or ''},'gaps':o['gaps'],'medications':[], 'object_rows':o['rows']} for o in material['objects']]}


def reuse_mapping(conn, run_id, user_id):
    # Never return prior patient values. The prior run's live resource ACL still applies.
    _, marker = table.authorize(conn, run_id, user_id)
    _, error = table.read_access(conn, run_id, user_id)
    if error: raise HTTPException(403, error)
    return json.loads(marker['inputs']['mapping'])


def prepare_start_request(conn, payload, *, current_user):
    """Revalidate the confirmed preview at the formal launch boundary."""
    import json
    from app.core.database import loads_json
    from app.schemas.skill_runs import SkillRunCreateRequest
    from app.services.user_table_review import qualified_definition
    from app.services.table_review_tool_inputs import pinned_tool_definitions
    target = require_workflow(conn, payload.skill_id, payload.skill_version_id,
                              current_user.user_id, current_user.role == 'admin')
    definition = loads_json(target['version'].get('compiled_dsl_json'), {})
    generic = qualified_definition(definition)
    try:
        prepared = preview(conn, file_id=payload.file_id, mapping=payload.mapping,
            user_id=current_user.user_id, generic=generic,
            tool_definitions=pinned_tool_definitions(conn, definition) if generic else None)
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(422, preparation_error_code(exc)) from exc
    if not prepared['ready'] or prepared['material_hash'] != payload.material_hash:
        raise HTTPException(409, 'TABLE_PREVIEW_RECONFIRM_REQUIRED')
    return SkillRunCreateRequest(skill_id=payload.skill_id, skill_version_id=payload.skill_version_id,
        general_input={'file': payload.file_id, 'mapping': json.dumps(payload.mapping, ensure_ascii=False)},
        input_files=[payload.file_id], runtime_options={'options': {'table_material_hash': payload.material_hash}})


def preparation_error_code(error):
    known = {'empty_data_rows', 'empty_table', 'unsupported_table_format', 'sheet_not_found',
        'invalid_header_or_data_rows', 'mapping_or_data_out_of_bounds', 'required_columns_missing',
        'mapping_column_conflict', 'table_bounds_exceeded', 'formula_cell_requires_verified_value',
        'tool_inputs_required', 'tool_inputs_invalid', 'merge_crosses_data_boundary',
        'data_merge_mapping_conflict', 'invalid_column_coordinate'}
    return str(error) if str(error) in known else 'TABLE_MAPPING_INVALID'
