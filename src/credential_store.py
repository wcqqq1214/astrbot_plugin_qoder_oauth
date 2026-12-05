"""Source-scoped Qoder credential coordination for the provider."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Protocol

_CREDENTIAL_SCHEMA_VERSION = 1
# Stored credential records start with this marker once encrypted at rest.
SEALED_PREFIX = "enc:v1:"

#: The two ways an account can be signed in.
PAT = "pat"
DEVICE = "device"
CREDENTIAL_MODES = (PAT, DEVICE)


class CredentialSealer(Protocol):
    def seal(self, text: str) -> str: ...

    def open(self, value: str) -> str: ...


class CredentialError(RuntimeError):
    """Base error for safe, user-actionable credential failures.

    ``code`` is a stable identifier the Plugin View translates; the message is
    English detail for logs and API callers.
    """

    code = "credential_error"

    def __init__(self, *args: object, code: str | None = None) -> None:
        super().__init__(*args)
        if code is not None:
            self.code = code


class CredentialSourceError(CredentialError):
    """The configured provider source cannot safely be used."""

    code = "invalid_source"


class ProviderDisabledError(CredentialSourceError):
    """The source is disabled for new inference attempts."""

    code = "provider_disabled"


class CredentialSchemaError(CredentialError):
    """The persisted credential record has an unsupported schema."""

    code = "invalid_credentials"


class CredentialsNotConfiguredError(CredentialError):
    """The provider source has no usable job token."""

    code = "not_logged_in"


class ReauthenticationRequiredError(CredentialError):
    """The stored credentials cannot be refreshed safely."""

    code = "reauth_required"

    def __init__(
        self, *args: object, credential_mode: str = DEVICE, code: str | None = None
    ) -> None:
        super().__init__(*args, code=code)
        self.credential_mode = credential_mode


class CredentialRefreshError(CredentialError):
    """A refresh failed without proving that the credentials are invalid."""

    code = "refresh_failed"


class CredentialPersistenceError(CredentialError):
    """A refreshed credential could not be confirmed in persistent config."""

    code = "save_failed"


class CredentialCooldownError(CredentialError):
    """The account's quota window is used up and is waiting to reset."""

    code = "cooling"

    def __init__(
        self,
        cooldown_until: int | None,
        reason: str | None = None,
    ) -> None:
        self.cooldown_until = cooldown_until
        self.reason = reason or "usage_limit_reached"
        super().__init__("The Qoder account's quota window is used up.")


@dataclass(frozen=True, slots=True)
class CredentialSnapshot:
    """An immutable account-scoped view of Qoder credentials.

    A job token signs chat and catalogue requests. A device token exists only
    for an account signed in through the device flow and is what the quota
    endpoint prefers. A Personal Access Token, when present, can mint a new
    job token pair after the job refresh token is spent or refused.
    """

    source_id: str
    job_token: str
    refresh_token: str
    expires: int | None
    uid: str
    email: str
    name: str
    machine_id: str
    personal_token: str
    device_token: str
    device_refresh_token: str
    device_expires: int | None
    cooldown_until: int | None
    cooldown_reason: str | None
    credential_mode: str = DEVICE

    @property
    def can_refresh(self) -> bool:
        """Whether a lapsed job token can be renewed without a new sign-in."""
        return bool(self.refresh_token or self.personal_token)

    @property
    def identity(self) -> str:
        """What makes two records the same account."""
        return self.uid or self.job_token

    def is_job_token_expired(self, now: float | None = None) -> bool:
        return self.expires is not None and self.expires <= (now or time.time())

    def is_cooling_down(self, now: float | None = None) -> bool:
        return self.cooldown_until is not None and self.cooldown_until > (
            now or time.time()
        )

    def is_device_token_expired(self, now: float | None = None) -> bool:
        return self.device_expires is not None and self.device_expires <= (
            now or time.time()
        )

    def usage_token(self, now: float | None = None) -> str:
        """The bearer token the quota endpoint should be called with."""
        if self.device_token and not self.is_device_token_expired(now):
            return self.device_token
        return self.job_token


@dataclass(frozen=True, slots=True)
class CredentialStatus:
    """A non-sensitive account status for commands and the Plugin Page."""

    state: str
    cooldown_until: int | None = None
    cooldown_reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"status": self.state}
        if self.cooldown_until is not None:
            result["cooldown_until"] = self.cooldown_until
        if self.cooldown_reason:
            result["cooldown_reason"] = self.cooldown_reason
        return result


RefreshCredentials = Callable[[dict[str, Any], str | None], Awaitable[dict[str, Any]]]
RefreshDeviceCredentials = Callable[[str, str | None], Awaitable[dict[str, Any]]]
UsageFetcher = Callable[[CredentialSnapshot], Awaitable[dict[str, Any]]]
DefaultSourceFactory = Callable[[], dict[str, Any]]


def _as_string(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _as_timestamp(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def is_sealed(raw: Any) -> bool:
    return isinstance(raw, str) and raw.strip().startswith(SEALED_PREFIX)


def parse_credentials(
    raw: Any, sealer: CredentialSealer | None = None
) -> dict[str, Any]:
    """Read a sealed or plaintext schema-v1 credential record."""
    if isinstance(raw, list):
        raw = raw[0] if raw else ""

    if isinstance(raw, dict):
        parsed = dict(raw)
    elif isinstance(raw, str) and raw.strip():
        value = raw.strip()
        if value.startswith(SEALED_PREFIX):
            if sealer is None:
                raise CredentialSchemaError("The stored Qoder credential is sealed.")
            value = sealer.open(value)
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            raise CredentialSchemaError(
                "The stored Qoder credential is invalid."
            ) from None
        if not isinstance(decoded, dict):
            raise CredentialSchemaError("The stored Qoder credential is invalid.")
        parsed = dict(decoded)
    else:
        return {}

    schema_version = parsed.get("schema_version")
    if schema_version is not None and schema_version != _CREDENTIAL_SCHEMA_VERSION:
        raise CredentialSchemaError(
            "The stored Qoder credential schema is unsupported."
        )
    return parsed


def normalize_credentials(creds: dict[str, Any]) -> dict[str, Any]:
    """Produce the current durable credential schema from stored input."""
    schema_version = creds.get("schema_version")
    if schema_version is not None and schema_version != _CREDENTIAL_SCHEMA_VERSION:
        raise CredentialSchemaError(
            "The stored Qoder credential schema is unsupported."
        )

    normalized: dict[str, Any] = {
        "schema_version": _CREDENTIAL_SCHEMA_VERSION,
        "job_token": _as_string(creds.get("job_token")),
        "refresh_token": _as_string(creds.get("refresh_token")),
        "uid": _as_string(creds.get("uid")),
        "email": _as_string(creds.get("email")),
        "name": _as_string(creds.get("name")),
        "machine_id": _as_string(creds.get("machine_id")),
        "personal_token": _as_string(creds.get("personal_token")),
        "device_token": _as_string(creds.get("device_token")),
        "device_refresh_token": _as_string(creds.get("device_refresh_token")),
    }
    for key in ("expires", "device_expires", "cooldown_until"):
        value = _as_timestamp(creds.get(key))
        if value is not None:
            normalized[key] = value
    cooldown_reason = _as_string(creds.get("cooldown_reason"))
    if cooldown_reason:
        normalized["cooldown_reason"] = cooldown_reason
    mode = _as_string(creds.get("credential_mode"))
    if mode in CREDENTIAL_MODES:
        normalized["credential_mode"] = mode
    return normalized


def dump_credentials(
    creds: dict[str, Any], sealer: CredentialSealer | None = None
) -> str:
    """Serialize the canonical durable credential record, sealed when possible."""
    text = json.dumps(normalize_credentials(creds), ensure_ascii=False)
    return sealer.seal(text) if sealer is not None else text


def subscription_gateway(
    conf: dict[str, Any], provider_type: str
) -> dict[str, Any] | None:
    """Find the single framework source that owns the plugin account records."""
    sources = conf.get("provider_sources", [])
    if not isinstance(sources, list):
        raise CredentialSourceError("The provider source configuration is invalid.")
    return next(
        (
            s
            for s in sources
            if isinstance(s, dict)
            and s.get("type") == provider_type
            and s.get("oauth_gateway") is True
        ),
        None,
    )


def account_sources(conf: dict[str, Any], provider_type: str) -> Any:
    gateway = subscription_gateway(conf, provider_type)
    return (
        gateway.get("oauth_accounts", [])
        if gateway is not None
        else conf.get("provider_sources", [])
    )


def find_source(
    conf: dict[str, Any],
    source_id: str,
    provider_type: str,
) -> dict[str, Any] | None:
    """Find one account record by its exact ID and expected type."""
    sources = account_sources(conf, provider_type)
    if not isinstance(sources, list):
        raise CredentialSourceError("The provider source configuration is invalid.")
    matches: list[dict[str, Any]] = []
    for source in sources:
        if not isinstance(source, dict) or source.get("id") != source_id:
            continue
        if source.get("type") != provider_type:
            raise CredentialSourceError(
                "The configured provider source has a different type."
            )
        matches.append(source)
    if len(matches) > 1:
        raise CredentialSourceError("The configured provider source ID is ambiguous.")
    return matches[0] if matches else None


def credentials_match(left: CredentialSnapshot, right: CredentialSnapshot) -> bool:
    """Compare fields that establish whether two records are the same login."""
    return (
        left.job_token == right.job_token
        and left.refresh_token == right.refresh_token
        and left.uid == right.uid
        and left.expires == right.expires
        and left.personal_token == right.personal_token
        and left.device_token == right.device_token
        and left.device_refresh_token == right.device_refresh_token
        and left.device_expires == right.device_expires
        and left.machine_id == right.machine_id
        and left.cooldown_until == right.cooldown_until
        and left.cooldown_reason == right.cooldown_reason
    )


@dataclass
class _UsageCache:
    reading: dict[str, Any] | None = None
    expires_at: float = 0

    def display(self, now: float) -> dict[str, Any] | None:
        return deepcopy(self.reading) if now < self.expires_at else None


class CredentialCoordinator:
    """Coordinate account-scoped token refresh, persistence and health state."""

    def __init__(
        self,
        config_manager: Any,
        *,
        provider_type: str,
        default_source_id: str,
        default_source_factory: DefaultSourceFactory,
        refresh_credentials: RefreshCredentials,
        refresh_device_credentials: RefreshDeviceCredentials,
        refresh_skew_seconds: int = 300,
        usage_cache_ttl_seconds: int = 30,
    ) -> None:
        self._config_manager = config_manager
        self.provider_type = provider_type
        self.default_source_id = default_source_id
        self.default_source_factory = default_source_factory
        self._refresh_credentials = refresh_credentials
        self._refresh_device_credentials = refresh_device_credentials
        self._refresh_skew_seconds = refresh_skew_seconds
        self._usage_cache_ttl_seconds = usage_cache_ttl_seconds
        self._source_locks: dict[str, asyncio.Lock] = {}
        self._usage_queries: dict[
            tuple[str, str, str], asyncio.Task[dict[str, Any]]
        ] = {}
        self._states: dict[str, CredentialStatus] = {}
        self._usage_cache: dict[str, _UsageCache] = {}
        self._view_secret = secrets.token_bytes(32)
        self.sealer: CredentialSealer | None = None
        self.check_write: Callable[[], None] | None = None
        # Bound by the registry so a registry built later can reach back.
        self.providers: Any = None

    def ensure_writable(self) -> None:
        """Recheck host compatibility for operations retained across a reload."""
        if self.check_write is not None:
            self.check_write()

    @property
    def config_manager(self) -> Any:
        """Return the configuration manager this coordinator belongs to."""
        return self._config_manager

    def update_refresh_callbacks(
        self,
        refresh_credentials: RefreshCredentials,
        refresh_device_credentials: RefreshDeviceCredentials,
    ) -> None:
        """Refresh the callbacks after a plugin module hot reload."""
        self._refresh_credentials = refresh_credentials
        self._refresh_device_credentials = refresh_device_credentials

    def forget(self, source_id: str) -> None:
        """Drop cached health and quota for a replaced or removed login."""
        self._states.pop(source_id, None)
        self._usage_cache.pop(source_id, None)

    def config(self) -> Any:
        if self._config_manager is None:
            raise CredentialSourceError(
                "The AstrBot configuration manager is unavailable."
            )
        conf = getattr(self._config_manager, "default_conf", None)
        if conf is None:
            raise CredentialSourceError(
                "The AstrBot configuration manager is unavailable."
            )
        return conf

    def source_lock(self, source_id: str) -> asyncio.Lock:
        return self._source_locks.setdefault(source_id, asyncio.Lock())

    def source(self, source_id: str) -> dict[str, Any]:
        source = find_source(self.config(), source_id, self.provider_type)
        if source is None:
            if source_id == self.default_source_id and not self._accounts():
                raise CredentialsNotConfiguredError("No Qoder account is signed in.")
            raise CredentialSourceError(
                "The configured Qoder account was not found.",
                code="provider_not_found",
            )
        return source

    def _accounts(self) -> list[dict[str, Any]]:
        sources = account_sources(self.config(), self.provider_type)
        return (
            [s for s in sources if isinstance(s, dict)]
            if isinstance(sources, list)
            else []
        )

    def _snapshot_from_source(
        self,
        source_id: str,
        source: dict[str, Any],
    ) -> CredentialSnapshot:
        creds = parse_credentials(source.get("key"), self.sealer)
        mode = source.get("credential_mode")
        if mode not in CREDENTIAL_MODES:
            mode = _as_string(creds.get("credential_mode"))
        return CredentialSnapshot(
            source_id=source_id,
            job_token=_as_string(creds.get("job_token")),
            refresh_token=_as_string(creds.get("refresh_token")),
            expires=_as_timestamp(creds.get("expires")),
            uid=_as_string(creds.get("uid")),
            email=_as_string(creds.get("email")),
            name=_as_string(creds.get("name")),
            machine_id=_as_string(creds.get("machine_id")),
            personal_token=_as_string(creds.get("personal_token")),
            device_token=_as_string(creds.get("device_token")),
            device_refresh_token=_as_string(creds.get("device_refresh_token")),
            device_expires=_as_timestamp(creds.get("device_expires")),
            cooldown_until=_as_timestamp(creds.get("cooldown_until")),
            cooldown_reason=_as_string(creds.get("cooldown_reason")) or None,
            credential_mode=mode if mode in CREDENTIAL_MODES else DEVICE,
        )

    def read_snapshot(self, source_id: str) -> CredentialSnapshot:
        return self._snapshot_from_source(source_id, self.source(source_id))

    def source_settings(self, source_id: str | None = None) -> dict[str, str]:
        """Return only non-secret source settings required by control-plane calls."""
        source = self.source(source_id or self.default_source_id)
        gateway = subscription_gateway(self.config(), self.provider_type) or {}
        return {"proxy": _as_string(source.get("proxy") or gateway.get("proxy"))}

    def gateway_proxy(self) -> str:
        """The proxy saved on the shared source, for a login with no account yet."""
        gateway = subscription_gateway(self.config(), self.provider_type) or {}
        return _as_string(gateway.get("proxy"))

    def _needs_refresh(
        self,
        snapshot: CredentialSnapshot,
        *,
        force_refresh: bool,
    ) -> bool:
        if not snapshot.can_refresh:
            return False
        if force_refresh:
            return True
        if snapshot.expires is None:
            return True
        return snapshot.expires <= time.time() + self._refresh_skew_seconds

    def _settle(
        self,
        source_id: str,
        snapshot: CredentialSnapshot,
        *,
        force_refresh: bool,
    ) -> CredentialSnapshot:
        """Return a snapshot that needs no refresh, or ask for a new sign-in.

        A spent job token with neither a refresh token nor a Personal Access
        Token cannot be renewed, so it is reported as needing reauthorization
        instead of being handed out and failing upstream with a 401.
        """
        if not snapshot.can_refresh and (
            force_refresh or snapshot.is_job_token_expired()
        ):
            self._states[source_id] = CredentialStatus("reauth_required")
            raise ReauthenticationRequiredError(
                "Qoder credentials require reauthorization.",
                credential_mode=snapshot.credential_mode,
            )
        self._states[source_id] = CredentialStatus("ready")
        return snapshot

    async def _persist(
        self,
        source_id: str,
        source: dict[str, Any],
        creds: dict[str, Any],
    ) -> CredentialSnapshot:
        self.ensure_writable()
        source["key"] = dump_credentials(creds, self.sealer)
        committed = await self.config().save_config_async()
        persisted = self._snapshot_from_source(source_id, self.source(source_id))
        expected = self._snapshot_from_source(
            source_id, {"key": normalize_credentials(creds)}
        )
        if not credentials_match(persisted, expected):
            if committed is False:
                raise CredentialPersistenceError(
                    "The refreshed Qoder credential could not be saved safely."
                )
            raise CredentialPersistenceError(
                "The refreshed Qoder credential could not be confirmed after saving."
            )
        return persisted

    async def get_snapshot(
        self,
        source_id: str | None = None,
        *,
        force_refresh: bool = False,
        check_cooldown: bool = True,
        validate_snapshot: Callable[[CredentialSnapshot], None] | None = None,
    ) -> CredentialSnapshot:
        """Return a current account snapshot, refreshing its job token once when needed."""
        resolved_source_id = source_id or self.default_source_id
        snapshot = self.read_snapshot(resolved_source_id)
        if validate_snapshot is not None:
            validate_snapshot(snapshot)
        if not snapshot.job_token:
            self._states[resolved_source_id] = CredentialStatus("not_logged_in")
            raise CredentialsNotConfiguredError("Qoder credentials are not configured.")
        if check_cooldown and snapshot.is_cooling_down():
            status = CredentialStatus(
                "cooling",
                snapshot.cooldown_until,
                snapshot.cooldown_reason,
            )
            self._states[resolved_source_id] = status
            raise CredentialCooldownError(
                snapshot.cooldown_until,
                snapshot.cooldown_reason,
            )
        if not self._needs_refresh(snapshot, force_refresh=force_refresh):
            return self._settle(
                resolved_source_id, snapshot, force_refresh=force_refresh
            )

        async with self.source_lock(resolved_source_id):
            snapshot = self.read_snapshot(resolved_source_id)
            if validate_snapshot is not None:
                validate_snapshot(snapshot)
            if check_cooldown and snapshot.is_cooling_down():
                status = CredentialStatus(
                    "cooling",
                    snapshot.cooldown_until,
                    snapshot.cooldown_reason,
                )
                self._states[resolved_source_id] = status
                raise CredentialCooldownError(
                    snapshot.cooldown_until,
                    snapshot.cooldown_reason,
                )
            if not self._needs_refresh(snapshot, force_refresh=force_refresh):
                return self._settle(
                    resolved_source_id, snapshot, force_refresh=force_refresh
                )

            self.ensure_writable()
            source = self.source(resolved_source_id)
            self._states[resolved_source_id] = CredentialStatus("refreshing")
            try:
                refreshed = await self._refresh_credentials(
                    {
                        "job_token": snapshot.job_token,
                        "refresh_token": snapshot.refresh_token,
                        "expires": snapshot.expires,
                        "personal_token": snapshot.personal_token,
                        "uid": snapshot.uid,
                        "email": snapshot.email,
                        "name": snapshot.name,
                        "machine_id": snapshot.machine_id,
                        "device_token": snapshot.device_token,
                        "device_refresh_token": snapshot.device_refresh_token,
                        "device_expires": snapshot.device_expires,
                        "credential_mode": snapshot.credential_mode,
                    },
                    self.source_settings(resolved_source_id)["proxy"] or None,
                )
            except Exception as exc:  # noqa: BLE001 - sanitize refresh callback failures
                if not snapshot.is_job_token_expired() and not force_refresh:
                    self._states[resolved_source_id] = CredentialStatus("degraded")
                    return snapshot
                if isinstance(exc, ReauthenticationRequiredError):
                    self._states[resolved_source_id] = CredentialStatus(
                        "reauth_required"
                    )
                    raise ReauthenticationRequiredError(
                        "Qoder credentials require reauthorization.",
                        credential_mode=snapshot.credential_mode,
                    ) from None
                self._states[resolved_source_id] = CredentialStatus("degraded")
                raise CredentialRefreshError(
                    "Qoder credential refresh failed. Retry the request."
                ) from None

            latest = self.read_snapshot(resolved_source_id)
            if (
                latest.job_token != snapshot.job_token
                or latest.refresh_token != snapshot.refresh_token
            ):
                self._states[resolved_source_id] = CredentialStatus("ready")
                return latest

            persisted = await self._persist(resolved_source_id, source, refreshed)
            self._states[resolved_source_id] = CredentialStatus("ready")
            self._usage_cache.pop(resolved_source_id, None)
            return persisted

    async def refresh_device_token(self, source_id: str) -> CredentialSnapshot:
        """Rotate a device-flow account's device token and persist the new pair.

        Raises ``ReauthenticationRequiredError`` when Qoder refuses the device
        refresh token, and ``CredentialRefreshError`` for any other failure.
        """
        async with self.source_lock(source_id):
            source = self.source(source_id)
            snapshot = self._snapshot_from_source(source_id, source)
            if not snapshot.device_refresh_token:
                raise ReauthenticationRequiredError(
                    "This account has no device refresh token.",
                    credential_mode=snapshot.credential_mode,
                )
            try:
                rotated = await self._refresh_device_credentials(
                    snapshot.device_refresh_token,
                    self.source_settings(source_id)["proxy"] or None,
                )
            except ReauthenticationRequiredError:
                self._states[source_id] = CredentialStatus("reauth_required")
                raise
            except Exception as exc:
                raise CredentialRefreshError(
                    "Qoder device token refresh failed. Retry the request."
                ) from exc
            creds = parse_credentials(source.get("key"), self.sealer)
            creds.update(
                device_token=rotated["device_token"],
                device_refresh_token=rotated["device_refresh_token"],
                device_expires=rotated["device_expires"],
            )
            persisted = await self._persist(source_id, source, creds)
            self._states[source_id] = CredentialStatus("ready")
            return persisted

    async def mark_cooling(
        self,
        source_id: str | None,
        cooldown_until: int | None,
        *,
        reason: str = "usage_limit_reached",
        expected_job_token: str | None = None,
    ) -> CredentialSnapshot:
        """Persist or clear a quota cooldown without overwriting a newer login."""
        resolved_source_id = source_id or self.default_source_id
        async with self.source_lock(resolved_source_id):
            source = self.source(resolved_source_id)
            current = self._snapshot_from_source(resolved_source_id, source)
            if expected_job_token and current.job_token != expected_job_token:
                return current
            creds = parse_credentials(source.get("key"), self.sealer)
            if cooldown_until is not None:
                creds["cooldown_until"] = cooldown_until
                creds["cooldown_reason"] = reason
            else:
                creds.pop("cooldown_until", None)
                creds.pop("cooldown_reason", None)
            persisted = await self._persist(resolved_source_id, source, creds)
            self._states[resolved_source_id] = (
                CredentialStatus(
                    "cooling", persisted.cooldown_until, persisted.cooldown_reason
                )
                if cooldown_until is not None
                else CredentialStatus("ready")
            )
            return persisted

    async def get_usage(
        self,
        source_id: str | None,
        fetch_usage: UsageFetcher,
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Fetch quota with account-scoped single-flight and a short cache."""
        resolved_source_id = source_id or self.default_source_id
        cached = self._usage_cache.get(resolved_source_id)
        if cached is not None and not force_refresh:
            reading = cached.display(time.monotonic())
            if reading is not None:
                return reading

        snapshot = await self.get_snapshot(resolved_source_id, check_cooldown=False)
        key = (resolved_source_id, snapshot.credential_mode, snapshot.job_token)
        pending = self._usage_queries.get(key)
        if pending is None:

            async def fetch() -> dict[str, Any]:
                try:
                    usage = await fetch_usage(snapshot)
                    self._usage_cache[resolved_source_id] = _UsageCache(
                        reading=deepcopy(usage),
                        expires_at=time.monotonic() + self._usage_cache_ttl_seconds,
                    )
                    return usage
                finally:
                    self._usage_queries.pop(key, None)

            pending = asyncio.create_task(fetch())
            self._usage_queries[key] = pending
            # A cancelled waiter must not cancel the shared request or leave an
            # unobserved exception if it was the last consumer.
            pending.add_done_callback(
                lambda task: None if task.cancelled() else task.exception()
            )
        return deepcopy(await asyncio.shield(pending))

    def status(self, source_id: str | None = None) -> CredentialStatus:
        """Return a safe state without requesting or exposing credentials."""
        resolved_source_id = source_id or self.default_source_id
        try:
            snapshot = self.read_snapshot(resolved_source_id)
        except CredentialSchemaError:
            return CredentialStatus("invalid")
        except CredentialError:
            return CredentialStatus("not_logged_in")
        if not snapshot.job_token:
            return CredentialStatus("not_logged_in")
        if snapshot.is_cooling_down():
            return CredentialStatus(
                "cooling",
                snapshot.cooldown_until,
                snapshot.cooldown_reason,
            )
        if snapshot.is_job_token_expired() and not snapshot.can_refresh:
            return CredentialStatus("reauth_required")
        return self._states.get(resolved_source_id, CredentialStatus("ready"))

    def account_view(self, source_id: str | None = None) -> dict[str, Any]:
        """Return account metadata and a revision without exposing credentials."""
        resolved_source_id = source_id or self.default_source_id
        source = self.source(resolved_source_id)
        mode = source.get("credential_mode", DEVICE)
        result = self.status(resolved_source_id).as_dict()
        result.update(
            id=resolved_source_id,
            name=source.get("name") or resolved_source_id,
            enabled=self.providers.enabled(resolved_source_id),
            routing_mode=self.providers.routing_mode(resolved_source_id),
            credential_mode=mode,
        )
        try:
            snapshot = self.read_snapshot(resolved_source_id)
        except CredentialError:
            return result
        if snapshot.job_token:
            identity = json.dumps([mode, snapshot.uid, snapshot.job_token]).encode()
            result["account_revision"] = hmac.new(
                self._view_secret, identity, hashlib.sha256
            ).hexdigest()
            if snapshot.email:
                result["email"] = snapshot.email
            if snapshot.uid:
                result["uid"] = snapshot.uid
        return result

    def ensure_inference_available(self, source_id: str) -> CredentialSnapshot:
        """Raise unless this account may start a new inference attempt."""
        self.ensure_writable()
        self.providers.ensure_enabled(source_id)
        snapshot = self.read_snapshot(source_id)
        if snapshot.is_job_token_expired() and not snapshot.can_refresh:
            self._states[source_id] = CredentialStatus("reauth_required")
        if snapshot.is_cooling_down():
            raise CredentialCooldownError(
                snapshot.cooldown_until, snapshot.cooldown_reason
            )
        if (
            self._states.get(source_id, CredentialStatus("ready")).state
            == "reauth_required"
        ):
            raise ReauthenticationRequiredError(
                "Sign in to this Provider again.",
                credential_mode=snapshot.credential_mode,
            )
        return snapshot

    def mark_reauthentication(self, snapshot: CredentialSnapshot) -> None:
        """Do not mark a replacement login as broken after an old request fails."""
        try:
            current = self.read_snapshot(snapshot.source_id)
        except CredentialError:
            return
        if current.job_token == snapshot.job_token:
            self._states[snapshot.source_id] = CredentialStatus("reauth_required")

    async def ensure_default_source(self) -> None:
        """Consolidate accounts behind the single subscription source."""
        await self.providers.migrate()


__all__ = [
    "CREDENTIAL_MODES",
    "DEVICE",
    "PAT",
    "SEALED_PREFIX",
    "CredentialCooldownError",
    "CredentialCoordinator",
    "CredentialError",
    "CredentialPersistenceError",
    "CredentialRefreshError",
    "CredentialSchemaError",
    "CredentialSealer",
    "CredentialSnapshot",
    "CredentialSourceError",
    "CredentialStatus",
    "CredentialsNotConfiguredError",
    "DefaultSourceFactory",
    "ProviderDisabledError",
    "ReauthenticationRequiredError",
    "RefreshCredentials",
    "RefreshDeviceCredentials",
    "UsageFetcher",
    "account_sources",
    "credentials_match",
    "dump_credentials",
    "find_source",
    "is_sealed",
    "normalize_credentials",
    "parse_credentials",
    "subscription_gateway",
]
