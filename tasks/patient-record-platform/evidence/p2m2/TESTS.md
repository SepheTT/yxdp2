# 已执行与未执行的验证

所有本次模型调用使用替身或录制重放。没有真实模型调用、服务启停或开发库连接。工作树没有自己的 backend/.venv，使用主 checkout 的 Python 可执行文件、当前工作树的 PYTHONPATH。设置 YXDP2_TEST_MODE=1，避免读取 .env。

| 范围 | 实际结果 | 证据 |
|---|---|---|
| 先写10条 M2 离线测试 | 实施前因服务模块不存在失败 | test-first-offline.log |
| 标准 unittest 入口 | 临时Redis绑定端口遭 PermissionError，未启动Redis | test-first.log |
| M2/M1/路由与共用客户端、thinking设置 | 100项通过 | focused.log |
| 最后局部修改后的 M2/M1/路由复测 | 65项通过（包含29个M2用例） | final-targeted.log |
| 病历模块 + chat 扩大回归 | unittest报告751项，1失败、28错误、4跳过；不是全绿 | patient-chat-regression.log |
| 新 PostgreSQL 集成测试入口 | setUpClass受缺少TEST_PG_DSN阻断；未执行测试体 | pg-pending.log |
| 新答案卡静态渲染 | 7条断言通过 | frontend-answer.log |
| 新增量数据流/恢复/取消客户端 | 8条断言通过 | frontend-stream.log |
| 既有病历记录卡、翻页、流解析 | 通过 | frontend-chat.log |
| 选择器与病历chat DOM | 通过 | frontend-picker.log |
| TypeScript noEmit（禁止incremental写tsconfig缓存） | 通过，无输出 | tsc.log |
| git diff --check | 通过 | 最终工具执行记录 |

`run-offline-tests.py` 禁止网络和真实PG连接，并绕过测试包自动创建DB/启动Redis的fixture。它只能证明不依赖基础设施的用例；不把数据库用例伪装为通过。

扩大回归的28个错误分别为：26个依赖专用PG fixture、因TEST_PG_DSN未设置而未执行；2个既有 `test_chat_skill_tool` 用例试图patch已不存在的 `_get_readable_kb_doc_ids`。唯一断言失败是 `test_storage_key_only_pdf_pending_uses_pdf_placeholder`：DB不可用触发旧附件安全降级，返回空内容而非旧测试期望的pending文案。已核对相关 `_materialize_snapshots` AST 与HEAD相同，`chat_tools.py`无本次差异且HEAD也没有被patch函数，见 unrelated-regression-check.json。没有为清理本任务外测试而改动普通chat。

新增PG测试由Claude在专用测试库运行，必须验证真实事务/并发；本轮65/100项的替身测试不能替代这些证据。M1原占位文案测试已改为其实际负责的四工具路径；自由问答由新的M2用例覆盖。

真实模型、真实浏览器原页定位、六题召回/字段准确率和实际延迟尚未执行。当前是可提交给Claude验证的工程实现，不是M2真实验收通过；内容验收 **NOT READY**。
