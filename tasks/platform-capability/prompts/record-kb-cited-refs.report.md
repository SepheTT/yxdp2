# 病历 skill 依据引用修复

**READY**。原始复现、平台离线验收、冻结版本仓库根全量及测试库清理均已完成。

## 目标与边界

修复病历 `skill_loop_v1` 中局部依据错误导致事实支持的问题整条消失。完成条件：真实运行形态的合成正文回归保留问题及有效依据，无效依据仅逐条移除并标需人工；未交付原文不能成为已核实依据；预算允许时保留多条检索正文；平台离线验收全过，仓库根全量零失败/错误，最后删除两个指定测试库。

工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-recordkb2`，分支 `fix/record-kb-cited-refs`，基线 `d632048032e7d54b8858783288dc29272054cbea`（含 #743）。业务库连接后第一条语句为 `SET default_transaction_read_only=on`，随后提交该会话设置，只读查询两次指定运行。未调用真实模型，未重启服务，未写业务库，未读取或打印 `.env`，未配置禁止模型，未 commit/push。原有未跟踪 `.codex-out/` 保留。

## 真实运行核验：故障不是指南回执整批丢失

skill `2b37e769-dfcf-42e3-8e2c-32dddb510e1c`，版本 `f0f88c90-baaa-42c7-84ad-582da74d57c4`。

| 证据 | s4 `865893bb-8550-4996-80d0-ffe06eb51a79` | s1 `e901f42a-ae9c-4012-8ab2-f6205011259b` |
| --- | --- | --- |
| 正式问题数 | 0 | 1 |
| basis_status | not_found | source_verified |
| 引用拒绝 | 12（6 条依据级 + 同 6 条问题级） | 0 |
| 请求输入上限 | 48000 token | 48000 token |

1. s4 默认 `knowledge.topic_search` 材料块有 9 条结果；首次真实输入的 `material_model_delivery.basis_refs` 明确包含 `src1…src7-dfcbcfb03758`，首次请求估算 35295 token。这些编号随默认 knowledge 块正文进入模型，不是裸编号或凭空生成。
2. 第一次搜索交付后，`material_supplement_delivery.basis_refs` 从 7 个变成 `src1…src15` 共 15 个；第二次搜索没有新增唯一编号。两个搜索的 `result_preview` 都只有 800 字、出现 src8，属于截短日志，不能据此认定工具只返回 1 条。当前 #743 的 4000 字总原文上限则确实在“首条原文长达 4000 字”形态下只留下 1 条；新增测试复现这一独立预算缺陷。
3. 最终模型 JSON 实际只有 1 条正式问题，`basis_refs` 含 11 条：5 条 KB 编号（src1、src2、src5、src8、src15）及 6 条病历原文 UUID。5 条 KB 编号没有出现在拒绝列表；6 条病历编号不属于 skill KB 回执，逐条被正确拒绝。旧实现又把这些依据错误加入问题级 `reasons`，导致整条问题被删除。根因是引用类型混放与宿主错误传播粒度，并非已交付指南全部无法解析。
4. `summary_notes` 保留了三代头孢噻肟升级指征、用药至 2026-02-28 与 24h、实际给药时机、儿童剂量等说明；修复不把摘要自动转换成新临床问题，不新增模型判断。
5. “被删除问题没有进入 gaps”需校正：持久化报告已有“问题 I1 的事实或依据引用未通过核对，已移除，需人工复核”的中文 gap。但该 gap 不保存原问题正文、被剔除引用或具体中文原因，不能恢复问题。此次补齐这些内容。

## 已实现的最小修复

- `patient_record_result_contract.py`：病历 skill 的依据逐条独立核验。保留核验通过的 refs；无效 refs 进入 `basis_rejections`，在 gaps 保留原 claim 与中文原因，不再重复产生整条问题拒绝。病历事实通过核验且正文结构合格的问题保留，`basis_status=unverified`、`record_evidence_status=partial`，显示“依据未核实，需人工”。共同结果出口继续给出 `needs_manual`，不将缺口视为已核对依据。
- 无有效病历事实或正文结构不合格的问题仍移除；gaps 保存完整 `removed_issue`、中文原因和原问题提示。格式错误隔离到该问题，其他有效问题不受影响。
- `skill_input.py`：明确病历 `source_ref` 只进 `facts.record_refs`，指南/说明书/参考资料才进 `issues.basis_refs`。不把病历编号自动转成指南依据，也不自动迁移引用制造患者事实。
- 检索原文总 allowance 从 `min(4000, max_input // 2)` 改为 `min(40000, max_input // 2)`，每条仍保持共享的 4000 字硬上限。原文在排名结果间分配真实前缀，空正文不暴露可引用对象；截短提示不进入证据原文。
- 输入接近上限时，先压缩此前已交付的病历历史为 400 字前缀、绝对定位和已交付说明，保留宿主的原交付范围。仍超限才按完整序列化请求（包含 schema、元数据和截短提示）求可容纳的 KB 前缀；修改后的正文重新登记 pending hash，只有实际输入观察器激活引用。收尾另留 512 token 给宿主追加说明。历史 KB 缩短视图不会撤销此前已交付原文。
- trace 补充结果条数、引用编号、正文字符数与截短状态，不依赖 800 字 preview 推断交付。

### 数字依据

普通搜索已支持模型请求 `top_k=10`（schema 最大 20），共享 `MAX_KB_CHUNK_CHARS=4000` 为每条正文硬上限，10 条的普通最大正文量为 40000 字。病历默认单请求 48000 token，已有估算政策 `ceil(serialized_chars × 0.5) + 512`，因此取 24000 字正文约用 12000 token，即四分之一请求预算；10 条长片段约各 2400 字，避免第一条占满。短片段按实际长度扣减，余量继续给后续结果。JSON 与工具描述不是免费预算，最终按完整请求再次收缩，原有实际发送 admission、累计预算、尝试次数与时间上限不变。

## 回归与验收

新增 `backend/tests/unit/test_record_kb_cited_refs.py`，已登记 `scripts/acceptance/offline_manifest.json`。12 项覆盖：

1. s4 合成病历正文、15 个 KB 回执、5 条有效指南依据与 6 条**已交付病历编号**混放、4 条摘要说明；结果保留正式问题和 5 条有效依据，只有 6 条依据拒绝，最终需人工。
2. 全部依据不合格时保留事实支持的问题，失效 basis 占位符标未核实。
3. 无核实事实的问题删除并完整保存到 gaps。
4. 10 条长检索片段公平分配真实前缀，未交付尾部与截短提示不能成为证据。
5. 空正文不暴露引用对象。
6. 紧预算先压缩已交付病历，检索正文有空间时不缩短。
7. 首次待发送检索结果超限时按完整请求收缩，并只核验实际交付前缀。
8. 已登记但未发送、外运行引用不能通过原文核验。
9. 默认 knowledge 块交付原文、复用同一回执后仍 `source_verified`。
10. 收尾首次交付检索结果保留可核验回执，避免通用收尾再次改正文导致 pending hash 失配。
11. 缩短历史 KB 视图不撤销先前已交付内容。
12. 单条问题正文格式错误只删除该条，其原内容留在 gaps。

修复前的 HEAD 代码以内存加载方式执行前 9 项回归（不改工作树）：1 项通过，5 项断言失败，3 项因预期保留的问题不存在而报错；日志 `/tmp/recordkb2-baseline-red.log`。修复后 12 项全过（1.258 秒，零失败/错误），日志 `/tmp/recordkb2-new.log`。

平台命令：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/recordkb2_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh
```

仓库根全量命令：

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/recordkb2_full_test \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

冻结版本平台离线验收：**414 项，失败 0、错误 0、跳过 0，51.865 秒，退出码 0**；日志 `/tmp/recordkb2-acceptance-frozen.log`。其数据库连接日志仅出现 `recordkb2_acc_test`，非本机网络连接记录为 0。

冻结版本仓库根全量：**13168 项，失败 0、错误 0、跳过 114，590.436 秒，退出码 0**；日志 `/tmp/recordkb2-full-frozen.log`。114 项为仓库原有条件跳过，本次未增加 skip、排除模块或修改发现范围。新增 12 项及先前中断影响的依赖模块 8 项均在该轮执行并通过。数据库连接日志仅出现 `recordkb2_full_test`，非本机网络连接记录为 0。

全程只复用 `recordkb2_acc_test` / `recordkb2_full_test`，测试隔离模式强制 mock 与网络/数据库边界。全部验收进程完成后，连接维护库 postgres，仅对这两个指定测试库执行 DROP；再次查询 `pg_database`，两者均 `exists=false`。清理证明 `/tmp/recordkb2-db-cleanup.log`。读取真实运行时使用的临时病历正文副本已删除。测试日志保留 `/tmp/recordkb2-*.log`；报告不包含患者正文或凭据。

首轮全量为修复过程中的非冻结版本：13158 项，失败 0、错误 2、跳过 114，590.465 秒；`/tmp/recordkb2-full.log`。一个错误是新增默认材料测试的 `top_k=7` 超出该材料块最大 3，已修正测试并验证；另一个是尝试中止早先进程时发送的中断恰好落在 FlagEmbedding 导入阶段，被 unittest 作为导入错误捕获，非依赖或产品故障（该模块单独 8 项全过）。该轮不作为最终验收；最终冻结版本已以同一完整 discover 命令、同一库名全量重跑通过。

生产代码、测试与验收登记在最终全量前后哈希相同，`git diff --check` 通过：

| 文件 | SHA-256 |
| --- | --- |
| backend/app/services/material_blocks/skill_input.py | 7410f74060c3f4548c176f77caf5a106ab5f29562525fb3f86a5756f2fbe877c |
| backend/app/services/patient_record_result_contract.py | 578109e68e82f512a5a8fe100ac65193ef11f3379e003cdf1629d9d0800cd17f |
| backend/tests/unit/test_record_kb_cited_refs.py | 1c245998636a38fe6e66e7b3a6f2c22038f67f30ed0dbd18fd9eeda94fae7a57 |
| scripts/acceptance/offline_manifest.json | b39e58f88362746ccbbe54c60bfbc9db8aed3ddb1a1aef54f78eab6ef8ed14f9 |

## Now / Later / Not needed

Now：此次引用粒度、检索交付预算与丢弃内容公开；两套验收及测试库清理均已完成。

Later：部署后由用户按正常业务路径运行新报告，验证实际模型输出和用户界面；本次没有真实模型或部署授权，旧报告不会自动重写。

Not needed：更改全局模型策略、增加服务、引入自动摘要模型、替换检索架构、增加大规模临床评估。
