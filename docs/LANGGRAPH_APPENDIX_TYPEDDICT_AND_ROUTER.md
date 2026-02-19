# LangGraph 附录：State TypedDict + Router Pseudo-code（MVP）

更新时间：2026-02-19
适配主文档：`LANGGRAPH_NODE_SPEC.md`

---

## 1) State TypedDict（Python 草案）

```python
from typing import TypedDict, List, Dict, Any, Optional, Literal

RunStatus = Literal["queued", "running", "success", "failed", "blocked"]
FindingType = Literal["reasonable", "unreasonable", "to_verify", "insufficient_info"]


class InputPayload(TypedDict, total=False):
    run_id: str
    case_id: str
    review_types: List[str]  # stroke/pneumonia/ppi/antibiotic
    file_ids: List[str]
    runtime_options: Dict[str, Any]


class PatientFacts(TypedDict, total=False):
    diagnoses: List[str]
    medications: List[Dict[str, Any]]
    labs: List[Dict[str, Any]]
    allergies: List[str]
    comorbidities: List[str]
    missing_fields: List[str]


class SkillContext(TypedDict, total=False):
    skill_id: str
    skill_version_id: str
    compiled_dsl: Dict[str, Any]
    validation_result: str


class Evidence(TypedDict, total=False):
    evidence_id: str
    doc_id: str
    doc_title: str
    doc_version: str
    page_no: int
    paragraph_id: str
    quote_text: str
    retrieval_score: float


class Finding(TypedDict, total=False):
    finding_id: str
    finding_type: FindingType
    risk_level: Literal["high", "medium", "low"]
    trigger_conditions: List[str]
    reasoning_path: str
    recommendation: str
    evidence: List[Evidence]
    blocked: bool


class AuditPayload(TypedDict, total=False):
    skill_version_bundle: List[str]
    kb_snapshot_id: str
    model_name: str
    model_version: str
    prompt_hash: str
    retrieval_trace_id: str
    final_report_hash: str
    evidence_link_rate: float
    insufficient_judgement_count: int


class GraphState(TypedDict, total=False):
    input: InputPayload
    status: RunStatus

    # artifacts
    parsed_docs: List[Dict[str, Any]]
    chunks_indexed: bool

    # business core
    patient_facts: PatientFacts
    skill: SkillContext
    findings: List[Finding]

    # outputs
    report: Dict[str, Any]

    # control
    flags: Dict[str, bool]  # e.g. {"insufficient_info": True, "blocked": False}
    errors: List[Dict[str, str]]
    metrics: Dict[str, Any]

    # audit
    audit: AuditPayload
```

---

## 2) Router Pseudo-code（核心路由逻辑）

```python
def router_after_extract_facts(state: GraphState) -> str:
    if has_fatal_error(state):
        return "audit_persist"
    if is_missing_critical_facts(state):
        state.setdefault("flags", {})["insufficient_info"] = True
    return "load_skill_version"


def router_after_rule_engine(state: GraphState) -> str:
    if has_fatal_error(state):
        return "audit_persist"
    if not state.get("findings"):
        # 没有命中规则也允许继续生成“未发现明显问题/信息不足”报告
        return "generate_report"
    return "retrieve_evidence"


def router_after_bind_evidence(state: GraphState) -> str:
    if has_fatal_error(state):
        return "audit_persist"

    blocked = False
    for f in state.get("findings", []):
        if f.get("finding_type") != "insufficient_info":
            ev = f.get("evidence", [])
            if len(ev) == 0:
                f["blocked"] = True
                blocked = True

    state.setdefault("flags", {})["blocked"] = blocked
    return "generate_report"


def router_after_generate_report(state: GraphState) -> str:
    return "audit_persist"


def router_after_audit(state: GraphState) -> str:
    return "finalize_run"


def finalize_status(state: GraphState) -> GraphState:
    if has_fatal_error(state):
        state["status"] = "failed"
        return state

    if state.get("flags", {}).get("blocked", False):
        state["status"] = "blocked"
        return state

    state["status"] = "success"
    return state
```

---

## 3) Node Registration Skeleton（LangGraph 伪代码）

```python
workflow = StateGraph(GraphState)

workflow.add_node("ingest_case", ingest_case)
workflow.add_node("parse_pdf", parse_pdf)
workflow.add_node("chunk_and_index", chunk_and_index)
workflow.add_node("extract_patient_facts", extract_patient_facts)
workflow.add_node("load_skill_version", load_skill_version)
workflow.add_node("run_rule_engine", run_rule_engine)
workflow.add_node("retrieve_evidence", retrieve_evidence)
workflow.add_node("bind_evidence", bind_evidence)
workflow.add_node("generate_report", generate_report)
workflow.add_node("audit_persist", audit_persist)
workflow.add_node("finalize_run", finalize_run)

workflow.set_entry_point("ingest_case")
workflow.add_edge("ingest_case", "parse_pdf")
workflow.add_edge("parse_pdf", "chunk_and_index")
workflow.add_edge("chunk_and_index", "extract_patient_facts")

workflow.add_conditional_edges(
    "extract_patient_facts",
    router_after_extract_facts,
    {
        "load_skill_version": "load_skill_version",
        "audit_persist": "audit_persist"
    }
)

workflow.add_edge("load_skill_version", "run_rule_engine")

workflow.add_conditional_edges(
    "run_rule_engine",
    router_after_rule_engine,
    {
        "retrieve_evidence": "retrieve_evidence",
        "generate_report": "generate_report",
        "audit_persist": "audit_persist"
    }
)

workflow.add_edge("retrieve_evidence", "bind_evidence")

workflow.add_conditional_edges(
    "bind_evidence",
    router_after_bind_evidence,
    {
        "generate_report": "generate_report",
        "audit_persist": "audit_persist"
    }
)

workflow.add_conditional_edges(
    "generate_report",
    router_after_generate_report,
    {"audit_persist": "audit_persist"}
)

workflow.add_conditional_edges(
    "audit_persist",
    router_after_audit,
    {"finalize_run": "finalize_run"}
)

workflow.set_finish_point("finalize_run")
```

---

## 4) MVP 默认参数建议（与主规范一致）

- `temperature`: 0.1（规则/审计任务）
- `top_p`: 0.9
- `max_tokens`: 2000（报告生成可放宽到 3000）
- 检索 `top_k`: 30（召回）
- rerank `top_n`: 8（证据候选）
- 最小证据阈值 `min_score`: 0.35（按数据再调）
- 节点重试：
  - OCR/解析：2 次
  - 检索：2 次
  - LLM结构化输出：1 次
- 单节点超时：
  - parse_pdf: 180s
  - chunk_and_index: 180s
  - retrieve_evidence: 60s
  - 其余：30~60s

---

## 5) 实施提示

- 把 `has_fatal_error`, `is_missing_critical_facts` 做成公共 guard util。
- `blocked` 与 `insufficient_info` 要区分：
  - `insufficient_info`：信息不足，允许成功结束
  - `blocked`：存在无证据结论，不允许标记 success
- `audit_persist` 建议无论成败都执行（finally 语义）。
