# PPI 输出预算修复报告

日期：2026-10-05。工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppifix3`；分支：`fix/ppi-output-budget`。

## 目标、原因与完成条件

只关闭已观察到的 PPI 单处方输出截断问题：模型为全部检查输出过长的 reason、recommendation 和引用，在 `max_tokens=4096` 处截断，外层 JSON 无法解析，最终为 `workflow_llm_output_invalid`。用户提供的第二次真实合成预览 completion_tokens **恰好 4096**，第一次已达 3186；本次未调用真实模型重做预览。

完成条件：共享 schema 与提示词同时要求简短输出；注册表及实际编译校验器允许 8192，最低值仍为 200；PPI judge 实际传递 8192；旧定义失去 PPI 精确资格；隔离 PG 中导入仍能创建有效私有草稿，保存版本完整 mock 预览仍能成为发布证明并正式启动；从 `backend/` 运行修复分支与精确 origin/main 的完整测试并比较失败项。

## 现场基准与实施范围

初始 HEAD、本地 `origin/main` 和 `git ls-remote origin refs/heads/main` 均为 `136d68cff10cbe73b892d598d7bb499c7d38f959`（#630 合并）。初始没有 tracked 改动，已有用户未跟踪的 `ppi-output-budget.prompt.md` 和 `ppi-output-budget.codex.log` 保留。

按照仓库 `SKILL_CREATION_PROTOCOL.md` 检查现有主轨与资产。本次输入、判断范围、证据要求均复用原 PPI 契约，不增加临床判定权限。主轨为已有 `general_workflow_v2` 的 `table_prepare → iteration(knowledge_retrieval → llm → table_review_result) → output`；复用 `ppi_review_workflow.fixed_definition`、`scripts/import_ppi_review_workflow.py`、共享输出契约与宿主引用绑定。接线与精确改动已由用户直接授权，因此没有再次要求确认。没有查询或修改生产数据库资产库存；该任务不新增文档/规则绑定，生产库存为 N/A，真实导入功能由隔离 PG 合成资产验证。

## 生产修改（四个文件）

1. `backend/app/services/table_review_result_contract.py`
   - `model_result_schema()` 中 `reason.maxLength: 4000 → 60`，`recommendation.maxLength: 4000 → 40`。
   - `table_review_result_prompt()` 仍现场序列化同一 schema，增加“reason 不超过 60 字、recommendation 不超过 40 字、合理时 recommendation 可为空字符串、quote 只取支撑本项判断的最短必要原文子串、不得在 reason/recommendation 中复述处方事实”。
   - JSON Schema 长度计算包含中文、其它字符和标点，不是字节数。原 schema 已允许空字符串；本次保留该行为并明确合理结论的空建议用法。
   - quote 的“最短必要”与不复述属于提示词语义要求；没有自设未经要求的固定 quote 字数，也没有裁剪模型输出或放宽原文匹配。reason/recommendation 的数字上限由真正的运行校验器强制，超限仍抛出技术协议失败，诊断仅含 code/path。
2. `backend/app/services/general_workflow_v2_registry.py`
   - V2 `llm.generation.max_tokens.maximum: 4096 → 8192`；minimum 仍为 200。安全节点 catalog 同步显示此能力。
3. `backend/app/services/general_workflow_v2_service.py`
   - 搜索发现 `_v_llm` 独立写死 4096；同步改为 8192，并更新错误消息。否则只改 registry 会让 8192 在真正编译时被拒绝，导入无法通过。
4. `backend/app/services/ppi_review_workflow.py`
   - 固定 PPI judge 的 `max_tokens: 4096 → 8192`。`exec_llm` 从节点 generation 原样传递预算；不修改模型路由、provider、全局策略或温度。
   - 精确定义的执行哈希随预算改变，旧 4096 定义不再满足 `qualified_definition()`；不迁移旧版本，不复用旧版本的发布证明。

证据校验和发布证明 owner 保持原路径：`exec_llm` 在实际调用前追加共享契约并绑定本项实际交付的指南；`validate_table_review_result` 核对处方事实、同处方药品覆盖、HostReceiptRegistry 及交付原文。`prepare_workflow_v2_run` 与 `match_workflow_v2_proof_runs/assert_workflow_v2_publish_proof` 仍要求当前版本、owner、完整 studio_eval 成功运行、匹配执行/依赖/input schema 哈希和 PPI 模型快照。

## 4096 假设检索

V2 后端中唯一额外的有效上限是上述 `_v_llm`；已修改。执行器直接传递节点配置，不另行钳制。已有 V2 registry/service/runtime/contract snapshot 测试没有额外写死 4096 上限的断言。

另发现 `frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2Inspector.tsx` 的数字输入 HTML `max={4096}`。它不裁剪输入值（onChange 原样保存数字），不参与导入或运行预算；本次后端修复范围未修改前端。导入的 8192 会显示该数值，但字段仍带旧 HTML 上限。这是可另行对齐的编辑器限制，不阻止本次导入、完整预览或发布证明。

其它 4096 分布在普通 prompt 测试、general authoring、文档分块等独立路径；例如 `skill_test.py:/test-prompt` 的预算钳制属于普通 prompt 测试，不是 PPI workflow 预览。没有为了该问题扩张这些合同。

## 回归设计与执行

新增五项测试，复用现有文件：

- `test_ppi_result_contract_diagnostics.py`：60/40 中文字符边界可通过，多一个字符被真实宿主 validator 拒绝并定位到准确字段；合理结论允许空建议且提示词包含紧凑要求；固定 judge 为 8192、旧 4096 定义失去资格。
- `test_general_workflow_v2_registry.py`：安全 catalog 的 minimum 为 200、maximum 为 8192。
- `test_general_workflow_v2_service.py`：真实图 validator 接受 200/4096/8192，拒绝 199/8193/bool/float。

增强已有回归：

- 宿主调用测试断言 `exec_llm` 传入 `max_tokens=8192`，并现场追加共享提示词。
- `test_ppi_review_s5.py` 的真实隔离 PG 导入脚本测试，读取保存版本，要求 `validation_result=pass`、精确 PPI 资格、judge=8192，且仍是私有未发布草稿。
- `test_ppi_studio_preview_pg.py` 的 mock 模型边界断言每次收到 8192。真实 HTTP/PG 流程检查完整 preview-stream 成功、证明匹配、publish 成功、正式 table-review/start 成功和逐处方成功账本；既有反向测试继续拒绝定义漂移、错误版本/状态/scope/owner/model。

先在尚未修改生产代码时执行了新增/增强回归：**32 项，0.120 秒，7 failures（包含边界子测试），0 errors**，失败分别指向原来的 4000 长度、4096 预算和缺少紧凑提示。日志：`/private/tmp/ppi-output-budget-red.log`。

修改后定向验证：**254 项，3.706 秒，OK**。包括上述全部边界、真实图编译、处方事实/证据绑定、S3/S4、S5 导入，以及 HTTP/PG 的完整预览→发布证明→发布→正式启动。日志：`/private/tmp/ppi-output-budget-focused.log`。

命令（从本工作树 `backend/` 执行）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppifix3/backend \
PYTHONPYCACHEPREFIX=/private/tmp/ppi-output-budget-pycache \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-output-budget-focused-isolation \
.venv/bin/python -m unittest \
  tests.unit.test_ppi_result_contract_diagnostics \
  tests.unit.test_general_workflow_v2_registry \
  tests.unit.test_general_workflow_v2_service \
  tests.unit.test_ppi_review_s1s2 tests.unit.test_ppi_review_s3s4 \
  tests.unit.test_ppi_review_s5 tests.unit.test_ppi_studio_preview_pg \
  tests.unit.test_workflow_v2_publish_proof -v
```

## 全量对照方法

两侧顺序运行，使用同一解释器、同一 `TEST_PG_DSN` 和仓库自带测试隔离机制，从各自 `backend/` 执行完整 discover；没有筛除失败模块。基线使用 `/private/tmp/ppi-output-budget-main-136d68cff` 的真实 Git 检出（本地 `git clone --shared --no-checkout`，detached checkout 到上述精确 SHA），测试前后均为干净工作树。

修复分支命令：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppifix3/backend \
PYTHONPYCACHEPREFIX=/private/tmp/ppi-output-budget-pycache \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-output-budget-fixed-isolation \
.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
```

基线命令（从基线检出的 `backend/` 执行）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPATH=/private/tmp/ppi-output-budget-main-136d68cff/backend \
PYTHONPYCACHEPREFIX=/private/tmp/ppi-output-budget-pycache \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-output-budget-main-isolation \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppifix3/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v
```

| 对照 | 测试数 | failures | errors | skipped | 耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| origin/main，136d68cff | 11,679 | 90 | 272 | 66 | 326.484 秒 |
| fix/ppi-output-budget，未提交修复 | 11,684 | 90 | 272 | 66 | 329.715 秒 |

**全量不是全绿；本次新增失败为 0。** 两侧 362 个失败/错误块按“类型 + 用例名称”完全一致，基线独有失败也为 0。净增五项是本次单元回归，全部通过；增强的导入与完整预览/证明/正式启动测试也通过。

对共同 traceback 去除检出路径、行号、对象地址和 mock ID 后，仅两项仍有显示差异，已逐项读取：

- `test_success_normal_outcome`：同样是 `case_document_sections_source_run_id_fkey` 引用导致清理 `review_runs` 的 ForeignKeyViolation；只有随机 run UUID 不同。
- `test_direct_retrieval_tables_have_only_exact_nonquery_owners`：同样多出 `read_bound_parent_siblings` 与 `discover_canonical_documents_literal` 两个 owner；只是 Python set 打印顺序不同。

没有新增错误原因。既有失败涉及历史 import/fixture、路径假设、检索边界断言和数据库清理等；这些不属于本次输出预算问题，未作修复。

原始和机器可读证据：

- 基线全量日志：`/private/tmp/ppi-output-budget-main-suite.log`。
- 修复全量日志：`/private/tmp/ppi-output-budget-fixed-suite.log`。
- 对照脚本：`/private/tmp/ppi-output-budget-compare.py`。
- 对照结果：`/private/tmp/ppi-output-budget-full-comparison.json`（保留两项原始显示差异名单，上述文字说明人工复核结果）。
- traceback 差异：`/private/tmp/ppi-output-budget-traceback-diffs.txt`。
- 隔离审计目录：`/private/tmp/ppi-output-budget-{main,fixed,focused}-isolation/`。三侧 `database-connections.log` 唯一数据库名均为 `pharmacy_review_ppi_test`，`nonlocal-attempts.log` 均为 0 行。

测试 bootstrap 忽略项目 `.env`、使用临时 storage 与私有 Redis、禁用真实模型并阻断非本机网络。发布测试中的 publish 仅发生在隔离合成测试 schema，不是生产发布。现有 HTTP/PG 回归还对真实 provider 发送函数设置禁止调用断言。

## 交付状态与边界

- **Now（已完成）**：四个生产文件的紧凑输出与预算修复；五个测试文件的新增/增强回归；本报告。定向 254 项全绿，全量相对 origin/main 无新增失败。
- **Later**：用户按计划重新运行 `scripts/import_ppi_review_workflow.py`，用新版本完成真实合成预览及发布资格。旧 PPI 版本失去精确资格是预期行为。真实模型在 8192 下是否不再截断、是否遵循简短语义和临床质量，需要这次新预览确认；本次无真实模型调用，不能宣称真实预览已恢复。V2 编辑器旧 HTML 上限可另行对齐。
- **Not needed**：新增 runtime、迁移数据库、修改全局模型路由/模型策略、裁剪或自动修复输出、调整证据边界/发布证明、扩大 benchmark，或改无关全量失败。

最终 `git diff --check` 通过；HEAD 仍为 `136d68cff10cbe73b892d598d7bb499c7d38f959`，index 为空；没有 stage/commit/push/merge/release。没有修改 `.env`、导入或改写生产 PPI 版本，也没有调用真实模型。初始用户 prompt/log 原样保留。

**READY（本次授权的生产代码修复）**：紧凑长度强校验、8192 注册/编译/实际调用、导入与当前版本发布证明均已通过；全量既有失败与真实模型预览按上述边界保留。
