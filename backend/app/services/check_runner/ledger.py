"""Pure scope, submission and completion accounting."""
from collections import Counter

from app.services.check_items_contract import table_item_verdict
from app.services.check_runner.model import CODES, MODEL_CODES, Cell

# Gaps meaning the platform could not obtain a result; other gaps are business downgrades
# (e.g. citations that do not resolve) that still count as a delivered, reviewable cell.
TECHNICAL_GAPS = frozenset({'not_submitted', 'invalid_submission', 'call_failed'})


def validate_scopes(scopes) -> None:
    by_id = {scope.scope_id: scope for scope in scopes}
    if len(by_id) != len(scopes):
        raise ValueError('check_runner_scope_invalid')
    for scope in scopes:
        if scope.mode not in ('each', 'group'):
            raise ValueError('check_runner_scope_invalid')
        if scope.requires is not None:
            required = by_id.get(scope.requires)
            if (scope.mode != 'group' or scope.requires == scope.scope_id
                    or required is None or required.mode != 'each'):
                raise ValueError('check_runner_scope_invalid')


def expected_cells(check_items, scopes, units, groups, decisions) -> list[tuple[str, str]]:
    validate_scopes(scopes)
    by_scope = {scope.scope_id: scope for scope in scopes}
    by_unit = {decision.unit_id: decision for decision in decisions}
    members = {}
    for unit in units:
        decision = by_unit.get(unit.unit_id)
        if decision is not None and decision.status == 'decided':
            for scope_id in decision.scope_ids:
                members.setdefault(scope_id, set()).add(unit.unit_id)
    expected = []
    for check in check_items:
        scope = by_scope[check.scope_id]
        if scope.mode == 'each':
            included = members.get(scope.scope_id, set())
            expected.extend((check.check_id, unit.unit_id) for unit in units
                            if unit.unit_id in included)
        else:
            required = members.get(scope.requires, set())
            expected.extend((check.check_id, group.group_id) for group in groups
                            if scope.requires is None or required.intersection(group.unit_ids))
    return expected


def accept(expected, submitted: list[dict]) -> tuple[dict[tuple, Cell], list[tuple]]:
    allowed = set(expected)
    accepted = {}
    for row in submitted:
        if not isinstance(row, dict):
            continue
        check_id, target_id = row.get('check_id'), row.get('target_id')
        if not isinstance(check_id, str) or not isinstance(target_id, str):
            continue
        key = (check_id, target_id)
        if key not in allowed or key in accepted or row.get('conclusion_code') not in MODEL_CODES:
            continue
        if not isinstance(row.get('explanation'), str):
            continue
        references = ('unit_ids', 'basis_ids', 'pair_ids')
        if any(not isinstance(row.get(field), list)
               or any(not isinstance(value, str) for value in row[field])
               for field in references):
            continue
        accepted[key] = Cell(check_id, target_id, row['conclusion_code'], row['explanation'],
                             **{field: list(row[field]) for field in references})
        need = row.get('need')
        if row['conclusion_code'] == 'manual_required' and isinstance(need, str) and need.strip():
            accepted[key].need = need.strip()
    return accepted, [key for key in expected if key not in accepted]


def accept_issues(expected, submitted):
    """Findings win, including malformed findings which must not become clear."""
    findings = submitted['findings']
    accepted, _ = accept(expected, [r for r in findings if isinstance(r, dict)
                                   and r.get('conclusion_code') in ('issue', 'manual_required')])
    mentioned = {(r.get('check_id'), r.get('target_id')) for r in findings
                 if isinstance(r, dict) and isinstance(r.get('check_id'), str)
                 and isinstance(r.get('target_id'), str)}
    allowed = set(expected)
    for target_id, check_ids in submitted['clear'].items():
        if not isinstance(target_id, str) or not isinstance(check_ids, list):
            continue
        for check_id in check_ids:
            if not isinstance(check_id, str):
                continue
            key = (check_id, target_id)
            if key in allowed and key not in mentioned:
                accepted[key] = Cell(check_id, target_id, 'no_concern')
    return accepted, [key for key in expected if key not in accepted]


def finalize(expected, accepted, *, gap_for_missing='not_submitted', failure_reason_for_missing=None) -> dict:
    return {key: accepted[key] if key in accepted else
            Cell(key[0], key[1], 'not_checked', origin='host', gap=gap_for_missing,
                 failure_reason=failure_reason_for_missing)
            for key in expected}


def coverage(units, groups, decisions) -> dict:
    by_unit = {decision.unit_id: decision for decision in decisions}
    group_members = {group.group_id: set(group.unit_ids) for group in groups}
    included, reference = set(), set()
    by_scope, reason_groups = {}, {}
    unassigned, scope_pending = [], []
    for unit in units:
        if unit.group_id is None:
            unassigned.append(unit.unit_id)
        decision = by_unit.get(unit.unit_id)
        if decision is None or decision.status != 'decided':
            scope_pending.append(unit.unit_id)
            continue
        if decision.scope_ids:
            included.add(unit.unit_id)
            for scope_id in decision.scope_ids:
                by_scope.setdefault(scope_id, set()).add(unit.unit_id)
        elif unit.group_id is not None:
            if unit.unit_id in group_members.get(unit.group_id, set()):
                reference.add(unit.unit_id)
            reason_groups.setdefault(decision.reason_label, []).append(unit.unit_id)
    return dict(total=len(units), included=len(included),
                by_scope={scope_id: len(members) for scope_id, members in by_scope.items()},
                reference=len(reference), unassigned=unassigned, scope_pending=scope_pending,
                reason_groups=reason_groups)


def completion(cells, coverage) -> dict:
    counts = {code: sum(cell.code == code for cell in cells) for code in CODES}
    gaps = dict(Counter(cell.gap for cell in cells if cell.gap))
    missing = sum(cell.code == 'not_checked' or cell.gap in TECHNICAL_GAPS for cell in cells)
    pending = bool(coverage.get('scope_pending'))
    if not cells:
        # Nothing in scope is a valid outcome, unless some units were never judged.
        status = 'not_completed' if pending else 'nothing_to_check'
    elif missing == len(cells):
        status = 'not_completed'
    elif missing or pending:
        status = 'partial'
    else:
        status = 'complete'
    result = dict(total=len(cells), counts=counts, status=status, gaps=gaps,
                  technical_incomplete=bool(missing or pending))
    failures = [dict(check_id=c.check_id, target_id=c.target_id, reason_code=c.failure_reason)
                for c in cells if c.failure_reason]
    if failures:
        result['call_failures'] = failures
    return result


def group_verdict(cells) -> str:
    return table_item_verdict([{'conclusion_code': cell.code} for cell in cells])
