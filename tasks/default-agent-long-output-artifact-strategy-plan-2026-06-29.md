# Default Agent 长输出「短答案 + Artifact」改造计划

## 结论

应该做，但不应该把它当成前端去重的延伸。前端 PR1-5 解决的是「读模型整合 + exact duplicate 兜底」；真正让 Default Agent 像 AgentScope 那样把内容分层展示，需要生产者在同一 turn 明确表达：

- `assistant text`：短答案，告诉用户完成了什么、完整内容在哪里。
- `tool_result.output`：仍保留完整内容，用于回放、面板、调试和兼容。
- `session_artifacts`：持久产品对象，承载完整长表、报告、文档。
- `tool_result metadata`：声明本次是 `summary_plus_artifact`，允许前端在有可见入口时自动打开。

第一版只做 Default Agent 普通 Chat，不碰 DB schema、证据/审计、不引入持久化 blocks，不做语义块。

## 当前事实

真实 smoke 三组结果：

| session_id | assistant text | tool output | exact | artifact |
| --- | ---: | ---: | --- | --- |
| `76ad61fa-4ee6-4ba7-9dcc-9a336ab03ba2` | 2000 | 5748 | false | `markdown / __output__` |
| `6b62da84-9617-444a-9bd3-f3811a51639c` | 1055 | 1055 | true | `text / __output__` |
| `eebc121f-02ef-4866-b0fc-f20df55aa50a` | 409 | 409 | true | `text / __output__` |

含义：

- PR4/PR5 的 exact-only 规则是安全的：非 exact 不抑制、不自动打开；没有可见入口时也不抑制。
- 真实长表场景主要失败在生产侧：Default Agent 最终仍把长内容写成 assistant text，所以气泡被长表撑满。
- 当前模型经常把「Markdown 表格」输出成 TSV/纯文本，不能只靠 `markdown > 500` 入口。

代码事实：

- `backend/app/api/v1/chat.py:2185-2214` 从 `general_runs.output` 取 `user_visible_output`，并覆盖 `tool_result_data["output"]` 为完整输出。
- `backend/app/api/v1/chat.py:2222-2236` 把该输出桥接为 `session_artifacts`，并将 `artifact_metas` 写回 `tool_result_data`。
- `backend/app/api/v1/chat.py:2257-2264` 又把 `user_visible_output[:2000]` 写成最终 assistant text 并 SSE 给前端。这就是长表进答案气泡的直接来源。
- `backend/app/services/chat_inline_artifact_service.py:342-371` 已会把无文件的长输出落成 `__output__` artifact，`len(output_text) > 200` 即可成为持久 artifact。
- `frontend/src/lib/run-skill-artifacts.ts:250-264` 目前只给 `markdown > 500`、显式 artifact HTML、stored HTML/SVG 构建面板入口；长 `text` artifact 没入口。
- `frontend/src/lib/messageBlocks.ts:247-283` 目前 primary artifact auto-open 依赖已有 `PrimaryArtifactEntry`，而 PR5 只在 duplicate text 被实际 suppress 后设置 auto-open entry。

## 目标体验

用户问「列出所有药品」这类长结构化输出时：

1. 聊天气泡只显示短答案，例如：  
   「已生成完整药品清单，共 80 行，已保存为 Artifact。可在右侧面板查看、复制或编辑。」
2. tool card 里保留「在面板中打开」入口。
3. live turn 可以自动打开右侧 Artifact 面板。
4. 刷新/历史回放不自动打开，但入口仍可见，全文可达。
5. `tool_result.output` 和 artifact 内容仍保存完整，不靠短答案承载完整结果。

## 非目标

- 不改 `chat_messages` / `session_artifacts` schema。
- 不把 blocks 持久化。
- 不碰 findings/evidence/audit/guardrails。
- 不做前端 Markdown 表格解析器。
- 不尝试识别所有「改写式重复」。
- 不让前端凭正文语义猜 summary/evidence/table。

## 分期任务

### PR A：让长 text 输出也有可见 artifact 入口

目的：先保证「短答案 + artifact」不会导致全文不可达。

改动：

- 在 `frontend/src/lib/run-skill-artifacts.ts` 的 `buildRunSkillPanelData()` 增加 text 分支：
  - 条件：`parsedResult.output_format === "text"`。
  - 更新 `RunSkillPanelData.type`，从 `"html" | "markdown" | "svg"` 扩为 `"html" | "markdown" | "svg" | "text"`；`ArtifactPanelData` 已支持 `"text"`。
  - 必须有 `artifact_metas[0].artifact_id`，且 first meta 与该输出一致：`source_type === "job_run"`、`content_type === "text"`、`artifact_id` 为非空字符串。
  - `parsedResult.artifacts` 必须为空或不存在，避免有 competing file artifacts 时把 first meta 误当主 text 输出。
  - `parsedResult.output.length > 500` 或行数超过阈值。
  - 返回 `ArtifactPanelData`：`type: "text"`, `language: "text"`, `code: parsedResult.output`。
- 保持 `AgentActivityCard` 和 `defaultAgentActionSlot` 原路径，不改视觉结构。
- 关键边界：`buildRunSkillPanelData()` 是 `run_skill` 和 `default_agent` 共享函数。新增 text panel entry 只允许增加手动可见入口，不得扩大现有 `run_skill` 自动打开范围。
  - 推荐实现：拆成 `buildRunSkillPanelData()`（manual entry 可用）和 `buildRunSkillAutoOpenPanelData()`（仅保留旧 html/svg/markdown auto-open 语义），或给 `openRunSkillArtifact()` 增加显式选项 gate。
  - `default_agent` 后续 producer-signal auto-open 走 PR C，不复用 `run_skill` 旧自动打开路径。

验收：

- exact text output + text artifact：显示「在面板中打开」。
- 没有 `artifact_metas`：不显示入口。
- 多 meta、空 artifact_id、meta 非 `job_run/text`、存在 competing `artifacts[]`：不显示 text panel entry。
- 短 text output：仍按普通结果展示，不额外面板化。
- `run_skill` 长 text 输出不会因为 PR A 自动弹出面板，除非后续明确改变产品策略。
- 现有 markdown/html/stored artifact 行为不变。

### PR B：Default Agent 后端生成短答案，但保留完整 tool output

目的：从生产源头避免长内容进入 assistant text。

新增纯函数，建议放在 `backend/app/api/v1/chat.py` 或拆到小 helper：

```python
def project_default_agent_answer(
    *,
    user_visible_output: str,
    tool_result_data: dict,
    artifact_metas: list[dict],
) -> dict:
    ...
```

规则：

- 只有同时满足以下条件才投影：
  - `tool_result_data["output"]` 是完整输出。
  - 有且仅有一个 primary `artifact_metas`。
  - 输出达到长输出阈值：例如 `len >= 1200` 或 `line_count >= 18`。
  - 输出格式是 `markdown` / `text` / `html`，且前端可产生面板入口。
- 投影后：
  - 不改 `tool_result_data["output"]`，仍保存完整内容。
  - 不改 artifact 内容。
  - `assistant text` 改为确定性短答案，不做临床结论扩写。
  - 给 `tool_result_data` 增加 metadata，例如：

```json
{
  "answer_projection": {
    "mode": "summary_plus_artifact",
    "primary_artifact": true,
    "auto_open": true,
    "reason": "long_structured_output"
  }
}
```

调用点必须精确：

- 在 `backend/app/api/v1/chat.py` 的 `_handle_default_agent_turn()` 中，只能放在 `bridge_run_artifacts_to_session()` 已返回 `_metas`、并且 `_metas` 已写回 `tool_result_data["artifact_metas"]` 之后。
- 必须放在 `tool_result_json = json.dumps(tool_result_data, ensure_ascii=False)` 和 `summary = ...` 之前。
- 原因：短写判定依赖真实 artifact meta。缺 meta / 多 meta / meta 与 output 不匹配时，必须回退为当前全文 summary 行为，不能先短写再期望后续补 meta。

短答案 v1 不调用 LLM，避免新成本和幻觉：

```text
已生成完整结果（约 {line_count} 行 / {char_count} 字），已保存为 Artifact。请在面板中查看完整内容。
```

验收：

- 80 药长表：assistant text 变短，`tool_result.output` 仍是完整表。
- artifact 仍是 `job_run / __output__`。
- 缺 artifact meta：绝不短写，继续原样显示全文。
- 多 artifact：绝不短写，避免选错主 artifact。
- 错误/warnings/cancel badge 不被短写吞掉。

### PR C：前端按生产者信号自动打开主 artifact

目的：短答案已经没有重复正文，不能再依赖 PR5 的 duplicate suppression 触发 auto-open。

改动：

- 在 `messageBlocks.ts` 解析 `tool_result_data.answer_projection`。
- 当 `mode === "summary_plus_artifact"` 且 `auto_open === true` 时，标记 tool block 的 primary artifact entry 为 producer-selected。
- `ChatView.tsx` auto-open 新增入口：
  - 必须已经实际渲染可见「在面板中打开」入口。
  - 必须是 live turn，不是 history replay。
  - 必须 hydrated。
  - 当前 artifact panel 未打开。
  - 用户本轮没有手动关闭/切走 artifact panel。
  - 每个 `toolCallId` 只自动打开一次。

关键约束：

- auto-open 仍不能作为唯一可达路径。
- 若入口没渲染，绝不 auto-open，也不隐藏任何正文。
- 没有 producer signal 时，保留 PR5 当前 exact duplicate 触发路径。

验收：

- 短答案 + producer signal + 可见入口：live turn 自动打开。
- history reload：不自动打开，但入口可见。
- 用户关闭过 panel：不自动打开。
- 入口未生成：不自动打开。
- near-dup 旧场景：不因为有 artifact 就自动打开。

## 测试矩阵

后端单元测试：

- `project_default_agent_answer` 长输出 + 单一 meta → 返回短答案 + projection metadata。
- 短输出 → 不投影。
- 缺 meta / 多 meta → 不投影。
- text / markdown / html 输出分别覆盖。
- warnings/error/cancel 相关字段保留。
- `tool_result_data["output"]` 不被替换成短答案。

前端单元测试：

- `buildRunSkillPanelData` 对长 text + meta 返回 `type: "text"`。
- `RunSkillPanelData.type` 包含 `"text"`，不靠类型绕路。
- text 无 meta、多 meta、空 artifact_id、meta 非 `job_run/text`、有 competing `artifacts[]`、短 text 不生成 panelData。
- `run_skill` 长 text 不因 text panel entry 扩大旧 auto-open 路径。
- `answer_projection.auto_open` 只在 visible entry 已产生后触发。
- history replay / user dismissed / panel already open gates 继续有效。
- 旧 exact duplicate suppression 测试继续通过。

真实 smoke：

- 用 default 用户创建新 session。
- prompt：列出 80 个常见药品，输出长表。
- 验证 DB：
  - `assistant text` 是短答案。
  - `tool_result.output` 是完整长内容。
  - `session_artifacts` 有单一 `__output__` artifact。
- 验证 UI：
  - 气泡不显示完整长表。
  - tool card 有「在面板中打开」。
  - live turn 自动打开 artifact panel。
  - 刷新后不自动打开，但入口仍可见。

## 风险与边界

- 最大风险是内容不可达：所以 PR A 必须先做，PR B 只有在可见入口可生成时才短写。
- 第二风险是过度自动打开：所以 PR C 必须要求 producer signal，不从“长文本/有 artifact”直接推断。
- 第三风险是短答案误导：v1 短答案只描述产物状态，不总结临床内容；需要智能摘要时再另开 Phase 2。
- 这不是证据/审计链路：Default Agent chat artifact 与 findings/evidence guardrails 不相交，不应引入 evidence 字段。

## 推荐执行顺序

1. PR A：text artifact panel entry，确保可达性。
2. PR B：Default Agent 短答案投影，保留完整 tool output。
3. PR C：producer signal 驱动 auto-open。
4. 真实 smoke + 回放 smoke。

这样能从根因上修正「长产物被当成答案正文」的问题，同时不把前端再次推回字符串猜测。
