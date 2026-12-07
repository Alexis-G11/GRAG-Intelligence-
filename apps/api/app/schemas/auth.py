from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=20, max_length=256)


class LogoutRequest(RefreshRequest):
    pass


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    email: EmailStr
    full_name: str
    role: str
    platform_role: str = "user"
    is_active: bool
    email_verified: bool
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class UserCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=160)
    password: str = Field(min_length=12, max_length=128)
    role: str = Field(default="viewer")

    @field_validator("password")
    @classmethod
    def enforce_password_policy(cls, value: str) -> str:
        requirements = {
            "uppercase letter": any(char.isupper() for char in value),
            "lowercase letter": any(char.islower() for char in value),
            "number": any(char.isdigit() for char in value),
            "special character": any(not char.isalnum() and not char.isspace() for char in value),
        }
        missing = [label for label, present in requirements.items() if not present]
        if missing:
            raise ValueError("Password must contain at least one " + ", ".join(missing))
        return value


class RegisterRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=160)
    password: str = Field(min_length=12, max_length=128)

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Full name is required")
        return value.strip()

    @field_validator("password")
    @classmethod
    def enforce_password_policy(cls, value: str) -> str:
        requirements = {
            "uppercase letter": any(char.isupper() for char in value),
            "lowercase letter": any(char.islower() for char in value),
            "number": any(char.isdigit() for char in value),
            "special character": any(not char.isalnum() and not char.isspace() for char in value),
        }
        missing = [label for label, present in requirements.items() if not present]
        if missing:
            raise ValueError("Password must contain at least one " + ", ".join(missing))
        return value


class RegisterResponse(BaseModel):
    message: str


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=32, max_length=256)
