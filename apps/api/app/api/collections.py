from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.deps import CurrentOrganisation, CurrentUser, DbSession, require_roles
from app.models import Collection, User

router = APIRouter(prefix="/collections", tags=["collections"])


class CollectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str | None = None


class CollectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    description: str | None


@router.get("", response_model=list[CollectionOut])
def list_collections(db: DbSession, _user: CurrentUser, context: CurrentOrganisation):
    statement = (
        select(Collection)
        .where(Collection.organisation_id == context.id)
        .order_by(Collection.name)
    )
    return list(db.scalars(statement).all())


@router.post("", response_model=CollectionOut, status_code=201)
def create_collection(
    payload: CollectionCreate,
    db: DbSession,
    context: CurrentOrganisation,
    _user: Annotated[User, Depends(require_roles("administrator", "manager"))],
):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Collection name is required")
    existing = db.scalar(
        select(Collection).where(
            Collection.organisation_id == context.id,
            Collection.name == name,
        )
    )
    if existing:
        raise HTTPException(status_code=409, detail="A collection with this name already exists")
    item = Collection(
        organisation_id=context.id,
        name=name,
        description=payload.description,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item
