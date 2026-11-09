# 整合期间发现、本轮不修的问题（Later）

## L1 病历外发未授权时，试跑给出误导提示（2026-11-10 汇合二取证发现）

- 现象：隔离库缺“允许把病历发给模型地址”的设置（`system_settings.patient_record_processing_policy.model`）。PPI 试跑 19 秒结束、状态 success，14 项全部“未完成”；界面会显示“病程整理未完成……可稍后再次试跑”。模型一次没被调用。
- 根因：`packet_v2_contract.resolve_target` 每次发送前调 `_authorize_transmission` 抛 `ValueError('MODEL_NOT_AUTHORIZED')`；`packet_v2_transport.fatal_reason` 不认这个配置错误，病程整理（`packet_narrative_runtime.prepare`）把它当“未开始”继续，判断阶段因材料未备齐全部挡下。旧病历整理路径（`patient_record_facts.CONFIG_ERRORS`）早已把它当“配置问题、整次停止”。
- 为什么不在本轮修：只在管理员没配授权时出现；病历中心解析/整理本身也依赖这项授权，正式环境基本不会缺。本轮目标是“新建→试跑→出结果”验收。
- 建议改法（约 3 处）：
  1. `fatal_reason` 把 `MODEL_NOT_AUTHORIZED / MODEL_MOCK_REJECTED / FORBIDDEN_MODEL_CONFIGURATION` 映射成停止码（与 facts 路径一致）。
  2. `freeze_route`（开跑前入参校验已调用）顺带校验授权，开跑前直接拒绝。
  3. 试跑面板对“开跑即被拒（4xx、无运行号）”显示原因，现在会显示“暂时无法确认试跑是否开始”；`bridgeError` 加该码的大白话。
- 隔离环境处置：`tasks/b2-accept/policy_seed.py` 从本机业务库只读复制用户 2026-09-29 批准的模型授权（仅 model 项，端点与路由一致才写），回执 `.private/policy-seed-receipt.json`；取证脚本开跑前新增授权检查。
