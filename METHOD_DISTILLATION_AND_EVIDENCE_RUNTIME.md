# Method Distillation & Evidence-Constrained Runtime

**Version:** 1.0 (2026-02-20)
**Status:** Canonical Reference (Overrides conflicting terminology in older docs)

## 1. Core Philosophy: Enhanced, Not Replaced

The original architecture remains valid as the execution substrate. However, we are upgrading the **cognitive model** from a simple "Skill-based" approach to a more rigorous **"Method Distillation + Evidence-constrained"** paradigm.

- **Old View:** Users configure "Skills" (rules/prompts) manually.
- **New View:** The system "distills" expert methods from uploaded guidelines/documents (Method Studio) and enforces them during runtime execution (Evidence-constrained Inference).

This ensures that the AI doesn't just "chat" but follows a verifiable, expert-derived clinical logic path.

## 2. The Three-Layer Cognitive Model

We introduce a distinct separation of concerns:

1.  **Thinking Layer (Method Track):**
    - *Responsibility:* Determines *what* to do based on the distilled expert method.
    - *Input:* Clinical context + Distilled Method (the "Recipe").
    - *Output:* A structured plan or next-step decision (e.g., "Check Contraindications for Drug X").

2.  **Execution Layer (Runtime):**
    - *Responsibility:* The LangGraph engine that orchestrates tool calls and state management.
    - *Action:* Executes the plan from the Thinking Layer.

3.  **Evidence Layer (Evidence Track):**
    - *Responsibility:* Validates every decision against retrieved evidence.
    - *Constraint:* The AI cannot hallucinate a fact; it must cite a specific chunk from the vector store or structured DB.
    - *Output:* Verified citations linked to decisions.

## 3. Architecture Upgrade: Method Studio vs. Runtime

### Method Studio (The "Build" Phase)
*Formerly "Skill Studio" but with enhanced scope.*

- **Primary Input:** Raw documents (Guidelines, Expert Consensus, Hospital Protocols).
- **Process (Distillation):**
    1.  **Upload:** User uploads a PDF/Doc.
    2.  **Parse & Chunk:** System breaks it down.
    3.  **Distill:** LLM extracts "Methods" (logic flows, decision trees) from the text.
    4.  **Review:** Expert pharmacist reviews and approves the distilled logic.
    5.  **Compile:** The approved logic is compiled into a `Method Bundle` (prompts + graph config).
- **Artifact:** A strictly versioned `Method Bundle` identified by a `method_compile_hash`.

### Runtime (The "Run" Phase)
*The LangGraph Execution Engine.*

- **Dual-Track Execution:**
    - **Track A (Method):** "According to [Method V1.2], step 1 is to verify patient age."
    - **Track B (Evidence):** "Searching KB for [Drug X age limits]... Found ref [DocID: 123]."
- **Binding:** The runtime loads a specific `Method Bundle` at the start of a session.

## 4. Audit & Compliance Fields

To support this rigorous approach, the following fields are mandatory in audit logs and trace data:

| Field | Type | Description |
| :--- | :--- | :--- |
| `method_version` | String | Semantic version of the method being executed (e.g., "v1.2.0"). |
| `method_source_doc_id` | UUID | ID of the original uploaded document the method was distilled from. |
| `method_compile_hash` | Hash | SHA-256 of the compiled prompt/logic bundle to ensure reproducibility. |
| `evidence_citations` | Array | List of `{doc_id, chunk_id, score}` used to support the final output. |

## 5. Success Metrics

We measure success not just by "correctness" but by adherence to the method:

1.  **Thinking Consistency:** Does the AI follow the distilled flowchart 100% of the time?
2.  **Evidence Sufficiency:** What % of claims in the final report are backed by high-confidence citations?
3.  **Expert Agreement:** Does the AI's output match the decision a human expert would make using the *same* method document?

## 6. Relationship to Existing Documentation

- **BASELINE.md / PHASE1_...:** These define the project skeleton. They are still valid.
- **LANGGRAPH:** The nodes described there (Router, Tools) are the *machinery*. This document describes the *fuel*.
- **UI:** "Skill Studio" screens should be mentally mapped to "Method Studio" workflows.

## 7. Phase 2 Knowledge Base Strategy (Alignment)

To ensure stability and auditability during evolution:

1.  **Phase 1 Remains Source of Truth:** The original Postgres+Qdrant setup stores the master data and audit logs. All writes go here first.
2.  **Phase 2A (QMD) is a Mirror:** QMD acts as a read-only retrieval enhancement layer. It syncs from Phase 1 but does not replace it. Queries can be A/B tested.
3.  **Phase 2B (OpenViking) is Governance:** It manages the metadata/context layer on top, organizing assets without swallowing the raw data storage.
4.  **Risk Control:** No migration of the primary KB unless strictly necessary. Rollback paths must always be open.

## 7. Phase 2 知识库处理策略补充 (2026-02-20)

在 Method Distillation 和 Evidence-Constrained Runtime 的架构中，知识库（Knowledge Base）的演进必须遵循以下原则，以确保数据的一致性与可回滚性：

1.  **Phase 1 知识库（Source of Truth）:**
    -   Method 和 Runtime 所依赖的基础文档、切片（chunks）及元数据，必须**以 Phase 1 建立的基础设施（PostgreSQL + Qdrant）为主数据源和审计主链**。
    -   所有的 Method Distillation 结果（Compiled Bundles）及运行时产生的证据链（Evidence Trace），必须回写并存储于此主库中。

2.  **Phase 2A (QMD) - 检索增强镜像层:**
    -   **定位:** QMD 仅作为**检索能力的增强层**（例如更快的向量召回、更精准的语义匹配）。
    -   **机制:** 它通过**异步同步** Phase 1 的数据来构建索引，**不替换**原始存储。
    -   **一致性:** Runtime 在 QMD 中检索到的任何 `chunk_id`，必须能直接映射回 Phase 1 主库中的原始记录，以确保审计的连贯性。

3.  **Phase 2B (OpenViking) - 资产治理层:**
    -   **定位:** OpenViking 负责管理 Method 的版本、分类、权限等**资产属性**。
    -   **边界:** 它引用 Phase 1 主库中的内容，**不强制吞并**或迁移原始知识数据。
    -   **价值:** 提供更高级的“视图”来组织复杂的 Method 和 Evidence，而非作为底层数据仓库。

4.  **演进与回滚:**
    -   **最小风险:** 除非遇到无法解决的性能瓶颈或治理需求，否则**不轻易迁移**主数据存储。
    -   **可回滚:** 系统的设计应允许在 Phase 2 组件失效时，Runtime 能够无缝降级回 Phase 1 的检索机制，保证业务连续性。

## 8. Target Agent Control Plane (Designing, Not Implemented)

This section records a gated target architecture; it does not change the
current system description in Sections 1-7. Today, LangGraph remains the
execution engine for the existing clinical workflow and the current Python
services remain authoritative.

If the Pi Harness feasibility spike and subsequent implementation gates pass,
the architecture will separate generic Agent mechanics from governed domain
effects:

| Target owner | Planned responsibility |
| :--- | :--- |
| Controlled Pi fork + loopback Node runtime | Generic Agent loop, durable Session/Harness state, queues, abort/resume, and event projection |
| yxdp2 PostgreSQL Harness backend | Product durable Agent state through the target `Storage/SessionRepo` contract; not Pi JSONL/SQLite |
| Python Model Gateway | Exact registry route, qualification, provider credentials, per-attempt audit, and model-policy enforcement |
| Python Tool/Domain Gateway | CapabilityGrant checks, tool schemas, ACL/resource scope, idempotency, business transactions, ToolReceipt, and outbox |
| Python Completion Verifier | Evidence and business-fact verification before a Run may be marked successful |
| Clinical LangGraph jobs | Deterministic, evidence-constrained clinical domain workflows invoked as governed jobs, not replaced by a generic Agent claim |

Pi Server and Pi Protocol are not planned product interfaces, and Pi storage is
not planned as the product source of truth. A model or Node process cannot
authorize its own effect or completion. Phase 0 provides only versioned JSON
Schemas, cross-language canonicalization tests, a controlled-fork baseline, and
a disabled health skeleton. Product integration, PostgreSQL Session storage,
medical workflow invocation, and runtime switching require later explicit
gates and authorization.
