from fastapi import HTTPException, Response
from starlette.requests import Request

from app.api.auth import _set_refresh_cookie, _validate_session_origin
from app.core import auth as unused_auth
from app.core.config import settings


def make_request(origin: str, marker: str = "1") -> Request:
    headers = [
        (b"origin", origin.encode()),
        (b"x-grag-session", marker.encode()),
    ]
    return Request({"type": "http", "method": "POST", "path": "/", "headers": headers})


def test_production_session_origin_requires_exact_origin_and_marker(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "web_origin", "https://app.example.com")
    _validate_session_origin(make_request("https://app.example.com"))
    try:
        _validate_session_origin(make_request("https://attacker.example"))
    except HTTPException as error:
        assert error.status_code == 403
    else:
        raise AssertionError("Unexpected origin should be rejected")


def test_production_session_cookie_is_http_only_secure_and_scoped(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    response = Response()
    _set_refresh_cookie(response, "rotated-refresh-token")
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "secure" in cookie
    assert "samesite=none" in cookie
    assert "path=/api/v1/auth/session" in cookie
