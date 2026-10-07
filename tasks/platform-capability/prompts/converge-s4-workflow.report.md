# S4 workflow、逐项调度与导出收拢报告

验收状态：**READY（实现与离线验收通过；真实模型/浏览器验证未执行）**。

工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-s4`；分支：`feat/converge-s4-workflow`；基线 HEAD：`2f656c94775101d14517f94c9aa017a6867a7f36`。用户已批准 2026-10-08 的 S4 实现；遵循 `.codex-out/plan.md` §4 与文末决定，执行器采用现有 Python skill 工具循环。

## 目标与完成条件

workflow 只调度输入、普通 skill、分组/逐项、确定性汇总与输出。病历批量和表格批量共享逐项调度和导出规则；一次判断由子 skill 经 S1 出口核验，包装不再发起模型审核或重新匹配引用。旧节点可读取、渲染和执行，但不能保存成新的流程版本。完成条件是原有平台离线套件、新逐项调度回归、仓库根全量及相关前端检查通过。

已核实的根因是三条路径拥有各自的 admission/cancel/drain 循环，表格单项超时还会持续占用名额；创建目录把旧直接模型/检索/PPI 包装节点同时暴露为新建能力；两种导出各自处理状态和长单元格，并直接返回临时字节。此次收拢这些接缝，不改判断、病历取材或全局模型策略。

## 实现

- `workflow_item_dispatch.py` 是共享逐项调度：每次准入前检查取消/预算，限定活跃名额，中间业务失败不影响后项；控制或持久化错误停止新项并通知全部活跃子项。单项超时请求取消，宽限后释放名额；不会据父任务到期伪造子运行终态。病历、通用表格及普通 V2 iteration 接入它；各自保留原有数据库投影。
- 成功项在入执行器前跳过，续跑沿用原始父预算时钟、固定输入和精确 child。表格在启动 child 前保存身份；恢复拒绝尚活跃/缺失的 child，避免并行重做。超时尚未停止的项仍在父结果中列为未完成。普通 iteration 失败位置保留空值和逐项状态，避免对象索引错位。
- 新流程目录/画布/创建工具只允许通用节点。直接 `llm`、`knowledge_retrieval`、`grounded_structure_extract`、`external_action` 节点及旧 PPI 表格配置被递归禁止新建/保存/发布；旧 registry/executor/schema 保留。外部操作继续作为普通 skill 的共同工具权限。固定 PPI 导入脚本在任何资产创建/绑定前拒绝旧链，防止留下孤儿草稿。
- 通用表格入口须明确选择一个已发布单对象 skill 的精确版本；创建助手生成表格输入与分组 → 逐项调用该 skill → 展示子结果 → 输出。确定性计数/拼表保留通用操作；生成新判断必须调用另一个 skill。前端保留旧图的展示合同，并隐藏旧节点的新建选项。
- `batch_export_presentation.py` 统一中文状态、工具名称、出处、未完成范围及长单元格组织；两种 Excel 导出只是保存结果的格式渲染器。超长内容通过工作簿内“完整内容”分段保存，原单元格软截断并链接；公式形状文字按文本保存。病历汇总同时包含工具记录和未完成范围。
- 两个导出接口复用现有 artifact 文件校验/持久化收据/登记/下载门，追加内容寻址的文件索引，不改变输出结果、子依据或任务状态。下载重新检查病历/表格的源权限，旧登记文件不能绕过撤权。

## 测试

所有后端命令从仓库根运行，`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/converge_s4_20261008_test`，为本任务新建的隔离 `_test` 库；使用已有主工作树 Python 虚拟环境。测试 bootstrap 禁止真实网络模型调用，启用 mock，不读取 `.env`。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/converge_s4_20261008_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
scripts/acceptance/run_platform_acceptance.sh

TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/converge_s4_20261008_test \
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/s4-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py'

cd frontend
npx tsc --noEmit
npm run test:workflow
```

- 基线平台套件：180 项通过。
- 收拢后平台套件：233 项通过，失败/错误/跳过均 0；新增表格不合作执行者超时保留范围用例后，最终套件 **234 项通过，失败 0、错误 0、跳过 0（32.713 秒）**。
- 首轮仓库全量：13,014 项，33 失败、57 错误、114 跳过；主要是旧创建测试仍要求直接模型/PPI 链可以新建，已按新建与历史执行两个边界修正。没有靠放开生产校验使测试通过。
- 创建助手专项：162 项通过。最新通用表格/调用 child/创建试跑专项：54 项通过；涵盖真实数据库落盘、S1 floor 权威、中间失败、精确版本、取消/恢复以及超时不合作执行者。长需求创建试跑额外断言两项均成功展示 child floor，防止父 success 掩盖所有对象失败。
- 前端 `npx tsc --noEmit`、`npm run test:workflow` 均通过；后者包括创建需求 DOM、批量/表格精确 reviewer 选择、旧图兼容、表格 DOM 与相关 skill 平台回归。
- 导出专项最终复核：22 项通过（4.115 秒）。最终仓库全量：**13,028 项，失败 0、错误 0、跳过 114（579.701 秒），退出码 0**。这 114 项没有获得本次执行证明，不能算作通过的真实验证。日志：`/tmp/s4-full-last.log`、`/tmp/s4-offline-last.log`、`/tmp/s4-export-last.log`、`/tmp/s4-latest-target.log`、`/tmp/s4-frontend-last.log`、`/tmp/s4-typecheck-last.log`。

## Claude 真实验证步骤（本次未执行）

真实模型验证另行执行。只使用平台当前已合格且非禁用的模型；不得使用/配置 MiniMax 或其 provider。先记录资产、已发布版本、child 精确版本、输入哈希、运行 ID 和冻结快照，再看结果。不要把页面显示成功当作依据核验通过。

1. 打开表格 skill `e5ee5866-bc02-4cf2-abf2-6ae51548576f` 和病历批量资产 `a24a56ef-2498-4951-bf1b-404a53a15af1`，读取当前图、已发布版本与冻结 child。若仍是历史链，仅验证可读可运行；S4 不对这些资产迁移、改写或发布。新路径验证使用隔离的新草稿，选择相同普通 child 的已发布精确版本。
2. 表格确认 sheet/列对应/分组预览，准备至少三个对象；病历批量选择至少三份已固定版本的就诊。选择其中同一对象，给直接 child 和批次 child 相同材料与专业要求。比较 S1 `result_submission`、逐项 floor verdict/gap reasons/出处身份，不要求不同模型调用的答复文字相同；确认 wrapper 仅展示 child 核验结果，没有额外模型判断/引文重匹配。
3. 在受控测试输入中让中间对象失败，核对后项仍启动；查看数据库和页面逐项状态以及未完成范围。控制故障不能被当作单项业务失败吞掉。
4. 子项执行期间取消父任务。核对取消后的 child 创建时间，不得再准入新项；确认活跃 child 收到取消信号。父到期/取消后继续观察子状态，不能把尚 running 的 child 算 stopped。子实际终止后恢复，成功 child 的 run ID/attempt 不变，未完成项可重试；修改输入或尝试切换 child 版本必须拒绝续跑，另建任务。
5. 对两类批次导出 Excel：逐份/逐对象结果、原文出处、未完成范围、工具记录与页面对应同一已保存投影；普通状态和工具名中文可读。使用超 32,767 字单元格，点链接能在“完整内容”读到全部分段。确认导出 artifact 有现有校验/持久化收据，下载可打开且不产生新核验。
6. 用另一个无权限账号或受控撤权检查运行详情、导出接口及已经登记的 artifact 下载均拒绝；不得只验证新导出端点的权限。

## 边界

Now：上述 S4 实现和离线验收。Later：Claude 真实模型/浏览器验证；S5 存量资产迁移；S6 退役旧执行代码。Not needed：改变 S3 病历取材、添加服务/平台协议、改变全局模型/部署策略、新增外部写入。

本次未重启服务、未调用真实模型、未修改主库资产、未 commit/push。`.codex-out/` 用户提供资料保留；前端使用已有依赖的忽略软链接。全量测试的可选/外部依赖跳过须按最终数量披露，不能当作真实验收已通过。
