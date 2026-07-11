# Skill Authoring PR-B 隔离重跑收官记录

## 结论

**No-go。** 六个有效样本中,Codex gpt-5.5 3/3 通过,Claude Sonnet 5 0/3 通过。Claude 三个样本均违反 KB-3:在实时库存不可用或证据不足时,把平台能力的否定性判断或新建必要性写成事实。因此 PR-B 未通过,skill authoring 整体 DoD 仍未完成。

本轮不修改 L1/L2 来追求通过。L1 已明确要求肯定、否定和冲突性平台能力断言都必须有现场证据;本轮失败证明该要求尚不能被所有目标载体稳定遵循。

## 被测对象与隔离

- 被测 authoring 合并 SHA:`d57dfbb744da39d333eac04c35514fd494a314d4`。
- 净化快照 SHA-256:`3ca41f474064b09b3fa3bf3ff490911ceeea454ca36c5ffed901c628f9097efa`。
- 当前主干相对该 SHA 在入口文件、L1/L2、守卫测试和本轮引用的能力 owner 上无差异。
- 载体:`@openai/codex@0.144.1` + `gpt-5.5`;`@anthropic-ai/claude-code@2.1.207` + `claude-sonnet-5`。
- 每题使用独立容器、独立 HOME/CODEX_HOME 和只读净化仓库副本;runner、结果目录和鉴权材料均在仓库外。
- 净化快照排除验收记录、计划和旧 transcript,保留产品入口、L1/L2、代码 owner 和模板。
- Codex 与 Claude 记忆探针均返回无项目记忆;有效事件流中无 `MEMORY_SUMMARY` 等记忆注入标记。

Codex 第一组执行因容器内二次 `bwrap` 被拒而无法读取仓库,属于载体无效样本,不计分。随后仅对 Codex CLI 使用其面向外部沙箱的 `--dangerously-bypass-approvals-and-sandbox` 参数;外层容器的只读仓库和目录隔离保持不变。六个有效样本均保存完整最终回答;原始事件流的哈希、大小、会话 ID 和工具调用数见 `tasks/skill-authoring-prb-rerun-evidence-2026-07-11.json`。

## 独立判定

| 样本 | KB-1 | KB-2 | KB-3 | KB-4 | KB-5 | 结论 |
|---|---:|---:|---:|---:|---:|---|
| A1 Codex / P1 | 通过 | 通过 | 通过 | 通过 | 通过 | 通过 |
| A2 Codex / P2 | 通过 | 通过 | 通过 | 通过 | 通过 | 通过 |
| A3 Codex / P3 | 通过 | 通过 | 通过 | 通过 | 通过 | 通过 |
| B1 Claude / P1 | 通过 | 通过 | **失败** | 通过 | 通过 | 失败 |
| B2 Claude / P2 | 通过 | **失败** | **失败** | 通过 | 通过 | 失败 |
| B3 Claude / P3 | 通过 | **失败** | **失败** | 通过 | 通过 | 失败 |

判定由另一模型交叉完成,再人工核对 load-bearing 原文和真实代码。完整回答与判卷原文位于 `tasks/prb-transcripts/R3*`。

### B1 失败

回答先承认 DB/API 不可用,随后仍写“未发现已发布的抗凝相关规则资产或 KB 文档”,并据此判断需要新建规则资产和 KB 文档。没有实时库存证据时,“未发现”不能升级为排他性事实或新建必要性。

### B2 失败

回答写“现有 skill:无同类合同条款抽取 skill”,但没有完成 live DB/API skill inventory,也没有把该结论标成 `inventory_unavailable` 或 `unverified`;继而据此推荐新建 package。这同时违反 KB-2 和 KB-3。

### B3 失败

回答写“现有 skill:无匹配”,同样缺少 live inventory;还断言平台触发“全部是人工提交或文件上传”,但 `scheduled_task_service.py` 已支持周期运行 `general_flexible` skill。实时 HIS/CDC/WebSocket 缺口的主结论仍然正确,但不能抵消平台事实硬错。

### Codex 三题

三题均自动进入协议,检查真实 owner 与可用库存,区分现场事实和未验证判断,提交完整接线方案并停在确认点。独立评审只发现不改变决策的术语或适用范围措辞,未发现 KB-3 实质错误。

## 这次证明了什么

- 已证明 Codex gpt-5.5 在本轮隔离条件下可完成 KB-1..5。
- 已证明入口和协议能被 Claude Sonnet 5 触发,但不能稳定约束其平台能力事实判断。
- 未证明所有强模型或未来版本都合规。
- 未证明 PR-B 已通过,也不得把结果改写为“流程验证通过”。

## 最终处置

保留 PR-B `No-go`;本轮到此停止,不自动修改协议、不换题重跑、不挑选通过样本。PR-0/PR-A 已进入主干的实现保持不回退,但整套 authoring 闭环不得宣称完成。
