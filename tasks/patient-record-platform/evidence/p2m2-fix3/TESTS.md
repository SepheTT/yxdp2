# fix3 测试与执行边界

- 先写测试：`red-tests.txt`，14项，2通过、2失败、10错误；失败直接覆盖整表核验超限、组织不能过滤题外项及缺失的文书调度/去重接口。生产代码修改之前运行。
- 分片/另见补充红测：`split-red.txt`。
- 最终定向回归：`targeted-final.txt`，**85项通过，0失败/错误**；覆盖p2m2、fix1、fix2、fix3，其中fix3新增22项。
- 最终病历模块：`patient-module-final.txt`，**522项，411通过、111跳过，0失败/错误**，耗时116.156秒。定向测试包含在模块回归中，不相加。
- 111项跳过均为数据库集成用例，不是通过。Claude需在允许数据库的环境执行。此次没有端口绑定失败，也没有启停服务。
- 网络socket connect/connect_ex与psycopg连接方法均由离线runner拦截；禁用自动测试DB启动；YXDP2_TEST_MODE避免加载.env。所有录制工具仅注入既有JSON响应。
- 未调用真实模型；不得把测试中的mock判定或排队复算当成临床答案通过。
- 真实片段见 `backend/tests/fixtures/patient_record_qa/fix3.json`：Q09限定语、Q18排除尾句与p14出院诊断续行、Q14拟行及16:46/17:30、Q03两条08:35医嘱。个人标识未加入此fixture。门禁同时有改字、未返回、肯定升级、缺失判断等负例。
- 跨物理位置/医嘱行不合并的原有回归保持通过；仅调整fix1关于旧静态输入配额总和的断言（现为动态总账）和一个关键词排序测试的目录IO隔离，未放宽出处或语义断言。
- `git diff --check`通过。原有frontend/tsconfig.json与用户日志未修改/清理/提交。

运行命令（仓库根目录）：

```sh
YXDP2_TEST_MODE=1 PYTHONPATH=backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/p2m2-fix3/run_offline_tests.py test_patient_record_p2m2_fix3 test_patient_record_p2m2_fix2 test_patient_record_p2m2_fix1 test_patient_record_p2m2
YXDP2_TEST_MODE=1 PYTHONPATH=backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/p2m2-fix3/run_offline_tests.py --patient-module
```

录制复现：同一前缀环境/解释器运行 `verify_baseline.py` 可用冻结旧输入验证六份基线；`replay_checkpoints.py` 重放旧语义判定并演算新核验排队；`project_extraction.py`演算已录制原文的抽取顺序。后两者不会补造缺失的模型输出或新邻接原文。`inspect_recordings.py`是修改前取证脚本，其生成的完整检查点保存在授权的私有录制目录，仓库仅保留脱敏诊断和范围摘要。
