# PR2：样例表头与输入合同依赖核对

状态：READY。仅 PR2 实施与离线验收完成；未提交或推送。

## 目标与范围

目标：给 PR4 提供纯 service/结构 schema，在原文件 ACL 与用户确认的表头/映射基础上核对样例列名，避免已有年龄被误报缺列、未解析被当成空列集合、业务推测被升级为合同必改。

完成条件：PR2 与 §8.1 属于 PR2 的离线矩阵通过；平台 acceptance 零跳过；test-all 通过；删除独立测试库和临时软链。

基线：分支 `feat/authoring-v3-ai-annotations-pr2`，HEAD 与本地 `origin/main` 均为 `5f9bf7ddab4f97f3d28839fd2ad8881d06ee4253`，包含 PR1 #809。开始时只有用户已有未跟踪 `.codex-out/`，未改动该目录。已读 AGENTS.md Decision and Execution Standard、优先开发指南、计划 PR2/§6/§8.1 与第 1 期修订 1。

观察到的因果链：`inspect_table(generic=True)` 是推荐表头，不能当用户确认；`file_preview_service` 截断列名、读取样例行、失败返回空结构，不能作为确定性缺列事实。最小改动是在既有表头 owner 增加确认表头投影，再独立比较四层事实；不新增解析器或运行轨。

## 实施

| 文件 | 改动与必要性 |
| --- | --- |
| `backend/app/services/table_review_entry_service.py` | 新增内部 `confirmed_header_rows` 投影路径；沿用 CSV/openpyxl、合并表头与坐标读取，TSV 使用既有 csv delimiter 方式。保留未截断原名、各层坐标/anchor，公式只标状态；确认路径不请求患者数据行。原 CSV/XLSX 推荐路径保持既有行为。 |
| `backend/app/schemas/authoring_dependencies.py` | 不可变、禁止额外字段的结构合同：输入字段与必需列分开，样例状态、确认映射、模型信息、比较结果分别保留。 |
| `backend/app/services/authoring_dependency_service.py` | `read_sample_structure` 先复用 `file_path` 原 ACL，再读取已确认表头；`compare_dependencies` 使用确认映射优先、精确原名其次，保留来源与 unknown。 |
| `backend/tests/fixtures/authoring_dependencies/contracts.json` | 三种“处理什么”对应现有 owner 合同事实；表格 fixture 的“订单”来自显式分组选择，不是通用或医学默认列。 |
| `backend/tests/unit/test_authoring_dependencies.py` | 合同/列名/模型依赖分层、边界与回归矩阵。 |
| `backend/tests/unit/test_authoring_dependencies_pg.py` | 复用既有临时 schema fixture 验证真实文件 ACL、撤权、私有渠道和不可读路径。仅合成表头。 |
| `scripts/acceptance/offline_manifest.json` | 在文件末尾追加独立 PR2 组；未改旧组。 |

四层语义：

- 模型需要的信息：保留 PR1 `RequiredInformation` 的 label、reason、quote、位置；只能形成建议。
- 合同必需字段：调用方从本卡/所选输入 owner 提供 `InputContractFact`。输入 text/file/encounter/mapping 并不自动变成年龄/肝肾等列要求。
- 样例列事实：仅用户指定的 input sample，经 ACL 后，使用已确认 sheet/表头行返回原名和坐标。确认映射带 file_id/hash/sheet/header_rows 与 owner 来源。
- 未知：无样例、非输入角色、未确认、XLSX 未选 sheet、PDF/Word 无结构、错误 sheet、空文件、读失败、权限拒绝、公式/空末层、合同未知或映射过期均不做空列集合 diff。

匹配只给 `present|missing|ambiguous|unknown|not_applicable`。双层保留原层级，重复末层名为 ambiguous，精确父层路径可消歧；显式确认坐标可消歧。已有 owner 的别名只提供候选，不能证明存在。另一 sheet 的年龄不算当前 sheet 已有年龄。`present` 明确只表示列存在，`values_status=not_checked`，不检查逐行空值、不授予输入足够。

比较结果固定 `kind=suggestion`；合同必需列缺口也不会自行产生平台 must_fix。独立透传实际 owner 的 `validator_checks` 给 PR1 固定规则投影，未知合同不透传。模型理由不进入该权限链。

## PR4 调用边界

1. 从用户明确选择的处理对象/本卡实际来源合同提供 `InputContractFact`，不能从自由文字或模型标签造合同。
2. 用 `SampleSelection` 提供已确认 sheet/表头行；`read_sample_structure(conn, selection, user_id=..., is_admin=...)` 执行原 ACL。XLSX 不默认选择第一页，CSV/TSV 使用其唯一固定 sheet。
3. 仅在原 owner 已确认映射后提供 `ConfirmedMapping`；字段 key 与显示名不同时可提供 owner 确认的 label。
4. `compare_dependencies(contract, sample, required_information=..., mapping=...)` 返回四层结果及宿主依赖哈希。更换样例内容/引用/sheet/表头/映射/合同使哈希变化；模型建议不改变宿主哈希。上层保留哈希并判 stale，本 PR 不接表单持久化。
5. 流程逐卡传自己的合同与来源样例；不能复用全流程样例去证明每个 child 的输入。

第 1 期 form/card 合同 adapter 尚未实现；按计划以真实 owner fixture 验证接口，不新增虚构字段或平台机制。fixture 分别对照 `skill_brief.build_question_candidate`、`user_table_review.definition` 与 `skill_brief.OBJECTS.single`/`patient_record_publish_service.has_encounter_input`，定向回归保留逐行、分组及原表格材料行为。

## 验证

已执行：

| 检查 | 结果 |
| --- | --- |
| PR2 + PR1 + 既有通用表格材料与 V3 parser 定向回归 | 143 项通过；随后补充的 PR2 单元矩阵 40 项通过。最终平台组覆盖全部 44 项 PR2 测试。 |
| `scripts/acceptance/run_platform_acceptance.sh` | 最终 1654 项，失败 0，错误 0，跳过 0，268.233 秒，退出 0。 |
| `scripts/test-all.sh` | 后端 13977 项，失败/错误 0，默认跳过 114（13863 项执行通过），764.368 秒；HMAC proxy 3 项通过，0.13 秒；脚本退出 0。 |
| `git diff --check` | 通过。 |

验收命令：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/authoring_pr2_20261009_test \
  bash scripts/acceptance/run_platform_acceptance.sh
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/authoring_pr2_all_20261009_test \
  bash scripts/test-all.sh
```

日志：`/tmp/pr2-focused.log`、`/tmp/pr2-newunit.log`、`/tmp/pr2-acceptance-final.log`、`/tmp/pr2-test-all.log`。首次 acceptance 为 1652 项、零跳过、两个错误，均为既有 DOM 测试缺少 `frontend/node_modules/.bin/tsx`；补齐临时依赖后完整重跑通过。没有改测试/runner 跳过逻辑或降低门槛。

验证分别证明：合成文件的确定性结构/比较、真实临时 PG 的既有 ACL，以及已有 DOM 回归。真实模型、浏览器、临床运行均 N/A；没有将 mock 当作真实模型验收。

覆盖矩阵包括 CSV/TSV/BOM/XLSX，双层/横向与纵向合并、重复/长名/空/公式列、已有年龄但空值、跨 sheet 与错误 sheet、无样例/未确认/PDF/Word、空文件/损坏/读取失败、ACL/撤权/私有渠道、确认映射优先及过期/越界、合同必需 vs 业务可能依赖、未知合同、单卡来源隔离、宿主哈希与模型建议隔离。

环境清理已完成：两个独立库 `authoring_pr2_20261009_test`、`authoring_pr2_all_20261009_test` 删除后查询残留为空；三个临时软链 `backend/.venv`、`agent-runtime/node_modules`、`frontend/node_modules` 均已删除，主仓依赖未改动。测试由既有 test bootstrap 隔离真实网络/模型与日常数据库。

全量脚本的 114 项跳过属于既有默认可选/条件测试，未修改跳过规则；平台专项验收为零跳过。后端统计覆盖集成/单元/PG/mock/已有 DOM 测试，不等于 13977 项均是纯单元测试。

## 计划外改动

生产改动无计划外扩展。额外环境准备：首次 acceptance 证明两个已有 DOM 测试缺少前端 tsx，必须临时软链主仓 `frontend/node_modules` 才能完成用户要求的零跳过验收；它只修复测试依赖，不修改生产文件，验收后删除。原先授权的 `backend/.venv` 与 `agent-runtime/node_modules` 也用临时软链复用主仓。

没有生产 DDL、上传 endpoint、PR3–PR6 接线或新的解析器。未写 `pharmacy_review`，未重启服务，未调用真实模型、SSH、commit/push，未改模型/预算/证据门。

## Now / Later / Not needed

- Now：PR2 内部服务、结构 schema、fixture、离线验收与环境清理。
- Later：PR4 接真实 form/card adapter 和 stale 生命周期；后续 PR 按各自授权实施。
- Not needed：OCR、患者数据行预览/完整性扫描、上传/导入、DDL、业务默认医学字段、向量或模型同义词匹配、扩大运行轨。
