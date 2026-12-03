"""Prepare and check one frozen table object in a bounded number of calls."""

from copy import deepcopy
from dataclasses import asdict, dataclass, field
import json
from itertools import groupby
import time

import httpx
from jsonschema import Draft7Validator
from psycopg import OperationalError

from app.services import document_retrieval_gateway as kb, reference_lookup
from app.services.check_items_contract import (
    CITATION_CORRECTION_REASONS, COLUMNS, TABLE_MARKER, authorize_saved_sources, authorize_source,
    bind_table_input, item_prompt, sent_ranges,
)
from app.services.evidence_floor_service import ITEM_REASONS
from app.services.material_blocks.report_json import unique_pairs
from app.services.material_blocks.skill_input import config
from app.services.packet_v2_input import input_upper
from app.services.reference_readiness_service import REASONS as REFERENCE_READINESS_REASONS
from app.services.skill_reference_scope_service import resolve_run_doc_ids
from app.services.skill_rule_basis_service import deliver_rule_windows, skill_rule_contract
from app.services.table_submission_codec import original_ref
from app.services.tool_loop_budget import ToolLoopBudgetExceeded
from app.services.tool_runtime import reference_data_tools, skill_rules_tool
from app.services.tool_runtime.document_delivery import encoded, envelope, nodes
from app.services.tool_runtime.read_skill_kb_section_tool import (
    MAX_CHARS, NAME as SECTION_TOOL, _list, ordered_children,
)
from app.services.tool_runtime.tool_authority import load_tool_runtime_tools


FIRST_OUTPUT_CAP = 8192
GROUP_TOKENS_PER_ROW = 15_000
# Frozen round-seven rows_jsonl entries with quoted evidence used up to 457 tokens
# per line. Leave room for a longer correction and its tool-call wrapper.
MIN_GROUP_OUTPUT_TOKENS = 1024
RAW_TOOL_CALLS_LIMIT = 2
RAW_TOOL_NAME_CHARS = 128
RAW_TOOL_ARGUMENT_CHARS = 8192
SEARCH_TOOL = 'search_skill_kb'
MODE = 'one_shot/v1'

REPAIR_REASONS = {
    **ITEM_REASONS,
    **CITATION_CORRECTION_REASONS,
    'not_checked': '本项首判未给出结论，请依据已送达原文核对；确实无法判断时请标需人工并说明原因',
    'object_original_basis_missing': '缺少本项对应的原表依据',
    'object_original_not_for_object': '所引原表依据不属于本项对象',
    'reference_window_budget': '首判有资料原文未能在额度内送达',
    'duplicate_pair': '同一检查项重复提交且内容冲突',
    'check_items_source_run_invalid': '引用来源不属于本次运行',
    'check_items_reference_identity_invalid': '引用的资料来源身份未通过核对',
    'check_items_record_identity_invalid': '引用的对象来源身份未通过核对',
    'local_rule_source_identity_invalid': '引用的技能规则来源身份未通过核对',
    'local_rule_not_for_check': '所引技能规则不适用于本检查项',
    'skill_rule_reference_not_allowed': '须引用本项对应的技能规则原文编号',
    'table_object_identity_invalid': '引用的原表来源不属于本对象',
    'check_items_reference_access_or_content_changed': '引用的资料访问权限或原文已变更',
}
REPAIR_SOURCE_LABELS = {
    reference_data_tools.DRUG_LABEL_TOOL: '说明书',
    'confirmed_label': '说明书',
    reference_data_tools.DRUG_INTERACTION_TOOL: '相互作用库',
    skill_rules_tool.NAME: '技能规则',
}


@dataclass
class PreparedTable:
    parts: list[tuple[str, dict]]
    check_input_gaps: dict[str, list[str]]
    row_count: int
    lookup_values: list[str] = field(default_factory=list)

    def first_request(self, budget, *, tools, model='', temperature=None, tokenizer=None,
                      used_group_tokens=0, output_cap=FIRST_OUTPUT_CAP, payload=None, stage='first',
                      first_input_measurement=None):
        """Check the whole request against context capacity and plan the output reservation.

        The receiving runtime owns attempt accounting and must use its observed usage
        (or retain the reservation) before admitting a retry or a repair.
        """
        if used_group_tokens < 0:
            raise ValueError('table_one_shot_group_usage_invalid')
        messages = [message for _, message in self.parts]
        # Include transport and submission schema with the maximum candidate
        # output setting. Reducing that setting only reduces the serialized size.
        if payload is None:
            payload = budget.payload(messages, tools, dict(
                model=model, temperature=temperature, max_tokens=FIRST_OUTPUT_CAP))
        else:
            messages = payload['messages']
        structure = {'content': encoded({k: v for k, v in payload.items() if k != 'messages'})}
        counted = [structure, *messages]
        estimate = input_upper(counted, tokenizer)
        if estimate > budget.max_input:
            raise ToolLoopBudgetExceeded('input_cap')
        request_details = {}
        cost_estimate = estimate
        if stage != 'first' and not tokenizer and first_input_measurement is not None:
            actual, byte_upper = first_input_measurement
            if type(actual) is not int or type(byte_upper) is not int or actual <= 0 or byte_upper <= 0:
                raise ValueError('table_one_shot_input_calibration_invalid')
            # Round the measured ratio times the new bound up with integer arithmetic.
            cost_estimate = (actual * estimate + byte_upper - 1) // byte_upper
            request_details['input_calibration'] = dict(ratio=actual / byte_upper, input_estimate=cost_estimate)
        # Tokenizer availability changes how we measure context, not when we
        # charge the first attempt. Its actual usage determines the followup budget.
        max_tokens = min(FIRST_OUTPUT_CAP, output_cap)
        if stage == 'repair' and self.row_count == 1:
            request_details['single_row_repair_exception'] = True
        elif stage != 'first':
            remaining = GROUP_TOKENS_PER_ROW * self.row_count - used_group_tokens - cost_estimate
            max_tokens = min(max_tokens, remaining)
            if max_tokens < MIN_GROUP_OUTPUT_TOKENS:
                raise ToolLoopBudgetExceeded('cumulative_input_cap')
        # Marginal counts reconcile exactly to the whole estimate, including
        # the tokenizer's own fixed request margin and fallback framing.
        breakdown = {}
        last = estimate
        for category, group in groupby(reversed(self.parts), key=lambda part: part[0]):
            del counted[-sum(1 for _ in group):]
            remaining = input_upper(counted, tokenizer)
            breakdown[category] = breakdown.get(category, 0) + last - remaining
            last = remaining
        breakdown['structure'] = breakdown.get('structure', 0) + last
        return dict(messages=messages, tools=tools, model=model, temperature=temperature,
                    max_tokens=max_tokens, input_tokens=estimate, input_breakdown=breakdown, **request_details)


def declared(version):
    capability = config(version)
    return (capability.get('table_review_contract') == TABLE_MARKER
            and capability.get('table_execution') == MODE)


def enabled(version, obj, binding):
    return (binding is not None and binding.get('kind') is None
            and declared(version) and has_frozen_columns(version, obj))


def executed(version, result):
    report = result.get('output_object') or {}
    return ((declared(version) or version.get('table_execution') == MODE)
            and isinstance(report, dict) and report.get('execution_mode') == MODE)


def has_frozen_columns(version, obj):
    return (config(version).get('table_review_contract') == TABLE_MARKER
            and obj.get('source_type') == 'spreadsheet'
            and any(isinstance(row.get('fields'), dict) and row['fields'] for row in obj.get('rows', [])))


def _lookup_columns(rows, binding, schema):
    properties = schema['properties']
    mapping = binding.get('field_bindings')
    if (isinstance(mapping, dict) and mapping
            and all(key in properties and isinstance(value, str) and value.strip()
                    for key, value in mapping.items())):
        return [reference_lookup.normalized(row, mapping, required=())[0] for row in rows]
    return []


def _lookup_arguments(columns, binding, schema):
    mapping = binding['field_bindings']
    defaults = binding.get('args', {})
    if not isinstance(defaults, dict) or defaults.keys() & mapping.keys():
        return
    properties = schema['properties']
    arrays = {arg for arg in mapping if properties[arg].get('type') == 'array'}
    common = dict(defaults)
    for arg in arrays:
        common[arg] = []
        for row in columns:
            if arg in row and row[arg] not in common[arg]:
                common[arg].append(row[arg])
    validator = Draft7Validator(schema)
    seen = set()
    per_row = [{k: v for k, v in row.items() if k not in arrays}
               for row in columns] if mapping.keys() - arrays else [{}]
    for row in per_row:
        args = {**common, **row}
        if validator.is_valid(args):
            key = json.dumps(args, sort_keys=True)
            if key not in seen:
                seen.add(key)
                yield args


def _message(payload):
    return dict(role='user', content=encoded(payload))


def _kb_context_chunk(conn, exact, anchor, ordered):
    """Find at most one directly associated preceding original, in the same section."""
    if exact not in ordered:
        ordered[exact] = ordered_children(conn, exact)
    units = ordered[exact]
    for index, unit in enumerate(units):
        if unit['kb_chunk_id'] != anchor or not index:
            continue
        previous = units[index - 1]
        if (_list(unit['section_path_json']) == _list(previous['section_path_json'])
                and unit['source_unit_id'] and unit['source_unit_id'] == previous['source_unit_id']):
            return previous['kb_chunk_id']
        break
    return None


def _prepare_kb(conn, run_ctx, version, checks, values, table_rows, trace, max_chars):
    """Search authorized scope, then reopen exact canonical children before context."""
    from app.services.deep_agent_tool_runtime_service import _build_generic_kb_receipt_minter

    gaps, anchors, delivered, contexts, ordered = {}, {}, {}, [], {}
    authorization = kb.AuthorizationContext(
        kind='skill_run', actor_user_id=run_ctx.user_id, persisted_run_id=run_ctx.run_id)
    try:
        docs = resolve_run_doc_ids(conn, run_id=run_ctx.run_id, skill_id=version['skill_id'],
            user_id=run_ctx.user_id, is_admin=run_ctx.is_admin, kb_scope=run_ctx.kb_scope, version=version)
    except (kb.DocumentRetrievalGatewayError, OperationalError):
        trace.extend(dict(step='table_one_shot_search', check_id=check['check_id'], status='unavailable')
                     for check in checks)
        return [], {check['check_id']: ['reference_search_unavailable'] for check in checks}
    if not docs:
        return [], gaps
    request_scope = kb.RequestedScope(requested_doc_ids=tuple(docs))
    mint = _build_generic_kb_receipt_minter(table_rows.registry, channel=SECTION_TOOL)

    def add(scope, exact, chunk_id, check_ids):
        nonlocal max_chars
        key = exact.doc_id, chunk_id
        if key in delivered:
            delivered[key]['check_ids'] = list(dict.fromkeys([*delivered[key]['check_ids'], *check_ids]))
            return None
        hits = kb.open_canonical_children(conn, resolved_scope=scope, exact_scope=exact, chunk_ids=[chunk_id])
        if not hits or not hits[0].get('text'):
            return 'reference_original_unavailable'
        hit = hits[0]
        text = hit['text']  # Canonical table row text already carries its verified header.
        if len(text) > max_chars:
            return 'reference_window_budget'
        title = scope.authoritative_doc_title(exact.doc_id)
        ref = mint({**hit, 'doc_title': title})
        if not ref:
            return 'reference_original_unavailable'
        delivered[key] = dict(doc_title=title, page_no=hit['page_no'], source_chunk_id=chunk_id,
            section_path=_list(hit.get('section_path_json')), content=text, source_ref=ref, check_ids=check_ids)
        max_chars -= len(text)
        return None

    for check in checks:
        check_id = check['check_id']
        query = '\n'.join([check['label'], check['instruction'], *values])
        try:
            bundle = kb.search(conn, query=query, authorization_context=authorization, requested_scope=request_scope,
                candidate_budget=2, context_token_budget=0, semantic_enabled=False, allow_linearrag=False,
                rank_only_fusion=True)
            scope = bundle.resolved_scope
            failed = bundle.receipt.get('retrieval_status') == 'failed'
            if (failed or scope is None or scope.denied_requested_ids
                    or bundle.receipt.get('deadline_exceeded')
                    or 'original_source_changed' in bundle.receipt.get('limitations', [])):
                gaps[check_id] = ['reference_search_unavailable']
                trace.append(dict(step='table_one_shot_search', check_id=check_id, status='unavailable'))
                if scope is None or failed or not bundle.candidates:
                    continue
            exact_by_doc = {exact.doc_id: exact for exact in scope.canonical_scopes}
            count = 0
            for hit in bundle.candidates:
                exact = exact_by_doc.get(hit.get('doc_id'))
                if exact is None or hit.get('exact_evidence_scope') != asdict(exact):
                    continue
                key = exact.doc_id, hit['chunk_id']
                if key not in anchors:
                    anchors[key] = (scope, exact, [])
                anchors[key][2].append(check_id)
                count += 1
            trace.append(dict(step='table_one_shot_search', check_id=check_id,
                              status='hit' if count else 'empty', anchors=count))
        except (kb.DocumentRetrievalGatewayError, OperationalError):
            gaps[check_id] = ['reference_search_unavailable']
            trace.append(dict(step='table_one_shot_search', check_id=check_id, status='unavailable'))

    for (_, chunk_id), (scope, exact, check_ids) in anchors.items():
        try:
            gap = add(scope, exact, chunk_id, check_ids)
        except (kb.DocumentRetrievalGatewayError, OperationalError):
            gap = 'reference_original_unavailable'
        if gap:
            for check_id in check_ids:
                reasons = gaps.setdefault(check_id, [])
                if gap not in reasons:
                    reasons.append(gap)
        else:
            contexts.append((scope, exact, chunk_id, check_ids))
    for scope, exact, chunk_id, check_ids in contexts:
        if max_chars == 0:
            break
        try:
            context_chunk = _kb_context_chunk(conn, exact, chunk_id, ordered)
            if context_chunk:
                if gap := add(scope, exact, context_chunk, check_ids):
                    trace.append(dict(step='table_one_shot_context', status=gap, check_ids=check_ids))
        except (kb.DocumentRetrievalGatewayError, OperationalError):
            trace.append(dict(step='table_one_shot_context', status='unavailable', check_ids=check_ids))
    return list(delivered.values()), gaps


def prepare_table_one_shot(table_rows, obj, *, run_ctx, dispatch, budget, steps,
                           max_chars=6000, revalidate=None):
    """Build one model projection. The actual request observer owns delivery."""
    version = dispatch.version_meta
    if not has_frozen_columns(version, obj):
        return None
    if not 0 < max_chars <= MAX_CHARS:
        raise ValueError('table_one_shot_max_chars_invalid')
    version_id = version.get('skill_version_id') or version.get('version_id')
    if dispatch.knowledge_receipt_registry is not None:
        if table_rows.registry is not None and table_rows.registry is not dispatch.knowledge_receipt_registry:
            raise ValueError('table_one_shot_receipt_registry_mismatch')
        table_rows.registry = dispatch.knowledge_receipt_registry
    bound = bind_table_input(table_rows, obj, conn=dispatch.host_conn, user_id=run_ctx.user_id,
        budget=budget, steps=steps, version_id=version_id, revalidate=revalidate, compact=True)
    dispatch.knowledge_receipt_registry = table_rows.registry
    checks = table_rows.item_snapshot['checks']
    parts = [('structure', dict(role='system', content=item_prompt(
        table_rows.item_contract, allow_cell_refs=table_rows.allow_cell_refs, one_shot=True))),
        ('rows', bound)]
    gaps = {}

    rule_message = deliver_rule_windows(table_rows, version) if table_rows.item_contract.get('local_rules') else None
    if rule_message:
        parts.append(('rules', rule_message))
    if not skill_rule_contract(version):
        read = skill_rules_tool.build_skill_rules_tool().build_executor(run_ctx, dispatch)
        payload = read({}).payload
        results = list(payload.get('results', []))
        catalogue = payload.get('catalogue', [])
        for offset in range(0, len(catalogue), 20):
            results.extend(read({'sections': [entry['section'] for entry in catalogue[offset:offset + 20]]}).payload['results'])
        if results:
            payload = dict(tool=skill_rules_tool.NAME, ok=True, results=results)
            table_rows.returned(skill_rules_tool.NAME, payload)
            parts.append(('rules', _message(payload)))

    enabled = (load_tool_runtime_tools(version.get('tool_runtime_tools_json') or
               version.get('tool_runtime_tools')) or {}).get('enabled_tools', [])
    bindings = config(version).get('reference_lookup_bindings') or {}
    if not isinstance(bindings, dict):
        raise ValueError('table_one_shot_bindings_invalid')
    fields = [row['fields'] for row in obj['rows'] if isinstance(row.get('fields'), dict)]
    mapped_values = {}
    for name in sorted(set(enabled) & reference_data_tools.REFERENCE_DATA_TOOLS & bindings.keys()):
        binding = bindings[name]
        if not isinstance(binding, dict):
            continue
        builder = reference_data_tools.build_reference_tool(name, frozen_fields=True)
        schema = builder.schema['function']['parameters']
        columns = _lookup_columns(fields, binding, schema)
        if not columns:
            continue
        for column in columns:
            mapped_values.update(dict.fromkeys(str(value) for value in column.values()))
        read = builder.build_executor(run_ctx, dispatch)
        for args in _lookup_arguments(columns, binding, schema):
            payload = read(args).payload
            table_rows.returned(name, payload, args)
            # Preserve product-match and exact-window metadata. Limit entries
            # and selection internals remain in the tool receipt/trace.
            visible = {k: payload[k] for k in ('ok', 'results', 'reason_codes', 'notice') if k in payload}
            parts.append(('reference_data', _message(dict(tool=name, **visible))))
        if table_rows.reference_tools_unverified.get(name):
            for check in checks:
                if name in check.get('no_concern_requires_tools', []):
                    gaps.setdefault(check['check_id'], []).append('reference_tool_unverified')

    if SEARCH_TOOL in enabled:
        frozen_gaps = list(dict.fromkeys(ref['reason_code'] for ref in version.get('_unavailable_references') or []))
        # Every check searches the same bound scope. Its frozen gaps still apply
        # when no document in that scope is currently readable.
        if frozen_gaps:
            for check in checks:
                gaps.setdefault(check['check_id'], []).extend(frozen_gaps)
        results, kb_gaps = _prepare_kb(dispatch.host_conn, run_ctx, version, checks, mapped_values,
                                       table_rows, steps, max_chars)
        for check_id, reasons in kb_gaps.items():
            gaps.setdefault(check_id, []).extend(reasons)
        if results:
            payload = dict(tool=SECTION_TOOL, ok=True, results=results)
            table_rows.returned(SECTION_TOOL, payload)
            parts.append(('kb', _message(payload)))
    if gaps:
        parts.append(('structure', _message(dict(check_input_gaps=gaps))))
    return PreparedTable(parts=parts, check_input_gaps=gaps, row_count=len(obj['rows']),
                         lookup_values=list(mapped_values))


def _submission_tool():
    from app.services.tool_runtime.table_rows_tool import NAME

    return dict(type='function', function=dict(name=NAME,
        description='一次提交本次清单里的全部检查项。修正时只提交列出的待修项。',
        parameters=dict(type='object', additionalProperties=False, required=['rows_jsonl'],
            properties=dict(rows_jsonl=dict(type='string', minLength=1,
                description='每行一个完整的扁平 JSON 对象，行间用换行符 LF 分隔，每项自带 basis。')))))


def _repair_submission_line(line):
    line = line.strip(' \t\r')
    if not line:
        return None
    missing_open = not line.startswith('{')
    if missing_open:
        line = '{' + line
    candidates = [line + '}', line + ']}']
    if missing_open:
        candidates.append(line)
    if line.endswith('}'):
        candidates.append(line[:-1] + ']}')

    # Only a terminal top-level array can use the inserted closing bracket.
    # The row shape below allows that array only in basis.
    repaired = None
    for candidate in candidates:
        try:
            row = json.loads(candidate, object_pairs_hook=unique_pairs)
        except (ValueError, RecursionError):
            continue
        if repaired is not None:
            return None
        repaired = row
    return repaired


def _decode_submission_rows(text):
    required = (set(COLUMNS) - {'object_id'}) | {'basis'}
    allowed = required | {'object_id'}
    by_check = {}
    repaired_lines = 0
    for line in text.split('\n'):
        repaired = False
        try:
            row = json.loads(line, object_pairs_hook=unique_pairs)
        except json.JSONDecodeError:
            row = _repair_submission_line(line)
            repaired = True
        except (ValueError, RecursionError):
            continue
        if (not isinstance(row, dict) or not required <= row.keys() <= allowed
                or not isinstance(row['basis'], list)):
            continue
        cells = {key: row[key] for key in COLUMNS if key in row}
        if not all(isinstance(value, str) for value in cells.values()):
            continue
        try:
            # Compare JSON types and reject values the UTF-8 checkpoint cannot store.
            signature = json.dumps(row, sort_keys=True, ensure_ascii=False, allow_nan=False).encode('utf-8')
        except (ValueError, RecursionError):
            continue
        repaired_lines += repaired
        normalized = dict(cells=cells, basis=row['basis'])
        check_id = cells['check_id']
        previous = by_check.setdefault(check_id, (signature, normalized))
        if previous is not None and previous[0] != signature:
            by_check[check_id] = None
    return [entry[1] for entry in by_check.values() if entry is not None], repaired_lines


def _submission(response):
    from app.services.tool_runtime.table_rows_tool import NAME

    calls = response.get('tool_calls') or []
    if len(calls) != 1 or response.get('finish_reason') == 'length':
        return None, 0
    function = calls[0].get('function') or {}
    if function.get('name') != NAME:
        return None, 0
    args = function.get('arguments')
    try:
        args = json.loads(args, object_pairs_hook=unique_pairs) if isinstance(args, str) else args
    except (ValueError, RecursionError):
        return None, 0
    text = args.get('rows_jsonl') if isinstance(args, dict) else None
    if not isinstance(text, str):
        return None, 0
    rows, repaired_lines = _decode_submission_rows(text)
    return rows or None, repaired_lines


def _raw_submission_calls(response):
    # Private attempt checkpoint only. Raw arguments can include original text.
    raw = []
    for call in (response.get('tool_calls') or [])[:RAW_TOOL_CALLS_LIMIT]:
        function = call.get('function') or {}
        name, arguments = function.get('name'), function.get('arguments')
        entry = {}
        for key, value, limit in (('name', name, RAW_TOOL_NAME_CHARS),
                                  ('arguments', arguments, RAW_TOOL_ARGUMENT_CHARS)):
            if isinstance(value, str):
                entry[key + '_length'] = len(value)
                entry[key] = value[:limit].encode('utf-8', errors='backslashreplace').decode('utf-8')
        raw.append(entry)
    return raw


def _save_material(table_rows, prepared):
    return dict(prepared=asdict(prepared), coverage=deepcopy(table_rows.item_snapshot),
        windows=deepcopy(table_rows.registry.export_delivery_windows()),
        receipts=[r.to_public() for r in table_rows.registry.receipts],
        called=sorted(table_rows.reference_tools_called), hits=sorted(table_rows.reference_tools_hit),
        unverified=table_rows.reference_tools_unverified)


def _restore_material(table_rows, material):
    from app.services.check_items_contract import validate_snapshot
    from app.services.skill_rule_basis_service import restore_rule_snapshot

    coverage = material['coverage']
    validate_snapshot(coverage)
    if coverage['object_generation'] != table_rows.item_snapshot['object_generation']:
        raise ValueError('table_one_shot_input_changed')
    table_rows.item_snapshot = deepcopy(coverage)
    table_rows.registry.restore_delivery_windows(material['windows'])
    for receipt in material['receipts']:
        table_rows.registry.restore_public(receipt)
    restore_rule_snapshot(table_rows.registry, coverage.get('local_rule_snapshot'))
    table_rows.reference_tools_called = set(material['called'])
    table_rows.reference_tools_hit = set(material['hits'])
    table_rows.reference_tools_unverified = deepcopy(material['unverified'])
    return PreparedTable(**material['prepared'])


def _normalize_basis_claim(claim, registry, sent_original_refs):
    if not isinstance(claim, dict):
        return claim
    claim = dict(claim)
    if claim.get('page_no') is None:
        claim.pop('page_no', None)
    ref = claim.get('source_ref')
    if 'cell_ref' in claim and isinstance(ref, str) and original_ref(registry, ref) in sent_original_refs:
        claim.pop('source_ref')
    return claim


def _submit_rows(table_rows, rows, targets):
    from app.services.check_items_contract import ItemIdentityError

    current_object_id = table_rows.item_snapshot['object_ids'][0]
    registry = table_rows.registry
    originals = table_rows.item_input.delivery.expected[current_object_id]['sources']
    sent_original_refs = {source['unit_id'] for source in originals}.intersection(
        ref for ref, window in registry.delivery_windows.items()
        if window['actually_sent'] and window['sent_ranges'])

    # The host supplies the offset. Check IDs omitted from the repair scope are
    # removed here, before they can hit the legacy duplicate/conflict handler.
    for row in rows or []:
        cells = row.get('cells') if isinstance(row, dict) else None
        if not isinstance(cells, dict):
            continue
        object_id = cells.get('object_id', current_object_id)
        check_id = cells.get('check_id')
        if not isinstance(object_id, str) or not isinstance(check_id, str) or (object_id, check_id) not in targets:
            continue
        basis = row.get('basis')
        if isinstance(basis, list):
            # For a cell claim, the delivered original confirms the object.
            # The codec still locates the exact cell and authorizes its row.
            row = dict(row, basis=[
                _normalize_basis_claim(claim, registry, sent_original_refs) for claim in basis
            ])
        args = dict(start_row=len(table_rows.item_rows), rows=[row])
        try:
            receipt = table_rows.append(args)
        except ItemIdentityError as exc:
            if str(exc) not in ('check_items_source_run_invalid', 'check_items_reference_identity_invalid',
                               'check_items_record_identity_invalid', 'local_rule_source_identity_invalid'):
                raise
            table_rows.item_rejections.append(dict(object_id=object_id, check_id=check_id, code=str(exc)))
            continue
        table_rows.returned('append_table_rows', receipt, args)


def _pair_targets(table_rows, all_pairs, prepared):
    from app.services.check_items_contract import CORRECTABLE_ITEM_GAPS

    def eligible_window(window, role, check_id):
        source = window['source']
        return (window['returned'] and source.get('source_role') in role
                and (source.get('source_role') != 'local_rule' or check_id in source.get('check_ids', [])))

    targets = {}
    for pair in all_pairs:
        check_input_gaps = prepared.check_input_gaps.get(pair[1], [])
        deferred = 'reference_window_budget' in check_input_gaps
        item = table_rows.item_rows.get(pair)
        if item is None:
            targets[pair] = ['result_not_submitted']
            continue
        gaps = set(item['gap_reasons'])
        if 'input_gap' in gaps:
            continue
        repairable = gaps & (CORRECTABLE_ITEM_GAPS | {'reason_missing', 'recommendation_missing'})
        if deferred and item['conclusion_code'] == 'manual_required':
            repairable.add('reference_window_budget')
        if repairable and gaps & {'reference_original_basis_missing', 'normative_original_basis_missing',
                                  'reference_tool_basis_missing'}:
            roles = (('reference', 'local_rule') if 'normative_original_basis_missing' in gaps else ('reference',))
            if (not any(eligible_window(w, roles, pair[1]) for w in table_rows.registry.delivery_windows.values())
                    and not deferred):
                continue
        if item['conclusion_code'] == 'not_checked' and not check_input_gaps:
            repairable.add('not_checked')
        if repairable:
            targets[pair] = sorted(repairable)
    return targets


def _repair_message(table_rows, targets, materials, *, source_error, has_new_originals):
    object_id = table_rows.item_input.frozen_object['item_key']
    refs_by_pair = {pair: {} for pair in targets}
    shared_refs = {}
    for body in materials:
        for item in nodes(body):
            source = envelope(item)
            ref = source.get('source_ref')
            if not isinstance(ref, str) or not isinstance(item.get('text', item.get('content')), str):
                continue
            window = table_rows.registry.delivery_windows.get(ref)
            if not window or not window['actually_sent'] or not sent_ranges(window):
                continue
            identity = window['source']
            role = identity.get('source_role')
            if role == 'object':
                if (identity.get('object_id') != object_id
                        or identity.get('general_run_id') != table_rows.run_id
                        or identity.get('origin_run_id') != table_rows.run_id):
                    continue
                label = '原表'
            elif role == 'local_rule':
                label = '技能规则'
            elif role == 'reference':
                label = REPAIR_SOURCE_LABELS.get(identity.get('channel'), '知识库')
            else:
                continue
            if source_error(ref) is not None:
                continue
            if role == 'local_rule' or label == '知识库':
                for check_id in identity.get('check_ids', source.get('check_ids', [])):
                    pair = (object_id, check_id)
                    if pair in refs_by_pair:
                        refs_by_pair[pair].setdefault(label, {})[ref] = None
            else:
                shared_refs.setdefault(label, {})[ref] = None

    shared = {object_id: {label: list(entries) for label, entries in shared_refs.items()}} if shared_refs else {}
    skill_rule_checks = {c['check_id'] for c in table_rows.item_contract['checks'] if c.get('_skill_rule_basis')}

    rejected_rows = {}
    for row in table_rows.item_rejections:
        pair = (row.get('object_id'), row.get('check_id'))
        if pair in targets:
            rejected_rows.setdefault(pair, []).append(row['code'])

    pairs = []
    for pair, gap_codes in targets.items():
        object_id, check_id = pair
        codes = dict.fromkeys([*gap_codes, *rejected_rows.get(pair, [])])
        reasons = REPAIR_REASONS
        if check_id in skill_rule_checks:
            reasons = {**reasons, 'normative_original_basis_missing': '缺少本项技能规则或规范资料原文依据'}
        gaps = [reasons.get(code, '本项提交未通过核对') for code in codes]
        refs = {label: list(entries) for label, entries in refs_by_pair[pair].items()}
        hint = dict(object_id=object_id, check_id=check_id, gaps=gaps, delivered_refs=refs)
        rejected_basis = []
        for rejection in table_rows.item_rows.get(pair, {}).get('rejected_citations', []):
            claim = rejection.get('claim')
            claim = claim if isinstance(claim, dict) else {}
            rejected = dict(reason=REPAIR_REASONS.get(rejection['code'], '该引用未通过来源或交付核对'))
            ref = claim.get('source_ref')
            current = True
            if isinstance(ref, str):
                rejected['source_ref'] = ref
                if ref in table_rows.registry.delivery_windows:
                    current = source_error(ref) is None
            if current and isinstance(claim.get('quote'), str):
                rejected['quote_preview'] = claim['quote'][:40]
            rejected_basis.append(rejected)
        if rejected_basis:
            hint['rejected_basis'] = rejected_basis
        pairs.append(hint)

    notice = ('只用rows_jsonl重交repair里的检查项，每项单独一行，依据放在该行basis。'
              '按技能要求，从shared_delivered_refs中同一object_id的共享编号或本项delivered_refs选取依据，'
              '复制source_ref并逐字摘录同条原文到quote。原表或单元格仅作对象依据。')
    if has_new_originals:
        notice += '本次随附补充原文可按条目标注的检查项引用，照抄该条编号和原文。'
    return _message(dict(shared_delivered_refs=shared, repair=pairs, notice=notice))


def _repair_material(table_rows, prepared, targets, *, run_ctx, dispatch, steps):
    checks = {check_id for _, check_id in targets}
    narrowed = {**table_rows.item_contract, 'checks': [
        check for check in table_rows.item_contract['checks'] if check['check_id'] in checks]}
    if narrowed.get('local_rules'):
        narrowed['local_rules'] = [rule for rule in narrowed['local_rules'] if checks.intersection(rule['check_ids'])]
    prompt = item_prompt(narrowed, allow_cell_refs=table_rows.allow_cell_refs, one_shot=True)
    parts = [('structure', dict(role='system', content=prompt))]
    materials = []
    gaps = deepcopy(prepared.check_input_gaps)
    checked = {}

    def source_error(ref):
        if ref not in checked:
            checked[ref] = _current_source(table_rows, ref)
        return checked[ref]

    def authorized_kb(hit):
        if source_error(hit['source_ref']) is not None:
            for check_id in hit['check_ids']:
                reasons = gaps.setdefault(check_id, [])
                if 'reference_original_unavailable' not in reasons:
                    reasons.append('reference_original_unavailable')
            return False
        return True

    for category, message in prepared.parts:
        if category == 'structure':
            continue
        body = json.loads(message['content'])
        if category == 'rows':
            body['coverage_snapshot']['check_ids'] = [c for c in body['coverage_snapshot']['check_ids'] if c in checks]
        elif category == 'kb':
            body['results'] = [hit for hit in body['results']
                               if checks.intersection(hit['check_ids']) and authorized_kb(hit)]
            if not body['results']:
                continue
        elif category == 'reference_data':
            body['results'] = [hit for hit in body['results']
                               if not hit.get('source_ref') or source_error(hit['source_ref']) is None]
        elif 'local_rule_originals' in body:
            body['local_rule_originals'] = [entry for entry in body['local_rule_originals']
                                            if checks.intersection(entry['source']['check_ids'])]
        materials.append(body)
        parts.append((category, _message(body)))

    # Read only known pending checks whose canonical anchors exceeded the first
    # delivery window. Normal misses and unavailable libraries do not broaden scope.
    deferred = [c for c in narrowed['checks']
                if 'reference_window_budget' in prepared.check_input_gaps.get(c['check_id'], [])]
    has_new_originals = False
    if deferred:
        results, unresolved = _prepare_kb(dispatch.host_conn, run_ctx, dispatch.version_meta, deferred,
            prepared.lookup_values, table_rows, steps, MAX_CHARS)
        if results:
            has_new_originals = True
            payload = dict(tool=SECTION_TOOL, ok=True, results=results)
            table_rows.returned(SECTION_TOOL, payload)
            parts.append(('kb', _message(payload)))
        found = {check for hit in results for check in hit['check_ids']}
        for check in deferred:
            check_id = check['check_id']
            if check_id in found and check_id not in unresolved:
                gaps[check_id].remove('reference_window_budget')
            gaps[check_id] = list(dict.fromkeys([*gaps[check_id], *unresolved.get(check_id, [])]))
    if scoped_gaps := {key: value for key, value in gaps.items() if key in checks and value}:
        parts.append(('structure', _message(dict(check_input_gaps=scoped_gaps))))
    parts.insert(1, ('structure', _repair_message(table_rows, targets, materials,
                                                 source_error=source_error, has_new_originals=has_new_originals)))
    return PreparedTable(parts, gaps, prepared.row_count)


def _current_source(table_rows, ref):
    window = table_rows.registry.delivery_windows[ref]
    item_input = table_rows.item_input
    return authorize_source(window['source'], ref, registry=table_rows.registry,
        run_id=table_rows.run_id, context=item_input.context, conn=item_input.conn, delivery=item_input.delivery)


def _served_kb_sources(table_rows):
    from app.services.evidence_floor_service import delivered_sources

    # The parent ACL consumes document IDs. Tool packages and local rules have
    # separate authorization and do not identify knowledge-base documents.
    refs = {ref for ref, window in table_rows.registry.delivery_windows.items()
            if window['source'].get('channel') == SECTION_TOOL
            and table_rows.registry.window_allows(ref, window['start'], window['end'])}
    return delivered_sources(table_rows.registry, refs)


def _tokens(usage, name, *, minimum=0):
    value = usage.get(name)
    return value if type(value) is int and value >= minimum else None


class _GroupCalls:
    def __init__(self, checkpoint, state, budget, table_rows, model, kwargs, cancelled):
        self.checkpoint, self.state, self.budget = checkpoint, state, budget
        self.table_rows, self.model, self.kwargs, self.cancelled = table_rows, model, kwargs, cancelled

    def call(self, stage, prepared, tools, *, pairs=None):
        from app.services.packet_tokenizer_assets import resolve_tokenizer_asset
        from app.services.tool_call_protocol import ToolCallProtocolError

        request = {}
        previous = self.state['calls']
        charged = sum(call.get('charged_tokens', call['input_estimate'] + call['output_reserved'])
                      for call in previous.values())
        first = previous.get('first', {})
        first_actual = _tokens(first, 'input_tokens', minimum=1)
        first_byte_upper = _tokens(first, 'input_estimate', minimum=1)

        def size_payload(target, payload):
            capacity = getattr(getattr(target, 'resolved', None), 'model_capacity', None) or {}
            reference = (capacity.get('packet_v2') or {}).get('platform_tokenizer')
            tokenizer = resolve_tokenizer_asset(reference) if reference else None
            model = payload.get('model')
            first_input_measurement = None
            if (first.get('input_estimate_is_byte_upper') is True
                    and first_actual is not None and first_byte_upper is not None
                    and model and first.get('model') == model):
                first_input_measurement = (first_actual, first_byte_upper)
            if tools:
                payload['tool_choice'] = dict(type='function', function=dict(name=tools[0]['function']['name']))
            estimate = prepared.first_request(self.budget, tools=tools, payload=payload,
                tokenizer=tokenizer, used_group_tokens=charged, output_cap=self.budget.output_limit(
                    FIRST_OUTPUT_CAP if tools else 3000), stage=stage,
                first_input_measurement=first_input_measurement)
            payload['max_tokens'] = estimate['max_tokens']
            request.update(input_estimate=estimate['input_tokens'], output_reserved=estimate['max_tokens'])
            if stage == 'first' and not tokenizer:
                request['input_estimate_is_byte_upper'] = True
                request['model'] = model
            if 'input_calibration' in estimate:
                request['input_calibration'] = estimate['input_calibration']
            if estimate.get('single_row_repair_exception'):
                request['single_row_repair_exception'] = True

        started = time.monotonic()

        def begin():
            previous[stage] = dict(request, status='started',
                **({'pairs': [[*pair, reasons] for pair, reasons in pairs.items()]} if pairs is not None else {}))
            if tools:
                previous[stage]['material'] = _save_material(self.table_rows, prepared)
            self.checkpoint.save(self.state)

        usage = {}
        answer = None
        repaired_lines = 0
        response = None
        try:
            with self.budget.activate():
                response = self.model([message for _, message in prepared.parts], tools,
                    **self.kwargs, max_tokens=FIRST_OUTPUT_CAP if tools else 3000,
                    single_attempt=True, should_stop=self.cancelled,
                    prepare_payload=size_payload, before_dispatch=begin)
            if stage not in previous:
                return dict(status='not_dispatched')
            usage = response.get('usage') or {}
            if tools:
                answer, repaired_lines = _submission(response)
            else:
                answer = str(response.get('content') or '')
            status = 'received' if answer else 'unparseable'
        except ToolCallProtocolError as exc:
            usage = exc.usage or {}
            status = 'unparseable'
        except ToolLoopBudgetExceeded as exc:
            status = exc.reason
        except (httpx.HTTPError, TimeoutError):
            status = 'transport_unavailable'
        except RuntimeError as exc:
            if str(exc) != 'llm_call_stopped' or not self.cancelled():
                raise
            status = 'cancelled'
        if stage not in previous:
            return dict(status=status)

        call = previous[stage]
        input_tokens = _tokens(usage, 'prompt_tokens', minimum=1)
        output_tokens = _tokens(usage, 'completion_tokens')
        call.update(status=status, input_tokens=input_tokens, output_tokens=output_tokens,
            charged_tokens=(call['input_estimate'] if input_tokens is None else input_tokens)
                + (call['output_reserved'] if output_tokens is None else output_tokens),
            wall_ms=round((time.monotonic() - started) * 1000), response=answer)
        if tools:
            call['repaired_lines'] = repaired_lines
            call['delivery'] = deepcopy(self.table_rows.registry.export_delivery_windows())
            if status == 'unparseable' and response and response.get('tool_calls'):
                call['raw_tool_calls'] = _raw_submission_calls(response)
        self.checkpoint.save(self.state)
        return call


def _apply_call(call, table_rows, targets):
    if call.get('material'):
        _restore_material(table_rows, call['material'])
    if call.get('delivery'):
        table_rows.registry.restore_delivery_windows(call['delivery'])
    _submit_rows(table_rows, call.get('response'), targets)
    authorize_saved_sources(table_rows)


def _manual_reasons(table_rows, all_pairs, prepared, outcome):
    from app.services.runtime_limits import stop_label
    notes = dict(REFERENCE_READINESS_REASONS, reference_search_unavailable='资料检索暂不可用',
        reference_original_unavailable='定位到的资料原文暂不可用',
        reference_window_budget='定位到的资料原文未能在额度内送达',
        reference_tool_unverified='关联参考资料暂不可核实')
    rejected = {(row.get('object_id'), row.get('check_id')): row['code'] for row in table_rows.item_rejections}
    table_rows.item_input_gap_notes = {
        check_id: {code: notes.get(code, stop_label(code)) for code in gaps}
        for check_id, gaps in prepared.check_input_gaps.items() if gaps
    }
    for (object_id, check_id) in all_pairs:
        pair = (object_id, check_id)
        if pair in table_rows.item_rows:
            continue
        label = {
            'started': '调用中断，未收到可核对的提交',
            'unparseable': '模型返回无法解析，未收到可核对的逐项提交',
            'transport_unavailable': '调用中断，未收到可核对的提交',
            'not_dispatched': '本次未发出模型调用',
        }.get(outcome)
        if label is None:
            label = stop_label(outcome) if outcome != 'received' else '未收到该项的有效提交'
        if rejected.get(pair, '').endswith('_identity_invalid') or rejected.get(pair) == 'check_items_source_run_invalid':
            label += '；该项引用与本次来源不符'
        table_rows.item_missing_manual[pair] = label


def run(table_rows, obj, *, binding, run_ctx, dispatch, budget, steps, revalidate,
        call_model, kwargs, cancelled, original_input, progress):
    from app.services import workflow_v2_iteration_store as store
    from app.services.common_result_exit_service import submit_result, verify_submission

    version, conn, run_id = dispatch.version_meta, dispatch.host_conn, run_ctx.run_id
    checkpoint = store.TableOneShotCheckpoint(conn, binding, run_id)
    with store.executor_lock(conn, run_id) as acquired:
        if not acquired:
            raise RuntimeError('table_one_shot_already_running')
        state = checkpoint.read() or dict(calls={}, started_at=time.time())
        final = state.get('final') or {}
        if final.get('status') == 'success':
            if not verify_submission(final, run_id=run_id, version_id=version['skill_version_id'],
                                     original_input=original_input, check_input=True):
                raise ValueError('table_one_shot_checkpoint_invalid')
            return final

        first = state['calls'].get('first')
        if first:
            bind_table_input(table_rows, obj, conn=conn, user_id=run_ctx.user_id,
                budget=budget, steps=steps, version_id=version['skill_version_id'], revalidate=revalidate, compact=True)
            prepared = _restore_material(table_rows, first['material'])
        else:
            prepared = prepare_table_one_shot(table_rows, obj, run_ctx=run_ctx, dispatch=dispatch,
                budget=budget, steps=steps, revalidate=revalidate)
        table_rows.item_revalidate()
        table_rows.item_execution_mode = MODE
        table_rows.item_missing_manual = {}
        tools = [_submission_tool()]
        # This adapter sends the planned request unchanged to the delivery observer.
        budget.message_compactor = None
        conn.commit()
        calls = _GroupCalls(checkpoint, state, budget, table_rows, call_model, kwargs, cancelled)

        all_pairs = [(o, c) for o in table_rows.item_snapshot['object_ids'] for c in table_rows.item_snapshot['check_ids']]
        first = first or calls.call('first', prepared, tools)
        _apply_call(first, table_rows, set(all_pairs))
        repair = state['calls'].get('repair')
        outcome = first['status']
        if repair:
            targets = {(o, c): gaps for o, c, gaps in repair['pairs']}
        else:
            targets = (_pair_targets(table_rows, all_pairs, prepared)
                       if first['status'] in ('received', 'unparseable', 'started', 'transport_unavailable') else {})
            # A valid response can still omit checks. Both a full re-submit and
            # a partial correction spend the same single repair slot.
        if targets and (repair or ('review' not in state['calls'] and not cancelled())):
            for pair, reasons in targets.items():
                if pair in table_rows.item_rows and pair not in table_rows.item_correction_pending:
                    table_rows.item_correction_pending[pair] = reasons
                    table_rows._count_item_correction(pair, reasons)
            if not repair:
                fix = _repair_material(table_rows, prepared, targets, run_ctx=run_ctx, dispatch=dispatch, steps=steps)
                conn.commit()
                repair = calls.call('repair', fix, tools, pairs=targets)
                prepared = fix
            _apply_call(repair, table_rows, set(targets))
            if repair.get('material'):
                prepared = PreparedTable(**repair['material']['prepared'])
            outcome = repair['status']

        if config(version).get('table_one_shot_reviewer') is True and 'repair' not in state['calls'] and not cancelled():
            saved_review = state['calls'].get('review')
            # The optional review checks actionable findings. It is not a
            # second pass over checks that have already passed.
            review_pairs = ({(o, c): reasons for o, c, reasons in saved_review.get('pairs', ())}
                if saved_review else {pair: ['issue'] for pair, item in table_rows.item_rows.items()
                                      if item['conclusion_code'] == 'issue'})
            if review_pairs:
                review_used = False

                def review(messages):
                    nonlocal review_used
                    # The shared reviewer can split its input into several requests.
                    if review_used:
                        return dict(content='')
                    review_used = True
                    request = PreparedTable([('structure', m) for m in messages], {}, prepared.row_count)
                    saved = saved_review or calls.call('review', request, [], pairs=review_pairs)
                    return dict(content=saved.get('response') or '')
                table_rows.reviewer = review
                table_rows.review_rules = str(version.get('logic_notes') or '')
                table_rows._review_saved_items(review_pairs)

        _manual_reasons(table_rows, all_pairs, prepared, outcome)
        metrics = []
        for stage, call in state['calls'].items():
            metric = dict(stage=stage, **{key: call.get(key) for key in (
                'status', 'input_tokens', 'output_tokens', 'input_estimate', 'output_reserved', 'wall_ms')},
                charged_tokens=call.get('charged_tokens', call['input_estimate'] + call['output_reserved']),
                repaired_lines=call.get('repaired_lines', 0))
            if 'input_calibration' in call:
                metric['input_calibration'] = call['input_calibration']
            metrics.append(metric)
        audit = dict(mode=MODE, physical_rows=prepared.row_count, calls=len(metrics), attempts=metrics,
            input_tokens=sum(m['input_tokens'] for m in metrics) if all(m['input_tokens'] is not None for m in metrics) else None,
            output_tokens=sum(m['output_tokens'] for m in metrics) if all(m['output_tokens'] is not None for m in metrics) else None,
            charged_tokens=sum(m['charged_tokens'] for m in metrics),
            repaired_lines=sum(m['repaired_lines'] for m in metrics),
            wall_ms=round((time.time() - state['started_at']) * 1000))
        observed_tokens = sum((m['input_tokens'] or 0) + (m['output_tokens'] or 0) for m in metrics)
        if observed_tokens > GROUP_TOKENS_PER_ROW * prepared.row_count:
            audit['group_budget_exceeded'] = True
        if state['calls'].get('repair', {}).get('single_row_repair_exception'):
            audit['single_row_repair_exception'] = True
        steps.append(dict(step='table_one_shot', **audit))
        status = 'cancelled' if cancelled() else 'success'
        result = submit_result(dict(status=status, output='{"complete":true}', warnings=[],
            trace=dict(steps=steps, table_one_shot=audit,
                       knowledge_grounding_audit=dict(served_sources=_served_kb_sources(table_rows)))),
            version=version, original_input=original_input,
            registry=table_rows.registry, run_id=run_id, item_accumulator=table_rows,
            item_stop_reason=('cancelled' if status == 'cancelled' else
                              outcome if outcome in ('input_cap', 'cumulative_input_cap') else None))
        if result['status'] == 'success':
            state['final'] = result
            checkpoint.save(state)
        progress('table_one_shot', 'done', '已生成逐项检查结果', payload=audit)
        return result
