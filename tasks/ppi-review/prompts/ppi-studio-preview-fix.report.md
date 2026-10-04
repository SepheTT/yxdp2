# PPI Studio 保存版本预览与发布修复

日期：2026-10-04。工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppifix`；分支：`fix/ppi-studio-preview`。
基准：`88b5c6cf243d132289a362caa02436bf90d0befd`，HEAD、本地 origin/main 和 `git ls-remote origin refs/heads/main` 一致。

## 目标与完成条件

只修复 S6 已观察到的三项阻塞：发布路由资格失败返回业务错误；保存版本预览冻结与重校验使用同一规范定义；完整预览能证明当前精确版本，随后可发布并正式启动。

可测完成条件：真实 HTTP preview-stream 在 mock 模式下成功，数据库终态和逐处方账本成功；发布门认可该运行；publish HTTP 成功；table-review/start HTTP 成功且正式后台运行成功；定义改变仍抛出 `workflow_table_freeze_drift`；不降低发布证明匹配条件；全量测试与 origin/main 对比。

## 原因与修复

### 1. 发布 500

触发条件：PPI 专用精确路由未配置/不可用，或 27B 当前配置没有合格健康记录。

因果链：`POST /api/v1/skills/{id}/publish` → `publish_version` → `assert_workflow_v2_publish_proof` → `match_workflow_v2_proof_runs` → `table_review_service.resolve_model`。最后一步抛出的 `NodeFailure(workflow_table_model_unqualified)` 属于执行器错误，发布入口只映射业务 `ValueError`，因此逃逸为 500。

修复：在发布证明服务边界仅把该稳定错误码转换为 `ValueError`，保留原来的具体路由/健康原因，并增加“请配置路由并通过健康检查，再对当前版本完成一次完整测试”。现有 API 映射返回 **422**。其它执行器错误继续传播，不吞掉未知故障，不自动配置路由，不回退模型。

位置：`backend/app/services/general_workflow_v2_service.py:3423`。

### 2. 未修改版本也报 freeze_drift

触发条件：保存的未发布 DSL 与运行前重新冻结依赖后的执行定义不同。

因果链：预览和正式运行都先调用 `prepare_workflow_v2_run`。它规范化定义，未发布版本重新解析/注入 `frozen_dependencies`；已发布版本使用保存的 manifest 并校验其实时可运行性。`freeze()` 保存的是这份运行定义的 `workflow_v2_hashes`，原 `revalidate()` 却直接哈希 `skill_versions.compiled_dsl_json`，遗漏运行准备步骤。

修复：重校验仍重新读取当前 Version，并先验证固定表格 profile 和版本 fingerprint；随后以数据库中的精确 skill/version/user/publish 状态调用同一个 `prepare_workflow_v2_run`，比较其规范哈希与冻结 marker。预览与正式运行共用此路径。依赖重建失败转为 `workflow_table_freeze_drift`。

保留的保护：全部哈希比较、版本 fingerprint、内容资产哈希、实时来源、PPI 模型快照、预算、文件/列对应哈希、逐处方账本身份及冻结输入比较。没有忽略 dependency hash，没有拿 marker 内容反向覆盖当前定义，没有写回 DSL 来掩盖差异。

位置：`backend/app/services/table_review_service.py:128`；初次冻结仍在同文件 `:86` 使用运行准备结果。

### 3. 完整预览作为发布证明

结论：现有 PPI 专用匹配逻辑已经正确。修复假漂移后，成功的保存版本预览能够满足发布门，无需放宽证明规则。

匹配仍要求：相同 skill/version；`general_runs.run_purpose='studio_eval'`；数据库 `status='success'`；相同 owner；主机写入的 `test_scope='full_workflow'`；相同执行定义、依赖 manifest、输入 schema 哈希；相同 PPI 专用模型/路由快照。不是通用 `general_task` 目标的证明，也不是客户端“已测试”标记。外部写步骤覆盖规则未修改。

位置：`backend/app/services/general_workflow_v2_service.py:3441` 与 `assert_workflow_v2_publish_proof`。

## 新增与已有回归

新增：`backend/tests/unit/test_ppi_studio_preview_pg.py`，4 项。

1. `test_preview_proof_publish_and_formal_table_start`：创建私有、未发布、保存 DSL 未注入 manifest 的固定 PPI 流程，使用含两张处方/三条药品行的合成 XLSX。首次发布无证明返回 422；调用真实 preview-stream；核对数据库 `studio_eval/success`、冻结 marker 和主机证明；匹配证明并调用发布门；真实 publish 返回 200；真实 table-review/start 返回 200；等待后台正式运行至 `production_review/success`。预览和正式运行各有两项成功账本，共 4 次本地 mock 判断。缺少指南证据的结果全部为“需人工”，不会得到无证据的临床阳性结论。
2. `test_definition_change_still_raises_freeze_drift`：完整预览成功后，真实修改 Version 的检索文档 scope；重校验必须抛出漂移。
3. `test_unqualified_route_publish_is_422_business_error`：真实 publish 路径分别注入路由缺失、健康记录不通过的稳定执行器失败，验证 422、稳定错误码、原始中文原因和完整测试提示。
4. `test_proof_rejects_wrong_version_status_scope_owner_and_model`：真实 PG 证明记录分别改为其它版本、failed/cancelled/running、production_review、其它 owner、局部测试、不同模型快照，发布门全部拒绝。

新测试没有 mock 路由处理、运行启动、编译/准备、冻结/重校验、调度器、账本、结果校验或发布证明服务。仅隔离连接到私有测试 schema，以及 mock 检索工具输出和模型 I/O。预览请求携带 `{inputs: {file, mapping}, input_files: [file]}`，保留正常的运行文件准入要求。真实模型发送函数另设禁止调用断言。

已有 `test_table_review_pg.py` 是使用假来源和回调的账本 fixture；增加对运行准备边界的假实现，使其继续只测试账本、取消、恢复和预算。其假实现仍对传入定义计算真实哈希；真实运行准备由新 API 回归覆盖，没有减弱旧断言。

定向命令（从本工作树 `backend/` 执行）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppifix/backend \
PYTHONPYCACHEPREFIX=/private/tmp/ppi-preview-pycache \
.venv/bin/python -m unittest \
  tests.unit.test_ppi_studio_preview_pg \
  tests.unit.test_table_review_pg \
  tests.unit.test_ppi_review_s5 \
  tests.unit.test_workflow_v2_publish_proof -v
```

结果：**86 项，6.882 秒，OK**。日志：`/private/tmp/ppi-preview-focused.log`。

反证：把相同新增测试放入 origin/main 的临时归档副本，使用相同解释器/测试数据库执行。**4 项，1.183 秒，4 failures**；三项停在未修改版本的 `workflow_table_freeze_drift`，路由资格业务错误项收到 500。日志：`/private/tmp/ppi-preview-main-new-regression.log`。此反证在 origin/main 全量发现结束后执行，未污染基线测试收集。

## 全量对照

两侧均从各自 `backend/` 执行全量 discover，使用同一解释器、同一 `TEST_PG_DSN`、相同测试隔离机制。修复后的完整命令：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppifix/backend \
PYTHONPYCACHEPREFIX=/private/tmp/ppi-preview-pycache \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-preview-fixed-isolation \
.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
```

最终 origin/main 对照使用 `/private/tmp/ppi-preview-main-baseline-git` 的干净、真实 Git 检出：本地 `git clone --shared --no-checkout` 后 detached checkout 到精确基准 SHA。它没有本次工作树修改。其 `backend/` 下执行：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPATH=/private/tmp/ppi-preview-main-baseline-git/backend \
PYTHONPYCACHEPREFIX=/private/tmp/ppi-preview-pycache \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-preview-main-git-isolation \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppifix/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v
```

| 对照 | 测试数 | failures | errors | skipped | 耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| origin/main，88b5c6cf2 | 11,663 | 90 | 272 | 66 | 315.977 秒 |
| fix/ppi-studio-preview，未提交修复 | 11,667 | 90 | 272 | 66 | 331.353 秒 |

**不是全量全绿。** 双方的 362 个失败/错误块按“类型 + 用例名称”完全一致；新增失败 0，基线独有失败 0；净增的 4 项是本次 API/PG 回归，全部通过。移除检出路径、对象地址和 mock 对象 ID 等显示差异后，终端错误原因无语义差异。有一项检索边界断言的两个 set 成员显示顺序不同，核对完整 traceback 后确认成员完全相同，未把它算成新原因。

既有问题示例：`No module named 'backend'` 的历史导入路径、已不存在的 `_run_retrieval_adapter_with_deadline` 导入、从 backend cwd 找不到的旧模板相对路径、`fixtures.build_enc` 缺失、旧发布门/接口参数断言。这些都在两侧出现；本次没有改无关失败来让全量变绿。

最初使用不带 `.git` 的临时归档跑出的辅助基线为 11,663 项、91 failures、274 errors。逐项比较识别出两个缺少 Git 元数据导致的错误，以及一个测试自身 `abs(hash(bad)) % 997` 生成重复 client_ref 的随机碰撞。最终结论采用上表的真实 Git 检出重跑，而非这次有噪声的归档数字。

完整日志/差异证据：

- 修复分支全量：`/private/tmp/ppi-preview-fixed-suite.log`。
- 最终 Git 基线全量：`/private/tmp/ppi-preview-main-git-suite.log`。
- 机器可读对照：`/private/tmp/ppi-preview-full-comparison.json`。
- 对照提取脚本：`/private/tmp/ppi-preview-compare.py`。
- 两侧 `database-connections.log` 的数据库集合都只有 `pharmacy_review_ppi_test`，分别位于 `ppi-preview-fixed-isolation` 和 `ppi-preview-main-git-isolation`。测试 bootstrap 禁用真实模型并阻断非本机网络；新测试另对真实模型发送函数加了禁止调用断言。

最后检查：`git diff --check` 通过，HEAD 仍为精确基准；没有 stage 或新提交。测试完成后没有再修改生产服务或回归代码。

## 范围与剩余事项

- Now：仅以上两处生产服务和两处回归测试；本报告为交付记录。
- Later：在应用加载修复后，使用真实已合格的专用路由重做本地 S6。mock 闭环证明的是执行/生命周期接线，不证明真实模型质量或延迟。
- Not needed：修改固定 PPI 资产、重做发布证明协议、增加新 runtime/数据库迁移、修改全局模型策略或前端。

没有修改 `.env`，没有调用真实模型，没有操作生产数据库/运行状态，没有静默发布生产资产，没有 commit/push/merge/release。新增测试中的发布仅发生在隔离测试 schema。初始两个用户未跟踪文件（prompt 与 codex log）保留。

**READY（本次修复）**：三个已授权阻塞均已在 mock 的真实 API/PG 链路关闭；全量无新增失败。真实本地 S6 和全量既有失败保持上述明确边界。
