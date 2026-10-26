# 规格：普通对话对上传文件做代码分析（R2-26 演示暴露的三个缺口，2026-10-22）

用户已批准修。基线 origin/main（含 #1100 "都不用，直接处理"、#1103、#1105）。

## 实测现象（会话 6d1b93a1-3ebd-4412-9cb4-259ca1b1cb0e）
用户上传 60 张处方点评导出 xlsx，请求统计分析 → 弹能力选择 → 点"都不用，直接处理"。
- run agent_run_b2e65b25…：native_path_user_selected=true，模型 execute_command `ls /input /work /output` 三个目录都为空；宿主 storage/agent-runtime-workspaces/<id>/input 也为空。模型拿不到文件，转去 document_source_quote 搜知识库，最终交付"资料结果：本轮未取得合格原文片段"。
- 点失败卡片的"重试"后（run agent_run_4ae0605e…）native_path_user_selected=false，平台又拦"需先确定使用哪个能力"并重新弹选择。
- "查看模型参考回答"回答的是"都不用，直接处理"这句话本身（"缺少具体任务"），原请求丢失。

## 缺口 A：普通对话的上传文件不进沙箱（R2-26 的前提，必须修）
锚点：agent_default_tool_executor_service._workspace（约 :340）只建空的 input/work/output；runtime_file_ids 已透传到工具上下文（约 :459），但没有放进 input_dir。技能路径有现成的 general_agent_runtime_service.stage_input_files / _stage_file_list（约 :526-:606）。
要求：
- 普通对话中，本轮可用的 runtime_file_ids（当前轮附件，以及"都不用"续接时从源轮恢复的文件）放进该 run 的沙箱 /input，用原文件名，只读；复用技能路径已有的文件解析、权限与大小限制逻辑，不新写第二套。
- 告诉模型文件在 /input 的位置（沿用现有工具说明/上下文注入的方式，找不到现成位置就在工具上下文里给出文件清单）。
- 幂等：同一 run 重复调用不重复拷贝；文件不可读时给出明确警告而不是静默空目录。

## 缺口 B：重试丢失"都不用"选择
锚点：前端 ChatView.tsx 失败卡片"重试"（"生成回复时出错，请重试"处），及 capabilitySelection.ts / chat.py 的 capability_selection_decision + selection_source_turn_id。
要求：重试一个"都不用"续接轮时，必须带上同样的决定（selection_source_turn_id + capability_selection_decision:"native"），得到与首次相同的执行上下文（原请求、恢复的文件、kb_scope）。优先由服务端依据被重试轮已持久化的信息还原，避免前端遗漏；选哪侧实现请说明理由。

## 缺口 C：资料问答/增强核验收尾吞掉文件分析
锚点：增强核验/资料问答的收尾（document_source_quote completion_review / parent_deliver 路径）与"模型参考回答"生成处。
要求：
1. "模型参考回答"在续接轮必须使用 execution_request（原请求），不能用"都不用，直接处理"这类续接文本。
2. 修完 A 后先实测：用户请求是对其上传文件做计算/统计，模型在沙箱里算出了结果时，回答模式为"资料问答/增强核验"是否仍会用知识库检索结果覆盖模型答案。若会，修为：答案依据来自用户文件与沙箱执行结果时，正常交付模型答案并保留执行记录作为可追溯依据，知识库未命中不得替换它。这是通用规则，不得写 PPI/表格专用分支。若不会，说明证据并不改。

## 测试
- A：单元/集成测试覆盖 普通对话附件进入 /input；"都不用"续接轮恢复的文件进入 /input；不可读文件给警告。
- B：重试"都不用"轮仍是 native 路径、原请求不变、不重新弹选择。
- C：模型参考回答使用原请求；（若改）文件计算型答案在资料问答模式下不被覆盖。
- 跑相关后端模块（agent_runtime_chat_adapter / agent_default_tool_executor / capability_decision / phase6 host / finalizer 相关）与前端 tsc、chat 相关测试。

## 交付
在给定 worktree 分支提交，不推送、不合并、不部署。禁止读取或打印 .env/密钥；禁止选择或调用 MiniMax-M2.7。汇报改动、测试命令与结果、偏离及原因。
