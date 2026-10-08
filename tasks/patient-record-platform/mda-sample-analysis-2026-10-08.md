# 院内病案表样例分析（2026-10-08）

样例：医院提供的 `mda_medcase_info` 8 行 + `mda_medcase_data` 200 行（SQL INSERT）。原文件保存在 `~/.yxdp2/his-samples/mda-sample-20261008.sql`（仓库外，权限 600）；本机分析库 `mda_sample_20261008_test`。本文不含任何患者身份信息。

## 关键事实
1. **关联方式**：200 条明细全部以 `mcid = mda_medcase_info.id` 关联；样例中没有按病案号关联的情况。
2. **覆盖**：8 个病案中只有 3 个有明细（173 / 23 / 4 行），5 个没有任何明细。全部为住院（visit_type=2）。
3. **主表身份字段**：`mc_code` 8/8 有且互不相同；`patient_code` 0/8、`visit_number` 0/8 为空；`visit_date` 6/8 有；机构 1 个；`platform_user_id` 仅 1 行有值。→ 就诊身份只能靠 机构 + 病案号（+ 就诊日期），没有住院次数/就诊号。
4. **明细分布**：入院记录各段（主诉、现病史、既往史、个人史、婚育史、家族史、体格检查、辅助检查、初步诊断、基本信息）、病案首页、病程记录（按日期一天一条，7 条）、长期医嘱（MEDICATION 4、V_MEDICATION 37、TREATMENT 5、V_TREATMENT 44）、临时医嘱（MEDICATION 66、TREATMENT 25）。**样例中没有检验（LAB_ITEM）、检查报告、出院记录、诊断信息（仅入院初步诊断）。**
5. **医嘱是一行一条**（约 100 字）。`data_json` 是**再套一层引号的 JSON 字符串**（需 `data_json #>> '{}'` 解开）。用药字段：`drug_name / dose / frequency / route / order_start_date / order_end_date`（长期）、`execution_date`（临时）、`drug_type / insurance_code / day_number`。治疗字段：`treatment_name / treatment_type / frequency / 起止或执行日期`。
6. **正文 = 字段的 Markdown 排版**：`data_content` 形如 `# 药品信息 / - 药品名称: … / - 剂量: … / - 给药途径: … / - 给药频次: … / - 医嘱开始日期: …`，与 `data_json` 字段逐一一致 → 每个字段都能在正文中逐字找到，适合作引用依据。
7. **V_ 前缀 = 长期医嘱按天展开**：同一条长期医嘱（同药名/剂量/开始日期）在 `MEDICATION` 中 1 行，在 `V_MEDICATION` 中每个在用日期 1 行（例：4 条医嘱展开为 37 行，跨 11 个日期）。用药清单应以 `MEDICATION` 为医嘱对象，`V_` 行只用于"某天是否在用"，不能当作新医嘱计数。
8. **其他字段**：`header_content` 200/200 有（为"基础数据信息"模板头）；`reference_source`、`embedding` 均空；`data_content` 无空串；明细 `visit_date` 全有。病案首页正文为识别类文本，含较多噪声符号；叙述类（现病史、病程）为纯文本。

## 对接入设计的影响（对照 his-source-readiness-audit-2026-10-08.md）
- 转录层：每行明细一个阅读单元（编号 = 明细 id），文书按 data_source 分组；病程按日期多条，天然是多份记录。
- 整理层：**医嘱用药/治疗可完全按 data_json 字段确定性映射**，无需模型抽取；字段原文在正文中可逐字定位。叙述类仍走现有抽取。
- 用药清单：以 MEDICATION 为对象，V_MEDICATION 只作按天在用证据，避免 11 倍重复。
- 身份：没有就诊号/住院次数，同一病案号多次住院如何区分需医院确认。
- 待确认：接口形式与文档（参数、鉴权、分页、增量）；检验/检查/出院记录/诊断信息是否会有（本样例缺）；5 个空病案是数据未同步还是确实无明细；病案号是否每次住院不同。
