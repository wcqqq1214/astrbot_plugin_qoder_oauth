"""Shared fakes for framework-free tests: no network, no AstrBot, no credential."""

from __future__ import annotations

import json
from typing import Any

from src import credential_store as store
from src.provider_registry import ProviderRegistry

PT = "Qoder Subscribe"
FAR = 4_000_000_000


class FakeConfig(dict):
    def __init__(self, *args: Any, commit: bool = True, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.commit = commit
        self.saved = 0

    async def save_config_async(self) -> bool:
        self.saved += 1
        return self.commit


class FakeConfigManager:
    def __init__(self, conf: FakeConfig) -> None:
        self.default_conf = conf


class FakeSealer:
    """A reversible stand-in for the Fernet sealer."""

    def seal(self, text: str) -> str:
        return store.SEALED_PREFIX + text[::-1]

    def open(self, value: str) -> str:
        return value.removeprefix(store.SEALED_PREFIX)[::-1]


def record(
    *,
    job_token: str = "jt-1",
    refresh_token: str = "jrt-1",
    expires: int | None = FAR,
    uid: str = "u-1",
    email: str = "a@example.com",
    name: str = "a@example.com",
    machine_id: str = "11111111-2222-4333-8444-555555555555",
    personal_token: str = "",
    device_token: str = "",
    device_refresh_token: str = "",
    device_expires: int | None = None,
    cooldown_until: int | None = None,
    mode: str = "device",
) -> str:
    """A stored credential record as JSON text."""
    key: dict[str, Any] = {
        "schema_version": 1,
        "job_token": job_token,
        "refresh_token": refresh_token,
        "uid": uid,
        "email": email,
        "name": name,
        "machine_id": machine_id,
        "personal_token": personal_token,
        "device_token": device_token,
        "device_refresh_token": device_refresh_token,
        "credential_mode": mode,
    }
    if expires is not None:
        key["expires"] = expires
    if device_expires is not None:
        key["device_expires"] = device_expires
    if cooldown_until is not None:
        key["cooldown_until"] = cooldown_until
    return json.dumps(key)


def account(
    source_id: str = "acc-1",
    *,
    key: str | None = None,
    enable: bool = True,
    routing_mode: str = "fixed",
    name: str = "a@example.com",
    mode: str = "device",
    **record_fields: Any,
) -> dict[str, Any]:
    return {
        "id": source_id,
        "type": PT,
        "name": name,
        "enable": enable,
        "key": key if key is not None else record(**record_fields),
        "credential_mode": mode,
        "oauth_routing_mode": routing_mode,
    }


def gateway_source(*accounts: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "id": PT,
        "type": PT,
        "oauth_gateway": True,
        "key": "",
        "oauth_accounts": list(accounts),
        "oauth_routing": {
            "default_account_id": accounts[0]["id"] if accounts else None,
            "models": {},
        },
        **extra,
    }


def config(*accounts: dict[str, Any], commit: bool = True, **extra: Any) -> FakeConfig:
    """A configuration with the subscription gateway holding ``accounts``."""
    return FakeConfig(
        {
            "provider_sources": [gateway_source(*accounts)],
            "provider": [],
            **extra,
        },
        commit=commit,
    )


def coordinator(
    conf: FakeConfig,
    *,
    refresh: Any = None,
    refresh_device: Any = None,
    sealer: Any = None,
) -> store.CredentialCoordinator:
    async def never(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise AssertionError("refresh must not be called")

    built = store.CredentialCoordinator(
        FakeConfigManager(conf),
        provider_type=PT,
        default_source_id=PT,
        default_source_factory=lambda: {
            "id": PT,
            "type": PT,
            "key": "",
            "enable": True,
        },
        refresh_credentials=refresh or never,
        refresh_device_credentials=refresh_device or never,
        refresh_skew_seconds=300,
    )
    built.providers = ProviderRegistry(built)
    built.sealer = sealer
    return built


def stored_key(conf: FakeConfig, source_id: str, sealer: Any = None) -> dict[str, Any]:
    """The credential record saved for one account."""
    accounts = conf["provider_sources"][0]["oauth_accounts"]
    return store.parse_credentials(
        next(a["key"] for a in accounts if a["id"] == source_id), sealer
    )


def account_ids(conf: FakeConfig) -> list[str]:
    return [a["id"] for a in conf["provider_sources"][0]["oauth_accounts"]]
