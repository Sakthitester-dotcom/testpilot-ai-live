from __future__ import annotations
"""TestPilot AI - regression suite.

promote_project(): when a project is done, snapshot its tests + latest script +
linked bugs into a regression suite. Flaky tests are left out.
"""
import json
from datetime import datetime
from typing import Callable

from db import get_conn, refresh_flaky


def promote_project(project_id: int, snapshot_label: str | None = None) -> dict:
    """Copy a finished project into a new regression suite (a fixed snapshot).

    Status rules per test case:
      flaky                          -> NOT copied (counted as excluded_flaky)
      open bug and last run not pass -> known_issue
      last run passed                -> active
      anything else (failed/never run) -> needs_review
    """
    refresh_flaky(project_id)
    summary = {"suite_id": None, "active": 0, "needs_review": 0,
               "known_issue": 0, "excluded_flaky": 0}
    with get_conn() as conn:
        proj = conn.execute("SELECT name FROM projects WHERE id=?", (project_id,)).fetchone()
        if proj is None:
            raise ValueError(f"Project {project_id} not found")
        label = snapshot_label or f"{proj['name']} - {datetime.now():%Y-%m-%d %H:%M}"
        suite_id = conn.execute(
            "INSERT INTO regression_suites(project_id, snapshot_label) VALUES (?, ?)",
            (project_id, label),
        ).lastrowid
        summary["suite_id"] = suite_id

        for tc in conn.execute("SELECT * FROM test_cases WHERE project_id=?", (project_id,)):
            if tc["flaky"]:
                summary["excluded_flaky"] += 1
                continue

            script_row = conn.execute(
                "SELECT script FROM automation_scripts WHERE test_case_id=? "
                "ORDER BY version DESC LIMIT 1", (tc["id"],)).fetchone()
            last_run = conn.execute(
                "SELECT status FROM runs WHERE test_case_id=? ORDER BY id DESC LIMIT 1",
                (tc["id"],)).fetchone()
            defects = [dict(d) for d in conn.execute(
                """SELECT id, title, severity, status FROM defects
                   WHERE test_case_id = ?
                      OR run_id IN (SELECT id FROM runs WHERE test_case_id = ?)""",
                (tc["id"], tc["id"]))]

            last_passed = bool(last_run and last_run["status"] == "pass")
            has_open_bug = any(d["status"] == "open" for d in defects)
            if has_open_bug and not last_passed:
                status = "known_issue"
            elif last_passed:
                status = "active"
            else:
                status = "needs_review"

            conn.execute(
                """INSERT INTO regression_items(suite_id, source_test_case_id, title, steps,
                       expected_result, script, status, linked_defects)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (suite_id, tc["id"], tc["title"], tc["steps"], tc["expected_result"],
                 script_row["script"] if script_row else None, status, json.dumps(defects)),
            )
            summary[status] += 1

        conn.execute("UPDATE projects SET status='done' WHERE id=?", (project_id,))
    return summary


def verify_promotion(project_id: int, suite_id: int) -> tuple[bool, str]:
    """SQL check: every non-flaky test case of the project is in the suite."""
    with get_conn() as conn:
        expected = conn.execute(
            "SELECT COUNT(*) FROM test_cases WHERE project_id=? AND flaky=0",
            (project_id,)).fetchone()[0]
        actual = conn.execute(
            "SELECT COUNT(*) FROM regression_items WHERE suite_id=?", (suite_id,)
        ).fetchone()[0]
    ok = expected == actual
    return ok, f"expected {expected} items, found {actual}" + ("" if ok else "  <-- MISMATCH")


def run_regression(suite_id: int, build_label: str,
                   executor: Callable[[dict], dict]) -> dict:
    """Run every ACTIVE item in a suite.

    executor(item) must return {"status": "pass"|"fail",
                                "error_message": str|None, "screenshot_path": str|None}
    known_issue and needs_review items are not run, so they never add noise.
    """
    result = {"passed": 0, "failed": 0, "skipped": 0}
    with get_conn() as conn:
        items = [dict(r) for r in conn.execute(
            "SELECT * FROM regression_items WHERE suite_id=?", (suite_id,))]
        for item in items:
            if item["status"] != "active":
                result["skipped"] += 1
                continue
            try:
                out = executor(item)
            except Exception as exc:  # a crashing script counts as a fail
                out = {"status": "fail", "error_message": str(exc)}
            status = "pass" if out.get("status") == "pass" else "fail"
            conn.execute(
                """INSERT INTO runs(test_case_id, build_label, status, error_message,
                                    screenshot_path, run_type)
                   VALUES (?, ?, ?, ?, ?, 'regression')""",
                (item["source_test_case_id"], build_label, status,
                 out.get("error_message"), out.get("screenshot_path")),
            )
            result["passed" if status == "pass" else "failed"] += 1
    return result


def compare_builds(suite_id: int, build_a: str, build_b: str) -> list[dict]:
    """Tests that passed in build_a but fail in build_b = real regressions."""
    last = ("SELECT status FROM runs WHERE test_case_id = ri.source_test_case_id "
            "AND run_type = 'regression' AND build_label = ? ORDER BY id DESC LIMIT 1")
    sql = f"""
        SELECT ri.source_test_case_id AS test_case_id, ri.title
        FROM regression_items ri
        WHERE ri.suite_id = ? AND ({last}) = 'pass' AND ({last}) = 'fail'
    """
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(sql, (suite_id, build_a, build_b))]
