"""TestPilot AI - sync app data into SQL (memory + backend verification + regression).

Your projects, defects and API Lab flows live in NiceGUI storage
(.nicegui/storage-general.json). sync_all() copies them into the SQL tables so
they can be checked in /sql and finished projects can be promoted into the
regression suite. Safe to run any number of times (no duplicates). Nothing is
ever deleted from SQL, so history is kept. Passwords, tokens and request
bodies are NOT copied.

Page: /sync  (admin password gate = same ADMIN_PASSWORD as /sql)
"""
from __future__ import annotations

import hmac
import json
import os

from db import get_conn, init_db, record_run
from regression import promote_project, verify_promotion

EXTRA_COLUMNS = {
    "projects": {"owner_email": "TEXT", "notes": "TEXT"},
    "defects": {
        "external_id": "TEXT", "owner_email": "TEXT", "module": "TEXT",
        "priority": "TEXT", "type": "TEXT", "description": "TEXT", "steps": "TEXT",
        "expected": "TEXT", "actual": "TEXT", "reported_by": "TEXT",
        "mismatch_percent": "REAL", "attachments": "TEXT",
    },
    "test_cases": {"source": "TEXT", "source_key": "TEXT", "owner_email": "TEXT"},
}


def ensure_columns(conn) -> None:
    """Add the extra columns to tables created earlier by db.init_db()."""
    for table, cols in EXTRA_COLUMNS.items():
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col, col_type in cols.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")


def _prepare() -> None:
    init_db()
    with get_conn() as conn:
        ensure_columns(conn)


def _s(value) -> str:
    return "" if value is None else str(value)


def _upsert(conn, table: str, match: dict, values: dict) -> None:
    where = " AND ".join(f"{k} = ?" for k in match)
    row = conn.execute(f"SELECT id FROM {table} WHERE {where}", tuple(match.values())).fetchone()
    if row:
        if values:
            sets = ", ".join(f"{k} = ?" for k in values)
            conn.execute(f"UPDATE {table} SET {sets} WHERE id = ?", (*values.values(), row["id"]))
        return
    data = {**match, **values}
    cols = ", ".join(data)
    marks = ", ".join("?" for _ in data)
    conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(data.values()))


def _project_id(conn, email: str, name: str, url=None, notes=None) -> int:
    values = {}
    if url is not None:
        values["base_url"] = _s(url)
    if notes is not None:
        values["notes"] = _s(notes)
    _upsert(conn, "projects", {"owner_email": email, "name": name}, values)
    return conn.execute("SELECT id FROM projects WHERE owner_email = ? AND name = ?",
                        (email, name)).fetchone()["id"]


def _iter_store():
    """Yield (kind, email, value) for keys like 'defects:<email>' in app storage."""
    from nicegui import app
    for key, value in list(app.storage.general.items()):
        if isinstance(key, str) and ":" in key:
            kind, email = key.split(":", 1)
            yield kind, email, value


def _flow_type(name: str) -> str:
    return "negative" if "negative" in name.lower() else "positive"


def sync_all() -> dict:
    """Copy projects, defects and API Lab flows/requests into SQL."""
    _prepare()
    out = {"projects": 0, "defects": 0, "test_cases": 0}
    with get_conn() as conn:
        for kind, email, value in _iter_store():
            if kind == "projects" and isinstance(value, dict):
                for name, info in value.items():
                    info = info if isinstance(info, dict) else {}
                    _project_id(conn, email, str(name), info.get("url"), info.get("notes"))
                    out["projects"] += 1

            elif kind == "defects" and isinstance(value, list):
                for d in value:
                    if not isinstance(d, dict) or not d.get("id"):
                        continue
                    attachments = d.get("attachments") or []
                    _upsert(conn, "defects",
                            {"owner_email": email, "external_id": str(d["id"])},
                            {"title": _s(d.get("title")),
                             "severity": _s(d.get("severity")).lower(),
                             "status": (_s(d.get("status")) or "open").lower(),
                             "module": _s(d.get("module")),
                             "priority": _s(d.get("priority")),
                             "type": _s(d.get("type")),
                             "description": _s(d.get("description")),
                             "steps": json.dumps(d.get("steps") or []),
                             "expected": _s(d.get("expected")),
                             "actual": _s(d.get("actual")),
                             "reported_by": _s(d.get("reported_by")),
                             "mismatch_percent": d.get("mismatch_percent"),
                             "attachments": json.dumps(attachments),
                             "screenshot_path": attachments[0] if attachments else None})
                    out["defects"] += 1

            elif kind == "api" and isinstance(value, dict):
                for pname, block in value.items():
                    if not isinstance(block, dict):
                        continue
                    pid = _project_id(conn, email, str(pname))
                    out["projects"] += 1
                    for fname, steps in (block.get("flows") or {}).items():
                        text = "\n".join(f"{i}. {s}" for i, s in enumerate(steps or [], 1))
                        _upsert(conn, "test_cases",
                                {"project_id": pid, "source": "api_flow", "source_key": str(fname)},
                                {"title": f"API flow: {fname}", "steps": text,
                                 "expected_result": "Every step passes",
                                 "flow_type": _flow_type(str(fname)), "owner_email": email})
                        out["test_cases"] += 1
                    for req in block.get("requests") or []:
                        if not isinstance(req, dict):
                            continue
                        name = _s(req.get("name"))
                        lines = [f"{_s(req.get('method')).upper()} {_s(req.get('url'))}".strip()]
                        for t in req.get("tests") or []:
                            if isinstance(t, dict):
                                lines.append(f"check {_s(t.get('kind'))} {_s(t.get('path'))}"
                                             f" = {_s(t.get('expected'))}")
                        _upsert(conn, "test_cases",
                                {"project_id": pid, "source": "api_request", "source_key": name},
                                {"title": f"API request: {name}", "steps": "\n".join(lines),
                                 "expected_result": "All checks pass",
                                 "flow_type": _flow_type(name), "owner_email": email})
                        out["test_cases"] += 1
    return out


def _app_data():
    projects, defects, cases = set(), set(), set()
    for kind, email, value in _iter_store():
        if kind == "projects" and isinstance(value, dict):
            projects.update((email, str(n)) for n in value)
        elif kind == "defects" and isinstance(value, list):
            defects.update((email, str(d["id"])) for d in value if isinstance(d, dict) and d.get("id"))
        elif kind == "api" and isinstance(value, dict):
            for pname, block in value.items():
                if not isinstance(block, dict):
                    continue
                projects.add((email, str(pname)))
                for fname in (block.get("flows") or {}):
                    cases.add((email, str(pname), "api_flow", str(fname)))
                for req in block.get("requests") or []:
                    if isinstance(req, dict):
                        cases.add((email, str(pname), "api_request", _s(req.get("name"))))
    return projects, defects, cases


def verify_sync() -> list[dict]:
    """Backend verification: every item the app holds must exist in SQL."""
    _prepare()
    projects, defects, cases = _app_data()
    with get_conn() as conn:
        sql_projects = {(r[0], r[1]) for r in conn.execute(
            "SELECT owner_email, name FROM projects WHERE owner_email IS NOT NULL")}
        sql_defects = {(r[0], r[1]) for r in conn.execute(
            "SELECT owner_email, external_id FROM defects WHERE external_id IS NOT NULL")}
        sql_cases = {tuple(r) for r in conn.execute(
            """SELECT p.owner_email, p.name, t.source, t.source_key
               FROM test_cases t JOIN projects p ON p.id = t.project_id
               WHERE t.source IN ('api_flow', 'api_request')""")}
    rows = []
    for label, want, have in (("Projects", projects, sql_projects),
                              ("Defects", defects, sql_defects),
                              ("API flows + requests", cases, sql_cases)):
        missing = len(want - have)
        rows.append({"label": label, "in_app": len(want), "in_sql": len(have),
                     "missing": missing, "result": "OK" if missing == 0 else "MISSING"})
    return rows


def register_sync_page(route: str = "/sync") -> None:
    """Call once in main.py. Also syncs automatically every time the app starts."""
    from nicegui import app, ui

    def _startup_sync():
        try:
            sync_all()
        except Exception as exc:  # never stop the app from starting
            print(f"[TestPilot] startup sync skipped: {exc}")

    app.on_startup(_startup_sync)

    admin_pw = os.environ.get("ADMIN_PASSWORD", "")
    if os.environ.get("ENABLE_SYNC_PAGE", "1") != "1":
        return
    if os.environ.get("TESTPILOT_ENV") == "production" and not admin_pw:
        return

    @ui.page(route)
    def sync_page():
        with ui.column().classes("w-full max-w-5xl mx-auto p-2 sm:p-4 gap-3"):
            ui.label("Data Sync & Regression").classes("text-2xl font-bold")
            gate = ui.column().classes("w-full gap-2")
            body = ui.column().classes("w-full gap-3")
            gate.set_visibility(bool(admin_pw))
            body.set_visibility(not admin_pw)

            with gate:
                pw = ui.input("Admin password", password=True, password_toggle_button=True) \
                    .classes("w-full max-w-sm")

                def unlock():
                    if hmac.compare_digest(pw.value or "", admin_pw):
                        gate.set_visibility(False)
                        body.set_visibility(True)
                    else:
                        ui.notify("Wrong password", type="negative")

                pw.on("keydown.enter", unlock)
                ui.button("Unlock", on_click=unlock)

            with body:
                ui.label("Step 1: copy your app data into SQL and verify it") \
                    .classes("text-lg font-semibold")
                ui.button("Sync now", icon="sync", on_click=lambda: do_sync())
                sync_status = ui.label("").classes("text-sm")
                with ui.element("div").classes("w-full overflow-x-auto"):
                    vtable = ui.table(
                        columns=[{"name": k, "label": l, "field": k, "align": "left"} for k, l in
                                 (("label", "Data"), ("in_app", "In app"), ("in_sql", "In SQL"),
                                  ("missing", "Missing"), ("result", "Result"))],
                        rows=[], row_key="label").props("flat bordered dense").classes("w-full")

                ui.separator()
                ui.label("Step 2: confirm what passed, then create the regression suite") \
                    .classes("text-lg font-semibold")
                project_sel = ui.select({}, label="Project").classes("w-full")
                cases_sel = ui.select({}, label="Test cases that PASSED in your latest run (you confirm)",
                                      multiple=True).props("use-chips").classes("w-full")
                build_in = ui.input("Build label", value="baseline-1").classes("w-full")
                ui.button("Confirm passed + create regression suite", icon="verified",
                          on_click=lambda: do_confirm())
                result = ui.label("").classes("text-sm")

                def refresh_projects():
                    with get_conn() as conn:
                        rows = conn.execute("SELECT id, name FROM projects ORDER BY id").fetchall()
                    project_sel.set_options({r["id"]: r["name"] for r in rows})

                def load_cases():
                    pid = project_sel.value
                    if not pid:
                        cases_sel.set_options({}, value=[])
                        return
                    with get_conn() as conn:
                        rows = conn.execute(
                            "SELECT id, title, flow_type FROM test_cases "
                            "WHERE project_id = ? AND flaky = 0 ORDER BY id", (pid,)).fetchall()
                    cases_sel.set_options(
                        {r["id"]: f"{r['title']} [{r['flow_type']}]" for r in rows},
                        value=[r["id"] for r in rows if r["flow_type"] == "positive"])

                project_sel.on_value_change(lambda _: load_cases())

                def do_sync():
                    try:
                        res = sync_all()
                        vtable.rows = verify_sync()
                        vtable.update()
                    except Exception as exc:
                        sync_status.set_text(f"Error: {exc}")
                        return
                    sync_status.set_text(f"Synced: {res['projects']} projects, "
                                         f"{res['defects']} defects, {res['test_cases']} test cases")
                    refresh_projects()

                def do_confirm():
                    pid, chosen = project_sel.value, (cases_sel.value or [])
                    if not pid or not chosen:
                        result.set_text("Pick a project and at least one test case that passed.")
                        return
                    build = (build_in.value or "baseline-1").strip()
                    try:
                        for tid in chosen:
                            record_run(int(tid), "pass", build_label=build, run_type="manual")
                        summary = promote_project(int(pid), f"{build} regression suite")
                        ok, msg = verify_promotion(int(pid), summary["suite_id"])
                    except Exception as exc:
                        result.set_text(f"Error: {exc}")
                        return
                    result.set_text(
                        f"Regression suite #{summary['suite_id']} created. Active: {summary['active']}, "
                        f"needs review: {summary['needs_review']}, known issue: {summary['known_issue']}, "
                        f"flaky excluded: {summary['excluded_flaky']}. "
                        f"SQL check: {'OK' if ok else 'MISMATCH'} ({msg})")

                refresh_projects()
