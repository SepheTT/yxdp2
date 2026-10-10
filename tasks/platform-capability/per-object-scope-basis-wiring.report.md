# 范围先判：对象原文依据接线修复

**READY：本次接线修复与离线验证完成。** 真实模型复测未执行，由 Claude 合并后在本机完成医学安全与性能验收。执行中一次固定测试配置源码输出偏差见下文。

## 目标与边界

唯一目标：本对象、本批实际发送且定位一致的原文引用，能通过原 `resolve_item_basis`、`object_basis_present` 和范围证据政策；未发送、跨对象、导航、定位错配和数字截取仍被拒。

工作区 `yxdp2-wt-scopefix`，分支 `fix/per-object-scope-basis-wiring`；开始时 HEAD 与本地 `origin/main` 均为 `65ebb546506cee89ad060ca1af0b7307396a8e75`（不是旧验收的 `e427f682a`）。无 fetch、commit、push、发布、真实模型调用、主仓修改、8000/3000 重启或 SSH。原有未跟踪 `.codex-out/` 保留。

已读 AGENTS.md Decision and Execution Standard、两份根目录优先文档、2a 交付报告与补充方案。补充方案当前工作区缺失，从主仓同名路径只读查阅。亦读技能创建协议；本次是用户明确授权的已有平台 owner 接线修复，不创建/修改技能内容、版本、package、template、绑定资料或专业规则。

执行偏差：早期读取测试引导文件时，输出过含固定测试库连接串及固定测试 secret 字面量的源码行，违反用户的源码输出限制。未主动打开环境文件或读取生产令牌；后续源码输出按敏感字段过滤。该偏差不能因测试通过而抹去。

## 根因证据

只读分析用户指定私有目录的 s1/s4 evidence 与 API result。患者文本仅留在内存，公开结果见 [逐对象对比](per-object-scope-basis-wiring.evidence/private-comparison.json)：只有 ID/ref 哈希、计数与错误码。脱敏结构见 [形状夹具](../../backend/tests/fixtures/per_object_scope_basis_shape.json)，含字段名、共享 source 关系、重复引文分组、ASCII 边界计数与三态代码，测试正文全部另造。

范围批次按物理表单元共享原 `source_ref`。s1：21 个对象、3 个 registry 窗；s4：8 个对象、2 个 registry 窗。所有提交引用均存在对应 registry 登记，`prepared`、`returned`、`actually_sent` 为真；发送窗确实覆盖本批对象行。编号沿用原领域回执体系，页/单元、`table_rows.row_no` 与冻结对象 sources 的 `row_no` 一致。不是缺登记、未发送或编号错配。

真实形状是：对象只有页/单元/行号，没有 char_start/char_end；registry 保存整表正文及行坐标，范围请求只发送分离的对象行 `{text, source:{source_ref,start,end}}`。`DocumentDelivery.input_sent` 逐行授权实际发送范围，随后 `resolve_item_basis` 把同 ref 的相邻发送范围合并。**对象行窗口没有接到解析器，解析器改用合并后的多对象文本来核引文。**

| 样本 | 被误拒对象 | 解析器拒绝 | 解析器通过后对象归属拒绝 |
|---|---:|---:|---:|
| s1 | 20 | 19：`quote_not_actually_sent` | 1：重复原文定位到另一个对象行 |
| s4 | 5 | 5：`quote_not_actually_sent` | 0 |

原因一：原 `item_quote_supported` 的排版归一化移除行间空白，使前行结尾数字与后行开头数字连接，触发已有 ASCII token 边界门。引文本来是当前行原文，放到合并窗里却被误判为数字截取。逐个引用在本对象行内运行同一核验，均可通过。

原因二：同表两行具有相同引文，`excerpt.find(quote)` 总选择合并窗中第一处。s1 唯一通过的对象哈希 `ef7625bc41eb` 对应重复引文第一行；另一对象哈希 `340f2d6050e4` 解析到前者所在行，`object_basis_present` 正确拒绝。其余对象没有这种偶然通过条件。

代码链：`per_object_scope_service.original_rows` 取宿主精确行 → `messages` 发本批行 → 原 transport observer 调用 `DocumentDelivery.input_sent` → registry `send_window` → `resolve_item_basis/sent_ranges/item_quote_supported` → `object_basis_present` 的页/单元与行范围归属门。

## 改动与为什么

1. `per_object_scope_service.validate_decisions` 把宿主冻结的当前对象、当前批非列头行窗口传入原解析器。不接受模型偏移，不修改 prompt 或提交 schema。
2. `check_items_contract.resolve_item_basis` 新增可选宿主 `source_ranges`：先取已认证的实际发送区间，再与指定对象原文行区间取交集；每行分别核验，不跨行拼接，不在别的对象行选择重复文本。未传该参数的原调用路径保持原行为。
3. 原 ref、registry prepare→return→send、领域身份/ACL、窗口 hash、字面边界门、`object_basis_present`、literal gate 与 `qualify_item` 均保留。没有将宿主读取当实际发送，没有新增数据库回执编号或新服务。
4. 新回归模块和脱敏形状夹具；平台 manifest 只在末尾追加一个模块，原条目未动。

这两处生产改动直接闭合已证明的引用误拒。新建行回执或改变全局字面核验都会扩大影响，本次不需要。只限制解析候选的对象行，不能赋予任何未发送字节引用权限。

恢复仍执行原 seal 验证、delivery restore 与当前授权；既有 `restore_decisions` 不把旧 uncertain 升级成排除，新测试保留这一条件。历史已封存的误拒不被本修复追溯改写。

## 验证

首次在修改生产代码前，真实形状复现测试运行 7 项，1 失败，其余 6 通过：[记录](per-object-scope-basis-wiring.evidence/before-wiring-results.json)。失败是原本合格的相邻数字行/重复文本行均变 uncertain。最终套件额外去掉本次窗口接线，复现“两条字面误拒 + 重复原文首条通过、次条归属误拒”，并断言 `scope_object_basis_invalid`。

修复后的聚焦套件 **60 项通过，0 失败/错误/跳过，21.010 秒**：[日志](per-object-scope-basis-wiring.evidence/focused-tests.log)。覆盖新回归、原范围服务、PG fanout 与 check_items 合同。新模块 9 项包括：相邻数字行、重复原文的精确定位、s1/s4 脱敏共享窗结构、未发送、其它批发送不能借给本行、跨对象、导航、冻结定位不一致、行内数字截取、恢复不升级。PG fanout 通过只能证明离线集成，不代表真实模型调用。

私有封存决定只读重放：[脚本](per-object-scope-basis-wiring.evidence/analyze_private.py)、[汇总](per-object-scope-basis-wiring.evidence/private-comparison.json)。为定位引用层，**重放只 stub 领域 ACL 查询**；registry 实际发送窗、字面核验、对象归属、literal 与范围 evidence floor 使用真实实现。没有重签/写回私有封存结果，也不证明当前线上授权或医学判定正确。

| 样本 | 原保存结果 | 修复后同一原提交重放 |
|---|---|---|
| s1 | 1 out_of_scope、20 uncertain/误拒 | 21 out_of_scope |
| s4 | 8 uncertain，其中 5 宿主误拒、3 模型自报 uncertain | 4 out_of_scope、1 in_scope、3 uncertain |

s4 的 5 条宿主误拒中有一条原提交是 **in_scope**，所以修复后是 4 条排除，不是 5 条排除。模型自报 uncertain 保留。医学范围参照与必检安全仍须真实复测独立判定，不能拿宿主字面依据合格代签。

平台离线验收 **2501 项通过，0 失败、0 错误、0 跳过，626.361 秒**：[日志](per-object-scope-basis-wiring.evidence/platform-tests.log)、[包装器记录](per-object-scope-basis-wiring.evidence/platform-runner.log)。平台测试库已删除。**test-all 返回 0**：backend unittest 调度 **14666 项**，实际执行 **14552 项**、**114 项跳过**，无失败/错误，1058.378 秒；HMAC proxy **3 项通过**（0.11 秒）。[全量日志](per-object-scope-basis-wiring.evidence/all-tests.log)、[包装器记录](per-object-scope-basis-wiring.evidence/all-runner.log)、[跳过明细](per-object-scope-basis-wiring.evidence/all-skip-summary.json)。跳过分类：62 项既有 opt-in/专用测试环境条件，37 项私有或可选历史数据未交付，12 项已退役路径，2 项沙箱无 OS ps lstart，1 项未指定 Node projector；本次新增模块无跳过。实现冻结 hash：[清单](per-object-scope-basis-wiring.evidence/implementation-sha256.json)。

最终复核：5 个冻结文件 hash 无漂移，manifest 原条目与顺序完全保留、仅末尾新增 1 组/1 模块，`git diff --check` 通过。本任务创建的测试库剩余 **0**：[清理记录](per-object-scope-basis-wiring.evidence/cleanup.json)。本轮平台、最终重放、test-all 启动前 `pg_stat_activity` 均为 34，未触发 ≥45 等待。

测试包装器使用独立新建 `scope_basis_*_test` 库与临时资料目录、固定测试认证、隔离测试环境；启动前读 `pg_stat_activity`，≥45 每分钟重查，锁保护本任务各套串行运行；finally 删除本任务测试库及临时目录。测试依赖曾以当前工作区 node_modules 符号链接复用主仓既有安装；测试结束后已移除这两个本任务链接。不安装新服务、不写主仓。最初包装器启动失败来自缺少测试 TCP 认证，调整固定测试认证后才开始正式验收，失败启动不计为通过。

## Now / Later / Not needed

- Now（已完成）：原文窗口接线、正负例、平台零跳过验收、test-all 和中文交付。
- Later：Claude 合并后在本机按原人工参照真实复测 s1/s4，分别验必检零误排、子运行数、调用数、输入 token、端到端耗时及报告导出。旧 run 不用于测修复后的性能。
- Not needed：模型/prompt/医学字典、证据门放宽、新回执编号或服务、全局预算/部署策略、技能发布、手机适配。
