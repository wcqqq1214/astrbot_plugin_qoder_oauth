"""Qoder's account quota.

The desktop client's usage endpoint answers an envelope of
``{displayMode, qoderUsage}``; the plugin reads the credit pools out of it.
Ported from CLIProxyAPI ``internal/auth/qoder/usage.go`` (the endpoint and its
validation) and magpie's Qoder plugin (the pool fields and their aliases).

The endpoint is called with a bearer token: a device token for an account
signed in through the device flow, and the job token for an account signed in
with a Personal Access Token, which has no device token.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

import httpx

from .constants import ACCOUNT_USAGE_PATH, CLIENT_TYPE, OPENAPI_HOST
from .errors import QoderAuthError, QoderError, is_login_expired, raise_for_status

_USAGE_TIMEOUT = 15.0

#: The pools a personal account can hold, in the order they are spent.
_POOLS: tuple[tuple[str, str, str], ...] = (
    ("userQuota", "user_quota", "Credits"),
    ("addOnQuota", "add_on_quota", "Add-on credits"),
    ("orgResourcePackage", "org_resource_package", "Shared credits"),
)

#: The Chinese name for a pool Qoder's envelope leaves unnamed.
_ZH_NAMES = {"Add-on credits": "加购积分"}

# Qoder names a plan by its internal tier; the account page shows the tier.
_PLAN_NAMES = {
    "personal_standard": "Free",
    "personal_pro": "Pro",
    "personal_ultra": "Ultra",
}


@dataclass(frozen=True)
class QuotaPool:
    """One pool of credits: how much of it is used and how much it holds."""

    name: str
    used: float
    total: float
    unit: str = "credits"
    resets_at_ms: int = 0
    #: When a granted package ends; it does not reset.
    expires_at_ms: int = 0
    #: The titles Qoder shows for the pool, by locale; a fixed name has none.
    titles: dict[str, str] = field(default_factory=dict)

    @property
    def remaining(self) -> float:
        return max(0.0, self.total - self.used)

    @property
    def exhausted(self) -> bool:
        return self.total > 0 and self.used >= self.total

    def display(self) -> str:
        return f"{_number(self.used)} / {_number(self.total)} {self.unit}"


@dataclass(frozen=True)
class Usage:
    """What an account's quota envelope says."""

    plan: str = ""
    pools: tuple[QuotaPool, ...] = field(default_factory=tuple)
    until_ms: int = 0
    #: Set for an enterprise envelope, which names no credit pools.
    enterprise: bool = False

    @property
    def exhausted(self) -> bool:
        """Whether every pool that holds credits has none left."""
        holding = [pool for pool in self.pools if pool.total > 0]
        return bool(holding) and all(pool.exhausted for pool in holding)


def _number(value: float) -> str:
    """A credit amount without a trailing ``.0``."""
    return f"{int(value)}" if float(value).is_integer() else f"{value:.2f}"


def _when_said(value: Any) -> int:
    """An ISO date or epoch in the envelope, in milliseconds; 0 for none."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        number = float(value)
        if not number > 0:
            return 0
        return int(number * 1000) if number < 1e12 else int(number)
    text = str(value or "").strip()
    if not text:
        return 0
    if text.isdigit():
        return _when_said(int(text))
    try:
        # ``fromisoformat`` reads the ``Z`` suffix itself (Python 3.11+).
        return int(datetime.fromisoformat(text).timestamp() * 1000)
    except ValueError:
        return 0


def _titles(entry: dict[str, Any]) -> dict[str, str]:
    """The titles Qoder shows for a pool, by locale.

    A dedicated package is named by an internal ID such as ``act-20261203-307``;
    its ``title`` label carries the name Qoder's own panel shows.
    """
    for label in entry.get("displayLabels") or []:
        if label.get("dimension") == "title":
            return dict(label.get("valueI18n") or {})
    return {}


def _pool(
    entry: Any, fallback_name: str, *, resets_at_ms: int = 0, granted: bool = False
) -> QuotaPool | None:
    """One pool of credits, or ``None`` when the entry names no usable quota."""
    if not isinstance(entry, dict):
        return None
    total = entry.get("total")
    if total is None:
        total = entry.get("cap")
    if not isinstance(total, (int, float)) or isinstance(total, bool) or total < 0:
        return None
    used = entry.get("used")
    if used is None and isinstance(entry.get("remaining"), (int, float)):
        used = total - entry["remaining"]
    if not isinstance(used, (int, float)) or isinstance(used, bool) or used < 0:
        return None
    name = entry.get("name")
    unit = entry.get("unit")
    return QuotaPool(
        name=str(name).strip()
        if isinstance(name, str) and name.strip()
        else fallback_name,
        used=min(float(used), float(total)),
        total=float(total),
        unit=str(unit).strip() if isinstance(unit, str) and unit.strip() else "credits",
        resets_at_ms=resets_at_ms,
        # A granted package is bonus credits: it ends when its own grant
        # expires and never resets.
        expires_at_ms=_when_said(entry.get("expiresAt")) if granted else 0,
        titles=_titles(entry)
        or ({"zh-CN": _ZH_NAMES[fallback_name]} if fallback_name in _ZH_NAMES else {}),
    )


def parse_usage(envelope: Any) -> Usage:
    """The plan and credit pools an envelope names.

    ``envelope`` may be the raw JSON text or an already-decoded mapping.
    """
    if isinstance(envelope, (bytes, bytearray, str)):
        try:
            envelope = json.loads(envelope)
        except ValueError as exc:
            raise QoderError("Qoder's usage response is not valid JSON.") from exc
    if not isinstance(envelope, dict):
        raise QoderError("Qoder's usage response is not a JSON object.")
    mode = envelope.get("displayMode")
    if mode == "enterprise":
        return Usage(plan="Enterprise", enterprise=True)
    if mode != "qoder":
        raise QoderError("Qoder's usage response has an unknown display mode.")
    usage = envelope.get("qoderUsage")
    if not isinstance(usage, dict):
        raise QoderError("Qoder's usage response carries no quota data.")

    def field(camel: str, snake: str) -> Any:
        return usage[camel] if camel in usage else usage.get(snake)

    plan = field("userType", "user_type")
    until_ms = _when_said(field("expiresAt", "expires_at"))
    pools: list[QuotaPool] = []
    for camel, snake, name in _POOLS:
        pool = _pool(
            field(camel, snake),
            name,
            resets_at_ms=until_ms if name == "Credits" else 0,
        )
        if pool is not None:
            pools.append(pool)
    dedicated = field("dedicatedResourcePackages", "dedicated_resource_packages")
    if isinstance(dedicated, list):
        seen_titles: list[dict[str, str]] = []
        for entry in dedicated:
            pool = _pool(entry, "Dedicated credits", granted=True)
            if pool is None:
                continue
            # Two grants can carry one title; number the second so that each
            # reads as its own package.
            count = seen_titles.count(pool.titles) + 1
            seen_titles.append(pool.titles)
            if pool.titles and count > 1:
                pool = replace(
                    pool,
                    titles={k: f"{v} {count}" for k, v in pool.titles.items()},
                )
            pools.append(pool)
    if not pools:
        # A free account's pools are zero: Qoder's own client shows 0/0 and
        # counts the account as out of credits, so say so rather than nothing.
        pools.append(
            QuotaPool(name="Credits", used=0.0, total=0.0, resets_at_ms=until_ms)
        )
    return Usage(
        plan=_PLAN_NAMES.get(plan, str(plan or "")),
        pools=tuple(pools),
        until_ms=until_ms,
    )


async def fetch_usage(
    client: httpx.AsyncClient, token: str, *, base_url: str = OPENAPI_HOST
) -> Usage:
    """Read the signed-in account's quota with a device or job token."""
    if not token.strip():
        raise QoderError("Qoder usage needs an account token.")
    response = await client.get(
        f"{base_url.rstrip('/')}{ACCOUNT_USAGE_PATH}",
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
            "Cosy-ClientType": CLIENT_TYPE,
            "User-Agent": "Qoder",
        },
        timeout=_USAGE_TIMEOUT,
    )
    if response.status_code != 200:
        raise_for_status(response.status_code, response.text)
    if is_login_expired(response.text):
        # Qoder answers an expired login with HTTP 200 and a body the parser
        # would read as an envelope with no display mode in it.
        raise QoderAuthError(response.status_code, "Qoder says the login expired.")
    return parse_usage(response.text)
