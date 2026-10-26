# 病历能力界面接线实施报告

基线：`feat/record-skill-path`，`f622c76f6`。只修改当前工作区；用户原有未跟踪方案文件未改。未执行任何 Git 写操作、启动服务、远程连接或模型调用，未修改真实验收索引。第4项病历处理未动。

## 结果

- 模板选择的保存/试跑门禁统一读实时验收目录，保留“仅改常量不能转正”的测试；未验收时成员立即看到原因，功能关闭/账号权限使用不同说明。
- 创建页与能力详情页复用试跑核对组件；管理员查看事实与出处后可填说明并批准，成员等待并刷新状态，批准后发布可用。详情页原来没有独立发布入口，本次没有另造发布流程。
- 管理中心新增待核对列表及精确版本链接；只列有效且未批准的未发布病历试跑，后端复用 readiness。批准与审计规则没变。
- 全部14个 `encounter_trial_*` 失败原因使用后端中文映射；删除前端失效内联表。
- 单份发布事务内生成幂等的固定批量草稿，复用 `build_batch_candidate` 和现有流程 apply；创建页展示并恢复链接，管理员继续用现有试跑与只读编辑器。
- 修正固定批量证明归属冲突：语义识别出的固定图接受当前有效管理员的完整试跑；普通流程仍要求所有者，原图/依赖/模型/输入哈希等证明保持不变。
- 未编辑的身份候选保留原字面值，避免去空白造成误判；真实编辑仍要求依据。零项/整理失败的清单可明确核对原文，生成按钮旁提示先勾选。病历能力后端不推荐 chat，运行页也防止显示错误入口提示。

## 验证

后端在工作区根目录运行，使用临时 mock-only runner：阻止网络，跳过会启动 Redis/初始化 PG 的 `test_env` bootstrap，不读取本地配置；只执行下面选定的纯单测/模拟接口和契约测试。不是完整数据库验收。runner 对失败只输出异常类别和文件/行号，不打印断言操作数。

```sh
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/recordpath-pycache backend/.venv/bin/python /tmp/recordpath_unit.py \
  tests.unit.test_record_skill_path \
  tests.unit.test_patient_record_templates \
  tests.unit.test_runtime_capability_catalog_acceptance \
  tests.unit.test_workflow_v2_publish_proof \
  tests.unit.test_authoring_form_describe \
  tests.unit.test_skill_normalizer_publish_readiness \
  tests.unit.test_authoring_batch_wiring.BatchWiringContract \
  tests.unit.test_general_authoring_material_templates.ConversationalFake
```

实际最终结果：109通过，0失败，0错误，0跳过。日志 `/tmp/recordpath-backend-final.log`。新增测试已登记 `scripts/acceptance/offline_manifest.json` 的“病历能力创建批准与固定批量发布”组。

前端在 `frontend` 目录运行，与新增 `test:record-skill-path` 脚本的文件清单一致，额外使用临时简洁 reporter，失败时不打印操作数：

```sh
node --import tsx --test --test-reporter=/tmp/recordpath_reporter.cjs \
  src/components/skills/EncounterTrialReview.dom.test.tsx \
  src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx \
  src/components/patient-records/PatientRecordUploadPage.dom.test.tsx \
  src/lib/patient-records.test.ts \
  src/components/skills/SkillDetailPage.dom.test.tsx \
  src/components/skill-run/PatientRecordRun.dom.test.tsx
./node_modules/.bin/tsc --noEmit --incremental false
```

实际结果：179通过，0失败，0跳过；类型检查0诊断。`git diff --check` 通过，修改的 Python 文件语法检查通过。

过程中的失败及边界：

- 改动前的成员拥有固定批量、管理员试跑复现：2项中1通过、1错误，错误来自发布证明拒绝；修正后通过。
- 扩展后端测试曾有106通过、0断言失败、3错误：2个新增 API 测试缺少测试身份必填字段，已补齐并纳入最终109项通过；另1个 `CreationPG.setUpClass` 因未配置测试数据库初始化失败，真实 PG 用例未执行。本次没有启动服务来绕过限制。
- 前端旧测试仍断言表格整理失败不显示勾选框，且期待已删除的前端错误码表文案；已按新行为更新并纳入最终179项通过。
- 后续最终检查的更新记录见文末。

## 尚未完成与刻意没做

- **NOT READY（真实验收）**：目录两个模板及批量输入仍 pending，成员尚未真实开放。未伪造 real_data/passed、审批人或结果 hash。成员完整链路还要求实际声明材料块及各输入绑定验收通过，不只两个模板。
- 真实病历、真实 PG、浏览器、多账号与2份病历批量验收留给 Claude 本机完成。未验证模型实际返回，不把模拟报告当成业务质量证明。
- 自动分栏历史根因仍未确定：已确认提示对应 `quote_unlocated` 的服务端路径，并验证给定片段的精确摘录可定位、改写摘录不可定位；工作区没有走查日志，缺少完整原文及当次两次模型响应，不能断言模型改写就是历史根因。未改提示词、匹配器或增加业务兜底。
- 身份空白差异是可复现代码根因；缺少历史候选响应，不能声称该走查必定由空白触发。
- 自动批量沿用内容发布边界：带 `content_release` metadata 的版本不在本地发布钩子合成草稿，避免改写运输包；本次没有扩展跨环境发布。
- 旧对话 batch 分支仍有会话 API 调用方，所以保留，理由及退场条件已记入退场清单。
- 没有做批准门槛放宽、成员自批、手工批量编辑、业务关键词路由、服务启动或部署。

真实取证步骤、指纹算法、常量/保存/试跑所有读取点及管理员入口选择理由见 `tasks/platform-capability/acceptance/record-skill-path.acceptance.md`。

## 文件清单（每个一句）
- `backend/app/api/v1/skills.py`：接入共享 readiness、管理员待核对列表、中文批准错误及发布后的批量草稿链接。
- `backend/app/services/authoring_form_compile_service.py`：保留表单 issue 码并携带实际平台缺口说明。
- `backend/app/services/authoring_record_batch_service.py`：新增发布后幂等生成固定病历批量草稿的服务。
- `backend/app/services/general_workflow_v2_service.py`：固定病历批量流程接受有效管理员试跑证明，其余流程规则不变。
- `backend/app/services/material_blocks/templates.py`：模板保存和试跑授权统一读取实时验收目录。
- `backend/app/services/patient_record_publish_service.py`：增加共享核对状态投影及待批准列表，复用原判定。
- `backend/app/services/skill_brief.py`：按模板验收、功能配置、运行权限区分成员不可用原因。
- `backend/app/services/skill_normalizer/publish_gate_readiness_map.yml`：补齐全部14个病历试跑发布和批准原因的中文说明。
- `backend/app/services/skill_service.py`：病历输入不推荐对话入口，并接入发布后批量生成钩子。
- `backend/tests/unit/test_authoring_form_describe.py`：验证走查片段的原文摘录与改写摘录定位行为。
- `backend/tests/unit/test_record_skill_path.py`：新增固定批量证明、幂等生成、批准接口权限、状态投影及取证脚本测试。
- `backend/tests/unit/test_runtime_capability_catalog_acceptance.py`：验证验收通过同步开放保存，仍禁止仅修改常量转正。
- `frontend/package.json`：登记病历能力界面回归测试脚本。
- `frontend/src/app/(admin)/platform-config/page.tsx`：在管理中心挂载待核对的病历能力试跑列表。
- `frontend/src/components/patient-records/PatientRecordUploadPage.dom.test.tsx`：覆盖两个自动选中的候选未修改即可确认及真实修改仍需依据。
- `frontend/src/components/skill-run/PatientRecordRun.dom.test.tsx`：覆盖后端残留 chat 偏好时病历运行页也不显示错误提示。
- `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx`：病历输入屏蔽对话优先提示。
- `frontend/src/components/skill-studio/authoring-v3/ChecksReview.tsx`：非空状态的零项或失败清单仍展示原文核对勾选框。
- `frontend/src/components/skill-studio/authoring-v3/ExternalOperationSource.tsx`：选择病历处理时立即显示目录返回的不可用原因。
- `frontend/src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx`：更新旧断言并覆盖核对批准、发布批量链接及生成前提示。
- `frontend/src/components/skill-studio/authoring-v3/FormPage.tsx`：显示真实后端原因及生成前勾选提示。
- `frontend/src/components/skill-studio/authoring-v3/PublishControls.tsx`：发布回调传递批量链接并提示管理员后续试跑发布。
- `frontend/src/components/skill-studio/authoring-v3/TrialCompare.tsx`：接入试跑核对、批准后解锁发布及批量链接恢复，删除失效文案表。
- `frontend/src/components/skills/EncounterTrialReview.dom.test.tsx`：验证管理员批准、成员等待刷新、失效说明、结果不可读及队列链接。
- `frontend/src/components/skills/EncounterTrialReview.tsx`：新增共用病历试跑核对与批准组件。
- `frontend/src/components/skills/PendingEncounterTrials.tsx`：新增管理员待核对列表及精确版本入口。
- `frontend/src/components/skills/SkillDetailPage.tsx`：病历版本详情显示完整试跑核对区并尊重只读模式。
- `frontend/src/lib/api.ts`：添加病历核对、批准、待核对列表和批量发布响应类型。
- `frontend/src/lib/patient-records.test.ts`：覆盖身份候选字面值保留及真实修改判定。
- `frontend/src/lib/patient-records.ts`：未编辑时保留候选原值，消除 trim 造成的修改误判。
- `scripts/acceptance/offline_manifest.json`：登记病历能力离线回归组。
- `scripts/acceptance/snapshot_record_acceptance.py`：提供不连服务、不执行模型、不写验收记录的元数据取证命令。
- `tasks/platform-capability/acceptance/catalog-verify.protocol.md`：更新已统一的模板选择判定并链接真实验收步骤。
- `tasks/platform-capability/acceptance/record-skill-path.acceptance.md`：记录验收操作、全部读取点和仍待本机核实的证据。
- `tasks/skill-framework-v2/retire-inventory-2026-10-16.md`：追加本次删除内容、保留理由和退场条件。
- `tasks/skill-framework-v2/record-skill-path-implementation-2026-10-20.md`：汇总实施范围、实际测试结果、文件说明及未决事项。

## 最终检查补记

只读模式禁用批准、创建页必须已有可核对的成功报告两处收口后，重跑同一前端命令仍为179通过、0失败、0跳过；类型检查仍0诊断。最终 `git diff --check` 通过，HEAD 与本地 `origin/main` 均为 `f622c76f6`。
