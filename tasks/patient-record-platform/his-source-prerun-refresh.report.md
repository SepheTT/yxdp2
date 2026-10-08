READY

# 院内病案运行前刷新交付报告

工作区 `yxdp2-wt-hisrefresh`，分支 `feat/his-source-prerun-refresh`；基线 HEAD / origin/main 均为 `325a0849c94a72054262f56bb5270a7cd3eb091b`。依据计划第 11 节第 3、6 条与四批报告；已读 AGENTS.md 的 Decision and Execution Standard 及两份优先规范。

目标：现有院内病案问答、运行能力、逐项检查的新启动请求，在最近读入超过 10 分钟时沿原路径刷新；未变复用、变化停住运行、失败明确回退旧版。完成条件为四分支单测/真实隔离 PG、三个前后端指定测试命令及 tsc 通过，默认平台验收零跳过，测试库和临时依赖软链清理。

原因链：来源读入已有一致读、hash 复用和转录待办，但此前只有手动读入入口调用它；问答和能力启动直接冻结所选版本，没有判断读入时间。本次只在新启动之前补这个判断。

## 行为与选择

- 常量 `HIS_PRERUN_REFRESH_SECONDS = 10 * 60`；严格“大于”，恰好 10 分钟不刷新。使用同一 owner、机构、来源记录最近一次成功读取的 `read_completed_at`，不使用 worker 完成时间。内容未变时版本的首次冻结读取时间保留，但新读入操作能重置刷新计时。
- 刷新直接调用 `patient_record_snapshots.import_snapshot`。两表仍由原 `read_source` 在同一 REPEATABLE READ READ ONLY 事务读取，规范化及 raw/hash 复用算法、owner 隔离、原件冻结、转录和目录发布均不变。独立连接隔离其内部 commit，不能提交外层聊天/运行的事务。
- 内容未变：返回原版本；没有新 parse_run、目录或重复整理。内容变化：提交新版本及既有转录待办，本次不创建问答/运行，HTTP 启动门禁为 409 `HIS_SOURCE_UPDATED`；界面提示“院内数据有更新，新版本准备中，完成后再运行”，并提供原有进度/身份确认页链接。再次尝试旧版也不能因新读入未满 10 分钟而绕过门禁。
- 选停止并提示方案，原因是它复用现有持久队列和身份确认，不让启动 HTTP 请求同步等待转录，不自动继承身份，也不把未完成或未确认的新版本交给运行。用户在原有页面完成准备、核对并选择新版后再启动；既有可读性校验仍要求完整转录及目录材料。
- 读失败：不阻断旧版启动；界面显示“未能刷新院内数据，本次使用 X 月 X 日 X 时 X 分读取的版本”，按 Asia/Shanghai 显示所用不可变版本的读取时间。异常/源行正文不返回界面。问答回退说明随终态结果保存，可读回；批量入口跳转结果页时另保留 10 秒提示，避免跳转立刻遮掉说明。
- 权限保持原规则：不以管理员身份代 owner 读入，不为 viewer 新建读入资产。此类不能刷新情形同样提示旧版回退；不产生跨 owner 复用或资产转移。
- 前端预检用于在启动前呈现提示，后端启动处仍独立检查，不能只靠浏览器门禁。成功预检后的后端检查通常不再读两表；预检失败后，后端仍可再尝试一次。若第二次成功，运行按实际结果受理；若变化，仍拒绝启动。
- 已受理问答的同键重试、历史回放、原文工具补读、已有运行和内部子运行不刷新、不漂移绑定。工作流只探测版本来源，对院内来源触发新门禁；PDF 的逐项准入仍在原路径，不进入两张源表的查询/读入逻辑，PDF 解析及证据合同未改。并发变更/待恢复请求收到服务器 409 时，聊天也能显示结构化错误中的更新说明。

## 改动

| 文件/入口 | 内容 |
| --- | --- |
| `backend/app/services/patient_record_prerun_refresh.py` | 单一阈值、最近读入判断、原 import 调用、旧版回退、新版启动门禁。 |
| `backend/app/api/v1/patient_records.py` | 精确版本的私有预检 POST，原 owner/admin ACL，私有缓存头，无来源载荷输入。 |
| `patient_record_qa_store.py` | 幂等读回之后、新问答持久化之前检查；两种问答引擎共用，回退说明保存。 |
| `patient_record_skill_input.py`、`general_task_service.py` | 已有单病案和 workflow 病案输入在 root 启动前检查；已有父运行的子执行不重新刷新。 |
| 前端 `api.ts`、`patient-record-refresh.ts`、`RecordRefreshNotice.tsx` | 预检、输入中的病案资源去重、统一读取时间说明及新版准备链接。 |
| `PatientRecordChat.tsx`、`UnifiedSkillRunPage.tsx`、`BatchCheckLauncher.tsx`、`patient-record-chat.ts` | 当前入口展示回退/更新提示；更新时停止提交，失败时仍提交原固定版；问答重试保留原请求。 |
| 两个新 Python 测试模块、四个现有前端测试文件、`test_patient_record_qa_comparison.py` | 合成数据与真实 PG 分支/门禁/回放验证；旧比较测试补齐真实 binding 返回形状，原断言不变。 |
| `scripts/acceptance/offline_manifest.json` | 仅新增两个不依赖私有资料的 Python 模块。 |

没有新增 DDL、运行服务、模型/部署政策、skill/package 或引用机制。代码及测试共 20 个任务文件，另有本报告；原有 `.codex-out/` 保留。

## 验证证据

| 检查 | 实际结果 | 日志 |
| --- | --- | --- |
| 入口修改前 importer + record skill input 基线 | 32 项通过，零失败/错误/跳过 | `/tmp/hisrefresh-baseline.log` |
| 新增单测 + PG | 17 项通过（10 单测、7 PG；属于下行 53 项中的子集），零失败/错误/跳过 | `/tmp/hisrefresh-target-final3.log` |
| 新模块 + 旧问答比较及批量 PG 回归 | 53 项通过，零失败/错误/跳过 | `/tmp/hisrefresh-target-final3.log` |
| 最终默认平台验收 | 1434 项通过，零失败/错误/跳过；263.349s | `/tmp/hisrefresh-platform-final2.log` |
| `scripts/test-all.sh` | 退出 0；unittest 13770 项，零失败/错误，既有 opt-in 跳过 114；726.302s；HMAC pytest 3 passed | `/tmp/hisrefresh-all-final2.log` |
| `npm run test:patient-records` | 退出 0；27 个脚本，其中 Node test 71 项，零失败/跳过；另直接断言脚本均通过，含单份/批量更新阻断、回退提示及聊天结构化 409 说明 | `/tmp/hisrefresh-frontend-final3.log` |
| 最后提示格式/重试边界 DOM 复核 + tsc | 相关 DOM 退出 0，tsc `--noEmit --incremental false` 退出 0 | `/tmp/hisrefresh-chat-dom-final.log`、`/tmp/hisrefresh-run-dom-final2.log`、`/tmp/hisrefresh-chat-error.log`、`/tmp/hisrefresh-tsc-final4.log` |

PG 验证实际创建合成来源行、改写测试读取时间、修改源正文、暂时使测试明细表不可达；确认未变不新增资产，变化只登记一次待办且无半成品单元、旧运行上下文不变，读失败仍可受理旧版并保存说明。未使用私有病历；DOM 是模拟接口验证，不宣称真实浏览器或模型联调。首轮全量发现旧问答比较夹具的 binding Mock 无返回形状；补齐夹具后专项通过，首轮失败不计通过。随后复核将 workflow 新门禁限定院内来源，保留 PDF 原逐项准入时机，重新执行专项、平台与全量。全量原有 114 项 opt-in 跳过未计为通过，本次没有新增 skip；默认平台组另行零跳过通过。

复跑环境：`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/<new_name>_test`、`PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`、`FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules`。测试 bootstrap 强制 mock、隔离 storage/Redis，并拒绝业务库和非本地出站；使用上述环境执行平台验收与全量脚本，在 frontend 执行 npm 测试与 tsc。

## 清理与范围

本次 8 个独立 `*_test` 库均在连接数为 0 后删除，最终 pg_database 复核剩余 0；没有强制终止连接。三处临时依赖软链已按原目标核对后删除，主仓依赖和原有 `.codex-out/` 保留。证据 `/tmp/hisrefresh-cleanup-{phase1,phase2,final}.log`。最终全量隔离记录仅连接 `hisrefresh_all_final2_20261009_test`。20 个代码/测试文件 hash 无意外漂移，`git diff --check` 通过，HEAD / origin/main 仍为原基线，暂存区为空。

未写 `pharmacy_review`，未重启服务、调用真实模型、SSH、commit/push；未触发禁用工具或选择禁用模型。没有从业务库读取或输出患者身份/正文。实现仅在本工作区，未部署。

Now：本次刷新与指定离线验收。Later：无本次交付必需的额外工作。Not needed：定时同步、医院接口、跨来源去重、新基础设施、真实模型基准及发布部署。
