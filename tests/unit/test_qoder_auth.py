"""Qoder authentication: PAT exchange, device flow, refresh and expiry rules.

The refresh cases mirror ``oauth_refresh_test.go`` in CLIProxyAPI; the PAT
exchange and expiry cases mirror magpie's ``pat.test.mjs`` and the
``expiresAt`` rules of its plugin. No test touches the network: every request
goes through an ``httpx.MockTransport``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import unittest
import uuid
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from src.qoder import auth
from src.qoder.errors import QoderAuthError, QoderError, QoderHTTPError


def client_for(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def json_response(payload: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=payload)


class PatExchangeTest(unittest.IsolatedAsyncioTestCase):
    async def test_exchanges_and_returns_the_job_token(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["path"] = request.url.path
            seen["host"] = request.url.host
            seen["method"] = request.method
            seen["body"] = json.loads(request.content)
            seen["authorization"] = request.headers.get("authorization")
            return json_response(
                {
                    "token": "jt-pat",
                    "refresh_token": "jrt-pat",
                    "expires_in": 86400000,
                }
            )

        async with client_for(handler) as client:
            token = await auth.exchange_pat(client, "pt-test123")
        self.assertEqual(seen["host"], "openapi.qoder.sh")
        self.assertEqual(seen["path"], "/api/v1/jobToken/exchange")
        self.assertEqual(seen["method"], "POST")
        self.assertEqual(seen["body"], {"personal_token": "pt-test123"})
        self.assertIsNone(seen["authorization"])
        self.assertEqual(token.token, "jt-pat")
        self.assertEqual(token.refresh_token, "jrt-pat")
        self.assertGreater(token.expires_at_ms, 0)

    async def test_reads_alternate_response_fields(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return json_response(
                {
                    "access_token": "jt-alt",
                    "refreshToken": "jrt-alt",
                    "expire_time": "2099-01-01T00:00:00Z",
                }
            )

        async with client_for(handler) as client:
            token = await auth.exchange_pat(client, "pt-alt")
        self.assertEqual(token.token, "jt-alt")
        self.assertEqual(token.refresh_token, "jrt-alt")
        self.assertGreater(token.expires_at_ms, 0)

    async def test_device_token_field_is_accepted_as_the_token(self) -> None:
        async with client_for(
            lambda request: json_response({"device_token": "jt-dev"})
        ) as client:
            token = await auth.exchange_pat(client, "pt-dev")
        self.assertEqual(token.token, "jt-dev")
        self.assertEqual(token.refresh_token, "")

    async def test_a_refused_pat_is_reported_as_such(self) -> None:
        for status in (400, 401, 403):
            with self.subTest(status=status):
                async with client_for(
                    lambda request, status=status: json_response(
                        {"message": "Bad request"}, status
                    )
                ) as client:
                    with self.assertRaises(auth.PatRefusedError) as caught:
                        await auth.exchange_pat(client, "pt-bad")
                self.assertEqual(caught.exception.status_code, status)

    async def test_a_token_without_the_prefix_never_reaches_qoder(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return json_response({})

        async with client_for(handler) as client:
            with self.assertRaises(auth.PatRefusedError):
                await auth.exchange_pat(client, "not-a-pat")
        self.assertEqual(calls, 0)

    async def test_an_empty_token_in_the_answer_is_an_error(self) -> None:
        async with client_for(lambda request: json_response({})) as client:
            with self.assertRaises(QoderError):
                await auth.exchange_pat(client, "pt-empty")

    async def test_a_server_error_is_an_http_error(self) -> None:
        async with client_for(lambda request: json_response({}, 500)) as client:
            with self.assertRaises(QoderHTTPError) as caught:
                await auth.exchange_pat(client, "pt-x")
        self.assertEqual(caught.exception.status_code, 500)

    def test_pat_shape(self) -> None:
        self.assertTrue(auth.pat_is_valid("pt-abc123"))
        self.assertTrue(auth.pat_is_valid("  pt-abc123  "))
        self.assertFalse(auth.pat_is_valid("invalid"))
        self.assertFalse(auth.pat_is_valid(""))


class UserInfoTest(unittest.IsolatedAsyncioTestCase):
    async def test_reads_the_identity_with_the_job_token(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["path"] = request.url.path
            seen["authorization"] = request.headers.get("authorization")
            return json_response(
                {"id": "user-123", "email": "test@example.com", "name": "Test User"}
            )

        async with client_for(handler) as client:
            identity = await auth.fetch_user_info(client, "jt-pat")
        self.assertEqual(seen["path"], "/api/v1/userinfo")
        self.assertEqual(seen["authorization"], "Bearer jt-pat")
        self.assertEqual(identity.uid, "user-123")
        self.assertEqual(identity.email, "test@example.com")
        self.assertEqual(identity.name, "Test User")
        self.assertEqual(identity.label, "test@example.com")

    async def test_uid_aliases(self) -> None:
        for field in ("user_id", "uid"):
            with self.subTest(field=field):
                async with client_for(
                    lambda request, field=field: json_response({field: "u-1"})
                ) as client:
                    identity = await auth.fetch_user_info(client, "jt")
                self.assertEqual(identity.uid, "u-1")
                self.assertEqual(identity.label, "u-1")

    async def test_a_missing_user_id_is_an_error(self) -> None:
        async with client_for(
            lambda request: json_response({"email": "no-id@example.com"})
        ) as client:
            with self.assertRaises(auth.IdentityError):
                await auth.fetch_user_info(client, "jt")

    async def test_a_refused_token_is_an_auth_error(self) -> None:
        async with client_for(lambda request: json_response({}, 401)) as client:
            with self.assertRaises(QoderAuthError):
                await auth.fetch_user_info(client, "jt-old")


class RefreshTest(unittest.IsolatedAsyncioTestCase):
    async def test_job_token_refresh_rotates_the_pair(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["path"] = request.url.path
            seen["method"] = request.method
            seen["body"] = json.loads(request.content)
            seen["authorization"] = request.headers.get("authorization")
            return json_response(
                {
                    "token": "new-job",
                    "refresh_token": "new-refresh",
                    "expires_in": 3600000,
                }
            )

        async with client_for(handler) as client:
            token = await auth.refresh_job_token(client, "old-refresh")
        self.assertEqual(seen["path"], "/api/v1/jobToken/refresh")
        self.assertEqual(seen["method"], "POST")
        self.assertEqual(seen["body"], {"refresh_token": "old-refresh"})
        self.assertIsNone(seen["authorization"])
        self.assertEqual(token.token, "new-job")
        self.assertEqual(token.refresh_token, "new-refresh")

    async def test_a_refused_refresh_means_the_sign_in_expired(self) -> None:
        for status in (401, 403):
            with self.subTest(status=status):
                async with client_for(
                    lambda request, status=status: json_response(
                        {"message": "refresh token expired"}, status
                    )
                ) as client:
                    with self.assertRaises(auth.RefreshRefusedError):
                        await auth.refresh_job_token(client, "old")

    async def test_an_incomplete_pair_is_an_error(self) -> None:
        for payload in ({"token": "jt"}, {"refresh_token": "jrt"}, {}):
            with self.subTest(payload=payload):
                async with client_for(
                    lambda request, payload=payload: json_response(payload)
                ) as client:
                    with self.assertRaises(QoderError):
                        await auth.refresh_job_token(client, "old")

    async def test_a_missing_refresh_token_asks_for_a_sign_in(self) -> None:
        async with client_for(lambda request: json_response({})) as client:
            with self.assertRaises(auth.RefreshRefusedError):
                await auth.refresh_job_token(client, "   ")

    async def test_device_token_refresh_reads_the_device_token_field(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["path"] = request.url.path
            seen["body"] = json.loads(request.content)
            seen["authorization"] = request.headers.get("authorization")
            return json_response({"device_token": "dt-new", "refresh_token": "drt-new"})

        async with client_for(handler) as client:
            token = await auth.refresh_device_token(client, "drt-old")
        self.assertEqual(seen["path"], "/api/v1/deviceToken/refresh")
        self.assertEqual(seen["body"], {"refresh_token": "drt-old"})
        self.assertIsNone(seen["authorization"])
        self.assertEqual(token.token, "dt-new")
        self.assertEqual(token.refresh_token, "drt-new")

    async def test_an_incomplete_device_pair_is_an_error(self) -> None:
        async with client_for(
            lambda request: json_response({"device_token": "dt-new"})
        ) as client:
            with self.assertRaises(QoderError):
                await auth.refresh_device_token(client, "drt-old")


class ExpiryTest(unittest.TestCase):
    def test_expires_in_is_milliseconds(self) -> None:
        now = 1_700_000_000_000
        self.assertEqual(
            auth.expires_at_ms({"expires_in": 86_400_000}, now_ms=now),
            now + 86_400_000,
        )

    def test_an_absolute_end_wins_over_expires_in(self) -> None:
        now = 1_700_000_000_000
        self.assertEqual(
            auth.expires_at_ms(
                {"expires_at": (now + 7_200_000) / 1000, "expires_in": 86_400_000},
                now_ms=now,
            ),
            now + 7_200_000,
        )

    def test_an_iso_date_is_read(self) -> None:
        now = 1_700_000_000_000
        at = auth.expires_at_ms({"expire_time": "2099-01-01T00:00:00Z"}, now_ms=now)
        self.assertGreater(at, now)

    def test_an_end_already_past_is_no_end(self) -> None:
        now = 1_700_000_000_000
        self.assertEqual(
            auth.expires_at_ms(
                {"expires_at": now - 1000, "expires_in": 60_000}, now_ms=now
            ),
            now + 60_000,
        )

    def test_no_stated_end_is_a_day(self) -> None:
        now = 1_700_000_000_000
        self.assertEqual(auth.expires_at_ms({}, now_ms=now), now + 24 * 60 * 60 * 1000)

    def test_device_expiry_reads_seconds(self) -> None:
        now = 1_700_000_000_000
        self.assertEqual(
            auth.device_expires_at_ms({"expires_in": 3600}, now_ms=now), now + 3_600_000
        )
        self.assertEqual(
            auth.device_expires_at_ms(
                {"expires_at": "2099-01-01T00:00:00Z"}, now_ms=now
            )
            > now,
            True,
        )
        self.assertEqual(
            auth.device_expires_at_ms({}, now_ms=now), now + 24 * 60 * 60 * 1000
        )


class DeviceFlowTest(unittest.IsolatedAsyncioTestCase):
    def test_authorization_url_shape(self) -> None:
        request = auth.authorization_url()
        parts = urlsplit(request.url)
        self.assertEqual(parts.netloc, "qoder.com")
        self.assertEqual(parts.path, "/device/selectAccounts")
        query = {key: value[0] for key, value in parse_qs(parts.query).items()}
        self.assertEqual(query["challenge_method"], "S256")
        self.assertEqual(query["client_id"], "732aef47-9cf2-46a2-95fe-4cebb5d0d1fa")
        self.assertEqual(query["nonce"], request.nonce)
        self.assertEqual(query["machine_id"], request.machine_id)
        self.assertNotIn("redirect_uri", query)
        self.assertGreaterEqual(len(request.verifier), 40)
        expected = (
            base64.urlsafe_b64encode(hashlib.sha256(request.verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        self.assertEqual(query["challenge"], expected)

    def test_authorization_url_can_name_a_machine_and_a_redirect(self) -> None:
        request = auth.authorization_url(
            machine_id="fixed-machine", redirect_uri="qoder-app://"
        )
        query = {
            key: value[0]
            for key, value in parse_qs(urlsplit(request.url).query).items()
        }
        self.assertEqual(query["machine_id"], "fixed-machine")
        self.assertEqual(query["redirect_uri"], "qoder-app://")

    def test_machine_id_is_a_uuid_v4(self) -> None:
        parsed = uuid.UUID(auth.new_machine_id())
        self.assertEqual(parsed.version, 4)
        self.assertNotEqual(auth.new_machine_id(), auth.new_machine_id())

    async def test_poll_waits_for_the_authorization(self) -> None:
        attempts = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            self.assertEqual(request.url.path, "/api/v1/deviceToken/poll")
            query = dict(request.url.params)
            self.assertEqual(query["nonce"], "nonce-1")
            self.assertEqual(query["verifier"], "verifier-1")
            self.assertEqual(query["challenge_method"], "S256")
            if attempts < 3:
                return json_response({"message": "pending"}, 404)
            return json_response(
                {"token": "dt-1", "refresh_token": "drt-1", "user_id": "u-1"}
            )

        delays: list[float] = []

        async def sleep(seconds: float) -> None:
            delays.append(seconds)

        async with client_for(handler) as client:
            token = await auth.poll_device_token(
                client, "nonce-1", "verifier-1", sleep=sleep, clock=lambda: 0.0
            )
        self.assertEqual(attempts, 3)
        self.assertEqual(delays, [2.0, 2.0])
        self.assertEqual(token.token, "dt-1")
        self.assertEqual(token.refresh_token, "drt-1")
        self.assertEqual(token.user_id, "u-1")

    async def test_poll_retries_a_transport_hiccup(self) -> None:
        attempts = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise httpx.ConnectError("boom", request=request)
            return json_response({"token": "dt-1"})

        async def sleep(seconds: float) -> None:
            return None

        async with client_for(handler) as client:
            token = await auth.poll_device_token(
                client, "n", "v", sleep=sleep, clock=lambda: 0.0
            )
        self.assertEqual(attempts, 2)
        self.assertEqual(token.token, "dt-1")

    async def test_poll_times_out(self) -> None:
        async def sleep(seconds: float) -> None:
            return None

        ticks = iter([0.0, 1.0, 1000.0])
        async with client_for(lambda request: json_response({}, 404)) as client:
            with self.assertRaises(QoderError) as caught:
                await auth.poll_device_token(
                    client, "n", "v", sleep=sleep, clock=lambda: next(ticks)
                )
        self.assertIn("timed out", str(caught.exception))

    async def test_device_token_is_traded_for_a_job_token(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["path"] = request.url.path
            seen["method"] = request.method
            seen["body"] = json.loads(request.content)
            seen["authorization"] = request.headers.get("authorization")
            return json_response(
                {"token": "jt-1", "refresh_token": "jrt-1", "expires_in": 86400000}
            )

        async with client_for(handler) as client:
            token = await auth.job_token_from_device(client, "dt-1")
        self.assertEqual(seen["path"], "/api/v1/me/jobToken")
        self.assertEqual(seen["method"], "POST")
        self.assertEqual(
            seen["body"], {"clientId": "732aef47-9cf2-46a2-95fe-4cebb5d0d1fa"}
        )
        self.assertEqual(seen["authorization"], "Bearer dt-1")
        self.assertEqual(token.token, "jt-1")

    async def test_a_refused_job_token_is_an_auth_error(self) -> None:
        async with client_for(lambda request: json_response({}, 401)) as client:
            with self.assertRaises(QoderAuthError):
                await auth.job_token_from_device(client, "dt-old")


if __name__ == "__main__":
    unittest.main()
