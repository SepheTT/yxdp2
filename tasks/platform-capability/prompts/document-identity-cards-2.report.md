# 文档身份卡第 2 段实施报告

工作目录：`yxdp2-wt-doccard2`；分支：`feat/document-identity-cards-2`。
实施基线：`d1b35d6482a61ec7550d62765731d13d377f0f9d`，与现场本地 `origin/main` 相同，包含 #689 / #691。未 fetch、提交、推送、合并、部署或修改线上设置。

## 目标与因果链

本段只实施方案 §5 / Now-4：用药检查只能消费对应产品的确认说明书卡；歧义、未确认、替代、源漂移、缺章和未交付均明确记缺口。完成条件是：精确规则和内部权限分支可复验；相近产品及异剂型补章次数为 0；普通检索仍受原绑定交集约束；逐药选择和实际交付进入宿主报告；相关回归和独立库全量后端零失败。

原路径每次浏览绑定目录，按标题/药名猜产品，再用其他剂型补缺章。两个问题分别是产品错配和 skill 绑定限制；只放宽目录或只修标题都不能关闭它们。现在先冻结确认产品卡，再按卡片锚点取得原文；普通绑定搜索作为另一类资料保留。

## 实现

- 新增 `material_blocks/label_catalog.py`：严格匹配保留原名字、盐型/复方、批准文号、剂型、明确途径类别、规格、厂家/持有人和明确成分限定。仅忽略列明的采购后缀；不根据“集采”推厂家，不用给药剂量当产品规格；陌生括注要求确认。通用名必须完整相同，批准文号不能覆盖矛盾的药名。未声明的别名等价关系不扩大匹配。
- 即使目录只有一张卡，输入厂家/持有人、规格或剂型未明确且没有批准文号或有效本院在用设置补足身份时，也必须产品确认；不会拿目录唯一性当成病历产品身份。多厂家、多规格或卡片产品字段不全时 `needs_product_confirmation`；明确限定不匹配时 `no_exact_product_label`；完整可读目录无药时 `no_drug_label`。目录尚有身份缺口时返回 `label_catalog_identity_incomplete`，不声称全院无库存。未确认、已替代、staged、源漂移、章缺失/不可定位各保留原因。歧义候选有产品字段、card revision/hash、源版本/快照，并标记 `differences=not_compared`，不声称临床差异已核对。
- `drug_label_preferences_v1` 只在明确的宿主本院标识相同、设置指向的卡 revision/hash/源快照都有效，而且规格/剂型等输入不矛盾时用于消歧；病历明确厂家优先于设置。不同本院或陈旧设置不生效。输入未写规格而卡列出多规格时仍需确认。
- `run_record_agent` 在完整用药枚举/材料准备后、逐药读取/分批前冻结 `options_json.label_catalog_scope`。内容是 ACL 可读 ∩ current ∩ confirmed ∩ 本运行用药相关卡、章节锚点、hash 和逐药选择；不冻结正文或完整抽取 provenance。冻结同时记录声明 hash、本院、preferences revision、目录完整性和过渡模式。同一 run 不重建，终态老 run 不补写范围；复用到新 run 时重新冻结。
- 私有 ContextVar purpose 只在 LabelReader 内部解析目录读取范围时短暂设置，没有模型工具参数。gateway 先检查持久 run、actor、skill version/published 或合法 Studio trial，再核验宿主冻结范围及 `medication_kb_lookup=true` 声明。内部 purpose 交集替代这一次读取的 skill binding；ContextVar 随后复位。普通 `search_skill_kb` 的 `kb_scope ∩ 当前可读绑定` 原逻辑保持不变。普通任务和同步启动入口剥除外部注入的 `label_catalog_scope`，external facade denylist 也拒绝它。
- LabelReader 不扫描标题建目录，也没有异剂型补章分支。读取时在原宿主事务中锁住文档卡和 backing file；重新验证 revision/hash、current、confirmed 和源快照；复用 gateway typed identity / `fetch_evidence` 按章锚点取片。核对 chunk hash、原文偏移、page/source unit、projection/parse pair 和严格 chunk_order；坏章整体不交付。发 receipt 前再次检查 ACL。锁等待受现有 1 秒/剩余预算限制。
- 原 `HostReceiptRegistry → fair fit → DeliverySet → validate_report` 链路保留。普通绑定检索的已识别说明书、说明书标题或 section 命中不会重新混入 label 结果；指南/文献结果标 `general_reference`，不能填成说明书命中，也不能抹去说明书缺口。
- medication navigation、材料和批次/lookup 分组保留产品限定字段，不合并不同明确规格/厂家。缺失的新增字段不改变旧导航 entry ID，也不向旧材料包附带空值占用预算。全量曾发现 2 个旧材料预算回归：新增 null 字段挤占 prompt；已只保留有值的新增字段，原始两例保持原断言重跑通过，没有提高预算或削减材料。原投影没有厂家/批准文号的字段继续为空，不从药名、厂家缩写或给药量创造产品信息。
- `label_coverage_summary.product_selections / reason_counts` 记录逐药选择、候选来源/revision、选择理由及**实际送入模型**的章/完整度；批次报告汇总这些字段。中文 `gaps` 保留机器原因码。精确产品完整剂量章没有实际交付时，宿主按既有报告修复相同的字符串/单例列表/嵌套包装及空白语义，把模型的 dose `checked` 降为 `not_checked`；独立 route 等维度可继续。疑似问题仍走原引用校验，不能把选卡命中或完整章交付说成临床剂量正确。

途径边界：卡片没有独立的给药途径主数据字段，当前用确定的口服/注射剂型类别排除相矛盾的产品；不由“注射用”推断该产品允许全部注射途径，也不在 matcher 中做临床途径结论。具体允许途径仍须依据同一产品实际交付原文核对。

## 过渡开关与现有 L7

新增宿主设置键 `system_settings.drug_label_transition_v1`：

```json
{"hospital_id": "与药剂科首选设置一致的明确本院标识", "unconfirmed_preview": false}
```

缺省等价于 `hospital_id=null, unconfirmed_preview=false`；模式始终可见为 `confirmed_only`。本院标识由宿主管理配置提供，不接受模型、run options 或卡片候选自行声明。没有机构标识时不套用任何本院首选；需要该设置消歧时另报 `hospital_identity_missing`。

`unconfirmed_preview=true` 只在报告选择信息中显示可读未确认卡的产品候选，辅助药剂科核对，**不读取候选原文、不发回执、不恢复标题猜测或异产品凑章**。开关状态冻结到 scope、逐药 packet 和报告，重新运行才采用新值。没有新增设置 UI/API；由管理员通过现有 `system_settings_service._write_setting` 管理（其 updated_by/updated_at 记录操作者），本次未设置生产值。

现场只读核验：49 篇全部 `pending`；没有现存 hospital/label 相关设置。本院机构身份也不在既有 encounter context 中。第 3 段确认前，新 L7 的确认说明书交付必然为 0，显示“说明书未确认”；既有绑定一般资料仍可单独返回。旧报告/旧 options 不迁移。本 worktree 未部署，因此这不是对正在运行的 main 服务做了行为切换。

**交 Claude 决策**：本段没有提供“候选卡/旧标题当说明书证据”的临时兼容模式，因为它与已确认的“只用精确对应产品确认卡”冲突。可决定是否打开候选预览，或优先在第 3 段完成 L7 涉及卡片确认。本段 READY 不表示已有生产说明书覆盖；如仍要求旧标题正文兼容，须先明确新的身份/适用性验收条件并取得用户授权，不能把 preview 开关说成已恢复说明书剂量检查。

## 验证证据

未调用真实生成模型，未读 `.env`，没有导出患者原文、说明书正文或仓库副本；生产库只在 repeatable-read / read-only 事务中读取冻结材料和目录，0 写入。脚本、日志、缓存、计数结果在 `.codex-out`；全量测试自身的隔离 Redis/上传临时目录由原测试框架在系统临时目录建立并退出清理，不使用应用 Redis/Qdrant。

1. 聚焦相关回归：197 项，0 failures / 0 errors，23.080 秒，退出码 0（`.codex-out/accept-focused.log`），包含完整 material blocks 回归；原始 2 个材料预算失败用例已单独重放通过（`.codex-out/budget-repro.log`，2 项，0.624 秒）。包含跨页消费、包装/空白修复绕过、单卡不补病历未知身份的回归（不将多轮重复项相加）。其中真实 PostgreSQL 6 项覆盖无绑定读取、普通范围不扩大、scope 一次冻结、ACL 撤销、revision/源 pair/替代漂移、未确认开关、错误 actor/无声明/终态、同院首选；既有身份确认 PG 回归也执行。
2. 合成 Gold：14 例（5 正例、9 阴性），精确产品正例 5/5，错配 0，错误原因 0；另有多规格、陌生修饰词、复方/盐型、无绑定、缺章、跨页、顺序/锚点/hash 异常、ACL、未确认卡和本院设置测试。`.codex-out/synthetic-label-replay.json` 只有计数与原因。
3. 最终固定源码的独立空库全量后端：**12,655 项，12,541 通过，114 skipped，0 failures，0 errors，525.962 秒，退出码 0**。日志 `.codex-out/verify-full-backend.log`；连接日志只出现 `yxdp2_doccard2_verify_20261006_test`，外网尝试日志为空。此前中断运行不作通过证据；完整但暴露 2 个 null 预算回归的那轮已保留在 `.codex-out/final-accept-backend.log`，不能当成通过。

### s1 / s4 / s5 冻结材料重放

复用方案登记的六个 run，直接从各自 `encounter_run_bindings` 和固定 fact generation 读取；没有改老 run，也没有重新解析、重新抽事实或调用模型。输入/terminology/目录 hash 冻结于 `.codex-out/l7-card-replay.json`；同一样本两个 run 的冻结材料 hash 相同，重复运行单独保留。

| 样本（每个保存 run） | 药分类导航条目 | 本段产品分组 | 未分类候选片段（全清单） | 确认卡 / 精确选择 / 原文 read / admitted / actually delivered | 原因 |
| --- | ---: | ---: | ---: | --- | --- |
| s1，两次 | 21 | 20 | 2543 | 0 / 0 / 0 / 0 / 0 | `label_unconfirmed` × 21 |
| s4，两次 | 8 | 7 | 4089 | 0 / 0 / 0 / 0 / 0 | `label_unconfirmed` × 8 |
| s5，两次 | 12 | 12 | 2130 | 0 / 0 / 0 / 0 / 0 | `label_unconfirmed` × 12 |

合计 82 药分类导航条目、78 运行内产品分组、17524 未分类候选片段；后者包含整份病历未能归类的候选跨度，不等于 17524 种药，也不算说明书命中分母。没有删除难项以增加覆盖率。旧 trace 的 78 分组和本段 82 条目是不同统计单位，不混用旧 12.82%/5.13% 作新命中率。

严格基线与本段默认模式都是“确认卡为 0 → 说明书交付为 0”，相近产品回退和旧版交付均为 0。真实错配 0 的原因是没有任何说明书交付；这只证明此次阴性安全收敛，**不证明真实可确定产品 Gold 上 100% 正向命中、真实剂量判断或总体库存覆盖率**。药师 Gold / 正向真实取章和真实模型报告均未执行。没有用合成卡假称 49 篇已确认。

重放命令：

```bash
PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
scripts/replay_document_identity_labels.py \
  --dsn 'postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review' \
  --output .codex-out/l7-card-replay.json
```

脚本设置 `YXDP2_TEST_MODE=1` 防止配置加载 `.env`；生产连接显式给 DSN，事务 read-only。输出只有样本标记、计数/hash/原因和能力限制，没有患者 ID/医嘱值/正文。若未来有正向选卡，脚本把错配标记为 `null`，要求药师 Gold，不伪造 0；当前脚本只做确定性选卡，正向原文读取/fit 必须按下一节另复验。

## Claude 真实复验步骤

1. 先独立读当前 git diff、此分支源码、测试日志及生产只读库存，核对运行服务实际加载代码；不要用 main 服务冒充本 worktree。保持本段只读复验，不修改卡片/设置/DB/运行状态，不改其他分支需求范围。
2. 原样执行上面的六 run 重放，核对哈希、分母、逐药缺口；当目录仍无确认卡，正确结果就是未确认/未交付，不能据此宣布临床检查通过。
3. 在第 3 段获得对应授权后，先逐篇核对原文与卡片；Claude 标注“代核”与存疑项，最终确认由用户/药剂科完成。建立独立药师 Gold，包含完整通用名/盐型、剂型、规格、厂家/持有人、批准文号、card revision/source snapshot 和应读章。不要拿 matcher 输出当 Gold。核实本院标识和首选设置匹配；不存在或无法确定产品的药保留缺口。
4. 在独立测试库建立必要的最小 Gold 夹具（不复制生产库/仓库或导出患者正文），用同一冻结材料验证：无 skill binding 的正确确认卡仍能被宿主读；普通 search 无绑定仍拒绝；不同厂家/规格不合并；缺章不读取其他产品；源漂移/替代/权限撤销不交付。比较 card selection、gateway reads、fair fit admitted、DeliverySet actually delivered 四个层次。positive Gold 产品精确命中必须 100%，错配/异剂型回退/旧版默认交付必须 0；章缺失仍留在精确命中分母，预算导致剂量章未送达必须单列。
5. 如需新的真实 L7 模型报告验收，另获生成模型运行授权，并运行实际加载本补丁的服务；本次禁用真实生成模型的约束不由本报告解除。逐药检查输出中的 selection/reason_counts、card revision、来源版本、delivered_sections/complete；重点检查模型声称剂量“已检查”时是否确有同一精确产品完整剂量章交付。药师核对临床结论，receipt 或 success 状态不能替代这一步。
6. 复跑独立库全量，结束 drop 自建库。下面命令的 DSN 必须保持本地独立 `*_test`；测试 bootstrap 禁用真实模型/外网并跳过 `.env`。不允许连接生产库执行测试。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/yxdp2_doccard2_accept_test \
TEST_ISOLATION_REPORT_DIR="$PWD/.codex-out/claude-accept-isolation" \
PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py'
```

先用维护连接创建该空库，退出测试、关闭连接池后仅 drop 该自建库；勿以 `pharmacy_review` 为测试库。

## 范围与交接

Now 已实现：精确选卡、宿主冻结 scope / 内部 purpose、卡片取章、逐药选择/交付/缺口、保守过渡预览开关、比例合适的回归。

Later：49 篇确认及药师 Gold / 真实正向运行；新版发布替代事务 / 通用默认检索的 Now-5；说明书中更复杂规格单位等价和独立途径主数据，须有实际缺口再讨论。

Not needed：生成模型抽身份、修改全局召回/模型策略、批量绑 skill、新知识库或运行时、第二份正文、泛化资源协议。

`material_blocks/consistency.py` 完全未改；`fix/material-scope-ledger` 的需求范围预筛不在本段。使用现有 `prepare_checks` 调用，尚无已观察到的文字冲突；后续合并请复验新分组/未交付 dose gate 与预筛作用范围，不在此处提前修另一个分支。未修改/发布任何 skill 资产或版本配置。

本任务创建的 4 个独立测试库已全部 drop，并用 `pg_database` 核验剩余 0；没有 drop 生产库。记录 `.codex-out/test-database-cleanup.json`。最终源码/测试 hash 见 `.codex-out/frozen-source-hashes.json`，结束核对漂移 0；`git diff --check` 通过，`consistency.py` diff 为空。

状态：本段实现与离线/阴性真实材料验证 READY；真实正向 Gold 和模型报告留给授权后的第 3 段复验。

READY
