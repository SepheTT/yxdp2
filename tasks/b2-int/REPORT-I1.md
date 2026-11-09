# I1：整合工作区修复

**I1_READY。五项工作完成；35 个定向模块共 468 项通过，干净源码导出副本另有 70 项通过。真实模型调用 0。此结论仅签收 I1 修复，不代表汇合二真实验收或发布通过。**

2026-11-10，本工作区 `b2/integration-20261110`，HEAD `fec3f44ae4810662193d2f35c41f5cd888585ea9`（f5a29dcb3 + main 7fc297182）。依据已读 `j2-env-decision.md` 第 2/4/5/7 节及推荐步骤、当前开发指南与 skill 创建协议；没有新增或接线业务 skill。变更保持未暂存、未提交，具体源码及 SHA 见 `source-files.txt`、`verification.json`。

| 已闭合问题 | 根因与修复 | 已验证事实 |
|---|---|---|
| 干净检出缺依赖 | 测试加载未提交 gate/probe/配置产物、桥接示例及旧工作区代码。改用 `backend/tests/support/` 的合成输入/纯辅助函数；两类候选由当前编译器生成；桥接测试只验当前安装代码。 | 三个点名测试模块及桥接、目录、成员相关测试在仅有 HEAD 跟踪文件＋本次显式源码覆盖的副本中通过；无旧工作区、真实数据或私有 gate 产物依赖。 |
| 显式路由被覆写 | 两处 ensure 将“不同模型/能力”当成需要修复。现在只补缺失路由，插入使用 `ON CONFLICT DO NOTHING`，冲突不改路由或配置版本。完整显式配置不再要求有 27B 种子。 | 新库仍补 27B；管理员指定的 35B skill route 经两处启动钩子重入、所有病历解析入口及检查器解析后原值/描述/时间/版本均保持；错误模型/能力仍明确失败。并发插入冲突不覆写。 |
| 容量 NULL 无法回滚 | API 的 exclude_unset 已正确，服务层 COALESCE 丢失“显式 null”。SQL 改为按字段是否出现选择更新。 | 实际管理员 PATCH → SQL：NULL→对象、省略保留、对象→SQL NULL；If-Match 过期拒绝、非法对象拒绝、member 拒绝；成功配置版本正常递增。 |
| 能力门存在顺序循环 | 先要求 member 证据却又禁止未批准 member。协议改为管理员真实取证→本轮授权“Claude 代审”→成员终验资格→真实 member 终验。 | 安全登记工具已纳入清单；无审核回执、错误角色/传输、partial、缺证据/hash 不符均不能生成批准；已有审核不能覆盖、旧记录不变。 |
| 审批可能随代码传播 | 新增可选 approval_scope，目录核当前分支/worktree/DB host、port、库名和 storage_root。 | 本整合分支且隔离配置完全匹配才开放资格；main、别的库/存储/工作区及无法确认 Git 身份均不继承本次批准。历史无 scope 记录维持原条件。 |

登记工具：`tasks/b2-runtime/offline/prepare_c_acceptance.py`。协议及调用格式：`tasks/b2-runtime/offline/C-ACCEPTANCE-PROTOCOL.md`；脱敏 scope 示例：`local-scope.example.json`。工具隔绝本机 .env、网络和数据库，默认只产 pending；批准须完整管理员清单、本轮独立审核回执及 scope。回执必须记录“Claude 代审”、带时区时间、范围及依据。登记的 passed 仅表示成员终验资格，`member_final_acceptance` 仍为 pending。

本轮只刷新四条 pending 记录的当前指纹及阶段说明；审核人/时间仍为 null，其他历史记录逐项未变。未声称 Claude 已审核，没有手填 passed。

验证结果：

| 证据 | 结果 |
|---|---|
| `targeted-tests.log` / `targeted-modules.txt` | 35 个模块，468 项，207.472 秒，OK。含桥接/API/PG、v2 运行/恢复/证据/容量、目录、两处路由、PATCH、禁用模型门和 main 问答修复。 |
| `clean-tests.log` / `clean-receipt.json` | 8 个模块，70 项，34.017 秒，OK。含三个点名模块及桥接/目录/路由/PATCH/审批工具。源码覆盖 SHA 与最终文件一致。 |
| `final-focused.log` | 30 项，OK；PATCH 使用真实 phase0、权限、版本、校验和 PostgreSQL 路径。 |
| `verification.json` | 两轮最终测试仅连接各自的 `*_test` 库；非本机网络尝试日志为空；pending/历史记录/源码指纹及空暂存区核验通过。 |
| `dependencies.json` | 只读复用主仓既有 Python 3.11.14 环境，未安装或改共享依赖。 |

定向首轮曾有一项 main 已有测试失败：测试仅指定 CHECK_RUNNER_LABEL_PACKAGE，而继承的 LABEL_LIBRARY_PACKAGE 优先，实际读取其他包，导致合成名称无命中。未改动 HEAD 的导出副本同样复现（`baseline-checker.log`）。只在该测试夹具内清空优先设置，产品优先级未改；最终该模块通过。新增 scope 测试的 macOS `/tmp` 规范化断言也已修正。

干净复现方法：用后端 Python 运行 `tasks/b2-int/reproduce-clean.py`。它导出 HEAD 的必要跟踪文件，再仅覆盖 `source-files.txt`，不复制其他未跟踪文件、真实 .env 或私有产物。因用户禁止 git add/commit 且 sol D 并行工作，本轮没有清理真实工作区，也不将它宣称为 git clean。导出副本没有 .git，不会继承本地审批。

Now 已完成。Later：sol D 的隔离实例实际进程重启守恒、真实管理员取证、Claude 代审、普通成员两类浏览器终验，以及 Claude 的后端全量测试。这里的重启回归证明的是相同启动钩子在新连接中的重入行为；没有操作正在运行的服务。真实模型、临床正确性、正式发布均不在 I1 结论内。

未修改 sol D 的 `tasks/b2-accept/`、旧工作区或主仓文件；未写业务库、未重启/部署正式服务、未调用模型、未 git add/commit、未打印密钥。平台实现未加入业务判断词或规则；未改变默认模型或扩大模型准入。

verdict: I1_READY
