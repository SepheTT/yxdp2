# 第 3 期：AI 修订的二进制文件继承计划

状态：**READY（计划可审查；不是实现、测试或运行验收通过）**。日期：2026-10-09。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-binfiles`；分支：`feat/authoring-binary-inheritance`；实读 HEAD 与 origin/main 均为 `8d7a0da37b8c03e3ba4f227902c2fb3fcf364dcd`。初始仅 `.codex-out/` 为 untracked，本轮只新增本文件，不修改输入计划、生产代码、数据库、运行态、Git index 或分支。

## 1. 冻结目标、正确性与范围

**唯一目标：**AI 修改能力文字、形成一个新版本时，未被用户显式删除或替换的基线文件全部按原 bytes 进入新 package；第 1 期表单上传的样例、模板、参考文件也按 file_id 进入宿主确定的目录落点。完整目录不再由模型可见文本集合定义。

输入：用户选定的精确 skill/version、该版本完整目录、文本候选、第 1 期表单 file_id/文件角色、用户显式文件操作。输出：新建未发布精确版本、独立 package/bundle、宿主文件清单与来源/hash、发布后的不可变快照；既有运行时、详情和内容发布读取同一版本文件集合。

完成条件：

1. 一个带 xlsx/docx/pdf/png 的 deep_agent 基线，AI 只改一段文字后 apply：新 version/package 独立，四个二进制逐路径 size、SHA-256 和 bytes 均与选定基线相同，旧目录不变。
2. 未投影的大文本、非 UTF-8 文件、超过 32 份的其余文件同样继承；省略候选条目和模型删除工具都不能删除基线文件。超过完整包配额时明确失败，不截断继承。
3. 表单新增文件按规定落点复制；替换和删除只能来自直接用户文件操作，目标、旧 hash、确认 revision 都可追溯。用户操作改动使原 prepared/候选确认与试跑核对失效。
4. 错基线、二进制漂移、源文件缺失/权限失效、路径逃逸、重名、超配额或复制失败均不能提交不完整新版本，不能改写旧包。重复 apply/提交后响应丢失返回同一精确版本。
5. 对同一新版本，draft package 清单、发布快照 manifest、详情文件清单、允许挂载的运行时 `/skill`、内容发布导出内 bundle 的业务文件 path/size/hash 一致。各层的宿主生成文件单列，不混用整个快照 digest 与逐文件 hash。

硬判范围：身份/ACL、精确版本、完整文件集合、bytes/hash、路径/配额、显式文件操作、正式 apply/publish 失败语义。非硬判范围：文件内容的专业正确性、Office/PDF 解析质量、模型是否会使用所有模板。证据要求：沿用所选 runtime 的既有证据与完成合同；`references/` 落盘不获得 `reference_original` 资格。

主执行轨：现有 `general_flexible / general / deep_agent / package` authoring create/revise → 正式 candidate/apply → `skill_service` version/publish → 既有 deep_agent 运行轨。支持现有两种 execution_protocol 的文件继承，不改变它们的工具资格。default/workflow/clinical 的改造 N/A：它们不是这次目录丢失的修复对象；业务 skill、临床 preset/医学规则选择 N/A：本轮修平台文件承载，不创作业务能力。

## 2. 现场事实、因果链与复用

已读 [AGENTS.md](../../AGENTS.md) 的 Decision and Execution Standard、[Skill 创建协议](../../docs/skill-authoring/SKILL_CREATION_PROTOCOL.md)、能力来源索引、最高优先级指南和规范；实读四份用户指定依据，并回查本分支 owner。历史报告不是本轮 E2E 证明。

输入依据：[平台事实 §1](../../.codex-out/authoring-v3-platform-facts.md)、[复用复核 §1](../../.codex-out/authoring-v3-reuse-recheck.md)、[第 1 期 §3.5 / PR2](../../.codex-out/authoring-v3-phase1-implementation-plan.md)、[内容发布 §4.1 / PR1–PR3](../../.codex-out/content-release-general-skills-plan.md)。这些是本次工作区输入副本；本计划的生产接线以本分支代码及后续真正合并的接口为准。

| 已核事实 | 本分支 owner / 调用点 | 结论 |
| --- | --- | --- |
| 导入按 bytes 落盘，最多 256 文件、单个 10 MiB、总 50 MiB | `backend/app/services/local_skill_package_service.py:LocalPackageUpload/_collect_uploaded_files/persist_skill_package_files/import_local_skill_package`；`compatibility_scanner.py:MAX_SINGLE_FILE_BYTES/MAX_BUNDLE_TOTAL_BYTES` | 复用，不另造二进制存储或 importer |
| 手工版本已有 bundle 回退继承；authoring revise 显式传新包覆盖回退 | `skill_service.py:create_skill_version`，约 1970–1991 行；`general_authoring_service.py:_revise_deep_agent_skill` | 修 authoring 合并链，不修改所有 create_skill_version 的继承语义。当前查询是按 created_at 最新行，不能把注释中的“published”当精确基线保证 |
| 修订仅投影最多 32 个 UTF-8 小文本 | `general_authoring_session_service.py:_read_bundle_files/project_baseline_snapshot`，1063 行起；`schemas/general_authoring.py:BundleFile/SkillDraftSpec` | 二进制、>262144 bytes、大量文件及保留控制文件不在模型候选中；当前投影还未同时保证文本总计 ≤1 MiB |
| 新 package 只由 SKILL.md 与候选文本重建 | `general_authoring_service.py:_apply_deep_agent_skill/_stage_deep_agent_package/_revise_deep_agent_skill`，779/1193/1282 行起 | 缺口发生在 apply 重建；旧目录仍存在不能证明新目录完整 |
| 现有冲突检查只 hash 文本投影；模型有删除文件工具 | `general_authoring_session_service.py:normalize_snapshot/snapshot_hash/_public_session`；`general_authoring_service.py:_assert_baseline_unchanged`；`general_authoring_agent_service.py:_tool_put_bundle_file/_tool_delete_bundle_file` | 要增加独立宿主目录 digest 和文件操作来源；不能把模型的删除调用视为用户授权 |
| 快照已经递归 read_bytes/write_bytes 并存 path/size/sha256 | `skill_snapshot_service.py:_copy_bundle_files/create_version_snapshot/get_version_snapshot`，55/103/216 行起 | 复用；排除隐藏文件和 __pycache__ 的原规则保持，缺失/不一致不能静默发布 |
| 两运行协议均传 version_meta.bundle_root_path 到沙箱 | `general_agent_runtime_service.py:run_deep_agent` 附近 848 行；`deep_agent_tool_runtime_service.py:run_tool_runtime_agent` 内 `LazySandboxSessionManager` 调用，3893 行附近；`sandbox_backend_adapter.py:create_sandbox_session` | 复用 `/skill:ro`；文本/JSON合同与环境仍限制工具，不为二进制增加执行权限 |
| 现有详情来源和二进制预览存在边界 | `skill_resources_service.py:_load_best_version/_package_file_group`；`skill_package_service.py:list_skill_package_files/read_skill_package_file`；`skill_snapshot_service.py:get_version_snapshot_detail` | 第 1 期 PR5 负责精确版本详情，本期只补本次文件元数据/消费核对；不能以 replace 解码字符串渲染二进制 |
| 文件 ACL 与原 bytes resolver 已有 | `library_file_service.py:get_file_or_raise`；`core/storage.py:open_for_read/read_bytes` | 复用 service-level ACL 与 storage resolver，追加 active/源类型检查；不调用会刷新状态并 commit 的 library 下载 endpoint helper 来做 package 事务 |

因果链：整包 bytes 已保存 → 选定基线被裁剪成文本 → 候选只携带部分文本 → apply 显式新包取代旧 bundle → 未投影文件消失。最短修法是**完整基线复制 + 文本差量覆盖 + 用户文件操作**，不扩大模型文本预算、不 base64 编码 Office 文件、不重新生成二进制。

实时只读库存查询：`127.0.0.1:8000` 上 readiness、runtime catalog、products、method-types、capabilities、skills、packages、kb/documents、rule collections、sandbox settings 均返回 200。结果为 authoring_ready=true（当前现有 route=qwen3.8-27b，仅记录，不改路由）、catalog revision=`59dd8d28c4076e5d894a563c4d90448fc64a08d0602274f130f9f85d3f46b02f`、11 products、13 method-types、23 capabilities、3864 skills、75 packages、25 KB documents、7 rule collections；sandbox backend=none，management_enabled=false。监听 PID 19317/51271 的 cwd 为主工作区 `yxdp2`，不是本分支；GET 是环境事实，不能证明本计划已加载或成功运行。未上传、创建 session/run、发布、调用模型或启动/重启服务。

repo 库存现场列举了 `backend/app/chart_platform/method_packages/`、`storage/skill-templates/`、`backend/app/data/skill_templates/`；例如现有 PPI 表格模板含 xlsx，医保模板含 rule_export.db，只作文件形状参考，不导入、不选择为业务正文。现有业务 skill/package/template/知识/规则均“不创建、按用户原选择复用”；拟新建仅宿主文件合并薄层。运行正确性、解析质量和迁移成功仍 unverified。

## 3. 宿主文件清单与接口（以下均拟新增）

### 3.1 两份投影，不能让模型拥有完整资产状态

保留 `SkillDraftSpec.bundle_files = [{path, content:str}]` 的文本合同，不给模型新增 bytes/base64/file_id/删除授权字段。在 session 中增加宿主 `bundle_asset_state`，公共响应增加只读 `bundle_assets` 摘要，与 `current` 文本候选分开；UI 可并列查看，模型仅看到受限只读目录提示，不传原文件 bytes、物理路径或整份内部清单。用户所说“候选含引用/hash”由此宿主伴随状态承担，不扩展模型输出 schema。

| 宿主字段 | 拟定含义 |
| --- | --- |
| `schema_version=authoring_bundle_assets/v1`、`asset_revision` | 只用于本 authoring 合并；不替换 general_authoring_apply_v1，不成为全平台新协议 |
| `baseline={skill_id,version_id,source_kind,manifest_digest}` | source_kind 为 exact_snapshot/exact_version_bundle；私有 state 持有可信 root，公共响应不输出 root |
| `files=[{asset_ref,path,size_bytes,sha256,editable,source_kind,source_file_id?}]` | 完整文件集合，排序确定；asset_ref 由宿主按会话/路径分配，hash 统一使用 SHA-256 小写 hex。file_id 为 provenance，复制后不是运行依赖 |
| `operations=[{operation_id,action,target_ref?,file_id?,role?,before_sha256?,after_sha256?,actor,revision}]` | action=add/replace/delete；路径、actor、hash、revision 来自宿主，不接受模型写入；replace 明确指定已选目标，不按同名猜替换 |
| `prepared_asset_digest`、apply 后 `result_files/result_digest` | digest 覆盖排序后的 path+size+sha256、精确基线与有语义的操作；请求 ID/actor/时间单列审计，不冒充内容 hash |

复用 session store 的 CAS、turn/apply lease 与 owner，不另建锁服务。资产操作与 session revision 原子更新；active turn/apply 时拒绝修改。每次资产修改撤销旧 prepared/确认/验证态，清空跨该资产操作的文本 undo 锚点；后续文字 undo 不撤销用户文件操作。第 1 期表单文件改动仍按其 form revision/CAS 处理。

持久化：专业 AI 会话仍用既有 Redis TTL；第 1 期表单用已计划的 `authoring_form_drafts.form_json/generation_json` 保存 file_id、角色、冻结清单/digest 与稳定 generation，恢复时必须重新核源 bytes。apply 后在现有 `skill_versions.authoring_meta_json.bundle_assets` 子对象存最终清单、基线、操作 provenance；不改原 schema、证据字段或发布资格。**本期无新 DDL**，不增加另一张文件表、不复制整份聊天到 PG。旧 form/schema 缺这个子对象时按明确兼容路径处理，不能信客户端补上一个宿主清单。

### 3.2 精确基线与源漂移

创建 revise session 时先复用 `project_baseline_snapshot` 的 actor/profile/version 所属检查，再枚举完整目录。已发布且有快照的版本优先读取其精确 `get_version_snapshot(skill_id,version_id)` 与 `bundle`，校验 manifest 每条 path/size/hash、无多/少文件；旧已发布无快照版本、未发布版本仅使用该 version 行的 `_resolve_version_bundle_root`，登记 exact_version_bundle，不自动创建发布快照。若有快照但损坏不得回退 mutable package；旧版本没有可证明完整目录则阻断并保留旧版本，不猜 latest。

完整清单先检查路径、regular file、配额、可发布集合，再计算 digest。为旧目录的控制文件和所有未投影数据保留条目；不因它们对模型不可见而省略。模型可编辑投影须同时满足 strict UTF-8、≤262144 bytes、≤32 份、合计≤1 MiB，并采用稳定路径顺序。已知二进制扩展名/MIME、NUL 内容及控制文件强制不可编辑；无法肯定文本形态的文件作为原 bytes 保留，不以“碰巧能解码”开放写入。文本投影之外不做自动编码转换。

修正 `project_baseline_snapshot` 的“必须至少一份可读辅助文本”条件：真实非空合法目录、有效 SKILL.md 和 system_prompt 就可修改正文；SKILL.md + 二进制、仅 SKILL.md 都不得靠生成假脚本满足条件。不存在/损坏的目录仍拒绝。

apply 保留现有文本 snapshot_hash 检查，再检查完整目录 digest。加/少/改任一基线文件、同路径换 inode/软链接等都不能逃过 bytes 与集合复核；目录 hash 不以 mtime 代替。实际复制打开的同一内容再核 hash，冻结后 file_id 指向的 bytes 变化必须重新 prepare。选中 V1、当前发布转为 V2 或另有更新草稿时，仍复制 V1；不改变现有文本/发布状态冲突判据、不自动 rebase。可变基线在落包结束前再次复核完整清单，发现并发改写就失败。

旧专业会话没有冻结目录清单时，不在 apply 临时默认为空或盲目补清单：返回具体“请重新建立修订会话”，保留现有正文供用户复制。form 恢复沿用第 1 期稳定 generation：先查已有 apply，未 apply 才复核原冻结清单；无法还原旧冻结事实就要求重新 prepare，不能重选同 ID 新 bytes 冒充同 generation。

### 3.3 新增、替换、删除与路径

拟新增直接用户接口：`POST /api/v1/general-authoring/sessions/{id}/bundle-assets/operations`，请求 `expected_revision + operation_id + action`；add 只收 `file_id + role`，replace 只收 `target_ref + before_sha256 + file_id`，delete 只收 `target_ref + before_sha256 + confirmed=true`。不收绝对路径、相对落点、actor 或声明的源 hash。沿用 member/owner/feature 权限，明确仅 deep_agent skill session 可用；旧 candidate PUT、模型 turn 和 tools 无权调用/代写它。同 operation_id 同载荷重放返回原结果，异载荷冲突；active/applying/applied session 拒绝操作。

表单不再增加一组上传 API：继续 library 上传和第 1 期六角色 fields，prepare 从本人 form revision 建立同一宿主 state，generate 仅引用已核对的宿主 generation。表单删除条目在已 apply 后表示“下一个版本显式删除对应目录文件”，必须展示精确目标并确认；生成前移除尚未 apply 的文件只从本次计划移除。均不删除共享 library 原文件。专业会话的同类操作按 target_ref 做，文本聊天“请删除”只提出建议，用户在文件清单中确认后才执行。

落点沿用第 1 期 §3.5：

| 角色 | 宿主目录 | 本期变化 |
| --- | --- | --- |
| 输入样例 | `assets/samples/input/{safe_basename}` | 二进制/非 UTF-8 原 bytes 复制；试跑输入继续用 input_files/file_id，不自动将样例当本次任务输入 |
| 输出样例 | `assets/samples/output/{safe_basename}` | 原 bytes 复制；并排对照仍用现有 library 预览，不能宣称自动评分 |
| 模板 | `assets/templates/{safe_basename}` | 原 bytes 复制，可见落点；不自动改变 result contract 或工具权限 |
| 参考文件 | `references/{safe_basename}` | 原 bytes 复制，不自动建 KB、SQL 或原文证据绑定 |
| 脚本 | `scripts/{safe_basename}` | 维持第 1 期现有支持的文本脚本后缀/校验；不开放上传二进制可执行物。旧基线合法原 bytes 继承仍受原 scanner/preflight |
| 使用说明 | 根 `README.md`，一份 | 维持 strict UTF-8 与显式 README 选择；不把 docx/pdf 冒充 Markdown |

新增文件名取文件库可信 original_name 的 basename，宿主按固定角色映射；带分隔符/异常路径的名字必须明确处理为拒绝，不能清洗后默默撞名。Unicode NFC+casefold 用于碰撞检查，保留无碰撞原显示名；空名、绝对/盘符/UNC路径、空段、`.`/`..`、反斜杠、NUL/控制字符、隐藏/cache/secret路径拒绝。已有目录嵌套路径可继承，不搬到新角色落点；所有源/目标逐段拒绝 symlink、非 regular file、根逃逸，并防止文件/目录前缀冲突（如 `a` 与 `a/b`）。不直接复用现有 strip('/') 的宽松 normalization 作原输入安全证明。

同角色同名、大小写/Unicode 等价名、SKILL.md/skill.pkg.json/checksums.json 保留名碰撞一律拒绝，不自动 rename/overwrite。替换必须选已有 ref 并核旧 hash，保留该路径；重命名本期不做，可显式删除加重新上传。AI put_bundle_file 只允许已列 editable 文本路径及现有文本创建能力，不得创建或覆盖任何已知二进制后缀、只读资产/保留名；文本写入对 binary 后缀新增也拒绝，不能让模型用 content:str 冒充 xlsx/pdf。基线未改文本先复制原 bytes（包括 BOM/换行），只有内容确实改变才 UTF-8 编码写入。

候选省略的任何基线文件按保留处理；`delete_bundle_file` 对基线文件返回“需用户确认删除”，不记录 tombstone、不删除。模型可撤销自己尚未落版本的新文本，但模型文本路径也不能覆盖只读资产。用户已批准删除的路径不能被下一轮模型候选重新添加；需直接用户撤销操作并重新核对。直接 candidate PUT 和最终 apply 执行同样 guard，不能只靠工具提示词。换 runtime_mode 为 default 等导致整个目录消失的 revise 拒绝，作为另一任务讨论。

### 3.4 配额与控制文件

文本模型投影仍 ≤32 文件、每份 UTF-8≤262144 bytes、总≤1 MiB；这是模型输入/输出限制，不是完整目录限制。最终目录包含宿主 SKILL.md/README、文本变化、继承和上传 bytes，复用完整包 ≤256 文件、单个≤10 MiB、总≤50 MiB。enumerate/read/copy 都有界计量，在内存加载前检查 stat、实际读 bytes 后再检查；达到/超过边界、大小误报及多字节中文分别测试。不放宽 library 自身上传限制，library 能上传的大文件不一定能入能力包；超额明确告知具体文件/总量，无裁剪、自动压缩或遗漏。

`SKILL.md` 由第 1 期 PR2 统一安全 serializer 写入，保留表单原文规则；模型不写 frontmatter。`skill.pkg.json`/`checksums.json` 与模型文本分开作为宿主控制文件处理，不能因原文本 validator 禁止它们就丢掉：

- 原 `skill.pkg.json` 默认原 bytes 保留；读取后按正式 import/scanner 校验，并与本次实际 runtime/合同声明核一致。此次仅文字/文件变更不重写模型、预算、证据声明；声明冲突或不支持 manifest 需要明确阻断，不能静默移除或让它覆盖候选配置。
- 原 `checksums.json` 仅在其 schema 有现场 owner 时重算：已查 `portable_method_package_contract.py:validate_checksums_manifest/build_checksums_manifest` 的 `portable-package-checksums/v1`，复用其原 canonical checksum 语义核旧清单、重算新清单并加入/移除授权变化；不得把它与本期逐文件原 bytes SHA-256 混为一谈。这是“宿主重算控制文件”，不是未改业务 bytes 变化，也不表示接入临床 portable 创建轨。没有此文件不新增；无 schema 的历史 `files` 清单、未知形态/签名/compiled 依赖不可证明安全维护时阻断并报告具体格式缺口，不自创兼容、不删控制文件、不伪造原编译/签署证明。
- 临床 portable、workflow、需要重新编译/签署而现有通用 revise 不支持的包仍不纳入本期。保留与阻断须明示，不宣称所有 import-local 格式都能由 AI 修改。

新增薄 owner 建议 `backend/app/services/authoring_bundle_asset_service.py`：枚举/冻结、授权 file_id、校验操作、构建最终 bytes 映射、回读核对；不接管包 importer/快照/运行时。名称与具体函数是 planned，实施时按第 1 期已合并入口落定。

## 4. apply、快照和消费一致性

### 4.1 只生成一个独立完整 package

1. acquire 原 session apply lease；先走已有 `_find_existing_apply/_find_existing_revise_apply`，命中已提交结果时回读其持久 result_files，不要求源 file_id 再次可读，也不再复制/创建。
2. 未提交时复核文本候选、完整基线、用户 operations、ACL/active 文件、配额、route/catalog 和原权限/gate。临时组装只在本次新 package root，不能写基线、已发布 snapshot 或当前发布目录。
3. 从精确基线建立业务文件映射，删除已授权目标、覆盖真正改动文本、复制新增/替换 file_id bytes；系统 SKILL.md/control files 按上节规则。保存的是独立 bytes 副本，不 symlink/hardlink 原库；已有文件未修改但文本投影无损 roundtrip 时保持原 bytes。
4. 调用第 1 期 PR2 统一 package 入口，把最终映射转 `LocalPackageUpload` 交既有 import。create 仍走正式 materialize/create owner；revise 仍仅 stage + create_skill_version 显式传 package_id/bundle_root，不 materialize 为另一个 Skill。
5. 回读新目录，核“预期与实际 path/size/hash”集合完全相等；把最终清单写入该版本 authoring_meta，运行原 scanner/preflight；通过才提交 PG 与完成 Redis apply。失败保留具体原因，PG 回滚、只清理本次未提交新包；cleanup 失败仅记录，不清理源/其它版本。

故障必须区分：import 落盘但 DB 未提交可以清本次包；PG 已提交但 Redis/响应失败只能按现有 apply provenance 查重回读，禁止删除已引用 package。新增 manifest 不能作为重复创建的新 key，沿用稳定 session/draft/apply 身份；session CAS 防止同一身份资产版本漂移。没有新后台清理服务或文件库生命周期改动。

### 4.2 四个消费方复用同一事实

| 消费方 | 接线和验收 | 不扩大范围 |
| --- | --- | --- |
| 发布快照 | 继续 `publish_version → create_version_snapshot`。仅对有本次 bundle_assets 子对象的版本，在 publish owner 调快照前核 version 目录与 result_files；快照创建后、事务提交前核 manifest 与业务文件期望一致，漏/多/改文件使正式发布失败 | 不改历史 snapshot、不改 content_digest 算法；已存在损坏快照报告错误，不覆盖。失败新快照仅按精确本次路径处理，重试不得把损坏目录当成功 |
| `/skill` | 原 skill_run→version_meta→沙箱 skill_dir 路径；发布后指向精确 snapshot bundle。用两种原协议挂载适配 contract test 核同一 root/相对路径/hash，实际读取在既有可用沙箱完成 | 不新增 default 文件工具；text/json 移除沙箱工具规则保持；backend=none 时报环境限制，不自动恢复沙箱 |
| 详情文件列表 | 第 1 期 PR5 的 resources?version_id/精确 snapshot manifest 为来源；本期仅增 size/hash/来源、外部引用与目录文件区别，并核 draft/result_files 与 published/manifest 一致 | 不再建详情页或任意文件编辑器/下载平台。二进制不送 text preview；目录文件即使原 library 归档仍存在，预览仍受各自既有 ACL |
| 内容发布导出 | 复用内容发布计划 PR1/PR2 的 general_skill codec 与 `manifest.bundle_files` 原 bytes，按 snapshot path/size/hash 验证；本期提供 fixture 与关联回归，并让内容字段 inventory 识别新的宿主 metadata 子对象 | 不调用 AI serializer 再造源目录，不另设 ZIP 路由。authoring 的源 file_id 是 provenance；离线安装只能依赖随包 bytes，不能连回原 file_id |

发布侧必要性已现场确认：`skill_service.py:publish_version` 3646–3667 行当前只在正文引用脚本时将 snapshot 异常升级为阻断，附件-only版本不能据此保证快照成功。本期对有 bundle_assets 的版本必须让复制/清单异常传播到外层发布事务，不能仍被该 best-effort catch 吞掉；这只是文件完整性校验，不改变专业证据或模型资格门。

内容 metadata 兼容只做窄白名单：`bundle_assets` 的 source_file_id/asset_ref/operation actor、revision、源版本和请求身份归来源审计；最终文件的 path/size/原 bytes hash 必须由 snapshot 实物重新证明并进入内容投影。目标如保留该子对象，必须重建目标 result_files/基线身份而不是携带源 file_id 授权；无源清单的旧包仍可按原快照导入。不能整个排除 authoring_meta 或改变 general_authoring_apply_v1。内容 owner 若尚未实现此字段表，作为双方接线契约待 BIN-PR4 补齐，不据其未知字段规则删掉文件或冒充目标已安装。

参考文件落包与 KB role/reference 绑定是两条链：本期不走 `_resolve_resources(role=reference)` 来替代普通附件 ACL，也不自动创建知识文档；原需作为正式依据的绑定仍必须分类、ready、授权与实际原文交付。上传样例和模板不改变 knowledge_policy、证据最低要求、结果或完成合同。

## 5. 与两项并行工作的交叉点及合并顺序

以下“第 1 期 PR2/PR5”“内容 PR1/PR2/PR3”均引用用户给定计划中的编号，不假定并行实现已经完成。

| 交叉点 | 唯一 owner 与本期责任 | 合并纪律 |
| --- | --- | --- |
| `general_authoring_service.py` create/stage 的 SKILL serializer/package 入口 | 第 1 期 PR2 先统一安全 frontmatter、逐字正文和正式 candidate/apply；本期增加宿主 bytes 合并参数，文本调用兼容 | **本期 BIN-PR2 必须在第 1 期 PR2 之后合并**；只扩展它的唯一入口，不能保留第二套 serializer 或抢先复制其生产实现 |
| 表单 form_json/generation_json、prepare/generate、资产归类 | 第 1 期 PR1/PR2 保有持久化/assembler 主 owner；本期 BIN-PR3 将 §3.5“外部引用”升级为按原 revision 冻结并复制 | **BIN-PR3 必须在第 1 期 PR2 与 BIN-PR2 后**；不新建表，不绕过 form-only 原文/确认/幂等恢复 guard |
| 表单目录、文件移除、prepared/试跑失效 | 第 1 期 PR3/PR4 UI；BIN-PR3 用真实落包状态替换 binary 缺口提示，接直接用户操作 | 对应 UI 接线等待第 1 期 PR3/PR4；旧入口直到后端完整可用仍显示“外部文件”，不能提前显示已继承 |
| resources 精确版本与详情 | 第 1 期 PR5 负责主体；BIN-PR4 仅加文件字段/核对 | **BIN-PR4 详情部分在第 1 期 PR5 之后**，避免重写页面与 version loader；资源 API 默认行为兼容 |
| `skill_snapshot_service.py`、publish、snapshot manifest | 原 snapshot/publish owner 负责 bytes；第 1 期与内容发布复用，本期只有有 provenance 新版本的完整性检查 | 不改变 manifest shape/digest 算法；共同使用 path/size/sha256。三组按真实增量重跑同 fixture，不能只解决 Git 冲突 |
| 内容发布 general codec/serializer/import | 内容 PR1 定 path+bytes/hash 契约，PR2 读快照，PR3 正式原 bytes 导入；本期只对新 bundle_assets 元数据做第4.2节来源/目标映射兼容，不另建或重写其专用 serializer | 内容 PR1–PR3 可先合并，既有二进制导入包已可作样本；无需等本期。BIN-PR4 导出一致性回归必须等内容 PR2，若包含离线安装回归还需内容 PR3；导出产品整体可用结论仍等内容 PR4/PR5 |

建议最短合并链：**BIN-PR1（无生产入口）可并行先合并 → 第 1 期 PR2 → BIN-PR2 → 第 1 期 PR3/PR4 后 BIN-PR3 → 第 1 期 PR5 与内容 PR2 后 BIN-PR4**。内容主序列按它自己的 PR1→PR5 推进，不把二进制继承变成其整条链前置。

冲突文件重点：`general_authoring_service.py`、`general_authoring_session_service.py`、`general_authoring_draft_store.py`、`general_authoring.py` API/schema、`authoring_form_service.py/assembler.py`（第 1 期拟新增）、`api.ts`、resources service/组件、snapshot/publish 的窄调用处。每次 rebase/合并前先核第 1 期实际导出的函数签名及生产文件 diff；若其入口尚未统一，接线 PR 等待，不让两个分支同时改同一 serializer。新增参考附件 role 与原 AuthoringResource.role 不共用 enum，避免参考文件被意外建 KB/reference 绑定。

## 6. 可独立合并的 PR 序列

Owner 为代码责任角色，不虚构人员分配。规模是含定向测试的工程估计；不含并行项目已有工作、等待环境和模型调用时长。总约 **7–11 人日、1,100–1,850 行新增/修改**。每个 PR 在依赖 main 上闭合验证；“独立”不表示可乱序或默认启用半成品。

### BIN-PR1：冻结/合并纯 helper 与资产合同

- **Owner**：authoring backend；拟 `authoring_bundle_asset_service.py` 的 enumerate/freeze/validate_operations/compose/readback；service-only 资产 dataclass/schema，不改模型 BundleFile。
- **改动**：精确来源清单、全目录 digest、editable 文本投影配额、路径/碰撞/bytes-copy、四角色 file_id 映射、控制文件处理；调用方尚未接入，现有产品行为不变。
- **接口/DDL**：仅内部 helper 和版本化子对象契约；无产品 API、无 DDL。可在第 1 期 PR2 前合并，不预实现其 serializer。
- **测试**：临时目录原 bytes compose；BOM/CRLF、GB18030、大文本、33+文本、二进制、无辅助文本；路径/软链接/特殊文件/大小写/Unicode/前缀重名、完整包边界、checksum 旧错与新重算、manifest 冲突；同源漂移返回明确错误。该 PR 不需要 DB、浏览器或模型。
- **风险/回退**：错误分类可开放只读资产写入，按保守分类和负例限制；无入口可直接回退代码，无数据恢复。
- **规模**：2–3 人日，约 300–500 行。

### BIN-PR2：AI revise 完整继承与正式 apply

- **Owner**：authoring session/apply；`general_authoring_session_service.py:project_baseline_snapshot/_read_bundle_files/validate_candidate_for_session/_public_session`、agent put/delete guard、draft store CAS/lease、`general_authoring_service.py:_assert_baseline_unchanged/_apply_deep_agent_skill/_stage_deep_agent_package/_revise_deep_agent_skill/apply_session_candidate`。
- **改动**：宿主清单伴随文本候选、完整目录 drift guard、只读路径保护、省略非删除、仅二进制基线可修正文；接第 1 期统一 package 入口，回读后存 result_files；提交失败/幂等回读。此 PR 尚无新增附件/删除 UI/API，可独立修现有 AI 文字修订丢 binary。
- **接口/DDL**：session response 只读摘要增量、authoring_meta JSON 子对象；旧专业会话重新开 session；无 DDL。**必须第 1 期 PR2 + BIN-PR1 之后合并。**
- **测试**：先在未修复代码以精确基线fixture复现“改一段文字后二进制不在新包”，再修复同案例；unit + 隔离 PG apply 覆盖新 package/version 不动旧目录、selected V1≠latest、binary drift、空文本投影、candidate PUT 与 agent delete/put、重复 apply、落盘失败、commit 后 Redis失败、旧session拒绝。不会以 mocked preflight ready 宣称真实运行通过。
- **风险/回退**：完整复制放大原目录可变性风险，digest/源复核关闭失败；回退时旧链会再丢二进制，必须暂时阻断含不可投影文件的 AI revise，而不是仅撤清单字段。已生成完整新版本保留，可走既有专业编辑/运行/发布。
- **规模**：2–3 人日，约 350–550 行。

### BIN-PR3：表单 file_id 落目录及用户显式文件操作

- **Owner**：authoring API/form + 文件清单 UI；`api/v1/general_authoring.py`、第 1 期 `authoring_form_service/assembler`、`schemas/general_authoring.py`（直接用户请求 schema）、`api.ts`、form 六角色组件、专业 authoring shell 文件摘要薄组件。
- **改动**：上节操作 API、ACL/active 原 bytes 读取；新增/替换/删除的 CAS 与明确确认；表单 prepare/generate 冻结/复制，恢复 source hash 检查；目录真实状态与试跑失效接线，旧表单文件不自动回写历史版本。
- **接口/DDL**：增 operations endpoint 和 session 摘要 TS；form_json/generation_json 增宿主字段；无 DDL。**必须第 1 期 PR2 + BIN-PR2 后**；完整 UI 合并等第 1 期 PR3/PR4。
- **测试**：隔离 PG/file storage 覆盖四角色二进制落点、跨用户/归档/私有源拒绝、prepare 后 bytes/角色变化、同名必须显式replace、delete hash/CAS、同操作重放、删除不改 library/旧version、表单恢复同 generation；DOM核确认目标、冲突保态、目录预览、trial失效；接口不能由模型 tool 或 candidate JSON伪造操作。
- **风险/回退**：附件复制与知识绑定混淆会改原证据语义，保持分离并测绑定不变；撤新操作入口/表单复制调用，保持已落包 bytes，恢复“仅外部引用”提示及依赖目录的具体限制。binary继承 BIN-PR2 可以继续保留。
- **规模**：2–3 人日，约 300–500 行。

### BIN-PR4：发布、详情、运行挂载和内容导出一致性闭环

- **Owner**：原 publish/snapshot 的完整性检查；第 1 期 resources/detail owner 的文件字段；content codec/install owner 的宿主 metadata 窄兼容；runtime owner只复用调用点和测试。
- **改动**：对有 bundle_assets 的版本加发布前/快照后清单核对，详情消费精确版本 hash 与文件来源；内容 codec 承认新来源字段并在目标重建文件事实；四方同 fixture 集成验收。只有现场测试证明 root 路由错版，才在现有 owner 修窄传参并解释因果，不预重构 runtime/内容发布。
- **接口/DDL**：resources 文件元数据可选字段增量；沿用已有 snapshots/preview/publish/content APIs；无 DDL、无新 ZIP endpoint。依赖 BIN-PR2/PR3、第 1 期 PR5、内容 PR2；离线重导入用例依赖内容 PR3。
- **测试**：发布快照漏/多/改文件必须失败，已损坏快照不被当成功；两个版本详情切换/ACL；两协议 sandbox adapter root/readonly contract；现有可用沙箱实际 `/skill` SHA-256；内容导出 ZIP 解包逐路径 hash、断开源 file_id 后目标原 bytes 导入（若内容 PR3 已合并）。定向运行原 snapshot/resources/content/package回归，不跑大 benchmark。
- **风险/回退**：旧目录回退和 decode preview 会制造假一致，summary/full ACL保持；回退新详情字段/消费检查不删快照数据。发布完整性检查不宜单独撤掉后继续生成新含附件版本；需暂停新生成/发布直到恢复，不放宽原业务发布 gate。
- **规模**：1–2 人日，约 150–300 行；可用沙箱真实验收等待另计。

## 7. 实施验证与环境边界

**本轮没有执行测试、模型调用、真实 apply/publish、浏览器或沙箱验收。**现场代码读取、GET 库存与计划检查不算通过上述完成条件。

实施用一个脱敏小 fixture：SKILL.md、README.md、可编辑 references/guide.md、小 xlsx/docx/pdf/png、一个严格 UTF-8 大文本、一个非 UTF-8 文件；另造 33+文本及配额边界。按尺寸和签名判断文件形态，不使用历史患者资料或复制真实业务知识资产作为测试输入。

| 验证层 | 证明事实 / 通过标准 |
| --- | --- |
| 原始复现与 unit | 同一基线 fixture 改正文一段或 guide.md 一段，新目录业务文件集合=基线−用户显式删除+新增/替换+文字变化；所有未改文件 bytes/hash相等；并验证未选目录、保留控制文件/未知格式错误 |
| 隔离 PG + 临时 storage/Redis | 正式 session/candidate/apply 的1个未发布version、唯一package、原目录不变、持久清单与回读一致；失败/并发/重放不提交半包，不删除已commit package；不写本地正式库存 |
| 既有 publish gate 与 snapshot | 使用该轨已有合法proof发布fixture；不改模型/证据配置满足测试。快照业务文件hash等于apply结果；新bundle在publish前被篡改必须失败，旧快照不重建 |
| DOM / 浏览器 | 对准第 1 期真实页面：file_id上传→真实落点→改文字→显式替换/删除→重prepare→试跑核对失效→发布→版本切换详情。不把假目录或模型确认文本当用户操作 |
| 挂载与内容发布 | adapter contract证明精确root传递；实际沙箱read/hash证明 `/skill`消费；正式内容export ZIP逐文件证明离线bytes。目标导入按内容计划原owner/资格运行，不能绕gate |

定向复用：`backend/tests/unit/test_general_authoring_session.py`、`test_general_authoring_service.py`、`test_general_authoring_api.py`、`test_authoring_version_owned_bundle.py`、`test_local_skill_package_service.py`、`test_skill_snapshot_service.py`、`test_skill_resources_service.py`、`test_content_release_service.py`、`test_content_release_contract.py`；新 fixture/helper/PG/DOM用例在各 PR 随责任加入。mock 模型只验证文本/工具边界，不证明真实AI回路；最终安排一次受限真实AI“仅改一段文字”的修订，检查模型 trace、精确 baseline/result version/package、未改hash与文件diff，模型路由仍为既有合格路由，禁止调用禁用模型。

当前 backend=none：本轮可完成计划；实施时可做 unit/PG/adapter，但**真实 `/skill` 读取验收 BLOCKED 到既有沙箱可用**。本计划不包含恢复/安装沙箱、Docker镜像、依赖管理或新基础设施；若需运维授权单列请求，不把它混入文件继承 PR。text/json合同不开放文件工具的限制即使沙箱可用也保持，测试须用既有允许文件访问的合法合同，不改全局策略。实施前重读 route/capability/服务 cwd/代码SHA和并行 PR 状态，不为验收偷偷重启主栈。

最终证据分别列 unit、PG、DOM、真实AI、publish、sandbox、content export的已执行/未执行/失败及ID/hash/SHA；只通过adapter/mock时不能写“AI修订→运行挂载→迁移全链通过”。完成一组原始问题闭环后停止，不重复跑大规模真实模型评测。

## 8. Now / Later / Not needed 与风险回退

**Now**：宿主完整目录清单/hash、精确基线复制、AI文本差量、省略非删除与用户明确操作、四角色 file_id落点、原配额/安全/ACL、正式apply幂等、快照/详情/挂载/内容导出一致性验证。每项分别防止已观察的丢文件、看不见的漂移、隐式删除、引用未落盘和消费错版；延期任何一项只能报告该对应未闭合条件，不能声明完整二进制继承已交付。

**Later**：任意旧控制格式/签名包的重编译支持、重命名/移动/任意路径上传、非投影大文本按需编辑、专业会话长期PG恢复、独立普通原目录ZIP下载、Office可视化/二进制编辑器、版本化知识绑定、已有沙箱恢复和依赖运维。超范围包报告具体不支持，不丢文件后继续。

**Not needed / 明确不做**：

- 不让模型构造二进制内容、file_id、二进制路径/hash/删除授权；不base64塞候选、不加模型文本/历史预算。
- 不改模型选择/默认路由/qualification、预算/并发、证据门/完成门、知识绑定语义或runtime权限；**禁止 MiniMax-M2.7 及 MiniMax provider endpoints**。若有效配置/manifest/DB路由发现禁用项先报告冲突，不静默替换或继承。
- 不新建业务skill、临床规则/产品/runtime、文件库/对象存储、队列/锁/清理服务、通用资产平台或部署基础设施；不使用已发布目录脚本上传接口替代版本流程。
- 不重造详情页、snapshot/import-local、内容发布 serializer/发布ZIP；不把 references包文件自动升格为正式原文证据、SQL数据源或KB绑定。
- 不迁移/回填历史缺失二进制、不自动生成历史快照、不修改旧版本/共享library文件；不做全库benchmark或临床正确率评测。
- 不改第 1 期七栏原文/README序列化规则，不扩展本期附件为原文批注、流程创建或沙箱运维；不调用任何已被用户禁用的委派服务。
- 本轮不实施、运行测试、模型调用、commit/push/PR/merge/发布/部署，不触动 unrelated dirty work。

主要风险是源可变、候选与宿主状态被混写、已commit包误清理、导出/详情追latest和并行serializer冲突，分别用精确清单+复制复核、独立宿主state+写入口guard、提交前后分支、精确version读取、先第1期PR2后接线关闭。代码回滚不等于数据回退：保留新版本/包/快照与审计；已发布版本业务回退沿用 `skill_service.rollback_skill` 的原资格，不SQL改发布位、不删文件；原gate不允许回退就报告恢复缺口。回滚会恢复旧文本重建bug时暂停含不可投影资产的AI修订，不能把丢binary重新开放给用户。

尚未验证：第 1 期 PR2实际导出的统一入口签名、PR5实际精确版本详情、内容PR2/PR3最终codec与安装入口、可用沙箱实际读取、本期完整故障恢复和真实AI闭环。当前只具备代码接线事实与环境GET，以上仍待实施验收；不妨碍本计划审查，但阻止未经验证的产品完成结论。

## 9. 接线确认

接线结论是扩展现有 authoring 资产合并；复用原package存储、version/publish、运行挂载、详情与内容发布。新增内容限定宿主文件清单、直接用户操作和完整性核对，专业判断仍按原执行轨的证据合同完成，不由模型文件描述授权。

**是否确认此接线方案及上述合并顺序，作为后续实施依据？本轮到计划文件为止，不进入生产实现。**

确认来源是 [SKILL_CREATION_PROTOCOL.md](../../docs/skill-authoring/SKILL_CREATION_PROTOCOL.md) 第4步：“最后必须明确询问用户是否确认;未确认前不得进入实现”。这是实施前的协议要求，不是增加本轮工作或授权执行上述PR。
