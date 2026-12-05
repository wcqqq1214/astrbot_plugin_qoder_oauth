"""Upstream failures, classified by Qoder's code before the HTTP status.

The plugin tells three upstream refusals apart, because the user's next step
differs:

* **401** — the credential is no longer accepted: sign in again.
* **403** — the credential is fine but the account or plan may not use this
  model or endpoint.
* **429** — the subscription's quota window is used up: wait for it to reset.

Every exception carries a ``message_key`` for the plugin's i18n table and a
plain English ``default_message`` for logs and untranslated surfaces.
"""

from __future__ import annotations

import json
from typing import Any

#: i18n keys, resolved by the plugin's message table.
REAUTH_KEY = "error.reauth_required"
PLAN_KEY = "error.plan_unsupported"
QUOTA_KEY = "error.quota_exhausted"
UPSTREAM_KEY = "error.upstream"
UNKNOWN_MODEL_KEY = "error.model_unknown"

_LOGIN_EXPIRED_CODE = "105"
_LOGIN_EXPIRED_MESSAGE = "login expired"
_QUEUED_CODE = "10605"
_QUOTA_CODES = frozenset(
    {"110", "112", "113", "114", "115", "116", "117", "118", "119", "122"}
)


class QoderError(Exception):
    """Base class for every failure of the Qoder protocol layer."""

    message_key = UPSTREAM_KEY
    default_message = "Qoder request failed."

    def __init__(self, detail: str = "") -> None:
        self.detail = detail.strip()
        super().__init__(self.user_message())

    def user_message(self) -> str:
        return f"{self.default_message} {self.detail}".strip()


class UnknownModelError(QoderError):
    """The request named a model no catalogue the plugin can read has."""

    message_key = UNKNOWN_MODEL_KEY
    default_message = "Qoder's catalogue has no such model:"

    def __init__(self, model: str) -> None:
        self.model = model
        super().__init__(model)


class QoderHTTPError(QoderError):
    """An upstream response the plugin cannot use."""

    status_code = 0

    def __init__(self, status_code: int, detail: str = "") -> None:
        self.status_code = status_code
        super().__init__(detail)


class QoderAuthError(QoderHTTPError):
    """401, or a body that says the login expired: sign in again."""

    message_key = REAUTH_KEY
    default_message = "Qoder rejected the credential. Sign in again."


class QoderPlanError(QoderHTTPError):
    """403: the account or plan may not use this model or endpoint."""

    message_key = PLAN_KEY
    default_message = (
        "Qoder refused the request: this model or endpoint may not be "
        "included in the account's plan."
    )


class QoderQuotaError(QoderHTTPError):
    """429: the subscription's quota window is used up."""

    message_key = QUOTA_KEY
    default_message = (
        "Qoder's quota window for this account is used up. Wait for it to "
        "reset, or switch to another account."
    )


def is_login_expired(payload: Any) -> bool:
    """Whether an upstream body says the login expired.

    Qoder answers an expired credential with ``{"code":"105"}`` or a
    ``"Login expired"`` message, sometimes with HTTP 200 or 403 rather than
    401, so the body is checked as well as the status.
    """
    if isinstance(payload, (bytes, bytearray, str)):
        try:
            payload = json.loads(payload)
        except (ValueError, UnicodeDecodeError):
            return False
    if not isinstance(payload, dict):
        return False
    code = str(payload.get("code") or "").strip()
    message = str(payload.get("message") or "").strip().lower()
    return code == _LOGIN_EXPIRED_CODE or message == _LOGIN_EXPIRED_MESSAGE


def error_for_status(status_code: int, body: Any = None) -> QoderHTTPError:
    """Qoder's business code takes precedence over its HTTP/SSE status."""
    if isinstance(body, (bytes, bytearray, str)):
        try:
            body = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            pass
    detail = _detail_of(body)
    code = str(body.get("code") or "") if isinstance(body, dict) else ""
    if is_login_expired(body):
        return QoderAuthError(status_code, detail)
    if code == _QUEUED_CODE:
        return QoderHTTPError(503, detail)
    if code in _QUOTA_CODES:
        return QoderQuotaError(429, detail)
    if status_code == 401:
        return QoderAuthError(status_code, detail)
    if status_code == 403:
        return QoderPlanError(status_code, detail)
    if status_code == 429:
        return QoderQuotaError(status_code, detail)
    return QoderHTTPError(status_code, detail)


def raise_for_status(status_code: int, body: Any = None) -> None:
    """Raise the exception an upstream status deserves, if it is an error."""
    if 200 <= status_code < 300:
        return
    raise error_for_status(status_code, body)


def _detail_of(body: Any) -> str:
    """A short, log-safe rendering of an upstream error body."""
    if body is None:
        return ""
    if isinstance(body, (bytes, bytearray)):
        body = body.decode("utf-8", "replace")
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except ValueError:
            return body.strip()[:300]
    if isinstance(body, dict):
        for field in ("message", "localizedMessage", "msgInfo", "errorMessage"):
            value = body.get(field)
            if isinstance(value, str) and value.strip():
                return value.strip()[:300]
        return ""
    return str(body)[:300]
