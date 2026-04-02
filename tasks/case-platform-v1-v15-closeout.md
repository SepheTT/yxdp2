# Case Platform V1 / V1.5 Closeout

这份文档用于把当前 worktree 中 `Case 平台 V1 + V1.5` 的收尾结果固定下来，避免后续讨论 `V2` 时把“已完成事项、非阻塞残留、下一步试点前准备”混在一起。

## 1. 收尾结论

当前 worktree 已完成：

- `PR-1` 到 `PR-10`
- 前端统一运行页接入
- 本地 acceptance / regression 脚本
- CI workflow 与交付清单
- 多轮代码复审中发现的关键实现问题修复

当前状态可定义为：

- `V1 / V1.5` 主链路收尾完成
- 可用于内部试运行 / 样板演示 / 首批真实 Skill 接入准备
- 还不是面向大规模正式生产的平台化成熟态

## 2. 已完成能力

### 统一运行与路由

- `/skill-runs` 已统一承接 `case / general`
- `run-config-v2` 已成为前端统一运行页的主配置来源
- `skill_scope` / `capability_type` 以 `skills` 表字段为真源
- 未重新引入 `hybrid runner`

### Case 底座

- `patient_facts` 已统一到冻结 schema
- `clinical_facts_v1` 已收敛到
  - `clinical_typing`
  - `missing_critical_info`
- `case` 检索主键已迁到 `case_id + case_version`
- `case_structured_facts` 已保存稳定 facts 快照

### Rule Asset 与资源装载

- Rule Asset 基础表、导入链路、发布链路已落地
- Case runner 已能按 skill 配置自动装载：
  - reference KB
  - rule assets
  - optional data sources

### V1.5 增强

- `derived_views` 保持 run-local，不下沉到公共真源
- 已支持：
  - `medication_timeline_draft`
  - `risk_event_draft`
  - `clinical_phase_draft`
- `derived_views_status` 已区分：
  - `skipped`
  - `ready`
  - `partial`
  - `failed`
- `required_local_views` 缺失时会明确暴露：
  - `warnings`
  - `degraded`
  - `manual_review_recommended`

### 样板 Skill 与前端

- 3 个样板 Skill 已完成 seed
  - 全量用药分析
  - 病历质控
  - 通讯录查询
- 前端统一运行页已打通样板 Skill
- Playwright 样板验收已可一键复跑

## 3. 本轮收尾中补齐的关键实现问题

- `extract_clinical_facts_v1` 的异常 `partial` 路径会正确阻断后续 case workflow
- `ReviewType` / `FinalOutcome` / `/skill-runs` detail 契约已对齐
- 旧 default case skills 的真源字段已回正
- `general` 统一运行页已先校验输入，再上传文件，避免孤立文件
- `Derived Views` 已在前端标注为“AI 推断结果”
- `required_local_views` 不再依赖必须出现在 `optional_views` 中才会生成
- `create_skill_run_stream()` 的重复 skill 查询已消除

## 4. 验收入口

### 一键验收

```bash
./scripts/run-case-platform-v15-acceptance.sh
```

### 完整回归

```bash
./scripts/run-case-platform-v15-regression.sh
```

### 建议保留的一组聚焦回归

```bash
cd backend && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  tests.unit.test_extract_clinical_facts_v1 \
  tests.unit.test_derive_skill_views \
  tests.unit.test_skill_runs_api \
  tests.unit.test_sample_skill_bootstrap -v

cd frontend && ./node_modules/.bin/tsc --noEmit
```

## 5. 当前残留的非阻塞项

- `case` 流式运行入口未纳入本期
- 样板 Skill 已足够证明链路，但业务内容仍是 demo 级 seed
- 本地环境缺 `arq` / `redis` 时，仍会出现降级告警
- 部分测试结束后仍会看到现有 `psycopg` `ResourceWarning`

## 6. 收尾后的推荐使用方式

适合现在立刻做的事：

- 用 2 到 5 个真实业务 Skill 替换样板内容
- 导入真实 KB / Rule Asset / Data Table 资产
- 做小范围试运行和业务联调

不建议在这个节点直接做的事：

- 在没有真实试点反馈前，提前全面启动 `V2` 平台化扩张

## 7. 结论

`V1 / V1.5` 的仓库内收尾工作已完成。

后续如果继续推进，建议下一步不再补这条线的“收尾工程”，而是先进入：

- 真实业务试点
- 或基于试点反馈再讨论 `V2` 启动条件
