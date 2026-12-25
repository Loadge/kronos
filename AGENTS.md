<!-- graft:start -->
## Graft — repo context graph

This repo is indexed in `graft/`: small linked markdown nodes that explain each
system and carry exact file:line spans, kept in sync with the code through git.

For ANY task here — understanding how something works, finding where code lives,
or scoping a change — get context from the graph before grepping or opening
source files. Re-ask freely (it's cheap) and reuse literal identifiers you
already have (symbol, error string, file name) as the query. New to this repo?
Run `graft map` first — a token-budgeted orientation (dir clusters, hubs,
hotspots), no LLM, no key.

- Run `graft ask "<your question>" --source` → ranked nodes with the relevant
  code spans inlined (each hit's ≤8-line crux by default; `--full` for whole
  definitions when the crux isn't enough). Match the tool to the task shape:
  for understanding or editing, the top node IS the answer — cite its
  `covers:` file:line spans and edit straight from `--source`. For
  exhaustive tasks ("every occurrence / every caller of this pattern"), ranked
  results are top-N, not complete — run `graft grep "<literal>"` instead
  (exhaustive over indexed files, grouped by enclosing symbol), falling back
  to raw `grep -rn` only for unindexed files.
- `graft skeleton <file>` → every definition's signature + span, ~10× cheaper
  than reading the file; use it to skim an API surface.
- `graft callers <symbol>` gives precomputed, exact edges — who calls this.
  Add `--direction out` for what it calls, or `--depth N` to walk
  transitively for the full blast radius. For structural questions, skip
  ranking and use this directly.
- Or browse: `graft/INDEX.md` lists every node; follow the links.
- Monorepos and folders of multiple repos rank fairly across sub-projects —
  hits carry `[scope/]` labels naming which one they're from. Narrow with
  `graft ask "<task>" --in <scope>/` once you know where you're working.

If a returned span is truncated ("+N more lines"), open the file at that exact
range before finalizing. Only open source files when a node genuinely lacks a
needed detail, and then at the exact file:line the node points to — never
re-read whole files.

After big code changes, refresh the graph with `graft build` (deterministic,
no API key, $0).
<!-- graft:end -->

## Commands and configuration

```bash
make install       # pip install -r requirements-dev.txt
make migrate       # alembic upgrade head
make seed          # populate DB with ~3 months of sample entries (idempotent)
make run           # uvicorn dev server (--reload)
make test          # pytest
make lint          # ruff check + format --check
make format        # ruff format + fix
make e2e           # Playwright suite; excluded from `make test`
make smoke         # read-only GET checks against a running instance
make check         # lint + test + e2e
```

Python 3.12+. `pyproject.toml` configures ruff (line-length 100, target py312, double quotes, `extend-exclude` for the
alembic versions, `ignore B008` for FastAPI's `Depends`) and pytest (`testpaths = "tests"`, `pythonpath = ["backend"]`).
Env vars: `APP_PORT`, `TZ`, `KRONOS_DATA_DIR`, `DATABASE_URL`. The data is SQLite, and the app exposes
`GET /api/backup` and `POST /api/restore` (Settings tab).

After a phase lands, CI runs the e2e suite (it gates INT) and `smoke` after the deploy; for anything visual, look at
INT yourself with `bin/kctl.py shot` before giving Miguel the URL.

## UI work

Read `UI_GUIDE.md` before touching a template or `styles.css`, and `DESIGN.md` for the look. The guide fixes
the page head (title left; controls right: the page's buttons, then the Employee/Freelance pill, then the year),
exports in the head (one "Export" menu on Year), one primary button look (`btn-action`), one formatter per kind of number (money with
cents, hours trimmed for totals), no hint lines, and Kronos's own icons (no emoji). Run its checklist before shipping, and change
the guide in the same commit when a rule moves. `tests/unit/test_ui_rules.py`, `tests/e2e/test_ui_pagehead.py`,
`tests/e2e/test_ui_geometry.py` and `tests/e2e/test_ui_consistency.py` enforce the checkable part, `test_reorder.py`
and `test_chain_boxes.py` the drag handle and the account boxes, plus `test_ui_aria.py` and `test_ui_a11y.py` (any
system) and `test_ui_snapshots.py` (the only Linux-only one: it skips on Windows, so run `make snapshots`, which
needs Docker). A change
that moves a screen updates its baseline with `make snapshots-update` in the same commit; open the new pictures
first. A UI change is not done until you have opened screenshots at 1280 and 375 px and the geometry audit is
green (`software/AGENTS.md`, "UI validation").

## CI/CD

This repo lives in the self-hosted GitLab (`origin`) and follows the homelab pipeline contract. The text of
this section is the same in every GitLab repo; only "This repo" at the end differs.

1. **Every push**: the test stage runs.
2. **Default branch** (`master`; `main` in the portfolio): after the tests, **INT deploys by itself** at
   `https://<app>-int.<domain>`, the same build as PROD with its own port and data volume, never real data.
3. **PROD is a manual job, pressed by Miguel.** An agent never presses it and never deploys PROD from a shell
   for a repo that has a pipeline. A local `deploy.sh` is for debugging INT: run it without asking, never
   against PROD.

Rules:

- **No host details in the repo** (it may be mirrored publicly). Hosts, paths, URLs and keys are CI/CD variables
  scoped `int` / `production`; locally they live in a git-ignored `deploy.env`, and the environment wins over the file.
- **Secrets are never typed by an agent.** Miguel pastes them into GitLab (Settings > CI/CD > Variables).
- **A failure on the default branch notifies Telegram.** A broken `.gitlab-ci.yml` fails with *no jobs* and notifies
  nobody: lint it before pushing (`gl.sh lint`).
- **Reading a pipeline**: the `gitlab-admin` skill (`gl.sh last`, `gl.sh pipelines <project>`, `gl.sh log <job>`),
  with the read-only `claude-bot` token. A change is not done until its last pipeline is green **and** the host
  confirms it (container healthy; PROD's `StartedAt` unchanged after an INT run).
- **Trying a change without deploying**: push a temporary non-default branch. Only the tests run; delete it afterwards.
- **Mirrors**: where a repo has a GitHub mirror, only the pipeline publishes there (its guard checks what goes out); never push to the `github` remote by hand.

**This repo**: tests (lint + unit + E2E) -> INT -> PROD manual, then the public GitHub mirror (`mirror-github`, after INT; it uses the shared `.mirror-github` block in public mode: gitleaks plus the `MIRROR_DENYLIST` variable over what is published, and it refuses to run without that list). Branch `master`.

## Shared practices

The text of this section is the same in every repo; it lives in `ayuntamiento/canon/practicas.md`.

- Reproduce a reported failure through the exact path the user triggers, fix it, and reproduce it again before saying it is fixed.
- A bug Miguel finds gets a test that fails without the fix. New tests must be able to fail: add a one-line bug to the repo's `tests/plant.py`, run it and see them go red; the plant stays in its list.
- End-to-end tests wait for a state, never for a fixed time.
- Back up PROD before a change that touches stored data; afterwards read only, and compare with the backup.
- A schema change is a numbered migration.
- A UI rule that moves changes the project's guide in the same commit. A screen that moves updates its baseline in the same commit, after opening the picture.
- One primary button look, and one formatter per kind of number.
- Interface text is actions first, one short line each, or one conclusion.
- A published product's README is for a visitor: what it does, in headlines and bullets, and a demo gif; the detail goes in `docs/`.
