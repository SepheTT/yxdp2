"""Prepare first-judgment inputs for one frozen table object, without dispatching a model."""

from dataclasses import asdict, dataclass
import json
from itertools import groupby

from jsonschema import Draft7Validator
from psycopg import OperationalError

from app.services import document_retrieval_gateway as kb, reference_lookup
from app.services.check_items_contract import TABLE_MARKER, bind_table_input, item_prompt
from app.services.material_blocks.skill_input import config
from app.services.packet_v2_input import input_upper
from app.services.skill_reference_scope_service import resolve_run_doc_ids
from app.services.skill_rule_basis_service import deliver_rule_windows, skill_rule_contract
from app.services.tool_loop_budget import ToolLoopBudgetExceeded
from app.services.tool_runtime import reference_data_tools, skill_rules_tool
from app.services.tool_runtime.document_delivery import encoded
from app.services.tool_runtime.read_skill_kb_section_tool import (
    MAX_CHARS, NAME as SECTION_TOOL, _list, ordered_children,
)
from app.services.tool_runtime.tool_authority import load_tool_runtime_tools


FIRST_INPUT_CAP = 18_000
FIRST_OUTPUT_CAP = 8192
GROUP_TOKENS_PER_ROW = 15_000
SEARCH_TOOL = 'search_skill_kb'


@dataclass
class PreparedTable:
    parts: list[tuple[str, dict]]
    check_input_gaps: dict[str, list[str]]
    row_count: int

    def first_request(self, budget, *, tools, model='', temperature=None, tokenizer=None,
                      used_group_tokens=0, output_cap=FIRST_OUTPUT_CAP):
        """Count the entire first request and reserve output from the remaining group budget.

        The receiving runtime owns attempt accounting and must use its observed usage
        (or retain the reservation) before admitting a retry or a repair.
        """
        if used_group_tokens < 0:
            raise ValueError('table_one_shot_group_usage_invalid')
        messages = [message for _, message in self.parts]
        # Include transport and submission schema with the maximum candidate
        # output setting. Reducing that setting only reduces the serialized size.
        payload = budget.payload(messages, tools, dict(
            model=model, temperature=temperature, max_tokens=FIRST_OUTPUT_CAP))
        structure = {'content': encoded({k: v for k, v in payload.items() if k != 'messages'})}
        counted = [structure, *messages]
        estimate = input_upper(counted, tokenizer)
        if estimate > min(FIRST_INPUT_CAP, budget.max_input):
            raise ToolLoopBudgetExceeded('input_cap')
        max_tokens = min(FIRST_OUTPUT_CAP, output_cap,
                         GROUP_TOKENS_PER_ROW * self.row_count - used_group_tokens - estimate)
        if max_tokens <= 0:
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
                    max_tokens=max_tokens, input_tokens=estimate, input_breakdown=breakdown)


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
    return PreparedTable(parts=parts, check_input_gaps=gaps, row_count=len(obj['rows']))
