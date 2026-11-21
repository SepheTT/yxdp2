# D7 按 R40 保留可核正文

基线为 `d6d2f917c`，工作树 `yxdp2-wt-labeld7`，分支 `fix/label-identity-d7`。改动限冻结了资料分项的新路径，开关默认仍为 `False`。

D16 有些首稿的出处已送达，原实现仍因跨分项引用、受限分项外形或许可文字匹配而拒发。D7 离线回放使 D16 的有据首稿从 43/52 增到 52/52。本机真实 35B 的 25 题首稿均发布，纠正从 D16 同批的 8 次降为 0 次。第 44 行真实首稿的编号和辅料表述相较 D16 退步，详见逐题对照。

## 修复与保留的边界

| 项 | 处理及复核 |
| --- | --- |
| 跨分项引用 | 删除 `OtherPartCitation` 及指定移动编号的纠正反馈。普通正文只能引用当前冻结分区中已送达且签发的三元组 `doc_id / parse_run_id / projection_id`。跨分项时保留 `[S数字]`，随编号显示 `〔出处：短名〕`。表归属先按编号真实所属分项判断。标题去扩展名，按连字符分段，末尾括号整体处理。用 D16 的 19 个冻结记录、16 组不同多文档标题固定预期短名，校验组内两两可区分。 |
| 受限分项 | 先以 `parse_answer` 核实正文中的全部编号，之后只选本项同版的编号回填。显式 `insufficient` 或没有本项可用编号时略去。原文窗口逐条处理，许可核对用同节上下文并先去标题和列表序号。无直接对应条件时发可核原文，加提示并标 partial。模型的许可判断不进入正文。 |
| 表号 | 普通正文注明所引真实表题。受限分项回填实际表行并注明表号差异，模型写的表名随正文丢弃。按实际题名与绑定题名的可得性用三档说明。D16 第 57 行冻结绑定缺题名，实际表 4 来自已签发行的 captions，输出保留表 4 的题名。 |
| 局部处置 | 未知、未送达、分区外、页码不符、编号语法、既有禁外链和已答无引用仍核验。首次允许纠正，末轮只略去有问题的分项，`partition_answers` 留 `dropped_reason`，其他分项照发。没有剩余引用时保持该错误。摘录无法逐字核对时逐行略去。依赖提示只添加到命中行。应筛整表却写普通正文的，附未逐行核对说明。删除新路径首轮 10 条区间门槛，有界展开和逐号核验保留。已验证正文加出处后不再受聚合文本 24 KB 的二次限制，生成上限和送审正文大小检查保留。 |
| 分别作答 | 提示要求同内容也分别写出，并用本资料的编号。空正文的普通 `insufficient` 分项记为未答，有已签发引用的普通缺口说明保留为 partial。第 34 行真实首稿证实后者有必要，原始输出说未载半衰期，且有两份的引用。用保存的原始输出复验修复，无额外调用。已有他项引用的资料不再计入未答。已送达未答资料并为一行，未送达资料也单独合并。身份类 `partition.missing` 保留原文案。 |
| 失败文案 | 只在分项路径新增回答外形、已验证发布一致性、表格回执异常的核验类文案映射。冻结受理和身份类错误保持原行为。 |

### 保留的抛错点

- 整个返回值无法安全解释时，保留 `JSONDecodeError`、`limited_explanation_json_duplicate_key`、`source_qa_invalid_json_constant`、`source_qa_parts_shape`。`source_qa_part_shape`、`source_qa_part_unknown_or_duplicate` 防止无效、未知或重复的分项把正文归给错位置。原 `parse_answer` 的 `source_qa_answer_shape`、`source_qa_answer_size`、`source_qa_completeness_invalid`、`source_qa_object_required` 仍保护格式与容量。补查形态错误仍走原补查文案。
- `source_qa_unknown_citation`、`source_qa_citation_syntax_invalid`、`source_qa_citation_page_mismatch`、`source_qa_external_citation_not_allowed`、`source_qa_answer_requires_source` 和 `source_qa_part_selection_invalid` 在可纠正时触发一次纠正，其余情况按分项记录并略去。没有其他可发布引用时才保留终态错误。渲染仍检查已规范化引用与冻结来源一致，`source_qa_part_citation_outside_document` 和 `source_qa_part_publication_mismatch` 保护持久化回验。
- 整表协议仍需要可验证的种子、同表回执和完整成员。`source_qa_table_shape`、`source_qa_table_requires_read_row`、`source_qa_table_seed_not_delivered`、`source_qa_table_seed_outside_part`、`source_qa_table_seed_outside_requested_table`、`source_qa_table_readback_identity`、`source_qa_table_readback_members` 保留。回执下层的 `table_result_delivery_incomplete`、`table_result_empty_requires_normal_answer`、`table_result_footnote_binding_missing`、`table_result_candidate_capacity_exceeded` 仍终止该整表结果，分项路径显示核验文案。结构化筛选的错表种子不能用于声称全表筛过。
- 已删除输出侧的 `source_qa_part_citation_other_part`、`source_qa_part_requires_source_selection`、`source_qa_part_citation_outside_requested_table`、`source_qa_part_requires_table_filter`、`source_qa_part_dependency_unverified`、`source_qa_excerpt_not_verbatim`、`source_qa_part_complete_excerpt_required`。新路径不再触发 `source_qa_citation_range_too_wide`，旧路径保留原阈值与文案。没有新增检查“所有/全部”的中文正则。

## 原始输出离线回放

70 个冻结键、89 次真实存档调用逐个回放，0 次调用模型。每次可发布结果均过完生产 `finish()` 的二次渲染及写入测试替身。55 处跨引标注逐个匹配真实归属。完整正文和每次状态写在 `dev/d7s-raw-replay.jsonl`。

| 数据 | 原代码首稿有据发布 | D7 首稿有据发布 | 原代码原链终态有据发布 | D7 原链末稿有据发布 | D7 首次可发布即停 |
| --- | ---: | ---: | ---: | ---: | ---: |
| D15 | 12/18 | 15/18 | 15/18 | 16/18 | 17/18 |
| D16 | 43/52 | 52/52 | 47/52 | 52/52 | 52/52 |

D15 有一键无模型尝试，两键首稿为 lookup。第 4 行首稿现可发布，原纠正链的末次响应是传输失败，因此 D7 原链末稿与首次可发布各差一题。D15 第 3、7、14、16 行首稿有据发布。D16 第 4、16、38、43、57、72、75 行所需引用和原文均可在首稿发布，38 含 S5、S40，16 含头晕 57 例和“其他”，57 含表 4 的三个原文行及实际题名。

第 44 行原链末稿保留原件 `YBH11802024` 与题干 `YBH111202024` 的差异。首稿由跨引标注恢复，但原始模型正文漏写原件编号，程序没有改写。第 56 行发布正文与 D16 逐字一致，“两份相同”来自原模型，程序没有生成新断言。未签发、未送达、分区外与外链的反例固定在单测。

### D16 实际正文逐键对照

| 冻结键 | D16 → D7 原链末稿 | 正文差异 |
| --- | --- | --- |
| new-smoke\|3\|0 | answered → answered | 正文逐字一致。 |
| new-smoke\|14\|0 | answered → answered | 正文逐字一致。 |
| new-smoke\|16\|0 | answered → answered | 正文逐字一致。 |
| new-full\|5\|0 | answered → answered | 正文逐字一致。 |
| new-full\|6\|0 | answered → answered | 正文逐字一致。 |
| new-full\|4\|0 | answered → answered | 末稿正文逐字一致，首稿合法区间也可直接发布。 |
| new-full\|7\|0 | answered → answered | 正文逐字一致。 |
| new-full\|8\|0 | answered → answered | 正文逐字一致。 |
| new-full\|12\|0 | answered → answered | 正文逐字一致。 |
| new-full\|17\|0 | answered → answered | 正文逐字一致。 |
| new-full\|19\|0 | answered → answered | 正文逐字一致。 |
| new-full\|20\|0 | answered → answered | 正文逐字一致。 |
| new-full\|22\|0 | answered → answered | 正文逐字一致。 |
| new-full\|23\|0 | answered → answered | 正文逐字一致。 |
| new-full\|24\|0 | partial → partial | 正文和引用不变，1 条资料未确认合为 1 条未答说明。 |
| new-full\|26\|0 | partial → partial | 正文和引用不变，2 条资料未确认合为 1 条未答说明。 |
| new-full\|27\|0 | answered → answered | 正文逐字一致。 |
| new-full\|29\|0 | partial → partial | 正文和引用不变，4 条资料未确认合为 1 条未答说明。 |
| new-full\|30\|0 | partial → partial | 正文和引用不变，4 条资料未确认合为 1 条未答说明。 |
| new-full\|32\|0 | answered → answered | 正文逐字一致。 |
| new-full\|33\|0 | answered → answered | 正文逐字一致。 |
| new-full\|34\|0 | answered → answered | 正文逐字一致。 |
| new-full\|35\|0 | answered → answered | 正文逐字一致。 |
| new-full\|36\|0 | answered → answered | 正文逐字一致。 |
| new-full\|37\|0 | answered → answered | 正文逐字一致。 |
| new-full\|38\|0 | insufficient → answered | 回填注意事项和说明书首部两处禁止条款，取消无据缺口。 |
| new-full\|39\|0 | answered → answered | 正文逐字一致。 |
| new-full\|41\|0 | partial → partial | 正文和引用不变，1 条资料未确认合为 1 条未答说明。 |
| new-full\|42\|0 | answered → answered | 正文逐字一致。 |
| new-full\|43\|0 | failed → answered | 恢复规格、批准文号、不良反应和适应症比较，16 处跨引标注。 |
| new-full\|45\|0 | answered → answered | 正文逐字一致。 |
| new-full\|44\|0 | answered → answered | 末稿正文逐字一致，原件编号差异保留，首稿跨引带出处。 |
| new-full\|49\|0 | answered → answered | 正文逐字一致。 |
| new-full\|61\|0 | answered → answered | 正文逐字一致。 |
| new-full\|72\|0 | failed → answered | 恢复两份来源的浓度与用法比较，末稿 3 处跨引标注。 |
| new-full\|83\|0 | answered → answered | 正文逐字一致。 |
| new-repeat\|3\|0 | partial → partial | 正文和引用不变，1 条资料未确认合为 1 条未答说明。 |
| new-repeat\|7\|0 | answered → answered | 正文逐字一致。 |
| new-repeat\|16\|0 | answered → answered | 正文逐字一致。 |
| new-repeat\|14\|0 | answered → answered | 正文逐字一致。 |
| new-repeat\|22\|0 | answered → answered | 正文逐字一致。 |
| new-repeat\|5\|0 | answered → answered | 正文逐字一致。 |
| new-repeat\|30\|0 | partial → partial | 正文和引用不变，4 条资料未确认合为 1 条未答说明。 |
| new-repeat\|17\|0 | answered → answered | 正文逐字一致。 |
| new-repeat\|12\|0 | answered → answered | 正文逐字一致。 |
| new-repeat\|23\|0 | answered → answered | 正文逐字一致。 |
| new-partial\|31\|0 | answered → answered | 正文逐字一致。 |
| new-partial\|28\|0 | answered → answered | 正文逐字一致。 |
| new-partial\|56\|0 | answered → answered | 正文逐字一致，旧模型的相同断言原样留存。 |
| new-partial\|57\|0 | failed → partial | 回填三个表 4 原文行并标明实际表名，未拼接未核表注。 |
| new-partial\|75\|0 | failed → partial | 恢复缓释胶囊与注射溶液内容，2 处跨引标注。 |
| new-partial\|79\|0 | answered → answered | 正文逐字一致。 |

## 本机真实 35B

只读本机注册库与授权的主仓 `backend/.env`。使用 `default_agent_turn_v1` 的自部署 35B，D16 走阿里云。本机自部署锁在 16:20:37 至 16:21:40 持有，并发上限 4。各题采用 D16 最终生成轮的冻结用户消息，保留冻结分区及表绑定，由生产代码重建 system 和分项说明，`can_lookup=false`，清空 feedback。生产解析、纠正循环与 `finish()` 在冻结输入上运行，持久化用测试替身。

25 次真实请求，输入 526,242 tokens，输出 7,969 tokens，用量回执 25/25。纠正 0 次，同批 D16 纠正 8 次，D16 全冻结集 9 次。最终代码重放同一批真实原始输出，25/25 发布有据正文，19 answered、6 partial，55/55 出处逐号核到真实版本。实际调用首次第 34 行只发缺口，最终代码保留两份有引用的正文。其它输出改动只涉及出处标注前加“出处”，以免与现有名称待核提示混淆。逐次回执、原始答复、最终正文及引用归属见 `dev/d7s-live35b.jsonl`。

逐字摘录命中合计 88/130。结构化表格重排会影响该计数。下表列所答和缺项，语义判定由主会话负责。

| 行 | 输入 tokens | D16 → D7 状态 | D16 未确认 → D7 未找到行数 | 摘录命中 | 正文与题单要点 |
| ---: | ---: | --- | ---: | ---: | --- |
| 3 | 47,116 | answered → answered | 0 → 0 | 3/5 | 两规格各写孕中晚期禁用、发现妊娠停用和相关风险，未写替代治疗。首句泛化见 D16 已知瑕疵。 |
| 4 | 2,780 | answered → answered | 0 → 0 | 2/3 | 列出禁忌项原文与不良反应未收载，未写扫码看电子版，与 D16 同类缺项。 |
| 5 | 4,446 | answered → answered | 0 → 0 | 1/2 | 餐前半小时、凉开水且禁用热水、不得打开或嚼破三点均写。 |
| 12 | 58,162 | answered → answered | 0 → 0 | 7/7 | 持有人、生产企业、贮藏、包装、有效期、标准、文号七项俱在。 |
| 14 | 37,534 | answered → answered | 0 → 0 | 3/3 | 执行标准、批准文号和有效期分别给出。 |
| 16 | 5,925 | answered → partial | 0 → 0 | 1/4 | 表内头晕 57 例和“其他”说明回填，合计 114 未列，无法安全回填的 S24 略去。 |
| 22 | 5,761 | answered → answered | 0 → 0 | 2/3 | 片剂四项取代基和 D16 相同，化学式字形的既有名称误标保留。 |
| 24 | 24,609 | partial → answered | 1 → 0 | 1/3 | 两份均列卡马西平分类并补上抗惊厥药，ADT 定义与目的未写。 |
| 26 | 26,200 | partial → partial | 2 → 1 | 4/6 | 两份齐鲁分别列两项常见反应，赛升只列缺口，未解释其肝功能异常属于偶见。 |
| 28 | 17,453 | answered → answered | 0 → 0 | 3/4 | 三份均写注射速度、体位相关原文、肾功能减量、相互作用间隔、变色。 |
| 29 | 38,827 | partial → answered | 4 → 0 | 4/4 | 五份分别列询问及皮试、禁用与严重反应处理，未单列过敏后立即停药。 |
| 30 | 38,972 | partial → partial | 4 → 0 | 1/1 | 五份分别给低体重档，对恰好 2kg 仍不作换算。 |
| 32 | 20,321 | answered → answered | 0 → 0 | 2/4 | 三份分别列禁忌三条，麻醉限量的两组数值未写，D16 正文也未给。 |
| 34 | 15,330 | answered → partial | 0 → 0 | 0/4 | 两份各写未载消除半衰期，并带源编号。可选药代信息未写。模型标 insufficient 后由发布程序保留有据正文。 |
| 35 | 12,523 | answered → answered | 0 → 0 | 4/6 | 两份各列负荷、维持、最大速率和日上限，同版注射时间分别为控制在 5 分钟和超过 5 分钟。 |
| 38 | 4,874 | insufficient → answered | 1 → 0 | 1/2 | 真实首稿选了注意事项第 3 条，程序回填禁止条款，未选首部 S5。D16 存档首稿同时选的 S5 和 S40 均可回填。 |
| 39 | 13,621 | answered → answered | 0 → 0 | 3/11 | 两个厂家标题下各列左八右七，未另写“内容一致”。 |
| 41 | 10,350 | partial → answered | 1 → 0 | 4/4 | 两份分别列配置、滴速、极量和保存弃用条件，未单独写现配。 |
| 43 | 13,709 | failed → answered | 0 → 0 | 8/8 | 规格、文号和适应症已答，江苏华阳条数写成 6，题单及 D16 存档原稿均为 7。53 处出处按源版本显示。 |
| 44 | 23,114 | answered → answered | 0 → 0 | 9/9 | 有效期和文号都分版。D16 正文写双鹭 `YBH11802024` 与题干 `YBH111202024` 不同，本机首稿引用 `S124`，却把后者归给双鹭。D16 区分思美泰的 L-赖氨酸，本机首稿引用写着 L-赖氨酸的 `S154`，却把盐酸赖氨酸也归给思美泰。 |
| 45 | 7,174 | answered → answered | 0 → 0 | 2/3 | 两份均写六项缺少试验或文献，没有补编半衰期和消除途径，也未补儿童剂量酌减。 |
| 57 | 39,672 | failed → partial | 0 → 0 | 0/5 | 实际表 4 的三个目标单元格回填 57、31、38，并指出与题中表 3 编号不同。逐字表行格式不同，未发表无绑定脚注。 |
| 72 | 7,756 | failed → answered | 0 → 0 | 8/9 | 成都普什五个字段及两版浓度、频次差异，珠海联邦出处就地显示。 |
| 75 | 24,820 | failed → partial | 0 → 0 | 8/13 | 缓释胶囊和注射制剂分别回答含注射稀释，混悬液不在本次冻结分区。 |
| 79 | 25,193 | answered → answered | 0 → 0 | 7/7 | 两份分别列 A、B、C 和年龄、肾功能边界，未提示严重肝功能降低时加量需特别谨慎。 |

## 回归及测试

- 选材层 `REGRESSED=[]`、`NEW_WRONG=[]`、`WORSENED=[]`、`EXTRA_ADDED=[]`、`STILL_INCOMPLETE=[3, 89, 90]`。
- 送达逐字 315/349，65 行的目标文档和摘录对应片段与 D6 一致。
- `check-publication.py` 反例与正常结果全部通过。逐案正文在 `test-results/milestone-D7/publication-diff.jsonl`。

| 旧样本 | 与 D6 对照 |
| --- | --- |
| 16、31、33、38、50、54、87 | 正常引用与正文逐字一致。第 50 行附加的未核表注别名仍仅略去该条。 |
| 30 | 固定换算答复保留，4 条未答合并为 1 条。 |
| 57 | 真冻结件仍回填目标行，合成表注别名仍略去。未答资料由“未确认”改为合并文案。 |
| 90 | S32 表 1 正常结果逐字一致。只选 S38 由拒发改为 partial，显示实际表 2 的原文与表名。受限分项正文由拒发改为提取有效编号回填，模型的整表覆盖断言不发布。S38 作为整表种子仍拒绝，绑定有歧义仍提示澄清。 |

改写的既有测试断言均在 `test_source_qa_partitions.py`。

- `test_single_billing_catalogue_table_filter_reuses_complete_readback`、`test_named_table_binding_controls_ordinary_publication` 由硬拒改验普通正文发布和未核整表提示，原结构化筛选与回执的正反用例保留。
- `test_table_number_can_bind_unmatched_title_but_not_conflicting_title`、`test_bound_table_keeps_rows_when_an_unverified_note_is_selected` 改验读得到的错表行带实际表题、无法回填的行仍略去。歧义与无绑定表注用例保留。
- `test_bound_table_keeps_verified_rows_when_prose_excerpt_cannot_be_recovered`、`test_fences_citation_list_whitespace_missing_source_and_local_annotation` 改验合并缺口，仍核对未送达与不足上下文。
- `test_selected_document_excerpt_is_literal_and_its_notice_is_program_owned`、`test_selected_excerpt_cannot_drop_the_prohibition_or_publish_a_partial_window` 改验模型正文被去掉，已签发窗口回填，缺必需上下文继续没有可发布引用。
- `test_route_permission_uses_the_same_version_condition_instead_of_free_text`、`test_registered_permission_question_cannot_publish_from_storage` 改验原文与不对应提示，禁止模型自由许可结论。
- `test_partition_attribution_across_document_types`、重命名后的 `test_generation_publishes_cross_document_citation_without_correction` 改验真跨引直接发布且标注真实归属，未送达与不同解析、投影仍硬拦。
- `test_output_shape_tolerance_preserves_published_attribution`、重命名后的 `test_selection_only_quotes_own_version_and_rejects_undelivered_numbers` 改验只选同版编号及拒答不反转。旧提示签名与哈希、旧的拒绝文案继续固定。
- 新增的用例覆盖：一次纠正后只略去受影响分项，受限正文混入伪编号、未送达、分区外或 Markdown 外链，普通空正文 insufficient，带原文的普通缺口，摘录逐行淘汰、依赖局部标注、许可逐条原文、短名保留分段和核验文案。发布类用例均经过生产 `finish()`。

### 执行命令

后端使用主仓解释器，`PYTHONPATH="$PWD/backend"`，导入路径校验指向工作树。离线命令使用 `LLM_MOCK_MODE=true`，真实调用由单独进程在模型锁中执行。路径变量 `QA` 指验收数据目录、`RUN` 指 `test-results/milestone-D7`。

```sh
"$PY" -m unittest backend.tests.unit.test_source_qa_contract backend.tests.unit.test_source_qa_deadline_failure backend.tests.unit.test_source_qa_field_identity backend.tests.unit.test_source_qa_partitions
"$PY" tasks/label-identity-qa/replay_d7s_raw.py "$QA" "$QA/dev/d7s-raw-replay.jsonl" --baseline-replay "$RUN/baseline.jsonl"
"$PY" tasks/label-identity-qa/replay_resolver.py "$QA" --output "$RUN/replay-D7.jsonl"
python3 -I "$QA/dev/eval_ledger_targets.py" "$RUN/replay-D7.jsonl"
"$PY" tasks/label-identity-qa/replay_delivery.py "$QA" --targeted --identity "$RUN/replay-D7.jsonl" --output "$RUN/delivery-D7.jsonl"
"$PY" "$RUN/check-publication.py" "$RUN/replay-D7.jsonl"
PYTHON_BIN="$PY" ~/.yxdp2/ops/locks/with-tests-lock.sh scripts/dev/test-affected.sh origin/main --workers 4 --timeout 3000 --report-dir "$RUN/affected-final"
```

定向 120 项通过。离线模拟两次模型输出触发真生产纠正循环，第二次仍含无效编号时只略去该分项，其余正文通过 `finish()`。旧路径的提示哈希与 96 组失败码、阶段组合均和基线一致。门禁因多文档标题夹具判定退回全量，在同一测试锁下串行运行。首轮通过，耗时 1,132.094 秒，后端 17,935 项通过、154 项跳过，前端及运行时 214 条命令通过。补齐四个整表回执报错的核验文案后，再对最终版运行同一门禁。

最终版全量通过，4 组，耗时 1,142.658 秒。后端 1,403 个模块，17,935 项通过、154 项跳过。隔离项单独执行，2 项通过、1 项已登记错误、1 项已登记失败。前端、类型检查和运行时 214 条命令全部通过。回执为 `test-results/milestone-D7/affected-final/summary.json`。临时依赖链接已清理，两次门禁的 10 个临时测试库及相关会话均为 0。

## 已知与后续

- 旧路径及其他运行时的 R40 复核另立项。同名两版第 17 行、2kg 换算第 30 行、第 33 行取档和第 56 行相同判断属于已知模型语义范围，本批只改变机械发布边界。
- 表头或行列关系逐条提示及第 22 行化学式名称误标沿用共享呈现及检查。非标准 `[17]` 仍在非目标中。
- 第 44 行为已观察的真实内容退步。冻结回放保留了 D16 原件差异，真实 35B 首稿出现同版材料的语义误读。按“不退步”验收要求交主会话裁定，程序没有新增中文拦截规则。

NOT_READY

## 主会话裁定（2026-11-21 17:1x）

- 第 44 行退步：本机单次真跑把题干 `YBH111202024` 归给双鹭，又把“盐酸赖氨酸”归给思美泰。所引编号和资料版本都对，属于模型语义误读。D16 存档首稿已有同样的①误归，当时是被跨分项拒发、重写后才顺带改对，所以不是 D7 引入的。按 R40 与用户 11-21 选定的 A 口径，这类问题列为已知限制并报数，不阻断。
- 第 43 行把江苏华阳的不良反应条数写成 6（应为 7），同属语义类已知限制。D17 难例重跑会复测。
- 其余 23 题与 D16 相同，或者更好：
  - 第 24、29、41 行每份资料都分别作答，“未确认”行数从 13 降到 1；
  - 第 38、43、57、72、75 行能发布；
  - 纠正次数 0；
  - 出处标注 55/55 处与真实归属一致。
- /simplify 检查无改动：被删的符号没有残留引用，新增函数都有调用。
- 结论：MILESTONE_D7_READY（主会话裁定）。
