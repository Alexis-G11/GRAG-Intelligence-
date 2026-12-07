from app.api import auth, deps


def test_auth_routes_use_shared_supabase_resolver():
    # Regression: /auth/session and /auth/session/refresh call this helper.
    # A missing import caused a NameError (HTTP 500) at request time.
    assert auth._resolve_supabase_user is deps._resolve_supabase_user


def test_session_exchange_accepts_short_supabase_refresh_tokens():
    # Supabase refresh tokens can be about 12 characters long.
    assert auth.SupabaseSessionExchange(refresh_token="v2abc123defg").refresh_token == "v2abc123defg"
