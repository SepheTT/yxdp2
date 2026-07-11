# CLAUDE.md / AGENTS.md 入口事实纠错计划

- 日期: 2026-07-11
- 状态: 已确认事实错误,待独立评审与实施
- 边界: 独立于 skill authoring PR-A;只纠正入口文档中的现状描述,不改生产代码、runtime、数据库或平台定位

## 1. 为什么必须单独处理

`CLAUDE.md` 与 `AGENTS.md` 是强模型进入仓库时的高优先级事实入口。当前两处相同文案把局部实现概括成全平台不变量,会直接诱导后续 authoring 错选 evidence gate 或虚构统一审计契约。该问题已经由现场代码证实,不应继续作为“有价值再做”的可选项,但也不应夹带进最小 authoring 协议 PR。

## 2. 已确认的两处错误

### 2.1 Evidence constraint 被写成全平台统一机制

当前文案:

```text
Evidence constraint: Non-insufficient_info findings without evidence -> status=blocked.
Enforced in apply_guardrails and bind_evidence.
```

问题:

- `bind_evidence` 的实际检查来自 `backend/app/qc_verifier/rule_gate.py:check_evidence_integrity`,属于 case-review 图执行路径;
- default-agent/tool-runtime 文本输出另有 `backend/app/services/tool_runtime/kb_citation_audit.py:audit_kb_citations`;
- 结构化结果另有 `backend/app/services/tool_runtime/evidence_contract.py:validate_result_json_evidence_contract_content`;
- Evidence Token 绑定由 `backend/app/services/tool_runtime/evidence_tokens.py:EvidenceTokenLedger` 承担;
- 因此不能把 `apply_guardrails` / `bind_evidence` 描述成所有 runtime 的统一执行点。

建议替换语义:

```text
Evidence enforcement is runtime-specific. Case-review findings use the graph evidence binding/validation path;
tool-runtime text citations, structured evidence contracts, and Evidence Tokens have separate validators.
When changing a skill, identify and verify the selected runtime's actual evidence mechanism and failure semantics.
```

### 2.2 四个字段被写成 every workflow run 的统一必填项

当前文案:

```text
Audit fields required on every workflow run:
method_version, method_source_doc_id, method_compile_hash, retrieval_trace
```

问题:

- `method_version`、`method_source_doc_id`、`method_compile_hash` 主要存在于 skill version、package、publish gate 及部分运行元数据中,并非所有执行轨共享的单一 run-level 四元组;
- `retrieval_trace` 通过具体 runtime 的审计持久化路径进入 `audit_runs.retrieval_trace_json`;
- `backend/app/skills_runtime/pipeline_contracts.py` 将 `audit_persist_failed` 定义为相关路径的系统失败,但这不能推出所有 workflow run 都必须同时拥有上述四字段;
- default-agent 等路径具有自己的 method/audit 元数据形态。

建议替换语义:

```text
Audit metadata is runtime- and lifecycle-specific. Verify the selected runtime's persisted run/audit fields,
and separately verify skill-version/package provenance and publish-gate requirements; do not assume one universal four-field run contract.
```

## 3. 实施范围

实施提交只包含:

- A `tasks/repo-entry-factual-corrections-plan-2026-07-11.md`(本决策记录);
- M `CLAUDE.md` 对应两条 Conventions;
- M `AGENTS.md` 对应两条 Conventions;
- M `backend/tests/unit/test_skill_authoring_docs.py`,在现有测试文件中增加入口事实守卫,防止旧的全平台绝对化文案回归。

不得修改:

- 任一 runtime、graph node、service、API、数据库表或迁移;
- skill authoring 协议与 L2 索引的实施范围;
- endpoint ledger;
- 具体 skill、历史 package 或测试 fixture;
- `AGENTS.md` 中本地栈、Colima、sentinel DB、日志目录和 Chart-QC validation 等运维安全说明。

## 4. 平台定位不在本纠错任务内

“Pharmacy Review MVP”是否仍应作为仓库顶层定位,属于产品/架构决策,不是上述两处事实错误的必然结论。实施本任务时只纠正已被代码证伪的 evidence/audit 描述;平台定位若要调整,另开讨论并在以下方案中明确选择:

1. 保持药学点评为当前产品定位;
2. 改为通用 skill/method 平台,药学点评作为垂直应用;
3. 分层表述平台内核与当前产品壳。

未经 Ryan 明确决策,不得顺手改写 Project Overview。

## 5. 验证与完成标准

1. 重新读取当前 `CLAUDE.md`、`AGENTS.md` 和上述 runtime owner,确认锚点未漂移;
2. 两个入口文件的替换语义一致,但保留各自原有专属内容;
3. `rg` 不再命中“Enforced in apply_guardrails and bind_evidence”及“required on every workflow run”的绝对化旧文案;
4. 新文案明确要求按所选 runtime 查询证据机制和审计字段;
5. 相关文档守卫测试通过;
6. diff 只包含本计划文件、两份入口文档与指定测试,不夹带 authoring PR-A 或生产代码修改。

## 6. 交付顺序

本计划先独立评审,确认后单独实施和提交,并必须先落到 skill authoring PR-A 的基线。两者保持独立 commit、独立 review 和独立 revert;回滚本纠错前必须先回滚依赖它的 PR-A。
