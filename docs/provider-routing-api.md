# Provider controls and routing API

Reference for the single-source configuration layout, the WebUI endpoints, account selection and automatic fallback routing in `astrbot_plugin_qoder_oauth`.

All endpoints are mounted under `/astrbot_plugin_qoder_oauth/` through AstrBot's authenticated, same-origin dashboard bridge. API-key sessions are rejected. The endpoints never accept or return job tokens, refresh tokens, device tokens or Personal Access Tokens, and every response sets `Cache-Control: no-store`.

| Endpoint | Purpose |
| --- | --- |
| `POST providers/list` | List accounts (`providers`) and routing bindings (`routing`). |
| `POST providers/update` | Rename an account, toggle `enabled`, or switch `routing_mode` (`fixed` / `auto`). |
| `POST providers/delete` | Delete an account that is neither the default nor bound to a model. |
| `POST routing/update` | Set the default account (`account_id`) or pin/unpin a model's account (`model_id`). |
| `POST account/status` | Return the sanitized status of one account (`source_id`). |
| `POST account/usage` | Return the quota pools of one account. |
| `POST pat/login` | Sign in with a Personal Access Token (`personal_token`, optional `name`, `source_id`). |
| `POST device/start` | Start a browser device login (`name`, `source_id`); returns `session_id` and `authorize_url`. |
| `POST device/poll` | Poll an owned device login (`session_id`); returns `starting`, `pending`, `saving`, `success`, `error` or `timeout`. |
| `POST device/cancel` | Cancel a pending device login (`session_id`). |

Errors are returned as `{"status": "error", "message": "<code>"}`. Codes are stable identifiers the Plugin View translates.

- Credential store: `invalid_request`, `invalid_name`, `invalid_credentials`, `not_logged_in`, `reauth_required`, `refresh_failed`, `cooling`, `provider_not_found`, `provider_exists`, `provider_disabled`, `model_not_found`, `migration_pending`, `account_in_use`, `account_has_models`, `save_failed`, `configuration_unavailable`.
- Login: `pat_refused`, `identity_unavailable`, `network_error`, `login_failed`, `login_expired`, `login_starting`, `login_saving`, `login_in_use`, `login_sessions_full`, `login_sessions_full_user`.
- Quota: `usage_failed`.
- Compatibility: `incompatible_astrbot` (HTTP 503).

## Single AstrBot source and account selection

### Storage and sealing

AstrBot stores a single provider source whose ID and type are both `Qoder Subscribe`, marked with `oauth_gateway: true`. Account state lives inside that source in `data/cmd_config.json`:

- `oauth_accounts`: independent account records.
- `oauth_routing`: `default_account_id` and a `models` map (`model_id -> account_id`).
- The gateway `key` stays empty; credentials resolve from the chosen account immediately before dispatch.

Each account record keeps the job token, job refresh token and expiry, the Personal Access Token when the account signed in with one, the device token pair when it signed in through the device flow, the account identity (`uid`, `email`, `name`), a machine identifier, an optional cooldown and the credential mode (`pat` or `device`). The machine identifier is a random UUID v4 generated at first sign-in and kept for the life of the account.

Each account's `key` is sealed at rest as an `enc:v1:` Fernet token using `credential.key` in the plugin data directory (or `QODER_OAUTH_CREDENTIAL_KEY_FILE`). Plaintext records are sealed once at startup.

Subscription models persist `oauth_account_id` (`""` follows the default account; an account ID pins the model). AstrBot's model editor exposes it through the Qoder-specific `qoder_oauth_account_id` field, translated on save so it does not collide with the OpenAI OAuth plugin's selector. When present, the stored `oauth_account_id` overrides `oauth_routing.models`; the routing API reads both and keeps `oauth_account_id` synchronized on writes.

### Migration and source guard

On first consolidation, legacy `Qoder Subscribe` sources merge into the gateway: model IDs stay intact, `provider_source_id` rewrites to `Qoder Subscribe`, former account IDs become preferences, and inherited `timeout` / `custom_extra_body` values are copied onto models unless already overridden. Migration is idempotent and rolls back on save failure.

The plugin guards `ProviderConfigService.upsert_provider_source` for `Qoder Subscribe`:

- Preserves `oauth_gateway`, `oauth_accounts`, `oauth_routing` and the empty `key` across full-snapshot dashboard saves while accepting editable fields such as `proxy`, serialized against account edits and in-flight token refreshes.
- Rejects renaming `Qoder Subscribe`, changing its adapter type, saving stale pre-migration tabs, or adding extra subscription sources.
- Replaces cleanly without stacking on reload and unhooks on unload; other sources pass through untouched.

Plugin initialization or reload also reloads existing subscription model instances through AstrBot's provider manager so stale credential readers do not survive migration.

### Token renewal

A job token signs chat and catalogue requests. Before each request the coordinator renews it when it is within five minutes of expiry:

1. the job refresh token (`POST /api/v1/jobToken/refresh`);
2. the saved Personal Access Token (`POST /api/v1/jobToken/exchange`) when Qoder refuses the refresh token;
3. otherwise the account needs a new sign-in (`reauth_required`).

The quota endpoint prefers a live device token and falls back to the job token. A device token is rotated with `POST /api/v1/deviceToken/refresh`.

### Routing

- **fixed** (default): the account bound to the model is the only candidate.
- **auto**: the bound account is tried first, then the other enabled accounts in list order.

An automatic request has a 120-second budget for finding an account that accepts it. Once a stream opens, the model may think longer than that. An account that fails after output has started ends the request instead of switching. Each candidate gets at most `SOURCE_ATTEMPTS` attempts within AstrBot's `request_max_retries` budget. Qoder's business codes take precedence over HTTP and SSE status codes: `10605` is a temporary failure and quota codes enter cooldown. Any other `403` is treated as a plan refusal and is never retried or routed around. Metadata-only stream chunks do not disable retries. A fresh quota reading that reports available credits clears an existing cooldown.

| Failure | Reason reported | Account state |
| --- | --- | --- |
| `429` from chat | `cooling` | Cooldown persisted; refined from the quota reset time when known. |
| `401` after one forced refresh | `reauth_required` | Marked as needing a new sign-in. |
| `403` | — | Request fails with the plan message. |
| Network or 5xx before output | `temporary` | Retried with backoff, then the next account. |
| An account already attempted in this request | `duplicate_account` | Skipped. |
