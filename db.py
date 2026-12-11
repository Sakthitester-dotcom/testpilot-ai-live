from __future__ import annotations
"""TestPilot AI - SQLite memory layer.

Stores projects, requirements, test cases, automation scripts, runs, defects
and regression suites so old tests can be reused for regression testing.
"""
import os
import sqlite3
from contextlib import contextmanager


def db_path() -> str:
    return os.environ.get("TESTPILOT_DB", "testpilot.db")


SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  base_url TEXT,
  status TEXT DEFAULT 'in_progress',          -- in_progress / done
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS requirements (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER REFERENCES projects(id),
  text TEXT NOT NULL,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS test_cases (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER REFERENCES projects(id),
  requirement_id INTEGER REFERENCES requirements(id),
  title TEXT NOT NULL,
  steps TEXT NOT NULL,
  expected_result TEXT,
  flow_type TEXT DEFAULT 'positive',          -- positive / negative
  flaky INTEGER DEFAULT 0,                    -- 1 = excluded from regression
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS automation_scripts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  test_case_id INTEGER REFERENCES test_cases(id),
  script TEXT NOT NULL,
  version INTEGER DEFAULT 1,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  test_case_id INTEGER REFERENCES test_cases(id),
  script_id INTEGER REFERENCES automation_scripts(id),
  build_label TEXT,
  status TEXT,                                -- pass / fail
  error_message TEXT,
  screenshot_path TEXT,
  run_type TEXT DEFAULT 'manual',             -- manual / regression
  executed_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS defects (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER REFERENCES projects(id),
  test_case_id INTEGER REFERENCES test_cases(id),
  run_id INTEGER REFERENCES runs(id),
  title TEXT NOT NULL,
  severity TEXT DEFAULT 'medium',
  screenshot_path TEXT,
  status TEXT DEFAULT 'open',                 -- open / closed
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS regression_suites (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER REFERENCES projects(id),
  snapshot_label TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS regression_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  suite_id INTEGER REFERENCES regression_suites(id),
  source_test_case_id INTEGER REFERENCES test_cases(id),
  title TEXT,
  steps TEXT,
  expected_result TEXT,
  script TEXT,
  status TEXT DEFAULT 'active',               -- active / needs_review / known_issue
  linked_defects TEXT                         -- JSON list
);
"""


@contextmanager
def get_conn(path: str | None = None):
    conn = sqlite3.connect(path or db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Create all tables. Safe to call on every app start."""
    with get_conn() as conn:
        conn.executescript(SCHEMA)


# ---------------------------------------------------------------- writers
def add_project(name: str, base_url: str | None = None) -> int:
    with get_conn() as conn:
        return conn.execute(
            "INSERT INTO projects(name, base_url) VALUES (?, ?)", (name, base_url)
        ).lastrowid


def mark_project_done(project_id: int) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE projects SET status='done' WHERE id=?", (project_id,))


def add_requirement(project_id: int, text: str) -> int:
    with get_conn() as conn:
        return conn.execute(
            "INSERT INTO requirements(project_id, text) VALUES (?, ?)", (project_id, text)
        ).lastrowid


def add_test_case(project_id: int, title: str, steps: str,
                  expected_result: str | None = None,
                  requirement_id: int | None = None,
                  flow_type: str = "positive") -> int:
    with get_conn() as conn:
        return conn.execute(
            """INSERT INTO test_cases(project_id, requirement_id, title, steps,
                                      expected_result, flow_type)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (project_id, requirement_id, title, steps, expected_result, flow_type),
        ).lastrowid


def add_script(test_case_id: int, script: str) -> int:
    """Store automation script text; version auto-increments per test case."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS v FROM automation_scripts WHERE test_case_id=?",
            (test_case_id,),
        ).fetchone()
        return conn.execute(
            "INSERT INTO automation_scripts(test_case_id, script, version) VALUES (?, ?, ?)",
            (test_case_id, script, row["v"] + 1),
        ).lastrowid


def record_run(test_case_id: int, status: str, build_label: str | None = None,
               error_message: str | None = None, screenshot_path: str | None = None,
               run_type: str = "manual", script_id: int | None = None) -> int:
    with get_conn() as conn:
        return conn.execute(
            """INSERT INTO runs(test_case_id, script_id, build_label, status,
                                error_message, screenshot_path, run_type)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (test_case_id, script_id, build_label, status, error_message,
             screenshot_path, run_type),
        ).lastrowid


def add_defect(title: str, severity: str = "medium", project_id: int | None = None,
               test_case_id: int | None = None, run_id: int | None = None,
               screenshot_path: str | None = None) -> int:
    with get_conn() as conn:
        return conn.execute(
            """INSERT INTO defects(project_id, test_case_id, run_id, title, severity,
                                   screenshot_path)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (project_id, test_case_id, run_id, title, severity, screenshot_path),
        ).lastrowid


def set_flaky(test_case_id: int, flaky: bool) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE test_cases SET flaky=? WHERE id=?", (int(flaky), test_case_id))


# ---------------------------------------------------------------- flaky rule
def refresh_flaky(project_id: int | None = None) -> list[int]:
    """Flag a test as flaky when, for the SAME build label, it has both passed
    and failed. Returns the ids newly flagged. Flaky tests are skipped by the
    regression promotion. Use set_flaky(id, False) to clear a flag manually."""
    flagged: list[int] = []
    with get_conn() as conn:
        sql = """
            SELECT r.test_case_id
            FROM runs r JOIN test_cases t ON t.id = r.test_case_id
            WHERE t.flaky = 0 {proj}
            GROUP BY r.test_case_id, COALESCE(r.build_label, '')
            HAVING SUM(r.status = 'pass') > 0 AND SUM(r.status = 'fail') > 0
        """
        params: tuple = ()
        proj = ""
        if project_id is not None:
            proj = "AND t.project_id = ?"
            params = (project_id,)
        for row in conn.execute(sql.format(proj=proj), params).fetchall():
            tid = row["test_case_id"]
            if tid not in flagged:
                flagged.append(tid)
        for tid in flagged:
            conn.execute("UPDATE test_cases SET flaky=1 WHERE id=?", (tid,))
    return flagged


# ---------------------------------------------------------------- SQL verification
def _check_table_and_columns(conn, table: str, columns) -> None:
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    if table not in tables:
        raise ValueError(f"Unknown table: {table}")
    valid = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    for c in columns:
        if c not in valid:
            raise ValueError(f"Unknown column '{c}' in {table}")


def count_rows(table: str, **where) -> int:
    """Backend verification helper: count rows matching column=value filters."""
    with get_conn() as conn:
        _check_table_and_columns(conn, table, where.keys())
        clause = " AND ".join(f"{c} = ?" for c in where) or "1=1"
        return conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE {clause}", tuple(where.values())
        ).fetchone()[0]


def verify_row_exists(table: str, **where) -> bool:
    """e.g. verify_row_exists('defects', title='Login button broken')"""
    return count_rows(table, **where) > 0
