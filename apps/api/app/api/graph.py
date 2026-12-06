from fastapi import APIRouter, HTTPException

from app.api.deps import CurrentOrganisation, CurrentUser
from app.services.graph import graph_overview

router = APIRouter(prefix="/graph", tags=["knowledge graph"])


@router.get("/overview")
def overview(_user: CurrentUser, context: CurrentOrganisation):
    try:
        return graph_overview(context.id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Knowledge graph is unavailable") from exc
