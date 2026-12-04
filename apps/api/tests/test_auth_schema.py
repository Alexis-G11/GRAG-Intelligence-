import pytest
from pydantic import ValidationError

from app.schemas.auth import RegisterRequest


def test_registration_accepts_a_strong_password() -> None:
    payload = RegisterRequest(
        full_name="Test User",
        email="test@example.com",
        password="StrongPass123!",
    )
    assert payload.full_name == "Test User"


@pytest.mark.parametrize(
    "password",
    [
        "shortA1!",
        "alllowercase123!",
        "ALLUPPERCASE123!",
        "NoNumbersHere!!",
        "NoSymbol12345",
        "Has Space12345",
    ],
)
def test_registration_rejects_passwords_that_miss_a_requirement(password: str) -> None:
    with pytest.raises(ValidationError):
        RegisterRequest(
            full_name="Test User",
            email="test@example.com",
            password=password,
        )
