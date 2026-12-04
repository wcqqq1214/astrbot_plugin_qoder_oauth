"""Qoder protocol layer.

The Qoder protocol (COSY request signing, the custom base64 body codec, the
``agent_chat_generation`` SSE chat API and its tool-call frames) is ported from
CLIProxyAPI <https://github.com/ufec/CLIProxyAPI> (MIT). See
``LICENSE-CLIProxyAPI`` in the repository root for the upstream licence text.

The Personal Access Token exchange (``/api/v1/jobToken/exchange``), the
``/api/v1/userinfo`` identity read and the token-expiry rules are ported from
magpie's Qoder plugin
<https://github.com/magpie-community/plugins> (``packages/qoder``, MIT), which
documents the endpoint CLIProxyAPI does not implement.
"""

from __future__ import annotations

from .constants import (
    API_HOST,
    CLIENT_ID,
    OPENAPI_HOST,
    PROVIDER_KEY,
    WEB_HOST,
)

__all__ = [
    "API_HOST",
    "CLIENT_ID",
    "OPENAPI_HOST",
    "PROVIDER_KEY",
    "WEB_HOST",
]
