# L4 药品说明书库只读浏览实施报告

## 目标与完成条件

目标：登录成员在资料库页中浏览当前已安装的通用 `label_package/v1` 数据包，完成搜索、分页、选择说明书、查看完整章节及表格的只读闭环。

原始链路：`load()` → 已验证哈希的 SQLite 只读连接 → `Package.section()` 已能交付原文；缺少成员可用的列表/详情接口与浏览入口。此次只补齐这两层。

完成条件：三个 GET 接口、available 控制标签可见性、列表与右侧详情、原文章节与二维表、失败提示均由新增测试验证；完整知识页测试脚本和禁止环境文件加载的生产构建通过。

## 改动文件

| 文件 | 改动 |
| --- | --- |
| `backend/app/services/label_library.py` | 新增包信息、浏览搜索、详情查询、浏览用章节排序及二维表转换；查询复用 Package 现有只读连接 |
| `backend/app/api/v1/label_library.py` | 三个 GET 路由，统一要求 `require_role("member")`；未配置/加载失败提供可读提示 |
| `backend/app/main.py` | 挂载新 v1 路由 |
| `frontend/src/lib/api.ts` | 只读 API 类型和 GET 客户端 |
| `frontend/src/components/library/LabelLibraryBrowser.tsx` | 包状态、条件标签、搜索分页表格及右侧章节详情 |
| `frontend/src/app/(admin)/library/page.tsx` | 接入标签与条件内容；说明书页隐藏原文件管理/上传入口 |
| `frontend/src/app/(admin)/library/library.css` | 桌面双栏布局；沿用现有资料库面板样式 |
| `backend/tests/unit/test_label_library_browse.py` | 最小测试包及 16 项离线 API/查询/权限测试 |
| `frontend/src/app/(admin)/library/LabelLibraryBrowse.dom.test.tsx` | 实际知识页的 7 个 DOM 场景；只替换无关文件组件和后端响应 |
| `frontend/package.json` | 新测试加入 `test:library-document-knowledge`；该脚本使用 `node --import tsx`，避免 CLI 建立 IPC 管道 |
| `tasks/label-library/no-env-preload.cjs` | 构建/前端测试保护：替换 Next 环境文件加载，并拒绝环境文件与受限目录的读取 |
| `tasks/label-library/interface-examples.json` | 用新增测试包实际调用 TestClient 保存的完整接口响应 |
| `tasks/label-library/{backend-tests,backend-package-regression,frontend-tests,frontend-build}.log` | 实际执行日志 |
| `tasks/label-library/impl-L4-report.md` | 本报告 |

## 行为与接口约定

- 路径均在 `/api/v1/label-library` 下；响应沿用 `{success,data,error}` 包装。成员及管理员可读，匿名 401、viewer 403。现有文件列表允许 viewer；本接口按本任务“至少登录成员”的要求收紧到 member。
- `GET /package`：未配置或加载/查询失败仍返回 HTTP 200，`available=false`，同时返回 `reason` 和 `reason_code`（`not_configured` / `load_failed`）；版本/授权/来源为 null，数量为 0。不暴露异常文本或文件系统路径。
- `GET /labels?q=&limit=&offset=`：默认 limit=20、offset=0；limit 1–100，offset ≥0，q 最长 200 字符。搜索通用名、商品名、英文名、关联成分中英文名、批准文号及文号原文；字面子串匹配，参数绑定，转义 `%`、`_` 和反斜线。空查询按通用名（SQLite NOCASE）、label_id 排序分页；不使用匹配器，也不执行产品身份推断。
- 列表返回 `items,total,limit,offset,package_version`；规格及批准文号按 ordinal 返回，文号优先保留原文。包不可用返回可读的 503；详情不存在为 404。
- `GET /labels/{label_id}`：基本信息、规格、批准文号、成分、全部章节、package_version。每章只有 `text` 或来自 `Package.section()` 的 `items`；条目按 item_no 保持顺序，保留 content，表格转为 `table_rows: string[][]`。前端按文本节点展示原文，不解析原文 HTML。
- 标签仅在包可用且成员可访问时显示；未配置、包加载失败或请求失败时，页头下显示一句提示。标签页内没有任何上传、编辑、保存或数据写入入口。
- 搜索采用提交方式。列表选中后在右侧展示详情，支持关闭；章节使用原生可折叠 details，默认展开。列表和详情各自忽略已经过期的请求结果。

### 章节顺序规则

浏览专用顺序如下，同括号为相同排序等级、保持库内相对顺序的别名：

警告 → 药品名称 →（成份、成分）→ 性状 → 作用类别 →（适应症、适应证、功能主治）→ 规格 → 用法用量 → 不良反应 → 禁忌 → 注意事项 → 孕妇及哺乳期妇女用药 → 儿童用药 → 老年用药 → 特殊人群用药_其他 → 药物相互作用 → 药物过量 →（临床试验、临床研究）→ 临床药理 → 药理毒理 → 非临床毒理 → 药代动力学 → 药物滥用和依赖性 → 药学研究 → 贮藏 → 包装 → 有效期 → 执行标准 → 批准文号 → 上市许可持有人 → 生产企业 → 核准日期 → 修改日期。

无法归类的章节全部放在后面：先保留 sections 表 rowid 顺序，再补上仅存在于 items 表的章节（首次出现的 rowid 顺序）。不按未知章节名称重新排序。上述规则只用于浏览，不改变问答/匹配的章节选择。

二维表支持数组行、header/headers/columns + rows/data/body/cells，以及对象行数组；null 单元格显示空字符串，数字保留文本。未知 JSON 结构以完整 JSON 文本置于单元格中，避免静默丢失原文。

## 接口响应示例（合成测试包）

以下均由 TestClient 实际返回；三个合成记录，无真实药品或患者数据。完整示例另见 `interface-examples.json`。

### GET /api/v1/label-library/package

```json
{
  "success": true,
  "data": {
    "available": true,
    "package_version": "browse-test-v1",
    "data_license": "未确认（待商务确认）",
    "source_label": "synthetic · test · 未确认（待商务确认） · browse-test-v1",
    "label_count": 3
  },
  "error": null
}
```

### GET /api/v1/label-library/labels?q=Alpha&limit=1&offset=0

```json
{
  "success": true,
  "data": {
    "items": [
      {
        "label_id": "test:1",
        "generic_name": "Alpha片",
        "trade_name": "商品1",
        "manufacturer": "测试厂家",
        "specs": [
          "10mg",
          "20mg"
        ],
        "approvals": [
          "国药准字 H00000001"
        ]
      }
    ],
    "total": 1,
    "limit": 1,
    "offset": 0,
    "package_version": "browse-test-v1"
  },
  "error": null
}
```

### GET /api/v1/label-library/labels/test:1

```json
{
  "success": true,
  "data": {
    "label_id": "test:1",
    "website": "test",
    "record_id": "1",
    "generic_name": "Alpha片",
    "trade_name": "商品1",
    "english_name": "English 1",
    "manufacturer": "测试厂家",
    "holder": "测试持有人",
    "dosage_form": "片剂",
    "source_url": null,
    "fetched_at": null,
    "approved_at": null,
    "revised_at": null,
    "qc_result": "通过",
    "specs": [
      "10mg",
      "20mg"
    ],
    "approvals": [
      "国药准字 H00000001"
    ],
    "ingredients": [
      {
        "name": "合成成分1",
        "english_name": "Ingredient 1"
      }
    ],
    "sections": [
      {
        "section": "药品名称",
        "text": null,
        "items": [
          {
            "item_no": 0,
            "content": "名称原文",
            "table_rows": []
          }
        ]
      },
      {
        "section": "适应症",
        "text": "测试原文，不作临床用途",
        "items": []
      },
      {
        "section": "用法用量",
        "text": null,
        "items": [
          {
            "item_no": 1,
            "content": "第一项",
            "table_rows": [
              [
                "列一",
                "列二"
              ],
              [
                "值一",
                "值二"
              ]
            ]
          },
          {
            "item_no": 2,
            "content": "第二项",
            "table_rows": [
              [
                "项目",
                "值"
              ],
              [
                "测试",
                ""
              ],
              [
                "另一项",
                "0"
              ]
            ]
          }
        ]
      },
      {
        "section": "贮藏",
        "text": "测试贮藏原文",
        "items": []
      },
      {
        "section": "附录Z",
        "text": "未知章节先插入",
        "items": []
      },
      {
        "section": "附录A",
        "text": "未知章节后插入",
        "items": []
      },
      {
        "section": "条目附录",
        "text": null,
        "items": [
          {
            "item_no": 0,
            "content": "只有条目的章节",
            "table_rows": []
          }
        ]
      }
    ],
    "package_version": "browse-test-v1"
  },
  "error": null
}
```

### GET /api/v1/label-library/package（未配置）

```json
{
  "success": true,
  "data": {
    "available": false,
    "package_version": null,
    "data_license": null,
    "source_label": null,
    "label_count": 0,
    "reason": "药品说明书库尚未配置，请联系管理员。",
    "reason_code": "not_configured"
  },
  "error": null
}
```

## 测试与执行结果

| 验证 | 实际结果 | 证据 |
| --- | --- | --- |
| 新增后端离线测试 | 16/16 通过 | `backend-tests.log` |
| 现有说明书包回归 | 14/14 通过 | `backend-package-regression.log` |
| `npm run test:library-document-knowledge` | 完整脚本退出码 0，15 个测试文件通过；其中新增 DOM 7 个场景通过 | `frontend-tests.log` |
| `npm run build` | 退出码 0；编译、类型检查、静态页面生成完成 | `frontend-build.log` |
| `git diff --check` | 通过 | 终端实际执行 |

新增后端覆盖：包版本/授权/来源/真实计数、通用/商品/英文名称、成分中英文、批准文号及原文、空查询分页、字面查询与空结果、详情基本信息/章节顺序/条目顺序/二维表、未知章节与仅条目章节、未配置、旧配置名兼容、损坏包、加载/查询失败、404、分页参数边界、所有接口匿名拒绝及 viewer 拒绝、SQLite 写入失败及写 HTTP 方法 405。

新增 DOM 覆盖：未配置/加载失败/网络失败时不出现标签且有提示、包可用时出现标签及元信息、搜索请求/列表元数据/选择详情、原文与二维表单元格、关闭详情及翻页、空结果/列表失败、详情失败、迟到详情响应不替换当前选择；全部相关浏览请求均为 GET。

后端成功命令（仓库根目录，测试模式禁止加载环境文件）：

```sh
YXDP2_TEST_MODE=1 PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/private/tmp/label-library-pycache backend/.venv/bin/python -m unittest discover -s backend/tests/unit -p test_label_library_browse.py -v
YXDP2_TEST_MODE=1 PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/private/tmp/label-library-pycache backend/.venv/bin/python -m unittest discover -s backend/tests/unit -p test_check_runner_label_package.py -v
```

前端成功命令（frontend 目录）：

```sh
env -i PATH="$PATH" HOME="$HOME" TMPDIR=/private/tmp NODE_OPTIONS="--require=$PWD/../tasks/label-library/no-env-preload.cjs" npm run test:library-document-knowledge
env -i PATH="$PATH" HOME="$HOME" TMPDIR=/private/tmp NEXT_TELEMETRY_DISABLED=1 NODE_OPTIONS="--require=$PWD/../tasks/label-library/no-env-preload.cjs" npm run build
```

前端运行清空继承环境；保护脚本在每个 Node 子进程中禁用 Next 环境文件加载，并拦截受限文件读取。构建未加载环境配置。没有调用模型或真实数据包。

### 受阻入口与偏差

- 最初按 `backend.tests.unit...` 模块名运行时，仓库测试 bootstrap 尝试启动隔离 Redis，沙箱在本地端口 bind 处报 `PermissionError: [Errno 1] Operation not permitted`，测试未开始。改用单文件 unittest discovery 后，新增 16 项全部执行并通过；未把受阻运行计为通过。
- 原有 tsx CLI 在本沙箱创建 IPC 管道时 `listen EPERM`。仅将同一知识页测试脚本的启动形式改为 `node --import tsx`，全部既有测试文件保持不变，最终完整 npm 脚本通过。
- 未执行依赖真实 PostgreSQL/Redis 的集成测试或在线生产包浏览器验收；本次要求的后端单测、前端 DOM 脚本及构建均已实际完成。桌面布局由代码与 DOM 验证，未声称完成浏览器像素级验收。
- 页面采用现有知识页的右侧详情交互与 Tables/Tabs/面板样式；可折叠章节使用原生 details，无新 UI 库，无手机适配。
- Now：本次只读浏览闭环已完成。Later：无必需后续项。Not needed：数据写入口、匹配/问答/check_runner 改造、平台基础设施变更。
- 所有项目改动限于指定工作区；没有 Git 写操作、提交、推送、服务启停或数据库业务数据变更。

READY

## L4b

### 目标与因果链

目标：保留 L4 的平台通用只读浏览闭环，使说明书列表与同页“我的文件”的组件、布局和交互一致；包不可用时不干扰其他标签。

已观察到的问题：L4 单独实现了提交式搜索、文字加载状态和双按钮分页，绕开 FileTable 已有组件；页外常驻 Notice 又把说明书包故障带到所有资料标签。此次直接复用现有组件及样式，删除页外 Notice。完成条件为指定交互、接口边界及测试清单覆盖，并清理本任务调试产物。

以下内容覆盖上文 L4 中的旧搜索、分页、提示条、测试脚本启动方式及调试产物说明；上文合成包接口响应示例保留在报告正文，不再依赖外部 JSON。

### L4b 改动文件

| 文件 | 本轮改动 |
| --- | --- |
| `frontend/src/components/library/LabelLibraryBrowser.tsx` | 300ms 防抖；复用小输入框、列表容器、Loader2、Table 和 DataTablePagination；新增“说明书列表”标题；详情字号、间距复用现有文件详情 class；删除 Notice 组件 |
| `frontend/src/app/(admin)/library/page.tsx` | 移除页外 LabelLibraryNotice 及其 import；仅 available=true 时显示说明书标签；标签内列表/详情失败仍各有一句可读提示 |
| `frontend/src/app/(admin)/library/LabelLibraryBrowse.dom.test.tsx` | 更新无标签/无提示条断言，验证防抖重置与合并、翻页/每页条数、搜索回首页、真实分页组件和 Loader2；保留原文、二维表、详情竞态及 GET 断言 |
| `backend/app/api/v1/label_library.py` | offset 范围改为 0–1000000；limit 仍为 1–100 |
| `backend/app/services/label_library.py` | q 去除全部空白后复用 `_approval_number()`，作为额外 OR 条件匹配批准文号；继续参数绑定及 LIKE 字面转义；规范化为空时不增加全匹配 |
| `backend/tests/unit/test_label_library_browse.py` | 新增批准文号前缀/空白规范化用例，补 offset 上限及上限外拒绝断言 |
| `scripts/acceptance/offline_manifest.json` | 新增“说明书数据包与只读浏览”分组，纳入 test_label_library_browse 与已验证离线通过的 test_check_runner_label_package；两者均仅出现一次 |
| `frontend/package.json` | 还原原有 14 处 `tsx` 启动方式；与 HEAD 相比仅新增本任务 DOM 测试条目，其他字段保持一致 |
| `tasks/label-library/impl-L4-report.md` | 追加本节 |

删除的本任务产物：`backend-tests.log`、`backend-package-regression.log`、`frontend-tests.log`、`frontend-build.log`、`no-env-preload.cjs`、`interface-examples.json`。本轮临时验证保护脚本和日志位于 `/private/tmp/label-library-l4b/`，不进入任务交付目录。

`tasks/label-library/l2-test-results-2026-10-15.json` 已逐字节对照 HEAD，未改动。L4 原有的 main.py、api.ts、library.css 改动均保留，本轮未改这些文件。

### 与 FileTable / 文件详情对照

| 部位 | 复用内容与交互 |
| --- | --- |
| 左栏标题 | 同 page.tsx 文件列表的 `library-pane-header library-main-header` → 标题/描述结构；标题为“说明书列表”，描述保留包版本、授权及数量 |
| 搜索 | 同 FileTable 的 `file-table-toolbar` 与 Input `h-8 w-[160px] text-caption-light`；无搜索按钮，输入停止 300ms 后查询，连续输入重置计时，搜索变化回首页 |
| 加载中 | 同 FileTable 的 `flex justify-center py-12` + Loader2 `h-5 w-5 animate-spin text-muted-foreground`；列表及详情均使用转圈 |
| 表格 | 同 `file-table-container`、`file-table-scroll`、Table `text-caption-light min-w-[600px]`；复用 Table 系列组件及行 hover/选择背景 |
| 分页 | 直接使用同一 DataTablePagination；“共 N 条”、首页/上一页/下一页/末页、页码、10/20/50 每页条数，切换每页条数回首页；加载或空结果时按 FileTable 的分支不渲染分页 |
| 详情 | 保留右栏、关闭、完整原文、默认展开章节及二维表；使用 `file-detail-panel` 的 16/18px 内边距、14px 子项间距，`file-detail-title` 的 15px 标题及现有 metadata/正文 class；元数据行间距同现有文件详情 |

### 测试结果（本轮实际执行）

| 验证 | 结果 |
| --- | --- |
| test_label_library_browse | 17/17 通过，含新增批准文号规范化及 offset 边界 |
| test_check_runner_label_package | 14/14 离线通过，确认后才加入清单 |
| test_check_runner_label_lookup | 25/25 通过 |
| 上述三模块联合运行 | 56 项，退出码 0；使用合成包及临时 SQLite，未使用真实包、模型或业务数据库 |
| 新增前端 DOM | 8 个场景通过，包含真实分页组件的四个翻页按钮和每页条数选择器；所有浏览请求均为 GET |
| `npm run test:library-document-knowledge` | 新增 DOM 通过后，原有 tsx CLI 创建 IPC 管道被沙箱拒绝（listen EPERM），退出码 1；不计为完整 npm 脚本通过 |
| 同一前端脚本的临时等价执行 | 按 package.json 的原顺序执行全部 15 个测试文件，仅在临时命令中把 tsx CLI 换成 node --import tsx；15/15 通过，退出码 0，未再次改写 package.json |
| TypeScript | `frontend/node_modules/.bin/tsc --noEmit -p frontend` 与 `npx --prefix frontend tsc --noEmit -p frontend` 均退出码 0；后者启用 npm offline，仅使用 frontend 已安装的编译器 |
| 额外 test_label_qa_source / test_agent_label_qa_source | 导入测试夹具时触发仓库测试 bootstrap 的隔离 Redis，端口 bind 被沙箱拒绝（PermissionError）；两模块未执行测试体，不计通过 |
| JSON / 改动边界 | 清单 JSON 可解析，两个模块各出现一次；package.json 已与 HEAD 做结构比较，只新增本任务测试条目；L2 JSON 字节一致；git diff --check 通过 |

后端联合成功命令（根目录；临时 runner 在发现测试前安装文件访问审计，拒绝环境/密钥文件读取）：

```sh
YXDP2_TEST_MODE=1 PYTHONPATH=backend:. \
  PYTHONPYCACHEPREFIX=/private/tmp/label-library-l4b/pycache \
  backend/.venv/bin/python /private/tmp/label-library-l4b/run_backend.py \
  test_label_library_browse.py test_check_runner_label_package.py test_check_runner_label_lookup.py
```

前端等价执行从 package.json 读取 `test:library-document-knowledge`，按 ` && ` 拆分命令；原有 tsx 命令仅在内存中改为 `node --import tsx <原测试路径>`，逐个执行并检查退出码。运行时清空继承环境，临时 guard 禁用 Next 环境文件加载并拒绝读取环境/密钥文件。新增 DOM 直接运行也通过。

本轮新增用例的接口行为示例：合成包中批准文号为 `H00000001`，`q=国药准字H00000001`、`q=国药准字 H00000001` 以及包含制表符、换行、全角空格和小写 h 的输入均返回 `total=1`、`label_id=test:1`；`offset=1000000&limit=100` 返回 200、空 items，`offset=1000001` 返回 422。其余完整响应结构见上文合成包示例。

### 偏差与范围

- 约束偏差：检查仓库测试初始化时曾误读并打印含测试 DSN 的源码行，违反本任务该项约束；随后停止展开这些初始化文件，后续输出过滤此类行，后端联合验证使用文件访问审计。此处不复述该行或其值。未读取 `.env`、`.env.*`、`secrets/`。
- 原有 npm 入口在沙箱中的 IPC 限制已如实列出；通过的是同一清单的等价逐文件执行，未将它表述为原命令成功。额外两个问答回归因隔离 Redis 初始化受阻，未绕过仓库隔离机制。
- 根目录裸 `npx tsc --noEmit -p frontend` 没有找到根目录本地编译器，尝试访问 npm registry 后因网络限制失败；改用 frontend 已安装的同一编译器、相同项目与检查参数，最终通过。未安装依赖。
- 仅检查桌面布局代码和 DOM 行为，未执行真实浏览器截图/像素验收，未做手机适配。
- Now：本轮组件对齐、条件标签、查询边界、清单及产物清理已完成。Later：可在允许 IPC/隔离 Redis 的环境复跑原入口和两个受阻回归。Not needed：通用组件改造、数据写入口、模型/部署策略变更、大型评测。
- 没有执行 git 写操作、提交、推送、服务启停或业务数据写入；未配置或调用被禁模型。

READY
