# 里程碑 D 验收

工作区 `feat/label-identity-qa`，基线 `1a5cac188`（功能提交 `58fe50b75` 合入 `69e5b5f67`）。按 astra `code-review.md` 逐项修复。新策略仍只用于打开开关后新受理的普通资料问答，默认关闭。全程使用本地导出和模拟模式，真实模型调用 0 次。

## 评审逐项复核

| 项 | 修复和验证 |
| --- | --- |
| P0-1 错来源 | 先识别明确指定的说明书、章节或表格归属。配伍对象、相互作用对象、合并治疗方案及用药背景继续保留在问题里供文内定位。用户另行指定资料或明确要求跨资料比较时，才为额外产品建立分项。对确实要求特定表格的裸名问题，使用可回验的表列标识或章节和表号定位。第 24、36、38 行分别断言冻结版次和最终输入只包含甲泼尼龙片、嘉博丙泊酚、山西诺成氯化钙的指定版，卡马西平、利多卡因和地高辛都未成为独立来源。 |
| P0-2 给药途径 | 括号限定、前置限选和上一轮指代均将本轮途径用在实际候选上。前轮认准的静脉版也要以同版证据核实本轮另加的途径。途径读取只接受肯定字段或确认本品途径的肯定句。三种达雷妥尤皮下问法均保留缺口，否定句、警告、禁忌及对照组描述均无法签发本品途径依据。 |
| P0-3 点选与完整标题 | 两个入口以同一套标题和原文产品比较门槛处理。样品甲文件与样品乙正文冲突时，点选和输入完整标题均无法发布剂量事实。错分为 `other` 且没有名称证据的说明书仍待核。纯原文摘录继续要求明确指定文件、同版逐字可核及程序标注。医保收费目录和检验规程继续支持按完整标题定位和引用。 |
| P0-4 子问归属 | 冻结子问、依赖字段以及许可使用的文档、解析、投影和原件哈希。混合请求在模型输入中仅给出通过身份检查的子问，程序另行输出未确认的子问。生成前去除未核实角色限定及历史中的混合提问。固定苑东生产与苑东持有同问反例。持有端可以引用该版的有效期，生产端由程序标缺口。用同一文档的有效期引用替未核实的生产角色作答，发布校验仍拒绝。 |
| P1-5 单目标发布 | 单一绑定资料也进入同版分项校验，引用须已签发、在最终输入中可见且属于该项的文档、解析、投影。用医保收费目录的单目标用例复现并阻止 `self_contained`、未送达引用，验证程序输出完整文件名。未明确绑定资料的自足问题仍能走原契约。 |
| P1-6 正式卡读回 | 锚点回验后按各字段的提取和归一规则核对值及角色。裸值只能在同页紧邻且原文哈希可回验的正确字段标题下成为独立正文依据。厂家卡值为「甲厂」、锚点文字为「密封保存」时，卡值只供导航，限定生产企业的问答不会放行。另测相邻与隔一段的原文规格。 |
| P1-7 共享草稿 | 恢复共享提取器 `v8` 字段规则。补强提取由只读 `v9` 预览显式启用，新问答通过同版原文获得只读证据。再激活保持人工保护及共享草稿口径。用同一份顺序异常资料验证旧院内来源配对和技能目录可用性在再激活前后相同，同时验证只读提取能识别通用名。存量写回由主会话按批准清单另行处理。 |
| P1-8 脚注预算 | 目标行与同版、同表、已核实绑定的脚注优先作为一组准入。无绑定注逐条用剩余额度尝试并显示「关系未核实」。固定 21 字节目标行、9,000 字节无关注、4,096 字节预算反例，目标行准入，计费 21 字节。 |
| P1-9 逐字送达 | 从 `generation_messages` 的最终可见对象读取同一行的实际单元格、表头和该行所绑定的脚注。编号相同但预期文字缺失、文字只在无关脚注中的用例均不得计命中。旧 C4 和 D 均用同一判据重算，结果见下。 |
| P2-10 耗时与范围 | 卡查询只投影产品字段及出处、校验所需的版本与状态。缓存只在单个请求内使用，按固定版本和字段复用卡锚点、正文窗口及表格定位。新策略记录受理 `source_qa_acceptance_ms`、读取轨迹 `elapsed_seconds`、模型调用 `attempt.elapsed_seconds`，并单独记录组装耗时 `assembly_seconds`。回放替换只读数据适配，不能用于估算线上数据库和真实生成耗时。 |
| P2-11 前端状态 | 上传回执、资料详情摘要复用同一身份状态判断，显示「待核对」「已确认」或「修改中草稿」。上传用例覆盖有正式卡的修改中草稿，详情用例覆盖已确认。保留上传首条回执「已接收，后台处理中」。 |

## 选材回放

先生成 `test-results/milestone-D/replay-D.jsonl`。共 627 轮，全部为材料级回放，历史每轮完整的冻结范围和身份卡快照仍缺失。其中 253 轮能关联详情，194 轮有读取轨迹。以下为官方总账脚本输出原文。

```text
42 ('ok', 'ok')
20 ('clarify/none', 'ok')
8 ('ok+extra', 'ok')
6 ('partial', 'ok')
4 ('ok+extra', 'ok+extra')
3 ('partial', 'partial')
1 ('ok', 'ok+extra')
1 ('wrong', 'ok')
1 ('clarify/none', 'clarify/none')
REGRESSED []
IMPROVED [16, 22, 31, 32, 33, 34, 35, 41, 42, 43, 44, 45, 46, 47, 49, 56, 59, 66, 70, 71, 72, 76, 77, 81, 82, 83, 85]
NEW_WRONG []
WORSENED []
STILL_INCOMPLETE [3, 17, 89, 90]
EXTRA_ADDED [5, 28]
```

原 C4 的 `EXTRA_ADDED` 为 `[5, 22, 24, 28, 31, 36, 38, 46, 61, 84]`。余下两个候选逐份交主会话裁决。

| 行 | 额外候选及依据 |
| --- | --- |
| 5 | `f2043dd6-3143-404c-a78e-3b7a90c17635`。新增版文件名含「肠溶软胶囊」，但本版第 1 页的标题与带字段名的通用名一致写「桉柠蒎肠溶胶囊」，有原文锚点。总账指定版 `066ba661-f854-4b87-9396-7367467cd34e` 的第 1 页也写同一通用名。两份原件哈希不同，题目只点通用名，未指定厂家、剂型异文或版次。请裁决是否将同产品另一份原件纳入总账。指定版的 2 条预期摘录均已送达。 |
| 28 | `871183db-4a48-484b-ae2c-549e8ac1f3a2`。文件名「盐酸甲氧普胺注射液-上海禾丰制药-2ml：10mg.pdf」漏了「氯」，第 1 页材料级原文字段是「盐酸甲氧氯普胺注射液」。其原件哈希与总账中上海禾丰版 `879a5c27-ddc8-4c5d-8d29-673bbf84e30e` 不同。当前导出没有新增版的精确解析与投影，尚不能核实能否作为有效版次参与回答。请主会话裁决是否补做同版核对并纳入。总账已有资料的 4 条预期摘录全部送达。另一份 `de9bab2c-7370-4138-b7c7-7f53c5b43a2a` 已在旧路径中，未计为额外新增。 |

第 17 行的 `turn.last`（`61670714-78e3-41dc-8b4e-58be22c647bb`，seq1）问的是正在使用地高辛时，拟用的氯化钙能否静脉给药并要求找说明书章节。地高辛是背景。第 38 行是明确指定氯化钙说明书的另一轮同类问法，两轮均仅保留氯化钙。官方第 17 行同时要求两个地高辛版次，因此在 `turn.last` 口径成了 `partial`，也使 `IMPROVED` 比 C4 少一行。按主会话 11-20 的登记轮次裁定，`130b22dd-9513-4870-98d2-6e67a50aa2c1` seq25 确实只选地高辛 `766d50ef-87ce-43c3-8776-d8f855130845`，程序承接该份并标出「上一轮指定的资料版本」缺口。用工作区内总账诊断副本仅将第 17 行 `turn.last` 应依据资料改为氯化钙，`STILL_INCOMPLETE` 恢复为 `[3, 89, 90]`，其余通过项和 `EXTRA_ADDED [5, 28]` 相同。正式总账保留原样，请主会话拆开这两道题的判定。

## 逐字送达

重新生成 `test-results/milestone-D/delivery-D.jsonl`，以新的 D 身份结果作为输入。65 行共 349 条，覆盖总账 `chunk_verified` 且非 D 类。以同一份逐字评分代码重放 D 修复前后的最终消息。C4 基线使用 `1a5cac188` 归档生产代码及已有 `replay-C4.jsonl`，并与保存的旧判据结果对照。

| 版本和口径 | 摘录 | 全部送达 | 部分送达 | 未送达 |
| --- | ---: | ---: | ---: | ---: |
| C4 旧判据 | 330/349 | 60 | 3 | 2 |
| C4 同一逐字判据 | 318/349 | 52 | 11 | 2 |
| D 同一逐字判据 | 314/349 | 51 | 12 | 2 |

D 的输入 token 估计范围为 2,766–80,010，中位数 19,290。组装后的消息范围为 8,098–207,614 字节，中位数 56,742。峰值仍在首轮 85,000 token 和 208,000 字节准入线内。对比逐条保持相同的文档、片段和摘录出现顺序。

| 行 | C4 旧判据 → C4 逐字 → D 逐字 | 逐条核对结论 |
| --- | --- | --- |
| 6 | 3 → 1 → 1 | 两个治疗期目标行都可见，但实际表头把「给药方案」「阶段」「给药日」「剂量」串为同一列路径，没有逐字交付两条独立字段摘录。旧口径虚高。 |
| 16 | 4 → 3 → 3 | 目标行可见。「不良反应名称」和「报告例数」在最终视图共用同一条列路径，预期列和内容的对应摘录没有逐字出现。旧口径虚高。 |
| 17 | 6 → 6 → 2 | 有意移除背景药的两个地高辛版次各两条摘录。本轮的两条氯化钙摘录均送达，见上方总账裁决。 |
| 19 | 3 → 1 → 1 | 两条多级表头的可见顺序、重复单元格与预期原文行不同。旧口径虚高。 |
| 36 | 2 → 1 → 1 | 正确文档的目标行与各配伍单元格均可见，最终视图按物理列顺序把「用前混合」放首列，摘录排在末尾，整条不记逐字命中。旧口径虚高。 |
| 39 | 11 → 10 → 10 | 目标行可见，「酒精(高浓度)」在最终单元格重复，预期是与「重金属」相邻的单条摘录。旧口径虚高。 |
| 50 | 4 → 3 → 3 | 目标行的三段文字可见，「内分泌疾病」在最终视图位于首列，预期摘录排在末尾。旧口径虚高。 |
| 57 | 5 → 2 → 2 | 三个目标行的「所有等级」和各分级列在最终视图被拼为同一条列路径，实际输入不能逐字回验三组正确对应关系。脚注 a 与其相应摘录保留。旧口径虚高。 |
| 83 | 5 → 4 → 4 | 「能量」所在目标行里 200ml 与 500ml 列显示了重复的 500ml 文字，预期的两单元格摘录未逐字出现。旧口径虚高。 |

其余送达缺口与 C4 相同。第 31 行 1 条需核对遂成版冲突处，第 75 行 3 条来自两份无法唯一定位的同名版本、5 条来自上海强生版的识别冲突，第 76 和 77 行各 4 条受芬吗通完整产品名的识别冲突阻断，第 86 行 2 条需核对勃林格版的产品名冲突。第 3 行带错字的资料仍待数据修正，89 和 90 行缺所需皮下版。表头归属已有缺口可见于第 6、16、57、83 行，待主会话决定后续范围。

## 测试

```zsh
export PYTHONPATH="$PWD/backend" PYTHONDONTWRITEBYTECODE=1 LLM_MOCK_MODE=true
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
QA=/Users/ryan/.yxdp2/qa/label-feedback-20261120
RUN="$PWD/test-results/milestone-D"
"$PY" -c 'from pathlib import Path; import app; assert Path(app.__file__).resolve().is_relative_to(Path.cwd() / "backend")'
"$PY" tasks/label-identity-qa/replay_resolver.py "$QA" --output "$RUN/replay-D.jsonl"
python3 -I "$QA/dev/eval_ledger_targets.py" "$RUN/replay-D.jsonl"
"$PY" tasks/label-identity-qa/replay_delivery.py "$QA" --targeted --identity "$RUN/replay-D.jsonl" --output "$RUN/delivery-D.jsonl"
related=("${(f)$(rg -l 'agent_composable_delivery_service|source_qa|label_catalog|document_identity|document_section_attribution|document_source_reading_service' backend/tests/unit -g 'test_*.py' |
  rg '/test_(agent_composable|composable_|document_composable|explicit_label|label_(title|catalog|qa_|section)|document_(identity|file_identity|retrieval_boundary|section_attribution|source_read|table_)|source_qa_|source_recognition|selected_copy_title|l7_label)' |
  sed 's|/|.|g;s|\.py$||' | sort)}")
"$PY" -m unittest "${related[@]}"
"$PY" -m unittest backend.tests.unit.test_agent_controlled_excerpt_native_service \
  backend.tests.unit.test_chat_composer_policy backend.tests.unit.test_agent_label_qa_source \
  backend.tests.unit.test_packet_target_selection backend.tests.unit.test_check_runner_label_lookup \
  backend.tests.unit.test_patient_record_sourceqa_enhanced
(cd frontend && node --import tsx --test src/components/library/FileDetailPanel.documentKnowledge.dom.test.tsx src/components/library/UploadDialog.dom.test.tsx)
(cd frontend && node node_modules/typescript/bin/tsc --noEmit --incremental false)
PYTHON_BIN="$PY" scripts/dev/test-affected.sh origin/main --workers 4 --timeout 5400 --report-dir "$RUN/affected"
```

相关单测 759 项，758 项通过、1 项跳过。109 项共享入口全部通过。前端两项定向 DOM 测试及 TypeScript 检查通过。受影响脚本因本分支相对 `origin/main` 含核心配置及前端 API 改动退回四组全量执行。

全量通过，耗时 1,022.93 秒。后端有效项 17,896 项通过、154 项跳过，失败和报错均为 0。前端 214 条命令全部通过，含 TypeScript 和 Agent Runtime 构建产物检查。仓库隔离清单单独执行 4 项，2 项通过、1 项失败、1 项报错。测试库清理无报错。完整回执见 `test-results/milestone-D/affected/summary.json`。

剩余决定是第 17 行的轮次判定及第 5、28 行的额外候选。逐字重放同时确认了 C4 已存在的表格显示缺口。真实 35B 分项生成与实际受理、送达、生成耗时待主会话验证，开关保持默认关闭。

NOT_READY
