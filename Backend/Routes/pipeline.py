from fastapi import APIRouter, HTTPException, Query, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any
import uuid
import asyncio

from Graph.graph import run_pipeline

router = APIRouter()

# In‑memory store for demo purposes (run_id -> result dict)
_RUN_STORE: Dict[str, Dict[str, Any]] = {}

# ---------- Pydantic models ----------
class RunRequest(BaseModel):
    # Keep this as a plain string: Pydantic's HttpUrl becomes a Url object that
    # breaks urlparse()/checkpoint serialization inside the LangGraph pipeline.
    # The validate_url_node performs the actual GitHub URL validation.
    repo_url: str
    branch: str = "codeops/bug-fixes"
    email: Optional[str] = None
    thread_id: Optional[str] = None
    decision: Optional[str] = None  # "approve" or "reject"
    resume: bool = False

class RunResponse(BaseModel):
    run_id: str
    status: str
    detail: Optional[Dict[str, Any]] = None

class CancelRetryResponse(BaseModel):
    run_id: str
    action: str
    status: str

# ---------- Helper ----------
def _get_run(run_id: str) -> Dict[str, Any]:
    if run_id not in _RUN_STORE:
        raise HTTPException(status_code=404, detail="Run not found")
    return _RUN_STORE[run_id]

# ---------- Endpoints ----------
@router.get("/", tags=["Health"], summary="Welcome / root endpoint")
async def root():
    return {"message": "CodeOps API is up and running"}

@router.get("/health", tags=["Health"], summary="Health check")
async def health_check():
    # In a real deployment you could also verify DB connection here.
    return {"status": "ok"}

@router.post("/runs", response_model=RunResponse, tags=["Pipeline"], summary="Start a new pipeline run")
async def start_run(request: RunRequest):
    # Generate a unique run identifier
    run_id = uuid.uuid4().hex
    try:
        result = await run_pipeline(
            repo_url=str(request.repo_url),
            fix_branch=str(request.branch),
            recipient_email=request.email or "",
            thread_id=request.thread_id,
            decision=request.decision,
            resume=request.resume,
        )
        # Store the full result for later retrieval
        _RUN_STORE[run_id] = result
        return RunResponse(run_id=run_id, status=result.get("current_status", "unknown"), detail=result)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/runs", tags=["Pipeline"], summary="List runs with pagination")
async def list_runs_endpoint(skip: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100)):
    return await list_runs(skip=skip, limit=limit)

async def list_runs_legacy(skip: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100)):
    return await list_runs(skip=skip, limit=limit)

async def list_runs(skip: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100)):
    runs = list(_RUN_STORE.items())[skip : skip + limit]
    # Return a reduced representation
    return [{"run_id": rid, "status": r.get("current_status", "unknown")} for rid, r in runs]

@router.get("/runs/{run_id}", tags=["Pipeline"], summary="Get details of a specific run")
async def get_run(run_id: str):
    return _get_run(run_id)

@router.post("/runs/{run_id}/cancel", response_model=CancelRetryResponse, tags=["Pipeline"], summary="Cancel a running pipeline")
async def cancel_run(run_id: str):
    # Placeholder: real implementation would signal the LangGraph graph to stop.
    if run_id not in _RUN_STORE:
        raise HTTPException(status_code=404, detail="Run not found")
    _RUN_STORE[run_id]["current_status"] = "cancelled"
    return CancelRetryResponse(run_id=run_id, action="cancel", status="cancelled")

@router.post("/runs/{run_id}/retry", response_model=CancelRetryResponse, tags=["Pipeline"], summary="Retry a failed or partial run")
async def retry_run(run_id: str):
    stored = _get_run(run_id)
    # Re‑invoke the pipeline using the original parameters (if they exist)
    repo_url = stored.get("repo_url")
    if not repo_url:
        raise HTTPException(status_code=400, detail="Original repo URL not stored, cannot retry")
    # Re‑run (synchronously for demo) and replace stored result
    result = await run_pipeline(
        repo_url=str(repo_url),
        fix_branch=str(stored.get("fix_branch", "codeops/bug-fixes")),
        recipient_email=stored.get("recipient_email", ""),
        thread_id=stored.get("job_id"),
        decision=None,
        resume=False,
    )
    _RUN_STORE[run_id] = result
    return CancelRetryResponse(run_id=run_id, action="retry", status=result.get("current_status", "unknown"))

@router.get("/runs/{run_id}/analysis", tags=["Repository"], summary="Get repository analysis summary")
async def get_analysis(run_id: str):
    run = _get_run(run_id)
    return run.get("repo_analysis", {})

@router.get("/runs/{run_id}/bugs", tags=["Bugs"], summary="List detected and classified bugs")
async def get_bugs(run_id: str):
    run = _get_run(run_id)
    return {
        "bugs": run.get("bugs", []),
        "classified_bugs": run.get("classified_bugs", []),
    }

@router.get("/runs/{run_id}/fixes", tags=["Fixes"], summary="Show generated/validated fixes")
async def get_fixes(run_id: str):
    run = _get_run(run_id)
    return {
        "fixed_files": run.get("fixed_files", {}),
        "validated_files": run.get("validated_files", {}),
        "diff_summary": run.get("diff_summary", ""),
    }

@router.get("/runs/{run_id}/tests", tags=["Tests"], summary="Test execution results")
async def get_tests(run_id: str):
    run = _get_run(run_id)
    return {
        "test_files": run.get("test_files", {}),
        "test_results": run.get("test_results", []),
        "tests_passed": run.get("tests_passed", False),
    }

@router.get("/runs/{run_id}/approval", tags=["HITL"], summary="Pending PR approval details")
async def get_approval(run_id: str):
    run = _get_run(run_id)
    return {
        "pr_url": run.get("pr_url"),
        "diff_summary": run.get("diff_summary"),
        "tests_passed": run.get("tests_passed"),
        "approval_status": run.get("approval_status"),
    }

class PRApprovalRequest(BaseModel):
    decision: str = Field(..., description="'approve' or 'reject'")

@router.post("/runs/{run_id}/pr-approval", tags=["HITL"], summary="Submit PR approval decision and resume graph")
async def pr_approval(run_id: str, request: PRApprovalRequest):
    # In a real system this would resume the graph with the decision.
    run = _get_run(run_id)
    run["approval_status"] = request.decision
    # Simulate resumption – we just mark it as completed for demo.
    run["current_status"] = "pr_approved" if request.decision == "approve" else "pr_rejected"
    return {"run_id": run_id, "decision": request.decision, "status": run["current_status"]}

@router.get("/runs/{run_id}/report", tags=["Report"], summary="Final report and PR details")
async def get_report(run_id: str):
    run = _get_run(run_id)
    return {
        "report_summary": run.get("report_summary", ""),
        "pr_url": run.get("pr_url", ""),
        "final_status": run.get("current_status", ""),
    }

# ----- Real‑time streaming (Server‑Sent Events) -----
async def event_generator(run_id: str):
    # Simple demo: emit a message every second for 10 seconds.
    # In production you would hook into LangGraph's interrupt messages.
    for i in range(10):
        await asyncio.sleep(1)
        yield f"data: Update {i+1} for run {run_id}\n\n"

@router.get("/runs/{run_id}/stream", tags=["Realtime"], summary="SSE stream of node completions")
async def stream_run(run_id: str):
    # Verify run exists
    _ = _get_run(run_id)
    return StreamingResponse(event_generator(run_id), media_type="text/event-stream")
