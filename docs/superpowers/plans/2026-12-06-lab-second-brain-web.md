# Lab Second Brain Web 구현 계획

> **For agentic workers:** 이 계획은 Workflow 도구로 실행한다(superpowers:subagent-driven-development의 "작업마다 새 서브에이전트 + 검토" 방식을 웨이브 단위로 적용). 작업 카드는 체크박스(`- [ ]`)로 추적한다.

**Goal:** `develop.md`가 요구한 로컬 연구 Second Brain 웹 앱을 Step 1~7 순서로 구현한다.

**Architecture:** FastAPI 백엔드와 React SPA를 컨테이너 하나로 묶고, 볼트 쓰기는 `VaultWriter` 한 곳을 거치며, 연구 도메인은 프로파일 팩으로 분리한다. 설계의 기준은 [개요](../specs/2026-12-06-lab-second-brain-web-design.md)와 하위 문서 `01`~`07`이다.

**Tech Stack:** Python 3.11(uv, FastAPI, SQLite FTS5, pytest, ruff, black), Node 24(knap 0.6.0, defuddle, linkedom), React 19 + Vite 8 + TypeScript 6 + Tailwind 4, Docker.

이 계획은 코드 전문을 싣지 않는다. 인터페이스, 오류 코드, 테스트 이름은 설계 문서가 절 단위로 정해 두었고, 각 카드는 읽을 절과 만들 파일, 통과시킬 명령을 지정한다. 사용자가 2026-12-06에 검토 없이 구현을 진행하고 구현 시간을 줄이도록 지시했기 때문에 계획을 이 수준으로 줄였다.

---

## 1. 실행 규칙

### 1.1 웨이브

- 단계마다 `main`에서 브랜치를 만든다(`step-1-skeleton` … `step-7-presentation`). 완료 조건을 통과하면 `git merge --no-ff`로 병합한다. push는 사용자가 요청할 때만 한다.
- 단계는 웨이브로 나눈다. 한 웨이브의 카드는 서로 다른 파일을 맡아 동시에 진행하고, 웨이브가 끝나면 통합 담당이 전체 검사를 돌려 고친 뒤 커밋한다.
- 단계의 마지막 웨이브 뒤에 검토(명세 준수, 정확성, 보안)와 수정을 거치고, 주 세션이 `07` 7장의 완료 조건 명령을 직접 실행해 확인한다.
- 구현, 통합, 검토 에이전트는 모두 `model: opus`, `effort: high`로 실행한다.
- Step 4는 Step 2가 병합된 뒤 Step 3과 동시에 진행한다(화면은 `05`의 계약에 맞춰 만든다). 병합은 3, 4 순서로 하고 각각의 완료 조건을 통과해야 한다.

### 1.2 구현 카드의 절차

1. 개요와 카드에 적힌 절을 읽는다. 다른 카드가 맡은 모듈은 설계 문서의 인터페이스대로 호출한다.
2. 실패하는 테스트를 먼저 쓴다. 이름은 `test_<상황>_<기대결과>`이고, 소유 문서가 테스트 이름을 정해 두었으면 그 이름을 쓴다.
3. 테스트를 실행해 실패를 확인하고, 통과할 만큼 구현한 뒤 다시 실행한다.
4. 자기 파일에 `.venv/bin/ruff check`와 `.venv/bin/black`(프런트엔드는 `npm run lint`, `npx prettier --write`)을 돌린다.
5. 카드에 없는 파일은 고치지 않는다. `git add`, `commit`, `stash`, `checkout`은 하지 않는다(통합 담당만 커밋한다).
6. 테스트 이름, 메서드 이름, 오류 코드는 카드가 아니라 설계 문서의 것을 따른다(카드는 읽을 절과 파일만 정한다). 설계 문서가 모호하면 개요와 맞는 가장 단순한 해석을 고르고 결과에 적는다. 설계와 다르게 구현해야 하면 이유와 함께 보고한다.

공통 제약: 전역 설치 금지(`.venv`, `backend/node_tools/node_modules`, `frontend/node_modules`만 쓴다), `.env`와 키 파일은 읽지 않는다, 삭제는 자기가 만든 임시 파일에만 한다, 모든 Python 함수에 타입 힌트를 붙인다, 시간은 `backend/core/clock.py`로만 구한다.

### 1.3 통합 담당의 절차

1. `.venv/bin/ruff check . && .venv/bin/black --check . && .venv/bin/pytest backend/tests -rs`(프런트엔드가 있으면 `npm --prefix frontend run typecheck && npm --prefix frontend run lint && npm --prefix frontend test`).
2. 모듈 사이의 어긋남만 고친다. 카드의 범위를 다시 구현하지 않는다.
3. 카드 하나에 커밋 하나를 만든다. Conventional Commits 형식이고 본문에 이유를 적으며, 마지막 줄의 `Co-Authored-By`는 커밋하는 세션이 안내받은 값을 쓴다.

### 1.4 네트워크와 외부 도구

- 패키지 설치는 PyPI(`uv pip compile`, `uv pip sync`)와 npm 레지스트리(`npm install --package-lock-only`, `npm ci --ignore-scripts`)에만 접속한다. Step 5에서 Docker 기반 이미지와 Playwright Chromium을 내려받는다.
- 테스트는 네트워크를 쓰지 않는다(`04` 4장의 소켓 차단). 웹 클립의 실제 주소 왕복은 Step 5의 사람용 체크리스트로 확인한다.

---

## 2. Step 1 — 저장소 골격, 프로파일 3종, 샘플 데이터 (`step-1-skeleton`)

완료 조건(`07` 7장): 설치 명령, `ruff check .`, `black --check .`, `pytest backend/tests/test_builtin_templates.py backend/tests/test_builtin_profiles_static.py backend/tests/test_sample_data.py`, `npm --prefix frontend run build`.

### 웨이브 1A (동시 2)

- [ ] **T1.1 도구와 골격.** 읽을 절: `07` 1~3장, `01` 7장.
  - 만들 파일: `.gitignore`, `env.example`(이 환경의 권한 설정이 `.env*` 경로 쓰기를 막아 `.env.example` 대신 이 이름을 쓴다), `pyproject.toml`, `backend/__init__.py`, `backend/requirements.in`, `backend/requirements-dev.in`, 컴파일 결과 `backend/requirements.txt`와 `backend/requirements-dev.txt`, `backend/node_tools/package.json`과 `package-lock.json`(`knap` 0.6.0, `defuddle` 0.19.13, `linkedom` 고정), `backend/plugin_api.py`, `backend/tests/__init__.py`, `backend/tests/test_plugin_api.py`. `config/rules.yaml`은 정책 표와 함께 T2.7에서 만든다.
  - 실행: `uv venv --python 3.11`, `uv pip compile …`(`07` 3장 5), `uv pip sync backend/requirements.txt backend/requirements-dev.txt`, `npm install --package-lock-only --ignore-scripts --prefix backend/node_tools`, `npm ci --ignore-scripts --prefix backend/node_tools`.
  - 확인: `.venv/bin/pytest backend/tests/test_plugin_api.py`, `backend/node_tools/node_modules/.bin/knap help`, `.venv/bin/ruff check . && .venv/bin/black --check .`.
- [ ] **T1.2 빈 Vite 앱.** 읽을 절: `06` 1장, `07` 3장.
  - 만들 파일: `frontend/package.json`(정확한 버전), `package-lock.json`, `tsconfig.json`, `vite.config.ts`, `eslint.config.js`, `.prettierrc.json`, `index.html`, `src/main.tsx`, `src/styles/index.css`, `src/test/setup.ts`, `src/App.test.tsx`.
  - 확인: `npm --prefix frontend run typecheck`, `run lint`, `test`, `run build`.

### 웨이브 1B (1)

- [ ] **T1.3 `evidence-lab`과 공통 엔티티.** 읽을 절: `01` 1~8장, `schema.md` 1장, `07` 6.3.
  - 만들 파일: `profiles/evidence-lab/profile.yaml`, `templates/*.knap.md`(공통 엔티티 포함), `plugins/raman_spectrum.py`, `backend/tests/test_plugin_raman_spectrum.py`, `sample_vault/`의 공통 노트와 `evidence-lab` 노트, `sample_raw_data/raman/*.csv`(`practice.csv` 포함)와 이를 만드는 `sample_raw_data/make_sample_data.py`(고정 시드).
  - 확인: 모든 템플릿의 `knap validate`, 플러그인 테스트, 샘플 CSV에 플러그인을 돌려 품질 `ok`.

### 웨이브 1C (동시 4)

- [ ] **T1.4 `device-lineage-eln`.** 읽을 절: `01` 1~7, 9장, `schema.md` 2장, `07` 6.3. 공통 엔티티 블록과 템플릿은 `evidence-lab`의 것을 그대로 복사한다.
  - 만들 파일: `profiles/device-lineage-eln/`(`profile.yaml`, 템플릿, `plugins/iv_transport.py`), `backend/tests/test_plugin_iv_transport.py`, `sample_vault/`의 해당 노트와 `{dashboards}`의 계보 `.canvas`, `sample_raw_data/iv/*.csv`(생성 스크립트에 함수 추가).
- [ ] **T1.5 `computational-sim`.** 읽을 절: `01` 1~7, 10장, `07` 6.3. 공통 엔티티는 T1.4와 같다.
  - 만들 파일: `profiles/computational-sim/`(`profile.yaml`, 템플릿, `plugins/trajectory_summary.py`), `backend/tests/test_plugin_trajectory_summary.py`, `sample_vault/`의 해당 노트, `sample_raw_data/sim/*.csv`.
- [ ] **T1.6 샘플 덱.** 읽을 절: `07` 6.3, `03` 4장.
  - 만들 파일: `sample_ppt_watch/make_sample_deck.py`, `sample_ppt_watch/TBG/LabMeeting-261006.pptx`. 시드 후보 파일은 `ppt_format.py`가 생기는 Step 3(T3.13)에서 더한다.
- [ ] **T1.7 정적 검사 테스트.** 읽을 절: `07` 5.2, 6.3, `01` 1.2.
  - 만들 파일: `backend/tests/test_builtin_templates.py`, `test_builtin_profiles_static.py`(YAML 파싱, 공통 엔티티가 세 프로파일에서 같음), `test_sample_data.py`.
- [ ] **T1.8 공용 기초 모듈.** 읽을 절: `02` 1장, 10.1, `03` 1.4, `04` 4장. Step 2의 모든 카드가 쓰므로 먼저 만든다(웨이브 1B와 동시에 진행).
  - 만들 파일: `backend/core/__init__.py`, `clock.py`, `paths.py`, `proc.py`, `backend/tests/conftest.py`(임시 볼트, 고정 시계, 소켓 차단)와 각각의 테스트.

통합 뒤 검토는 프로파일 3종이 `schema.md`와 `01`을 따르는지, 샘플 데이터가 `07` 6.3의 수와 맞는지를 본다.

---

## 3. Step 2 — 백엔드 코어 (`step-2-core`)

완료 조건: `pytest backend/tests`(가드레일 네 항목, `test_vault_writes_only_through_writer`, 바이트 동일성 코퍼스, 공유 벡터 포함).

### 웨이브 2A (동시 6)

- [ ] **T2.1 노트 파일 모델.** `02` 2장, 4장(본문 정규화와 해시), 10.2. 파일: `backend/core/note_file.py`, `backend/tests/note_corpus.py`, `test_note_file.py`.
- [ ] **T2.2 knap 실행기.** `03` 2.1. 파일: `backend/core/knap_runner.py`, `test_knap_runner.py`(실제 CLI).
- [ ] **T2.3 JSON Canvas.** `05` 5장, `07` 5.3. 파일: `backend/core/jsoncanvas.py`, `backend/tests/data/ofm/ofm_vectors.json`, `backend/tests/data/canvas/{official-sample.canvas,canvas_cases.json}`(`.research/formats-assets/fixtures`에서 복사), `test_jsoncanvas.py`. 스키마 파일 `backend/core/schemas/jsoncanvas-1.0.schema.json`은 T1.7에서 이미 만들었다.
- [ ] **T2.4 프로파일 로더.** `01` 1~7, 11, 12장. 파일: `backend/core/profile_loader.py`(필요하면 `profile_*.py`로 나눈다), `test_profile_loader.py`, `test_filter_expr.py`.
- [ ] **T2.5 Git 관리자.** `02` 7장. 파일: `backend/core/git_manager.py`, `test_git_manager.py`(임시 저장소, 실제 git).
- [ ] **T2.6 Claude 클라이언트와 클립 브리지.** `04` 1, 4, 6장, `03` 7.3. 파일: `backend/core/claude_client.py`, `backend/tests/claude_fakes.py`, `test_claude_client.py`, `backend/node_tools/clip-bridge.mjs`, `test_clip_bridge.py`.

### 웨이브 2B (동시 3)

- [ ] **T2.7 정책과 감사 로그.** `02` 3, 5장. 파일: `config/rules.yaml`, `backend/core/guardrails.py`, `audit_log.py`, `test_guardrails.py`, `test_audit_log.py`.
- [ ] **T2.8 색인기.** `02` 9장. 파일: `backend/core/vault_indexer.py`, `test_vault_indexer.py`, `test_ofm_vectors.py`.
- [ ] **T2.9 볼트 상태와 첫 기동.** `02` 8장, 4장의 `PendingStore`. 파일: `backend/core/vault_state.py`, `test_vault_state.py`.

### 웨이브 2C (동시 2)

- [ ] **T2.10 `VaultWriter`.** `02` 4, 6장, 10.3. 파일: `backend/core/vault_writer.py`, `test_vault_writer.py`, `test_guardrail_scenarios.py`(`develop.md` Step 2의 네 항목), `test_vault_writes_only_through_writer.py`.
- [ ] **T2.11 앱 조립.** `05` 1, 2, 4장, 3.1, 3.14의 설정·가드레일 경로. 파일: `backend/main.py`, `backend/settings.py`, `backend/app_context.py`(`AppContext`와 `build_context`), `backend/api/{__init__,deps,security,errors,ws,system,settings,guardrails}.py`, `test_api_security.py`, `test_api_system.py`. 라우터는 `Depends(get_ctx)`로 `AppContext`를 받는다.

### 웨이브 2D (동시 4)

- [ ] **T2.12 노트와 첨부 경로.** `05` 3.2, 3.3. 파일: `backend/api/notes.py`, `attachments.py`, 테스트.
- [ ] **T2.13 템플릿(단건)과 프로파일 경로.** `05` 3.4(단건), 3.12, `03` 2.2. 파일: `backend/core/note_creation.py`, `backend/api/templates.py`, `profiles.py`, 테스트.
- [ ] **T2.14 표와 계보.** `05` 3.8, 3.9, `01` 5, 6장. 파일: `backend/core/table_service.py`, `lineage_service.py`, `backend/api/tables.py`, `lineage.py`, 테스트(내장 프리셋 전부 실행).
- [ ] **T2.15 캔버스와 Git 경로.** `05` 3.10, 3.13, 5.4. 파일: `backend/api/canvas.py`, `git.py`, 테스트.

검토: 가드레일 우회 경로(경로 해석, 주체 결정, 기계 소유 파일 덮어쓰기, 롤백), 바이트 보존, SQL 프리셋의 읽기 전용 보장.

---

## 4. Step 3 — 워커, 클리퍼, Claude, MCP (`step-3-workers`)

완료 조건: `pytest backend/tests`, 로컬 실행에서 `GET /api/health` 200, `python -m backend.mcp_server.server`가 `tools/list`에 답함.

### 웨이브 3A (동시 6)

- [ ] **T3.1 알림.** `03` 8장, `05` 3.14. 파일: `backend/core/notifications.py`, `backend/api/notifications.py`, 테스트.
- [ ] **T3.2 감독자와 작업 큐.** `03` 1장, `05` 1.6. 파일: `backend/workers/{__init__,supervisor}.py`, 작업 조회 경로, 테스트.
- [ ] **T3.3 일괄 가져오기.** `03` 2.3, `05` 3.4. 파일: `backend/core/batch_import.py`, `bibtex.py`, 템플릿 라우터의 일괄 경로, 테스트.
- [ ] **T3.4 PPT 형식.** `03` 4.5, 5.3, 5.6. 파일: `backend/core/ppt_format.py`, `backend/core_templates/*.knap.md`, 테스트.
- [ ] **T3.5 웹 클리퍼.** `03` 7장, `05` 3.5. 파일: `backend/core/safe_fetch.py`, `backend/workers/web_clipper.py`, `backend/api/clip.py`, 테스트(가져오기는 로컬 스텁).
- [ ] **T3.6 Track B의 순수 부분.** `04` 2장, `03` 5.4. 파일: `backend/core/claude_prompts.py`, `link_verification.py`, `bm25.py`, 테스트.

### 웨이브 3B (동시 6)

- [ ] **T3.7 측정 분석기.** `03` 3장, `01` 7장, `05` 3.7. 파일: `backend/plugin_runner.py`, `backend/workers/measurement_analyzer.py`, `backend/api/measurements.py`, 테스트(LLM 경로가 측정 frontmatter에 닿지 않음을 포함).
- [ ] **T3.8 PPT 수집기.** `03` 4장. 파일: `backend/workers/ppt_watcher.py`, `backend/api/ppt.py`, 슬라이드 첨부 경로, 테스트(`requires_soffice` 마커).
- [ ] **T3.9 지식 연결기와 승인 큐.** `03` 5장, `05` 3.6. 파일: `backend/workers/knowledge_linker.py`, `backend/api/approvals.py`, 테스트.
- [ ] **T3.10 볼트 점검기.** `03` 6장. 파일: `backend/workers/vault_auditor.py`, `backend/api/audit.py`, 테스트.
- [ ] **T3.11 근거 Q&A.** `04` 3장, `05` 3.11. 파일: `backend/core/assistant.py`, `backend/api/assistant.py`, 테스트(모의 전송).
- [ ] **T3.12 MCP 서버.** `04` 5장. 파일: `backend/mcp_server/{__init__,server,schemas,readers,mount}.py`, 테스트.

### 웨이브 3C (1)

- [ ] **T3.13 조립과 시드 시나리오.** 앱 수명주기에 감독자, 워커, MCP를 연결한다. `make_sample_deck.py`에 시드 후보 생성을 더하고 `sample_vault/`에 후보를 쓴다. `test_seed_first_tick.py`(시드 복사 → 첫 틱 → 가져오기 노트, 지식 노트, 분석 결과, 점검 보고서), `test_seed_candidate_survives_sample_deck_import`, 쓰기 금지 테스트의 시나리오 확장.

검토: 워커의 쓰기 주체와 정책, SSRF 가드, Claude 출력 검증과 키 취급, MCP의 읽기 전용성.

---

## 5. Step 4 — React 워크스페이스 (`step-4-frontend`)

완료 조건: `frontend/`에서 `npm ci --ignore-scripts`, `npm run lint`, `npx prettier --check .`, `npx tsc --noEmit`, `npm test`, `npm run build`. 백엔드가 `frontend/dist`를 서빙해 `GET /`가 200.

### 웨이브 4A (동시 2)

- [ ] **T4.1 API 계층과 테스트 기반.** `06` 2.2, 2.3, 10장, `05` 전체의 타입. 파일: `frontend/src/api/*`, `src/test/*`, `src/lib/{streaming,nav}.ts`.
- [ ] **T4.2 앱 셸과 공통 컴포넌트.** `06` 2, 6.1장. 파일: `src/router.tsx`, `src/components/{shell,common}/*`, `src/i18n/*`, `src/styles/*`, `src/lib/store.ts`, 빈 페이지 7개.

### 웨이브 4B (동시 6)

- [ ] **T4.3 Markdown 미리보기와 Mermaid.** `06` 3, 4장. 파일: `src/components/markdown/*`, `src/lib/{ofm,mermaid}.ts`, `src/styles/{markdown,pele}.css`.
- [ ] **T4.4 에디터와 Workspace.** `06` 5장, 6.2. 파일: `src/components/editor/*`, `src/pages/Workspace.tsx`, `src/lib/diff.ts`.
- [ ] **T4.5 Tables.** `06` 9장, 6.5. 파일: `src/components/tables/*`, `src/pages/Tables.tsx`, `src/lib/columns.ts`.
- [ ] **T4.6 계보와 캔버스.** `06` 8장, 6.6. 파일: `src/components/lineage/*`, `src/pages/Lineage.tsx`, `src/lib/{canvasFlow,lineageLayout}.ts`.
- [ ] **T4.7 Approvals와 Assistant.** `06` 6.4, 6.7. 파일: `src/pages/{Approvals,Assistant}.tsx`, `src/components/assistant/*`.
- [ ] **T4.8 Overview, Settings, 모달, 명령 팔레트.** `06` 6.3, 6.8, 7장, 2.7. 파일: `src/pages/{Overview,Settings}.tsx`, `src/components/capture/*`, `CommandPalette`.

### 웨이브 4C (1)

- [ ] **T4.9 통합.** 전체 검사, 실제 백엔드를 띄워 화면별 확인, `06` 10.4의 필수 테스트 점검.

---

## 6. Step 5 — Docker와 종단 검증 (`step-5-docker`)

완료 조건: `docker compose build`, `dev` 이미지의 `pytest backend/tests -m requires_soffice`(건너뜀 0), `pytest e2e -m e2e`, `pytest e2e -m ui`. Docker Desktop이 실행 중이어야 한다.

- [ ] **T5.1 이미지와 compose.** `07` 4장. 파일: `Dockerfile`, `docker-compose.yml`, `docker-compose.dev.yml`, `.dockerignore`.
- [ ] **T5.2 API 종단 테스트.** `07` 5.4, 6.1, 6.2. 파일: `e2e/conftest.py`, `e2e/compose.env`, `e2e/test_api_*.py`.
- [ ] **T5.3 화면 스모크와 캡처.** `07` 5.4, 10.5. 파일: `e2e/test_ui_smoke.py`, `docs/presentation/shots/`.
- [ ] **T5.4 체크리스트와 숫자.** `07` 6.1, 10.6. 파일: `docs/manual-checklist.md`, `docs/presentation/numbers.md`.

실패는 원인을 고친 뒤 같은 명령으로 다시 확인한다. 같은 문제로 두 번 막히면 멈추고 보고한다.

## 7. Step 6 — 문서와 CI (`step-6-docs`)

- [ ] **T6.1** `README.md`(3분 시작, 프로파일, 배포 안내, 플러그인 신뢰 경고), 저장소 `CLAUDE.md`, `LICENSE`(MIT). `07` 9장.
- [ ] **T6.2** `.github/workflows/ci.yml`. `07` 8장.
- [ ] **T6.3** `develop.md`, `schema.md`를 `docs/requirements/`로 옮긴다(`git mv`). 최종 보고 네 항목, push 명령, 동료용 체크리스트를 작성한다.

완료 조건: `07` 8장의 명령이 로컬에서 모두 통과, `git status --porcelain`이 비어 있음, `git log -p -S"sk-ant-"` 출력 없음.

## 8. Step 7 — 발표자료 (`step-7-presentation`)

- [ ] **T7.1** `docs/presentation/outline.md`를 확정한다(`07` 10장, 참고 발표자료의 구성).
- [ ] **T7.2** Figma Slides 파일을 본인 팀 Drafts에 만들고 글자 규칙(대제목, 중제목, 소제목, 본문, 캡션)과 얇은 선 레이아웃을 적용한다.
- [ ] **T7.3** Step 5의 캡처와 `numbers.md`의 숫자로 슬라이드를 채운다.

## 9. 명세 대응 확인

| 설계 문서 | 구현 카드 |
|---|---|
| `01` 프로파일 | T1.3~T1.5, T2.4, T2.13, T2.14 |
| `02` 볼트 코어 | T1.7, T2.1, T2.5, T2.7~T2.10 |
| `03` 워커 | T2.2, T3.1~T3.5, T3.7~T3.10, T3.13 |
| `04` Claude·MCP | T2.6, T3.6, T3.11, T3.12 |
| `05` API | T2.3, T2.11~T2.15, 각 워커 카드의 라우터 |
| `06` 프런트엔드 | T1.2, T4.1~T4.9 |
| `07` 패키징·검증 | T1.1, T1.6, T1.7, T5.1~T5.4, T6.1~T6.3, T7.1~T7.3 |
