"""End-to-end checks of the plugin, and the account layer's regressions, against
a real AstrBot checkout.

Run with AstrBot's own interpreter from anywhere; the script creates an
isolated working directory so it never touches an installed AstrBot's data:

    /path/to/AstrBot/.venv/bin/python tests/run_integration_tests.py

Qoder itself is replaced by an ``httpx.MockTransport``: no network, no real
account and no real credential.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WORKDIR = Path(tempfile.mkdtemp(prefix="qoder-oauth-integration-"))
os.chdir(WORKDIR)
os.environ["QODER_OAUTH_CREDENTIAL_KEY_FILE"] = str(WORKDIR / "credential.key")
sys.path.insert(0, str(ROOT.parent))

import httpx
from astrbot.core.agent.message import (
    AssistantMessageSegment,
    ToolCall,
    ToolCallMessageSegment,
)
from astrbot.core.config.astrbot_config import AstrBotConfig
from astrbot.core.message.components import Plain
from astrbot.core.provider.entities import ToolCallsResult
from astrbot.core.star.star_manager import PluginManager
from astrbot_plugin_qoder_oauth.src import (
    login,
    messages,
    provider,
    qoder_client,
    runtime,
    usage,
)
from astrbot_plugin_qoder_oauth.src.credential_store import (
    CredentialCooldownError,
    CredentialSourceError,
    ReauthenticationRequiredError,
    is_sealed,
)
from astrbot_plugin_qoder_oauth.src.provider_routing import (
    RoutingExhaustedError,
    SourceAttemptLimitError,
)
from astrbot_plugin_qoder_oauth.src.qoder import codec, protocol
from astrbot_plugin_qoder_oauth.src.qoder.errors import QoderPlanError
from astrbot_plugin_qoder_oauth.tests import qoder_client_test

PT = runtime.PROVIDER_TYPE
MODEL_ID = "qoder/qfmodel"
FAR = 4_000_000_000
#: A 1x1 PNG, as a data URL.
IMAGE = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
USAGE_ENVELOPE = {
    "displayMode": "qoder",
    "qoderUsage": {
        "userType": "pro",
        "userQuota": {"name": "Credits", "total": 100, "used": 25, "unit": "credits"},
    },
}
USAGE_SPENT = {
    "displayMode": "qoder",
    "qoderUsage": {
        "userType": "pro",
        "userQuota": {"name": "Credits", "total": 100, "used": 100, "unit": "credits"},
    },
}
CATALOGUE = {
    "chat": [
        {"key": "auto", "display_name": "Auto", "enable": True},
        {"key": "qfmodel", "display_name": "Qwen3.8-Flash", "enable": True},
        {"key": "qmodel_38max", "display_name": "Qwen3.8-Max", "enable": True},
    ]
}
TOOLS = [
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


def sse(*lines: str) -> bytes:
    return ("\n".join(lines) + "\n").encode()


def data_line(inner: dict[str, Any]) -> str:
    return "data:" + json.dumps({"headers": {}, "body": json.dumps(inner)})


def chunk(content: str = "", finish_reason: Any = None) -> dict[str, Any]:
    choice: dict[str, Any] = {"index": 0, "delta": {"content": content}}
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    return {"id": "chatcmpl-1", "created": 1, "model": "auto", "choices": [choice]}


def text_reply(text: str) -> bytes:
    return sse(
        data_line(chunk(text[: len(text) // 2])),
        data_line(chunk(text[len(text) // 2 :], finish_reason="stop")),
        'data:{"body":"DONE"}',
    )


def billed_reply(text: str, credits: float, original: float) -> bytes:
    final = chunk(text, finish_reason="stop")
    final["usage"] = {
        "prompt_tokens": 12,
        "completion_tokens": 3,
        "credits": credits,
        "original_credits": original,
        "billable": True,
    }
    return sse(data_line(final), 'data:{"body":"DONE"}')


def tool_reply(name: str, arguments: dict[str, Any]) -> bytes:
    """A native tool call, as Qoder's stream carries it."""
    call = {
        "index": 0,
        "id": "call_function_1",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }
    return sse(
        data_line(
            {
                "id": "chatcmpl-1",
                "created": 1,
                "model": "auto",
                "choices": [{"index": 0, "delta": {"tool_calls": [call]}}],
            }
        ),
        data_line(chunk("", finish_reason="tool_calls")),
    )


def frame_reply(name: str, arguments: dict[str, Any]) -> bytes:
    """A tool call a model wrote as a frame in its text."""
    frame = (
        protocol.TOOL_CALL_OPEN
        + json.dumps({"name": name, "arguments": arguments})
        + protocol.TOOL_CALL_CLOSE
    )
    return sse(data_line(chunk(frame)), data_line(chunk("", finish_reason="stop")))


def record(
    *,
    job_token: str = "jt-1",
    refresh_token: str = "jrt-1",
    uid: str = "u-1",
    email: str = "a@example.com",
    personal_token: str = "",
    expires: int = FAR,
) -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "job_token": job_token,
            "refresh_token": refresh_token,
            "uid": uid,
            "email": email,
            "name": email,
            "machine_id": "11111111-2222-4333-8444-555555555555",
            "personal_token": personal_token,
            "credential_mode": "pat" if personal_token else "device",
            "expires": expires,
        }
    )


def account(
    source_id: str,
    *,
    uid: str = "u-1",
    routing_mode: str = "fixed",
    **fields: Any,
) -> dict[str, Any]:
    return {
        "id": source_id,
        "type": PT,
        "name": f"{uid}@example.com",
        "enable": True,
        "key": record(uid=uid, **fields),
        "credential_mode": "device",
        "oauth_routing_mode": routing_mode,
    }


class FakeQoder:
    """A Qoder server that answers exactly what a test tells it to."""

    def __init__(self) -> None:
        self.chat_status: dict[str, int] = {}
        self.chat_reply = text_reply("Hello")
        self.refresh_status = 200
        self.usage_envelope = USAGE_ENVELOPE
        self.catalogue_status = 200
        self.catalogue = CATALOGUE
        self.catalogue_login_expired = False
        self.requests: list[dict[str, Any]] = []
        self.chat_calls = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        uid = request.headers.get("cosy-user", "")
        body = request.content
        self.requests.append(
            {
                "method": request.method,
                "path": path,
                "uid": uid,
                "authorization": request.headers.get("authorization", ""),
                "body": body,
            }
        )
        if path == "/algo/api/v2/service/pro/sse/agent_chat_generation":
            self.chat_calls += 1
            status = self.chat_status.get(uid, 200)
            if status != 200:
                return httpx.Response(status, json={"message": "refused"})
            return httpx.Response(
                200,
                content=self.chat_reply,
                headers={"content-type": "text/event-stream"},
            )
        if path == "/api/v1/jobToken/refresh":
            if self.refresh_status != 200:
                return httpx.Response(self.refresh_status, json={"message": "no"})
            return httpx.Response(
                200,
                json={
                    "token": "jt-2",
                    "refresh_token": "jrt-2",
                    "expires_in": 3_600_000,
                },
            )
        if path == "/api/v1/jobToken/exchange":
            # Every distinct token belongs to its own Qoder account.
            suffix = json.loads(request.content)["personal_token"].removeprefix("pt-")
            return httpx.Response(
                200,
                json={
                    "token": f"jt-{suffix}",
                    "refresh_token": f"jrt-{suffix}",
                    "expires_in": 3_600_000,
                },
            )
        if path == "/api/v1/userinfo":
            suffix = request.headers["authorization"].removeprefix("Bearer jt-")
            return httpx.Response(
                200,
                json={
                    "id": f"u-{suffix}",
                    "email": f"{suffix}@example.com",
                    "name": suffix.upper(),
                },
            )
        if path == "/sash/api/v2/me/usage":
            return httpx.Response(200, json=self.usage_envelope)
        if path == "/algo/api/v2/model/list":
            if self.catalogue_status != 200:
                return httpx.Response(self.catalogue_status, json={"message": "no"})
            if (
                self.catalogue_login_expired
                and "/api/v1/jobToken/refresh" not in self.paths()
            ):
                return httpx.Response(
                    200, json={"code": "105", "message": "Login expired"}
                )
            return httpx.Response(200, json=self.catalogue)
        if path == "/api/v1/deviceToken/poll":
            return httpx.Response(
                200,
                json={"token": "dt-1", "refresh_token": "drt-1", "expires_in": 3600},
            )
        if path == "/api/v1/me/jobToken":
            return httpx.Response(
                200,
                json={
                    "token": "jt-dev",
                    "refresh_token": "jrt-dev",
                    "expires_in": 3_600_000,
                },
            )
        return httpx.Response(404, json={"message": f"unexpected {path}"})

    def paths(self) -> list[str]:
        return [item["path"] for item in self.requests]

    def chat_bodies(self) -> list[str]:
        return [
            codec.decode_request_body(item["body"].decode("ascii")).decode()
            for item in self.requests
            if item["path"].endswith("agent_chat_generation")
        ]


class _Tools:
    def empty(self) -> bool:
        return False

    def openai_schema(self) -> list[dict[str, Any]]:
        return TOOLS


class _ConfigManager:
    def __init__(self, conf: Any) -> None:
        self.default_conf = conf


class _Context:
    def __init__(self, conf: Any) -> None:
        self.astrbot_config_mgr = _ConfigManager(conf)
        self.provider_manager = None


class MetadataTest(unittest.TestCase):
    """AstrBot's own loader must accept the plugin's metadata."""

    def test_the_loader_accepts_the_declared_view(self) -> None:
        from astrbot.dashboard.services.plugin_page_service import PluginPageService

        metadata = PluginManager._load_plugin_metadata(plugin_path=str(ROOT))
        self.assertEqual(
            [(view.name, view.target, view.icon) for view in metadata.views],
            [("providers", "plugin_page", "views/providers/icon.svg")],
        )
        metadata.root_dir_name = ROOT.name
        metadata.reserved = False
        metadata.activated = True
        service = object.__new__(PluginPageService)
        service.plugin_manager = SimpleNamespace(plugin_store_path=ROOT.parent)
        service._jwt_secret = lambda: "test-secret"
        serialized = asyncio.run(service.serialize_plugin_pages(metadata))
        self.assertEqual(
            [(page["name"], page["target"]) for page in serialized],
            [("providers", "plugin_page")],
        )
        self.assertTrue(serialized[0].get("icon_url"))


class PluginTestCase(unittest.IsolatedAsyncioTestCase):
    accounts: tuple[dict[str, Any], ...] = (account("acc-1"),)

    async def asyncSetUp(self) -> None:
        qoder_client._CATALOGUES.clear()
        self.qoder = FakeQoder()
        self.config_path = WORKDIR / f"cmd_config_{self.id().rsplit('.', 1)[-1]}.json"
        self.conf = AstrBotConfig(
            config_path=str(self.config_path),
            default_config={
                "provider_sources": [
                    {
                        "id": PT,
                        "type": PT,
                        "oauth_gateway": True,
                        "key": "",
                        "oauth_accounts": [dict(a) for a in self.accounts],
                        "oauth_routing": {
                            "default_account_id": self.accounts[0]["id"]
                            if self.accounts
                            else None,
                            "models": {},
                        },
                    }
                ],
                "provider": [
                    {
                        "id": MODEL_ID,
                        "type": PT,
                        "provider_source_id": PT,
                        "model": MODEL_ID,
                        "enable": True,
                    }
                ],
            },
        )
        self.context = _Context(self.conf)
        runtime.configure(self.context, {"chat_language": "en-US"})
        await runtime.initialize(self.context)
        self.coordinator = runtime.get_coordinator()

        def create_client(*_args: Any, **_kwargs: Any) -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=httpx.MockTransport(self.qoder.handler))

        self._original_create = provider.create_proxy_client
        self._original_new_client = qoder_client.new_client
        provider.create_proxy_client = create_client
        qoder_client.new_client = lambda *_args, **_kwargs: create_client()

    async def asyncTearDown(self) -> None:
        await login.terminate()
        provider.create_proxy_client = self._original_create
        qoder_client.new_client = self._original_new_client
        runtime.terminate()

    def make_provider(self) -> provider.ProviderQoder:
        return provider.ProviderQoder(
            {
                "id": MODEL_ID,
                "type": PT,
                "provider_source_id": PT,
                "model": MODEL_ID,
                "timeout": 5,
            },
            {},
        )

    async def stream(self, instance: Any, **kwargs: Any) -> list[Any]:
        kwargs.setdefault("contexts", [])
        return [response async for response in instance.text_chat_stream(**kwargs)]

    @staticmethod
    def chain_text(response: Any) -> str:
        return "".join(
            part.text for part in response.result_chain.chain if isinstance(part, Plain)
        )


class StreamingTest(PluginTestCase):
    async def test_a_turn_streams_chunks_then_the_final_response(self) -> None:
        instance = self.make_provider()
        responses = await self.stream(instance, prompt="hi")
        chunks = [r for r in responses if r.is_chunk]
        final = responses[-1]
        self.assertEqual("".join(r.completion_text for r in chunks), "Hello")
        self.assertTrue(all(r.role == "assistant" for r in chunks))
        self.assertFalse(final.is_chunk)
        self.assertEqual(final.role, "assistant")
        self.assertEqual(self.chain_text(final), "Hello")
        await instance.terminate()

    async def test_the_request_is_signed_and_carries_the_conversation(self) -> None:
        instance = self.make_provider()
        await self.stream(instance, prompt="hi", system_prompt="be brief")
        request = self.qoder.requests[-1]
        self.assertTrue(request["authorization"].startswith("Bearer COSY."))
        self.assertEqual(request["uid"], "u-1")
        body = self.qoder.chat_bodies()[-1]
        self.assertIn("be brief", body)
        self.assertIn("hi", body)
        self.assertIn("qfmodel", body)

    async def test_text_chat_returns_the_final_response(self) -> None:
        instance = self.make_provider()
        response = await instance.text_chat(prompt="hi", contexts=[])
        self.assertEqual(self.chain_text(response), "Hello")

    async def test_audio_input_is_refused_before_the_call(self) -> None:
        instance = self.make_provider()
        with self.assertRaises(Exception) as caught:
            await self.stream(instance, prompt="listen", audio_urls=["https://x/y.wav"])
        self.assertEqual(
            str(caught.exception), messages.text("error.media_unsupported")
        )
        self.assertEqual(self.qoder.chat_calls, 0)

    async def test_images_reach_the_wire(self) -> None:
        instance = self.make_provider()
        await self.stream(
            instance,
            prompt="what colour is this?",
            image_urls=[IMAGE],
            contexts=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "earlier"},
                        {"type": "image_url", "image_url": {"url": IMAGE}},
                    ],
                }
            ],
        )
        body = json.loads(self.qoder.chat_bodies()[-1])
        history, current = [m for m in body["messages"] if m["role"] == "user"]
        self.assertEqual(
            [block["type"] for block in current["content"]], ["text", "image_url"]
        )
        self.assertTrue(
            current["content"][1]["image_url"]["url"].startswith("data:image/")
        )
        self.assertEqual(
            [block["type"] for block in history["content"]], ["text", "image_url"]
        )
        self.assertEqual(history["content"][1]["image_url"]["url"], IMAGE)

    async def test_the_catalogue_lists_routable_models(self) -> None:
        instance = self.make_provider()
        self.assertEqual(await instance.get_models(), ["Qwen3.8-Flash", "Qwen3.8-Max"])
        self.qoder.catalogue = {"chat": []}
        self.assertEqual(await instance.get_models(), [])

    async def test_refreshing_the_list_updates_what_the_chat_sends(self) -> None:
        instance = self.make_provider()
        await self.stream(instance, prompt="hi", model="qoder/Qwen3.8-Flash")
        self.assertEqual(
            json.loads(self.qoder.chat_bodies()[-1])["model_config"]["key"], "qfmodel"
        )
        # Qoder routes the same name by a new key; the panel's refresh is what
        # the next chat reads its model from.
        self.qoder.catalogue = {
            "chat": [
                {"key": "qfmodel_v2", "display_name": "Qwen3.8-Flash", "enable": True}
            ]
        }
        self.assertEqual(await instance.get_models(), ["Qwen3.8-Flash"])
        await self.stream(instance, prompt="hi", model="qoder/Qwen3.8-Flash")
        self.assertEqual(
            json.loads(self.qoder.chat_bodies()[-1])["model_config"]["key"],
            "qfmodel_v2",
        )

    async def test_the_catalogue_falls_back_to_the_shipped_list(self) -> None:
        self.qoder.catalogue_status = 503
        instance = self.make_provider()
        self.assertIn("MiniMax-M4", await instance.get_models())

    async def test_a_model_the_catalogue_lacks_is_refused(self) -> None:
        instance = self.make_provider()
        with self.assertRaises(Exception) as caught:
            await self.stream(instance, prompt="hi", model="qoder/gpt-9")
        self.assertEqual(
            str(caught.exception), messages.text("error.model_unknown", model="gpt-9")
        )
        self.assertEqual(self.qoder.paths().count("/algo/api/v2/model/list"), 1)
        self.assertEqual(self.qoder.chat_calls, 0)
        await instance.terminate()

    async def test_an_expired_catalogue_does_not_spend_the_chat_attempt(self) -> None:
        # The catalogue refuses the stored token until it has been refreshed.
        # Reading it is not a chat attempt, so one attempt still gets a reply.
        self.qoder.catalogue_login_expired = True
        instance = self.make_provider()
        responses = await self.stream(instance, prompt="hi", request_max_retries=1)
        self.assertEqual(self.chain_text(responses[-1]), "Hello")
        self.assertEqual(self.qoder.chat_calls, 1)
        self.assertEqual(self.qoder.paths().count("/api/v1/jobToken/refresh"), 1)

    async def test_the_sampling_fields_of_the_extra_body_reach_the_wire(self) -> None:
        instance = provider.ProviderQoder(
            {
                "id": MODEL_ID,
                "type": PT,
                "provider_source_id": PT,
                "model": MODEL_ID,
                "timeout": 5,
                "custom_extra_body": {
                    "temperature": 0.5,
                    "top_p": 0.9,
                    "stop": ["###"],
                },
            },
            {},
        )
        await self.stream(instance, prompt="hi")
        parameters = json.loads(self.qoder.chat_bodies()[-1])["parameters"]
        self.assertEqual(parameters["temperature"], 0.5)
        self.assertEqual(parameters["top_p"], 0.9)
        self.assertNotIn("stop", parameters)
        await instance.terminate()

    async def test_the_credits_a_reply_cost_are_kept_for_the_account(self) -> None:
        self.qoder.chat_reply = billed_reply("Hello", 9.7313, 12.1641)
        instance = self.make_provider()
        await self.stream(instance, prompt="hi")
        cost = qoder_client.last_cost("acc-1")
        assert cost is not None
        self.assertEqual((cost["credits"], cost["original_credits"]), (9.7313, 12.1641))
        await instance.terminate()


class ToolCallTest(PluginTestCase):
    async def test_a_tool_call_round_trips(self) -> None:
        self.qoder.chat_reply = tool_reply("get_weather", {"city": "Paris"})
        instance = self.make_provider()
        responses = await self.stream(instance, prompt="weather?", func_tool=_Tools())
        final = responses[-1]
        self.assertEqual(final.role, "tool")
        self.assertEqual(final.tools_call_name, ["get_weather"])
        self.assertEqual(final.tools_call_args, [{"city": "Paris"}])
        self.assertEqual(final.tools_call_ids, ["call_function_1"])
        offered = json.loads(self.qoder.chat_bodies()[-1])["tools"]
        self.assertEqual(
            [tool["function"]["name"] for tool in offered], ["get_weather"]
        )

        # AstrBot runs the tool and sends the result back as the next turn.
        self.qoder.chat_reply = text_reply("It is sunny in Paris.")
        result = ToolCallsResult(
            tool_calls_info=AssistantMessageSegment(
                role="assistant",
                content=None,
                tool_calls=[
                    ToolCall(
                        id=final.tools_call_ids[0],
                        function=ToolCall.FunctionBody(
                            name="get_weather", arguments='{"city": "Paris"}'
                        ),
                    )
                ],
            ),
            tool_calls_result=[
                ToolCallMessageSegment(
                    role="tool",
                    content="sunny",
                    tool_call_id=final.tools_call_ids[0],
                )
            ],
        )
        responses = await self.stream(
            instance, prompt=None, func_tool=_Tools(), tool_calls_result=result
        )
        self.assertEqual(self.chain_text(responses[-1]), "It is sunny in Paris.")
        replayed = json.loads(self.qoder.chat_bodies()[-1])
        assistant, result = replayed["messages"][-2:]
        self.assertEqual(assistant["role"], "assistant")
        self.assertEqual(
            assistant["tool_calls"][0]["function"],
            {"name": "get_weather", "arguments": '{"city": "Paris"}'},
        )
        self.assertEqual(
            result,
            {"role": "tool", "tool_call_id": "call_function_1", "content": "sunny"},
        )

    async def test_a_tool_frame_without_tools_is_not_sent_as_a_call(self) -> None:
        # The model asked for a tool AstrBot never offered: the frame is hidden
        # rather than shown as markup, and the turn is reported as empty.
        self.qoder.chat_reply = frame_reply("get_weather", {"city": "Paris"})
        instance = self.make_provider()
        with self.assertRaises(Exception) as caught:
            await self.stream(instance, prompt="weather?")
        self.assertEqual(str(caught.exception), messages.text("error.empty_reply"))
        self.assertNotIn("tool_calls", self.qoder.chat_bodies()[-1])

    async def test_a_tool_frame_is_not_a_call_when_tools_are_switched_off(self) -> None:
        self.qoder.chat_reply = frame_reply("get_weather", {"city": "Paris"})
        instance = self.make_provider()
        with self.assertRaises(Exception) as caught:
            await self.stream(
                instance, prompt="weather?", func_tool=_Tools(), tool_choice="none"
            )
        self.assertEqual(str(caught.exception), messages.text("error.empty_reply"))
        self.assertNotIn("tools", json.loads(self.qoder.chat_bodies()[-1]))


class ErrorTest(PluginTestCase):
    async def test_a_metadata_only_chunk_does_not_disable_retry(self) -> None:
        original = qoder_client.stream_chat
        attempts = 0

        async def interrupted(*args, **kwargs):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                yield json.dumps(
                    {"choices": [{"delta": {"role": "assistant", "content": ""}}]}
                ).encode()
                raise httpx.ReadError("Connection reset before content")
            async for value in original(*args, **kwargs):
                yield value

        instance = self.make_provider()
        with patch.object(qoder_client, "stream_chat", interrupted):
            responses = await self.stream(instance, prompt="hi", request_max_retries=2)
        self.assertEqual(attempts, 2)
        self.assertEqual(self.chain_text(responses[-1]), "Hello")
        await instance.terminate()

    async def test_a_midstream_sse_error_is_not_a_successful_completion(self) -> None:
        self.qoder.chat_reply = sse(
            data_line(chunk("Partial answer")),
            'data:{"statusCodeValue":503,"body":"{\\"message\\":\\"busy\\"}"}',
        )
        instance = self.make_provider()
        responses = await self.stream(instance, prompt="hi")
        self.assertEqual(responses[0].completion_text, "Partial answer")
        self.assertEqual(responses[-1].role, "err")
        self.assertEqual(self.qoder.chat_calls, 1)
        await instance.terminate()

    async def test_a_401_refreshes_the_token_once_and_retries(self) -> None:
        self.qoder.chat_status = {"u-1": 401}
        instance = self.make_provider()

        async def accept_after_the_first_refusal() -> None:
            while self.qoder.chat_calls == 0:
                await asyncio.sleep(0)
            self.qoder.chat_status["u-1"] = 200

        responses, _ = await asyncio.gather(
            self.stream(instance, prompt="hi"), accept_after_the_first_refusal()
        )
        self.assertEqual(self.chain_text(responses[-1]), "Hello")
        self.assertEqual(self.qoder.chat_calls, 2)
        self.assertEqual(self.qoder.paths().count("/api/v1/jobToken/refresh"), 1)
        self.assertEqual(self.coordinator.read_snapshot("acc-1").job_token, "jt-2")
        stored = self.conf["provider_sources"][0]["oauth_accounts"][0]["key"]
        self.assertTrue(is_sealed(stored))
        self.assertNotIn("jt-2", stored)

    async def test_a_401_with_one_attempt_refreshes_and_asks_for_a_retry(self) -> None:
        self.qoder.chat_status = {"u-1": 401}
        instance = self.make_provider()
        with self.assertRaises(SourceAttemptLimitError) as caught:
            await self.stream(instance, prompt="hi", request_max_retries=1)
        self.assertEqual(str(caught.exception), messages.text("provider.attempt_limit"))
        self.assertEqual(self.qoder.chat_calls, 1)
        self.assertEqual(self.qoder.paths().count("/api/v1/jobToken/refresh"), 1)
        self.assertEqual(self.coordinator.read_snapshot("acc-1").job_token, "jt-2")
        self.assertEqual(self.coordinator.status("acc-1").state, "ready")

    async def test_a_401_that_cannot_be_refreshed_asks_for_a_sign_in(self) -> None:
        self.qoder.chat_status = {"u-1": 401}
        self.qoder.refresh_status = 401
        instance = self.make_provider()
        with self.assertRaises(ReauthenticationRequiredError) as caught:
            await self.stream(instance, prompt="hi")
        self.assertEqual(
            str(caught.exception), messages.text("provider.reauth_required")
        )
        self.assertEqual(self.coordinator.status("acc-1").state, "reauth_required")
        self.assertEqual(self.qoder.chat_calls, 1)

    async def test_a_429_cools_the_account_down(self) -> None:
        self.qoder.chat_status = {"u-1": 429}
        self.qoder.usage_envelope = USAGE_SPENT
        instance = self.make_provider()
        with self.assertRaises(CredentialCooldownError) as caught:
            await self.stream(instance, prompt="hi")
        self.assertIn("cooling down", str(caught.exception))
        status = self.coordinator.status("acc-1")
        self.assertEqual(status.state, "cooling")
        self.assertGreater(status.cooldown_until or 0, 0)

        with self.assertRaises(CredentialCooldownError):
            await self.stream(instance, prompt="hi")
        self.assertEqual(self.qoder.chat_calls, 1, "a cooling account is not called")

    async def test_a_403_is_a_plan_error_and_is_not_retried(self) -> None:
        self.qoder.chat_status = {"u-1": 403}
        instance = self.make_provider()
        with self.assertRaises(QoderPlanError) as caught:
            await self.stream(instance, prompt="hi")
        self.assertEqual(str(caught.exception), messages.text("error.plan_unsupported"))
        self.assertEqual(self.qoder.chat_calls, 1)
        self.assertEqual(self.coordinator.status("acc-1").state, "ready")

    async def test_a_disabled_account_is_refused_without_a_call(self) -> None:
        self.conf["provider_sources"][0]["oauth_accounts"][0]["enable"] = False
        instance = self.make_provider()
        with self.assertRaises(Exception) as caught:
            await self.stream(instance, prompt="hi")
        self.assertEqual(str(caught.exception), messages.text("provider.disabled"))
        self.assertEqual(self.qoder.chat_calls, 0)


class RoutingTest(PluginTestCase):
    accounts = (account("acc-1", routing_mode="auto"), account("acc-2", uid="u-2"))

    async def test_automatic_routing_moves_to_the_next_account(self) -> None:
        self.qoder.chat_status = {"u-1": 429}
        self.qoder.usage_envelope = USAGE_SPENT
        instance = self.make_provider()
        responses = await self.stream(instance, prompt="hi")
        self.assertEqual(self.chain_text(responses[-1]), "Hello")
        self.assertEqual(self.coordinator.status("acc-1").state, "cooling")
        self.assertEqual(self.coordinator.status("acc-2").state, "ready")

    async def test_a_plan_error_is_not_routed_around(self) -> None:
        self.qoder.chat_status = {"u-1": 403, "u-2": 403}
        instance = self.make_provider()
        with self.assertRaises(QoderPlanError):
            await self.stream(instance, prompt="hi")
        self.assertEqual(self.qoder.chat_calls, 1)

    async def test_a_fixed_account_never_falls_back(self) -> None:
        self.conf["provider_sources"][0]["oauth_accounts"][0]["oauth_routing_mode"] = (
            "fixed"
        )
        self.qoder.chat_status = {"u-1": 429}
        self.qoder.usage_envelope = USAGE_SPENT
        instance = self.make_provider()
        with self.assertRaises(CredentialCooldownError):
            await self.stream(instance, prompt="hi")
        self.assertEqual(self.qoder.chat_calls, 1)

    async def test_a_refreshed_account_hands_over_to_the_next_one(self) -> None:
        # The first account answers 503 and then 401. Its credentials are
        # refreshed, but it has used its share of the attempts, so the second
        # account gets the request.
        self.qoder.chat_status = {"u-1": 503}
        instance = self.make_provider()

        async def refuse_with_401_after_the_first() -> None:
            while self.qoder.chat_calls == 0:
                await asyncio.sleep(0)
            self.qoder.chat_status["u-1"] = 401

        responses, _ = await asyncio.gather(
            self.stream(instance, prompt="hi"), refuse_with_401_after_the_first()
        )
        self.assertEqual(self.chain_text(responses[-1]), "Hello")
        self.assertEqual(self.qoder.chat_calls, 3)
        self.assertEqual(self.qoder.paths().count("/api/v1/jobToken/refresh"), 1)
        self.assertEqual(self.coordinator.read_snapshot("acc-1").job_token, "jt-2")
        self.assertEqual(self.coordinator.status("acc-1").state, "ready")

    async def test_a_spent_budget_still_refreshes_the_credentials(self) -> None:
        self.qoder.chat_status = {"u-1": 401}
        instance = self.make_provider()
        with self.assertRaises(RoutingExhaustedError) as caught:
            await self.stream(instance, prompt="hi", request_max_retries=1)
        self.assertEqual(caught.exception.reason, "attempt_limit")
        self.assertEqual(self.qoder.chat_calls, 1)
        self.assertEqual(self.qoder.paths().count("/api/v1/jobToken/refresh"), 1)
        self.assertEqual(self.coordinator.read_snapshot("acc-1").job_token, "jt-2")
        self.assertEqual(self.coordinator.status("acc-1").state, "ready")


class UsageTest(PluginTestCase):
    async def test_the_quota_message_names_the_plan_and_the_pool(self) -> None:
        text = await usage.build_usage_message("acc-1")
        self.assertIn("pro", text)
        self.assertIn("Credits", text)
        self.assertIn("75", text)
        self.assertIn("/sash/api/v2/me/usage", self.qoder.paths())

    async def test_a_spent_quota_cools_the_account(self) -> None:
        self.qoder.usage_envelope = USAGE_SPENT
        text = await usage.build_usage_message("acc-1")
        self.assertIn("used up", text)
        self.assertEqual(self.coordinator.status("acc-1").state, "cooling")

    async def test_a_top_up_clears_the_persisted_quota_cooldown(self) -> None:
        # Cache a positive reading before the chat endpoint reports exhaustion.
        await usage.fetch_source_usage("acc-1")
        await self.coordinator.mark_cooling("acc-1", FAR)
        self.qoder.usage_envelope = USAGE_SPENT
        spent = await usage.fetch_source_usage("acc-1")
        self.assertTrue(spent["exhausted"])
        self.assertEqual(self.coordinator.status("acc-1").state, "cooling")

        self.qoder.usage_envelope = {
            "displayMode": "qoder",
            "qoderUsage": {
                **USAGE_SPENT["qoderUsage"],
                "addOnQuota": {"total": 100, "used": 0, "unit": "credits"},
            },
        }
        topped_up = await usage.fetch_source_usage("acc-1")
        self.assertFalse(topped_up["exhausted"])
        self.assertEqual(self.coordinator.status("acc-1").state, "ready")
        snapshot = self.coordinator.ensure_inference_available("acc-1")
        self.assertIsNone(snapshot.cooldown_until)
        self.assertFalse(snapshot.cooldown_reason)

    async def test_an_unsigned_in_account_is_reported(self) -> None:
        self.conf["provider_sources"][0]["oauth_accounts"][0]["key"] = ""
        self.assertEqual(
            await usage.build_usage_message("acc-1"),
            messages.text("usage.reauth_required"),
        )


class LoginTest(PluginTestCase):
    accounts = ()

    async def test_a_pat_login_adds_one_sealed_account(self) -> None:
        source_id, name = await login.sign_in_with_pat("pt-test")
        self.assertEqual(name, "test@example.com")
        stored = self.conf["provider_sources"][0]["oauth_accounts"]
        self.assertEqual([a["id"] for a in stored], [source_id])
        self.assertTrue(is_sealed(stored[0]["key"]))
        self.assertNotIn("jt-test", stored[0]["key"])
        snapshot = self.coordinator.read_snapshot(source_id)
        self.assertEqual(snapshot.job_token, "jt-test")
        self.assertEqual(snapshot.uid, "u-test")
        self.assertEqual(snapshot.personal_token, "pt-test")
        self.assertEqual(snapshot.credential_mode, "pat")
        self.assertEqual(self.make_provider()._source_id, source_id)

        again, _ = await login.sign_in_with_pat("pt-test")
        self.assertEqual(again, source_id, "the same account is not added twice")
        self.assertEqual(len(self.conf["provider_sources"][0]["oauth_accounts"]), 1)

    async def test_a_pat_for_another_account_never_overwrites_a_stored_one(
        self,
    ) -> None:
        first, _ = await login.sign_in_with_pat("pt-first")
        second, _ = await login.sign_in_with_pat("pt-second")
        self.assertNotEqual(first, second)
        with self.assertRaises(CredentialSourceError) as caught:
            await login.sign_in_with_pat("pt-second", source_id=first)
        self.assertEqual(caught.exception.code, "account_mismatch")
        self.assertEqual(self.coordinator.read_snapshot(first).job_token, "jt-first")
        self.assertEqual(len(self.conf["provider_sources"][0]["oauth_accounts"]), 2)

    async def test_device_logins_update_the_same_account(self) -> None:
        from astrbot_plugin_qoder_oauth.src.qoder import auth

        sessions = []
        for index in range(2):
            session_id = f"session-{index}"
            session = login.DeviceLoginSession(
                owner="dashboard-user", source_id=self.coordinator.providers.new_id()
            )
            login.reserve_session(session_id, session)
            login.begin_session(
                session_id, authorization=auth.authorization_url(), proxy=""
            )
            await session.task
            self.assertEqual(session.status, login.LoginStatus.SUCCESS, session.error)
            sessions.append(session)
            if index == 0:
                first_machine = self.coordinator.read_snapshot(
                    session.source_id
                ).machine_id
                await self.coordinator.providers.edit(
                    session.source_id,
                    name="Work account",
                    enabled=False,
                    routing_mode="auto",
                )

        self.assertEqual(sessions[0].source_id, sessions[1].source_id)
        self.assertEqual(sessions[1].name, "Work account")
        stored = self.conf["provider_sources"][0]["oauth_accounts"]
        self.assertEqual(len(stored), 1)
        snapshot = self.coordinator.read_snapshot(stored[0]["id"])
        self.assertEqual(snapshot.job_token, "jt-dev")
        self.assertEqual(snapshot.machine_id, first_machine)
        self.assertFalse(stored[0]["enable"])
        self.assertEqual(stored[0]["oauth_routing_mode"], "auto")
        self.assertIn("/api/v1/deviceToken/poll", self.qoder.paths())

    async def test_device_sessions_accept_unicode_dashboard_usernames(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from astrbot_plugin_qoder_oauth.src import web_api

        request = SimpleNamespace(username="管理员", json=AsyncMock(return_value={}))
        with patch.object(web_api, "request", request):
            first = json.loads((await web_api._handle_device_start()).body)
            second = json.loads((await web_api._handle_device_start()).body)
            self.assertEqual(first["session_id"], second["session_id"])
            session_id = first["session_id"]
            session = login.owned_session(session_id, request.username)
            self.assertIsNotNone(session)
            self.assertIsNone(login.owned_session(session_id, "別の管理者"))
            request.json.return_value = {"session_id": session_id}
            polled = json.loads((await web_api._handle_device_poll()).body)
            self.assertEqual(polled["status"], "pending")
            cancelled = json.loads((await web_api._handle_device_cancel()).body)
            self.assertEqual(cancelled["status"], "cancelled")
            await asyncio.gather(session.task, return_exceptions=True)

    async def test_reauthorizing_an_account_keeps_its_machine_id(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from astrbot_plugin_qoder_oauth.src import web_api

        source_id, _ = await login.sign_in_with_pat("pt-test")
        machine_id = self.coordinator.read_snapshot(source_id).machine_id
        request = SimpleNamespace(
            username="admin", json=AsyncMock(return_value={"source_id": source_id})
        )
        with patch.object(web_api, "request", request):
            started = json.loads((await web_api._handle_device_start()).body)
        session = login.owned_session(started["session_id"], "admin")
        assert session is not None and session.authorization is not None
        self.assertEqual(session.authorization.machine_id, machine_id)
        self.assertIn(f"machine_id={machine_id}", started["authorize_url"])
        await asyncio.gather(session.task, return_exceptions=True)

    async def test_a_device_login_for_another_account_is_refused(self) -> None:
        from astrbot_plugin_qoder_oauth.src.qoder import auth

        source_id, _ = await login.sign_in_with_pat("pt-test")
        session_id = "session-2"
        login.reserve_session(
            session_id,
            login.DeviceLoginSession(
                owner="dashboard-user", source_id=source_id, creating=False
            ),
        )
        login.begin_session(
            session_id, authorization=auth.authorization_url(), proxy=""
        )
        while login.sessions()[session_id].status not in login.FINISHED_STATUSES:
            await asyncio.sleep(0.1)
        session = login.sessions()[session_id]
        self.assertEqual(session.status, login.LoginStatus.ERROR)
        self.assertEqual(session.error, "account_mismatch")
        self.assertEqual(self.coordinator.read_snapshot(source_id).job_token, "jt-test")


def load_tests(loader, tests, pattern):
    """Run the account-layer regressions alongside the end-to-end checks."""
    tests.addTests(loader.loadTestsFromModule(qoder_client_test))
    return tests


if __name__ == "__main__":
    unittest.main(verbosity=2)
