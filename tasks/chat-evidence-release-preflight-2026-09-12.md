# Chat 资料问答修复：提交前核对

基线：`46d4439c91cb65b1c868e78451258336fd045815`，核对时本地 main 与 origin/main 一致，原暂存区为空。

结论：**READY（本次已验证修复的提交前核对）**。这是当前助手对实际差异的定向自审，不是新的独立第三方审核。GitHub CI 结果以 PR 为准，本文不预先宣称通过。

## 本次提交范围

- 资料不足时，提供用户显式触发的模型参考入口；维持所有权、终态、成功检索、固定来源权限和幂等约束。模型参考单独标记、持久化，不进入后续知识库依据。
- 同文档版本、同表身份的引用展示分组，保留全部来源标识、原文、表注与结构限制；只精确去重，不补齐空单元格。
- 程序识别/人工状态未确认的信息进入检索、完整读取、审核、发布与回放；版本身份缺失或冲突仍失败关闭。继承单元格范围与已验证结构一致。
- 已验收的答案排版、表格回答和必要限定策略；不在审核后重新写作或裁剪。
- 审核支持引用按候选次序规范化，发布只使用审核确认的引用子集，不新增引用、不放宽最终来源校验。
- 审核模型视图 v2 仅去掉逐证据单元重复的全局政策，并在 Python/Node 校验原文哈希、唯一 system 后缀和精确投影。
- 工具失败回执在 UUID 输出边界转字符串，保留严格身份比较。

不包含最后一轮未达标的回答精简试改。该试改已经撤回，失败记录保留，见 [精简收尾记录](chat-answer-concision-closeout-attempt-2026-09-12.md)。不包含本地存储、实验目录、快照、无关任务或资产。不修改模型路由、thinking、输出上限、重试配置或数据库结构。

## 本轮重新执行的验证

- 208 项定向 Python 测试通过，含 4 项显式启用的 PostgreSQL 临时表事务测试；模型均为 mock，不修改业务表。
- Node 22.19.0：isolated-review-context、manual-drive-adapter、review-truncation-gateway 共 49 项通过；TypeScript noEmit 通过。
- 前端 9 个定向测试文件通过：document-grounded-chat、DocumentGroundedAnswer、ControlledExcerptLiteralDisplay、ChatView.copyAction、evidence-display-groups、evidence-recognition、first-turn、chat-pi-runtime、ChatView.pi-runtime DOM；TypeScript noEmit（incremental=false）通过。
- git diff --check 通过。
- 本轮未新发业务模型请求、重跑真实 Chat、重启服务或更新中间机。

原问题真实完整流程、页面、刷新、复制与导出的已取得证据见 [原生功能验收](chat-review-native-acceptance-completed-2026-09-12.md)。它是此前同一待提交代码的验收，不冒充本轮新跑；固定文档、模型参考、两模型隔离审核的边界分别保留在对应记录中。

## 基线测试债务

额外运行 `test_document_grounded_chat_service`：98 项中 97 项通过、1 项失败。

失败项为 `test_multi_document_context_has_an_independent_handler_and_no_feedback_gate`：源码字符串断言要求 api_get_session 内仍存在 `if _document_context(session) else None`。基线 main 已无该旧条件，改为向普通 pi_v1 的 QFO 发布也提供反馈用户身份。

本轮从 `git show HEAD:backend/app/api/v1/chat.py` 提取原基线 api_get_session，将其原始源码供给同一测试的 inspect.getsource，重跑该单测：同一字符串断言仍失败，无其他异常。未改变业务函数执行或测试断言来制造通过。该文件的测试本轮未修改，这不是本次模型参考入口新增的失败。

因此不能声称整个文档问答测试集全绿。这个过时字符串断言作为已有测试债务记录，不顺带扩展本次修复。

## 后续部署与回滚边界

- 本轮仅获准提交、推送、合并；中间机部署另行授权。
- 后续部署必须一起加载匹配的 Python API/实际 review-worker 与 Node Runtime，前端同步支持新状态协议。仅确认端口健康不足以证明 worker 已加载新代码。
- v1 审核模型视图重新执行会拒绝：这是用户批准的测试数据切换；不迁移或删除历史数据，不改写已完成发布。旧待处理审核需要新建请求。
- 回滚需使用一致版本的 Python、worker、Node、前端，不能只回滚一端；新格式历史对象不由旧版本重新解释。
- 回答仍可能冗余，原始推理截断的普遍根因尚未证实；本次不宣称“永不截断”或“精简已经全部完成”。

Now：限定范围提交、推送并按实际 PR 状态合并。Later：回答精简的根因定位、现存测试债务、另行授权的部署。Not needed：继续刷模型成功样本、扩大兼容迁移或跳过真实安全校验。
