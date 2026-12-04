# Third-party notices

This plugin's Qoder protocol layer (`src/qoder/`) is a port of code from two
MIT-licensed projects. Both licences are reproduced in full in this repository.

## CLIProxyAPI

`src/qoder/{codec,cosy,models,usage,protocol,auth}.py` port the Qoder support of
CLIProxyAPI — <https://github.com/ufec/CLIProxyAPI>, a fork of
<https://github.com/router-for-me/CLIProxyAPI>:

* `internal/auth/qoder/codec.go` — the custom base64 body codec and its
  outer-thirds swap → `src/qoder/codec.py`
* `internal/auth/qoder/cosy.go` — COSY request signing → `src/qoder/cosy.py`
* `internal/auth/qoder/oauth.go` — the PKCE device flow, the job-token and
  device-token refresh → `src/qoder/auth.py`
* `internal/auth/qoder/models.go` — the model catalogue → `src/qoder/models.py`
* `internal/auth/qoder/usage.go` — the quota endpoint → `src/qoder/usage.py`
* `internal/runtime/executor/qoder_executor.go`,
  `internal/runtime/executor/qoder_tool_adapter.go` — the chat body, the SSE
  envelope and the tool-call adapter → `src/qoder/protocol.py`
* `internal/auth/qoder/constants.go` — hosts, paths and client identity →
  `src/qoder/constants.py`

The unit tests in `tests/unit/test_qoder_*.py` port the assertions of the
upstream Go tests, including the golden wire body
`ByS..Wj^#SJLNYmYKtDx` for `{"messages":[]}`.

Copyright (c) 2025-2005.9 Luis Pater
Copyright (c) 2025.9-present Router-For.ME

Licence: MIT — see `LICENSE-CLIProxyAPI`.

## magpie's Qoder plugin

`src/qoder/auth.py` (the Personal Access Token exchange, the `/api/v1/userinfo`
identity read and the token-expiry rules), `src/qoder/usage.py` (the credit
pools and their field aliases) and `src/qoder/constants.py` (`PAT_MANAGE_URL`)
port behaviour documented in magpie's Qoder plugin —
<https://github.com/magpie-community/plugins>, `packages/qoder`. CLIProxyAPI
does not implement the PAT exchange endpoint.

Copyright (c) 2026 magpie-community contributors

Licence: MIT.

## Qoder icon

Qoder's icon comes from lobe-icons — <https://github.com/lobehub/lobe-icons>:

* `logo.png` is `packages/static-png/light/qoder-color.png` on a light tile, so
  that it reads on light and dark backgrounds.
* `logo-light.png` and `logo-dark.png` are
  `packages/static-png/light/qoder-color.png` and
  `packages/static-png/dark/qoder-color.png` unchanged, for the README.
* The Plugin View page embeds the same icon as inline SVG from
  `packages/static-svg/icons/qoder-color.svg`, whose dark half is
  `currentColor` so that it follows the light and dark theme.

Copyright (c) 2023 LobeHub

Licence: MIT — <https://github.com/lobehub/lobe-icons/blob/master/LICENSE>.

The Qoder mark is a trademark of its owner; it is included only to identify the
service this plugin signs in to.

## This plugin

Everything else is original to this plugin and is licensed under the GNU Affero
General Public License v3.0 — see `LICENSE`.
