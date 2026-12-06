from fastapi import APIRouter, HTTPException

from app.api.deps import CurrentUser
from app.services.graph import graph_overview

router = APIRouter(prefix="/graph", tags=["knowledge graph"])


@router.get("/overview")
def overview(_user: CurrentUser):
    try:
        return graph_overview()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Knowledge graph is unavailable") from exc
