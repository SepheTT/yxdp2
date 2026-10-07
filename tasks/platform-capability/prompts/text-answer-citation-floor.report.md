# 文字答案引用与零依据底线修复

状态：**READY**

目标：关闭 #737 的文字交付回归。绑定资料或明确声明 source_text 要求的文字问答，不能因未命中少量结论词而以空 findings 通过；正文必须给出实际出处与原文。

完成条件：a36f7d23 形态判需人工；d47c5473 形态保持已核对；文字提示要求文件名、页码、检索原文；文件交付和既有对象依据语义保留；平台离线验收及根目录全量测试零失败/错误。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-citefloor`，分支 `fix/text-answer-citation-floor`，HEAD/base `c67cb2f693525b30e3b93d25bea06f5b9d8bc17c`。初始仅有用户未跟踪目录 `.codex-out/`，未修改。

## 原始证据与根因

业务库仅使用直接 psycopg 连接，连接后的第一条 SQL 为 `SET default_transaction_read_only=on`，随后 SELECT。未使用应用初始化或写业务库。

同一 skill `b9bcda5c-c45a-4539-9432-723b37e8368c`、版本 `69afd94a-c2f1-4254-ad77-77e9168c5062`，绑定文件《儿童流感诊疗及预防指南(1).pdf》。本机实际快照与任务描述有两处计数差异：

| 运行 | 检索 | 正文与审计 |
| --- | --- | --- |
| `d47c5473-cc0a-4d14-812e-eeefc8a43a34` | 5 次成功 | 多处原文引号和原始 source_ref；持久化 floor 实际只有 **1 条** finding，verdict=已核对依据，needs_manual=false |
| `a36f7d23-197f-4f90-aa94-aa512a8d6c69` | **10 次尝试、9 成功、1 超时** | 声称标注出处，正文没有可核对的文件名+页码原文引用；findings=[]、needs_manual=false、rejected_citations=[]；可见引用审计 verified=[] |

因果链：

1. `_build_tool_runtime_prompt` 的 `has_sandbox_tools=False` 提前返回，只有笼统“标明出处”，没有与文字交付匹配的具体引用语法。文件分支的 `_build_evidence_token_contract_prompt` 仍绑定 `/output/result.json`，不能直接复用。
2. `evidence_prompt` 和额外追加的 source_ref 提示仍会进入文字运行，并非所有证据提示都消失；但没有逐项文件名、页码、原文的明确交付要求。source_ref 随后由宿主剥离，不能代替可见原文。
3. `_sections/_judgement` 主要识别“不合理/不推荐”等有限词；新答案的“可用”、剂量、治疗时机未命中，floor 没有检查项。
4. `any(f['gap_reasons'] for f in [])` 返回 false，共享退出层存下空 floor。`rejected_citations=[]` 只说明没有被拒绝的引用，不能证明答案有依据；检索或采用隐藏来源同样不能证明正文交付原文。

## 修复

- 无沙箱文字分支新增逐项要求：`依据：《文件名》第N页`，下一行 `原文：“检索返回的原文片段”`，不得改写或猜测。已有 `[[source:<source_ref>]]` 保留为文字引用机制，明确不能替代正文出处和原文。此分支不引入 `/output` 或文件工具。
- 共享 `audit_evidence_floor` 增加空 findings 兜底。声明 source_text 要求的文本，或宿主明确传入资料绑定范围的无沙箱普通 skill 文本，有实质答案时用现有 `child_basis` 检查实际交付原文。没有原文时 verdict=需人工、needs_manual=true，中文原因“答案没有给出可核对的资料原文。”；结论词规避不再产生空审计通过。
- 兜底检查不把用户问题当依据，不让隐藏 source_ref 或单独页码自动补出正文原文。共享 matcher 返回的 quote 必须实际出现在正文；伪页码/原文沿用 citation_rejected 原因。
- 纯寒暄、完成提示、明确没有答案的资料缺口提示不生成判断；这些提示后附剂量等实质内容仍需核对。无模型参与判定，未知非空内容在资料问答范围内保守视为答案。

## 兼容边界

| 路径 | 处理与证据 |
| --- | --- |
| PPI/表格子运行 | 已存在 findings 仍逐项检查 record/source_text，不改 qualify_basis，也不重新匹配已保存子运行 floor；保留合法审核对象原文与对象坐标。平台的两类依据矩阵、子运行权威及正式合成对象重放覆盖此边界。没有启动新的业务子运行。 |
| 病历报告 | `patient_report_bound` 继续跳过普通文本 floor；原 facts/basis_refs、ledger、报告校验和渲染路径保留。平台病历材料、skill input、报告及持久化套件验证。 |
| Default Agent | 宿主显式关闭新增普通 skill 问答兜底；已有 marker、可见引用、剂量策略和 KB v2 收尾语义保留。新增离线 Default Agent 运行回归验证不获得普通 skill floor。 |
| 结构化结果 | `audit_structured_floor` 保留原逐对象语义，递归字符串不启用新增整篇文字兜底。 |
| 文件交付 | 有沙箱时不启用新增文字兜底；文件提示、工具、artifact、result.json token 校验/展开均保留。原文件交付测试和 token 契约测试通过。 |

EvidenceTokenLedger 的 token 目前只被结构化 result.json 契约消费，文字输出没有 evidence_token_id 校验/展开语法。本次继续使用已验证的 source_ref 文字机制，没有自创新 token 协议。

## 回归与验收

新增 `test_text_answer_citation_floor.py` **17 项**，已登记到 `scripts/acceptance/offline_manifest.json` 的“文字答案引用与零依据底线”。包含实际答案快照重放、10 次成功检索与真实宿主 receipt/token 的无原文运行、带原文运行、声明要求但没有工具、错误页码/原文、隐藏标记/仅页码、问句不能作为依据、寒暄/缺口与混合答案、record 表格、Default Agent、结构化和文件契约。

快照 fixture 仅保存答案、检索计数和指南来源最小字段，不保存业务库连接信息、原文件本机路径或 receipt seal。旧运行来源在离线用例中显式改为测试 run identity；业务库历史数据未回写。

修复前已跑新增测试并看到失败：零引用未标人工、提示缺少逐项引用语法、正向原文未生成 finding。最终新增 17 项定向回归全过（`/tmp/citefloor-focused-new.log`）。

最终验收命令：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/citefloor_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
TEST_ISOLATION_REPORT_DIR=/tmp/citefloor-acceptance-serial-isolation \
bash scripts/acceptance/run_platform_acceptance.sh

TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/citefloor_all_verify_20261007_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
TEST_ISOLATION_REPORT_DIR=/tmp/citefloor-all-verify-isolation \
bash scripts/test-all.sh
```

最终平台离线验收：**378 项，失败 0、错误 0、跳过 0，退出码 0**，耗时 47.271s。最终根目录全量：**后端 13132 项，失败 0、错误 0、跳过 114**，耗时 613.672s；**HMAC proxy 3 passed**，耗时 0.13s；完整脚本退出码 0。日志：`/tmp/citefloor-acceptance-serial.log`、`/tmp/citefloor-all-verify.log`。

先前平台轮次 375 项通过；补充声明要求与 Default/结构化边界后重跑最终版本。并行验证期间，平台轮次在 DROP SCHEMA 清理时遇到 PostgreSQL out of shared memory（max_locks_per_transaction=64），留下 1 个环境错误；改为串行重跑后 378 项全部通过。没有修改数据库配置或重启服务。先前根目录全量轮次主动中断，仅最终完整轮次计作验收。

根目录首个完整串行轮次执行 13132 项，0 错误、114 跳过，但有 1 个失败：主干 #738 已使心跳 SKIP LOCKED 跳过锁定行，`test_heartbeat_and_terminal_side_writes_fail_bounded` 仍要求它抛 LockNotAvailable。该失败单独复现，与本次三个生产文件无关。仅校正此过时测试：心跳应有界返回且不写锁定行，终态写入仍必须有界抛锁异常；没有修改心跳生产实现。校正测试与 #738 原回归 2 项通过（`/tmp/citefloor-heartbeat-corrected.log`）。最终全量重跑使用另一新建隔离库，已完整通过，保留上述失败记录，不将失败轮次算作通过。

## 范围与限制

Now：提示恢复、空审计兜底、离线回归与上述验收；为满足全量零失败，校正 #738 遗留的单条过时测试断言。
Later：真实模型对新提示的遵循率、临床结论内容准确性由后续真实运行验证，本次未调用模型，也不声称临床答案正确。
Not needed：新引用 matcher、文字 evidence_token_id 协议、修改 skill 资产/业务库、部署/重启或扩大基准评估。

没有读取/打印 `.env`，没有选择/配置禁用模型，没有调用真实模型、重启服务、写业务库、commit 或 push。测试通过既有 bootstrap 使用隔离 *_test 数据库、私有 Redis、mock provider。最终状态：READY。
