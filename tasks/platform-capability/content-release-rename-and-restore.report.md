# 内容发布增量改名与备份/恢复脚本修复

交付状态：READY。实现与离线验证完成，未提交、合并或部署。

工作区：`yxdp2-wt-crrename`；分支：`fix/content-release-rename-and-restore`；基线：`5160229509b7042beb49df5f6c3086c22875e628`。

## 目标与根因

完成条件：合成普通能力与批量能力经真实内容导出、回执登记、增量上传、预检、安装、试跑证明校验、批量准备、激活后，目标能力 ID 保持不变、名称与发布包一致；禁止的能力级变更在维护窗口和版本发布前拒绝。三个脚本问题用隔离文件与命令替身验证，不操作实际部署。

1. 单对象升级将整个 `skill` 投影视为不可变，因此名称变化直接被拒绝。批量预检只检查来源身份和首次安装冲突，没有执行同样的升级规则；物化复用旧 `skills` 行，仅创建版本，导致新包名称和目标名称不同。此时单对象新版本已发布，批量准备失败并保留写入维护窗口。
2. Qdrant 清理递归遍历与递归删除交错。文件量跨过 `find -exec … +` 的分批阈值后，父目录被删除，尚未完成的遍历报错；`set -e` 使恢复在数据库恢复前退出。
3. nginx 启动后立即请求健康端点，短暂连接重置会终止验收，跳过最终恢复结果写入。
4. 两个脚本固定使用单个生产 Compose 文件，丢失实际部署的项目名、profile 和覆盖文件，可能重建错误镜像/配置的应用容器。

## 字段判定

两种投影都使用 `general_skill_release_codec._SKILL_CONTENT`，共 13 个字段。此次不改变投影字段、内容哈希或包 schema。

| `skill` 字段 | 增量变化 | 判定依据 |
| --- | --- | --- |
| `skill_name` | 允许并写回 `skills` | 展示名称；资产身份继续由 code、来源环境和源 skill ID 决定。名称仍参与内容哈希。 |
| `skill_code` | 拒绝 | 发布资产 key 与身份依据。 |
| `skill_category` | 拒绝 | 能力分类进入能力发现/模型可见目录及包元数据；不是单纯标签文案。 |
| `applicable_review_type` | 拒绝 | 能力检索、审查类型匹配和编译上下文。 |
| `skill_scope` | 拒绝 | 启动材料/作用域推断。 |
| `capability_type` | 拒绝 | 能力分派和专用运行路径。 |
| `execution_profile` | 拒绝 | 执行配置与能力准入边界。 |
| `skill_kind` | 拒绝 | prompt/package/workflow 类型及装载方式。 |
| `domain_engine` | 拒绝 | general/clinical 引擎选择。 |
| `capability_family` | 拒绝 | 能力分类、规范化与运行快照声明。 |
| `domain_profile` | 拒绝 | 领域执行配置。 |
| `default_launch_contract` | 拒绝 | 默认启动合同与输入条件。 |
| `agent_product_profile` | 拒绝 | 产品能力暴露、启动和可用性配置，包含运行含义。 |

`skill` 投影和目标能力行没有 `description`/`brief` 字段，未自创新字段或改变包格式。现有说明来自版本的 `clinical_intent`、`authoring_meta.brief` 等，继续通过新版本安装、内容哈希及试跑证明更新；两种能力的说明更新均已覆盖。`logic_notes` 等推理说明不是纯展示元数据，仍属于既有版本内容更新，不进入能力级展示白名单。

## 改动与安全边界

- 单对象和批量调用同一字段比较函数。除名称外，字段增加、删除或值变化均返回 `general_skill_upgrade_skill_configuration_changed`，detail 列出变化字段。
- 批量 preflight 增加现有受管投影、冻结依赖、来源身份及活动运行检查；install 在获得维护窗口前重查计划。批量物化继续保留原有发布后检查阶段的依赖处理方式。
- 单对象安装、批量物化复用受管能力时写回名称及更新审计字段，再创建版本、核对实际目标投影。不改来源身份、内容漂移、绑定、试跑证明、发布或维护窗口门禁。
- 已存在其他能力的同名目标返回 `general_skill_upgrade_name_collision`，包括非受管能力；包内单对象/批量同名也提前拒绝。首次安装原有 key/name 冲突规则保留。
- `restore.sh` 的 Qdrant 清理加 `-maxdepth 1`，保留根目录 README，删除第一层运行目录及文件。扫描 `backup.sh` 和其他 shell 脚本：未发现另一处递归遍历中删除父目录的同类写法；`sync-bundles.sh` 只删除元数据普通文件，无此问题。
- nginx `/health` 在 120 秒窗口内每隔 2 秒重试，单请求连接上限 2 秒、总请求上限 5 秒。就绪后才继续原有功能验收；成功仍由原流程写 `restore-result.json`，持续失败仍判失败，不伪造证明。
- `scripts/lib/backup-restore-compose.sh` 为两个脚本的共同实现。`MEDAI_COMPOSE_ARGS` 可提供 `-p`、`--profile`、多个有序 `-f`，支持引号内空格路径；只做参数解析，不执行 shell 展开。脚本继续追加原有 env-file 参数。未设置或空值时原命令逐字不变。现有打包逻辑会复制所有 shell 库，无需另改交付格式。
- 运维手册补充备份/恢复必须使用同一 Compose 参数，以及 nginx 就绪等待说明。

本次文件范围（11 个，供后续精确提交）：

```text
backend/app/services/general_skill_release_codec.py
backend/app/services/content_deployment_service.py
backend/app/services/authoring_table_batch_service.py
backend/tests/unit/test_content_release_rename.py
backend/tests/unit/test_backup_restore_scripts.py
scripts/backup.sh
scripts/restore.sh
scripts/lib/backup-restore-compose.sh
scripts/acceptance/offline_manifest.json
docs/hospital-offline-deployment-runbook-2026-06-09.md
tasks/platform-capability/content-release-rename-and-restore.report.md
```

## 恢复与兼容

完整备份使用无表过滤的 `pg_dump`，恢复先重建数据库再完整导入，包含 `skills`、旧版本、受管资产和回执状态。因此 restore handoff + 对应备份的数据库恢复天然还原旧名称，无需额外名称补偿代码。仅切回旧版本指针不会恢复共享能力行的名称；此次没有把它伪装成完整恢复，原维护窗口和恢复证明流程保留。

包、投影、回执和恢复结果仍使用原 schema；新目标接受原 v1 包。旧代码没有获得改名能力，承接改名包前应更新目标应用，并满足原有构建 commit 与 schema capability 预检；本次没有绕过旧目标构建身份检查，也没有声称旧目标能执行新行为。

## 验证

| 验证 | 执行数字与结论 |
| --- | --- |
| 原始代码反证 | 在临时进程加载基线模块，3 项回归全部按预期失败：整体改名被 preflight 拒绝；只改批量名称在 prepare-batch 报 `general_batch_target_content_drift`；批量运行配置变化错误通过 preflight。 |
| 原始 find 反证 | 1800 个合成长文件名触发旧写法退出 1，出现缺失路径错误。新测试保留这一文件规模。 |
| 最终模块回归 | 20 个测试模块，322 项通过，0 失败、0 错误、0 跳过。包括引用改动生产模块的全部测试，以及现有部署/备份恢复/离线打包测试。 |
| 本次新增回归 | 23 项：字段策略 2、真实 PG 发布闭环与拒绝路径 11、脚本边界 10。均包含在上述 322 项中。 |
| Shell 语法 | `bash -n` 检查两个脚本和共同库通过；既有部署脚本语法测试通过。 |
| 平台离线验收 | 最终完整执行 3004 项，通过，0 失败、0 错误、0 跳过，741.575 秒；脚本退出码 0。使用全新隔离测试数据库，完成后清理该数据库。 |
| Manifest 与差异检查 | 原分组顺序和值保持不变，仅末尾追加一个分组；`git diff --check` 通过。 |

PG 回归使用合成数据、临时源 schema 和隔离测试数据库。导出、上传、预检、安装、回执登记、验证、prepare-batch、activate 均调用真实服务；试跑 proof 使用现有合成封存运行夹具，不调用真实模型。验证目标包括能力 ID 复用、版本新增、实际名称与哈希匹配、说明更新、两类运行配置拒绝、非受管同名冲突、包内重名、受管名称漂移，以及 install 前出现新冲突时无版本写入、无维护窗口。

平台首轮执行 3004 项，失败 3、错误 0、跳过 0；三个既有 Node 测试均因工作区缺少 `agent-runtime/node_modules` 而报 `ERR_MODULE_NOT_FOUND`。核对主仓与本工作区的 lockfile SHA256 完全一致后，临时链接主仓已有依赖供只读测试使用，没有安装依赖或修改主仓。三个失败用例复测通过（3 项、0 失败/错误/跳过），随后完整平台套件通过；没有修改范围外产品代码或跳过用例。临时依赖链接在验证完成后移除；再次运行 Node 验收需要准备该工作区对应 lockfile 的依赖。

模块回归日志：`/tmp/crrename-targeted-final.log`；原始模块反证：`/tmp/crrename-before.log`；平台首轮：`/tmp/crrename-platform.log`；三个 Node 用例复测：`/tmp/crrename-node-recheck.log`；平台最终验收：`/tmp/crrename-platform-final.log`。日志仅作本次本机执行记录，测试数字以完成后的 runner 汇总为准。

## 未做项

- 未运行真实 Docker 备份/恢复、SSH、验证机部署或真实模型试跑；脚本测试不能证明特定验证机镜像可启动。
- 未执行实际整库恢复演练；旧名恢复结论来自完整备份/恢复源码链路，不宣称已完成线上恢复。
- 未发布业务技能，未修改或重启本机 3000/8000 服务，未做 Git 写操作、提交、推送或合并；由 Claude 处理后续提交与合并。
- 未读取环境文件或 secrets，未打印连接配置/凭据值、患者信息。原有 `.codex-out/` 未改动。
- 后续目标机演练应使用准确 release 覆盖文件及同一 `MEDAI_COMPOSE_ARGS`。更广泛的运行配置升级、平台协议扩展和真实模型验证不在此次范围。
