import json
import re

from app.agents.ai_client import ask_ai


SYSTEM_PROMPT = """
You are TestPilot AI's Targeted Test Case Regeneration Agent.

Your task is to revise ONE existing test case based on tester decisions
about potentially unsupported behavior.

AUTHORITATIVE SOURCES:
1. Original requirement.
2. Tester-confirmed clarification answers.
3. Behaviors explicitly confirmed by the tester during this review.

DECISION RULES:
- confirmed: The tester confirms the behavior. Use the tester's answer
  as an authoritative requirement.
- rejected: The tester rejects the assumed behavior. Remove that behavior
  and all dependent assumptions from the test case.
- not_specified: The tester does not confirm the behavior. Treat it as
  unresolved and remove the unsupported assumption from the test case.

REGENERATION RULES:
- Revise only the supplied test case.
- Preserve its original purpose wherever possible.
- Remove unsupported behavior, steps, test data and expected results.
- Do not introduce new requirements, rules, validations, limits, error
  messages, navigation, business rules or assumptions.
- Do not generate additional test cases.
- Do not expand the test case into unrelated scenarios.
- If the original test case cannot remain meaningful after removing
  unsupported behavior, return replacement=null.
- All scenario titles must begin with the exact word "Verify".
- Preserve the original test case ID.
- Keep steps concise and executable.
- Expected results must be supported by authoritative sources.
- If an expected result cannot be established, do not invent one.
- Return valid JSON only. Do not include Markdown.

Return exactly this structure:

{
  "replacement": {
    "id": "TC_001",
    "scenario": "Verify ...",
    "preconditions": "",
    "steps": [],
    "test_data": "",
    "expected_result": "",
    "priority": "Medium"
  }
}

If the case can no longer be validly tested, return:

{
  "replacement": null
}
"""


def _clean_json(response: str) -> str:
    cleaned = response.strip()

    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)

    return cleaned.strip()


async def regenerate_flagged_case(
    requirement: str,
    confirmed_answers: list,
    original_case: dict,
    finding_decisions: list,
) -> dict:
    if not requirement.strip():
        raise ValueError("Original requirement cannot be empty.")

    if not isinstance(original_case, dict):
        raise ValueError("Original test case must be an object.")

    if not isinstance(finding_decisions, list) or not finding_decisions:
        raise ValueError("Tester review decisions are required.")

    prompt = f"""
ORIGINAL REQUIREMENT:
{requirement}

TESTER-CONFIRMED CLARIFICATION ANSWERS:
{json.dumps(confirmed_answers or [], ensure_ascii=False, indent=2)}

ORIGINAL TEST CASE:
{json.dumps(original_case, ensure_ascii=False, indent=2)}

TESTER DECISIONS FOR FLAGGED BEHAVIORS:
{json.dumps(finding_decisions, ensure_ascii=False, indent=2)}

Revise the supplied test case using these decisions.

Only retain behavior supported by the requirement or confirmed by the tester.
Rejected and Not specified behaviors must not remain as assumptions.

Return the required JSON structure.
"""

    response = await ask_ai(
        prompt=prompt,
        system=SYSTEM_PROMPT,
        max_tokens=3000,
    )

    cleaned = _clean_json(response)

    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as error:
        raise RuntimeError(
            "Regeneration agent returned invalid JSON."
        ) from error

    if not isinstance(payload, dict) or "replacement" not in payload:
        raise RuntimeError(
            "Regeneration agent returned an invalid response structure."
        )

    replacement = payload["replacement"]

    if replacement is None:
        return {"replacement": None}

    if not isinstance(replacement, dict):
        raise RuntimeError(
            "Regeneration agent returned an invalid replacement test case."
        )

    scenario = str(replacement.get("scenario", "")).strip()

    if not scenario or not scenario.startswith("Verify"):
        raise RuntimeError(
            'Replacement scenario must begin with "Verify".'
        )

    original_id = str(original_case.get("id", "")).strip()

    replacement["id"] = original_id
    replacement["scenario"] = scenario

    for field in (
        "preconditions",
        "steps",
        "test_data",
        "expected_result",
        "priority",
    ):
        replacement.setdefault(field, original_case.get(field, ""))

    if not isinstance(replacement["steps"], (list, str)):
        raise RuntimeError(
            "Replacement execution steps must be a list or string."
        )

    return {"replacement": replacement}
