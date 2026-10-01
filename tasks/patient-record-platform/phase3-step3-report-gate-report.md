# 阶段 3 第 3 步交付记录

2026-10-01；worktree `yxdp2-wt-p3-s1`，分支 `feat/phase3-step1-run-context`，基线 `e3edd8545`。仅实现已授权 S3；未提交、推送、部署。

完成条件：宿主绑定病历的 deep_agent 运行先校验报告 JSON，阻断非法病历引用；流式和排队均保存同一校验结果，复看包含三种状态与实际引用；普通 skill 不启用新门禁。根因：已有文本引用投影会破坏 JSON，原排队结构化保存依赖 ECL，流式未保存 output_object_json；这些能力不能替代病历引用校验。

## 契约

新 owner：`backend/app/services/patient_record_result_contract.py`。

模型只能提交四个顶层字段：

- `encounter_ref`：严格等于宿主绑定的 encounter_id/version_id。
- `facts[]`：fact_id、dimension、raw_fields、assertion、record_refs。dimension 为 medication/diagnosis/lab/vital_sign/procedure/allergy/history/course/observation/other；raw_fields 是英文标识符到原文字面字符串的映射；fact_id 唯一。
- `issues[]`：problem、trigger、reasoning、fact_ids、basis_refs、recommendation。
- `gaps[]`：code、fact_ids。code 为 record_evidence_missing/basis_not_found/coverage_incomplete/recognition_uncertain。

宿主为报告、事实和问题写入 record_evidence_status（verified/blocked/not_found）、basis_status（source_verified/unverified/not_found）、clinical_review_status（固定 pending_pharmacist_review）。模型添加这些字段会被拒绝。

**2026-10-01 正文检查修订（用户选项 1）：** issues 四个字段允许自由分析，也支持 `{fact:ID}` / `{basis:source_ref}`。移除 CONNECTORS；确定性提取药名、数字+单位、日期和时间，检查是否见于该问题引用的 facts / 已校验 KB 段落。未匹配正文保留并标记 partial；非法事实引用或占位符仍 blocked。assertion 与 raw_fields 的原文字面门禁未改变。具体规则、字段、例子和本轮测试见文末修订记录；不宣称具备语义验证或药学适用性认证。

## 引用规则及失败语义

病历：通过 receipt_context 找到本 general_run 关联的 QA consumer；start_run_context 重新核对当前 actor、权限及绑定的文件/hash/parse/page manifest；lookup/resolve_excerpt/valid_subset 校验 returned、returned_to、citation_eligible、身份、content_hash 和字面范围。分类、搜索候选不可引用。只有 excerpt 或合法 start/end 的原文回执可用；页/URL/quality 必须存在，识别质量、扫描/手写标记及原有出处字段随宿主回执保留。

知识库：只接受本 run 的 skill_kb registry 中由 search_skill_kb 实际返回的回执；scope、registry、origin_run_id、runtime_owner、channel 必须匹配。模型只能提供 source_ref，公开来源完全来自宿主 receipt。无依据声明为 not_found；声明了不能核实的依据则 unverified，并写警告及审计，不改变已核验的病历状态。

JSON 损坏、重复 key、schema 不符、缺 facts 却写问题、未核验事实引用或非法占位符均使运行 failed。能校验的部分保留在结构化对象，blocked 事实/问题不进入已核实正文；失败原因写入 trace/warnings。自由正文的未匹配提及仅标记报告/问题 partial，运行沿用 success 并附警告；不新增数据库生命周期或新表。basis source_verified 仅表示来源收到并匹配，全部临床状态仍待药师审核。

## 接线及保存

- `deep_agent_tool_runtime_service.py:3830`：仅宿主 encounter_context 分支注入报告契约；`:5132`：在通用文本引用投影前校验；`:5776`：返回 validated output_object 与 host-only active 标记。
- 病历运行关闭未核验草稿的 transient preview，不收集模型生成的报告文件为公开产物；不借用 Evidence Token/ECL 文件门禁。patient_record 没有加入 KNOWLEDGE_GROUNDING_SCOPES，也没有被铸造成 KB token。
- `general_task_service.py:5280`：排队保存同一 output_object；同步 terminal 保存也支持该宿主标记。长报告不沿用普通运行的 32000 字截断。
- `skill_run_service.py:906`、`:1160`：流式只发送校验后渲染正文，保存对象/trace/warnings 与实际 failed 状态，再发 finish。保存异常不发成功 finish。
- `general_task_service.py:2569`：已校验的病历结果不再被旧创作 JSON 契约把渲染正文重新解析为 JSON。
- `skill_run_router_service.py:1115`、`trace_view_service.py:28`：detail/trace 投影状态及真实引用。没有改结果 ACL；病历挂回及权限贯通留在 S4。

非病历确认：专项执行无 encounter 的 finalize、stream 和 queue；新 validator 未调用，output/状态保持普通行为，原 output_object_json 哨兵不被顺带覆盖；detail 不新增 patient_record_report。另执行原 deep_agent 和 citation 集合。

## 原 S3 已执行测试（修订前历史结果）

从 backend 先执行：

```sh
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test PYTHONPATH=.:.. .venv/bin/python -c 'import tests.support.test_env; import app; print(app.__file__)'
```

输出为本 worktree 的 `backend/app/__init__.py`。全部测试使用禁止 .env/真实模型/主库/非本地网络的 test bootstrap，独立 PG schema 和私有 Redis。

下列命令均在 backend，设置：

```sh
export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test
export PYTHONPATH=.:..
.venv/bin/python -m unittest tests.unit.test_patient_record_result_contract tests.unit.test_skill_run_patient_record_result -v
.venv/bin/python -m unittest discover -s tests -t . -p 'test_patient_record*.py'
.venv/bin/python -m unittest discover -s tests -t . -p 'test_skill_run*.py'
.venv/bin/python -m unittest discover -s tests -t . -p 'test_deep_agent*.py'
.venv/bin/python -m unittest discover -s tests -t . -p 'test_*citation*.py'
```

最终结果：

| 集合 | 结果 |
|---|---|
| 新专项 | 20 tests，1.330s，OK |
| patient_record | 731 tests，213.792s，9 errors |
| skill_run | 148 tests，6.480s，1 failure |
| deep_agent | 256 tests，1.288s，OK |
| citation | 59 tests，0.386s，OK |

专项覆盖混合回执、invalid/foreign/未交付/candidate/hash/excerpt/冻结身份、非法范围、原文否定与质量提示、数字部分匹配、无KB/外来KB、损坏JSON/重复key/伪造状态/无facts、两条实际PG保存、正式detail owner检查与投影、重开一致、长报告、保存异常和非病历回归。模型为注入 fake response，不调用模型服务。detail 测试仅放行 test-only 功能开关，权限检查和数据库查询实际执行。

patient_record 的 9 errors 均为缺失历史 replay：Q05/Q07/Q10/Q24-r1/r2 与 Q20-r2；与 S2 相同。skill_run 失败是同一旧消费名单断言：实际有 api/v1/skill_test.py，没有 services/session_artifact_service.py；用 git grep HEAD 核对基线也如此。没有补造真实材料或修改无关旧断言。

最终日志：`/tmp/yxdp2-p3-s3-target-final-tests.log`、`/tmp/yxdp2-p3-s3-final-{0,1,2,3}.log`；相应隔离记录只包含 pharmacy_review_test，非本地连接尝试为 0。`git diff --check` 通过。

## 正文检查修订记录（2026-10-01）

目标：正常分析保留；未匹配提及按原始位置可见标记；结构错误继续阻断。根因在 `_issue_text` 的 CONNECTORS 白名单，无需改动回执、保存 owner、权限或通用 skill 路径。本轮仅修改 result contract、两个专项测试文件及本记录；已有 5 个接线文件前后 SHA 一致。

### 匹配规则

- 药名复用 LinearRAG `medical_ner._load_dictionary` / `drug_normalizer._ALIAS_MAP` 加载 drug_names.txt / drug_aliases.txt，使用已有 trie 最长匹配，固定别名归一，不调用模型 NER。词表扫描全报告事实；显式 drug/drug_name/medication/medication_name 原文字段，以及 medication 维度的 name 扩充本报告词表。其他事实可扩充词表，但只有本问题 fact_ids 引用的已核实事实能作为患者来源。
- 四个正文分别提取。患者匹配文本为引用事实的 assertion 与所有 raw_fields 值；不使用未引用事实、整张病历或 KB 药名给患者药名背书。
- 数字覆盖整数、小数、正负号及科学记数形式；固定单位支持 `/` 组成复合单位（mg/kg/d、mmol/L、5×10^9/L）。提取完整数字+单位后比较，10mg 不匹配 100mg，3mg/dL 不匹配 3.7mg/dL。
- 日期：YYYY-MM-DD、YYYY/MM/DD、YYYY.MM.DD、YYYY年M月D日、M月D日；时间：H:MM[:SS]、H时/点M分[ S秒]。不补年份、补零或跨格式换算日期。
- Unicode NFKC（全/半角）+ casefold + 空白归一；保留原始字符位置。日期时间保留边界；合法占位符在扫描时隔离，再由渲染器展开。
- 数字、日期、时间也可匹配本问题 basis_refs 中、本 run 实际返回且通过原回执校验的 KB excerpt，记为 matched_against=basis，不添加到 facts。两边都有相同提及则优先记录 basis。未引用、未返回、外来 run 或校验失败的 KB 不参与匹配。
- 不换算或计算：100mg ≠ 0.1g；2g ≠ 2000mg；48h ≠ 2天；100mg ≠ 100.0mg。

完整固定单位表（代码 `UNIT_SYNONYMS`）：

| 类别 | 同义拼写 |
|---|---|
| 质量 | mg/毫克；g/克；kg/千克/公斤；ug/μg/µg/mcg/微克；ng/纳克 |
| 体积 | L/升；mL/毫升；dL/分升；uL/μL/µL/微升 |
| 物质/活性 | mmol/毫摩尔；umol/μmol/µmol/微摩尔；mol/摩尔；mEq/毫当量；IU/国际单位；U/单位 |
| 时长 | h/hr/hrs/小时；min/分钟；s/sec/秒；d/day/days/天/日；week/weeks/周；month/months/个月 |
| 浓度/体征 | %/％；mmHg/毫米汞柱；kPa/千帕；℃/°C/摄氏度；bpm、次/分、次/分钟 |
| 长度/计数 | cm/厘米；mm/毫米；m/米；片、粒、支、滴、次 |

### 宿主结果字段

- 问题 prose_check：matched / unreferenced_mentions / blocked（结构错误不扫描）。
- prose_mentions[]：type=drug/quantity/date/time、text、normalised、field、start/end、matched_against=fact/basis/null。
- unreferenced_mentions[]：未匹配提及子集；start/end 为原始字段中 Python Unicode 字符的零起点、左闭右开位置，不是 UTF-8 字节偏移。
- 未匹配问题 record_evidence_status=partial，四段正文保留；全部匹配为 verified；结构错误为 blocked 且不进入公开正文。
- 报告与 audit 的 unreferenced_issue_count 统计问题数。报告状态 blocked 优先，其次 partial，再沿用 verified/not_found。basis_status 与 pending_pharmacist_review 不变。
- partial 运行仍 success，附 patient_record_unreferenced_mentions 警告；结构错误仍 failed。保存路径原样复用。

### 合成数据渲染例子

```text
已核实原文事实（仅字面来源校验）
[f1] 头孢噻肟钠预防用药48小时，剂量2g。

模型分析（待药师审核）
含未核实提及的问题：1 项
问题点：头孢噻肟钠预防用药已超过48小时，与指南推荐疗程不符
建议动作：请审核【未核实】阿司匹林【未核实】100mg的必要性
```

药名和数字命中不能验证“已超过”这一推理。指南 24小时若来自本问题已校验 basis excerpt，分析里的 24小时记为 basis 匹配，不成为患者事实。

### 本轮离线测试

在 backend 执行，统一设置 TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test、PYTHONPATH=.:..。test_env 禁止 .env、真实模型、主库及非本地网络。

先新增验收测试复现旧问题：17 tests，3 failures、3 errors（旧实现缺新字段，正常正文被阻断）。最终专项覆盖所有要求、日期时间与单位边界、未引用/外来 KB、原始位置及流式/排队保存复看；模型响应注入 fake。

本轮最终结果：

| 集合 | 结果 |
|---|---|
| 专项 | 28 tests，3.789s，OK |
| test_patient_record*.py | 739 tests，214.502s，9 errors |
| test_skill_run*.py | 148 tests，7.012s，1 failure |
| test_deep_agent*.py | 256 tests，1.313s，OK |
| test_*citation*.py | 59 tests，0.396s，OK |

四组使用 `.venv/bin/python -m unittest discover -s tests -t . -p '<pattern>'`。9 errors 均为同一旧 replay 目录缺文件：Q05/Q07/Q10/Q24-r1/r2、Q20-r2；1 failure 为旧 production_skill_runs_view 消费名单断言，基线 HEAD 也包含 api/v1/skill_test.py，而不包含 services/session_artifact_service.py。未补造历史资料或修改无关测试。

日志 `/tmp/yxdp2-prose-target.log`、`/tmp/yxdp2-prose-suite-{0,1,2,3}.log`；对应 isolation 目录内数据库连接仅 pharmacy_review_test，nonlocal-attempts.log 均为 0 字节。`git diff --check` 通过。完整回归仍不是全绿。

限制：字面命中不等于语义正确。否定、药名与剂量错误配对、时间关系、适应证、建议及患者/指南数字的语义归属不由此门禁判断。词表外且未出现在显式药名字段中的药名、无单位数字、中文数词及未列出的单位/日期格式可能漏检；全部模型分析仍需药师审核。不扩展 NER、模型判断或临床策略。

## 未做事项

未读/打印 .env 或密钥，未调用真实模型、写本机主库、重启服务、操作其他 worktree、建表、提交或推送。原未跟踪提示词保留。未实现 S4 UI/结果挂回与病历权限策略、S5 创作/发布试跑、用药清单工具；未验证真实模型质量、事实覆盖或临床正确性。

**READY：S3 离线专项交付；完整回归不是全绿，发布与临床验收未完成。**
