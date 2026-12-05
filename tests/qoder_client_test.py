"""Account-scoped operations on top of the protocol layer, against mock transports.

Run with the AstrBot checkout interpreter, through
``tests/run_integration_tests.py``: the module under test imports AstrBot's
logger.
"""

from __future__ import annotations

import json
import unittest
from collections.abc import Callable
from typing import Any, ClassVar

import httpx
from astrbot_plugin_qoder_oauth.src import qoder_client
from astrbot_plugin_qoder_oauth.src.credential_store import (
    DEVICE,
    PAT,
    CredentialSchemaError,
    CredentialSnapshot,
    ReauthenticationRequiredError,
)
from astrbot_plugin_qoder_oauth.src.qoder import auth, codec, models, protocol, usage
from astrbot_plugin_qoder_oauth.src.qoder.constants import (
    API_HOST,
    OPENAPI_HOST,
    WEB_HOST,
)
from astrbot_plugin_qoder_oauth.src.qoder.errors import (
    QoderAuthError,
    QoderHTTPError,
    QoderPlanError,
    QoderQuotaError,
    UnknownModelError,
)
from astrbot_plugin_qoder_oauth.src.qoder.models import ModelInfo

FAR = 4_000_000_000
MACHINE = "11111111-2222-4333-8444-555555555555"
JOB_TOKEN = {"token": "jt-new", "refresh_token": "jrt-new", "expires_in": 3_600_000}
IDENTITY = {"id": "u-1", "email": "a@example.com", "name": "A"}
MODEL = ModelInfo(key="qmodel_38max", display_name="Qwen3.8-Max")
FALLBACK = ModelInfo(key="qfmodel", display_name="qfmodel")


def client_for(
    handler: Callable[[httpx.Request], httpx.Response],
) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def json_response(payload: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=payload)


def snapshot(**overrides: Any) -> CredentialSnapshot:
    fields: dict[str, Any] = {
        "source_id": "acc-1",
        "job_token": "jt-1",
        "refresh_token": "jrt-1",
        "expires": FAR,
        "uid": "u-1",
        "email": "a@example.com",
        "name": "A",
        "machine_id": MACHINE,
        "personal_token": "",
        "device_token": "",
        "device_refresh_token": "",
        "device_expires": None,
        "cooldown_until": None,
        "cooldown_reason": None,
        "credential_mode": DEVICE,
    }
    fields.update(overrides)
    return CredentialSnapshot(**fields)


def sse(*lines: str) -> bytes:
    return ("\n".join(lines) + "\n").encode()


def data_line(inner: dict[str, Any]) -> str:
    return "data:" + json.dumps({"headers": {}, "body": json.dumps(inner)})


def chunk(content: str = "", finish_reason: Any = None) -> dict[str, Any]:
    choice: dict[str, Any] = {"index": 0, "delta": {"content": content}}
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    return {"id": "chatcmpl-1", "created": 1, "model": "auto", "choices": [choice]}


async def collect(stream: Any) -> list[dict[str, Any]]:
    return [json.loads(item) async for item in stream]


class PatSignInTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_pat_becomes_a_stored_record(self) -> None:
        paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            paths.append(request.url.path)
            if request.url.path == "/api/v1/jobToken/exchange":
                self.assertEqual(
                    json.loads(request.content), {"personal_token": "pt-x"}
                )
                return json_response(JOB_TOKEN)
            self.assertEqual(request.headers["authorization"], "Bearer jt-new")
            return json_response(IDENTITY)

        async with client_for(handler) as client:
            creds = await qoder_client.sign_in_with_pat(
                "  pt-x  ", machine_id=MACHINE, client=client
            )
        self.assertEqual(paths, ["/api/v1/jobToken/exchange", "/api/v1/userinfo"])
        self.assertEqual(creds["job_token"], "jt-new")
        self.assertEqual(creds["refresh_token"], "jrt-new")
        self.assertEqual(creds["uid"], "u-1")
        self.assertEqual(creds["email"], "a@example.com")
        self.assertEqual(creds["name"], "A")
        self.assertEqual(creds["machine_id"], MACHINE)
        self.assertEqual(creds["personal_token"], "pt-x")
        self.assertEqual(creds["credential_mode"], PAT)
        self.assertEqual(creds["device_token"], "")
        self.assertGreater(creds["expires"], 0)

    async def test_a_refused_pat_is_reported(self) -> None:
        async with client_for(
            lambda request: json_response({"message": "no"}, 401)
        ) as client:
            with self.assertRaises(auth.PatRefusedError):
                await qoder_client.sign_in_with_pat(
                    "pt-bad", machine_id=MACHINE, client=client
                )

    async def test_an_identity_without_a_uid_is_reported(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v1/userinfo":
                return json_response({"email": "a@example.com"})
            return json_response(JOB_TOKEN)

        async with client_for(handler) as client:
            with self.assertRaises(auth.IdentityError):
                await qoder_client.sign_in_with_pat(
                    "pt-x", machine_id=MACHINE, client=client
                )


class DeviceSignInTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_device_login_becomes_a_stored_record(self) -> None:
        paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            paths.append(request.url.path)
            if request.url.path == "/api/v1/deviceToken/poll":
                return json_response(
                    {"token": "dt-1", "refresh_token": "drt-1", "expires_in": 3600}
                )
            if request.url.path == "/api/v1/me/jobToken":
                self.assertEqual(request.headers["authorization"], "Bearer dt-1")
                return json_response(JOB_TOKEN)
            return json_response(IDENTITY)

        authorization = auth.authorization_url(machine_id=MACHINE)
        delays: list[float] = []

        async def sleep(seconds: float) -> None:
            delays.append(seconds)

        async with client_for(handler) as client:
            creds = await qoder_client.sign_in_with_device(
                authorization,
                client=client,
                sleep=sleep,
                clock=lambda: 0.0,
            )
        self.assertEqual(
            paths,
            ["/api/v1/deviceToken/poll", "/api/v1/me/jobToken", "/api/v1/userinfo"],
        )
        self.assertEqual(delays, [])
        self.assertEqual(creds["job_token"], "jt-new")
        self.assertEqual(creds["device_token"], "dt-1")
        self.assertEqual(creds["device_refresh_token"], "drt-1")
        self.assertGreater(creds["device_expires"], 0)
        self.assertEqual(creds["machine_id"], MACHINE)
        self.assertEqual(creds["credential_mode"], DEVICE)
        self.assertEqual(creds["personal_token"], "")

    async def test_a_device_login_times_out(self) -> None:
        async def sleep(_seconds: float) -> None:
            return None

        ticks = iter([0.0, 1.0, 100_000.0])
        async with client_for(lambda request: json_response({}, 404)) as client:
            with self.assertRaises(auth.DeviceAuthTimeout):
                await qoder_client.sign_in_with_device(
                    auth.authorization_url(),
                    client=client,
                    sleep=sleep,
                    clock=lambda: next(ticks),
                )


class RefreshTest(unittest.IsolatedAsyncioTestCase):
    async def test_the_job_refresh_token_is_tried_first(self) -> None:
        paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            paths.append(request.url.path)
            self.assertEqual(json.loads(request.content), {"refresh_token": "jrt-old"})
            return json_response(JOB_TOKEN)

        creds = {
            "job_token": "jt-old",
            "refresh_token": "jrt-old",
            "personal_token": "pt-x",
            "uid": "u-1",
            "credential_mode": PAT,
        }
        async with client_for(handler) as client:
            refreshed = await qoder_client.refresh_credentials(creds, client=client)
        self.assertEqual(paths, ["/api/v1/jobToken/refresh"])
        self.assertEqual(refreshed["job_token"], "jt-new")
        self.assertEqual(refreshed["refresh_token"], "jrt-new")
        self.assertEqual(refreshed["personal_token"], "pt-x")
        self.assertEqual(refreshed["uid"], "u-1")
        self.assertGreater(refreshed["expires"], 0)

    async def test_a_refused_refresh_token_falls_back_to_the_pat(self) -> None:
        paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            paths.append(request.url.path)
            if request.url.path == "/api/v1/jobToken/refresh":
                return json_response({"message": "expired"}, 401)
            self.assertEqual(json.loads(request.content), {"personal_token": "pt-x"})
            return json_response(JOB_TOKEN)

        creds = {
            "job_token": "jt-old",
            "refresh_token": "jrt-old",
            "personal_token": "pt-x",
        }
        async with client_for(handler) as client:
            refreshed = await qoder_client.refresh_credentials(creds, client=client)
        self.assertEqual(
            paths, ["/api/v1/jobToken/refresh", "/api/v1/jobToken/exchange"]
        )
        self.assertEqual(refreshed["job_token"], "jt-new")
        self.assertEqual(refreshed["personal_token"], "pt-x")

    async def test_a_pat_is_used_when_there_is_no_refresh_token(self) -> None:
        paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            paths.append(request.url.path)
            return json_response(JOB_TOKEN)

        async with client_for(handler) as client:
            await qoder_client.refresh_credentials(
                {"job_token": "jt-old", "personal_token": "pt-x"}, client=client
            )
        self.assertEqual(paths, ["/api/v1/jobToken/exchange"])

    async def test_a_refused_pat_asks_for_a_sign_in(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return json_response({"message": "revoked"}, 401)

        async with client_for(handler) as client:
            with self.assertRaises(ReauthenticationRequiredError) as caught:
                await qoder_client.refresh_credentials(
                    {"job_token": "jt", "personal_token": "pt-x"}, client=client
                )
        self.assertEqual(caught.exception.credential_mode, PAT)

    async def test_nothing_left_to_renew_asks_for_a_sign_in(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return json_response({})

        async with client_for(handler) as client:
            with self.assertRaises(ReauthenticationRequiredError) as caught:
                await qoder_client.refresh_credentials(
                    {"job_token": "jt", "credential_mode": DEVICE}, client=client
                )
        self.assertEqual(calls, 0)
        self.assertEqual(caught.exception.credential_mode, DEVICE)

    async def test_a_network_failure_is_not_mistaken_for_a_refusal(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("boom", request=request)

        async with client_for(handler) as client:
            with self.assertRaises(httpx.ConnectError):
                await qoder_client.refresh_credentials(
                    {"job_token": "jt", "refresh_token": "jrt"}, client=client
                )

    async def test_a_device_token_pair_is_rotated(self) -> None:
        async with client_for(
            lambda request: json_response(
                {
                    "device_token": "dt-new",
                    "refresh_token": "drt-new",
                    "expires_in": 3600,
                }
            )
        ) as client:
            rotated = await qoder_client.refresh_device_credentials(
                "drt-old", client=client
            )
        self.assertEqual(rotated["device_token"], "dt-new")
        self.assertEqual(rotated["device_refresh_token"], "drt-new")
        self.assertGreater(rotated["device_expires"], 0)

    async def test_a_refused_device_refresh_asks_for_a_sign_in(self) -> None:
        async with client_for(
            lambda request: json_response({"message": "expired"}, 403)
        ) as client:
            with self.assertRaises(ReauthenticationRequiredError) as caught:
                await qoder_client.refresh_device_credentials("drt-old", client=client)
        self.assertEqual(caught.exception.credential_mode, DEVICE)


class UsageTest(unittest.IsolatedAsyncioTestCase):
    ENVELOPE: ClassVar[dict[str, Any]] = {
        "displayMode": "qoder",
        "qoderUsage": {
            "userType": "pro",
            "userQuota": {
                "name": "Credits",
                "total": 100,
                "used": 100,
                "unit": "credits",
            },
        },
    }

    async def test_the_device_token_is_preferred_while_it_is_live(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["host"] = request.url.host
            seen["path"] = request.url.path
            seen["authorization"] = request.headers["authorization"]
            return json_response(self.ENVELOPE)

        async with client_for(handler) as client:
            usage = await qoder_client.fetch_usage(
                snapshot(device_token="dt-1", device_expires=FAR), client=client
            )
        self.assertEqual(seen["host"], "openapi.qoder.sh")
        self.assertEqual(seen["path"], "/sash/api/v2/me/usage")
        self.assertEqual(seen["authorization"], "Bearer dt-1")
        self.assertEqual(usage["plan"], "pro")
        self.assertTrue(usage["exhausted"])
        self.assertEqual(
            usage["pools"],
            [
                {
                    "name": "Credits",
                    "titles": {},
                    "used": 100.0,
                    "total": 100.0,
                    "remaining": 0.0,
                    "unit": "credits",
                    "resets_at_ms": 0,
                    "expires_at_ms": 0,
                }
            ],
        )

    async def test_a_spent_device_token_falls_back_to_the_job_token(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["authorization"] = request.headers["authorization"]
            return json_response(self.ENVELOPE)

        async with client_for(handler) as client:
            await qoder_client.fetch_usage(
                snapshot(device_token="dt-1", device_expires=1), client=client
            )
        self.assertEqual(seen["authorization"], "Bearer jt-1")

    async def test_a_refused_token_is_an_auth_error(self) -> None:
        async with client_for(lambda request: json_response({}, 401)) as client:
            with self.assertRaises(QoderAuthError):
                await qoder_client.fetch_usage(snapshot(), client=client)


class CatalogueTest(unittest.IsolatedAsyncioTestCase):
    async def test_the_catalogue_is_read_with_a_signed_request(self) -> None:
        seen: dict[str, Any] = {}
        listing = {
            "chat": [
                {"key": "auto", "display_name": "Auto", "enable": True},
                {"key": "qfmodel", "display_name": "Qwen3.8-Flash", "enable": True},
            ]
        }

        def handler(request: httpx.Request) -> httpx.Response:
            seen["host"] = request.url.host
            seen["path"] = request.url.path
            seen["query"] = request.url.query.decode()
            seen["authorization"] = request.headers["authorization"]
            return json_response(listing)

        async with client_for(handler) as client:
            models = await qoder_client.fetch_models(snapshot(), client=client)
        self.assertEqual(seen["host"], "api3.qoder.sh")
        self.assertEqual(seen["path"], "/algo/api/v2/model/list")
        self.assertEqual(seen["query"], "Encode=1")
        self.assertTrue(seen["authorization"].startswith("Bearer COSY."))
        self.assertEqual([model.id for model in models], ["Qwen3.8-Flash"])

    async def test_a_display_name_resolves_to_its_catalogue_key(self) -> None:
        listing = {
            "chat": [
                {"key": "qmodel_38max", "display_name": "Qwen3.8-Max", "enable": True}
            ]
        }
        async with client_for(lambda request: json_response(listing)) as client:
            selected = await qoder_client.model_info(client, snapshot(), "Qwen3.8-Max")
        self.assertEqual(selected.key, "qmodel_38max")
        # The offline fallback is already a key; it needs no working catalogue.
        async with client_for(lambda request: json_response({}, 503)) as client:
            fallback = await qoder_client.model_info(
                client, snapshot(), "qoder/qfmodel"
            )
        self.assertEqual(fallback.key, "qfmodel")

    async def test_each_account_reads_its_own_catalogue(self) -> None:
        listings = {
            "u-a": {
                "chat": [
                    {
                        "key": "qmodel_38max",
                        "display_name": "Qwen3.8-Max",
                        "enable": True,
                    }
                ]
            },
            "u-b": {
                "chat": [
                    {
                        "key": "mmodel_latest",
                        "display_name": "MiniMax-M4",
                        "enable": True,
                    }
                ]
            },
        }
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            uid = request.headers["cosy-user"]
            calls.append(uid)
            return json_response(listings[uid])

        async with client_for(handler) as client:
            first = await qoder_client.model_info(
                client, snapshot(uid="u-a"), "Qwen3.8-Max"
            )
            again = await qoder_client.model_info(
                client, snapshot(uid="u-a"), "Qwen3.8-Max"
            )
            other = await qoder_client.model_info(
                client, snapshot(uid="u-b"), "MiniMax-M4"
            )
            # The other account's model is not this account's; Qoder is asked
            # once more before it is refused.
            with self.assertRaises(UnknownModelError) as caught:
                await qoder_client.model_info(client, snapshot(uid="u-a"), "MiniMax-M4")
        self.assertEqual(
            (first.key, again.key, other.key),
            ("qmodel_38max", "qmodel_38max", "mmodel_latest"),
        )
        self.assertEqual(calls, ["u-a", "u-b", "u-a"])
        self.assertEqual(caught.exception.model, "MiniMax-M4")

    async def test_a_listing_qoder_will_not_serve_is_the_shipped_one(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return json_response({}, 503)

        async with client_for(handler) as client:
            entries, offline = await qoder_client.catalogue(
                snapshot(uid="u-3"), client=client
            )
            # The shipped catalogue is not kept: the next request asks again.
            selected = await qoder_client.model_info(
                client, snapshot(uid="u-3"), "MiniMax-M4"
            )
        self.assertTrue(offline)
        self.assertEqual(entries, models.offline_models())
        self.assertEqual(selected.key, "mmodel_latest")
        self.assertEqual(calls, 2)

    async def test_an_account_without_an_identity_is_rejected_before_the_call(
        self,
    ) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return json_response({})

        async with client_for(handler) as client:
            with self.assertRaises(CredentialSchemaError):
                await qoder_client.fetch_models(snapshot(uid=""), client=client)
        self.assertEqual(calls, 0)


class StreamChatTest(unittest.IsolatedAsyncioTestCase):
    PAYLOAD: ClassVar[dict[str, Any]] = {
        "model": "qoder/qmodel_38max",
        "messages": [{"role": "user", "content": "hi"}],
    }

    async def test_a_turn_is_encoded_signed_and_translated(self) -> None:
        seen: dict[str, Any] = {}
        opened = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["method"] = request.method
            seen["authorization"] = request.headers["authorization"]
            seen["cosy_key"] = request.headers["cosy-key"]
            seen["model_key"] = request.headers["x-model-key"]
            seen["accept"] = request.headers["accept"]
            seen["body"] = codec.decode_request_body(
                request.content.decode("ascii")
            ).decode()
            return httpx.Response(
                200,
                content=sse(
                    data_line(chunk("Hel")),
                    data_line(chunk("lo", finish_reason="stop")),
                    'data:{"body":"DONE"}',
                ),
                headers={"content-type": "text/event-stream"},
            )

        async with client_for(handler) as client:
            chunks = await collect(
                qoder_client.stream_chat(
                    client,
                    snapshot(),
                    self.PAYLOAD,
                    model=MODEL,
                    on_open=lambda seen=opened: seen.append(True),
                )
            )
        self.assertEqual(
            seen["url"],
            f"{API_HOST}/algo/api/v2/service/pro/sse/agent_chat_generation"
            "?FetchKeys=llm_model_result&AgentId=agent_common&Encode=1",
        )
        self.assertEqual(seen["method"], "POST")
        self.assertTrue(seen["authorization"].startswith("Bearer COSY."))
        self.assertTrue(seen["cosy_key"])
        self.assertEqual(seen["model_key"], "qmodel_38max")
        self.assertEqual(seen["accept"], "text/event-stream")
        body = json.loads(seen["body"])
        self.assertIn("qmodel_38max", seen["body"])
        self.assertIsInstance(body, dict)
        self.assertEqual(opened, [True])
        self.assertEqual(
            "".join(c["choices"][0]["delta"].get("content", "") for c in chunks),
            "Hello",
        )
        self.assertEqual(chunks[-1]["choices"][0]["finish_reason"], "stop")

    async def test_a_tool_call_frame_becomes_a_tool_call(self) -> None:
        frame = (
            protocol.TOOL_CALL_OPEN
            + '{"name":"get_weather","arguments":{"city":"Paris"}}'
            + protocol.TOOL_CALL_CLOSE
        )
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "parameters": {
                        "type": "object",
                        "properties": {"city": {"type": "string"}},
                    },
                },
            }
        ]

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertIn(
                "get_weather",
                codec.decode_request_body(request.content.decode()).decode(),
            )
            return httpx.Response(
                200,
                content=sse(
                    data_line(chunk(frame)),
                    data_line(chunk("", finish_reason="stop")),
                ),
                headers={"content-type": "text/event-stream"},
            )

        async with client_for(handler) as client:
            chunks = await collect(
                qoder_client.stream_chat(
                    client,
                    snapshot(),
                    {**self.PAYLOAD, "tools": tools},
                    model=MODEL,
                )
            )
        calls = [
            call
            for item in chunks
            for call in item["choices"][0]["delta"].get("tool_calls", [])
        ]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["function"]["name"], "get_weather")
        self.assertEqual(
            json.loads(calls[0]["function"]["arguments"]), {"city": "Paris"}
        )
        self.assertEqual(chunks[-1]["choices"][0]["finish_reason"], "tool_calls")

    async def test_status_codes_map_to_their_errors(self) -> None:
        cases = (
            (401, "", QoderAuthError, 401),
            (403, "", QoderPlanError, 403),
            (429, "", QoderQuotaError, 429),
            (500, "", QoderHTTPError, 500),
            (403, "10605", QoderHTTPError, 503),
            (403, "112", QoderQuotaError, 429),
        )
        for status, code, error, classified_status in cases:
            with self.subTest(status=status, code=code):

                def handler(
                    request: httpx.Request, status: int = status, code: str = code
                ) -> httpx.Response:
                    return httpx.Response(status, json={"code": code, "message": "no"})

                opened = []
                async with client_for(handler) as client:
                    with self.assertRaises(error) as caught:
                        await collect(
                            qoder_client.stream_chat(
                                client,
                                snapshot(),
                                self.PAYLOAD,
                                model=FALLBACK,
                                on_open=lambda seen=opened: seen.append(True),
                            )
                        )
                self.assertEqual(caught.exception.status_code, classified_status)
                self.assertEqual(opened, [], "a refused call never opens the stream")

    async def test_a_login_expired_body_ends_the_stream(self) -> None:
        async with client_for(
            lambda request: httpx.Response(
                200,
                content=sse('data:{"code":"105","message":"Login expired"}'),
                headers={"content-type": "text/event-stream"},
            )
        ) as client:
            with self.assertRaises(QoderAuthError):
                await collect(
                    qoder_client.stream_chat(
                        client, snapshot(), self.PAYLOAD, model=FALLBACK
                    )
                )


class LastCostTest(unittest.TestCase):
    def test_what_the_last_request_cost_is_kept_per_account(self) -> None:
        self.assertIsNone(qoder_client.last_cost("acc-cost"))
        qoder_client.record_cost(
            "acc-cost", {"credits": 9.73, "original_credits": 12.16, "billable": True}
        )
        qoder_client.record_cost("acc-other", {"credits": 0.5})
        # A usage reading without credits is not a cost.
        qoder_client.record_cost("acc-cost", {"prompt_tokens": 10})
        cost = qoder_client.last_cost("acc-cost")
        assert cost is not None
        self.assertEqual((cost["credits"], cost["original_credits"]), (9.73, 12.16))
        other = qoder_client.last_cost("acc-other")
        assert other is not None
        self.assertEqual((other["credits"], other["original_credits"]), (0.5, 0.5))


class HelperTest(unittest.TestCase):
    def test_the_chat_url_keeps_the_query(self) -> None:
        self.assertEqual(
            qoder_client.chat_url("https://example.test/"),
            "https://example.test/algo/api/v2/service/pro/sse/agent_chat_generation"
            "?FetchKeys=llm_model_result&AgentId=agent_common&Encode=1",
        )

    def test_errors_are_sorted_by_what_the_plugin_may_do(self) -> None:
        cases = (
            (QoderAuthError("x"), "credential"),
            (QoderQuotaError("x"), "usage_limit"),
            (QoderPlanError("x"), "plan"),
            (QoderHTTPError(503, "x"), "temporary"),
            (QoderHTTPError(429, "x"), "rate_limit"),
            (QoderHTTPError(400, "x"), "fatal"),
            (httpx.ReadTimeout("x"), "temporary"),
            (httpx.ConnectError("x"), "temporary"),
            (ValueError("x"), "fatal"),
        )
        for exc, expected in cases:
            with self.subTest(exc=exc):
                self.assertEqual(qoder_client.classify_error(exc), expected)

    def test_a_log_summary_is_short_and_names_the_type(self) -> None:
        summary = qoder_client.safe_error_summary(ValueError("x" * 1000))
        self.assertTrue(summary.startswith("ValueError: "))
        self.assertEqual(len(summary), len("ValueError: ") + 300)

    def test_the_signing_identity_comes_from_the_snapshot(self) -> None:
        user = qoder_client.user_for(snapshot())
        self.assertEqual(user.uid, "u-1")
        self.assertEqual(user.token, "jt-1")
        self.assertEqual(user.machine_id, MACHINE)
        with self.assertRaises(CredentialSchemaError):
            qoder_client.user_for(snapshot(machine_id=""))

    def test_hosts_stay_on_the_international_site(self) -> None:
        self.assertEqual(API_HOST, "https://api3.qoder.sh")
        self.assertEqual(OPENAPI_HOST, "https://openapi.qoder.sh")
        self.assertEqual(WEB_HOST, "https://qoder.com")

    def test_a_package_with_nothing_left_shows_no_expiry(self) -> None:
        spent = usage.QuotaPool(
            name="act-1", used=1000, total=1000, expires_at_ms=1796659139000
        )
        left = usage.QuotaPool(
            name="act-2", used=0, total=1000, expires_at_ms=1796659139000
        )
        pools = qoder_client.usage_to_dict(usage.Usage(pools=(spent, left)))["pools"]
        self.assertEqual([pool["expires_at_ms"] for pool in pools], [0, 1796659139000])
