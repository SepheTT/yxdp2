# 病历“先找文书、再在文书里找”实现方案（2026-11-02，用户已同意方向）

## 背景（11-01 本机 100 份院内病案 PPI 批量实测）
- 正常读完 53/100；读不完：单份累计上限 19、模型调用次数上限 17、其他 11。
- 根因（Claude 实测 + Codex 只读核查，main 7556a2d7b）：
  1. 目录：院内快照每条检验明细单独成项（patient_record_snapshots.py:277 CATEGORY_SOURCES 仅入院记录/长期医嘱/临时医嘱）；100 份目录项中位 171，其中检验 159.5，文书类 11。
  2. 检索：快照检索不合并重叠关键词（patient_record_access.py:241，scan_snapshot 未用 PDF 的窗口合并）；每条结果带 locator+locators 两套完整定位约 1600 字符，病历检索预算 4000 字符（patient_record_output_budget.py:39）扣 700 后一页只装 1–2 条；111 次运行检索 2123 次，其中翻页 1905 次。
  3. 工具：用药清单、病历分类只在技能取材方案“需要事实”时开放（material_blocks/skill_input.py:116–125），PPI 技能 ae9587b5 方案只有 record.original_pages → 111 次运行这两个工具 0 次调用。
- 数据依据（200 份病案计数）：每份检验明细约 199 条，但只分布在 4.3 个日期，header_content 与日期一一对应；病程记录约 7 条/份（本就一条一份）。

## 目标
新导入的院内病案以“文书”为单位存目录；模型先看文书清单（一页列全），再限定文书检索或读原文；只读工具对所有技能默认开放。旧版本病历与已发布技能不改写。

## 改动
1. **入库归并文书（新目录规则 mda-source-types/v3，只对新导入生效）**
   - patient_record_snapshots.import_snapshot 写 directory_types_version='mda-source-types/v3'；build_units / build_directory 按版本分派，v2/旧版本原样（读取时重建比对不变）。
   - v3 单元排序：按 data_source 首次出现顺序 → 文书分组键 → source_order，保证同一文书的单元连续（validate_coverage 要求展平顺序完全等于单元顺序）。
   - v3 分组键：LABORATORY_REPORT 按 (visit_date, header_content)；ULTRASOUND_REPORT 同；LONGTERM_ORDER / TEMPORARY_ORDER / ADMISSION_RECORD 整类一组（同现状，但不再要求相邻）；其余（病程、出院、首页、摘要）每条明细一份。空明细必须仍被覆盖（SNAPSHOT_DIRECTORY_COVERAGE_INVALID）。
   - 目录节点补 title（文书类型 + 日期，如“检验报告 2026-07-08”）与 detail_count。
2. **目录工具**：patient_record_overview 对快照首页给“按文书类型的计数汇总”，并支持 document_type 筛选（通用参数，PDF 同样可用）。
3. **检索工具**
   - 快照检索：重叠/嵌套关键词同一位置只算一处；同一单元多处命中合成一条（出现次数 + 首处预览 + 全部区间供定位）；共用定位字段（版本、解析运行、哈希）提到响应级只给一次。
   - 新参数 document_types / record_document_ids：只在指定文书内检索（PDF/快照通用）。
   - 检索结果仍不可引用；不新增、不扩大原文收据；跨分段命中的单元交集不丢。
   - 运行记录里病历检索预算与资料检索预算分开命名（现 record_loop_budget 的 search_output_chars=40000 实为 KB 预算），并记录病历检索每页返回条数与序列化长度。
4. **只读工具默认开放**：read_tools 不再按 plan_needs_facts 去掉 patient_record_list_records / patient_record_medication_list；事实未就绪不再挡运行（仅对未声明需要事实的方案），工具返回如实说明“未就绪/不完整，请读原文”。声明需要事实的方案保持原门禁。会把数据送出平台的工具（网页检索、外部取数）不在此列。

## 不做
- 不改写已入库版本的目录、document_id、收据；不改 PDF 入库；不提高 60 次 / 单份累计上限；不改引用核对规则；不改 PPI 技能内容。

## 验证
- 单测：v3 覆盖与顺序（含空明细、跨日期检验、非相邻同类）、v2 旧版本重建比对不变、检索合并与限定文书、工具开放与未就绪说明、收据区间不扩大。
- 后端全量（共用代码）。
- 本机：同一 sample.txt 100 份按 v3 重新导入（新版本，旧版本保留），重跑 PPI 病历批量；对比 11-01 基线：读完率 53/100、检索次数、模型调用次数、单份用时；Excel 明细 100 行。

## 退场
- 展示层投影方案不做；v2 规则保留给旧版本读取，等两机与本机旧快照全部有 v3 新版本后另议删除。

## 核实修订（11-02 Codex 只读核查 CHANGES REQUIRED → Claude 定稿，用户已授权直接实现）
1. 导入复用：同原文且最新版本已是目标目录版本才复用；v2→v3 新建版本；同幂等键仍返回原操作版本。
2. v3 分组字段：日期 detail['visit_date']；报告头 payload.raw['data'][detail['source_order']].get('header_content')；不改 normalized_rows。空日期/空报告头各自成组（键为 None），排序 None 最后、组内保持 source_order。
3. 旧版本分支完整冻结：无标记旧类型、无标记早期 v2、v2 各自原重建结果；title/detail_count 只进 v3 节点；不改 DIRECTORY_RULESET 全局常量（v3 用自己的 ruleset 标识）；不放宽严格比较。
4. ID 稳定范围：unit_id 不因重排改变；record_document_id 仅在同一已发布目录内稳定。
5. “一页列全”改为样本验收目标（100 份中位目录项数 ≤ 30），overview 保留分页；初始输入不另交目录（现有运行都会先调 overview），Later 再议。
6. 检索压缩只在模型精简层（patient_record_slim_tools.search_records 及其投影）：位置去重（同 detail 绝对坐标，重叠/嵌套只算一处）、按 unit 聚合（hit_count=去重位置数、首处预览、全部区间无损、跨段交集保留）、共用身份字段上提一次；HTTP 搜索、聊天/旧 QA 适配、SourceLocator、收据格式不变。检索仍不签发收据。
7. 筛选契约：overview document_type；search document_types / record_document_ids，二者取交集；未知 ID 报错不退化为全病历；先定合法 unit 集再扫描（PDF 按 unit 过滤）；响应注明“限定范围内完成”；翻页必须保持同一筛选与 page_size，汇总在每页计算口径一致。record_finding 的 not_found 前置核对记录搜索范围，限定范围搜索不能满足整份病历的“未发现”。
8. 工具未就绪：catalog 边界对“冻结 generation 不存在”返回非致命、不可引用的未就绪说明（list_records 与 medication_list 一致，人话提示“分类/用药清单未就绪，请读原文”）；底层服务对 scope/hash/损坏仍严格拒绝；skill_input 枚举完成判定不得把 unavailable/空返回算成完整。
9. 原文方案允许冻结已有合法 generation（有则用、无则 None），运行内不追随新 generation；facts_required 方案门禁、缺失/非法方案保守处理、原文不可读/目录未完成的 FACTS_NOT_READY 检查全部保留。
10. 只改执行端；病历选择器 run_ready 按技能需求判定 → Later（院内快照事实已发布，不挡本次验收）。
11. 观测：record_loop_budget 改名区分 KB 内容预算与病历检索响应预算（4000 为 RecordSkillInput 覆盖值）；material_tool_return 补每页逻辑结果数与序列化字符数（仅 RecordSkillInput 链路）。

实现顺序（同一分支 3 个提交，可分 PR 合并）：
- 提交 1：检索精简层 + overview 汇总/筛选 + 检索限定文书 + 观测（对 v2 病历也生效）。
- 提交 2：v3 目录（分组/排序/title/detail_count/导入复用条件），旧版本夹具回归。
- 提交 3：只读工具默认开放 + 冻结已有 generation + 未就绪非致命返回 + 防假枚举完成。
