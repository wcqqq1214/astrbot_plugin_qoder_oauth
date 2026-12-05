"""Qoder's model catalogue.

Models are fetched live from ``GET /algo/api/v2/model/list?Encode=1`` with the
same COSY envelope the chat endpoint uses, so the plugin never depends on a
hard-coded list. Ported from CLIProxyAPI
``internal/auth/qoder/models.go``.

The ``app`` scene is what the chat endpoint serves: its request names the
``app`` session type. A ``chat`` model the app scene no longer lists follows
the last model the two scenes share, so a model picked before stays listed.

AstrBot knows a model by the name Qoder shows (``MiniMax-M4``); the catalogue
key behind it (``mmodel_latest``) is what a request has to name.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import httpx

from .constants import API_HOST, MODEL_LIST_PATH, NON_ROUTABLE_MODEL_KEYS
from .cosy import QoderUser, build_headers
from .errors import QoderError, raise_for_status

_MODELS_TIMEOUT = 10.0


@dataclass(frozen=True)
class ModelInfo:
    """One model of the listing."""

    key: str
    display_name: str

    @property
    def id(self) -> str:
        """The model id AstrBot sees: the name Qoder shows, e.g. ``MiniMax-M4``."""
        return self.display_name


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
        model = ModelInfo(
            key=str(entry.get("key") or ""),
            display_name=str(entry.get("display_name") or ""),
        )
        if entry.get("enable") and is_routable_model(model.key):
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
