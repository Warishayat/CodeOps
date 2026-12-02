import asyncio
import ast
import json
import re
import traceback
from pathlib import Path
from typing import Any
from langchain_groq import ChatGroq
import os
from dotenv import load_dotenv
from State.state import CodeOpsState
from Mcp.github_mcp import get_github_tools


load_dotenv()

GROQ_API_KEY = os.getenv("GROQ_API_KEY")

# --------------------------------------------------
# 1. RESPONSE HELPERS
# --------------------------------------------------

def _strip_fences(text: str) -> str:
    cleaned = text.strip()

    if cleaned.startswith("```"):
        lines = cleaned.splitlines()

        if len(lines) >= 2:
            cleaned = "\n".join(
                lines[1:-1] if lines[-1].strip() == "```"
                else lines[1:]
            ).strip()

    return cleaned


def _parse_test_response(response: Any, target_file: str) -> dict[str, str]:
    response_text = (
        response.content
        if hasattr(response, "content")
        else str(response)
    )

    if not isinstance(response_text, str) or not response_text.strip():
        raise ValueError(f"{target_file}: Empty test response.")

    test_start = "<<<TEST_CODE>>>"
    test_end = "<<<END_TEST_CODE>>>"
    notes_start = "<<<TEST_NOTES>>>"
    notes_end = "<<<END_TEST_NOTES>>>"

    test_code = ""

    if test_start in response_text and test_end in response_text:
        start = response_text.index(test_start) + len(test_start)
        end = response_text.index(test_end)

        if end > start:
            test_code = _strip_fences(response_text[start:end])

    if not test_code:
        test_code = _strip_fences(response_text)

    if not test_code:
        raise ValueError(f"{target_file}: Generated test code is empty.")

    notes = ""

    if notes_start in response_text and notes_end in response_text:
        start = response_text.index(notes_start) + len(notes_start)
        end = response_text.index(notes_end)

        if end > start:
            notes = _strip_fences(response_text[start:end])

    return {
        "test_code": test_code,
        "test_notes": notes,
    }


def _build_test_file_path(source_file_path: str) -> str:
    p = Path(source_file_path)
    ext = p.suffix.lower()
    stem = p.stem

    if ext == ".py":
        return f"tests/test_{stem}.py"

    if ext in (".js", ".jsx", ".ts", ".tsx"):
        return f"tests/{stem}.test{ext}"

    if ext == ".go":
        return f"tests/{stem}_test.go"

    if ext == ".rs":
        return f"tests/{stem}_test.rs"

    return f"tests/test_{stem}{ext or '.txt'}"


def _validate_test_syntax(test_path: str, test_code: str) -> None:
    if not test_code.strip():
        raise ValueError("Generated test code is empty.")

    ext = Path(test_path).suffix.lower()

    if ext == ".py":
        ast.parse(test_code)

    elif ext in (".js", ".jsx", ".ts", ".tsx"):
        if test_code.count("{") != test_code.count("}"):
            raise ValueError("Unbalanced curly braces.")

        if test_code.count("(") != test_code.count(")"):
            raise ValueError("Unbalanced parentheses.")

        if test_code.count("[") != test_code.count("]"):
            raise ValueError("Unbalanced brackets.")


# --------------------------------------------------
# 2. MODEL RETRY
# --------------------------------------------------

def _is_daily_limit_msg(msg: str) -> bool:
    low = msg.lower()
    return "tokens per day" in low or "(tpd)" in low


async def _invoke_model_with_retry(
    model: Any,
    prompt: str,
    max_retries: int = 4
) -> Any:

    for attempt in range(1, max_retries + 1):

        try:
            return await model.ainvoke(prompt)

        except Exception as exc:

            msg = str(exc)
            msg_low = msg.lower()

            if _is_daily_limit_msg(msg_low):
                raise

            is_rate_limit = any(
                marker in msg_low
                for marker in [
                    "429",
                    "rate_limit_exceeded",
                    "rate limit",
                    "tokens per minute",
                ]
            )

            if not is_rate_limit or attempt == max_retries:
                raise

            match = re.search(
                r"try again in\s+([0-9]+(?:\.[0-9]+)?)\s*s",
                msg,
                re.IGNORECASE,
            )

            wait_sec = (
                float(match.group(1)) + 1.5
                if match
                else min(45.0, 6.0 * attempt)
            )

            print(
                f"Rate limit hit. Attempt {attempt}/{max_retries}. "
                f"Waiting {wait_sec:.1f}s..."
            )

            await asyncio.sleep(wait_sec)


# --------------------------------------------------
# 3. MCP RESPONSE HELPERS
# --------------------------------------------------

def _extract_dict_from_mcp_result(raw: Any) -> dict[str, Any]:

    if isinstance(raw, dict):
        return raw

    if isinstance(raw, str):

        stripped = raw.strip()

        if stripped.startswith("{"):
            try:
                parsed = json.loads(stripped)

                if isinstance(parsed, dict):
                    return parsed

            except json.JSONDecodeError:
                pass

        return {}

    if isinstance(raw, list):

        for item in raw:

            if isinstance(item, dict):

                if any(
                    key in item
                    for key in [
                        "html_url",
                        "url",
                        "number",
                        "login",
                        "default_branch",
                        "name",
                    ]
                ):
                    return item

                text_value = item.get("text")

                if isinstance(text_value, str):
                    found = _extract_dict_from_mcp_result(text_value)

                    if found:
                        return found

    if hasattr(raw, "content"):
        return _extract_dict_from_mcp_result(raw.content)

    return {}


def _mcp_result_failed(result: Any) -> bool:

    if result is None:
        return True

    serialized = (
        result if isinstance(result, str)
        else json.dumps(result, default=str)
    ).lower()

    failure_markers = [
        "failed to",
        "validation failed",
        "resource not accessible",
        "unprocessable entity",
        "bad credentials",
        "not found",
        "iserror",
    ]

    if any(marker in serialized for marker in failure_markers):
        return True

    parsed = _extract_dict_from_mcp_result(result)

    if parsed.get("isError") is True:
        return True

    if parsed.get("error"):
        return True

    return False


def _extract_pr_url(pr_result: Any) -> str:

    parsed = _extract_dict_from_mcp_result(pr_result)

    for key in ("html_url", "url", "pr_url", "pull_request_url"):

        value = parsed.get(key)

        if isinstance(value, str) and value.startswith("https://github.com/"):
            return value

    serialized = (
        pr_result if isinstance(pr_result, str)
        else json.dumps(pr_result, default=str)
    )

    match = re.search(
        r"https://github\.com/[^\s\"'<>]+/pull/\d+",
        serialized,
    )

    return match.group(0) if match else ""


# --------------------------------------------------
# 4. BRANCH & FORK HELPERS
# --------------------------------------------------

async def _resolve_base_branch(
    state: dict[str, Any],
    tool_map: dict[str, Any],
    repo_owner: str,
    repo_name: str,
) -> str:

    explicit = state.get("base_branch")

    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()

    repo_tool = (
        tool_map.get("get_repository")
        or tool_map.get("get_repo")
    )

    if repo_tool:

        try:
            result = await repo_tool.ainvoke({
                "owner": repo_owner,
                "repo": repo_name,
            })

            repo_data = _extract_dict_from_mcp_result(result)

            default_branch = repo_data.get("default_branch")

            if isinstance(default_branch, str) and default_branch.strip():
                return default_branch.strip()

            raw_text = (
                result if isinstance(result, str)
                else json.dumps(result, default=str)
            )
            match = re.search(r'"default_branch"\s*:\s*"([^"]+)"', raw_text)
            if match and match.group(1).strip():
                return match.group(1).strip()

        except Exception as exc:
            print(f"Warning: Could not resolve default branch from repo metadata: {exc}")

    branches_tool = (
        tool_map.get("list_branches")
        or tool_map.get("get_branch")
    )

    if branches_tool:
        try:
            res = await branches_tool.ainvoke({
                "owner": repo_owner,
                "repo": repo_name,
            })
            raw_text = (
                res if isinstance(res, str)
                else json.dumps(res, default=str)
            )
            for candidate in ("main", "master"):
                if re.search(rf'"name"\s*:\s*"{candidate}"', raw_text):
                    return candidate
            first_match = re.search(r'"name"\s*:\s*"([^"]+)"', raw_text)
            if first_match and first_match.group(1).strip():
                return first_match.group(1).strip()
        except Exception as exc:
            print(f"Warning: Could not list branches for {repo_owner}/{repo_name}: {exc}")

    print("Warning: Defaulting base branch to 'main'.")
    return "main"


async def _verify_fork_branch(
    tool_map: dict[str, Any],
    fork_owner: str,
    repo_name: str,
    branch_name: str,
) -> None:

    branch_tool = (
        tool_map.get("get_branch")
        or tool_map.get("get_branch_details")
    )

    if not branch_tool:
        print(
            "Warning: get_branch tool not found; skipping explicit fork branch check."
        )
        return

    try:
        result = await branch_tool.ainvoke({
            "owner": fork_owner,
            "repo": repo_name,
            "branch": branch_name,
        })

        if _mcp_result_failed(result):
            print(
                f"Warning: Fork branch check returned non-OK for "
                f"{fork_owner}/{repo_name}@{branch_name}: {result}"
            )
    except Exception as exc:
        print(
            f"Warning: Fork branch check raised an error for "
            f"{fork_owner}/{repo_name}@{branch_name}: {exc}"
        )


def _build_head_ref(
    fork_owner: str,
    branch_name: str,
    repo_owner: str,
) -> str:

    clean_branch = branch_name.strip()

    if not fork_owner or not clean_branch:
        raise ValueError("Fork owner or branch name is missing.")

    # PR from another user's fork
    if fork_owner.lower() != repo_owner.lower():
        return f"{fork_owner}:{clean_branch}"

    # Same repository
    return clean_branch


async def _ensure_fork_exists(
    tool_map: dict[str, Any],
    repo_owner: str,
    repo_name: str,
    fork_owner: str,
) -> str:
    if fork_owner.lower() == repo_owner.lower():
        return fork_owner

    fork_tool = (
        tool_map.get("fork_repository")
        or tool_map.get("create_fork")
    )
    if not fork_tool:
        return fork_owner

    try:
        res = await fork_tool.ainvoke({
            "owner": repo_owner,
            "repo": repo_name,
        })
        if not _mcp_result_failed(res):
            parsed = _extract_dict_from_mcp_result(res)
            owner_obj = parsed.get("owner") if isinstance(parsed.get("owner"), dict) else {}
            resolved_owner = (
                owner_obj.get("login")
                or parsed.get("fork_owner")
                or fork_owner
            ).strip()
            await asyncio.sleep(2.5)
            return resolved_owner or fork_owner
    except Exception as exc:
        print(f"Warning: Auto-fork attempt failed: {exc}")

    return fork_owner


async def _try_push_files(
    push_files_tool: Any,
    target_owner: str,
    repo_name: str,
    branch_name: str,
    files_payload: list[dict[str, str]],
    commit_message: str,
) -> tuple[bool, Any, str]:
    try:
        res = await push_files_tool.ainvoke({
            "owner": target_owner,
            "repo": repo_name,
            "branch": branch_name,
            "files": files_payload,
            "message": commit_message,
        })
        if _mcp_result_failed(res):
            return False, res, f"push_files failed on {target_owner}/{repo_name}: {res}"
        return True, res, ""
    except Exception as exc:
        return False, None, f"push_files exception on {target_owner}/{repo_name}: {exc}"


# --------------------------------------------------
# 5. MAIN NODES (TEST GENERATION & PR CREATION)
# --------------------------------------------------

async def generate_tests_node(state: dict[str, Any]) -> dict[str, Any]:

    print("\n========== GENERATE TESTS NODE STARTED ==========")

    test_files = {}
    test_results = []
    errors = list(state.get("fix_errors") or state.get("error") or [])

    repo_owner = (state.get("repo_owner") or "").strip()
    repo_name = (state.get("repo_name") or "").strip()
    fork_owner = (state.get("fork_owner") or "").strip()
    branch_name = (
        state.get("fix_branch") or "codeops/bug-fixes"
    ).strip()

    validated_files = (
        state.get("validated_files")
        or state.get("fixed_files")
        or {}
    )

    fix_summaries = state.get("fix_summaries") or []
    classified_bugs = (
        state.get("classified_bugs")
        or state.get("bugs")
        or []
    )

    try:

        # --------------------------------------------------
        # STEP 1: VALIDATE STATE
        # --------------------------------------------------

        if not repo_owner or not repo_name:
            raise ValueError("Repository owner/name missing in state.")

        if not isinstance(validated_files, dict) or not validated_files:
            raise ValueError("No validated files available.")

        # --------------------------------------------------
        # STEP 2: GITHUB MCP TOOLS
        # --------------------------------------------------

        tools_ref = await get_github_tools()

        if not isinstance(tools_ref, (list, tuple)):
            raise TypeError("github_tools must be a list or tuple.")

        github_tool_map = {
            tool.name: tool
            for tool in tools_ref
            if getattr(tool, "name", None)
        }

        push_files_tool = github_tool_map.get("push_files")
        get_me_tool = github_tool_map.get("get_me")

        if not push_files_tool:
            raise ValueError("GitHub push_files tool is missing.")

        # Get authenticated GitHub account
        if not fork_owner and get_me_tool:

            try:
                me_result = await get_me_tool.ainvoke({})
                me_data = _extract_dict_from_mcp_result(me_result)
                fork_owner = (
                    me_data.get("login")
                    or (me_data.get("user") or {}).get("login")
                    or ""
                ).strip()
            except Exception as exc:
                print(f"Warning: Could not fetch authenticated user via get_me: {exc}")

        if not fork_owner:
            fork_owner = repo_owner

        base_branch = await _resolve_base_branch(
            state,
            github_tool_map,
            repo_owner,
            repo_name,
        )

        # --------------------------------------------------
        # STEP 3: GENERATE TESTS
        # --------------------------------------------------


        test_model = globals().get("Test_Model") or ChatGroq(
            model="openai/gpt-oss-20b",
            temperature=0,
            max_tokens=3500,
            reasoning_effort="low",
            api_key=GROQ_API_KEY
        )

        summary_by_file = {
            item.get("file_path"): item.get("summary", "")
            for item in fix_summaries
            if isinstance(item, dict) and item.get("file_path")
        }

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

        validated_items = list(validated_files.items())

        print(f"Generating tests for {len(validated_items)} validated files...")

        for idx, (file_path, fixed_code) in enumerate(validated_items):

            test_path = _build_test_file_path(file_path)

            print(f"\nGenerating tests: {file_path} -> {test_path}")

            try:

                compact_bugs = [
                    {
                        "line": bug.get("line_number"),
                        "title": bug.get("title"),
                        "severity": bug.get("severity"),
                        "fix_hint": bug.get("recommendation"),
                    }
                    for bug in bugs_by_file.get(file_path, [])
                ]

                prompt = f"""
You are a senior QA and software engineer.

Generate concise, runnable unit tests for the fixed source code.

SOURCE FILE:
{file_path}

TEST FILE:
{test_path}

FIXED SOURCE CODE:
{fixed_code}

FIX SUMMARY:
{summary_by_file.get(file_path, "Bug fixes applied.")}

RELATED BUGS:
{json.dumps(compact_bugs, default=str)}

RULES:
1. Cover normal cases, edge cases and fixed bugs.
2. Tests must be deterministic.
3. Do not use Markdown code fences.
4. Return exactly this format:

<<<TEST_CODE>>>
Complete test file code
<<<END_TEST_CODE>>>

<<<TEST_NOTES>>>
Short explanation of tests
<<<END_TEST_NOTES>>>
"""

                response = await _invoke_model_with_retry(
                    test_model,
                    prompt,
                )

                parsed = _parse_test_response(response, file_path)

                test_code = parsed["test_code"]

                _validate_test_syntax(test_path, test_code)

                test_files[test_path] = test_code

                test_results.append({
                    "source_file": file_path,
                    "test_file": test_path,
                    "status": "generated_and_syntax_valid",
                    "notes": parsed["test_notes"],
                })

                print(f"Test suite valid: {test_path}")

            except Exception as exc:

                error_message = (
                    f"Test generation failed for {file_path}: {exc}"
                )

                errors.append(error_message)

                test_results.append({
                    "source_file": file_path,
                    "test_file": test_path,
                    "status": "failed",
                    "error": str(exc),
                })

                print(error_message)

                if _is_daily_limit_msg(str(exc)):
                    print("Daily token limit (TPD) hit; stopping remaining test generation.")
                    break

            if idx < len(validated_items) - 1:
                await asyncio.sleep(4)

        # --------------------------------------------------
        # STEP 4: ENSURE FORK & PUSH TEST FILES
        # --------------------------------------------------

        test_push_result = None
        files_pushed = False

        if test_files:

            test_payload = [
                {
                    "path": path,
                    "content": content,
                }
                for path, content in test_files.items()
            ]

            pushed_ok, test_push_result, push_err = await _try_push_files(
                push_files_tool,
                fork_owner,
                repo_name,
                branch_name,
                test_payload,
                "CodeOps: add unit tests for bug fixes",
            )

            if not pushed_ok and "404" in push_err and fork_owner.lower() != repo_owner.lower():
                print(f"Fork not found on {fork_owner}/{repo_name}; attempting fork from {repo_owner}/{repo_name}...")
                fork_owner = await _ensure_fork_exists(
                    github_tool_map,
                    repo_owner,
                    repo_name,
                    fork_owner,
                )
                pushed_ok, test_push_result, push_err = await _try_push_files(
                    push_files_tool,
                    fork_owner,
                    repo_name,
                    branch_name,
                    test_payload,
                    "CodeOps: add unit tests for bug fixes",
                )

            if not pushed_ok and fork_owner.lower() != repo_owner.lower():
                print(
                    f"Warning: {push_err}. Retrying test push on {repo_owner}/{repo_name}..."
                )
                pushed_ok_alt, test_push_result_alt, push_err_alt = await _try_push_files(
                    push_files_tool,
                    repo_owner,
                    repo_name,
                    branch_name,
                    test_payload,
                    "CodeOps: add unit tests for bug fixes",
                )
                if pushed_ok_alt:
                    fork_owner = repo_owner
                    test_push_result = test_push_result_alt
                    pushed_ok = True
                else:
                    print(f"Warning: {push_err_alt}")

            if pushed_ok:
                files_pushed = True
                print(
                    f"Pushed {len(test_files)} test file(s) to "
                    f"{fork_owner}/{repo_name}@{branch_name}"
                )
            else:
                warn_msg = (
                    f"Warning: Could not push branch '{branch_name}' to "
                    f"{fork_owner}/{repo_name} or {repo_owner}/{repo_name}. "
                    f"Last error: {push_err}"
                )
                print(warn_msg)
                errors.append(warn_msg)
                test_files = {}

        # --------------------------------------------------
        # STEP 5: VERIFY FORK BRANCH & RETURN TEST STATE
        # --------------------------------------------------

        if files_pushed:
            await _verify_fork_branch(
                github_tool_map,
                fork_owner,
                repo_name,
                branch_name,
            )

        fixes_were_pushed = bool(state.get("github_push_result")) or (
            state.get("current_status") == "fixes_pushed_to_fork"
        )
        branch_ready = files_pushed or fixes_were_pushed

        if not branch_ready:
            skip_msg = (
                f"Branch '{branch_name}' could not be pushed."
            )
            print(skip_msg)
            errors.append(skip_msg)

        tests_passed = bool(test_files) and all(
            item.get("status") == "generated_and_syntax_valid"
            for item in test_results
        )

        return {
            **state,
            "fork_owner": fork_owner,
            "base_branch": base_branch,
            "test_files": test_files,
            "test_results": test_results,
            "tests_passed": tests_passed,
            "test_push_result": test_push_result,
            "fix_errors": errors,
            "error": errors,
            "errors": errors,
            "current_status": "tests_ready" if branch_ready else "tests_push_failed",
        }

    except Exception as exc:

        error_message = str(exc)
        errors.append(error_message)

        print("\n========== GENERATE TESTS NODE FAILED ==========")
        print(error_message)
        print(traceback.format_exc())

        return {
            **state,
            "fork_owner": fork_owner,
            "test_files": test_files,
            "test_results": test_results,
            "tests_passed": False,
            "fix_errors": errors,
            "error": errors,
            "errors": errors,
            "current_status": "test_generation_failed",
        }


async def create_pr_node(state: dict[str, Any]) -> dict[str, Any]:
    """Create the GitHub Pull Request after HITL approval."""
    print("\n========== CREATE PR NODE STARTED ==========")

    errors = list(state.get("fix_errors") or state.get("error") or [])
    repo_owner = (state.get("repo_owner") or "").strip()
    repo_name = (state.get("repo_name") or "").strip()
    fork_owner = (state.get("fork_owner") or repo_owner).strip()
    branch_name = (state.get("fix_branch") or "codeops/bug-fixes").strip()
    base_branch = (state.get("base_branch") or "main").strip()
    validated_files = state.get("validated_files") or state.get("fixed_files") or {}
    test_files = state.get("test_files") or {}
    fix_summaries = state.get("fix_summaries") or []

    try:
        if not repo_owner or not repo_name:
            raise ValueError("Repository owner/name missing in state.")

        if not isinstance(validated_files, dict) or not validated_files:
            raise ValueError("No validated files available for PR.")

        tools_ref = await get_github_tools()
        github_tool_map = {
            tool.name: tool
            for tool in tools_ref
            if getattr(tool, "name", None)
        }
        create_pr_tool = (
            github_tool_map.get("create_pull_request")
            or github_tool_map.get("create_pr")
        )
        if not create_pr_tool:
            raise ValueError("GitHub create_pull_request tool is missing.")

        head_ref = _build_head_ref(
            fork_owner,
            branch_name,
            repo_owner,
        )

        print("\n========== PR DEBUG ==========")
        print("Original repository:", f"{repo_owner}/{repo_name}")
        print("Fork repository:", f"{fork_owner}/{repo_name}")
        print("Head:", head_ref)
        print("Base:", base_branch)
        print("==============================")

        fixed_list_md = "\n".join(
            f"- `{path}`"
            for path in validated_files.keys()
        )

        tests_list_md = (
            "\n".join(f"- `{path}`" for path in test_files.keys())
            if test_files
            else "- No test files generated"
        )

        summaries_md = "\n".join(
            f"- **{item.get('file_path')}**: "
            f"{item.get('summary', 'Fixed')}"
            for item in fix_summaries
            if isinstance(item, dict)
        ) or "- Automated bug fixes applied."

        pr_title = (
            f"CodeOps: Fix {len(validated_files)} file(s) & add tests"
        )

        pr_body = (
            "## Automated Bug Fix & Test Summary\n\n"
            f"### Fixed Files\n{fixed_list_md}\n\n"
            f"### Generated Test Files\n{tests_list_md}\n\n"
            f"### Fix Notes\n{summaries_md}\n"
        )

        pr_result = await create_pr_tool.ainvoke({
            "owner": repo_owner,
            "repo": repo_name,
            "title": pr_title,
            "body": pr_body,
            "head": head_ref,
            "base": base_branch,
        })

        if _mcp_result_failed(pr_result):
            raise RuntimeError(
                f"Pull request creation failed: {pr_result}"
            )

        pr_url = _extract_pr_url(pr_result)

        if not pr_url:
            raise RuntimeError(
                f"PR response received, but URL could not be extracted: "
                f"{pr_result}"
            )

        print(f"\nPull request created successfully: {pr_url}")

        return {
            **state,
            "fork_owner": fork_owner,
            "base_branch": base_branch,
            "pr_result": pr_result,
            "pr_url": pr_url,
            "fix_errors": errors,
            "error": errors,
            "errors": errors,
            "current_status": "pr_created",
        }

    except Exception as exc:
        error_message = str(exc)
        errors.append(error_message)

        print("\n========== CREATE PR NODE FAILED ==========")
        print(error_message)
        print(traceback.format_exc())

        return {
            **state,
            "fork_owner": fork_owner,
            "base_branch": base_branch,
            "pr_errors": [error_message],
            "fix_errors": errors,
            "error": errors,
            "errors": errors,
            "current_status": "create_pr_failed",
        }


async def fix_test_pr_node(state: dict[str, Any]) -> dict[str, Any]:
    """Combined test generation + PR creation node (kept for compatibility)."""
    test_state = await generate_tests_node(state)
    if test_state.get("current_status") != "tests_ready":
        return test_state
    return await create_pr_node(test_state)