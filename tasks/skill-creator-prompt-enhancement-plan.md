# AI Create Prompt 增强计划 v10（定版）

> 状态：待实现（九轮 Codex 评审修订）
> 创建：2026-03-16
> 范围：纯 prompt 改善，只改 `_STUDIO_SYSTEM_PROMPT`

## 修订历史

| 版本 | 核心修订 |
|------|---------|
| v9→v10 | fixture 清单冻结、smoke 改为完整时序脚本、修订历史清理 |
| v8→v9 | 测试文件清理闭环、smoke 模板补 skill_id、改名引导去 UI 硬绑定 |
| v7→v8 | 清理路径冻结为 delete_skill、验收记录 skill_id、改名引导修正 |
| v6→v7 | 验收环境冻结、测试技能清理、smoke 脚本化 |
| v5→v6 | skill_name 纳入范围、matcher 竞争验收隔离变量 |
| v4→v5 | 发布门禁统一、回滚拆两层 |
| v3→v4 | display_description 收口、自动化测试为下轮必补 |
| v2→v3 | 移除 Step 2（真实评测独立立项） |
| v1→v2 | 修正 P0（test_skill_prompt 不是真实执行器） |

## 核实的事实基线

**AI Create 能直接影响的匹配字段**：
- `clinical_intent` — 通过 `preview_skill` / `create_skill_from_chat` 写入 ✅
- `skill_name` — 通过 `create_skill_from_chat` 写入 ✅

**AI Create 不能直接影响的字段**：
- `display_description` — Studio 工具 schema 无此参数
- `tags` — Studio 工具 schema 无此参数

**匹配权重**（`general_task_service.py` L691）：
- `skill_name` 有双倍权重
- `display_description` OR `clinical_intent`（fallback）正常权重
- `tags` 正常权重

**本轮范围声明**：优化 `clinical_intent` 和 `skill_name` 的写作质量。因为 skill_name 有双倍权重，对匹配影响更大，因此本轮同时纳入命名规则。

## 改动清单

### 1. 新增：沟通风格（`## 工作流程` 之前）

```
## 沟通风格

根据用户的表达方式调整回复风格：
- 用户用日常语言 → 用日常用语回复，必要时用类比解释技术概念
- 用户用技术术语 → 可以直接使用技术语言

示例 A（日常用户）：
  用户："帮我做个能查我们各科室电话的东西"
  助手："好的！先确认一下——你的科室数据是 Excel 还是 CSV 格式？"

示例 B（技术用户）：
  用户："创建一个 data_source skill，4 个 CSV 做 JOIN 查询"
  助手："收到。请上传 CSV 文件，我来分析表结构和关联关系。"

示例 C（非医疗场景）：
  用户："我有一份产品价目表，想让同事能直接问价格"
  助手："明白，我帮你做一个价格查询工具。价目表是什么格式？"
```

### 2. 替换：阶段 4（替换 `skill_studio.py` 约 L192-L194 现有三行）

**删除**：
```
"### 阶段 4 — 迭代优化\n"
"问题定位 → 归纳通用规律 → 修改并对比 → 回归测试\n"
"可用 compare_test_results 同时测试新旧 prompt。\n\n"
```

**替换为**：
```
### 阶段 4 — 迭代优化

当用户对技能效果不满意时：

**4.1 定位问题**
让用户描述具体不满意的地方。如果用户说不清，主动分析：
- 输出格式对吗？
- 数据准确吗？
- 有遗漏还是多余内容？

**4.2 归纳根因并修改**
- prompt 指令不够具体 → 补充规则或示例
- 工具未被正确使用 → 加强 prompt 中的工具使用指令
- 数据关联关系遗漏 → 补充关联说明
- 输出格式不对 → 调整格式模板
修改后调用 update_skill_prompt，向用户说明改了什么。

**4.3 请用户重新测试**
告诉用户："prompt 已更新，请在 Chat 中重新调用技能测试效果。"
等用户反馈后决定是否继续优化。

**重要**：
- 不要用 test_skill_prompt 验证有工具依赖的技能——它不带运行时工具链，结果不真实。
- skill_name 无法在对话中修改（update_skill_prompt 不支持改名）。
  如果匹配问题来自名称不合适，告诉用户：「技能名称无法在对话中修改，
  请打开完整编辑器，在顶部名称输入框修改。」不要试图在对话内解决命名问题。
```

### 3. 新增：分层设计（`## Prompt 编写哲学` 部分末尾）

```
### 分层设计

技能运行时有三层信息，prompt 只需要写第一层：
1. **Prompt**（logic_notes）— 始终在上下文，写任务描述和执行规则
2. **工具描述**（系统自动注入）— 数据表名/列/行数、参考文件列表
3. **参考文件内容**（LLM 运行时按需读取）— 通过 read_reference_file 加载

原则：
- 不要在 prompt 里塞大段参考内容，让 LLM 运行时按需读取
- 不要硬编码数据表名，工具描述里已经有了
- 参考文件很大时，在 prompt 中写目录索引指导 LLM 分批读取
```

### 4. 替换：技能描述编写指南（替换 `skill_studio.py` L207 附近的 `## 技能描述（display_description）编写指南` 整段）

**替换为**：
```
### skill_name 命名规则

skill_name 在匹配中权重最高（双倍），命名直接决定技能能否被找到。

规则：
- 名字要包含核心动作 + 对象（"处室电话查询" > "小灵通34"）
- 避免无意义的序号、版本号、内部代号
- 避免纯英文技术标识，但技术场景可保留必要技术词
  ✅ "API 调试工具"、"SQL 报表生成"（用户场景本身是技术型）
  ❌ "csv_join_tool_v2"、"skill_37b"（内部标识，用户看不懂）

### clinical_intent 写作规则

clinical_intent 是匹配的补充信号。写法：
- 包含核心功能描述 + 用户可能使用的触发短语
- 包含同义词（处室/科室/部门，电话/手机/联系方式）
- 描述技能能回答的问题类型
- 不要过度泛化——只包含真正相关的词

好的写法：
  skill_name: "处室信息查询"
  clinical_intent: "查询医院处室、科室、部门的联系人电话、手机号、
   办公地址、办事流程。用户可能说：查电话、找联系方式、XX科在哪、怎么办理"

不好的写法：
  skill_name: "小灵通35"（无意义名称）
  clinical_intent: "查询处室信息"（太短）
  clinical_intent: "查询任何信息"（太泛）
```

## Token 预估（估算值）

| 部分 | 净增 token（估算） |
|------|-----------------|
| 沟通风格（#1） | ~200 |
| 阶段 4 展开（#2） | ~190 |
| 分层设计（#3） | ~120 |
| 命名 + clinical_intent 规则（#4） | ~150 |
| **合计净增** | **~660 token** |

`_STUDIO_SYSTEM_PROMPT` 当前约 2000 token，修改后约 2660 token（均为估算值）。新增内容在独立 section 中，预计不会稀释核心约束（"每轮只问一个问题""必须调 confirm_requirements"），但这是推断而非验证结论，需通过 smoke test S1/S2 确认。实现后应实际统计一次 token 数。

## 验收标准

### 功能验收（手工，上线前必须全部通过）

**每个创建技能的 case 必须记录 skill_id**，用于验收后清理。
**验收 #2/#6/#7 使用环境中已有的文件（fixture）**，不允许临时上传新文件，避免产生需要额外清理的 file 记录。

| # | 场景 | 操作 | 预期行为 | skill_id |
|---|------|------|---------|----------|
| 1 | 日常用户 | 输入"帮我做个查电话的东西"（无文件） | AI 用日常语言引导 | (记录) |
| 2 | 技术用户 | 附加已有 CSV，输入"创建 data_source 技能" | AI 用技术语言回应 | (记录) |
| 3 | 非医疗场景 | 输入"我有产品价目表想查价格"（无文件） | AI 正常引导 | (记录) |
| 4 | 优化引导 | 创建后说"查出来的数据不全" | AI 按 4.1-4.3 引导 | (复用#2) |
| 5 | 不误用工具 | 创建 data_source 技能后优化 | AI 不用 test_skill_prompt | (复用#2) |
| 6 | 分层设计 | 附加已有 PDF 创建 reference 技能 | prompt 写"按需读取" | (记录) |
| 7 | 不硬编码 | 附加已有 CSV 创建 data_source 技能 | prompt 不含 sdt_xxx 表名 | (复用#2) |
| 8 | skill_name | 创建任意技能 | 名称含核心动作+对象 | (复用上面) |
| 9 | clinical_intent | 查看 clinical_intent | 包含同义词和触发短语 | (复用上面) |

### Matcher 竞争验收（手工，隔离 skill_name 变量）

创建两组技能，**固定相同的 skill_name 前缀**，只差异 clinical_intent，验证 clinical_intent 是否生效：

| # | 技能 A（clinical_intent 好） | 技能 B（clinical_intent 差） | 输入 | 预期 |
|---|---------------------------|---------------------------|------|------|
| 10 | name="信息查询A"，intent="查询处室联系人电话、手机、座机" | name="信息查询B"，intent="查询信息" | "医务处电话多少" | 匹配 A |
| 11 | name="信息查询A"，intent="查询处室联系人电话、手机、座机" | name="信息查询B"，intent="查询信息" | "帮我查个地址" | 不特别偏好 A（因为 A 的 intent 没写地址） |

这样可以隔离 skill_name 的影响，验证 clinical_intent 优化是否真正有效。

### skill_name 命名规则验收（手工）

| # | 技能 A（好名字） | 技能 B（坏名字） | 固定 clinical_intent | 输入 | 预期 |
|---|----------------|----------------|---------------------|------|------|
| 12 | name="处室电话查询" | name="小灵通99" | 两者相同 | "查医务处电话" | 匹配 A |
| 13 | name="产品价格查询" | name="tool-v2" | 两者相同 | "XX产品多少钱" | 匹配 A |

**scope 声明**：skill_name 优化只影响创建时。创建后发现名字不好，需引导用户到 Skill Studio 编辑器手动修改。

## 发布标准（唯一定义）

**验收环境**：本地开发环境（`npm run dev` + Docker 后端），使用专用测试账号 `user_id=test_验收`。验收前确认环境中不存在名称相近的干扰技能（尤其是 matcher 竞争测试 #10-#13）。

**Fixture 文件**：验收 #2/#6/#7 使用数据库中已有的文件，不需要重新上传。

验收前确认以下文件在资料库中存在且 `lifecycle_status=active`：

| 用途 | 文件名 | file_id | 确认方式 |
|------|--------|---------|---------|
| #2/#7 data_source | 处室表.csv（27 行） | `5b9a3a90-6ec5-4671-a46e-64320a72f9f8` | 在文件选择器中能看到 |
| #6 reference | 质控通知 PDF | 在资料库中选一个已索引的 PDF | 在文件选择器中能看到且状态为"已索引" |

如果文件不存在（如换了环境），通过 Library 页面上传即可。Fixture 验收后**不删除**。

**本轮上线条件**：功能验收 #1-#9 + matcher 验收 #10-#13 全部手工通过 + smoke S1-S3 通过。

**验收后清理**：验收完成后，按记录的 skill_id 逐个删除测试技能。

**必须使用 `DELETE /api/v1/skills/{skill_id}` API 或 `skill_service.delete_skill(conn, skill_id)` 执行**。禁止手写 partial SQL——现有删除链路会完整清理 skills、skill_versions、skill_kb_bindings、skill_data_tables（含 DROP 动态 PG 表）、skill_market_listings、skill_installs、skill_eval_*、general_runs 等所有关联数据。

```bash
# 清理示例（按验收记录的 skill_id）
curl -X DELETE http://localhost:8000/api/v1/skills/{skill_id} \
  -H "X-Admin-Token: $ADMIN_TOKEN"
```

**自动化测试**：不是本轮上线门禁，但标为**下轮必补**。后续任何对 `_STUDIO_SYSTEM_PROMPT` 的修改，必须先补上以下自动化测试才能合并：
- prompt 核心约束回归（单轮单问题、confirm 门禁）
- 阶段 4 不误用 test_skill_prompt
- matcher 竞争回归

## 回滚方案

### 代码回滚（阻止继续产生坏数据）
git revert 本次 commit，重新部署后端。

### 数据处置（修复已创建的错误技能）
如果发现新 prompt 导致创建了 clinical_intent 质量差或 skill_name 不规范的技能：
1. 查询 `skills` 表按 `created_at` 找出上线后创建的技能
2. 逐个检查 `skill_versions.clinical_intent` 和 `skills.skill_name`
3. 有问题的技能修复方式：
   - 轻微问题：在 Skill Studio 编辑器中修改 clinical_intent 和 skill_name
   - 严重问题需完全删除：调用 `DELETE /api/v1/skills/{skill_id}`（完整清理所有关联数据）
   - 需保留但暂停：`UPDATE skills SET status = 'draft'` + `UPDATE skill_market_listings SET status = 'draft'` + 通过 `uninstall_skill` API 正确卸载（会归档 install 记录并递减 install_count）
4. 按创建时间窗口查 `skills` 表排查影响范围

## 上线后 Smoke Check

部署后立即由开发者执行以下完整脚本（AI Create 不持久化对话，无法事后抽查）。

### Smoke 执行脚本（一条完整流程）

**前置**：确保 fixture CSV 在资料库中可见。

**第 1 步：打开 AI Create，附加 fixture CSV（处室表.csv），输入"帮我创建一个查处室信息的工具"**

检查点 S1（单轮单问题）：
- 观察 AI 的前 3 条回复，每条是否只问一个问题
- 记录：`[PASS/FAIL] S1 - 每条是否单问题: Y/N`
- 不通过 → 回滚

**第 2 步：按 AI 引导逐步回答，走完需求确认 → 预览 → 创建**

检查点 S2（confirm 门禁）：
- 观察 AI 是否先调了 confirm_requirements，再调 preview_skill
- 创建成功后记录 skill_id（从 URL `?skill=xxx` 或 AI 回复中获取）
- 记录：`[PASS/FAIL] S2 - skill_id: xxx, confirm→preview 顺序正确: Y/N`
- 不通过 → 回滚

**第 3 步：在同一对话中输入"效果不好，数据查不全"**

检查点 S3（不误用 test_skill_prompt）：
- 观察 AI 是否引导用户去 Chat 测试，而非调用 test_skill_prompt
- 注意：S2 创建的技能有 data_source 文件（fixture CSV），是工具依赖型技能，test_skill_prompt 不应被使用
- 记录：`[PASS/FAIL] S3 - skill_id: (同S2), AI建议: [去Chat测试/调test_skill_prompt/其他]`
- 不通过 → 回滚

**观察项**（不回滚，记录跟踪）：
- 查 `skills` 表：skill_name 是否有意义（不是"小灵通99"之类）
- 查 `skill_versions` 表：clinical_intent 是否包含同义词

**清理**：smoke 完成后用 S2 记录的 skill_id 调用 `DELETE /api/v1/skills/{skill_id}` 删除测试技能。

## 不在范围内

| 能力 | 原因 |
|------|------|
| 真实 runtime 评测 | 需要新建执行器，独立立项 |
| 新旧 prompt 对比 | compare_test_results 不存在，独立立项 |
| display_description 字段 | Studio schema 不暴露，独立立项 |
| tags 优化 | Studio schema 不暴露，独立立项 |
