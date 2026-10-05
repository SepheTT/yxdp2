"""Pure creation-time Brief contracts. No model, business writes or runtime owner.

Keep every code point of the user's requirements. Line splitting is deliberately
mechanical; it is not a claim that the platform understands professional meaning.
"""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy


OBJECTS = (
    ("single", "检查一次住院", "围绕一个患者的一次住院，逐项检查。", "encounter"),
    ("batch", "检查一批住院", "按同一套要求逐份检查，再汇总。", "list<encounter>"),
    ("table", "核对独立表格", "检查表本身，也可以与另一张表比对。", "file"),
    ("question", "回答资料里的问题", "从你指定的资料里找答案，说明出处。", "text"),
    ("document", "整理文档", "把文档整理成你需要的内容。", "file"),
)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def options_from_catalog(catalog):
    objects = []
    for key, title, description, input_type in OBJECTS:
        entry = next((e for e in catalog["entries"] if e["id"] == "input." + input_type), None)
        available = bool(entry and entry.get("selectable"))
        note = "" if available else "当前账号没有可用的处理路径。"
        if key == "single":
            available = available and any(t.get("selectable") for t in catalog.get("templates", []) if t.get("id") == "check_one_record")
            if not available:
                note = "病历检查样板尚未向当前账号开放；不能绕过试用和发布检查。"
        if key == "batch":
            available = False
            note = "新需求入口尚未接齐批量创建：需要已发布的单份检查和匹配的固定批量流程。可先创建单份检查，试跑、人工核对后发布，再选已有固定批量流程到病历中心运行；没有匹配流程时仍需平台接线。若接受手工逐份替代，请改选一次住院。单份草稿不等于整批完成；患者表格关联就诊导入也尚未接齐，不能用PPI表格初评替代。"
        objects.append(dict(id=key, title=title, description=description, available=available, note=note))
    return dict(catalog_revision=catalog["catalog_revision"], objects=objects,
                templates=[t for t in catalog.get("templates", []) if t.get("id") == "check_one_record"],
                operations=[dict(connection_id=c["connection_id"], operation_id=o["operation_id"],
                                 label=c["display_name"] + " · " + o["display_name"])
                            for c in catalog.get("operations", {}).get("connections", [])
                            for o in c.get("operations", []) if o.get("effect") == "read" and o.get("selectable") is True],
                workflow_available=any(n.get("selectable") and n.get("type") == "llm" for n in catalog.get("nodes", [])))


def make_brief(raw_text, choices, catalog, *, revision=1, resources=None, collections=None, original_text=None):
    if not raw_text.strip():
        raise ValueError("请先写下你的需求。")
    route_type = "workflow" if choices.get("multiple_steps") else "skill"
    option = next((o for o in options_from_catalog(catalog)["objects"] if o["id"] == choices["object"]), None)
    gaps, refs, bindings = [], [], []
    if not option or not option["available"]:
        gaps.append(dict(point_ids=[], message=(option or {}).get("note", "请选择处理对象。")))
    if route_type == "workflow" and not options_from_catalog(catalog)["workflow_available"]:
        gaps.append(dict(point_ids=[], message="当前账号没有可用的多步骤流程路径。"))
    if choices["object"] == "single":
        route_type = "skill"
        if choices["result"] != "report" or choices["source"] != "records" or choices.get("multiple_steps"):
            gaps.append(dict(point_ids=[], message="一次住院检查使用病历中心和现有检查报告；请选择对应路径。"))
        template = next((t for t in catalog.get("templates", []) if t.get("id") == "check_one_record" and t.get("variant") == choices.get("template_variant") and t.get("selectable")), None)
        if not template:
            gaps.append(dict(point_ids=[], message="请根据自己写明的要求选择可用的病历检查方式。"))
        else:
            refs.append(template["catalog_entry_ref"])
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
    input_type = dict((o[0], o[3]) for o in OBJECTS).get(choices["object"])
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
    content["content_hash"] = digest({k: v for k, v in content.items() if k != "confirmation"})
    return content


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


def bind_requirements(candidate, brief):
    candidate = deepcopy(candidate)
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
    confirmed = bool(brief.get("confirmation") and brief["confirmation"].get("content_hash") == brief["content_hash"])
    return dict(brief_hash=brief["content_hash"], candidate_hash=digest(candidate),
                items=[dict(point_id=p["id"], status="retained" if targets and confirmed else "missing",
                            executable_targets=[dict(t, quote=p["text"]) for t in targets] if confirmed else []) for p in brief["points"]],
                structural_check="passed" if targets and confirmed else "blocked", semantic_review_state="needs_human")


def choice_errors(brief, candidate):
    """Selection is a binding contract, not advice the model can silently drop."""
    ch = brief["choices"]
    errors = []
    needs_runtime_input = ch["object"] in ("single", "question") or ch["source"] == "runtime"
    if candidate.get("object_type") != brief["route"]["object_type"]:
        errors.append("brief_route_changed")
    if candidate.get("object_type") == "skill":
        spec = candidate.get("skill_spec") or {}
        fields = (spec.get("input_schema") or {}).get("fields") or []
        required_type = {"single": "encounter", "table": "file", "document": "file", "question": "text"}.get(ch["object"])
        if needs_runtime_input and not any(f.get("type") == required_type and f.get("required") for f in fields):
            errors.append("brief_input_not_connected")
        kind = ((spec.get("output_schema") or {}).get("result_contract") or {}).get("kind")
        if kind != {"report": "patient_record_report"}.get(ch["result"], ch["result"]):
            errors.append("brief_result_not_connected")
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
    if ch["source"] == "bound":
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
