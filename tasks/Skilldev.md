# Skill 编辑器 — 完整开发思路

> 技术栈：Next.js + shadcn/ui + React Flow UI + Monaco Editor
> 后端：Python + LangGraph（已有）+ RAG（已有）+ LiteLLM（待加）

---

## 一、产品全貌

用户在你的平台上创建 Skill，有两种模式，共用一个编辑器入口：

```
┌────────────────────────── Skill 编辑器 ──────────────────────────┐
│                                                                   │
│  ┌─────────────────────────────────────────────────────────────┐ │
│  │  顶部栏：Skill 名称 / 描述 / 分类 / 模式切换 / 保存 / AI生成 │ │
│  └─────────────────────────────────────────────────────────────┘ │
│                                                                   │
│  模式切换 Tabs: [ 📝 Prompt 模式 ]  [ 🔗 工作流模式 ]            │
│                                                                   │
│  ┌──── Prompt 模式（激活时）────────────────────────────────────┐ │
│  │                                                               │ │
│  │  左侧 55%                    │  右侧 45%                    │ │
│  │  ┌────────────────────────┐  │  ┌────────────────────────┐  │ │
│  │  │ Tab: Prompt / 输入字段  │  │  │ 表单预览（实时）        │  │ │
│  │  │      / 模型配置         │  │  │                        │  │ │
│  │  │                        │  │  │ 用户看到的表单长这样    │  │ │
│  │  │ [Prompt Tab]           │  │  │ ┌──────────────────┐   │  │ │
│  │  │  Monaco Editor         │  │  │ │ 患者姓名 [____]  │   │  │ │
│  │  │  带 {{变量}} 高亮      │  │  │ │ 年龄    [____]   │   │  │ │
│  │  │  可用变量标签快速插入   │  │  │ │ 诊断    [选择▼]  │   │  │ │
│  │  │                        │  │  │ │ [开始执行]       │   │  │ │
│  │  │ [输入字段 Tab]         │  │  │ └──────────────────┘   │  │ │
│  │  │  Schema Editor         │  │  │                        │  │ │
│  │  │  动态增删字段          │  │  │ ────────────────────── │  │ │
│  │  │  类型/必填/分组/联动   │  │  │                        │  │ │
│  │  │                        │  │  │ 测试输出（点执行后）    │  │ │
│  │  │ [模型配置 Tab]         │  │  │ LLM 流式返回内容       │  │ │
│  │  │  默认模型 / Temperature │  │  │                        │  │ │
│  │  └────────────────────────┘  │  └────────────────────────┘  │ │
│  │                                                               │ │
│  └───────────────────────────────────────────────────────────────┘ │
│                                                                   │
│  ┌──── 工作流模式（激活时）────────────────────────────────────┐ │
│  │                                                               │ │
│  │  React Flow 画布（全宽）                                     │ │
│  │  ┌─────────────────────────────────────────────────────────┐ │ │
│  │  │                                                         │ │ │
│  │  │   [输入] ──→ [RAG检索] ──→ [条件判断] ──→ [LLM调用]    │ │ │
│  │  │                              ↓                          │ │ │
│  │  │                         [规则引擎] ──→ [输出]           │ │ │
│  │  │                                                         │ │ │
│  │  └─────────────────────────────────────────────────────────┘ │ │
│  │  右侧抽屉：选中节点的配置面板                                 │ │
│  │                                                               │ │
│  └───────────────────────────────────────────────────────────────┘ │
│                                                                   │
└───────────────────────────────────────────────────────────────────┘
```

---

## 二、目录结构规划

```
app/
├── skills/
│   ├── page.tsx                    # Skill 列表页
│   ├── new/page.tsx                # 创建新 Skill（跳转编辑器）
│   └── [id]/
│       ├── edit/page.tsx           # Skill 编辑器主页面 ← 核心
│       └── run/page.tsx            # Skill 运行页面

components/
├── skill-editor/                   # 编辑器组件群
│   ├── SkillEditorPage.tsx         # 编辑器主容器（模式切换 + 布局）
│   ├── SkillMetaForm.tsx           # 名称/描述/分类/图标
│   │
│   ├── prompt-mode/                # Prompt 模式组件
│   │   ├── PromptEditor.tsx        # Monaco Editor + 变量高亮
│   │   ├── SchemaEditor.tsx        # 输入字段动态定义
│   │   ├── ModelConfig.tsx         # 模型/Temperature/MaxTokens
│   │   └── PromptPreview.tsx       # 实时表单预览 + 测试运行
│   │
│   └── workflow-mode/              # 工作流模式组件
│       ├── WorkflowCanvas.tsx      # React Flow 画布
│       ├── nodes/                  # 自定义节点类型
│       │   ├── InputNode.tsx
│       │   ├── LLMNode.tsx
│       │   ├── RAGNode.tsx
│       │   ├── ConditionNode.tsx
│       │   ├── RuleEngineNode.tsx
│       │   ├── CodeNode.tsx
│       │   └── OutputNode.tsx
│       ├── NodeConfigPanel.tsx     # 节点配置侧边栏
│       └── NodeToolbar.tsx         # 节点工具栏（添加节点）
│
├── skill-runner/                   # 运行时组件
│   ├── SkillFormRenderer.tsx       # Schema → shadcn Form 渲染
│   └── SkillResultPanel.tsx        # 运行结果展示

lib/
├── skill-store.ts                  # Zustand store（编辑器状态）
├── skill-types.ts                  # TypeScript 类型定义
├── workflow-to-json.ts             # React Flow state → workflow JSON
└── json-to-workflow.ts             # workflow JSON → React Flow state

hooks/
├── use-skill-editor.ts             # 编辑器核心逻辑 hook
├── use-skill-test.ts               # 测试运行 hook
└── use-ai-generate.ts              # AI 辅助生成 hook
```

---

## 三、核心类型定义

```typescript
// lib/skill-types.ts

// ============ 共用 ============

export interface SkillMeta {
  id: string;
  name: string;
  description: string;
  icon: string;                     // lucide icon name
  category: string;
  tags: string[];
  type: 'prompt' | 'workflow';
  default_model: string;
  created_at: string;
  updated_at: string;
}

// ============ Prompt 模式 ============

export interface FieldSchema {
  key: string;
  label: string;
  type: 'text' | 'number' | 'textarea' | 'select' | 'radio'
      | 'switch' | 'date' | 'file'
      | 'icd_select' | 'drug_picker';  // 可扩展的专业字段
  required?: boolean;
  placeholder?: string;
  description?: string;
  defaultValue?: any;
  options?: { label: string; value: string }[];
  span?: 1 | 2;                    // 栅格：1=半宽 2=全宽
  group?: string;                   // 分组名
  dependsOn?: {                     // 联动条件
    field: string;
    value: any;
  };
  validation?: {
    min?: number;
    max?: number;
    pattern?: string;
    message?: string;
  };
}

export interface PromptSkillData {
  prompt_template: string;          // Markdown，带 {{variable}}
  input_schema: FieldSchema[];
  model_config: {
    model: string;
    temperature: number;
    max_tokens: number;
  };
}

// ============ Workflow 模式 ============

export interface WorkflowNodeData {
  id: string;
  type: 'input' | 'llm_call' | 'rag_retrieval' | 'condition'
      | 'rule_engine' | 'code' | 'http_request' | 'output';
  label: string;
  config: Record<string, any>;      // 每种节点类型有不同的 config
}

export interface WorkflowEdge {
  source: string;
  target: string;
  sourceHandle?: string;            // 条件节点的不同出口
  label?: string;
}

export interface WorkflowSkillData {
  nodes: WorkflowNodeData[];
  edges: WorkflowEdge[];
  viewport?: { x: number; y: number; zoom: number };
}

// ============ 统一 Skill ============

export type Skill = SkillMeta & (
  | { type: 'prompt';   data: PromptSkillData }
  | { type: 'workflow'; data: WorkflowSkillData }
);
```

---

## 四、状态管理

```typescript
// lib/skill-store.ts
import { create } from 'zustand';
import type { Skill, FieldSchema } from './skill-types';

interface SkillEditorState {
  // 当前编辑的 Skill
  skill: Skill | null;
  isDirty: boolean;

  // 操作
  setSkill: (skill: Skill) => void;
  updateMeta: (meta: Partial<Skill>) => void;
  switchMode: (mode: 'prompt' | 'workflow') => void;

  // Prompt 模式操作
  setPromptTemplate: (template: string) => void;
  setInputSchema: (schema: FieldSchema[]) => void;
  addField: (field: FieldSchema) => void;
  updateField: (index: number, updates: Partial<FieldSchema>) => void;
  removeField: (index: number) => void;
  reorderFields: (from: number, to: number) => void;

  // Workflow 模式操作
  setWorkflowData: (data: WorkflowSkillData) => void;

  // 保存
  save: () => Promise<void>;
}

export const useSkillEditor = create<SkillEditorState>((set, get) => ({
  skill: null,
  isDirty: false,

  setSkill: (skill) => set({ skill, isDirty: false }),

  updateMeta: (meta) => set((state) => ({
    skill: state.skill ? { ...state.skill, ...meta } : null,
    isDirty: true,
  })),

  switchMode: (mode) => {
    const { skill } = get();
    if (!skill) return;

    if (skill.type === 'prompt' && mode === 'workflow') {
      // Prompt → Workflow：把现有 prompt 包装成单个 LLM 节点
      const promptData = skill.data as PromptSkillData;
      set({
        skill: {
          ...skill,
          type: 'workflow',
          data: {
            nodes: [
              { id: 'start', type: 'input', label: '输入',
                config: { fields: promptData.input_schema } },
              { id: 'llm1', type: 'llm_call', label: 'LLM 调用',
                config: { prompt: promptData.prompt_template,
                          model: promptData.model_config.model } },
              { id: 'end', type: 'output', label: '输出', config: {} },
            ],
            edges: [
              { source: 'start', target: 'llm1' },
              { source: 'llm1', target: 'end' },
            ],
          },
        },
        isDirty: true,
      });
    }
    // Workflow → Prompt 不自动转换，提示用户会丢失节点
  },

  setPromptTemplate: (template) => set((state) => {
    if (!state.skill || state.skill.type !== 'prompt') return state;
    return {
      skill: {
        ...state.skill,
        data: { ...state.skill.data, prompt_template: template },
      },
      isDirty: true,
    };
  }),

  // ... 其他操作类似

  save: async () => {
    const { skill } = get();
    if (!skill) return;
    await fetch(`/api/skills/${skill.id}`, {
      method: 'PUT',
      body: JSON.stringify(skill),
    });
    set({ isDirty: false });
  },
}));
```

---

## 五、Prompt 模式 — 三个核心组件

### 5.1 Prompt 编辑器（Monaco + 变量高亮）

```tsx
// components/skill-editor/prompt-mode/PromptEditor.tsx
'use client';

import { useCallback } from 'react';
import Editor, { type OnMount } from '@monaco-editor/react';
import { Badge } from '@/components/ui/badge';
import { useSkillEditor } from '@/lib/skill-store';

export function PromptEditor() {
  const { skill, setPromptTemplate } = useSkillEditor();
  if (!skill || skill.type !== 'prompt') return null;

  const { prompt_template, input_schema } = skill.data;
  const variables = input_schema.map((f) => f.key);

  // Monaco 挂载时注册自定义语法高亮
  const handleMount: OnMount = useCallback((editor, monaco) => {
    // 注册 prompt 语言
    monaco.languages.register({ id: 'prompt-md' });
    monaco.languages.setMonarchTokensProvider('prompt-md', {
      tokenizer: {
        root: [
          [/\{\{[^}]+\}\}/, 'variable'],         // {{变量}} 高亮
          [/^#{1,6}\s.*$/, 'heading'],            // Markdown 标题
          [/^\d+\.\s/, 'list'],                   // 有序列表
          [/^[-*]\s/, 'list'],                    // 无序列表
        ],
      },
    });
    monaco.editor.defineTheme('skill-prompt', {
      base: 'vs',
      inherit: true,
      rules: [
        { token: 'variable', foreground: '7c3aed', fontStyle: 'bold' },
        { token: 'heading', foreground: '0f172a', fontStyle: 'bold' },
        { token: 'list', foreground: '64748b' },
      ],
      colors: { 'editor.background': '#fafafa' },
    });
    monaco.editor.setTheme('skill-prompt');

    // 注册自动补全：输入 {{ 时弹出变量列表
    monaco.languages.registerCompletionItemProvider('prompt-md', {
      triggerCharacters: ['{'],
      provideCompletionItems: (model, position) => {
        const textBefore = model.getValueInRange({
          startLineNumber: position.lineNumber,
          startColumn: Math.max(1, position.column - 2),
          endLineNumber: position.lineNumber,
          endColumn: position.column,
        });
        if (!textBefore.endsWith('{{')) return { suggestions: [] };

        return {
          suggestions: variables.map((v) => ({
            label: v,
            kind: monaco.languages.CompletionItemKind.Variable,
            insertText: `${v}}}`,
            range: {
              startLineNumber: position.lineNumber,
              startColumn: position.column,
              endLineNumber: position.lineNumber,
              endColumn: position.column,
            },
          })),
        };
      },
    });
  }, [variables]);

  // 点击变量标签快速插入
  const insertVariable = (varName: string) => {
    setPromptTemplate(prompt_template + `{{${varName}}}`);
  };

  return (
    <div className="flex flex-col gap-3 h-full">
      {/* 可用变量标签栏 */}
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-xs text-muted-foreground shrink-0">
          可用变量：
        </span>
        {variables.length === 0 ? (
          <span className="text-xs text-muted-foreground italic">
            请先在「输入字段」中定义字段
          </span>
        ) : (
          variables.map((v) => (
            <Badge
              key={v}
              variant="secondary"
              className="cursor-pointer text-xs font-mono
                         hover:bg-primary/10 transition-colors"
              onClick={() => insertVariable(v)}
            >
              {`{{${v}}}`}
            </Badge>
          ))
        )}
      </div>

      {/* 编辑器 */}
      <div className="flex-1 border rounded-lg overflow-hidden min-h-[300px]">
        <Editor
          language="prompt-md"
          value={prompt_template}
          onChange={(v) => setPromptTemplate(v || '')}
          onMount={handleMount}
          options={{
            wordWrap: 'on',
            minimap: { enabled: false },
            lineNumbers: 'off',
            fontSize: 13,
            padding: { top: 16, bottom: 16 },
            scrollBeyondLastLine: false,
            renderLineHighlight: 'none',
            overviewRulerLanes: 0,
            folding: false,
          }}
        />
      </div>
    </div>
  );
}
```

### 5.2 Schema 编辑器（输入字段定义）

```tsx
// components/skill-editor/prompt-mode/SchemaEditor.tsx
'use client';

import { Card, CardContent } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Switch } from '@/components/ui/switch';
import { Label } from '@/components/ui/label';
import {
  Select, SelectContent, SelectItem,
  SelectTrigger, SelectValue,
} from '@/components/ui/select';
import {
  Collapsible, CollapsibleContent, CollapsibleTrigger,
} from '@/components/ui/collapsible';
import {
  GripVertical, Plus, Trash2, Copy,
  ChevronDown, ChevronRight,
} from 'lucide-react';
import { useSkillEditor } from '@/lib/skill-store';
import type { FieldSchema } from '@/lib/skill-types';

const FIELD_TYPES = [
  { value: 'text',       label: '文本',       icon: 'Type' },
  { value: 'number',     label: '数字',       icon: 'Hash' },
  { value: 'textarea',   label: '多行文本',   icon: 'AlignLeft' },
  { value: 'select',     label: '下拉选择',   icon: 'ChevronDown' },
  { value: 'radio',      label: '单选',       icon: 'Circle' },
  { value: 'switch',     label: '开关',       icon: 'ToggleLeft' },
  { value: 'date',       label: '日期',       icon: 'Calendar' },
  { value: 'file',       label: '文件上传',   icon: 'Upload' },
  { value: 'icd_select', label: 'ICD诊断选择', icon: 'Search' },
  { value: 'drug_picker',label: '药品选择器',  icon: 'Pill' },
];

export function SchemaEditor() {
  const { skill, addField, updateField, removeField } = useSkillEditor();
  if (!skill || skill.type !== 'prompt') return null;

  const fields = skill.data.input_schema;

  const handleAddField = () => {
    addField({
      key: `field_${Date.now()}`,
      label: '新字段',
      type: 'text',
      required: false,
      span: 1,
    });
  };

  return (
    <div className="space-y-2">
      {/* 字段列表 */}
      {fields.map((field, index) => (
        <FieldItem
          key={field.key}
          field={field}
          index={index}
          onUpdate={(updates) => updateField(index, updates)}
          onRemove={() => removeField(index)}
          onDuplicate={() => {
            addField({
              ...field,
              key: `${field.key}_copy`,
              label: `${field.label}（副本）`,
            });
          }}
        />
      ))}

      {/* 添加按钮 */}
      <Button
        variant="outline"
        className="w-full border-dashed"
        onClick={handleAddField}
      >
        <Plus className="h-4 w-4 mr-2" />
        添加输入字段
      </Button>

      {/* 空状态提示 */}
      {fields.length === 0 && (
        <p className="text-center text-sm text-muted-foreground py-8">
          还没有定义输入字段。添加字段后，它们会以
          <code className="mx-1 text-xs bg-muted px-1.5 py-0.5 rounded">
            {'{{field_key}}'}
          </code>
          的形式在 Prompt 模板中使用。
        </p>
      )}
    </div>
  );
}

// 单个字段配置卡片
function FieldItem({
  field, index, onUpdate, onRemove, onDuplicate,
}: {
  field: FieldSchema;
  index: number;
  onUpdate: (updates: Partial<FieldSchema>) => void;
  onRemove: () => void;
  onDuplicate: () => void;
}) {
  return (
    <Collapsible>
      <Card className="overflow-hidden">
        {/* 折叠头 */}
        <CollapsibleTrigger asChild>
          <div className="flex items-center gap-2 px-3 py-2 cursor-pointer
                          hover:bg-muted/50 transition-colors">
            <GripVertical className="h-4 w-4 text-muted-foreground
                                     cursor-grab shrink-0" />
            <span className="font-medium text-sm">{field.label}</span>
            <Badge variant="outline" className="text-[10px] font-mono">
              {FIELD_TYPES.find((t) => t.value === field.type)?.label}
            </Badge>
            {field.required && (
              <Badge variant="destructive" className="text-[10px]">
                必填
              </Badge>
            )}
            <code className="text-[10px] text-muted-foreground ml-auto
                             font-mono">
              {`{{${field.key}}}`}
            </code>
            <ChevronDown className="h-4 w-4 text-muted-foreground
                                    transition-transform" />
          </div>
        </CollapsibleTrigger>

        {/* 展开内容 */}
        <CollapsibleContent>
          <CardContent className="pt-0 pb-3 px-3">
            <div className="grid grid-cols-2 gap-3 pt-2 border-t">
              {/* 字段标识 */}
              <div className="space-y-1.5">
                <Label className="text-xs">字段标识 (key)</Label>
                <Input
                  className="h-8 text-xs font-mono"
                  value={field.key}
                  onChange={(e) => onUpdate({ key: e.target.value })}
                />
              </div>

              {/* 显示名称 */}
              <div className="space-y-1.5">
                <Label className="text-xs">显示名称</Label>
                <Input
                  className="h-8 text-xs"
                  value={field.label}
                  onChange={(e) => onUpdate({ label: e.target.value })}
                />
              </div>

              {/* 字段类型 */}
              <div className="space-y-1.5">
                <Label className="text-xs">字段类型</Label>
                <Select
                  value={field.type}
                  onValueChange={(v) => onUpdate({ type: v as any })}
                >
                  <SelectTrigger className="h-8 text-xs">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {FIELD_TYPES.map((t) => (
                      <SelectItem key={t.value} value={t.value}>
                        {t.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              {/* 分组 */}
              <div className="space-y-1.5">
                <Label className="text-xs">所属分组</Label>
                <Input
                  className="h-8 text-xs"
                  value={field.group || ''}
                  placeholder="如：患者信息"
                  onChange={(e) => onUpdate({ group: e.target.value })}
                />
              </div>

              {/* 占位提示 */}
              <div className="space-y-1.5">
                <Label className="text-xs">占位提示</Label>
                <Input
                  className="h-8 text-xs"
                  value={field.placeholder || ''}
                  placeholder="输入框内灰色提示文字"
                  onChange={(e) => onUpdate({ placeholder: e.target.value })}
                />
              </div>

              {/* 字段说明 */}
              <div className="space-y-1.5">
                <Label className="text-xs">帮助说明</Label>
                <Input
                  className="h-8 text-xs"
                  value={field.description || ''}
                  placeholder="显示在字段下方的灰色说明"
                  onChange={(e) => onUpdate({ description: e.target.value })}
                />
              </div>

              {/* 开关组 */}
              <div className="col-span-2 flex items-center gap-6 pt-2">
                <div className="flex items-center gap-2">
                  <Switch
                    checked={field.required || false}
                    onCheckedChange={(v) => onUpdate({ required: v })}
                  />
                  <Label className="text-xs">必填</Label>
                </div>
                <div className="flex items-center gap-2">
                  <Switch
                    checked={field.span === 2}
                    onCheckedChange={(v) => onUpdate({ span: v ? 2 : 1 })}
                  />
                  <Label className="text-xs">占整行</Label>
                </div>
              </div>

              {/* 操作按钮 */}
              <div className="col-span-2 flex justify-end gap-1 pt-2 border-t">
                <Button variant="ghost" size="sm" onClick={onDuplicate}>
                  <Copy className="h-3 w-3 mr-1" /> 复制
                </Button>
                <Button
                  variant="ghost" size="sm"
                  className="text-destructive hover:text-destructive"
                  onClick={onRemove}
                >
                  <Trash2 className="h-3 w-3 mr-1" /> 删除
                </Button>
              </div>
            </div>
          </CardContent>
        </CollapsibleContent>
      </Card>
    </Collapsible>
  );
}
```

### 5.3 实时预览 + 测试运行

```tsx
// components/skill-editor/prompt-mode/PromptPreview.tsx
'use client';

import { useState } from 'react';
import { Card, CardHeader, CardTitle, CardContent } from '@/components/ui/card';
import { Separator } from '@/components/ui/separator';
import { ScrollArea } from '@/components/ui/scroll-area';
import { Loader2 } from 'lucide-react';
import { useSkillEditor } from '@/lib/skill-store';
import { SkillFormRenderer } from '@/components/skill-runner/SkillFormRenderer';

export function PromptPreview() {
  const { skill } = useSkillEditor();
  const [testResult, setTestResult] = useState<string | null>(null);
  const [isRunning, setIsRunning] = useState(false);

  if (!skill || skill.type !== 'prompt') return null;

  const handleTestRun = async (formValues: Record<string, any>) => {
    setIsRunning(true);
    setTestResult('');

    try {
      const res = await fetch('/api/skill/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          skill_type: 'prompt',
          prompt_template: skill.data.prompt_template,
          model_config: skill.data.model_config,
          inputs: formValues,
        }),
      });

      // 流式读取
      const reader = res.body?.getReader();
      const decoder = new TextDecoder();

      while (reader) {
        const { done, value } = await reader.read();
        if (done) break;
        setTestResult((prev) => (prev || '') + decoder.decode(value));
      }
    } catch (err) {
      setTestResult(`错误: ${err}`);
    } finally {
      setIsRunning(false);
    }
  };

  return (
    <div className="flex flex-col gap-4 h-full">
      {/* 表单预览 */}
      <Card className="flex-1">
        <CardHeader className="pb-3">
          <CardTitle className="text-sm font-medium">表单预览</CardTitle>
        </CardHeader>
        <CardContent>
          <ScrollArea className="max-h-[400px]">
            <SkillFormRenderer
              schema={{
                layout: '2-column',
                inputs: skill.data.input_schema,
              }}
              onSubmit={handleTestRun}
              isLoading={isRunning}
              submitLabel="测试运行"
            />
          </ScrollArea>
        </CardContent>
      </Card>

      {/* 测试输出 */}
      {(testResult !== null || isRunning) && (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm font-medium flex items-center gap-2">
              测试输出
              {isRunning && (
                <Loader2 className="h-3 w-3 animate-spin text-muted-foreground" />
              )}
            </CardTitle>
          </CardHeader>
          <CardContent>
            <ScrollArea className="max-h-[300px]">
              <div className="prose prose-sm max-w-none text-sm whitespace-pre-wrap">
                {testResult || '等待输出...'}
              </div>
            </ScrollArea>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
```

---

## 六、Workflow 模式 — React Flow 画布

### 6.1 画布主组件

```tsx
// components/skill-editor/workflow-mode/WorkflowCanvas.tsx
'use client';

import { useCallback, useMemo } from 'react';
import {
  ReactFlow,
  Background,
  Controls,
  Panel,
  addEdge,
  useNodesState,
  useEdgesState,
  type Connection,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';

// React Flow UI 组件（通过 shadcn CLI 安装的）
import { ZoomSlider } from '@/components/ui/zoom-slider';

// 自定义节点
import { InputNode } from './nodes/InputNode';
import { LLMNode } from './nodes/LLMNode';
import { RAGNode } from './nodes/RAGNode';
import { ConditionNode } from './nodes/ConditionNode';
import { OutputNode } from './nodes/OutputNode';
import { NodeToolbar } from './NodeToolbar';
import { NodeConfigPanel } from './NodeConfigPanel';
import { useSkillEditor } from '@/lib/skill-store';

// 注册自定义节点类型
const nodeTypes = {
  input: InputNode,
  llm_call: LLMNode,
  rag_retrieval: RAGNode,
  condition: ConditionNode,
  output: OutputNode,
};

export function WorkflowCanvas() {
  const { skill, setWorkflowData } = useSkillEditor();

  // 从 skill.data 初始化 React Flow 状态
  // 这里需要 json-to-workflow.ts 把 WorkflowSkillData → React Flow nodes/edges
  const initialNodes = useMemo(() =>
    convertToReactFlowNodes(skill?.data), [skill?.id]);
  const initialEdges = useMemo(() =>
    convertToReactFlowEdges(skill?.data), [skill?.id]);

  const [nodes, setNodes, onNodesChange] = useNodesState(initialNodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState(initialEdges);
  const [selectedNode, setSelectedNode] = useState<string | null>(null);

  const onConnect = useCallback((connection: Connection) => {
    setEdges((eds) => addEdge(connection, eds));
  }, [setEdges]);

  // 节点/边变化时同步回 store
  useEffect(() => {
    const workflowData = convertToWorkflowJSON(nodes, edges);
    setWorkflowData(workflowData);
  }, [nodes, edges]);

  return (
    <div className="h-full relative">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onConnect={onConnect}
        onNodeClick={(_, node) => setSelectedNode(node.id)}
        onPaneClick={() => setSelectedNode(null)}
        nodeTypes={nodeTypes}
        fitView
      >
        <Background gap={16} size={1} />
        <Controls />

        {/* 左上角：添加节点工具栏 */}
        <Panel position="top-left">
          <NodeToolbar onAddNode={(type) => {
            const newNode = createDefaultNode(type);
            setNodes((nds) => [...nds, newNode]);
          }} />
        </Panel>

        {/* 右下角：缩放滑块（React Flow UI 组件） */}
        <Panel position="bottom-right">
          <ZoomSlider />
        </Panel>
      </ReactFlow>

      {/* 右侧抽屉：选中节点的配置面板 */}
      {selectedNode && (
        <NodeConfigPanel
          nodeId={selectedNode}
          nodes={nodes}
          onUpdate={(id, data) => {
            setNodes((nds) =>
              nds.map((n) => n.id === id ? { ...n, data: { ...n.data, ...data } } : n)
            );
          }}
          onClose={() => setSelectedNode(null)}
        />
      )}
    </div>
  );
}
```

### 6.2 自定义节点示例（LLM 节点）

```tsx
// components/skill-editor/workflow-mode/nodes/LLMNode.tsx
'use client';

import { Handle, Position, type NodeProps } from '@xyflow/react';
import {
  BaseNode, BaseNodeHeader, BaseNodeHeaderTitle,
  BaseNodeContent,
} from '@/components/ui/base-node';
import { Bot } from 'lucide-react';

export function LLMNode({ data, selected }: NodeProps) {
  return (
    <BaseNode selected={selected} className="w-[220px]">
      <BaseNodeHeader>
        <Bot className="h-4 w-4 text-purple-500" />
        <BaseNodeHeaderTitle>{data.label || 'LLM 调用'}</BaseNodeHeaderTitle>
      </BaseNodeHeader>
      <BaseNodeContent>
        <div className="text-xs text-muted-foreground space-y-1">
          <p>模型: {data.config?.model || '未选择'}</p>
          {data.config?.prompt && (
            <p className="truncate">
              Prompt: {data.config.prompt.slice(0, 40)}...
            </p>
          )}
        </div>
      </BaseNodeContent>

      {/* 连接点 */}
      <Handle type="target" position={Position.Left} />
      <Handle type="source" position={Position.Right} />
    </BaseNode>
  );
}
```

---

## 七、编辑器主页面（组装所有模块）

```tsx
// app/skills/[id]/edit/page.tsx
'use client';

import { useEffect, useState } from 'react';
import { useParams } from 'next/navigation';
import {
  ResizableHandle, ResizablePanel, ResizablePanelGroup,
} from '@/components/ui/resizable';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import {
  Save, Wand2, Play, FileText, GitBranch,
  ArrowUpDown, Undo2,
} from 'lucide-react';
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel,
  AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from '@/components/ui/alert-dialog';

import { PromptEditor } from '@/components/skill-editor/prompt-mode/PromptEditor';
import { SchemaEditor } from '@/components/skill-editor/prompt-mode/SchemaEditor';
import { ModelConfig } from '@/components/skill-editor/prompt-mode/ModelConfig';
import { PromptPreview } from '@/components/skill-editor/prompt-mode/PromptPreview';
import { WorkflowCanvas } from '@/components/skill-editor/workflow-mode/WorkflowCanvas';
import { useSkillEditor } from '@/lib/skill-store';

export default function SkillEditorPage() {
  const { id } = useParams();
  const {
    skill, isDirty, setSkill, switchMode, save,
  } = useSkillEditor();

  const [showUpgradeDialog, setShowUpgradeDialog] = useState(false);

  // 加载 Skill 数据
  useEffect(() => {
    fetch(`/api/skills/${id}`)
      .then((r) => r.json())
      .then(setSkill);
  }, [id]);

  if (!skill) return <div>加载中...</div>;

  const isPromptMode = skill.type === 'prompt';

  return (
    <div className="h-screen flex flex-col">
      {/* ═══════ 顶部操作栏 ═══════ */}
      <header className="flex items-center justify-between px-4 py-2
                          border-b bg-background shrink-0">
        <div className="flex items-center gap-3">
          <Input
            className="h-8 w-[200px] text-sm font-semibold border-none
                       shadow-none focus-visible:ring-0 px-0"
            value={skill.name}
            onChange={(e) => useSkillEditor.getState()
              .updateMeta({ name: e.target.value })}
          />
          <Badge variant="outline" className="text-[10px]">
            {skill.category || '未分类'}
          </Badge>
          {isDirty && (
            <Badge variant="secondary" className="text-[10px]">
              未保存
            </Badge>
          )}
        </div>

        <div className="flex items-center gap-2">
          {/* 模式切换 */}
          <div className="flex items-center border rounded-md">
            <Button
              variant={isPromptMode ? 'default' : 'ghost'}
              size="sm"
              className="h-7 rounded-r-none text-xs"
              onClick={() => {
                if (!isPromptMode) {
                  // workflow → prompt 会丢数据，先确认
                  // 这里简化处理，暂时不支持反向
                }
              }}
            >
              <FileText className="h-3 w-3 mr-1" />
              Prompt
            </Button>
            <Button
              variant={!isPromptMode ? 'default' : 'ghost'}
              size="sm"
              className="h-7 rounded-l-none text-xs"
              onClick={() => {
                if (isPromptMode) setShowUpgradeDialog(true);
              }}
            >
              <GitBranch className="h-3 w-3 mr-1" />
              工作流
            </Button>
          </div>

          {/* AI 生成 */}
          <Button variant="outline" size="sm" className="h-7 text-xs">
            <Wand2 className="h-3 w-3 mr-1" />
            AI 生成
          </Button>

          {/* 保存 */}
          <Button size="sm" className="h-7 text-xs" onClick={save}
                  disabled={!isDirty}>
            <Save className="h-3 w-3 mr-1" />
            保存
          </Button>
        </div>
      </header>

      {/* ═══════ 主体区域 ═══════ */}
      {isPromptMode ? (
        // ---- Prompt 模式：左右分栏 ----
        <ResizablePanelGroup direction="horizontal" className="flex-1">
          {/* 左侧编辑区 */}
          <ResizablePanel defaultSize={55} minSize={40}>
            <Tabs defaultValue="prompt" className="h-full flex flex-col">
              <TabsList className="mx-4 mt-2 w-fit">
                <TabsTrigger value="prompt">Prompt 模板</TabsTrigger>
                <TabsTrigger value="schema">
                  输入字段
                  <Badge variant="secondary" className="ml-1 text-[10px]">
                    {skill.data.input_schema.length}
                  </Badge>
                </TabsTrigger>
                <TabsTrigger value="model">模型配置</TabsTrigger>
              </TabsList>

              <TabsContent value="prompt" className="flex-1 px-4 pb-4 mt-2">
                <PromptEditor />
              </TabsContent>

              <TabsContent value="schema"
                           className="flex-1 px-4 pb-4 mt-2 overflow-auto">
                <SchemaEditor />
              </TabsContent>

              <TabsContent value="model" className="flex-1 px-4 pb-4 mt-2">
                <ModelConfig />
              </TabsContent>
            </Tabs>
          </ResizablePanel>

          <ResizableHandle withHandle />

          {/* 右侧预览区 */}
          <ResizablePanel defaultSize={45} minSize={30}>
            <div className="h-full p-4 overflow-auto">
              <PromptPreview />
            </div>
          </ResizablePanel>
        </ResizablePanelGroup>
      ) : (
        // ---- 工作流模式：全宽画布 ----
        <div className="flex-1">
          <WorkflowCanvas />
        </div>
      )}

      {/* ═══════ 升级确认弹窗 ═══════ */}
      <AlertDialog open={showUpgradeDialog}
                   onOpenChange={setShowUpgradeDialog}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>切换到工作流模式</AlertDialogTitle>
            <AlertDialogDescription>
              当前的 Prompt 模板会被转换为工作流中的一个 LLM 节点，
              你可以在此基础上添加更多节点（RAG 检索、条件判断等）。
              此操作不可逆。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction onClick={() => {
              switchMode('workflow');
              setShowUpgradeDialog(false);
            }}>
              确认切换
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
```

---

## 八、AI 辅助生成

用户上传文档 → LLM 自动生成 Skill 初稿 → 填充编辑器 → 用户微调。

### 前端调用

```tsx
// hooks/use-ai-generate.ts
import { useState } from 'react';
import { useSkillEditor } from '@/lib/skill-store';

export function useAIGenerate() {
  const { setSkill } = useSkillEditor();
  const [isGenerating, setIsGenerating] = useState(false);

  const generate = async (source: File | string) => {
    setIsGenerating(true);
    try {
      const formData = new FormData();
      if (source instanceof File) {
        formData.append('file', source);
      } else {
        formData.append('description', source);
      }

      const res = await fetch('/api/skills/ai-generate', {
        method: 'POST',
        body: formData,
      });
      const generated = await res.json();
      setSkill(generated);
    } finally {
      setIsGenerating(false);
    }
  };

  return { generate, isGenerating };
}
```

### 后端（Python）

```python
# api/skills/ai_generate.py
from litellm import completion
import json

GENERATE_PROMPT = """分析以下文档内容，生成一个 Skill 配置 JSON。

要求：
1. 提取所有需要用户输入的字段，推断合适的类型和分组
2. 生成高质量的 prompt_template，用 {{变量名}} 引用字段
3. 返回纯 JSON，不要 Markdown 代码块

JSON 结构：
{
  "name": "Skill 名称",
  "description": "一句话描述",
  "category": "分类",
  "type": "prompt",
  "data": {
    "prompt_template": "...",
    "input_schema": [
      {"key": "...", "label": "...", "type": "text|number|select|...",
       "required": true, "group": "...", "span": 1}
    ],
    "model_config": {"model": "claude-sonnet", "temperature": 0.3, "max_tokens": 4096}
  }
}

文档内容：
{content}"""

async def generate_skill_from_document(content: str) -> dict:
    response = await completion(
        model="claude-sonnet",
        messages=[{
            "role": "user",
            "content": GENERATE_PROMPT.format(content=content)
        }],
        temperature=0.2,
        response_format={"type": "json_object"},
    )
    return json.loads(response.choices[0].message.content)
```

---

## 九、开发优先级

```
第 1 周：基础骨架
  ├── skill-types.ts 类型定义
  ├── skill-store.ts Zustand store
  ├── 编辑器主页面布局（ResizablePanel + Tabs）
  └── SkillMetaForm（名称/描述/分类）

第 2 周：Prompt 模式核心
  ├── PromptEditor（Monaco + 变量高亮 + 自动补全）
  ├── SchemaEditor（动态字段增删改 + 折叠面板）
  └── SkillFormRenderer（Schema → shadcn Form 自动渲染）

第 3 周：预览 + 测试 + 后端对接
  ├── PromptPreview（实时表单预览 + 流式测试运行）
  ├── Python /api/skill/run 统一入口
  ├── Python /api/skill/test 测试接口
  └── LiteLLM 多模型网关部署

第 4 周：AI 生成 + Skill 列表管理
  ├── AI 辅助生成（上传文档 → 自动生成 Schema + Prompt）
  ├── Skill 列表页（搜索/分类/标签）
  ├── Skill 模板库（预置常用 Skill）
  └── CRUD API 完善

第 5-6 周：工作流模式
  ├── React Flow UI 组件安装和配置
  ├── 自定义节点类型（Input/LLM/RAG/Condition/Output）
  ├── NodeConfigPanel（节点配置侧边栏）
  ├── workflow-to-json / json-to-workflow 桥接层
  ├── Prompt → Workflow 升级逻辑
  └── Python 后端：workflow JSON → LangGraph 动态构建

第 7 周：打磨
  ├── 字段拖拽排序（dnd-kit）
  ├── Skill 版本管理
  ├── 暗色主题适配
  └── 快捷键（Cmd+S 保存 / Cmd+Enter 测试运行）
```
