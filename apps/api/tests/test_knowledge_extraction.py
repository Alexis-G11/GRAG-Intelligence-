from app.services.knowledge_extraction import canonical_entity_key


def test_entity_keys_normalise_case_and_punctuation():
    assert canonical_entity_key("Acme, Ltd.", "Organisation") == canonical_entity_key(
        "ACME Ltd", "organisation"
    )
