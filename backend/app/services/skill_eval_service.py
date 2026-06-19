"""Skill Eval Loop service — automated testing, grading, feedback, and LLM improvement.

Provides the full eval lifecycle:
  1. Test case management (CRUD with soft delete)
  2. Eval iteration execution (parallel with/without-skill comparison)
  3. LLM-based grading (assertion-level pass/fail)
  4. User feedback collection
  5. LLM-driven prompt improvement → new skill version
"""
from __future__ import annotations

import json as _json
import logging
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Optional

from app.core.database import dumps_json, execute, fetch_all, fetch_one, get_conn, utc_now_iso
from app.services.tool_runtime.case_context_snapshot import normalize_eval_case_context_snapshot

logger = logging.getLogger(__name__)

# Independent executor — does not compete with user task _EXECUTOR (max_workers=4)
_EVAL_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="skill-eval")

_MAX_ACTIVE_CASES = 20

# ─── Grader / Improver prompts ───────────────────────────────────────

GRADER_SYSTEM_PROMPT = """你是一个评分器。给定一组断言（assertions）和一段实际输出，
逐条判断每个断言是否通过。

规则：
- PASS：输出中有明确证据支持该断言
- FAIL：无证据，或证据与断言矛盾
- 给出具体的 evidence（引用原文）
- 不要部分通过，每个断言非 PASS 即 FAIL

输出格式（严格 JSON，不要包含 markdown 代码块标记）：
{
  "results": [
    {"text": "断言原文", "passed": true, "evidence": "引用的证据"}
  ]
}
"""

IMPROVER_SYSTEM_PROMPT = """你是一个 Skill 优化专家。根据测试结果和用户反馈，改进 Skill 的 prompt。

当前 prompt：
{current_prompt}

测试结果摘要（with_skill vs baseline）：
{test_summary}

用户反馈：
{feedback_summary}

改进原则：
1. 从失败案例中概括通用规律，不要只修特例
2. 保持 prompt 精简，删掉无效内容
3. 解释 why 而不是堆 MUST
4. 不要让 prompt 膨胀到超过原来的 2 倍长度

请输出改进后的完整 prompt，用 <improved_prompt> 标签包裹。
"""


# ─── Test Case CRUD ──────────────────────────────────────────────────


def create_eval_case(conn: Any, skill_id: str, payload: dict) -> dict:
    """Create a test case for a skill. Max 20 active cases per skill."""
    # Check skill exists
    row = fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id = %s", (skill_id,))
    if not row:
        raise ValueError("skill not found")

    # Check active case limit
    count_row = fetch_one(
        conn,
        "SELECT COUNT(*) AS cnt FROM skill_eval_cases WHERE skill_id = %s AND is_active = TRUE",
        (skill_id,),
    )
    if count_row and count_row["cnt"] >= _MAX_ACTIVE_CASES:
        raise ValueError(f"max {_MAX_ACTIVE_CASES} active cases per skill")

    now = utc_now_iso()
    case_id = str(uuid.uuid4())
    assertions = payload.get("assertions", [])
    context_snapshot = normalize_eval_case_context_snapshot(payload.get("context_snapshot"))

    execute(
        conn,
        """INSERT INTO skill_eval_cases
           (case_id, skill_id, case_name, input_text, input_files, context_snapshot_json,
            expected_output, assertions, is_active, created_at, updated_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, TRUE, %s, %s)""",
        (
            case_id,
            skill_id,
            payload["case_name"],
            payload["input_text"],
            dumps_json(payload.get("input_files")) if payload.get("input_files") else None,
            dumps_json(context_snapshot) if context_snapshot is not None else None,
            payload.get("expected_output"),
            dumps_json(assertions),
            now,
            now,
        ),
    )
    return {
        "case_id": case_id,
        "skill_id": skill_id,
        "case_name": payload["case_name"],
        "input_text": payload["input_text"],
        "input_files": payload.get("input_files"),
        "context_snapshot": context_snapshot,
        "expected_output": payload.get("expected_output"),
        "assertions": assertions,
        "is_active": True,
        "created_at": now,
        "updated_at": now,
    }


def list_eval_cases(conn: Any, skill_id: str) -> list[dict]:
    """List active eval cases for a skill."""
    rows = fetch_all(
        conn,
        "SELECT * FROM skill_eval_cases WHERE skill_id = %s AND is_active = TRUE ORDER BY created_at",
        (skill_id,),
    )
    return [_hydrate_case(r) for r in rows]


def update_eval_case(conn: Any, skill_id: str, case_id: str, payload: dict) -> dict:
    """Update a test case's mutable fields."""
    row = fetch_one(conn, "SELECT * FROM skill_eval_cases WHERE case_id = %s", (case_id,))
    if not row:
        raise ValueError("case not found")
    if row["skill_id"] != skill_id:
        raise ValueError("case does not belong to this skill")

    now = utc_now_iso()
    case_name = payload.get("case_name", row["case_name"])
    input_text = payload.get("input_text", row["input_text"])
    input_files = payload.get("input_files")
    if "context_snapshot" in payload:
        _context_snapshot = normalize_eval_case_context_snapshot(payload.get("context_snapshot"))
        context_snapshot_json = dumps_json(_context_snapshot) if _context_snapshot is not None else None
    else:
        context_snapshot_json = row.get("context_snapshot_json")
    expected_output = payload.get("expected_output", row.get("expected_output"))
    assertions = payload.get("assertions")

    execute(
        conn,
        """UPDATE skill_eval_cases
           SET case_name = %s, input_text = %s, input_files = %s, context_snapshot_json = %s,
               expected_output = %s, assertions = %s, updated_at = %s
           WHERE case_id = %s""",
        (
            case_name,
            input_text,
            dumps_json(input_files) if input_files is not None else row.get("input_files"),
            context_snapshot_json,
            expected_output,
            dumps_json(assertions) if assertions is not None else row.get("assertions"),
            now,
            case_id,
        ),
    )
    updated = fetch_one(conn, "SELECT * FROM skill_eval_cases WHERE case_id = %s", (case_id,))
    return _hydrate_case(updated)


def deactivate_eval_case(conn: Any, skill_id: str, case_id: str) -> None:
    """Soft-delete a test case (is_active=FALSE). Does not physically delete."""
    row = fetch_one(conn, "SELECT case_id, skill_id FROM skill_eval_cases WHERE case_id = %s", (case_id,))
    if not row:
        raise ValueError("case not found")
    if row["skill_id"] != skill_id:
        raise ValueError("case does not belong to this skill")
    execute(
        conn,
        "UPDATE skill_eval_cases SET is_active = FALSE, updated_at = %s WHERE case_id = %s",
        (utc_now_iso(), case_id),
    )


def _hydrate_case(row: dict) -> dict:
    """Parse JSON fields in a case row."""
    d = dict(row)
    for field in ("input_files", "assertions"):
        val = d.get(field)
        if isinstance(val, str):
            try:
                d[field] = _json.loads(val)
            except (ValueError, TypeError):
                d[field] = None
    context_snapshot = d.get("context_snapshot_json")
    if isinstance(context_snapshot, str):
        try:
            d["context_snapshot"] = _json.loads(context_snapshot)
        except (ValueError, TypeError):
            d["context_snapshot"] = None
    elif isinstance(context_snapshot, dict):
        d["context_snapshot"] = context_snapshot
    else:
        d["context_snapshot"] = None
    d.pop("context_snapshot_json", None)
    return d


# ─── Eval Iteration Execution ────────────────────────────────────────


def start_eval_iteration(
    conn: Any,
    skill_id: str,
    version_id: str,
    *,
    eval_config: dict | None = None,
) -> str:
    """Create an iteration record and submit background execution. Returns iteration_id."""
    # Verify skill exists
    skill_row = fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill_row:
        raise ValueError("skill not found")

    # Verify version exists
    ver_row = fetch_one(
        conn,
        "SELECT skill_version_id FROM skill_versions WHERE skill_version_id = %s AND skill_id = %s",
        (version_id, skill_id),
    )
    if not ver_row:
        raise ValueError("version not found")

    # Check no running iteration for this skill
    running = fetch_one(
        conn,
        "SELECT iteration_id FROM skill_eval_iterations WHERE skill_id = %s AND status IN ('pending', 'running', 'grading')",
        (skill_id,),
    )
    if running:
        raise ValueError("another iteration is already running for this skill")

    # Determine iteration number
    max_row = fetch_one(
        conn,
        "SELECT COALESCE(MAX(iteration_number), 0) AS max_num FROM skill_eval_iterations WHERE skill_id = %s",
        (skill_id,),
    )
    iteration_number = (max_row["max_num"] if max_row else 0) + 1

    # Default eval config
    cfg = {
        "eval_model": "",
        "eval_temperature": 0,
        "grader_model": "",
        "grader_temperature": 0,
        "baseline_strategy": "bare_llm",
    }
    if eval_config:
        cfg.update(eval_config)

    now = utc_now_iso()
    iteration_id = str(uuid.uuid4())

    execute(
        conn,
        """INSERT INTO skill_eval_iterations
           (iteration_id, skill_id, version_id, iteration_number, status, eval_config_json, created_at)
           VALUES (%s, %s, %s, %s, 'pending', %s, %s)""",
        (iteration_id, skill_id, version_id, iteration_number, dumps_json(cfg), now),
    )

    # Commit before submitting background work so the worker can see the row.
    # Without this, the worker's independent connection may query before the
    # request-level transaction commits (deps.py:85), leaving the iteration
    # stuck in 'pending' forever.
    conn.commit()

    _EVAL_EXECUTOR.submit(_run_eval_iteration, iteration_id)

    return iteration_id


def _run_eval_iteration(iteration_id: str) -> None:
    """Background thread: execute all cases, grade, then await review."""
    try:
        with get_conn() as conn:
            # Load iteration
            iteration = fetch_one(
                conn, "SELECT * FROM skill_eval_iterations WHERE iteration_id = %s", (iteration_id,)
            )
            if not iteration:
                return

            skill_id = iteration["skill_id"]
            version_id = iteration["version_id"]
            eval_config = _json.loads(iteration["eval_config_json"]) if iteration.get("eval_config_json") else {}

            # Update status to running
            execute(conn, "UPDATE skill_eval_iterations SET status = 'running' WHERE iteration_id = %s", (iteration_id,))
            conn.commit()

            # Load version
            version = fetch_one(
                conn, "SELECT * FROM skill_versions WHERE skill_version_id = %s", (version_id,)
            )
            if not version:
                _fail_iteration(conn, iteration_id, "version not found")
                return

            # Load active cases
            cases = fetch_all(
                conn,
                "SELECT * FROM skill_eval_cases WHERE skill_id = %s AND is_active = TRUE ORDER BY created_at",
                (skill_id,),
            )
            if not cases:
                _fail_iteration(conn, iteration_id, "no active test cases")
                return

            total = len(cases)

            # Find previous version for baseline
            prev_version = _find_previous_version(conn, skill_id, version_id)

            # Submit all case runs to executor
            futures = {}
            for case in cases:
                case_data = _hydrate_case(dict(case))
                case_snapshot = dumps_json(case_data)
                input_files = case_data.get("input_files") or []

                # with_skill run
                fut_with = _EVAL_EXECUTOR.submit(
                    _run_with_skill,
                    skill_id=skill_id,
                    version_id=version_id,
                    case_data=case_data,
                    eval_config=eval_config,
                )
                futures[fut_with] = ("with_skill", case_data, case_snapshot)

                # without_skill run
                baseline_strategy = eval_config.get("baseline_strategy", "bare_llm")
                # File-type cases force previous_version strategy
                if input_files and baseline_strategy == "bare_llm":
                    baseline_strategy = "previous_version"

                fut_without = _EVAL_EXECUTOR.submit(
                    _run_baseline,
                    case_data=case_data,
                    eval_config=eval_config,
                    baseline_strategy=baseline_strategy,
                    prev_version=prev_version,
                    skill_id=skill_id,
                )
                futures[fut_without] = ("without_skill", case_data, case_snapshot)

            # Collect results
            completed_count = 0
            for fut in as_completed(futures):
                run_type, case_data, case_snapshot = futures[fut]
                try:
                    result = fut.result()
                except Exception as exc:
                    result = {"output_text": None, "duration_ms": 0, "error_text": str(exc)[:500]}

                now = utc_now_iso()
                eval_run_id = str(uuid.uuid4())
                execute(
                    conn,
                    """INSERT INTO skill_eval_runs
                       (eval_run_id, iteration_id, case_id, case_snapshot, run_type,
                        general_run_id, output_text, artifacts_json, duration_ms, error_text, created_at)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        eval_run_id,
                        iteration_id,
                        case_data["case_id"],
                        case_snapshot,
                        run_type,
                        result.get("general_run_id"),
                        result.get("output_text"),
                        dumps_json(result.get("artifacts")) if result.get("artifacts") else None,
                        result.get("duration_ms"),
                        result.get("error_text"),
                        now,
                    ),
                )
                completed_count += 1

                # Update progress
                progress = {"completed": completed_count, "total": total * 2}
                execute(
                    conn,
                    "UPDATE skill_eval_iterations SET progress_json = %s WHERE iteration_id = %s",
                    (dumps_json(progress), iteration_id),
                )
                conn.commit()

            # Move to grading
            execute(conn, "UPDATE skill_eval_iterations SET status = 'grading' WHERE iteration_id = %s", (iteration_id,))
            conn.commit()

            grade_iteration(conn, iteration_id)

            # Move to review
            execute(conn, "UPDATE skill_eval_iterations SET status = 'review' WHERE iteration_id = %s", (iteration_id,))
            conn.commit()

    except Exception as exc:
        logger.exception("Eval iteration %s failed", iteration_id)
        try:
            with get_conn() as conn:
                _fail_iteration(conn, iteration_id, str(exc)[:500])
        except Exception:
            logger.exception("Failed to record eval iteration failure for %s", iteration_id)


def _fail_iteration(conn: Any, iteration_id: str, error_text: str) -> None:
    """Mark an iteration as failed."""
    execute(
        conn,
        "UPDATE skill_eval_iterations SET status = 'failed', summary_json = %s, completed_at = %s WHERE iteration_id = %s",
        (dumps_json({"error": error_text}), utc_now_iso(), iteration_id),
    )
    conn.commit()


def _find_previous_version(conn: Any, skill_id: str, current_version_id: str) -> Optional[dict]:
    """Find the version created immediately before the current one.

    Returns the newest version whose created_at < current version's created_at.
    This ensures we always compare against a true predecessor, even when
    evaluating an older version after newer ones already exist.
    """
    current = fetch_one(
        conn,
        "SELECT created_at FROM skill_versions WHERE skill_version_id = %s",
        (current_version_id,),
    )
    if not current:
        return None
    row = fetch_one(
        conn,
        """SELECT * FROM skill_versions
           WHERE skill_id = %s AND created_at < %s
           ORDER BY created_at DESC LIMIT 1""",
        (skill_id, current["created_at"]),
    )
    return dict(row) if row else None


def _run_with_skill(
    *,
    skill_id: str,
    version_id: str,
    case_data: dict,
    eval_config: dict,
) -> dict:
    """Execute a case with the skill version. Runs in a worker thread with its own conn."""
    from app.services.general_task_service import run_skill_sync

    start_ts = time.monotonic()
    try:
        with get_conn() as conn:
            version = fetch_one(
                conn, "SELECT * FROM skill_versions WHERE skill_version_id = %s", (version_id,)
            )
            if not version:
                return {"output_text": None, "duration_ms": 0, "error_text": "version not found"}

            input_files = case_data.get("input_files") or []
            tool_runtime_context = {}
            if case_data.get("context_snapshot") is not None:
                tool_runtime_context["case_context_snapshot"] = case_data.get("context_snapshot")
            if isinstance(case_data.get("required_check_conditions"), dict):
                tool_runtime_context["required_check_conditions"] = case_data.get("required_check_conditions")
            if not tool_runtime_context:
                tool_runtime_context = None
            result = run_skill_sync(
                conn,
                skill_id=skill_id,
                version=dict(version),
                input_text=case_data["input_text"],
                user_id="eval-system",
                is_admin=True,
                runtime_file_ids=input_files or None,
                model_override=eval_config.get("eval_model") or None,
                temperature_override=eval_config.get("eval_temperature"),
                lifecycle_enforcement="allow_non_active",
                run_purpose="eval",
                tool_runtime_context=tool_runtime_context,
            )
            duration_ms = int((time.monotonic() - start_ts) * 1000)
            return {
                "output_text": result.get("output", ""),
                "duration_ms": duration_ms,
                "general_run_id": result.get("run_id"),
                "artifacts": result.get("artifacts"),
                "error_text": None,
            }
    except Exception as exc:
        duration_ms = int((time.monotonic() - start_ts) * 1000)
        return {"output_text": None, "duration_ms": duration_ms, "error_text": str(exc)[:500]}


def _run_baseline(
    *,
    case_data: dict,
    eval_config: dict,
    baseline_strategy: str,
    prev_version: Optional[dict],
    skill_id: str,
) -> dict:
    """Execute a baseline comparison. Runs in a worker thread."""
    from app.services.general_task_service import _call_llm_with_tools, run_skill_sync

    start_ts = time.monotonic()

    if baseline_strategy == "previous_version":
        if not prev_version:
            return {
                "output_text": None,
                "duration_ms": 0,
                "error_text": "no baseline available",
            }
        try:
            with get_conn() as conn:
                input_files = case_data.get("input_files") or []
                tool_runtime_context = {}
                if case_data.get("context_snapshot") is not None:
                    tool_runtime_context["case_context_snapshot"] = case_data.get("context_snapshot")
                if isinstance(case_data.get("required_check_conditions"), dict):
                    tool_runtime_context["required_check_conditions"] = case_data.get("required_check_conditions")
                if not tool_runtime_context:
                    tool_runtime_context = None
                result = run_skill_sync(
                    conn,
                    skill_id=skill_id,
                    version=prev_version,
                    input_text=case_data["input_text"],
                    user_id="eval-system",
                    is_admin=True,
                    runtime_file_ids=input_files or None,
                    model_override=eval_config.get("eval_model") or None,
                    temperature_override=eval_config.get("eval_temperature"),
                    lifecycle_enforcement="allow_non_active",
                    run_purpose="eval",
                    tool_runtime_context=tool_runtime_context,
                )
                duration_ms = int((time.monotonic() - start_ts) * 1000)
                return {
                    "output_text": result.get("output", ""),
                    "duration_ms": duration_ms,
                    "general_run_id": result.get("run_id"),
                    "error_text": None,
                }
        except Exception as exc:
            duration_ms = int((time.monotonic() - start_ts) * 1000)
            return {"output_text": None, "duration_ms": duration_ms, "error_text": str(exc)[:500]}

    # bare_llm strategy
    try:
        messages = [
            {"role": "system", "content": "You are a helpful assistant."},
            {"role": "user", "content": case_data["input_text"]},
        ]
        response = _call_llm_with_tools(
            messages,
            tools=[],
            model=eval_config.get("eval_model", ""),
            temperature=eval_config.get("eval_temperature", 0),
        )
        duration_ms = int((time.monotonic() - start_ts) * 1000)
        return {
            "output_text": response.get("content", ""),
            "duration_ms": duration_ms,
            "error_text": None,
        }
    except Exception as exc:
        duration_ms = int((time.monotonic() - start_ts) * 1000)
        return {"output_text": None, "duration_ms": duration_ms, "error_text": str(exc)[:500]}


# ─── Grading ─────────────────────────────────────────────────────────


def grade_iteration(conn: Any, iteration_id: str) -> None:
    """Grade all runs in an iteration using LLM assertions checking."""
    from app.services.general_task_service import _call_llm_with_tools

    iteration = fetch_one(conn, "SELECT * FROM skill_eval_iterations WHERE iteration_id = %s", (iteration_id,))
    if not iteration:
        return

    eval_config = _json.loads(iteration["eval_config_json"]) if iteration.get("eval_config_json") else {}

    runs = fetch_all(
        conn,
        "SELECT * FROM skill_eval_runs WHERE iteration_id = %s ORDER BY created_at",
        (iteration_id,),
    )

    for run in runs:
        output_text = run.get("output_text")
        if not output_text:
            # No output to grade — skip
            continue

        case_snapshot = _json.loads(run["case_snapshot"]) if run.get("case_snapshot") else {}
        assertions = case_snapshot.get("assertions", [])
        if not assertions:
            continue

        # Build grader prompt
        assertions_text = "\n".join(
            f"{i+1}. {a.get('text', '')}" for i, a in enumerate(assertions)
        )
        user_msg = f"断言列表：\n{assertions_text}\n\n实际输出：\n{output_text}"

        grading_result = _call_grader(
            user_msg,
            model=eval_config.get("grader_model", ""),
            temperature=eval_config.get("grader_temperature", 0),
        )

        if grading_result is None:
            # Grading failed — record null pass_rate
            now = utc_now_iso()
            execute(
                conn,
                """INSERT INTO skill_eval_gradings (grading_id, eval_run_id, assertions_json, pass_rate, graded_at)
                   VALUES (%s, %s, %s, NULL, %s)""",
                (str(uuid.uuid4()), run["eval_run_id"], dumps_json([]), now),
            )
            continue

        # Calculate pass_rate
        results = grading_result.get("results", [])
        passed = sum(1 for r in results if r.get("passed"))
        total = len(results) if results else 1
        pass_rate = passed / total if total > 0 else 0.0

        now = utc_now_iso()
        execute(
            conn,
            """INSERT INTO skill_eval_gradings (grading_id, eval_run_id, assertions_json, pass_rate, graded_at)
               VALUES (%s, %s, %s, %s, %s)""",
            (str(uuid.uuid4()), run["eval_run_id"], dumps_json(results), pass_rate, now),
        )

    conn.commit()

    # Compute summary (paired-only)
    _update_iteration_summary(conn, iteration_id)


def _call_grader(user_msg: str, *, model: str, temperature: float) -> Optional[dict]:
    """Call grader LLM with retry on JSON parse failure."""
    from app.services.general_task_service import _call_llm_with_tools

    messages = [
        {"role": "system", "content": GRADER_SYSTEM_PROMPT},
        {"role": "user", "content": user_msg},
    ]

    for attempt in range(2):
        response = None
        try:
            response = _call_llm_with_tools(
                messages, tools=[], model=model, temperature=temperature,
            )
            content = response.get("content", "")
            # Strip markdown code fences if present
            content = re.sub(r"^```(?:json)?\s*\n?", "", content.strip())
            content = re.sub(r"\n?```\s*$", "", content.strip())
            parsed = _json.loads(content)
            return parsed
        except (_json.JSONDecodeError, ValueError, TypeError):
            if response is None:
                # LLM helper itself failed — no point retrying with a format hint
                logger.warning("Grader LLM call raised before returning a response (attempt %d)", attempt)
                return None
            if attempt == 0:
                messages.append({"role": "assistant", "content": response.get("content", "")})
                messages.append({"role": "user", "content": "上一次输出不是合法 JSON，请只输出 JSON"})
            continue
        except Exception:
            logger.exception("Grader LLM call failed")
            return None
    return None


def _update_iteration_summary(conn: Any, iteration_id: str) -> None:
    """Compute paired-only summary stats for an iteration."""
    runs = fetch_all(
        conn,
        """SELECT r.case_id, r.run_type, r.error_text, g.pass_rate
           FROM skill_eval_runs r
           LEFT JOIN skill_eval_gradings g ON g.eval_run_id = r.eval_run_id
           WHERE r.iteration_id = %s""",
        (iteration_id,),
    )

    # Group by case_id
    case_map: dict[str, dict] = {}
    for r in runs:
        cid = r["case_id"]
        if cid not in case_map:
            case_map[cid] = {}
        case_map[cid][r["run_type"]] = r

    with_rates = []
    without_rates = []
    skipped_count = 0
    total_durations = []

    # Collect duration info
    all_runs = fetch_all(
        conn,
        "SELECT duration_ms, run_type FROM skill_eval_runs WHERE iteration_id = %s",
        (iteration_id,),
    )
    for r in all_runs:
        if r.get("duration_ms") and r["run_type"] == "with_skill":
            total_durations.append(r["duration_ms"])

    for cid, types in case_map.items():
        ws = types.get("with_skill")
        wos = types.get("without_skill")

        if not ws or ws.get("pass_rate") is None:
            continue

        if not wos or wos.get("error_text") or wos.get("pass_rate") is None:
            skipped_count += 1
            continue

        # Both sides have valid results — paired
        with_rates.append(ws["pass_rate"])
        without_rates.append(wos["pass_rate"])

    paired_count = len(with_rates)
    with_pass_rate = sum(with_rates) / len(with_rates) if with_rates else 0.0
    without_pass_rate = sum(without_rates) / len(without_rates) if without_rates else 0.0
    delta = with_pass_rate - without_pass_rate

    summary = {
        "total_cases": len(case_map),
        "paired_case_count": paired_count,
        "skipped_case_count": skipped_count,
        "with_pass_rate": round(with_pass_rate, 4),
        "without_pass_rate": round(without_pass_rate, 4),
        "delta": round(delta, 4),
        "avg_duration_ms": int(sum(total_durations) / len(total_durations)) if total_durations else 0,
    }

    execute(
        conn,
        "UPDATE skill_eval_iterations SET summary_json = %s WHERE iteration_id = %s",
        (dumps_json(summary), iteration_id),
    )
    conn.commit()


# ─── Feedback & Improvement ──────────────────────────────────────────


def submit_feedback(conn: Any, skill_id: str, iteration_id: str, user_id: str, feedbacks: list[dict]) -> None:
    """Batch upsert feedback for cases in an iteration."""
    iteration = fetch_one(conn, "SELECT * FROM skill_eval_iterations WHERE iteration_id = %s", (iteration_id,))
    if not iteration:
        raise ValueError("iteration not found")
    if iteration["skill_id"] != skill_id:
        raise ValueError("iteration does not belong to this skill")
    if iteration["status"] not in ("review", "grading"):
        raise ValueError(f"iteration status is '{iteration['status']}', feedback only allowed in 'review'")

    # Build set of case_ids that actually participated in this iteration
    valid_case_rows = fetch_all(
        conn,
        "SELECT DISTINCT case_id FROM skill_eval_runs WHERE iteration_id = %s",
        (iteration_id,),
    )
    valid_case_ids = {r["case_id"] for r in valid_case_rows}

    now = utc_now_iso()
    for fb in feedbacks:
        case_id = fb["case_id"]
        if case_id not in valid_case_ids:
            raise ValueError(f"case {case_id} is not part of this iteration")
        feedback_text = fb.get("feedback_text", "")

        # Upsert: try update, fallback to insert
        existing = fetch_one(
            conn,
            "SELECT feedback_id FROM skill_eval_feedback WHERE iteration_id = %s AND case_id = %s AND user_id = %s",
            (iteration_id, case_id, user_id),
        )
        if existing:
            execute(
                conn,
                "UPDATE skill_eval_feedback SET feedback_text = %s, submitted_at = %s WHERE feedback_id = %s",
                (feedback_text, now, existing["feedback_id"]),
            )
        else:
            execute(
                conn,
                """INSERT INTO skill_eval_feedback
                   (feedback_id, iteration_id, case_id, user_id, feedback_text, submitted_at)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (str(uuid.uuid4()), iteration_id, case_id, user_id, feedback_text, now),
            )


def improve_skill(conn: Any, skill_id: str, iteration_id: str) -> dict:
    """Use LLM to improve the skill prompt based on eval results and feedback.

    Returns dict with new_version_id.
    """
    from app.services.general_task_service import _call_llm_with_tools

    iteration = fetch_one(conn, "SELECT * FROM skill_eval_iterations WHERE iteration_id = %s", (iteration_id,))
    if not iteration:
        raise ValueError("iteration not found")
    if iteration["skill_id"] != skill_id:
        raise ValueError("iteration does not belong to this skill")
    if iteration["status"] != "review":
        raise ValueError(f"iteration status is '{iteration['status']}', improve only allowed in 'review'")

    version_id = iteration["version_id"]
    version = fetch_one(conn, "SELECT * FROM skill_versions WHERE skill_version_id = %s", (version_id,))
    if not version:
        raise ValueError("version not found")

    current_prompt = version.get("logic_notes", "") or ""

    # Build test summary from runs + gradings
    runs = fetch_all(
        conn,
        """SELECT r.*, g.assertions_json, g.pass_rate
           FROM skill_eval_runs r
           LEFT JOIN skill_eval_gradings g ON g.eval_run_id = r.eval_run_id
           WHERE r.iteration_id = %s AND r.run_type = 'with_skill'
           ORDER BY r.created_at""",
        (iteration_id,),
    )

    test_summary_lines = []
    for r in runs:
        case_snap = _json.loads(r["case_snapshot"]) if r.get("case_snapshot") else {}
        case_name = case_snap.get("case_name", "unknown")
        pass_rate = r.get("pass_rate")
        pass_str = f"{pass_rate:.0%}" if pass_rate is not None else "N/A"
        output_preview = (r.get("output_text") or "")[:200]
        grading_details = ""
        if r.get("assertions_json"):
            try:
                assertions = _json.loads(r["assertions_json"])
                failed = [a for a in assertions if not a.get("passed")]
                if failed:
                    grading_details = " | 失败断言: " + "; ".join(a.get("text", "") for a in failed)
            except (ValueError, TypeError):
                pass
        test_summary_lines.append(
            f"- {case_name}: 通过率={pass_str}{grading_details}\n  输出预览: {output_preview}"
        )

    test_summary = "\n".join(test_summary_lines) if test_summary_lines else "无测试结果"

    # Build feedback summary (only cases with feedback records)
    feedbacks = fetch_all(
        conn,
        """SELECT f.case_id, f.feedback_text, c.case_name
           FROM skill_eval_feedback f
           JOIN skill_eval_cases c ON c.case_id = f.case_id
           WHERE f.iteration_id = %s""",
        (iteration_id,),
    )

    feedback_lines = []
    for fb in feedbacks:
        if fb.get("feedback_text"):
            feedback_lines.append(f"- {fb['case_name']}: {fb['feedback_text']}")
    feedback_summary = "\n".join(feedback_lines) if feedback_lines else "用户未提供具体反馈"

    # Call improver LLM
    prompt = IMPROVER_SYSTEM_PROMPT.format(
        current_prompt=current_prompt,
        test_summary=test_summary,
        feedback_summary=feedback_summary,
    )

    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": "请根据以上信息改进 prompt。"},
    ]

    response = _call_llm_with_tools(messages, tools=[], temperature=0.3)
    content = response.get("content", "")

    # Parse improved prompt
    improved_prompt = _extract_improved_prompt(content)
    if not improved_prompt:
        raise ValueError("LLM did not produce a valid improved prompt")

    # Clone version with overlay
    summary = _json.loads(iteration.get("summary_json", "{}")) if iteration.get("summary_json") else {}
    pass_rate_str = f"{summary.get('with_pass_rate', 0):.0%}" if summary else "N/A"
    version_label = f"eval-improve-{iteration.get('iteration_number', '?')}-{pass_rate_str}"

    new_version_id = _clone_version_with_overlay(
        conn,
        source_version_id=version_id,
        overlay={
            "logic_notes": improved_prompt,
            "version_label": version_label,
        },
    )

    # Mark iteration as completed
    execute(
        conn,
        "UPDATE skill_eval_iterations SET status = 'completed', completed_at = %s WHERE iteration_id = %s",
        (utc_now_iso(), iteration_id),
    )

    return {"new_version_id": new_version_id, "version_label": version_label}


def _extract_improved_prompt(content: str) -> Optional[str]:
    """Extract improved prompt from <improved_prompt> tags, fallback to full text."""
    match = re.search(r"<improved_prompt>(.*?)</improved_prompt>", content, re.DOTALL)
    if match:
        return match.group(1).strip()

    # Fallback: strip common prefixes
    text = content.strip()
    for prefix in ("改进后的 prompt：", "改进后的prompt：", "改进后的 Prompt：", "Improved prompt:"):
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
            break
    return text if text else None


def _clone_version_with_overlay(conn: Any, source_version_id: str, overlay: dict) -> str:
    """Clone a skill version preserving runtime capabilities, clearing provenance."""
    source = fetch_one(conn, "SELECT * FROM skill_versions WHERE skill_version_id = %s", (source_version_id,))
    if not source:
        raise ValueError("source version not found")

    new_id = str(uuid.uuid4())
    now = utc_now_iso()

    execute(
        conn,
        """INSERT INTO skill_versions
           (skill_version_id, skill_id, version_label, clinical_intent, logic_notes,
            contraindication_notes, input_schema_json, output_schema_json,
            rule_templates_json, risk_mapping_rules_json, compiled_dsl_json,
           validation_result, validation_messages_json, is_published, release_note,
            pack_format, skill_md_path, skill_md_file_id, runtime_mode, execution_protocol, agent_policy_json,
            runtime_status, runtime_error_text, bundle_root_path,
            compatibility_report_json,
            origin_listing_id, source_ref, bundle_status, compatibility_status,
            evidence_convergence_json, tool_runtime_tools_json,
            created_at)
           VALUES (%s, %s, %s, %s, %s,
                   %s, %s, %s,
                   %s, %s, %s,
                   %s, %s, %s, %s,
                   %s, %s, %s, %s, %s, %s,
                   %s, %s, %s,
                   %s,
                   %s, %s, %s, %s,
                   %s, %s,
                   %s)""",
        (
            new_id,
            source["skill_id"],
            overlay.get("version_label", f"improved-{now}"),
            source.get("clinical_intent"),
            overlay.get("logic_notes", source.get("logic_notes")),
            # contraindication_notes
            source.get("contraindication_notes"),
            source.get("input_schema_json"),
            source.get("output_schema_json"),
            # rule/risk/dsl
            source.get("rule_templates_json"),
            source.get("risk_mapping_rules_json"),
            source.get("compiled_dsl_json"),
            # Reset validation
            "warn",
            dumps_json(["not compiled"]),
            0,  # is_published = 0
            None,  # release_note
            # Preserve runtime capabilities
            source.get("pack_format"),
            source.get("skill_md_path"),
            source.get("skill_md_file_id"),
            source.get("runtime_mode"),
            source.get("execution_protocol"),
            source.get("agent_policy_json"),
            source.get("runtime_status"),
            source.get("runtime_error_text"),
            source.get("bundle_root_path"),
            # Preserve compatibility report (contains required_capabilities)
            source.get("compatibility_report_json"),
            # Clear provenance
            None,  # origin_listing_id
            None,  # source_ref
            None,  # bundle_status
            None,  # compatibility_status
            source.get("evidence_convergence_json"),  # preserve ECL config on eval-improve clone
            source.get("tool_runtime_tools_json"),  # preserve host tool authority on eval-improve clone
            now,
        ),
    )
    return new_id


def complete_iteration(conn: Any, skill_id: str, iteration_id: str) -> None:
    """Manually complete an iteration without triggering improvement."""
    iteration = fetch_one(conn, "SELECT * FROM skill_eval_iterations WHERE iteration_id = %s", (iteration_id,))
    if not iteration:
        raise ValueError("iteration not found")
    if iteration["skill_id"] != skill_id:
        raise ValueError("iteration does not belong to this skill")
    if iteration["status"] != "review":
        raise ValueError(f"iteration status is '{iteration['status']}', complete only allowed in 'review'")

    execute(
        conn,
        "UPDATE skill_eval_iterations SET status = 'completed', completed_at = %s WHERE iteration_id = %s",
        (utc_now_iso(), iteration_id),
    )


# ─── Query ───────────────────────────────────────────────────────────


def get_iteration_detail(conn: Any, iteration_id: str) -> Optional[dict]:
    """Get iteration with all runs and gradings."""
    iteration = fetch_one(conn, "SELECT * FROM skill_eval_iterations WHERE iteration_id = %s", (iteration_id,))
    if not iteration:
        return None

    result = _hydrate_iteration(dict(iteration))

    # Load runs with gradings
    runs = fetch_all(
        conn,
        """SELECT r.*, g.grading_id, g.assertions_json, g.pass_rate, g.graded_at
           FROM skill_eval_runs r
           LEFT JOIN skill_eval_gradings g ON g.eval_run_id = r.eval_run_id
           WHERE r.iteration_id = %s
           ORDER BY r.case_id, r.run_type""",
        (iteration_id,),
    )

    result["runs"] = []
    for r in runs:
        run_data = dict(r)
        # Parse JSON fields
        if run_data.get("case_snapshot"):
            try:
                run_data["case_snapshot"] = _json.loads(run_data["case_snapshot"])
            except (ValueError, TypeError):
                pass
        if run_data.get("artifacts_json"):
            try:
                run_data["artifacts"] = _json.loads(run_data["artifacts_json"])
            except (ValueError, TypeError):
                run_data["artifacts"] = None
        if run_data.get("assertions_json"):
            try:
                run_data["grading"] = {
                    "assertions": _json.loads(run_data["assertions_json"]),
                    "pass_rate": run_data.get("pass_rate"),
                }
            except (ValueError, TypeError):
                run_data["grading"] = None
        else:
            run_data["grading"] = None
        result["runs"].append(run_data)

    # Load feedback
    feedbacks = fetch_all(
        conn,
        "SELECT * FROM skill_eval_feedback WHERE iteration_id = %s",
        (iteration_id,),
    )
    result["feedbacks"] = [dict(f) for f in feedbacks]

    return result


def list_iterations(conn: Any, skill_id: str) -> list[dict]:
    """List all iterations for a skill with summary."""
    rows = fetch_all(
        conn,
        "SELECT * FROM skill_eval_iterations WHERE skill_id = %s ORDER BY iteration_number DESC",
        (skill_id,),
    )
    return [_hydrate_iteration(dict(r)) for r in rows]


def get_benchmark(conn: Any, skill_id: str) -> dict:
    """Cross-iteration benchmark summary."""
    iterations = fetch_all(
        conn,
        """SELECT iteration_id, iteration_number, version_id, status, summary_json, created_at
           FROM skill_eval_iterations
           WHERE skill_id = %s AND status IN ('review', 'completed')
           ORDER BY iteration_number""",
        (skill_id,),
    )

    trend = []
    for it in iterations:
        summary = _json.loads(it["summary_json"]) if it.get("summary_json") else {}
        trend.append({
            "iteration_number": it["iteration_number"],
            "version_id": it["version_id"],
            "with_pass_rate": summary.get("with_pass_rate"),
            "without_pass_rate": summary.get("without_pass_rate"),
            "delta": summary.get("delta"),
            "avg_duration_ms": summary.get("avg_duration_ms"),
            "paired_case_count": summary.get("paired_case_count"),
            "created_at": it["created_at"],
        })

    # Per-case breakdown across iterations
    case_breakdown = {}
    for it in iterations:
        runs = fetch_all(
            conn,
            """SELECT r.case_id, r.run_type, g.pass_rate,
                      r.case_snapshot, r.duration_ms
               FROM skill_eval_runs r
               LEFT JOIN skill_eval_gradings g ON g.eval_run_id = r.eval_run_id
               WHERE r.iteration_id = %s AND r.run_type = 'with_skill'""",
            (it["iteration_id"],),
        )
        for r in runs:
            cid = r["case_id"]
            if cid not in case_breakdown:
                snap = _json.loads(r["case_snapshot"]) if r.get("case_snapshot") else {}
                case_breakdown[cid] = {
                    "case_id": cid,
                    "case_name": snap.get("case_name", ""),
                    "iterations": [],
                }
            case_breakdown[cid]["iterations"].append({
                "iteration_number": it["iteration_number"],
                "pass_rate": r.get("pass_rate"),
                "duration_ms": r.get("duration_ms"),
            })

    return {
        "skill_id": skill_id,
        "trend": trend,
        "case_breakdown": list(case_breakdown.values()),
    }


def _hydrate_iteration(row: dict) -> dict:
    """Parse JSON fields in an iteration row."""
    d = dict(row)
    for field in ("summary_json", "eval_config_json", "progress_json"):
        val = d.get(field)
        if isinstance(val, str):
            try:
                key = field.replace("_json", "")
                d[key] = _json.loads(val)
            except (ValueError, TypeError):
                pass
    return d
