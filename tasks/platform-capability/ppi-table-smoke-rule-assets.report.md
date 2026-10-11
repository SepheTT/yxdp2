PARTIAL

旧 PPI 表格批量冒烟测试缺少已发布规则卡夹具，存在共享测试数据依赖；已完成仅测试文件的修复。数据库运行验证被当前沙箱阻断，因此尚不能标记 READY。

## 目标与完成条件

工作区：`yxdp2-wt-smokefix`；分支：`fix/ppi-table-smoke-rule-assets`；基线：`0d5e7088649f84312fec1330598b5999c2080f07`。

目标是保持原工作流与报告断言，让该文件在全新测试库独立通过，并通过同目录引用相同业务模块的回归测试。生产代码未改，因此本次不触发“生产改动须跑平台验收零跳过”的条件。

## 根因与历史证据

1. 原夹具只调用 `init_db()` 初始化表，并创建 package-backed 草稿、参考 KB 绑定和处方文件；没有创建 `rule_collections` / `rule_assets`。
2. PPI 配置明确要求 `reference_kb` 和 `rule_assets`。规则解析只接受规则卡和规则集均为 `published`、规则 scope 为 `case` 的记录。没有指定规则范围时，按 `medication_analysis` 能力回退查询。
3. 空库无匹配规则卡，且草稿没有可替代规则卡的 reasoning units，`resolve_case_skill_resources()` 返回 `missing_required_asset`；工作流据此进入 `blocked`。这是应有的缺资源门禁。
4. `init_db()` 只初始化数据库表和存储目录，不调用业务 `ensure_seed_data()`；草稿创建中的 canonical package 准备也不播种已发布规则卡。包内规则文件与数据库规则卡是两份不同的依赖，准备前者不等于准备后者。

只读历史定位：

| 提交 | 证据 |
| --- | --- |
| `d8f63d071`，2026-04-03 | 引入缺少 `rule_assets` 的阻断错误。 |
| `a660699af`，2026-04-07 | 加入 reasoning units 替代条件，形成当前缺卡门禁。 |
| `f282315d7` / `a9aa7d656`，2026-05-10 | `ensure_seed_data()` 接入 PPI 规则卡播种。 |
| `ea0c6b76a`，2026-05-11 | 首次加入目标冒烟测试，已经漏掉规则卡夹具。 |
| `0f48f21b4` | 后续只调整该测试的 provenance / evidence 断言，没有补规则夹具。 |
| `23e54c4bb`，2026-10-12 | 将 SampleSkillBootstrap 两个测试类移入私有 schema，减少了一条历史共享播种来源；未改变生产规则卡门禁。 |

把 `ea0c6b76a` 的函数与当前代码做 AST 比较：`_resolve_rule_assets()`、`resolve_case_skill_resources()`、`bootstrap_ppi_rule_assets()` 均未改变。`init_db()` 的历史差异包含新增存储目录，但没有业务规则播种被移除的变化。因此，报告中的缺卡失败不是近期规则解析、发布或播种行为的生产回归。

对应当前代码：

- `backend/app/services/case_runner_resource_service.py:58`：规则查询；`:374`：reasoning units 替代及缺卡门禁。
- `backend/app/chart_platform/demo_skills/ppi_table_batch_v1.json:65`：required assets。
- `backend/app/core/database.py:76`：数据库初始化。
- `backend/app/services/bootstrap.py:2321`：业务启动播种规则卡。
- `backend/app/services/skill_normalizer/create_skill_from_plan.py:108`：准备 canonical package。

## test-all 为何可以通过，单跑为何失败

`scripts/test-all.sh` 使用同一个 Python 进程进行 unittest discover，同进程测试通常共享测试库的默认 schema。按文件名排序，`test_profile_router` 先于 `test_skill_platform_table_batch_run_smoke` 执行。

`TestProfileRouterIntegration.setUp()` 在共享 schema 调用 `ensure_seed_data()` 并 `commit()`，其中会创建真实 PPI 规则集及规则卡；其 `tearDown()` 不删除这些规则。后面的旧冒烟测试于是可以借用这些记录通过资源门禁。空库单跑、只运行没有播种者的子集，或上游测试隔离/清理了这些卡，就会暴露漏夹具问题。

仓库已有运行证据：`tasks/platform-capability/test-stability-bootstrap-archive.evidence/test-all.log:16478-16483` 记录目标用例最终 `ok`。这只是历史全量运行中该用例的结果；同一日志末尾全量套件为失败，不能把它描述成 test-all 整体通过。本次未实跑顺序对照，具体播种者路径已由代码定位，验证脚本会补做行为对照。

## 修复

只修改 `backend/tests/unit/test_skill_platform_table_batch_run_smoke.py`：

- 复用现有 `pg_temp_schema` 工具，为该测试类创建私有 schema；注册 class cleanup 删除 schema、恢复环境与运行时缓存，包括 setUpClass 后续失败的清理路径。
- 在真实工作流前调用现有 `bootstrap_ppi_rule_assets()`，准备 canonical PPI 的已发布规则集和规则卡；这些记录属于私有 schema，原有 `finally` 仍回滚事务。
- 不播种参考 KB chunks，保持该 smoke 的 `needs_evidence`、表格证据、五维命中与脱敏导出语义。
- 原有 **36 处断言逐项 AST 比较完全保留**；没有删断言、增加 skip、mock 工作流或放宽生产门禁。

Now：测试自给规则卡并隔离数据。Later：其他共享播种测试的独立治理，超出本次范围。Not needed：修改生产播种、规则解析、技能内容、平台验收 manifest 或运行服务。

## 已执行验证与限制

| 验证 | 本次实际结果 |
| --- | --- |
| 分支、HEAD、工作区状态 | 基线正确；预先存在 `.codex-out/`，未改动。 |
| 修改测试及验证脚本语法编译 | 通过。 |
| 原有断言保留、规则解析历史 AST 比较 | 通过。详见 `ppi-table-smoke-rule-assets.evidence/static-checks.json`。 |
| PostgreSQL TCP / Unix socket | 均被沙箱拒绝：`Operation not permitted`。无法取得 `pg_stat_activity` 数量。 |
| 验证脚本启动 | 退出码 2，`validation_blocked_error_type=OperationalError`；在建库前停止。 |
| 原测试空库失败、先播种后通过、修复后单跑、关联回归 | **均未在本次执行**。不能声称通过。 |
| 测试库清理 | 本次创建测试库 0 个，无待删除测试库。 |

待在可连接本机数据库的环境运行：

```bash
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  tasks/platform-capability/ppi-table-smoke-rule-assets.evidence/verify.py
```

脚本不加载配置文件或打印连接信息；子进程禁止打开 `.env`、`.env.*` 和 `secrets/`。每轮启动前查询 `pg_stat_activity`，数量 ≥45 就每 60 秒重查；为以下四轮分别创建全新 `*_test` 数据库，并在 `finally` 删除及核对不存在：

1. 固定基线旧 smoke：预期恰好一个缺卡断言失败，无错误或跳过。
2. 同一空库先运行 `TestProfileRouterIntegration.test_flag_off_always_medical`，再运行旧 smoke：预期两项通过，无跳过，用于证明共享播种可掩盖漏夹具。
3. 修复后的目标文件单独运行：预期一项通过，无跳过，并核对私有 smoke schema 已删除。
4. 同目录静态引用相同 API、路由、报告、review、规则播种或 schema 工具的 **40 个模块**：执行全部测试，记录实际失败、错误和已有跳过原因；清单见 `static-checks.json`。新 smoke 本身不允许跳过。

实际结果写入同一 `.evidence/` 目录的各轮日志、`*-result.json`、`*-cleanup.json` 和 `execution.json`。只有修复后独跑及关联回归通过、清理完成，才能更新为 READY；若关联套件失败，应按具体失败定位，不能跳过或降低断言。

## 交付边界

未改生产文件、主仓或 git 元数据；没有 commit/push、重启服务、SSH、真实模型调用或发布技能。未修改平台 manifest。新增文件仅为本报告、可执行验证证据脚本和静态检查记录。提交仍由 Claude 负责。

## Claude 补充验证与修正

Codex 沙箱未开网络权限（Claude 启动参数遗漏），无法连库验证。Claude 本机在全新测试库运行时发现：私有 schema 建立时 `init_db()` 先于设置 `PG_SCHEMA` 执行，检索表 `retrieval_chunks` 未建在私有 schema 内（`check_kb_readiness` 报 relation does not exist，随后事务中止）。按 test_sample_skill_bootstrap 的既有做法，在设置 `PG_SCHEMA` 后再调用一次 `init_db()`。修正后该文件在全新测试库单独运行 1/1 通过，私有 schema 结束后无残留。
