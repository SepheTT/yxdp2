# 聊天引导式 Skill 创建 — 完整实现方案

> 核心思路：用户用自然语言描述需求 → LLM 多轮对话逐步提炼 →
> 每轮对话实时生成/更新 Skill 结构化配置 → 用户随时可切到手动编辑器微调

---

## 一、产品交互设计

```
┌─────────────────────────────────────────────────────────────────┐
│  创建新 Skill                                          [保存]  │
├────────────────────────────────┬────────────────────────────────┤
│                                │                                │
│  💬 对话区（左侧 55%）         │  📋 实时预览（右侧 45%）       │
│                                │                                │
│  ┌──────────────────────────┐  │  Tabs: [配置预览] [表单预览]   │
│  │ 🤖 你好！告诉我你想创建  │  │                                │
│  │    什么样的 Skill，我来   │  │  ┌────────────────────────┐   │
│  │    帮你搭建。            │  │  │                        │   │
│  │                          │  │  │  Skill: 处方点评助手    │   │
│  │    你可以：              │  │  │                        │   │
│  │    · 描述使用场景        │  │  │  字段:                  │   │
│  │    · 上传参考文档        │  │  │  ✅ 患者信息 (textarea) │   │
│  │    · 粘贴已有的 Prompt   │  │  │  ✅ 处方药品 (textarea) │   │
│  └──────────────────────────┘  │  │  ✅ 诊断    (text)     │   │
│                                │  │  ⏳ 过敏史  (待确认)    │   │
│  ┌──────────────────────────┐  │  │                        │   │
│  │ 👤 我想做一个处方合理性   │  │  │  Prompt: 已生成 ✅     │   │
│  │    点评的skill，输入处方  │  │  │  模型: claude-sonnet    │   │
│  │    信息后自动分析合理性   │  │  │                        │   │
│  └──────────────────────────┘  │  └────────────────────────┘   │
│                                │                                │
│  ┌──────────────────────────┐  │  ┌────────────────────────┐   │
│  │ 🤖 好的！处方点评 Skill  │  │  │  [表单预览 Tab]         │   │
│  │    我帮你梳理一下：      │  │  │                        │   │
│  │                          │  │  │  患者信息              │   │
│  │    需要用户输入的信息：   │  │  │  ┌──────────────────┐  │   │
│  │    1. 患者基本信息       │  │  │  │                  │  │   │
│  │    2. 处方药品列表       │  │  │  └──────────────────┘  │   │
│  │    3. 临床诊断           │  │  │                        │   │
│  │                          │  │  │  处方药品              │   │
│  │    还需要了解：          │  │  │  ┌──────────────────┐  │   │
│  │    · 要不要检查过敏史？   │  │  │  │                  │  │   │
│  │    · 是否需要参考医保目录？│  │  │  └──────────────────┘  │   │
│  │                          │  │  │                        │   │
│  │    [要检查过敏] [不需要]  │  │  │  [测试运行]            │   │
│  │    [参考医保]  [暂不需要] │  │  └────────────────────────┘   │
│  └──────────────────────────┘  │                                │
│                                │  ────────────────────────────  │
│  ┌────────────────────┐       │                                │
│  │ 消息输入...    📎 🎤│       │  [切换到手动编辑器 →]          │
│  └────────────────────┘       │                                │
├────────────────────────────────┴────────────────────────────────┤
│  进度条：[基本信息 ✅] [输入字段 ✅] [Prompt ⏳] [测试 ○]      │
└─────────────────────────────────────────────────────────────────┘
```

核心交互：
- **左侧对话**：用户自然语言描述 → LLM 提问引导 → 快捷按钮辅助回答
- **右侧预览**：每轮对话后实时更新 Skill 配置预览 + 表单效果预览
- **底部进度**：明确告知用户当前在哪一步，还差什么
- **随时切换**：任何时候都可以切到手动编辑器，对话已生成的内容自动填充

---

## 二、核心架构

```
用户消息
  │
  ▼
┌──────────────────────────────────────────────────┐
│ Python 后端 /api/skill/chat                       │
│                                                    │
│  ┌──────────────┐    ┌─────────────────────────┐  │
│  │ 对话历史      │───▶│  LLM（带 System Prompt） │  │
│  │ messages[]    │    │                         │  │
│  └──────────────┘    │  职责：                  │  │
│                      │  1. 理解用户意图          │  │
│  ┌──────────────┐    │  2. 提出引导问题          │  │
│  │ 当前 Skill   │───▶│  3. 输出结构化 Skill 更新 │  │
│  │ 配置快照      │    │                         │  │
│  └──────────────┘    └──────────┬──────────────┘  │
│                                 │                  │
│                                 ▼                  │
│                      ┌─────────────────────────┐  │
│                      │  响应解析                │  │
│                      │                         │  │
│                      │  LLM 返回两部分：        │  │
│                      │  1. reply: 对话文本      │  │
│                      │  2. skill_update: 结构化 │  │
│                      │     Skill 配置增量更新   │  │
│                      │  3. stage: 当前阶段      │  │
│                      │  4. suggestions: 快捷按钮│  │
│                      └──────────┬──────────────┘  │
│                                 │                  │
└─────────────────────────────────┼──────────────────┘
                                  │
                                  ▼
                        前端同时更新两个区域：
                        ├── 对话区：显示 reply
                        └── 预览区：合并 skill_update
```

关键设计决策：**LLM 每轮回复同时返回「对话文本」和「结构化数据」**，
前端不需要二次解析，直接拿结构化数据更新预览。

---

## 三、后端实现

### 3.1 System Prompt（引导策略的核心）

```python
# prompts/skill_builder_system.py

SKILL_BUILDER_SYSTEM = """你是一个 Skill 创建助手。你的任务是通过对话引导用户创建一个 AI Skill。

## 你的工作流程

按以下阶段引导用户，每个阶段聚焦一个主题，不要一次问太多：

### 阶段 1：理解意图（stage: "intent"）
- 理解用户想创建什么 Skill
- 确认使用场景和目标用户
- 如果用户上传了文档或粘贴了内容，从中提取关键信息

### 阶段 2：定义输入（stage: "inputs"）
- 梳理 Skill 需要用户输入哪些信息
- 为每个字段确定类型、是否必填、分组
- 每次最多确认 3-4 个字段，多了分批确认

### 阶段 3：生成 Prompt（stage: "prompt"）
- 基于已确认的信息生成完整的 prompt_template
- 向用户展示生成的 Prompt 要点，征求修改意见
- 根据反馈迭代优化

### 阶段 4：配置与测试（stage: "config"）
- 推荐合适的模型和参数
- 引导用户进行测试运行
- 根据测试结果优化

## 回复格式

你必须严格按以下 JSON 格式回复，不要输出任何其他内容：

```json
{
  "reply": "你的对话回复文本，支持 Markdown",
  "stage": "intent | inputs | prompt | config | done",
  "skill_update": {
    // 仅包含本轮需要更新的字段，null 表示不更新
    "name": "Skill 名称" | null,
    "description": "一句话描述" | null,
    "category": "分类" | null,
    "prompt_template": "完整的 prompt 模板" | null,
    "input_schema": [...] | null,
    "model_config": {...} | null
  },
  "suggestions": [
    // 0-4 个快捷回复按钮，帮助用户快速回答
    {"label": "按钮文字", "value": "点击后发送的消息"}
  ]
}
```

## 重要规则

1. 每轮只聚焦一个问题，不要信息轰炸
2. 提供 suggestions 快捷按钮降低用户输入成本
3. skill_update 是增量的，只更新本轮确认的字段
4. input_schema 中的每个字段格式：
   {"key": "xxx", "label": "显示名", "type": "text|number|textarea|select|...",
    "required": true/false, "group": "分组名", "span": 1|2,
    "placeholder": "提示文字", "options": [...]}
5. prompt_template 中用 {{key}} 引用输入字段
6. 当所有信息收集完毕，stage 设为 "done"
7. 语气友好专业，像一个有经验的产品经理在帮用户梳理需求
"""
```

### 3.2 Chat API

```python
# api/skills/chat.py
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from litellm import completion
import json

router = APIRouter()

class ChatMessage(BaseModel):
    role: str       # "user" | "assistant"
    content: str    # 用户消息 或 之前的 LLM reply

class SkillChatRequest(BaseModel):
    messages: list[ChatMessage]
    current_skill: dict | None = None   # 前端传来的当前 Skill 配置快照

class SkillChatResponse(BaseModel):
    reply: str
    stage: str
    skill_update: dict
    suggestions: list[dict]


@router.post("/api/skill/chat")
async def skill_chat(req: SkillChatRequest):
    """引导式 Skill 创建对话"""

    # 构造系统消息，注入当前 Skill 配置作为上下文
    system_msg = SKILL_BUILDER_SYSTEM
    if req.current_skill:
        system_msg += f"\n\n## 当前已确认的 Skill 配置\n```json\n{json.dumps(req.current_skill, ensure_ascii=False, indent=2)}\n```"

    messages = [
        {"role": "system", "content": system_msg},
        *[{"role": m.role, "content": m.content} for m in req.messages],
    ]

    response = await completion(
        model="claude-sonnet",
        messages=messages,
        temperature=0.3,
        response_format={"type": "json_object"},
    )

    # 解析结构化响应
    result = json.loads(response.choices[0].message.content)

    return SkillChatResponse(
        reply=result.get("reply", ""),
        stage=result.get("stage", "intent"),
        skill_update=result.get("skill_update", {}),
        suggestions=result.get("suggestions", []),
    )


# ── 流式版本（用户体验更好）──

@router.post("/api/skill/chat/stream")
async def skill_chat_stream(req: SkillChatRequest):
    """流式版本：先流式输出 reply，最后一次性输出结构化数据"""

    system_msg = SKILL_BUILDER_SYSTEM
    if req.current_skill:
        system_msg += f"\n\n## 当前已确认的 Skill 配置\n```json\n{json.dumps(req.current_skill, ensure_ascii=False, indent=2)}\n```"

    messages = [
        {"role": "system", "content": system_msg},
        *[{"role": m.role, "content": m.content} for m in req.messages],
    ]

    async def generate():
        full_content = ""
        response = await completion(
            model="claude-sonnet",
            messages=messages,
            temperature=0.3,
            response_format={"type": "json_object"},
            stream=True,
        )

        async for chunk in response:
            delta = chunk.choices[0].delta.content or ""
            full_content += delta

            # 尝试实时解析出 reply 部分进行流式推送
            # 因为 JSON 是整体返回的，我们用一个技巧：
            # 检测 reply 字段是否已经闭合
            try:
                partial = extract_partial_reply(full_content)
                if partial:
                    yield f"data: {json.dumps({'type': 'reply_delta', 'content': delta})}\n\n"
            except:
                pass

        # 最终解析完整 JSON
        try:
            result = json.loads(full_content)
            yield f"data: {json.dumps({'type': 'complete', 'data': result})}\n\n"
        except json.JSONDecodeError:
            yield f"data: {json.dumps({'type': 'error', 'message': '解析失败'})}\n\n"

        yield "data: [DONE]\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream")
```

### 3.3 更实用的方案：两次调用拆分

上面的流式 JSON 解析比较脆弱。更稳定的做法是拆成两步：

```python
@router.post("/api/skill/chat/v2")
async def skill_chat_v2(req: SkillChatRequest):
    """
    两步法：
    1. 第一次调用：流式生成对话回复（纯文本，用户可以实时看到）
    2. 第二次调用：根据对话历史生成结构化 Skill 更新（JSON，非流式）
    """

    system_msg = SKILL_BUILDER_SYSTEM_REPLY_ONLY  # 只生成对话文本的 prompt
    if req.current_skill:
        system_msg += f"\n\n当前 Skill 配置：\n{json.dumps(req.current_skill, ensure_ascii=False)}"

    messages = [
        {"role": "system", "content": system_msg},
        *[{"role": m.role, "content": m.content} for m in req.messages],
    ]

    async def generate():
        # ── 第 1 步：流式对话回复 ──
        full_reply = ""
        response = await completion(
            model="claude-sonnet",
            messages=messages,
            temperature=0.3,
            stream=True,
        )
        async for chunk in response:
            delta = chunk.choices[0].delta.content or ""
            full_reply += delta
            yield f"data: {json.dumps({'type': 'reply_delta', 'content': delta})}\n\n"

        # ── 第 2 步：结构化提取（回复完成后） ──
        extract_response = await completion(
            model="claude-sonnet",
            messages=[
                {"role": "system", "content": SKILL_EXTRACTOR_SYSTEM},
                {"role": "user", "content": json.dumps({
                    "conversation": [m.dict() for m in req.messages],
                    "latest_reply": full_reply,
                    "current_skill": req.current_skill,
                }, ensure_ascii=False)},
            ],
            temperature=0,
            response_format={"type": "json_object"},
        )

        structured = json.loads(extract_response.choices[0].message.content)
        yield f"data: {json.dumps({'type': 'skill_update', 'data': structured})}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream")


# 提取器的 System Prompt
SKILL_EXTRACTOR_SYSTEM = """分析以下对话历史和最新回复，提取结构化的 Skill 配置更新。

仅返回 JSON：
{
  "stage": "intent | inputs | prompt | config | done",
  "skill_update": {
    "name": "..." | null,
    "description": "..." | null,
    "prompt_template": "..." | null,
    "input_schema": [...] | null,
    "model_config": {...} | null
  },
  "suggestions": [
    {"label": "按钮文字", "value": "点击后发送的内容"}
  ]
}

规则：
- skill_update 中只包含本轮新确认/变更的字段，未变的设为 null
- input_schema 如果有更新，返回完整的字段列表（不是增量）
- suggestions 提供 2-4 个帮助用户快速回答的选项
"""
```

两步法的优势：
- 对话回复实时流式显示，用户体验好
- 结构化提取独立调用，JSON 格式稳定不会中途断裂
- 两个 prompt 各司其职，比一个 prompt 同时干两件事更可靠

---

## 四、前端实现

### 4.1 类型定义

```typescript
// lib/skill-chat-types.ts

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: number;
}

export interface Suggestion {
  label: string;
  value: string;
}

export type BuildStage = 'intent' | 'inputs' | 'prompt' | 'config' | 'done';

export interface SkillUpdate {
  name?: string | null;
  description?: string | null;
  category?: string | null;
  prompt_template?: string | null;
  input_schema?: FieldSchema[] | null;
  model_config?: {
    model: string;
    temperature: number;
    max_tokens: number;
  } | null;
}

export interface StreamEvent {
  type: 'reply_delta' | 'skill_update' | 'error';
  content?: string;
  data?: {
    stage: BuildStage;
    skill_update: SkillUpdate;
    suggestions: Suggestion[];
  };
  message?: string;
}
```

### 4.2 核心 Hook

```typescript
// hooks/use-skill-chat.ts
import { useState, useCallback, useRef } from 'react';
import type {
  ChatMessage, Suggestion, BuildStage, SkillUpdate, StreamEvent,
} from '@/lib/skill-chat-types';
import type { PromptSkillData, FieldSchema } from '@/lib/skill-types';

// 深度合并：只更新非 null 字段
function mergeSkillUpdate(
  current: Partial<PromptSkillData>,
  update: SkillUpdate,
): Partial<PromptSkillData> {
  const merged = { ...current };

  if (update.prompt_template !== undefined && update.prompt_template !== null) {
    merged.prompt_template = update.prompt_template;
  }
  if (update.input_schema !== undefined && update.input_schema !== null) {
    merged.input_schema = update.input_schema;
  }
  if (update.model_config !== undefined && update.model_config !== null) {
    merged.model_config = update.model_config;
  }
  return merged;
}

export function useSkillChat() {
  // 对话状态
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [isStreaming, setIsStreaming] = useState(false);
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);

  // Skill 构建状态
  const [stage, setStage] = useState<BuildStage>('intent');
  const [skillName, setSkillName] = useState('');
  const [skillDescription, setSkillDescription] = useState('');
  const [skillCategory, setSkillCategory] = useState('');
  const [skillData, setSkillData] = useState<Partial<PromptSkillData>>({
    prompt_template: '',
    input_schema: [],
    model_config: { model: 'claude-sonnet', temperature: 0.3, max_tokens: 4096 },
  });

  // 中断控制
  const abortRef = useRef<AbortController | null>(null);

  // 获取当前 Skill 快照（传给后端作为上下文）
  const getSkillSnapshot = useCallback(() => ({
    name: skillName || null,
    description: skillDescription || null,
    category: skillCategory || null,
    ...skillData,
  }), [skillName, skillDescription, skillCategory, skillData]);

  // 发送消息
  const sendMessage = useCallback(async (content: string) => {
    if (!content.trim() || isStreaming) return;

    // 添加用户消息
    const userMsg: ChatMessage = {
      id: `user-${Date.now()}`,
      role: 'user',
      content: content.trim(),
      timestamp: Date.now(),
    };

    const newMessages = [...messages, userMsg];
    setMessages(newMessages);
    setSuggestions([]);  // 清除旧的快捷按钮
    setIsStreaming(true);

    // 占位 assistant 消息（流式填充）
    const assistantId = `assistant-${Date.now()}`;
    const assistantMsg: ChatMessage = {
      id: assistantId,
      role: 'assistant',
      content: '',
      timestamp: Date.now(),
    };
    setMessages([...newMessages, assistantMsg]);

    try {
      abortRef.current = new AbortController();

      const res = await fetch('/api/skill/chat/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          messages: newMessages.map((m) => ({
            role: m.role,
            content: m.content,
          })),
          current_skill: getSkillSnapshot(),
        }),
        signal: abortRef.current.signal,
      });

      const reader = res.body!.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let fullReply = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });

        // 解析 SSE 事件
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';

        for (const line of lines) {
          if (!line.startsWith('data: ')) continue;
          const data = line.slice(6);
          if (data === '[DONE]') continue;

          try {
            const event: StreamEvent = JSON.parse(data);

            if (event.type === 'reply_delta' && event.content) {
              // 流式更新对话文本
              fullReply += event.content;
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantId
                    ? { ...m, content: fullReply }
                    : m
                )
              );
            }

            if (event.type === 'skill_update' && event.data) {
              // 更新 Skill 配置
              const { stage: newStage, skill_update, suggestions: newSuggestions } = event.data;

              setStage(newStage);
              setSuggestions(newSuggestions || []);

              if (skill_update.name) setSkillName(skill_update.name);
              if (skill_update.description) setSkillDescription(skill_update.description);
              if (skill_update.category) setSkillCategory(skill_update.category);

              setSkillData((prev) => mergeSkillUpdate(prev, skill_update));
            }
          } catch {
            // 忽略解析错误
          }
        }
      }
    } catch (err: any) {
      if (err.name !== 'AbortError') {
        console.error('Chat error:', err);
        // 可以在 assistantMsg 后追加错误提示
      }
    } finally {
      setIsStreaming(false);
    }
  }, [messages, isStreaming, getSkillSnapshot]);

  // 中断生成
  const stopGeneration = useCallback(() => {
    abortRef.current?.abort();
    setIsStreaming(false);
  }, []);

  // 点击快捷按钮
  const selectSuggestion = useCallback((suggestion: Suggestion) => {
    sendMessage(suggestion.value);
  }, [sendMessage]);

  // 导出为完整 Skill（切换到手动编辑器时用）
  const exportToSkill = useCallback(() => ({
    id: `skill_${Date.now()}`,
    name: skillName || '未命名 Skill',
    description: skillDescription,
    category: skillCategory,
    icon: 'Sparkles',
    tags: [],
    type: 'prompt' as const,
    default_model: skillData.model_config?.model || 'claude-sonnet',
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
    data: {
      prompt_template: skillData.prompt_template || '',
      input_schema: skillData.input_schema || [],
      model_config: skillData.model_config || {
        model: 'claude-sonnet',
        temperature: 0.3,
        max_tokens: 4096,
      },
    },
  }), [skillName, skillDescription, skillCategory, skillData]);

  return {
    // 对话
    messages,
    isStreaming,
    suggestions,
    sendMessage,
    stopGeneration,
    selectSuggestion,

    // Skill 构建进度
    stage,
    skillName,
    skillDescription,
    skillData,

    // 导出
    exportToSkill,
  };
}
```

### 4.3 对话页面组件

```tsx
// app/skills/new/page.tsx
'use client';

import { useState, useRef, useEffect } from 'react';
import { useRouter } from 'next/navigation';
import {
  ResizableHandle, ResizablePanel, ResizablePanelGroup,
} from '@/components/ui/resizable';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { ScrollArea } from '@/components/ui/scroll-area';
import { Badge } from '@/components/ui/badge';
import { Card, CardHeader, CardTitle, CardContent } from '@/components/ui/card';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Progress } from '@/components/ui/progress';
import {
  Send, StopCircle, Paperclip, Pencil, Sparkles,
  CheckCircle2, Circle, Loader2, ArrowRight,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { useSkillChat } from '@/hooks/use-skill-chat';
import { SkillFormRenderer } from '@/components/skill-runner/SkillFormRenderer';
import ReactMarkdown from 'react-markdown';

// ── 阶段配置 ──
const STAGES = [
  { key: 'intent',  label: '理解意图',   icon: '💡' },
  { key: 'inputs',  label: '定义输入',   icon: '📝' },
  { key: 'prompt',  label: '生成Prompt', icon: '🤖' },
  { key: 'config',  label: '配置测试',   icon: '⚙️' },
  { key: 'done',    label: '完成',       icon: '✅' },
] as const;

export default function CreateSkillPage() {
  const router = useRouter();
  const {
    messages, isStreaming, suggestions,
    sendMessage, stopGeneration, selectSuggestion,
    stage, skillName, skillDescription, skillData,
    exportToSkill,
  } = useSkillChat();

  const [input, setInput] = useState('');
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // 自动滚动到底部
  useEffect(() => {
    scrollRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  // 发送消息
  const handleSend = () => {
    if (!input.trim()) return;
    sendMessage(input);
    setInput('');
    inputRef.current?.focus();
  };

  // 键盘快捷键
  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  // 切换到手动编辑器
  const switchToEditor = () => {
    const skill = exportToSkill();
    // 保存到后端，然后跳转
    fetch('/api/skills', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(skill),
    })
    .then((r) => r.json())
    .then((saved) => router.push(`/skills/${saved.id}/edit`));
  };

  // 当前阶段索引
  const stageIndex = STAGES.findIndex((s) => s.key === stage);
  const progress = ((stageIndex + 1) / STAGES.length) * 100;

  return (
    <div className="h-screen flex flex-col">
      {/* ── 顶部栏 ── */}
      <header className="flex items-center justify-between px-4 py-2
                          border-b shrink-0">
        <div className="flex items-center gap-3">
          <Sparkles className="h-5 w-5 text-primary" />
          <span className="font-semibold">
            {skillName || '创建新 Skill'}
          </span>
          {skillDescription && (
            <span className="text-sm text-muted-foreground truncate max-w-[300px]">
              {skillDescription}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={switchToEditor}>
            <Pencil className="h-3 w-3 mr-1" />
            切换到编辑器
          </Button>
          {stage === 'done' && (
            <Button size="sm" onClick={switchToEditor}>
              完成创建
              <ArrowRight className="h-3 w-3 ml-1" />
            </Button>
          )}
        </div>
      </header>

      {/* ── 进度条 ── */}
      <div className="px-4 py-2 border-b bg-muted/30 shrink-0">
        <div className="flex items-center gap-4">
          {STAGES.map((s, i) => (
            <div key={s.key}
                 className={cn(
                   "flex items-center gap-1.5 text-xs transition-colors",
                   i < stageIndex && "text-primary",
                   i === stageIndex && "text-primary font-medium",
                   i > stageIndex && "text-muted-foreground",
                 )}>
              {i < stageIndex ? (
                <CheckCircle2 className="h-3.5 w-3.5" />
              ) : i === stageIndex ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Circle className="h-3.5 w-3.5" />
              )}
              <span>{s.icon} {s.label}</span>
            </div>
          ))}
        </div>
        <Progress value={progress} className="mt-2 h-1" />
      </div>

      {/* ── 主体：对话 + 预览 ── */}
      <ResizablePanelGroup direction="horizontal" className="flex-1">

        {/* 左侧：对话区 */}
        <ResizablePanel defaultSize={55} minSize={40}>
          <div className="flex flex-col h-full">

            {/* 消息列表 */}
            <ScrollArea className="flex-1 px-4 py-4">
              <div className="space-y-4 max-w-[640px] mx-auto">

                {/* 初始欢迎消息 */}
                {messages.length === 0 && (
                  <WelcomeMessage onSelect={(v) => sendMessage(v)} />
                )}

                {/* 对话消息 */}
                {messages.map((msg) => (
                  <MessageBubble key={msg.id} message={msg} />
                ))}

                {/* 快捷回复按钮 */}
                {suggestions.length > 0 && !isStreaming && (
                  <div className="flex flex-wrap gap-2 pl-10">
                    {suggestions.map((s, i) => (
                      <Button
                        key={i}
                        variant="outline"
                        size="sm"
                        className="text-xs h-7"
                        onClick={() => selectSuggestion(s)}
                      >
                        {s.label}
                      </Button>
                    ))}
                  </div>
                )}

                <div ref={scrollRef} />
              </div>
            </ScrollArea>

            {/* 输入框 */}
            <div className="border-t p-4 shrink-0">
              <div className="flex items-end gap-2 max-w-[640px] mx-auto">
                <Button variant="ghost" size="icon" className="shrink-0 h-9 w-9">
                  <Paperclip className="h-4 w-4" />
                </Button>
                <Textarea
                  ref={inputRef}
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={handleKeyDown}
                  placeholder="描述你想创建的 Skill..."
                  className="min-h-[40px] max-h-[120px] resize-none"
                  rows={1}
                />
                {isStreaming ? (
                  <Button variant="outline" size="icon"
                          className="shrink-0 h-9 w-9"
                          onClick={stopGeneration}>
                    <StopCircle className="h-4 w-4" />
                  </Button>
                ) : (
                  <Button size="icon" className="shrink-0 h-9 w-9"
                          onClick={handleSend}
                          disabled={!input.trim()}>
                    <Send className="h-4 w-4" />
                  </Button>
                )}
              </div>
            </div>
          </div>
        </ResizablePanel>

        <ResizableHandle withHandle />

        {/* 右侧：实时预览 */}
        <ResizablePanel defaultSize={45} minSize={30}>
          <SkillPreviewPanel
            skillName={skillName}
            skillData={skillData}
            stage={stage}
          />
        </ResizablePanel>
      </ResizablePanelGroup>
    </div>
  );
}


// ── 子组件 ──

function WelcomeMessage({ onSelect }: { onSelect: (v: string) => void }) {
  const starters = [
    { label: '处方合理性点评', value: '我想创建一个处方合理性点评的 Skill，输入处方和患者信息后自动分析' },
    { label: '病历质控检查', value: '帮我创建一个病历质量检查的 Skill，能发现病历中的常见问题' },
    { label: '医学文献摘要', value: '我想创建一个 Skill，输入一篇医学文献自动生成结构化摘要' },
    { label: '从文档创建', value: '我有一份现成的业务规范文档，想基于它创建 Skill' },
  ];

  return (
    <div className="space-y-4 py-8">
      <div className="flex items-start gap-3">
        <div className="h-8 w-8 rounded-full bg-primary/10 flex items-center
                        justify-center shrink-0">
          <Sparkles className="h-4 w-4 text-primary" />
        </div>
        <div className="space-y-3">
          <p className="text-sm leading-relaxed">
            你好！我来帮你创建一个新的 Skill。
            告诉我你想让这个 Skill 做什么，我会一步步帮你搭建。
          </p>
          <p className="text-xs text-muted-foreground">
            你可以直接描述，也可以选择一个模板开始：
          </p>
          <div className="flex flex-wrap gap-2">
            {starters.map((s) => (
              <Button
                key={s.label}
                variant="outline"
                size="sm"
                className="text-xs h-7"
                onClick={() => onSelect(s.value)}
              >
                {s.label}
              </Button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

function MessageBubble({ message }: { message: ChatMessage }) {
  const isUser = message.role === 'user';

  return (
    <div className={cn("flex items-start gap-3", isUser && "flex-row-reverse")}>
      <div className={cn(
        "h-7 w-7 rounded-full flex items-center justify-center shrink-0 text-xs",
        isUser ? "bg-primary text-primary-foreground" : "bg-muted",
      )}>
        {isUser ? '你' : '✨'}
      </div>
      <div className={cn(
        "rounded-xl px-3.5 py-2.5 max-w-[85%] text-sm leading-relaxed",
        isUser
          ? "bg-primary text-primary-foreground"
          : "bg-muted",
      )}>
        {isUser ? (
          <p className="whitespace-pre-wrap">{message.content}</p>
        ) : (
          <ReactMarkdown className="prose prose-sm max-w-none
                                     dark:prose-invert
                                     [&>p]:my-1.5 [&>ul]:my-1.5">
            {message.content || '思考中...'}
          </ReactMarkdown>
        )}
      </div>
    </div>
  );
}

function SkillPreviewPanel({
  skillName, skillData, stage,
}: {
  skillName: string;
  skillData: Partial<PromptSkillData>;
  stage: BuildStage;
}) {
  const fields = skillData.input_schema || [];
  const hasPrompt = !!skillData.prompt_template;

  return (
    <div className="h-full flex flex-col">
      <Tabs defaultValue="config" className="h-full flex flex-col">
        <TabsList className="mx-4 mt-2 w-fit shrink-0">
          <TabsTrigger value="config">配置预览</TabsTrigger>
          <TabsTrigger value="form" disabled={fields.length === 0}>
            表单预览
          </TabsTrigger>
          <TabsTrigger value="prompt" disabled={!hasPrompt}>
            Prompt
          </TabsTrigger>
        </TabsList>

        {/* 配置总览 */}
        <TabsContent value="config" className="flex-1 overflow-auto px-4 pb-4">
          <div className="space-y-3 pt-2">
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">基本信息</CardTitle>
              </CardHeader>
              <CardContent className="text-sm space-y-1.5">
                <div className="flex justify-between">
                  <span className="text-muted-foreground">名称</span>
                  <span>{skillName || '—'}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-muted-foreground">模型</span>
                  <span>{skillData.model_config?.model || '—'}</span>
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm flex items-center justify-between">
                  输入字段
                  <Badge variant="secondary" className="text-[10px]">
                    {fields.length} 个
                  </Badge>
                </CardTitle>
              </CardHeader>
              <CardContent>
                {fields.length === 0 ? (
                  <p className="text-xs text-muted-foreground">
                    等待对话确认...
                  </p>
                ) : (
                  <div className="space-y-1.5">
                    {fields.map((f) => (
                      <div key={f.key}
                           className="flex items-center gap-2 text-xs">
                        <CheckCircle2 className="h-3 w-3 text-green-500 shrink-0" />
                        <span className="font-medium">{f.label}</span>
                        <Badge variant="outline" className="text-[10px]">
                          {f.type}
                        </Badge>
                        {f.required && (
                          <Badge variant="destructive" className="text-[10px]">
                            必填
                          </Badge>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm flex items-center justify-between">
                  Prompt 模板
                  {hasPrompt ? (
                    <CheckCircle2 className="h-3.5 w-3.5 text-green-500" />
                  ) : (
                    <Circle className="h-3.5 w-3.5 text-muted-foreground" />
                  )}
                </CardTitle>
              </CardHeader>
              <CardContent>
                {hasPrompt ? (
                  <p className="text-xs text-muted-foreground line-clamp-4
                                font-mono whitespace-pre-wrap">
                    {skillData.prompt_template!.slice(0, 200)}...
                  </p>
                ) : (
                  <p className="text-xs text-muted-foreground">
                    {stage === 'intent' || stage === 'inputs'
                      ? '将在确认输入字段后生成'
                      : '生成中...'
                    }
                  </p>
                )}
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        {/* 表单预览 */}
        <TabsContent value="form" className="flex-1 overflow-auto px-4 pb-4">
          <Card className="mt-2">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">用户将看到的表单</CardTitle>
            </CardHeader>
            <CardContent>
              <SkillFormRenderer
                schema={{ layout: '2-column', inputs: fields }}
                onSubmit={() => {}}
                submitLabel="测试运行"
              />
            </CardContent>
          </Card>
        </TabsContent>

        {/* Prompt 预览 */}
        <TabsContent value="prompt" className="flex-1 overflow-auto px-4 pb-4">
          <Card className="mt-2">
            <CardContent className="pt-4">
              <pre className="text-xs font-mono whitespace-pre-wrap
                              bg-muted p-3 rounded-lg leading-relaxed">
                {skillData.prompt_template}
              </pre>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
```

---

## 五、交互流程示例

```
用户: 我想做一个处方合理性点评的skill

🤖: 好的！处方合理性点评是个很实用的场景。我先了解几个基本问题：

   这个 Skill 主要是给谁用的？
   
   [临床药师]  [临床医生]  [质控人员]  [都有]

   → skill_update: { name: "处方合理性点评", category: "临床药学" }
   → stage: "intent"

────────────────────────────────────────

用户: 点击 [临床药师]

🤖: 明白了，面向临床药师的处方点评工具。
   接下来确认一下需要输入哪些信息：

   我建议包含以下字段：
   1. **患者基本信息**（年龄、性别、体重）
   2. **临床诊断**
   3. **处方药品列表**（药名、剂量、频次、给药途径）

   还需要补充哪些？

   [加上过敏史]  [加上肝肾功能]  [加上合并用药]  [这些够了]

   → skill_update: { input_schema: [
       {key: "patient_info", label: "患者基本信息", type: "textarea", ...},
       {key: "diagnosis", label: "临床诊断", type: "text", ...},
       {key: "prescriptions", label: "处方药品", type: "textarea", ...},
     ]}
   → stage: "inputs"

────────────────────────────────────────

用户: 加上过敏史和肝肾功能

🤖: 好的，已添加。现在我来生成 Prompt 模板...

   我生成了一份 Prompt，主要包括：
   - 角色：资深临床药师
   - 检查维度：适应症、剂量、相互作用、过敏、肝肾调整
   - 输出格式：结构化的点评报告

   你觉得还需要调整什么？

   [看起来不错]  [增加医保目录检查]  [调整输出格式]  [让我看完整Prompt]

   → skill_update: { input_schema: [...之前的, 过敏史, 肝肾功能],
                      prompt_template: "你是一位资深临床药师..." }
   → stage: "prompt"

────────────────────────────────────────

用户: 看起来不错

🤖: 最后配置一下模型。根据这个任务的复杂度，我建议：
   - 模型：Claude Sonnet（性价比高，临床推理能力够用）
   - Temperature：0.2（点评需要准确性）

   你可以在右侧预览区测试一下效果。满意的话就可以保存了！

   [保存并完成]  [我想再调调 Prompt]  [换个模型试试]

   → skill_update: { model_config: { model: "claude-sonnet", temperature: 0.2, ... } }
   → stage: "config"
```

---

## 六、关键设计要点

### 6.1 为什么用两次 LLM 调用（v2 方案）

| 方案 | 优点 | 缺点 |
|------|------|------|
| **单次调用返回 JSON** | 一次请求，成本低 | 无法流式显示对话文本；JSON 格式偶尔出错 |
| **两次调用拆分** | 对话文本流式显示；结构化提取稳定 | 成本 ×2，延迟多 1-2 秒 |

推荐 v2。对话回复流式显示对用户体验至关重要，多花的 1-2 秒提取时间
可以用预览区的 loading 动画掩盖，用户几乎无感。

### 6.2 对话历史与 Skill 快照的关系

```
每轮对话传给后端：
┌──────────────────────────────┐
│ messages: 完整对话历史        │  ← LLM 理解上下文
│ current_skill: Skill 配置快照 │  ← LLM 知道已确认了什么
└──────────────────────────────┘

后端返回：
┌──────────────────────────────┐
│ reply: 对话文本              │  ← 追加到 messages
│ skill_update: 增量更新       │  ← 合并到 current_skill
│ suggestions: 快捷按钮        │  ← 显示在对话区
└──────────────────────────────┘
```

current_skill 快照的作用：避免 LLM 重复提问已经确认过的内容。
比如用户已经确认了 5 个字段，LLM 看到快照里有这 5 个字段，
就不会再问"你需要哪些输入字段"，而是直接进入下一步。

### 6.3 对话模式与手动编辑器的无缝切换

```typescript
// 对话 → 编辑器：exportToSkill() 生成完整 Skill 对象
const skill = exportToSkill();
await saveSkill(skill);
router.push(`/skills/${skill.id}/edit`);
// 编辑器加载时从后端拿到完整 Skill，所有字段已填充

// 编辑器 → 对话：把当前配置注入对话上下文
// 在编辑器页面加一个「AI 助手」按钮，点击后打开对话面板
// 把当前 Skill 配置作为 current_skill 传给对话 API
```

两个模式共享同一套 Skill 数据结构，切换是无损的。
