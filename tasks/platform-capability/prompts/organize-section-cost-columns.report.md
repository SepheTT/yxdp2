# #763 首次逐段真实运行诊断与修复

状态：READY（代码与离线验证完成；未重启服务或重跑真实模型）。

## 冻结目标与边界

修复绑定文档逐段整理的成本、栏目、完成语义、预览取消和运行估计五项问题。完成条件：普通合成段最多四次模型/传输尝试，主范围首轮前一次交付；固定栏目贯穿子运行及汇总；有效已提交行保留、部分结果可继续；预览取消通过发起人/管理员校验并级联；首次子调用前 trace 保存段数与成本粗估；指定平台离线验收全过，仓库根全量零失败/错误，删除两个指定测试库。

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-orgsecfix`
- 分支：`fix/organize-section-cost-columns`；开始 HEAD：`93556ea611ac6185224588d1ff0df9639191b2f2`。
- 业务库每次连接第一条 SQL：`SET default_transaction_read_only=on`；只查运行、版本、迭代账本及调用审计。
- 不调用真实模型，不重启服务，不写业务库，不 commit/push，不读取或打印 `.env`，不使用或配置禁用模型。
- 保留开始时已有的未跟踪 `.codex-out/`。
- 本次复用 `document_sections/v1` → V2 `organize_sections` → `deep_agent/tool_runtime_v1` → 既有 TableRowAccumulator/共同提交出口，不创建新 Skill 或修改业务资产。Skill 创建协议已读；用户本次已明确授权这五项修复及验证，不新增另一轮接线审批。

## 现场事实与因果链

包装：`ff230cde-08dd-48db-b0c8-e72673b68cff / 40f2a561-1a45-4119-993d-11728a856c96`。
单段：`79bbd27c-7475-4e6a-8ce6-db4132738fe3 / 15b32ffa-c1f5-4e38-bdf1-5fb6aad09e02`。
运行：`b2e8b05e-6fd1-4617-bcd9-744a2604ed21`，`run_purpose=studio_eval`，已取消；50 段，账本 failed 14、pending 36。

| 段 | 主范围 | 冻结对象大小 | 调用/输入 token | 已保存行 | 完成原因 |
|---|---|---|---|---|---|
| 0 | 48 单元、5,805 字符 | 17,038 字符 | 11 / 255,480 | 0 | protocol_error |
| 1 | 39 单元、5,660 字符 | 14,977 字符 | 12 / 253,540 | 4 | protocol_error |
| 3 | 2 单元、223 字符 | 4,651 字符 | 10 / 67,013 | 3 | invalid_json |

真实主范围并非都为 3,500 字；该值是切段 target，maximum 为 6,000。SKILL.md 自身只有 665 字符，未发现“整份任务样例”重复发送的证据。可确认的放大来源如下：

1. `read_skill_kb_section_tool.py` 每次至多交付 8 个原文单元。段 0 为 48 单元，需要 6 次主范围读取，加 1 次相邻补读、1 次显式补读。不是读交门造成：冻结段在 `TableRowAccumulator.before_read` 已免于通用两读提交门。
2. 子运行把完整冻结对象追加到 system prompt；该对象包含所有范围身份、整份文档的 unmapped_units 缺口清单。原文读回后持续累积在历史中。段 0 每次 prompt token 从 13,063 增至 29,513。
3. 段 0 最后三次响应均 `tool_call_incomplete_finish_reason / finish_reason=length`，各消耗 4,000 completion tokens；通用协议恢复不断重发同一大历史。段 1 已提交四行后仍发生截断恢复。原来的工具步骤上限与额外模型轮次/仅提交收尾并不等于每段模型调用上限。
4. 六列只出现在已确认需求文字中，版本 `result_contract` 只有 `columns/rows` 键，`document_batch_intent` 没有 columns。第一批任意栏目可被接受；没有输出时通用空结果退回“整理内容”。
5. `user_table_review.execute_items` 将所有非 complete/no_entries_declared 段硬映射 failed，并未设置 error_code/safe_reason，即使四行已经核验并保存。
6. HTTP 取消入口并非完全不存在：现有正确路径是 `POST /api/v1/skill-editor/previews/{run_id}/cancel`。报告的 `/skill-runs/...`、`/chat/runs/...` 不是 Studio preview 的入口。现有 Studio 入口只写父运行取消请求，没有调用共享级联取消 owner。

## 修复及依据边界

### 成本

- 冻结段首轮前，宿主使用现有 reader 一次交付所有主范围单元；沿用授权、当前投影身份复核、原文 receipt 和实际发送观察器，不从请求文本伪造依据。
- 模型只看到既有单段要求、补充说明、本段原文、页码、实际 source_ref 和紧凑范围编号。完整身份与原文定位留在宿主，不发送整份文档缺口清单。
- 单段只开放读取边界及提交行两个工具；主范围已交付后，无参数重复读取返回操作提示。
- 最大四轮，并通过共享传输预算限制 HTTP 尝试；不给第五轮通用收尾。单次输出额度至少 8,192，鼓励小批保存，避免原 4,000 上限反复截断。
- 模型完整性声明不等于条目穷尽性；缺口和边界问题仍标需人工。

### 固定栏目

- 创建元数据保存明确声明的 columns。旧版本从冻结子版本保留的已确认需求中复制唯一明确“冒号+顿号栏目清单”；缺失、歧义或非法清单在准备阶段报可操作缺口，不猜栏目。
- 包装运行准备阶段把该列表冻结进 `_document_sections.columns`，子运行从父运行读取，恢复时校验漂移。
- append 和直接 JSON 提交统一检查固定栏目/顺序；错误回执包含 `expected_columns` 和 `issues.fix`，在四轮内可修正；已保存批次再次以直接 JSON 返回会按原始 start_row 幂等确认，不重复追加。
- 空结果、子运行收取与最终汇总均使用冻结栏目，杜绝默认单列污染汇总。

### 完成与失败

- `completion=complete/no_entries_declared` → 账本 success；无条目须明确原因、已检查主范围声明及宿主实际交付记录。
- 有保存行但未完成 → `completion=partial`、调度 pending，可继续；没有有效输出且存在错误 → `completion=failed`、账本 failed。
- 未完成状态登记 `document_section_<原因>` 和 safe_reason，包含调用上限、栏目/格式、读取/结构/边界缺口等原因。保留既有数据库调度状态集合，无需 schema 迁移。
- 原始依据、提交 seal、冻结版本与当前文档身份复核均继续生效；不会因多读而自动升级原来需人工的行。

### 预览取消

- 复用既有 `POST /api/v1/skill-editor/previews/{run_id}/cancel`，原有 Studio 开关与运行发起人/管理员检查保持有效。
- 运行中的预览调用 `request_cancel_cascade(..., force_close=False)`，协作取消父及活动后代；不抢写 worker 的结束状态/时间。
- 已排队预览保留既有原子取消及被 worker 抢先领取时的降级路径。无需新建通用取消 API 或强制停止服务。

### 运行估计

- prepare 在任何子模型调用前，将 `work_estimate` 写入节点 trace，并将 estimate 保存到运行冻结输入。
- 包含预计段数、每段 2–4 次调用、累计输入 token 粗估、主范围字符数。未配置计价信息时金额为 null，并明确标记粗估，避免伪造价格。
- 50 段对应通常 100–200 次调用预算；直接一次 JSON 成功可少于下界，边界/截断仍可能形成部分结果。此处不是额外确认/暂停流程。

## 验证

- 修改前既有逐段回归：8 项通过。
- 当前集中回归：既有逐段 8 项 + 新增 8 项，共 16 项通过。
- 新增测试：`backend/tests/unit/test_organize_section_cost_columns.py`，已登记 `scripts/acceptance/offline_manifest.json`。
- 合成 48 单元、约 3,500 字原文：一次交付；先错栏目后修正，2 次调用；消息输入估计合计 16,018 token（估算器值，不是供应商 usage，不与真实 run 直接宣称百分比收益）。
- 正常 append/ack 两次完成；最终 JSON 重放按原批次幂等确认；四轮上限保留已提交行；无条目与空失败分开；固定列及空汇总；发起人/管理员取消后父子运行均有取消请求而仍由 worker 持有结束状态。
- 最终平台离线验收：713 项，失败 0、错误 0、跳过 0；110.946 秒。
- 最终仓库根全量：13,446 项，失败 0、错误 0、既有跳过 114；608.734 秒，进程退出码 0。跳过主要为缺少历史真实材料、显式 opt-in 的集成环境及已退役路径；不把这些项计作已执行通过。
- 最终日志：`/tmp/orgfix2-acceptance-final.log`、`/tmp/orgfix2-full-final.log`；集中回归日志：`/tmp/orgfix2-focused-final.log`。
- 两个测试库的连接均已结束，已执行 `DROP DATABASE orgfix2_acc_test` 和 `DROP DATABASE orgfix2_full_test`；随后查询 pg_database，确认两库均不存在。
- 最终 `git diff --check` 通过，HEAD 仍为 `93556ea611ac6185224588d1ff0df9639191b2f2`；未 commit/push，未改动 `.codex-out/`。

执行命令：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/orgfix2_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh

PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/orgfix2_full_test \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-orgsecfix/backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

## Now / Later / Not needed

- Now：上述五项修复及指定离线验证。
- Later：本次禁止真实模型，因此真实模型下的召回完整性、实际 usage/账单和质量仍未重新验证；本报告不宣称真实整书运行已成功。
- Not needed：新 runtime、数据库迁移、新基础设施、模型路由调整、大型 benchmark、业务资产改写、服务重启与发布。
