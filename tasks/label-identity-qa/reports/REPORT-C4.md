# 里程碑 C4 验收

工作区 `feat/label-identity-qa`，基线 `c1212569a`。按 astra 的 `v3-discuss2.md` 定案修改新建普通资料问答的认名与分项发布，继续使用随请求冻结的开关。默认关闭。

## 根因与改动

- 清咽滴丸、注射用苯唑西林钠的完整文件名也曾进入通用名索引，导致未加书名号的完整名称在精确文件名匹配时被跳过。解析器用完整文件名确定文件与版次，从原文提取单独的产品字段作比较。倍特 0.5g 和 1g 用真实导出的两份资料各测了完整文件名和无后缀文件名，四次都只认准所指版次。
- ω-3 原文的公式标记沿用既有归一。名称比较只对「中/长链」与「中长链」作词组等价，也统一名称中的数字下标书写，原文和锚点保留。复合包装成分边界和规格分母仍按原有口径比较。
- 八宝丹的通用名在同一窗口内紧接「汉语拼音」，按已知字段名切开。另读取首页完整说明书标题及同一张登记表中带「药品通用名称」的原文。备案名称、备案号、批准文号都须逐窗口校验锚点。齐鲁第 3 页备案名称与首页完整标题相互印证，第 1 页冲突读数来自同页缺原件文字核对的 OCR。当前证据支持产品认准，第 2 页仍需对答案所用正文独立核实。
- 批量回放发现第 3 行两份正确版本的首页标题带拉丁字母厂标，解析时误报与通用名冲突。删去显示前缀需要同页带字段名、锚点通过的原文确认剩余文字恰为通用名。两版现有 5 条摘录全部保留。带错字的第三份继续走 A3 的数据修正裁定。
- 区分无可信产品名、产品身份冲突、文件版次定位歧义。药师明确选中一份资料或点名其唯一完整文件名，且只问该文件的原文时，程序允许受限逐字摘录。产品待核时，程序在完整文件名下加「按指定文件摘录，产品身份待核」。引用要同文档、同版次且已送达，逐行核对原文。表格只接受目标行可核单元格中的文字。摘录状态不进入下一轮的产品身份承接。
- 厂家角色或其他已点明条件决定作答对象时，未核实的依赖项保留为缺口。达雷妥尤皮下版继续缺口。苑东作为持有人不能满足「只看成都苑东生产的产品」的条件，受托厂家原文指向成都硕德。加入明确选中文件、药名唯一候选、同一版次错引和医保收费目录的回归。
- 页图记录用于本次诊断。生产路径复用当前版原文窗口和可回验的锚点，使用原件页码与持久化凭据已有绑定的原文。脱离原件哈希及凭据的本地页图复核 JSON 不作为运行时证据。人工确认身份卡仍走现有流程。

## 重放

新生成 [身份结果](tasks/label-identity-qa/replay-C4.jsonl)，再将该文件显式传给[送达工具](tasks/label-identity-qa/replay_delivery.py)。送达工具核对已给出的版次与当前导出元组，并记录缺失的资料导出。对话历史冻结范围与每轮身份卡快照仍不完整，627 轮以材料级计。送达层用导出的精确当前投影、原文、补录凭据和真实代码构造最终模型输入，共检查 65 行、349 条逐字摘录。

选材验收脚本原文如下。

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

最终输入逐行见 [delivery-C4.jsonl](tasks/label-identity-qa/delivery-C4.jsonl)。60 行全部送达、3 行部分送达、2 行未送达。330/349 条摘录进入输入，比 C 增加 40 条，原已送达的摘录全部保留。三项定向修复合计恢复 **26/26 条**。

| 行 | 新恢复 | 送达 |
| ---: | ---: | ---: |
| 15 清咽滴丸 | 2 | 2/2 |
| 23 注射用苯唑西林钠 | 4 | 4/4 |
| 49 ω-3 | 20 | 20/20 |
| 54 齐鲁、正大天晴版比较 | 3 | 7/7 |
| 55 齐鲁、正大天晴版成份和规格 | 1 | 4/4 |
| 62 八宝丹 | 4 | 4/4 |
| 79 北京京卫版比较 | 1 | 7/7 |
| 80 北京京卫版比较 | 5 | 12/12 |

第 28 行通过修正粘连通用名新认准一份含文件名错字的资料，现有版次导出未含该新增资料。送达文件单列该 ID，按可重放的版次验收，本题 4 条预期摘录全部送达。

### 仍有缺口的行

| 行 | 缺失 | 分类及依据 |
| ---: | ---: | --- |
| 31 | 1 | **需 Claude 代核确认身份卡**。遂成版第 1 页标题和第 2 页通用名一致，第 3 页字段出现「准生素 Bn」。应先核对同版第 3 页原件，确认两处确为同一产品，保留可回验的证据。 |
| 75 | 3 | **规则要求的缺口**。两个珠海润都 0.3g 的文件各有自己的版次，简称无法唯一指向一份。 |
| 75 | 5 | **需正文补录或重新识别**。上海强生版标题为「布洛芬混悬液」，通用名 OCR 为「布洛芬涅悬液」，缺可回验的冲突裁定。 |
| 76 | 4 | **需正文补录或重新识别**。芬吗通标题只剩后半段，完整通用名含「齮二醇」；缺可核实的完整复合包装名称。 |
| 77 | 4 | **需正文补录或重新识别**。与第 76 行共用同一份产品身份有冲突的文件。 |
| 86 | 2 | **需 Claude 代核确认身份卡**。勃林格版的说明书标题写「达比加群酯」，带字段名的 OCR 写「达比加群腺」，字面核对状态也有冲突。苑东版的两条预期摘录已经送达。 |

第 31、86 行的代核如需在中间机保存可回验身份卡，须经用户确认。仍与原件冲突的识别片段须先补录或重新识别。齐鲁第 2 页识别失真，涉及该页的正文、生产角色及规格仍须各自取得可靠原文。皮下 1800mg 版在第 89、90 行继续为规则要求的缺口。

## 测试命令与结果

确认主仓解释器导入工作区代码，回放与测试均使用本地模拟模式。

```zsh
export PYTHONPATH="$PWD/backend" PYTHONDONTWRITEBYTECODE=1 LLM_MOCK_MODE=true
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
QA=/Users/ryan/.yxdp2/qa/label-feedback-20261120
RUN="$PWD/test-results/milestone-C4"
"$PY" tasks/label-identity-qa/replay_resolver.py "$QA" --output tasks/label-identity-qa/replay-C4.jsonl
"$PY" -I "$QA/dev/eval_ledger_targets.py" tasks/label-identity-qa/replay-C4.jsonl
"$PY" tasks/label-identity-qa/replay_delivery.py "$QA" --targeted --identity tasks/label-identity-qa/replay-C4.jsonl --output tasks/label-identity-qa/delivery-C4.jsonl
related=("${(f)$(rg -l 'agent_composable_delivery_service|source_qa|label_catalog|document_identity|document_section_attribution|document_source_reading_service' backend/tests/unit -g 'test_*.py' |
  rg '/test_(agent_composable|composable_|document_composable|explicit_label|label_(title|catalog|qa_|section)|document_(identity|file_identity|retrieval_boundary|section_attribution|source_read|table_)|source_qa_|source_recognition|selected_copy_title|l7_label)' |
  sed 's|/|.|g;s|\.py$||' | sort)}")
"$PY" -m unittest "${related[@]}"
"$PY" -m unittest backend.tests.unit.test_agent_controlled_excerpt_native_service \
  backend.tests.unit.test_chat_composer_policy backend.tests.unit.test_agent_label_qa_source \
  backend.tests.unit.test_packet_target_selection backend.tests.unit.test_check_runner_label_lookup \
  backend.tests.unit.test_patient_record_sourceqa_enhanced
PYTHON_BIN="$PY" scripts/dev/test-affected.sh origin/main --workers 4 --timeout 5400 --report-dir "$RUN/affected"
PYTHON_BIN="$PY" scripts/dev/test-affected.sh origin/main --workers 4 --timeout 5400 --report-dir "$RUN/affected-final"
```

相关单测 748 项，747 项通过、1 项跳过。109 项共享入口全部通过。受影响脚本因工作区已有的核心配置及前端 API 文件改动退回全量，按 4 个工作组执行。首轮全量通过，后端有效项通过 17,869、跳过 154，前端 214 条命令通过。该轮在页眉厂标修复前启动，顺序补跑最终快照。

最终快照全量通过，耗时 1,235.742 秒。后端有效项 17,869 项通过、154 项跳过，失败和报错均为 0。前端 214 条命令全部通过，含 TypeScript 和 Agent Runtime 构建产物检查。隔离项单独执行，2 项通过、1 项失败、1 项报错，结果形态与仓库隔离清单一致。测试库清理无报错。

C4 离线验收通过。三项定向修复的 26 条摘录均已恢复，选材和已送达摘录通过回归核对。剩余 5 行受版次条件、原文识别或产品身份冲突限制。开关保持默认关闭，真实 35B 的发布表现留待主会话验证。

MILESTONE_C_READY
