# I3：原文页 v2 专用能力登记与成员生成错误可见性

结论：I3 修复与离线回归完成，后端 114 项、前端 62 项通过，TypeScript 检查通过。五条 v2 真实验收仍为 pending，后续由 Claude 重新取证与代审。此次是已批准的平台门禁修复，不创建或改接业务 skill。已读创建协议与能力事实源；不再重复请求接线批准。

## 目标与完成条件

给 `record.original_pages` 的 v2 原文读取链增加独立验收绑定。成员在该绑定 pending 时被拒，并看见安全原因；五条 v2 精确证明完整且 scope 匹配后，成员可确定性生成未发布版本。旧原文页绑定、其他能力门和管理员行为保持原有条件。换类别保留整份参考样例，清除依赖类别的对象选择。

## 根因与修复

- `authoring_runtime_bridge.compile_bridge` 一直声明 `material_plan.blocks=[record.original_pages]`；v2 的 `packet_v2_input.prepare` 调用 `RecordContext.prepare(..., full_scope=True)` / `document`，通过病历读取宿主取原文和续页，因此能力声明必须保留。
- 原目录没有对应 v2 绑定，选择校验按 id/version 命中旧 `material.record.original_pages:material_plan`，其真实验收 pending。此前四条 v2 passed 无法替代旧轨证明。管理员可取证，成员被门禁拒绝。
- `PACKET_V2_CAPABILITIES` 新增第五项，owner 是 `app.services.per_check_packet_record_context.RecordContext.prepare`。目录将其 binding 合入原 `material.record.original_pages` entry（仍只有一个 entry），新增 `Binding.variant=per_check_packet_v2` / adapter `per_check_packet/v2`。精确 EntryRef、fingerprint、acceptance lookup 和 C snapshot 均按 binding 的有效 variant 计算。
- 原文页两个绑定各自审批、各自过滤；v2 passed 不会开放旧绑定。旧 material_blocks 兼容列表只依据 material_plan_v1 绑定投影，复用同一次验收判定结果，避免旧列表借 v2 的状态显示可用。其他 entry 的整组验收语义维持原有规则。
- 选择校验只在 `packet_execution.mode=per_check_packet/v2` 且 block 是 `record.original_pages` 时查专用 v2 绑定；非 v2 和其他块仍查 material_plan_v1。桥接编译的 blocks 与 fact_preparation 声明未删改。
- implementation_hash 覆盖 RecordContext 整个 owner 文件、packet_v2_input、原文目录与读取宿主（BoundRecordReader、BoundDocumentInput / RecordSkillInput）、来源、权限、原文/续读及来源回执相关依赖。目录生成只检查 owner callable，不执行读取。
- `submit_candidate` 的能力校验错误由 AuthoringError.detail 携带，API 原先仅映射 reason_code，丢失 blocking。现在 generate 的 422 可返回 `{"code":"candidate_invalid","blocking":["material_block_unavailable:record.original_pages"]}`。只允许来自实际块/能力目录的精确代码，不回显任意 prose、患者内容、资源名或内部路径；其他候选错误继续用原 reason_code。成员和管理员共用此安全映射。
- bridgeError 将能力未开放说明为：这类检查需要的病历读取能力还没有对普通成员开放，请联系管理员。草稿和选择已保留。
- 前端独立问题是状态清除 bug：`sourceChange` 同时重置 sample_version_ids 并调用 `chooseRecord(null)`，主动删除 bridge_record/bridge_encounter。样例是整份病历，后台支持按不同 source 重新读取候选，没有换类别必须丢弃样例的约束。现在保留样例 ID、视图与 URL，只重置 mode/exact_names/object_unit，并重新提出该类别的背景和栏目。DOM 回归覆盖先样例后首次类别、再次换类别、候选按新类别读取、保存后样例仍保留。

## 验收索引恢复 pending

原四条 passed 来自旧的四绑定集合。新增第五绑定和读取依赖后 snapshot 已变化；按协议不得把旧证据或审批移植到新 snapshot。本轮明确授权的一次性撤回仅处理下面四条，随后使用未改弱审批约束的 C 工具刷新五条 pending；工具仍拒绝覆盖已有审批，未执行真实 register-approved。

| record_id（前缀均为 real-data:b2:） | I3 后状态 |
|---|---|
| input.record_source_rows:per_check_packet/v2 | passed → pending |
| guarantee.per_check_packet:per_check_packet/v2 | passed → pending |
| material.record.fact_preparation:per_check_packet/v2 | passed → pending |
| material.record.background_source_rows:per_check_packet/v2 | passed → pending |
| material.record.original_pages:per_check_packet/v2 | 新增 pending |

五条 approved_by/approved_at 均为 null，approval_scope 和旧 dataset/evidence/审批结果指针已移除，result_ref/hash 改为当前协议，metrics.acceptance_stage=admin_evidence_pending、member_final_acceptance=pending。旧 `material.record.original_pages:material_plan` 的整条 JSON 保持原样（pending），其余 71 条历史记录也保持原样。

- 旧 snapshot_hash：`0cc4fc317338bb9d441239aad10fa82fef40eb2d4789cfe67fb3076135dc8d8b`。
- 新 snapshot_hash：`8fc88bde94a83f1ac7a31a73de5cb012b3f8d2181ffa29dfe4a8eee5729e1769`。
- 新 snapshot 共 7 个绑定：5 个 v2 + 旧原文页 + input.encounter:authoring；pending/approved 工具合成流程均处理 5 个 v2 记录。
- 新 snapshot 和登记草稿：`tasks/b2-int/i3/c-acceptance/`；撤回原因/前态 hash：`tasks/b2-int/i3/reset-receipt.json`。
- snapshot 基于当前未提交工作区及 HEAD `fec3f44ae4810662193d2f35c41f5cd888585ea9`。Claude 提交导致 revision 变化时，先重取 snapshot，再管理员取证及一次登记 5 条，不能复用旧回执。普通成员在重新审批前仍应被拒，这不是 I3 未修复。

## I3 改动文件清单

这里只列本次增量；已有 I1/I2 和代审改动保留。

- `backend/app/schemas/runtime_capability_catalog.py`
- `backend/app/services/runtime_capability_catalog_sources.py`
- `backend/app/services/runtime_capability_catalog_service.py`
- `backend/app/services/runtime_capability_catalog_policy.json`
- `scripts/build_runtime_capability_catalog_policy.py`
- `backend/app/services/runtime_capability_acceptance.json`
- `backend/app/api/v1/general_authoring.py`
- `frontend/src/lib/api.ts`
- `frontend/src/components/skill-studio/authoring-v3/bridge-model.ts`
- `frontend/src/components/skill-studio/authoring-v3/BridgeWorkspace.tsx`
- `backend/tests/unit/test_runtime_capability_catalog_acceptance.py`
- `backend/tests/unit/test_runtime_capability_catalog_packet_v2.py`
- `backend/tests/unit/test_b2_c_acceptance_tool.py`
- `backend/tests/unit/test_b2_i3_error_visibility.py`
- `backend/tests/unit/test_authoring_runtime_bridge_pg.py`
- `frontend/src/components/skill-studio/authoring-v3/BridgeWorkspace.dom.test.tsx`
- `tasks/b2-runtime/offline/prepare_c_acceptance.py`
- `tasks/b2-runtime/offline/C-ACCEPTANCE-PROTOCOL.md`
- `tasks/b2-int/REPORT-I3.md`

另新增本次日志、pending snapshot / draft、reset / integrity / 测试回执于 `tasks/b2-int/i3/`；不改旧 I1/I2 报告或原 c-acceptance 快照。

## 验证

所有后端测试使用 `tests.support.test_env` 隔离，唯一连接的数据库为独立测试库 `b2_i2_regression_test`，使用私有 schema 和 Redis；没有访问业务库 yxdp2_b2_accept / pharmacy_review。桥接创建模型入口被断言禁用；运行链测试仅替换模型响应，未调用真实模型。单测中的 passed 和 scope 均是内存/临时合成证明，不写生产验收 passed。

### 已完成的分组验证

1. 目录、验收、v2、C 工具、错误可见性 45 项通过（首轮），日志 `i3/catalog-errors-tests.log`。
2. 桥接、桥接 PG、F5、汇合一、汇合一 PG、I1 注册回归 69 项通过，日志 `i3/bridge-junction-tests.log`。新增 PG 用例对用药/检验两类完整稿都走真实 prepare → generate → 保存 owner：仅原文页 v2 pending 时准确返回带 blocking 的 422，五条齐全且 scope 匹配后 200，保存结果是 per_check_packet/v2、未发布、general_runs 仍为 0。
3. `cd frontend && npm run test:b2-bridge`：62 项通过，0 失败/跳过，日志 `i3/frontend-bridge-tests.log`。
4. `cd frontend && node node_modules/typescript/bin/tsc --noEmit --incremental false`：最终 exit 0，无类型错误，日志 `i3/frontend-typecheck.log`。

### 最终后端命令

连接串在报告中用 `I3_TEST_PG_DSN` 代替实参；该变量仅指向上述独立测试库，不回显凭据。

```sh
env PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/yxdp2-b2-i3-pycache \
  TEST_PG_DSN="$I3_TEST_PG_DSN" \
  TEST_ISOLATION_REPORT_DIR=tasks/b2-int/i3/final-isolation \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_runtime_capability_catalog \
  backend.tests.unit.test_runtime_capability_catalog_acceptance \
  backend.tests.unit.test_runtime_capability_catalog_packet_v2 \
  backend.tests.unit.test_b2_c_acceptance_tool \
  backend.tests.unit.test_b2_i3_error_visibility \
  backend.tests.unit.test_authoring_runtime_bridge \
  backend.tests.unit.test_authoring_runtime_bridge_pg \
  backend.tests.unit.test_authoring_bridge_f5 \
  backend.tests.unit.test_b2_junction1 \
  backend.tests.unit.test_b2_junction1_pg \
  backend.tests.unit.test_b2_integration_registry_pg -v
```

最终结果：114 项通过，0 失败/错误/跳过，用时 148.680 秒（`i3/final-backend-tests.log`）。覆盖目录合并/精确 hash/owner 漂移、旧新绑定单独通过与单独拒绝、scope 不匹配、角色及 runtime flag、pending / approved 5 条工具流程、旧四绑定 snapshot 拒绝、错误白名单及恶意正文/路径不泄漏、管理员原有生成行为。

### 工具与边界核验

```sh
python3 scripts/build_runtime_capability_catalog_policy.py --check
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  tasks/b2-runtime/offline/prepare_c_acceptance.py --register-pending \
  --output-dir tasks/b2-int/i3/c-acceptance
git diff --check
```

- C 工具输出：bindings=7、records=5、model_calls=0、approved=false、real_evidence_not_supplied（预期；离线 pending，不冒充真实验收）。
- index 差异核对：只替换 4 条已授权撤回记录，新增 1 条；旧原文页与其他 71 条记录不变。
- tasks/b2-accept/ 全部 152 个文件与开工快照逐字节 SHA 核对相同，文件集合也相同。
- 未运行停启脚本或 commit；HEAD/分支未变。8111、3111 监听仍在，未操作业务库或真实模型路由。本轮仅验证服务仍监听，没有验证运行进程已经加载本次磁盘修改；后续真实取证前需核对运行代码身份。
- 完整性结果见 `i3/final-integrity.json`，包括当前依赖文件与 snapshot 逐项 SHA 匹配、5 条 pending 与 snapshot 完全匹配；测试与隔离结果见 `i3/test-results.json`（禁止外网尝试 0，连接库集合仅为 b2_i2_regression_test）。

## 余项

Now：本次门禁、错误提示、样例状态和离线回归。
Later（已定后续，不需新决策）：Claude 基于最终 revision 重取 snapshot，管理员真实取证、代审回执一次登记 5 条，再做真实普通成员终验；本轮未做真实业务库或浏览器终验，不宣称 C 终验完成。
Not needed：绕门、删除原文声明、修改旧轨审批、增加审批服务、改模型/全局路由、重启隔离栈、改 tasks/b2-accept/、提交。

I3_READY
