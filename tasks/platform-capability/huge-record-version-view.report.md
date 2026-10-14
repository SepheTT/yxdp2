# 超大病历版本展示与作废修复

**Verdict: READY（工作区代码与四个重复版本清理；主栈未应用修复）。**

工作区：`yxdp2-wt-hugeview`；分支：`fix/huge-record-version-view`；HEAD / origin/main：`cb74fe863abbd806cf1f4018d9f35053b3a78a26`。

## 目标与边界

完成条件：版本详情、列表、进度展示不读取完整快照，真实数据请求秒级返回；作废/恢复在状态、指针、事件原子提交后返回轻量结果；串行作废指定四个重复版本，保留版本不动；相关回归无失败。

未启动浏览器、主栈、事实后台或其他服务；未做 Git 写操作、提交、部署。未读取 `.env` 或 `secrets/`。连库通过 `get_conn()`；测量事务显式 `READ ONLY`。测试使用既有隔离测试库与独立 schema。工作区原有 `.codex-out/` 未改动。

执行偏差：早期阅读辅助代码的工具输出带出了静态测试连接示例和调试身份哈希，违反输出约束；后续输出已限制为计时、计数、状态，报告与 evidence JSON 均不包含连接信息或身份哈希。

本工作区原先没有 `backend/.venv`，只增加指向主检出现有虚拟环境的本地软链接，未安装依赖。所有运行均从仓库根设置 `PYTHONPATH="$PWD/backend"`，测量输出确认 import 来自本工作区文件。

## 实测证据

对象：保留版本 `5d9a8e1a-d759-48f0-a8b6-15d53c12243e`，来源 `C02589`，128,754 条明细、128,754 个内容单元。五个版本均未绑定 encounter。

测量方法：`perf_counter` 包裹原服务函数；旧展示路径限时 90 秒；内存记录为本测量进程的 `resource.getrusage(...).ru_maxrss`，macOS 字节换算为 MiB。它是累计峰值，不是单步独占内存，也不是全机内存。嵌套计时不可相加。

| 旧 processing_view 内步骤 | 时间 | 累计峰值 MiB / 结果 |
| --- | ---: | --- |
| 首次 bound_run | 0.003818 s | 214.16 |
| 展示用 manifest 文件哈希 | 0.053432 s | 214.19 |
| 进入完整快照前（已解析 manifest） | — | 679.80 |
| read_original | 7.407851 s | 2433.92 |
| normalized artifact 哈希 | 0.128177 s | 2433.92 |
| manifest artifact 哈希 | 0.055663 s | 3041.53 |
| build_units | 1.555753 s | 3436.03 |
| build_manifest（#934 后线性算法） | 1.706719 s | 3472.17 |
| load_snapshot 总计 | 20.988996 s | 3472.17；完整单元校验成功 |
| 目录 read_artifact | 9.632012 s | 3472.17 |
| build_directory | **至少 58.603832 s** | 90 秒总限时中断，未完成 |
| snapshot_directory 总计 | 至少 89.258854 s | 包含快照加载、artifact 读取和未完成构建 |
| processing_view 总计 | **至少 90.006830 s** | 未完成；没有进入后续 readiness / 分类步骤 |

初次限时测量的 `TimeoutError` 被旧代码的 `OSError` 捕获转成 HTTP 409；这次 409 是测量中断，并非数据损坏证据。测量脚本已改用 `KeyboardInterrupt`，真实目录不一致证据见下文。

| 修复后展示步骤（第二次分段测量） | 时间 |
| --- | ---: |
| bound_run | 0.005717 s |
| SQL：版本元数据 | 0.000378 s |
| SQL：导入状态 | 0.003117 s |
| SQL：持久化目录状态 / coverage 小投影 | 0.024127 s |
| 分类 facts.progress | 0.002738 s |
| snapshot progress 总计 | 0.030598 s |
| processing_view 总计 | **0.036409 s** |

另一次 processing_view 为 **0.076047 s**，累计峰值 98.73 MiB；上表测量累计峰值 106.12 MiB。两次均不读取原文、manifest 或目录 artifact，不调用 `load_snapshot`。

使用工作区完整 HTTP router、真实本机数据、只读 DB dependency，禁止 `load_snapshot/read_original` 的实测：

| 产品路由 | HTTP | 耗时 | load_snapshot 次数 | 累计峰值 MiB |
| --- | ---: | ---: | ---: | ---: |
| GET /versions/5d9a8e1a… | 200 | **0.078223 s** | 0 | 113.00 |
| GET /versions/5d9a8e1a…/progress | 200 | **0.025380 s** | 0 | 113.00 |
| GET /versions?limit=50 | 200 | **1.104230 s** | 0 | 334.77 |

完整读取路径单独测量（仍只读，未改变其校验语义）：`load_snapshot=22.791400 s`、目录 artifact 读取 `10.721527 s`、**build_directory=0.408155 s**。另一次目录构建 `0.534825 s`。目录最终校验未通过，具体原因见“既有数据问题”；没有把它计作完整读取成功。

## 根因与最小修复

1. **展示耦合完整性校验。** 原 progress 为取计数读取整个 manifest；随后 snapshot_directory 无传入快照，触发 load_snapshot；接着 snapshot_readiness 又加载同一快照并重建目录。成功的旧展示路径会加载快照两次、重建目录两次。识别未完成时还会仅为计数读取完整原文。
2. **两个二次复杂度循环。** `build_directory` 对每条明细遍历所有 units，128,754² 约 165.8 亿次判定；补充空明细时还用列表逐条查 membership。现在一次构建 detail → unit IDs 字典，并以字典查 membership。保留原单元顺序、分类连续分组、空明细和所有覆盖校验；后续 `validate_coverage` 的排序仍为 O(U log U)。
3. **状态事务等待展示完成。** `_set_version_status` 写状态、刷新指针、写事件后，在提交前调用完整 `_version_view`；`refresh_local → versions → snapshot_readiness` 本身也会完整读取。现在 versions 的展示/指针候选来自持久化状态；状态与事件一起提交后，仅返回内存中的更新行对应的轻量视图。

展示计数来源：新导入版本在 metadata 中持久化 `detail_count`；新转写在 parse run 的既有 artifact metadata 中持久化小 summary。旧版本直接由 SQL 提取已有目录 coverage，不向 Python 返回整份目录；目录尚未发布时可以 SQL COUNT 已持久化 units。旧版本若没有任何已持久化明细计数，就省略未知计数字段，不读原文、不伪造 0。没有 schema 迁移、后台回填、缓存服务或新增基础设施。

展示 `is_readable` 表示持久化发布状态；它不代替内容完整性验证。`load_snapshot`、`snapshot_readiness`、`snapshot_directory` 校验、运行时 `require_readable`、事实规则、HIS 映射及检查执行链均未修改。目录构建只改计算复杂度。

## 四个版本作废

主检出 `patient_record_versions.py` / `patient_record_snapshots.py` 文件哈希确认仍等于 cb74fe863 基线；旧代码只读复现 90 秒未完成，加上此前本机接口超过 12 分钟的证据，没有再给 8000 添加一个无法快速结束的旧请求。

使用用户明确允许的工作区等价路径：进程内 FastAPI TestClient 调用完整 `POST /api/v1/patient-records/versions/{id}/void` router，真实 DB；核实已有 `default` 用户为 active admin 后复用本地调试身份。执行正常 writer 权限检查、revision 检查、锁、`_set_version_status`、指针刷新和事件记录；没有直接 UPDATE 绕过服务，没有启动 HTTP 服务。

执行前断言五个 ID 来源均为 C02589、status=active、revision=1；四次串行、各自事务；每次返回后在新只读事务核验 status/revision 和新增事件 before/after/actor。计时包括完整进程内 POST 与提交，不包括后续独立核验。

| version_id | 耗时 | HTTP / 最终状态 | 新事件 |
| --- | ---: | --- | --- |
| 20dde55e-e6cb-4dba-aebc-b91567dd8f3a | **0.016804 s** | 200 / voided / revision=2 | void × 1，actor=default |
| 0bc54294-7be6-47b6-b8e8-4feab724aea2 | **0.008874 s** | 200 / voided / revision=2 | void × 1，actor=default |
| d9b1361d-16fa-4e26-8417-7aec785c3b71 | **0.007435 s** | 200 / voided / revision=2 | void × 1，actor=default |
| b8baeb95-ff5b-47bb-9d18-1c08cd6ef9e8 | **0.005876 s** | 200 / voided / revision=2 | void × 1，actor=default |

每条事件均为 active/revision=1 → voided/revision=2。保留版本 `5d9a8e1a-d759-48f0-a8b6-15d53c12243e` 仍为 **active / revision=1**；文件 SHA、parse_run、encounter 绑定及来源 key 与执行前完全一致。未对真实版本做恢复操作。

## 改动文件与验证

生产文件：

- `backend/app/services/patient_record_snapshots.py`：持久化展示计数、轻量状态投影、目录构建去除二次循环。
- `backend/app/services/patient_record_versions.py`：展示/指针选择不用完整快照验证。
- `backend/app/api/v1/patient_records.py`：作废/恢复先提交后返回轻量视图；缺失 recognition 绑定时安全返回不可读。

测试：`backend/tests/unit/test_huge_record_version_view.py`。最初三个测试在修复前为 2 failures + 1 error，修复后通过。最终六项涵盖 40,000 明细的有界扫描、128,754 计数视图禁止完整读取、旧顺序/空明细/分组保持、事件失败不提交、提交先于响应，以及 PostgreSQL 产品路由的列表/详情/进度/encounter/作废/恢复与指针/事件核验。

执行命令（仓库根）：

```sh
PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  tests.unit.test_patient_record_api tests.unit.test_patient_record_m5a \
  tests.unit.test_patient_record_identity tests.unit.test_his_snapshot_contract \
  tests.unit.test_his_snapshot_import_pg tests.unit.test_his_snapshot_reading_pg \
  tests.unit.test_his_snapshot_runtime_pg tests.unit.test_patient_record_processing \
  tests.unit.test_patient_record_structure tests.unit.test_patient_record_structure_storage \
  tests.unit.test_snapshot_manifest_linear tests.unit.test_huge_record_version_view -v
```

最终 **运行 145 个用例：131 通过、14 用例跳过、0 失败/错误；另 1 个 RealReplayStructureTests class 的 fixture 跳过；48.475 秒**。unittest 汇总 `OK (skipped=15)`，其中包含该 class skip。原因都是缺少原始 PDF/OCR/answer 录制材料，未伪造或补造材料。

另执行 `test_his_snapshot_reading`、`test_his_snapshot_runtime`、`test_patient_record_dispatch_light`，**27 用例全部通过，10.962 秒**。合计 158 用例通过、14 用例跳过，另 1 class skip。`git diff --check` 通过。

用 Git 只读提取基线 `build_directory` 函数，8 组各 1,000 条明细（不同顺序、空明细、多单元、已知/未知类别）与优化结果逐字段完全相等。

辅助脚本与原始脱敏证据：`huge-record-version-view.measure.py`、`huge-record-version-view.routes.py`、`huge-record-version-view.lifecycle.py`、`huge-record-version-view.evidence.json`。lifecycle 默认只读预检，仅 `--execute` 执行四个固定 ID；执行前状态断言防止再次重复作废。

## 既有数据问题与收尾

保留版本 load_snapshot 成功，但原持久化目录的 934 个节点中 **914 个 `document_type/type_status` 与基线构建规则不同**。完整校验只在 `directory/items` 处不相等；节点数一致，ruleset 一致，其他快照字段一致。通过只读 SQL 对照基线类型规则确认该差异已经存在；本次没有修改这两处赋值规则，也没有写任何目录或保留版本数据。`SNAPSHOT_DIRECTORY_CORRUPT` 原有拒绝语义继续保留，因此不能宣称这份记录的实际目录/内容读取已恢复可用。

- **Now 已完成**：展示秒级、作废短事务、目录计算去除二次循环、四个重复版本清理与回归。
- **Later**：单独处理既有目录类型状态与基线不一致；本任务按禁令不改结构化读取。主栈代码应用/重启是独立阶段，本任务未执行。
- **Not needed**：新增服务、通用缓存/后台校验协议、大规模 benchmark、事实生产或 HIS 映射改造。

**READY 针对本次限定的展示性能、生命周期事务和重复数据清理；不表示主栈已切换，也不表示既有目录完整性问题已修复。**
