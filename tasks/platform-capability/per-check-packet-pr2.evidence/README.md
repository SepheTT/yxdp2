# PACK-PR2 证据与本机真实验收

离线日志只使用合成资料。`inventory.json` 是生产 8000 的只读能力清点，不是本分支的真实运行结果；未重启生产服务。

本会话不能写入 `~/.yxdp2`，因此未启动 8017、未创建草稿、未发真实模型请求。以下脚本供 Claude 在本机完成剩余验收，不代表已经执行。

## 执行前缺口

- 用药技能 `2b37e769-dfcf-42e3-8e2c-32dddb510e1c` 的指定基准草稿版本是 `b4407a2e-1636-4a59-b1a9-a47032c681d7`。当前四项均缺 `input_scope` 和 `source_quote`。只增加 `packet_execution` 会被现有 PR1 声明校验拒绝。须先取得这些字段的确认来源和允许的草稿变更范围；脚本不自动补写。
- 需提供一个已确认表格对象输入、已声明 `packet_execution` 的未发布测试版本 ID。脚本只输入合成设备对象，不自行创建或发布技能。
- `manual-reference.json` 复用 #862 的 s4 对象哈希与人工标签；新运行前要在私有目录复核原始对象顺序、原文代次、范围依据。对象 2、7 必须继续，不能用“有台账”代替实际交付和逐项医学审查。

## 运行

在具备私有目录写权限的本机，先确认 8017 空闲，并通过主仓既有启动包装加载配置：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-packpr2
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/scripts/dev/run-with-local-env.sh \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  tasks/platform-capability/per-check-packet-pr2.evidence/run_real.py \
  --table-skill-id <已确认技能ID> --table-version-id <已确认未发布版本ID> \
  --record-base-version <具备已确认PR1声明的基准草稿ID>
```

包装继承 `STUDIO_USER/STUDIO_PASS`，不要输出其值。脚本仅启动、关闭自己创建的 8017 后端进程：隔离 agent_runtime schema（本次 Python 执行路径不启动 Node runtime）、Redis DB 13 和评估捕获目录，不重启 8000/3000。执行前应确认 Redis DB 13 未被其他任务使用；不清空 Redis 数据。

患者原文、流、台账、模型响应、后端日志及导出工作簿只写到 `~/.yxdp2/record-packpr2-20261010`；生产持久 artifact 沿现行 storage owner 保存，入口额外要求其 STORAGE_ROOT 位于 `~/.yxdp2` 内，否则首次模型调用前停止。保留原 owner 的源缓存寻址，避免为隔离验收换错原文目录。工作区捕获仅有哈希、调用编号和整数 token 统计，工作区 `real-summary.json` 仅含机制计数。脚本首先检查私有目录权限；失败不转存到工作区或 `/tmp`。

两次 `studio_eval` 都走生产 `preview-stream` 保存/交付路径。新用药草稿带“测试资料 Claude 代确认”标签，仅添加 packet 策略声明，核对基准未变且未发布。已有提交标记会阻止整套重放；失败后先私下核对是否已发模型请求，不盲目重跑。首次模型调用前的环境故障，可修复后人工移除未调用的提交标记并重新运行一次。

## 人工验收

1. 私下核对父 run、版本指纹、输入代次及无子 run；公共封存有效，API 与数据库矩阵相同，artifact 可下载并打开。
2. 逐包核对实际发送窗口与依据定位，特别是 s4 对象 2、7 的原文、四项结论；区分技术完成、需人工、未启动，不把 HTTP 200 当作结论完成。
3. 检查范围外对象沿用 host_scope，对象 2、7 未被排除；对象 3 的不确定性保持人工参照。
4. 从私有审计统计 HTTP 次数、逻辑调用、输入 token、耗时与纠正次数；与用户给出的 #862 s4 29 次/188 秒对照。对照须确认同一原文代次和模型路线，不能只比数字。
5. 不发布任何版本；只将脱敏计数和人工结论补进中文报告。
