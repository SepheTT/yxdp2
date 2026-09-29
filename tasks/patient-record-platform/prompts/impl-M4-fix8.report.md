已完成 **`patient_record_facts/17`**，未 commit／push。工程验证通过，内容验收仍需下一轮真实模型结果。

1. **录制与重放**  
   按批次保存 JSONL。context 稳定序列化后取 SHA-256；提示词与 schema 单独取哈希；整行另做完整性校验。缺失或提示词不匹配标记为“未重放”，不返回空成功；损坏录制拒绝加载。比较指标保守排除受影响的“页＋维度”，两版使用相同范围。

2. **三组抽取**  
   采用你提出的分组，分别使用精简提示词、独立补问和截断拆分。逐条门禁不变；失败组登记维度缺口，保留其他组有效事实；每个单元最终只有一个状态。表格逐行规则路径保留。

3. **费用修复**  
   首页明确费用标签＋金额增加规则抽取，s1 第 2 页 **12 个零金额项全部通过校验**。实际 r16 的 **5 条费用合计合成 1 条，保留全部 5 个来源**。

4. **调用量与耗时**  
   夹具估算：s1 `61→163`、s2 `14→40`、s3 抽样页 `52→136` 次，约 **2.6–2.9 倍**。并发上限仍为 4。固定延迟模拟确认峰值未增加；真实模型耗时尚未测量。

5. **测试**  
   最终全部病历模块 **304 项通过，188.717 秒**。两次 CLI 重放输出逐字节一致；完整／缺失录制的一键评分均通过。未跑后端全量，未发送真实模型请求。

6. **Claude 下一轮设置与命令**  
   事实 worker 加载 r17，并设置：
   ```bash
   PATIENT_RECORD_FACT_RECORD_CALLS=true
   ```
   保存对应批次的 `snapshot_json` 和 `calls.jsonl`，然后运行：
   ```bash
   export PYTHONPATH="$PWD/backend"

   python -m app.services.patient_record_facts_replay \
     --snapshot /path/s1.snapshot.json --recording /path/s1.calls.jsonl \
     --sample s1 --output-dir /path/replay-facts

   python tasks/patient-record-platform/evaluation/regress_m4.py \
     --manifest /path/replay-manifest.json \
     --output-dir tasks/patient-record-platform/evidence/m4-fix8/regression-next
   ```
   r16 没有原始录制，需要先建立 r17 录制基线。

完整设计、manifest 格式及证据见 [交付说明](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m4-fix8/README.md)。

操作偏离：一次冒烟误导入测试包，触发临时 Redis 启动，随后由测试框架自动清理；未涉及现有运行服务，已修正后续执行方式。