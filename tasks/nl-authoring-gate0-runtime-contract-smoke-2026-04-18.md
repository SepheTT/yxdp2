# Gate 0 / G0-T2 — Runtime Contract Smoke 备忘（2026-04-18, 2026-04-19 修订）

> 本备忘服务于 `nl-clinical-method-authoring-v1-execution-backlog-2026-04-17.md` 的 `[G0-T2]` 任务。
>
> 2026-04-19 修订后的 G0-T2 要求：**真跑 smoke + 4 条签收项**，而不是原来的"写设计备忘"。
>
> 配套脚本：`scripts/gate0_nl_authoring_smoke.py`

---

## 1. 目标

证明 NL authoring v1 薄链路在**现有代码和 DB schema 事实上能咬合**。四条签收项全过 → PR1-T4/T5 可开工；任一失败 → 暂停 PR1-T4/T5（但 T1/T2/T3 可以继续）。

---

## 2. 签收项（4 条必须同时过，2026-04-19 修订）

| # | 检查 | 过关标准 |
|---|---|---|
| ① | draft dry-run 能跑 | `review_runs` 表可以落 `is_published=0` version 对应的 run，且 `run_purpose='authoring_dryrun'` + `status='completed'` |
| ② | publish readiness 替代 sandbox gate | `resolve_publish_readiness()` 对 **NL-authored draft** 返回 `kind='dryrun_required', approved=True`；对 **manual draft 无 sandbox** 返回 `approved=False`（负例回归）；对 **manual draft + `sandbox_runs.passed=1`** 返回 `approved=True` + `source_run_id` 匹配（正例回归，2026-04-19 补洞）|
| ③ | `run_purpose` 默认过滤生效 | 过滤到 `production_review` 的视图不含 authoring_dryrun run；底表 `review_runs` 仍可查到全部（`skill_runs_view` 重建在 PR3-T2）|
| ④ | run_purpose 可分类区分 draft vs production（代理信号）| dry-run 对应 row 的 `review_runs.run_purpose='authoring_dryrun'`；production run 对应 row 的 `run_purpose='production_review'`；两者显式不同 |

### 关于签收项 ④（2026-04-19 修订说明）

**为什么不再塞 `method_hash_stable` 到 audit_runs**：原方案打算写到 `audit_runs.trace_json` 字段里，但核实后发现：

- `audit_runs` 表**没有 `trace_json` 列**，真实列名是 `retrieval_trace_json`（`database_pg.py:694`）
- `retrieval_trace_json` 语义上是 retrieval 阶段的 trace，不该由它承担 "method 状态标记"
- 临时往 `retrieval_trace_json` 塞 `method_hash_stable` 会扩大语义 leak，不是干净的设计

**Gate 0 smoke 的等价代理信号**：`review_runs.run_purpose='authoring_dryrun'` 在定义上就对应"draft 阶段的 run"，`run_purpose='production_review'` 对应"稳定 method 的 run"——两者可区分即等价证明"draft/production run 可被分类"。

**这不是最终审计字段设计**：v1 smoke 用这个代理信号完成 Gate 0；真正的 `audit_runs.method_hash_stable` / `is_draft_audit` 字段级设计推迟到 **ADR-14**（Platform findings 证据外显）/ **PR3**（观测与告警）范围，届时再决定是新增 `audit_runs` 列还是复用 `run_purpose` 作为唯一分类源。

**不用本 smoke 阶段决定这个**。

---

## 3. Smoke 的边界（明确不做什么）

- **不跑完整 LangGraph**：那依赖 LLM mock + 整条 review workflow，smoke 阶段太重
- **不实现 Normalizer API**（intent_parse / ir_generator 完整版在 PR1-T2 做）
- **不调 `publish_version()` 真函数**：因为 PR1-T5 才会把 sandbox gate 换成 `resolve_publish_readiness()` 调用点；smoke 阶段 `resolve_publish_readiness` 是内联在脚本里的预览版
- **不建 `production_skill_runs_view`**：那是 PR3-T2 的事（要重建 `skill_runs_view` 加 run_purpose 列，工作量独立）；smoke 用独立视图 `production_review_runs_smoke` 验证过滤逻辑

Smoke 是**契约级验证**，不是集成测试替身。

---

## 4. 执行命令

```bash
# 加字段 + 跑断言（推荐首次运行方式）
python3 scripts/gate0_nl_authoring_smoke.py --apply

# 仅执行 DDL
python3 scripts/gate0_nl_authoring_smoke.py --ddl-only

# 仅断言（假设 DDL 已在）
python3 scripts/gate0_nl_authoring_smoke.py --assert-only

# 干跑 DDL（打印不执行）
python3 scripts/gate0_nl_authoring_smoke.py --ddl-dry

# 清理 smoke 造的测试数据
python3 scripts/gate0_nl_authoring_smoke.py --teardown
```

退出码：`0` = 全过；`1` = 至少一项失败或 DDL 异常；`2` = 参数错误。

---

## 5. 执行前检查（2026-04-19 修订）

脚本现在带 **preflight schema guard**，在任何写入/DDL 动作前检查必要列存在，缺列 fail fast（exit 1），不会留下"DDL 改了但 fixture 没跑完"半状态。

Preflight 覆盖的表和必要列（对齐 `database_pg.py` 真实 schema 核实）：

| 表 | 必要列（脚本实际使用的） |
|---|---|
| `skills` | skill_id / skill_name / status / created_at / updated_at / updated_by / owner_user_id / visibility_scope / skill_scope / execution_profile / domain_engine / applicable_review_type |
| `skill_versions` | 基础列 + **PR1-T1 新字段**：authoring_source / source_type / method_source_doc_id / source_doc_ids_json / method_version / method_compile_hash / last_dryrun_run_id / dryrun_approved_at |
| `review_cases` | case_id / case_name / patient_id_masked / created_at |
| `review_runs` | run_id / case_id / review_types_json / runner_scope / status / created_at / primary_skill_id / owner_user_id / visibility_scope |
| `audit_runs` | audit_id / run_id / created_at / skill_version_bundle_json / kb_snapshot_id（NOT NULL）/ model_name（NOT NULL）/ retrieval_trace_json |
| `sandbox_runs` | sandbox_run_id / skill_version_id / run_mode / passed / response_json / created_at |
| `general_runs` | run_id（其他列不使用） |

**`run_purpose` 不在 preflight 检查里**（脚本的 DDL 会自己 ALTER 加）。

**前置 prerequisites**：
1. **Postgres 可连**：脚本走 `app.core.database.get_conn()`，依赖 `.env` / `backend/.env` 里的 `PG_DSN`
2. **PR1-T1 DDL 已落地**：`skill_versions` 的 8 个 NL authoring 新字段必须存在，否则 preflight 会失败
3. **现有表 migration 已到位**：`review_runs.owner_user_id` / `visibility_scope` / `review_cases.owner_user_id` 这些是后期 migration 加的（`database_pg.py:1423-1425`），必须确认已跑

如果 preflight 报缺列，先跑对应 migration 再重试 smoke。

`--ddl-dry` 会**先跑 preflight**（不通过直接 exit），通过后打印完整 DDL 不执行，可以一次性确认 schema 和即将执行的 ALTER TABLE 都对齐。

---

## 6. 失败排查顺序（2026-04-19 修订）

### Preflight 失败

- 逐条看 stderr 输出的 `{table}.{column}` 缺失列表
- 最常见的原因：PR1-T1 DDL 还没落地 → `skill_versions` 的 8 个 authoring 新字段缺失
- 次常见：现有 migration 未跑 → `review_runs.owner_user_id` / `review_cases.owner_user_id` 缺（对应 `database_pg.py:1423-1425`）
- 极少见但要排查：表名错了 / 连的 DB 不对（schema != 'public'）

### ① 失败

- 检查 `review_runs` 是否有 `run_purpose` 列（`SELECT column_name FROM information_schema.columns WHERE table_name='review_runs' AND column_name='run_purpose'`）
- DDL 是否被 commit（脚本 `apply_ddl` 末尾有 `conn.commit()`）
- 当前 DB 用户对 `review_runs` 是否有 ALTER 权限

### ② 失败

- **② NL path 正例失败**（dryrun_required + approved=True）→ 检查 `skill_versions` 的 `last_dryrun_run_id / dryrun_approved_at` 是否写入；检查 resolver 的"run_purpose 不变式"逻辑（`review_runs.run_purpose='authoring_dryrun'`）
- **②-b manual path 负例失败**（应 approved=False 却 True）→ 说明 resolver 对非 NL path 漏 sandbox 检查；这是**最危险**的失败，会把现有所有 publish 打穿
- **②-c manual path 正例失败**（应 approved=True 却 False）→ 说明 resolver 读 `sandbox_runs` 的列名错（检查是不是还在用不存在的 `run_id` 而不是 `sandbox_run_id`），或 WHERE `skill_version_id` 匹配失败

### ③ 失败

- `production_review_runs_smoke` view 创建失败 → 检查 DDL 错误
- view 返回了 dry-run → `run_purpose` 字段未正确写入 dry-run 对应行（检查 INSERT 是否显式传了 `'authoring_dryrun'`）
- 底表查不到 → fixture 阶段 INSERT 失败（通常是 NOT NULL 列没填或 FK 违反）

### ④ 失败

- dryrun_run 对应 row 的 `run_purpose != 'authoring_dryrun'` → INSERT 时没显式设置或被 DEFAULT 覆盖
- production_run 对应 row 的 `run_purpose != 'production_review'` → 同上
- 两者相同 → 写入代码路径错误，fixture 一致使用了同一个值

---

## 7. 执行结果（填写区）

**首次执行**：

```
日期：________
执行人：________
命令：__________
结果：________（✓ / ✗）

未过项：__________
原因 / 修复：__________
```

**复测（如有）**：

```
日期：________
结果：________
```

---

## 8. 签收

**G0-T2 通过条件**：4 条签收项同时 ✓，且二次执行同样通过（幂等）。

**签收人**：
- 后端 owner：________（日期）
- 质控办 / 产品：________（日期）

签收后 → PR1-T4 + PR1-T4a + PR1-T4b + PR1-T5 + PR2-T3 可以开工。

---

## 9. 与 PR1-T5 真实实现的关系

本 smoke 里内联的 `resolve_publish_readiness()` 是**预览版**。PR1-T5 实施时：

1. 把 `resolve_publish_readiness` 搬到 `backend/app/services/skill_normalizer/publish_readiness.py`
2. 在 `backend/app/services/skill_service.py:2242-2292` 替换原 sandbox gate 代码段为调 `resolve_publish_readiness()`
3. 回归：现有 `manual` / `imported` / workflow / general skill 的 publish 测试必须全绿（smoke 里 ②-b 已验过最小回归）

本 smoke 里**独立创建**的 `production_review_runs_smoke` view 是临时的，PR3-T2 会重建 `skill_runs_view`（两个 UNION 分支都 SELECT `run_purpose`）并建正式的 `production_skill_runs_view`。smoke view 在 teardown 里会被 drop。

---

## 10. 依赖 Gate 0 的下游任务

| 任务 | 依赖 G0-T2 通过 |
|---|---|
| PR1-T4（API: preview/revise + gate） | 是 |
| PR1-T4a（resolver + view） | 是 |
| PR1-T4b（去 draft fallback） | 是 |
| PR1-T5（publish API + hash + KB binding 物化 + 并发锁） | 是 |
| PR2-T3（DryRunPanel） | 是（间接，依赖 PR1-T4 的 dryrun 端点） |
| PR1-T1（DDL）/ T2（模块骨架）/ T3（pipeline）| **否**，可与 Gate 0 并行 |
| PR3-T1（fixture）/ T2a（持久化核实）| **否**，可提前启动 |

签收前 T4/T5 系列**不得开工**；签收后各 PR 按 backlog 依赖图并行推进。
