# 🚨 问题诊断记录

## ~~问题 1：SSE Streaming 模式下数据不落库~~ ✅ 已解决

### 误诊经过

花了大量时间排查 **SQLite** 写库问题（WAL 0 bytes、commit 缺失等），但实际上服务器用的是 **PostgreSQL**。

```
# .env 配置（被忽略了）
PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review
RETRIEVAL_STACK=pg_qdrant
```

`database.py` 中 `_is_pg()` 根据 `PG_DSN` 环境变量判断，当 `.env` 配了 PG_DSN 时走 PG 路径（本身就有 commit）。所有新 run 的数据**一直在正常写入 PostgreSQL**。

### 遗留改动

| 文件 | 改动 | 状态 |
|------|------|------|
| `database.py` SQLite 路径加了 `else: conn.commit()` + 调试日志 | 对 PG 无影响，调试日志可清理 | ⚠️ 待清理 |

---

## 问题 2：LLM 输出质量 —— insufficient_info 占比过高

### 症状

最新 run（`63f35ea9`，38 条 findings）的分布：

| finding_type | 数量 | 占比 |
|---|---|---|
| insufficient_info | **27** | **71%** |
| compliant | 6 | 16% |
| compliant_incomplete | 4 | 10% |
| potentially_inappropriate | **1** | **3%** |

> 药师期望的报告应以「不合理 + 需补全」为主，28 条 insufficient_info 不具备临床可操作性。

### 好的方面（对比改造前）

- ✅ reasoning 从模板句变为真实临床分析
- ✅ recommendation 从"请立即复核…对应适应证…禁忌证…替代方案"变为具体建议（如"补充 NIHSS 评分"）
- ✅ target_medication 大部分 finding 都有填写
- ✅ finding_type 使用新标签体系

### 可能的原因

1. **病历本身信息缺失** — 该病历确实缺 NIHSS、心电图、凝血、血脂、发病时间等关键数据，`insufficient_info` 部分是合理的
2. **LLM 过度保守** — 同一事实在不同 batch 中给出不同判断（如 #22 PPI 缺失判了 `potentially_inappropriate`，但 #32 "高危抗栓应同步 PPI" 判了 `insufficient_info`）
3. **info_check 类规则占比过大** — 50 条 skill_rules 中大量是"检查某项指标是否存在"的 info_check 规则，病历缺该指标时必然产出 insufficient_info
4. **gating 没有过滤掉不相关规则** — 即便病历中完全没有某项数据，规则仍然触发并产出 finding

### 建议方向

- 调整 skill_rules：减少纯 info_check 规则，合并同类检查项
- 调整 prompt：引导 LLM 在证据部分充足时优先给出判定，而非因缺少边缘信息就降级
- 调整 gating：病历完全缺失某类数据时直接跳过对应检查规则，不产出 finding
