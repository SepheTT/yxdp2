# 当前七文件与部署通用接线收口

日期：2026-09-11。初次收口结论：**READY（代码与局部验证收口）；当时未提交、未推送、未部署。** 后续本地提交阶段见文末，以下保留初次收口记录。

## 起点与保留

- 基线 HEAD：`4c6764528f6805cb9b447755391daac1c3d2b821`。
- 原七文件所在运行树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-medical-kb-main-integration-20260909`。
- 收口树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-find-deployment-closeout-20260911`。
- 分支：`codex/find-deployment-closeout-20260911`。
- 从同一 HEAD 完整带入原七文件的 186 additions / 11 deletions，再在收口树修复。原运行树热重载开启，故未直接修改该树；结束时逐字比较原树完整 tracked diff，确认与本轮起点相同。原树未跟踪历史捕获、证据及其他 worktree 保留不动。
- 部署参考：main-local 树的 `tasks/middle-machine-deployment-20260911/deployment-only-wiring-4c676452.patch` 与附带 frontend Dockerfile。仅提取通用逻辑；未复制该目录中的专属 env 写入脚本、OCR 地址、旧镜像/离线 seed Dockerfile 或密钥。

## 本批实际修复

### 1. Find 状态归因与现有结构遗漏事实

`document_source_reading_service.find_bound_units` 最多检查八行，却把第九行 lookahead 纳入“是否全部被结构过滤”的分母。固定证据下，九个不支持/缺上下文表格命中会在已消耗字节为零时误报 budget_exhausted。该计数问题在 HEAD 的 unsupported 分支也存在，并非全部由本批表格遗漏分支新引入。

现在以实际检查窗口分类，只有真实预览无法放入预算时才能判定预算耗尽。已获得的有效 match 保留；`has_more/truncated` 继续记录不完整，`continuation_available=false`、`absence_inference_allowed=false` 不变，不宣称具备分页或资料不存在。

保留原七文件的结构遗漏处理：Find 对 `table_row_context_missing/invalid` 只跳过导航行并计数，不发放该行的 Open ref；其他身份错误仍抛出。聚合和公开结果透传 `structurally_unusable_unit_count`。没有放宽 Open/发布核验，没有药名或关键词特例。

### 2. 降级投影保留安全页原文

保留原 builder 修改：已进入 table_page_safety 降级模式时，不再把 table-local search_extra 混入 search_context。与现有 validator 的“无语义上下文、无 parent、unresolved”合同一致。保留安全页表格原文；没有取消 Markdown/HTML 文本覆盖率检查，没有把导航上下文当证据。

### 3. 通用部署接线

- Compose 加入**已有** `document-distillation-worker`，复用 `medai-worker` 镜像、原 ARQ 类、数据库/队列和 storage，非新解析框架。
- 接入 fast deploy 的重启集合及实际分发循环、普通 deploy 的服务/镜像/状态列表、backup/restore、healthcheck/post-deploy/smoke 列表；未运行这些脚本的部署主函数。
- 同一备份/恢复写入者列表还补入原先遗漏的 external-worker，不再让该既有写入者游离于相应停写/恢复列表。
- Compose 透传 QFO、表格隔离、文档队列身份和超时参数，默认值保持当前代码合同。环境专属 runtime ID 留空，保留 legacy 队列兼容；启用或切换队列身份仍是部署操作，不由本轮执行。
- 前端三个 NEXT_PUBLIC 开关进入 Dockerfile build stage；fast deploy 和离线 build 实际 docker build 命令均传入，默认 false。仅改变 runtime env 不能修改已编译前端，模板/部署说明明确要求重建。
- backend 最终镜像补入现有进程身份取证依赖 procps/lsof；fast deploy 补传现有 YXDP2_GIT_COMMIT 参数。未改进程身份核验合同；PID 核对须在所属容器内完成，未宣称跨容器 PID 或镜像实际加载已验证。
- backup retention 按目录实际 mtime 排序，使用现有 Python 依赖及 NUL 分隔，兼容 Linux/macOS 与含空格/换行的目录名。不使用旧补丁中的 GNU find 专属 `-printf`。
- `.env.production.template` 和 `docs/DEPLOYMENT.md` 同步接线说明。只改模板，未访问或改写实际配置。

## 验证与失败记录

1. 先加 Find 边界测试，修复前 30 tests 中出现三处失败：九行 figure、九行缺上下文 table、九行过滤窗口均误报 budget_exhausted。修复后原有正例、真实预览字节不足、八条完整窗口、混合遗漏、内容 hash 篡改等固定测试通过。
2. 部署局部测试首跑发现 post-deploy 服务列表重复插入同一 worker，导致两项失败；去掉重复项后通过，未改为接受重复、未删断言。
3. 最终下列九个模块共 **123 tests，0 failure / 0 error / 0 skip**：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-find-deployment-closeout-20260911
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_source_reading_service \
  backend.tests.unit.test_document_rag_vnext_builders \
  backend.tests.unit.test_medical_structure_evidence_v12 \
  backend.tests.unit.test_document_deployment_closeout \
  backend.tests.unit.test_external_worker_deployment_wiring \
  backend.tests.unit.test_feature_flag_deployment_wiring \
  backend.tests.unit.test_agent_runtime_production_wiring \
  backend.tests.unit.test_reranker_offline_deployment \
  backend.tests.unit.test_ocr_adapter_deployment -q
git diff --check
```

新部署测试执行真实 shell 函数，Docker/等待边界替换为无副作用记录；执行真实 Docker Compose CLI 配置解析（干净构造环境、`--env-file /dev/null`），覆盖默认与显式覆盖。八个改动 shell 脚本逐个 `bash -n` 通过。备份保留测试只创建、删除自身临时目录，未操作实际备份。

上述结果证明代码合同、脚本分发和配置展开；**不证明**容器镜像已成功构建、worker 真正消费任务、真实上传/解析/检索端到端成功或模型/医学语义正确。未运行 E-real、CI、部署、数据库迁移或全部历史测试。

## 运行服务与交付范围

- 本轮只读检查：3000 HTTP 200，frontend PID 9644，cwd 为原运行树 frontend；8000 health 为 ok，监听父进程 PID 9295，cwd 为原运行树。
- 未调用 stop/start/restart、未更新服务源码、未写数据库、未调用模型；服务继续运行。没有把本收口树当作已加载版本。
- 当前收口变更包括原七文件、其 Find 边界测试增补、通用部署 Dockerfile/脚本/配置模板/文档及独立局部测试。完整差异需同时查看 `git diff HEAD` 和 `git ls-files --others --exclude-standard`；新增测试与本报告尚未跟踪，不可只导出 git diff 后漏掉。
- Now：代码和局部验证已收口，保留当前未提交成果。
- Later：另行授权提交/合并后，再在目标环境构建部署并验上传→解析→启用→检索→Chat；本轮没有实施该阶段。
- Not needed：旧实验整包迁入、服务框架重建、配置自动启用、外部模型重跑、工作树清理。

## 本地提交阶段（同日追加）

用户明确要求“把有价值的修改都先提交”。范围限定为本次已收口的原七文件及通用部署接线，不把其他 worktree 的未评定实验或原始捕获打包提交。

- 第一份提交：`9aa2f736`，包含六个源码/测试文件中的 Find 状态、结构遗漏事实及降级投影修复。
- 第二份提交：其余部署接线、部署回归测试、配置模板和本报告一并提交；无需再次复制原始中间机目录。两份提交位于 `codex/find-deployment-closeout-20260911`。
- 提交前重新阅读差异和新增文件，九个模块 **123 tests 再次全部通过**，`git diff --check` 通过。没有跳过失败或改动业务预期。
- 原运行树的 tracked diff SHA-256 在提交前为 `656a65b17d2472f44935bf11811b4c77f866d1d18a2693e3a808efbc2f37739f`（`git diff --binary | shasum -a 256`），其 HEAD 为 `4c6764528f6805cb9b447755391daac1c3d2b821`；不在本阶段切换/清理原工作树。
- 本阶段仅本地提交；不推送、不合并 main、不触发 CI、不更新运行服务。容器构建及真实部署业务链仍未验证。后续合入或部署需要对应授权。
