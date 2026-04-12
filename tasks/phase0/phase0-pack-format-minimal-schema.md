# Phase 0 pack_format 最小 schema 说明

## 1. 目的

这份文档把 7 种 `pack_format` 从“只列名字”收敛成可识别的最小结构。

Phase 0 只要求解决两个问题：

1. Package Pipeline 的 `detect / normalize` 至少知道每种格式长什么样
2. 第二执行人能手工写出一份同格式样本，而不是各自发明目录布局

---

## 2. 共同基结构

所有格式的 `skill.pkg.json` 都共享一个共同基：

```json
{
  "pack_format": "prompt_bundle",
  "skill_name": "Example Skill",
  "skill_version": "0.1.0",
  "launch_contract": {
    "mode": "job"
  },
  "canonical_metadata": {
    "skill_kind": "package",
    "domain_engine": "general",
    "capability_family": "utility"
  }
}
```

共同字段解释：

- `pack_format`
- `skill_name`
- `skill_version`
- `launch_contract`
- `canonical_metadata`

其中：

- `skill_kind` 只允许：`prompt | package | workflow`
- `domain_engine` 当前建议：`general | clinical`
- `capability_family` 当前使用开放注册表，不要求数据库 enum

---

## 3. 7 种格式一览

| pack_format | 必填文件 | 可选文件 | 关键扩展字段 |
| --- | --- | --- | --- |
| `prompt_md` | `SKILL.md` | `references/`, `assets/` | 无 manifest 亦可 |
| `prompt_bundle` | `SKILL.md`, `skill.pkg.json` | `prompts/`, `references/`, `assets/` | `entry`, `prompt_refs`, `variables` |
| `script_bundle` | `skill.pkg.json`, `scripts/entry.py` | `requirements.txt`, `assets/` | `entry_script`, `runtime_requirements` |
| `tool_runtime_bundle` | `skill.pkg.json`, `tools/` 或 `scripts/` | `assets/` | `entry`, `tool_specs`, `runtime_requirements` |
| `deep_agent_bundle` | `skill.pkg.json`, agent entry 脚本 | `assets/`, `memory/` | `entry`, `agent_policy`, `sandbox_requirements` |
| `workflow_bundle` | `skill.pkg.json`, workflow definition 文件 | `assets/` | `workflow_definition_ref`, `input_contract` |
| `clinical_method_bundle` | `skill.pkg.json`, clinical bundle 主文件 | `report-templates/`, `references/` | `entry`, `bundle_version`, `runtime_min_version` |

---

## 4. 各格式最小 schema

## 4.1 `prompt_md`

最小结构：

```text
prompt-md/
  SKILL.md
```

识别规则：

- 若目录下只有 `SKILL.md`，且无 `skill.pkg.json`
- 则可识别为 `prompt_md`

## 4.2 `prompt_bundle`

最小 manifest：

```json
{
  "pack_format": "prompt_bundle",
  "skill_name": "Meeting Notes Formatter",
  "skill_version": "0.1.0",
  "launch_contract": {
    "mode": "job"
  },
  "canonical_metadata": {
    "skill_kind": "package",
    "domain_engine": "general",
    "capability_family": "render"
  },
  "entry": "SKILL.md",
  "prompt_refs": ["prompts/system.md"],
  "variables": ["tone", "target_format"]
}
```

## 4.3 `script_bundle`

最小 manifest：

```json
{
  "pack_format": "script_bundle",
  "skill_name": "CSV Cleaner",
  "skill_version": "0.1.0",
  "launch_contract": {
    "mode": "workspace"
  },
  "canonical_metadata": {
    "skill_kind": "package",
    "domain_engine": "general",
    "capability_family": "automate"
  },
  "entry_script": "scripts/entry.py",
  "runtime_requirements": {
    "python": ">=3.10"
  }
}
```

## 4.4 `tool_runtime_bundle`

最小 manifest：

```json
{
  "pack_format": "tool_runtime_bundle",
  "skill_name": "File Inspector",
  "skill_version": "0.1.0",
  "launch_contract": {
    "mode": "job"
  },
  "canonical_metadata": {
    "skill_kind": "package",
    "domain_engine": "general",
    "capability_family": "utility"
  },
  "entry": "scripts/run.py",
  "tool_specs": "tools/tool-specs.json",
  "runtime_requirements": {
    "python": ">=3.10"
  }
}
```

## 4.5 `deep_agent_bundle`

最小 manifest：

```json
{
  "pack_format": "deep_agent_bundle",
  "skill_name": "Research Workspace Agent",
  "skill_version": "0.1.0",
  "launch_contract": {
    "mode": "workspace"
  },
  "canonical_metadata": {
    "skill_kind": "package",
    "domain_engine": "general",
    "capability_family": "research"
  },
  "entry": "agent/entry.py",
  "agent_policy": {
    "conversation_mode": "iterative_artifact"
  },
  "sandbox_requirements": {
    "filesystem": "workspace_rw"
  }
}
```

## 4.6 `workflow_bundle`

最小 manifest：

```json
{
  "pack_format": "workflow_bundle",
  "skill_name": "Case Intake Workflow",
  "skill_version": "0.1.0",
  "launch_contract": {
    "mode": "job"
  },
  "canonical_metadata": {
    "skill_kind": "workflow",
    "domain_engine": "general",
    "capability_family": "automate"
  },
  "workflow_definition_ref": "workflow/workflow-definition.json",
  "input_contract": {
    "requires_case_file": true
  }
}
```

## 4.7 `clinical_method_bundle`

最小 manifest：

```json
{
  "pack_format": "clinical_method_bundle",
  "skill_name": "Stroke Medication Review",
  "skill_version": "0.1.0",
  "launch_contract": {
    "mode": "job"
  },
  "canonical_metadata": {
    "skill_kind": "package",
    "domain_engine": "clinical",
    "capability_family": "evaluate"
  },
  "entry": "bundle.json",
  "bundle_version": "clinical_method_v2.0.0",
  "runtime_min_version": "1.0.0"
}
```

---

## 5. detect / normalize 的最小判定建议

## 5.1 detect

优先级建议：

1. 若存在 `skill.pkg.json`，先读 `pack_format`
2. 若不存在 manifest：
   - 只有 `SKILL.md` -> `prompt_md`
   - 有 workflow 定义文件 -> `workflow_bundle` 候选
   - 有 clinical bundle 主文件 -> `clinical_method_bundle` 候选
   - 有 `scripts/entry.py` -> `script_bundle` 候选

## 5.2 normalize

若缺 manifest，应自动合成最小 manifest：

- 推断 `pack_format`
- 推断 `entry`
- 默认 `launch_contract.mode`
- 默认 `canonical_metadata`

但 Phase 0 的目标不是实现自动推断，而是先把手工样本写清楚。

---

## 6. 样本目录约定

Phase 0 当前样本目录：

- [prompt-md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/pack-formats/prompt-md)
- [prompt-bundle](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/pack-formats/prompt-bundle)
- [script-bundle](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/pack-formats/script-bundle)
- [tool-runtime-bundle](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/pack-formats/tool-runtime-bundle)
- [deep-agent-bundle](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/pack-formats/deep-agent-bundle)
- [workflow-bundle](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/pack-formats/workflow-bundle)
- [clinical-method-bundle](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/pack-formats/clinical-method-bundle)

这些样本的目的不是“能真实运行”，而是：

- 让格式能被识别
- 让字段能被 review
- 让后续 Package Pipeline 设计不再靠拍脑袋
