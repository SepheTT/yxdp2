# 材料任务与资料问答核验冲突修复

目标：选择固定版本病历、未选技能并发送处理要求时，进入 prepare 推荐链，不因问答核验偏好被拒绝；保留任务确认和正式启动边界。

根因：控件的任务说明与请求模式判断分离，首轮和普通发送均漏掉 material_task；显式 source_qa 在接收阶段与 has_task 冲突，返回 422，SDK 将 JSON 响应正文作为 Error.message，ChatView 又直接渲染该文本。

## 行为和理由

- 遵循计划 §3.6/§3.7 和 A 的控件设计：病历、上传附件、技能准备等任务不发送 source_qa_mode；普通事实问答仍按标准/source_qa 或加强/enhanced 发送。prepare 标记本身不代表材料任务。资料库引用仍可用于事实问答。
- 病历或清单剩余材料存在时，控件显示“材料任务按技能要求处理，核验开关不适用”；选择技能时显示原有技能说明。
- 首轮构造器统一过滤任务的问答参数，包括旧的已冻结恢复草稿。已接受消息重试、选择确认也省略该参数。
- 接收调用方对 prepare 的实际任务忽略问答模式，包括后端继承附件而前端没有附件标签的追问。任务仍由原有 resolve_mode 选 enhanced，不修改合同，也不增加隐式执行权限。忽略的参数不写回会话问答偏好；用户随后问事实问题时保留原选择。
- ChatView 保留原始异常，使用现有错误映射与 RunFailureMessage 展示。四个模式/材料错误码提供中文操作提示；未知技术错误和 JSON（含中文 detail）显示通用中文提示，原文放在默认折叠的“查看错误原文”中。

## 改动文件

生产代码 8 个：backend/app/api/v1/chat.py；frontend/src/components/chat 下 ChatView.tsx、NewTaskComposer.tsx、ComposerVerificationControl.tsx、composer-state.ts、first-turn.ts；frontend/src/components/skill-run/RunFailureMessage.tsx；frontend/src/lib/api.ts。

回归测试 6 个：backend/tests/unit/test_chat_composer_verification.py；frontend/src/components/chat 下 ChatView.first-send.dom.test.tsx、ChatView.formal-skill-launch.dom.test.tsx、ChatView.recommendations.dom.test.tsx、ChatView.request-error.dom.test.tsx、source-qa-first-turn.test.ts。

## 验证

- 前端 12 个测试文件，Node runner **65/65**，0 失败/跳过。脚本内部断言不另外累加。覆盖原问题文字的新任务病历→本地交接→实际 ChatView 请求、两种核验偏好、普通病历推荐、旧草稿恢复、取消技能后的未分配病历、正式技能清单启动、上传附件、已接受消息重试、普通事实问答/资料引用，以及四个已知错误码与两种未知 JSON 错误的中文提示/折叠展开原文。
- 后端 6 个模块 **70/70**，0 失败/错误/跳过。新增 8 项调用方测试，覆盖材料请求的两种模式及省略参数、上传/继承附件、默认技能准备、重试、选择确认、纯文字两种模式、非 prepare 任务仍保留原 422 合同；确认任务不会改写问答偏好。
- tsc --noEmit --incremental false：退出码 0，0 诊断。git diff --check：通过。
- 日志：/tmp/composer-material-frontend-final.log、/tmp/composer-material-backend-final.log、/tmp/composer-material-tsc.log。
- 本次验证为 DOM/隔离后端测试，未在主仓 3000 重发真实模型任务，未重启现有服务。没有读取环境文件或密钥；七个禁改服务/工具文件均无 diff。

Now：本次根因、同链路组合和错误展示已修复并验证。Later：主仓实际加载本分支代码后重走原浏览器场景。Not needed：修改 Source QA 合同、检索/模型策略、技能资产或运行器。

READY。
