# B 第 0/1 轮接口记录

基线 a23c979d0；本轮用户已授权 bridge-lite 确定性桥接实现，协议查询及 owner 核对见 REPORT。

## F0/F5（桥接拥有）

- `GET forms/{id}/bridge`：完整 checkpoint 锚点、五卡建议与已存确认、bridge_revision、当前/历史生成身份。
- `PUT forms/{id}/bridge`：expected_revision + expected_bridge_revision + request_id + confirmation；允许保存未填完的选择，严格 CAS，客户端不能写运行参数/来源字段/完成回执。
- `GET forms/{id}/bridge/candidates`：source_id + version_id + search + page + page_size；只返回当前授权样例中实际出现的精确名称，含样例身份及未知行数量。
- `POST forms/{id}/bridge/preview`：只读枚举确认页范围，返回对象数、方面数、乘积与背景数量；不调用模型。
- 复用 `POST forms/{id}/prepare` 和 `/generate`；问卷在旧 organize_checks 前分流。prepare 读取服务端已保存确认，generate 仅应用冻结候选。
- 成功返回 skill_id/version_id + encounter 输入合同及现有试跑入口身份；不自动试跑或发布。

## F1/F2 必要 owner 接口（待 sol A 冻结文件对齐）

B 不写运行文件；运行代码尚未进入本分支。不复制 example 的模型/预算、业务名称或阈值。

需运行 owner 给出服务器端读取点，返回：

1. 版本化来源描述：支持来源类别 id/label/data_types/name_field/逐行单位；自由文本文书 document_types（必要时 source_data_types 交集），结构镜像排除证明。禁止从 C2 或任务名推断来源类型。
2. 已获准的 packet_runtime 配置（不含 URL/密钥）；没有批准配置则生成应报缺口，不给试验示例默认值。
3. `CONTENT_FIELDS` 含 packet_runtime/answer_contract/judgement_policy；PacketExecution 接受 v2；SourceRows 和 FactPreparation 验证器；运行声明完整往返。

本包先按参照声明做纯编译和合成隔离 PG 接线测试；真实运行 admission/结果回读在汇合一，不能以夹具通过替代。

## 已按 R1 更新

已读取 A 的 `tasks/b2-runtime/INTERFACES-F1-F4.md` 与 `checkpoint-R1.json`（b2-runtime/R1）。F2 本轮不增加 source_data_types；同一目录范围的全部原始单元交运行 owner。B 的 schema 始终调用运行 owner 的 SourceRows / PacketExecution / RuntimeConfig / AnswerContract / JudgementPolicy 验证，不在 B 复制它们。参考测试对六个运行合同模块和来源枚举模块逐文件核对 R1 hash，支持汇合后 `B2_BRIDGE_USE_INSTALLED_RUNTIME=1` 改用已安装模块。

`runtime_capability_catalog_service.py` 的 R1 前置 hash 为 `ef120d9a80c38fae725c5aeb20c75d554a334744cf980368a52f777e2262f5b8`，它未在 R 导出白名单，而在 `unchanged_shared_prerequisites_not_exported` 中；集成人必须保留其向声明验证传 logic_notes/bundle_files/bundle_root_path 的接线。B 不写该 C/集成文件。

### 尚未提供的服务器接点（明确是请求，不是已有能力）

`load_capabilities` 目前只做 fail closed 的 owner 接线：

- `patient_record_snapshots.authoring_bridge_sources(conn,user_id,is_admin)` **尚未实现**。期望 `{version, sources:[{id,label,data_types,name_field,object_unit:'source_row',unit_label,target_supported?}], narrative_scope:{version,document_types}, default_background_source_ids?}`。纯背景来源可 `target_supported=false` 且无 name_field，用于完整保留含文字的结构原行（R1 的 CASE_INFO）。它须来自 R1 已核来源描述，并核对当前来源映射/新类型边界，不能从任务名猜。id/字段不是作者输入。
- `packet_v2_contract.authoring_bridge_runtime(conn,user_id,is_admin)` **尚未实现/无获准配置交接**。期望已经获准且可通过 RuntimeConfig 的字典，不含 URL/密钥。B 不选模型、不从 example 复制额度、不建环境变量旁路；未取得时 prepare 返回明确 503。

以上方法名为 B 提出的适配接点，R/I 可以给出已有 owner 的等价读取点再改这两处调用；不能把本文的方法名当作平台已具备的 API。

### 必须由 R/I 收口的已复现断点

`skill_reference_scope_service.freeze → validate_source` 仍比较当前可编辑表单 revision/raw hash。即使 checkpoint 和保存版本未变，只编辑未采用候选也拒绝旧版试跑。复现脚本与 JSON 证据见 REPORT。

最小需求：attach_candidate 以 runtime_bridge.generation_key 定位（同一 source_revision 可有多个生成）；引用成员来自本代的确认资产而不是当前可编辑 basis_file_ids；reference_basis 保留这份不可变版本/生成身份。validate_source 核验冻结的已生成稿，而不是当前编辑页。仍须实时验证 file/doc 身份、内容和 ACL，不能跳过门，也不能调用 B 的“当前草稿生成”校验来禁止旧版本回看/试跑。

普通 member 还受既有模板/原文块能力目录资格保护；B 没有豁免。C/集成负责精确绑定与真实资格，不以本包 admin 合成测试替代。

## 第 3 轮 F5 增量（C2，2026-11-09）

- `POST forms/{id}/bridge/preview` 的 body 为 `{expected_revision, confirmation, sample_version_id?: UUID}`。confirmation 始终是全局作者选择；`sample_version_id` 仅指定当前只读视图，不写回或参加生成键。多样例必须指定；旧单样例请求可省略。预览版本沿真实 ACL/来源读取，也可与确认样例集合独立；名称仍必须由完整确认样例集合证明。合法零匹配返回原响应形状的 `object_count=0,item_count=0,objects=[]`，不是错误；未知来源保留原有语义。
- `GET forms/{id}/bridge` 及保存回包增加 `selected_name_samples: {exact_name:[version_id]}`，为只读即时投影。仅返回当前有权读取、同一 source、已验证的字面名称来历，顺序沿确认的样例顺序；无可核来历为 `[]`。全部模式保留名单也可回读来历，但不成为运行过滤。响应 `samples` 提供同一核验过的版本/encounter/label；撤权不泄露身份，原选择/失效回执保留。不能将投影写进 confirmation 或 PUT 顶层。
- 前端查看已选用上述映射与 samples 显示来源；无映射等待保存/重新核对，不以当前页候选是否出现某名推断来源。
- 试跑进度生产者归 A：既有 `GET skill-editor/previews/{run_id}` 增 `packet_progress`，schema `packet-progress/v1`，basis `persisted_execution_ledger`。C 消费各 stage 的 `code/state`、segments/pages、补充结果组数，按服务端状态展示，不由计时或当前 stage 推定其他步骤完成。没有该投影时保留“试跑中”；旧 events 只标示有证据的当前步骤。此处只是消费合同，不新增运行/权限/发布路径。
