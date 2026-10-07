# 同源条目确定性合并

状态：READY。

## 目标与范围

仅修改 `document_merge` 使用的 `document_section_organize.merge_results`：相同来源、重叠原文位置且能确定是同一条目的整理行只出一行，优先取条目起始原文所属主范围段的行；该段没有该行时，取依据覆盖更完整的行。独立推荐不合并，身份无法确定仍待核。

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-orgdedupe`
- 分支：`fix/document-section-same-source-merge`
- HEAD / origin/main：`e55b612831e7bb80e1f11399cdbb8b4c36e0bc7c`
- 开始时只有未跟踪的 `.codex-out/`，未修改该目录。
- 未修改 skill、提示词、模型策略、调度、恢复、解析、UI 或导出实现。

## 原始证据与根因

业务库每次连接使用独立 psycopg，第一条 SQL 均为 `SET default_transaction_read_only=on`，随后 `SHOW` 返回 `on`。没有导入应用初始化代码连接业务库。

preview `d12ad715-0257-46c9-910b-5594876d8d58` 的 `skill_id` 为包装 `ff230cde-08dd-48db-b0c8-e72673b68cff`，运行状态 `failed`。汇总 65 行，需人工 24 行，其中 22 行含旧合并器追加的“来源范围相同但内容不同，保留待核。”。

核查 50 个冻结子段及逐行原文依据：这 22 行实际为 11 组同子段内的重复整理，不能将此运行归因为全部或主要来自相邻子段。跨相邻段的情况用合成回归验证。旧规则要求完整 cells 与精确 source_spans 同时相同才去重；同一推荐改写了“具体内容”、标点、参考文献编号或超说明书类型的包装形式后即全部保留，并统一追加需人工。

冻结 ledger SHA256：`0d840a008e966fed14e1b71f8ee337cea62673803b83be02ab8c8cb2d7825c32`。再次只读查询确认 ledger 未变化。原运行与落盘结果保持原样；重放只读取 `/tmp` 快照并调用纯合并函数。

## 实现规则

1. 只利用已封存的逐行 basis、source_ref、document_id、source_spans，以及冻结主范围与来源身份。身份不同、引用不同、缺失位置不据此自动合并。
2. 先区分药名、超说明书类型及原文区间；不同药、不同类型、互不重叠的位置是独立条目。同一原文中的两个不同且原文可证明的推荐标题也分别保留。
3. 改写行须具备同一起始原文位置及原文可证明的相同条目标题。标题可来自“具体内容”、超说明书类型的明确用途，或“推荐用法”的明确标题。“超适应证（用途）”与“用途”只做确定性包装归一。仅忽略空白和中英文括号/冒号；不做药品别名、剂量语义、相似度或模型判断。
4. 多个编号推荐共用一个广泛引用、同一标题多次出现、明确用法不一致、重叠但条目起点不同、没有可靠条目标题等情况仍保留待核。旧的完整 cells + 精确原文位置相同去重保留兼容，同时要求引用与来源身份一致。
5. 每个合并组的所有行必须两两满足同条目条件，防止通过宽范围的中间行将两个独立条目串成一组。
6. 归属段优先；不存在对应归属行时，以原文位置区间的并集长度、去重后引用原文长度排序，最后用段序/行序稳定决胜。依据长度不是模型内容正确性评估。
7. 保留选中行的原依据状态；不提升其自身缺口。舍弃行及其 finding、子运行、段标识、原行号、保留来源和选择规则完整存入结果的 `duplicate_sources`（kind=`重复来源`）。它们不再作为展示行或有效 findings 重复计算需人工。所有来源仍记入保留行的 `origins`。
8. 不改变段完成账本；结构缺口及未完成段仍 partial。表格、有效 findings 和需人工汇总保持一致；已定位行按原文主范围和位置排序，缺失定位行留在其原段内。Excel 继续消费同一份汇总行。

## 原运行离线重放

| 指标 | 原落盘结果 | 新规则重放 |
| --- | ---: | ---: |
| 展示行 | 65 | 54 |
| 需人工行 | 24 | 8 |
| 重复来源审计 | 0 | 11 |
| 完成状态 | partial | partial |

旧冲突提示对应的 11 组全部确定性合并，保留行继承原已核对状态。剩余 8 行为原有 2 行定位缺失，以及新规则识别的 3 组共 6 行重叠但不能确定同条目的行：特利加压素持续静脉输注的明确用法表述不一致；多黏菌素 B 缺少可靠条目标题；CMS 的依据起始位置及用法表述不一致。后者按“无法确定仍待核”的要求保留，不能用这次去重宣称药学内容全部核对完毕。

没有重新执行 preview，也没有替换其数据库结果或现有 Excel。上述数字证明合并函数在既有落盘证据上的行为，不代表一次新的模型运行。

## 验证

新增 `backend/tests/unit/test_document_section_same_source_merge.py`，登记到 `scripts/acceptance/offline_manifest.json` 的“文档按章节独立整理与宿主汇总”。共 16 项，覆盖相邻段主范围/补读重复、后出现的归属段、归属段缺行时的完整依据选择、同段改写、独立推荐、不同药/类型/不重叠位置、无法判断、缺失位置、不同引用/身份、禁止传递合并、保留有效缺口、类型包装和剂量冲突、多个编号共用标题、来源标题以及缺失位置排序。检查输入不被修改、结果不受 values 返回顺序影响，并核对导出仅一行与重复来源审计。

- 修复前：初始 12 项，11 项失败，复现既有缺失行为（日志 `/tmp/dedupe-before.log`）。
- 中间定向：新回归 12 项加既有章节/结构缺口，共 30 项通过（`/tmp/dedupe-focused.log`）。
- 首轮平台验收：782 项、失败 0、错误 0、跳过 0；随后增加排序测试与收紧编号/标题歧义规则，最终结果以下列冻结代码复跑为准。
- 最终平台验收：783 项，失败 0、错误 0、跳过 0，用时 143.799 秒，退出 0；新增 16 项全部执行。
- 仓库根全量：13,516 项，失败 0、错误 0，既有跳过 114 项，用时 669.672 秒，退出 0；新增 16 项均通过。114 项跳过不计为已验证。
- 两测试库清理：对且仅对 `dedupe_acc_test`、`dedupe_full_test` 执行 `DROP DATABASE ... WITH (FORCE)`，退出 0；随后查询 `pg_database` 返回空，两库均不存在。业务库未参与清理。

最终命令：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/dedupe_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
TEST_ISOLATION_REPORT_DIR=/tmp/dedupe-acc-final-isolation \
bash scripts/acceptance/run_platform_acceptance.sh

PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/dedupe_full_test \
YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-orgdedupe/backend \
TEST_ISOLATION_REPORT_DIR=/tmp/dedupe-full-isolation \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

测试入口先装载 `tests.support.test_env`：忽略 dotenv、模型 mock、拒绝非本机网络和业务库连接，使用私有临时 Redis、存储及明确指定的测试数据库。日志为 `/tmp/dedupe-acceptance-final.log`、`/tmp/dedupe-full.log`；隔离连接记录随上述目录保留。文件哈希冻结在 `/tmp/dedupe-final-files.sha256`，最终验收后和全量后均核对一致。连接审计只记录 `dedupe_acc_test`、`dedupe_full_test`。最终 `git diff --check` 通过，HEAD 未变化，未 stage/commit/push。

## Now / Later / Not needed

- Now：仅确定性合并、回归登记、要求的离线验收/全量与测试库清理。
- Later：仍待核的条目与已有文档结构缺口，由原文核对或另行授权处理。
- Not needed：真实模型调用、服务重启、业务库写入、模型配置变更、commit/push。

最终代码文件 SHA256：

- `backend/app/services/document_section_organize.py`：`e48b85aec3fda84370d9d74dc5cb221d5491086f040e08afa10e85528b6d727d`
- `backend/tests/unit/test_document_section_same_source_merge.py`：`b37f39c61af3e8aa86f0af909f536f6f3688fb67f24bcdc4f516b9a8139292f6`
- `scripts/acceptance/offline_manifest.json`：`7bb85e67bfb2ee767c3b93575e9d1941a285e7b476c3e2faa6b1968abe8c0b14`

最终日志 SHA256：

- `/tmp/dedupe-acceptance-final.log`：`0068aca4234156700acf4571c49074ddcdc0b826b1642c6d27590be9ee44f142`
- `/tmp/dedupe-full.log`：`83c2bf9d68db3b90ef20469bc667204acb4aef45af45fa6d661dd3d3f0c228d1`
- `/tmp/dedupe-replay.log`：`d67cca57ebd208b5f3b72019edd7fa4fde17e66d32683c5505b1a195737390c3`
- `/tmp/dedupe-cleanup.log`：`8c2accd61a2ed52016e7466c4539965ae5670f73c8167b7302cd3aae31cec9f7`
