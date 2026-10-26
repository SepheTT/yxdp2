# F6 实现报告

目标：仅修复补查语句噪声及表格行一跳转指，使真实目标行有机会进入现有证据交付和重判链路。完成条件为 A/B 行为及预算、身份过滤、一次重判、失败隔离均有离线测试覆盖。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-basisref`。
分支：`fix/check-runner-supplement-query-table-refs`。
起始及最终 HEAD：`3e44a4c5d50fa7706251ef3ec09656d302f29eb2`。起始工作树干净；未执行 Git 写操作。

## 变更及因果链

- `backend/app/services/check_runner/basis.py`：新增 `declared_identification_name`，仅返回已启用模块声明的 name 输入所绑定列的非空值；无值返回空串。原 `identification_name` 继续提供初始检索所需的原文前 80 字回退。
- `backend/app/services/check_runner/cells.py`：补查 query 删除 need 中全部完整的 `《…》`，仅追加已声明名称；不改 Cell.need、重判消息中的 need 或报告中的 need。同步更新系统提示和 submit_cells schema 对 need 的说明。
- `basis.py`：collect 和 supplement 均在普通依据完成 `_deliver` 后调用同一 `_follow_table_refs`。仅扫描这份实际交付文本快照，新增行不加入扫描队列，保证一跳。
- `backend/app/services/check_runner/__init__.py`：将宿主 warnings 传入交付和补查链路；新增统计有零值默认项。
- `backend/app/services/check_runner/report.py`：允许新增统计字段并校验非负整数、ref_added 不超本轮 added_basis、不超 ref_followed × 6；兼容已有四字段补查统计，旧报告仍可读。

## 一跳跟进的具体边界

1. 触发文本必须含 `表格行：` 或 `表题：`，且 locator.doc_id 非空。转指支持同、见、详见、参见、参照，最多 24 个非句末字符，整数表号、续表及全半角括号。
2. 每阶段按 `(locator.doc_id, 整数表号, 行首列值)` 去重，共用一次检索结果但保留每个触发 `(检查项, 对象)` 的归属。行首列值取“表格行：”后第一对列和值，无则为空。
3. query = 去除引导词的转指短语 + `表N` + 行首列值。每次请求 top_k=12，给文档和表号过滤留出候选空间；过滤后最多保留 6 个不同 source_ref。
4. 候选必须同一 locator.doc_id，且 `表题：` 或 `在“表 N …”中` 所示表号等于 N；续表可用。整数比较防止表1混入表12，正文提及表号不算表题。排除已有 source_ref，包括补查时已有的截断依据；原补查对截断依据的直接重交付逻辑保持不变。
5. 所有转指新增行合计再经 `_deliver`，独立 `REF_MAX_CHARS=4000`，按现有检查项和对象交织规则分配。原始依据及补查依据原预算不变，因此初始最多 20000+4000 字，单轮补查最多 8000+4000 字。
6. 编号按原依据首次出现顺序，再按转指候选首次出现顺序连续分配；补查接续已有最大 b 编号。只对真正交付的行计数。初始转指行若被截断，其编号照常加入 basis_gaps.truncated。
7. 仍调用原 kb_search，沿用其 source_ref 铸造及来源定位；没有旁路读取、手造 source_ref 或额外 LLM 调用。补查新增行在原有一次重判前加入，引用仍经原检查和投影出口。
8. 转指检索异常照 `_safe_call` 降级，保留原依据并写 `check_runner_kb_search_error`；取消和额度异常继续上抛，不被吞掉。

统计选择：初始阶段写入 `basis_gaps.ref_followed/ref_added`；补查阶段写入 `completion.supplement.ref_followed/ref_added`。ref_followed 为实际发起的去重转指检索数（含失败尝试），ref_added 为预算后实际交付的不同新增行数。补查 added_basis 包含直接补查行与转指行。

预算测试曾检出 `_deliver` 快路径返回原字典导致后续候选合并绕过预算的问题；已改为先复制已交付映射，再扩展候选映射。单转指和多转指共享预算测试均覆盖该路径。

## 测试与登记

新增 `backend/tests/unit/test_check_runner_supplement_table_refs.py`，18 项测试，夹具为虚构设备手册、设备参数及设备名称。已登记到 `scripts/acceptance/offline_manifest.json` 的“检查器定向检索与一次资料补查”组。现有 3 个测试文件仅同步新增统计的预期值。

覆盖：全部书名号标题去除、有/无名称列、need 原文保留、初始 query 不变、五类引导词、括号和续表、24 字边界、同文档/精确表号/去重过滤、每转指最多 6 行、单/多转指共享 4000 字预算、交付后触发、多对象归属、一跳上限、无转指零额外检索、失败 warning/取消、重判前交付及宿主报告统计与引用投影。collect 与 supplement 均覆盖。

执行结果：

- 常规 unittest discover 入口已尝试；在 tests.support.test_env 启动隔离 Redis 时，loopback bind 被沙箱以 `PermissionError: Operation not permitted` 拒绝，测试未开始。未连接或修改业务数据库、Redis，也未重启服务。
- 临时离线运行器 `/tmp/f6-run-tests.py`：禁用 dotenv 读取，跳过测试环境的 PG/Redis bootstrap，仅在该进程设置测试隔离标记，并禁止 socket 连接；依赖 PG 的类明确 skip。没有修改仓库测试环境实现。
- 最终执行：`PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python /tmp/f6-run-tests.py 'test*check_runner*.py'`。覆盖全部 18 个相关模块（包含聊天检查报告）；unittest 统计 **282 项，272 通过，10 跳过，0 失败/错误**，其中新增 18 项全部通过。日志：`/tmp/f6-final.log`。
- 聊天 DOM 原 tsx CLI 入口因 IPC listen 的 EPERM 失败；同一脚本通过 `node --import tsx src/components/chat/ChatView.check-runner.dom.test.tsx`。最终离线运行器只对该测试改用这个无 IPC 的等价入口，测试正文及断言保持原样。没有将原 CLI 入口记为通过。
- 修改生产文件 AST 解析、manifest JSON 与新测试登记校验、`git diff --check` 均通过。

受 PG/Redis 环境限制，未运行的 10 项：

- `test_check_runner_basis.SnapshotPGTests`：2 项。
- `test_check_runner_summary_export.TrialStatusPGTests`：1 项。
- `test_check_runner_table_object.TableObjectPersistencePGTests`：3 项。
- `test_check_runner_trial.TrialPersistencePGTests`：2 项。
- `test_check_runner_trial_prepare_pg.TrialPreparePGTests`：2 项。

## 完成边界

Now：A/B 实现、离线单测、登记和本报告完成。

Later：在可用的隔离 PG/Redis 环境执行上述 10 项及常规入口；在本机重新执行 old60，确认 ref_added 与 changed_cells 的真实变化。本次未执行真实检索、真实模型或 old60 重跑，离线通过不代表其改善幅度已实测。

Not needed：初始检索语句、检索层排序/标题加分、多跳、额外 LLM 调用、业务或具体文档特判，均无变更。

READY
