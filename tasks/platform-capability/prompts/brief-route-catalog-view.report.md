# 创建助手需求卡目录口径修复

## 目标与范围

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-briefroute`
- 分支：`fix/brief-route-catalog-view`
- 起始 HEAD / 本地 origin/main：`09b950de40bfb742c594caf739d215d196103f22`，两者相同。
- 完成条件：候选正确、仅目录投影视图 revision 不同的确认生成能够提交草稿；真实目录/路线变化仍阻断且说明原因；无首份草稿时也显示公开失败原因；tsc、相关前端测试通过；独立 PostgreSQL 库全量后端 0 failure / 0 error，结束 drop。
- 只修复创建平台的目录一致性与失败展示，不创建/改造具体 skill，不改变模型、发布或运行时策略。

## 根因与修复

Claude 提供的真实复现为 admin / qwen3.8-27b，选择一次住院、用药检查（试用）、病历中心、检查报告，确认围手术期抗菌药预防用药需求。三次正确候选均被 `candidate_invalid` 拒绝，内部 `brief_route_changed`。这是用户提供的真实运行证据，本次未调用真实生成模型重复验证。

代码确认因果链：

1. 创建、编辑、确认使用默认 `build_runtime_capability_catalog`（含当前账号资源）+ `add_batch_inventory`。
2. 候选校验依据 `catalog_requires_resources(candidate)` 决定是否读取资源，再做 `catalog_for_authoring_session`；原来把这个视图拿去重建 brief。
3. 目录 revision 哈希包含目录定义。去掉资源会改变哈希，即使 object_type / exact_entry_refs / binding_refs 相同，原来的完整 route 相等检查也会失败。
4. `run_turn` 把失败写入 `active_turn.state=failed` 和公开 `session.validation.blocking`，返回正常会话响应，API 是 HTTP 200。`fail_turn` 把 session.state 恢复为 ready，以便重试。
5. 前端 confirm 的 catch 不会执行；原有错误展示在 `AuthoringSessionPanel`，但 shell 只在有 current 草稿或旧无 brief 会话时渲染该面板。首份草稿被拒时面板不存在，因此静默停在核对要求。

变更：

- `general_authoring_session_service._brief_catalog` 是唯一需求卡目录构造入口，创建、编辑、确认、候选校验与选项共用。校验从同口径全目录重建 brief，再用独立的会话过滤投影校验候选资源选择。全目录不直接传给生成模型；模型已有的会话资源过滤继续保留。
- `skill_brief.route_errors` 保留完整 route 比较与 platform_gaps 检查，未删除 revision 检查。模板移除/下线、模板版本改变、原可用输入/操作绑定丢失分别增加 host-owned 公开原因；不会输出原始异常、候选参数或内部资源标识。
- 有 brief 漂移错误时，不让泛化的“候选选项不可用”拒绝覆盖具体原因；正常候选不可用仍走原有拒绝流程。
- 核对页在没有 current 草稿时直接展示 `session.validation.blocking` 的公开文案；只有 failed 状态但没有 blocking 时用 reason_code 的已有中文文案兜底。重试生成期间隐藏旧提示，成功响应清除旧提示；恢复失败会话也可见。没有改动后端成功判据。

### catalog_revision 的含义与保守边界

revision 是**同一目录口径下**的库存/代码/策略新鲜度标记，不是不同资源投影之间可比较的路线身份。实际模板版本/定义、资源库存、目录策略、依赖代码等改变可令同口径 revision 改变，仍需重新确认。无关资源库存变化也可能保守地要求重新确认；本次不放宽这一现有策略。

绑定实时 availability 不全部进入 revision，所以不能只检查哈希：保留 exact_entry_refs、可用 binding_refs 及 platform_gaps，另保留当前候选目录、资源权限和下游校验。模板下线和输入绑定失效用例故意不改 revision，验证不会因为哈希没变而放行。

## 回归证据

新增 `backend/tests/unit/test_brief_route_catalog_view.py`：真实目录 builder / session 投影 / 候选 validator / confirm / run_turn / coverage / commit，只有模型生成与模型路由使用替身；资源 fixture 是合成文档。

- 含未绑定资源的确认目录与不含资源且会话过滤的校验视图 revision 不同，object_type / exact_entry_refs / binding_refs 相同，候选 `choice_errors=[]`、目录选择合法。
- 修复前：正常确认生成返回 failed；新增 2 个测试方法共 5 处失败（成功链路 1 处、4 个漂移子场景缺公开原因）。日志 `.codex-out/brief-route/backend-before.log`。
- 修复后：同一确认生成链路提交 revision=1、active_turn=succeeded、blocking=[]，用户原文保留在真实执行 system_prompt、coverage.structural_check=passed。
- 生成期间模板移除、模板版本变化、输入绑定失效、同口径 revision 更新均不提交 current，revision 保持 0，公开原因分别包含样板、版本、输入、目录。
- 前端 `SkillBrief.dom.test.tsx`：HTTP 200 failed 会话、没有 current 时必须显示后端原样公开文案，停留核对要求且可重试；成功重试去掉提示；刷新恢复 failed / 空 blocking 时展示兜底原因。修复前该 DOM 断言失败，修复后通过。

已执行：

| 检查 | 结果 | 本地证据 |
| --- | --- | --- |
| 后端针对性：新回归、skill_brief、材料样板、目录选择、批量接线 | 60 tests，OK，0 failure / 0 error | `.codex-out/brief-route/backend-focused.log` |
| SkillBrief DOM | exit 0 | `.codex-out/brief-route/frontend-after.log` |
| `tsc --noEmit --incremental false` | exit 0，无诊断 | `.codex-out/brief-route/tsc.log` |
| `npm run test:workflow`（含 skill-platform） | exit 0 | `.codex-out/brief-route/frontend-workflow.log` |
| 全量后端 | **12,448 tests，OK，0 failure / 0 error，114 skipped；463.953 秒；exit 0** | `.codex-out/brief-route/backend-full.log` |
| 独立数据库 drop | **已 DROP，并查询 pg_database 确认不存在** | `.codex-out/brief-route/database-cleanup.log` |
| `git diff --check` | exit 0 | 工作区现场检查 |

运行环境：复用主 checkout 已安装的 Python venv；前端测试时临时使用指向已有依赖的 `frontend/node_modules` 忽略软链接，测试结束后已移除该任务自建链接，原依赖目录未改动，没有导出仓库副本。起始已有 `.codex-out/` 内容未改动，本任务日志和测试 scratch 在 `.codex-out/brief-route/`。

测试库 `brief_route_20261006_test` 是本次新建独立空库，所有后端命令显式设置 TEST_PG_DSN；仓库 test bootstrap 禁止读取真实 `.env`、启用 mock、关闭真实 registry 路由、拒绝外网连接，Redis 为测试私有进程。TMPDIR、PYTHONPYCACHEPREFIX、隔离日志均在 `.codex-out/brief-route/`；`ALLOW_UNSAFE_REPO_STORAGE=true` 仅用于这次已明确是抛弃式的测试存储。

全量隔离证据：`full-isolation/database-connections.log` 唯一库名为 `brief_route_20261006_test`；`full-isolation/nonlocal-attempts.log` 为 0 行。114 项跳过不算已执行成功，未用它们代替真实模型或浏览器验证。

可重跑命令（在 worktree 根目录先创建一个全新的、以 `_test` 结尾的独立库，准备前端依赖，结束后 drop；本次库已删除）：

```bash
export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/brief_route_20261006_test
export PYTHONPATH="$PWD/backend"
export TMPDIR="$PWD/.codex-out/brief-route/tmp"
export PYTHONPYCACHEPREFIX="$PWD/.codex-out/brief-route/pycache"
export TEST_ISOLATION_REPORT_DIR="$PWD/.codex-out/brief-route/full-isolation"
export ALLOW_UNSAFE_REPO_STORAGE=true
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py' -v
cd frontend
node_modules/.bin/tsc --noEmit --incremental false
node_modules/.bin/tsx src/components/skill-studio/authoring/SkillBrief.dom.test.tsx
npm run test:workflow
```

## Claude 真实浏览器复测步骤（待执行，不冒充已通过）

1. 先确认本机 backend/frontend 实际加载本 worktree 当前代码，避免用主 checkout 旧代码验证。本次没有重启/部署服务。若需启动全栈，遵守仓库 canonical scripts 与进程归属规则；不要为了测试更改全局模型。保持原已合格 qwen3.8-27b / admin 路由。
2. 登录 admin，打开 `http://127.0.0.1:3000/skill-studio/ai-create?kind=skill`。若恢复了旧草稿，先按页面正常放弃/重新开始；不要操作生产数据库来清会话。
3. 选择“一次住院 / 用药检查（试用） / 病历中心 / 检查报告”。粘贴上次三次复现的**完整围手术期抗菌药预防用药原文**，不要为了使测试通过缩短或改写。这里不声称合成单测文本等于 Claude 之前的完整原文。
4. 打开浏览器 Network，点“整理需求，先核对”：记录 session_id、brief revision/content_hash、route.catalog_revision/exact_entry_refs/binding_refs。应无生成调用，核对卡保留完整原文。
5. 点“确认这些要求并生成草稿”：记录 `POST /api/v1/general-authoring/sessions/<id>/brief/confirm` 请求和响应。不以 HTTP 200 或 session.state=ready 判成功，必须检查 `active_turn.state=succeeded`、`current` 非空、`validation.blocking=[]`、revision 增长、coverage.structural_check=passed。
6. 页面应进入“查看草稿”，执行 system_prompt 保留全部原文；草稿仍需人核对，不应用、不试跑、不发布。截图与响应证据仅保存在 `.codex-out/brief-route/`。用相同选择/原文新建会话重复三次，并记录每次 session_id 与结果。
7. 错误展示独立检查：在本地浏览器测试响应替身中返回无 current 的 failed 会话，保持公开 blocking `{code,message}`（例如本报告的样板下线文案），不修改真实模板、绑定或生产目录。核对页应显示“草稿尚未生成”和公开文案；按钮恢复可重试，刷新恢复会话仍显示原因。若发生真实生成失败，则记录后端给出的原因，不把它再视为静默成功。
8. 如果候选正确却仍失败，报告 blocking code 与确认/校验同口径 route，不把已准入、已调用模型或 HTTP 200 当完成证据。真实模板/版本/绑定漂移的拦截已由离线回归证明，不需要为浏览器复测破坏本机目录。

## 交付状态

**READY**：实现、修复前后回归、tsc、相关前端测试、全量后端 0 failure / 0 error 与独立库清理均完成。未提交、推送、合并或部署。真实生成和浏览器端三次同需求复测由 Claude 按以上步骤执行，本次未执行。
