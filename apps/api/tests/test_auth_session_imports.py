from app.api import auth, deps


def test_auth_routes_use_shared_supabase_resolver():
    # Regression: /auth/session and /auth/session/refresh call this helper.
    # A missing import caused a NameError (HTTP 500) at request time.
    assert auth._resolve_supabase_user is deps._resolve_supabase_user
