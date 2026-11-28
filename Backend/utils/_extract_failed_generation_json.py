import json
import re


def _extract_failed_generation_json(exc: Exception) -> dict | None:
    raw = ""
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        err = body.get("error") or {}
        raw = str(err.get("failed_generation") or "")

    if not raw:
        match = re.search(r"'failed_generation':\s*'(.*)'\s*\}\s*$", str(exc), re.DOTALL)
        if match:
            escaped_str = match.group(1)
            try:
                raw = json.loads(f'"{escaped_str}"')
            except Exception:
                raw = escaped_str.encode("utf-8").decode("unicode_escape", errors="ignore")

    if not raw:
        return None

    cleaned = raw.strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[len("```json") :].strip()
    elif cleaned.startswith("```"):
        cleaned = cleaned[len("```") :].strip()
    if cleaned.endswith("```"):
        cleaned = cleaned[: -len("```")].strip()

    # Last closing brace tak trim karein if trailing garbage exists
    last_brace = cleaned.rfind("}")
    if last_brace != -1:
        cleaned = cleaned[: last_brace + 1]

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict) and "bugs" in parsed:
            return parsed
    except Exception:
        pass

    return None