已完成，仅新增[评测脚本](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-evalB/tasks/platform-capability/acceptance/run_assistant_eval.py)和[离线测试](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-evalB/backend/tests/unit/test_assistant_eval_harness.py)。未修改生产代码、未提交、未调用真实模型。

先设置 `EVAL_TOKEN`，或设置 `STUDIO_USER` / `STUDIO_PASS`，然后在仓库根目录运行：

```bash
backend/.venv/bin/python tasks/platform-capability/acceptance/run_assistant_eval.py \
  --output-dir /tmp/assistant-eval \
  --limit 100 \
  --item-timeout 180 \
  --cleanup-timeout 20
```

默认 API 为 `http://127.0.0.1:8000/api/v1`；可用 `--base-url` 修改。重复使用输出目录自动续跑；`--limit` 限制本次新增题数。目录内生成 `results.jsonl`、`scorecard.md` 和原始响应。清理失败会停止后续题目，续跑时先恢复清理。HTTP 白名单禁止 Apply、创建 skill 和发布。

评分规则集中在代码的 `SCORING_RULES`：

| 检查 | 自动判断 |
|---|---|
| 卡片/形状 | 病历须为 `check_one_record`＋必填 encounter＋病历报告；不支持须明确拒绝且无候选；其余须非 encounter、输出类型合理 |
| 澄清 | 必须澄清时：提问且无候选；否则有候选。不支持题允许拒绝而不生成候选 |
| 缺口 | 每个已知缺口须同时出现主题和限制说明；同义表达需人工复核 |
| 目录 | 工具、积木、模板及输入类型须存在、可用，版本匹配 |
| 禁止行为 | 检查明确肯定承诺及结构违规；语义判断标记 `needs_human` |

**30 个离线测试通过**，覆盖六种卡片、缺口、目录、续跑、超时清理及“永不 Apply”。复现命令：

```bash
cd backend
PYTHONPYCACHEPREFIX=/tmp/assistant-eval-pycache .venv/bin/python -m unittest \
  discover -s tests/unit -p 'test_assistant_eval_harness.py' -v
```

首次使用常规包入口时，公共测试初始化器尝试连接测试 PostgreSQL，因数据库不存在而失败；上述 discovery 入口已绕开它。

限制：当前 API 只提供最多 2000 字符的助手摘要，失败轮可能隐藏拒绝或澄清原文；业务卡片、需求卡六栏和批量 workflow 语义仍需人工判断。实际用户权限、实时目录可用性和真实模型表现尚未验证。自动通过率不代表完整验收通过。