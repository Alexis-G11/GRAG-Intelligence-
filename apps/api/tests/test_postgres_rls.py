from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text

from app.core.config import settings


def test_postgres_rls_prevents_cross_organisation_document_and_chunk_reads():
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            tables = set(inspect(connection).get_table_names())
    except Exception:
        engine.dispose()
        pytest.skip("PostgreSQL is not available for the row-level security integration test")

    required = {"organisations", "collections", "documents", "document_chunks", "audit_events"}
    if not required.issubset(tables):
        engine.dispose()
        pytest.skip("Organisation migration has not been applied")

    org_a, org_b = uuid4(), uuid4()
    collection_a, collection_b = uuid4(), uuid4()
    document_a, document_b = uuid4(), uuid4()
    chunk_a, chunk_b = uuid4(), uuid4()\n    event_a, event_b = uuid4(), uuid4()

    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO organisations (id, name, slug, status) VALUES "
                    "(:id_a, 'Tenant A', :slug_a, 'active'), "
                    "(:id_b, 'Tenant B', :slug_b, 'active')"
                ),
                {
                    "id_a": org_a,
                    "slug_a": f"tenant-a-{org_a}",
                    "id_b": org_b,
                    "slug_b": f"tenant-b-{org_b}",
                },
            )

            connection.execute(
                text("SELECT set_config('app.current_organisation_id', :org, true)"),
                {"org": str(org_a)},
            )
            connection.execute(
                text(
                    "INSERT INTO collections (id, organisation_id, name) "
                    "VALUES (:id, :org, 'Shared name')"
                ),
                {"id": collection_a, "org": org_a},
            )
            connection.execute(
                text(
                    "INSERT INTO documents "
                    "(id, organisation_id, collection_id, filename, content_type, storage_key, "
                    "checksum_sha256, size_bytes, status) "
                    "VALUES (:id, :org, :collection, 'tenant-a.txt', 'text/plain', "
                    ":storage, :checksum, 12, 'indexed')"
                ),
                {
                    "id": document_a,
                    "org": org_a,
                    "collection": collection_a,
                    "storage": f"organisations/{org_a}/a.txt",
                    "checksum": "a" * 64,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO document_chunks (id, document_id, ordinal, content, token_count) "
                    "VALUES (:id, :document, 0, 'Tenant A private passage', 4)"
                ),
                {"id": chunk_a, "document": document_a},
            )
            connection.execute(
                text(
                    "INSERT INTO audit_events "
                    "(id, organisation_id, action, target_type, details) "
                    "VALUES (:id, :org, 'tenant-a.action', 'test', '{}'::jsonb)"
                ),
                {"id": event_a, "org": org_a},
            )

            connection.execute(
                text("SELECT set_config('app.current_organisation_id', :org, true)"),
                {"org": str(org_b)},
            )
            connection.execute(
                text(
                    "INSERT INTO collections (id, organisation_id, name) "
                    "VALUES (:id, :org, 'Shared name')"
                ),
                {"id": collection_b, "org": org_b},
            )
            connection.execute(
                text(
                    "INSERT INTO documents "
                    "(id, organisation_id, collection_id, filename, content_type, storage_key, "
                    "checksum_sha256, size_bytes, status) "
                    "VALUES (:id, :org, :collection, 'tenant-b.txt', 'text/plain', "
                    ":storage, :checksum, 12, 'indexed')"
                ),
                {
                    "id": document_b,
                    "org": org_b,
                    "collection": collection_b,
                    "storage": f"organisations/{org_b}/b.txt",
                    "checksum": "b" * 64,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO document_chunks (id, document_id, ordinal, content, token_count) "
                    "VALUES (:id, :document, 0, 'Tenant B confidential passage', 4)"
                ),
                {"id": chunk_b, "document": document_b},
            )
            connection.execute(
                text(
                    "INSERT INTO audit_events "
                    "(id, organisation_id, action, target_type, details) "
                    "VALUES (:id, :org, 'tenant-b.action', 'test', '{}'::jsonb)"
                ),
                {"id": event_b, "org": org_b},
            )

            connection.execute(
                text("SELECT set_config('app.current_organisation_id', :org, true)"),
                {"org": str(org_a)},
            )
            visible_documents = connection.execute(
                text("SELECT filename FROM documents ORDER BY filename")
            ).scalars().all()
            visible_chunks = connection.execute(
                text("SELECT content FROM document_chunks ORDER BY content")
            ).scalars().all()

            visible_events = connection.execute(
                text("SELECT action FROM audit_events ORDER BY action")
            ).scalars().all()

            assert visible_documents == ["tenant-a.txt"]
            assert visible_chunks == ["Tenant A private passage"]
            assert visible_events == ["tenant-a.action"]
    finally:
        engine.dispose()
