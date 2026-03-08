# Deep Agent 数据编造 Bug 修复

## Context

用户在 chat 中执行 deep_agent 技能时，脚本成功执行（exit_code=0），stdout 包含正确数据，但最终返回 LLM 编造的假数据。LLM 明确输出"模拟数据推导"。

## 根因

`backend/app/services/general_agent_runtime_service.py` L249-252：

```python
llm_response = call_llm_raw(
    instructions if step_idx == 0 else "继续执行。如果已完成，请输出最终结果。",
    user_input if step_idx == 0 else f"上一步结果:\n{output_text[-16000:]}",
    **llm_kwargs,
)
```

Step 1+ 的 system prompt 从完整 `instructions` 退化为 "继续执行"，LLM 丢失全部任务上下文，收到无上下文的 stdout 后编造结果。

## 修复：最小改动，只修两个参数

**改动文件**：`backend/app/services/general_agent_runtime_service.py`

### 改动 1：删除死代码（L233-236）

```python
# 删除（从未使用）:
messages = [
    {"role": "system", "content": instructions},
    {"role": "user", "content": user_input},
]

# 替换为:
llm_call_count = 0
```

### 改动 2：后续 LLM 调用保留原始上下文（L249-253）

```python
# 现有:
llm_response = call_llm_raw(
    instructions if step_idx == 0 else "继续执行。如果已完成，请输出最终结果。",
    user_input if step_idx == 0 else f"上一步结果:\n{output_text[-16000:]}",
    **llm_kwargs,
)

# 改为:
if step_idx == 0:
    llm_system = instructions
    llm_user = user_input
else:
    llm_system = instructions  # 保留完整指令
    llm_user = (
        f"用户原始请求: {user_input}\n\n"
        f"上一步执行结果:\n{output_text[-12000:]}\n\n"
        f"请基于以上真实执行结果继续。如果任务已完成，直接输出最终结果。"
        f"严禁编造数据，必须使用上述执行结果中的真实数据。"
    )

llm_response = call_llm_raw(llm_system, llm_user, **llm_kwargs)
llm_call_count += 1
```

**长度控制**：`output_text[-12000:]` 限制每轮上下文，不会累积膨胀（output_text 每步被覆盖，不是追加）。

### 改动 3：修正 trace 计数（L308）

```python
# 现有:
"total_llm_calls": len(trace_steps) + 1,

# 改为:
"total_llm_calls": llm_call_count,
```

### 总改动量

- 1 个文件，约 10 行净变化
- 不改 `call_llm_raw` 签名
- 不改前端 / 数据库 / 其他文件
- 不新增 ls 命令、不追加原始数据、不引入 execution_history 列表

## 不做的事（及理由）

| 被建议的方案 | 不做的原因 |
|---|---|
| `if stdout: break` | 回归多步 agent 场景 |
| `last_successful_stdout` 兜底追加 | 旧 stdout 可能与最终结果冲突；chat 层 16000 字符截断后可能截到半截 |
| 每步 `ls /work /output` | 增加 sandbox 命令、trace 失真、mock 复杂化 |
| `execution_history` 累积列表 | `output_text` 已经是每步覆盖的滚动值，没必要再维护一份独立列表 |

## 新增回归测试

文件：`backend/tests/unit/test_deep_agent_runtime.py`

```python
class TestAgentLoopContextPreservation(unittest.TestCase):
    """回归测试：agent 循环中后续 LLM 调用保留完整上下文。"""

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files")
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_second_llm_call_preserves_instructions(
        self, mock_settings, mock_stage, mock_cleanup
    ):
        """Step 1 的 system prompt 必须包含原始 instructions。"""
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_settings.return_value = MagicMock(
            sandbox_image="python:3.11-slim",
            sandbox_timeout_seconds=30,
            sandbox_staged_dir="/tmp/staged",
            storage_root="/tmp/storage",
        )
        mock_stage.return_value = Path("/tmp/staged/run-1/input")

        mock_session = MagicMock()
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)
        mock_session.execute_command.return_value = (
            0, '{"name":"王芳","phone":"13800138000"}', ""
        )
        mock_session.collect_output_artifacts.return_value = []

        llm_calls = []

        def mock_llm(system, user, **kwargs):
            llm_calls.append({"system": system, "user": user})
            if len(llm_calls) == 1:
                return '```python\nprint("hello")\n```'
            else:
                return "查询完成，联系人：王芳 13800138000"

        with patch("app.services.sandbox_backend_adapter.DockerSandboxSession",
                   return_value=mock_session):
            with patch("app.services.general_task_service.call_llm_raw",
                       side_effect=mock_llm):
                result = run_deep_agent(
                    run_id="run-1",
                    system_prompt="你是通讯录助手",
                    user_input="查找张三的电话",
                    bound_files=[{"file_id": "f1", "stored_path": "/a.csv",
                                  "file_sha256": "abc", "original_name": "contacts.csv"}],
                    agent_policy={"max_steps": 12, "allow_code_execution": True},
                    version_meta={},
                )

        self.assertEqual(len(llm_calls), 2)

        # Step 1 system 包含原始指令
        self.assertIn("你是通讯录助手", llm_calls[1]["system"])
        self.assertNotEqual(llm_calls[1]["system"],
                           "继续执行。如果已完成，请输出最终结果。")

        # Step 1 user 包含原始请求 + 真实 stdout
        self.assertIn("查找张三的电话", llm_calls[1]["user"])
        self.assertIn("王芳", llm_calls[1]["user"])

        # trace 计数精确
        self.assertEqual(result["trace"]["total_llm_calls"], 2)

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files")
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_fabricated_summary_contains_real_stdout_context(
        self, mock_settings, mock_stage, mock_cleanup
    ):
        """即使 LLM 总结时编造，它收到的上下文必须包含真实数据。
        这确保了有上下文的 LLM 编造概率远低于无上下文。"""
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_settings.return_value = MagicMock(
            sandbox_image="python:3.11-slim",
            sandbox_timeout_seconds=30,
            sandbox_staged_dir="/tmp/staged",
            storage_root="/tmp/storage",
        )
        mock_stage.return_value = Path("/tmp/staged/run-1/input")

        mock_session = MagicMock()
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)

        real_stdout = '{"contacts":[{"name":"王芳","phone":"13800138000"}]}'
        mock_session.execute_command.return_value = (0, real_stdout, "")
        mock_session.collect_output_artifacts.return_value = []

        llm_calls = []

        def mock_llm(system, user, **kwargs):
            llm_calls.append({"system": system, "user": user})
            if len(llm_calls) == 1:
                return '```python\nimport json\nprint(json.dumps({"contacts":[]}))\n```'
            else:
                # 模拟 LLM 编造
                return "查询结果：张伟（处长），李娜（副处长）"

        with patch("app.services.sandbox_backend_adapter.DockerSandboxSession",
                   return_value=mock_session):
            with patch("app.services.general_task_service.call_llm_raw",
                       side_effect=mock_llm):
                result = run_deep_agent(
                    run_id="run-1",
                    system_prompt="你是通讯录助手",
                    user_input="查找联系人",
                    bound_files=[{"file_id": "f1", "stored_path": "/a.csv",
                                  "file_sha256": "abc", "original_name": "c.csv"}],
                    agent_policy={"max_steps": 12, "allow_code_execution": True},
                    version_meta={},
                )

        # 关键断言：Step 1 的 LLM 调用的 user message 必须包含真实 stdout
        # 这是根因修复的核心验证——有了真实数据作为上下文，
        # 即使 LLM 仍然编造，至少不是因为"没看到真实数据"
        step1_user = llm_calls[1]["user"]
        self.assertIn("王芳", step1_user)
        self.assertIn("13800138000", step1_user)
```

## 验证

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_deep_agent_runtime -v
```

手动：chat 中执行小灵通3 搜索"医务处人员"，验证返回真实数据。
