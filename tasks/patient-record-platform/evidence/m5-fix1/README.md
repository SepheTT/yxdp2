# M5 fix1 验证记录

- 根因：追加候选把已有确认中缺失的医院当作不相同；合并候选要求双方存在相同医院或来源。追加提交原先没有重新检查号码和冲突。
- 修复：共享命名空间判定；双方已填且不同则排除，医院缺失则保留号码匹配并返回 `hospital_unconfirmed`。追加候选与提交复用 `matching_encounters`；合并候选与事务复用 `match_identity`。
- 测试库：`postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test`，病历测试通过隔离 schema 运行。没有连接开发库。
- 后端指定模块：`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test PYTHONPATH=backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_patient_record*.py'`，332/332 通过；见 `backend-patient-records-final.log`。
- 前端：`npm run test:patient-records`，44/44 通过；见 `frontend-patient-records.log`。`npm run test:phase0-capabilities`，8/8 通过，路由检查通过；见 `frontend-phase0-capabilities.log`。`npx tsc --noEmit -p tsconfig.json` 退出码 0，输出为空；见 `frontend-tsc.log`。
- 初次完整后端运行有 2 项旧测试失败，原因是测试通过追加接口构造如今应被拒绝的不同号码/医院。已改为仅在隔离测试库构造历史记录，再次运行 332 项通过；见 `backend-patient-records.log` 与最终日志。
- `git diff --check` 通过。未运行浏览器验收。
