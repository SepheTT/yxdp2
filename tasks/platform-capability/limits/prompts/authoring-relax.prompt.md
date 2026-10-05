任务：去掉创建助手（skill/workflow 创建对话）里会静默丢失用户需求或校验信息的限额。分支 fix/limits-authoring（基于 origin/main），工作目录即本 worktree。背景审计：tasks/platform-capability/limits/limits-audit.md 的“创建助手 / 创建助手投影 / 创建助手schema”三节（只读参考）。

用户原则（必须遵守）：优先完成度和质量，适当快速。不设拍脑袋的字数/条数硬限制；静默丢弃一律不允许，展示层可以截断但必须有明确标记且完整内容可取回；成本/失控类上限（工具调用次数、单轮墙钟、bundle 尺寸、并发租约、Redis 超时）保留不动。

实测（qwen3.8-27b，2026-10-05）：单次输入 56643 实际 token 首/中/尾查找全部正确；113242 token 出错。可靠输入下界≈56k token。

改动（逐条核实代码后执行）：
1. general_authoring_session_service.py:2172 附近：保存会话内容时 user/assistant 消息被截到 2000 字且无标记 → 完整保存（受既有 8000 字单条输入上限约束；见第 4 条）。
2. general_authoring_session_service.py:1444 附近：模型上下文固定只取最近 16 条 → 改为按实际 token 预算保留：预算内保留全部对话；超出时保留最早的需求陈述与最近对话，中间部分用确定性的“已省略 N 条（第 a–b 条）”标记，不得静默丢弃。预算取 40000 token（估算口径 0.5×字符），低于实测可靠点并为系统提示与工具结果留余量；写明理由。
3. general_authoring_draft_store.py:15 缓存对话窗口 40 条静默截尾 → 与第 2 条一致：完整保存，或保留且显式标记省略并可从持久层恢复（核实持久层是否已有全量，再选最小改法）。
4. general_authoring_draft_store.py:17 单条消息 8000 字直接拒绝本轮 → 放宽到 32000 字（防失控），超出时返回清晰的中文提示让用户分段，不静默截断。同步 API schema/前端输入限制（frontend 中对应 maxLength/字数提示）。
5. general_authoring_session_service.py:514 校验阻断列表只返回 20 条 → 完整返回给模型纠错；展示层可分页但需标 total。
6. general_authoring_session_service.py:358 diff 200 条、:2173 trace 32 条 → 展示保留切片但附 total/truncated 标记，执行账本与可查看全量不截。
7. 审计“创建助手schema”一节中其余 d 类（纯格式字数）限额：逐条判断，会导致合法内容被拒或静默丢失的改为软限制（宽松上限+标记），纯展示的保留；在报告中列表说明每条的处理与理由。秘密值、标识符格式等 c 类规则不动。

验证：
- 定向测试：长需求完整保存与恢复、超预算时省略标记且最早需求保留、校验阻断全量、展示截断标记、32000 边界与提示。
- 从 worktree 的 backend/ 目录运行全量：cd backend && PYTHONPYCACHEPREFIX=/tmp/pycache-auth /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s tests -p 'test_*.py'（必须在 worktree 的 backend/ 下运行以免导入主仓库代码），并在 origin/main 干净导出上同样跑，逐 test id 对比，报告新增失败数（需为 0）。前端若有改动，cd frontend && npx tsc --noEmit 通过（node_modules 可从主仓库 frontend 软链，不要 npm install 下载）。
- 不调用真实模型。

交付：报告写 tasks/platform-capability/limits/prompts/authoring-relax.report.md，不提交。最后一行 READY 或 BLOCKED。
