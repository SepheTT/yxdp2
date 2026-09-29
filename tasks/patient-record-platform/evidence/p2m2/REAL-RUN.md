# M2：交给 Claude 的六题真实运行与回放

本文件是待执行步骤，不是运行通过证据。Codex 未调用真实模型，未读 `.env`，未连接开发库，未启停服务。电子版是验收基准，扫描件仅检查提示；本轮不重跑第三层、不修改 M4 状态、不扩大为全量评测。

## 环境与冻结

1. 按项目 README 在获准的独立环境运行。核实分支 `feat/patient-record-center-phase1`、代码差异、六份任务提示词及 `system/patient_record_qa.md`，记录其哈希。数据库集成测试只用 `pharmacy_review_prp_test`；真实页面环境沿用用户授权的专用开发环境，不混用主库。
2. 本次新增 `patient_record_qa_runs.state_json` 与 `cancel_requested`，由现有 startup DDL 安装。运行 `test_patient_record_p2m1_pg.py` 与 `test_patient_record_p2m2_pg.py`（并发同key只执行一次、持久化取消、真实表中的消息与预算、模型替身的六步流及幂等回放），验证迁移和旧 M1 运行的历史读取；不要通过删除数据库解决迁移问题。
3. 核实六条 exact route 均为 `qwen3.8-27b`、thinking disabled，且没有 fallback。禁用模型或端点冲突必须停止报告，不能静默改模型。关闭 pi 做一次入口验证。
4. 在后端进程环境显式设置 `PATIENT_RECORD_QA_RECORD_CALLS=<受病历权限保护的绝对目录>`。目录中每个运行生成 `<qa_run_id>.jsonl`，含病历原文、模型输入输出，不要提交 Git，不要放公开下载目录。这里保存脱敏指标及录制文件哈希即可。
5. 固定 s1、s4、s5 的版本及解析、结构、分类批次；保存运行的 context_json。真实问题不能携带标准答案或参考关键词。

## 选题（仅 development/dev）

题源：`tasks/patient-record-platform/evaluation/phase2/questions-v2.json`。以执行时已审核冻结文件为准，必须再次确认下列 ID 的 `split=dev`；未冻结则先记录该限制，不宣称验收通过。

| ID | 样例 | 目的 |
|---|---|---|
| Q03 | s1 | 手术当日长期医嘱，原行分别保留，不自动去重或推断执行 |
| Q06 | s1 | 手术当日血氧时间与读数，检查原文补漏 |
| Q09 | s4 | 术前诊断可能，检查疑似、否定限定语 |
| Q14 | s4 | 术前计划与手术实际记录、起止时间的区别 |
| Q18 | s5 | 入院与出院诊断，以及排除语义 |
| Q20 | s5 | 入院记载的检验结果与正式报告的区别、未找到表述 |

不读取保留集标准答案调提示词。如选题文件更新导致 ID 不再属于开发集，按相同样例和维度选择 dev 替代题，记录变更，不替换为容易答对的题。

## 执行

1. 为每个固定版本创建 `session_type=patient_record` 会话并绑定；消息携带 `patient_record_binding_revision` 和固定 `client_message_id`。默认不传用户重点，题目照原文件发送。
2. POST `/api/v1/chat/sessions/{session_id}/messages`，接收现有 data-stream 的 `2:` 数据部分：`patient_record_progress`、`patient_record_result`。记录接收首进度和终态的时间。未核验草稿不得出现。
3. 对每道题保存运行 ID、两个消息 ID、绑定快照、最终 result、state_json 和录制哈希。核对六步顺序与预算账本；不能把“部分完成”当“完整执行”。
4. 逐条打开“第 N 版 · 第 P 页 · 看原页”。检查本轮 returned_sources，所有最终事实的出处均须来自 `read_original` 的本轮凭据；语义 verdict 的六项 checks 全部为 true。再由 Claude 对照 PDF 原页人工核实；模型通过只证明与可读转录相符。
5. 检查 X/Y/Z 与最终 facts 的 origin、candidate_ids、corrected 对齐。确认叙述命中实际进过补充抽取；覆盖跳过只能发生在完整表格行且记录比较键、区间和逐格依据。尤其看 s4/s5：不能因为分类存在就跳过原文查漏。
6. 在同一轮读取进度后主动断网，再 GET `/api/v1/chat/sessions/{session_id}/patient-record/runs/{qa_run_id}`；用相同 client_message_id 重发必须只读取原运行。比较模型请求数不得新增。刷新后答案、清单与出处一致。
7. 用单独记录的故障验证运行调用 POST `.../runs/{qa_run_id}/cancel`；取消后不追加新模型请求，已开始请求的预算保留，终态取消且不发布事实。另测相同 key 改内容或重点返回 409。故障验证不混入六题性能统计。
8. 单独重问一题并加用户重点，系统展开词仍保留；这属于加法测试，不拿额外重点后的结果替换默认六题成绩。扫描提示另用已有扫描来源或合成录制核实；若真实扫描辅助测试获准，独立报告，不能混入电子版验收分母。

## 每题必须记录的指标

- 实际模型名称、model/provider/config version、prompt hash、thinking 传递方式；是否接受 priority（未配置则走正常优先级）。
- 物理请求次数，包括失败和唯一全局重试；账本的 `input_reserved/output_reserved` 是保守上界，**不是实际 token**。实际 token 取 `budget.calls[].meta.prompt_tokens/completion_tokens`；无 usage 记“不可测”，不能写 0。
- 首进度耗时、六步耗时、总墙钟时间；服务端排队/推理分项只有服务提供时记录，否则写“不可测”。
- 各类别扫描条目数、搜索命中和实际读取范围；分类 X 条、原文补出 Y 条、纠正 Z 条；逐条映射、覆盖跳过比例、未处理和未核验范围。
- 每个失败、超时、重试、截断、分类不可用、未搜索页、部分完成原因；不剔除大题或失败题改善均值。
- 人工对照的漏答、字段错误、出处错误、限定语丢失、费用/医嘱/执行混淆、转录不完整及扫描风险提示。

## 离线重放

不连接数据库，不调用模型：

```bash
YXDP2_TEST_MODE=1 PYTHONPATH=backend <python> -m app.services.patient_record_qa_replay \
  --recording <private-dir>/<qa_run_id>.jsonl --output <private-dir>/<qa_run_id>-replay.json
```

重放校验逐行哈希、模型输入/提示词/schema 指纹、四工具调用顺序和参数。要求 `replay.complete=true`、`missing=[]`、`unconsumed=0`，事实结果与录制对齐。提示词变化应 fail closed，不能混用旧录制假装完成新提示词验收。耗时、取消和真实端点行为由真实运行证明，离线重放不证明这些。

## 预期与停止线

- 六步不被通用 chat/模型改写；调用 ≤17（常规最多16+1备用），输入预约 ≤192000、输出预约 ≤66000，墙钟 300 秒，45秒留给核验。核验最多4批、每批≤25条。
- 所有肯定答案通过成员关系、逐字摘录和逐条语义核验；错误引用、上一轮来源、未经读取的搜索候选全部拒绝。疑似/否定/计划保持原意；扫描事实带明确原页提示。
- “在本版已查范围内未找到”不能显示成“患者没有”。缺口在答案前，查找摘要常驻，详情折叠。
- 任何来源安全失败先停止，报告原始链路，不扩为全量评测。六题真实运行、数据库集成和浏览器原页未完成之前，工程离线通过不等于 M2 内容验收通过。
- 院内 vLLM 的 thinking transport 风险仍在：本次遵照要求未修改 `request_options.py`；部署验收不能用云端网关结果替代。
