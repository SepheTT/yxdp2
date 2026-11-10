# B6b 交付报告

结论：c＋e、规则 3/4、新版本同类背景首次建议已实现；无模型调用、无业务库写入、无服务重启、无 Git 提交。MC03844 在原四类范围内保留全部 708 个结构片段，最坏单对象判断页 U 从 UTF-8 276,664 / 本地 tokenizer 107,804 降到 116,072 / 47,892。

基线：`feat/b2-background-repr`，`32b7dd242`。未访问或修改 `yxdp2-wt-b2-count`，`packet_v2_capacity.py` 无改动。接线沿现有逐项检查 v2 / check_items 台账和作者确认流程；未创建业务 skill、规则、服务或运行器。

## 完成条件与根因

- 原实现“所有已读行进入每页”，却用 `related_members()` / `detail_id` 关联决定缺口，成员、读取、发送与缺口归属不一致；现在用一个 `required-source-rows/v1` 结果贯穿四步。
- 原实现逐背景行重复长内部号、角色字段、标题和字段标签；现在保留全部原值与出处，以 E 号回指宿主映射，仅提取可逐字还原的重复格式。
- 原来源目录把“支持的全部类别”当成默认背景；现在新草稿首次建议目标同类全部记录，已有作者确认的 `background_source_ids` 取并集。C4 自由文字只显示，不推断类别。

## 实现与边界

1. `background-rows/v2`：所有背景共用外层 `common` 一次；相同正文格式共用 `text_parts`，每行发送 E 号与原字符串值。格式不同或不适合提取的行使用完整原文。不做数值、日期、空值、否定、精度或换行归一化；原文中的业务编号保留。内部 `object_ids` 留在 host_map。目标原行格式、目标×检查项分母及计算 operands 的 `evidence_refs` 合同保持原有行为。
2. 通过原 `count_request()` 比较最终完整 messages：原格式、仅共用外层、外层＋正文共用；包含编码说明的开销。严格更短才采用，持平/变长回退原格式。冻结计数器、包装 allowance、margin、页准入和输出预留未改。
3. `sent_manifest/v2` 覆盖共享公共字段、标题/字段标签、该行全部原值的实际 JSON 路径与字符区间。解码后逐字验证 public.text == material.text，验证材料哈希、原文区间完整覆盖及引用资格；经原 `mark_sent()` / send_window / 来源授权链才登记送达。没有把宿主原文直接假报为线上 JSON 的连续原文。
4. 新冻结快照带 `background_encoding`，经 `BOUND_FIELDS` 进入绑定、保存与恢复身份。历史冻结快照保持缺省旧分支；`sent_manifest/v1` 仍按原规则校验，保留旧条目顺序和精确 manifest 哈希。新格式变长时也使用 v1 原格式回退。
5. `required_sources` 保存每对象成员、原因、原区间、已读/缺失成员。页取成员并集，同一物理片段只发一次；同文但不同出处仍独立。显式无背景时，其他检查对象不再自动进入当前页；补问重新取所需对象的并集并准入。
6. 必需背景读取失败、部分区间、不可靠来源、共享 unit 的读取失败、枚举不完整均传播到依赖它的对象×检查项。不再以有关联 `detail_id` 才算受影响。必需原文缺失时，宿主形态证明也不能把该项记为完成；独立对象继续运行，原分母保留。
7. 旧生成版本的确认范围与内容不改；历史运行按旧冻结表示恢复。再次发起运行时冻结新表示，但继续使用该版本原有范围。保存的作者选择与首次建议分开，未批量把旧四类版本改成同类。
8. 前端只复用原卡片/引用样式：背景卡旁展示 C4 facts/limit 原话供作者加减，说明全程范围；预览分别显示全病历非目标背景数、每条对象还会参考多少条，注明最终以试跑为准。没有时间窗、相关度排序或额外确认弹窗。

当前十题 C4 schema 只有自由文字；已有结构化类别绑定复用保存的 BridgeConfirmation，不新增文字分类机制。成员依赖来自已有冻结 source sets，计算/形态证明的来源成员全部保留，`related_members()` 仅继续用于原计算和形态证明。

## 只读长度重算

每份病历枚举全部检查对象，每对象包含全部检查项，取最坏页。表中均为 `U=ceil(1.02×L)+2048`，包含原计数器的 64 包装 allowance，**不是原始 token 数，也不含输出预留**。原保存运行冻结的是 UTF-8 上界；择短按该冻结口径，本地 tokenizer 仅对同一最终 messages 离线对照，未写入任何批准配置。

| 病案号 | 计数口径 | 修前原范围 | 修后原范围 c＋e | 新版本同类范围反事实 a＋c＋e |
|---|---|---:|---:|---:|
| MC03844 | UTF-8 上界 U | 276,664 | 116,072 | 67,412 |
| MC03844 | 本地 tokenizer U | 107,804 | 47,892 | 25,859 |
| MC00761 | UTF-8 上界 U | 791,361 | 326,253 | 61,473 |
| MC00761 | 本地 tokenizer U | 326,309 | 148,777 | 21,071 |
| MC03997 | UTF-8 上界 U | 1,409,909 | 496,632 | 261,417 |
| MC03997 | 本地 tokenizer U | 545,041 | 205,155 | 101,486 |

- MC03844：run `645c70f0-1bcf-487c-9a77-83eaa746cb8c`，19 对象×2 项，使用完整保存的准备结果，含原有病程；原范围 708 个结构片段，修前修后均为 708。同类反事实为 350 个。
- MC00761：run `aa73440c-9a37-4e8d-a930-6f8f99f59614`，10 对象×2 项；没有保存完整准备结果。表中为不可变快照的结构原行＋冻结规则所组成的**部分页**，不含尚未取得的完整病程整理及其最终包装；完整判断页长度未知。原范围 2,173 个片段前后不变，同类反事实 390 个。
- MC03997：run `e439f0a2-cb3d-4ed8-b870-61a5cb858a65`，25 对象×2 项；同样只重算结构原行＋规则部分，完整判断页长度未知。原范围 4,132 个片段前后不变，同类反事实 2,180 个。
- 同类列是保留原规则、已有病程，仅改变类别成员的离线反事实；没有生成或保存新的业务版本，不代表作者已确认或专业上足够。不以旧实验叙述冒充当前缺失的病程，也不宣称三份均已通过真实容量或判断验收。
- 三份均核验原始快照、转写单元和目录不可变产物。连接设置 `default_transaction_read_only=on` 并实查 `transaction_read_only=on`，结束 rollback；HTTP send 在重算进程中禁用。只输出聚合数量，无患者原文。
- tokenizer SHA-256：`5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42`。资产仅作本地离线对照。

机器结果：[lengths.json](lengths.json)；复算脚本：[recount_readonly.py](recount_readonly.py)。测试原始日志：[单测](tests-unit.log)、[PG](tests-pg.log)、[前端](tests-frontend.log)；验证摘要：[verification.json](verification.json)。

## 改动文件

| 文件（相对仓库根） | 作用 |
|---|---|
| backend/app/services/packet_v2_background.py（新） | 无损编码、还原、共享字段和最终 JSON 区间 |
| backend/app/services/packet_v2_required_sources.py（新） | 必需成员结果、页并集、原区间送达覆盖 |
| backend/app/services/packet_v2_input.py | 读取与缺口归属、页选择、择短、两版 manifest 校验 |
| backend/app/services/packet_v2_contract.py | 编码身份随绑定内容保存；未改计数实现 |
| backend/app/services/per_check_packet_contract.py | 新运行冻结编码身份 |
| backend/app/services/authoring_runtime_bridge.py | 同类首次建议＋已有绑定；共用预览成员规则 |
| backend/app/services/patient_record_snapshots.py | 全部支持类别不再等于默认背景 |
| frontend/src/components/skill-studio/authoring-v3/BridgeGeneratePanel.tsx | C4 原话、全程说明、两种预览数量 |
| frontend/src/lib/api.ts | 可兼容旧响应的逐对象 background_count 类型 |
| backend/tests/unit/test_b6b_background.py（新） | 无损、版本、精确 v1 哈希、回退、并集、引用、缺口/分母 |
| backend/tests/unit/test_b6b_background_pg.py（新） | 私有 PG 实送/引用/恢复与背景缺口阻断宿主完成 |
| backend/tests/support/packet_v2.py | 明确历史快照与合成必需成员夹具 |
| backend/tests/unit/test_authoring_runtime_bridge.py | 新默认建议、显式绑定并集 |
| backend/tests/unit/test_authoring_runtime_bridge_pg.py | 逐对象预览数量；无生成 run 断言限定当前技能/版本，排除其他合成夹具已有 run 的干扰 |
| backend/tests/unit/test_b2_junction1_pg.py | 按还原后的背景行核对数量，兼容两版表示 |
| backend/tests/unit/test_packet_v2_fixes.py | 栏目缺口测试提供已读结构原行，避免空读取夹具混入无关缺口 |
| frontend/src/components/skill-studio/authoring-v3/BridgeWorkspace.dom.test.tsx | C4 原话与类别增减、两种数量的 DOM 验证 |
| tasks/b2-bgrep/ | 本报告、脱敏聚合计数、复算脚本、测试日志 |

## 验证命令与结果

Python 使用主工作区已有虚拟环境；本工作区 frontend/node_modules 是指向现有依赖目录的本地忽略链接。PG 测试只写 `pharmacy_review_b6b_unit_test` / `pharmacy_review_b6b_test` 及各测试私有 schema，使用测试隔离的 Redis 和 HTTP/模型替身；没有连接业务模型。

```bash
B6B_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
# B6B_TEST_DSN 指向本机专用 *_test 库，不得使用业务库。
TEST_PG_DSN="$B6B_TEST_DSN" PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/b6b-pycache "$B6B_PY" -m unittest \
  backend.tests.unit.test_b6b_background \
  backend.tests.unit.test_packet_v2 \
  backend.tests.unit.test_packet_v2_fixes \
  backend.tests.unit.test_packet_v2_gate_contract \
  backend.tests.unit.test_packet_v2_capacity \
  backend.tests.unit.test_b2_fix10 \
  backend.tests.unit.test_b2_fix11 \
  backend.tests.unit.test_authoring_runtime_bridge -q

TEST_PG_DSN="$B6B_TEST_DSN" PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/b6b-pycache "$B6B_PY" -m unittest \
  backend.tests.unit.test_b6b_background_pg \
  backend.tests.unit.test_packet_v2_pg \
  backend.tests.unit.test_packet_v2_transport_pg \
  backend.tests.unit.test_authoring_runtime_bridge_pg \
  backend.tests.unit.test_b2_junction1_pg \
  backend.tests.unit.test_b2_r1_chain_pg -q

(cd frontend && npm run test:b2-bridge)
(cd frontend && ./node_modules/.bin/tsc --noEmit --incremental false)
PYTHONPYCACHEPREFIX=/tmp/b6b-pycache "$B6B_PY" tasks/b2-bgrep/recount_readonly.py
git diff --check
```

| 检查 | 结果 |
|---|---|
| 相关后端单测 | 87/87 通过（其中新增 B6b 合同测试 13 项） |
| 相关 PG/运行链测试 | 66/66 通过（含新增 PG 送达/恢复/缺口验证） |
| 前端 B2 DOM/API 测试 | 64/64 通过 |
| TypeScript | exit 0 |
| 只读三份重算 | 完成；完整页/部分页边界如上，模型调用 0 |
| git diff --check | 通过 |

定向覆盖包括 CRLF/LF、空字符串、空字段与文字 null/None、前导零与小数精度、重复标签、不同格式与不同出处、共享标题/值/角色/区间篡改、悬空 E 号、错误对象原文角色、计算来源 E 号、实际消息漂移、短页回退、冻结计数器偏好、页并集与补问、无背景不混入其他对象、缺口传播及未完成分母。PG 验证经真实宿主送达登记、来源授权、保存台账和恢复；模型响应由进程内替身提供，不是模型质量验收。

## Now / Later / Not needed

- Now 已完成：无损表示、同一必需集合、来源缺口统计、新草稿默认建议、最小前端和本轮测试。
- Later：时间窗、可选材料排序；真实模型对新表示的理解/判断验收；另行获准完成 MC00761/MC03997 准备后核完整页。均未纳入本轮。
- Not needed：修改业务规则、放宽证据权限、缩分母、按容量删必需背景、新执行器、新资产服务、修改分词器计数实现。

没有提交、推送、部署、业务库写入或业务服务重启；没有保存患者原文或密钥。B6B_READY 仅指本轮无模型实现及本地合同验证，不表示临床/模型效果验收。

verdict：B6B_READY
