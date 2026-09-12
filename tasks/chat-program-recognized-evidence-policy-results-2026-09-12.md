# Chat 程序识别文献引用：实施与验收

日期：2026-09-12。对应计划：`chat-program-recognized-evidence-policy-plan-2026-09-12.md`。

## 本次结果

**READY：程序识别状态链的离线工程验收。真实模型效果与发布验收尚未进行。**

未经人工核验的表格仍可检索、交给模型并作为引用；不会仅因 `untrusted / needs_human_review` 被本次代码拒绝。生成和隔离审核接收同一个 Host 状态快照及使用规则。合格审核的模拟结果可通过普通 Chat 与固定文档两条工具流程；`partial` 等原发布限制不变。

实现覆盖：

- 在已有的精确 IR 读取批次中生成表格/行状态；不额外逐引用查询、不改索引、源文本、结构身份、unit_ref 或 source_ref。
- 状态包含程序识别来源、人工状态未知、原结构质量、问题码、同版本行/单元格范围及空单元格提示。空值不等于负号，也不自动等于已确认错误。
- 新 quote publication 使用 v8/v9，limited explanation 使用 v10/v11；状态以 source_ref 为键绑定到原 publication 哈希。新对象先验原哈希与状态身份，再验证旧核心契约；用于验证的临时核心不落库、不导出、不覆盖历史。
- 发布/导出前沿用精确来源重读，并比较状态快照。JSONB 对象键顺序变化不会改变引用编号或限制归属。
- 新正文集中保留识别说明，前端逐引用显示具体状态；分组不吞掉行级差异。历史无快照显示“该历史记录未保存人工核验状态”，不回填当前信息。
- 修复固定文档回放后的复制遗漏：原先 answer_text 为空时会误复制无依据文案；现复制经过形状及正文一致性检查的原发布正文。历史复制也是原正文，不改存储。
- 未新增模型回合、自动重试、人工审核工作台、错误登记机制、模型切换或其他运行时改造。

## 不能混同为已完成的能力

现有系统没有可直接采用的统一表格人工审核/精确识别缺陷凭据源。本期**不支持凭空产生“已人工核验”标记，也没有新增精确缺陷登记与消费分支**；自动 `verified`、一般修复操作和跨版本信息不能取得该标记，当前人工状态为 `unknown`。

已确认损坏的验收覆盖现有 Host 原文/哈希/结构身份检查，以及不合格审核不能发布。它**不证明**系统能自动发现原 PDF 表 2 丢失的“+”，也不证明已实现独立缺陷凭据对单元格的屏蔽。后者以及正向人工核验凭据接入仍是缺口，如要求把计划中的这两项变为实际正向能力，需要另行确认可信记录源及接线范围，不能把这份验收写成全能力通过。

原案例的 `task_completeness=partial` 未被归因为本次状态丢失，也没有被放行；本次不保证它在真实模型中转为成功。

## 验证证据

### 原案例，只读验证

从 run `agent_run_947a47a32665fbe12cb10fce750367a9787781f068364fe8` 持久化 Read 单元与同版本 IR 提取离线 fixture：`backend/tests/fixtures/chat_program_recognition_ppi.json`。只包含文献证据，不是语义 Gold。

实际调用现有 `fetch_evidence → _candidate_from_row`，读取原 `drow_b2884804a9be65eae4d99e1b`：返回 1 行，文本及 structural_ref 与原记录完全相同，状态为 `needs_human_review / untrusted`，问题码保留 `table_structure_untrusted` 并标注表头绑定未确认。该检查使用只读数据库事务，无模型请求。

### 自动化测试

后端 232 项通过：

```sh
PYTHONPATH=backend:scripts:. backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_evidence_recognition \
  backend.tests.unit.test_document_source_limited_explanation_service \
  backend.tests.unit.test_document_source_quote_publication_service \
  backend.tests.unit.test_document_source_reading_service \
  backend.tests.unit.test_evidence_model_view \
  backend.tests.unit.test_document_retrieval_gateway \
  backend.tests.unit.test_agent_composable_qfo_integration \
  backend.tests.unit.test_document_composable_chat \
  backend.tests.unit.test_chat_model_reference -q
```

新测试覆盖两条实际工具分支的 Explain/Review/Publish（存储和审核 verdict 为 fixture）、原状态进入双方模型输入、单/多文档版本、原引用身份不变、状态哈希篡改、来源漂移、伪造人工核验、JSONB 顺序、导出正文与消息一致性。原有 ACL、来源完整性、模型参考隔离等定向测试同时通过。

前端：适配 20 项、组件 30 项、literal DOM 1 项、复制 3 项，以及 recognition 和 evidence grouping 两组断言脚本通过；TypeScript 检查通过。

```sh
cd frontend
npm run test:document-grounded-chat
./node_modules/.bin/tsx src/lib/evidence-recognition.test.ts
./node_modules/.bin/tsx src/lib/evidence-display-groups.test.ts
./node_modules/.bin/tsc --noEmit --incremental false
```

`git diff --check` 通过。8000 `/health` 与 3000 原 Chat 页面均 HTTP 200；这只证明服务/路由可用，不冒充新答案的浏览器端到端验收。

## 预算与工作树

本轮真实模型请求 0；未重解析、重索引、主动修改业务数据、手动重启服务、提交、推送、合并或部署。开发前发现的 5 条旧 running Chat 记录均经 Node 查询确认 `controller_active=false`；没有取消用户请求。既有脏工作树及无关文件保留。

两次请求限制只适用于用户当时指定的那轮验证，不是本轮或后续验证的通用上限。后续按证据安排验证，不做无依据的重复调用。提交、合并及中间机更新另行确认。

## 真实验收补充：2026-09-12 16:15 后

**NOT READY：真实搜索入口触发新增状态代码的字段契约错误。上面的 READY 仅指离线测试，不能作为端到端通过结论。**

经用户授权，只使用本地启动脚本的 `start_daemon` 公共函数重启 review-worker；其他服务未重启。重启前默认队列 queued=0、j_ongoing=0；残留 in-progress 键为已完成的定时任务短期锁。旧 PID 76286（09:08:48 启动）替换为 PID 68153（16:15:45 启动），启动日志确认注册 run_agent_runtime_tool_job。

重启后以本地 debug 用户 default、现有 deepseek-v4-flash 路由各发送一个真实请求，未修改原会话：

| 路径 | 会话 | run | 结果 |
| --- | --- | --- | --- |
| 普通 Chat：奥美拉唑的适应症 | 48e04058-785d-4621-85c9-9f40923a89d6 | agent_run_acd6086bba0db3882c1a09f4adaf1b82d0cc2e6bf1bc015c | Query 返回 source_invalid / failure_kind=KeyError |
| 固定文档：根据本文表1，口服奥美拉唑有哪些适应证？ | 15e87605-db6f-42ea-8a36-71c1dd48be0a | agent_run_720dbe82debd908c8c0f0a68e574dfd73b96b81e816b26aa | Query 返回 source_invalid / failure_kind=KeyError |

实际 provider 调用共 6 次；输入 32,935 tokens，输出 3,203 tokens；两次均在 Query 阶段结束，未进入解释/审核。固定文档创建接口有 data 包装，验证脚本第一次未取到内层会话 ID，随后复用已创建会话发送唯一一次消息；这不是模型请求重试。

无模型、只读数据库事务的真实 lexical 搜索复现了准确堆栈：

`retrieve_dual_layer_candidates → search → _hydrate_structural_refs (document_retrieval_gateway.py:1685) → table_snapshot (document_evidence_status_service.py:36) → KeyError: 'parse_run_id'`。

原因：状态构造函数假定候选顶层必有 parse_run_id/projection_id，但搜索入口的权威版本范围通过 exact_evidence_scope 传递；原 hydrate 已按该范围解析 parse_run_id，新增快照构造未沿用该契约。直接 fetch_evidence 的返回行和离线 fixture 带顶层字段，未覆盖此差异。因此旧 worker 确实未加载新代码，但并不是唯一问题。此结果也不能解释重启前固定文档的独立 JSONDecodeError。

下一步最小修复建议：沿用 Gateway 已验证的精确版本范围构造快照，保留缺失/冲突时失败关闭；补充无顶层版本字段的真实搜索候选回归，再复验两条路径。本次未修改生产代码。

## 字段契约最小修复与复验：2026-09-12 16:22 后

用户另行批准修复。仅修改 `document_evidence_status_service.py` 的快照身份读取，以及对应测试：兼容 Gateway exact_evidence_scope 与精确 Open 顶层版本字段；缺失身份、任一并存字段冲突仍失败关闭，不更改原候选身份或源文本。新增三项测试覆盖搜索形状、缺失/冲突和 Gateway hydrate 接线。上述定向后端测试现为 **235 项通过**，git diff --check 通过。

只读真实 lexical 搜索不再抛 KeyError；其后 Query 的精确重读确实将新状态交给模型。默认队列确认空闲后，仅重载 review-worker，PID 69742，16:22:15 启动。未改模型、重索引、改原会话、提交或发布。

| 路径 | 会话 / run | 真实结果 | 模型调用 / 输入 / 输出 |
| --- | --- | --- | --- |
| 普通 Chat | f1b4fd40-0975-4b1d-ba82-5b38b2472ad8 / agent_run_5653e6e0473e13d6e6a38b929e9fe8bf4defd916fb89445b | Query 成功，状态进入 Explain 和隔离审核；首次审核 partial，模型修订后 complete；工具构造 v11，最终发布校验拒绝 | 8 / 113,828 / 14,551 |
| 固定文档 | 082d1fcd-0aac-4350-884a-bc3aa82f0cb9 / agent_run_f02ddf642eae2b247f7decf5d20268cc4357d79247007894 | Query、Read、Explain、Review、最终发布及页面回放通过；v10 publication，2 个程序识别状态 | 10 / 145,104 / 9,987 |

本轮合计 18 provider attempts（18 logical calls），输入 258,932、输出 24,538 tokens；未另发问题重试。固定文档一次 Read 参数错误被现有协议返回 protocol_error_recoverable，模型随后更正；最终成功不代表过程中没有可恢复错误。

浏览器在 3000 固定文档会话核对：正文存在“文献依据 · 程序识别；人工核验状态未确认”，原表待核验内容可作依据；2 行引用合并为同一表格卡片。答案仍冗长并暴露内部表/行标识，表达质量不算通过，本轮未扩展到文案调整。

普通 Chat 剩余阻断已用只读重放定位：`validate_limited_explanation_publication` 第 1161 行拒绝，最终 failure_kind=publication_commit_validation_failed。第二段审核 evidence_unit_refs 映射后的 source_ref 集合与回答一致，但排列顺序不同；其他两段完全一致。该处列表顺序契约不是本轮字段 KeyError，不修改审核或发布安全规则来强行放行。

**结论：READY（本次版本字段错误修复）；NOT READY（普通 Chat 与固定文档整体端到端验收，普通 Chat 尚有引用顺序契约阻断）。** 下一步单独确认引用顺序是否语义相关、生产者与校验器如何统一，再定最小修复；不继续盲目模型试跑。

## 引用顺序契约修复：2026-09-12 16:32 后

用户批准修复。`_validated_segment_reviews` 对新生成的 supported 审核引用按候选段落的引用次序规范化，发生在审核哈希计算之前；原审核输入不变，diagnostic 引用不变，不增加引用，不接受重复或未授权引用。历史 publication 校验仍严格比较原顺序与哈希，不做回放改写。

新增测试证明两种排列生成相同 publication、输入不变、重复/陌生引用拒绝、子集不被自动补全，以及重新计算哈希仍不能让逆序历史 publication 绕过原校验。定向测试 **237 项通过**。

使用上次真实失败 run 的持久化候选、审核和工作集只读重建：发布对象校验通过，答案正文、segments、excerpts 与旧结果完全相同。旧 run 的来源重读返回 reading_scope_resolution_failed（结束后授权重放受限），不把离线对象校验冒充完整线上成功。

确认队列空闲后仅重启 review-worker，PID 72145，16:32:00 启动。新建普通 Chat 会话 `5089eb6b-90c6-42b1-9ac8-0058732968bc`，run `agent_run_acff606336f8c6ab0e1addcd35c3fc4f41cc553c887cdc11`；唯一真实问题仍为“奥美拉唑的适应症”。Query/Find/Read/Explain/Review/最终发布通过；API 回放确认 v11 publication status=published，含 4 个程序识别状态。未重复执行固定文档，沿用上一轮已通过的实际证据。

**READY：引用顺序缺陷修复及普通 Chat 新请求发布验证。** 这是一次成功样本，不是稳定成功率评估。未提交、推送、部署，不修改历史失败会话。

本轮真实请求实际消耗：10 provider attempts / 10 logical calls，输入 190,394 tokens，输出 8,955 tokens，无 provider 错误。

回答表达问题另行诊断、未改策略：现有 composable 提示要求直接回答、精简和不写检索日志，但识别政策又要求在候选中保留影响含义的限制。实际固定文档候选重复列出原始符号、表头、推导结果与内部表/行 ID；审核通过代表资料支持检查通过，不代表表达简洁。页面直接展示已审核 segments，没有独立润色步骤。建议正文直接回答，保留简短必要状态，符号/表头/定位细节放依据区；任何影响含义的限制不能仅为精简而删掉。本轮只解释原因，不顺带调整生成/审核提示词。

## 回答表达收尾：2026-09-12 16:40 后

用户随后要求调整回答策略。本次仅修改 composable 生成提示与双方共享的 Recognition policy，不改变检索、支持/完整性/来源校验器、发布门槛、版本协议、历史正文或 UI；不新增润色模型调用。

- “根据表 1”表示证据范围，不自动解释成“描述表格”；直接回答可支持的事实，避免先抄行、再抄表头、再重复结论。
- 内部 ID、哈希、问题码、逐单元格核对过程不进正文；可读文献名、页码、表名按来源区分需要保留。用户明确要求原文、逐格对照或结构解释时仍提供相关原始细节。
- 影响含义的识别限制在候选审核前以简短自然语言说明，不能为缩短而丢掉限定；Host 已附加的通用状态不要求模型再次复述。
- 审核仍核对原证据与完整请求，不要求用原表转录来“证明”完整性。所有表达改变发生在审核前，不修改已发布答案。

定向后端 **238 项通过**，覆盖规则进入实际 composable prompt，以及生成模型视图、审核视图与审核 system prompt；git diff --check 通过。这些断言只证明规则接线，不代替真实效果判断。

队列 queued=0/j_ongoing=0 后仅重载 review-worker，PID 74173，16:40:06。两个新会话使用原问题、同一 deepseek-v4-flash 路由：

| 路径 | 会话 / run | 结果 |
| --- | --- | --- |
| 表 1 固定文档 | a00eb634-942d-4d79-8f8c-cb407c02cc3f / agent_run_99936f688f83442e9cfef9a7783cfe1a4c3fb393ae8902f4 | 审核及最终发布通过；v10，2 个识别状态；浏览器核对正文、状态说明和同表 2 行合并卡片 |
| 普通 Chat | a5d159dc-9e75-4ef1-b445-d07edfac9b8f / agent_run_adfbaf96b5374c8e370cafedc5ba3c86e8415470789871e6 | 首次审核要求修订，既有流程修订后审核及发布通过；不代表首轮即成功 |

表 1 同题观察：对 `segments[].text` 用双换行连接后计字符，旧会话 082d1fcd 为 702，新会话为 261（减少约 63%，不计 Host 固定状态与引用卡片）。新正文直接列 8 项，保留表中阴性项的边界与程序配对待核对说明；不再出现内部 ID、整行 +/- 序列、整段表头转录。原始依据仍在卡片中。此次单样例前后比较不是同证据锁定盲测，不宣称普遍稳定改善率。

普通 Chat 仍含一句不必要的“共识覆盖 6 种 PPI”背景，以及可继续精简的出处文字；不把资料审核通过当作表达质量完全达标。**READY（策略接线及两条路径发布烟测）；表达质量：表 1 明显改善，普通 Chat 尚有轻微冗余。** 不继续无依据的试跑。本轮未提交、推送或部署。

实际模型消耗：普通 Chat 10 次，输入 198,935 / 输出 19,381；固定文档 7 次，输入 94,733 / 输出 11,298。合计 17 provider attempts / 17 logical calls，输入 293,668、输出 30,679 tokens，provider 错误为 0；未追加新请求重试。
