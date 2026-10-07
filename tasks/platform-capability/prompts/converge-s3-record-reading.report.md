# S3：默认病历材料与同一 skill 按需补读

状态：READY（S3 实现与离线验收）。真实大病历/临床与耗时验证尚未执行，步骤见文末。

分支 `feat/converge-s3-record-reading`；实现基线 `fe2bffdd4ef7618feaeee8f746a7c75b555aea10`。执行器依用户最后决定使用现有 Python skill 工具循环。没有提交、推送、重启服务、迁移已发布资产或修改 PPI；没有前端改动。没有读取或打印 `.env`。

## 冻结目标与根因

新病历版本先获得默认材料包，再由同一个 skill 工具循环补读本次就诊原文、读取绑定依据，最后经 S1 共同出口保存结果。完成条件是：没有宿主专用报告模型轮次；实际模型输入决定引用许可；所有已枚举对象都有交付与检查状态；跨身份来源拒绝；预算到限沿用通用收尾；旧版本保持原路径；平台套件和仓库根全量离线测试通过。

原始因果链：病历绑定 → `material_plan` → `run_record_agent` → 宿主准备/报告轮次 → planned 分支清空 tools/requests → 材料被截断后不能继续自主补读。默认材料准备本身不是问题，问题是它接管了业务执行循环。

## 改动

- `material_blocks/skill_input.py`：新增确定性输入适配器，复用 `prepare_materials`、分页、原文工具、说明书身份核验和报告来源门。适配器不调用模型。没有材料计划的新版本获得用药、基本信息、诊断、手术、检验默认包；声明的材料计划仍可决定预取材料。
- `deep_agent_tool_runtime_service.py`：新版本进入现有工具循环，默认装配病历只读工具和绑定资料搜索，附加冻结对象导航、按药品身份读指定说明书章节、来源约束的单位/日期计算。新路径不调用独立报告智能体或病历 QA 子智能体；格式/来源修正也在相同循环及预算内。
- 实际请求中的预取包和补读返回体经交付观察器登记后，才进入允许引用范围。工具执行、候选检索、回执铸造、trace 预览都不单独授予引用许可。收尾压缩后尚未实际交付的完整来源不会被误登记；此前真实交付的范围保留。
- 冻结本次 run、就诊、版本、解析版本和对象目录。读取沿用既有授权/来源回执，增加返回身份一致性检查；跨就诊、跨 run、跨解析版本或患者权限失败直接拒绝。枚举与片段裁剪分开，取材预算耗尽仍保留已枚举 N 个对象的 N 个状态。
- `tool_loop_budget.py` / provider 边界：预取使用相同起点/时钟，后续读取与依据查询使用同一循环的输入、耗时、工具和模型尝试预算；每次 HTTP 尝试计费，保留最后一次无工具收尾机会。输入额度继续使用现有字符估算方法，不能把它称为精确 tokenizer/provider usage 测量。
- `patient_record_result_contract.py` / `common_result_exit_service.py`：事实、问题、台账完成/无问题/范围例外都使用本次交付来源核验和 S1 共同依据底线。台账允许显式 `fact_ids` / `basis_refs`；缺来源的完成声明改为 `not_checked`/需人工，不以“没有问题”代替完成。
- 新版本保存时由宿主写入 `record_reading_contract=skill_loop_v1`，启动快照冻结该标记。用户没有执行模式选择。冻结的新版本也启用按身份读取能力，不再依赖旧“自动查说明书”开关；原有目录身份、绑定网关和可读权限继续生效。

## 存量与业务边界

未带新标记的已发布版本仍走原 `run_record_agent` 路径，读取/校验旧配置不会补标记。没有改写用户提到的围手术期 `2b37e769… / fe86e2d3…`、L7 `c97f625d…` 资产。本次证明的是代码兼容分流和合成 PostgreSQL 回归，未声称对这些生产资产逐一真实运行通过。

Now：新路径不调用 `consistency.prepare_checks` / `scope.decision` / `scope.exemption` 的业务筛查；`compute.medication_math` 旧消费者从新预取计划中过滤，使用显式输入来源、值、单位、公式、缺口的通用计算工具。按身份读取的章节由 skill 请求决定，未命中或身份不一致返回缺口。

Later / S5：下面内容仍保留在兼容实现或资产模板中，未迁移，也不能称为全平台已无医学规则：

| 位置 | 尚存内容 | S3 处理 / S5 目标 |
|---|---|---|
| `material_blocks/scope.py` | 有限药物类别词表、范围识别、例外及分类决定 | 新路径跳过；旧资产迁移时将范围/例外写入 skill 说明与绑定资料 |
| `material_blocks/consistency.py` | 切皮前 0.5–1 小时、特殊药 1–2 小时、术后 24 小时等比较分支及特殊药名单 | 新路径不运行；S5 移到对应专业 skill，而非通用计算器 |
| `material_blocks/medication_lookup.py`、`label_sections.py` | 旧自动查询词及用法用量/儿童章节优先级 | 新补读由显式章节驱动；旧自动材料声明及已发布行为待 S5 迁移 |
| `material_blocks/templates.py` | 用药模板的检验关键词、指南主题、旧计算声明及描述 | 作为旧资产/新草稿素材保留，不做发布资产变更；S5 重写专业说明和默认素材 |
| `patient_record_result_contract.py` | 兼容报告的固定用药维度键与例外类别枚举 | 保留结构兼容，不能解释为宿主已完成这些专业检查；S5 随资产迁移决定是否改报告结构 |

Not needed：新增执行器/服务、全局模型政策、真实模型 benchmark、旧代码删除（S6）、PPI 内容变化。

## 离线验收

平台原基线 234 项全通过。新增组覆盖病历输入与补读、现有工具目录、材料 PostgreSQL、报告保存、说明书身份及章节核验。

最终平台套件：318 项，失败 0，错误 0，跳过 0，36.722 秒。日志 `/tmp/converge-s3-platform-final.log`。

新 S3 模块单独执行 22 项通过（1.893 秒，含 2 项真实 PostgreSQL）。覆盖：预取够用且只调用同一模型循环；预取未进入输入时禁止引用；手术 4/22 后补读其余 18 个并保留 22 个交付/检查状态；未实际交付/收尾裁剪禁止引用；跨就诊/版本/解析/run/患者权限拒绝；缺体重/检验与取材不全；说明书产品身份不匹配；计算来源/单位/缺口；模型尝试、累计输入、耗时到限收尾；60 个已枚举药物在预取额度耗尽后仍有 60 个未完成状态；指定原文包裁剪仍保留全部已返回对象；补读阶段枚举的新对象继续冻结并留下状态；多位置对象只读其中一处不能算全交付；台账肯定结论的 S1 依据底线；真实 PostgreSQL 回执、共同出口保存及重新读取。

全量错误栈确认 workflow 引用测试用随机哈希取模生成步骤 ID，实际冲突为 `duplicate client_ref: t269`；该夹具改用顺序 ID，相关 13 项通过（1.094 秒，不改变生产 workflow）。最终仓库根全量：13,054 项，失败 0，错误 0，跳过 114，570.500 秒（进程退出码 0）。跳过来自既有 opt-in PG、历史病例/模型捕获包、沙箱、OS 进程元数据等条件；不能将这些项写成已验证。新库 `converge_s3_finalpass_20261008_test`，隔离日志 `/tmp/converge-s3-finalpass-isolation/`，输出 `/tmp/converge-s3-full-finalpass.log`。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/converge_s3_finalpass_20261008_test \
TEST_ISOLATION_REPORT_DIR=/tmp/converge-s3-finalpass-isolation \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-s3/backend \
PYTHONPYCACHEPREFIX=/tmp/s3-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py' -v

TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/converge_s3_20261008_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  bash scripts/acceptance/run_platform_acceptance.sh
```

隔离审计：记录 8,277 次数据库连接，数据库名仅 `converge_s3_finalpass_20261008_test`；非本地网络尝试日志 0 条。测试使用隔离 Redis，没有重启应用服务。`git diff --check` 通过。

没有前端文件变化，因此未运行前端检查。未执行真实模型调用，离线成功不能证明大病历临床结论正确或真实耗时达标。

## Claude 真实验证步骤（尚未执行）

1. 使用本分支已核验代码；记录代码 SHA/工作区差异和实际运行服务所用路径。不要为了验证自动改全局模型、服务或已发布版本。真实调用和必要服务切换由后续单独授权的验证执行者完成；沿用允许的病历模型，禁止 MiniMax 及其端点。
2. 从现有专业内容创建新草稿版本，保留对应 skill 说明和绑定资料，确认宿主生成 `skill_loop_v1`，启动快照固定新版本/材料声明。保留旧发布版本；不要直接修改旧版本的标记或复制旧通过结论。
3. 对大病历 `s1` 与 `1217263` 分别执行新版本，记录 run ID、精确 skill version、就诊 version、parse_run_id、终态、保存报告和重新打开结果。不要用页面“成功”或 completed 工具信封作为临床验收。
4. 查看原始 trace：`material_prefetch` / `material_object_snapshot` / `material_model_delivery` / `material_tool_return` / `material_supplement_delivery` / `material_coverage`。证明只有一个 Python skill 工具循环；没有旧报告智能体、主题规划报告轮次或 QA 子智能体。每次補读要核对实际工具参数、来源 ID、页/单元、绝对范围和 continuation，以及随后模型输入的交付登记。
5. 单独统计诊断、手术、检验：原文枚举总数 N、预取交付数、补读后交付数、未交付数、枚举是否完整。手术如预取 4/22，必须观察实际补读使交付接近/达到 22，或者逐一保留剩余 18 个中的明确未完成状态；不能把导航目录或检索命中算作已读。逐药台账同样 N 个对象留下 N 个状态。若未补读所需页/长单元 continuation，判补读验收未通过，即使报告文句通顺。
6. 抽查最终诊断/手术/检验事实：逐个对照已交付原文页、单元、范围和解析身份。抽查肯定、否定、范围例外、缺口的结论；事实与专业依据分别核对，说明书必须是正确厂家/剂型/规格和实际章节。核对 S1 floor、未完成台账和保存后的结果一致，禁止未交付来源、错患者/就诊/版本或错说明书支持结论。
7. 记录总耗时、模型调用数、补读/依据工具数、模型输入量及收尾情况；用实际调用日志区分预取、模型、补读、收尾耗时，不能把字符预算估算称为实际 token 用量。没有真实基线，本报告不承诺提速比例。发现预算收尾、空结果或缺关键材料须单独列原因，不能另开报告智能体兜底。
8. 输出逐病例验收表与可复查 run/trace：材料交付完整性、检查完成性、事实准确性、结论依据、耗时分别给出通过/未通过；最后给 READY / NOT READY。缺体重/检验、产品身份不一致和越界读取优先复用本次离线用例，避免为破坏性验证修改真实病历或已发布资产。
