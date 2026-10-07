# 与业务无关的平台验收套件

验收结论：**READY**。离线 180 项全部通过；仓库根全量 13,002 项，零失败/错误，现有 opt-in 跳过 114 项；proxy 3 项通过。真实层未执行，交由 Claude 在本机手动运行。

## 完成条件与边界

目标是让解析、检索、工具收尾、逐对象执行、依据、导出及绑定缺陷直接在平台验收中暴露。离线入口必须全部通过且零跳过；仓库根全量必须无失败/错误；真实层提供可执行脚本和外部配置，不在此次实现中调用真实生成模型。

工作目录 `yxdp2-wt-platacc`，分支 `feat/platform-acceptance-suite`，基线与 `origin/main` 均为 `aa50609640e83054d02a06ba0856cf21a04c2de2`。保留原有未跟踪 `.codex-out/`。没有 commit/push、服务重启、模型路由变更或 `.env` 读取/打印。

平台原则文档在本 worktree 的基线中尚不存在；已读取主 checkout 对应文档，按“通用工具 + 用户 skill/workflow + 平台底线”实施。没有新增业务规则、skill 包、运行时或服务。

## 离线层

入口：`scripts/acceptance/run_platform_acceptance.sh`。中文分组及现有测试引用集中在 `scripts/acceptance/offline_manifest.json`，不复制已有测试。新增测试按 `test_*.py` 自动进入仓库根全量 discovery。

| 平台合同 | 离线覆盖 | 项数 |
|---|---|---:|
| 每个非空白页有内容，丢页必须明确失败 | `test_kb_page_coverage`；合成 PDF 经实际 fast 解析与页覆盖检查 | 20 |
| 实体 + 属性查询返回对应实体段落/表格行 | 实际 PostgreSQL FTS top3，含 30 个干扰项；现有 hybrid 与 skill 检索接线测试禁止图检索替换 hybrid | 36 |
| 输入/轮数上限必收尾、输出非空 | `test_skill_tool_loop_budget`；失败/空/截断收尾明确失败且非空；收尾预算至少 8192，保留更高调用方预算 | 25 |
| 表格分组、正式入口、逐对象调用与失败隔离 | `test_user_table_call_skill`；现有通用正式 HTTP 入口测试；仓库 CSV 经实际通用表格读取 | 23 |
| 采用子运行 floor，不能二次匹配改变依据 | `test_table_child_floor` | 9 |
| 对象原文/资料原文两类依据与伪引用 | `test_evidence_floors`：native、workflow、deep runtime 等实际执行路径使用 fake 模型 | 35 |
| 导出单格软截断、中文表头、可打开 | `test_table_export_readable`；真实层校验器的英文表头、JSON、坏文件负例 | 10 |
| 绑定写入读回、事务及并发 | 新增真实测试库绑定测试；复用 `test_kb_flex_binding` | 22 |
| **合计** | **无真实模型、零跳过** | **180** |

仓库夹具：`backend/tests/fixtures/platform_acceptance/rules.json` 与 `objects.csv`，只包含设备、组件、维护周期、保存温度和用户字段。PDF 在临时目录从页夹具生成，第三页真空白；表格包含两个对象，其中一个有两行。检索检查来源实体与页，不检查业务结论。已有测试中的历史业务样例仅作为原测试引用，没有新增业务口径。

运行示例（在仓库根）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/platform_acceptance_new_test \
PYTHON_BIN=/path/to/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh

TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/platform_acceptance_full_new_test \
PYTHON_BIN=/path/to/backend/.venv/bin/python \
bash scripts/test-all.sh
```

本 worktree 没有 `.venv`，本次复用了 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`。入口先启用现有测试隔离：仅 `*_test` 数据库、独立 Redis、mock 模型、拒绝非本机网络及应用 Redis/Qdrant 端口，跳过本地 `.env` 加载。`scripts/test-all.sh` 修正了相对路径切换后找不到 proxy 目录的问题，并支持 `PYTHON_BIN`。

## 绑定静默缺失：根因与修复

已用 HEAD 原始函数和独立测试库复现一个确切路径：

1. 原批量接口先成功插入 `doc-a`，随后重复绑定已存在的 `doc-b`。
2. 唯一键异常被转换为 `already_bound` 并捕获，但 PostgreSQL 事务已进入 `INERROR`。
3. 接口返回 `bound_count=1, skipped_duplicates=1`。
4. 最终 `commit()` 结束中止事务，实际只剩 `doc-b`；`doc-a` 被回滚。

修复在根因处：`INSERT ... ON CONFLICT (skill_id, doc_id) DO NOTHING`，读回绑定 ID 区分新插入与已有项，不再通过唯一键异常处理正常重复。绑定单写、批量写、更新接口都在响应成功前显式提交，再开启读事务核对 ID、skill/doc、scope、enabled、priority、role。提交错误直接传播；缺失/字段不一致返回错误；批量非法项回滚整批并返回 HTTP 错误，不能用 HTTP 成功隐藏局部失败。

新增测试覆盖：重复项位于批量中间、连续接口写入三份文档、独立连接提交后可见、三条并发请求不覆盖、缺失插入、提交后缺失/字段漂移、提交失败、批量部分失败回滚。

导入/物化及包更新也已检查：`_create_general_skill` 创建 skill/version 后同步物化指针；`update_skill_package_materialization` 不删绑定；普通绑定是追加的唯一行，没有“替换所有文档”的写法。资产包重新导入的 `_disable_previous_imported_resources` 会禁用之前 `skill_asset_import` 来源的资料，这是特定重新导入生命周期，不是普通手动绑定覆盖。删除 skill、显式解绑、启动迁移去重是另外的明确删除路径。本次没有真实用户导入请求轨迹，不能认定所有历史缺失都由上述重复事务导致；本次已复现并关闭的是该通用事务漏洞，成功响应还受到提交后读回保护。

读回保护保证响应时的持久化一致性；后续合法解绑/重导入仍会改变状态，不声称阻止未来的所有变更。

## 真实层（本次未执行）

脚本：`scripts/acceptance/platform_live_check.py`。配置样例：`scripts/acceptance/platform_live.example.json`。Claude 复制样例到 `/tmp/platform-live.json` 并填写现有已发布通用 skill、通用 call_skill 表格 workflow、已绑定文档 ID、查询/可接受页码、已上传表格 ID、坐标映射及预期分组行号。脚本不创建/修改 skill 或绑定，不修改 registry。

前提：本机 API 与 worker 已运行，skill 正式入口可用；token 能运行指定能力及读取其绑定列表（当前绑定列表接口需要 admin）；`user_id` 与 token 用户一致。本机 PostgreSQL、现有向量索引、真实 embedding 的模型/维度/collection 必须与服务相同。生成模型使用服务已经登记的路线，不在脚本中选新模型。

密钥通过已注入的环境变量提供，不能放进配置文件，也不要求读取 `.env`：

- `PLATFORM_LIVE_TOKEN`：现有登录 Bearer token。
- `PLATFORM_LIVE_PG_DSN`：本机服务数据库连接。
- `EMBEDDING_API_KEY`：现有真实 embedding 凭据。
- 如需：现有 `QDRANT_API_KEY`。

```bash
/path/to/backend/.venv/bin/python scripts/acceptance/platform_live_check.py \
  --config /tmp/platform-live.json \
  --output /tmp/platform-live-result.json
```

实际行为：

- 提交前校验配置、绑定、embedding 凭据及禁用模型/提供商；生成路线仍受现有服务模型禁用规则约束。
- 创建一条通用 skill 正式运行并等待终态；检查实际工具调用、非空输出、floor 审计和被拒引用。
- 用该持久化 skill run 的权限范围，经现有通用 retrieval gateway/hybrid 对全部指定文档一起检索；每查询验证真实 embedding 成功、检索未退化、top10 中有预期文档及任一配置页。打印每查询结果及命中率；要求全部命中。
- 通过表格 preview/start 正式接口创建逐对象运行，检查预期行分组、每对象结论可提取、子运行 ID 与 floor 一致、各 finding 的资料依据/依据状态/要求/拒绝理由与子运行一致。
- 下载 Excel，用 openpyxl 打开，遍历表头拒绝英文、拒绝单元格中的 JSON 原文；保存同名 `.xlsx`。
- 查 `llm_call_audit`，要求单次运行及每个子运行有成功真实模型审计，不接受 mock。

直接 PostgreSQL 连接强制只读；执行会通过正式 API 留下两条父运行及相应子运行。超时返回失败并留下运行 ID，不主动取消运行。中文终端汇总和 JSON 都有通过/失败/原因；失败退出码为 1，全部通过为 0。真实层必须由 Claude 在正确资产/配置下另行运行，本次只执行 `--help` 与无网络校验器测试。

## 验证记录

- 最终离线入口：`Ran 180 tests in 6.171s`，`OK`，失败 0、错误 0、跳过 0；日志 `/tmp/platform-acceptance-offline.log`。
- 真实层校验器：3 项（最后补充的截断 JSON 负例另行重跑，`Ran 3 tests in 0.018s`），包含空输出/mock/缺审计/伪引用、错分组/结论不可提取/子依据漂移、英文表头/完整及截断 JSON/坏 Excel 负例，全部通过。
- `bash -n`、`git diff --check` 通过；真实脚本 `--help` 可执行。
- 首轮完整全量：`Ran 12995 tests in 591.395s`，1 个错误（新 FTS 夹具受 `_schema_verified` 缓存污染）及 1 个失败（旧绑定角色测试仍模拟唯一键异常）。已分别修正夹具缓存隔离和旧 mock，保留重复绑定不能改变角色的验收断言；期间两轮重复测试主动停止，最终完整重跑通过（如下）。
- 最终仓库根全量：`Ran 13002 tests in 590.853s`，`OK (skipped=114)`；HMAC proxy：`3 passed in 0.11s`；一键入口退出码 0。新平台测试均执行且通过，114 个跳过属于仓库已有 opt-in 条件。
- 最终全量连接审计只包含 `platform_acceptance_20261008_release_test`，非本机/应用存储端口连接尝试记录为 0。
- 最终全量日志：`/tmp/platform-acceptance-release-full.log`；测试库 `platform_acceptance_20261008_release_test`；隔离日志 `/tmp/platform-acceptance-release-isolation/`。

## Now / Later / Not needed

- **Now**：平台离线验收入口、已有覆盖清单、通用合成夹具、绑定根因修复、配置驱动真实验收脚本。
- **Later**：Claude 使用实际指定文档/表格执行真实层。离线 top-k 能证明词法与接线合同，不能证明生产 embedding 的召回质量。
- **Not needed**：新模型、服务、通用协议、业务规则、额外大规模 benchmark、skill 迁移或生产数据修复。
