# 文档整理与审核工作台：最小实施计划

## 目标与完成条件

把已确认的“目标队列 + 候选/原文证据并排 + 清晰审核/发布状态”落入现有文档工作台，解决以下已复现问题：

1. 已选择且可追溯的候选没有“批量保留”入口；
2. 一个目标进入 `review_pending` 后，用户不能再创建下一个目标；
3. “当前整理结果”在未发布时从普通导航中消失，发布按钮的禁用原因也不够明确。

完成条件：同一文档可保留多个**待审核**目标，且一次只能有一个尚未完成的执行/恢复目标；用户可从目标队列切换审核对象或丢弃过期目标；所有安全条件满足时可批量保留；“当前整理结果”始终可进入并在未发布时展示明确空状态；已通过的既有发布、证据和原文问答边界不变。

## 已核实的因果链

- `DocumentContentReview.tsx` 已有 `batchAcceptProblem()`、批量确认弹窗和 `applyDecision(..., "accept", "batch")`，但 `batch-review-bar` 只渲染“稍后处理 / 不采用”；DOM 测试还显式断言不显示“保留”。
- `document_targeted_derivation_service.py` 的 `TARGETED_NON_TERMINAL` 包含 `review_pending`；`create_targeted_derivation()` 因 `_active_targeted_draft()` 返回它而抛出 `targeted_draft_already_active`。该集合同时还是状态写入白名单，不能直接删掉 `review_pending`。
- `document_distillation_publish_service.py` 把 `active_targeted_draft()` 当成被发布运行的身份校验。若 `review_pending` 不再是执行中的活动草稿，必须把这个校验改为针对请求的 `derivation_run_id` 读取并核验；否则允许新目标会反过来让旧目标无法发布。
- 发布服务已经在一个数据库事务内锁定文档与当前版本，且以 `expected_current_version_id`、来源三元组和 `activate_version(... expected_current_version_id=current_id)` 防止两个目标同时成为当前版本；同一 `run_id` 的已注册分支也有防漂移校验。因此本次不能绕过这些锁或把目标创建时的基线替换成发布时的当前版本。
- `discard` 端点目前也要求 `expected_current_version_id` 等于当前版本；这会让“因另一目标已发布而过期”的待审核目标无法退出队列。丢弃只写所属目标 manifest，不改当前版本，因此该并发条件不应成为丢弃的前置条件。
- `save_human_content_decisions()` 在 `run_lock` 内先完成本批条目校验、后单次原子写文件；但请求没有携带“当前审核决定快照”版本，两个审核者仍可依次覆盖同一条决定。
- `getVisibleDocumentWorkbenchTabs()` 仅在 `hasCurrentVersion` 时加入 `derived`；但 `CurrentDerivedDocumentView` 已能安全渲染“尚未发布整理结果”的空状态。
- 现有工作区 API 已返回全部 `runs`，其中含 `objective_text`、`targeted_status`、候选/已决计数和 `review_ready`。不需要新增列表 API 或数据库表。

## 冻结的产品与安全决策

1. **并存边界：**保留 `TARGETED_NON_TERMINAL` 作为完整状态写入白名单；新增仅供创建门禁使用的 `TARGETED_EXECUTION_BLOCKING = {prepared, running, partially_failed, source_stale}`。此门禁是**文档级**的：任一执行/恢复目标存在即阻止再次创建；`review_pending` 不再阻止，因此可以与下一个目标共存。相同目标文本/范围不做隐式去重或复用，每次创建都是独立审核记录，用户可明确丢弃不需要的记录。
2. **发布边界：**“多个待审核目标”不等于多版本并发发布。一次发布只针对 URL 所选 `run_id`，按该运行的 manifest 校验运行种类、文档归属和 `review_pending` 状态，并继续执行现有文档锁、当前版本比较、原文来源、范围、表格、审核决定和证据校验；当前版本仍只有一个。不得移除已有的数据库锁、`operation_id` 或已注册运行的防漂移分支；重复点击最多得到已应用/冲突结果，不能产生第二个版本。
3. **版本代差边界：**目标创建时记录的 `expected_current_version_id` 是该目标的发布基线，也是其父版本；发布请求必须带回这个值，若事务锁定的 `current_id` 已被 A 改变，B 必须以 `current_version_conflict` 失败关闭，不能把 B 静默挂到 A 后面，也不能静默 rebase/重跑。队列将 B 标示为“当前整理结果已变化，需重新整理”，允许丢弃后重新创建；来源 `run_id/parse_run_id/document_ir_hash` 不一致仍失败关闭。
4. **审核并发与批量保留边界：**仅全部具有原文依据、且不引用未确认表格的已选条目可以批量保留；保留前保留现有“已逐条核对”确认。前端资格判断只作防呆；保存请求还必须带审核决定快照哈希，服务在同一 `run_lock` 内先比对快照、再逐条校验、最后单次原子写入。快照过期或一批中任何一条不合法时，拒绝整批并保持旧决定文件不变。
5. **原文/整理边界：**原文切片与原文问答不改动；未发布整理结果只显示为空状态，不能进入问答或与原文切片混淆。
6. **非目标：**不增加多版本历史、并行 worker 队列、通用任务调度、模型路由改造、检索策略改变或移动端重设计。

## 实施步骤

### 1. 分离“执行阻塞草稿”与“可发布目标”

涉及：

- `backend/app/services/document_targeted_derivation_service.py`
- `backend/app/services/document_distillation_publish_service.py`
- `backend/app/services/document_distillation_workspace_service.py`
- `backend/app/api/v1/document_distillation.py`
- `frontend/src/lib/api.ts`
- `backend/tests/unit/test_document_targeted_derivation_service.py`
- `backend/tests/unit/test_document_targeted_publish_gate.py`

改动：

- 新增 `TARGETED_EXECUTION_BLOCKING`，仅让 `_active_targeted_draft()` 的创建门禁使用它；`TARGETED_NON_TERMINAL` 及 `set_targeted_status()` 的合法状态全集保持不变。
- 增加/复用一个按 `document_id + run_id` 读取 manifest 的显式路径，供发布门禁使用。它必须校验 `run_kind == targeted_derivation`、治理文档 ID 匹配和 `targeted_status == review_pending`；发布门禁不得再以“当前活动草稿恰好等于本次 run”为前提，也不得依赖工作台目录的遍历顺序。
- 保持发布函数原有的文档行锁、当前版本 CAS、来源三元组校验、`operation_id` 和已注册运行幂等/防漂移路径。目标 A 发布后，目标 B 带其创建时基线请求发布必须得到 `current_version_conflict`、不创建版本；前端据此将 B 作为过期目标处理，而不是把父版本替为 A。
- 在 `_read_run()` 和 `DocumentWorkspaceRun` 显式投影 manifest 的 `expected_current_version_id`，使 URL 所选目标能够把**自身创建时**的发布基线传给发布 API；不从页面当前 `detail.current_version_id` 临时替换它。
- 丢弃改为只校验 `run_id` 的运行种类与文档归属并在 `run_lock` 内写 `discarded`，不要求当前版本仍等于创建基线；它不触及数据库当前版本。这样过期目标有明确退出路径。
- 覆盖：`review_pending` 后允许第二个创建而状态写入仍接受 `review_pending`；`prepared/running/partially_failed/source_stale` 仍拒绝；两个待审核目标并存时，指定目标可发布、另一个不能被误发布；A 已发布时 B 以旧基线发布失败且不产生第二版本、B 可以丢弃；错误文档、取消/丢弃目标或来源漂移仍失败关闭；重试同一发布请求不会产生第二版本。

### 2. 让 URL 选择一个明确的审核目标，并展示队列

涉及：

- `frontend/src/app/(admin)/document-distillation/documents/[documentId]/page.tsx`
- 需要时新增一个只负责呈现的 `frontend/src/components/document-distillation/DocumentTargetQueue.tsx`
- `frontend/src/lib/document-distillation-workbench.ts`
- `frontend/src/components/document-distillation/DocumentSourceWorkspace.dom.test.tsx`

改动：

- 从 `detail.runs` 派生全部目标整理运行；`run` 查询参数只在它标识一个 `review_pending` 目标时才选择该目标，缺失、非目标或终态/过期目标时退回最近可审核目标并用 `router.replace` 清除失效选择。该 `reviewTargetRun` 独立于工作台的 `activeRun`；执行中的目标只显示进度，不能被误当成可审核目标。
- 将“真正运行中的目标”与“当前被查看/审核的目标”分开：仅前者触发轮询和进度横幅，后者决定候选数、审核操作和发布动作。
- 在审核页顶部以现有紧凑控件样式显示目标队列：目标文本、状态、`已审核/总数`，可切换，并提供“新建目标整理”。`review_pending` 目标存在时仍显示新建入口；执行阻塞目标存在时按服务端规则禁用/解释。若当前版本与某待审核目标创建基线不同，队列显示过期解释，只允许“丢弃并重新整理”，不允许审核/发布该目标。
- `openTab()`、队列切换与审核/发布回调都携带同一个 `reviewTargetRun.run_id`，不得用 `activeRun` 覆盖 URL 的审核对象。
- 普通标签固定为 `原文 / 待审核整理 / 当前整理结果 / 问题反馈`。`当前整理结果` 始终可见；先以 API 回归测试确认 `current_version=null` 返回 200 后，再复用 `CurrentDerivedDocumentView` 的空状态。只有没有任何可审核目标时，`待审核整理` 不成为可进入的死页。
- 使用既有深色侧栏、紧凑字体、低圆角、表格行密度和现有按钮变体；不引入新的全局设计系统。

### 3. 将审核区改为候选列表与证据检查器并排

涉及：

- `frontend/src/components/document-distillation/DocumentContentReview.tsx`
- `frontend/src/components/document-distillation/DocumentDistillationProductUx.dom.test.tsx`
- `backend/app/services/document_distillation_pipeline.py`
- `backend/app/api/v1/document_distillation.py`
- `frontend/src/lib/api.ts`

改动：

- 保留现有过滤、分组、单条保留/编辑/稍后处理/不采用、撤销和证据加载 API；把展开的证据详情移动为桌面端右侧检查器，窄屏按顺序回落，不复制或改变证据内容。
- 候选行点击选择检查对象，右侧始终显示该条的陈述、适用条件、原文摘录、页码、表头路径及“查看表格原文”入口。
- `batch-review-bar` 增加“批量保留已选 N 条”，与单条“保留”一致。调用已有 `batchAcceptProblem()` 和确认流程；安全时写 `accept + pdf_spot_check_passed`，不安全时禁用/解释。
- `HumanContentDecisionsRequest` 新增必填 `expected_decisions_hash`；审核条目读取与保存响应都返回当前审核决定快照哈希。`save_human_content_decisions()` 在同一 `run_lock` 内比对该哈希后才构建新决定。为它添加一批含非法条目及一个过期快照的回归：两种失败都不写文件、不覆盖另一审核者的决定。
- 底部状态明确显示 `已审核 N/M`、待处理数和发布阻断原因。按钮文案改为“发布当前整理结果”，禁用时仍保留具体原因；可发布时保留现有预览、二次确认和发布 API。

### 4. 验证

后端：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_targeted_derivation_service \
  backend.tests.unit.test_document_targeted_publish_gate \
  backend.tests.unit.test_document_distillation_api \
  backend.tests.unit.test_document_distillation_pipeline \
  backend.tests.unit.test_document_distillation_document_first_services -v
```

前端：

```bash
cd frontend
npx tsx src/components/document-distillation/DocumentDistillationProductUx.dom.test.tsx
npx tsx src/components/document-distillation/DocumentSourceWorkspace.dom.test.tsx
npm run build
```

最后以本地页面验证：创建目标 A，待其进入审核；创建目标 B；切回 A 完成合格审核并发布；确认 B 仍在队列且 URL 不漂移、当前整理结果只显示 A、原文问答不受影响；B 再发布被明确拒绝为基线冲突，随后可丢弃并按 A 重新创建。

## 可交付物与停止条件

- 只交付上述后端门禁、页面/审核组件和对应测试。
- Claude 先对计划做只读审查；所有 P0/P1 关闭后才开发。
- Claude 开发后，Codex 依据本计划重新核对 diff、测试和本地页面。若出现 P0/P1，继续闭环；无 P0/P1 且验收命令通过即停止。提交、推送和合并不在本次授权内。
