# 普通 Chat / QFO 本地 main 合入检查

## 范围与版本

用户授权当前应合入的实现提交并合入本地 main；不推送、不部署、不重启、不迁移数据库、不再调用模型。

- 实现起点 `90c83838efda5b4ca506beee0f8dcbbce20b354c`，源分支 `codex/medical-kb-main-integration-20260909`。
- 最新 `git fetch origin main` 为 `87c771dfcfbc14b55797a04421479d569af959f1`，origin `https://github.com/SepheTT/yxdp2.git`。
- 合并前本地main `0d1509e371899b19f1787b811121ed52ae8ce142` 是远端main祖先；候选包含远端main，增加29个提交，无分叉。
- 保留回退引用 `codex/backup-main-20260911-localmerge`、`codex/backup-candidate-20260911-localmerge`。
- 独立验证工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-main-local-20260911`，不在运行目录构建或切分支。
- 实际main仍被锁定归档工作树 `/Volumes/KIOXIA1T/yxdp2-cold-archives/worktrees-20260904/live/yxdp2-middle-deploy-main-20260902` 占用。它没有tracked改动，仅3份未跟踪历史同步报告。先保留其原HEAD及文件，将归档HEAD切为同提交的detached状态（不删除归档锁），再在独立验证树检出main并正常快进；避免改写归档内容或强行更新一个仍被检出的分支。

## 补齐内容与实际检查

已提交TypeScript源码对应12份tracked dist修改和6份新增编译测试文件未提交。独立检出后，以既有锁定Node22.19.0 / TypeScript重新编译：120份dist文件与运行树逐文件完全一致（`diff -qr`无差异）。本次补齐提交，避免启动陈旧dist；不手改JS。

一并保存4份已有报告增补、1份独立实施复核。它们描述历史轮次；最新业务结果见 `ten-drug-root-cause-closeout-2026-09-11.md`。不提交或删除模型捕获、历史evidence、密钥、环境、数据库、`.review-build`或Next缓存。原主工作区、B1/B1.1不改动。

本轮实际验证：

- Runtime独立编译成功，完整产物等于当前运行版本。
- Python10个相关模块144项通过；完整证据视图、审核约束、原生组合、修订与完成检查。
- Node5个相关文件52项通过；协议、预算、截断、调度恢复与局部完成。
- 前端4文件通过：DocumentGroundedAnswer 27、assistantTurnView 39、document-grounded-chat 20项内部断言，加pi-chat-activity 6项；外层TAP9条不重复累计。
- Next生产构建、类型检查、55页静态生成成功；保留现有SWC/Browserslist提醒，未升级依赖。仅验证树临时输出，未替换3000资产。
- 数据合同差异静态核对：原 `init_pg_tables` 的 `ck_assistant_finalization_kind` 升级保留旧v1并加入4种v2；JSON schema同批包含。没有执行初始化或迁移。
- 开始检查3000 / 8000 / 8091健康，PID34097 / 33800+34746 / 33955；合并后核对相同进程。

原始检查日志及最终Git/服务核验：`/Users/ryan/Downloads/yxdp2-main-local-merge-20260911.tihYbW`。没有重跑E-real，复用上批原题/失败对照/普通追问实际记录，不把本地测试当新业务成功。

## 限定结论

原十药已正式逐项回答且有有效Review和来源；补读对照仍未读齐必要条件，并且Review推理耗尽单次输出、无标准审核结果。合入不代表这些问题已修好。

**READY：保留已知问题的本地测试版本集成。** 不代表稳定医学产品、领域D、生产发布或远端推送。最终必须实际快进本地main，最终SHA另存 `merge-result.json`，不是停在本报告。

Now：补齐编译产物/必要报告，正常合入main并核验服务未受影响。

Later：补读完整性与审核终结稳定性；远端推送单独明确操作。

Not needed：新增业务改造、词典、模型重试刷分、PR/CI、部署、切换现有3000运行目录。
