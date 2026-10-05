任务：在本分支（fix/ppi-run3-regression，未提交改动是上一轮 ppi-run3-fix1 的成果，保留并在其上继续）把 PPI 逐处方判定的输出预算从 8192 提到 16384，并把同一调用链上会先于它触发的超时一起按实测放宽。

用户原则（必须遵守）：优先完成度和质量，适当快速。不设拍脑袋的字数/秒数硬限制；token、时长只作防失控兜底，数字来自实测并留余量。证据规则不放宽。

实测数据（qwen3.8-27b，本机 registry 路由 ppi_table_review_v1，2026-10-05 探针）：
- 完整输出 9133 completion token 用时 111 秒，逐行全部正确；4096 token 约 52 秒；8192 token 约 103 秒。约 80 token/秒。
- 输入 28344 prompt token 查找正确，约 8 秒。
- run 2 真实 PPI 输出：中位 4713，P95 8017，3/60 耗尽 8192 导致 JSON 不完整（见 ppi-run3-fix1.report.md）。
推算：16384 token 生成约 205 秒，加 prefill 与波动，单次调用需要约 300 秒的空间。

已定位的叠加上限（请自己逐个核实，不要只信这里）：
- backend/app/services/ppi_review_workflow.py:48 judge generation max_tokens 8192
- backend/app/services/general_workflow_v2_registry.py:432 llm.generation.max_tokens maximum 8192
- backend/app/services/general_workflow_v2_service.py:1710 校验 200..8192
- backend/app/services/general_workflow_v2_runtime.py:73 NODE_TIMEOUT_SECONDS['llm']=180
- backend/app/services/general_workflow_v2_runtime.py 中 table 请求 {'max_attempts': 1, 'timeout': 180}
- backend/app/services/table_review_service.py:239 table_item_deadline = started + 300（单项含检索+判定+可能的重试）
- registry MAX_RUN_SECONDS=600 及表格批量运行的总预算如何计算——确认 60 项批量不会因提高单项时长被总预算截断
另查：是否还有别处（studio_eval 预览、发布证明、冻结 hash、compiler、mock 预览、健康检查）硬编码 8192 或 180，改动 registry 上限是否改变已发布版本的 hash/证明兼容性；如会，说明影响并给出最小处理（新导入版本即可的话写明）。

目标值（若核实后有更好的依据可调整，但须说明理由）：
- PPI judge max_tokens 16384；registry/service 上限 16384（其他工作流默认值不变，只是允许到 16384）。
- llm 节点与 table 单次请求超时 360 秒；单项截止时间足以容纳检索+一次 16384 判定（如 480 秒）；批量总预算按项数线性，不被 600 秒卡住（先核实现状）。
- 不加重试次数，不改模型、不改 .env、不改全局 LLM_TIMEOUT_SECONDS。

验证：
- 定向测试更新/新增（上限、超时传递、批量预算）。
- 从仓库根运行全量：PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'，并在 origin/main 干净副本上同样跑一遍，对比确认无新增失败（报告两侧数字）。
- 不调用真实模型（真实运行由 Claude 做）。

交付：报告写到 tasks/ppi-review/prompts/ppi-run3-budget.report.md（改了什么、为什么、每个上限的核实结果、风险），不提交。最后一行 READY 或 BLOCKED。
