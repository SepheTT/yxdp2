# 阶段 3 第 2 步交付记录

2026-10-01；worktree `yxdp2-wt-p3-s1`，分支 `feat/phase3-step1-run-context`，基线 `69fb98ad2`。仅实现用户已确认的 S2；未提交、推送或部署。原未跟踪提示词保持原样。

完成条件：encounter 对象在文本化前由宿主校验；排队和流式启动都在创建 general_run 的同一事务写入固定版本 binding；外循环、嵌套病历 QA 和重试使用精确 27B 路由；没有新增 UI 入口。

## 改动文件

下表路径相对仓库根目录。

| 文件 | 原因 |
|---|---|
| `backend/app/schemas/skill_runs.py` | 增加 `EncounterInput`，两个严格字符串 ID 必填，不接受附加权限字段。 |
| `backend/app/schemas/general_authoring.py` | 允许单个 encounter 输入，输出字段拒绝 encounter。 |
| `backend/app/services/skill_service.py` | 版本创建校验单个输入字段、唯一 key 和输出禁用。 |
| 新 `backend/app/services/patient_record_skill_input.py` | 共享两条启动路径的输入解析，复用 S1 当前 actor、权限、merge resolve、版本归属/active/readable 校验；文本字段和资源分离。 |
| `backend/app/services/skill_run_router_service.py` | 对象不提前文本化；排队携带原始 general_input，流式保留对象；case 路径不能接收 encounter。 |
| `backend/app/services/skill_run_service.py` | 流式启动解析、冻结输入快照、同事务写 run/binding；普通输入校验不提前字符串化资源对象。 |
| `backend/app/services/general_task_service.py` | 排队启动同一解析与事务绑定；宿主从持久化 binding 构造 RunToolContext；外循环选择精确目标。 |
| `backend/app/services/deep_agent_tool_runtime_service.py` | 从宿主 encounter_context 把 run ID 传给每轮调用，包括恢复和重试。 |
| `backend/app/services/launch_contract_service.py` | 仅 encounter 运行校验 general deep_agent/tool_runtime_v1 和不依赖 case/PDF/upload 的启动契约。 |
| `backend/app/services/patient_record_models.py` | 增加专用任务路由、只读精确 resolver 和共享调用目标；拒绝 mock/disabled 模型执行及默认模型回退。 |
| `backend/app/services/system_settings_service.py` | 新路由沿用病历任务 thinking=disabled。 |
| `backend/app/services/patient_record_sourceqa_service.py` | general consumer 的所有 QA 操作使用共享精确目标；chat 保持原 resolver。 |
| `backend/app/services/patient_record_sourceqa_enhanced.py` | encounter consumer 的 QA step 记录实际路由；路由错误不得被降级为可跳过的判定。 |
| `backend/app/llm/client.py` | exact structured call 可分离提示词任务和路由任务；嵌套判定保留原 answerability 提示词及预算，审计记录实际 resolved route。无 exact provider 时禁止指定路由别名。 |
| `frontend/src/components/skill-editor/types.ts` | 只扩展字段类型声明，无 picker 或入口。 |
| 新 `backend/tests/unit/test_skill_run_encounter_contract.py` | 隔离 PG 的双路径、事务回滚、权限/版本/merge、输入声明、普通运行回归和真实路由播种契约。 |
| `backend/tests/unit/test_skill_runs_api.py` | API 保留原始对象、旧 case 拒绝、普通空输入拒绝。 |
| `backend/tests/unit/test_skill_runs_routing_diagnostic.py` | 假 HTTP 验证外循环重试、嵌套 resolver、结构化判定重试及逐次审计。 |
| `backend/tests/unit/test_patient_record_models.py` | 缺失/歧义/错模型/错任务拒绝、mock 禁止、新路由播种与 thinking 回归。 |
| `backend/tests/unit/test_patient_record_qa_comparison.py` | 新运行路由始终忽略 QA comparison 配置；原其他任务的行为不变。 |
| 本报告 | 记录交付边界和实际测试结果。 |

## 输入、事务与权限

标准请求示例，`record` 必须与该版本声明的 encounter 字段 key 一致：

```json
{
  "skill_id": "<skill_id>",
  "general_input": {
    "record": {"encounter_id": "<encounter_id>", "version_id": "<version_id>"},
    "focus": "关注用药"
  },
  "runtime_options": {"stream": false}
}
```

使用现有 `POST /api/v1/skill-runs`；`stream=true` 切换流式路径。既有 skill_version_id 参数仍可固定已发布版本。

服务端拒绝缺 ID、额外权限字段、多个 encounter 字段、列表/多个资源、未声明的资源、必填资源缺失、上传 input_files 混用、旧 case_id、跨上传人/不活跃用户、版本归属不符、作废或不可读版本。上传文件混用采用整体拒绝 input_files 的边界；参考资料仍走既有 skill 绑定。

资源对象仅进入 `inputs_json.general_input` 和宿主 binding，不进入模型输入文本。运行默认提示为“分析本次绑定的一次就诊。”；普通关注范围仍按既有模板渲染。S1 `bind_run` 在 run INSERT 的同一个事务/savepoint 中执行。两个 INSERT 任一失败、包括 binding 写入后的异常，都共同回滚；测试还在异常后主动 commit，确认没有残留 run 或 binding。成功创建后发生的执行失败仍保留审计记录。

工具上下文从持久化 binding 重新构造；每次工具/模型目标解析仍从宿主运行加载当前 actor 和冻结版本。请求里的 is_admin、model override、QA comparison 或文本 ID 不产生资源权限。

## 模型路由与 fail closed

精确路由：`patient_record_skill_run` / `chat` → `qwen3.8-27b`。

把任务加入既有 `patient_record_models.TASKS`，由现有 API 启动调用 `ensure_patient_record_task_routes(conn)` 幂等播种；复用已注册、启用且支持 chat 的 27B 模型，不创建 provider、不改变默认模型或全局 `general_task`。播种和重复执行已在测试数据库的独立 schema 验证，`general_task` 行逐字段保持不变。

启动和实际调用使用只读 `resolve_skill_run_model`：缺路由报 `PATIENT_RECORD_SKILL_ROUTE_MISSING`，歧义报 `PATIENT_RECORD_SKILL_ROUTE_AMBIGUOUS`，模型/任务/capability 不符报 `PATIENT_RECORD_SKILL_MODEL_MISMATCH`。运行时不播种、不修复、不回退。目标继续检查永久禁止的模型和 MiniMax endpoint。缺 binding 的必填 encounter 外循环报 `PATIENT_RECORD_NOT_BOUND`。mock 或关闭模型执行报 `MODEL_MOCK_REJECTED`，离线测试通过注入假 resolver/HTTP transport 验证。

外循环、嵌套 Source QA 的 generation、answerability、semantic review/revision/recheck 共享这一路由；传输重试复用 exact target。结构化判定的提示词任务仍是 `document_rag_answerability`，实际路由和每次审计均为 `patient_record_skill_run`。chat consumer 不改变；非病历运行沿用 `general_task`。

## 无 UI 入口的证据

`git diff --name-only -- frontend backend/app/api agent-runtime` 仅输出 `frontend/src/components/skill-editor/types.ts`。未改病历详情页、运行页、picker、前端请求构造、API 入口或 Node runtime。

现场核对 `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx`：`GeneralInputValue` 仍为 `string | boolean`，`normalizeFieldInputs` 除 switch 外使用 `String(rawValue)`；字段 renderer 没有 encounter 分支。现有 UI 无法提交本步要求的对象，字符串 JSON 也不会被服务端当成授权资源解析。正确 encounter 运行只能由 API 或测试启动。未进行浏览器验证，未宣称线上加载了代码。

## 已执行离线测试

先从 backend 执行：

```sh
.venv/bin/python -c 'import tests.support.test_env; import app; print(app.__file__)'
```

输出本 worktree 的 `backend/app/__init__.py`。所有测试使用 TEST_PG_DSN 指向本机 `pharmacy_review_test`，`PYTHONPATH=.:..`；test bootstrap 禁读 .env、隔离 Redis/存储、阻止主库和非本地网络。最终三组隔离日志只出现 `pharmacy_review_test`，非本地网络尝试记录为空。

专项及涉及的既有 QA 回归：

```sh
.venv/bin/python -m unittest \
  tests.unit.test_skill_run_encounter_contract \
  tests.unit.test_patient_record_models \
  tests.unit.test_patient_record_qa_comparison \
  tests.unit.test_patient_record_sourceqa_enhanced_runtime \
  tests.unit.test_patient_record_sourceqa_enhanced_fix1 \
  tests.unit.test_patient_record_sourceqa_enhanced_fix2 \
  tests.unit.test_patient_record_sourceqa_enhanced_fix4 \
  tests.unit.test_skill_runs_routing_diagnostic.PatientRecordSkillRoutingTests \
  tests.unit.test_skill_runs_api.TestEncounterRequestTransport
```

**61 tests，2.750s，OK**。实际 PG 契约覆盖 run/binding、权限、merge 和路由播种；模型只使用 mock resolver 和假 HTTP，重试和审计边界实际执行。

用户指定集合：

```sh
.venv/bin/python -m unittest discover -s tests -t . -p 'test_skill_run*.py'
.venv/bin/python -m unittest discover -s tests -t . -p 'test_patient_record*.py'
.venv/bin/python -m unittest discover -s tests -t . -p 'test_*routing*.py'
```

- skill_run：**139 tests，1 failure**。
- patient_record：**720 tests，216.778s，9 errors**。
- routing：**38 tests，0.885s，1 failure**。

skill_run/routing 两组是同一个已有 `test_production_skill_runs_view_consumer_roster_matches_diagnostic` 断言：期望 session_artifact_service 消费而未登记 skill_test API。使用 `git grep ... HEAD` 核对 `69fb98ad2`，基线已经有 `api/v1/skill_test.py`、没有 `services/session_artifact_service.py`，与本次失败一致；未为本步修改无关诊断清单。

patient_record 的 9 errors 全为缺失历史 replay：`tasks/patient-record-platform/evidence/p2-sourceqa-degrade/results/` 下 Q05/Q07/Q10/Q24 的 r1/r2，以及 Q20-r2。未复制真实材料或改写旧 replay 测试。不是沙箱禁止执行；三个指定命令均执行完毕，但完整回归不能宣称全绿。初轮出现的 encounter 接入所致回归均已修复，最终只剩上述历史失败。

`git diff --check` 通过。最终日志：`/tmp/yxdp2-p3-s2-{target,skill,patient,routing}-final-tests.log`；三组隔离记录位于相应 `*-final-isolation/`。

## 边界与未决项

未读取/打印 .env 或真实凭据、未调用真实模型、未写本地主库、未重启业务服务、未操作其他 worktree、未提交或推送。S3 报告证据校验/保存、S4 两个 UI 入口和报告挂回、S5 创建助手与发布试跑、用药清单工具均不在本步。

没有需扩大 S2 实现范围的问题。完整仓库 suite 按用户安排由 Claude 在沙箱外运行；历史 replay 缺失与旧诊断清单仍需在完整回归中处理。27B 实际服务可用性、真实执行质量和发布资格未验收。

**READY：S2 离线专项交付；完整回归/发布资格未通过验收。**
