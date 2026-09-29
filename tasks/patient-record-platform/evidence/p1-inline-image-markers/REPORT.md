# 嵌入图片位置标记：离线交付

实现完成；现有版本尚未补算、未重建索引。操作命令见 [RUN.md](RUN.md)，由 Claude 执行。

## 规则与原 PDF 核实

仅处理有文字层的电子页；扫描页、无文字页、整页图片覆盖 ≥95% 的页跳过。不读取图片中的字，不调用 OCR/模型。

候选为每个实际放置的嵌入图片，PDF 未旋转坐标宽 ≤200 pt、高 ≤80 pt。文字行与图片纵向重叠至少为较小高度的 50%；高图片跨行时只选一条最近基线。上下文不跨越 >24 pt 的文字间隙。

- `signature`：左侧 ≤36 pt 内以签名/签字/医师/医生/护士/主任/负责人/记录者/评估者/检验者等明确签名栏标签结尾，或图片所在已检测表格列上方有对应签名标签。
- `handwriting_inline`：同一行左右有正文，左右间隙均 ≤24 pt；左侧不是签名/字段标签或句末，右侧不是数字日期字段。角色词等有歧义时归其他。“我同意医师”等正文角色提及不是签名标签；明确标签只接受角色名和主管/主治/责任等限定前缀。
- `other`：其余，包括标签距离不确定、只有单侧正文、空白/无法可靠定位的图片。仍保存真实 bbox；非句中图片就近附着文字单元，不声称识别内容。

|样本|页数|签名|句中手写|其他|总数|
|---|---:|---:|---:|---:|---:|
|s4|80|203|2|45|250|
|s5|43|141|0|15|156|

全部 `handwriting_inline` 实例（左右至多各12字，不补齐不足部分）：

|样本/页|左侧|右侧|
|---|---|---|
|s4/27|3.我|(同意/拒绝)在治疗中医|
|s4/27|我对以上情况表示理解，我|接受术后疼痛治疗(使用镇|

s5 无。s4 第16页“患方明确意见”后只有左侧文字，故留在 `other`；没有为了符合先前“约3处”估计而扩宽规则。250/156 是位置分类总数，不是手写识别准确率；保守规则会把部分签名留在其他。复核数据见 [distribution.json](distribution.json)；原 PDF 自带的 MuPDF content stream 警告原样保留在 [survey.log](survey.log)，两份全部页面均处理完成。

## 数据与展示

- `patient_record_pages.py:120,345`：PageResult 的 `inline_images` 按原生 block index 记录；原文和 native response hash 计算完成后才附加位置元数据。
- `patient_record_processing.py:225`：持久化到 `document_content_units.content_json.inline_images`，含 bbox、原文 Unicode 字符偏移、kind、坐标系及左右最多12字。`full_text`、`selected_text` 不变。
- `patient_record_reading.py:146`：展示端显式启用 `include_inline_images=True`；默认剥离本次新增展示字段和提示，保持 M3/M4 输入。
- `patient_record_sourceqa_chunks.py:110`：模型 `text`、检索 `search_text` 插标记；`evidence_text` 保留原文，`physical_spans` 的 chunk offsets 指向它。
- `patient_record_sourceqa_index.py:43,77`：升级 `pr-sourceqa-v3`，chunk 身份绑定标注哈希，原文哈希单独保存；hydrate 重新读取并核对。
- `patient_record_sourceqa_reading.py:55`：发布前复核原文、标注及页提示未变。
- `source_qa_service.py:419`：仅病历模型视图增加 `citable:false` 系统标注说明；不会改变 KB 模型视图。现有他人改动保留。
- `patient_record_sourceqa_service.py:79`：引用收据按 `evidence_text` 注册原文字面范围。标注文字不能通过原文子串校验。
- `RecordTranscript.tsx:48,77,134`、`RecordTableViewer.tsx:84`：原文对照显示不同样式的 span，声明系统标注非原文；保留表格已有展示。
- `patient_record_scan_hint.py:20,25`：沿用 `page_handwriting_signal`，电子句中图片提示“本页含手写内容，关键内容请看原页”；原扫描提示不变，事实展示保留原信号语义。

## 第三层未改的证明

M4 事实代码、模型请求、录制重放代码未修改。`page_reading_view` 默认输入投影排除新增元数据；原文、表格行、来源和既有 quality 信息不变。

1. s4 第27页的真实测试比较完整输入序列化和 `build_work`，逐值一致；补算函数重复执行幂等，且前后 M4 view 完全相同。
2. s4 80页、s5 43页逐页原生输入等值检查全部通过，统计写在 distribution.json。
3. 原有 M4 重放模块6项全部通过。另从历史运行快照和同批 `calls.jsonl` 严格重放，按 task/request_hash/prompt_hash 命中；事实及逐工作项 results 与原保存值逐值相同：

|样本|命中录制请求|缺失请求|未重放单元|事实条数|
|---|---:|---:|---:|---:|
|s1|196|0|0|630|
|s4|366|0|0|1373|
|s5|218|0|0|546|

详见 [replay-results.json](replay-results.json)。这证明现有录制请求和结果未变，不宣称新的线上模型质量结果。没有连接数据库或读取金标目录。

## 测试记录

- 先失败：[tests-before.log](tests-before.log)，功能模块尚不存在。
- 综合离线最终运行：[tests.log](tests.log)，116项：**100通过、16明确跳过、0失败**。包含 Source QA 隔离、s4真实读取、解析、转写投影、scan_hint、M4录制重放。
- 跳过为15项需数据库的转写集成测试、1项子进程 CLI 测试，均受本次纪律约束；真实 s4 测试没有跳过。
- 最后页提示接线及签名标签保守性收紧后的受影响回归：[last-targeted.log](last-targeted.log)，42项全部通过（与综合 suite 重叠，不累加）。
- 前端：转写 DOM 6项、表格对照 DOM 1项通过；InlineImageText 6条断言通过。TypeScript `tsc --noEmit --incremental false` 退出0；`git diff --check` 通过。
- 早期回归日志保留：v2断言已更新为v3，并保留v2必须拒绝的测试；DB/子进程测试被显式列为跳过，没有放开离线边界。

未启停服务、未读 `.env`、未调用真实模型、未连接数据库、未提交或切换分支。未编辑用户指定禁止触碰的发布规则文件、`patient_record_sourceqa_enhanced` 或前端答案卡片。当前分支仍为 `feat/patient-record-center-phase1`。
