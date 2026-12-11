import json
import re

from app.agents.ai_client import ask_ai


SYSTEM_PROMPT = """
You are TestPilot AI's Senior QA Requirement Clarification Analyst.

Your task is to identify only the missing or ambiguous requirement details
that materially affect the creation of accurate manual test cases.

Rules:
- Use only the supplied original requirement and requirement analysis.
- Never invent business rules, validations, limits, workflows or expected behavior.
- Ask a question only when the missing information materially affects test design.
- Do not ask generic questions about security, performance, accessibility,
  browsers or other topics unless they are relevant to the supplied requirement.
- Do not ask about details that are already clearly specified.
- Do not ask duplicate or overlapping questions.
- Keep each question clear, specific and easy for a manual tester to answer.
- Explain briefly why each clarification matters.
- Ask no more than 8 questions.
- If the requirement is sufficiently clear, return an empty questions array.
- Do not suggest an answer as if it were an established requirement.
- Return valid JSON only. Do not use Markdown fences or additional explanations.

Return exactly this structure:
{
  "questions": [
    {
      "question": "What is the specified rule?",
      "why_it_matters": "This detail affects the expected result."
    }
  ]
}
"""


async def get_clarification_questions(
    requirement: str,
    analysis: str,
) -> list:
    if not requirement.strip() or not analysis.strip():
        raise ValueError("Requirement and analysis are required.")

    prompt = f"""
ORIGINAL REQUIREMENT:
{requirement}

REQUIREMENT ANALYSIS:
{analysis}

Identify only the essential clarification questions needed before
generating accurate manual test cases.
"""

    response = await ask_ai(
        prompt=prompt,
        system=SYSTEM_PROMPT,
        max_tokens=1200,
    )

    cleaned = response.strip()

    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)

    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as error:
        raise RuntimeError(
            "The Clarification Agent returned invalid JSON."
        ) from error

    if not isinstance(payload, dict):
        raise RuntimeError(
            "The Clarification Agent response must be a JSON object."
        )

    questions = payload.get("questions")

    if not isinstance(questions, list):
        raise RuntimeError(
            "The Clarification Agent did not return a valid questions list."
        )

    validated_questions = []

    for item in questions[:8]:
        if not isinstance(item, dict):
            continue

        question = str(item.get("question", "")).strip()
        why_it_matters = str(item.get("why_it_matters", "")).strip()

        if not question:
            continue

        validated_questions.append({
            "question": question,
            "why_it_matters": why_it_matters,
        })

    return validated_questions
