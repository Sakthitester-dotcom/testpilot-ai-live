"""Visual comparison engine for TestPilot AI screenshot testing."""
import base64
import io
from collections import deque
from dataclasses import dataclass, field

from PIL import Image, ImageChops, ImageDraw

PIXEL_THRESHOLD = 30
CELL_SIZE = 12
MAX_REGIONS = 25
DISPLAY_WIDTH = 900


@dataclass
class ComparisonResult:
    expected_name: str
    actual_name: str
    expected_size: tuple
    actual_size: tuple
    mismatch_percent: float
    changed_pixels: int
    total_pixels: int
    regions: list = field(default_factory=list)
    size_mismatch: bool = False
    passed: bool = True
    expected_preview: str = ''
    actual_preview: str = ''
    diff_preview: str = ''
    error: str = ''


def _load(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    if image.mode in ('RGBA', 'LA', 'P'):
        image = image.convert('RGBA')
        background = Image.new('RGBA', image.size, (255, 255, 255, 255))
        image = Image.alpha_composite(background, image)
    return image.convert('RGB')


def _to_data_url(image: Image.Image) -> str:
    if image.width > DISPLAY_WIDTH:
        ratio = DISPLAY_WIDTH / image.width
        image = image.resize((DISPLAY_WIDTH, max(1, int(image.height * ratio))), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format='JPEG', quality=82)
    return 'data:image/jpeg;base64,' + base64.b64encode(buffer.getvalue()).decode()


def _find_regions(mask: Image.Image) -> list:
    width, height = mask.size
    cols = (width + CELL_SIZE - 1) // CELL_SIZE
    rows = (height + CELL_SIZE - 1) // CELL_SIZE
    grid = mask.resize((cols, rows), Image.BOX)
    cells = grid.load()
    seen = [[False] * cols for _ in range(rows)]
    regions = []
    for row in range(rows):
        for col in range(cols):
            if seen[row][col] or cells[col, row] == 0:
                continue
            queue = deque([(col, row)])
            seen[row][col] = True
            min_c = max_c = col
            min_r = max_r = row
            while queue:
                c, r = queue.popleft()
                min_c, max_c = min(min_c, c), max(max_c, c)
                min_r, max_r = min(min_r, r), max(max_r, r)
                for dc in (-1, 0, 1):
                    for dr in (-1, 0, 1):
                        nc, nr = c + dc, r + dr
                        if 0 <= nc < cols and 0 <= nr < rows and not seen[nr][nc] and cells[nc, nr] > 0:
                            seen[nr][nc] = True
                            queue.append((nc, nr))
            regions.append((
                min_c * CELL_SIZE,
                min_r * CELL_SIZE,
                min(width, (max_c + 1) * CELL_SIZE),
                min(height, (max_r + 1) * CELL_SIZE),
            ))
    regions.sort(key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)
    return regions[:MAX_REGIONS]


def compare_images(expected: dict, actual: dict, tolerance_percent: float = 0.1) -> ComparisonResult:
    try:
        exp_img = _load(expected['content'])
        act_img = _load(actual['content'])
    except Exception as exc:
        return ComparisonResult(
            expected_name=expected['name'], actual_name=actual['name'],
            expected_size=(0, 0), actual_size=(0, 0),
            mismatch_percent=100.0, changed_pixels=0, total_pixels=0,
            passed=False, error=f'Could not read image: {exc}',
        )

    size_mismatch = exp_img.size != act_img.size
    compare_act = act_img.resize(exp_img.size, Image.LANCZOS) if size_mismatch else act_img

    diff = ImageChops.difference(exp_img, compare_act).convert('L')
    mask = diff.point(lambda value: 255 if value > PIXEL_THRESHOLD else 0)

    total = exp_img.width * exp_img.height
    changed = mask.histogram()[255]
    mismatch = round(changed * 100 / total, 3) if total else 0.0
    regions = _find_regions(mask) if changed else []

    overlay = compare_act.copy()
    red = Image.new('RGB', overlay.size, (220, 20, 60))
    overlay = Image.composite(Image.blend(overlay, red, 0.55), overlay, mask)
    draw = ImageDraw.Draw(overlay)
    line = max(2, exp_img.width // 400)
    for number, (x1, y1, x2, y2) in enumerate(regions, start=1):
        draw.rectangle((x1, y1, x2 - 1, y2 - 1), outline=(255, 0, 0), width=line)
        draw.rectangle((x1, max(0, y1 - 18), x1 + 26, max(18, y1)), fill=(255, 0, 0))
        draw.text((x1 + 5, max(0, y1 - 16)), str(number), fill=(255, 255, 255))

    passed = (not size_mismatch) and mismatch <= tolerance_percent

    return ComparisonResult(
        expected_name=expected['name'],
        actual_name=actual['name'],
        expected_size=exp_img.size,
        actual_size=act_img.size,
        mismatch_percent=mismatch,
        changed_pixels=changed,
        total_pixels=total,
        regions=regions,
        size_mismatch=size_mismatch,
        passed=passed,
        expected_preview=_to_data_url(exp_img),
        actual_preview=_to_data_url(act_img),
        diff_preview=_to_data_url(overlay),
    )


def severity_for(result: ComparisonResult) -> tuple:
    if result.error:
        return 'High', 'P2'
    if result.mismatch_percent >= 25:
        return 'Critical', 'P1'
    if result.mismatch_percent >= 10 or result.size_mismatch:
        return 'High', 'P2'
    if result.mismatch_percent >= 2:
        return 'Medium', 'P3'
    return 'Low', 'P4'


def _area_name(region, size) -> str:
    x1, y1, x2, y2 = region
    width, height = size
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    vertical = 'top' if cy < height / 3 else 'bottom' if cy > 2 * height / 3 else 'middle'
    horizontal = 'left' if cx < width / 3 else 'right' if cx > 2 * width / 3 else 'center'
    return 'center' if (vertical, horizontal) == ('middle', 'center') else f'{vertical}-{horizontal}'


def build_bug_report(result: ComparisonResult, bug_id: str, reporter: str, reported_on: str) -> dict:
    severity, priority = severity_for(result)
    page = result.expected_name.rsplit('.', 1)[0].replace('_', ' ').replace('-', ' ').strip() or 'screen'

    if result.error:
        title = f'Screenshot could not be compared: {result.actual_name}'
        actual_text = result.error
    elif result.size_mismatch:
        title = f'Layout size mismatch on "{page}" screen'
        actual_text = (
            f'Actual screenshot is {result.actual_size[0]}x{result.actual_size[1]} px, '
            f'expected {result.expected_size[0]}x{result.expected_size[1]} px. '
            f'{result.mismatch_percent}% of the screen differs after scaling.'
        )
    else:
        areas = sorted({_area_name(r, result.expected_size) for r in result.regions[:5]})
        title = f'Visual mismatch on "{page}" screen ({", ".join(areas) or "multiple areas"})'
        actual_text = (
            f'{result.mismatch_percent}% of pixels differ from the reference. '
            f'{len(result.regions)} changed region(s) detected.'
        )

    region_lines = [
        f'Region {i}: x={x1}-{x2}, y={y1}-{y2} ({_area_name((x1, y1, x2, y2), result.expected_size)})'
        for i, (x1, y1, x2, y2) in enumerate(result.regions[:10], start=1)
    ]

    return {
        'id': bug_id,
        'title': title,
        'module': 'Screenshot Testing',
        'severity': severity,
        'priority': priority,
        'status': 'Open',
        'type': 'UI / Visual',
        'description': (
            f'The actual screenshot "{result.actual_name}" does not match the reference '
            f'screenshot "{result.expected_name}".'
        ),
        'steps': [
            f'Open the "{page}" screen in the application.',
            'Capture a screenshot at the same resolution as the reference.',
            f'Compare it with the reference screenshot "{result.expected_name}".',
        ],
        'expected': f'The screen matches the reference screenshot "{result.expected_name}".',
        'actual': actual_text,
        'regions': region_lines,
        'mismatch_percent': result.mismatch_percent,
        'attachments': [result.expected_name, result.actual_name, 'difference image'],
        'reported_by': reporter,
        'reported_on': reported_on,
    }


def bug_report_text(bug: dict) -> str:
    lines = [
        f'Bug ID: {bug["id"]}',
        f'Title: {bug["title"]}',
        f'Project: {bug.get("project") or "-"}',
        f'Module: {bug["module"]}',
        f'Type: {bug["type"]}',
        f'Severity: {bug["severity"]}',
        f'Priority: {bug["priority"]}',
        f'Status: {bug["status"]}',
        f'Reported by: {bug["reported_by"]}',
        f'Reported on: {bug["reported_on"]}',
        '',
        'Description:',
        bug['description'],
        '',
        'Steps to Reproduce:',
        *[f'{i}. {step}' for i, step in enumerate(bug['steps'], start=1)],
        '',
        'Expected Result:',
        bug['expected'],
        '',
        'Actual Result:',
        bug['actual'],
    ]
    if bug.get('changes'):
        lines += ['', 'What Changed (AI):', *[f'- {c}' for c in bug['changes']]]
    if bug['regions']:
        lines += ['', 'Changed Regions:', *bug['regions']]
    lines += ['', 'Attachments:', *[f'- {a}' for a in bug['attachments']]]
    return '\n'.join(lines)
