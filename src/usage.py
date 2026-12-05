"""Quota queries, cooldown calculation and chat formatting."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageChain
from astrbot.api.star import Context

from . import messages, qoder_client, runtime
from .credential_store import (
    CredentialCooldownError,
    CredentialError,
    CredentialRefreshError,
    CredentialSchemaError,
    CredentialSnapshot,
    CredentialsNotConfiguredError,
    ReauthenticationRequiredError,
)
from .qoder.errors import QoderAuthError, QoderQuotaError
from .source_editor import HookCompatibilityError

#: How long an account cools down when its quota is spent and no reset is known.
PROVISIONAL_COOLDOWN_SECONDS = 300


def _number(value: Any) -> str:
    """A credit amount without a trailing ``.0``."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return "0"
    return f"{int(value)}" if float(value).is_integer() else f"{value:.2f}"


def _format_when(timestamp: Any, suffix: Callable[[datetime, datetime], str]) -> str:
    """The localized ``, resets <when>`` or ``, expires <when>`` suffix."""
    if not isinstance(timestamp, (int, float)) or isinstance(timestamp, bool):
        return ""
    if timestamp <= 0:
        return ""
    try:
        moment = datetime.fromtimestamp(timestamp / 1000, tz=UTC).astimezone()
    except (OSError, OverflowError, ValueError):
        return ""
    return suffix(moment, datetime.now(UTC).astimezone())


def _pool_name(pool: dict[str, Any]) -> str:
    """The pool's name in the chat language: Qoder's title, else its own name."""
    titles = pool.get("titles") or {}
    language = "zh-CN" if messages.language().startswith("zh") else "en-US"
    return titles.get(language) or pool.get("name") or "Credits"


def format_usage(usage: dict[str, Any]) -> str:
    """Format a quota reading as a chat message."""
    lines = [messages.text("usage.title")]
    plan = str(usage.get("plan") or "").strip()
    if plan:
        lines.append(messages.text("usage.plan", plan=plan))
    if usage.get("enterprise"):
        lines.append(messages.text("usage.enterprise"))
        return "\n".join(lines)
    for pool in usage.get("pools") or []:
        if not isinstance(pool, dict):
            continue
        lines.append(
            messages.text(
                "usage.line",
                name=_pool_name(pool),
                used=_number(pool.get("used")),
                total=_number(pool.get("total")),
                unit=pool.get("unit") or "credits",
                remaining=_number(pool.get("remaining")),
            )
            + (
                _format_when(pool.get("expires_at_ms"), messages.format_expiry)
                or _format_when(pool.get("resets_at_ms"), messages.format_reset)
            )
        )
    if usage.get("exhausted"):
        lines.append(messages.text("usage.exhausted"))
    return "\n".join(lines)


def cooldown_until_from_usage(usage: dict[str, Any]) -> int | None:
    """When an exhausted reading says the quota comes back; ``None`` if unknown."""
    if not usage.get("exhausted"):
        return None
    until_ms = usage.get("until_ms")
    if (
        not isinstance(until_ms, bool)
        and isinstance(until_ms, (int, float))
        and until_ms / 1000 > time.time()
    ):
        return int(until_ms / 1000)
    return None


def _format_cooldown(cooldown_until: int | None) -> str:
    return messages.format_cooldown(cooldown_until)


async def fetch_usage(snapshot: CredentialSnapshot) -> dict[str, Any]:
    """Query one account's quota with its own proxy."""
    settings = runtime.get_coordinator().source_settings(snapshot.source_id)
    return await qoder_client.fetch_usage(snapshot, settings["proxy"] or None)


def failure_state(error: BaseException) -> str | None:
    """Map a quota lookup failure to a safe state shared by chat and WebUI."""
    if isinstance(error, HookCompatibilityError):
        return "incompatible"
    if isinstance(error, (CredentialCooldownError, QoderQuotaError)):
        return "cooling"
    if isinstance(
        error,
        (
            CredentialsNotConfiguredError,
            ReauthenticationRequiredError,
            QoderAuthError,
        ),
    ):
        return "reauth_required"
    if isinstance(error, CredentialSchemaError):
        return "unsupported"
    if isinstance(error, CredentialRefreshError):
        return None
    if isinstance(error, CredentialError):
        return "invalid"
    return None


def failure_message(error: BaseException) -> str | None:
    """The localized chat reply for a quota lookup failure, if there is one."""
    state = failure_state(error)
    if state is None:
        return None
    if state == "cooling":
        # The endpoint refused the lookup because the quota window is spent.
        return messages.text("usage.exhausted")
    key = f"usage.{state}"
    return messages.text(key) if messages.has(key) else messages.text("usage.failed")


async def fetch_source_usage(
    source_id: str = runtime.PROVIDER_TYPE,
) -> dict[str, Any]:
    """Read an account's quota, renewing the token the endpoint refused once."""
    coordinator = runtime.get_coordinator()
    snapshot = coordinator.read_snapshot(source_id)
    try:
        # An older positive cache must not undo a cooldown from a newer 429.
        usage = await coordinator.get_usage(
            source_id,
            fetch_usage,
            force_refresh=snapshot.cooldown_until is not None,
        )
    except QoderAuthError:
        # The endpoint can reject a token before its own expiry. The quota call
        # uses the device token when an account has one, so renew that first.
        snapshot = coordinator.read_snapshot(source_id)
        if snapshot.device_refresh_token:
            await coordinator.refresh_device_token(source_id)
        else:
            await coordinator.get_snapshot(
                source_id, force_refresh=True, check_cooldown=False
            )
        usage = await coordinator.get_usage(source_id, fetch_usage, force_refresh=True)
    if usage.get("exhausted"):
        await coordinator.mark_cooling(
            source_id,
            cooldown_until_from_usage(usage)
            or int(time.time()) + PROVISIONAL_COOLDOWN_SECONDS,
        )
    elif snapshot.cooldown_until is not None and any(
        pool["remaining"] > 0 for pool in usage["pools"]
    ):
        await coordinator.mark_cooling(source_id, None)
    return usage


async def build_usage_message(source_id: str = runtime.PROVIDER_TYPE) -> str:
    """Fetch the selected account's quota through the credential coordinator."""
    try:
        usage = await fetch_source_usage(source_id)
    except Exception as exc:  # noqa: BLE001 - do not expose provider responses
        if isinstance(exc, CredentialCooldownError):
            return _format_cooldown(exc.cooldown_until)
        message = failure_message(exc)
        if message is not None:
            return message
        logger.error(
            "Qoder usage request failed: %s", qoder_client.safe_error_summary(exc)
        )
        return messages.text("usage.failed")

    return format_usage(usage)


async def handle_usage(context: Context, event: AstrMessageEvent) -> None:
    """Show the selected account's remaining subscription quota."""
    event.should_call_llm(False)
    selected = event.get_extra("selected_provider")
    provider = (
        context.get_provider_by_id(selected)
        if selected
        else await context.get_using_provider_async(umo=event.unified_msg_origin)
    )
    if provider is None or provider.meta().type != runtime.PROVIDER_TYPE:
        await event.send(MessageChain().message(messages.text("usage.select_model")))
        return
    await event.send(
        MessageChain().message(await build_usage_message(provider._source_id))
    )
