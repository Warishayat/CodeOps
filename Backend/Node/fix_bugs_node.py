import ast
import base64
import binascii
import json
import traceback
from pathlib import Path
import os
import asyncio
from langchain_groq import ChatGroq
from State.state import CodeOpsState
from Mcp.github_mcp import get_github_tools
from dotenv import load_dotenv


load_dotenv()


GROQ_API_KEY  = os.getenv("GROQ_API_KEY")
# ==========================================================
# 1. EXTRACT GITHUB FILE CONTENT
# ==========================================================

def _is_download_status_message(text: str) -> bool:
    s = text.strip().lower()
    return s.startswith("successfully downloaded") and "(sha:" in s


def _decode_if_base64(value: str, encoding: str | None = None) -> str:
    cleaned = value.strip()
    if not cleaned:
        return ""

    if (encoding or "").lower() == "base64":
        try:
            return base64.b64decode(cleaned, validate=False).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            return value

    compact = "".join(cleaned.split())
    if len(compact) >= 16 and len(compact) % 4 == 0 and " " not in cleaned:
        try:
            decoded = base64.b64decode(compact, validate=True).decode("utf-8")
            if decoded.strip():
                return decoded
        except Exception:
            pass

    return value


def _unwrap_mcp_payload(payload):
    if hasattr(payload, "content") and not isinstance(payload, (dict, list, str)):
        return _unwrap_mcp_payload(payload.content)

    if isinstance(payload, list):
        texts = []
        for item in payload:
            unwrapped = _unwrap_mcp_payload(item)
            if isinstance(unwrapped, dict):
                return unwrapped
            if isinstance(unwrapped, str) and unwrapped.strip():
                if not _is_download_status_message(unwrapped):
                    texts.append(unwrapped)
        if len(texts) == 1:
            return texts[0]
        if len(texts) > 1:
            return "\n".join(texts)
        return None

    if isinstance(payload, dict):
        if payload.get("type") == "text" and isinstance(payload.get("text"), str):
            txt = payload["text"]
            if _is_download_status_message(txt):
                return None
            return txt
        return payload

    if isinstance(payload, str):
        if _is_download_status_message(payload):
            return None
        return payload

    return None


def extract_github_file_content(response):
    unwrapped = _unwrap_mcp_payload(response)
    if unwrapped is None:
        return None

    if isinstance(unwrapped, str):
        stripped = unwrapped.strip()
        if not stripped:
            return None
        try:
            parsed = json.loads(stripped)
            nested = extract_github_file_content(parsed)
            if nested and nested.strip():
                return nested
        except json.JSONDecodeError:
            pass
        return _decode_if_base64(unwrapped)

    if isinstance(unwrapped, dict):
        encoding = unwrapped.get("encoding")

        for key in ("content", "text", "file_content", "code"):
            val = unwrapped.get(key)
            if isinstance(val, str) and val.strip():
                if _is_download_status_message(val):
                    continue
                try:
                    parsed = json.loads(val)
                    nested = extract_github_file_content(parsed)
                    if nested and nested.strip():
                        return nested
                except json.JSONDecodeError:
                    pass
                return _decode_if_base64(val, encoding=encoding)
            if isinstance(val, (dict, list)):
                nested = extract_github_file_content(val)
                if nested and nested.strip():
                    return nested

        for wrapper_key in ("structuredContent", "data", "result", "file"):
            wrapper = unwrapped.get(wrapper_key)
            if isinstance(wrapper, (dict, list, str)):
                nested = extract_github_file_content(wrapper)
                if nested and nested.strip():
                    return nested

    return None


# ==========================================================
# 2. PARSE GROQ RESPONSE
# ==========================================================

def parse_model_response(response, file_path):

    if hasattr(response, "content"):
        response_text = response.content
    else:
        response_text = str(response)

    if not isinstance(response_text, str) or not response_text.strip():
        raise ValueError(f"{file_path}: Empty Groq response.")

    code_start = "<<<CODE>>>"
    code_end = "<<<END_CODE>>>"
    summary_start = "<<<SUMMARY>>>"
    summary_end = "<<<END_SUMMARY>>>"

    if response_text.count(code_start) != 1:
        raise ValueError(f"{file_path}: Invalid CODE marker.")

    if response_text.count(code_end) != 1:
        raise ValueError(f"{file_path}: Invalid END_CODE marker.")

    start_index = response_text.index(code_start) + len(code_start)
    end_index = response_text.index(code_end)

    if end_index <= start_index:
        raise ValueError(f"{file_path}: Invalid marker ordering.")

    corrected_code = response_text[start_index:end_index].strip()

    if not corrected_code:
        raise ValueError(f"{file_path}: Corrected code is empty.")

    summary = ""

    if summary_start in response_text and summary_end in response_text:

        summary_start_index = response_text.index(summary_start) + len(summary_start)
        summary_end_index = response_text.index(summary_end)

        if summary_end_index > summary_start_index:
            summary = response_text[
                summary_start_index:summary_end_index
            ].strip()

    return {
        "corrected_code": corrected_code,
        "fix_summary": summary
    }


# ==========================================================
# 3. FIX BUGS NODE
# ==========================================================

async def _invoke_fix_with_retry(model, prompt: str, max_retries: int = 3):
    for attempt in range(1, max_retries + 1):
        try:
            return await model.ainvoke(prompt)
        except Exception as exc:
            err_msg = str(exc).lower()
            is_rate_limit = (
                "429" in err_msg
                or "rate_limit_exceeded" in err_msg
                or "rate limit" in err_msg
                or "tokens per minute" in err_msg
            )
            if is_rate_limit and attempt < max_retries:
                wait_seconds = 25 * attempt
                print(
                    f"Rate limit hit (429). Waiting {wait_seconds}s "
                    f"before retry ({attempt}/{max_retries})..."
                )
                await asyncio.sleep(wait_seconds)
                continue
            raise


async def fix_bugs_node(state):
    print("\n========== FIX BUGS NODE STARTED ==========")
    print("\n========== FIX NODE INPUT ==========")
    print("State Keys:", list(state.keys()))
    print("Detected Bugs:", state.get("bugs"))
    print("Classified Bugs:", state.get("classified_bugs"))

    errors = []
    fixed_files = {}
    validated_files = {}
    rejected_files = {}
    fix_summaries = []

    branch_name = state.get("fix_branch") or "codeops/bug-fixes"

    try:
        # --------------------------------------------------
        # STEP 1: INPUT STATE
        # --------------------------------------------------
        classified_bugs = (
            state.get("classified_bugs")
            or state.get("bugs")
            or []
        )
        repo_owner = state.get("repo_owner")
        repo_name = state.get("repo_name")

        if not classified_bugs:
            raise ValueError("No classified bugs found.")

        if not repo_owner or not repo_name:
            raise ValueError("Repository owner/name missing.")

        print(f"Repository: {repo_owner}/{repo_name}")
        print(f"Total bugs: {len(classified_bugs)}")

        # --------------------------------------------------
        # STEP 2: GROUP BUGS BY FILE
        # --------------------------------------------------
        bugs_by_file = {}

        for bug in classified_bugs:
            if not isinstance(bug, dict):
                continue

            file_path = (
                bug.get("file_path")
                or bug.get("file")
                or bug.get("path")
            )

            if file_path:
                bugs_by_file.setdefault(file_path, []).append(bug)

        if not bugs_by_file:
            raise ValueError("No valid file paths found.")

        print(f"Files requiring fixes: {len(bugs_by_file)}")

        # --------------------------------------------------
        # STEP 3: RESOLVE GITHUB MCP TOOLS FROM LIST
        # --------------------------------------------------
        tools_list = await get_github_tools()
        if not isinstance(tools_list, (list, tuple)):
            raise TypeError(
                "github_tools must be a list or tuple of MCP tools."
            )

        github_tool_map = {
            getattr(tool, "name", ""): tool
            for tool in tools_list
            if getattr(tool, "name", "")
        }

        required_tools = [
            "get_file_contents",
            "push_files",
            "get_me",
        ]

        missing_tools = [
            name for name in required_tools
            if name not in github_tool_map
        ]

        if missing_tools:
            raise ValueError(
                f"Missing GitHub MCP tools: {missing_tools}"
            )

        get_file_contents_tool = github_tool_map["get_file_contents"]
        push_files_tool = github_tool_map["push_files"]
        get_me_tool = github_tool_map["get_me"]

        print("GitHub MCP tools resolved successfully.")

        # --------------------------------------------------
        # STEP 4: INITIALIZE GROQ
        # --------------------------------------------------
        model = ChatGroq(
            model="openai/gpt-oss-20b",
            temperature=0,
            max_tokens=3500,
            reasoning_effort="low",
        )

        # --------------------------------------------------
        # STEP 5: FETCH SOURCE AND GENERATE FIXES
        # --------------------------------------------------
        file_items = list(bugs_by_file.items())

        for idx, (file_path, file_bugs) in enumerate(file_items):
            print(f"\nProcessing: {file_path}")

            try:
                source_response = await get_file_contents_tool.ainvoke({
                    "owner": repo_owner,
                    "repo": repo_name,
                    "path": file_path,
                })

                original_code = extract_github_file_content(
                    source_response
                )

                if not original_code:
                    raise ValueError(
                        "Could not extract source code from GitHub response."
                    )

                print(f"Source fetched: {len(original_code)} characters")

                compact_bugs = [
                    {
                        "line": b.get("line_number"),
                        "title": b.get("title"),
                        "severity": b.get("severity"),
                        "fix_hint": b.get("recommendation"),
                    }
                    for b in file_bugs
                ]
                bug_context = json.dumps(compact_bugs, default=str)

                prompt = f"""Fix ONLY the listed bugs in {file_path}.

ORIGINAL SOURCE CODE:
{original_code}

BUGS:
{bug_context}

RULES:
1. Return the COMPLETE corrected source file.
2. Preserve unrelated functionality and make minimal safe changes.
3. Do not invent APIs/variables or use Markdown code fences.
4. Return ONLY this exact format:

<<<CODE>>>
Complete corrected source code here
<<<END_CODE>>>

<<<SUMMARY>>>
Brief explanation of changes
<<<END_SUMMARY>>>"""

                model_response = await _invoke_fix_with_retry(
                    model,
                    prompt,
                    max_retries=3,
                )

                parsed = parse_model_response(
                    model_response,
                    file_path,
                )

                new_code = parsed["corrected_code"]
                summary = parsed["fix_summary"]

                if new_code.strip() == original_code.strip():
                    raise ValueError(
                        "Model returned unchanged source code."
                    )

                fixed_files[file_path] = new_code
                fix_summaries.append({
                    "file_path": file_path,
                    "summary": summary,
                })

                print("Fix generated successfully.")

            except Exception as exc:
                rejected_files[file_path] = str(exc)
                errors.append(f"{file_path}: {str(exc)}")
                print(f"File processing failed: {exc}")

            if idx < len(file_items) - 1:
                await asyncio.sleep(8)

        # --------------------------------------------------
        # STEP 6: VALIDATE GENERATED FILES
        # --------------------------------------------------
        print("\n========== VALIDATING FILES ==========")

        for file_path, new_code in fixed_files.items():
            try:
                if not new_code.strip():
                    raise ValueError("Generated code is empty.")

                extension = Path(file_path).suffix.lower()

                if extension == ".py":
                    ast.parse(new_code)
                elif extension in (".js", ".jsx", ".ts", ".tsx"):
                    if new_code.count("{") != new_code.count("}"):
                        raise ValueError("Unbalanced curly braces.")
                    if new_code.count("(") != new_code.count(")"):
                        raise ValueError("Unbalanced parentheses.")
                    if new_code.count("[") != new_code.count("]"):
                        raise ValueError("Unbalanced square brackets.")

                validated_files[file_path] = new_code
                print(f"Validated: {file_path}")

            except Exception as exc:
                rejected_files[file_path] = str(exc)
                errors.append(f"{file_path}: Validation failed: {exc}")

        print(f"\nValidated files: {len(validated_files)}")
        print(f"Rejected files: {len(rejected_files)}")

        # --------------------------------------------------
        # STEP 7: STOP IF NOTHING VALIDATED
        # --------------------------------------------------
        fix_summary_map = {
            item["file_path"]: item["summary"]
            for item in fix_summaries
            if isinstance(item, dict) and item.get("file_path")
        }

        if not validated_files:
            return {
                **state,
                "fixed_files": fixed_files,
                "validated_files": {},
                "rejected_files": rejected_files,
                "fix_summary": fix_summary_map,
                "fix_summaries": fix_summaries,
                "fix_errors": errors,
                "error": errors,
                "errors": errors,
                "fix_branch": branch_name,
                "current_status": "fix_validation_failed",
            }

        # --------------------------------------------------
        # STEP 8: GET AUTHENTICATED GITHUB USER
        # --------------------------------------------------
        raw_me = await get_me_tool.ainvoke({})
        unwrapped_me = _unwrap_mcp_payload(raw_me)

        if isinstance(unwrapped_me, str):
            me = json.loads(unwrapped_me)
        else:
            me = unwrapped_me

        if not isinstance(me, dict):
            raise ValueError(f"Invalid GitHub user response: {type(raw_me)}")

        fork_owner = (
            me.get("login")
            or (me.get("user") or {}).get("login")
        )

        if not fork_owner:
            raise ValueError("Could not identify GitHub user.")

        print(f"Fork owner: {fork_owner}")

        # --------------------------------------------------
        # STEP 9: PUSH VALIDATED FILES TO FORK (AUTO-FORK IF NEEDED)
        # --------------------------------------------------
        files_to_push = [
            {
                "path": file_path,
                "content": content,
            }
            for file_path, content in validated_files.items()
        ]

        try:
            push_result = await push_files_tool.ainvoke({
                "owner": fork_owner,
                "repo": repo_name,
                "branch": branch_name,
                "files": files_to_push,
                "message": "CodeOps: fix detected repository bugs",
            })
        except Exception as push_exc:
            if fork_owner.lower() != repo_owner.lower() and "404" in str(push_exc):
                fork_tool = (
                    github_tool_map.get("fork_repository")
                    or github_tool_map.get("create_fork")
                )
                if fork_tool:
                    print(f"Fork not found on {fork_owner}/{repo_name}; creating fork...")
                    await fork_tool.ainvoke({"owner": repo_owner, "repo": repo_name})
                    await asyncio.sleep(2.5)
                    push_result = await push_files_tool.ainvoke({
                        "owner": fork_owner,
                        "repo": repo_name,
                        "branch": branch_name,
                        "files": files_to_push,
                        "message": "CodeOps: fix detected repository bugs",
                    })
                else:
                    raise
            else:
                raise

        print("Push operation completed.")

        # --------------------------------------------------
        # STEP 10: RETURN UPDATED STATE
        # --------------------------------------------------
        return {
            **state,
            "fixed_files": fixed_files,
            "validated_files": validated_files,
            "rejected_files": rejected_files,
            "fix_summary": fix_summary_map,
            "fix_summaries": fix_summaries,
            "fix_errors": errors,
            "error": errors,
            "errors": errors,
            "fix_branch": branch_name,
            "fork_owner": fork_owner,
            "fork_repo": repo_name,
            "github_push_result": push_result,
            "current_status": "fixes_pushed_to_fork",
        }

    except Exception as exc:
        errors.append(str(exc))

        print("\n========== FIX NODE FAILED ==========")
        print(str(exc))
        print(traceback.format_exc())

        return {
            **state,
            "fixed_files": fixed_files,
            "validated_files": validated_files,
            "rejected_files": rejected_files,
            "fix_summaries": fix_summaries,
            "fix_errors": errors,
            "error": errors,
            "errors": errors,
            "fix_branch": branch_name,
            "current_status": "fix_bugs_failed",
        }