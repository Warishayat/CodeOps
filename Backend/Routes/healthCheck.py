from fastapi import FastAPI, APIRouter

router = APIRouter()

@router.get("/health", tags=["Health"])
async def health_check():
    """Basic health endpoint – returns OK if the service is running.
    In a real deployment you could also check DB connections here.
    """
    return {"status": "ok"}
