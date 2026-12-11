import os
from pathlib import Path

import httpx
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL = "openai/gpt-oss-120b"


class GroqRateLimitError(RuntimeError):
    """Raised when Groq asks the application to pause due to rate limiting."""


async def ask_ai(prompt: str, system: str = "", max_tokens: int = 2048) -> str:
    import asyncio

    api_key = os.getenv("GROQ_API_KEY")

    if not api_key:
        raise RuntimeError("GROQ_API_KEY missing from .env")

    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
        "max_completion_tokens": max_tokens,
        "reasoning_effort": "low",
    }

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    max_attempts = 4

    async with httpx.AsyncClient(timeout=120) as client:
        for attempt in range(max_attempts):
            response = await client.post(
                GROQ_URL,
                headers=headers,
                json=payload,
            )

            if response.status_code == 429:
                retry_after = response.headers.get("retry-after", "unknown")

                try:
                    wait_seconds = max(1, int(float(retry_after)))
                    wait_message = (
                        f"Please wait approximately {wait_seconds} seconds "
                        "before trying again."
                    )
                except (TypeError, ValueError):
                    wait_message = (
                        "Please wait for the Groq rate limit to reset "
                        "before trying again."
                    )

                print(
                    "[TestPilot AI] Groq rate limit reached. "
                    f"Retry-After: {retry_after}. Stopping this generation attempt."
                )

                raise GroqRateLimitError(
                    "Groq rate limit reached. " + wait_message
                )

            response.raise_for_status()

            data = response.json()
            choice = data["choices"][0]
            message = choice.get("message") or {}
            content = message.get("content") or ""
            finish_reason = choice.get("finish_reason")
            usage = data.get("usage") or {}
            completion_details = usage.get("completion_tokens_details") or {}

            print(f"[TestPilot AI] Groq finish_reason: {finish_reason}")
            print(f"[TestPilot AI] Response length: {len(content)} characters")
            print(
                "[TestPilot AI] Completion tokens: "
                f"{usage.get('completion_tokens', 'unknown')}; "
                "reasoning tokens: "
                f"{completion_details.get('reasoning_tokens', 'unknown')}"
            )
            print(f"[TestPilot AI] Response preview: {content[:500]}")
            print(f"[TestPilot AI] Response tail: {content[-500:]}")

            if not content.strip():
                raise RuntimeError(
                    "Groq returned no visible content. "
                    f"finish_reason={finish_reason}; "
                    f"completion_tokens={usage.get('completion_tokens', 'unknown')}; "
                    f"reasoning_tokens={completion_details.get('reasoning_tokens', 'unknown')}. "
                    "Try again after the rate limit clears."
                )

            return content.strip()

    raise RuntimeError("Groq request failed after multiple attempts.")
