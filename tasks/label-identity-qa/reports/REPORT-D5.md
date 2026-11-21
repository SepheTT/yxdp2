# 里程碑 D5 验收

工作区 `feat/label-identity-qa`，基线 `b8791b86e`。按验收口径 A 收窄确定性发布边界。普通答复形式及默认关闭的 `SOURCE_QA_FIELD_IDENTITY_ENABLED` 延续原设置。测试使用主仓解释器，验证导入来自本工作区。未提交、推送、登录远端或调用真实模型。

## 逐项复核

| 项 | 改动和证据 |
| --- | --- |
| 1 文件级阻断 | 明确的身份字段缺口关联候选文件时，冻结直接移除该文件的全部分项。空分项保留冻结对象，执行路径在模型解析和资料读取前直接走 `finish` 发布缺口。厂家角色独立问、自由正文中的 400mg、单选规格和混合窗口均被拒。另一文件可正常发布。D4 未合并或部署，已删除 `restricted_excerpt` 及相关回填分支，无历史请求迁移。 |
| 2 表绑定 | 受理和整表读回共用 `bind_table`。表号唯一时，题名未命中其他表可采用数字绑定并显示实际表题。表 1 加表 2 真题名、匹配歧义和原件身份校验失败仍阻断。第 16 行原样发布实际表 1 的 S29 和 S37，分别是头晕 57 例和「其他」栏说明。说明段由原件同页的表后相邻位置及说明标签核对。 |
| 3 整表与单格 | 明确要求逐项枚举的题必须持整表读回回执，恢复 D3 门槛。单格和局部表行只允许选引用，由程序回填目标行和同版已核实的说明或表注。第 90 行 S38 错表在选引用和整表种子两路均被拒，自由正文覆盖声明也被拒。S32 可发布。第 50、57 行均未触发整表门槛。 |
| 4 引号与限定 | 引文在来源授权中维持屏蔽。引号外限定词可引用整体恰为登记值的途径、版别或库内企业角色。明确的「只看“皮下注射版”」发布皮下版缺口，表内备注中的「另查皮下注射版」不改变既定文件。六种引号来源反例通过。 |
| 5 摘录回溯 | 只有已验章节路径变化和标为 `heading` 的单元能停止回溯。第三块为普通段落或没有类型时，后选「静注本品。」仍带上「下列用法均禁止。」和节标题。缺引导句或标题时，最终发布缺口。 |

### 调整的既有用例

- `test_route_gap_does_not_disable_an_independent_question_for_the_same_product` 改为 `test_route_gap_removes_all_parts_for_the_same_file`，按新的冻结口径断言空分项。
- `test_independent_storage_subquestion_cannot_release_blocked_route_claim` 改为 `test_file_block_covers_independent_storage_and_all_specification_selections`，改验同文件只出缺口。增加混合窗口，并验证执行函数在没有模型路由时仍能发布缺口。
- `test_only_verified_role_subquestion_can_be_generated_and_published` 改验两个角色落在同文件时也只出缺口，覆盖复审另查贮藏反例。原 `test_role_pairs_in_separate_version_phrases_do_not_share_a_fact` 的异角色缺口放进该用例，保留下方双角色不能充当两版的断言。
- `test_named_table_binding_controls_ordinary_publication` 恢复明确要求全部项目时拒绝普通正文。新增收费目录单格回填与表号题名冲突用例。
- `test_excerpt_keeps_section_title_and_intro_across_complete_list_items` 增加形似标题的普通块和缺类型块，继续核对最终消息。

## 真实输入的发布回验

`check-publication.py` 用最终冻结件和已送达引用提交固定输出，走正式解析、发布前回验和 `finish`，数据库写入由测试替身接收。

| 行 | 实测 |
| ---: | --- |
| 16 | S29、S37 发布头晕 57 例和「其他」说明，展示实际表题，`answered`。 |
| 30、31、33 | 普通分项，可发布 50 mg 和 1/10 瓶、10 支、6 安瓿和 30 g。 |
| 38 | S3、S4、S5 回填完整的「应用强心苷期间禁止静注本品。」 |
| 50 | 原样发布 S26、S35、S42 三行，状态 `answered`。分级标准只以「关系未核实」的表注送达，正文未引用该注。 |
| 54、87 | 正常发布齐鲁和正大天晴各自持有人，及苑东持有和硕德受托生产。 |
| 57 | 正常发布对应版 S250、S252、S253 三行，覆盖 38、57、31。另一保留版本的表 3 是输注速率表，未引用。总结果为 `partial`。脚注 a 只以「关系未核实」送达，正文未引用该注。 |
| 90 | S38 被拒于只选引用与整表种子。自由正文「表1全部给药方案只有下列一项」被拒。选 S32 正常发布，`answered`。用真实表 2 题名与表 1 冲突重冻，最终正文只作澄清。 |

第 50、57 行均未追加整表提示。第 50 行的分级标准存在于第 3 页续表，当前没有把它绑定到前页选中的表行。第 57 行的 `a`、`b`、`c` 在同一表注内，当前没有分别核实标记。两个表注均保留为送达中的「关系未核实」原文，未纳入最终引用。整题 `answered` 与表注实际覆盖的验收口径已提交主会话裁定。

## 选材和送达

627 轮选材均为材料级回放，253 轮关联详情，194 轮有读取轨迹。校准总账输出如下。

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

最终 627 轮的目标集与 D4 逐轮相同。精确送达复算为 **315/349**，65 行中 51 行全部送达、12 行部分送达、2 行未送达。65 行的目标与逐字命中均与 D4 一致。第 66 行 3 份目标、13/13。最终输入估计 2,774–80,017 token，中位数 19,909。逐行对照、完整 ID 与两个重放产物均在工作区忽略目录 `test-results/milestone-D5/`。

## 测试及重放

```zsh
export PYTHONPATH="$PWD/backend" PYTHONDONTWRITEBYTECODE=1 LLM_MOCK_MODE=true
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
QA=/Users/ryan/.yxdp2/qa/label-feedback-20261120
RUN="$PWD/test-results/milestone-D5"
"$PY" -c 'from pathlib import Path; import app; assert Path(app.__file__).resolve().is_relative_to(Path.cwd()/"backend")'
"$PY" tasks/label-identity-qa/replay_resolver.py "$QA" --output "$RUN/replay-D5.jsonl"
python3 -I "$QA/dev/eval_ledger_targets.py" "$RUN/replay-D5.jsonl"
"$PY" tasks/label-identity-qa/replay_delivery.py "$QA" --targeted --identity "$RUN/replay-D5.jsonl" --output "$RUN/delivery-D5.jsonl"
"$PY" "$RUN/compare-delivery.py"
"$PY" "$RUN/check-publication.py" "$RUN/replay-D5.jsonl"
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
PYTHON_BIN="$PY" scripts/dev/test-affected.sh origin/main --workers 4 --timeout 3000 --report-dir "$RUN/affected-final"
```

定向 87 项通过。相关 779 项中 778 项通过、1 项跳过。109 项共享入口检查全部通过。早开的全量在离线对照发现选材差异后中断，清理了 5 个本轮专用测试库。最终代码经 `test-affected.sh` 退回全量后按 4 组重跑，耗时 1,082.006 秒。后端 17,916 项通过、154 项跳过。隔离项单独执行，2 项通过、1 项已登记错误、1 项已登记失败。前端、类型检查和运行时 214 条命令全部通过。最终回执为 `affected-final/summary.json`，临时依赖链接已移除。本轮遗留测试库和会话均为 0。

开放问法改写、普通答案对同版真实引用的语义误读仍属于口径 A 的已知限制。

第 57 行整体状态为 `partial`，第 50、57 行的表注均没有可发布关联凭据，原整题发布门槛未满足。已请主会话裁定是否接受按已核实表行验收并对表注列缺口。本轮保留该阻断和默认关闭的开关。

## D5b

> 主会话裁定（R7，口径 A 下的技术验收，已记录）：接受按已核实表行验收。第 50 行的分级标准、第 57 行的脚注 a 没有可核实的关联凭据，不发布，列为已知限制（漏答一个子问，按 R39 报数不阻断）；不要为它们新增续表或脚注标记的关联机制（Later）。

同版已送达的非表行引用，只有登记为表后说明或与所选表行同节时才会回填。丢弃其余非表行引用后，仍有正文则标 `partial`，正文照常回填。只选到被丢弃的引用时，走现有缺口发布。表外表行仍拒绝。模型的分项可选列表也隐藏与任何已送达绑定表行无关的非表行引用。

- 新增发布单测先复现两次 `source_qa_part_citation_outside_requested_table`，修复后覆盖混选、仅选未核实表注、混入表外行和保留已核实说明。定向 88 项通过。相关 780 项中 779 项通过、1 项跳过。
- 扩展 `test-results/milestone-D5/check-publication.py`。第 50、57 行的真实表注原本只以不可引用的上下文送达。固定答复测试使用原始表注、同版身份和测试编号，模拟模型同时选择表行与表注，执行解析及 `finish`。第 50 行只发布 S26、S35、S42，第 57 行只发布 S250、S252、S253，均为 `partial`。正文与只选对应表行时一致。第 16、30、31、33、38、54、87、90 行的发布核对继续通过。
- 用 D5 的选材结果复跑送达。65 行的目标和逐条命中与 D5 相同，仍为 **315/349**。产物为 `test-results/milestone-D5b/delivery-D5b.jsonl`。
- `PYTHON_BIN="$PY" scripts/dev/test-affected.sh origin/main --workers 4 --timeout 3000 --report-dir "$PWD/test-results/milestone-D5b/affected"`。选测脚本退回全量，耗时 1,087.561 秒。后端 1,403 个模块，17,917 项通过、154 项跳过。隔离项单独执行，2 项通过、1 项已登记错误、1 项已登记失败。前端、类型检查和运行时共 214 条命令全部通过。临时依赖链接和测试库已清理。

已知限制为第 50、57 行各缺一项表注子问。功能开关继续默认关闭。

## D5c

基线 `e2c1118b2`。补齐 closure5 的两项发布边界及部署透传。

- 已绑定表同时采用 D3 的动词加枚举词判据，以及 D5 的无动词明确枚举判据。「所有等级」一类列名跳过前一判据。收费目录两种语序均接受正确种子，普通正文或只选一行不能发布为完整结果。持完整读表结果才能实际发布两项匹配行。
- 同节说明和已登记的表后说明块如果无法回填完整摘录，逐条丢弃。混选时发布已核实表行并返回 `partial`，只选截断说明时发布缺口。表外行仍拒绝。
- `docker-compose.prod.yml` 的 `x-backend-env` 和 `.env.production.template` 均声明 `SOURCE_QA_FIELD_IDENTITY_ENABLED`，默认 `false`。Compose 5.1.0 以 `--env-file /dev/null` 和最小环境执行 `config`，核对未设置、显式 `true`、显式 `false` 三种输入。`backend` 和运行 `app.worker.WorkerSettings` 的 `worker` 均得到预期值。启用 `agent-runtime` profile 后确认仍使用 `network_mode: service:backend`，其自身的环境里没有这个后端开关。应用代码默认值仍为 `False`。

三个定向回归用例在修复前复现四处失败，同节说明和表后说明分别复现。修复后用主仓解释器和本工作区 `PYTHONPATH` 运行定向 97 项全部通过，含配置默认值和部署透传测试。相关单测 781 项中 780 项通过、1 项跳过。

627 轮选材目标与 D5 逐轮一致。`REGRESSED`、`NEW_WRONG`、`WORSENED`、`EXTRA_ADDED` 均为空，`STILL_INCOMPLETE=[3, 89, 90]`。65 行送达目标和逐条命中与 D5 完全一致，仍为 **315/349**。

`check-publication.py` 通过第 16、30、31、33、38、50、54、57、87、90 行的发布核对。第 50、57 行继续按单格路径处理。两类发布复现分别核对如下。

| 输入 | 第 50 行 | 第 57 行 |
| --- | --- | --- |
| 真实冻结件与实际送达引用 | S26、S35、S42，`answered` | S250、S252、S253，`partial` |
| 脚本另补发不可引用表注的测试别名并混选 | 丢弃 S323，仍只发布 S26、S35、S42，`partial` | 丢弃 S460，仍只发布 S250、S252、S253，`partial` |

两条表注在真实输入中都是不可引用的上下文。别名仅用于本地发布测试，重复提交时正文与真实行选取一致。D5b 接受的两个表注漏答仍列为已知限制。

`test-affected.sh origin/main --workers 4 --timeout 3000 --report-dir "$PWD/test-results/milestone-D5c/affected"` 退回全量并通过，耗时 1,119.108 秒。后端 1,403 个模块，17,918 项通过、154 项跳过。隔离项单独执行，2 项通过、1 项已登记错误、1 项已登记失败。前端、类型检查和运行时共 214 条命令全部通过。依赖链接已移除，复查本轮遗留测试库和会话均为 0。选材和送达重放及发布核对产物保存在 `test-results/milestone-D5c/`。

MILESTONE_D5_READY
