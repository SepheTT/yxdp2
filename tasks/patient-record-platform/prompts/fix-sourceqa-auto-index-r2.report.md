已按 Claude 指出的扫描问题修改，未改动上一轮其他逻辑，也未提交或推送。

- [补建任务](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_sourceqa_jobs.py:65)：10 秒扫描先用一条 SQL 筛候选，只对候选调用 `schedule_version()`；`varchar` 时间按 `timestamptz` 转换后比较。同一 projection 核对有效后会确认更新时间，避免反复成为候选。
- [定时配置](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/patient_record_worker.py:37)：新增整点每小时一次的全量 cron，保留逐版 projection 核对，用于发现 revision、collection 变化。独立 cron 使频率明确，无需在每轮快速扫描中维护时间判断。
- [问答服务](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_sourceqa_service.py:158)：预检发现指定两种索引过期错误时，在独立短事务中调用 `schedule_version()`；排队失败只记录日志，本次中文提示照常返回。

[离线测试](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/tests/unit/test_patient_record_sourceqa_auto_index.py:96)覆盖四类候选、已完成未更新的排除、跨时区时间比较、全量发现 revision 变化和提问触发排队。两组测试分别 **27/27、19/19 通过**，`git diff --check` 通过。标准 unittest 入口在沙箱内因测试夹具无法绑定本地端口而未运行；测试改为直接执行文件。按要求未连接数据库，因此 SQL 尚未做真实 PostgreSQL 执行验证。