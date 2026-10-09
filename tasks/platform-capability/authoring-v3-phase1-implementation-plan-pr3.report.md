# 第 1 期 PR3 填写页实施报告

状态：READY（PR3 实施与离线检查完成；真实浏览器验收由 Claude 按用户分工完成，不代表已上线或发布验收）。

## 范围与完成条件

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authv3`。
- 分支：`feat/authoring-v3-phase1-pr3`；本轮 HEAD 与本地 origin/main 均为 `29dbc151065acbb574df546f96f5da8d3406505d`，已包含 #810、#814。
- 仅实现 `/skill-studio/create` 可直访填写页。完成条件是七栏、三类处理选择、归类、依据选择、服务器预览、清单核对、保存与继续接通既有 PR1/PR2 接口，DOM、tsc 与完整平台离线验收通过。
- 未切换默认入口，未增加试跑、生成/apply、发布、详情或 AI 批注。后端仅补填写页专用原文件上传来源，原因与边界如下。

## 原因与接线

新增填写页解决旧入口不能按七栏原文保存与恢复的问题。沿用已批准计划和修订 1，实读根 AGENTS.md 的 Decision and Execution Standard、优先开发/架构文档及 Skill 创建协议/事实源索引；本轮用户已明确授权实施，不再次请求同一方案确认。

样板来源：`yxdp2-wt-authproto` 的 `proto/authoring-v3-clickable`，实读 `frontend/src/app/(admin)/skill-studio/proto-v3/page.tsx`。沿用栏目、引导、文件用途、目录和依据选择布局；使用现有 Header/Main、Card/Button/Input/Textarea/Dialog/Select/Tabs/Checkbox 与 EnhancedFilePicker。没有新导航壳或 CSS 样式系统。三种例子仅提供写法参考，不覆盖已填原文，不预置医学规则或默认知识资料。

现场接线事实：

| 行为 | 已复用 owner |
| --- | --- |
| 部分原文保存、本人恢复与 CAS | `frontend/src/lib/api.ts:createAuthoringForm/updateAuthoringForm/listAuthoringForms/getAuthoringForm`；`backend/app/services/authoring_form_service.py` |
| 服务器正文、资产落点与清单整理 | `prepareAuthoringForm`；`backend/app/services/authoring_form_compile_service.py:prepare_form/read_assets`；`authoring_form_assembler.py` |
| 六类文件上传 | `uploadLibraryFiles/getLibraryFile`；library 原有接口，仅保存文件 ID 和角色 |
| 正式依据选择 | `EnhancedFilePicker(referenceDocumentsOnly=true)`；原有服务器正式资料过滤与 ACL，`basis_file_ids` 与随附参考文件分开保存 |
| 页面权限 | 原 `skill-studio/layout.tsx` feature gate 与产品路由权限；仅补隐藏路由登记，三处展示开关均 false |

PR3 不新建业务 skill，不改变执行轨或证据规则；医学正确性、真实运行与发布不在本 PR 的证明范围。

## 必要的上传 owner 补充

现场回查 `backend/app/services/upload_service.py:ALLOWED_EXTENSIONS` 与 `library.py:upload_library_files` 发现普通文件库拒绝 `.py/.sh/.js/.mjs`，而原已发布版本脚本入口又要求已有 published version。只增加前端“脚本”角色会使用户始终无法上传该类文件；绕到 sandbox/case 上传或直接写已发布目录均不是本次最短、正确接线。

最小修复是原 `POST /library/files/upload` 增加 `upload_origin=authoring_form`，仅接受原文档类型及原脚本 owner 的四种后缀，只允许个人文件范围。沿用原文件存储、member 权限、配额、文件夹 ACL 和响应；脚本仅保存原文件，不生成知识文档、不排解析任务、不运行、不写能力版本。非脚本文档仍走既有 ingest owner。普通 library/chat 上传范围没有扩大，任意二进制、数据库后缀不被此来源接受。生成时文本/后缀检查继续由 PR2 的 read_assets 校验。

6 项新增 API 测试覆盖原字节、owner/scope、混合批次、任意格式拒绝、普通来源不放宽与 viewer 拒绝；manifest 在原末尾继续追加该组。没有新增服务、存储或运行轨。

## 最终行为

- 顶部三选一：一份材料 / 表格逐行或分组 / 一次住院病历；病历页可显式选择检查侧重。
- 七栏仅用途、输入、输出标必填；不完整内容也可保存。例子按栏查看，三类可切换。
- 文件先上传到原文件库，再明确归类；六角色显示预定落点。读取服务器准备结果后才显示已确认文本落点，二进制单列“保存在文件库，尚未进入目录”。移除仅解绑表单。
- 依据选择只接正式参考文档，显示资料准备状态；恢复时从文件库读取名称和状态。
- 目录在宽屏右侧、窄屏下方，点击 SKILL.md 调用服务器 prepare 后只读预览服务器返回的正文（不显示平台内部配置），没有前端拼装替代品。检查项非空时 prepare 会整理清单；仅用户主动操作触发 prepare。
- 表格模式清单在检查项栏旁，显示逐项 instruction 和逐字 source_quote，逐项“未见问题也须引用依据资料”通过 prepare 写回宿主设置。
- 修改任何填写输入或处理选择后，立即清除旧预览、清单及核对确认。保存和 prepare 的迟到响应不能覆盖新文本或恢复旧清单。恢复已整理表单仍要求重新人工核对。
- 1.5 秒停笔自动保存及手动“保存草稿”；创建重试复用请求 ID，后续保存使用服务器最新 revision。保存失败保留原文并停止自动重试，409 不合并、不覆盖，明确让用户选择重载。
- 离开未保存提醒覆盖关闭/刷新、内部链接、共享页头新任务按钮与浏览器返回；重载冲突和载入另一份表单也先提示替换未保存原文。
- “继续填写”读取本人未完成表单，支持分页，按保存时间识别。URL 持有 `draft_id`；初始恢复失败时禁止另建表单，提供重新加载。

## 已执行验证

| 检查 | 最终结果 | 证据 |
| --- | --- | --- |
| `npm run test:authoring-forms` | 6 API 契约 + 20 DOM 用例通过，零跳过 | `/tmp/authoring-pr3-forms.log` |
| `node node_modules/typescript/bin/tsc --noEmit --incremental false` | exit 0 | `/tmp/authoring-pr3-tsc.log` |
| `npm run test:workflow` | exit 0，含新填写页测试脚本 | `/tmp/authoring-pr3-workflow.log` |
| `npm run test:capability-center` | exit 0；77 physical / 77 临时 index tracked / 77 registered | `/tmp/authoring-pr3-capability.log` |
| `npm run test:entry-shell-guard` | exit 0 | `/tmp/authoring-pr3-shell.log` |
| 新上传 API 定向检查及此前缺依赖用例复查 | 7 项通过（上传 6 项 + Node consumer 1 项） | `/tmp/authoring-pr3-upload.log` |
| `scripts/acceptance/run_platform_acceptance.sh` 完整重跑 | **1794 项通过，失败 0、错误 0、跳过 0；676.112 秒** | `/tmp/authoring-pr3-acceptance-final.log` |
| `git diff --check`、实际 index | 检查通过；实际 index 没有暂存内容 | 本轮终态 Git 读取 |

平台计数 1794 将新增 DOM 桥接作为 1 项计入，其内部执行 20 个 DOM 用例；不把二者重复相加。20 个 DOM 用例覆盖处理选择/异步返回失效、七栏原文/CRLF、例子不覆盖、六角色落点、上传后确认、依据选择、自动与手动保存、失败重试、409 重载选择且原文可复制、继续恢复、服务器正文预览、表格逐项证据设置与整理失败重试、未保存离开提醒。

首次完整验收执行 1788 项，失败 1、错误 0、跳过 0；唯一失败是工作树 `agent-runtime` 缺 `ajv` 依赖（`RecognitionPolicyContractTests.test_node_consumer_contract_for_table_paragraph_and_heading`），不是该用例已通过。临时软链主仓 agent-runtime 依赖后，该失败用例定向通过，再新建同名独立测试库完整重跑得到上述 1794/1794。首次失败日志保留在 `/tmp/authoring-pr3-acceptance.log`。

重跑参数：

```sh
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/authoring_v3_pr3_20261009_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules \
bash scripts/acceptance/run_platform_acceptance.sh
```

测试期间临时软链主仓 frontend、agent-runtime 依赖；检查新未提交页面时，用 `/tmp` 的 Git index/objects 登记本 PR 页面供 route-ledger 读取，没有修改实际 index 或提交。验收后已删除独立 `authoring_v3_pr3_20261009_test` 库并查询证明不存在，移除两处依赖软链及临时 Git index/objects。复跑需重新创建独立测试库并临时提供依赖。

没有写 `pharmacy_review`，没有重启服务、调用真实模型、SSH、commit/push 或启用禁用模型/服务。原有 `.codex-out/` 保留。


## 真实环境与 Claude 浏览器交接

本轮只读 GET：`/api/v1/skills/runtime-capability-catalog`、`/general-authoring/brief-options`、`/library/files?reference_documents_only=true&page_size=1` 返回 200；`/general-authoring/forms` 返回 404。本分支代码已提供 forms owner，但当前运行服务尚不能据此认定已加载该 owner；页面会给出明确错误并保留原文。本轮不切换运行态，不重启服务。

没有执行浏览器或真实模型测试。按用户分工，Claude 在加载本分支前后端的环境完成 1440/390 截图、无横向溢出、键盘与焦点，以及真实填写 → 上传/归类 → 依据选择 → 保存 → 关页 → 继续填写 → 表格清单核对 → 切换处理方式使旧结果失效。这里的 DOM 测试不证明像素布局或医学正确性。

DOM 测试使用假 API（意外 fetch 会直接失败），仅替换共享页头和依据选择器来验证接线参数/选择回调；Card/Dialog/Select/Tabs/Textarea/Checkbox 等实际组件参与 DOM 测试。共享依赖中的不同 Radix focus-scope 在 jsdom 内有焦点陷阱冲突，测试关闭 jsdom 元素 focus；真实焦点和依据选择器完整交互由 Claude 浏览器核对。

## Now / Later / Not needed

- Now：本 PR 的填写、保存与核对，以及上述离线检查。
- Later：PR4 的精确版本试跑与发布，PR5 的详情/入口切换，第 2 期 AI 批注。
- Not needed：新文件库、新运行器、新模型或运维政策、默认医学资产。

## 文件 SHA-256

| 文件 | SHA-256 |
| --- | --- |
| `backend/app/api/v1/library.py` | `44af7106e55d94d845be642ebd1c05326e48b446f959631e4358df9f07570731` |
| `backend/tests/unit/test_authoring_form_frontend.py` | `5b5a2c96edf1fe683dfc63eba7c4fc1e1845e03b70cecaad1edf9be7c64c8661` |
| `backend/tests/unit/test_authoring_form_upload.py` | `ba4f39ea606ca3248fb8275f321c1eb2928414607ea2565cdd36b3a004c729bb` |
| `frontend/package.json` | `a241cc8be038d474e62da20aee6d3b0cdd75d680690cc64fc3d1f5bf53ef2be8` |
| `frontend/src/lib/product-capability-registry.json` | `f32fb8a46ea5e02f89821e6d35433ba2b07c9e7a24024087c4e7200866d5a9e2` |
| `frontend/src/app/(admin)/skill-studio/create/page.tsx` | `dab8eff1ccd12435786d103bafcb6b5eac1ec6f38a3d23df1a358424f5f90e82` |
| `frontend/src/components/skill-studio/authoring-v3/AssetRoleDialog.tsx` | `937fff5489f5f3cd484bff40022020651566bd7b2287060e6c4656eca778f1e1` |
| `frontend/src/components/skill-studio/authoring-v3/ChecksReview.tsx` | `4e7360253eed859965516f23dae755f91fab7f39356c6700d0577b92bd8c4245` |
| `frontend/src/components/skill-studio/authoring-v3/DirectoryPreview.tsx` | `5a1dae126f4f35904b22c0a4b032713cff3a9184aec8d2e802d9413107c476af` |
| `frontend/src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx` | `80be446e9d709142f94ed1cf6f3c468cbc136a71973bb36e57064b3cfce97757` |
| `frontend/src/components/skill-studio/authoring-v3/FormPage.tsx` | `22fc71792d75985e322b78c3f1b5e06916a0fd9244db9490cc4001ae9f6000d2` |
| `frontend/src/components/skill-studio/authoring-v3/ResumeFormsDialog.tsx` | `7e91c9c368d6447cc67bbe7a8de21390ee6dfe3d0c2b0c1e3968a194eb709b66` |
| `frontend/src/components/skill-studio/authoring-v3/SectionFields.tsx` | `d3fc69f6929e079204d507bc9e12da61ee8fa24b02005412515ed89627b31327` |
| `frontend/src/components/skill-studio/authoring-v3/form-content.ts` | `2569540b0c38b8e5b2201bf17c003cefd3dd94bfa1e16d9e1cac4b32e42e8dd5` |
| `frontend/src/components/skill-studio/authoring-v3/use-authoring-form.ts` | `994c7d9003d6ec209bbe00b2d27fb111b0dbeaf335e92a4c58932c38d367cf93` |
| `scripts/acceptance/offline_manifest.json` | `c29a36f4bfd1aeadb6d0d1d529713764d95b1d8b98fcd01c89b98a51beb0f63c` |
