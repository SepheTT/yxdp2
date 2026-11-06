对话输入区病历带入与单份选择修复（2026-11-07）

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-carry`；分支：`fix/composer-record-carry`；基线：`962101b95b415d4b1d9e7aca08b4009d841bdbab`。开始时工作区干净。

完成条件：刷新恢复推荐后，“用这个”能按对应推荐轮恢复固定版本病历；权限不足或固定版本不可用时保持“还缺”，不能自动运行；单份字段的选择器只允许一份，多份字段保持批量交互。

1. 缺口 1 的根因：病历身份原来没有随推荐请求持久化。`ChatView` 只发送 `composer_intent=material_task`、`composer_skill_mode=prepare` 和正文，已有测试明确断言请求不含病历 ID。`NewTaskComposer` 的首轮交接虽在 sessionStorage 中携带 `materialRecord`，`pendingFirstTurnRequestBody` 也没有把它发送到后端。实际带入依赖 React 中的 `pendingRecord` 和材料草稿；刷新后丢失。后端请求模型、请求身份及普通会话绑定都没有这份材料草稿身份。
2. 缺口 2 的根因：对话清单与正式运行页共用 `SkillRunMaterialForm → RecordPicker`，没有另一套可直接复用的单选弹窗。原组件虽有 `max` 参数，但普通技能只有一个 `encounter` 字段时被传入 300；即使 `max=1`，仍保留批量文案和全选入口，选第二份只会报超限。

修复后的身份链：发送时携带最小 `composer_record={encounter_id, version_id, label}`；后端校验上传人/管理员访问权限及病历与版本归属（兼容已有合并关系），把身份存入原用户消息的 `tool_args_json`，并纳入请求幂等身份。接受消息时附上服务端生成的推荐轮 `turn_id`。历史适配器将其投影为用户消息的 `composerRecord`，避免相邻用户消息合并丢失轮次。前端只按推荐卡的 `selectionSourceTurnId` 精确匹配这条历史身份，不从其它轮次或当前默认版本猜测。

病历选择优先级沿用现有草稿行为：当前输入草稿或取消清单后保留的材料里已有明确选择时，优先使用它；当前没有病历时，才读取该推荐轮发送时保存的身份。清单里先有 A、取消后再明确选 B 时，单份字段用 B 替换 A。恢复仍调用现有 `hydrateRunPreselection`，由受权限约束的病历/版本 GET 接口重新核验；权限不足、病历不存在或固定版本不可运行时不填字段，继续显示“还缺：一次就诊”，并阻止发送。恢复页面、点击“用这个”和选择材料都不创建运行。

| 场景 | 修复前 | 修复后 |
| --- | --- | --- |
| 刷新后点击推荐“用这个” | 草稿身份丢失，需要重选 | 使用该推荐轮保存的病历与固定版本，并重新校验 |
| 当前草稿另选了病历 | 当前草稿被带入 | 保持草稿优先，使用最后明确选择的病历 |
| 无访问权限或原版本失效 | 没有可靠恢复路径 | 不带入，保持缺项，不换成新版，不自动 POST |
| 单份字段打开选择器 | 300 份文案、全选、可多选 | “选择一份准备完成的病历。”；隐藏两种全选；选第二份替换第一份，显式选择版本同样替换 |
| 多份字段 `list<encounter>` | 批量选择 | 保持 300 份上限、全选与多选；显式 `multiple=false` 按单份处理 |

改动文件（均在本工作区）：

| 文件 | 用途 |
| --- | --- |
| `backend/app/schemas/chat.py` | 声明最小请求身份和历史消息字段 |
| `backend/app/api/v1/chat.py` | 校验访问与版本归属，写入既有消息元数据及请求身份 |
| `backend/app/services/agent_runtime_chat_adapter.py` | 将元数据绑定到实际接受的推荐轮 |
| `backend/app/services/chat_message_adapter.py` | 历史消息只读投影，保留准确用户消息边界 |
| `frontend/src/lib/api.ts` | 请求与历史消息类型 |
| `frontend/src/components/chat/first-turn.ts` | 新建对话首轮发送固定病历身份 |
| `frontend/src/components/chat/ChatView.tsx` | 既有对话发送身份、按轮恢复、草稿优先 |
| `frontend/src/components/chat/SkillMaterialChecklist.tsx` | 单份字段中新选择替换旧病历 |
| `frontend/src/components/skill-run/SkillRunMaterialForm.tsx` | 按字段单份/多份语义传递上限，两入口共用 |
| `frontend/src/components/skill-run/RecordPicker.tsx` | 在既有 `max=1` 模式补齐单份交互和文案 |
| `frontend/src/components/chat/ChatView.recommendations.dom.test.tsx` | 刷新恢复、准确轮次、权限、原版本失效、草稿优先及无自动 POST |
| `frontend/src/components/skill-run/RunEntry.batch2.dom.test.tsx` | 紧凑/完整清单、单份替换、显式版本、多份保持、补充资料重新确认 |
| `backend/tests/unit/test_chat_composer_verification.py` | 请求元数据、权限拒绝、版本归属、合并关系及准备模式边界 |
| `backend/tests/unit/test_composer_record_carry.py` | 接受消息至历史投影的轮次绑定、相邻消息、旧数据、幂等版本身份 |
| `tasks/composer-record-carry/report.md` | 本报告 |

验证命令与结果：前端命令均在 `frontend` 目录执行，日志保存在 `/tmp/composer-record-carry-*.log`。

| 命令 | 结果 |
| --- | --- |
| `./node_modules/.bin/tsc --noEmit --incremental false` | PASS，退出码 0 |
| `node --import tsx --test src/components/chat/ChatView.recommendations.dom.test.tsx src/components/chat/SkillMaterialChecklist.dom.test.tsx` | PASS，30/30 |
| `npm run test:record-picker` | PASS，51/51，含分页、取消、批量回归及新增单份用例 |
| `npm run test:run-ui-batch2` | PASS，RunEntry 27/27，其余脚本全部通过；已有三份固定病历交接仍走原批量路径 |
| `npm run test:run-ui-batch3` | PASS，41/41 |
| 下列后端单测命令 | PASS，45/45 |
| `git diff --check`（仓库根） | PASS |

本工作区没有 `backend/.venv`，因此使用主仓已有 Python 解释器；没有安装依赖。仓库默认 unittest 引导会启动隔离 Redis 并初始化测试数据库，与本次“不启动服务”约束冲突；本次通过临时 `sitecustomize.py` 跳过该引导，仅运行 mock 单测。该守卫设置测试隔离标记，并拒绝环境文件打开、socket 连接及子进程创建；用空白进程环境启动，不继承密钥。实际命令（仓库根）：

```sh
env -i PATH="$PATH" \
  PYTHONPATH=/tmp/composer-record-carry-test-guard:backend \
  YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false \
  PYTHONPYCACHEPREFIX=/tmp/pycache \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_composer_record_carry \
  backend.tests.unit.test_chat_composer_verification \
  backend.tests.unit.test_agent_runtime_phase6_chat_adapter \
  backend.tests.unit.test_chat_material_prepare -v
```

临时守卫位置：`/tmp/composer-record-carry-test-guard/sitecustomize.py`。本次后端结果证明 mock 接受/序列化/权限调用链行为，不代表真实数据库运行；前端为 DOM 回归，没有启动服务或做验证机端到端验收。

Now：两处缺口及对应回归已闭合。Later：无本次完成条件所需的后续实现。Not needed：新表、持久化整份草稿、额外弹窗、推荐/运行逻辑调整及重构。

历史限制：修复前已经发送的推荐请求没有保存病历身份，无法可靠补录；这类旧推荐保持缺项，需手动选择。新请求才具备刷新恢复能力。

执行边界：未读取环境/密钥文件，未操作进程或服务，未安装依赖，未改动指定的同事维护文件，未执行 git add/commit/push。

VERDICT: READY
