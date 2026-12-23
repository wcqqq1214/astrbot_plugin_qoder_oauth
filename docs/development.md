# Development

## Project layout

`main.py` holds the AstrBot entry point, lifecycle hooks and command registration. The implementation lives in `src/`:

- `runtime.py`: shared configuration, compatibility validation and credential coordinator setup.
- `provider.py`: AstrBot provider adapter, retry handling, account routing and stream orchestration.
- `qoder/`: the framework-free protocol layer ported from CLIProxyAPI — `auth.py` (PAT exchange, PKCE device flow, token refresh), `cosy.py` (request signing), `codec.py` (body codec), `protocol.py` (chat body, SSE translation, tool calls), `models.py` (catalogue), `usage.py` (quota), `errors.py` (status-code errors) and `constants.py`.
- `qoder_client.py`: account-scoped operations on the protocol layer (sign-in, refresh, quota, catalogue, chat stream). Takes an `httpx.AsyncClient` or creates one; it imports AstrBot's logger, so its tests run with the integration suite.
- `credential_store.py`, `credential_seal.py`, `provider_registry.py`, `provider_routing.py`: credential coordination, Fernet sealing, account registry and migration, routing budgets and safe failures.
- `transport_pool.py`: per-account HTTP client reuse.
- `source_editor.py`, `model_editor.py`: the AstrBot source-write guard and the model account selector hook.
- `login.py`, `usage.py`, `messages.py`: PAT and device login sessions, quota queries and cooldown calculation, localized chat replies.
- `web_api.py`: authenticated WebUI endpoints under `/astrbot_plugin_qoder_oauth/`.

WebUI assets live under `views/providers/` (translations in `strings.js`, the Qoder mark inline in `index.html`, the sidebar icon in `icon.svg`). See [the routing & API guide](provider-routing-api.md) for endpoint and dispatch details.

AstrBot's own translations for the plugin (list metadata, page title and description, settings labels) live in `.astrbot-plugin/i18n/` for `zh-CN`, `en-US`, `ru-RU` and `ja-JP`. `tests/view_test.mjs` keeps them in step with `metadata.yaml`, `_conf_schema.json` and the page dictionary, so update all of them together.

## Local checks

The plugin's `uv` environment contains development dependencies only; AstrBot provides the runtime libraries (`httpx` and `cryptography`), so `requirements.txt` and `pyproject.toml` keep runtime dependencies empty.

```sh
uv sync
uv run ruff check .
uv run ruff format --check .
uv run python tests/run_unit_tests.py
uv run mypy
node tests/view_test.mjs
```

- `tests/run_unit_tests.py` runs without an AstrBot checkout: it blocks `astrbot` imports and discovers `tests/unit/`.
- `uv run mypy` checks the framework-free modules listed in `pyproject.toml` with `check_untyped_defs = true` and `follow_imports = "skip"`.
- `node tests/view_test.mjs` runs the Plugin View frontend regressions.

Run the integration suite with a local AstrBot checkout's virtualenv:

```sh
/path/to/AstrBot/.venv/bin/python tests/run_integration_tests.py
```

The integration runner creates its own working directory, so it never reads or writes an installed AstrBot's `data/` directory. It drives the provider, the login flows, routing and the quota command against a real `AstrBotConfig` with a mocked Qoder server, and also runs the account-layer regressions in `tests/qoder_client_test.py`. It also loads `metadata.yaml` through AstrBot's own plugin loader, so an AstrBot release that cannot load the plugin fails the suite. No test uses a real account or a real credential.

## AstrBot compatibility guard

Before registering metadata or WebUI routes, startup validates the `CONFIG_METADATA_2` provider fields and the async `ProviderConfigService.upsert_provider_source(service, source_id, config)` signature (`src/source_editor.py`).

- **On critical failure**: startup aborts, account operations return HTTP 503 `incompatible_astrbot`, and a fail-closed blocker replaces `upsert_provider_source` for that configuration instance. A later reload on a compatible AstrBot version restores the normal guard.
- **At runtime write boundaries**: if startup failed, queued registry mutations roll back in-memory changes, and credential persistence and token refreshes abort before modifying the source or dispatching.

## CI and releases

### Continuous integration

Pull requests and pushes to `main` run lint, the framework-free unit tests, mypy, the version reference check and the Plugin View tests, then the integration suite against the supported AstrBot release (`.github/workflows/test.yml`; keep that matrix entry in step with `astrbot_version` in `metadata.yaml`).

- A weekly schedule tests AstrBot `latest` (also runnable manually) to catch upstream changes the plugin relies on.
- Dependabot checks pinned GitHub Actions and `uv` dev dependencies weekly.

### Publishing a release

Pushing to `main` runs tests without publishing. To cut a release:

1. Bump the version in `metadata.yaml`, `pyproject.toml`, `main.py` and both README badges, then run `uv lock`.
2. Add a bilingual `## [vX.Y.Z]` section to `CHANGELOG.md` (Chinese first, then English).
3. Verify `uv run python .github/scripts/release_check.py versions`, the local checks and CI on the target commit.
4. Create and push the `vX.Y.Z` tag (local tags do not trigger releases).

The release workflow validates the tag and `CHANGELOG.md` entry, packages runtime files per `.gitattributes`, and publishes the GitHub release using that changelog section.
