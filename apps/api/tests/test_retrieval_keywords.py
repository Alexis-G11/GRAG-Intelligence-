from app.services.retrieval import _like_pattern, query_keywords


def test_query_keywords_drop_short_and_common_words():
    keywords = query_keywords("What is the relationship between Northwind and the Atlas project?")
    assert "relationship" in keywords
    assert "northwind" in keywords
    assert "atlas" in keywords
    assert "what" not in keywords
    assert "the" not in keywords


def test_query_keywords_are_bounded():
    assert len(query_keywords(" ".join(f"term{i:03d}" for i in range(50)))) == 6


def test_like_pattern_escapes_wildcards():
    assert _like_pattern("50%_off") == "%50\\%\\_off%"
