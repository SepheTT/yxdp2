---
agent: Claude Code
timestamp: 2026-04-17T10:13:31Z
---

# Cowork Bridge

## Session Summary

本次会话围绕 **chat 里跑"病历质控 new" skill（skill_id=482b7035-5378-4600-af97-27fb12f5aba6）时的质控报告质量问题** 展开。起点是用户上传的山东儿童医院住院病历 PDF（95 页）跑出来的 report 含 92 份"section"、233 条缺陷里绝大多数是噪声，识别能力与下游报告都严重失准。

按根因分层定位并修复了一系列问题：
1. **httpx `RemoteProtocolError` 没有重试**（chocwell 代理中断 chunked 传输导致 `tool runtime failed: peer closed connection`）
2. **前一次 run 的 `report.md` 被 carry_over 污染进下一次 /input/**（LLM 读旧 report 复述旧结论）
3. **UI 主输出被折叠进"执行状态"**（用户看不到主答复）
4. **扫描版 PDF 无 VLM OCR**（VLM_OCR_ENABLED=false 默认），图像页无文本落库
5. **pymupdf 默认 `get_text()` 给"整页单行"** → 升级为 `get_text("blocks")`
6. **scan_all_section_titles 纯 regex 识别、对真实中文病历 OCR 文本两个极端**（过度匹配 or 漏识）→ 新增 **LLM 驱动的 section classifier**（opt-in 开关 + 加法不替换 + 失败自动降级到 regex）
7. **误以为这个 skill 能进工作台**：调研发现 `review_service._ensure_analysis_skills` 只接受 `medical_strict`，case+general_flexible skill 无法走 LangGraph 工作台；改 resolver 前进方案 A（回到 chat + LLM classifier），后续用 plan-B 做出路线
8. **检查检验报告过度拆分（45 条 ### 标题）**：根因是 LLM 主循环偷懒用 `execute_command` 批量生成占位 result_*.json + 跑 legacy assemble_report.py。通过 `max_sections_per_batch 3→8` 减少批次 + SKILL.md 加禁止条款治理

最后一轮 run `6c0f5da8`（10:05 UTC 完成）：总 ### 标题 58→43，检查检验报告 45→16（符合预期），但 LLM 依然偷懒跳过了知情同意书/检查检验报告 batch 并跑了 legacy assemble——**因为 SKILL.md 在 DB `skill_versions.logic_notes` 字段里**，文件系统的 SKILL.md 改动没被读。已手动 UPDATE DB 同步新 SKILL.md，**下次 run 才会生效**。

## Key Changes

### Backend（已生效）
- `backend/app/llm/client.py` — httpx retry 加 `RemoteProtocolError` + `ReadError`
- `backend/app/services/general_task_service.py` — 3 处 httpx retry 同步加 `RemoteProtocolError` + `ReadError`；deep_agent carry-over 通过 env flag `DEEP_AGENT_CARRY_OVER_PREV_ARTIFACTS`（默认 false）gate，避免 /input/ 污染
- `backend/app/parsing/adaptive_parser.py` — pymupdf 改用 `get_text("blocks")` 并 join 块间 `\n`，保留行结构；异常 fallback 到原 `get_text()`
- `backend/app/services/document_section_service.py` — `scan_document_sections` 新增 `classifier` 参数（"regex"/"llm"），新增 `_scan_titles_with_classifier` helper，LLM 失败/空结果自动降级到 regex
- `backend/app/services/document_runtime_service.py` — `build_document_scan_bundle` 新增 `classifier` 参数转发
- `backend/app/services/deep_agent_tool_runtime_service.py` — `_build_document_runtime_prewarm` 根据 settings flag 传 `classifier="llm"`；用 `getattr(..., False)` 防测试 mock 缺字段
- `backend/app/core/config.py` — 新增 `document_section_llm_classifier_enabled` 配置字段（env `DOCUMENT_SECTION_LLM_CLASSIFIER_ENABLED`，默认 False）
- `backend/app/chart_platform/presets/sections/inpatient_cn_base_v1.json` — `max_sections_per_batch` 3→8
- `backend/tests/unit/test_document_section_service.py` — 3 处 hardcode 的 max=3 改为 8；`test_batch_split_matches_legacy_behavior_for_multi_report_sample` 用 10 份报告触发多批

### Backend（新增）
- `backend/app/services/document_section_llm_classifier.py` — [NEW] `classify_sections_with_llm()`：单次 LLM 调用、prompt 含知情同意书/授权委托书识别示例、JSON 解析 + anchor 定位（唯一子串搜索）回 char_pos；`LLMSectionClassifierError` 异常
- `backend/tests/unit/test_document_section_llm_classifier.py` — [NEW] 10 个单元测试（mock LLM），覆盖 happy path、Markdown fence、空数组、未知 section_type、anchor 未找到、anchor 不唯一、matched_keyword 不在 anchor、非 JSON 错误、LLM 异常、空 schema

### Frontend
- `frontend/src/components/chat/ChatView.tsx` — `ToolInvocationCard` 重构：把主输出（MarkdownRenderer/HTML summary）+ warnings 从折叠区抽出，卡片底部常显；折叠区只保留执行 trace

### Skill bundle
- `storage/skill-templates/bingli-zhikong-new/SKILL.md` — 新增禁止事项 #6（禁止用脚本批量伪造 result_*.json 占位）+ #7（预热存在时禁止跑 legacy `assemble_report.py` / `scan_structure.py`）；文件已同步到 DB `skill_versions.logic_notes`（skill_version_id=c8a4200f-4f05-4d98-a540-0c6eb51f5a63）

### 配置
- `.env`（root，未纳入 git）— 新增：
  - `VLM_OCR_ENABLED=true`
  - `VLM_OCR_API_BASE=https://aiapi.chocwell.com/v1`（继承 LLM_API_KEY）
  - `VLM_OCR_MODEL=glm-ocr`
  - `VLM_OCR_MAX_PAGES=100`
  - `VLM_OCR_TIMEOUT_SECONDS=180`
  - `DOCUMENT_SECTION_LLM_CLASSIFIER_ENABLED=true`

### 文档
- `tasks/llm-section-classifier.md` — [NEW] plan 文件，含背景调整、爆炸半径分析、实施步骤、验收标准、rollback、lessons

### 数据
- `data-export/2026-04-17_160120/` — [NEW] 用户 17:01 手工生成的本地开发数据导出（postgres.sql.gz 14M + qdrant-snapshots + redis.rdb + storage.tar.gz 240M），用于生产部署 restore

## Decisions Made

1. **Section 识别用 LLM 不是堆 heuristic**：跨医院病历排版差异巨大，regex+heuristic 永远追着 bug 跑；LLM 驱动一次性覆盖多种形态
2. **加法不替换 + opt-in 环境开关**：`classifier="regex"` 是默认，`"llm"` 是选项。LangGraph 药学点评工作流永远 regex，零爆炸半径
3. **不修 workbench 让 deep_agent case skill 能跑**：调研发现工作台深度绑定 medical_strict + reasoning_units；让病历质控 skill 走工作台是 2-3 天的架构工作，不在本次范围，留作独立后续 task
4. **回退 "skill_scope=case 优先级覆盖 execution_profile" 的 resolver 修复**：因为下游 `_ensure_analysis_skills` 也卡 medical_strict，route 修了也跑不通；用户确认回退方案 A（回到 chat + classifier）
5. **scan_structure.py 的本地 heuristic 回滚到 HEAD**："独占行 ≤30 字" 过滤对"整页长行"病历 0 命中，比无过滤还糟
6. **碰到漏识宁可小范围误识**：用户明确表态"医疗合规下漏识不可接受"；prompt 加"漏识比误识严重"约束 + 知情同意书/授权委托书识别示例
7. **禁止 LLM 用脚本批量伪造 result 文件**：SKILL.md 加硬约束而不是靠"优化"prompt

## Pending Tasks

按优先级：

- [ ] **(最高) 再跑一次验证 SKILL.md DB 同步是否生效**：用户在 chat `http://127.0.0.1:3000/chat/4705f5ec-b86d-47fb-ae63-14e3a5d49039` 再发一条"对病历进行质控分析"，预期 LLM 会：① 不跑 legacy `assemble_report.py`；② 逐批读 batch_*.json + 写真实 result_*.json；③ 不用 `execute_command` 跑 Python 批量造占位
- [ ] **检查检验报告 instance_name 质量提升**：当前 run 的 16 个 ### 标题都是 OCR 碎片（"后形成的斑点细胞数..."、"6012281855检 验 报 告 单..." 等）。上次 run 能给出"EB-PCREB-DNA检测报告" / "尿常规检查报告" 这种语义化名字，这次退化。classifier prompt 需要加"instance_name 要提炼为"检查类型+报告"这种短语，不要 copy 长段 OCR 原文"
- [ ] **出院记录误识 1 条**：原文只有"详见出院记录"引用，LLM 仍当成标题。classifier prompt 再强化 rule 2（引用不算标题）
- [ ] **Header 显示"识别到 92 份文书"但实际 ~43 份**：`document_report_service.py` 报告模板里的数字来源不对，需要定位
- [ ] **IC-22 字段名/detail 错配**：例如"经治医师签名（手术同意书）"字段下 detail 是"缺少签名日期"——skill 的主 LLM 写 result_*.json 时描述错位，独立小问题
- [ ] **commit 改动**：目前 11 个 M + 4 个 ?? 全部未提交；plan 文件、classifier 模块、单元测试、各种修复都在 working tree 里
- [ ] **回填 `tasks/llm-section-classifier.md` 的 Review 段 + Lessons**（CLAUDE.md 要求）
- [ ] **（独立、大）病历质控 skill 进工作台**：需要 LangGraph workflow 里给 deep_agent case skill 加分支，跳过 reasoning_units/facts_contract 节点，放宽 `review_service._ensure_analysis_skills` 校验。2-3 天工作量
- [ ] **生产环境部署**：用户已 `./scripts/export-dev-data.sh` 导出到 `data-export/2026-04-17_160120/`（338MB）。用户环境是 macOS，需要 Linux build 机或在生产机（cdai223）上 build。卡在 backend 容器反复 restart，未看到具体原因的日志

## Blockers & Notes

### 阻塞项
- **生产部署未完成**：用户在 `cdai223` Linux 机上 compose up 后 backend 容器 restarting，`exec` 不进去。生产机那次会话被中断了，没拿到 `docker compose logs --tail=200 backend` 的输出
- **SKILL.md 同步踩坑**：skill_md 的 priority 是 `logic_notes` → `skill_md_file_id` → `skill_md_path` → `clinical_intent`。改 bundle 里的 SKILL.md **不会**生效，必须 UPDATE DB 的 logic_notes 字段（或通过 Skill Studio 重新 publish）。文件在 disk 是 fallback。本次已手动 UPDATE 同步，但这是隐含约定——下次再改 SKILL.md 要记得

### 风险点
- **LLM classifier 非确定性**：同份文本两次跑出来 section 数量/instance_name 质量会波动。目前没做"多次跑 + 选 best"或"结果持久化 cache"
- **max=8 对 regex 路径也影响**：虽然 LangGraph review workflow 用 regex，但同样读 inpatient_cn_base_v1 preset。max=8 会减少 review workflow 的 batch 数。理论应该无害（batch 是 LLM 消费侧分批），但没单独验证 review workflow 跑一轮
- **workbench gating bug 已回滚但未消除**：原问题"case + general_flexible skill route 到 chat"本次未修。未来如果更多 skill 用 `skill_scope=case + execution_profile=general_flexible` 组合，路由会错

### 注意事项
- `.env` 里 `VLM_OCR_ENABLED=true` 后第一次上传扫描 PDF 会 +60s 延迟（7 页 VLM OCR）
- `DOCUMENT_SECTION_LLM_CLASSIFIER_ENABLED=true` 每次 skill run 会 +60-80s（单次 LLM 调用分 section）
- `DEEP_AGENT_CARRY_OVER_PREV_ARTIFACTS` 默认 false（保护性关闭），如果确实需要 chat 中"基于上次 artifact 改写"的能力，再开启
- `inpatient_cn_base_v1.json` preset 的 `max_sections_per_batch` 只在**新跑**的 run 上生效；已有 `case_document_sections` DB 缓存按 schema_hash 键，schema 变了 hash 变了 → 缓存自动失效

## Context

### 分支与 HEAD
- 分支：`main`
- HEAD：`c9e88d9` (Merge pull request #139 from SepheTT/feat/deployment)
- 11 个文件 M + 4 个 untracked（见 Key Changes）全部未 commit

### 运行态
- uvicorn PID 见 `pgrep -f uvicorn` — 最近一次重启于 SKILL.md DB 同步后无需重启
- arq worker 活着跑 `run_review_workflow` + `index_kb_document`
- 前端 Next.js dev server 活着（有 HMR）
- 日志：`/tmp/uvicorn.log` + `/tmp/arq-worker.log`

### 关键 run/artifact 引用
- 当前测试 chat session：`4705f5ec-b86d-47fb-ae63-14e3a5d49039`
- 病历 kb_doc：`22ee3672-5f7d-4ab8-b101-414ebd2d7c3a`（文件 `47e4f527-c603-4544-a5f9-c334ca6da3d7`，山东儿童医院 1223249，95 页）
- 最近 run：`6c0f5da8-6a50-4d27-bb66-97a052779d8b`（10:05 UTC 完成，519s，43 个 ### 标题）
- 前一次 run 对比基线：`6ecd2564-67cc-4f8a-ab67-82b67cb0c150`（615s，58 个标题，有 42 个"检查检验报告N_M"占位）
- Artifact 路径：`storage/artifacts/<run_id>/report.md`

### 环境约束
- 用户机器是 macOS (Darwin 25.4.0)，无法本地 `./scripts/build.sh`（BuildKit + Linux only）
- LLM 走 `https://aiapi.chocwell.com/v1`（chocwell 代理，MiniMax-M2.5 + glm-ocr + bge-m3）
- skill-runtime 镜像：`skill-runtime:latest`（Docker）
- 沙箱 `SANDBOX_BACKEND=docker`

### 下一个助手接手建议
1. 读 `tasks/llm-section-classifier.md` 了解 plan 全貌
2. 让用户在 chat 再发一条消息触发 run，重点关注：不跑 assemble_report.py、不用 execute_command 批量伪造 result
3. 如果跑下来结果干净，考虑 commit 全部改动 + 回填 plan 的 Review 段
4. 如果还有偷懒迹象，说明 SKILL.md 改动不够强——可以在 `_build_document_runtime_prewarm` 的 prewarm emit 里加运行时警告，或给 `execute_command` 加黑名单禁止 Python 操作 result_*.json
