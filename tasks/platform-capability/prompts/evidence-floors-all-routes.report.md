# 通用结论依据底线实现报告

状态：READY。实现及离线验收完成；真实模型/浏览器验证尚未执行，步骤见末节。

## 冻结目标与原因

目标：判断类结论逐条有可回查的依据；没有依据或引用未真实交付的资料时，正文和结构化结果均标需人工并说明原因。默认可用资料原文或本次审核对象原文；检查项声明“必须资料原文”后，对象原文不能替代。

验收：default 原生循环、deep_agent/tool_runtime_v1、V2 llm/skill 节点各有离线正反例；创建草稿、版本、运行、结果页连通；根目录全量测试使用独立新 *_test 库；不调用真实模型、不重启、不提交。

因果链：工具返回 ≠ 模型采纳；正文有引用 ≠ 来源属于本次运行；整体存在来源 ≠ 每条结论有依据。旧通用路线缺少最终逐条核验，且 default 无工具流式输出绕过统一最终收口。现在在清除引用标记前核验，每条结论独立匹配，再发布和持久化。

基线：`feat/evidence-floors-all-routes`，HEAD/origin/main `717fcbd42ee54406893c3415904dc37c85e9a728`，含 PR #715。初始未跟踪 `.codex-out/` 保留。任务提及的 `tasks/platform-capability/tools-and-floors-inventory-2026-10-07.md` 在本 worktree 未找到；本报告以当前源码、调用方、接口与实际离线检查为依据。

已读创建协议与能力来源文档；用户在本任务中明确已有批准，直接实现。只读实时接口确认两项资产：

| Skill | 当前已发布版本 | 当前路线 |
|---|---|---|
| `d753a84d-ae86-446d-a4e4-fc970bc99119` PPI处方点评（药师版v3） | `434451b8-ed42-4471-82e5-efe567658171` / 0.3.0 | default / prompt |
| `e5ee5866-bc02-4cf2-abf2-6ae51548576f` 表格逐对象审核 | `a21008c9-3f0d-41fa-88d0-9c0deb7aac8a` / authoring-draft-v1 | workflow |

上述来自只读 `GET /api/v1/skill-platform/products`、Skill详情与versions接口。没有启动运行或改动线上资产；运行中的服务尚未加载本 worktree 的新代码。目录中的 retired prompt 声明不重新开放，旧 default 资产仍按原路线运行并受底线约束。

## 实现

- 新增 `evidence_floor_service.py`：默认识别“不合理/有问题/不符合/禁用/不推荐”，Skill 可追加结论词或声明格式值；默认词不可关闭。忽略明确否定该判断的“未发现/不是…”和文献标题。编号项、同一行多个判断句、嵌套 JSON 逐条独立核对；后项的依据不能支撑前项。
- 直接复用 PR #715 的 `table_finding_evidence.child_basis/record_basis`，没有第二套原文匹配器。资料只来自宿主当前 run 的交付回执；子运行只回放校验过的密封回执，不能重读整块KB来扩充原文。匹配标题、页码、片段、source_ref。引用未交付内容时，即使对象原文匹配也标需人工。
- 对象依据只取冻结宿主输入与实际读取的本次上传原文；不拿示例、提示词模板、生成的上游结果当原始对象。数字字段沿用列名限定匹配。V2文档读取仅把原始抽取结果确实传入当前节点时作为依据。
- `general_task_service` 的三个 default 出口统一收口；无工具流式路径改为完成核验后一次发布，避免先发布无依据结论。纯问答无判断词时不新增结论核验；沿用/补齐现有伪引用拦截。
- `deep_agent_tool_runtime_service` 在原始引用仍存在时核验通用 tool_runtime 输出。绑定病历报告继续使用其既有事实/来源验证契约，不重复用已隐藏引用标记的渲染正文核验；已有临床及表格的证据门保留。
- V2 llm 节点同时覆盖正文和 JSON，来源限于当前节点收到的目录片段；非法引用声明在判断输出中降为需人工，纯问答沿用原有拒绝行为。skill节点也检查独立结构化对象，避免只检查正文而放过 JSON。每个执行节点保存完整审计，协调器聚合并持久化。保留子运行由宿主核对的对象原文依据及已有需人工状态。
- 表格审核沿用逐对象捕获的子运行原始输出和密封交付回执；从冻结子版本读取检查项要求，与包装流程合并，保留更严格者。直接表格判断也支持对象原文以及 source_text 强制项；对象依据不伪造资料source_ref。

通用配置保存在 Skill 版本 `skill_config_json`：

```json
{
  "evidence_requirements": [{"item": "剂量", "require": "source_text"}],
  "conclusion_terms": ["未达标"],
  "conclusion_format": {"label": "结论", "values": ["通过", "不通过"]}
}
```

`require=record` 表示默认两类择一；`source_text` 只认资料原文。要求项按当前判断中的检查项文本或已匹配的对象列名对应。自定义词/格式采用显式声明，不加入业务判断规则。空配置不改变旧版本指纹；未知要求值、重复/空检查项拒绝保存。

创建助手沿用现有 `PUT /candidate`、expected_revision与Apply链路，Skill和V2草稿均增加中文检查项输入与下拉。保存后进入草稿差异、版本配置与运行冻结快照；修订既有版本会恢复配置。保存冲突保留本地编辑并阻止Apply；流程画布与依据编辑互斥保存，防止丢失未保存修改。

运行审计 `schema_version=evidence_floor/v1`，每条保存 `conclusion/reason/verdict/require/basis/gap_reasons/review_reasons/rejected_citations`。问题原因包括 `basis_missing/source_text_required/citation_rejected`。`trace_json.agent_trace.evidence_floor` 与 `output_object_json` 经运行详情接口投影成 `analysis_result.evidence_floor`；V2另保存节点checkpoint审计。无需数据库迁移。

结果页使用共享 `FindingEvidence`：每条结论展开资料文件名、页码、原文片段，以及处方/病历/审核对象行号、列名、原值；两类分开标注。单份结果、通用表格、已有表格摘要共用该组件。需人工显示中文原因。

## 验证记录

所有模型边界均为mock。测试引导跳过 .env、阻止外网，使用临时存储/专用测试Redis和受保护 *_test PostgreSQL；没有读或打印 .env、选择或配置被禁用模型、重启服务、commit/push。

| 检查 | 实际结果 |
|---|---|
| 新增底线与原有创建/版本检查 | 105 tests，OK（含真实隔离PG版本写入、运行审计持久化、详情投影） |
| 各路线/创建/深度运行相关集 | 525 tests，OK；最后包装/表格修正另跑134 tests，OK |
| 旧PPI上下文兼容性修正 | 全部曾失败模块184 tests，OK；含新底线的交叉检查122 tests，OK |
| `npx tsc --noEmit --incremental false` | exit 0 |
| `EvidenceRequirementsEditor.dom.test.tsx` | exit 0：默认值、Skill/V2保存、CAS冲突、原配置保留、脏草稿门 |
| `EvidenceFloorPanel.dom.test.tsx` | exit 0：两类原文、点击展开、原因、保存运行的结果页接线 |
| `npm run test:table-review` / `test:workflow` / `test:skill-platform` / `test:execution-view` | 全部exit 0；前三项顺序set -e，结果工作台单独执行 |
| 根目录最终全量 | 12957 tests，OK（114 skipped），557.301秒，exit 0；实际执行12843项通过 |
| `git diff --check` | exit 0 |

路线矩阵覆盖：已交付资料、仅对象原文、均无、伪文件引用、伪原文片段、严格项仅对象原文、严格项有资料。额外覆盖：别项依据借用、未返回页码、外来source_ref、密封回执被篡改、结构化对象绕过、未交付生成正文、上传原文、显式结论格式、原有病历报告和表格契约兼容。

首次根目录全量：12946 tests，2 failures，114 skipped。两处失败是空默认字段改变旧草稿/导入包的配置指纹，已修复并通过原失败用例。首次结果不当作最终通过证据。

中间一次全量执行期间发现表格对象原文不带source_ref会触发汇总错误，以及包装策略传递遗漏；修正后重新冻结代码并在新库重跑最终全量。中间日志 `/tmp/evidence-floors-full-superseded.log` 不作为最终代码通过证据。最终代码哈希冻结在 `/tmp/evidence-floors-final-code-hashes.json`，最终全量期间不再改实现文件。

中间全量另发现42个旧PPI用例的调用上下文不含新增可选字段，属于本次字段接入的兼容遗漏；已改为兼容读取，不改变PPI业务判断。全部曾失败模块复验184 tests通过后，重新冻结并启动最终全量。相应证据 `/tmp/evidence-floors-all-compat-final.log`、`/tmp/evidence-floors-compat-final.log`；旧快照日志 `/tmp/evidence-floors-full-compat-superseded.log` 排除在最终通过依据之外。

最终根目录命令：

```sh
PYTHONPATH="$PWD/backend" \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/evidence_floors_acceptance_20261008_test \
TEST_ISOLATION_REPORT_DIR=/tmp/evidence-floors-isolation-acceptance \
PYTHONPYCACHEPREFIX=/tmp/evidence-floor-pycache \
backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'
```

日志：`/tmp/evidence-floors-full-final.log`、`/tmp/evidence-floors-routes-final.log`、`/tmp/evidence-floors-focused-final.log`、`/tmp/evidence-floors-tsc-final.log`、`/tmp/evidence-floors-authoring-final.log`、`/tmp/evidence-floors-result-final.log`、`/tmp/evidence-floors-execution-view.log`、`/tmp/evidence-floors-last-fixes.log`。前端相关npm命令已执行并返回exit 0，其控制台结果在本次工具记录中。依赖仅建立被忽略的 .venv/node_modules 链接，指向主checkout已有依赖。

最终隔离日志确认：数据库连接仅 `evidence_floors_acceptance_20261008_test`，外网连接尝试0；记录在 `/tmp/evidence-floors-isolation-acceptance/`。最终25个实现/测试文件哈希与全量启动时一致，分支及HEAD未变，`git diff --check`通过，原有 `.codex-out/` 保留。没有提交或推送。

离线验证证明宿主证据门、配置持久化和DOM接线；不等同于真实模型的临床判断正确性或真实浏览器整条操作链。来源匹配证明“确实交付/出自对象”，不自动证明该段资料在语义上足以推出结论。默认只识别声明及默认词；其他结论表达需Skill显式声明。

## Claude 真实验证步骤（尚未执行）

1. 在另一次获准的真实验证中加载本 worktree 代码，记录服务对应checkout/HEAD和改动文件hash。当前任务明确禁止重启和真实模型调用；不要把只读接口HTTP200或旧服务结果当新代码验收。禁止模型/端点仍须遵守仓库禁令。
2. 单张：使用 `d753a84d-ae86-446d-a4e4-fc970bc99119` 的精确发布版本 `434451b8-ed42-4471-82e5-efe567658171`。准备去标识的一张处方，至少含两项检查，让一项实际调用检索并返回资料原文，另一项只描述对象原值。默认要求下分别展开已核对的资料原文与对象原文；记录run_id、冻结版本、tool输出和证据floor。无依据或伪原文必须需人工，且前项不能借后项引用。
3. 创建助手使用目录允许的 tool_runtime_v1 新草稿，为“剂量”选“必须资料原文”，只创建/使用未发布验证助手，不改当前已发布版本。沿用同一去标识对象与已授权资料，核对草稿差异、保存版本skill_config和冻结快照。只有原剂量时必须需人工并有source_text_required；实际读到匹配资料原文后才满足要求。另核对不含判断的整理输出不新增依据警告。当前 PPI 的 prompt 声明已经退休，不能为这项验证重新开放新建/修订该路线；离线数据库检查使用受支持的 deep_agent/tool_runtime_v1 创建链路。
4. 表格：用 `e5ee5866-bc02-4cf2-abf2-6ae51548576f` 的精确版本 `a21008c9-3f0d-41fa-88d0-9c0deb7aac8a`，表格至少两个对象，固定列映射和被调用的单张审核版本。默认策略、严格策略分别运行；每对象分别核对子run_id、冻结子版本、真实返回片段、原始行列值和每项降级原因。另一对象/子运行的原文不能借用，本次未返回的原文不能通过。
5. 单份与表格结果页实际点击每项“展开依据”，对照原文件/页码/原文和原始表格行列；刷新、重新打开运行详情后仍应一致。保存真实截图、run详情、节点checkpoint及子运行证据，明确真实模型输出是否触发了预期场景。若模型没有产生缺依据/伪引用场景，不能声称负例已真实验证；离线矩阵仅作对应宿主门的确定性证据。

Now：本次底线、创建配置、展开原文和离线验收。Later：获准后的上述真实模型/浏览器验收；任意措辞的语义分类或语义蕴含评估。Not needed：新服务、业务规则、新证据协议、全局模型/部署策略修改。
