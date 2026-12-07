# CLAUDE.md

Rules for coding agents in this repository (Lab Second Brain Web: FastAPI + React in one container).

## 1. Source of truth
- Design (Korean): `docs/superpowers/specs/2026-12-06-lab-second-brain-web-design.md` (overview, decisions D-xx) and the folder of the same name: `01-profiles` `02-vault-core` `03-workers` `04-claude-mcp` `05-api` `06-frontend` `07-packaging-testing`. Owner's requirements: `docs/requirements/develop.md`, `docs/requirements/schema.md`.
- If a change makes code and spec disagree, fix the spec first: the body describes current behaviour, and the change goes in that document's "부록: 구현 반영 기록" table.

## 2. Commands (repository root; nothing is installed globally)
```bash
uv venv --python 3.11 && uv pip sync backend/requirements.txt backend/requirements-dev.txt
npm ci --ignore-scripts --prefix backend/node_tools && npm ci --ignore-scripts --prefix frontend
mkdir -p data/vault data/user_profiles data/state
LSB_DEV=1 .venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8080 \
  --reload --reload-dir backend --reload-dir profiles --reload-dir config
npm --prefix frontend run dev    # http://localhost:5173, proxies /api, /ws, /mcp to :8080
.venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/pytest backend/tests -rs
npm --prefix frontend run typecheck && npm --prefix frontend run lint && (cd frontend && npx prettier --check .)
npm --prefix frontend test && npm --prefix frontend run build
# only after editing backend/requirements*.in
uv pip compile backend/requirements.in --python-version 3.11 -o backend/requirements.txt
uv pip compile backend/requirements-dev.in -c backend/requirements.txt --python-version 3.11 -o backend/requirements-dev.txt
# sample generators (section 7); the converter downloads ~115 MB from Zenodo
.venv/bin/python -m sample_ppt_watch.make_sample_deck [--candidate-only]
.venv/bin/python -m sample_ppt_watch.make_seed_notes
uv run --script sample_raw_data/convert_zenodo_7533587.py --downloads <dir outside the repo>
```
- One sample, one built-in profile (D-33, D-34): `sample_vault/`, `sample_raw_data/`, `sample_ppt_watch/`, `computational-sim`; there is no `SEED_SAMPLE_SET`. Tests never rely on the defaults: `backend/tests/conftest.py` (`app_environ()`) and `e2e/compose.env` pin `ACTIVE_PROFILE=computational-sim`, `sample_raw_data/`, `sample_ppt_watch/` (and `SEED_SAMPLE_VAULT=true` in `app_environ()`). A second profile is a clone: `clone_builtin_profile()` in `conftest.py`.
- After adding or renaming an `/api` route: `PYTHONPATH=. .venv/bin/python -m backend.tests.test_api_route_list`, commit `backend/tests/data/api/routes.json`.
- Docker: `docker compose up -d --build` (needs `.env`). Dev image: `docker compose -f docker-compose.yml -f docker-compose.dev.yml build app`, then the `docker run` in the `Dockerfile` dev-stage comment (`-m requires_soffice`, sample folders mounted read-only).
- End-to-end (own compose project `lsb-e2e`, `e2e/compose.env`, port 18080, data in `data/e2e/`): `.venv/bin/pytest e2e -m e2e -rs`. Screen smoke: once `PLAYWRIGHT_BROWSERS_PATH=.cache/ms-playwright .venv/bin/playwright install chromium`, then `.venv/bin/pytest e2e -m ui -rs`.

## 3. Rules the code must keep
- Vault files are written only through `VaultWriter` (`backend/core/vault_writer.py`). Only `vault_writer.py`, `git_manager.py`, `vault_state.py`, `audit_log.py` write inside the vault (D-03, `backend/tests/test_vault_writes_only_through_writer.py`).
- Current time only from `backend.core.clock.now_local()` / `today_local()`; ruff `TID251` bans `datetime.now`, `datetime.today`, `date.today`.
- Name folders by role (`folders:` in `profile.yaml`, `{role}` in paths such as `{ppt_imports}`), never by a fixed folder name.
- Change an existing note's frontmatter only with the line patcher `patch_frontmatter` (`backend/core/note_file.py`, D-08); never re-dump YAML.
- Run child processes only with `run_tool` (`backend/core/proc.py`).
- Never install Node tools globally. knap, defuddle, linkedom are pinned in `backend/node_tools/`; `knap` keeps one version in `backend/node_tools/package.json` and `frontend/package.json`.

## 4. Formats and obsidian-skills
- Before working on Obsidian Markdown, Bases, JSON Canvas, knap templates or defuddle output, read the skill first: `obsidian:obsidian-markdown`, `obsidian:obsidian-bases`, `obsidian:json-canvas`, `obsidian:knap`, `obsidian:defuddle`. Do not use `obsidian:obsidian-cli` (it needs the desktop app).
- Install (same as README): `claude plugin marketplace add obsidianmd/obsidian-skills`, then `claude plugin install obsidian@obsidian-skills --scope project`.

## 5. Tests
- Name tests `test_<situation>_<expected_result>`; every new function gets at least one test.
- No network: `backend/tests/conftest.py` blocks sockets, removes API keys, sets `TZ` and freezes the clock. Claude goes through `backend/tests/claude_fakes.py`; `live` tests run only with `LSB_LIVE_CLAUDE=1` and a key.
- knap and the clip bridge run for real and fail (not skip) when `backend/node_tools/node_modules` is missing; only `requires_soffice` tests skip without LibreOffice.
- Conformance vectors exist once, in `backend/tests/data/` (`ofm/`, `canvas/`, `api/routes.json`); vitest reads them through `frontend/src/test/shared.ts`. Never copy them; a change must pass both pytest and vitest.

## 6. Git
- Conventional Commits (`feat`, `fix`, `refactor`, `test`, `docs`, `chore`), the reason in the body, one change per commit. Vault prefixes such as `[agent]` are not used here.
- Work on step branches; merge into `main` with `git merge --no-ff`. Never push unless asked; no force push, rebase or edits of merged commits.

## 7. Do not touch
- `.env` and `.env.*` (the template is `env.example`), `data/`.
- `backend/requirements*.txt`: change only by the `uv pip compile` lines above.
- `sample_ppt_watch/**/*.pptx`: rebuild only with `.venv/bin/python -m sample_ppt_watch.make_sample_deck` from the repository root (`--candidate-only` rewrites just the seed candidate from the committed deck).
- Generated seed files (`@chernyaeva2023apoe.import.md`, the plugin fields of `SIM-261112-01.md`, `Simulation lineage.canvas` in `sample_vault/`): only with `-m sample_ppt_watch.make_seed_notes`. `sample_raw_data/apoe-fh/*`: only with the converter; keep the CC BY 4.0 attribution in `sample_raw_data/SOURCE.md`.
