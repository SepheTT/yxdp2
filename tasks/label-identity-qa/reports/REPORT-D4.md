# 里程碑 D4 验收

工作区 `feat/label-identity-qa`，基线 `77c45339b`。本轮处理 `astra/code-closure3.md` 提交的确定性结构问题。操作均在本机，使用主仓解释器并检查导入来自本工作区。问答开关保持默认关闭。

## 逐项复核

| 项 | 修复与实测 |
| --- | --- |
| 1 字段终点 | 方括号只认可已登记字段和正式章节标题。未知括号内容留在值段内。【给药途径】后的「【不适用于本品】」使整段无法签发途径。三块「【生产企业】／甲厂。／【原生产企业，现已变更为乙厂】」走真实 `LiveEvidence` 读回，正式卡和相邻补证均未签出甲厂，该版本没有进入可作答目标。正式的【禁忌】仍能结束前一字段。 |
| 2 摘录上下文 | 按同版、同节和相邻的原文序号回溯，保留节标题及支配后续内容的引导句。只选「静注本品。」时，正式发布函数收到四块连续原文和四个引用。分别缺标题、缺引导句时，发布的是缺口，无引用。另测了带冒号的引导句。 |
| 3 引号内的来源 | 源指令解析跳过引号内的引文数据。固定复现使用六种引号，备注里的另查均未增开利多卡因文件。发布只出现丙泊酚文件。引号中的文件名仍可作为引号外指令的并列对象，第 66 行三份目标及 13 条摘录全部保留。 |
| 4 表约束 | 受理时按同版原件解析表号或表题，把表及其续表成员冻入分项。普通正文和只选引用的结果均检查所引表行。医保目录的表 2 行被拒，普通正文仅引表 1 行时，实际发布为 `partial` 并显示「未按整表筛选，可能不完整」。整表结果仍须满足读表回执与组归属，D3 以前的无标记冻结件继续沿用原契约。 |
| 5 被阻断子问 | 同一版既有版别缺口又有独立可答子问时，改用程序回填。按已放行子问的章节或字段标签验证所选原文。混合自由正文被拒，单独选规格原文也得不到引用。实际消息只带密封保存的原文和皮下版规格缺口。第 30、31、33 行仍为普通分项。 |
| 6 许可词表 | 补全九种已登记问法，沿用同版、同条件原文门槛。包括「可否皮下注射」在内的九种问法均实测，只有贮藏原文时，最终结果为 `insufficient`，无肯定给药结论。 |
| 7 回放口径 | 移除缺精确导出时由历史章节名推定的严格字段回退。保留同版原件的完整字段读取。只切换回放工具的该项回退做对照，剔除 15 份资料的 16 条字段，627 轮中目标集变化为 0。 |

## 选材与送达

`replay-D4.jsonl` 共 627 轮，均为材料级选材回放。253 轮关联详情，194 轮包含读取轨迹。验收脚本原文如下。

```text
42 ('ok', 'ok')
21 ('clarify/none', 'ok')
8 ('ok+extra', 'ok')
6 ('partial', 'ok')
4 ('ok+extra', 'ok+extra')
2 ('partial', 'partial')
1 ('ok', 'ok+extra')
1 ('wrong', 'ok')
1 ('clarify/none', 'clarify/none')
REGRESSED []
IMPROVED [16, 17, 22, 31, 32, 33, 34, 35, 41, 42, 43, 44, 45, 46, 47, 49, 56, 59, 66, 70, 71, 72, 76, 77, 81, 82, 83, 85]
NEW_WRONG []
WORSENED []
STILL_INCOMPLETE [3, 89, 90]
EXTRA_ADDED []
```

对比 D3，627 轮中 1 轮的目标集变化。会话 `2a3d391d` 的第 1 轮先点名广东嘉博丙泊酚资料，随后引用其混合稀释表题。D4 保留点名文档，去除 D3 增开的 3 份资料。该轮未被选入总账验收。完整 ID 在 `selected-changes-D4.json`。

`delivery-D4.jsonl` 逐字命中 **315/349**。65 行中 51 行全部送达、12 行部分送达、2 行未送达。对照 D3，每行目标集、每条摘录的命中均相同。估计 2,774–80,017 token，中位数 19,909。

| 行 | D3 / D4 目标集 | D3 → D4 命中 |
| ---: | --- | ---: |
| 28 | 一致 | 4/4 → 4/4 |
| 30 | 一致 | 1/1 → 1/1 |
| 31 | 一致 | 2/3 → 2/3 |
| 33 | 一致 | 5/5 → 5/5 |
| 35 | 一致 | 6/6 → 6/6 |
| 38 | 一致 | 2/2 → 2/2 |
| 41 | 一致 | 4/4 → 4/4 |
| 42 | 一致 | 7/7 → 7/7 |
| 54 | 一致 | 7/7 → 7/7 |
| 64 | 一致 | 4/4 → 4/4 |
| 66 | 一致，3 份 | 13/13 → 13/13 |
| 67 | 一致 | 6/6 → 6/6 |
| 68 | 一致 | 9/9 → 9/9 |
| 73 | 一致 | 3/3 → 3/3 |
| 75 | 一致 | 5/13 → 5/13 |
| 81 | 一致 | 13/13 → 13/13 |
| 87 | 一致 | 4/4 → 4/4 |

用这些送达的真实冻结分项、实际引用编号及固定答复走正式解析与发布渲染。第 30、31、33 行仍可分别发布 50 mg、1/10 瓶，10 支，以及 6 安瓿、30 g。第 38 行回填完整的「应用强心苷期间禁止静注本品。」第 54 行分别引用齐鲁和正大天晴版持有人证据。第 87 行使用分别署名的同版字段，答复苑东持有、硕德受托生产。全程离线，未调用模型。

## 测试命令与回执

```zsh
export PYTHONPATH="$PWD/backend" PYTHONDONTWRITEBYTECODE=1 LLM_MOCK_MODE=true
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
QA=/Users/ryan/.yxdp2/qa/label-feedback-20261120
RUN="$PWD/test-results/milestone-D4"
"$PY" -c 'from pathlib import Path; import app; assert Path(app.__file__).resolve().is_relative_to(Path.cwd()/"backend")'
"$PY" tasks/label-identity-qa/replay_resolver.py "$QA" --output "$RUN/replay-D4.jsonl"
python3 -I "$QA/dev/eval_ledger_targets.py" "$RUN/replay-D4.jsonl"
"$PY" tasks/label-identity-qa/replay_delivery.py "$QA" --targeted --identity "$RUN/replay-D4.jsonl" --output "$RUN/delivery-D4.jsonl"
"$PY" "$RUN/compare-delivery.py"
"$PY" "$RUN/check-publication.py"
"$PY" "$RUN/audit-material-fallback.py"
"$PY" -m unittest backend.tests.unit.test_source_qa_field_identity backend.tests.unit.test_source_qa_partitions \
  backend.tests.unit.test_source_qa_target_delivery backend.tests.unit.test_document_table_result
related=("${(f)$(rg -l 'agent_composable_delivery_service|source_qa|label_catalog|document_identity|document_section_attribution|document_source_reading_service' backend/tests/unit -g 'test_*.py' |
  rg '/test_(agent_composable|composable_|document_composable|explicit_label|label_(title|catalog|qa_|section)|document_(identity|file_identity|retrieval_boundary|section_attribution|source_read|table_)|source_qa_|source_recognition|selected_copy_title|l7_label)' |
  sed 's|/|.|g;s|\.py$||' | sort)}")
"$PY" -m unittest "${related[@]}"
"$PY" -m unittest backend.tests.unit.test_agent_controlled_excerpt_native_service \
  backend.tests.unit.test_chat_composer_policy backend.tests.unit.test_agent_label_qa_source \
  backend.tests.unit.test_packet_target_selection backend.tests.unit.test_check_runner_label_lookup \
  backend.tests.unit.test_patient_record_sourceqa_enhanced
PYTHON_BIN="$PY" scripts/dev/test-affected.sh origin/main --workers 4 --timeout 3000 --report-dir "$RUN/affected"
```

定向 84 项通过。相关 776 项中 775 项通过、1 项跳过。109 项共享入口全部通过。受影响脚本退回全量，以 4 组执行后通过，耗时 1,073.686 秒。后端 1,403 个模块，17,913 项通过、154 项跳过。4 个隔离项单独执行，2 项通过、1 项已登记失败、1 项已登记错误。前端、类型检查与运行时合计 214 条命令全部通过。回执为 `affected/summary.json`。临时依赖链接与本轮测试库均已清理，结束后复核无全量测试会话。

完整目标 ID 与逐字命中比较见 `defense-D4.json`、`compare-delivery.log`。重放产物与日志在工作区忽略目录 `test-results/milestone-D4/`。

## 待裁定范围

未登记的开放问法和普通分项对真实引文的语义误读，继续等验收口径裁定。本轮验证了确定性归属与正确答复发布。真实模型运行留待主会话。

MILESTONE_D4_READY
