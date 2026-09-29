**静态复现：**Q10 原答案按空行切成 5 段，引用数为 `0、6、5、4、0`：首尾无引用，另两段超过主线每段最多 4 个引用的上限。Q18 原答案为 3 段，引用数 `2、1、1`；已保存的首次核验是 partial，段落 verdict 为 supported、supported、unknown。两份 state 都没有核验模型原始 JSON，因此无法确定既有 invalid 分别命中了哪条校验，也不能声称真实模型重跑已通过。[静态分析与校验行号](</Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-partial-publish/fix4/findings.md>)

**主线约定与修复：**主线把无引用文字记为 `untrusted_draft_remarks`，不放入待核验的 `segments`，并对保留的段落连续编号；候选段落还受每段 4 个引用等上限约束。[主线构建器](</Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/document_source_limited_explanation_service.py:390>)。病历侧现按此处理，并沿原有换行拆开超限段落，发布正文只使用已核验段落。Q10 新候选为 5 段，引用数 `3、3、2、3、4`，另有 2 条不发布草稿；Q18 保持 3 段。[病历分段实现](</Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_sourceqa_enhanced.py:15>)

**诊断：**`semantic_review` 和 `semantic_recheck` 的结构或 issues 校验失败时，对应 step 保存 `invalid_reason` 和原始 JSON 前 3000 字的 `raw_excerpt`。对外错误码保持原样，主线核验规则未放宽。[step 记录](</Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_sourceqa_enhanced.py:250>)

**离线测试：**fix3 的 63 个受影响模块、全部病历模块及新增 fix4 模块共 113 个去重模块，另运行 `offline_tests.py`。总计运行 1400 项：**1319 通过、62 跳过、1 失败、35 错误**；与 fix3 共同模块的结果及失败身份完全一致，新增 5 项全部通过。未调用真实模型或连接数据库。[逐模块结果](</Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-partial-publish/fix4/results.json>)。fix3 证据已移回 `tasks/patient-record-platform/evidence/p2-partial-publish/fix3/`；未提交、切换分支或启停服务。

