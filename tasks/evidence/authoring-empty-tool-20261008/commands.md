# 本次命令与隔离

所有操作 cwd 为 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-emptytool`。未运行 `--record-health`。

Python：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`；本机模型命令设置 `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend:.`，脚本加载本机主仓配置并在业务连接上 `SET TRANSACTION READ ONLY`。QualificationClient 的 audit 仅保存在 JSON。

## SSH 原版只读诊断

入口 `ssh -o BatchMode=yes -i /Users/ryan/Downloads/id_rsa -p 22322 root@123.182.124.194`，命令 `docker exec -i -w /app -e PYTHONPATH=/app -e PYTHONDONTWRITEBYTECODE=1 medai-os-prod-backend-1 python - --live`。

传入内存中的诊断脚本：`diagnose.py` 与当前基线 `scripts/validate_general_authoring_fixtures.py`；容器镜像没有该资格脚本，因此只在 Python 内存中加载它，没有复制文件或修改容器。SQL 连接设置 READ ONLY；没有读取容器 .env。捕获到 `middle-before.json`。另只读查询 exact BMI dependency 和 endpoint fingerprint 得到 `middle-dependency.json`。

## 本机首轮因果对照

```sh
$PYTHON_BIN tasks/evidence/authoring-empty-tool-20261008/replay-first.py original
$PYTHON_BIN tasks/evidence/authoring-empty-tool-20261008/replay-first.py projected
```

执行时输出分别保存为 `local-replay-original.json`、`local-replay-projected.json`。

## 本机修复后真实模型

```sh
$PYTHON_BIN tasks/evidence/authoring-empty-tool-20261008/run-snapshot.py
$PYTHON_BIN tasks/evidence/authoring-qualification-20261008/run-live-readonly.py --model-id qwen3.8-27b
```

快照脚本修正目录读取入口后的两次输出为 `local-snapshot-after-02.json`、`local-snapshot-after-03.json`。六题输出为 `local-suite-after-01.json`。本任务目录保留了同内容 `run-live-readonly.py`，便于重复执行。

## 单测、完整离线验收

共同环境：

```sh
export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/authoring_emptytool_20261008_test
export PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
export FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules
```

定向单测还设置 `PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/emptytool-pycache`。修复前只执行新增模块；修复后执行：

```sh
$PYTHON_BIN -m unittest tests.unit.test_authoring_empty_tool_name tests.unit.test_general_authoring_workflow_v2 tests.unit.test_authoring_qualification_current_platform -v
```

临时创建 `agent-runtime/node_modules` 指向主仓依赖。依次运行：

```sh
TEST_ISOLATION_REPORT_DIR="$PWD/tasks/evidence/authoring-empty-tool-20261008/isolation-acceptance" bash scripts/acceptance/run_platform_acceptance.sh
TEST_ISOLATION_REPORT_DIR="$PWD/tasks/evidence/authoring-empty-tool-20261008/isolation-test-all" bash scripts/test-all.sh
```

脚本在 app imports 前安装 test_env：强制 mock model、关闭 registry，并用网络和 PostgreSQL guard 阻止业务库/外部网络访问。数据库连接日志证明实际连接目标；完成后通过 PostgreSQL admin 连接只删除上述任务测试库，并只 unlink 本次创建的依赖软链。
