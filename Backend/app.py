import asyncio
import sys
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from Routes.healthCheck import router as health_router
from Routes.pipeline import router as api_router
from Routes.hitl import router as hitl_router

app = FastAPI(
    title="CodeOps API",
    description="REST API for the CodeOps LangGraph pipeline",
    version="0.1.0",
)

@app.middleware("http")
async def thread_access_middleware(request: Request, call_next):
    """Ensure a request can only access its own thread/run.
    The client must send an ``X-Thread-Id`` header containing the original
    ``thread_id`` (or ``job_id``) that was generated when the run was created.
    """
    run_id = request.path_params.get("run_id")
    if run_id:
        caller_thread = request.headers.get("X-Thread-Id")
        if not caller_thread:
            return JSONResponse(status_code=400, content={"detail": "Missing X-Thread-Id header"})
        # Access the shared in‑memory store from the runs router
        from Routes.pipeline import _RUN_STORE
        stored = _RUN_STORE.get(run_id)
        if not stored:
            return JSONResponse(status_code=404, content={"detail": "Run not found"})
        original_thread = stored.get("thread_id") or stored.get("job_id")
        if original_thread != caller_thread:
            return JSONResponse(status_code=403, content={"detail": "Access to this thread is forbidden"})
    response = await call_next(request)
    return response

app.include_router(health_router)
app.include_router(api_router)
app.include_router(hitl_router)

if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
