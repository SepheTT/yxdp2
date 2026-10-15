# F5 实现报告

## 目标与根因

目标：无依据编号的资料内容断言必须降为需人工；填格失败不中断现有流程，并留下安全、可查的原因。完成条件：书名号引用/原文复述回归通过，调用失败原因贯穿格子、报告及技术详情，现有填格与检查器单测无功能回归。

工作区为 `yxdp2-wt-cellsfix`，分支 `fix/check-runner-cells-citation-failure`，起点 HEAD 为 `3e44a4c5d50fa7706251ef3ec09656d302f29eb2`。未执行 Git 写操作。

根因链路：

- `_BASIS_CLAIM` 只认识资料泛称，任意书名及其条款定位不能稳定进入资料断言检查；合法 `unit_ids` 本身也不能支持外部资料内容。
- `_submit` 将异常与无效工具输出都压成 `None`；`ledger.finalize` 只生成 `call_failed`，报告只能保留失败状态，无法区分原因。

## 实现与边界

- `cells.py`：保留原有泛称规则，增加任意 `《书名》`、可选条/章/节/表/页定位、可选“关于……的”、规定/要求/指出/推荐/建议/明确/载明等断言模式。对非 `manual_required` 且没有 `basis_ids` 的格子执行校验；`issue` 即使引用合法对象原文，也不能豁免外部资料断言。有合法依据编号则不因此降级；非法编号仍走原先 `source_unresolved`。
- 复述判别：书名号本身不等于断言。明确标注“原文”的引号内容，只有与本格引用的合法对象文本逐字匹配时，才作为原文复述从断言扫描中排除。未引用对象、改写成不同内容、或引号外附加新资料断言，均不豁免。不按书名、药品或业务领域猜测。
- `model.py` / `ledger.py`：新增宿主所有的 `Cell.failure_reason`。初次调用失败仍生成全部 `not_checked / call_failed / host` 格子；补交失败只影响未交格子。模型提交的同名字段不会被接纳。
- 补查重判失败保留 F4 的原有需人工结论和统计，附上原因；仍只记一条补查失败日志。
- `report.py`：校验原因码白名单及其适用状态；`completion.call_failures` 按格记录 `{check_id, target_id, reason_code}`，与格子字段一致才通过报告校验。旧报告缺少新增字段仍可验证。表格投影保留完整报告；现有运行详情“技术详情”已输出 `completion`，因此可显示这些原因，无需改前端。

原因码固定为四种：

| 原因码 | 判定 |
| --- | --- |
| `timeout` | 内置 `TimeoutError` 或 `httpx.TimeoutException` |
| `provider_error` | 其他 `httpx.HTTPError`，含 HTTP 状态错误、连接与传输错误 |
| `tool_output_invalid` | JSON 解码/Pydantic 校验异常，或没有合法工具参数对象/`cells` 数组（包括适配器返回 `None`） |
| `unknown` | 其他普通异常；普通 `ValueError` 也归此类，避免把路由/配置错误误称为输出格式错误 |

日志为 WARNING，只含固定事件名、`stage=initial/retry/supplement`、受控原因码和异常类型，不记录异常消息、堆栈、响应体、提示词或对象文本。普通说明仍只显示原有“未查/调用失败”，不注入异常原文。取消异常与既有控制异常 `ProviderQuotaExhausted` 的向上抛出语义保持；HTTP 形式的供应商错误归 `provider_error`。数组内单个不合格格子仍按原先缺格补交规则处理。

## 验证

新增 `backend/tests/unit/test_check_runner_cells_f5.py`，共 10 个测试方法，已登记 `scripts/acceptance/offline_manifest.json`。

覆盖：任意书名、中文/数字/全角定位、附带对象引用的断言、有无合法依据、原文逐字复述与伪复述、引号外新断言；初次/补交超时、格式异常、供应商错误、未知异常；真实工具适配器无效输出；补查重判失败；日志脱敏、原因码防篡改、模型不能填写原因码、旧报告兼容、取消继续抛出。原有 `_BASIS_CLAIM` 用例全部保持通过。

实际执行记录：

1. 标准入口：`YXDP2_TEST_MODE=1 PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_check_runner*.py' -v`。初始化隔离 Redis 时 `bind(127.0.0.1)` 被沙箱以 `EPERM` 拦截，未进入业务测试。日志 `/tmp/f5-baseline.log`。
2. 新增回归先在修复前执行，书名断言与缺失原因字段出现预期失败；修复后通过。
3. 临时离线入口：`PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python /tmp/f5-offline-tests.py`。加载全部 18 个 `*check_runner*.py` 单测模块（含聊天报告模块）；发现 274 项，263 项通过、11 项明确跳过，0 失败、0 错误。新增 10 项全部通过。日志 `/tmp/f5-verified.log`。该入口仅用于本次沙箱：清除继承配置、禁读环境文件、设置临时存储、替代需要服务的测试初始化，并禁止 socket/数据库访问；没有启动或修改服务，不能替代真实持久化验收。
4. 跳过项中的聊天 DOM 测试，其原命令因 `tsx` CLI 创建 IPC 管道被沙箱 `EPERM` 拦截。已在本工作区 `frontend` 单独运行 `node --import tsx src/components/chat/ChatView.check-runner.dom.test.tsx`，退出码 0，历史重载、流式结果、恢复结果及普通输出检查通过。该项不重复计入上述 263 项。
5. `git diff --check` 通过。未访问真实模型，未读取环境/密钥文件或输出敏感源码行，未改变模型策略和证据底线。

未执行的 10 项 PG 用例，仍需在具备隔离 PG/Redis 的环境通过标准入口运行：

| 测试类 | 项数 |
| --- | ---: |
| `test_check_runner_basis.SnapshotPGTests` | 2 |
| `test_check_runner_summary_export.TrialStatusPGTests` | 2 |
| `test_check_runner_table_object.TableObjectPersistencePGTests` | 2 |
| `test_check_runner_trial.TrialPersistencePGTests` | 2 |
| `test_check_runner_trial_prepare_pg.TrialPreparePGTests` | 2 |

未重跑本机历史业务数据、未做浏览器实机验收；旧报告无法追补已经丢失的异常原因。新增原因将在后续执行时记录。

Now：F5 实现、回归与登记已完成。Later：有隔离基础设施时补跑上述持久化项。Not needed：本次无需改检索、部署、前端或引入业务名称特判。

READY
