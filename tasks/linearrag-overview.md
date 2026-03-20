# LinearRAG 三图检索系统说明

> 创建时间：2026-03-20

---

## 一句话解释

LinearRAG 是系统的"精准检索增强层"——当用户查询涉及具体的药物/疾病关系时，它通过医学实体图谱找到最相关的证据段落，比纯关键词和纯向量检索更准。

---

## 它解决什么问题

普通 RAG 检索有两个固有弱点：

| 问题 | 例子 | BM25/向量检索的表现 |
|------|------|-------------------|
| **实体歧义** | 搜"阿司匹林和氯吡格雷的相互作用" | BM25 按关键词匹配，可能返回只提到阿司匹林但不涉及交互作用的段落 |
| **关系理解** | 搜"肝功能不全时阿托伐他汀的剂量调整" | 向量检索理解语义相似度，但可能返回"阿托伐他汀的一般用法"而非"肝功能不全的剂量" |
| **别名不统一** | 指南里写"波立维"，用户搜"氯吡格雷" | BM25 完全匹配不到，向量检索可能模糊匹配到 |

LinearRAG 通过实体图谱解决这些问题。

---

## 工作原理（两阶段）

```
用户查询："肝功能不全患者使用阿托伐他汀需要调整剂量吗"
                    ↓
        ┌─ Stage 1：实体激活 ─┐
        │                      │
        │  NER 提取实体：       │
        │  • 阿托伐他汀 (DRUG)  │
        │  • 肝功能不全 (DISEASE)│
        │                      │
        │  精确匹配图谱实体     │
        │  → 激活分数 1.0       │
        │                      │
        │  共现传播（4轮）：     │
        │  与这两个实体在同一句子│
        │  出现的其他实体也被激活│
        │  （如"转氨酶"、"肌病"）│
        │  → 衰减分数 0.6/轮    │
        └──────────┬───────────┘
                   ↓
        ┌─ Stage 2：段落检索 ─┐
        │                      │
        │  通过 Contain 边：    │
        │  激活的实体 → 包含它们│
        │  的文档块             │
        │                      │
        │  聚合分数 = Σ(实体激活│
        │  分数 × 边权重)       │
        │                      │
        │  返回 Top-K 段落      │
        └──────────┬───────────┘
                   ↓
         精准的证据段落
```

---

## 什么时候触发

不是所有查询都走 LinearRAG。Query Router 判断条件：

1. 查询包含**药学关系关键词**（47 个，如"禁忌"、"相互作用"、"剂量调整"、"不良反应"、"肝肾功能"等）
2. 查询包含**具体的药物或疾病实体**

两个条件都满足才用 LinearRAG，否则走普通混合检索。

```
"阿司匹林的禁忌症是什么"     → ✅ LinearRAG（有药物 + 有关系词）
"高血压怎么治疗"             → ❌ 普通检索（有疾病，但无关系词）
"帮我分析这个数据"           → ❌ 普通检索（非医学查询）
```

---

## 在审查工作流中的位置

```
... → extract_patient_facts → run_skill_reasoning → retrieve_evidence → bind_evidence → ...
                                                          ↑
                                                     这里触发
                                                          │
                                          ┌───────────────┤
                                          │               │
                                   FEATURE_LINEARRAG     FEATURE_LINEARRAG
                                      = true               = false
                                          │               │
                                   Query Router          直接用
                                   判断是否适用          混合检索
                                          │
                                    ┌─────┴─────┐
                                    适用       不适用
                                    │           │
                              LinearRAG     混合检索
                              两阶段检索    BM25+向量
```

---

## 三图的具体内容

| 图 | 节点 | 边 | 作用 |
|----|------|-----|------|
| **实体库** | 药物、疾病、症状、检验项、操作 | - | 医学知识的原子单元 |
| **Contain 图** | 文档块 ↔ 实体 | "这个块里提到了这个实体" | 找到包含目标实体的段落 |
| **Mention 图** | 句子 ↔ 实体 | "这句话提到了这个实体" | 共现传播——A 和 B 在同一句话出现，说明有关系 |

---

## 医学 NER 系统（三层架构）

| 层级 | 方法 | 优先级 | 说明 |
|------|------|--------|------|
| Layer 1 | 字典匹配 | 最高 | 369 条药品 + 264 条疾病，预编译正则最长匹配 |
| Layer 2 | 规则 NER | 中 | 药品后缀（片/胶囊/注射液）、疾病后缀（病/症/炎/癌）、检验项（ALT/AST/Cr） |
| Layer 3 | spaCy NER | 最低 | `zh_core_web_sm` 模型，可选，不可用时静默降级 |

跨层去重，防止重叠匹配。

---

## 药物别名规范化

内置 302 条药物别名映射，例如：

```
波立维 → 氯吡格雷
拜阿司匹林 → 阿司匹林
立普妥 → 阿托伐他汀
```

即使指南里写的是商品名"波立维"，用户搜通用名"氯吡格雷"，LinearRAG 也能精确命中。

---

## 回退机制（5 级保护）

| 回退原因 | 触发条件 | 处理 |
|---------|---------|------|
| `no_doc_ids` | 文档 ID 列表为空 | 返回空结果 |
| `no_activated_entities` | NER + 精确/substring 均无匹配 | fallback 到混合检索 |
| `activation_timeout` | Embedding 超时（2 秒硬超时） | fallback 到混合检索 |
| `activation_error` | 主流程异常 | fallback 到混合检索 |
| `empty_passages` | 有激活实体但 Contain 边无命中 | fallback 到混合检索 |

任何环节失败都不影响审查流程。

---

## 对系统的实际价值

| 维度 | 没有 LinearRAG | 有 LinearRAG |
|------|---------------|-------------|
| **证据精准度** | 可能返回"提到了阿司匹林"但不是关于交互作用的段落 | 精确返回"阿司匹林 + 氯吡格雷双抗治疗的禁忌和注意事项" |
| **别名覆盖** | 商品名/通用名不一致时漏检 | 302 条别名自动规范化 |
| **证据链接率** | 可能偏低（检索不准 → 绑定不上） | 预期提升（精准检索 → 更多 findings 成功绑定证据） |
| **blocked 率** | 可能偏高（无证据 → 被强制 blocked） | 预期降低 |

---

## 当前状态

| 项目 | 状态 | 说明 |
|------|------|------|
| 代码实现 | ✅ 完整 | NER + 三图构建 + 两阶段检索 + 查询路由 + 回退 |
| Feature Flag | ✅ 已开启 | `FEATURE_LINEARRAG=true` |
| 历史文档 | ❌ 未构建图谱 | 上传时 flag 为 false，状态固化为 "disabled" |
| 新文档 | ✅ 自动构建 | 上传后自动执行三图构建 |

---

## 修复历史文档

**方法一：批量回填（推荐）**

```bash
cd backend && source .venv/bin/activate
python -m app.retrieval.linearrag.backfill
# 加 --force 重建所有，加 --batch-size 50 控制批次
```

**方法二：逐个重新处理**

在资料库页面点文件的"重新处理"按钮，会重新触发索引流程。

---

## 关键文件

| 模块 | 文件 |
|------|------|
| 三图构建 | `backend/app/retrieval/linearrag/trigraph_builder.py` |
| 医学 NER | `backend/app/retrieval/linearrag/medical_ner.py` |
| 实体激活 | `backend/app/retrieval/linearrag/entity_activation.py` |
| 段落检索 | `backend/app/retrieval/linearrag/passage_retrieval.py` |
| 查询路由 | `backend/app/retrieval/linearrag/query_router.py` |
| 药物规范化 | `backend/app/retrieval/linearrag/drug_normalizer.py` |
| 批量回填 | `backend/app/retrieval/linearrag/backfill.py` |
| 药品词典 | `backend/app/retrieval/linearrag/resources/drug_names.txt`（369 条） |
| 疾病词典 | `backend/app/retrieval/linearrag/resources/disease_names.txt`（264 条） |
| 药物别名 | `backend/app/retrieval/linearrag/resources/drug_aliases.txt`（302 条） |
| 数据库表 | `backend/app/core/database_pg.py`（trigraph_entities + trigraph_edges） |
| 检索集成 | `backend/app/retrieval/pg_qdrant_stack.py` |
| 工作流节点 | `backend/app/graph/nodes/retrieve_evidence.py` |
| 配置开关 | `backend/app/core/config.py`（`FEATURE_LINEARRAG`） |
