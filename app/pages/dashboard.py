from nicegui import ui, app

from app.components.sidebar import render_sidebar
from app.utils.defect_store import load_defects
from app.utils.project_store import project_names
from app.utils.stats_store import load_stats

OPEN_STATUSES = ('Open', 'In Progress', 'Retest')
DONE_STATUSES = ('Fixed', 'Closed')


def _percent(part: int, whole: int) -> str:
    return f'{round(part * 100 / whole)}%' if whole else '—'


@ui.page('/dashboard')
def dashboard():

    user = app.storage.user.get('user')

    if not user:
        ui.navigate.to('/')
        return

    email = user.get('email', 'unknown') if isinstance(user, dict) else str(user)
    projects = project_names(email)
    defects = load_defects(email)
    stats = load_stats(email)

    open_bugs = [d for d in defects if d.get('status') in OPEN_STATUSES]
    done_bugs = [d for d in defects if d.get('status') in DONE_STATUSES]
    serious_open = [d for d in open_bugs if d.get('severity') in ('Critical', 'High')]

    def stat_card(icon, value, label, detail='', target=None):
        card = ui.card().classes('tp-stat-card flex-grow' + (' cursor-pointer tp-clickable' if target else ''))
        if target:
            card.on('click', lambda: ui.navigate.to(target))
        with card:
            with ui.row().classes('items-center justify-between w-full'):
                ui.icon(icon, size='2rem').classes('tp-accent-text')
                if target:
                    ui.icon('arrow_forward').classes('text-grey-6')
            ui.label(str(value)).classes('text-3xl font-bold')
            ui.label(label).classes('text-grey-5')
            if detail:
                ui.label(detail).classes('text-xs text-grey-6')

    with ui.row().classes('w-full min-h-screen no-wrap gap-0 tp-dashboard'):

        # SHARED ICON SIDEBAR
        render_sidebar(user, 'Dashboard')

        # MAIN CONTENT
        with ui.column().classes('tp-main flex-grow p-6 md:p-8 gap-6'):

            with ui.row().classes('w-full items-center justify-between'):
                with ui.column().classes('gap-1'):
                    ui.label('MISSION CONTROL').classes('text-xs tp-accent-text font-bold tracking-widest')
                    ui.label('Dashboard').classes('text-3xl font-bold')
                    ui.label('Your AI-powered QA workspace').classes('text-grey-5')

                ui.icon('radar', size='2.5rem').classes('tp-accent-text')

            ui.separator()

            # OVERVIEW
            with ui.column().classes('w-full gap-3'):
                ui.label('Workspace Overview').classes('text-xl font-bold')

                with ui.row().classes('w-full gap-4 flex-wrap'):
                    stat_card('folder', len(projects), 'Total Projects',
                              ', '.join(projects[:3]) + ('…' if len(projects) > 3 else '') if projects else 'Create one on the Projects page',
                              '/projects')
                    stat_card('checklist', stats['cases_generated'], 'Test Cases Generated',
                              f"in {stats['generations']} generation(s)" if stats['generations'] else 'Generate some in AI Test Lab',
                              '/ai-test-lab')
                    stat_card('bug_report', len(defects), 'Reported Defects',
                              f'{len(open_bugs)} open · {len(done_bugs)} fixed/closed' if defects else 'No bugs reported yet',
                              '/defects')

                with ui.row().classes('w-full gap-4 flex-wrap'):
                    stat_card('language', stats['automation_runs'], 'Automation Runs',
                              f"{stats['cases_passed']}/{stats['cases_executed']} test cases passed · "
                              f"{_percent(stats['cases_passed'], stats['cases_executed'])} pass rate"
                              if stats['cases_executed'] else 'Run test cases in Browser Lab',
                              '/browser-lab')
                    stat_card('api', stats['api_flow_runs'], 'API Flow Runs',
                              f"{stats['api_steps_passed']}/{stats['api_steps']} steps passed · "
                              f"{_percent(stats['api_steps_passed'], stats['api_steps'])} pass rate"
                              if stats['api_steps'] else 'Run a flow in API Lab',
                              '/api-lab')
                    stat_card('priority_high', len(serious_open), 'Open Critical / High Bugs',
                              'Needs attention' if serious_open else 'Nothing urgent', '/defects')

            # RECENT ACTIVITY
            if stats['recent']:
                with ui.column().classes('w-full gap-3'):
                    ui.label('Recent Activity').classes('text-xl font-bold')
                    with ui.card().classes('tp-tool-card w-full gap-1'):
                        for item in stats['recent'][:8]:
                            with ui.row().classes('w-full no-wrap items-center justify-between gap-4'):
                                ui.label(item['text'])
                                ui.label(item['when']).classes('text-xs text-grey-6 whitespace-nowrap')

            # TESTING TOOLS
            with ui.column().classes('w-full gap-3'):
                with ui.row().classes('items-center justify-between w-full'):
                    ui.label('Testing Tools').classes('text-xl font-bold')
                    ui.label('YOUR QA TOOLKIT').classes('text-xs tp-accent-text tracking-widest')

                tools = [
                    ('psychology', 'AI Test Generator', 'Generate detailed manual test cases from your requirements.',
                     'REQUIREMENT ANALYSIS', '/ai-test-lab'),
                    ('language', 'Browser Automation', 'Run browser-based checks and validate application workflows.',
                     'WEB TESTING', '/browser-lab'),
                    ('api', 'API Testing Lab', 'Send API requests and inspect responses.', 'API VALIDATION', '/api-lab'),
                    ('bug_report', 'Defect Management', 'Review, organize and track testing defects.', 'BUG TRACKING', '/defects'),
                ]
                with ui.row().classes('w-full gap-4 flex-wrap'):
                    for icon, title, text, tag, target in tools:
                        with ui.card().classes('tp-tool-card flex-grow cursor-pointer tp-clickable').on(
                                'click', lambda t=target: ui.navigate.to(t)):
                            ui.icon(icon, size='2.2rem').classes('tp-accent-text')
                            ui.label(title).classes('text-lg font-bold')
                            ui.label(text).classes('text-grey-5')
                            ui.label(tag).classes('text-xs tp-accent-text tracking-widest')
