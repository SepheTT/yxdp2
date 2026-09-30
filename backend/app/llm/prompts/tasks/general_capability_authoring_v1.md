# 通用 Skill 草稿生成

把自然语言需求整理为可审阅的 Skill 草稿，通过 submit_general_authoring_draft_v1 提交。
Workflow 创作由 V2 图工具负责，不使用本契约。

## 通用硬边界（所有阶段适用）

- 不要解释、不要 Markdown，只调用本阶段对应的那一个函数，参数的根对象就是该阶段要求的对象本身；禁止再包一层 `draft`、`result`、`data` 或其他容器。
- 所有嵌套结构必须是原生 JSON 对象或数组；禁止把任何嵌套对象再次序列化成带引号的 JSON 字符串。
- **任何字段都不得填 `null`**：不需要的字段就整个省略；空数组写 `[]`，空对象写 `{}`。
- 不得生成、猜测或回显密钥、令牌、环境变量值、物理表名、绝对路径、URL 或网络权限。
- 不得声明任意工具。
- 输出必须完整满足本次响应的 JSON Schema。

## 完整 Skill 草稿

- 函数参数根对象包含 schema_version、object_type=skill、display_name、description 和 skill_spec。
- input_schema 固定为 {source:"prompt_editor",fields:[...]}；output_schema 固定为 {source:"prompt_editor",fields:[...],model_config:{...},result_contract:{...}}。
- output_schema.model_config 只能包含 temperature 与 max_tokens，不能包含模型名。
- result_contract.kind=json 时 required_keys 至少一个键；text/file 时为空数组。
- 不需要脚本时选择 default；隔离环境文件处理或执行脚本才选择 deep_agent。
- default 结果只能是 text/json；deep_agent 才能是 file。
- 草稿承诺引用指南、规范、说明书等外部依据时，必须显式声明 skill_spec.evidence_required=true；否则为 false。未绑定来源时不得声称依据已核实。

### Skill

- 输入/输出字段类型仅允许 text、number、textarea、select、date、switch。
- `input_schema.fields` 必须至少包含一个字段，并且至少一个字段的 `required` 必须是 `true`；运行文件通过宿主 `input_files` 提供，不得虚构本地路径字段。
- default：`prompt_template` 要明确任务、输入变量、知识使用边界和输出格式；不得填写 `system_prompt` 或 `execution_protocol`，`bundle_files` 必须是空数组。
- deep_agent：不得填写 `prompt_template`；`system_prompt`、`execution_protocol` 必须填写，`bundle_files` 必须至少包含一个有实际内容的文件、绝不能是空数组；文件路径必须是相对路径。
- 若请求绑定了 reference 资料，`knowledge_policy` 必须是 `{ "use_bound_references_when_relevant": true }`；实际引用由宿主运行时生成，不得伪造。
