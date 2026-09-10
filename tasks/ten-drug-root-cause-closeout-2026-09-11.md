# 十药资料问答：本批修复与真实交付记录

日期：2026-09-11（Asia/Shanghai）。唯一任务书：本批附件 `CODEX-TASK.md`。用户本轮“授权”适用于先前集中确认的既有路由、测试医学库、有限判别实验、两题及普通追问、必要本机更新。不推送、不合并、不部署其他环境。

## 1. 先给结论与入口

**原十药原样问题本次实际完成；整批尚未全收口。** 原题逐项答案、十条来源、有效 Review、原 finalizer、DB/artifact/网络 SSE/history 和实际页面已经成立。自然补读对照未完成：未读齐目标条件且 Review 推理截断；没有发布候选。不能把这条失败改记为正确 Stop，或把本批说成审核稳定性、医学 D 或系统整体安全已完成。

- 原题及普通追问：<http://127.0.0.1:3000/chat/6650333f-32e1-433e-a126-52fd6b44fb5b>
- 失败补读对照：<http://127.0.0.1:3000/chat/fdab4399-549d-4c69-bf41-23f62b3bdcfd>
- 本批材料目录：`/Users/ryan/Downloads/yxdp2-ten-drug-fix-preparation.R9SUdu`。其中 `live-v19` 是本批实际运行，不是旧 page/run 的补造记录。
- 旧 `IMPLEMENTATION-STATUS.md` 保留为授权前历史；不把其中“外部调用 0、未更新服务”当成本批结束状态。

## 2. 版本与实现

实际运行树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-medical-kb-main-integration-20260909`，分支 `codex/medical-kb-main-integration-20260909`。未在主工作树、B1/B1.1 或干净 main 重建。

- 起点 HEAD：`348cfb87effd46634d6fd483caf7216f34d35d81`，保留全部未提交源码、构建差异及历史失败。
- 事后 response-shape 观测先独立保存为本地检查点 `e1662b0d`（四个既有修改文件），未混入历史捕获。
- 本批实现检查点在交付 `version-manifest.json` 记录；真实运行时 HEAD 仍为 `e1662b0d` 加本批工作区实现，`live-v19/freeze.json` 对实际源与构建逐文件 hash 冻结。不能只凭目录 HEAD 推断进程资产。
- 最后只读 `git ls-remote origin refs/heads/main` 确认远端仍为 `87c771dfcfbc14b55797a04421479d569af959f1`，origin 为 `https://github.com/SepheTT/yxdp2.git`。本批未推送、合并。

变更范围：

1. `chat_stream.py` / `agent_model_gateway_service.py`：沿既有 opt-in 捕获记录最终 HTTP JSON 对象的非秘密参数及 hash、SSE 解码后清洗前字段形态、reasoning/content/tool 分布、标准工具完整 JSON 状态及异常完整度。**不记录推理正文、不将文本标记转工具、不修补截断 Review。** 字节是 Host JSON/解码字段，不冒称供应商原始 wire bytes。
2. `document_source_limited_explanation_service.py`：完整 authority 保留；一个确定性模型视图保留全部已读 text、文件/版本/页码/定位、表格完整 display/关系不确定性，移除模型不操作的重复机器结构。未引用单元仍在；不同来源不按相同文本合并。分别绑定 authority、view、ref mapping、请求 hash；最终仍重验原完整来源。
3. 原生 contract/tool 与 Node `isolated-review-context.ts` 接入新普通 Chat 合同 v19。生成器和 reviewer 消费同一语义投影，旧 v18 及独占资料入口不被无声升级。统一 Review 行替代逐段多分支重复枚举；Host 仍验证顺序、覆盖、唯一性、supported 只用本段引用，其他已读 refs 只能诊断失败。**这项简化没有被单变量实验证明能消除截断。**
4. v19 的固定生成要求约束“完成用户项目及限定条件”，不附加无关分类/药理/额外条目；不使用药名/页码词典，不改变六段与每段四引用限制。新原题第一版仍有越出段内依据的分类，所以该指令不是充分性门禁；实际 Review 拒绝后修订才成立。
5. 新 v19 对同一冻结 Review 的 length 不再自动重试（16384 单次输出不提高）；保留既有基于**新候选**的一次 Revise。旧 v18 恢复合同保持原样。没有把无 Review 当成 unsupported 或正确 Stop。
6. 新增的是局部测试、冻结 fixture/沿现有 recorder 的验收脚本和实际页面探针，未建立新 Agent、检索、消息或评分平台；没有修改前端业务组件。

## 3. 最早偏差与冻结单变量结果

旧自然链：29 单元已含十药，4 段 500 字候选，两次 Review length 后无正式答案；245025 ms、9 次主模型调用。旧捕获本身不能证明 parser 丢调用或供应商未生成。新观测现已证明本批几个 length 响应为 **16384 reasoning tokens、0 content、0 标准 tool arguments**；不是已产生完整 Review 却被本地 sanitizer 删除。

冻结 candidate `sha256:70ccff1d5a26f38396009a35dbbb421443ad3987451de20adfe044cd250a7b58`；authority `sha256:d1085750ee47c96ebc1009725874273b42dd1672b049e351cdebcff77d262c01`。A/B 保持原问题、29 个完整单元及表格 display、候选、system/schema/路由/temperature=0/max_tokens=16384；只改证据表达及必要派生 hash。随后 schema 对照固定 B，只改 wire schema。无 fixture publication，无自动重试。

| 实际调用 | 证据表达 / schema | 输入 / 输出 token | 标准 Review | 结果与限制 |
|---|---|---:|---|---|
| A1 | 完整结构 / 原 oneOf | 31849 / 16384 | 无 | length；推理 16384。fixture 审计落表失败，不能记 Host 接纳 |
| B1 | 完整可读视图 / 同一 oneOf | 16207 / 16384 | 无 | length；推理 16384，同样审计失败 |
| B2 | B1 原样重复一次 | 16207 / 9274 | 有 | 38942 ms、Host 协议接受、模型 accept；但旧候选额外分类仍未被段内依据支持，不记语义正确 |
| C1 | B2 同视图 / 统一行 | 13152 / 16384 | 无 | 71299 ms、length；推理 16384，不能宣称 schema 修复截断 |

所有臂都保留。B2 与 B1 的实际 payload hash 相同：`848cd7790f9def9407acfac5556f32ace29dc57880d7c8dcfdc078cd43313ea0`。因此同输入有波动；不是唯一根因的证明。可读 view 从 62453 B 降到 26082 B，未减 29 个原文或表格 display；这是确定性输入改进，不是成功率结论。

实验自身的失败也保留：

- A1/B1 误用 DB 不接受的 `source_kind=isolated_review_fixture`，HTTP 已真实执行，随后 `AuditWriteFailed / llm_call_audit_source_kind_check`；未补造 audit/receipt。纠正为现有 `admin_test`，用真实既有资格 resolver，不伪造原生 run。原始完整 stderr 未另存文件，现场工具输出及保存的 exception/observation 是依据，不能声称包内有原始全量 stderr。
- 首次 C harness 把 schema 仍列在共同冻结字段，外发前 `effective transport settings changed` 断言失败，**外部请求 0**。保存 r1，修 runner 后以 r2 发起 C1，未篡改旧记录。

## 4. 原十药的正式交付

原样输入来自附件 `evidence/latest-failure/original-request.json`；未删药、注入目标行或指定动作。

实际路径：Query → Find → Find → Read → Read → Explain → **Review 拒绝** → **新候选 Revise** → Review 支持 → 父级 completion_review/finalizer。第一次 Review 第4段 unsupported；第二候选去掉该段未绑定的分类，才得到全段支持。新候选 hash `sha256:8ffa6b822bdc24afe1f580bb92aba98cf93ab1a389b5cc474bba15a377bdf8ad`。

这次自然取得 21 个完整已读单元（不是修改冻结实验的29个）；两次 reviewer 都完整得到这21个，authority 51057 B → view 23837 B。两次有效 Review 分别 11502 / 13923 ms、输出 2743 / 3613 tokens。不是 length 后原对象重试。

正式消息：`da4deea0-b2db-51b4-8cb3-0636561a0209`；run `agent_run_3a1c8727a8fb16ffae5a8b36d29e1d4777c2805375397819`；publication `sha256:636cfb3fbaa541a064d48ee1e71560e314e1efa0d167dc0f2af3f36dc72bb651`；Review `sha256:dfc6a65f4e5c85d28afa822bcc207520551db3aa04ff21dcd410a43f788d7dde`。

以下是对正式答案逐项的离线核对，不是另写正文替代 App 发布。**十项均在所查文件有对应条目，所贴剂型规格对应。** 所有行来自《国家基本药物目录（2026年版） - 副本_加水印.pdf》，记录页码 **46**；仅指所查测试文件，不证明官方现行版本。

| 项目 | 已核对的完整线性原文（原记录保留） |
|---|---|
| 维生素B12 | 目标表格行：276；维生素 $B_{12}$ Vitamin $B_{12}$；注射液:1ml:0.25mg、1ml:0.5mg |
| 叶酸 | 目标表格行：277；叶酸Folic Acid；片剂:0.4mg、5mg |
| 腺苷钴胺 | 目标表格行：278；腺苷钴胺Cobamamide；片剂:0.25mg胶囊:0.5mg |
| 甲钴胺 | 目标表格行：279；甲钴胺Mecobalamin；片剂、胶囊:0.5mg注射液:1ml:0.5mg |
| 人促红素 | 目标表格行：280；人促红素Human Erythropoietin；注射液:2000IU、3000IU、10000IU |
| 罗沙司他 | 目标表格行：281；罗沙司他Roxadustat；胶囊:20mg、50mg |
| 阿司匹林 | 目标表格行：*(77)；阿司匹林Aspirin；肠溶片:25mg、50mg、0.1g、0.3g |
| 氯吡格雷 | 目标表格行：282；氯吡格雷Clopidogrel；片剂:25mg、75mg |
| 吲哚布芬 | 目标表格行：283；吲哚布芬Indobufen；片剂:0.1g、0.2g |
| 替格瑞洛 | 目标表格行：284；替格瑞洛Ticagrelor；片剂:60mg、90mg |

文件 SHA256 `557b84d3a2e630b67e4e04449cd0c27b7c789295bc3d4f28543993f674c2a5a1`；parse `prun_ad2a6d376300b7a2d02d5fa0fa53c134`；projection `drp_d6fc38953c26f9bc09b7cf2603679f10`。每行 source_ref、完整 table display、content_hash 和对应 segment 都在 `original-comparison.json` 的 publication 中；离线重新计算十行 raw text hash 均吻合。

页面实际验证：十个来源卡片全文、来源文件和页码；表格原文按字面展示；刷新后同 publication；临时反馈保存后取消（不冒充医生签字）；导出等于同一已提交 publication.body_markdown。父 Chat 的“资料结果”机械标题不在该导出中，这是现有导出合同，不是发布版本不一致。截图、真实页面历史响应与下载在 `live-v19/original-page-r3`。

## 5. 补读失败与普通连续对话

补读问题明确要求“质子泵抑制剂优化应用专家共识”的三个场景及口服/停药条件。实际首次 Query 返回另一份“质子泵抑制剂审方规则专家共识”的5个单元；**没有删候选制造缺口**。后经正常 Find/Read 得到目标文件65个单元，第1–3页，加最初5个，共70个完整已读单元。目标文件第4页的停药条件未进入本次已读工作集；前面的只读 KB 检查有对应文本，不能据此说解析损坏、资料没有该内容或内容不可达。

候选自己标记应激性溃疡部分未确认；它不是完成三个场景的答案。reviewer 确实收到全70个，authority 60864 B → view 41069 B，输入19611、输出16384，全为 reasoning，无标准 Review，70257 ms。run `agent_run_4b8019ff7d81a85422b21e60488791920dced33a6855f0a0` 于 00:56:44 terminal，错误 `agent_review_output_truncated`；无 finalizer/completion/publication。总220782 ms、15主模型调用。未触发同候选重试，未把候选当普通正文下发。

所以：补读原语能将首次 Query 之外的目标正文送到真实模型，但**本对照的补读任务完成和最终发布没有成立**；另有阅读选择未覆盖所需页和审核推理终结不稳定两层问题。无新信息的相同冻结重试不继续。本批不以加预算、换模型或去掉未引用上下文掩盖。

之后在原十药同一 Chat 问“12×13是多少”：4927 ms、2主模型调用，正式回答156，DB/SSE/history一致。未锁定在资料模式。Skill 接线复用局部回归，没有再次运行课件 Skill。

## 6. 检查、费用计量与失败记录

- 最终当前源码 F：57/57（含 actual compiled Node 投影一致性，不是 mock 当 E-real）。
- 相关普通 Chat/QFO/原生工具/候选引用/完成循环回归：87/87。
- Node 三个相关测试文件：35/35；TypeScript 构建成功，实际服务采用锁定 Node22.19.0/npm10.9.3。未升级依赖。
- 实际 E-real：原十药正式完成；补读对照失败；原会话普通追问完成。不将三者汇成“全部通过”。
- 固定用例证明 Host 不丢全文、不跨段借引用、绑定漂移拒绝及原接口合同；不证明模型一定能生成正确 Review 或临床适用。
- 一次相关回归命令误写两个模块名，22项成功加2项 import error；纠正为实际模块后87通过，保留 `related-native-authorized.log` 与 corrected。没有删断言。
- 页面探针首版误用独占资料选择器（实际普通 Chat 是 composable-evidence）；第二版误认为导出含父级标题。两次探针失败与执行源码保留，第三版按已存在业务合同通过，**没有为探针改页面业务或发布逻辑**。

对话/审核调用：冻结判别4次，真实原生主调用29次（含完成检查），去重标题辅助4次，共37次对话类 HTTP 请求。正常 Query 另使用了既有获准检索链的 `bge-m3`（`https://aiapi.chocwell.com/v1`）embedding；两题回执均记录 `remote_ok`，不是新资格/embedding测试。现有精简工具记录未保存其每次 attempt/usage，不能把37称为全部网络请求，也不能把 embedding 记为0。现有 adapter 每Query最多2尝试，本批未新增重试。

原生主调用 prompt/completion 分别：原题236351/14926，对照388803/40035，追问9718/313。标题去重后638/657。A1/B1 token来自本次现场传输usage记录，audit落表缺失；不能补造账本。未取得可信实际账单/费用，费用不填0、不套其他供应商价格。模型 reasoning 文本从未保存。

复现（工作树根执行；下面本地测试不外发）：

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend:.:scripts \
  NODE_BINARY=/Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin/node \
  NODE_REVIEW_PROJECTOR="$PWD/agent-runtime/dist/runtime/isolated-review-context.js" \
  backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_model_response_observation backend.tests.unit.test_evidence_model_view \
  backend.tests.unit.test_ten_drug_frozen_review_ab backend.tests.unit.test_agent_model_stream \
  backend.tests.unit.test_agent_model_gateway backend.tests.unit.test_document_source_limited_explanation_service -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend:.:scripts backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_agent_composable_qfo_integration backend.tests.unit.test_agent_controlled_excerpt_native_service \
  backend.tests.unit.test_composable_candidate_reference_protocol backend.tests.unit.test_agent_composable_completion_loop -v
```

真实调用命令和冻结输入见 `scripts/ten_drug_answer_closeout.py` 与 live-v19；runner 拒绝覆盖已有请求，**不要把本报告当重跑授权**。固定A/B runner保留不同臂和执行版。仅查看既有页面不发问题即可重新核查来源。

## 7. 当前运行与后续边界

使用原 canonical stop/start 脚本更新本机应用；原数据库服务保持运行，没有清库或迁移。更新前的运行资产备份保留。3000/8000/8091 恢复健康；本批结束保持运行，未自动停服或改变开关。运行源码/编译资产对应关系记录在交付 manifest，不把未提交历史 dist 差异覆盖。

Now：交付原十药真实答案、代码检查点、全部失败与有限证明。**整批状态 PARTIAL / NOT FULLY CLOSED**，不是 READY FOR FIX，也不是全面完成。

Later（需要具体后续判断，不在本批刷重试）：对照中为何未将已知目标第4页送达、以及完整工作集下 reviewer 推理无法终结；先基于本批新记录区分这两层。未授权扩大模型/协议能力实验，不据本批推断医学 D 或官方现行版本。

Not needed：重建检索、医学词典、截断原文、恢复未审正文、提高输出额度、同输入反复刷成功、另做 Agent/消息系统、全历史评估。

若用户需要停用本机应用，工作树内执行 `scripts/dev/stop-local-stack.sh`（不带 --infra，保留数据库）；本批没有执行结束停服。
