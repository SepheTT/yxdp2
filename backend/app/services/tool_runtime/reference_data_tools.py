"""Generic drug reference tools: interaction pairs and label-package sections.

Every served text mints an ordinary host receipt whose channel is the tool name,
so item ledgers and record reports can cite it. A citation stays valid only while
the same package version is installed. Unavailable packages and unmapped names
are returned as gaps without a receipt: they can never support "no concern".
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
        'description': ('查说明书数据包：按药名（可加给药途径、规格、批准文号）选出一份说明书，返回指定章节原文，'
                        '带 source_ref 与 content，可作依据引用；match_level 说明产品对上的程度，'
                        '“仅成分一致”不是同一产品。本院说明书在已绑定资料里，用资料检索工具读取。'
                        '数据包不可用或没找到时返回 reason_codes，不能据此判断说明书没有相关内容。'),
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
    detail = '、'.join(REFERENCE_REASON_LABELS[r] for r in reasons)
    return f'本环境{detail}；本次运行{library}不可用，不要再调用，相关内容请标为需人工核对。'


def unavailable_reference_tools(names):
    """Probe only declared reference tools; never change the skill declaration."""
    unavailable = {}
    for name in sorted(set(names) & REFERENCE_DATA_TOOLS):
        if name == DRUG_LABEL_TOOL:
            package, reasons = label_package()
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


def reference_package_warnings(version):
    from app.services.tool_runtime.tool_authority import load_tool_runtime_tools
    if version.get('execution_protocol') != 'tool_runtime_v1':
        return []
    declaration = load_tool_runtime_tools(version.get('tool_runtime_tools_json')) or {}
    return [unavailable_notice(name, reasons) for name, reasons in
            unavailable_reference_tools(declaration.get('enabled_tools', [])).items()]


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


def package_sections(package, product, sections, registry):
    """Package fallback shared by the generic tool and record reference reads."""
    from app.services import label_library
    found = package.find(product, sections)
    results = []
    for hit in found['results']:
        label_id = hit['locator']['label_id']
        text = hit['text'][:MAX_SECTION_CHARS]
        results.append(dict(section_name=hit['section'], title=hit['title'], content=text,
            truncated=len(hit['text']) > len(text), page_no=None, provider='package',
            match_level=label_library.LEVEL_LABEL[hit['locator']['level']],
            source_ref=_mint(registry, document_id=f'label:{package.version}:{label_id}',
                document_name=hit['title'], chunk_id=f"{label_id}#{hit['section']}", text=text,
                channel=DRUG_LABEL_TOOL)))
    return results, list(found['reason_codes'])


def label_sections(args, registry):
    from app.services import label_library
    package, reasons = label_package()
    if package is None:
        return dict(ok=True, results=[], reason_codes=reasons)
    sections = list(dict.fromkeys(args.get('sections') or label_library.QA_DEFAULT_SECTIONS))[:MAX_SECTIONS]
    product = dict(name=args['name'], route=args.get('route'), specification=args.get('spec'),
                   approval_number=args.get('approval_number'))
    results, reasons = package_sections(package, product, sections, registry)
    return dict(ok=True, package_version=package.version, results=results, reason_codes=reasons)


def receipt_current(receipt):
    """A reference-data citation holds only while its package version is still installed."""
    from app.services import label_library
    kind, _, rest = receipt.document_id.partition(':')
    try:
        if kind == 'ddi':
            path = os.environ.get('CHECK_RUNNER_DDI_PACKAGE')
            manifest = json.loads((Path(path) / 'manifest.json').read_text(encoding='utf-8')) if path else {}
            return manifest.get('package_version') == rest
        if kind == 'label':
            package = label_library.load()
            return package is not None and rest.startswith(package.version + ':')
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return False
    return False


def build_reference_tool(name):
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
            payload = execute(args, dispatch.knowledge_receipt_registry)
            reasons = [r for r in payload.get('reason_codes', []) if r in REFERENCE_PACKAGE_UNAVAILABLE]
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
