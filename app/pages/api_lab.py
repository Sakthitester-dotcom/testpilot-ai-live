import copy
import json
from datetime import datetime

from fastapi import Request
from nicegui import ui, app

from app.api_lab import mock_payment  # noqa: F401  (registers the /mock-api practice endpoints)
from app.api_lab import mock_shop  # noqa: F401  (registers the /mock-shop practice web shop)
from app.api_lab import engine
from app.api_lab.engine import SENSITIVE, TEST_KINDS, mask_text, new_request
from app.api_lab.store import load_collection, move_secrets_to_variables, payment_demo, save_collection
from app.components.sidebar import render_sidebar
from app.utils.defect_store import file_bug
from app.utils.project_store import clean_name, project_names
from app.utils.stats_store import record_api_flow

METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE']
METHOD_COLORS = {'GET': '#1E8449', 'POST': '#B7950B', 'PUT': '#2E86C1', 'PATCH': '#7D3C98', 'DELETE': '#B00020'}


def status_color(status) -> str:
    if not status:
        return '#808B96'
    return '#1E8449' if status < 300 else '#2E86C1' if status < 400 else '#D35400' if status < 500 else '#B00020'


def build_api_bug(name: str, request: dict, result: dict, project: str, reporter: str, stamp: datetime) -> dict:
    built = result['request']
    failed = [t for t in result['tests'] if not t['passed']]
    status = result.get('status')
    severity, priority = ('High', 'P2') if (status is None or status >= 500) else ('Medium', 'P3')
    body = mask_text(result.get('body') or '')[:1200]
    return {
        'id': f'BUG-API-{stamp:%Y%m%d-%H%M%S%f}'[:-3],
        'project': project,
        'dedupe_key': f"api:{name}:{request.get('method')} {request.get('url')}".lower(),
        'title': f'API "{name}" failed: ' + (failed[0]['name'] if failed else (result.get('error') or 'request failed')),
        'module': 'API Lab',
        'type': 'API',
        'severity': severity,
        'priority': priority,
        'status': 'Open',
        'description': f'{built["method"]} {built["url"]} did not meet its checks.',
        'steps': ['Send this request:\n' + engine.describe_request(built)],
        'expected': '\n'.join(t['name'] for t in result['tests']) or 'Request succeeds',
        'actual': (f'Status: {status if status is not None else "no response"} · {result.get("time_ms", 0)} ms\n'
                   + (f'Error: {result["error"]}\n' if result.get('error') else '')
                   + ''.join(f'✗ {t["name"]} ({t["message"]})\n' for t in failed)
                   + f'Response:\n{body}'),
        'regions': [],
        'attachments': ['request/response log'],
        'reported_by': reporter,
        'reported_on': f'{stamp:%d %b %Y, %H:%M}',
        'images': {},
    }


@ui.page('/api-lab')
def api_lab(request: Request):
    user = app.storage.user.get('user')
    if not user:
        ui.navigate.to('/')
        return

    reporter = user.get('email', 'unknown') if isinstance(user, dict) else str(user)
    mock_base = str(request.base_url).rstrip('/') + '/mock-api'
    start_project = app.storage.user.get('api_lab_project') or ''
    state = {
        'project': start_project,
        'collection': load_collection(reporter, start_project),
        'current': new_request(),
        'secrets': {},
        'result': None,
        'flow_results': [],
        'flow_name': '',
        'running': False,
    }

    def variables() -> dict:
        return {**state['collection']['variables'], **state['secrets']}

    # ---------------- editors ----------------
    def kv_editor(rows: list):
        @ui.refreshable
        def editor():
            for row in rows:
                with ui.row().classes('w-full no-wrap items-center gap-2'):
                    ui.checkbox(value=row.get('on', True)).on_value_change(lambda e, r=row: r.update(on=e.value))
                    ui.input(placeholder='key', value=row['key']).props('dense outlined').classes('w-56').on_value_change(
                        lambda e, r=row: r.update(key=(e.value or '').strip()))
                    secret = bool(SENSITIVE.search(row['key']))
                    ui.input(placeholder='value or {{variable}}', value=row['value'], password=secret,
                             password_toggle_button=secret).props('dense outlined').classes('flex-grow').on_value_change(
                        lambda e, r=row: r.update(value=e.value or ''))
                    ui.button(icon='close', on_click=lambda r=row: (rows.remove(r), editor.refresh())).props('flat round dense')
            ui.button('Add', icon='add', on_click=lambda: (rows.append({'key': '', 'value': '', 'on': True}), editor.refresh())).props('flat dense')
        editor()

    def body_editor(req: dict):
        @ui.refreshable
        def editor():
            ui.toggle({'none': 'None', 'json': 'JSON', 'form': 'Form'}, value=req['body_type']).props('dense no-caps').on_value_change(
                lambda e: (req.update(body_type=e.value), editor.refresh()))
            if req['body_type'] == 'json':
                text = ui.textarea(value=req['body'], placeholder='{\n  "key": "{{variable}}"\n}').props(
                    'outlined autogrow').classes('w-full font-mono tp-json').on_value_change(lambda e: req.update(body=e.value or ''))

                def pretty():
                    try:
                        req['body'] = json.dumps(json.loads(req['body']), indent=2, ensure_ascii=False)
                        text.value = req['body']
                    except ValueError as exc:
                        ui.notify(f'Not valid JSON: {exc}', type='warning')

                ui.button('Format JSON', icon='data_object', on_click=pretty).props('flat dense')
            elif req['body_type'] == 'form':
                kv_editor(req['form'])
        editor()

    def auth_editor(req: dict):
        auth = req['auth']

        @ui.refreshable
        def editor():
            ui.select({'none': 'No auth', 'bearer': 'Bearer token', 'apikey': 'API key header'}, value=auth['type'],
                      label='Type').props('dense outlined').classes('w-56').on_value_change(
                lambda e: (auth.update(type=e.value), editor.refresh()))
            if auth['type'] == 'bearer':
                ui.input('Token', value=auth['token'], placeholder='{{token}}', password=not auth['token'].startswith('{{'),
                         password_toggle_button=True).props('dense outlined').classes('w-full').on_value_change(
                    lambda e: auth.update(token=e.value or ''))
            elif auth['type'] == 'apikey':
                with ui.row().classes('w-full no-wrap gap-2'):
                    ui.input('Header name', value=auth['key'], placeholder='x-api-key').props('dense outlined').on_value_change(
                        lambda e: auth.update(key=e.value or ''))
                    ui.input('Value', value=auth['value'], placeholder='{{api_key}}', password=True,
                             password_toggle_button=True).props('dense outlined').classes('flex-grow').on_value_change(
                        lambda e: auth.update(value=e.value or ''))
        editor()

    def tests_editor(req: dict):
        @ui.refreshable
        def editor():
            ui.label('Checks run after every Send. All must pass for the request to pass.').classes('text-xs text-grey-6')
            for test in req['tests']:
                with ui.row().classes('w-full no-wrap items-center gap-2'):
                    ui.select(TEST_KINDS, value=test['kind']).props('dense outlined').classes('w-52').on_value_change(
                        lambda e, t=test: (t.update(kind=e.value), editor.refresh()))
                    if test['kind'].startswith('JSON field'):
                        ui.input(placeholder='field e.g. data.status', value=test['path']).props('dense outlined').classes('w-48 font-mono').on_value_change(
                            lambda e, t=test: t.update(path=e.value or ''))
                    if test['kind'] != 'JSON field exists':
                        ui.input(placeholder='expected', value=test['expected']).props('dense outlined').classes('flex-grow').on_value_change(
                            lambda e, t=test: t.update(expected=e.value or ''))
                    else:
                        ui.space()
                    ui.button(icon='close', on_click=lambda t=test: (req['tests'].remove(t), editor.refresh())).props('flat round dense')
            ui.button('Add check', icon='add', on_click=lambda: (req['tests'].append({'kind': 'Status code is', 'path': '', 'expected': '200'}),
                                                                  editor.refresh())).props('flat dense')
        editor()

    def extract_editor(req: dict):
        @ui.refreshable
        def editor():
            ui.label('Save a value from the JSON response into a variable for the next request (e.g. token, order_id).').classes('text-xs text-grey-6')
            for rule in req['extract']:
                with ui.row().classes('w-full no-wrap items-center gap-2'):
                    ui.input(placeholder='variable e.g. token', value=rule['var']).props('dense outlined').classes('w-48 font-mono').on_value_change(
                        lambda e, r=rule: r.update(var=(e.value or '').strip()))
                    ui.label('←').classes('text-grey-6')
                    ui.input(placeholder='JSON field e.g. data.token', value=rule['path']).props('dense outlined').classes('flex-grow font-mono').on_value_change(
                        lambda e, r=rule: r.update(path=(e.value or '').strip()))
                    ui.button(icon='close', on_click=lambda r=rule: (req['extract'].remove(r), editor.refresh())).props('flat round dense')
            ui.button('Add', icon='add', on_click=lambda: (req['extract'].append({'var': '', 'path': ''}), editor.refresh())).props('flat dense')
        editor()

    # ---------------- response rendering ----------------
    def render_response(result: dict, report: bool):
        with ui.row().classes('w-full items-center gap-3'):
            if result.get('status') is not None:
                ui.label(f'{result["status"]}').classes('tp-chip').style(f'background: {status_color(result["status"])}; color: #fff')
                ui.label(f'{result["time_ms"]} ms').classes('tp-chip tp-chip-outline')
                ui.label(f'{result["size"]:,} B').classes('tp-chip tp-chip-outline')
            if result['tests']:
                ok = sum(t['passed'] for t in result['tests'])
                ui.label(f'Checks {ok}/{len(result["tests"])}').classes('tp-chip').style(
                    f'background: {"#1E8449" if ok == len(result["tests"]) else "#B00020"}; color: #fff')
            if report and not result['passed']:
                ui.space()
                ui.button('Report as bug', icon='bug_report', on_click=lambda: report_bug(state['current'], result)).props('flat dense').classes('tp-secondary')
        if result.get('error'):
            ui.label(result['error']).classes('text-negative')
        with ui.tabs().props('dense align=left no-caps').classes('w-full') as tabs:
            t_body = ui.tab('Body')
            t_tests = ui.tab('Checks')
            t_headers = ui.tab('Headers')
            t_sent = ui.tab('Request sent')
        with ui.tab_panels(tabs, value=t_body).classes('w-full'):
            with ui.tab_panel(t_body):
                if result.get('json') is not None:
                    ui.code(json.dumps(result['json'], indent=2, ensure_ascii=False), language='json').classes('w-full tp-code')
                elif result.get('body'):
                    ui.code(result['body'][:20000], language='html').classes('w-full tp-code')
                else:
                    ui.label('(empty body)').classes('text-grey-6')
            with ui.tab_panel(t_tests):
                if not result['tests']:
                    ui.label('No checks. Add some in the Tests tab.').classes('text-grey-6')
                for test in result['tests']:
                    with ui.row().classes('items-center gap-2 no-wrap'):
                        ui.icon('check_circle' if test['passed'] else 'cancel').style(
                            f'color: {"#1E8449" if test["passed"] else "#B00020"}')
                        ui.label(test['name']).classes('font-bold text-sm')
                        if test['message']:
                            ui.label(test['message']).classes('text-xs text-grey-6')
            with ui.tab_panel(t_headers):
                for key, value in result.get('headers', {}).items():
                    with ui.row().classes('gap-2 no-wrap'):
                        ui.label(key).classes('font-mono text-xs font-bold')
                        ui.label(value).classes('font-mono text-xs text-grey-7')
            with ui.tab_panel(t_sent):
                ui.code(engine.describe_request(result['request']), language='http').classes('w-full tp-code')

    # ---------------- actions ----------------
    def set_variable(key, value, secret):
        if not key:
            return
        if secret or SENSITIVE.search(key):
            state['secrets'][key] = value or ''
            state['collection']['variables'].pop(key, None)
        else:
            state['collection']['variables'][key] = value or ''
            persist()

    def remove_variable(key):
        state['secrets'].pop(key, None)
        state['collection']['variables'].pop(key, None)
        persist()
        variables_view.refresh()

    def persist():
        save_collection(reporter, state['project'], state['collection'])

    def open_request(req: dict):
        state['current'] = req
        state['result'] = None
        request_view.refresh()
        response_view.refresh()
        collection_view.refresh()

    def save_request():
        req = state['current']
        if not req.get('name'):
            ui.notify('Give the request a name first', type='warning')
            return
        moved = move_secrets_to_variables(req, state['secrets'])
        requests = [r for r in state['collection']['requests'] if r['name'] != req['name']]
        existing = [r['name'] for r in state['collection']['requests']]
        position = existing.index(req['name']) if req['name'] in existing else len(requests)
        requests.insert(position, copy.deepcopy(req))
        state['collection']['requests'] = requests
        persist()
        collection_view.refresh()
        variables_view.refresh()
        if moved:
            request_view.refresh()
            ui.notify(f'Saved. Secret values ({", ".join(moved)}) were moved into masked variables and not stored.', type='info', multi_line=True)
        else:
            ui.notify(f'"{req["name"]}" saved', type='positive')

    def delete_request():
        name = state['current'].get('name')
        state['collection']['requests'] = [r for r in state['collection']['requests'] if r['name'] != name]
        persist()
        open_request(new_request())

    async def send_current(button):
        button.props('loading')
        try:
            result = await engine.send(state['current'], variables())
        finally:
            button.props(remove='loading')
        apply_extracted(result)
        state['result'] = result
        response_view.refresh()

    def apply_extracted(result):
        for key, value in result.get('extracted', {}).items():
            set_variable(key, value, bool(SENSITIVE.search(key)))
        if result.get('extracted'):
            variables_view.refresh()

    def report_bug(req, result):
        outcome, bug_id = file_bug(reporter, build_api_bug(req.get('name') or 'request', req, result,
                                                           clean_name(state['project']), reporter, datetime.now()))
        ui.notify({'new': f'Bug {bug_id} created', 'updated': f'Already reported as {bug_id} (seen again)',
                   'reopened': f'{bug_id} reopened', 'rejected': f'{bug_id} was marked Rejected, not filed'}[outcome],
                  type='positive' if outcome == 'new' else 'info')

    async def run_flow(flow_name: str):
        if state['running']:
            return
        by_name = {r['name']: r for r in state['collection']['requests']}
        steps = state['collection']['flows'].get(flow_name, [])
        missing = [s for s in steps if s not in by_name]
        if missing:
            ui.notify(f'Flow uses missing request(s): {", ".join(missing)}', type='warning')
            return
        state.update(running=True, flow_results=[], flow_name=flow_name)
        flow_view.refresh()
        stamp = datetime.now()
        try:
            for name in steps:
                result = await engine.send(by_name[name], variables())
                apply_extracted(result)
                if not result['passed'] and auto_bugs.value:
                    outcome, bug_id = file_bug(reporter, build_api_bug(name, by_name[name], result,
                                                                       clean_name(state['project']), reporter, stamp))
                    result['bug'] = {'new': f'🐞 Bug {bug_id} created', 'updated': f'🐞 Already reported as {bug_id} (seen again)',
                                     'reopened': f'🐞 {bug_id} reopened', 'rejected': f'🐞 {bug_id} is Rejected, not filed'}[outcome]
                state['flow_results'].append((name, result))
                flow_view.refresh()
                if not result['passed'] and stop_on_fail.value:
                    break
        finally:
            state['running'] = False
            flow_view.refresh()
        passed = sum(1 for _, r in state['flow_results'] if r['passed'])
        record_api_flow(flow_name, len(state['flow_results']), passed, state['project'], reporter)
        ui.notify(f'{flow_name}: {passed} of {len(steps)} steps passed',
                  type='positive' if passed == len(steps) else 'warning')

    def edit_flow(flow_name: str):
        names = [r['name'] for r in state['collection']['requests']]
        if not names:
            ui.notify('Save some requests first', type='warning')
            return
        steps = list(state['collection']['flows'].get(flow_name, []))
        dialog = ui.dialog()
        with dialog, ui.card().classes('w-full').style('max-width: 560px'):
            ui.label('Edit flow' if flow_name else 'New flow').classes('text-xl font-bold')
            name_input = ui.input('Flow name', value=flow_name).props('outlined dense').classes('w-full')

            @ui.refreshable
            def step_list():
                for index, step in enumerate(steps):
                    with ui.row().classes('w-full items-center no-wrap gap-2'):
                        ui.label(f'{index + 1}.').classes('w-6')
                        ui.label(step).classes('flex-grow')
                        ui.button(icon='arrow_upward', on_click=lambda i=index: (steps.insert(i - 1, steps.pop(i)) if i else None,
                                                                                 step_list.refresh())).props('flat round dense')
                        ui.button(icon='close', on_click=lambda i=index: (steps.pop(i), step_list.refresh())).props('flat round dense')

            step_list()
            with ui.row().classes('w-full items-center no-wrap gap-2'):
                picker = ui.select(names, label='Add request').props('outlined dense').classes('flex-grow')
                ui.button(icon='add', on_click=lambda: (steps.append(picker.value), step_list.refresh()) if picker.value else None).props('flat round')
            with ui.row().classes('w-full justify-end gap-2'):
                def delete():
                    state['collection']['flows'].pop(flow_name, None)
                    persist()
                    collection_view.refresh()
                    dialog.close()

                def save():
                    new_name = (name_input.value or '').strip()
                    if not new_name or not steps:
                        ui.notify('Give the flow a name and at least one step', type='warning')
                        return
                    flows = state['collection']['flows']
                    if flow_name and flow_name != new_name:
                        flows.pop(flow_name, None)
                    flows[new_name] = list(steps)
                    persist()
                    collection_view.refresh()
                    dialog.close()

                if flow_name:
                    ui.button('Delete', icon='delete', on_click=delete).props('flat').classes('tp-secondary')
                ui.button('Cancel', on_click=dialog.close).props('flat').classes('tp-secondary')
                ui.button('Save', icon='save', on_click=save).classes('tp-primary')
        dialog.open()

    def load_demo():
        demo = payment_demo(mock_base)
        collection = state['collection']
        existing = {r['name'] for r in collection['requests']}
        collection['requests'] += [r for r in demo['requests'] if r['name'] not in existing]
        collection['flows'].update(demo['flows'])
        for key, value in demo['variables'].items():
            collection['variables'].setdefault(key, value)
        for key, value in demo['session_secrets'].items():
            state['secrets'].setdefault(key, value)
        persist()
        collection_view.refresh()
        variables_view.refresh()
        open_request(copy.deepcopy(demo['requests'][0]))
        ui.notify('Payment demo loaded: run "Payment success flow" ▶ on the left', type='positive')

    def change_project(value):
        state['project'] = clean_name(value)
        app.storage.user['api_lab_project'] = state['project']
        state['collection'] = load_collection(reporter, state['project'])
        state['flow_results'] = []
        collection_view.refresh()
        variables_view.refresh()
        flow_view.refresh()
        open_request(new_request())

    with ui.row().classes('w-full min-h-screen no-wrap gap-0 tp-dashboard'):
        render_sidebar(user, 'API Lab')

        with ui.column().classes('tp-main flex-grow p-6 md:p-8 gap-5 min-w-0'):
            with ui.row().classes('w-full items-center justify-between'):
                with ui.column().classes('gap-1'):
                    ui.label('API TESTING LAB').classes('text-xs tp-accent-text font-bold tracking-widest')
                    ui.label('API Lab').classes('text-3xl font-bold')
                    ui.label('Send requests, check responses and run chained API flows, Postman style.').classes('text-grey-5')
                with ui.row().classes('items-center gap-2'):
                    project_select = ui.select(project_names(reporter), label='Project', with_input=True,
                                               new_value_mode='add-unique', clearable=True,
                                               value=start_project or None).props('outlined dense').classes('w-56')
                    ui.button('Load payment demo', icon='credit_card', on_click=lambda: load_demo()).props('flat').classes('tp-secondary')
                    ui.button('New request', icon='add', on_click=lambda: open_request(new_request())).classes('tp-primary')
            ui.separator()

            with ui.row().classes('w-full no-wrap gap-4 items-start tp-api-row'):
                # ---------------- LEFT: collection, flows, variables ----------------
                with ui.column().classes('tp-api-side gap-4'):
                    @ui.refreshable
                    def collection_view():
                        requests = state['collection']['requests']
                        with ui.card().classes('tp-tool-card w-full gap-1'):
                            ui.label('COLLECTION').classes('tp-accent-text font-bold tracking-widest text-xs')
                            if not requests:
                                ui.label('No saved requests. Click "Load payment demo" or build one and Save.').classes('text-grey-6 text-sm')
                            for saved in requests:
                                active = saved['name'] == state['current'].get('name')
                                with ui.row().classes('w-full no-wrap items-center gap-2 tp-api-item' + (' tp-api-active' if active else '')).on(
                                        'click', lambda s=saved: open_request(copy.deepcopy(s))):
                                    ui.label(saved['method']).classes('tp-method').style(f'color: {METHOD_COLORS.get(saved["method"], "#555")}')
                                    ui.label(saved['name']).classes('text-sm ellipsis')
                        flows = state['collection']['flows']
                        with ui.card().classes('tp-tool-card w-full gap-2'):
                            ui.label('FLOWS').classes('tp-accent-text font-bold tracking-widest text-xs')
                            if not flows:
                                ui.label('Chain saved requests into a flow, e.g. Login → Create order → Pay → Check status.').classes('text-grey-6 text-sm')
                            for flow_name, steps in flows.items():
                                with ui.column().classes('w-full gap-0 tp-flow-item'):
                                    with ui.row().classes('w-full items-center justify-between no-wrap'):
                                        ui.label(flow_name).classes('font-bold text-sm')
                                        with ui.row().classes('gap-0 no-wrap'):
                                            ui.button(icon='play_arrow', on_click=lambda f=flow_name: run_flow(f)).props(
                                                'flat round dense').tooltip('Run flow')
                                            ui.button(icon='edit', on_click=lambda f=flow_name: edit_flow(f)).props(
                                                'flat round dense').tooltip('Edit flow')
                                    ui.label(' → '.join(steps)).classes('text-xs text-grey-6')
                            ui.button('New flow', icon='account_tree', on_click=lambda: edit_flow('')).props('flat dense').classes('tp-secondary')

                    collection_view()

                    with ui.card().classes('tp-tool-card w-full gap-1'):
                        ui.label('FLOW OPTIONS').classes('tp-accent-text font-bold tracking-widest text-xs')
                        auto_bugs = ui.switch('Create bugs for failed steps', value=True)
                        stop_on_fail = ui.switch('Stop at first failure', value=False)

                    with ui.card().classes('tp-tool-card w-full gap-2'):
                        ui.label('VARIABLES').classes('tp-accent-text font-bold tracking-widest text-xs')
                        ui.label('Use as {{name}} anywhere. Secret ones (token, password, card…) are masked and never saved.').classes('text-grey-6 text-xs')

                        @ui.refreshable
                        def variables_view():
                            merged = variables()
                            for key in sorted(merged):
                                secret = bool(SENSITIVE.search(key))
                                with ui.row().classes('w-full no-wrap items-center gap-1'):
                                    ui.label(key).classes('text-xs font-mono tp-var-key')
                                    ui.input(value=str(merged[key]), password=secret, password_toggle_button=secret).props(
                                        'dense outlined').classes('flex-grow tp-var-input').on_value_change(
                                        lambda e, k=key, s=secret: set_variable(k, e.value, s))
                                    ui.button(icon='close', on_click=lambda k=key: remove_variable(k)).props('flat round dense size=sm')
                            with ui.row().classes('w-full no-wrap items-center gap-1'):
                                new_key = ui.input(placeholder='new variable').props('dense outlined').classes('flex-grow')
                                ui.button(icon='add', on_click=lambda: (set_variable((new_key.value or '').strip(), '', False),
                                                                         variables_view.refresh())).props('flat round dense')

                        variables_view()

                # ---------------- RIGHT: request + response ----------------
                with ui.column().classes('flex-grow gap-4 min-w-0'):
                    @ui.refreshable
                    def request_view():
                        req = state['current']
                        with ui.card().classes('tp-tool-card w-full gap-3'):
                            with ui.row().classes('w-full no-wrap items-center gap-2'):
                                ui.input('Request name', value=req['name']).props('dense outlined').classes('w-64').on_value_change(
                                    lambda e: req.update(name=(e.value or '').strip()))
                                ui.space()
                                ui.button('Save', icon='save', on_click=save_request).props('flat').classes('tp-secondary')
                                ui.button(icon='delete', on_click=delete_request).props('flat round').tooltip('Delete from collection')
                            with ui.row().classes('w-full no-wrap items-center gap-2'):
                                ui.select(METHODS, value=req['method']).props('dense outlined').classes('w-28 tp-method-select').on_value_change(
                                    lambda e: req.update(method=e.value))
                                ui.input(placeholder='{{base_url}}/orders', value=req['url']).props('dense outlined').classes(
                                    'flex-grow font-mono').on_value_change(lambda e: req.update(url=e.value or ''))
                                send_button = ui.button('Send', icon='send', on_click=lambda: send_current(send_button)).classes('tp-primary px-6')

                            with ui.tabs().classes('w-full tp-api-tabs').props('dense align=left no-caps') as tabs:
                                t_params = ui.tab('Params')
                                t_headers = ui.tab('Headers')
                                t_body = ui.tab('Body')
                                t_auth = ui.tab('Auth')
                                t_tests = ui.tab(f'Tests ({len(req["tests"])})')
                                t_extract = ui.tab(f'Save to variable ({len(req["extract"])})')
                            with ui.tab_panels(tabs, value=t_body if req['body_type'] != 'none' else t_params).classes('w-full'):
                                with ui.tab_panel(t_params):
                                    kv_editor(req['params'])
                                with ui.tab_panel(t_headers):
                                    kv_editor(req['headers'])
                                with ui.tab_panel(t_body):
                                    body_editor(req)
                                with ui.tab_panel(t_auth):
                                    auth_editor(req)
                                with ui.tab_panel(t_tests):
                                    tests_editor(req)
                                with ui.tab_panel(t_extract):
                                    extract_editor(req)

                    request_view()

                    @ui.refreshable
                    def response_view():
                        result = state['result']
                        with ui.card().classes('tp-tool-card w-full gap-3'):
                            ui.label('RESPONSE').classes('tp-accent-text font-bold tracking-widest text-xs')
                            if not result:
                                ui.label('Click Send to see the response here.').classes('text-grey-6')
                                return
                            render_response(result, report=True)

                    response_view()

                    @ui.refreshable
                    def flow_view():
                        results = state['flow_results']
                        if not results and not state['running']:
                            return
                        with ui.card().classes('tp-tool-card w-full gap-2'):
                            passed = sum(1 for _, r in results if r['passed'])
                            with ui.row().classes('w-full items-center justify-between'):
                                ui.label(f'FLOW · {state["flow_name"]}').classes('tp-accent-text font-bold tracking-widest text-xs')
                                if results:
                                    ui.label(f'{passed} of {len(results)} steps passed' + (' · running…' if state['running'] else '')).classes(
                                        'tp-chip').style(f'background: {"#1E8449" if passed == len(results) else "#B00020"}; color: #fff')
                            for index, (name, result) in enumerate(results, start=1):
                                icon, color = ('check_circle', '#1E8449') if result['passed'] else ('cancel', '#B00020')
                                with ui.expansion(f'{index}. {name}', icon=icon).classes('w-full tp-flow-step').props(
                                        f'header-style="color: {color}"'):
                                    render_response(result, report=False)
                                    if result.get('bug'):
                                        ui.label(result['bug']).classes('text-sm tp-accent-text')

                    flow_view()

    project_select.on_value_change(lambda e: change_project(e.value))

