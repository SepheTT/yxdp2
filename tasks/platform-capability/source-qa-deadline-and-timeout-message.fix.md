# 资料问答六分钟时限与失败提示修复

**交付状态：BLOCKED**。本次修复与专项/平台验收通过，但要求的 `test-all.sh` 被 origin/main 既有能力目录遗漏阻塞。

## 目标与范围

用户 2026-10-09 已批准：新资料问答运行默认总时限 180 → 360 秒，失败时说明原因、执行步骤和可采取的动作。完成条件：时限耦合一致；超时、核验失败、后台异常提示区分；平台离线验收零跳过、test-all、相关前端测试和 tsc 通过。

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-sqatime`，分支 `fix/source-qa-deadline-and-timeout-message`。基线 HEAD 与本地 origin/main 均为 `a75944ddc5274431f290514f55ecefaba9d0e453`；`git ls-remote origin refs/heads/main` 核实远端同一 SHA。未改动原有 `.codex-out/`。

现场链：用户提供的三次多小问请求在约 180 秒后失败；合同固定 180 秒 → worker/dispatch 按冻结时限终止 → `source_qa_service.finish` 将所有失败发布为同一句笼统文本。本地代码核对发现病历 Source QA 还受接受后 305 秒的恢复判断约束，直接将默认时限改成 360 会留下提前终止点。未连接中间机或重新运行现场请求。

## 实现

- `source_qa_contract.DEADLINE_SECONDS = 360`。新普通和病历 Source QA 默认均使用此值。已有冻结请求保留其原时限和合同哈希，不修改历史记录。
- 病历显式 deadline 覆盖的允许上限从 300 调到共享常量 360；合法的显式较短覆盖仍有效。
- 病历恢复轮询改按持久化 `source_qa_execution.deadline_epoch + 5` 判断；执行尚未建立时按冻结时限或 360 秒回退。加锁后重读并重新判断，避免旧快照终止已延长运行。其他病历六步问答保留原 305 秒恢复规则。
- 新增 `source_qa_failure.failure_notice`，在普通与病历发布层生成中文说明。阅读与发布核验入口明确记录 stage，错误终止后保留失败时步骤。
- 普通问答失败正文、终态事件、SSE 快照及持久化历史使用同一中文结果。错误码保留审计，并在前端默认折叠的“技术详情”内展示。
- 病历失败保留 `answer_body=''`、空引用和 withheld 状态；失败说明写入 gaps 和聊天消息，原始错误留在执行审计/日志。通用病历适配器异常及 Source QA 恢复过期也使用相同说明。
- material_budget 裁短 deadline 后同步重新计算冻结合同哈希，避免变更后的时长与旧哈希不一致。
- `offline_manifest.json` 仅在最后追加“资料问答六分钟时限与分原因失败提示”测试组。

失败提示示例：

| 原因 | 用户说明 |
|---|---|
| 写答案时超时 | 模型服务当前较慢，本次在规定时间内没有完成。停在写答案这一步。请稍后重试，或把问题拆成几次问。 |
| 引用/回答核验失败 | 回答或引用未通过核验，本次没有发布答案。请稍后重试，或缩小资料范围、把问题拆开再问。 |
| 后台异常 | 后台任务出现异常，本次资料问答没有完成。停在相应执行步骤。请稍后重试；若持续失败，请联系管理员。 |
| 排队过期 | 后台任务等待时间过长，本次还没有开始检索资料。请稍后重试。 |

取消仍单独提示已取消；病历索引建立/更新的既有具体提示保留。

## 时长耦合核对

全仓检索 Source QA 引用、deadline/timeout/lease/heartbeat 和 180/180000；检查实际调用路径，避免将无关的字数、候选数、OCR、临床审查或备份时长一起修改。

| 项目 | 结论 |
|---|---|
| 冻结合同及 worker 运行计时 | 共享 360 秒；`run_source_qa_job`、`execute_source_qa` 从冻结合同建立截止时间 |
| 普通排队过期 | `dispatch` 从冻结 deadline_seconds 判断；新请求 360 秒，排队与执行各自沿用既有起点 |
| worker 过期/租约/心跳 | Source QA 以 token + deadline_epoch 保证执行归属；dispatch/reconcile 按该截止时间失败，不自动重跑。checkpoint 更新心跳；不存在另一个固定 180 秒租约 |
| ARQ 外层 | `WorkerSettings.job_timeout=1800`，大于 360；reconcile 每 15 秒；无需改变 |
| 病历恢复 | Source QA 改用持久化截止时间 + 5 秒；其他 engine 保持 305 秒 |
| 病历 deadline 覆盖 | 默认 360，可显式设置 60–360；不改部署环境变量 |
| material_budget | `max_run_seconds=900` 不变；问答取 `min(360, remaining)`，HTTP 调用也受剩余时长限制；其 token/次数/检索预算不变 |
| SSE / 病历 stream_states | 0.5 秒保活/轮询，直至终态或客户端断开；没有固定 180 秒整次等待上限 |
| 前端轮询 | 每 3 秒读取终态，无整次问答等待上限；45 秒心跳提示只提示刷新，不取消任务；Source QA 投影独立于 Pi 心跳判定 |
| Nginx | `proxy_read_timeout 300s` 是两次读取间的无数据超时；0.5 秒 SSE 保活使其不截断 360 秒任务，无需改全局代理 |
| 模型 HTTP | `chat_stream_timeout_seconds` 默认 120 秒为 httpx 每次读取无数据超时；整个生成仍受 Source QA 总截止时间约束，无需改全局设置 |
| 检索子截止时间 | gateway 默认/最大 3.5/8 秒及可选病历检索覆盖属于检索预算，维持原值，不随问答总时限扩大 |
| 测试 180 | 原默认断言/病历 mock 改为 360；组合 deadline 测试使用共享常量。候选 limit=180 不变；历史冻结时限 180 的兼容性测试刻意保留 |

## 验证

- 新增 `test_source_qa_deadline_failure`：9 项通过，覆盖队列/运行过期、worker 上限、病历覆盖、material_budget、四种超时步骤、分原因提示、普通发布/SSE/历史一致性及病历失败保持 withheld。
- `scripts/acceptance/run_platform_acceptance.sh`：1843 项，失败 0，错误 0，跳过 0，退出码 0。日志 `/tmp/sqatime-acceptance-ready.log`。
- 最终 `scripts/test-all.sh`：退出码 1；unittest 执行 14166 项，失败 0、错误 1、跳过 114，唯一错误为下述基线能力目录覆盖遗漏。日志 `/tmp/sqatime-full-final.log`。114 项既有跳过未被改为通过或删除；平台验收仍严格零跳过。
- 脚本因后端错误未进入 HMAC 段，随后按同样命令单独运行 HMAC proxy 测试：3 项通过，退出码 0；日志 `/tmp/sqatime-proxy.log`。
- 前端 `SourceQaSources.dom.test.tsx`、`SourceQaProgress.dom.test.tsx`、`source-qa-first-turn.test.ts`、`PatientRecordAnswer.dom.test.tsx` 均通过；`tsc --noEmit --incremental false` 退出码 0。日志 `/tmp/sqatime-front-final.log`、`/tmp/sqatime-tsc-final.log`。
- Node 来源合同测试：3 项通过、0 跳过；日志 `/tmp/sqatime-node-contract.log`。
- 初轮暴露新增测试夹具缺少病历身份字段及独立工作树缺少 Agent Runtime 的 ajv 依赖；修正夹具、临时链接完整依赖后，全量平台验收重跑通过。未修改生产依赖声明。
- 测试隔离日志位于 `/tmp/sqatime-acceptance-ready-isolation`、`/tmp/sqatime-full-final-isolation`；最终非本机网络访问日志均为空，数据库连接只包含对应独立测试库。
- 清理完成：本次创建的 7 个 `source_qa_deadline_*_test` 数据库均已删除，再查询剩余为 0；删除前活跃连接为 0。backend `.venv`、frontend `node_modules`、agent-runtime `node_modules` 三个临时软链均已删除，主仓依赖目标未改动。证据 `/tmp/sqatime-cleanup.json`。测试及清理 DSN 均带 `postgres:postgres`；清理连接仅使用本机 `postgres` 管理库。
- `git diff --check` 通过；HEAD 不变、index 未暂存，未触碰原有 `.codex-out/`。

## 唯一阻塞：基线能力目录覆盖缺项

`tests.unit.test_runtime_capability_catalog.PolicyTests.test_all_registered_keys_are_covered_and_new_keys_fail` 报错：

```text
uncovered catalog source keys: {"contract_revision":null,"environment":"code","item_id":"agent_admin.structured_create","source_id":"frontend_navigation"}
```

只读核对：从基线 SHA 的 Git blob 直接读取 `frontend/src/lib/product-capability-registry.json` 与 `backend/app/services/runtime_capability_catalog_policy.json`，前者已经注册此项，后者匹配条目为 0。本次未修改这两个文件、目录服务/来源检查器及失败测试；相关路径 `git diff --exit-code HEAD` 返回 0。单独运行该测试也复现同一错误。证据 `/tmp/sqatime-baseline-catalog-proof.json`、`/tmp/sqatime-baseline-catalog-test.log`。

该问题属于能力目录政策治理，越出本次时限/失败提示范围。未补造目录裁决、移除前端入口或弱化测试。要达到用户要求的 `test-all.sh` 全过，需另行授权修复这一基线目录遗漏；本次不能宣称 READY。

## 边界

Now：上述时限与提示修复及要求的离线验收。

Later：与后续大功能一起部署；真实服务变慢情况下的现场验证。

Not needed：改模型、token 上限、检索预算、证据门、核验规则、全局代理/模型超时或基础设施。

没有写 `pharmacy_review`，没有重启服务、调用真实模型、SSH、commit/push 或部署。
