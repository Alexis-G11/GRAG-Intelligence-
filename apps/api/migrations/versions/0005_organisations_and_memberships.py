"""Introduce organisation tenancy and preserve the existing workspace.

Existing users, collections, documents and ingestion jobs are assigned to one
legacy organisation. No application records are deleted.
"""
import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0005_organisations_and_memberships"
down_revision = "0004_email_verifications"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    organisation_id = uuid.uuid4()

    op.create_table(
        "organisations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("slug", sa.String(100), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("slug", name="uq_organisations_slug"),
    )

    legacy_admin = bind.execute(
        sa.text("SELECT id FROM users WHERE role = 'administrator' ORDER BY created_at, id LIMIT 1")
    ).scalar()
    bind.execute(
        sa.text(
            "INSERT INTO organisations (id, name, slug, status, created_by) "
            "VALUES (:id, :name, :slug, 'active', :created_by)"
        ),
        {
            "id": organisation_id,
            "name": "GRAG Default Workspace",
            "slug": "grag-default-workspace",
            "created_by": legacy_admin,
        },
    )

    op.create_table(
        "organisation_memberships",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organisation_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organisations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(32), nullable=False, server_default="viewer"),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("organisation_id", "user_id", name="uq_organisation_memberships_org_user"),
    )
    op.create_index("ix_organisation_memberships_organisation_id", "organisation_memberships", ["organisation_id"])
    op.create_index("ix_organisation_memberships_user_id", "organisation_memberships", ["user_id"])

    bind.execute(
        sa.text(
            "INSERT INTO organisation_memberships "
            "(id, organisation_id, user_id, role, status) "
            "SELECT gen_random_uuid(), :organisation_id, id, role, "
            "CASE WHEN is_active THEN 'active' ELSE 'inactive' END FROM users"
        ),
        {"organisation_id": organisation_id},
    )

    op.add_column(
        "users",
        sa.Column("platform_role", sa.String(32), nullable=False, server_default="user"),
    )
    op.add_column(
        "users",
        sa.Column("supabase_user_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index("ix_users_supabase_user_id", "users", ["supabase_user_id"], unique=True)

    for table in ("collections", "documents", "ingestion_jobs"):
        op.add_column(
            table,
            sa.Column(
                "organisation_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("organisations.id", ondelete="RESTRICT"),
                nullable=True,
            ),
        )
        bind.execute(
            sa.text(f"UPDATE {table} SET organisation_id = :organisation_id WHERE organisation_id IS NULL"),
            {"organisation_id": organisation_id},
        )
        op.alter_column(table, "organisation_id", nullable=False)
        op.create_index(f"ix_{table}_organisation_id", table, ["organisation_id"])

    # Replace global collection-name uniqueness with organisation-scoped uniqueness.
    inspector = sa.inspect(bind)
    for constraint in inspector.get_unique_constraints("collections"):
        if constraint.get("column_names") == ["name"] and constraint.get("name"):
            op.drop_constraint(constraint["name"], "collections", type_="unique")
    op.create_unique_constraint(
        "uq_collections_organisation_name", "collections", ["organisation_id", "name"]
    )

    # Enforce tenant boundaries in PostgreSQL as a second line of defence.
    tenant_setting = "NULLIF(current_setting('app.current_organisation_id', true), '')::uuid"
    for table in ("collections", "documents", "ingestion_jobs"):
        op.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        op.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
        op.execute(
            sa.text(
                f"CREATE POLICY {table}_tenant_isolation ON {table} "
                f"USING (organisation_id = {tenant_setting}) "
                f"WITH CHECK (organisation_id = {tenant_setting})"
            )
        )

    op.execute(sa.text("ALTER TABLE document_chunks ENABLE ROW LEVEL SECURITY"))
    op.execute(sa.text("ALTER TABLE document_chunks FORCE ROW LEVEL SECURITY"))
    op.execute(
        sa.text(
            "CREATE POLICY document_chunks_tenant_isolation ON document_chunks "
            "USING (EXISTS (SELECT 1 FROM documents d "
            f"WHERE d.id = document_chunks.document_id AND d.organisation_id = {tenant_setting})) "
            "WITH CHECK (EXISTS (SELECT 1 FROM documents d "
            f"WHERE d.id = document_chunks.document_id AND d.organisation_id = {tenant_setting}))"
        )
    )


def downgrade() -> None:
    # A downgrade to global collection-name uniqueness may be impossible after
    # organisations create identically named collections. Fail safely rather
    # than deleting or merging customer data.
    raise RuntimeError(
        "This tenancy migration is intentionally irreversible after organisations "
        "may create overlapping collection names. Restore the pre-migration database backup instead."
    )
