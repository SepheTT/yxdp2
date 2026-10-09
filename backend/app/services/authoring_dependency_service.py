"""PR2: ACL-protected header facts and deterministic, layered comparisons.

No parsing/OCR jobs, row preview, model calls, writes or generation gate.
Each workflow card must pass its own source contract/sample/mapping.
"""
import hashlib
from fastapi import HTTPException
from app.schemas.authoring_annotations import RequiredInformation, content_hash
from app.schemas.authoring_dependencies import (
    SampleSelection, SampleStructure, SampleColumn, HeaderCell, InputContractFact,
    ConfirmedMapping, DependencyComparison, DependencyProjection,
)
from app.services import table_review_entry_service as table


def read_sample_structure(conn, selection: SampleSelection | None, *, user_id: str,
                          is_admin: bool = False) -> SampleStructure:
    if selection is None:
        return SampleStructure(status='not_selected')
    if selection.role != 'input_sample':
        return SampleStructure(status='not_input_sample', selection=selection)
    # ACL applies before opening bytes, even for an unconfirmed/unsupported file.
    try:
        path = table.file_path(conn, selection.file_id, user_id, is_admin)
    except (ValueError, HTTPException):
        return SampleStructure(status='denied')  # No unauthorized metadata/errors.
    if path.suffix.lower() not in ('.csv', '.tsv', '.xlsx'):
        return SampleStructure(status='unsupported', selection=selection)
    if not selection.header_rows or (path.suffix.lower() == '.xlsx' and selection.sheet is None):
        return SampleStructure(status='unconfirmed', selection=selection)
    try:
        file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        structure = table.inspect_table(path, selection.sheet, generic=True,
                                       confirmed_header_rows=selection.header_rows)
        return SampleStructure(status='confirmed', selection=selection, file_hash=file_hash,
            sheet=structure['sheet'], header_rows=tuple(structure['header_rows']),
            columns=tuple(SampleColumn(column=c['column'],
                levels=tuple(HeaderCell(**v) for v in c['levels'])) for c in structure['columns']))
    except ValueError as exc:
        status = ('empty' if str(exc) == 'empty_table' else 'invalid_selection'
                  if str(exc) in ('sheet_not_found', 'invalid_header_rows', 'header_out_of_bounds')
                  else 'read_failed')
    except (OSError, KeyError, IndexError):
        status = 'read_failed'
    except Exception:
        # Library-specific corrupt workbook exceptions must not become empty facts.
        status = 'read_failed'
    return SampleStructure(status=status, selection=selection)


def _names(column):
    if not column.levels or not column.levels[-1].text.strip() or any(v.formula for v in column.levels):
        return ()
    levels = tuple(dict.fromkeys(v.text for v in column.levels if v.text.strip()))
    if not levels:
        return ()
    return (levels[-1], ' / '.join(levels))


def compare_dependencies(contract: InputContractFact, sample: SampleStructure, *,
                         required_information: tuple[RequiredInformation, ...] = (),
                         mapping: ConfirmedMapping | None = None) -> DependencyProjection:
    """Missing means only an exact name absent from confirmed, known headers.

    Presence establishes a column coordinate, never per-row completeness or
    input sufficiency. Contract input fields (text/file/encounter/mapping) are
    not column requirements. Owner validator results remain separate.
    """
    mapping_current = mapping is None or (sample.selection is not None and
        mapping.file_id == sample.selection.file_id and mapping.file_hash == sample.file_hash
        and mapping.sheet == sample.sheet and mapping.header_rows == sample.header_rows)
    results = []
    requests = [(r.label, r.key, r, None) for r in contract.required_columns]
    for info in required_information:
        matches = [r for r in contract.required_columns if r.label == info.label]
        key = matches[0].key if len(matches) == 1 else info.label
        requests.append((info.label, key, None, info))
    for label, key, requirement, info in requests:
        status, columns, source, aliases = 'unknown', (), 'none', ()
        if requirement and contract.status == 'verified' and contract.processing_kind != 'table':
            status = 'not_applicable'
        elif contract.status == 'verified' and sample.status == 'confirmed' and mapping_current:
            bindings = [b.column for b in mapping.bindings if b.key == key or b.label == label] if mapping else []
            if bindings:
                hits = tuple(c for c in sample.columns if c.column in bindings)
                source = 'confirmed_mapping'
                columns = tuple(c.column for c in hits)
                status = ('unknown' if not hits or any(any(v.formula for v in c.levels) for c in hits)
                          else 'ambiguous' if len(hits) > 1 else 'present')
            else:
                columns = tuple(c.column for c in sample.columns if label in _names(c))
                source = 'exact_name'
                status = ('ambiguous' if len(columns) > 1 else 'present' if columns else
                          'unknown' if any(not _names(c) for c in sample.columns) else 'missing')
                # Existing prescription aliases can be offered, but cannot prove presence.
                aliases = tuple(c.column for c in sample.columns
                    if any(alias in _names(c) for alias in table.ALIASES.get(key, ()))
                    and c.column not in columns)
        message = {
            'present': '已找到对应列；未检查每行值是否齐全。',
            'missing': ('当前已确认的样例列名未找到合同所需对应项，请核对映射。' if requirement else
                        f'这一检查可能需要{label}信息；当前已确认的样例列名未找到对应项，请核对是否另有材料。'),
            'ambiguous': '同名列对应不唯一，请确认列坐标。',
            'unknown': '当前结构、合同或映射尚无法核对；不能判断缺数据。',
            'not_applicable': '该输入合同不按表格列核对。',
        }[status]
        results.append(DependencyComparison(label=label,
            layer='contract_required' if requirement else 'model_information', status=status,
            required=requirement, model_information=info, columns=columns, source=source,
            alias_candidates=aliases, message=message))
    return DependencyProjection(sample=sample, contract=contract, mapping=mapping,
        comparisons=tuple(results), dependency_hash=content_hash(dict(
            sample=sample.model_dump(mode='json'), contract=contract.model_dump(mode='json'),
            mapping=mapping.model_dump(mode='json') if mapping else None)),
        validator_checks=contract.validator_checks if contract.status == 'verified' else ())
