import argparse
import asyncio
import os
import sys
import traceback
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command
from psycopg_pool import AsyncConnectionPool

# Ensure Backend/ is on sys.path and load Backend/.env before importing nodes/models
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

load_dotenv(BACKEND_DIR / ".env")

from Node.analyze_repository_node import analyze_repository_node
from Node.classify_bugs_node import classify_bugs_node
from Node.detect_bugs_node import detect_bugs_node
from Node.explore_repository_node import explore_repository_node
from Node.fix_bugs_node import fix_bugs_node
from Node.fix_test_pr_node import create_pr_node, generate_tests_node
from Node.hitl_node import hitl_pr_approval_node, route_after_pr_approval, skip_pr_node
from Node.job_create_node import job_create_node
from Node.sent_report_node import sent_report_node
from Node.validate_url_node import validate_url_node
from Mcp.github_mcp import github_mcp_session
from State.state import CodeOpsState

DATABASE_URI = os.getenv("DATABASE_URI") or os.getenv("DATABASE_URL")


# --------------------------------------------------
# 1. CONDITIONAL ROUTERS
# --------------------------------------------------


def route_after_url_validation(state: CodeOpsState) -> str:
    status = state.get("current_status")
    errors = state.get("errors") or state.get("error") or []
    if status == "url_validated" and not errors:
        return "valid"
    return "invalid"


def route_after_exploration(state: CodeOpsState) -> str:
    if (
        state.get("current_status") == "exploration_completed"
        and state.get("repo_owner")
        and state.get("repo_name")
    ):
        return "analyze"
    return "report"


def route_after_bug_detection(state: CodeOpsState) -> str:
    bugs = state.get("bugs") or []
    status = state.get("current_status")
    if bugs and status in (
        "bug_detection_completed",
        "bug_detection_partial",
    ):
        return "classify"
    return "report"


def route_after_classification(state: CodeOpsState) -> str:
    classified_bugs = state.get("classified_bugs") or []
    if classified_bugs and state.get("current_status") == "classification_completed":
        return "fix"
    return "report"


def route_after_fixing(state: CodeOpsState) -> str:
    validated_files = state.get("validated_files") or {}
    if validated_files and state.get("current_status") == "fixes_pushed_to_fork":
        return "test"
    return "report"


def route_after_test_generation(state: CodeOpsState) -> str:
    validated_files = state.get("validated_files") or state.get("fixed_files") or {}
    if state.get("current_status") == "tests_ready" and validated_files:
        return "approve"
    return "report"


# --------------------------------------------------
# 2. BUILD WORKFLOW & COMPILE GRAPH
# --------------------------------------------------


def create_codeops_workflow() -> StateGraph:
    graph = StateGraph(CodeOpsState)

    # Validation & job initialization
    graph.add_node("validate_url", validate_url_node)
    graph.add_node("create_job", job_create_node)

    # Repository exploration & analysis
    graph.add_node("explore_repository", explore_repository_node)
    graph.add_node("analyze_repository", analyze_repository_node)

    # Bug detection & classification
    graph.add_node("detect_bugs", detect_bugs_node)
    graph.add_node("classify_bugs", classify_bugs_node)

    # Fixing & test generation
    graph.add_node("fix_bug_node", fix_bugs_node)
    graph.add_node("generate_tests", generate_tests_node)

    # Human approval, PR creation / skip, and reporting
    graph.add_node("hitl_pr_approval", hitl_pr_approval_node)
    graph.add_node("create_pr", create_pr_node)
    graph.add_node("skip_pr", skip_pr_node)
    graph.add_node("send_report", sent_report_node)

    # Entry -> URL validation -> Job creation -> Exploration
    graph.add_edge(START, "validate_url")
    graph.add_conditional_edges(
        "validate_url",
        route_after_url_validation,
        {
            "valid": "create_job",
            "invalid": END,
        },
    )
    graph.add_edge("create_job", "explore_repository")

    graph.add_conditional_edges(
        "explore_repository",
        route_after_exploration,
        {
            "analyze": "analyze_repository",
            "report": "send_report",
        },
    )

    graph.add_edge("analyze_repository", "detect_bugs")

    graph.add_conditional_edges(
        "detect_bugs",
        route_after_bug_detection,
        {
            "classify": "classify_bugs",
            "report": "send_report",
        },
    )

    graph.add_conditional_edges(
        "classify_bugs",
        route_after_classification,
        {
            "fix": "fix_bug_node",
            "report": "send_report",
        },
    )

    graph.add_conditional_edges(
        "fix_bug_node",
        route_after_fixing,
        {
            "test": "generate_tests",
            "report": "send_report",
        },
    )

    graph.add_conditional_edges(
        "generate_tests",
        route_after_test_generation,
        {
            "approve": "hitl_pr_approval",
            "report": "send_report",
        },
    )

    graph.add_conditional_edges(
        "hitl_pr_approval",
        route_after_pr_approval,
        {
            "create_pr": "create_pr",
            "skip_pr": "skip_pr",
        },
    )

    graph.add_edge("create_pr", "send_report")
    graph.add_edge("skip_pr", "send_report")
    graph.add_edge("send_report", END)

    return graph


def build_codeops_graph(checkpointer=None):
    workflow = create_codeops_workflow()
    return workflow.compile(checkpointer=checkpointer or MemorySaver())


@asynccontextmanager
async def postgres_codeops_graph():
    """Async context manager compiling the CodeOps graph with AsyncPostgresSaver."""
    if not DATABASE_URI:
        raise ValueError("DATABASE_URI / DATABASE_URL environment variable is not set.")

    # psycopg's async pool cannot run on Windows' default ProactorEventLoop.
    # Fail fast so run_pipeline can use the in-memory checkpointer immediately
    # instead of waiting for the pool timeout and dumping a noisy traceback.
    running_loop = asyncio.get_running_loop()
    if type(running_loop).__name__ == "ProactorEventLoop":
        raise RuntimeError(
            "PostgreSQL checkpointing needs a SelectorEventLoop on Windows; "
            "using in-memory checkpointing for this run."
        )

    pool = AsyncConnectionPool(
        conninfo=DATABASE_URI,
        min_size=1,
        max_size=5,
        open=False,
        timeout=10.0,
        kwargs={"autocommit": True, "connect_timeout": 5},
    )
    await pool.open(wait=True, timeout=10.0)
    try:
        checkpointer = AsyncPostgresSaver(pool)
        await checkpointer.setup()
        yield build_codeops_graph(checkpointer=checkpointer)
    finally:
        await pool.close()


# Default compiled graph (MemorySaver) for direct imports
app = build_codeops_graph()


def build_initial_state(
    repo_url: str,
    job_id: str | None = None,
    fix_branch: str = "codeops/bug-fixes",
    recipient_email: str = "",
) -> dict:
    resolved_job_id = str(job_id) if job_id else f"codeops-{uuid.uuid4().hex[:8]}"
    return {
        "job_id": resolved_job_id,
        "repo_url": str(repo_url),
        "repo_owner": "",
        "repo_name": "",
        "base_branch": "",
        "repo_tree": [],
        "repo_tools": {},
        "dependency_file_contents": {},
        "current_status": "started",
        "fork_owner": "",
        "fix_branch": str(fix_branch),
        "bugs": [],
        "classified_bugs": [],
        "fixed_files": {},
        "validated_files": {},
        "fix_summary": {},
        "fix_summaries": [],
        "repo_analysis": {},
        "diff_summary": "",
        "test_files": {},
        "test_results": [],
        "tests_passed": False,
        "retry_count": 0,
        "max_retries": 2,
        "approval_status": "pending",
        "pr_url": "",
        "report_summary": "",
        "recipient_email": recipient_email,
        "error": [],
        "errors": [],
    }


def _print_summary(result: dict) -> None:
    print("\n================ CODEOPS PIPELINE SUMMARY ================")
    print("Job ID         :", result.get("job_id"))
    print("Status         :", result.get("current_status"))
    print("Repository     :", f"{result.get('repo_owner', '')}/{result.get('repo_name', '')}".strip("/"))
    print("Detected Bugs  :", len(result.get("bugs") or []))
    print("Classified Bugs:", len(result.get("classified_bugs") or []))
    print("Fixed Files    :", list((result.get("validated_files") or {}).keys()))
    print("Test Files     :", list((result.get("test_files") or {}).keys()))
    print("Approval Status:", result.get("approval_status"))
    print("PR URL         :", result.get("pr_url") or "Not created")
    print("Email Sent     :", result.get("report_email_sent"))
    errors = result.get("errors") or result.get("error") or []
    print("Errors/Warnings:", len(errors))
    for err in errors:
        print("  -", err)
    print("==========================================================")


async def run_pipeline(
    repo_url: str,
    fix_branch: str = "codeops/bug-fixes",
    recipient_email: str = "",
    thread_id: str | None = None,
    decision: str | None = None,
    resume: bool = False,
    interactive: bool = False,
) -> dict:
    """Execute the CodeOps pipeline.

    Attempts to use PostgreSQL checkpointing; if that fails it falls back to an
    in‑memory graph implementation. Handles HITL interruptions and prints a
    summary at the end.
    """
    initial_state = build_initial_state(
        repo_url=repo_url,
        job_id=thread_id,
        fix_branch=fix_branch,
        recipient_email=recipient_email,
    )
    config = {"configurable": {"thread_id": initial_state["job_id"]}}

    try:
        # Primary attempt: PostgreSQL checkpointing
        try:
            # Enter the checkpointer first: if PostgreSQL is unavailable we fail
            # before opening an expensive GitHub MCP session.
            async with postgres_codeops_graph() as graph_app, github_mcp_session():
                result = await _run_graph(
                    graph_app, initial_state, config, resume, decision, interactive
                )
        except Exception as exc:
            # Fallback to in‑memory graph if DB is unavailable
            print("Postgres backend unavailable; using in-memory checkpointer:", exc)
            async with github_mcp_session():
                graph_app = build_codeops_graph()
                result = await _run_graph(
                    graph_app, initial_state, config, resume, decision, interactive
                )

        _print_summary(result)
        return result
    except Exception as exc:
        traceback.print_exc()
        print("Error running pipeline:", exc)
        raise

async def resume_after_approval(state: dict, decision: str) -> dict:
    """Resume the pipeline after a HITL decision.

    The API stores the interrupted state in memory, so instead of trying to
    resume a checkpoint that only lived inside the original request, we run the
    remaining nodes (PR creation / skip + report) against the stored state.
    """
    normalized = str(decision or "").strip().lower()
    approved = normalized in {"approve", "approved"}
    approval_status = "approved" if approved else "rejected"

    base_state = {
        **state,
        "approval_status": approval_status,
        "current_status": f"pr_{approval_status}",
    }
    # The interrupt payload is only meaningful while the run is paused.
    base_state.pop("__interrupt__", None)

    async with github_mcp_session():
        if approved:
            update = await create_pr_node(base_state)
        else:
            update = skip_pr_node(base_state)

        # Nodes intentionally return partial LangGraph updates. When called
        # directly we must merge them into the stored state ourselves.
        result = {**base_state, **(update or {})}
        result = await sent_report_node(result)

    result = dict(result)
    result.pop("__interrupt__", None)
    return result


def _prompt_for_decision(interactive: bool) -> str | None:
    """Ask for an approval decision only in an interactive CLI session."""
    if not interactive or not sys.stdin or not sys.stdin.isatty():
        return None
    try:
        value = input("\nApprove PR creation? (approve/reject): ").strip().lower()
    except EOFError:
        return None
    return value if value in {"approve", "reject"} else None


async def _run_graph(
    graph_app, initial_state, config, resume, decision, interactive: bool = False
):
    """Run the provided graph app handling HITL loops.

    Returns the final result dictionary. In API/non-interactive mode a pending
    interrupt is returned to the caller instead of blocking on stdin.
    """
    if resume:
        if decision is None:
            decision = _prompt_for_decision(interactive)
        if decision is None:
            raise ValueError(
                "A decision ('approve' or 'reject') is required to resume a paused run."
            )
        result = await graph_app.ainvoke(Command(resume={"approved": decision}), config=config)
    else:
        result = await graph_app.ainvoke(initial_state, config=config)

    # HITL interrupt handling loop
    while "__interrupt__" in result:
        interrupts = result["__interrupt__"]
        print("\n========== HITL APPROVAL REQUIRED ===========")
        for item in interrupts:
            print(getattr(item, "value", item))
        chosen = decision
        if chosen is None:
            chosen = _prompt_for_decision(interactive)
        if chosen is None:
            print(
                "\nNon-interactive session detected at HITL checkpoint. "
                f"Paused at thread_id='{initial_state['job_id']}'. "
                "Approve or reject through the API, or re-run with "
                f"--thread-id {initial_state['job_id']} --resume --decision approve (or reject)."
            )
            break
        result = await graph_app.ainvoke(Command(resume={"approved": chosen}), config=config)
    return result

def main():
    parser = argparse.ArgumentParser(description="Run the CodeOps LangGraph pipeline.")
    parser.add_argument(
        "--repo-url",
        default="https://github.com/Warishayat/Ecommerce-Backend-with-Node-Express.git",
        help="Target GitHub repository HTTPS URL",
    )
    parser.add_argument(
        "--branch",
        default="codeops/bug-fixes",
        help="Target fix branch name",
    )
    parser.add_argument(
        "--email",
        default="",
        help="Recipient email for final pipeline report",
    )
    parser.add_argument(
        "--thread-id",
        default=None,
        help="Optional thread_id / job_id for Postgres checkpointing",
    )
    parser.add_argument(
        "--decision",
        choices=["approve", "reject"],
        default=None,
        help="Optional HITL decision for non-interactive execution",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume an existing paused HITL checkpoint for --thread-id",
    )
    args = parser.parse_args()

    asyncio.run(
        run_pipeline(
            repo_url=args.repo_url,
            fix_branch=args.branch,
            recipient_email=args.email,
            thread_id=args.thread_id,
            decision=args.decision,
            resume=args.resume,
            interactive=True,
        )
    )


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    main()
