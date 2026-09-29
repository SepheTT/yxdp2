**M1.3 已完成，READY（工程与离线验证）。** 未 commit、push、切换分支或连接应用库。

改动包括身份服务、API、数据库任务表及配置、worker 注册、模型提示词、新增测试与三份首页夹具；另更新旧 schema 迁移测试。完整文件清单及行号见[交付说明](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m1.3/README.md:13)。

新增接口前缀为 `/api/v1/patient-records`：

| 方法、路径 | 权限 |
|---|---|
| `GET /versions/{id}/identity-candidates` | 本人只读用户或管理员 |
| `POST /versions/{id}/identity-matches` | 本人 member 或管理员 |
| `POST /versions/{id}/identity-confirmation` | 本人 member 或管理员 |

全部拒绝 `chat_first`；viewer 禁止确认。确认事务校验双方 revision、归属和有效状态，原子写入号码、审计、版本归属及最新指针，**不会自动挂接**。[接口实现](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/api/v1/patient_records.py:384)

后台使用现有 **`arq:queue`**：上传事务仅登记待办，不等待 Redis、OCR 或模型；worker 异步处理身份页，避免混入 KB 摄入流程。[调度实现](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_identity.py:246)

规则先提取，字段不明确时才走现有模型路由。所有候选必须逐字对应本页原文；回退结果拒绝，冲突全部保留。默认检查前两页，未找到号码时最多查至第五页。[提取实现](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_identity.py:93)

三份首页结果：

| 样例 | 实际提取 |
|---|---|
| 1 | 病案号 **1217263**；**第2次住院**；入院日期；两个医院名称候选 |
| 2 | 病案号 **590905**；**第7次入院**；门诊号 **2202120177**；医院 |
| 3 | 病案号 **124010052**；入院日期 |

样例 3 的既有首页 JSON 没有住院次数，未补造；也没有把病案号自动复制成住院号。[样例证据](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m1.3/README.md:61)

测试结果：

- 定向 **37/37 通过**，其中新增 19 条。
- 最终全量 **10,349 条**：91 failures、219 errors、63 skipped。
- 基线外仅有已知 **5 条 `ps` 沙箱失败**，未预期新增失败 **0**。[精确比对](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m1.3/baseline-comparison.json:1)

**未核实事项：**真实 OCR／模型质量、院内部署边界及真实 worker 重启闭环。本次未调用真实模型或 OCR；病历处理授权默认关闭，启用需显式配置实际端点。[部署限制](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m1.3/README.md:59)
---

## Claude 审核（2026-09-26）：通过

- 代码审阅：
  - 候选值必须逐字存在于原文片段中，且原文片段必须逐字存在于页面文字中；模型给出的坐标一律不采纳。
  - mock、回退和校验错误的结果全部拒绝；错误码按白名单处理，病历原文不会进入错误信息。
  - OCR 与模型调用必须通过按端点配置的传输授权，默认处于关闭状态。
  - 就诊匹配采取保守策略：必须在同一医院命名空间内、按优先级规则匹配；仅病案号相同只作为冲突提示，从不自动挂接。
  - 身份确认时锁定父记录、校验两侧的 revision 与上传人，版本序号在锁内分配。
- Claude 独立运行：病历相关的 3 个模块共 37 个测试全部通过；全量 10349 个测试与基线相比**没有新增失败**。
- 交给 M1.4 处理：手工修改或补充号码时，后端要求填写 `modification_basis`，前端需要提供可直接选择的预设依据（如"识别有误""补充未识别的号码"），不能强迫用户手写文字。
- 后续待办（暂不阻塞）：
  - 身份证号目前按明文保存在候选和号码记录中。样例为测试数据，正式上线前需要评估加密或脱敏方案。
  - 身份识别任务在被中断后标记为失败，目前只能改为手工录入，还不能重试。重试功能随 M2 的流水线一并实现。
