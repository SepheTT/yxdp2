# PACK-PR2a 交付报告

**PARTIAL。代码接入及聚焦测试已完成；真实 s1/s4 尚未运行，不能签范围准确性或性能 READY。**

工作区：`yxdp2-wt-scope2a`；分支：`feat/per-object-scope-first-2a`；实现起点及当时 `origin/main`：`3b0a5e2dc8e186abe98e8f35dc06528292c46a20`。未 commit、push、发布版本或重启 8000/3000。未调用真实模型；未改模型、证据门、阅读门、max_steps、S/O/C/T 公式。

## 完成范围

`object_scope` 与 PACK-PR1 合同放在同一 owner：固定 `scope_first/v1`、逐字用户范围、原稿 locator/hash、全部 check_ids、`object_original_rows`。保存 DTO、白名单、normalizer、发布校验、版本指纹和运行内部冻结贯通；外部 options 不能注入内部冻结。只有明确声明的现有逐对象版本启用；无声明保留旧路径。

新增 `per_object_scope_service`，接在对象目录冻结之后、旧 fanout 派发之前。按冻结顺序装完整对象行，单批估算不超过 8000 token 和冻结 S；输出容量不足的对象继续检查。请求仅含用户范围、对象原文及必要原文列头、一个提交 schema；不携带检查内容、病历整页、KB、旧答案。定位缺失、截断、OCR 或结构不可靠保留 uncertain。

宿主核 ID 覆盖/重复/未知、逐字条款、对象自身本批原文及 actually_sent；排除逐项通过原 evidence floor/scope policy。额外要求参考原文的检查不能用范围批次绕过。无效局部结果变 uncertain，最多一次同输入、短错误码的格式纠正；in_scope/uncertain 进入原 child 路径。

范围台账复用 `workflow_v2_iteration_items`，新增 profile/node 和现有 CAS，不增表或服务；运行前冻结输入，响应先保存，终态按 attempt 提交。公共 seal 绑定输入、attempt、决定、宿主展开与交付快照；恢复验签并重新授权，不能把曾经 uncertain 的对象升级成排除。成功批次及未知调用结果不会恢复重调。

排除对象由宿主展开所有检查项，`origin=host_scope`，零空 child；父报告同时接受宿主展开和真实封存 child。完整分母保留，模型逐项提交不包含宿主展开。范围调用经原传输入口进入同一父累计池和父截止时间；材料读取使用活动预算/取消上下文。trial proof 对仅范围父报告核真实父 HTTP 审计、准确模型/任务/批次和成功请求，不能靠 mock 或空 child 通过。

报告首页及 XLSX 增加范围外对象清单：对象序号/名称、原文引用与定位、逐字范围条款、理由、覆盖检查项。区分范围已核对、检查已执行、真实审计调用；全排除显示“本技能无范围内对象”。这仍是待药师核对的范围结果，不是合理结论。

## 未发布测试资料

- 技能：`2b37e769-dfcf-42e3-8e2c-32dddb510e1c`。
- 原版本：`3fb15a5f-9f71-476d-99f1-bbf9e3b195c2`，保持未发布、原内容未变。
- 新草稿：`b4407a2e-1636-4a59-b1a9-a47032c681d7`，未发布，标签含“测试资料 Claude 代确认”。通过现有 `create_skill_version` owner 新建，未初始化生产 schema、未写 bundle。
- 范围逐字摘自原稿：**针对本次住院就诊，逐台手术、逐种围手术期抗菌药物核对以下6项：** 原稿有明确范围，无需补写医学条件或阈值。
- 声明覆盖现有四项：selection、duration、first_dose_timing、pediatric_dose；不改原稿六项与现有合同四项的既有映射。
- 去掉新声明后，新草稿执行指纹与原版本一致；重新查询两版本均 `is_published=0`。证据：[draft.json](scope2a-evidence/draft.json)。

已按原基线封存对象原文人工标记 s1 21 个 outside；s4 对象 2/7 为 must_continue、3 为 uncertain，其余 5 个 outside。没有用模型答案作评分参照。只保存标签、对象序号及 hash：[manual-reference.json](scope2a-evidence/manual-reference.json)。**它尚未与本次新运行冻结对象核对，不算完成启用前人工验收。**

## 验证记录

最终冻结实现的聚焦套件执行 **175 项，全部通过**（58.159 秒）：范围合同/服务/fanout PG、PR1、旧 fanout、引用归属、交付窗、公共封存、冻结预算，另复验原先环境受影响的事实存储及 QA 流。包括不同范围只换声明、84/32 宿主计数、全排除零 child、必检对象混入范围外、一次格式纠正、恢复不重调、旧版本结果断言、篡改封存拒绝、父真实审计合同与未知用量，以及真实质量字典/可靠列头/整页 fallback 的形状校验。日志：[final-focused-tests.log](scope2a-evidence/final-focused-tests.log)；实现 hash：[implementation-sha256.json](scope2a-evidence/implementation-sha256.json)。

前端 `tsc --noEmit --incremental false` 通过；CheckItemsReport 和 PatientRecordReport.items 相关 DOM 脚本通过。证据：[tsc.log](scope2a-evidence/tsc.log)、[dom.log](scope2a-evidence/dom.log)、[related-dom.log](scope2a-evidence/related-dom.log)。`git diff --check` 通过。

最终平台验收 **2472 项通过，0 失败、0 错误、0 跳过**（603.834 秒），测试库已删除。[platform-tests.log](scope2a-evidence/platform-tests.log)、[platform-runner.log](scope2a-evidence/platform-runner.log)。

`test-all` 返回 0：backend unittest 调度 **14637 项**（1108.623 秒），实际执行 **14523 项**，**114 项跳过**，无失败/错误；HMAC proxy **3 项通过**。跳过来自仓库原有 opt-in 集成、私有真实资料未交付、已退役路径、沙箱无 `ps lstart`、未指定 Node projector 等条件；不是平台验收零跳过的替代证据，本 PR 三个新模块没有跳过。日志：[all-tests.log](scope2a-evidence/all-tests.log)、[all-runner.log](scope2a-evidence/all-runner.log)。

manifest 仅在末尾追加本 PR 三个模块。包装脚本在启动前读 `pg_stat_activity`，达到 45 时每分钟重查；用进程锁防止重叠，每套创建独立 `*_test` 数据库，finally 删除；合成资料用独立临时目录。最终三轮启动前分别为 31、31、39，未触发等待；最后查询没有残留 `scope2a_*_test` 库。实现 hash 与 HEAD 无漂移。记录脚本：[run_offline.py](scope2a-evidence/run_offline.py)。

首轮继承生产环境导致文档 IR 写入禁止目录，QA 流也受生产开关影响；隔离测试启动环境后，同一相关套件复验通过。保留首轮失败记录，不作通过证据。平台另完整执行 2470 项，0 错误、0 跳过，唯一失败是当前工作区缺 `ajv` 依赖，已接现有依赖供离线消费者测试使用；不启动 agent-runtime 服务。补齐质量字典与可靠列头适配后，已重新冻结实现并运行最终套件。

## 真实验收与基线

改造原 rerun 请求方式的 [rerun.py](scope2a-evidence/rerun.py) 指向 8015 和上述新草稿。含患者原文的 JSON/流/XLSX 只允许写 `~/.yxdp2/record-scope2a-20261010`；公开汇总仅样本标签、对象序号和计数。脚本在登录/运行提交前检查目录权限和当前人工冻结参照，禁止已有请求自动重放，墙钟包含保存与原 XLSX owner 的导出。该脚本目前只执行过权限预检查，真实路径未执行。

私有目录预检查得到 **PermissionError**。本会话写权限仅工作区和临时目录，且不能申请提升；未将患者原文移至工作区或临时目录。因而未启动 8015 后端、未提交 s1/s4、没有新增真实模型审计或性能结果。[real-preflight.log](scope2a-evidence/real-preflight.log) 记录调用前停止。

以下从两份既有基线证据实时读取，墙钟和 backend execution duration 分开：

| 样本/基线 | HTTP 审计次数 | 实际输入 token | 客户端墙钟秒 | 后端执行秒 |
|---|---:|---:|---:|---:|
| s1 / 20261010 | 115 | 2,622,106 | 477.587 | 476.408 |
| s4 / 20261010 | 42 | 1,043,451 | 174.055 | 173.803 |
| s4 / 20261010b | 44 | 1,083,786 | 196.982 | 未在本报告复算 |
| s1 / 本 PR | 未运行 | 未取得 | 未取得 | 未取得 |
| s4 / 本 PR | 未运行 | 未取得 | 未取得 | 未取得 |

第二次基线没有 s1，不能补造。s1 的 1 次范围调用、0 child、≤15000 输入、≤60 秒，及 s4 对象 2/7 不误排、3 未确认前继续，**全部尚待实测**；人工旧参照不能代替这组验收。s4 既有取材/漏报问题也未因本 PR 自动解决。

## Now / Later / Not needed

| Now | Later | Not needed |
|---|---|---|
| 离线结果已完成；获得指定私有目录写能力后，核本次冻结原文参照、隔离 8015 及必要 agent_runtime schema，再各跑一次 s1/s4 | PACK-PR2b 接小包执行器，另行授权 | PR3–PR6、医学字典/药名白名单、技能专用判定、置信阈值、模型/门禁/max_steps/额度公式调整、手机适配 |

结论：当前不能整体 READY；代码离线结果和真实验收边界分别记录，未完成部分不以性能预测或测试 double 代签。
