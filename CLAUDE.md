# Project Rules - fintech-distributed-platform

## Stack & Standards
- Python 3.12 managed with `uv`.
- FastAPI with async SQLAlchemy 2.0, Pydantic v2, and Alembic for PostgreSQL migrations.
- Celery + Redis for async background workers; MongoDB (Motor/PyMongo) for audit logs.
- Strict type hints across all modules.

## Running Tests
Run from `services/ledger-service/` (shortcuts defined in its `Makefile`, details in its `README.md`):
- `uv run pytest`: unit tests only; integration tests are skipped when `TEST_DATABASE_URL` is not set.
- `make test-unit`: unit tests only (`tests/unit`).
- `make test-all`: full suite (unit + integration) with `TEST_DATABASE_URL` pointing to the disposable `ledger_test` database on `127.0.0.1:5433`. Requires Postgres up (`docker compose up -d ledger-db`), which creates `ledger_test` when its volume is initialized; `tests/integration/conftest.py` migrates it (`alembic upgrade head`) before the first integration test.
- Integration tests insert rows: never point `TEST_DATABASE_URL` at the `ledger` database.

## Architecture & Design Principles
- Clean separation of concerns per service: `domain/` (pure Python entities & business rules, zero framework imports), `application/` (use cases), `infrastructure/` (DB repositories, Redis, S3), `api/` (FastAPI routers & schemas).
- Apply SOLID principles pragmatically: use `typing.Protocol` or `ABC` for repository and publisher interfaces (Dependency Inversion & Interface Segregation).
- Use `@dataclass(frozen=True)` for Value Objects (e.g., `Money`). Domain entities (e.g., `Account`) have identity and mutable state: encapsulate it (private attributes, read-only properties) and change it only through business methods.
- Keep files modular, concise, and easy to read. Never over-engineer.

## Didactic Documentation (mandatory for every file)
Study notes live inside each file, not in separate notes files. Every new file MUST include, and every change to an existing file MUST keep up to date:
1. **Header** (module docstring, or leading comment) in Spanish covering:
   - Its responsibility in the architecture, naming the layer: `domain`, `application`, `infrastructure`, `api`, tests or environment.
   - The OOP/SOLID principles it applies, with concrete examples from that same file. If none apply, say so; never force one.
   - How to defend the decision and justify why the code is written this way. This block is titled `NOTAS` (never "interview" wording) in the header, or in the leading comment of formats like `.gitignore`, YAML or SQL as `Notas:`.
2. **Brief Spanish comments** on key blocks explaining *why* (e.g., `Decimal` vs `float`, frozen dataclasses, structural `Protocol`, `SELECT ... FOR UPDATE`, `X-Correlation-ID` propagation).

Rules:
- Docstrings and comments are in Spanish. Class, function and variable names, logs, error messages and API strings stay 100% in English.
- Be accurate: describe what the code actually does, including limitations and pending work.
- FastAPI publishes docstrings of route handlers and Pydantic models in OpenAPI: use `#` comments for their Spanish notes.
- In `.gitignore`/`.dockerignore` put comments on their own lines; never put comments inside YAML block scalars (`>-`).
- Exempt: generated files (e.g., `uv.lock`), formats without comments (e.g., JSON) and this `CLAUDE.md`. Alembic revisions must fill in the sections provided by `script.py.mako`.

## Workflow & SDD (Spec-Driven Development)
- The active implementation plan and task checklist live in `docs/specs/spec.md`.
- Before starting a task, read only the relevant section of `docs/specs/spec.md`; skip completed details you don't need.
- Work on **one stage/task at a time**.
- **Mandatory verification before delivering:** run the unit or integration tests that the stage specifies and make sure they pass.
- **Human review turn:** once tests pass, clearly report the changes and **STOP**. Do NOT run `git add` and do NOT move to the next task. Wait for the user to review the code, ask questions or request tests, and explicitly approve the review.
- **Commit assistance (ONLY after the user's explicit OK):**
  - **NEVER run `git commit` yourself.**
  - Stage the changes with `git add` and propose a short commit message in English.
  - If the stage has several logical changes worth separate commits, propose them **one logical block at a time**: `git add` only the first block, suggest its commit message, wait for the user to commit and confirm, and only then move to the next block.
- **Branch & PR per stage:** work each stage on its own branch (never commit on `main`; it is protected) and deliver it as a single pull request. Create the branch before the first commit.
- **Minor changes (docs, comments, README) do not get their own branch or PR:** they ride along on the next stage's branch as a separate commit, proposed before the stage's own commits. Never commit them on `main`; while waiting, keep them as uncommitted changes.
- **Mark the stage as done in the same commit:** the commit that implements the stage also flips its checkboxes (`[x]`) in `docs/specs/spec.md`; if the stage has several commits, the one that completes it. Do not propose a separate trailing `docs(spec)` commit, and do not open a separate PR just for the checkboxes.
- **Next task:** only when all commits of the current stage are done (checkbox included) and the user gives an explicit OK, ask the user before moving to the next stage, which starts on a new branch from an up-to-date `main`.
