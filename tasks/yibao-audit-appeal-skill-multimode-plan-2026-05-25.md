# 医保结构化自查 MVP（Phase 1）— 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为 `yibao_appeal` skill **新增**一条结构化自查链路：以患者就诊 sqlite 为事实源、跨库查医保规则库做 mi_code 匹配 + 分层实判 + 结构化取证，产出可人工复核的自查报告。**仅 self_audit 模式、仅结构化源**。

**Architecture:** 脚本流水线（`/input /work /output` + JSON 交接）。新增 `rule_db.py`/`patient_db.py` 查询模块与 `resolve_context → match_rules → evaluate_deterministic → collect_evidence → (模型) → validate_result → assemble_self_audit_report` 七步。**所有新脚本独立命名，不修改/不删除现有 legacy 申诉脚本**（`scan_inputs/parse_notice/index_case_text/search_evidence/validate_appeal_basis/assemble_report` 保持可跑）。

**Tech Stack:** Python 标准库（`sqlite3`/`re`/`json`/`pathlib`）；测试 `unittest`。**运行环境**：Phase 1 测试统一在 **backend venv（实测 Python 3.11.14）** 下运行——下文测试命令已显式写成 `backend/.venv/bin/python -m unittest`。（SKILL.md 流程里的 `python3 /skill/scripts/...` 是**沙箱运行时**命令，与本机测试无关，保持 `python3`。）每个脚本顶部保留 `from __future__ import annotations`，使 `str | None` 等 PEP 604 注解即便在系统 `python3`（3.9.6）下也不报错（已实测：带 future import 时 3.9 正常；漏写才会 `TypeError`，故所有脚本必须带该 import）。

**测试数据策略（PHI 安全）：** 主数据为**脱敏小 fixture**——`fixtures.py` 用**最小兼容 schema（仅覆盖 Phase 1 脚本实际查询的表：`patient`/`encounter`/`fee_item`/`evidence_chunk` 与规则库 `medical_item`/`medical_item_rule`，列名与真实包一致）**在临时目录构造小型 ENC sqlite + 裁剪规则库，刻意覆盖 合规/超限/性别不符/同日重复/需临床复核 五类，断言完全可控、无 PHI、无需提交二进制。真实就诊包还含 `order_item`/`evidence_view`/`source_record` 等表（Phase 1 脚本不依赖，故 fixture 不建）。另有一个指向本地 `docs/yibao/`（不提交）的可选 sanity 测试，文件缺失即 `skipTest`。

**评审修订（codex round 1）已纳入：** 不删旧脚本；收窄为 self_audit；脱敏 fixture；`daily_count` 语义=当日收费行数（非 JOIN，非 quantity 之和）；`item_code` 非唯一→`item_meta` 确定性选取；限价按 fee-line 粒度；`validate` 按 evidence_id 绑定 + 数字复算；跨库用双只读连接（非 ATTACH 措辞）；测试 `os.environ` 还原。

依据 spec：`tasks/yibao-audit-appeal-skill-multimode-design-2026-05-25.md`（部署/打包/发布走单独 plan）。

---

## 文件结构

skill 目录 `backend/app/data/skill_templates/yibao_appeal/scripts/`（**新增**，不动 legacy）：

| 文件 | 动作 | 职责 |
|------|------|------|
| `appeal_utils.py` | 修改（仅追加） | 加：`RULE_DB_PATH`/`DEFAULT_REGION`/`NATIONAL_REGION`、`open_ro`、`find_enc_sqlite`、`parse_price_limit`、`to_float` |
| `rule_db.py` | 新建 | 规则库只读查询：`applicable_rules`（市级+全国并取）、`item_meta`（确定性）、`price_limit_for` |
| `patient_db.py` | 新建 | 患者只读查询：encounter/demographics/billed items/`daily_count`/`over_limit_lines`/evidence |
| `resolve_context.py` | 新建 | 探测结构化源 + 上下文 → `audit_context.json`（mode 固定 self_audit） |
| `match_rules.py` | 新建 | mi_code 跨库匹配 → `rule_matches.json` |
| `evaluate_deterministic.py` | 新建 | 分层实判 → `evaluations.json` |
| `collect_evidence.py` | 新建 | 结构化取证 → `evidence_candidates.json` |
| `validate_result.py` | 新建 | 校验 `audit_result.json`：evidence_id 绑定 + excerpt 逐字 + 数字复算 → `validation.json` |
| `assemble_self_audit_report.py` | 新建 | 自查报告（不改 legacy `assemble_report.py`） |
| `SKILL.md` | 修改 | 增加结构化自查流程为主入口；注明 legacy 申诉脚本保留待迁移 |
| legacy: `scan_inputs/parse_notice/index_case_text/search_evidence/validate_appeal_basis/assemble_report.py` | **不动** | 保持现有链路可跑（Phase 2 迁移后再清理） |

测试目录（新建，各级补 `__init__.py`）：`backend/tests/skill_templates/` 与 `backend/tests/skill_templates/yibao_audit/`，含 `fixtures.py`。

**测试通用基类**（放 `backend/tests/skill_templates/yibao_audit/_base.py`，解决 env 冻结与还原）：

```python
import os, sys, shutil, tempfile, importlib
from pathlib import Path
import unittest

REPO = Path(__file__).resolve().parents[4]
SCRIPTS = REPO / "backend/app/data/skill_templates/yibao_appeal/scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fixtures  # noqa: E402  (backend/tests/skill_templates/yibao_audit/fixtures.py 同目录)

SKILL_MODULES = ["appeal_utils", "patient_db", "rule_db", "resolve_context",
                 "match_rules", "evaluate_deterministic", "collect_evidence",
                 "validate_result", "assemble_self_audit_report"]


class SkillTestCase(unittest.TestCase):
    """每个测试用临时 /input /work /output + 脱敏 fixture，setUp 还原 env 与模块。"""
    def setUp(self):
        self._env = dict(os.environ)
        self.tmp = Path(tempfile.mkdtemp())
        self.input, self.work, self.output = (self.tmp / d for d in ("input", "work", "output"))
        for d in (self.input, self.work, self.output):
            d.mkdir()
        self.enc_path = self.input / "ENC-IP-FIXTURE0001.sqlite"
        self.rule_path = self.tmp / "rule_fixture.db"
        fixtures.build_enc(self.enc_path)
        fixtures.build_rules(self.rule_path)
        os.environ.update({
            "APPEAL_INPUT_DIR": str(self.input),
            "APPEAL_WORK_DIR": str(self.work),
            "APPEAL_OUTPUT_DIR": str(self.output),
            "APPEAL_RULE_DB": str(self.rule_path),
            "APPEAL_REGION": "371500",
        })
        for m in SKILL_MODULES:
            sys.modules.pop(m, None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        shutil.rmtree(self.tmp, ignore_errors=True)
```

运行：`PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest discover -s backend/tests/skill_templates/yibao_audit -p 'test_*.py' -v`

---

## Task 1: appeal_utils 扩展（常量 + 助手）

**Files:**
- Modify: `backend/app/data/skill_templates/yibao_appeal/scripts/appeal_utils.py`
- Create: `backend/tests/skill_templates/__init__.py`、`backend/tests/skill_templates/yibao_audit/__init__.py`（均空）
- Test: `backend/tests/skill_templates/yibao_audit/test_appeal_utils.py`

- [ ] **Step 1: 写失败测试**（4 个）

```python
import sys, unittest, sqlite3, tempfile
from pathlib import Path
SCRIPTS = Path(__file__).resolve().parents[4] / "backend/app/data/skill_templates/yibao_appeal/scripts"
sys.path.insert(0, str(SCRIPTS))
import appeal_utils as au

class TestHelpers(unittest.TestCase):
    def test_parse_price_limit_basic(self):
        self.assertEqual(au.parse_price_limit("聊城市限价：240元/次"), 240.0)
    def test_parse_price_limit_decimal(self):
        self.assertEqual(au.parse_price_limit("限价：3.3元/项"), 3.3)
    def test_parse_price_limit_none(self):
        self.assertIsNone(au.parse_price_limit("无限价说明"))
    def test_open_ro_reads(self):
        p = Path(tempfile.mkdtemp()) / "t.sqlite"
        c = sqlite3.connect(p); c.execute("CREATE TABLE x(a)"); c.execute("INSERT INTO x VALUES(7)"); c.commit(); c.close()
        conn = au.open_ro(p)
        self.assertEqual(conn.execute("SELECT a FROM x").fetchone()["a"], 7)

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行确认失败**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_appeal_utils -v`
Expected: FAIL（`AttributeError: ... 'parse_price_limit'`）

- [ ] **Step 3: 实现**（`appeal_utils.py` 顶部 import 区加 `import sqlite3`，文件末尾追加）

```python
RULE_DB_PATH = Path(os.environ.get(
    "APPEAL_RULE_DB",
    str(Path(__file__).resolve().parent.parent / "references" / "rule_export.db"),
))
DEFAULT_REGION = os.environ.get("APPEAL_REGION", "371500")
NATIONAL_REGION = "000000"

_PRICE_RE = re.compile(r"限价[：:]\s*([0-9]+(?:\.[0-9]+)?)\s*元")


def parse_price_limit(text):
    if not text:
        return None
    m = _PRICE_RE.search(str(text))
    return float(m.group(1)) if m else None


def to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def open_ro(path):
    conn = sqlite3.connect(f"file:{Path(path)}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def find_enc_sqlite():
    if not INPUT_DIR.exists():
        return None
    found = sorted(INPUT_DIR.rglob("ENC-*.sqlite"))
    return found[0] if found else None
```

- [ ] **Step 4: 运行确认通过**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_appeal_utils -v`
Expected: PASS（4 个测试）

- [ ] **Step 5: 提交**

```bash
git add backend/app/data/skill_templates/yibao_appeal/scripts/appeal_utils.py backend/tests/skill_templates/
git commit -m "feat(yibao): add rule-db helpers to appeal_utils"
```

---

## Task 2: 脱敏 fixture 构造器

**Files:**
- Create: `backend/tests/skill_templates/yibao_audit/fixtures.py`
- Create: `backend/tests/skill_templates/yibao_audit/_base.py`（见上文"测试通用基类"，原样落地）
- Test: `backend/tests/skill_templates/yibao_audit/test_fixtures.py`

fixture 覆盖案例（item_code → 期望判定）：`P-OK`(限价240,付240→合规)、`P-OVER`(限价240,付300→确定超限)、`G-FEM`(限女性,患者男→确定违规)、`R-DUP`(同日3次→确定重复)、`C-CLIN`(过度检查→需临床复核)。另含一条 `P-OK` 重复 `item_code`（价 999）测非唯一处理。**最小兼容 schema**：仅建 Phase 1 脚本查询到的表（见 header 测试数据策略）。

- [ ] **Step 1: 写失败测试**

```python
import sys, unittest
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fixtures, tempfile

class TestFixtures(unittest.TestCase):
    def test_build_enc_has_cases(self):
        p = Path(tempfile.mkdtemp()) / "enc.sqlite"
        fixtures.build_enc(p)
        import sqlite3
        conn = sqlite3.connect(p); conn.row_factory = sqlite3.Row
        codes = {r["mi_code"] for r in conn.execute("SELECT DISTINCT mi_code FROM fee_item")}
        self.assertSetEqual(codes, {"P-OK", "P-OVER", "G-FEM", "R-DUP", "C-CLIN", "P-MULTI", "A-CHILD"})
        self.assertEqual(conn.execute("SELECT COUNT(*) c FROM fee_item WHERE mi_code='R-DUP'").fetchone()["c"], 3)

    def test_build_rules_has_duplicate_and_sibling_rules(self):
        p = Path(tempfile.mkdtemp()) / "rule.db"
        fixtures.build_rules(p)
        import sqlite3
        conn = sqlite3.connect(p)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM medical_item WHERE item_code='P-OK'").fetchone()[0], 2)
        # P-MULTI 有两条同类限价兄弟规则（阈值 4 与 8.4）
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) FROM medical_item_rule WHERE medical_item_code='P-MULTI' "
            "AND violation_type='医疗服务项目限定单价收费'").fetchone()[0], 2)

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行确认失败**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_fixtures -v`
Expected: FAIL（`ModuleNotFoundError: No module named 'fixtures'` 或函数缺失）

- [ ] **Step 3: 实现 `fixtures.py`**

```python
#!/usr/bin/env python3
from __future__ import annotations
import sqlite3
from pathlib import Path

ENC_ID = "ENC-IP-FIXTURE0001"


def build_enc(path: Path) -> None:
    Path(path).unlink(missing_ok=True)
    c = sqlite3.connect(path)
    c.executescript(
        """
        CREATE TABLE patient(patient_id TEXT, gender TEXT, age INTEGER);
        CREATE TABLE encounter(encounter_id TEXT, patient_id TEXT, encounter_type TEXT);
        CREATE TABLE fee_item(fee_item_id TEXT, encounter_id TEXT, mi_code TEXT, item_name TEXT,
            unit_price REAL, quantity REAL, amount REAL, occurrence_time TEXT, refund_flag INTEGER);
        CREATE TABLE evidence_chunk(chunk_id TEXT, evidence_id TEXT, encounter_id TEXT,
            chunk_type TEXT, chunk_title TEXT, chunk_text TEXT, source_table TEXT);
        """
    )
    c.execute("INSERT INTO patient VALUES('PAT-FX','男',40)")
    c.execute("INSERT INTO encounter VALUES(?, 'PAT-FX','IP')", (ENC_ID,))
    rows = [
        ("F1", ENC_ID, "P-OK", "彩超心脏", 240.0, 1, 240.0, "2026-03-28 10:00:00", 0),
        ("F2", ENC_ID, "P-OVER", "超限检查项目", 300.0, 1, 300.0, "2026-03-28 11:00:00", 0),
        ("F3", ENC_ID, "G-FEM", "产前常规检查", 50.0, 1, 50.0, "2026-03-28 12:00:00", 0),
        ("F4a", ENC_ID, "R-DUP", "重复收费项目", 5.0, 1, 5.0, "2026-03-29 08:00:00", 0),
        ("F4b", ENC_ID, "R-DUP", "重复收费项目", 5.0, 1, 5.0, "2026-03-29 09:00:00", 0),
        ("F4c", ENC_ID, "R-DUP", "重复收费项目", 5.0, 1, 5.0, "2026-03-29 10:00:00", 0),
        ("F5", ENC_ID, "C-CLIN", "C-反应蛋白测定", 9.0, 1, 9.0, "2026-03-28 13:00:00", 0),
        ("F6", ENC_ID, "P-MULTI", "多阈值项目", 6.0, 1, 6.0, "2026-03-28 14:00:00", 0),  # 兄弟规则案例
        ("F7", ENC_ID, "A-CHILD", "儿童专用项目", 20.0, 1, 20.0, "2026-03-28 15:00:00", 0),  # 年龄降级案例
    ]
    c.executemany("INSERT INTO fee_item VALUES(?,?,?,?,?,?,?,?,?)", rows)
    chunks = [
        ("CHK1", "EV-FEE-FX-POVER", ENC_ID, "fee_item", "超限检查项目", "费用；超限检查项目；检查费；300", "fee_item"),
        ("CHK2", "EV-NOTE-FX-CRP", ENC_ID, "note_section", "现病史",
         "患者入院，行C-反应蛋白测定，无感染或炎症性疾病普查指征。", "note_section"),
        ("CHK3", "EV-FEE-FX-RDUP", ENC_ID, "fee_item", "重复收费项目", "费用；重复收费项目；治疗费；5", "fee_item"),
        ("CHK4", "EV-NOTE-FX-SEX", ENC_ID, "note_section", "体格检查", "男性患者，产前常规检查与病情不符。", "note_section"),
        ("CHK5", "EV-FEE-FX-MULTI", ENC_ID, "fee_item", "多阈值项目", "费用；多阈值项目；检查费；6", "fee_item"),
    ]
    c.executemany("INSERT INTO evidence_chunk VALUES(?,?,?,?,?,?,?)", chunks)
    c.commit(); c.close()


def build_rules(path: Path) -> None:
    Path(path).unlink(missing_ok=True)
    c = sqlite3.connect(path)
    c.executescript(
        """
        CREATE TABLE medical_item(item_code TEXT, item_name TEXT, surcharge_type INTEGER,
            level3_price REAL, level2_price REAL, level1_price REAL, pricing_unit TEXT,
            region_code TEXT, status INTEGER);
        CREATE TABLE medical_item_rule(id TEXT, medical_item_code TEXT, medical_item_name TEXT,
            rule_name TEXT, violation_type TEXT, rule_content TEXT, basis TEXT,
            violation_message TEXT, region_code TEXT, ref_rule_id TEXT, status INTEGER);
        """
    )
    items = [
        ("P-OK", "彩超心脏", 0, 240.0, 210.0, 190.0, "次", "371500", 1),
        ("P-OK", "彩超心脏(重复码变体)", 0, 999.0, 999.0, 999.0, "次", "371500", 1),  # 非唯一
        ("P-OVER", "超限检查项目", 0, 240.0, 210.0, 190.0, "次", "371500", 1),
        ("G-FEM", "产前常规检查", 0, 50.0, 45.0, 40.0, "次", "371500", 1),
        ("R-DUP", "重复收费项目", 0, 5.0, 5.0, 5.0, "次", "371500", 1),
        ("C-CLIN", "C-反应蛋白测定", 0, 9.0, 9.0, 9.0, "项", "371500", 1),
        ("P-MULTI", "多阈值项目", 0, 4.0, 4.0, 4.0, "项", "371500", 1),
        ("A-CHILD", "儿童专用项目", 0, 20.0, 20.0, 20.0, "次", "371500", 1),
    ]
    c.executemany("INSERT INTO medical_item VALUES(?,?,?,?,?,?,?,?,?)", items)
    rules = [
        ("R-POK", "P-OK", "彩超心脏", "限价", "医疗服务项目限定单价收费", "聊城市限价：240元/次", "依据A", "超限", "371500", "", 1),
        ("R-POVER", "P-OVER", "超限检查项目", "限价", "医疗服务项目限定单价收费", "聊城市限价：240元/次", "依据A", "超限", "371500", "", 1),
        ("R-GFEM", "G-FEM", "产前常规检查", "限性别", "医疗服务项目限性别使用", "限女性使用", "依据B", "性别不符", "371500", "MI-0-GENDER-F", 1),
        ("R-RDUP", "R-DUP", "重复收费项目", "重复", "一天内重复收费", "同日不可重复收费", "依据C", "重复", "000000", "MI-0-000000-REPEAT-6H", 1),
        ("R-CLIN", "C-CLIN", "C-反应蛋白测定", "过度检查", "过度检查", "无指征普查", "依据D", "过度检查", "371500", "", 1),
        # 兄弟规则：同项目同违规类型、阈值不同（4 vs 8.4），用于验证 validate 必须按精确 rule_id 复算
        ("R-PM-A", "P-MULTI", "多阈值项目", "限价A", "医疗服务项目限定单价收费", "聊城市限价：4元", "依据E", "超限", "371500", "", 1),
        ("R-PM-B", "P-MULTI", "多阈值项目", "限价B", "医疗服务项目限定单价收费", "聊城市限价：8.4元", "依据E", "超限", "371500", "", 1),
        ("R-CHILD", "A-CHILD", "儿童专用项目", "限儿童", "医疗服务项目限儿童使用", "仅适用于7周岁以下儿童", "依据F", "非儿童使用儿童项目", "371500", "", 1),
    ]
    c.executemany("INSERT INTO medical_item_rule VALUES(?,?,?,?,?,?,?,?,?,?,?)", rules)
    c.commit(); c.close()
```

- [ ] **Step 4: 运行确认通过**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_fixtures -v`
Expected: PASS（2 个测试）

- [ ] **Step 5: 提交**

```bash
git add backend/tests/skill_templates/yibao_audit/fixtures.py backend/tests/skill_templates/yibao_audit/_base.py backend/tests/skill_templates/yibao_audit/test_fixtures.py
git commit -m "test(yibao): add de-identified self-audit fixtures"
```

---

## Task 3: rule_db.py（规则库查询，市级+全国并取，确定性 item_meta）

**Files:**
- Create: `backend/app/data/skill_templates/yibao_appeal/scripts/rule_db.py`
- Test: `backend/tests/skill_templates/yibao_audit/test_rule_db.py`

- [ ] **Step 1: 写失败测试**

```python
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _base import SkillTestCase

class TestRuleDb(SkillTestCase):
    def _conn(self):
        import appeal_utils as au
        return au.open_ro(self.rule_path)

    def test_applicable_rules_union_city_and_national(self):
        import rule_db
        vt = {r["violation_type"] for r in rule_db.applicable_rules(self._conn(), "R-DUP", "371500")}
        self.assertIn("一天内重复收费", vt)  # 该规则 region=000000，须被市级查询并取

    def test_price_limit_from_rule_content(self):
        import rule_db
        rules = rule_db.applicable_rules(self._conn(), "P-OK", "371500")
        rule = next(r for r in rules if r["violation_type"] == "医疗服务项目限定单价收费")
        self.assertEqual(rule_db.price_limit_for(rule, self._conn(), "P-OK"), 240.0)

    def test_item_meta_deterministic_on_duplicate_code(self):
        import rule_db
        a = rule_db.item_meta(self._conn(), "P-OK")
        b = rule_db.item_meta(self._conn(), "P-OK")
        self.assertEqual(a["level3_price"], b["level3_price"])  # 重复码下结果稳定
        self.assertEqual(a["surcharge_type"], 0)
```

- [ ] **Step 2: 运行确认失败**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_rule_db -v`
Expected: FAIL（`ModuleNotFoundError: No module named 'rule_db'`）

- [ ] **Step 3: 实现 `rule_db.py`**

```python
#!/usr/bin/env python3
from __future__ import annotations
import sqlite3
from appeal_utils import NATIONAL_REGION, parse_price_limit, to_float


def applicable_rules(conn: sqlite3.Connection, mi_code: str, region: str) -> list[dict]:
    """规则适用性：市级(region) + 全国(000000) 并取（全国规则普适）。"""
    rows = conn.execute(
        """
        SELECT id, medical_item_code, medical_item_name, rule_name, violation_type,
               rule_content, basis, violation_message, region_code, ref_rule_id, status
        FROM medical_item_rule
        WHERE medical_item_code = ? AND status = 1 AND region_code IN (?, ?)
        ORDER BY (region_code = ?) DESC, violation_type ASC, id ASC
        """,
        (mi_code, region, NATIONAL_REGION, region),
    ).fetchall()
    return [dict(r) for r in rows]


def item_meta(conn: sqlite3.Connection, mi_code: str, region: str | None = None) -> dict | None:
    """item_code 非唯一：确定性选取——市级优先，再按 level3_price ASC、item_name 稳定排序取首条。"""
    rows = conn.execute(
        """
        SELECT item_code, item_name, surcharge_type, level3_price, level2_price,
               level1_price, pricing_unit, region_code
        FROM medical_item WHERE item_code = ? AND status = 1
        ORDER BY (region_code = ?) DESC,
                 (level3_price IS NULL), level3_price ASC, item_name ASC
        """,
        (mi_code, region or ""),
    ).fetchall()
    return dict(rows[0]) if rows else None


def price_limit_for(rule: dict, conn: sqlite3.Connection, mi_code: str, region: str | None = None) -> float | None:
    """优先 rule_content 限价，回落确定性 item_meta.level3_price。"""
    limit = parse_price_limit(rule.get("rule_content"))
    if limit is not None:
        return limit
    meta = item_meta(conn, mi_code, region)
    return to_float(meta.get("level3_price")) if meta else None
```

- [ ] **Step 4: 运行确认通过**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_rule_db -v`
Expected: PASS（3 个测试）

- [ ] **Step 5: 提交**

```bash
git add backend/app/data/skill_templates/yibao_appeal/scripts/rule_db.py backend/tests/skill_templates/yibao_audit/test_rule_db.py
git commit -m "feat(yibao): add rule_db with union region and deterministic item_meta"
```

---

## Task 4: patient_db.py（患者查询，频次=收费行数，限价 fee-line 粒度）

**Files:**
- Create: `backend/app/data/skill_templates/yibao_appeal/scripts/patient_db.py`
- Test: `backend/tests/skill_templates/yibao_audit/test_patient_db.py`

频次语义（spec §7）：`daily_count` = 当日去退费的 `fee_item` 行数（`COUNT(*)`，**单表不 JOIN**）。

- [ ] **Step 1: 写失败测试**

```python
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _base import SkillTestCase

class TestPatientDb(SkillTestCase):
    def _conn(self):
        import appeal_utils as au
        return au.open_ro(self.enc_path)

    def test_demographics(self):
        import patient_db
        d = patient_db.get_demographics(self._conn())
        self.assertEqual(d["gender"], "男")
        self.assertEqual(d["age"], 40)

    def test_billed_items_dedup(self):
        import patient_db
        codes = [it["mi_code"] for it in patient_db.iter_billed_items(self._conn())]
        self.assertEqual(sorted(codes), ["A-CHILD", "C-CLIN", "G-FEM", "P-MULTI", "P-OK", "P-OVER", "R-DUP"])  # R-DUP 去重为一项

    def test_daily_count_is_fee_lines(self):
        import patient_db
        self.assertEqual(patient_db.daily_count(self._conn(), "R-DUP")["2026-03-29"], 3)

    def test_over_limit_lines(self):
        import patient_db
        over = patient_db.over_limit_lines(self._conn(), "P-OVER", 240.0)
        self.assertEqual(len(over), 1)
        self.assertEqual(over[0]["unit_price"], 300.0)
        self.assertEqual(patient_db.over_limit_lines(self._conn(), "P-OK", 240.0), [])  # 240==240 不超
```

- [ ] **Step 2: 运行确认失败**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_patient_db -v`
Expected: FAIL（`ModuleNotFoundError: No module named 'patient_db'`）

- [ ] **Step 3: 实现 `patient_db.py`**

```python
#!/usr/bin/env python3
from __future__ import annotations
import sqlite3


def get_encounter(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT * FROM encounter LIMIT 1").fetchone()
    return dict(row) if row else {}


def get_demographics(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT gender, age FROM patient LIMIT 1").fetchone()
    if not row:
        return {"gender": None, "age": None}
    age = row["age"]
    return {"gender": row["gender"], "age": int(age) if age is not None else None}


def iter_billed_items(conn: sqlite3.Connection) -> list[dict]:
    """按 mi_code 去重的计费项（剔除退费）。不在此处做价格比较，价格按 fee-line 单独取。"""
    rows = conn.execute(
        """
        SELECT mi_code, MIN(item_name) AS item_name, COUNT(*) AS line_count
        FROM fee_item
        WHERE mi_code IS NOT NULL AND mi_code != '' AND COALESCE(refund_flag, 0) = 0
        GROUP BY mi_code
        """
    ).fetchall()
    return [dict(r) for r in rows]


def daily_count(conn: sqlite3.Connection, mi_code: str) -> dict[str, int]:
    """当日收费行数（COUNT(*)，去退费，单表不 JOIN）。"""
    rows = conn.execute(
        """
        SELECT substr(occurrence_time, 1, 10) AS d, COUNT(*) AS cnt
        FROM fee_item
        WHERE mi_code = ? AND COALESCE(refund_flag, 0) = 0
        GROUP BY substr(occurrence_time, 1, 10)
        """,
        (mi_code,),
    ).fetchall()
    return {r["d"]: r["cnt"] for r in rows if r["d"]}


def over_limit_lines(conn: sqlite3.Connection, mi_code: str, limit: float) -> list[dict]:
    """fee-line 粒度：返回单价超过 limit 的收费行（去退费）。"""
    rows = conn.execute(
        """
        SELECT fee_item_id, item_name, unit_price, occurrence_time
        FROM fee_item
        WHERE mi_code = ? AND COALESCE(refund_flag, 0) = 0 AND unit_price > ? + 1e-6
        ORDER BY unit_price DESC
        """,
        (mi_code, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def evidence_for_item(conn: sqlite3.Connection, mi_code: str, keywords: list[str], limit: int = 20) -> list[dict]:
    name_row = conn.execute("SELECT item_name FROM fee_item WHERE mi_code = ? LIMIT 1", (mi_code,)).fetchone()
    terms = list(dict.fromkeys([t for t in keywords if t] + ([name_row["item_name"]] if name_row else [])))
    results, seen = [], set()
    for term in terms:
        for r in conn.execute(
            "SELECT evidence_id, chunk_type, chunk_title, chunk_text, source_table "
            "FROM evidence_chunk WHERE chunk_text LIKE ? LIMIT ?", (f"%{term}%", limit),
        ).fetchall():
            if r["evidence_id"] in seen:
                continue
            seen.add(r["evidence_id"])
            results.append(dict(r))
            if len(results) >= limit:
                return results
    return results
```

- [ ] **Step 4: 运行确认通过**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_patient_db -v`
Expected: PASS（4 个测试）

- [ ] **Step 5: 提交**

```bash
git add backend/app/data/skill_templates/yibao_appeal/scripts/patient_db.py backend/tests/skill_templates/yibao_audit/test_patient_db.py
git commit -m "feat(yibao): add patient_db with fee-line counts"
```

---

## Task 5: resolve_context.py（探测结构化源，mode 固定 self_audit）

**Files:**
- Create: `backend/app/data/skill_templates/yibao_appeal/scripts/resolve_context.py`
- Test: `backend/tests/skill_templates/yibao_audit/test_resolve_context.py`

- [ ] **Step 1: 写失败测试**

```python
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _base import SkillTestCase

class TestResolveContext(SkillTestCase):
    def test_structured_self_audit(self):
        import resolve_context
        self.assertEqual(resolve_context.main(), 0)
        ctx = json.loads((self.work / "audit_context.json").read_text())
        self.assertEqual(ctx["source_kind"], "structured")
        self.assertEqual(ctx["mode"], "self_audit")
        self.assertEqual(ctx["encounter_id"], "ENC-IP-FIXTURE0001")
        self.assertEqual(ctx["region"], "371500")
        self.assertEqual(ctx["demographics"]["gender"], "男")
        self.assertTrue(ctx["capabilities"]["deterministic_eval"])
```

- [ ] **Step 2: 运行确认失败**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_resolve_context -v`
Expected: FAIL（`ModuleNotFoundError: No module named 'resolve_context'`）

- [ ] **Step 3: 实现 `resolve_context.py`**

```python
#!/usr/bin/env python3
from __future__ import annotations
import patient_db
from appeal_utils import DEFAULT_REGION, WORK_DIR, display_path, ensure_dirs, find_enc_sqlite, open_ro, write_json


def main() -> int:
    ensure_dirs()
    enc = find_enc_sqlite()
    if enc is None:
        write_json(WORK_DIR / "audit_context.json", {"source_kind": "none", "error": "no_enc_sqlite"})
        return 2
    conn = open_ro(enc)
    encounter = patient_db.get_encounter(conn)
    ctx = {
        "source_kind": "structured",
        "capabilities": {"rule_match": True, "deterministic_eval": True},
        "enc_db_path": display_path(enc),
        "encounter_id": encounter.get("encounter_id"),
        "encounter_type": encounter.get("encounter_type"),
        "demographics": patient_db.get_demographics(conn),
        "region": DEFAULT_REGION,
        "mode": "self_audit",
    }
    write_json(WORK_DIR / "audit_context.json", ctx)
    print(f"wrote {WORK_DIR / 'audit_context.json'} source=structured mode=self_audit")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: 运行确认通过**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_resolve_context -v`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add backend/app/data/skill_templates/yibao_appeal/scripts/resolve_context.py backend/tests/skill_templates/yibao_audit/test_resolve_context.py
git commit -m "feat(yibao): add resolve_context (structured self-audit)"
```

---

## Task 6: match_rules.py（mi_code 跨库匹配，双只读连接）

**Files:**
- Create: `backend/app/data/skill_templates/yibao_appeal/scripts/match_rules.py`
- Test: `backend/tests/skill_templates/yibao_audit/test_match_rules.py`

- [ ] **Step 1: 写失败测试**

```python
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _base import SkillTestCase

class TestMatchRules(SkillTestCase):
    def setUp(self):
        super().setUp()
        import resolve_context; resolve_context.main()

    def test_matches_all_fixture_codes(self):
        import match_rules
        self.assertEqual(match_rules.main(), 0)
        data = json.loads((self.work / "rule_matches.json").read_text())
        by_code = {it["mi_code"]: it for it in data["items"]}
        self.assertSetEqual(set(by_code), {"P-OK", "P-OVER", "G-FEM", "R-DUP", "C-CLIN", "P-MULTI", "A-CHILD"})
        self.assertEqual(data["matched_item_count"], 7)  # 去重，P-OK 只一项
        self.assertEqual(by_code["P-OK"]["surcharge_type"], 0)
```

- [ ] **Step 2: 运行确认失败**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_match_rules -v`
Expected: FAIL（`ModuleNotFoundError: No module named 'match_rules'`）

- [ ] **Step 3: 实现 `match_rules.py`**

```python
#!/usr/bin/env python3
from __future__ import annotations
import patient_db
import rule_db
from appeal_utils import RULE_DB_PATH, WORK_DIR, load_json, open_ro, runtime_path_to_local, write_json


def main() -> int:
    ctx = load_json(WORK_DIR / "audit_context.json", {})
    if ctx.get("source_kind") != "structured":
        write_json(WORK_DIR / "rule_matches.json", {"items": [], "matched_item_count": 0, "skipped": "non_structured"})
        return 0
    enc = open_ro(runtime_path_to_local(ctx["enc_db_path"]))
    rule = open_ro(RULE_DB_PATH)
    region = ctx.get("region")

    items, matched = [], 0
    for it in patient_db.iter_billed_items(enc):  # 已按 mi_code 去重
        rules = rule_db.applicable_rules(rule, it["mi_code"], region)
        if not rules:
            continue
        meta = rule_db.item_meta(rule, it["mi_code"], region) or {}
        items.append({
            "mi_code": it["mi_code"],
            "item_name": it["item_name"],
            "surcharge_type": meta.get("surcharge_type", 0),
            "rules": rules,
        })
        matched += 1
    write_json(WORK_DIR / "rule_matches.json", {"items": items, "matched_item_count": matched})
    print(f"wrote {WORK_DIR / 'rule_matches.json'} matched={matched}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: 运行确认通过**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_match_rules -v`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add backend/app/data/skill_templates/yibao_appeal/scripts/match_rules.py backend/tests/skill_templates/yibao_audit/test_match_rules.py
git commit -m "feat(yibao): add cross-db rule matching (dedup, dual ro-connections)"
```

---

## Task 7: evaluate_deterministic.py（分层实判）

**Files:**
- Create: `backend/app/data/skill_templates/yibao_appeal/scripts/evaluate_deterministic.py`
- Test: `backend/tests/skill_templates/yibao_audit/test_evaluate.py`

- [ ] **Step 1: 写失败测试**（fixture 七项目码全覆盖：合规/超限/性别/重复/临床/兄弟阈值歧义/年龄降级）

```python
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _base import SkillTestCase

class TestEvaluate(SkillTestCase):
    def setUp(self):
        super().setUp()
        import resolve_context, match_rules
        resolve_context.main(); match_rules.main()

    def _evals(self):
        import evaluate_deterministic
        self.assertEqual(evaluate_deterministic.main(), 0)
        data = json.loads((self.work / "evaluations.json").read_text())
        out = {}
        for it in data["items"]:
            for e in it["evaluations"]:
                out[(it["mi_code"], e["violation_type"])] = e
        return out

    def test_price_compliant_and_confirmed(self):
        e = self._evals()
        ok = e[("P-OK", "医疗服务项目限定单价收费")]
        self.assertEqual(ok["status"], "compliant")
        self.assertEqual(ok["threshold"], 240.0)
        over = e[("P-OVER", "医疗服务项目限定单价收费")]
        self.assertEqual(over["status"], "confirmed")
        self.assertEqual(over["observed"], 300.0)

    def test_gender_confirmed_for_male(self):
        self.assertEqual(self._evals()[("G-FEM", "医疗服务项目限性别使用")]["status"], "confirmed")

    def test_repeat_confirmed(self):
        e = self._evals()[("R-DUP", "一天内重复收费")]
        self.assertEqual(e["status"], "confirmed")
        self.assertEqual(e["observed"], 3)

    def test_clinical_needs_review(self):
        self.assertEqual(self._evals()[("C-CLIN", "过度检查")]["status"], "needs_clinical_review")

    def test_price_ambiguity_degrades_to_needs_review(self):
        # P-MULTI 同类两条限价(4/8.4)歧义 → 不得输出 confirmed/compliant
        self.assertEqual(self._evals()[("P-MULTI", "医疗服务项目限定单价收费")]["status"], "needs_review")

    def test_eval_gender_helper(self):
        import evaluate_deterministic as ev
        self.assertEqual(ev._eval_gender({"ref_rule_id": "MI-0-GENDER-F"}, "男")[0], "confirmed")
        self.assertEqual(ev._eval_gender({"ref_rule_id": "MI-0-GENDER-F"}, "女")[0], "compliant")

    def test_age_degraded_to_needs_review(self):
        # 年龄类 Phase 1 降级：A-CHILD(限儿童,患者40岁) 不得 confirmed/compliant，应 needs_review
        self.assertEqual(self._evals()[("A-CHILD", "医疗服务项目限儿童使用")]["status"], "needs_review")
```

- [ ] **Step 2: 运行确认失败**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_evaluate -v`
Expected: FAIL（`ModuleNotFoundError: No module named 'evaluate_deterministic'`）

- [ ] **Step 3: 实现 `evaluate_deterministic.py`**

```python
#!/usr/bin/env python3
from __future__ import annotations
from collections import defaultdict

import patient_db
from appeal_utils import WORK_DIR, load_json, open_ro, parse_price_limit, runtime_path_to_local, write_json
# 限价从 match_rules 已带的 rule_content 解析，无需再开规则库连接

# 超标准收费 不在确定性内：rule_content 多为"每日最高收费不超过N元"等日累计/科室/加收语义（design §10.3）
PRICE_TYPES = {"医疗服务项目限定单价收费"}
GENDER_TYPES = {"医疗服务项目限性别使用"}
# 限儿童/限年龄 阈值不统一（"7周岁以下"等），Phase 1 仅降级 needs_review，不实判（design §10.4）
AGE_TYPES = {"医疗服务项目限儿童使用", "医疗服务项目限儿童专用", "医疗服务项目限年龄"}
REPEAT_FREQ_TYPES = {"一天内重复收费", "医疗服务项目限定频次-单日"}


def _eval_price_group(enc, rules, mi_code):
    """仅采纳显式"限价N元"的规则；无显式限价或多阈值歧义 → needs_review（design §10.1/§10.5）。"""
    limits = {parse_price_limit(r.get("rule_content")) for r in rules}
    if None in limits or len(limits) != 1:
        return rules[0]["id"], "needs_review", None, None, "限价非显式或多价格变体歧义，需人工核对具体收费项"
    limit = limits.pop()
    over = patient_db.over_limit_lines(enc, mi_code, limit)
    if over:
        return rules[0]["id"], "confirmed", over[0]["unit_price"], limit, f"单价 {over[0]['unit_price']} > 限价 {limit}"
    return rules[0]["id"], "compliant", limit, limit, f"未超限价 {limit}"


def _eval_gender(rule, gender):
    ref = (rule.get("ref_rule_id") or "").upper()
    content = rule.get("rule_content") or ""
    female_only = ref.endswith("GENDER-F") or "限女" in content
    male_only = ref.endswith("GENDER-M") or "限男" in content
    if female_only:
        return ("confirmed" if gender == "男" else "compliant"), gender, "限女性", "限女性使用"
    if male_only:
        return ("confirmed" if gender == "女" else "compliant"), gender, "限男性", "限男性使用"
    return "needs_review", gender, None, "性别限定方向未知"


def _eval_repeat(enc, mi_code, surcharge_types):  # 见"执行阶段加固"：传入该码的 surcharge_type 集合
    if 2 in (surcharge_types or []):
        return "needs_review", None, None, "项目含加收变体(surcharge_type=2)，加收项不计入重复/频次且无法从费用行区分基础/加收，需人工核对"
    counts = patient_db.daily_count(enc, mi_code)
    over = {d: c for d, c in counts.items() if c > 1}
    if over:
        d, c = max(over.items(), key=lambda kv: kv[1])
        return "confirmed", c, 1, f"{d} 当日收费 {c} 行"
    return "compliant", max(counts.values() or [0]), 1, "无单日重复"


def main() -> int:
    ctx = load_json(WORK_DIR / "audit_context.json", {})
    matches = load_json(WORK_DIR / "rule_matches.json", {})
    if ctx.get("source_kind") != "structured":
        write_json(WORK_DIR / "evaluations.json", {"items": [], "skipped": "non_structured"})
        return 0
    enc = open_ro(runtime_path_to_local(ctx["enc_db_path"]))
    gender = (ctx.get("demographics") or {}).get("gender")
    age = (ctx.get("demographics") or {}).get("age")

    out_items = []
    for it in matches.get("items", []):
        mi_code, surcharge = it["mi_code"], it.get("surcharge_type", 0)
        groups: dict[str, list] = defaultdict(list)
        for rule in it["rules"]:
            groups[rule["violation_type"]].append(rule)
        evals = []
        for vt, rules in groups.items():  # 按违规类型分组，避免同项目同类型多规则产生矛盾结论
            rep = rules[0]
            if vt in PRICE_TYPES:
                rule_id, status, obs, thr, detail = _eval_price_group(enc, rules, mi_code)
                layer = "deterministic"
            elif vt in GENDER_TYPES:
                status, obs, thr, detail = _eval_gender(rep, gender); rule_id = rep["id"]; layer = "deterministic"
            elif vt in AGE_TYPES:
                status, obs, thr, detail = "needs_review", age, None, "年龄阈值（如7周岁以下）需按规则解析，Phase 1 暂不实判"
                rule_id = rep["id"]; layer = "deferred"
            elif vt in REPEAT_FREQ_TYPES:
                status, obs, thr, detail = _eval_repeat(enc, mi_code, it.get("surcharge_types", [])); rule_id = rep["id"]; layer = "deterministic"
            else:
                status, obs, thr, detail = "needs_clinical_review", None, None, "需临床判断"; rule_id = rep["id"]; layer = "clinical"
            evals.append({"rule_id": rule_id, "violation_type": vt, "layer": layer, "status": status,
                          "observed": obs, "threshold": thr, "detail": detail,
                          "basis": rep.get("basis"), "rule_content": rep.get("rule_content")})
        out_items.append({"mi_code": mi_code, "item_name": it["item_name"], "evaluations": evals})

    write_json(WORK_DIR / "evaluations.json", {"items": out_items})
    print(f"wrote {WORK_DIR / 'evaluations.json'} items={len(out_items)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: 运行确认通过**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_evaluate -v`
Expected: PASS（7 个测试）

- [ ] **Step 5: 提交**

```bash
git add backend/app/data/skill_templates/yibao_appeal/scripts/evaluate_deterministic.py backend/tests/skill_templates/yibao_audit/test_evaluate.py
git commit -m "feat(yibao): add layered deterministic evaluation"
```

---

## Task 8: collect_evidence.py（结构化取证）

**Files:**
- Create: `backend/app/data/skill_templates/yibao_appeal/scripts/collect_evidence.py`
- Test: `backend/tests/skill_templates/yibao_audit/test_collect_evidence.py`

取证对象：`status ∈ {confirmed, needs_review, needs_clinical_review}` 的项（`compliant` 不取证）。

- [ ] **Step 1: 写失败测试**

```python
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _base import SkillTestCase

class TestCollectEvidence(SkillTestCase):
    def setUp(self):
        super().setUp()
        import resolve_context, match_rules, evaluate_deterministic
        resolve_context.main(); match_rules.main(); evaluate_deterministic.main()

    def test_collects_for_clinical_and_skips_compliant(self):
        import collect_evidence
        self.assertEqual(collect_evidence.main(), 0)
        data = json.loads((self.work / "evidence_candidates.json").read_text())
        by_code = {it["mi_code"]: it for it in data["items"]}
        self.assertIn("C-CLIN", by_code)            # 过度检查 → 取证
        self.assertNotIn("P-OK", by_code)            # 合规 → 不取证
        self.assertTrue(by_code["C-CLIN"]["candidates"][0]["evidence_id"])
        self.assertTrue(by_code["C-CLIN"]["candidates"][0]["excerpt"])
```

- [ ] **Step 2: 运行确认失败**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_collect_evidence -v`
Expected: FAIL（`ModuleNotFoundError: No module named 'collect_evidence'`）

- [ ] **Step 3: 实现 `collect_evidence.py`**

```python
#!/usr/bin/env python3
from __future__ import annotations
import patient_db
from appeal_utils import WORK_DIR, extract_keywords, load_json, open_ro, runtime_path_to_local, write_json

NEEDS_EVIDENCE = {"confirmed", "needs_review", "needs_clinical_review"}


def main() -> int:
    ctx = load_json(WORK_DIR / "audit_context.json", {})
    evals = load_json(WORK_DIR / "evaluations.json", {})
    if ctx.get("source_kind") != "structured":
        write_json(WORK_DIR / "evidence_candidates.json", {"items": [], "skipped": "non_structured"})
        return 0
    enc = open_ro(runtime_path_to_local(ctx["enc_db_path"]))

    out = []
    for it in evals.get("items", []):
        need = [e for e in it["evaluations"] if e["status"] in NEEDS_EVIDENCE]
        if not need:
            continue
        rows = patient_db.evidence_for_item(enc, it["mi_code"], extract_keywords(it["item_name"]), limit=20)
        candidates = [{
            "evidence_id": r["evidence_id"],
            "evidence_type": r["chunk_type"],
            "location": f"{r['source_table']}:{r['evidence_id']}",
            "excerpt": (r["chunk_text"] or "")[:500],
        } for r in rows]
        out.append({
            "mi_code": it["mi_code"], "item_name": it["item_name"],
            "violation_types": sorted({e["violation_type"] for e in need}),
            "candidates": candidates,
        })
    write_json(WORK_DIR / "evidence_candidates.json", {"items": out})
    print(f"wrote {WORK_DIR / 'evidence_candidates.json'} items={len(out)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: 运行确认通过**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_collect_evidence -v`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add backend/app/data/skill_templates/yibao_appeal/scripts/collect_evidence.py backend/tests/skill_templates/yibao_audit/test_collect_evidence.py
git commit -m "feat(yibao): add structured evidence collection"
```

---

## Task 9: validate_result.py（evidence_id 绑定 + 逐字 + 数字复算）

**Files:**
- Create: `backend/app/data/skill_templates/yibao_appeal/scripts/validate_result.py`
- Test: `backend/tests/skill_templates/yibao_audit/test_validate_result.py`

`/output/audit_result.json`（模型产出）schema：
```json
{"mode":"self_audit","findings":[
  {"item_id":"X1","mi_code":"P-OVER","violation_type":"医疗服务项目限定单价收费",
   "support_status":"confirmed_violation",
   "rule_id":"R-POVER","basis":"依据A",
   "observed":300.0,"threshold":240.0,
   "evidence":[{"evidence_id":"EV-FEE-FX-POVER","excerpt":"...来自该evidence的chunk_text原文...","location":"..."}],
   "reasoning":"...","suggested_argument":"..."}]}
```
校验四关（**双重可溯 = 规则依据 + 患者事实**）：① `support_status` 合法、非 `insufficient_info`/`compliant` 须 ≥1 患者证据；② 每条 `excerpt` 必须逐字（去空格）命中**其声明 `evidence_id` 对应的 chunk_text**（绑定校验，非全局 blob），且 evidence_id 真实存在；③ **规则证据绑定**：`confirmed_violation` 必须带 `rule_id` 且该 rule_id 在 `medical_item_rule` 中真实存在（如带 `basis` 则须与该规则 basis 一致）；④ **数字复算**：限价类要求 `peak/over` 存在且 observed/threshold 与 db 复算一致；重复类要求 `peak>1 且 observed==peak 且 threshold==1`。

- [ ] **Step 1: 写失败测试**

```python
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _base import SkillTestCase

class TestValidate(SkillTestCase):
    def setUp(self):
        super().setUp()
        import resolve_context; resolve_context.main()

    def _write(self, findings):
        (self.output / "audit_result.json").write_text(
            json.dumps({"mode": "self_audit", "findings": findings}, ensure_ascii=False))

    def test_bound_real_excerpt_passes(self):
        self._write([{"item_id": "X1", "mi_code": "C-CLIN", "violation_type": "过度检查",
                      "support_status": "needs_clinical_review",
                      "evidence": [{"evidence_id": "EV-NOTE-FX-CRP",
                                    "excerpt": "无感染或炎症性疾病普查指征"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 0)

    def test_excerpt_from_wrong_evidence_id_blocked(self):
        # excerpt 文本真实存在，但绑定到不含该文本的 evidence_id
        self._write([{"item_id": "X1", "mi_code": "C-CLIN", "violation_type": "过度检查",
                      "support_status": "strong_support",
                      "evidence": [{"evidence_id": "EV-FEE-FX-RDUP",
                                    "excerpt": "无感染或炎症性疾病普查指征"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "excerpt_not_in_bound_evidence" for e in v["errors"]))

    def test_fabricated_excerpt_blocked(self):
        self._write([{"item_id": "X1", "mi_code": "C-CLIN", "support_status": "strong_support",
                      "evidence": [{"evidence_id": "EV-NOTE-FX-CRP", "excerpt": "完全伪造的不存在文本ZZZ"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 1)

    def test_confirmed_price_passes(self):
        self._write([{"item_id": "X1", "mi_code": "P-OVER", "violation_type": "医疗服务项目限定单价收费",
                      "support_status": "confirmed_violation", "rule_id": "R-POVER", "basis": "依据A",
                      "observed": 300.0, "threshold": 240.0,
                      "evidence": [{"evidence_id": "EV-FEE-FX-POVER", "excerpt": "超限检查项目"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 0)

    def test_numeric_recompute_mismatch_blocked(self):
        # rule_id 正确，但 observed 与 db 复算不一致
        self._write([{"item_id": "X1", "mi_code": "P-OVER", "violation_type": "医疗服务项目限定单价收费",
                      "support_status": "confirmed_violation", "rule_id": "R-POVER",
                      "observed": 999.0, "threshold": 240.0,
                      "evidence": [{"evidence_id": "EV-FEE-FX-POVER", "excerpt": "超限检查项目"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "numeric_claim_mismatch" for e in v["errors"]))

    def test_confirmed_missing_or_unknown_rule_id_blocked(self):
        # 无 rule_id
        self._write([{"item_id": "X1", "mi_code": "P-OVER", "violation_type": "医疗服务项目限定单价收费",
                      "support_status": "confirmed_violation", "observed": 300.0, "threshold": 240.0,
                      "evidence": [{"evidence_id": "EV-FEE-FX-POVER", "excerpt": "超限检查项目"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "rule_id_required" for e in v["errors"]))
        # rule_id 不存在（main 每次重读文件，可直接再调）
        self._write([{"item_id": "X2", "mi_code": "P-OVER", "violation_type": "医疗服务项目限定单价收费",
                      "support_status": "confirmed_violation", "rule_id": "NOPE", "observed": 300.0, "threshold": 240.0,
                      "evidence": [{"evidence_id": "EV-FEE-FX-POVER", "excerpt": "超限检查项目"}]}])
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "rule_id_not_found" for e in v["errors"]))

    def test_multi_threshold_confirmed_rejected(self):
        # P-MULTI 同类双阈值(4/8.4)歧义 → validate 也 fail-closed：即便挑低阈值兄弟规则 R-PM-A 也拒绝 confirmed
        self._write([{"item_id": "X1", "mi_code": "P-MULTI", "violation_type": "医疗服务项目限定单价收费",
                      "support_status": "confirmed_violation", "rule_id": "R-PM-A",
                      "observed": 6.0, "threshold": 4.0,
                      "evidence": [{"evidence_id": "EV-FEE-FX-MULTI", "excerpt": "多阈值项目"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "numeric_claim_mismatch" and e.get("reason") == "ambiguous_or_implicit_limit"
                            for e in v["errors"]))

    def test_gender_confirmed_recomputed_passes(self):
        # 限女性 G-FEM、患者男 → 性别违规成立；validate 复算性别应通过
        self._write([{"item_id": "X1", "mi_code": "G-FEM", "violation_type": "医疗服务项目限性别使用",
                      "support_status": "confirmed_violation", "rule_id": "R-GFEM",
                      "evidence": [{"evidence_id": "EV-NOTE-FX-SEX", "excerpt": "男性患者，产前常规检查与病情不符"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 0)

    def test_clinical_type_cannot_be_confirmed(self):
        # 过度检查 不在可复算集 → confirmed 被拒
        self._write([{"item_id": "X1", "mi_code": "C-CLIN", "violation_type": "过度检查",
                      "support_status": "confirmed_violation", "rule_id": "R-CLIN",
                      "evidence": [{"evidence_id": "EV-NOTE-FX-CRP", "excerpt": "无感染或炎症性疾病普查指征"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "confirmed_not_recomputable" for e in v["errors"]))
```

- [ ] **Step 2: 运行确认失败**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_validate_result -v`
Expected: FAIL（`ModuleNotFoundError: No module named 'validate_result'`）

- [ ] **Step 3: 实现 `validate_result.py`**

```python
#!/usr/bin/env python3
from __future__ import annotations
import evaluate_deterministic as ev  # 复用类型集与 _eval_gender，保持单一真源
import patient_db
import rule_db
from appeal_utils import (OUTPUT_DIR, RULE_DB_PATH, WORK_DIR, compact_space, load_json,
                          open_ro, parse_price_limit, runtime_path_to_local, to_float, write_json)

ALLOWED = {"strong_support", "partial_support", "insufficient_info", "risk_for_appeal",
           "needs_clinical_review", "confirmed_violation", "compliant"}
NO_EVIDENCE_OK = {"insufficient_info", "compliant"}
# 仅这些类型可独立复算，confirmed_violation 必须属于其中（design §10.2）；年龄类已降级，不在内
RECOMPUTABLE = ev.PRICE_TYPES | ev.REPEAT_FREQ_TYPES | ev.GENDER_TYPES


def _evidence_text_map(enc):
    """同一 evidence_id 可能对应多个 chunk（schema 只建索引非唯一），聚合拼接其文本。"""
    acc: dict[str, list[str]] = {}
    for r in enc.execute("SELECT evidence_id, chunk_text FROM evidence_chunk"):
        acc.setdefault(r["evidence_id"], []).append(r["chunk_text"] or "")
    return {eid: "".join(texts) for eid, texts in acc.items()}


def _rule_row(conn_rule, rule_id):
    row = conn_rule.execute(
        "SELECT id, medical_item_code, violation_type, rule_content, basis "
        "FROM medical_item_rule WHERE id = ? AND status = 1", (str(rule_id),)
    ).fetchone()
    return dict(row) if row else None


def _recompute(enc, conn_rule, region, f, rule_row, gender):
    """返回 (ok, msg)。必须用 finding 声明的精确 rule_row（非按 violation_type 取第一条）。"""
    vt, mi = f.get("violation_type"), f.get("mi_code")
    if rule_row.get("medical_item_code") != mi or rule_row.get("violation_type") != vt:
        return False, "rule_mismatch"  # 声明的 rule_id 与项目/违规类型不一致
    if vt in ev.PRICE_TYPES:
        # fail-closed：与 evaluate 同口径——仅显式"限价N元"，且同 (mi_code,vt) 阈值唯一才可 confirmed
        price_rules = [r for r in rule_db.applicable_rules(conn_rule, mi, region) if r["violation_type"] == vt]
        limits = {parse_price_limit(r.get("rule_content")) for r in price_rules}
        if None in limits or len(limits) != 1:
            return False, "ambiguous_or_implicit_limit"
        limit = limits.pop()
        over = patient_db.over_limit_lines(enc, mi, limit)
        if not over:
            return False, "no_over_limit_line"
        obs = to_float(f.get("observed"))
        return (obs == over[0]["unit_price"] and to_float(f.get("threshold")) == limit), "price"
    if vt in ev.REPEAT_FREQ_TYPES:
        counts = patient_db.daily_count(enc, mi)
        peak = max(counts.values() or [0])
        ok = peak > 1 and to_float(f.get("observed")) == peak and to_float(f.get("threshold")) == 1
        return ok, "repeat"
    if vt in ev.GENDER_TYPES:
        return ev._eval_gender(rule_row, gender)[0] == "confirmed", "gender"
    return False, "not_recomputable"


def main() -> int:
    payload = load_json(OUTPUT_DIR / "audit_result.json", None)
    ctx = load_json(WORK_DIR / "audit_context.json", {})
    if not isinstance(payload, dict):
        write_json(WORK_DIR / "validation.json", {"valid": False, "errors": [{"code": "result_not_json"}]})
        return 1
    enc = open_ro(runtime_path_to_local(ctx["enc_db_path"]))
    conn_rule = open_ro(RULE_DB_PATH)
    region = ctx.get("region")
    gender = (ctx.get("demographics") or {}).get("gender")
    ev_text = _evidence_text_map(enc)

    errors = []
    findings = payload.get("findings") if isinstance(payload.get("findings"), list) else []
    if not findings:
        errors.append({"code": "findings_missing"})
    for idx, f in enumerate(findings):
        fid = str(f.get("item_id") or f"index_{idx}")
        support = str(f.get("support_status") or "")
        if support not in ALLOWED:
            errors.append({"code": "support_status_invalid", "item_id": fid, "value": support})
        evidence = f.get("evidence") if isinstance(f.get("evidence"), list) else []
        if support not in NO_EVIDENCE_OK and not evidence:
            errors.append({"code": "evidence_required", "item_id": fid})
        for j, ev_item in enumerate(evidence):  # ev_item，避免与 `import ... as ev` 模块别名冲突
            eid = str((ev_item or {}).get("evidence_id") or "")
            excerpt = compact_space(str((ev_item or {}).get("excerpt") or ""))
            if eid not in ev_text:
                errors.append({"code": "evidence_id_not_found", "item_id": fid, "index": j, "evidence_id": eid})
            elif not excerpt:
                errors.append({"code": "excerpt_missing", "item_id": fid, "index": j})
            elif excerpt not in compact_space(ev_text[eid]):
                errors.append({"code": "excerpt_not_in_bound_evidence", "item_id": fid, "index": j,
                               "excerpt": str(ev_item.get("excerpt"))[:120]})
        if support == "confirmed_violation":
            vt = str(f.get("violation_type") or "")
            rule_id = str(f.get("rule_id") or "")
            rule_row = _rule_row(conn_rule, rule_id) if rule_id else None
            if vt not in RECOMPUTABLE:
                errors.append({"code": "confirmed_not_recomputable", "item_id": fid, "violation_type": vt})
            elif not rule_id:
                errors.append({"code": "rule_id_required", "item_id": fid})
            elif rule_row is None:
                errors.append({"code": "rule_id_not_found", "item_id": fid, "rule_id": rule_id})
            else:
                if f.get("basis") and compact_space(str(f.get("basis"))) not in compact_space(str(rule_row.get("basis") or "")):
                    errors.append({"code": "basis_mismatch", "item_id": fid, "rule_id": rule_id})
                ok, why = _recompute(enc, conn_rule, region, f, rule_row, gender)
                if not ok:
                    errors.append({"code": "numeric_claim_mismatch", "item_id": fid, "reason": why})

    result = {"valid": not errors, "errors": errors}
    write_json(WORK_DIR / "validation.json", result)
    print(f"wrote {WORK_DIR / 'validation.json'} valid={result['valid']}")
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: 运行确认通过**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_validate_result -v`
Expected: PASS（9 个测试）

- [ ] **Step 5: 提交**

```bash
git add backend/app/data/skill_templates/yibao_appeal/scripts/validate_result.py backend/tests/skill_templates/yibao_audit/test_validate_result.py
git commit -m "feat(yibao): add bound evidence + numeric recompute validation"
```

---

## Task 10: assemble_self_audit_report.py（新文件，不改 legacy）

**Files:**
- Create: `backend/app/data/skill_templates/yibao_appeal/scripts/assemble_self_audit_report.py`
- Test: `backend/tests/skill_templates/yibao_audit/test_assemble.py`

- [ ] **Step 1: 写失败测试**

```python
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _base import SkillTestCase

class TestAssemble(SkillTestCase):
    def _setup_result(self, valid=True):
        (self.work / "validation.json").write_text(json.dumps({"valid": valid, "errors": []}))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "self_audit", "findings": [
                {"item_id": "X1", "mi_code": "P-OVER", "item_name": "超限检查项目",
                 "violation_type": "医疗服务项目限定单价收费", "support_status": "confirmed_violation",
                 "rule_id": "R-POVER", "basis": "依据A", "observed": 300.0, "threshold": 240.0,
                 "evidence": [{"evidence_id": "EV-FEE-FX-POVER", "excerpt": "费用；超限检查项目", "location": "fee_item"}],
                 "reasoning": "单价 300 超限价 240", "suggested_argument": "建议核减至限价"}]}, ensure_ascii=False))

    def test_report_generated(self):
        self._setup_result()
        import assemble_self_audit_report
        self.assertEqual(assemble_self_audit_report.main(), 0)
        report = (self.output / "医保自查报告.md").read_text()
        self.assertIn("超限检查项目", report)
        self.assertIn("confirmed_violation", report)
        self.assertIn("R-POVER", report)   # 规则依据须展示
        self.assertIn("依据A", report)

    def test_invalid_refuses(self):
        self._setup_result(valid=False)
        import assemble_self_audit_report
        self.assertEqual(assemble_self_audit_report.main(), 1)
        self.assertFalse((self.output / "医保自查报告.md").exists())
```

- [ ] **Step 2: 运行确认失败**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_assemble -v`
Expected: FAIL（`ModuleNotFoundError: No module named 'assemble_self_audit_report'`）

- [ ] **Step 3: 实现 `assemble_self_audit_report.py`**

```python
#!/usr/bin/env python3
from __future__ import annotations
from appeal_utils import OUTPUT_DIR, WORK_DIR, load_json

REPORT = "医保自查报告.md"


def esc(v) -> str:
    return str(v or "").replace("\n", " ").strip()


def main() -> int:
    if load_json(WORK_DIR / "validation.json", {}).get("valid") is not True:
        print("validation.json not valid; refusing to assemble report")
        return 1
    data = load_json(OUTPUT_DIR / "audit_result.json", {})
    findings = data.get("findings") or []
    groups: dict[str, list] = {}
    for f in findings:
        groups.setdefault(esc(f.get("support_status")), []).append(f)

    lines = ["# 医保自查报告", "", "> 结构与证据校验：通过", "", "## 一、核验结果汇总", ""]
    for status, items in groups.items():
        lines += [f"### {status}（{len(items)} 项）", "",
                  "| 项目 | mi_code | 违规类型 | 规则ID | 实测 | 阈值 | 说明 |",
                  "| --- | --- | --- | --- | --- | --- | --- |"]
        for f in items:
            lines.append("| " + " | ".join(esc(f.get(k)) for k in
                         ("item_name", "mi_code", "violation_type", "rule_id", "observed", "threshold", "reasoning")) + " |")
        lines.append("")
    lines += ["## 二、规则依据与患者事实证据", ""]
    for f in findings:
        lines += [f"### {esc(f.get('item_id'))} {esc(f.get('item_name'))}", "",
                  f"- 规则依据：{esc(f.get('rule_id'))} ｜ {esc(f.get('basis'))}", "",
                  "| 患者证据ID | 位置 | 原文摘录 |", "| --- | --- | --- |"]
        for ev in f.get("evidence") or []:
            lines.append(f"| {esc(ev.get('evidence_id'))} | {esc(ev.get('location'))} | {esc(ev.get('excerpt')).replace('|',' ')} |")
        lines.append("")
    lines += ["## 三、建议与人工复核", ""]
    for f in findings:
        lines.append(f"- {esc(f.get('item_name'))}：{esc(f.get('suggested_argument'))}")
    lines.append("")
    (OUTPUT_DIR / REPORT).write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {OUTPUT_DIR / REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: 运行确认通过**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_assemble -v`
Expected: PASS（2 个测试）

- [ ] **Step 5: 提交**

```bash
git add backend/app/data/skill_templates/yibao_appeal/scripts/assemble_self_audit_report.py backend/tests/skill_templates/yibao_audit/test_assemble.py
git commit -m "feat(yibao): add self-audit report assembly"
```

---

## Task 11: SKILL.md 更新（增自查流程，保留 legacy）+ 端到端冒烟 + 真实数据 sanity

**Files:**
- Modify: `backend/app/data/skill_templates/yibao_appeal/SKILL.md`
- Test: `backend/tests/skill_templates/yibao_audit/test_pipeline_smoke.py`、`test_real_data_sanity.py`

- [ ] **Step 1: 写端到端冒烟测试 + 真实数据 sanity（缺数据则 skip）**

```python
# test_pipeline_smoke.py
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _base import SkillTestCase

class TestPipelineSmoke(SkillTestCase):
    def test_full_pipeline_until_evidence(self):
        import resolve_context, match_rules, evaluate_deterministic, collect_evidence
        self.assertEqual(resolve_context.main(), 0)
        self.assertEqual(match_rules.main(), 0)
        self.assertEqual(evaluate_deterministic.main(), 0)
        self.assertEqual(collect_evidence.main(), 0)
        ec = json.loads((self.work / "evidence_candidates.json").read_text())
        self.assertGreaterEqual(len(ec["items"]), 1)

    def test_min_e2e_validate_then_assemble(self):
        # 最小确定性闭环：审计结果 → validate_result → assemble_self_audit_report
        import resolve_context, validate_result, assemble_self_audit_report
        resolve_context.main()
        (self.output / "audit_result.json").write_text(json.dumps({"mode": "self_audit", "findings": [
            {"item_id": "X1", "mi_code": "P-OVER", "item_name": "超限检查项目",
             "violation_type": "医疗服务项目限定单价收费", "support_status": "confirmed_violation",
             "rule_id": "R-POVER", "basis": "依据A", "observed": 300.0, "threshold": 240.0,
             "evidence": [{"evidence_id": "EV-FEE-FX-POVER", "excerpt": "超限检查项目", "location": "fee_item"}],
             "reasoning": "单价 300 超限价 240", "suggested_argument": "建议核减至限价"}]}, ensure_ascii=False))
        self.assertEqual(validate_result.main(), 0)
        self.assertEqual(assemble_self_audit_report.main(), 0)
        self.assertTrue((self.output / "医保自查报告.md").exists())
```

```python
# test_real_data_sanity.py  —— 指向本地 docs/yibao（不提交），缺失则 skip
import os, sys, json, shutil, tempfile, unittest
from pathlib import Path
REPO = Path(__file__).resolve().parents[4]
SCRIPTS = REPO / "backend/app/data/skill_templates/yibao_appeal/scripts"
ENC = REPO / "docs/yibao/ENC-IP-ZY0010000016511.sqlite"
RULE = REPO / "docs/yibao/rule_export.db"
sys.path.insert(0, str(SCRIPTS))

@unittest.skipUnless(ENC.exists() and RULE.exists(), "本地真实数据缺失，跳过 sanity")
class TestRealDataSanity(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        self.tmp = Path(tempfile.mkdtemp())
        for d in ("input", "work", "output"):
            (self.tmp / d).mkdir()
        shutil.copy(ENC, self.tmp / "input" / ENC.name)
        os.environ.update({"APPEAL_INPUT_DIR": str(self.tmp/"input"), "APPEAL_WORK_DIR": str(self.tmp/"work"),
                           "APPEAL_OUTPUT_DIR": str(self.tmp/"output"), "APPEAL_RULE_DB": str(RULE), "APPEAL_REGION": "371500"})
        for m in ["appeal_utils","patient_db","rule_db","resolve_context","match_rules","evaluate_deterministic"]:
            sys.modules.pop(m, None)

    def tearDown(self):
        os.environ.clear(); os.environ.update(self._env); shutil.rmtree(self.tmp, ignore_errors=True)

    def test_caixin_compliant_and_daily_count(self):
        import appeal_utils, patient_db, resolve_context, match_rules, evaluate_deterministic
        resolve_context.main(); match_rules.main(); evaluate_deterministic.main()
        conn = appeal_utils.open_ro(ENC)
        self.assertEqual(patient_db.daily_count(conn, "120300001").get("2026-03-31"), 24)  # 非 48
        data = json.loads((self.tmp/"work"/"evaluations.json").read_text())
        evs = {(it["mi_code"], e["violation_type"]): e for it in data["items"] for e in it["evaluations"]}
        self.assertEqual(evs[("012302030020000", "医疗服务项目限定单价收费")]["status"], "compliant")
```

```python
# test_legacy_regression.py  —— 证明 legacy 文本申诉链路未被破坏
import os, sys, shutil, tempfile, unittest
from pathlib import Path
SCRIPTS = Path(__file__).resolve().parents[4] / "backend/app/data/skill_templates/yibao_appeal/scripts"
sys.path.insert(0, str(SCRIPTS))

class TestLegacyRegression(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        self.tmp = Path(tempfile.mkdtemp())
        for d in ("input", "work", "output"):
            (self.tmp / d).mkdir()
        (self.tmp / "input" / "违规通知.txt").write_text("医保违规：某项目超范围收费，不予支付。", encoding="utf-8")
        (self.tmp / "input" / "case.parsed.txt").write_text(
            "入院记录\n现病史：患者诉不适。\n医嘱：某项目。\n诊断：待查。", encoding="utf-8")
        os.environ.update({"APPEAL_INPUT_DIR": str(self.tmp/"input"), "APPEAL_WORK_DIR": str(self.tmp/"work"),
                           "APPEAL_OUTPUT_DIR": str(self.tmp/"output")})
        for m in ["appeal_utils", "scan_inputs", "parse_notice", "index_case_text", "search_evidence"]:
            sys.modules.pop(m, None)

    def tearDown(self):
        os.environ.clear(); os.environ.update(self._env); shutil.rmtree(self.tmp, ignore_errors=True)

    def test_legacy_chain_runs(self):
        import scan_inputs, parse_notice, index_case_text, search_evidence
        self.assertEqual(scan_inputs.main(), 0)
        self.assertEqual(parse_notice.main(), 0)
        self.assertEqual(index_case_text.main(), 0)
        self.assertEqual(search_evidence.main(), 0)
        self.assertTrue((self.tmp / "work" / "evidence_candidates.json").exists())
```

- [ ] **Step 2: 运行确认通过**（脚本已就绪）

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.skill_templates.yibao_audit.test_pipeline_smoke backend.tests.skill_templates.yibao_audit.test_legacy_regression backend.tests.skill_templates.yibao_audit.test_real_data_sanity -v`
Expected: smoke + legacy PASS；sanity 在本地有真实数据时 PASS、否则 skip

- [ ] **Step 3: 更新 `SKILL.md`**（在现有 frontmatter 与说明基础上，新增结构化自查流程；保留 legacy 申诉脚本说明）

```markdown
## 流程分流（先判断输入）

- **上传了 `ENC-*.sqlite` 就诊数据包** → 走「结构化自查流程」（下方）。
- **没有 sqlite、只有病历 PDF/文本 + 违规通知** → 走 legacy「文本申诉流程」（`scan_inputs.py` → `parse_notice.py` → `index_case_text.py` → `search_evidence.py` → 模型 → `validate_appeal_basis.py` → `assemble_report.py`），该链路保持可用，待 Phase 2 文本源迁移后整合。

## 结构化自查流程（推荐，需上传 ENC-*.sqlite 就诊数据包）

1. `python3 /skill/scripts/resolve_context.py`
2. `python3 /skill/scripts/match_rules.py`
3. `python3 /skill/scripts/evaluate_deterministic.py`
4. `python3 /skill/scripts/collect_evidence.py`
5. 模型读取 `/work/*.json` 形成 `/output/audit_result.json`
6. `python3 /skill/scripts/validate_result.py`
7. 校验通过后 `python3 /skill/scripts/assemble_self_audit_report.py`

约束：仅结构化源支持确定性实判；临床类（过度检查/虚记/限适应症等）只预警、需人工复核；
非 `insufficient_info`/`compliant` 结论必须 ≥1 条原文证据，excerpt 须来自其声明 evidence_id 的原文。

> legacy 文本申诉流程（`scan_inputs`→`parse_notice`→…）保留可用，待 Phase 2 文本源迁移后整合。
```

- [ ] **Step 4: 运行全部新测试确认通过**

Run: `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest discover -s backend/tests/skill_templates/yibao_audit -p 'test_*.py' -v`
Expected: 全部 PASS（真实数据 sanity 视本地数据 PASS/skip）

- [ ] **Step 5: 提交**

```bash
git add backend/app/data/skill_templates/yibao_appeal/SKILL.md backend/tests/skill_templates/yibao_audit/test_pipeline_smoke.py backend/tests/skill_templates/yibao_audit/test_legacy_regression.py backend/tests/skill_templates/yibao_audit/test_real_data_sanity.py
git commit -m "feat(yibao): self-audit pipeline entry in SKILL.md + smoke/legacy/sanity tests"
```

---

## 后续阶段（单独 plan）

- **Phase 2**：文本源适配（`text_source`，复活 PDF chunk+关键词）、`resolve_context` 文本分支与能力降级、`parse_notice` 对接 `rule_matches`（对账）、appeal/reconciliation 报告模板、完整 mode contract（用户可覆盖 mode）。
- **Phase 3**：药品规则（`drug_rule` 去版本后缀匹配）。
- **部署 plan**：`rule_export.db` 入 bundle、发布版本、`runtime_status=ready`、外部 API 是否收 sqlite、真实 `/skill` 沙箱端到端 smoke。

---

## 执行阶段加固（实现 + 终审，supersedes 上文相关 frozen 代码块）

实现已完成（分支 `feat/yibao-self-audit-mvp`，11 个 TDD 提交 + 1 个加固提交，全程未删/未改 legacy 脚本）。执行与终审中相对上文 frozen 计划的增量：

1. **`validate_result` 变量名修正**：`import evaluate_deterministic as ev` 与证据循环变量 `ev` 冲突 → 循环变量改 `ev_item`（已回填上文 Task 9 代码块）。
2. **加收项 fail-closed 加固（终审 Issue 1/2）**：原 frozen 的 `_eval_repeat` 仅 `surcharge_type==2 → compliant`，而 `validate` 完全不查加收 → 存在 confirmed 重复绕过 validate 的漏洞；且真实库同一 `item_code` 常混合加收/基础变体、患者费用行无法区分。改为 fail-closed：
   - 新增 `rule_db.surcharge_types(conn, mi_code) -> set[int]`；
   - `match_rules` 每项附 `surcharge_types`（排序 list，JSON 安全）；
   - `evaluate._eval_repeat(enc, mi_code, surcharge_types)`：`2 ∈ 集合 → needs_review`（已回填上文）；
   - `validate_result._recompute` 重复分支：`2 ∈ rule_db.surcharge_types(conn_rule, mi) → (False, "surcharge_present_needs_review")` 拒绝 confirmed；
   - 契约见 design §7.6、§10.7。
3. **fixture 新增 `S-ADDON`**（medical_item surcharge_type=2 + 一天内重复收费规则 R-ADDON + 同日 2 行费用），新增测试：evaluate `S-ADDON 重复→needs_review`、validate `S-ADDON confirmed 重复→拒绝`。
4. **PHI/二进制保护**：`.gitignore` 增加 `docs/yibao/*.sqlite`、`docs/yibao/*.db`（终审 Issue 3）；`_base.py` 移除未用 `import importlib`。
5. **最终测试计数**（覆盖上文各 Step「N 个测试」声明的差异）：fixture 项目码 **8**（+S-ADDON）、`test_evaluate` **8**、`test_validate_result` **10**、`test_match_rules` matched_item_count **8**；全套 `unittest discover` 共 **40** 测试全绿，真实数据 sanity（`docs/yibao` 本地存在）实跑通过（彩超 240=compliant、`120300001` 当日 24）。

## 自检（Self-Review）

- **Spec 覆盖**：§3 self_audit→Task5；§4 七步→Task5-10；§5 分层矩阵→Task7（fixture 七项目码全覆盖：合规/超限/性别/重复/临床/兄弟阈值歧义/年龄降级）；§6 证据铁律（**双重可溯**：患者 evidence_id 绑定逐字 + 规则 rule_id 存在性/basis 绑定 + 数字复算）→Task9（限价复算 + 重复要求 `peak>1 且 observed==peak 且 threshold==1`）；报告同时展示规则依据与患者证据→Task10；§7 风险（加收剔除→Task7 `_eval_repeat`；地区并取→`applicable_rules`；item_code 非唯一→`item_meta` 确定性 + `status=1` + 计数不 JOIN；频次语义→`daily_count`；PHI→脱敏 fixture）。**有意延后**：文本源/appeal/对账/药品/发布（Phase 2/3/部署 plan，已显式标注）。
- **不破 legacy 验证**：Task11 `test_legacy_regression` 跑通 `scan_inputs→parse_notice→index_case_text→search_evidence`；SKILL.md 明确"无 sqlite→走 legacy 文本申诉"分流。
- **codex round 2 处置**：design 加执行口径覆盖块；Task2 删无用 import + fixture 文案改"最小兼容 schema"；新增规则证据绑定与 repeat 严格复算；item_meta 加 status；SKILL.md 分流 + legacy 回归 smoke。
- **codex round 3 处置**：① Python——脚本均带 `from __future__ import annotations`（实测 3.9.6 下 PEP604 注解正常，非 SyntaxError），测试统一钉 **venv 3.11**；② **`validate._recompute` 改用精确 `rule_id` 绑定的规则**（校验 medical_item_code/violation_type 对齐 + 用该规则的限价），fixture 新增 `P-MULTI` 同项目同违规类型双阈值（4/8.4）+ 两个针对性测试（错选兄弟规则被拦、正确规则通过）；③ design §8 fixture 文案统一"最小兼容 schema"；④ Task11 补 validate→assemble 最小闭环测试；⑤ `_evidence_text_map` 按 evidence_id 聚合多 chunk。
- **codex round 4 处置**（均经真实库核实：431 组多规则、226 限价多规则码、超标准收费=日累计语义）：① **evaluate 也修兄弟规则**——按 violation_type 分组，限价阈值歧义（多价格变体）→ `needs_review`，禁止矛盾的 confirmed+compliant（design §10.1）；② **`超标准收费` 移出确定性**（日累计/科室/加收语义）→ `needs_clinical_review`（design §10.3）；③ **validate 复算 gender/age**（复用 `ev._eval_gender/_eval_age`），并限制 `confirmed_violation` 仅限可复算类型，其余 `confirmed_not_recomputable` 拒绝（design §10.2）；④ `applicable_rules` 加稳定 `ORDER BY`；⑤ 测试命令显式 `backend/.venv/bin/python`；⑥ design 清除残留标签，新增 §10 规则适用性 contract。（其中 gender/age 复算与计数于 round 5 再调整，见下。）
- **codex round 5 处置**（经真实库核实：儿童规则=“仅适用于7周岁以下”等、非 18 岁）：① **validate 与 evaluate 同等 fail-closed**——删除"正确兄弟规则通过"测试，改为"多阈值即便挑低阈值也拒绝 confirmed"（reason `ambiguous_or_implicit_limit`）；validate 限价复算改为**重算同 (mi_code,vt) 全部显式限价、唯一才放行**（design §10.6）；② **年龄类降级 `needs_review`、不硬编码 18**（design §10.4），移除 `_eval_age`，validate `RECOMPUTABLE` 去掉 AGE，新增 fixture `A-CHILD` + 降级测试；③ **限价仅取显式"限价N元"**，无显式→needs_review（design §10.5），evaluate 不再开规则库连接（rule_content 随 match_rules 已带）；④ design 组件表"替代"改标 [Phase 2]；⑤ 清 plan 尾残留标签。最终计数：evaluate 7 / validate 9，fixture 7 个项目码（含 P-MULTI 兄弟阈值、A-CHILD 年龄降级）。
- **占位符扫描**：无 TBD/TODO；所有 code step 给出完整代码。
- **类型/命名一致性**：`open_ro`/`find_enc_sqlite`/`RULE_DB_PATH`/`DEFAULT_REGION`/`NATIONAL_REGION`（Task1）；`applicable_rules`/`item_meta(conn,mi,region)`/`price_limit_for(rule,conn,mi,region)`（Task3）；`get_demographics`/`iter_billed_items`/`daily_count`/`over_limit_lines`/`evidence_for_item`（Task4）—— Task6/7/9 引用一致；JSON 文件名 `audit_context.json`/`rule_matches.json`/`evaluations.json`/`evidence_candidates.json`/`audit_result.json`/`validation.json` 全程一致；`support_status` 枚举（Task9）与报告分组（Task10）一致；report 文件名 `医保自查报告.md` 一致。
- **真实/可控断言**：fixture 断言完全可控（240==240 compliant、300>240 confirmed、男+限女 confirmed、同日3次 confirmed、过度检查 needs_clinical_review）；真实数据 sanity 断言（120300001 当日 24、彩超 compliant）来自本会话已执行查询，且置于可 skip 的本地测试，避免 PHI 入仓。
- **不删 legacy**：未出现 `git rm`；新增脚本独立命名，`assemble_self_audit_report.py` 不覆盖 `assemble_report.py`。
