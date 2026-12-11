"""Defect storage: kept per user email in app.storage.general, so bugs survive logout."""
from datetime import datetime

from nicegui import app

STATUSES = ['Open', 'In Progress', 'Fixed', 'Retest', 'Closed', 'Rejected']
SEVERITIES = ['Critical', 'High', 'Medium', 'Low']


def _key(email: str) -> str:
    return f'defects:{email or "unknown"}'


def load_defects(email: str) -> list:
    return list(app.storage.general.get(_key(email), []))


def save_defects(email: str, defects: list) -> None:
    app.storage.general[_key(email)] = defects


def add_defects(email: str, bugs: list) -> int:
    """Adds new bugs. Bugs with a 'dedupe_key' go through file_bug (no duplicates)."""
    plain = []
    added = 0
    for bug in bugs:
        if bug and bug.get('dedupe_key') and not bug.get('_direct'):
            outcome, _ = file_bug(email, dict(bug, _direct=True))
            added += outcome == 'new'
        elif bug:
            plain.append(bug)
    return added + _add_plain(email, plain)


def _add_plain(email: str, bugs: list) -> int:
    defects = load_defects(email)
    known = {d.get('id') for d in defects}
    added = 0
    for bug in bugs:
        if bug and bug.get('id') not in known:
            bug = dict(bug)
            bug.setdefault('assignee', '')
            bug.setdefault('notes', '')
            bug.setdefault('history', [f'{datetime.now():%d %b %Y, %H:%M} · Created ({bug.get("status", "Open")})'])
            defects.append(bug)
            known.add(bug['id'])
            added += 1
    save_defects(email, defects)
    return added


def update_defect(email: str, defect_id: str, changes: dict) -> None:
    defects = load_defects(email)
    for index, defect in enumerate(defects):
        if defect.get('id') == defect_id:
            updated = dict(defect)
            history = list(updated.get('history', []))
            for field, value in changes.items():
                if updated.get(field) != value and field in ('status', 'severity', 'assignee'):
                    history.append(f'{datetime.now():%d %b %Y, %H:%M} · {field.title()}: {updated.get(field) or "-"} → {value or "-"}')
                updated[field] = value
            updated['history'] = history
            defects[index] = updated
            break
    save_defects(email, defects)


def delete_defect(email: str, defect_id: str) -> None:
    save_defects(email, [d for d in load_defects(email) if d.get('id') != defect_id])


def count_defects(email: str) -> int:
    return len(load_defects(email))



CLOSED_STATUSES = ('Fixed', 'Retest', 'Closed')


def _now() -> str:
    return f'{datetime.now():%d %b %Y, %H:%M}'


def file_bug(email: str, bug: dict) -> tuple:
    """Files a bug unless the same project already has it.

    Returns (outcome, bug_id): 'new', 'updated' (still open, seen again),
    'reopened' (was fixed/closed, failed again) or 'rejected' (marked not a bug).
    """
    key = bug.get('dedupe_key')
    defects = load_defects(email)
    if key:
        project = (bug.get('project') or '').strip()
        for index, existing in enumerate(defects):
            if existing.get('dedupe_key') != key or (existing.get('project') or '').strip() != project:
                continue
            updated = dict(existing)
            history = list(updated.get('history', []))
            updated['occurrences'] = int(updated.get('occurrences', 1)) + 1
            updated['last_seen'] = _now()
            for field in ('actual', 'images', 'changes', 'ai_summary', 'regions'):
                if bug.get(field):
                    updated[field] = bug[field]
            if existing.get('status') == 'Rejected':
                outcome = 'rejected'
                history.append(f'{_now()} · Seen again (ignored: marked Rejected)')
            elif existing.get('status') in CLOSED_STATUSES:
                outcome = 'reopened'
                history.append(f'{_now()} · Reopened: failed again (was {existing.get("status")})')
                updated['status'] = 'Open'
            else:
                outcome = 'updated'
                history.append(f'{_now()} · Seen again (occurrence {updated["occurrences"]})')
            updated['history'] = history
            defects[index] = updated
            save_defects(email, defects)
            return outcome, existing['id']

    bug = {k: v for k, v in bug.items() if k != '_direct'}
    bug.setdefault('occurrences', 1)
    bug.setdefault('last_seen', _now())
    _add_plain(email, [bug])
    return 'new', bug['id']
