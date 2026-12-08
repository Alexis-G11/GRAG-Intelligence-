import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import CurrentOrganisation, CurrentUser
from app.services.assistant import answer_question, search_passages
from app.services.llm import AIProviderError, LLMNotConfigured

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/assistant", tags=["assistant"])


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=4000)


class SourceOut(BaseModel):
    label: str
    filename: str | None = None
    document_id: str
    page_number: int | None = None
    chunk_id: str
    content: str
    excerpt: str = ""
    score: float | None = None


class QuoteOut(BaseModel):
    source: str
    text: str


class AskResponse(BaseModel):
    answer: str
    insufficient_evidence: bool
    sources: list[SourceOut]
    quotes: list[QuoteOut] = []


class SearchResponse(BaseModel):
    results: list[SourceOut]


@router.post("/ask", response_model=AskResponse)
def ask(
    payload: AskRequest,
    _user: CurrentUser,
    context: CurrentOrganisation,
):
    try:
        return answer_question(context.id, payload.question.strip())
    except LLMNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except AIProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Assistant request failed")
        raise HTTPException(
            status_code=503,
            detail="The assistant could not complete the request. Check AI provider and graph services.",
        ) from exc


@router.post("/search", response_model=SearchResponse)
def search(
    payload: AskRequest,
    _user: CurrentUser,
    context: CurrentOrganisation,
):
    try:
        return {"results": search_passages(context.id, payload.question.strip())}
    except LLMNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except AIProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Search request failed")
        raise HTTPException(
            status_code=503,
            detail="Search could not complete the request. Check AI provider and graph services.",
        ) from exc
