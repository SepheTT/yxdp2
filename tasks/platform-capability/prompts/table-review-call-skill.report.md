# 表格逐对象调用已发布单对象 skill（#709）

状态：**READY**。本地实现与 mock/离线验收完成；真实业务验证步骤见下文。基线 HEAD：`5b5248656`，分支 `feat/table-review-call-skill`。

## 目标与接线依据

目标：`user_table_review/v1` 的每个对象调用用户指定的已发布单对象能力，让该能力自己决定检索次数和工具；表格宿主只负责对象边界、证据底线、持久化与汇总。完成条件：严格限定的新旧两种图均可编译；子调用、结论提取、失败隔离、伪引用降级、2–4 并发和合并标题表头识别通过 mock 验证；根目录全量和前端检查通过。

已在实现前读取 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 及能力来源索引；本次用户已经明确确认接线和直接实现，因此没有重复请求确认。

- 复用：`general_workflow_v2_registry.py` 的 `skill` 节点与 `general_workflow_v2_executors.py:exec_skill`。发布版本、权限、输入合同与版本冻结仍由现有 resolver/child runtime 控制。
- 扩展：`user_table_review.py` 的受控组合、结果合同和对象调度；编辑器的逐对象审核者选择；表头推荐。
- 不新建业务 skill、知识文档、规则、共享检索器或 Pi 路由。判断标准由用户已发布的子 skill 定义；平台只接通既有 skill 工具循环。硬判范围由子 skill 及用户声明的结论词表决定，未交付来源的问题判断只能需人工。
- N/A：clinical method preset、规则集合创建、平台服务或部署策略变更。本任务是通用表格宿主接线。
- 库存：现场读取 package/template 目录，并通过只读 API 查询产品、skill、指定版本、知识绑定和 V2 resource catalog。用户指定 v2 的实时事实：skill `692e994d-6b27-4b77-804c-8bf8edc9a3b0`，发布版本 `74214755-744f-4bec-8252-5e46e72aea09`，runtime `default`，自由文本输入，resource catalog 为 callable；当前绑定 **4** 份文档。旧 8 份文档的验证记录不当作 v2 当前库存事实。
- v2 发布说明现场包含“第一行只写：总体结论：合理 / 不合理 / 需人工（三选一）”，与默认提取合同相符。

## 已实现

1. 逐对象 body 严格为 `render(template_transform) → judge(skill) → result(table_review_result)`。同组全部行、所有用户字段、重复值和空值逐行传入；选择的能力使用自己的知识绑定。子运行不接收整表附件，避免绕过当前对象边界。原 `knowledge_retrieval + llm` 组合继续兼容。`qualified_definition` 用执行定义 hash 校验精确组合，拒绝旁路输出、改引用、额外步骤和大于 4 的并发。
2. 结果节点默认按“总体结论：X”一行提取；`result_format.conclusion_label` 和 `result_format.verdict_map` 可配置。缺失、未知或冲突结论需人工。完整子输出保存在 `child_output` 和结果理由中，逐项理由、原文引用及用户格式不截断成另一轮模型判断。
3. 只接受子运行持久化的 `knowledge_grounding.sources`：验证父子关系、精确 skill/version、来源回执 seal 与 `origin_run_id`；复用子运行的 rejected citations 和已有文本引用审核。无真实来源、篡改回执、跨运行来源或伪引用均需人工。表格不把子来源重新映射成整段 KB chunk，不要求父表格 skill 重复绑定子 skill 的文档。新 default 检索回执写入现有 `origin_run_id` 字段。结果读取/导出仍复查来源文档权限。
4. 默认并发 3，可设 1–4，总量 60。每对象独立 context/ledger，480 秒对象预算；接回现有节点超时调度，default 子循环在模型/工具边界检查停止。超时后取消转发给子运行，迟到输出不能覆盖对象结果。对象失败不终止其他对象，表格输出 `batch_status=completed_with_failures`。滚动调度复用现有心跳/日志排空，避免长表被 stale janitor 提前回收。
5. “重跑失败对象”复用 `POST /api/v1/skill-runs/{run_id}/continue`：保留成功对象，只重试未成功对象，每对象最多 3 次；重查输入与冻结的子 skill 依赖，子运行仍在 running/queued 时拒绝重叠重跑。
6. 创建助手入口保持现有草稿生成；按本次要求允许的最小方案，在草稿编辑器的“逐项处理”步骤新增“逐对象审核者”选择。选择已发布单对象 skill 后自动切换完整受控组合、文本输入映射和默认并发。内部“调用能力”步骤也可更换能力。结果节点提供结论标题/词表设置。
7. 表头 inspect 跳过整表合并标题；从纵向/横向合并结构识别两级表头，以最后一级非空名称为列名，同名叶节点必要时拼接上级。
8. UI、Excel 都保留子运行 ID、发布版本、工具调用和真实来源回执；子运行可点击回查。

## 已执行验证

- 修改前：通用表格原有 24 项测试通过。
- 最终相关后端：`test_user_table_call_skill`、`test_user_table_review`、`test_table_review_pg` 共 **69** 项通过。新增测试覆盖精确版本冻结与输入合同、受控图准入、子调用、完整文本/自定义词表提取、真实 mock 工具循环多次自主检索、失败隔离与重跑、伪/篡改/跨运行引用、2/3/4 并发、超时隔离、长表心跳、合并标题与重名末级表头。
- 首次全量发现项的定向重验：节点合同快照、旧 PPI 预算、患者报告保存和新子调用共 **47** 项通过（`/tmp/table-call-skill-full-closures.log`）。
- `npm run test:workflow` 通过，包含新增 `npm run test:table-review` 两个 DOM 测试：选择发布能力、版本 pin、文本映射、结果词表、子运行链接和失败对象重跑。
- 前端最终 `tsc --noEmit --incremental false`：通过（`/tmp/table-call-skill-tsc-final.log`）。
- 最终根目录全量：**12,907 项，114 skipped，OK**，耗时 557.403 秒；进程 exit 0。隔离连接日志记录的 7,604 次连接全部指向 `table_call_skill_release_20261007_test`；被阻止的非本地网络尝试日志为空。首次全量暴露的节点配置快照和旧 PPI 简化上下文字段访问已经修正；既有患者报告测试出现一次随机 UUID 含 `999` 的误报，未改其业务/测试。最终重新执行全量。测试隔离日志：`/tmp/table-call-skill-release-isolation/`；完整输出：`/tmp/table-call-skill-full-release.log`。
- 真实工作表只读 inspect：`header_rows=[2,3]`，`data_start_row=4`，18 列（序号、处方日期、处方号、患者ID、性别、年龄、科室、医生工号、诊断、通用名称、抗菌药等级、规格、数量、包装、剂量、给药频次、给药途径、金额（元））；标题不在字段中。没有复制该文件或其患者内容入仓库。

根目录执行命令（复用主 checkout 的 Python 环境，代码来自本 worktree）：

```sh
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/table_call_skill_release_20261007_test \
TEST_ISOLATION_REPORT_DIR=/tmp/table-call-skill-release-isolation \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-tableskill/backend \
PYTHONPYCACHEPREFIX=/tmp/table-call-skill-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py' -q
```

测试 bootstrap 强制 mock、忽略 `.env`、隔离存储、使用新的 loopback `*_test` 库和测试专用 Redis，并封锁外部网络及应用 Redis/Qdrant 端口。前端依赖通过被 gitignore 的 `frontend/node_modules` 链接复用主 checkout；未安装或改动共享依赖。

## Claude 接手后的真实验证步骤（尚未执行真实模型验证）

此 worktree 未部署、未重启。先确保接手环境加载本分支代码，再执行下列步骤。下面涉及真实模型调用，由 Claude 按用户真实验证授权执行；本次实现阶段没有执行。

### UI

1. 打开创建助手，选择“核对独立表格”，生成/保存草稿；或打开现有未发布表格草稿 `e5ee5866-bc02-4cf2-abf2-6ae51548576f` 的 V2 编辑器。
2. 选择顶层“逐项处理”步骤 `review_objects`，在“逐对象审核者”选择 **PPI处方点评（药师版v2）**。这会生成 `render → judge（调用能力） → result`，并固定：
   - `skill_id=692e994d-6b27-4b77-804c-8bf8edc9a3b0`
   - `skill_version_id=74214755-744f-4bec-8252-5e46e72aea09`
   - `input_mapping.input={scope:node,node_id:render,output_key:text,path:[]}`
3. 同时处理数设 3（必要时 2 或 4）。打开内部“核验表格结论”，保留结论标题“总体结论”、词表“合理=合理 / 不合理=不合理 / 需人工=需人工”（每行一条）。若所选业务 skill 用别的词或标签，在这里明确设置。
4. 保存并做完整流程测试。上传用户原始文件 `~/.yxdp2/ppi-batch2-20261007/2026第一季度PPI处方测试集_50张.xlsx`；确认推荐表头 2,3、数据起始 4，将“分组键列”设为 **处方号**。预览应为 50 个对象；每对象包括同处方全部药品行。勿按每个药品行当作单张处方。
5. 先检查若干具有明确问题的对象，确认子运行实际多次调用 `search_skill_kb`，依据来自该子运行返回记录；表格总体结论应与子输出第一行一致。再对完整 50 张做 Claude 的真实正/负对照。不要把 mock 通过或此前“45 张漏判 0”记录写成本次新路线的真实结果。
6. 在结果中点子运行 ID，核对工具调用、出处与原文；导出 Excel 核对同样的子运行/版本/依据字段。针对未提供真实来源或伪引用的对象，表格应需人工。针对子运行失败/超时的对象，其他对象继续且有保存结果；待子运行终止后点击“重跑失败对象”，成功对象的 attempt 和子运行 ID 应保持不变。
7. 用户核对业务质量、完整试跑并满足现有发布门后，才发布表格 skill。实施、真实试跑、发布是不同阶段；本次没有修改任何实时草稿/发布资产。

### API / 精确图配置

可以通过现有 draft autosave 接口修改表格草稿（需要先 GET draft 取得当前 etag，保留其他用户设置，不伪造发布/test proof）。最短生成图的方法：

```python
from app.services.user_table_review import definition
workflow = definition(
    '保留用户对表格分组、展示与输出的说明',
    reviewer={
        'skill_id': '692e994d-6b27-4b77-804c-8bf8edc9a3b0',
        'skill_version_id': '74214755-744f-4bec-8252-5e46e72aea09',
        'input_key': 'input',
    },
    max_concurrency=3,
)
```

然后依次调用 table-review inspect/preview；正式发布后的运行调用 `POST /api/v1/skill-runs/table-review/start`，传入用户确认的 mapping 和 preview 返回的 material_hash；用 `GET /api/v1/skill-runs/{parent_run_id}/table-review/summary` 回查，关注每项 `child_run.run_id`、`child_run.skill_version_id`、`child_run.source_refs`、`tool_calls`、`result.verdict`、`result.child_output`。失败项重跑使用 `POST /api/v1/skill-runs/{parent_run_id}/continue`。

## Now / Later / Not needed

- Now：本次受控子 skill 接线、证据底线、失败重跑、并发和表头修复已完成。
- Later：Claude 按上述步骤做真实模型/业务正负对照；用户核对后决定发布。
- Not needed：新增 agent runtime、检索器、数据库表、全局模型策略或平台协议；这些不进入本次改动。

## 边界

没有真实模型调用、服务重启、commit/push，没有读取或打印 `.env`，没有选择/配置被禁模型。用户既有 `.codex-out/` 未修改。真实业务漏判率与吞吐需由上述 Claude 真实运行验证，本次 mock 证明的是接线、隔离和证据底线。
