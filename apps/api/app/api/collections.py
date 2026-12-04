from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession, require_roles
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
def list_collections(db: DbSession, _user: CurrentUser):
    return list(db.scalars(select(Collection).order_by(Collection.name)).all())


@router.post("", response_model=CollectionOut, status_code=201)
def create_collection(
    payload: CollectionCreate,
    db: DbSession,
    _user: Annotated[User, Depends(require_roles("administrator", "manager"))],
):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Collection name is required")
    if db.scalar(select(Collection).where(Collection.name == name)):
        raise HTTPException(status_code=409, detail="A collection with this name already exists")
    item = Collection(name=name, description=payload.description)
    db.add(item)
    db.commit()
    db.refresh(item)
    return item
