"""Endpoints, client identity and wire constants for Qoder (qoder.com).

Only the international site is implemented. Qoder CN, Qoder Teams and
QwenWork speak dialects of the same protocol on other hosts and are out of
scope.

Sources: CLIProxyAPI ``internal/auth/qoder/{constants,cosy,models,usage}.go``
and magpie ``packages/qoder/index.mjs`` (``SITES.qoder``).
"""

from __future__ import annotations

PROVIDER_KEY = "qoder"

# --- hosts -------------------------------------------------------------------

#: The site the device flow authorizes on and where PATs are managed.
WEB_HOST = "https://qoder.com"
#: Token endpoints: device-token poll, job-token exchange/refresh, userinfo.
OPENAPI_HOST = "https://openapi.qoder.sh"
#: Inference host: the model catalogue and the chat SSE endpoint.
API_HOST = "https://api3.qoder.sh"

#: Where a user mints a Personal Access Token.
PAT_MANAGE_URL = f"{WEB_HOST}/account/integrations"

# --- paths -------------------------------------------------------------------

DEVICE_SELECT_ACCOUNTS_PATH = "/device/selectAccounts"
DEVICE_TOKEN_POLL_PATH = "/api/v1/deviceToken/poll"
DEVICE_TOKEN_REFRESH_PATH = "/api/v1/deviceToken/refresh"
JOB_TOKEN_PATH = "/api/v1/me/jobToken"
JOB_TOKEN_REFRESH_PATH = "/api/v1/jobToken/refresh"
JOB_TOKEN_EXCHANGE_PATH = "/api/v1/jobToken/exchange"
USER_INFO_PATH = "/api/v1/userinfo"
ACCOUNT_USAGE_PATH = "/sash/api/v2/me/usage"

#: ``Encode=1`` selects the custom base64 body codec on the chat endpoint.
AGENT_CHAT_GENERATION_PATH = (
    "/algo/api/v2/service/pro/sse/agent_chat_generation"
    "?FetchKeys=llm_model_result&AgentId=agent_common&Encode=1"
)
#: ``Encode=1`` on the catalogue returns a plain JSON body.
MODEL_LIST_PATH = "/algo/api/v2/model/list?Encode=1"

# --- client identity ---------------------------------------------------------

#: Qoder's device-flow client id.
CLIENT_ID = "732aef47-9cf2-46a2-95fe-4cebb5d0d1fa"
#: The app scheme the desktop client hands the finished device page to.
REDIRECT_URI = "qoder-app://"

#: The COSY envelope version the chat and catalogue calls declare.
COSY_VERSION = "1.1.49"
#: ``10`` is the desktop app's client type, which sees the desktop catalogue.
CLIENT_TYPE = "10"
MACHINE_TYPE = "5"
MACHINE_OS = "x86_64_win32"
DATA_POLICY = "disagree"
LOGIN_VERSION = "v2"
BUSINESS_PRODUCT = "app"
BUSINESS_TYPE = "agent"
SCENE = "app"

AGENT_ID = "agent_common"
TASK_ID = "common"
SESSION_TYPE = "app"
BUSINESS_NAME = "AstrBot session"

#: The system prompt Qoder's own client sends with every chat turn.
SYSTEM_PROMPT = (
    "You are a Qoder agent. Use the instructions below and the tools available "
    "to you to assist the user."
)

#: Qoder's embedded 1024-bit RSA public key. It wraps the per-request AES key
#: that encrypts the caller's identity blob.
RSA_PUBLIC_KEY_PEM = """-----BEGIN PUBLIC KEY-----
MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQDA8iMH5c02LilrsERw9t6Pv5Nc
4k6Pz1EaDicBMpdpxKduSZu5OANqUq8er4GM95omAGIOPOh+Nx0spthYA2BqGz+l
6HRkPJ7S236FZz73In/KVuLnwI8JJ2CbuJap8kvheCCZpmAWpb/cPx/3Vr/J6I17
XcW+ML9FoCI6AOvOzwIDAQAB
-----END PUBLIC KEY-----"""

# --- token lifetimes ---------------------------------------------------------

#: A job token Qoder did not state an expiry for is treated as a day long.
DEFAULT_JOB_TOKEN_TTL_MS = 24 * 60 * 60 * 1000
#: Renew this long before the stated expiry.
REFRESH_LEAD_MS = 5 * 60 * 1000

# --- device flow -------------------------------------------------------------

DEVICE_POLL_INTERVAL_SECONDS = 2.0
DEVICE_POLL_TIMEOUT_SECONDS = 15 * 60.0

# --- PAT ---------------------------------------------------------------------

#: Every Qoder Personal Access Token starts with this prefix.
PAT_PREFIX = "pt-"

#: Model key used when a request names no model Qoder's catalogue knows.
DEFAULT_MODEL_KEY = "qfmodel"
#: Catalogue entries that are aggregates rather than routable models.
NON_ROUTABLE_MODEL_KEYS = frozenset({"", "auto", "default"})
#: Catalogue entries that route inside Qoder instead of naming one model.
ROUTING_TIER_KEYS = frozenset({"fast", "efficient", "ultimate", "performance", "lite"})
