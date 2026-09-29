**NOT READY：answerability 的实际处理还取决于两个未提供的运行配置，已暂停生产接线。**

1. 已核实主 checkout 源码：
   - `enforce`：资格异常直接返回 `generation_error / model_error`，不继续检索、生成。[document_dual_layer_rag_service.py:1896](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/document_dual_layer_rag_service.py:1896)
   - `qualified_fallback`：继续调用 legacy answerability，资格仍记录为 unavailable；不是跳过判断。[同文件:2074](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/document_dual_layer_rag_service.py:2074)
   - `legacy` 不查资格；`evidence_only` 不查资格也不调用 answerability。[同文件:1880](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/document_dual_layer_rag_service.py:1880)

   因此，**仅凭 `passed=false` 无法确定主系统实际行为**，病历链路尚未擅自选择其中一条。

2. 增强接线、落库和前端展示尚未实施。已记录决定：所有角色精确固定 `qwen3.8-27b`、thinking=`disabled`，来源为“沿用主系统配置（2026-09-28 核实）”。

3. 本次离线测试 **10/10 通过**：新增上游模式分支测试 4 项，隔离测试 6 项。不包含增强四路径；未重跑前端和 typecheck。

4. 已更新 [RUN.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-sourceqa-enhanced/RUN.md)。Claude 需先提供主系统实际的：
   - `DOCUMENT_RAG_PROSE_RESPONSE_MODE`
   - `DOCUMENT_RAG_ANSWERABILITY_RUNTIME_MODE`

若为 `legacy + enforce`，按你的要求由 Claude 决定后续语义。接线完成前不要重启验收或运行 24×2。

本次未修改生产代码，未连接数据库、读取 `.env`、调用模型、启停服务或提交；既有改动保留。