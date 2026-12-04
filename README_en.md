<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="logo-dark.png">
    <img src="logo-light.png" alt="Qoder Subscribe" width="200">
  </picture>
</p>

<h1 align="center">Qoder Subscribe</h1>

<p align="center">
  Chat in AstrBot with your Qoder (qoder.com) subscription account. No API key.
</p>

<p align="center">
  <a href="https://github.com/wcqqq1214/astrbot_plugin_qoder_oauth/releases/tag/v0.1.0"><img src="https://img.shields.io/badge/version-0.1.0-2563EB?style=flat-square" alt="Version 0.1.0"></a>
  <a href="https://github.com/AstrBotDevs/AstrBot"><img src="https://img.shields.io/badge/AstrBot-%E2%89%A54.27.1-0EA5E9?style=flat-square" alt="AstrBot ≥ 4.27.1"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-%E2%89%A53.12-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python ≥ 3.12"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-64748B?style=flat-square" alt="License: AGPL-3.0"></a>
</p>

<p align="center">
  <a href="README.md">简体中文</a> · <strong>English</strong>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#adding-a-model">Adding a model</a> ·
  <a href="#accounts-and-quota">Accounts and quota</a> ·
  <a href="#error-messages">Error messages</a> ·
  <a href="#faq">FAQ</a> ·
  <a href="#risk-notice">Risk notice</a>
</p>

---

Use the quota included in a Qoder international-site (qoder.com) subscription instead of an API balance. Requires **AstrBot 4.27.1+**, Python 3.12+ and a Qoder subscription account.

> [!WARNING]
> This plugin uses the private endpoints of Qoder's own client to spend subscription quota. It is not an official Qoder API. Doing so may violate Qoder's Terms of Service and may get your account restricted or banned. Read the [risk notice](#risk-notice) and decide for yourself.

## Features

- **Two ways to sign in**: Personal Access Token exchange and browser device authorization (PKCE).
- **Multiple accounts**: separate storage, switching, a default account, per-model binding and automatic fallback.
- **Automatic renewal**: expired logins are refreshed; when refresh is refused, the plugin asks you to sign in again.
- **Chat**: a server-side model list, streaming replies and tool calls.
- **Quota**: a quota command and an account management page under Plugin Views.

Scope: the international site (qoder.com) only. Qoder CN, Qoder Teams and QwenWork are not supported. Text chat only; image and audio input are not supported.

## Quick start

### Option 1: Personal Access Token (shortest path)

1. Open the [Qoder integrations page](https://qoder.com/account/integrations) and create a Personal Access Token (it starts with `pt-`).
2. Open the plugin page **Plugin Views → providers**, click **Add account → Personal access token**, paste the token and save.
3. Add a model in the AstrBot model configuration by choosing **Qoder Subscribe**; see [Adding a model](#adding-a-model).

### Option 2: Browser device authorization

1. Open the plugin page **Plugin Views → providers** and click **Add account → Browser authorization**.
2. Open the authorization link the page shows and confirm the sign-in in your browser.
3. Once the page reports success, add a model in the AstrBot model configuration.

Both methods support several accounts. Signing in again with an account that is already stored updates that account instead of adding a duplicate.

Administrators can also sign in from a **private chat**:

| Command | Purpose |
| --- | --- |
| `/qoder_login pat <token>` | Sign in with a Personal Access Token. |
| `/qoder_login device` | Start a browser device authorization. |
| `/qoder_login cancel` | Cancel the login this chat is still waiting for. |

> [!IMPORTANT]
> A token is a sensitive credential. Enter it only in a private chat or in the dashboard, never in a group chat. After signing in, delete the token on the Qoder integrations page.

## Adding a model

1. Add a model in AstrBot's **model** configuration and choose **Qoder Subscribe** as its provider source.
2. Name the model `qoder/<catalog key>`, for example `qoder/qfmodel`. The plugin reads the models the account can use from Qoder and lists those IDs in the model selector.
3. To pin a model to one account, choose it in the model's **bound account** field; leave it empty to follow the default account.

The plugin owns the `qoder/` prefix, which keeps the source recognisable. When the catalogue cannot be read, the plugin falls back to `qoder/qfmodel`.

## Accounts and quota

All accounts are managed on the **Plugin Views → providers** page:

- **Quota**: click an account row to expand its quota panel, refreshed every 30 seconds while the page is visible.
- **Edit and disable**: the gear on the right renames an account, switches its routing, signs in again or removes it; the switch enables or disables the account.
- **Default account and model binding**: with several accounts you can **set the default account** in the gear menu, and pin a single model to an account under **Model account bindings** or in the model's **bound account** field.
- **Model list**: the **Qoder models** section at the bottom lists the models an account can use; copy a model ID and add it in the AstrBot model configuration.
- **Automatic fallback**: with an account set to **Automatic fallback**, a used-up quota, an expired login or a temporary network failure makes the plugin try the other enabled accounts in order. Once output has started, the request is not switched mid-turn.

Quota can also be queried from chat:

| Command | Purpose |
| --- | --- |
| `/qoder_usage` | Show the remaining quota of the account bound to the current model. |

## Error messages

| Situation | Message | What the plugin does |
| --- | --- | --- |
| `401` login expired | Sign in again | Tries one refresh; asks for a new sign-in when refresh is refused. |
| `403` plan or account unsupported | This model may not be included in the account's plan | No retry and no account switch. |
| `429` quota window used up | The quota window is used up; wait for it to reset or switch accounts | Marks the account as cooling and stops calling it; automatic fallback tries the next account. |

## Plugin settings

| Setting | Default | Purpose |
| --- | --- | --- |
| `chat_language` | `auto` | Language of command replies and error messages (`auto`, `zh-CN`, `en-US`, `ru-RU`, `ja-JP`). |

## FAQ

### Do I need a proxy?

Fill in `proxy` on the **Qoder Subscribe** source. Sign-in, quota queries and chat all use it.

### Does AstrBot run in Docker or on a remote server?

Neither sign-in method needs the Qoder client on the server. Device authorization happens in your browser; the server only needs to reach `qoder.com`, `openapi.qoder.sh` and `api3.qoder.sh`.

### The plugin says I need to sign in again?

Qoder logins expire. The plugin first renews with the refresh token, then tries the saved Personal Access Token for a fresh login. When neither works, sign in again on the account page.

### Why does each account have a different device identifier?

At first sign-in the plugin generates a random UUID v4 device identifier for each account and keeps it fixed, matching how Qoder's desktop client identifies a machine. Signing in again with the same account keeps the original identifier.

## Risk notice

- **Terms of Service**: Qoder's terms may restrict access to the service through anything other than its own clients. This plugin uses the private endpoints of those clients, so **using it may violate those terms** and may get your account restricted, banned or its quota removed. Assess this yourself; the plugin's author accepts no responsibility.
- **Intended use**: personal, self-hosted use with your own account. Do not use it commercially, share accounts, or bypass regional restrictions.
- **Stability**: these endpoints are not a public API and can change at any time. If Qoder changes its signing, tokens or endpoints, the plugin may need an update to keep working.

## Security and notes

- **Credentials and backups**: account credentials are stored encrypted in `data/cmd_config.json`; the key lives in `data/plugin_data/astrbot_plugin_qoder_oauth/credential.key` (override with `QODER_OAUTH_CREDENTIAL_KEY_FILE`). Keep the key file when you back up or migrate.
- **Dashboard access**: use HTTPS, a VPN or an SSH tunnel when your AstrBot dashboard is reachable from the internet.
- **Data flow**: chat content is sent to Qoder's servers. Do not send sensitive information.

## Development and licence

See the [development notes](docs/development.md) for tests and releases, and the [API notes](docs/provider-routing-api.md) for account storage, routing rules and the WebUI endpoints.

The protocol layer is ported from [CLIProxyAPI](https://github.com/ufec/CLIProxyAPI) (MIT); see [NOTICE.md](NOTICE.md). This plugin is released under AGPL-3.0.
