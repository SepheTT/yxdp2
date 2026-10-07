READY — S1 已实现；最终仓库根全量通过。

## 目标与边界

S1：同一批实际已读来源、原始对象、精确 skill 版本与候选结果，单 skill、表格逐对象、病历批量、workflow skill 节点与 Chat run_skill 采用相同的依据底线结论。正常结束、预算收尾、恢复结果、受控失败/取消均进入共同提交边界。证据核验只证明来源与对象归属，不证明医学语义正确。

工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-s1`；分支 `feat/converge-s1-common-exit`；起始 HEAD / 本地 origin/main 均为 `aa50609640e83054d02a06ba0856cf21a04c2de2`。未 fetch。起始仅有用户已有的 `?? .codex-out/`，该目录未修改。

用户已批准 `.codex-out/plan.md` §4 S1 及文末决定：继续使用现有 Python skill 工具循环。读过仓库优先文档、skill 创建协议与能力事实源索引；本任务不创建/迁移/发布业务 skill，库存资产/模板/资料新增 N/A，未查询或改写生产资产。平台接线方案已由本次用户指令明确批准，不重复索取确认。

## 原因与改动

原来的分叉：普通 skill / 工具循环已有 floor；表格采用子运行 floor；workflow skill 包装仍重放引文匹配；病历报告与批量结果另行投影；部分预览/旧执行器保存路径缺共同提交回执。

1. 新增 `common_result_exit_service.py`：共同 `submit_result`、生命周期状态映射、子结果采用。结果携带 run / 精确版本 / 原始输入摘要 / 结果摘要 / floor 摘要的宿主签名，复用现有来源回执密钥机制，无新配置、数据库迁移或常驻服务。
2. `evidence_floor_service.qualify_basis` 是共同依据资格规则。普通文本/结构化结果继续复用现有引文和原始字段匹配；病历组件先核验来源身份与实际交付，再将已接受的 facts / basis_refs 转成同一规则的输入。仅对象原文不能满足 `source_text` 检查项。
3. 单 skill、工具循环、预算收尾、同步/后台保存、流式预览与异常失败接入共同出口。旧 code-block 执行器由保存边界接入，旧临床图由 finalize 接入；旧 workflow 包装采用子 floor，V1 的直接 LLM 节点在交付来源尚可访问时提交，节点集合不变。旧生命周期的 blocked 展示字段保留兼容。没有迁移执行器。
4. 表格、workflow 与 Chat 采用子运行的已核验 floor。签名、run、精确版本、父子关系与对象身份仍须核对；新 workflow 子结果不依赖父 KB 绑定重铸来源。子来源保留在子运行，后续独立判断节点仍受自身资料授权约束。
5. 病历批量保留就诊/版本核对，采用已保存 floor；单份、批量展示与导出保留相同需人工标记。降级结果包含“平台底线规则变化”，不称为医学能力升级。
6. 工具循环停止向用户发布核验前的临时结论；completed 事件在共同提交后发出。原有文件 collect → validate → persist → completion gate 顺序保持，共同提交采用其成功/失败结果，不以模型文字替代文件回执。

复用 owner：平台检索网关/`search_skill_kb_tool`、`evidence_floor_service`、`knowledge_source_projection_service`、`patient_record_result_contract`、`patient_record_qa_evidence`、`artifact_file_validation`、`launch_contract_service.finalize_runtime_completion`。未新建检索、病历 reader、文件验证器或模型裁判。

## 测试记录

- 修改前：`test_evidence_floors` + `test_user_table_review`，59 项通过。
- 中间重点回归：依据 floor、表格、批量汇总/导出、Chat orchestration，123 项通过。
- 新增 `test_common_result_exit`：12 项通过；含五入口一致性、真实 workflow 节点执行器采用子 floor、假/未读/跨 run 引用、精确版本、对象摘要、结果篡改、病历患者/版本/交付负例、严格资料要求、失败/取消同出口、旧 trace 列表与旧 workflow 原始对象依据保留。
- 病历保存 + 新出口 + 旧临床 workflow：26 项通过（真实隔离 PG 持久化与重开，模型为 mock）。
- HMAC proxy：从仓库根运行 unittest discover，3 项通过。
- 广泛重点回归：199 项通过（新增入口测试当时为 10 项）。
- 初次全量：12,998 项，608.770 秒，2 failures / 1 error / 114 skipped。两处旧断言为旧病历对象不含 floor、无 KB 运行不含 trace；更新为验证原字段保留、已核验结果持久化一致、无虚构 grounding，以及共同提交回执存在。错误为旧执行器 trace 列表被当成字典，已保留为 steps 后提交。未删除身份/失败/来源断言。
- 旧 workflow 依据保留：先用实际旧包装和已签名子结果重现错误降级，再修复采用子 floor。修复后新出口、旧 workflow、scheduled tasks 共 63 项通过。
- 最终冻结代码全量：13,001 项，589.338 秒，`OK (skipped=114)`，零 failure / error，进程退出码 0。

最终全量命令（从仓库根）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/converge_s1_verified_20261008_test \
TEST_ISOLATION_REPORT_DIR=/tmp/s1-verified-isolation \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-s1/backend \
PYTHONPYCACHEPREFIX=/tmp/pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py' -v
```

本 worktree 没有自己的 backend/.venv；复用主 checkout 的 Python 环境，应用与测试导入路径固定到本 worktree。测试 bootstrap 忽略 `.env`、禁用真实模型/外部网络、创建独立测试 Redis，数据库仅连接隔离 `*_test` 库；未重启运行中的应用/数据库服务。

最终数据库连接审计 `/tmp/s1-verified-isolation/database-connections.log` 的唯一库名为 `converge_s1_verified_20261008_test`。收尾 `git diff --check` 通过，分支和 HEAD 与起始值一致，修改仅含 S1 后端接线、相关测试与本报告；前端、已发布 skill 和资料绑定未修改。执行成功状态与依据核验状态分别表达：执行完成不把“需人工”提升为已核对依据。

日志：最终 `/tmp/s1-full-verified.log`；初次全量 `/tmp/s1-full.log`；重点回归 `/tmp/s1-final-focused2.log`、`/tmp/s1-legacy-fixed.log`；修复前复现 `/tmp/s1-legacy-repro.log`；HMAC `/tmp/s1-proxy.log`。另一次全量 `/tmp/s1-full-final.log` 在旧兼容修复前启动，不作为最终验收。前端无改动，类型检查/前端相关测试 N/A。

## 真实验证步骤与已执行边界

已执行的是实际 Python finalizer / workflow executor / 病历身份 gate 的离线回放，以及隔离 PG 的保存、重开、批量汇总和导出测试；不是正在运行服务的真实模型临床验收。

变更加载到服务后的业务复核步骤（本轮未执行）：

1. 固定同一精确 skill 版本、对象与已读来源，依次走单 skill、表格逐对象、病历批量、workflow skill 节点、Chat run_skill；对比逐项 verdict / gap_reasons，检查展示和导出一致。
2. 分别替换引用为假编号、其他 run/患者/版本编号、未读候选、其他对象原值；确认被拒绝/标需人工，且未先展示未核验结论。
3. 对 `source_text` 检查仅提供对象原文，确认需人工；对允许 `record` 的书写/缺项检查提供本对象原文，确认保留依据资格。
4. 触发预算收尾及失败恢复，核对同一 `result_submission` 机制、原始对象/版本归属、floor 与文件交付回执。医学判断仍由药师复核。

Now：共同提交、子结果采用、来源身份、降级标识与测试。Later：S4 workflow/逐项/导出合并、S3 病历取材、S2 余项、S5/S6 资产迁移与退役。Not needed：Node Pi 迁移、新模型裁判、新基础设施、真实模型大评测。

未读取/打印 `.env`，未使用或配置禁用模型，未修改已发布说明/资料绑定，未重启服务，未 commit/push。
