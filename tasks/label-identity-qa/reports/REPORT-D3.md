# 里程碑 D3 验收

工作区 `feat/label-identity-qa`，基线 `f5c50012e`。本轮按 `astra/design-D3.md` 第 1 节和第 4 节实施。只收紧新建普通资料问答对证据、来源和结论归属的校验，保留正常资料问答和换算。开关保持默认关闭。未提交、推送、登录远端或调用真实模型。

## 对照 closure2

| 项 | 实施 | 实际验证 |
| --- | --- | --- |
| 1 来源扩大 | 2 | 先定文件或表，再保留明确列出的资料和另起的查阅请求。已绑定范围内的完整文件名继续用来定位内容。复现「仅以丙泊酚配伍表为依据，比较其中标为利多卡因……」，只留下丙泊酚。第 5、28 行裸名的版本保留，第 81 行 TPF 和 SP 均保留。第 66 行显式用中文引号并列两份文件，两份及另行列出的华中版均保留。 |
| 2 途径选错、否定和许可 | 1、4 | 原文的途径字段必须整值匹配。两种皮下版改写和带上一轮静脉版的反例均列缺口。把同产品的静脉版贮藏另起一句查阅，贮藏分项仍按普通答案处理。闭合许可结论，必须选同版且能对应所问条件的完整原文。只有密封保存时无法用它证明允许皮下注射，提交自由正文也被拒。第 38 行实际回填完整禁止句。 |
| 3 摘录被截断 | 1、4 | 对新保护分项签发窗口顺序，核对相邻前文与送达范围。模型只选「静注本品。」时，程序连同相邻的「应用强心苷期间禁止」回填。前文未送达时不签发摘录。试验还覆盖「【禁忌】」标题、「下列用法均禁止。」引导句和依赖的表注。点选冲突、错分说明书和仅凭唯一药名候选的原门槛继续生效。 |
| 4 厂家错归属 | 5 | 用封闭企业名单识别所问角色，分别核同版生产与持有。复现「一个由成都苑东生产，另一个由成都苑东持有」，仅有持有证据时，程序仅在对应完整文件标题下回填有效期，并点名生产版缺口。原有两种错归属正文和「两者均为24个月」都被拒。同一文件同时具备两种角色仍只算一个版本。第 54、87 行询问已绑定资料的角色值，保留普通答案。 |
| 6 正式卡半句锚点 | 1 | 正式卡中途径和企业角色只供查候选。签发时复用完整同版值段，包括角色标签或原表行结构。固定同块跨行更正、相邻三块更正和带句号后再更正的反例，旧厂家都无法选中。核对了相邻标题与名称、备案表标签和值、同行下一字段结束以及合法括号和 `S.p.A.`。 |
| 上轮新增 P1 整表 | 3 | 在分项冻结表号或表题，并用完整同版表库存解析后检验种子。用医保收费目录验证读到的表 2 种子不能回答表 1。明确要求列出指定表的全部项目时，普通正文也不能绕过读表回执。缺表或多张匹配由程序澄清。现有续表解析识别出续表 1 后，只筛完首张物理表会指出已筛页段并返回 `partial`。完整单表才能发布全部项目。 |
| D2 新增 P1 冻结权限 | 3 | 新冻结分项写入 `table_filter_policy`，生成提示、解析和发布都受该标记约束。同一已送达种子在旧冻结件返回 `source_qa_parts_shape`，新冻结件才可进入整表读取。共享读取入口默认沿用原调用方式。 |

三轮的其他反例继续执行，包括点选身份冲突、单资料无引用发布、正式卡锚到无关文字、错文档或相近投影引用、无关脚注挤出目标行和行号正确但正文缺失。D3 沿用现有文件标题和缺口表达，厂家归属写在该版本原有标题位置。普通答案保留原发布形态。

## 84 份精确导出的签发对比

取总账列出的应读和认可附加资料中可核实的 84 个当前版次、15,201 个原文块。D2 用 `f5c50012e` 的 `original_fields` 逐块读取。D3 用同一批块按完整字段边界读取并回验锚点。统计原文签发，不含卡草稿提示、说明书正文叙述和正式卡的历史评审状态。明细见 `test-results/milestone-D3/identity-fields-audit.json`。

| 字段 | D2 签发数 / 版次数 | D3 签发数 / 版次数 |
| --- | ---: | ---: |
| 途径 | 5 / 4 | 0 / 0 |
| 生产企业 | 3 / 3 | 47 / 46 |
| 上市许可持有人 | 2 / 2 | 29 / 29 |

D2 的 5 个肯定途径均来自叙述句，按 D3 口径继续可读、可引用，不能作为版别字段选材。第 6、7、50、56、57 行涉及的目标均保留。企业字段增加来自相邻角色标题与名称、同一备案表行和带正式下一字段的原文。D2 有三条企业签发未沿用，涉及两份原件。627 轮中 D2 和 D3 的目标集逐轮相同，未发生依赖这些旧签发而丢失资料的情况。

## 选材、逐字送达与发布

使用同一份新总账对照保存的 D2 结果。D3 先重放身份，再用该次结果生成最终模型输入。重放产物、对照脚本和日志保存在忽略目录 `test-results/milestone-D3/`。

627 轮全为材料级回放，253 轮关联详情，194 轮有读取轨迹。最终选材脚本输出如下。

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

逐字送达 **315/349**，与 D2 逐条相同。65 行中，51 行全部送达、12 行部分送达、2 行未送达。D3 估算输入范围 2,774–80,017 token，中位数 19,909，峰值 207,645 字节。比较回执见 `compare-delivery.log`。

### 误伤防线

表中以八位前缀显示 D2、D3 共同目标。完整 ID、轮次及估算 token 在 `defense-D3.json`。

| 行 | D2 与 D3 的目标 ID | D2 → D3 摘录 |
| ---: | --- | ---: |
| 28 | 3fb79318、871183db、879a5c27、de9bab2c | 4/4 → 4/4 |
| 30 | 020b71f6、3756cbf2、7776ee2d、9e9213c0、e4e62d36 | 1/1 → 1/1 |
| 31 | 140d9619、e608a2ad | 2/3 → 2/3 |
| 33 | 7ba5e87b | 5/5 → 5/5 |
| 35 | 303c81ea、c544bac5 | 6/6 → 6/6 |
| 38 | 57577ec7 | 2/2 → 2/2 |
| 41 | 1b359bd0、e927d420 | 4/4 → 4/4 |
| 42 | d2a64a26 | 7/7 → 7/7 |
| 54 | 085184ff、b3dd975a | 7/7 → 7/7 |
| 64 | 92b370bb | 4/4 → 4/4 |
| 67 | 3d0f79a6、f6b31ad1 | 6/6 → 6/6 |
| 68 | 3d0f79a6、f6b31ad1 | 9/9 → 9/9 |
| 73 | 3d0f79a6、f6b31ad1 | 3/3 → 3/3 |
| 75 | 394020d4、9d407353、3f97b1b9、1b1b2716 | 5/13 → 5/13 |
| 81 | 2ac912eb、197ac04e | 13/13 → 13/13 |
| 87 | 6e205b75 | 4/4 → 4/4 |

第 31、75 行继续保留已有识别和版本定位缺口。第 28 行一份总账认可的附加候选缺精确导出。第 3 行待修文件名，第 89、90 行缺皮下版。

### 发布复核

`check-publication.py` 用最终输入实际编号和固定答复调正式解析，再用发布渲染复核正文、引用及状态一致。没有调用模型。

| 行 | 发布结果 |
| ---: | --- |
| 30 | 五个可作答分项都为普通分项，固定答复保留 50 mg 和 1/10 瓶。 |
| 31 | 已送达分项为普通分项，固定答复保留 10 支。 |
| 33 | 普通分项保留 6 安瓿及 30 g。 |
| 38 | 程序回填完整的「应用强心苷期间禁止静注本品。」并附所依赖的上下文引用。 |
| 54 | 齐鲁使用同版备案表持有人行，正大天晴使用同版持有人标题和名称行，逐份对照。 |
| 87 | 使用分别署名的角色标题和名称行，苑东持有、硕德受托生产。 |

## 测试

```zsh
export PYTHONPATH="$PWD/backend" PYTHONDONTWRITEBYTECODE=1 LLM_MOCK_MODE=true
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
QA=/Users/ryan/.yxdp2/qa/label-feedback-20261120
RUN="$PWD/test-results/milestone-D3"
"$PY" -c 'from pathlib import Path; import app; assert Path(app.__file__).resolve().is_relative_to(Path.cwd()/"backend")'
"$PY" tasks/label-identity-qa/replay_resolver.py "$QA" --output "$RUN/replay-D3.jsonl"
python3 -I "$QA/dev/eval_ledger_targets.py" "$RUN/replay-D3.jsonl"
"$PY" tasks/label-identity-qa/replay_delivery.py "$QA" --targeted --identity "$RUN/replay-D3.jsonl" --output "$RUN/delivery-D3.jsonl"
"$PY" "$RUN/audit-fields.py"
"$PY" "$RUN/compare-delivery.py"
"$PY" "$RUN/check-publication.py"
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
PYTHON_BIN="$PY" scripts/dev/test-affected.sh origin/main --workers 4 --timeout 5400 --report-dir "$RUN/affected-final"
PYTHON_BIN="$PY" scripts/dev/test-affected.sh origin/main --workers 4 --timeout 3000 --report-dir "$RUN/affected-retry"
```

定向单测 79 项通过。相关 771 项中 770 项通过、1 项跳过。109 项共享入口全部通过。受影响脚本因分支包含核心配置和前端 API 差异退回全量，按 4 组执行。前端与运行时测试通过工作区临时依赖链接使用主仓已安装的依赖。

首次全量在补紧指定表枚举校验前启动，后端 17,908 项通过、154 项跳过，前端 214 条命令成功。最终代码的首次全量遇到本机 PostgreSQL 连接槽耗尽并中断，事件日志有 71 项错误、9 项失败，51 个记录明确含 `too many clients`。因此这两次均不计入最终代码的全量门禁。沙盒拒绝独立 PostgreSQL 初始化。确认共享本机实例当时有 20/100 客户端连接、全量测试会话为 0 后，按原 4 组重跑。

最终重跑 **PASS**，耗时 1,176.065 秒。后端活跃项 17,908 项通过、154 项跳过。隔离项另跑，2 项通过、1 项已登记失败、1 项已登记错误，两项异常与隔离清单匹配。前端、类型检查和运行时合计 214 条命令通过。回执见 `test-results/milestone-D3/affected-retry/summary.json`。临时依赖链接已移除，中断轮次遗留的 5 个本轮专用测试库已用仓库清理函数移除。

## 已知限制（实施 6）

「打肚皮的那支」等未登记的开放用语仍可能无法识别为版别限定。已登记词表之外的企业名称结构、无法证明结束的字段、无法逐字对应的用法条件均可能保留缺口。整表筛选当前只执行已验证的单张物理表，遇关联续表时只发布所筛部分和页段。D2 已有的识别与多级表头缺口继续存在。真实模型是否稳定采用指定的回填格式尚未验证。

MILESTONE_D3_READY
