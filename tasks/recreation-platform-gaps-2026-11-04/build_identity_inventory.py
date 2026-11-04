"""只扫描本工作区源代码；记录切片字段的直接引用及身份确认的间接调用。"""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
FIELDS = re.compile(r'parse_run_id|projection_id|projection_hash')
FILE_OWNERS = {'document_file_identity_service.py', 'document_identity_service.py',
    'document_identity_extractor.py', 'document_source_version_service.py', 'library_file_service.py', 'label_catalog.py'}


def decision(path):
    name = path.name
    if name in FILE_OWNERS:
        return 'F+L', '确认/产品选择按文件身份；抽取缓存和片段锚点仍按精确切片。本次修复，旧 JSON 只读兼容。'
    if name == 'skill_reference_scope_service.py':
        return 'F', '#1287 已按文件身份；旧摘要用同文件历史切片核验。保留。'
    if name == 'label_sections.py':
        return 'F+L', '冻结确认按文件和确认内容核验；章节按当前切片重定位并核对锚点。无可读章节显式报缺口。'
    if name == 'general_authoring_service.py':
        return 'F+L', '准备时核验确认卡/版本状态及当前章节可读性；不生成新确认。'
    if name in {'agent_authoring_revision_service.py', 'authoring_form_compile_service.py'}:
        return 'O', '候选/表单内容摘要或间接准备调用；同名 projection_hash 不是 KB 文件身份。'
    if name in {'content_deployment_service.py', 'content_release_service.py'}:
        return 'F+D', '发布的原文件校验走文件摘要/资料 scope；active_parse 是检索探针审计。派生内容的 content_projection_hash 是包内容摘要，必须保留。'
    if name == 'general_workflow_v2_service.py':
        return 'D', '已发布 workflow 的 knowledge_scopes 冻结的是经试跑的知识内容版本；重解析显式 workflow_knowledge_version_drift，需重新验证发布。不是人工资料身份确认。保留。'
    if name == 'general_workflow_runtime.py':
        return 'L', '子运行引用重铸：检查精确切片及 chunk，再交给父运行。不可因同文件放行失配引用。保留。'
    if name == 'decision_trial_authoring_service.py':
        return 'D', '试跑条件/对照实验快照；切片影响实际交付内容与比较可比性。保留。'
    if name == 'kb_fast_answer_service.py':
        return 'C', '答案缓存含候选片段/已交付引文/权限指纹；切片变化必须重新检索生成，不能沿用旧片段。保留。'
    if name == 'evidence_tokens.py':
        return 'L', '证据令牌绑定宿主回执、文字范围与摘要；通过 registry 间接携带切片，不是文件授权。保留。'
    if path.parts[0] == 'scripts':
        return 'O', '运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。'
    if path.parts[0] == 'frontend':
        return 'L/O', '展示、原文请求定位或派生审阅状态；不能把新切片的旧选区当已核对。保留；无文件授权判断。'
    if name.startswith('patient_record_') or name in {'per_check_packet_record_context.py','bound_record_reader.py','terminology_collection.py'}:
        return 'L/D', '病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。'
    if any(part in path.parts for part in ('retrieval','core','schemas','external')) or name in {'kb_worker.py','kb_service.py','trigraph_orchestrator.py'}:
        return 'L/O', '检索物理版本、数据结构或索引/任务审计；用于隔离不同切片内容，不是文件身份确认。保留。'
    if name.startswith('document_distillation') or name in {'document_target_result_service.py','document_target_merge_service.py','document_targeted_derivation_service.py','document_knowledge_availability_service.py'}:
        return 'D', '蒸馏/派生结论、覆盖台账、表格资产、发布或重绑的精确输入；内容变动需重新定位/验证，不能自动沿用派生审阅。保留。'
    if name in {'document_ingest_contract.py','canonical_ingest_service.py','document_parse_orchestrator_service.py','document_ingest_request_service.py','document_ir_repository_service.py','document_retrieval_projection_repository_service.py'}:
        return 'C/O', '解析/投影产物身份、任务去重、激活 CAS；构建输入与输出确实随解析策略变化。保留。'
    return 'L/D', '来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。'


rows = []
indirect = FILE_OWNERS | {'general_authoring_service.py','content_release_service.py','evidence_tokens.py','authoring_form_compile_service.py'}
for base in ('backend/app','frontend/src','scripts'):
    for path in (ROOT/base).rglob('*'):
        if not path.is_file() or path.suffix not in {'.py','.ts','.tsx'} or 'node_modules' in path.parts or '.test.' in path.name:
            continue
        rel = path.relative_to(ROOT)
        hits = [dict(line=i, text=line.strip()) for i,line in enumerate(path.read_text().splitlines(),1)
            if FIELDS.search(line) or (path.name in indirect and re.search(r'source_snapshot|snapshot\(|identity|_resolve_resources|registry',line))]
        if hits:
            kind, reason = decision(rel)
            rows.append(dict(file=str(rel), category=kind, judgement=reason, references=hits))
rows.sort(key=lambda row: row['file'])
(OUT/'projection-reference-inventory.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n')
lines = ['# 切片字段全平台清单', '',
    '范围：backend/app、frontend/src、scripts 的 Python/TypeScript 生产代码；附身份确认/证据令牌/内容发布的间接调用。未读取环境文件、其他工作区或秘密。', '',
    'F=文件身份；L=原文/片段定位；D=派生内容/已验证快照；C=内容缓存/构建缓存；O=操作审计/展示。组合表示同一文件存在多种用途，不能一刀切删除字段。', '',
    f'共 {len(rows)} 个文件、{sum(len(r["references"]) for r in rows)} 处直接或指定间接引用。每处行号和原语句见 JSON。以下逐文件给出判断。', '',
    '| 文件（首处锚点） | 判断 | 处理理由 |', '|---|---|---|']
for row in rows:
    lines.append(f'| `{row["file"]}:{row["references"][0]["line"]}` | {row["category"]} | {row["judgement"]} |')
(OUT/'IDENTITY_AUDIT.md').write_text('\n'.join(lines)+'\n')
print(f'{len(rows)} files, {sum(len(row["references"]) for row in rows)} references')
