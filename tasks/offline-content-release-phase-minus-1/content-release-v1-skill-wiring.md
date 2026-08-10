# Skill Creation Protocol：实时能力、库存与接线结果

状态：**接线方案待确认；未修改生产代码。**

## 1. Intake

唯一目标：把人工批准的 exact Skill、Workflow 和知识资产打成可校验的完整快照，在无外网院内部署，并用同一协议继续发布后续完整 desired state；不兼容任何历史测试内容。

完成条件仍以开发计划为准：fresh baseline、receipt-based increment、目标端 KB 重建、Workflow V2 本地 proof、业务 smoke、host restore/re-anchor 全链均有机器证据。

## 2. 实时平台能力查询

已查询当前 main 的真实 owner，而非只读文档断言：

- `/api/v1/features`：`general_workflow_v2`、`product_registry_v1`、`model_registry_enabled` 均开启，startup/runtime checks 通过。
- `/api/v1/skill-platform/products`：11 个 product，6 个当前 available；`chart_qc_case_review` 为 supported。
- PostgreSQL：2992 个 Skill、3050 个 Version，明显包含大量测试污染，不能按 `published` 自动视为正式。
- Model Registry：3 个 enabled model；没有 MiniMax/M2.7 或 MiniMax provider 命名行。
- 现有 portable exporter/importer、Workflow V2 validator/publish proof、KB canonical ingest、document current-version lifecycle 均定位到当前实现与单测。
- canonical stack 可读；document-distillation worker commit 与 main 不一致，因此不发起新的 distillation run。

## 3. 主运行时与资产库存决定

首个 pilot 建议只覆盖四个顶层资产：

1. `chart_qc_0603` exact published Version，代表临床 method bundle。
2. `简洁回答生成器` exact Workflow V2 Version，代表最新 workflow。
3. 一份 ready 的真实 uploaded PDF，代表源文档重建索引。
4. 一份 current distilled document Version，代表系统形成知识的确定性投影。

它们彼此没有伪造依赖；Skill/Workflow 的真实 required closure 另行自动补齐。Rule Collection、data table、deep-agent/script family 不进入 V1 pilot。

## 4. 最小接线方案

### 源端

- 新 content release service 只做 orchestration：选择 exact versions → 调 family serializer → 计算完整 desired-state manifest/checksums → 流式下载 ZIP 和外部 SHA。
- 临床 Skill 复用现有 portable exporter。
- uploaded KB 复用现有文件/hash 元数据投影，但提升为顶层 asset。
- distilled KB 新增一个窄的 deterministic serializer：只投影 current Version 的 approved/non-stale items 和 provenance，不复制 runtime index。
- Workflow V2 导出 canonical definition/frozen dependency identities/source proof provenance；source proof 永不授予目标 publish。

### 目标端

- 新 content deployment header + 两张窄表负责逐项状态和 managed ownership。
- 上传先做 archive/path/type/size/checksum/build/schema preflight，再 materialize 到 deployment staging scope。
- KB 通过现有 canonical ingest owner 重建，完成 ready/probe 后才能继续。
- Workflow V2 通过 deployment-scoped resolver 做本地 `studio_eval`，再走正常 publish gate。
- activation 在维护窗口内切 current pointers；post-activation smoke 生成 activated receipt。
- degraded 时只生成 handoff；宿主机运维执行现有 restore，重启后上传证据并生成 restored receipt。

### UI

沿用已确认的一个页面五步，不再增加第二套向导：上传 → 自动检查 → 安装/索引 → 本地配置/测试 → 启用/smoke/receipt。恢复对账只作为第五步异常面板。

## 5. Gap 与 fail-closed

| gap | 当前结论 |
|---|---|
| 浏览器上传/下载 content ZIP | 缺失，按计划实现流式协议 |
| 顶层 Workflow V2 serializer/importer | 逻辑 PoC 通过，生产接线缺失 |
| standalone distilled knowledge serializer/importer | deterministic projection PoC 通过，生产实现缺失 |
| deployment-scoped staged resolver | validator injection 可行，executor/production 接线缺失 |
| content deployment persistence/receipt | 两表 PoC 通过，生产 migration/API 缺失 |
| host restore machine-readable result | 当前脚本缺失，只补结果文件，不建恢复服务 |
| real RPO/RTO/maintenance thresholds | 没有 dedicated validation deployment，禁止猜数值 |
| publisher cryptographic identity | 用户尚未选择人工双 SHA 或数字签名 |
| non-pilot family | `unsupported_asset_family` |

## 6. Now / Later / Not needed

`Now`：四类 pilot、完整快照、exact build/schema、上传安全、暂存/索引/proof、activation/smoke/receipt、host restore evidence/re-anchor、五步 UI。

`Later`：更多 family、多医院签名策略扩展、并行安装优化、GC、跨版本转换。

`Not needed`：复制整库、delta ZIP 链、包内安装脚本、新 daemon、backend 执行 restore、迁移历史测试内容。

## 7. 用户确认门

进入 Phase 0 前必须确认：

1. 四个 exact top-level pilot 资产是否就是首个真实 release；尤其两份用户知识是否正式批准。
2. distilled collection 当前 `in_review`/未签署：是否要求先完成 collection signoff，还是用户本次明确批准即可成为 release approval。
3. 首个 pilot 是否接受人工双端 SHA + chain-of-custody；若医院要求密码学身份，数字签名进入 Now。
4. 提供或授权创建一套可销毁的 hospital-like 验证环境，用于真实 backup/restore/RTO 演练。

在这四项确认及真实恢复证据完成前，状态为 **NOT READY**。
