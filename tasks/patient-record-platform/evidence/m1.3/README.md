# M1.3 身份候选与确认实施证据

## 范围与完成条件

目标：上传私有 PDF 后异步产生有原文依据的身份候选，由有权用户显式新建或追加就诊；任何候选都不能直接挂接就诊。

Now：最多 5 页的身份候选、持久化轮询、号码匹配参考、确认事务及号码摘要。
Later：完整长文解析、失败页面续处理、院内 OCR/模型实测。
Not needed：前端、管理员配置界面、搜索、第三层、两条已有就诊合并。

已保留用户原有的两个未跟踪 prompts 文件；没有 commit、push、切换分支或连接应用库。所有数据库测试通过 `tests.support.test_env` 强制使用指定的 `pharmacy_review_prp_test`，API 测试另外使用独立 schema。没有真实 OCR 或模型调用。

## 文件与实现依据

- `backend/app/services/patient_record_identity.py:28`：字段、配置、请求模型；`:93` 原文校验；`:115` 规则；`:134` 拒绝模型回退；`:142` 现有 resolver + exact structured client；`:160` 单页文字层/OCR；`:205` 有界逐页提取；`:246` 持久任务；`:288` ARQ 投递；`:310` 匹配。
- `backend/app/api/v1/patient_records.py:72`：未确认状态/已确认号码摘要；`:183` 上传事务登记任务；`:384` 三个新增接口；`:403` 确认事务。
- `backend/app/core/database_pg.py:607`：`encounter_identity_tasks`；`:4377` 旧待确认上传补任务及默认配置，幂等初始化。
- `backend/app/worker.py:942`：现有通用 worker 注册任务；`:952` 每 15 秒及启动时调度。
- `backend/app/llm/prompts/tasks/patient_record_identity_v1.md:1`：只提取原页原值的模型任务。
- `backend/tests/unit/test_patient_record_identity.py:1`、`backend/tests/fixtures/patient_identity/sample{1,2,3}.json:1`：新测试与首页夹具。
- `backend/tests/unit/test_patient_record_document_ownership.py:19`：旧 schema 回迁测试排除新增任务表，保持“迁移前”建模真实。

## API

前缀 `/api/v1/patient-records`。

| 方法与路径 | 权限和行为 |
|---|---|
| `GET /versions/{version_id}/identity-candidates` | 本人 viewer/member 或管理员；返回状态、原因、候选/出处、处理页号、版本 revision、配置版本 |
| `POST /versions/{version_id}/identity-matches` | 本人 member 或管理员；按提交的值返回同上传人有效就诊参考，不写挂接 |
| `POST /versions/{version_id}/identity-confirmation` | 本人 member 或管理员；新建或追加，管理员保持原上传人归属 |

全部拒绝 `chat_first`；viewer 不可 POST；非本人非管理员返回 404。权限由原 `_reader/_writer/_version/_encounter` 执行（`patient_records.py:30`）。

确认请求含 `revision`、`action=new|append`、`values=[{field,value,candidate_id?}]`、`modification_basis?`；追加必须含 `encounter_id` 和 `encounter_revision`。手填或改值必须提供依据；candidate_id 只能引用当前上传版本的候选；同字段冲突的次数/日期/医院等须选定一个。号码允许多项。

事务按父就诊→上传版本顺序加锁；复核归属、有效状态和 revision，锁内分配 upload_sequence；写号码、确认审计、挂接及最新有效指针，同成同败。确认过的版本不能重复确认或改挂（`patient_records.py:405`）。

## 后台与可信边界

使用现有 `arq:queue`，不把病历任务伪装成 KB 摄入，不新增 worker 服务。上传事务只写数据库待办，无 Redis、OCR、模型调用；提交后由现有 worker 的 cron 投递。重复投递用稳定 job_id 和数据库状态 CAS 防重复执行；工作线程中的同步解析不阻塞 ARQ 事件循环。超过 10 分钟的遗留 running 由调度标记 WORKER_INTERRUPTED；失败不冒充未找到，不改变版本 active/voided（`patient_record_identity.py:259`）。当前没有失败重试 API。

状态：`not_started / running / found / not_found / failed`。找到号码但某页或模型失败时，保留号码并返回 warnings；无号码且存在失败则为 failed。后台任务不承担 M2 完整文档进度。

默认先两页，有号码后停止；无号码再查第 3–5 页。扫描页（大面积位图且缺有效正文）强制 OCR 单页副本，映射回物理页号。文字层候选使用原始文字；位置只取解析器数据，不接受模型自报坐标。坐标必须包含完整候选引文，避免“次数 2”误框到“出生 2025 年”。OCR 坐标仅作为解析器提供的定位信息，不能替代原页人工核对（`patient_record_identity.py:93`、`:160`）。

规则先取标签＋原值；缺号码或标签字段无法可靠提取时才请求结构化模型。模型使用现有 task resolver 和 `call_structured_exact`，不指定模型、不更改全局默认；另外校验 llm_mode、tool_calls 和错误字段，拒绝 mock/无密钥/远端/schema 回退。全部候选都要求 value 原样包含于 snippet，snippet 原样包含于本页文字。冲突保留，不按姓名/身份证单独匹配就诊（`patient_record_identity.py:93`、`:134`、`:310`）。

## 系统配置与部署限制

`patient_record_identity_config` 默认：

```json
{"version":"patient_identity_v1","priority":["medical_record_no+admission_count","inpatient_no","manual_no"]}
```

审计 config_version 包含 version 和配置摘要；配置只能排列这三种规则，非法配置拒绝。号码保留前导零，无模糊匹配。匹配限定同上传人、医院/来源和有效版本；病案号＋次数必须来自同一份确认，不能跨版本拼接。只有病案号或日期/次数冲突时返回警示参考；用户仍须显式选择（`patient_record_identity.py:68`、`:310`）。

`patient_record_processing_policy` 分别声明 `ocr` 和 `model` 的部署授权，初始化默认 disabled/configured=false。启用需要对应项的 `mode=local_trusted|external_authorized`、`configured=true`、`endpoint` 精确匹配实际 OCR adapter 或 resolver 选定模型端点。复用既有 OCR 授权模式判定，不继承知识库授权，不允许端点变化后静默外传（`patient_record_identity.py:78`）。正式院内部署须由部署方明确批准实际服务及 adapter 的上游；本次未设置任何运行环境授权。

## 三份样例首页

夹具原样取自 `evidence/emr-probe-2026-09-26/s{1,2,3}_mineru_table_first.json` 的 `pages[0]`，没有重新调用 OCR。

| 样例 | 本次规则提取结果 |
|---|---|
| 1 | 病案号 1217263；次数 2，原文“第2次住院”；入院日期 2026年02月24日；济南市儿童医院、山东大学附属儿童医院两个名称候选 |
| 2 | 病案号 590905；次数 7，原文“第7次入院”；门诊号 2202120177；聊城市茌平区人民医院 |
| 3 | 病案号 124010052；入院日期 2024年01月02日；既有首页解析文字没有次数、医院名称，因此未提取 |

三份首页均未提取住院号、姓名和身份证号，不把病案号自动复制为住院号。样例 3 “第 N 次入院”的用户描述与既有 OCR JSON 存在证据缺口；需要对照原页另行核实，不能补造。实际值/片段/页号见 `sample-results.json:1`。

## 测试证据

- `tests-before.txt`：先写的 6 条测试，2 failures + 4 errors，缺接口/服务的预期红灯。
- `coordinate-before.txt`：重复数字导致误定位的定向失败复现。
- `tests-after.txt`：37/37 通过（19 条新增身份测试 + 18 条 M1.1/M1.2/M1.5 回归），耗时 8.764 秒。
- `backend-full.txt`：全量 unittest 原始输出。
- `baseline-comparison.json`：最终全量与用户指定失败基线的精确 test ID 差集。

运行命令：

```sh
export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest tests.unit.test_patient_record_identity tests.unit.test_patient_record_api tests.unit.test_patient_record_document_ownership -v
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py' -v
```

未核实：真实 OCR/模型转录质量、院内部署网络边界、真实 ARQ worker 的进程重启端到端运行；本次验证为源文本、合成扫描 PDF、mock 远端/队列与真实测试 PostgreSQL。M2 长文流程、前端及应用库迁移均未执行。

## 最终结果

READY：M1.3 工程实现与离线验证完成；不代表院内真实 OCR/模型质量验收。

- 定向 37/37 通过，其中新增 19 条；最终全量中的 19 条同样全部通过。
- 最终全量 10,349 条，181.514 秒：91 failures、219 errors、63 skipped（不是全绿）。
- 按唯一失败 test ID：基线 305，本次 309；基线外 5 条均为用户已说明的 ps 沙箱失败；未预期新增失败 0。
- 基线中的 `test_pilot_operations_pack_reports_candidate_smoke_batch_hold` 本次未失败；不据此宣称修复了其顺序相关问题。
- 5 条已知差异均关联进程起始时间/receipt；其底层读取使用 `ps`，见 `backend/app/services/document_distillation_process_identity.py:64`、`:266`。确切差集见 `baseline-comparison.json:1`。
- 文件哈希在最终全量前冻结，全量后全部一致；三份夹具与原 JSON 首页完全一致；`git diff --check` 无错误。见 `file-hashes.json:1`、`final-verification.txt:1`。
- 保留首轮全量日志 `backend-full-before-coordinate.txt`，最终准据为 `backend-full.txt:16215`。
