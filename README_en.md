<p align="center">
  <img src="logo.png" alt="Qoder Subscribe" width="200">
</p>

<h1 align="center">Qoder Subscription Sign-in</h1>

<p align="center">
  Chat in AstrBot with your Qoder (qoder.com) subscription account. No API key.
</p>

<p align="center">
  <a href="https://github.com/wcqqq1214/astrbot_plugin_qoder_oauth/releases/tag/v0.1.1"><img src="https://img.shields.io/badge/version-0.1.1-2ADB5C?style=flat-square" alt="Version 0.1.1"></a>
  <a href="https://github.com/wcqqq1214/astrbot_plugin_qoder_oauth/actions/workflows/test.yml"><img src="https://img.shields.io/github/actions/workflow/status/wcqqq1214/astrbot_plugin_qoder_oauth/test.yml?branch=main&style=flat-square&logo=githubactions&logoColor=white&label=tests" alt="Tests"></a>
  <a href="https://github.com/AstrBotDevs/AstrBot"><img src="https://img.shields.io/badge/AstrBot-%E2%89%A54.30.3-0EA5E9?style=flat-square" alt="AstrBot ≥ 4.30.3"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-%E2%89%A53.12-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python ≥ 3.12"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-64748B?style=flat-square" alt="License: AGPL-3.0"></a>
</p>

<p align="center">
  <img src="https://count.getloli.com/get/@astrbot_plugin_qoder_oauth?theme=moebooru" alt="Repository visitor counter">
</p>

<p align="center">
  <a href="README.md">简体中文</a> · <strong>English</strong>
</p>

<p align="center">
  <a href="#quick-start">Quick Start</a> ·
  <a href="#adding-a-model">Adding a Model</a> ·
  <a href="#accounts-and-quotas">Accounts & Quotas</a> ·
  <a href="#error-messages">Error Messages</a> ·
  <a href="#commands">Commands</a> ·
  <a href="#plugin-settings">Plugin Settings</a> ·
  <a href="#faq">FAQ</a> ·
  <a href="#risk-notice">Risk Notice</a>
</p>

---

Chat in AstrBot using the quota included in a Qoder (qoder.com) subscription, without paying for API credits. Requires **AstrBot 4.30.3+** and Python 3.12+. Only personal accounts on the international site are supported (Qoder CN, Qoder Teams, and QwenWork are not); image input works, while audio, PDFs, and other file inputs are not supported.

> [!WARNING]
> This plugin uses Qoder's private client endpoints rather than an official public API. Doing so may violate Qoder's Terms of Service and lead to account restrictions or bans. Use an account you can afford to lose; see the [risk notice](#risk-notice).

## Quick start

### Option 1: Personal Access Token (recommended)

1. Open the [Qoder integrations page](https://qoder.com/account/integrations) and create a Personal Access Token (starts with `pt-`).
2. Open **Plugin Views → providers** on the plugin detail page, click **Add account → Personal access token**, paste the token, and save.
3. Select **Qoder Subscribe** in AstrBot's model settings and add a model; see [Adding a model](#adding-a-model).

### Option 2: Browser device authorization (multi-account)

1. Open **Plugin Views → providers** on the plugin detail page and click **Add account → Browser authorization**.
2. Open the authorization link the page shows and confirm the sign-in in your browser.
3. Once the page reports success, add a model in AstrBot's model settings.

Administrators can also sign in from a **private chat** with `/qoder_login`; see [Commands](#commands).

> [!IMPORTANT]
> Both methods support multiple independent accounts; signing in again with an existing account updates it instead of creating a duplicate. Treat tokens as sensitive credentials—only enter them in a private chat or the dashboard, never in a group chat. Once signed in, delete the token on Qoder's integrations page.

## Adding a model

1. Open **Qoder Subscribe** on AstrBot's **model providers** page.
2. Click **Fetch model list**. The plugin reads the models the account can use from Qoder and shows them under **Available models**; click a model to add it.
3. To pin a model to one account, choose it in the model's **bound account** field; leave it empty to follow the default account.

Use the model name shown in Qoder as the model ID (e.g., `MiniMax-M4`); the plugin maps it to Qoder's internal catalogue key.

- **Per-account catalogue**: each account fetches its own available models. If a model is missing from that catalogue, the request fails and asks you to refresh the list instead of silently falling back to another model.
- **Fallback list**: if the catalogue endpoint fails, the plugin falls back to a bundled model list (captured 2026-12-05).
- **Routing tiers**: `Ultimate`, `Fast`, and `Efficient` are Qoder's tier-routed presets rather than individual models.
- **Context window**: defaults to 200K (matching Qoder's client) and steps up to the smallest window that fits the request (400K or 1M) only when needed.
- **Sampling parameters**: only `temperature` and `top_p` from `custom_extra_body` are forwarded to Qoder; unsupported parameters like `stop`, `top_k`, and `seed` are omitted.

> [!NOTE]
> Tested on 2026-12-05: Qoder's chat endpoint does not support PDF or file inputs (those blocks are silently dropped) and does not return generated images; only image inputs are supported.

### Model capabilities

Capabilities declared by Qoder's model catalogue (as of 2026-12-05); requests follow each model's entry:

| Capability | Support |
| --- | --- |
| Image input | All models, sent as `image_url` content blocks. |
| Tool calls | All models, via Qoder's native tool calling. |
| Reasoning | All models except `Fast` and `Efficient`, which have no thinking-effort levels. |
| Context window | 200K by default, scaling to 400K or 1M when a request exceeds it; `Efficient` is fixed at 200K. |

## Accounts and quotas

Manage all accounts under **Plugin Views → providers**:

![Qoder account and quota management page](https://github.com/wcqqq1214/astrbot_plugin_qoder_oauth/blob/main/docs/images/providers.jpg?raw=true)

- **Check quotas**: Click an account row to expand its quota panel, refreshed every 30 seconds while the page is visible. It shows the credits spent on the last request alongside the pre-discount cost.
- **Edit or disable**: Click the gear icon to rename an account, change routing, sign in again or remove it. Use the toggle on the right to enable or disable an account.
- **Default account & model bindings**: With multiple accounts, use the gear menu to **Set as default**. A single model is pinned to an account in the model's **bound account** field.
- **Automatic fallback**: Switch routing to **Automatic fallback** to try other enabled accounts in list order when the current account hits a quota limit, login expiry, or transient network error. Once a reply starts streaming, it will not switch mid-turn.

Quota can also be queried with the `/qoder_usage` command; see [Commands](#commands).

## Error messages

| Situation | Message | What the plugin does |
| --- | --- | --- |
| `401` login expired | Sign in again | Tries one refresh; asks for a new sign-in when refresh is refused. |
| `403` plan or account unsupported | This model may not be included in the account's plan | No retry and no account switch. |
| `429` quota window used up | The quota window is used up; wait for it to reset or switch accounts | Marks the account as cooling and stops calling it; automatic fallback tries the next account. |
| Model not in the catalogue | Qoder's catalogue has no such model; fetch the model list again | Sends no request and does not switch accounts. |

Qoder's business error codes take precedence over HTTP status codes: `10605` indicates queuing or temporary load, and quota codes indicate exhausted credits even when returned with HTTP `403`. In-stream errors are handled the same way. After a top-up, any quota check showing available credits clears the cooldown.

## Commands

`/qoder_login` requires administrator permissions.

| Command | Description |
| --- | --- |
| `/qoder_login pat <token>` | Sign in with a Personal Access Token in an admin private chat. |
| `/qoder_login device` | Start a browser device authorization in an admin private chat. |
| `/qoder_login cancel` | Cancel a pending login in the current private chat. |
| `/qoder_usage` | Show remaining quota for the account bound to the current model. |

## Plugin settings

| Setting | Default | Description |
| --- | --- | --- |
| `chat_language` | `auto` | Language for command replies and error messages (`auto`, `zh-CN`, `en-US`, `ru-RU`, `ja-JP`). |

## FAQ

### Need a proxy?

Set `proxy` on the **Qoder Subscribe** source. Sign-in, quota queries and chat all use it.

### Running AstrBot in Docker or on a remote server?

Neither sign-in method needs the Qoder client on the server. Device authorization happens in your browser; the server only needs to reach `qoder.com`, `openapi.qoder.sh` and `api3.qoder.sh`.

### The plugin says I need to sign in again?

Qoder sessions expire over time. The plugin tries the refresh token first, then falls back to the saved Personal Access Token. If both fail, sign in again from the accounts page.

### Why does each account have a different device identifier?

On first sign-in, the plugin generates a random UUID v4 device ID per account and persists it, matching how Qoder's desktop client identifies machines. Re-authenticating the same account reuses its existing ID.

## Risk notice

- **Terms of Service**: Qoder's terms may restrict access to the service through anything other than its own clients. This plugin uses the private endpoints of those clients, so **using it may violate those terms** and may get your account restricted, banned or its quota removed. Assess this yourself; the plugin's author accepts no responsibility.
- **Intended use**: personal, self-hosted use with your own account. Do not use it commercially, share accounts, or bypass regional restrictions.
- **Stability**: these endpoints are not a public API and can change at any time. If Qoder changes its signing, tokens or endpoints, the plugin may need an update to keep working.

## Security and disclaimer

- **Credentials & backups**: Account credentials are encrypted in `data/cmd_config.json` with the key at `data/plugin_data/astrbot_plugin_qoder_oauth/credential.key` (or `QODER_OAUTH_CREDENTIAL_KEY_FILE`). Keep the key file when backing up or migrating.
- **Dashboard access**: Use HTTPS, a VPN, or an SSH tunnel when exposing the AstrBot Dashboard over a public network.
- **Data flow**: Chat content is sent to Qoder's servers. Do not send sensitive information.

## Development and license

See the [development guide](https://github.com/wcqqq1214/astrbot_plugin_qoder_oauth/blob/main/docs/development.md) for testing and release workflows, and the [API guide](https://github.com/wcqqq1214/astrbot_plugin_qoder_oauth/blob/main/docs/provider-routing-api.md) for account storage, routing rules and WebUI endpoints.

The protocol layer is ported from [CLIProxyAPI](https://github.com/ufec/CLIProxyAPI) (a fork of [router-for-me/CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI), MIT), and parts of this plugin were informed by [magpie's Qoder plugin](https://github.com/magpie-community/plugins); see [NOTICE.md](NOTICE.md).

Licensed under [AGPL-3.0](LICENSE).
