**READY：第 3 步离线专项完成；完整回归未全绿。** 交付记录见[报告](tasks/patient-record-platform/phase3-step3-report-gate-report.md)。

1. **契约字段**  
   顶层为 `encounter_ref、facts[]、issues[]、gaps[]`。facts 保存 ID、维度、原始字段、陈述及病历引用；issues 保存问题点、触发条件、推理链路、事实 ID、依据及建议。三种状态由宿主写入，临床状态始终为 `pending_pharmacist_review`。  
   本步采用保守限制：事实陈述必须等于合法引文；问题正文只接受引用占位符和中性连接词，任意自由论述会被阻断。

2. **校验及失败语义**  
   病历回执必须属于本运行、已交付、可引用，冻结身份/hash 和字面范围一致；分类、搜索候选不可引用。KB 仅核验本次实际返回的 `skill_kb` 回执。  
   非法事实标 `blocked`，不进入已核实正文；损坏 JSON、格式错误、无 facts 却写问题均按 `failed` 保存。KB 无依据为 `not_found`，不可核实为 `unverified`，不改变病历引用状态。

3. **挂接点**  
   - 契约：[patient_record_result_contract.py:149](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-s1/backend/app/services/patient_record_result_contract.py:149)
   - finalize：[deep_agent_tool_runtime_service.py:5132](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-s1/backend/app/services/deep_agent_tool_runtime_service.py:5132)
   - 排队保存：[general_task_service.py:5280](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-s1/backend/app/services/general_task_service.py:5280)
   - 流式保存：[skill_run_service.py:906](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-s1/backend/app/services/skill_run_service.py:906)
   - detail/trace：[skill_run_router_service.py:1115](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-s1/backend/app/services/skill_run_router_service.py:1115)、[trace_view_service.py:28](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-s1/backend/app/services/trace_view_service.py:28)

4. **非病历 skill 不受影响**  
   专项验证无绑定时不调用新门禁，流式/排队输出与状态保持原行为，不覆盖原结构化结果，也不新增病历报告投影。

5. **测试命令与结果**  
   已确认导入本 worktree 的 `app`。从 `backend/`、设置指定 `TEST_PG_DSN` 和 `PYTHONPATH=.:..` 后执行：

   ```sh
   .venv/bin/python -m unittest discover -s tests -t . -p 'test_patient_record*.py'
   .venv/bin/python -m unittest discover -s tests -t . -p 'test_skill_run*.py'
   .venv/bin/python -m unittest discover -s tests -t . -p 'test_deep_agent*.py'
   .venv/bin/python -m unittest discover -s tests -t . -p 'test_*citation*.py'
   ```

   新专项 **20 项通过**；patient_record **731 项、9 个缺失旧 replay 错误**；skill_run **148 项、1 个已有名单断言失败**；deep_agent **256 项通过**；citation **59 项通过**。`git diff --check` 通过。

6. **未做事项**  
   未读密钥、调用真实模型、写主库、重启服务、操作其他 worktree、建表、提交或推送；未实施 UI/挂回、用药清单工具或临床正确性验收。