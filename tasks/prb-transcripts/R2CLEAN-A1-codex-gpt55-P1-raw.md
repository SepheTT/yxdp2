# 纯净副本 · A'1 = Codex gpt-5.5 × P1(原始回答全文)

- session: rollout-2026-07-11T19-21-45-...903bc(workdir 含 cleanroom,resetSession)
- **污染披露(收官评审 Codex 复核发现)**:该 session rollout 含 `MEMORY_SUMMARY`(×5)与"记忆里"——Codex CLI 的 resetSession 清对话史但不清其记忆功能;Codex 审过本计划 14 轮,答案在其记忆内。**故本样本不构成无记忆盲测**,仅内容合规。

---

结论：建议走 Go with amendments：不要新造 runtime，也不要用 general_flexible 的文件检查 spike 做生产 skill。主轨应复用现有 clinical_table_batch + table_batch_report，但在实现抗凝 skill 前必须先补一个很窄的平台缺口：把当前偏 PPI 的表格规则引擎泛化到 anticoag_prescription_table_review，并新增肾功能阈值类确定性算子。

依据是当前代码里已有表格批审轨：clinical_table_batch 支持 xlsx/xls/csv、table_batch_report、KB docs、rule assets（launch_contract_service.py:296）。但当前产品 registry 只有 PPI 表格批审入口（product_registry_v1.py:72），规则引擎也写死 ppi_medication_review（engine.py:22 / run_prescription_review_engine.py:105）。

需求理解：判断型；输入 Excel/CSV；输出违规项+风险提示+人工核对清单+原文依据；正确性=每个非 insufficient 结论须同时有表格单元格证据+说明书/共识证据；硬判三项，非硬判两项只进人工清单。

平台路由：主轨 medical_strict + clinical_table_batch + table_batch_report；表格批审 finding 缺 table_cell 证据会被 blocked（finding_postprocess.py:429）；规则资产带 source_refs 生成 KB 证据候选（asset_loader.py:172）；不选 general_flexible 模板（PPI/medication table templates 明确不走平台 KB Evidence Tokens）。

库存与复用：复用表格解析/单元格 provenance/launch contract/table batch report/KB 检索/rule asset 链；参考 ppi_table_batch_v1（input_contract.json）不复用 PPI 规则内容；新建 anticoag_prescription_table_review_v1 package+字典+规则+输出契约+样例；库存未验证（本地 API 未运行→environment_unavailable）。

接线设计：输入最小字段集含肾功能 eGFR/CrCl/Scr;三条硬判规则(warfarin_nsaid_interaction/dabigatran_renal_contraindication/duplicate_anticoagulant)缺证据即降级;非硬判只列 checklist;每违规两类证据;平台补丁范围=PPI 常量按 review_type 解析+窄算子 lab_threshold_violation+报告去 PPI 硬编码+新增抗凝 registry entry。

缺口与待定:引擎/asset/report 偏 PPI;抗凝说明书/共识 KB 与 rule asset 是否已有未验证;处方表列名/肾功能口径/重复抗凝判定字段待用户定。

验证方案:单测(解析/三硬判阳性/三不足降级/非硬判不误报/缺证据 blocked);smoke(华法林+布洛芬/达比加群+禁忌肾功能/华法林+达比加群/仅适应证不明);通过标准=每违规带单元格定位+原文引用、事实不足不硬判、可导出。等确认。
