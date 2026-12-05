<p align="center">
  <img src="logo.png" alt="Qoder Subscribe" width="200">
</p>

<h1 align="center">Qoder Subscription Sign-in</h1>

<p align="center">
  Chat in AstrBot with your Qoder (qoder.com) subscription account. No API key.
</p>

<p align="center">
  <a href="https://github.com/wcqqq1214/astrbot_plugin_qoder_oauth/releases/tag/v0.1.0"><img src="https://img.shields.io/badge/version-0.1.0-2ADB5C?style=flat-square" alt="Version 0.1.0"></a>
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

Uses the quota included with a Qoder international site (qoder.com) subscription rather than an API balance. Requires **AstrBot 4.30.3+**, Python 3.12+ and a Qoder subscription account. Only the international site is supported: Qoder CN, Qoder Teams, QwenWork and audio input are not; image input works.

> [!WARNING]
> This plugin spends subscription quota through the private endpoints of Qoder's own client rather than an official Qoder API, which may violate Qoder's Terms of Service and get your account restricted or banned. Use an account you can afford to lose; see the [risk notice](#risk-notice).

## Quick start

### Option 1: Personal Access Token (recommended)

1. Open the [Qoder integrations page](https://qoder.com/account/integrations) and create a Personal Access Token (it starts with `pt-`).
2. Open **Plugin Views → providers** on the plugin detail page, click **Add account → Personal access token**, paste the token and save.
3. Select **Qoder Subscribe** in AstrBot's model settings and add a model; see [Adding a model](#adding-a-model).

### Option 2: Browser device authorization (multi-account)

1. Open **Plugin Views → providers** on the plugin detail page and click **Add account → Browser authorization**.
2. Open the authorization link the page shows and confirm the sign-in in your browser.
3. Once the page reports success, add a model in AstrBot's model settings.

Administrators can also sign in from a **private chat** with `/qoder_login`; see [Commands](#commands).

> [!IMPORTANT]
> Both methods support several independent accounts. Signing in again with an account that is already stored updates that account instead of adding a duplicate. A token is a sensitive credential: enter it only in a private chat or in the dashboard, never in a group chat. After signing in, delete the token on the Qoder integrations page.

## Adding a model

1. Open **Qoder Subscribe** on AstrBot's **model providers** page.
2. Click **Fetch model list**. The plugin reads the models the account can use from Qoder and shows them under **Available models**; click a model to add it.
3. To pin a model to one account, choose it in the model's **bound account** field; leave it empty to follow the default account.

Model IDs are the names Qoder shows (for example `MiniMax-M4`); the plugin maps each one to Qoder's internal catalogue key.

- **The catalogue is per account**: each account reads its own catalogue. A model the account's catalogue does not have is refused with a prompt to fetch the model list again, never silently replaced with another model.
- **When the catalogue cannot be read**: the plugin uses its own shipped list (captured on 2026-12-05).
- **Routing tiers**: `Ultimate`, `Fast` and `Efficient` are entries Qoder routes by tier, not single models.
- **Context window**: the default window Qoder's own client uses (200K), raised to the smallest window that holds the request (400K / 1M) only when the request does not fit.
- **Sampling parameters**: `temperature` and `top_p` in `custom_extra_body` are sent to Qoder; `stop`, `top_k`, `seed` and the like are ignored by Qoder's gateway and are not sent.

> [!NOTE]
> Verified on 2026-12-05: Qoder's chat endpoint takes no PDF or file input (the content blocks are silently dropped) and returns no image output; images are the only supported input.

### Model capabilities

The table lists what Qoder's model catalogue declares (read on 2026-12-05); the plugin sends each request according to the model's own entry.

| Capability | Support |
| --- | --- |
| Image input | Every model; images are sent as `image_url` content blocks. |
| Tool calls | Every model, through Qoder's native tool calling. |
| Reasoning | Every model except `Fast` and `Efficient`, which offer no thinking efforts. |
| Context window | 200K by default, raised to 400K or 1M when a request does not fit; `Efficient` is fixed at 200K. |

## Accounts and quotas

Manage all accounts under **Plugin Views → providers**:

![Qoder account and quota management page](https://github.com/wcqqq1214/astrbot_plugin_qoder_oauth/blob/main/docs/images/providers.jpg?raw=true)

- **Check quotas**: Click an account row to expand its quota panel, refreshed every 30 seconds while the page is visible. The panel shows the credits the account's last request cost and what it would have cost without the discount.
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

Qoder's business error codes take precedence: `10605` means queued or temporarily busy, and quota codes mean exhausted credits, even when the HTTP status is `403`. Errors inside the stream receive the same handling. A fresh quota reading with available credits clears the cooldown after a top-up.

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

Qoder logins expire. The plugin first renews with the refresh token, then tries the saved Personal Access Token for a fresh login. When neither works, sign in again on the account page.

### Why does each account have a different device identifier?

At first sign-in the plugin generates a random UUID v4 device identifier for each account and keeps it fixed, matching how Qoder's desktop client identifies a machine. Signing in again with the same account keeps the original identifier.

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
