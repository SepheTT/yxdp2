# fix4：分段核验静态复现与修复

## 目标与证据边界

目标是让病历候选段落满足主线 limited explanation 的候选前置条件，并在核验结构或 issues 失败时留下可定位的 step 诊断。仅只读使用仓库外 Q10/Q18 state；没有核验模型原始输出，因而无法把既有两次 `limited_explanation_review_invalid` 归因到某一个具体校验分支，也无法证明真实模型重跑后的发布结果。

## 静态复现

- 原病历切段逻辑按空行切开并提取每段的 `[S#]`。Q10 原答案得到 5 段，引用数依次为 **0、6、5、4、0**。首尾无引用，第二和第三段分别超过主线每段 4 个引用上限。Q18 原始生成答案得到 3 段，引用数 **2、1、1**。两题引用编号均属于各自已读 sources。原始分段见 `patient_record_sourceqa_enhanced.py` fix4 前第 170–190 行；当前实现见 `backend/app/services/patient_record_sourceqa_enhanced.py:15-56`。
- 主线 `build_explanation_candidate` 在 host notice 路径将无引用文字记入 `untrusted_draft_remarks`，不加入 `segments`，有引用段重新连续编号；每段最多 4 个引用，最多 6 段，每段最多 1200 字、总计最多 4000 字。见 `backend/app/services/document_source_limited_explanation_service.py:390-455`，尤其第 416、430–450 行。普通路径不允许任意无引用段；host status 是另一种精确绑定的例外。
- `_validated_segment_reviews` 要求返回条数等于候选段落数、第 N 条的 `segment_id` 对应第 N 段，`supported` 必须给出证据 refs，refs 必须在已读 workset 内；`supported` 选择了本段未绑定的 ref 时另报绑定错误。见同文件第 1350–1412 行。因此无引用段落若被判为 supported，或模型返回条数与候选不一致、错序、引用越界，都可能使核验无效。Q18 已存首次核验为 partial，三段 verdict 为 supported、supported、unknown；修订后的模型原始 JSON 未导出，无法静态证明 recheck 哪条失败。
- fix4 后 Q10 候选为 **5 段**，每段引用数 **3、3、2、3、4**，另有 2 条 withheld 草稿；Q18 仍为 **3 段**，引用数 **2、1、1**，无 withheld 草稿。两份真实答案的测试直接核对主线数量、引用和长度前置条件，且用共享 `_validated_segment_reviews` 验证等长结果，少一条或多一条均拒绝。测试不会把 state 复制到仓库。

## 修改

- 病历适配器保留原有空行段落边界；无引用段落只放进 `untrusted_draft_remarks`。引用数超 4 的段落仅沿已有换行拆开，不改写文字；若单行或总段数仍超主线上限，则 fail closed。发布正文由已核验段落构成，无引用草稿不进入正文。见 `backend/app/services/patient_record_sourceqa_enhanced.py:15-56,224-228,326-334`。
- reviewer 提示明确只返回 `candidate.segments` 的核验行，不对 withheld 草稿返回行。见同文件第 237–245 行。
- 共享核验器的原错误文本保持 `limited_explanation_review_invalid`，内部子类提供具体 `invalid_reason`。病历 issues 校验同样提供原因码；失败时对应 `semantic_review` 或 `semantic_recheck` step 改为 failed，保存 `invalid_reason` 与工具参数原始 JSON 前 3000 字 `raw_excerpt`。无工具参数字节时使用返回对象的 JSON 序列化。见 `backend/app/services/document_source_limited_explanation_service.py:1257-1263,1265-1325,1347-1385` 和 `backend/app/services/patient_record_sourceqa_enhanced.py:141-160,250-283`。主线接受/拒绝规则没有放宽。

## 离线验证

`backend/tests/unit/test_patient_record_sourceqa_enhanced_fix4.py` 先写并观察到缺少候选构建函数的失败，随后通过 5 项：真实 Q10/Q18 结构、无引用草稿、多段落、少/多返回核验行、发布正文过滤，以及两种 step 诊断；其中工具流测试验证原始 JSON 前 3000 字逐字写入。测试依赖仓库外 state，在不存在该文件的环境会跳过对应真实样本用例。

使用 `run_offline.py` 按 fix3 的 63 个 affected modules，合并全部病历模块和新增 fix4 模块，共 **113 个去重模块**，另执行 `offline_tests.py`。共 **114 个运行条目**：`run=1400`、`passed=1319`、`skipped=62`、`failures=1`、`errors=35`（包含类初始化错误）。与 fix3 的共同 113 个条目逐项比较，run/pass/skip 与失败身份完全一致；新增 fix4 模块贡献 5/5。fix3 已记录的 3 项基线错误与 33 项离线环境阻塞没有变化，无新增失败。`logs/`、`results/`、`results.json` 和 `all-modules.txt` 保存逐模块证据。`git diff --check` 通过。

fix3 证据目录已从仓库根目录移到 `tasks/patient-record-platform/evidence/p2-partial-publish/fix3/`，其运行脚本和报告链接同步修正。没有连接数据库、调用真实模型、启停服务、读 `.env` 或金标目录，也没有 commit 或切换分支。
