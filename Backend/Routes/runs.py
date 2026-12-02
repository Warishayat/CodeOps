from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional

from Graph.graph import run_pipeline

router = APIRouter()

class RunRequest(BaseModel):
    # Plain string on purpose — see Routes/pipeline.py for the reason.
    repo_url: str
    branch: str = "codeops/bug-fixes"
    email: Optional[str] = None
    thread_id: Optional[str] = None
    decision: Optional[str] = None
    resume: bool = False

@router.post("/runs", tags=["Pipeline"])
async def start_run(request: RunRequest):
    """Start a new CodeOps pipeline run.
    Returns the full result dictionary produced by the LangGraph pipeline.
    """
    try:
        result = await run_pipeline(
            repo_url=str(request.repo_url),
            fix_branch=str(request.branch),
            recipient_email=request.email or "",
            thread_id=request.thread_id,
            decision=request.decision,
            resume=request.resume,
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
