"""Usage counters for the Dashboard (per user, stored in app.storage.general)."""
from datetime import datetime

from nicegui import app

MAX_RECENT = 12


def _email() -> str:
    try:
        user = app.storage.user.get('user')
    except Exception:
        return 'unknown'
    return user.get('email', 'unknown') if isinstance(user, dict) else str(user or 'unknown')


def _key(email: str) -> str:
    return f'stats:{email or "unknown"}'


def load_stats(email: str) -> dict:
    stats = dict(app.storage.general.get(_key(email), {}))
    for field in ('cases_generated', 'generations', 'automation_runs', 'cases_executed', 'cases_passed',
                  'api_flow_runs', 'api_steps', 'api_steps_passed', 'visual_comparisons'):
        stats.setdefault(field, 0)
    stats.setdefault('recent', [])
    return stats


def _record(email: str, text: str, **increments) -> None:
    email = email or _email()
    stats = load_stats(email)
    for field, amount in increments.items():
        stats[field] = int(stats.get(field, 0)) + int(amount)
    stats['recent'] = ([{'when': f'{datetime.now():%d %b %Y, %H:%M}', 'text': text}] + list(stats['recent']))[:MAX_RECENT]
    app.storage.general[_key(email)] = stats


def record_cases_generated(count: int, email: str = '') -> None:
    if count:
        _record(email, f'🧠 Generated {count} test case(s) in AI Test Lab', cases_generated=count, generations=1)


def record_automation_run(executed: int, passed: int, project: str = '', email: str = '') -> None:
    if executed:
        where = f' · {project}' if project else ''
        _record(email, f'🌐 Browser Lab run: {passed}/{executed} passed{where}',
                automation_runs=1, cases_executed=executed, cases_passed=passed)


def record_api_flow(flow: str, steps: int, passed: int, project: str = '', email: str = '') -> None:
    if steps:
        where = f' · {project}' if project else ''
        _record(email, f'🔌 API flow "{flow}": {passed}/{steps} steps passed{where}',
                api_flow_runs=1, api_steps=steps, api_steps_passed=passed)


def record_visual_comparison(pairs: int, failed: int, email: str = '') -> None:
    if pairs:
        _record(email, f'🖼 Screenshot comparison: {pairs - failed}/{pairs} matched', visual_comparisons=pairs)
