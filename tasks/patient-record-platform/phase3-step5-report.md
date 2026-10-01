# Phase 3 Slice 1 · S5 交付记录

日期：2026-10-01。工作树：`yxdp2-wt-p3-s1`，分支：`feat/phase3-step1-run-context`，基线 HEAD：`37622d29b48b8dd753c9064f38558dffec8ea935`。

目标：两条创建路径能声明同一种 encounter Skill，实际保存工具授权声明；发布前必须有同版本真实病历试跑和管理员人工事实核对。完成条件只包含 S5 实现与离线验证，不包含 S6 真实模型/真实患者记录验收。

因果链：创建上下文没有病历能力投影 → schema/工具声明与包保存不一致 → `general_flexible` 发布直接跳过试跑。此次分别接通共享投影、声明归一化/持久化、同版试跑与人工批准门禁。未增加注册表、产品注册、创建入口、工作流或数据库表。

## 能力投影

新增 `runtime_capability_catalog_service.py`，直接从现有 `patient_record_tool_catalog` 和 `search_skill_kb_tool` 的 Python 定义派生。KB 的 `ToolSpec` 提取到原工具模块，并由实际 runtime 与投影共同使用。

结构示例（节选）：

```json
{
  "schema_version": "runtime_capability_catalog_v1",
  "availability_scope": "可在满足上下文与实时资源权限时生成、执行；不授予任何资源权限",
  "input_types": [
    {"id": "encounter", "input_only": true, "description": "一次就诊的固定有效病历版本，由宿主授权", "available": true, "unavailable_reason": null}
  ],
  "tools": [
    {
      "id": "patient_record_medication_list",
      "label": "用药清单",
      "description": "共享 Python 工具的产品说明",
      "required_context": ["encounter_context"],
      "required_input_types": ["encounter"],
      "runtime_mode": "deep_agent",
      "execution_protocol": "tool_runtime_v1",
      "effect": "read",
      "evidence_boundary": "条目与出处仅供导航，实际交付原文后才能引用；partial 不证明完整。",
      "available": true,
      "unavailable_reason": null
    }
  ]
}
```

实际投影包含全部七种输入，以及六个病历工具和 `search_skill_kb`。可用性检查 general engine/tool runtime 开关、实时用户角色/启用状态/访问模式、实际 schema/executor 和共享授权组装。缺处理器的条目单独标为不可用。上下文和资源 ACL 是使用前提，不以符号上下文冒充已经获得某份病历或知识文档的权限；具体记录、知识资料、模型路由及基础设施在实际试跑时继续由原宿主校验。不含患者数据、地址或凭据。

新增只读 `GET /api/v1/skills/runtime-capability-catalog`；现有能力目录页加“输入与工具”，原临床方法目录保留。

## 两条创建路径

- 会话型：`_run_skill_turn` 每轮重新读取投影，放入上下文；当轮 candidate validator 同时检查声明契约与可用性。
- 一次性：`general_authoring_service` 注入同一投影，结构化生成后使用同一 Pydantic/共享归一化检查。
- `encounter` 仅输入、一个且必填；要求 `deep_agent + tool_runtime_v1`、`evidence_required=true`、JSON 结果。输出字段 schema 不含 encounter。
- `set_skill_spec` 接受工具 ID 列表。未知 ID、需要 encounter 但未声明 encounter、角色/开关不允许的目录项被拒绝。工具变更进入 candidate diff。
- Apply/Revise 与版本创建均持久化标准 `tool_runtime_tools_v1` 到 `tool_runtime_tools_json`。开发包 `skill.pkg.json` 与 Studio 创建使用相同声明归一化；包导入也校验声明，encounter 导入保持草稿，不能自动发布。包或新版本携带的人工批准元数据被清除。
- 两处 prompt 加入一般病历 Skill 创作指南：涉及用药先取精简清单，再按需读事实和原文；短主题检索；逐药台账三种结论及完成检查前提；分析仅引用事实 ID；报告 JSON 不包外壳；所有结论待药师审核。业务范围仍来自用户/知识资料，没有加入专科规则。台账按既有报告契约表达，没有另加报告字段。

## 发布门禁与权限

只对声明 encounter 的版本增加门禁，非 encounter 保留原 readiness 行为。

必要条件：

1. `general_runs` 为 `studio_eval`、成功、精确 skill/version；宿主 snapshot 的内容指纹与当前可执行内容/包字节一致。
2. 宿主 `llm_call_audit` 有当前病历运行专用 task/model 的成功远程调用记录；没有该记录的 mock/合成历史 run 不合格。
3. 病历绑定通过原宿主的实时权限、active 版本、文件/解析批次/版本修订和页面快照检查。
4. 结果是合法 JSON 报告，S3 的宿主 `patient_record_result_contract` gate 成功；`record_evidence_status` 为 verified/partial/not_found，不能 full block；仍为 pending_pharmacist_review。
5. 有管理员人工核对：复用 `last_dryrun_run_id`、`dryrun_approved_at`，批准保存到 `authoring_meta.encounter_trial_approval`。固定范围 `record_facts_and_source_locations`，记录 approved_by/approved_at、精确 run/version/record version、内容/报告哈希与审计事件 ID。内容、报告或绑定记录漂移使批准失效。

批准只由 `POST /api/v1/skills/{skill_id}/versions/{version_id}/encounter-trial-approval` 写入。HTTP 要求 admin，服务再读取实时 users 行验证角色/启用/访问模式；请求仅能提供 run ID，不能提交批准人、时间或“通过”结论。同一事务写入 `nl_authoring_events` 审计事件；发布时要求事件与批准元数据完全一致。普通 member、模型自报、包复制或丢失审计都不能取得资格。

Studio 使用既有保存版本试跑入口和 `EncounterSelector`，传递 encounter 对象；病历版本禁止用未保存编辑内容作为试跑证明。预览显示 S3 报告、报告链接、核对人/时间/范围；按钮“确认已人工核对事实”仅管理员可见，且服务端试跑有效才启用。预览读取增加绑定病历 ACL 校验。

覆盖的晋级入口：

| 入口 | 门禁接线 |
|---|---|
| 普通发布 / save-and-publish / 内容部署发布 | 原 publish/readiness 与共享 promotion gate |
| listing 上架 | 原 listing 调用的共享 gate |
| verified package import activation | 原 import 调用的共享 gate；必须本地重新试跑批准 |
| rollback / alert promote | 原 validate_skill_publish 调用的共享 gate |
| 归档恢复 | 恢复前核查 encounter 已发布版本的试跑批准 |
| 普通 markdown 导入 | encounter 强制草稿，不自动发布 |
| bootstrap 样例与包安装 | 明示 input schema；种子没有真实试跑证明，不能直接安装已发布 encounter Skill |

临床专用的 blueprint/轻编辑器写入其既有固定非 encounter 合约，不作为病历 Skill 晋级入口改造。

## 验证

后端均从 `backend/` 执行，设置用户指定的 `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test`，使用原测试隔离环境。数据库连接日志只有 `pharmacy_review_test`；模型传输使用 mock/fake，远程调用审计只是合成 fixture，不是模型运行。

命令：`PYTHONPATH=.:.. .venv/bin/python -m unittest discover -s tests -t . -p '<pattern>'`。

| 验证 | 结果 | 日志 |
|---|---|---|
| `test_general_authoring*.py` | 290，OK | `/tmp/yxdp2-p3-s5-general-final.log` |
| `test_publish*.py` | 13，OK | `/tmp/yxdp2-p3-s5-publish-final.log` |
| `test_skill*.py` | 894，16 failures / 5 errors / 3 skipped | `/tmp/yxdp2-p3-s5-skill-final.log` |
| `test_patient_record*.py` | 852，9 errors / 2 skipped | `/tmp/yxdp2-p3-s5-patient.log` |
| 相关 bootstrap/seed 三模块 | 19，OK | `/tmp/yxdp2-p3-s5-seed.log` |
| `npx tsc --noEmit` | exit 0 | `/tmp/yxdp2-p3-s5-tsc-final.log` |
| `npm run test:workflow`（含 `test:skill-platform`） | exit 0 | `/tmp/yxdp2-p3-s5-workflow-final.log` |
| `npm run test:patient-records` | exit 0；新增 5 个 DOM 合约通过 | `/tmp/yxdp2-p3-s5-frontend-patient-final.log` |
| `git diff --check` | 通过 | 命令无输出 |

新增覆盖：每轮目录刷新和开关/权限/缺 handler；input-only 和无上下文/未知工具；setter/一次性归一化；真实测试库上 Apply 与开发包契约/工具持久化；无试跑/mock/其他版本/失败/无 gate/JSON 错误/全阻断/无批准/member/模型自报/审计缺失；完整发布、listing 和 import 激活；版本/报告/记录漂移；restore 与 seed；非 encounter 保留 general_skip；目录和管理员按钮/真实对象请求的 DOM 合约。

既有失败已独立验证：将 HEAD 的代码/测试以 `git archive` 只读导出到 `/tmp/yxdp2-p3-s5-base`，不是另一个 worktree。六个 Skill 失败模块在基线跑 212 项，得到完全相同的 16 failures / 5 errors（失败名称逐项集合相等）；包括旧认证/已移除 V1 测试、cwd 路径假设、mock 队列和消费者清单。日志 `/tmp/yxdp2-p3-s5-base.log`。

病历的 9 errors 都来自缺失 `p2-sourceqa-degrade/results/Q*.json` 历史回放；该模块在基线跑 7 项，同样 9 个缺文件 subtest 错误，日志 `/tmp/yxdp2-p3-s5-base-patient.log`。未修改这些既有失败用例或补造历史真实结果。因此全量回归不宣称通过。

## 文件

新增生产文件：
- `backend/app/services/runtime_capability_catalog_service.py`
- `backend/app/services/patient_record_publish_service.py`
- `frontend/src/components/skill-studio/RuntimeCapabilityCatalogSection.tsx`
- `frontend/src/components/skill-editor/EncounterTrialApprovalPanel.tsx`

修改生产文件：
- 后端：`api/v1/{skills,skill_test}.py`；`schemas/general_authoring.py`；`llm/prompts/tasks/general_capability_authoring_v1.md`；`services/general_authoring_{agent,session}_service.py`、`general_authoring_service.py`、`general_task_service.py`、`deep_agent_tool_runtime_service.py`、`local_skill_package_service.py`、`skill_service.py`、`skill_lifecycle_service.py`、`bootstrap.py`；`services/tool_runtime/{search_skill_kb_tool,tool_authority}.py`；`services/skill_normalizer/{publish_gate,publish_readiness}.py`。
- 前端：能力目录 `page.tsx`；`SkillEditorPage.tsx`、`TestRunner.tsx`；`lib/api.ts`；`package.json`。

测试文件：新增 `test_general_authoring_patient_record.py`、`test_publish_patient_record_trial.py`、`EncounterTrialApprovalPanel.dom.test.tsx`；修改 `test_skill_normalizer_publish_readiness.py` 与 `saved-version-preview.test.ts`。另新增本交付记录。进入工作树前已存在的 untracked `prompts/phase3-step5-authoring.prompt.md` 保留未改。

## 未执行与结论

S5 功能及定向离线验收 **READY**；全量回归有已复现的基线失败。S6 的真实 27B 创建、真实病历试跑、逐项人工事实核对与多样例验收 **未执行**，不能据离线合成 fixture 宣称真实效果或临床准确率。

未读/打印 `.env` 或凭据，未写主库，未重启服务，未 commit/push，未改其他 worktree。没有浏览器现场验收；前端证据为 TypeScript 与 DOM/脚本测试。
