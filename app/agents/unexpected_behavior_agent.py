import json
import re

from app.agents.ai_client import ask_ai


SYSTEM_PROMPT = """
You are TestPilot AI's Independent Manual QA Test Case Auditor.

Your task is to audit generated test cases against the authoritative sources
and identify potentially unsupported behavior.

AUTHORITATIVE SOURCES:
1. The original requirement.
2. Explicit answers confirmed by the tester.

NOT AUTHORITATIVE:
- AI-generated requirement analysis.
- AI suggestions.
- Clarification questions.
- Clarification answers marked Not specified.
- Assumptions made by the test case generator.

AUDIT EACH TEST CASE:
Inspect its:
- Scenario
- Preconditions
- Execution steps
- Test data
- Expected result

Identify only potential unsupported behavior, including:
- Invented field validation rules.
- Assumed minimum or maximum limits.
- Unconfirmed password, email or other input policies.
- Assumed error messages or error states.
- Assumed redirects, navigation or post-action behavior.
- Assumed account states or business rules.
- Test data that relies on an unconfirmed restriction.
- Expected results that cannot be established from the authoritative sources.
- Execution steps that depend on undocumented behavior.

STRICT RULES:
- Do not invent missing requirements during the review.
- Do not treat common industry practices as confirmed requirements.
- Do not flag behavior that is explicitly supported by the requirement
  or tester-confirmed answers.
- Do not flag a behavior merely because the requirement is brief.
- Do not flag a test case just because a detail is unspecified,
  unless the test case actually assumes that detail.
- Distinguish direct requirement evidence from unsupported assumptions.
- Be conservative. Avoid false positives.
- Do not rewrite test cases.
- Do not create new test cases.
- Do not invent expected behavior.
- If a case contains multiple concerns, return each distinct concern.
- For every finding, ask a specific question that the tester can answer
  to confirm or reject the questionable behavior.
- If a test case is fully supported, return no findings for it.
- If uncertain whether something is unsupported, do not flag it.
- Findings must reference the supplied test case ID.
- Return valid JSON only. No Markdown or explanations outside JSON.

Return exactly this structure:

{
  "findings": [
    {
      "case_id": "TC_001",
      "scenario": "Verify ...",
      "issues": [
        {
          "unsupported_behavior": "The test assumes ...",
          "evidence": "The test case's expected result ...",
          "reason": "The requirement does not specify ...",
          "question": "Is this behavior an actual requirement?"
        }
      ]
    }
  ]
}

Only include test cases that have at least one finding.
If there are no unsupported behaviors, return:
{
  "findings": []
}
"""


def _clean_json(response: str) -> str:
    cleaned = response.strip()

    if cleaned.startswith("```"):
        cleaned = re.sub(
            r"^```(?:json)?\s*",
            "",
            cleaned,
        )
        cleaned = re.sub(
            r"\s*```$",
            "",
            cleaned,
        )

    return cleaned.strip()


def _validate_review(payload: dict, test_cases: list) -> dict:
    findings = payload.get("findings")

    if not isinstance(findings, list):
        raise RuntimeError(
            "Unexpected Behavior Review returned an invalid findings list."
        )

    valid_case_ids = {
        str(case.get("id", ""))
        for case in test_cases
        if isinstance(case, dict)
    }

    validated_findings = []

    for finding in findings:
        if not isinstance(finding, dict):
            continue

        case_id = str(finding.get("case_id", "")).strip()

        if case_id not in valid_case_ids:
            continue

        scenario = str(finding.get("scenario", "")).strip()
        issues = finding.get("issues")

        if not isinstance(issues, list):
            continue

        validated_issues = []

        for issue in issues:
            if not isinstance(issue, dict):
                continue

            unsupported_behavior = str(
                issue.get("unsupported_behavior", "")
            ).strip()

            evidence = str(issue.get("evidence", "")).strip()
            reason = str(issue.get("reason", "")).strip()
            question = str(issue.get("question", "")).strip()

            if not all([
                unsupported_behavior,
                evidence,
                reason,
                question,
            ]):
                continue

            validated_issues.append({
                "unsupported_behavior": unsupported_behavior,
                "evidence": evidence,
                "reason": reason,
                "question": question,
            })

        if validated_issues:
            validated_findings.append({
                "case_id": case_id,
                "scenario": scenario,
                "issues": validated_issues,
            })

    return {"findings": validated_findings}


async def review_test_cases(
    requirement: str,
    test_cases: list,
    clarification_answers: list | None = None,
) -> dict:
    if not requirement.strip():
        raise ValueError("Original requirement cannot be empty.")

    if not isinstance(test_cases, list):
        raise ValueError("Test cases must be supplied as a list.")

    if not test_cases:
        return {"findings": []}

    clarification_answers = clarification_answers or []

    confirmed_answers = [
        {
            "question": str(item.get("question", "")).strip(),
            "answer": str(item.get("answer", "")).strip(),
        }
        for item in clarification_answers
        if isinstance(item, dict)
        and item.get("status") == "answered"
        and str(item.get("answer", "")).strip()
    ]

    unresolved_questions = [
        {
            "question": str(item.get("question", "")).strip(),
            "status": "Not specified",
        }
        for item in clarification_answers
        if isinstance(item, dict)
        and item.get("status") == "not_specified"
    ]

    prompt = f"""
ORIGINAL REQUIREMENT:
{requirement}

TESTER-CONFIRMED ANSWERS:
{json.dumps(confirmed_answers, ensure_ascii=False, indent=2)}

UNRESOLVED CLARIFICATION QUESTIONS:
{json.dumps(unresolved_questions, ensure_ascii=False, indent=2)}

GENERATED TEST CASES TO AUDIT:
{json.dumps(test_cases, ensure_ascii=False, indent=2)}

Audit every supplied test case independently.

Flag only behavior that is actually assumed by the test case and cannot
be supported by the original requirement or confirmed answers.

For each finding:
- Identify the specific unsupported behavior.
- Quote or reference the exact test case content that introduces it.
- Explain why the authoritative sources do not establish that behavior.
- Ask the tester a clear confirmation question.

Do not treat unresolved questions as requirements.
Do not flag supported behavior.
Do not add findings simply to produce output.

Return the required JSON structure.
"""

    response = await ask_ai(
        prompt=prompt,
        system=SYSTEM_PROMPT,
        max_tokens=4096,
    )

    cleaned = _clean_json(response)

    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as error:
        raise RuntimeError(
            "Unexpected Behavior Review returned invalid JSON."
        ) from error

    if not isinstance(payload, dict):
        raise RuntimeError(
            "Unexpected Behavior Review must return a JSON object."
        )

    return _validate_review(payload, test_cases)
