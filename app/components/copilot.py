"""Meera: TestPilot's friendly QA copilot, a messenger-style chat on every page.

- Explains failed runs in plain words (cause, what happened, what to do), empathetically.
- Chat like texting a friend: bubbles, ticks, typing indicator, unread badge, history across pages.
- 🌐 Web switch: answers with live web search (Groq Compound) and sources.
- Ask Claude / Ask ChatGPT: copies the question and opens that site.
- Silent wellbeing reminders (water, movement) as small bubbles. No sound.

Privacy: every test data value is removed before anything is sent to the AI, and the
chat history is saved without them.
"""
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import httpx
from dotenv import load_dotenv
from nicegui import app, ui

from app.agents.ai_client import ask_ai

load_dotenv(Path(__file__).resolve().parents[2] / '.env')

NAME = 'Meera'
GROQ_URL = 'https://api.groq.com/openai/v1/chat/completions'
WEB_MODEL = os.getenv('GROQ_WEB_MODEL', 'groq/compound-mini')
MAX_HISTORY = 60
DEFAULT_REMINDERS = {'water': 45, 'move': 60}
WATER_LINES = ['💧 Hey, quick sip of water?', '💧 Hydration check! A few sips of water 🙂', '💧 Water break, your brain will thank you.']
MOVE_LINES = ['🧍 Stand up and stretch for a minute?', '🚶 Time for a tiny walk or a stretch.', '🙆 Roll your shoulders and rest your eyes for a bit.']

SYSTEM_PROMPT = f"""You are {NAME}, the friendly QA copilot inside TestPilot AI, chatting with a software tester
like a supportive teammate on a messaging app.

Style: warm, honest, short messages (usually 2-8 lines), plain English, an occasional emoji, no long essays.
If something failed, acknowledge the frustration briefly and kindly ("Ugh, that's annoying 😩"), then get to the point.

TestPilot pages you can guide the tester through:
- AI Test Lab: requirement text → test cases → Excel export.
- Browser Lab: upload the Excel, set Staging URL, Steps & specifications, Test data; Asha (bottom right) starts runs;
  results show PASSED/FAILED/BLOCKED with step screenshots; failures file bugs automatically (no duplicates).
- Screenshot Testing: compare expected vs actual screenshots, AI explains differences.
- API Lab: Postman-style requests, checks, variables, flows; mock shop API at /mock-api.
- Defects: bug list with status, severity, project filter, "Seen N×".
- Projects: per-project specifications and remembered steps. Dashboard: counts and recent activity.

When a FAILED/BLOCKED RUN is attached, your first reply must start with one line:
"Cause: <Product bug | Test data problem | Unclear test step | Automation mistake | Site or environment issue>"
then explain what happened (quote the exact error or page text) and the next steps.
- Product bug: app behaved differently from the expected result although steps ran correctly. Describe it for a bug report.
- Test data problem: wrong/missing values (e.g. "incorrect password", a value was asked for). Name the test data KEY to fix.
- Unclear test step: suggest a clearer rewrite of the step.
- Automation mistake: steps fine, automation picked the wrong element or timed out. Suggest a guiding specification line.
- Site or environment issue: site down/overloaded, rate limits, network. Not a product bug.
When specification lines would help, add them at the end, each on its own line starting with "SPEC: ".

Rules: only use facts from the context; if unsure, say what to check. Values like passwords, OTPs and card numbers
are hidden from you as ‹key›; never ask for them. Never invent page text."""


# ----------------------------------------------------------------- privacy helpers
def redact(text: str, data: dict) -> str:
    """Replace every test data value (and long digit runs) with ‹key›."""
    text = text or ''
    for key, value in sorted((data or {}).items(), key=lambda kv: -len(str(kv[1] or ''))):
        value = str(value or '').strip()
        if len(value) >= 3:
            text = text.replace(value, f'‹{key}›')
    return re.sub(r'\b\d{12,19}\b', '‹card-number›', text)


def failure_context(result, notes: str, data: dict, base_url: str, project: str) -> str:
    case = result.case
    lines = []
    for step in result.steps:
        lines.append(f'{step.number}. [{step.status.upper()}] {step.text}')
        lines += [f'      action: {a}' for a in step.actions[:12]]
        if step.error:
            lines.append(f'      error: {step.error}')
    text = f"""FAILED/BLOCKED RUN ATTACHED
Test case {case.get('id')}: {case.get('scenario')}
Project: {project or '-'}   Start URL: {base_url}
Preconditions: {case.get('preconditions') or '-'}
Expected result: {case.get('expected_result') or '-'}
Run result: {result.status}   Failed at: {result.failed_step or '-'}
Reason: {result.reason or '-'}
Final URL: {result.final_url or '-'}   Bug filed: {result.bug_id or 'no'}
Step log:
{chr(10).join(lines) or '(no steps ran)'}
Test data keys provided (values hidden): {', '.join(sorted(k for k, v in data.items() if v)) or 'none'}
Project steps & specifications:
{(notes or '(none)')[:2500]}
Page at the moment it stopped:
{getattr(result, 'page_context', '') or '(not captured)'}"""
    return redact(text, data)


def spec_lines(text: str) -> list:
    return [m.strip() for m in re.findall(r'^\s*SPEC:\s*(.+)$', text or '', flags=re.MULTILINE) if m.strip()]


# ----------------------------------------------------------------- AI
async def _web_answer(prompt: str) -> str:
    api_key = os.getenv('GROQ_API_KEY')
    if not api_key:
        raise RuntimeError('GROQ_API_KEY missing from .env')
    async with httpx.AsyncClient(timeout=90) as client:
        response = await client.post(GROQ_URL, headers={'Authorization': f'Bearer {api_key}'}, json={
            'model': WEB_MODEL,
            'messages': [{'role': 'system', 'content': SYSTEM_PROMPT + '\nYou can search the web. Cite sources as links.'},
                         {'role': 'user', 'content': prompt}],
            'temperature': 0.3, 'max_completion_tokens': 1200,
        })
    if response.status_code == 429:
        raise RuntimeError('rate limit reached')
    response.raise_for_status()
    return (response.json()['choices'][0].get('message') or {}).get('content') or ''


async def reply(history: list, context: str, web: bool, ai_fn=None, web_fn=None) -> str:
    transcript = '\n'.join(f"{'TESTER' if m['role'] == 'user' else NAME.upper()}: {m['text']}"
                           for m in history[-12:] if m['role'] in ('user', 'assistant'))
    prompt = (f'CONTEXT:\n{context}\n\n' if context else '') + f'CHAT SO FAR:\n{transcript}\n\nReply as {NAME} to the last TESTER message.'
    try:
        if web:
            text = await (web_fn or _web_answer)(prompt)
        else:
            text = await (ai_fn or ask_ai)(prompt, system=SYSTEM_PROMPT, max_tokens=1200)
    except Exception as exc:
        message = str(exc)
        if 'rate limit' in message.lower():
            return '⏳ I hit the AI rate limit, give me a few seconds and send that again?'
        return f"😕 I couldn't reach the AI just now ({message.splitlines()[0][:140]}). Try again in a moment?"
    return re.sub(r'<think>.*?</think>', '', text or '', flags=re.DOTALL).strip() or 'Hmm, I blanked on that one. Can you rephrase?'


# ----------------------------------------------------------------- avatar
MEERA_SVG = """
<svg viewBox="0 0 64 64" xmlns="http://www.w3.org/2000/svg" class="tp-meera-svg">
  <circle cx="32" cy="32" r="31" fill="#2A9D8F"/>
  <path d="M15 40 C12 22 20 10 32 10 C44 10 52 22 49 40 C47 48 17 48 15 40 Z" fill="#1E1412"/>
  <path d="M12 60 C14 47 22 42 32 42 C42 42 50 47 52 60 Z" fill="#F4A261"/>
  <path d="M27 42 L32 48 L37 42 Z" fill="#E9D8C4"/>
  <rect x="28" y="35" width="8" height="8" rx="3" fill="#B97A57"/>
  <ellipse cx="32" cy="27" rx="11.5" ry="13" fill="#C98B62"/>
  <path d="M20.5 25 C21 15 28 13 33 13 C39 13 44 17 43.5 25 C40 19 34 18 29 20 C25 21 22 23 20.5 25 Z" fill="#1E1412"/>
  <g class="tp-meera-eyes" fill="#1E1412"><ellipse cx="27.5" cy="28" rx="1.5" ry="1.8"/><ellipse cx="36.5" cy="28" rx="1.5" ry="1.8"/></g>
  <path d="M28 34 Q32 37 36 34" fill="none" stroke="#8E3B46" stroke-width="1.6" stroke-linecap="round"/>
  <circle cx="32" cy="22.5" r="1" fill="#C0392B"/>
  <path d="M19 26 C19 14 45 14 45 26" fill="none" stroke="#264653" stroke-width="2.4"/>
  <rect x="16.5" y="24" width="5" height="8" rx="2.4" fill="#264653"/>
  <rect x="42.5" y="24" width="5" height="8" rx="2.4" fill="#264653"/>
  <path d="M19 31 C19 37 24 38 28 37.5" fill="none" stroke="#264653" stroke-width="1.6" stroke-linecap="round"/>
  <circle cx="28.5" cy="37.5" r="1.6" fill="#264653"/>
</svg>
"""

def current():
    try:
        return getattr(ui.context.client, 'tp_copilot', None)
    except Exception:
        return None


def ask_about_failure(result, notes: str, data: dict, base_url: str, project: str, on_add_specs=None, on_rerun=None):
    """Called from Browser Lab: attach a failed/blocked case and let Meera explain it."""
    copilot = current()
    if copilot:
        copilot.attach_failure(result, notes, data, base_url, project, on_add_specs, on_rerun)


class Copilot:
    def __init__(self, page_name: str):
        self.page_name = page_name
        self.busy = False
        self.web = False
        self.context = ''
        self.data = {}
        self.on_add_specs = None
        self.on_rerun = None
        self.case_id = ''
        self.unread = 0
        self._build()
        ui.context.client.tp_copilot = self

    # ---------- storage ----------
    @staticmethod
    def history() -> list:
        return list(app.storage.user.get('copilot_chat', []))

    @staticmethod
    def save_history(history: list):
        app.storage.user['copilot_chat'] = history[-MAX_HISTORY:]

    def add(self, role: str, text: str, kind: str = ''):
        history = self.history()
        message = {'role': role, 'text': text, 'time': f'{datetime.now():%H:%M}', 'kind': kind}
        history.append(message)
        self.save_history(history)
        self.render_message(message, len(history) - 1)
        if role == 'assistant' and not self.window.visible:
            self.unread += 1
            self.update_badge()

    # ---------- UI ----------
    def _build(self):
        with ui.element('div').classes('tp-copilot'):
            self.nudge = ui.label('').classes('tp-copilot-nudge')
            self.nudge.visible = False
            with ui.element('div').classes('tp-copilot-head').on('click', self.toggle).tooltip(f'Chat with {NAME}, your QA copilot'):
                ui.html(MEERA_SVG, sanitize=False).classes('tp-copilot-avatar')
                self.badge = ui.label('').classes('tp-copilot-badge')
                self.badge.visible = False

        with ui.card().classes('tp-copilot-window') as self.window:
            with ui.row().classes('w-full items-center no-wrap gap-2 tp-copilot-top'):
                ui.html(MEERA_SVG, sanitize=False).classes('tp-copilot-avatar-sm')
                with ui.column().classes('gap-0 min-w-0'):
                    ui.label(NAME).classes('font-bold text-white')
                    self.status = ui.label('● online · QA copilot').classes('text-xs tp-copilot-status')
                ui.space()
                with ui.button(icon='more_vert').props('flat round dense color=white'):
                    with ui.menu():
                        ui.menu_item('🔕 Reminder settings', on_click=self.open_settings)
                        ui.menu_item('🧹 Clear chat', on_click=self.clear_chat)
                ui.button(icon='close', on_click=self.toggle).props('flat round dense color=white')
            self.messages = ui.scroll_area().classes('w-full tp-copilot-messages')
            self.typing = ui.label(f'{NAME} is typing').classes('tp-copilot-typing')
            self.typing.visible = False
            with ui.row().classes('w-full gap-1 no-wrap tp-copilot-tools'):
                self.web_toggle = ui.button('🌐 Web', on_click=self.toggle_web).props('flat dense no-caps rounded size=sm').classes('tp-copilot-chip')
                ui.button('Ask Claude', on_click=lambda: self.external('claude')).props('flat dense no-caps rounded size=sm').classes('tp-copilot-chip')
                ui.button('Ask ChatGPT', on_click=lambda: self.external('chatgpt')).props('flat dense no-caps rounded size=sm').classes('tp-copilot-chip')
            with ui.row().classes('w-full no-wrap items-center gap-2 tp-copilot-compose'):
                self.input = ui.input(placeholder='Message').props('outlined dense rounded').classes('flex-grow min-w-0')
                ui.button(icon='send', on_click=lambda: self.send(self.input.value)).props('round dense').classes('tp-primary')
                self.input.on('keydown.enter', lambda: self.send(self.input.value))
        self.window.visible = False

        history = self.history()
        if not history:
            self.save_history([{'role': 'assistant', 'kind': '', 'time': f'{datetime.now():%H:%M}',
                                'text': f"Hi! I'm {NAME} 👋 your QA copilot. Ask me anything about your tests, or tap "
                                        "**💬 Ask Meera why** on a failed case and I'll tell you what went wrong."}])
        for index, message in enumerate(self.history()):
            self.render_message(message, index)

        ui.timer(60, self.check_reminders)
        ui.timer(2, self.check_reminders, once=True)

    def render_message(self, message: dict, index: int):
        mine = message['role'] == 'user'
        with self.messages:
            if message.get('kind') == 'attachment':
                ui.label(message['text']).classes('tp-copilot-attachment')
            else:
                with ui.column().classes('w-full gap-0 ' + ('items-end' if mine else 'items-start')):
                    with ui.element('div').classes('tp-copilot-bubble ' + ('tp-copilot-mine' if mine else 'tp-copilot-theirs')):
                        ui.markdown(message['text']).classes('tp-copilot-text')
                        ui.label(message.get('time', '') + ('  ✓✓' if mine else '')).classes('tp-copilot-time')
                    specs = spec_lines(message['text']) if not mine else []
                    is_latest = index == len(self.history()) - 1
                    if specs and self.on_add_specs and is_latest:
                        ui.button(f'➕ Add {len(specs)} line(s) to project specifications',
                                  on_click=lambda s=specs: self.add_specs(s)).props('flat dense no-caps size=sm').classes('tp-copilot-action')
                    if self.on_rerun and self.case_id and is_latest and message.get('kind') == 'diagnosis':
                        ui.button(f'🔁 Re-run {self.case_id}', on_click=self.rerun).props(
                            'flat dense no-caps size=sm').classes('tp-copilot-action')
        self.messages.scroll_to(percent=1.0)

    def update_badge(self):
        self.badge.text = str(self.unread)
        self.badge.visible = self.unread > 0

    def toggle(self):
        self.window.visible = not self.window.visible
        if self.window.visible:
            self.unread = 0
            self.update_badge()
            self.nudge.visible = False
            self.messages.scroll_to(percent=1.0)

    def toggle_web(self):
        self.web = not self.web
        self.web_toggle.classes(add='tp-copilot-chip-on') if self.web else self.web_toggle.classes(remove='tp-copilot-chip-on')
        ui.notify('🌐 Web search on: answers will include sources (uses Groq Compound)' if self.web else 'Web search off',
                  type='info')

    def clear_chat(self):
        app.storage.user['copilot_chat'] = []
        self.messages.clear()
        self.context = ''
        self.case_id = ''

    # ---------- chatting ----------
    async def send(self, text: str, kind: str = ''):
        text = (text or '').strip()
        if not text or self.busy:
            return
        self.busy = True
        self.input.value = ''
        if not self.window.visible:
            self.toggle()
        self.add('user', redact(text, self.data))
        self.typing.visible = True
        self.status.text = '● typing…'
        try:
            answer = await reply(self.history(), self.context, self.web)
        finally:
            self.typing.visible = False
            self.status.text = '● online · QA copilot'
            self.busy = False
        self.add('assistant', redact(answer, self.data), kind)

    def attach_failure(self, result, notes, data, base_url, project, on_add_specs, on_rerun):
        self.data = {k: v for k, v in (data or {}).items() if k}
        self.context = failure_context(result, notes, self.data, base_url, project)
        self.on_add_specs, self.on_rerun, self.case_id = on_add_specs, on_rerun, result.case.get('id', '')
        if not self.window.visible:
            self.toggle()
        self.add('system', f"📎 {result.case.get('id')} · {result.status} · {result.failed_step or result.reason or ''}"[:160], 'attachment')
        question = f"{result.case.get('id')} {'failed' if result.status in ('Failed', 'Error') else 'was blocked'}. What went wrong and what should I do?"
        ui.timer(0.05, lambda: self.send(question, 'diagnosis'), once=True)

    def add_specs(self, lines):
        if self.on_add_specs:
            self.on_add_specs(lines)
            ui.notify('Added to the project specifications ✅', type='positive')

    async def rerun(self):
        if self.on_rerun and self.case_id:
            self.toggle()
            outcome = self.on_rerun(self.case_id)
            if hasattr(outcome, '__await__'):
                await outcome

    def external(self, target: str):
        history = [m for m in self.history() if m['role'] == 'user']
        question = history[-1]['text'] if history else 'Help me debug a failed automated UI test.'
        context = f'\n\nContext from my test run (values removed):\n{self.context[:3000]}' if self.context else ''
        prompt = f"I'm a QA tester. {question}{context}"
        url = (f'https://claude.ai/new?q={quote(prompt[:6000])}' if target == 'claude'
               else f'https://chatgpt.com/?q={quote(prompt[:6000])}')
        ui.clipboard.write(prompt)
        ui.navigate.to(url, new_tab=True)
        ui.notify(f'Question copied. Opening {"Claude" if target == "claude" else "ChatGPT"}; paste it if the box is empty.',
                  type='info', multi_line=True)

    # ---------- reminders ----------
    @staticmethod
    def reminder_settings() -> dict:
        settings = dict(DEFAULT_REMINDERS)
        settings.update(app.storage.user.get('copilot_reminders', {}))
        return settings

    def check_reminders(self):
        settings = self.reminder_settings()
        now = time.time()
        changed = False
        for kind, lines in (('water', WATER_LINES), ('move', MOVE_LINES)):
            minutes = int(settings.get(kind) or 0)
            last_key = f'last_{kind}'
            if not minutes:
                continue
            if not settings.get(last_key):
                settings[last_key] = now
                changed = True
                continue
            if now - float(settings[last_key]) >= minutes * 60:
                settings[last_key] = now
                changed = True
                text = lines[int(now) % len(lines)]
                self.show_nudge(text)
                self.add('assistant', text, 'reminder')
        if changed:
            app.storage.user['copilot_reminders'] = settings

    def show_nudge(self, text: str):
        self.nudge.text = text
        self.nudge.visible = True
        ui.timer(20, lambda: setattr(self.nudge, 'visible', False), once=True)

    def open_settings(self):
        settings = self.reminder_settings()
        options = {0: 'Off', 30: 'Every 30 min', 45: 'Every 45 min', 60: 'Every 60 min', 90: 'Every 90 min'}
        with ui.dialog() as dialog, ui.card().classes('w-80'):
            ui.label('Silent reminders').classes('text-lg font-bold')
            ui.label(f'{NAME} shows a small bubble, no sound.').classes('text-xs text-grey-6')
            water = ui.select(options, value=int(settings.get('water') or 0), label='💧 Drink water').props('outlined dense').classes('w-full')
            move = ui.select(options, value=int(settings.get('move') or 0), label='🧍 Stand up / stretch').props('outlined dense').classes('w-full')

            def save():
                current_settings = self.reminder_settings()
                current_settings.update(water=water.value, move=move.value, last_water=time.time(), last_move=time.time())
                app.storage.user['copilot_reminders'] = current_settings
                dialog.close()
                ui.notify('Reminder settings saved', type='positive')

            with ui.row().classes('w-full justify-end'):
                ui.button('Save', on_click=save).classes('tp-primary')
        dialog.open()


def render_copilot(page_name: str = ''):
    """Add Meera to the current page (called from the shared sidebar)."""
    try:
        return Copilot(page_name)
    except Exception as exc:  # never break a page because of the copilot
        print(f'[TestPilot AI] Copilot could not start: {exc}')
        return None
