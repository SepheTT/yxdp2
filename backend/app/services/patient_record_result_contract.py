"""Encounter-only report gate. Receipt validity is not clinical correctness."""
import json
import re
import unicodedata
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache
from fastapi import HTTPException
from app.core.measurement_units import LITERAL_UNIT_SPELLINGS, UNIT_SYNONYMS
from app.services.patient_record_runtime_source import location_text
from app.services import patient_record_qa_evidence as evidence
from app.services import patient_record_run_context as contexts
from app.services.knowledge_source_projection_service import SCOPE_SKILL_KB, extract_source_markers
from app.services.tool_runtime.reference_data_tools import REFERENCE_DATA_TOOLS

CLINICAL_STATUS = 'pending_pharmacist_review'
ISSUE_FIELDS = ('problem', 'trigger', 'reasoning', 'recommendation')
TOKEN = re.compile(r'\{(fact|basis):([^{}\s]+)\}')
DIMENSIONS = ('medication', 'diagnosis', 'lab', 'vital_sign', 'procedure', 'allergy', 'history', 'course', 'observation', 'other')
GAP_CODES = ('record_evidence_missing', 'basis_not_found', 'coverage_incomplete', 'recognition_uncertain')
# Fallback labels for old model gaps without a detail.
MODEL_GAP_DETAILS = dict(record_evidence_missing='模型标注：病历中未找到所需记载，需人工核对',
    basis_not_found='模型标注：未找到可核对的依据，需人工核实',
    coverage_incomplete='模型标注：部分内容未能完成核查，需人工复核',
    recognition_uncertain='模型标注：原文识别存疑，需人工核对')
NOT_APPLICABLE_CATEGORIES = ('solvent_or_carrier', 'basic_infusion', 'contrast_agent', 'topical_disinfectant', 'outside_requirement')
MEDICATION_CHECKS = dict(indication='适应证', dose='剂量', frequency='频次', duration='疗程/时长',
    route='途径', solvent='溶媒', duplication='重复用药', interaction='相互作用/配伍',
    contraindication='禁忌/特殊人群', antimicrobial='抗菌药物专项')
REPORT_CONTRACT_KIND = 'patient_record_report'
REPORT_FORMAT_NOTICE = {'code': 'patient_record_report_normalized', 'message': '已改用系统规定的病历报告格式'}


def report_shape(context):
    """The model-facing shape shared by runtime and authoring catalogue."""
    return {
        'encounter_ref': {k: context[k] for k in ('encounter_id', 'version_id')},
        'facts': [{'fact_id': 'f1', 'dimension': 'medication',
                   'record_refs': [{'source_ref': '<source_ref>'}]}],
        'issues': [{'problem': '请核对 {fact:f1}', 'trigger': '{fact:f1}',
                    'reasoning': '参考 {basis:本运行KB的source_ref}', 'fact_ids': ['f1'],
                    'basis_refs': [{'source_ref': '本运行KB的source_ref'}], 'recommendation': '请药师审核'}],
        'notes': [{'text': '已按目标内容查找，本次病历未见相应记载，需补充材料后核对', 'fact_ids': []}],
        'ledger': [{'entry_id': '本次用药清单实际返回的entry_id', 'verdict': 'not_checked', 'reason': '未完成检查',
                    'dimensions': {'route': {'verdict': 'checked', 'reason': '途径已查'}}}],
        'gaps': [{'code': 'record_evidence_missing', 'fact_ids': [], 'detail': '缺少哪项病历记载'}],
    }


def authoring_format_statement():
    fields = '/'.join(report_shape({'encounter_id': '', 'version_id': ''}))
    return f'绑定一次就诊的 skill，其最终输出由宿主报告契约规定（{fields}），skill 不自定义顶层输出字段；真实用药问题写在 issues，范围与无法检查的说明写在 notes，不计问题。已查未见且无原文的说明写 notes，fact_ids 为空，不自建 fact；缺病历材料时写 gaps 的 record_evidence_missing。逐药台账支持 not_applicable，必须给固定 category_code 和短 reason，单列不适用，不计已查或未查'


def report_json_schema():
    """Project the shared model-facing example to syntax constraints, not evidence.

    Empty example arrays are ID lists. Example strings are types, never enums
    or patient identifiers. The host remains responsible for all semantics.
    """
    def shape(value):
        if isinstance(value, dict):
            properties = {key: shape(item) for key, item in value.items()}
            return dict(type='object', properties=properties, required=list(properties), additionalProperties=False)
        if isinstance(value, list):
            return dict(type='array', items=shape(value[0]) if value else {'type': 'string'})
        if isinstance(value, str):
            return {'type': 'string'}
        raise TypeError('unsupported_report_shape_type')
    schema = shape(report_shape({'encounter_id': '', 'version_id': ''}))
    schema['required'].remove('notes')  # Additive: old output remains syntactically valid too.
    schema['properties']['notes']['description'] = '说明，不计问题：无目标药/无检查对象、因缺材料或依据无法检查、范围解释；已查未见且无原文时fact_ids为空，不自建fact。真实用药问题及有指征却漏用的指控必须写issues。'
    schema['properties']['notes']['items']['required'] = ['text']
    schema['properties']['notes']['items']['properties']['text']['minLength'] = 1
    gap = schema['properties']['gaps']['items']
    gap['required'].remove('detail')
    gap['properties']['detail'].update(minLength=1, maxLength=60,
        description='模型说明，不可引用，不作事实或依据；纯文本说明缺少什么，不用引用占位符。')
    schema['properties']['issues']['description'] = '具体用药或治疗的真实问题，包括有指征却漏用的遗漏指控；无法检查和范围解释写notes。'
    # Additive contract: old results have no dimensions; a basis gap is optional.
    ledger = schema['properties']['ledger']['items']
    ledger['required'] = ['entry_id']
    ledger['properties']['dimensions']['properties'] = {key: shape({'verdict': '', 'reason': '', 'basis_not_found': ''}) for key in MEDICATION_CHECKS}
    ledger['properties']['dimensions']['required'] = []
    for dimension in ledger['properties']['dimensions']['properties'].values():
        dimension['required'].remove('basis_not_found')
    # Preserve the existing whole-drug exemption in constrained decoding too.
    ledger['properties']['category_code'] = {'type': 'string'}
    # Like verdict, recognition semantics belong to the host gate, not decoding.
    ledger['properties']['drug_classification'] = shape({'status': '', 'classes': [''], 'in_requirement': ''})
    ledger['properties']['drug_classification']['required'].remove('in_requirement')
    return schema


def normalize_result_contract(input_schema, output_schema):
    """Replace encounter output declarations in place; ordinary skills are untouched."""
    from app.services.patient_record_skill_input import schema_fields

    if not any(f.get('type') == 'encounter' for f in schema_fields({'input_schema': input_schema})):
        return False
    current = output_schema.get('result_contract') or {}
    if current.get('schema_version') == 'check_items/v1':
        from app.services.check_items_contract import validate_declaration
        validate_declaration(current)
        return False
    from app.services.result_display import display_for
    contract = {'kind': REPORT_CONTRACT_KIND, 'description': '系统规定的病历报告格式', 'required_keys': [],
                'display': display_for(current)}
    changed = output_schema.get('result_contract') != contract
    output_schema['result_contract'] = contract
    return changed


def report_prompt(context, *, ledger=True):
    if not ledger:
        return general_report_prompt(context)
    return '\n[病历报告宿主契约]\n' + json.dumps(report_shape(context), ensure_ascii=False) + (
        '\n最终答复必须仅为严格 JSON，最外层直接是报告字段，不套示例名、report 或其他外壳，不写 Markdown、摘要、状态或文件。'
        'facts 只需 fact_id/dimension/record_refs；record_ref 只需 source_ref，可选 subrange:{start,end}（原文回执的绝对字符范围）。'
        '示例中的 <source_ref> 仅为格式占位，须替换为本运行实际交付的原文回执。引用计算结果只需写 fact_id，record_refs 由宿主绑定。'
        '宿主补齐字面原文、页码、unit、质量、扫描/手写标记及原页链接。不得引用分类、搜索候选或用药清单导航ID。'
        'raw_fields/assertion 可省略；若提供仍按原文字面检查，不匹配会标未核实。'
        'notes 写说明，不计问题：没有目标药/无检查对象、因缺材料或依据导致某项无法检查、对检查范围的解释。'
        '每项为 {text, fact_ids?}，text 非空纯文本，不用引用占位符；fact_ids 可省略，无事实引用时用空数组。无说明用 notes:[]。'
        '已查未见（not_found）且无原文时，说明写 notes，fact_ids:[]，不自建 fact 或编造 source_ref；缺病历材料可写 gaps:{code:record_evidence_missing,fact_ids:[],detail:缺少的具体记载}。'
        'issues 只写对具体用药或治疗的真实问题；有指征却漏用、应给予却未给予等遗漏指控仍是问题，必须写 issues。'
        'notes 不代替逐药台账，未检查维度仍写 not_checked 和原因，不得把已发现的问题藏入 notes。'
        'issues 正文仅写结论性描述，禁止粘贴原文片段、表格或内部引用标记；原文出处只通过 fact_ids/basis_refs 列出。'
        'issues 四个正文允许自由分析，也可使用 {fact:ID}/{basis:source_ref} 占位符。'
        '分析提及的患者事实必须来自 fact_ids 引用的已核实 facts，不得补造药名、剂量或日期。'
        '指南中的数字、日期必须引用 basis_refs，且来自本运行实际返回的 KB 段落。'
        '判定标准也可引用 read_skill_rules 返回的技能规则原文；规则只说明标准，不证明患者事实。'
        '问题正文与建议中的推荐/对照药名，只能使用所引指南原文中逐字出现的药名；'
        '指南只给出类别时只写类别，不得自行举具体药名。药名须逐字存在于本问题basis_refs已接受且实际交付的原文，不借其他问题依据或相近药名。'
        '天数/周数也可由本问题fact_ids所引已核实原文中的完整日期核对（日期差或首尾都计的天数，7天为1周），须写明起止日期对应的事实。'
        '其余时长/间隔/剂量换算只能引用平台计算结果及其fact_id，禁止自行算术；缺计算结果保留人工缺口。'
        '正文引用平台计算时逐字使用display，不自行四舍五入、换单位或增加另一种数字写法。'
        '除上述日期差核对外，正文数值不在患者字面、所引用的平台计算结果或本问题指南字面中，证据门仍标未引用。'
        'fact_ids 必须列出全部患者事实引用。无依据用空 basis_refs。'
        '问题按数组顺序编号 I1、I2…（可选 issue_id 必须等于该编号）。'
        'ledger 每个实际交付的医嘱/出院带药 drug entry_id 恰好一行，verdict 为 no_concern、issue:I1、partial_checked、not_checked、not_applicable 或 class_confirmation_required。'
        '逐维度检查时只写有结论的维度，每项 verdict 为 checked、issue:Ix、not_applicable、not_checked，reason 非空。'
        '允许的维度键：' + ','.join(MEDICATION_CHECKS) + '。'
        '省略的维度宿主补 not_checked／模型未判断；已知事实/依据缺口仍写 not_checked 和原因。'
        '有 dimensions 的行只需 entry_id/dimensions，药级 verdict/reason 由宿主汇总。'
        '各维度独立，缺某维度的事实或依据仅阻断依赖它的检查，不阻断其余可判维度。'
        'not_checked 如因缺依据，加 basis_not_found 写缺哪类资料（如儿童剂量），宿主按药品汇总公开缺口；缺事实不标缺依据。'
        '药级 verdict 由宿主汇总：问题优先；全适用维度已查无问题为 no_concern；部分已查为 partial_checked；全部未查为 not_checked。'
        '整药not_applicable不填dimensions，category_code必填：solvent_or_carrier/basic_infusion/contrast_agent/topical_disinfectant/outside_requirement；reason说明类别及排除理由，不计已查/未查。'
        + classification_prompt() +
        'no_concern 的 reason 必须非空，说明已检查项；未完成的维度用 not_checked 并说明原因。不要编造 entry_id 或问题编号。'
        'raw_fields 字段名仅为英文标识符；dimension 可选：' + ','.join(DIMENSIONS) + '。'
        '补充病人资料 refs 使用交付的 sup_ 回执，facts 来源由宿主标为 supplemental_patient_data；参考附件只能进 basis_refs。'
        '补充资料与病历中心的事实冲突时并列列出，不覆盖、不自行裁决。附件用药不得写入主 ledger。'
        + gap_prompt() + '逐维度依据缺口由 dimensions 的 basis_not_found 汇总，不输出附件草稿。'
    )


def general_report_prompt(context):
    """Record checks without a medication ledger: any issue the skill asks for, same evidence gates."""
    shape = {k: v for k, v in report_shape(context).items() if k != 'ledger'}
    shape['issues'][0]['recommendation'] = '整改建议'
    return '\n[病历报告宿主契约]\n' + json.dumps(shape, ensure_ascii=False) + (
        '\n最终答复必须仅为严格 JSON，最外层直接是报告字段，不套示例名、report 或其他外壳，不写 Markdown、摘要、状态或文件。'
        '本技能不逐药，不输出 ledger。'
        'facts 只需 fact_id/dimension/record_refs；record_ref 只需 source_ref，可选 subrange:{start,end}（原文回执的绝对字符范围）。'
        '示例中的 <source_ref> 仅为格式占位，须替换为本运行实际交付的原文回执。引用计算结果只需写 fact_id，record_refs 由宿主绑定。'
        '宿主补齐字面原文、页码、unit、质量、扫描/手写标记及原页链接。不得引用分类、搜索候选或导航ID。'
        'raw_fields/assertion 可省略；若提供仍按原文字面检查，不匹配会标未核实。'
        'notes 写说明，不计问题：因缺材料或依据导致某项无法检查、对检查范围的解释。'
        '每项为 {text, fact_ids?}，text 非空纯文本，不用引用占位符；无说明用 notes:[]。'
        '已查未见（not_found）且无原文时，说明写 notes，fact_ids:[]，不自建 fact 或编造 source_ref；缺病历材料可写 gaps:{code:record_evidence_missing,fact_ids:[],detail:缺少的具体记载}。'
        'issues 写技能要求检查出的真实问题；应有却缺失、应做却未做、超出时限等遗漏也是问题，必须写 issues，不得藏入 notes。'
        'issues 正文仅写结论性描述，禁止粘贴原文片段、表格或内部引用标记；原文出处只通过 fact_ids/basis_refs 列出。'
        'issues 四个正文允许自由分析，也可使用 {fact:ID}/{basis:source_ref} 占位符。'
        '分析提及的病历事实必须来自 fact_ids 引用的已核实 facts，不得补造日期、时间或内容。'
        '判定标准引用 basis_refs：可用本运行实际返回的资料原文，或 read_skill_rules 返回的技能规则原文；规则只说明标准，不证明病历事实。'
        '标准中的数字、时限须来自所引原文；天数/周数可由本问题fact_ids所引已核实原文中的完整日期核对（日期差或首尾都计的天数，7天为1周）。'
        '其余时间差只能引用平台计算结果及其fact_id，禁止自行算术；缺计算结果保留人工缺口。'
        '正文引用平台计算时逐字使用display，不自行四舍五入、换单位或增加另一种数字写法。'
        'fact_ids 必须列出全部病历事实引用。无依据用空 basis_refs。问题按数组顺序编号 I1、I2…（可选 issue_id 必须等于该编号）。'
        'raw_fields 字段名仅为英文标识符；dimension 可选：' + ','.join(DIMENSIONS) + '。'
        '补充资料与病历中心的事实冲突时并列列出，不覆盖、不自行裁决；参考附件只能进 basis_refs。'
        + gap_prompt()
    )


def gap_prompt():
    return ('gaps 只允许 code/fact_ids/可选detail，code 可选：' + ','.join(GAP_CODES)
        + '。detail用1–60字纯文本说明具体缺少什么，不用{fact:}/{basis:}等占位符；仅为模型说明，不可引用，不进入事实或依据。')


def _model_gap_detail(value):
    if not isinstance(value, str):
        return ''
    # Strip placeholders, including malformed/unknown kinds, rather than
    # resolving them into evidence. Keep only a bounded plain-text explanation.
    value = re.sub(r'\{[^{}]*\}', '', value)
    value = re.sub(r'\{[^}]*$', '', value).replace('{', '').replace('}', '')
    return ' '.join(value.split())[:60].strip()


def classification_prompt():
    from app.services.material_blocks.scope import classification_vocabulary
    return ('系统词典未确定类别关系的药行须写drug_classification:{"status":"known","classes":["明确类别名称"],"in_requirement":"yes或no"}；'
        '不认识或无法判断时写{"status":"unknown","classes":[]}；词典缺项/KB缺条款不等于不认识药物。'
        '按药行scope_screen.requirement的人话需求回答“本药是否属于该需求？”：属于填yes，不属于填no；unknown时不填或填unknown。'
        'classes写本药所有明确类别，可自由填写利尿剂、镇痛药、生物制剂等名称，不限于词表。现有名称或ID仅作交叉校验参考：'
        + json.dumps(classification_vocabulary(), ensure_ascii=False, separators=(',', ':')) + '。'
        '宿主决定不适用/人工确认，不要自行选class_confirmation_required。'
        '明确不属于需求只填类别、in_requirement=no和reason，无需临床依据/dimensions；'
        '属于需求须正常检查，缺事实/依据仍not_checked；任何类别与需求相符时宿主忽略no，保持正常检查。'
        '不认识的药单列人工确认，不计未检查。')


def _keys(value, required):
    return isinstance(value, dict) and set(value) == set(required)


def _strings(values):
    return isinstance(values, list) and all(isinstance(v, str) and v for v in values) and len(set(values)) == len(values)


def _literal_field(value, excerpt):
    # Do not accept 10 within 100, 3 within 3.7, or mg within mcg.
    left = r'(?<![a-zA-Z0-9.])' if value[0].isascii() and value[0].isalnum() else ''
    right = r'(?![a-zA-Z0-9.])' if value[-1].isascii() and value[-1].isalnum() else ''
    return re.search(left + re.escape(value) + right, excerpt) is not None


def _record_ref(conn, run_id, claim, *, model_delivery=None):
    if not isinstance(claim, dict) or not isinstance(claim.get('source_ref'), str):
        return None, 'invalid_record_ref'
    claim = dict(claim)
    if 'subrange' in claim:
        subrange = claim.pop('subrange')
        if not _keys(subrange, ('start', 'end')) or 'start' in claim or 'end' in claim:
            return None, 'invalid_subrange'
        claim.update(subrange)
    if ('start' in claim or 'end' in claim) and not all(type(claim.get(k)) is int for k in ('start', 'end')):
        return None, 'invalid_subrange'
    try:
        context, _, _ = contexts.receipt_context(conn, run_id, claim['source_ref'])
        record = evidence.lookup(conn, context, claim['source_ref'])
        if record is None:
            return None, 'ref_not_delivered'
        snapshot = context.get('source_kind') == 'mda_medcase'
        if not record.get('quality') or (not snapshot and (type(record.get('page_no')) is not int or record['page_no'] < 1
                or not record.get('original_page_url'))):
            return None, 'locator_or_quality_missing'
        if not record.get('citation_eligible'):
            return None, 'candidate_not_citable'
        if any(record.get(k) != context.get(k) for k in ('encounter_id', 'version_id', 'parse_run_id')):
            return None, 'frozen_identity_mismatch'
        if record.get('upload_document_id') != context['document_id']:
            return None, 'frozen_document_mismatch'
        resolved, reason = evidence.resolve_excerpt(record, claim, qa_run_id=context['qa_run_id'],
            user_id=context['user_id'], general_run_id=run_id)
        if resolved is None:
            return None, reason
        start, end = resolved['start'], resolved['end']
        from app.services.patient_record_runtime_source import receipt_provenance, resolved_locations
        if snapshot:
            current=receipt_provenance(conn,context,record['unit_id'],record['start'],record['end'],record['excerpt'],
                record['representation'],record,citable=True)
            if any(record.get(k)!=v for k,v in current.items()): return None,'snapshot_locator_changed'
        return {**record, **resolved_locations(record,start,end), 'start': start, 'end': end,
                'excerpt': record['excerpt'][start-record['start']:end-record['start']],
                'receipt_content_hash': record['content_hash']}, None
    except HTTPException as exc:
        if (exc.detail == 'PATIENT_RECORD_SOURCE_INVALID' and conn is not None
                and getattr(model_delivery, 'skill_defined_scope', False)):
            from app.core.database import fetch_one
            # A real foreign receipt is an identity failure, unlike a made-up ID.
            if fetch_one(conn, 'SELECT source_ref FROM patient_record_returned_sources WHERE source_ref=%s',
                         (claim['source_ref'],)):
                return None, 'frozen_identity_mismatch'
        return None, str(exc.detail)
    except (KeyError, TypeError, ValueError):
        return None, 'receipt_shape_invalid'


_UUID_CANDIDATE = re.compile(r'(?<![0-9A-Fa-f-])[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-'
                             r'[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}(?![0-9A-Fa-f-])')


def _unwrapped_record_claim(conn, run_id, claim):
    """Return the claim with its receipt ID when a wrapper holds exactly one.

    Receipts are lower-case uuid4 strings. Candidates are counted without
    regard to case, and the single one must already be canonical: nothing is
    repaired, and wrapper numbers (pages, lines) are never used. The ID must be
    a receipt of this run; otherwise the original string stays and is rejected
    locally as before. The returned claim still passes every receipt and
    delivery check.
    """
    ref = claim.get('source_ref') if isinstance(claim, dict) else None
    if not isinstance(ref, str) or ref.startswith('sup_') or _UUID_CANDIDATE.fullmatch(ref):
        return None
    found = _UUID_CANDIDATE.findall(ref)
    if len(found) != 1 or found[0] != found[0].lower():
        return None
    try:
        contexts.receipt_context(conn, run_id, found[0])
    except HTTPException:
        return None
    return {**claim, 'source_ref': found[0]}


def _visible_record_claims(conn, run_id, claim, delivery):
    """An omitted range means the delivered windows, never the wider receipt.

    Explicit coordinates are never repaired. Resolve the authoritative receipt
    first so an identity/permission rejection cannot be hidden by navigation.
    """
    if (not getattr(delivery, 'skill_defined_scope', False) or
            not isinstance(claim, dict) or set(claim) != {'source_ref'} or
            str(claim['source_ref']).startswith('sup_')):
        return [claim]
    ref, reason = _record_ref(conn, run_id, claim, model_delivery=delivery)
    if reason or not ref:
        return [claim]
    windows = []
    for a, b in sorted(set(delivery.ranges.get(ref['source_ref'], []))):
        if not ref['start'] <= a < b <= ref['end']:
            continue
        if windows and a <= windows[-1][1]:
            windows[-1] = (windows[-1][0], max(b, windows[-1][1]))
        else:
            windows.append((a, b))
    return [dict(source_ref=ref['source_ref'], subrange=dict(start=a, end=b))
            for a, b in windows if ref['start'] <= a < b <= ref['end']] or [claim]


# Host channels whose served text is a citable reference: KB search and section
# reads, confirmed hospital label cards and the generic drug reference tools.
_REFERENCE_CHANNELS = frozenset({'search_skill_kb', 'read_skill_kb_section', 'confirmed_label',
    'read_skill_rules'}) | REFERENCE_DATA_TOOLS


def _basis_ref(registry, run_id, claim):
    if not _keys(claim, ('source_ref',)) or not isinstance(claim['source_ref'], str):
        return None, 'invalid_basis_ref'
    if registry is None or registry.scope != SCOPE_SKILL_KB or registry.run_id != run_id:
        return None, 'skill_kb_not_bound'
    if registry.windowed_delivery:
        window = registry.delivery_windows.get(claim['source_ref'])
        if (not window or window['source'].get('source_role') != 'reference'
                or window['source'].get('origin_run_id') != run_id
                or window['source'].get('runtime_owner') != 'tool_runtime'
                or window['source'].get('channel') not in _REFERENCE_CHANNELS):
            return None, 'basis_not_returned_this_run'
        if not window['sent_ranges']:
            return None, 'basis_not_delivered_to_model'
        pieces = [registry.resolve_window(claim['source_ref'],start=a,end=b,role='reference')[0]
                  for a,b in window['sent_ranges']]
        return {**window['source'],'source_kind':'kb',
                'excerpt':'\n'.join(p['excerpt'] for p in pieces),
                'sent_ranges':deepcopy(window['sent_ranges'])}, None
    receipt = registry.get(claim['source_ref'])
    if (receipt is None or receipt.registry_id != registry.registry_id or receipt.origin_run_id != run_id
            or receipt.runtime_owner != 'tool_runtime' or receipt.channel not in _REFERENCE_CHANNELS):
        return None, 'basis_not_returned_this_run'
    return receipt.to_public(), None


def _compact(text, *, keep_space=False):
    """Normalised characters and their offsets in the original Python string."""
    chars, positions = [], []
    for index, char in enumerate(text):
        for normal in unicodedata.normalize('NFKC', char).casefold():
            if keep_space or not normal.isspace():
                chars.append(normal); positions.append(index)
    return ''.join(chars), positions


_UNIT_MAP = {_compact(alias)[0]: canonical for canonical, aliases in UNIT_SYNONYMS.items() for alias in aliases}
_UNIT_PATTERN = '|'.join(re.escape(u) for u in sorted(_UNIT_MAP, key=len, reverse=True))
_UNIT_RE = re.compile(_UNIT_PATTERN)
_NUMBER = r'[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+|[×x*]10\^[+-]?[0-9]+)?'
_QUANTITY = re.compile(r'(?<![0-9.])' + _NUMBER + r'/?(?:' + _UNIT_PATTERN + r')'
    + r'(?:/(?:' + _UNIT_PATTERN + r'))*')
_RUN_ON = re.compile(r'[a-z0-9/]')


def _runs_on(normal, positions, end):
    """A Latin unit must not run on into a longer word or number ('2hours' is not 2h).

    Quantities are read with spaces removed ('8 mg' is 8mg), so the run-on is judged
    on the original text: a space there ('8mg iv', '20mg bid') still ends the unit,
    and a Chinese unit ('1片qd') never runs on.
    """
    return (end < len(normal) and _RUN_ON.match(normal, end) is not None
            and normal[end-1].isascii() and normal[end-1].isalnum()
            and positions[end] - positions[end-1] <= 1)
_DATE = re.compile(r'(?<![0-9])(?:[0-9]{4}\s*年\s*[0-9]{1,2}\s*月\s*[0-9]{1,2}\s*日'
    r'|[0-9]{4}\s*[-/.]\s*[0-9]{1,2}\s*[-/.]\s*[0-9]{1,2}(?![0-9])'
    r'|[0-9]{8}(?![0-9])'
    r'|[0-9]{1,2}\s*月\s*[0-9]{1,2}\s*日)')
_TIME = re.compile(r'(?<![0-9:])(?:[0-9]{1,2}\s*:\s*[0-9]{2}(?:\s*:\s*[0-9]{2})?'
    r'|[0-9]{1,2}(?:时|点)[0-9]{1,2}分(?:[0-9]{1,2}秒)?)(?![0-9:])')
_WRITING_TIME = re.compile(r'(?<![0-9:])(?:[0-9]{1,2}\s*:\s*[0-9]{2}(?:\s*:\s*[0-9]{2})?'
    r'|[0-9]{1,2}\s*(?:时|点)\s*[0-9]{1,2}\s*分(?:\s*[0-9]{1,2}\s*秒)?)(?![0-9:])')
_DRUG_NAME_FIELDS = {'name', 'drug', 'drug_name', 'medication', 'medication_name'}
# Grades such as 'Ⅰ类切口' or 'II级' in prose; facts are matched on the numeral alone
# because records write them in tables (e.g. 'Ⅱ / 甲').
# _compact() folds 'Ⅱ' to 'ii', so prose is matched in lower case.
_ROMAN = {'i': 'Ⅰ', 'ii': 'Ⅱ', 'iii': 'Ⅲ', 'iv': 'Ⅳ', 'v': 'Ⅴ'}
_GRADE = re.compile(r'([ⅰⅱⅲⅳⅴⅠⅡⅢⅣⅤ]|(?<![a-z])(?:iii|ii|iv|i|v))\s*(?:类|级|度|期)')
_NUMERAL = re.compile(r'[ⅠⅡⅢⅣⅤ]|(?<![A-Za-z])(?:III|II|IV|I|V)(?![A-Za-z])')
_CJK = re.compile(r'[\u3400-\u9fff]+')
_MASS_DOSE = re.compile(r'(' + _NUMBER + r')(mg|g|kg|ug|ng)(?:/(?:d|次))?')


def _normalise_date(value):
    parts = re.findall(r'[0-9]+', value)
    if len(parts) == 1 and len(parts[0]) == 8:
        parts = [value[:4], value[4:6], value[6:]]
    try:
        if len(parts) == 3:
            return date(*map(int, parts)).isoformat()
        if len(parts) == 2:
            return '--' + date(2000, *map(int, parts)).isoformat()[5:]
    except ValueError:
        pass
    return value  # Invalid dates never become calculation inputs.


def _mass_dose(value):
    # Frequency notation may vary; concentrations and per-kg scales may not.
    match = _MASS_DOSE.fullmatch(value)
    return match[1] + match[2] if match else None


def _date_duration(value, dates):
    match = re.fullmatch(r'([0-9]+(?:\.[0-9]+)?)(d|week)', value)
    if not match:
        return None
    days = Decimal(match[1]) * (7 if match[2] == 'week' else 1)
    if days != days.to_integral_value() or days > date.max.toordinal():
        return None
    # Both clinical counts are derivable from the same two cited dates: the
    # plain difference, and a course that counts its first and last day.
    for span, convention in ((int(days), '不含首日'), (int(days) - 1, '含首尾日')):
        if span < 0:
            continue
        for first, inputs in dates.items():
            try:
                last = first + timedelta(days=span)
            except OverflowError:
                continue
            if last in dates and (span or len(inputs) > 1):
                return dict(operation='days_between', days=int(days), convention=convention,
                    inputs=[inputs[0], dates[last][-1]])
    return None


def _roman(numeral):
    import unicodedata
    folded = unicodedata.normalize('NFKC', numeral).lower()
    return _ROMAN.get(folded, numeral)


@lru_cache(maxsize=1)
def _drug_vocabulary():
    # Reuse packaged dictionary/alias loaders; never invoke optional model NER.
    from app.retrieval.linearrag.medical_ner import _load_dictionary
    from app.retrieval.linearrag.drug_normalizer import _ALIAS_MAP
    names = {_compact(n)[0]: _compact(n)[0] for n in _load_dictionary('drug_names.txt')}
    names.update({_compact(a)[0]: _compact(c)[0] for a, c in _ALIAS_MAP.items()})
    return names


@lru_cache(maxsize=1)
def _vocabulary_matcher():
    # The packaged vocabulary is static; build its trie once, not per report.
    from app.retrieval.linearrag.medical_ner import _DictionaryMatcher
    return _DictionaryMatcher(list(_drug_vocabulary()))


class _UnionMatcher:
    """Longest match over the union of several matchers' entries.

    A string is in the union iff some matcher holds it, so at every start the
    union's longest match is the longest of the per-matcher longest matches.
    """

    def __init__(self, *matchers):
        self._matchers = matchers

    def finditer(self, text):
        longest = {}
        for matcher in self._matchers:
            for start, end, _ in matcher.finditer(text):
                if end > longest.get(start, start):
                    longest[start] = end
        for start in sorted(longest):
            yield start, longest[start], text[start:longest[start]]


def _drug_matcher(facts):
    from app.retrieval.linearrag.medical_ner import _DictionaryMatcher
    names = dict(_drug_vocabulary())
    added = []
    for fact in facts:
        # The schema has free raw-field keys; only explicit medication name fields
        # extend the vocabulary, never a whole assertion or an arbitrary dose field.
        for key, value in fact['raw_fields'].items():
            if key in _DRUG_NAME_FIELDS and (key != 'name' or fact['dimension'] == 'medication'):
                name = _compact(value)[0]
                if name not in names:
                    names[name] = name
                    added.append(name)
    return _UnionMatcher(_vocabulary_matcher(), _DictionaryMatcher(added)), names


def _mentions(text, matcher, names, *, placeholders=False, short_drugs=(), time_pattern=_TIME):
    if placeholders:
        text = TOKEN.sub(lambda m: '#' * len(m.group()), text)
    normal, positions = _compact(text)
    spaced, spaced_positions = _compact(text, keep_space=True)
    spans = []
    for kind, pattern in (('date', _DATE), ('time', time_pattern), ('quantity', _QUANTITY), ('grade', _GRADE)):
        scanned, offsets = (normal, positions) if kind == 'quantity' else (spaced, spaced_positions)
        for match in pattern.finditer(scanned):
            if kind == 'quantity' and _runs_on(scanned, offsets, match.end()):
                continue
            start, end = offsets[match.start()], offsets[match.end()-1]+1
            if any(start < b and end > a for a, b, _, _ in spans):
                continue
            value = _compact(match.group())[0]
            if kind == 'quantity':
                value = _UNIT_RE.sub(lambda m: _UNIT_MAP[m.group()], value)
            if kind == 'grade':
                value = _roman(match.group(1))
            if kind == 'date':
                value = _normalise_date(value)
                if re.fullmatch(r'[0-9]{8}', value):
                    continue  # An invalid compact date is just an eight-digit number.
            spans.append((start, end, kind, value))
    consumed = 0
    for start, end, value in matcher.finditer(normal):
        if start < consumed:
            continue
        raw_start, raw_end = positions[start], positions[end-1]+1
        # Check original word boundaries: removing spaces must not join English words.
        before = _compact(text[raw_start-1:raw_start])[0] if raw_start else ''
        after = _compact(text[raw_end:raw_end+1])[0]
        if ((value[0].isascii() and value[0].isalpha() and before.isascii() and before.isalpha())
                or (value[-1].isascii() and value[-1].isalpha() and after.isascii() and after.isalpha())):
            continue
        # Tiny dictionary aliases embedded in a longer Chinese word are not
        # drug mentions. A cited, literally verified medication-name field can
        # establish the short name's identity even without a right boundary.
        if len(value) <= 2 and _CJK.fullmatch(value) and _CJK.fullmatch(after) and value not in short_drugs:
            continue
        consumed = end
        spans.append((raw_start, raw_end, 'drug', names[value]))
    return [{'type': kind, 'normalised': value, 'start': start, 'end': end}
            for start, end, kind, value in sorted(spans)]


LITERAL_EQUIVALENCE_VERSION = 'literal-spelling/v1'
WRITING_LITERAL_V2 = 'literal-spelling/v2'
WRITING_LITERAL_V3 = 'literal-spelling/v3'
# v4 = v3 plus one source-side rule: a lone Chinese numeral directly before a
# unit spells the same quantity as its Arabic digit (原文“两粒”＝成文“2粒”).
WRITING_LITERAL_VERSION = 'literal-spelling/v4'
_CHINESE_DIGITS = dict(zip('一二两三四五六七八九十', ('1', '2', '2', '3', '4', '5', '6', '7', '8', '9', '10')))
# Only a numeral whose left boundary proves it is not the tail of a compound,
# decimal, fraction, signed, ordinal or approximate number: 十二粒, 十 二粒, 二十支,
# 一百零二片, 一点二毫升, 二分之一片, 负二毫升, 第二片 and 数十支 never yield a quantity.
# Whitespace and line breaks do not end a number, so the boundary skips them.
_CHINESE_QUANTITY = re.compile(r'([一二两三四五六七八九十])(?=\s*(?:' + _UNIT_PATTERN + r'))', re.IGNORECASE)
_CHINESE_QUANTITY_BLOCKED = frozenset('0123456789０１２３４５６７８９.．,+-－−﹣＋'
    '〇零一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟廿卅点第数几多余半初之负正')
_LITERAL_NUMBER = r'[+-]?(?:[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?|[0-9]+(?:\.[0-9]+)?|\.[0-9]+)'
_LITERAL_QUANTITY = re.compile(r'(?<![a-z0-9.,^×*])(?P<number>' + _LITERAL_NUMBER + r')'
    r'(?:(?:\s*[×x*]\s*|\s+)10\s*\^\s*(?P<power>[+-]?[0-9]+)|[eE](?P<exponent>[+-]?[0-9]+))?'
    r'\s*(?P<units>/?\s*(?:' + _UNIT_PATTERN + r')(?:\s*/\s*(?:' + _UNIT_PATTERN + r'))*)'
    r'(?![a-z0-9/])')
_LITERAL_FREQUENCY = re.compile(r'(?<![a-z0-9])(?:q\s*|每\s*)(?P<number>[0-9]+(?:\.[0-9]+)?)'
    r'\s*(?P<unit>hrs|hr|h|小时)(?![a-z0-9])')
_DAILY_COUNT = re.compile(r'(?<![0-9.×^+\-〇零一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟])'
    r'(?P<number>[0-9]+|一)\s*次\s*/\s*(?:天|日)(?!期|历|\s*/)')
_RELATIVE_MONTHS = re.compile(r'(?<![0-9./+\-])(?P<number>[0-9]+)\s*个?月(?=之后|后)')
_CALENDAR_MONTH_PREFIX = re.compile(r'(?:[0-9]{4}\s*年|第)\s*$')
_ATTACHED_TIMESTAMP = re.compile(
    r'(?<![0-9])([0-9]{4}-[0-9]{2}-[0-9]{2})((?:[01]?[0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?)(?![0-9:])')
_QUANTITY_RANGE = re.compile(r'(?<![a-z0-9.])' + _LITERAL_NUMBER
    + r'\s*(?P<unit>' + _UNIT_PATTERN + r')\s*(?P<separator>[-–—])(?=\s*'
    + _LITERAL_NUMBER + r'\s*(?P=unit)(?![a-z0-9/]))')
_SUPERSCRIPTS = frozenset('⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻')
# Here 分 is a score followed by the verb 升, not the volume unit 分升.
_SCORE_INCREASE = re.compile(_LITERAL_NUMBER + r'\s*分升(?:至|到)\s*' + _LITERAL_NUMBER + r'\s*分(?!升)')


def _literal_scan(text):
    """NFKC with source offsets; preserve the exponent before folding superscripts."""
    chars, positions = [], []
    for index, char in enumerate(text):
        if char in _SUPERSCRIPTS and unicodedata.normalize('NFKC', text[max(0, index-2):index]) == '10':
            chars.append('^'); positions.append(index)
        for normal in ('-' if char == '⁻' else unicodedata.normalize('NFKC', char).casefold()):
            chars.append(normal); positions.append(index)
    return ''.join(chars), positions


def _literal_number(value):
    # Decimal construction/formatting is exact; no arithmetic, rounding or scale conversion.
    number = format(Decimal(value.replace(',', '')), 'f')
    if '.' in number:
        number = number.rstrip('0').rstrip('.')
    return '0' if Decimal(number) == 0 else number.lstrip('+')


def _literal_spelling(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text))


def _chinese_quantity_digits(text):
    def digit(match):
        index = match.start() - 1
        while index >= 0 and text[index].isspace():
            index -= 1
        if index >= 0 and text[index] in _CHINESE_QUANTITY_BLOCKED:
            return match.group()
        # The leading space keeps the old token boundary: 'q12小时一次' must not become
        # 'q12小时1次', which would stop the frequency q12h from being recognised.
        return ' ' + _CHINESE_DIGITS[match.group(1)]
    return _CHINESE_QUANTITY.sub(digit, text)


def _writing_spelling_scan(text):
    scanned, offsets = _literal_scan(text)
    separators = {offsets[m.start('separator')] for m in _QUANTITY_RANGE.finditer(scanned)}
    separators.update(m.start('separator') for m in re.finditer(r'(?m)^[ \t]*(?P<separator>-)[ \t]+', text))
    return ''.join(' ' if i in separators else c for i, c in enumerate(text)) if separators else text


def _literal_mentions(text, matcher, names, *, writing_spelling=False, clock_spelling=False):
    original = _mentions(text, matcher, names, time_pattern=_WRITING_TIME if clock_spelling else _TIME)
    scanned, offsets = _literal_scan(text)
    if writing_spelling:
        for stamp in _ATTACHED_TIMESTAMP.finditer(scanned):
            try:
                stamp_date = date.fromisoformat(stamp[1]).isoformat()
            except ValueError:
                continue
            start, end = offsets[stamp.start()], offsets[stamp.end()-1]+1
            original = [m for m in original if not (m['start'] < end and m['end'] > start)]
            original.extend(dict(type=kind, normalised=value, start=offsets[stamp.start(group)],
                end=offsets[stamp.end(group)-1]+1) for group, kind, value in ((1, 'date', stamp_date), (2, 'time', stamp[2])))
    mentions = [m for m in original if m['type'] != 'quantity']
    for mention in mentions:
        raw = text[mention['start']:mention['end']]
        # Drug aliases and isolated grade numerals are not spelling equivalences.
        value = mention['normalised'] if mention['type'] == 'date' else _compact(raw)[0]
        if clock_spelling and mention['type'] == 'time':
            fields = tuple(map(int, re.findall(r'[0-9]+', value)))
            if len(fields) in (2, 3) and fields[0] < 24 and all(part < 60 for part in fields[1:]):
                value = fields  # A minute-only observation does not attest to any particular second.
        mention['_key'] = (mention['type'], value)
    scores = [(m.start(), m.end()) for m in _SCORE_INCREASE.finditer(scanned)]
    patterns = [('frequency', _LITERAL_FREQUENCY), ('quantity', _LITERAL_QUANTITY)]
    if writing_spelling:
        patterns = [('daily', _DAILY_COUNT), ('relative_months', _RELATIVE_MONTHS), *patterns]
    for kind, pattern in patterns:
        for match in pattern.finditer(scanned):
            kind_out = kind
            start, end = offsets[match.start()], offsets[match.end()-1]+1
            if kind == 'relative_months' and _CALENDAR_MONTH_PREFIX.search(scanned[:match.start()]):
                continue
            if any(start < m['end'] and end > m['start'] for m in mentions):
                continue
            if any(m['type'] == 'quantity' and start < m['end'] and end > m['start']
                    and not (start <= m['start'] and end >= m['end']) for m in original):
                continue  # A shorter parse must not discard the old unit's tail.
            if kind == 'quantity' and any(a <= match.start() < b for a, b in scores):
                continue
            number = _literal_number('1' if match['number'] == '一' else match['number'])
            if kind == 'frequency':
                value, key = 'q'+number+'h', ('frequency', number, 'h')
            elif kind == 'daily':
                kind_out, value, key = 'frequency', number+'次/天', ('frequency', number, 'per_day')
            elif kind == 'relative_months':
                kind_out, value = 'quantity', number+'month'
                key = ('quantity', value)
            else:
                exponent = match['power'] or match['exponent']
                units = _compact(match['units'])[0]
                value = number + ('×10^'+str(int(exponent)) if exponent is not None else '')
                value += _UNIT_RE.sub(lambda m: _UNIT_MAP[m.group()], units)
                # SI case can change the dimension: mM is not mm and M is not m.
                a, b = match.span('units')
                raw_units = unicodedata.normalize('NFKC', text[offsets[a]:offsets[b-1]+1])
                safe_case = all(u in LITERAL_UNIT_SPELLINGS
                    for u in re.split(r'\s*/\s*', raw_units.strip().lstrip('/').strip()))
                key = ('quantity', value) if safe_case else ('quantity_raw', re.sub(r'\s+', '',
                    unicodedata.normalize('NFKC', text[start:end])))
            mentions.append(dict(type=kind_out, normalised=value, start=start, end=end, _key=key))
    # Unrecognised syntax must retain the old literal backstop, not disappear
    # merely because the equivalence grammar is deliberately narrower.
    for mention in original:
        if mention['type'] != 'quantity' or any(mention['start'] < m['end'] and mention['end'] > m['start']
                for m in mentions):
            continue
        if any(offsets[a] <= mention['start'] < offsets[b-1]+1 for a, b in scores):
            continue
        mentions.append({**mention, '_key': None, '_legacy': True})
    return sorted(mentions, key=lambda m: (m['start'], m['end']))


def literal_prose_audit(text, units, *, equivalences=True, spelling_version=LITERAL_EQUIVALENCE_VERSION):
    """Check detected original spellings against each supplied unit separately.

    This is a literal backstop, not a semantic support verdict. Existing mention
    detection deliberately leaves bare numbers and MM-DD dates outside its scope.
    Mask display markers in an equal-length scan copy so all offsets still refer
    to text. Only explicit spelling equivalences grant literal credit; dictionary
    aliases, calculations, unit conversions and approximate values never do.
    The legacy algorithm remains solely for validating unversioned saved receipts.
    """
    scanned = re.sub(r'\[S[1-9][0-9]*\]', lambda m: ' ' * len(m.group()), text)
    def display_mask(match):
        start = match.start()+len(match.group())-len(match.group().lstrip(' \t'))
        # A leading full date may contain spaces after a dot; it is not a list number.
        return match.group() if _DATE.match(match.string, start) else ' ' * len(match.group())
    scanned = re.sub(r'(?m)^[ \t]*(?:[0-9]+\.(?=[ \t])|[0-9]+[、)]|[（(][0-9]+[)）])[ \t]*',
        display_mask, scanned)
    writing_spelling = equivalences and spelling_version in (WRITING_LITERAL_V2, WRITING_LITERAL_V3, WRITING_LITERAL_VERSION)
    clock_spelling = equivalences and spelling_version in (WRITING_LITERAL_V3, WRITING_LITERAL_VERSION)
    chinese_quantity = equivalences and spelling_version == WRITING_LITERAL_VERSION
    matcher, names = _drug_matcher([])
    if writing_spelling:
        scanned = _writing_spelling_scan(scanned)
    parsed = []
    if equivalences:
        for unit in units:
            source = _chinese_quantity_digits(unit['text']) if chinese_quantity else unit['text']
            source = _writing_spelling_scan(source) if writing_spelling else source
            detected = _literal_mentions(source, matcher, names, writing_spelling=writing_spelling, clock_spelling=clock_spelling)
            keys = {m['_key'] for m in detected}
            if writing_spelling:
                keys.update(('quantity_spelling', _literal_spelling(source[m['start']:m['end']]))
                    for m in detected if m['type'] == 'quantity')
            parsed.append(keys)
    mentions = []
    for mention in (_literal_mentions(scanned, matcher, names, writing_spelling=writing_spelling, clock_spelling=clock_spelling)
            if equivalences else _mentions(scanned, matcher, names)):
        literal = text[mention['start']:mention['end']]
        if equivalences:
            key = mention.pop('_key')
            legacy = mention.pop('_legacy', False)
            spelling = ('quantity_spelling', _literal_spelling(literal))
            matched = [unit['citation'] for unit, keys in zip(units, parsed) if key is not None and key in keys
                or writing_spelling and mention['type'] == 'quantity' and spelling in keys
                or (legacy and not writing_spelling or mention['type'] == 'drug') and _literal_field(literal, unit['text'])]
        else:
            matched = [unit['citation'] for unit in units if _literal_field(literal, unit['text'])]
        mentions.append({**mention, 'text': literal, 'matched_refs': matched})
    unmatched = [mention for mention in mentions if not mention['matched_refs']]
    return dict(**({'equivalence_version': spelling_version} if equivalences else {}),
        scope='detected_literal_mentions_only', offset_scope='input_text',
        status='literal_missing' if unmatched else 'no_literal_miss',
        evidence_units=[dict(citation=unit['citation'], source_ref=unit.get('source_ref'),
            text_hash='sha256:'+evidence.digest(unit['text']),
            range={key:(unit.get('source') or {}).get(key) for key in ('start', 'end')}) for unit in units],
        mentions=mentions, unmatched=unmatched)


def _issue_text(text, fact_ids, basis_refs):
    """Only structure is blocking; ordinary prose has no word whitelist."""
    if not isinstance(text, str) or not text.strip():
        return False
    if any(ref not in (fact_ids if kind == 'fact' else basis_refs) for kind, ref in TOKEN.findall(text)):
        return False
    # Unclosed, stray, unknown or whitespace-bearing placeholders fail closed.
    residue = TOKEN.sub('', text)
    return '{' not in residue and '}' not in residue


def _normalize_issue_references(issue, path, audit, *, delivered_basis):
    """Normalize reference spelling/declarations through _delivered_basis.

    Limited to skill-defined record reports. Never infer refs from titles/quotes
    or repair unknown placeholders, and never mutate the model's draft.
    """
    text_by_field = {field: issue[field] for field in ISSUE_FIELDS}
    issue = deepcopy(issue)
    claims = issue['basis_refs']
    known = {c.get('source_ref') for c in claims if isinstance(c, dict) and isinstance(c.get('source_ref'), str)}
    filled_fields = set()
    for field in ISSUE_FIELDS:
        text = issue[field]
        if not isinstance(text, str):
            continue
        clean, markers = extract_source_markers(text)
        for ref in markers:
            if ref not in known:
                claims.append({'source_ref': ref})
                known.add(ref)
        issue[field] = clean
        # A literal single-source token can supply its own missing declaration,
        # but only after the same actual-delivery gate used by final validation.
        for kind, ref in TOKEN.findall(clean):
            if kind != 'basis' or ref in known or ',' in ref:
                continue
            claim = {'source_ref': ref}
            resolved, reason = delivered_basis(claim)
            if resolved and reason is None:
                claims.append(claim)
                known.add(ref)
                filled_fields.add(field)
    def split_basis(match):
        refs = [ref.strip() for ref in match[1].split(',')]
        if not all(ref in known and TOKEN.fullmatch('{basis:' + ref + '}') for ref in refs):
            return match[0]
        return ' '.join('{basis:' + ref + '}' for ref in refs)
    for field in ISSUE_FIELDS:
        if not isinstance(issue[field], str):
            continue
        issue[field] = re.sub(r'\{basis:([^{}]+,[^{}]+)\}', split_basis, issue[field])
        if issue[field] != text_by_field[field] or field in filled_fields:
            audit.setdefault('reference_normalizations', []).append({'path': path + '.' + field,
                'action': 'structured_basis_refs'})
    return issue


def _check_prose(issue, facts, refs, matcher, names, computed=(), *, searches=()):
    from app.services.exclusion_mention_evidence import search_object_evidence
    patient, record_text, dates = set(), [], {}
    short_drugs = {_compact(value)[0] for fact in facts for key, value in fact['raw_fields'].items()
        if key in _DRUG_NAME_FIELDS and (key != 'name' or fact['dimension'] == 'medication')
        and any(_literal_field(value, ref['excerpt']) for ref in fact['record_refs'])}
    for fact in facts:
        for ref in fact['record_refs']:
            text = ref['excerpt']
            for mention in _mentions(text, matcher, names, short_drugs=short_drugs):
                patient.add((mention['type'], mention['normalised']))
                if mention['type'] == 'date' and ref.get('source_ref') and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', mention['normalised']):
                    try:
                        day = date.fromisoformat(mention['normalised'])
                    except ValueError:
                        continue
                    dates.setdefault(day, []).append(dict(fact_id=fact['fact_id'],
                        source_ref=ref['source_ref'], date=day.isoformat()))
            patient.update(('grade', _roman(n)) for n in _NUMERAL.findall(text))
            record_text.append(_compact(text)[0])
    # Durations and per-kg doses the host computed from delivered values.
    host_texts, legacy_texts = [], []
    for result in computed:
        if isinstance(result, dict):
            host_texts.append(result['display'])
            value = result.get('value', result.get('result'))
            host_texts.append(f'{value} {result["unit"]}')
        else:
            host_texts.append(result)
            legacy_texts.append(result)
    host = {(m['type'], m['normalised']) for text in host_texts
            for m in _mentions(text, matcher, names) if m['type'] != 'drug'}
    legacy_host = {(m['type'], m['normalised']) for text in legacy_texts
                   for m in _mentions(text, matcher, names) if m['type'] != 'drug'}
    basis = {(m['type'], m['normalised']) for ref in refs
             for m in _mentions(ref['excerpt'], matcher, names) if m['type'] != 'drug'}
    basis_mass = {_mass_dose(value) for kind, value in basis if kind == 'quantity'} - {None}
    patient_mass = {_mass_dose(value) for kind, value in patient if kind == 'quantity'} - {None}
    mentions = []
    for field in ISSUE_FIELDS:
        for mention in _mentions(issue[field], matcher, names, placeholders=True, short_drugs=short_drugs):
            key = (mention['type'], mention['normalised'])
            calculation = None
            search_evidence = None
            # Prefer explicit basis provenance for guideline numbers shared with facts.
            if mention['type'] == 'drug':
                # Keep patient medication on the existing fact path. Guideline
                # drugs require this issue's accepted delivered literal spelling;
                # normalised aliases and same-class names grant no authority.
                # A name spelled out in the delivered record itself (地塞米松 in
                # 地塞米松磷酸钠注射液) is the patient's, whatever the dictionary
                # takes as the longest name there.
                literal = issue[field][mention['start']:mention['end']]
                spelled = _compact(literal)[0]
                source = 'fact' if key in patient or any(spelled in text for text in record_text) else 'basis' if any(
                    literal in ref['excerpt'] for ref in refs) else None
                if source is None:
                    search_evidence = search_object_evidence(issue[field], mention, searches)
                    if search_evidence:
                        source = 'search'
            else:
                literal = issue[field][mention['start']:mention['end']]
                # Unit/spacing handling stays on the existing mention path;
                # the numeric spelling itself must be literal, not rounded.
                numeric = re.match(r'[+-]?[0-9]+(?:\.[0-9]+)?', literal)
                source = 'basis' if key in basis else 'fact' if key in patient else 'computed' if (
                    key in legacy_host or (key in host and any(
                        _literal_field(numeric[0] if numeric else literal, text)
                        for text in host_texts))) else None
                if source is None and mention['type'] == 'quantity':
                    mass = _mass_dose(mention['normalised'])
                    source = 'basis' if mass in basis_mass else 'fact' if mass in patient_mass else None
                    if source is None:
                        calculation = _date_duration(mention['normalised'], dates)
                        if calculation:
                            source = 'computed'
            mentions.append({**mention, 'field': field,
                'text': issue[field][mention['start']:mention['end']], 'matched_against': source,
                **({'search_evidence': search_evidence} if search_evidence else {}),
                **({'calculation': calculation} if calculation else {})})
    return mentions, [m for m in mentions if m['matched_against'] is None]


# What the consistency review may say a listed issue should have been.
REVIEW_CONCLUSIONS = ('列为问题', '不列为问题', '需人工')


def review_conclusions(result):
    """Listed issues as consistency-review entries: the claim, its reasoning and the originals it cites."""
    report = result.get('output_object') or {}
    facts = {f['fact_id']: f for f in report.get('facts', [])}
    entries = []
    from app.services.runtime_limit_visibility import safe_review_quote_window as review_quote_window
    for issue in report.get('issues', []):
        if issue.get('record_evidence_status') == 'blocked':
            continue
        quotes = [r.get('excerpt') for r in issue.get('basis_refs', [])] + [
            r.get('excerpt') for fid in issue.get('fact_ids', []) for r in facts.get(fid, {}).get('record_refs', [])]
        entries.append(dict(key=issue['issue_id'], label=issue.get('problem'), conclusion=REVIEW_CONCLUSIONS[0],
            reason='\n'.join(str(issue.get(k) or '') for k in ('trigger', 'reasoning')),
            **review_quote_window(quotes, scope=dict(issue_id=issue['issue_id']), max_chars=1200)))
    return entries


def flag_inconsistent(result, findings):
    """Issues the review still finds contradicting the rules stay listed, as needs-manual."""
    from app.services.consistency_review_service import reason
    report = result['output_object']
    for issue in report.get('issues', []):
        finding = findings.get(issue.get('issue_id'))
        if finding:
            issue['consistency_review'] = finding
            issue['evidence_floor_verdict'] = '需人工'
            issue['evidence_floor_reasons'] = [*issue.get('evidence_floor_reasons', []), reason(finding)]
    result['output'] = render_report(report)


def render_report(report):
    from app.services.patient_record_report_presentation import report_status_label, gap_detail
    lines = ['病历分析报告', '临床状态：待药师审核',
             '病历引用状态：' + report_status_label(report['record_evidence_status'])]
    if report.get('report_degradation'):
        lines.append('【需人工】' + report['report_degradation']['detail'])
    if report.get('scope_summary'):
        lines.append('需求范围结论：' + report['scope_summary']['text'])
    from app.services.patient_record_report_presentation import summary_note_text, visible_facts, reading_notice, recognition_notice
    for note in report.get('summary_notes', []):
        lines.append('摘要说明（待药师审核，不计问题）：' + summary_note_text(report, note))
    if 'removed_issue_count' in report:
        lines.extend('信息缺口：' + gap['detail'] for gap in report['gaps']
                     if gap.get('code') == 'coverage_incomplete'
                     and gap.get('detail', '').startswith('已删除 '))
    if report.get('record_identity'): lines.append(report['record_identity']['label'])
    lines.append('已核实原文事实（仅字面来源校验）')
    for fact in visible_facts(report):
        if fact['record_evidence_status'] != 'verified':
            continue
        if fact.get('review_status') == 'needs_manual':
            lines.append('【需人工】已保存原文线索（模型记录标签：' + fact['finding_label']
                + '；仅核验原文，不形成临床结论）：' + fact['assertion'])
        else:
            lines.append(fact['assertion'])
        for ref in fact['record_refs']:
            locator = ref.get('location')
            label = ('补充病人资料 ' + ref['document_name'] + ' ' + json.dumps(locator,ensure_ascii=False)) if locator else location_text(ref)
            lines.append(f"原文：{label} {ref.get('original_source_url') or ref['original_page_url']}\n引文：{ref['excerpt']}")
            if notice := recognition_notice(ref):
                lines.append(notice)
    for conflict in report.get('supplement_conflicts', []):
        lines.append(f"冲突待人工核对：{conflict['field']}；病历中心 [{conflict['record_fact_id']}] {conflict['record_value']}；补充资料 [{conflict['supplement_fact_id']}] {conflict['supplement_value']}")
    lines.append('模型分析（待药师审核）')
    lines.append(f"含未核实提及的问题：{report['unreferenced_issue_count']} 项")
    facts = {f['fact_id']: f for f in report['facts']}
    for issue in report['issues']:
        if issue['record_evidence_status'] == 'blocked':
            continue
        basis = {r['source_ref']: r for r in issue['basis_refs']}
        if issue.get('evidence_floor_verdict') == '需人工':
            lines.append('【需人工】' + ' '.join(issue.get('evidence_floor_reasons', [])))
        lines.append('问题提示；病历引用状态：' + report_status_label(issue['record_evidence_status'])
                     + '；依据状态：' + report_status_label(issue['basis_status']))
        if issue['basis_status'] in ('not_found', 'unverified'):
            lines.append('依据未核实，需药师确认')
        from app.services.patient_record_report_presentation import issue_fields
        presentation = issue_fields(report, issue)
        for key in ISSUE_FIELDS:
            lines.append(dict(zip(ISSUE_FIELDS, ('问题点', '触发条件', '推理链路', '建议动作')))[key] + '：' + presentation[key])
        for ref in presentation['original_sources']:
            lines.append(f"原文出处：{location_text(ref)} {ref.get('original_source_url') or ref.get('original_page_url', '')}\n摘录：{ref.get('excerpt', '')}")
    blocked = sum(f['record_evidence_status'] == 'blocked' for f in report['facts'])
    blocked += sum(i['record_evidence_status'] == 'blocked' for i in report['issues'])
    if blocked:
        lines.append(f'已阻断 {blocked} 项；原因见引用校验审计。')
    lines.append('逐药检查台账')
    if report.get('ledger_status') == 'not_applicable':
        lines.append('台账不适用（N/A）')
    for entry in report.get('ledger_missing_entries', []):
        lines.append(f"【缺失台账】{entry['name']}（{entry['entry_id']}）")
    from app.services.result_display import LEGACY_REPORT_WORDS, partition_items
    shown, counts = partition_items(report.get('ledger', []), report.get('display'))
    lines.append(' · '.join(f'{LEGACY_REPORT_WORDS.get(k, k)} {v} 项' for k,v in counts.items()))
    if report.get('ledger') and counts.get('no_concern') == len(report['ledger']) and not report.get('ledger_missing_entries'):
        lines.append(f'未发现问题（共 {len(report["ledger"])} 项）')
    for row in shown:
        verdict = {'no_concern': '未见可疑', 'not_checked': '没查成', 'partial_checked': '部分检查，需人工核对',
                   'class_confirmation_required': '需人工确认药物类别', 'not_applicable': '不适用'}.get(
                       row['verdict'], '见问题 ' + row['verdict'][6:])
        lines.append(f"{row['name']}：{verdict}；{row['reason']}")
        dimensions = row.get('dimensions', {})
        for key, dimension in dimensions.items():
            if dimension['verdict'] in ('checked', 'not_applicable'):
                continue
            state = {'not_checked': '没查成'}.get(dimension['verdict'], '见问题 ' + dimension['verdict'][6:])
            lines.append(f"{MEDICATION_CHECKS[key]}：{state}；{dimension['reason']}")
        # Normal and not-applicable dimensions of a listed row are counted, not expanded.
        checked = sum(d['verdict'] == 'checked' for d in dimensions.values())
        exempt = sum(d['verdict'] == 'not_applicable' for d in dimensions.values())
        if checked or exempt:
            lines.append(f"其余检查：已检查未见可疑 {checked} 项 · 不适用 {exempt} 项")
    for gap in report['gaps']:
        lines.append('信息缺口：' + (gap_detail(gap) or MODEL_GAP_DETAILS.get(gap['code'], gap['code'])))
    if notice := reading_notice(report.get('material_coverage')):
        lines.append(notice)
    return '\n\n'.join(lines)


REPORT_FIELDS = frozenset({'encounter_ref', 'facts', 'issues', 'ledger', 'notes', 'gaps'})
_FIELD_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,63}')


def _report_shape(value):
    return (isinstance(value, dict) and {'encounter_ref', 'facts', 'issues', 'gaps'} <= set(value)
            and not set(value) - REPORT_FIELDS)


def report_like(value):
    """A report candidate: contract fields present once unknown top-level keys are ignored.

    The host knows which encounter it delivered (an omitted echo is filled, a
    different one still fails) and omitted gaps only means the model declared
    none. Unknown top-level keys are a pure format fault handled by the gate.
    """
    return isinstance(value, dict) and _report_shape(
        {'encounter_ref': None, 'gaps': [], **{k: v for k, v in value.items() if k in REPORT_FIELDS}})


def unwrap_report(value):
    """The single-wrapper interpretation shared by the gate and host salvage."""
    if isinstance(value, dict) and len(value) == 1 and report_like(next(iter(value.values()))):
        return next(iter(value.values())), True
    return value, False


def _validate_notes(draft, report, audit):
    """Keep model explanations separate; unresolved citations are visible warnings.

    Notes never establish evidence, ledger coverage or a clinical verdict. A bad
    note is rejected locally, without erasing independently validated issues.
    """
    verified = {f['fact_id'] for f in report['facts'] if f['record_evidence_status'] == 'verified'}
    for index, note in enumerate(draft.get('notes', [])):
        if (not isinstance(note, dict) or not {'text'} <= set(note)
                or set(note) - {'text', 'fact_ids'}
                or not isinstance(note['text'], str) or not note['text'].strip()
                or not _strings(note.get('fact_ids', []))):
            audit.setdefault('note_rejections', []).append(dict(path=f'notes[{index}]', reason='note_shape_invalid'))
            audit['warnings'].append('patient_record_note_omitted')
            continue
        ids = note.get('fact_ids', [])
        unresolved = sorted(set(ids) - verified)
        report['summary_notes'].append(dict(text=note['text'], fact_ids=list(ids),
            record_evidence_status='unverified' if unresolved else 'verified' if ids else 'not_found',
            unverified_fact_ids=unresolved, clinical_review_status=CLINICAL_STATUS))
        if unresolved:
            audit['warnings'].append('patient_record_note_fact_unverified')


def _dimension_verdict(dimensions):
    """Summarize model judgements without supplying a clinical judgement."""
    states = [d['verdict'] for d in dimensions.values()]
    issue = next((s for s in states if s.startswith('issue:')), None)
    if issue:
        return issue
    if 'checked' not in states:
        return 'not_checked'
    return 'partial_checked' if 'not_checked' in states else 'no_concern'


def ledger_incomplete(row):
    return row['verdict'] in ('not_checked', 'partial_checked') or any(
        d['verdict'] == 'not_checked' for d in row.get('dimensions', {}).values())


def ledger_shape_diagnostics(rows, *, allow_evidence=False):
    """Paths/rules only: unknown keys can be patient text, so use ordinals."""
    errors = []
    def check(value, path, required, allowed):
        if not isinstance(value, dict):
            errors.append(dict(path=path, rule='object_required'))
            return False
        errors.extend(dict(path=path + '.' + key, rule='required_field_missing') for key in sorted(required - set(value)))
        errors.extend(dict(path=path + f'.<extra_field[{n}]>', rule='additional_field_forbidden')
                      for n, _ in enumerate(set(value) - allowed))
        for key in sorted(set(value) & (allowed - {'dimensions', 'category_code', 'drug_classification', 'fact_ids', 'basis_refs'})):
            if not isinstance(value[key], str):
                errors.append(dict(path=path + '.' + key, rule='string_required'))
            elif '.dimensions.' in path and key in required and not value[key].strip():
                errors.append(dict(path=path + '.' + key, rule='nonempty_string_required'))
        return True
    for n, row in enumerate(rows):
        path = f'ledger[{n}]'
        required = {'entry_id'} if isinstance(row, dict) and ('dimensions' in row or 'drug_classification' in row) else {'entry_id', 'verdict', 'reason'}
        if not check(row, path, required, {'entry_id', 'verdict', 'reason', 'category_code', 'dimensions', 'drug_classification'} |
                     ({'fact_ids', 'basis_refs'} if allow_evidence else set())):
            continue
        if allow_evidence and (not _strings(row.get('fact_ids', [])) or not isinstance(row.get('basis_refs', []), list)):
            errors.append(dict(path=path, rule='ledger_evidence_shape_invalid'))
        if 'drug_classification' in row:
            cls = row['drug_classification']
            cls_path = path + '.drug_classification'
            if (not isinstance(cls, dict) or not {'status', 'classes'} <= set(cls)
                    or not set(cls) <= {'status', 'classes', 'in_requirement'}):
                errors.append(dict(path=cls_path, rule='classification_shape_invalid'))
            elif (cls['status'] not in ('known', 'unknown') or not isinstance(cls['classes'], list)
                  or any(not isinstance(c, str) or not c.strip() for c in cls['classes'])
                  or (cls['status'] == 'known') != bool(cls['classes'])
                  or ('in_requirement' in cls and cls['in_requirement'] not in
                      (('yes', 'no') if cls['status'] == 'known' else ('unknown',)))):
                errors.append(dict(path=cls_path, rule='classification_value_invalid'))
        if 'dimensions' not in row:
            continue
        dims = row['dimensions']
        if not isinstance(dims, dict):
            errors.append(dict(path=path + '.dimensions', rule='object_required'))
            continue
        errors.extend(dict(path=path + f'.dimensions.<unknown_key[{i}]>', rule='unknown_dimension')
                      for i, _ in enumerate(set(dims) - set(MEDICATION_CHECKS)))
        for key in sorted(MEDICATION_CHECKS.keys() & dims.keys()):
            check(dims[key], path + '.dimensions.' + key, {'verdict', 'reason'}, {'verdict', 'reason', 'basis_not_found'})
    return errors


def _validate_ledger(report, draft, deliveries, run_id, context, audit, *, skill_defined_scope=False):
    """Use host tool envelopes delivered to the model, never model coverage claims."""
    from app.services.material_blocks.scope import exemption, decision
    rows = draft.get('ledger', [])
    audit['ledger_shape_diagnostics'] = ledger_shape_diagnostics(rows, allow_evidence=skill_defined_scope)
    if audit['ledger_shape_diagnostics']:
        if not skill_defined_scope:
            raise ValueError('ledger_shape_invalid')
        # Reject malformed rows locally; never repair their clinical category or
        # accept their conclusion. Other verified facts/issues/rows survive.
        rows = list(rows)
        for index, row in enumerate(rows):
            if not any(d['path'].startswith(f'ledger[{index}]') for d in audit['ledger_shape_diagnostics']):
                continue
            entry_id = row.get('entry_id') if isinstance(row, dict) else None
            rows[index] = dict(entry_id=entry_id or '', verdict='not_checked',
                reason='台账格式不合格，需人工复核')
        audit['degraded_items_to_manual'] = True
    entries, delivered = {}, False
    for payload in deliveries:
        if payload.get('ok') is not True or any(payload.get(k) != expected for k, expected in (
                ('general_run_id', run_id), ('encounter_id', context['encounter_id']),
                ('version_id', context['version_id']), ('parse_run_id', context['parse_run_id']))):
            continue
        delivered = True
        for entry in payload.get('items', []):
            if entry.get('classification') == 'drug' and entry.get('source_role') in ('order', 'discharge_medication'):
                entries[entry['entry_id']] = entry
    # Full S3 facts without a ledger retain the historical N/A contract.
    legacy = 'ledger' not in draft and all('raw_fields' in f and 'assertion' in f for f in draft['facts'])
    report.update(ledger=[], ledger_status='not_applicable', ledger_missing_entries=[])
    audit['ledger_errors'] = []
    if not deliveries:
        report['gaps'].append({'code': 'coverage_incomplete', 'fact_ids': [], 'detail': '未取用药清单'})
        return
    if legacy:
        return
    issue_ids = {i['issue_id'] for i in report['issues']}
    removed_issue_ids = ({f'I{i+1}' for i in range(len(draft['issues']))} - issue_ids
                         if skill_defined_scope else set())

    def degrade_removed_issue(item):
        if item.get('verdict', '').removeprefix('issue:') not in removed_issue_ids:
            return
        item.update(verdict='not_checked', reason='所引问题未通过证据核验，需人工复核')
        audit['degraded_items_to_manual'] = True

    seen, invalid = {}, set()
    for index, row in enumerate(rows):
        row = dict(row)
        entry_id, verdict = row['entry_id'], row.get('verdict', 'not_checked')
        row.setdefault('verdict', verdict)
        row.setdefault('reason', '')
        if verdict.startswith('issue:'):
            degrade_removed_issue(row)
            verdict = row['verdict']
        errors = []
        if entry_id not in entries: errors.append('unknown_entry_id')
        if entry_id in seen: errors.append('duplicate_entry_id')
        exempt = None if skill_defined_scope else decision(row, entries.get(entry_id, {}))
        if exempt:
            if exempt['verdict'] in ('not_applicable', 'class_confirmation_required'):
                row.pop('dimensions', None)
            if exempt['verdict'] != 'not_applicable':
                row.pop('category_code', None)
            row.update(exempt)
            verdict = row['verdict']
        if not skill_defined_scope and row.get('category_code') == 'outside_requirement' and not entries.get(entry_id, {}).get('scope_screen'):
            errors.append('outside_requirement_without_host_rule')
        if verdict == 'not_applicable' and entry_id in entries and entries[entry_id].get('scope_screen'):
            screen = entries[entry_id]['scope_screen']
            if screen['status'] != 'outside_scope' and not exempt:
                errors.append('not_applicable_scope_unconfirmed')
            elif screen['status'] == 'outside_scope':
                row['category_code'] = screen['category_code']
                row['reason'] = screen['reason']
        if verdict == 'not_applicable':
            if row.get('category_code') not in NOT_APPLICABLE_CATEGORIES: errors.append('not_applicable_category_invalid')
            if not row['reason'].strip(): errors.append('not_applicable_reason_required')
            elif len(row['reason'].strip()) > 100:
                row['reason'] = row['reason'].strip()[:100] + '（已截断）'
        elif 'category_code' in row:
            errors.append('category_code_not_applicable_only')
        if verdict == 'class_confirmation_required' and not exempt:
            errors.append('class_confirmation_scope_unconfirmed')
        if 'dimensions' in row:
            if verdict == 'not_applicable':
                errors.append('whole_drug_exemption_with_dimensions')
            dimensions = {key: dict(row['dimensions'].get(key) or dict(
                verdict='not_checked', reason='模型未判断（未报告该维度）')) for key in MEDICATION_CHECKS}
            for key, dimension in dimensions.items():
                if dimension['verdict'].startswith('issue:'):
                    degrade_removed_issue(dimension)
                state = dimension['verdict']
                if state not in ('checked', 'not_checked', 'not_applicable'):
                    if not re.fullmatch(r'issue:I[1-9][0-9]*', state):
                        errors.append('dimension_verdict_invalid')
                        audit['ledger_shape_diagnostics'].append(dict(path=f'ledger[{index}].dimensions.{key}.verdict', rule='dimension_verdict_invalid'))
                    elif state[6:] not in issue_ids:
                        errors.append('issue_not_found')
                    elif next(i for i in report['issues'] if i['issue_id'] == state[6:])['record_evidence_status'] == 'blocked':
                        errors.append('issue_blocked')
                if dimension.get('basis_not_found', '').strip() and state != 'not_checked':
                    errors.append('dimension_basis_gap_requires_not_checked')
            row['dimensions'] = dimensions
            verdict = row['verdict'] = _dimension_verdict(dimensions)
            # Include every unchecked dimension even when an issue takes priority.
            row['reason'] = '；'.join(f"{MEDICATION_CHECKS[k]}：{d['reason']}" for k, d in dimensions.items())
        elif verdict == 'partial_checked':
            errors.append('partial_checked_dimensions_required')
        if verdict not in ('no_concern', 'not_checked', 'not_applicable', 'partial_checked', 'class_confirmation_required'):
            if not verdict.startswith('issue:'): errors.append('invalid_verdict')
            elif verdict[6:] not in issue_ids: errors.append('issue_not_found')
            elif next(i for i in report['issues'] if i['issue_id'] == verdict[6:])['record_evidence_status'] == 'blocked':
                errors.append('issue_blocked')
        if verdict == 'no_concern' and not row['reason'].strip(): errors.append('no_concern_reason_required')
        if 'invalid_verdict' in errors:
            audit['ledger_shape_diagnostics'].append(dict(path=f'ledger[{index}].verdict', rule='invalid_verdict'))
        for reason in errors:
            audit['ledger_errors'].append({'path': f'ledger[{index}]', 'entry_id': entry_id, 'reason': reason})
        if errors: invalid.add(entry_id)
        seen[entry_id] = row
    for entry_id, entry in entries.items():
        host = {'entry_id': entry_id, 'name': entry.get('name') or entry.get('name_raw') or entry_id,
                'source_role': entry['source_role']}
        if entry_id not in seen:
            exempt = None if skill_defined_scope else exemption({}, entry)
            if exempt:
                report['ledger'].append({**host, **exempt})
            else:
                report['ledger_missing_entries'].append(host)
            continue
        row = dict(seen[entry_id])
        if entry_id in invalid:
            row.pop('category_code', None)
            row.pop('dimensions', None)
        report['ledger'].append({**row, **host, **({'verdict': 'not_checked', 'reason': '台账校验未通过，需补查'}
                                                if entry_id in invalid else {})})
        if entry_id not in invalid:
            for key, dimension in row.get('dimensions', {}).items():
                basis_type = dimension.get('basis_not_found', '').strip()
                if basis_type:
                    report['gaps'].append(dict(code='basis_not_found', fact_ids=[], entry_id=entry_id,
                        dimension=key, basis_type=basis_type, name=host['name'],
                        detail=f"{host['name']}（{entry_id}）缺{MEDICATION_CHECKS[key]}依据：{basis_type}"))
    partial = bool(not delivered or audit['ledger_errors'] or report['ledger_missing_entries'] or
                   any(ledger_incomplete(r) for r in report['ledger']))
    report['ledger_status'] = 'partial' if partial else 'complete'
    if partial:
        report['gaps'].append({'code': 'coverage_incomplete', 'fact_ids': [],
            'detail': '逐药检查未完整覆盖' if delivered else '用药清单未成功交付',
            'entry_ids': [e['entry_id'] for e in report['ledger_missing_entries']]})


def _delivered_basis(conn, run_id, registry, claim, model_delivery):
    """One source/actual-delivery gate for issues and positive ledger results."""
    from app.services.material_blocks.supplements import resolve_ref
    is_supplement = isinstance(claim, dict) and str(claim.get('source_ref', '')).startswith('sup_')
    ref, reason = (resolve_ref(conn, run_id, claim, 'reference', model_delivery) if is_supplement
                   else _basis_ref(registry, run_id, claim))
    if ref and model_delivery is not None and not is_supplement:
        if registry.windowed_delivery:
            return ref, None
        visible = ' '.join(str(model_delivery.kb_content.get(ref['source_ref']) or '').split())
        excerpt = ' '.join(str(ref['excerpt'] or '').split())
        fragments = getattr(model_delivery, 'kb_section_content', {}).get(ref['source_ref'], [])
        if fragments:
            normalized = [' '.join(part.split()) for part in fragments]
            if not excerpt or not all(part and part in excerpt for part in normalized):
                return None, 'basis_not_delivered_to_model'
            ref = {**ref, 'excerpt':'\n'.join(normalized)}
        elif not visible or not excerpt or not (excerpt.startswith(visible) or visible.startswith(excerpt)):
            return None, 'basis_not_delivered_to_model'
        else:
            ref = {**ref, 'excerpt':min(visible, excerpt, key=len)}
    return ref, reason


def _evidence_reason(reason):
    # Host-generated omissions must remain readable, independent of model gaps.
    return {'basis_not_returned_this_run': '依据编号不在本次检索结果里（病历编号不能作指南依据）',
        'basis_not_delivered_to_model': '依据原文没有交给模型',
        'invalid_basis_ref': '依据引用写法不对',
        'issue_fact_not_verified': '引用的病历事实未通过核对',
        'issue_invalid_placeholder_or_text': '问题正文或引用写法不对',
        'supplement_ref_invalid': '补充资料引用不合格',
        'supplement_receipt_invalid': '补充资料读取回执不完整',
        'supplement_role_mismatch': '补充资料放错了引用位置',
        'supplement_ref_not_delivered': '补充资料没有交给模型',
        'supplement_range_not_delivered': '补充资料引用范围没有交给模型'}.get(reason, '引用未通过核对')


def validate_report(conn, run_id, raw, registry=None, *, medication_deliveries=(), model_delivery=None,
                    local_review=False):
    """Return one safe object/output/audit for every terminal saving path."""
    if local_review:
        from app.services.material_blocks.l7_report import validate
        return validate(conn, run_id, raw, registry, medication_deliveries, model_delivery)
    audit = {'step': 'patient_record_result_contract', 'rejections': [], 'warnings': [], 'gaps_normalised': 0}
    report = {'encounter_ref': {}, 'facts': [], 'issues': [], 'summary_notes': [], 'gaps': [],
              'record_evidence_status': 'blocked', 'basis_status': 'not_found',
              'clinical_review_status': CLINICAL_STATUS, 'unreferenced_issue_count': 0,
              'ledger': [], 'ledger_status': 'not_applicable', 'ledger_missing_entries': []}
    def reject(path, reason, source_ref=None):
        audit['rejections'].append({'path': path, 'reason': reason,
            **({'source_ref': source_ref} if isinstance(source_ref, str) else {})})
    try:
        context, _, _ = contexts.start_run_context(conn, run_id, lock=True)
        report['encounter_ref'] = {k: context[k] for k in ('encounter_id', 'version_id')}
        # S3 accepts a unique complete object surrounded by formatting. Contents
        # and duplicate-key checks stay strict; legacy parsing is unchanged.
        def object_pairs(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError('duplicate_json_key')
                obj[key] = value
            return obj
        if getattr(model_delivery, 'skill_defined_scope', False):
            from app.services.material_blocks.skill_loop_report_json import parse
            draft = parse(raw, object_pairs, audit['warnings'],
                          model_stopped=getattr(model_delivery, 'output_finish_reason', None) == 'stop')
        else:
            draft = json.loads(raw, object_pairs_hook=object_pairs) if isinstance(raw, str) else raw
        draft, unwrapped = unwrap_report(draft)
        if unwrapped:
            audit['warnings'].append('wrapped_output_unwrapped')
        if report_like(draft) and set(draft) - REPORT_FIELDS:
            # Extra top-level keys are a format fault, not a fact violation (R40):
            # drop them and validate the rest unchanged. Nested keys keep their
            # own rules. Names are logged only when they look like identifiers.
            extra = [k for k in draft if k not in REPORT_FIELDS]
            names = [k if _FIELD_NAME.fullmatch(k) else f'<extra_field[{n}]>' for n, k in enumerate(extra)]
            # A dropped field that carried content (e.g. a model-side "needs
            # manual" flag) is never silently lost: it becomes a visible gap in
            # plain words; field names stay in the audit only.
            filled = [name for name, k in zip(names, extra) if draft[k] not in (None, False, '', [], {})]
            draft = {k: v for k, v in draft.items() if k in REPORT_FIELDS}
            audit['warnings'].append('report_unknown_fields_dropped')
            audit['dropped_report_fields'] = names
            if filled:
                audit['dropped_report_fields_with_content'] = filled
                report['gaps'].append(dict(code='coverage_incomplete', fact_ids=[],
                    detail=f'模型报告里有 {len(filled)} 项未识别的内容，未经核对、未采用，请人工查看原始输出'))
        if report_like(draft) and 'encounter_ref' not in draft:
            draft = {**draft, 'encounter_ref': report['encounter_ref']}
            audit['warnings'].append('encounter_ref_filled_by_host')
        if report_like(draft) and 'gaps' not in draft:
            draft = {**draft, 'gaps': []}
            audit['warnings'].append('gaps_filled_by_host')
        if not _report_shape(draft):
            raise ValueError('report_shape_invalid')
        if draft['encounter_ref'] != report['encounter_ref']:
            raise ValueError('encounter_ref_mismatch')
        if not all(isinstance(draft[k], list) for k in ('facts', 'issues', 'gaps', *([k for k in ('ledger', 'notes') if k in draft]))):
            raise ValueError('report_arrays_required')
        if getattr(model_delivery, 'facts_first', False):
            # The observer populates this map only from the actual model request.
            # Ordinary facts expand omitted refs only. Calculations bind below.
            draft = deepcopy(draft)
            declared = {f.get('fact_id') for f in draft['facts'] if isinstance(f, dict) and isinstance(f.get('fact_id'), str)}
            # A direct fact_id reference is the compact form, not an evidence
            # exemption. Expand only known actually-sent IDs, then validate each
            # receipt with the unchanged identity/literal/negation/range gates.
            for item in [*draft['issues'], *draft.get('notes', []), *draft.get('ledger', [])]:
                refs = item.get('fact_ids', []) if isinstance(item, dict) else []
                if not isinstance(refs, list):
                    continue
                for fact_id in refs:
                    if not isinstance(fact_id, str) or fact_id in declared:
                        continue
                    delivered = model_delivery.facts.get(fact_id)
                    if delivered:
                        draft['facts'].append(deepcopy(delivered))
                        declared.add(fact_id)
            for fact in draft['facts']:
                if not isinstance(fact, dict):
                    continue
                delivered = model_delivery.facts.get(fact.get('fact_id'))
                if delivered and not getattr(model_delivery, 'computations', {}).get(fact.get('fact_id')):
                    for key in ('dimension', 'record_refs'):
                        # An empty list names no source, same as leaving it out;
                        # ordinary facts' wrong refs are checked as written.
                        if key not in fact or (key == 'record_refs' and fact[key] == []):
                            fact[key] = deepcopy(delivered[key])
        ids, invalid_facts, sourceless_facts = [], set(), set()
        for index, fact in enumerate(draft['facts']):
            # Missing and empty refs both mean no source was claimed. Actually
            # delivered facts/calculations still use their existing gates.
            if (getattr(model_delivery, 'skill_defined_scope', False) and isinstance(fact, dict)
                    and 'record_refs' not in fact):
                fact = {**fact, 'record_refs': []}
            if (isinstance(fact, dict) and isinstance(fact.get('fact_id'), str)
                    and getattr(model_delivery, 'computations', {}).get(fact['fact_id'])):
                # A host-issued calculation ID names immutable inputs and text.
                # Validate those inputs through the usual receipt/actual-send
                # gates below; model-authored refs cannot redefine the result.
                delivered = model_delivery.facts[fact['fact_id']]
                if fact.get('record_refs') not in (None, [], delivered['record_refs']):
                    audit['warnings'].append('calculation_refs_from_host')
                fact = draft['facts'][index] = deepcopy(fact)
                fact['record_refs'] = deepcopy(delivered['record_refs'])
                fact.setdefault('dimension', delivered['dimension'])
            # The label only groups a fact; its record_refs are what is checked.
            # An unknown label (e.g. the record tools' own basic_info) must not drop cited evidence.
            if isinstance(fact, dict) and isinstance(fact.get('dimension'), str) and fact['dimension'] not in DIMENSIONS:
                fact['dimension'] = 'other'
                audit['warnings'].append(f'facts[{index}].dimension_unknown_as_other')
            if (not isinstance(fact, dict) or not {'fact_id', 'dimension', 'record_refs'} <= set(fact)
                    or set(fact) - {'fact_id', 'dimension', 'record_refs', 'raw_fields', 'assertion'}
                    or not isinstance(fact['fact_id'], str) or not re.fullmatch(r'[\w-]+', fact['fact_id'])
                    or fact['fact_id'] in ids or fact['dimension'] not in DIMENSIONS
                    or ('assertion' in fact and (not isinstance(fact['assertion'], str) or not fact['assertion']))
                    or ('raw_fields' in fact and (not isinstance(fact['raw_fields'], dict)
                        or not all(re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_]*', k) and isinstance(v, str) and v
                                   for k, v in fact['raw_fields'].items())))
                    or not isinstance(fact['record_refs'], list)):
                if not getattr(model_delivery, 'skill_defined_scope', False):
                    raise ValueError('fact_shape_invalid')
                reject(f'facts[{index}]', 'fact_shape_invalid')
                invalid_facts.add(index)
                report['gaps'].append(dict(code='coverage_incomplete', fact_ids=[],
                    detail=f'第 {index+1} 条事实格式不合格，已移除，需人工复核'))
                continue
            ids.append(fact['fact_id'])
            if (not fact['record_refs']
                    and fact['fact_id'] not in getattr(model_delivery, 'facts', {})
                    and fact['fact_id'] not in getattr(model_delivery, 'computations', {})):
                sourceless_facts.add(fact['fact_id'])
            # Keep omitted refs normalized locally without changing the draft.
            if 'record_refs' not in draft['facts'][index]:
                draft = {**draft, 'facts': list(draft['facts'])}
                draft['facts'][index] = fact
        unwrapped_count = 0
        for index, fact in enumerate(draft['facts']):
            if index in invalid_facts:
                continue
            path = f'facts[{index}]'
            refs, errors = [], []
            calculation = getattr(model_delivery, 'computations', {}).get(fact['fact_id'])
            claims, unwrapped = [], {}
            for position, claim in enumerate(fact['record_refs']):
                bare = (_unwrapped_record_claim(conn, run_id, claim)
                        if getattr(model_delivery, 'skill_defined_scope', False) else None)
                if bare:
                    unwrapped[position] = True
                claims += [(visible, position) for visible in
                           _visible_record_claims(conn, run_id, bare or claim, model_delivery)]
            for claim, position in claims:
                from app.services.material_blocks.supplements import resolve_ref
                if isinstance(claim, dict) and str(claim.get('source_ref', '')).startswith('sup_'):
                    ref, reason = resolve_ref(conn,run_id,claim,'patient_data',model_delivery)
                else:
                    ref, reason = _record_ref(conn, run_id, claim, model_delivery=model_delivery)
                if ref and model_delivery is not None and not model_delivery.allows(
                        ref['source_ref'], ref['start'], ref['end']):
                    ref, reason = None, 'ref_not_delivered_to_model'
                if reason:
                    errors.append(reason)
                    if position in unwrapped:
                        unwrapped[position] = False
                        claim = fact['record_refs'][position]  # audit keeps the model's string
                    reject(path, reason, claim.get('source_ref') if isinstance(claim, dict) else None)
                else: refs.append(ref)
            unwrapped_count += sum(unwrapped.values())
            ref_error_count = len(errors)
            source_types = {r.get('channel') == 'supplemental_patient_data' for r in refs}
            if len(source_types) > 1: errors.append('supplement_role_mixed_fact')
            if not refs: errors.append('record_evidence_missing')
            model_text_valid = bool(refs) and any(
                ('assertion' not in fact or fact['assertion'] == r['excerpt']) and
                all(_literal_field(v, r['excerpt']) for v in fact.get('raw_fields', {}).values()) for r in refs)
            supplied = {k: fact[k] for k in ('assertion', 'raw_fields') if k in fact}
            if supplied and refs and not model_text_valid:
                audit['warnings'].append('patient_record_model_text_unverified')
            for reason in errors[ref_error_count:]: reject(path, reason)
            if errors and getattr(model_delivery, 'skill_defined_scope', False):
                report['gaps'].append(dict(code='coverage_incomplete', fact_ids=[],
                    detail=f'事实 {fact["fact_id"]} 的病历原文引用未通过核对，已移除，需人工复核'))
                continue
            # Blocked draft facts remain auditable, but never enter verified prose.
            report['facts'].append({**fact, 'record_refs': refs,
                **({'source_type': 'supplemental_patient_data'} if source_types == {True} else {}),
                'assertion': '\n'.join(r['excerpt'] for r in refs),
                'raw_fields': {k: v for k, v in fact.get('raw_fields', {}).items()
                               if any(_literal_field(v, r['excerpt']) for r in refs)},
                'model_supplied_text': supplied,
                'model_text_status': 'not_provided' if not supplied else 'verified' if model_text_valid else 'unverified',
                'record_evidence_status': 'blocked' if errors else 'verified',
                'basis_status': 'not_found', 'clinical_review_status': CLINICAL_STATUS})
            if calculation and not errors:
                report['facts'][-1].update(assertion=calculation['text'],
                    source_type='platform_calculation', calculation=deepcopy(calculation))
        if unwrapped_count:
            audit['warnings'].append('source_ref_unwrapped')
            audit['source_ref_unwrapped_count'] = unwrapped_count
        verified = {f['fact_id'] for f in report['facts'] if f['record_evidence_status'] == 'verified'}
        matcher, names = _drug_matcher(report['facts'])
        for index, issue in enumerate(draft['issues']):
            if (not (_keys(issue, (*ISSUE_FIELDS, 'fact_ids', 'basis_refs')) or
                     _keys(issue, (*ISSUE_FIELDS, 'fact_ids', 'basis_refs', 'issue_id')))
                    or issue.get('issue_id', f'I{index+1}') != f'I{index+1}'
                    or not _strings(issue['fact_ids']) or not isinstance(issue['basis_refs'], list)):
                if not getattr(model_delivery, 'skill_defined_scope', False):
                    raise ValueError('issue_shape_invalid')
                reject(f'issues[{index}]', 'issue_shape_invalid')
                report['gaps'].append(dict(code='coverage_incomplete', fact_ids=[],
                    removed_issue=deepcopy(issue),
                    detail=f'问题 I{index+1} 格式不合格，已移除，需人工复核；原内容：' + str(issue.get('problem', '') if isinstance(issue, dict) else issue)))
                continue
            path = f'issues[{index}]'
            if getattr(model_delivery, 'skill_defined_scope', False):
                issue = _normalize_issue_references(issue, path, audit,
                    delivered_basis=lambda claim: _delivered_basis(conn, run_id, registry, claim, model_delivery))
            claims = issue['basis_refs']
            refs, reasons, basis_rejections = [], [], []
            for claim in claims:
                ref, reason = _delivered_basis(conn, run_id, registry, claim, model_delivery)
                if reason:
                    reject(path + '.basis_refs', reason)
                    if getattr(model_delivery, 'skill_defined_scope', False):
                        basis_rejections.append(dict(claim=deepcopy(claim), reason_code=reason,
                            reason=_evidence_reason(reason)))
                else: refs.append(ref)
            basis_ids = [c.get('source_ref') for c in claims if isinstance(c, dict)]
            missing_facts = set(issue['fact_ids']) - verified
            stripped_facts = (missing_facts if getattr(model_delivery, 'skill_defined_scope', False)
                and set(issue['fact_ids']) & verified and missing_facts <= sourceless_facts
                and all(_issue_text(issue[k], issue['fact_ids'], basis_ids) for k in ISSUE_FIELDS) else set())
            if stripped_facts:
                issue = deepcopy(issue)
                issue['fact_ids'] = [fid for fid in issue['fact_ids'] if fid not in stripped_facts]
                for field in ISSUE_FIELDS:
                    if isinstance(issue[field], str):
                        issue[field] = TOKEN.sub(lambda m: '【未核实，需人工】'
                            if m[1] == 'fact' and m[2] in stripped_facts else m[0], issue[field])
            if not issue['fact_ids'] or not set(issue['fact_ids']) <= verified:
                reasons.append('issue_fact_not_verified')
            if not all(_issue_text(issue[k], issue['fact_ids'], basis_ids) for k in ISSUE_FIELDS):
                reasons.append('issue_invalid_placeholder_or_text')
            for reason in reasons: reject(path, reason)
            if reasons and getattr(model_delivery, 'skill_defined_scope', False):
                report['gaps'].append(dict(code='coverage_incomplete', fact_ids=[],
                    removed_issue=deepcopy(issue),
                    detail=f'问题 I{index+1} 已移除，需人工复核；原因：' + '、'.join(_evidence_reason(r) for r in reasons)
                        + '；原问题：' + str(issue['problem'])))
                continue
            issue = deepcopy(issue)
            if stripped_facts:
                audit['warnings'].append('issue_kept_without_sourceless_fact')
                report['gaps'].append(dict(code='coverage_incomplete', fact_ids=list(issue['fact_ids']),
                    detail=f'问题 I{index+1} 已剔除无原文来源的事实 ' + '、'.join(sorted(stripped_facts))
                        + '，保留已核实事实支持的问题，需人工核对；未见记载不作为已核实事实。'))
            if basis_rejections:
                good_ids = {ref['source_ref'] for ref in refs}
                for field in ISSUE_FIELDS:
                    issue[field] = TOKEN.sub(lambda m: '【依据未核实，需人工】'
                        if m[1] == 'basis' and m[2] not in good_ids else m[0], issue[field])
                report['gaps'].append(dict(code='coverage_incomplete', fact_ids=list(issue['fact_ids']),
                    removed_basis_refs=deepcopy(basis_rejections),
                    detail=f'问题 I{index+1} 已剔除 {len(basis_rejections)} 条依据，问题保留；依据未核实，需人工。原因：'
                        + '、'.join(dict.fromkeys(r['reason'] for r in basis_rejections))))
            mentions, unmatched = ([], []) if reasons else _check_prose(issue,
                [f for f in report['facts'] if f['fact_id'] in issue['fact_ids']], refs, matcher, names,
                computed=([model_delivery.computations[fid] for fid in issue['fact_ids']
                           if fid in getattr(model_delivery, 'computations', {}) and fid in verified]
                          if getattr(model_delivery, 'facts_first', False)
                          else getattr(model_delivery, 'computed_texts', ())),
                searches=getattr(getattr(model_delivery, 'search_mentions', None), 'receipts', ()))
            # Preserve unmatched prose for pharmacist review; only structure blocks.
            report['issues'].append({**issue, 'issue_id': f'I{index+1}', **({k: '' for k in ISSUE_FIELDS} if reasons else {}),
                'basis_refs': refs, 'record_evidence_status': 'blocked' if reasons else 'partial' if unmatched or basis_rejections or stripped_facts else 'verified',
                'prose_check': 'blocked' if reasons else 'unreferenced_mentions' if unmatched else 'matched',
                'prose_mentions': mentions, 'unreferenced_mentions': unmatched,
                'basis_status': 'not_found' if not claims else ('source_verified' if len(refs) == len(claims) else 'unverified'),
                'clinical_review_status': CLINICAL_STATUS,
                **(dict(evidence_floor_verdict='需人工',
                        evidence_floor_reasons=['已剔除无原文来源的事实，未见记载需人工核对']) if stripped_facts else {}),
                **(dict(basis_rejections=basis_rejections, basis_review_reason='依据未核实，需人工',
                        evidence_floor_verdict='需人工') if basis_rejections else {})})
        _validate_notes(draft, report, audit)
        # Model gaps disclose omissions; they are not evidence or coverage proof.
        fact_ids = set(ids)
        for gap in draft['gaps']:
            if isinstance(gap, str):
                code, claimed_ids = gap, []
            elif isinstance(gap, dict):
                code, claimed_ids = gap.get('code'), gap.get('fact_ids', [])
            else:
                audit['gaps_normalised'] += 1
                continue
            if not isinstance(code, str) or code not in GAP_CODES:
                code = 'coverage_incomplete'
            if not isinstance(claimed_ids, list):
                claimed_ids = []
            normalised = {'code': code, 'fact_ids': list(dict.fromkeys(
                ref for ref in claimed_ids if isinstance(ref, str) and ref in fact_ids))}
            detail = (_model_gap_detail(gap.get('detail')) if isinstance(gap, dict)
                and gap.get('code') in GAP_CODES else '')
            if detail:
                normalised['detail'] = detail
            if normalised != gap:
                audit['gaps_normalised'] += 1
            if detail:
                normalised.update(detail_origin='model', citation_eligible=False)
            report['gaps'].append(normalised)
        if not report['facts'] and report['issues']:
            reject('issues', 'facts_required_for_issues')
        if model_delivery is not None and model_delivery.ledger_mode == 'not_applicable':
            # A medication ledger the skill never asked for is dropped, not the whole report.
            if draft.get('ledger'):
                audit['ledger_ignored_not_applicable'] = len(draft['ledger']) if isinstance(draft['ledger'], list) else 1
            report['ledger'] = []
            audit['ledger_errors'] = []
        else:
            _validate_ledger(report, draft, medication_deliveries, run_id, context, audit,
                skill_defined_scope=bool(getattr(model_delivery, 'skill_defined_scope', False)))
        if getattr(model_delivery, 'skill_defined_scope', False):
            report['record_reading_contract'] = 'skill_loop_v1'
            for row in report['ledger']:
                claims = row.get('basis_refs', [])
                refs, errors = [], []
                for claim in claims:
                    ref, reason = _delivered_basis(conn, run_id, registry, claim, model_delivery)
                    if reason:
                        errors.append(reason)
                    else:
                        refs.append(ref)
                row['basis_refs'] = refs
                row['basis_status'] = 'unverified' if errors else 'source_verified' if refs else 'not_found'
                row['record_evidence_status'] = ('verified' if row.get('fact_ids') and
                    set(row['fact_ids']) <= verified else 'blocked')
                row['evidence_rejections'] = errors
    except (ValueError, TypeError, HTTPException) as exc:
        audit['report_exception_type'] = type(exc).__name__
        reject('report', str(exc.detail) if isinstance(exc, HTTPException) else str(exc))
        report['facts'], report['issues'], report['gaps'] = [], [], []
        report['summary_notes'] = []
        report.update(ledger=[], ledger_status='not_applicable', ledger_missing_entries=[])
    supplemental = [f for f in report['facts'] if f.get('source_type') == 'supplemental_patient_data']
    if supplemental:
        # Values remain in separate facts; a conflict is a review prompt, never a write.
        conflicts = []
        for attachment in supplemental:
            for main in report['facts']:
                if main.get('source_type', 'encounter_center') != 'encounter_center' or main['dimension'] != attachment['dimension']:
                    continue
                a, b = attachment['raw_fields'], main['raw_fields']
                if a.get('name') and b.get('name') and a['name'] != b['name']: continue
                for key in a.keys() & b.keys():
                    if a[key] != b[key]:
                        conflicts.append(dict(field=key,record_fact_id=main['fact_id'],record_value=b[key],
                            supplement_fact_id=attachment['fact_id'],supplement_value=a[key],status='manual_review'))
        report['supplement_conflicts'] = conflicts
        if getattr(model_delivery, 'ledger_mode', None) != 'not_applicable':
            report['gaps'].append(dict(code='coverage_incomplete', fact_ids=[f['fact_id'] for f in supplemental],
                detail='本次附件中的用药不在主清单完整性承诺内。补充资料独立列出，冲突需人工核对。'))
        if conflicts:
            details = '；'.join(f"{c['field']}（病历 {c['record_value']} / 附件 {c['supplement_value']}）"
                               for c in conflicts)
            fact_ids = list(dict.fromkeys(c[key] for c in conflicts for key in ('record_fact_id', 'supplement_fact_id')))
            report['gaps'].append(dict(code='coverage_incomplete', fact_ids=fact_ids,
                reasons=['supplement_conflict'], detail='附件与病历记载不一致，需人工核对。' + details))
    cited = [r for f in report['facts'] for r in f['record_refs']] + [r for i in report['issues'] for r in i['basis_refs']]
    supplement_files = sorted({r['file_id'] for r in cited if r.get('channel') in ('supplemental_patient_data','supplement_reference')})
    from app.services.material_blocks.supplements import frozen_inputs
    frozen_supplements = frozen_inputs(conn,run_id)
    if frozen_supplements: audit['supplement_file_ids'] = sorted({f['file_id'] for f in frozen_supplements})
    elif supplement_files: audit['supplement_file_ids'] = supplement_files
    failed = any(not r['path'].endswith('.basis_refs') for r in audit['rejections'])
    if model_delivery is not None and any(r['path'].endswith('.basis_refs') for r in audit['rejections']):
        failed = True
    if getattr(model_delivery, 'skill_defined_scope', False):
        # Item rejection is local; authority and report identity remain fatal.
        local_reasons = {'ref_not_delivered', 'ref_not_delivered_to_model',
            'PATIENT_RECORD_SOURCE_INVALID',
            'invalid_record_ref', 'invalid_subrange', 'missing_receipt_or_excerpt',
            'incorrect_explicit_range', 'excerpt_not_literal', 'ambiguous_excerpt',
            'resolved_range_invalid', 'candidate_not_citable', 'receipt_shape_invalid',
            'fact_shape_invalid', 'issue_shape_invalid',
            'locator_or_quality_missing', 'record_evidence_missing',
            'supplement_role_mixed_fact', 'supplement_role_mismatch', 'supplement_ref_invalid',
            'supplement_receipt_invalid',
            'supplement_ref_not_delivered', 'supplement_range_not_delivered',
            'issue_fact_not_verified', 'issue_invalid_placeholder_or_text',
            'invalid_basis_ref', 'basis_not_returned_this_run', 'basis_not_delivered_to_model'}
        failed = any(r['path'] == 'report' or r['reason'] not in local_reasons
                     for r in audit['rejections'])
        if audit['rejections'] and not failed:
            audit['degraded_items_to_manual'] = True
            audit['warnings'].append('patient_record_items_omitted_needs_manual')
    report['unreferenced_issue_count'] = sum(i['prose_check'] == 'unreferenced_mentions' for i in report['issues'])
    report['record_evidence_status'] = ('blocked' if failed else 'partial' if report['unreferenced_issue_count']
                                        or audit.get('degraded_items_to_manual')
                                        or report['ledger_status'] == 'partial'
                                        or 'patient_record_model_text_unverified' in audit['warnings']
                                        else 'verified' if report['facts'] else 'not_found')
    statuses = [i['basis_status'] for i in report['issues']]
    report['basis_status'] = ('unverified' if 'unverified' in statuses else
                            'source_verified' if statuses and all(s == 'source_verified' for s in statuses) else
                            'unverified' if 'source_verified' in statuses else 'not_found')
    # Prose partial is a report annotation, not a new general_run DB lifecycle.
    audit.update(status='failed' if failed else 'success',
                 record_evidence_status=report['record_evidence_status'], basis_status=report['basis_status'],
                 clinical_review_status=CLINICAL_STATUS,
                 unreferenced_issue_count=report['unreferenced_issue_count'],
                 facts=report['facts'], issues=report['issues'], ledger=report['ledger'],
                 ledger_status=report['ledger_status'], ledger_missing_entries=report['ledger_missing_entries'])
    return {'status': audit['status'], 'output_object': report, 'output': render_report(report),
            'patient_record_report_active': True,
            'error': 'PATIENT_RECORD_REPORT_INVALID' if failed else None,
            'warnings': list(dict.fromkeys(audit['warnings'])) + (['patient_record_report_invalid'] if failed else []) +
                        (['patient_record_ledger_partial'] if report['ledger_status'] == 'partial' else []) +
                        (['patient_record_basis_unverified'] if report['basis_status'] == 'unverified' else []) +
                        (['patient_record_unreferenced_mentions'] if report['unreferenced_issue_count'] else []),
            'audit': audit}
