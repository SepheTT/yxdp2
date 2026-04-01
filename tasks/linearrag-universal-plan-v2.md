# LinearRAG 全场景泛化方案（v2）

> 状态：待评审
> 日期：2026-04-01
> 基线：基于现有 LinearRAG 实现增量演进，不重建数据模型

---

## 1. 现状基线

### 已有能力（不需要重建）

| 组件 | 现状 | 文件 |
|------|------|------|
| 主实体 | `doc_id`，三元图按单文档构建 | `trigraph_builder.py` |
| 三元图存储 | `trigraph_entities` + `trigraph_edges` 两张表 | `database_pg.py:499-522` |
| 通用域 NER | `GeneralNerStrategy`（jieba + spaCy + n-gram 三层） | `ner_strategy.py:135-282` |
| 通用域路由 | 多层 gate：has_trigraph_data + ≥2 实体 + query ≥6 字符 | `query_router.py:137-158` |
| shadow/live 模式 | `LINEARRAG_GENERAL_MODE=off|shadow|live` | `pg_qdrant_stack.py:152-283` |
| graph+hybrid 合并 | general 域图结果与混合结果 merge（1.05x boost） | `pg_qdrant_stack.py:318-343` |
| 按 Skill 灰度 | `LINEARRAG_GENERAL_SKILL_ALLOWLIST` | `general_task_service.py:2163-2191` |
| domain drift 检测 | binding 变化时标记 `graph_domain_stale` | `trigraph_orchestrator.py:161-201` |
| 评估框架 | NER recall gate + router accuracy gate | `eval_linearrag_ner.py` |
| backfill CLI | `python -m app.retrieval.linearrag.backfill --domain general` | `backfill.py` |
| 构建编排 | `maybe_build_trigraph()` 自动判断资格和域 | `trigraph_orchestrator.py:104-154` |

### 实际差距（需要做的事）

1. **NER 精度不够**：通用域的 jieba + spaCy 对专业术语识别弱；医药域词典只有 369 药品 + 264 疾病
2. **未开启**：`FEATURE_LINEARRAG_GENERAL` 默认 false，通用域图从未在生产构建过
3. **已有文档无图**：需要 backfill

---

## 2. 方案概述

**核心思路**：不新建表、不改查询链路、不改 worker 流程。只做两件事：

1. 给 `GeneralNerStrategy` 加一个 LLM 抽取层，大幅提升实体识别精度
2. 翻 feature flag，跑 backfill，shadow 验证后切 live

### 改动范围

| 改什么 | 怎么改 |
|--------|--------|
| `ner_strategy.py` | `GeneralNerStrategy` 加 LLM 抽取层 |
| `config.py` | 加 NER LLM 专用配置项 |
| `llm/` 下新建 | NER 专用 LLM 调用封装 |
| 翻 flag | `FEATURE_LINEARRAG_GENERAL=true` + `LINEARRAG_GENERAL_MODE=shadow` |
| 跑 backfill | 已有 CLI，不改代码 |

**不改的**：trigraph_builder、entity_activation、passage_retrieval、query_router、pg_qdrant_stack、trigraph_orchestrator、kb_worker、数据表结构。

---

## 3. NER LLM 专用通道

### 3.1 为什么单独配置

实体抽取不需要大参数模型。用主力 LLM（kimi-k2.5）做 NER 浪费算力和成本。单独配一个小模型（Qwen3-4B、GLM-4-Flash 等）：

- 推理快（NER prompt 短，输入 ~600 token，输出 ~100 token）
- 便宜（小模型 token 价格低 5-10 倍）
- 不占主力 LLM 的并发额度
- 院内可以用一张小卡单独跑 NER 模型

### 3.2 配置设计

```env
# NER 专用 LLM（可选，不配则走系统默认 LLM）
NER_LLM_API_BASE=http://10.0.1.50:8080/v1
NER_LLM_API_KEY=sk-ner-local-xxx
NER_LLM_MODEL_NAME=qwen3-4b

# NER 模式开关
LINEARRAG_NER_PROVIDER=default    # default | llm
```

### 3.3 降级逻辑

```
LINEARRAG_NER_PROVIDER=llm 时：
  ├─ NER_LLM_* 已配置 → 用 NER 专用模型
  ├─ NER_LLM_* 未配置 → 用系统默认 LLM（LLM_API_BASE / LLM_MODEL_NAME）
  └─ LLM 调用失败 → 降级到 jieba + spaCy（现有逻辑）

LINEARRAG_NER_PROVIDER=default 时：
  └─ 完全走现有 jieba + spaCy + n-gram，不调 LLM
```

---

## 4. NER 统一策略

### 4.1 改造 GeneralNerStrategy

当前：
```python
class GeneralNerStrategy:
    def extract_entities(self, text: str) -> list[NerEntity]:
        # Layer 1: jieba
        # Layer 2: spaCy
        # Layer 3: n-gram fallback
```

改为：
```python
class GeneralNerStrategy:
    def extract_entities(self, text: str) -> list[NerEntity]:
        if settings.linearrag_ner_provider == "llm":
            llm_entities = self._extract_via_llm(text)
            if llm_entities:
                # LLM 结果 + spaCy 补充 + 去重
                spacy_entities = self._extract_via_spacy(text)
                return self._merge_and_dedup(llm_entities, spacy_entities)
            # LLM 失败，降级
        # 现有逻辑不变
        return self._extract_default(text)
```

### 4.2 LLM 抽取 Prompt

```
从以下文本中提取所有关键实体。

实体类型包括：人名(PERSON)、地名(LOCATION)、机构名(ORGANIZATION)、
药品名(DRUG)、疾病名(DISEASE)、症状(SYMPTOM)、检验项目(LAB)、
手术操作(PROCEDURE)、法规标准(REGULATION)、技术概念(CONCEPT)。

要求：
- 只提取有明确边界的专有名词和术语，不提取普通词语
- 每个实体包含 text（原文）和 type（类型）
- 返回 JSON 数组，不要解释

文本：
{chunk_text}
```

### 4.3 输出解析与容错

```python
def _extract_via_llm(self, text: str) -> list[NerEntity] | None:
    try:
        response = ner_llm_client.call(prompt, timeout=5)
        entities = json.loads(response)
        # 校验：必须是数组，每项有 text 和 type
        # 过滤：text 长度 2-50，type 在允许列表内
        # 限制：最多 50 个实体/chunk
        return validated_entities
    except (Timeout, JSONDecodeError, ValidationError):
        return None  # 返回 None 触发降级
```

### 4.4 医药域的处理

`MedicalNerStrategy` 也可以选择性叠加 LLM：

```
LINEARRAG_NER_PROVIDER=llm 时：
  医药域 = LLM 抽取 ∪ 现有词典匹配 ∪ 规则匹配 → 去重
  通用域 = LLM 抽取 ∪ spaCy 补充 → 去重

LINEARRAG_NER_PROVIDER=default 时：
  医药域 = 现有词典 + 规则 + spaCy（完全不变）
  通用域 = jieba + spaCy + n-gram（完全不变）
```

医药词典继续作为增强层——LLM 可能漏掉生僻药名或检验缩写，词典兜底。进医院后从 HIS/LIS 导出的院内字典也灌进这个增强层。

---

## 5. 实施步骤

### Phase 1：NER LLM 通道（1 天）

**新建文件**：

`backend/app/llm/ner_llm_client.py`
```python
- get_ner_llm_client() → 如果 NER_LLM_* 配了就用专用，否则用系统默认
- extract_entities_via_llm(text: str, timeout: int = 5) → list[dict] | None
- _parse_and_validate(response: str) → list[dict]
```

**修改文件**：

`backend/app/core/config.py`
- 新增：`ner_llm_api_base`、`ner_llm_api_key`、`ner_llm_model_name`、`linearrag_ner_provider`

```python
# NER LLM 专用通道（可选）
ner_llm_api_base: str = ""          # env: NER_LLM_API_BASE
ner_llm_api_key: str = ""           # env: NER_LLM_API_KEY
ner_llm_model_name: str = ""        # env: NER_LLM_MODEL_NAME
linearrag_ner_provider: str = "default"  # env: LINEARRAG_NER_PROVIDER (default | llm)
```

### Phase 2：增强 GeneralNerStrategy（1-2 天）

**修改文件**：

`backend/app/retrieval/linearrag/ner_strategy.py`
- `GeneralNerStrategy.extract_entities()` 加 LLM 抽取层
- `_extract_via_llm()` 方法
- `_merge_and_dedup()` 合并 LLM + spaCy 结果
- 降级逻辑：LLM 失败 → 走现有 jieba + spaCy

`backend/app/retrieval/linearrag/medical_ner.py`（可选）
- 在 `extract_entities()` 中，当 `linearrag_ner_provider=llm` 时，先调 LLM 再叠加词典/规则结果
- 不改默认行为

### Phase 3：开 flag + backfill + shadow（1 天）

不改代码，运维操作：

```bash
# 1. 开启通用域
FEATURE_LINEARRAG_GENERAL=true
LINEARRAG_GENERAL_MODE=shadow
LINEARRAG_NER_PROVIDER=llm

# 2. 配置 NER 专用 LLM（可选）
NER_LLM_API_BASE=http://10.0.1.50:8080/v1
NER_LLM_API_KEY=sk-xxx
NER_LLM_MODEL_NAME=qwen3-4b

# 3. Backfill 已有文档
python -m app.retrieval.linearrag.backfill --domain general --force

# 4. 观察 shadow 对比数据
```

### Phase 4：验证 → 切 live

- 观察 shadow metrics：重叠率、独有命中、延迟
- 对比 LinearRAG vs 混合检索的检索质量
- 确认医药域 NER 回归测试通过（现有 eval gate）
- 切 `LINEARRAG_GENERAL_MODE=live`
- 逐步放开或清空 `LINEARRAG_GENERAL_SKILL_ALLOWLIST`

---

## 6. 关键约束

### 不改的东西

| 组件 | 原因 |
|------|------|
| `trigraph_builder.py` | 已支持 `domain="general"`，只需 NER 产出更好的实体 |
| `trigraph_entities` / `trigraph_edges` 表结构 | 完全够用，entity_type 已支持 CONCEPT/KEYWORD 等通用类型 |
| `entity_activation.py` | 通用算法，不绑定域 |
| `passage_retrieval.py` | 不变 |
| `query_router.py` | 通用域路由已有多层 gate，不需要改 |
| `pg_qdrant_stack.py` | shadow/live/merge 逻辑已有 |
| `trigraph_orchestrator.py` | 构建编排、域推断、drift 检测已有 |
| `kb_worker.py` | 已调 `maybe_build_trigraph()`，开 flag 后自动走通用域 |
| `backfill.py` | 已支持 `--domain general` |
| 前端 | 完全透明 |
| 数据表 | 不新增、不修改 |

### 安全边界

| 风险 | 对策 |
|------|------|
| LLM NER 返回垃圾实体 | 校验：长度 2-50、type 在枚举内、最多 50 个/chunk |
| LLM 调用超时 | 5 秒硬超时，失败降级到 jieba + spaCy |
| NER 专用模型不可用 | 降级到系统默认 LLM → 再降级到非 LLM 策略 |
| Backfill 大量调 LLM | 并发控制（arq worker 自带 max_jobs 限制） |
| 医药域精度下降 | 现有 eval gate（DRUG recall ≥80%、DISEASE recall ≥70%）不改 |
| 通用域图检索 recall 不如混合 | general 域已有 graph+hybrid merge，不会单独依赖图 |

---

## 7. 测试

### 单元测试

`test_linearrag_general.py`（已有 T-G1 ~ T-G40）扩展：
- T-G41：LLM NER 返回合法 JSON → 实体正确解析
- T-G42：LLM NER 返回非法 JSON → 降级到 jieba
- T-G43：LLM NER 超时 → 降级到 jieba
- T-G44：NER_LLM_* 未配置 → 使用系统默认 LLM
- T-G45：`LINEARRAG_NER_PROVIDER=default` → 不调 LLM

### 回归测试

- 现有 `test_linearrag.py`（T-L1 ~ T-L12）全部通过（医药域不受影响）
- 现有 `eval_linearrag_ner.py` gate 全部通过

### 集成测试

- 配置 NER 专用 LLM → 入库文档 → 验证 trigraph_entities 包含 LLM 抽取的实体
- shadow 模式 → 查询 → 验证 meta 里有 shadow 对比数据
- LLM 不可用 → 入库仍成功（降级到非 LLM NER）

---

## 8. 部署配置模板

### 最小配置（只开通用域，用现有 NER）

```env
FEATURE_LINEARRAG=true
FEATURE_LINEARRAG_GENERAL=true
LINEARRAG_GENERAL_MODE=shadow
# LINEARRAG_NER_PROVIDER 不设，默认 default
```

### 推荐配置（LLM NER + 专用小模型）

```env
FEATURE_LINEARRAG=true
FEATURE_LINEARRAG_GENERAL=true
LINEARRAG_GENERAL_MODE=live
LINEARRAG_NER_PROVIDER=llm

NER_LLM_API_BASE=http://10.0.1.50:8080/v1
NER_LLM_API_KEY=sk-ner-local
NER_LLM_MODEL_NAME=qwen3-4b
```

### 推荐配置（LLM NER + 复用系统 LLM）

```env
FEATURE_LINEARRAG=true
FEATURE_LINEARRAG_GENERAL=true
LINEARRAG_GENERAL_MODE=live
LINEARRAG_NER_PROVIDER=llm

# NER_LLM_* 不设，自动用系统默认 LLM
```

---

## 9. 总结

| 维度 | 内容 |
|------|------|
| 改动量 | 新建 1 文件 + 改 2 文件 + 配置项 |
| 新增表 | 0 |
| 新增依赖 | 0 |
| 对现有逻辑的影响 | `LINEARRAG_NER_PROVIDER=default` 时完全不变 |
| 翻 flag 后的效果 | 所有 KB 自动获得三元图，查询自动走 LinearRAG |
| 核心价值 | LLM NER 精度远超 jieba/规则，三元图质量大幅提升 |
