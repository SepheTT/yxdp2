# Content Release V1 威胁模型

状态：**待用户接受**。SHA-256 证明内容未变化，不证明发布者是谁。

## 保护目标

- 只有人工批准的 exact Skill/Workflow/KB Version 进入包。
- 移动介质、浏览器上传、暂存、索引和启用过程中，payload 不被替换或扩张。
- 院内凭证、连接、用户、病例、运行历史和自建内容不被导出、覆盖或泄露。
- 未通过目标端 evidence/proof/smoke 的资产不能进入 production resolver。
- 恢复后 receipt chain 只能回到同医院历史已验证状态，不能任意 rebaseline。

## Now：必须实现的控制

| 威胁 | 必须控制 | 失败语义 |
|---|---|---|
| 误选测试资产 | 只允许 exact asset key + exact Version；显示完整闭包并二次确认 | export blocked |
| 包在移动介质上被替换 | ZIP 外独立 SHA-256；测试端生成、院内端在解包前人工核对并留名 | upload blocked |
| SHA 文件与 ZIP 同时被替换 | 明确 chain-of-custody；若医院要求发布者密码学身份，则签名立即进入 Now | deployment blocked until policy accepted |
| ZIP Slip / absolute path / `..` / 反斜杠绕过 | canonical POSIX path、NFC、大小写冲突检查、目标根目录约束 | upload blocked |
| symlink/hardlink/device/FIFO | ZIP entry type allowlist 只接受 regular file/directories；任何 link/device 拒绝 | upload blocked |
| ZIP bomb / 小包大解压 | 上传流字节上限、entry 数、单文件、总解包量、压缩比、磁盘预留均在写盘前检查 | upload blocked |
| duplicate entry / manifest 漏列 | path 唯一；root manifest 固定全集；checksums 覆盖除自身外所有 required 文件 | upload blocked |
| 可执行 bundle | V1 family/file allowlist；不执行包内脚本，script/deep-agent family fail closed | unsupported asset family |
| secret/站点配置泄露 | exporter allowlist；external 只携带逻辑 operation/contract/effect，不携带 ID、URL、账号、key | export blocked |
| 源 proof 冒充目标 proof | Workflow V2 在目标重新 map/freeze/full `studio_eval`/publish | activation blocked |
| staged 资产被 production 检索/调用 | deployment-scoped resolver；维护窗口；production resolver 仅见 current/active | deployment blocked or restore required |
| KB 索引污染或不完整 | 不搬 chunks/vectors；目标重建；required KB ready + deterministic retrieval probe | activation blocked |
| managed/unmanaged collision | fresh baseline unmanaged collision fail closed；increment 只更新已登记 managed asset | preflight blocked |
| 删除共享依赖 | desired-state DAG + live inbound reference scan；只 archive/disable，不物理删除 | activation blocked |
| rollback receipt 伪造/重放 | target environment、current chain head、historical release/hash、handoff/backup/restore evidence hash 全部核对 | receipt rejected |
| 操作者越权 | export/import/test/publish/restore reconcile 分权；actor 和审批记录进入 audit/receipt | action denied |
| 恶意或感染移动介质 | 介质登记、只承载 release+sha/receipt、院内离线恶意软件扫描、使用后封存或擦除 | media rejected |

## 发布者身份的两种策略

### V1 最简策略：人工双端 SHA 核对

适用条件：院方安全制度允许；测试端导出人与院内导入人分别记录姓名/时间/介质编号，院内在上传前独立核对 ZIP SHA，receipt 带入核对事实。

边界：这防止非授权修改被忽略，但不能在介质与 SHA 同时被替换时密码学证明发布者身份。

### 强身份策略：数字签名

若任何目标医院要求密码学发布者身份、不可抵赖或机构证书链，则签名不是 Later，而是 V1 Now。最小实现只签 root manifest/archive hash，院内预置受信公钥；不建立在线 PKI 服务。

## 明确不做

- 不加密公开指南来冒充访问控制；敏感资料是否允许出测试环境由资产审批决定。
- 不把医院 secret、connection 实例、PHI 病例放进内容包。
- 不允许“管理员点继续”绕过 checksum、build/schema、proof、索引或引用 blocker。
- 不在 backend 内执行 `restore.sh`。

## 待用户接受

1. 是否接受“人工双端 SHA + chain-of-custody”作为首个 pilot 的发布者身份控制。
2. 若不接受，数字签名立即进入 Now，并在 Phase 0 先冻结签名算法、公钥分发和吊销边界。
3. 确认所选两份用户知识资产可以作为正式 pilot 内容带入院内。
