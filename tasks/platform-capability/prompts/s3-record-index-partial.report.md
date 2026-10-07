# S3 第三轮：紧凑目录、真实交付区间与逐条降级

状态：**READY**。最终平台验收与根目录全量均通过。

工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-s3r3`。
分支：`fix/s3-record-index-partial`；基线 HEAD：`c67cb2f693525b30e3b93d25bea06f5b9d8bc17c`。

目标：仅对 `record_reading_contract=skill_loop_v1` 修复默认材料可发现性、真实交付区间核验和单条失败隔离。完成条件：s1/s4 结构回归、登记后的平台离线验收无失败/错误/跳过、根目录全量测试零失败/错误。真实模型复跑由 Claude 部署后执行。

## 真实根因

业务库每个连接先执行 `SET default_transaction_read_only=on` 并提交，再查询；只读取运行 trace、审计和回执。未执行业务工具或业务写入。

s4 `70322747-74fb-4c49-88a8-bb4c11fbc05f` 的三个事实共引用七个真实 source_ref，全部省略 subrange；七个引用都在实际交付记录中。四次 `ref_not_delivered_to_model` 分别对应以下 receipt/交付范围：

| 合成引用编号 | 数据库完整 receipt | 模型交付登记 |
|---|---|---|
| r0 | 0–469 | 80–330、138–390 |
| r1 | 0–1193 | 174–424、221–467、577–826、672–924、886–1136 |
| r2 | 0–570 | 58–309 |
| r5 | 0–2400 | 0–176 |

其余三个为 0–44、0–16、0–50，完整交付，未触发范围拒绝。r0/r1 属于第一个事实，导致该事实另记 `record_evidence_missing`；依赖这些事实的两个问题记 `issue_fact_not_verified`，旧出口因此整份 failed。

根因不是这七个 source_ref 被编造，也没有证据表明是 continuation 漏登记。两次运行 trace 均为 **0 次 record_context_compaction**。具体因果链：默认包裁剪 `text` 和 source.start/end → 数据库仍保留完整 receipt → 模型按契约示例只给 source_ref → `_record_ref` 默认解析整个数据库 receipt → DeliverySet 只允许已交付窗口 → 真实引用被按更宽范围拒绝。

还确认一个装配问题：裁剪 text 后 source.excerpt 没有同步清除，模型输入同时携带窄 text 和完整 excerpt，既重复正文，也让“模型实际看到什么”和声明区间不一致。本次移除默认包中的这份重复字段，保留独立 text 和真实定位；宿主数据库 receipt 保持完整，用于身份、哈希和原文核验。

## 首轮输入量化与历史限制

用户提到的约 41k 对应 #735 报告里的旧 s1，实际输入 41,608 token。此次指定的新 s1/s4 查到的实际首轮输入分别是 **31,740 / 29,024 token**；不能混用不同运行。

| 指定运行 | 材料消息原始字符数 | 首轮宿主估算 token | 首轮 provider 实际 token | 登记区间的窄 text 字符数 | 同区间重复的完整 excerpt 字符数 |
|---|---:|---:|---:|---:|---:|
| s1 `c81886e2-143b-4658-82f9-db55302902d6` | 53,619 | 35,447 | 31,740 | 5,458 | 22,819 |
| s4 `70322747-74fb-4c49-88a8-bb4c11fbc05f` | 47,735 | 32,210 | 29,024 | 2,840 | 10,726 |

按宿主 `ceil(serialized_request_chars * 0.5) + 512` 估算公式，材料消息自身未计外层 JSON 转义，已占可换算请求字符约 **76.7% / 75.3%**；这只是原始字符口径的下界，不能称为各块精确 token 比例。完整 excerpt 超出交付窗口的部分分别为 17,361 / 7,886 字符。

当前冻结 skill 的基础 logic_notes 为 **1,745 字符**。按当前代码重建六个基础工具加三个 S3 工具，schema 共 **6,270 字符**，约占上述请求字符的 9.0% / 9.9%；这是当前 schema 重建值，包含本轮 read_ref 扩展，不冒充历史请求实测。剩余为执行协议、结果契约、其他提示及外层转义/元数据。

历史未保存完整首轮请求或材料 JSON，无法精确分解旧 41,608 token 或指定运行的每个材料块、全部提示、schema 的实际 token。为补上观测缺口，新增 `record_initial_input_composition`：逐材料块 chars、完整 prompt/user_input chars、tool_schema_chars、catalogue_chars 和 model_message_chars。provider usage 仍是实际 token 的权威。该 trace 只记计数，不记患者正文。

## 修复内容

1. **省略区间只指已交付原文。** S3 只有 `{source_ref}` 时，先核验完整数据库 receipt 的身份、哈希、资格，再映射到已交付窗口。连续/重叠窗口可合并，中间未读空隙绝不填补。显式 subrange 不修正、不扩大；假引用和未交付引用仍拒绝。
2. **单条失败隔离。** 不合格事实移出 verified facts；依赖它的问题移出 issues。问题中伪造/未交付 KB 引用和单条格式错误也只移除该项。保留全部拒绝 path/reason，gaps 写中文移除原因与“需人工复核”；其余核验通过的事实/问题照常交付。保留问题原编号，避免台账指向另一问题；指向移除项的台账降为 not_checked。报告标 partial，经共同出口给 needs_manual。
3. **身份仍整份阻断。** 跨就诊、跨版本、parse/document 不匹配、权限撤销、取消仍 failed。真实存在却属于另一运行的 receipt 单独识别为身份错误；数据库根本不存在的假编号仅移除该项。格式失败仍沿 #735 的空事实“需人工报告”出口。
4. **冻结紧凑目录。** 每个目录对象一行，含名称、日期（缺失时为空）、页码、read_ref；优先手术、诊断，再 basics、页面等。默认目录及后续目录响应最多 24,000 字符，每页最多 200 项，有 total_count/has_more/next_cursor；翻页保持 page_size。目录快照冻结，补读期间不会改变旧 cursor 的含义。目录不含 excerpt 或可引用证据区间，也不激活 DeliverySet。
5. **按目录补读。** S3 的 patient_record_read_original 支持独占参数 read_ref，宿主映射冻结对象位置后调用原工具；多位置对象的其他页面可按 pages 补读。目录句柄不是 source_ref；只有补读真正发送给模型后，原文 receipt 才获得交付资格。
6. **所有选定页面先导航。** 在有界预取原文之前冻结所选页面，即使后面预取预算耗尽，页面仍可发现。现有覆盖台账继续按真实原文 unit/区间记账；页面目录不充当整页已读证明。
7. **用药保持完整。** 完整药品台账依旧是默认包的强制最低输入；非用药全文和长原文按预算选择。目录本身纳入 #735 的补读预留预算，不增加全局输入上限、模型调用上限或运行时间。
8. **旧版本不变。** 无 skill_loop_v1 的解析、范围默认值、单条拒绝导致报告失败及工具参数行为保持原路径。

不改 skill 内容、发布资产、模型策略、运行心跳、服务或数据库结构。额外只修正一条与已合并 #738 冲突的旧心跳测试断言，并登记到验收；不更改心跳实现。

## 合成回归

新增 `tests.unit.test_s3_record_index_partial` 共 11 项，登记至 `scripts/acceptance/offline_manifest.json`。fixture `backend/tests/fixtures/s3_record_trial/index_partial_shape.json` 只保留真实计数、区间长度和输入预算元数据；正文、药名、诊断/手术名及引用 ID 全为合成。

回归覆盖：s4 七个真实引用的省略区间、显式越界/空引用/假引用/未交付引用、坏事实与依赖问题隔离、独立正确问题保留、坏 KB 与单条格式、台账降级与编号稳定、身份/权限/取消/哈希、跨运行与假来源区别、去除完整 excerpt 泄漏、continuation 加历史压缩、500 项目录有界全量分页、目录不激活证据、旧版本严格行为。

| 结构回放 | 首页诊断 | 首页手术 | 默认药品行 | 目录首页/总数 | 目录字符数 | 合成首轮估算输入 |
|---|---:|---:|---:|---:|---:|---:|
| s1 | 48/48 | 22/22 | 21/21 | 166/166 | 20,346 | 34,136 |
| s4 | 90/90 | 28/28 | 8/8 | 191/240 | 23,333 | 31,874 |

s4 余下 49 个合成页面目录行可翻页。目录压力回放将历史 original_pages 对象数用作合成页面目录规模，不复现真实 page/unit 分布，也不把历史 unit 数宣称为真实页数；真实六块/194 对象的原文预算压力另由保留的 #735 回归覆盖。回放使用短合成提示和假工具 schema，故输入数用于预算/目录机制回归，不能宣称为部署后的实际 token 或临床效果。

## 验证

冻结版平台离线验收：**373 项，失败 0、错误 0、跳过 0**；46.871 秒，脚本退出码 0。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/s3r3_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh
```

锁测试模块单独复核：14 项通过，8.366 秒。

根目录全量：**后端 13,126 项，失败 0、错误 0、环境条件跳过 114；HMAC proxy 3 项通过；脚本退出码 0**。后端耗时 618.034 秒，proxy 0.12 秒。独立新库 `s3r3_frozen_full_test`，10 个实现/回归/验收文件哈希核对无漂移。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/s3r3_frozen_full_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/test-all.sh
```

`git diff --check` 通过；HEAD 未变，暂存区为空；未执行 commit/push。

保留日志：`/tmp/s3r3-acceptance-final373.log`、`/tmp/s3r3-test-all-frozen.log`、`/tmp/s3r3-index-replay-sizes.json`。
初次全量 `s3r3_full_test` 出现 S3 以外的集成错误，后续大量数据库用例异常，已中断；首个错误及其前序 31 项在新库单独复查通过。不将中断的结果算作通过。随后独立全量执行 13,126 项，错误 0，但有 1 个失败：旧 `test_heartbeat_and_terminal_side_writes_fail_bounded` 仍要求心跳锁超时，而 #738 已改为 SKIP LOCKED。单独复现确认 `LockNotAvailable not raised`；已改为核对心跳跳过且未更新、终态写入仍有界超时，并登记验收。本轮没有修改这些运行时。早期验收中的目录旧测试假设已按冻结目录语义修正，最终结果以上述冻结版为准。

## 交付边界

Now：本轮 S3 最小修复、合成回归、离线验收、全量测试和本报告。
Later：Claude 部署后真实 s1/s4 复跑，核对默认目录、record_initial_input_composition、实际 token、工具轮次、已交付范围、保留问题及需人工状态。
Not needed：放宽真实性、增加模型或基础设施、改具体 skill、重启本机服务、写业务库、commit/push。

未读取/打印 `.env`，未调用真实模型，未使用或配置禁用模型；未暂存/提交/推送代码。原有 `.codex-out/` 未改动。
