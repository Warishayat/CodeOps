from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from Node.analyze_repository_node import analyze_repository_node
from Node.explore_repository_node import explore_repository_node
from Node.detect_bugs_node import detect_bugs_node
from Node.classify_bugs_node import classify_bugs_node
from Node.fix_test_pr_node import fix_test_pr_node
from Node.fix_bugs_node import fix_bugs_node
from Node.hitl_node import hitl_pr_approval_node,skip_pr_node,route_after_pr_approval
from Node.sent_report_node import sent_report_node
from State.state import CodeOpsState
from psycopg_pool import ConnectionPool
from dotenv import load_dotenv
import os

load_dotenv()

DATABASE_URI = os.getenv("DATABASE_URI")

if not DATABASE_URI:
    raise ValueError("DATABASE_URI environment variable is not set.")

def create_checkpointer_pool() -> ConnectionPool:
    try:
        pool = ConnectionPool(
                conninfo=DATABASE_URI,
                min_size=1,
                max_size=5,
                open=False,
                kwargs={"autocommit": True},
            )
        pool.open()
        return pool
    except Exception as e:
        return str(e)

def route_after_bug_detection(state):
    try:
        bugs = state.get("bugs") or []
        status = state.get("current_status")
        
        if bugs and status in [
            "bug_detection_completed",
            "bug_detection_partial",
            ]:
            return "classify"
        
        return "report"
    except Exception as e:
        return str(e)


def route_after_classification(state):
    classified_bugs = state.get("classified_bugs") or []

    if classified_bugs:
        return "fix"

    return "report"


def route_after_fixing(state):
    try:
        fixed_files = (
            state.get("validated_files")
            or state.get("fixed_files")
            or {}
        )

        if fixed_files:
            return "test"

        return "report"
    except Exception as e:
        return str(e)


# --------------------------------------------------
# 2. BUILD GRAPH
# --------------------------------------------------

def build_codeops_graph(pool:ConnectionPool | None=None):
    active_pool = pool or create_checkpointer_pool()
    checkpointer = PostgresSaver(active_pool)
    checkpointer.setup()

    graph = StateGraph(CodeOpsState)

    # Repository
    graph.add_node("explore_repository", explore_repository_node)
    graph.add_node("analyze_repository", analyze_repository_node)

    # Bug detection and classification
    graph.add_node("detect_bugs", detect_bugs_node)
    graph.add_node("classify_bugs", classify_bugs_node)

    # Fixing
    graph.add_node("fix_bug_node", fix_bugs_node)

    # Testing and PR preparation
    graph.add_node("fix_test_and_pr", fix_test_pr_node)

    # Human approval, skip, and reporting
    graph.add_node("hitl_pr_approval", hitl_pr_approval_node)
    graph.add_node("skip_pr", skip_pr_node)
    graph.add_node("send_report", sent_report_node)

    # --------------------------------------------------
    # 3. MAIN WORKFLOW
    # --------------------------------------------------
    graph.add_edge(START, "explore_repository")
    graph.add_edge("explore_repository", "analyze_repository")
    graph.add_edge("analyze_repository", "detect_bugs")

    # --------------------------------------------------
    # 4. CONDITIONAL BUG DETECTION
    # --------------------------------------------------
    graph.add_conditional_edges(
        "detect_bugs",
        route_after_bug_detection,
        {
            "classify": "classify_bugs",
            "report": "send_report",
        },
    )

    # --------------------------------------------------
    # 5. CONDITIONAL CLASSIFICATION
    # --------------------------------------------------
    graph.add_conditional_edges(
        "classify_bugs",
        route_after_classification,
        {
            "fix": "fix_bug_node",
            "report": "send_report",
        },
    )

    # --------------------------------------------------
    # 6. CONDITIONAL FIXING
    # --------------------------------------------------
    graph.add_conditional_edges(
        "fix_bug_node",
        route_after_fixing,
        {
            "test": "fix_test_and_pr",
            "report": "send_report",
        },
    )

    # --------------------------------------------------
    # 7. HUMAN APPROVAL
    # --------------------------------------------------
    graph.add_edge("fix_test_and_pr", "hitl_pr_approval")

    graph.add_conditional_edges(
        "hitl_pr_approval",
        route_after_pr_approval,
        {
            "create_pr": "send_report",
            "skip_pr": "skip_pr",
        },
    )

    # --------------------------------------------------
    # 8. REPORTING
    # --------------------------------------------------
    graph.add_edge("skip_pr", "send_report")
    graph.add_edge("send_report", END)

    return graph.compile(checkpointer=checkpointer)


# --------------------------------------------------
# 9. COMPILE GRAPH
# --------------------------------------------------
app = build_codeops_graph()

print("CodeOps graph compiled successfully.")