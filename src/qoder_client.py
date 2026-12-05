"""Account-scoped Qoder operations built on the protocol layer.

Everything here is framework-free: the functions take an ``httpx.AsyncClient``
or create one for the call, so the plugin's account layer, its login flows and
its unit tests all share the same code. The AstrBot provider hands in a pooled
client per account; control-plane calls create a short-lived one.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx

from .credential_store import (
    DEVICE,
    PAT,
    CredentialSchemaError,
    CredentialSnapshot,
    ReauthenticationRequiredError,
)
from .qoder import auth, codec, cosy, models, protocol
from .qoder import usage as quota
from .qoder.constants import (
    AGENT_CHAT_GENERATION_PATH,
    API_HOST,
    DEFAULT_MODEL_KEY,
    PROVIDER_KEY,
)
from .qoder.errors import (
    QoderAuthError,
    QoderHTTPError,
    QoderPlanError,
    QoderQuotaError,
    raise_for_status,
)

_DEFAULT_TIMEOUT = httpx.Timeout(30.0)
_CONNECT_TIMEOUT = 20.0


def new_client(proxy: str | None = None) -> httpx.AsyncClient:
    """A short-lived client for control-plane calls."""
    return httpx.AsyncClient(
        proxy=proxy or None,
        follow_redirects=False,
        timeout=_DEFAULT_TIMEOUT,
    )


@asynccontextmanager
async def _client(client: httpx.AsyncClient | None, proxy: str | None):
    if client is not None:
        yield client
        return
    async with new_client(proxy) as owned:
        yield owned


def _seconds(milliseconds: int) -> int:
    return int(milliseconds // 1000)


def user_for(snapshot: CredentialSnapshot) -> cosy.QoderUser:
    """The signing identity of an account snapshot."""
    try:
        return cosy.QoderUser(
            uid=snapshot.uid,
            token=snapshot.job_token,
            machine_id=snapshot.machine_id,
            name=snapshot.name,
            email=snapshot.email,
        )
    except cosy.CosyError as exc:
        raise CredentialSchemaError(
            "The stored Qoder credential is missing its account identity."
        ) from exc


#: Catalogue entries by the name or key an AstrBot model ID uses; filled on first use.
_MODELS: dict[str, models.ModelInfo] = {}


def model_name(model: str) -> str:
    """The name an AstrBot model ID names, without the legacy ``qoder/`` prefix."""
    name = (model or "").strip()
    prefix = f"{PROVIDER_KEY}/"
    if name.lower().startswith(prefix):
        name = name[len(prefix) :]
    return name or DEFAULT_MODEL_KEY


async def model_info(
    client: httpx.AsyncClient, snapshot: CredentialSnapshot, model: str
) -> models.ModelInfo:
    """The catalogue entry an AstrBot model ID names.

    AstrBot model IDs are the names Qoder shows (``MiniMax-M4``); the keys they
    stand for are opaque (``mmodel_latest``). An ID written as a key resolves
    to the same entry, and a name the listing does not show is taken as a key
    with the default capabilities.
    """
    name = model_name(model)
    if name == DEFAULT_MODEL_KEY and name not in _MODELS:
        # The offline fallback is already a key; it needs no working catalogue.
        return models.ModelInfo(key=name, display_name=name)
    if name not in _MODELS:
        catalogue = await fetch_models(snapshot, client=client)
        for entry in catalogue:
            _MODELS.setdefault(entry.display_name, entry)
            _MODELS.setdefault(entry.key, entry)
        _MODELS.setdefault(name, models.ModelInfo(key=name, display_name=name))
    return _MODELS[name]


def chat_url(base_url: str = API_HOST) -> str:
    """The SSE chat endpoint on the inference host."""
    return f"{base_url.rstrip('/')}{AGENT_CHAT_GENERATION_PATH}"


def classify_error(exc: BaseException) -> str:
    """Sort a failure into what the plugin may do about it.

    ``credential`` — sign in again; ``usage_limit`` — the quota window is used
    up; ``plan`` — the account or plan may not use this model; ``temporary`` —
    worth retrying; ``rate_limit`` — an ordinary throttle; ``fatal`` — nothing
    to retry.
    """
    if isinstance(exc, QoderAuthError):
        return "credential"
    if isinstance(exc, QoderQuotaError):
        return "usage_limit"
    if isinstance(exc, QoderPlanError):
        return "plan"
    if isinstance(exc, QoderHTTPError):
        if exc.status_code in (408, 409, 425, 500, 502, 503, 504):
            return "temporary"
        if exc.status_code == 429:
            return "rate_limit"
        return "fatal"
    if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
        return "temporary"
    return "fatal"


def safe_error_summary(exc: BaseException) -> str:
    """A short, log-safe rendering of a failure."""
    return f"{type(exc).__name__}: {str(exc)[:300]}"


def _credentials(
    token: auth.JobToken,
    identity: auth.Identity,
    *,
    machine_id: str,
    mode: str,
    personal_token: str = "",
    device: auth.DeviceToken | None = None,
) -> dict[str, Any]:
    return {
        "job_token": token.token,
        "refresh_token": token.refresh_token,
        "expires": _seconds(token.expires_at_ms),
        "uid": identity.uid,
        "email": identity.email,
        "name": identity.name,
        "machine_id": machine_id,
        "personal_token": personal_token,
        "device_token": device.token if device is not None else "",
        "device_refresh_token": device.refresh_token if device is not None else "",
        "device_expires": _seconds(device.expires_at_ms)
        if device is not None
        else None,
        "credential_mode": mode,
    }


async def sign_in_with_pat(
    pat: str,
    proxy: str | None = None,
    *,
    machine_id: str,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Exchange a Personal Access Token for a stored credential record."""
    async with _client(client, proxy) as http:
        token = await auth.exchange_pat(http, pat)
        identity = await auth.fetch_user_info(http, token.token)
    return _credentials(
        token,
        identity,
        machine_id=machine_id,
        mode=PAT,
        personal_token=pat.strip(),
    )


async def sign_in_with_device(
    authorization: auth.AuthorizationRequest,
    proxy: str | None = None,
    *,
    client: httpx.AsyncClient | None = None,
    sleep: Any = asyncio.sleep,
    clock: Any = time.monotonic,
) -> dict[str, Any]:
    """Wait for the browser authorization and build a credential record."""
    async with _client(client, proxy) as http:
        device = await auth.poll_device_token(
            http,
            authorization.nonce,
            authorization.verifier,
            sleep=sleep,
            clock=clock,
        )
        token = await auth.job_token_from_device(http, device.token)
        identity = await auth.fetch_user_info(http, token.token)
    return _credentials(
        token, identity, machine_id=authorization.machine_id, mode=DEVICE, device=device
    )


async def refresh_credentials(
    creds: dict[str, Any],
    proxy: str | None = None,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Renew a lapsed job token.

    The job refresh token is tried first; when Qoder refuses it, a stored
    Personal Access Token is exchanged for a fresh pair. Without either, the
    account has to be signed in again.
    """
    mode = creds.get("credential_mode")
    async with _client(client, proxy) as http:
        refresh = str(creds.get("refresh_token") or "")
        if refresh:
            try:
                token = await auth.refresh_job_token(http, refresh)
            except auth.RefreshRefusedError:
                pass
            else:
                return {
                    **creds,
                    "job_token": token.token,
                    "refresh_token": token.refresh_token,
                    "expires": _seconds(token.expires_at_ms),
                }
        pat = str(creds.get("personal_token") or "")
        if pat:
            try:
                token = await auth.exchange_pat(http, pat)
            except auth.PatRefusedError:
                raise ReauthenticationRequiredError(
                    "Qoder refused the stored Personal Access Token.",
                    credential_mode=PAT,
                ) from None
            return {
                **creds,
                "job_token": token.token,
                "refresh_token": token.refresh_token,
                "expires": _seconds(token.expires_at_ms),
            }
    raise ReauthenticationRequiredError(
        "Qoder credentials require reauthorization.",
        credential_mode=mode if mode in (PAT, DEVICE) else DEVICE,
    )


async def refresh_device_credentials(
    refresh_token: str,
    proxy: str | None = None,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Rotate a device token pair for the quota endpoint."""
    async with _client(client, proxy) as http:
        try:
            token = await auth.refresh_device_token(http, refresh_token)
        except auth.RefreshRefusedError:
            raise ReauthenticationRequiredError(
                "Qoder refused the device refresh token.",
                credential_mode=DEVICE,
            ) from None
    return {
        "device_token": token.token,
        "device_refresh_token": token.refresh_token,
        "device_expires": _seconds(token.expires_at_ms),
    }


def usage_to_dict(reading: quota.Usage) -> dict[str, Any]:
    """The quota reading in the shape the Plugin View and chat command read."""
    return {
        "plan": reading.plan,
        "enterprise": reading.enterprise,
        "exhausted": reading.exhausted,
        "until_ms": reading.until_ms,
        "pools": [
            {
                "name": pool.name,
                "titles": dict(pool.titles),
                "used": pool.used,
                "total": pool.total,
                "remaining": pool.remaining,
                "unit": pool.unit,
                "resets_at_ms": pool.resets_at_ms,
                # A package with nothing left has nothing left to expire.
                "expires_at_ms": pool.expires_at_ms if pool.remaining > 0 else 0,
            }
            for pool in reading.pools
        ],
    }


async def fetch_usage(
    snapshot: CredentialSnapshot,
    proxy: str | None = None,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Read an account's quota with the bearer token its login provides."""
    async with _client(client, proxy) as http:
        reading = await quota.fetch_usage(http, snapshot.usage_token())
    return usage_to_dict(reading)


async def fetch_models(
    snapshot: CredentialSnapshot,
    proxy: str | None = None,
    *,
    client: httpx.AsyncClient | None = None,
) -> list[models.ModelInfo]:
    """Read the model catalogue the account can use."""
    async with _client(client, proxy) as http:
        return await models.fetch_models(http, user_for(snapshot))


async def stream_chat(
    client: httpx.AsyncClient,
    snapshot: CredentialSnapshot,
    payload: dict[str, Any],
    *,
    model: models.ModelInfo,
    timeout: float = 120.0,
    base_url: str = API_HOST,
    on_open: Callable[[], None] | None = None,
) -> AsyncIterator[bytes]:
    """Stream one chat turn as ``chat.completion.chunk`` JSON bytes.

    The plaintext body is encoded with Qoder's body codec and signed with the
    COSY envelope; ``<tool_call>`` frames in the reply are converted to OpenAI
    ``tool_calls`` deltas by the protocol layer.
    """
    url = chat_url(base_url)
    body = protocol.build_chat_body(payload, model=model)
    wire = codec.encode_request_body(body)
    headers = cosy.build_chat_headers(
        url, user_for(snapshot), wire, model_key=model.key
    )
    async with client.stream(
        "POST",
        url,
        content=wire.encode("ascii"),
        headers=headers,
        timeout=httpx.Timeout(timeout, connect=_CONNECT_TIMEOUT),
    ) as response:
        if response.status_code < 200 or response.status_code >= 300:
            await response.aread()
            raise_for_status(response.status_code, response.text)
        if on_open is not None:
            on_open()
        async for chunk in protocol.translate_stream(
            protocol.iter_sse_lines(response), tools=payload.get("tools")
        ):
            yield chunk


__all__ = [
    "chat_url",
    "classify_error",
    "fetch_models",
    "fetch_usage",
    "model_info",
    "new_client",
    "refresh_credentials",
    "refresh_device_credentials",
    "safe_error_summary",
    "sign_in_with_device",
    "sign_in_with_pat",
    "stream_chat",
    "usage_to_dict",
    "user_for",
]
