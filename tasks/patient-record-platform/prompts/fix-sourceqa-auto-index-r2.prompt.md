你是资深后端工程师。接续 `fix-sourceqa-auto-index`（同一 worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`、分支 `fix/patient-record-sourceqa-auto-index`，未提交改动即上一轮成果）。Claude 审核后只要求改一处，其余保持不动。

# 问题：补建扫描随病历数线性放大

`backend/app/services/patient_record_sourceqa_jobs.py` 的 `pending()` 每 10 秒（`cron:dispatch_sourceqa_index`）对**所有**有效且文书整理已终态的版本调用 `schedule_version()`，后者对每个版本执行 `SELECT ... FOR UPDATE`、`index.index_context()`（其中 `load_directory` 会读取并校验磁盘上的文书整理产物）并计算 projection。院内会有数千份病历，这等于每 10 秒把全部产物读一遍。

# 要求

1. **快速扫描（保持每 10 秒）只看候选**：用一条 SQL 在数据库里筛出候选版本，只对候选调用 `schedule_version()`。候选 = 版本有效、文书整理已终态，且满足任一：
   - 没有索引记录；
   - 索引记录 `status='pending'`；
   - 索引记录 `status='running'` 且租约已过期（沿用现有中断回收逻辑）；
   - 索引记录 `status='complete'`，但文书整理记录在索引之后更新过（比较 `patient_record_structures.updated_at` 与索引 `updated_at`；注意前者是 varchar ISO 文本，转换要正确并写测试）。
2. **全量核对降频**：保留现在"逐个比对 projection"的全量检查，但改为每小时一次（新 cron，或在同一 dispatch 里按时间判断，二选一，说明取舍）。它负责兜住 revision 变化、collection 变化等快速扫描看不到的情况。
3. **提问时发现过期就立即排队**：`require_index` 抛出 `PATIENT_RECORD_INDEX_MISSING_OR_STALE` 或 `PATIENT_RECORD_INDEX_STRUCTURE_CHANGED` 时，调用处（问答服务）顺手调用一次 `schedule_version`（独立短事务，失败只记日志，不影响本次返回的中文提示）。
4. 测试：候选筛选（四种情况各一例，外加"已完成且未更新"不入候选）、varchar 时间比较、全量核对仍能发现 revision 变化、提问触发排队。沿用上一轮的测试文件与替身。

# 非目标与纪律

不改其他逻辑；不碰数据库数据、不重启、不部署；不读取或打印 `.env`/密钥；MiniMax 永久禁用；不提交、不推送。

# 最终回复

中文：改动点、全量核对的实现方式与理由、测试结果（含沙箱内跑不了的）。
