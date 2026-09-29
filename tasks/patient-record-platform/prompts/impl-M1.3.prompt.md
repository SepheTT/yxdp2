你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`，M1.1 和 M1.2/M1.5 已提交）。实施阶段 1 的 **M1.3：身份候选与确认**。

这是高风险任务：身份一旦认错，病历就会挂到错误的就诊上。

# 必读

1. `tasks/patient-record-platform/phase1-plan.md`：重点读 §2.3、§2.9、§2.10、§2.13、§3.1、§3.4、§4.3，以及 §5 中 M1 的 M1.3
2. `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md`：B 节身份部分和 L 节
3. `tasks/patient-record-platform/emr-sample-parse-probe-2026-09-26.md`：三份样例首页的实际身份字段。例如样例 1 中"病案号 = 住院号 = 1217263"，并标有"第 2 次住院"；样例 2、3 首页有"病案号"和"第 N 次入院"
4. 已有代码：`backend/app/api/v1/patient_records.py`，M1.1 建立的 `encounters`、`encounter_identifiers`、`encounter_identity_confirmations`、`encounter_versions`

# 本任务范围

1. **身份候选提取（异步）**
   - 上传后，在后台只处理**身份候选页**：默认先处理第 1–2 页，没找到时再往后最多到第 5 页。
   - 电子页优先用文字层；扫描页（例如只有水印文字层的页）调用现有解析 / OCR 能力。请先读 `backend/app/parsing/pdf_router.py` 和 `backend/app/parsing/vlm_ocr_parser.py`，复用现有入口，**不要**实现完整的长文流水线（那是 M2）。
   - 后台执行要沿用现有的任务基础设施（先读 `backend/app/worker.py`、`backend/app/kb_worker.py`），不能阻塞上传请求。选哪个队列要说明理由。
   - 提取的字段：医院 / 来源、姓名（只作展示）、病案号、住院号、住院次数（第 N 次）、门诊号、身份证号、入院日期。
   - 做法：**先用规则**（标签 + 值，例如 `病案号[:：]\s*...`）；规则拿不准时，才通过现有模型路由调用结构化模型。
   - **硬约束**：每个候选值都必须能在该页文字中逐字找到，并记录页号和原文片段（有坐标时也记录坐标）。**找不到原文的候选一律丢弃。**模型调用出现 mock、缺密钥回退、远端失败回退或 schema 回退时，结果不得作为候选（见计划 §2.7 中关于 `backend/app/llm/client.py` 回退分支的说明）。
   - 同一字段出现冲突值时，全部保留，交给用户选择。
   - 提取状态要可以轮询：未开始 / 进行中 / 已找到 / 未找到 / 失败（附原因）。
2. **身份确认接口**
   - 用户确认候选、修改候选或手工添加号码。
   - 选择"新建一次就诊"，或者"作为自己已有某次就诊的新版本"（只能选择**同一上传人**的有效就诊）。
   - 确认时：写入 `encounter_identity_confirmations`（记录候选、确认值、修改依据、配置版本、匹配结果）；写入 `encounter_identifiers`（同一次就诊可以有多个号码）；设置版本的 `encounter_id` 和 `upload_sequence`；更新就诊的最新有效版本指针。上述操作用 revision 做并发校验。
   - 默认优先级为"病案号 + 住院次数 → 住院号 → 手工指定"，写成系统配置项，带配置版本号。**不做**管理员配置界面。
   - 在"作为已有就诊的新版本"时，返回同一上传人名下可能匹配的已有就诊（按优先级规则和号码匹配）作为参考，**不自动合并、不自动挂接**。
   - 作废的版本和就诊不参与匹配。
   - `chat_first` 被拒绝；`viewer` 不能确认；非上传人也不能确认（管理员可以代为确认，但归属仍是原上传人）。
3. 已确认的版本在列表 / 详情中展示号码摘要；未确认的版本展示候选状态。

# 明确不做

完整解析流水线、文书切分、搜索、第三层、合并已有两条就诊（M5）、前端、管理员配置界面。**严禁使用或配置 MiniMax-M2.7**，调用模型必须走现有路由，不得指定被禁模型。

# 测试（先写测试）

- 规则提取：用三份样例的首页文字作为测试夹具（可以从 `tasks/patient-record-platform/evidence/emr-probe-2026-09-26/` 下的 JSON 中截取首页文本）。样例 1 应得到病案号 1217263 及"第 2 次住院"；样例 2、3 同理，请按实际文字断言。
- 原文校验：模型返回原文中不存在的值时，该值被丢弃。
- 模型回退结果被拒绝。
- 冲突值全部保留。
- 确认流程：新建就诊；追加到自己的已有就诊；追加到他人或已作废就诊时被拒绝；revision 冲突；权限矩阵。
- 异步状态轮询；上传请求不会被阻塞。

运行环境：

    cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
    export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
    export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
    export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
    /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest <模块> -v

完成后跑全量测试，与 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt` 比对。不允许新增失败。已知情况：沙箱中与 `ps` 相关的 5 条失败；`test_medication_order_safety_readiness_scripts` 在全量运行时存在顺序相关的偶发失败。

# 纪律

不要 commit、push 或切换分支；不连接应用库；只改必需的文件；每个判断附 `路径:行号`；证据放到 `tasks/patient-record-platform/evidence/m1.3/`。

# 最终回复

中文，写明：改动文件；新增接口（方法、路径、权限）；选用的后台队列及理由；规则与模型的分工；三份样例首页的提取结果；测试统计；全量比对结果；风险与未核实事项。
