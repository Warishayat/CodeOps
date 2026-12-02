import asyncio
import json
import re
import traceback
from typing import Any
from State.state import CodeOpsState
from Models.model import Analysis_Model
from utils.RepoAnalysis import RepositoryAnalysis


def _strip_code_fences(text: str) -> str:
    cleaned = (text or "").strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[len("```json") :].strip()
    elif cleaned.startswith("```"):
        cleaned = cleaned[len("```") :].strip()

    if cleaned.endswith("```"):
        cleaned = cleaned[: -len("```")].strip()

    return cleaned


def _loads_lenient(text: str) -> Any:
    cleaned = _strip_code_fences(text)
    if not cleaned:
        raise ValueError("Empty JSON string.")

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    candidate = cleaned[start : end + 1] if (start != -1 and end > start) else cleaned

    loaders = (
        lambda s: json.loads(s),
        lambda s: json.loads(s, strict=False),
        lambda s: json.loads(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", " ", s)),
    )

    last_err: Exception | None = None
    for loader in loaders:
        try:
            parsed = loader(candidate)
            if isinstance(parsed, dict):
                if isinstance(parsed.get("arguments"), dict):
                    return parsed["arguments"]
                if isinstance(parsed.get("properties"), dict):
                    return parsed["properties"]
            return parsed
        except Exception as err:
            last_err = err

    raise ValueError(f"Lenient JSON parse failed: {last_err}")


def _extract_failed_generation_payload(exc: Exception) -> dict[str, Any] | None:
    raw = ""
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        err = body.get("error") or {}
        if isinstance(err, dict):
            raw = str(err.get("failed_generation") or "")

    if not raw:
        match = re.search(
            r"'failed_generation':\s*'(.*)'\s*\}\s*$",
            str(exc),
            re.DOTALL,
        )
        if match:
            escaped_str = match.group(1)
            try:
                raw = json.loads(f'"{escaped_str}"')
            except Exception:
                raw = escaped_str.encode("utf-8").decode("unicode_escape", errors="ignore")

    if not raw:
        return None

    try:
        parsed = _loads_lenient(raw)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    return None


def _normalize_analysis_output(raw_analysis: Any, schema_cls: Any):
    if schema_cls is not None and isinstance(raw_analysis, schema_cls):
        return raw_analysis

    payload = raw_analysis
    if hasattr(payload, "content"):
        payload = payload.content

    if isinstance(payload, list):
        payload = "".join(
            item.get("text", "") if isinstance(item, dict) else str(item)
            for item in payload
        )

    if isinstance(payload, str):
        payload = _loads_lenient(payload)

    if schema_cls is None:
        return payload if isinstance(payload, dict) else {"raw": str(payload)}

    if isinstance(payload, dict) and isinstance(payload.get("arguments"), dict):
        payload = payload["arguments"]

    try:
        return schema_cls.model_validate(payload)
    except Exception:
        data = payload if isinstance(payload, dict) else {}
        props = data.get("properties") if isinstance(data.get("properties"), dict) else data

        def _as_list(val: Any) -> list[str]:
            if isinstance(val, list):
                return [str(x) for x in val if x is not None]
            if isinstance(val, str) and val.strip():
                return [val.strip()]
            return []

        fallback = {
            "overview": str(
                props.get("overview")
                or data.get("description")
                or "Repository analysis generated."
            ),
            "architecture": str(
                props.get("architecture")
                or "Standard multi-file application layout."
            ),
            "components": _as_list(props.get("components")),
            "technologies": _as_list(props.get("technologies")),
            "code_quality": str(
                props.get("code_quality")
                or "Needs validation and error handling improvements."
            ),
            "security_observations": _as_list(props.get("security_observations")),
            "recommendations": _as_list(props.get("recommendations")),
        }
        return schema_cls.model_validate(fallback)


def _is_rate_limit(exc: Exception) -> bool:
    msg = str(exc).lower()
    return (
        "429" in msg
        or "rate_limit_exceeded" in msg
        or "rate limit" in msg
        or "tokens per minute" in msg
    )


def _retry_delay_seconds(exc: Exception, attempt: int) -> float:
    match = re.search(
        r"try again in\s+([0-9]+(?:\.[0-9]+)?)\s*s",
        str(exc),
        re.IGNORECASE,
    )
    if match:
        return max(1.0, float(match.group(1)) + 1.5)
    return min(60.0, 8.0 * attempt)


async def _invoke_with_resilience(model: Any, prompt: str, max_retries: int = 4) -> Any:
    use_no_format_fallback = False

    for attempt in range(1, max_retries + 1):
        target = model
        if use_no_format_fallback and hasattr(model, "bind"):
            try:
                target = model.bind(response_format=None)
            except Exception:
                target = model

        try:
            return await target.ainvoke(prompt)
        except Exception as exc:
            recovered = _extract_failed_generation_payload(exc)
            if recovered is not None:
                print("Recovered repository analysis from failed_generation.")
                return recovered

            msg_lower = str(exc).lower()
            if (
                "response_format" in msg_lower
                or "'messages' must contain the word 'json'" in msg_lower
                or "tool_use_failed" in msg_lower
            ) and not use_no_format_fallback:
                use_no_format_fallback = True
                continue

            if _is_rate_limit(exc) and attempt < max_retries:
                wait_s = _retry_delay_seconds(exc, attempt)
                print(
                    f"TPM rate limit in analyze_repository_node "
                    f"(attempt {attempt}/{max_retries}). Waiting {wait_s:.1f}s..."
                )
                await asyncio.sleep(wait_s)
                continue

            raise


async def analyze_repository_node(state: CodeOpsState) -> dict:
    try:
        owner = state.get("repo_owner")
        repo_name = state.get("repo_name")

        if not owner or not repo_name:
            raise ValueError("Repository owner or name is missing.")

        print(f"Analyzing repository: {owner}/{repo_name}")

        repo_tree = state.get("repo_tree") or []
        file_structure = [
            item["path"]
            for item in repo_tree
            if isinstance(item, dict) and item.get("path")
        ][:120]

        dep_contents = state.get("dependency_file_contents") or {}
        trimmed_deps: dict[str, str] = {}
        if isinstance(dep_contents, dict):
            for k, v in dep_contents.items():
                val_str = str(v or "")
                trimmed_deps[str(k)] = (
                    val_str[:3000] + "\n...[truncated]"
                    if len(val_str) > 3000
                    else val_str
                )

        repository_context = {
            "repository": {
                "owner": owner,
                "name": repo_name,
                "url": str(state.get("repo_url") or ""),
            },
            "technologies": state.get("repo_tools") or {},
            "file_structure": file_structure,
            "configuration_files": trimmed_deps,
        }

        context = json.dumps(repository_context, indent=2, ensure_ascii=False)
        if len(context) > 12000:
            context = context[:12000] + "\n...[truncated]"

        print("Repository context prepared.")
        print("Sending repository context to smart Model...")

        analysis_model = globals().get("Analysis_Model")
        if analysis_model is None:
            raise ValueError("Analysis_Model is not defined.")

        schema_cls = globals().get("RepositoryAnalysis")

        prompt = f"""
You are an expert software architect and code reviewer.

Analyze the following GitHub repository using ONLY the
information provided and return valid json.

REPOSITORY DATA:
{context}

INSTRUCTIONS:
1. Explain the repository's actual purpose.
2. Analyze its architecture based on available evidence.
3. Identify components and their responsibilities.
4. Explain how detected technologies are used.
5. Evaluate code organization and maintainability.
6. Identify potential security observations.
7. Suggest practical improvements.

IMPORTANT:
- Do not invent files, components or technologies.
- Clearly mention when information is insufficient.
- Do not claim a vulnerability exists without evidence.
- Do not perform bug detection or code fixes.
- Keep string values single-line (no raw unescaped newlines inside JSON strings).
"""

        raw_analysis = await _invoke_with_resilience(analysis_model, prompt)
        validated = _normalize_analysis_output(raw_analysis, schema_cls)

        repo_analysis_dict = (
            validated.model_dump()
            if hasattr(validated, "model_dump")
            else dict(validated)
        )

        print("Repository analysis completed.")

        return {
            "repo_analysis": repo_analysis_dict,
            "current_status": "analysis_completed",
            "error": [],
            "errors": [],
        }

    except Exception as e:
        traceback.print_exc()

        return {
            "current_status": "analysis_failed",
            "error": [repr(e)],
            "errors": [repr(e)],
        }