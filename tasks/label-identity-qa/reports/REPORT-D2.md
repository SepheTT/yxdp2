# 里程碑 D2 验收

工作区 `feat/label-identity-qa`，基线 `c35b82775`。按 `astra/code-closure.md` 和 `astra/design-D2.md` 定案修订新建普通资料问答。来源范围先于身份核实，发布权限同已核实的身份和文档版次绑定。开关保持默认关闭，真实模型调用 0 次。

## Closure 逐项复核

| 评审项 | D2 边界 | 改动和验证 |
| --- | --- | --- |
| 1 来源扩大 | 1 | 指定文件或已进入表格、正文章节时，其间提到的其他产品只作定位词。「比较」「分别」无权退出该范围。固定丙泊酚配伍表提到利多卡因、芬太尼的原例，覆盖完整文件名以及文件名出现在限选语句之前的情况。明确并列两份文件或另起一问指定第二份时分别绑定。第 16 行的《…列表》仍能定位表格。第 5、28 行保持裸名下的同产品多版本，第 81 行同厂 TPF、SP 两份各自绑定。 |
| 2 给药途径 | 2、3 | 先定产品，再对明确的版次限定核实。逗号、句号前置限选和上一轮指代均核实本轮限定，只有静脉版时无法代答皮下版。含「不要皮下版，只看静脉版」时由程序询问该项，不取其一。正文分别识别同版肯定字段和禁止条款，保留静脉注射与输注之分。固定「给药途径：皮下注射：禁用」和「仅供静脉输注。禁止静脉注射」两例。问能否使用某途径时可选同版完整原文，程序不会从未读到禁令推出允许。第 68、73 行全产品名内的「吸入」「Ⅱ型」保留为名称。 |
| 3 点选文件 | 4 | 显式点选、补建点选绑定和完整文件名都执行产品身份比对。固定「根据所选的文件，有效期多久」「《示例说明书.pdf》的禁忌是什么」和只问「有效期多久」的点选反例。已有实质冲突时产品事实列缺口。只有明确读指定原文且缺身份依据，才显示「按指定文件摘录，产品身份待核」。摘录不能指定任意起止，程序回填带完整性凭据的文本窗口，或带表头及本行已绑定脚注的表行。半句「静注本品」和未读完窗口均被拒。 |
| 4 厂家角色 | 5 | 未核实依赖与同一产品候选相交时，相应已核实分项只接收同版、已送达的引用列表。程序从冻结字段写归属、文件名和带角色的缺口，再回填原文。固定「生产企业为成都苑东」「两者均为24个月」和原 D 措辞，三种自由正文均被拒。独立、身份无缺口的厂家问题保留普通分项输出。第 54、87 行对照真实导出的证据。 |
| 5 单资料引用 | 4、7 | 单资料继续拒绝 `self_contained` 和未送达或近似版本的引用。程序使用完整文件名输出。医保收费目录同时覆盖普通答案与整表筛选两种输出。 |
| 6 正式卡锚点 | 6 | 直接字段和同页相邻标题补证共用值段覆盖判据。完全检查同版锚点、字段范围和值段。值段有否定、历史角色或多企业时，截短片段不能签发角色。固定「乙厂（不再委托甲厂）」和只圈组织名称首字的两类反例，并测相邻完整正例。 |
| 7 共享草稿 | 保持 D | 共享提取使用 `v8`，只读补提使用 `v9`。相关单测重跑再激活与旧来源配对、旧目录可用性断言。 |
| 8 脚注预算 | 保持 D | 重跑 21 字节目标行加 9,000 字节无关联注的反例，余量 4,096 字节时准入目标行。摘录使用该行绑定的注。 |
| 9 逐字送达 | 保持 D | 继续按最终消息的文字、单元格、列名和本行绑定脚注评分。D 与 D2 使用同一份新总账逐条比较，详见下文。 |
| 10 请求内复用与分段计时 | 保持 D | 复用现有卡字段投影和同一请求缓存。相关单测重跑同字段不重复查询和新策略受理计时。D2 的新增会话证据是估算容量，线上生产耗时仍未测。 |
| 11 上传状态 | 保持 D | 回执与详情继续复用「待核对」「已确认」「修改中草稿」。本轮前端通过全量验收覆盖已有断言。 |
| 新增 P1 整表筛选 | 7 | 分项解析接受原 `kind=table`，模型种子行须在最后一次输入中且属于可筛选分项。复用 `read_table` 和 `initial_segments`，程序枚举的每一行须由回执证明同文档、解析、投影和表，成员、顺序及完整性均在发布前核对。医保收费目录测试只先给模型 `S1`，程序读完表后可发布 `S2` 和 `S7`。未送达种子、相近投影、另一张表的枚举行及不完整回执均被拒。 |

完整摘录的原窗口凭据只在新策略的相关分项内生成，附在该窗口的签发身份中，并随原窗口回验。普通生成和整表读取沿用原有输出形状。需要完整摘录或保护身份归属时使用 `citations`，历史冻结的旧分项继续按原契约执行。

## 选材与送达

先生成 `test-results/milestone-D2/replay-D2.jsonl`，再用它生成 `delivery-D2.jsonl`。627 轮均为材料级回放，253 轮关联详情，194 轮有阅读轨迹。官方脚本原文如下。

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

D 和 D2 都逐字送达 **315/349** 条。D 基线在改动前使用 `c35b82775` 的服务代码和归档 `replay-D.jsonl`，按新总账重放。65 行中均有 51 行全部送达、12 行部分送达、2 行未送达，逐条比较没有失去或新增摘录。D2 输入估算 2,765–80,009 token，中位数 19,900，峰值 207,612 字节。第 17 行随新总账使用登记的 seq25，因此 D 基线为 315 条。第 3 行文件名待数据修正，第 89、90 行缺皮下版，继续保留缺口。

### 误伤防线

下面每行 D 与 D2 的目标集完全相同，表里写共同 ID 的前八位。完整 ID、轮次及 token 对比在 `test-results/milestone-D2/defense-D2.json`。摘录逐条核对，以下各行都没有新增缺口。

| 总账行 | D 与 D2 目标 ID | D → D2 摘录 |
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

第 31、75 行保留 D 已有的产品名识别冲突和版本定位缺口。第 28 行总账已认可的额外候选仍保留，新增上传版缺精确导出，因此本次仍无法重放该版正文。评分只核可见内容和程序发布规则，不能用来推断真实模型作答正确率。

另用第 38、54、87 行最终输入中的实际 S 编号驱动分项解析和发布渲染。第 38 行由程序回填「应用强心苷期间禁止静注本品。」完整原句。第 54 行正大天晴版用本版持有人标题与名称行 `[S116][S120]`，齐鲁版用本版备案表的持有人行 `[S59]`。正大天晴版总账所录的同名「企业名称」出自生产企业项，复核持有人时使用同版另外两条原文。第 87 行 `[S139][S140]` 证明成都苑东持有，`[S133][S134]` 证明成都硕德受托生产。两题的角色对照均沿用普通分项发布契约。原始记录在 `test-results/milestone-D2/publication-evidence.log`。

## 测试与执行边界

```zsh
export PYTHONPATH="$PWD/backend" PYTHONDONTWRITEBYTECODE=1 LLM_MOCK_MODE=true
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
QA=/Users/ryan/.yxdp2/qa/label-feedback-20261120
RUN="$PWD/test-results/milestone-D2"
"$PY" -c 'from pathlib import Path; import app; assert Path(app.__file__).resolve().is_relative_to(Path.cwd()/"backend")'
"$PY" tasks/label-identity-qa/replay_resolver.py "$QA" --output "$RUN/replay-D2.jsonl"
python3 -I "$QA/dev/eval_ledger_targets.py" "$RUN/replay-D2.jsonl"
"$PY" tasks/label-identity-qa/replay_delivery.py "$QA" --targeted --identity "$RUN/replay-D2.jsonl" --output "$RUN/delivery-D2.jsonl"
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
```

确认导入本工作区代码。定向单测 74 项全部通过。相关单测执行 766 项，765 项通过、1 项跳过。109 项共享入口全部通过。`test-affected` 因分支已有的核心配置与前端 API 差异退回全量，按 4 组执行。复核发现明确限选前的背景文件仍可能保留，修复后重新对最终代码跑全量，两次顺序执行，均通过。

最终全量用时 1,593.603 秒。后端有效项 17,903 项通过、154 项跳过，失败和报错均为 0。前端 214 条命令全部通过，含 TypeScript 和 Agent Runtime 构建产物检查。隔离清单单独执行 4 项，2 项通过、1 项失败、1 项报错，和首轮一致。测试库清理无报错。最终回执见 `test-results/milestone-D2/affected-final/summary.json`。

剩余风险包括 D 已存在的多级表头和识别缺口，以及真实模型按 `citations` 输出的表现。受保护分项若只有不完整窗口，程序保留缺口。开关保持默认关闭。未提交、未推送、未登录远端。

MILESTONE_D2_READY
