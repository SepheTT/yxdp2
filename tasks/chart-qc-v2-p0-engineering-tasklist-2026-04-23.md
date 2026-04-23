# Chart QC V2 P0 工程任务单

> 生成日期：2026-04-23
> 修订日期：2026-04-23 —— 第二版，应用 P1 阻塞 4 条 + P2 改进 6 条
> 第三版微调（DDL 描述打磨）：P0-4.a / P0-4.b / P0-6.a 三处文本补齐，不改结构
> 第四版微调（qc_run_type 枚举精确化）：P0-6.a run_type 枚举与 chart-assets §2.1 H 对齐为 formal/content/cross/full/replay，删除开放性文案。
> 用途：基于已定稿架构文档，拆成可独立提交、可顺序执行的 P0 工程任务。
> 约束：**生产代码暂不改动架构行为；先搭骨架、落契约、补前置。**

---

## P0-1 文档错名对齐 + 8 个 flag 骨架

### P0-1.a
| 字段 | 内容 |
|---|---|
| task_id | `P0-1.a` |
| 任务名称 | `tasks/*.md` 错名与旧锚点总扫 |
| 背景 | 旧方案里流传的错名会诱导工程师按假锚点 grep 或新建同名文件，迁移稿已明确这些名字必须禁用。 |
| 对应迁移稿/设计稿章节 | 迁移稿 §1.1、§2.1、§2.2、§2.6、§4 步骤 1 |
| flag 控制 | `N/A` |
| 依赖 | 无 |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/tasks/chart-qc-v2-legacy-code-migration-2026-04-22.md` |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/tasks/formal-vs-content-qc-execution-2026-04-22.md`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/tasks/chart-assets-db-model-2026-04-22.md`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/tasks/finding-source-review-ui-2026-04-22.md`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/tasks/chart-qc-v2-foundation-redesign-2026-04-22.md` |
| 需要新增的文件 | 无 |
| 具体改动 | - 对 `tasks/*.md` 做错名 grep 扫描，保留“错名对齐表”里的历史说明，其余位置全部替换为真锚点。<br>- 统一把 `document_section_llm_enricher.py`、`_apply_single_enrichment`、`chat.py::_start_skill_run`、`skill_kind='chart_qc'` 等旧口径改成迁移稿 §1.1 真名。<br>- 明确写入“禁止按错名新建同名文件”的说明，不触碰 `backend/app/**`。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - `rg -n "document_section_llm_enricher|_apply_single_enrichment|chat\\.py::_start_skill_run|skill_kind='chart_qc'" tasks/` 仅允许命中“错名对齐/历史说明”段落。<br>- `rg -n "document_section_llm_enricher|_apply_single_enrichment|chat\\.py::_start_skill_run|skill_kind='chart_qc'" backend/app/` 为 0。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2 && rg -n "document_section_llm_enricher|_apply_single_enrichment|chat\\.py::_start_skill_run|skill_kind='chart_qc'" tasks/ backend/app/` |
| 回滚方式 | `git revert <commit>` |

### P0-1.b
| 字段 | 内容 |
|---|---|
| task_id | `P0-1.b` |
| 任务名称 | 在 `config.py` 声明 8 个 chart-qc 迁移 flag |
| 背景 | 迁移稿把 flag 作为唯一切流/回滚手柄，且要求默认值保持现状。 |
| 对应迁移稿/设计稿章节 | 迁移稿 §5、§4 步骤 1 |
| flag 控制 | `QC_LLM_MODE`、`QC_LLM_TRACE_DIR`、`CHART_QC_RULE_GATE_V2`、`CHART_QC_NEW_CATALOG`、`CHART_QC_CATALOG_SHADOW_EVAL`、`CHART_QC_COMPILER`、`CHART_QC_PROJECT_TO_REVIEW_RUNS`、`CHART_QC_READ_SOURCE` |
| 依赖 | `P0-1.a` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/core/config.py` |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/tasks/chart-qc-v2-legacy-code-migration-2026-04-22.md` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_chart_qc_flag_defaults.py` |
| 具体改动 | - 在 `config.py` 增加 8 个 env 配置项，默认值严格等于迁移稿 §5。<br>- 显式固定默认值清单：<br>`QC_LLM_MODE='live'`<br>`QC_LLM_TRACE_DIR='storage/llm_traces/'`<br>`CHART_QC_RULE_GATE_V2=false`<br>`CHART_QC_NEW_CATALOG=false`<br>`CHART_QC_CATALOG_SHADOW_EVAL='off'`<br>`CHART_QC_COMPILER='legacy'`<br>`CHART_QC_PROJECT_TO_REVIEW_RUNS=true`<br>`CHART_QC_READ_SOURCE='hybrid_w1'`<br>- 对枚举型 flag 增加合法值校验，非法值回退逻辑与文档一致。<br>- 新增默认值单测，保证导入配置不改变现有运行行为。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - `config.py` 可读取全部 8 个 flag，默认值与迁移稿 §5 完全一致。<br>- `test_chart_qc_flag_defaults.py` 对 8 个默认值逐一显式断言，特别覆盖 `CHART_QC_PROJECT_TO_REVIEW_RUNS=true`。<br>- 新测试断言非法枚举值不会打开新行为。<br>- 不新增任何未在 §5 表中出现的 `CHART_QC_*` / `QC_LLM_*` 配置。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_chart_qc_flag_defaults -v` |
| 回滚方式 | `git revert <commit>` |

### P0-1.c
| 字段 | 内容 |
|---|---|
| task_id | `P0-1.c` |
| 任务名称 | flag 默认值零行为变化冒烟 |
| 背景 | 8 个 flag 上线后默认值必须完全维持现状，不能带来隐式行为漂移。 |
| 对应迁移稿/设计稿章节 | 迁移稿 §5、§8 步骤 1 Checklist |
| flag 控制 | 全部 8 个 flag，均保持默认 |
| 依赖 | `P0-1.b` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/.github/workflows/case-platform-v15-regression.yml`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_skill_runs_api.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_phase1_workflow.py` |
| 需要新增的文件 | 无 |
| 具体改动 | - 在现有 CI workflow 增加一组 chart-qc flag 默认值导出。<br>- 选 2-3 个现有冒烟测试用默认值跑通，作为“默认不变”守门。<br>- 在 workflow 注释里声明：后续新增 flag 必须先更新迁移稿 §5。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - 默认环境下现有 workflow 冒烟不回归。<br>- CI 配置中 8 个 flag 全量出现且值等于默认值。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_skill_runs_api backend.tests.unit.test_phase1_workflow -v` |
| 回滚方式 | `git revert <commit>` |

**P0-1 总验收**
- `tasks/*.md` 除显式“错名对齐表”外不再传播假锚点。
- `backend/app/core/config.py` 具备 8 个 flag，默认值保持现状。
- 现有冒烟测试在默认 flag 下零回归。

---

## P0-2 LLM replay adapter 骨架

### P0-2.a
| 字段 | 内容 |
|---|---|
| task_id | `P0-2.a` |
| 任务名称 | `qc_regression/llm_replay.py` 骨架与 trace store |
| 背景 | 所有 LLM 调用都必须走 `_call_llm_raw_messages`，record/replay 只允许在这一落点内注入。 |
| 对应迁移稿/设计稿章节 | 迁移稿 §2.5；foundation §10.1、§10.2 |
| flag 控制 | `QC_LLM_MODE`、`QC_LLM_TRACE_DIR` |
| 依赖 | `P0-1.b` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/services/general_task_service.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/core/config.py` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_regression/llm_replay.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_regression/__init__.py` |
| 具体改动 | - 新建 `ReplayLLMAdapter`、`TraceStore`、`ReplayMissError` 的最小骨架。<br>- 定义 trace JSON schema 的落盘与读取接口，目录默认用 `QC_LLM_TRACE_DIR`。<br>- 先只支持 `live`/`record` 真执行，`replay` 命中 miss 必须抛错。 |
| 不允许改动的范围 | `H6` |
| 验收标准 | - 新模块可被 import，不引入新的 LLM 调用入口。<br>- `record` 模式能在磁盘写出符合文档字段名的 trace JSON。<br>- `replay` 模式 miss 时抛 `ReplayMissError`，不偷偷走 live。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && python3 - <<'PY'\nfrom app.qc_regression.llm_replay import ReplayLLMAdapter\nprint('ok')\nPY` |
| 回滚方式 | `git revert <commit>` |

### P0-2.b
| 字段 | 内容 |
|---|---|
| task_id | `P0-2.b` |
| 任务名称 | `_call_llm_raw_messages` 内部接 replay adapter |
| 背景 | 迁移稿要求上层调用者零改动，签名不变，所有模式切换都在 `_call_llm_raw_messages` 内部完成。 |
| 对应迁移稿/设计稿章节 | 迁移稿 §2.5；foundation §10.3 |
| flag 控制 | `QC_LLM_MODE`、`QC_LLM_TRACE_DIR` |
| 依赖 | `P0-2.a` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/services/general_task_service.py` |
| 需要新增的文件 | 无 |
| 具体改动 | - 在 `_call_llm_raw_messages` 内部按 `QC_LLM_MODE` 分发到 live/record/replay adapter。<br>- 保持函数签名和所有上层调用者完全不变；**禁止修改 `_call_llm_raw_messages` 的函数签名**。<br>- fingerprint 仅从现有签名可见参数与运行时环境计算：至少包含 `messages` 与读取 env 的 `model_name`。<br>- 若未来需要 `task_name` / `prompt_version` 参与 fingerprint，只允许通过 `contextvars` 或 adapter 内部推断，不得为此给 `_call_llm_raw_messages` 新增 keyword 参数。 |
| 不允许改动的范围 | `H6` |
| 验收标准 | - grep 证明没有新增第二个 LLM 出口。<br>- grep 证明 `_call_llm_raw_messages` 调用者代码零改动。<br>- `git diff` 证明 `_call_llm_raw_messages` 的函数定义行 byte-wise 一致。<br>- `QC_LLM_MODE=live` 时行为与当前实现一致。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2 && rg -n "_call_llm_raw_messages\\(" backend/app | sed -n '1,120p' && git diff --unified=0 -- backend/app/services/general_task_service.py | rg "^[-+]def _call_llm_raw_messages" -n` |
| 回滚方式 | `git revert <commit>` |

### P0-2.c
| 字段 | 内容 |
|---|---|
| task_id | `P0-2.c` |
| 任务名称 | replay 单测 + CI 先挂 skip |
| 背景 | P0 先把 record 模式打通，replay CI 先以 skip/allow-fail 形式挂上，等 fixture 与脚本齐备再转强约束。 |
| 对应迁移稿/设计稿章节 | 迁移稿 §2.5 验收；foundation §10.4、§10.5 |
| flag 控制 | `QC_LLM_MODE`、`QC_LLM_TRACE_DIR` |
| 依赖 | `P0-2.b` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/.github/workflows/case-platform-v15-regression.yml` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_qc_llm_replay.py` |
| 具体改动 | - 新增 adapter 单测，覆盖 live/record/replay miss。<br>- 在 CI workflow 里先挂 replay job，初始标记 skip 或 allow-fail。<br>- 记录“转 must-pass 的前置是 P0-3/P0-5 完成”。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - 单测覆盖 3 种模式分支。<br>- CI 中可见 replay job，但不会阻塞当前主线。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_qc_llm_replay -v` |
| 回滚方式 | `git revert <commit>` |

**P0-2 总验收**
- `qc_regression/llm_replay.py` 存在且只经 `_call_llm_raw_messages` 接入。
- `QC_LLM_MODE=live` 不改现状，`record` 能落 trace，`replay` miss 报错。
- replay CI job 已存在但暂不阻塞主线。

---

## P0-3 5 种子 micro-fixture + 秒级回归脚手架

### P0-3.a
| 字段 | 内容 |
|---|---|
| task_id | `P0-3.a` |
| 任务名称 | 5 个 chart-qc 种子 fixture 入库 |
| 背景 | 72 小时计划要求用迷你病历片段替代 20-40 分钟 live run，先拿 5 个种子做秒级回归。 |
| 对应迁移稿/设计稿章节 | foundation §10.4；foundation §12 Day 3 |
| flag 控制 | `QC_LLM_MODE` |
| 依赖 | `P0-2.a` |
| 涉及文件 | 无 |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/fixtures/chart_qc_eval/sample_manifest.json` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/fixtures/chart_qc/urinalysis.json`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/fixtures/chart_qc/ct_chest.json`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/fixtures/chart_qc/ecg.json`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/fixtures/chart_qc/cbc.json`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/fixtures/chart_qc/true_pathology.json` |
| 具体改动 | - 为 5 种子定义统一 fixture schema，含最小文书文本、期望 subtype、期望 ER-34 适用性。<br>- 文件名统一采用英文：`urinalysis.json`、`ct_chest.json`、`ecg.json`、`cbc.json`、`true_pathology.json`。<br>- 每个 fixture 都附 `expected_verdicts` 字段，为后续 replay 回归使用。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - 5 个 JSON 文件都能被 `json.loads` 成功读取。<br>- fixture 顶层字段一致，具备最小期望断言集。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2 && python3 - <<'PY'\nimport json,glob\nfor p in glob.glob('backend/tests/fixtures/chart_qc/*.json'):\n    json.load(open(p))\nprint('ok')\nPY` |
| 回滚方式 | `git revert <commit>` |

### P0-3.b
| 字段 | 内容 |
|---|---|
| task_id | `P0-3.b` |
| 任务名称 | `run_micro_regression.sh` 脚本 + 本地秒级回归入口 |
| 背景 | 种子 fixture 必须有固定脚本入口，否则后续 CI 和工程师本地验证会各跑各的。 |
| 对应迁移稿/设计稿章节 | foundation §10.4；foundation §12 Day 3 |
| flag 控制 | `QC_LLM_MODE` |
| 依赖 | `P0-3.a`、`P0-2.b` |
| 涉及文件 | 无 |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_chart_qc_acceptance.py` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/scripts/run_micro_regression.sh`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_chart_qc_micro_regression.py` |
| 具体改动 | - 增加固定脚本，枚举 5 个 fixture 并按 replay/live 模式执行。<br>- 脚本默认 `QC_LLM_MODE=replay`，无 trace 时退出非 0。<br>- 新增最小单测，验证脚本枚举顺序与期望 fixture 集合一致。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - `scripts/run_micro_regression.sh` 能列出并执行 5 个 fixture。<br>- 缺少 trace 或 fixture 时脚本失败，不静默通过。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2 && bash scripts/run_micro_regression.sh --list` |
| 回滚方式 | `git revert <commit>` |

### P0-3.c
| 字段 | 内容 |
|---|---|
| task_id | `P0-3.c` |
| 任务名称 | micro-regression CI 任务先挂 allow-fail |
| 背景 | 用户要求先“允许失败”，等 P0-5/P0-6 合同件齐全后再转 must-pass。 |
| 对应迁移稿/设计稿章节 | foundation §10.4；foundation §12 Day 3 |
| flag 控制 | `QC_LLM_MODE` |
| 依赖 | `P0-3.b` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/.github/workflows/case-platform-v15-regression.yml` |
| 需要新增的文件 | 无 |
| 具体改动 | - 在现有 workflow 加 micro-regression job。<br>- 该 job 显式标记为 allow-fail 或 non-blocking。<br>- 注释写明转强制通过依赖 `P0-5.c` 和 `P0-6.b`。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - CI 配置中出现 micro-regression job。<br>- job 执行 `scripts/run_micro_regression.sh`，但当前不阻塞主线。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2 && rg -n "micro-regression|run_micro_regression.sh" .github/workflows/case-platform-v15-regression.yml` |
| 回滚方式 | `git revert <commit>` |

**P0-3 总验收**
- 5 个种子 fixture 全部落地且 schema 一致。
- 本地有固定脚本可跑秒级回归。
- CI 已挂 micro-regression job，当前为非阻塞。

---

## P0-4 资产层最小 DDL（6 张 P0 表）

### P0-4.a
| 字段 | 内容 |
|---|---|
| task_id | `P0-4.a` |
| 任务名称 | `source_file` + `pdf_page` 最小 DDL |
| 背景 | 资产层必须先把原始 PDF 与每页文本建模清楚，且 `source_file` 是 `files` 的 overlay，不承载病例归属。 |
| 对应迁移稿/设计稿章节 | chart-assets §0 C1、C9；§2.1 A/B；foundation §2.2.0 第 1、4 条 |
| flag 控制 | `N/A` |
| 依赖 | `P0-1.b` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/core/database_pg.py` |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/chart_platform/presets/sections/inpatient_cn_base_v1.json` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_chart_assets_schema_source_pages.py` |
| 具体改动 | - 在 `database_pg.py` 增加 `source_file` 表，`storage_file_id -> files.file_id`，不含 `case_id / hospital_id / patient_id`。<br>- 增加 `pdf_page` 表与 `(source_file_id, page_number)` 唯一键。<br>- 为 `pdf_page` 加 `CHECK (raw_text IS NOT NULL OR ocr_text IS NOT NULL)`。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - 表结构满足 C1/C9。<br>- `source_file` 不出现病例归属字段。<br>- `pdf_page` 两个文本列不能同时为 NULL。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_chart_assets_schema_source_pages -v` |
| 回滚方式 | `git revert <commit>` |

### P0-4.b
| 字段 | 内容 |
|---|---|
| task_id | `P0-4.b` |
| 任务名称 | `chart_document + chart_section` DDL |
| 背景 | 文书实例和段落锚点是资产层最核心的结构化对象，必须先把实例级唯一性、页段锚点和标题归一化建好。 |
| 对应迁移稿/设计稿章节 | chart-assets §0 C3、C4；§2.1 D/E；foundation §2.2.0 第 2、3 条 |
| flag 控制 | `N/A` |
| 依赖 | `P0-4.a` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/core/database_pg.py` |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/chart_platform/presets/sections/inpatient_cn_base_v1.json` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_chart_assets_schema_documents_sections.py` |
| 具体改动 | - 增加 `chart_document` / `chart_section`，只存 `page_spans JSONB NOT NULL`，不存裸全局 offset。<br>- 为 `chart_document` 增加 `normalized_title NOT NULL`（无标题统一为 `''`）与实例级 UNIQUE：`(source_file_id, start_page, end_page, normalized_title)`。<br>- `text_hash` 仅建 B-tree 非唯一索引，不得设为 UNIQUE。<br>- `chart_section` 同样用 `page_spans JSONB NOT NULL`（不存裸全局 offset）+ `section_order INT NOT NULL` + `(chart_document_id, section_order)` 索引。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - `chart_document` 不使用 `text_hash` 唯一键。<br>- `page_spans`/per-page offset 契约成立。<br>- 单测验证 `(source_file_id, start_page, end_page, normalized_title)` 重复插入被 UNIQUE 拒绝。<br>- `inpatient_cn_base_v1.json` 文件内容不变。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_chart_assets_schema_documents_sections -v` |
| 回滚方式 | `git revert <commit>` |

### P0-4.c
| 字段 | 内容 |
|---|---|
| task_id | `P0-4.c` |
| 任务名称 | `document_subtype_audit + qc_rule` DDL |
| 背景 | subtype 决策链和规则启用门禁必须先落到数据库约束，否则后续 formal/content 执行会缺少可审计边界。 |
| 对应迁移稿/设计稿章节 | chart-assets §0 C7、C10；§2.1 F/G；formal-vs-content §2.1、§3.1、§3.2 |
| flag 控制 | `N/A` |
| 依赖 | `P0-4.b` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/core/database_pg.py` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_chart_assets_schema_subtype_rules.py` |
| 具体改动 | - 增加 `document_subtype_audit`，并对 `chart_document_id` 加 UNIQUE，保证 1:1 审计链。<br>- 为 `qc_rule` 增加 `qc_rule_subtype_consistency` CHECK：`applicability_scope='listed_subtypes'` 时 `applicable_subtypes` 必须为非空数组；其他 scope 时必须为 NULL。<br>- 为 `qc_rule` 增加 `qc_rule_signoff_gate` CHECK：`is_active=true` 时 `clinical_reviewer` 必须非空。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - `document_subtype_audit.chart_document_id` 命中 UNIQUE。<br>- 单测覆盖 `qc_rule_subtype_consistency` 的正反例。<br>- 单测覆盖 `qc_rule_signoff_gate` 的正反例。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_chart_assets_schema_subtype_rules -v` |
| 回滚方式 | `git revert <commit>` |

**P0-4 总验收**
- 6 张 P0 表全部入 `database_pg.py`。
- `source_file` 仍是 `files` overlay，`inpatient_cn_base_v1.json` 完全不动。
- per-page offset、`page_spans`、`pdf_page` 文本约束全部有自动化测试。

---

## P0-5 Chart Assets JSON 过渡 store

### P0-5.a
| 字段 | 内容 |
|---|---|
| task_id | `P0-5.a` |
| 任务名称 | `storage/chart_assets/<storage_file_id>/` writer 与 schema v1 |
| 背景 | W1 UI hybrid read 和后续 parser 资产复用都依赖 chart_assets JSON 过渡层。 |
| 对应迁移稿/设计稿章节 | chart-assets §5、§4.1、§4.2；finding-source-review-ui §3.1、§8.2 |
| flag 控制 | `N/A` |
| 依赖 | `P0-4.b` |
| 涉及文件 | 无 |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/chart_platform/presets/sections/inpatient_cn_base_v1.json`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/tasks/chart-assets-db-model-2026-04-22.md` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/chart_repository/json_store.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/chart_repository/schema.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_chart_assets_json_store.py` |
| 具体改动 | - 新建 chart assets JSON writer，落 `source_file.json / pages/*.json / documents/*.json / sections/*.json`。<br>- 所有顶层 JSON 写 `schema_version='v1'`，字段名严格等于 DDL 列名。<br>- `source_file.json` 禁止写 `case_id/hospital_id/patient_id`。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - 生成目录结构与 chart-assets §5 一致。<br>- 所有 JSON 顶层带 `schema_version='v1'`。<br>- 字段名不出现额外别名。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_chart_assets_json_store -v` |
| 回滚方式 | `git revert <commit>` |

### P0-5.b
| 字段 | 内容 |
|---|---|
| task_id | `P0-5.b` |
| 任务名称 | `subtype_audit/<chart_document_id>.json` 设为唯一真相源 |
| 背景 | 迁移稿和 chart-assets 都要求 subtype_audit 只能有一份 canonical 持久化位置。 |
| 对应迁移稿/设计稿章节 | chart-assets §5 硬性契约 6；finding-source-review-ui §3.1 hybrid read |
| flag 控制 | `N/A` |
| 依赖 | `P0-5.a`、`P0-4.c` |
| 涉及文件 | 无 |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/tasks/chart-assets-db-model-2026-04-22.md` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_chart_assets_subtype_audit_contract.py` |
| 具体改动 | - writer 只在 `subtype_audit/<chart_document_id>.json` 落 subtype audit。<br>- `documents/*.json` 明确禁止内嵌 subtype_audit 字段。<br>- 读取侧若需合并显示，约定由 API/重放脚本做 JOIN，不落第二份真相源。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - `documents/*.json` 不含 `subtype_audit` 字段。<br>- 每个 `chart_document_id` 在 `subtype_audit/` 下最多一份 JSON。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_chart_assets_subtype_audit_contract -v` |
| 回滚方式 | `git revert <commit>` |

### P0-5.c
| 字段 | 内容 |
|---|---|
| task_id | `P0-5.c` |
| 任务名称 | `scripts/replay_qc_run.py` 最小 CLI + schema 校验 |
| 背景 | chart-assets 规定 `scripts/replay_qc_run.py --run-dir storage/qc_runs/<id>` 是 JSON 过渡期的硬验收。 |
| 对应迁移稿/设计稿章节 | chart-assets §5 回放验收；foundation §10.4；foundation §12 T2.5 |
| flag 控制 | `QC_LLM_MODE` |
| 依赖 | `P0-5.a`、`P0-5.b`、`P0-6.b` |
| 涉及文件 | 无 |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/tasks/chart-assets-db-model-2026-04-22.md`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/tasks/chart-qc-v2-foundation-redesign-2026-04-22.md` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/scripts/replay_qc_run.py` |
| 具体改动 | - 实现最小 CLI，只读 `storage/qc_runs/<qc_run_id>/` JSON，不调 LLM、不解析 PDF。<br>- 只把 `run_manifest.json` 作为 P0 必需输入，校验其存在与 schema。<br>- `findings.jsonl` / `evidence.jsonl` / `report.json` 缺失时输出明确的 `pending P1 compiler/projection` 提示，不做 1:1 diff。<br>- 在脚本注释中注明：真正的 `1:1 diff` 验收在 P1 compiler + projection 上线后接入。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - `run_manifest.json` 缺失或 schema 不合时退出非 0。<br>- `findings.jsonl` / `evidence.jsonl` / `report.json` 缺失时输出明确的 `pending P1` 提示，不当做错误。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2 && python3 scripts/replay_qc_run.py --help` |
| 回滚方式 | `git revert <commit>` |

**P0-5 总验收**
- `storage/chart_assets/<storage_file_id>/` 目录契约落地。
- `subtype_audit` 只有一个 canonical 位置。
- `scripts/replay_qc_run.py` 已有最小 schema 校验 CLI；真正的 1:1 diff 待 P1 compiler/projection 上线后接入。

---

## P0-6 `qc_run` overlay + run manifest

### P0-6.a
| 字段 | 内容 |
|---|---|
| task_id | `P0-6.a` |
| 任务名称 | `qc_run` overlay DDL |
| 背景 | `qc_run` 是 `review_runs` 的 1:1 overlay，不复制生命周期字段，是运行清单而不是第二套 run 真相源。 |
| 对应迁移稿/设计稿章节 | chart-assets §0 C2、§3.1 H；formal-vs-content §11；foundation §2.2.0 第 4 条、§12 T2.1 |
| flag 控制 | `N/A` |
| 依赖 | `P0-4.a` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/core/database_pg.py` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_qc_run_overlay_schema.py` |
| 具体改动 | - 在 `database_pg.py` 增加 `qc_run` 表，`review_run_id UNIQUE REFERENCES review_runs(run_id)`。<br>- 仅放 QC 扩展字段：`source_file_id / run_type / schema_version / parser_version / rulebase_version / prompt_version / model_name / git_sha / branch / dirty_tree`。<br>- `run_type` 用 `TEXT NOT NULL` 并带 CHECK `run_type IN ('formal','content','cross','full','replay')`（按 chart-assets §2.1 H line 362 的 `qc_run_type_ck` 直接对齐）。<br>- `schema_version TEXT` 可空；写入时必须等于 `'v1'`。<br>- 不复制 `status/started_at/ended_at/duration/final_outcome` 等生命周期字段。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - `qc_run.review_run_id` 命中 1:1 UNIQUE。<br>- 表结构中无重复生命周期字段。<br>- 违反 `run_type` CHECK 的插入被 DB 拒绝（单测覆盖）。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_qc_run_overlay_schema -v` |
| 回滚方式 | `git revert <commit>` |

### P0-6.b
| 字段 | 内容 |
|---|---|
| task_id | `P0-6.b` |
| 任务名称 | `qc_runtime/run_manifest.py` 与 `storage/qc_runs/<qc_run_id>/run_manifest.json` |
| 背景 | 运行清单既要落 DB overlay，也要落文件清单，且 `review_run_id` 必须指回现有 `review_runs.run_id`。 |
| 对应迁移稿/设计稿章节 | chart-assets §5 `qc_runs/` 目录；foundation §11.2、§12 T2.1 |
| flag 控制 | `N/A` |
| 依赖 | `P0-6.a` |
| 涉及文件 | 无 |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/services/skill_run_router_service.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/services/review_service.py` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_runtime/run_manifest.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_qc_run_manifest.py` |
| 具体改动 | - 新建 `run_manifest.py`，负责 DB overlay DTO 与 `run_manifest.json` 序列化。<br>- `run_manifest.json` 字段名与 `qc_run` 列名一致，并附 `review_run_id`。<br>- 目录固定为 `storage/qc_runs/<qc_run_id>/run_manifest.json`。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - `run_manifest.json` 可从 `qc_run` 1:1 导出。<br>- 文件中不复制 `review_runs` 生命周期字段。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_qc_run_manifest -v` |
| 回滚方式 | `git revert <commit>` |

### P0-6.c
| 字段 | 内容 |
|---|---|
| task_id | `P0-6.c` |
| 任务名称 | 在创建 review run 后立即写 `qc_run` overlay |
| 背景 | formal 执行文档要求 `qc_run` 两段式：先 claim，再允许任何 finding/evidence 写入；overlay 不能晚于运行启动。 |
| 对应迁移稿/设计稿章节 | formal-vs-content §11；foundation §12 T2.1；chart-assets §8 backfill 迁移顺序 |
| flag 控制 | `N/A` |
| 依赖 | `P0-6.b` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/services/skill_run_router_service.py` |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/services/review_service.py` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_runtime/capability.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_qc_run_claim_lifecycle.py` |
| 具体改动 | - 新建 `backend/app/qc_runtime/capability.py::is_chart_qc_skill(skill: dict) -> bool`，以 `skill.capability_type == 'chart_qc'` 作为唯一识别条件。<br>- 在 `review_runs` 创建成功并拿到 `run_id` 后，立即 upsert `qc_run` overlay。<br>- 仅对 `is_chart_qc_skill(skill)` 命中的 case run 写 overlay，不改变现有 `review_runs` 生命周期。<br>- 同步落 `run_manifest.json`；P0-8.a 必须复用同一个判定函数，禁止双写判断逻辑。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - chart-qc run 创建后，`qc_run.review_run_id` 与 `review_runs.run_id` 一一对应。<br>- 非 chart-qc run 不新增 overlay 行。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_qc_run_claim_lifecycle -v` |
| 回滚方式 | `git revert <commit>` |

**P0-6 总验收**
- `qc_run` 已作为 `review_runs` overlay 落地。
- `run_manifest.json` 存在且字段与 overlay 一致。
- chart-qc run 创建后立即 claim overlay，非 chart-qc run 不受影响。

---

## P0-7 dirty preflight + demo worktree

### P0-7.a
| 字段 | 内容 |
|---|---|
| task_id | `P0-7.a` |
| 任务名称 | `qc_runtime/dirty_preflight.py` 三态 preflight |
| 背景 | 设计稿要求 demo run 在 dirty worktree 时拒启动，避免演示结果被半成品代码污染。 |
| 对应迁移稿/设计稿章节 | foundation §11.2 模块树；foundation §12 T2.2 |
| flag 控制 | `N/A` |
| 依赖 | `P0-6.a` |
| 涉及文件 | 无 |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_runtime/dirty_preflight.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_dirty_preflight.py` |
| 具体改动 | - 新建 dirty worktree 检测工具，输出 `clean/warn/block` 三态。<br>- preflight 只返回检测结果，不读任何 env flag；是否降级由调用方脚本参数决定。<br>- 把 `dirty_tree` 写入 `qc_run`/manifest 所需 DTO。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - clean tree 返回 pass。<br>- dirty tree 在调用方未显式允许时返回阻塞态。<br>- preflight 返回三态且不读任何 env flag。<br>- `ALLOW_DIRTY_DEMO` 关键词不出现在 `backend/app/` 代码中。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_dirty_preflight -v` |
| 回滚方式 | `git revert <commit>` |

### P0-7.b
| 字段 | 内容 |
|---|---|
| task_id | `P0-7.b` |
| 任务名称 | `scripts/run_demo.sh` 独立 worktree 演示脚本 |
| 背景 | dirty preflight 只在有固定 demo 启动入口时才真能防污染，设计稿明确要求独立 worktree + 固定 SHA。 |
| 对应迁移稿/设计稿章节 | foundation §12 T2.3 |
| flag 控制 | `N/A` |
| 依赖 | `P0-7.a` |
| 涉及文件 | 无 |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/00_READ_FIRST_FOR_CODER_CLAUDE.md` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/scripts/run_demo.sh` |
| 具体改动 | - 新增 demo 脚本，用固定 SHA 新建/复用独立 worktree。<br>- 脚本接受 `--allow-dirty` 参数，并把“fail 或 warning”的决定通过参数传给 dirty preflight。<br>- demo 状态仅由脚本自身识别，不引入接口字段或 state 字段。<br>- 禁止复用 `uvicorn --reload` 的共享开发进程。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - dirty 情况下脚本默认退出非 0。<br>- 传 `--allow-dirty` 时脚本输出 warning 并继续。<br>- 脚本中不出现 `--reload`。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2 && bash scripts/run_demo.sh --help || true && rg -n -- '--reload' scripts/run_demo.sh` |
| 回滚方式 | `git revert <commit>` |

**P0-7 总验收**
- dirty worktree 在 demo 路径默认阻塞。
- `scripts/run_demo.sh --allow-dirty` 可降级 warning。
- demo 脚本走独立 worktree，不再共享 `uvicorn --reload` 进程。

---

## P0-8 router preflight 防误接

### P0-8.a
| 字段 | 内容 |
|---|---|
| task_id | `P0-8.a` |
| 任务名称 | `create_skill_run()` 分支前 preflight + `_create_general_skill_run()` 兜底 |
| 背景 | chart-qc skill 一旦被误判到 general 分支，就会绕开 case review 主链；迁移稿要求断言必须放在分支分叉前。 |
| 对应迁移稿/设计稿章节 | 迁移稿 §2.4、§4 步骤 4、§8 步骤 4 Checklist |
| flag 控制 | `N/A` |
| 依赖 | `P0-1.a`、`P0-6.c` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/services/skill_run_router_service.py` |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/graph/nodes/load_skill_version.py` |
| 需要新增的文件 | 无 |
| 具体改动 | - 在 `create_skill_run()` 中 `_resolve_runner_scope(skill)` 之后、两分支分叉之前加 chart-qc preflight。<br>- 在 `_create_general_skill_run()` 入口补一道同样断言作兜底。<br>- 复用 `backend/app/qc_runtime/capability.py::is_chart_qc_skill(skill)`，禁止在 router 内重复写 `capability_type=='chart_qc'` 判定。<br>- 明确不把断言放进 `_build_case_review_request`。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - `capability_type='chart_qc'` 且 `runner_scope='general'` 时立即抛错。<br>- 正常 chart-qc case 请求仍走 case 分支。 |
| 测试方式 | 主验证：`cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_chart_qc_router_preflight -v`<br>背景审计：`cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2 && rg -n "_resolve_runner_scope|_create_general_skill_run|_build_case_review_request" backend/app/services/skill_run_router_service.py`<br>说明：grep 不作为主验证；`P0-8.a` 与 `P0-8.b` 组成联合验收单元，`P0-8.b` merge 前本任务不视为验收通过。 |
| 回滚方式 | `git revert <commit>` |

### P0-8.b
| 字段 | 内容 |
|---|---|
| task_id | `P0-8.b` |
| 任务名称 | router preflight 单测与回归 |
| 背景 | 这一步的主验收不是 grep，而是构造“chart_qc 被误分流”为 general 的真实输入并断言抛错。 |
| 对应迁移稿/设计稿章节 | 迁移稿 §2.4 验收；§8 步骤 4 Checklist |
| flag 控制 | `N/A` |
| 依赖 | `P0-8.a` |
| 涉及文件 | 无 |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_skill_run_router_service_db.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_skill_runs_api.py` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_chart_qc_router_preflight.py` |
| 具体改动 | - 新增单测覆盖误分流抛错。<br>- 新增单测覆盖正常 chart-qc case 请求零回归。<br>- 保留 `deep_agent` grep 作为背景审计，不作为主验证。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - 误分流单测失败即说明 preflight 未生效。<br>- 正常 chart-qc case 路径回归通过。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_chart_qc_router_preflight -v` |
| 回滚方式 | `git revert <commit>` |

**P0-8 总验收**
- chart-qc skill 在 general 分支前就会被 preflight 拦下。
- `_create_general_skill_run()` 还有第二道兜底断言。
- `P0-8.a` 与 `P0-8.b` 为联合验收单元，单独任一任务完成均不视为该节验收通过。
- 正常 chart-qc case 请求零回归。

---

## 全局依赖图

```mermaid
flowchart TD
  P01a["P0-1.a 错名对齐"]
  P01b["P0-1.b 8 个 flag"]
  P01c["P0-1.c 默认值冒烟"]

  P02a["P0-2.a llm_replay 骨架"]
  P02b["P0-2.b _call_llm_raw_messages 接线"]
  P02c["P0-2.c replay 单测/CI"]

  P03a["P0-3.a 5 种子 fixture"]
  P03b["P0-3.b micro regression 脚本"]
  P03c["P0-3.c CI allow-fail"]

  P04a["P0-4.a source_file/pdf_page DDL"]
  P04b["P0-4.b chart_document/chart_section DDL"]
  P04c["P0-4.c subtype_audit/qc_rule DDL"]

  P05a["P0-5.a chart_assets JSON store"]
  P05b["P0-5.b subtype_audit canonical"]
  P05c["P0-5.c replay_qc_run schema CLI"]

  P06a["P0-6.a qc_run overlay DDL"]
  P06b["P0-6.b run_manifest.py"]
  P06c["P0-6.c create run 后写 overlay"]

  P07a["P0-7.a dirty_preflight"]
  P07b["P0-7.b run_demo.sh"]

  P08a["P0-8.a router preflight"]
  P08b["P0-8.b preflight 单测"]

  P01a --> P01b --> P01c
  P01b --> P02a --> P02b --> P02c
  P02b --> P03b --> P03c
  P03a --> P03b
  P04a --> P04b --> P04c
  P04b --> P05a
  P04c --> P05b
  P05a --> P05b
  P06a --> P06b --> P06c
  P05b --> P05c
  P06b --> P05c
  P06a --> P07a --> P07b
  P01a --> P08a
  P06c --> P08a --> P08b
```

## 已解决

1. Q1：`ALLOW_DIRTY_DEMO` 不作为 env flag 引入；统一改为 `scripts/run_demo.sh --allow-dirty` 命令行参数，由脚本把“fail / warn”决定传给 dirty preflight。
2. Q2：`run_type=demo` 不引入接口字段或 state 字段；demo 状态仅由 `scripts/run_demo.sh` 自身识别，dirty preflight 保持脚本层防线。
