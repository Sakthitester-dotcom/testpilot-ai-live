from urllib.parse import quote

from nicegui import ui, app

from app.components.sidebar import render_sidebar
from app.utils.defect_store import load_defects
from app.utils.project_store import (
    clean_name,
    clear_learned,
    delete_project,
    get_project,
    project_names,
    save_project,
)


@ui.page('/projects')
def projects_page():
    user = app.storage.user.get('user')
    if not user:
        ui.navigate.to('/')
        return

    email = user.get('email', 'unknown') if isinstance(user, dict) else str(user)

    with ui.row().classes('w-full min-h-screen no-wrap gap-0 tp-dashboard'):
        render_sidebar(user, 'Projects')

        with ui.column().classes('tp-main flex-grow p-6 md:p-8 gap-6'):
            with ui.row().classes('w-full items-center justify-between'):
                with ui.column().classes('gap-1'):
                    ui.label('WORKSPACE').classes('text-xs tp-accent-text font-bold tracking-widest')
                    ui.label('Projects').classes('text-3xl font-bold')
                    ui.label('Bugs and automation memory, grouped by project name.').classes('text-grey-5')
                ui.button('New Project', icon='add', on_click=lambda: open_editor('')).classes('tp-primary')

            ui.separator()

            editor = ui.dialog()

            def open_editor(name: str):
                project = get_project(email, name) if name else get_project(email, '')
                editor.clear()
                with editor, ui.card().classes('w-full').style('max-width: 720px'):
                    ui.label('Edit project memory' if name else 'New project').classes('text-xl font-bold')
                    name_input = ui.input('Project name', value=name).props('outlined dense').classes('w-full')
                    if name:
                        name_input.disable()
                    url_input = ui.input('Staging URL (optional)', value=project['url']).props('outlined dense').classes('w-full')
                    notes_input = ui.textarea(
                        'Steps & specifications (used by every automation run)', value=project['notes'],
                        placeholder='e.g. To reach the loan form: Products menu → Personal Loan → Apply Now\n'
                                    'Close the cookie banner first\nSuccess message is "Application submitted"',
                    ).props('outlined autogrow').classes('w-full')
                    if project['data_keys']:
                        ui.label('Test data fields remembered: ' + ', '.join(project['data_keys'])).classes('text-grey-6 text-sm')
                    learned = project['learned']
                    if learned:
                        with ui.expansion(f'Remembered steps ({len(learned)})', icon='psychology').classes('w-full'):
                            for step in list(learned)[:100]:
                                ui.label(f'• {step}').classes('text-sm text-grey-7')

                            def clear():
                                clear_learned(email, name)
                                ui.notify('Remembered steps cleared. The AI will re-learn them on the next run.', type='info')
                                editor.close()
                                project_list.refresh()

                            ui.button('Forget remembered steps', icon='restart_alt', on_click=clear).props('flat dense').classes('tp-secondary')

                    with ui.row().classes('w-full justify-end gap-2'):
                        ui.button('Cancel', on_click=editor.close).props('flat').classes('tp-secondary')

                        def save():
                            project_name = clean_name(name_input.value)
                            if not project_name:
                                ui.notify('Enter a project name', type='warning')
                                return
                            save_project(email, project_name, notes=notes_input.value or '', url=(url_input.value or '').strip())
                            editor.close()
                            ui.notify(f'Project "{project_name}" saved', type='positive')
                            project_list.refresh()

                        ui.button('Save', icon='save', on_click=save).classes('tp-primary')
                editor.open()

            confirm = ui.dialog()

            def ask_delete(name: str):
                confirm.clear()
                with confirm, ui.card():
                    ui.label(f'Delete the memory of "{name}"?').classes('text-lg font-bold')
                    ui.label('Notes and remembered steps are removed. Bugs tagged with this project stay on the Defects page.').classes('text-grey-5')
                    with ui.row().classes('w-full justify-end gap-2'):
                        ui.button('Cancel', on_click=confirm.close).props('flat').classes('tp-secondary')

                        def do_delete():
                            delete_project(email, name)
                            confirm.close()
                            project_list.refresh()

                        ui.button('Delete', icon='delete', on_click=do_delete).classes('tp-primary')
                confirm.open()

            @ui.refreshable
            def project_list():
                names = project_names(email)
                defects = load_defects(email)
                if not names:
                    with ui.card().classes('tp-tool-card w-full items-center'):
                        ui.icon('folder_open', size='3rem').classes('tp-accent-text')
                        ui.label('No projects yet').classes('text-xl font-bold')
                        ui.label('Create one here, or type a project name in Screenshot Testing or Browser Lab.').classes('text-grey-5')
                    return

                untagged = sum(1 for d in defects if not (d.get('project') or '').strip())
                with ui.row().classes('w-full gap-4 flex-wrap'):
                    for name in names:
                        project = get_project(email, name)
                        bugs = [d for d in defects if (d.get('project') or '').strip() == name]
                        open_count = sum(d.get('status') in ('Open', 'In Progress', 'Retest') for d in bugs)
                        done_count = sum(d.get('status') in ('Fixed', 'Closed') for d in bugs)
                        with ui.card().classes('tp-tool-card tp-project-card'):
                            with ui.row().classes('w-full items-center justify-between no-wrap'):
                                with ui.row().classes('items-center gap-2 no-wrap min-w-0'):
                                    ui.icon('folder', size='1.6rem').classes('tp-accent-text')
                                    ui.label(name).classes('text-lg font-bold ellipsis')
                                with ui.row().classes('gap-0 no-wrap'):
                                    ui.button(icon='edit', on_click=lambda n=name: open_editor(n)).props('flat round dense').tooltip('Edit memory')
                                    ui.button(icon='delete', on_click=lambda n=name: ask_delete(n)).props('flat round dense').tooltip('Delete memory')
                            with ui.row().classes('w-full gap-6'):
                                for label, value in (('Total bugs', len(bugs)), ('Open', open_count), ('Fixed / Closed', done_count)):
                                    with ui.column().classes('gap-0'):
                                        ui.label(str(value)).classes('text-2xl font-bold')
                                        ui.label(label).classes('text-xs text-grey-6')
                            ui.label(
                                (project['notes'][:140] + ('…' if len(project['notes']) > 140 else '')) or 'No steps or specifications saved yet.'
                            ).classes('text-sm text-grey-6 whitespace-pre-line')
                            ui.label(f"🧠 {len(project['learned'])} remembered step(s) · {project['runs']} automation run(s)").classes('text-xs text-grey-6')
                            ui.button('View bugs', icon='bug_report',
                                      on_click=lambda n=name: ui.navigate.to(f'/defects?project={quote(n)}')).props('flat dense').classes('tp-secondary')
                if untagged:
                    ui.label(f'{untagged} bug(s) have no project. They are listed under "All" on the Defects page.').classes('text-grey-6 text-sm')

            project_list()
