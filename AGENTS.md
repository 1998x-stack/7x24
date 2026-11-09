# Repository Guidelines

## Project Structure & Module Organization

News24 is a Python 3.11+ Sina news research workbench. Supported code lives in `src/news24/`: `domain/` defines contracts, `application/` orchestrates use cases, `infrastructure/` implements Sina, SQLite, and model adapters, and `interfaces/` provides CLI and web entrypoints. Web assets live in `interfaces/web/`; SQL migrations live in `infrastructure/sqlite/migrations/`.

Add implementation to canonical modules, not compatibility facades such as `core/` or `storage/`. Keep domain code independent of infrastructure and interfaces. `legacy/` is frozen for regression comparisons. See `docs/architecture/overview.md` for dependency rules, `docs/adr/` for decisions, and `examples/sina/` for sample data.

## Build, Test, and Development Commands

- Create and activate a virtual environment: `python3 -m venv .venv` and `source .venv/bin/activate`.
- `make install`: install the package and development dependencies.
- `make lint typecheck test smoke`: run Ruff, mypy, offline tests, and CLI/database smoke checks.
- `news24 db migrate` then `news24 web serve --port 8765`: initialize storage and run the local workbench.
- `make build`: build a wheel in `dist/`; `make wheelcheck` also verifies packaged resources.
- For browser checks, install `python -m pip install -e '.[dev,browser]'`, run `python -m playwright install chromium`, then `make browser`.

## Coding Style & Naming Conventions

Use four-space indentation, type annotations, `snake_case` functions/modules, and `PascalCase` classes. Ruff targets Python 3.11 with a 100-character line setting and checks import ordering; mypy checks `src/news24/`. Use canonical import paths and preserve compatibility forwarders.

## Testing Guidelines

Use pytest and pytest-asyncio; name files `test_*.py` and functions `test_*`. Place tests under `tests/unit`, `contract`, `integration`, or `architecture` according to scope; reusable payloads belong in `tests/fixtures/`. Browser scenarios use Playwright in `tests/e2e/`. Add behavioral regression tests; no numeric coverage threshold is configured. Offline success does not establish live API compatibility.

## Commit & Pull Request Guidelines

Follow history's scoped Conventional Commit style, such as `fix(v1.1): preserve CLI compatibility`. Keep PRs focused and follow `.github/PULL_REQUEST_TEMPLATE.md`: describe behavior and module ownership, verification, rollback risks, provenance limitations, and related issues/ADRs. Run browser checks for web/API changes. Add an ADR for cross-module contract or deployment changes.

## Data & Configuration Safety

Never commit credentials, local databases, or user data. Consult `.env.example` for configuration. Released migrations are immutable: add the next numbered SQL file, update `SCHEMA_VERSION`, and include an upgrade test.
