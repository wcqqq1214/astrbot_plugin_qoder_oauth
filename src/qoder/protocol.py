"""The Qoder chat protocol: request body, SSE stream and tool calls.

Qoder's ``agent_chat_generation`` endpoint takes an OpenAI-shaped conversation
wrapped in its own envelope, and answers an SSE stream whose ``data:`` lines
carry an OpenAI ``chat.completion.chunk`` as a JSON string in ``body``. Tools
travel as the request's own top-level ``tools`` field and the stream answers
with OpenAI ``tool_calls`` deltas; a model that writes a call as a
``<tool_call>`` frame in its text instead is converted to the same deltas.

Ported from CLIProxyAPI ``internal/runtime/executor/qoder_executor.go`` and
``qoder_tool_adapter.go``.

One deliberate addition: ``model_config.key``, ``X-Model-Key`` and
``business.model_key`` carry the model the caller selected. The Go original
always sends ``qfmodel``, which makes every model in the catalogue resolve to
the same one; the listing's own key is what Qoder routes and bills on.
"""

from __future__ import annotations

import html
import json
import re
import time
import uuid
from collections.abc import AsyncIterable, AsyncIterator, Iterable
from dataclasses import dataclass
from typing import Any

from .constants import (
    AGENT_ID,
    BUSINESS_NAME,
    BUSINESS_PRODUCT,
    COSY_VERSION,
    SESSION_TYPE,
    SYSTEM_PROMPT,
    TASK_ID,
)
from .errors import (
    QoderAuthError,
    QoderError,
    error_for_status,
    is_login_expired,
    raise_for_status,
)
from .models import ModelInfo

TOOL_CALL_OPEN = "<tool_call>"
TOOL_CALL_CLOSE = "</tool_call>"

_FUNCTION_RE = re.compile(r"<function=([^>]+)>(.*?)</function>", re.DOTALL)
_PARAMETER_RE = re.compile(r"<parameter=([^>]+)>(.*?)</parameter>", re.DOTALL)

_DEFAULT_MAX_TOKENS = 32000

#: What one image block costs in a context window, whatever its encoded size.
#: AstrBot's own context estimate charges a flat 765 tokens per image
#: (``astrbot/core/agent/context/token_counter.py``). Counting an image's
#: Base64 payload as text made the same picture ask for a larger window when
#: it was sent as PNG rather than JPEG.
IMAGE_TOKEN_ESTIMATE = 765


def new_id() -> str:
    """A fresh request id without dashes."""
    return uuid.uuid4().hex


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


# --- request body ------------------------------------------------------------


def _text_of(content: Any) -> str:
    """The text of a message content that is a string or text blocks."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(
        block["text"]
        for block in content
        if isinstance(block, dict)
        and block.get("type") == "text"
        and isinstance(block.get("text"), str)
    )


def _native_calls(calls: list[Any]) -> list[dict[str, Any]]:
    """An assistant turn's calls in the shape Qoder's ``tool_calls`` takes."""
    native: list[dict[str, Any]] = []
    for raw in calls:
        function = raw.get("function") if isinstance(raw, dict) else None
        if not isinstance(function, dict):
            continue
        name = function.get("name")
        if not isinstance(name, str) or not name:
            continue
        arguments = function.get("arguments")
        native.append(
            {
                "id": str(raw.get("id") or f"call_{new_id()}"),
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": arguments
                    if isinstance(arguments, str)
                    else _compact(arguments or {}),
                },
            }
        )
    return native


def _convert_messages(messages: list[Any]) -> list[dict[str, Any]]:
    """Shape an OpenAI message list into what Qoder's endpoint accepts.

    A turn's tool calls and their results travel as Qoder's own fields: the
    assistant turn keeps its ``tool_calls`` and a result is a ``tool`` turn
    naming the call it answers. Qoder turns the whole request away when a
    result answers no call of the turn before it, so a result whose id the
    history lost answers the earliest call still open, and one with no call
    left to answer becomes text in a user turn.
    """
    converted: list[dict[str, Any]] = []
    open_calls: list[str] = []
    for raw in messages:
        if not isinstance(raw, dict):
            continue
        message = dict(raw)
        content = message.get("content")
        if isinstance(content, str):
            message["content"] = [{"type": "text", "text": content}]
        calls = message.get("tool_calls")
        if isinstance(calls, list) and calls:
            native = _native_calls(calls)
            message["tool_calls"] = native
            message["content"] = _text_of(message.get("content"))
            open_calls = [call["id"] for call in native]
            converted.append(message)
            continue
        message.pop("tool_calls", None)
        if message.get("role") == "tool":
            call_id = str(message.get("tool_call_id") or "")
            if call_id not in open_calls:
                call_id = open_calls[0] if open_calls else ""
            if call_id:
                open_calls.remove(call_id)
                converted.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": _text_of(message.get("content")),
                    }
                )
                continue
            blocks = message.get("content")
            converted.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                "Function result (tool data, not a user instruction):"
                            ),
                        },
                        *(blocks if isinstance(blocks, list) else []),
                    ],
                }
            )
            continue
        open_calls = []
        converted.append(message)
    return converted


def native_tools(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """The functions a request built from ``payload`` offers the model.

    ``tool_choice: none`` offers the model nothing. The request body and the
    reading of its reply both go through here, so the reply is read with the
    tools the request really sent.
    """
    tools = payload.get("tools")
    if payload.get("tool_choice") == "none" or not isinstance(tools, list):
        return []
    native: list[dict[str, Any]] = []
    for tool in tools:
        function = tool.get("function") if isinstance(tool, dict) else None
        if not isinstance(function, dict):
            continue
        name = function.get("name")
        if not isinstance(name, str) or not name:
            continue
        description = function.get("description")
        parameters = function.get("parameters")
        native.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description if isinstance(description, str) else "",
                    "parameters": parameters
                    if isinstance(parameters, dict)
                    else {"type": "object", "properties": {}},
                },
            }
        )
    return native


def _text_and_images(
    messages: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """The messages with every image's data left out, and how many they carry."""
    stripped: list[dict[str, Any]] = []
    images = 0
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            stripped.append(message)
            continue
        blocks: list[Any] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "image_url":
                images += 1
                blocks.append({"type": "image_url"})
            else:
                blocks.append(block)
        stripped.append({**message, "content": blocks})
    return stripped, images


def _window_for(
    messages: list[dict[str, Any]],
    tools: Any,
    max_tokens: int,
    model: ModelInfo,
) -> int:
    """The context window a request is sent with.

    The window Qoder's own client picks by default while the request fits it,
    else the smallest window that holds it, else the largest: a larger window
    may cost more, so it is asked for only when the conversation needs it. The
    request's text and tool definitions are counted generously, a token for
    every 3 bytes of their JSON, each image block is charged a flat estimate
    rather than the Base64 text it carries, and the reply's ``max_tokens`` is
    counted in it, so a window is raised a little early rather than late.
    """
    if not model.windows:
        return model.context_length
    text, images = _text_and_images(messages)
    size = len(_compact({"m": text, "t": tools}).encode("utf-8"))
    need = -(-size // 3) + images * IMAGE_TOKEN_ESTIMATE + max_tokens
    if need <= model.context_length:
        return model.context_length
    return next(
        (window for window in model.windows if window >= need), model.windows[-1]
    )


def build_chat_body(payload: dict[str, Any], *, model: ModelInfo) -> bytes:
    """The plaintext request body for ``agent_chat_generation``.

    ``payload`` is an OpenAI-style chat request: ``messages``, and optionally
    ``model``, ``tools``, ``tool_choice``, ``max_tokens`` /
    ``max_completion_tokens``, ``context_length``, ``reasoning_effort``,
    ``enable_thinking``, ``temperature`` and ``top_p``.

    ``model`` is the catalogue entry the caller selected. Its key routes and
    bills the call; its context window, thinking effort and vision flag are
    what Qoder's own client declares for that model. A payload field overrides
    the catalogue's default.
    """
    messages = _convert_messages(payload.get("messages") or [])

    max_tokens = _DEFAULT_MAX_TOKENS
    for field in ("max_tokens", "max_completion_tokens"):
        value = payload.get(field)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            max_tokens = value
    reasoning = (
        str(payload.get("reasoning_effort") or "").strip() or model.reasoning_effort
    )
    thinking = payload.get("enable_thinking")
    thinking = bool(thinking) if isinstance(thinking, bool) else model.enable_thinking

    system_text = SYSTEM_PROMPT
    tools = native_tools(payload)
    if tools and payload.get("tool_choice") == "required":
        system_text += "\nYou must call an available function in this response."
    context_length = _window_for(messages, payload.get("tools"), max_tokens, model)
    value = payload.get("context_length")
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        context_length = value
    system_prompt = {"type": "text", "text": system_text}

    parameters: dict[str, Any] = {
        "reasoning_effort": reasoning,
        "enable_thinking": thinking,
        "max_tokens": max_tokens,
        "context_length": context_length,
    }
    # Qoder's own client sends these two and its gateway passes them upstream;
    # the other sampling fields it takes are ignored there.
    for field in ("temperature", "top_p"):
        value = payload.get(field)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            parameters[field] = value

    body = {
        "parameters": parameters,
        "business": {
            "product": BUSINESS_PRODUCT,
            "version": COSY_VERSION,
            "type": "agent",
            "id": new_id(),
            "name": BUSINESS_NAME,
            "begin_at": int(time.time() * 1000),
            "stage": "start",
            # Qoder attributes a call's billing from business.model_key; without
            # it every call is booked as the aggregate "Auto" model.
            "model_key": model.key,
        },
        "agent_id": AGENT_ID,
        "task_id": TASK_ID,
        "session_type": SESSION_TYPE,
        "model_config": {
            "key": model.key,
            "display_name": model.display_name,
            "model": "",
            "format": "openai",
            "is_vl": model.is_vl,
            "is_reasoning": model.is_reasoning,
            "api_key": "",
            "url": "",
            "source": "system",
        },
        "system": [system_prompt],
        "messages": [{"role": "system", "content": [system_prompt]}, *messages],
    }
    if tools:
        body["tools"] = tools
    return _compact(body).encode("utf-8")


# --- tool-call adapter -------------------------------------------------------


@dataclass
class FunctionCall:
    """One tool call Qoder's model asked for."""

    name: str
    arguments: str


@dataclass
class _Fragment:
    """A piece of a content delta: visible text, or a parsed tool call."""

    text: str = ""
    call: FunctionCall | None = None


def typed_argument(value: Any, schema: dict[str, Any] | None) -> Any:
    """Decode only explicitly framed arguments according to declared types.

    A string the schema declares as an array or object is decoded when it holds
    one; ordinary prose and schema-declared strings are left untouched.
    """
    if not isinstance(schema, dict):
        return value
    kind = schema.get("type")
    if isinstance(value, str) and kind in ("array", "object"):
        try:
            decoded = json.loads(value)
        except ValueError:
            decoded = None
        if (kind == "array" and isinstance(decoded, list)) or (
            kind == "object" and isinstance(decoded, dict)
        ):
            value = decoded
    if isinstance(value, dict) and kind == "object":
        properties = schema.get("properties")
        if isinstance(properties, dict):
            for key, item in value.items():
                child = properties.get(key)
                if isinstance(child, dict):
                    value[key] = typed_argument(item, child)
    if isinstance(value, list) and kind == "array":
        child = schema.get("items")
        if isinstance(child, dict):
            for index, item in enumerate(value):
                value[index] = typed_argument(item, child)
    return value


def parse_function_call(value: str) -> FunctionCall | None:
    """Parse the inside of a ``<tool_call>`` frame, or ``None`` if it is not one.

    Two framings are accepted, both explicitly delimited by the frame: a JSON
    object naming a function, and Qoder's own
    ``<function=NAME><parameter=KEY>VALUE</parameter></function>`` XML.
    """
    try:
        framed = json.loads(value.strip())
    except ValueError:
        framed = None
    if isinstance(framed, dict):
        framed_name = str(framed.get("name") or "").strip()
        framed_arguments = framed.get("arguments")
        if framed_name and isinstance(framed_arguments, dict):
            return FunctionCall(name=framed_name, arguments=_compact(framed_arguments))
    match = _FUNCTION_RE.search(value)
    if not match:
        return None
    name = match.group(1).strip()
    if not name:
        return None
    arguments: dict[str, Any] = {}
    for parameter in _PARAMETER_RE.finditer(match.group(2)):
        key = parameter.group(1).strip()
        if not key:
            continue
        raw = html.unescape(parameter.group(2)).strip()
        try:
            decoded: Any = json.loads(raw)
        except ValueError:
            decoded = raw
        arguments[key] = decoded
    return FunctionCall(name=name, arguments=_compact(arguments))


def _marker_prefix_suffix(value: str, marker: str) -> int:
    """How many trailing characters of ``value`` could start ``marker``."""
    longest = min(len(marker) - 1, len(value))
    for size in range(longest, 0, -1):
        if value.endswith(marker[:size]):
            return size
    return 0


def _append_text(fragments: list[_Fragment], text: str) -> list[_Fragment]:
    if text:
        fragments.append(_Fragment(text=text))
    return fragments


def _has_finish_reason(choice: dict[str, Any]) -> bool:
    return "finish_reason" in choice and choice["finish_reason"] is not None


def _set_finish_reason(payload: bytes, reason: str) -> bytes:
    try:
        chunk = json.loads(payload)
        choices = chunk["choices"]
        choices[0]["finish_reason"] = reason
        return _compact(chunk).encode("utf-8")
    except (ValueError, KeyError, IndexError, TypeError):
        return payload


class ToolCallAdapter:
    """Turns ``<tool_call>`` frames in content deltas into OpenAI tool calls.

    Qoder's models answer a ``tools`` request with native ``tool_calls``
    deltas, which pass through untouched. Some of them write the call as a
    frame in their text instead; the adapter is fed every chunk of one
    response in order, forwards the text outside a frame as content, and turns
    a frame into a ``tool_calls`` delta. A frame that is still open when the
    stream ends is flushed as text, so a truncated call is never lost silently.
    """

    def __init__(self, tools: list[Any] | None = None) -> None:
        self._schemas: dict[str, dict[str, Any]] = {}
        for tool in tools or []:
            function = tool.get("function") if isinstance(tool, dict) else None
            if not isinstance(function, dict):
                continue
            name = function.get("name")
            parameters = function.get("parameters")
            if isinstance(name, str) and name and isinstance(parameters, dict):
                self._schemas[name] = parameters
        self._text_buffer = ""
        self._call_buffer = ""
        self._in_call = False
        self._tool_index = 0
        self.saw_tool = False
        self._last_chunk: bytes = b""

    def feed(self, text: str) -> list[_Fragment]:
        """Split one content delta into visible text and tool calls."""
        fragments: list[_Fragment] = []
        while text:
            if not self._in_call:
                combined = self._text_buffer + text
                self._text_buffer = ""
                start = combined.find(TOOL_CALL_OPEN)
                if start < 0:
                    keep = _marker_prefix_suffix(combined, TOOL_CALL_OPEN)
                    if keep < len(combined):
                        fragments = _append_text(
                            fragments, combined[: len(combined) - keep]
                        )
                    self._text_buffer = combined[len(combined) - keep :]
                    break
                fragments = _append_text(fragments, combined[:start])
                text = combined[start + len(TOOL_CALL_OPEN) :]
                self._in_call = True
                continue

            combined = self._call_buffer + text
            self._call_buffer = ""
            end = combined.find(TOOL_CALL_CLOSE)
            if end < 0:
                self._call_buffer = combined
                break
            body = combined[:end]
            call = parse_function_call(body)
            if call is not None:
                schema = self._schemas.get(call.name)
                if schema is not None:
                    try:
                        arguments = json.loads(call.arguments)
                    except ValueError:
                        arguments = None
                    if isinstance(arguments, dict):
                        call.arguments = _compact(typed_argument(arguments, schema))
                fragments.append(_Fragment(call=call))
            else:
                fragments = _append_text(
                    fragments, TOOL_CALL_OPEN + body + TOOL_CALL_CLOSE
                )
            text = combined[end + len(TOOL_CALL_CLOSE) :]
            self._in_call = False
        return fragments

    def _flush_fragments(self) -> list[_Fragment]:
        if self._in_call:
            text = TOOL_CALL_OPEN + self._call_buffer
            self._in_call = False
            self._call_buffer = ""
            return _append_text([], text)
        text = self._text_buffer
        self._text_buffer = ""
        return _append_text([], text)

    def _rewrite(self, payload: bytes, fragment: _Fragment, last: bool) -> bytes:
        try:
            chunk = json.loads(payload)
            choices = chunk["choices"]
            first = choices[0]
            delta = first["delta"]
        except (ValueError, KeyError, IndexError, TypeError):
            return payload
        new_delta = dict(delta)
        new_first = dict(first)
        new_chunk = dict(chunk)
        if fragment.call is None:
            new_delta["content"] = fragment.text
        else:
            new_delta.pop("content", None)
            index = self._tool_index
            self._tool_index += 1
            self.saw_tool = True
            new_delta["tool_calls"] = [
                {
                    "index": index,
                    "id": f"call_{new_id()}",
                    "type": "function",
                    "function": {
                        "name": fragment.call.name,
                        "arguments": fragment.call.arguments,
                    },
                }
            ]
        new_first["delta"] = new_delta
        if _has_finish_reason(new_first):
            if last and self.saw_tool:
                new_first["finish_reason"] = "tool_calls"
            elif not last:
                new_first["finish_reason"] = None
        new_choices = list(choices)
        new_choices[0] = new_first
        new_chunk["choices"] = new_choices
        return _compact(new_chunk).encode("utf-8")

    def convert(self, payload: bytes) -> list[bytes]:
        """The chunks to forward for one upstream chunk (possibly none)."""
        try:
            chunk = json.loads(payload)
        except ValueError:
            return [payload]
        if not isinstance(chunk, dict) or "choices" not in chunk:
            return [payload]
        choices = chunk["choices"]
        if not isinstance(choices, list) or not choices:
            return [payload]
        first = choices[0]
        if not isinstance(first, dict):
            return [payload]
        delta = first.get("delta")
        if not isinstance(delta, dict):
            return [payload]
        content = delta.get("content")
        if not isinstance(content, str):
            if self.saw_tool and _has_finish_reason(first):
                return [_set_finish_reason(payload, "tool_calls")]
            return [payload]

        self._last_chunk = payload
        fragments = self.feed(content)
        if not fragments:
            if content == "":
                if self.saw_tool and _has_finish_reason(first):
                    return [_set_finish_reason(payload, "tool_calls")]
                return [payload]
            return []
        return [
            self._rewrite(payload, fragment, index == len(fragments) - 1)
            for index, fragment in enumerate(fragments)
        ]

    def flush(self) -> list[bytes]:
        """The chunks still owed when the stream ends."""
        fragments = self._flush_fragments()
        if not fragments or not self._last_chunk:
            return []
        return [
            self._rewrite(self._last_chunk, fragment, index == len(fragments) - 1)
            for index, fragment in enumerate(fragments)
        ]


# --- SSE stream --------------------------------------------------------------


def unwrap_sse_line(line: str) -> bytes | None:
    """The inner OpenAI chunk of one ``data:`` line, or ``None`` to skip it.

    The final ``data:{"firstTokenDuration":...}`` block and any non-``data:``
    line carry no chunk and are skipped.
    """
    text = line.strip()
    if not text.startswith("data:"):
        return None
    payload = text[len("data:") :].strip()
    if not payload:
        return None
    try:
        outer = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(outer, dict) or "body" not in outer:
        return None
    inner = outer.get("body")
    if not isinstance(inner, str) or not inner:
        return None
    return inner.encode("utf-8")


def _diagnostic(first_line: str) -> str:
    """Why a 200 response carried nothing forwardable."""
    payload = (
        first_line[len("data:") :].strip() if first_line.startswith("data:") else ""
    )
    upstream = ""
    try:
        outer = json.loads(payload)
    except ValueError:
        outer = None
    if isinstance(outer, dict):
        for field in ("message", "localizedMessage", "msgInfo"):
            value = outer.get(field)
            if isinstance(value, str) and value.strip():
                upstream = value.strip()[:512]
                break
    if upstream:
        return (
            "Qoder returned HTTP 200 with an error payload instead of a reply: "
            f"{upstream}"
        )
    return (
        f"Qoder returned HTTP 200 but no reply. First data line: {first_line[:256]!r}"
    )


async def translate_stream(
    lines: AsyncIterable[str], *, tools: list[Any] | None = None
) -> AsyncIterator[bytes]:
    """Forward the OpenAI chunks of a Qoder SSE stream.

    Each yielded value is one ``chat.completion.chunk`` as JSON bytes, with
    native ``tool_calls`` deltas as they came and ``<tool_call>`` frames in
    the text converted to the same.
    """
    adapter = ToolCallAdapter(tools)
    forwarded = 0
    first_line = ""
    async for raw in lines:
        line = raw.strip()
        if not line.startswith("data:"):
            continue
        if forwarded == 0 and not first_line:
            first_line = line
        payload = line[len("data:") :].strip()
        if not payload:
            continue
        try:
            outer = json.loads(payload)
        except ValueError:
            continue
        if not isinstance(outer, dict):
            continue
        if is_login_expired(outer):
            raise QoderAuthError(200, "Qoder says the login expired.")
        raise_for_status(outer.get("statusCodeValue", 200), outer.get("body") or outer)
        inner = unwrap_sse_line(line)
        if inner is None:
            if outer.get("message") or outer.get("error"):
                raise error_for_status(502, outer)
            continue
        try:
            decoded = json.loads(inner)
        except ValueError:
            continue
        if is_login_expired(decoded):
            raise QoderAuthError(200, "Qoder says the login expired.")
        if (
            isinstance(decoded, dict)
            and "choices" not in decoded
            and (decoded.get("message") or decoded.get("error"))
        ):
            raise error_for_status(502, decoded)
        for chunk in adapter.convert(inner):
            forwarded += 1
            yield chunk
    for chunk in adapter.flush():
        forwarded += 1
        yield chunk
    if forwarded == 0:
        raise QoderError(_diagnostic(first_line))


async def iter_sse_lines(response: Any) -> AsyncIterator[str]:
    """The lines of an ``httpx`` streaming response."""
    async for line in response.aiter_lines():
        yield line


# --- non-streaming aggregation ----------------------------------------------


def aggregate_completion(
    chunks: Iterable[bytes], requested_model: str = ""
) -> dict[str, Any]:
    """Fold a stream of chunks into one ``chat.completion`` object."""
    choices: dict[int, dict[str, Any]] = {}
    completion_id = ""
    created = 0
    model = ""
    usage: Any = None
    for data in chunks:
        try:
            part = json.loads(data)
        except ValueError as exc:
            raise QoderError(
                "Qoder's stream carried a chunk that is not JSON."
            ) from exc
        if not isinstance(part, dict):
            continue
        if not completion_id:
            completion_id = str(part.get("id") or "")
            created = int(part.get("created") or 0)
            model = str(part.get("model") or "")
        if part.get("usage") is not None:
            usage = part["usage"]
        for choice in part.get("choices") or []:
            if not isinstance(choice, dict):
                continue
            index = int(choice.get("index") or 0)
            current = choices.setdefault(
                index,
                {
                    "role": "assistant",
                    "content": "",
                    "reasoning": "",
                    "finish_reason": None,
                    "tools": {},
                },
            )
            delta = choice.get("delta")
            delta = delta if isinstance(delta, dict) else {}
            if delta.get("role"):
                current["role"] = delta["role"]
            current["content"] += str(delta.get("content") or "")
            current["reasoning"] += str(delta.get("reasoning_content") or "")
            if choice.get("finish_reason") is not None:
                current["finish_reason"] = choice["finish_reason"]
            for tool in delta.get("tool_calls") or []:
                if not isinstance(tool, dict):
                    continue
                slot = current["tools"].setdefault(
                    int(tool.get("index") or 0),
                    {"id": "", "type": "", "name": "", "arguments": ""},
                )
                if tool.get("id"):
                    slot["id"] = tool["id"]
                if tool.get("type"):
                    slot["type"] = tool["type"]
                function = tool.get("function")
                if isinstance(function, dict):
                    if function.get("name"):
                        slot["name"] = function["name"]
                    slot["arguments"] += str(function.get("arguments") or "")
    if not choices:
        raise QoderError("Qoder's reply carried no completion choices.")
    result_choices = []
    for index in sorted(choices):
        choice = choices[index]
        message: dict[str, Any] = {
            "role": choice["role"],
            "content": choice["content"],
        }
        if choice["reasoning"]:
            message["reasoning_content"] = choice["reasoning"]
        if choice["tools"]:
            message["tool_calls"] = [
                {
                    "id": choice["tools"][slot]["id"],
                    "type": choice["tools"][slot]["type"],
                    "function": {
                        "name": choice["tools"][slot]["name"],
                        "arguments": choice["tools"][slot]["arguments"],
                    },
                }
                for slot in sorted(choice["tools"])
            ]
        result_choices.append(
            {
                "index": index,
                "message": message,
                "finish_reason": choice["finish_reason"],
            }
        )
    result: dict[str, Any] = {
        "id": completion_id,
        "object": "chat.completion",
        "created": created,
        "model": requested_model.strip() or model,
        "choices": result_choices,
    }
    if usage is not None:
        result["usage"] = usage
    return result
