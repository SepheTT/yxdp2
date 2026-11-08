# 隔离浏览器验收复现

本轮没有浏览器通过结果。Chrome 启动以 SIGABRT 结束，清理报 EPERM；已授权浏览器工具返回 `The browser access host is unavailable`。未提权、修改权限或重试安全参数，未生成截图。证据见 `burden-browser-tests.log`、`burden-browser-block.json`。

下面的脚本供具有正常浏览器授权的后续验收环境使用。它加载真实生产组件及预先编写的合成登记/答案，通过纯函数确认合同逐表核对；不接业务数据库、模型、实际登录或应用服务。实际事务、owner、来源锁与零 skill/version/run 由隔离 PG 测试证明。即使此脚本通过，也不等于真实 member 或目标作者验收。

在 worktree 根目录准备临时依赖（已存在时勿覆盖）：

```bash
ln -s /Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules frontend/node_modules
mkdir -p /tmp/b1-burden-ui output/playwright
frontend/node_modules/.bin/esbuild tasks/b1-authoring/browser-harness.tsx --bundle --format=iife --platform=browser --tsconfig=frontend/tsconfig.json --alias:react=./frontend/node_modules/react --alias:react-dom=./frontend/node_modules/react-dom --define:process.env='{}' --define:process.env.NODE_ENV='"development"' --outfile=/tmp/b1-burden-ui/bundle.js
```

在 `frontend` 目录生成测试样式，然后回 worktree 根目录：

```bash
./node_modules/.bin/tailwindcss -i src/app/globals.css -o /tmp/b1-burden-ui/app.css --minify
```

在一个终端运行临时 loopback 测试页面：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b1-authoring/browser-harness.py /tmp/b1-burden-ui
```

在另一个终端运行：

```bash
node tasks/b1-authoring/browser-check.cjs
```

脚本逐次观察页面，展开完整回读再确认当前 family；输出四个问题与手选样式同一次确认；最后保存、重开。预期内容确认 36/38 次、独立答案 88/78 份、覆盖 696/578。成功才生成浏览器动作和结果 JSON，以及桌面/窄屏截图。预置登记和答案未经过真人输入，所以自动化耗时不作为 U/T 产品证据。

结束后用 Ctrl-C 停止这个测试页面，并只移除自己创建的 `frontend/node_modules` 软链。不操作现有应用服务。若权限入口受阻，保留失败结果并停止，不调整权限或安全设置。
