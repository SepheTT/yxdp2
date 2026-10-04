# S5 完整后端套件与 origin/main 比较

S5 定向145项、前端TypeScript和Vitest14项通过。完整套件仍有基线失败，本次不得表述为全套通过。

| 代码 | tests | failures | errors | skipped | 秒 |
|---|---:|---:|---:|---:|---:|
| S5最终未提交工作 | 11651 | 91 | 272 | 66 | 320.496 |
| origin/main | 11576 | 90 | 272 | 66 | 314.399 |

分支HEAD `316f4313aac804db9c1abb922a5d2a09577c5456`；main基线 `5606f95d14dc455b3a7aab83ae79200d49611406`。从各自 `backend/` 执行：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPYCACHEPREFIX=/private/tmp/ppi-s5-pycache \
<同一backend/.venv/bin/python> -m unittest discover -s tests -p 'test_*.py' -v
```

独立main Git副本 `/private/tmp/ppi-s5-origin-main`，没有切换用户worktree；两套完整运行顺序执行。测试bootstrap隔离storage/Redis、关闭真实模型网络，PG fixture使用测试库/随机schema。

分支多1个旧测试偶发误判：
`unit.test_medication_order_safety_readiness_scripts.PharmacyReadinessScriptTests.test_pilot_candidate_smoke_cli_writes_sanitized_artifact`。
它禁止整份JSON出现 `68`，本轮 `generated_at=2026-10-04T13:34:29.685358+00:00` 含该字符串。两边测试及被测脚本SHA256相同；原样单项复跑通过；只在测试进程固定时间戳时，两边含68都失败、不含68都通过。未修改这个测试、脚本或时间戳生产实现。

共同失败362个事件；分支额外1个上述事件；main独有失败0；共同失败原因差异0。对比规范化checkout路径、UUID、对象地址，源码缺失断言保留缺失目标及错误类型、省略其附带完整源码，避免把S1–S4 schema增量当另一个失败原因。

用例净增75（S5新增15；此前S1–S4及两条分支已有差异一起计入，不能把净增75全部归S5）。新增/缺少的完整用例名和失败事件保留于 [JSON](ppi-S5-fullsuite-comparison.json)。

证据日志：

- `/private/tmp/ppi-s5-branch-suite-final3.log`
- `/private/tmp/ppi-s5-main-suite.log`
- `/private/tmp/ppi-s5-targeted-final.log`
- `/private/tmp/ppi-s5-timestamp-rerun.log`
- `/private/tmp/ppi-s5-timestamp-branch-probe.log`
- `/private/tmp/ppi-s5-timestamp-main-probe.log`

中途源码未冻结的探索运行不作为最终完整套件证据；上述最终运行没有后端生产/测试源码变化。
