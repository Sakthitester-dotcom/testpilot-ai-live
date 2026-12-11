import json
import re

from app.agents.ai_client import ask_ai, GroqRateLimitError


SYSTEM_PROMPT = """
You are TestPilot AI's Senior Manual QA Test Case Designer.

Generate detailed, executable manual test cases from the supplied requirement.

Rules:
- Generate test cases ONLY for behavior explicitly stated in the original requirement
  or explicitly confirmed by the tester.
- Cover functional workflows and business rules only when supported by that source.
- Generate validation, invalid-input, boundary, negative and edge cases ONLY
  when the relevant rules and expected behavior are explicitly specified.
- Do not invent email rules, password policies, field limits, button states,
  error messages, redirects, backend behavior or security rules.
- A clarification marked Not specified MUST NOT be used as a test condition
  or expected result.
- If a behavior is unspecified, exclude that behavior from test case generation.
- Do not create additional cases merely to increase test case count.
- Never invent requirements, business rules, values or expected behavior.
- Do not create duplicate or redundant cases.
- Do not group cases into categories.
- Every test case scenario MUST begin with the exact word "Verify".
- Use clear, concise and independently testable scenario titles.
- Never start a scenario with "Check", "Test", or any other word.
- Each case must have 3 to 6 concise, numbered execution steps where applicable.
- Keep each step to one action.
- Keep test_data concise; never generate long strings or repeated characters unless the requirement specifically asks for it.
- Do not include explanations outside the test case fields.
- Expected results must be specific and independently verifiable, in 1 to 3 concise sentences.
- Assign High, Medium or Low priority.
- Generate no more than 2 cases in one batch.
- Return valid JSON only, without Markdown.

Return this structure:
{
  "complete": false,
  "test_cases": [
    {
      "scenario": "Verify ...",
      "preconditions": "",
      "steps": ["1. ...", "2. ..."],
      "test_data": "",
      "expected_result": "",
      "priority": "High"
    }
  ]
}

Set complete to true only when all relevant test scenarios have been
covered and no further non-duplicate cases are needed.
"""


def _parse_batch(response: str) -> dict:
    cleaned = response.strip()

    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)

    try:
        result = json.loads(cleaned)
    except json.JSONDecodeError as error:
        raise RuntimeError(
            "The AI returned incomplete or invalid batch JSON."
        ) from error

    if not isinstance(result, dict):
        raise RuntimeError("The AI batch response must be a JSON object.")

    cases = result.get("test_cases")

    if not isinstance(cases, list):
        raise RuntimeError("The AI batch did not contain a valid test_cases list.")

    if len(cases) > 2:
        raise RuntimeError("The AI exceeded the two-case batch limit.")

    return result


async def design_test_cases(
    requirement: str,
    analysis: str,
    clarification_answers: list | None = None,
) -> str:
    if not requirement.strip() or not analysis.strip():
        raise ValueError("Requirement and analysis are required.")

    clarification_answers = clarification_answers or []

    clarification_context = [
        {
            "question": str(item.get("question", "")).strip(),
            "status": item.get("status"),
            "answer": (
                str(item.get("answer", "")).strip()
                if item.get("status") == "answered"
                else ""
            ),
        }
        for item in clarification_answers
        if isinstance(item, dict)
    ]

    confirmed_answers = [
        item for item in clarification_context
        if item["status"] == "answered" and item["answer"]
    ]

    all_cases = []
    seen_scenarios = set()
    max_batches = 20

    for batch_number in range(1, max_batches + 1):
        previous_scenarios = [
            case["scenario"] for case in all_cases
        ]

        prompt = f"""
ORIGINAL REQUIREMENT:
{requirement}

TESTER-CONFIRMED CLARIFICATION ANSWERS:
{json.dumps(confirmed_answers, ensure_ascii=False, indent=2)}

ALL CLARIFICATION DECISIONS (INCLUDING UNRESOLVED QUESTIONS):
{json.dumps(clarification_context, ensure_ascii=False, indent=2)}

IMPORTANT CLARIFICATION RULES:
- ONLY the original requirement and tester-confirmed answers are authoritative.
- The AI-generated requirement analysis is NOT a source of business rules.
- Ignore assumptions, examples, recommendations and suggested behaviors
  in the analysis unless independently confirmed by the original requirement
  or a tester-confirmed answer.
- A question marked Not specified is unresolved, not an implied rule.
- Never convert an unanswered question into a validation or expected result.
- Do not treat AI suggestions as tester-confirmed requirements.
- Generate cases only for behavior supported by the original requirement
  or tester-confirmed answers.

BATCH:
{batch_number} of {max_batches}

ALREADY GENERATED SCENARIOS:
{json.dumps(previous_scenarios, ensure_ascii=False)}

Generate up to 2 additional, non-duplicate test cases.

Important:
- Do not repeat existing scenarios.
- Generate only additional cases directly supported by the original requirement
  or tester-confirmed answers.
- Do not create cases for unspecified behavior.
- Do not create filler, speculative or repetitive cases.
- Set complete=true when no further supported, non-duplicate cases remain.
- Set complete=false only when additional supported cases remain.
"""

        try:
            response = await ask_ai(
                prompt=prompt,
                system=SYSTEM_PROMPT,
                max_tokens=4096,
            )
        except GroqRateLimitError as error:
            if not all_cases:
                raise

            print(
                f"[TestPilot AI] Stopping after batch {batch_number - 1}; "
                f"preserving {len(all_cases)} generated cases."
            )
            return json.dumps(
                {
                    "complete": False,
                    "test_cases": all_cases,
                    "rate_limited": True,
                    "message": str(error) + (
                        f" Preserved {len(all_cases)} test cases from "
                        "completed batches. Coverage is incomplete."
                    ),
                },
                ensure_ascii=False,
            )

        batch = _parse_batch(response)
        batch_cases = batch["test_cases"]

        added = 0

        for case in batch_cases:
            if not isinstance(case, dict):
                continue

            scenario = str(case.get("scenario", "")).strip()

            if not scenario:
                continue

            scenario_key = re.sub(r"\s+", " ", scenario).casefold()

            if scenario_key in seen_scenarios:
                continue

            seen_scenarios.add(scenario_key)

            case["id"] = f"TC_{len(all_cases) + 1:03d}"
            all_cases.append(case)
            added += 1

        if batch.get("complete") is True:
            return json.dumps(
                {
                    "complete": True,
                    "test_cases": all_cases,
                },
                ensure_ascii=False,
            )

        if added == 0:
            if batch.get("complete") is True:
                break

            print(
                f"[TestPilot AI] Batch {batch_number} returned no new "
                "cases. Preserving previously generated cases."
            )

            break

    return json.dumps(
        {
            "complete": False,
            "test_cases": all_cases,
            "message": (
                f"Maximum of {max_batches} batches reached. "
                "Additional coverage may remain."
            ),
        },
        ensure_ascii=False,
    )
