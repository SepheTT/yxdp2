你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`）。M1.2 / M1.5 的后端已实现，但尚未提交，见 `backend/app/api/v1/patient_records.py`。Claude 审核后发现两个问题，请修复。

# 问题 1：病历文件没有从通用文件路径中隔离（严重）

病历上传的文件使用 `source_channel='patient_record_upload'`。现有代码在若干通用路径上只排除了 `external_facade`，没有排除病历渠道：

- `backend/app/services/upload_service.py:390`：通用去重查找。**同一用户先在病历中心上传一份 PDF，再通过资料库或聊天上传同一份 PDF 时，会复用病历文件**，导致资料库与病历混用同一个文件。
- `backend/app/services/review_service.py:1573`
- `backend/app/services/general_task_service.py:1124`、`:5420`
- `backend/app/services/file_binding_service.py:47`、`:101`
- `backend/app/services/general_authoring_service.py:160`
- `backend/app/api/v1/skill_studio.py:1259`

要求：
- 在上述每一处（以及你用 grep 找到的其他同类"通用文件路径排除 external_facade"的地方）同时排除 `patient_record_upload`。
- 更好的做法是：定义一个共享常量，例如"私有来源渠道集合"，替代各处重复的字面量。但**只改这些排除条件**，不要改变其他行为。
- 阶段 1 中，病历文件只能通过病历中心的接口访问。它进入 skill / chat 的正式通道属于阶段 3，本次不做。
- 病历上传本身调用 `save_uploaded_files(..., source_channel=SOURCE_CHANNEL)`，去重只在同渠道内生效；保持病历"每次明确上传都是新版本"的语义不变（`skip_dedup=False` 时不做去重，请确认这一点）。

# 问题 2：病历上传大小上限

通用上限为 `MAX_FILE_SIZE_BYTES = 100MB`（`backend/app/services/upload_service.py:41`）。一份 119 页的扫描病历就有 92.5MB，几百页的扫描件一定会超过这个上限。

要求：
- 为病历上传单独设置上限，做成配置项，默认 1GB（在 `backend/app/core/config.py` 中按现有写法新增配置项）。
- **不改变**其他上传的上限。
- 仍然保持流式处理和明确的超限报错。

# 测试（先写测试）

- 同一用户先在病历中心上传，再走资料库 / 通用上传路径上传同一份 PDF：两者的 `file_id` 不同，并且资料库列表中不出现病历文件。
- file binding、general task 的文件解析路径拒绝病历文件，每类至少一个代表性测试。
- 病历上传允许超过 100MB（可以用测试中调小的配置值来验证上限来自病历专属配置）；通用上传的上限保持不变。

运行环境与之前相同：

    cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
    export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
    export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
    export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
    /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest <模块> -v

完成后跑全量测试，并与 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt` 比对。不允许新增失败；沙箱中与 `ps` 相关的已知失败要注明。

# 纪律

不要 commit、push 或切换分支；不连接应用库；只改必需的文件；每个判断附 `路径:行号`；证据放到 `tasks/patient-record-platform/evidence/m1.2-fix1/`。

# 最终回复

中文，写明：改动文件、每处排除条件的位置、测试结果统计、全量比对结果、未核实事项。
