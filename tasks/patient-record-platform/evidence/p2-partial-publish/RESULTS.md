# partial 标注发布：离线交付结果

日期：2026-09-28。分支：feat/patient-record-center-phase1。

实现和离线验证：READY。真实模型、数据库持久化和真实浏览器验收：待 Claude 执行。

## 结果

选项 B 已接线到主系统 chat 增强资料解释和病历增强问答。原 review_allows_publication 未改语义；新增 verified / published_with_notice / withheld。partial 先修订一次，重审仍 partial 则保留正文，显示“部分内容未经核实”和问题列表；争议段落就近标注。整体 conflict/unsupported/unknown、越界、无支持段落、审核结构或绑定无效仍不发布。

publication、结果及工具/病历回执保存 outcome/issues。主系统的发表文本含标注，病历保留原正文并通过 answer_segments/问题字段展示。审核没有给出具体理由时明确说明缺失信息，没有伪造审核解释。

## 测试统计

| 检查 | 结果 | 证据 |
|---|---|---|
| 新测试先红 | 后端缺少新函数/字段而失败；前端缺少新组件而失败 | backend-red.log / frontend-red.log |
| 后端相关离线回归，51 个模块/测试类入口 | 763 项：762 通过、1 跳过、0 失败 | backend-suite-final.log / backend-modules.txt |
| 原 offline_tests.py 默认病历隔离检查 | 6/6 通过（也包含在上面的全套统计内，不重复累计） | isolation.log |
| 前端相关测试 | 10/10 模块通过（按模块计数，不伪造断言总数） | frontend-suite.log / frontend-modules.txt |
| 前端 tsc --noEmit --incremental false | 退出码 0 | typecheck.log（空文件表示无诊断） |
| git diff --check | 通过 | 本轮实际执行 |

覆盖：三态及 partial 各字段、整体拒绝优先级、原函数兼容、先修订再发布、partial 修订到 complete、真实 Host JSON 审核路径、混合 unsupported/conflict/unknown 段落原文保留及理由、无效首审/重审拒绝、原文空白保留、提交前双层校验、问题列表篡改拒绝、回执一致性、病历历史 JSON 写入、历史对象恢复、两种 chat 呈现路径和病历卡片的就近标记。

唯一 skip：test_source_qa_evidence_boundary 的私有历史真实样本不在源仓库，不尝试取得。

数据库集成测试不在本次离线范围：test_document_source_retrieval_service 中除 DocumentSourceRetrievalServiceTests 外的数据库类，以及 test_document_source_session_linearization。初轮选择触发它们的数据库路径时，原 offline_tests.py 已在连接入口拒绝，随后停止该轮；最终 runner 在连接池启动前再加一道禁止，并仅选离线测试。没有连接数据库或启停任何服务。前端采用 DOM/静态渲染测试，未声称真实浏览器验证。

## 可复现命令

在本工作目录执行（复用现有 Python 环境，不安装依赖）：

```sh
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/p2-partial-publish/run_offline.py
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py
```

run_offline.py 内部运行原 offline_tests.py，继承禁止网络、数据库、子进程、.env 和金标读取的防护；测试入口清单见 backend-modules.txt。

frontend 目录中，对 frontend-modules.txt 每个文件执行 `node --import tsx <文件>`，并运行 `node node_modules/typescript/bin/tsc --noEmit --incremental false`。

## Claude 真实环境验收步骤

1. 在主系统 chat“资料问答增强”和病历问答各走一遍 complete、首轮 partial→修订 complete、首轮 partial→修订仍 partial。确认 partial 实际有且仅有一次内容修订，回执与实际发布对应；complete 不出现误警示。
2. 使用含 supported 与 unsupported/conflict 段落、且整体审核为 partial 的候选，确认原段落未删除，段落旁有标记，整体警示列出具体段落、理由和缺失依据。若协议派生整体 conflict，应按整体拒绝规则不发布。
3. 检查整体 unsupported/conflict、无依据、overreaches_source_scope、limited_explanation_answer_support_invalid，以及重审格式无效：正文均不发布，有原因，publication_outcome=withheld；无效重审不得回退首轮 partial。
4. 在各入口分别刷新、关闭后重进会话、断开 SSE 后重连，核对正文、整体问题区块、段落标注与首次一致。检查工具回执/病历 state_json/消息持久化对象里的 outcome 和 issues；不只看当前页面。
5. 检查主系统独立答案卡片和普通 chat 的组合资料答案、复制内容；检查病历超时或取消后不会把已审核但未提交的正文显示为 published_with_notice。
6. 原报告中的 6 次未发布包含协议错误，不应要求 6 次全部变为发布；只验证符合 partial 条件的运行。此改动不证明检索召回或模型语义正确率提高。

保留所有原有增强试验未提交工作；本轮没有 commit、切换分支、读取 .env/金标、调用真实模型或变更模型/检索策略。
