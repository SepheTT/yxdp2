任务：按实测放宽 L7 病历检查（material blocks 运行时）与共享知识库检索交付的限额。分支 fix/limits-l7-kb（基于 origin/main），工作目录即本 worktree。背景审计：tasks/platform-capability/limits/limits-audit.md（只读参考，其中“本轮没有数据支持 raise to X”的结论已被下面的实测更新）。

用户原则（必须遵守）：优先完成度和质量，适当快速。不设拍脑袋的字数/秒数硬限制；token、调用次数、时长只作防失控兜底，数字来自实测并留余量。证据规则、身份/完整性校验、引用必须来自已交付原文——这些属于正确性，一律不放宽。

实测（qwen3.8-27b，2026-10-05 合成探针，单次调用）：
- 输入：在首/中/尾埋数字查找，7119/14193/28344/56643 实际 prompt token 全部正确（56643 用时 8 秒）；113242 token 返回错误答案。可靠输入下界≈56k token。L7 估算器 0.5×字符+512 对真实 0.41–0.44 token/字符高估约 15%。
- 输出：9133 completion token 完整正确，111 秒；约 80 token/秒。
- 现有触发：first_input_budget 51/113 运行（体重等基础标签曾被挤掉，62 个保存基础标签的运行仅 38 个交付了体重）；cumulative_input_cap 24/113；报告调用 3/351 length 截断于 8192；KB 命中每条 [:500] 静默截断（search_skill_kb_tool.py:613 附近，PPI 下游实际只拿到 500）。

改动（核实代码后执行；若发现更好依据可调整并说明理由）：
1. backend/app/services/material_blocks/run_budget.py LIMITS：max_prompt_tokens 30000→48000（估算口径，约 41k 实际，低于实测 56k 正确点）；max_total_prompt_tokens 120000→360000；max_run_seconds 300→900，stop_supplement_seconds 240→720；其余次数类上限维持（它们未见触发，不为放宽而放宽）。同步检查 HTTP 单次超时、外层任务/worker/SSE/前端轮询超时，确保不会先于 900 秒掐断；如有更短的外层截止，一并按 900 秒对齐并列出。
2. 报告生成输出：deep_agent_tool_runtime_service.py:194 _PATIENT_RECORD_REPORT_MAX_TOKENS 8192→16384，及对应单次请求超时（16384 token≈205 秒 + prefill，至少 360 秒）。查清是否还有 registry/版本预算/格式修复路径把它压回 8192。
3. 必需事实优先：首轮材料选择删减时，基础信息（年龄、性别、体重、身高、过敏、肝肾功能等该 skill 定义的必需事实）与相关药品原文不得早于可选扩展被删；写一个确定性测试复现“体重被挤掉”的场景（用合成材料），修复后体重必定交付或明确列为未交付缺口。不要把“保留导航 ID”当成交付事实。
4. KB 检索交付（search_skill_kb_tool.py 及 PPI/L7 下游）：不再静默截 500/800/600 字；交付完整命中段落（chunk 原文），仅保留一个宽松防失控上限（如 4000 字/条，超出带“（已截断）”标记且交付范围与可引用范围严格对应——未交付部分不可被引用通过）。核实引用/quote 匹配、receipt、PPI basis 绑定、L7 引用审计都以“实际交付的文本”为准，并补测试。visible 条数/top_k 维持。
5. 不改 .env、模型路由、重试次数、证据门。

验证：
- 定向测试新增/更新（上限值、超时链、必需事实不被删、KB 完整交付+截断标记+未交付不可引用）。
- 从 worktree 的 backend/ 目录运行全量：cd backend && PYTHONPYCACHEPREFIX=/tmp/pycache-l7kb <主仓库>/backend/.venv/bin/python -m unittest discover -s tests -p 'test_*.py'（venv 在 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv；必须在 worktree 的 backend/ 下运行以免导入主仓库代码），并在 origin/main 干净导出上同样跑，逐 test id 对比，报告新增失败数（需为 0）。
- 若有 L7 录制回放（tasks/patient-record-platform/evaluation 下的离线回放工具），回放确认首轮材料删减减少、体重交付。不调用真实模型（真实运行由 Claude 做）。

交付：报告写 tasks/platform-capability/limits/prompts/l7-kb-relax.report.md（每项改了什么、为什么、核实到的所有相关超时/上限、风险），不提交。最后一行 READY 或 BLOCKED。
