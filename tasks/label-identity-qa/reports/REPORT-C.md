# 里程碑 C：送达离线验收

补录凭据已齐。65 行原文已核的验收题中，52 行送达全部摘录、7 行部分送达、6 行未送达。共送达 290/349 条摘录，改前为 237/349。已认准并进入阅读的文档送达了全部所需摘录。剩余 13 行缺的 59 条摘录都来自 B 路径仅定位、尚未认准的资料。A/B/C 类 53 行中 41 行全送达，仍未达到总账要求，开关保持关闭。

## 根因与改动

| 验证项 | 证据与处理 |
| --- | --- |
| 多份全文共抢 600 段，失败一起回退 | 原有整组探测和回执确实只能表示全体通过。C 先按文档、点名的项目保留证据，再分别用实际组装的消息准入全文。放不下的保留已交付的章节和片段。600 改为单份全文的上限。第 48 行 601 段，走章节即可送达 7/7 条，无须提高上限。 |
| 章节定位和回退预算 | 旧普通路径限 24KB、每查最多 5 段或 12KB，且全局只保留 4 个章节锚点。C 复用授权版次内的章节定位和结构边界校验，向前后枚举完整章节。不带括号的项目名也参与定位。原文不存在可靠边界的项目，按该文档原文中的字面命中、上下文及同表内容补读。第 48 行实际输入含整节，第 64 行含两个点名事项的原文。 |
| 第 4、6、7、12、14 行，单份低于 600 段 | 当前版基线中第 4、14 行已能整份交付，原轨迹是全库范围且没有全文准入记录。第 6、7 行 544 段，第 12 行 531 段，基线整份组装分别为 213,032、212,966、215,132 字节，超过 208,000 字节准入线，估算 83,110、83,099、83,888 tokens。C 保留结构语义，用紧凑 JSON 打包，五行均全送达。 |
| 第 5、8 行，整份视图漏段 | 用确切冻结投影复核，第 5 行两份历史投影分别只有所需 2 条中的 1 条，第 8 行历史投影含 3 条中的 2 条。当前版对应 2/2、3/3，包含第 8 行的生产企业标题。补录确认凭据到位后经同一读取守卫复现整份送达。C 以不可变投影清单枚举，在网关读回后逐段对版次、位置、原文及哈希；不从其他投影补历史空缺。 |
| 第 75 行布洛芬 | 原轨迹可读范围 1,661 份，实际整组探测四份共 451 段，组装需 131,011 tokens、596,788 字节，回退仅读 572 字节。C 送达苑东版 5/5 条；B 回放另外三份只定位，8 条摘录因身份门禁未进入输入。 |
| 第 57 行脚注 | 网关把独立表注归为 `unknown`，旧整份读取跳过其引用；行模型视图可带已有行注。C 逐行核验同一文档版次、表 ID、原行标记、脚注索引，另把实际投影的脚注原文送达供核对。两份原文的目标注分别在表 3、表 4；原文都粘连 a、b，送达时标「关系未核实」，不给原行引用使用。 |
| 第 50 行引用后缀 | 两份原始输出都因 `[S25, S45注]` 稳定触发语法拒绝。历史 S45 是第 3 页表行，保存摘要无法验证其行注绑定。C 只在原行的唯一匹配脚注实际进入这次输入时归一到已签发 S 编号。跨表、重复标记、未显示或无绑定仍走既有纠正流程。该题现行输入送达 4/4，原始输出不能据此追认。 |

混合回执按最终输入标「全文 / 片段 / 未读」。同名版次使用 B 的分项编号和标题。整节要求有经校验的原文边界、完整成员清单，并实际送达每个成员。药品说明书、医保收费目录和检查规程使用同一套原文定位和版次校验规则。策略只随新建普通资料问答冻结，增强核验、病历问答、技能工具和已冻结请求沿用原有读取规则。

- [送达规划](backend/app/services/source_qa_target_delivery.py)负责原文清单读取、按项目分配、容量准入和最终输入回执。[问答执行](backend/app/services/source_qa_service.py)在冻结策略开启时接入，并继续用已有来源签发和发布前回验。
- [章节定位](backend/app/services/document_retrieval_gateway.py)和[边界核验](backend/app/services/document_section_attribution_service.py)为 C 提供已核实的精确路径。[冻结策略与引用契约](backend/app/services/source_qa_contract.py)、[分项发布](backend/app/services/source_qa_partitions.py)和[模型视图](backend/app/services/source_qa_model_view.py)约束脚注显示和归一。旧路径沿用原有参数和默认值。
- [新增用例](backend/tests/unit/test_source_qa_target_delivery.py)覆盖开关冻结、非药品规程的全文与章节混合、最终输入裁剪及补查回执、裸项目定位、多份资料的身份隔离、医保资料的相近投影反例、同页同标记表注和已签发后缀。

## 取数与重放口径

- 当前 100 个版本、历史冻结 3 个版本，共 515 个原件。103 份 IR 的规范化 JSON 哈希通过。10 个版本记录有补录标记，其中 7 份当前文档有生效操作。17 项草稿修订均有草稿哈希和确认事件。第 5、8 行的 5 条摘录实际通过了该版次的补录读取守卫。
- 选取总账 `chunk_verified` 且非 D 类的 65 行，使用总账最后一轮和 B 认名目标。当前版重放以导出的精确 parse/projection 工作，校验补录、读回及签发来源，调用实际 `generation_messages`。只用本地只读适配提供授权范围和 SQL 行。C 已认准路径直接读取精确投影，回放显式禁止通用检索。改前路径使用离线字面排序代替通用检索，旧排序、历史冻结范围及对话上下文仍属材料级。历史轨迹用于核对根因，实际可重放的投影才进入本表。
- 只计同文档实际进入输入的原文。结构化表行以实际送达的行和 chunk ID 核对。独立表注以精确 chunk ID 和逐字文本核对，另记不可引用的关系状态。没有可发布分项的轮次生产路径会给出缺口，本表中的 tokens 为离线构造空证据提示的估算。
- 初轮原文字节最多 120,000，保留 4,096 字节补查余量。组装消息初轮准入不超过 208,000 字节及 85,000 tokens，保留 12,000 字节输入余量、4,096 tokens 生成上限和 360 秒截止时间。C 本批最高实测 203,301 输入字节、77,705 估算 tokens、113,975 原文字节。真实 tokenizer 和生成完整率留待 35B 验证。

逐行依据见 [改前](tasks/label-identity-qa/delivery-C-baseline.jsonl) 和 [改后](tasks/label-identity-qa/delivery-C.jsonl)。

| 行 | 类别 | 轮次 | 改前 | 改后 | 改后 tokens |
| ---: | --- | ---: | --- | --- | ---: |
| 3 | C | 13 | 未送达 0/5 | 送达 5/5 | 62,003 |
| 4 | C | 45 | 送达 3/3 | 送达 3/3 | 4,623 |
| 5 | F | 81 | 送达 2/2 | 送达 2/2 | 10,597 |
| 6 | C | 5 | 送达 3/3 | 送达 3/3 | 76,327 |
| 7 | C | 9 | 部分送达 2/5 | 送达 5/5 | 76,335 |
| 8 | F | 13 | 送达 3/3 | 送达 3/3 | 31,775 |
| 9 | B | 1 | 送达 2/2 | 送达 2/2 | 12,860 |
| 12 | C | 37 | 未送达 0/7 | 送达 7/7 | 77,705 |
| 14 | C | 5 | 送达 3/3 | 送达 3/3 | 46,213 |
| 15 | B | 5 | 未送达 0/2 | 未送达 0/2 | 2,706 |
| 16 | A | 1 | 送达 4/4 | 送达 4/4 | 8,678 |
| 17 | A | 1 | 送达 6/6 | 送达 6/6 | 39,541 |
| 19 | E | 125 | 送达 3/3 | 送达 3/3 | 13,143 |
| 20 | F | 1 | 送达 3/3 | 送达 3/3 | 7,337 |
| 21 | B | 5 | 送达 3/3 | 送达 3/3 | 17,796 |
| 22 | E | 33 | 送达 3/3 | 送达 3/3 | 25,396 |
| 23 | C | 1 | 未送达 0/4 | 未送达 0/4 | 2,728 |
| 24 | A | 29 | 部分送达 2/3 | 送达 3/3 | 63,220 |
| 26 | C | 1 | 送达 6/6 | 送达 6/6 | 35,122 |
| 27 | E | 1 | 送达 4/4 | 送达 4/4 | 17,690 |
| 28 | E | 5 | 送达 4/4 | 送达 4/4 | 22,878 |
| 29 | C | 33 | 送达 4/4 | 送达 4/4 | 54,622 |
| 30 | E | 1 | 送达 1/1 | 送达 1/1 | 54,711 |
| 31 | A | 17 | 部分送达 2/3 | 部分送达 2/3 | 7,336 |
| 32 | A | 1 | 送达 4/4 | 送达 4/4 | 26,269 |
| 33 | A | 1 | 送达 5/5 | 送达 5/5 | 9,838 |
| 34 | A | 1 | 送达 4/4 | 送达 4/4 | 21,382 |
| 35 | A | 1 | 送达 6/6 | 送达 6/6 | 17,812 |
| 36 | A | 1 | 送达 2/2 | 送达 2/2 | 42,702 |
| 37 | A | 5 | 送达 4/4 | 送达 4/4 | 7,300 |
| 38 | A | 9 | 送达 2/2 | 送达 2/2 | 39,541 |
| 39 | E | 5 | 送达 11/11 | 送达 11/11 | 19,751 |
| 41 | A | 25 | 送达 4/4 | 送达 4/4 | 14,886 |
| 42 | A | 45 | 送达 7/7 | 送达 7/7 | 8,104 |
| 43 | B | 13 | 送达 8/8 | 送达 8/8 | 19,880 |
| 44 | B | 1 | 送达 9/9 | 送达 9/9 | 33,587 |
| 45 | A | 45 | 送达 3/3 | 送达 3/3 | 11,520 |
| 47 | A | 45 | 送达 3/3 | 送达 3/3 | 9,645 |
| 48 | C | 17 | 部分送达 4/7 | 送达 7/7 | 11,833 |
| 49 | B | 9 | 未送达 0/20 | 未送达 0/20 | 2,740 |
| 50 | E | 57 | 部分送达 3/4 | 送达 4/4 | 37,505 |
| 54 | C | 5 | 部分送达 4/7 | 部分送达 4/7 | 34,550 |
| 55 | A | 5 | 部分送达 3/4 | 部分送达 3/4 | 34,530 |
| 56 | A | 1 | 部分送达 2/9 | 送达 9/9 | 44,223 |
| 57 | C | 5 | 部分送达 1/5 | 送达 5/5 | 53,693 |
| 61 | A | 17 | 未送达 0/4 | 送达 4/4 | 50,911 |
| 62 | E | 5 | 未送达 0/4 | 未送达 0/4 | 2,724 |
| 63 | E | 45 | 送达 4/4 | 送达 4/4 | 6,639 |
| 64 | C | 41 | 部分送达 1/4 | 送达 4/4 | 14,299 |
| 66 | B | 33 | 送达 13/13 | 送达 13/13 | 28,212 |
| 67 | C | 49 | 部分送达 1/6 | 送达 6/6 | 53,452 |
| 68 | C | 53 | 部分送达 2/9 | 送达 9/9 | 49,057 |
| 72 | A | 29 | 送达 9/9 | 送达 9/9 | 12,015 |
| 73 | C | 25 | 未送达 0/3 | 送达 3/3 | 49,857 |
| 75 | C | 25 | 部分送达 5/13 | 部分送达 5/13 | 31,113 |
| 76 | A | 57 | 未送达 0/4 | 未送达 0/4 | 2,747 |
| 77 | C | 5 | 未送达 0/4 | 未送达 0/4 | 2,752 |
| 79 | C | 13 | 部分送达 6/7 | 部分送达 6/7 | 33,830 |
| 80 | C | 17 | 部分送达 7/12 | 部分送达 7/12 | 33,891 |
| 81 | B | 17 | 送达 13/13 | 送达 13/13 | 21,293 |
| 82 | A | 13 | 送达 8/8 | 送达 8/8 | 11,740 |
| 83 | A | 1 | 送达 5/5 | 送达 5/5 | 11,204 |
| 86 | B | 5 | 部分送达 2/4 | 部分送达 2/4 | 53,874 |
| 87 | C | 1 | 送达 4/4 | 送达 4/4 | 51,796 |
| 90 | A | 1 | 送达 5/5 | 送达 5/5 | 61,805 |

## 需要主会话裁决的缺口

以下缺失摘录均已导出，来源在 B 路径处于 `navigation_only` 状态。需要主会话决定是否补强身份依据并重跑，或者调整验收口径。

| 行 | 缺失摘录 | 具体原因 |
| ---: | ---: | --- |
| 15 | 2 | 目标仅定位，整项缺口。 |
| 23 | 4 | 目标仅定位，整项缺口。 |
| 31 | 1 | 三个定位结果中只有一个认准，缺失摘录属于仅定位的版本。 |
| 49 | 20 | 目标仅定位，整项缺口。 |
| 54 | 3 | 两版中一版仅定位，缺该版三个原文项。 |
| 55 | 1 | 两版中一版仅定位，缺该版原文。 |
| 62 | 4 | E 类，目标仅定位，整项缺口。 |
| 75 | 8 | 另三份候选仅定位，实际进入输入的是苑东版。 |
| 76 | 4 | 复合包装文件定位正确，缺可发布的身份依据。 |
| 77 | 4 | 复合包装文件定位正确，缺可发布的身份依据。 |
| 79 | 1 | 预期三份中一份仅定位，该份的摘录不进入输入。 |
| 80 | 5 | 与第 79 行同一份仅定位的资料，缺五条摘录。 |
| 86 | 2 | 两份目标中一份仅定位，该份的摘录不进入输入。 |

第 3 行已认准两版的 5 条摘录全部送达。另有文件名错字的第三份，依 A3 的数据修正裁定处理。第 89、90 行缺 1800mg 皮下版。第 90 行只计已核的现有静脉版 5 条摘录。

## 验收命令与结果

使用主仓解释器，导入路径核对到本工作区的 `backend/app/services/source_qa_service.py`。

```zsh
export PYTHONPATH="$PWD/backend" PYTHONDONTWRITEBYTECODE=1 LLM_MOCK_MODE=true
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
QA=/Users/ryan/.yxdp2/qa/label-feedback-20261120
RUN="$PWD/test-results/milestone-C"
"$PY" tasks/label-identity-qa/replay_delivery.py "$QA" --output tasks/label-identity-qa/delivery-C-baseline.jsonl
"$PY" tasks/label-identity-qa/replay_delivery.py "$QA" --targeted --output tasks/label-identity-qa/delivery-C.jsonl
"$PY" tasks/label-identity-qa/replay_resolver.py "$QA" --output tasks/label-identity-qa/replay-C.jsonl
"$PY" -I "$QA/dev/eval_ledger_targets.py" tasks/label-identity-qa/replay-C.jsonl
related=("${(f)$(rg -l 'agent_composable_delivery_service|source_qa|label_catalog|document_identity|document_section_attribution|document_source_reading_service' backend/tests/unit -g 'test_*.py' |
  rg '/test_(agent_composable|composable_|document_composable|explicit_label|label_(title|catalog|qa_|section)|document_(identity|file_identity|retrieval_boundary|section_attribution|source_read|table_)|source_qa_|source_recognition|selected_copy_title|l7_label)' |
  sed 's|/|.|g;s|\.py$||' | sort)}")
"$PY" -m unittest "${related[@]}"
"$PY" -m unittest backend.tests.unit.test_agent_controlled_excerpt_native_service \
  backend.tests.unit.test_chat_composer_policy backend.tests.unit.test_agent_label_qa_source \
  backend.tests.unit.test_packet_target_selection backend.tests.unit.test_check_runner_label_lookup \
  backend.tests.unit.test_patient_record_sourceqa_enhanced
PYTHON_BIN="$PY" scripts/dev/test-affected.sh origin/main --workers 6 --timeout 5400 --report-dir "$RUN/affected"
PYTHON_BIN="$PY" scripts/dev/test-affected.sh origin/main --workers 6 --timeout 5400 --report-dir "$RUN/affected-final"
PYTHON_BIN="$PY" scripts/dev/test-affected.sh origin/main --workers 4 --timeout 5400 --report-dir "$RUN/affected-retry"
```

627 轮目标回放均为材料级，与 B 回放文件逐字节相同。验收脚本输出如下。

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

相关单测 742 项，741 项通过、1 项跳过。7 组必测反例包含在该组内。109 项共享入口全部通过。

受影响脚本因工作区已有的 `backend/app/core/config.py` 和 `frontend/src/lib/api.ts` 改动退回全量。首次全量后端有效项通过 17,861、跳过 154，前端 214 条命令全部通过。最终快照的 6 组并发复跑通过 17,862、跳过 154，报错 1 项。出错的并发报文用例在获取本机 PostgreSQL 连接时收到 `too many clients`。前端 214 条命令均通过，测试库清理完成后开始下一轮。

最终快照按 4 组复跑通过，耗时 1,438.702 秒。后端有效项通过 17,863、跳过 154，失败与报错均为 0，并发报文用例通过。隔离项单独执行，2 项通过、1 项失败、1 项报错，形态与仓库隔离清单一致。前端 214 条命令全部通过，含 TypeScript 与 Agent Runtime 构建产物检查。测试库清理无报错。

送达验收仍有 13 行受身份门禁限制，其中 12 行属于 A/B/C 类。开关保持关闭。

NOT_READY
