import traceback
import os
from typing import Literal
from utils.BugClassification import BugClassificationResult,BugClassification
from Models.model import Bug_Classification_Model
import json
from State.state import CodeOpsState
import asyncio
import re

def _normalize_severity(value) -> Literal["critical", "high", "medium", "low"]:
    sev = str(value or "medium").strip().lower()
    if sev in {"critical", "high", "medium", "low"}:
        return sev
    if "crit" in sev:
        return "critical"
    if "high" in sev or "sev1" in sev or "p0" in sev or "p1" in sev:
        return "high"
    if "low" in sev or "minor" in sev or "p3" in sev:
        return "low"
    return "medium"


def _default_classification(bug: dict, bug_index: int) -> dict:
    sev = _normalize_severity(bug.get("severity"))
    if sev == "critical":
        priority = "P0"
    elif sev == "high":
        priority = "P1"
    elif sev == "medium":
        priority = "P2"
    else:
        priority = "P3"

    title = str(bug.get("title") or "Potential code defect").strip()
    return {
        "bug_index": bug_index,
        "severity": sev,
        "priority": priority,
        "impact": f"May cause {sev}-severity issue related to: {title[:120]}",
        "reasoning": "Fallback classification applied because model item was missing or quota-limited.",
    }


def _is_daily_token_limit_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "tokens per day" in msg or "(tpd)" in msg


def _is_tpm_rate_limit_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return (
        not _is_daily_token_limit_error(exc)
        and (
            "429" in msg
            or "rate_limit_exceeded" in msg
            or "rate limit" in msg
            or "tokens per minute" in msg
        )
    )


def _compute_retry_wait(exc: Exception, attempt: int) -> float:
    match = re.search(
        r"try again in\s+([0-9]+(?:\.[0-9]+)?)\s*s",
        str(exc),
        re.IGNORECASE,
    )
    if match:
        return max(1.0, float(match.group(1)) + 1.5)
    return min(45.0, 6.0 * attempt)


def _fallback_parse_classifications(exc: Exception) -> BugClassificationResult:
    raw = ""
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        err = body.get("error") or {}
        raw = str(err.get("failed_generation") or "")
    if not raw:
        raw = str(exc)

    match = re.search(r'"classifications"\s*:\s*(\[[\s\S]*\])', raw)
    if match:
        arr_text = match.group(1)
        for end_idx in range(len(arr_text), 0, -1):
            if arr_text[end_idx - 1] == "]":
                candidate = arr_text[:end_idx]
                try:
                    items = json.loads(candidate)
                    if isinstance(items, list):
                        valid_items = []
                        for item in items:
                            if isinstance(item, dict):
                                cleaned_item = {
                                    **item,
                                    "severity": _normalize_severity(item.get("severity")),
                                }
                                try:
                                    valid_items.append(
                                        BugClassification.model_validate(cleaned_item)
                                    )
                                except Exception:
                                    continue
                        if valid_items:
                            return BugClassificationResult(
                                classifications=valid_items
                            )
                except Exception:
                    continue

    raise exc


async def _invoke_classification_batch(
    indexed_bugs: list[tuple[int, dict]],
    max_retries: int = 3,
) -> dict[int, dict]:
    compact_items = [
        {
            "bug_index": orig_idx,
            "file_path": bug.get("file_path", ""),
            "line_number": bug.get("line_number"),
            "title": str(bug.get("title") or "")[:140],
            "description": str(bug.get("description") or "")[:240],
            "severity": _normalize_severity(bug.get("severity")),
            "evidence": str(bug.get("evidence") or "")[:200],
        }
        for orig_idx, bug in indexed_bugs
    ]

    prompt = f"""
You are a senior software engineering and security expert.

Your task is to classify the detected bugs and return valid JSON.

DETECTED BUGS:

{json.dumps(compact_items, indent=2, ensure_ascii=False)}

CLASSIFICATION RULES:

SEVERITY:

- critical: Severe security vulnerability, data loss,
  or major application failure.
- high: Important functionality broken or significant risk.
- medium: Limited functionality or reliability issue.
- low: Minor impact with limited consequences.

PRIORITY:

- P0: Immediate fix required.
- P1: Fix as soon as possible.
- P2: Fix in normal development cycle.
- P3: Low urgency.

IMPORTANT:

1. Consider actual evidence and description.
2. Do not exaggerate severity.
3. Consider application impact.
4. Every input bug must receive exactly one classification.
5. Preserve the exact original bug_index given in each item.
6. Do not invent additional bugs.
7. Return classifications for all input bugs.
8. Keep impact and reasoning concise (1-2 short sentences each).

Return a valid JSON object matching this exact schema:
{{
  "classifications": [
    {{
      "bug_index": 0,
      "severity": "high",
      "priority": "P1",
      "impact": "Short impact description",
      "reasoning": "Short reason"
    }}
  ]
}}
"""

    for attempt in range(1, max_retries + 1):
        try:
            result = await Bug_Classification_Model.ainvoke(prompt)
            break
        except Exception as invoke_exc:
            try:
                result = _fallback_parse_classifications(invoke_exc)
                break
            except Exception:
                if _is_daily_token_limit_error(invoke_exc):
                    raise
                if _is_tpm_rate_limit_error(invoke_exc) and attempt < max_retries:
                    wait_sec = _compute_retry_wait(invoke_exc, attempt)
                    print(
                        f"Classification TPM limit hit (attempt {attempt}/{max_retries}). "
                        f"Waiting {wait_sec:.1f}s..."
                    )
                    await asyncio.sleep(wait_sec)
                    continue
                raise

    parsed_map: dict[int, dict] = {}
    for item in result.classifications:
        parsed_map[item.bug_index] = item.model_dump()

    return parsed_map


# --------------------------------------------------
# 4. CLASSIFICATION NODE
# --------------------------------------------------

async def classify_bugs_node(state: CodeOpsState) -> dict:
    print("\n========== CLASSIFICATION OUTPUT ==========")

    try:

        bugs = state.get("bugs", [])

        if not bugs:
            return {
                "classified_bugs": [],
                "current_status": "classification_completed",
                "error": []
            }

        print(f"Classifying {len(bugs)} detected bugs...")

        CLASSIFY_BATCH_SIZE = 10
        classifications: dict[int, dict] = {}
        tpd_hit = False

        indexed_all = list(enumerate(bugs))
        for start in range(0, len(indexed_all), CLASSIFY_BATCH_SIZE):
            batch_items = indexed_all[start : start + CLASSIFY_BATCH_SIZE]

            if tpd_hit:
                for orig_idx, bug in batch_items:
                    classifications[orig_idx] = _default_classification(bug, orig_idx)
                continue

            try:
                batch_map = await _invoke_classification_batch(batch_items)
                classifications.update(batch_map)
            except Exception as batch_exc:
                if _is_daily_token_limit_error(batch_exc):
                    print("Daily token limit (TPD) hit; using fallback classification for remaining bugs.")
                    tpd_hit = True
                else:
                    print(f"Classification batch warning: {repr(batch_exc)}")

                for orig_idx, bug in batch_items:
                    if orig_idx not in classifications:
                        classifications[orig_idx] = _default_classification(bug, orig_idx)

        classified_bugs = []

        for index, bug in enumerate(bugs):

            classification = classifications.get(index)

            if classification is None:
                classification = _default_classification(bug, index)

            classified_bugs.append({
                **bug,
                "severity": classification["severity"],
                "priority": classification["priority"],
                "impact": classification["impact"],
                "classification_reasoning": classification["reasoning"]
            })

        print("Bug classification completed.")

        return {
            "classified_bugs": classified_bugs,
            "current_status": "classification_completed",
            "error": []
        }

    except Exception as e:

        traceback.print_exc()

        return {
            "current_status": "classification_failed",
            "error": [repr(e)]
        }