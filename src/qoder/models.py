"""Qoder's model catalogue.

Models are fetched live from ``GET /algo/api/v2/model/list?Encode=1`` with the
same COSY envelope the chat endpoint uses, so the plugin never depends on a
hard-coded list. Ported from CLIProxyAPI
``internal/auth/qoder/models.go``.

Only the ``chat`` scene of the listing is read, which is the scene the chat
endpoint serves.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import httpx

from .constants import API_HOST, MODEL_LIST_PATH, NON_ROUTABLE_MODEL_KEYS, PROVIDER_KEY
from .cosy import QoderUser, build_headers
from .errors import QoderError, raise_for_status

_MODELS_TIMEOUT = 10.0


@dataclass(frozen=True)
class ModelInfo:
    """One entry of the listing's ``chat`` scene."""

    key: str
    display_name: str = ""
    format: str = ""
    source: str = ""
    enable: bool = False
    is_vl: bool = False
    is_reasoning: bool = False
    is_default: bool = False
    price_factor: float = 0.0
    max_input_tokens: int = 0
    max_output_tokens: int = 0

    @property
    def id(self) -> str:
        """The model id AstrBot sees, e.g. ``qoder/qfmodel``."""
        return f"{PROVIDER_KEY}/{self.key.strip()}"

    @property
    def name(self) -> str:
        """What to show a user: the display name, else the key."""
        return self.display_name.strip() or self.key.strip()


def build_models_url(base_url: str = API_HOST) -> str:
    """The catalogue URL on the inference host."""
    return f"{base_url.rstrip('/')}{MODEL_LIST_PATH}"


def is_routable_model(key: str) -> bool:
    """Whether a listing key names a model a request can ask for.

    ``auto`` and ``default`` are aggregates the gateway routes itself, not
    models a caller can select.
    """
    return key.strip() not in NON_ROUTABLE_MODEL_KEYS


def format_price_factor_credits(price_factor: float) -> str:
    """Qoder's billing multiplier for a model, as the model UI shows it.

    A missing ``price_factor`` decodes to zero and means the model is free.
    """
    return f"x{price_factor:.2f} credits"


def _model_from(entry: dict[str, Any]) -> ModelInfo:
    context_config = entry.get("context_config")
    max_output = 0
    if isinstance(context_config, dict):
        raw = context_config.get("max_output_tokens")
        if isinstance(raw, int) and not isinstance(raw, bool):
            max_output = raw
    return ModelInfo(
        key=str(entry.get("key") or ""),
        display_name=str(entry.get("display_name") or ""),
        format=str(entry.get("format") or ""),
        source=str(entry.get("source") or ""),
        enable=bool(entry.get("enable")),
        is_vl=bool(entry.get("is_vl")),
        is_reasoning=bool(entry.get("is_reasoning")),
        is_default=bool(entry.get("is_default")),
        price_factor=float(entry.get("price_factor") or 0.0),
        max_input_tokens=int(entry.get("max_input_tokens") or 0),
        max_output_tokens=max_output,
    )


def parse_models(body: Any) -> list[ModelInfo]:
    """The enabled, routable chat models a listing body names.

    ``body`` may be the raw JSON text or an already-decoded mapping.
    """
    if isinstance(body, (bytes, bytearray, str)):
        try:
            body = json.loads(body)
        except ValueError as exc:
            raise QoderError("Qoder's model listing is not valid JSON.") from exc
    if not isinstance(body, dict):
        raise QoderError("Qoder's model listing is not a JSON object.")
    chat = body.get("chat")
    if not isinstance(chat, list):
        return []
    models: list[ModelInfo] = []
    for entry in chat:
        if not isinstance(entry, dict):
            continue
        model = _model_from(entry)
        if model.enable and is_routable_model(model.key):
            models.append(model)
    return models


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
    return parse_models(response.text)
