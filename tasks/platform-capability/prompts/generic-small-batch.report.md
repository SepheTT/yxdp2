READY

五项修复及所要求的离线验收完成；现有业务数据与服务均未变更。

# 通用小缺陷批次

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-smallfix`
- 分支：`fix/generic-small-batch`
- 原始 HEAD / 与当前 origin/main 的共同基点：`fe2bffdd4ef7618feaeee8f746a7c75b555aea10`
- 目标：修复普通运行取消、失去心跳的孤儿运行、KB 上传健康误报、英文说明书身份抽取、正文被误过滤导致的页覆盖缺口。
- 完成条件：各项回归通过；平台离线验收全过；仓库根全量测试完成且无失败/错误；不修改业务库、不调用真实生成模型、不重启业务服务、不 commit/push。

## 已修复与原因

| 问题 | 原因与修改 | 验证 |
| --- | --- | --- |
| general 运行取消 | 路由明确拒绝 general；default 循环未读取持久取消意图。改为复用 `request_cancel_cascade`，只允许拥有者或管理员操作；运行列表移动端和桌面端同步允许 general 取消，保留身份和状态限制；queued 原子收尾，running 在模型返回、每轮、每个工具及最终收尾前检查。重复请求/终态不再启动取消。workflow 的 `CANCELLED` 异常在通用保存层归为 cancelled，事件显示“已取消”。 | running/queued/终态、ACL、模型返回后停止、无工具模型返回后停止、workflow 取消收尾回归；既有取消和终态竞态测试。 |
| 孤儿运行 | 原清理只看总运行时长，且主要在启动触发。通用执行全过程每 15 秒续写心跳；default 每个边界、旧 deep_agent 每轮、deep 工具运行每次进度事件额外续写。启动扫描和每 60 秒周期扫描使用同一清理函数；scheduler 删除重复的按总时长清理，复用该函数。普通 running 按 `COALESCE(last_heartbeat_at, started_at, created_at)` 判定，UPDATE 再校验状态/心跳，避免覆盖并发完成或续心跳；只标 failed，释放已有定时任务 lease。 | 独立测试库实际 SQL：空心跳、11 分钟无心跳被收尾，开始于 4 小时前但当前有心跳的运行保留，终态保留，重复扫描无副作用；并发续心跳胜出时不写失败事件。 |
| KB 上传误报 | `_is_worker_alive` 只检查 `arq:queue:health-check`，还丢失 Redis URL 的认证和 DB 索引；专用 worker 的队列是 `arq:kb_ingest`。复用 KB enqueue 的健康函数，检查专用/兼容队列的 TTL 健康键，完整使用 Redis URL 并关闭连接。 | 专用队列、兼容队列、无 worker、完整 URL 与连接释放回归。 |
| 英文说明书产品字段为空 | 旧抽取只匹配中文字段标题。增加首页英文品牌/注册符号、括号通用名、剂型、带标签的规格列表、Distributed by / Manufactured for / Manufactured by。保留原文定位证据；已有中文值与中文歧义不被英文覆盖；剂量叙述不作为规格；多个候选保持未知。抽取器版本 `document_identity/v4`。 | 合成英文首页、共享规格单位、持有人与生产商区分、英文歧义、中文保持、后续正文不冒充首页、原有中文与定位回归。 |
| Lipitor 第 24 页无 chunk | 原 PDF 有成分、分销商正文，不是纯版本页；保存的 IR 将该页 11 个单元标为 header、1 个标为 footer，全部被投影策略排除。MinerU 的 header/footer 角色不能单独证明应排除：只有位于页边缘且跨页重复或明确为行政信息的单元保留该角色；其余按正文走原有来源身份校验。 | 保存的原始 OCR + 原 PDF 在内存重建：第 24 页为 10 个正文、1 个 header、1 个 footer；10 个正文均 `ocr_accepted`，Projection v3 生成 10 个 chunk，包含 Inactive Ingredients 与 Viatris 分销商。全程无重解析调用、无写库、无激活。另有合成页误标与行政 footer 回归。 |

配置：`GENERAL_RUN_STALE_HEARTBEAT_SECONDS` 默认 `600`，最低 `60`；无心跳时用 started_at/created_at 作为初始宽限期。孤儿运行的 `error_stage` 和 `error_text` 均写“服务重启或进程中断，运行已终止，可重新运行”，事件保留 `reason_code=heartbeat_timeout`。queued 的 2 小时既有期限和批量/表格任务既有活跃判定保留。

## 现场证据与范围

业务库只读连接显式使用 `default_transaction_read_only=on`，每次连接先执行 `SET default_transaction_read_only=on`。当前读取时，指定 `c386139d-877b-42ff-a8c1-5cb0c59e8b06` 已是 failed、last_heartbeat_at 仍为空；不把历史 running 描述为当前状态，也未取消或回写该运行。

英文说明书抽取修复不修改已有身份卡。第 24 页证明了通用角色误标问题，因此未将审计结果改成“有意排除”。已有激活的解析/检索结果也未替换，部署后仍需要显式重建受影响文档才能更新线上检索结果；本次只交付代码与离线验证。

未修改 `backend/app/services/material_blocks/`、病历检查执行器、病历图流程、业务模型配置或运行数据库。不使用任何被禁止的模型或 provider；不读取/打印 `.env`。保留原有未跟踪 `.codex-out/`，未 stage、commit、push。

测试兼容修改有三处：批量测试夹具将虚假的 `created_at='fixture'` 改为合法时间；既有 janitor 单测改为验证带 RETURNING 的原子更新；异步失败结果单测的数据库 mock 补上最终取消意图读取，避免把该读取错当作终态 UPDATE 的返回值。

## 实际执行的验证

- 各项新增回归及邻近既有单测：74 项，全部通过，零跳过。日志 `/tmp/generic-small-unit-final74.log`。
- 平台离线验收：234 项，全部通过，零失败、零错误、零跳过。日志 `/tmp/generic-small-acceptance-final.log`。
- 冻结代码后的仓库根全量：`scripts/test-all.sh` 返回 0；backend unittest 报告 13,050 项，零失败、零错误、114 个既有跳过（599.099 秒）；HMAC proxy pytest 3 项通过。日志 `/tmp/generic-small-full-closure.log`。
- 全量跳过原因包含显式 PG 集成 opt-in、私有历史夹具缺失、Docker 烟测未开启、沙箱不提供 OS ps 元数据，以及已退役合同。没有将这些跳过项目算作通过。本批新增取消/清理回归、实际 SQL 和平台验收均无跳过。
- 追加收尾回归：新增 18 项 + 异步失败保存既有单测，共 19 项通过；日志 `/tmp/generic-small-closure-regression.log`。
- 前端状态/取消提示单测：7 项通过；`tsc --noEmit --incremental false` 通过；未宣称浏览器真实验证。日志 `/tmp/generic-small-frontend-status.log`、`/tmp/generic-small-frontend-tsc.log`。
- `git diff --check` 通过。

最终验证使用独立数据库：`generic_small_batch_20261008_test`、`generic_small_batch_acceptance_20261008_test`、`generic_small_batch_closure_20261008_test`。较早修正夹具期间的全量尝试使用 `generic_small_batch_full_20261008_test` 与 `generic_small_batch_final_20261008_test`；前者有旧 mock/时间夹具错误及修改中源码定位错误，后者在夹具补全后中止重跑，均不作为最终通过证据。测试库均由测试启动器创建；PG_DSN 自动隔离到对应 TEST_PG_DSN，Redis 为测试进程自己的随机端口，不使用业务 Redis/Qdrant。

执行方式：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/generic_small_batch_closure_20261008_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/test-all.sh

TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/generic_small_batch_acceptance_20261008_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh
```

Now：以上五项代码修复、离线回归与报告。
Later：用户另行授权部署后，显式重建已有受影响文档/身份卡并做真实接口验证。
Not needed：新基础设施、全局模型策略改动、重启服务、业务库修复、病历读取路径改造、commit/push。
