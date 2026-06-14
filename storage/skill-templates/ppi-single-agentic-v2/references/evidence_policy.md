# 证据策略

本 skill 的证据来自蒸馏 SQLite 数据库。数据库由既有 PPI 说明书、指南和文献蒸馏 JSON 构建。agent 不得自己发明证据。

## 证据等级

1. source-backed evidence: 查询工具返回的说明书、指南或文献原文，含 `doc_title` 和 `quote_text`。
2. structured evidence: 处方原始输入、标准化 drug/diagnosis/duration 等结构化事实。
3. reasoning: agent 对输入事实和 source-backed evidence 的解释。

`needs_review` 和 `unreasonable` finding 至少需要一条 source-backed evidence。structured evidence 只能辅助说明“处方里写了什么”，不能替代说明书/指南/文献依据。

## 必须保留的字段

如果查询工具返回以下字段，输出时必须保留：

- `doc_title`: 文件名或资料名。
- `page_no`: 页码。
- `paragraph_id`: 段落 ID。
- `section`: 章节。
- `quote_text`: 原文摘录。
- `source_chunk_id`: 知识库 chunk ID。
- `source_type`: 蒸馏来源类型。
- `retrieval_score`: 检索或蒸馏置信分。

## 禁止

- 禁止把工具输出的 quote 改写成自己的话后放入 `quote_text`。
- 禁止只写“来源：说明书”而不写原文。
- 禁止输出空壳证据，例如只有 `source_type`。
- 禁止把没有命中文献或说明书的经验判断包装成证据。

## 推荐呈现

前端或调用方可以按以下顺序显示：

1. 来源类型：说明书、指南、文献、处方原始输入。
2. 文件名：`doc_title`。
3. 位置：`section`、`page_no`、`paragraph_id`。
4. 原文：`quote_text`。

例如：

`指南 · PPI相关指南-知识库上传/质子泵抑制剂临床应用指导原则(2020年版).pdf · 第8页 · sem_p8_9`

然后显示原文摘录。
