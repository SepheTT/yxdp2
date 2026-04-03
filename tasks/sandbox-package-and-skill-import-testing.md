# 沙箱包管理 + Skill 导入依赖检测 — 功能梳理与测试指南

## 一、新增功能概览

### 1. 沙箱环境管理页面（全新）
- **入口**：左侧导航 → 管理区 → 「沙箱环境」(`/sandbox-settings`)
- **能力**：
  - 查看/编辑 Python 和 npm 包列表
  - 触发 Docker 镜像重建（异步，带实时日志）
  - 查看构建历史
  - 回滚到之前的成功构建
  - 脏状态检测（desired ≠ active 时提示）

### 2. Skill 导入时依赖检测增强
- 导入外部 Skill（URL 或 GitHub 仓库）时，**兼容性扫描器会检查 `required-packages`**
- 如果 Skill 声明的依赖不在当前沙箱镜像中 → **弹出 warning toast**，引导去沙箱环境页添加
- 支持 `dist_name → import_name` 的映射扩展（如 `python-pptx` → `pptx`）

### 3. 构建工作流（后端）
- 新增 ARQ worker: `sandbox-build-worker`
- `docker-compose.yml` 新增 `sandbox-build-worker` 服务
- 构建日志持久化到 `storage/sandbox_builds/`

---

## 二、测试指南

### 前置条件

```bash
# 1. 确保基础设施运行
docker-compose up -d   # PostgreSQL, Redis, Qdrant

# 2. 启动后端
cd backend && source .venv/bin/activate
uvicorn app.main:app --reload

# 3. 启动前端
cd frontend && npm run dev

# 4. 启动构建 worker（关键！新增的）
cd backend && arq app.sandbox_build_worker.WorkerSettings
```

### 测试路径 A：沙箱环境管理页

| 步骤 | 操作 | 预期结果 |
|------|------|----------|
| 1 | 登录 admin，点击侧边栏「沙箱环境」 | 看到包列表页面，显示 Python/npm 两栏 |
| 2 | 首次进入 | 看到 bootstrap 提示（尚无 active 镜像） |
| 3 | 默认已填充种子包 | Python: defusedxml, duckdb, numpy, openpyxl, pandas, Pillow, python-docx, python-pptx；npm: pptxgenjs, docx |
| 4 | 添加一个 Python 包（如 `requests`） | 包出现在列表中，「保存」按钮亮起 |
| 5 | 点击「保存」 | toast 成功，dirty 标志出现（desired ≠ active） |
| 6 | 点击「重建镜像」 | 开始构建，状态轮询 3s 一次，日志可展开查看 |
| 7 | 等待构建完成 | 状态变为成功，dirty 标志消失 |
| 8 | 再次添加包 → 保存 → 重建 → 完成后点「回滚」 | 回滚到上一个成功构建，镜像 tag 切换 |
| 9 | 输入无效包名（如 `!!!bad`） | 保存时报验证错误 |

### 测试路径 B：Skill URL 导入 + 依赖检测

| 步骤 | 操作 | 预期结果 |
|------|------|----------|
| 1 | 去「技能管理」页面 | 看到「从 URL 导入」和「从仓库浏览」两个入口 |
| 2 | 在 URL 输入框粘贴一个 GitHub 目录 URL | 自动识别为 GitHub 导入路径 |
| 3 | 导入一个声明了 `required-packages` 的 Skill | 如果沙箱缺包 → 弹出 8 秒 warning toast："沙箱缺失依赖：xxx。请前往「沙箱环境」页面添加后重建镜像。" |
| 4 | 点击「从仓库浏览」 | 打开右侧抽屉，列出 GitHub 源的 Skill 列表 |
| 5 | 选择一个 Skill → 「预览」 | 弹出预览模态框：元数据、文件结构、兼容性扫描结果、运行时模式选择 |
| 6 | 兼容性扫描检查 | compatible / compatible_with_warnings / incompatible 状态正确显示 |
| 7 | 导入后去 Skill 详情 | runtime_mode、compatibility_status 正确记录 |

### 测试路径 C：端到端验证（导入 → 添加依赖 → 重建 → 执行）

```
1. 导入一个需要额外依赖的 Skill（如需要 scipy）
2. 看到 missing_dependencies warning
3. 去「沙箱环境」添加 scipy → 保存 → 重建
4. 重建成功后，回到 Skill 执行（Chat 中调用）
5. 验证 Skill 能正常执行（scipy 已可用）
```

### 测试路径 D：单元测试

```bash
# 运行沙箱相关测试
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_external_skill_import -v

# 如果有更多沙箱测试
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest discover -s backend/tests -p 'test_*sandbox*' -v
```

---

## 三、关键文件参考

| 组件 | 位置 |
|------|------|
| 沙箱管理页面 | `frontend/src/app/(admin)/sandbox-settings/page.tsx` |
| 侧边栏入口 | `frontend/src/components/layout/sidebar-data.ts` |
| 后端 API | `backend/app/api/v1/settings.py` (sandbox-packages 相关) |
| 构建服务 | `backend/app/services/sandbox_build_service.py` |
| 包元数据 | `backend/app/services/sandbox_package_metadata.py` |
| 兼容性扫描器 | `backend/app/services/compatibility_scanner.py` |
| GitHub 导入 | `backend/app/services/github_import_service.py` |
| 构建 Worker | `backend/app/sandbox_build_worker.py` |
| Dockerfile | `backend/Dockerfile.sandbox` |
| docker-compose | `docker-compose.yml` (sandbox-build-worker service) |

---

## 四、注意事项

1. **沙箱包管理只在 Docker 后端模式下可用**（nsjail 模式会禁用此功能）
2. **构建需要 Docker daemon**：worker 需要挂载 `/var/run/docker.sock`
3. **构建超时 1500 秒**（docker build），worker 级别 1800 秒
4. **一次只能有一个构建任务**（advisory lock 防并发）
5. **Dockerfile.sandbox 使用清华镜像**：构建时 pip/npm 都走国内源
6. 如果沙箱 worker 没启动，rebuild 请求会入队但不会被消费，前端会一直显示 "building"
