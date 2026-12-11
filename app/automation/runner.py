"""Runs manual-style test cases in a real browser.

For every test step the AI looks at the current page (a numbered list of the
visible buttons, links and fields) and returns concrete actions such as
click [12] / fill [5] with {{mobile}}. The runner performs them with Playwright,
takes a screenshot, and at the end asks the AI whether the expected result is met.
"""
import asyncio
import base64
import json
import os
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin

SENSITIVE_KEY = re.compile(r'card|cvv|cvc|pin|pass|otp|expiry|account|secret|token', re.IGNORECASE)
PLACEHOLDER = re.compile(r'\{\{\s*([a-zA-Z0-9_ ]+?)\s*\}\}')
ACTION_TIMEOUT_MS = 10_000
MAX_ROUNDS_PER_STEP = 4
MAX_RETRIES_PER_STEP = 1
ASK_USER_TIMEOUT_S = 300

SNAPSHOT_JS = r"""
() => {
  document.querySelectorAll('[data-tp-id]').forEach(e => e.removeAttribute('data-tp-id'));
  const selector = 'a,button,input,select,textarea,summary,[role=button],[role=link],[role=checkbox],' +
                   '[role=radio],[role=tab],[role=option],[role=menuitem],[role=combobox],[role=switch],' +
                   '[contenteditable=true],[onclick]';
  const out = [];
  let id = 0;
  for (const el of document.querySelectorAll(selector)) {
    if (el.tagName === 'INPUT' && el.type === 'hidden') continue;
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    const toggle = el.tagName === 'INPUT' && (el.type === 'checkbox' || el.type === 'radio');
    if (!toggle && ((r.width === 0 && r.height === 0) || st.visibility === 'hidden' || st.display === 'none')) continue;
    id += 1;
    el.setAttribute('data-tp-id', String(id));
    let label = '';
    if (el.id) {
      const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
      if (l) label = l.innerText;
    }
    if (!label && el.closest('label')) label = el.closest('label').innerText;
    const field = ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName);
    let section = '';
    for (let n = el.parentElement, depth = 0; n && depth < 6 && !section; n = n.parentElement, depth++) {
      const h = n.querySelector(':scope > h1, :scope > h2, :scope > h3, :scope > h4, :scope > legend, :scope > .modal-title');
      if (h && h.innerText.trim()) section = h.innerText;
    }
    out.push({
      id,
      tag: el.tagName.toLowerCase(),
      type: el.getAttribute('type') || '',
      role: el.getAttribute('role') || '',
      text: field ? '' : (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 80),
      label: (label || '').replace(/\s+/g, ' ').trim().slice(0, 60),
      placeholder: el.getAttribute('placeholder') || '',
      name: el.getAttribute('name') || '',
      aria: el.getAttribute('aria-label') || '',
      htmlid: el.id || '',
      testid: el.getAttribute('data-testid') || el.getAttribute('data-test') || el.getAttribute('data-qa') || el.getAttribute('data-cy') || '',
      section: section.replace(/\s+/g, ' ').trim().slice(0, 50),
      filled: field && el.tagName !== 'SELECT' ? (el.value || '').length > 0 : false,
      checked: el.checked === true,
      disabled: el.disabled === true,
      options: el.tagName === 'SELECT' ? Array.from(el.options).slice(0, 20).map(o => o.text.trim()) : null,
    });
    if (out.length >= 150) break;
  }
  const text = document.body ? document.body.innerText.replace(/\n{3,}/g, '\n\n').slice(0, 2500) : '';
  return { url: location.href, title: document.title, elements: out, text };
}
"""

PLAN_SYSTEM = """You are a QA automation engineer driving a real web browser with Playwright.
You get a manual test case, the step to perform now, and a snapshot of the current page:
a numbered list of the visible interactive elements ([id] tag, label, placeholder, text...)
plus the visible page text. Field values are never shown; "(filled)" means a field has a value.

Return ONLY a JSON object, no markdown:
{
  "actions": [ {"action": "...", "target": 12, "value": "...", "note": "why"} ],
  "step_complete": true,
  "status": "ok",
  "reason": ""
}

Allowed actions:
- {"action":"goto","value":"/path or full URL"}
- {"action":"click","target":ID}
- {"action":"fill","target":ID,"value":"text or {{key}}"}       (replaces the field content)
- {"action":"type","target":ID,"value":"text or {{key}}"}       (types key by key: OTP boxes, masked inputs)
- {"action":"select","target":ID,"value":"visible option text"}
- {"action":"check","target":ID} / {"action":"uncheck","target":ID}
- {"action":"press","value":"Enter"}                              (keyboard key)
- {"action":"scroll","value":"down"}
- {"action":"wait","value":"2000"}                                (milliseconds, max 10000)
- {"action":"wait_text","value":"text that should appear"}
- {"action":"assert_text","value":"text that must be visible"}
- {"action":"assert_url","value":"part of the expected URL"}
- {"action":"ask_user","value":"question for the tester","key":"otp","target":ID,"secret":true}
     use this for OTPs, captchas and any value that is not in the test data; the answer is typed into target.

Rules:
- Use ONLY ids from the current element list. Never invent ids or CSS selectors.
- When two fields look alike (e.g. two "Email Address" boxes), pick the one whose in="..." section,
  htmlid or testid matches the step (e.g. in="Login to your account" for a login step).
- Test data values are hidden from you. Use {{key}} placeholders with the available keys.
  If a needed value has no key, use ask_user (key = a short snake_case name).
- One step may need several actions. If the page will change and you need to see it before
  continuing (e.g. a popup opens), set "step_complete": false and return only the actions you can
  do now; you will get a fresh snapshot.
- If the step is only a check ("Verify ...", "Observe ..."), use assert_text / assert_url.
- If the step cannot be done on this page (element missing, step too vague to automate), return
  "status": "blocked" with a short reason. Do not guess wildly.
- Never perform destructive real-world actions beyond what the step says."""

VERIFY_SYSTEM = """You are a QA engineer deciding if a test case passed.
Compare the EXPECTED RESULT with the final page state (URL, title, visible text) and the step log.
Return ONLY JSON: {"verdict": "pass" | "fail", "reason": "one or two sentences, quote the page text you relied on"}
Fail if the expected behaviour is not clearly visible. Pass only with concrete evidence."""


@dataclass
class StepLog:
    number: int
    text: str
    status: str = 'pending'          # passed | failed | blocked | skipped
    actions: list = field(default_factory=list)
    error: str = ''
    screenshot: str = ''


@dataclass
class CaseResult:
    case: dict
    status: str = 'Not Run'          # Passed | Failed | Blocked | Stopped | Error
    steps: list = field(default_factory=list)
    reason: str = ''
    failed_step: str = ''
    duration: float = 0.0
    final_url: str = ''
    final_screenshot: str = ''
    bug_id: str = ''
    page_context: str = ''           # what the page showed when the case did not pass (for the debug chat)


class Callbacks:
    """UI hooks. Override in the page."""

    async def log(self, text: str, level: str = 'info'):  # info | ok | warn | error | ai
        print(f'[Browser Lab] {text}')

    async def screenshot(self, data_url: str):
        pass

    async def ask_user(self, question: str, secret: bool) -> str | None:
        return None

    def should_stop(self) -> bool:
        return False


class StopRun(Exception):
    pass


class SiteUnavailable(Exception):
    pass


SITE_DOWN_TEXT = re.compile(
    r'heavy load|queue full|service unavailable|bad gateway|gateway time-?out|too many requests|'
    r'temporarily unavailable|try again later|under maintenance|\b50[0234]\b|\b429\b|site can.t be reached',
    re.IGNORECASE)
SITE_RETRY_WAITS = (5, 10, 20)


class StepBlocked(Exception):
    pass


def mask(key: str, value: str) -> str:
    value = str(value or '')
    if SENSITIVE_KEY.search(key or ''):
        return '•' * max(0, len(value) - 4) + value[-4:] if len(value) > 4 else '•' * len(value)
    return value


def _extract_json(text: str) -> dict:
    text = re.sub(r'<think>.*?</think>', '', text or '', flags=re.DOTALL).strip()
    text = re.sub(r'^```(?:json)?|```$', '', text, flags=re.MULTILINE).strip()
    start, end = text.find('{'), text.rfind('}')
    if start == -1 or end == -1:
        raise ValueError('AI reply did not contain JSON')
    return json.loads(text[start:end + 1])


def _element_line(e: dict) -> str:
    parts = [f"[{e['id']}] {e['tag']}"]
    if e.get('type'):
        parts.append(f"type={e['type']}")
    if e.get('role'):
        parts.append(f"role={e['role']}")
    for key in ('label', 'text', 'placeholder', 'aria', 'name', 'htmlid', 'testid'):
        if e.get(key):
            parts.append(f'{key}="{e[key]}"')
    if e.get('section'):
        parts.append(f'in="{e["section"]}"')
    if e.get('options'):
        parts.append('options=' + ' | '.join(e['options']))
    if e.get('filled'):
        parts.append('(filled)')
    if e.get('checked'):
        parts.append('(checked)')
    if e.get('disabled'):
        parts.append('(disabled)')
    return ' '.join(parts)


def _snapshot_text(snapshot: dict) -> str:
    elements = '\n'.join(_element_line(e) for e in snapshot['elements']) or '(no interactive elements)'
    return (f"URL: {snapshot['url']}\nTitle: {snapshot['title']}\n\nINTERACTIVE ELEMENTS:\n{elements}\n\n"
            f"VISIBLE TEXT (first part):\n{snapshot['text'][:1500]}")


class CaseRunner:
    def __init__(self, page, base_url: str, test_data: dict, callbacks: Callbacks, ai_fn,
                 notes: str = '', memory=None):
        self.page = page
        self.base_url = base_url
        self.data = {k.strip(): v for k, v in test_data.items() if k and str(k).strip()}
        self.cb = callbacks
        self.ai_fn = ai_fn
        self.notes = (notes or '').strip()
        self.memory = memory          # object with get(step) / put(step, actions) / forget(step)
        self.elements = {}            # id -> element from the latest snapshot

    # ---------- helpers ----------
    async def _ai_json(self, prompt: str, system: str, max_tokens: int = 1500) -> dict:
        last_error = None
        for attempt in range(3):
            try:
                reply = await self.ai_fn(prompt, system=system, max_tokens=max_tokens)
                return _extract_json(reply)
            except Exception as exc:  # rate limit / bad JSON
                last_error = exc
                message = str(exc)
                if 'rate limit' in message.lower():
                    match = re.search(r'(\d+)\s*seconds', message)
                    wait = min(int(match.group(1)) if match else 20, 60)
                    await self.cb.log(f'AI rate limit, waiting {wait}s…', 'warn')
                    for _ in range(wait):
                        if self.cb.should_stop():
                            raise StopRun()
                        await asyncio.sleep(1)
                    continue
                if isinstance(exc, (ValueError, json.JSONDecodeError)) and attempt < 2:
                    await self.cb.log('AI reply was not valid JSON, asking again…', 'warn')
                    continue
                raise
        raise RuntimeError(f'AI unavailable: {last_error}')

    async def snapshot(self) -> dict:
        try:
            await self.page.wait_for_load_state('domcontentloaded', timeout=5000)
        except Exception:
            pass
        snapshot = await self.page.evaluate(SNAPSHOT_JS)
        self.elements = {e['id']: e for e in snapshot['elements']}
        return snapshot

    @staticmethod
    def looks_down(snapshot: dict) -> bool:
        elements = snapshot.get('elements') or []
        body = (snapshot.get('text') or '').strip()
        if not elements and not body:
            return True
        text = (snapshot.get('title') or '') + ' ' + body[:600]
        return len(elements) < 3 and bool(SITE_DOWN_TEXT.search(text))

    async def ensure_site_up(self) -> dict:
        """Returns a snapshot of a working page, or raises SiteUnavailable after retries."""
        snapshot = await self.snapshot()
        for wait in SITE_RETRY_WAITS:
            if not self.looks_down(snapshot):
                return snapshot
            headline = (snapshot.get('text') or snapshot.get('title') or 'empty page').strip().splitlines()[0][:100]
            await self.cb.log(f'   ⚠ Site not responding ("{headline}") — waiting {wait}s and reloading…', 'warn')
            await self.take_screenshot()
            for _ in range(wait):
                if self.cb.should_stop():
                    raise StopRun()
                await asyncio.sleep(1)
            try:
                await self.page.reload(wait_until='domcontentloaded', timeout=30_000)
            except Exception:
                pass
            snapshot = await self.snapshot()
        if self.looks_down(snapshot):
            headline = (snapshot.get('text') or snapshot.get('title') or 'empty page').strip().splitlines()[0][:120]
            raise SiteUnavailable(f'Site unavailable: "{headline}"')
        return snapshot

    async def take_screenshot(self) -> str:
        try:
            png = await self.page.screenshot(type='jpeg', quality=60, full_page=False)
            data_url = 'data:image/jpeg;base64,' + base64.b64encode(png).decode()
            await self.cb.screenshot(data_url)
            return data_url
        except Exception:
            return ''

    async def resolve(self, value: str) -> str:
        value = '' if value is None else str(value)
        for key in PLACEHOLDER.findall(value):
            clean = key.strip().replace(' ', '_')
            if clean not in self.data or self.data[clean] in ('', None):
                answer = await self.cb.ask_user(f'Value needed for "{clean}"', bool(SENSITIVE_KEY.search(clean)))
                if answer is None:
                    raise StepBlocked(f'No value given for "{clean}"')
                self.data[clean] = answer
            value = value.replace('{{' + key + '}}', str(self.data[clean]))
        return value

    def describe(self, action: dict) -> str:
        name = action.get('action', '?')
        target = f" [{action['target']}]" if action.get('target') not in (None, '') else ''
        raw = str(action.get('value', '') or '')
        keys = PLACEHOLDER.findall(raw)
        shown = raw
        for key in keys:
            clean = key.strip().replace(' ', '_')
            shown = shown.replace('{{' + key + '}}', mask(clean, self.data.get(clean, '')) or '{' + clean + '}')
        if name == 'ask_user':
            shown = raw
        value = f' "{shown}"' if shown else ''
        note = f" — {action['note']}" if action.get('note') else ''
        return f'{name}{target}{value}{note}'

    def locator(self, target):
        try:
            target_id = int(str(target).strip('[] '))
        except (TypeError, ValueError):
            raise StepBlocked(f'AI gave an invalid element id: {target!r}')
        return self.page.locator(f'[data-tp-id="{target_id}"]').first

    # ---------- actions ----------
    @staticmethod
    def _descriptor(element):
        if not element:
            return None
        return {k: element.get(k, '') for k in ('tag', 'type', 'role', 'label', 'text', 'placeholder', 'name', 'aria',
                                                 'htmlid', 'testid', 'section')}

    def _find(self, descriptor: dict):
        wanted = {k: v for k, v in descriptor.items() if v}
        for element in self.elements.values():
            if all(element.get(k, '') == v for k, v in wanted.items()):
                return element['id']
        return None

    def _remembered(self, action: dict) -> dict:
        entry = {k: action[k] for k in ('action', 'value', 'key', 'secret', 'note') if k in action}
        if action.get('target') not in (None, ''):
            try:
                entry['element'] = self._descriptor(self.elements.get(int(str(action['target']).strip('[] '))))
            except ValueError:
                entry['element'] = None
        return entry

    async def replay(self, remembered: list, log: StepLog) -> bool:
        """Re-run actions saved from an earlier successful run. False = page changed, use AI."""
        try:
            for saved in remembered:
                if self.cb.should_stop():
                    raise StopRun()
                action = {k: v for k, v in saved.items() if k != 'element'}
                if 'element' in saved:
                    if not saved['element']:
                        return False
                    await self.ensure_site_up()
                    target = self._find(saved['element'])
                    if target is None:
                        return False
                    action['target'] = target
                description = self.describe(action)
                await self.cb.log(f'   ↺ {description}', 'memory')
                await self.perform(action)
                log.actions.append(description + '  (from memory)')
            return True
        except (StopRun, StepBlocked, SiteUnavailable):
            raise
        except Exception as exc:
            await self.cb.log(f'   ⚠ remembered steps did not work ({str(exc).splitlines()[0][:120]}), asking AI', 'warn')
            return False

    async def perform(self, action: dict):
        name = (action.get('action') or '').lower()
        target = action.get('target')
        value = action.get('value')

        if name == 'goto':
            url = urljoin(self.base_url, await self.resolve(value or '/'))
            await self.page.goto(url, wait_until='domcontentloaded', timeout=30_000)
        elif name == 'click':
            await self.locator(target).click(timeout=ACTION_TIMEOUT_MS)
        elif name == 'fill':
            await self.locator(target).fill(await self.resolve(value), timeout=ACTION_TIMEOUT_MS)
        elif name == 'type':
            element = self.locator(target)
            await element.click(timeout=ACTION_TIMEOUT_MS)
            await element.press_sequentially(await self.resolve(value), delay=60, timeout=ACTION_TIMEOUT_MS)
        elif name == 'select':
            element = self.locator(target)
            option = await self.resolve(value)
            try:
                await element.select_option(label=option, timeout=ACTION_TIMEOUT_MS)
            except Exception:
                await element.select_option(value=option, timeout=ACTION_TIMEOUT_MS)
        elif name == 'check':
            await self.locator(target).check(timeout=ACTION_TIMEOUT_MS)
        elif name == 'uncheck':
            await self.locator(target).uncheck(timeout=ACTION_TIMEOUT_MS)
        elif name == 'press':
            await self.page.keyboard.press(str(value or 'Enter'))
        elif name == 'scroll':
            await self.page.mouse.wheel(0, -700 if str(value).lower() == 'up' else 700)
        elif name == 'wait':
            try:
                ms = min(int(float(value or 1000)), 10_000)
            except ValueError:
                ms = 1000
            await self.page.wait_for_timeout(ms)
        elif name == 'wait_text':
            await self.page.get_by_text(await self.resolve(value)).first.wait_for(state='visible', timeout=15_000)
        elif name == 'assert_text':
            text = await self.resolve(value)
            try:
                await self.page.get_by_text(text).first.wait_for(state='visible', timeout=ACTION_TIMEOUT_MS)
            except Exception:
                raise AssertionError(f'Expected text not visible: "{text}"')
        elif name == 'assert_url':
            expected = await self.resolve(value)
            deadline = time.monotonic() + ACTION_TIMEOUT_MS / 1000
            while expected not in self.page.url:
                if time.monotonic() > deadline:
                    raise AssertionError(f'URL "{self.page.url}" does not contain "{expected}"')
                await asyncio.sleep(0.3)
        elif name == 'ask_user':
            key = str(action.get('key') or 'value').strip().replace(' ', '_')
            secret = bool(action.get('secret')) or bool(SENSITIVE_KEY.search(key))
            if not self.data.get(key):
                answer = await self.cb.ask_user(str(value or f'Enter {key}'), secret)
                if answer is None:
                    raise StepBlocked(f'Tester did not provide "{key}"')
                self.data[key] = answer
            if target not in (None, ''):
                element = self.locator(target)
                await element.click(timeout=ACTION_TIMEOUT_MS)
                await element.press_sequentially(str(self.data[key]), delay=60, timeout=ACTION_TIMEOUT_MS)
        else:
            raise StepBlocked(f'Unknown action "{name}"')

        try:
            await self.page.wait_for_load_state('domcontentloaded', timeout=5000)
        except Exception:
            pass
        await self.page.wait_for_timeout(250)

    # ---------- one test step ----------
    async def run_step(self, case: dict, number: int, step_text: str, all_steps: list) -> StepLog:
        log = StepLog(number=number, text=step_text)
        error_note = ''
        done_this_step = []
        learned = []
        retries = 0
        rounds = 0

        remembered = self.memory.get(step_text) if self.memory else None
        if remembered is not None:
            if await self.replay(remembered, log):
                log.status = 'passed'
                log.screenshot = await self.take_screenshot()
                return log
            log.actions.clear()

        while rounds < MAX_ROUNDS_PER_STEP:
            if self.cb.should_stop():
                raise StopRun()
            rounds += 1
            snapshot = await self.ensure_site_up()
            prompt = (
                f"TEST CASE {case['id']}: {case['scenario']}\n"
                f"Preconditions: {case.get('preconditions') or '-'}\n"
                f"All steps:\n" + '\n'.join(f'{i}. {s}' for i, s in enumerate(all_steps, start=1)) + '\n'
                f"Expected result: {case.get('expected_result') or '-'}\n"
                f"Test data column: {case.get('test_data') or '-'}\n"
                f"Available test data keys (values hidden): {', '.join(sorted(self.data)) or 'none'}\n"
                + (f"\nTESTER'S STEPS & SPECIFICATIONS FOR THIS PROJECT (follow them):\n{self.notes[:3000]}\n" if self.notes else '')
                + f"\nSTEP TO PERFORM NOW: {number}. {step_text}\n"
                + (f"Already done for this step: {'; '.join(done_this_step)}\n" if done_this_step else '')
                + (f"PREVIOUS ATTEMPT FAILED: {error_note}\nChoose a different element or approach.\n" if error_note else '')
                + '\nCURRENT PAGE:\n' + _snapshot_text(snapshot)
            )
            plan = await self._ai_json(prompt, PLAN_SYSTEM)

            if str(plan.get('status', 'ok')).lower() == 'blocked':
                log.status = 'blocked'
                log.error = plan.get('reason') or 'AI could not automate this step'
                log.screenshot = await self.take_screenshot()
                return log

            actions = [a for a in plan.get('actions') or [] if isinstance(a, dict)]
            try:
                for action in actions:
                    if self.cb.should_stop():
                        raise StopRun()
                    description = self.describe(action)
                    await self.cb.log(f'   → {description}', 'ai')
                    entry = self._remembered(action)
                    await self.perform(action)
                    learned.append(entry)
                    log.actions.append(description)
                    done_this_step.append(description)
            except (StopRun, StepBlocked):
                raise
            except AssertionError as exc:
                log.status = 'failed'
                log.error = str(exc)
                log.screenshot = await self.take_screenshot()
                return log
            except Exception as exc:
                message = str(exc).splitlines()[0][:300]
                if retries < MAX_RETRIES_PER_STEP:
                    retries += 1
                    error_note = message
                    await self.cb.log(f'   ⚠ {message} — retrying with a fresh look at the page', 'warn')
                    continue
                log.status = 'failed'
                log.error = message
                log.screenshot = await self.take_screenshot()
                return log

            if plan.get('step_complete', True) is not False:
                break
            error_note = ''

        log.status = 'passed'
        log.screenshot = await self.take_screenshot()
        if self.memory and all(e.get('element', True) for e in learned):
            self.memory.put(step_text, learned)
        return log

    # ---------- whole test case ----------
    async def run_case(self, case: dict, start_fresh: bool) -> CaseResult:
        result = CaseResult(case=case)
        started = time.monotonic()
        current_step = ''
        steps = list(case['steps'])
        if case.get('preconditions'):
            steps = [f"Precondition (make sure this is true; do nothing if it already is): {case['preconditions']}"] + steps

        try:
            if start_fresh or self.page.url in ('', 'about:blank'):
                await self.cb.log(f'Opening {self.base_url}')
                await self.page.goto(self.base_url, wait_until='domcontentloaded', timeout=30_000)

            for number, step_text in enumerate(steps, start=1):
                current_step = f'{number}. {step_text}'
                await self.cb.log(f'Step {number}: {step_text}')
                try:
                    log = await self.run_step(case, number, step_text, steps)
                except StepBlocked as exc:
                    log = StepLog(number=number, text=step_text, status='blocked', error=str(exc),
                                  screenshot=await self.take_screenshot())
                result.steps.append(log)

                if log.status == 'passed':
                    await self.cb.log(f'   ✓ Step {number} done', 'ok')
                    continue
                result.failed_step = f'{number}. {step_text}'
                result.reason = log.error
                result.status = 'Blocked' if log.status == 'blocked' else 'Failed'
                await self.cb.log(f'   ✗ Step {number} {log.status}: {log.error}', 'error' if log.status == 'failed' else 'warn')
                for later, later_text in enumerate(steps[number:], start=number + 1):
                    result.steps.append(StepLog(number=later, text=later_text, status='skipped'))
                break
            else:
                await self.cb.log('Checking the expected result…')
                snapshot = await self.ensure_site_up()
                verdict = await self._ai_json(
                    f"TEST CASE {case['id']}: {case['scenario']}\n"
                    f"EXPECTED RESULT: {case.get('expected_result') or '(none given: pass if all steps succeeded)'}\n"
                    + (f"TESTER'S SPECIFICATIONS:\n{self.notes[:1500]}\n" if self.notes else '')
                    + "\n"
                    f"STEP LOG:\n" + '\n'.join(f'{s.number}. {s.text} -> {s.status}' for s in result.steps) +
                    f"\n\nFINAL PAGE:\nURL: {snapshot['url']}\nTitle: {snapshot['title']}\n"
                    f"VISIBLE TEXT:\n{snapshot['text'][:2500]}",
                    VERIFY_SYSTEM, max_tokens=600,
                )
                passed = str(verdict.get('verdict', '')).lower() == 'pass'
                result.status = 'Passed' if passed else 'Failed'
                result.reason = verdict.get('reason', '')
                if not passed:
                    result.failed_step = 'Expected result'
                await self.cb.log(f"{'✓ PASSED' if passed else '✗ FAILED'}: {result.reason}", 'ok' if passed else 'error')
        except SiteUnavailable as exc:
            result.status = 'Error'
            result.reason = f'{exc}. The site was down or overloaded, so this is not a product bug. Re-run later.'
            result.failed_step = current_step
            await self.cb.log(f'⛔ {exc} — skipping this test case', 'error')
        except StopRun:
            result.status = 'Stopped'
            result.reason = 'Run stopped by the tester'
            result.failed_step = current_step
        except Exception as exc:
            result.status = 'Error'
            result.reason = str(exc).splitlines()[0][:300]
            result.failed_step = current_step
            await self.cb.log(f'Error: {result.reason}', 'error')

        result.duration = round(time.monotonic() - started, 1)
        try:
            result.final_url = self.page.url
        except Exception:
            pass
        if result.status != 'Passed':
            try:
                result.page_context = _snapshot_text(await self.snapshot())[:4000]
            except Exception:
                result.page_context = '(page could not be read)'
        result.final_screenshot = await self.take_screenshot()
        return result


async def launch_browser(playwright, headed: bool, slow_mo: int):
    options = {'headless': not headed, 'slow_mo': slow_mo}
    chrome_path = os.getenv('TESTPILOT_CHROME_PATH')
    if chrome_path:
        options['executable_path'] = chrome_path
        options['args'] = ['--no-sandbox']
    return await playwright.chromium.launch(**options)
