"""Read test cases from the Excel file exported by AI Test Lab (or a hand-written one)."""
import io
import re

from openpyxl import load_workbook

HEADER_ALIASES = {
    'id': {'testcaseid', 'tcid', 'id', 'caseid', 'testid'},
    'scenario': {'testscenario', 'scenario', 'title', 'testcase', 'testcasename', 'summary', 'description'},
    'preconditions': {'preconditions', 'precondition', 'prerequisites', 'prerequisite'},
    'steps': {'teststeps', 'steps', 'stepstoreproduce', 'procedure'},
    'test_data': {'testdata', 'data', 'inputdata'},
    'expected_result': {'expectedresult', 'expectedresults', 'expected', 'expectedoutcome'},
    'priority': {'priority'},
}

_STEP_NUMBER = re.compile(r'^\s*(?:step\s*)?\d+\s*[.):-]\s*', re.IGNORECASE)


def _norm(value) -> str:
    return re.sub(r'[^a-z0-9]', '', str(value or '').lower())


def split_steps(text) -> list:
    if isinstance(text, list):
        lines = [str(s) for s in text]
    else:
        lines = str(text or '').splitlines()
    steps = [_STEP_NUMBER.sub('', line).strip() for line in lines]
    return [s for s in steps if s]


def load_cases_from_excel(data: bytes) -> list:
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    sheet = workbook.worksheets[0]
    rows = list(sheet.iter_rows(values_only=True))
    workbook.close()

    header_index, columns = None, {}
    for index, row in enumerate(rows[:15]):
        found = {}
        for col, cell in enumerate(row):
            key = _norm(cell)
            for field, aliases in HEADER_ALIASES.items():
                if key in aliases and field not in found:
                    found[field] = col
        if 'steps' in found and ('scenario' in found or 'id' in found):
            header_index, columns = index, found
            break

    if header_index is None:
        raise ValueError('Could not find a header row with "Test Steps" and "Test Scenario" / "Test Case ID" columns.')

    def cell(row, field):
        col = columns.get(field)
        if col is None or col >= len(row):
            return ''
        value = row[col]
        return '' if value is None else str(value).strip()

    cases = []
    for row in rows[header_index + 1:]:
        if not row or all(v is None or str(v).strip() == '' for v in row):
            continue
        steps = split_steps(cell(row, 'steps'))
        if not steps:
            continue
        cases.append({
            'id': cell(row, 'id') or f'TC_{len(cases) + 1:03d}',
            'scenario': cell(row, 'scenario') or 'Untitled test case',
            'preconditions': cell(row, 'preconditions'),
            'steps': steps,
            'test_data': cell(row, 'test_data'),
            'expected_result': cell(row, 'expected_result'),
            'priority': cell(row, 'priority') or 'Medium',
        })
    if not cases:
        raise ValueError('No test cases with steps were found in the file.')
    return cases
