你是细心的病历转录员。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`。

本次负责的样例：**__SAMPLE__**。你之前已经为这个样例写好了候选标准答案：`tasks/patient-record-platform/evaluation/gold-candidates/__SAMPLE__/p*.json`。随后用户确认了几条补充规则，你需要按这些规则**修订**全部页面的答案。

# 必读

- `tasks/patient-record-platform/evaluation/gold-format.md`：写法规则，已更新，请重读"不列入的内容""医嘱单每一行""意识状态""剂量和单位""只写原文""页眉、页脚"几条
- `tasks/patient-record-platform/evaluation/m4-content-acceptance-protocol.md`：第 4 节，以及第 7 节的修订记录

# 修订内容

对照原页图片 `~/.yxdp2/prp-gold/pages/__SAMPLE__/pNNN.png`，按下列规则修改答案。凡是需要**新增**条目的，都必须重新查看图片，不能凭记忆补写：

1. **删除**评估量表（例如疼痛评分）的小项和总分。
2. **删除**文书本身的记录时间（例如"首次病程记录时间""××查房记录时间"）。
3. **补齐**医嘱单上的每一行，包括护理常规、饮食、监护、吸氧、检查等非药物医嘱。
4. **补齐**护理记录中的意识状态：dimension 写 vital_sign，name 写"意识"，value 照抄原文，并带上时间。
5. **拆分剂量**：数值和单位写在一起的剂量（例如"25mg"），拆成 dose 和 unit。
6. **时间只照抄原文**：之前为了方便补写的日期要去掉。例如原文只写了"18:50"，就只写"18:50"。
7. **身份信息去重**：同一个样例中重复出现的身份信息（姓名、性别、年龄、病案号、住院号、床号、科室、病房、住院日期），同一个值只保留第一次出现的那一条。
8. 其他内容保持不变。**不要**参考系统的抽取结果（`evaluation/system-facts-*`、`evaluation/disagreements/*`），也不要读取数据库或 OCR 结果。

每改完一页就写回该页的文件。在该页 `notes` 中追加一句："2026-09-27 按补充规则修订：…"，写明本页具体改了什么。

# 纪律

- 只修改 `gold-candidates/__SAMPLE__/` 下的文件，不 commit，不连接数据库或服务，不读取 `.env`。

# 最终回复

用中文写明：按规则 1–7 分别统计修改的条数，以及你最没把握的修改。
