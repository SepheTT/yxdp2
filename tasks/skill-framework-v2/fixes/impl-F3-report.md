# F3：启动播种尊重管理员能力生命周期

## 1. 先核实：入口、分类与 2099 版本

核实基线：`31a475c65c929d655dd15b9eddeb18297454fd3c`，分支 `fix/seed-respects-lifecycle`。下文标注“基线”的行号属于该 HEAD；“当前”行号属于本工作区修改后的文件。没有 Git 写操作。

### 1.1 全部能力/版本播种路径

入口为 `backend/app/main.py:290` 的 startup：获得启动 advisory lock 后，调用 `init_db()`、`ensure_seed_data()`（`main.py:296`、`main.py:299`、`main.py:301`）。能力与版本的播种均收敛到以下四路。数据库迁移中的字段回填不是能力种子安装；未发现额外的 `skills` / `skill_versions` 插入播种入口。

| 路径 | 匹配键与缺失处理 | 基线对已存在 skills 的处理 | 基线对版本的处理 | 当前锚点 |
| --- | --- | --- | --- | --- |
| DEFAULT_SKILLS，4 项；基线 `bootstrap.py:2203` | `skill_code`；缺失时生成 UUID 建能力和一个已发布 v1.0.0 | 更新 scope、capability_type、execution_profile、updated_at；不改 status | 能力已存在就 continue，不检查/修复版本 | `backend/app/services/bootstrap.py:1980`、`:2033` |
| SAMPLE_SKILLS，4 项；基线 `_ensure_sample_skill` `bootstrap.py:463` | `skill_code`；缺失时 UUID 新建 | 唯一已有 #890 的 FOR UPDATE + 管理员归档跳过；其余覆盖名称、分类、review_type、scope、capability、profile、系统归属缺省值；改 status=published，更新系统操作人和时间 | 查 `release_note='seed'`：找不到就插入 is_published=1；找到就原地覆盖内容、is_published=1、release_note 和 created_at（基线 `:554`、`:604`、`:616`） | `backend/app/services/bootstrap.py:464`、`:483`、`:558` |
| PLATFORM_DEMO_SKILL_FILES，5 项；基线 `_ensure_platform_demo_skill` `bootstrap.py:1239` | `skill_code`；缺失时 UUID 新建 published 能力 | 不判断归档；只补空的 default_launch_contract_json 并刷新 updated_at；另 upsert 包 | 查 `release_note='platform_demo'`：找不到插入已发布版本；已有包版本原地覆盖 adapter/bundles/DSL/包来源等；无包版本补空配置；已有版本不重置 is_published | `backend/app/services/bootstrap.py:1092`、`:1095`、`:1219`、`:1230` |
| PPI-Single Agentic，1 项；基线 `_ensure_ppi_single_agentic_skill` `bootstrap.py:791` | `skill_code`；模板存在时 UUID 建能力；包用固定 package_id，但能力不用固定 ID | 不判断归档；覆盖元数据、归属、launch contract，并改 status=published；upsert 包 | 按专用 release_note 查版本；找到则原地覆盖内容、is_published=1、created_at；找不到则插入已发布版本（基线 `:947`、`:1019`、`:1060`） | `backend/app/services/bootstrap.py:712`、`:713`、`:835`、`:925` |

共同问题：归档保护只覆盖样板；三路用可被发布操作改写的 release_note 充当种子身份。平台发布确实执行 `SET is_published = 1, release_note = ...`（`backend/app/services/skill_service.py:3705`）。因此，“种子内容没变”不等于“旧代码会找到种子版本”。

原始 HEAD 的离线 SQL 复现：空库 14 个版本 → 仅把发布说明改为管理员说明 → 播种后 **24 个版本** → 不再发布、只播种一次仍是 24 个。新增的 10 个来自 4 样板 + 5 演示 + 1 Agentic 路径。这证明发布说明变化能触发重复内容插入；**不能据此认定本机 10-15 每次新增的实际原因已经查明**。另一个已复现问题是每次启动原地刷新样板和 Agentic 版本时间。

### 1.2 每个种子的 A/B 分类

分类口径：仅把在线运行时代码按固定 skill_id / skill_code 必须读取的持久化种子列为 A。目录展示、用户选择后按所选 ID 查询、种子自身绑定资源、离线修复工具和演示输入中的字符串，均不构成这种依赖。

| skill_code | 类别 | 定义锚点及核对依据 |
| --- | --- | --- |
| stroke-med-v1 | B | `backend/app/services/bootstrap.py:21`；无在线运行时固定身份读取 |
| pneumonia-med-v1 | B | 同上 |
| ppi-med-v1 | B | 同上 |
| abx-med-v1 | B | 同上 |
| sample-case-medication-analysis-v1 | B | `backend/app/services/bootstrap.py:34`；引用位于播种和资源绑定，无在线固定身份读取 |
| sample-case-pharma-education-v1 | B | `backend/app/services/bootstrap.py:128`；同上 |
| sample-case-chart-qc-v1 | B | `backend/app/services/bootstrap.py:226`；同上 |
| sample-general-directory-query-v1 | B | `backend/app/services/bootstrap.py:348`；同上 |
| platform-chart-qc-v2 | B | `backend/app/chart_platform/demo_skills/chart_qc_platform_v2.json:2`；无在线固定身份读取 |
| platform-neurology-med-risk-v1 | B | `backend/app/chart_platform/demo_skills/neurology_med_risk_v1.json:2`；同上 |
| platform-ppi-analysis-v1 | B | `backend/app/chart_platform/demo_skills/ppi_analysis_v1.json:2`；同上 |
| platform-ppi-table-batch-v1 | B | `backend/app/chart_platform/demo_skills/ppi_table_batch_v1.json:2`；固定 code 读取存在于 `backend/app/services/ppi_0508_asset_rebuild.py:153` / `:157`，调用者是 `backend/scripts/audit_rebuild_ppi_0508_asset.py:28` 的离线替换工具，不是平台在线必需路径 |
| platform-ppi-single-json-v1 | B | `backend/app/chart_platform/demo_skills/ppi_single_json_v1.json:2`；`frontend/src/lib/external-facade.ts:42` 只是示例 job_id，不据此查询能力 |
| platform-ppi-single-agentic-v1 | B | `backend/app/services/bootstrap.py:590`；无在线固定身份读取 |

**当前数据库播种集合中 A 类为空。** 不为凑分类把演示提升成平台必需能力。Default Agent 确有固定身份，但由 `backend/app/services/agent_default_policy.py:65`、`:75`、`:76` 构造合成元数据，不依赖上述数据库播种。原有病例运行入口从用户选中的 ID 冻结版本（`backend/app/services/review_service.py:1861`），不硬编码以上种子身份。

分类和保护共用 `backend/app/services/seed_skill_policy.py:21`、`:31`、`:45`：成员由四路实际定义推导；required 由可追溯的 runtime_references 判定。当前成员均无此依赖引用。A 类行为通过测试专用身份和引用验证，不创建生产能力，也不按具体能力名写分支。

### 1.3 2099 版本：已知与未证实

- 当前基线启动代码没有写入 `2099-01-01T00:00:00Z` 的语句；针对 bootstrap 和原样板测试的本地全部 Git 历史搜索也无该字面量的提交记录。旧样板代码写的是传入的 now，而非 2099（基线 `backend/app/services/bootstrap.py:604`、`:654`）。
- 已确认“时间影响版本选择”的机制：运行时先按是否发布，再按 created_at 和版本 ID 降序选取（`backend/app/services/review_service.py:1897` 起）。旧样板代码注释也明确说明刷新时间是为了让种子压过用户发布的自定义版本。**因此，2099 值会在这种排序中占先；这是作用，不是写入来源的证据。**
- 本机实际行的写入人、脚本、时间及意图仍是 **unverified**。沙箱访问 PostgreSQL 返回 Operation not permitted，不能核对该行或审计链；不把推测写成来源结论。没有修改该历史行。
- 为防历史未来时间导致“新种子排不到最新 → 每次再插入”，仅当内容确实改变且旧最新时间不早于 now，新行使用旧最新时间加一秒；旧行时间不动。created_at 是 TEXT，必须跨过一整秒，避免 `.000001+00:00` 字面排序落后于同秒的 `Z`（`backend/app/services/seed_skill_policy.py:120`）。内容相同则连这个时间计算都不执行。已有 2099 数据因此仍可能使后继版本显示未来日期；本次不迁移历史时间，也不改全平台排序。

## 2. 实现与指纹口径

目标：四路播种遵循同一生命周期守卫；重复启动只在最新版本内容不同或版本缺失时插入；平台禁止删除内置能力；首次安装输出保持基线。验收分别验证数据库内容、生命周期拒绝和并发行锁，不以单测替代真实 PostgreSQL 证明。

- 共用 `lock_seed_skill()`，按 skill_code `SELECT * ... FOR UPDATE`（`backend/app/services/seed_skill_policy.py:49`）。B 类 archived 且 archived_by != system 就在任何该路写操作前返回；NULL 操作人沿用 #890 的保守处理。样板和演示的后续资源绑定也排除被跳过的能力，通讯录不再重启后强制启用。
- `archive_skill()` 的初次读取同样 FOR UPDATE（`backend/app/services/skill_lifecycle_service.py:167`），与播种互斥；A 类拒绝归档，给出中文原因。启动缺失行的创建仍由已有 startup advisory lock 串行化，不增加锁体系。
- 共用 `ensure_seed_version()`（`backend/app/services/seed_skill_policy.py:99`）：查询该能力所有版本中的最新版本，**不依赖 release_note，也不限已发布版本**。内容相同保留现有版本 ID、内容、is_published、created_at；内容不同追加一次，历史内容不覆盖。A 类相同内容时可修复发布/校验/运行就绪标志，不刷新时间。
- `guarded_delete_skill()` 在任何依赖清理之前按同一目录拒绝全部种子，包括 force（`backend/app/services/skill_lifecycle_service.py:304`），消息为“系统内置能力只能归档，不能删除”；生命周期 impact 同步声明限制（`:110`）。普通非种子删除逻辑保留。

指纹为 SHA-256。精确字段集合见 `backend/app/services/seed_skill_policy.py:65` 的 CONTENT_FIELDS：意图/逻辑/禁忌、输入输出 schema、skill_config、DSL/规则、section/facts/report/reasoning、runtime/adapter/protocol/policy/bundles、launch/completion/evidence/tool 定义、包及方法/目录/快照等资源标识和路径、authoring_meta。JSON 字符串先解析，键排序、紧凑序列化、UTF-8；对象键顺序和空白不影响，数组顺序影响。缺省 runtime_mode / protocol / pack_format / entry_shell_policy 按数据库默认值补齐；其他缺项为 null。比较字段覆盖自定义最新版本中种子未显式填写的执行配置。

不纳入：生成 ID、时间、version_label、release_note、is_published、校验/运行就绪结果、发布审计/试运行记录、authoring_source/source_type 等来源标签和管理员自动选择开关。它们不作为种子执行内容的修订依据；不因管理员改发布说明而复制一份内容。包内容哈希及 method_compile_hash 纳入；部署路径作为执行资源定位字段纳入。没有新增数据库列或持久化指纹。

## 3. 改动文件

| 文件 | 改动 |
| --- | --- |
| backend/app/services/seed_skill_policy.py | 统一成员目录、A/B 策略、归档行锁守卫、确定性指纹、版本追加/复用 |
| backend/app/services/bootstrap.py | 四路接入共用机制，过滤归档种子的后续绑定，保留首次插入载荷 |
| backend/app/services/skill_lifecycle_service.py | 删除保护、A 类归档拒绝、归档行锁、impact 一致性 |
| backend/tests/unit/test_seed_lifecycle.py | 18 项离线验收；实际执行 SQL，替换 PostgreSQL 存储与独立资源播种 |
| backend/tests/unit/test_seed_lifecycle_pg.py | 6 项真实 PostgreSQL 验收，包括 archive_skill 与锁冲突 |
| backend/tests/fixtures/seed_pre_f3_snapshot.json | 从原始 HEAD 安装结果生成的逐能力字段摘要与版本数量快照 |
| backend/tests/unit/test_ppi_single_agentic_skill_bundle.py | 原 SQL 占位符测试接入共用模块的存储边界，保留原断言 |
| scripts/acceptance/offline_manifest.json | 新增 F3 清单，包含新测试、原样板与相关回归 |
| tasks/skill-framework-v2/fixes/impl-F3-report.md | 本报告 |

## 4. 测试结果

### 4.1 已执行并通过

最终一次运行 **43 项，43 通过，0 失败，0 错误**：

| 测试选择 | 数量 |
| --- | --- |
| tests.unit.test_seed_lifecycle | 18 |
| tests.unit.test_skill_lifecycle_service | 6 |
| tests.unit.test_sample_skill_bootstrap.SampleSkillBootstrapDslTests | 1 |
| tests.unit.test_ppi_rule_asset_bootstrap | 4 |
| tests.unit.test_ppi_single_agentic_skill_bundle | 10 |
| tests.unit.test_skill_delete_api | 3 |
| tests.unit.test_workflow_v2_publish_proof.TestPublishBypassRoutes.test_bootstrap_seeding_refuses_a_v2_definition | 1 |

离线验收覆盖：14 项首次安装各一个已发布版本；对照原始 HEAD 的字段摘要一致；全部 B 管理员归档后重启两次不变；未归档内容不变重启两次不变；最新内容改变或种子定义改变恰好追加一次；缺失版本重建；发布说明变化不复制；2099 行不导致反复追加；同内容不改发布时间/发布标志；system 与 NULL 归档操作人；A 策略专用 fixture 的缺失重建、元数据自愈和归档/删除拒绝；全部 B 普通/force 删除拒绝；归档后的资源绑定不重新启用。

快照范围：真实执行四路 skills / skill_versions / 包 SQL；比较表定义覆盖的能力/版本字段及种子拥有的迁移字段，含其默认值；JSON 规范化；排除随机 ID、创建/更新时间，工作区路径替换为 `<REPO>`。基线源是报告开头 HEAD，首次 **14 能力 / 14 版本**。KB/规则/通讯录的独立播种被替换，未据此声称整个首次部署的 PostgreSQL/资源结果已实机验收；另写真实 PostgreSQL 快照测试承担该验证。

改动前同一离线验收最初 3 项中 1 通过、2 失败，分别复现重复启动改写版本行、管理员归档后仍发生写入。随后又用原始 HEAD 独立复现发布说明变化后的 14 → 24，未把后改代码当作基线。

测试启动方式：`YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true STORAGE_ROOT=/tmp/f3-offline-storage PYTHONPYCACHEPREFIX=/tmp/f3-pycache PYTHONPATH=backend backend/.venv/bin/python`；在内联 runner 中设置 `builtins._yxdp2_test_bootstrap_done=True`、`builtins._yxdp2_test_mode=True`，再由 unittest 加载上述明确选择。此处只绕开统一测试夹具在沙箱里无法绑定端口的私有 Redis 启动步骤；离线用例自身仍完整执行，不读取本地环境文件。

`git diff --check`、六个变动 Python 文件的 AST 检查和 manifest JSON 解析通过。没有执行 Git stage/commit/push/merge，也没有启动/重启应用或调用模型。

### 4.2 未能运行的真实验收

- 127.0.0.1:5432 和 :6379 连接探测均被沙箱拒绝（PermissionError，errno=1）。标准测试入口也在隔离 Redis 的本地 bind 阶段被拒绝，进程未启动。
- 另用上述 runner 尝试 `tests.unit.test_seed_lifecycle_pg` + 完整 `tests.unit.test_sample_skill_bootstrap`：选择 23 个方法；新增 6 个 PG 方法均在 setUp 建测试 schema 时遭 OperationalError / Operation not permitted；原样板两个数据库测试类在 setUpClass 同样失败，挡住 16 个方法；只有独立 DSL 方法进入测试体并通过。unittest 计数为 testsRun=7、errors=8（含两个类级错误），不是“7 项通过”。
- 因而未验证：真实 PostgreSQL 的空库完整播种、archive_skill 后两次启动、PG 下变更一次/幂等、真实行锁阻塞、原样板数据库回归。新 PG 测试已写入清单；**不能宣称 test_sample_skill_bootstrap.py 全部通过**。
- 没有连接生产数据库，也没有读取敏感环境文件或输出实际连接串/凭据。

## 5. 偏差与结论

- A 类实际为空；只对有依据的 B 类实施生产分类。A 行为用测试 fixture 验证，不能替代一个不存在的生产 A 种子的实机验证。
- 已证明发布说明参与匹配可造成重复版本，但尚未证明它就是 10-15 本机每次新增的实际触发链。2099 的排序作用明确，写入来源与用途意图未能从当前代码或数据库审计确认。
- 新版本遇到未来时间时保留单调排序，可能继承未来日期；这是避免重复追加和旧内容继续占先所必需的兼容处理，不是对既有 2099 记录来源的认可。历史数据清理留待取得证据后另行处理。
- 本次只修改平台播种与生命周期机制，不创建/迁移/接线生产 skill，不改变技能内容、模型策略或运行轨。已读 SKILL_CREATION_PROTOCOL；其 skill 接线方案流程对此机制修复为 N/A，不增加新的接线批准环节。

Now：实现及离线回归完成。Later：在允许访问的隔离 PostgreSQL/Redis 环境运行 F3 清单，并核对本机 2099 行和重启新增版本的审计来源。Not needed：新服务、数据库迁移、全平台版本协议、模型调用、大规模评测。

由于真实 PostgreSQL 验收与明确要求的 2099 来源核查仍有缺口，本报告不标记整体交付 READY。

BLOCKED

## F3b

### 目标、根因与完成条件

本节取代上文 F3 中“以所有版本中的最新版本比较”“相同内容时 required 可重新发布”“路径属于内容”“种子重新宣告发布”的规则；其余 F3 事实与历史验收记录保留。

目标：管理员决定优先。四路启动播种只补缺和升级种子自身的内容，管理员自定义版本不构成种子升级理由。完成条件：管理员发布后重启两次，版本数和生效版本不变；种子确有内容变化时只追加一次，发布或草稿由当前实际选中的版本来源决定；部署路径变化不产生内容版本。

根因链：F3 的 `ensure_seed_version` 比较所有版本中的最新版本 → 管理员新版本与代码种子不同 → 误判种子升级并追加已发布版本 → 运行时 published/created_at/ID 排序可能转向种子。旧样板测试明确要求种子重新宣告发布，因而与本次原则冲突。另一个独立原因是部署路径进入内容指纹，导致换目录被误判为内容变化。

### 实现与选择依据

- 身份字段使用现有 `skill_versions.authoring_source='platform_seed'`，不新增列。该字段表示版本创作来源，Agentic 种子原已使用该值；平台发布在 `skill_service.py:3705` 改写 release_note、发布标志及 launch contract，后续快照改写定位/快照字段，保留 authoring_source。普通创作新版本在 `skill_service.py:2434` 写入 `manual`，不会因从种子起草而继承种子身份。四路插入统一强制写种子标记，不再让演示路径的 `platform_demo` 创作来源承担长期身份。
- `seed_skill_policy.py:118` 读取该能力版本历史，只把带标记的行和可识别的历史种子纳入种子集合。无标记的历史行，release_note 等于调用者原有种子说明（seed、platform_demo 或传入的专用值），或指纹与当前种子相同，就首次补标记。没有按具体能力名写识别分支。发布说明已被改写但内容相同的历史行也能迁移；说明及内容都已改变且无标记的行保守作为管理员版本，不猜测其来源。
- 比较对象为最新种子版本。相同内容直接返回；除首次补身份和明确的路径刷新外，不修改内容、发布时间、发布标志、验证/运行就绪状态。原 F3 的 required 同内容重新发布分支已移除；身份必需性不覆盖管理员的发布决定。
- 内容不同或种子历史缺失时，追加新种子。生效版本按现有运行时 `review_service.py:1897` 起的规则判断：已发布优先，随后 created_at、skill_version_id 降序。生效版本是种子或全无版本时，新种子发布并执行旧版本退发布的既有状态转换；生效的是管理员已发布版本时，只追加未发布草稿，不修改管理员版本或其生效状态。DEFAULT、样板、演示、Agentic 均通过同一个 helper，DEFAULT 不再遇到已存在能力就跳过版本检查。
- 从 `CONTENT_FIELDS` 去掉 `bundle_root_path`、`skill_md_path`、`snapshot_path`、`source_ref`。同内容时只对最新种子版本刷新调用者显式提供的这些定位列，不改版本 ID、时间或发布状态；未提供的快照路径保留。`method_compile_hash`、DSL/配置内的 package_hash 等内容寻址仍参与比较。另排除发布时生成的 `snapshot_digest`：它是发布快照产物，种子定义未提供它，不能因管理员执行一次发布便误判代码内容升级；真正的内容字段和种子编译/包哈希仍参与比较。
- created_at 解析与递增包在 try/except 中，非法值、无时区值、溢出退回 now。有效未来时间仍沿用 F3 的整秒递增兼容；坏时间在种子自身的排序中置后，防止修复后仍被坏行占先而每次启动追加。运行时全平台排序未改。

本次仅修改平台播种机制及测试，不创建、改造或接线生产 skill。已读 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`；主轨选择、资产库存及接线方案步骤为 N/A，原因是没有新增或修改执行内容、运行轨与接线。用户已明确授权本次机制修复。

### 测试与快照

已将 `SeedSelectionAfterCustomPublishTests` 的 docstring 和断言改为“管理员决定优先”，移除“重启重新宣告种子发布”的旧预期，新增三个隔离 PG schema 的场景：管理员发布后两次启动不变；代码种子改变只追加一个草稿；未自定义时选择带 pipeline/pipeline_plan 的样板种子。该类逐测试隔离，避免新原则下管理员状态跨测试保留而互相污染。

样板在管理员未自定义时仍选择种子，原有 pipeline 及有效 pipeline_plan 保留。V2 分发实现未修改，仍消费实际选中版本的配置；管理员选择不含 pipeline 的版本时，启动不会为强行分发 V2 而替换它。离线用例验证种子配置保留；真实 `_resolve_selected_skill_snapshots` 选择验证写在 PG 用例中，受下述环境限制尚未执行。

离线生命周期测试覆盖全部 14 个种子，因而四路各有覆盖：

- 最新种子内容与代码不同 → 追加一次并发布成为生效版本；只是管理员自定义版本不同 → 不追加，重启两次管理员行及版本数保持。
- 种子内容变化且管理员版本生效 → 追加一次草稿，重启两次不再追加，管理员版本逐字段不变；仅有管理员历史、没有种子历史时也只补一个草稿。
- 同内容不同路径 → 最新种子原地刷新，不追加；管理员版本不被路径刷新修改。
- 历史发布说明仍可识别且内容已变化 → 补标记后升级一次；发布说明被改写但内容相同 → 补标记、不追加。
- 同内容不重新发布、不刷新时间；无时区、非法和溢出时间不会阻断升级，下一次仍不重复追加；已有归档、删除保护和行锁调用断言保留。

首次安装快照从原始提交 `31a475c65c929d655dd15b9eddeb18297454fd3c` 的 bootstrap 源码重新执行生成，未以修复后的输出充当基线。比较范围扩展到 **skills、skill_versions、skill_packages：14 能力 / 14 版本 / 2 包**。JSON/工作区路径规范化；随机 ID 和时间排除，包的 materialized ID 关系转换为 skill_code / version_label 后比较。唯一新增来源差异 authoring_source 排除出基线内容摘要，同时另断言首次安装全部版本有 platform_seed 标记。KB/规则/通讯录独立播种仍被离线替换，不据此声称完整 PG 首次部署已通过。

已执行离线回归 **52 项，52 通过，0 失败，0 错误**：

| 测试选择 | 数量 |
| --- | ---: |
| tests.unit.test_seed_lifecycle | 27 |
| tests.unit.test_skill_lifecycle_service | 6 |
| tests.unit.test_sample_skill_bootstrap.SampleSkillBootstrapDslTests | 1 |
| tests.unit.test_ppi_single_agentic_skill_bundle | 10 |
| tests.unit.test_ppi_rule_asset_bootstrap | 4 |
| tests.unit.test_skill_delete_api | 3 |
| tests.unit.test_workflow_v2_publish_proof.TestPublishBypassRoutes.test_bootstrap_seeding_refuses_a_v2_definition | 1 |

最终补强“代码定义实际改变后成为生效版本”的断言后，单独重跑该方法 1 项通过。修复前先执行新增的三个复现方法：管理员重启和草稿场景各失败，时间场景三个 subtest 分别抛 ValueError、TypeError、OverflowError；没有把计划测试写为已通过。

执行环境：`YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true STORAGE_ROOT=/tmp/f3b-offline-storage PYTHONPYCACHEPREFIX=/tmp/f3b-pycache PYTHONPATH=backend backend/.venv/bin/python`，内联 runner 设置 `builtins._yxdp2_test_bootstrap_done=True`、`builtins._yxdp2_test_mode=True`，再加载上表明确选择。与 F3 一样只绕开沙箱无法 bind 的私有 Redis 夹具，离线测试体完整执行，测试模式禁止加载本地 .env。

真实 PG 用例已更新和补齐：`test_seed_lifecycle_pg` 共 11 个方法，包含四路管理员发布、种子升级草稿、生效种子升级、路径刷新、历史身份补标记、坏时间、快照和既有行锁/生命周期验收。已尝试该模块及完整 `test_sample_skill_bootstrap`，共选择 30 个方法。PG 连接 `127.0.0.1:5432` 被沙箱以 `Operation not permitted` 拒绝：11 个 PG 方法和 3 个新版样板选择方法在 setUp 失败，原样板类的 15 个方法被 setUpClass 失败阻挡，只有 1 个独立 DSL 方法通过。unittest 实际计数 **testsRun=15、errors=15**（包含 1 个类级错误）；这不是 15 项测试体运行或通过。真实 PostgreSQL 行锁、真实运行时版本冻结选择及完整首次安装仍未验证。

`git diff --check`、5 个 F3b 变动 Python 文件 AST 和快照 JSON 解析通过。没有 Git 写操作、读取 .env/secrets、启动/重启服务、调用模型、创建数据库迁移或增加具体能力名特判。原有 F3 的 bootstrap、生命周期服务、清单修改继续保留；本次没有改写这些已有工作。

### 交付边界

Now：F3b 机制修改、旧测试改写、离线验收与包快照完成。Later：在允许访问的隔离 PG 环境运行上述 29 个数据库方法；F3 原报告的 2099 来源核查仍未验证。Not needed：新数据库列、新服务、全平台排序/发布协议改造、生产 skill 内容或 V2 分发改造。

READY 仅指本次 F3b 修改交付与用户允许在沙箱完成的验收；不把 F3 历史报告中的真实 PG 和 2099 来源缺口改写为已验证。

READY

## F3c

### 目标及因果链

本节覆盖 F3/F3b 的身份标记、生效版本、指纹和测试结论。目标是管理员决定优先：启动只安装缺失种子、升级代码种子；不覆盖或下架管理员版本，不复活管理员归档能力；空库安装除新增身份键外与当前 `origin/main` 一致。

两个已确认的错误链：

- F3b 强制覆盖 `authoring_source` → 发布门禁按该字段分派并拒绝未知来源 → 原本能发布的 manual 样板升级草稿和回滚被阻断。
- F3b 只看运行时排序第一的已发布版本 → 历史“双已发布”且种子排第一时忽略管理员版本 → 播种升级执行全体退发布，改变管理员决定。

另修正：未发布版本回退选择可能选最新草稿，所以“全部下架”时连新种子草稿也不能追加。没有改全平台运行时排序、发布门禁、生产 skill 内容或执行接线。已读 `SKILL_CREATION_PROTOCOL.md`；主轨、资产库存与新接线方案为 N/A，因为本次仅修已授权的平台播种机制。

### 身份位置及读写核对

使用现有 `skill_versions.authoring_meta_json` 中专用键 `_platform_seed_version_id`，值必须等于本行 `skill_version_id`。没有新增数据库列。只有 `seed_skill_policy.py` 解释这个键；版本 ID 绑定使普通创作/评测克隆即使拷贝整份 JSON，也不会继承种子身份。

| 路径 | 现场核对 |
| --- | --- |
| `seed_skill_policy.py:110` / `:147` / `:166` | 新种子和一次性历史识别写键；只有该策略按键判断身份，不改 `authoring_source` |
| `skill_normalizer/publish_gate.py:781`、`:811` 起 | 分派仍按原有 `authoring_source`；未知专用键不参与门禁，不改写键 |
| `skill_normalizer/publish_readiness.py:20` 起 | 读取来源、运行轨和试运行信息；不解释或修改种子键 |
| `skill_service.py:3432` / `:3693` 起 | `publish_version` 读取 JSON 中的 bundle_assets/schema_version 等已知业务键；更新发布状态、说明、launch contract 等，不更新本行身份键 |
| `skill_service.py:3885` 起 | `rollback_skill` 走原门禁，按标签定位、切发布状态；不修改身份键 |
| `skill_snapshot_service.py:90`、`:137`、`:201` | JSON 随快照导出，行上只更新 snapshot_digest/snapshot_path；不重写身份键 |
| `authoring_table_batch_service.py:10` / `:51` | 发布后 hook 读取自己的 intent/schema 字段；需要写元数据时在原 dict 上增加业务键，保留其他键；本次种子不声明该 intent |
| `skill_service.py:2110` / `:2382` 起 | 新创作可继承 authoring_meta，新行 ID 不匹配旧种子键，因此仍归管理员 |
| `patient_record_publish_service.py:17` / `:29` 起、`launch_contract_service.py:1230` | 试运行内容指纹不含整份 authoring_meta，只取自己的 evidence_required；launch 推断只取 form_source 等已知键，不解释种子键 |

四路 `authoring_source` 保持 `origin/main` 原值：DEFAULT/样板由表默认值得到 `manual`，演示为 `platform_demo`，Agentic 路径保留基线原有的 `platform_seed`。**不再把它们统一覆盖成身份标记。** 不迁移 F3/F3b 在本机写过的来源字段，也不扩展原门禁允许的来源。真实发布/回滚回归针对原来可走 manual 门禁的通用样板，不声称演示等原有来源从此可绕过门禁。

历史识别只在该能力尚无有效标记行时启用：原播种说明匹配或声明内容相同才补键；有标记后，不再用说明或相同内容给后来克隆补身份。无标记且说明/内容都已改的历史行继续保守视为管理员版本。

### 生效版本规则

| 当前版本历史 | 种子内容改变时 |
| --- | --- |
| 无任何版本行 | 按基线载荷首次安装并发布；原始标签保留 |
| 有历史，但没有任何已发布版本 | 直接返回，不补标记、不刷新路径、不追加草稿、不重新发布 |
| 任意已发布非种子版本存在 | 只追加一个未发布种子草稿；不对任何原版本执行退发布 |
| 已发布版本全部为种子 | 追加并发布新种子，按既有方式退发布旧种子 |
| 最新种子声明内容相同 | 复用原行；仅刷新显式声明的部署定位，不改时间、发布标志或业务内容 |

历史“双已发布”的处理：无论运行时排序第一的是种子还是管理员版本，都进入“管理员已有发布”分支；原先两行的发布标志和当前运行时选择保持原样，内容变化只追加草稿。首次部署不执行“恢复管理员版本生效”的数据迁移。

新追加标签使用 `<原标签>-seed-<内容指纹前8位>`；若同一能力已有这个标签，再追加 `-2`、`-3` 等。包括内容往返修订，标签也唯一；不改历史标签。由既有能力行锁/启动 advisory lock 串行化播种，不引入新的锁或列。

### 指纹字段清单与启动安全

实际比较字段是 `CONTENT_FIELDS` 与本次种子 `values` 键的交集；只给这些字段补表默认值。当前四路的精确集合（`_json` 表示原列名，不代表删减 JSON 内容）：

- DEFAULT：`clinical_intent, logic_notes, contraindication_notes, input_schema_json, output_schema_json, rule_templates_json, risk_mapping_rules_json, compiled_dsl_json`。
- 样板：DEFAULT 集合再加 `skill_config_json, entry_shell_policy`。
- 演示：`clinical_intent, logic_notes, input_schema_json, output_schema_json, skill_config_json, compiled_dsl_json, section_schema_json, facts_contract_json, report_template_json, authoring_meta_json, runtime_adapter, authoring_bundle_json, runtime_bundle_json, launch_contract_json, package_id, method_version, method_compile_hash`。
- Agentic：`clinical_intent, logic_notes, input_schema_json, output_schema_json, skill_config_json, compiled_dsl_json, runtime_adapter, runtime_mode, execution_protocol, agent_policy_json, pack_format, package_id, launch_contract_json, entry_shell_policy, output_object_types_json, method_version, method_compile_hash`。

缺省映射保留 `pack_format=native_json, runtime_mode=default, execution_protocol=code_block_v1, entry_shell_policy=auto`，其他缺项为 null。JSON 解析后排序键、紧凑序列化、UTF-8、SHA-256，数组顺序仍影响结果。专用身份键不参与内容比较。`skill_md_file_id`、`bundle_root_path`、`skill_md_path`、`snapshot_path`、`source_ref` 不参与指纹；在 JSON 对象内嵌套出现的这些定位键也排除，因为当前包的 runtime/authoring bundle 确实含 `source_package.bundle_root_path`。同内容时按种子显式提供的定位原地刷新（包括嵌套定位），保留其他存量字段。

种子没有声明的发布推断字段不参与比较，因此 DEFAULT/样板发布时生成的 `launch_contract_json` 不会成为代码升级理由。种子自己声明的 launch contract 仍属内容。`report_template_json.output_path` 是输出协议定义，不按部署定位排除；包哈希/编译哈希也保留。版本 ID、标签、时间、发布/校验状态、来源、快照摘要等不参与指纹。

`seed_policies()` 对每个演示文件分别读取；缺失、损坏或结构错误只 warning 并跳过该定义。逐版本指纹/历史识别使用独立 try/except，包括 NaN、Infinity、任意 Exception；坏行只被跳过，日志只记版本 ID 和异常类型。数据库写入错误不被吞掉。定义本身不可指纹化时也 warning 跳过，不让内容编码异常阻断启动。

### 基线及测试

空库快照已从当前 `origin/main` 的 bootstrap 源码独立执行重新生成：`f59da1465939ac15587492b2ac90b3f953aa4f50`，14 能力 / 14 版本 / 2 包。`SeedStore.snapshot()` **包含 authoring_source**，只移除 JSON 专用身份键和原先已排除的随机 ID/时间；保留其余字段，路径做工作区占位规范化。快照仍覆盖 modeled skills/skill_versions/skill_packages 与种子拥有的迁移列，独立 KB/规则/通讯录副作用在离线快照中替换，不把它冒充整库真实 PG 首装验收。

`test_seed_lifecycle_pg.setUp` 已在设置 PG_SCHEMA、清缓存之后先 `init_db()`，再播种，和 `SeedSelectionAfterCustomPublishTests` 一致。更正原报告：F3/F3b 未排除“设置 schema 后没有初始化表”的夹具问题，其“沙箱拒绝连接”不能证明宿主机不可跑；不能用环境说法掩盖该缺陷。本轮标准入口和独立连接探测分别实际尝试：私有 Redis bind、PostgreSQL TCP 及 Unix socket 都返回 PermissionError(errno=1)。当前会话没有可在宿主机非沙箱执行的入口，且不允许提权，所以不能宣称宿主机验收已跑通。

本轮已补 PG 用例（门禁与状态转换不 mock）：管理员真实 `publish_version` 发布自定义版本 → 代码种子升级形成草稿 → 管理员真实发布草稿 → 真实 `rollback_skill` 按唯一标签回到该种子；另有真实发布后推断 launch contract、重启两次不增版；双已发布保留；全部下架不追加。上述 PG 方法本轮都被连接限制挡在 setUp，**尚未进入测试体**。

实际结果分为三组，避免把类级 setUp 错误算成测试通过：

| 指定主回归 | 结果 |
| --- | --- |
| `test_seed_lifecycle` | 35/35 通过；覆盖四路管理员优先、双已发布、全部下架、克隆身份、NaN/Infinity/任意指纹异常、嵌套路径、标签唯一、归档与删除 |
| `test_skill_lifecycle_service` | 6/6 通过 |
| `test_ppi_single_agentic_skill_bundle` | 10/10 通过 |
| `test_ppi_rule_asset_bootstrap` | 4/4 通过 |
| `test_skill_delete_api` | 3/3 通过 |
| `test_sample_skill_bootstrap` | 独立 DSL 1 项通过；3 项隔离 PG 选择测试 setUp 连接失败；原样板类 15 项被 setUpClass 连接失败阻挡 |
| `test_seed_lifecycle_pg` | 15 项均在 setUp 连接失败，测试体未运行 |
| 原 V2 bootstrap publish-bypass 负例 | 1/1 通过 |

主回归总共选择 **93 个方法**；unittest 实际 **testsRun=78、failures=0、errors=19**（18 个方法级 setUp 错误 + 1 个类级错误），**60 项通过**，其余 33 项缺真实 PG 证据。此前单独离线选择同样 60 项全过；最后主回归包含了后续新增的任意指纹异常分支。

按 `rg -l 'publish_gate|publish_readiness' backend/tests/unit -g '*.py'` 发现并尝试 **24 个相关模块、535 个方法**。首轮命令少了仓库根 PYTHONPATH，导致 `test_skill_external_operation_tools` 加载失败；补为 `PYTHONPATH=backend:.` 后，该模块 110 项已实跑，109 通过，1 项持久化 trace 测试因 PG 连接池超时错误。不是遗留未加载模块。

| 发布门禁相关模块 | 结果 |
| --- | --- |
| `test_skill_normalizer_publish_readiness` / `test_publish_gate_errors` / `test_document_targeted_publish_gate` / `test_authoring_source_dispatch_is_version_scoped` | 分别 6 / 5 / 6 / 1 项全通过 |
| `test_skill_normalizer_publish_gate` | 39 项因类级 PG 初始化连接失败未进入测试体 |
| `test_default_agent_capability_decision` / `test_content_deployment_service` / `test_skill_normalizer_api` | 分别 13 / 21 / 19 项全通过 |
| `test_skill_normalizer_nl_pipeline` / `test_skill_normalizer_method_registry` / `test_skill_normalizer_hybrid_contract` | 分别 28 / 16 / 7 项全通过 |
| `test_document_distillation_phase_c_review_workbench` / `test_workflow_v2_studio_projection` | 分别 6 / 21 项全通过 |
| `test_skill_editor_backend` | 41 项通过，7 项 API 断言失败（返回 500）；同 7 项单独复跑仍失败。这些路径仍依赖真实 PG 连接，但本轮未独立完成 500 的完整因果隔离；未改其业务实现或把返回值 mock 成通过 |
| `test_child_skill_completion_contract` | 49 项通过，4 项运行时测试因 PG 连接池超时错误 |
| `test_skill_external_operation_tools` | 修正测试命令后 109 项通过，1 项 PG 连接池超时错误 |
| `test_record_per_object_fanout` / `test_local_rules_current_mode` / `test_content_general_lifecycle` | 分别 9 / 16 / 5 项通过；各自 PG 类的 26 / 1 / 38 项被类级连接失败阻挡 |
| `test_batch_check_summary_pg` / `test_chart_qc_cache_service` / `test_batch_check_pg` / `test_workflow_cards_runs_pg` / `test_publish_patient_record_trial` | 分别 10 / 7 / 12 / 4 / 8 项被类级 PG 初始化连接失败阻挡 |

去除命令修正前的 loader 占位和单独复跑的重复方法后，24 模块共 **378 项通过、7 项断言失败、5 项方法级连接错误、145 项因 9 个类级初始化错误未运行**，合计 535。保留原始 runner 计数：首轮 `testsRun=281, failures=7, errors=14`（包含 loader 占位及 9 个类级错误）；修正命令后的 external-operation 模块加 7 项 API 复跑为 `testsRun=117, failures=7, errors=1`。不把这两组简单相加。

执行命令使用 `YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true PYTHONPYCACHEPREFIX=/tmp/f3c-pycache PYTHONPATH=backend:. backend/.venv/bin/python /tmp/f3c_run_tests.py <模块/方法>`。runner 只绕过无法绑定端口的私有 Redis 初始化，使用内置测试库目标、loopback/测试库网络守卫、1 秒连接池获取超时及 mock 模型；没有绕过发布门禁或 PG 测试体。标准 unittest 初始化入口另试，确实在私有 Redis bind 抛 PermissionError。日志在 `/tmp/f3c-requested-result.txt`、`/tmp/f3c-all-gates-result.txt`、`/tmp/f3c-gate-recheck-result.txt`；敏感诊断行在输出前过滤。

首装快照由 `/tmp/f3c_snapshot.py` 从 origin/main 生成，比较用例通过。变动 Python AST、快照与 manifest JSON 解析、`git diff --check` 通过。F3 清单已加上直接发布门禁、就绪检查、错误映射、定向发布及来源分派回归。

### 偏差与交付边界

- 真实 PostgreSQL 发布/回滚、锁、首装和样板数据库回归仍缺证据；不以离线 SQL 替代，故本次不标 READY。
- 早期检查片段误带测试夹具的连接参数源码行及管理员初始化的口令处理源码行，未包含实际连接串、令牌或口令值；随后限定检索及过滤输出。这不符合本轮对源码行读取范围的约束。未打开 `.env`、`.env.*` 或 `secrets/`。
- 没有 Git 写操作、启动/重启服务、调用真实模型、添加数据库列或具体能力名特判；F3/F3b 的无关现有改动保留。这里只修机制，不追查或迁移历史 2099 行。

Now：8 项机制修复、离线回归、origin/main 首装快照及 PG 用例交付。Later：在可访问的宿主机隔离测试库执行全部 PG 验收。Not needed：新服务、全局发布政策修改、生产 skill 接线、历史生效版本迁移。

BLOCKED
