"""Identity resolution: anonymous X-Session-Id vs verified Supabase sessions."""

import asyncio
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from fastapi.testclient import TestClient

from agent import auth
from agent.auth import AuthError, AuthUnavailable, AuthUser

USER_ID = "11111111-1111-4111-8111-111111111111"
OTHER_ID = "22222222-2222-4222-8222-222222222222"
LEGACY_ID = "33333333-3333-4333-8333-333333333333"
SUPABASE_ENV = {
    "AUTH_MODE": "supabase",
    "SUPABASE_URL": "https://example.supabase.co",
    "SUPABASE_ANON_KEY": "publishable-key",
}


def _mock_client_factory(handler):
    """Patch target for httpx.AsyncClient that routes through MockTransport."""
    real_client = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    return factory


class BearerAndModeTests(unittest.TestCase):
    def test_default_mode_is_anonymous(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AUTH_MODE", None)
            self.assertEqual(auth.auth_mode(), "anonymous")

    def test_unknown_mode_falls_back_to_anonymous(self):
        with patch.dict(os.environ, {"AUTH_MODE": "jwt"}):
            self.assertEqual(auth.auth_mode(), "anonymous")

    def test_bearer_parsing(self):
        self.assertEqual(auth.bearer_token("Bearer abc"), "abc")
        self.assertEqual(auth.bearer_token("bearer   abc "), "abc")
        self.assertIsNone(auth.bearer_token("Basic abc"))
        self.assertIsNone(auth.bearer_token("Bearer "))
        self.assertIsNone(auth.bearer_token(None))


class VerifySupabaseTokenTests(unittest.TestCase):
    def setUp(self):
        auth.clear_token_cache()

    def _verify(self, handler, token="token-1"):
        with patch.dict(os.environ, SUPABASE_ENV):
            with patch("agent.auth.httpx.AsyncClient", _mock_client_factory(handler)):
                return asyncio.run(auth.verify_supabase_token(token))

    def test_valid_token_returns_user_and_is_cached(self):
        calls = []

        def handler(request):
            calls.append(request)
            self.assertEqual(request.headers["apikey"], "publishable-key")
            self.assertEqual(request.headers["authorization"], "Bearer token-1")
            self.assertEqual(request.url.path, "/auth/v1/user")
            return httpx.Response(
                200, json={"id": USER_ID, "is_anonymous": True, "email": ""}
            )

        first = self._verify(handler)
        second = self._verify(handler)

        self.assertEqual(first, AuthUser(USER_ID, True, None))
        self.assertEqual(second, first)
        self.assertEqual(len(calls), 1)

    def test_rejected_token_raises_auth_error(self):
        with self.assertRaises(AuthError):
            self._verify(lambda request: httpx.Response(401, json={"msg": "bad jwt"}))

    def test_server_error_raises_unavailable(self):
        with self.assertRaises(AuthUnavailable):
            self._verify(lambda request: httpx.Response(500))

    def test_missing_configuration_raises_unavailable(self):
        with patch.dict(os.environ, {"AUTH_MODE": "supabase", "SUPABASE_URL": ""}):
            with self.assertRaises(AuthUnavailable):
                asyncio.run(auth.verify_supabase_token("token-x"))


def _stub_pool(fetchone_rows=None, rowcount=0):
    cur = MagicMock()
    cur.fetchone = AsyncMock(side_effect=list(fetchone_rows or [None] * 10))
    cur.fetchall = AsyncMock(return_value=[])
    cur.rowcount = rowcount
    conn = MagicMock()
    conn.execute = AsyncMock(return_value=cur)
    transaction = MagicMock()
    transaction.__aenter__ = AsyncMock(return_value=None)
    transaction.__aexit__ = AsyncMock(return_value=False)
    conn.transaction = MagicMock(return_value=transaction)
    pool = MagicMock()
    pool.connection.return_value.__aenter__ = AsyncMock(return_value=conn)
    pool.connection.return_value.__aexit__ = AsyncMock(return_value=False)
    return pool, conn


class SupabaseModeApiTests(unittest.TestCase):
    def setUp(self):
        os.environ["REACT_AGENT_SKIP_DOTENV"] = "1"
        import api

        self.api = api
        api.limiter.reset()
        self.env = patch.dict(os.environ, SUPABASE_ENV)
        self.env.start()
        self.verify = patch(
            "api.verify_supabase_token",
            new=AsyncMock(return_value=AuthUser(USER_ID, True, None)),
        )
        self.verify_mock = self.verify.start()
        api.app.state.pool = None
        self.client = TestClient(api.app)

    def tearDown(self):
        self.client.close()
        self.verify.stop()
        self.env.stop()
        self.api.app.state.pool = None

    def test_missing_token_is_401_even_with_session_header(self):
        response = self.client.get("/api/runs", headers={"X-Session-Id": USER_ID})
        self.assertEqual(response.status_code, 401)

    def test_invalid_token_is_401(self):
        self.verify_mock.side_effect = AuthError("expired")
        response = self.client.get("/api/runs", headers={"Authorization": "Bearer bad"})
        self.assertEqual(response.status_code, 401)

    def test_auth_outage_is_503(self):
        self.verify_mock.side_effect = AuthUnavailable("down")
        response = self.client.get("/api/runs", headers={"Authorization": "Bearer t"})
        self.assertEqual(response.status_code, 503)

    def test_valid_token_resolves_user(self):
        pool, conn = _stub_pool()
        self.api.app.state.pool = pool
        response = self.client.get("/api/runs", headers={"Authorization": "Bearer t"})
        self.assertEqual(response.status_code, 200)
        args = conn.execute.await_args.args
        self.assertIn(USER_ID, args[1])

    def test_session_header_cannot_override_token_identity(self):
        pool, conn = _stub_pool()
        self.api.app.state.pool = pool
        self.client.get(
            "/api/runs",
            headers={"Authorization": "Bearer t", "X-Session-Id": OTHER_ID},
        )
        self.assertNotIn(OTHER_ID, conn.execute.await_args.args[1])

    def test_path_user_must_match_token_user(self):
        headers = {"Authorization": "Bearer t"}
        self.assertEqual(
            self.client.get(f"/api/documents/{OTHER_ID}", headers=headers).status_code, 403
        )
        self.assertEqual(
            self.client.delete(f"/api/memory/{OTHER_ID}", headers=headers).status_code, 403
        )
        self.assertEqual(
            self.client.delete(
                f"/api/documents/{OTHER_ID}/{LEGACY_ID}", headers=headers
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(f"/api/documents/{USER_ID}", headers=headers).status_code, 200
        )

    def test_foreign_thread_is_refused(self):
        pool, _ = _stub_pool(fetchone_rows=[{"user_id": OTHER_ID}])
        self.api.app.state.pool = pool
        response = self.client.post(
            "/api/run",
            json={"query": "hi"},
            headers={"Authorization": "Bearer t", "X-Thread-Id": LEGACY_ID},
        )
        self.assertEqual(response.status_code, 403)

    def test_config_reports_auth_mode(self):
        response = self.client.get("/api/config")
        self.assertEqual(response.json()["auth_mode"], "supabase")


class ClaimEndpointTests(unittest.TestCase):
    def setUp(self):
        os.environ["REACT_AGENT_SKIP_DOTENV"] = "1"
        import api

        self.api = api
        api.limiter.reset()
        self.client = TestClient(api.app)

    def tearDown(self):
        self.client.close()
        self.api.app.state.pool = None

    def test_claim_is_unavailable_in_anonymous_mode(self):
        with patch.dict(os.environ, {"AUTH_MODE": "anonymous"}):
            response = self.client.post(
                "/api/auth/claim", json={"legacy_session_id": LEGACY_ID}
            )
        self.assertEqual(response.status_code, 404)

    def _claim(self, pool, legacy=LEGACY_ID):
        self.api.app.state.pool = pool
        with patch.dict(os.environ, SUPABASE_ENV):
            with patch(
                "api.verify_supabase_token",
                new=AsyncMock(return_value=AuthUser(USER_ID, False, "a@b.co")),
            ):
                return self.client.post(
                    "/api/auth/claim",
                    json={"legacy_session_id": legacy},
                    headers={"Authorization": "Bearer t"},
                )

    def test_claim_moves_rows_to_signed_in_user(self):
        pool, conn = _stub_pool(fetchone_rows=[None], rowcount=2)
        response = self._claim(pool)

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "claimed")
        self.assertEqual(body["moved"], {"runs": 2, "documents": 2, "memories": 2})
        statements = [call.args[0] for call in conn.execute.await_args_list]
        self.assertTrue(any("UPDATE traces" in sql for sql in statements))
        self.assertTrue(any("DELETE FROM store" in sql for sql in statements))
        for call in conn.execute.await_args_list[1:3]:
            self.assertEqual(call.args[1], (USER_ID, LEGACY_ID))

    def test_claiming_a_registered_user_id_is_refused(self):
        pool, conn = _stub_pool(fetchone_rows=[(1,)])
        response = self._claim(pool)

        self.assertEqual(response.status_code, 403)
        statements = [call.args[0] for call in conn.execute.await_args_list]
        self.assertFalse(any("UPDATE" in sql for sql in statements))

    def test_claiming_own_id_is_a_noop(self):
        pool, conn = _stub_pool()
        response = self._claim(pool, legacy=USER_ID)

        self.assertEqual(response.json()["status"], "noop")
        conn.execute.assert_not_awaited()

    def test_invalid_legacy_id_is_400(self):
        pool, _ = _stub_pool()
        self.assertEqual(self._claim(pool, legacy="not-a-uuid").status_code, 400)


if __name__ == "__main__":
    unittest.main()
