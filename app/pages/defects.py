import csv
import io

from nicegui import ui, app

from app.components.sidebar import render_sidebar
from app.utils.defect_store import (
    SEVERITIES,
    STATUSES,
    delete_defect,
    load_defects,
    update_defect,
)
from app.utils.visual_compare import bug_report_text

SEVERITY_RANK = {'Critical': 0, 'High': 1, 'Medium': 2, 'Low': 3}


def _when(value: str):
    from datetime import datetime
    for fmt in ('%d %b %Y, %H:%M',):
        try:
            return datetime.strptime(value or '', fmt)
        except ValueError:
            pass
    return datetime.min


SEVERITY_COLORS = {'Critical': '#B00020', 'High': '#D35400', 'Medium': '#B7950B', 'Low': '#5D6D7E'}
STATUS_COLORS = {
    'Open': '#B00020', 'In Progress': '#D35400', 'Fixed': '#1E8449',
    'Retest': '#7D3C98', 'Closed': '#5D6D7E', 'Rejected': '#808B96',
}


@ui.page('/defects')
def defects_page(project: str = ''):
    user = app.storage.user.get('user')
    if not user:
        ui.navigate.to('/')
        return

    email = user.get('email', 'unknown') if isinstance(user, dict) else str(user)
    project_options = ['All'] + sorted({(d.get('project') or '').strip() for d in load_defects(email)} - {''})
    if project and project not in project_options:
        project_options.append(project)
    filters = {'status': 'All', 'severity': 'All', 'search': '', 'project': project or 'All', 'sort': 'Latest activity'}

    def export_csv():
        defects = load_defects(email)
        if not defects:
            ui.notify('No defects to export', type='warning')
            return
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(['Bug ID', 'Project', 'Title', 'Module', 'Type', 'Severity', 'Priority', 'Status', 'Assignee',
                         'Description', 'Steps to Reproduce', 'Expected Result', 'Actual Result',
                         'Changed Regions', 'Notes', 'Reported By', 'Reported On'])
        for d in defects:
            writer.writerow([
                d.get('id'), d.get('project', ''), d.get('title'), d.get('module'), d.get('type'), d.get('severity'),
                d.get('priority'), d.get('status'), d.get('assignee', ''), d.get('description'),
                '\n'.join(f'{i}. {s}' for i, s in enumerate(d.get('steps', []), start=1)),
                d.get('expected'), d.get('actual'), '\n'.join(d.get('regions', [])),
                d.get('notes', ''), d.get('reported_by'), d.get('reported_on'),
            ])
        ui.download.content(buffer.getvalue(), 'testpilot-defects.csv')

    with ui.row().classes('w-full min-h-screen no-wrap gap-0 tp-dashboard'):
        render_sidebar(user, 'Defects')

        with ui.column().classes('tp-main flex-grow p-6 md:p-8 gap-6'):
            with ui.row().classes('w-full items-center justify-between'):
                with ui.column().classes('gap-1'):
                    ui.label('DEFECT TRACKER').classes('text-xs tp-accent-text font-bold tracking-widest')
                    ui.label('Defects').classes('text-3xl font-bold')
                    ui.label('Review, update and track the bugs found during testing.').classes('text-grey-5')
                ui.button('Export CSV', icon='download', on_click=export_csv).classes('tp-primary')

            ui.separator()

            @ui.refreshable
            def summary():
                defects = [d for d in load_defects(email)
                           if filters['project'] == 'All' or (d.get('project') or '') == filters['project']]
                counts = [
                    ('Total', len(defects)),
                    ('Open', sum(d.get('status') == 'Open' for d in defects)),
                    ('In Progress', sum(d.get('status') in ('In Progress', 'Retest') for d in defects)),
                    ('Fixed / Closed', sum(d.get('status') in ('Fixed', 'Closed') for d in defects)),
                ]
                with ui.row().classes('w-full gap-4 flex-wrap'):
                    for label, value in counts:
                        with ui.card().classes('tp-stat-card flex-grow'):
                            ui.label(str(value)).classes('text-3xl font-bold')
                            ui.label(label).classes('text-grey-5')

            summary()

            with ui.row().classes('w-full items-end gap-4 flex-wrap'):
                ui.input('Search', placeholder='ID or title').props('clearable outlined dense').classes('w-64').on_value_change(
                    lambda e: (filters.update(search=(e.value or '').lower()), defect_list.refresh()))
                ui.select(['All'] + STATUSES, value='All', label='Status').props('outlined dense').classes('w-44').on_value_change(
                    lambda e: (filters.update(status=e.value), defect_list.refresh()))
                ui.select(['All'] + SEVERITIES, value='All', label='Severity').props('outlined dense').classes('w-44').on_value_change(
                    lambda e: (filters.update(severity=e.value), defect_list.refresh()))
                ui.select(['Latest activity', 'Severity', 'Most repeated', 'Oldest first'], value='Latest activity', label='Sort').props(
                    'outlined dense').classes('w-48').on_value_change(lambda e: (filters.update(sort=e.value), defect_list.refresh()))
                ui.select(project_options, value=filters['project'], label='Project').props('outlined dense').classes('w-56').on_value_change(
                    lambda e: (filters.update(project=e.value), refresh_all()))

            def refresh_all():
                summary.refresh()
                defect_list.refresh()

            confirm = ui.dialog()

            def ask_delete(defect_id):
                confirm.clear()
                with confirm, ui.card():
                    ui.label(f'Delete {defect_id}?').classes('text-lg font-bold')
                    ui.label('This cannot be undone.').classes('text-grey-5')
                    with ui.row().classes('w-full justify-end gap-2'):
                        ui.button('Cancel', on_click=confirm.close).props('flat').classes('tp-secondary')

                        def do_delete():
                            delete_defect(email, defect_id)
                            confirm.close()
                            ui.notify(f'{defect_id} deleted', type='info')
                            refresh_all()

                        ui.button('Delete', icon='delete', on_click=do_delete).classes('tp-primary')
                confirm.open()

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

            def chip(text, color):
                ui.label(text).classes('tp-chip').style(f'background: {color}; color: #fff')

            def render_defect(d):
                header = f'{d.get("id")}  ·  {d.get("title")}'
                with ui.expansion(header, icon='bug_report').classes('w-full tp-defect').props('header-class="text-base font-bold"'):
                    with ui.row().classes('items-center gap-2'):
                        if d.get('project'):
                            ui.label(f"📁 {d['project']}").classes('tp-chip tp-chip-outline')
                        chip(d.get('severity', '-'), SEVERITY_COLORS.get(d.get('severity'), '#5D6D7E'))
                        chip(d.get('status', '-'), STATUS_COLORS.get(d.get('status'), '#5D6D7E'))
                        if int(d.get('occurrences', 1)) > 1:
                            ui.label(f"🔁 Seen {d['occurrences']}×").classes('tp-chip tp-chip-outline').tooltip(
                                f"Last seen {d.get('last_seen', '-')}. Repeat failures update this bug instead of filing duplicates.")
                        ui.label(d.get('priority', '')).classes('tp-chip tp-chip-outline')
                        ui.label(d.get('type', '')).classes('tp-chip tp-chip-outline')

                    if d.get('ai_summary') or d.get('ai_verdict'):
                        with ui.column().classes('w-full tp-ai-box gap-1'):
                            ui.label('🤖 AI ANALYSIS').classes('text-xs font-bold tracking-widest tp-accent-text')
                            if d.get('ai_verdict'):
                                ui.label(d['ai_verdict']).classes('tp-ai-verdict')
                            if d.get('ai_summary'):
                                ui.label(d['ai_summary'])
                            for change in d.get('changes', []):
                                ui.label(f'• {change}').classes('pl-2')
                    images = d.get('images') or {}
                    if images:
                        with ui.row().classes('w-full gap-3 no-wrap tp-image-row'):
                            for caption in ('Expected', 'Actual', 'Difference'):
                                src = images.get(caption.lower())
                                if src:
                                    with ui.column().classes('flex-1 gap-1 min-w-0'):
                                        ui.label(caption).classes('text-xs font-bold tracking-widest tp-accent-text')
                                        ui.image(src).classes('w-full tp-shot').on(
                                            'click', lambda s=src, c=caption: open_preview(s, c))

                    with ui.grid(columns='160px 1fr').classes('w-full gap-x-4 gap-y-2 tp-bug-grid'):
                        def field(name, value):
                            ui.label(name).classes('font-bold tp-accent-text')
                            ui.label(value or '-').classes('whitespace-pre-line')

                        field('Project', d.get('project') or '-')
                        field('Module', d.get('module'))
                        field('Description', d.get('description'))
                        field('Steps to Reproduce', '\n'.join(
                            f'{i}. {s}' for i, s in enumerate(d.get('steps', []), start=1)))
                        field('Expected Result', d.get('expected'))
                        field('Actual Result', d.get('actual'))
                        if d.get('regions'):
                            field('Changed Regions', '\n'.join(d['regions']))
                        field('Attachments', ', '.join(d.get('attachments', [])))
                        field('Reported', f'{d.get("reported_by")} · {d.get("reported_on")}')
                        if int(d.get('occurrences', 1)) > 1:
                            field('Seen', f"{d['occurrences']} times · last seen {d.get('last_seen', '-')}")

                    ui.label('UPDATE BUG').classes('text-xs font-bold tracking-widest tp-accent-text mt-2')
                    with ui.row().classes('w-full gap-4 items-start flex-wrap'):
                        status = ui.select(STATUSES, value=d.get('status', 'Open'), label='Status').props('outlined dense').classes('w-44')
                        severity = ui.select(SEVERITIES, value=d.get('severity', 'Medium'), label='Severity').props('outlined dense').classes('w-44')
                        assignee = ui.input('Assignee', value=d.get('assignee', '')).props('outlined dense').classes('w-56')
                    notes = ui.textarea('Notes / comments', value=d.get('notes', '')).props('outlined autogrow').classes('w-full')

                    def save_changes(defect_id=d['id'], st=status, sv=severity, asg=assignee, nt=notes):
                        priority = {'Critical': 'P1', 'High': 'P2', 'Medium': 'P3', 'Low': 'P4'}[sv.value]
                        update_defect(email, defect_id, {
                            'status': st.value, 'severity': sv.value, 'priority': priority,
                            'assignee': (asg.value or '').strip(), 'notes': nt.value or '',
                        })
                        ui.notify(f'{defect_id} updated', type='positive')
                        refresh_all()

                    with ui.row().classes('w-full gap-2 justify-end'):
                        ui.button('Copy', icon='content_copy', on_click=lambda dd=d: (
                            ui.clipboard.write(bug_report_text(dd)), ui.notify('Bug report copied', type='positive'))
                        ).props('flat dense').classes('tp-secondary')
                        ui.button('Download', icon='download', on_click=lambda dd=d: ui.download.content(
                            bug_report_text(dd), f'{dd["id"]}.txt')).props('flat dense').classes('tp-secondary')
                        ui.button('Delete', icon='delete', on_click=lambda i=d['id']: ask_delete(i)).props('flat dense').classes('tp-secondary')
                        ui.button('Save changes', icon='save', on_click=save_changes).props('dense').classes('tp-primary')

                    if d.get('history'):
                        with ui.expansion('History', icon='history').classes('w-full').props('dense'):
                            for line in reversed(d['history']):
                                ui.label(line).classes('text-grey-6 text-sm')

            @ui.refreshable
            def defect_list():
                defects = list(reversed(load_defects(email)))
                sort = filters['sort']
                if sort == 'Severity':
                    defects.sort(key=lambda d: SEVERITY_RANK.get(d.get('severity'), 9))
                elif sort == 'Most repeated':
                    defects.sort(key=lambda d: -int(d.get('occurrences', 1)))
                elif sort == 'Oldest first':
                    defects.reverse()
                else:
                    defects.sort(key=lambda d: _when(d.get('last_seen') or d.get('reported_on')), reverse=True)
                shown = [
                    d for d in defects
                    if (filters['status'] == 'All' or d.get('status') == filters['status'])
                    and (filters['severity'] == 'All' or d.get('severity') == filters['severity'])
                    and (filters['project'] == 'All' or (d.get('project') or '') == filters['project'])
                    and (not filters['search'] or filters['search'] in f'{d.get("id")} {d.get("title")}'.lower())
                ]
                if not defects:
                    with ui.card().classes('tp-tool-card w-full items-center'):
                        ui.icon('bug_report', size='3rem').classes('tp-accent-text')
                        ui.label('No defects yet').classes('text-xl font-bold')
                        ui.label('Run a comparison in Screenshot Testing and click "Save to Defects".').classes('text-grey-5')
                        ui.button('Go to Screenshot Testing', icon='image_search',
                                  on_click=lambda: ui.navigate.to('/screenshot-testing')).classes('tp-primary')
                    return
                if not shown:
                    ui.label('No defects match these filters.').classes('text-grey-5')
                    return
                ui.label(f'{len(shown)} of {len(defects)} defect(s)').classes('text-grey-6')
                for d in shown:
                    render_defect(d)

            defect_list()
