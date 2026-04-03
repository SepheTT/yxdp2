# Case Platform V1 / V1.5 Delivery Checklist

这份清单对应当前 worktree 的 `Case 平台 V1 + V1.5` 交付状态，目标是把“已做完什么、怎么验收、还剩什么”固定到仓库里。

补充说明：

- `PR-1` 到 `PR-10` 的主链路实现已在当前 worktree 完成
- 后续多轮代码复审里发现的关键实现问题也已完成修复
- 这份清单描述的是“V1 / V1.5 收尾完成后的仓库状态”，不是早期实施计划

## 1. 范围结论

当前这条线按冻结范围已经完成到可交付状态：

- `case / general` 双 runner 已统一到新入口
- 平台级 `Case Graph` 未引入
- 独立规则 DSL 执行引擎未引入
- `extract_clinical_facts_v1` 只下沉
  - `clinical_typing`
  - `missing_critical_info`
- `drug_timelines / risk_events / clinical_phases` 保持 run-local derived views
- Rule Asset 采用“结构化规则卡 + Skill/LLM 消费”
- `skill_scope` / `capability_type` 以 `skills` 表字段为真源
- `patient_facts` 已按冻结 schema 统一
- 3 个样板 Skill 已完成后端 seed、统一运行页接入、端到端验收

同时已经完成这些收尾修复：

- `extract_clinical_facts_v1` 的 `partial` 异常路径会正确阻断后续 case workflow
- `ReviewType` / `FinalOutcome` / `/skill-runs` detail 契约已对齐
- 旧 default case skills 的 `skill_scope` / `capability_type` / `execution_profile` 已回正为真源字段
- `required_local_views` 会真正进入生成尝试，不再因未出现在 `optional_views` 中而被静默跳过
- `required_local_views` 缺失时会明确暴露
  - `derived_views_status`
  - `degraded`
  - `manual_review_recommended`
  - `warnings`
- 统一运行页已展示 case warning，并明确标注 `Derived Views` 为“AI 推断结果”

## 2. 核心验收命令

### 最小端到端验收

```bash
./scripts/run-case-platform-v15-acceptance.sh
```

作用：

- 起当前 worktree backend
- 起当前 worktree frontend
- 自动带本地验收需要的 flag
- 跑 3 个样板 Skill 的 Playwright 验收
- 自动清理进程

### 聚焦回归

```bash
./scripts/run-case-platform-v15-regression.sh
```

作用：

- 跑这条功能线的 backend 单测集合
- 跑 frontend `tsc --noEmit`
- 再串上端到端样板 Skill 验收

### 只跑回归前半段

```bash
CASE_PLATFORM_SKIP_ACCEPTANCE=1 ./scripts/run-case-platform-v15-regression.sh
```

适合改后端/前端逻辑后先做快速回归。

### 收尾后建议再补的一组定向回归

```bash
cd backend && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  tests.unit.test_extract_clinical_facts_v1 \
  tests.unit.test_derive_skill_views \
  tests.unit.test_skill_runs_api \
  tests.unit.test_sample_skill_bootstrap -v

cd frontend && ./node_modules/.bin/tsc --noEmit
```

适合验证这轮 review 修复没有回退：

- clinical facts 阻断语义
- required_local_views 降级语义
- `/skill-runs` 契约
- default seed skills 真源字段

## 3. 本地前置条件

- PostgreSQL 可用：`127.0.0.1:5432`
- Qdrant 可用：`127.0.0.1:6333`
- frontend 依赖已安装：`cd frontend && npm ci`
- backend 依赖已安装：`pip install -e ./backend` 或使用已有虚拟环境

脚本内部会自动带：

- `AUTH_DEBUG_MODE=true`
- `FEATURE_GENERAL_ENGINE=true`

注意：

- 这是本地开发/验收用法，不是生产配置
- 如果 `3100` 或 `18000` 端口已被占用，需要改环境变量：
  - `CASE_PLATFORM_FRONTEND_PORT`
  - `CASE_PLATFORM_BACKEND_PORT`

## 4. CI 入口

GitHub Actions workflow：

- `.github/workflows/case-platform-v15-regression.yml`

作用：

- 起 PostgreSQL / Redis / Qdrant service
- 安装 backend / frontend 依赖
- 安装 Playwright Chromium
- 执行 `./scripts/run-case-platform-v15-regression.sh`

## 5. 当前已知非阻塞项

- 本地 backend 启动时，如果没有完整 worker 环境，可能出现：
  - `No module named 'arq'`
  - `No module named 'redis'`
  当前不阻塞这条回归链
- 部分测试结束后会出现现有 `psycopg` `ResourceWarning`
  当前不影响通过结果，但值得后续单独清理
- 这套回归覆盖的是 `Case Platform V1/V1.5` 主链路，不等于全仓所有功能都已纳入同一套 CI
- `case` 流式运行入口仍未纳入本期
- 样板 Skill 目前已足够验收链路，但业务内容仍是 demo 级 seed，真实试点前建议替换为正式业务资产

## 6. 建议发布前检查

发布或合并前，至少确认：

1. `./scripts/run-case-platform-v15-regression.sh` 通过
2. 3 个样板 Skill 仍能从统一页跑通
3. 当前变更没有重新引入
   - hybrid runner
   - 公共真源中的 V1.5 derived views
   - 旧 `review_type` 作为新链路真源
4. `required_local_views` 缺失时，run detail 中仍能看到 `warnings` / `degraded` / `manual_review_recommended`
