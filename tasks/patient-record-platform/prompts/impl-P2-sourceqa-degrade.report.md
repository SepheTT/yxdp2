已完成，**READY（离线验证）**。未调用真实模型、连接数据库、启停服务或提交；分支与 HEAD 未变。

- **answerability 失败跳过**：[patient_record_sourceqa_enhanced.py:244](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_sourceqa_enhanced.py:244)。记录 `skipped + 原因`，返回 `None`，生成提示省略整个判断结果。不默认“可作答”，不注入已解决结论、`disposition` 或澄清问题；既有资料范围澄清逻辑独立保留。
- **切段不丢正文**：[patient_record_sourceqa_enhanced.py:38](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_sourceqa_enhanced.py:38)。同小节无引用内容就近合并；超长按句/行切分并继承引用，无法满足限制则整篇降级。发布与前端均不再静默过滤段落。
- **核验不可用标注发布**：[patient_record_sourceqa_enhanced.py:402](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_sourceqa_enhanced.py:402)。重试一次后设置 `unverified_with_notice`；[PatientRecordAnswer.tsx:31](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/chat/PatientRecordAnswer.tsx:31) 顶部显示指定提示，保留引用、原页和手写提示，历史可回显。有效整体否决仍拦截；修订失败沿用原正文和原核验结论。

回放结果（旧→新，字数含引用及换行）：

| 仓库外已有正文 | 段数 | 保留字数 |
|---|---:|---:|
| Q08 r1 | 2→2 | 567→567 |
| Q08 r2 | 3→3 | 579→579 |
| Q11 r1 | 4→4 | 364→364 |
| Q11 r2 | 1→1 | 277→329 |

Q08 合成超限案例由报错变为完整保留；1804 字长段切为 2 段。Q11“加粗标题＋19 项”由仅保留 8 字变为完整保留 138 字。

**证据限制**：最终 Q08 两次记录正文为空，Q11 r2 已发布正文仅剩 54 字，无法从这些记录恢复被删草稿；未将早期回放冒充最终失败运行。

测试：

- 专项 **21/21 通过**。
- 114 模块＋`offline_tests.py`：**1408 run、1327 pass、62 skip、35 error、1 failure**；失败、错误、跳过身份与 fix4 完全一致，无新增失败。
- 前端测试、typecheck、`git diff --check` 通过。

完整证据：[findings.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-sourceqa-degrade/findings.md)。