"""Request identity: who owns memory, documents, run history and threads.

Two modes, chosen by AUTH_MODE and never stacked (one resolver per deploy):

  anonymous (default)  X-Session-Id header, a UUID the browser generates and
                       keeps in localStorage. Anyone holding the UUID is that
                       user. This is the original demo behavior.

  supabase             Authorization: Bearer <Supabase access token>. The
                       backend asks Supabase Auth who the token belongs to and
                       uses the auth user id (a UUID) as user_id. X-Session-Id
                       is ignored. Browsers start as Supabase *anonymous* users
                       (no form, same zero-friction demo) and can attach an
                       email later, which keeps the same user id.

    request ──► AUTH_MODE?
                  │ anonymous ──► X-Session-Id (UUID) or fresh UUID
                  │ supabase  ──► Bearer token ──► cache hit? ──► user id
                  │                                  │ miss
                  │                                  ▼
                  │                     GET {SUPABASE_URL}/auth/v1/user
                  │                       200 ─► cache 60s ─► user id
                  │                       401/403 ─► 401 to the client
                  │                       other / network ─► 503

The token is checked against Supabase instead of verified locally so this
module needs no crypto dependency and works with both the legacy HS256 secret
and the newer asymmetric signing keys; the short cache keeps it to roughly one
lookup per user per minute.
"""

from __future__ import annotations

import hashlib
import os
import time
from dataclasses import dataclass

import httpx

AUTH_MODE_ANONYMOUS = "anonymous"
AUTH_MODE_SUPABASE = "supabase"
_TOKEN_CACHE_TTL_SECONDS = 60
_TOKEN_CACHE_MAX_ENTRIES = 512
_AUTH_TIMEOUT_SECONDS = 5.0


@dataclass(frozen=True)
class AuthUser:
    user_id: str
    is_anonymous: bool
    email: str | None


class AuthError(Exception):
    """The token is missing, expired or not recognized (HTTP 401)."""


class AuthUnavailable(Exception):
    """Supabase Auth could not be reached or is misconfigured (HTTP 503)."""


_token_cache: dict[str, tuple[float, AuthUser]] = {}


def auth_mode() -> str:
    mode = os.getenv("AUTH_MODE", AUTH_MODE_ANONYMOUS).strip().lower()
    return AUTH_MODE_SUPABASE if mode == AUTH_MODE_SUPABASE else AUTH_MODE_ANONYMOUS


def bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.strip().partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def _cache_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _cache_get(key: str) -> AuthUser | None:
    entry = _token_cache.get(key)
    if entry is None:
        return None
    expires_at, user = entry
    if expires_at < time.monotonic():
        _token_cache.pop(key, None)
        return None
    return user


def _cache_put(key: str, user: AuthUser) -> None:
    if len(_token_cache) >= _TOKEN_CACHE_MAX_ENTRIES:
        now = time.monotonic()
        for stale in [k for k, (exp, _) in _token_cache.items() if exp < now]:
            _token_cache.pop(stale, None)
        if len(_token_cache) >= _TOKEN_CACHE_MAX_ENTRIES:
            _token_cache.pop(next(iter(_token_cache)))
    _token_cache[key] = (time.monotonic() + _TOKEN_CACHE_TTL_SECONDS, user)


def clear_token_cache() -> None:
    _token_cache.clear()


async def verify_supabase_token(token: str) -> AuthUser:
    """Resolve a Supabase access token to its user, or raise AuthError."""
    key = _cache_key(token)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    base_url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    api_key = os.getenv("SUPABASE_ANON_KEY", "").strip()
    if not base_url or not api_key:
        raise AuthUnavailable("SUPABASE_URL and SUPABASE_ANON_KEY must be set")

    try:
        async with httpx.AsyncClient(timeout=_AUTH_TIMEOUT_SECONDS) as client:
            response = await client.get(
                f"{base_url}/auth/v1/user",
                headers={"apikey": api_key, "Authorization": f"Bearer {token}"},
            )
    except httpx.HTTPError as exc:
        raise AuthUnavailable(f"Supabase Auth unreachable: {type(exc).__name__}") from exc

    if response.status_code in (401, 403):
        raise AuthError("invalid or expired token")
    if response.status_code != 200:
        raise AuthUnavailable(f"Supabase Auth returned {response.status_code}")

    try:
        body = response.json()
        user = AuthUser(
            user_id=str(body["id"]),
            is_anonymous=bool(body.get("is_anonymous", False)),
            email=body.get("email") or None,
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise AuthUnavailable("unexpected Supabase Auth response") from exc

    _cache_put(key, user)
    return user
