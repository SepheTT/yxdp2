**VERDICT: NOT READY。0/8 项完成本轮登记验收；8 项草稿均 pending，未生效。**

# 病历能力本机重新取证（2026-11-02）

## 结论

本轮在原发布资产前置条件处受阻，未完成 10-31 全套方法；0/8 表示尚不能登记通过，不表示已证实 8 项平台能力失效。计算和材料的局部成功照实保留。

沿用 10-31 的三条标准：精确绑定至少一次完整成功；真实路径明确拒绝或降级；无与当前目录合同矛盾。保留原脚本共同门槛和逐绑定阈值；不以 partial、HTTP 200、台账条数或旧运行代替本轮完整验收。

| binding | 结论 | 本轮依据与边界 |
|---|---|---|
| `input.encounter:authoring` | 未完成（pending） | 未完成：原发布子版本单跑 0 次受理、2 次 HTTP 422；局部预取报告绑定 2/2，未执行入参/权限与取消全套。 |
| `input.list<encounter>:workflow_v2` | 未完成（pending） | 未执行：正式批量 0 次；原子版本及 wrapper 均已取消发布，101/301 项边界与顺序/隔离未复验。 |
| `material.compute.medication_math:material_plan` | 未完成（pending） | 局部来源与算术 8/8；missing 176 项明确保留；全套共同合同核验未完成，未登记通过。 |
| `material.record.basics:material_plan` | 未完成（pending） | 局部预取交付 4/8、4/6（pending 4、2）；原版三个常规检查 0/3，原阈值尚未复验。 |
| `material.record.diagnoses:material_plan` | 未完成（pending） | 局部预取交付 4/20、6/83（pending 16、77）；原版三个常规检查 0/3，原阈值尚未复验。 |
| `material.record.medications:material_plan` | 未完成（pending） | 预取 completed / partial，台账 29/29、8/8，缺失/多余/重复均 0；全套共同合同核验未完成。 |
| `template.check_one_record:v1:general_record_check` | 未完成（pending） | 未执行：常规检查 0/7；局部报告 1 completed、1 partial，不能替代精确模板常规成功及负例。 |
| `tool.patient_record_read_original:deep_agent` | 未完成（pending） | 未执行：原文工具 0 次，不存在页 0 次、长页续读 0 次；不得引用 10-31 旧成功作为本轮成功。 |

## 首轮未达标项及根因

10-31 当前单跑/批量子版本 `ae9587b5` 的两份同输入请求均返回 HTTP 422 / `skill has no published version`，均没有 run_id。只读资产快照表明该版本 is_published 从 1 变成 0，当前发布版本为 `7e8a4426`；旧 wrapper `68076410` 同样从 1 变成 0，当前发布版本为 `abf7b224`。变化在 preflight 资产快照中已存在，不是本轮执行造成。

因果链：保存输入钉住旧子版本 → 当前发布查找要求 is_published=1 → 未找到指定发布版本 → 正常入口在创建运行前拒绝。skill_service.py:1560 明确含发布过滤；batch_check_service.py:683-713 要求已发布子版本及绑定该子版本的已发布 wrapper。该观测属于资产发布状态阻断，尚不能归因为 #1265–#1272 平台回归，也不是冷缓存或模型偶发。

停止后续依赖旧资产的执行；两份已开始的材料预取收尾后，仅继续只读核对与文件交付。未将保存版本替换为新发布版本，未恢复发布。相同输入的定向重跑无法改变 is_published=0，故未追加模型运行。若继续全套，需先明确授权更换取证保存版本，并单列版本差异；这不属于仅日期/HEAD 的适配。

## 目标、方法与安全边界

Now：原样重放 10-31 四份数据、历史 general_input、保存版本与原验收标准，保存本次阻断及局部结果。Later：在保存版本范围明确后补齐全套；临床复核仍另做。Not needed：生产修复、技能改造、发布、远端登录、重启、扩大评测。

已读 AGENTS.md 的 Decision and Execution Standard、开发指南、10-31 报告全文、该证据目录全部 11 个 Python 脚本及 3 个补证 .py.txt 脚本、execution-copy.patch.txt、catalog-verify.protocol.md。只复用既有资产，不创建、改造或接线技能。

直接数据库访问均用 default_transaction_read_only=on + SET TRANSACTION READ ONLY，并逐连接验证两者均 on；sslmode=disable、passfile=/dev/null。执行请求仅 http://127.0.0.1:8000，无令牌本地调试管理员，禁代理和重定向。运行正常产生派生记录，不直接 SQL 写入。

未读取任何 .env、实际密钥、令牌、证书或 ~/.ssh。stale_acceptance.py 在主仓虚拟环境解释器、当前工作区 cwd 下运行；仅该子进程使用 YXDP2_TEST_MODE=1、合成非认证 secret、LLM_MOCK_MODE=true，配置文件加载器和自动 secret 读取器均补丁为抛错。该隔离静态配置不冒充线上配置。

全部执行副本位于 /tmp/yxdp2-record-acceptance-1102，仓库仅保存 .py.txt 源码和白名单摘要。无病历正文或完整病历 ID 落盘；执行前后生产代码、正式登记、技能版本均未修改。未发布、重启、远端连接或 commit/push，未配置或调用禁用模型。

## 版本、指纹与快照

- 工作区与主检出 HEAD 均为 `6e62e2a07e1d2ef41323ed302b7665266b44d0d2`；工作区初始干净。主仓仅只读核对，不写任何 Python 文件。
- catalog_revision：`bf777f98da597572f0cfc893d1fdfb5baee3b80b6f06963e5efdbc39397de597`；依赖 29 项，dependencies_hash：`0f1c3feeda5babf8c87e9d1f532d2541354efd5ad891128db338327f39455986`。
- 前后/末次目录指纹、数据集、资产元数据、8 项补充源码及 11 个服务进程身份均一致；依赖与补充源码均与主仓字节匹配。
- 无 restart/reload 观察；由前后完整 listener PID/PPID/cwd 与各 worker PID/cwd 一致证明窗口身份稳定，不冒充运行内嵌部署证明。
- 窗口（北京时间）：2026-11-02T23:36:47.971078+08:00 至 2026-11-02T23:39:19.102625+08:00。8 项正式登记仍 stale，未写回。
- 当前工作区缺少指南引用的 tasks/skill-framework-v2/goal-2026-10-16.md；与 10-31 的存在状态不同，只记录文档差异。

| binding | 本次 implementation_hash | 前后 |
|---|---|---|
| `input.encounter:authoring` | `5f173f2976e21b412068df357f25934e4369bfa969bf499fd343e8a6ff868aaa` | 一致 |
| `input.list<encounter>:workflow_v2` | `c45e992a1f0f590b6bf7984de452083fa2e803ed8ab6ef93acb9980c14303a85` | 一致 |
| `material.compute.medication_math:material_plan` | `e3ee9327e9c632c6cd0af1f5218f067758ba43915f3b5d05e1dd59bdb2076bba` | 一致 |
| `material.record.basics:material_plan` | `8892ce65a0fa5af5bdd0a890d7fad7ae6393e88a9732f3ad2559ac989c745b6e` | 一致 |
| `material.record.diagnoses:material_plan` | `f4754b5a431c5f907b6ceb9f77cb2f6e4980868ebbdffcafc9836b0b401db77b` | 一致 |
| `material.record.medications:material_plan` | `5ab629a4776ab87b5f8b6ca0067250dc2c378a0e3e377afc7dd6433991b8f2f4` | 一致 |
| `template.check_one_record:v1:general_record_check` | `e80de8b3f1c8df8573a663d6ddad62e921a6bec3802685a79f666ac81df0149f` | 一致 |
| `tool.patient_record_read_original:deep_agent` | `57b32e88a5ecbf00cd4646010fd2fbd922e3745aab601ce6894738fe3433262f` | 一致 |

## 数据集

同四份数据逐份重算匹配，dataset_hash：`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`。record_hash 算法及历史顺序完全沿用 10-31。

| 病历版本前 8 位 | 来源 | record_hash |
|---|---|---|
| `7e68b798` | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| `ddacf3e9` | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| `975afb2d` | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| `4459ee6d` | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |

## 资产与运行

原归档技能 ff216cd0/d204445a 两次正常入口仍 HTTP 409 / archived，没有新运行。原预取保存版本 2b37e769/fe86e2d3 经原管理员 preview-stream 使用相同历史输入执行；两次 run_purpose=studio_eval。当前单跑 ae9587b5 两次拒绝；未替换为新版本。replay-inputs.json 保留请求 hash 和实际新运行匹配关系；被拒请求明确无匹配运行。

| run_id | 用途 | 保存版本 | 病历版本前缀 | 状态 / 完成度 | 引用 | 模型调用 |
|---|---|---|---|---|---|---|
| `2473e28f-89a9-4c0d-bbe7-1ca7cad96af3` | 材料计算-7e68b798 | `fe86e2d3` | 7e68b798 | success / completed | 2/2 | 1 |
| `2a456acf-0959-4dc2-bb64-ada33eebbf14` | 材料计算-ddacf3e9 | `fe86e2d3` | ddacf3e9 | success / partial | 7/7 | 1 |

## 正向与降级核对

- 已有报告 2 份：{'completed': 1, 'partial': 1}；绑定 2/2，病历引用 9/9，最终依据 2/2。逐字、交付范围、同运行/病历及可引用状态均按原 checks.py 核对。
- 材料块 12/12 满足 expected=delivered+pending；冻结病历字符数与绑定 parse 独立核对，C 公式亦匹配。
- computed 8 项，独立来源/算术核对 8/8，分类 {'order_start_stop': 2, 'order_duration': 2, 'single_dose_per_kg': 3, 'daily_dose_per_kg': 1}；另 missing 176 项不算成功。
- 7e68b798：台账 29/29，缺失 0、多余 0、重复 0；completed；分类 {'not_applicable': 29}；缺口计数 {'record_evidence_missing': 2, 'basis_not_found': 17}。
- ddacf3e9：台账 8/8，缺失 0、多余 0、重复 0；partial；分类 {'not_applicable': 6, 'issue:I1': 1, 'partial_checked': 1}；缺口计数 {'record_evidence_missing': 3, 'basis_not_found': 10, 'coverage_incomplete': 2}。
- 分类和临床结论未经药师复核，completed 仅按所选问题完成，不表示全文已读或检索无缺口。

## #1244 专项

局部两次预取 trace 的 short_source_ref_mapping key 为 0，但 read_skill_kb_section 调用/实际发送核对均 0；这是未触发，不能作为本轮 encounter 隔离专项通过。未复用 10-31 的 10/10 结果。

## 依据来源适配

继续使用 10-31 execution-copy.patch.txt 中的独立 skill-rule 章节核对方法，仅将固定 1 条断言适配为本次实际条数；本次规则依据 0 条，KB 依据 2/2。原 checks.py 结果保留，未降低标准。

## 负例

| 用例 | HTTP / 结果 | 新运行 |
|---|---|---|
| 原归档版本正常入口（两次） | 各 409 / archived | 0 |
| 原发布单跑保存版本（两次） | 各 422 / skill has no published version | 0 |
| 入参/权限、101/301 项边界、正式批量、取消 | 因资产前置条件不成立，未执行 | 0 |
| 不存在页、空检索诱导、续读 | 未执行 | 0 |

## 模型审计、对象及限制

本轮 2 个显式 run_id、2 次模型 HTTP attempt，均 HTTP 200、qwen3.8-27b；MiniMax 模型/端点 0 次，其他模型 0 次，缺原始端点审计 0 次。仅 SQL 布尔计数核对端点，不输出端点或凭据。
新增对象白名单计数：{'skills': 0, 'skill_versions': 0, 'encounter_run_bindings': 2, 'qa_contexts': 105, 'returned_sources': 289}。其中运行 2 次、技能/版本新增均 0；派生记录由本地执行产生。收尾重试/失败计数分别 0/0。

本次围绕 #1265–#1272 后的登记失效重新取证，运行覆盖被资产前置条件阻断；不得宣称这些改动已通过或已回归。原 10-31 的保存版本不能通过新版本无声替代。四步 UI、成员已安装后的越权、300 份真实容量、未知/过期 cursor、临床正确性仍未验。

## 异常

- 取证资产发布状态与 10-31 不同，导致原单跑两次拒绝；suite 在已启动的两次预取结束后，于 negatives 前以明确停止标记退出。未追加定向运行。
- 首次只读诊断查询误用不存在的 skills.published_version_id 列，被 PostgreSQL 拒绝；随后使用已捕获的发布元数据完成诊断。没有写入或新增执行。
- 第二份预取仍 partial；record_evidence_missing、basis_not_found、coverage_incomplete 缺口保留。未做缓存实验或定向模型重跑，不归因为冷缓存或模型偶发。
- 未观察到自动 reload；11 个服务前后身份一致。没有硬约束违规。

## 交付与后续

登记草稿结构与 10-31 相同，8 条全部 pending，code_revision 为本次完整 SHA；approved_by 按用户要求填写 Ryan（Claude 代审，11-02 用户授权），approved_at 仍 null。署名是用户指定字段，不表示另有独立 Claude 审核已经完成。正式 runtime_capability_acceptance.json 未改。
完成条件未满足。已停止执行；当前产物可审阅，完整登记仍需解决保存版本取证范围。
