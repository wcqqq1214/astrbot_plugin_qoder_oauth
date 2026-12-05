"""Qoder provider adapter: credentials, retries and account routing."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing, asynccontextmanager
from copy import deepcopy
from typing import Any

from astrbot.api import logger
from astrbot.api.event import MessageChain
from astrbot.core.agent.message import TextPart
from astrbot.core.message.components import Plain
from astrbot.core.provider.entities import (
    LLMResponse,
    ProviderRequest,
    TokenUsage,
    ToolCallsResult,
)
from astrbot.core.provider.provider import Provider
from astrbot.core.provider.register import (
    provider_cls_map,
    register_provider_adapter,
)
from astrbot.core.provider.sources.request_retry import (
    REQUEST_RETRY_ATTEMPTS,
    REQUEST_RETRY_WAIT_MAX_S,
)
from astrbot.core.utils.config_number import coerce_int_config
from astrbot.core.utils.network_utils import create_proxy_client

from . import messages, qoder_client, runtime
from . import usage as usage_service
from .credential_store import (
    CredentialCooldownError,
    CredentialError,
    CredentialPersistenceError,
    CredentialRefreshError,
    CredentialSchemaError,
    CredentialSnapshot,
    CredentialsNotConfiguredError,
    CredentialSourceError,
    ProviderDisabledError,
    ReauthenticationRequiredError,
)
from .provider_routing import (
    ROUTING_TIMEOUT_SECONDS,
    SOURCE_ATTEMPTS,
    RequestBudget,
    RoutingBudgetError,
    RoutingExhaustedError,
    SourceAttemptLimitError,
)
from .qoder import protocol
from .qoder.constants import DEFAULT_MODEL_KEY, PROVIDER_KEY
from .qoder.errors import QoderAuthError, QoderError, UnknownModelError
from .qoder.models import offline_models
from .source_editor import HookCompatibilityError
from .transport_pool import TransportPool

#: The model a provider instance uses when its configuration names none.
DEFAULT_MODEL_ID = f"{PROVIDER_KEY}/{DEFAULT_MODEL_KEY}"
_DEFAULT_TIMEOUT_SECONDS = 120


class UnsupportedMediaError(QoderError):
    """The request carried audio input, which Qoder's chat endpoint cannot take."""

    message_key = "error.media_unsupported"
    default_message = "This plugin does not accept audio input."


class EmptyReplyError(QoderError):
    """The stream ended without any text, reasoning or tool call."""

    message_key = "error.empty_reply"
    default_message = "Qoder's reply carried no content."


def _attempt_limit(request_max_retries: int | None) -> int:
    """Resolve AstrBot's request attempt setting, warning only when it is set."""
    return coerce_int_config(
        request_max_retries,
        default=REQUEST_RETRY_ATTEMPTS,
        min_value=1,
        field_name="request_max_retries",
        source="Qoder",
        warn=request_max_retries is not None,
    )


def _localize_provider_error(
    exc: BaseException, *, lang: str | None = None
) -> str | None:
    """Translate user-facing failures at the chat boundary."""
    if isinstance(exc, CredentialError):
        if isinstance(exc, HookCompatibilityError):
            return messages.text("usage.incompatible", lang=lang)
        if isinstance(exc, RoutingExhaustedError):
            return messages.format_routing_exhausted(
                exc.reason, exc.failures, lang=lang
            )
        if isinstance(exc, ProviderDisabledError):
            return messages.text("provider.disabled", lang=lang)
        if isinstance(exc, CredentialsNotConfiguredError):
            return messages.text("provider.not_logged_in", lang=lang)
        if isinstance(exc, CredentialCooldownError):
            return messages.format_cooldown(exc.cooldown_until, lang=lang)
        if isinstance(exc, ReauthenticationRequiredError):
            return messages.text("provider.reauth_required", lang=lang)
        if isinstance(exc, SourceAttemptLimitError):
            return messages.text("provider.attempt_limit", lang=lang)
        if isinstance(exc, CredentialSchemaError):
            return messages.text("usage.unsupported", lang=lang)
        if isinstance(exc, CredentialRefreshError):
            return messages.text("provider.refresh_failed", lang=lang)
        if isinstance(exc, CredentialPersistenceError):
            return messages.text("provider.save_failed", lang=lang)
        return messages.text("provider.source_error", lang=lang)
    if isinstance(exc, UnknownModelError):
        return messages.text(exc.message_key, lang=lang, model=exc.model)
    if isinstance(exc, QoderError):
        key = exc.message_key
        return messages.text(key if messages.has(key) else "error.upstream", lang=lang)
    return None


def _register_subscription_adapter(cls: type) -> type:
    """Register the provider once and refresh its class on plugin reload.

    AstrBot keeps ``provider_cls_map`` when a plugin module is reloaded. Avoiding
    duplicate registration is necessary, but the metadata must still point to the
    newly imported class or provider instances will continue using stale code.
    The plugin creates its own source, so no manual-add template is published.
    """
    if runtime.PROVIDER_TYPE not in provider_cls_map:
        register_provider_adapter(
            runtime.PROVIDER_TYPE,
            "Qoder 订阅登录 Provider",
            provider_display_name="Qoder Subscribe",
        )(cls)
    metadata = provider_cls_map[runtime.PROVIDER_TYPE]
    metadata.cls_type = cls
    metadata.default_config_tmpl = None
    return cls


@_register_subscription_adapter
class ProviderQoder(Provider):
    """Qoder subscription provider backed by a PAT or device-flow login.

    Credentials are request-scoped: the shared AstrBot source holds only the
    account records, and every turn resolves the account it is bound to through
    the credential coordinator.
    """

    def __init__(self, provider_config: dict, provider_settings: dict) -> None:
        # The dashboard passes its shared source config when listing models.
        # Keep account records out of the instance's own copy.
        provider_config = deepcopy(
            {
                key: value
                for key, value in provider_config.items()
                if key not in {"oauth_accounts", "oauth_routing", "oauth_gateway"}
            }
        )
        source_id = provider_config.get("provider_source_id")
        if not source_id and runtime._config_mgr is not None:
            sources = runtime._config_mgr.default_conf.get("provider_sources", [])
            source_id = next(
                (
                    s["id"]
                    for s in sources
                    if s.get("id") == provider_config.get("id")
                    and s.get("type") == runtime.PROVIDER_TYPE
                ),
                None,
            )
        self._source_id = str(source_id or runtime.PROVIDER_TYPE)
        provider_config["key"] = "qoder-request-scoped"
        super().__init__(provider_config, provider_settings)
        timeout = provider_config.get("timeout", _DEFAULT_TIMEOUT_SECONDS)
        if isinstance(timeout, str) and timeout.strip().isdigit():
            timeout = int(timeout.strip())
        self.timeout = (
            float(timeout)
            if isinstance(timeout, (int, float)) and not isinstance(timeout, bool)
            else _DEFAULT_TIMEOUT_SECONDS
        )
        self.set_model(provider_config.get("model") or DEFAULT_MODEL_ID)

    def get_keys(self) -> list[str]:
        return []

    def get_current_key(self) -> str:
        return ""

    def set_key(self, key: str) -> None:
        """Credentials are resolved per request; the stored key is not used."""

    @property
    def _transport_pool(self) -> TransportPool:
        pool = self.__dict__.get("_transports")
        if pool is None:
            pool = self.__dict__["_transports"] = TransportPool()
        return pool

    async def terminate(self) -> None:
        await self._transport_pool.close()

    @property
    def _source_id(self) -> str:
        legacy = getattr(self, "_legacy_source_id", runtime.PROVIDER_TYPE)
        try:
            registry = runtime.get_coordinator().providers
        except CredentialError:
            return legacy
        return registry.resolve_model(
            getattr(self, "provider_config", {}).get("id"), legacy
        )

    @_source_id.setter
    def _source_id(self, value: str) -> None:
        self._legacy_source_id = value

    @asynccontextmanager
    async def _account_client(self, snapshot: CredentialSnapshot):
        """Lease the selected account's own HTTP client."""
        coordinator = runtime.get_coordinator()
        proxy = coordinator.source_settings(snapshot.source_id)["proxy"]
        identity = hashlib.sha256(
            (snapshot.uid or snapshot.job_token).encode()
        ).hexdigest()
        async with self._transport_pool.lease(
            snapshot.source_id,
            (identity, proxy),
            lambda: create_proxy_client("Qoder", proxy or None),
        ) as client:
            yield client

    # --- request shaping ------------------------------------------------------

    def _block(self, part: Any) -> dict[str, Any] | None:
        """The Qoder content block one message part maps to, if it maps to any.

        Qoder's gateway refuses a content block it does not know, so a part
        that is neither text nor an image has no block.
        """
        if isinstance(part, str):
            return {"type": "text", "text": part}
        if isinstance(part, TextPart):
            return {"type": "text", "text": part.text}
        if not isinstance(part, dict):
            return None
        kind = part.get("type")
        if kind == "text" and isinstance(part.get("text"), str):
            return {"type": "text", "text": part["text"]}
        if kind == "image_url" and isinstance(part.get("image_url"), dict):
            url = part["image_url"].get("url")
            if isinstance(url, str):
                return {"type": "image_url", "image_url": {"url": url}}
        return None

    def _content_blocks(self, content: Any) -> tuple[list[dict[str, Any]], int]:
        """The blocks of a message content field, and how many parts were dropped."""
        if content is None:
            return [], 0
        if isinstance(content, str):
            return [{"type": "text", "text": content}], 0
        blocks: list[dict[str, Any]] = []
        dropped = 0
        for part in content:
            block = self._block(part)
            if block is None:
                dropped += 1
            else:
                blocks.append(block)
        return blocks, dropped

    def _blocks_message(self, message: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """One history message with its content as text and image blocks."""
        blocks, dropped = self._content_blocks(message.get("content"))
        shaped = {key: value for key, value in message.items() if key != "content"}
        shaped["content"] = blocks
        return shaped, dropped

    async def _build_messages(
        self,
        prompt: str | None,
        contexts: list[dict] | list[Any] | None,
        system_prompt: str | None,
        tool_calls_result: ToolCallsResult | list[ToolCallsResult] | None,
        extra_user_content_parts: list[Any] | None,
        image_urls: list[str] | None,
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        dropped = 0
        for message in self._ensure_message_to_dicts(contexts):
            if not isinstance(message, dict):
                continue
            shaped, lost = self._blocks_message(message)
            dropped += lost
            messages.append(shaped)
        if prompt is not None or image_urls or extra_user_content_parts:
            # AstrBot resolves every image reference (a local path, an http
            # address, a data URL) to the data URL Qoder's gateway can read.
            assembled = await ProviderRequest(
                prompt=prompt,
                image_urls=list(image_urls or []),
                extra_user_content_parts=list(extra_user_content_parts or []),
            ).assemble_context()
            blocks, lost = self._content_blocks(assembled.get("content"))
            dropped += lost
            messages.append({"role": "user", "content": blocks})
        if system_prompt:
            messages.insert(0, {"role": "system", "content": system_prompt})
        if tool_calls_result:
            results = (
                [tool_calls_result]
                if isinstance(tool_calls_result, ToolCallsResult)
                else list(tool_calls_result)
            )
            for result in results:
                for message in result.to_openai_messages():
                    shaped, lost = self._blocks_message(message)
                    dropped += lost
                    messages.append(shaped)
        if dropped:
            logger.warning(
                "Qoder dropped %s content part(s) that are neither text nor images.",
                dropped,
            )
        return messages

    def _tools_schema(self, func_tool: Any) -> list[dict[str, Any]]:
        if func_tool is None or (hasattr(func_tool, "empty") and func_tool.empty()):
            return []
        schema = func_tool.openai_schema()
        return schema if isinstance(schema, list) else []

    def _effective_model(self, model: str | None) -> str:
        return str(model or self.get_model() or DEFAULT_MODEL_ID)

    # --- streaming -----------------------------------------------------------

    def _chunk_responses(self, chunk: bytes) -> list[LLMResponse]:
        """The assistant deltas one ``chat.completion.chunk`` carries."""
        try:
            data = json.loads(chunk)
        except ValueError:
            return []
        if not isinstance(data, dict):
            return []
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            return []
        delta = choices[0].get("delta") if isinstance(choices[0], dict) else None
        if not isinstance(delta, dict):
            return []
        chunk_id = data.get("id")
        content = delta.get("content")
        if isinstance(content, str) and content:
            return [
                LLMResponse(
                    "assistant",
                    completion_text=content,
                    result_chain=MessageChain(chain=[Plain(content)]),
                    is_chunk=True,
                    id=chunk_id,
                )
            ]
        reasoning = delta.get("reasoning_content")
        if isinstance(reasoning, str) and reasoning:
            return [
                LLMResponse(
                    "assistant",
                    reasoning_content=reasoning,
                    is_chunk=True,
                    id=chunk_id,
                )
            ]
        return []

    def _final_response(
        self,
        chunks: list[bytes],
        *,
        model: str,
        with_tools: bool,
        account: str,
    ) -> LLMResponse:
        """Fold the stream into the complete response AstrBot expects last."""
        completion = protocol.aggregate_completion(chunks, requested_model=model)
        choice = completion["choices"][0]
        message = choice["message"]
        response = LLMResponse("assistant")
        response.id = completion.get("id") or None
        text = message.get("content") or ""
        if text:
            response.result_chain = MessageChain().message(text)
        if message.get("reasoning_content"):
            response.reasoning_content = message["reasoning_content"]
        calls = message.get("tool_calls") if with_tools else None
        if calls:
            response.role = "tool"
            for call in calls:
                function = call.get("function") or {}
                arguments = function.get("arguments")
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except json.JSONDecodeError:
                        logger.error("Qoder returned tool arguments that are not JSON.")
                        arguments = {}
                response.tools_call_args.append(
                    arguments if isinstance(arguments, dict) else {}
                )
                response.tools_call_name.append(str(function.get("name") or ""))
                response.tools_call_ids.append(str(call.get("id") or ""))
        usage = completion.get("usage")
        if isinstance(usage, dict):
            qoder_client.record_cost(account, usage)
            credits = usage.get("credits")
            if isinstance(credits, (int, float)) and not isinstance(credits, bool):
                logger.info(
                    "Qoder billed %s credits for this reply (%s before the discount).",
                    round(float(credits), 4),
                    round(float(usage.get("original_credits") or credits), 4),
                )
            prompt_tokens = int(usage.get("prompt_tokens") or 0)
            cached = int(
                (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
            )
            response.usage = TokenUsage(
                input_other=max(0, prompt_tokens - cached),
                input_cached=cached,
                output=int(usage.get("completion_tokens") or 0),
            )
        if not text and not response.reasoning_content and not calls:
            raise EmptyReplyError()
        return response

    async def _quota_cooldown_error(
        self,
        snapshot: CredentialSnapshot,
    ) -> CredentialCooldownError:
        """Mark the account cooling and find out when its quota comes back."""
        coordinator = runtime.get_coordinator()
        # Retain a conservative cooldown even if the quota lookup times out or
        # the caller cancels while fetching a more precise reset time.
        provisional = await coordinator.mark_cooling(
            snapshot.source_id,
            int(time.time()) + usage_service.PROVISIONAL_COOLDOWN_SECONDS,
            expected_job_token=snapshot.job_token,
        )
        cooldown_until: int | None = None
        try:
            usage = await coordinator.get_usage(
                snapshot.source_id,
                usage_service.fetch_usage,
                force_refresh=True,
            )
            cooldown_until = usage_service.cooldown_until_from_usage(usage)
        except Exception as exc:  # noqa: BLE001 - a failed usage lookup is non-fatal
            logger.warning(
                "Qoder quota lookup after rate limit failed: %s",
                qoder_client.safe_error_summary(exc),
            )
        if cooldown_until is None:
            cooldown_until = provisional.cooldown_until or (
                int(time.time()) + usage_service.PROVISIONAL_COOLDOWN_SECONDS
            )
        persisted = await coordinator.mark_cooling(
            snapshot.source_id,
            cooldown_until,
            expected_job_token=snapshot.job_token,
        )
        return CredentialCooldownError(
            persisted.cooldown_until,
            persisted.cooldown_reason,
        )

    async def _stream_from_source(
        self,
        source_id: str,
        payload: dict[str, Any],
        *,
        with_tools: bool,
        request_max_retries: int | None,
        budget: RequestBudget | None = None,
        seen: set[str] | None = None,
        on_stream_open: Callable[[], None] | None = None,
    ) -> AsyncGenerator[LLMResponse, None]:
        """Stream one turn from one account, with its own retry and auth budget."""
        coordinator = runtime.get_coordinator()
        retry_after_credential_error = True
        emitted_chunk = False
        base_payload = deepcopy(payload)
        selected_identity: str | None = None
        attempts = 0
        max_attempts = _attempt_limit(request_max_retries)
        model = self._effective_model(base_payload.get("model"))

        def guard() -> None:
            current = coordinator.ensure_inference_available(source_id)
            if current.job_token != snapshot.job_token or current.uid != snapshot.uid:
                raise CredentialSourceError(
                    "The Provider login changed before dispatch. Retry the request."
                )
            if budget is not None:
                budget.consume()

        while True:
            coordinator.ensure_inference_available(source_id)
            snapshot = await coordinator.get_snapshot(source_id)
            coordinator.ensure_inference_available(source_id)
            identity = snapshot.identity
            if seen is not None and identity != selected_identity:
                if identity in seen:
                    raise CredentialSourceError(
                        "The selected account changed to an already attempted account."
                    )
                seen.add(identity)
                selected_identity = identity

            try:
                async with self._account_client(snapshot) as client:
                    # Reading the catalogue is not a chat attempt: it may use
                    # the one credential refresh, and the caller's limit is
                    # spent only on the chat request that follows.
                    selected = await qoder_client.model_info(client, snapshot, model)
                    guard()
                    attempts += 1
                    chunks: list[bytes] = []
                    async for chunk in qoder_client.stream_chat(
                        client,
                        snapshot,
                        deepcopy(base_payload),
                        model=selected,
                        timeout=self.timeout,
                        on_open=on_stream_open,
                    ):
                        chunks.append(chunk)
                        for response in self._chunk_responses(chunk):
                            emitted_chunk = True
                            yield response
                    final = self._final_response(
                        chunks, model=model, with_tools=with_tools, account=source_id
                    )
                # The agent closes the iterator as soon as it receives the final response.
                yield final
                return
            except Exception as exc:
                kind = qoder_client.classify_error(exc)
                if kind == "usage_limit":
                    cooldown_error = await self._quota_cooldown_error(snapshot)
                    raise cooldown_error from exc
                if (
                    kind == "credential"
                    and retry_after_credential_error
                    and not emitted_chunk
                ):
                    retry_after_credential_error = False
                    coordinator.providers.ensure_enabled(source_id)
                    # Refresh even when this request has no attempt left, so the
                    # next one starts with credentials Qoder accepts.
                    await coordinator.get_snapshot(
                        source_id,
                        force_refresh=True,
                        check_cooldown=False,
                    )
                    if budget is not None and budget.remaining <= 0:
                        raise RoutingBudgetError() from None
                    if attempts >= max_attempts:
                        # AstrBot counts the first request in this setting. The
                        # account is ready again, it just gets no further chat
                        # request from this one.
                        raise SourceAttemptLimitError() from None
                    continue
                if kind == "credential" and not emitted_chunk:
                    coordinator.mark_reauthentication(snapshot)
                    raise ReauthenticationRequiredError(
                        "Sign in to this Provider again.",
                        credential_mode=snapshot.credential_mode,
                    ) from None
                if (
                    kind == "temporary"
                    and not emitted_chunk
                    and attempts < max_attempts
                ):
                    delay = min(2 ** min(attempts - 1, 5), REQUEST_RETRY_WAIT_MAX_S)
                    logger.warning(
                        "Qoder stream failed before output: %s; retrying (%s/%s) in %ss.",
                        qoder_client.safe_error_summary(exc),
                        attempts + 1,
                        max_attempts,
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue
                raise

    async def _stream_with_current_credentials(
        self,
        payload: dict[str, Any],
        *,
        with_tools: bool,
        request_max_retries: int | None,
    ) -> AsyncGenerator[LLMResponse, None]:
        coordinator = runtime.get_coordinator()
        candidates = coordinator.providers.candidates(self._source_id)
        automatic = coordinator.providers.routing_mode(self._source_id) == "auto"
        if not automatic:
            async with aclosing(
                self._stream_from_source(
                    self._source_id,
                    payload,
                    with_tools=with_tools,
                    request_max_retries=request_max_retries,
                )
            ) as stream:
                async for response in stream:
                    yield response
            return

        budget = RequestBudget(_attempt_limit(request_max_retries))
        failures: list[tuple[str, str]] = []
        seen: set[str] = set()
        emitted = False
        try:
            async with asyncio.timeout(ROUTING_TIMEOUT_SECONDS) as deadline:
                # The deadline bounds finding an account that accepts the request.
                # Once a stream is open, the model may think for longer than the
                # deadline before its first delta. An account that fails after that
                # gives the next one a fresh window rather than an expired one.
                loop = asyncio.get_running_loop()
                startup_deadline = deadline.when()

                def stream_opened() -> None:
                    nonlocal startup_deadline
                    startup_deadline = None
                    deadline.reschedule(None)

                for source_id in candidates:
                    if startup_deadline is None:
                        startup_deadline = loop.time() + ROUTING_TIMEOUT_SECONDS
                    deadline.reschedule(startup_deadline)
                    try:
                        coordinator.ensure_inference_available(source_id)
                        initial = coordinator.read_snapshot(source_id)
                        identity = initial.identity
                        if identity and identity in seen:
                            failures.append((source_id, "duplicate_account"))
                            continue
                        if budget.remaining <= 0:
                            raise RoutingBudgetError()
                        async with aclosing(
                            self._stream_from_source(
                                source_id,
                                payload,
                                with_tools=with_tools,
                                request_max_retries=min(
                                    SOURCE_ATTEMPTS, budget.remaining
                                ),
                                budget=budget,
                                seen=seen,
                                on_stream_open=stream_opened,
                            )
                        ) as stream:
                            async for response in stream:
                                emitted = True
                                # Disable the startup deadline before yielding to the consumer.
                                deadline.reschedule(None)
                                yield response
                        return
                    except RoutingBudgetError:
                        failures.append((source_id, "attempt_limit"))
                        raise RoutingExhaustedError(failures, "attempt_limit") from None
                    except SourceAttemptLimitError:
                        # This account's credentials are fresh again; it has used
                        # its share of the request's attempts, so the next one
                        # gets the remaining budget.
                        failures.append((source_id, "attempt_limit"))
                    except Exception as exc:
                        if emitted:
                            raise
                        reasons = (
                            (ProviderDisabledError, "disabled"),
                            (CredentialRefreshError, "temporary"),
                            (CredentialCooldownError, "cooling"),
                            (ReauthenticationRequiredError, "reauth_required"),
                            (CredentialsNotConfiguredError, "not_logged_in"),
                            (CredentialSchemaError, "invalid_credentials"),
                        )
                        reason = next(
                            (value for cls, value in reasons if isinstance(exc, cls)),
                            None,
                        )
                        if reason is None:
                            if isinstance(exc, CredentialError):
                                raise
                            kind = qoder_client.classify_error(exc)
                            if kind not in {"temporary", "rate_limit"}:
                                raise
                            reason = kind
                        failures.append((source_id, reason))
                raise RoutingExhaustedError(failures) from None
        except TimeoutError:
            if emitted:
                raise
            raise RoutingExhaustedError(failures, "startup_timeout") from None

    def _listing_source_id(self, coordinator: Any) -> str:
        """The account whose catalogue this source lists.

        The dashboard builds the listing instance from the shared source,
        which holds no credentials of its own: with no default account set the
        instance names the shared source, so the first enabled account lists.
        """
        registry = coordinator.providers
        source_id = self._source_id
        accounts = [s["id"] for s in registry.owned() if registry.enabled(s["id"])]
        return source_id if source_id in accounts or not accounts else accounts[0]

    async def get_models(self) -> list[str]:
        try:
            coordinator = runtime.get_coordinator()
            source_id = self._listing_source_id(coordinator)
            settings = coordinator.source_settings(source_id)
            snapshot = await coordinator.get_snapshot(source_id)
            try:
                # The read that also refreshes the account's cached entries,
                # which the chat resolves its model in.
                entries, _ = await qoder_client.catalogue(
                    snapshot, settings["proxy"] or None
                )
            except QoderAuthError:
                snapshot = await coordinator.get_snapshot(
                    source_id,
                    force_refresh=True,
                    check_cooldown=False,
                )
                entries, _ = await qoder_client.catalogue(
                    snapshot, settings["proxy"] or None
                )
            models = [model.id for model in entries]
            if models:
                return models
            logger.warning("Qoder model catalogue contained no model IDs.")
        except (CredentialError, QoderAuthError):
            return [model.id for model in offline_models()]
        except Exception as exc:  # noqa: BLE001 - catalogue failure uses offline fallback
            logger.error(
                "Qoder model catalogue failed: %s", qoder_client.safe_error_summary(exc)
            )
        return [model.id for model in offline_models()]

    async def text_chat(
        self,
        prompt=None,
        session_id=None,
        image_urls=None,
        audio_urls=None,
        func_tool=None,
        contexts=None,
        system_prompt=None,
        tool_calls_result=None,
        model=None,
        extra_user_content_parts=None,
        tool_choice="auto",
        request_max_retries: int | None = None,
        **kwargs,
    ) -> LLMResponse:
        final_response = None
        async for chunk in self.text_chat_stream(
            prompt=prompt,
            session_id=session_id,
            image_urls=image_urls,
            audio_urls=audio_urls,
            func_tool=func_tool,
            contexts=contexts,
            system_prompt=system_prompt,
            tool_calls_result=tool_calls_result,
            model=model,
            extra_user_content_parts=extra_user_content_parts,
            tool_choice=tool_choice,
            request_max_retries=request_max_retries,
            **kwargs,
        ):
            if not chunk.is_chunk:
                final_response = chunk
        if final_response is None:
            reply_language = (
                await messages.resolve_language(runtime.get_context(), session_id)
                if messages.is_auto()
                else None
            )
            raise RuntimeError(
                messages.text("provider.no_response", lang=reply_language)
            )
        return final_response

    async def text_chat_stream(
        self,
        prompt=None,
        session_id=None,
        image_urls=None,
        audio_urls=None,
        func_tool=None,
        contexts=None,
        system_prompt=None,
        tool_calls_result=None,
        model=None,
        extra_user_content_parts=None,
        tool_choice="auto",
        request_max_retries: int | None = None,
        **kwargs,
    ) -> AsyncGenerator[LLMResponse, None]:
        reply_language = (
            await messages.resolve_language(runtime.get_context(), session_id)
            if messages.is_auto()
            else None
        )
        emitted = False
        try:
            if audio_urls:
                raise UnsupportedMediaError()
            payload: dict[str, Any] = {
                "messages": await self._build_messages(
                    prompt,
                    contexts,
                    system_prompt,
                    tool_calls_result,
                    extra_user_content_parts,
                    image_urls,
                ),
                "model": self._effective_model(model),
            }
            tools = self._tools_schema(func_tool)
            if tools and tool_choice != "none":
                payload["tools"] = tools
                payload["tool_choice"] = tool_choice
            custom_extra_body = self.provider_config.get("custom_extra_body")
            if isinstance(custom_extra_body, dict):
                for key in (
                    "max_tokens",
                    "max_completion_tokens",
                    "context_length",
                    "reasoning_effort",
                    # The two sampling fields Qoder's gateway passes upstream.
                    "temperature",
                    "top_p",
                ):
                    if key in custom_extra_body:
                        payload[key] = custom_extra_body[key]
            async with aclosing(
                self._stream_with_current_credentials(
                    payload,
                    # The reply counts as a tool call only when the request
                    # offered the tools it names.
                    with_tools=bool(tools and tool_choice != "none"),
                    request_max_retries=request_max_retries,
                )
            ) as stream:
                async for item in stream:
                    emitted = True
                    yield item
        except Exception as exc:
            if not emitted:
                localized = _localize_provider_error(exc, lang=reply_language)
                if localized is not None:
                    exc.args = (localized,)
                raise
            # AstrBot can fall back after an exception even after a stream chunk.
            # A terminal error response preserves its no-replay branch instead.
            yield LLMResponse(
                role="err",
                completion_text=messages.text(
                    "stream.interrupted", lang=reply_language
                ),
            )
