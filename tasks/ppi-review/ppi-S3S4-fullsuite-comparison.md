# PPI S3/S4 全套回归修复与 origin/main 比较

**READY（本次回归修复）：原始清单 16 项全部消除。完整套件仍有基线失败，不能称为全套通过。**

12 项 PG 失败源于进程级 Settings 缓存：前序测试在临时清空环境时缓存了 `llm_mock_mode=False`，新 fixture 却冻结 mock 路由；`revalidate → resolve_model` 因精确 27B 路由未配置而退出，尚未执行账本测试逻辑。fixture 现显式设置 mock 环境，并在每项测试前及清理时重置缓存。没有修改生产模型资格检查。

两个新节点补齐成员安全目录（仍为 trial），PPI 模板继续仅管理员/开发者试用。构建用例覆盖新节点并逐节点验证编辑；端点诊断与清单加入表点评 summary。三处旧节点数量断言改为同时检查注册表数量和完整类型集合，不允许漏项或重复项。

旧结构且有 encounter 数据的 PostgreSQL 迭代表：实际执行启动迁移 helper 两次，旧行保留、PPI index=59 可写入、encounter index=50/PPI index=60 均被约束拒绝。未发现生产迁移错误，未改迁移实现。

| 完整套件 | unittest 报告项数 | failures | errors | skipped | 秒 |
|---|---:|---:|---:|---:|---:|
| 修复后分支 | 11636 | 90 | 272 | 66 | 322.898 |
| origin/main | 11568 | 90 | 272 | 66 | 312.119 |

剩余差异：分支独有失败 0；main 独有失败 0；共同失败原因改变 0。共同失败事件 362，逐项名称及原因见同目录 JSON（同一测试在执行及清理时分别失败的事件保留，不折叠）。比较忽略工作目录、随机 UUID、Mock 对象地址，以及断言输出的完整源文件文本。

专项证据：PPI 三模块 72/72；目录/构建/路由相关 196/196；另外目录入口及选择契约 35/35；每项执行前强制缓存 live 配置并倒序跑 PG 17/17。最终源码及测试哈希与复跑前一致。

分支 HEAD `37905b3bd027e25687a2d5da1ff4279869d20d2a`；基线 `origin/main` `8067d08287299ab90065c86463e2e0486db9b7f6`。使用有完整 Git 索引且工作区干净的临时基线副本、同一 Python venv 和同一 *_test 数据库顺序运行，未切换用户工作区。

用例集合净差 +68：PPI 新增 72 项；分支未包含 main 的 #626，authoring 用例另有分支独有 3 项、main 独有 7 项（净 -4）。完整新增/缺少名单见 JSON；本次未合入或修改 #626。

分支原有、main 已替换的 authoring 用例：

- `unit.test_general_authoring_clarify_refuse.OneShotDecisions.test_open_questions_block_one_shot_draft`
- `unit.test_general_authoring_clarify_refuse.SessionDecisions.test_finalize_with_open_questions_cannot_promote_candidate`
- `unit.test_general_authoring_clarify_refuse.WorkflowDecisions.test_workflow_ask_refuse_and_open_question_cannot_create_graph`

main 独有的 authoring 用例：

- `unit.test_general_authoring_clarify_refuse.OneShotDecisions.test_optional_questions_are_notes_on_one_shot_draft`
- `unit.test_general_authoring_clarify_refuse.SessionDecisions.test_malformed_or_unbounded_notes_cannot_promote_candidate`
- `unit.test_general_authoring_clarify_refuse.SessionDecisions.test_notes_do_not_bypass_candidate_validation`
- `unit.test_general_authoring_clarify_refuse.SessionDecisions.test_optional_detail_keeps_draft_and_visible_note`
- `unit.test_general_authoring_clarify_refuse.SessionDecisions.test_refusal_wins_over_optional_notes_in_same_batch`
- `unit.test_general_authoring_clarify_refuse.WorkflowDecisions.test_workflow_ask_and_refuse_cannot_create_graph`
- `unit.test_general_authoring_clarify_refuse.WorkflowDecisions.test_workflow_optional_notes_keep_valid_graph`

首次分支全套还偶发出现旧测试误判：随机 version UUID 含 `999`，被“正文不能含 999”断言命中；详见 JSON 和初次日志。最终比较不将该初次偶发失败算成剩余回归，本次未改该旧测试。

日志：

- [最终分支全套](/private/tmp/ppi-full-final.log)
- [最终 origin/main 全套](/private/tmp/ppi-full-main-final.log)
- [缓存污染及倒序 PG](/private/tmp/ppi-poisoned-cache.log)
- [旧表迁移](/private/tmp/ppi-legacy-migration.log)

未修改 `.env`，未调用真实模型，未提交或暂存；保留原有未提交工作。
