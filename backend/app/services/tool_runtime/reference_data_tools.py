"""Generic drug reference tools: interaction pairs and confirmed-label/package sections.

Package text mints host receipts on the tool channel; hospital originals reuse
confirmed-card receipts. Item ledgers and record reports verify each through its
existing evidence path. Unavailable sources and unmapped names are gaps without
a receipt: they can never support "no concern".
"""
# Package modules are imported where used: their import chain reaches the
# report validators that import the tool names below.
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from app.services.tool_runtime.registry import Realm, ToolBuilder, ToolDispatchResult, ToolSpec

DRUG_INTERACTION_TOOL = 'check_drug_interactions'
DRUG_LABEL_TOOL = 'read_drug_label'
REFERENCE_DATA_TOOLS = frozenset({DRUG_INTERACTION_TOOL, DRUG_LABEL_TOOL})
MAX_SECTION_CHARS = 4000
MAX_SECTIONS = 10
LABEL_PACKAGE_SOURCE = '说明书数据包'
LEVEL_TEXT = {'Major': '严重', 'Moderate': '中度', 'Minor': '轻微', 'Unknown': '未分级'}

SPECS = {name: ToolSpec(name, Realm.HOST_CONTEXT, 'read', False, True) for name in sorted(REFERENCE_DATA_TOOLS)}
SCHEMAS = {
    DRUG_INTERACTION_TOOL: {'type': 'function', 'function': {'name': DRUG_INTERACTION_TOOL,
        'description': ('查药物相互作用库：对给出的药名两两核对。每对返回 status 与 note；'
                        'hit / not_listed / same_ingredient 是已核对结果，带 source_ref 与 content，可作依据引用；'
                        'unmapped（药名未映射）、out_of_library、db_unavailable 是“未能核对”，没有 source_ref，'
                        '不能当成“未发现相互作用”。'),
        'parameters': {'type': 'object', 'properties': {
            'drugs': {'type': 'array', 'minItems': 2, 'maxItems': 30,
                      'items': {'type': 'string', 'minLength': 1, 'maxLength': 100}},
        }, 'required': ['drugs'], 'additionalProperties': False}}},
    DRUG_LABEL_TOOL: {'type': 'function', 'function': {'name': DRUG_LABEL_TOOL,
        'description': ('查说明书：按药名（可加给药途径、规格、批准文号）先选本次运行可读的本院已确认说明书，无本院说明书时查说明书数据包。'
                        '本院有候选但产品未确定时，请先确认产品。本院排除页影响的章节可用同批准文号的数据包文字补充。'
                        '答复时保留排除页提示，使用补充文字时标明出自“说明书数据包”。'
                        '可请求“分类路径”读取数据包收录的分类信息。'
                        '带 source_ref 与 content，可作依据引用；match_level 说明产品对上的程度，'
                        '“仅成分一致”不是同一产品。'
                        '两种来源都无法提供时返回 reason_codes，不能据此判断说明书没有相关内容。'),
        'parameters': {'type': 'object', 'properties': {
            'name': {'type': 'string', 'minLength': 1, 'maxLength': 100},
            'route': {'type': 'string', 'maxLength': 50},
            'spec': {'type': 'string', 'maxLength': 100},
            'approval_number': {'type': 'string', 'maxLength': 100},
            'sections': {'type': 'array', 'minItems': 1, 'maxItems': MAX_SECTIONS,
                         'items': {'type': 'string', 'minLength': 1, 'maxLength': 50},
                         'description': '章节名，如 适应症、用法用量、禁忌、药物相互作用；不填时取这四节。'},
        }, 'required': ['name'], 'additionalProperties': False}}},
}


# The library itself could not be read; per-drug coverage gaps are not listed here.
REFERENCE_PACKAGE_UNAVAILABLE = frozenset({'ddi_package_not_installed', 'ddi_package_unavailable', 'ddi_package_hash_mismatch',
    'label_package_unavailable', 'label_package_hash_mismatch'})
MAX_UNAVAILABLE_RETRIES = 3


def unavailable_notice(name, reasons):
    from app.services.evidence_floor_service import REFERENCE_REASON_LABELS
    library = '药品说明书库' if name == DRUG_LABEL_TOOL else '药物相互作用库'
    detail = ('既没有可读取的已确认本院说明书，说明书数据包也未安装或不可用'
              if name == DRUG_LABEL_TOOL else '、'.join(REFERENCE_REASON_LABELS[r] for r in reasons))
    return f'本环境{detail}；本次运行{library}不可用，不要再调用，相关内容请标为需人工核对。'


def reference_reader_notice(name, *, publishing=False):
    material = '药品说明书' if name == DRUG_LABEL_TOOL else '药物相互作用资料'
    if publishing:
        return f'当前无法查阅{material}。如需这类依据，请先补充资料并重新试跑。'
    return f'本次无法查阅{material}，涉及这类资料的内容请人工核对。'


def hospital_labels_available(conn=None, actor=None, run_id=None):
    from app.services.material_blocks import label_catalog as cards
    if conn is None or not hasattr(conn, 'execute') or not actor:
        return False
    if run_id:
        return cards.tool_catalog_available(conn, run_id, actor)
    # Publish warnings use the publishing actor's ACL, not an administrative inventory.
    from fastapi import HTTPException
    try:
        return any(not d['reason'] for d in cards.inventory(conn, actor))
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        return False


def unavailable_reference_tools(names, *, conn=None, actor=None, run_id=None):
    """Probe only declared reference tools; never change the skill declaration."""
    unavailable = {}
    for name in sorted(set(names) & REFERENCE_DATA_TOOLS):
        if name == DRUG_LABEL_TOOL:
            package, reasons = label_package()
            if reasons and hospital_labels_available(conn, actor, run_id):
                reasons = []
            # Label packages are owned by label_library's shared cache.
        else:
            from app.services import ddi_library
            package, reasons = None, []
            try:
                package = ddi_library.load()
                if package is None:
                    reasons = ['ddi_package_not_installed']
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
                reasons = ['ddi_package_hash_mismatch' if str(exc) == 'ddi_package_hash_mismatch'
                           else 'ddi_package_unavailable']
            finally:
                if package is not None:
                    package.close()
        if reasons:
            unavailable[name] = reasons
    return unavailable


def record_reference_gap(dispatch, name, reasons):
    if name in dispatch.reference_tool_gaps:
        return
    gap = dict(tool=name, reason_codes=list(reasons), notice=unavailable_notice(name, reasons))
    dispatch.reference_tool_gaps[name] = gap
    dispatch.warnings.append(gap['notice'])
    dispatch.trace_steps.append(dict(tool='reference_package_unavailable', reference_tool=name,
        reason_codes=list(reasons), notice=gap['notice'], phase='coverage_gap'))
    accumulator = getattr(dispatch, 'table_row_accumulator', None)
    if accumulator is not None:
        # Host knowledge of an unavailable library is a gap even without a call.
        # Do not mark the tool as called or mint evidence for this observation.
        accumulator.reference_tools_unverified.setdefault(name, []).append(dict(reason_codes=list(reasons)))


def reference_tools_prompt(dispatch):
    return ''.join('\n[参考资料缺口] ' + gap['notice'] for gap in dispatch.reference_tool_gaps.values())


def reference_package_warnings(version, *, conn=None, actor=None):
    from app.services.tool_runtime.tool_authority import load_tool_runtime_tools
    if version.get('execution_protocol') != 'tool_runtime_v1':
        return []
    declaration = load_tool_runtime_tools(version.get('tool_runtime_tools_json')) or {}
    return [reference_reader_notice(name, publishing=True) for name in
            unavailable_reference_tools(declaration.get('enabled_tools', []), conn=conn, actor=actor)]


def _mint(registry, *, document_id, document_name, chunk_id, text, channel):
    receipt = registry.mint(document_id=document_id, document_name=document_name, usage='citation',
        runtime_owner='tool_runtime', locator_kind='chunk', chunk_id=chunk_id, excerpt=text,
        evidence_text_hash=hashlib.sha256(text.encode()).hexdigest(), origin_run_id=registry.run_id,
        channel=channel, delivery_window=(0, len(text)) if registry.windowed_delivery else None)
    return receipt.source_ref


def pair_text(pair):
    def name(key):
        found = pair.get(key + '_ingredients')
        return f"{pair[key]}（{'+'.join(found)}）" if found else pair[key]
    head = f"{name('a')} 与 {name('b')}：{pair['note']}"
    if pair['status'] == 'hit':
        head += f"（{LEVEL_TEXT.get(pair['level'], pair['level'])}）"
        if pair.get('mechanism'):
            head += f"。说明：{pair['mechanism']}"
    if pair.get('shared_ingredients'):
        head += f"。共同成分：{'、'.join(pair['shared_ingredients'])}"
    return head


def interactions(args, registry):
    from app.services import ddi_library
    out = ddi_library.pair_status(args['drugs'])
    package = out['package']
    for pair in out['pairs']:
        if package is None or pair['status'] not in ('hit', 'not_listed', 'same_ingredient'):
            continue
        text = pair_text(pair)
        key = hashlib.sha256(json.dumps([pair['a'], pair['b']], ensure_ascii=False).encode()).hexdigest()[:16]
        pair.update(content=text, source_ref=_mint(registry, document_id='ddi:' + package['package_version'],
            document_name=f"药物相互作用库（{package['package_version']}）", chunk_id='pair:' + key,
            text=text, channel=DRUG_INTERACTION_TOOL))
    return dict(ok=True, package=package, reason_codes=out['reason_codes'], results=out['pairs'])


def label_package():
    from app.services import label_library
    try:
        package = label_library.load()
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        return None, ['label_package_hash_mismatch' if str(exc) == 'label_package_hash_mismatch'
                      else 'label_package_unavailable']
    return package, [] if package is not None else ['label_package_unavailable']


def package_identity(package):
    from app.services.check_items_contract import digest
    return dict(package_version=package.version, sqlite_sha256=package.sqlite_sha256,
                manifest_hash=digest(json.loads(package._cache_key[1])))


def package_sections(package, product, sections, registry, *, exact_approval=False, allow_variants=False,
                     package_pin=None):
    """Package fallback shared by the generic tool and record reference reads."""
    from app.services import label_library
    found = package.find(product, sections, **({'exact_approval': True} if exact_approval else {}),
                         **({'allow_variants': True} if allow_variants else {}))
    from app.services.check_items_contract import digest
    document_prefix = f'label-pin:{digest(package_pin)}' if package_pin is not None else f'label:{package.version}'
    results = []
    for hit in found['results']:
        label_id = hit['locator']['label_id']
        text = hit['text'][:MAX_SECTION_CHARS]
        title = f"{LABEL_PACKAGE_SOURCE} · {hit['title']}"
        results.append(dict(section_name=hit['section'], title=title, content=text,
            truncated=len(hit['text']) > len(text), original_chars=len(hit['text']),delivered_chars=len(text),
            tail_readable=False, page_no=None, provider='package', source=LABEL_PACKAGE_SOURCE,
            locator=hit['locator'],
            match_level=label_library.LEVEL_LABEL[hit['locator']['level']],
            source_ref=_mint(registry, document_id=f'{document_prefix}:{label_id}',
                document_name=title, chunk_id=f"{label_id}#{hit['section']}", text=text,
                channel=DRUG_LABEL_TOOL)))
        if hit['locator']['level'] in label_library.VARIANT_LEVELS:
            results[-1]['variant_level'] = hit['locator']['level']
    return results, list(found['reason_codes'])


def label_fallback(hospital, product, sections, registry, *, bind_package=False):
    """Keep original windows; fill only pinned, OCR-affected hospital sections."""
    from app.services.label_library import section_aliases
    from app.services.label_package_fallback import ocr_notices, package_query, PRODUCT_CONFIRMATION_NOTICE

    results = hospital['results']
    missing = [s for s in sections if not any(
        h['section_name'] in section_aliases(s) and h.get('section_complete', True) for h in results)]
    selected = hospital['selection']
    matched = hospital.get('matched_doc_ids') or []
    has_hospital = bool(matched or selected.get('selection_reason'))
    reasons = list(hospital['reason_codes'])
    notices = ocr_notices(hospital, sections)
    if has_hospital:
        reasons.extend('label_section_missing:' + s for s in missing)
    fallback, package, package_pin = [], None, None
    query = package_query(hospital, product, sections, allow_unmatched=bool(missing))
    if query:
        query_product, query_sections, exact = query
        package, package_reasons = label_package()
        if package is not None:
            if bind_package:
                package_pin = package_identity(package)
            fallback, package_reasons = package_sections(package, query_product, query_sections, registry,
                                                         exact_approval=exact, package_pin=package_pin)
        if exact:
            for hit in fallback:
                section = hit['section_name']
                hit['notice'] = notices[section] + '该节补充文字来自说明书数据包（批准文号一致）。'
                notices[section] = hit['notice']
        reasons.extend(package_reasons)
    return dict(results=[*results, *fallback], reason_codes=list(dict.fromkeys(reasons)),
                **({'notice': PRODUCT_CONFIRMATION_NOTICE} if 'needs_product_confirmation' in reasons else {}),
                **({'package_version': package.version} if package is not None else {}),
                **({'package_pin': package_pin} if package_pin is not None else {}),
                **({'ocr_notices': list(notices.values())} if notices else {}))


def label_sections(args, registry, *, conn=None, run_id=None, actor=None, bind_package=False):
    from app.services import label_library
    requested = list(dict.fromkeys(args.get('sections') or label_library.QA_DEFAULT_SECTIONS))
    sections = requested[:MAX_SECTIONS]
    product = dict(name=args['name'], route=args.get('route'), specification=args.get('spec'),
                   approval_number=args.get('approval_number'))
    hospital = dict(results=[], reason_codes=[], selection={})
    if conn is not None and hasattr(conn, 'execute') and run_id and actor:
        from app.services.material_blocks.label_sections import LabelReader
        hospital = LabelReader(conn, run_id, actor, registry).read_product(product, sections)
        hospital['results'] = [dict(hit, provider='hospital', source='本院说明书') for hit in hospital['results']]
    answer = label_fallback(hospital, product, sections, registry, bind_package=bind_package)
    from app.services.runtime_limit_visibility import safe_hit as limit_hit
    entries=[]
    if len(requested)>len(sections):
        entries.append(limit_hit('object_count_cap',phase='read',limit_key='reference.sections',
            effective_value=MAX_SECTIONS,used=len(sections),attempted=len(requested),unit='objects',
            measurement='actual',source='platform_default',effect='unknown',unfinished=[dict(
                kind='not_started',known=True,scope_ref=dict(section_names=requested[MAX_SECTIONS:]),
                remaining=len(requested)-len(sections))]))
    for result in answer['results']:
        if result.get('truncated') and type(result.get('original_chars')) is int:
            entries.append(limit_hit('read_window_cap',phase='read',limit_key='reference.section_chars',
                effective_value=MAX_SECTION_CHARS,used=len(result.get('content') or ''),unit='chars',measurement='actual',
                source='platform_default',effect='incomplete',unfinished=[dict(kind='unread',known=True,
                    scope_ref=dict(source_ref=result['source_ref']),expected=result['original_chars'],
                    delivered=len(result.get('content') or ''),remaining=result['original_chars']-len(result.get('content') or ''),
                    tail_readable=False)]))
    return dict(ok=True, **answer, selection=hospital['selection'], limit_hits=entries)


def receipt_current(receipt, *, require_package_pin=False):
    """Verify pinned lookup receipts against the currently installed package."""
    from app.services import label_library
    kind, _, rest = receipt.document_id.partition(':')
    try:
        if kind == 'ddi':
            path = os.environ.get('CHECK_RUNNER_DDI_PACKAGE')
            manifest = json.loads((Path(path) / 'manifest.json').read_text(encoding='utf-8')) if path else {}
            return manifest.get('package_version') == rest
        if kind == 'label-pin':
            from app.services.check_items_contract import digest
            package = label_library.load()
            return package is not None and rest.partition(':')[0] == digest(package_identity(package))
        if kind == 'label' and not require_package_pin:
            package = label_library.load()
            return package is not None and rest.startswith(package.version + ':')
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return False
    return False


def _frozen_name(value):
    # Imported cells can include a leading administrative tag and trailing
    # annotations. Keep product qualifiers and internal name components.
    from app.services.material_blocks.label_catalog import unresolved_name_notes
    from app.services.patient_record_medication_vocabulary import normalize_width, strip_name_notes

    normalized = normalize_width(value)
    leading, bracket, stem = normalized.partition(')')
    if normalized.startswith('(') and bracket and stem.strip() and not unresolved_name_notes([leading + bracket]):
        normalized = stem.strip()
    return strip_name_notes(normalized)[0]


def build_reference_tool(name, *, frozen_fields=False):
    execute = interactions if name == DRUG_INTERACTION_TOOL else label_sections
    title = '查药物相互作用' if name == DRUG_INTERACTION_TOOL else '查说明书'

    def build_executor(run_ctx, dispatch):
        def guarded(args):
            gap = dispatch.reference_tool_gaps.get(name)
            if gap is not None:
                retries = dispatch.reference_tool_short_circuits.get(name, 0) + 1
                dispatch.reference_tool_short_circuits[name] = retries
                return ToolDispatchResult(dict(ok=True, results=[], reason_codes=list(gap['reason_codes']),
                    notice=gap['notice'], reference_package_short_circuit=True, retry_count=retries,
                    **(dict(stop_reason='tool_call_repeated') if retries > MAX_UNAVAILABLE_RETRIES else {})))
            if frozen_fields:
                if name == DRUG_LABEL_TOOL:
                    args = dict(args, name=_frozen_name(args['name']))
                else:
                    args = dict(args, drugs=[_frozen_name(value) for value in args['drugs']])
            payload = execute(args, dispatch.knowledge_receipt_registry, **(
                dict(conn=dispatch.host_conn, run_id=run_ctx.run_id, actor=run_ctx.user_id)
                if name == DRUG_LABEL_TOOL else {}))
            reasons = [r for r in payload.get('reason_codes', []) if r in REFERENCE_PACKAGE_UNAVAILABLE]
            if name == DRUG_LABEL_TOOL and reasons and hospital_labels_available(
                    dispatch.host_conn, run_ctx.user_id, run_ctx.run_id):
                reasons = []
            if reasons:
                record_reference_gap(dispatch, name, reasons)
                payload = dict(payload, notice=dispatch.reference_tool_gaps[name]['notice'])
            return ToolDispatchResult(payload)
        return guarded

    return ToolBuilder(schema=SCHEMAS[name],
        build_executor=build_executor,
        redact_result=lambda payload: {k: payload[k] for k in ('ok', 'reason_codes', 'package_version',
            'notice', 'reference_package_short_circuit', 'retry_count', 'stop_reason') if k in payload}
            | {'result_count': len(payload.get('results') or [])},
        display_projection=lambda *_: dict(display_title=title, display_summary='读取药品参考数据'))
