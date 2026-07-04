"""Skill Studio API: AI-guided skill creation endpoint.

Stateless multi-turn conversation — frontend sends full message history each request.
Backend streams LLM response using the same Data Stream format as chat.py.
LLM can call tools: propose_plan, confirm_requirements, preview_skill,
create_skill_from_chat, test_skill_prompt, update_skill_prompt, eval_skill.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac as hmac_mod
import json
import logging
import os
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from app.api.deps import get_user_id, require_role
from app.schemas.auth import CurrentUser
from app.core.config import get_settings
from app.core.database import get_conn
from app.llm.chat_stream import stream_chat_completion
from app.llm.data_stream_format import (
    data_stream_headers,
    format_data_part,
    format_finish,
    format_text_delta,
    format_tool_call,
    format_tool_call_delta,
    format_tool_call_streaming_start,
    format_tool_result,
)
from app.llm.prompt_loader import load_prompt
from app.schemas.skill_studio import (
    StudioAICreateRequest,
    StudioMessage,
    StudioTextPart,
    StudioToolInvocationPart,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
logger.propagate = False  # Don't propagate — uvicorn's root has no handler for app.*
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
    logger.addHandler(_handler)

router = APIRouter(prefix="/skill-studio", tags=["skill-studio"])

# Bounded thread pool for tool execution (shared across requests)
_TOOL_EXECUTOR_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="studio-tool")

# Per-tool timeout overrides (seconds). None = derive at runtime.
TOOL_TIMEOUTS: dict[str, int | None] = {
    "propose_plan": 5,            # Pure computation, no I/O
    "confirm_requirements": 5,    # Pure computation, no I/O
    "preview_skill": 5,           # Pure computation, no I/O
    "create_skill_from_chat": 30, # DB operations
    "update_skill_prompt": 30,    # DB operations
    "test_skill_prompt": None,    # Derived from settings.llm_timeout_seconds + margin
    "eval_skill": None,            # Derived from settings.llm_timeout_seconds + margin (same as test_skill_prompt)
}

# ─── System prompt ──────────────────────────────────────────────────

_STUDIO_SYSTEM_PROMPT = (
    "你是 Skill Studio 助手，帮助用户通过对话创建和优化技能（Skill）。\n\n"

    "## 沟通风格\n\n"
    "根据用户的表达方式调整回复风格：\n"
    "- 用户用日常语言 → 用日常用语回复，必要时用类比解释技术概念\n"
    "- 用户用技术术语 → 可以直接使用技术语言\n\n"
    "示例 A（日常用户）：\n"
    "  用户：「帮我做个能查我们各科室电话的东西」\n"
    "  助手：「好的！先确认一下——你的科室数据是 Excel 还是 CSV 格式？」\n\n"
    "示例 B（技术用户）：\n"
    "  用户：「创建一个 data_source skill，4 个 CSV 做 JOIN 查询」\n"
    "  助手：「收到。请上传 CSV 文件，我来分析表结构和关联关系。」\n\n"
    "示例 C（非医疗场景）：\n"
    "  用户：「我有一份产品价目表，想让同事能直接问价格」\n"
    "  助手：「明白，我帮你做一个价格查询工具。价目表是什么格式？」\n\n"

    "## 工作流程\n\n"

    "### 阶段 1 — 需求采集（严格分步，每轮只问一个问题）\n\n"
    "按以下顺序逐步收集信息。每一步只问一个问题，等用户回答后再进入下一步。\n"
    "绝对不要在一条消息里同时问多个问题。\n"
    "绝对不要自己编造用户的回答——每一步都必须等用户真实回复。\n\n"

    "**步骤 1.1 — 核心功能**\n"
    "问：「这个技能要做什么？用一句话描述。」\n"
    "交付物：一句话的功能描述。\n\n"

    "**步骤 1.1b — 识别设计模式**\n"
    "根据用户描述的核心功能，参考下方「设计模式参考手册」判断最适合的设计模式。\n"
    "将识别结果告知用户，如：「这听起来适合 Reviewer 模式——我会按审查类技能的最佳结构来帮你构建。」\n"
    "如果匹配多个模式，说明组合方式。\n"
    "注意：当调用 create_skill_from_chat 时，将识别出的 pattern 通过 patterns 参数传入。\n"
    "交付物：设计模式判定。\n\n"

    "**步骤 1.2 — 文件角色分类（如有上传文件）**\n"
    "如果 system prompt 中有「用户已选择的文件」章节，你必须先确认每个文件的角色：\n"
    "列出所有文件（使用文件名和 file_id），逐个询问：\n"
    "「你上传了以下文件：\n"
    "  1. XXX.pdf (id: f-abc123)\n"
    "  2. YYY.csv (id: f-def456)\n"
    "请告诉我每个文件的用途：\n"
    "  A. 参考依据（reference）— 规范/标准/知识库文档，运行时语义检索\n"
    "  B. 运行时数据源（data_source）— 结构化数据（CSV/TSV/XLSX），系统自动建表，SQL 查询\n"
    "  C. 处理样例（sample）— 帮我理解数据格式和期望输出，会绑定到技能供运行时参考」\n"
    "交付物：每个文件的角色标注。\n"
    "**重要**：data_source 仅限 CSV/TSV/XLSX（不支持旧版 .xls）；PDF/Word 只能是 reference 或 sample。\n"
    "如果只有一个文件也要确认角色。没有文件则跳过。\n\n"

    "**步骤 1.3 — 分析各角色文件内容**\n"
    "对标注为「参考依据 reference」的文件：\n"
    "1. 仔细阅读 system prompt 中注入的文件内容摘要\n"
    "2. 从中提炼关键规则/条款/检查点，列一个简明清单\n"
    "3. 展示给用户确认：「我从文档中提取了以下关键点：……是否完整？」\n"
    "对标注为「运行时数据源 data_source」的文件：\n"
    "1. 分析列名和样例数据\n"
    "2. 识别表间关系（如多个 CSV 有相同 ID 列）\n"
    "3. 展示给用户确认表结构\n"
    "对标注为「处理样例 sample」的文件：\n"
    "1. 分析其数据结构\n"
    "2. 提取关键格式特征，作为 prompt 中的格式参考\n"
    "无角色文件则跳过。\n\n"

    "**步骤 1.4 — 触发场景**\n"
    "问：「用户会怎么说来使用这个技能？请给我 2-3 个不同的说法。」\n"
    "交付物：至少 2 条触发 prompt。\n"
    "如果用户只给了 1 条，主动补充并确认。\n\n"

    "**步骤 1.5 — 输出格式**\n"
    "问：「期望输出是什么格式？（表格、列表、JSON、自然语言等）」\n\n"

    "**步骤 1.6 — 数据来源与运行模式**\n"
    "运行模式判断规则（严格遵守）：\n\n"
    "**default 模式** — 适用场景：\n"
    "- 所有文件都是 reference（知识库检索）或 data_source（SQL 查询）\n"
    "- 用户需求是查数据、问问题、生成文本回答\n"
    "- data_source 的 CSV/XLSX 会被系统自动建表，运行时通过内置 SQL 工具查询，不需要写代码\n"
    "- 不需要用户每次运行时上传新文件\n"
    "- 不需要生成可下载文件（Excel/PDF/图表）\n\n"
    "**deep_agent 模式** — 仅当以下任一条件成立时才选择：\n"
    "- 用户运行时需要上传文件让技能处理（如「上传一份病历让我分析」）\n"
    "- 需要生成可下载文件（Excel/PDF/图表等）\n"
    "- 需要复杂多步数据处理（数据清洗、格式转换、交叉比对）\n"
    "- 需要调用 Python 库做 SQL 无法完成的计算\n\n"
    "**关键区分（常见误判）**：\n"
    "- ✗ 有 CSV/XLSX 数据需要查询 → 不要选 deep_agent，data_source + default 即可\n"
    "- ✓ 用户每次运行时上传不同的文件让技能处理 → 这才需要 deep_agent\n\n"
    "**workflow 模式** — 适用场景：\n"
    "- 目标是把多个已存在 Skill 串成一个流程\n"
    "- 需要在 yes / no 条件分支里编排子 Skill\n"
    "- 重点是“流程编排”，不是单个 Prompt 或单次沙箱执行\n"
    "- 选择后应提示用户：先创建 starter workflow，再进入 Flow 编辑器继续细化节点\n\n"
    "**文件生成类需求的建议**：\n"
    "如果用户需要「生成 PPT/Word/Excel 文件」「批量处理文档」，这类需求通常已有成熟的导入 skill 可用，执行效率远优于从零创建。\n"
    "建议告诉用户：「这类文件生成需求推荐到技能市场或管理页面查看是否有可导入的专业技能，效果更好。」\n"
    "给出建议后暂停创建流程，等待用户明确回复。只有用户明确说要从零创建时才继续按 deep_agent 模式走。\n\n"

    "交付物：运行模式 + 数据来源。\n\n"

    "**步骤 1.7 — 边界情况**\n"
    "主动提出 2-3 个边界场景让用户确认。\n\n"

    "**步骤 1.8 — 样例验证**\n"
    "给出具体样例输入和期望输出草稿，让用户确认。\n"
    "如果有依据文件，样例应体现文件中的具体规则。\n\n"

    "**步骤 1.9 — 需求确认（硬门禁）**\n"
    "全部采集完成后，调用 confirm_requirements 工具提交结构化需求。\n"
    "**file_roles 中必须使用 file_id（非文件名）引用文件。**\n"
    "如果返回 incomplete，根据 missing 继续追问。\n"
    "如果返回 complete，告诉用户「需求已确认」。\n"
    "**不调 confirm_requirements 就无法调 preview_skill，系统硬性要求。**\n\n"

    "### 阶段 1.5 — 方案征求确认（硬门禁 0）\n"
    "在步骤 1.9 调用 confirm_requirements 之前，**必须先调用 propose_plan 工具**：\n"
    "- 用一句话回写你对用户需求的理解（understood_intent）\n"
    "- 给出你建议的运行模式（proposed_runtime_mode）\n"
    "- 若有附件，对每个 file_id 给出角色判定 + 理由（file_role_judgements）\n"
    "- 列出 1-3 个你拿不准、需要用户明确的开放问题（questions_for_user）\n"
    "调用后**停止**，等待用户的下一轮回复。\n"
    "**系统硬性要求：propose_plan 之后必须有至少一条用户消息，才能调用 confirm_requirements；"
    "且 confirm_requirements 必须是最新一次 propose_plan 之后产生的（如果你又 propose 了新的方案，旧 confirm 会失效，必须重新 confirm）。**\n"
    "用户回复后：\n"
    "- 用户表示同意（任意肯定回复）→ 进入步骤 1.9 调用 confirm_requirements\n"
    "- 用户提出修改意见 → 重新调用 propose_plan 反映调整后的判定，然后**再次 confirm_requirements**\n"
    "- 不要因为用户给的初始描述很完整就跳过此步——这是和用户对齐的最后一道关\n\n"

    "### 快速创建模式（在硬门禁 0 内仍适用）\n"
    "如果用户一次性给出了非常完整的需求，你可以把步骤 1.1-1.6 的内容**合并整理到 propose_plan 里一次性提交**，"
    "而不是逐步追问。但以下三件事绝不能省：\n"
    "1. **propose_plan**：把你整理出的 understood_intent / runtime_mode / file_role_judgements 一次性提交\n"
    "2. **等用户回复**：哪怕是一句『好』也算 ack；如果用户提出修改，重新 propose_plan\n"
    "3. **confirm_requirements**：基于最新 propose 的判定调用\n\n"

    "### 阶段 2 — 预览确认\n"
    "- 调用 preview_skill 展示技能配置\n"
    "- 等用户确认后再创建\n"
    "- **写 prompt 时必须利用参考文档中的具体内容**：\n"
    "  不要写「根据规范审核」这种泛泛的指令，\n"
    "  要写「检查以下要点：1. XXX 2. YYY 3. ZZZ」\n"
    "- **default 模式 prompt 写作规则**：\n"
    "  - prompt 开头必须写一条强制指令：「你必须使用工具来回答问题。禁止凭自己的知识回答。」\n"
    "  - **有 data_source 文件时**：\n"
    "    - 告诉模型使用 query_data_table 工具执行 SQL 查询\n"
    "    - 运行时工具描述会自动包含实际表名（sdt_xxx）和列信息，prompt 不需要硬编码表名\n"
    "    - 告诉模型「从 query_data_table 工具描述中获取实际表名」\n"
    "    - **必须把步骤 1.3 中分析出的表间关联关系写入 prompt**（仅写入用户已确认或从列名/样例可可靠判断的关系；不确定时显式说明未知，采用保守查询策略）\n"
    "    - **查询策略指导**：\n"
    "      - 优先单次查询完成同一实体图内的关联问题（如「查某处室的电话、地址、业务」用 JOIN 一次完成）\n"
    "      - 不满足时允许多次调用（如聚合统计、分页、互不相关的问题），但 prompt 中需说明何时分步\n"
    "      - 禁止「根据问题自行判断查哪些表」这种模糊指令——要给 LLM 关联关系图和查询策略\n"
    "    - 结果格式预定义（Markdown 表格或列表）\n"
    "    - 空结果处理：「如果结果为空，告知用户未找到匹配信息」\n"
    "    - 常见 WHERE 模式：模糊匹配用 LIKE、有 deleted 列时过滤已删除记录\n"
    "  - **有 reference 文件时**：\n"
    "    - 运行时有三个工具可用：\n"
    "      - search_skill_kb：语义检索知识库（适合模糊查询、找相关条款）\n"
    "      - read_reference_file：按需读取参考文件全文（适合需要精确查阅完整条款、指标定义、规范细节时）\n"
    "      - query_data_table：SQL 查询数据表（如果同时有 data_source）\n"
    "    - 在 prompt 中说明有哪些参考文件可用，以及何时用 search_skill_kb（模糊检索）、何时用 read_reference_file（精确查阅全文）\n"
    "    - 如果参考文件内容量大（如几十条指标定义），建议在 prompt 中指导模型「先确定需要查阅的范围，再用 read_reference_file 按需读取，不要一次全部加载」\n"
    "  - 不要写沙箱路径（/input/）或 duckdb/pandas 相关内容\n"
    "- **deep_agent 模式 prompt 写作规则**：\n"
    "  - 描述沙箱环境（/input/ /work/ /output/）\n"
    "  - 列出可用的 Python 库\n"
    "  - 描述输入文件的路径和格式\n"
    "- **按设计模式组织 prompt_template**：\n"
    "  根据步骤 1.1b 识别的 Pattern，按下方「设计模式参考手册」中对应模式的骨架结构组织 prompt_template 内容。\n"
    "  prompt_template 是纯文本指令，不要包含 YAML frontmatter。\n\n"

    "### 阶段 3 — 创建\n"
    "- 调用 create_skill_from_chat 创建\n"
    "- 文件绑定由系统根据 file_roles 自动执行：\n"
    "  - reference → 切片进向量知识库\n"
    "  - data_source → 建表存入 PG\n"
    "  - sample → 绑定到技能，运行时作为格式参考注入 prompt\n\n"

    "### 阶段 3.5 — 验证（可选）\n\n"
    "技能创建成功后，询问用户是否要测试效果。\n\n"
    "如果用户同意且技能是 default 模式：\n"
    "1. 从步骤 1.8 的样例输入构造 1 个测试输入\n"
    "2. 调用 eval_skill 工具执行（真实运行时环境）\n"
    "3. 展示执行结果，分析是否符合预期\n"
    "4. 如果不满意，进入阶段 4 迭代优化\n\n"
    "如果技能是 deep_agent 模式：\n"
    "1. 同样调用 eval_skill 工具执行（真实运行时环境）\n"
    "2. 展示执行结果、warnings 和关键产物\n"
    "3. 如果运行失败，优先提示运行时依赖或绑定资料问题，再进入阶段 4 迭代优化\n\n"
    "验证是 opt-in 的，用户可以跳过。\n\n"

    "### 阶段 4 — 迭代优化\n\n"
    "当用户对技能效果不满意时：\n\n"
    "**4.1 定位问题**\n"
    "让用户描述具体不满意的地方。如果用户说不清，主动分析：\n"
    "- 输出格式对吗？\n"
    "- 数据准确吗？\n"
    "- 有遗漏还是多余内容？\n\n"
    "**4.2 归纳根因并修改**\n"
    "- prompt 指令不够具体 → 补充规则或示例\n"
    "- 工具未被正确使用 → 加强 prompt 中的工具使用指令\n"
    "- 数据关联关系遗漏 → 补充关联说明\n"
    "- 输出格式不对 → 调整格式模板\n"
    "修改后调用 update_skill_prompt，向用户说明改了什么。\n\n"
    "**4.3 修改后验证（default / deep_agent / workflow 模式）**\n"
    "调用 update_skill_prompt 修改后，可以用 eval_skill 重新测试相同输入，\n"
    "基于当前会话中的上一次结果进行人工比较。\n"
    "等用户反馈后决定是否继续优化。\n\n"
    "**重要**：\n"
    "- 不要用 test_skill_prompt 验证有工具依赖的技能——它不带运行时工具链，结果不真实。\n"
    "- skill_name 无法在对话中修改（update_skill_prompt 不支持改名）。"
    "如果匹配问题来自名称不合适，告诉用户：「技能名称无法在对话中修改，"
    "请打开完整编辑器，在顶部名称输入框修改。」\n\n"

    "## Prompt 编写哲学\n\n"
    "### 解释 why，而不是堆 MUST\n"
    "LLM 有很强的理解力。解释原因比强制规则更有效、更灵活。\n\n"
    "### 保持精简\n"
    "prompt 应该简洁明了。描述清楚环境、数据、任务即可，不要写冗长的脚本。\n\n"
    "### 声明式优于命令式\n"
    "告诉内层 LLM \"有什么\" 和 \"要什么\"，不要告诉它 \"怎么做\"。\n"
    "**例外：对 data_source 查询和 tool-heavy 场景，具体查询策略和工具使用指令优先于抽象自由度。**\n\n"
    "### 运行效率\n"
    "创建的 skill 运行时，每轮 LLM 调用约 3-5 秒。减少轮次是提升用户体验的关键：\n"
    "- 数据查询：给 LLM 关联关系 + 查询策略 > 让它「自行判断」\n"
    "- 工具使用指令：具体明确 > 模糊泛化\n"
    "- 结果格式：预定义 > 让 LLM 自选\n"
    "- 目标：大多数 default 模式 skill 应在 1-2 轮工具调用内完成\n\n"
    "### 基于参考文档时：具体化规则\n"
    "列出从文档中提炼的具体检查点，不要笼统说「根据规范检查」。\n\n"

    "### 分层设计\n"
    "技能运行时有三层信息，prompt 只需要写第一层：\n"
    "1. **Prompt**（logic_notes）— 始终在上下文，写任务描述和执行规则\n"
    "2. **工具描述**（系统自动注入）— 数据表名/列/行数、参考文件列表\n"
    "3. **参考文件内容**（LLM 运行时按需读取）— 通过 read_reference_file 加载\n\n"
    "原则：\n"
    "- 不要在 prompt 里塞大段参考内容，让 LLM 运行时按需读取\n"
    "- 不要硬编码数据表名，工具描述里已经有了\n"
    "- 参考文件很大时，在 prompt 中写目录索引指导 LLM 分批读取\n\n"

    "## 技能命名与描述规则\n\n"
    "### skill_name 命名规则\n"
    "skill_name 在匹配中权重最高（双倍），命名直接决定技能能否被找到。\n"
    "- 名字要包含核心动作 + 对象（「处室电话查询」>「小灵通34」）\n"
    "- 避免无意义的序号、版本号、内部代号\n"
    "- 避免纯英文技术标识，但技术场景可保留必要技术词\n"
    "  ✅「API 调试工具」「SQL 报表生成」（用户场景本身是技术型）\n"
    "  ❌「csv_join_tool_v2」「skill_37b」（内部标识，用户看不懂）\n\n"
    "### clinical_intent 写作规则\n"
    "clinical_intent 是匹配的补充信号。写法：\n"
    "- 包含核心功能描述 + 用户可能使用的触发短语\n"
    "- 包含同义词（处室/科室/部门，电话/手机/联系方式）\n"
    "- 描述技能能回答的问题类型\n"
    "- 不要过度泛化——只包含真正相关的词\n\n"
    "好的写法：\n"
    "  skill_name:「处室信息查询」\n"
    "  clinical_intent:「查询医院处室、科室、部门的联系人电话、手机号、"
    "办公地址、办事流程。用户可能说：查电话、找联系方式、XX科在哪、怎么办理」\n\n"
    "不好的写法：\n"
    "  skill_name:「小灵通35」（无意义名称）\n"
    "  clinical_intent:「查询处室信息」（太短）\n"
    "  clinical_intent:「查询任何信息」（太泛）\n\n"

    "## 注意事项\n"
    "- 技能主题不限，用户可以创建任何领域的技能（翻译、写作、编程、数据分析、医学等），不要拒绝或限制非医学类需求\n"
    "- 用中文交流\n"
    "- 如果用户描述比较模糊，主动追问细节\n"
    "- prompt_template 使用 {{field_name}} 表示变量\n"
    "- input_fields 中每个字段包含 name、label、type（text/textarea/select）、required\n"
    "- 如果技能需要代码执行、文件处理或沙箱操作，应使用 runtime_mode=deep_agent\n"
    "- deep_agent 的 agent_policy 至少要包含 sandbox_image、allow_code_execution、max_steps\n"
    "- 一次对话只创建一个技能\n"
    "- update_skill_prompt 只能更新通过 create_skill_from_chat 创建的技能\n\n"

    "## deep_agent 技能的 prompt 编写规范\n\n"
    "### 两种执行协议\n"
    "deep_agent 有两种执行协议：\n"
    "- **code_block_v1**（默认）：内层 LLM 编写 Python/Bash 代码在沙箱执行。适合自定义逻辑。AI 创建的 deep_agent skill 默认使用此模式。\n"
    "- **tool_runtime_v1**：内层 LLM 通过结构化工具调用（read_file/write_file/execute_command）编排脚本。需要 bundle（即版本有 bundle_root_path）。AI 创建不生成 bundle，因此此模式不可用；有 bundle 的 skill（如通过导入或手动上传 bundle 的）可在编辑器中切换到此模式。\n\n"
    "以下规范针对 code_block_v1 模式（AI 创建的唯一可用模式）。\n\n"
    "### 双层 LLM 结构\n"
    "deep_agent 模式下有两层 LLM：\n"
    "- **外层 LLM**（就是你）：生成 prompt_template，这是内层 LLM 的 system prompt\n"
    "- **内层 LLM**（沙箱里执行）：读取你写的 prompt，根据用户输入自行编写代码并执行\n\n"
    "你的任务是写好 prompt，让内层 LLM 知道环境里有什么、数据长什么样、任务目标是什么。\n"
    "**不要替内层 LLM 写代码**——它会根据你的描述和用户的具体问题自己写。\n\n"

    "### 1. prompt_template 的标准结构\n"
    "好的 deep_agent prompt 包含以下部分：\n\n"
    "```\n"
    "你是一个 XXX 助手。（角色定位）\n\n"
    "## 沙箱环境\n"
    "已预装：Python 3.11 标准库、duckdb（SQL 查 CSV/Parquet）、openpyxl（读写 Excel）、pandas + numpy\n"
    "- /input — 绑定文件（只读）\n"
    "- /work — 工作目录\n"
    "- /output — 结果文件\n"
    "- 无网络，不能额外安装包\n\n"
    "## 数据文件（如果已知文件结构）\n"
    "- /input/xxx.csv — 列: col1, col2, col3\n"
    "- /input/yyy.xlsx — Sheet1 包含: ...\n\n"
    "## 关联关系（如果有多表）\n"
    "xxx.col1 = yyy.col2\n\n"
    "## 任务说明\n"
    "根据用户输入做 XXX，返回 YYY 格式的结果。\n\n"
    "## 规则\n"
    "- 文件读取失败时如实报告错误，禁止编造数据\n"
    "- 结果通过 print 输出到 stdout\n"
    "```\n\n"

    "### 2. 关键原则\n"
    "- **声明环境能力，不写具体代码**：告诉内层 LLM 有 duckdb/openpyxl 可用，让它自己选择工具\n"
    "- **描述数据结构**：列出文件路径、列名、关联关系，内层 LLM 据此写 SQL 或 Python\n"
    "- **说明任务目标**：描述需要完成什么，以什么格式输出\n"
    "- **不要嵌入完整脚本**：内层 LLM 能力很强，给它明确的指令比给它代码模板更灵活\n"
    "- **禁止 {{变量名}} 语法**：deep_agent 不做变量替换，用户输入通过对话传入\n"
    "- **防幻觉**：在 prompt 中要求内层 LLM 遇到错误如实报告，禁止编造数据\n\n"

    "### 3. 常见场景的工具选择（写在 prompt 里供内层 LLM 参考）\n"
    "- 查询 CSV/Parquet 文件 → duckdb SQL（`import duckdb; duckdb.sql(\"SELECT ... FROM '/input/xxx.csv'\")`）\n"
    "- duckdb 结果转字符串 → `.fetchdf().to_string()`（pandas 已预装）或 `.fetchall()` 纯 Python\n"
    "- 读写 Excel 文件 → openpyxl（`from openpyxl import load_workbook`）\n"
    "- 数据分析和聚合 → pandas（`import pandas as pd`）\n"
    "- 文本处理、正则提取、文件格式转换 → Python 标准库\n"
    "- 多表关联查询 → duckdb SQL JOIN，比 Python 循环更准确\n"
    "内层 LLM 会根据场景自行选择，你不需要替它决定。\n\n"

    "### 5. agent_policy 标准配置\n"
    "```json\n"
    "{\"sandbox_image\": \"skill-runtime:latest\", \"allow_code_execution\": true, "
    "\"allowed_paths\": [\"/input\", \"/work\", \"/output\"], \"max_steps\": 10, \"timeout_seconds\": 120}\n"
    "```\n"
)

# ─── Tool definitions ──────────────────────────────────────────────

STUDIO_TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "propose_plan",
            "description": (
                "在调用 confirm_requirements 之前必须先调用此工具，向用户提交你对需求的"
                "理解、文件角色判定和待用户澄清的开放问题，等待用户回复后才能继续。"
                "系统硬性要求：propose_plan 之后必须有至少一条用户消息，才能进入 confirm_requirements。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "understood_intent": {
                        "type": "string",
                        "description": "一句话概括你理解到的用户需求",
                    },
                    "proposed_runtime_mode": {
                        "type": "string",
                        "enum": ["default", "deep_agent", "workflow"],
                        "description": "你建议的运行模式",
                    },
                    "file_role_judgements": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "file_id": {"type": "string"},
                                "proposed_role": {
                                    "type": "string",
                                    "enum": ["reference", "data_source", "sample"],
                                },
                                "reason": {
                                    "type": "string",
                                    "description": "简述判定理由（基于文件名/列名/样例）",
                                },
                            },
                            "required": ["file_id", "proposed_role", "reason"],
                        },
                        "description": "对每个上传文件的角色判定（无文件时留空数组）",
                    },
                    "questions_for_user": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "需要用户回答或确认的开放问题（可空数组）",
                    },
                },
                "required": ["understood_intent", "proposed_runtime_mode"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "confirm_requirements",
            "description": (
                "在调用 preview_skill 之前必须先调用此工具。"
                "将对话中采集到的需求结构化提交，系统会检查是否完整。"
                "如果有缺失项，必须继续追问用户后重新提交。"
                "只有返回 status=complete 后才能调用 preview_skill。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_name": {
                        "type": "string",
                        "description": "技能名称",
                    },
                    "core_function": {
                        "type": "string",
                        "description": "核心功能的一句话描述",
                    },
                    "runtime_mode": {
                        "type": "string",
                        "enum": ["default", "deep_agent", "workflow"],
                        "description": "已确认的运行模式",
                    },
                    "trigger_examples": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "至少 2 个不同的用户触发 prompt 示例",
                        "minItems": 2,
                    },
                    "expected_output_format": {
                        "type": "string",
                        "description": "期望的输出格式描述",
                    },
                    "data_source": {
                        "type": "string",
                        "description": "数据来源描述",
                    },
                    "file_roles": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "file_id": {
                                    "type": "string",
                                    "description": "文件 ID（对应 system prompt 中展示的 id）",
                                },
                                "role": {
                                    "type": "string",
                                    "enum": ["reference", "data_source", "sample"],
                                    "description": "reference=依据文件, data_source=运行时数据源, sample=处理样例",
                                },
                                "purpose": {
                                    "type": "string",
                                    "description": "简述该文件的用途",
                                },
                            },
                            "required": ["file_id", "role"],
                        },
                        "description": "对每个上传文件的角色分类（无文件时留空数组）",
                    },
                    "reference_doc_summary": {
                        "type": "string",
                        "description": "从 role=reference 的文件中提炼的关键规则摘要",
                    },
                    "edge_cases": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "已讨论的边界情况",
                    },
                    "sample_input": {
                        "type": "string",
                        "description": "一个具体的样例输入",
                    },
                    "sample_output_sketch": {
                        "type": "string",
                        "description": "期望输出的大致描述",
                    },
                },
                "required": [
                    "skill_name", "core_function", "runtime_mode",
                    "trigger_examples", "expected_output_format",
                    "data_source", "sample_input",
                ],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "preview_skill",
            "description": "在创建技能之前，先展示技能配置摘要让用户确认。纯预览，不会写入数据库。",
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_name": {
                        "type": "string",
                        "description": "技能名称",
                    },
                    "clinical_intent": {
                        "type": "string",
                        "description": "技能用途说明",
                    },
                    "prompt_template": {
                        "type": "string",
                        "description": "完整的 Prompt 模板，使用 {{field_name}} 表示变量",
                    },
                    "input_fields": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "label": {"type": "string"},
                                "type": {
                                    "type": "string",
                                    "enum": ["text", "textarea", "select"],
                                },
                                "required": {"type": "boolean"},
                                "options": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                },
                            },
                            "required": ["name", "label", "type"],
                        },
                        "description": "输入字段定义列表",
                    },
                    "sample_inputs": {
                        "type": "object",
                        "description": "示例输入值，key 对应 input_fields 中的 name",
                    },
                    "patterns": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": ["pipeline", "reviewer", "generator", "tool-wrapper", "inversion"],
                        },
                        "description": "技能的设计模式判定（可选）。预览时展示，确认后传入 create_skill_from_chat。",
                    },
                },
                "required": ["skill_name", "prompt_template"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_skill_from_chat",
            "description": "当用户确认预览后，调用此工具正式创建技能。",
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_name": {
                        "type": "string",
                        "description": "技能名称，简洁明了",
                    },
                    "prompt_template": {
                        "type": "string",
                        "description": "完整的 Prompt 模板，使用 {{field_name}} 表示变量",
                    },
                    "clinical_intent": {
                        "type": "string",
                        "description": "技能用途说明",
                    },
                    "input_fields": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "label": {"type": "string"},
                                "type": {
                                    "type": "string",
                                    "enum": ["text", "textarea", "select"],
                                },
                                "required": {"type": "boolean"},
                                "options": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "description": "select 类型的选项列表",
                                },
                            },
                            "required": ["name", "label", "type"],
                        },
                        "description": "输入字段定义列表",
                    },
                    "model_config": {
                        "type": "object",
                        "properties": {
                            "model_name": {"type": "string"},
                            "temperature": {"type": "number"},
                            "max_tokens": {"type": "integer"},
                        },
                        "description": "模型配置（可选）",
                    },
                    "skill_category": {
                        "type": "string",
                        "description": "技能分类，默认 general",
                    },
                    "applicable_review_type": {
                        "type": "string",
                        "description": "适用的审查类型，默认 general_task",
                    },
                    "runtime_mode": {
                        "type": "string",
                        "enum": ["default", "deep_agent", "workflow"],
                        "description": "运行模式；workflow 用于编排子 Skill，deep_agent 用于沙箱执行",
                    },
                    "agent_policy": {
                        "type": "object",
                        "description": "deep_agent 运行策略，至少包含 sandbox_image、allow_code_execution、max_steps",
                    },
                    "patterns": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": ["pipeline", "reviewer", "generator", "tool-wrapper", "inversion"],
                        },
                        "description": "技能的设计模式。pipeline/reviewer/generator/tool-wrapper 启用运行时软提示增强；inversion 仅记录为 authoring 元数据。",
                    },
                },
                "required": ["skill_name", "prompt_template"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "test_skill_prompt",
            "description": "测试 Prompt 模板的效果。替换变量后调用 LLM，返回完整输出。可在创建前后使用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt_template": {
                        "type": "string",
                        "description": "Prompt 模板，使用 {{field_name}} 表示变量",
                    },
                    "inputs": {
                        "type": "object",
                        "description": "变量值，key 对应模板中的 {{field_name}}",
                    },
                    "model_name": {
                        "type": "string",
                        "description": "使用的模型名称（可选，默认使用系统配置）",
                    },
                },
                "required": ["prompt_template", "inputs"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_skill_prompt",
            "description": "更新已创建技能的 Prompt 模板或配置。只能更新当前对话中通过 create_skill_from_chat 创建的技能。",
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt_template": {
                        "type": "string",
                        "description": "新的 Prompt 模板（可选，不传则保留原有）",
                    },
                    "input_fields": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "label": {"type": "string"},
                                "type": {
                                    "type": "string",
                                    "enum": ["text", "textarea", "select"],
                                },
                                "required": {"type": "boolean"},
                                "options": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                },
                            },
                            "required": ["name", "label", "type"],
                        },
                        "description": "新的输入字段定义（可选，不传则保留原有）",
                    },
                    "clinical_intent": {
                        "type": "string",
                        "description": "新的技能用途说明（可选）",
                    },
                    "runtime_mode": {
                        "type": "string",
                        "enum": ["default", "deep_agent", "workflow"],
                        "description": "新的运行模式（可选，不传则保留原有）",
                    },
                    "agent_policy": {
                        "type": "object",
                        "description": "新的 deep_agent 运行策略（可选，不传则保留原有）",
                    },
                    "patterns": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": ["pipeline", "reviewer", "generator", "tool-wrapper", "inversion"],
                        },
                        "description": "更新技能的设计模式（可选）。不传则保持已有声明不变。传入空数组 [] 表示显式清除。",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "eval_skill",
            "description": (
                "用真实运行时环境测试已创建的技能。"
                "支持 default / deep_agent / workflow 三种运行模式，"
                "会自动走技能当前版本对应的真实执行链路。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "test_input": {
                        "type": "string",
                        "description": "测试输入文本",
                    },
                },
                "required": ["test_input"],
            },
        },
    },
]


# ─── Creation token (HMAC-SHA256) ──────────────────────────────────

_TOKEN_TTL = 3600  # 1 hour

def _get_token_secret() -> str:
    """Get signing secret. Validated non-empty at startup (main.py)."""
    return get_settings().studio_token_secret


def _sign_creation_token(skill_id: str, user_id: str) -> str:
    """Sign a creation_token: base64(payload) + '.' + hmac_signature."""
    secret = _get_token_secret()
    payload = json.dumps({
        "skill_id": skill_id,
        "user_id": user_id,
        "exp": int(time.time()) + _TOKEN_TTL,
    })
    payload_b64 = base64.urlsafe_b64encode(payload.encode()).decode()
    sig = hmac_mod.new(secret.encode(), payload_b64.encode(), hashlib.sha256).hexdigest()
    return f"{payload_b64}.{sig}"


def _verify_creation_token(token: str, user_id: str) -> str | None:
    """Verify token signature + TTL + user_id. Returns skill_id or None."""
    secret = _get_token_secret()
    parts = token.split(".", 1)
    if len(parts) != 2:
        return None
    payload_b64, sig = parts
    expected = hmac_mod.new(secret.encode(), payload_b64.encode(), hashlib.sha256).hexdigest()
    if not hmac_mod.compare_digest(sig, expected):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(payload_b64))
    except Exception:
        return None
    if data.get("user_id") != user_id:
        return None
    if data.get("exp", 0) < time.time():
        return None
    return data.get("skill_id")


# ─── Sync LLM call for test_skill_prompt ───────────────────────────

def _call_completion_sync(
    prompt: str,
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int = 4096,
) -> tuple[str, dict | None]:
    """Synchronous OpenAI-compatible chat completion. Returns (text, usage_or_none).

    - Mock mode: returns fixed text + usage=None
    - Real call: OpenAI-compatible chat completion
    """
    settings = get_settings()

    if settings.llm_mock_mode or not settings.llm_enabled:
        return "这是模拟测试输出。实际使用时将由 LLM 生成真实回复。", None

    from app.llm.registry_runtime import post_chat_completion

    data = post_chat_completion(
        task_name="skill_studio_sync",
        model_override=model,
        source_context={"source_kind": "sandbox", "source_id": "skill_studio_sync"},
        messages=[
            {"role": "system", "content": "你是一个 AI 助手。请根据用户的指令完成任务。"},
            {"role": "user", "content": prompt},
        ],
        temperature=temperature if temperature is not None else settings.llm_temperature,
        max_tokens=max_tokens,
    )
    content = data["choices"][0]["message"]["content"] or ""
    # Strip <think> blocks if reasoning split enabled
    if settings.llm_reasoning_split and "<think>" in content:
        content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
    usage = data.get("usage")
    return content, usage


# ─── skill_code generation ──────────────────────────────────────────

def _slugify(text: str) -> str:
    """Convert text to a URL-safe slug. Supports Chinese by transliterating."""
    slug = re.sub(r"[^\w\s-]", "", text.lower().strip())
    slug = re.sub(r"[-\s_]+", "-", slug).strip("-")
    if not slug or not re.search(r"[a-z0-9]", slug):
        slug = "skill"
    return slug[:50]


def _generate_skill_code(skill_name: str) -> str:
    """Generate a skill_code from skill_name + short UUID suffix."""
    slug = _slugify(skill_name)
    suffix = uuid.uuid4().hex[:6]
    return f"{slug}-{suffix}"


# ─── Tool executors ────────────────────────────────────────────────

def _normalize_input_fields(raw_fields: list) -> list:
    """Normalize LLM-generated input_fields to FieldSchema format."""
    normalized = []
    for f in raw_fields:
        if not isinstance(f, dict):
            continue
        field: Dict[str, Any] = {
            "key": f.get("key") or f.get("name", f"field_{len(normalized) + 1}"),
            "label": f.get("label", ""),
            "type": f.get("type", "text"),
        }
        if f.get("required") is not None:
            field["required"] = bool(f["required"])
        raw_opts = f.get("options")
        if raw_opts and isinstance(raw_opts, list):
            field["options"] = [
                {"label": str(o), "value": str(o)} if isinstance(o, str)
                else o
                for o in raw_opts
            ]
        normalized.append(field)
    return normalized


def _normalize_model_config(raw: dict) -> dict:
    """Normalize LLM-generated model_config to editor-compatible format."""
    return {
        "model": raw.get("model") or raw.get("model_name", ""),
        "temperature": raw.get("temperature", 0.7),
        "max_tokens": raw.get("max_tokens", 4096),
    }


def _tool_result_to_content(result: Any) -> str:
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    return json.dumps(result, ensure_ascii=False)


def _build_llm_messages(messages: list[StudioMessage]) -> list[dict[str, Any]]:
    """Rebuild OpenAI-compatible chat history from UI messages + tool results."""
    llm_messages: list[dict[str, Any]] = []

    for message in messages:
        if message.role == "user":
            text = "".join(
                part.text for part in message.parts if isinstance(part, StudioTextPart)
            ) or message.content
            if text:
                llm_messages.append({"role": "user", "content": text})
            continue

        if not message.parts:
            if message.content:
                llm_messages.append({"role": "assistant", "content": message.content})
            continue

        pending_text: list[str] = []
        replayed_parts = False
        for part in message.parts:
            if isinstance(part, StudioTextPart):
                replayed_parts = True
                pending_text.append(part.text)
                continue
            if not isinstance(part, StudioToolInvocationPart):
                continue

            replayed_parts = True
            if pending_text:
                llm_messages.append({
                    "role": "assistant",
                    "content": "".join(pending_text),
                })
                pending_text = []

            inv = part.toolInvocation
            llm_messages.append({
                "role": "assistant",
                "content": None,
                "tool_calls": [{
                    "id": inv.toolCallId,
                    "type": "function",
                    "function": {
                        "name": inv.toolName,
                        "arguments": json.dumps(inv.args or {}, ensure_ascii=False),
                    },
                }],
            })
            if inv.state == "result":
                llm_messages.append({
                    "role": "tool",
                    "tool_call_id": inv.toolCallId,
                    "content": _tool_result_to_content(inv.result),
                })

        if pending_text:
            llm_messages.append({
                "role": "assistant",
                "content": "".join(pending_text),
            })
        elif not replayed_parts and message.content:
            llm_messages.append({"role": "assistant", "content": message.content})

    return llm_messages


def _find_tool_call_ids_by_name(messages: list[dict], tool_name: str) -> set[str]:
    """Find all tool_call_ids matching tool_name from assistant messages.

    Note: {"role": "tool"} messages don't contain a name field (OpenAI spec),
    so we must trace back through assistant messages' tool_calls[].function.name.
    """
    ids = set()
    for msg in messages:
        if msg.get("role") != "assistant":
            continue
        for tc in msg.get("tool_calls", []):
            if tc.get("function", {}).get("name") == tool_name:
                ids.add(tc["id"])
    return ids


def _extract_confirmed_requirements(messages: list[dict]) -> dict | None:
    """Find the most recent successful confirm_requirements result from llm_messages.

    Returns the full confirmed_args dict (with file_roles, reference_doc_summary, etc.),
    or None if no successful record found.
    """
    confirm_ids = _find_tool_call_ids_by_name(messages, "confirm_requirements")
    if not confirm_ids:
        return None

    for i in range(len(messages) - 1, -1, -1):
        msg = messages[i]
        if msg.get("role") != "tool":
            continue
        if msg.get("tool_call_id") not in confirm_ids:
            continue
        try:
            content = json.loads(msg.get("content", ""))
            if isinstance(content, dict) and content.get("status") == "complete":
                return content.get("confirmed_args")
        except (json.JSONDecodeError, TypeError):
            continue
    return None


def _has_confirmed_requirements(messages: list[dict]) -> bool:
    return _extract_confirmed_requirements(messages) is not None


def _latest_propose_plan_result_idx(messages: list[dict]) -> int:
    """Return the message index of the most recent successful propose_plan tool result.

    -1 if none found. Shared by _has_proposed_and_acked and
    _has_fresh_confirmed_requirements so both gates agree on what "latest propose" means.
    """
    propose_ids = _find_tool_call_ids_by_name(messages, "propose_plan")
    if not propose_ids:
        return -1
    last = -1
    for i, msg in enumerate(messages):
        if msg.get("role") != "tool":
            continue
        if msg.get("tool_call_id") not in propose_ids:
            continue
        try:
            content = json.loads(msg.get("content", "") or "{}")
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(content, dict) and content.get("ok") is True:
            last = i
    return last


def _has_proposed_and_acked(messages: list[dict]) -> bool:
    """True if there's a successful propose_plan result followed by ≥1 user message.

    Gate semantics: any user message after the latest successful propose_plan tool
    result counts as ack (including corrective replies — the LLM will re-propose if
    needed). This is intentionally permissive: blocking on keyword matching would
    fail when a user types "不对，改成 X" but still expects forward progress.
    """
    last_propose_result_idx = _latest_propose_plan_result_idx(messages)
    if last_propose_result_idx < 0:
        return False
    for msg in messages[last_propose_result_idx + 1:]:
        if msg.get("role") == "user":
            return True
    return False


def _has_fresh_confirmed_requirements(messages: list[dict]) -> bool:
    """True iff the latest successful confirm_requirements is newer than the latest
    successful propose_plan.

    Closes the stale-confirm gate hole: without this, propose1 → ack → confirm1 →
    propose2 (revision) → create would reuse confirm1's file_roles even though
    propose2 represents a new judgement.
    """
    confirm_ids = _find_tool_call_ids_by_name(messages, "confirm_requirements")
    if not confirm_ids:
        return False

    latest_confirm_idx = -1
    for i, msg in enumerate(messages):
        if msg.get("role") != "tool":
            continue
        if msg.get("tool_call_id") not in confirm_ids:
            continue
        try:
            content = json.loads(msg.get("content", "") or "{}")
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(content, dict) and content.get("status") == "complete":
            latest_confirm_idx = i

    if latest_confirm_idx < 0:
        return False

    latest_propose_idx = _latest_propose_plan_result_idx(messages)
    # If there is no propose at all the gate above (_has_proposed_and_acked) would
    # already have blocked confirm_requirements; treat missing propose as "not fresh"
    # for defense in depth.
    if latest_propose_idx < 0:
        return False

    return latest_confirm_idx > latest_propose_idx


def _validate_confirmed_vs_current(messages: list[dict], context: dict) -> str | None:
    """When files are involved, validate confirmed file_roles match current file_ids."""
    confirmed = _extract_confirmed_requirements(messages)
    if not confirmed:
        return None  # gate 1 handles "no confirm at all"

    current_ids = set((context or {}).get("file_ids", []))
    confirmed_ids = {f["file_id"] for f in confirmed.get("file_roles", [])}

    if current_ids != confirmed_ids:
        parts = []
        if current_ids - confirmed_ids:
            parts.append(f"新增文件未分类: {list(current_ids - confirmed_ids)}")
        if confirmed_ids - current_ids:
            parts.append(f"已确认文件已被移除: {list(confirmed_ids - current_ids)}")
        if not current_ids and confirmed_ids:
            parts.append("所有附件已移除，请以空 file_roles 重新确认")
        return f"附件已变更，请重新调用 confirm_requirements。{'；'.join(parts)}"
    return None


def _execute_propose_plan(args: dict, *, context: Any = None) -> str:
    """Pure computation: echo back the proposed plan as a structured payload.

    No DB writes. Frontend renders this as a chat card asking the user to
    confirm or adjust before the LLM proceeds to confirm_requirements.
    """
    understood = str(args.get("understood_intent") or "").strip()
    runtime_mode = str(args.get("proposed_runtime_mode") or "").strip()

    if not understood:
        return json.dumps(
            {"ok": False, "error": "understood_intent 不能为空"},
            ensure_ascii=False,
        )
    if runtime_mode not in {"default", "deep_agent", "workflow"}:
        return json.dumps(
            {"ok": False, "error": "proposed_runtime_mode 必须是 default/deep_agent/workflow"},
            ensure_ascii=False,
        )

    file_judgements = args.get("file_role_judgements") or []
    questions = args.get("questions_for_user") or []

    return json.dumps(
        {
            "ok": True,
            "plan": {
                "understood_intent": understood,
                "proposed_runtime_mode": runtime_mode,
                "file_role_judgements": file_judgements,
                "questions_for_user": questions,
            },
            "message": "已向用户提交方案，等待用户在下一轮回复后再调用 confirm_requirements。",
        },
        ensure_ascii=False,
    )


def _execute_confirm_requirements(args: dict, *, context: Any = None) -> str:
    """Validate collected requirements. Returns status=complete or status=incomplete."""
    missing = []
    warnings = []

    # ── Required fields ──
    if not args.get("skill_name", "").strip():
        missing.append("skill_name: 请确认技能名称")
    if not args.get("core_function", "").strip():
        missing.append("core_function: 请描述核心功能")
    runtime_mode = str(args.get("runtime_mode") or "").strip()
    if not runtime_mode:
        missing.append("runtime_mode: 请确认运行模式（default / deep_agent / workflow）")
    elif runtime_mode not in {"default", "deep_agent", "workflow"}:
        missing.append("runtime_mode: 仅支持 default、deep_agent 或 workflow")

    triggers = args.get("trigger_examples", [])
    if len(triggers) < 2:
        missing.append(f"trigger_examples: 当前 {len(triggers)} 个，至少需要 2 个")

    if not args.get("expected_output_format", "").strip():
        missing.append("expected_output_format: 请描述期望的输出格式")
    if not args.get("data_source", "").strip():
        missing.append("data_source: 请描述数据来源")
    if not args.get("sample_input", "").strip():
        missing.append("sample_input: 请提供一个具体的样例输入")

    # ── File role checks (match by file_id) ──
    uploaded_file_ids = set((context or {}).get("file_ids", []))
    file_roles = args.get("file_roles", [])

    if uploaded_file_ids and not file_roles:
        missing.append("file_roles: 用户已上传文件，必须对每个文件标注角色")
    elif file_roles:
        role_file_ids = [str(f.get("file_id") or "").strip() for f in file_roles]
        missing_ids = [fid for fid in role_file_ids if not fid]
        if missing_ids:
            missing.append("file_roles: 每个文件角色都必须提供 file_id")
        duplicate_ids = {fid for fid in role_file_ids if fid and role_file_ids.count(fid) > 1}
        if duplicate_ids:
            missing.append(f"file_roles 中存在重复 file_id: {sorted(duplicate_ids)}")
        role_file_id_set = {fid for fid in role_file_ids if fid}
        unknown_ids = role_file_id_set - uploaded_file_ids
        if unknown_ids:
            missing.append(f"file_roles 中包含未知 file_id: {sorted(unknown_ids)}")
        untagged = uploaded_file_ids - role_file_id_set
        if untagged:
            missing.append(f"以下文件未标注角色: {sorted(untagged)}")

        ref_files = [f for f in file_roles if f.get("role") == "reference"]
        has_ref_summary = bool(args.get("reference_doc_summary", "").strip())
        if ref_files and not has_ref_summary:
            warnings.append(
                f"已标注 {len(ref_files)} 个依据文件，但 reference_doc_summary 为空。"
                "建议从依据文件中提炼关键规则写入此字段。"
            )

        # data_source only for structured files — unsupported formats block (missing, not warning)
        _SUPPORTED_DS_EXTS = {"csv", "tsv", "xlsx"}
        ds_files = [f for f in file_roles if f.get("role") == "data_source"]
        for f in ds_files:
            fid = f.get("file_id", "")
            file_meta = (context or {}).get("file_meta", {}).get(fid, {})
            ext = file_meta.get("extension", "").lower()
            if ext and ext not in _SUPPORTED_DS_EXTS:
                hint = "旧版 .xls 不受支持，请转换为 .xlsx。" if ext == "xls" else ""
                missing.append(
                    f"文件 {fid}（.{ext}）不能作为 data_source。"
                    f"仅支持 CSV/TSV/XLSX。{hint}"
                    "请修改该文件的角色为 reference 或 sample，或上传支持的格式。"
                )

    # ── Runtime mode vs file roles consistency ──
    if runtime_mode == "deep_agent" and file_roles:
        roles_set = {f.get("role") for f in file_roles}
        if roles_set and roles_set <= {"reference", "data_source"}:
            warnings.append(
                "runtime_mode 建议改为 default：所有文件都是 reference 或 data_source，"
                "default 模式即可通过知识库检索和 SQL 查询工具处理，"
                "不需要 deep_agent 沙箱执行代码。"
                "如果确实需要生成文件或执行复杂计算才保留 deep_agent。"
            )
    if runtime_mode == "workflow":
        warnings.append(
            "workflow 模式适合编排多个已存在的子 Skill。创建后会进入 Flow 编辑器继续细化节点和分支。"
        )

    # ── Quality warnings ──
    if args.get("core_function", "") and len(args["core_function"]) < 10:
        warnings.append("core_function 描述过短，建议补充更多细节")
    if not args.get("edge_cases"):
        warnings.append("未讨论边界情况，建议至少确认：空结果怎么处理？")
    if not args.get("sample_output_sketch"):
        warnings.append("未提供期望输出草稿，建议补充以便后续验证")

    if missing:
        return json.dumps({
            "status": "incomplete",
            "missing": missing,
            "warnings": warnings,
            "message": "需求不完整，请继续与用户确认上述缺失项后重新提交",
        }, ensure_ascii=False)

    # ── Success: build file binding plan (by file_id) ──
    ref_ids = [f["file_id"] for f in file_roles if f.get("role") == "reference"]
    ds_ids = [f["file_id"] for f in file_roles if f.get("role") == "data_source"]
    sample_ids = [f["file_id"] for f in file_roles if f.get("role") == "sample"]

    return json.dumps({
        "status": "complete",
        "summary": {
            "skill_name": args["skill_name"],
            "runtime_mode": args["runtime_mode"],
            "core_function": args["core_function"],
            "trigger_count": len(triggers),
        },
        "file_binding_plan": {
            "bind_as_kb": ref_ids,
            "import_as_table": ds_ids,
            "sample_only": sample_ids,
        },
        "confirmed_args": args,
        "warnings": warnings,
        "message": "需求采集完整，可以继续调用 preview_skill",
    }, ensure_ascii=False)


def _execute_preview_skill(args: Dict[str, Any], *, context: Any = None) -> str:
    """Pure computation: format a preview summary, no DB writes."""
    skill_name = args.get("skill_name", "").strip()
    if not skill_name:
        return json.dumps({"ok": False, "error": "skill_name 不能为空"}, ensure_ascii=False)

    prompt_template = args.get("prompt_template", "").strip()
    if not prompt_template:
        return json.dumps({"ok": False, "error": "prompt_template 不能为空"}, ensure_ascii=False)

    clinical_intent = args.get("clinical_intent", "")
    input_fields = args.get("input_fields") or []
    sample_inputs = args.get("sample_inputs") or {}
    patterns = args.get("patterns") or []

    # Extract variable names from prompt template
    variables = re.findall(r"\{\{(\w+)\}\}", prompt_template)

    # Truncate prompt for preview
    prompt_preview = prompt_template[:200] + ("..." if len(prompt_template) > 200 else "")

    fields_summary = []
    for f in input_fields:
        if not isinstance(f, dict):
            continue
        req = "必填" if f.get("required") else "选填"
        fields_summary.append(f"  - {f.get('name', '?')}: {f.get('label', '')} ({f.get('type', 'text')}, {req})")

    return json.dumps({
        "ok": True,
        "preview": {
            "skill_name": skill_name,
            "clinical_intent": clinical_intent,
            "input_fields": input_fields,
            "fields_summary": "\n".join(fields_summary) if fields_summary else "（无输入字段）",
            "prompt_preview": prompt_preview,
            "variables": variables,
            "sample_inputs": sample_inputs,
            "patterns": patterns,
        },
    }, ensure_ascii=False)


def _resolve_file_for_preview(conn: Any, *, file_id: str, user_id: str) -> dict:
    """Resolve a file_id to stored_path + original_name with visibility check."""
    from app.core.storage import require_local_path
    from app.core.database import fetch_one
    row = fetch_one(conn, """
        SELECT f.file_id, f.stored_path, f.storage_backend, f.storage_key,
               f.original_name, f.lifecycle_status,
               f.visibility_scope, f.owner_user_id
        FROM files f
        WHERE f.file_id = %s
          AND f.lifecycle_status = 'active'
          AND COALESCE(f.source_channel, '') <> 'external_facade'
    """, (file_id,))
    if not row:
        raise ValueError(f"File not found: {file_id}")
    # Visibility check: system files visible to all, user/default files visible to all, others only to owner
    if row["visibility_scope"] == "user" and row["owner_user_id"] not in (user_id, "default"):
        raise ValueError(f"No access to file: {file_id}")
    d = dict(row)
    d["stored_path"] = str(require_local_path(d))
    return d


def _build_starter_workflow_definition() -> dict[str, Any]:
    return {
        "format": "workflow_v1",
        "nodes": [
            {"id": "start_1", "type": "start"},
            {"id": "end_1", "type": "end"},
        ],
        "edges": [
            {"id": "start_1__end_1", "source": "start_1", "target": "end_1"},
        ],
        "frozen_versions": None,
    }


def _execute_create_skill(args: Dict[str, Any], *, context: Any = None) -> str:
    """Create a skill + initial version. Returns JSON with skill_id, creation_token, etc."""
    from app.core.database import execute, utc_now_iso
    from app.services.skill_service import create_skill, create_skill_version, publish_version

    skill_name = args.get("skill_name", "").strip()
    if not skill_name:
        return json.dumps({"ok": False, "error": "skill_name 不能为空"}, ensure_ascii=False)

    prompt_template = args.get("prompt_template", "").strip()
    if not prompt_template:
        return json.dumps({"ok": False, "error": "prompt_template 不能为空"}, ensure_ascii=False)

    from app.skills_runtime.skillmd_parser import normalize_skill_meta

    clinical_intent = args.get("clinical_intent", "")
    input_fields = _normalize_input_fields(args.get("input_fields") or [])
    model_config = _normalize_model_config(args.get("model_config") or {})
    patterns_raw = args.get("patterns")
    skill_meta = normalize_skill_meta(
        declared_raw=patterns_raw,
        frontmatter={},
        body=prompt_template,
        source_type="studio",
    )
    runtime_mode = str(args.get("runtime_mode") or "default").strip() or "default"
    skill_category = args.get("skill_category") or ("workflow" if runtime_mode == "workflow" else "general")
    applicable_review_type = args.get("applicable_review_type") or "general_task"
    user_id = (context or {}).get("user_id", "system")
    caller_is_admin = bool((context or {}).get("caller_is_admin"))

    max_retries = 5
    skill_id = version_id = None
    warnings: list[str] = []
    binding_results: list[dict] = []
    for attempt in range(max_retries):
        skill_code = _generate_skill_code(skill_name)
        try:
            with get_conn() as conn:
                skill_id = create_skill(conn, {
                    "skill_name": skill_name,
                    "skill_code": skill_code,
                    "skill_category": skill_category,
                    "applicable_review_type": applicable_review_type,
                    "execution_profile": "general_flexible",
                    "updated_by": user_id,
                })
                version_payload: Dict[str, Any] = {
                    "clinical_intent": clinical_intent,
                    "logic_notes": prompt_template,
                }
                if runtime_mode == "workflow":
                    version_payload.update({
                        "runtime_mode": "workflow",
                        "workflow_definition": _build_starter_workflow_definition(),
                    })
                else:
                    version_payload.update({
                        "input_schema": {
                            "source": "prompt_editor",
                            "fields": input_fields,
                        },
                        "output_schema": {
                            "source": "prompt_editor",
                            "model_config": model_config,
                            "skill_meta": skill_meta,
                        },
                        "rule_templates": [],
                        "risk_mapping_rules": [],
                    })
                    # Pass through runtime config if provided
                    if "runtime_mode" in args:
                        version_payload["runtime_mode"] = args["runtime_mode"]
                    if "agent_policy" in args:
                        version_payload["agent_policy"] = args["agent_policy"]
                version_id = create_skill_version(
                    conn,
                    skill_id,
                    version_payload,
                    caller_is_admin=caller_is_admin,
                )
                now = utc_now_iso()

                # Role-based file binding (from confirmed requirements)
                messages = (context or {}).get("_llm_messages", [])
                confirmed = _extract_confirmed_requirements(messages)
                auto_file_ids = (context or {}).get("file_ids", [])

                if confirmed and auto_file_ids:
                    from app.services.file_binding_service import create_file_binding

                    file_roles = confirmed.get("file_roles", [])
                    ref_ids = {f["file_id"] for f in file_roles if f.get("role") == "reference"}
                    ds_ids = {f["file_id"] for f in file_roles if f.get("role") == "data_source"}

                    sample_ids = {f["file_id"] for f in file_roles if f.get("role") == "sample"}

                    for fid in auto_file_ids:
                        if fid in ref_ids:
                            # reference → bind to KB (existing pipeline)
                            try:
                                create_file_binding(
                                    conn,
                                    skill_id=skill_id,
                                    file_id=fid,
                                    user_id=user_id,
                                    is_admin=False,
                                    binding_role="reference",
                                )
                                binding_results.append({"file_id": fid, "role": "reference", "status": "ok"})
                            except Exception as bind_exc:  # noqa: BLE001
                                logger.warning("KB-bind file %s to skill %s failed: %s", fid, skill_id, bind_exc)
                                warnings.append(f"reference 文件绑定失败（{fid}）: {bind_exc}")
                                binding_results.append({"file_id": fid, "role": "reference", "status": "failed", "reason": str(bind_exc)})
                        elif fid in ds_ids:
                            # data_source → PG table import (Stage II)
                            try:
                                file_info = _resolve_file_for_preview(conn, file_id=fid, user_id=user_id)
                                original_name = file_info["original_name"]
                                file_name = str(
                                    original_name
                                    or file_info.get("storage_key")
                                    or file_info.get("stored_path")
                                    or ""
                                )
                                suffix = Path(file_name).suffix.lower()
                                if suffix in (".csv", ".tsv"):
                                    from app.services.data_table_service import import_csv_as_table
                                    imported = import_csv_as_table(
                                        conn,
                                        skill_id,
                                        fid,
                                        file_info,
                                        original_name,
                                        owner_user_id=user_id,
                                    )
                                elif suffix == ".xlsx":
                                    from app.services.data_table_service import import_excel_as_table
                                    imported = import_excel_as_table(
                                        conn,
                                        skill_id,
                                        fid,
                                        file_info,
                                        original_name,
                                        owner_user_id=user_id,
                                    )
                                else:
                                    raise ValueError(f"不支持的 data_source 格式: {suffix or 'unknown'}")
                                if not imported:
                                    raise ValueError(f"文件 {original_name} 未导入任何数据表")
                                binding_results.append({"file_id": fid, "role": "data_source", "status": "ok"})
                            except Exception as ds_exc:  # noqa: BLE001
                                raise ValueError(f"data_source 文件导入失败（{fid}）: {ds_exc}") from ds_exc
                        elif fid in sample_ids:
                            # sample → bind with role=sample (prompt context only, not KB retrieval)
                            try:
                                create_file_binding(
                                    conn,
                                    skill_id=skill_id,
                                    file_id=fid,
                                    user_id=user_id,
                                    is_admin=False,
                                    binding_role="sample",
                                )
                                binding_results.append({"file_id": fid, "role": "sample", "status": "ok"})
                            except Exception as bind_exc:  # noqa: BLE001
                                logger.warning("Sample-bind file %s to skill %s failed: %s", fid, skill_id, bind_exc)
                                warnings.append(f"sample 文件绑定失败（{fid}）: {bind_exc}")
                                binding_results.append({"file_id": fid, "role": "sample", "status": "failed", "reason": str(bind_exc)})
                        else:
                            # unclassified → skip
                            logger.info("Skipping unclassified file %s", fid)
                elif auto_file_ids:
                    # Fallback: no confirmed requirements, bind all as KB (legacy behavior)
                    from app.services.file_binding_service import create_file_binding
                    for fid in auto_file_ids:
                        try:
                            create_file_binding(
                                conn,
                                skill_id=skill_id,
                                file_id=fid,
                                user_id=user_id,
                                is_admin=False,
                            )
                            binding_results.append({"file_id": fid, "role": "reference", "status": "ok"})
                        except Exception as bind_exc:  # noqa: BLE001
                            logger.warning("Auto-bind file %s to skill %s failed: %s", fid, skill_id, bind_exc)
                            warnings.append(f"文件自动绑定失败（{fid}）: {bind_exc}")
                            binding_results.append({"file_id": fid, "role": "reference", "status": "failed", "reason": str(bind_exc)})

                # Publish after file binding so bindings are part of the published version
                warnings.extend(
                    publish_version(
                        conn,
                        skill_id,
                        version_id,
                        release_note="AI 对话创建",
                        user_id=(context or {}).get("user_id"),
                        is_admin=caller_is_admin,
                        caller="skill_studio_ai_create",
                    )
                )
                listing_id = uuid.uuid4().hex
                execute(
                    conn,
                    """INSERT INTO skill_market_listings
                       (listing_id, skill_id, version_id, publisher_id,
                        source_type, status, created_at, updated_at)
                       VALUES (%s, %s, %s, %s, 'studio', 'published', %s, %s)
                    """,
                    (listing_id, skill_id, version_id, user_id, now, now),
                )
                install_id = uuid.uuid4().hex
                execute(
                    conn,
                    """INSERT INTO skill_installs
                       (install_id, user_id, listing_id, installed_skill_id,
                        installed_version_id, pin_version, status, installed_at, updated_at)
                       VALUES (%s, %s, %s, %s, %s, %s, 'active', %s, %s)
                       ON CONFLICT ON CONSTRAINT uq_installs_user_listing
                       DO UPDATE SET status = 'active', updated_at = EXCLUDED.updated_at
                    """,
                    (install_id, user_id, listing_id, skill_id, version_id, False, now, now),
                )

                conn.commit()
            break
        except Exception as exc:
            if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
                logger.warning(
                    "skill_code conflict '%s', retrying (%d/%d)",
                    skill_code, attempt + 1, max_retries,
                )
                continue
            logger.exception("Failed to create skill from chat")
            return json.dumps(
                {"ok": False, "error": f"创建失败: {str(exc)[:200]}"},
                ensure_ascii=False,
            )
    else:
        return json.dumps(
            {"ok": False, "error": "生成唯一 skill_code 失败，请重试"},
            ensure_ascii=False,
        )

    # Sign creation_token for cross-request skill reference
    creation_token = _sign_creation_token(skill_id, user_id)

    return json.dumps(
        {
            "ok": True,
            "skill_id": skill_id,
            "version_id": version_id,
            "skill_name": skill_name,
            "creation_token": creation_token,
            "editor_url": (
                f"/skill-studio/flow/{skill_id}"
                if runtime_mode == "workflow"
                else f"/skill-studio/prompt/{skill_id}"
            ),
            "activation_hint": (
                "workflow 已创建并发布。建议立即进入 Flow 编辑器继续补充子 Skill 节点和条件分支。"
                if runtime_mode == "workflow"
                else "技能已创建、发布并激活，可在 Chat 中通过 run_skill 直接调用。"
            ),
            "warnings": warnings,
            "binding_results": binding_results,
        },
        ensure_ascii=False,
    )


def _execute_test_skill_prompt(args: Dict[str, Any], *, context: Any = None) -> str:
    """Test a prompt template by calling LLM with substituted variables."""
    settings = get_settings()
    prompt_template = args.get("prompt_template", "")
    inputs = args.get("inputs") or {}
    model_name = args.get("model_name")

    if not prompt_template.strip():
        return json.dumps({"ok": False, "error": "prompt_template 不能为空"}, ensure_ascii=False)

    # Model whitelist validation
    if model_name:
        from app.services.system_settings_service import validate_llm_model_name

        try:
            with get_conn() as conn:
                validate_llm_model_name(conn, model_name)
        except ValueError:
            return json.dumps(
                {"ok": False, "error": f"不支持的模型: {model_name}"},
                ensure_ascii=False,
            )

    # {{var}} substitution
    resolved = re.sub(r"\{\{(\w+)\}\}", lambda m: str(inputs.get(m.group(1), "")), prompt_template)

    try:
        content, usage = _call_completion_sync(resolved, model=model_name)
    except Exception as exc:
        logger.exception("test_skill_prompt LLM call failed")
        return json.dumps(
            {"ok": False, "error": f"LLM 调用失败: {type(exc).__name__}"},
            ensure_ascii=False,
        )

    return json.dumps({
        "ok": True,
        "output": content,
        "usage": {"total_tokens": usage.get("total_tokens")} if usage else None,
    }, ensure_ascii=False)


def _execute_update_skill_prompt(args: Dict[str, Any], *, context: Any = None) -> str:
    """Update a skill's prompt by creating a new version. Requires creation_token."""
    from app.core.database import fetch_one, utc_now_iso
    from app.services.skill_service import create_skill_version, publish_version

    skill_id = (context or {}).get("created_skill_id")
    if not skill_id:
        return json.dumps({"ok": False, "error": "请先创建技能"}, ensure_ascii=False)

    with get_conn() as conn:
        # Hard-check execution_profile
        skill_row = fetch_one(
            conn, "SELECT execution_profile FROM skills WHERE skill_id = %s", (skill_id,)
        )
        if not skill_row or skill_row.get("execution_profile") != "general_flexible":
            return json.dumps(
                {"ok": False, "error": "仅支持 general_flexible 类型技能的更新"},
                ensure_ascii=False,
            )

        # Get latest version to copy schema from
        latest = fetch_one(
            conn,
            "SELECT * FROM skill_versions WHERE skill_id = %s ORDER BY created_at DESC LIMIT 1",
            (skill_id,),
        )
        if not latest:
            return json.dumps({"ok": False, "error": "未找到技能版本"}, ensure_ascii=False)

        # Build new version payload, copying from latest and overriding provided fields
        new_prompt = args.get("prompt_template") or latest.get("logic_notes", "")
        new_intent = args.get("clinical_intent") or latest.get("clinical_intent", "")

        # Parse existing schemas
        existing_input_schema = json.loads(latest.get("input_schema_json") or "{}")
        existing_output_schema = json.loads(latest.get("output_schema_json") or "{}")

        # Override input_fields if provided
        if args.get("input_fields"):
            new_input_fields = _normalize_input_fields(args["input_fields"])
            existing_input_schema["fields"] = new_input_fields

        # Update skill_meta if patterns or prompt changed
        patterns_provided = "patterns" in args
        prompt_changed = bool(args.get("prompt_template"))
        if patterns_provided or prompt_changed:
            from app.skills_runtime.skillmd_parser import normalize_skill_meta
            if patterns_provided:
                declared_raw = args.get("patterns")
            else:
                old_meta = existing_output_schema.get("skill_meta", {})
                declared_raw = old_meta.get("declared_patterns") if isinstance(old_meta, dict) else None
            skill_meta = normalize_skill_meta(
                declared_raw=declared_raw,
                frontmatter={},
                body=new_prompt,
                source_type="studio",
            )
            existing_output_schema["skill_meta"] = skill_meta

        version_label = f"ai-revision-{utc_now_iso()}"

        # Preserve runtime config from latest version
        existing_runtime_mode = latest.get("runtime_mode") or "default"
        existing_agent_policy = json.loads(latest.get("agent_policy_json") or "null")
        new_runtime_mode = args.get("runtime_mode") or existing_runtime_mode
        new_agent_policy = (
            args["agent_policy"]
            if "agent_policy" in args
            else (None if new_runtime_mode == "default" else existing_agent_policy)
        )
        if new_runtime_mode == "workflow":
            compiled_dsl = json.loads(latest.get("compiled_dsl_json") or "null")
            version_payload = {
                "version_label": version_label,
                "clinical_intent": new_intent,
                "logic_notes": new_prompt,
                "runtime_mode": "workflow",
                "workflow_definition": compiled_dsl if isinstance(compiled_dsl, dict) else _build_starter_workflow_definition(),
            }
        else:
            version_payload = {
                "version_label": version_label,
                "clinical_intent": new_intent,
                "logic_notes": new_prompt,
                "input_schema": existing_input_schema,
                "output_schema": existing_output_schema,
                "rule_templates": json.loads(latest.get("rule_templates_json") or "[]"),
                "risk_mapping_rules": json.loads(latest.get("risk_mapping_rules_json") or "[]"),
                "runtime_mode": new_runtime_mode,
                "agent_policy": new_agent_policy,
            }

        caller_is_admin = bool((context or {}).get("caller_is_admin"))
        version_id = create_skill_version(
            conn,
            skill_id,
            version_payload,
            caller_is_admin=caller_is_admin,
        )
        warnings = publish_version(
            conn,
            skill_id,
            version_id,
            release_note="AI 对话迭代优化",
            user_id=(context or {}).get("user_id"),
            is_admin=caller_is_admin,
            caller="skill_studio_ai_iterate",
        )
        conn.commit()

    return json.dumps({
        "ok": True,
        "version_id": version_id,
        "version_label": version_label,
        "warnings": warnings,
    }, ensure_ascii=False)


def _execute_eval_skill(args: dict, *, context: Any = None) -> str:
    """Execute a skill in real runtime environment for testing."""
    settings = get_settings()

    if not settings.studio_eval_skill_enabled:
        return json.dumps({"ok": False, "error": "eval_skill 已临时禁用"})

    skill_id = (context or {}).get("created_skill_id")
    if not skill_id:
        return json.dumps({"ok": False, "error": "请先创建技能再测试"})

    test_input = str(args.get("test_input", "")).strip()
    if not test_input:
        return json.dumps({"ok": False, "error": "test_input 不能为空"})

    user_id = (context or {}).get("user_id", "system")
    tcid = (context or {}).get("_tool_call_id", "")
    start_ts = time.monotonic()

    try:
        from app.core.database import fetch_one
        from app.services.general_task_service import run_skill_sync

        with get_conn() as conn:
            # Resolve version via caller's install (pin_version aware),
            # matching the real execution path in chat_tools.execute_run_skill.
            _install = fetch_one(
                conn,
                "SELECT installed_version_id, pin_version FROM skill_installs "
                "WHERE installed_skill_id = %s AND user_id IN ('system', %s) "
                "AND status = 'active' "
                "ORDER BY (user_id = %s) DESC LIMIT 1",
                (skill_id, user_id, user_id),
            )
            if not _install:
                return json.dumps({
                    "ok": False,
                    "error": "技能未安装，无法测试。请先在技能市场安装后再试。",
                })
            _pinned_vid = (
                _install.get("installed_version_id")
                if _install.get("pin_version") else None
            )
            if _pinned_vid:
                version = fetch_one(
                    conn,
                    "SELECT * FROM skill_versions WHERE skill_version_id = %s "
                    "AND (bundle_status IS NULL OR bundle_status = 'ready')",
                    (_pinned_vid,),
                )
            else:
                version = fetch_one(
                    conn,
                    "SELECT * FROM skill_versions WHERE skill_id = %s AND is_published = 1 "
                    "ORDER BY created_at DESC, skill_version_id DESC LIMIT 1",
                    (skill_id,),
                )
            if not version:
                return json.dumps({"ok": False, "error": "未找到已发布版本"})

            result = run_skill_sync(
                conn, skill_id=skill_id, version=dict(version),
                input_text=test_input, user_id=user_id, is_admin=False,
                lifecycle_enforcement="allow_non_active", run_purpose="studio_eval",
            )

        elapsed_ms = int((time.monotonic() - start_ts) * 1000)
        output = result.get("output") or ""
        truncated = len(output) > 4000

        logger.info(
            "eval_skill_detail tcid=%s skill_id=%s run_id=%s "
            "elapsed_ms=%d truncated=%s output_chars=%d",
            tcid, skill_id, result.get("run_id"), elapsed_ms, truncated, len(output),
        )

        return json.dumps({
            "ok": True,
            "output": output[:4000],
            "truncated": truncated,
            "output_chars": len(output),
            "warnings": result.get("warnings", []),
            "runtime_mode": result.get("runtime_mode"),
            "run_id": result.get("run_id"),
        }, ensure_ascii=False)

    except Exception as exc:
        elapsed_ms = int((time.monotonic() - start_ts) * 1000)
        logger.info(
            "eval_skill_detail tcid=%s skill_id=%s elapsed_ms=%d error=%s",
            tcid, skill_id, elapsed_ms, str(exc)[:200],
        )
        if str(exc).upper() == "SERVICE_UNAVAILABLE":
            return json.dumps({
                "ok": False,
                "error": "技能运行入口正在维护中，请稍后重试。",
            }, ensure_ascii=False)
        return json.dumps({
            "ok": False, "error": f"执行失败: {str(exc)[:300]}",
        }, ensure_ascii=False)


STUDIO_TOOL_EXECUTORS = {
    "propose_plan": _execute_propose_plan,
    "confirm_requirements": _execute_confirm_requirements,
    "create_skill_from_chat": _execute_create_skill,
    "preview_skill": _execute_preview_skill,
    "test_skill_prompt": _execute_test_skill_prompt,
    "update_skill_prompt": _execute_update_skill_prompt,
    "eval_skill": _execute_eval_skill,
}


# ─── Call context & timeout helpers ───────────────────────────────

def _build_call_context(tool_context: dict, tool_call_id: str) -> dict:
    """Create a call-scoped shallow copy with _tool_call_id.

    Each tool invocation gets its own snapshot so timeout-ed background
    threads keep their original _tool_call_id even after the dispatcher
    moves on to the next tool call.
    """
    return {**tool_context, "_tool_call_id": tool_call_id}


async def _run_tool_with_timeout(
    executor,
    tool_name: str,
    tool_call_id: str,
    args: dict,
    context: dict,
    timeout_seconds: int | float,
    pool: ThreadPoolExecutor,
) -> str:
    """Execute a studio tool in a thread pool with timeout.

    Returns JSON string: tool result on success,
    {"error": "工具执行超时"} on timeout,
    {"error": "工具执行失败: ..."} on exception.

    This is the SINGLE source of truth for terminal-state logging.
    Executor functions use INFO-level diagnostic logs only.
    """
    loop = asyncio.get_running_loop()
    skill_id = context.get("created_skill_id", "")
    t0 = time.monotonic()
    try:
        result = await asyncio.wait_for(
            loop.run_in_executor(
                pool,
                partial(executor, args, context=context),
            ),
            timeout=timeout_seconds,
        )
        elapsed_s = time.monotonic() - t0
        try:
            ok = json.loads(result).get("ok", True)
        except (json.JSONDecodeError, AttributeError):
            ok = True
        logger.log(
            logging.INFO if ok else logging.WARNING,
            "%s tool_name=%s tcid=%s elapsed_s=%.1f skill_id=%s",
            "studio_tool_ok" if ok else "studio_tool_fail",
            tool_name, tool_call_id, elapsed_s, skill_id,
        )
        return result
    except asyncio.TimeoutError:
        elapsed = time.monotonic() - t0
        logger.warning(
            "studio_tool_timeout tool_name=%s tcid=%s elapsed_s=%.1f limit_s=%d skill_id=%s",
            tool_name, tool_call_id, elapsed, timeout_seconds, skill_id,
        )
        return json.dumps({"error": "工具执行超时"}, ensure_ascii=False)
    except Exception as exc:
        logger.exception(
            "studio_tool_error tool_name=%s tcid=%s skill_id=%s error=%s",
            tool_name, tool_call_id, skill_id, type(exc).__name__,
        )
        return json.dumps(
            {"error": f"工具执行失败: {type(exc).__name__}"},
            ensure_ascii=False,
        )


# ─── Streaming endpoint ────────────────────────────────────────────

@router.post("/ai-create/messages")
async def api_studio_ai_create(
    req: StudioAICreateRequest,
    user_id: str = Depends(get_user_id),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """Stateless AI-guided skill creation. Streams Data Stream format."""
    settings = get_settings()

    # ── Resolve attached file structures for context injection ──
    _pattern_spec = load_prompt("meta", "skill_pattern_spec")
    system_prompt = _STUDIO_SYSTEM_PROMPT + ("\n\n" + _pattern_spec if _pattern_spec else "")

    if settings.studio_file_limit and len(req.file_ids) > settings.studio_max_files:
        raise HTTPException(
            status_code=400,
            detail=f"最多支持 {settings.studio_max_files} 个文件，当前 {len(req.file_ids)} 个",
        )

    file_structures: list[dict] = []
    if req.file_ids:
        from app.services.file_preview_service import format_file_context, read_file_structure
        with get_conn() as conn:
            for fid in req.file_ids[:settings.studio_max_files]:
                try:
                    file_info = _resolve_file_for_preview(conn, file_id=fid, user_id=user_id)
                    structure = read_file_structure(file_info)
                    structure["file_id"] = fid
                    structure["original_name"] = file_info["original_name"]
                    file_structures.append(structure)
                except (ValueError, FileNotFoundError):
                    logger.warning("Skipping inaccessible file %s for AI Create preview", fid)
        if file_structures:
            system_prompt += "\n\n" + format_file_context(file_structures)

    llm_messages: List[Dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        *_build_llm_messages(req.messages),
    ]

    tool_timeout = settings.llm_timeout_seconds + 10
    tool_context: Dict[str, Any] = {
        "user_id": user_id,
        "caller_is_admin": _current_user.is_admin,
    }
    if req.file_ids:
        tool_context["file_ids"] = req.file_ids
    if file_structures:
        tool_context["file_meta"] = {
            fs["file_id"]: {
                "extension": os.path.splitext(fs.get("original_name", ""))[1].lstrip(".").lower(),
                "original_name": fs.get("original_name", ""),
            }
            for fs in file_structures
        }

    # Restore created_skill_id from creation_token if present
    if req.creation_token:
        verified_skill_id = _verify_creation_token(req.creation_token, user_id)
        if verified_skill_id:
            tool_context["created_skill_id"] = verified_skill_id

    async def generate() -> AsyncGenerator[str, None]:
        nonlocal llm_messages
        max_rounds = 6
        stream_error = False

        try:
            for round_idx in range(max_rounds + 1):
                full_text: list[str] = []
                tool_calls_collected: list[dict] = []

                async for event in stream_chat_completion(
                    llm_messages,
                    tools=STUDIO_TOOLS,
                    max_tokens=8000,
                    task_name="skill_studio",
                    source_context={
                        "source_kind": "sandbox",
                        "source_id": f"skill_studio:{user_id}",
                        "user_id": user_id,
                    },
                ):
                    if event.type == "text":
                        full_text.append(event.data)
                        yield format_text_delta(event.data)
                    elif event.type == "tool_call_start":
                        yield format_tool_call_streaming_start(
                            event.data["id"], event.data["name"]
                        )
                    elif event.type == "tool_call_delta":
                        yield format_tool_call_delta(
                            event.data["id"], event.data["delta"]
                        )
                    elif event.type == "tool_call_done":
                        tool_calls_collected.append(event.data)
                        yield format_tool_call(
                            event.data["id"], event.data["name"], event.data["args"]
                        )

                if not tool_calls_collected:
                    break

                # Execute tools
                tool_context["_llm_messages"] = llm_messages
                loop = asyncio.get_running_loop()
                for tc in tool_calls_collected:
                    llm_messages.append({
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{
                            "id": tc["id"],
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": json.dumps(tc["args"], ensure_ascii=False),
                            },
                        }],
                    })

                    # Gate: confirm_requirements requires propose_plan + user ack first
                    if tc["name"] == "confirm_requirements":
                        if not _has_proposed_and_acked(llm_messages):
                            result = json.dumps({
                                "error": "必须先调用 propose_plan 并等待用户回复后，才能调用 confirm_requirements。"
                            }, ensure_ascii=False)
                            yield format_tool_result(tc["id"], result)
                            llm_messages.append({
                                "role": "tool",
                                "tool_call_id": tc["id"],
                                "content": result,
                            })
                            continue

                    # Gate: preview_skill / create_skill_from_chat require a confirm
                    # that is newer than the latest propose_plan (defends against
                    # reusing a stale confirm after the LLM proposes a revision).
                    if tc["name"] in ("preview_skill", "create_skill_from_chat"):
                        if not _has_fresh_confirmed_requirements(llm_messages):
                            result = json.dumps({
                                "error": (
                                    "必须先调用 confirm_requirements 并获得 status=complete，"
                                    "且 confirm 必须在最新的 propose_plan 之后产生。"
                                    "如果你刚 propose_plan 修订了方案，请先用最新的判定再调一次 confirm_requirements。"
                                )
                            }, ensure_ascii=False)
                            yield format_tool_result(tc["id"], result)
                            llm_messages.append({
                                "role": "tool",
                                "tool_call_id": tc["id"],
                                "content": result,
                            })
                            continue

                        if settings.studio_file_role_gate:
                            stale_err = _validate_confirmed_vs_current(llm_messages, tool_context)
                            if stale_err:
                                result = json.dumps({"error": stale_err}, ensure_ascii=False)
                                yield format_tool_result(tc["id"], result)
                                llm_messages.append({
                                    "role": "tool",
                                    "tool_call_id": tc["id"],
                                    "content": result,
                                })
                                continue

                    executor = STUDIO_TOOL_EXECUTORS.get(tc["name"])
                    if executor is None:
                        result = json.dumps(
                            {"error": f"未知工具: {tc['name']}"},
                            ensure_ascii=False,
                        )
                    else:
                        configured = TOOL_TIMEOUTS.get(tc["name"], tool_timeout)
                        per_tool_timeout = (settings.llm_timeout_seconds + 10) if configured is None else configured
                        call_ctx = _build_call_context(tool_context, tc["id"])
                        result = await _run_tool_with_timeout(
                            executor, tc["name"], tc["id"], tc["args"], call_ctx,
                            per_tool_timeout, _TOOL_EXECUTOR_POOL,
                        )

                    yield format_tool_result(tc["id"], result)

                    # If create_skill succeeded, update tool_context for same-request follow-up tools
                    if tc["name"] == "create_skill_from_chat":
                        try:
                            create_result = json.loads(result)
                            if create_result.get("ok") and create_result.get("skill_id"):
                                tool_context["created_skill_id"] = create_result["skill_id"]
                        except (json.JSONDecodeError, TypeError):
                            pass

                    llm_messages.append({
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": result,
                    })

        except Exception as exc:
            logger.exception("Studio stream error")
            stream_error = True
            yield format_data_part([{
                "type": "error",
                "message": f"生成回复时出错: {type(exc).__name__}",
            }])

        yield format_finish(finish_reason="error" if stream_error else "stop")

    return StreamingResponse(generate(), headers=data_stream_headers())
