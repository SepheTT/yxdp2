# 病历质控new Skill 恢复指南

## 备份内容

```
bundle/                    # Skill 完整 bundle（SKILL.md + scripts + checklists）
kb-references/             # 绑定的 KB 参考文档
  病历内涵质控规则.md       # 100 条质控规则
  病历内涵质控规则.xlsx     # 原始 Excel
  卫健委2025病历质控规范.md # 卫健委规范
```

## 恢复步骤

### 1. 恢复 Bundle 文件

```bash
cp -r bundle/ storage/skill-templates/bingli-zhikong-new/
```

### 2. 通过 API 导入 Skill

启动后端后，用 SKILL.md 导入：

```bash
curl -X POST http://localhost:8000/api/v1/skills/import \
  -F "file=@bundle/SKILL.md" \
  -H "Authorization: Bearer <token>"
```

或者在 Web UI 的 Skill 管理页面点「导入」上传 `bundle/SKILL.md`。

导入后需要在 Skill 详情页确认/修改以下配置：
- **runtime_mode**: `deep_agent`
- **execution_protocol**: `tool_runtime_v1`
- **agent_policy**: `{"max_steps": 50, "allow_code_execution": true, "sandbox_image": "skill-runtime:latest"}`
- **bundle_root_path**: `storage/skill-templates/bingli-zhikong-new`

然后点「发布」。

### 3. 上传 KB 参考文档

在 Web UI 的知识库页面上传以下文档：
- `kb-references/病历内涵质控规则.md`
- `kb-references/卫健委2025病历质控规范.md`

等待索引完成后，进入 Skill 设置页面绑定这两个 KB 文档。

### 4. 重建向量索引

如果 KB 上传后 index_status 未自动变为 indexed，手动触发：

```bash
curl -X POST http://localhost:8000/api/v1/kb/documents/<doc_id>/reindex \
  -H "Authorization: Bearer <token>"
```

### 5. 验证

```bash
# 确认 Skill 存在且已发布
curl http://localhost:8000/api/v1/skills/ | python3 -m json.tool | grep bingli-zhikong

# 在 Chat 中上传一份病历 PDF 测试
```

## 注意事项

- 确保 `skill-runtime:latest` Docker 镜像已构建
- 确保 `SANDBOX_HOST_STORAGE_ROOT` 已在 `backend/.env` 中正确设置
- KB worker 需运行中（`arq app.kb_worker.KBWorkerSettings`）才能完成文档索引
