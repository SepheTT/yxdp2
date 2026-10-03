# 样本 1/4/5 真实验收（已准备，未执行）

运行者在 sandbox 外手工准备本地 manifest。不要把真实 ID、路径或病历内容提交到仓库。
`BATCH_ACCEPTANCE_TOKEN` 是实际检查用户的 token；`BATCH_ACCEPTANCE_PG_DSN` 是操作者提供的 loopback DB DSN。脚本不读取 `.env`；数据库连接只执行 read-only 事务，模型执行仅来自显式 `--execute` 的正式 HTTP 启动。

正式前置条件：单份 skill **已经发布**，匹配的 V2 批量包装 **已经发布**。单份发布前的人工管理员事实/原文定位验收批准必须由人完成。脚本只读取已有批准及审计，不调用 approve/publish，也不会把试跑自动转成正式。不存在合法批准或匹配包装时会 fail closed。按 v1，管理员未发布批量包装试跑仍使用已发布子 skill；未发布子 skill 批量 Later。

Manifest 形状（只含资源身份和冻结锚点；三个 sample 必须依序 1/4/5）：

```json
{
  "skill_id": "...", "skill_version_id": "...", "child_content_hash": "...",
  "wrapper_version_id": "...", "wrapper_content_hash": "...", "focus": "",
  "samples": [
    {"sample": 1, "encounter_id": "...", "version_id": "...", "single_run_id": "...",
     "context": {"file_sha256": "...", "parse_run_id": "...", "version_revision": 1, "generation_id": null}},
    {"sample": 4, "encounter_id": "...", "version_id": "...", "single_run_id": "...",
     "context": {"file_sha256": "...", "parse_run_id": "...", "version_revision": 1, "generation_id": null}},
    {"sample": 5, "encounter_id": "...", "version_id": "...", "single_run_id": "...",
     "context": {"file_sha256": "...", "parse_run_id": "...", "version_revision": 1, "generation_id": null}}
  ]
}
```

优先填同一固定版本/关注范围的既有单跑 ID。只读复核既有批次：

```bash
backend/.venv/bin/python scripts/batch_check_acceptance.py --manifest /private/tmp/batch-acceptance.json --batch-run-id <parent-id>
```

允许真实执行后，新建本三例正式批次（缺少 single_run_id 时逐例先建单跑基线）：

```bash
backend/.venv/bin/python scripts/batch_check_acceptance.py --manifest /private/tmp/batch-acceptance.json --execute
```

失败隔离：先准备三个既有单跑基线，再使用不匹配的第二项版本输入。该负例不作废、不转移任何真实病历；验证第 1/3 子报告保存，第 2 安全失败。因该父含不匹配资源，不输出父医学汇总，以只读账本及各合法子报告证明隔离；PG 合同另覆盖真正撤权后的详情/导出阻断。

```bash
backend/.venv/bin/python scripts/batch_check_acceptance.py --manifest /private/tmp/batch-acceptance.json --execute --failure-isolation
```

继续：在独立测试执行进程中，第一项提交后手工中断/暂停父执行；不要重启整套服务、修改真实病历或把仍 running 子强行改为失败。等待实际子终态后：

```bash
backend/.venv/bin/python scripts/batch_check_acceptance.py --manifest /private/tmp/batch-acceptance.json --batch-run-id <parent-id> --execute --continue-batch
```

脚本对已成功 ledger 项核对 child ID、canonical report hash 和模型 audit 数均不变。不自动重跑已保存 partial/not_completed 报告。S3/S4 PG 测试已单独覆盖成功子/未记账故障点、仍 running 子等待和双继续。

输出只有聚合数：完成程度、事实/引用/问题/阻断/未检查数、父模型次数、逐份调用数/token/耗时及比值、未知 usage 数。不会输出患者内容、资源 ID、token、SQL 行或异常正文。token/耗时 >20% 仅标记需诊断，20% 是 v1 建议阈值，不能当已确认的临床质量门槛。unknown usage 时不声称成本完整可比。

人工复核仍需打开权限允许的三个子报告，对照同冻结单跑：事实真存在，页/原文定位正确，无跨病例引用，台账覆盖及未检查标注一致，basis 来源可查，材料预算上限一致。医学结论差异交药师判断。自动聚合通过不等于临床准确，也不等于人工事实验收已完成。
