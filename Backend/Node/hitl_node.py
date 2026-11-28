from typing import Any, Literal

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from State.state import CodeOpsState

def _parse_approval_decision(decision: Any, fallback_branch: str) -> tuple[bool, str]:
    if isinstance(decision, dict):
        raw_approved = decision.get("approved", decision.get("status", False))
        if isinstance(raw_approved, bool):
            is_approved = raw_approved
        elif isinstance(raw_approved, (int, float)):
            is_approved = raw_approved == 1
        else:
            is_approved = str(raw_approved).strip().lower() in {
                "approved",
                "approve",
                "yes",
                "y",
                "true",
                "1",
            }

        raw_branch = decision.get("fix_branch")
        updated_branch = (
            raw_branch.strip()
            if isinstance(raw_branch, str) and raw_branch.strip()
            else fallback_branch
        )
        return is_approved, updated_branch

    if isinstance(decision, bool):
        return decision, fallback_branch

    normalized = str(decision or "").strip().lower()
    is_approved = normalized in {"approved", "approve", "yes", "y", "true", "1"}
    return is_approved, fallback_branch


def hitl_pr_approval_node(state: CodeOpsState) -> dict[str, Any]:
    """Pause execution before PR creation and wait for human approval."""
    current_branch = (state.get("fix_branch") or "codeops/bug-fixes").strip()
    validated_files = state.get("validated_files") or state.get("fixed_files") or {}
    test_files = state.get("test_files") or {}

    decision = interrupt(
        {
            "checkpoint": "pr_creation",
            "message": "Do you want to create this pull request? (approve / reject)",
            "repo_owner": state.get("repo_owner", ""),
            "repo_name": state.get("repo_name", ""),
            "fork_owner": state.get("fork_owner", ""),
            "fix_branch": current_branch,
            "base_branch": state.get("base_branch", "main"),
            "fixed_files": list(validated_files.keys()) if isinstance(validated_files, dict) else [],
            "test_files": list(test_files.keys()) if isinstance(test_files, dict) else [],
            "diff_summary": state.get("diff_summary", ""),
            "fix_summary": state.get("fix_summary", {}),
            "tests_passed": state.get("tests_passed", bool(test_files)),
        }
    )

    is_approved, updated_branch = _parse_approval_decision(decision, current_branch)
    status = "approved" if is_approved else "rejected"

    print(f"\n========== HITL PR APPROVAL: {status.upper()} ==========")

    return {
        "approval_status": status,
        "fix_branch": updated_branch,
        "current_status": f"pr_{status}",
    }


def route_after_pr_approval(state: CodeOpsState) -> Literal["create_pr", "skip_pr"]:
    return "create_pr" if state.get("approval_status") == "approved" else "skip_pr"


def skip_pr_node(state: CodeOpsState) -> dict[str, Any]:
    print("\n========== PR SKIPPED BY USER ==========")
    existing_errors = list(state.get("errors") or [])
    return {
        "current_status": "pr_skipped_by_user",
        "pr_url": state.get("pr_url") or "",
        "report_summary": (
            state.get("report_summary")
            or "Pull request creation was skipped because the user rejected the HITL prompt."
        ),
        "errors": existing_errors,
    }