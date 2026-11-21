# 里程碑 A3 · 找资料验收

A3 在 `feat/label-identity-qa @ c1212569af2b30e5f60443293a541b137f6f7167` 完成找资料修正。627 轮完整对照见 [replay-A3.jsonl](tasks/label-identity-qa/replay-A3.jsonl)。原总账运行结果仅剩第 39 行需要主会话裁决，此外是本轮约定保留的第 3、89、90 行。

## 根因与修正

| 校准行 | 核实的根因与 A3 结果 |
|---|---|
| 42 | A2 将文件指称里的“50%·20ml”拆出一个 50%，要求正文规格等值。A3 在明确连接厂家文件名的指称中同时比对两个有序标记，唯一定位中国大冢 `d2a64a26`，正文产品名也能核实。显式以规格筛选的请求继续核原文，两个标记都参与判断。 |
| 45 | 两份的完整标题只差空格，文件 SHA 不同。A2 把它当作厂家称呼歧义直接结束。A3 保留 `048d72c4` 和 `e470af12` 各自的文档和版本绑定。 |
| 71 | A2 把切换剂型场景中的“口服”当作独立途径筛选，又让同族弱名去重盖掉了另一种已点名剂型。A3 各自定位缓释片 `b6075fd3` 和浓溶液 `4e084053`、`df4d978d`，其中缓释片与海南标题的浓溶液保留待核身份。场景括注未成为正文途径凭据。明确把给药途径作为选材条件时仍须正文证据。 |
| 43 | “另一份同名同剂型说明书（江苏华阳，10ml:5g）”是一项独立来源。A3 各自绑定津药和平 `d1a2ace6` 与江苏华阳 `6c364514`，第二项不继承第一项的厂家或规格。 |
| 44 | 一处药名后列了两份资料的称呼，A2 单独匹配品牌时扫描到了另一剂型的候选。A3 在题干指定剂型内用“思美泰”和“北京双鹭”分别定位 `d26d64c0`、`1f30702a`。公共 0.5g 是题干背景，两份资料的企业角色及元信息以各自正文为准。 |
| 66 | 两个详细文件名后面的“另有一份华中药业0.4g版本”是第三份来源。A3 保留两份江西亿友，同时绑定华中 `d8fb3d7c`。 |
| 81 | 已知全名的末尾独立标识允许有无括号两种写法。SP、TPF 的字符各自保留，分别定位 `197ac04e`、`2ac912eb`。检验规程夹具走同一边界。 |
| 35 | 瑞阳 `c544bac5` 与沈阳双鼎 `303c81ea` 的身份字段均为 5ml:5mg。双鼎第 1 页的 `[规格]`（`kbc_6d354fbc8b6408d7c5e72b06a0bff9b6be079282`）和独立 `5ml:5mg` 原文（`kbc_a81d540b71c540208d9a00962f4f867019ed684d`）与字段相符。材料适配器现可核对完整比例规格，不再仅识别单个数值。两家各自列入。导出缺原文连续坐标，仍按材料级计数。 |
| 39 | 题内引用的裸名曾把已点明的注射液范围放宽到口服文件。A3 只在同一产品的完整剂型确已出现时收住其裸名复述。seq5 精确定位江苏华阳和津药和平，排除河北武罗口服。seq1 和 seq13 都只定位点名的江苏华阳。 |

改动集中于 `source_qa_identity_service.py` 的称呼解析、独立分项与去重，以及 `replay_resolver.py` 的比例规格证据读取。新增用例位于 `test_source_qa_field_identity.py`。开关默认关闭，导航、当次认准、正式确认各自保留原有权限与证据条件。

## 原总账验收输出

复现 A2 得到 `WORSENED [44, 71]`、`STILL_INCOMPLETE [3, 35, 39, 42, 43, 44, 45, 66, 71, 81, 89, 90]`。加严脚本对 A3 的原始输出如下。

```text
38 ('ok', 'ok')
17 ('clarify/none', 'ok')
7 ('partial', 'ok')
6 ('ok+extra', 'ok+extra')
5 ('ok', 'ok+extra')
5 ('ok+extra', 'ok')
3 ('partial', 'partial')
3 ('clarify/none', 'ok+extra')
1 ('wrong', 'ok')
1 ('clarify/none', 'clarify/none')
REGRESSED []
IMPROVED [16, 17, 22, 31, 32, 33, 34, 35, 41, 42, 43, 44, 45, 46, 47, 49, 56, 59, 66, 70, 71, 72, 76, 77, 81, 82, 83, 85]
NEW_WRONG []
WORSENED []
STILL_INCOMPLETE [3, 39, 89, 90]
```

A2 的 20 个改善项全部保留，新增 8 项，合计 28 项。86 行中 68 行目标集完全命中，14 行找全但带额外候选，3 行部分命中，1 行空目标。

## 第 39 行裁决

原总账的 `intended_documents` 包含江苏华阳与津药和平，`excluded_documents` 已排除河北武罗。脚本按 `last` 取 seq13，其题干点名“江苏华阳的硫酸镁注射液”。预期答案明确把两厂家全覆盖绑定到未点厂家的 seq5。给 seq13 加入津药和平会越过用户点名的文件范围。

同一 A3 回放、同一验收脚本，另用临时总账副本仅把第 39 行的验收轮切到 `complaint_turn` seq5。原总账与脚本为只读输入。诊断输出如下。

```text
38 ('ok', 'ok')
17 ('clarify/none', 'ok')
7 ('partial', 'ok')
6 ('ok+extra', 'ok+extra')
6 ('ok+extra', 'ok')
5 ('ok', 'ok+extra')
3 ('clarify/none', 'ok+extra')
2 ('partial', 'partial')
1 ('wrong', 'ok')
1 ('clarify/none', 'clarify/none')
REGRESSED []
IMPROVED [16, 17, 22, 31, 32, 33, 34, 35, 41, 42, 43, 44, 45, 46, 47, 49, 56, 59, 66, 70, 71, 72, 76, 77, 81, 82, 83, 85]
NEW_WRONG []
WORSENED []
STILL_INCOMPLETE [3, 89, 90]
```

主会话需确认用 seq5 验两个厂家，并把 seq13 保留为点名一家时的断言。原总账的这项冲突决定本轮 verdict。

## 测试与命令

相关单测执行 642 项，641 项通过、1 项跳过。新增 7 组覆盖顺序文件标记与规格硬条件、同名异版本、切换剂型、后置来源、两份文件称呼、非药品的括号标识、同剂型多厂家与裸名复述。原 7 组必测反例继续通过。附加共享入口 109 项通过。

```bash
export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-labelid/backend
export PYTHONDONTWRITEBYTECODE=1 LLM_MOCK_MODE=true
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
"$PY" -c 'from pathlib import Path; import app.services.source_qa_identity_service as m; assert Path(m.__file__).is_relative_to(Path.cwd() / "backend"); print(m.__file__)'
"$PY" -m unittest $(rg -l 'agent_composable_delivery_service|source_qa|label_catalog|document_identity' backend/tests/unit -g 'test_*.py' | rg '/test_(agent_composable|composable_|document_composable|explicit_label|label_(title|catalog|qa_|section)|document_(identity|file_identity)|source_qa_|source_recognition|selected_copy_title|l7_label)' | sed 's|/|.|g;s|\.py$||' | sort)
"$PY" -m unittest backend.tests.unit.test_agent_controlled_excerpt_native_service backend.tests.unit.test_chat_composer_policy backend.tests.unit.test_agent_label_qa_source backend.tests.unit.test_packet_target_selection backend.tests.unit.test_check_runner_label_lookup backend.tests.unit.test_patient_record_sourceqa_enhanced
"$PY" tasks/label-identity-qa/replay_resolver.py /Users/ryan/.yxdp2/qa/label-feedback-20261120 --output tasks/label-identity-qa/replay-A3.jsonl
python3 -I /Users/ryan/.yxdp2/qa/label-feedback-20261120/dev/eval_ledger_targets.py tasks/label-identity-qa/replay-A3.jsonl
python3 -I /Users/ryan/.yxdp2/qa/label-feedback-20261120/dev/eval_ledger_targets.py tasks/label-identity-qa/replay-A3.jsonl /tmp/yxdp2-a3-ledger-seq5.json
git diff --check
```

## 剩余边界

- 第 3 行需要修正资料命名或补录原文身份，错字文件仍为缺口。第 89、90 行缺皮下 1800mg 文件。第 89 行明确写了皮下，保留澄清。第 90 行题干未点皮下，找得到的来源仍只有静脉版，它不能作为皮下 1800mg 的证据。
- 627 轮均为材料级回放，涉及识别缺损的候选按待核身份处理。原文送达、分项发布及答案正确性需在对应入口验证。真实模型调用 0，远端登录 0，提交 0，推送 0。

NOT_READY
