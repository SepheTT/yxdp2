"""Pure creation-time Brief contracts. No model, business writes or runtime owner.

Keep every code point of the user's requirements. Line splitting is deliberately
mechanical; it is not a claim that the platform understands professional meaning.
"""
from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy


OBJECTS = (
    ("single", "检查一次住院", "围绕一个患者的一次住院，逐项检查。", "encounter"),
    ("batch", "检查一批住院", "按同一套要求逐份检查，再汇总。", "list<encounter>"),
    ("table", "核对独立表格", "按你的说明逐行或按分组键审核表格，汇总并导出。", "file"),
    ("question", "回答资料里的问题", "从你指定的资料里找答案，说明出处。", "text"),
    ("document", "整理文档", "把文档整理成你需要的内容。", "file"),
)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def inherited_text(child):
    # Inventory provides the immutable author-written part, not tool/runtime hints.
    return child.get("professional_requirements", child["execution_prompt"]).strip()


def batch_request(text, child):
    """Explain conservative, creation-only rules. Never interpret clinical meaning.

    Supported fields come from batch_check_service.project_item/summary, the
    encounter_batch_summary_v1 surface. No rule changes that fixed surface.
    Unknown requests are shown for confirmation and are NOT executed.
    """
    if text.strip() in child["execution_prompt"]:
        return "inherited", "这段要求已在所选单份检查中，批量会原样继承。", []
    rules = (
        (r"(?:对(?:选中的)?(?:多份|一批)住院病历)?逐份(?:运行|执行)(?:所选|选中的|同一)(?:已发布的)?单份检查", "逐份调用所选已发布单份检查", ["items.report_url"]),
        (r"(?:逐份|每份|每个|各份)(?:住院病历|病历|报告)?的?(?:问题数|问题数量|问题个数)", "显示每份已保存报告的问题数；未完成报告的计数为未知", ["items.issue_count"]),
        (r"(?:问题总数|总问题数|全部问题数|有问题的病历份数|存在问题的病历数量)", "显示问题总数及有问题的病历份数", ["counts.issue_count", "counts.records_with_issues"]),
        (r"(?:未完成|失败|未运行|未检查|待确认)(?:病历|检查项|项)?的?(?:数量|份数|计数)|执行状态", "显示现有执行状态及待确认计数", ["counts.failed", "counts.not_completed", "counts.not_checked_count", "counts.class_confirmation_count"]),
        (r"(?:逐份报告|报告索引|问题明细|核实状态)(?:链接)?", "显示逐份报告链接、问题明细及已保存的核实状态", ["items.report_url", "items.issues", "items.clinical_review_status"]),
    )
    # Only a whole known request is accepted. Extra wording requires confirmation.
    request = re.sub(r"^(?:(?:最后|请|希望|需要|再|然后|增加|新增|补充|汇总|显示|统计|展示|列出|查看|保留)\s*)+", "", text.strip())
    for pattern, reason, fields in rules:
        if re.fullmatch(pattern, request):
            return "supported", "已支持：" + reason + "。", fields
    clinical = r"检查|判断|判定|诊断|标准|阈值|依据|规则|剂量|用药|疗程|适应证|禁忌|合理|评分|风险|mg|肝|肾"
    change = r"新增|增加|额外|另外|补充|修改|改写|改为|改用|调整|忽略|排除|不再|只检查|不检查|重新判断|不要检查|跳过检查|删除检查"
    presentation = re.search(r"计数|统计|汇总|展示|显示|问题数|数量|份数|名单|报告|图表", text)
    explicit_method = re.search(r"(?:新增|增加|补充).*(?:检查|判断|判定|诊断)|(?:修改|改写|改用|调整|设为|忽略|排除|不检查|不要检查|只检查|跳过检查|删除检查).*(?:标准|阈值|依据|规则|剂量|疗程|检查|肝|肾)", text)
    if (re.search(change, text) and re.search(clinical, text) and (not presentation or explicit_method)) or re.search(
            r"(?:判断|判定|诊断|评估|检查).*(?:是否|合理|剂量|疗程|风险)|(?:阈值|标准|剂量).*(?:设为|改为|[<>=≥≤]|\d)", text):
        return "professional_change", "这段要求会增加或改变单份的专业判断。请先到单份检查中修改、试跑、核对并发布，再选择新版本；或删去这段要求。", []
    # Check unsupported presentation before broad count/display vocabulary.
    if re.search(r"类别|各类|分类|类型|优先|排序|排名|名单|图表|图形|趋势|邮件|发送|推送|自动复核|自定义", text):
        return "unsupported", "平台暂不支持这项汇总/展示要求。可以继续创建，当前只提供固定汇总；这项要求不会加入草稿。", []
    return "needs_confirmation", "需你确认：这段话暂时无法明确对应现有汇总。确认生成时只继承单份检查并提供固定汇总，这段话不会新增检查或展示功能；也可先改写得更具体。", []


def batch_points(raw_text, child):
    points = [dict(id="inherited", text=inherited_text(child), source_spans=[],
                   origin="published_child", assessment="inherited",
                   message="已保留：自动继承已发布单份检查的专业要求。", supported_fields=[])]
    # Separate compound requests so a supported count cannot hide an extra rule.
    start = 0
    separators = list(re.finditer(r"[，,、；;。\n！？!?]|…+|\.{2,}|(?=最后(?:汇总|统计|显示))|并且|并(?=新增|增加|补充|修改|改写|改为|调整|忽略|排除|只检查|不检查|检查|判断|判定|汇总|统计|显示|发送|推送|导出|列出)|以及|同时", raw_text))
    for separator in [*separators, None]:
        end = separator.start() if separator else len(raw_text)
        text = raw_text[start:end]
        if text.strip():
            status, message, fields = batch_request(text, child)
            points.append(dict(id=f"p{len(points)}", text=text,
                source_spans=[dict(start=start, end=end, quote=text)],
                origin="user", assessment=status, message=message, supported_fields=fields))
        start = separator.end() if separator else end
    return points


def options_from_catalog(catalog):
    objects = []
    for key, title, description, input_type in OBJECTS:
        entry = next((e for e in catalog["entries"] if e["id"] == "input." + ('text' if key == 'document' else input_type)), None)
        available = bool(entry and entry.get("selectable"))
        note = "" if available else "当前账号没有可用的处理路径。"
        if key == "table":
            available = available and all(any(n.get("selectable") and n.get("type")==kind for n in catalog.get("nodes",[])) for kind in ("start_input","table_prepare","iteration","skill","table_review_result","output"))
            note = "上传CSV/XLSX，确认列对应和分组键，按你的说明逐对象审核并导出Excel。" if available else "当前账号的表格处理步骤尚未开放。"
        if key == "single":
            available = available and any(t.get("selectable") for t in catalog.get("templates", []) if t.get("id") == "check_one_record")
            if not available:
                reasons = (entry or {}).get('availability', {}).get('reasons', [])
                reason_messages = {
                    'general_engine_disabled': '平台尚未启用病历能力运行，请联系管理员检查功能配置。',
                    'tool_runtime_disabled': '平台尚未启用病历能力运行，请联系管理员检查功能配置。',
                    'runtime_run_permission_required': '当前账号没有病历能力运行权限，请联系管理员。',
                }
                note = next((reason_messages[r] for r in reasons if r in reason_messages),
                    "病历检查模板尚在验收中，目前只能由管理员创建；验收通过后对所有成员开放。")
        if key == "batch":
            available = available and all(any(n.get("selectable") and n.get("type") == kind for n in catalog.get("nodes", []))
                                          for kind in ("start_input", "iteration", "skill", "output"))
            note = "先选择你已核对并发布的单份检查，批量会自动沿用它的专业要求。没有合适的单份检查时，请先创建、试跑、核对并发布单份检查。"
            if not available:
                note = "当前账号暂时不能创建批量流程，请联系管理员检查批量输入和流程步骤是否已开放。" + note
        objects.append(dict(id=key, title=title, description=description, available=available, note=note))
    return dict(catalog_revision=catalog["catalog_revision"], objects=objects,
                table_children=catalog.get("table_children", []),
                batch_children=[dict({k: c[k] for k in ("skill_id", "skill_version_id", "display_name", "wrapper") if k in c},
                                     professional_requirements=inherited_text(c)) for c in catalog.get("batch_children", [])],
                templates=[t for t in catalog.get("templates", []) if t.get("id") == "check_one_record"],
                operations=[dict(connection_id=c["connection_id"], operation_id=o["operation_id"],
                                 label=c["display_name"] + " · " + o["display_name"])
                            for c in catalog.get("operations", {}).get("connections", [])
                            for o in c.get("operations", []) if o.get("effect") == "read" and o.get("selectable") is True],
                workflow_available=any(n.get("selectable") and n.get("type") == "skill" for n in catalog.get("nodes", [])))


def make_brief(raw_text, choices, catalog, *, revision=1, resources=None, collections=None, original_text=None, table_checks=None):
    if not raw_text.strip() and choices["object"] != "batch":
        raise ValueError("请先写下你的需求。")
    paired_table = choices['object'] == 'table' and not choices.get('batch_child')
    route_type = 'skill' if paired_table else "workflow" if choices.get("multiple_steps") or choices["object"] in ("batch","table") else "skill"
    option = next((o for o in options_from_catalog(catalog)["objects"] if o["id"] == choices["object"]), None)
    gaps, refs, bindings = [], [], []
    if not option or not option["available"]:
        gaps.append(dict(point_ids=[], message=(option or {}).get("note", "请选择处理对象。")))
    if route_type == "workflow" and choices["object"] != "batch" and not options_from_catalog(catalog)["workflow_available"]:
        gaps.append(dict(point_ids=[], message="当前账号没有可用的多步骤流程路径。"))
    if choices["object"] == "table" and choices["result"] != "json":
        gaps.append(dict(point_ids=[], message="表格审核提供逐对象结构化结论与Excel导出，请选择结构化结果。"))
    if choices["object"] == "single":
        route_type = "skill"
        if choices["result"] != "report" or choices["source"] not in ("records", "operation") or choices.get("multiple_steps"):
            gaps.append(dict(point_ids=[], message="一次住院检查使用病历中心和现有检查报告；请选择对应路径。"))
        template = next((t for t in catalog.get("templates", []) if t.get("id") == "check_one_record" and t.get("variant") == choices.get("template_variant") and t.get("selectable")), None)
        if not template:
            gaps.append(dict(point_ids=[], message="请根据自己写明的要求选择可用的病历检查方式。"))
        else:
            refs.append(template["catalog_entry_ref"])
    elif choices["object"] == "batch":
        if choices["source"] != "records":
            gaps.append(dict(point_ids=[], message="请从病历中心选择住院病历。当前还不能从患者表自动导入并关联病历。"))
        if choices["result"] != "report":
            gaps.append(dict(point_ids=[], message="批量检查会提供逐份报告和固定汇总，请选择“逐份检查报告与汇总”。"))
        selected = choices.get("batch_child") or {}
        child = next((c for c in catalog.get("batch_children", []) if all(c.get(k) == selected.get(k)
                     for k in ("skill_id", "skill_version_id"))), None)
        if not child:
            gaps.append(dict(point_ids=[], message="请先选择已发布的单份检查。没有合适版本时，请先创建单份、试跑、核对并发布，再回来选择。"))
    elif choices["object"] == "table":
        if choices["source"] not in ("runtime","bound") and not (paired_table and choices["source"] == "operation"):
            gaps.append(dict(point_ids=[],message="审核表格在运行时上传；判断依据可在下方绑定。"))
        if choices["result"] not in ("json","file"):
            gaps.append(dict(point_ids=[],message="表格审核提供结构化结果和Excel，请选择对应结果。"))
        selected = choices.get('batch_child') or {}
        child = next((c for c in catalog.get('table_children', []) if all(c.get(k) == selected.get(k)
                     for k in ('skill_id', 'skill_version_id'))), None)
        if selected and not child:
            gaps.append(dict(point_ids=[], message='所选单对象版本已不可用，请重新选择或一起创建。'))
        if paired_table and collections:
            gaps.append(dict(point_ids=[], message='一起创建时请直接选择正式知识库文档；单对象审核者不支持资料库文件夹绑定。'))
    elif choices["source"] == "records":
        gaps.append(dict(point_ids=[], message="病历中心用于住院检查；表格和文档请使用独立资料。"))
    if choices["source"] == "undecided":
        gaps.append(dict(point_ids=[], message="资料从哪里来还没决定，请先选择平台能接收的来源。"))
    if choices["source"] == "bound" and not resources and not collections:
        gaps.append(dict(point_ids=[], message="还没有绑定资料，请选资料或改为运行时提供。"))
    if choices["source"] == "operation":
        selected_op = choices.get("operation") or {}
        operation = next((o for o in options_from_catalog(catalog)["operations"] if
                          o["connection_id"] == selected_op.get("connection_id") and o["operation_id"] == selected_op.get("operation_id")), None)
        if not operation:
            gaps.append(dict(point_ids=[], message="请选择当前可用的信息中心取数操作。"))
        else:
            for e in catalog["entries"]:
                for b in e.get("bindings", []):
                    if b.get("connection_id") == operation["connection_id"] and b.get("operation_id") == operation["operation_id"] and b["availability"]["available"]:
                        refs.append({k: e[k] for k in ("id", "version", "variant") if k in e})
                        bindings.append(b["id"])
    # Preserve the exact input entry and its usable binding; no keyword routing.
    input_type = 'text' if paired_table or document_table_choices(choices) else dict((o[0], o[3]) for o in OBJECTS).get(choices["object"])
    entry = next((e for e in catalog["entries"] if e["id"] == "input." + str(input_type)), None)
    if entry:
        refs.append({k: entry[k] for k in ("id", "version", "variant") if k in entry})
        input_bindings = [b["id"] for b in entry.get("bindings", []) if b["availability"]["available"] and
                    ("workflow_v2.start_input.fields" if route_type == "workflow" else "input_schema.fields") in b["selectable_as"]]
        bindings.extend(input_bindings)
        if not input_bindings:
            gaps.append(dict(point_ids=[], message="所选处理对象当前没有对应的可用输入路径。"))
    points, offset = [], 0
    for line in raw_text.splitlines(keepends=True):
        text = line.rstrip("\r\n")
        if text.strip():
            points.append(dict(id=f"p{len(points)+1}", text=text,
                               source_spans=[dict(start=offset, end=offset+len(text), quote=text)]))
        offset += len(line)
    content = dict(schema_version="skill_brief_v1", revision=revision, raw_text=raw_text,
                   original_text=original_text if original_text is not None else raw_text,
                   raw_text_hash=digest(raw_text), choices=choices, points=points,
                   resource_refs=[{k: r.get(k) for k in ("file_id", "role")} for r in resources or []],
                   collection_refs=[{"collection_id": r.get("collection_id")} for r in collections or []],
                   notices=["按原文换行列出，未替你补写专业内容；请核对有无遗漏。",
                            "写得太简单，生成效果通常不好。未写明的范围、标准和依据不会由平台补齐；没有依据的判断只能待人工核对。"],
                   platform_gaps=gaps,
                   route=dict(object_type=route_type, exact_entry_refs=refs, binding_refs=bindings,
                              catalog_revision=catalog["catalog_revision"]), confirmation=None)
    if document_table_choices(choices):
        content['notices'].append('自动准备单段整理版本和逐段汇总入口；无需配置切段。草稿可关联试跑，核对后先发布单段版本，再发布入口。')
    if paired_table:
        content['notices'].append('将一起准备单对象审核和表格批量入口。先试跑、核对并发布单对象审核；平台随后自动创建引用该精确版本的批量草稿，再试跑、发布批量入口。无需再次描述需求。')
    if choices["object"] == "batch" and child:
        content["points"] = batch_points(raw_text, child)
        content["inherited_requirements"] = dict(text=inherited_text(child),
            **{k: child[k] for k in ("skill_id", "skill_version_id", "display_name", "content_hash", "prompt_hash")})
        gaps.extend(dict(point_ids=[p["id"]], message=p["message"]) for p in content["points"]
                    if p["assessment"] == "professional_change")
        content["notices"] = ["专业要求来自所选已发布单份版本，批量不会改写。",
            "汇总/展示要求按固定汇总逐项核对；平台暂不支持和需你确认的内容不会加入草稿。确认后仍可创建固定批量流程。"]
    if choices["object"] == "batch" and child and not gaps:
        content["route"]["batch_proof"] = {k: child[k] for k in ("skill_id", "skill_version_id", "content_hash", "prompt_hash", "definition_hash")}
        content["route"]["batch_proof"]["quote"] = inherited_text(child)
        content["route"]["batch_proof"]["surface"] = "encounter_batch_summary_v1"
    if paired_table and table_checks is not None:
        from app.services.check_runner.contract import authoring_enabled, legacy_checks
        content['table_checks'] = (scoped_table_checks(table_checks, source_text=raw_text)[0]
            if authoring_enabled() and any('scope_text' in c for c in table_checks)
            else legacy_checks(table_checks))
        content['notices'].append('逐项检查清单按你的要求整理；请核对、修改后确认，未写明的专业标准不会补入。')
    content["content_hash"] = digest({k: v for k, v in content.items() if k != "confirmation"})
    return content


def route_errors(confirmed, refreshed):
    """Compare routes rebuilt from the SAME catalog view; never drop freshness.

    catalog_revision is a conservative inventory/code/policy freshness token,
    not route identity across projections. Live availability is not fully hashed,
    so exact refs, usable binding refs and platform gaps are checked as well.
    """
    old, new = confirmed['route'], refreshed['route']
    if old == new and not refreshed['platform_gaps']:
        return []
    errors = ['brief_route_changed']
    for ref in old['exact_entry_refs']:
        if not ref['id'].startswith('template.'):
            continue
        current = next((r for r in new['exact_entry_refs'] if
                        r['id'] == ref['id'] and r.get('variant') == ref.get('variant')), None)
        if current is None:
            errors.append('brief_template_unavailable')
        elif current.get('version') != ref.get('version'):
            errors.append('brief_template_version_changed')
    if set(old['binding_refs']) - set(new['binding_refs']):
        errors.append('brief_binding_unavailable')
    return errors


def assert_confirmed(session):
    brief = session.get("brief")
    if brief and (not brief.get("confirmation") or brief["confirmation"].get("content_hash") != brief["content_hash"] or
                  brief["confirmation"].get("brief_revision") != brief["revision"] or brief["platform_gaps"]):
        raise ValueError("brief_confirmation_required")


def executable_prompts(candidate):
    if candidate.get("object_type") == "skill":
        spec = candidate.get("skill_spec") or {}
        key = "system_prompt" if spec.get("runtime_mode") == "deep_agent" else "prompt_template"
        return [(f"skill_spec.{key}", spec, key)]
    graph = (candidate.get("workflow_spec") or {}).get("workflow_definition") or {}
    nodes = graph.get("nodes") or []
    from app.services.user_table_review import qualified_definition, ITERATION_ID
    if qualified_definition(graph):
        loop=next(n for n in nodes if n['id']==ITERATION_ID)
        judge=next(n for n in loop['config']['body']['nodes'] if n['id']=='judge')
        if judge['type'] == 'skill':
            render = next(n for n in loop['config']['body']['nodes'] if n['id'] == 'render')
            return [('workflow_spec.workflow_definition.review_objects.render.template', render['config'], 'template')]
        return [('workflow_spec.workflow_definition.review_objects.judge.prompt_template',judge['config'],'prompt_template')]
    # Only steps on a start -> output path qualify. A detached or dead node is
    # not evidence that the runtime will ever see these requirements.
    edges = graph.get("edges") or []
    def reach(seeds, reverse=False):
        found = set(seeds)
        while True:
            more = {e.get("source" if reverse else "target") for e in edges if e.get("target" if reverse else "source") in found}
            if more <= found:
                return found
            found |= more
    active = reach(n["id"] for n in nodes if n.get("type") == "start_input") & reach((n["id"] for n in nodes if n.get("type") == "output"), True)
    return [(f"workflow_spec.workflow_definition.nodes.{i}.config.prompt_template", n.setdefault("config", {}), "prompt_template")
            for i, n in enumerate(nodes) if n.get("type") == "llm" and n["id"] in active]


def retained_block(brief):
    return "\n\n【用户已确认的专业要求，逐项保留，不补专业判断】\n" + brief["raw_text"] + "\n【用户要求结束】"


def can_build_question_candidate(session):
    """Only the confirmed, single text-in/text-out creation combination."""
    brief = session.get("brief") or {}
    choices = brief.get("choices") or {}
    return (session.get("operation") == "create" and session.get("object_type") == "skill"
            and choices.get("object") == "question" and choices.get("result") == "text"
            and choices.get("source") in ("runtime", "bound") and not choices.get("multiple_steps"))


def document_table_choices(choices):
    return (choices.get('object') == 'document' and choices.get('source') == 'bound'
            and choices.get('result') in ('json', 'file') and not choices.get('multiple_steps'))


def can_build_document_candidate(session):
    return (session.get('operation') == 'create' and session.get('object_type') == 'skill'
            and document_table_choices((session.get('brief') or {}).get('choices') or {}))


def build_document_candidate(session):
    if not can_build_document_candidate(session):
        raise ValueError('brief_route_changed')
    assert_confirmed(session)
    return document_section_candidate(retained_block(session['brief']), resources=session.get('resources') or [])


def document_section_candidate(requirements, *, resources):
    """Pure single-section contract shared by confirmed briefs and reviewed forms."""
    return dict(object_type='skill', display_name='绑定资料整理', description='按用户要求整理绑定资料，提供逐行依据与Excel下载。',
        skill_spec=dict(runtime_mode='deep_agent', execution_protocol='tool_runtime_v1',
            input_schema=dict(source='prompt_editor', fields=[dict(key='notes', label='补充说明（可选）', type='textarea', required=False)]),
            output_schema=dict(source='prompt_editor', fields=[], result_contract=dict(kind='json',
                description='按用户要求的中文栏目整理表格，平台导出Excel', required_keys=['columns', 'rows'], export_formats=['xlsx'])),
            system_prompt='只整理宿主冻结的当前章节/页段，补充说明只是任务要求，不是原文依据。用read_skill_kb_section无参数读取当前段原文，按continuation读到本段尾。'
                '只提取起始原文属于主范围的条目；补充范围仅用于理解跨段条目。未说明字段写原文未说明；边界拿不准时标明待补，不声称穷尽全部条目。'
                '最终直接输出JSON：{"columns":["用户要求的中文栏目"],"rows":[{"cells":{"栏目":"内容"},"basis":[{"source_ref":"实际返回编号","quote":"已交付原文","page_no":1}]}]}。'
                '每行都必须有已交付原文依据；每个涉及出处的单元格在内容中注明《文件》第几页。没有依据写需人工。'
                '栏目由用户要求决定，不增加专业判断；不要写文件或代码，Excel由平台导出。'
                + requirements, evidence_required=True,
            tool_runtime_tools=['search_skill_kb', 'read_skill_kb_section'],
            bundle_files=[dict(path='references/method.md', content=requirements)]),
        resources=deepcopy(resources), environment_requirements=[], open_questions=[])


def build_question_candidate(session):
    """Compile the active host-tool runtime without a model-generated graph.

    Resources still pass the session ACL/catalog validator and the ordinary
    Apply binding owner. This is a composition, not a new runtime or template.
    """
    if not can_build_question_candidate(session):
        raise ValueError("brief_route_changed")
    assert_confirmed(session)
    return dict(object_type="skill", display_name="资料问答", description="按用户要求处理每次输入的文字，依据已绑定资料回答。",
        skill_spec=dict(runtime_mode="deep_agent", execution_protocol="tool_runtime_v1",
            input_schema=dict(source="prompt_editor", fields=[dict(key="question", label="本次输入文字", type="text", required=True)]),
            output_schema=dict(source="prompt_editor", fields=[], result_contract=dict(kind="text", description="页面文字回答")),
            system_prompt="按用户已确认的要求处理本次输入文字。\n"
                "需要资料依据时，使用平台提供的工具检索已绑定资料，说明实际返回的出处。"
                "未绑定资料或返回内容不足时，明确列出缺口，不把常识或输入当成已核实依据；判断待人工核对。"
                + retained_block(session["brief"]),
            evidence_required=True, tool_runtime_tools=["search_skill_kb"],
            bundle_files=[dict(path="references/method.md", content=retained_block(session["brief"]))]),
        resources=deepcopy(session.get("resources") or []), environment_requirements=[], open_questions=[])


def build_table_reviewer_candidate(session):
    """One ordinary host-tool Skill; the V2 batch uses this same published version."""
    assert_confirmed(session)
    brief = session['brief']
    from app.services.check_runner.contract import authoring_enabled, legacy_checks
    runner = authoring_enabled() and any('scope_text' in c for c in brief.get('table_checks', []))
    from app.services.check_items_contract import table_declaration
    from app.services.tool_runtime.reference_data_tools import DRUG_INTERACTION_TOOL, DRUG_LABEL_TOOL
    return dict(object_type='skill', display_name='表格单对象审核',
        description='审核一个表格对象；发布后自动准备逐对象调用此版本的表格批量草稿。',
        skill_spec=dict(runtime_mode='deep_agent', execution_protocol='tool_runtime_v1',
            input_schema=dict(source='prompt_editor', fields=[dict(key='input', label='一个审核对象的文字', type='text', required=True)]),
            output_schema=dict(source='prompt_editor', fields=[], result_contract=(check_runner_declaration(brief.get('table_checks')) if runner
                else table_declaration(brief.get('table_checks'), description='逐项检查结果'))),
            system_prompt='每次只审核输入的一个对象，严格按用户已确认的要求逐项审核，不补充专业标准。'
                '需要资料依据时检索已绑定资料；无实际返回依据或不能判断时写需人工。'
                '按宿主交付的对象ID与检查项ID，用append_table_rows逐项提交结论代码、说明和原文引用。'
                '未见问题和不适用须该对象原文；问题须对象与资料原文。最后仅输出{"complete":true}。'
                + retained_block(brief),
            **({'check_runner': {'version': 1}} if runner else {}),
            evidence_required=True, tool_runtime_tools=['search_skill_kb','read_skill_kb_section', DRUG_INTERACTION_TOOL, DRUG_LABEL_TOOL],
            bundle_files=[dict(path='references/method.md', content=retained_block(brief))]),
        resources=deepcopy(session.get('resources') or []), environment_requirements=[], open_questions=[])


def bind_requirements(candidate, brief):
    candidate = deepcopy(candidate)
    if brief["choices"]["object"] == "batch":
        if not batch_target(brief, candidate):
            raise ValueError("brief_coverage_invalid")
        return candidate
    prompts = executable_prompts(candidate)
    if not prompts:
        raise ValueError("没有可交付需求原文的判断步骤。脚本或子流程的实现需逐项核对，不能仅靠简介算作覆盖。")
    block = retained_block(brief)
    for _, parent, key in prompts:
        text = str(parent.get(key) or "")
        if block not in text:
            text += block
        if candidate.get("object_type") == "workflow" and len(text) > 8000:
            raise ValueError("需求原文与步骤提示超过该步骤的 8000 字上限，请自行拆分需求；内容未截断。")
        parent[key] = text
    return candidate


def coverage_for(session, candidate):
    brief = session.get("brief")
    if not brief:
        return None
    block = retained_block(brief)
    targets = [dict(path=path, quote=brief["raw_text"], target_hash=digest(parent[key]))
               for path, parent, key in executable_prompts(candidate or {}) if block in str(parent.get(key) or "")]
    if brief["choices"]["object"] == "batch":
        targets = batch_target(brief, candidate or {})
    confirmed = bool(brief.get("confirmation") and brief["confirmation"].get("content_hash") == brief["content_hash"])
    if brief["choices"]["object"] == "batch" and brief.get("inherited_requirements"):
        valid = bool(targets and confirmed)
        return dict(brief_hash=brief["content_hash"], candidate_hash=digest(candidate),
            items=[dict(point_id=p["id"], status=("retained" if p["assessment"] == "inherited" else p["assessment"]) if valid else "missing",
                executable_targets=targets if valid and p["assessment"] == "inherited" else [],
                supported_fields=p.get("supported_fields", []) if valid else []) for p in brief["points"]],
            structural_check="passed" if valid else "blocked", semantic_review_state="needs_human")
    return dict(brief_hash=brief["content_hash"], candidate_hash=digest(candidate),
                items=[dict(point_id=p["id"], status="retained" if targets and confirmed else "missing",
                            executable_targets=[dict(t, quote=p["text"]) for t in targets] if confirmed else []) for p in brief["points"]],
                structural_check="passed" if targets and confirmed else "blocked", semantic_review_state="needs_human")


def choice_errors(brief, candidate):
    """Selection is a binding contract, not advice the model can silently drop."""
    ch = brief["choices"]
    errors = []
    paired_table = ch['object'] == 'table' and (brief.get('route') or {}).get('object_type') == 'skill'
    if ch["object"] == "table" and not paired_table:
        from app.services.user_table_review import qualified_definition
        graph=(candidate.get('workflow_spec') or {}).get('workflow_definition') or {}
        if ch.get('result','json')!='json' or candidate.get('object_type')!='workflow' or not qualified_definition(graph):
            return ['brief_route_changed','brief_result_not_connected']
        from app.services.user_table_review import ITERATION_ID
        body=next(n for n in graph['nodes'] if n['id']==ITERATION_ID)['config']['body']['nodes']
        scopes=[s for n in body if n['type']=='knowledge_retrieval' for s in n['config']['scope_refs']]
        if any({'kind':'collection','id':r['collection_id']} not in scopes for r in brief.get('collection_refs',[])):
            errors.append('brief_source_not_connected')
        chosen={(r.get('file_id'),r.get('role')) for r in brief.get('resource_refs',[])}
        attached={(r.get('file_id'),r.get('role')) for r in candidate.get('resources',[])}
        if not chosen <= attached: errors.append('brief_source_not_connected')
        return errors
    if ch["object"] == "batch":
        return [] if batch_target(brief, candidate) else ["brief_route_changed", "brief_result_not_connected"]
    needs_runtime_input = paired_table or ch["object"] in ("single", "question") or ch["source"] == "runtime"
    if candidate.get("object_type") != brief["route"]["object_type"]:
        errors.append("brief_route_changed")
    if candidate.get("object_type") == "skill":
        spec = candidate.get("skill_spec") or {}
        fields = (spec.get("input_schema") or {}).get("fields") or []
        required_type = 'text' if paired_table else {"single": "encounter", "table": "file", "document": "file", "question": "text"}.get(ch["object"])
        if needs_runtime_input and not any(f.get("type") == required_type and f.get("required") for f in fields):
            errors.append("brief_input_not_connected")
        kind = ((spec.get("output_schema") or {}).get("result_contract") or {}).get("kind")
        from app.services.check_runner.contract import is_marker
        runner = paired_table and is_marker(spec.get('check_runner'))
        if paired_table:
            from app.services.check_items_contract import table_declaration
            actual = (spec.get('output_schema') or {}).get('result_contract') or {}
            try:
                expected = (check_runner_declaration(brief.get('table_checks')) if runner
                            else table_declaration(brief.get('table_checks'), description=actual.get('description') or ''))
            except ValueError:
                expected = {}
            if any(actual.get(k) != expected.get(k) for k in ('scopes', 'checks', 'kind')):
                errors.append('brief_check_items_changed')
        if kind != ('json' if document_table_choices(ch) else 'check_runner_report' if runner else 'table_review_report' if paired_table else {"report": "patient_record_report"}.get(ch["result"], ch["result"])):
            errors.append("brief_result_not_connected")
        if document_table_choices(ch) and ((spec.get('output_schema') or {}).get('result_contract') or {}).get('export_formats') != ['xlsx']:
            errors.append('brief_result_not_connected')
        if ch["object"] != "single" and any(f.get("type") == "encounter" for f in fields):
            errors.append("brief_route_changed")
        if ch["object"] == "single":
            template = spec.get("template") or {}
            if template.get("id") != "check_one_record" or template.get("version") != 1 or template.get("variant") != ch.get("template_variant"):
                errors.append("brief_route_changed")
        if ch["source"] == "operation" and ch.get("operation") not in (spec.get("external_operations") or []):
            errors.append("brief_source_not_connected")
    else:
        graph = (candidate.get("workflow_spec") or {}).get("workflow_definition") or {}
        nodes = graph.get("nodes") or []
        fields = [f for n in nodes if n.get("type") == "start_input" for f in n.get("config", {}).get("fields", [])]
        required_type = {"table": "file", "document": "file", "question": "text"}.get(ch["object"])
        if needs_runtime_input and not any(f.get("type") == required_type and f.get("required") for f in fields):
            errors.append("brief_input_not_connected")
        # Ask the existing V2 type owner; an output's display label alone cannot
        # prove that a promised file/structured result is actually delivered.
        from app.services.general_workflow_v2_service import _Validator, validate_general_workflow_v2_definition
        outputs = {}
        status, _, normalized = validate_general_workflow_v2_definition(workflow_definition=graph, collect_output_fields=outputs)
        primary = [f for n in normalized.get("nodes", []) if n.get("type") == "output"
                   for f in n.get("config", {}).get("fields", []) if f.get("primary")]
        actual = "unknown"
        if status == "pass" and len(primary) == 1:
            ref = primary[0].get("value_ref") or {}
            field = outputs.get(ref.get("node_id"), {}).get(ref.get("output_key"))
            if field:
                actual = _Validator(parent_skill=None, user_id="", is_admin=False, resolver=None)._walk_path(ref.get("path"), field.type, owner_node_id="brief", field="result")
        accepted = {"text": {"text", "list<text>"}, "json": {"object", "list<object>"}, "file": {"artifact", "list<artifact>"}}
        if actual not in accepted.get(ch["result"], set()):
            errors.append("brief_result_not_connected")
        if ch["source"] == "operation" and not any(n.get("type") == "external_action" and
                all(n.get("config", {}).get(k) == v for k, v in (ch.get("operation") or {}).items()) and n.get("config", {}).get("effect") == "read" for n in nodes):
            errors.append("brief_source_not_connected")
        for ref in brief.get("collection_refs", []):
            if not any({'kind': 'collection', 'id': ref['collection_id']} in n.get('config', {}).get('scope_refs', []) for n in nodes if n.get('type') == 'knowledge_retrieval'):
                errors.append("brief_source_not_connected")
    if brief.get('resource_refs'):
        chosen = {(r.get("file_id"), r.get("role")) for r in brief.get("resource_refs", [])}
        attached = {(r.get("file_id"), r.get("role")) for r in candidate.get("resources", [])}
        if not chosen <= attached:
            errors.append("brief_source_not_connected")
    return errors


def assert_coverage(session, candidate):
    assert_confirmed(session)
    coverage = coverage_for(session, candidate)
    if coverage and coverage["structural_check"] != "passed":
        raise ValueError("brief_coverage_invalid")
    return coverage


def batch_target(brief, candidate):
    """A host-written proof of the selected child, never candidate metadata."""
    from app.services.general_workflow_v2_service import compute_execution_definition_hash
    proof = brief.get("route", {}).get("batch_proof") or {}
    graph = (candidate.get("workflow_spec") or {}).get("workflow_definition") or {}
    inherited = brief.get("inherited_requirements")
    quote = inherited["text"] if inherited else brief["raw_text"]  # old sessions stay verifiable
    if candidate.get("object_type") != "workflow" or not proof or proof.get("quote") != quote:
        return []
    if inherited and (any(inherited.get(k) != proof.get(k) for k in ("skill_id", "skill_version_id", "content_hash", "prompt_hash"))
                      or any(p.get("assessment") == "professional_change" for p in brief["points"])):
        return []
    if compute_execution_definition_hash(graph) != proof["definition_hash"]:
        return []
    frozen = graph.get("frozen_dependencies", {}).get("skills", {}).get("check_record")
    if frozen and (any(frozen.get(k) != proof[k] for k in ("skill_id", "skill_version_id", "content_hash"))
                   or not frozen.get("published_at_freeze") or frozen.get("external_write_capable")):
        return []
    return [dict(path="published_child.execution_prompt", quote=quote,
                 target_hash=proof["prompt_hash"], skill_id=proof["skill_id"],
                 skill_version_id=proof["skill_version_id"], content_hash=proof["content_hash"])]


def add_batch_inventory(conn, catalog, *, user_id):
    """Read current actor inventory via existing launch policy; no selection/write."""
    from app.core.database import fetch_all
    from app.services.encounter_skill_run_launch import eligible_child
    from app.services.encounter_batch_workflow import fixed_batch_definition
    from app.services.patient_record_publish_service import version_fingerprint
    from app.services.general_workflow_v2_service import compute_execution_definition_hash
    from app.services.general_task_service import _build_system_prompt
    from fastapi import HTTPException
    catalog = deepcopy(catalog)
    catalog["batch_children"] = []
    catalog["table_children"] = []
    if conn is None:
        return catalog
    for row in fetch_all(conn, """SELECT sv.skill_id,sv.skill_version_id,s.skill_name AS display_name FROM skill_versions sv
            JOIN skills s ON s.skill_id=sv.skill_id WHERE sv.is_published=1 AND sv.runtime_mode='deep_agent'
            ORDER BY s.skill_name,sv.skill_version_id"""):
        try:
            child = eligible_child(conn, skill_id=row["skill_id"], version_id=row["skill_version_id"], user_id=user_id)
            graph = fixed_batch_definition(child)
        except (ValueError, HTTPException):
            continue
        # Modern single-record authoring saves the actual system prompt here;
        # this field is part of version_fingerprint. Legacy file/fallback-only
        # prompts are not proven immutable by that owner and stay unavailable.
        if not str(child.get('logic_notes') or '').strip():
            continue
        try:
            prompt = _build_system_prompt(child, conn=conn)
            fingerprint = version_fingerprint(child)
        except (ValueError, OSError):
            # A broken/unreadable asset is not selectable; it must not take
            # down the rest of the actor's inventory or unrelated Brief paths.
            continue
        catalog["batch_children"].append(dict(row, content_hash=fingerprint,
            execution_prompt=prompt, professional_requirements=str(child['logic_notes']).strip(),
            prompt_hash=digest(prompt), definition_hash=compute_execution_definition_hash(graph)))
        from app.services.batch_check_service import available_wrapper
        try:
            wrapper = available_wrapper(conn, skill_id=child['skill_id'], version_id=child['skill_version_id'], user_id=user_id)
            catalog["batch_children"][-1]["wrapper"] = {k: wrapper[k] for k in ("skill_id", "skill_version_id")}
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
    return catalog


def batch_candidate_for(child, name):
    """The fixed record batch draft for one single-record version; runnability is checked at run time."""
    from app.services.encounter_batch_workflow import fixed_batch_definition
    return dict(object_type="workflow", display_name=f"{name}·病历批量",
                description=f"选择病历中心的就诊清单，逐份调用单份技能「{name}」的已发布版本。",
                workflow_spec=dict(format="general_workflow_v2", workflow_definition=fixed_batch_definition(child)),
                environment_requirements=[], resources=[], open_questions=[])


def build_batch_candidate(conn, *, brief, user_id):
    from app.services.encounter_skill_run_launch import eligible_child
    from app.services.patient_record_publish_service import version_fingerprint
    proof = brief["route"]["batch_proof"]
    child = eligible_child(conn, skill_id=proof["skill_id"], version_id=proof["skill_version_id"], user_id=user_id)
    if version_fingerprint(child) != proof["content_hash"]:
        raise ValueError("workflow_skill_version_drift")
    from app.core.database import fetch_one
    skill = fetch_one(conn, "SELECT skill_name FROM skills WHERE skill_id=%s", (proof["skill_id"],))
    return batch_candidate_for(child, skill["skill_name"])


def scoped_table_checks(checks, *, source_text=None):
    """Assign scope identities and dependencies once; preserve explicit cancellation."""
    from app.services.check_runner.contract import validate_contract
    if not checks:
        raise ValueError('请先核对并确认逐项检查清单')
    rows, scopes, by_text = deepcopy(checks), [], {}
    for check in rows:
        text, mode = check.get('scope_text', '每组'), check.get('scope_mode', 'group')
        if not isinstance(text, str) or not text.strip():
            raise ValueError('check_runner_scope_invalid')
        key = ''.join(text.split())
        if key not in by_text:
            scope = dict(scope_id=f'scope_{len(scopes) + 1}', text=text, mode=mode, requires=None)
            by_text[key] = scope
            scopes.append(scope)
        scope = by_text[key]
        if scope['mode'] != mode:
            raise ValueError('check_runner_scope_invalid')
        check.update(scope_id=scope['scope_id'], scope_text=text, scope_mode=mode, tools=check.get('tools', []))
    each = [s for s in scopes if s['mode'] == 'each']
    for scope in scopes:
        members = [c for c in rows if c['scope_id'] == scope['scope_id']]
        explicit = {c['requires'] for c in members if 'requires' in c}
        if len(explicit) > 1:
            raise ValueError('check_runner_scope_invalid')
        if explicit:
            scope['requires'] = explicit.pop()
        elif scope['mode'] == 'group':
            text = ''.join(scope['text'].split())
            matches = [s for s in each if re.sub(r'^每(?:个|条|项)', '', ''.join(s['text'].split())) in text]
            scope['requires'] = (matches[0]['scope_id'] if len(matches) == 1 else
                                 each[0]['scope_id'] if len(each) == 1 else None)
        for c in members:
            c['requires'] = scope['requires']
    contract = validate_contract(dict(schema_version='check_runner/v1', kind='check_runner_report', scopes=scopes,
        checks=[dict(check_id=c['check_id'], label=c['label'], instruction=c['instruction'], source_quote=c['source_quote'],
            scope_id=c['scope_id'], tools=c['tools'], no_concern_requires_basis=c.get('no_concern_requires_basis',
                'reference_original' in c.get('no_concern_basis_roles', []))) for c in rows], export_formats=['xlsx']), source_text=source_text)
    return rows, contract


def check_runner_declaration(checks, *, source_text=None):
    return scoped_table_checks(checks, source_text=source_text)[1]
