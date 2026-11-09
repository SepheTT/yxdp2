# 工作包 B 第 0/1 轮交付

**B1_BRIDGE_BLOCKED。B 自有的确定性编译、确认保存、未发布版本保存/重开、失效/恢复、五卡 API 和保存版本试跑分派已完成并通过定向测试；生产贯通仍受来源/获准运行配置读取点、运行侧资料冻结门阻断。不能把合成夹具通过写成普通作者已可用。**

基线：`b2/bridge-backend@a23c979d06167f747a32f19d16140b90d3222d35`。依据 bridge-lite、parallel-plan，以及 A 的 `b2-runtime/R1` 冻结接口和文件 hash。未提交、暂存、发布、部署、重启、操作屏幕或调用真实模型。未写业务库。只写本 worktree 与测试临时目录。

## 目标与边界

完成条件：两份不同领域的完整 B1 稿，经同一 compiler 和正式 session/apply 保存为未发布版本；关键声明、正文出处、确认页选择保存重开一致；修改、撤权、伪造来源、重复请求不能绕过；现有保存版本试跑接口收到确切版本。真实运行 admission→结果回读留在汇合一。

创建协议已读并按本次用户指定的接线实施授权执行：输入是完整 B1 checkpoint＋作者确认，输出是逐条来源对象的 v2 版本；不创建业务 skill/package/知识资产，生产实例库存 N/A。主轨复用 deep_agent＋tool_runtime_v1、record_source_rows、check_items/v1 和现有 preview-stream。专业判断、阈值、硬判范围 N/A（compiler 不作专业判断；只保留作者要求）。实际证据/覆盖/预算/模型准入仍归 R，不复制运行逻辑。

## 已落点

- `authoring_runtime_bridge.py`：从 C1–C10 有效快照、已采用进阶/补充和资料绑定提出五卡；精确名称/全类别、背景类型、可删改栏目、原词三分类、仅组合角色不明的资料用法；稳定 aspect→check ID、正文和 v2 声明编译。所有 locator 指向这一版的准确原文区间/hash。
- `schemas/authoring_form.py`：只接受作者选择的 DTO；不接受运行参数、源字段绑定、宿主回执或客户端完成标记。确认页有独立 CAS revision；未填完也可保存。全部模式可保留先前名单，编译不启用该名单，切回精确模式重新核对来源。
- `schemas/general_authoring.py`：完整保留 source_rows 与三份 v2 配置；调用 R 的严格 owner models 验证。B 不手抄运行 schema。确定性候选一次规范化为带正确 alias 的 DTO，防止保存/重开才悄悄补默认值。
- `authoring_form_compile_service.py`：问卷在 organize_checks 前分流；不触发旧样式门、进阶全完成门或创建模型。保留其他轨道原行为。生成只应用冻结候选，采用既有会话、CAS、请求身份、包冻结与 apply owner。
- `authoring_form_service.py` / session service：服务端检查完整 B1、生成键、冻结候选与 session 身份；仅此来源免创建模型资格，运行模型就绪门仍保留。已生成后的有效修改可重新完成草稿，新版不改旧版。反馈/诊断/例子仍关闭，剥掉问卷标记也不能绕过。
- `general_authoring_service.py`：桥接首版复用已有 stage-package＋create_skill_version 路径，先把版本原文目录准备好再校验出处；后续版本使用同一 owner。无新版本表、执行器或发布路径。
- API：GET/PUT `forms/{id}/bridge`、GET `bridge/candidates`、POST `bridge/preview`；prepare/generate 沿现有入口。GET 返回新建议和保存的旧确认，过期时可恢复；候选/预览只读，预览保留未知行与原文 locator。试跑使用 `/api/v1/skill-editor/{skill_id}/versions/{version_id}/preview-stream`，输入为该版 encounter 合同。
- 每代保存冻结 confirmation/summary，自然 `version_number/created_at` 来自实际版本。现有 PUT form 的 preview_run_id 精确关联到运行所属版本；GET 从用户＋确切版本＋studio_eval 的持久运行记录恢复全部指针，断流前没有回写指针也能回读。仍核对运行 owner、purpose、version 与 bound-record ACL。

同一有效内容/确认只得到一份版本；丢回包、Redis 过期仍通过 PG 找回。失败的 create 确认在另一确认成功后重试，会形成同一 skill 的新版本，不另建 skill。未采用的可选写法不使编译版失效，已采用的有效变化才需新生成。

## 与 bridge-lite 的差异及原因

1. 出处使用版本 bundle 内 `references/authoring-rules.md`。正式首版导入在挂接目录前核验，logic_notes 此时仍带包 frontmatter；实测会错区间。冻结正文文件＋既有 stage owner 使准备、保存、重开都核对同一字节，不改 R 的验证门。
2. 按 R1 F2，本批不增加 source_data_types；栏目显式声明已核目录类型，删光后无 context selector 可偷偷再派生栏目。背景只写类型，绝不复制目标名称过滤。
3. 保留名单只作确认页状态。all 模式下不进入声明或生成键，避免切换/保留 UI 选择多建执行内容相同的版本；精确模式仍要求真实样例中的字面值，不补别名。
4. 自由文字的时间/合看/例外保留为作者规则。没有可靠字段/参数绑定就不编 calculation 或 scope_annotation，不宣称已执行固定计算或宿主排除。
5. 传统 form.assets/asset_operations 尚无可证明的可分享映射，桥接明确拒绝并保留草稿；B1 依据资料继续走 basis_file_ids/确认绑定。这避免把样例患者原文打进可分享包，不是静默丢附件。
6. 版本页/试跑恢复的最小后端补充已按 F 的 F5-requests 对齐；不包含前端实现、结果 renderer 或 v2 发布证明。

## 未关闭的必要依赖

### 来源与运行配置（R/I）

R1 给了已核来源描述资产和 RuntimeConfig 合同，**还没有提供服务器端的来源选项读取点或一份可采用的获准 packet_runtime**。`load_capabilities` 中的方法名是明确提出的对接请求，当前不存在；不是平台已有能力。缺失时返回 503，不从 example-v2/实验技能抄模型、tokenizer、思考开关或额度。

需接点、字段、来源新类型/映射漂移边界见 `INTERFACES.md`。来源须提供可读类别、逐条单位、名称字段、目录范围及版本；纯背景来源应能完整保留含 summary 的结构原行。普通作者不填技术映射。已向用户询问获准配置的身份/交接位置，尚未取得。

### 已复现资料冻结断点（R/I）

真实 `skill_reference_scope_service.freeze → validate_source` 仍要求当前编辑表单 revision/raw hash 等于旧生成记录。复现结果：完整 checkpoint 不变、保存版本不变、编辑的文字未采用，试跑却报 `reference_source_changed_regenerate_required`。前一次能准入，修改候选后不能；即使没有引用文档也如此。

`reproduce-reference-source-gap.py` 调真实 PG 冻结门，真实模型 0，退出码 2；JSON 在 `evidence/reference-source-gap.json`。B 没有跳过它。R/I 需以确切生成键/不可变版本验证冻结稿，同时继续实时校验资料 ACL/身份/字节；不能把“当前草稿能否新生成”的门用于禁止旧版本试跑。attach_candidate 也需按 generation_key 而非 source_revision 选代，并使用该代确认的资产，避免同一 revision 多次确认串代或热读当前 basis_file_ids。

### 汇合前置（C/I）

R1 的 `runtime_capability_catalog_service.py` 前置 hash 在 checkpoint 的 `unchanged_shared_prerequisites_not_exported` 中，未随 R 导出。它必须向 v2 验证传正文/目录；B 未修改这个 C/集成 owner 文件。普通 member 的模板/原文块资格也仍受真实能力目录保护，B 不作豁免。本包 admin 合成保存测试不构成 member 真验收。

## 前端接口交接

精确请求/字段见 `INTERFACES.md`、F 原始请求及 B 追加回执 `F5-requests.md`。成功和过期响应由真实合成 B1/API 链导出：`example-medication.json`、`example-laboratory.json`、`example-stale.json`；不是手改运行 JSON。前两份包含完整 checkpoint、五卡请求、编译候选、未发布版本结果和重开投影。检验例从 B1“检验报告”得到 processing=material，仍由确认来源正确编成 encounter，不以首屏 processing 拒绝它。

前端展示 message/人话摘要，不显示内部 hash、字段代码或模型配置。版本详情读本代冻结 confirmation/summary；结果的 partial/not_completed、宿主不适用、主动人工等按 R 的 F4，不能由本包生成状态推断。部分/全未完成报告夹具和运行语义继续由 R/F 维护，本包不伪造真实运行回执。

工作树中并发出现的 frontend/** 与 tasks/b2-frontend/** 改动来自前端 owner，已只读核对接口并保留，**不在 B 白名单，不计 B 实现或测试**。F5-requests.md 保留 F 原文，仅追加 B 回执。本包没有使用 node_modules 或前端软链。

## 验证回执

完整串行命令已放入 `sh tasks/b2-bridge/run-tests.sh`，可用 BRIDGE_PYTHON 替换解释器。以下为单组重现前缀：

```sh
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/yxdp2_b2_bridge_test \
TEST_ISOLATION_REPORT_DIR="$PWD/tasks/b2-bridge/evidence" \
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/b2-bridge-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
```

| 命令（接上述前缀） | 实际结果 | 证明边界 |
|---|---|---|
| `-m unittest backend.tests.unit.test_authoring_runtime_bridge backend.tests.unit.test_authoring_runtime_bridge_pg.BridgePGTests -v` | **26 passed**（11 编译/DTO＋15 PG/API），50.026s | 两领域同 compiler、全部/精确/未知行、栏目删除、三类原词、歧义资料角色、完整保存重开、撤权/伪造/失效/CAS/重复/丢回包/旧失败重试、版本历史和确切试跑分派。真实 v2 owner 是 hash 固定的只读 R1 夹具；不是已集成运行。 |
| `-m unittest backend.tests.unit.test_authoring_light backend.tests.unit.test_authoring_form_assembler backend.tests.unit.test_general_authoring_session backend.tests.unit.test_general_authoring_api backend.tests.unit.test_per_check_packet_contract backend.tests.unit.test_general_authoring_round2 -v` | **147 passed**，7.871s | B1、普通表单、session/API、v1 packet、旧 workflow 拒绝与通用合同定向回归。 |
| `test_authoring_form_trial_pg` 的前三种处理恢复、历史不完整、错 owner/purpose/version、改稿、bound ACL 五项＋B1 旧出口关闭、十题完成两项 | **7 passed**，7.626s | 原有指针保护与问卷门未被批量放开；未执行该文件的发布测试。精确七项命令在 run-tests.sh 第三组。 |
| `tasks/b2-bridge/export-examples.py` | **exit 0** | 合成实际 B1→确认→compiler→正式未发布版本→重开 DTO；回执 evidence/examples-receipt.json。 |
| `tasks/b2-bridge/reproduce-reference-source-gap.py` | **exit 2 / CHANGES_REQUIRED** | 上述未关闭的 R/I 资料冻结门，不能报成通过。 |
| `git diff --check` | **通过** | 仅格式检查，不证明运行。 |

最终回归只访问 `yxdp2_b2_bridge_test`，suite 使用 UUID 独立 schema 且退出清理，PG 串行。隔离日志 `database-connections.log` 仅此测试库；`nonlocal-attempts.log` 为 0 字节。私有 Redis 来自既有测试 harness，不碰应用端口。测试中创建模型出口均设为抛错；运行资格/来源描述是明确的合成宿主输入，saved-version preview 只替换 stream 边界，实际运行/预算/材料与报告链尚未在 B 分支执行。

未跑后端 discover、55 例 benchmark、真实模型或真实 HIS/PDF 病例。检验合成条目测试不为真实 detail 内嵌多结果的粒度背书。

## 汇合一清单

Now：导入 B 白名单与 A 的可追踪 R1 检查点、补其共享前置；接获准来源/运行配置读取点；关闭上述 reference_source 最小反例；在精确集成版本上令 B 两份真实编译产物走真实 admission→构包→模型输出替身→报告回读。C 再核普通 member 精确绑定，不将合成 admin 当作真实资格。

Later：发布证明、真实专业作者走查、PDF 核准源行及其范围、独立总体专业总结、明确字段绑定后的固定计算。它们不混入本包 compiler。

Not needed：新表/新执行器/新业务模板、药名/项目名分支、默认专业答案、自动别名、第二套整理/补问、把进阶全确认或结果样式变成额外完成门。

B 白名单在 `files.txt`，已跟踪文件的独立补丁在 `tracked.diff`，新增文件按白名单原样读取；`CHECKPOINT.json` 记录文件 hash 与 R1 参照身份（自身排除）。可用 `python3 tasks/b2-bridge/build-checkpoint.py` 重建交接快照。本包无 git add/commit；其外改动均保留给原 owner。

verdict: B1_BRIDGE_BLOCKED

## 第 3 轮 F5 收口（sol C，2026-11-09）

**C2_READY。** 当前工作区已完成独立 `sample_version_id` 预览、全局确认保留、合法零对象，以及 GET/保存回包只读 `selected_name_samples`。沿真实样例 ACL/原行枚举核对名称；投影不可写、不进入编译或生成键。前端已接来源标注与 A 当前的 `packet-progress/v1` 阶段投影，未改 A/D 生产文件。

最终定向后端 **39 passed**（新增F5 13 + 原桥接26），[日志](evidence/c2/backend-final.log)；桥接前端 **60 passed**（原46+新14），原问卷/创建页等回归和tsc通过。只访问隔离 `yxdp2_b2_bridge_test`，非本地尝试0字节；无真实模型、业务库写入、服务重启/部署、浏览器或git add/commit。详细接线、复现命令、证据/限制与当前依赖hash见 [前端报告第3轮](../b2-frontend/REPORT.md) 和 [verification](../b2-frontend/evidence/c2/verification.json)。真实 member/模型/浏览器/发布资格仍归汇合二。
