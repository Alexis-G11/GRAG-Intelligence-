from app.main import app


def _paths() -> set[str]:
    return set(app.openapi()["paths"])


def test_legacy_password_auth_routes_are_removed():
    paths = _paths()
    for legacy in (
        "/api/v1/auth/register",
        "/api/v1/auth/login",
        "/api/v1/auth/refresh",
        "/api/v1/auth/logout",
        "/api/v1/auth/verify-email",
        "/api/v1/auth/link-supabase",
    ):
        assert legacy not in paths


def test_supabase_session_routes_remain():
    paths = _paths()
    for route in (
        "/api/v1/auth/session",
        "/api/v1/auth/session/refresh",
        "/api/v1/auth/session/logout",
        "/api/v1/auth/me",
    ):
        assert route in paths


def test_legacy_bootstrap_settings_are_gone():
    from app.core.config import settings

    assert not hasattr(settings, "bootstrap_admin_password")
