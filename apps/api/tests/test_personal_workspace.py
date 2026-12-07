import secrets
from uuid import uuid4

import pytest
from sqlalchemy import inspect, select

from app.core.security import hash_password
from app.db.session import SessionLocal, engine
from app.models import Organisation, OrganisationMembership, User
from app.services.workspaces import ensure_personal_workspace, personal_workspace_name


def _db_or_skip():
    try:
        with engine.connect() as connection:
            tables = set(inspect(connection).get_table_names())
    except Exception:
        pytest.skip("PostgreSQL is not available for the personal workspace test")
    if not {"organisations", "organisation_memberships", "audit_events"}.issubset(tables):
        pytest.skip("Organisation migrations have not been applied")


def _new_user(db, name="Luther Dean"):
    user = User(
        email=f"person-{uuid4().hex[:10]}@example.com",
        full_name=name,
        password_hash=hash_password(secrets.token_urlsafe(16)),
        role="viewer",
        platform_role="user",
        supabase_user_id=uuid4(),
        is_active=True,
        email_verified=True,
    )
    db.add(user)
    db.commit()
    return user


def _memberships(db, user):
    return db.execute(
        select(OrganisationMembership, Organisation)
        .join(Organisation, Organisation.id == OrganisationMembership.organisation_id)
        .where(OrganisationMembership.user_id == user.id)
    ).all()


def test_new_individual_gets_exactly_one_personal_workspace_as_administrator():
    _db_or_skip()
    with SessionLocal() as db:
        user = _new_user(db)
        ensure_personal_workspace(db, user)
        ensure_personal_workspace(db, user)  # second sign-in must not create another
        rows = _memberships(db, user)
        assert len(rows) == 1
        membership, organisation = rows[0]
        assert membership.role == "administrator"
        assert membership.status == "active"
        assert organisation.name == "Luther's workspace"
        assert organisation.created_by == user.id
        assert "organisation_id" not in db.info


def test_member_of_a_team_workspace_does_not_get_an_extra_one():
    _db_or_skip()
    with SessionLocal() as db:
        owner = _new_user(db, "Team Owner")
        ensure_personal_workspace(db, owner)
        team_org = _memberships(db, owner)[0][1]
        member = _new_user(db, "Team Member")
        db.add(
            OrganisationMembership(
                organisation_id=team_org.id, user_id=member.id, role="viewer", status="active"
            )
        )
        db.commit()
        ensure_personal_workspace(db, member)
        rows = _memberships(db, member)
        assert len(rows) == 1
        assert rows[0][1].id == team_org.id


def test_personal_workspace_name_falls_back_to_email():
    user = User(email="sam@example.com", full_name="")
    assert personal_workspace_name(user) == "sam's workspace"
