# Content Release V1 支持矩阵（Phase -1）

状态：**PROPOSED / NOT IMPLEMENTED**。本表冻结“V1 可以实现什么”，不是宣称当前系统已经具备端到端内容发布能力。

图例：`PASS` 表示当前 owner 或隔离 PoC 已证明；`BUILD` 表示接口边界已证明、仍需按计划接线；`UNSUPPORTED` 表示 V1 导出必须 fail closed。

| family | serializer | importer / lifecycle | runtime resolver | evidence validator | audit / provenance | positive / negative proof | V1 决定 |
|---|---|---|---|---|---|---|---|
| `clinical_method_bundle` + `clinical_case`（`chart_qc_0603`） | PASS：现有 portable v2 exporter；固定时间导出 20 文件、hash 可复验 | BUILD：复用现有 portable materializer，但由新 content deployment 暂存/启用，不调用 legacy 立即激活语义 | PASS：`clinical_case` 当前 ready，运行依赖在 package dependency report 中明确 | PASS：病例质控运行时继续使用现有 evidence binding/guardrail；不得改成通用文本引用校验 | PASS：exact Skill/Version、snapshot digest、package hash、clinical signoff 均可携带 | PASS：portable/export/import/round-trip 单测；缺文件、hash 错、schema 错负测 | `NOW` |
| `general_workflow_v2`（`简洁回答生成器`） | PASS（PoC）：canonical definition + frozen dependency + proof provenance 可确定性投影 | BUILD：目标必须创建 staged Version、显式 owner 映射、本地 `studio_eval`、正常 publish；legacy import activation 继续拒绝 V2 | PASS（PoC）：validator resolver 注入能 freeze exact staged child；production scope gate 必须拒绝 staged child | PASS：当前 publish gate 会重算 definition/dependency/input hash 与 model snapshot；源 proof 不能替代目标 proof | PASS：source proof 只作 provenance；target receipt 固定本地 proof run、owner、model route identity | PASS：隔离 staged child 正/负例；当前真实候选 publish gate 只读复核通过；生产接线仍未实现 | `NOW`, conditional on Phase 4 wiring |
| uploaded KB source document | PASS：现有 Skill asset exporter 已能序列化绑定文档；Phase -1 已对源 PDF 重算 SHA | BUILD：作为顶层 asset 复用 file registration + canonical ingest；不导入 source chunks/vector | PASS：目标端 parse/index owner 已存在 | PASS：`ready + index success + searchable` 后运行 retrieval probe；不足依据继续 fail safe | PASS：固定 doc key、source file SHA、parse/index receipt；不继承源 parse run 为目标事实 | PASS：现有 asset export/import 单测；目标重建与 retrieval probe 待正式实现 | `NOW` |
| distilled knowledge current version | PASS（PoC）：15 个 approved/non-stale item 稳定排序，两次 hash 相同 | BUILD：当前无 standalone portable-knowledge importer；需导入为新目标 collection/version，再投影 KB | PASS：current version、collection identity、projected KB owner 均已定位 | PASS：只接受 coverage complete、0 structure blocker、0 unsupported table；目标仍需 retrieval probe | PASS：version、manifest、source SHA、coverage/table/content/merge hash 可携带 | PASS：确定性投影 PoC；缺签署/非 current/非 approved/stale 必须拒绝 | `NOW`, after user approval/signoff decision |
| standalone Rule Collection | UNSUPPORTED | UNSUPPORTED | 未进入 pilot | 未进入 pilot | 未进入 pilot | 未进入 pilot | `FAIL CLOSED` |
| data table | UNSUPPORTED | UNSUPPORTED | 未进入 pilot | 未进入 pilot | 未进入 pilot | 未进入 pilot | `FAIL CLOSED` |
| Workflow V1 | UNSUPPORTED | UNSUPPORTED | 非最新目标 | 非最新目标 | 非最新目标 | 非最新目标 | `FAIL CLOSED` |
| `deep_agent`, `skill_md`, `agent_skill_bundle`, script bundle | UNSUPPORTED | UNSUPPORTED | 未冻结执行/沙箱/脚本政策 | runtime-specific，未评估 | 未评估 | 未评估 | `FAIL CLOSED` |
| external connection / credential | 不得序列化实例 ID、URL、账号、密钥 | 只创建逻辑 requirement，院内人工映射 | 目标 resolver 只接受院内配置 | 按 operation contract/effect 复核 | receipt 只保存安全 identity/revision | selected pilot 没有 external operation | `NOT AN ASSET` |

## 关键边界

1. 四个候选是四个顶层资产，不伪造依赖关系；`chart_qc_0603` 的 exact package 没有 required KB，所选两份知识只是为了覆盖知识迁移 family。
2. Workflow V2 不是“禁止迁移”。禁止的是把源端 proof 当成院内 proof，或由 legacy importer 直接激活。
3. `BUILD` 仅授权实现计划内接线，不允许把其他 family 顺带泛化。
4. 任一 `NOW` row 在实现后若有一格测试不通过，exporter 必须返回 `unsupported_asset_family`，不得降级成 warning。

## 当前不一致与处理

- Product Registry 的通用 `chart_qc_case_review` 能力描述为需要 KB/rule；本次闭包以 exact `chart_qc_0603` package 为准：规则在 bundle 内，`kb_dependencies.dependencies=[]`。
- distilled version 已是 `current` 且 15 项均 approved，但 collection 仍为 `in_review`、未签署。用户确认前不把它称为正式资产；目标协议必须冻结是否要求 collection signoff。
- 当前 document-distillation worker 与 main commit 不一致。它不影响既有 current version 的只读库存，但禁止把新运行结果记为健康验收。

结论：**支持矩阵可作为 V1 最小实现范围；当前产品仍 NOT READY。**
