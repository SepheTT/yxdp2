READY

分支 `test/stabilize-timing-assertions`，基线 `a4a89f238`（开始时已核对远端 main）。目标：分离并发负载噪声与性能回归，保留原阈值和 deadline 语义；不改生产代码。

扫描平台 manifest 与 test-all 的后端、代理测试入口：[清单](stabilize-timing-assertions.evidence/wall-clock-audit.json)记录 39 处计时相关断言，改 3 处、保留 36 处；另 55 处有界同步等待保持原意。锁等待、取消、单次超时、预算传递不能用最快一次掩盖违约。

三个改动均在 `test_lexical_generic_term_scoring.LargeScopeRecallTests`：预热一次，连续测三次，严格比较 `min < 原阈值`。预热及每次结果均检查正确性；每次执行真实 SQL，计时只覆盖检索操作。

|用例|原阈值|理由|
|---|---:|---|
|`test_batched_provider_preserves_before_top12`|4 秒|12 个查询逐个检验检索能力，调度抖动不应混入 Top-12 回归；每次结果仍核对原顺序。|
|`test_300_document_performance_and_bounded_scoring_without_disk_sort`|2.5 秒|已有预热但仅测一次，易受瞬时负载影响；180 候选、4320 行上限和无磁盘排序检查保留。|
|`test_large_toast_vectors_return_bounded_candidates_within_4_seconds`|4 秒|大向量检索易受并发 CPU/IO 影响；同一语料逐次查询，每次检查 180 候选。|

新增 [采样护栏](../../backend/tests/unit/test_timing_assertions.py)，仅在 manifest 末尾追加一组，原条目不变：

|新增用例|保护的行为|
|---|---|
|`test_slow_samples_do_not_hide_one_sample_within_original_threshold`|模拟 2.627/2.4/2.616 秒噪声；确认预热不计时、仅测三次且全部验结果。|
|`test_all_slow_samples_fail_with_all_measurements`|三次均慢必须失败，并显示全部耗时。|
|`test_equality_to_original_threshold_still_fails`|等于门槛仍失败，保持严格小于。|
|`test_fast_sample_cannot_hide_wrong_warm_or_measured_result`|任意一次错误结果都不能被最快值掩盖。|
|`test_operation_error_is_not_retried_into_a_passing_sample`|操作异常直接失败，不重试到成功。|

验证：改前原始三个用例单跑 3/3 通过；正式并发复验三轮各 8/8，失败/错误/跳过均为 0。下表为每组三次测量的最小值；批量列取 12 个查询最小值中的最大值（秒）：

|轮次|批量 <4|300 份 <2.5|TOAST <4|
|---|---:|---:|---:|
|1|2.244|1.871|1.653|
|2|2.204|1.914|1.535|
|3|2.242|2.064|1.566|

[完整测量](stabilize-timing-assertions.evidence/target-measurements.json)。2026-10-10 本地 02:05–02:15 同时运行完整平台验收，三轮全程与其重叠；平台 **2208 项通过，失败 0、错误 0、跳过 0**，退出码 0。[并发与清理记录](stabilize-timing-assertions.evidence/verification-final.json)。启动前两个进程连接数均为 44；≥45 的检查拒绝启动并按一分钟等待。

环境补齐：从既有工作区恢复缺失的原语料（12 份副本 SHA-256 一致、查询 fixture 一致），并在本工作区链接现有前端/runtime 依赖，未安装包。首轮平台因缺 `ajv` 有 1 项失败；补齐后该项及完整复验通过。[文件哈希与来源](stabilize-timing-assertions.evidence/source-hashes.json)。

全部 6 个自建测试库已核对不存在；未运行 test-all，未重启既有服务，未 commit/push。后续无需扩展；三次全慢仍会失败。
