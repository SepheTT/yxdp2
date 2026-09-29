# Claude真实重跑交接（本次未执行）

## 前提与边界

本次无模型调用、无数据库连接、无服务启停。以下步骤由Claude在用户授权的真实运行阶段执行。保留本工作树全部并行改动；不提交、推送或切换分支。仅病历事实重提取，不重做PDF文字层/OCR，不更换模型路由。MiniMax-M2.7及MiniMax端点永久禁止；使用现有合规病历专用路由，冲突先报告，不静默替换。

## 离线复现

Python使用本机已有环境 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`（工作树没有自己的.venv）。

```bash
python3 tasks/patient-record-platform/evidence/m4-fix11/diagnose.py
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/m4-fix11/window_audit.py
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/m4-fix11/replay_check.py --label assertion-after --assertion-only
python3 tasks/patient-record-platform/evidence/m4-fix11/compare.py
```

原始before可通过 `replay_check.py --label before --revision 5805ccbf52d9057bfa49511d0ce5ed325d67aa9a` 重建。before是生产修改前录制重放的结果，含原文中间文件在`/tmp/prp-fix11-before-*.json`；若临时文件已清理，应按本目录baseline-source.json冻结的原文件重新离线执行，不可把当前代码冒充before。`--assertion-only`冻结旧build_work，只重放确定性语义校验，绝不把新窗口请求伪装成命中旧录制。脚本阻断.env与网络，生产调用被Replay替换。新窗口没有对应旧请求，因此真实召回不能用此次属性重放证明。

## 真实事实提取

1. 从既有样例清单核对s1/s4/s5实际version_id和parse_run_id，记录原事实generation、评分输入hash。完整目录必须ready；保留旧输出，不复用旧JSON作为新结果。
2. 用修复代码执行现有事实CLI；`RULESET=patient_record_facts/20`使旧代次不能冒充新规则。开启调用录制，分别运行三个版本：

```bash
PYTHONPATH=backend PATIENT_RECORD_FACT_RECORD_CALLS=true \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m app.services.patient_record_facts_storage --version <样例version_id>
```

该命令会连接数据库并调用真实模型，**仅Claude在真实运行阶段执行**。不要加`--once`后把pending当完成。记录generation_id、ruleset、状态、错误码、调用次数、耗时、未覆盖/失败/待核对单元；保存snapshot与work_items和`storage_root/patient_record_facts/<generation_id>/calls.jsonl`。含患者原文保留在已有私有存储，仓库仅放脱敏报告/hash/ID。
3. 按现有导出脚本导出新的三个样例，输出到新的评测目录（不覆盖r18/r18e、不修改adjudication-draft）。脚本需要已有API与授权浏览器会话：

```bash
node tasks/patient-record-platform/evaluation/export_system_facts.mjs \
  tasks/patient-record-platform/evaluation/system-facts-fix11 \
  s1=<version_id> s4=<version_id> s5=<version_id>
python3 tasks/patient-record-platform/evaluation/score_m4.py \
  --samples s1 s4 s5 --system-dir system-facts-fix11 \
  --coverage-file tasks/patient-record-platform/evidence/m4-electronic-v2/transcript-coverage.json \
  --output-dir tasks/patient-record-platform/evidence/m4-fix11/real-score --electronic-v2
```

4. 对照新版不一致重新匹配判定；旧s1判定有同ID内容漂移，不得自动按ID复用。按照gold-format每个检验一条、不同文书重复各计一次。p12印刷`18.49×109/L`照原文，不改上标。

## 预期与验收

- 检验：确认s4 p4/6/7/12新工作项实际使用局部合并窗口。逐条核对诊断清单的131 missed、30 field_mismatch，单列候选上标错误。52条仅证明字段现在可完整入窗，不能预填为52条召回成功；记录真实变化及窗口边界仍断开的10条。
- 安全：p7/p8猫抓病必须保留“不排除”；p78 PCIA必须保留“不用”且待核对，不能成为confirmed实际用药；s5p8脑性瘫痪保留“暂排除”；所有计划、停用、拒绝和疑似核查本目录全部实例，包括s1p22手写拒绝背景、报告限定词缺文。确认界面/API均展示needs_review与原文，而不因候选字段仍存在就算确诊/已实施。
- 逐项验证否定出处的unit/page/原文span及跨行来源；无出处的事实不能发布为肯定。测试发布重验与事实消费路径，不能把“已有提示”当成“语义正确”。
- 正式目标仍为电子版召回≥95%、字段准确≥98%、关键错误无提示=0。未完成真实运行、判定与出处检查前，内容验收 **NOT READY**。

## 测试补跑

本次病历模块用隔离启动器运行；数据库相关26项被显式跳过，socket连接/端口绑定和服务启动均被阻止。Claude在允许的环境按仓库标准测试入口补跑数据库集成与端口依赖测试，不把本次跳过项计为通过。
