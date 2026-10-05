# PPI run 8 两处修正交付报告（2026-10-05）

## 目标与现场事实
完成条件：纠正单张供药与总疗程的混淆，消除宿主可确定的预防/不适用维度人工缺口；只读重放保存响应并列出计数与序号；本 worktree 全量 0 failures / 0 errors；交付新内容和导入步骤，不提交。
分支 `fix/ppi-run8-followup`；开始 HEAD / merge-base(origin/main) 均为 `78983f619dd7fb08ed62c055c9169095434fb352`（含 #662/content v4）。开始只有既有未跟踪 `.codex-out/`，原 prompt/log 保留。
因果链：指南总疗程下限进入模型上下文但未明确禁止其作为单张供药下限 → 序号60模型作负向 duration → 宿主没有方向校正。conditional_indication 默认要求13维度全覆盖，宿主没有该维度的无联用药适用性/风险补判 → 模型漏项、询问与本处方无关的手术史或给负向但依据不成立 → 本维度需人工 → 整张需人工。

现场读取 parent `9b30fe32-0834-4383-90ba-ecc21c779e4c`：59张成功结果，序号54 `workflow_retrieval_failed`，没有模型响应。标签文件有合理25、不合理24、需人工11；其中合理标签只有24张有结果，正好是原说明的5合理+18需人工+1不合理。使用总分母60，技术失败单独列出，不造第60个响应。

## 接线、库存与授权
已读两份优先规范、`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 和能力索引。任务明确授权宿主/content改造及回归，按该既有授权实施，没有另创平台机制。
现场 owner：`ppi_review_workflow.fixed_definition/definition_content_version`、`general_workflow_v2_executors.exec_llm/exec_table_review_result`、`table_review_result_contract.bind_guideline_delivery`、`ppi_io_control.validate_io_result`、导入脚本。复用 `general_workflow_v2` 主轨、原药品类别/master、年龄/供药事实、v4风险资产、原检索/交付/绑定与输出surface。当前skill `0ef71931-127c-4ee3-a843-51bd10d6b23d`、version `08453fcb-eeff-4d20-8f0a-c5cb9e226052`，冻结定义识别为v4；8份冻结知识文档与parse库存从parent marker核对。
结论：扩展现有内容到v5；不新建skill family/package/template/runtime/服务。通用产品/全平台template盘点为N/A，本任务不选新入口；当前主轨已有代码调用及隔离PG导入验收。生产发布资格仍由原导入/编译/发布入口决定，未执行生产导入。
硬判范围：宿主已算且能确定的用量上限、同处方药类/成人/非注射适用性、既有v4风险口径。非硬判：未知分类、未覆盖风险、儿童或注射的临床判断、不可计算供药。非负向可依处方事实；不合理仍须本次本处方实际交付、身份和原文均核实的basis。输出仍是模型初评，药师审核pending。

## 修改与理由
1. 新增 `backend/app/data/ppi_review/content.v5.json`，checklist `ppi-checklist/v5`，policy `ppi-run8-followup/2026-10-05-v5`。v1–v4内容不动；识别、输入、schema、检索、模型提示和结果出口接入v5；默认导入新v5草稿。
2. v4三条 `guideline_courses`（duodenal_ulcer、peptic_ulcer、gerd_initial）的 `min_days` 原来只有JSON上下文/检索消费，没有宿主“小于min_days”数值硬判。检查了当前PPI服务、宿主contract及旧独立engine引用；旧独立engine不在本运行调用链，不修改其数据。v5将三条下限改为 `recommended_course_min_days`，显式 `supply_lower_bound=false`，仅作总疗程/续方提示，保留指南原意与上限/例外。
3. duration只对超量作宿主负向：急性>7日、急诊急性>3日、已有明确疾病上限及例外。宿主可核的急性/三条课程、全部PPI供药已计算且未超限时，补合理并提示按疗程续方。单纯“慢性”不能证明未超过某疾病上限：慢性胃炎、喉咽反流、混有未覆盖慢性病的场景仍留模型，不为了提升标签一致把所有慢性duration放行。GERD没有统一上限，不把56日当上限。
4. 按“duration只对超量判不合理”停止v5中旧 `inherit_duration_without_indication` 调用，并删除相应提示口径；适应证负向继续在indication/预防维度。否则该维度仍会因非超量问题负向，和本次要求矛盾。v4保持历史继承逻辑，因此离线旧版完全可复现。
5. 无抗血小板/抗凝/NSAIDs/糖皮质激素触发药，宿主标conditional_indication `not_applicable`（沿用输出协议verdict=合理），prompt明确省略该项；模型乱填/漏填/缺手术史不改变宿主结论。治疗适应证成立不改变这条适用性判断；有触发药仍判断预防。
6. 有触发药且v4风险口径已能定时，同一宿主风险草案用于gastroprotection和conditional_indication，覆盖漏项及模型人工；负向仍经过原basis验证。未覆盖的抗血小板单药/注射抗凝/单独激素上下文继续“模型判断+宿主事实”，不自创全新风险政策。
7. 对有触发药但某预防维度漏项，复用另一个已经通过宿主验证的完整预防结论；仅复制本处方、同一风险目的、无gap的结论。负向必须已有有效basis。若两项都没有完整判断且宿主风险口径未覆盖，仍是真实未判定，不能补造合理；这条合成反例已覆盖。本run的有触发药样本没有新增“纯漏项”需人工。
8. 其他维度的处理如下。v5中宿主NA分支若遇到模型断言不存在的药物，冲突仅留审计，不再反向把宿主确定的NA降人工；适用维度仍保留原事实/证据规则。

| 维度 | 宿主可确定情形 | 本次处理 | 留人工的真实边界 |
|---|---|---|---|
| gastroprotection | 无触发药；v4风险已有结论；完整同目的预防判断可复用 | NA/风险补判；新增已验证互补维度复用 | 未覆盖且尚无完整判断/负向依据未核实 |
| pediatric_special | 明确年龄≥18且有宿主年龄来源 | 原NA补项保留；模型冲突只审计 | 未成年/年龄未知不能猜儿童用法 |
| diluent_admin | 所有PPI明确非注射途径 | 原NA补项保留；模型冲突只审计 | 注射/未识别途径仍需临床判断 |
| duplicate、ddi_clopidogrel、ddi_other | 无对应联用药或单药 | 原NA补项保留；模型冲突只审计 | 未收录其他药不等于没有DDI，保留模型 |
| duration | 已算供药且上限口径能确定 | 新合理/超量补判 | 未覆盖课程/不可算供药不能猜上限 |
| indication、drug_choice、dose、frequency、route | 除既有确定性负向外没有可复用的新临床结论 | 不因“漏项”虚构合理 | 原模型与证据边界保留 |

## 离线重放
`.codex-out/replay-run8.py` 使用直接psycopg只读、repeatable-read事务；禁用dotenv读取，仅在内存载入处方/响应，不导出处方、reason/gap prose。标签只在点评完成后做末端比较，不进入规则或提示词。
59个完整、未截断响应先走原 `_parse_llm_output`，分别过v4/v5；旧v4的verdict、assessability、gap_reasons逐维度59/59复现。645条保存delivery身份：118条用已保存basis定位并对照冻结chunk；527条以实际交付全文在冻结doc/parse中唯一匹配定位。全部核实doc/chunk/page/parse/projection，按原run/item/registry重建内存receipt，再过未改的delivery/basis校验。没有新检索或新模型判断；这证明宿主修正效果，不能声称新prompt真实运行已成功。
标签SHA256：`3af4f5d2950b3228fe7ade67b0ba3e2cc53e1d2f3bf246d4eee759c288f055c6`。

| 指标（总分母60） | 保存run8 / v4复现 | v5宿主重放 |
|---|---:|---:|
| 与标签一致 | 33/60 | 37/60 |
| 合理 | 7 | 14 |
| 不合理 | 30 | 28 |
| 需人工 | 22 | 17 |
| 无结果/不可重放 | 1（54） | 1（54） |
| 合理/不合理硬冲突 | 1（60） | 0 |
| 标签不合理24张一致 | 24 | 23（24变需人工） |
| 标签合理25张一致 | 5 | 11（54始终无响应） |
| 标签需人工11张一致 | 4 | 3 |

新增一致序号：7、9、10、16、40、51；失去原一致：24、35。24原有conditional负向，在无触发联用药时不再保留该负向；indication负向依据仍未核实，所以变需人工，不补造原文。35新duration能定为合理且其余维度完整，整张变合理，而provisional标签需人工。标签未经正式临床签署，不把维持所有原标签一致当作修改宿主规则的依据。
序号60：duration不合理→合理，conditional→NA，但dose仍为模型自主需人工，整张不合理→需人工；没有擅自改剂量维度以凑标签合理。
conditional需人工31→1，漏项7→0；duration需人工16→24：移除无指征继承后11个被旧负向覆盖的原模型人工恢复，另有3个旧人工由可确定上限补合理。该维度增加不代表全处方新增24个人工失败；汇总仍按既有不合理优先。

### 整张判定发生变化的序号

| 序号 | v4→v5 | 标签 |
|---|---|---|
| 7 | 需人工 → 合理 | 合理 |
| 9 | 需人工 → 合理 | 合理 |
| 10 | 需人工 → 合理 | 合理 |
| 16 | 需人工 → 合理 | 合理 |
| 24 | 不合理 → 需人工 | 不合理 |
| 35 | 需人工 → 合理 | 需人工 |
| 40 | 需人工 → 合理 | 合理 |
| 51 | 需人工 → 合理 | 合理 |
| 60 | 不合理 → 需人工 | 合理 |

### 各维度需人工原因（计数与序号）
仅导出固定宿主原因码；计数为原因覆盖处方数，可重叠，不包含患者原文。没有需人工的维度也列出。

| 维度 | 原因 | v4计数 / 序号 | v5计数 / 序号 |
|---|---|---|---|
| indication | asserted_drug_absent_from_prescription | 1 / 58 | 1 / 58 |
| indication | model_manual_assessment | 6 / 20、23、31、38、50、59 | 6 / 20、23、31、38、50、59 |
| indication | 依据未核实 | 11 / 2、3、6、14、24、34、37、41、45、46、47 | 11 / 2、3、6、14、24、34、37、41、45、46、47 |
| gastroprotection | model_manual_assessment | 1 / 42 | 1 / 42 |
| gastroprotection | 依据未核实 | 1 / 58 | 1 / 58 |
| drug_choice | 无需人工 | 0 / — | 0 / — |
| dose | model_manual_assessment | 2 / 15、60 | 2 / 15、60 |
| frequency | 无需人工 | 0 / — | 0 / — |
| route | 无需人工 | 0 / — | 0 / — |
| duration | asserted_diagnosis_absent_from_prescription | 1 / 33 | 1 / 33 |
| duration | model_manual_assessment | 13 / 1、4、19、23、24、39、42、47、50、55、56、57、59 | 23 / 1、4、5、11、13、17、18、19、22、23、24、27、28、36、39、42、43、47、50、55、56、57、59 |
| duration | 依据未核实 | 2 / 35、40 | 0 / — |
| diluent_admin | model_manual_assessment | 1 / 41 | 1 / 41 |
| duplicate | 无需人工 | 0 / — | 0 / — |
| ddi_clopidogrel | asserted_drug_absent_from_prescription | 1 / 33 | 1 / 33 |
| ddi_other | model_manual_assessment | 2 / 21、25 | 2 / 21、25 |
| pediatric_special | model_manual_assessment | 1 / 26 | 1 / 26 |
| conditional_indication | model_manual_assessment | 12 / 2、3、14、17、20、22、23、28、31、38、46、59 | 0 / — |
| conditional_indication | required_check_missing | 7 / 7、9、10、16、34、50、51 | 0 / — |
| conditional_indication | 依据未核实 | 12 / 4、6、11、15、19、27、29、37、41、45、47、58 | 1 / 58 |

## 规则必要性审计
没有新增整处方格式门禁、尝试次数、字数/数组个数上限。当前改动的新增/保留条件逐条回答如下。

| 规则/限制 | 防的实际风险（例） | 更简单手段是否已覆盖 | 违反时如何处理 |
|---|---|---|---|
| v5冻结版本、精确定义识别 | 改写v4使旧run定义无法识别，误走其他宿主出口 | 原execution hash owner已覆盖；只新增版本 | 非模板交原路径，不冒认v5 |
| 仅总疗程建议下限，不作供药下限 | 序号60把一次供药不足当治疗失败 | 宿主供药事实+上限判断即可，删去下限负向 | 不处罚短处方；续方提示 |
| 已算全部PPI、课程覆盖后才补上限合理 | 单纯慢性分类掩盖其他疾病的明确上限；未知供药冒充28日 | 原计算状态/课程词表已覆盖，不加新绑定编号 | 交模型；必要缺口只本维度人工 |
| 超量负向及疾病例外 | 急性8日、急诊4日或超过溃疡上限；巨大溃疡例外被抹掉 | 原上限事实+原basis owner，未新增门 | 原文未核实仅本维度人工 |
| 无触发药直接NA；宿主NA冲突只审计 | 31项人工中模型漏项/问手术史，宿主已经知道本方药类 | 原drug class/master及年龄/route即可 | NA补项，不导致整张失败 |
| v4风险草案跨同目的维度复用 | 明确65岁NSAIDs风险仍因conditional漏项人工 | 原风险事实/草案已覆盖，不加新临床阈值 | 已知则补；负向证据不足只本维度人工 |
| 已验证预防结论才补另一个漏项 | 直接复制未核实负向、不同语义或未完成判断 | 原验证后check及gap/basis足够，无新协议 | 不复用不完整判断；确无结论仍人工 |
| duration不再继承无指征负向（删除） | 同一适应证问题虚增疗程负向，违反本次“只判超量” | indication/gastro已指出原问题 | duration独立，不重复处罚 |
| 不合理仍须同run/item/registry、允许文档、页码、当前实际交付quote | 另一处方、旧版本或未读原文支持负向 | 原bind_guideline_delivery/quote matcher已覆盖，完全复用 | 丢无效引用；有有效basis保留；否则仅该维度人工 |
| 规范化quote、24字符且80%共同片段fallback（保留） | OCR排版差异；仅药名偶合冒充临床条款 | 原NFKC/去空白标点先用，fallback未改 | 单条引用无效不整项失败，不放宽证据 |
| 13维度、漏项/重复判断修复（保留） | 真正没作dose判断不能默认为合理；异判重复不能挑第一项 | 原repair_result_structure+本次宿主补判已覆盖 | 能定就补，不能定只本维度人工 |
| 数组上限取消、文字软截断标记（保留v4行为） | 文字失控影响展示；条数本身不证明医学正确 | 自动修复/去重，不需数组上限 | 超长仅截断标记，不整项失败 |
| JSON围栏、别名、容器、引用出处修复（保留） | 可恢复响应误作技术失败 | 原parser/repair唯一交付匹配足够 | 修得了就修；完全无对象才原技术失败 |
| 检索12条常规配额/渲染预算/literal limit8（未改） | 常规文本挤掉必要依据 | 原分组与补检索已覆盖；实际交付边界不变 | 缺原文仅相应负向人工；离线不补搜 |
| admin/ACL/同code冲突导入检查（保留） | 覆盖旧资产或导入无权知识 | 原skill_service/DbDependencyResolver即可 | 不导入，旧资产不改 |
| 既有60张/20文档输入范围、16384生成预算及调用error_policy（未改） | 既有产品/资源边界，不能证明医学正确 | 本任务固定范围不触及，无新增次数门 | 沿用原入口；扩大范围另议，不增加格式失败 |
| 既有编译prompt 8000字符硬门（未改全平台owner） | 首轮新v5因重复说明+JSON空白超长而被拒编译；未发现医学帮助 | 已无损压缩JSON空白，v5可正常编译；更简单的是资源预算提示 | 本任务已不触发；建议Later将全平台格式类硬门软化，不能声称其有临床价值 |

## 验证
新增合成回归15项，覆盖三条课程下限/GERD28日、明确上限边界及溃疡例外、急性7日/急诊3日、不可算供药/未覆盖慢性、无指征不继承、无触发药NA、有触发药仍评预防、v4正负风险/缺证据、互补维度漏项复用/真实未判定反例、成人/非注射/无药冲突只审计、v1–v5识别及实际exec_llm prompt/schema。导入验收使用专用测试库，验证private/unpublished、新v5/version_label和原编译流程。
首轮29项包含1个导入error：新policy序列化prompt超过既有8000字符编译门；已无损去除JSON空白，复跑29项0失败/0错误。此后增加“仅慢性不能定上限”回归，由最终全量覆盖。没有把失败隐藏成通过。
完整全量结果和清理记录见最后一节；没有前端改动，tsc为N/A。

## 新版本与导入步骤（本次未执行生产写入）
固定定义execution hash：`6a47ebed18aa6fa573d2dfbba39478969e1406b4bfc049513bfb076b2a0098ee`；judge静态prompt 7950字符（无损JSON空白压缩），无患者内容定义副本 `.codex-out/ppi-run8-followup-v5.workflow.json`。
content SHA256：`ed62ad874a97f34cf280aba0ea9c85b70c59dcaf422c7f5cba4b7edd62f8b577`。
在获得生产导入/发布授权的环境，由Claude或操作者使用本分支代码，保留旧skill/version；不要恢复/覆盖run8。

```sh
PYTHONPATH=backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python scripts/import_ppi_review_workflow.py \
  --content-version v5 \
  --skill-code ppi_review_run8_followup_20261005_v5 \
  --admin-user-id <ADMIN_UUID> \
  --doc-id 2a8fed7b-3954-46a1-8d75-e16c9021a746 \
  --doc-id 344036e0-e763-440b-bd7f-abd652bb2b11 \
  --doc-id 4925d0cf-b06c-4091-a35a-c1273ee2f9b1 \
  --doc-id 62311f88-6ac6-42b1-b94a-987ac533a2af \
  --doc-id 87045b86-2ba0-4017-bb1a-c193ccc14532 \
  --doc-id b3b9e47d-d713-479c-8ad5-545ccd80c28a \
  --doc-id d11fb7ad-f11f-446b-a295-f939817dfc5d \
  --doc-id f5a8ecf4-5ff6-4f28-907c-d8800794e185
```
返回 `published=false` / editor_url；新version_label `ppi-run8-followup-20261005-v5`。经现有编辑器/编译/发布路径核v5、8文档绑定后发布。真实重跑使用原仓库外输入与已确认mapping、新parent、同知识scope及获准的非禁用模型；标签只用于末端比较。核对最终实际交付与basis，尤其序号54检索失败恢复、序号60的dose自主人工、未覆盖疗程的模型提示效果。离线37/60不能替代新模型实跑成绩。

## Now / Later / Not needed
**Now**：上述两处宿主/content修正、相邻维度确定性补判、离线计数/序号、回归、分支全量、导入步骤及报告。
**Later**：授权导入/发布v5和真实60张重跑；正式临床标签复核；需要时单独讨论未覆盖疗程/风险口径；全平台格式类硬门软化应在owner范围内处理。
**Not needed**：真实模型调用、全局模型/部署修改、MiniMax配置、重建KB、新runtime/证据协议、扩大临床风险模型、大benchmark、前端/npm安装、main副本或main测试比较、提交/推送/合并。

风险：37/60是保留旧模型响应的宿主重放；未覆盖真实临床缺口不会自动放行。provisional标签与单张技术失败不能被规则“修成”临床事实。生产导入/发布与新模型质量尚未执行，属于交付后的授权阶段。

## 最终全量结果与清理
从本worktree的 `backend/` 执行：

```sh
cd backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ppi_run8_followup_20261005_test PYTHONPYCACHEPREFIX=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppir8/.codex-out/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
```

`Ran 12285 tests in 405.417s`；`OK (skipped=114)`；进程exit=0：0 failures / 0 errors，12171项执行通过（含全部15项新增回归）。日志 `.codex-out/full-tests.log`；生成的测试夹具凭据与历史私有skip文件标识已遮盖；没有导出或测试main副本。
114项skip均有明确条件，不能说成已通过；汇总 `.codex-out/full-test-skips.json`：

| skip原因 | 数量 |
|---|---:|
| historical patient recording missing under ~/.yxdp2; set PRP_REAL_EVIDENCE_DIR with the original PDF/OCR/answer pack | 31 |
| Set LIBRARY_PR1_INTEGRATION=1 + PG available | 24 |
| Set LLM_MODEL_SWITCH_PG_INTEGRATION=1 + PG available | 11 |
| Legacy direct Skill creation/edit/eval tool contract retired by 415e98905; current authoring uses transient drafts and separate preview/test tools | 6 |
| Set LIVENESS_PG_INTEGRATION=1 + PG available | 6 |
| retired Python Default Agent chat path removed by 7866359a6; current Pi chat has separate Host/adapter tests | 6 |
| Skipped: set RUN_DB_TESTS=1 to run database tests | 5 |
| opt-in temp-table PostgreSQL tests | 4 |
| Set KB_REPAIR_PG_INTEGRATION=1 + PG available | 2 |
| Set SKILL_ASSET_IMPORT_PG_INTEGRATION=1 + PG available | 2 |
| RUN_ISOLATED_GROUNDED_AUDIT未显式启用 | 2 |
| 仓库外真实病历夹具缺失（省略历史文件标识） | 2 |
| OS ps lstart is unavailable in this sandbox; real process receipt binding cannot be proven | 1 |
| OS ps lstart is unavailable; live cross-process receipt binding requires host process metadata | 1 |
| Set SKILL_REGRESSION_SUITE_PG_INTEGRATION=1 + PG available | 1 |
| Skipped: set RUN_DB_TESTS=1 and ensure PostgreSQL is available | 1 |
| compile Node projection and set NODE_REVIEW_PROJECTOR | 1 |
| local external model capture packs are not delivered by Git; real-run qualification needs both original packs | 1 |
| L7_MEDICATION_SNAPSHOT未提供（可选冻结快照） | 1 |
| private historical evidence remains outside source repository | 1 |
| real sandbox image smoke requires PPI_V2_SANDBOX_INTEGRATION=1 and an available Docker daemon/image | 1 |
| RERANKER_TEST_PG_DSN未设置（该用例不使用通用TEST_PG_DSN） | 1 |
| set DEFAULT_AGENT_KB_RETRIEVAL_PG_INTEGRATION=1 | 1 |
| set RUN_PG_INTEGRATION_TESTS=1 | 1 |
| 本地真实数据缺失，跳过 sanity | 1 |

`git diff --check`通过。开始确认专用库不存在后创建，仅测试使用；结束已执行 `DROP DATABASE ppi_run8_followup_20261005_test`，删除本worktree `.codex-out/pycache`。保留原 `.codex-out/prompt.md`/`codex.log`，本任务仅保留小型重放脚本/汇总、定义和测试日志；处方与完整模型响应只在只读DB及进程内存，未写入仓库。没有读取/打印.env或生产密钥，没有真实模型调用、生产导入/发布、提交/推送/合并，没有修改主checkout或MiniMax配置。

READY
