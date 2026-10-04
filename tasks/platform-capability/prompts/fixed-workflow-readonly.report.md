# 固定流程只读查看交付报告

日期：2026-10-05。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-roview`。
分支：`feat/fixed-workflow-readonly-view`。起始及交付时 HEAD：`136d68cff10cbe73b892d598d7bb499c7d38f959`。

## 目标与结论

**READY：本次前端只读查看功能已完成。** PPI 固定流程、就诊批量组合、包含未知或不可选择节点的流程，可以在原 Skill Studio V2 路由查看完整图形，包含迭代体。页面显示“这是固定流程，只能查看，不能修改”，提供带当前 `version_id` 的运行页链接。

完成条件是：每个节点及连线都保留；名称和普通说明来自现有目录；未知类型保留类型标签；查看页无编辑、保存、对话修改、测试或发布操作；前端测试证明无修改请求；核实后端现有拒绝编辑保护。

后端证据有明确边界：**已发布版本编辑请求确实被拒绝；未发布草稿的 autosave 并非全面禁止写入。** 本次没有改动后端，也没有把“校验失败”写成“草稿写入被拒绝”。详见下文。

## 原因与现有能力核查

1. 原页面对整个节点目录运行 `catalogRendererCoverage`。目录新增 `table_prepare` / `table_review_result` 后，任何流程页面都可能直接返回阻断文案，包括没有使用这些类型的普通流程。
2. 可编辑模型的 `normalizeWorkflowV2Definition` 只接受当前 13 种 inspector 类型。未知节点会被过滤，其连接也会因端点不再存在而被过滤。直接让原编辑器继续渲染，会显示一个不完整的流程。
3. PPI 固定资产的源码 owner 是 `backend/app/services/ppi_review_workflow.py:fixed_definition`。当前结构为 4 个主节点、4 个迭代体节点，主图与子图各有 3 条连接。迭代体中的 `table_review_result` 同样需要保留。
4. 就诊批量资产的 owner 是 `backend/app/services/encounter_batch_workflow.py:fixed_batch_definition`。全部节点类型都在现有 inspector 清单内，所以仅检测未知类型不够；开始节点声明的 `list<encounter>` 输入用于识别受控批量组合。
5. 节点标签与说明来自 `general_workflow_v2_registry.py:build_safe_node_catalog`，再经 `runtime_capability_catalog_sources.py` 和 `runtime_capability_catalog_service.py:193` 投影。投影已有 `selectable` 元数据，但没有独立的 `fixed_only` 节点清单。后端 PPI 固定结构约束仍由 `general_workflow_v2_service.py:1474` 调用原 owner 校验。

因此没有新增第二份固定节点类型清单，也没有新增节点编辑配置或猜测宿主 profile。前端判定使用已有 inspector 覆盖、实际节点目录、`selectable === false` 和批量输入契约，并递归检查子流程。

## 实现

| 文件 | 改动与原因 |
| --- | --- |
| `frontend/src/components/skill-editor/workflow-mode/v2/GeneralWorkflowV2EditorPage.tsx` | 在当前存储版本上计算只读查看模式；替换原目录不匹配时的阻断页；加载未完成时关闭写入口；在修改、冲突重试和发布入口增加保护。 |
| `frontend/src/components/skill-editor/workflow-mode/v2/workflow-v2-renderers.ts` | 新增当前流程及迭代体的只读判定。目录里其他流程使用的固定类型不会再单独导致普通流程停止显示。 |
| `frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2FixedView.tsx` | 直接从存储 JSON 投影只读图形，不经过可编辑标准化函数；保留未知节点、连线和源端口；递归显示子流程；选择节点可读完整说明；提供横幅及运行链接。 |
| `frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2Canvas.tsx` | 导出现有卡片和卡片数据类型供只读图复用；卡片支持只读徽标、类型标签和不可连接端口；原画布位置提交增加只读守卫。 |
| `frontend/tests/fixed-workflow-readonly.fixture.json` | 使用实际后端注册表、PPI asset owner 和 encounter asset owner 生成合成 fixture，只使用合成资源标识。 |
| `frontend/tests/fixed-workflow-readonly.vitest.jsx` | 页面级只读回归及图形契约测试。 |
| `frontend/vitest.fixed-workflow.config.mjs` | 单独的 jsdom 测试入口；测试缓存放系统临时目录，适配当前工作树共享的 node_modules。 |

固定图没有节点库、inspector、对话修改 drawer、迭代编辑 dialog、测试工作台或发布 dialog。编辑控件不挂载；保留选择节点、查看说明、缩放和平移。

### 防修改链路

- 图形组件不接收 `onChange`、保存函数或版本写 API。
- React Flow 不注册节点/连线 change、拖拽提交、连接、重连或删除回调。
- 节点明确 `draggable=false`、`connectable=false`、`deletable=false`；连线不可重连或删除；关闭删除快捷键。
- 卡片端口 `isConnectable=false`。
- 页面原 autosave `flush` 仍检查 `readOnly`；本次将本地修改保护移到状态更新之前，冲突重试也检查只读。
- 固定页面分支先于测试和发布页面返回，发布函数额外检查固定查看模式。
- 展示布局只在内存计算，未保存到原定义，也未提交服务端。

## 已执行验证

### TypeScript

在 `frontend/` 执行：

```bash
npx tsc --noEmit
```

退出码 0，无 TypeScript 错误。

### Vitest

**7/7 通过，1 个测试文件通过。** 覆盖：

- 未发布与已发布 PPI：全部 8 节点、6 连线，真实 owner 的迭代结构、目录标签及说明、运行版本链接。
- 点击节点、Delete 按键及推进 2 秒定时器后，没有 autosave 或 publish 调用，输入定义保持一致。
- 就诊批量组合：全部 4 节点、2 连线，已知类型也进入只读。
- 未知类型：节点、原名称、类型标签及连接保留。
- 宿主 `selectable=false` 投影触发只读，无前端固定类型清单。
- 普通流程：即使目录包含固定类型，也仍进入可编辑业务视图。
- 子流程中的未知类型触发只读判定。

测试仅替换 React Flow 的浏览器承载层，实际页面模式判定、共享节点卡片、定时器和写 API 守卫仍执行生产实现；读取 API 用合成 fixture 替换，写 API 用 spy 检查。没有宣称此测试等同真实浏览器视觉验收。

本工作树 `frontend/node_modules` 链接到主工作树，且没有安装 Vitest。首次 `npx vitest` 因 `~/.npm` 缓存写入权限失败；已有临时 Vitest 4 工具又遇到共享 node_modules 的配置缓存权限及缺少 jsdom。最终在临时目录安装 `vitest@2.1.9`、`jsdom@26.1.0`，没有改仓库依赖或 lockfile。执行方式：

```bash
npm_config_cache=/private/tmp/fixed-workflow-npm-cache npm install \
  --prefix /private/tmp/fixed-workflow-test-tools \
  --no-package-lock --no-audit --no-fund vitest@2.1.9 jsdom@26.1.0
```

临时 `/private/tmp/fixed-workflow-test-tools/vitest.config.mjs` 导入仓库配置，仅追加 Vitest 包的绝对路径 alias，解决 npx 临时包无法从工作树解析的问题：

```javascript
import original from '/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-roview/frontend/vitest.fixed-workflow.config.mjs';
export default { ...original, resolve: { alias: {
  ...original.resolve.alias,
  vitest: '/private/tmp/fixed-workflow-test-tools/node_modules/vitest/dist/index.js'
} } };
```

在 `frontend/` 执行的通过命令：

```bash
node /private/tmp/fixed-workflow-test-tools/node_modules/vitest/vitest.mjs \
  run --config /private/tmp/fixed-workflow-test-tools/vitest.config.mjs
```

### 后端现有保护

在 `backend/` 执行，**19/19 通过**：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPYCACHEPREFIX=/private/tmp/fixed-workflow-pycache \
.venv/bin/python -m unittest \
  tests.unit.test_general_workflow_v2_service.TestAutosaveCas \
  tests.unit.test_ppi_review_s3s4.FixedGraphTests \
  tests.unit.test_general_workflow_v2_encounter_batch -v
```

这些是现有针对性测试，证明版本不可修改、CAS/权限、PPI 精确结构、批量串行与版本 pin 等契约；不是 PostgreSQL 真实运行验收，未调用真实模型。

另对实际 `api_workflow_v2_autosave_draft` 路由处理函数做四次定向探针：数据库读取替换成真实 owner 生成的合成已发布资产行，写函数及事务 commit 使用 spy；启用检查用 mock 打开，服务逻辑保持真实。

| 资产 | 身份 | 修改内容 | 结果 |
| --- | --- | --- | --- |
| PPI 固定流程 | admin | 修改节点名称 | 422 `version_immutable`，0 writes / 0 commits |
| PPI 固定流程 | member 作者 | 修改节点名称 | 422 `version_immutable`，0 writes / 0 commits |
| encounter batch | admin | 修改节点名称 | 422 `version_immutable`，0 writes / 0 commits |
| encounter batch | member 作者 | 修改节点名称 | 422 `version_immutable`，0 writes / 0 commits |

**必须保留的边界：** 后端 `autosave_workflow_v2_draft` 对未发布草稿有意保存校验错误及问题清单（`general_workflow_v2_service.py:2480` 至后续 UPDATE，现有 `test_an_invalid_draft_is_stored_with_its_issues` 也通过）。因此不能推断“任何直接 API 请求都无法修改未发布固定草稿”。本次保证是从这个只读页面不会产生修改；已发布资产仍由后端明确拒绝编辑；PPI 结构变动仍不能通过固定组合校验。本次未扩展未发布草稿的服务端不可变策略。

### 其他检查与范围

- `git diff --check` 通过。
- 后端代码、测试文件均未改动；按用户要求，未跑全量后端套件。
- 未修改 `.env`，未提交，未暂存。
- 未改数据库、运行状态、模型路由或部署。
- 起始即存在的 `fixed-workflow-readonly.prompt.md`、`fixed-workflow-readonly.codex.log` 未由本次实现改写。
- 未启动或切换现有本地服务，未做真实浏览器截图或线上验证。

## Now / Later / Not needed

- **Now：** 固定及未知流程的完整只读展示、防页面修改、版本运行链接和指定检查，已完成。
- **Later：** 如果另行要求未发布固定资产也禁止通过直接 API 编辑，需要明确并调整后端草稿策略；本报告没有将其宣称为现有能力。
- **Not needed：** 新增固定节点编辑器、复制固定节点类型清单、修改运行器或注册表、真实模型调用、全量后端套件、提交及部署。
