# 阶段 3 第 4 步交付记录

2026-10-01；worktree `yxdp2-wt-p3-s1`，分支 `feat/phase3-step1-run-context`，基线 `f1cbc9e34`。仅实施已确认 S4 / 决定 5；未提交、推送或部署。

完成条件：两个入口使用同一启动请求并保留固定版本对象；运行挂回病历；S3 报告分两部分展示，出处指向原页；绑定运行的所有读取入口按当前病历权限授权，普通运行保留原规则；离线 DOM / PG 专项通过。

已核对 S1–S3 交付、总方案和 S4 接线。根因：现有表单会 String(resource)，病历详情没有运行入口和结果关系视图，现有 run ACL 跟随发起人，不能让上传人读取管理员代跑结果。复用 S2 的启动/绑定、S3 的保存/校验和现有运行/结果页，不另建工作区。

指定 `skill-inpatient-medication-review-draft.md` 在本 worktree 不存在；未从其他 worktree 查找。报告展示按 S3 当前生产契约及离线 fixture 实现，不虚构草稿内容。

## DOM 结构与请求

- 病历详情右上角“运行能力” → 下拉选择能力及其可运行版本 → “填写运行输入” → 现有 `/skills/{skillId}/run`。URL 携带 `skill_version_id`、`encounter_id`、`record_version_id`。本页即使显示旧病历版本，也预选并锁定该版本，不自动跟随新上传。作废版本、切换中、viewer 禁止发起。
- 运行页仅在输入 schema 声明 `encounter` 时显示“选择一次就诊”及“病历版本”。副入口复用 GET encounters / versions，病历列表分页加载；版本选定后提交对象。主入口同一个 selector 锁定当前记录并重新读取可访问版本。其他输入仍走原表单；encounter 输入不提供附件上传控件。
- 两个入口均调用 `createUnifiedSkillRun` → `POST /api/v1/skill-runs`。示例：

```json
{
  "skill_id": "skill-id",
  "skill_version_id": "fixed-skill-version-id",
  "general_input": {
    "record": {"encounter_id": "encounter-id", "version_id": "fixed-record-version-id"},
    "focus": "关注用药"
  },
  "runtime_options": {"safe_mode": false, "options": {}}
}
```

`record` 使用实际 encounter 字段 key；资源不提前 JSON 字符串化。版本、权限和对象校验仍由 S2 服务端执行。

- 病历详情“分析结果”：能力名称/版本、病历上传序号、运行状态、报告 partial、时间、病历引用/依据/临床状态，以及 `/skill-runs/{runId}` 链接；保留 failed，支持分页和手动刷新。
- 结果页复用 `RunResultRenderer`；只有 S3 宿主标记及 output_object 才进入病历报告展示。“已核实原文事实”展示 verified 的 assertion、raw_fields、原文引文及质量/扫描/手写提示；“模型分析（待药师审核）”展示四段分析、事实引用和依据状态。blocked 项只显示数量。临床固定“待药师审核”。
- 未匹配提及按 S3 原始 Unicode 字符位置插入 `【未核实】`，再展开 fact/basis 占位符。emoji 前缀的离线用例验证 Python 码点与 JS UTF-16 的差异。
- 原文链接：`/patient-records/{encounter_id}?version={version_id}&page={page_no}&unit={unit_id}`。Source QA 回执的 unit_id 可能是虚拟 prqa 片段；此时用与 excerpt 范围相交的 physical_spans 的真实 unit_id（多个单元分别链接），不用虚拟片段冒充原页单元。

以上为实际 DOM 测试结构；未做浏览器截图或线上 UI 验证。

## 接口与权限

新增过滤：`GET /api/v1/skills?encounter_input=true&active_published=true`。复用现有可见列表和 `resolve_public_run_target`，只返回实际可运行、当前有效目标版本声明 encounter、deep_agent/tool_runtime_v1 的能力，同时返回 runnable_version_id/label。复用 S2 的 validate_encounter_launch_contract 排除 adapter 不符或仍要求 case/PDF/upload 的版本。viewer / chat_first 返回空；普通 skill 列表不启用此过滤。批量先筛 encounter 候选，再复核公共运行权限；不对整张能力库存逐项解析目标。

新增分页：`GET /api/v1/patient-records/encounters/{encounter_id}/runs?limit=20&offset=0`，可选 version_id。通过 encounter_run_bindings 联查 general_runs、skill_versions、encounter_versions；合并记录聚合 family；统计与列表使用同一授权 SQL。返回 record_evidence_status、basis_status、固定 pending_pharmacist_review。partial 是报告注解，底层 success 生命周期不改。

新增 `patient_record_run_access.py`：

- 单项与 SQL 列表均核对当前 users active/role/access_profile、上传人/admin、encounter/version 归属、版本 active，以及病历 document/file 域。
- 绑定运行绝不回退到 general_run 的发起人、部门或 shared ACL；管理员降权、用户停用、版本作废后即时拒绝读取。未绑定运行保留原对象权限。
- 接入现有 `object_access_policy.check_object_read_access` 的 general_runs 分支，贯通 `/skill-runs/{id}`、`/events`、`/progress`、`/knowledge-sources/{ref}/{meta,download}`，兼容 `/general-tasks` 详情/事件/知识源，以及 `/chat/artifacts/{run_id}/{filename}` 的预览/下载。
- 全局 `/skill-runs` 列表及病历结果列表复用 SQL 规则。绑定运行的 events 技术门按病历读权限放行；未绑定运行仍要求能力作者或 admin。
- 知识源保留额外约束：本运行实际采用的有效宿主回执、origin run 权限、当前 KB 文档权限、定位/生命周期及 active 文件。病历读权限不授予管理员私人 KB 的读取权；原页链接走既有 patient-record API ACL。

未改启动服务、模型路由、工具注册或报告事实门禁。

## 改动文件

| 文件 | 用途 |
|---|---|
| `backend/app/api/v1/patient_records.py` | 分页挂回结果列表 |
| `backend/app/api/v1/skills.py` | encounter 可运行版本过滤 |
| 新 `backend/app/services/patient_record_run_access.py` | 当前病历读取权限及列表 SQL |
| `backend/app/services/object_access_policy.py` | general_runs 绑定 ACL 分支 |
| `backend/app/services/skill_run_router_service.py` | 全局列表及绑定运行 events 权限 |
| `frontend/src/app/(reviewer)/patient-records/[encounterId]/page.tsx` | 主入口及分析结果挂载 |
| `frontend/src/app/skills/[skillId]/run/page.tsx` | URL 固定病历输入传递 |
| 新 `frontend/src/components/patient-records/RecordRunSection.tsx` | 能力选择和分页结果列表 |
| 新 `frontend/src/components/skill-run/EncounterSelector.tsx` | 两入口共享就诊/版本选择 |
| `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx` | encounter 对象保留及表单渲染 |
| 新 `frontend/src/components/skill-run/PatientRecordReport.tsx` | 两部分报告、未核实标记和原页定位 |
| `frontend/src/components/skill-run/RunResultRenderer.tsx` | S3 宿主结果接入 |
| 新 `frontend/src/lib/patient-record-report.ts` | 状态中文展示 |
| `frontend/src/lib/api.ts` | 过滤参数、列表请求/类型 |
| `frontend/package.json` | 新 DOM 契约加入 test:patient-records |
| 新 `frontend/src/components/skill-run/PatientRecordRun.dom.test.tsx` | 两入口、对象、failed/partial、报告/physical spans/普通运行回归 |
| 两个既有 `PatientRecordDetailPage.dom.test.tsx` / `PatientRecordM5BPage.dom.test.tsx` | 新挂载组件的离线列表 stub |
| 新 `backend/tests/unit/test_patient_record_attached_runs.py` | 实际 PG + HTTP 授权、列表、过滤、来源及下载负例 |
| 本报告 | 交付证据与边界 |

原未跟踪 `prompts/phase3-step4-entries.prompt.md` 保留未修改。

## 已执行验证

后端从本 worktree 的 backend 执行，统一 `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test`、`PYTHONPATH=.:..`。测试 bootstrap 禁读 .env、关闭真实模型、拦截主库/非本地网络、隔离 Redis 和存储。

| 命令 / 集合 | 最终结果 |
|---|---|
| `npx tsc --noEmit` | 通过 |
| `npm run test:patient-records`（含新 S4 DOM） | 通过 |
| `npm run test:skill-platform` | 通过 |
| `node --import tsx src/components/skill-run/UnifiedSkillRunPage.workflowV2.dom.test.tsx` | 5 项通过 |
| `npm run test:execution-view` | 通过 |
| `python -m unittest tests.unit.test_patient_record_attached_runs tests.unit.test_general_run_knowledge_source_service -v` | **57 tests，7.413s，OK**；新增 PG/HTTP 6 组，原知识源回归 51 项 |
| `python -m unittest discover -s tests -t . -p 'test_patient_record*.py'` | **745 tests，223.701s，9 errors** |
| `python -m unittest discover -s tests -t . -p 'test_skill_run*.py'` | **148 tests，7.680s，1 failure** |
| `git diff --check` | 通过 |

新增权限专项覆盖上传人读取 admin 代跑、非作者 events 读取、分页与 failed/partial、他人/伪造 run_id、shared/部门绕过、作废、降权/停用/chat_first、普通运行 ACL 不变、四个知识源 preview/download 路径、本运行来源集合/外来 origin run/私人 KB/已删除文件、实际 artifact 预览和 download、路径穿越；模型只用 S2 已有假 resolver/调度器和离线宿主回执。

病历 9 errors 全为同一缺失历史 replay：Q05/Q07/Q10/Q24 的 r1/r2、Q20-r2。skill_run 的 1 failure 为旧 production_skill_runs_view 消费名单：实际含 api/v1/skill_test.py，未含 services/session_artifact_service.py。现场 git show f1cbc9e34 核对这两处基线也如此；与 S3 交付记录一致。未补造历史材料或改无关旧断言。完整回归不是全绿。

最终日志：`/tmp/yxdp2-p3-s4-{tsc,frontend,skill-platform,workflow-dom,execution-view,access-final,patient-record-final,skill-run}.log`。保留的专项 isolation：`/tmp/yxdp2-p3-s4-final-isolation/`，数据库日志 386 条均为 pharmacy_review_test，nonlocal-attempts.log 为 0 字节。中间 fixture/类型失败修正后重新执行，表格只记录最终结果。

## 未做

未读取或打印 .env/密钥，未写本机主库，未调用真实模型，未重启业务服务，未访问其他 worktree，未提交或推送。未实现用药清单工具注册、S5 创建助手/发布试跑；未执行真实模型质量、事实覆盖或临床正确性验收，未部署或进行在线浏览器验证。

**READY：S4 离线专项交付；全仓回归未全绿，发布与临床验收未完成。**
