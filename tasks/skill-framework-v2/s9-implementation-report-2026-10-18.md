# S9 实施报告（2026-10-18）

本次基线：`1167f09352af11fc737c11d80de8092bc23de9e8`，实施前 HEAD 与本地 `origin/main` 相同、工作区干净；没有网络 fetch，不能据此证明远端引用此刻未变化。只在当前工作区改文件，无 Git 写操作、无服务启动成功、无远程连接或数据库修改。

## 完成行为

部署档案由 `DEPLOYMENT_MANIFEST.json` 的 `content_release.package` 指向 ZIP 内的 `manifest.json` 决定。验收 `asset_type=skill/workflow` 的 `skill:*` 条目，按 `required` 区分必需与可选；外部接口编号只接受部署档案中对内容清单内技能的明确声明，不从技能编号推导。没有内容发布清单时提示“未验收任何技能”；资料包可以没有技能。打包、目录校验、院内 verify 与冒烟共用此选择逻辑。

旧 0519/0603 运行分支与 qc_report 已退场；保留的 graph 部件仍有现行生产调用方，详见退场清单。能力目录两项已登记 REMOVED_CODE_KEYS 且策略为 excluded，保留冻结历史，没有改写快照。

## 逐文件变更

| 文件 | 一句话说明 |
| --- | --- |
| `backend/app/external/adapters.py` | 修改：删除 0603 专用规则与证据投影，以及未使用的 0519 策略导入。 |
| `backend/app/graph/state.py` | 修改：删除只供已退场 0603 使用的两个状态字段。 |
| `backend/app/llm/client.py` | 修改：删除 0603 专用输出预算、mock 和 schema 失败回退，保留通用逻辑。 |
| `backend/app/llm/prompts/tasks/chart_qc_0603_fact_extractor.md` | 删除：删除已没有调用任务的 0603 专用提示词。 |
| `backend/app/llm/prompts/tasks/chart_qc_0603_map_builder.md` | 删除：删除已没有调用任务的 0603 专用提示词。 |
| `backend/app/llm/prompts/tasks/chart_qc_0603_review.md` | 删除：删除已没有调用任务的 0603 专用提示词。 |
| `backend/app/llm/structured_output.py` | 修改：删除 0603 专用模型、地图字段和容错归一化函数。 |
| `backend/app/qc_report/__init__.py` | 删除：删除没有现行生产调用方的旧质控报告模块。 |
| `backend/app/qc_report/compiler.py` | 删除：删除没有现行生产调用方的旧质控报告模块。 |
| `backend/app/qc_report/inputs.py` | 删除：删除没有现行生产调用方的旧质控报告模块。 |
| `backend/app/qc_report/models.py` | 删除：删除没有现行生产调用方的旧质控报告模块。 |
| `backend/app/qc_report/projection.py` | 删除：删除没有现行生产调用方的旧质控报告模块。 |
| `backend/app/services/chart_qc_0519_result_policy.py` | 删除：删除旧 0519 专用结果策略及历史兼容逻辑。 |
| `backend/app/services/external_skill_facade_admin_runtime_service.py` | 修改：停止在管理员结果读取中套用 0519 专用策略。 |
| `backend/app/services/external_skill_facade_service.py` | 修改：停止在通用外部结果读取中套用 0519 专用策略。 |
| `backend/tests/unit/test_chart_qc_0519_result_policy.py` | 删除：随对应旧质控实现删除专属测试，避免保留历史执行契约。 |
| `backend/tests/unit/test_chart_qc_0603_llm_schema_tolerance.py` | 删除：随对应旧质控实现删除专属测试，避免保留历史执行契约。 |
| `backend/tests/unit/test_deployment_profile.py` | 修改：用 22 项内容驱动测试覆盖清单解析、真假接口、发布校验、打包及本地干跑。 |
| `backend/tests/unit/test_llm_client_determinism.py` | 修改：删除两个仅验证 0603 专用预算的退场测试。 |
| `backend/tests/unit/test_offline_delivery_acceptance_packaging.py` | 修改：移除旧技能编号夹具并让最小交付夹具携带真实部署档案 helper。 |
| `backend/tests/unit/test_qc_report_compiler.py` | 删除：随对应旧质控实现删除专属测试，避免保留历史执行契约。 |
| `backend/tests/unit/test_qc_report_inputs_builder.py` | 删除：随对应旧质控实现删除专属测试，避免保留历史执行契约。 |
| `backend/tests/unit/test_qc_report_projection_shadow.py` | 删除：随对应旧质控实现删除专属测试，避免保留历史执行契约。 |
| `backend/tests/unit/test_qc_report_state_run_parity.py` | 删除：随对应旧质控实现删除专属测试，避免保留历史执行契约。 |
| `backend/tests/unit/test_yibao_appeal_regression.py` | 修改：将旧质控报告断言改为内容清单冒烟，并覆盖缺少清单的明确跳过。 |
| `frontend/package.json` | 修改：登记 test:retired-chart-qc 前端回归入口。 |
| `frontend/src/app/(admin)/external-apis/page.tsx` | 修改：将旧质控编号占位示例改为通用编号示例。 |
| `frontend/src/components/skill-run/ChartQc0603ResultPanel.tsx` | 删除：删除无现行结果入口的 0603 专用结果面板。 |
| `frontend/src/components/skill-run/SkillRunDetailPage.summary.dom.test.tsx` | 修改：删除已退场结果面板的 mock。 |
| `frontend/src/components/skill-run/SkillRunDetailPage.tsx` | 修改：删除 0603 识别导入、结果识别函数与专用轮询条件。 |
| `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx` | 修改：删除 0603 判别、地图重建开关、输入参数和结果标签分支。 |
| `frontend/src/lib/api.ts` | 修改：删除旧 0603 识别详情类型与 HTTP 客户端函数。 |
| `scripts/acceptance/offline_manifest.json` | 修改：登记部署清单、打包与回归测试的离线验收组。 |
| `scripts/hospital-offline-acceptance-harness.sh` | 修改：从内容清单的显式接口声明取代固定编号循环，并提供无环境文件的清单干跑模式。 |
| `scripts/hospital-offline-verify.sh` | 修改：按内容包技能检查发布状态，普通技能不要求接口，空清单明确记警告。 |
| `scripts/lib/deployment_profile.py` | 修改：从交付包 ZIP 清单生成技能档案并验证路径、校验和、身份、重复项及显式接口声明。 |
| `scripts/prepare_hospital_offline_delivery.sh` | 修改：打包时从实际内容发布包生成档案并移除旧种子包说明。 |
| `scripts/run_yibao_appeal_regression.py` | 修改：删除固定外部技能与旧质控 readiness 链，冒烟仅消费内容包中的显式接口声明。 |
| `scripts/validate_offline_delivery_dir.sh` | 修改：使用校验器自身携带的 helper 验证内容驱动档案，兼容仓库与交付布局。 |
| `tasks/skill-framework-v2/retire-inventory-2026-10-16.md` | 修改：追加 S9 删除项、现行 graph 保留依据及后续验证边界。 |
| `tasks/skill-framework-v2/s9-implementation-report-2026-10-18.md` | 新增：记录逐文件变更、执行命令、结果与未验证边界。 |

## 实际测试

后端命令均从工作区根目录执行，并显式带 `PYTHONPATH=backend:.`。临时运行器 `/tmp/s9_test_runner.py` 禁用测试包自动启动 Redis、禁读 dotenv 配置、阻断网络；最终大组还把不可用连接池取连接改为立即报错，避免每次等待 30 秒。它只输出测试标识、异常类型和位置，未输出断言操作数。此运行方式不构成数据库/Redis 集成验证。

| 实际命令 | 实际结果 |
| --- | --- |
| `PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/s9-pycache backend/.venv/bin/python /tmp/s9_test_runner.py --all-consumers` | testsRun=921；成功 908、断言失败 0、错误 10、跳过 6；错误均为数据库/Redis/测试配置不可用。 |
| `PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/s9-pycache backend/.venv/bin/python /tmp/s9_test_runner.py tests.unit.test_llm_model_switch_settings tests.unit.test_patient_record_facts_fix1 tests.unit.test_patient_record_facts_fix8` | testsRun=54；成功 54、断言失败 0、类初始化错误 1、类跳过 1。 |
| `PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/s9-pycache backend/.venv/bin/python /tmp/s9_test_runner.py tests.unit.test_deployment_profile tests.unit.test_offline_delivery_acceptance_packaging tests.unit.test_yibao_appeal_regression tests.unit.test_runtime_capability_catalog tests.unit.test_runtime_capability_catalog_acceptance tests.unit.test_general_skill_release_codec` | 最终聚焦组 89 通过，0 失败/错误/跳过；包含新增清单测试 22 项。 |
| `PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/s9-pycache backend/.venv/bin/python /tmp/s9_test_runner.py tests.unit.test_artifact_prompts` | 2 通过，0 失败、0 错误。 |
| 在 `frontend` 逐个执行 `node --import tsx src/components/skill-run/<文件>` | SkillRunDetailPage.summary、UnifiedSkillRunPage.workflowV2、UnifiedSkillRunPage.result-surface、PatientRecordRun、TableReviewToolInputs：5 文件通过，0 失败；其中 workflowV2 明确报告 6 项通过，其余按脚本粒度记录，不虚报内部断言数。 |
| 在 `frontend` 执行 `node node_modules/typescript/bin/tsc --noEmit --incremental false` | 退出 0，类型错误 0。 |
| 对改动的四个 shell 文件分别执行 `bash -n "$script"` | 4 通过、0 失败。 |
| `bash scripts/hospital-offline-acceptance-harness.sh --delivery-dir <临时假包目录> --content-manifest-only` | 退出 0，选出任意测试技能 `arbitrary_skill`；未读取运行环境文件、未启动服务、未发网络请求。 |
| `git diff --check` | 退出 0，无空白错误。 |

新增清单测试还对 prepare 的清单生成块、verify 的数据库检查块做假内容包/假数据库行干跑，目录校验器通过打包单测实际执行；没有完整执行会读取院内配置或启动容器的安装流程。新增测试已登记在 offline_manifest.json，前端回归已登记 package.json。

`unittest` 的 setUpClass 错误/跳过不计入 testsRun，所以成功、错误、跳过的上述列不能简单相加。引用扫描结合直接 import、延迟 import、patch 字符串与脚本引用，共覆盖 51 个相关模块，提示词测试另计；最终改动后的部署与目录行为由最后的聚焦组复验。

## 未完成或刻意不做

- 11 处环境错误：运行审计写库相关 6 个测试、检查器试跑持久化类、Redis 熔断测试、病历身份 API/安全两个类、病历事实记录集成类；无法连接依赖或缺少测试数据库配置。另有 7 处既有跳过（含类级）。完整环境下仍须补跑，未声称通过。
- 未执行真实院内部署、模型调用、外部接口冒烟或真实内容安装。假清单干跑只证明清单选择和校验代码，不能证明目标机器技能已安装。
- 保留医保确定性回归本身；只替换其外部接口选择，不扩展业务逻辑。没有新建技能、路由规则、基础设施或修改全局模型策略。
- 未 fetch 更新远端引用；指定计划文件与补充小节不在本次基线，以用户已确认任务为范围。
