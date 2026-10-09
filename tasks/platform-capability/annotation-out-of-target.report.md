# AI 批注越栏修复

**PARTIAL**：越栏修复、离线验证与清理完成；用途栏邮件“超出能力范围”的语义未充分核验，真实调用额度已用满。

分支 `fix/annotation-out-of-target`；开始 HEAD / 本地 origin/main 均为 `f3e9b73c6`。目标：合法提交中的越栏主批注不再导致整栏失败，保持其他校验。

已证根因：input 的主批注落在 input、purpose、output；output 落在 output、purpose，越栏 purpose 引文对应邮件要求。另观察到空关联引文、越栏 required_information，这些仍按原规则拒绝。

修复按 section/step_id/field_key 匹配 target.fields，越栏逐条丢弃；去重前计数写入 attempts 的 `out_of_target_dropped`。全部丢弃仍 completed/model_analyzed，沿用无意见展示。提示明确只批注本栏、信息需求只定位本栏，无合法关联引文用空数组。strict schema、单次 submit_annotations、原文定位、must_fix 降级及模型/预算/证据门均保留；被丢弃批注的伪造关联引文仍失败。无 UI 文案变更。

| 栏目 | 改前 | 最终提示版本 |
| --- | --- | --- |
| purpose | completed，有邮件问题 | completed，2 条建议，仍有邮件定位 |
| input | 首次空引文 schema_error；重复时 location_mismatch | completed，2 条建议 |
| output | location_mismatch | 首次缺 category 而失败，同版本重试后 completed，3 条建议 |

真实调用 **12/12**：改前 4、首次提示修订 3、最终修订 3、output 重试 1、purpose 安全分类核对 1，无 transport 重试。最终逐栏 3/3 完成，最终提示首轮 2/3，不能称一次成功。最后邮件批注类别为 output_format/human_followup；宽关键词与类别不足以证明“超出能力范围”的语义。没有用建议升级为平台必改。

复放仅通过主仓已有 `scripts/dev/run-with-local-env.sh` 加载配置，再执行本工作区脚本。只读 PG 读取逐字匹配的现存表单，经生产 snapshot adapter、exact 路由和 `_envelope` 验证；模型 `qwen3.8-27b`，任务 `general_capability_authoring_v1`，snapshot/路由保持一致。不写主库或应用 Redis；原文/响应仅在内存。安全证据：`/tmp/anatarget-fix/real-model-structure.jsonl`、`sample-form.json`、`replay-summary.json`。最终模型输出无越栏，丢弃/计数路径由隔离 Redis 单测证明。

| 验证 | 结果（日志均在 /tmp/anatarget-fix） |
| --- | --- |
| 改前 | 110 项通过；新增 7 项先出现 5 失败/1 错误 |
| 改后定向 | 129 项通过，零跳过；含新 7 项及填写页 70 项 DOM；focused-tests.log |
| 前端 tsc | `--noEmit --incremental false` exit 0；tsc.log |
| 平台复跑 | 2123 项，失败/错误/跳过均 0，exit 0；platform-final.log |
| test-all 复跑 | 后端 14449 项，跳过 114；HMAC 3 项通过，整体 exit 0；all-final.log |

首轮平台有 2 失败：缺 ajv 依赖、既有 4 秒检索门槛测得 4.056 秒。补临时依赖软链后，两组 17 项通过。test-all 首轮唯一错误为临时 schema 清理时 PG 共享锁容量不足；该类单独 10 项通过后完整复跑通过。未改测试门槛、skip、检索代码或 PG 配置。失败日志 platform.log / all.log 与复查日志均保留。

两套串行；启动连接数为平台 48/54、test-all 49/57；复跑遇到 ≥60 时按分钟等待。6 个测试库已删除、剩余 0；三处临时依赖软链已删除。各隔离日志只出现对应测试库，非本机网络记录均 0；证据 cleanup.json / suite-results.json。manifest 仅末尾追加，原分组逐组核对不变。未改主仓、重启服务、SSH、stage/commit/push；保留已有 `.codex-out/`。

结束时共享 origin/main 外部推进至 `9b4e51948`（#838）；实读增量与本修复生产/测试无重叠，交集仅 manifest 的末尾追加。未导入上游或改变 HEAD。验证基线为 f3e9b73c6 + 本修复。代码哈希已核对；诊断脚本最后只补安全分类元数据，AST/第12次执行通过，生产与测试哈希不变。

Now：越栏故障与测试闭环完成；未完成项仅上述邮件语义核验。Later：偶发 strict schema 违约的稳定性；继续明确失败及现有人工重试。不需要：新服务、模型/预算/证据门变更、引文模糊匹配或自动修复循环。
