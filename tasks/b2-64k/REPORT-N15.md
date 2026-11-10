# N1.5：作者单份正文、叙述簿记投影、平台引用角色

**NEEDS_DECISION：两项输入投影和平台定角色已实现，定向 212 项通过；全量资源故障涉及的全部目标已串行复核，未复现 N1.5 新增逻辑失败。真实调用额度已用完 10/10 次，全部解析成功、角色类拒收为 0。当前唯一待决定项是原句核对：最终 5 次调用在当前硬拦策略下采纳 18/28 项；同一份回答仅恢复旧警告层级、零额外模型调用，即采纳 28/28 项。需求中的“保留现有警告分层”和“伪造原句硬拦”在现代码下存在冲突，未收到用户选择前不能交合。**

当前工作区 `feat/b2-dedupe-role`，起点 `origin/main=0c4faa24bc778ef6efa2e30e69aad4dc3cbe8ce4`。未 commit、push、merge；未改主仓、业务技能、背景挑选、背景 v3 编码、结果页或另一位 sol 的文件；未重启服务、未操作其他机器。两项指定旧未跟踪产物保持不动。

## 改法和版本隔离

- 新冻结写入 `input_projection=packet-input/v2`、`citation_role_policy=host-evidence-role/v1`，进入 `packet_spec_hash`、`snapshot_hash`、`bound_content` 和请求身份。缺字段的历史冻结不补默认值，继续用原消息、原核对语义。`output_contract=packet-answer/v2` 和背景 `background-rows/v3` 不变。
- 作者内容仍存于既有 `rule/local_rule` 材料。逐项说明拆回冻结的 `instruction/local_instructions/source_quote` 字段，重复正文投影为 `text_parts`：逐字字符串加已有 E 号引用，可带精确字符区间；目标里的 instruction 也只引用 E 号。无改写、摘要或业务判断。每个 E 的宿主原文及原规则身份保留，引用链无环并回解到唯一实送正文；引用跨片段的完整原句仍由这些实送片段证明。
- 叙述 annotations 先在宿主用 `segment_id/proposal_index` 绑定关系 E 号，再从模型投影去掉这两字段；无 relation 且与顶层相同的 `column_ids/check_ids` 不重复发。断言、记录时间、事件时间、核验状态、关系和关系缺口保留；宿主 preparation/manifest 审计原样保留簿记。coverage 中相同簿记键也不发给模型。
- 引用角色按实送身份确定：本对象 target_row → object_original；其他 target_row、背景行、叙述 → background；资料 → reference_original；规则 → local_rule_original；本对象计算 → calculation，外对象计算仍拒收。模型可省略 role；错误 role 被覆盖并记 `evidence_role_overridden`，原回答保留。不改变未实送编号、范围、对象身份、权限和计算核验的硬门；缺本对象原文仍警告。
- 新投影使用 `sent_manifest/v3`，逐 E 校验正文、公共属性、关系、作者引用依赖、目标说明和精确 JSON 片段。原 `sent_manifest/v1/v2` 校验与字节保持原路径。补问复用同一冻结契约；JSON 落盘回读后可重建相同请求。

**待决定的唯一证据策略差异：** 旧实现对非空原句不匹配只记 `literal_quote_unverified` 警告，本轮按“伪造原句硬拦”将新契约此错误提升为硬拦。字面核对不过并不能单独证明模型造假。推荐恢复旧警告分层，单独保留已实装的身份/实送/范围/权限硬门；若选择一律硬拦，应明确接受以下采纳率下降。旧冻结在两种选择下都不改变。

## 改动文件

| 文件 | 用途 |
|---|---|
| `backend/app/services/packet_v2_input.py` | 单份作者正文、叙述投影、简化角色说明、v3 manifest 和回放 |
| `backend/app/services/packet_v2_contract.py` | 两个冻结版本常量和 bound_content |
| `backend/app/services/per_check_packet_contract.py` | 新冻结写入版本身份 |
| `backend/app/services/packet_v2_codec.py` | 根据实送身份确定引用角色 |
| `backend/app/services/packet_layered_evidence.py` | 新旧核对分流、记录角色差异；当前待决定的原句硬拦 |
| `backend/tests/support/packet_v2.py` | 显式保留历史 fixture；新契约另行 opt in |
| `backend/tests/unit/test_packet_v2_projection.py` | 单份正文、关系、篡改、回读、角色、补问和硬门反例 |
| `backend/tests/unit/test_packet_v2_pg.py` | 新冻结 PG 回读/重建的角色差异断言 |
| `backend/tests/unit/test_b6b_background_pg.py` | 新冻结的 manifest 版本断言 |
| 本目录 `measure_n15.py`、`verify_n15_real.py` | 可复算的只读容量与限次真实调用 |

没有新增生产模块、服务或引用编号体系。没有改 `packet_v2_background.py`、runtime_limits、batch_check/report、check_result_completion、结果视图或前端。

## 离线容量（零模型）

`L=Σ tokenizer(message.content)+64`；`U=ceil(1.02×L)+2048`；W=64,000，O=16,384，门槛 **U≤47,616**。tokenizer SHA-256：`5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42`。

三项节省为顺序增量：背景先统一为已合并的 v3，然后“作者单份 → 叙述簿记 → 平台角色”。作者列包含新增投影说明与版本包装，角色列包含删除逐材料 basis_roles 和缩短系统说明；均计最终实发消息。各列取该病例所有单对象页的最大 U，再相减；不夹带 R1 或背景筛选。作者单项消融只是计量情景，不宣称它是可独立实送的最终合同。

| 病案号 | 原冻结编码 U | v3 基线 U | 作者节省 | 簿记节省 | 角色节省 | N1.5 U | 相对门槛余量 | 整页缺答补问 U |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| MC00473 | 50,875 | 50,684 | 3,886 | 1,437 | 1,346 | **44,015** | +3,601 | 44,548 |
| MC00413 | 52,599 | 51,273 | 5,433 | 1,735 | 1,158 | **42,947** | +4,669 | 43,480 |
| MC00761 | 56,050 | 52,892 | 3,307 | 2,889 | 1,207 | **45,489** | +2,127 | 46,026 |
| MC01674 | 47,735 | 47,301 | 1,077 | 0 | −1,202 | **47,426** | +190 | 45,578 |
| MC03844 | 62,311 | 56,218 | 3,308 | 0 | 1,186 | **51,724** | −4,108 | 52,272 |

MC00473、MC00413 用批量 `53c91d65` 的确切冻结 preparation；MC00761 用实跑 `14e3fd9b` 的确切冻结叙述。MC01674、MC03844 沿 N2 的匹配记录快照和已保存参考材料准备完整病程原文上界，未伪造缺失的模型整理结果；因此簿记节省为 0。MC03844 继续超限，此项没有删材料换容量，也不是五例全部放行的声明。

MC01674 的角色增量为负：删去角色说明后，普通原文表示首次能装下，现有“原文装得下就优先原文”的 owner 因此从压缩表示切回普通表示，最终 U 比 v3 基线净多 125。没有修改背景编码选择策略；普通背景行原有 object_ids 保留。固定普通表示比较为 48,892→47,426，角色投影实际省 1,466，不能把表示切换误写成角色字段变大。补问加包装后重新触发压缩，因此补问 U 可以比首问小。

证据：[N15-counts.json](N15-counts.json)。40 个单对象页形；原编码、v3 基线、新投影、最终合同与整页缺答补问均校验 manifest；作者单项消融只计数。另有 5 份历史实送请求消息和 manifest 逐字相等。

复算：`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend:tasks/b2-64k /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-64k/measure_n15.py`。业务连接强制只读，测量期间 Python socket 发送被禁用；不创建运行或审计记录。

## 真实小样（已调用 10/10 次，不再追加）

使用当前业务环境所绑定网关及实时登记的 64K 能力，qwen3.6-35b-a3b，temperature=.3、top_p=.95、max_tokens=16,384、输出预留 16,384、`enable_thinking=false`。地址和密钥只从业务环境读取；无 HTTP 重试。返回均未见 reasoning 字段内容或 inline thinking；reasoning_tokens 未提供，未把缺失写成 0。

MC00040、MC00463、MC00590 的作者正文逐字复现第四轮候选实送消息哈希，再用新契约组包；没有修改技能或业务版本。MC00075 用确切被拒页。新契约只在内存冻结，没有发布或启动业务运行。

前 5 次用于首轮核对，采纳 19/28；其普通背景行对象编号在投影中被省略，随后恢复，以严格保留本任务未要求删除的元数据。最后 5 次才是最终输入验收，累计止于 10 次；前轮证据保留，不混入下表分母。

| 病案号 / 页 | 调用号 | 输入 U | JSON / 覆盖 | 当前硬拦策略采纳 | 同回答恢复旧警告后采纳 | 角色拒收 |
|---|---:|---:|---|---:|---:|---:|
| MC00075 / 0 | 6 | 41,049 | 成功；4/4 | 0/4 | 4/4 | 0 |
| MC00040 / 0，第 1 遍 | 7 | 34,344 | 成功；8/8 | 4/8 | 8/8 | 0 |
| MC00040 / 0，第 2 遍 | 8 | 34,344 | 成功；8/8 | 6/8 | 8/8 | 0 |
| MC00463 / 0 | 9 | 34,069 | 成功；4/4 | 4/4 | 4/4 | 0 |
| MC00590 / 0 | 10 | 34,640 | 成功；4/4 | 4/4 | 4/4 | 0 |

全部 HTTP 200、finish_reason=stop，无缺答、额外对象或范围/格式错误。MC00040 两遍请求哈希相同。当前代码采纳 **18/28**，另 10 项唯一硬错误均为 `literal_quote_unverified`；不能称为当前代码验收通过。

为使策略决定可核查，最终每个完整回答在内存中按两份核对器各核一次：真实生产代码，以及**只删除三行“将原句不匹配提升硬拦”代码**的内存副本。未替换生产模块、未改业务库、未额外调用模型；副本源码哈希为 `c86d8290272028dafa86e30914cff7aab45c1f5213b35768f357f06694204d38`。该精确反事实为 **28/28 采纳、0 硬错误、0 角色拒收**，足以定位这 10 项采纳差异的原因。28/28 是技术采纳，不代表原句已核实或业务判断正确；当前生产代码尚未采用这一选择。

以下比较“历史警告条数 → 最终同回答维持旧警告层级的复核条数”；斜线表示两遍。MC00075 的历史值来自确切原页，其余来自第四轮 after1/after2。历史与本轮为不同模型输出，不把所有波动归因于编码。

| 病案号 | 缺资料/规则依据警告：旧→复核 | 字面主张警告：旧→复核 | 原句警告：旧→复核 | 缺本对象原文警告：旧→复核 |
|---|---|---|---|---|
| MC00075 | 3→2 | 3→2 | 1→4 | 2→0 |
| MC00040 | 7/7→2/2 | 4/3→4/3 | 0/4→4/2 | 0/0→0/0 |
| MC00463 | 1/4→0 | 1/1→2 | 3/1→0 | 0/0→0 |
| MC00590 | 4/4→4 | 0/0→0 | 0/0→0 | 0/0→0 |

缺本对象原文、跨项相关性、字面主张仍维持现有警告语义，单测另行验证；原句警告是否维持正是待决定项。MC00075 原页只读重核对仍为 1/4 采纳，3 项角色拒收（其中一项另有 invalid_basis_claim），确认复现了原故障。

最终证据：[输入和历史核对](N15-real-verification.json)、[最终限次账本](N15-real-final-calls.jsonl)、[最终结果及同回答反事实](N15-real-final-results.json)；首轮 [账本](N15-real-calls.jsonl) 和 [结果](N15-real-results.json) 单独保留。两轮业务源运行、迭代、审计、路由、登记模型和供应商行前后哈希均相同。原文和完整回答仅在内存，产物只有病案号、技术哈希和计数，没有患者原句或密钥。

## 测试与全量对照

- 指定定向集合：**212 项通过**，包含全部 `test_packet_v2*`、`test_b6b_background*`、`test_packet_narrative*`、`test_packet_material_selection*`、`test_bound_snapshot_session` 和 `test_packet_v2_publish_proof_pg`。最终输入状态日志 `/private/tmp/n15-regression-current.log`，耗时 207.042 秒。
- 新增 13 项单测涵盖单份正文与逐字还原、显式区间、无环引用、补问/JSON 回读、宿主簿记不丢失、关系 E 号绑定、旧路径、完整重新签 hash 后的篡改拒收、逐类平台角色、错误 role 差异、未实送编号/未知目标/跨对象计算/权限/伪造原句硬门和缺本对象原文警告。其他实送目标行作为背景可正常引用。PG 测试核对新冻结、保存重读、恢复和 checkpoint 重建；N2 旧请求四组金样继续通过。
- 额外跨 consumer 回归 `test_b2_r1_chain_pg` 1 项通过，核对真实版本 API、admission、bind、含计算及叙述的 preparation、一次补问、保存与历史回读。只运行既有测试，没有实现或更改 R1；日志 `/private/tmp/n15-consumer-chain.log`。
- 全量最终代码：**15,814 项，13 failures、81 errors、96 skipped**，耗时 2,229.940 秒。独立库 `pharmacy_review_n15_release_full_test`，日志 `/private/tmp/n15-release-full.log`。使用用户指定仓库根命令，仅附加隔离库和日志目录环境变量；生产文件哈希与该轮启动时一致。
- 其中 **77 个 error 直接包含 PostgreSQL `FATAL: sorry, too many clients already`**（65 个 SQLAlchemy、12 个 psycopg）；本机 `max_connections=100`。53 个测试类初始化受阻，相比另一完整发现运行少执行 369 项；另 1 个 JSONDecodeError 出现在同一资源故障区间，3 个额外 failure 涉及检索写入/子进程取得 DB 连接。没有据此改动连接上限或服务。
- **资源故障复核已完成：52 个模块、79 个失败类/方法目标逐进程串行重跑，覆盖所有初始化失败类的全部用例，共 415 项，13 skipped，其余 402 项通过，0 failures、0 errors。** 全量中的全部非基线失败标识均被覆盖，没有遗漏。证据：[N15-recovery.json](N15-recovery.json)；逐模块原始日志位于 `/private/tmp/n15-recovery/`。这不是另一次全量通过，而是对全量受阻部分的完整补证。
- 前面的全量重跑有过重叠，增加了本机连接压力；这属于验证编排问题，没有将其归咎于另一位 sol 或修改产品代码来绕过。发现配额耗尽后不再追加整轮全量，改为逐模块独立进程串行复核。
- 基线沿用 N2 全量证据，并额外将当前未修改 `origin/main=0c4faa24b` 用 `git archive` 复制到 `/private/tmp/n15-origin-main`；只在临时副本建立独立 Git 身份和已有依赖链接，没有动主仓或真实 Git refs/index。
- 将 N2 的全部 12 个失败父用例在原始 HEAD 和当前工作区按相同顺序、不同 `*_test` 库重跑：**两边均 8 failures、3 errors，具体失败身份与异常一致**；另两项两边同序复跑都通过。日志 `/private/tmp/n15-baseline-compare.log`、`/private/tmp/n15-current-compare.log`。
- 可检查的计数、日志哈希和生产文件身份：[N15-tests.json](N15-tests.json)。`git diff --check` 和改动 Python 文件语法检查通过；当前全部 N15 产物密钥扫描命中为 0。

| 用例 | 原始 HEAD / 当前同序复跑 |
|---|---|
| `test_agent_runtime_phase6_pg` / default_host_snapshot… | 均 F：宿主快照差异 |
| `test_label_catalog_pg` / absence_completeness… | 均 2 F：label_unconfirmed 与预期错误码不同 |
| `test_check_runner_label_package` / no_configuration… | 均 F：Package 对象身份不同 |
| `test_patient_record_material_blocks` / catalog_generated… | 均 F：True is not false |
| `test_pinned_chat_first_send_frontend` / entry_handoff… | 均 F：DOM 0 != 1 |
| `test_pinned_skill_stream_frontend` / captured_stream… | 均 F：DOM 0 != 1 |
| `test_run_completion_persistence` / all_production_source_writes… | 均 F：batch_report_service.py 写入边界；禁止修改范围 |
| `test_decision_runtime` / table_batch_rules… | 均 E：SimpleNamespace.parent_run_id 缺失 |
| `test_document_partial_ingest` / canonical_ir_projection… | 均 E：视觉路由 None.execute |
| `test_kb_page_coverage` / legacy_alignment_quarantine… | 均 E：同一视觉路由 None.execute |
| `test_record_per_object_fanout` / reference_revocation… | 两边同序复跑均通过 |
| `test_table_check_items` / forged_quote_and_foreign_object… | 两边同序复跑均通过 |

| 全量额外异常 | 独立串行复核 |
|---|---|
| 77 E：数据库连接配额耗尽 | 所有对应类/方法均成功完成，详见 52 组目标清单 |
| 1 E：`test_medication_template_kb_lookup` 的 JSONDecodeError | 对应方法通过；未擅自把它解释为业务数据或 N1.5 代码问题 |
| 1 F：`test_middle_test_defects` / original_read_lock… | 对应方法通过 |
| 2 F：`test_patient_record_dispatch_light` / real_cancel、real_timeout | 对应方法通过，子进程连接及回收断言通过 |

最终全量余下 10 F / 3 E 的身份和具体断言/异常均有 N2 全量基线证据，当前 `0c4faa24b` 的同序 12 父用例对照也一致；其中 2 F 仅在全量上下文出现，两边独立同序复跑均通过，不臆断其根因。中间一轮另出现过 `decision_trial_authoring/candidate_invalid`，原始 HEAD 和当前代码单独复跑均通过，最终全量未再出现，未越界修改创建模块。**全量原始结果未绿，新增可复现逻辑失败为 0；没有把环境错误、单独复跑或定向通过写成全量通过。** 测试连接日志限于各自隔离 `*_test` 库，业务连接只读。

## 交审与范围

Now：用户明确原句警告策略；再由 Claude 按既定流程只读复审本 diff、旧版本兼容、引用链 manifest 和本报告。尚未调用 Claude 评审，不提交，由 Claude 后续提交。当前分支保留硬拦草案，没有把推荐选项当作已获确认。

Later：MC03844 完整病程上界的容量问题；更大规模的模型理解或业务正确性评价。

Not needed：R1、改技能正文、重选背景、服务/缓存/调度协议、结果页、发布/部署或临床判断新门禁。

verdict：NEEDS_DECISION

## Claude 复审决定（11-11 00:40）

待决定项已按用户 11-08 既定的引用核对分层规则处理：“造假类硬拦；日期剂量药名核不到、未引本条原文/指南只标记不降级”。原句与实送原文字面对不上**不等于**造假，恢复为 `literal_quote_unverified` 警告（新旧冻结一致）；未实送编号、显式范围未送、跨对象、权限与快照仍为硬拦。相应把单测从“硬拦清单”移出，新增“分层规则下原句不匹配只警告”单测。按本报告的同回答反事实，最终 5 次真实调用采纳为 28/28。定向回归 249 项通过。
