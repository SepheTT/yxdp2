# 通用 Skill 平台 vNext Phase 1 Schema 可实施性说明（2026-04-12）

## 1. 结论

**Phase 1 可以实施，而且适合按“双轨并行”推进。**

原因不是设计稿里把东西讲圆了，而是当前代码本身已经提供了几个现实落脚点：

1. 数据模型集中在 `backend/app/core/database_pg.py`
2. Skill 元数据已经客观存在于 `skills` / `skill_versions`
3. 导入、市场、安装、bundle 路径已经有半成品字段
4. 前端已经有 `LaunchContract` 类型
5. 运行记录已分成 `review_runs` / `general_runs`，可以先预留 trace，而不是强行统一

所以 Phase 1 的正确任务不是“重写系统”，而是：

**一边把 V2 方案的 canonical model 接到现有表和现有服务层上，一边验证生产候选模型到底能把 Clinical 自动化跑到哪一层。**

换句话说，Phase 1 现在正式分成两条轨：

- **Track A：canonical model + package substrate**
- **Track B：model-fit evaluation**

其中 Track B 的正式计划见：

- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase1-model-fit-eval-plan.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase1-model-fit-eval-plan.md)

---

## 2. 为什么这次不是空中楼阁

### 2.1 后端落点是存在的

当前后端已经有：

- `skills`
- `skill_versions`
- `skill_market_listings`
- `skill_installs`
- `review_runs`
- `general_runs`
- `system_settings`

这意味着：

- Skill 顶层产品对象已有宿主
- Version 宿主已有
- 市场与安装链也已有
- 运行记录也已有

Phase 1 要做的不是造宿主，而是补 canonical fields。

### 2.2 前端落点也是存在的

当前前端已经有：

- `LaunchContract` 类型
- `SkillItem` / `SkillVersion` / `SkillRunConfigV2`
- `/my-skills`
- `/(admin)/skills`
- `SkillEditorPage`
- `InlineSkillEditor`

这意味着：

- canonical metadata 不是“数据库里有，前端没地方放”
- `launch_contract_json` 也不是“一个新概念没人认得”

Phase 1 前端的正确姿势是：

- 先把 canonical fields 接到类型与列表展示
- 不急着重构 Studio 壳

---

## 3. 本次 Phase 1 的关键取舍

## 3.0 为什么现在必须把 model-fit evaluation 收进 Phase 1

Phase 0 已经证明：

- schema 与 contract 是成立的
- 手工 `event_graph` + `bundle` + `golden seed` 的执行链是成立的

但 Phase 0 没有证明：

- 生产候选模型能从原始病例稳定生成 `patient_facts`
- 生产候选模型能稳定构造 `event_graph / episodes`

因此，如果把 model-fit evaluation 放到 Phase 2 以后再做，会出现一个很昂贵的风险：

- Track A 已把 canonical metadata、package substrate、接口契约都做好
- 结果到 Clinical runtime 落地时才发现目标模型在 `L2 event_graph` 根本不够稳

这就是为什么 model-fit evaluation 必须作为 **Phase 1 正式并行轨**，而不是评审通过后的旁支任务。

## 3.1 为什么不先上 `JSONB`

从 PostgreSQL 的角度，`JSONB` 是更理想的数据类型。  
但从当前代码现实看，Phase 1 先用 `TEXT` 更可实施。

原因：

1. 当前绝大多数结构化列就是 `TEXT`
2. helper 层与 service 层已经习惯做 JSON dump/load
3. 一次性把旧列和新列都迁到 `JSONB`，会把风险从“增量建模”升级成“全链路序列化改造”

所以 Phase 1 选择：

- **先保证对象模型落库**
- 不把“数据类型理想化”绑进同一轮改造

这个选择是务实的，不是妥协失败。

## 3.2 为什么不建统一 `skill_runs` 总表

V2 方案里我们一直强调统一 runtime metadata。  
但当前代码现实是：

- `review_runs` 承载 clinical case runner
- `general_runs` 承载 general runtime / workflow / deep-agent

如果在 Phase 1 强行合并成统一 `skill_runs`：

- 会碰运行链
- 会碰接口
- 会碰前端历史页
- 会碰审计逻辑

这会把 Phase 1 从“canonical model + package substrate”推成“runtime 重构”。

因此 Phase 1 的正确做法是：

- 先给 `review_runs` / `general_runs` 预留 `trace_json`
- 保留现有双表
- 等 Phase 4 再决定是否需要统一运行记录模型

## 3.3 为什么 `capability_family` 不单独建表

理论上，开放注册表最正统的做法是新建一张 registry table。  
但结合当前代码，Phase 1 不值得多开一个表。

原因：

1. registry 写频率极低
2. 平台已经有 `system_settings`
3. 前端 authoring 流程暂时也不需要复杂的 registry 管理界面

因此 Phase 1 用 `system_settings` 存：

- `capability_family_registry`

是更低成本、更贴合当前代码基线的选择。

## 3.4 为什么历史 skill 的 canonical fields 要允许为空

这是 Phase 1 可实施性的核心。

如果一上来就要求：

- 所有旧 Skill 必须补齐 `skill_kind`
- 所有旧 Version 必须补齐 `runtime_adapter`
- 所有旧 Version 必须补齐 `launch_contract_json`

那 Phase 1 会被历史数据清洗拖死。

正确做法是：

1. DDL 先加 nullable 列
2. backfill 只填高置信值
3. read path 缺失时 fallback 旧字段
4. 新建 / 新发布路径再强制 canonical 完整

这也是为什么本次 DDL 草稿明确采用“expand-only + nullable-first”。

---

## 4. 与现有代码的对接方式

## 4.1 数据库初始化层

承接文件：

- `backend/app/core/database_pg.py`

当前模式已经适合做本次改造：

- SQLAlchemy Core 表定义
- 后续增量 `ALTER TABLE ... IF NOT EXISTS`

因此 Phase 1 不需要引入新的 migration framework。

### 这意味着什么

- 实施成本低
- 风险集中在 schema 设计，不在迁移框架选择
- 但文档必须写得够清楚，不然 `database_pg.py` 会继续变成“补丁堆”

## 4.2 后端 schema 与服务层

承接文件：

- `backend/app/schemas/skills.py`
- `backend/app/services/skill_service.py`
- `backend/app/services/launch_contract_service.py`
- `backend/app/services/skill_run_router_service.py`

### 可实施性判断

完全可做，但必须遵守一条原则：

**读路径 canonical-first，写路径 dual-write。**

也就是说：

- 读 Skill 时：
  - 先读 `skill_kind` / `domain_engine` / `runtime_adapter`
  - 如果没有，再从 `execution_profile / runtime_mode / skill_scope` 推断

- 写 Skill / Version 时：
  - 新字段写入 canonical
  - 旧字段继续写，保证现有页面不炸

## 4.3 前端类型与页面

承接文件：

- `frontend/src/lib/api.ts`
- `frontend/src/app/my-skills/page.tsx`
- `frontend/src/app/(admin)/skills/page.tsx`
- `frontend/src/components/skill-editor/SkillEditorPage.tsx`
- `frontend/src/components/skill-editor/InlineSkillEditor.tsx`

### 可实施性判断

可实施，而且 Phase 1 前端改造可以非常克制。

最小改动只需要：

1. 扩展 TypeScript 类型
2. 列表页显示新 badge
3. launch contract 改为优先用后端返回值
4. Editor 先把 canonical fields 放进草稿态，不强制重做 UI 结构

这意味着 Phase 1 不会因为前端而被阻塞。

## 4.4 Track B 与当前代码的连接点

Track B 不是脱离当前代码单独做 benchmark，它直接建立在当前代码现实之上：

- `config.py` 当前默认模型仍是 `qwen3.5-27b`
- `extract_patient_facts.py` 的真实路径已直接调用 `MiniMax-M2.5`
- `llm/integration.py` 当前多处 `model_override="MiniMax-M2.5"`
- `derive_skill_views.py` 仍没有真正的 `event_graph` runtime

这意味着 Track B 的职责非常明确：

1. 确认 `MiniMax-M2.5` 这个现有 baseline 是否仍然最优
2. 确认 `qwen3.5-27b` 能否承接现有或未来任务
3. 确认 `qwen3.5-35b-a3b` 是否值得作为更高成本候选接入
4. 在真正开写 Clinical 自动化 runtime 前，先把 `L1 / L2 / L3b` 的自动化边界量化出来

---

## 5. Backfill 的现实难点

## 5.1 `skill_kind` 的旧数据回填不会 100% 精确

历史 skill 的现实情况是：

- 有些是 md-only
- 有些是 bundle
- 有些有 `bundle_root_path`
- 有些是 workflow

但这些信号并不总是干净一致。

因此我们在 DDL 草稿里故意采取保守策略：

- `workflow` 高置信识别
- 其余旧 skill 默认先回填 `package`
- 真正的 `prompt` 在新 authoring / import 流里显式写入

这不是不完美，而是 Phase 1 的正确风险控制。

## 5.2 `runtime_adapter` 的旧数据回填也只能做到高置信

高置信部分：

- `medical_strict -> clinical_case`
- `runtime_mode = workflow -> workflow`
- `runtime_mode = deep_agent -> deep_agent`

低置信部分：

- `general_flexible + default`

这类旧 skill 可能是：

- prompt skill
- default-mode package
- 工具型轻 bundle

Phase 1 先统一回成 `prompt`，是一个保守兼容策略。  
真正细分到 `tool_runtime`，要等 Phase 2 的 package pipeline 和 Package Studio 到位。

## 5.3 `output_object_types_json` 的旧数据回填带主观性

特别是 general default skill：

- 有的更像 `consult_answer`
- 有的更像 `artifact`
- 有的其实只是普通 text output

因此回填只能给一个保守初值。  
不能把它误当成“系统自动识别正确业务语义”。

---

## 6. 风险与化解

## 6.1 风险：旧字段与新字段长期双轨

这是最现实的风险。

如果 Phase 1 只是“加列”，但服务层不改成 canonical-first，最后会出现：

- 数据库里有新字段
- 实际运行仍只读旧字段
- 文档与实现继续分裂

### 化解

Phase 1 必须把以下规则写进实现计划：

1. 所有 Skill detail/list 接口改成 canonical-first
2. 所有 publish path 必须显式保存 `launch_contract_json`
3. 新建 Skill / Version 的 API payload 允许 canonical fields
4. 旧字段只作为 fallback，不再是主语义源

## 6.2 风险：trace 预留了，但没人写

如果只在表里加 `trace_json`，不规定兼容策略，后续会再次出现：

- `agent_trace_json`
- `workflow_trace_json`
- `retrieval_trace_json`
- `trace_json`

四套并存。

### 化解

Phase 1 不要求统一写入，但必须定一条过渡规则：

- 新实现优先写 `trace_json`
- 旧字段继续保留
- 读路径可以把旧字段映射成统一 trace view

## 6.3 风险：前端看得到新字段，但编辑流还写旧字段

### 化解

Phase 1 前端最低要求不是“全部 Studio 重构”，而是：

- 类型先支持
- 提交 payload 开始带 canonical fields
- 旧字段继续保底

只读不写会让 Phase 1 成为“展示层升级”，不是“对象模型升级”。

## 6.4 风险：Track A 做完了，Track B 没跟上

这是双轨执行最大的真实风险。

如果发生：

- `skills` / `skill_versions` / `skill_packages` 都已落库
- 前端也能看到 canonical badges
- 但 Track B 还没给出 recommendation memo

团队就很容易误以为“Phase 1 已经做完，可以直接进 Clinical 自动化实现”。

### 化解

必须明确：

- Track A 完成 != 整个 Phase 1 完成
- Track A 完成后，只能说明平台基座到位
- Clinical 自动化 runtime 是否能开写，要看 Track B 的 model-fit 结论

也就是说，Track B 不是附带任务，而是 **Clinical 自动化的 gate**

---

## 7. 对前端实现的具体影响

虽然 WP-7 主要是 schema / DDL，但这一步已经能明确前端第一批实现范围。

## 7.1 `api.ts`

需要补充的字段：

- `SkillItem.skill_kind?`
- `SkillItem.domain_engine?`
- `SkillItem.capability_family?`
- `SkillItem.domain_profile?`
- `SkillVersion.runtime_adapter?`
- `SkillVersion.launch_contract?`
- `SkillVersion.output_object_types?`

### 为什么这一步很稳

因为：

- 前端已经有 `LaunchContract`
- 只是新增字段，不会破坏旧调用

## 7.2 列表页

Phase 1 最小 UI 目标：

- `/my-skills` 显示 canonical badges
- `/(admin)/skills` 显示 canonical badges

显示顺序建议：

1. `skill_kind`
2. `domain_engine`
3. `runtime_adapter`
4. `capability_family`
5. 旧 `execution_profile` / `runtime_mode` 降级为兼容信息

## 7.3 Editor

Phase 1 不重做 Skill Studio，但要开始容纳 canonical fields：

- 在 Editor state 中增加：
  - `skill_kind`
  - `domain_engine`
  - `capability_family`
  - `domain_profile`
  - `launch_contract`

前端提交时：

- 同时发 canonical fields 和旧字段

---

## 8. 实施顺序建议

### 8.1 先做数据库与服务层，再做前端可视化

推荐顺序：

1. `database_pg.py` 加表加列
2. backfill 脚本
3. `skill_service` / `launch_contract_service` canonical-first
4. API schema 扩展
5. `api.ts` 扩展
6. 列表页 badge 接入
7. Editor 草稿态字段接入

### 8.2 并行启动 Track B

推荐与 8.1 并行启动以下工作：

1. 冻结模型评测协议
   - L2 runtime shape
   - 三个模型的 canonical model string
   - gateway 可达性
   - `patient_facts gold`
2. 跑 `L1 / L2 / L3b` 评测
3. 产出 recommendation memo

也就是说：

- 数据库 / 服务层 / API / 前端类型可以继续推进
- 但 Clinical runtime 的默认模型、L2 自动化方式、以及小模型是否允许直接 end-to-end 跑 review，必须等 Track B 结论

### 8.3 不要在 Phase 1 提前做的事

不要把这些绑进同一轮：

- Package Studio 完整 UI
- Clinical Studio 完整 UI
- runtime adapter 全面重构
- general / clinical 统一 run table
- 旧字段删除

这些都属于后续 Phase。

---

## 9. Phase 1 通过的实际标准

从“可实施性”角度，Phase 1 完成时应达到：

1. 数据库里已有 canonical fields 与 `skill_packages`
2. 新创建的 skill/version 可以显式写 canonical fields
3. 历史 skill 不补齐也不会坏
4. 前端能读到并展示 canonical metadata
5. `launch_contract_json` 已成为持久化字段，而不是纯推断结果
6. 已完成 model-fit evaluation，并形成 recommendation memo
7. 已明确 Clinical 自动化 runtime 的模型边界与 L2 自动化策略
8. 后续 Phase 2/3/4 不需要再回头改 Phase 1 的表骨架

如果做不到第 8 条，说明 Phase 1 仍然只是“补丁式加列”，而不是正确的基座。  
如果做不到第 6 / 7 条，则说明 Track A 做完了，但 Track B 没有完成，整个 Phase 1 还不能算真正收口。

---

## 10. 一句话结论

Phase 1 之所以现在可以做，不是因为我们已经把后面的所有问题都想完了，而是因为：

**Phase 0 已经证明 schema 能表达真实业务样板，而当前代码也已经提供了足够稳定的宿主表、服务层和前端类型，让我们用增量方式把 canonical model 接进去。**

但这只解释了为什么 **Track A 可以现在做**。  
Phase 1 作为完整执行包之所以成立，还因为：

**Track B 会在同一阶段内回答：`Qwen3.5 27B / 35B / MiniMax 2.5` 到底谁适合做生产候选，以及 Clinical 自动化究竟能安全跑到哪一层。**
