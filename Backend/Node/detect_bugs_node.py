import asyncio
import json
import os
import re
import traceback
from typing import Annotated, Any
from State.state import CodeOpsState
from Models.model import Bug_Analysis_Model
from Mcp.github_mcp import get_github_tools

from pydantic import BaseModel, BeforeValidator, Field


# --------------------------------------------------
# 1. PYDANTIC SCHEMA WITH EVIDENCE COERCION
# --------------------------------------------------


def _coerce_evidence_to_str(value: Any) -> str:
    if isinstance(value, list):
        return "\n".join(str(item).strip() for item in value if item is not None)
    if value is None:
        return ""
    return str(value)


def _coerce_line_number(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        digits = re.findall(r"\d+", value)
        if digits:
            return int(digits[0])
    return None


def _coerce_severity(value: Any) -> str:
    sev = str(value or "medium").strip().lower()
    if sev in {"critical", "high", "medium", "low"}:
        return sev
    if "crit" in sev:
        return "critical"
    if "high" in sev or "sev1" in sev or "p1" in sev:
        return "high"
    if "low" in sev or "minor" in sev:
        return "low"
    return "medium"


EvidenceStr = Annotated[str, BeforeValidator(_coerce_evidence_to_str)]
LineNumberOpt = Annotated[int | None, BeforeValidator(_coerce_line_number)]
SeverityStr = Annotated[str, BeforeValidator(_coerce_severity)]


class DetectedBugItem(BaseModel):
    file_path: str
    line_number: LineNumberOpt = None
    title: str
    description: str
    severity: SeverityStr = "medium"
    evidence: EvidenceStr = ""
    recommendation: str = ""


class BugDetectionResult(BaseModel):
    bugs: list[DetectedBugItem] = Field(default_factory=list)


# --------------------------------------------------
# 2. GITHUB MCP TOOL RESOLVER
# --------------------------------------------------


async def _resolve_file_contents_tool():
    tools = await get_github_tools()
    if not isinstance(tools, (list, tuple)):
        raise TypeError("github_tools must be a list or tuple of MCP tools.")

    file_tool = next(
        (tool for tool in tools if getattr(tool, "name", "") == "get_file_contents"),
        None,
    )
    if file_tool is None:
        raise ValueError("GitHub MCP get_file_contents tool not found.")

    return file_tool


# --------------------------------------------------
# 3. EXTRACT FILE CONTENT FROM MCP RESPONSE
# --------------------------------------------------


def extract_file_content(result):
    if isinstance(result, str):
        return result.strip()

    if isinstance(result, dict):
        items = result.get("content", [])
        if isinstance(items, str):
            return items.strip()
        if not items and isinstance(result.get("text"), str):
            return result["text"].strip()
    elif isinstance(result, list):
        items = result
    else:
        items = getattr(result, "content", [])
        if isinstance(items, str):
            return items.strip()

    content_blocks = []

    for item in items:
        if isinstance(item, dict):
            if item.get("type") == "text":
                text_content = str(item.get("text") or "").strip()
                if text_content and "successfully downloaded" not in text_content.lower():
                    content_blocks.append(text_content)
        elif isinstance(item, str):
            if item.strip() and "successfully downloaded" not in item.lower():
                content_blocks.append(item.strip())
        else:
            text_content = str(getattr(item, "text", "") or "").strip()
            if text_content and "successfully downloaded" not in text_content.lower():
                content_blocks.append(text_content)

    return "\n".join(content_blocks).strip()


# --------------------------------------------------
# 4. LENIENT JSON PARSER & MODEL EXTRACTOR
# --------------------------------------------------


def _strip_outer_code_fences(text: str) -> str:
    cleaned = (text or "").strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[len("```json") :].strip()
    elif cleaned.startswith("```"):
        cleaned = cleaned[len("```") :].strip()

    if cleaned.endswith("```"):
        cleaned = cleaned[: -len("```")].strip()

    return cleaned


def _parse_json_payload(text: str) -> Any:
    cleaned = _strip_outer_code_fences(text)
    if not cleaned:
        raise ValueError("Empty JSON text.")

    candidates: list[str] = []
    obj_start, obj_end = cleaned.find("{"), cleaned.rfind("}")
    arr_start, arr_end = cleaned.find("["), cleaned.rfind("]")

    if obj_start != -1 and obj_end > obj_start:
        candidates.append(cleaned[obj_start : obj_end + 1])
    if arr_start != -1 and arr_end > arr_start:
        candidates.append(cleaned[arr_start : arr_end + 1])
    if not candidates:
        candidates.append(cleaned)

    for candidate in candidates:
        for loader in (
            lambda s: json.loads(s),
            lambda s: json.loads(s, strict=False),
            lambda s: json.loads(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", " ", s)),
        ):
            try:
                parsed = loader(candidate)
                if isinstance(parsed, dict) and isinstance(parsed.get("arguments"), dict):
                    return parsed["arguments"]
                if isinstance(parsed, list):
                    return {"bugs": parsed}
                return parsed
            except Exception:
                continue

    raise ValueError("Could not parse JSON payload from model output.")


def extract_detected_bugs(result) -> list[dict[str, Any]]:
    if isinstance(result, BugDetectionResult):
        return [bug.model_dump() for bug in result.bugs]

    if isinstance(result, list) and all(isinstance(x, DetectedBugItem) for x in result):
        return [bug.model_dump() for bug in result]

    if hasattr(result, "model_dump"):
        result = result.model_dump()

    for _ in range(5):
        if isinstance(result, dict):
            if "bugs" in result:
                break
            if "arguments" in result and isinstance(result["arguments"], dict):
                result = result["arguments"]
                continue
            if "content" in result:
                result = result["content"]
                continue
            raise ValueError(f"Unexpected dictionary keys: {list(result.keys())}")

        if hasattr(result, "content"):
            result = result.content
            continue

        if isinstance(result, list):
            joined = "".join(
                item.get("text", "") if isinstance(item, dict) else str(item)
                for item in result
            )
            result = _parse_json_payload(joined)
            continue

        if isinstance(result, str):
            result = _parse_json_payload(result)
            continue

        raise TypeError(f"Unexpected model response: {type(result).__name__}")
    else:
        raise ValueError("Could not extract structured bug response.")

    validated = BugDetectionResult.model_validate(result)
    return [bug.model_dump() for bug in validated.bugs]


# --------------------------------------------------
# 5. RESILIENT BATCH INVOKER (JSON + TPM + 413 + TPD)
# --------------------------------------------------


def _extract_failed_generation(exc: Exception) -> str:
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        err_obj = body.get("error")
        if isinstance(err_obj, dict) and isinstance(err_obj.get("failed_generation"), str):
            return err_obj["failed_generation"]
    return ""


def _is_daily_token_limit_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "tokens per day" in msg or "(tpd)" in msg


def _is_request_too_large_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "413" in msg or "request too large" in msg


def _is_tpm_rate_limit_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return (
        not _is_daily_token_limit_error(exc)
        and not _is_request_too_large_error(exc)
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
    return min(60.0, 8.0 * attempt)


def _resolve_unconstrained_model(model: Any) -> Any:
    first_step = getattr(model, "first", None)
    if first_step is not None and hasattr(first_step, "ainvoke"):
        if hasattr(first_step, "bind"):
            try:
                return first_step.bind(response_format=None)
            except Exception:
                pass
        return first_step

    if hasattr(model, "bind"):
        try:
            return model.bind(response_format=None)
        except Exception:
            pass

    return globals().get("Model") or model


async def _invoke_bug_batch_model(model: Any, prompt: str, max_retries: int = 4) -> list[dict[str, Any]]:
    safe_prompt = (
        prompt
        if "json" in prompt.lower()
        else f'{prompt}\n\nReturn a valid json object matching {{"bugs": [...]}}.'
    )

    use_fallback_no_format = False

    for attempt in range(1, max_retries + 1):
        target_model = _resolve_unconstrained_model(model) if use_fallback_no_format else model

        try:
            raw_result = await target_model.ainvoke(safe_prompt)
            return extract_detected_bugs(raw_result)

        except Exception as exc:
            failed_gen = _extract_failed_generation(exc)
            if failed_gen:
                try:
                    return extract_detected_bugs(failed_gen)
                except Exception:
                    pass

            msg_lower = str(exc).lower()
            if (
                "response_format" in msg_lower
                or "'messages' must contain the word 'json'" in msg_lower
                or "tool_use_failed" in msg_lower
                or "json_validate_failed" in msg_lower
                or "failed to validate json" in msg_lower
            ) and not use_fallback_no_format:
                use_fallback_no_format = True
                continue

            if _is_daily_token_limit_error(exc) or _is_request_too_large_error(exc):
                raise

            if _is_tpm_rate_limit_error(exc) and attempt < max_retries:
                wait_sec = _compute_retry_wait(exc, attempt)
                print(
                    f"TPM rate limit hit (attempt {attempt}/{max_retries}). "
                    f"Waiting {wait_sec:.1f}s..."
                )
                await asyncio.sleep(wait_sec)
                continue

            raise

    return []


# --------------------------------------------------
# 6. DETECT BUGS NODE
# --------------------------------------------------


async def detect_bugs_node(state: CodeOpsState) -> dict:
    fetch_errors = []
    batch_errors = []

    try:
        owner = state.get("repo_owner")
        repo = state.get("repo_name")
        repo_tree = state.get("repo_tree", [])

        if not owner or not repo:
            raise ValueError("Repository owner or name is missing.")

        if not repo_tree:
            raise ValueError("Repository tree is empty or missing.")

        file_tool = await _resolve_file_contents_tool()

        if Bug_Analysis_Model is None:
            raise ValueError("Bug_Analysis_Model is not defined.")

        print(f"\nStarting bug detection: {owner}/{repo}")

        # --------------------------------------------------
        # 7. SELECT SOURCE FILES (WITH CAP FOR LARGE REPOS)
        # --------------------------------------------------
        MAX_SOURCE_FILES = 35
        MAX_FILE_BYTES = 100_000

        source_extensions = {
            ".py", ".js", ".jsx", ".ts", ".tsx",
            ".java", ".go", ".rs", ".php", ".rb",
            ".cpp", ".c", ".cs", ".kt", ".swift",
            ".vue", ".sql",
        }

        ignored_directories = {
            "node_modules", "venv", ".venv",
            "__pycache__", "dist", "build",
            ".git", "site-packages", "vendor",
        }

        ignored_non_core_parts = {
            "test", "tests", "__tests__", "spec", "specs",
            "docs", "doc", "examples", "example", "migrations",
            "fixtures", "mocks", "scripts", "public", "assets", "static",
        }

        size_by_path = {}
        source_files = []

        for item in repo_tree:
            if not isinstance(item, dict):
                continue

            file_path = item.get("path", "")
            if item.get("type") != "blob" or not file_path:
                continue

            size_by_path[file_path] = item.get("size", 0)

            extension = os.path.splitext(file_path)[1].lower()
            if extension not in source_extensions:
                continue

            path_parts = set(file_path.replace("\\", "/").split("/"))
            if path_parts.intersection(ignored_directories):
                continue

            source_files.append(file_path)

        source_files = list(dict.fromkeys(source_files))

        if not source_files:
            raise ValueError("No source code files found.")

        print(f"Total matching source files: {len(source_files)}")

        filtered_files = []
        for path in source_files:
            parts_lower = {p.lower() for p in path.replace("\\", "/").split("/")}
            if parts_lower.intersection(ignored_non_core_parts):
                continue
            if size_by_path.get(path, 0) > MAX_FILE_BYTES:
                continue
            filtered_files.append(path)

        source_files = (filtered_files or source_files)[:MAX_SOURCE_FILES]
        print(f"Selected {len(source_files)} files for analysis (cap={MAX_SOURCE_FILES}).")

        # --------------------------------------------------
        # 8. FETCH FILES THROUGH GITHUB MCP (SEMAPHORE)
        # --------------------------------------------------
        source_contents = {}
        semaphore = asyncio.Semaphore(5)

        async def _fetch_one(index: int, file_path: str):
            async with semaphore:
                try:
                    result = await file_tool.ainvoke({
                        "owner": owner,
                        "repo": repo,
                        "path": file_path,
                    })

                    content = extract_file_content(result)
                    if not content:
                        raise ValueError("Empty file content received.")

                    source_contents[file_path] = content
                    print(f"[{index}/{len(source_files)}] Fetched: {file_path}")

                except Exception as e:
                    fetch_errors.append({
                        "file": file_path,
                        "error": repr(e),
                    })
                    print(f"Fetch failed: {file_path} | {e}")

        await asyncio.gather(*(
            _fetch_one(index, file_path)
            for index, file_path in enumerate(source_files, start=1)
        ))

        if not source_contents:
            raise ValueError("No source file contents retrieved.")

        print(f"\nSuccessfully fetched: {len(source_contents)} files")
        print(f"Fetch failures: {len(fetch_errors)}")

        # --------------------------------------------------
        # 9. SPLIT FILES INTO CHUNKS (TPM-SAFE FOR 8K LIMIT)
        # --------------------------------------------------
        MAX_CHUNK_CHARS = 6500
        MAX_BATCH_CHARS = 7000

        file_chunks = []

        for file_path, content in source_contents.items():
            lines = content.splitlines()

            current_chunk = []
            current_size = 0
            chunk_start_line = 1

            for line_number, line in enumerate(lines, start=1):
                line_size = len(line) + 1

                if current_chunk and current_size + line_size > MAX_CHUNK_CHARS:
                    file_chunks.append({
                        "file_path": file_path,
                        "start_line": chunk_start_line,
                        "end_line": line_number - 1,
                        "content": "\n".join(current_chunk),
                    })
                    current_chunk = []
                    current_size = 0
                    chunk_start_line = line_number

                current_chunk.append(line)
                current_size += line_size

            if current_chunk:
                file_chunks.append({
                    "file_path": file_path,
                    "start_line": chunk_start_line,
                    "end_line": len(lines),
                    "content": "\n".join(current_chunk),
                })

        # --------------------------------------------------
        # 10. CREATE BATCHES
        # --------------------------------------------------
        batches = []
        current_batch = []
        current_batch_size = 0

        for chunk in file_chunks:
            chunk_size = len(chunk["content"])

            if current_batch and current_batch_size + chunk_size > MAX_BATCH_CHARS:
                batches.append(current_batch)
                current_batch = []
                current_batch_size = 0

            current_batch.append(chunk)
            current_batch_size += chunk_size

        if current_batch:
            batches.append(current_batch)

        print(f"\nTotal chunks: {len(file_chunks)}")
        print(f"Total batches: {len(batches)}")

        # --------------------------------------------------
        # 11. PREPARE REPOSITORY ANALYSIS
        # --------------------------------------------------
        previous_analysis = state.get("repo_analysis", {})
        if not isinstance(previous_analysis, (dict, list, str)):
            previous_analysis = str(previous_analysis)

        previous_analysis_json = json.dumps(
            previous_analysis,
            ensure_ascii=False,
            default=str,
        )
        if len(previous_analysis_json) > 1500:
            previous_analysis_json = previous_analysis_json[:1500] + "..."

        all_bugs = []
        successful_batches = 0

        # --------------------------------------------------
        # 12. ANALYZE EACH BATCH
        # --------------------------------------------------
        for batch_index, batch in enumerate(batches, start=1):
            print(f"\nAnalyzing batch {batch_index}/{len(batches)}")

            batch_context = []

            for chunk in batch:
                numbered_lines = []
                for offset, line in enumerate(chunk["content"].splitlines()):
                    original_line = chunk["start_line"] + offset
                    numbered_lines.append(f"{original_line}: {line}")

                batch_context.append({
                    "file_path": chunk["file_path"],
                    "start_line": chunk["start_line"],
                    "end_line": chunk["end_line"],
                    "source_code": "\n".join(numbered_lines),
                })

            context = json.dumps(
                {
                    "repository": f"{owner}/{repo}",
                    "files": batch_context,
                },
                indent=2,
                ensure_ascii=False,
            )

            prompt = f"""
You are a senior software engineer performing
a professional bug detection review and returning json output.

REPOSITORY:
{owner}/{repo}

REPOSITORY ANALYSIS:
{previous_analysis_json}

SOURCE CODE:
{context}

TASK:
Identify genuine bugs and implementation defects.

Check for:
1. Logical errors.
2. Runtime errors.
3. Incorrect API or library usage.
4. Input validation problems.
5. Exception handling issues.
6. Security vulnerabilities supported by actual code.
7. Incorrect assumptions and edge cases.
8. Data handling problems.

STRICT RULES:

- Analyze only the provided source code.
- Do not invent files, functions, or code.
- Every bug must have actual code evidence.
- Use the exact file_path from the provided context.
- file_path is REQUIRED for every bug.
- Use the original file line number shown before each source line.
- Do not calculate line numbers relative to the chunk.
- Use null if the exact line number is unavailable.
- Do not report style or formatting issues.
- Avoid duplicate findings.
- Do not report hypothetical problems.
- Do not report a bug unless code evidence supports it.
- Do not modify source code.
- If no genuine bugs are found, return an empty bugs list in json.

For every detected bug, provide:
- file_path
- line_number
- title
- description
- severity (critical, high, medium, low)
- evidence (as a single string)
- recommendation

Respond strictly as a valid json object with key "bugs":
{{"bugs": [...]}}
"""

            try:
                batch_bugs = await _invoke_bug_batch_model(Bug_Analysis_Model, prompt)
                all_bugs.extend(batch_bugs)
                successful_batches += 1

                print(f"Batch {batch_index} completed. Bugs found: {len(batch_bugs)}")

            except Exception as e:
                error_details = {
                    "batch": batch_index,
                    "error_type": type(e).__name__,
                    "error": str(e),
                }
                batch_errors.append(error_details)
                print(f"\nBatch {batch_index} analysis failed.")
                print("Error:", repr(e))
                traceback.print_exc()

                if _is_daily_token_limit_error(e):
                    print("Daily token limit (TPD) hit; stopping remaining batches.")
                    break

                continue

        # --------------------------------------------------
        # 13. REMOVE DUPLICATE BUGS
        # --------------------------------------------------
        unique_bugs = []
        seen_bugs = set()

        for bug in all_bugs:
            bug_key = (
                str(bug.get("file_path") or "").strip().lower(),
                str(bug.get("title") or "").strip().lower(),
                str(bug.get("evidence") or "").strip().lower(),
            )

            if bug_key in seen_bugs:
                continue

            seen_bugs.add(bug_key)
            unique_bugs.append(bug)

        # --------------------------------------------------
        # 14. DETERMINE FINAL STATUS
        # --------------------------------------------------
        if successful_batches == 0:
            final_status = "bug_detection_failed"
        elif batch_errors or fetch_errors:
            final_status = "bug_detection_partial"
        else:
            final_status = "bug_detection_completed"

        all_errors = fetch_errors + batch_errors

        # --------------------------------------------------
        # 15. FINAL RESULTS
        # --------------------------------------------------
        print("\n========== BUG DETECTION RESULTS ==========")
        print(f"Files fetched: {len(source_contents)}")
        print(f"Total chunks: {len(file_chunks)}")
        print(f"Total batches: {len(batches)}")
        print(f"Successful batches: {successful_batches}")
        print(f"Failed batches: {len(batch_errors)}")
        print(f"Total findings: {len(all_bugs)}")
        print(f"Unique bugs: {len(unique_bugs)}")
        print(f"Final status: {final_status}")

        return {
            "bugs": unique_bugs,
            "current_status": final_status,
            "error": all_errors,
            "errors": all_errors,
        }

    except Exception as e:
        print("\n========== BUG DETECTION FAILED ==========")
        print("Error Type:", type(e).__name__)
        print("Error Details:", str(e))
        traceback.print_exc()

        combined_errors = fetch_errors + [
            {
                "error_type": type(e).__name__,
                "error": repr(e),
            }
        ]

        return {
            "bugs": [],
            "current_status": "bug_detection_failed",
            "error": combined_errors,
            "errors": combined_errors,
        }