import inspect
from datetime import datetime

from nicegui import ui, app, run

from app.components.sidebar import render_sidebar
from app.utils.defect_store import add_defects, file_bug
from app.utils.project_store import clean_name, project_names
from app.utils.stats_store import record_visual_comparison
from app.agents.visual_bug_agent import VisionRateLimitError, apply_ai_analysis, explain_difference
from app.utils.visual_compare import build_bug_report, bug_report_text, compare_images

SEVERITY_COLORS = {'Critical': '#B00020', 'High': '#D35400', 'Medium': '#B7950B', 'Low': '#5D6D7E'}


async def _read_upload(event) -> dict:
    file = getattr(event, 'file', None)
    if file is not None:
        data = file.read()
        if inspect.isawaitable(data):
            data = await data
        return {'name': file.name, 'content': data}
    return {'name': event.name, 'content': event.content.read()}


@ui.page('/screenshot-testing')
def screenshot_testing():
    user = app.storage.user.get('user')
    if not user:
        ui.navigate.to('/')
        return

    reporter = user.get('email', 'unknown') if isinstance(user, dict) else str(user)
    expected_files = []
    actual_files = []
    state = {'results': [], 'bugs': [], 'running': False}

    with ui.row().classes('w-full min-h-screen no-wrap gap-0 tp-dashboard'):
        render_sidebar(user, 'Screenshot Testing')

        with ui.column().classes('tp-main flex-grow p-6 md:p-8 gap-6'):
            ui.label('VISUAL QA LAB').classes('text-xs tp-accent-text font-bold tracking-widest')
            ui.label('Screenshot Testing').classes('text-3xl font-bold')
            ui.label('Compare expected and actual UI screenshots to detect visual defects.').classes('text-grey-5')
            ui.separator()

            with ui.card().classes('tp-tool-card w-full'):
                ui.icon('compare', size='2rem').classes('tp-accent-text')
                ui.label('Visual Comparison Engine').classes('text-xl font-bold')
                ui.label(
                    'Upload expected and actual screenshots in the same order. '
                    'Screenshot 1 is compared with screenshot 1, 2 with 2, and so on.'
                ).classes('text-grey-5')

            with ui.row().classes('w-full gap-4 flex-wrap'):
                with ui.card().classes('tp-tool-card flex-grow'):
                    ui.label('EXPECTED SCREENSHOTS').classes('tp-accent-text font-bold tracking-widest')
                    ui.label('Reference UI images (max 6)').classes('text-grey-5')

                    async def upload_expected(event):
                        if len(expected_files) >= 6:
                            ui.notify('Maximum 6 expected screenshots', type='warning')
                            return
                        expected_files.append(await _read_upload(event))
                        expected_list.refresh()

                    @ui.refreshable
                    def expected_list():
                        for index, file in enumerate(expected_files, start=1):
                            ui.label(f'{index}. {file["name"]}').classes('text-grey-6')

                    expected_upload = ui.upload(
                        label='Click + or drop images here', on_upload=upload_expected,
                        multiple=True, max_files=6, auto_upload=True,
                    ).classes('w-full tp-uploader').props('accept=image/*')
                    expected_list()

                with ui.card().classes('tp-tool-card flex-grow'):
                    ui.label('ACTUAL SCREENSHOTS').classes('tp-accent-text font-bold tracking-widest')
                    ui.label('Screenshots captured from the application (max 6)').classes('text-grey-5')

                    async def upload_actual(event):
                        if len(actual_files) >= 6:
                            ui.notify('Maximum 6 actual screenshots', type='warning')
                            return
                        actual_files.append(await _read_upload(event))
                        actual_list.refresh()

                    @ui.refreshable
                    def actual_list():
                        for index, file in enumerate(actual_files, start=1):
                            ui.label(f'{index}. {file["name"]}').classes('text-grey-6')

                    actual_upload = ui.upload(
                        label='Click + or drop images here', on_upload=upload_actual,
                        multiple=True, max_files=6, auto_upload=True,
                    ).classes('w-full tp-uploader').props('accept=image/*')
                    actual_list()

            async def run_compare():
                if state['running']:
                    return
                if not expected_files or not actual_files:
                    ui.notify('Upload at least one expected and one actual screenshot', type='warning')
                    return
                pairs = list(zip(expected_files, actual_files))
                if len(expected_files) != len(actual_files):
                    ui.notify(
                        f'{len(expected_files)} expected vs {len(actual_files)} actual: '
                        f'comparing the first {len(pairs)} pair(s) only', type='warning',
                    )
                state['running'] = True
                compare_button.props('loading')
                try:
                    tolerance = float(tolerance_input.value or 0)
                    results = []
                    for expected, actual in pairs:
                        results.append(await run.cpu_bound(compare_images, expected, actual, tolerance))
                    stamp = datetime.now()
                    bugs = []
                    for number, result in enumerate(results, start=1):
                        if result.passed:
                            bugs.append(None)
                        else:
                            bug_id = f'BUG-VIS-{stamp:%Y%m%d-%H%M%S}-{number:02d}'
                            bug = build_bug_report(result, bug_id, reporter, f'{stamp:%d %b %Y, %H:%M}')
                            bug['images'] = {'expected': result.expected_preview, 'actual': result.actual_preview, 'difference': result.diff_preview}
                            bug['project'] = clean_name(project_select.value)
                            bug['dedupe_key'] = f'visual:{result.expected_name}'.lower()
                            bugs.append(bug)
                    if ai_toggle.value:
                        to_explain = [(r, b) for r, b in zip(results, bugs) if b and not r.error]
                        for index, (result, bug) in enumerate(to_explain, start=1):
                            ui.notify(f'AI is analysing pair {index} of {len(to_explain)}...', type='info')
                            try:
                                apply_ai_analysis(bug, await explain_difference(result))
                            except VisionRateLimitError as exc:
                                ui.notify(str(exc), type='warning', multi_line=True)
                                break
                            except Exception as exc:
                                print(f'[TestPilot AI] Vision analysis failed: {exc}')
                                ui.notify(f'AI explanation unavailable, using pixel report: {exc}',
                                          type='warning', multi_line=True)
                    state['results'] = results
                    state['bugs'] = bugs
                    results_view.refresh()
                    failed = sum(1 for b in bugs if b)
                    record_visual_comparison(len(results), failed, reporter)
                    if failed:
                        ui.notify(f'{failed} visual bug(s) found', type='negative')
                    else:
                        ui.notify('All screenshots match', type='positive')
                except Exception as exc:
                    ui.notify(f'Comparison failed: {exc}', type='negative', multi_line=True)
                finally:
                    state['running'] = False
                    compare_button.props(remove='loading')

            def clear_all():
                expected_files.clear()
                actual_files.clear()
                state['results'] = []
                state['bugs'] = []
                expected_upload.reset()
                actual_upload.reset()
                expected_list.refresh()
                actual_list.refresh()
                results_view.refresh()

            with ui.row().classes('w-full items-center gap-4'):
                compare_button = ui.button('Compare Screenshots', icon='compare', on_click=run_compare).classes('tp-primary px-6')
                ui.button('Clear', icon='delete_sweep', on_click=clear_all).props('flat').classes('tp-secondary')
                tolerance_input = ui.number(
                    'Tolerance (%)', value=0.1, min=0, max=100, step=0.1, format='%.1f'
                ).classes('w-36').tooltip('Differences at or below this % are treated as a match')
                ai_toggle = ui.switch('Explain with AI', value=True).tooltip(
                    'Ask the AI to describe what changed in plain English')
                project_select = ui.select(project_names(reporter), label='Project', with_input=True,
                                           new_value_mode='add-unique', clearable=True).props('outlined dense').classes('w-56')

            def save_bug(bug):
                outcome, filed_id = file_bug(reporter, bug)
                ui.notify({
                    'new': f'{filed_id} saved to Defects',
                    'updated': f'Already reported as {filed_id}, marked as seen again (no duplicate)',
                    'reopened': f'{filed_id} was fixed but is back, so it was reopened',
                    'rejected': f'Matches {filed_id}, which was marked Rejected, so it was not filed',
                }[outcome], type='positive' if outcome == 'new' else 'info')

            def save_all():
                count = add_defects(reporter, state['bugs'])
                ui.notify(f'{count} bug(s) saved to Defects', type='positive')

            def copy_bug(bug):
                ui.clipboard.write(bug_report_text(bug))
                ui.notify('Bug report copied', type='positive')

            def download_bug(bug):
                ui.download.content(bug_report_text(bug), f'{bug["id"]}.txt')

            @ui.refreshable
            def results_view():
                results = state['results']
                if not results:
                    return
                failed = sum(1 for b in state['bugs'] if b)
                passed = len(results) - failed
                with ui.row().classes('w-full items-center justify-between'):
                    ui.label('Comparison Results').classes('text-xl font-bold')
                    if failed:
                        ui.button(f'Save all {failed} bug(s) to Defects', icon='bug_report', on_click=save_all).classes('tp-primary')
                with ui.row().classes('w-full gap-4 flex-wrap'):
                    for label, value in (('Compared', len(results)), ('Passed', passed), ('Bugs found', failed)):
                        with ui.card().classes('tp-stat-card flex-grow'):
                            ui.label(str(value)).classes('text-3xl font-bold')
                            ui.label(label).classes('text-grey-5')
                for number, (result, bug) in enumerate(zip(results, state['bugs']), start=1):
                    with ui.card().classes('tp-tool-card w-full'):
                        with ui.row().classes('w-full items-center justify-between no-wrap'):
                            ui.label(f'Pair {number}: {result.expected_name} ↔ {result.actual_name}').classes('text-lg font-bold')
                            if result.passed:
                                ui.label(f'PASS · {result.mismatch_percent}%').classes('tp-chip tp-chip-pass')
                            else:
                                ui.label(f'FAIL · {result.mismatch_percent}%').classes('tp-chip tp-chip-fail')
                        if result.error:
                            ui.label(result.error).classes('text-negative')
                        else:
                            with ui.row().classes('w-full gap-3 no-wrap tp-image-row'):
                                for caption, src in (('Expected', result.expected_preview),
                                                     ('Actual', result.actual_preview),
                                                     ('Difference', result.diff_preview)):
                                    with ui.column().classes('flex-1 gap-1 min-w-0'):
                                        ui.label(caption).classes('text-xs font-bold tracking-widest tp-accent-text')
                                        ui.image(src).classes('w-full tp-shot').on(
                                            'click', lambda s=src, c=caption: open_preview(s, c))
                        if bug:
                            render_bug(bug)

            def render_bug(bug):
                color = SEVERITY_COLORS.get(bug['severity'], '#5D6D7E')
                with ui.column().classes('w-full tp-bug-report gap-2'):
                    with ui.row().classes('w-full items-center justify-between'):
                        with ui.row().classes('items-center gap-2'):
                            ui.icon('bug_report', size='1.5rem').style(f'color: {color}')
                            ui.label(bug['id']).classes('font-mono font-bold')
                            ui.label(bug['severity']).classes('tp-chip').style(f'background: {color}; color: #fff')
                            ui.label(bug['priority']).classes('tp-chip tp-chip-outline')
                            ui.label(bug['status']).classes('tp-chip tp-chip-outline')
                        with ui.row().classes('gap-2'):
                            ui.button('Copy', icon='content_copy', on_click=lambda b=bug: copy_bug(b)).props('flat dense').classes('tp-secondary')
                            ui.button('Download', icon='download', on_click=lambda b=bug: download_bug(b)).props('flat dense').classes('tp-secondary')
                            ui.button('Save to Defects', icon='save', on_click=lambda b=bug: save_bug(b)).props('dense').classes('tp-primary')
                    if bug.get('project'):
                        ui.label(f"📁 {bug['project']}").classes('tp-chip tp-chip-outline')
                    ui.label(bug['title']).classes('text-lg font-bold')
                    if bug.get('ai_summary') or bug.get('ai_verdict'):
                        with ui.column().classes('w-full tp-ai-box gap-1'):
                            ui.label('🤖 AI ANALYSIS').classes('text-xs font-bold tracking-widest tp-accent-text')
                            if bug.get('ai_verdict'):
                                ui.label(bug['ai_verdict']).classes('tp-ai-verdict')
                            if bug.get('ai_summary'):
                                ui.label(bug['ai_summary'])
                            for change in bug.get('changes', []):
                                ui.label(f'• {change}').classes('pl-2')
                    with ui.grid(columns='160px 1fr').classes('w-full gap-x-4 gap-y-2 tp-bug-grid'):
                        def field(name, value):
                            ui.label(name).classes('font-bold tp-accent-text')
                            ui.label(value).classes('whitespace-pre-line')
                        field('Module', bug['module'])
                        field('Type', bug['type'])
                        field('Description', bug['description'])
                        field('Steps to Reproduce', '\n'.join(f'{i}. {s}' for i, s in enumerate(bug['steps'], start=1)))
                        field('Expected Result', bug['expected'])
                        field('Actual Result', bug['actual'])
                        if bug['regions']:
                            field('Changed Regions', '\n'.join(bug['regions']))
                        field('Attachments', ', '.join(bug['attachments']))
                        field('Reported', f'{bug["reported_by"]} · {bug["reported_on"]}')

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

            results_view()
