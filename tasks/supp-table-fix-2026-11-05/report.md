# 正文补录破坏续表衔接：根因、修复及验收

工作区：`yxdp2-wt-suppfix`；分支：`fix/supplement-table-continuation`；基线：`cd051ac303eeed8bb7fae8135a6bb905931fdd47`（本次开始时 HEAD 与 main 相同）。

## 结论与完成条件

问题由补录的 IR 排序重写引入，普通重建保留续表。补录混淆了两个不同序号：表自身的 `order_index` 和图文共用的 `page_order_index`。此外，第 5 项检查查实同一排序代码还会重复计入图片源块与一等图对象，破坏图注邻接。

修复仅在 `backend/app/services/text_supplement_contract.py`：保留表/图自身的序号；图对象与其源图片块只占一个阅读位置。没有修改续表判定、共享切片器、结构标注规则、模型、检索策略或前端。

验收结果：三份真实 before IR + 原 repair operations，经 `apply_operations → rebuild_document_ir_derived_fields → 新 v16 annotation → Projection v3 → 校验/证据重放` 后，28 个续表窗口的 `evidence_text`、`search_text` 与历史 before 导出逐字相同；全部原有表格切片也相同；7 个补录操作的文字仍进入切片。用同一构建器比较补录前后，补录单位及直接相邻边界以外的 700 个窗口差集为零。6 个图的图注关联全部保持原样。

## 输入与可复查证据

- 原始只读夹具：[middle-export-3docs.json](evidence/middle-export-3docs.json（仓库内为 backend/tests/fixtures/text_supplement/table-continuation-real/middle-export-3docs.json.gz）)，SHA-256：`192ac0f1d9537f4f7e01f49a12c892356bb8bf7fee38dd33f40b93d55149cae8`。未改写该文件。
- 原始症状：[symptom.md](symptom.md)。
- 可重跑因果对照：[verify_real_evidence.py](verify_real_evidence.py)；结果：[offline-comparison.json](evidence/offline-comparison.json)。脚本用 `git show cd051ac30:backend/app/services/text_supplement_contract.py` 在独立命名空间执行原补录代码，不切分支、不覆盖生产文件。
- 真实回归：[test_text_supplement_table_continuation.py](../../backend/tests/unit/test_text_supplement_table_continuation.py)。直接读取完整导出中的真实 IR、operations 和逐窗口预期，不人工拼造三份资料。

## 续表在哪一步判定

1. **解析事实层**：`document_mineru_ir_service.py:2437` 为解析合并后的表赋 `order_index=len(tables)+1`，表示表序列；图文在页内的位置另用 `page_order_index`，多页表还有 `page_order_index_by_page`。两者含义不同。
2. **补录层**：`apply_confirmed` 将确认操作持久化为 `repair_kind=text_supplement`；worker 的 `build_text_repair` 执行 `apply_operations`。原实现最后遍历全文所有页，对 entries 中的文本、表、图一律执行 `order_index=page*100000+index`。所以补录在别页，仍会改坏没有补录的表。
3. **重建层**：`document_structure_repair_service.build_repaired_ir_bundle` 更换 parse 身份，调用 `rebuild_document_ir_derived_fields` 重建表行、HTML、指标和 IR hash。该函数不会恢复表序号，错误因此继续传下去。
4. **标注层**：`canonical_ingest_service._resolve_v3_derived_layers` 按当前 IR hash、schema 和 ruleset 身份重用或新建 annotation。三份实际 before/after artifact 都是 `document_structure_rules/v16`，各自 `document_ir_hash` 均匹配对应 IR；不是拿旧 hash 的标注误配新 IR。
5. **投影层**：`document_retrieval_projection_service.resolve_table_continuations`（178 行起）建立只读派生视图，不修改原始表/单元格。
   - 显式 `续表 N`：寻找同 parse scope 的编号表，优先先前表；列数相同且无自有列头时继承列头。此分支不是本次三个案例的触发分支。
   - 无自有表题、无自有列头：要求与前表同 scope、**`current_order == prior_order + 1`**、同列数、同页或紧接下一页、前表有表题；还必须证明重复列头、下一页首表，或同页下一阅读栏且中间无正文/前栏已结束之一。
   - 成功后继承表题并追加一次 `（续）`，记录 `_continuation_source_table_id`；继承原列头的文字与身份，严格识别并去除重复列头行。没有更换 table/row/cell ID，也没有改结构可信状态。
6. **切片与检索正文**：`render_table_row` 用上述派生表题及列头生成 evidence；`linearize_table_row` 生成检索句。未通过继承时，两者看不到前表上下文，于是出现无表题、无列名及“在该表格中…”的退化。

本次四组续表都无自有标题/列头，满足同列数、下一页首表证明；唯一被补录破坏的续表条件是表自身序号的紧邻性。原始 table/cell ID、caption、header 路径和表资产没有丢失。`restore_heading` 的文本块拆分和新 heading ID 是操作本身的预期行为，没有改变这些表的类型或身份。

## 三份各自的触发点

下表的“错误补录序号”同时由原代码离线重现和实际 after IR 交叉核对。表 ID 省略共同前缀 `dtable_`。

| 资料及表对 | 页 / 列数 | before 表序号 | 错误补录表序号 | 受影响续表窗口 |
|---|---|---|---|---:|
| 36e3afa1：`d5c08b445af2129a16c762d2` → `cff07f6d8baab3124c81cff1`，表 5 EINSTEIN CHOICE 出血事件 | 1→2 / 4 | 6→7 | 100102→200000 | 5 |
| 36e3afa1：`429cbba41d1f14b21f088ff8` → `07862b893b7a4a1ac625ab00`，“全性结果” | 3→4 / 4 | 15→16 | 300069→400000 | 2 |
| 62de9eed：`2726007176ef930ae516c873` → `3f7d0b9945e56fe1a92d423f`，表 2 药品相互作用 | 1→2 / 3 | 2→3 | 100026→200001 | 20 |
| 86dbc083：`ade80ea2c8400e32095b2fb6` → `8508e15adc8056e983085d36`，表 1 不良反应频率 | 1→2 / 5 | 1→2 | 100042→200005 | 1 |

**36e3afa1 利伐沙班**：5 个操作。第 1 页恢复【用法用量】的锚点在原页内位置 27，早于首段出血表位置 101；第 2 页两处纠字位置 22/24、恢复【禁忌】的锚点位置 19，都晚于该页续表位置 1；第 4 页【有效期】插在包装后，锚点位置 59，晚于该页续表位置 1。第 3 页没有补录，表 15 的序号仍被全篇重排改坏。因此不是新正文真的插进了两段表之间。

**62de9eed 丙酚替诺福韦**：仅第 2 页插入【贮藏】30℃以下保存。续表原位置 2；插入锚点 `dblock_c038a7bf6250bbe15e4627b8` 在位置 3，随后是位置 4 的正文块。插入发生在续表之后；第 1 页没有操作，却同样被重排。20 个原续表窗口中，错误版本 18 个共同窗口内容改变，另 2 个窗口因失去上下文后文本缩短而消失；并非表的两行被删。修复后全部 20 个窗口恢复。

**86dbc083 去氨加压素**：仅将第 2 页 `dblock_1ab965446f65d8962f92dd20` 的 `[44:48]`、`[禁局]` 恢复成独立【禁忌】。原块页内位置 7，晚于续表位置 6。它拆分的是表后的既有文字，不是向两段表间插入正文；续表 table ID、块类型、列数均未改变。

导出不含 PDF/确认页图片，本次没有声称重新看过原图。上述插入位置来自真实 IR 的阅读顺序、锚点/字符范围和 repair 中的 source_bbox/确认记录；三份均没有“新文字确实插入两段表中间”的情形。另有负例测试实际向两栏表之间插入正文，仍阻止继承。

## 普通重建与补录重建对照

所有对照调用同一个当前 main 派生字段、v16 标注和 v3 投影构建器；原代码补录对照则先执行固定提交的原 `apply_operations`。无网络模型、embedding 或 Qdrant 调用。

| 资料 | before 导出切片 | 不补录普通重建 | 原代码补录重建 | 修复后补录重建 | 修复后续表 evidence/search 差异 | 边界外 evidence 差集 |
|---|---:|---:|---:|---:|---:|---:|
| 36e3afa1 | 513 | 513 | 517 | 517 | 0 / 7 窗口 | 0 / 495 窗口 |
| 62de9eed | 121 | 121 | 121 | 123 | 0 / 20 窗口 | 0 / 78 窗口 |
| 86dbc083 | 130 | 130 | 131 | 131 | 0 / 1 窗口 | 0 / 127 窗口 |

普通重建的全部表格窗口 evidence/search 与历史 before 完全一致。原代码补录重建的全部表格窗口与实际 after 完全一致。修复后全部表格窗口又与 before 完全一致，因果链闭合。62de9eed 修复后的 123 是保留原 20 个续表窗口，再加入补录内容的正确数量，不以错误版本 121 为目标。

**历史序列化差异单列**：历史 before 导出与当前 main 普通重建之间，36e3afa1 有 2 个、62de9eed 有 6 个正文窗口的首尾换行不同；86dbc083 为 0。逐项比较确认正文非空白文字相同，且此差异在不执行补录时即出现，与 main 已采用保留原文空白的序列化一致。没有为本修复改动空白处理。通用差集严格比较**同一构建器产生的 before/after** 原始字符串，未 strip、未模糊匹配；续表及全部表格断言则直接以历史导出为预期。没有把这 8 处既有序列化差异算作补录边界例外。

## 修法与必要性

1. 页内重排继续更新图文共用的 `page_order_index` 和逐页锚点；仅对真正的文本 block 更新文档阅读 `order_index`。表自身的序号、间隙及图对象已有的序号/缺省值保持原样。这样恢复的是输入契约，没有让解析器或投影器迁就损坏的数据，也没有直接复制旧切片。
2. 同一图片通过 `source_block_id`/`source_block_ids`/原有 `source_item_id` 绑定识别其一等对象。源块仍保留在 IR 供追溯，页内排序只计一等对象一次；源块同步到对象所在位置。补录单元列表也使用这一绑定，避免重复暴露同一图。

第二项来自第 5 条检查的真实失败：利伐沙班第 3 页没有任何补录，原代码仍把源图片块和图对象各排一次。图 2 的标题/图原位置为 51/52，错误补录后标题/源块/图为 50/51/52；图 4 从 60/61 变为 61/62/63。`figure_caption` 只认图对象前后一个位置的标题，因此两处图注变空。新真实回归在修复前 6 个图子项失败，修复后图注和源块位置都通过。它没有表现为原测试的切片 evidence 差异，是因为这些未结构化图没有生成相应可引用图结构切片；不能仅靠切片差集断言图注安全。

保留现有严格续表条件，包括同 scope、表序号差 1、同列数、首表/重复表头/换栏证明。反例覆盖不连续表序号不能被重编号成连续，以及同页两段表之间真的插入正文时必须停止继承。

## 其他依赖相邻、顺序、ID 的派生结果（要求 5）

| 派生结果 | 实际依赖及检查 | 是否修改、原因 |
|---|---|---|
| 章节路径、【】标题子切片、章节父块 | `document_structure_annotation_service._ordered_ir_units` 按页号、页内位置、块/表类别和字符跨度排序；`document_label_heading_service` 按原 block ID + 字符范围生成虚拟子块，并检查页边界。真实回放既有窗口的路径分别变化 54/0/7，来自确认恢复的标题，例如“规格/给药选择”变为“用法用量/给药选择”、恢复【禁忌】与【有效期】。所有表格 search_text 不变，边界外 evidence 不变。 | 标注/标题算法未改；按新 IR 正常重建，保留标题补录的预期作用，不能复用旧 annotation 抹掉它。 |
| 表题、列头与续表链 | 表序号、页序、同 scope、列数、首表/重复表头/栏区证明；派生列头保留原 header cell ID。 | 改补录的索引写入，续表模块不改；28 个窗口逐字重放通过。 |
| 表格脚注及其引用 | 原表 `footnote`、符号/编号、单元格和表 ID；生成表注 ID 与行关联。全部表对象非位置字段和 cell 数据原样，全部表格行/表注窗口 evidence/search 与 before 相同。 | 脚注算法未改，没有发现这三份的关联退化。 |
| 图注 | 自有 caption 优先，否则同页 `page_order_index±1` 且符合“图 N/Figure N”。真实发现图 2/4 受重复占位破坏。 | 已在补录排序/单元枚举中修复重复占位；图注识别规则未改。全部 6 图回归通过。 |
| 跨页段落阅读组 | `document_reading_group_service` 按 source item/文件 hash/原文 hash 分族，要求 fragment_count/index、完整来源回执、页位、章节路径及窗口完整性；不凭裸邻接拼正文。三份真实投影都是 0 个阅读组。 | 未改，不虚构真实正例；现有 reading-group 模块的来源绑定、变更拒绝及重放测试已运行。 |
| 引用身份与 annotation/projection 缓存 | 新 IR hash、新 parse 身份、ruleset、annotation hash；source unit 由原块/表/行 ID 派生，chunk ID 另含 projection 身份。实际导出各自 hash 匹配；新回归更换 parse ID、重建/校验新标注，并重放每个续表窗口。 | 未改身份或缓存策略；不拿易变的 chunk ID 比内容，按 source_unit_id + window_index 对齐，避免漏掉多窗口行。 |
| 原始视觉源块与一等对象 | 同一来源 ID 绑定，在原补录代码中被重复排序。 | 已同本次顺序修复处理；保留源块追溯，没有删除原始图文或重建图模型。 |

## 测试与真实结果

测试库 `pharmacy_review_supptable_test` 已通过现有 fail-closed bootstrap 新建并初始化。所有保留的 `*-isolation/database-connections.log` 只记录该库；bootstrap 的建库操作使用本机维护库 `postgres`。没有连接/写入 `pharmacy_review`。测试自动启动自己的临时 Redis，不启停本机主栈。环境通过 `env -i` 显式构造，`YXDP2_TEST_MODE=1` 绕过现有 `.env`，JWT 使用临时测试常量，不读取密钥文件。

| 执行项 | 实际结果 | 日志 |
|---|---|---|
| 修复前新续表回归 | 9 tests，14 个失败子项，成功复现三份续表/索引问题 | [red-tests.log](evidence/red-tests.log) |
| 图注修复前新增真实回归 | 1 test，6 个失败子项 | [figure-red-tests.log](evidence/figure-red-tests.log) |
| 全部 `test_text_supplement*.py`，含原始主文件及新回归 | **122 tests，0 failures，0 errors，0 skips** | [target-tests.log](evidence/target-tests.log) |
| 相关 IR、结构修复、序列化、标题、续表、阅读组、来源检索模块 | **163 tests，0 failures，0 errors，0 skips** | [shared-tests.log](evidence/shared-tests.log) |
| 已知 main 失败所在的 CatalogPg + PiAndSpecializedIngress 定向对照 | 26 tests，3 failures，0 errors；与用户给出的既有失败一致 | [baseline-known-tests.log](evidence/baseline-known-tests.log) |

已知 3 个失败子项是 `CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool` 的两个 product 子项（`label_unconfirmed` 对 `label_catalog_identity_incomplete`），以及 `TestPiAndSpecializedIngress.test_pi_turn_freezes_explicit_reference_scope`（实际多 `file_ids`）。对应代码和测试未修改，没有扩修这些既有问题。

生产修改仅补录 contract；共享的切片、续表、结构标注、IR 重建及 canonical ingest 文件与 `cd051ac30` 无差异，因此没有触发“修改共享模块时跑后端全量”的条件。本次没有执行全量 discover，也不把以上定向 26 条说成全量结果。全量中的 nanobot 配置测试会读取其生成的 `.env` 假夹具；未收到例外授权，按“任何 .env 不读”的约束未执行这些测试。前端未改，未跑前端测试。

新回归的测试名及证明点：

- `test_main_ordinary_rebuild_preserves_all_exported_table_windows`：同 IR 不补录，普通重建保留全部原表格 evidence/search。
- `test_repair_preserves_exported_continuation_evidence_and_search_bytes`：真实 3 份、28 窗口与历史 before 原始字节相同，当前 IR 可重放证据。
- `test_no_chunk_evidence_changes_outside_repair_and_neighbour_boundaries`：同路径 before/after 精确多重集差集；所有表格另行比较，不因紧邻补录而豁免。
- `test_every_confirmed_addition_or_correction_is_still_retrievable`：每项确认文字在该操作实际绑定块的切片中仍存在。
- `test_table_and_figure_ordinals_ids_and_source_assets_are_preserved`：视觉对象非页内位置字段、cells、原输入冻结快照不变。
- `test_fresh_annotation_binds_new_ir_and_retains_all_table_bindings`：新 parse/IR hash 绑定及 v16 表身份覆盖正确。
- `test_real_figure_captions_and_source_block_positions_survive_reordering`：六个真实图注及源块/一等对象同位置；枚举不重复暴露源图片块。
- `test_empty_operations_cannot_destroy_existing_continuation`：空操作也不能破坏原有跨页续表。
- `test_real_body_inserted_between_regions_still_blocks_continuation`：真的插入正文时阻断同页换栏继承。
- `test_nonadjacent_table_ordinals_are_not_made_adjacent`：原本不连续的表保持不连续。

重跑命令（仓库根目录，`.venv` 为本工作区内忽略的链接，复用现有依赖，不改依赖环境）：

```bash
env -i PATH="$PATH" PYTHONPATH="$PWD/backend" \
  PYTHONPYCACHEPREFIX=/tmp/pycache YXDP2_TEST_MODE=1 \
  JWT_SECRET=supp-table-isolated-test LLM_MOCK_MODE=true \
  TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_supptable_test \
  TEST_ISOLATION_REPORT_DIR="$PWD/tasks/supp-table-fix-2026-11-05/evidence/target-isolation" \
  backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_text_supplement*.py' -v

env -i PATH="$PATH" PYTHONPATH="$PWD/backend" \
  PYTHONPYCACHEPREFIX=/tmp/pycache YXDP2_TEST_MODE=1 \
  JWT_SECRET=supp-table-isolated-test LLM_MOCK_MODE=true \
  TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_supptable_test \
  backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_table_continuation_projection \
  backend.tests.unit.test_document_table_continuation_merge \
  backend.tests.unit.test_document_distillation_ir_service \
  backend.tests.unit.test_document_distillation_structure \
  backend.tests.unit.test_document_structure_repair_service \
  backend.tests.unit.test_document_structure_serialization_service \
  backend.tests.unit.test_document_label_heading_service \
  backend.tests.unit.test_document_reading_groups \
  backend.tests.unit.test_document_source_retrieval_service -v

env -i PATH="$PATH" PYTHONPATH="$PWD/backend:$PWD" \
  PYTHONPYCACHEPREFIX=/tmp/pycache YXDP2_TEST_MODE=1 \
  JWT_SECRET=supp-table-isolated-test LLM_MOCK_MODE=true \
  TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_supptable_test \
  backend/.venv/bin/python tasks/supp-table-fix-2026-11-05/verify_real_evidence.py
```

## 范围与交付状态

**Now**：修复补录引入的表序号污染和真实图注重复占位；真实回归、相关测试和报告完成。`git diff --check` 通过。

**Later**：部署后在目标环境重建并检查激活版本属于另一个授权阶段；本次没有部署、写应用资料、启停主栈、ssh/scp 或提交。测试是离线构建/回放，不冒充生产问答或向量验收。

**Not needed**：放宽续表条件、重做 OCR、换模型、修改检索/标注协议、复制旧切片到新版本、修复无关 main 失败、改前端。

READY
