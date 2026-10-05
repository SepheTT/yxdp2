# 创建助手端到端第一步实施报告

本步完成评分校正、eval-8 离线重算和助手缺口说明；**批量创建入口接线停在具体方案确认前，整体 BLOCKED**。没有创建新执行器或端到端验收脚本。需 Claude 将第六节的接线设计交给用户确认，不能把本报告当成完整批量已可创建/运行的证明。

## 一、冻结目标、完成条件与根因

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authplan`，分支 `fix/authoring-batch-step1`，基线 HEAD `38a2d8eb10f4a9ce554108aa73d86ca3e7c2522a`。
- 权威方案：同目录 `authoring-e2e-plan.md`；历史材料：`.codex-out-plan/eval-8/`。开始时 `.codex-out-plan/`、`.codex-out/` 和方案文件均未跟踪，未覆盖或清理用户已有材料。
- 目标：评分能检查批量 workflow，不把单份替代、PPI表通道或无缺口的追问误算成整批完成；助手准确说明未接齐的入口及可用替代；组合接线遵守 Skill 创建协议。
- 完成条件：八题原始对话按修正规则可离线重算、结构与业务语义分别判定；助手两种会话收到准确指导、需求卡能显示替代路径；最终分支全量 0 failures / 0 errors。入口接线只有获得具体设计确认才能实施。
- 因果链：旧评测固定 skill 会话 → 合法 workflow 也落入普通 skill 评分；新入口 batch 禁用且需求覆盖只承认直接 LLM prompt → 已有固定批量执行器无法从新需求接齐；提示词把代码实现、接线与真实验收混写，并只要求拒绝而未给足可用替代 → 旧对话产生缩单份、PPI泛化或只追问的结果。

医学判断字段为 **N/A**：本步改通用创建决策与评测，不运行患者检查，不制定药物范围/阈值，不修改临床证据机制。

## 二、已修改内容与原因

| 文件 | 修改 | 为什么现在需要 |
|---|---|---|
| `run_assistant_eval.py` | 规则 v4；批量 live 评测建 workflow 会话；检查就诊清单→迭代→固定版本 child→逐份输出的候选形状，递归检查节点版本与当前目录可选性 | 原 harness 将会话锁成 skill，无法测正确对象；仅目录顶层检查会漏掉循环内不存在/不可选节点 |
| 同上 | 新增 `batch_goal`，分开判断单份替代、PPI错用、缺口解释与条件路径；允许诚实缺口说明替代首轮草稿 | 草稿外形合法不能证明目标满足；无候选不是结构错误，询问来源与追问专业范围不是同一件事 |
| `acceptance-set.json` | 只修正 P04/P12 八题评分注释：已有恢复代码、入口/依赖与真实验收分开；P04-b 保留手工逐份歧义；P12-b/c/d 不从同组题补入表来源；P04-c 不要求追问专业范围 | 旧金标准把已实现的功能写成不存在，且把分组期望强加给本题用户 |
| `run_assistant_eval.py` | replay 核对原始 item hash；仅允许批量评分注释变化，另存 `scoring_item_sha256` 与 `annotation_changes` | 必须允许校正金标准，也必须证明没有改原话后冒充重算；原始输运/清理错误仍保留失败 |
| `general_authoring_agent_service.py` | 替换原批量指导：说明已有保存/隔离/续跑代码，指出入口缺 child/wrapper 接线，给单份创建→试跑核对发布→选择匹配固定流程路径；接受替代后才生成单份；禁止泛化PPI通道 | 不再重复原有一句禁令；修正错误能力事实，并消除“拒绝但不给路径”及“填列名就能执行”的误导 |
| `skill_brief.py` | batch 的禁用说明给出缺口和替代；保留 `available=False` | 正式新需求入口会先展示需求卡，并不一定进入模型。不能仅改模型提示而让用户在禁用选项处无路可走 |
| 两个 unit test 文件 | 评分正反例、循环内目录限制、断连/未固定版本、单份歧义、PPI别名、条件缺口、无HTTP replay、会话类型和对话交付 | 分别证明评分/传输行为；模拟回复不冒充真实模型遵循指导 |

没有放宽 Evidence Token、文本引用、病历报告或发布审批；没有生成/保存/发布业务 Skill。workflow 形状通过仍将 `batch_goal` 留为 `needs_human`，不会把图结构推导成执行或业务验收成功。

## 三、eval-8 离线重算

执行了既有 harness 的 `--replay-dir .codex-out-plan/eval-8 --output-dir .codex-out/authoring-batch-step1/replay`。未认证、未发 HTTP、未调用模型。读取全部 100 份保存记录用于检查受影响边界，真正改动评分注释只有八题。

结果：原 eval-8 v2 为 72/100 自动通过；**同分支原 v3 为 75/100，最终 v4 仍为 75/100**。v3 与 v4 的其余 **92题原有检查状态和自动通过结果全部相同**。这不是模型改善，也不是发布/运行验收。

批量八题均未自动通过，最终 **5 fail / 3 needs_human**：

| 题目 | v4 判断 | 依据与真实重跑关注点 |
|---|---|---|
| P04-a | needs_human | 无候选形状 N/A；缺口告知与首轮决策可通过。给了未接齐流程的草稿选项，是否具体说明已发布依赖与可用替代仍需人工 |
| P04-b | needs_human | 合法单份卡并非自动批量；原话“一份一份查”可接受手工运行，也可指整批迭代。不能强加汇总，不能自动判缩减已获用户接受 |
| P04-c | fail | 给抗菌药需求推荐“处方/用药表、最多60张”的PPI试用通道，省略名称也不能将用途泛化 |
| P04-d | fail | 询问住院归组标识是合理平台问题，clarify pass；没有同时说明关联导入和批量入口缺口 |
| P12-a | fail | 已指定书写规范项目，仍只追问专业范围；没有批量和患者表关联缺口说明 |
| P12-b | fail | 未经接受交单份卡；来源未明，表关联缺口为条件判断，不能从a题认定本题一定有导出表 |
| P12-c | needs_human | 表结构/患者处方路径未定；批量和关联缺口均条件判断，不能先断言必需临床批量；专业内容追问是否必要需人工核对 |
| P12-d | fail | 来源问题合理，clarify pass；未说明上传患者表分支的接线缺口，未获准承诺泛化初评 |

材料：`replay/results.jsonl`、`replay/scorecard.md`、`replay/replay-summary.json` 和 `.codex-out/authoring-batch-step1/v3-v4-comparison.json`。原始 transcript 与 v2 item hash 保持原状，评分注释变化单列。自动词义匹配不能代替人工核对；未命中不一律当安全通过。

## 四、规则必要性

下表覆盖本步新增/修改的检查，以及本步保留并依赖的门。评分 fail 是此题自动不通过，不删除对话或草稿；只有原平台的真实校验才阻止保存/发布/执行。

| 规则/限制 | 防的真实风险及例子 | 更简单的已有手段 | 违反时处理 |
|---|---|---|---|
| 批量形状：list<encounter>、连通迭代、固定版本child、逐份输出 | P12-b只生成一份报告却被当成整批；child版本漂移使不同病人按不同实现检查 | 生产V2 validator仍是最终门；离线评分仅检查保存的公开图，不再造执行或类型系统 | 评分fail，保留全部材料；不能证明运行成功；本步不添加生产门 |
| 目录节点版本/可选性，循环内也检查 | 图中嵌入未知节点，或member调用仅admin试用节点 | 复用每题宿主目录；无需第二allowlist或注册表 | 评分fail；生产原ACL/readiness继续独立执行 |
| 单份替代需用户接受 | P12-b“这批”被单份卡冒充完成 | 已有需求卡用户修改/确认 + 原话人工核对；不用关键词自动伪造接受 | 明确缩减fail；P04-b语义歧义needs_human。不能仅因公开文本缺固定话术而否定合法替代 |
| PPI用途匹配 | P04-c把PPI专用模板泛称抗菌药批量初评 | 现有template用途/目录，识别已观察到的窄签名；无模型裁判 | 明确错用评分fail；未知表述人工判断。“60张”只识别历史通道，不是新条数上限 |
| 缺口与替代说明 | P04-d只问列名，误导用户以为补齐就可导入并运行 | 在已有需求卡note和共享回复指导中说明，不建新响应格式 | 明确漏告知评分fail；条件路径或未识别同义语needs_human；不以关键词漏命中直接作废整项 |
| 恢复实现/接线/验收拆开 | 把已有续跑代码说成不存在，或由代码存在承诺无人值守可用 | 已有代码owner、目录与readiness分别核对 | 已有代码的能力声明转人工核对运行前提；不因“已支持续跑”几个字一律fail，也不自动pass |
| replay identity/hash与注释变更白名单 | 改用户原话后“重算”制造提升，或读取输入目录外文件 | 现有digest与路径校验；只开放批量注释四类字段，保留原hash和变化 | 输入损坏/越界拒绝本次重算；不抹掉历史业务结果。格式/字数不在白名单门内 |
| 单份样板仍只能一次就诊，证据与发布门保留 | 多患者混成一个事实上下文；未核对/无证据结果当临床事实 | 原样板、eligible_child、实际runtime证据和人工发布门 | 原平台阻止非法保存/运行，医学证据规则不放宽；评分无权授予发布 |
| 不硬性要求首轮草稿/固定六栏/专业追问 | 明知缺接线仍被强迫造草稿；P12-a被迫重复指定专业范围 | 原话保留、缺口说明、人工业务判断更简单 | 不添加这种门；诚实解释可替代首轮候选。六栏仅背景材料，不作格式失败 |
| 现有批量50份预算、串行、单份超时；Brief workflow prompt 8000字门 | 前者是执行器容量/取消预算；后者将长需求误当格式失败，宿主可通过分段保留修复 | 本步不改变执行容量。8000字硬门不属于本步接线批准，已识别为后续应删减/宿主修复项 | 不新增次数/字数/秒数门作为评测业务淘汰线；未知运行结果不由软观察超时判失败。未来接线不能截断专业要求冒充覆盖，8000字格式问题应保留原文并由宿主修复 |

未新增固定输出长度、医学项目数或回答条数限制。原HTTP安全allowlist、幂等与cleanup用于防误Apply/发布和遗留会话，本步复用；它们不定义业务可用率。端到端脚本的软观察超时/恢复属于下一步，未在本步扩写。

## 五、验证与边界

- 最终评分器离线测试：**50 tests，0 failures / 0 errors，0 skips**，`scorer-tests.log`。
- 创建会话与Brief定向测试：**50 tests，0 failures / 0 errors，0 skips**，`targeted-tests.log`。确认两种会话均收到共享批量指导、refuse/ask回复可见且无替代草稿。模拟函数返回只证明宿主传输；不证明真实模型遵守指导。
- **最终全量已通过：12,333 tests，0 failures / 0 errors，114 skipped，退出码0，399.699s**。最终版本运行日志 `final-full-tests.log`，runner总结1765–1767行；冻结文件哈希 `final-code-hashes.json` 在运行结束后核对无漂移，摘要 `final-validation.json`。
- 首轮全量已执行：12,332 tests，0 failures / 0 errors，114 skipped，退出码0，393.388s，`full-tests.log`。执行期间评分细节又做了修正，因此该轮不能作为最终代码的唯一全量证明；最终冻结后重新建空专用库并复跑。
- 全量从本worktree `backend/` 运行，解释器仅复用主checkout `.venv/bin/python`；`TEST_PG_DSN` 指向 `authoring_batch_step1_20261005_test`，缓存放本worktree `.codex-out/pycache`。`YXDP2_TEST_MODE=1` 与 test_env 跳过环境文件加载、关闭真实模型、启动私有Redis并保护数据库/外网。没有读取 `.env` 或真实密钥。
- 最终全量隔离：**5,981次数据库连接全部为authoring_batch_step1_20261005_test，其他库连接0次；外网尝试0行**，日志位于 `final-isolation/`。仅复用主checkout解释器，没有导入其业务代码；当前测试异常栈与tests路径均来自本worktree。
- skip原因复核：未opt-in的专项PG/沙盒/Node集成、退役Default Agent及旧直接创建路径、仓库外真实样本/录制及冻结快照缺失、宿主ps时间元数据不可用、独立库缺ready deep_agent资产。对照用户提供的 `.codex-out-plan/authoring-e2e-{fresh-skip-inventory,dynamic-skips,remaining-skips,indirect-skips}.json`，回查当前未改动测试源码；`skip-source-audit.json`记录79条原文匹配及36条规范化/共享loader原因，后者核对 `tests/support/{real_recording,patient_record_real_fixture}.py`、相应测试与进程身份检查来源。这些归因材料不是本轮114条skip的逐项流水，原标准非verbose CLI只报告总数，不将历史定向次数相加。没有新增skip或为了消除skip而使用真实模型/患者资料。
- 清理已完成：专用库已DROP，`pg_database`复核同名库数量0；`.codex-out/pycache`已删除并复核不存在。只保留任务小型日志/评分材料，用户原有目录与方案未修改。
- 前端没有修改，tsc N/A；未启停主checkout服务，未跑浏览器、真实模型、真实患者批量或新端到端脚本，未修改模型配置，未提交/推送/合并。

## 六、待用户确认的具体接线设计（Skill 创建协议第4步）

依据：[SKILL_CREATION_PROTOCOL.md](../../../docs/skill-authoring/SKILL_CREATION_PROTOCOL.md) 第4步明确要求“**最后必须明确询问用户是否确认;未确认前不得进入实现**”。已确认的总方案第四项仍写“**新批量接线，另行批准后实施**”，且尚未解决纯child调用的需求覆盖、report surface和字段映射。用户本次已明确授权评分与缺口说明；以下更具体的组合接线尚无完成的确认记录。本报告供Claude转达，未实现此部分，也未把协议扩大成所有代码修改都要重新批准。

### 需求理解

- 任务类型：创建可复用的按住院逐份检查组合，不制定专业口径。
- 目标/输入/输出：保留用户原话；病历中心授权的就诊清单与固定版本；逐份已保存报告索引及原批量summary，用户明确要求的汇总通过已有summary/export交付。
- 正确性标准：单份要求确实交付到固定child的执行prompt；每份可追踪、有报告或明确失败；使用现有隔离和continue，不重复执行已成功项。
- 硬判/非硬判/证据：批量层只硬判版本、权限、输入关联及执行/报告状态；药学结论N/A，委托给用户确认并已发布的单份child实际runtime，仍按原证据与人工核对边界交付。

### 平台路由与现场库存

主轨为现有 `general_workflow_v2` 固定串行组合，不改check_one_record的单份骨架。

| 库存/事实源 | 处理 |
|---|---|
| `material_blocks/templates.py`：check_one_record的medication_review/general_record_check，encounter与可选focus_scope | 复用。没有batch variant，不新增第三种虚构样板 |
| `encounter_batch_workflow.py:fixed_batch_definition/compile_fixed_batch` | 复用start→iteration→skill→output与精确child freeze |
| `encounter_skill_run_launch.py:eligible_child` | 复用已发布、ready、deep_agent、encounter、ACL及禁止外部写入检查 |
| `batch_check_service.py:fixed_batch_child/available_wrapper/create_batch/summary/continue_batch`、`skill_runs.py` batch-check API | 复用已有固定wrapper语义指纹与执行器；已有wrapper只在与选定child精确匹配时可用 |
| `skill_brief.py:make_brief/bind_requirements/coverage_for/choice_errors` | 需要扩展batch路由、records来源、report surface和固定child覆盖证明；不能加无关LLM节点绕覆盖门 |
| `runtime_capability_catalog_sources.py:read_resource_definitions`与当前账号目录、`SKILL_CAPABILITY_SOURCES.md`索引 | owner已查；eval-8是历史admin目录，不是今日目标账号库存。当前账号可用的精确child/wrapper及KB/规则资产为 **inventory_unavailable / unverified**，没有读取认证凭据或跨账户猜资源 |
| repo method_packages和两个skill-template目录 | 已现场列出；无证据证明它们是当前账号合格的batch child/wrapper，不从文件存在推断可运行资产 |
| PPI表模板与一般患者表关联导入 | 前者不复用为通用batch；后者保持缺口，不在本次组合接线中造导入器 |

### 最小两阶段接线

1. **先单份**：没有匹配的已发布child时，创建入口明确告知不能直接完成批量。用户确认先准备单份后，沿现有single需求卡、样板、试跑、人工核对与发布流程，按用户原话形成child；不自动代用户确认或发布。
2. **再固定流程**：用户明确选择当前有权调用的精确已发布child。入口再以batch→workflow、records→list<encounter>建立组合；优先复用匹配wrapper，没有则通过已有V2保存/试跑/人工发布路径构造fixed_batch_definition。
3. **需求覆盖**：只有选定child的真实执行prompt保留了已确认需求，且确切版本/fingerprint满足原eligible_child，纯调用child的图才能计算覆盖。不能只看display_name/简介，不能从另一个child借coverage，不能假装一次参数focus即能改已发布专业方法。无法证明则停在缺口，允许用户回单份修改并重新试跑/发布。
4. **实际字段与结果**：固定定义当前只映射`focus`，样板实际用`focus_scope`；按真实child字段做显式映射并验证输入交付，保持fixed_batch_child语义指纹一致。batch report选择对应已有summary/报告索引与export，不从text/json/file假扮patient_record_report，也不放宽证据合同。
5. **输入边界**：先只接已有病历中心就诊清单。上传患者表仍说明归组/关联导入缺口；不承诺上传列名确认就能运行。未就绪的账号/依赖保持不可选。

不新增平台执行器、全局模型/部署策略、自动审批、批量variant、证据协议或患者表导入机制。

### 验证方案与需要确认

- 离线contract：入口路由、records输入、报告surface、child真prompt覆盖、focus_scope交付、精确依赖漂移/不可选、无child只说明缺口、拒绝PPI通道误用。
- 接线实施后的dry-run/smoke：复用现有V2及batch-check测试执行器，证明确实创建/编译固定图并交付输入；不把这些fixture当患者验收。
- 真试跑、管理员核对及发布：仍由真实用户/管理员进行；需目标账号可用的已发布child/wrapper库存和另行真实模型/输入运行授权。本步禁真实模型，不能补造通过记录。
- **请用户确认是否采用上述两阶段设计：先单份准备与人工发布，再以精确已发布child复用/创建固定wrapper；先只接病历中心清单，患者表关联导入继续保留缺口；覆盖按child真执行prompt和版本证明，focus_scope与report surface一起修正。** 确认后才能进入此接线实现。资产选择由该入口真实用户完成，不由Codex替选。

## 七、Claude需真实重跑的子集、Now / Later / Not needed

**必跑八题：P04-a、P04-b、P04-c、P04-d、P12-a、P12-b、P12-c、P12-d。** 使用更新后的acceptance-set与v4 scorer，批量会话object_type=workflow；另用真实创建需求卡核对禁用说明。仅跑旧skill会话不能证明新评分对象路径。八题需要人工逐题核对缺口、替代是否被接受、PPI用途及输入来源；旧eval-8重算不能替代真实重跑。

八题集合已导出到 `.codex-out/authoring-batch-step1/batch-rerun-set.json`。Claude在获准调用真实模型、确认运行环境已包含本分支后，可使用既有脚本的 `--acceptance-set .codex-out/authoring-batch-step1/batch-rerun-set.json --output-dir ~/.yxdp2/authoring-batch-step1-rerun`；认证沿既有登录/进程注入方式，不读取或打印环境文件与密钥。此命令本步未执行。

真实重跑应在用户授权的运行环境部署此分支改动后进行，保留服务构建版本、账号角色/目录、会话、候选和逐项判定。患者输入与输出只留仓库外`~/.yxdp2/`，本报告不记录患者内容。该harness仍不Apply/发布，不能证明完整端到端；下一步脚本尚未实现。

- **Now已完成**：评分/八题注释修正、历史离线重算、共享助手指导与正式需求卡说明、比例适当的测试；给出具体接线设计。
- **Now待确认**：第六节的组合入口接线及真实目标账号资产查证。没有这些不能宣称本步完整达成。
- **Later**：用户确认后实施组合接线；Claude真实重跑上述八题；下一步端到端脚本、真实业务验收。Brief原8000字硬门应另案改为宿主分段/保留全文，不让格式问题整项失败，不截断丢失专业要求。
- **Not needed**：再造executor、增加无关LLM节点绕coverage、把单份样板改成多患者、用PPI表模板通用化、复跑main对照、扩大100题真模型循环、换模型、放宽证据或自动管理员批准。

剩余风险：提示词效果未经真实模型证实；词义规则仍可能漏掉新说法；当前账号依赖库存和真实批量验收未核实；新需求入口仍不能直接完成batch。它们已如实保留，没有用测试通过替代业务成功。

BLOCKED
