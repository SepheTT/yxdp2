# S3 新建病历版本试跑 JSON 类型修复

状态：**READY**。工作分支 `fix/s3-record-trial-json`；基线 `0c336895c05f398928c1a4003e1508c2bebdc5c0`。

## 目标与根因

目标：由已发布版本内容新建的 S3 病历版本，使用 dict encounter 引用启动 Studio 试跑，可以完成默认材料预取并进入现有工具循环首轮；旧版本保留原路径。验收为真实配置离线回归、平台离线零失败/错误/跳过，以及仓库根全量零失败/错误（记录现有 opt-in、外部夹具及环境限制跳过）。

生产库连接先执行 `SET default_transaction_read_only=on`，只 SELECT 读取失败版本、其已发布来源版本及指定失败 run。确认：

- 新版本 `f0f88c90-baaa-42c7-84ad-582da74d57c4`：`deep_agent / tool_runtime_v1`，`record_reading_contract=skill_loop_v1`，未发布。数据库 JSON 列均为字符串。
- 来源已发布版本 `fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516` 的 input_schema、material_plan/skill_config（去除新 contract）、agent_policy、tool_runtime_tools 与离线 fixture 一致。
- 原 run `8a4b47f2-cec9-4ef5-9aad-5b12ff62099b` 为 failed/execution，报错与用户提供证据一致。

可执行的离线 HTTP 回归：`POST /skills/{id}/versions` 创建草稿 → `POST /skill-editor/{id}/versions/{version}/preview-stream` → `stream_skill_run` 冻结输入 → `_execute_deep_agent` → `run_tool_runtime_agent` → `RecordSkillInput`。模型 transport 使用 mock；病历为合成测试库记录；版本配置取真实失败版本的材料计划与声明。

根因链：

1. `build_skill_version_snapshot` 将已解析的 input_schema 保存进 `_material_plan_snapshot`。
2. `_execute_deep_agent` 读取冻结快照，将 `frozen_plan["input_schema"]`（dict）赋给 `version_meta["input_schema_json"]`。skill_config 同时也变为 dict；这些是正常运行时形态。
3. `material_blocks/skill_input.py:69` 调用 `loads_json(version.get("input_schema_json"), {})`。
4. 原 `loads_json` 无条件调用 `json.loads`，dict 导致 TypeError，默认材料预取和首轮模型调用均未开始。

修复前真实配置回归复现同一失败；dict skill_config 形态还在试跑入口的 template 校验触发同类 TypeError。不是 encounter 引用本身被重复解析，也不是模型或病历材料内容问题。

## 修改

- `backend/app/core/database.py`：`loads_json` 对已经解码的 dict/list 直接返回；字符串、bytes、None、非法 JSON 的原处理不变；不支持的对象类型仍报 TypeError。修共用类型边界，避免各消费者重复添加保护或重新编码冻结快照。
- `backend/app/services/skill_run_service.py`：执行线程 `_finish_streamed_execution` 在 rollback/失败落库之前，以 ERROR、run_id、完整 exception chain 记录异常。HTTP 等待者断开后也由实际执行线程记录失败；失败持久化和重新抛出保持原逻辑。
- 新增 `backend/tests/unit/test_s3_record_trial_json.py` 与真实配置 fixture，并接入平台离线 manifest。覆盖已发布来源 → 新版本 → preview → 冻结配置 → 默认材料 → 同一工具循环首轮；skill_config 字符串/dict 两种形态、dict encounter 引用、禁止旧 report agent、异常堆栈及失败落库、JSON helper 兼容性。
- 旧版本分流条件未改。平台现有 `test_record_skill_input`、`test_skill_run_patient_record_result` 等同时验收旧路径与一般非病历路径。

## 验收

| 检查 | 执行结果 |
| --- | --- |
| 真实配置 HTTP 回归与 JSON 边界 | 3 项通过；两种 skill_config 形态均到首轮 mock，并保存 success/studio_eval、material_model_delivery |
| 平台离线入口 | 321 项，0 失败，0 错误，0 跳过 |
| 仓库根全量 | 13,057 项，0 失败，0 错误，114 跳过；631.576 秒，进程退出码 0 |
| `git diff --check` | 通过 |

执行命令（复用主 checkout 的 Python 环境，PYTHONPATH 明确指向本 worktree）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/s3_record_trial_20261008_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
TEST_ISOLATION_REPORT_DIR=/tmp/s3-platform-isolation \
bash scripts/acceptance/run_platform_acceptance.sh

TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/s3_record_full_20261008_test \
TEST_ISOLATION_REPORT_DIR=/tmp/s3-full-isolation \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-s3fix/backend \
PYTHONPYCACHEPREFIX=/tmp/s3-full-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py' -v
```

全量跳过涉及现有 opt-in PG/沙箱测试、仓库外真实历史病历与模型采集包、OS 进程元数据/Node 投影等环境限制及已退役测试契约；新增 S3 三项没有跳过。平台进程退出码同为 0。两套隔离日志均只记录各自测试库连接，`nonlocal-attempts.log` 均为 0 字节。

原始执行日志：`/tmp/s3-before.log`、`/tmp/s3-after.log`、`/tmp/s3-platform.log`、`/tmp/s3-full.log`。隔离 bootstrap 忽略项目 .env、禁用真实模型、使用独立 Redis，拦截外部网络及应用 Redis/Qdrant 端口。

## 两次 422 与日志补充

现存 `storage/dev-processes/backend.log` 确认同版本两次 422 后一次 200，但没有请求/响应正文，无法确定历史 422 的唯一原因。离线入口复现两种恰好 50 字节的响应：

- encounter 作为 JSON **字符串**传入：`{"detail":"PATIENT_RECORD_ENCOUNTER_IDS_REQUIRED"}`。
- 声明之外再传 encounter 引用字段：`{"detail":"PATIENT_RECORD_ENCOUNTER_NOT_DECLARED"}`。

两种都在 run 创建前被校验拒绝；正确 dict encounter 请求可进入执行。50 字节不是 JSON 重复解析根因的证据，不能据此推断历史调用参数确实一致。

另在生产 `backend.err.log` 找到了原 run 的 exception chain，链路与离线复现一致；Rich 的极窄终端排版把路径、代码与 run_id 切碎，因此先前难以读出。新增线程边界日志不是替换现有 runtime logger，而是确保执行线程始终有自己的失败记录。

## 边界

未调用真实模型，未重启或变更现有服务，未写生产库，未读/打印 .env，未使用或配置被禁用模型，未 commit/push。原有 `.codex-out/` 未改动。

本次 READY 仅表示代码与离线验收就绪；不表示实际真实模型临床试跑通过。真实模型复跑属于后续已运行服务采用此代码后的验证，本次未执行。
