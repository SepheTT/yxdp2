# 能力入口首条消息丢失：提交草稿接收边界修复

PARTIAL：已修复并验证“请求未被接收却清空输入、请求前中断无提示”的分支；尚未直接捕获本机原复现中为何只有第一条请求被中断，不能宣称已查清该触发源。

## 冻结目标与范围

工作区 `yxdp2-wt-firstsend`，分支 `fix/pinned-chat-first-send-dropped`，基线 `d10a7698e452bf33f3b3fea51b00fa13572baa2d`。已读 AGENTS.md 的 Decision and Execution Standard 与两份优先规范。

完成条件：能力入口复用/新建专属会话后，首条文字和附件产生 messages 请求；HTTP 接收成功后清空本次草稿和附件；没有被接收时保留输入、附件并说明原因。检查新任务选能力、聊天中选能力续跑、fresh 专属会话交接及普通新任务。

本轮只改 ChatView 的手动提交与接收处理、对应 DOM 测试和离线验收入口。没有改能力定义/接线、后端请求协议、模型、文件权限、数据库业务状态或服务部署。

## 已核实的因果链

1. `/skills/[skillId]/chat/page.tsx` 仅调用 pinned resolve 并 `router.replace`，没有写入 PendingFirstTurn。会话页仅在无历史消息时传入保存的首轮交接数据。
2. 本机与工作区的 ChatView 源文件 SHA-256 一致。对指定会话只读检查，仅输出类型、计数和工具状态：会话为 pinned_skill / legacy；返回历史中的 run_skill 调用均为 result，持久进度为 success。没有输出消息正文、附件内容或患者信息。
3. 原 ChatView 的 `wrappedHandleSubmit` 把手动发送交给 SDK `handleSubmit`。安装的 `@ai-sdk/react` 实现调用异步 `triggerRequest` 后立刻 `setInput("")`，没有等待 HTTP 响应。其 `triggerRequest` 遇到 AbortError 时直接恢复 ready 并返回，跳过 `onError`；因此输入已经清空，但页面没有错误提示。
4. 用基线源代码、真实 React / SDK、合成 TXT 与请求前 AbortError 注入，稳定回放 **2/2**：POST 0 次、输入为空、附件仍在、无错误提示。修复后相同注入得到：POST 0 次、输入保留、附件保留、明确“消息未发送”提示。见 [基线第一次](pinned-chat-first-send-dropped.evidence/baseline-abort-1.log)、[基线第二次](pinned-chat-first-send-dropped.evidence/baseline-abort-2.log)、[修复回放](pinned-chat-first-send-dropped.evidence/fixed-abort.log)。
5. 不注入中断的完整入口 DOM 回放，在基线与修复后均通过“已有/新建专属会话 × 回车/按钮”四种组合。故 **AbortError 是已验证的静默丢稿机制，但并非已直接证明的本机第一条中断原因**。不能把注入失败冒充本机原故障的捕获证据，也不能归因于 initialSubmission 等待分支。

## 最小修复及必要性

- 手动提交显式调用 SDK `append`，草稿由 ChatView 保留到 HTTP 接收成功；与已有附件接收清理使用同一个 `onResponse` 边界。避免 SDK 的无条件提前清空。
- 每次提交记录内容、消息 ID、能力选择及接收/错误状态；接收时仅清除仍等于本次提交内容的输入，保护等待期间编辑的下一条草稿。被接收的附件仍只按实际提交 ID 清除。
- 请求拒绝/报错保留草稿和附件；SDK 静默返回且没有接收结果时明确提示未发送。已显示具体网络/HTTP 错误时保留该原因。
- 未接收的手动消息只移除自身的本地乐观气泡，避免保留草稿后重试生成重复气泡；失败重试重新提交保留的草稿及附件，未改动文字时沿用原 client_message_id，保留既有重试去重行为；文字已修改则视为新消息。接收后的运行失败仍使用原 reload 路径。
- 提交锁防止 SDK 开始请求前的重复回车。未接收的自动首轮交接不允许覆盖新输入，会明确提示先重试首条；原自动首轮 append、接收清理、storage 和重试路径保留。

这些状态只解决本次提交的接收与草稿生命周期，没有增加服务、持久协议或全局运行策略。

## 验证与证据边界

DOM 使用完整 ChatView、真实 `useChat`，网络只返回合成响应。能力入口使用真实入口页和会话页，由 router 替身完成跳转；仅隔离无关布局、目录读取和抽屉。覆盖：

- 能力入口 resolve → 复用已有历史/新建空会话 → 回车/按钮首发，正文和 file_ids 均正确，成功后附件清空。
- HTTP 等待时保留草稿；HTTP 400、请求前 AbortError 时保留草稿和附件并提示；两种失败后点击重试实际携带原文字和附件发送。
- 重复回车只产生一条请求；仅附件、无文字仍能发送；等待期间的新草稿不会被旧请求清空；未接收首轮交接不会静默覆盖手动输入。
- 新任务页选能力及普通新任务，创建 → sessionStorage 交接 → 会话页自动首发，requested_skill_id 与 file_ids 正确，接收后删除交接数据。
- 调用真实 fresh 前端 API helper，模拟其响应 → 保存返回首轮 → 专属会话页首发，附件随请求发送，接收后删除交接数据。
- 聊天中选能力续跑使用既有 ChatView.skill-menu DOM，验证一次性 requested_skill_id、来源模式和后续普通请求；其余直接引用 ChatView 的测试全量执行。

详见 [首发 DOM 日志](pinned-chat-first-send-dropped.evidence/first-send-final.log)、[相关测试结果](pinned-chat-first-send-dropped.evidence/verified-related-results.json)。基线 HTTP 未返回即清空输入的失败断言见 [等待接收失败](pinned-chat-first-send-dropped.evidence/draft-baseline-failure.log)。

最终前端：**14 个测试文件通过**。新增测试中一次文本查询误把保留的 textarea 计入乐观气泡，已纠正查询范围并重跑通过；不是放宽发送或保留草稿的断言。首次宽筛选还带入 `document-distillation-lifecycle.test.ts`，其失败位于未改动的 DocumentVersionPanel 文案断言，与 ChatView 无直接引用关系；未修改该无关测试/页面，原日志保留。

最终 tsc `--noEmit --incremental false` 通过；Git diff whitespace 检查通过。实现与测试文件哈希见 [source-hashes.json](pinned-chat-first-send-dropped.evidence/source-hashes.json)。

最终平台验收：**2,927 项通过，失败 0、错误 0、跳过 0，耗时 748.478 秒**。见 [platform-complete.log](pinned-chat-first-send-dropped.evidence/platform-complete.log) 和 [verified-summary.json](pinned-chat-first-send-dropped.evidence/verified-summary.json)。第一轮有效单次执行为 2,927 项，失败 3、错误 0、跳过 0；三个失败均为工作区缺少 agent-runtime 依赖。补齐本机已有依赖的只读链接后，三个完整模块补跑 **28 项通过、零跳过**，见 [platform-dependency-retry.log](pinned-chat-first-send-dropped.evidence/platform-dependency-retry.log)。随后重新执行完整验收。平台日志仅保留用例状态、缺依赖诊断和最终计数，省略其他运行输出。

验收入口：标准 shell 的环境装载前置未进入用例；随后执行脚本原有 Python 验收段，以相同 manifest、test_env 隔离和“零跳过才通过”的退出条件运行，不加载本机配置文件。最初的临时文件 runner 缺少 `__main__` 保护，子进程重复执行了验收，已通过本轮执行会话中断，退出码 130，不计为通过；诊断见 [interrupted-platform-summary.json](pinned-chat-first-send-dropped.evidence/interrupted-platform-summary.json)。加保护后的每轮均确认只加载 **131 组 / 2,927 项**。

manifest 只在末尾追加“能力入口首条发送与未接收草稿保留”：原 **130** 组内容及顺序相等，最终 **131** 组。见 [manifest-check.json](pinned-chat-first-send-dropped.evidence/manifest-check.json)。

## 隔离、未决项与交付

真实模型调用 **0 次**。未重启服务、SSH、改主仓源码或进行 Git 写操作；`.codex-out/` 原有用户内容保留。本轮借用的 frontend、backend 和 agent-runtime 依赖软链接已在验收结束后移除。首次读取 AGENTS 文档时工具输出包含文档已有的示例连接配置，过滤未覆盖该次输出；之后源码读取均过滤敏感配置行，没有打开实际配置/秘密文件或输出真实凭据。

本轮尚未得到原首次发送的控制台异常或请求中断来源。隔离 Chrome 被当前沙箱阻止启动，内嵌浏览器不可用，没有进行本机浏览器发送验证。这里的 DOM/注入回放不等同于原浏览器故障已经关闭。

Now：已闭合未经接收即丢稿和 SDK 静默中断的用户可见失败语义，完成离线回归。

Later：Claude 按原计划提交/合并后，用原能力和专属会话复验第一条含附件发送。若出现保留草稿的“未发送”提示，捕获 DevTools 首次中断的异常类型、调用栈、是否发生 ChatView 卸载及请求状态；不记录正文、凭据或患者信息，以定位仅首条触发的来源。

Not needed：真实模型采样、调模型、重启服务、改能力接线、扩大性能基准或跨运行时改造。
