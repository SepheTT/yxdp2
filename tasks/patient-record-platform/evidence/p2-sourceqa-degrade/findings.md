# 病历 Source QA 失败降级

目标：辅助判断、切段或核验格式故障不再丢弃完整回答；有效的整体否决继续拦截。仅改病历增强适配器与病历答案卡片，主系统 chat 生产文件未修改。

## 实现与默认值

- `patient_record_sourceqa_enhanced.py:244`：answerability 失败记录 `{status: skipped, reason}`，返回 `None`。生成链路 `source_qa_service.py:644,671` 仅将成功结果加入模型提示；跳过时整个 advisory 字段省略，不伪造 `direct` / `none` 的事实判断。
- 不设置 `disposition` / `disposition_hint`；不注入 `answer_text`、`selected_candidate_ids`、`resolved_claims`、澄清问题、检索词或已解决/未解决结论。其默认语义均为“没有该步骤的判断”，而非“已证实可以作答”。澄清仍由既有 `delivery_requirement.needs_clarification` 在该步骤之前独立处理；最终完整性仍由生成结果和核验决定。未扩大阅读范围或证据权限。
- `patient_record_sourceqa_enhanced.py:38`：按 Markdown 标题 / 两个空行划小节；无引用文本优先附前段，无前段则附后段；若小节无任何引用，保留其正文并按核验不可用处理。长段按句子/行无损切分、继承原引用，超限或无法切分则整篇一段；引用仍超限时进入核验不可用处理。字符拼接必须等于原正文，不重复引导句、不静默删字。
- `patient_record_sourceqa_enhanced.py:402,415,464`：核验调用/格式/issues 失败重试一次。仍不可用则完整发布 `unverified_with_notice`，`completeness=partial`，回执 `review_failures` 保存角色、次数和原因。确定性引用容量问题也记录两次尝试但不发出无效模型请求。
- `PatientRecordAnswer.tsx:31`：卡片顶部 alert 显示“本答案未经独立核验，请对照原文与原页”。引用、看原页和手写提示保持；历史保存完整结果 JSON，重载同一卡片得到同一提示。类型仅扩展 `patient-record-chat.ts`，未扩大共享 chat 的 publication 类型或解析契约。
- 有效整体 unsupported / conflict / 越界、全段 conflict 仍不发布。混合 conflict 段落按此次完整正文要求保留并明确就近标注。修订调用/解析/重核验失败则回到原正文及原有效核验结论，绝不将修订稿绑定到旧核验上。
- 取消、授权、绑定、模型禁令和整轮过期继续拦截；本次降级不延长整轮期限。网络调用自身超时可跳过/降级；整轮预算已耗尽时不承诺继续发布。

## 回放

数字按 Python 字符数计算，含 Markdown、引用和换行。表中“旧”是 HEAD 切段器留下的段数/字数，“新”是本次切段器；不将已有早期回放伪称最终 48 次运行的原始草稿。

| 输入 | 原始字数 | 旧段数/字数 | 新段数/字数 |
|---|---:|---:|---:|
| 仓库外 Q08 r1 | 567 | 2 / 567 | 2 / 567 |
| 仓库外 Q08 r2 | 579 | 3 / 579 | 3 / 579 |
| 仓库外 Q11 r1 | 364 | 4 / 364 | 4 / 364 |
| 仓库外 Q11 r2 | 329 | 1 / 277 | 1 / 329 |
| 最终记录 Q11 r1 已发布正文 | 343 | 3 / 343 | 3 / 343 |
| 最终记录 Q11 r2 已发布正文 | 54 | 1 / 54 | 1 / 54 |
| 合成 Q08 单行 5 引用 | 22 | candidate_invalid | 1 / 22 |
| 合成 Q08 长句段落 | 1804 | candidate_invalid | 2 / 1804 |
| 合成 Q08 无法切开的长句 | 1304 | candidate_invalid | 1 / 1304 |
| 合成 Q11 加粗标题 + 19 项列表 | 138 | 1 / 8 | 1 / 138 |

最终 Q08 r1/r2 记录的正文均为空，未保存生成草稿，因此无法离线重放那两次具体失败。最终 Q11 r2 记录仅剩 54 字，无法从该已删减正文恢复 19 项。已有外部 Q11 r1 含 19 项，r2 是 3 类分组写法；严格的加粗标题+19项丢失形态另有先失败后通过的合成测试。`replay.json` 给出逐项数据及每段不超过 60 字的摘录；未提交完整私有病历草稿。

## 验证

- 测试先行：新增后端初版 6 例，1 通过、3 failure、5 error（含子用例）；前端新提示断言先失败。见 `red.json`、`logs/red.log`、`logs/frontend-red.log`。
- 完成后病历专项：21/21 通过（新增降级 11 例 + 既有 fix5 10 例），含模拟历史 JSON 落库和回显。未连接数据库。
- fix5 原始 114 模块 + offline_tests.py：1408 run、1327 pass、62 skip、35 error、1 failure。与 fix4 比，全部 failure/error/skip 的用例身份完全相同；`test_partial_publication_fix5` 比基线多 1 例通过。唯一 failure 仍是 host policy 的 503/422 既有差异。见 `baseline-comparison.json`、`summary.json`、`results.json`。
- 按新授权语义更新了旧病历测试中的“无引用正文删掉”“conflict 段落隐藏”“核验无效整题失败”等断言。混合模块里的主系统 chat 测试未修改，主系统无新增失败。
- 前端 `npm run test:patient-records`（16 个入口）、PatientRecordAnswer、PartialPublication、InlineImageText 均通过；`tsc --noEmit` 通过，`git diff --check` 通过。见 `logs/frontend-*.log`。
- 离线后端沿用 fix3 守卫，阻断网络、数据库、子进程及 `.env`/金标读取。未调用真实模型、未启停服务、未 commit 或切换分支。

Now：上述代码、测试与证据已完成。Later：如需最终失败运行的精确重放，需另行提供已保存的原始生成草稿；本次未连接数据库补取。Not needed：主系统 chat、共享校验协议、模型路由、服务或数据库变更。
