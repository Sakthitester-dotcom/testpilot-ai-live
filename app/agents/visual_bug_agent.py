"""AI explanation of screenshot differences (Groq vision models)."""
import json
import os
import re
from pathlib import Path

import httpx
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

# Tried in order. Set GROQ_VISION_MODEL in .env to put your own choice first.
DEFAULT_VISION_MODELS = [
    "qwen/qwen3.6-27b",
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
]

SEVERITIES = {"Critical": "P1", "High": "P2", "Medium": "P3", "Low": "P4"}

SYSTEM_PROMPT = """You are a senior QA engineer reviewing a visual regression test.
You get three images in this order:
1. EXPECTED - the reference screenshot (correct UI)
2. ACTUAL - the screenshot captured from the application under test
3. DIFFERENCE - the actual screenshot with changed pixels tinted red and numbered red boxes

Describe every meaningful visual difference between EXPECTED and ACTUAL the way a tester
would write it in a bug report: name the UI element (button, banner, label, field, icon,
menu...), where it is, what it looks like in EXPECTED and what it looks like in ACTUAL.
Read text in the images exactly. Mention missing, added, moved, resized, recoloured and
re-worded elements. Ignore differences that are clearly dynamic content (clock times,
dates, counters, random IDs, cursor, browser chrome) and say so in false_positive_reason
if that is ALL that changed.

Reply with ONLY one JSON object, no markdown, in exactly this shape:
{
  "is_bug": true,
  "title": "short bug title, max 90 characters, e.g. 'Apply Now button missing on offer screen'",
  "summary": "2-3 sentences describing the overall problem",
  "severity": "Critical | High | Medium | Low",
  "changes": [
    {"area": "where on screen, e.g. header / top-right / form",
     "element": "what UI element",
     "expected": "how it looks in EXPECTED",
     "actual": "how it looks in ACTUAL",
     "category": "missing | added | text | color | layout | size | image | other"}
  ],
  "false_positive_reason": ""
}
Severity guide: Critical = core action or content missing/broken; High = wrong data, wrong
text on key elements, major layout break; Medium = noticeable layout/colour/style change;
Low = minor cosmetic change."""


class VisionError(RuntimeError):
    pass


class VisionRateLimitError(VisionError):
    pass


def _models() -> list:
    preferred = (os.getenv("GROQ_VISION_MODEL") or "").strip()
    models = [preferred] if preferred else []
    return models + [m for m in DEFAULT_VISION_MODELS if m != preferred]


def _extract_json(text: str) -> dict:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise VisionError("AI reply did not contain JSON")
    return json.loads(text[start:end + 1])


def _context(result) -> str:
    regions = "; ".join(
        f"box {i}: x={x1}-{x2}, y={y1}-{y2}" for i, (x1, y1, x2, y2) in enumerate(result.regions[:10], start=1)
    ) or "none"
    size_note = (
        f"Image sizes differ: expected {result.expected_size[0]}x{result.expected_size[1]}, "
        f"actual {result.actual_size[0]}x{result.actual_size[1]} (actual was scaled for comparison)."
        if result.size_mismatch else
        f"Both images are {result.expected_size[0]}x{result.expected_size[1]} px."
    )
    return (
        f"Expected file: {result.expected_name}\nActual file: {result.actual_name}\n"
        f"Pixel comparison: {result.mismatch_percent}% of pixels differ. {size_note}\n"
        f"Changed regions (in expected-image pixels): {regions}"
    )


async def explain_difference(result, transport: httpx.AsyncBaseTransport | None = None) -> dict:
    """Returns the parsed analysis dict. Raises VisionError / VisionRateLimitError."""
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise VisionError("GROQ_API_KEY missing from .env")

    user_content = [
        {"type": "text", "text": _context(result) + "\n\nImage 1 = EXPECTED, image 2 = ACTUAL, image 3 = DIFFERENCE."},
        {"type": "image_url", "image_url": {"url": result.expected_preview}},
        {"type": "image_url", "image_url": {"url": result.actual_preview}},
        {"type": "image_url", "image_url": {"url": result.diff_preview}},
    ]
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    errors = []

    async with httpx.AsyncClient(timeout=120, transport=transport) as client:
        for model in _models():
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_content},
                ],
                "temperature": 0.1,
                "max_completion_tokens": 1500,
            }
            if model.startswith("qwen/"):
                payload["reasoning_effort"] = "none"

            response = await client.post(GROQ_URL, headers=headers, json=payload)

            if response.status_code == 429:
                retry_after = response.headers.get("retry-after", "a few")
                raise VisionRateLimitError(f"Groq rate limit reached. Try again in {retry_after} seconds.")

            if response.status_code in (400, 404) and _is_model_problem(response):
                print(f"[TestPilot AI] Vision model {model} unavailable, trying next")
                errors.append(f"{model}: {_error_message(response)}")
                continue

            if response.status_code >= 400:
                raise VisionError(f"Groq error {response.status_code}: {_error_message(response)}")

            content = (response.json()["choices"][0].get("message") or {}).get("content") or ""
            print(f"[TestPilot AI] Vision model {model} replied ({len(content)} chars)")
            try:
                analysis = _extract_json(content)
            except (ValueError, VisionError) as exc:
                raise VisionError(f"Could not read AI reply: {exc}") from exc
            analysis["model"] = model
            return analysis

    raise VisionError("No Groq vision model available. " + " | ".join(errors) +
                      " Set GROQ_VISION_MODEL in .env to a current vision model from console.groq.com/docs/vision")


def _error_message(response) -> str:
    try:
        return response.json().get("error", {}).get("message", response.text[:200])
    except ValueError:
        return response.text[:200]


def _is_model_problem(response) -> bool:
    message = _error_message(response).lower()
    return any(word in message for word in ("model", "decommission", "does not exist", "not found", "image", "vision"))


def _change_line(change) -> str:
    if isinstance(change, str):
        return change
    area = change.get("area", "").strip()
    element = change.get("element", "").strip() or "Element"
    expected = change.get("expected", "").strip()
    actual = change.get("actual", "").strip()
    where = f" ({area})" if area else ""
    return f"{element}{where}: expected {expected or '-'}, actual {actual or '-'}"


def apply_ai_analysis(bug: dict, analysis: dict) -> dict:
    """Updates a pixel-based bug report with the AI explanation."""
    title = str(analysis.get("title") or "").strip()
    summary = str(analysis.get("summary") or "").strip()
    changes = [_change_line(c) for c in analysis.get("changes") or [] if c]
    severity = str(analysis.get("severity") or "").strip().title()

    if title:
        bug["title"] = title[:120]
    if summary:
        bug["ai_summary"] = summary
        bug["actual"] = summary + "\n" + bug.get("actual", "")
    if changes:
        bug["changes"] = changes
    if severity in SEVERITIES:
        bug["severity"] = severity
        bug["priority"] = SEVERITIES[severity]
    if analysis.get("is_bug") is False or str(analysis.get("false_positive_reason") or "").strip():
        reason = str(analysis.get("false_positive_reason") or "Only dynamic content changed.").strip()
        bug["ai_verdict"] = f"Possible false positive: {reason}"
    bug["ai_model"] = analysis.get("model", "")
    return bug
