# 里程碑 D6

工作树为 `yxdp2-wt-label35b`，分支 `fix/label-identity-35b`，基线为 main `2fee08d33`。本轮修复 D15 的分项发布和机构别名四处缺陷。开关默认仍为 `False`。

## 根因和修复

1. D15 的同一条系统提示同时给出旧 answer 和分项 answer 契约。新路径现在直接替换旧格式，保留 lookup。仅在存在能走整表分支的分项时给出 table 格式，保留引用格式说明，移除冲突的 self-contained 段落。旧路径用基线消息和字节数对照，并固定完整 system 文本的 SHA-256。顶层 `completeness` 由程序重算。单个普通分项可接收白名单内的旧格式。只选引用的分项只兼容空正文和多余的完整性字段，`insufficient` 省略该项，非空正文仍拒绝。纠正回路给出本题各项的 body 或 citations 骨架。
2. D15 第 3 行已送达但属于 D2 的编号被归为未知引用。现在普通正文和只选引用共用结构化的 `source_qa_part_citation_other_part`。错误码固定，反馈单独列出编号、归属分项及标题。程序继续拒绝跨分项结果，编号留给模型纠正。未送达或未签发编号沿用原来的拒绝。
3. 整句子串比对把正常改写、标题和引导句一起标记并降级，已删除。名称和引用不一致的就地标记仍保留，Markdown 正文标题前缀仍剥离。归属、整表、逐字回填、身份缺口和给药许可的结构检查仍由原规则执行。仅修改了原来断言整句标记的测试，继续断言实际缺项、partial 和假标题处理。结构类反例保留。
4. 第 22 行的脏持有人值“、”“/”曾进入机构别名表。原值和派生项统一要求至少两个汉字或 ASCII 字母数字。同题面合成四份资料，夹具含这两类标点和单字值，选材和最终发布都保留四份资料，未产生机构缺口。身份卡存量值由后续数据修复处理。

## 验证机原始输出回放

`replay_d6_raw.py` 使用 D15 冻结件实际送达的引用、表注和各次原始输出。基线解析与渲染从 `2fee08d33` 读取。修复版所有 21 次可解析的答复都经过生产 `finish()` 渲染一致性、写入函数和最终正文核对，数据库连接和持久化边界用本机测试替身。另有 4 次解析拒绝、1 次传输失败、2 次补查。逐次记录在 `dev/d6-raw-replay.jsonl`，共 18 个冻结键、28 次调用。

| 行和阶段 | 基线 → 修复后 |
| --- | --- |
| 3 target | 两次均从未知引用变为明确的跨分项拒绝。首次反馈要求将 S407、S393、S434、S410 移到 D2 的 97mg 文件或删去。 |
| 4 target | 首次仍拒绝过宽引用区间，第二次仍为 D15 传输失败。 |
| 5 target | 首次 `parts_shape` → partial，第二次 partial → partial，整句标记 5 → 0。模型和资料均有未确认部分。 |
| 6 target | partial → answered，整句标记 6 → 0。 |
| 7 target | 两次 `parts_shape` → answered，5 个去重后引用全部通过发布回验。 |
| 8 target | partial → answered，整句标记 1 → 0。 |
| 12 target | 首次 `parts_shape` → answered，第二次 partial → answered，整句标记 7 → 0。 |
| 14 target | 两次旧格式 `parts_shape` → answered，3 个引用通过发布回验。 |
| 16 target | 首次旧格式仍拒绝，提示 D1 只写 citations。第二次空 body 和顶层 completeness 可直接发布，S29、S37 回填头晕 57 例和“其他”说明。 |
| 17 previous | 首次 `parts_shape` → answered，第二次 partial → answered，整句标记 1 → 0。 |
| 17 target | 唯一一次调用 partial → answered，整句标记 6 → 0。D15 的三次调用包含上一问的格式纠正。 |
| 19 target | partial → answered，整句标记 3 → 0。 |
| 20 target | partial → partial，整句标记 2 → 0，老年专门剂量仍缺。 |
| 22 target | D15 无模型调用，见四文件选材及发布夹具。 |
| 23 target | 首次 `parts_shape` → answered，第二次 partial → answered，整句标记 1 → 0。 |
| 30 target | partial → partial，整句标记 3 → 0，5 个冻结分项只答了其中 1 个。 |
| 66 target | 首次 lookup，第二次 insufficient，两版一致。 |
| 90 target | 首次 lookup，第二次 partial，两版一致。 |

第 5、12、17 previous、23 行的 attempt[0] 都是已有的分项格式冲突，修复后都可发布。第 17 行 target 的 attempt[0] 也已回放。没有在这几次重试里发现第五类格式问题。

## 本机真实 35B

12 行都已从最终生成轮提取并核对用户消息，只将 feedback 清空且把 can_lookup 设为 false。系统提示由工作树生产代码重建。首轮合计估算 487,352 输入 tokens，实际用量须按 provider 回执统计。离线预检产物为 `test-results/milestone-D6/live35b.py`。

首次验收因主仓根 `.env` 缺少解密变量暂停。主会话补授权后，从主仓 `backend/.env` 只读加载该变量到进程，注册库使用只读连接。本轮走本机 `default_agent_turn_v1` 的自部署注册路由，注册名为 `Qwen3.6-35B-A3B-NoThinking`，思考模式为 `disabled`。D15 走阿里云的同款模型。阿里云线路由 D16 在验证机另行复核。

生产 `execute_source_qa()` 控制循环已用第 16 行保存的两次响应做离线预检。首次旧格式触发 D1 的 citations 骨架反馈，第二次通过 `finish()` 并发布头晕行。预检只代入保存的传输响应，未调用模型。

### 实际调用与门槛

使用 `with-35b-self-lock.sh`，锁内并发上限为 4。持锁进程 34949 在 13:24:22 获锁，13:25:00 退出，返回码为 0。每行使用最终生成轮的冻结用户消息，重建生产系统提示。需要纠正时保留生产反馈，第 16 行使用了一次纠正。真实模型返回进入生产解析和渲染，12 行均经 `finish()` 二次渲染一致性核对，最终写入由本地测试替身接收。逐次原始返回、回执和最终正文见 `dev/d6-live35b.jsonl`。

- 12/12 行发布，10 行 `answered`、2 行 `partial`。`parts_shape`、`part_shape` 首次和终态均为 0。第 16 行首次在只选引用分项中写了正文，触发 `source_qa_part_requires_source_selection`，纠正为 `S29`、`S37` 后发布。
- 13 次调用的用量回执齐全，输入 367,200 tokens，输出 1,696 tokens，低于 1,200,000 输入上限。按本轮必跑范围执行 12 行。
- 12 行最终正文没有逐行“（此处依据待核对）”标记。已有的识别状态提示保留。

### 逐题引文与要点对照

引文命中按 `questions.json` 的摘录在所引用的最终可见单元中作文本比对，合计 30/47。表格重排会影响这个数。下表记录正文实际覆盖与缺项，语义裁定留给主会话。

| 行 | 调用 / 输入 tokens | 发布 | 摘录命中 | 正文与题单对照 |
| ---: | ---: | --- | ---: | --- |
| 3 | 1 / 47,105 | partial | 5/5 | 49mg 项写了孕中晚期禁用、发现妊娠停药及胎儿肾功能和发病死亡风险，引用 `S4`、`S102`、`S135`。未写改用替代治疗，97mg 项列缺口。 |
| 6 | 1 / 58,914 | answered | 1/3 | 写了每周 0.4 mg/kg、每两周 0.8 mg/kg、递增期给药后 48 小时留在医疗机构附近。`S37`、`S43` 的剂量单元格支持前两点，完整表行文字未逐字匹配。`S44` 含待监测 CRS/ICANS 的原文，正文漏写监测。 |
| 7 | 1 / 58,904 | answered | 5/5 | 两个规格的装量、浓度和批准文号分别列出，执行标准均引用同一条 `S502`。 |
| 8 | 1 / 10,355 | answered | 2/3 | 写明持有人和生产企业均为齐鲁制药（海南）有限公司。引用 `S140`、`S143`，未单独引用生产企业标题。 |
| 12 | 1 / 57,988 | answered | 7/7 | 持有人、生产企业、贮藏、包装、有效期、执行标准和批准文号均逐项列出。 |
| 14 | 1 / 37,523 | answered | 3/3 | 执行标准、批准文号及 24 个月有效期分别引用 `S369`、`S371`、`S367`。 |
| 16 | 2 / 12,006 | answered | 1/4 | 程序回填 `S29` 的头晕 57 例和 `S37` 的“其他”少于 5 例说明。57 例在表行单元格可见，完整表行文字未逐字匹配。“其他”合计 114 例未列。 |
| 17 target | 1 / 21,295 | answered | 2/6 | 冻结件只绑定一版地高辛，引用 `S21`–`S23` 说明该版适应症及高血压未列入。另一版的措辞未对照，题单中另一个氯化钙问题未作答。 |
| 19 | 1 / 9,438 | answered | 1/3 | 使用优思弗版 `S29` 给出每日 4 粒，早 1、中 1、晚 2。两条完整表头摘录未逐字匹配。 |
| 20 | 1 / 5,002 | answered | 1/3 | `S29` 支持老年用药未试验、无专门剂量。正文列通用起始和维持用量，遗漏饭前吞服及勿嚼，并留下未链接的 `[17]`。 |
| 23 | 1 / 9,709 | answered | 1/4 | 用 `S70` 判 12 mm 为中介，写了 11–12 mm 的区间，未列敏感和耐药两端的阈值。没有将质控表作为判读依据。 |
| 30 | 1 / 38,961 | partial | 1/1 | `S21` 命中原文，正文给出低于 2kg 时的剂量。恰为 2kg 时答无法确认，未给出题单中的 50 mg 和 1/10 瓶换算。其余四份附缺口。 |

### 新发现的发布校验遗漏

第 20 行把通用用量标为 `[17]`。该条原文随冻结输入送达，签发编号是 `S17`。`source_qa_contract.parse_answer()` 只检查以 `S` 开头的编号，正文已有合法的 `S29`，因此 `[17]` 以普通文本通过，通用用量未绑定来源，也未触发纠正。用真实原始输出和同一冻结件离线复现，原答复通过 `finish()` 且引用列表只有 `S29`。仅在离线对照中将 `[17]` 改成 `[S17]`，引用列表为 `S29`、`S17`。改成未签发的 `[S999999]` 则返回 `source_qa_unknown_citation`。这处可复现的问题是非标准引用标记未经纠正就发布。本轮保留现场和代码，未增加模型调用。

## 第一批与送达回归

`replay-D6.jsonl` 与 `delivery-D6.jsonl` 写入 `test-results/milestone-D6/`。校准脚本输出如下。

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

逐字送达 315/349。65 行的目标集、逐摘录的文档与片段、摘录送达状态与 D5c 一致。第 79 行的部分 S 编号重新分配，仍命中相同片段。

## 固定答复发布对照

归档 `check-publication.py` 的 10 行全部通过，包括第 90 行的错表种子、错表行、自由正文拒绝。基线和本轮都走 `finish()`，完整正文存于 `test-results/milestone-D6/publication-diff.jsonl`。以下十行引用集均一致。

| 行 | 基线 → 本轮 | 正文变化 |
| --- | --- | --- |
| 16 | answered → answered | 头晕 57 例和“其他”说明不变 |
| 30 | partial → partial | 保留 50 mg、1/10 瓶，删 1 处整句标记，缺项保留 |
| 31 | partial → partial | 保留 10 支，删 1 处整句标记，另一份资料缺项保留 |
| 33 | partial → answered | 保留 6 安瓿、30 g，删 1 处整句标记 |
| 38 | answered → answered | 完整禁止句不变 |
| 50 | answered → answered | 真实冻结件的表行不变 |
| 54 | partial → answered | 两份说明书持有人分别归属不变，删 2 处整句标记 |
| 57 | partial → partial | 真实冻结件的表行及既有缺项不变 |
| 87 | partial → answered | 苑东持有、硕德受托生产的归属不变，删 2 处整句标记 |
| 90 | answered → answered | 表 1 引用可发布，表 2 的 S38 及自由正文仍被拒 |

第 50、57 行还分别补发测试用表注别名 S323、S460。两个别名均按既有规则丢弃，所选表行继续发布，状态为 partial。真实冻结件中对应表注只作上下文，未获得引用编号。这里沿用 D5b 的 R7 裁定。

## 测试

所有执行命令由工作区根目录启动，后端解释器固定为主仓 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`，`PYTHONPATH="$PWD/backend"`。导入读回指向工作树。离线测试和回放使用 `LLM_MOCK_MODE=true`。

```sh
"$PY" -m unittest backend.tests.unit.test_source_qa_contract backend.tests.unit.test_source_qa_field_identity backend.tests.unit.test_source_qa_partitions
"$PY" tasks/label-identity-qa/replay_d6_raw.py "$QA/verify-d15/frozen-attempts.json" "$QA/dev/d6-raw-replay.jsonl"
"$PY" tasks/label-identity-qa/replay_resolver.py "$QA" --output "$RUN/replay-D6.jsonl"
python3 -I "$QA/dev/eval_ledger_targets.py" "$RUN/replay-D6.jsonl"
"$PY" tasks/label-identity-qa/replay_delivery.py "$QA" --targeted --identity "$RUN/replay-D6.jsonl" --output "$RUN/delivery-D6.jsonl"
"$PY" "$RUN/check-publication-compare.py" "$RUN/replay-D6.jsonl"
PYTHON_BIN="$PY" ~/.yxdp2/ops/locks/with-tests-lock.sh scripts/dev/test-affected.sh origin/main --workers 4 --timeout 3000 --report-dir "$RUN/affected-final"
```

定向 104 项通过。对旧版两个版本标记及 384 组提示策略组合比较，文本逐字节或稳定拒绝码完全一致。三种旧格式纠正反馈逐字节一致。手动把 partitions 放在 contract 之前时有 8 个配置 mock 子例报错，同顺序在 `2fee08d33` 的 99 项上复现同样 8 个错误。按上述顺序通过。本轮未改共享测试配置。

首轮全量发现图示读取的共享用例通过 `inspect.signature(generation_system)` 按签名从冻结件取字段。新增提示参数导致 `KeyError: part_format`。最终代码保留了原函数签名，把格式变换移到新分项分支。沿用原共享用例，未修改它的断言。最终 `test-affected` 判定退回全量，在同一测试锁内以 4 组运行，耗时 1,110.377 秒。后端 1,403 个模块，17,930 项通过、154 项跳过。图示兼容用例通过。隔离项单独执行，2 项通过、1 项已登记错误、1 项已登记失败。前端、类型检查和运行时 214 条命令全部通过。回执为 `test-results/milestone-D6/affected-final/summary.json`。临时依赖链接已移除，两次全量的 10 个临时测试库及其会话读回均为 0。

## 已知与后续

- 第 5 行验证机资料缺“餐前半小时、凉开水送服……”原句，资料修复另行裁决。
- 第 30 行 D15 挂到核准日期段的引用和同名多文件其余文件的缺口措辞，第 17 行同名两版本处理，以及第 90 行验证机缺皮下剂型，沿用既有范围。
- D15 第 4 行的 ConnectTimeout、身份卡抽取写入纯标点、开放问法改写和普通分项对同版原文的语义误读仍待后续。

原始输出回放、回归与全量门禁已通过。真实 35B 的 12 行发布、指定格式错误、二次渲染和用量门槛均通过。第 20 行暴露了可复现的引用格式校验遗漏，按本轮要求保留 `NOT_READY`。

NOT_READY

## 主会话裁定（2026-11-21，R7）

- 第 20 行的 `[17]`：这是新旧路径共用的 `parse_answer` 本来就有的行为——只识别 `[S数字]`，把裸数字括号当普通文字放过。不是 D6 引入的。要修，必须同时防止误伤原文里本来就有的文献编号（如指南里的“[17]”），要单独设计。列为后续项，不阻断本里程碑。
- D6 的完成条件已全部满足：
  - 验证机原始输出回放：格式类拒绝全部消除；
  - 本机真实 35B：12/12 发布，格式失败 0，`finish()` 二次渲染一致；
  - 选材与送达回归不变；
  - 全量测试通过；
  - Neon 设计评审的意见已全部落实，代码评审 APPROVE（dev/review-D6-code.md）。
- 主会话据此判定 D6 可以合并，阿里云线路由 D16 在验证机复核。

MILESTONE_D6_READY（主会话裁定）
