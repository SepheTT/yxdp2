# 逐对象引用授权范围修复报告

结论：READY。合法指南引用、引用局部降级及父子对象隔离回归通过；平台验收与仓库根全量零失败/错误；两测试库已删除。

## 冻结目标与边界

- 目标：合法的子运行指南引用通过；引用撤权、内容版本变化、未交付只降级受影响项，保留父运行及兄弟对象；真正病历、运行、版本身份错误仍终止。
- 完成条件：新增合成回归通过并登记离线验收；平台验收全部通过；仓库根全量零失败/错误；删除 `fanref_acc_test`、`fanref_full_test`。
- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-fanref`；分支：`fix/per-object-reference-scope`；起始 HEAD：`3a3803f02532238ae75a115ddbab85279ea02fef`。
- 起始唯一非任务文件：未跟踪 `.codex-out/`，保留。
- Now：授权路径一致、引用局部降级、父层当前资格复核、指定离线测试。Later：用户另行授权的真实 s4 复跑。Not needed：模型/部署策略变更、服务重启、新基础设施、修改 skill 资产、commit/push。

## 独立核验与根因

直接 psycopg 连接业务库，每次连接后的首条 SQL 均为 `SET default_transaction_read_only=on`，仅 SELECT。没有通过应用配置导入读取 `.env`。

- skill：`2b37e769-dfcf-42e3-8e2c-32dddb510e1c`；精确测试版本：`3fb15a5f-9f71-476d-99f1-bbf9e3b195c2`。
- 父运行 `1adeb09c-78a3-4a89-a5c6-49f4734ba25b` 和子运行 `0d0dd920-494d-469d-8471-c5086950e29b` 均 failed，错误 `check_items_reference_access_or_content_changed`；另三个子运行 cancelled，错误 user_stop。子运行模型审计合计 11 条。
- 父及四个子运行 `options_json.kb_scope.doc_ids` 均为同三份指南：`26725c22-5e95-4d79-b1ec-5b071ecf6d58`、`3c5ba92b-8d35-4fab-a53c-bfec1e42d687`、`aca10e4e-a985-4f80-b899-b015fc591d19`。失败子运行的确认说明书目录只有 `c2ea8223-65e0-441e-8a64-9e748d6d1c80`，与指南不相交。
- `_clone_child` 通过 INSERT SELECT 复制精确版本、版本快照、输入、options 与运行目的；本问题并非漏继承指南快照。
- 普通 `search_skill_kb` 使用 `AuthorizationContext(kind='skill_run', persisted_run_id=子运行)`，gateway 取该运行精确版本及冻结 `kb_scope` 与当前可读绑定的交集。
- 原 `authorize_source` 却无条件进入 `label_catalog._host_read`，gateway 的 `purpose_pins` 优先返回确认说明书目录。合法指南因此落在错误授权集合外。
- 原代码把这个引用资格问题抛为 `ItemIdentityError`，调度器按 source_identity 终止父运行；父层 `reauthorize_child` 又把所有局部返回错误升级为致命错误。
- 新增真实窗口回执合成测试还复现了父层恢复回执的签名错配：窗口的角色标签是 reference，public receipt 的签名 source_kind 是 kb。恢复 public 字段时必须还原 kb，继续校验原签名，不能重签或跳过校验。

## 修复

1. 普通指南检索/读节引用按子运行原授权路径重新核验；确认说明书读卡宿主写入 `channel=confirmed_label`，只有该类窗口进入确认目录授权。channel 随宿主签名窗口快照持久化，不接收模型参数选择授权路径。
2. 每次重新解析当前权限与资料精确 scope，仍要求 receipt 的 exact scope 在授权集合内；撤权、projection/lifecycle 变化、projection 缺失均拒绝该引用，返回局部拒绝码，经唯一 `qualify_item` 出口变为需人工并记录 rejected_citations、citation_rejected 与缺失角色 gap。
3. 引用类补充资料的撤权、文件/页内容变化与未交付同样局部处理。跨运行、角色伪造、未冻结来源及病历材料本身失效仍抛身份错误；未知错误不降级吞掉。
4. 父层先验证原子运行封存签名、精确版本、输入与对象分母，再恢复宿主窗口、复核资料资格。发现局部失效时复用 `authorize_saved_sources` 和 `qualify_item` 生成父层 `reauthorized_report`，重算 floor、完成计数及状态。原子运行结果与原签名均不修改；父最终结果按当前投影封存，并记 `reference_revalidation`。
5. 保存项重新资格判定保留对象名称、检查标签和 origin，避免局部降级丢失宿主展示与来源元数据。

## 表格与整理文档核对

- 表格：`table_finding_evidence`、`evidence_floor_service`、`user_table_review` 对伪引用/未交付按 finding-local gap 降级；现有 `test_table_child_floor` 验证一条需人工不污染另一项。没有无条件 `_host_read` 的同类错配。
- 整理文档：`structured_table_result_service.qualify_table` 与 `document_section_organize.finish_section` 将未定位/未交付/结构缺口落在行级需人工，保留已提交行；主文档或 section identity 漂移维持致命。该路径的主文档身份不是可随意降级的外部规范引用身份。
- 这些路径纳入原平台验收；未扩展为新的跨 runtime 授权协议。

## 回归与验收

- 修复前新增初始 7 项回归：7 errors，复现指南被确认说明书范围排除、资格失效抛致命错误、父层投影缺失；日志 `/tmp/fanref-before.log`。
- 修复后新增 9 项引用范围单元回归 + 2 项 PG 父子调度合成回归：11 项通过；日志 `/tmp/fanref-new.log`。
- PG 合成试跑使用真实持久化子运行、对象调度、交付观察、结果封存/采纳；模型、指南检索/ACL transport 使用合成夹具，无真实模型调用。合法指南三对象共 12 项已核对；一个对象撤权后 4 项需人工、兄弟 8 项已核对，父及三个子运行均 success。
- 单对象普通执行失败的兄弟隔离沿用并执行 `FanoutEntriesPG.test_one_object_failure_isolated_and_other_objects_complete`；真正身份错误沿用并执行 `test_identity_failure_fails_parent`。
- 新模块 `tests.unit.test_per_object_reference_scope` 已登记 `scripts/acceptance/offline_manifest.json`；新增 PG 用例由该 manifest 既有 `FanoutEntriesPG` 入口收集。

指定平台验收：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/fanref_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
TEST_ISOLATION_REPORT_DIR=/tmp/fanref-acc-isolation \
bash scripts/acceptance/run_platform_acceptance.sh
```

仓库根全量：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/fanref_full_test \
TEST_ISOLATION_REPORT_DIR=/tmp/fanref-full-isolation \
PYTHONPATH="$PWD/backend" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py' -v
```

平台离线验收：退出码 0；787 项，失败 0、错误 0、跳过 0；耗时 148.678 秒。日志 `/tmp/fanref-acceptance.log`。隔离连接日志仅含 `fanref_acc_test`（3,706 次），被拦截网络请求 0。

仓库根全量：退出码 0；13,520 项，失败 0、错误 0、跳过 114；耗时 665.517 秒。日志 `/tmp/fanref-full.log`。新增引用模块的 9 项和新增 PG 2 项全部通过。跳过来自既有 opt-in 集成测试、私有历史证据缺失、已退役路径及宿主依赖等；没有为本次修复新增 skip，也没有启用真实模型验证。

全量隔离连接日志仅含 `fanref_full_test`（9,733 次），被拦截网络请求 0。日志中故障注入用例的业务 ERROR 及连接池析构警告不是 unittest failure/error；最终 runner 汇总如上。

清理：测试进程退出后，直接连接本机 `postgres` maintenance 库，依次成功执行 `DROP DATABASE fanref_acc_test`、`DROP DATABASE fanref_full_test`（未使用 FORCE）；查询 `pg_database` 确认两库均不存在。

最终 `git diff --check` 通过；HEAD 与分支均保持起始值；未 stage、commit、push。变更仅为：

- `backend/app/services/check_items_contract.py`
- `backend/app/services/material_blocks/label_sections.py`
- `backend/app/services/record_per_object_fanout.py`
- `backend/tests/unit/test_check_items_contract.py`
- `backend/tests/unit/test_record_per_object_fanout.py`
- `backend/tests/unit/test_per_object_reference_scope.py`（新增）
- `scripts/acceptance/offline_manifest.json`
- 本报告（新增）

用户原有未跟踪 `.codex-out/` 保留。

## 验证限制

未重新执行真实 s4，未修订历史失败运行；离线测试不证明真实模型的临床判断质量或下一次线上表现。没有调用/配置禁用模型，没有读取或打印 `.env`，没有重启服务、写业务库或 commit/push。
