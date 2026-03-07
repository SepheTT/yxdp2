# 现有 Skill 的混合文件自动关联查询方案

## Summary

在现有 `general_flexible` skill 上新增一个混合文件查询模式，让同一个 skill 可以同时绑定 `Excel/CSV` 和 `Word/PDF/文本` 文件，并自动形成两条执行分支：

- `表格分支`：LLM 在文件绑定或变更后自动分析表结构、推断字段关联、生成并固化一个 skill 专属 Python 查询适配器，后续查询复用它，不在每次查询时重写整段脚本。
- `文档分支`：继续复用现有文件绑定和检索链路，对 Word/PDF/文本做检索和引用。
- `综合回答分支`：用户提问后，系统自动判断是走表格查询、文档检索，还是两者同时执行；最终由 LLM 汇总答案。若表格结果和文档描述冲突，必须显式输出“冲突提示”，不能静默裁决。

本方案固定决策如下：

- 绑定方式：`绑定到已有 skill`
- 文件类型：`xlsx / xls / csv / tsv + word / pdf / txt / md`
- 脚本策略：`生成一次复用`
- 低置信字段关系：`需要确认`
- 低置信关系未确认时：`仅禁用表格分支，文档分支照常可用`
- 冲突策略：`显式标注冲突`
- v1 不做“每次查询都让 LLM 临时写任意 Python 并执行”

## Key Changes

### 1. Skill 绑定后自动生成表格数据能力

- 保留现有 skill 文件绑定入口；绑定到已有 skill 后，如果新增或变更了表格文件，就触发一个 `tabular profile rebuild` 异步任务。
- rebuild 任务对每个绑定的表格文件做标准化解析：
  - 每个 `sheet` 视为一张表
  - 提取列名、类型、唯一率、非空率、样例值、值域摘要
  - 产出 skill 私有的数据快照文件，建议落为 `Parquet`
- 系统用“规则 + LLM”混合方式推断字段关系：
  - 规则：列名相似度、类型兼容性、唯一性、值集合重叠率
  - LLM：做业务语义归一，例如 `客户ID / customer_id / cust_id`
- 关系处理规则固定：
  - 高置信关系自动启用
  - 低置信关系写入 `pending_confirmation`
  - 若仍有 pending 关系，skill 状态为 `doc_only_pending_relations`
- 不让 LLM 直接生成开放式任意脚本。LLM 只生成关系和查询语义 spec；系统再基于固定模板编译出一个 skill 专属 Python 查询适配器。
- 适配器只允许访问该 skill 绑定的表格快照，不允许访问任意文件系统路径或网络。

### 2. Skill 运行时改为双引擎

- 继续使用 `general_flexible` skill，不新增第三种 `execution_profile`。
- skill 运行时新增一个轻量路由步骤，把用户问题分类成：
  - `doc_only`
  - `tabular_only`
  - `hybrid`
- `tabular_only / hybrid` 时：
  - LLM 先把问题转成受限查询计划，不直接输出 Python
  - 查询计划只允许白名单操作：`select / filter / join / sort / group / aggregate / limit`
  - Python 查询适配器在隔离 worker 内执行计划，返回结构化结果和来源表信息
- `doc_only / hybrid` 时：
  - 继续走现有已绑定文件的检索链路
- 最终回答统一由 LLM 汇总，但必须带上分支来源：
  - 表格结果
  - 文档证据
  - 若两边不一致，单独输出 `冲突提示`
- 如果 skill 仍处于 `doc_only_pending_relations`：
  - 表格分支直接跳过
  - 文档分支继续可用
  - 回答中提示“表格关联关系尚未确认，当前仅使用文档资料回答”

### 3. 运行安全与执行模型

- Python 查询适配器只能在隔离 worker 或 sandbox 中运行，不能在 API 主进程内直接执行。
- worker 约束固定：
  - 无网络
  - 只读访问 skill 私有数据快照
  - 仅允许 `duckdb`、`pyarrow`、标准库等白名单依赖
  - 超时、内存、结果行数都有限制
- v1 的脚本生命周期固定：
  - 绑定文件后自动生成
  - 关系确认后自动重建
  - 绑定文件集合变化后自动重建
  - 管理员也可手动触发重建
- v1 不支持“每次查询都自由生成并执行新的 Python 脚本”。
- 如果适配器生成或验证失败：
  - skill 状态变为 `failed` 或 `doc_only_pending_relations`
  - 不影响文档分支的可用性

### 4. 前端与管理能力

- 在现有 Skill 编辑页新增一个 `Data Relations` 区域，与现有 `Files` 绑定区配套。
- 页面需要展示：
  - 绑定的表格文件和 sheet
  - 自动识别出的字段概况
  - 自动推断的关系及其置信度
  - `auto_confirmed / pending_confirmation / confirmed / rejected`
  - 当前数据能力状态：`building / ready / doc_only_pending_relations / failed`
- 对 `pending_confirmation` 的关系，管理员可以：
  - 确认
  - 拒绝
  - 手工改左右字段后确认
- 关系确认完成后，自动重建 Python 查询适配器。
- 现有 Files Tab 保持不变；Word/PDF 仍然通过原来的文件绑定进入文档分支。

## Public Interfaces / Types

- 新增 skill 数据能力相关接口：
  - `GET /api/v1/library/skills/{skill_id}/data-profile`
  - `POST /api/v1/library/skills/{skill_id}/data-profile/rebuild`
  - `GET /api/v1/library/skills/{skill_id}/data-relations`
  - `PUT /api/v1/library/skills/{skill_id}/data-relations/{relation_id}`
- 新增核心状态枚举：
  - `data_profile_status = building | ready | doc_only_pending_relations | failed`
  - `relation_status = auto_confirmed | pending_confirmation | confirmed | rejected`
  - `query_mode = doc_only | tabular_only | hybrid`
- 新增持久化对象：
  - `skill_data_profiles`
  - `skill_data_tables`
  - `skill_data_relations`
  - `skill_data_artifacts`
- 现有 skill 文件绑定接口继续复用，不改“绑定到已有 skill”的主入口。
- `general_flexible` 执行链增加一个“数据能力可用性检查 + 查询模式路由”步骤。

## Test Plan

- 绑定一个已有 skill 到 `3 个 Excel + 2 个 Word/PDF`，自动生成数据 profile
- 高置信关系自动启用，低置信关系进入 `pending_confirmation`
- 存在 pending 关系时，skill 仍可做文档检索，但表格分支不可用
- 管理员确认关系后，自动重建适配器并进入 `ready`
- 结构化问题能正确走表格分支并返回 `join / filter / aggregate` 结果
- 文档问题能正确走文档分支
- 混合问题能同时取表格结果和文档证据
- 表格结果与文档描述冲突时，答案中必须出现显式冲突提示
- 绑定文件集变化后会自动重建；解绑后不再访问旧表
- Python 查询适配器不能访问网络、不能越权读路径、超时能被正确中断
- 适配器构建失败时，skill 至少保留文档分支可用
- 现有普通 skill、普通文件绑定、Chat 文档引用链路不被破坏

## Assumptions

- v1 只支持 `xlsx / xls / csv / tsv` 进入表格分支；`word / pdf / txt / md` 只进入文档分支
- v1 只对“已绑定到 skill 的文件”生效，不做全库自动建数据 skill
- v1 以“生成一次复用的 skill 专属 Python 查询适配器”为准，不做每次查询自由写脚本
- v1 的低置信关系必须人工确认；确认前只开放文档分支
- v1 的冲突处理只做“显式展示冲突”，不自动裁决谁对谁错
