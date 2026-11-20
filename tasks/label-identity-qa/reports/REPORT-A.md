# 资料身份问答 · 里程碑 A 交付

在 `feat/label-identity-qa @ c1212569af2b30e5f60443293a541b137f6f7167` 完成设计、默认关闭的认名原型、627 轮新旧对照和药师反馈影响盘点。新策略在普通资料问答创建时按字段认准并冻结文档版本。正式确认仍走原有管理入口。

交付见 [设计说明](DESIGN-A.md)、[影响盘点](IMPACT-A.md)、[对照重放工具](tasks/label-identity-qa/replay_resolver.py)、[逐轮结果](tasks/label-identity-qa/replay-A.jsonl)。

## 验证

基线和改后均从工作区根运行，用主仓解释器和工作区 `PYTHONPATH`。每次检查模块文件都指向当前工作区。基线 46 个测试模块，执行 611 项，610 通过、1 跳过。改后增加 1 个模块和 16 个新用例，执行 627 项，626 通过、1 跳过。附加共享入口 6 个模块共 109 项通过，覆盖受控摘录、对话分流、补充说明书来源、资料选定、说明书工具及病历增强核验。

```bash
export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-labelid/backend
export PYTHONDONTWRITEBYTECODE=1 LLM_MOCK_MODE=true
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
"$PY" -c 'from pathlib import Path; import app.services.agent_composable_delivery_service as m; assert Path(m.__file__).is_relative_to(Path.cwd()); print(m.__file__)'
"$PY" -m unittest $(rg -l 'agent_composable_delivery_service|source_qa|label_catalog|document_identity' backend/tests/unit -g 'test_*.py' | rg '/test_(agent_composable|composable_|document_composable|explicit_label|label_(title|catalog|qa_|section)|document_(identity|file_identity)|source_qa_|source_recognition|selected_copy_title|l7_label)' | sed 's|/|.|g;s|\.py$||' | sort)
"$PY" -m unittest backend.tests.unit.test_agent_controlled_excerpt_native_service backend.tests.unit.test_chat_composer_policy backend.tests.unit.test_agent_label_qa_source backend.tests.unit.test_packet_target_selection backend.tests.unit.test_check_runner_label_lookup backend.tests.unit.test_patient_record_sourceqa_enhanced
"$PY" tasks/label-identity-qa/replay_resolver.py /Users/ryan/.yxdp2/qa/label-feedback-20261120 --output tasks/label-identity-qa/replay-A.jsonl
git diff --check
```

单测还核了冻结哈希、陈旧或伪造锚点、同页规格标题和字段值的顺序校验、医保收费目录与检查规程各自的表号绑定。测试覆盖的是离线逻辑与适配器，真实 PostgreSQL、原文送达、最终分项发布和临床答复仍待对应入口验收。真实模型调用 0，测试机登录 0，提交 0，推送 0。

## 回放结果

| 证据等级 | 轮数 | 认名变化 | 计入原型发布保护后的变化 |
|---|---:|---:|---:|
| 精确重放 | 0 | 无可计数 | 无可计数 |
| 材料级回放 | 627 | 205 | 298 |

材料级中 626 轮适用新策略，1 轮增强核验继续按旧策略对照。完整目标集合改变 182 轮；49 轮从澄清变为继续，38 轮从继续变为澄清；另外有澄清细节变化和部分缺口。各项可重叠。加入发布消息里的历史轮次 ID 后，共联到 253 份详情，194 轮含读取轨迹。8 轮能从输入或发布记录恢复显式选定 ID，其中 1 轮的选定含清单外 ID。材料级获知的是当前文档标题、字段、原文与部分历史引用。627 轮都缺可完整重建的当轮冻结范围或身份卡快照。

药师 22 条记录对应 59 条候选关联，去重后 53 轮。按原题、出处与材料回放判断，2 条可保持、0 条有充分材料预计失去正确来源、57 条材料不足。这 57 条仍有回归可能，其中包括反馈链接只有旧拒答或未答全的会话。无法从本轮算出真实错误拒答率、正确率、自动结论率或真实回归数。

| 必测情形 | 结果 |
|---|---|
| 达雷妥尤皮下注射，授权只含静脉资料 | 单份夹具和材料范围内均无合格目标，以途径缺口结束。 |
| 艾地苯醌简化版 | 该轮继续采用 `df9f133c`；材料含两处原文明示简化版。单测另验证缺正文版别会澄清。 |
| 甲乙厂家和明确生产企业 | “只看甲厂，不用乙厂”只选甲；同一产品并列两个明确厂家按两项。把苑东列为达比加群的生产企业被拦，硕德通过材料核对。 |
| 甘精胰岛素利司那肽 I／II | 分别绑定 `60f69afd`、`dee354a7`；显式 I/II 组合按两项核对。 |
| 包装量与事件量 | 每瓶总量 100ml 归包装，误输约 3000ml 归给药事件。 |
| 玻璃酸钠珠海联邦、成都普什 | 实题 29 轮各绑定一份 `c549605d`、`1d0445f7`。 |
| 万高、苑东 | 万高 `5f519bae` 和苑东 `6e205b75` 的文件点名均通过，依据是文件定位加该文件中的产品依据。 |

## 交审核

- 开关维持默认关闭。当前原型会在生成前拦住需分项发布或含部分身份缺口的请求。按回放材料，开启时预计有 163 轮触发此保护。主会话决定继续完整分项发布时，按已冻结文档和版本接线及验错引，再评估开启。
- 38 轮材料新增澄清要优先核原文和实际选定范围。例如常州千红与南京健友的达肝素同题已正确拆成两个生产企业条件，现有导出只能看到身份卡产品字段，没有相应角色的可核原文证据，原型保留两项缺口。下一轮需用实际锚点与授权范围区分材料缺失和误拒答。
- 药师复测的 57 条不足项需补确切轮次和相应发布引用；如仍拿不到，放行证据应改用固定夹具及用户同意后的真实复测。回放读了同目录随校准补充的 173 份资料窗口，并按材料级计数。
- 回退只需保持或恢复 `SOURCE_QA_FIELD_IDENTITY_ENABLED=false`，新的普通请求即走旧路径。里程碑 A 已交主会话审核。

MILESTONE_A_READY
