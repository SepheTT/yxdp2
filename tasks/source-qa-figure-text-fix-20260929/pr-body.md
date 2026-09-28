## 根因与最小修复

修复 #577 的真实 IR 身份字段错配：Document IR 由 canonical_ingest_service 写入 `source_id`，figure_text_binding 却读取 `source_document_id`；合成 fixture 额外补该字段掩盖缺陷。现在资格判断及 receipt.document_id 仅使用 `source_id`，不增加双字段兼容。图连线审核、旧请求隔离及安全边界不变。

新增 fixture 原样摘取真实图 1、35 个节点/连线及顶层身份；真实节点绑定/投影正例与错误别名负例修复前均失败，修复后通过。逐项核查 #577 及收尾新增 IR/figure/node 读取，没有发现第二处必需字段错配；text_status 是允许缺省的拒绝标记。

## 真实线上只读空跑（已执行）

目标 a3364a73… / active parse prun_bac3e661…，从线上读取完整真实 IR，临时进程内载入修复函数并调用 build_document_retrieval_projection_v3。只读事务、禁止 HTTP、禁写 pycache，无部署/持久化/embedding。

- 795 → 833 chunk，其中 **38 条 figure_node_text**。
- 图 dfigure_83216a18f2d0554d46e038a0 的目标节点 fnode_f7001d677a413a4b38716800 产出完整文字，含缺血性脑卒中史、糖尿病、高血压、超高危。
- 其余 795 条 chunk ID、证据/检索文字、hash、source_ref 一致；671 条顺序号及 2 条父级分组元数据改变，详见报告。
- active 旧投影和失败 staged 投影均未修改。

## 实际离线回归

- 定向 18/18；全部 Source QA 141 执行、140 通过、1 既有 skip（包含于下面主回归）。
- 主 51 模块：620 执行、616 通过、1 failure、2 errors、1 skip。
- 额外 15 消费模块：404 执行、403 通过、1 既有 failure。
- 合计 1024 执行、1019 通过、4 既有失败/错误、1 既有 skip；与 #577 失败测试名单精确相同，**新增失败 0**。无 .env，仅本机测试库，无真实模型调用。

报告与原始结果：tasks/source-qa-figure-text-fix-20260929/report.md。

**仅请求评审，不合并、不部署。后续上线与投影重建需另行授权。READY FOR REVIEW。**
