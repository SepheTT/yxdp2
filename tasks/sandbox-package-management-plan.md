# Plan v3: 沙箱包统一管理 + 动态安装 + 前端管理

> 基于前两轮评审修订，收口剩余阻断项，目标是让实现阶段不再需要自行补关键决策。

## Context

沙箱包列表当前分散在多个位置，长期存在漂移：

- LLM 指令声称有包，但实际运行时没有
- Skill 依赖缺失只能在运行时报错
- 新增包需要手工同步多处，容易遗漏

本期目标：

1. 为 Docker 沙箱建立单一配置源和单一运行时真相源
2. 在 Skill 导入和预览阶段提前识别缺失依赖
3. 提供后台管理页，支持维护包列表、触发构建、查看历史和回滚

---

## 0. 作用域与边界

### 本期只覆盖 Docker backend

本方案仅在 `SANDBOX_BACKEND=docker` 时启用“受管沙箱包管理”。

`nsjail` 不在本期范围内，原因是它需要独立解决：

- rootfs 导出
- artifact 分发
- 激活切换
- 回滚
- 多机同步

因此：

- `GET /settings/sandbox-packages` 在非 Docker backend 下返回 `management_enabled=false`
- `PATCH /settings/sandbox-packages`
- `POST /settings/sandbox-packages/rebuild`
- `POST /settings/sandbox-packages/rollback`

以上 3 个变更型端点在非 Docker backend 下统一返回 `409 sandbox_backend_unsupported`

### 本期不保留 repo 内静态 requirements 文件

不再在 repo 中维护 `sandbox-requirements.txt` / `sandbox-npm-packages.txt`。

- `desired packages` 存 DB
- 构建时临时生成 requirements 文件
- repo 中不再存在“第三套来源”

### 本期的“回滚”定义为镜像回切，不是重新构建

回滚操作的定义固定为：

- 选择一条历史成功构建
- 将其不可变镜像 tag `skill-runtime:build-{build_id}` 重新打为 `skill-runtime:latest`
- 更新 `active_manifest`

这不是“按旧 manifest 重新 build”。

---

## 1. 数据模型

### 1.1 `system_settings` 中保留的 key

| key | 类型 | 说明 |
|-----|------|------|
| `sandbox_desired_packages` | `{python: [...], npm: [...], manifest_hash: "sha256:..."}` | 管理员当前维护的期望包列表 |
| `sandbox_active_manifest` | `{python: [...], npm: [...], manifest_hash: "sha256:...", image_tag: "...", image_digest: "...", activated_at: "...", build_id: "..."}` | 当前真实生效的运行时镜像对应包列表 |

### 1.2 新增表 `sandbox_build_jobs`

不把每次构建快照塞进 `system_settings` 的 JSON 里，改为单独建表，持久化每次 build / rollback。

建议字段：

| 字段 | 类型 | 说明 |
|------|------|------|
| `build_id` | string PK | 构建记录 ID |
| `job_id` | string unique | ARQ job id，固定等于 `build_id` |
| `action_type` | string | `build` / `rollback` |
| `status` | string | `queued` / `building` / `ready` / `failed` |
| `snapshot_python_json` | text | 本次构建使用的 Python 包快照 |
| `snapshot_npm_json` | text | 本次构建使用的 npm 包快照 |
| `snapshot_manifest_hash` | string | 快照 hash |
| `image_tag` | string | 例如 `skill-runtime:build-{build_id}` |
| `image_digest` | string nullable | 成功构建后的镜像 digest |
| `log_path` | string nullable | 完整构建日志文件路径 |
| `log_tail` | text nullable | 最后 4000 字符日志 |
| `error_text` | text nullable | 失败原因 |
| `requested_by` | string | 操作人 |
| `created_at` | string | 创建时间 |
| `started_at` | string nullable | 开始构建时间 |
| `finished_at` | string nullable | 完成时间 |

### 1.3 派生状态

```python
packages_dirty = desired.manifest_hash != active.manifest_hash
```

如果 `active_manifest` 为空，则：

```python
bootstrap_required = True
packages_dirty = True
```

### 1.4 状态消费原则

| 消费方 | 读取 | 原因 |
|--------|------|------|
| LLM 指令 | `active_manifest` | 必须只反映真实运行时 |
| Skill 导入缺依赖判断 | `active_manifest` | 必须只反映真实运行时 |
| 前端管理页 | `desired + active + latest build jobs` | 需要显示完整状态 |

关键原则：

- `desired` 表示“想要什么”
- `active` 表示“现在真的是什么”
- 二者永不混用

---

## 2. 首次上线与迁移策略

### 2.1 不自动回填 `active_manifest`

上线 v3 后，不根据当前 Dockerfile 或硬编码默认值自动填充 `active_manifest`。

原因：

- 当前真实镜像状态不一定和代码仓库一致
- 自动回填容易制造“系统说已激活，实际未验证”的假象

### 2.2 Bootstrap 阶段行为

首次上线后、第一次成功受管构建前：

- `active_manifest = null`
- `bootstrap_required = true`
- 设置页明确提示“尚未接管当前运行时，请先执行一次重建”
- LLM 指令仍使用现有静态 fallback 列表
- 导入依赖判断也使用静态 fallback 列表，且在页面上明确标注“当前为 bootstrap 阶段，结果基于默认清单”

第一次成功构建后：

- 写入 `active_manifest`
- `bootstrap_required = false`
- 后续 LLM 与导入判断全部切到 `active_manifest`

---

## 3. 包标识规范

### 3.1 Python 包

- 使用 PyPI distribution name
- 允许的输入格式：
  - `package`
  - `package==1.2.3`
  - `package>=1.0`
- 比较时只比较“规范化后的 distribution 名”，版本约束单独保留用于构建文本

规范化函数：

```python
normalize_python_name(name) = name.lower().replace("-", "_").replace(".", "_")
```

### 3.2 npm 包

- 使用 npm package name
- 允许 scope：`@scope/pkg`
- 允许版本：
  - `package`
  - `package@1.2.3`

比较规则：

- scope 保留
- 包名按小写比较

### 3.3 distribution -> import 映射

新增共享模块维护静态映射表：

```python
_DIST_TO_IMPORT = {
    "python-pptx": "pptx",
    "python-docx": "docx",
    "pillow": "PIL",
    "python-dateutil": "dateutil",
    "pyyaml": "yaml",
    "scikit-learn": "sklearn",
}
```

默认规则：

```python
dist_to_import_name(name) = normalize_python_name(name)
```

### 3.4 共享 helper

新增文件：

- `backend/app/services/sandbox_package_metadata.py`

负责：

- `parse_required_packages(frontmatter)`
- `normalize_python_requirement(spec)`
- `normalize_npm_requirement(spec)`
- `dist_to_import_name(dist)`
- `build_manifest_hash(python_packages, npm_packages)`

所有入口统一走这个模块，不允许重复实现解析逻辑。

---

## 4. 安全策略与兼容性策略分离

### 4.1 原则

`ALLOWED_PACKAGES` 是安全边界，不等于“镜像里装了哪些包”。

因此扫描策略按 runtime mode 分层：

| runtime_mode | 允许导入集合 |
|--------------|--------------|
| `default` | `ALLOWED_PACKAGES` |
| `deep_agent` | `ALLOWED_PACKAGES ∪ active_import_names` |

这里的 `active_import_names` 由 `active_manifest.python` 经过 `dist_to_import_name()` 计算而来。

### 4.2 不破坏 `compatibility_scanner` 的纯函数边界

当前 [compatibility_scanner.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/compatibility_scanner.py) 文件头明确声明它是 pure-function module。

因此不允许在 scanner 内部：

- 读 DB
- 读缓存
- import `sandbox_build_service`
- 依赖运行时容器状态

改造方式固定为：

```python
def scan_bundle(
    skill_md_content,
    tree_entries,
    *,
    script_contents=None,
    required_packages=None,
    extra_allowed_imports=frozenset(),
    active_python_packages=frozenset(),
    active_npm_packages=frozenset(),
):
    ...
```

`github_import_service` 和其它调用方负责把这些集合传进去。

### 4.3 缺依赖判断

缺依赖判断规则：

- `required_dependencies` 只记录 frontmatter 显式声明的依赖
- `missing_dependencies` 只和 `active_manifest` 对比
- `missing_dependencies` 只降级到 `compatible_with_warnings`
- 不把“缺依赖”直接判成 `incompatible`

---

## 5. 构建执行模型

### 5.1 独立 ARQ 队列和独立 worker

不复用现有 `app.worker.WorkerSettings`，原因：

- 当前 `worker` 服务基于 `Dockerfile.worker`
- 当前 `worker` 服务没有挂 `docker.sock`
- 当前 `worker` 的 `job_timeout=600`，不适合长时间构建任务

新增专用 worker：

- 文件：`backend/app/sandbox_build_worker.py`
- 启动命令：`python -m arq app.sandbox_build_worker.SandboxBuildWorkerSettings`
- 队列名：`sandbox_build`
- `max_jobs = 1`
- `job_timeout = 1800`
- `retry_jobs = False`

### 5.2 docker-compose 改动

新增服务 `sandbox-build-worker`：

- build 使用 `backend/Dockerfile`
- 挂载：
  - `./storage:/data/storage`
  - `/var/run/docker.sock:/var/run/docker.sock:ro`
- command:

```yaml
["python", "-m", "arq", "app.sandbox_build_worker.SandboxBuildWorkerSettings"]
```

### 5.3 构建任务执行方式

worker 的异步入口只负责调度，不直接在事件循环里跑 `subprocess.run()`。

固定模式：

```python
loop = asyncio.get_event_loop()
await loop.run_in_executor(None, partial(_build_sync, build_id))
```

避免阻塞 ARQ 事件循环。

### 5.4 构建流程

`POST /settings/sandbox-packages/rebuild`：

1. 校验 backend 必须是 docker
2. 获取 PostgreSQL advisory lock
3. 若存在 `queued/building` job，则返回 `409 build_in_progress`
4. 读取 `desired_packages`
5. 创建一条 `sandbox_build_jobs` 记录，完整保存 package 快照
6. commit
7. 使用 `_job_id=build_id` 入队到 `sandbox_build`

worker `_build_sync(build_id)`：

1. 读取该 build job 的 package 快照
2. 更新状态 `building`
3. 创建临时构建目录
4. 复制 `backend/Dockerfile.sandbox`
5. 生成 `sandbox-requirements.txt`
6. 生成 `sandbox-npm-packages.txt`
7. 执行：

```bash
docker build \
  -f Dockerfile.sandbox \
  -t skill-runtime:build-{build_id} \
  -t skill-runtime:latest \
  .
```

8. 读取镜像 digest
9. 成功后更新：
   - build job `status=ready`
   - `sandbox_active_manifest`
10. 失败后更新：
   - build job `status=failed`
   - `error_text`
   - `log_tail`

只有在 `latest` tag 成功切换后，才允许更新 `active_manifest`。

### 5.5 subprocess timeout

`_build_sync` 中的 `subprocess.run(["docker", "build", ...])` 必须设置自身 timeout：

```python
subprocess.run(cmd, capture_output=True, timeout=1500)  # 低于 ARQ job_timeout=1800
```

原因：如果 ARQ 先超时杀掉 worker 进程，`docker build` 子进程可能成为孤儿进程继续运行。设置 subprocess timeout 确保 docker build 在 ARQ 超时前自行终止。

### 5.6 日志

- 完整日志写入：`storage/sandbox_builds/{build_id}.log`
- DB 只存 `log_tail`
- API 可按 `build_id` 读取完整日志

### 5.7 恢复逻辑

恢复逻辑基于 `sandbox_build_jobs`：

- 若 `status=building`
- 且对应 ARQ `job_id` 不存在
- 则标记为 `failed`，错误为 `worker lost`
- 仅对 `action_type=build` 记录做此检查（`rollback` 记录不经 ARQ，跳过）

恢复入口固定为：

- `sandbox-build-worker` 启动时执行一次修复
- API `GET /settings/sandbox-packages` 时不做隐式修复，只展示当前状态

### 5.8 并发控制

不能只靠“先查状态再写状态”。

固定策略：

- 在 `POST /rebuild` 和 `POST /rollback` 中使用 PostgreSQL advisory lock
- lock 范围内检查并创建 job
- 出锁后再 enqueue

这样才能避免多实例下双 build。

---

## 6. Dockerfile 模板化

修改文件：

- `backend/Dockerfile.sandbox`

方案保持：

```dockerfile
COPY sandbox-requirements.txt /tmp/sandbox-requirements.txt
RUN pip install --no-cache-dir \
    -i https://pypi.tuna.tsinghua.edu.cn/simple \
    --trusted-host pypi.tuna.tsinghua.edu.cn \
    -r /tmp/sandbox-requirements.txt \
    && rm /tmp/sandbox-requirements.txt

COPY sandbox-npm-packages.txt /tmp/sandbox-npm-packages.txt
RUN xargs npm install -g < /tmp/sandbox-npm-packages.txt \
    && rm /tmp/sandbox-npm-packages.txt
```

同时更新：

- `infra/skill-runtime/Dockerfile`

仅保留 deprecated 注释，指向 `backend/Dockerfile.sandbox`。

---

## 7. Skill 依赖声明与导入校验

### 7.1 Frontmatter 格式

标准格式：

```yaml
required-packages:
  python: [python-pptx, Pillow]
  npm: [pptxgenjs]
```

简写格式：

```yaml
required-packages: [python-pptx, Pillow]
```

简写默认只表示 Python 依赖。

### 7.2 统一解析入口

使用 `sandbox_package_metadata.parse_required_packages(frontmatter)`。

需要改两个入口：

- `backend/app/skills_runtime/skillmd_parser.py`
- `backend/app/services/github_import_service.py`

### 7.3 `scan_bundle()` 调用方式

`github_import_service` 调用 scanner 时，显式传入：

- `required_packages`
- `extra_allowed_imports`
- `active_python_packages`
- `active_npm_packages`

而不是让 scanner 自己去查。

### 7.4 前端展示

缺依赖提示展示两处：

1. 预览弹窗
2. 导入成功后的 toast

因此需要同步扩展：

- `backend/app/schemas/github_import.py`
- `frontend/src/lib/api.ts`

新增字段：

- `required_dependencies?: string[]`
- `missing_dependencies?: string[]`

---

## 8. LLM 指令对齐

修改文件：

- `backend/app/services/general_agent_runtime_service.py`

行为规则：

- Docker backend 且 `active_manifest` 已存在：读 `active_manifest`
- Docker backend 且 `bootstrap_required=true`：使用静态 fallback
- 非 Docker backend：保持现有静态行为，不接入受管包状态

包列表展示规则：

- 最多展示前 20 个
- 超过时显示“等 N 个包”

---

## 9. 管理 API

修改文件：

- `backend/app/api/v1/settings.py`

### 9.1 端点

| 端点 | 方法 | 说明 |
|------|------|------|
| `/settings/sandbox-packages` | GET | 查询 desired / active / jobs / backend 能力 |
| `/settings/sandbox-packages` | PATCH | 更新 desired 包列表 |
| `/settings/sandbox-packages/rebuild` | POST | 创建新的 build job |
| `/settings/sandbox-packages/rollback` | POST | 回滚到历史成功 build |
| `/settings/sandbox-packages/builds/{build_id}/log` | GET | 查询构建日志 |

### 9.2 返回结构

所有成功响应继续走 `ok()`.

`GET /settings/sandbox-packages` 返回：

```python
{
    "management_enabled": bool,
    "backend": "docker" | "nsjail",
    "reason": str | None,
    "bootstrap_required": bool,
    "desired": {...},
    "active": {...} | None,
    "packages_dirty": bool,
    "current_job": {...} | None,
    "build_history": [...],
}
```

### 9.3 失败结构

统一使用 `fail(message, code, data)`，不要混裸 JSON。

固定错误码：

- `sandbox_backend_unsupported`
- `bootstrap_required`
- `build_in_progress`
- `invalid_package_name`
- `build_not_found`
- `build_image_missing`

---

## 10. 前端管理页

新建文件：

- `frontend/src/app/(admin)/sandbox-settings/page.tsx`

导航修改文件：

- `frontend/src/components/layout/sidebar-data.ts`

### 页面行为

- 页面加载先调用 `GET /settings/sandbox-packages`
- `management_enabled=false` 时显示只读提示，不展示编辑按钮
- `bootstrap_required=true` 时显示“首次接管”提示
- 编辑包列表只改本地状态
- 点击“保存修改”调用 PATCH
- 点击“重建镜像”调用 POST rebuild
- 点击“回滚”调用 POST rollback
- 构建日志按需加载

### 历史展示

历史来自 `sandbox_build_jobs` 最近 10 条成功/失败记录，不再额外维护 `sandbox_build_history` 的 JSON key。

---

## 11. 回滚设计

### 11.1 历史保留

每次成功构建都保留不可变 tag：

```text
skill-runtime:build-{build_id}
```

### 11.2 回滚前置条件

仅允许回滚到：

- `status=ready`
- 且本地镜像 tag 仍存在

若镜像已被清理，则返回：

- `409 build_image_missing`

### 11.3 回滚流程

1. 读取目标 build job
2. 校验镜像 tag 存在
3. `docker tag skill-runtime:build-{build_id} skill-runtime:latest`
4. 更新 `sandbox_active_manifest`
5. 记录一条新的 `sandbox_build_jobs`，`action_type=rollback`

这使”回滚”是可验证、可复现的镜像切换，而不是重新 build。

### 11.4 回滚记录与 `sandbox_build_jobs` 的语义

回滚是同步 API 操作（docker tag 秒级完成），不经 ARQ 队列。因此 rollback 记录：

- `job_id` = `build_id`（无对应 ARQ job，仅作记录 ID）
- `status` 直接写 `ready`（不经 queued → building 流转）
- `started_at` = `finished_at`（同一时刻）
- 恢复逻辑中不检查 rollback 记录的 ARQ job 存活状态（`action_type=rollback` 跳过）

---

## 12. 关键文件清单

| 文件 | 操作 | 说明 |
|------|------|------|
| `backend/app/services/sandbox_package_metadata.py` | 新建 | 包解析、normalize、manifest hash、dist->import |
| `backend/app/services/sandbox_build_service.py` | 新建 | desired/active 读写、job 创建、查询工具 |
| `backend/app/sandbox_build_worker.py` | 新建 | 独立 ARQ build worker |
| `backend/app/core/database_pg.py` | 修改 | 新增 `sandbox_build_jobs` 表和种子 |
| `backend/app/services/system_settings_service.py` | 修改 | 增加 sandbox desired/active 操作 |
| `backend/app/api/v1/settings.py` | 修改 | 增加 sandbox 管理 API |
| `backend/app/services/compatibility_scanner.py` | 修改 | 保持纯函数，新增参数 |
| `backend/app/skills_runtime/skillmd_parser.py` | 修改 | 解析 `required-packages` |
| `backend/app/services/github_import_service.py` | 修改 | 传入 required/missing 依赖与 extra allowed |
| `backend/app/schemas/github_import.py` | 修改 | preview/import 结果扩展字段 |
| `backend/app/services/general_agent_runtime_service.py` | 修改 | 读取 active_manifest / bootstrap fallback |
| `backend/Dockerfile.sandbox` | 修改 | 模板化 requirements 安装 |
| `infra/skill-runtime/Dockerfile` | 修改 | deprecated 注释 |
| `frontend/src/app/(admin)/sandbox-settings/page.tsx` | 新建 | 管理页面 |
| `frontend/src/lib/api.ts` | 修改 | sandbox API + import schema 扩展 |
| `frontend/src/components/layout/sidebar-data.ts` | 修改 | 管理入口 |
| `docker-compose.yml` | 修改 | 新增 `sandbox-build-worker` 服务 |

---

## 13. Verification

1. **Bootstrap 状态**：首次上线后 `active=null`、`bootstrap_required=true`
2. **首次接管**：保存 desired -> rebuild -> `active_manifest` 首次写入
3. **三态一致性**：desired 变化后 dirty=true；构建成功后 dirty=false
4. **构建中再次 PATCH**：当前 build 继续使用旧快照；完成后 dirty 仍为 true
5. **并发构建**：多请求同时触发 rebuild，只允许一个成功创建 job
6. **Worker 恢复**：worker 异常退出后，孤儿 building job 被标记 failed
7. **LLM 指令**：Docker backend 下，构建完成后提示包列表来自 active_manifest
8. **默认模式安全边界**：`default` runtime 下 `import pptx` 仍判不兼容
9. **deep_agent 扩展允许列表**：`deep_agent` 且 active 含 `python-pptx` 时 `import pptx` 通过
10. **缺依赖提示**：preview 和 import toast 都显示 `missing_dependencies`
11. **回滚**：回滚后 `skill-runtime:latest` 指向历史 build tag，`active_manifest.build_id` 更新
12. **非 Docker backend**：管理 API 返回 unsupported，不允许修改
13. **现有测试**：`python3 -m unittest discover -s backend/tests -p 'test_*.py'` 无新增失败

---

## 14. 与已有 bugfix 的协调

在 v3 方案设计前，已对以下 3 个文件做了紧急修复（独立 bugfix，解决 chat 中 skill 执行报错）：

| 文件 | 改动 | 与 v3 关系 |
|------|------|-----------|
| `backend/app/api/v1/chat.py` | 系统提示词加固（禁止幻觉工具）+ 未知工具错误返回可用工具列表 | **无关，保留** |
| `backend/Dockerfile.sandbox` | 硬编码添加 duckdb/pandas/numpy/python-pptx | **v3 Phase 4 会替换为模板化**，届时此改动被覆盖 |
| `backend/app/services/general_agent_runtime_service.py` | 硬编码对齐包列表字符串 + node_pkg_line | **v3 Phase 8 会替换为动态读取**，届时此改动被覆盖 |

建议：v3 实施前先将这 3 个 bugfix 作为独立 commit 提交。v3 实施时 Dockerfile 和 runtime service 的改动会自然覆盖前两者，chat.py 的改动保持不变。

---

## 15. 实施顺序

1. 新增 `sandbox_build_jobs` 表和 `sandbox_package_metadata.py`
2. 完成 `desired/active` 读写与 bootstrap 语义
3. 完成 `compatibility_scanner` 纯函数式改造
4. 新增独立 build worker 与 `docker-compose` 改造
5. 完成 build / rollback 服务逻辑
6. 接入 settings API
7. 接入 GitHub import / preview 依赖提示
8. 接入 LLM 指令读取 active_manifest
9. 完成前端管理页与侧边栏入口
10. 补全测试与迁移文案
