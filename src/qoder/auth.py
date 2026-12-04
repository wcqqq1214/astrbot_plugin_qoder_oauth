"""Qoder authentication: PAT exchange, PKCE device flow and token refresh.

Two ways in:

* **PAT exchange** — the shortest path. A long-lived ``pt-`` Personal Access
  Token is exchanged for a short-lived job token (``jt-``) plus a job refresh
  token. The PAT is kept on the account so that a lapsed job refresh can be
  renewed by exchanging it again instead of asking the user to sign in.
* **PKCE device flow** — the user authorizes a device in a browser while the
  plugin polls for a device token, which is then traded for a job token.

The device flow, the job-token refresh and the device-token refresh are ported
from CLIProxyAPI ``internal/auth/qoder/oauth.go``. The PAT exchange, the
``/api/v1/userinfo`` identity read and the expiry rules are ported from
magpie's Qoder plugin, which documents the endpoint CLIProxyAPI lacks.

Every function takes an ``httpx.AsyncClient`` so callers control timeouts,
proxies and connection reuse, and tests can inject a mock transport.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import secrets
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

import httpx

from .constants import (
    CLIENT_ID,
    DEFAULT_JOB_TOKEN_TTL_MS,
    DEVICE_POLL_INTERVAL_SECONDS,
    DEVICE_POLL_TIMEOUT_SECONDS,
    DEVICE_SELECT_ACCOUNTS_PATH,
    DEVICE_TOKEN_POLL_PATH,
    DEVICE_TOKEN_REFRESH_PATH,
    JOB_TOKEN_EXCHANGE_PATH,
    JOB_TOKEN_PATH,
    JOB_TOKEN_REFRESH_PATH,
    OPENAPI_HOST,
    PAT_PREFIX,
    USER_INFO_PATH,
    WEB_HOST,
)
from .errors import QoderAuthError, QoderError, raise_for_status

_OPENAPI_TIMEOUT = 20.0


class PatRefusedError(QoderError):
    """Qoder refused the Personal Access Token: it is invalid or expired."""

    message_key = "error.pat_refused"
    default_message = (
        "Qoder refused the Personal Access Token. Check that it is still "
        "valid and was created on qoder.com."
    )

    def __init__(self, status_code: int, detail: str = "") -> None:
        self.status_code = status_code
        super().__init__(detail)


class RefreshRefusedError(QoderAuthError):
    """Qoder refused a refresh token: the sign-in has to be renewed."""

    message_key = "error.refresh_refused"
    default_message = (
        "Qoder refused the refresh token, so this sign-in has expired. Sign in again."
    )


class IdentityError(QoderError):
    """The account's user id could not be read, so no request can be signed."""

    message_key = "error.identity"
    default_message = "Qoder did not report a user id for this account."


class DeviceAuthTimeout(QoderError):
    """The device flow was not authorized before the wait ran out."""

    message_key = "error.device_timeout"
    default_message = (
        "The Qoder sign-in timed out before it was authorized. Start it again."
    )


@dataclass(frozen=True)
class JobToken:
    """A ``jt-`` job token and its refresh token."""

    token: str
    refresh_token: str
    expires_at_ms: int


@dataclass(frozen=True)
class DeviceToken:
    """A ``dt-`` device token, its refresh token and the user it belongs to."""

    token: str
    refresh_token: str
    user_id: str
    expires_at_ms: int


@dataclass(frozen=True)
class Identity:
    """What ``/api/v1/userinfo`` reports about the signed-in account."""

    uid: str
    email: str = ""
    name: str = ""

    @property
    def label(self) -> str:
        """What to show the user for this account."""
        return self.email or self.name or self.uid


@dataclass(frozen=True)
class AuthorizationRequest:
    """A device-flow authorization the user has to complete in a browser."""

    url: str
    verifier: str
    nonce: str
    machine_id: str


def pat_is_valid(pat: str) -> bool:
    """Whether ``pat`` has the shape of a Qoder Personal Access Token."""
    return pat.strip().startswith(PAT_PREFIX)


def new_machine_id() -> str:
    """A fresh machine identity: a random UUID v4 in dashed form."""
    return str(uuid.uuid4())


def _now_ms() -> int:
    return int(time.time() * 1000)


def _when_said(value: Any) -> int:
    """The instant a token's end field names, in milliseconds; 0 for none.

    Accepts an ISO date, or an epoch in seconds or milliseconds.
    """
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str) and value.strip().isdigit():
        number = float(value.strip())
    else:
        text = str(value or "").strip()
        if not text:
            return 0
        try:
            # ``fromisoformat`` reads the ``Z`` suffix itself (Python 3.11+).
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return 0
        return int(parsed.timestamp() * 1000)
    if not number > 0:
        return 0
    return int(number * 1000) if number < 1e12 else int(number)


def expires_at_ms(payload: dict[str, Any], *, now_ms: int | None = None) -> int:
    """When a job token Qoder returned runs out, in milliseconds.

    Read as Qoder's own client reads it: ``expire_time`` or ``expires_at``
    first (a date, or an epoch in seconds or milliseconds), then ``expires_in``
    in *milliseconds*, then a day. An end already in the past is not an end.
    """
    now = _now_ms() if now_ms is None else now_ms
    for field in ("expire_time", "expires_at"):
        at = _when_said(payload.get(field))
        if at > now:
            return at
    expires_in = payload.get("expires_in")
    if (
        isinstance(expires_in, (int, float))
        and not isinstance(expires_in, bool)
        and expires_in > 0
    ):
        return now + int(expires_in)
    return now + DEFAULT_JOB_TOKEN_TTL_MS


def device_expires_at_ms(payload: dict[str, Any], *, now_ms: int | None = None) -> int:
    """When a device token runs out: ``expires_at`` (a date) or ``expires_in`` (seconds)."""
    now = _now_ms() if now_ms is None else now_ms
    at = _when_said(payload.get("expires_at"))
    if at > 0:
        return at
    expires_in = payload.get("expires_in")
    if (
        isinstance(expires_in, (int, float))
        and not isinstance(expires_in, bool)
        and expires_in > 0
    ):
        return now + int(expires_in) * 1000
    return now + DEFAULT_JOB_TOKEN_TTL_MS


def _job_token(payload: dict[str, Any]) -> JobToken:
    token = str(
        payload.get("token")
        or payload.get("device_token")
        or payload.get("access_token")
        or ""
    ).strip()
    if not token:
        raise QoderError("Qoder returned no job token.")
    refresh = str(
        payload.get("refresh_token") or payload.get("refreshToken") or ""
    ).strip()
    return JobToken(
        token=token, refresh_token=refresh, expires_at_ms=expires_at_ms(payload)
    )


def _json_or_error(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError:
        payload = {"message": response.text.strip()[:300]}
    if not isinstance(payload, dict):
        payload = {"message": str(payload)[:300]}
    return payload


async def exchange_pat(
    client: httpx.AsyncClient, pat: str, *, base_url: str = OPENAPI_HOST
) -> JobToken:
    """Exchange a Personal Access Token for a job token.

    The exchange needs no signature: identity comes from the PAT itself.
    """
    token = pat.strip()
    if not pat_is_valid(token):
        raise PatRefusedError(0, f"a Qoder PAT starts with {PAT_PREFIX!r}")
    response = await client.post(
        f"{base_url}{JOB_TOKEN_EXCHANGE_PATH}",
        json={"personal_token": token},
        headers={"Accept": "application/json"},
        timeout=_OPENAPI_TIMEOUT,
    )
    if response.status_code in (400, 401, 403):
        raise PatRefusedError(
            response.status_code, _json_or_error(response).get("message", "")
        )
    if response.status_code != 200:
        raise_for_status(response.status_code, _json_or_error(response))
    return _job_token(_json_or_error(response))


async def fetch_user_info(
    client: httpx.AsyncClient, token: str, *, base_url: str = OPENAPI_HOST
) -> Identity:
    """Read the signed-in account's identity with a job or device token.

    The uid this reports is mandatory in the COSY payload; a request signed
    with a placeholder is answered ``105 Login expired``.
    """
    response = await client.get(
        f"{base_url}{USER_INFO_PATH}",
        headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
        timeout=_OPENAPI_TIMEOUT,
    )
    raise_for_status(response.status_code, _json_or_error(response))
    payload = _json_or_error(response)
    uid = str(
        payload.get("id") or payload.get("user_id") or payload.get("uid") or ""
    ).strip()
    if not uid:
        raise IdentityError()
    return Identity(
        uid=uid,
        email=str(payload.get("email") or "").strip(),
        name=str(payload.get("name") or payload.get("username") or "").strip(),
    )


async def refresh_job_token(
    client: httpx.AsyncClient, refresh_token: str, *, base_url: str = OPENAPI_HOST
) -> JobToken:
    """Trade a job refresh token for a new job token pair; the old one is spent."""
    refresh = refresh_token.strip()
    if not refresh:
        raise RefreshRefusedError(0, "no refresh token is stored for this account")
    response = await client.post(
        f"{base_url}{JOB_TOKEN_REFRESH_PATH}",
        json={"refresh_token": refresh},
        headers={"Accept": "application/json"},
        timeout=_OPENAPI_TIMEOUT,
    )
    payload = _json_or_error(response)
    if response.status_code in (401, 403):
        raise RefreshRefusedError(
            response.status_code, str(payload.get("message") or "")
        )
    if response.status_code != 200:
        raise_for_status(response.status_code, payload)
    token = str(payload.get("token") or "").strip()
    rotated = str(payload.get("refresh_token") or "").strip()
    if not token or not rotated:
        raise QoderError("Qoder's job token refresh returned an incomplete token pair.")
    return JobToken(
        token=token, refresh_token=rotated, expires_at_ms=expires_at_ms(payload)
    )


async def refresh_device_token(
    client: httpx.AsyncClient, refresh_token: str, *, base_url: str = OPENAPI_HOST
) -> DeviceToken:
    """Rotate the device token used by the account endpoints."""
    refresh = refresh_token.strip()
    if not refresh:
        raise RefreshRefusedError(
            0, "no device refresh token is stored for this account"
        )
    response = await client.post(
        f"{base_url}{DEVICE_TOKEN_REFRESH_PATH}",
        json={"refresh_token": refresh},
        headers={"Accept": "application/json"},
        timeout=_OPENAPI_TIMEOUT,
    )
    payload = _json_or_error(response)
    if response.status_code in (401, 403):
        raise RefreshRefusedError(
            response.status_code, str(payload.get("message") or "")
        )
    if response.status_code != 200:
        raise_for_status(response.status_code, payload)
    token = str(payload.get("token") or payload.get("device_token") or "").strip()
    rotated = str(payload.get("refresh_token") or "").strip()
    if not token or not rotated:
        raise QoderError(
            "Qoder's device token refresh returned an incomplete token pair."
        )
    return DeviceToken(
        token=token,
        refresh_token=rotated,
        user_id=str(payload.get("user_id") or "").strip(),
        expires_at_ms=device_expires_at_ms(payload),
    )


def authorization_url(
    *,
    client_id: str = CLIENT_ID,
    machine_id: str | None = None,
    redirect_uri: str = "",
) -> AuthorizationRequest:
    """Build the device-flow authorization URL and its PKCE material.

    ``redirect_uri`` is empty by default: the desktop app's ``qoder-app://``
    scheme hands the finished page to an installed Qoder app instead of leaving
    it in the browser tab, which is wrong for a server-side plugin.
    """
    verifier = (
        base64.urlsafe_b64encode(secrets.token_bytes(64)).rstrip(b"=").decode("ascii")
    )
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    nonce = str(uuid.uuid4())
    machine = machine_id or new_machine_id()
    query = {
        "challenge": challenge,
        "challenge_method": "S256",
        "nonce": nonce,
        "machine_id": machine,
        "client_id": client_id,
    }
    if redirect_uri:
        query["redirect_uri"] = redirect_uri
    url = f"{WEB_HOST}{DEVICE_SELECT_ACCOUNTS_PATH}?{urlencode(query)}"
    return AuthorizationRequest(
        url=url, verifier=verifier, nonce=nonce, machine_id=machine
    )


async def poll_device_token(
    client: httpx.AsyncClient,
    nonce: str,
    verifier: str,
    *,
    base_url: str = OPENAPI_HOST,
    interval: float = DEVICE_POLL_INTERVAL_SECONDS,
    timeout: float = DEVICE_POLL_TIMEOUT_SECONDS,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> DeviceToken:
    """Poll until the user authorizes the device, or the wait times out.

    Qoder answers ``200`` with a token once the browser side is done and
    anything else while it is not, so every other answer is simply polled
    again. A transport hiccup is polled again too; only the timeout and a
    malformed success end the wait.
    """
    deadline = clock() + timeout
    while True:
        try:
            response = await client.get(
                f"{base_url}{DEVICE_TOKEN_POLL_PATH}",
                params={
                    "nonce": nonce,
                    "verifier": verifier,
                    "challenge_method": "S256",
                },
                headers={"Accept": "application/json"},
                timeout=_OPENAPI_TIMEOUT,
            )
        except httpx.HTTPError:
            pass
        else:
            if response.status_code == 200:
                payload = _json_or_error(response)
                token = str(
                    payload.get("token") or payload.get("device_token") or ""
                ).strip()
                if token:
                    return DeviceToken(
                        token=token,
                        refresh_token=str(payload.get("refresh_token") or "").strip(),
                        user_id=str(payload.get("user_id") or "").strip(),
                        expires_at_ms=device_expires_at_ms(payload),
                    )
        if clock() >= deadline:
            raise DeviceAuthTimeout()
        await sleep(interval)


async def job_token_from_device(
    client: httpx.AsyncClient,
    device_token: str,
    *,
    client_id: str = CLIENT_ID,
    base_url: str = OPENAPI_HOST,
) -> JobToken:
    """Trade a device token for the job token that signs chat requests."""
    response = await client.post(
        f"{base_url}{JOB_TOKEN_PATH}",
        json={"clientId": client_id},
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {device_token}",
        },
        timeout=_OPENAPI_TIMEOUT,
    )
    payload = _json_or_error(response)
    if response.status_code != 200:
        raise_for_status(response.status_code, payload)
    return _job_token(payload)


__all__ = [
    "AuthorizationRequest",
    "DeviceAuthTimeout",
    "DeviceToken",
    "Identity",
    "IdentityError",
    "JobToken",
    "PatRefusedError",
    "RefreshRefusedError",
    "authorization_url",
    "device_expires_at_ms",
    "exchange_pat",
    "expires_at_ms",
    "fetch_user_info",
    "job_token_from_device",
    "new_machine_id",
    "pat_is_valid",
    "poll_device_token",
    "refresh_device_token",
    "refresh_job_token",
]
