"""Project memory: per user, per project name.

Remembers the tester's notes/specifications, the staging URL, the test data
field NAMES (never values) and the browser actions that worked for each step.
Stored in app.storage.general (.nicegui/storage-general.json).
"""
import re
from datetime import datetime

from nicegui import app

from app.utils.defect_store import load_defects

MAX_LEARNED_STEPS = 500


def _key(email: str) -> str:
    return f'projects:{email or "unknown"}'


def _all(email: str) -> dict:
    return dict(app.storage.general.get(_key(email), {}))


def _save_all(email: str, projects: dict) -> None:
    app.storage.general[_key(email)] = projects


def clean_name(name) -> str:
    return re.sub(r'\s+', ' ', str(name or '')).strip()[:60]


def step_key(text: str) -> str:
    text = re.sub(r'^\s*(?:step\s*)?\d+\s*[.):-]\s*', '', str(text or ''), flags=re.IGNORECASE)
    return re.sub(r'\s+', ' ', text).strip().lower()


def project_names(email: str) -> list:
    names = {clean_name(n) for n in _all(email)}
    names |= {clean_name(d.get('project')) for d in load_defects(email)}
    return sorted(n for n in names if n)


def get_project(email: str, name: str) -> dict:
    project = _all(email).get(clean_name(name), {})
    return {
        'notes': project.get('notes', ''),
        'url': project.get('url', ''),
        'data_keys': list(project.get('data_keys', [])),
        'learned': dict(project.get('learned', {})),
        'created': project.get('created', ''),
        'updated': project.get('updated', ''),
        'runs': int(project.get('runs', 0)),
    }


def save_project(email: str, name: str, **fields) -> None:
    name = clean_name(name)
    if not name:
        return
    projects = _all(email)
    project = dict(projects.get(name, {}))
    project.setdefault('created', f'{datetime.now():%d %b %Y, %H:%M}')
    for field in ('notes', 'url', 'data_keys', 'runs'):
        if field in fields and fields[field] is not None:
            project[field] = fields[field]
    project['updated'] = f'{datetime.now():%d %b %Y, %H:%M}'
    projects[name] = project
    _save_all(email, projects)


def delete_project(email: str, name: str) -> None:
    projects = _all(email)
    projects.pop(clean_name(name), None)
    _save_all(email, projects)


def remember_step(email: str, name: str, step_text: str, actions: list) -> None:
    name = clean_name(name)
    if not name or not actions:
        return
    projects = _all(email)
    project = dict(projects.get(name, {}))
    learned = dict(project.get('learned', {}))
    learned[step_key(step_text)] = actions
    if len(learned) > MAX_LEARNED_STEPS:
        for old in list(learned)[:len(learned) - MAX_LEARNED_STEPS]:
            learned.pop(old, None)
    project['learned'] = learned
    project.setdefault('created', f'{datetime.now():%d %b %Y, %H:%M}')
    projects[name] = project
    _save_all(email, projects)


def forget_step(email: str, name: str, step_text: str) -> None:
    projects = _all(email)
    project = dict(projects.get(clean_name(name), {}))
    learned = dict(project.get('learned', {}))
    if learned.pop(step_key(step_text), None) is not None:
        project['learned'] = learned
        projects[clean_name(name)] = project
        _save_all(email, projects)


def clear_learned(email: str, name: str) -> None:
    projects = _all(email)
    if clean_name(name) in projects:
        project = dict(projects[clean_name(name)])
        project['learned'] = {}
        projects[clean_name(name)] = project
        _save_all(email, projects)


class ProjectMemory:
    """Adapter used by the automation runner."""

    def __init__(self, email: str, project: str):
        self.email = email
        self.project = clean_name(project)

    def get(self, step_text: str):
        if not self.project:
            return None
        return get_project(self.email, self.project)['learned'].get(step_key(step_text))

    def put(self, step_text: str, actions: list):
        remember_step(self.email, self.project, step_text, actions)

    def forget(self, step_text: str):
        forget_step(self.email, self.project, step_text)
