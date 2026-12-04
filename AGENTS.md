# AGENTS.md

## Commit conventions

- Write all commit messages in **English**.
- Do **not** append a `Co-Authored-By` trailer or any other attribution line.
- Use conventional commit prefixes, e.g. `feat:`, `fix:`, `chore:`, `docs:`.
- Keep the subject line short; add a body only when it gives necessary context.

## Development notes

- Use English for all comments and logs.
- Write `CHANGELOG.md` in both Chinese and English, placing the Chinese section before the English section for each version.
- Use `httpx` or `aiohttp` for network requests (do not use `requests`).
- Persist data under the AstrBot `data` directory, not the plugin directory.
- For Python changes, run Ruff formatting on changed Python files and the relevant lint checks before committing. Documentation-only changes do not require Python formatting.
- Add third-party dependencies to `requirements.txt`.
- Never commit credentials. `/data/` is ignored; test fixtures use fake tokens only.

## Development environment

The plugin has its own uv-managed virtualenv (`.venv`, Python 3.12) that holds
**only the plugin's own dependencies**. AstrBot — and all of AstrBot's
framework dependencies — is *not* installed here; the plugin gets it from the
AstrBot process at runtime. This plugin adds no runtime dependencies of its
own (`httpx` and `cryptography` come from AstrBot).

- `uv sync` — install or refresh the plugin's dependencies.
- `uv run ruff check .` / `uv run ruff format .` — lint and format.
- `uv run python tests/run_unit_tests.py` — framework-free regressions.
- `uv run mypy` — type-check the framework-free modules listed in `pyproject.toml`.
- `node tests/view_test.mjs` — Plugin View frontend regressions.

Anything that needs to `import astrbot` (e.g. integration checks) must run
against the local AstrBot checkout's venv instead, so it uses the same
interpreter and astrbot code as the deployed AstrBot:

```
/path/to/AstrBot/.venv/bin/python tests/run_integration_tests.py
```

Keep the `requirements.txt` in sync with the `dependencies` list in
`pyproject.toml` (same constraints).

## Protocol references

The Qoder protocol layer in `src/qoder/` is ported from CLIProxyAPI
(`ufec/CLIProxyAPI`, MIT): `internal/auth/qoder/{oauth,cosy,codec,models,usage}.go`,
`internal/runtime/executor/qoder_{executor,tool_adapter}.go` and `sdk/auth/qoder.go`.
Only the international site is implemented. See `NOTICE.md` for attribution and
`src/qoder/constants.py` for the endpoints.
