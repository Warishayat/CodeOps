from typing import Any, Dict, Set

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from Graph.graph import resume_after_approval
from Routes.pipeline import _RUN_STORE

router = APIRouter(prefix="/hitl", tags=["HITL"])

# Runs whose approval is currently being processed (avoids duplicate PRs when
# the button is clicked more than once or from multiple tabs).
_DECISIONS_IN_PROGRESS: Set[str] = set()

_DECIDED_STATUSES = {"approve", "approved", "reject", "rejected"}
_FINISHED_STATUSES = {
    "pr_created",
    "pr_rejected",
    "pr_skipped_by_user",
    "create_pr_failed",
    "report_sent",
    "report_failed",
}


class DecisionRequest(BaseModel):
    decision: str = Field(..., description="'approve' or 'reject'")


# 1️⃣ List all runs that are waiting for a HITL decision
@router.get("/pending", summary="List runs awaiting human approval")
async def list_pending():
    pending = []
    for run_id, data in _RUN_STORE.items():
        if (
            data.get("current_status") == "tests_ready"
            and data.get("approval_status") == "pending"
        ):
            pending.append({"run_id": run_id, "status": data.get("current_status", "unknown")})
    return pending


# 2️⃣ Get details of a specific run that needs approval
@router.get("/{run_id}", summary="Get approval details for a specific run")
async def get_approval_details(run_id: str):
    run = _RUN_STORE.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if not (
        run.get("current_status") == "tests_ready"
        and run.get("approval_status") == "pending"
    ):
        raise HTTPException(status_code=400, detail="Run is not awaiting approval")
    return {
        "run_id": run_id,
        "pr_url": run.get("pr_url"),
        "diff_summary": run.get("diff_summary"),
        "tests_passed": run.get("tests_passed"),
        "approval_status": run.get("approval_status"),
    }


# 3️⃣ Submit a decision (approve / reject) and finish the pipeline
@router.post("/{run_id}/decision", summary="Submit decision for a pending run")
async def submit_decision(run_id: str, req: DecisionRequest):
    run = _RUN_STORE.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    decision = (req.decision or "").strip().lower()
    if decision not in {"approve", "reject"}:
        raise HTTPException(status_code=400, detail="Decision must be 'approve' or 'reject'")

    current_status = str(run.get("current_status") or "").lower()
    approval_status = str(run.get("approval_status") or "").lower()

    # The decision was already handled (possibly by a double click). Return the
    # current state instead of failing, so the UI can simply refresh.
    if current_status in _FINISHED_STATUSES:
        return {
            "run_id": run_id,
            "decision": decision,
            "status": run.get("current_status", "unknown"),
            "already_decided": True,
            "detail": run,
        }

    # A decision needs a paused run. `pr_approved`/`pr_rejected` without a PR
    # means an earlier stub stored the decision but never finished the work.
    resumable = approval_status in {"pending", *_DECIDED_STATUSES}
    if not resumable:
        raise HTTPException(status_code=400, detail="Run is not awaiting approval")

    if run_id in _DECISIONS_IN_PROGRESS:
        raise HTTPException(status_code=409, detail="This approval is already being processed")

    _DECISIONS_IN_PROGRESS.add(run_id)
    try:
        result: Dict[str, Any] = await resume_after_approval(run, decision)

        # Persist the full updated state so GET /runs/{id} shows the outcome.
        _RUN_STORE[run_id] = result

        return {
            "run_id": run_id,
            "decision": decision,
            "status": result.get("current_status", "unknown"),
            "already_decided": False,
            "detail": result,
        }
    except HTTPException:
        raise
    except Exception as exc:
        import traceback

        traceback.print_exc()
        # Do not leave the run stuck on a pending approval after a failure.
        run["approval_status"] = "approved" if decision == "approve" else "rejected"
        run["current_status"] = "create_pr_failed" if decision == "approve" else "pr_rejected"
        run.setdefault("errors", []).append(f"Approval continuation failed: {exc}")
        raise HTTPException(
            status_code=500,
            detail=f"Approval saved, but finishing the run failed: {exc}",
        )
    finally:
        _DECISIONS_IN_PROGRESS.discard(run_id)
