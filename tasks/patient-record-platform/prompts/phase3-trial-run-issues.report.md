**1、2、4 已修复；3、5 已完成分析。** 未调用真实模型、写主库、重启服务或提交。完整证据与收尾步骤见[报告](tasks/patient-record-platform/prompts/phase3-trial-run-issues.report.md)。

1. **取消不收尾**

   根因在 [skill_run_service.py:841](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-fix/backend/app/services/skill_run_service.py:841)：执行在线程中，终态写入却依赖 HTTP 流协程。客户端超时断流取消了协程，线程继续执行，返回结果无人收尾；原收尾函数也未正确识别 `cancelled`。

   已改为线程自己收尾，并在[同一事务](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-fix/backend/app/services/skill_run_service.py:1156)保存状态、结束时间、耗时、partial trace 和唯一终态事件。取消请求优先于步骤返回的 success/failed。**3 个新增回归通过**，包括真实测试库中的“取消→断流→步骤结束”。

   历史卡住运行没有改动。Claude 确认原执行者及子任务已退出后，可锁定该 run，校验 `studio_eval + running + cancel_requested_at`，定点更新为 `cancelled` 并追加恢复事件，同事务提交；保留已有来源和输出。结束时间注明为恢复时间，不能冒充历史准确停止时间。重复取消 API 无法补做收尾，勿使用全局 janitor。

2. **用量审计为空**

   根因在 [general_task_service.py:4188](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-fix/backend/app/services/general_task_service.py:4188)：工具调用使用 SSE，却没有请求 usage 尾包；现有解析器和审计字段已经支持用量。

   已加入 `stream_options.include_usage=true`。**3 个新增审计测试通过**：流式、非流式用量均落入现有列；provider 不返回用量时保持 NULL。历史 25 次调用无法补算精确 tokens，真实 provider 返回情况尚未验证。

3. **运行为什么长——仅分析**

   [完整工具返回持续追加到 messages](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-fix/backend/app/services/deep_agent_tool_runtime_service.py:4914)，没有累计体量限制。主要顺序如下：

   | 模型轮次 | 已还原的工具执行 |
   |---|---|
   | 1 | 两个无来源回执的上下文；很可能为概况、用药清单，名称与顺序未保存 |
   | 2 | 分类读取：basic_info 168 条、diagnosis 39 条，共约 **61.2 万字符** |
   | 3，145.442 秒 | 返回后读取第 28、29 页表格 |
   | 4 | 读取第 30 页表格，另一个无来源结果无法确定 |
   | 5–7 | 逐个读取第 11 页 blocks 25–30 |
   | 8 | 两个工具名称无法确定，无新增病历来源 |
   | 9–14 | 逐个读取第 10 页 blocks 24–29 |
   | 15–24 | 逐个读取第 10 页 blocks 23→14 |
   | 25 | 模型返回后观察到取消，没有继续读取 |

   固定快照回放：概况约 **14 万字符**，默认用药清单约 **5 万字符**。若首轮确为这两项，第 3 次调用前工具历史已约 **80 万字符**。大输入是 145 秒调用的最强本地解释，但缺少 tokens、TTFT 和 provider 排队数据，不能把全部耗时归因于输入。

   已交付原文共 25 个不同区间，无重复读取区间；其中大量正文只有 **5–67 字**，增加了串行模型往返。30 个 QA 表行都是普通读取上下文，state 为空，**不是 30 次病历问答**。

   | 方案 | 建议 |
   |---|---|
   | 精简概况、分类候选、清单投影，并按字节分页 | **先做，最直接击中本次大返回** |
   | 给病历运行设置累计历史预算，折叠旧导航结果 | 减量后仍超预算再做；保留可回读来源 |
   | 复用按页读取及 continuation | 减少小块往返，保留实际交付区间回执 |

   本项未改代码，未做真实性能试跑。

4. **Apply 422**

   离线复现确认是沙箱环境检查失败。根因在 [skill_service.py:3112](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-fix/backend/app/services/skill_service.py:3112)：仅使用宿主病历工具的候选也被强制要求 Docker 沙箱；Apply 原查询还遗漏了预检需要的输入、工具和兼容性字段。

   已读取完整版本，只对通过现有声明校验、无脚本/code/Node 要求的宿主病历候选延期检查沙箱。输入、证据要求、非法工具、bundle、引用脚本及代码沙箱检查保留。**5 个新增回归通过**，包含真实预检 Apply 和非法候选反例。

5. **预览结果查询 404**

   属于已有查询边界：[生产结果 view 明确过滤为 production_review](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-fix/backend/app/core/database_pg.py:7862)，所以 `studio_eval` 在 `/skill-runs/{id}` 和 events 返回 404。预览使用独立、限制 owner/admin 的查询接口。本项未改；复用正式结果页需要另行设计 preview 模式。

指定测试均已执行：

| 测试组 | 结果 |
|---|---|
| patient_record | 864 tests；9 个缺历史文件子测试错误，2 skipped |
| skill | 899 tests；16 failures、5 errors，3 skipped |
| general_authoring | 297 tests，通过 |
| deep_agent | 259 tests，通过 |
| 新增针对性回归 | **11/11 通过** |

剩余失败均在 `6a9207206` 基线复现；`git diff --check` 通过。

**READY：本次小修。NOT READY：完整测试全绿及真实试跑验收。**