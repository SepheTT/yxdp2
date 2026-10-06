# #712 首次真实整表失败修复

状态：READY。两处问题已复现并修复，定向与仓库根全量验证完成。

## 目标与边界

在 `fix/table-call-skill-real`、基线 `2901aefc5adafdcad8ba52c6d71cee47fe3b81f8` 上修复已有表格 call-skill 运行轨。完成条件：并发 3 的 50 对象回放全部到达终态；单对象失败、初始化异常不阻断后续对象，失败项可独立重跑且保留原因；真实子运行来源可通过核验，伪引用降为需人工；逐项拆分 finding；定向与仓库根全量验证完成。

不创建或改写 skill 资产、版本或接线定义。本任务修复已有运行轨，不执行新的 skill 创作／接线流程。不调用真实模型，不重启服务，不 commit/push，不读取或打印 `.env`，不配置模型或 provider。原有 `.codex-out/` 保留。

## 已独立核实的因果链

只读连接本机 `pharmacy_review`，首先 `SET default_transaction_read_only=on` 并提交；之后仅 SELECT。

- 父运行 `9959ed02-7f09-4dc7-87d9-29c57f1eb261`，50 对象：2 success、1 failed、47 pending；父状态 failed，execution 阶段 `workflow_node_failed: 该步骤执行失败`。
- `.codex-out/backend-err-excerpt.log` 的 rich 折行 traceback 最后落到 `user_table_review.execute_items` 协调器心跳取连接，`PoolTimeout: couldn't get a connection after 5.00 sec`。子 skill 持有连接执行期间，心跳再向同一池借连接，异常从 iteration 冒出。对象的 running 状态初始化和 invoke factory 也在原隔离 try 之外。
- item 0 的真实子输出首行“不合理”，含 8 个编号检查；子运行 `57b2e63a-eeab-4b2c-90f0-389164c726a8` 的 grounding audit 无 rejected citations、served 39、adopted 4；父记录额外生成 `child_visible_citation_rejected`，使整项降为需人工。
- 真实输出含“本次知识库检索未返回《质子泵抑制剂审方规则专家共识》…”及“未直接用于本项判定”的说明。父侧将这类缺口／未采用说明当成 affirmative citation，又只用 adopted sources 核验全文；真实工具交付与引用采纳不是同一集合。
- 旧工具日志仅保存 `result_preview[:500]`，不能用截断片段重建完整交付证据。历史记录只能回放其已有 sealed adopted sources；新表格子运行需保留 sealed served sources。

## 修复

1. 协调器心跳使用已有 control connection，不在并发子运行期间额外借连接。对象 running 初始化、invoke factory 与执行均进入对象异常边界；失败终态与可读 `safe_reason` 原子落库，attempt history 保留原因。重跑继续复用已成功对象，仅执行失败／未完成且未耗尽次数的对象。
2. 表格子运行单独开启 `_table_capture_tool_receipts`，将真实 registry 的 `receipt.to_public()` 保存在私有 `knowledge_grounding_audit.served_sources`。正常运行的 public adoption projection 不变，不采用模型输出或截断工具 preview 伪造回执。
3. 核验子运行 parent、skill、冻结版本，以及每条回执签名、origin、excerpt。子来源保留在子 ledger，不导入父 KB 账本。
4. 按编号且带标题分隔符的检查拆分 finding，保留该检查自己的结论、理由和匹配出处；无可识别检查时整体一条。保留完整 `child_output`。
5. 逐检查核验 affirmative 文档／页码、source marker 和显式原文；明确“未返回／未直接用于判定”的文档说明不作为引用。伪标题、伪页码、伪引文、未知 marker、外来／篡改回执仍降为需人工。

该层核验来源是否真实交付，沿用用户指定的底线，不另行推翻子 skill 的临床判定或改写其规则。没有明确引用定位的检查保留本对象的真实子运行来源作为回放依据；来源真实性不等于宿主另做临床蕴含判定。

## 复现与验证

- 基线回放：在独立进程内加载 `git show HEAD:backend/app/services/user_table_review.py`，不改磁盘生产文件；旧 execute_items 的包装仅忽略新增 control_conn 参数。三项回放为 **1 failure + 2 errors**：真实持久化文本从不合理误降需人工；初始化取连接 PoolTimeout 越过对象边界；协调器心跳 PoolTimeout 越过迭代边界。日志 `.codex-out/table-real-tests/baseline-replay.log`。
- 真实文本与来源回放 fixture：`backend/tests/support/table_call_skill_real_replay.json`，去掉患者标识前言和历史 HMAC；测试在独立 `_test` 库重新创建子运行，并用测试签名重新封装同样的文档／页码／摘录。未克隆生产库；仅回放去标识文本与来源投影，未声称验证生产 HMAC 或完成真实模型整表重跑。
- 定向：**103 tests / OK**，包含 call-skill、generic table、PPI ledger、prompt grounding。日志 `.codex-out/table-real-tests/focused.log`。
- 并发 3 的 50 mock 子运行：两个对象分别模拟失败和未预期异常，48 success、2 failed、0 pending，父运行完成并标 completed_with_failures。另一个 50 对象回放注入初始化 PoolTimeout 和 callback RuntimeError，全部到终态；重跑仅调用两个失败对象，其余成功项保留。
- 包含并发 2/3/4、timeout、success 保留、独立重跑、伪标题／页码／引文、未采纳但真实交付的回执、篡改／外来回执与历史输出 8 项拆分。
- 私有回执持久化 smoke：表格子运行持久化 sealed served receipt，以及普通 runtime 不增加此字段，两项 PASS。日志 `.codex-out/table-real-tests/receipt-persistence.log`。
- 仓库根全量：**12,914 tests / OK (skipped=114)**，即 12,800 成功、114 跳过、0 failure/error；耗时 557.466 秒，进程 exit 0。日志 `.codex-out/table-real-tests/full.log`。跳过项为仓库既有前置条件／退役合同等，不能计作通过。
- HMAC proxy：**3 passed**，日志 `.codex-out/table-real-tests/proxy.log`。
- 无前端改动，前端类型检查与相关测试不适用。

定向使用新库 `table_call_skill_real_20261007_test`；根全量使用另一新库 `table_call_skill_real_full_20261007_test`。测试 bootstrap 忽略实际 `.env`、启用 mock、阻止外部网络及应用 Redis/Qdrant 端口，使用临时存储和测试专用 Redis。全量隔离日志仅出现 `table_call_skill_real_full_20261007_test`；`nonlocal-attempts.log` 为 0 行。`git diff --check` 通过，HEAD 未变。

根全量命令（仓库根执行）：

```sh
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/table_call_skill_real_full_20261007_test \
TEST_ISOLATION_REPORT_DIR=/tmp/table-real-full-isolation \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-tablefix/backend \
PYTHONPYCACHEPREFIX=/tmp/pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

## 限制与停止条件

- 对象失败隔离不掩盖持久化终态失败：数据库持续不可用、attempt CAS 冲突仍停止执行，避免伪造“已保存成功”。父取消／总预算保留全局终止语义。
- 未覆盖运行中的代码热更新或实际模型重跑；现有服务未重启，真实失败运行及 skill 草稿／发布版本未写入。
- 来源真实性修复、对象隔离与逐项投影是本次范围。子 skill 自身规则修订、临床内容再评价、连接池全局扩容均不加入本次。
