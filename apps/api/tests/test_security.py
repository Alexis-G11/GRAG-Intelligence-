import jwt

from app.core.config import settings
from app.core.security import (
    create_access_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)


def test_password_hash_verifies_and_is_not_plaintext():
    password = "A-long-test-password-123!"
    hashed = hash_password(password)
    assert hashed != password
    assert verify_password(password, hashed)
    assert not verify_password("wrong-password", hashed)


def test_access_token_has_access_type_and_subject():
    token = create_access_token("user-123")
    payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    assert payload["sub"] == "user-123"
    assert payload["type"] == "access"


def test_refresh_token_hash_is_stable_and_not_reversible():
    token = "random-refresh-token-value"
    digest = hash_refresh_token(token)
    assert digest == hash_refresh_token(token)
    assert digest != token
