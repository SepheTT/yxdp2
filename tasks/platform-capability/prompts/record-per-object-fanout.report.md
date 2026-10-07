# 病历逐药独立调用实施报告

状态：**READY**（离线实施与验收完成；真实 s1/s4 复跑待 Claude）。日期：2026-10-08。

工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-fanout`；分支 `feat/record-per-object-fanout`；HEAD / 基线均为 `3d9aaa6bc2f5c2e2cf4f242ce32ca02498ac288f`。
本次用户明确授权实施，已满足 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 的确认门；本次要求的默认并发 3 覆盖旧方案的并发 1。未创建/发布 skill 版本，未改业务库、已发布版本或模型策略；未调用真实模型、重启服务、commit/push，未读取或打印 `.env`。

## 目标与依据

目标：宿主冻结一次就诊的药品 entry_id 清单，每个对象独立执行同一 skill 精确版本，单对象一次交全部检查项，宿主确定性汇总为 `check_items/v1`。
完成条件：独立上下文、失败隔离、N×C 固定分母、实际发送与依据角色、独立预算及恢复封存均通过合成回归；平台离线验收全过，根目录全量零失败/错误，结束删除两个测试库。
硬判是身份、交付区间、依据角色、覆盖、权限及封存；OCR、临床适用性与药学结论仍待药师审核。

业务库每次连接第一条语句均为 `SET default_transaction_read_only=on`，只执行 SELECT。现场核对：

| 已有运行 | 模型提交 / 分母 | 已核对依据 | 停止原因 |
|---|---:|---:|---|
| s1 `f7765c3a-dbd8-40b3-aa37-976997bbb7de` | 0 / 84 | 0 | input_cap |
| s4 `c161498e-3cdf-4aa1-b204-829dcfe56d35` | 28 / 32 | 0 | cumulative_input_cap |

同一 skill `2b37e769-dfcf-42e3-8e2c-32dddb510e1c`、版本 `12386343-7409-4987-8f2a-68ae6bec43d2` 现场为 deep_agent/tool_runtime_v1，四项是品种、疗程、首剂时机、儿童剂量。三份 enabled/reference 绑定（指导原则2015、儿童腹部手术共识2022、儿童高风险手术共识2022）均 parse/index success。
这些运行证明长对话未完成；本次离线结果不证明 s1/s4 临床问题已经消失。

## 接线与边界

- 新输入合同：`skill_config.record_reading_contract = bound_document_items_per_object_v1`。旧 marker 路径和默认值不变。报告继续使用原 `check_items/v1` / `bound_document_items_v1` 格式，增加 `execution_mode=record_per_object/v1`。
- `record_per_object_fanout.py` 复用 workflow_v2 的 `workflow_item_dispatch.dispatch_items`、iteration store、advisory lock 与 attempt CAS；新增药品适配，未新增线程池实现、服务或队列。默认并发 3，最多 50 对象，超限明确拒绝；同名不同 entry_id 不合并。
- 父级只完整枚举一次并冻结对象、就诊 generation/parse/structure/terminology、检查项及版本内容 hash。子运行复制宿主输入、精确版本、绑定范围与就诊封印；范围从 host ledger 读取，模型/用户参数不能指定单药范围。
- 每个 child 只枚举其目标对象，初始消息交付该对象实际物理原文，沿原读节 owner continuation 读完；有可靠物理行偏移时保留表头与目标行，无可靠偏移时保守交付完整物理单元。新合同由同一缓存导航 owner 补齐全部 occurrence/field_sources 定位，保留行号、字符区间，解除旧导航 8 定位展示上限；按 groups 读取同组溶媒/配伍行。禁止将导航 fields 拼成原文。
- 病历上下文保守交付结构 owner 认可的完整非医嘱章节（包含给药/用药执行记录），覆盖基本资料、诊断、病程、手术等；结构不可靠时交付物理页。其他医嘱及并用药仍可沿原工具补读。未新造模型摘要或临床知识图谱。超出单对象初始输入预算明确失败，不静默截断上下文。
- 子运行使用原绑定资料检索/读节、实际发送窗口、append_table_rows、读交门及仅提交收尾。每对象全部检查项共用一次独立 skill 对话，HTTP model attempts 可大于 1。规范性结论按 check 声明要求对象原文 + 规范原文；不适用/范围外仍须目标对象原文。临床上下文或兄弟行不能顶替目标行依据。
- 父级只收养签名 result_submission，并核验子运行归属、输入、精确版本、单对象分母与父快照。依据仍指向 child 的 origin_run_id；恢复其签名 delivery/receipt 后复验当前权限/内容，不重做临床文字匹配、不在父 registry 重铸引用。最终封存前再次核验全部已收养依据、就诊权限及版本内容。
- 普通单药失败保留具体 gap，其他对象继续；身份/权限/版本错误停止派发。超时请求取消并释放调度槽位，保留真实 queued/running child，不伪造终态。成功对象复用，失败对象新 attempt；原对象时钟和历史 HTTP 审计预算不重置。父级全局时钟上限为 N×单对象时限，保留最初启动时间；保留 provider_quota_exhausted 分类，额度耗尽及显式 rate_limit 错误暂停新准入。
- 现有 `POST /api/v1/skill-runs/{parent_run_id}/continue` 已识别新合同，使用原宿主队列继续；只重试失败对象，成功对象不重跑，仍活着的 child 不重复启动，身份失败要求新建运行。
- 完成指标分开保存：`object_execution.called_objects` 按所有 attempt 的 child.started_at 统计实际已启动对象，queued 未认领不计数，已启动后的新重试不会抹掉原计数；`completion.model_submitted_pairs` 是模型提交项数；`resolved_pairs` 是依据核对成功项数。`addressed_pairs` 包含宿主补缺，不能冒充完成；全报告始终 pending_pharmacist_review。
- 原逐项报告、批次投影、Excel 导出与统一结果出口复用。父级生成现有 Excel 产物。发布门继续要求精确版本/输入封存和真实模型证明：新合同验证每个对象 child 的真实调用审计，不能用无模型的父级或合成测试作试跑证明。

## 新版本启用与真实复跑交接

本次未部署或重启；常驻后端不会自动加载此 worktree 的代码。Claude 后续按其授权将该代码接入测试运行环境后：

1. 为上述同一 skill 新建测试版本，复制原临床方法、tool_runtime_v1、病历输入、material_plan、资料绑定和四项 output_schema.result_contract；只将新版本的配置改为：
   ```json
   {"record_reading_contract": "bound_document_items_per_object_v1"}
   ```
   此片段是 skill_config 的增量，不能替换整个 skill_config。四项的 assessed_basis_roles 保持 `["object_original","reference_original"]`，scope_basis_roles 保持 `["object_original"]`。无需另建 workflow wrapper 或新增 provider 配置。
2. 确认新版本 runtime_status=ready 后，沿现有保存版本试跑入口分别运行 s1/s4。模型路由保持原病历运行 owner；遵守禁用模型/provider 规则。
3. 记录父 run ID、每对象 child ID/attempt、已启动对象数、模型提交项数、已核对项数、缺口、全部 child HTTP attempts/输入输出 tokens/墙钟。目标分母 s1=84、s4=32；不能把宿主补缺计入模型提交。
4. 针对 s4 人工复核切口类别、29kg 体重、疗程规范原文与首剂时机。逐药调度只保证执行机会和依据边界，不证明药学结论正确；完成真实试跑后才走原事实校核/发布门。

## 验证

新增 `backend/tests/unit/test_record_per_object_fanout.py`：27 项，已登记 `scripts/acceptance/offline_manifest.json`。覆盖独立子上下文/同版本、完整宿主定位、目标物理行/字符区间、同药歧义拒绝、上下文/兄弟行拒绝、依据角色、3×4 分母、普通失败隔离、身份失败、输入/结果篡改、成功重建、失败重试历史、独立预算、过期恢复、取消、超时保留活 child、原 worker 的 continue、版本漂移、真实试跑门、实际启动计数/重试保留、中文额度错误保留分类/停止新准入与 50 对象上限。

最终平台验收：**724 项，失败 0、错误 0、跳过 0，123.402 秒，exit 0**。日志 `/tmp/fanout-acceptance-final.log`。
最终根目录全量：**13,457 项，失败 0、错误 0，跳过 114，627.525 秒，exit 0**。114 项为仓库既有条件性跳过（例如 PG integration 开关与已退役 Python Default Agent 路径）；新增 27 项全部执行。日志 `/tmp/fanout-full-final.log`。

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/fanout_acc_test PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python bash scripts/acceptance/run_platform_acceptance.sh

PYTHONPYCACHEPREFIX=/tmp/pycache TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/fanout_full_test PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-fanout/backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py' -v
```

最终运行期间未修改生产代码或测试文件。20 个实施/验证文件的 SHA256 清单在 `/tmp/fanout-final-source-hashes.json`，清单 SHA256 `26d5403a4c27160444119b150a408326d87bf0025775e85706f00155518e4d9b`；结束复验无漂移。`git diff --check` 无错误。
测试库清理：全量结束后，经 postgres 维护库逐一确认两库 active_connections=0，已执行 **DROP fanout_acc_test / fanout_full_test**；复查 pg_database 返回空列表，两库均不存在。未触及业务库。

## 合并注意与未验证项

已只读查看 `feat/organize-per-section` 工作树；两边复用同一 dispatcher/ledger，未修改对方文件。合并时 `database_pg.py` 的 profile 约束须取并集，保留 `record_per_object/v1` 与 `document_sections/v1` 各自 50 项边界；检查 `skill_runs.py` 的 continue 分支、tool runtime 的新增入口、structured_table_result_service.py、common_result_exit_service.py 和 acceptance manifest 的增量均保留。store 的 `update_table(commit=True)` 默认行为未变，新 adapter 以 commit=False 将 child 绑定和 attempt 原子提交。

Now 已实施上述合同与离线验证；Later 是 Claude 获授权的新版本 s1/s4 真实复跑、真实原文定位质量、完整性/临床准确性、成本与并发 3 吞吐比较。当前保守上下文可能增加输入成本；资料读取仍由 skill 选择，平台不硬编码临床检索词或适用性。Not needed：新模型/provider、新临床 skill/包/规则、新服务、每检查项单独调用、模型父级汇总、其他 UI 改版。
