# 内容发布支持普通能力：实现计划

状态：**READY（供 Claude 审阅；不是实施、合并或上线许可）**。日期：2026-10-09。

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-release`；分支 `feat/content-release-general-skills`；现场 HEAD 与 `origin/main` 均为 `8d7a0da37b8c03e3ba4f227902c2fb3fcf364dcd`。本轮只新增本计划，既有 `.codex-out/` 不动。下文“新增”均为拟议改动，测试均为待执行，未修改生产代码、数据库、服务、模型或发布状态。

## 1. 冻结目标与决策

**一个目标**：测试平台已发布的普通 `general_flexible` 能力，经 `/skill-assets` 内容发布导出 ZIP，在目标端通过现有上传、检查、安装、索引、验证、启用流程，得到内容一致、资料绑定正确、正式发布可运行的能力及其自动批量；操作者无需写迁移脚本。

输入是用户选定的精确 skill/version、其发布快照及依赖；输出是 ZIP、目标 skill/version 与文档映射、真实试跑证明、启用回执。判断型 skill 的硬判/非硬判范围：**N/A，本任务不新建医学判断规则**；原能力检查项、证据要求、人工降级行为必须完整迁移，不重新解释 PPI 专业要求。迁移的确定性硬判是 bytes/hash、合同、依赖、版本、权限、发布与运行回执。

完成条件：

1. PPI 单对象及自动批量可以从内容发布页面选中；依赖闭包自动展示并入包，无需手工选齐八份资料。
2. 原发布 bundle 全部 manifest 文件（包括二进制）逐路径、大小、SHA256 一致；版本内容投影 hash 相等；合同、检查项、工具、证据、运行方式无丢失。
3. 八份资料按原文件 hash 匹配或导入，解析/索引成功且可检索；reference 的 role/scope/enabled/priority 一致。目标 IDs 均来自目标宿主。
4. 单对象与批量均通过目标正式发布 owner；批量 `frozen_dependencies.skills.judge` 精确指向本次目标单对象版本，真实子运行亦相同。
5. 隔离目标执行一次单对象试跑和一次三对象批量试跑；PPI 八项声明完整，单对象 8 项、批量 24 项，宿主补缺 0，已有证据/完成校验通过，平台 Excel 与持久化结果一致。允许原合同规定的 `manual_required`，不把它计为医学正确率通过。
6. 同包重放不重复创建；碰撞、缺依赖、hash 漂移、索引/试跑/发布失败均阻断后续启用，不删除或归档目标原有/复用数据；失败和回退可追溯。

观察因果链：当前候选和 family 契约排除普通能力 → 临床 portable serializer 对 PPI 要求 `section_schema` 等不适用字段 → 无普通能力完整 bundle/config 载荷 → 自动批量又受 pilot 和 child closure 限制 → 只能脚本经正式接口重建 → 比较混入宿主投影字段导致三次误停。**最短路径是扩展现有内容发布底座，增加普通能力载荷与有界批量依赖闭包；不重写 authoring，不改成临床能力，不再把 AI 文本重建当迁移。**

## 2. 现场证据与协议复用检查

已读 `AGENTS.md` 的 Decision and Execution Standard、`00_READ_FIRST_FOR_CODER_CLAUDE.md`、`METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`、`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 与 `SKILL_CAPABILITY_SOURCES.md`。按照协议完成需求、主轨、库存与接线计划；实现自证留到 Claude 审阅及用户确认后。

### 2.1 事实口径

- 当前代码 owner 来自本工作区 `8d7a0da37`，不是沿用旧报告结论。
- `.codex-out/authoring-v3-reuse-recheck.md` 第 3 项与 `authoring-v3-platform-facts.md` 第 7 项、`~/.yxdp2/ppi-general/middle-import/import_ppi.py` 和 README 已读。旧报告来自主目录另一 SHA，候选 `0/0/48/0`、portable GET 422 是**已有实测记录，本轮未重复 HTTP 实测**。
- 本轮尝试按正式 API 查询库存，但环境没有 `STUDIO_USER/STUDIO_PASS`，因此 HTTP products/methods/capabilities/packages/candidates/bindings 查询为 `api_unavailable`；未登录、未业务 POST、未导出、未试跑。不据此断言平台能力不存在。
- 通过 `psycopg` 设置连接 `default_transaction_read_only=on`，实读本机 `pharmacy_review` 数据库、PPI 版本/绑定和快照文件；只 SELECT，连接结束回滚。数据库证明本机资产，不能证明中间机或院内环境可用。
- 现场 PPI 当前发布版已与旧报告不同，**禁止在实现时硬编码旧版 `bc96961b…` 或本文当前版**。UI 选定版本后，后续不追随 latest。

| 本轮只读现场项 | 结果 |
|---|---|
| PPI skill | `3bf06e57-fdab-41a1-9e67-190650b90d08`；code `ga_f178e14c83b32f8a44bc358e` |
| 当前发布单对象 version | `788e6ba5-a850-417d-b99e-0d3fc08552c0`，general_flexible/package/deep_agent，adapter deep_agent，protocol tool_runtime_v1，runtime ready |
| Package / snapshot digest | `102b082b-5c07-458a-b5b0-7fc4f0dd7bb9` / `sha256:859cae9f9c2ceb4f44b65405f3e0aaab8ba894e28bbfcb9c98edc855f5334b2b` |
| 发布 bundle | `SKILL.md` 17416 bytes、`references/method.md` 11340 bytes；逐文件现场 SHA256 与 snapshot manifest 相等。PPI 自身没有二进制，二进制保真另用小型 fixture 验证 |
| 自动批量 skill / version | `ad7e9703-abad-48dc-b5f7-43735ce7f59c` / `af000d77-d1d5-4e59-a97c-2d956816683b`，已发布 general_workflow_v2 |
| frozen judge | 正确绑定 `3bf06e57… / 788e6ba5…`，external_write_capable=false |
| KB | 8 个绑定，均 reference/specific_skill/enabled=true/priority=0；index_status=success、is_searchable=true；均有原文件 SHA256 |
| 其他库存 | skill_packages 75、files 140、kb_documents 51、rule_collections 7、rule_assets 102；数量不等于已发布或适用于此能力 |
| 模型冲突扫描 | 当前单对象 agent_policy/skill_config/authoring_meta/runtime_bundle 未发现 MiniMax 字样；目标实时 registry 未认证核验，仍为 unverified |

### 2.2 主轨、库存与复用结论

| 事实源 / 库存 | 本任务决定与依据 |
|---|---|
| `skill_normalizer/product_registry_v1.py:get_product_registry_v1`、`registry.py:list_method_type_registry_entries`、`capability_catalog.py:list_capability_catalog_entries` | 已现场读 owner；产品/能力目录复用，迁移不是新增 method 类型。API 实时投影待认证补查 |
| `schemas/skills.py:RuntimeAdapter`、`skill_service.py:_normalize_runtime_adapter`、`skill_run_service.py:stream_skill_run` | 普通 default/prompt 与 deep_agent 已有声明和实现；PPI 使用现有 deep_agent/tool_runtime_v1；不更换 runtime |
| `skill_package_service.py`、`local_skill_package_service.py`、`skill_snapshot_service.py` | 复用 bytes package 持久化、兼容检查和发布快照；新增普通 release serializer，不新建包存储 |
| repo method packages、模板目录 | 已列 `backend/app/chart_platform/method_packages/`、`backend/app/data/skill_templates/`、`storage/skill-templates/`。临床 PPI package/template 不作为本次普通 PPI 的生成模板；不创建新 skill/template |
| DB PPI / package / reference 文档 | 精确版本作为迁移与验收样例；8 份原资料复用或携带，不蒸馏、不生成规则。rule_assets 库存非此 PPI 依赖，不随包夹带 |
| `launch_contract_service.py:infer_launch_contract/validate_launch_contract` | 输入与结果 surface 原合同保留；目标重推导后比较业务部分，不凭示例发明输入 |
| `tool_runtime/kb_citation_audit.py:audit_kb_citations`、`evidence_contract.py:validate_result_json_evidence_contract_content`、`evidence_tokens.py:EvidenceTokenLedger` | 按所选 tool runtime 原机制运行；不以临床 graph gate 替代，不修改 evidence gate |
| `common_result_exit_service.py:verify_submission`、`user_table_review.py:capture_child` | 复用目标完成和子运行证明；迁移验证核身份/内容/真实交付，不能仅看 status=success 或 CompletionReceipt 名称 |

结论：**扩展**内容发布的 family serializer、依赖映射、验证和 UI；**复用**正式创建/发布/试跑/KB索引；**不创建**新医学 skill、runtime、模型路由或证据体系。平台缺口是普通资产迁移和有界自动批量闭包，具体 owner 见下节。

## 3. 内容发布全链路：现有 owner 与普通能力缺口

以下路径以 `backend/app/`、`frontend/src/` 为前缀；新增函数会在对应 PR 标注为 planned，避免冒充已有接口。

| 环节 | 当前 owner（文件:函数）与调用关系 | 普通能力缺口 / 本次动作 |
|---|---|---|
| 候选 | `api/v1/skill_assets.py:list_content_release_candidates_endpoint` → `services/content_release_service.py:list_content_release_candidates`；前端 `app/(admin)/skill-assets/page.tsx:ContentReleasePage` | 仅临床+V2+两类知识；执行资产另受 `_V1_PILOT_EXECUTABLES` 限制。新增 general_skill 候选；自动批量只作为已验证关联的闭包，不解除全部 V2 白名单 |
| 创建 / 精确选择 | `skill_assets.py:ContentReleaseSelectionRequest/create_content_release_endpoint` → `content_release_service.py:_normalize_selection/create_content_release` | Literal 与 selection types 无 general_skill；新增精确 version，冻结批量 version/KB依赖清单与来源，幂等键保留 |
| 序列化 | `content_release_service.py:_serialize_release/_portable_clinical_method/_portable_workflow_v2/_portable_uploaded_knowledge/_portable_distilled_knowledge` | 临床调用 portable 重建内容；无通用原 bundle 分支。新增 `_portable_general_skill`；扩展 `_portable_workflow_v2` 仅允许普通自动批量的单 judge 精确闭包 |
| 源预检 / ZIP | `content_release_service.py:preflight_content_release/export_content_release/_write_deterministic_zip/content_release_download_path` | 复用确定性 ZIP/hash；预检与导出重复序列化，需核冻结输入和 content hash 相等，不允许预检后 latest 或依赖漂移悄然入包 |
| 包契约 / 安全 | `content_release_contract.py:SUPPORTED_ASSET_FAMILIES/desired_state_hash/build_manifest/validate_manifest/validate_content_archive/extract_validated_content_archive`；`scripts/validate_offline_delivery_dir.sh:validate_content_release_package` | family allowlist 增补；外层 v1 保留，新增目标 capability。复用 inventory/hash/路径/重复项/symlink/zip bomb/配额；新增内层配置与闭包校验，不能只靠合法 ZIP |
| 上传 / 落档 | `skill_assets.py:upload_content_deployment_endpoint` → `content_deployment_service.py:create_content_deployment_from_archive` | 复用 archive、幂等、staging、items；新 family 被拒的问题由契约解决；不能从源 UUID 直接安装 |
| 目标检查 | `content_deployment_service.py:preflight_content_deployment/_unmanaged_collision/_live_ref_exists/_staged_target_refs_exist` | 加 general family、源身份/同名碰撞、可复用文档权限、受管漂移及闭包；保持目标 Git SHA、capability、OCR策略、空间、base/backup receipt 检查 |
| 安装 / 续跑 | `content_deployment_service.py:install_content_deployment/_materialize_workflow_v2/_materialize_uploaded_knowledge/_materialize_kb_source` | 增加 `_materialize_general_skill` 与 KB hash 复用；显式知识→单对象→延后批量的顺序，不沿用按 asset_type/key 排序作为依赖顺序。复用 generation/job/lease/write fence/target_refs |
| 创建 / 发布基础 | `skill_service.py:create_skill/create_skill_version/publish_version`；`local_skill_package_service.py:import_local_skill_package` | 普通能力的正式创建、校验、publish gate 已有。不调用 legacy `activate_verified_package_version`，不 SQL 置发布位、不复制源 ready/approval。package importer 的 metadata override 不覆盖全部字段且可能被原 skill.pkg.json 二次覆盖，需最后经 create_skill_version 精确保存并回读 |
| KB绑定 | `content_deployment_service.py:_rebuild_clinical_method_kb_bindings` → `kb_service.py:bind_existing_doc` | 现分支仅临床；增加普通绑定 owner，按目标 doc 重绑 role/scope/enabled/priority。skill 级绑定不是历史版本快照，升级限制见第 6 节 |
| 索引 / 检索证明 | `kb_service.py:enqueue_canonical_ingest` → worker；`worker.py:reconcile_content_deployment_job/reconcile_pending_content_deployments_job` → `content_deployment_service.py:reconcile_content_deployment` | 现有解析索引与 scoped retrieval probe 可复用；重复原文件不重复上传。索引候选证明不等于原文已交付，后续 skill 真试跑核真实证据 |
| 目标验证 | `content_deployment_service.py:validate_content_deployment_asset`；`api/v1/skill_test.py:api_preview_saved_version` → `skill_run_service.py:stream_skill_run` | 无普通单对象验证分支。新增目标精确 studio_eval 证明和内容/绑定回读。现有 V2证明 owner `general_workflow_v2_service.py:match_workflow_v2_proof_runs` 复用 |
| 自动批量生成 / 冻结 | `skill_service.py:publish_version` → `authoring_table_batch_service.py:materialize_table_batch_after_publish`；`general_workflow_v2_service.py:DbDependencyResolver.resolve_skill/compile_workflow_v2_for_version` | 发布 hook 用源 draft_id 会重复/错接；冻结器要求 judge 已发布且 ready。增加 release-specific 分支，按目标映射安装源精确 editable_definition，重新冻结，不复制 frozen IDs，不为迁移放宽未发布 child 规则 |
| 启用 | `content_deployment_service.py:activate_content_deployment/_post_activation_smoke/retry_content_deployment_smoke` → `skill_service.py:publish_version` | 加 general family，记录单对象提前发布的事实；批量发布仍走 V2真实证明门。现有 post smoke 只看 DB可见/发布/索引，不称其为真实功能试跑 |
| UI验证 | `skill-assets/page.tsx:validateAll`；`lib/api.ts:runContentWorkflowValidation` | 现函数用文本 inputs、空 input_files、120秒轮询；自动批量需要文件及确认 mapping，不能用“院内部署验证”默认字符串模拟。复用正式表格材料准备和 saved-version preview |
| 回执 / 增量 / 恢复 | `content_deployment_service.py:_build_activated_receipt/prepare_content_restore_handoff/reconcile_content_restore_evidence/get_content_environment_state_receipt`；`content_release_service.py:import_content_target_receipt`；`scripts/backup.sh/restore.sh` | 沿用回执/base链和宿主恢复，不宣称现有 UI 有自动撤销。提前单对象发布失败需保留阶段 journal/旧引用；新建基线没有旧content receipt，不能伪造 restore handoff |
| 持久化 / 审计 | `core/database_pg.py:skill_asset_exports/skill_asset_imports/content_deployment_items/content_managed_assets`；`main.py:content_release_write_fence` | 字符串 family + JSON映射可容纳增量，默认无需 DDL。增加 JSON内版本化 provenance/阶段proof，不另建迁移系统 |

注意：`_portable_workflow_v2` 的 skill-node检测目前看顶层，而自动批量 judge 在 iteration.body。新逻辑必须递归扫描所有嵌套图；不能因顶层没有 skill 就误认为没有 child。临床与旧 pilot 行为保持原门禁。

## 4. 包格式、精确版本与内容一致性

### 4.1 最小载荷

外层继续 `yxdp2_content_release/v1`、manifest.json、CHECKSUMS.json、payload/*；新增 `family=general_skill`、`asset_type=skill`，内层 `yxdp2_general_skill_asset/v1`。general+关联批量要求新 capability `content_release_general_skills_v1`（planned）；目标同时必须具备 content_release_v1，缺能力先拒绝。新 capability 直到完整生命周期可用才由目标公布，旧包继续可读；旧目标遇到新包 fail closed，不把普通能力误当临床。

```text
payload/<asset-prefix>/asset.json              # 普通能力业务配置、内容投影版本与hash、逻辑依赖
payload/<asset-prefix>/bundle/<原相对路径>      # 已发布snapshot bundle 原bytes，包括二进制
payload/<asset-prefix>/source-provenance.json  # 源身份/快照manifest、原配置与hash审计；绝对路径去除
payload/<batch-prefix>/workflow.json           # 源精确批量editable definition与配置
payload/<kb-prefix>/asset.json + source.pdf    # 复用已有uploaded_knowledge载荷
```

- Bundle 以发布快照 `manifest.bundle_files` 为唯一列表；读 bytes 后核 path/size/hash，额外文件、丢文件、软链接、路径逃逸均拒绝，不静默补文件。复用 `get_version_snapshot`，**导出不调用 create_version_snapshot**（它会写文件/DB）。快照缺失或不完整先阻断；若 default 无 bundle，必须明确是无包提示词能力，不生成假 SKILL.md；deep_agent 要求真实完整 bundle。
- 快照现有隐藏文件/缓存排除规则不在本次放宽。“完整”指已发布快照 manifest 完整，非任意工作目录完整；用户声明的必要文件不在快照时明确报缺口，不扫描作者目录救场。
- 不从 package mutable root 或最新版本取文件，不调用临床 portable，不重新拼装 SKILL.md。同一精确版本在导出后被改写目录仍可 hash 拦截。
- 精确版本配置：skill 名称/code、profile/kind/domain/family 与适用类型；version 的 logic_notes、clinical_intent/contraindication_notes、input_schema/output_schema、skill_config、检查项声明（含 table_review_contract/brief/coverage 实际所在字段）、tools、evidence_required/evidence_convergence、runtime_mode/adapter/protocol、agent_policy、launch_contract、output_object_types、entry_shell_policy、output artifact contract，以及非空的其他实际业务配置。字段表采用**显式白名单 + 非空未知字段阻断/提示审阅**，不通过默认 `{}` 或最新版本继承补齐；不得丢掉 false/0/空列表的语义。
- 配置主源是精确发布版本；快照包含的 source/compiled 与当前行作内容投影一致检查。发布后 hook 回填的 batch_entry 等宿主字段可排除；真正业务字段漂移拒绝。快照未记录的 tools/agent_policy 等由精确行补充封存，不能声称历史快照已覆盖它们。
- KB绑定是 skill 级，历史发布时绑定未全部版本化。**本包冻结导出时选定精确版本使用的当前绑定集合**，标明冻结时刻，不声称还原当初发布时库存。有 frozen knowledge scope 时核其实际引用；源引用与当前绑定冲突拒绝，不从 latest猜测。
- create/preflight记录精确版本、快照digest、批量精确版本、KB原hash和配置投影；export重新核同一冻结集合与预检hash，不一致要求重新预检。发布 ZIP生成后只读，不复用新的latest内容。任何发现源存储变动的路径都失败关闭。

### 4.2 两种 hash，不能混为一谈

**运输完整性**：archive/package_hash、manifest_hash、每个 payload 文件hash依旧核完整 bytes，绝不因“平台字段”而忽略压缩包篡改。原 bundle SHA256跨端逐路径相等。

**能力内容一致性**：新增仅供内容发布使用的版本化投影 `general_skill_content/v1`（planned）。源、目标都调用同一确定性函数，canonical JSON排序对象key，数组默认保序；绑定集合按逻辑key排序。原 bundle列入 path+size+sha256；不以现有 snapshot.content_digest 作为跨宿主内容hash（它含authoring投影，且digest本身只是排序文件hash）。

| 字段 / 差异 | 内容边界 |
|---|---|
| 提示词、专业要求、检查项、合同、工具/证据声明、运行方式/agent_policy、工作流拓扑/配置、必要文件 | 属于内容，必须一致；不能用 strip()、全局空白折叠、集合排序掩盖正文或检查项顺序变化 |
| output_schema.skill_meta | **不能整块排除**：`declared_patterns` 是内容，`general_task_service.py:_get_declared_patterns` 会注入运行提示；detected_patterns/pattern_source/detected_at 是宿主派生投影，重新计算并单列审核差异。未知新增字段先报不支持，不扩大忽略名单 |
| 正文前宿主抬头 | 只有deep_agent且有对应宿主生成来源证明、精确识别 `_apply_deep_agent_skill` 生成的 name/profile/runtime_mode/protocol 外壳，且逐项等于另存配置时，才从 logic_notes内容投影拆除一次。default正文、用户自写 frontmatter/字段、二次抬头、不匹配抬头保持内容或拒绝；bundle SKILL.md bytes始终原样保存 |
| 末尾换行 | 仅提示词投影允许末尾连续 LF 差异（等价于 rstrip('\n')），用于现有宿主保存行为。内部换行、CR/CRLF、尾随空格、其他文本均不归一；bundle文件不使用该规则，仍核bytes |
| 时间戳、数据库 UUID、package/file/doc ID、绝对存储路径、creator、editor_url、request/session/draft/confirmation ID | 不进入内容hash；源值存脱敏provenance，目标值由宿主生成。禁止把业务文本内任意UUID正则替换为占位符 |
| table_batch_intent / table_batch_entry / frozen judge | 自动生成draft/entry ID不是内容；“需要自动批量”、绑定逻辑资产和精确内容版本是内容。把**已知引用字段**投影成 asset_key + child content_hash，目标核实际skill/version mapping；不会忽略依赖关系 |
| authoring model/provider/config_version、源validation/approval/runtime_status、旧run ID | 源provenance，不变成目标授权、可运行状态或合格模型证明。目标重新校验；runtime实际model/预算配置属于内容，不擅改 |
| brief/coverage/专业需求保留块 | 内容保留；confirmation ID/hash等会话授权是宿主字段，仅源provenance，不伪造目标需求确认。迁移使用管理员正式package/create与publish路径，不重跑AI authoring |

传输载荷用上述投影hash作为 general asset.content_hash；源原配置/身份等文件仍受外层CHECKSUMS约束。工作流现有family其它载荷hash不做全局重定义，仅有界自动批量采用明确版本的内容投影。来源UUID单列source_identity，不进入迁移后业务内容比较。

### 4.3 知识依赖与批量闭包

- 保持 `asset_key=skill:<source skill_code>`，provenance加 source_environment_key+skill_id+version；同code来自另一源不能自动接管。知识依赖沿用 `kb:<source doc_id>` 的逻辑key，附原file SHA256及业务文档元数据，目标ID映射另存，不能把同标题当同资料。
- 本轮默认**随包携带所有必要原文**，目标有同hash可复用，因此离线目标不需要请求源机。一个物理原文件可去重存储，但不同doc/版本/role的逻辑引用保留，不仅按hash合并业务文档。
- 查找覆盖 KB 和个人库对应 files，不只 `/kb/documents`。同hash文件还须可读取、有正确文档元数据、可授权且能在既有scope下使用；个人不可共享资料不自动改成system。无法安全复用则以原bytes通过正式上传owner新建目标system副本。
- 同hash且文档ready则复用并做scoped probe；同hash文件有正式KB索引任务则复用/等待或经正式 ensure入队，不重复上传。失败不重新上传绕开状态；多个同hash且语义/权限不同的目标doc需要确定性选择规则，无法唯一证明则阻断并在预检显示候选。
- 原绑定 role/scope/enabled/priority 全保留；reference不会变sample，disabled不会变enabled，specific_skill不会扩到global。首次范围只支持可证明的 specific_skill reference及无依赖普通能力；遇到全局绑定、数据源、规则集、蒸馏派生依赖等本轮不支持闭包，**显示阻断原因，不能静默漏包**。
- 普通能力选择若带 table_batch_entry，默认一起携带其**精确已发布**版本，显示将导出的子版本；只有intent而无已发布批量时不伪造成功，提示“先在源端完成批量发布”并阻断要求含批量的导出。
- 自动批量范围是 `user_table_review.py:qualified_definition` 可证明的 call_skill拓扑、递归唯一judge精确绑定本次单对象、无external write。导出源editable graph，依赖集合含judge asset_key；不任意递归搬迁多级workflow，不只复制模板生成结果。
- 源frozen_dependencies放provenance用于核来源；目标按依赖映射替换已知skill/doc引用，调用现有compiler重freeze。源模型route、registry/provider ID、旧proof不进入目标frozen。目标现有模型不合格就报缺口，不改默认模型/预算；包显式要求禁用模型/provider直接拒绝，不静默替代。

新family或有关联批量的序列化必须自动要求 `content_release_general_skills_v1`；调用方只传旧capability时拒绝，不以UI默认值承担兼容安全。内层schema、field inventory、closure与content投影由目标上传/预检再次验证，不相信源summary。

## 5. 目标安装、验证与自动批量时序

### 5.1 正式安装路径

1. 上传、manifest+内层校验、目标SHA/capability/backup/base检查。所有能力、文档、batch碰撞与不支持依赖在写入前报告。
2. 管理员维护确认后获得现有write fence和install generation；知识先复用/注册，普通能力导入原bundle，执行兼容检查。package层复用 `import_local_skill_package` 的安全校验与bytes落盘；能力层调用 `create_skill`、`create_skill_version`，配置完整且不依靠继承。新建和受管升级统一走正式version owner，不调用现有AI文本apply重建路径，也不让raw skill.pkg.json覆盖载荷配置。
3. package_id/bundle_root由目标生成，provenance/来源通过正式create payload或owner内专用metadata更新，不能UPDATE业务合同、is_published或runtime_status去修结果。将最终配置/原文件回读与内容投影比较；package内原manifest与外部runtime配置冲突立即拒绝。
4. `bind_existing_doc` 逐份重绑并回读。所有知识的ready/scoped probe通过后才能做单对象正式saved-version preview。运行前deep_agent按已有 `_run_deep_agent_preflight` 检查ready；目标脚本环境缺失只报告，不启动Docker/新建执行器。
5. `validate_content_deployment_asset`新增general分支：核真实目标run、user/owner、精确skill/version、studio_eval、终态、内容hash/资源映射未漂移、现有submission/证据校验结果。default也走其正式preview；不要求所有普通能力具备PPI八项，不把PPI专业判据硬编码平台。PPI细项作为验收脚本的独立fixture。

必须扩充只与本任务有关的创建参数/metadata能力时，在对应正式owner中显式增加字段校验；不能用后续SQL补齐遗漏字段。`materialize_local_skill_package`现有覆盖字段较窄且会从skill.pkg.json再次读取，**不能声称直接调用就能完整迁移配置**。

`authoring_meta.schema_version`等会改变gate选择的字段是业务行为声明，必须保留。现场 `skill_run_service.py:_requires_authoring_result_contract` 依赖 `general_authoring_apply_v1`，`publish_version`亦据此将deep_agent preflight失败升为阻断；不能把schema换成content-release或manual来绕过它们。迁移来源/幂等信息放独立 `authoring_meta.content_release` 版本化子对象及source_type/source_ref，原evidence_required、结果合同与检查项声明保持；新hook分支识别这个子对象，而非覆盖原schema。

### 5.2 先发布单对象，再完成批量：不改 child gate

现场 `DbDependencyResolver.resolve_skill` 要求 published+runtime ready；`materialize_table_batch_after_publish`亦要求已发布。故“两个草稿先同时装完、都试跑后一次启用”的顺序在当前runtime不成立。

本方案在内容发布第4步展示明确子阶段：

1. 单对象内容/绑定/索引/目标试跑通过。
2. 若存在自动批量，管理员通过页面动作“发布已验证单对象并准备批量”（planned，写入部署journal，含精确version），服务调用原 `publish_version`。不是隐式安装时发布，不绕过restriction/approval/preflight。没有批量的普通能力留到第5步发布。
3. `authoring_table_batch_service`增加仅匹配版本化content-release来源的分支，用包内原精确graph和目标child mapping，经 `create_skill/create_skill_version` 或既有V2创建owner安装批量草稿、compile/freeze；写回同一target batch link。原general authoring生成流程保持原行为。
4. 源draft/session/entry IDs只存provenance；新的batch intent为目标部署+asset key幂等身份，源自动生成id不得驱动 `_find_existing_apply`。受管升级复用已受管batch skill，新建其version；不再生成第二个同名批量。批量草稿原graph内容经映射投影必须与源相等。
5. 用户上传脱敏表格，复用正式inspect/prepare/确认mapping，运行完整批量 saved-version preview；记录父run与子run精确version/依赖hash/material hash。原 `match_workflow_v2_proof_runs/assert_workflow_v2_publish_proof`继续做真实完整图证明。
6. 第5步启用对单对象重新核版本、hash、ready与绑定，对batch调用原publish_version；提交managed state和receipt，再运行现有post smoke。单对象提前发布不代表整组完成，不在批量失败时产生activated回执。

这一步是**内容部署编排增加必要发布阶段**，不是新runtime或放宽gate。`skill_asset_imports.result_json`保存阶段与动作结果，`content_deployment_items.target_refs_json/proof_refs_json`保存目标IDs/单对象发布证明；现有validation状态可继续用，UI从子阶段投影allowed action。新增 `/content-deployments/{id}/prepare-batch`（planned）只处理已验证部署单对象，受admin、状态、generation、资源漂移与原publish gate约束；可重复GET回读，pending状态不得盲目重复publish/create。

维护fence只阻止新业务写，不证明已有运行已停止；进入提前发布前检查受影响能力是否有活跃父/子运行，存在则停在维护准备态，不自动取消。试跑所需现有上传和skill-editor路径已在维护allowlist，批量材料inspect/prepare若未获允许，只增加其准确路径与部署验证用途，不能放开整个业务API前缀。

## 6. 碰撞、升级、失败与审计

### 6.1 已存在能力

| 目标情况 | 处理 |
|---|---|
| 同一幂等包/阶段已有回执 | 核已记录目标refs/hash/阶段，返回既有结果，不重复上传、创建、发布、试跑 |
| 同一受管来源、相同content hash | 复用目标精确version，重核存在性、发布ready、绑定/原文件hash及有效proof；不只信 `content_managed_assets` 字段 |
| 同一受管来源、新content hash | base receipt+备份回执有效、当前版本无漂移且无活跃运行时，在同一skill新建版本，batch亦同一skill升级；旧version/snapshot/run保留 |
| 同名或同code、非受管（包括脚本今天重建的PPI） | 预检拒绝，展示目标身份。名称不同也不能绕过同源冲突；本轮不自动接管、覆盖、归档或加随机后缀。接管历史资产属于Later单独授权 |
| managed key碰撞但源environment/skill身份不同 | 拒绝；不能仅凭skill_code宣布同源升级 |
| 受管升级变更KB绑定集合/role/scope/enabled/priority | 本轮拒绝升级：绑定为skill级，安装期改绑定会影响旧发布版；不新增version-binding表、不提前解绑。相同绑定集合可正常升级；变更绑定的安全版本化后续单独设计 |

现有release是**完整desired state**而非追加一项。`_removal_blockers/activate_content_deployment`会处理包中遗漏的现有受管资产。因此本次general发布包在预检核对current受管集合，发现非本次明确替换资产被遗漏时拒绝；源UI显示必须保留的资产并要求完整保留集合。源库存无法重现其余受管项就报阻断，不伪造payload、不顺便停用现有资产。本轮不改成通用delta协议。

KB复用refs必须标 `reused=true/owned_by_deployment=false`；新建才owned=true。复用doc不会因本包失败、后续包遗漏或回退而被 `_removal_blockers`/removal分支归档、改权限或删除。general路径对复用资产 removal明确阻断；改名/元数据差异通过新逻辑文档处理，不修改共享doc。

### 6.2 失败回退

- **单个事务内失败**：rollback只撤本事务DB写；已经落盘bytes和先前提交的知识/版本refs记在部署journal中留待续跑，不用rm/delete清理。现有install逐item commit，不能宣称conn.rollback会撤全部安装。
- **发布前失败**：保留新草稿和解析任务，目标旧发布版/绑定不变；复用数据不动。按generation与owner恢复，旧worker回执不能改变新状态。
- **单对象已发布、批量未完成**：UI显示“单对象已发布，批量未完成”，不标ready/activated。维护fence保留；pending动作先核持久化stage/result和真实target version；不可用重发动作掩盖不确定写入。
- **受管升级中途失败**：优先停止后续，保留准确before/after IDs和真实proof；回退调用现有 `rollback_skill`，按原gate恢复原精确业务版本（API现按version_label定位，必须唯一且再核目标ID，歧义不得猜）。先恢复单对象再恢复batch，旧batch的frozen judge必须仍可证明并通过其route proof检查。原gate不允许回退时进入restore_required，使用已验证backup+宿主restore，而非SQL改发布位。
- **新建基线中途失败**：没有旧版本可rollback，也没有旧content receipt可供当前restore handoff；如实保留已验证单对象与未发布batch等待修复。若决定撤下，由管理员经 `skill_lifecycle_service.py:compute_lifecycle_impact/archive_skill` 归档本次新建且已发布能力，保留未发布草稿、版本/运行审计；这一撤下不是自动成功回执，也不触及目标既有资料/能力。
- **最终启用失败**：保留现有activation transaction回滚和activation_snapshot；提前单对象发布的commit需单列处理，不认为最后事务回滚能撤它。启用后smoke失败沿用activated_degraded/restore_handoff，备份/恢复结果hash核验后才接受restored回执。
- 回退不放宽模型/预算/证据门，不删除旧snapshot、run、已复用资料或目标既有能力；不改变未受管资产。

### 6.3 审计最小集合

复用现有四张表和JSON，记录：release/deployment/environment/build身份、archive/manifest/desired/content投影hash、source精确skill/version/snapshot、原bundle逐文件hash、原资料hash→target file/doc和复用归属、原绑定语义→target binding、source batch/judge→target batch/judge、actor、每阶段generation/job/row_version/状态/错误码/时间、before/after发布版本、真实单对象/批量/子run/proof/material hash、backup/activation/restore receipt。

source authoring model等仅provenance；不复制密钥、token、环境文件、源绝对路径、历史患者数据或历史run输出。原能力bundle若包含疑似凭据/禁止模型声明，预检阻断并报告原字段，不能偷偷删字段再发布。

## 7. 可独立合并的 PR 序列

依赖顺序 **PR1 → PR2 → PR3 → PR4 → PR5**。独立合并指每个PR在已有main上有封闭改动和验证，可先合并而不暴露未完成产品；不代表乱序合并。PR1–3不公布新target capability、不在UI开放候选；PR4完成目标闭环后才公布capability，PR5开放产品入口。旧family/旧pilot不因部分合并变更资格。

规模为工程估计（含测试，不计医学复评），不是已完成量；合计约 **12–18 人日、1,900–2,900 行净新增/修改**。若需要新增runtime权限、version-binding DDL或通用图迁移，停止并重新确认scope，不塞进本计划。

### PR1：普通能力载荷、内容投影与契约

- **Owner**：`content_release_contract.py:validate_manifest/validate_content_archive/desired_state_hash`；新 `services/general_skill_release_codec.py:project_general_skill_content/validate_general_skill_payload`（planned）；`skill_assets.py:ContentReleaseSelectionRequest`；`scripts/validate_offline_delivery_dir.sh:validate_content_release_package`。
- **改动**：general_skill family/内层schema/新capability名称；业务/宿主字段边界、已知引用逻辑key投影、原bundle严格清单和内层validate；内层拒绝未知必要字段、禁止模型/provider、不完整依赖。新增能力不自动放行普通V2图。
- **数据/接口/DDL**：POST release selection新增family；manifest/JSON字段增量、投影version显式；外层schema v1保持，DDL无（family列无enum约束）。新capability此PR仅定义，目标未公布。
- **测试**：codec单测钉死3次误停边界；declared_patterns变化、正文一字/内部空白/合同/工具/证据/依赖版本变化必变hash；generated时间/IDs与已识别抬头/末尾LF不误报；任意frontmatter/未知skill_meta字段不被抹去。包含pdf/xlsx/png/null字节小fixture，path+bytes/hash保真；ZIP路径、symlink、重复成员、配额、checksum篡改负例。离线validator与backend对同包判定一致。此PR无PG与真实模型E2E必要性（尚无写路径）。
- **风险/回退**：边界过宽会掩盖内容漂移，显式白名单及反例优先；旧payload无新capability行为不变。回退停止生成新family包，既有包保留，不回改历史hash。
- **规模**：2–3人日，400–600行。

### PR2：精确发布版本导出与闭包

- **Owner**：`content_release_service.py:_normalize_selection/_serialize_release/preflight_content_release/export_content_release`；新增 `_portable_general_skill/_resolve_general_release_closure`（planned）；`skill_snapshot_service.py:get_version_snapshot`（只复用读取）。
- **改动**：直接读取快照manifest原bytes，封存完整业务配置/来源；解析8份KB依赖及关联批量精确版本，自动入闭包；递归判定唯一judge、有界拓扑及源frozen版本一致，移除源frozen授权；预检/导出hash漂移阻断。ordinary default无bundle、deep_agent二进制bundle均覆盖。
- **数据/接口/DDL**：selection固定version；export.result_json加入封存集合/依赖摘要。POST流程与下载接口保留；闭包摘要进入现有summary，候选暂不公开。DDL无。源码/版本row关联内容字段与snapshot不足的关系明确，不能声称既有快照提供所有字段。
- **测试**：serializer单测PPI形状、带二进制fixture、缺snapshot/丢文件/多文件/hash不符/未发布/unsupported binding/嵌套额外child/源judge错版；PG只在隔离测试库验证published精确行、源publish pointer变化不追latest、KB集合变化触发重新预检；源KB个人库文件可读性覆盖。导出归档可离线解开比对，不调用模型。完整本机PPI→目标E2E留PR5。
- **风险/回退**：不能携带secret/源绝对路径；不可把PPI旧版写死。回退关闭新选择/导出，不重写原snapshot；临床portable等既有流程回归。
- **规模**：2–3人日，350–550行。

### PR3：目标普通草稿安装、知识复用与安全升级

- **Owner**：`content_deployment_service.py:preflight_content_deployment/install_content_deployment/_staged_target_refs_exist/_unmanaged_collision/_materialize_uploaded_knowledge/reconcile_content_deployment`；新增 `_materialize_general_skill/_rebuild_general_skill_kb_bindings`（planned）；`skill_service.py:create_skill/create_skill_version`；`local_skill_package_service.py:import_local_skill_package`；`kb_service.py:bind_existing_doc/enqueue_canonical_ingest`。
- **改动**：知识先行、原bundle package落盘、正式skill/version保存，强制回读投影；hash+权限+语义文档复用，绑定角色/范围不变；受管同源版本升级/同hash复用/非受管同名拒绝；升级绑定变化拒绝；generation/idempotency/失败恢复；阻断隐式移除既有受管/复用资产。
- **数据/接口/DDL**：target_refs JSON加入source identity、owned/reused、binding refs、content projection hash、安装stage与before refs；result JSON保存计划，不另建表。内部create payload的metadata/完整配置字段若不足，最小扩展正式owner并同校验。DDL无；不公布capability。
- **测试**：单测资料匹配边界、不可读个人库、同名/同源不同环境、配置覆盖冲突、binding重复不同语义、target refs错配、旧generation回执；PG验证初装/同包重放/同源升级/旧版本仍在/绑定变化拒绝/复用数据不变。故障注入文件落盘后DB失败、部分item已commit、enqueue失败/worker重启，均核journal且不误标完成。此PR以本地fixture导入隔离PG证明create路径，不真实模型、不启用。
- **风险/回退**：skill级绑定和完整desired state容易误改目标存量，本PR先拒绝这些危险升级/遗漏；续跑不靠删除staging。回退入口不开放general，保留已有草稿与审计，不删已有文档。
- **规模**：3–4人日，450–650行。

### PR4：单对象证明、正式发布、批量重绑与启用/恢复

- **Owner**：`content_deployment_service.py:validate_content_deployment_asset/activate_content_deployment/_post_activation_smoke/prepare_content_restore_handoff`；新增 `prepare_general_batch`（planned）；`skill_assets.py`新增prepare-batch endpoint；`authoring_table_batch_service.py:materialize_table_batch_after_publish`新增content-release分支；`general_workflow_v2_service.py:compile_workflow_v2_for_version/match_workflow_v2_proof_runs`、`skill_service.py:publish_version/rollback_skill`只沿用原gate；`main.py:_content_maintenance_mutation_allowed`只按实际需要增加精确材料准备路径。
- **改动**：general saved-version真实proof判定；部署第4步单对象正式发布并创建/升级源内容一致的自动batch；目标精确freeze、完整V2proof、启用receipt、before/after发布审计和safe rollback；活跃运行阻断、部分已发布状态和pending恢复。全部验证通过后目标公布新capability。不能导入源passed/ready/proof。
- **数据/接口/DDL**：新增admin prepare-batch动作与阶段allowed_actions投影；prepare需要已有单对象validated proof，不接任意skill/version。existing状态+JSONstage足够，无DDL；旧readers可忽略新增JSON字段，新capability只在此PR完整owner可用时advertise。
- **测试**：单测错run/owner/version/material/内容hash、假success/缺submission、sourceproof复制、publish restriction、runtime非ready、nested judge错误、发布后依赖漂移；PG验证单对象先publish→目标freeze→batch proof→publish全过程，缺proof必拒；当前模型路由未合格不改路由。故障注入publish事务/commit后回执丢失、batch创建失败、batch试跑失败、final activation失败/恢复证据错误，核旧版本、复用资料、fence、stage、receipt；rollback原gate不支持时进入恢复而不置位。本PR可用mock真实持久化run测试生命周期，不能将mock当最终真实试跑验收。
- **风险/回退**：先发布单对象有中间状态，必须用户可见且可续跑；不新增未发布child执行权限。撤回capability广告/入口，保留已有审计；需业务回退按第6节处理，代码回滚不等于数据恢复。
- **规模**：3–5人日，450–700行。

### PR5：内容发布页面接线与PPI真实端到端验收

- **Owner**：`content_release_service.py:list_content_release_candidates`；`frontend/src/lib/api.ts:ContentAssetFamily/ContentReleaseSelection/runContentWorkflowValidation`及新增general验证/prepare-batch客户端；`frontend/src/app/(admin)/skill-assets/page.tsx:ContentReleasePage/buildSourceRelease/validateAll`；复用正式表格inspect/prepare、saved-version preview、`table_review_export_service.py:export_table`；新增有界验收脚本 `tasks/platform-capability/acceptance/content-release-general-skills-e2e.py`（planned）。
- **改动**：公开普通候选及自动batch依赖摘要、精确版本/资料hash；资料自动入包但可审阅，不让用户手选齐依赖；单对象输入、文件/mapping确认、明确的prepare-batch阶段、试跑取消/超时与既有run_id续查；发布失败不显示完成。复用原UI结构，不新增能力详情/编辑器或设计系统。
- **数据/接口/DDL**：TS union/new action与现有adminAPI对齐；默认target capabilities在选择general时附新capability并显示兼容要求；前四PR提供接口，无新增DDL。试跑输入是用户材料，不随release夹带历史患者数据。
- **测试**：前端typecheck/该页面相关测试；浏览器实际“选PPI→导出→目标上传→检查→安装索引→单对象验证/发布准备batch→批量验证→启用→回执”一次。使用新建隔离PG数据库与独立storage/Redis任务命名空间/Qdrant collection；连接URL/DB名/collection硬校验，任何正式库地址/默认collection拒绝，Redis队列也不与正式worker混用。复用现有服务实现，不新建生产基础设施。详见第8节。
- **风险/回退**：不能沿用空file/默认字符串做batch验证；超时保留run ID，重查而非重启任务；不改预算解决长等待。隐藏general候选和UI动作即可停止新迁移，旧family照常，已导入数据不删。
- **规模**：2–3人日，250–400行；真实解析/模型等待时间另计。

## 8. 验证层次与原始复现闭环

### 8.1 在实施前固定的验收矩阵

| 类型 | 正例 | 必须失败的反例 |
|---|---|---|
| 内容/bytes | PPI精确快照+小型二进制fixture往返 | bundle多/少/改一byte、prompt字句变更、合同字段缺失、declared_patterns变更、role/scope变更、正文伪装宿主header |
| 普通范围 | default无依赖、deep_agent原bundle+reference | clinical冒充general、未发布、快照缺失、任意nested child/external write、KB原文无hash/不可读 |
| 目标复用 | 同hash ready且可授权；文件同hash但无KB时正式ensure | 同名不同hash、同hash权限不够、同hash元数据冲突、失败index冒充ready、复用资料被归档 |
| 幂等/升级 | 同包重复、同源受管新版且绑定不变 | 非受管同名、源环境身份不同、target drift、升级期改skill级绑定、遗漏其它受管资产 |
| 真实proof | 目标单对象/批量/child精确版+原gate证明 | source旧proof、错owner/version、只有step test、stale frozen hash、索引候选冒充原文交付、只有completed envelope |
| 恢复 | 每阶段真实refs续跑、正式旧版本回退/备份恢复 | pending盲重发、旧generation写新状态、SQL发布位、删旧数据、假restore receipt |

### 8.2 本机PPI → 新建隔离目标 → 一次真实试跑

1. 实施环境补齐admin认证后先GET重查产品/capability、源PPI精确发布版、batch、8份绑定/原hash和目标模型合格状态，记源/目标代码SHA；当前本文IDs只作追溯，不自动替代用户选择。目标要运行含PR4/5的同一可证明Git SHA。
2. 通过内容发布正式POST创建/预检/导出本机PPI，解包核原bundle两文件及完整配置/闭包；保存archive/manifest/content hashes。源不能导出旧snapshot混入新配置。
3. **仅在实施验收授权内**新建隔离PG数据库、storage、Redis队列/worker与Qdrant collection，和生产地址硬隔离；API绑定独立loopback端口，canonical本机服务不重启。若没有可安全隔离的现有运行配置，报告环境缺口，不能对正式库跑测试或引入生产新服务。
4. 首次隔离目标不预置PPI，上传原ZIP，按正式部署流程索引8份资料、创建单对象、回读内容/绑定。再用小型PG fixture覆盖同hash复用（含个人库原文件）、重放和升级，不为此多跑真实模型周期。
5. 使用 `middle-import/samples.json` 的脱敏三对象测试材料；内容不写入committed报告。选定单对象输入跑一次preview，然后页面明确发布该精确单对象并准备batch；三对象表格经正式准备/确认mapping，跑一次完整batch。原runtime和模型配置不改。
6. PPI验收检查原8项声明、check_8两角色、其余7项既定角色、单对象8/批量24模型项与宿主0；非人工结果按原声明核basis verified，原文引用必须对应实际交付的目标资料身份/页码/offset。核父子版本、原因/建议和平台Excel；不根据药理常识另设答案，不把人工结论计临床正确率。
7. 启用两能力回读published/ready与target frozen judge，再从正式运行入口解析到目标精确版本；真实preview是功能证据，DBpost smoke是发布/可见性证据，各自报告。一次真实batch不得因测试脚本轮询超时反复启动。
8. 保存源/目标SHA、数据库隔离证明、target refs、run IDs、响应/Excel hashes、proof/receipt与实际执行测试数；记录已执行/未执行/失败，禁止把计划测试写成通过。完成后只停止本次隔离进程；清理仅按本次资源清单单独确认，不清理生产/Colima/用户文件。

本轮未运行上述测试。PG单测与mock只证明事务/门禁；真正迁移可运行结论需要第5步真实run。验收证明“迁移闭环”，不重新宣称第10轮PPI已达到临床完整验收。

## 9. Now / Later / Not needed 与不确定项

**Now**：普通能力精确原bundle/config载荷；内容/宿主字段投影；原文hash复用与reference重绑；PPI有界自动batch闭包；正式创建、单对象先发布、batch重新freeze/证明/发布；碰撞、幂等、维护、回退审计；原内容发布页面最小接线；一次隔离真实PPI迁移闭环及比例适当的负例。

**Later**：接管今天脚本重建的非受管能力；version级KB绑定变更升级；全局reference/复杂权限迁移；任意多child/多级workflow闭包；sample/data_source/rule/蒸馏来源依赖的通用搬迁；额外资产详情/原目录下载独立入口；签名信任链、通用增量协议、长期归档清理。遇到这些资产当场报不支持，不静默删掉依赖。

**Not needed / 明确不做**：

- 不新建PPI能力正文、不AI再生成/润色专业要求、不把general变clinical，不修改八项含义或check_8角色。
- 不改模型、默认路由、qualification、预算、并发、token限额、证据/完成门；**禁止MiniMax-M2.7和MiniMax provider endpoints**；冲突先报告，不静默换模型。
- 不引入新runtime、未发布child授权、版本绑定DDL、通用图迁移框架、消息队列、存储服务或部署平台；不做性能优化/大型benchmark/临床准确率复评。
- 不重造snapshot/package/KB解析索引/Excel导出，不迁移PG/Qdrant主数据体系，不重构authoring V3或改AI修订二进制继承（这是另一问题）。
- 不复制源run/proof/approval/publish位、registry凭据、absolute path、源.env/患者样本；不SQL绕过正式创建/发布门禁。
- 不覆盖、删、归档目标同名/同源非受管能力和复用文档；不触发其它受管资产的隐式removal；不清理Colima、目标库或dirty worktree。
- 本轮不生产实现、测试数据库创建、模型调用、commit/push/PR/merge/部署；Claude审阅后也仍需用户明确实施授权。

尚未验证：目标中间机/院内build/capability/模型合格性与运行环境；HTTP产品/能力实时投影；浏览器实际交互；隔离测试配置；真实导入/试跑/恢复。均不冒充通过。实现时认证GET或隔离环境检查失败，应具体报告环境缺口；不能据此再造平台。

Claude重点审：内容白名单是否漏行为字段、source snapshot与发布后metadata差异、nested judge闭包、同hash资料权限/元数据、先发布单对象的中间状态与回退、skill级绑定升级限制、完整desired state对已有资产的影响。若审阅提出跨runtime/DDL/通用协议扩张，先按 necessity/metric/cost重新讨论；本计划不预授权。

## 10. 接线确认

本计划选用现有普通default/deep_agent与通用V2主轨，input/数据源/输出surface均复用原合同、原资料与现有试跑/Excel/回执。新增仅为release codec、依赖映射及生命周期编排；正确性来自确定性hash/映射与目标正式gate/真实run，不来自模型迁移时的重新创作。

按 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 第4步：“最后必须明确询问用户是否确认;未确认前不得进入实现”。**待 Claude 审阅完成后，你是否确认按本计划（或其审阅修订版）实施？** 当前仅交付计划，不提前开始生产改动。
