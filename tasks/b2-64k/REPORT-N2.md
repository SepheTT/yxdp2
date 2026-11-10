# N2：背景记录无损分组

**N2_READY：无损编码与离线验收完成，可交 Claude 一次只读复审。** 定向测试通过；改后全量 16,169 项，10 failures、3 errors，全部失败用例及对应断言/异常已在未修改的 `8fd4033b1` 基线复现，新增失败用例为 0。全量仍非绿，N2 本身不代表三例 64K 真实运行放行。

MC00761 第一原分组页的背景由 14,062 降到 10,929 token。结合尚未由作者确认的 R1 15,290-token 情景，MC00761 两套材料的单对象首问与整页缺答补问均低于 47,616。MC03844 完整病程上界仍超限，不能以无损分组单独解决，也没有删背景或检查项来换容量。

## 编码规则与身份

- 新冻结使用 `background-rows/v3`；旧冻结的 v2 和缺字段原文路径保持原策略、原说明和原消息。既有 `packet_spec_hash`、`snapshot_hash` 和 `bound_content.background_encoding` 自动绑定 v3，无须新建身份协议。
- 沿原 `common / groups / text_parts / rows` 扩展可选 `value_groups`。同一公共属性、同一逐字模板内，**全部非时间字符串值相同**的多条记录才共享 `values`；`null` 是时间列占位，该组 `rows` 每行仍为独立 E 号加全部原始时间值。
- 不解析或改写日期；起止、执行、记录等标签继续在原模板中，原值和原角色一一对应。不排序、不合成日期区间、不推断连续过程、不去重来源行。相同日期/文本的多条 E 号均保留。
- 任一时间值空白、无可识别时间标签、或只有一条记录时，保留原 `rows` 的全部字段值，不进入共同值组。不同剂量、途径、频次、说明、否定、单位、字符串精度、模板或公共属性不会共享共同值；公共属性另按 JSON 类型区分 `true / 1 / 1.0`。
- 原文装得下仍发原文。仅超限时，v3 用冻结 tokenizer 比较原文、公共属性编码、模板编码和共同值分组，保留最终消息 U 更小的表示；都超限仍走原容量拒绝。v2 保留历史“首个装得下即停止”的策略，防止回放漂移。
- 解码继续返回每条原文和全部 JSON 证明路径：公共属性、模板、共同值和该 E 号行。既有 `validate_delivery` 证明源区间完整；`validate_manifest` 校验共享片段、精确原文、版本一致和 v3 全部背景公共元数据。补问直接复用同一冻结版本与 request owner。

说明沿原 INSTRUCTIONS 风格，只增加一句如何读取 `value_groups.values` 的时间占位及独立记录语义。

## 改动文件与目的

| 文件 | 目的 |
|---|---|
| `backend/app/services/packet_v2_background.py` | v3 共同值分组、v2 精确兼容、逐 E 号解码和证明路径 |
| `backend/app/services/packet_v2_input.py` | 冻结版本分流、原文优先后的最小最终表示选择、v3 manifest 共同值和公共属性核验 |
| `backend/tests/unit/test_b6b_background_grouping.py` | 可逆、时间/属性反例、共同值逐 E 号篡改拒收、公共属性拒收、补问和旧请求金样哈希 |
| `backend/tests/unit/test_b6b_background.py` | 适配 v3 多比较一个候选的计数断言 |
| `backend/tests/unit/test_b6b_background_pg.py` | 新冻结版本断言随编码 owner 更新 |
| `tasks/b2-64k/measure_n2.py` | 只读、零模型、同 tokenizer 和容量口径的可复算测量 |
| `tasks/b2-64k/N2-counts.json` | 脱敏逐页计数、消息/manifest 哈希及逐 E 号核验结果 |
| `tasks/b2-64k/REPORT-N2.md` | 本报告 |

生产代码仅修改上述两个现 owner；没有修改界面、`runtime_limits.pending_reason`、业务规则、参考范围、其他运行器或服务。

## 离线容量复测

`L = Σ tokenizer(message.content) + 64`；`U = ceil(1.02 × L) + 2,048`；`W = 64,000`、`O = 16,384`，门槛 **U ≤ 47,616**。tokenizer SHA-256：`5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42`。计数包含实际 v3 说明和消息包装。

R0 材料覆盖原 **19 个分组页、36 个单对象页**；另加实际运行 `14e3fd9b-78ec-4ba5-8589-8abd5c759706` 的 5 个原形分组、10 个单对象试算。合计 70 个页形、210 个现编码/新编码/补问请求均通过逐 E 号原文还原与 `validate_manifest`；新旧编码的全部 public 映射相同。现有 5 个已保存 R0 请求另外验证消息与 manifest 逐字/逐字段回放相等。保持 40 / 28 / 76 的目标分母，单对象仍包含全部 4 项。

下表均为**每种页形的最大 U**。R1 两列仅作估计：`L_est = L_new - 当前参考片段 token + 15,290`，再按同一公式得到 U；没有伪造已获作者确认的参考范围或实际发送请求。补问由现 `repair_targets` 生成“整页全部缺答”的完整原因和允许选项，未用空补问低估包装。

| 材料 | 页形 | 现编码 | 新分组 | 新分组＋R1 估计 | 同情景整页缺答补问 |
|---|---|---:|---:|---:|---:|
| MC00761-R0 | 原分组 | 57,508 | 54,345 | 48,089 | 49,154 |
| MC00761-R0 | 单对象 | 56,208 | 53,051 | 46,795 | 47,331 |
| MC01674 | 原分组 | 49,035 | 48,625 | 42,369 | 43,430 |
| MC01674 | 单对象 | 47,735 | 47,301 | 41,045 | 41,586 |
| MC03844 | 原分组 | 63,642 | 57,572 | 51,317 | 52,406 |
| MC03844 | 单对象 | 62,311 | 56,218 | 49,962 | 50,511 |
| MC00761-real-frozen | 原分组 | 57,350 | 54,187 | 47,931 | 48,996 |
| MC00761-real-frozen | 单对象 | 56,050 | 52,892 | 46,637 | 47,173 |

- MC00761 两套材料仍需现有单对象分页；原两对象分组加 R1 估计尚超限。单对象首问余量分别为 821 / 979，整页缺答补问余量为 285 / 443。
- MC01674 原分组加 R1 估计即可过门；不为表格一致强制拆页。
- MC03844 仍是完整病程原文上界：单对象首问缺 2,346，整页缺答补问缺 2,895。后续按 N3 用匹配版本的实际病程与作者确认参考范围复测，不扩大 N2 范围。
- “整页缺答”是现有补问机制的一个确定场景，不宣称涵盖所有格式错误组合；每次真实补问仍按最终内容计数并执行原容量门。

复算：仓库根运行 `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend:tasks/b2-64k /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-64k/measure_n2.py`。业务连接强制 `default_transaction_read_only=on`，Python socket connect/connect_ex 拒绝；只读取保存材料和规范快照，原文仅在内存，产物只有病案号、计数和技术身份/hash，不调用模型。

原 `/private/tmp/b2_64k_redesign_measure.py`、`b2_64k_redesign_counts.json` 本机已缺失，已询问保存副本；没有声称直接复用了不存在的文件。复测沿设计 4.3 的相同字面分组规则和现存 R0 只读准备/计数函数完成；现编码最大 U 与设计记录完全对齐。本实现保留单例完整行、不为单例增加共同值小组，计数比设计表再低约 200 U；因旧原型文件缺失，不能逐行归因或声称与旧原型逐字相同。

## 验证

- 初轮指定定向回归：203 项通过，覆盖 `test_b6b_background*`、`test_packet_v2*`、`test_bound_snapshot_session`、`test_packet_narrative_*`、`test_packet_material_selection*` 和 packet contract。
- 最终 codec/manifest/PG 定向：30 项通过（`/private/tmp/n2-final-focused.log`），覆盖空值、换行、前导零、否定、单位、精度、不同属性/模板/公共属性、缺时间、E 与原时间映射、非法共享结构、共同值对全部 31 条受影响 E 号分别拒收、公共属性篡改、原文优先、冻结计数最小表示、补问和 v2 四组金样。
- 旧请求金样来自修改前实际计算的 v2 首问/补问、原文/编码四种组合；消息与 manifest 哈希全部不变。
- 改后全量：**16,169 项，10 failures、3 errors、108 skipped**，耗时 2,536.074 秒；没有 N2 专属失败。新增 14 项测试与重建基线 16,155 项的差值相等。
- `git diff --check` 通过。

测试网络与 PostgreSQL 由现有 `tests.support.test_env` 隔离；全量、最终定向、基线和对照的连接审计分别只出现自身独立的 `pharmacy_review_n2*_test` 库，不写业务库。未调用模型、未重启现有服务、未改主仓、未提交；两项指定旧未跟踪产物保持不动。


### 全量基线与逐条对照

给定 `/private/tmp/hidebg-full-claude.log` 本机缺失；用户提供的 16,153 项、5 failures、1 error 只能作为旧摘要，无法直接逐条读取。以下核验使用**当前未修改的 HEAD `8fd4033b1`** 独立重建，原主仓、当前工作区 Git 元数据均未修改。

| 执行 | 项数 | 结果 | 日志 |
|---|---:|---|---|
| 修改前 HEAD 临时副本全量 | 16,155 | 24 failures / 130 errors / 109 skipped | `/private/tmp/n2-origin-full.log` |
| 补齐临时副本已有依赖链接和独立 Git 身份，重跑全部失败父用例 | 152 | 8 failures / 3 errors | `/private/tmp/n2-baseline-rerun.log` |
| 改后工作区全量 | 16,169 | 10 failures / 3 errors / 108 skipped | `/private/tmp/n2-full.log` |
| 改后全量失败的 12 个父用例，同序独立复跑 | 12 | 8 failures / 3 errors | `/private/tmp/n2-current-compare.log` |
| 同一清单在原始 HEAD、另一独立测试库复跑 | 12 | 8 failures / 3 errors；失败身份完全相同 | `/private/tmp/n2-baseline-compare.log` |

临时副本第一轮缺少原工作区已有的 `node_modules` 链接和 Git 身份，分别产生 TSX/模块缺失、`target_git_commit_required` / `git_ls_files_failed` 等环境错误。之后只在临时副本补齐：借用现有依赖，独立 `.git` 只读引用既有对象库，没有创建提交、改动真实 refs/index 或安装依赖。152 项重跑用于消除这些环境差异，**不把首轮环境错误当成主线逻辑失败**，也不把选项重跑表述为另一次全量通过。

下表覆盖改后全量的全部 10 failures、3 errors。相同用例和具体断言/异常在原始 HEAD 均有证据；全量特有的两项在两边同序复跑均通过，其原因只归为全量上下文相关，未推断具体根因，也未越界修复。

| 用例（模块 / 方法） | 改后全量 | 原始 HEAD 对照 |
|---|---|---|
| `test_agent_runtime_phase6_pg` / `test_default_host_snapshot_is_database_independent_and_preserves_structured_target` | F：宿主快照 dict 不同 | 原全量和同序复跑相同失败 |
| `test_label_catalog_pg` / `test_absence_completeness_is_request_scoped_for_record_and_tool` | 2 F：`label_unconfirmed` 与预期身份错误码不同 | 两个子例均相同失败 |
| `test_check_runner_label_package` / `test_no_configuration_and_environment_path` | F：Package 对象身份不同 | 原全量和同序复跑相同失败 |
| `test_patient_record_material_blocks` / `test_catalog_generated_and_save_validation_uses_same_definition` | F：`True is not false` | 原全量和同序复跑相同失败 |
| `test_pinned_chat_first_send_frontend` / `test_entry_handoff_and_unsent_draft_dom` | F：DOM 断言 `0 != 1` | 原全量和同序复跑相同失败 |
| `test_pinned_skill_stream_frontend` / `test_captured_stream_dom_and_accepted_attachment_cleanup` | F：DOM 断言 `0 != 1` | 原全量和同序复跑相同失败 |
| `test_record_per_object_fanout` / `test_reference_revocation_keeps_child_parent_and_sibling_results` | F：`12 != 8` | 原全量相同失败；两边同序复跑均通过 |
| `test_run_completion_persistence` / `test_all_production_source_writes_use_explicit_projection_boundary` | F：`batch_report_service.py:85` 未列写入边界 | 原全量和同序复跑相同失败；该文件在禁止修改范围内 |
| `test_table_check_items` / `test_forged_quote_and_foreign_object_are_local` | F：`citation_rejected` 缺失，实际 `object_original_not_for_object` | 原全量相同失败；两边同序复跑均通过 |
| `test_decision_runtime` / `test_table_batch_rules_are_explicitly_rejected_before_material_reads` | E：`SimpleNamespace.parent_run_id` 缺失 | 原全量和同序复跑相同异常 |
| `test_document_partial_ingest` / `test_canonical_ir_projection_and_persisted_raw_keep_exclusion_boundary` | E：视觉路由读取 `None.execute` | 原全量和同序复跑相同异常 |
| `test_kb_page_coverage` / `test_legacy_alignment_quarantine_is_detected_after_filtering` | E：同一视觉路由的 `None.execute` | 原全量和同序复跑相同异常 |

后端全量使用用户指定命令，仅增加独立测试库和隔离日志目录环境变量：`PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'`。本轮未遇需归因的新 PG 建表锁失败。与旧摘要的数量差异不能在旧日志缺失时猜测；本轮提交判断依据是当前 HEAD 的独立实测及逐项复现。

## 交审范围与剩余风险

Now：由 Claude 一次只读复审本 diff 的可逆性、旧 v2 金样、冻结/补问分流、共享片段证明与计数表；本轮未调用 Claude 或其他模型，也未 commit/push/merge。

Later：后续用同一医院模型对可容纳原文的小页做表示对照，核查时间、次数、否定与关键反证是否读对；可逆和 manifest 通过不能证明模型理解。R1 尚未确认、MC03844 仍有容量缺口，均不属于三例真实运行验收已通过。

Not needed：新增业务过滤、日期区间推断、模型摘要、服务/缓存/调度协议、检查方面拆页和大规模模型评测。

verdict：N2_READY
