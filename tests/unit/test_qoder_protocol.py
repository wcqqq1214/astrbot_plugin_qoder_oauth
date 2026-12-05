"""The Qoder chat protocol: request body, SSE translation and tool calls.

The cases mirror ``qoder_executor_test.go`` and ``qoder_openai_compat_test.go``
in CLIProxyAPI for the stream envelopes and the ``<tool_call>`` frames; the
request's native ``tools`` field and the tool turns that answer its calls are
Qoder's own.
"""

from __future__ import annotations

import json
import unittest
from collections.abc import AsyncIterator
from typing import Any

from src.qoder import codec, protocol
from src.qoder.errors import QoderAuthError, QoderError, QoderHTTPError, QoderQuotaError
from src.qoder.models import ModelInfo

OPEN = protocol.TOOL_CALL_OPEN
CLOSE = protocol.TOOL_CALL_CLOSE

MODEL = ModelInfo(key="qfmodel", display_name="Qwen3.8-Flash")
SELECTED = ModelInfo(
    key="mmodel_latest",
    display_name="MiniMax-M4",
    is_reasoning=False,
    context_length=180000,
    reasoning_effort="xhigh",
)


def data_line(inner: dict[str, Any]) -> str:
    """One SSE line as Qoder sends it: an inner chunk as a JSON string."""
    return "data:" + json.dumps(
        {"headers": {}, "body": json.dumps(inner), "statusCodeValue": 200}
    )


def chunk(
    content: Any = None, finish_reason: Any = None, **delta: Any
) -> dict[str, Any]:
    inner_delta: dict[str, Any] = dict(delta)
    if content is not None:
        inner_delta["content"] = content
    choice: dict[str, Any] = {"index": 0, "delta": inner_delta}
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    return {"id": "chatcmpl-test", "created": 123, "model": "auto", "choices": [choice]}


async def lines(*items: str) -> AsyncIterator[str]:
    for item in items:
        yield item


async def collect(stream: AsyncIterator[bytes]) -> list[dict[str, Any]]:
    return [json.loads(item) for item in [chunk async for chunk in stream]]


def texts(chunks: list[dict[str, Any]]) -> str:
    return "".join(
        choice["delta"].get("content", "")
        for item in chunks
        for choice in item["choices"]
    )


def tool_calls(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        call
        for item in chunks
        for choice in item["choices"]
        for call in choice["delta"].get("tool_calls", [])
    ]


class ChatBodyTest(unittest.TestCase):
    def test_shape(self) -> None:
        body = json.loads(
            protocol.build_chat_body(
                {
                    "model": "qoder/qwen3",
                    "messages": [{"role": "user", "content": "hello qoder"}],
                    "max_tokens": 10000,
                    "reasoning_effort": "high",
                },
                model=MODEL,
            )
        )
        self.assertEqual(body["parameters"]["max_tokens"], 10000)
        self.assertEqual(body["parameters"]["reasoning_effort"], "high")
        self.assertTrue(body["parameters"]["enable_thinking"])
        self.assertEqual(body["parameters"]["context_length"], 200000)
        self.assertEqual(body["business"]["stage"], "start")
        self.assertEqual(body["business"]["type"], "agent")
        self.assertEqual(body["business"]["product"], "app")
        self.assertEqual(body["agent_id"], "agent_common")
        self.assertEqual(body["task_id"], "common")
        self.assertEqual(body["session_type"], "app")
        self.assertEqual(
            [message["role"] for message in body["messages"]], ["system", "user"]
        )
        self.assertEqual(
            body["messages"][1]["content"], [{"type": "text", "text": "hello qoder"}]
        )
        self.assertEqual(body["system"], body["messages"][0]["content"])

    def test_defaults(self) -> None:
        body = json.loads(protocol.build_chat_body({"messages": []}, model=MODEL))
        self.assertEqual(body["parameters"]["max_tokens"], 32000)
        self.assertEqual(body["parameters"]["reasoning_effort"], "medium")
        self.assertEqual(body["model_config"]["key"], "qfmodel")
        self.assertEqual(body["model_config"]["display_name"], "Qwen3.8-Flash")
        self.assertEqual(body["model_config"]["format"], "openai")
        self.assertEqual(body["model_config"]["source"], "system")
        self.assertEqual(body["business"]["model_key"], "qfmodel")

    def test_max_completion_tokens_wins_and_thinking_can_be_off(self) -> None:
        body = json.loads(
            protocol.build_chat_body(
                {
                    "messages": [],
                    "max_tokens": 100,
                    "max_completion_tokens": 200,
                    "enable_thinking": False,
                    "context_length": 500,
                },
                model=MODEL,
            )
        )
        self.assertEqual(body["parameters"]["max_tokens"], 200)
        self.assertFalse(body["parameters"]["enable_thinking"])
        self.assertEqual(body["parameters"]["context_length"], 500)

    def test_the_selected_model_goes_on_the_wire(self) -> None:
        body = json.loads(protocol.build_chat_body({"messages": []}, model=SELECTED))
        self.assertEqual(body["model_config"]["key"], "mmodel_latest")
        self.assertEqual(body["model_config"]["display_name"], "MiniMax-M4")
        self.assertEqual(body["business"]["model_key"], "mmodel_latest")
        self.assertEqual(body["parameters"]["context_length"], 180000)
        self.assertEqual(body["parameters"]["reasoning_effort"], "xhigh")
        self.assertFalse(body["model_config"]["is_reasoning"])

    def test_the_window_grows_only_when_the_request_needs_it(self) -> None:
        model = ModelInfo(
            key="mmodel_latest",
            display_name="MiniMax-M4",
            context_length=200000,
            windows=(200000, 400000, 1000000),
        )

        def window(**payload: Any) -> int:
            body = json.loads(protocol.build_chat_body(payload, model=model))
            return int(body["parameters"]["context_length"])

        self.assertEqual(
            window(messages=[{"role": "user", "content": "hi"}], max_tokens=1000),
            200000,
        )
        # 150,000 tokens of conversation and a 100,000-token reply.
        self.assertEqual(
            window(
                messages=[{"role": "user", "content": "x" * 450000}], max_tokens=100000
            ),
            400000,
        )
        self.assertEqual(
            window(
                messages=[{"role": "user", "content": "x" * 1000000}], max_tokens=100000
            ),
            1000000,
        )
        # More than the largest window holds still gets the largest.
        self.assertEqual(
            window(
                messages=[{"role": "user", "content": "x" * 1000000}],
                max_tokens=1000000,
            ),
            1000000,
        )

    def test_only_the_sampling_fields_qoder_honours_are_sent(self) -> None:
        body = json.loads(
            protocol.build_chat_body(
                {
                    "messages": [],
                    "temperature": 0.5,
                    "top_p": 0.9,
                    "stop": ["###"],
                    "seed": 7,
                },
                model=MODEL,
            )
        )
        self.assertEqual(body["parameters"]["temperature"], 0.5)
        self.assertEqual(body["parameters"]["top_p"], 0.9)
        self.assertNotIn("stop", body["parameters"])
        self.assertNotIn("seed", body["parameters"])
        plain = json.loads(
            protocol.build_chat_body(
                {"messages": [], "temperature": "high", "top_p": None}, model=MODEL
            )
        )
        self.assertNotIn("temperature", plain["parameters"])
        self.assertNotIn("top_p", plain["parameters"])

    def test_tools_go_out_as_qoder_takes_them(self) -> None:
        body = json.loads(
            protocol.build_chat_body(
                {
                    "messages": [{"role": "user", "content": "test"}],
                    "tools": [
                        {
                            "type": "function",
                            "function": {
                                "name": "get_weather",
                                "description": "Get the weather",
                                "parameters": {
                                    "type": "object",
                                    "properties": {"city": {"type": "string"}},
                                },
                            },
                        },
                        {"type": "function", "function": {"name": "ping"}},
                    ],
                },
                model=MODEL,
            )
        )
        self.assertEqual(
            body["tools"],
            [
                {
                    "type": "function",
                    "function": {
                        "name": "get_weather",
                        "description": "Get the weather",
                        "parameters": {
                            "type": "object",
                            "properties": {"city": {"type": "string"}},
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "ping",
                        "description": "",
                        "parameters": {"type": "object", "properties": {}},
                    },
                },
            ],
        )
        # The model is told no text format for a call: Qoder takes it natively.
        self.assertNotIn(OPEN, body["system"][0]["text"])

    def test_tool_choice_required_says_so_and_none_exposes_nothing(self) -> None:
        tools = [{"type": "function", "function": {"name": "get_weather"}}]
        required = json.loads(
            protocol.build_chat_body(
                {"messages": [], "tools": tools, "tool_choice": "required"},
                model=MODEL,
            )
        )
        self.assertIn(
            "You must call an available function", required["system"][0]["text"]
        )
        self.assertEqual(len(required["tools"]), 1)
        none = json.loads(
            protocol.build_chat_body(
                {"messages": [], "tools": tools, "tool_choice": "none"}, model=MODEL
            )
        )
        self.assertNotIn("tools", none)
        self.assertNotIn("get_weather", none["system"][0]["text"])

    def test_no_tools_means_no_tools(self) -> None:
        body = json.loads(protocol.build_chat_body({"messages": []}, model=MODEL))
        self.assertNotIn("tools", body)
        self.assertNotIn(OPEN, body["system"][0]["text"])

    def test_calls_and_results_travel_as_qoder_takes_them(self) -> None:
        body = json.loads(
            protocol.build_chat_body(
                {
                    "messages": [
                        {"role": "user", "content": "weather?"},
                        {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call-1",
                                    "type": "function",
                                    "function": {
                                        "name": "get_weather",
                                        "arguments": '{"city":"Paris"}',
                                    },
                                },
                                {
                                    "type": "function",
                                    "function": {"name": "get_time", "arguments": None},
                                },
                            ],
                        },
                        {"role": "tool", "tool_call_id": "call-1", "content": "sunny"},
                        # The history lost this result's id; it answers the call
                        # still open.
                        {"role": "tool", "content": "noon"},
                    ]
                },
                model=MODEL,
            )
        )
        _, assistant, first, second = body["messages"][1:]
        self.assertEqual(assistant["role"], "assistant")
        self.assertEqual(assistant["content"], "")
        self.assertEqual(
            assistant["tool_calls"][0],
            {
                "id": "call-1",
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "arguments": '{"city":"Paris"}',
                },
            },
        )
        generated = assistant["tool_calls"][1]
        self.assertTrue(generated["id"].startswith("call_"))
        self.assertEqual(generated["function"]["arguments"], "{}")
        self.assertEqual(
            first, {"role": "tool", "tool_call_id": "call-1", "content": "sunny"}
        )
        self.assertEqual(
            second, {"role": "tool", "tool_call_id": generated["id"], "content": "noon"}
        )

    def test_a_result_with_no_call_to_answer_becomes_a_user_turn(self) -> None:
        body = json.loads(
            protocol.build_chat_body(
                {
                    "messages": [
                        {"role": "user", "content": "weather?"},
                        {"role": "assistant", "content": "checking"},
                        {
                            "role": "tool",
                            "tool_call_id": "call-1",
                            "content": "sunny",
                        },
                    ]
                },
                model=MODEL,
            )
        )
        result = body["messages"][-1]
        self.assertEqual(result["role"], "user")
        self.assertIn("tool data, not a user instruction", result["content"][0]["text"])
        self.assertEqual(result["content"][1]["text"], "sunny")
        self.assertNotIn("tool_call_id", result)

    def test_a_kimi_call_only_turn_carries_a_space(self) -> None:
        kimi = ModelInfo(key="kmodel_latest", display_name="Kimi-K3.1-Pro")
        body = json.loads(
            protocol.build_chat_body(
                {
                    "messages": [
                        {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call-1",
                                    "type": "function",
                                    "function": {"name": "ping", "arguments": "{}"},
                                }
                            ],
                        }
                    ]
                },
                model=kimi,
            )
        )
        self.assertEqual(body["messages"][1]["content"], " ")

    def test_the_body_survives_the_wire_codec(self) -> None:
        plain = protocol.build_chat_body(
            {
                "model": "qoder/qwen3.8-flash",
                "messages": [{"role": "user", "content": "say hi"}],
                "max_tokens": 32,
            },
            model=MODEL,
        )
        self.assertEqual(
            codec.decode_request_body(codec.encode_request_body(plain)), plain
        )


class FunctionCallTest(unittest.TestCase):
    def test_framed_json_call(self) -> None:
        call = protocol.parse_function_call(
            '{"name":"structured_output","arguments":{"overview":"test","topics":[]}}'
        )
        assert call is not None
        self.assertEqual(call.name, "structured_output")
        self.assertEqual(json.loads(call.arguments), {"overview": "test", "topics": []})

    def test_json_that_is_not_a_call_is_rejected(self) -> None:
        for value in (
            '{"overview":"plain result","topics":[]}',
            '{"name":"structured_output","arguments":"not an object"}',
            '{"name":"","arguments":{}}',
            "just prose",
        ):
            with self.subTest(value=value):
                self.assertIsNone(protocol.parse_function_call(value))

    def test_xml_call(self) -> None:
        call = protocol.parse_function_call(
            "<function=get_weather><parameter=city>Paris</parameter>"
            "<parameter=days>3</parameter></function>"
        )
        assert call is not None
        self.assertEqual(call.name, "get_weather")
        self.assertEqual(json.loads(call.arguments), {"city": "Paris", "days": 3})

    def test_typed_arguments_decode_only_framed_containers(self) -> None:
        schema = {
            "type": "object",
            "properties": {
                "overview": {"type": "string"},
                "topics": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "evidence": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {"quote": {"type": "string"}},
                                },
                            }
                        },
                    },
                },
            },
        }
        frames = [
            OPEN
            + '<function=structured_output><parameter=overview>"[]"</parameter>'
            + '<parameter=topics>"[{\\"evidence\\":\\"[{\\\\\\"quote\\\\\\":\\\\\\"{}\\\\\\"}]\\"}]"</parameter>'
            + "</function>"
            + CLOSE,
            OPEN
            + '{"name":"structured_output","arguments":{"overview":"[]","topics":'
            + '"[{\\"evidence\\":\\"[{\\\\\\"quote\\\\\\":\\\\\\"{}\\\\\\"}]\\"}]"}}'
            + CLOSE,
        ]
        for frame in frames:
            with self.subTest(frame=frame[:40]):
                adapter = protocol.ToolCallAdapter(
                    [
                        {
                            "type": "function",
                            "function": {
                                "name": "structured_output",
                                "parameters": schema,
                            },
                        }
                    ]
                )
                fragments = adapter.feed(frame)
                self.assertEqual(len(fragments), 1)
                call = fragments[0].call
                assert call is not None
                arguments = json.loads(call.arguments)
                self.assertEqual(arguments["overview"], "[]")
                self.assertEqual(len(arguments["topics"]), 1)
                evidence = arguments["topics"][0]["evidence"]
                self.assertEqual(evidence[0]["quote"], "{}")

    def test_typed_argument_leaves_prose_and_wrong_containers_alone(self) -> None:
        self.assertEqual(
            protocol.typed_argument("not json", {"type": "array"}), "not json"
        )
        self.assertEqual(protocol.typed_argument("{}", {"type": "array"}), "{}")
        self.assertEqual(protocol.typed_argument("[1]", {"type": "array"}), [1])
        self.assertEqual(protocol.typed_argument("text", {"type": "string"}), "text")
        self.assertEqual(protocol.typed_argument("x", None), "x")

    def test_ordinary_prose_is_not_a_tool_call(self) -> None:
        adapter = protocol.ToolCallAdapter()
        fragments = adapter.feed('{"overview":"text","topics":[]}')
        self.assertEqual(len(fragments), 1)
        self.assertIsNone(fragments[0].call)
        self.assertEqual(fragments[0].text, '{"overview":"text","topics":[]}')


class UnwrapTest(unittest.TestCase):
    def test_unwraps_the_inner_chunk(self) -> None:
        line = (
            'data:{"headers":{"Content-Type":["application/json"]},'
            '"body":"{\\"choices\\":[{\\"delta\\":{\\"content\\":\\"hi\\"}}]}",'
            '"statusCodeValue":200,"statusCode":"OK"}'
        )
        inner = protocol.unwrap_sse_line(line)
        assert inner is not None
        self.assertEqual(json.loads(inner), {"choices": [{"delta": {"content": "hi"}}]})

    def test_blocks_without_a_chunk_are_skipped(self) -> None:
        self.assertIsNone(
            protocol.unwrap_sse_line(
                'data:{"firstTokenDuration":725,"totalDuration":22466}'
            )
        )
        self.assertIsNone(protocol.unwrap_sse_line("event:foo"))
        self.assertIsNone(protocol.unwrap_sse_line("data:"))
        self.assertIsNone(protocol.unwrap_sse_line("data:not json"))
        self.assertIsNone(protocol.unwrap_sse_line('data:{"body":""}'))


class StreamTest(unittest.IsolatedAsyncioTestCase):
    async def test_content_chunks_are_forwarded_unchanged(self) -> None:
        chunks = await collect(
            protocol.translate_stream(
                lines(
                    data_line(chunk("Hel")),
                    data_line(chunk("lo")),
                    'data:{"body":"DONE"}',
                    'data:{"firstTokenDuration":1,"totalDuration":2}',
                )
            )
        )
        self.assertEqual(texts(chunks), "Hello")
        self.assertEqual(tool_calls(chunks), [])

    async def test_a_native_tool_call_is_forwarded_as_it_comes(self) -> None:
        call = {
            "index": 0,
            "id": "call_function_1",
            "type": "function",
            "function": {"name": "get_weather", "arguments": '{"city":"Paris"}'},
        }
        chunks = await collect(
            protocol.translate_stream(
                lines(
                    data_line(chunk(tool_calls=[call])),
                    data_line(chunk("", finish_reason="tool_calls")),
                )
            )
        )
        self.assertEqual(tool_calls(chunks), [call])
        self.assertEqual(texts(chunks), "")
        self.assertEqual(chunks[-1]["choices"][0]["finish_reason"], "tool_calls")

    async def test_a_tool_call_frame_becomes_a_tool_call(self) -> None:
        frame = OPEN + '{"name":"get_weather","arguments":{"city":"Paris"}}' + CLOSE
        chunks = await collect(
            protocol.translate_stream(
                lines(
                    data_line(chunk("Checking. " + frame + " Done.")),
                    data_line(chunk("", finish_reason="stop")),
                ),
                tools=[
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
                ],
            )
        )
        self.assertEqual(texts(chunks), "Checking.  Done.")
        calls = tool_calls(chunks)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["index"], 0)
        self.assertEqual(calls[0]["type"], "function")
        self.assertTrue(calls[0]["id"].startswith("call_"))
        self.assertEqual(calls[0]["function"]["name"], "get_weather")
        self.assertEqual(
            json.loads(calls[0]["function"]["arguments"]), {"city": "Paris"}
        )
        self.assertEqual(chunks[-1]["choices"][0]["finish_reason"], "tool_calls")

    async def test_a_frame_split_across_chunks_is_still_one_call(self) -> None:
        chunks = await collect(
            protocol.translate_stream(
                lines(
                    data_line(chunk(OPEN + '{"name":"f",')),
                    data_line(chunk('"arguments":{"a":1}}' + CLOSE)),
                )
            )
        )
        calls = tool_calls(chunks)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["function"]["name"], "f")
        self.assertEqual(json.loads(calls[0]["function"]["arguments"]), {"a": 1})
        self.assertEqual(texts(chunks), "")

    async def test_two_calls_get_two_indexes(self) -> None:
        frame = (
            OPEN
            + '{"name":"f","arguments":{}}'
            + CLOSE
            + OPEN
            + '{"name":"g","arguments":{}}'
            + CLOSE
        )
        chunks = await collect(
            protocol.translate_stream(lines(data_line(chunk(frame))))
        )
        calls = tool_calls(chunks)
        self.assertEqual([call["index"] for call in calls], [0, 1])
        self.assertEqual([call["function"]["name"] for call in calls], ["f", "g"])

    async def test_a_partial_marker_is_never_lost(self) -> None:
        chunks = await collect(
            protocol.translate_stream(
                lines(data_line(chunk("Hi <tool")), data_line(chunk(" hello")))
            )
        )
        self.assertEqual(texts(chunks), "Hi <tool hello")
        self.assertEqual(tool_calls(chunks), [])

    async def test_an_unterminated_frame_is_flushed_as_text(self) -> None:
        chunks = await collect(
            protocol.translate_stream(lines(data_line(chunk(OPEN + '{"name":"f"'))))
        )
        self.assertEqual(tool_calls(chunks), [])
        self.assertIn(OPEN, texts(chunks))

    async def test_an_unfinished_marker_prefix_is_flushed_as_text(self) -> None:
        chunks = await collect(
            protocol.translate_stream(lines(data_line(chunk("<tool_"))))
        )
        self.assertEqual(texts(chunks), "<tool_")

    async def test_a_login_expired_body_ends_the_stream(self) -> None:
        with self.assertRaises(QoderAuthError):
            await collect(
                protocol.translate_stream(
                    lines('data:{"code":"105","message":"Login expired"}')
                )
            )
        with self.assertRaises(QoderAuthError):
            await collect(
                protocol.translate_stream(
                    lines(
                        "data:"
                        + json.dumps({"body": json.dumps({"message": "Login expired"})})
                    )
                )
            )

    async def test_sse_failures_are_classified_before_and_after_content(self) -> None:
        cases = (
            (
                {"statusCodeValue": 503, "body": '{"message":"busy"}'},
                QoderHTTPError,
                503,
            ),
            (
                {"statusCodeValue": 403, "body": '{"code":"112","message":"spent"}'},
                QoderQuotaError,
                429,
            ),
            ({"body": '{"code":"10605","message":"queued"}'}, QoderHTTPError, 503),
            ({"code": "112", "message": "spent"}, QoderQuotaError, 429),
        )
        for envelope, error, status in cases:
            for prefix in ([], [data_line(chunk("Partial answer"))]):
                with self.subTest(envelope=envelope, after_content=bool(prefix)):
                    with self.assertRaises(error) as caught:
                        await collect(
                            protocol.translate_stream(
                                lines(*prefix, "data:" + json.dumps(envelope))
                            )
                        )
                    self.assertEqual(caught.exception.status_code, status)

    async def test_a_200_with_no_reply_names_the_upstream_message(self) -> None:
        with self.assertRaises(QoderError) as caught:
            await collect(
                protocol.translate_stream(
                    lines('data:{"stackTrace":"...","message":"Model not exist"}')
                )
            )
        self.assertIn("Model not exist", str(caught.exception))

    async def test_a_200_with_no_data_line_at_all_is_an_error(self) -> None:
        with self.assertRaises(QoderError):
            await collect(protocol.translate_stream(lines("event:ping", "")))


class AggregateTest(unittest.TestCase):
    def test_folds_a_stream_into_a_completion(self) -> None:
        chunks = [
            json.dumps(
                {
                    "id": "chatcmpl-test",
                    "created": 123,
                    "model": "auto",
                    "object": "chat.completion.chunk",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "role": "assistant",
                                "reasoning_content": "Think ",
                            },
                        }
                    ],
                }
            ).encode(),
            json.dumps(
                {
                    "id": "chatcmpl-test",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": "Hello", "reasoning_content": "first"},
                        }
                    ],
                }
            ).encode(),
            json.dumps(
                {
                    "id": "chatcmpl-test",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": " world"},
                            "finish_reason": "stop",
                        }
                    ],
                }
            ).encode(),
            json.dumps(
                {
                    "id": "chatcmpl-test",
                    "choices": [],
                    "usage": {
                        "prompt_tokens": 2,
                        "completion_tokens": 3,
                        "total_tokens": 5,
                    },
                }
            ).encode(),
        ]
        result = protocol.aggregate_completion(chunks, "qoder/qfmodel")
        self.assertEqual(result["object"], "chat.completion")
        self.assertEqual(result["model"], "qoder/qfmodel")
        self.assertEqual(result["id"], "chatcmpl-test")
        self.assertEqual(len(result["choices"]), 1)
        choice = result["choices"][0]
        self.assertEqual(choice["message"]["content"], "Hello world")
        self.assertEqual(choice["message"]["reasoning_content"], "Think first")
        self.assertEqual(choice["message"]["role"], "assistant")
        self.assertEqual(choice["finish_reason"], "stop")
        self.assertEqual(result["usage"]["total_tokens"], 5)

    def test_tool_call_deltas_are_merged_by_index(self) -> None:
        chunks = [
            json.dumps(
                {
                    "id": "c",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_a",
                                        "type": "function",
                                        "function": {"name": "f", "arguments": '{"a"'},
                                    }
                                ]
                            },
                        }
                    ],
                }
            ).encode(),
            json.dumps(
                {
                    "id": "c",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {"index": 0, "function": {"arguments": ":1}"}}
                                ]
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                }
            ).encode(),
        ]
        result = protocol.aggregate_completion(chunks)
        calls = result["choices"][0]["message"]["tool_calls"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["id"], "call_a")
        self.assertEqual(calls[0]["function"]["name"], "f")
        self.assertEqual(json.loads(calls[0]["function"]["arguments"]), {"a": 1})

    def test_no_choices_is_an_error(self) -> None:
        with self.assertRaises(QoderError):
            protocol.aggregate_completion([b'{"id":"c","choices":[]}'])

    def test_a_chunk_that_is_not_json_is_an_error(self) -> None:
        with self.assertRaises(QoderError):
            protocol.aggregate_completion([b"DONE"])


if __name__ == "__main__":
    unittest.main()
