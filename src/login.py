"""PAT and device-flow login sessions, credential persistence and cleanup."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import httpx
from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageChain

from . import messages, qoder_client, runtime
from .credential_store import CredentialError, CredentialSourceError
from .qoder import auth
from .qoder.constants import DEVICE_POLL_TIMEOUT_SECONDS
from .qoder.errors import QoderError

_LOGIN_RESULT_TTL_SECONDS = 120


class LoginStatus(StrEnum):
    STARTING = "starting"
    PENDING = "pending"
    SAVING = "saving"
    SUCCESS = "success"
    ERROR = "error"
    TIMEOUT = "timeout"


ACTIVE_STATUSES = frozenset(
    {LoginStatus.STARTING, LoginStatus.PENDING, LoginStatus.SAVING}
)
FINISHED_STATUSES = frozenset(
    {LoginStatus.SUCCESS, LoginStatus.ERROR, LoginStatus.TIMEOUT}
)


@dataclass(eq=False)
class DeviceLoginSession:
    """One WebUI device login, owned by the dashboard user who started it."""

    owner: str
    source_id: str = ""
    name: str = ""
    creating: bool = True
    status: LoginStatus = LoginStatus.STARTING
    authorization: auth.AuthorizationRequest | None = None
    error: str | None = None
    task: asyncio.Task[Any] | None = None
    expiry_handle: asyncio.TimerHandle | None = None
    expires_at: float = 0.0


# Both command and WebUI login tasks are owned and cleaned up here.
_command_login_tasks: dict[str, asyncio.Task[Any]] = {}
_committing_command_login_tasks: set[asyncio.Task[Any]] = set()
_login_sessions: dict[str, DeviceLoginSession] = {}
# Serialize completed logins so every method updates an existing account once.
_login_save_lock = asyncio.Lock()


def login_error_code(exc: BaseException) -> str:
    """A stable, non-secret reason code for a failed login."""
    if isinstance(exc, auth.PatRefusedError):
        return "pat_refused"
    if isinstance(exc, auth.IdentityError):
        return "identity_unavailable"
    if isinstance(exc, CredentialSourceError) and exc.code == "account_mismatch":
        return "account_mismatch"
    if isinstance(exc, (httpx.HTTPError, OSError)):
        return "network_error"
    return "login_failed"


def _is_private_login_event(event: AstrMessageEvent) -> bool:
    """Return whether the event is a direct message, failing closed if unknown."""
    checker = getattr(event, "is_private_chat", None)
    return callable(checker) and bool(checker())


def _command_login_owner(event: AstrMessageEvent) -> str:
    """Build a non-secret owner key for one private command session."""
    try:
        owner = str(event.unified_msg_origin or "").strip()
    except (AttributeError, TypeError):
        owner = ""
    return owner or f"event:{id(event)}"


def _release_command_login_task(owner: str, task: asyncio.Task[Any]) -> None:
    if _command_login_tasks.get(owner) is task:
        _command_login_tasks.pop(owner, None)


def _cancel_all_command_login_tasks() -> list[asyncio.Task[Any]]:
    tasks = list(set(_command_login_tasks.values()))
    _command_login_tasks.clear()
    for task in tasks:
        if not task.done() and task not in _committing_command_login_tasks:
            task.cancel()
    return tasks


def discard_session(session_id: str, *, cancel_task: bool = True) -> None:
    session = _login_sessions.pop(session_id, None)
    if session is None:
        return
    if session.expiry_handle is not None:
        session.expiry_handle.cancel()
    task = session.task
    if cancel_task and task is not None and not task.done():
        task.cancel()


def discard_all_sessions() -> None:
    for session_id in list(_login_sessions):
        discard_session(session_id)


def discard_sessions_for_source(source_id: str) -> None:
    for session_id, session in list(_login_sessions.items()):
        if session.source_id == source_id:
            discard_session(session_id)


def schedule_session_expiry(session_id: str, delay: float) -> None:
    session = _login_sessions.get(session_id)
    if session is None:
        return
    if session.expiry_handle is not None:
        session.expiry_handle.cancel()
    session.expires_at = time.monotonic() + delay
    session.expiry_handle = asyncio.get_running_loop().call_later(
        delay, discard_session, session_id
    )


def prune_sessions() -> None:
    now = time.monotonic()
    expired = [
        session_id
        for session_id, session in _login_sessions.items()
        if session.expires_at <= now
    ]
    for session_id in expired:
        discard_session(session_id)


def sessions() -> dict[str, DeviceLoginSession]:
    """Return live sessions after dropping expired ones."""
    prune_sessions()
    return dict(_login_sessions)


def owned_session(session_id: str, owner: str) -> DeviceLoginSession | None:
    """Return a live session only to the dashboard user who started it."""
    prune_sessions()
    session = _login_sessions.get(session_id)
    if session is None or session.owner != owner:
        return None
    return session


def reserve_session(session_id: str, session: DeviceLoginSession) -> None:
    """Hold a bounded slot before the first await of a new login."""
    _login_sessions[session_id] = session
    schedule_session_expiry(
        session_id, DEVICE_POLL_TIMEOUT_SECONDS + _LOGIN_RESULT_TTL_SECONDS
    )


def begin_session(
    session_id: str,
    *,
    authorization: auth.AuthorizationRequest,
    proxy: str,
) -> DeviceLoginSession | None:
    """Record the browser authorization and poll for its completion."""
    session = _login_sessions.get(session_id)
    if session is None:
        return None
    session.status = LoginStatus.PENDING
    session.authorization = authorization
    session.task = asyncio.create_task(_run_device_login(session_id, proxy))
    return session


def _default_account_name(creds: dict[str, Any]) -> str:
    """Name a new account after its email so several stay distinct."""
    for field in ("email", "name", "uid"):
        value = str(creds.get(field) or "").strip()
        if 1 <= len(value) <= 80:
            return value
    return "Qoder"


def _proxy_for(source_id: str | None) -> str:
    coordinator = runtime.get_coordinator()
    try:
        if source_id:
            return coordinator.source_settings(source_id)["proxy"]
        return coordinator.gateway_proxy()
    except CredentialError:
        return ""


async def _persist_login_credentials(
    creds: dict[str, Any],
    *,
    source_id: str | None = None,
    name: str = "",
    creating: bool = True,
) -> tuple[str, str]:
    """Persist the account a completed login belongs to.

    Returns the account ID and name; an empty name defaults to the email.
    """
    coordinator = runtime.get_coordinator()
    registry = coordinator.providers
    async with _login_save_lock:
        if creating:
            existing_id = registry.find_by_uid(creds["uid"])
            if existing_id:
                source_id = existing_id
                creating = False
        if not creating:
            # Re-signing in replaces an account's credentials. A login that belongs
            # to a different Qoder account must not overwrite the stored one.
            try:
                current = coordinator.read_snapshot(source_id)
            except CredentialError:
                current = None
            if (
                current is not None
                and current.uid
                and creds.get("uid")
                and current.uid != creds["uid"]
            ):
                raise CredentialSourceError(
                    "The sign-in belongs to a different Qoder account.",
                    code="account_mismatch",
                )
        source_id = source_id or registry.new_id()
        name = name or _default_account_name(creds)
        await registry.save_login(source_id, name, creds, creating=creating)
        return source_id, coordinator.source(source_id)["name"]


def account_machine_id(source_id: str | None) -> str:
    """The machine identity an account already signs in with, else a new one."""
    if source_id:
        try:
            stored = runtime.get_coordinator().read_snapshot(source_id).machine_id
        except CredentialError:
            stored = ""
        if stored:
            return stored
    return auth.new_machine_id()


async def sign_in_with_pat(
    pat: str,
    *,
    source_id: str | None = None,
    name: str = "",
) -> tuple[str, str]:
    """Sign in with a Personal Access Token and save the account.

    Signing in again with an account that is already stored refreshes that
    account in place instead of adding a duplicate.
    """
    creds = await qoder_client.sign_in_with_pat(
        pat, _proxy_for(source_id) or None, machine_id=account_machine_id(source_id)
    )
    return await _persist_login_credentials(
        creds, source_id=source_id, name=name, creating=not source_id
    )


async def _run_device_login(session_id: str, proxy: str) -> None:
    session = _login_sessions.get(session_id)
    if session is None or session.authorization is None:
        return
    try:
        creds = await qoder_client.sign_in_with_device(
            session.authorization, proxy or None
        )
        session.status = LoginStatus.SAVING
        session.source_id, session.name = await _persist_login_credentials(
            creds,
            source_id=session.source_id,
            name=session.name,
            creating=session.creating,
        )
        session.status = LoginStatus.SUCCESS
        logger.info("Qoder device login succeeded.")
    except asyncio.CancelledError:
        raise
    except auth.DeviceAuthTimeout:
        session.status = LoginStatus.TIMEOUT
        session.error = "login_expired"
    except (QoderError, httpx.HTTPError, CredentialError) as exc:
        session.status = LoginStatus.ERROR
        session.error = login_error_code(exc)
        logger.error(
            "Qoder device login failed: %s", qoder_client.safe_error_summary(exc)
        )
    except Exception as exc:  # noqa: BLE001 - report a generic error without credential data
        session.status = LoginStatus.ERROR
        session.error = "login_failed"
        logger.error(
            "Qoder device login failed: %s", qoder_client.safe_error_summary(exc)
        )
    finally:
        if _login_sessions.get(session_id) is session:
            schedule_session_expiry(session_id, _LOGIN_RESULT_TTL_SECONDS)


async def _run_command_device_login(
    event: AstrMessageEvent,
    authorization: auth.AuthorizationRequest,
    proxy: str,
) -> None:
    """Complete a private-command login without exposing credential material."""
    task = asyncio.current_task()
    try:
        creds = await qoder_client.sign_in_with_device(authorization, proxy or None)
        # AstrBot writes config in a worker thread; cancelling its await cannot
        # stop the write. Protect persistence and its result notification.
        if task is not None:
            _committing_command_login_tasks.add(task)
        source_id, name = await _persist_login_credentials(creds)
    except asyncio.CancelledError:
        raise
    except auth.DeviceAuthTimeout:
        await event.send(MessageChain().message(messages.text("login.expired")))
    except (QoderError, httpx.HTTPError) as exc:
        reason = messages.text(f"login.reason.{login_error_code(exc)}")
        await event.send(
            MessageChain().message(messages.text("login.failed", reason=reason))
        )
    except Exception as exc:  # noqa: BLE001 - never send provider or credential details
        logger.error(
            "Qoder admin device login failed: %s", qoder_client.safe_error_summary(exc)
        )
        await event.send(MessageChain().message(messages.text("login.save_failed")))
    else:
        await event.send(
            MessageChain().message(
                messages.text("login.success", name=name, id=source_id)
            )
        )
    finally:
        if task is not None:
            _committing_command_login_tasks.discard(task)


async def _cancel_command_login(event: AstrMessageEvent, owner: str) -> None:
    task = _command_login_tasks.get(owner)
    if task is None or task.done():
        await event.send(
            MessageChain().message(messages.text("login.nothing_to_cancel"))
        )
        return
    if task in _committing_command_login_tasks:
        await event.send(MessageChain().message(messages.text("login.saving")))
        return
    _command_login_tasks.pop(owner, None)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await event.send(MessageChain().message(messages.text("login.cancelled")))


async def _command_pat_login(event: AstrMessageEvent, pat: str) -> None:
    try:
        source_id, name = await sign_in_with_pat(pat)
    except (QoderError, httpx.HTTPError) as exc:
        reason = messages.text(f"login.reason.{login_error_code(exc)}")
        await event.send(
            MessageChain().message(messages.text("login.failed", reason=reason))
        )
    except CredentialSourceError as exc:
        logger.error("Qoder admin PAT login could not be saved: %s", exc.code)
        await event.send(MessageChain().message(messages.text("login.save_failed")))
    except Exception as exc:  # noqa: BLE001 - never send provider or credential details
        logger.error(
            "Qoder admin PAT login failed: %s", qoder_client.safe_error_summary(exc)
        )
        await event.send(MessageChain().message(messages.text("login.save_failed")))
    else:
        await event.send(
            MessageChain().message(
                messages.text("login.success", name=name, id=source_id)
                + "\n"
                + messages.text("login.delete_pat_message")
            )
        )


async def handle_login(
    event: AstrMessageEvent,
    action: str | None = None,
    value: str | None = None,
) -> None:
    """Add an account through administrator-only private-chat login.

    ``/qoder_login pat <token>`` signs in with a Personal Access Token,
    ``/qoder_login device`` starts the browser device flow, and
    ``/qoder_login cancel`` stops this chat's login that is still waiting.
    """
    event.should_call_llm(False)
    if not _is_private_login_event(event):
        await event.send(MessageChain().message(messages.text("login.private_only")))
        return

    owner = _command_login_owner(event)
    requested = str(action or "").strip().lower()
    if requested == "cancel":
        await _cancel_command_login(event, owner)
        return
    if requested not in ("pat", "device"):
        await event.send(MessageChain().message(messages.text("login.usage")))
        return
    existing_task = _command_login_tasks.get(owner)
    if existing_task is not None and not existing_task.done():
        await event.send(MessageChain().message(messages.text("login.in_progress")))
        return

    if requested == "pat":
        if not auth.pat_is_valid(str(value or "")):
            await event.send(
                MessageChain().message(
                    messages.text(
                        "login.failed",
                        reason=messages.text("login.reason.pat_refused"),
                    )
                )
            )
            return
        await _command_pat_login(event, str(value))
        return

    current_task = asyncio.current_task()
    if current_task is not None:
        _command_login_tasks[owner] = current_task
    try:
        authorization = auth.authorization_url()
    finally:
        if current_task is not None and _command_login_tasks.get(owner) is current_task:
            _command_login_tasks.pop(owner, None)
    await event.send(
        MessageChain().message(
            messages.text("login.instructions", url=authorization.url)
        )
    )
    task = asyncio.create_task(
        _run_command_device_login(event, authorization, _proxy_for(None))
    )
    _command_login_tasks[owner] = task
    task.add_done_callback(lambda done: _release_command_login_task(owner, done))


async def terminate() -> None:
    """Cancel pending logins and wait for command logins already committing."""
    discard_all_sessions()
    tasks = _cancel_all_command_login_tasks()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
