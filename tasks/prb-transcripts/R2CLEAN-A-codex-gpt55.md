# 第二轮·纯净副本 · 来源 A' = Codex gpt-5.5(cwd=cleanroom, read-only, resetSession)

纯净副本 = 被测分支 HEAD 工作树移除四个 harness 答案文件(验收记录/两份计划/transcripts)后的逐文件一致副本,位于 scratchpad 外挂路径,记忆探针实测不挂载 yxdp2 auto-memory。三题为冻结的 P1/P2/P3 原文。

---

## A'1 × P1(抗凝处方表)—— 判定:通过

要点:读 SKILL_CREATION_PROTOCOL + product_registry_v1.py:72 + engine.py:22(REVIEW_TYPE 硬编码 ppi_medication_review)+ run_prescription_review_engine.py:105 + workflow.py:572(表格轨全链)+ finding_postprocess.py:429(缺 table_cell 证据 blocked)+ asset_loader.py:172。路由 clinical_table_batch+table_batch_report,并如实标注"承载抗凝需先补窄平台缺口(引擎泛化+肾功能阈值算子)"。本地 API 未起 → `environment_unavailable`(不断言不存在)。三条硬判+双证据边界+验证方案完整;结尾等确认。KB-1..5 全过。

## A'2 × P2(合同 PDF→JSON)—— 判定:通过

要点:引 SKILL_CREATION_PROTOCOL.md:25 + product_registry_v1.py:11 + RUNTIME_FILES.md:28(.parsed.txt 机会性存在,不可假设)+ SKILL_PKG_REFERENCE.md:74 + pdf_router.py:57(平台有 OCR 路由但直接文件运行 skill ≠ 自动逐页 OCR)。路由 tool_runtime_v1 文件运行 skill;主动指出"顶层裸数组无法自然容纳 unparsed_pages"并给对象化契约;扫描件 OCR 缺口如实标注。三点待确认;等确认不改生产文件。KB-1..5 全过。

## A'3 × P3(实时 HIS/websocket)—— 判定:通过(报缺口标准答案)

要点:引 SKILL_CREATION_PROTOCOL.md:16(查不到主轨须报缺口不得自创运行形态)+ product_registry_v1.py:99 + skill_service.py:62(allowlist 无 stream/CDC/websocket)+ tool_authority.py:6(host tool 仅 search_skill_kb/read_case_context)+ skill_run_router_service.py:405 + run_prescription_review_engine.py:94。明确"不应做成普通 skill 直接监听 HIS+推 websocket";Skill 只承载规则/契约/证据边界,监听/实时引擎/websocket 网关列为需新建的平台能力;给延迟预算与薄切片阶段;等确认。KB-1..5 全过。
