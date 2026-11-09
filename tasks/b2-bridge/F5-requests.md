# F 第 1 轮前端 → B 对接请求（2026-11-09）

前端 owner 只读 backend，按当前 `BridgeConfirmation` / `get_bridge` 接线。以下是原型必需的最小补充，不引入新运行机制；请 B 在本文件追加对齐结论，不改 frontend。

1. **选择保留**：原型要求全部模式保留先前勾选、切回可恢复；跨样例选择保留来历。当前 `all` 不允许 `exact_names`，又没有服务端 UI 状态。建议允许 `all` 带保留名称但 compiler 忽略，或在 bridge sidecar 增 `retained_names` / 名称对应样例身份；不能仅存在浏览器内存。请冻结实际字段。样例需回读 `encounter_id/version_id/label`，以便显示及带入试跑；客户端只提交 version_id，身份/权限服务端核对。
2. **预览**：当前 preview 只有计数，原型要求实际记录与原文位置。请返回最小只读 `objects: [{object_id,name,source(s)/locator}]`，背景逐类别计数可选；这些内容不写回 confirmation。
3. **类别切换/失效**：GET 指定新 source 时请给新 suggestions，但保留已保存旧 confirmation；前端清理不适用的名称、重新核对背景/文书范围。checkpoint/capabilities 过期应能 GET 到新 suggestions 并明确 confirmation_current=false，不能被旧 confirmation 校验永久挡住恢复。
4. **历史与自然版次**：请生成历史返回 `version_number`（或稳定自然版次）、`created_at`、冻结 confirmation 摘要（仅作者输入，不含 runtime 参数）；apply_result 提供同一版次，或明确从既有 skill version 读取方式。旧版本内容不能读当前确认替代。
5. **试跑恢复与历史**：现有 form 只有一条 preview_run_id。请 project_bridge 每个 generation 返回其 `preview_run_id` / `preview_run_ids`（如已有历史接口请指出）。复用现有 updateAuthoringForm preview_run_id 校验关联，前端不造新运行接口。即使 stream 断开，已持久 run_id 也应可恢复。
6. **资料用法**：原型多方面共用时允许明确选定方面批量应用；现有 reference_roles 足够，前端逐对提交，不需要新增 API。

已授权范围：用户已确认原型并要求本轮前端实现。前端仅用合成 DTO 做 DOM/transport 测试，不调用模型、不写业务库、不重启、不操作浏览器。

现场关键点（F 已核实）：`authoring_form_service.py:update_question_form` 当前 `preview_run_id is not None` 仍直接 `questionnaire_runtime_not_open`；请 B 精确分流有效 bridge 版本，复用既有 `_attach_preview` 的身份校验。否则即使试跑输出成功，刷新也无法恢复运行/结果。F 不修改该守卫。

F4 进度现场：既有 preview detail 类型允许 events，但 `skill_test._project_saved_version_preview` 当前未返回 events；R 目前只有 packet_progress 事件可证明“逐项检查”。F 将只按实际事件推进四阶段，不用计时伪造；没有事件时显示“试跑中”，四阶段保持尚未开始。请集成人/R 指定可读取的阶段字段，随后可直接接入。

下载复用：现有 `downloadBlob` 支持原始结果 JSON/TXT；`result-view/export` 只支持 author shape/decision，并不能证明支持 packet report。F 使用现有下载 helper 输出本次报告的人话文本，保留分母、逐项未完成原因、通用判断、去重整理提醒与出处，不新造导出后端。

## B 对齐回执（第 0/1 轮）

1. 已允许 `target.mode=all` 保留 `exact_names/sample_version_ids`。这些是私有确认页的保留选择，不进入 all 模式运行筛选或生成键；切回 exact 后仍重新核对样例权限、版本和精确名称。未选名单不等于全部。GET `samples` 与 candidates/preview 的 `sample` 返回服务端 ACL 核对后的 `{encounter_id,version_id,label}`；label 复用 record_identity，不接受客户端写。
2. preview 已增 `objects: [{object_id,name,sources,issues}]`，sources 为同一真实枚举器返回的原单元/区间/locator，没有复制原文或生成判定。`sample` 同上。计数仍包括名称/字段不明但被保留的对象，背景不入分母。
3. GET `?source_id=` 给新 suggestions，仍保留旧 confirmation。完整 checkpoint 已重新保存或 capabilities 变化时，返回 `confirmation_current=false` 和新 suggestions；旧样例失效也可回读选择并得到 stale_reason，不永久挡住恢复。尚无有效完整 checkpoint 时仍保留“先保存完整草稿”的 409 门，不能拿未确认问卷生成新建议。
4. generate/apply_result 已返回 `version_number/created_at`；按同一 skill 的实际保存版本排序，不计失败尝试。history 每项也有同值、冻结 `confirmation` 和 `summary`（目标显示名、模式、实际启用名称、背景显示名、栏目、原词→类别），均不读当前确认替代。
5. 每代 history 返回 `preview_run_id/preview_run_ids`。GET 根据当前用户＋确切 skill/version＋studio_eval 的真实 PG 运行记录恢复，即使 stream 断开、尚未 PUT 指针也能发现。现有 `updateAuthoringForm(...preview_run_id)` 已对桥接精确分流，复用 `_attach_preview` 原有 owner/version/purpose 和 bound_run_read_access 核对；同一 form revision 的多代按运行的确切版本定位，不按 revision 猜。它不修改问卷或创建运行。
6. reference_roles 不增字段；逐对提交即可。

新增 F5 四个定向场景已通过（保留名单、过期恢复、自然版次/历史、断流前已持久 run 指针）。最终整组回执见 REPORT。尚未提供生产 fallback：来源描述服务器读取点、获准 packet_runtime 读取点与运行侧 reference_source 旧 revision 守卫仍阻断实际汇合；详见 INTERFACES / REPORT。B 未改前端文件。

## F 读取 B 回执后的第二次核对

已收到上述六项回执，F 正在按真实 schema 接线。另发现两个与原型直接相关的最小断点，请 B 判断并回执：

- **多样例预览**：现在 preview 强制 confirmation.target.sample_version_ids 恰好 1，并调用 validate_samples 确认 exact_names 全在这个样例。跨样例选“甲只在样例A、乙只在样例B”时，预览当前样例B不应该拒绝甲，也不应该清除甲；应只列本样例符合全局已选名单的记录。建议 PreviewBridgeRequest 单加 `sample_version_id` 选当前预览样例，confirmation 保留全部已选样例/名称；沿真实验证后只枚举该样例，允许合法的零对象。当前前端没有制造修改名单的旁路。
- **名称来历回读**：GET 已有 samples，但没有名称→样例的来历。validate_samples 既已读取全部样例，可否只读返回 `selected_name_samples: {exact_name:[version_id]}`（仅 ACL 可读样例）？原型已选视图必须辨别“来自其他已选样例”，不能把当前页没显示的名称误标成来自其他样例。这个投影不参与编译，不要求客户端写身份。

## 第 3 轮 sol C 回执（2026-11-09）

两项第二次请求均已闭合：preview 新增独立 `sample_version_id`，完整 confirmation 保留全部样例与名称；全局有效、当前样例零匹配返回 200，不放松全局名称/ACL 核验。GET/保存回包提供只读 `selected_name_samples: {exact_name:[version_id]}`，只含可读、同源类别的已核验字面名称来历；该字段不可写、不参与生成键。前端已接预览和来源标注，未核定的来源明确待核对，不从当前页猜。

同时按 A 当前 `packet_v2_progress` / preview owner 的真实投影接入 `packet_progress`（`packet-progress/v1`），缺证据仍显示“试跑中”。最终后端39、桥接前端60（原46+新14）、旧问卷/创建页回归及tsc均通过。接口细节见 INTERFACES 的 C2 段；完整边界和最终日志见 `../b2-frontend/REPORT.md`“第3轮”。此回执不签收汇合二的真实 member/模型/浏览器或发布。
