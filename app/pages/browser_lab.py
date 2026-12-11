import asyncio
import io
from datetime import datetime

from nicegui import ui, app
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from app.agents.ai_client import ask_ai
from app.automation.case_loader import load_cases_from_excel
from app.automation.runner import SENSITIVE_KEY, Callbacks, CaseRunner, launch_browser
from app.components.sidebar import render_sidebar
from app.components.copilot import ask_about_failure
from app.utils.defect_store import file_bug
from app.utils.project_store import ProjectMemory, clean_name, get_project, project_names, save_project
from app.utils.stats_store import record_automation_run

ASSISTANT_NAME = 'Asha'
DEFAULT_DATA_KEYS = ['mobile', 'name', 'email', 'pan', 'dob', 'card_number', 'card_expiry', 'card_cvv', 'card_holder']
STATUS_COLORS = {'Passed': '#1E8449', 'Failed': '#B00020', 'Blocked': '#B7950B', 'Error': '#7D3C98',
                 'Stopped': '#5D6D7E', 'Not Run': '#808B96'}
STEP_ICONS = {'passed': ('check_circle', '#1E8449'), 'failed': ('cancel', '#B00020'),
              'blocked': ('block', '#B7950B'), 'skipped': ('remove_circle_outline', '#808B96'),
              'pending': ('radio_button_unchecked', '#808B96')}
SEVERITY_FROM_PRIORITY = {'critical': ('Critical', 'P1'), 'high': ('High', 'P2'), 'medium': ('Medium', 'P3'), 'low': ('Low', 'P4')}

# Original illustration: a QA tester with a tablet, waving. Pure SVG + CSS animation.
ASHA_SVG = """
<svg class="asha-svg" viewBox="0 0 140 170" xmlns="http://www.w3.org/2000/svg" aria-label="Asha, your QA assistant">
  <ellipse cx="70" cy="164" rx="42" ry="5" fill="rgba(0,0,0,.12)"/>
  <!-- blazer -->
  <path d="M26 166 C26 128 40 112 70 112 C100 112 114 128 114 166 Z" fill="#713B46"/>
  <path d="M58 113 L70 136 L82 113 Z" fill="#FFFFFF"/>
  <path d="M58 113 L64 150 L70 136 Z" fill="#5A2E38"/>
  <path d="M82 113 L76 150 L70 136 Z" fill="#5A2E38"/>
  <!-- ID badge -->
  <line x1="88" y1="118" x2="92" y2="134" stroke="#E9D2D8" stroke-width="1.5"/>
  <rect x="86" y="134" width="14" height="18" rx="2" fill="#FFFFFF"/>
  <rect x="89" y="137" width="8" height="6" rx="1" fill="#C18A98"/>
  <rect x="89" y="145" width="8" height="1.6" fill="#B9A3AA"/>
  <rect x="89" y="148" width="6" height="1.6" fill="#B9A3AA"/>
  <!-- neck -->
  <rect x="63" y="98" width="14" height="16" rx="5" fill="#B97A57"/>
  <!-- hair back + bun -->
  <circle cx="70" cy="40" r="11" fill="#2A1A16"/>
  <path d="M42 70 C40 46 52 34 70 34 C88 34 100 46 98 70 L98 92 C92 96 48 96 42 92 Z" fill="#2A1A16"/>
  <!-- face -->
  <ellipse cx="70" cy="72" rx="23" ry="27" fill="#C98B62"/>
  <path d="M47 62 C52 46 64 42 74 44 C86 46 94 54 94 64 C86 56 74 52 60 56 C54 58 50 60 47 62 Z" fill="#2A1A16"/>
  <!-- glasses -->
  <g fill="none" stroke="#3B2A2E" stroke-width="1.6">
    <rect x="52" y="66" width="14" height="10" rx="4"/>
    <rect x="74" y="66" width="14" height="10" rx="4"/>
    <line x1="66" y1="70" x2="74" y2="70"/>
  </g>
  <!-- eyes -->
  <g class="asha-eyes" fill="#2A1A16">
    <ellipse cx="59" cy="71" rx="2.2" ry="2.6"/>
    <ellipse cx="81" cy="71" rx="2.2" ry="2.6"/>
  </g>
  <!-- smile, earrings -->
  <path d="M62 86 Q70 92 78 86" fill="none" stroke="#8E3B46" stroke-width="2" stroke-linecap="round"/>
  <circle cx="47" cy="80" r="1.8" fill="#E8C66A"/>
  <circle cx="93" cy="80" r="1.8" fill="#E8C66A"/>
  <!-- tablet arm -->
  <path d="M34 140 C34 128 40 122 48 122 L52 140 Z" fill="#5A2E38"/>
  <rect x="30" y="128" width="30" height="34" rx="3" fill="#2F2A35" transform="rotate(-8 45 145)"/>
  <rect x="33" y="131" width="24" height="27" rx="2" fill="#F3ECEE" transform="rotate(-8 45 145)"/>
  <g stroke="#1E8449" stroke-width="2" fill="none" stroke-linecap="round" transform="rotate(-8 45 145)">
    <path d="M36 137 l2 2 l4 -4"/><path d="M36 145 l2 2 l4 -4"/>
  </g>
  <g fill="#B9A3AA" transform="rotate(-8 45 145)">
    <rect x="44" y="136" width="10" height="2"/><rect x="44" y="144" width="10" height="2"/><rect x="44" y="152" width="8" height="2"/>
  </g>
  <circle cx="40" cy="160" r="5" fill="#C98B62"/>
  <!-- waving arm -->
  <g class="asha-wave">
    <path d="M104 124 C112 114 116 102 118 92" stroke="#713B46" stroke-width="11" stroke-linecap="round" fill="none"/>
    <circle cx="119" cy="86" r="6" fill="#C98B62"/>
  </g>
</svg>
"""


def results_excel(results: list, executed_on: str, project: str) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Execution Results'
    headers = ['Test Case ID', 'Project', 'Test Scenario', 'Test Steps', 'Expected Result', 'Priority', 'Status',
               'Failed Step', 'Actual Result / Reason', 'Bug ID', 'Duration (s)', 'Final URL', 'Executed On']
    sheet.append(headers)
    fills = {'Passed': 'C8E6C9', 'Failed': 'F8BBD0', 'Blocked': 'FFF59D', 'Error': 'E1BEE7', 'Stopped': 'E0E0E0'}
    for result in results:
        case = result.case
        sheet.append([
            case['id'], project, case['scenario'], '\n'.join(f'{i}. {s}' for i, s in enumerate(case['steps'], start=1)),
            case.get('expected_result', ''), case.get('priority', ''), result.status, result.failed_step,
            result.reason, result.bug_id, result.duration, result.final_url, executed_on,
        ])
        status_cell = sheet.cell(row=sheet.max_row, column=7)
        if result.status in fills:
            status_cell.fill = PatternFill('solid', fgColor=fills[result.status])
        status_cell.font = Font(bold=True)
    for cell in sheet[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='713B46')
        cell.alignment = Alignment(horizontal='center', vertical='center')
    for column, width in zip('ABCDEFGHIJKLM', [14, 20, 45, 60, 45, 10, 11, 40, 55, 26, 12, 40, 20]):
        sheet.column_dimensions[column].width = width
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical='top', wrap_text=True)
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = sheet.dimensions
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def build_bug(result, bug_id: str, reporter: str, reported_on: str, base_url: str, project: str) -> dict:
    case = result.case
    severity, priority = SEVERITY_FROM_PRIORITY.get(str(case.get('priority', '')).strip().lower(), ('Medium', 'P3'))
    failed = next((s for s in result.steps if s.status == 'failed'), None)
    screenshot = (failed.screenshot if failed and failed.screenshot else result.final_screenshot)
    return {
        'id': bug_id,
        'project': project,
        'dedupe_key': f"auto:{case['id']}:{case['scenario']}".lower(),
        'title': f"{case['id']} failed: {case['scenario']}"[:120],
        'module': 'Browser Lab (automated run)',
        'severity': severity,
        'priority': priority,
        'status': 'Open',
        'type': 'Functional',
        'description': f"Automated execution of test case {case['id']} failed at: {result.failed_step or '-'}",
        'steps': [f"Open {base_url}"] + list(case['steps']),
        'expected': case.get('expected_result') or 'All steps complete successfully.',
        'actual': f"{result.reason}\nFailed at: {result.failed_step or '-'}\nURL: {result.final_url or '-'}",
        'regions': [],
        'attachments': ['screenshot at failure'],
        'reported_by': reporter,
        'reported_on': reported_on,
        'images': {'actual': screenshot} if screenshot else {},
    }


@ui.page('/browser-lab')
def browser_lab():
    user = app.storage.user.get('user')
    if not user:
        ui.navigate.to('/')
        return

    reporter = user.get('email', 'unknown') if isinstance(user, dict) else str(user)
    state = {'cases': [], 'results': [], 'running': False, 'stop': False, 'executed_on': '', 'project': ''}
    data_rows = [{'key': key, 'value': ''} for key in DEFAULT_DATA_KEYS]

    with ui.row().classes('w-full min-h-screen no-wrap gap-0 tp-dashboard'):
        render_sidebar(user, 'Browser Lab')

        with ui.column().classes('tp-main flex-grow p-6 md:p-8 gap-6'):
            ui.label('AUTOMATION LAB').classes('text-xs tp-accent-text font-bold tracking-widest')
            ui.label('Browser Lab').classes('text-3xl font-bold')
            ui.label(f'Run your generated test cases in a real browser. Click {ASSISTANT_NAME} (bottom right) '
                     'for the quick way, or use the form below.').classes('text-grey-5')
            ui.separator()

            # ---------- shared handlers ----------
            async def on_excel(event):
                file = event.file
                try:
                    data = await file.read()
                    state['cases'] = load_cases_from_excel(data)
                except Exception as exc:
                    ui.notify(f'Could not read {file.name}: {exc}', type='negative', multi_line=True)
                    return
                case_table.rows = [
                    {'id': c['id'], 'scenario': c['scenario'], 'priority': c['priority'], 'steps': len(c['steps'])}
                    for c in state['cases']
                ]
                case_table.selected = list(case_table.rows)
                case_table.update()
                sheet_status.text = f'✅ {file.name} · {len(state["cases"])} test case(s)'
                ui.notify(f'{len(state["cases"])} test case(s) loaded from {file.name}', type='positive')
                event.sender.reset()

            def sync_project(target, value):
                if target.value == value:
                    return
                if value and value not in target.options:
                    target.options = sorted(set(target.options) | {value})
                    target.update()
                target.value = value

            def apply_project(name):
                name = clean_name(name)
                state['project'] = name
                if not name:
                    return
                project = get_project(reporter, name)
                if project['url'] and not (base_url.value or '').strip():
                    base_url.value = project['url']
                if project['notes'] and not (notes.value or '').strip():
                    notes.value = project['notes']
                known = {r['key'] for r in data_rows}
                added = [k for k in project['data_keys'] if k not in known]
                for key in added:
                    data_rows.append({'key': key, 'value': ''})
                if added:
                    data_editor.refresh()

            # ---------- 1. TEST CASES ----------
            with ui.card().classes('tp-tool-card w-full'):
                ui.label('1 · TEST CASES').classes('tp-accent-text font-bold tracking-widest')
                ui.label('Upload the Excel file downloaded from AI Test Lab (or any sheet with Test Steps and Expected Result columns).').classes('text-grey-5')
                ui.upload(label='Click + or drop the .xlsx file here', on_upload=on_excel,
                          auto_upload=True, max_files=1).classes('w-full tp-uploader').props('accept=.xlsx')
                case_table = ui.table(
                    columns=[
                        {'name': 'id', 'label': 'ID', 'field': 'id', 'align': 'left', 'sortable': True},
                        {'name': 'scenario', 'label': 'Scenario', 'field': 'scenario', 'align': 'left'},
                        {'name': 'priority', 'label': 'Priority', 'field': 'priority', 'align': 'left', 'sortable': True},
                        {'name': 'steps', 'label': 'Steps', 'field': 'steps', 'align': 'center'},
                    ],
                    rows=[], row_key='id', selection='multiple', pagination=10,
                ).classes('w-full tp-case-table').props('flat bordered wrap-cells no-data-label="No test cases loaded yet"')

            # ---------- 2. PROJECT, SITE & SETTINGS ----------
            with ui.card().classes('tp-tool-card w-full'):
                ui.label('2 · PROJECT, SITE & STEPS').classes('tp-accent-text font-bold tracking-widest')
                with ui.row().classes('w-full gap-4 no-wrap tp-form-row'):
                    project_select = ui.select(
                        project_names(reporter), label='Project', with_input=True, new_value_mode='add-unique', clearable=True,
                        value=app.storage.user.get('browser_lab_project') or None,
                    ).props('outlined dense').classes('w-64')
                    base_url = ui.input('Staging URL', placeholder='https://staging.example.com',
                                        value=app.storage.user.get('browser_lab_url', '')).props('outlined dense').classes('flex-grow')
                notes = ui.textarea(
                    'Steps & specifications for this run',
                    placeholder='Anything the automation should know, e.g.\n'
                                '• To reach the loan form: Products menu → Personal Loan → Apply Now\n'
                                '• Close the cookie banner first\n'
                                '• Success message is "Application submitted"',
                ).props('outlined autogrow').classes('w-full')
                with ui.row().classes('w-full gap-6 items-center flex-wrap'):
                    headed = ui.switch('Show browser window', value=True)
                    keep_session = ui.switch('Keep login between test cases', value=True)
                    auto_bugs = ui.switch('Create bugs for failed cases', value=True)
                    use_memory = ui.switch('Use project memory', value=True).tooltip(
                        'Replay steps that worked in earlier runs of this project (faster, fewer AI calls)')
                    slow_mo = ui.number('Slow motion (ms)', value=300, min=0, max=3000, step=100).props('outlined dense').classes('w-40')
                ui.label('Use staging only. Never run against production or real payment gateways.').classes('text-xs text-grey-6')
                project_select.on_value_change(lambda e: (apply_project(e.value), sync_project(popup_project, e.value)))

            # ---------- 3. TEST DATA ----------
            with ui.card().classes('tp-tool-card w-full'):
                ui.label('3 · TEST DATA').classes('tp-accent-text font-bold tracking-widest')
                ui.label('Values the AI can type into forms. OTPs and anything missing will be asked during the run. '
                         'Card details, CVV, OTP and passwords are masked and never saved.').classes('text-grey-5')

                @ui.refreshable
                def data_editor():
                    with ui.grid(columns='200px 1fr 40px').classes('w-full gap-2 items-center'):
                        for row in data_rows:
                            ui.input(value=row['key'], placeholder='key e.g. mobile').props('outlined dense').on_value_change(
                                lambda e, r=row: r.update(key=(e.value or '').strip().replace(' ', '_')))
                            secret = bool(SENSITIVE_KEY.search(row['key']))
                            ui.input(value=row['value'], placeholder='value', password=secret,
                                     password_toggle_button=secret).props('outlined dense').on_value_change(
                                lambda e, r=row: r.update(value=e.value or ''))
                            ui.button(icon='close', on_click=lambda r=row: (data_rows.remove(r), data_editor.refresh())).props('flat round dense')

                data_editor()
                ui.button('Add field', icon='add', on_click=lambda: (data_rows.append({'key': '', 'value': ''}), data_editor.refresh())).props('flat').classes('tp-secondary')

            # ---------- RUN CONTROLS ----------
            with ui.row().classes('w-full items-center gap-4'):
                run_button = ui.button('Run Selected Test Cases', icon='play_arrow').classes('tp-primary px-6')
                stop_button = ui.button('Stop', icon='stop').props('flat').classes('tp-secondary')
                stop_button.disable()
                progress_label = ui.label('').classes('text-grey-6')
            progress = ui.linear_progress(value=0, show_value=False).classes('w-full').props('rounded color=primary')
            progress.visible = False

            # ---------- LIVE VIEW ----------
            with ui.row().classes('w-full gap-4 no-wrap tp-live-row') as live_row:
                with ui.card().classes('tp-tool-card flex-1 min-w-0'):
                    ui.label('LIVE LOG').classes('tp-accent-text font-bold tracking-widest')
                    log_area = ui.scroll_area().classes('w-full tp-log')
                with ui.card().classes('tp-tool-card flex-1 min-w-0'):
                    ui.label('LIVE SCREEN').classes('tp-accent-text font-bold tracking-widest')
                    live_image = ui.image('').classes('w-full tp-shot')
            live_row.visible = False

            # ---------- INPUT-NEEDED DIALOG (OTP etc.) ----------
            ask = {'future': None}
            with ui.dialog().props('persistent') as ask_dialog, ui.card().classes('w-96'):
                ui.label('🔐 Input needed').classes('text-lg font-bold')
                ask_question = ui.label('')
                ask_input = ui.input('Value').props('outlined autofocus').classes('w-full')
                with ui.row().classes('w-full justify-end gap-2'):
                    def answer(value):
                        if ask['future'] and not ask['future'].done():
                            ask['future'].set_result(value)
                        ask_dialog.close()

                    ui.button('Skip', on_click=lambda: answer(None)).props('flat').classes('tp-secondary')
                    ui.button('Continue', on_click=lambda: answer(ask_input.value or None)).classes('tp-primary')
                ask_input.on('keydown.enter', lambda: answer(ask_input.value or None))

            class PageCallbacks(Callbacks):
                async def log(self, text, level='info'):
                    try:
                        with log_area:
                            ui.label(text).classes(f'tp-log-line tp-log-{level}')
                        log_area.scroll_to(percent=1.0)
                    except Exception:
                        pass

                async def screenshot(self, data_url):
                    try:
                        live_image.set_source(data_url)
                    except Exception:
                        pass

                async def ask_user(self, question, secret):
                    loop = asyncio.get_running_loop()
                    ask['future'] = loop.create_future()
                    ask_question.text = question
                    ask_input.value = ''
                    ask_input.props(f'type={"password" if secret else "text"}')
                    ask_dialog.open()
                    await self.log(f'⏸ Waiting for tester: {question}', 'warn')
                    try:
                        for _ in range(300):
                            if ask['future'].done() or state['stop']:
                                break
                            await asyncio.sleep(1)
                        if not ask['future'].done():
                            ask_dialog.close()
                            return None
                        return ask['future'].result()
                    finally:
                        ask['future'] = None

                def should_stop(self):
                    return state['stop']

            # ---------- RUN ----------
            async def run_selected():
                if state['running']:
                    return
                selected_ids = [row['id'] for row in case_table.selected]
                cases = [c for c in state['cases'] if c['id'] in selected_ids]
                url = (base_url.value or '').strip()
                if not cases:
                    ui.notify('Upload test cases and select at least one', type='warning')
                    return
                if not url.startswith(('http://', 'https://')):
                    ui.notify('Enter the staging URL, starting with http:// or https://', type='warning')
                    return
                project = clean_name(project_select.value)
                run_notes = (notes.value or '').strip()
                app.storage.user['browser_lab_url'] = url
                app.storage.user['browser_lab_project'] = project
                test_data = {r['key']: r['value'] for r in data_rows if r['key'] and r['value']}
                if project:
                    previous = get_project(reporter, project)
                    save_project(reporter, project, url=url, notes=run_notes,
                                 data_keys=sorted({r['key'] for r in data_rows if r['key']} | set(previous['data_keys'])),
                                 runs=previous['runs'] + 1)
                memory = ProjectMemory(reporter, project) if project and use_memory.value else None

                try:
                    from playwright.async_api import async_playwright
                except ImportError:
                    ui.notify('Playwright is not installed. Run: pip install playwright && playwright install chromium', type='negative', multi_line=True)
                    return

                state.update(running=True, stop=False, results=[], executed_on=f'{datetime.now():%d %b %Y, %H:%M}', project=project,
                             bug_outcomes={})
                results_view.refresh()
                run_button.props('loading')
                stop_button.enable()
                live_row.visible = True
                progress.visible = True
                progress.value = 0
                log_area.clear()
                set_bubble(f'Running {len(cases)} test case(s)… I will tell you how it went.')
                callbacks = PageCallbacks()
                stamp = datetime.now()

                try:
                    async with async_playwright() as playwright:
                        try:
                            browser = await launch_browser(playwright, headed.value, int(slow_mo.value or 0))
                        except Exception as exc:
                            ui.notify(f'Could not start the browser: {str(exc).splitlines()[0]}. '
                                      'Try: playwright install chromium', type='negative', multi_line=True)
                            return
                        context = await browser.new_context(viewport={'width': 1366, 'height': 768})
                        page = await context.new_page()
                        try:
                            for index, case in enumerate(cases, start=1):
                                if state['stop']:
                                    break
                                progress_label.text = f'Running {index} of {len(cases)}: {case["id"]}'
                                await callbacks.log(f'━━ {case["id"]} · {case["scenario"]}', 'title')
                                if not keep_session.value and index > 1:
                                    await context.close()
                                    context = await browser.new_context(viewport={'width': 1366, 'height': 768})
                                    page = await context.new_page()
                                runner = CaseRunner(page, url, dict(test_data), callbacks, ask_ai, notes=run_notes, memory=memory)
                                result = await runner.run_case(case, start_fresh=True)
                                if result.status == 'Failed' and auto_bugs.value:
                                    bug_id = f'BUG-AUT-{stamp:%Y%m%d-%H%M%S}-{index:02d}'
                                    outcome, filed_id = file_bug(reporter, build_bug(result, bug_id, reporter, state['executed_on'], url, project))
                                    result.bug_id = filed_id
                                    state['bug_outcomes'][outcome] = state['bug_outcomes'].get(outcome, 0) + 1
                                    messages = {
                                        'new': f'🐞 Bug {filed_id} created',
                                        'updated': f'🐞 Already reported as {filed_id} — marked as seen again (no duplicate filed)',
                                        'reopened': f'🐞 {filed_id} was fixed but failed again — reopened',
                                        'rejected': f'🐞 Matches {filed_id}, which was marked Rejected — not filed',
                                    }
                                    await callbacks.log(messages[outcome], 'error')
                                state['results'].append(result)
                                progress.value = index / len(cases)
                                results_view.refresh()
                        finally:
                            await browser.close()
                except Exception as exc:
                    ui.notify(f'Run failed: {exc}', type='negative', multi_line=True)
                finally:
                    state['running'] = False
                    run_button.props(remove='loading')
                    stop_button.disable()
                    progress_label.text = 'Run stopped' if state['stop'] else 'Run finished'
                    results_view.refresh()
                    results = state['results']
                    passed = sum(r.status == 'Passed' for r in results)
                    record_automation_run(len(results), passed, state.get('project', ''), reporter)
                    failed = sum(r.status in ('Failed', 'Error') for r in results)
                    blocked = sum(r.status == 'Blocked' for r in results)
                    outcomes = state.get('bug_outcomes', {})
                    if results:
                        message = f'Done! {passed} of {len(results)} passed.'
                        if failed:
                            parts = []
                            if outcomes.get('new'):
                                parts.append(f"logged {outcomes['new']} new bug(s)")
                            if outcomes.get('updated'):
                                parts.append(f"{outcomes['updated']} already reported (no duplicates)")
                            if outcomes.get('reopened'):
                                parts.append(f"reopened {outcomes['reopened']}")
                            message += f' {failed} failed' + (': ' + ', '.join(parts) if parts else '') + '.'
                        if blocked:
                            message += f' {blocked} blocked — adding clearer steps for those will help next time.'
                        set_bubble(message)
                    ui.notify(f'{passed} of {len(results)} test case(s) passed',
                              type='positive' if results and passed == len(results) else 'warning')

            def stop_run():
                state['stop'] = True
                stop_button.disable()
                progress_label.text = 'Stopping after the current action…'
                if ask['future'] and not ask['future'].done():
                    ask['future'].set_result(None)
                    ask_dialog.close()

            async def rerun_failed():
                failed_ids = {r.case['id'] for r in state['results'] if r.status in ('Failed', 'Error', 'Blocked', 'Stopped')}
                if not failed_ids:
                    ui.notify('Nothing to re-run', type='info')
                    return
                case_table.selected = [row for row in case_table.rows if row['id'] in failed_ids]
                case_table.update()
                with run_button:  # the clicked button is rebuilt during the run; use a stable context
                    await run_selected()

            run_button.on_click(run_selected)
            stop_button.on_click(stop_run)

            # ---------- RESULTS ----------
            preview_dialog = ui.dialog().props('maximized')
            with preview_dialog, ui.card().classes('w-full h-full items-center'):
                with ui.row().classes('w-full justify-between items-center'):
                    preview_title = ui.label('').classes('text-xl font-bold')
                    ui.button(icon='close', on_click=preview_dialog.close).props('flat round')
                preview_image = ui.image('').classes('max-w-full').style('max-height: 85vh; object-fit: contain')

            def open_preview(src, caption):
                preview_title.text = caption
                preview_image.set_source(src)
                preview_dialog.open()

            def add_specs(lines):
                existing = (notes.value or '').rstrip()
                fresh = [line for line in lines if line not in existing]
                if fresh:
                    notes.value = (existing + '\n' if existing else '') + '\n'.join('• ' + line for line in fresh)
                if state.get('project'):
                    save_project(reporter, state['project'], notes=notes.value)

            async def rerun_one(case_id):
                case_table.selected = [row for row in case_table.rows if row['id'] == case_id]
                case_table.update()
                with run_button:
                    await run_selected()

            def ask_meera(result):
                ask_about_failure(result, notes.value or '', {r['key']: r['value'] for r in data_rows if r['key']},
                                  (base_url.value or '').strip(), state.get('project', ''),
                                  on_add_specs=add_specs, on_rerun=rerun_one)

            @ui.refreshable
            def results_view():
                results = state['results']
                if not results:
                    return
                counts = {s: sum(r.status == s for r in results) for s in ('Passed', 'Failed', 'Blocked')}
                with ui.row().classes('w-full items-center justify-between'):
                    ui.label('Execution Results' + (f' · {state["project"]}' if state['project'] else '')).classes('text-xl font-bold')
                    with ui.row().classes('gap-2'):
                        if not state['running'] and any(r.status != 'Passed' for r in results):
                            ui.button('Re-run failed', icon='replay', on_click=rerun_failed).props('flat').classes('tp-secondary')
                        ui.button('Download Results (Excel)', icon='download', on_click=lambda: ui.download.content(
                            results_excel(state['results'], state['executed_on'], state['project']),
                            f'TestPilot_Execution_{datetime.now():%Y%m%d_%H%M}.xlsx')).classes('tp-primary')
                with ui.row().classes('w-full gap-4 flex-wrap'):
                    for label, value in (('Executed', len(results)), ('Passed', counts['Passed']),
                                         ('Failed', counts['Failed']), ('Blocked', counts['Blocked'])):
                        with ui.card().classes('tp-stat-card flex-grow'):
                            ui.label(str(value)).classes('text-3xl font-bold')
                            ui.label(label).classes('text-grey-5')

                for result in results:
                    case = result.case
                    color = STATUS_COLORS.get(result.status, '#808B96')
                    with ui.expansion(f"{case['id']}  ·  {case['scenario']}", icon='fact_check').classes(
                            'w-full tp-defect').style(f'border-left-color: {color} !important'):
                        with ui.row().classes('items-center gap-2'):
                            ui.label(result.status.upper()).classes('tp-chip').style(f'background: {color}; color: #fff')
                            ui.label(f'{result.duration}s').classes('tp-chip tp-chip-outline')
                            if result.bug_id:
                                ui.button(result.bug_id, icon='bug_report',
                                          on_click=lambda: ui.navigate.to('/defects')).props('flat dense').classes('tp-secondary')
                        if result.reason:
                            ui.label(result.reason).classes('whitespace-pre-line')
                        if result.failed_step:
                            ui.label(f'Failed at: {result.failed_step}').classes('text-grey-6')
                        if result.status != 'Passed':
                            ui.button('💬 Ask Meera why', on_click=lambda r=result: ask_meera(r)).props(
                                'flat dense no-caps').classes('tp-secondary')
                        for step in result.steps:
                            icon, icon_color = STEP_ICONS.get(step.status, STEP_ICONS['pending'])
                            with ui.row().classes('w-full no-wrap items-start gap-3 tp-step-row'):
                                ui.icon(icon).style(f'color: {icon_color}; font-size: 22px; margin-top: 2px')
                                with ui.column().classes('flex-grow gap-0 min-w-0'):
                                    ui.label(f'{step.number}. {step.text}').classes('font-bold')
                                    for action in step.actions:
                                        ui.label(action).classes('text-xs text-grey-6 font-mono')
                                    if step.error:
                                        ui.label(step.error).classes('text-xs').style(f'color: {icon_color}')
                                if step.screenshot:
                                    ui.image(step.screenshot).classes('tp-step-thumb').on(
                                        'click', lambda s=step.screenshot, c=f"{case['id']} · step {step.number}": open_preview(s, c))

            results_view()

    # ---------- ASHA: quick-start assistant ----------
    with ui.dialog() as launch_dialog, ui.card().classes('tp-launch-card'):
        with ui.row().classes('w-full items-center no-wrap gap-3'):
            ui.html(ASHA_SVG, sanitize=False).classes('tp-asha-mini')
            with ui.column().classes('gap-0'):
                ui.label(f"Hi, I'm {ASSISTANT_NAME}!").classes('text-xl font-bold')
                ui.label('Give me the test cases and the steps to follow. I will run them for you.').classes('text-grey-6')
            ui.space()
            ui.button(icon='close', on_click=launch_dialog.close).props('flat round dense')

        ui.label('📄 Test case sheet').classes('tp-launch-label')
        ui.upload(label='Click + or drop the .xlsx from AI Test Lab', on_upload=on_excel,
                  auto_upload=True, max_files=1).classes('w-full tp-uploader').props('accept=.xlsx')
        sheet_status = ui.label('No sheet loaded yet').classes('text-sm text-grey-6')

        with ui.row().classes('w-full gap-3 no-wrap tp-form-row'):
            popup_project = ui.select(project_names(reporter), label='📁 Project', with_input=True, new_value_mode='add-unique',
                                      clearable=True, value=project_select.value).props('outlined dense').classes('w-56')
            ui.input('🌐 Staging URL', placeholder='https://staging.example.com').props(
                'outlined dense').classes('flex-grow').bind_value(base_url, 'value')

        ui.textarea(
            '📝 Steps & specifications for this run',
            placeholder='Write the steps and rules the automation should follow, e.g.\n'
                        '• Login: enter mobile → Get OTP → enter OTP → Verify\n'
                        '• To reach the loan form: Products menu → Personal Loan → Apply Now\n'
                        '• Success message is "Application submitted"',
        ).props('outlined autogrow').classes('w-full tp-launch-notes').bind_value(notes, 'value')
        ui.label('Saved to the project, so next time I already know them.').classes('text-xs text-grey-6')

        with ui.expansion('🔑 Test data').classes('w-full'):
            data_editor()
            ui.button('Add field', icon='add', on_click=lambda: (data_rows.append({'key': '', 'value': ''}), data_editor.refresh())).props('flat dense').classes('tp-secondary')

        async def start_from_popup():
            if not state['cases']:
                ui.notify('Upload the test case sheet first', type='warning')
                return
            if not (base_url.value or '').strip().startswith(('http://', 'https://')):
                ui.notify('Enter the staging URL, starting with http:// or https://', type='warning')
                return
            launch_dialog.close()
            await run_selected()

        with ui.row().classes('w-full justify-end gap-2 mt-2'):
            ui.button('Cancel', on_click=launch_dialog.close).props('flat').classes('tp-secondary')
            ui.button('Start Automation', icon='rocket_launch', on_click=start_from_popup).classes('tp-primary px-6')

    popup_project.on_value_change(lambda e: sync_project(project_select, e.value))

    def open_launcher():
        if state['running']:
            ui.notify('A run is already in progress', type='info')
            return
        data_editor.refresh()
        launch_dialog.open()

    with ui.element('div').classes('tp-asha'):
        bubble = ui.label(f"Hi, I'm {ASSISTANT_NAME}! Click me to start automation.").classes('tp-asha-bubble')
        ui.html(ASHA_SVG, sanitize=False).classes('tp-asha-figure').on('click', open_launcher).tooltip(f'Start automation with {ASSISTANT_NAME}')

    def set_bubble(text):
        try:
            bubble.text = text
        except Exception:
            pass

    if project_select.value:
        apply_project(project_select.value)
