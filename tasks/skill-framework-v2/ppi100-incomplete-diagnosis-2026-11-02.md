# 100 份 PPI 批量：没读完 / 部分完成 / 不能补跑 / “已完成 0” 根因与修复方案（2026-11-02）

数据：批次 fdb63f2d（main 3d3b67d17，v3 目录），技能 ae9587b5（方案只有入院记录原文，ledger_mode=not_applicable，开 record_finding）。
诊断只读结构字段（工具名、参数名、次数、时长、停止原因），未把病历原文交给外部模型。逐份清单：scratchpad inv/cases.tsv、inv/seq.py。

## A. 没读完 23 份（逐份核过）

| 原因 | 份数 | 根因 | 归属 |
|---|---|---|---|
| “连续读原文未记录发现”被叫停 | 8 | 模型一次回复里并发 9 个读原文；第 6 次后平台把同一回复里剩下的 3 个都算“拦截”，拦满 3 次立刻停，模型一次都没看到提醒（deep_agent_tool_runtime_service.py:5772–5790，按调用计数而非按回复计数） | 平台缺陷 |
| 同一工具连续重复被叫停 | 4 | record_finding 参数超限（quote/label/note 长度）只回“发现参数格式不正确”，不说哪个字段、多长，模型原样重试 5 次（skill_input.py:811–815） | 平台缺陷 |
| 同上 | 1 | quote 非逐字连续被拒 4 次（疑似换行/空白差异，待核） | 待核 |
| 同上 | 1（7b2c240f） | 同一文书同一页非连续读 4 次 | 模型读法 |
| 模型调用 60 次用完 | 4 | 模型每轮只调一个工具：逐条读医嘱行（23 次 read_original unit_id）+ 逐条 record_finding（23 次）；或长文书逐页续读 32 次 | 工具形状：一次只能读一条/记一条 |
| 累计输入额度用完 | 2 | 同上，轮次多→每轮重发全部上下文 | 同上 |
| 单次输入超限 | 2 | 用药清单翻 11 页 + 目录 9 次（81 个药）；资料检索结果堆积 | 同上+上下文不收缩 |
| 超时 900s | 1 | 长文书续读 19 页与记录交替，48 轮 | 同上 |
| 运行失败 | 1 | 模型接口读超时（The read operation timed out） | 偶发，应可重跑 |

## B. 部分完成 35 份

- 17 份正常收尾、模型已交结论，仅因调过用药清单：清单里每个药（含氨溴索等非 PPI）被登记成“必须逐个读原文”的台账行，没读就标“病历原文未交付，需补查”（skill_input.py:1115–1116 → 1312–1318）。这条规则是给逐药检查技能的，问题型技能（ledger_mode=not_applicable）不该有。#1266 默认开放用药清单后暴露。
- 其余部分完成 = A 中被叫停的份。

## C. 汇总“已完成 0”

check_result_completion.derive：技能无逐项清单（coverage_known=false）时，正常收尾也只记“覆盖待核对”，batch_counts 从不计入“已完成”。

## D. 不能补跑

batch_check_service.project_item:511：只有子运行 failed/pending 才 retry_available；被叫停的子运行状态是 success（带受限报告），所以没有补跑入口。

## 修复方案（平台通用，不改 PPI 技能内容）

1. 先记后读按“回复”计数：同一回复里被拦的读只算一次；连续 3 个回复仍不记录才停。被拦的读回明确提示。
2. record_finding 参数错写清楚：指出哪个字段、实际长度/取值、上限；quote 逐字比对容忍空白/换行差异（映射回原文真实区间，不放宽逐字要求）。
3. 减轮次：read_original 可一次读多个 unit_id；record_finding 可一次记多条。工具说明提示“同一文书的多条命中一次读”。
4. 问题型技能（无逐项清单）看用药清单不再生成必读台账行；逐药检查技能不变。
5. 状态口径：问题型技能正常收尾=“已完成”（附“覆盖由技能自述，无逐项清单”说明）；被叫停=“未完成（原因）”；不再出现“部分完成”。逐项清单技能保持现状。
6. 补跑：被叫停/失败的份可由用户点“补跑未完成的份”重新跑（新子运行，旧结果保留）。不做自动重跑（10-31 用户已否决自动重跑）。

验证：单测覆盖 1–6；后端全量；同 100 份重跑对比（读完 77 → 目标 ≥ 95，部分完成 35 → 0，汇总文字正确，补跑入口可用）。

## 核实修订（Codex）

核实基线：`fix/record-run-completion`，HEAD `3d3b67d17`。仅检查仓库代码与夹具，不读取密钥文件、不查询业务病历或运行正文。目标：修复通用工具交付、完成度和手动补跑，仓库夹具覆盖 1–6 并完成后端全量与前端类型检查。历史 100 份的统计沿用原诊断，受本任务数据约束不重新验证，也不执行真实批次重跑。

- A 属实（代码机制）：`deep_agent_tool_runtime_service.py:5772–5790` 在工具循环内累加拦截，单个回复可直接触发三次；`:5920–5945` 成功记录才重置。修订为每个模型回复最多计一次，读阈值仍为 6，成功记录会重置；批量读一次调用计一次读，按有界交付次数提醒。`:811–815` 的参数错误不说明具体字段。`skill_input.py:893–913` 才是 `finding_quote_not_literal` 比对点；原诊断中“疑似换行”的历史个案不能在禁止读取原文时证实，修复仅容忍 Unicode 空白，不改变标点、数字、大小写或语义，不使用模糊匹配。
- B 属实：`skill_input.py:1115–1116` 无条件将导航药品加入 expected，`:1312–1318` 再补未检查行。以冻结计划 `ledger_mode` 为准；`contracts.py:89–93` 已由 `record.medications` 推导并校验逐药模式，不另造技能分类。问题型仍保留导航对象与交付审计，导航不再创建必读药品台账。
- C 属实：`check_result_completion.py:263–269` 无分母进入 coverage_unknown，`:277–291` 单独统计。问题型已保存报告正常结束改为完成并附范围自述；所有受限停止/中断/失败仍未完成。逐项技能、表格 check_items/v1、检查器和规则表使用各自原有覆盖判断；缺失历史报告仍保持未知，不冒充完成。退场的是问题型“覆盖待核对”分支，其他无可核验报告的未知展示必须保留。
- D 属实且需连同执行端修改：`batch_check_service.py:511–512` 排除 success，`:749–751` 全成功直接返回；`prepare_item:276–293` 跳过成功项；`encounter_skill_run_launch.py:116–118` 也拒绝克隆 success。仅在用户手动 continue 的锁内克隆未完成子运行并更新 item，新旧运行都保留；后台恢复不自动克隆已成功的受限运行。`user_table_review.py:820–821,889–896` 同类排除受限成功项，按同一完成度规则补齐手动重跑；完整表格的预算收尾例外不变。

方案影响与边界：1–3 仅改变病历工具的交互与批量形状；多 unit 仍绑定同版、总预算不变，每个来源按既有分片与收据机制交付。批量发现最多 20 条，逐条验证和计数，失败不回滚其他成功条；trace 不记录参数原文，只记录字段名和错误码。4–5 仅针对未声明逐项清单的病历报告；不改任何业务技能内容、不放宽依据验证。6 不重跑已完成/仅需人工的项，不新增自动重试。Now 为 1–6 与夹具测试；Later 为经单独授权的真实批次对比；Not needed 为全局额度/模型/部署策略、自动重跑或上下文体系改造。优先文档引用的 `goal-2026-10-16.md` 在此基线不存在，本次按用户已批准的明确范围执行。

实现核对补充：

- `list_records` 的 `medication_order` 原本不在 `CATEGORY` 映射内，不会形成逐药 expected；本次不新增这个映射。真正需拦的是 `medication_list` 的导航登记。逐药计划和原有分类导航均保留。
- 批量读的 `unit_ids` 限定在目录工具的 `OriginalInput`，不修改普通 Chat 的旧 `ToolInput` 合同。一次批量读计一次读；重复检测仍按工具名和整组参数、同回复内去重后跨回复计数。PDF 复用单读计划、只为实际交付部分生成收据；快照沿用选中单元列表的收据续读，不扩大版本绑定。
- 历史问题型报告按冻结技能计划只读重投影，忽略导航产生的伪逐项义务，不重写旧报告。规则表沿用原状态和补跑规则；完整表格的预算收尾例外沿用原规则。
- 全量夹具揭示 `common_result_exit_service._patient_floor` 原先还用 `analysis_completion=partial` 承担“需人工核验”标记。正常问题型报告改为 completed 后，坏事实及依赖问题的局部拒绝可能丢失这个标记。因此在同批分离两者：资料准备缺口保存在 `material_coverage.needs_manual`，问题型的来源拒绝/报告缺口继续令 evidence floor 为 needs_manual；完成状态仍可为 completed。这是保持证据语义所必需的联动，不修改引用验证器、逐药台账或规则计算。
- 只读基线复核：将本次涉及的服务模块从 HEAD `3d3b67d17` 取到临时目录，复现原有 3 处断言失败（两个测试方法，说明书身份完整性方法含两个子用例）；与本次问题无关。分别为 `integration.test_label_catalog_pg.CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool` 的两个产品子用例，以及 `unit.test_chat_reference_retrieval.TestPiAndSpecializedIngress.test_pi_turn_freezes_explicit_reference_scope`。未修改这些模块。

验证结果（最终受测源码已核对哈希，无后续实现改动）：

- 相关 17 个模块：291 项通过，含单回复九读、三回复门禁、字段长度提示、空白容忍及真实区间、两种原文批量交付、批量发现逐条结果、导航/逐药隔离、冻结计划隐式模式推导、规则表行为不变、证据核验与完成度分离、两类批量手动补跑与旧结果保留、错误参数的完整 trace 观测路径脱敏。
- 最终后端全量：`PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'`（另显式设 `YXDP2_TEST_MODE=1`，阻止读取本地环境文件）。运行 14952 项，0 errors、3 failures、106 skipped，耗时 1287.955 秒；3 处失败均为上文已用基线独立复现的断言，没有新增失败。最终日志 `/tmp/record-completion-full-final.log`。
- 前端相关 DOM 测试：31 项通过；在 frontend 中复用主仓 node_modules，`npx --no-install tsc --noEmit --incremental false` 通过。后端包含的 Node 合同测试也复用主仓 agent-runtime/node_modules；未修改依赖声明或锁文件。
- 所有运行使用仓库合成夹具和隔离测试数据库。真实 100 份未重跑，真实模型的完成率/轮次/耗时及“≥95 份”目标未实测；这部分仍为 Later，不据单测宣称实测达标。
- 提交受沙箱限制：补充暂存最终验证记录时，Git 无法创建 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/.git/worktrees/yxdp2-wt-completion/index.lock`（Operation not permitted）。未创建提交，未推送；实现与测试已暂存，本文最终验证记录和此说明保留为未暂存改动，交由用户本地提交。
