PARTIAL

C1/C2 与 dist 已完成，离线测试、平台验收和 test-all 已完成；Git 分支快进受权限限制。已验收内容基线为 `598dba306`（含 #838/#839/#840/#841）；测试期间 main 推进至 `a4a89f238`（#842/#843），该新基线尚未复验。分支 `feat/deep-retrieval-generator-projection`。

宿主核对记录占据过多生成器输入。C1 只在 Node 最终生成器请求投影删除 `source_coverage.sources`、可用性重建键、单元版本与识别 scope；识别问题/状态、全文、表格、阅读组、refs、控制字段、预算及缺证边界保留。旧轮次复用既有原结果 hash 回执折叠。Python 权威全文和回执不删改。

C2 仅在活动 QFO 子任务向模型提供 `document_source_quote`。初始普通/复合对话保留工具；父 continue 按原目录与 Host `allowed_tools` 恢复。独立 Review、父判断绕过新增精简；Review 从原载体隔离后的完整请求字节与 hash 一致。

沿用冻结表示版本，新运行使用 v3；v1/v2 保留原语义。测量与发送复用同一投影函数；在相同时间戳模板下核对完整序列化字节/hash，保留既有 13 位时间戳测量模板机制。

| 本次验证 | 结果 |
|---|---|
| Node 专项 / Python 专项 | 58 / 12 项通过 |
| 完整 agent-runtime（串行） | 285 项通过，零跳过 |
| 平台验收（最终单独运行） | 2144 项通过，零失败/错误/跳过 |
| test-all | 后端执行 14460 项，零失败/错误、112 跳过；HMAC 3 项通过 |

4 份真实 capture 已替换问题、正文、标题和身份值，另有合成 Python v3 Review 载体。通过原文字节、表格/阅读组、引用枚举、控制/失败字段、Review hash、测量=发送及工具恢复检查。

32 个既有生成器请求的离线估算：序列化输入中位 124638 → 84098 字节，逐样本减幅中位 36.2%；按 UTF-8 bytes/4 向上取整的合计输入 token 估算 1010746 → 672975。不是供应商 usage 或全运行统计；未调用真实模型，输出 token 未实测，输出上限不变。12 题质量/耗时复测按约定由 Claude 合并后执行，不作为本次门槛。

已保留失败尝试：Node 首轮连接串格式不兼容、默认并发触发 PostgreSQL 锁共享内存不足；平台首轮缺少 tsx，第二轮唯一耗时断言 5.11s > 4s（排名通过），该断言随后在 test-all 通过。已修正测试启动参数、只读复用已有依赖并串行验证；未调整生产数据库配置或测试门槛。各套件启动前检查连接数，≥50 时按一分钟等待。3 个本次临时测试库均已删除并核对不存在。

Git 快进被文件权限拒绝（`ORIG_HEAD.lock: Operation not permitted`），HEAD 仍为 `61f42ae05`。已同步并核对上游 52 个文件内容，保留 #840 修复，manifest 仅在末尾追加 PR2。未暂存、commit、push、SSH 或重启服务。前期文档读取误输出示例连接串，后续读取与测试日志已过滤敏感行，未读取实际凭据文件。

[验收与清库汇总](deep-retrieval-pr2-projection.evidence/verification-summary.json) · [证据、源码/dist hash](deep-retrieval-pr2-projection.evidence/source-hashes.json) · [相对内容基线的增量补丁](deep-retrieval-pr2-projection.evidence/incremental.patch)（已验证可干净应用）· [输入估算](deep-retrieval-pr2-projection.evidence/input-size-estimate.json) · [test-all 跳过原因](deep-retrieval-pr2-projection.evidence/test-all-skips.json)
