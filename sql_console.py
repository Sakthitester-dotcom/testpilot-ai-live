from __future__ import annotations
"""TestPilot AI - SQL console.

Read-only is enforced by SQLite itself (the connection is opened with mode=ro),
not by string checks. Writes need the toggle AND the admin password.

Env vars:
  ENABLE_SQL_CONSOLE=0     -> page is not registered at all
  ADMIN_PASSWORD=...       -> page asks for it before showing the console
  TESTPILOT_ENV=production -> console is NOT registered unless ADMIN_PASSWORD is set
"""
import hmac
import os
import sqlite3
from pathlib import Path

from db import db_path

MAX_ROWS = 500

PRESETS = {
    "Tables": "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name",
    "Test cases": "SELECT id, project_id, title, flow_type, flaky FROM test_cases ORDER BY id DESC",
    "Latest runs": "SELECT id, test_case_id, build_label, status, run_type, executed_at FROM runs ORDER BY id DESC LIMIT 50",
    "Open defects": "SELECT id, title, severity, status FROM defects WHERE status='open'",
    "Regression items": "SELECT suite_id, title, status FROM regression_items ORDER BY id DESC",
}


def _unique(names):
    seen, out = {}, []
    for n in names:
        seen[n] = seen.get(n, 0) + 1
        out.append(n if seen[n] == 1 else f"{n}_{seen[n]}")
    return out


def run_query(sql: str, allow_write: bool = False) -> dict:
    """Run ONE statement. Returns {columns, rows, truncated, message}."""
    sql = (sql or "").strip().rstrip(";").strip()
    if not sql:
        raise ValueError("Type a query first.")
    path = db_path()
    if allow_write:
        conn = sqlite3.connect(path)
    else:
        conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        cur = conn.execute(sql)  # sqlite3 refuses multiple statements here
        if cur.description is None:
            conn.commit()
            return {"columns": [], "rows": [], "truncated": False,
                    "message": f"OK - {cur.rowcount} row(s) affected"}
        columns = _unique([d[0] for d in cur.description])
        fetched = cur.fetchmany(MAX_ROWS + 1)
        truncated = len(fetched) > MAX_ROWS
        rows = []
        for i, r in enumerate(fetched[:MAX_ROWS]):
            row = {c: ("" if v is None else v if isinstance(v, (int, float, str)) else str(v))
                   for c, v in zip(columns, r)}
            row["__row"] = i
            rows.append(row)
        msg = f"{len(rows)} row(s)" + (f" (showing first {MAX_ROWS})" if truncated else "")
        return {"columns": columns, "rows": rows, "truncated": truncated, "message": msg}
    finally:
        conn.close()


def register_sql_console(route: str = "/sql") -> None:
    """Call once at startup, after init_db()."""
    if os.environ.get("ENABLE_SQL_CONSOLE", "1") != "1":
        return
    admin_pw = os.environ.get("ADMIN_PASSWORD", "")
    if os.environ.get("TESTPILOT_ENV") == "production" and not admin_pw:
        return  # never expose an unprotected SQL box in production

    from nicegui import ui

    @ui.page(route)
    def sql_page():
        with ui.column().classes("w-full max-w-5xl mx-auto p-2 sm:p-4 gap-3"):
            ui.label("SQL Console").classes("text-2xl font-bold")

            gate = ui.column().classes("w-full gap-2")
            console = ui.column().classes("w-full gap-3")
            console.set_visibility(not admin_pw)
            gate.set_visibility(bool(admin_pw))

            with gate:
                pw = ui.input("Admin password", password=True, password_toggle_button=True) \
                    .classes("w-full max-w-sm")

                def unlock():
                    if hmac.compare_digest(pw.value or "", admin_pw):
                        gate.set_visibility(False)
                        console.set_visibility(True)
                    else:
                        ui.notify("Wrong password", type="negative")

                pw.on("keydown.enter", unlock)
                ui.button("Unlock", on_click=unlock)

            with console:
                query = ui.textarea("SQL query", value=PRESETS["Tables"]) \
                    .props("outlined autogrow").classes("w-full font-mono")

                with ui.row().classes("w-full gap-2 items-center"):
                    for name, q in PRESETS.items():
                        ui.button(name, on_click=lambda q=q: query.set_value(q)) \
                            .props("outline dense no-caps size=sm")

                with ui.row().classes("w-full items-center gap-4"):
                    run_btn = ui.button("Run query", icon="play_arrow")
                    write_switch = ui.switch("Allow writes (INSERT/UPDATE/DELETE)")
                status = ui.label("").classes("text-sm")

                with ui.element("div").classes("w-full overflow-x-auto"):
                    table = ui.table(columns=[], rows=[], row_key="__row") \
                        .props("flat bordered dense").classes("w-full")

                def execute():
                    try:
                        res = run_query(query.value, allow_write=bool(write_switch.value))
                    except Exception as exc:
                        status.set_text(f"Error: {exc}")
                        status.classes(replace="text-sm text-negative")
                        return
                    table.columns = [{"name": c, "label": c, "field": c, "align": "left"}
                                     for c in res["columns"]]
                    table.rows = res["rows"]
                    table.update()
                    status.set_text(res["message"])
                    status.classes(replace="text-sm text-positive")

                run_btn.on_click(execute)
