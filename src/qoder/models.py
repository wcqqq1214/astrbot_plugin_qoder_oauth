"""Qoder's model catalogue.

Models are fetched live from ``GET /algo/api/v2/model/list?Encode=1`` with the
same COSY envelope the chat endpoint uses, so the plugin never depends on a
hard-coded list. Ported from CLIProxyAPI
``internal/auth/qoder/models.go``; the capability, price and promotion fields
follow magpie's Qoder plugin (``packages/qoder/index.mjs``).

The ``app`` scene is what the chat endpoint serves: its request names the
``app`` session type. A ``chat`` model the app scene no longer lists follows
the last model the two scenes share, so a model picked before stays listed.

AstrBot knows a model by the name Qoder shows (``MiniMax-M4``); the catalogue
key behind it (``mmodel_latest``) is what a request has to name.

The listing also states what each model can do and what it costs: its context
windows, its thinking efforts, whether it sees images, its price factor and
the off-peak promotion. A request declares the capabilities, so the catalogue
entry travels with the key all the way to the chat body.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

from .constants import (
    API_HOST,
    MODEL_LIST_PATH,
    NON_ROUTABLE_MODEL_KEYS,
    ROUTING_TIER_KEYS,
)
from .cosy import QoderUser, build_headers
from .errors import QoderAuthError, QoderError, is_login_expired, raise_for_status

_MODELS_TIMEOUT = 10.0

#: What a request declares for a model the listing describes no further.
DEFAULT_CONTEXT_LENGTH = 200000
DEFAULT_REASONING_EFFORT = "medium"

_EFFORT_ORDER = ("minimal", "low", "medium", "high", "xhigh", "max")
_FIVE_EFFORTS = ("low", "medium", "high", "xhigh", "max")


@dataclass(frozen=True)
class Promotion:
    """The off-peak discount a listing entry carries.

    Qoder's own client shows the badge while ``active`` is true; the window is
    the local time the discount runs in, in ``timezone``.
    """

    active: bool
    discount_factor: float
    before_price_factor: float
    window_start: str
    window_end: str
    timezone: str
    badge: dict[str, str] = field(default_factory=dict)
    description: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ModelInfo:
    """One model of the listing, with the capabilities a request declares.

    ``context_length`` is the window Qoder's own client picks by default and
    ``windows`` every window the model offers; ``reasoning_effort`` is the
    effort it defaults to and ``enable_thinking`` whether the listing offers
    thinking at all.
    """

    key: str
    display_name: str
    is_vl: bool = True
    is_reasoning: bool = True
    context_length: int = DEFAULT_CONTEXT_LENGTH
    reasoning_effort: str = DEFAULT_REASONING_EFFORT
    enable_thinking: bool = True
    windows: tuple[int, ...] = ()
    max_input_tokens: int = 0
    efforts: tuple[str, ...] = ()
    price_factor: float = 0.0
    original_price_factor: float = 0.0
    free: bool = False
    promotion: Promotion | None = None

    @property
    def id(self) -> str:
        """The model id AstrBot sees: the name Qoder shows, e.g. ``MiniMax-M4``."""
        return self.display_name

    @property
    def is_tier(self) -> bool:
        """Whether the key routes inside Qoder instead of naming one model."""
        return self.key in ROUTING_TIER_KEYS

    @property
    def rate(self) -> float:
        """What a request costs, as a multiple of the plan's base price."""
        promotion = self.promotion
        if promotion is None or not (
            promotion.active and promotion.before_price_factor > 0
        ):
            return max(self.price_factor, 0.0)
        return self.price_factor or (
            promotion.before_price_factor * promotion.discount_factor
        )

    @property
    def rate_was(self) -> float:
        """The price a running discount is taken off; 0 when there is none."""
        promotion = self.promotion
        was = max(self.original_price_factor, 0.0)
        if promotion is not None and (
            promotion.active and promotion.before_price_factor > 0
        ):
            was = promotion.before_price_factor
        return was if was > self.rate else 0.0


def build_models_url(base_url: str = API_HOST) -> str:
    """The catalogue URL on the inference host."""
    return f"{base_url.rstrip('/')}{MODEL_LIST_PATH}"


def is_routable_model(key: str) -> bool:
    """Whether a listing key names a model a request can ask for.

    ``auto`` and ``default`` are aggregates the gateway routes itself, not
    models a caller can select.
    """
    return key.strip() not in NON_ROUTABLE_MODEL_KEYS


def _scene_models(body: dict[str, Any]) -> list[dict[str, Any]]:
    """The listing entries a request can name, in Qoder's own order.

    The app scene comes first, then each chat model the app scene no longer
    lists, after the last model the two scenes share. An entry the app scene
    also has is kept once, as the app scene's own.
    """
    entries = list(body.get("app") or [])
    after = -1
    for entry in body.get("chat") or []:
        shared = next(
            (
                index
                for index, other in enumerate(entries)
                if other.get("key") == entry.get("key")
            ),
            -1,
        )
        if shared >= 0:
            after = shared
            continue
        after += 1
        entries.insert(after, entry)
    return entries


def _positive_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def _number(value: Any) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return 0.0


def _texts(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {key: text for key, text in value.items() if isinstance(text, str)}


def _windows(entry: dict[str, Any]) -> tuple[tuple[int, ...], int]:
    """Every context window the entry offers, smallest first, and the default.

    ``max_input_tokens`` is not a window: it is what a request that names none
    gets, where the default window is what Qoder's own client asks for.
    """
    counts: list[int] = []
    default = 0
    for option in (entry.get("context_config") or {}).values():
        count = _positive_int(option.get("token_count"))
        if count is None:
            continue
        if count not in counts:
            counts.append(count)
        if option.get("is_default"):
            default = count
    return tuple(sorted(counts)), default


def _efforts(entry: dict[str, Any]) -> tuple[str, ...]:
    """The thinking efforts the entry offers, weakest first."""
    enabled = (entry.get("thinking_config") or {}).get("enabled") or {}
    names = list((enabled.get("efforts") or {}).keys())
    return tuple(
        sorted(
            names,
            key=lambda name: (
                _EFFORT_ORDER.index(name)
                if name in _EFFORT_ORDER
                else len(_EFFORT_ORDER),
                name,
            ),
        )
    )


def _thinking(entry: dict[str, Any]) -> tuple[bool, str]:
    """Whether the model thinks by default, and the effort it defaults to."""
    enabled = (entry.get("thinking_config") or {}).get("enabled") or {}
    efforts = enabled.get("efforts") or {}
    effort = next(
        (name for name, option in efforts.items() if option.get("is_default")),
        DEFAULT_REASONING_EFFORT,
    )
    return bool(enabled.get("is_default")), effort


def _promotion(entry: dict[str, Any]) -> Promotion | None:
    raw = entry.get("promotion")
    if not isinstance(raw, dict):
        return None
    return Promotion(
        active=raw.get("active") is True,
        discount_factor=_number(raw.get("discount_factor")),
        before_price_factor=_number(raw.get("before_promotion_price_factor")),
        window_start=str(raw.get("window_start") or ""),
        window_end=str(raw.get("window_end") or ""),
        timezone=str(raw.get("timezone") or ""),
        badge=_texts(raw.get("badge")),
        description=_texts(raw.get("description")),
    )


def _free(entry: dict[str, Any]) -> bool:
    """Whether a request costs the plan no credits.

    A price of 0 is free unless an active promotion took it there: that is a
    discount for the while it lasts, not a free model. ``is_free`` is no word
    on the price — Qoder's listing has it true on a model at 0.5× — so it is
    read only from an entry with no price at all.
    """
    price = entry.get("price_factor")
    if not isinstance(price, (int, float)) or isinstance(price, bool):
        return entry.get("is_free") is True
    if price != 0:
        return False
    promotion = entry.get("promotion")
    if not isinstance(promotion, dict) or promotion.get("active") is not True:
        return True
    return _number(promotion.get("before_promotion_price_factor")) <= 0


def parse_models(body: Any) -> list[ModelInfo]:
    """The enabled, routable models a listing body names.

    ``body`` may be the raw JSON text or an already-decoded mapping.
    """
    if isinstance(body, (bytes, bytearray, str)):
        try:
            body = json.loads(body)
        except ValueError as exc:
            raise QoderError("Qoder's model listing is not valid JSON.") from exc
    if not isinstance(body, dict):
        raise QoderError("Qoder's model listing is not a JSON object.")
    models: list[ModelInfo] = []
    for entry in _scene_models(body):
        enable_thinking, reasoning_effort = _thinking(entry)
        windows, default_window = _windows(entry)
        limit = _positive_int(entry.get("max_input_tokens")) or 0
        model = ModelInfo(
            key=str(entry.get("key") or ""),
            display_name=str(entry.get("display_name") or ""),
            is_vl=bool(entry.get("is_vl", True)),
            is_reasoning=bool(entry.get("is_reasoning", True)),
            context_length=default_window or limit or DEFAULT_CONTEXT_LENGTH,
            enable_thinking=enable_thinking,
            reasoning_effort=reasoning_effort,
            windows=windows,
            max_input_tokens=limit,
            efforts=_efforts(entry),
            price_factor=_number(entry.get("price_factor")),
            original_price_factor=_number(entry.get("original_price_factor")),
            free=_free(entry),
            promotion=_promotion(entry),
        )
        if entry.get("enable") and is_routable_model(model.key):
            models.append(model)
    return models


# --- the shipped catalogue ----------------------------------------------------

_OFF_PEAK_BADGE = {"en": "Off-Peak 60% off", "zh": "错峰 4 折"}
_OFF_PEAK_DESCRIPTION = {
    "en": "Off-Peak 60% off (10 PM-8 AM UTC+8)",
    "zh": "错峰时段4折优惠（10 PM-8 AM UTC+8）",
}
_OFF_PEAK_WINDOW = ("22:00", "08:00", "Asia/Singapore")

#: The catalogue as Qoder served it on 2026-12-05, for when the listing cannot
#: be read. Qoder changes its line-up, so this only keeps a signed-in account
#: talking until the listing answers again; it is never preferred over it.
_SHIPPED: tuple[dict[str, Any], ...] = (
    {
        "key": "ultimate",
        "name": "Ultimate",
        "limit": 1_000_000,
        "price": 2.0,
        "efforts": _FIVE_EFFORTS,
        "default": "high",
    },
    {"key": "fast", "name": "Fast", "price": 0.6, "reasoning": False},
    {
        "key": "efficient",
        "name": "Efficient",
        "price": 0.0,
        "original": 0.1,
        "windows": (200_000,),
        "reasoning": False,
    },
    {
        "key": "smodel",
        "name": "Sonus",
        "price": 8.0,
        "efforts": _FIVE_EFFORTS,
        "default": "high",
    },
    {
        "key": "cmodel",
        "name": "Cantus",
        "price": 4.0,
        "efforts": _FIVE_EFFORTS,
        "default": "high",
    },
    {
        "key": "qmodel_latest",
        "name": "Qwen4-Max",
        "limit": 1_000_000,
        "price": 0.4,
        "efforts": ("low", "high", "xhigh"),
        "default": "high",
    },
    {
        "key": "qmodel_38max",
        "name": "Qwen3.8-Max",
        "price": 0.5,
        "efforts": ("low", "medium", "xhigh"),
        "default": "medium",
        "off_peak": True,
    },
    {
        "key": "qfmodel",
        "name": "Qwen3.8-Flash",
        "price": 0.1,
        "efforts": ("low", "medium", "xhigh"),
        "default": "medium",
        "off_peak": True,
    },
    {
        "key": "mmodel_latest",
        "name": "MiniMax-M4",
        "price": 0.16,
        "original": 0.2,
        "efforts": _FIVE_EFFORTS,
        "default": "xhigh",
    },
    {
        "key": "jmodel",
        "name": "Step-5",
        "limit": 1_000_000,
        "price": 0.18,
        "original": 0.3,
        "efforts": ("low", "medium", "high", "max"),
        "default": "high",
    },
    {
        "key": "gmodel_latest",
        "name": "GLM-5.4",
        "price": 0.8,
        "efforts": ("low", "high", "max"),
        "default": "high",
    },
    {
        "key": "gmodel",
        "name": "GLM-5.3",
        "price": 0.8,
        "efforts": ("low", "high", "max"),
        "default": "high",
    },
    {
        "key": "gfmodel",
        "name": "GLM-5.3-Flash",
        "limit": 1_000_000,
        "price": 0.1,
        "efforts": ("high", "max"),
        "default": "max",
    },
    {
        "key": "kmodel_latest",
        "name": "Kimi-K3.1-Pro",
        "price": 1.0,
        "efforts": ("low", "high", "max"),
        "default": "high",
        "reasoning": False,
    },
    {
        "key": "kmodel",
        "name": "Kimi-K2.8-Preview",
        "price": 0.8,
        "efforts": ("low", "high", "max"),
        "default": "high",
        "reasoning": False,
    },
    {
        "key": "dmodel",
        "name": "DeepSeek-V4-Pro",
        "limit": 1_000_000,
        "price": 0.5,
        "efforts": ("high", "max"),
        "default": "max",
    },
    {
        "key": "dfmodel",
        "name": "DeepSeek-Flash",
        "limit": 1_000_000,
        "price": 0.1,
        "efforts": ("low", "high", "max"),
        "default": "high",
    },
    {
        "key": "mmodel",
        "name": "MiniMax-M3.1-Flash",
        "price": 0.1,
        "efforts": _FIVE_EFFORTS,
        "default": "xhigh",
    },
)


def _shipped(entry: dict[str, Any]) -> ModelInfo:
    efforts = tuple(entry.get("efforts") or ())
    windows = tuple(entry.get("windows") or (200_000, 400_000, 1_000_000))
    price = float(entry.get("price", 0.0))
    start, end, timezone = _OFF_PEAK_WINDOW
    return ModelInfo(
        key=entry["key"],
        display_name=entry["name"],
        is_reasoning=entry.get("reasoning", bool(efforts)),
        context_length=200_000,
        reasoning_effort=entry.get("default") or DEFAULT_REASONING_EFFORT,
        enable_thinking=bool(efforts),
        windows=windows,
        max_input_tokens=int(entry.get("limit", 180_000)),
        efforts=efforts,
        price_factor=price,
        original_price_factor=float(entry.get("original", 0.0)),
        free=price == 0.0,
        promotion=Promotion(
            active=False,
            discount_factor=0.4,
            before_price_factor=price,
            window_start=start,
            window_end=end,
            timezone=timezone,
            badge=dict(_OFF_PEAK_BADGE),
            description=dict(_OFF_PEAK_DESCRIPTION),
        )
        if entry.get("off_peak")
        else None,
    )


#: What the plugin offers when Qoder's listing cannot be read.
FALLBACK_MODELS: tuple[ModelInfo, ...] = tuple(_shipped(entry) for entry in _SHIPPED)


def offline_models() -> list[ModelInfo]:
    """The shipped catalogue, for a listing Qoder will not serve."""
    return list(FALLBACK_MODELS)


async def fetch_models(
    client: httpx.AsyncClient,
    user: QoderUser,
    *,
    base_url: str = API_HOST,
) -> list[ModelInfo]:
    """Fetch and parse the catalogue the signed-in account can use."""
    url = build_models_url(base_url)
    response = await client.get(
        url, headers=build_headers(url, user, ""), timeout=_MODELS_TIMEOUT
    )
    if response.status_code < 200 or response.status_code >= 300:
        raise_for_status(response.status_code, response.text)
    if is_login_expired(response.text):
        # Qoder answers an expired login with HTTP 200 and a body the parser
        # would read as a listing with no models in it.
        raise QoderAuthError(response.status_code, "Qoder says the login expired.")
    return parse_models(response.text)
