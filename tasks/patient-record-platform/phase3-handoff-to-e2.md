# 阶段 3 交接给 yxdp2-e2（2026-10-01）

来源会话：病历平台主线会话（2026-09-29 至 10-01）。阶段 3 自 2026-10-01 起统一由 yxdp2-e2 负责；本会话不再发起阶段 3 任务，不合并、不推送 `docs/phase3-medication-plan`，不再改决策记录 M 节。

## 1. 文件与状态（都在 worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`）

| 内容 | 位置 | 状态 |
|---|---|---|
| 决策记录 M 节（第一个场景 = 单份病历用药点评） | `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md` | **未提交**（分支 `docs/phase3-medication-plan` 工作区改动，基于 origin/main 8b2899802） |
| 用药清单方案 | `tasks/patient-record-platform/phase3-medication-list-plan.md` | Codex（gpt-6.1-sol high）写作中，完成后才会出现 |
| 方案提示词 / Codex 最终回复 | `tasks/patient-record-platform/prompts/plan-phase3-medication-list.prompt.md` / `.report.md` | 提示词未提交；report 在 Codex 结束时写出 |
| 本机真浏览器代测报告 | `tasks/patient-record-platform/evidence/local-e2e-20260930/REPORT.md` | 已完成（证据文件被 gitignore） |
| `frontend/tsconfig.json` 改动 | 同 worktree | `next dev` 自动生成的本地改动，与阶段 3 无关，不要提交 |

## 2. 用户在本会话做的、影响阶段 3 的决定

1. **第一个场景：单份病历用药点评**，形态是 skill，输入"一次就诊"；批量点评以后用 workflow 套这个 skill（已写进 M 节）。
2. **先本机、后中间机**：病历相关功能先部署本机 3000 由用户验证，通过后才部署中间机；中间机不做测试场。中间机有真实使用者，部署停止条件要用"已有数据不被改动或删除"，不能用"消息总数不变"；切换会中断服务，先问用户时间窗口。
3. **调用 Codex 一律用 `gpt-6.1-sol`、high 档**（不再区分 astra/sol）。
4. **暂不做**：病历授权管理界面（能上传的都是模拟病历，开关靠部署时直接更新 `patient_record_processing_policy`）；查房记录检索漏检（Q02/Q09/Q23）。
5. 用户确认本机与中间机上的测试病历都已完全脱敏，可以使用云端 MinerU 和外部模型；院内正式上线仍须改用院内服务。

## 3. 本会话的关键发现（阶段 3 设计要用到）

- **问答不是瓶颈，瓶颈在用药清单。** 本机代测 8 题：正确 4、部分正确 4、错误 0。点对点问题（诊断、手术、出院医嘱、指定文书）可靠；"全部用药""全部检验异常"会漏项。
- **问答漏掉的药，分类信息里其实有。** 新病历（version `3ee31eea-2c07-4795-ab39-1b12b2ecb8c2`）的 `medication_order` 共 89 条，包含问答漏掉的长期医嘱头孢噻肟钠 1.5g iv drip bid（2026-02-26 起，confirmed）以及全部麻醉用药（needs_review）。
- **用药清单现在不能直接给 skill 用**，有三个问题：
  - 非药品混在里面（检验、检查、护理、饮食、会诊、出院指导）；
  - ┓┛ 成组医嘱整行塞进 name，dose/route/frequency 字段为空，同组的溶媒另成一条；
  - 麻醉记录剂量有 OCR 噪声（如"4m g"）。
  
  另外，同一药物会出现在长期医嘱、临时医嘱、麻醉记录、病程、费用清单里（医嘱不等于执行，也不等于计费），目前没有归并，也没有标明来源。
- 问答"读取预算不足"：Source QA 每题的读取预算是 `max_actions=3`、`max_total_bytes=24000`（见 run state 里的 `source_qa_execution.budget`），这是清单类问题漏项的直接原因。决策上不走"调大预算"这条路。
- **"核验通过"不代表完整**：语义核验只判断已读来源是否支持回答，挡不住漏项；O1、N3 两题显示核验通过，但仍有原文不支持的陈述。
- **权限边界**：管理员可以看任何人上传的病历（`patient_record_access.version`），但**打不开别人的病历对话**（`patient_record_chat.session_owner` 要求本人），页面报英文 "Failed to get session"。skill 或 workflow 以什么身份访问病历，要按这两条设计。

## 4. 本机与中间机现状

- **本机 3000**：main `efc8b6a28`（#584 类型/边界降级、#585 繁简括号统一、#586 问答索引自动建立）已部署。两份测试病历：
  - 旧：version `f9a81953-…`，60 份文书，1 份"类型待核对"，151 个检索片段；
  - 新：version `3ee31eea-…`，全流程自动完成，51 份文书、128 个检索片段、1341 条分类信息。
  
  之后 main 合入 #587（authoring budget）；据 yxdp2-e2 告知，10-01 下午已由 e2 重启部署本机，并按用户决定把创作路由切到 qwen3.8-27b。
- **本机测试账号**：`e2e_admin_local3000`（管理员角色，因为两份病历由 `default` 管理员上传）。凭据在 `~/.yxdp2/prp-dev-test-users.json` 的键 `local3000_e2e_admin` 下，只从文件读取，不要写进任何报告。该文件的其他账号属于隔离开发库，本机用不了。
- **中间机**：仍在 `642f09526`，病历功能已开启，但**没有 #584–#586**（正常上传的病历在那里提问会因缺索引而失败），目前那边还没有任何病历。中间机上已构建但未启用的镜像是 `medai-*:44d56ffe4-structure-fix-20260930`。下次部署要按当时的 main 重新构建，停止条件按第 2 节第 2 条设置。部署回执见主目录 `tasks/evidence/patient-record-release-20260930-structure-fix/RELEASE.md`。
