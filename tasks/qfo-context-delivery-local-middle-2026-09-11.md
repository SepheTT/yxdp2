# 本机与中间机 QFO 上下文/交付收口（2026-09-11）

## 结果与边界

本轮按实际运行源码、持久回执和真实问答修复；不是沿用另一会话结论。
原问题「奥美拉唑的适应症」在两端均形成正式资料解释和文件/页码/原文来源。
溶媒问题在两端也完成；中间机为同一 Chat 的第二轮，包含一次部署连接故障及原逻辑 run 恢复。
这不是独立成功率评估，不代表医学适用性、所有问题或全部 Skill 已验证。

- 中间机正式页面：https://myclaw.chocwell.com/chat/7f4cd3a3-c32b-4023-bd2e-8ef3f39a0e6a
- 本机原问题：http://127.0.0.1:3000/chat/2dea5b85-ade1-4838-be35-cb7e3d2e08ef
- 本机补读：http://127.0.0.1:3000/chat/371601a9-977e-4d1b-aed0-88a7b0e57498
- 保留所有原始失败、原知识库、来源门禁和预算；未清库、换模型、添加充分性分类器或放宽审核。
- 本轮未提交、推送或合并。两端服务保持运行。

## 版本对应

| 对象 | 实际身份 |
|---|---|
| origin | https://github.com/SepheTT/yxdp2.git |
| 重新 ls-remote 的 main | `4c6764528f6805cb9b447755391daac1c3d2b821` |
| 新隔离实现树 | `yxdp2-qfo-context-delivery-20260911`，分支 `codex/qfo-context-delivery-20260911`，HEAD `890c891d8a472b567d9ae29cdd1d2950377ab8b3` 加本轮未提交修改 |
| 本机实际服务树 | `yxdp2-medical-kb-main-integration-20260909`，HEAD `4c676452…` 加原有 7 文件修改及本轮运行修复 |
| 中间机源码目录 | `/opt/yxdp2-main.new`，HEAD `4c676452…`；其原有未提交部署修改未被覆盖 |
| 中间机实际运行 | `/opt/medai-validation`，以原运行镜像为底的窄范围 overlay；不是把目录 HEAD 当镜像版本 |
| 最终 backend/worker 镜像 | `sha256:5e3cf18b44dfa56afd0cef3444e6f038242249f8615c7f30290cd94bf71146a9` |
| 最终 Agent Runtime 镜像 | `sha256:0c08096b81601bf38a2a9c338e85fc41fbaec2f98a63d61ea7437cd190436d3b` |

两端实际 Python 工具文件 SHA256：`ca4b9dd6132275844570e265e551c8ab25b359849c4a68586256d603999790f3`。
两端实际 Node `isolated-review-context.js` SHA256：`df56b5796ea3cbaffeb1cef467d4392b61141cf4b314a40958df7148a7579fb7`。
原问题首次验证使用 Python `e66fbb54…`；最终 Python 版本仅另补「matches 无 pending read_refs 时不能生成悬空预览引用」边界，补读验证使用最终版本。Node 未变。

两端路由均实时解析为已合格 `default_agent_turn_v1 → deepseek-v4-flash`、`https://aiapi.chocwell.com/v1`。
本机 Registry36 / `llmm_fd28938daa834fe4953913234105722e`；中间机 Registry26 / `llmm_0d0dc2701af64f9597ac69f0ef69fbc4`。
本轮未复制资格、修改路由或使用备用模型。

## 因果核对与修改

### 1. 确认的轮次边界缺陷

原失败 session `21cc9a38-a290-458e-8eec-ebde6192b769`，run `agent_run_4cce72f8927a96086d32f1403e3d5110d38d21ef0a27d438`：
Query/Find/Explain/Review 已得到通过的 publication，回到父 Agent 才出现 `agent_composable_parent_single_model_input_exhausted`。
Harness seq117 的 `[HOST_QFO_ACTION_BATCH_REJECTED_V1]` 是 Host 纠正，不是新用户问题；原 `compactActiveControlledToolHistory` 却以它截断活跃轮次，令其前的大块结果逃过压缩。

`agent-runtime/src/runtime/isolated-review-context.ts` 现在复用现有 `isComposableHostContinuation` 判断真实用户边界。
已压缩回执不再二次压缩/重新 hash。真实新用户、Skill 配对、当前完整工作集与持久原记录不变。

冻结持久消息回放：seq168 旧投影 183,631 bytes → 修复投影 45,033 bytes；seq123 为 145,150 → 71,511。
这仅是消息上下文重建，**不包含当时完整 system/tools/options，不冒充供应商原始请求字节**。
另一会话所说「历史压缩正常，只是最新结果太大」遗漏了这个已证实的边界缺陷。

### 2. 同一导航预览被重复携带

原第二次失败 run `agent_run_d11b502211c247ea8a035001717f9eca52d91fc34745aa32` 中，多次宽泛 Find 累积 exact ref、anchor window、matches；相同导航预览反复出现。
最终预算终态不代表资料不存在，也不能只因技术 status=success 就算回答完成。

`agent_controlled_excerpt_tool_service._share_navigation_previews` 只共享同一文档/位置/截断状态下**完全相同**的预览字符串。
所有读取句柄仍保留，重复项通过 `preview_from_read_ref` 指向实际保留的预览；没有 pending owner 时不生成引用。
在 `_budgeted_result` 测量前执行，因此量的是最终公开对象。
完整 units、来源身份、原文 hash、reviewer_context、权限和最终发布对象不删除、不摘要、不合并。
这不是语义去重，也没有按药名或题目过滤；没有强制 Explain/Review。

旧记录导航投影离线重建示例：Find 62,540 → 49,926 bytes，Explain 81,803 → 74,791 bytes。
此处保留最新完整工作集是为了模型仍能看到完整证据，不能在删除历史之后再只发增量句柄。

## 真实运行结果

| 环境/问题 | 正式结果 | 时延口径 | Host 模型轮数/工具动作 |
|---|---|---|---|
| 本机原问题 | 口服/注射适应证；3 个原文单元，正式解释及来源 | 网络请求 140.0s | 10 / 8 |
| 中间机原问题 | 口服/注射/儿童资料分组；4 个原文单元及来源 | UI 90.5s；用户消息至正式消息约92s | 7 / 6 |
| 本机溶媒对照 | 要求、配制/保存与原文原因；6 个采用单元 | 网络请求 92.8s | 9 / 8 |
| 中间机溶媒追问 | 要求与原因；8 个采用单元；第2/6/7页来源 | 实际运行144.7s；含部署恢复总等待306s；重新接流92.1s **不是总时延** | 11 / 8 |

原问题本机旧成功样例约104s，新例140s，不能声称整体提速。
中间机旧两次72/109s均未交付答案；本轮原问题正式成功。模型路径不同，不以自然运行差异证明单一因果或统计成功率提高。
新原问题 Host 单轮峰值：本机75,147 bytes，中间机108,073 bytes；中间机原失败曾到180,216 bytes后下一轮被拒绝。未调高192,000限制。

补读不是空转演示：本机最终6单元中3单元不在首次Query；中间机最终8单元中6单元不在首次Query。
中间机路径 Query → Find → Find → Read(opened) → Read(window_blocked) → Explain → Review → completion_review。
`window_blocked` 与完整已读单元并存，未改名成完整窗口成功；模型仍可使用已经实际获得的完整单元。

### 正式消息身份

- 本机原问题 run `agent_run_b28cae52bcdbce58940b1bf9da3108fdf72adf6fccec0d03`，message `1c75edbd-bf27-5b7b-937e-eaa2c8ba0678`。
- 本机对照 run `agent_run_52cfab12d6ab32e700434bc9b666cc45a10a5bab5d4476be`。
- 中间机原问题 run `agent_run_b01d6dffff3ce7c04fbe03226f903d4f509f9bb78bd0c420`，message `58313983-d163-580e-964b-b8995b7416a5`。
- 中间机对照 run `agent_run_3366eabe5cc2ec0958822f43360f037b0806b1dc5e82279f`，message `42c97655-300a-56c9-a31e-90c663e6dca6`。

四条均核对成功 Review publication = DB artifact；finalizer正文/hash = DB正式正文；历史API同 message 正文及 publication 一致。
本机两次以及中间机对照的网络文本流正文与DB一致。中间机原问题的首次网络流未落盘，不能补造；已核对实际页面和历史重载。
中间机 Chrome 页面实际展开第6页原文；保留对话工具截图。Chrome content.export 不支持，未声称已有独立HTML导出文件。
页面显示不等于医学D审核；脚本只比较真实对象，不评分医学适用性。

## 部署期间的失败，不隐藏

最终边界微调后，单独重建 backend/worker 造成两件连接问题：

1. Nginx 仍解析旧 backend `172.18.0.6`，新容器为 `172.18.0.7`，对照首次UI POST在13:09 UTC收到502，未到模型。
2. Agent Runtime 使用 `network_mode: service:backend`；旧 Runtime 挂在被替换的 backend 网络命名空间中，容器自身 ready 不代表新 backend 能访问8091。
   经正常鉴权API发起的对照在13:12收到 `agent_chat_projection_failed`；直接日志根因为 `agent_runtime_node_unreachable`，不是QFO语义失败。

修正：重建 Runtime 绑定新 backend；`nginx -t` 后平滑 reload。随后从 backend 内实测8091 readyz，再检查代理 health/branding。
原对照通过现有协调/恢复流程使用同一 run，重新接流也沿用同一 client_message_id，未手改数据库、伪造新attempt或覆盖失败记录。
内部API无登录首次只读返回401、浏览器在502后丢失登录状态均单独记录；后续使用既有配置走正规 `/auth/login`，不保存密码/token。

本次未新增平台网络框架；下次应用 overlay 必须按下面顺序完成并测跨容器调用，不能只看三个容器各自健康。

## 验证和复现

以下路径均相对于隔离实现树；原始记录在 `storage/qfo-context-20260911/`，不应随代码提交。

```bash
# 不调用外部模型的局部回归
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend \
 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
 backend.tests.unit.test_qfo_navigation_projection \
 backend.tests.unit.test_agent_controlled_excerpt_native_service \
 backend.tests.unit.test_agent_composable_qfo_integration \
 backend.tests.unit.test_agent_composable_completion_loop \
 backend.tests.unit.test_composable_candidate_reference_protocol -q
# 90 passed
cd agent-runtime
npm run build
node --test dist/test/isolated-review-context.test.js dist/test/terminal-input-budget.test.js
# 38 passed；git diff --check 通过
```

`scripts/qfo_context_replay.mjs` 冻结旧/新函数回放同一持久记录；首次因旧干净树未装ajv失败，已改成借用同一依赖、仅重定位import，未改旧业务函数。
`scripts/qfo_context_diagnostic.py` 只读取指定session相关DB回执/消息；`scripts/qfo_context_verify.mjs` 离线比较Review/finalizer/DB/history/网络正文。
`scripts/qfo_context_smoke.py` 是正常Chat API真实调用，**不是离线测试**；本轮已执行，无自动重复跑模型功能。

## 启动、停用、回退

本机沿用实际服务树内 `scripts/dev/start-local-stack.sh` / `status-local-stack.sh`。
停用本机应用：`scripts/dev/stop-local-stack.sh`，不加 `--infra`，不清数据。
修改前源码/运行资产快照：实际服务树 `storage/qfo-context-rollback-20260911/code-before.tar.gz`；不自动恢复。

中间机在 `/opt/medai-validation`：

```bash
docker compose --project-name medai-os-prod --env-file .env.production \
 -f docker-compose.prod.yml -f releases/qfo-context-20260911/compose.override.yml \
 --profile agent-runtime up -d --no-deps backend worker
docker compose --project-name medai-os-prod --env-file .env.production \
 -f docker-compose.prod.yml -f releases/qfo-context-20260911/compose.override.yml \
 --profile agent-runtime up -d --no-deps --force-recreate agent-runtime
docker exec medai-os-prod-nginx-1 nginx -t
docker exec medai-os-prod-nginx-1 nginx -s reload
# reload后必须验证新worker接管后的 HTTP health/branding，以及backend内8091 readyz。
```

旧 backend/worker 镜像仍保留 `medai-backend:qfo-context-before-20260911` / `medai-worker:qfo-context-before-20260911`，原ID `d6a7805d…`。
旧 Runtime 镜像 `medai-agent-runtime:qfo-context-before-20260911`，原ID `5abd9f91…`。
回退时使用这些既有镜像并遵循同一重绑/代理顺序，不能只回退其中一个进程；无需数据库回退。
停用中间机本次相关应用可用相同 compose 参数执行 `stop backend worker agent-runtime`（本轮未执行停用）。
**不带 overlay 按纯 main 重新部署会丢失本轮修复**；远端main仍是4c676，本轮未推送。

## 剩余事项

- 仍存在模型不必要阅读/无匹配、窗口遇不可读结构的质量问题；未通过增重试/强制充分性掩盖。
- 实際页面另观察到普通Chat解释正文中的两个单波浪线被Markdown识别为删除线；原文卡保持字面正确。该展示问题不属于本轮上下文修复，未把它列为显示完全正确，需单独做范围明确的显示修复。
- 没有重跑历史44/16题，也没有声称长期成功率、全部Skill或医学D通过。
- 没有独立供应商原始网络字节，Host/Harness捕获不冒充它；主/辅助总计费未作本轮验收指标。

结论：**READY（本次已复现的上下文交付路径及中间机连接已修复、原题与补读真实交付）**；不等于全局医学质量或所有长链条均已收口。

## 已验证修改入库阶段（同日追加，发布前核对）

用户随后明确授权提交、合并及正常推送。本节承接上面的实施记录；上文的「未提交/远端仍为4c676」及纯旧 main 部署会丢失修复，是实施完成时的历史状态，不是发布后的状态。

- 发布前再次 `git ls-remote origin refs/heads/main`：`4c6764528f6805cb9b447755391daac1c3d2b821`。origin 为 `https://github.com/SepheTT/yxdp2.git`。
- 完整合入范围：已有 `9aa2f736`（Find 状态与降级投影）、`890c891d`（通用部署接线），以及当前 QFO 上下文/导航投影修复、对应测试、四个复现脚本和本报告。不只合最后一个函数。
- GitHub main 返回 `protected=false`、必需状态检查为空；仓库 webhook 列表为空。已读取的三个 Actions workflow 均为测试，没有生产部署步骤。rules API 因仓库套餐能力返回403，不能将它表述为另一次成功查询。使用正常非强制推送及 `[skip ci]`，不修改规则或工作流。
- 入库前复验：上述90项 QFO测试与前一报告123项读取/部署局部测试合并执行，**213 tests通过**；Node构建及38项上下文/预算测试通过；8个改动shell脚本 `bash -n`、两个新增Node脚本 `node --check`、`git diff --check`通过。本阶段没有重新调用外部模型或执行部署脚本主流程。
- 本机和中间机运行的 Python 工具、Node构建文件均与本次入库版本逐字hash一致（完整hash见前表）。本机正式服务仍来自旧HEAD加已核对的工作区修改，中间机仍为前表overlay镜像；本阶段不重启、不重建，不以新提交SHA冒充原镜像标签。
- 已验证但尚未全量加载的差异：`9aa2f736` 中第九行Find lookahead状态修复和通用部署脚本接线。仓库包含当前运行修复及这两份已验证提交，并不表示两端全部文件/配置/进程已经按新HEAD重新构建。
- 本机3000 Chat、中间机公开Chat均HTTP200；本机8000、容器内backend8000及backend到Node8091健康。本次从中间机宿主直接访问未映射的8000被拒绝、宿主绕公网访问自身域名超时；随后按实际容器网络和本机访问公开域名分别核对成功，未因此修改服务。
- 保留原运行树、主工作区、B1/B1.1、现有main树的未跟踪部署记录及全部原始失败捕获。`storage/qfo-context-20260911/` 不加入提交；不含密钥、实际.env、数据库转储或原始模型捕获。

提交前保留本地回退引用，使用独立干净合并树合入完整候选；最终推送结果与远端SHA以本次实际Git输出为准。已运行的修复入库后，不再需要依赖未入库的这两个QFO文件才能恢复该修复；部署仍须沿用目标环境的正确配置与进程启动顺序。
