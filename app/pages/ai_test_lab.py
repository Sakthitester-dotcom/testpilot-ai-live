import json
import re
from io import BytesIO

from nicegui import ui, app
from app.components.sidebar import render_sidebar
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment

from app.agents.requirement_agent import analyze_requirement
from app.agents.test_case_agent import design_test_cases
from app.utils.stats_store import record_cases_generated
from app.agents.clarification_agent import get_clarification_questions
from app.agents.unexpected_behavior_agent import review_test_cases
from app.agents.regeneration_agent import regenerate_flagged_case


def normalize_case(case):
    """Support different JSON field naming conventions."""
    normalized = {
        re.sub(r'[^a-z0-9]', '', str(key).lower()): value
        for key, value in case.items()
    }

    return {
        'id': normalized.get('id', 'N/A'),
        'scenario': normalized.get('scenario', 'No scenario provided'),
        'preconditions': normalized.get('preconditions', ''),
        'steps': normalized.get('steps', []),
        'test_data': normalized.get('testdata', ''),
        'expected_result': normalized.get('expectedresult', ''),
        'priority': normalized.get('priority', 'Medium'),
    }


def extract_test_cases(response):
    """Parse valid JSON or recover complete objects from truncated JSON."""
    cleaned = response.strip()

    if cleaned.startswith('```'):
        cleaned = re.sub(r'^```(?:json)?\s*', '', cleaned)
        cleaned = re.sub(r'\s*```$', '', cleaned)

    try:
        parsed = json.loads(cleaned)

        if isinstance(parsed, list):
            raw_cases = parsed
        else:
            raw_cases = (
                parsed.get('test_cases')
                or parsed.get('testcases')
                or []
            )

        cases = [
            normalize_case(case)
            for case in raw_cases
            if isinstance(case, dict)
        ]

        if cases:
            return cases, False

    except (json.JSONDecodeError, AttributeError, TypeError):
        pass

    # Recover complete test-case objects if the final response was cut off.
    match = re.search(
        r'"(?:test_cases|testcases)"\s*:\s*\[',
        cleaned,
        re.IGNORECASE,
    )

    if not match:
        raise ValueError('Could not find a test cases array in the AI response.')

    decoder = json.JSONDecoder()
    position = match.end()
    recovered = []

    while position < len(cleaned):
        while position < len(cleaned) and cleaned[position] in ' \t\r\n,':
            position += 1

        if position >= len(cleaned) or cleaned[position] == ']':
            break

        try:
            item, end_position = decoder.raw_decode(cleaned, position)
        except json.JSONDecodeError:
            # The remaining object is incomplete; keep earlier complete cases.
            break

        if isinstance(item, dict):
            recovered.append(normalize_case(item))

        position = end_position

    if not recovered:
        raise ValueError(
            'The AI response was incomplete and no complete test cases could be recovered.'
        )

    return recovered, True


def create_excel(cases):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Test Cases'

    headers = [
        'SI No',
        'Test Case ID',
        'Test Scenario',
        'Preconditions',
        'Test Steps',
        'Test Data',
        'Expected Result',
        'Priority',
    ]

    sheet.append(headers)

    for index, case in enumerate(cases, start=1):
        steps = case.get('steps', [])
        if isinstance(steps, list):
            steps_text = '\n'.join(str(step) for step in steps)
        else:
            steps_text = str(steps)

        test_data = case.get('test_data', '')

        if isinstance(test_data, dict):
            test_data_text = '\n'.join(
                f'{key}: {value}' for key, value in test_data.items()
            )
        elif isinstance(test_data, list):
            test_data_text = '\n'.join(str(item) for item in test_data)
        else:
            test_data_text = str(test_data) if test_data is not None else ''

        sheet.append([
            index,
            case.get('id', 'N/A'),
            case.get('scenario', ''),
            case.get('preconditions', ''),
            steps_text,
            test_data_text,
            case.get('expected_result', ''),
            case.get('priority', 'Medium'),
        ])

    for cell in sheet[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='263B63')
        cell.alignment = Alignment(horizontal='center', vertical='center')

    widths = [10, 18, 55, 40, 60, 35, 55, 15]

    for column, width in enumerate(widths, start=1):
        sheet.column_dimensions[
            sheet.cell(row=1, column=column).column_letter
        ].width = width

    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical='top', wrap_text=True)

    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = sheet.dimensions

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


@ui.page('/ai-test-lab')
def ai_test_lab():

    user = app.storage.user.get('user')
    if not user:
        ui.navigate.to('/')
        return

    generated_cases = []
    analysis_state = {"text": "", "requirement": ""}
    question_inputs = []
    authoritative_answers = []
    review_findings = []
    review_decision_inputs = []

    with ui.row().classes('w-full min-h-screen no-wrap gap-0 tp-dashboard'):
        render_sidebar(user, 'AI Test Lab')
        with ui.column().classes('tp-main flex-grow p-6 md:p-8 gap-6'):
            ui.label('AI TEST LAB').classes('text-3xl font-bold')
            ui.label(
                'Agent-powered manual test case generation'
            ).classes('text-gray-400')

            with ui.card().classes('w-full'):
                ui.label('Requirement Input').classes('text-xl font-bold')

                requirement_input = ui.textarea(
                    label='Software Requirement',
                    placeholder='Paste your software requirement here...',
                ).classes('w-full').props('rows=10')

                with ui.row().classes('w-full gap-2'):
                    generate_button = ui.button(
                        'Analyze Requirement',
                        icon='psychology',
                    ).props('color=primary')

                    clear_button = ui.button(
                        'Clear',
                        icon='delete',
                    ).props('color=secondary outline')

                    mic_button = ui.button(
                        'Speak',
                        icon='mic',
                    ).props('color=secondary outline')

                    def _append_speech(e):
                        text = str(e.args or '').strip()
                        if text:
                            current = requirement_input.value or ''
                            requirement_input.value = (current + ' ' + text).strip()

                    mic_button.on('click', _append_speech, js_handler="""() => {
                        const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
                        if (!SR) { alert('Voice input works in Chrome or Edge.'); return; }
                        if (window.__tpRec) { window.__tpRec.stop(); window.__tpRec = null; return; }
                        const rec = new SR();
                        rec.lang = 'en-IN';
                        rec.continuous = true;
                        rec.onresult = (e) => {
                            for (let i = e.resultIndex; i < e.results.length; i++) {
                                if (e.results[i].isFinal) {
                                    emit(e.results[i][0].transcript.trim());
                                }
                            }
                        };
                        rec.onerror = (e) => { alert('Voice error: ' + e.error); window.__tpRec = null; };
                        rec.onend = () => { window.__tpRec = null; };
                        window.__tpRec = rec;
                        rec.start();
                    }""")

            with ui.card().classes('w-full'):
                ui.label('Requirement Analysis').classes('text-xl font-bold')
                analysis_output = ui.markdown(
                    'Waiting for requirement analysis...'
                )

            clarification_card = ui.card().classes('w-full')
            with clarification_card:
                ui.label('Requirement Clarification Chatbot').classes(
                    'text-xl font-bold'
                )
                ui.label(
                    'Answer the questions below. If a detail is not defined, '
                    'mark it as Not specified.'
                ).classes('text-gray-400')

                clarification_container = ui.column().classes('w-full')

                continue_button = ui.button(
                    'Confirm Clarifications & Generate Test Cases',
                    icon='check-circle',
                ).props('color=primary')

                continue_button.disable()

            clarification_card.set_visibility(False)

            with ui.card().classes('w-full'):
                with ui.row().classes('w-full items-center justify-between'):
                    ui.label('Generated Test Cases').classes('text-xl font-bold')

                    with ui.row().classes('gap-2'):
                        review_button = ui.button(
                            'Review Generated Cases',
                            icon='fact_check',
                        ).props('color=primary outline')

                        export_button = ui.button(
                            'Download Excel',
                            icon='download',
                            on_click=lambda: ui.download(
                                create_excel(generated_cases),
                                'TestPilot_AI_Test_Cases.xlsx',
                            ),
                        ).props('color=positive')

                    review_button.disable()
                    export_button.disable()

                status_output = ui.label(
                    'No test cases generated yet.'
                ).classes('text-gray-400')

                test_cases_container = ui.column().classes('w-full')

            review_card = ui.card().classes('w-full')
            with review_card:
                ui.label('Unexpected Behavior Review').classes(
                    'text-xl font-bold'
                )
                ui.label(
                    'Review each potential unsupported behavior and decide '
                    'whether it is confirmed, rejected, or not specified.'
                ).classes('text-gray-400')

                review_status = ui.label(
                    'Review has not started.'
                ).classes('text-gray-400')

                review_container = ui.column().classes('w-full')

                apply_decisions_button = ui.button(
                    'Apply Decisions & Regenerate Flagged Cases',
                    icon='autorenew',
                ).props('color=primary')

                apply_decisions_button.disable()

            review_card.set_visibility(False)

        def clear_all():
            generated_cases.clear()
            question_inputs.clear()
            authoritative_answers.clear()
            review_findings.clear()
            review_decision_inputs.clear()
            analysis_state["text"] = ""
            analysis_state["requirement"] = ""

            review_container.clear()
            review_status.set_text('Review has not started.')
            review_card.set_visibility(False)
            review_button.disable()
            apply_decisions_button.disable()

            requirement_input.set_value('')
            analysis_output.set_content('Waiting for requirement analysis...')
            status_output.set_text('No test cases generated yet.')

            clarification_container.clear()
            test_cases_container.clear()

            clarification_card.set_visibility(False)
            continue_button.disable()
            export_button.disable()
            generate_button.enable()

            ui.notify('Requirement and generated test cases cleared.')

        async def analyze():
            requirement = requirement_input.value or ''

            if not requirement.strip():
                ui.notify('Please enter a requirement first.', type='warning')
                return

            generate_button.disable()
            clear_button.disable()
            continue_button.disable()
            export_button.disable()

            generated_cases.clear()
            question_inputs.clear()
            authoritative_answers.clear()
            review_findings.clear()
            review_decision_inputs.clear()
            analysis_state["text"] = ""
            analysis_state["requirement"] = ""

            review_container.clear()
            review_status.set_text('Review has not started.')
            review_card.set_visibility(False)
            review_button.disable()
            apply_decisions_button.disable()

            test_cases_container.clear()
            clarification_container.clear()

            status_output.set_text('Waiting for clarification...')
            analysis_output.set_content(
                '**Requirement Analyst is analyzing the requirement...**'
            )

            clarification_card.set_visibility(False)

            try:
                # Agent 1: Requirement Analyst
                analysis = await analyze_requirement(requirement)
                analysis_state["text"] = analysis
                analysis_state["requirement"] = requirement.strip()
                analysis_output.set_content(analysis)

                # Agent 2: Clarification Agent
                questions = await get_clarification_questions(
                    requirement,
                    analysis,
                )

                with clarification_container:
                    if not questions:
                        ui.label(
                            'No essential clarification questions found.'
                        ).classes('text-green-400 font-bold')

                        ui.label(
                            'The requirement can proceed to test case generation. '
                            'Review the analysis before continuing.'
                        ).classes('text-gray-400')

                    else:
                        ui.label(
                            f'{len(questions)} clarification question(s) found.'
                        ).classes('font-bold tp-accent-text')

                        for index, item in enumerate(questions, start=1):
                            with ui.card().classes('w-full'):
                                ui.label(
                                    f'AI Tester Question {index}'
                                ).classes('font-bold tp-accent-text')

                                ui.label(
                                    item['question']
                                ).classes('text-base font-semibold')

                                if item['why_it_matters']:
                                    ui.label(
                                        f"Why this matters: {item['why_it_matters']}"
                                    ).classes('text-sm text-gray-400')

                                answer_input = ui.textarea(
                                    label='Your clarification / answer',
                                    placeholder='Enter the confirmed requirement detail...',
                                ).classes('w-full').props('rows=2')

                                not_specified_checkbox = ui.checkbox(
                                    'Not specified in the requirement'
                                )

                                question_inputs.append({
                                    'question': item['question'],
                                    'answer_input': answer_input,
                                    'not_specified': not_specified_checkbox,
                                })

                clarification_card.set_visibility(True)
                continue_button.enable()

                if questions:
                    status_output.set_text(
                        f'{len(questions)} clarification question(s) need review.'
                    )
                    ui.notify(
                        'Please review and answer the clarification questions.',
                        type='warning',
                    )
                else:
                    status_output.set_text(
                        'Analysis complete. Ready for test case generation.'
                    )
                    ui.notify(
                        'No essential clarifications required.',
                        type='positive',
                    )

            except Exception as error:
                status_output.set_text('Requirement analysis failed.')
                analysis_output.set_content(
                    f'**Analysis Error:** {error}'
                )

                ui.notify(
                    f'Requirement analysis failed: {error}',
                    type='negative',
                )

            finally:
                generate_button.enable()
                clear_button.enable()

        async def generate_confirmed_cases():
            requirement = requirement_input.value or ''
            analysis = analysis_state["text"]

            if not requirement.strip() or not analysis.strip():
                ui.notify(
                    'Please analyze the requirement first.',
                    type='warning',
                )
                return

            if requirement.strip() != analysis_state["requirement"]:
                ui.notify(
                    'The requirement has changed. Please analyze it again '
                    'before generating test cases.',
                    type='warning',
                )
                return

            clarification_answers = []

            for item in question_inputs:
                answer = (item['answer_input'].value or '').strip()
                not_specified = item['not_specified'].value

                if answer and not not_specified:
                    clarification_answers.append({
                        'question': item['question'],
                        'answer': answer,
                        'status': 'answered',
                    })
                else:
                    clarification_answers.append({
                        'question': item['question'],
                        'answer': '',
                        'status': 'not_specified',
                    })

            authoritative_answers.clear()
            authoritative_answers.extend(clarification_answers)

            continue_button.disable()
            generate_button.disable()
            clear_button.disable()
            export_button.disable()

            generated_cases.clear()
            review_findings.clear()
            review_decision_inputs.clear()
            review_container.clear()
            review_card.set_visibility(False)
            review_button.disable()
            apply_decisions_button.disable()
            test_cases_container.clear()

            status_output.set_text('Generating test cases...')
            test_cases_container.clear()

            try:
                # Agent 3: Batch Test Case Designer
                response = await design_test_cases(
                    requirement,
                    analysis,
                    clarification_answers,
                )

                payload = json.loads(response)

                if not isinstance(payload, dict):
                    raise ValueError('AI returned an invalid test suite.')

                complete = payload.get('complete') is True
                generation_message = payload.get('message', '')
                cases, was_truncated = extract_test_cases(response)

                generated_cases.extend(cases)
                record_cases_generated(len(cases))
                test_cases_container.clear()

                with test_cases_container:
                    if generation_message:
                        ui.label(
                            str(generation_message)
                        ).classes('text-orange-400 font-semibold whitespace-pre-wrap')

                    if not cases:
                        ui.label(
                            'No test cases were generated.'
                        ).classes('text-orange-400 font-bold')

                    elif complete and not was_truncated:
                        status_output.set_text(
                            f'Complete generation: {len(cases)} test cases.'
                        )
                        ui.label(
                            'All generation batches reported complete.'
                        ).classes('text-green-400 font-bold')

                    else:
                        status_output.set_text(
                            f'Partial generation: {len(cases)} test cases.'
                        )
                        ui.label(
                            'Warning: This test suite may be incomplete. '
                            'Review requirement coverage before using it.'
                        ).classes('text-orange-400 font-bold')

                    ui.label(
                        f'Total Generated Test Cases: {len(cases)}'
                    ).classes('text-lg font-bold')

                    for case in cases:
                        with ui.card().classes('w-full'):
                            with ui.row().classes(
                                'w-full items-center justify-between'
                            ):
                                ui.label(
                                    str(case['id'])
                                ).classes('text-lg font-bold')

                                ui.badge(str(case['priority']))

                            ui.label(
                                str(case['scenario'])
                            ).classes('text-base font-semibold')

                            ui.separator()

                            ui.label('Preconditions').classes(
                                'font-bold tp-accent-text'
                            )
                            ui.label(
                                str(case['preconditions'] or 'Not specified')
                            ).classes('whitespace-pre-wrap')

                            ui.label('Execution Steps').classes(
                                'font-bold tp-accent-text'
                            )

                            steps = case['steps']

                            if isinstance(steps, list):
                                for index, step in enumerate(steps, start=1):
                                    ui.label(
                                        f'{index}. {step}'
                                    ).classes('whitespace-pre-wrap')
                            else:
                                ui.label(
                                    str(steps)
                                ).classes('whitespace-pre-wrap')

                            ui.label('Test Data').classes(
                                'font-bold tp-accent-text'
                            )
                            ui.label(
                                str(case['test_data'] or 'Not specified')
                            ).classes('whitespace-pre-wrap')

                            ui.label('Expected Result').classes(
                                'font-bold text-green-400'
                            )
                            ui.label(
                                str(case['expected_result'] or 'Not specified')
                            ).classes('whitespace-pre-wrap')

                if cases:
                    export_button.enable()
                    review_button.enable()

                if complete and not was_truncated:
                    ui.notify(
                        f'{len(cases)} test cases generated. '
                        'The AI reported complete coverage.',
                        type='positive',
                    )
                else:
                    ui.notify(
                        f'{len(cases)} cases generated, but coverage is not confirmed.',
                        type='warning',
                    )

            except Exception as error:
                status_output.set_text('Generation failed.')
                test_cases_container.clear()

                with test_cases_container:
                    ui.label(
                        f'Generation Error: {error}'
                    ).classes('text-red-400')

                ui.notify(
                    f'AI generation failed: {error}',
                    type='negative',
                )

                continue_button.enable()

            finally:
                generate_button.enable()
                clear_button.enable()

        async def run_review():
            if not generated_cases:
                ui.notify('Generate test cases before reviewing.', type='warning')
                return

            if requirement_input.value.strip() != analysis_state["requirement"]:
                ui.notify('Requirement changed. Analyze it again first.', type='warning')
                return

            review_button.disable()
            apply_decisions_button.disable()
            review_container.clear()
            review_findings.clear()
            review_decision_inputs.clear()
            review_status.set_text('Auditing generated test cases...')

            review_card.set_visibility(True)

            try:
                result = await review_test_cases(
                    analysis_state["requirement"],
                    generated_cases,
                    authoritative_answers,
                )

                findings = result.get("findings", [])
                review_findings.extend(findings)

                if not findings:
                    review_status.set_text(
                        'Review complete. No unsupported behavior was identified.'
                    )
                    with review_container:
                        ui.label(
                            'No potential unsupported behaviors found. '
                            'The generated cases are ready for tester review.'
                        ).classes('text-green-400 font-semibold')
                    ui.notify('Review completed with no findings.', type='positive')
                    return

                with review_container:
                    ui.label(
                        f'{len(findings)} test case(s) contain potential findings.'
                    ).classes('font-semibold text-orange-400')

                    for finding_index, finding in enumerate(findings):
                        with ui.card().classes('w-full'):
                            ui.label(
                                f"Test Case: {finding['case_id']}"
                            ).classes('text-lg font-bold tp-accent-text')

                            ui.label(finding.get('scenario', '')).classes(
                                'font-semibold'
                            )

                            for issue_index, issue in enumerate(finding['issues']):
                                with ui.card().classes('w-full'):
                                    ui.label(
                                        f"Finding {issue_index + 1}: "
                                        f"{issue['unsupported_behavior']}"
                                    ).classes('font-semibold text-orange-400')

                                    ui.label('Evidence in generated case').classes(
                                        'font-bold tp-accent-text'
                                    )
                                    ui.label(issue['evidence']).classes(
                                        'whitespace-pre-wrap'
                                    )

                                    ui.label('Why it may be unsupported').classes(
                                        'font-bold tp-accent-text'
                                    )
                                    ui.label(issue['reason']).classes(
                                        'whitespace-pre-wrap'
                                    )

                                    ui.label('Tester confirmation question').classes(
                                        'font-bold tp-accent-text'
                                    )
                                    ui.label(issue['question']).classes(
                                        'whitespace-pre-wrap'
                                    )

                                    decision = ui.select(
                                        options={
                                            'confirmed': 'Confirm this behavior',
                                            'rejected': 'Reject this behavior',
                                            'not_specified': 'Not specified',
                                        },
                                        label='Your decision',
                                    ).classes('w-full')

                                    confirmation = ui.textarea(
                                        label='Confirmed requirement detail',
                                        placeholder=(
                                            'Required when confirming: enter the '
                                            'exact behavior you are confirming.'
                                        ),
                                    ).classes('w-full').props('rows=2')

                                    review_decision_inputs.append({
                                        'case_id': finding['case_id'],
                                        'issue': issue,
                                        'decision': decision,
                                        'confirmation': confirmation,
                                    })

                review_status.set_text(
                    f'{sum(len(f["issues"]) for f in findings)} finding(s) need your decision.'
                )
                apply_decisions_button.enable()
                ui.notify('Review findings are ready for your decisions.', type='warning')

            except Exception as error:
                review_status.set_text('Review failed.')
                with review_container:
                    ui.label(f'Review Error: {error}').classes('text-red-400')
                ui.notify(f'Unexpected behavior review failed: {error}', type='negative')

            finally:
                review_button.enable()

        async def apply_review_decisions():
            if not review_decision_inputs:
                ui.notify('There are no review decisions to apply.', type='warning')
                return

            current_requirement = (requirement_input.value or '').strip()
            if current_requirement != analysis_state['requirement']:
                ui.notify(
                    'The requirement has changed. Analyze it and generate test cases again before applying these decisions.',
                    type='warning',
                )
                return

            grouped_decisions = {}

            for item in review_decision_inputs:
                decision = item['decision'].value
                confirmation = (item['confirmation'].value or '').strip()

                if decision not in ('confirmed', 'rejected', 'not_specified'):
                    ui.notify(
                        f"Please select a decision for: {item['issue']['unsupported_behavior']}",
                        type='warning',
                    )
                    return

                if decision == 'confirmed' and not confirmation:
                    ui.notify(
                        'Enter the exact confirmed requirement detail for every Confirm decision.',
                        type='warning',
                    )
                    return

                case_id = item['case_id']
                grouped_decisions.setdefault(case_id, []).append({
                    'unsupported_behavior': item['issue']['unsupported_behavior'],
                    'evidence': item['issue']['evidence'],
                    'decision': decision,
                    'confirmation': confirmation if decision == 'confirmed' else '',
                })

            apply_decisions_button.disable()
            review_button.disable()
            review_status.set_text('Regenerating flagged test cases...')

            original_cases = list(generated_cases)
            replacements = {}
            removed_case_ids = set()
            failed_case_ids = []

            try:
                for case_id, decisions in grouped_decisions.items():
                    original_case = next(
                        (case for case in original_cases if str(case['id']) == str(case_id)),
                        None,
                    )

                    if original_case is None:
                        failed_case_ids.append(case_id)
                        continue

                    confirmed_answers = [
                        answer.copy() for answer in authoritative_answers
                        if answer.get('status') == 'answered'
                    ]

                    for decision_item in decisions:
                        if decision_item['decision'] == 'confirmed':
                            confirmed_answers.append({
                                'question': decision_item['unsupported_behavior'],
                                'answer': decision_item['confirmation'],
                                'status': 'answered',
                            })

                    try:
                        result = await regenerate_flagged_case(
                            analysis_state['requirement'],
                            confirmed_answers,
                            original_case,
                            decisions,
                        )

                        replacement = result.get('replacement')

                        if replacement is None:
                            removed_case_ids.add(case_id)
                        else:
                            replacements[case_id] = replacement

                    except Exception as error:
                        failed_case_ids.append(case_id)
                        ui.notify(
                            f'Regeneration failed for {case_id}: {error}',
                            type='warning',
                        )

                updated_cases = []

                for case in original_cases:
                    case_id = str(case['id'])

                    if case_id in removed_case_ids:
                        continue

                    updated_cases.append(
                        replacements.get(case_id, case)
                    )

                generated_cases[:] = updated_cases

                test_cases_container.clear()

                with test_cases_container:
                    ui.label(
                        f'Total Test Cases: {len(generated_cases)}'
                    ).classes('text-lg font-bold')

                    for case in generated_cases:
                        with ui.card().classes('w-full'):
                            with ui.row().classes(
                                'w-full items-center justify-between'
                            ):
                                ui.label(str(case['id'])).classes(
                                    'text-lg font-bold'
                                )
                                ui.badge(str(case.get('priority', 'Medium')))

                            ui.label(str(case.get('scenario', ''))).classes(
                                'text-base font-semibold'
                            )
                            ui.separator()

                            ui.label('Preconditions').classes(
                                'font-bold tp-accent-text'
                            )
                            ui.label(
                                str(case.get('preconditions') or 'Not specified')
                            ).classes('whitespace-pre-wrap')

                            ui.label('Execution Steps').classes(
                                'font-bold tp-accent-text'
                            )

                            steps = case.get('steps', [])
                            if isinstance(steps, list):
                                for index, step in enumerate(steps, start=1):
                                    ui.label(f'{index}. {step}').classes(
                                        'whitespace-pre-wrap'
                                    )
                            else:
                                ui.label(str(steps)).classes('whitespace-pre-wrap')

                            ui.label('Test Data').classes(
                                'font-bold tp-accent-text'
                            )
                            ui.label(
                                str(case.get('test_data') or 'Not specified')
                            ).classes('whitespace-pre-wrap')

                            ui.label('Expected Result').classes(
                                'font-bold text-green-400'
                            )
                            ui.label(
                                str(case.get('expected_result') or 'Not specified')
                            ).classes('whitespace-pre-wrap')

                if generated_cases:
                    export_button.enable()
                else:
                    export_button.disable()

                review_container.clear()
                review_findings.clear()
                review_decision_inputs.clear()
                apply_decisions_button.disable()
                review_button.enable()

                if failed_case_ids:
                    review_status.set_text(
                        f'Regeneration finished with {len(failed_case_ids)} failure(s). '
                        'Original cases were retained where regeneration failed. '
                        'Run the review again after checking them.'
                    )
                    ui.notify(
                        'Some original cases were retained because regeneration failed.',
                        type='warning',
                    )
                else:
                    review_status.set_text(
                        'Decisions applied. Review the revised cases and run another audit.'
                    )
                    ui.notify(
                        f'Regeneration complete. {len(removed_case_ids)} case(s) removed.',
                        type='positive',
                    )

            except Exception as error:
                review_status.set_text('Could not apply review decisions.')
                apply_decisions_button.enable()
                review_button.enable()
                ui.notify(
                    f'Applying review decisions failed: {error}',
                    type='negative',
                )

        generate_button.on_click(analyze)
        continue_button.on_click(generate_confirmed_cases)
        review_button.on_click(run_review)
        apply_decisions_button.on_click(apply_review_decisions)
        clear_button.on_click(clear_all)
