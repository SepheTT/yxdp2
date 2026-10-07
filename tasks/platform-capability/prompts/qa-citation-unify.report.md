# 资料问答引用与检索修复

验证日期：2026-10-07。分支：`fix/qa-citation-unify`。
基线：`0c336895c05f398928c1a4003e1508c2bebdc5c0`（任务开始时的本地 `origin/main`）。
结束核对时 `origin/main` 已推进到 `4a8b302d6a36f115288e4cbb1137b9af3fe558ce`，新增的是另一个任务的 S3 修复 PR #732；其改动文件与本次代码修改不重叠。本分支 HEAD 未变，未重基；以上测试证明本工作树的起始基线加本次修复，未声称已验证新 main 的组合。

目标：关闭第 11 条暴露的引用误删、检索误限及页码疑点。完成条件是原运行离线回放不再误删简称，伪文件/页码/原文仍剔除并提示人工核实，普通 skill 的第 4–7 次检索能进入共享检索器，失败 trace 保留原因，查明文档 04 的物理页数，并通过定向、平台离线及仓库根全量测试。

## 根因与改动

### 1. 独立引用判定误删简称

运行 `5d6a0aaf-23c7-4afe-94fd-59ae1d50eb6a` 的 `kb_citation_audit` 将两条无页码简称全部 stripped，尽管宿主已交付相应说明书来源。旧 `_citation_is_verified` 只支持标题相等及有限规范化，与 S1 的匹配规则不同；无页码的说明书介绍也被当成出处承诺。

- 删除 `_citation_is_verified`。`audit_kb_citations` 改为调用 `table_finding_evidence.child_basis`；与 `common_result_exit_service.submit_result → evidence_floor_service` 共用 `_same_document`、`_quote_supported` 和来源缺失语句判定。
- 完整 runtime、原生通用执行及 Default Agent finalizer 传入宿主 registry，只使用本次已交付 excerpt，不补读完整 KB chunk。历史标题/页码审计事件仍可支持定位，原文校验必须有已交付文本。
- 无页码、无原文的标题列入 trace `mentions`，不进入 `verified`，不剔除，也不作为证据。简称带页码或原文则按 S1 核验。匹配阈值仍为原文至少 90%、数字一致，未新增另一套相似度算法。
- 伪文件、未交付页码及不支持的原文移除，保留“以下内容需人工核实”的提示。按具体文本位置移除，避免同一标题/页码的一条伪原文连带删掉另一条真原文。
- 共享 matcher 补齐紧随定位符、无冒号的原文引号识别；说明书介绍后面的普通引号词（如“说明书未提及”）不再误当引用原文。此处是原运行回放实际暴露的区分需求。

原运行回放：从只读库提取 S1 保存的原始输出及 25 条宿主已交付来源，在 mock/隔离测试进程执行审计。结果 `warnings=[]`、`stripped=[]`，两个简称均为 `mentions`，输出逐字不变。没有再次调用生成模型。

### 2. 四次检索错误来自三次硬上限

直接读取运行的工具 trace：第 1–3 次分别耗时 1616 / 673 / 864 ms，均返回 hybrid 结果；第 4 / 7 / 9 / 10 步返回 `search_limit_reached`，耗时 0 / 1 / 1 / 0 ms。四次拒绝均未进入检索器。当前证据不支持参数、嵌入或超时失败解释。

- 移除普通 skill 的 `_MAX_SEARCHES_PER_RUN=3` 隐式限额，使用已存在的工具循环轮次、时间和输入预算及宿主收尾。Default Agent dual-layer 的一次限额继续由原逻辑执行。未调检索器、模型、全局预算或部署配置。
- `_record_kb_search_audit` 保存具体错误消息及 `error_code`，异常路径补 `retrieval_exception` 和异常类型。
- `kb_citation_audit.search_errors` 直接保存错误查询、可读原因、错误码及可用的 retrieval 状态；原工具 `result_preview` 和访问记录也保留原因。
- 七次连续 mock 检索全部进入共享 gateway；超时、异常和 Default Agent 限额错误路径的原因/码均有单测。

### 3. 文档 04 实际只有一个物理页

只读查询前执行 `SET default_transaction_read_only=on`。

| 核对项 | 结果 |
| --- | --- |
| 文档 | `66d20800-cc80-492a-ba72-ffedecf1076a` |
| 源文件 | `8c22e506-a812-46af-8d79-284d7eb81348` |
| 源 PDF SHA-256 | `fec1505dd815f8b722ed337dfbbfebbcc5e90e824489e03e52739246c84fa0bd`，与 parse run 记录一致 |
| PyMuPDF 原文件物理页数 | 1 |
| 物理页尺寸 | 约 1559 × 1644 pt |
| KB `total_pages` | 1 |
| Document IR | `page_semantics=physical_page`；161 个 blocks 的 `page_no` 均为 1 |
| 活跃投影 | `drp_cc5f7899b108abaebfbe2911fae78bd8`；192 个 retrieval chunks 的页码均为 1 |
| 对照文档 15 | KB 35 页；检索投影包含 1–34 页，非全被映射到 1 |

结论：这份已上传 PDF 是单物理页文件，页码 1 正确；没有证据表明解析或投影存在通用页码 bug。因此未修改页码链路，不建议对此文件重解析。如果需要多页物理定位，应提供真正按页拆分的 PDF 后走现有重新上传/解析流程。本次未触发重解析。

## 验证

所有测试使用主 checkout 的现有 Python 环境、当前 worktree 的代码；未安装依赖。测试 bootstrap 在应用导入前设置 mock、隔离网络、临时存储和测试 DB，不加载真实 `.env`。

| 验证 | 结果 | 日志 |
| --- | --- | --- |
| 修改前引用/检索定向基线 | 43 项通过 | `/private/tmp/qacite-before.log` |
| 最终引用、检索错误、来源投影、工具预算、S1 floor 定向回归 | 190 项通过，0 失败/错误/跳过（含 L7 药物检索预算回归） | `/private/tmp/qacite-targeted-final.log` |
| 最终平台离线验收 | 318 项通过，0 失败/错误/跳过 | `/private/tmp/qacite-verified-platform.log` |
| 最终仓库根全量 | 13,062 项，0 失败、0 错误、114 默认跳过；564.959 秒 | `/private/tmp/qacite-release-full.log` |

平台验收使用新的 `pharmacy_review_qacite_offline_verified_20261007_test`；仓库根全量使用新的 `pharmacy_review_qacite_release_20261007_test`。定向回归使用专属 `pharmacy_review_qacite_20261007_test`。

前一轮仓库根全量跑完 13,062 项，唯一失败是 L7 旧单测要求模型仍受三次硬上限（其余 0 错误、114 默认跳过）。按本次修复后的规则更新该单测，仅改变预期，不改变 L7 生产流程；包含它的 190 项定向回归全过。最终全量使用新测试库再次执行，下面只以这轮结果结算。

最终全量命令（从仓库根运行）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_qacite_release_20261007_test \
YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false \
PYTHONPYCACHEPREFIX=/private/tmp/qacite-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py' -v
```

全量默认跳过包含需显式开启的 PG/真实 sandbox 集成、退役路径及本机真实数据 fixture 缺失等门禁；这些用例没有被描述成已通过。平台离线验收没有跳过。`git diff --check` 通过。

## 变更文件

- 生产：`tool_runtime/kb_citation_audit.py`、`tool_runtime/search_skill_kb_tool.py`、`table_finding_evidence.py`；`deep_agent_tool_runtime_service.py`、`general_task_service.py`、`agent_default_finalizer_service.py` 仅补传宿主 registry。以上均位于 `backend/app/services/`。
- 回归：`test_kb_citation_audit.py`、`test_search_skill_kb_tool_builder.py`、`test_tool_runtime_host_search_kb.py`、`test_default_agent_kb_receipt_minter.py`、`test_l7_dimension_followup.py`，均位于 `backend/tests/unit/`。
- 交付：本报告。

## 范围与交付

Now：本报告所述运行时引用核验、检索限额及失败可观测性。页码疑点已按原文件查清。

Later：代码上线后，可用原问题进行真实端到端运行确认；离线回放不证明新模型输出的医学正确性，也不承诺第四次真实检索的召回质量。

Not needed：对此单页 PDF 重解析、增加检索服务、修改模型政策或全局预算。

未改病历 S3、取消/孤儿运行/上传误报/英文身份卡/页覆盖逻辑；共享 runtime 文件仅增加引用审计 registry 参数。没有改 skill 资产或接线，没有真实生成调用，没有服务重启、commit 或 push，没有读取真实 `.env` 或使用/配置 MiniMax。初始 `.codex-out/` 未跟踪目录保留。

最终判定：**READY**。原运行误删已复现并关闭；检索硬上限及可读错误 trace 已修；页码疑点查明为单物理页源文件。
