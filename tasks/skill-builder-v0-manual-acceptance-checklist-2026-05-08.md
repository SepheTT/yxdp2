# Skill Builder V0 手工验收 Checklist

这份清单用于让 Claude 或人工 reviewer 在真实 UI 中验收 Skill Builder V0 主链路。它不是开发计划，也不是代码 review 提示词；执行者只需要按步骤操作、记录证据、给出 pass/fail 结论。

## 0. 执行原则

- 只做手工验收，不改代码、不改文档、不提交。
- 不跑 GitHub CI。
- 优先使用真实 UI；只有定位失败原因时才查看浏览器 Network、后端日志或数据库。
- 每一步都要记录证据：截图、URL、skill_id、suite_name、version_id、toast 文案、diff 截图或 Network 响应。
- 如果遇到 P0/P1 级问题，停止后续操作，直接写验收失败报告。

## 1. 验收范围

本次验收只覆盖 Skill Builder V0：

- `decision_tree`：PPI/SUP 决策树。
- `weighted_scoring`：集采药品综合评分。
- UI 主链路：创建 skill、编辑草稿、单预览、批量回归、保存服务端回归集、设默认、门禁通过后保存版本、保存后 diff 可见。
- 安全语义：无服务端 suite 时保存语义、失败 suite 阻断保存、本机 cases 不被默认 suite 静默覆盖。

明确不验收：

- GitHub CI。
- Playwright / RTL 自动化。
- 大规模多人协作、审批流、GitOps。
- 业务医学内容质量，只验工程链路和状态语义。

## 2. 前置环境

建议从最新 `main` 开始：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2
git status --short --branch
git log -1 --oneline
```

启动依赖：

```bash
docker-compose up -d
```

启动 backend：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2
cd backend
source .venv/bin/activate
uvicorn app.main:app --reload
```

启动 frontend：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend
npm run dev
```

打开：

- `http://127.0.0.1:3000/skill-studio`
- 如需直接进入 AI 创建页：`http://127.0.0.1:3000/skill-studio/ai-create`

记录：

| 项 | 值 |
| --- | --- |
| git commit | |
| backend URL | |
| frontend URL | |
| 登录用户/角色 | |
| 验收时间 | |

## 3. 基线本地回归

先跑本地最小回归，确保不是环境坏：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_artifact_first_v0 \
  backend.tests.unit.test_skill_import_pipeline \
  backend.tests.unit.test_skill_regression_suite_schema_migration -v

cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend
npm run test:skill-builder
npx tsc --noEmit
```

通过标准：

- backend 相关套件通过；PG integration skip 可接受。
- `npm run test:skill-builder` 全过。
- `tsc --noEmit` 无输出。

记录结果：

| 命令 | 结果 | 备注 |
| --- | --- | --- |
| backend unittest | | |
| test:skill-builder | | |
| tsc --noEmit | | |

## 4. 验收 A：Decision Tree 主链路

### A1. 创建 PPI/SUP 决策树 skill

1. 进入 `/skill-studio/ai-create`。
2. 在“选择产物类型”中选择 `PPI/SUP 决策树`。
3. 创建成功后进入对应编辑页。
4. 记录当前 URL、`skill_id`、当前版本 id。

通过标准：

- 页面进入 skill 编辑器。
- 能看到决策树编辑区域、单预览区域、批量验证/回归集区域。
- 如果没有服务端回归集，保存区应提示“暂无服务端回归集，保存不强制门禁”或等价文案。

记录：

| 项 | 值 |
| --- | --- |
| decision_tree skill_id | |
| base version_id | |
| 初始门禁提示 | |

### A2. 无 suite 保存语义

1. 在决策树编辑区做一个很小的 label 或 keyword 修改。
2. 不创建服务端回归集，直接保存版本。
3. 观察保存按钮是否允许保存。
4. 保存后记录 toast、version id、最近保存差异区块。

通过标准：

- 无服务端 suite 时允许保存。
- 保存后出现成功 toast。
- 最近保存差异区块持续可见，不应被版本刷新后立即清空。
- diff 至少包含刚才修改的 label 或 keywords。

记录：

| 项 | 值 |
| --- | --- |
| no-suite save version_id | |
| toast | |
| diff 是否可见 | |
| diff 关键变化 | |

### A3. 单预览

使用输入：

```text
患者入住 ICU，感染性休克，予机械通气治疗。
```

通过标准：

- 单预览能返回结构化结果。
- outcome 应倾向“建议考虑 PPI/SUP 预防”或等价高危建议。
- 不应产生前端异常、空白区域或未捕获报错。

记录：

| 项 | 值 |
| --- | --- |
| 单预览 outcome | |
| degraded/warning | |

### A4. 批量回归用例

在批量验证 textarea 中使用。注意：这里粘贴的是病例数组本身，不要外包 `{ "cases": [...] }`；UI 会在提交时组装 backend payload。

```json
[
  {
    "name": "ventilation-pass",
    "parsed_text": "患者机械通气治疗。",
    "expected": {
      "outcome": "建议考虑 PPI/SUP 预防"
    }
  },
  {
    "name": "low-risk-pass",
    "parsed_text": "普通病房患者，无机械通气，无消化道出血。",
    "expected": {
      "outcome": "暂不支持常规预防性 PPI"
    }
  },
  {
    "name": "skipped-no-expected",
    "parsed_text": "患者入住 ICU。"
  }
]
```

通过标准：

- 批量验证成功运行。
- 结果中应有 passed 和 skipped，failed 应为 0。
- 如果 skipped 存在，保存门禁仍要求至少一个 passed 且 failed=0。

记录：

| 项 | 值 |
| --- | --- |
| total | |
| passed | |
| failed | |
| skipped | |

### A5. 保存服务端 suite 并设为默认

1. 点击保存服务端回归集。
2. suite 名称建议：`SB-V0-DT-smoke-YYYYMMDD-HHMM`。
3. 勾选“设为默认”（如 UI 有 checkbox）。
4. 保存。
5. 刷新页面或重新进入该 skill 编辑页。

通过标准：

- suite 出现在服务端回归集列表。
- suite 显示默认标记。
- 重新进入页面后默认 suite 自动加载。
- 批量结果被清空，需要重新运行才算门禁通过。

记录：

| 项 | 值 |
| --- | --- |
| suite_name | |
| 是否默认 | |
| 刷新后是否自动加载 | |
| 刷新后 batch result 是否清空 | |

### A6. 门禁通过后保存版本

1. 重新运行批量验证。
2. 确认 failed=0 且 passed>0。
3. 再做一个小修改。
4. 保存版本。

通过标准：

- 保存按钮在 gate 通过后可用。
- 保存成功。
- 保存后 diff 可见，并包含修改内容。
- release note 如手填，应出现在版本保存语义中；如不手填，应使用自动摘要。

记录：

| 项 | 值 |
| --- | --- |
| gated save version_id | |
| release note | |
| diff 关键变化 | |

### A7. 失败 suite 阻断保存

把批量用例临时改成错误期望：

```json
[
  {
    "name": "wrong-expectation",
    "parsed_text": "患者机械通气治疗。",
    "expected": {
      "outcome": "暂不支持常规预防性 PPI"
    }
  }
]
```

运行批量验证。

通过标准：

- 批量结果 failed>0。
- 保存按钮应被禁用，或保存前明确阻断。
- UI 不应把 failed=0/skipped-only 误判为通过。
- 不应创建新的版本。

记录：

| 项 | 值 |
| --- | --- |
| failed 数 | |
| 保存按钮状态 | |
| 是否意外创建新版本 | |

## 5. 验收 B：Weighted Scoring 主链路

### B1. 创建集采药品综合评分 skill

1. 进入 `/skill-studio/ai-create`。
2. 在“选择产物类型”中选择 `集采药品综合评分`。
3. 创建成功后进入对应编辑页。
4. 记录 URL、`skill_id`、当前版本 id。

通过标准：

- 页面进入 weighted scoring 编辑器。
- 能看到 value sources / indicators / rules / normalization 等受限编辑区域。
- 能看到单预览和批量验证/回归集区域。

记录：

| 项 | 值 |
| --- | --- |
| weighted_scoring skill_id | |
| base version_id | |

### B2. 无 suite 保存语义

1. 修改一个 value source label，例如把 `指南推荐强度` 改为 `指南推荐强度（院内复核）`。
2. 不创建服务端 suite，直接保存版本。

通过标准：

- 无服务端 suite 时允许保存。
- 保存成功后 diff 可见。
- diff 中应出现 value source label 改动。

记录：

| 项 | 值 |
| --- | --- |
| no-suite save version_id | |
| diff 关键变化 | |

### B3. 单预览

在结构化 values 输入区使用：

```json
{
  "drug_profile": {
    "consistency_evaluation_passed": true,
    "safety": {
      "serious_adverse_reaction_signal": "未见明确严重风险信号"
    },
    "special_population": {
      "risk_level": "老年/肝肾功能异常/妊娠等人群说明充分"
    }
  },
  "guideline": {
    "recommendation_level": "强推荐或一线选择"
  },
  "procurement": {
    "supply_stability_level": "近 12 月供应稳定"
  },
  "price": {
    "decrease_percent": 35
  }
}
```

通过标准：

- 单预览生成评分报告。
- grade 应为 `优先纳入` 或等价最高档。
- total score 应大于等于 90。
- 不应出现 `weighted_scoring_no_input_values`。

记录：

| 项 | 值 |
| --- | --- |
| grade | |
| total_score | |
| warnings | |

### B4. 批量回归用例

使用。注意：这里粘贴的是病例数组本身，不要外包 `{ "cases": [...] }`；UI 会在提交时组装 backend payload。

```json
[
  {
    "name": "high-score-pass",
    "values": {
      "drug_profile": {
        "consistency_evaluation_passed": true,
        "safety": {
          "serious_adverse_reaction_signal": "未见明确严重风险信号"
        },
        "special_population": {
          "risk_level": "老年/肝肾功能异常/妊娠等人群说明充分"
        }
      },
      "guideline": {
        "recommendation_level": "强推荐或一线选择"
      },
      "procurement": {
        "supply_stability_level": "近 12 月供应稳定"
      },
      "price": {
        "decrease_percent": 35
      }
    },
    "expected": {
      "grade": "优先纳入",
      "total_score_gte": 90
    }
  },
  {
    "name": "no-input-degraded-pass",
    "values": {},
    "expected": {
      "grade": "数据不足",
      "degraded_reason": "weighted_scoring_no_input_values",
      "total_score": "未评估"
    }
  },
  {
    "name": "skipped-no-expected",
    "values": {}
  }
]
```

通过标准：

- total=3。
- passed 至少 2。
- failed=0。
- skipped=1。

记录：

| 项 | 值 |
| --- | --- |
| total | |
| passed | |
| failed | |
| skipped | |

### B5. 保存服务端 suite、设默认、门禁保存

1. 保存服务端回归集，建议名称：`SB-V0-WS-smoke-YYYYMMDD-HHMM`。
2. 设为默认。
3. 刷新页面确认默认 suite 自动加载。
4. 重新运行批量验证。
5. 修改一个 label 或 rule points。
6. 保存版本。

通过标准：

- 默认 suite 自动加载。
- 批量结果通过后保存按钮可用。
- 保存成功后 diff 可见。
- diff 具体显示 label / points / normalization 变化，不应为空。

记录：

| 项 | 值 |
| --- | --- |
| suite_name | |
| gated save version_id | |
| diff 关键变化 | |

### B6. 失败 suite 阻断保存

临时把高分 case 的 expected 改错：

```json
[
  {
    "name": "wrong-grade",
    "values": {
      "drug_profile": {
        "consistency_evaluation_passed": true,
        "safety": {
          "serious_adverse_reaction_signal": "未见明确严重风险信号"
        },
        "special_population": {
          "risk_level": "老年/肝肾功能异常/妊娠等人群说明充分"
        }
      },
      "guideline": {
        "recommendation_level": "强推荐或一线选择"
      },
      "procurement": {
        "supply_stability_level": "近 12 月供应稳定"
      },
      "price": {
        "decrease_percent": 35
      }
    },
    "expected": {
      "grade": "数据不足"
    }
  }
]
```

通过标准：

- 批量结果 failed>0。
- 保存按钮不可用，或保存时被阻断。
- 不应创建新版本。

记录：

| 项 | 值 |
| --- | --- |
| failed 数 | |
| 保存按钮状态 | |
| 是否意外创建新版本 | |

## 6. 验收 C：前端状态语义

### C1. 默认 suite 自动加载

对 A/B 两个 skill 都做：

1. 确保存在默认服务端 suite。
2. 离开编辑页。
3. 重新进入编辑页。

通过标准：

- 默认 suite 自动选中。
- batch textarea 显示默认 suite 的 cases。
- batch result 为空，需要重新运行。

### C2. 本机 cases 不被静默覆盖

对 A/B 任一 skill 做：

1. 在 batch textarea 中输入一份自定义本机 cases。
2. 不保存到服务端。
3. 触发刷新 suite 列表：刷新页面、切版本后回来，或让另一 tab 修改/删除服务端 suite 后回到当前页。

通过标准：

- 如果本机 cases 有编辑，UI 不应静默覆盖为默认 suite cases。
- 如果服务端 suite 已变化，应出现“本机用例已保留；请确认后重新加载”或等价提示。
- 保存门禁应保持 fail-closed：需要重新加载/重新运行后才能保存。

### C3. Dirty update confirm

1. 加载一个服务端 suite。
2. 修改 batch textarea。
3. 选择“更新/覆盖当前服务端 suite”。

通过标准：

- UI 应弹出二次确认，说明会覆盖服务端 cases。
- 取消时不应发送保存请求、不应进入 saving 卡住状态。
- 确认后才允许 PATCH。

### C4. 删除当前 suite

1. 删除当前选中的服务端 suite。
2. 如果存在默认 suite，观察 fallback；如果不存在默认 suite，观察 selectedSuiteId 清空。

通过标准：

- 删除不应清空 localStorage 本机 cases。
- 删除当前选中 suite 时 batch result/snapshot 应清空。
- 删除非当前 suite 不应误清当前选择。

### C5. list 失败 fail-closed

可选执行。通过断网、临时停 backend、或在 Network 中阻断 list API 模拟。

通过标准：

- suite list 失败时保存门禁应显示无法读取服务端回归集或等价错误。
- 保存按钮应保持禁用。
- 不应退化成“暂无服务端回归集，保存不强制门禁”。

## 7. 验收报告模板

执行完成后，用下面格式回报：

```text
Skill Builder V0 手工验收结论：Pass / Conditional Pass / Fail

环境：
- commit:
- backend:
- frontend:
- user:

Decision Tree:
- skill_id:
- suite_name:
- no-suite save: pass/fail
- gated save: pass/fail
- gate fail blocks save: pass/fail
- diff visible: pass/fail
- 证据截图/说明:

Weighted Scoring:
- skill_id:
- suite_name:
- no-suite save: pass/fail
- gated save: pass/fail
- gate fail blocks save: pass/fail
- diff visible: pass/fail
- 证据截图/说明:

Frontend State:
- default auto-load:
- local cases preserved:
- dirty update confirm:
- delete suite behavior:
- list failure fail-closed:

P0/P1:
- 无 / 列表

P2:
- 列表

P3:
- 列表

最终建议：
- 可正式视为 V0 验收通过 / 需修复后再验收
```

## 8. Fail 判定

出现任一情况，应判定为 Fail 或至少 Conditional Pass：

- gate failed 后仍能保存并产生新版本。
- skipped-only 被当作 gate passed。
- list regression suites 失败后保存门禁 fail-open。
- 保存成功后 diff 区块立即消失。
- default suite 自动加载静默覆盖本机已编辑 cases。
- decision_tree / weighted_scoring 任一主链路无法完成 gated save。
- 保存服务端 suite 或设置默认出现 500 / 未捕获异常。

## 9. 验收后清理建议

如果验收用 skill/suite 只是临时资产：

- 可以保留，名称前缀 `SB-V0-*` 便于后续追踪。
- 如需删除，只删除服务端回归集或临时 skill，不要清理 unrelated 数据。
- 删除前记录 skill_id / suite_id，方便定位历史问题。
