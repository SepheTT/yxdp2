"""Result-only tool for the existing Python table loop; no domain writes."""
from app.services.tool_runtime.registry import ToolSpec, ToolBuilder, ToolDispatchResult, Realm
from app.services.table_submission_codec import compact_basis_schema

NAME = 'append_table_rows'
SCHEMA = dict(type='function', function=dict(name=NAME,
    description='每读一节立即保存该节整理行，再读下一节；已提交行由平台保存。每批建议1至10行，长原文减少行数。若本节确无条目，保持start_row=已保存行数，提交rows=[]及no_entries_reason（一句话说明本节为何无条目），确认后可续读，禁止编造行。宿主累计导出Excel。依据不足的行标为需人工。',
    parameters=dict(type='object', required=['start_row', 'rows'], additionalProperties=False,
        properties=dict(start_row=dict(type='integer', minimum=0, description='宿主已保存行数；按上次next_start_row（saved_rows）继续；原批次重试返回already_saved，无需重复'),
            columns=dict(description='固定栏目可省略；无合同的首次提交须提供', type='array', minItems=1, maxItems=100, items=dict(type='string')),
            checked_ranges=dict(type='array',items=dict(type='object')),
            no_entries_reason=dict(type='string', minLength=1, maxLength=1000, description='已实际读取且本节确无条目时必填：一句话说明本节为何无条目，1至1000字的非空文字；同时提交rows=[]，保持start_row=已保存行数，确认后可续读；禁止编造行'),
            rows=dict(type='array', minItems=0, maxItems=100, items=dict(type='object', required=['cells', 'basis'],
                properties=dict(cells=dict(type='object'), basis=dict(type='array', items=dict(type='object',
                    required=['source_ref','quote'], properties=dict(source_ref=dict(type='string'),
                        quote=dict(type='string'), page_no=dict(type='integer')))))))))))


def spec():
    return ToolSpec(NAME, Realm.HOST_CONTEXT, 'write', False, False)


def redact_args(args):
    """Trace summary only. Counts how the model wrote basis (cell_ref vs copied quote)."""
    rows = args.get('rows') if isinstance(args.get('rows'), list) else []
    claims = [b for r in rows if isinstance(r, dict) and isinstance(r.get('basis'), list)
              for b in r['basis'] if isinstance(b, dict)]
    return dict(start_row=args.get('start_row'), row_count=len(rows),
                basis_cell_refs=sum('cell_ref' in b for b in claims),
                basis_quotes=sum('quote' in b for b in claims))


def builder(item_contract=None, *, section=False, allow_cell_refs=True):
    from copy import deepcopy
    schema=deepcopy(SCHEMA)
    if section:
        schema['function']['description']='保存当前冻结段的整理行，原文已全部交付，直接提交。start_row从0开始；最后一批同时设置complete=true，无需另一次确认。已有行可rows=[]、complete=true确认完成。无条目须no_entries_reason与全部checked_ranges，验收后直接结束。每行basis须实际source_ref与逐字原文。'
        schema['function']['parameters']['properties']['complete']=dict(type='boolean',description='已提交本段全部条目时为true；最后一批可同时提交并结束，不再调用。')
        schema['function']['parameters']['properties']['no_entries_reason']['description']='仅本段确无条目且尚未保存行时填写；已有保存行要结束请用rows=[]、complete=true，不必填写。结构缺口不等于无条目。'
    if item_contract is not None:
        from app.services.check_items_contract import COLUMNS, CODES, LABELS
        import json
        properties=schema['function']['parameters']['properties']
        properties['columns'].update(minItems=6,maxItems=6,description='可省略；固定为'+str(COLUMNS))
        properties['rows']['items']['properties']['cells']=dict(type='object',required=[c for c in COLUMNS if c != 'object_id'],additionalProperties=False,
            properties={c:dict(type='string',**({'enum':list(CODES)} if c=='conclusion_code' else {})) for c in COLUMNS})
        properties['rows']['items']['properties']['cells']['properties']['object_id']['description'] = '单对象可省略；多对象须填写'
        if item_contract['object_collection'] == 'table_objects':
            properties['rows']['items']['properties']['basis']['items'] = compact_basis_schema(
                page_no=True, allow_cell_refs=allow_cell_refs)
            object_basis = (
                '有cell_refs时，对象原文一律用 cell_ref：{"cell_ref":"c编号"}；不手抄原文，不拼接多个单元格；一个单元格一条basis。资料原文仍用返回编号+逐字quote。'
                if allow_cell_refs else
                '对象原文使用table_originals中实际返回的source_ref与逐字quote。资料原文也使用返回编号与逐字quote。')
        properties['rows']['items']['properties']['cells']['properties']['reason']['description'] = (
            '必须以conclusion_code对应中文标签开头：'+json.dumps({c:'【'+LABELS[c]+'】' for c in CODES},ensure_ascii=False)+
            '。缺标签或标签不一致降为需人工；correction_rows列出的项允许一次纠正。')
        schema['function']['description'] += ' 逐项reason须以对应结论中文标签开头；仅correction_rows所列依据或标签失败项可按next_start_row纠正一次，其他已保存项不可改写。'
        properties['rows']['items']['properties']['basis']['description']=(
            '每项附对象原文source_ref+逐字quote；资料也须返回编号+逐字quote。'
            '不适用/范围外只需对象原文，有问题/未见可疑还须规范原文。reason中的引用、导航或页码不能替代basis。')
        if item_contract['object_collection'] == 'table_objects':
            schema['function']['description'] = (
                '保存当前对象依据已齐的检查项，可合批。columns和单对象object_id可省略。'
                'reason须以对应中文标签开头；仅correction_rows可纠正一次。'
                'remaining_pairs=0且无待纠正项时自动结束。'
                'rows=[]不能纠正已有项；全部项已保存且没有新依据时，保留待人工，直接输出{"complete":true}，不要反复提交空rows。')
            properties['no_entries_reason']['description'] = (
                '仅用于已实际读取且本轮无可提交项时说明原因；rows=[]不能纠正已有项。'
                '全部项已保存且无新依据时，保留待人工，直接输出{"complete":true}。')
            properties['rows']['items']['properties']['basis']['description'] = (
                object_basis + 'issue须规范原文；no_concern按no_concern_basis_roles；不适用/范围外只需对象原文。')
    if item_contract is not None and item_contract.get('local_rules'):
        from app.services.skill_rule_basis_service import SKILL_RULE_BASES
        skill_policy = item_contract.get('skill_rule_basis') in SKILL_RULE_BASES
        properties['rows']['items']['properties']['basis']['description'] = (
            (object_basis if item_contract['object_collection'] == 'table_objects' else
             '有cell_refs时对象可用cell_ref，否则source_ref+quote；')
            + 'columns和单对象object_id可省略。issue须规范或本项关联规则原文。'
            + ('no_concern按原角色要求，技能规则不能替代其规范资料要求。' if skill_policy else
               'no_concern按原角色要求，只有该项no_concern_allows_local_rule=true才可用本院规则替代规范。') +
            '规则编号复制首轮local_rule_originals的source_ref，quote逐字复制实际交付原文；规则不传page_no，不能证明患者事实。'
            '不适用/范围外按原scope_basis_roles。reason中的引用不能替代basis。')
    def build(run_ctx, dispatch_ctx):
        def execute(args):
            accumulator = dispatch_ctx.table_row_accumulator
            accumulator.registry = dispatch_ctx.knowledge_receipt_registry
            return ToolDispatchResult(accumulator.append(args))
        return execute
    return ToolBuilder(schema=schema, build_executor=build,
        redact_args=redact_args,
        display_projection=lambda args, payload: dict(display_title='正在保存整理行',
            display_summary=f"已保存{(payload or {}).get('saved_rows', 0)}行"))
