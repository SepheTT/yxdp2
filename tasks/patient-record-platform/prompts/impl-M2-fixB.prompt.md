你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`）。请修复 Claude 在 M2 浏览器验收中发现的后端问题：`tasks/patient-record-platform/evidence/m1-browser/FINDINGS.md` 中"M2 浏览器验收发现"一节的 **R1 至 R4**。

**只改后端。** 另一个任务正在同时修改 `frontend/`，不要碰前端文件。

# 必读

- `FINDINGS.md` 中 M2 的部分，以及同目录下的 `p40-bbox-check.png`、`p58-bbox-check.png`、`63-p40-highlight.txt`
- `backend/app/services/patient_record_pages.py`（M2-A）
- `backend/app/services/patient_record_processing.py`（M2-B 的 `content_units`）
- `backend/app/api/v1/patient_records.py`（页面内容接口）

# 要求

- **存储保持无损**：`document_content_units` 仍然保存全部内容，包括未被选用的文字层，用于审计和回放。
- **R1 / R2：阅读视图。** 页面内容接口默认返回"阅读视图"：
  - 只包含该页所选来源（`selected_source`）的块，按阅读顺序排列；
  - 表格只出现一次，以带结构的那份为准，并关联到它原来的块 / 单元；
  - 未被选用来源的内容（例如扫描页上的水印文字层）放进单独的分组 `other_text`，并附说明，例如"页面上的其他文字（可能是水印或页眉）"；
  - 通过参数（例如 `?view=all`）仍然可以取回全部内容单元。

  阅读视图既可以在写入时生成，也可以在读取时生成，选哪种要说明理由；但对 M2-B 已经保存的历史数据也必须有效（在读取时计算即可满足）。
- **R3**："结构来自 OCR、数值尚未对齐"这一限制只能出现在**电子页**（文字层是权威来源、OCR 只提供结构）。扫描页的表格只有在确实存在结构问题时才标记。
- **R4**：OCR 坐标在页面范围内、且页号映射正常时，标记为可以精确框选；只有越界、页号映射异常，或坐标无法换算时，才降级为"仅定位到页"。已经存储的历史数据在读取时也要按新规则判断。给出判断依据：Claude 已经把真实 OCR 坐标画在原页上核对过（正立页和内容横向扫描的页都能对上）。
- 不要改变页面质量分级（M2-A-fix1 已经定稿），也不要改变 M2-B 的编排逻辑。

# 测试（先写测试）

- 用 M2-A / M2-B 的回放夹具：
  - 样例 3 第 40 页的阅读视图中，前几个块是标题和医嘱内容，不是水印碎片；水印文字进入 `other_text`；
  - 表格只出现一次；
  - 扫描页的表格没有"数值尚未对齐"的限制，电子页（样例 1 第 28 页）有；
  - OCR 坐标在页面范围内时可以框选，越界时不可以；
  - `view=all` 仍然返回全部内容单元。
- 跑全量测试，与 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt` 比对，不允许新增失败（已知情况：沙箱中 `ps` 相关的 5 条失败；`test_medication_order_safety_readiness_scripts` 偶发失败）。
- 运行环境：

      cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
      export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
      export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
      export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
      /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest <模块> -v

# 纪律

不要 commit、push 或切换分支；不连接应用库或 `pharmacy_review_prp_dev`；不发送真实 OCR 请求；证据放到 `tasks/patient-record-platform/evidence/m2-fixB/`。

# 最终回复

中文，写明：阅读视图的字段结构（给前端使用）、每一项的修复方式、测试统计与全量比对结果。
