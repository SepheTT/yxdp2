# 说明文字不写内部编号：本机实施与小样验证

只在逐项检查的通用回答要求里加了一句话，结构字段和证据校验没有改。
编号没有消失：两份病历的命中项分别为旧 2 → 新 2、旧 7 → 新 12；检验样例被既有参数冲突阻断。
第一份 16 项标签一致，第二份 22/76 项标签变化；已签封项的引用核对仍全部为“已核对依据”，但模型选用的引用集合不完全相同，不能说结论和出处都没变。

## 目标与实施前调查

- 工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-noid`，分支 `fix/packet-prose-no-internal-ids`，基线 `2f153de73e332aa508803062ec47e2f40a3fc5b5`。
- 仅新增说明文字要求和对应测试；不改技能、字段、校验、模型路由、旧结果、前端或运行服务。不提交、不部署、不连接测试机。
- 验收：提示全部变体含要求，原提示其余字节及用户消息不变；相关容量测试通过；三个指定输入各一次进程内运行，逐项比较标签、编号、引用核对、自动结论率与 token。

### 连带影响（修改生产文件之前已调查）

| 身份或机制 | 证据与影响 | 最小决定 |
|---|---|---|
| packet-answer/v2、input/role/scope 契约 | `per_check_packet_contract.py:415` 冻结结构；`packet_v2_input.py:255,260,275` 的提示常量不在冻结版本中。字段和语义不变 | 不升契约版本 |
| route_identity / runtime_config / content_hash | `packet_v2_contract.py:272` 只绑定路由；`patient_record_publish_service.py:17,28` 的内容指纹只含版本内容和包文件，不含平台提示常量 | 不改路由或已发布版本；新运行不会因这句话报技能内容漂移 |
| 实送身份、容量收据、计划 | `packet_v2_input.py:657,674` 的消息/manifest/request hash 包含系统文字；`packet_v2_capacity.py:162` 按最终消息计数 | 新请求自动有新 hash 与计数，不复用旧收据；边界页可能增加分页或被容量门拒绝，不抬预算 |
| packet-final-messages/v1 | `packet_v2_input.py:688` 和 `packet_v2_capacity.py:162` 的 tokenizer、wrapper+64、1.02 margin、+2048 算法不变 | 不改计数策略版本；对新增文字重新精确计数 |
| 取材复用 | `packet_narrative_preparation.py:231`、`packet_material_selection.py:198` 的键绑定版本、来源计划、路由，不含判断提示 | 保留既有复用；不清缓存、不重新入库 |
| 旧运行读取/复核/恢复 | `validate_manifest()` 使用保存的 serialized_messages，不与现提示对比；旧结果直接读取不重写。`per_check_packet_service.py:938,1050,1073` 在恢复时重新组补问/计划，会因提示变更触发 request/checkpoint 或 plan identity drift | **不声称跨代码版本的未完成运行可无缝恢复**；保留 fail-closed，不绕过漂移校验。本轮只保证新运行，旧结果不修。变更运行中版本前应先排空在跑任务；另做历史恢复协议会超出本次一句话范围 |

无需额外改契约、收据或缓存代码。将同一句放进两份基础提示，唯一标签版、作者正文版、宿主角色版和补问自动继承，避免多份文字不一致。

### 小样预检

已用主仓 venv、工作区根目录和 `sys.path.insert(0, ROOT/'backend')` 导入；断言 `packet_v2_input.__file__`、`skill_run_service.__file__` 均在本工作区。只在进程内通过现有 `_load_env_file` 读取主仓配置，未打印/写入密钥；确认 live DB 为本机 pharmacy_review、非 mock、registry=true。

前两份指定技能版本路由均为 `qwen3.6-35b-a3b`，参数与批准路由一致。第三份 `b7cec65b-8186-4239-81e6-78a514c8af45` 同样指向该模型，但版本 `thinking=enabled`，路由批准 `thinking_modes=['disabled']`，`freeze_route → freeze_capacity` 抛 `packet_generation_parameter_unsupported`。不改参数/路由，不冒充真跑成功。

## 消费点清单（当前工作区行号）

文件路径下表均相对 `backend/app/services/`。没有另一个补问系统提示；修复原因进入 user 消息，系统要求沿同一 request() 组装。

| 消费点 | 文件:行 | 本次处理 |
|---|---|---|
| 公共要求 | `packet_v2_input.py:255` | 单一常量 PROSE_REQUIREMENT |
| 历史 scope 字段版 SYSTEM | `packet_v2_input.py:260,273` | 原提示末尾追加公共要求 |
| packet-answer/v2 版 SYSTEM_V2 | `packet_v2_input.py:275,289` | 原提示末尾追加同一句 |
| 唯一标签范围版 SYSTEM_UNIQUE_LABEL | `packet_v2_input.py:292` | 从 SYSTEM_V2 派生，继承一次 |
| 版本选择及 response_requirements | `packet_v2_input.py:582,585` | 上述三版择一，未改变 |
| 作者正文投影追加说明 | `packet_v2_input.py:299,588` | AUTHOR_INSTRUCTIONS 追加在选中系统提示后，保留公共要求 |
| 宿主证据角色替换：现代版与历史版 | `packet_v2_input.py:590,591,595,596` | 两组 replace 只改角色说明，不命中新要求；继承一次 |
| 原文/背景压缩各版 | `packet_v2_input.py:605,618`；`packet_v2_background.py:14,18,24` | render 追加可逆背景说明，新句完整保留 |
| 常规分页、容量试组包及最终组包 | `packet_v2_input.py:715,723,748`；`per_check_packet_service.py:1051` | 全部调用 request() |
| 首次发送与 HTTP 重试 | `per_check_packet_service.py:793,806`；`general_task_service.py:7224,7249,7301` | 消费已组装 messages，不产生另一套回答要求；重试不重写 |
| 补问/重答/格式和菜单修复 | `packet_layered_evidence.py:253,260` → `per_check_packet_service.py:830,837` → `packet_v2_input.py:580` | repair_requests 与同一 system 同时发送；缺答、重复身份、字段错误、菜单错误均继承 |
| 已存响应复核时推导下一轮 | `per_check_packet_service.py:938` | 仍走 request()；旧消息恢复漂移边界见调查 |
| 实送消息复核 | `packet_v2_input.py:751`；`packet_layered_evidence.py:18,28` | 验保存消息/manifest，不用当前文字重写旧材料 |

检索范围为 `packet_v2_*.py`、`packet_layered_evidence.py`、`per_check_packet_service.py` 和全仓 `packet_v2_input` 导入点。v1 单对象旧工具循环、一般聊天、取材整理/背景选择的提示不是本次 packet 回答提示，不跨运行时修改。

## Diff 与单测

公共文字为：

> reason、recommendation、scenario里用材料中的名称、日期或位置指代对象和资料；对象ID、检查ID、材料编号只写在object_id、check_id、basis.ref里，不写进说明文字，也不要用“同某某”代替完整说明。

生产文件只改 `backend/app/services/packet_v2_input.py`：新增一个常量，追加给 SYSTEM 与 SYSTEM_V2。无删除/替换说明文字的后处理，无新门禁，无业务判断，无版本/路由/预算更改。测试文件为新增 `test_packet_v2_prose.py` 与必要调整既有 `test_b6b_background_grouping.py`。

`backend/tests/unit/test_packet_v2_prose.py` 新增 3 个测试：

- 三份完整基础提示删去新增句后的 SHA256 与 main 基线逐字一致。
- 48 种组合：三种输出提示 × 作者投影 × 宿主角色 × 原文/压缩背景 × 首答/补问。每份都恰含一次新要求；其余系统文字、全部 user 消息、结构 ID、引用映射保持一致；manifest 与最终容量收据均通过复核。
- 合成 tokenizer 对最终消息精确计数，沿用 wrapper、margin、固定预留；未修改算法以迎合测试。

实际命令（仓库根）：

    PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_packet_v2_prose backend.tests.unit.test_packet_v2_capacity backend.tests.unit.test_packet_v2_projection backend.tests.unit.test_b2_fix10 backend.tests.unit.test_packet_v2 -v

首次结果行：`Ran 55 tests in 2.730s` / `OK`。日志 `/private/tmp/noid-validation/unit.log`。

选测发现 `test_b6b_background_grouping.py:212` 的旧黄金断言固定了整个 system/message/manifest 哈希，新增句必然令其失败。选测完整结束后，仅对这一个对应测试做必要处理：**原 4 组黄金哈希值全部保留**，移除授权新句后重组仍须精确命中旧基线；当前实际请求必须只多该句，user 消息保持相同，旧/新 manifest 都验证。没有直接把黄金值覆盖成新值来掩盖其他差异。该模块也补足了 background-rows/v2 原文/压缩、首答/补问 4 种组合的覆盖。

最后将同一单测命令追加 `backend.tests.unit.test_b6b_background_grouping`，实际结果行：**`Ran 70 tests in 2.875s` / `OK`**。日志 `/private/tmp/noid-validation/unit-final.log`。测试清单、容量预算、算法、生产契约均未改。

另对三份旧运行共 14 个真实保存页做零模型只读重组：旧 manifest 全部有效、已发布内容指纹 3/3 未漂移；重组 messages 去掉新句后与旧消息 **14/14 逐字相同**。新 U 每页增加 58–59 token，14/14 仍在原冻结输入预算内；request_id 均改变。这证明本轮不需要改容量、内容或计数策略版本，同时也证明旧请求不能冒充新请求恢复。详见临时证据 `impact.json`。

## 进程内真跑方式与限制

复用仓库现有 `scripts/diagnostics/replay_label_reference_trial.py:27` 的 `stream_skill_run()` 进程内入口，复用旧运行的 general_input、调用者与精确技能版本。没有建立新运行框架。`run_purpose=studio_eval`、`lifecycle_enforcement=allow_non_active` 只为精确选定版本作本机验证，不发布内容、不改版本。主仓 `.env` 只读加载至本进程；没有写配置文件或打印密钥。

解释器 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`；启动 cwd 为本工作区根，导入前把 `本工作区/backend` 插到 sys.path[0]。启动日志同时打印并断言：

    packet_v2_input.__file__ = /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-noid/backend/app/services/packet_v2_input.py
    skill_run_service.__file__ = /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-noid/backend/app/services/skill_run_service.py

全部实际模型调用的 `llm_call_audit.model_name` 均为 `qwen3.6-35b-a3b`，沿技能当前路由，没有模型或生成参数覆盖。分页线程在同一 Python 进程执行（`per_check_packet_service.py:1106`），临时验证脚本将 `ArqRedis.enqueue_job` 设为抛错保护；没有进入共享 Redis 队列。两份新运行的 12 个实送请求全部含新句，12 个封签和 delivery_hash 复核全部通过。没有重启/修改主仓服务。

### 运行状态不能记成成功

首次入口尝试 `c585fa29-5241-42c7-97f8-c8114e6ee6c3`、`58eabc1c-af16-4ee6-b6c5-b1ed4aba0a56` 在创建主仓 `sandbox_staged/<run_id>` 时权限失败，均 **0 模型调用**。没有删这些记录。

随后只把本次验证的 `SANDBOX_STAGED_DIR`、`EXTERNAL_ARTIFACT_ROOT`、`QC_LLM_TRACE_DIR` 指到 `/private/tmp/noid-validation/` 子目录；原资料 STORAGE_ROOT、路由与模型参数不变。每份实际模型判断只跑一次。两份模型页已全部签封成功，但根运行在自动导出归档时仍要写 `STORAGE_ROOT/artifacts/<run_id>`（`deep_agent_tool_runtime_service.py:3925` → `general_agent_runtime_service.py:718,723`），遭写权限拒绝，最终 status=failed、error_stage=execution。**未为此再次调模型，也未重写根结果或绕过归档/权限校验。**

因此下表“新”来自 `workflow_v2_iteration_items` 中已成功、签封有效的逐项结果，而非成功的根报告；根 `output_object_json` 为空。足以观察本句对真实模型回答的表现，不代表完整产品流程验收通过。此环境限制与“新结果仍漏编号”是两个独立事实。

检验样例当前版本 thinking=enabled，但路由只批准 disabled，预检 `freeze_capacity()` 返回 `packet_generation_parameter_unsupported`。第三份没有新运行、没有模型调用；没有偷偷改 thinking、换模型或用旧参数伪装为当前路由。

### 样例锚点

| 样例 | 技能 / 版本 | encounter / version | 旧运行 | 新运行与状态 |
|---|---|---|---|---|
| 1 | d4898708-9617-402f-8d56-159197c6c4ce / 08357c6f-e9ef-4354-abc0-7ccac21f484d | b97c05dd-9440-428a-a08e-26df74db533e / eeb87d84-c982-499b-952c-a6331d303e6c | 33bcc356-1ee6-47e3-9ab6-9f6e27f9e03b | 4daa3031-eb9b-464b-a9e5-95fb72414420；2/2 判断页成功，根导出失败 |
| 2 | 同样例 1 | 8c09c370-9985-407d-9374-3385b674d445 / 605e53a4-b45b-445d-9779-c725afbc0909 | 1c9540fc-e8cf-4142-996c-747a16d1878d | 4f979ab8-c352-4a16-82a4-7f4fb10f6a59；10/10 判断页成功，根导出失败 |
| 3 | e1237edd-7327-4e86-b29b-df2f2f60c6e3 / b7cec65b-8186-4239-81e6-78a514c8af45 | 1200607d-871e-45c6-9354-64c4252706c1 / 49305841-3125-409d-afb9-c41295a39643 | 5e6f201b-708b-4b59-82b4-3f779970484c | 预检阻断，未新建运行 |

## 编号、结论、引用与自动结论率

所有“旧 → 新”均为保存值，未删号、未二次改写。编号严格按 `rs_[0-9a-f]{8,}`、`\bE\d{4}\b` 扫描 reason/recommendation；每项每类只计一次，并集按项去重。第三份新值为“未跑”，不是 0 命中。

| 样例 | reason rs 项 | reason E 项 | recommendation rs / E 项 | 命中并集项 | 自动结论率 | 标签变化 |
|---|---:|---:|---|---:|---|---|
| 1 | 2 → 2 | 0 → 0 | 0/0 → 0/0 | 2 → 2 | 12/16 (75.00%) → 12/16 (75.00%) | 0/16 |
| 2 | 2 → 1 | 5 → 11 | 0/0 → 0/0 | 7 → 12 | 66/76 (86.84%) → 64/76 (84.21%) | 22/76 |
| 3 | 0 → 未跑 | 10 → 未跑 | 0/0 → 未跑 | 10 → 未跑 | 20/20 (100%) → 未跑 | 无法比较 |

自动结论率按本次题面“有结论且不需人工”计算：adopted，conclusion_code 属 issue/no_concern/not_applicable/out_of_scope，无 gap_reasons；分母为全部应查项（16、76、20）。这包含有明确结论的“不适用”。平台内置更窄的 automatic_pairs 只计 issue/no_concern：样例 1 为 8/16 → 8/16，样例 2 为 46/76 → 47/76，样例 3 旧为 20/20。统一的 pending_pharmacist_review 是人审流程状态，没有把它误算为所有项均需人工。

### evidence_floor 与 evidence_warnings

| 样例 | evidence_floor verdict 旧 → 新 | needs_manual 旧 → 新 | 有告警项 旧 → 新 | 引用集合（角色+物理位置+摘录）完全相同项 |
|---|---|---|---|---|
| 1 | 已核对依据 16 → 16；无其他 verdict | true → true（新为签封项推导，无成功根报告） | 16 → 16 | 3/16；另 13 项集合或摘录变化 |
| 2 | 已核对依据 76 → 76；无其他 verdict | true → true（同上） | 65 → 67 | 4/76；另 72 项集合或摘录变化 |
| 3 | 已核对依据 20 → 未跑 | false → 未跑 | 20 → 未跑 | 无法比较 |

引用集合比较排除了每次新生成的 source_ref/request_id/receipt 身份，并沿各项 request_id+wire_ref 回 host_map；比较物理 unit/document/locator、知识 document_id/projection_id/parse_run_id、规则身份、角色与 quote 的去重集合；不是拿必然变化的请求哈希判“出处变化”。集合不相同不等于来源伪造，告警不等于硬拒绝。新旧标签波动和引用选择变化只如实记录，没有据一次样本断言是这句话把结论“改坏了”。

| warning code | 样例 1 旧 → 新 | 样例 2 旧 → 新 | 样例 3 旧 → 新 |
|---|---:|---:|---|
| basis_extra_fields_ignored | 0 → 0 | 0 → 2 | 0 → 未跑 |
| evidence_bound_to_other_check | 2 → 3 | 5 → 7 | 0 → 未跑 |
| literal_claim_unverified | 5 → 3 | 43 → 41 | 0 → 未跑 |
| literal_quote_unverified | 3 → 0 | 24 → 18 | 0 → 未跑 |
| object_original_basis_missing | 4 → 0 | 30 → 16 | 0 → 未跑 |
| reference_original_basis_missing | 12 → 13 | 26 → 40 | 20 → 未跑 |

计数是每个 item 内 warning 记录数，未将 warning.mentions 内多次文字匹配扩增为多条 warning。basis/quote 校验和分层告警策略没有改；12 页新封签中没有硬拒绝项。

### 正常业务编码单列

本轮 reason/recommendation 的全部 E 正则命中都能绑定到**该项 request_id 对应的 host_map 材料编号**；每个命中编码也均未作为字面编码出现在该请求的材料原文中。旧样例 2 共 8 个“项×字段×不同 E 号”，新样例 2 共 20 个，旧检验样例共 10 个；其余为 0。没有发现可归为医保/项目等正常业务编码的命中，正常业务编码计入泄漏数为 0。没有把所有 E 开头的字符串一概清除或统计为泄漏。

## 全部（对象、检查项）标签对照

`—` 表示未产生新回答；同一行给出的是同一对象与同一检查项，不按显示顺序猜配。检查项使用结构 check_id，未写患者名称或业务叙述。

### 样例 1

| object_id | check_id | 旧标签 | 新标签 |
|---|---|---|---|
| rs_86044ba6232e998f9d8db816a80c4187 | check_18850ed9100072d361894fc2 | issue | issue |
| rs_86044ba6232e998f9d8db816a80c4187 | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_86044ba6232e998f9d8db816a80c4187 | check_9d2f9ba8ade82f5e66060a2d | not_applicable | not_applicable |
| rs_86044ba6232e998f9d8db816a80c4187 | check_493a0e74ece74d94b96aaf7c | manual_required | manual_required |
| rs_44119513387c3a74f4016980ef5388b9 | check_18850ed9100072d361894fc2 | issue | issue |
| rs_44119513387c3a74f4016980ef5388b9 | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_44119513387c3a74f4016980ef5388b9 | check_9d2f9ba8ade82f5e66060a2d | not_applicable | not_applicable |
| rs_44119513387c3a74f4016980ef5388b9 | check_493a0e74ece74d94b96aaf7c | manual_required | manual_required |
| rs_28f73e2fdcbe44a115c991a0ad96181f | check_18850ed9100072d361894fc2 | issue | issue |
| rs_28f73e2fdcbe44a115c991a0ad96181f | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_28f73e2fdcbe44a115c991a0ad96181f | check_9d2f9ba8ade82f5e66060a2d | not_applicable | not_applicable |
| rs_28f73e2fdcbe44a115c991a0ad96181f | check_493a0e74ece74d94b96aaf7c | manual_required | manual_required |
| rs_523c5b389cdee6c67aa83b25a73b9ed1 | check_18850ed9100072d361894fc2 | issue | issue |
| rs_523c5b389cdee6c67aa83b25a73b9ed1 | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_523c5b389cdee6c67aa83b25a73b9ed1 | check_9d2f9ba8ade82f5e66060a2d | not_applicable | not_applicable |
| rs_523c5b389cdee6c67aa83b25a73b9ed1 | check_493a0e74ece74d94b96aaf7c | manual_required | manual_required |

### 样例 2

| object_id | check_id | 旧标签 | 新标签 |
|---|---|---|---|
| rs_69faf93d87bd844efdb0dde4059ef9e5 | check_18850ed9100072d361894fc2 | issue | no_concern |
| rs_69faf93d87bd844efdb0dde4059ef9e5 | check_0c95012357a1ec58fe8730b2 | no_concern | manual_required |
| rs_69faf93d87bd844efdb0dde4059ef9e5 | check_9d2f9ba8ade82f5e66060a2d | not_applicable | not_applicable |
| rs_69faf93d87bd844efdb0dde4059ef9e5 | check_493a0e74ece74d94b96aaf7c | not_applicable | not_applicable |
| rs_2989f5e360f1560970a7db191c42a1a0 | check_18850ed9100072d361894fc2 | no_concern | no_concern |
| rs_2989f5e360f1560970a7db191c42a1a0 | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_2989f5e360f1560970a7db191c42a1a0 | check_9d2f9ba8ade82f5e66060a2d | manual_required | not_applicable |
| rs_2989f5e360f1560970a7db191c42a1a0 | check_493a0e74ece74d94b96aaf7c | manual_required | no_concern |
| rs_30cdfb5aef7ab645c885843f4c77dd75 | check_18850ed9100072d361894fc2 | no_concern | no_concern |
| rs_30cdfb5aef7ab645c885843f4c77dd75 | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_30cdfb5aef7ab645c885843f4c77dd75 | check_9d2f9ba8ade82f5e66060a2d | not_applicable | not_applicable |
| rs_30cdfb5aef7ab645c885843f4c77dd75 | check_493a0e74ece74d94b96aaf7c | manual_required | no_concern |
| rs_68e23e08d841bcae99dd14855b6d6ff9 | check_18850ed9100072d361894fc2 | no_concern | no_concern |
| rs_68e23e08d841bcae99dd14855b6d6ff9 | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_68e23e08d841bcae99dd14855b6d6ff9 | check_9d2f9ba8ade82f5e66060a2d | not_applicable | not_applicable |
| rs_68e23e08d841bcae99dd14855b6d6ff9 | check_493a0e74ece74d94b96aaf7c | manual_required | no_concern |
| rs_434f736dd8bc18497b014dc3f5a34b2f | check_18850ed9100072d361894fc2 | no_concern | issue |
| rs_434f736dd8bc18497b014dc3f5a34b2f | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_434f736dd8bc18497b014dc3f5a34b2f | check_9d2f9ba8ade82f5e66060a2d | not_applicable | not_applicable |
| rs_434f736dd8bc18497b014dc3f5a34b2f | check_493a0e74ece74d94b96aaf7c | not_applicable | manual_required |
| rs_202932b4b4192770ef0eb9f4df75b5b7 | check_18850ed9100072d361894fc2 | no_concern | issue |
| rs_202932b4b4192770ef0eb9f4df75b5b7 | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_202932b4b4192770ef0eb9f4df75b5b7 | check_9d2f9ba8ade82f5e66060a2d | not_applicable | not_applicable |
| rs_202932b4b4192770ef0eb9f4df75b5b7 | check_493a0e74ece74d94b96aaf7c | not_applicable | manual_required |
| rs_bed9d7d8bc9163f1c7aefbae960d5521 | check_18850ed9100072d361894fc2 | no_concern | no_concern |
| rs_bed9d7d8bc9163f1c7aefbae960d5521 | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_bed9d7d8bc9163f1c7aefbae960d5521 | check_9d2f9ba8ade82f5e66060a2d | not_applicable | manual_required |
| rs_bed9d7d8bc9163f1c7aefbae960d5521 | check_493a0e74ece74d94b96aaf7c | no_concern | no_concern |
| rs_71ba7e99f8d490d72509ec08333f430e | check_18850ed9100072d361894fc2 | no_concern | no_concern |
| rs_71ba7e99f8d490d72509ec08333f430e | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_71ba7e99f8d490d72509ec08333f430e | check_9d2f9ba8ade82f5e66060a2d | not_applicable | manual_required |
| rs_71ba7e99f8d490d72509ec08333f430e | check_493a0e74ece74d94b96aaf7c | no_concern | no_concern |
| rs_59a3d424e0a8fc76b24f98630e756367 | check_18850ed9100072d361894fc2 | no_concern | no_concern |
| rs_59a3d424e0a8fc76b24f98630e756367 | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_59a3d424e0a8fc76b24f98630e756367 | check_9d2f9ba8ade82f5e66060a2d | not_applicable | not_applicable |
| rs_59a3d424e0a8fc76b24f98630e756367 | check_493a0e74ece74d94b96aaf7c | manual_required | manual_required |
| rs_86904558a5506e68e5259c4d74d0c64f | check_18850ed9100072d361894fc2 | no_concern | no_concern |
| rs_86904558a5506e68e5259c4d74d0c64f | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_86904558a5506e68e5259c4d74d0c64f | check_9d2f9ba8ade82f5e66060a2d | not_applicable | not_applicable |
| rs_86904558a5506e68e5259c4d74d0c64f | check_493a0e74ece74d94b96aaf7c | manual_required | manual_required |
| rs_19e596faee67eb41175146a8a5e444dd | check_18850ed9100072d361894fc2 | no_concern | no_concern |
| rs_19e596faee67eb41175146a8a5e444dd | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_19e596faee67eb41175146a8a5e444dd | check_9d2f9ba8ade82f5e66060a2d | no_concern | no_concern |
| rs_19e596faee67eb41175146a8a5e444dd | check_493a0e74ece74d94b96aaf7c | no_concern | no_concern |
| rs_ee009e38106ed2c3f7aed92cc7222dee | check_18850ed9100072d361894fc2 | no_concern | no_concern |
| rs_ee009e38106ed2c3f7aed92cc7222dee | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_ee009e38106ed2c3f7aed92cc7222dee | check_9d2f9ba8ade82f5e66060a2d | no_concern | no_concern |
| rs_ee009e38106ed2c3f7aed92cc7222dee | check_493a0e74ece74d94b96aaf7c | no_concern | no_concern |
| rs_54abaccfa47fe2b4ddc8be97527f8918 | check_18850ed9100072d361894fc2 | no_concern | no_concern |
| rs_54abaccfa47fe2b4ddc8be97527f8918 | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_54abaccfa47fe2b4ddc8be97527f8918 | check_9d2f9ba8ade82f5e66060a2d | not_applicable | manual_required |
| rs_54abaccfa47fe2b4ddc8be97527f8918 | check_493a0e74ece74d94b96aaf7c | not_applicable | manual_required |
| rs_77d1160227771b62bcaf2fd6a11b9c6b | check_18850ed9100072d361894fc2 | no_concern | no_concern |
| rs_77d1160227771b62bcaf2fd6a11b9c6b | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_77d1160227771b62bcaf2fd6a11b9c6b | check_9d2f9ba8ade82f5e66060a2d | manual_required | manual_required |
| rs_77d1160227771b62bcaf2fd6a11b9c6b | check_493a0e74ece74d94b96aaf7c | no_concern | manual_required |
| rs_e3e5bcc9e873efdda5028b4115ea9d7f | check_18850ed9100072d361894fc2 | no_concern | no_concern |
| rs_e3e5bcc9e873efdda5028b4115ea9d7f | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_e3e5bcc9e873efdda5028b4115ea9d7f | check_9d2f9ba8ade82f5e66060a2d | not_applicable | not_applicable |
| rs_e3e5bcc9e873efdda5028b4115ea9d7f | check_493a0e74ece74d94b96aaf7c | no_concern | not_applicable |
| rs_5bc66f8e0039252523e30e37ed6e90fd | check_18850ed9100072d361894fc2 | no_concern | no_concern |
| rs_5bc66f8e0039252523e30e37ed6e90fd | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_5bc66f8e0039252523e30e37ed6e90fd | check_9d2f9ba8ade82f5e66060a2d | not_applicable | not_applicable |
| rs_5bc66f8e0039252523e30e37ed6e90fd | check_493a0e74ece74d94b96aaf7c | manual_required | no_concern |
| rs_df7720b5fe38c636e35f6006f3e84659 | check_18850ed9100072d361894fc2 | issue | no_concern |
| rs_df7720b5fe38c636e35f6006f3e84659 | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_df7720b5fe38c636e35f6006f3e84659 | check_9d2f9ba8ade82f5e66060a2d | not_applicable | not_applicable |
| rs_df7720b5fe38c636e35f6006f3e84659 | check_493a0e74ece74d94b96aaf7c | manual_required | not_applicable |
| rs_af5e7fb8d244e07a3118f058687be354 | check_18850ed9100072d361894fc2 | issue | no_concern |
| rs_af5e7fb8d244e07a3118f058687be354 | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_af5e7fb8d244e07a3118f058687be354 | check_9d2f9ba8ade82f5e66060a2d | not_applicable | not_applicable |
| rs_af5e7fb8d244e07a3118f058687be354 | check_493a0e74ece74d94b96aaf7c | manual_required | not_applicable |
| rs_699dd7249a5adc6848db860b6906bda6 | check_18850ed9100072d361894fc2 | no_concern | no_concern |
| rs_699dd7249a5adc6848db860b6906bda6 | check_0c95012357a1ec58fe8730b2 | no_concern | no_concern |
| rs_699dd7249a5adc6848db860b6906bda6 | check_9d2f9ba8ade82f5e66060a2d | not_applicable | not_applicable |
| rs_699dd7249a5adc6848db860b6906bda6 | check_493a0e74ece74d94b96aaf7c | not_applicable | manual_required |

### 样例 3

| object_id | check_id | 旧标签 | 新标签 |
|---|---|---|---|
| rs_1be0b78db32277579de8cad21b56b8dd | check_18850ed9100072d361894fc2 | no_concern | — |
| rs_1be0b78db32277579de8cad21b56b8dd | check_0c95012357a1ec58fe8730b2 | no_concern | — |
| rs_3bba023385552b583e3d14764d440966 | check_18850ed9100072d361894fc2 | no_concern | — |
| rs_3bba023385552b583e3d14764d440966 | check_0c95012357a1ec58fe8730b2 | no_concern | — |
| rs_7149e0bcc773c7d58a3b6443f7bd44a0 | check_18850ed9100072d361894fc2 | no_concern | — |
| rs_7149e0bcc773c7d58a3b6443f7bd44a0 | check_0c95012357a1ec58fe8730b2 | no_concern | — |
| rs_869543542b8b35b6a17a16500a058986 | check_18850ed9100072d361894fc2 | no_concern | — |
| rs_869543542b8b35b6a17a16500a058986 | check_0c95012357a1ec58fe8730b2 | no_concern | — |
| rs_13f8074bb6239c3b2f16c598a989a4cc | check_18850ed9100072d361894fc2 | no_concern | — |
| rs_13f8074bb6239c3b2f16c598a989a4cc | check_0c95012357a1ec58fe8730b2 | no_concern | — |
| rs_12e955ae0ae8781bcc7077ecda2e38b7 | check_18850ed9100072d361894fc2 | no_concern | — |
| rs_12e955ae0ae8781bcc7077ecda2e38b7 | check_0c95012357a1ec58fe8730b2 | no_concern | — |
| rs_19682fd0eb45575030d597f5c07b2c67 | check_18850ed9100072d361894fc2 | no_concern | — |
| rs_19682fd0eb45575030d597f5c07b2c67 | check_0c95012357a1ec58fe8730b2 | no_concern | — |
| rs_e2bd6669a4851f133ee5b381c6c6e012 | check_18850ed9100072d361894fc2 | no_concern | — |
| rs_e2bd6669a4851f133ee5b381c6c6e012 | check_0c95012357a1ec58fe8730b2 | no_concern | — |
| rs_e7bd754367c062df6683cd181cc9738c | check_18850ed9100072d361894fc2 | no_concern | — |
| rs_e7bd754367c062df6683cd181cc9738c | check_0c95012357a1ec58fe8730b2 | no_concern | — |
| rs_39b71a3423567f8b2ca805d9f206506f | check_18850ed9100072d361894fc2 | no_concern | — |
| rs_39b71a3423567f8b2ca805d9f206506f | check_0c95012357a1ec58fe8730b2 | no_concern | — |

### 不同标签逐条列出（样例 2；样例 1 无变化）

| object_id | check_id | 旧 → 新 |
|---|---|---|
| rs_69faf93d87bd844efdb0dde4059ef9e5 | check_18850ed9100072d361894fc2 | issue → no_concern |
| rs_69faf93d87bd844efdb0dde4059ef9e5 | check_0c95012357a1ec58fe8730b2 | no_concern → manual_required |
| rs_2989f5e360f1560970a7db191c42a1a0 | check_9d2f9ba8ade82f5e66060a2d | manual_required → not_applicable |
| rs_2989f5e360f1560970a7db191c42a1a0 | check_493a0e74ece74d94b96aaf7c | manual_required → no_concern |
| rs_30cdfb5aef7ab645c885843f4c77dd75 | check_493a0e74ece74d94b96aaf7c | manual_required → no_concern |
| rs_68e23e08d841bcae99dd14855b6d6ff9 | check_493a0e74ece74d94b96aaf7c | manual_required → no_concern |
| rs_434f736dd8bc18497b014dc3f5a34b2f | check_18850ed9100072d361894fc2 | no_concern → issue |
| rs_434f736dd8bc18497b014dc3f5a34b2f | check_493a0e74ece74d94b96aaf7c | not_applicable → manual_required |
| rs_202932b4b4192770ef0eb9f4df75b5b7 | check_18850ed9100072d361894fc2 | no_concern → issue |
| rs_202932b4b4192770ef0eb9f4df75b5b7 | check_493a0e74ece74d94b96aaf7c | not_applicable → manual_required |
| rs_bed9d7d8bc9163f1c7aefbae960d5521 | check_9d2f9ba8ade82f5e66060a2d | not_applicable → manual_required |
| rs_71ba7e99f8d490d72509ec08333f430e | check_9d2f9ba8ade82f5e66060a2d | not_applicable → manual_required |
| rs_54abaccfa47fe2b4ddc8be97527f8918 | check_9d2f9ba8ade82f5e66060a2d | not_applicable → manual_required |
| rs_54abaccfa47fe2b4ddc8be97527f8918 | check_493a0e74ece74d94b96aaf7c | not_applicable → manual_required |
| rs_77d1160227771b62bcaf2fd6a11b9c6b | check_493a0e74ece74d94b96aaf7c | no_concern → manual_required |
| rs_e3e5bcc9e873efdda5028b4115ea9d7f | check_493a0e74ece74d94b96aaf7c | no_concern → not_applicable |
| rs_5bc66f8e0039252523e30e37ed6e90fd | check_493a0e74ece74d94b96aaf7c | manual_required → no_concern |
| rs_df7720b5fe38c636e35f6006f3e84659 | check_18850ed9100072d361894fc2 | issue → no_concern |
| rs_df7720b5fe38c636e35f6006f3e84659 | check_493a0e74ece74d94b96aaf7c | manual_required → not_applicable |
| rs_af5e7fb8d244e07a3118f058687be354 | check_18850ed9100072d361894fc2 | issue → no_concern |
| rs_af5e7fb8d244e07a3118f058687be354 | check_493a0e74ece74d94b96aaf7c | manual_required → not_applicable |
| rs_699dd7249a5adc6848db860b6906bda6 | check_493a0e74ece74d94b96aaf7c | not_applicable → manual_required |

## 调用次数与 token

来自本机 llm_call_audit 原始 usage，按 root run_id 查全部调用；判断与准备分开。每次 usage 完整，没有把缺 usage 当 0。未再调用模型去评价或改写结果。

| 样例/阶段 | 旧调用数 | 旧 prompt | 旧 completion | 新调用数 | 新 prompt | 新 completion |
|---|---:|---:|---:|---:|---:|---:|
| 1 / check_packet_v2 | 2 | 38,551 | 3,297 | 2 | 39,077 | 4,763 |
| 1 / narrative_prepare/v1 | 0 | 0 | 0 | 1 | 7,414 | 222 |
| 1 / 合计 | 2 | 38,551 | 3,297 | 3 | 46,491 | 4,985 |
| 2 / check_packet_v2 | 10 | 340,792 | 21,592 | 10 | 341,362 | 24,362 |
| 2 / narrative_prepare/v1 | 0 | 0 | 0 | 1 | 8,105 | 356 |
| 2 / 合计 | 10 | 340,792 | 21,592 | 11 | 349,467 | 24,718 |
| 3 / check_packet_v2 | 2 | 27,520 | 11,763 | 未跑 | — | — |
| 3 / narrative_prepare/v1 | 1 | 7,495 | 14,287 | 未跑 | — | — |
| 3 / 合计 | 3 | 35,015 | 26,050 | 0（预检拦截） | 0 | 0 |

本次实际合计 **14 次、prompt 395,958 + completion 29,703 = 425,661 token**；其中逐项判断 12 次，整理准备 2 次。两份 staging 失败尝试均 0 次、0 token。没有重跑原输入或追加大样本，不能据本轮估算长期成本。Codex 会话自身额度/费用未由本地工具提供，不与模型审计 token 混算。

## 通用性、自查与回退

本句只谈“对象、资料、名称、日期、位置、结构字段”，不含用药、收费或检验判定词。用药记录、医保/收费记录、检查检验记录都可用材料已有的名称/日期/位置来区分；仅禁止宿主内部身份进入说明，不禁止原文业务编码，不要求编造名称。离线组合对任意对象均成立；真实模型验证仅完成两份用药病历的 92 项，检验受现存路由参数冲突阻断，收费未获授权另跑真数据，不能声称三类真实效果均已验证。

替用户作的最小技术决定：共用一句常量、不升契约版本、不改容量与校验、不做后处理、不为归档问题重调模型。保留代码候选供 Claude 审核；没有 commit/stage/push/merge。回退只需撤去本次公共常量及两处追加、删除本次新增测试，并撤去既有黄金测试中本轮的适配差异；不删除既有测试，原报告和其他未跟踪用户文件保留。新运行与已有失败记录不删不覆盖，撤回代码不会改变它们。

- Now：本次已完成代码候选、相关单测和两份真实回答的如实取证；新增一句没有满足“编号消失”。
- Later：主会话决定是否继续调整单句表达，以及如何提供与当前批准路由兼容的检验版本、可写的完整运行环境；继续模型试跑需遵守原小样边界，不在本轮擅自重跑。
- Not needed：正则删编号、前端替换、重写旧报告、换模型、修改路由/容量政策、关闭漂移或引用校验。

## test-affected（按要求执行一次）

执行：`scripts/dev/test-affected.sh origin/main --report-dir /private/tmp/noid-validation/test-affected`。

选择结果：传递依赖加固定冒烟共 1041 个后端模块，前端 0 条独立命令；后端测试内仍有 DOM/Node 子进程。未手工缩小模块集合。完整运行退出码 **1 / FAIL**，耗时 **751.829 秒**，非 dry-run、非 backend-only。本次只跑这一轮完整选测；之后仅对它发现的对应黄金测试做最小适配，并通过上面的 70 项相关单测，没有声称整个选测在最终测试文件状态下已经全绿。

| 部分 | 实际结果 |
|---|---|
| 活跃测试 | passed 14,246；skipped 119；error 10；failed 12 |
| 已登记隔离项（全部另行执行） | passed 2；error 1；failed 1；失败形态匹配清单，无变型 |
| 缺前端 tsx 的环境阻断 | 19 项：10 个 tsx 可执行文件不存在、5 个 tsx/dist/cli.mjs 不存在、4 个无法导入 tsx 包 |
| 缺 agent-runtime 依赖的环境阻断 | 2 项：无法导入 @earendil-works/pi-agent-core、ajv |
| 本次直接相关断言 | 1 项：历史整份请求黄金哈希；后续只保留旧黄金值并显式容许授权新句，相关 70 项重验通过 |
| 选测完整性 / 清理 | problems=[]，cleanup_errors=[]；没有靠删测试或扩大隔离清单绕过 |

隔离项原失败分别是 `test_decision_runtime...test_table_batch_rules_are_explicitly_rejected_before_material_reads`（fixture 缺 parent_run_id）和 `test_run_completion_persistence...test_all_production_source_writes_use_explicit_projection_boundary`（batch_report_service.py:85）。其余两个隔离项通过。未改清单，未修这些范围外问题。119 个 skip 按原始结果报告，不写成“均通过”；没有另跑完整 main 基线，不能把其余失败笼统声称为主干已知失败。

完整证据：`/private/tmp/noid-validation/test-affected/summary.json`、`selection.json`、各分组 `*.log` 与 `*.events.jsonl`。本次实跑只读比较脚本和安全聚合数据也在 `/private/tmp/noid-validation/`：`run_samples.py`、`runs.json`、`comparison.json`、`impact.json`。患者叙述未写入本报告；数据库原运行与引用签封是最终取证来源。

NOT_READY：实际新回答仍有内部编号；第三份检验未能真跑；两份根运行导出受写权限阻断，只有逐项签封结果可核对。不能交付为“编号消失、结论和出处没变”。
