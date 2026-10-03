# 线 1：现场证据

调查日期：2026-10-03。仅查本 worktree 源码、本机只读 API、主库只读查询和用户指定的冻结试跑目录。没有运行 Skill、共享工具执行器或真实模型。下列数据库查询的连接均设置 `PGOPTIONS='-c default_transaction_read_only=on'`，逐次 `SHOW default_transaction_read_only` 返回 `on`，`current_database()` 返回 `pharmacy_review`。没有通过平台配置 loader 读取 `.env`。

## 1. Git 与调查边界

- cwd：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-catalog`。
- 分支：`docs/platform-capability-catalog`。
- HEAD：`e088604bcdc74efca48f5c3af062bc74de958b04`；基线 / merge-base：`3d685f57a251b15df40276a7648ef25c5c64c804`。
- HEAD 比基线多一次提交：`docs: decision N — unified capability catalog, shared blocks, prefetch-then-judge, card entry, old capability triage`。
- 开始时 `tasks/platform-capability/` 已有未跟踪文件；调查期间出现线 2 的 inventory 文件，均没有改动。目录未跟踪不等于里面全部属于本任务。
- 本轮新增文件仅本证据文件与 `line1-material-blocks-design.md`。生产代码、数据库、服务、分支与其他 worktree 不改。

## 2. 失败 run：逐次审计，而非摘要推断

只读 SQL（不读取患者正文、provider 地址、凭据或审计请求内容）：

```sql
SHOW default_transaction_read_only;
SELECT current_database();
SELECT run_id, status, run_purpose, duration_ms, error_text
FROM general_runs
WHERE run_id = 'ca152fb4-b239-498f-bb36-83f3a1153f9d';
SELECT count(*) AS attempts, count(prompt_tokens) AS usage_rows,
       min(prompt_tokens), max(prompt_tokens), sum(prompt_tokens),
       sum(completion_tokens), sum(elapsed_ms)
FROM llm_call_audit
WHERE run_id = 'ca152fb4-b239-498f-bb36-83f3a1153f9d';
SELECT row_number() OVER (ORDER BY created_at, audit_call_id) AS ordinal,
       task_name, model_name, retry_index,
       prompt_tokens, completion_tokens, elapsed_ms, status_code
FROM llm_call_audit
WHERE run_id = 'ca152fb4-b239-498f-bb36-83f3a1153f9d'
ORDER BY created_at, audit_call_id;
```

| 项目 | 当前查询结果 |
|---|---|
| 状态 / 用途 | failed / studio_eval |
| 运行耗时 | 308,142 ms |
| 错误 | `tool runtime exceeded max_steps (50)` |
| 模型调用 / 有 usage 的行 | 49 / 49 |
| 输入 token 最小 / 最大 / 累计 | 6,138 / 191,239 / 4,652,275 |
| 输出 token 累计 | 4,287 |
| 模型审计耗时合计 | 289,888 ms；不能当成服务端完整分阶段耗时 |
| 每条 task / model / retry / HTTP | patient_record_skill_run / qwen3.8-27b / 0 / 200 |

代表轮次输入 token：1=6,138；4=16,604；5=7,563；7=11,218；8=21,588；16=58,710；24=86,938；32=126,545；40=157,398；49=191,239。**前段有回落，不能称 49 轮严格线性上涨**；第 8 轮后持续上升，与完整工具历史追加的源码机制一致。审计没有保存完整 tool 名称/参数，因此本 run 每一步究竟读了什么仍为 `unverified`，不能借另一个 run 的还原填空。

历史工具还原的独立证据：`tasks/patient-record-platform/prompts/phase3-trial-run-issues.report.md` §3 描述旧 run 的概况、分类大返回和许多小区间原文读取；`prompts/phase3-tool-output-budget.report.md` 是单工具限量后的离线回放报告，明确方案 2 总历史上限尚未做。两者证明不同阶段，不能当成本 run 的完整轨迹。

## 3. 手工备材料试跑：体量与格式分开

用户指定文件：`/Users/ryan/.yxdp2/prp-phase3-gold/skill-trial-v2c/REVIEW-v2.md`。

| 项目 | 文件证据 |
|---|---|
| 输入 | 第 7–14 行：9 个医嘱/出院药品条目，96 个患者事实；投影 partial；内容离线 18,796 token，公开 ChatML 模板 18,813 token |
| 网关 usage / 耗时 | 第 41–44 行：两次均输入 18,183 token，31.531 / 30.394 秒，严格 JSON=true、旧评估契约=false |
| 旧评估器覆盖 | 第 46–51 行：顶层台账读成空，9 项全 missing；不能称台账已验收 |
| 原始输出形状 | 同目录 `off-1/output.json`、`off-2/output.json` 只读解析：均只有外壳 `contract_shape`；内层有 encounter_ref/fact_refs/gaps/issues/ledger/overall_summary；两次 issues=1、ledger=9，fact_refs=9 / 19 |

因此：旧评估器按错误顶层读取，解释了“0 个问题、0 行台账”；原始输出有分析与台账。这里只核对键与数量，没有新做临床评分。它支持“小输入可以约 30 秒完成一次判断”的可行性，**不证明当前生产 S3 契约通过**：试跑内层 `fact_refs` 等仍不同于当前 `facts[]` 宿主契约，且试跑说明未接正式 receipt/保存门。

## 4. 本机 API 与资产库存

仅 GET `http://127.0.0.1:8000`，读取响应并投影为目录摘要；不调用生成、Apply、试跑、发布或上传。API 返回状态不证明运行进程加载的提交 SHA，本机 API 与本 worktree 的精确版本一致性为 `unverified`。

| GET | HTTP | 摘要 |
|---|---:|---|
| `/api/v1/skills/runtime-capability-catalog` | 200 | schema=runtime_capability_catalog_v1；7 输入类型；6 病历工具 + search_skill_kb 均 available=true；仅前提可用性，不授予病历权限 |
| `/api/v1/general-authoring/workflow-v2/catalog` | 200 | 13 节点：start_input、document_extract、grounded_structure_extract、knowledge_retrieval、llm、template_transform、list_operator、skill、condition、merge、iteration、external_action、output；无 encounter 输入类型；50 项、并发 4、600 秒 |
| `/api/v1/general-authoring/external-operation-catalog` | 200 | connections=[]；不等于没有外部执行实现 |
| `/api/v1/skill-normalize/capabilities` | 200 | 23 项临床 pipeline capability |
| `/api/v1/skill-normalize/method-types` | 200 | 13 条 registry entry，存在相同 method_type 的变体，不能当作 13 个唯一类型 |
| `/api/v1/skill-platform/products` | 200 | 11 项现有产品定义；包含旧临床入口，未据此批准保留或迁移 |

资产只读 SQL：

```sql
SELECT count(*) FROM skills;
SELECT s.skill_id, s.skill_name, s.status, sv.skill_version_id,
       sv.runtime_adapter, sv.runtime_mode, sv.is_published
FROM skills s JOIN skill_versions sv USING (skill_id)
WHERE s.skill_name LIKE '%住院用药合理性点评%';
SELECT count(*) FROM skill_packages;
SELECT index_status, is_searchable, count(*) FROM kb_documents
GROUP BY index_status, is_searchable;
SELECT doc_id, doc_title, index_status, is_searchable FROM kb_documents
WHERE doc_id='3c5ba92b-8d35-4fab-a53c-bfec1e42d687';
SELECT binding_role, count(*) FROM skill_kb_bindings
WHERE skill_id='6e6b7db5-d17a-4aae-a90e-7b3dc72e8305'
GROUP BY binding_role;
SELECT status, count(*) FROM rule_assets GROUP BY status;
SELECT status, count(*) FROM managed_external_connections GROUP BY status;
```

结果：skills=3,817；skill_packages=31；KB=29，全部 success/searchable；上述抗菌药指导原则 ID/标题一致。开发包 Skill `6e6b7db5-d17a-4aae-a90e-7b3dc72e8305` / version `d18ae993-f91f-4b18-93ce-6e0478e7f4b7` 当前 draft、deep_agent、is_published=0，reference 绑定 13 项。rule_assets 的 102 项均为 published；没有逐项验证适用性或本场景消费。外部连接 1 项 inactive，与安全操作目录为空相符。

补充只读路由查询：

```sql
SELECT r.task_name, r.capability, m.model_name, m.status, p.status
FROM llm_task_routing r
JOIN llm_model_registry m USING (model_id)
JOIN llm_provider p USING (provider_id)
WHERE r.task_name IN ('patient_record_skill_run', 'general_capability_authoring_v1')
ORDER BY r.task_name;
```

两任务均 chat → qwen3.8-27b，模型/provider 状态均 enabled。没有查询 endpoint、密钥或解密配置；这是路由状态，不是本次模型调用。

文件库存：仓库有 `tasks/patient-record-platform/skills/inpatient-medication-review/skill.pkg.json`；有 `backend/app/chart_platform/method_packages/chart_qc_0603_v1/`，以及 `storage/skill-templates/bingli-zhikong-new/SKILL.md`、`backend/app/data/skill_templates/yibao_appeal/SKILL.md`。这里只证明文件存在，不证明新样板兼容或它们可继续使用。按决策 K/N-10，不借此启用旧 clinical/qc 路径。

## 5. 关键源码锚点

设计稿 §2 的源码表给出 owner、消费者和行号；行号基于上述 HEAD。新增的材料声明、预取执行器、总体量限制及补充资料回执均是设计，不属于这些现有能力。

**READY：本轮只读调查证据与设计输入。NOT READY：材料积木实现、性能与真实事实层验收。**
