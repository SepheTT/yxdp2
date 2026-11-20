# 里程碑 A2 · 找资料验收

范围为工作区 `feat/label-identity-qa`，基线 `c1212569af2b30e5f60443293a541b137f6f7167`。验收对象是普通资料问答的目标文档，使用 86 题校准总账的最终登记轮。完整回放见 [replay-A2.jsonl](tasks/label-identity-qa/replay-A2.jsonl)。原 A 回放保留供对照。

## 根因与改动

| 校准行 | 核实的根因与修正 |
|---|---|
| 53–55、58、62、65、79–80、84、88 | A 的名称索引以卡片或正文名称为入口。齐鲁艾曲泊帕、阿斯利康耐信、八宝丹、吡贝地尔、标成北京京卫的完整版、戈舍瑞林、阿斯利康达格列净的卡片缺通用名，或识别的字面与标题冲突。新增受边界限制的完整标题检索，找回这些文档。标题候选仅进入导航，身份未核的绑定显式标为 `navigation_only`。第 53 行优先执行后句“依据齐鲁版”的点名，前句“两家生产”仍是背景。 |
| 12 | “达格列净片（10mg）”在本题指向文件，后面问持有人、生产企业、贮藏等元信息。A 把 10mg 强制作为正文规格等值条件，材料中的带计量基准字段不能通过比较。A2 用标题的独立 10mg 标记定位利泰尔，冻结的是文件标记。明确要求规格作为条件的夹具维持正文核验，浓度和包装也继续严格比较。 |
| 75 | 同族三个剂型曾共享整个句子的厂家候选。混悬液通用名 OCR 为“布洛芬涅悬液”，胶囊又有两份文件。把各名称后的厂家和规格标记绑定到各自文件，保留两份胶囊、混悬液和注射用浓溶液，共 4 个文档 ID。正文规格仍按各自原文核实。 |
| 76、77 | 复合包装名称中的斜杠和 OCR 错字，使旧的最长匹配只识别到短名“地屈孕酮”。先以完整复合名称定位文件，再解释该文件下面的问题成分。两轮均仅定位到 `e4155821`，原误入的达芙通 `af0d3119` 已排除。检验规程的组合名称使用同一边界。 |
| 86 | 勃林格殷格翰的通用名识别损坏，文件名只有英文。该文件有同一原文窗口内的中英文标志，且英文完整词组在该文件名出现。用它导航到该文件，并保留苑东。标志只用于导航，企业角色仍要正文。 |
| 59 | 完整标题匹配后，旧的有效候选一度被较长文件名遮住。两份原文各自给出相同通用名和相同批准文号，按这两个字段保留两份候选。不同文号及未核读的同名文件不能靠此规则进入。 |

本轮也核对了伴随用药和制剂单位。第 57、90 行的用药组合成分仅当作题干背景。名称或包装单位不会冒充企业。晚一子句写出的年份版、简化版、型别或途径继续走字段核对。材料重放新增读取 `extra_chunks.json` 中的 446 个窗口，补到 ω-3 鱼油与成都苑东布洛芬。身份未核、分项待发布或部分缺口的请求仍由默认关闭的原型保护，在读取和生成前结束。

## 校准总账验收

A 基线有 13 行退步、14 行改善和 2 行错来源，已用原脚本复现。以下为 A2 运行同一脚本的原始输出。

```text
38 ('ok', 'ok')
14 ('clarify/none', 'ok')
6 ('partial', 'partial')
6 ('ok+extra', 'ok+extra')
5 ('ok', 'ok+extra')
5 ('ok+extra', 'ok')
3 ('clarify/none', 'ok+extra')
3 ('clarify/none', 'clarify/none')
2 ('partial', 'ok')
2 ('partial', 'clarify/none')
1 ('clarify/none', 'partial')
1 ('wrong', 'ok')
REGRESSED []
IMPROVED [16, 17, 22, 31, 32, 33, 34, 41, 46, 47, 49, 56, 59, 70, 72, 76, 77, 82, 83, 85]
NEW_WRONG []
```

86 题均关联回放。A 的 14 个改善行全部保留，A2 共 20 行改善。总账中药师标为复测正确的 22 行，A2 找全预期来源 21 行，其中 14 行目标集完全一致。第 3 行仍只匹配到三份中的两份，清单上剩余文件名将“缬”写成了“曲”，当前材料未给出可用的该名称身份依据。本轮按总账判断当前找资料能力，历史动作和复测原答复仍须用各自当时的证据核对。

## 测试与命令

相关单测执行 635 项，634 项通过、1 项跳过。原 A 版的必测例继续通过。新增 8 项覆盖缺卡标题导航及权限、标题规格与正文规格的区别、后置版别和途径、同族多剂型配对、复合包装和检验规程、同通用名同文号的独立出处、中英文导航与企业角色、待核身份的执行保护。另有 109 项共享入口检查通过。

```bash
export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-labelid/backend
export PYTHONDONTWRITEBYTECODE=1 LLM_MOCK_MODE=true
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
"$PY" -c 'from pathlib import Path; import app.services.source_qa_identity_service as m; assert Path(m.__file__).is_relative_to(Path.cwd() / "backend"); print(m.__file__)'
"$PY" -m unittest $(rg -l 'agent_composable_delivery_service|source_qa|label_catalog|document_identity' backend/tests/unit -g 'test_*.py' | rg '/test_(agent_composable|composable_|document_composable|explicit_label|label_(title|catalog|qa_|section)|document_(identity|file_identity)|source_qa_|source_recognition|selected_copy_title|l7_label)' | sed 's|/|.|g;s|\.py$||' | sort)
"$PY" -m unittest backend.tests.unit.test_agent_controlled_excerpt_native_service backend.tests.unit.test_chat_composer_policy backend.tests.unit.test_agent_label_qa_source backend.tests.unit.test_packet_target_selection backend.tests.unit.test_check_runner_label_lookup backend.tests.unit.test_patient_record_sourceqa_enhanced
"$PY" tasks/label-identity-qa/replay_resolver.py /Users/ryan/.yxdp2/qa/label-feedback-20261120 --output tasks/label-identity-qa/replay-A2.jsonl
python3 -I /Users/ryan/.yxdp2/qa/label-feedback-20261120/dev/eval_ledger_targets.py tasks/label-identity-qa/replay-A2.jsonl
git diff --check
```

## 剩余风险

- 627 轮均为材料级回放，缺历史冻结范围或逐轮版本和身份卡快照。目标层通过的范围以校准脚本的三项指标为准。目标集完全命中 60 行，全覆盖带额外候选 14 行，部分命中 7 行，空目标 5 行。第 84 行 10.8mg 文件属于同名额外待核候选，3.6mg 表格仍须在对应原文内核对。第 89 行无可用皮下版本，保持途径缺口。
- 627 轮中有 112 轮含仅导航候选，包括齐鲁艾曲泊帕和芬吗通等 OCR 有损的文件。下一阶段核对该文件本身的身份与正确章节后，才能完成分项交付和引用回验。默认关闭开关的回退方式保持可用。
- 真实 PostgreSQL、原文送达与生成答案留待相应入口验收。本轮真实模型调用 0，远端登录 0，提交 0，推送 0。

MILESTONE_A2_READY
