# 07. 패키징, 환경, 테스트, 마일스톤, 문서

이 문서는 저장소 구조, 환경 변수 표, 로컬 개발 환경, Dockerfile과 compose 파일, 테스트 전략, Step 5 검증 표와 샘플 데이터 계약, 마일스톤, CI, README·CLAUDE.md 구성, 발표자료 준비를 소유한다.
프로파일, 볼트 쓰기, 워커, Claude·MCP, API, 화면의 계약은 `01`~`06`이 소유하고 여기서는 파일 이름과 절 번호로 가리키기만 한다.

## 1. 저장소 구조

표시가 없는 줄은 `develop.md` 7장과 같다. `[+]`는 추가, `[~]`는 변경이다.

```text
LabSecondBrain/                          [~] 이름. develop.md는 lab-second-brain-web/ (개요 5장)
├── README.md  CLAUDE.md  LICENSE  .gitignore  env.example   [~] 환경 파일 템플릿의 이름 (아래 목록)
├── .dockerignore                        [+] 4.1
├── pyproject.toml                       [+] ruff·black·pytest 설정만 담는다. 패키지 메타데이터는 없다
├── Dockerfile  docker-compose.yml  docker-compose.dev.yml
├── config/rules.yaml                    Step 2에서 정책 표와 함께 만든다 (02 3.3)
├── profiles/<id>/                       evidence-lab, device-lineage-eln, computational-sim
│   └── profile.yaml  templates/*.knap.md  plugins/*.py     [~] 템플릿 확장자 (D-14)
├── backend/
│   ├── main.py                          진입점은 backend.main:app (create_app과 기본 설치 목록, 5.2)
│   ├── settings.py  app_context.py      [+] 환경 변수 읽기(2장), 핵심 서비스의 조립과 수명 주기(02 8.3)
│   ├── services.py                      [+] ServiceKey와 ServiceRegistry. 앱의 다른 모듈을 import하지 않는다 (개요 3장, 04 1.1)
│   ├── plugin_api.py  plugin_runner.py  [+] 01 7장, 03 3장
│   ├── api/                             [~] security.py, errors.py, deps.py, ws.py와 라우터 19개 (05)
│   ├── core/
│   │   ├── guardrails.py  profile_loader.py  vault_indexer.py  git_manager.py
│   │   ├── knap_runner.py  jsoncanvas.py  claude_client.py
│   │   ├── paths.py  note_file.py  vault_writer.py  vault_state.py  clock.py     [+] 02
│   │   ├── audit_log.py  index_schema.py                                         [+] 02
│   │   ├── profile_model.py  profile_files.py  profile_rules.py  profile_checks.py  [+] 01
│   │   ├── profile_entity_checks.py  profile_validation.py  profile_registry.py  [+] 01
│   │   ├── filter_expr.py  note_creation.py  table_service.py  lineage_service.py  [+] 01 3.3, 03 2.2, 05
│   │   ├── proc.py  safe_fetch.py  batch_import.py  bibtex.py  bm25.py           [+] 03
│   │   ├── ppt_format.py  notifications.py                                       [+] 03
│   │   ├── claude_prompts.py  link_verification.py  assistant.py                 [+] 04
│   │   └── schemas/jsoncanvas-1.0.schema.json                                    [+] 05
│   ├── core_templates/*.knap.md         [+] ppt_import, ppt_link_candidate, ppt_knowledge, web_clip, weekly_audit (03)
│   ├── workers/                         develop.md의 다섯 파일 + supervisor.py, jobs.py [+]
│   │                                    + ppt_gate.py, ppt_deck.py, ppt_render.py, ppt_assign.py [+] (03 4)
│   │                                    + knowledge_store.py, knowledge_track_a.py, knowledge_track_b.py, knowledge_views.py [+] (03 5)
│   ├── mcp_server/                      server.py + schemas.py, readers.py, mount.py [+] (04 5장)
│   ├── node_tools/                      [+] package.json, package-lock.json, clip-bridge.mjs (D-25). knap 0.6.0, defuddle 0.19.13, linkedom 0.18.15
│   ├── requirements.in  requirements-dev.in  requirements-dev.txt   [+] 3장 (D-26)
│   ├── requirements.txt                 [~] uv pip compile의 출력. 직접 고치지 않는다
│   └── tests/
│       ├── conftest.py  claude_fakes.py  worker_fakes.py  note_corpus.py  test_*.py
│       ├── data/ofm/ofm_vectors.json  data/canvas/{official-sample.canvas,canvas_cases.json}   [+] 5.3
│       ├── data/api/routes.json         [+] 5.3. test_api_route_list.py가 만들고 검사한다
│       └── live/test_claude_live.py  live/claude_live_cases.py   (5.2)
├── frontend/
│   ├── package.json  package-lock.json [+]  vite.config.ts  tsconfig.json
│   ├── eslint.config.js  .prettierrc.json  .prettierignore   [+]
│   └── src/{pages,components,api}/  src/{lib,i18n,styles}/ [+]  src/{nav.ts,router.tsx} [+]  src/test/{setup,api,ws,shared,routes}.ts [+]   (06 1.2)
├── e2e/                                 [+] __init__.py, conftest.py, compose.env, test_api_*.py, test_ui_smoke.py (5.4)
├── sample_vault_md/                     [+] 기본 샘플 세트 md의 시드. Git 저장소가 아니다. computational-sim 노트와 공통 엔티티 (D-27, D-33, 6.3)
├── sample_raw_data_md/                  [+] apoe-fh/{c36_clust5_4,ff14sb_clust5_4}.csv. 실제 단백질 MD 데이터(CC BY 4.0)에서 만든 런 CSV (6.3)
├── sample_ppt_watch_md/                 [+] apoE-FH/LabMeeting-261118.pptx (6.3)
├── sample_vault/                        [~] 회귀 테스트용 샘플 세트 tbg의 시드. Git 저장소가 아니다. 세 프로파일의 노트를 모두 담는다 (D-27, D-33)
├── sample_raw_data/                     make_sample_data.py [+], {raman,pl,iv,sim}/*.csv  [~] tbg 세트. 고정 시드로 만든다 (6.3)
├── sample_ppt_watch/                    make_sample_deck.py, TBG/LabMeeting-261006.pptx  [~] tbg 세트. 덱은 프로젝트 폴더 안에 둔다 (D-16). 스크립트는 backend를 import하므로 저장소 루트에서 python -m sample_ppt_watch.make_sample_deck으로 실행한다 (6.3)
├── docs/
│   ├── superpowers/specs/               [+] 이 명세: 개요 2026-12-06-lab-second-brain-web-design.md와 같은 이름의 폴더(01~07)
│   ├── requirements/{develop.md,schema.md}  [~] Step 6에 루트에서 옮긴다 (검토 필요)
│   ├── manual-checklist.md              [+] 6.1의 사람용 체크리스트
│   └── presentation/                    [+] outline.md, numbers.md, shots/*.png (10장)
├── data/                                [+] Git이 무시한다: vault/, user_profiles/, state/, e2e/
├── .venv/  .cache/                      [+] Git이 무시한다 (3장)
└── .github/workflows/ci.yml
```

- `develop.md`의 트리에서 없앤 파일은 없다. 의존성에서는 `python-frontmatter`와 `GitPython`을 뺀다(개요 5장).
- `backend/core/guardrails.py`는 `02` 3장의 정책 표, `EffectivePolicy`, `GuardrailViolationError`를 담는다. 볼트 파일을 쓰는 코드는 `vault_writer.py`, `git_manager.py`, `vault_state.py`와 `audit_log.py`(자기 파일 `.labsb/audit_log*.jsonl`만)에만 있다(D-03).
- 환경 파일의 템플릿은 `env.example`이고 `cp env.example .env`로 복사해 쓴다(개요 6장). 이름에 앞의 점이 없는 것은 이 작업 공간의 권한 설정이 `.env*` 경로의 쓰기를 막기 때문이다. `.gitignore`의 `.env.*`에 걸리지 않으므로 예외 줄을 두지 않는다.
- 공통 엔티티(D-06, `01` 8.4)의 템플릿 넷(`literature_import`, `literature`, `concept`, `project`의 `.knap.md`)은 세 내장 프로파일의 `templates/`에 바이트가 같은 파일로 들어 있다. `test_builtin_profiles_share_only_common_entities`(`01` 1.2)가 엔티티 정의와 템플릿 바이트가 같은지 확인한다.
- `.gitignore`의 항목: `.env`, `.env.*`, `.venv/`, `.cache/`, `/data/`, `node_modules/`, `frontend/dist/`, `__pycache__/`, `.pytest_cache/`, `.ruff_cache/`, `.DS_Store`, `.research/`, `.worktrees/`. `/data/`는 앞에 `/`를 붙여 저장소 루트의 `data/`에만 걸리게 한다. 앞의 `/`가 없으면 `backend/tests/data/`의 픽스처(5.3)까지 무시된다(D-27). `.worktrees/`는 단계 브랜치의 작업 트리를 두는 곳이다. 조사 폴더 `.research/`는 커밋하지 않고, 테스트가 쓰는 픽스처만 Step 2에서 `backend/tests/data/`로 복사한다.

## 2. 환경 변수

- `.env`의 경로 값은 **호스트 경로**다. compose는 그 값을 마운트 원본으로만 쓰고, 컨테이너 안에서 같은 이름의 변수는 이미지가 고정한 컨테이너 경로다.
- compose는 `env_file`을 쓰지 않고 `environment`에 적은 변수만 컨테이너에 넘긴다. `.env`에 다른 값이 있어도 컨테이너로 들어가지 않는다.
- 앱은 프로세스 환경만 읽는다. 로컬 실행(3장)에서는 변수가 없으면 아래 "로컬 기본값"을 쓰므로 `.env` 없이 샘플 데이터로 뜬다. 상대 경로는 저장소 루트 기준이고 설정 로더가 `~`를 펼친다. 표의 변수는 설정 로더(`backend/settings.py`의 `build_settings`)가 기동할 때 한 번 읽어 `Settings`로 넘기고, 아래 표의 "읽는 곳"은 그 값을 쓰는 곳이다. API 키는 `Settings`에 들어가지 않고 앱의 수명 주기가 시작될 때 `claude_client.py`의 함수가 환경에서 꺼낸다.
- 불리언은 `true`와 `false`만 받는다. 표에 없는 값은 기동 오류다. 설정 로더(`backend/settings.py`의 `build_settings`)는 잘못된 변수를 모두 모아 한 번에 알린다(`SettingsError`).
- 값의 앞뒤 공백은 지운다. 빈 값은 변수가 없는 것과 같아 기본값을 쓴다(compose는 표의 변수를 늘 넘기므로 `.env`에서 값을 비우면 기본값이 된다). 예외는 `ALLOWED_HOSTS`로, 변수가 있는데 비어 있으면 기동 오류다.

| 이름 | `.env` 기본값 / 로컬 기본값 | 컨테이너 안의 값 | 읽는 곳 | 필수 |
|---|---|---|---|---|
| `VAULT_PATH` | `./data/vault` | `/data/vault` | compose 마운트 원본, `backend/core/paths.py` | compose에서 필수(`.env`가 없으면 4.4의 오류) |
| `RAW_DATA_PATH` | `./sample_raw_data_md` | `/data/raw` | compose 마운트 원본(읽기 전용), `paths.py` | 아니오 |
| `PPT_WATCH_PATH` | `./sample_ppt_watch_md` | `/data/ppt_watch` | compose 마운트 원본(읽기 전용), `ppt_watcher.py` | 아니오 |
| `USER_PROFILES_PATH` | `./data/user_profiles` | `/data/user_profiles` | compose 마운트 원본, `profile_loader.py` | 아니오 |
| `STATE_PATH` | `.env`에 적지 않는다 / `./data/state` | `/data/state`(볼륨 `lsb_state`) | `vault_state.py`, 색인기, 워커(`02` 8.2) | 아니오 |
| `ANTHROPIC_API_KEY` | 빈 값 | `.env`의 값 | `claude_client.py`(읽은 뒤 환경에서 지운다, `04` 6장) | 아니오. 비면 Claude 기능이 꺼진다(D-19) |
| `CLAUDE_MODEL` | `claude-sonnet-5-5` | 같은 값 | `claude_client.py` | 아니오 |
| `ACTIVE_PROFILE` | `computational-sim` | 같은 값 | `.labsb/vault.yaml`을 처음 만들 때만(`01` 1.2) | 아니오 |
| `SEED_SAMPLE_VAULT` | `true` | 같은 값 | 첫 기동(`02` 8.3) | 아니오 |
| `SEED_SAMPLE_SET` | `md` | 같은 값 | 첫 기동에서 빈 볼트에 복사할 시드 폴더(`02` 8.3). 값은 `md`(`sample_vault_md/`) \| `tbg`(`sample_vault/`). 세트마다 그 노트가 쓰인 프로파일이 있고(`md`는 `computational-sim`, `tbg`는 세 내장 프로파일), `ACTIVE_PROFILE`이 다른 세트에만 적힌 내장 프로파일이면(`md`와 `evidence-lab` 등) 시드하지 않고 볼트는 `unavailable`(`seed_profile_mismatch`)이다 | 아니오 |
| `TZ` | `Asia/Seoul` | 같은 값 | `clock.py`, 자식 프로세스 환경(D-29) | 아니오 |
| `WATCH_MODE` | `auto` (검토 필요) | 같은 값 | 색인기, PPT 감시기. 값은 `auto` \| `poll` | 아니오 |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1,[::1]` | 같은 값 | `backend/api/security.py`, `mcp_server/mount.py` | 아니오 |
| `APP_PORT` | `8080` | 넘기지 않는다(안쪽은 항상 8080) | compose의 게시 포트. 로컬 실행에서는 설정 로더가 1~65535의 숫자인지만 검사하고 쓰지 않는다 | 아니오 |
| `PUID`, `PGID` | `1000`, `1000` | 넘기지 않는다 | compose의 `user` | 호스트 사용자가 1000이 아니면 필수 |
| `VAULT_HOST_PATH`, `RAW_DATA_HOST_PATH`, `PPT_WATCH_HOST_PATH`, `USER_PROFILES_HOST_PATH` | `.env`에 적지 않는다 / 없음 | 짝이 되는 `*_PATH`에 `.env`가 적은 문자열 그대로 | `GET /api/settings`의 `paths`(`05` 3.14), `GET /api/capabilities`의 `roots[].host_display`(D-13) | 아니오. compose가 채운다 |
| `LSB_CONTAINER_NAME` | `lab-second-brain` | 넘기지 않는다 | compose의 `container_name` | 아니오. 종단 테스트만 바꾼다 |

화면 표시용 호스트 경로 변수는 개요 6장의 넷(`VAULT_HOST_PATH`, `RAW_DATA_HOST_PATH`, `PPT_WATCH_HOST_PATH`, `USER_PROFILES_HOST_PATH`)이고 설정 화면이 네 경로를 모두 보여 준다(`05` 3.14, `06` 6.8). 값은 `.env`에 적은 문자열 그대로다. compose는 그 문자열을 고치지 않고 넘기며 상대 경로와 `~`는 마운트 원본에서만 절대 경로로 풀린다. 그래서 값이 상대 경로일 수 있고 화면은 받은 대로 보여 준다(D-13). 화면에 전체 경로가 나오게 하려면 실제 데이터의 경로를 `.env`에 절대 경로로 적는다(9.1). `*_HOST_PATH`가 없으면(로컬 실행) 해당 `*_PATH`의 절대 경로를 보여 준다. `WATCH_MODE`의 compose 기본값은 Step 5에서 Docker Desktop 바인드 마운트의 이벤트 전달을 재 본 뒤 확정한다. 어느 값이든 60초 대조가 기준이라(`02` 9.5) 변경을 놓치지는 않는다.

샘플 세트는 둘이다(D-33, 6.3). 기본값 넷(`RAW_DATA_PATH`, `PPT_WATCH_PATH`, `ACTIVE_PROFILE`, `SEED_SAMPLE_SET`)은 모두 기본 세트 `md`를 가리키고, 설정 로더(`backend/settings.py`), `docker-compose.yml`의 기본값, `env.example`이 같은 값을 쓴다. 넷은 한 묶음이라 함께 바꾼다. 회귀 테스트용 세트 `tbg`로 띄우려면 `.env`에 `SEED_SAMPLE_SET=tbg`, `ACTIVE_PROFILE=evidence-lab`, `RAW_DATA_PATH=./sample_raw_data`, `PPT_WATCH_PATH=./sample_ppt_watch`를 적고 빈 볼트 폴더로 띄운다. `SEED_SAMPLE_SET`과 `ACTIVE_PROFILE`은 첫 기동에만 쓰이므로 이미 만든 볼트에서는 바꿔도 노트가 바뀌지 않는다. 테스트는 기본값에 기대지 않고 `tbg` 세트의 네 값을 명시적으로 고정한다(백엔드 `conftest.py`는 5.2, 종단 테스트의 `e2e/compose.env`는 5.4, CI의 이미지 안 테스트는 8장). `SEED_SAMPLE_SET`의 값이 `md`, `tbg`가 아니면 기동 오류(`SettingsError`)다.

개발과 테스트에서만 쓰는 변수는 다음과 같다. `env.example`에는 넣지 않는다.

| 이름 | 값 | 쓰는 곳 |
|---|---|---|
| `LSB_DEV` | `1`이면 개발 모드다. `/api/docs`와 `/api/openapi.json`이 켜지고(`05` 2장) `Capabilities.dev`가 `true`다. `0`과 빈 값은 끔이고 다른 값은 기동 오류다 | 로컬 실행, `docker-compose.dev.yml` |
| `LSB_LIVE_CLAUDE` | `1`이고 `ANTHROPIC_API_KEY`가 있으면 `live` 테스트가 돈다(`04` 4장, 5.2) | 사용자가 직접 실행할 때 |
| `LSB_REQUIRE_SOFFICE` | `1`이면 `requires_soffice` 테스트가 도구 없음을 건너뛰지 않고 실패로 처리한다. 각 테스트가 `soffice`와 `pdftoppm`을 찾지 못했을 때 이 값을 본다 | Dockerfile의 `dev` 단계가 설정한다 |
| `VITE_API_PROXY_TARGET` | Vite 프록시의 대상. 기본 `http://127.0.0.1:8080` | `frontend/vite.config.ts` |
| `PLAYWRIGHT_BROWSERS_PATH` | `<저장소>/.cache/ms-playwright` | `e2e/conftest.py`가 설정한다 |
| `WATCHFILES_FORCE_POLLING` | `true`면 `uvicorn --reload`가 폴링으로 변경을 찾는다 | `docker-compose.dev.yml` |

`env.example`의 내용은 다음과 같다. `VAULT_PATH`를 포함해 위 표의 기본값을 그대로 담는다.

```dotenv
# Copy to .env and edit. Never commit .env.
# Path values are HOST paths. Relative paths are resolved from this folder.

# Required. Note vault folder; create it first. An empty folder is seeded with the sample vault.
VAULT_PATH=./data/vault
# Raw data and PPT watch folders are mounted read-only.
RAW_DATA_PATH=./sample_raw_data_md
PPT_WATCH_PATH=./sample_ppt_watch_md
USER_PROFILES_PATH=./data/user_profiles
# Optional. Leave empty to run without Claude features (link suggestions, Q&A).
ANTHROPIC_API_KEY=
CLAUDE_MODEL=claude-sonnet-5-5
# Used only when the vault is first created.
ACTIVE_PROFILE=computational-sim
SEED_SAMPLE_VAULT=true
# md | tbg. Sample notes an empty vault is seeded with: md = protein MD, tbg = graphene devices.
SEED_SAMPLE_SET=md
# Owner of files the container creates. Use the output of `id -u` and `id -g`.
PUID=1000
PGID=1000

TZ=Asia/Seoul
APP_PORT=8080
# auto | poll. Use poll if changes made outside the app show up late.
WATCH_MODE=auto
# Host names only, no ports. Keep 127.0.0.1 for the container health check.
ALLOWED_HOSTS=localhost,127.0.0.1,[::1]
```

## 3. 로컬 개발 환경 (D-26)

- 전역에 설치하는 것은 없다. Python 패키지는 저장소 루트의 `.venv/`, Node 패키지는 `backend/node_tools/node_modules/`와 `frontend/node_modules/`, Playwright 브라우저는 `.cache/ms-playwright/`에 둔다.
- 미리 있어야 하는 것은 `uv`, Node 24, `git`, Docker다. LibreOffice와 poppler는 로컬에 설치하지 않는다. 없으면 `ppt_render`가 거짓인 채로 텍스트만 가져오고(4.4), 렌더링은 이미지 안에서 검증한다(5.2).
- Python은 3.11로 고정한다. `uv venv --python 3.11`이 맞는 인터프리터를 찾거나 내려받는다.

| 파일 | 내용 |
|---|---|
| `backend/requirements.in` | `fastapi`, `uvicorn[standard]`, `pydantic`, `pydantic-settings`, `watchdog`, `pyyaml`, `python-pptx`, `numpy`, `scipy`, `matplotlib`, `anthropic>=2.17,<3`, `mcp>=2.3,<3`, `httpx2`, `python-multipart`, `jsonschema`, `tzdata` |
| `backend/requirements.txt` | 위 목록을 `uv pip compile`로 고정한 결과. 이미지와 `.venv`가 같은 파일로 설치한다 |
| `backend/requirements-dev.in` | `pytest`, `ruff`, `black`, `playwright`, `pytest-playwright` |
| `backend/requirements-dev.txt` | `-c backend/requirements.txt`로 실행 의존성과 버전을 맞춰 고정한 결과 |
| `pyproject.toml` | black 기본값(88자)과 같은 길이의 ruff, ruff 규칙 `E`, `F`, `I`, `UP`, `B`, `ANN`, `TID251`(banned-api: `datetime.datetime.now`, `datetime.datetime.today`, `datetime.date.today`. `clock.py`만 예외다, `02` 10.1), pytest의 `testpaths = ["backend/tests"]`, `pythonpath = ["."]`, `--strict-markers`, 마커 `requires_soffice`, `live`, `e2e`, `ui` |

D-26은 컴파일 결과 파일을 둘로 적었다. 개발 의존성의 입력 파일 `requirements-dev.in`은 이 문서가 더한 것이다. `pytest-asyncio`는 넣지 않는다(`04` 4장). `requirements-dev.txt`에는 `playwright` 1.65.3과 `pytest-playwright` 0.10.0이 이미 고정돼 있다. 브라우저 내려받기와 실행은 Step 5에서 처음 확인한다. `uv pip compile`은 이미 있는 출력 파일의 버전을 유지하므로, 버전을 올릴 때만 `--upgrade-package <이름>`을 준다.

```bash
# 1) Python 환경
uv venv --python 3.11
uv pip sync backend/requirements.txt backend/requirements-dev.txt
# 2) Node 도구와 프런트엔드 (설치 스크립트를 실행하지 않는다)
npm ci --ignore-scripts --prefix backend/node_tools
npm ci --ignore-scripts --prefix frontend
# 3) 실행. 터미널 두 개를 쓰고 브라우저는 http://localhost:5173 을 연다
mkdir -p data/vault data/user_profiles data/state
LSB_DEV=1 .venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8080 \
  --reload --reload-dir backend --reload-dir profiles --reload-dir config
npm --prefix frontend run dev
# 4) 검사
.venv/bin/ruff check . && .venv/bin/black --check .
.venv/bin/pytest backend/tests -rs
npm --prefix frontend run typecheck && npm --prefix frontend run lint && (cd frontend && npx prettier --check .)
npm --prefix frontend test && npm --prefix frontend run build
# 5) requirements*.in 을 고쳤을 때만
uv pip compile backend/requirements.in --python-version 3.11 -o backend/requirements.txt
uv pip compile backend/requirements-dev.in -c backend/requirements.txt \
  --python-version 3.11 -o backend/requirements-dev.txt
```

- 키나 다른 경로를 쓰려면 3)의 `uvicorn`에 `--env-file .env`를 붙인다. `.env`의 경로 값이 호스트 경로라 같은 파일을 compose와 로컬 실행이 함께 쓴다.
- Vite 개발 서버는 5173번 포트를 `strictPort`로 쓰고 `/api`, `/ws`(`ws: true`), `/mcp`를 `VITE_API_PROXY_TARGET`으로 넘긴다. `changeOrigin`은 켜지 않는다(`05` 2장).
- `knap`은 `backend/node_tools/package.json`과 `frontend/package.json`(`knap/codemirror`)에 같은 버전 0.6.0으로 고정하고, 올릴 때는 둘을 함께 올린다(D-23, `06` 1.1). 버전이 어긋나면 편집기의 강조와 서버 검증의 문법이 달라진다.
- 같은 볼트 폴더에 로컬 실행과 컨테이너를 동시에 띄우지 않는다. `instance.lock`은 상태 폴더에 있어(`02` 8.2) 상태 폴더가 다른 두 프로세스를 막지 못한다.

## 4. Docker

### 4.1 Dockerfile

기반 이미지는 Debian 배포판 이름까지 적어 고정하고 Python과 Node 단계가 같은 배포판을 쓴다. D-25가 고정한 태그 `python:3.11-slim-trixie`는 지금의 `python:3.11-slim`과 같은 이미지이고, `3.11-slim`이 다음 Debian으로 넘어가도 Node 단계와 배포판이 어긋나지 않는다.

| 단계 | 기반 | 하는 일 | 넘기는 것 |
|---|---|---|---|
| `frontend` | `node:24-trixie-slim` (`--platform=$BUILDPLATFORM`) | `frontend/package*.json` 복사 → `npm ci --ignore-scripts` → 소스 복사 → `npm run build`(`tsc --noEmit`과 `vite build`) | `frontend/dist/`. 배포 이미지의 `/app/frontend/dist/`가 된다 |
| `nodetools` | `node:24-trixie-slim` | `backend/node_tools/package*.json` 복사 → `npm ci --ignore-scripts`. `--omit=optional`은 주지 않는다(defuddle이 `linkedom`을 선택 의존성으로 둔다) | `node_modules/`와 `node` 실행 파일 하나. `npm`은 배포 이미지에 넣지 않는다 |
| `pydeps` | `python:3.11-slim-trixie` | `python -m venv /opt/venv` → `pip install --no-cache-dir --no-deps -r backend/requirements.txt` | `/opt/venv/` |
| `runtime` | `python:3.11-slim-trixie` | 아래 블록. 앞 단계의 산출물과 `backend/`(`tests/` 포함), `profiles/`, `config/`, 두 시드 폴더 `sample_vault/`(`tbg`)와 `sample_vault_md/`(`md`)를 `/app` 아래 같은 이름으로 복사한다. 원본과 PPT 샘플 폴더 넷(`sample_raw_data/`, `sample_ppt_watch/`, `sample_raw_data_md/`, `sample_ppt_watch_md/`), `env.example`, `pyproject.toml`은 넣지 않는다. 샘플 원본과 덱은 compose가 읽기 전용으로 마운트한다(4.2) | 배포 이미지 |
| `dev` | `runtime` | root로 `requirements-dev.txt`를 `/opt/venv`에 더 설치하고(`--no-deps`), pytest의 마커·`testpaths`·`pythonpath`가 있는 `pyproject.toml`을 `/app`에 복사하고, `LSB_REQUIRE_SOFFICE=1`을 설정한 뒤 사용자를 1000:1000으로 되돌린다 | `docker-compose.dev.yml`과 CI만 쓴다 |

```dockerfile
FROM python:3.11-slim-trixie AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends \
      git tini tzdata libreoffice-impress-nogui poppler-utils fontconfig \
      fonts-noto-cjk fonts-liberation fonts-crosextra-carlito fonts-crosextra-caladea \
 && rm -rf /var/lib/apt/lists/* && fc-cache -f \
 && git config --system --add safe.directory /data/vault \
 && groupadd -g 1000 labsb && useradd -u 1000 -g 1000 -M -d /data/state/home labsb \
 && mkdir -p /data/vault /data/raw /data/ppt_watch /data/user_profiles /data/state \
 && chmod 1777 /data/state
ENV VAULT_PATH=/data/vault RAW_DATA_PATH=/data/raw PPT_WATCH_PATH=/data/ppt_watch \
    USER_PROFILES_PATH=/data/user_profiles STATE_PATH=/data/state HOME=/data/state/home \
    PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
USER 1000:1000
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --start-interval=1s --retries=3 CMD ["python", "-c", \
  "import urllib.request as u; u.urlopen('http://127.0.0.1:8080/api/health', timeout=3)"]
ENTRYPOINT ["tini", "--"]
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8080"]
```

- **Node**: `nodetools` 단계의 `node`와 `node_modules/`를 `/usr/local/bin/node`, `/app/backend/node_tools/node_modules/`로 복사한다.
- **글꼴**: 한글은 `fonts-noto-cjk`, 발표자료에 흔한 서양 글꼴의 대체는 `fonts-liberation`, `fonts-crosextra-carlito`, `fonts-crosextra-caladea`다. `fonts-nanum`으로 바꾸면 약 56 MB가 줄지만 한자와 일본어 글자가 빠진다. (검토 필요)
- **git 설정**: 시스템 `safe.directory`는 사람이 `docker exec`로 `git -C /data/vault log`를 볼 때를 위한 것이다. 앱의 git 호출은 호출마다 자기 설정을 넘긴다(`02` 7.1).
- **사용자**: 기본 사용자는 1000:1000이고 compose가 `PUID:PGID`로 덮어쓴다. `/app`은 누구나 읽을 수 있고 `/data/state`는 모드 1777이라 어떤 uid로도 뜬다.
- **프로세스**: `tini`가 PID 1이다. `uvicorn`은 워커 프로세스 하나로 띄운다(`--workers`를 주지 않는다). 컨테이너 안에서는 `0.0.0.0`에 묶고 바깥 공개는 compose의 `127.0.0.1` 게시로 막는다(D-01).
- **키**: API 키를 `ARG`나 `ENV`로 두지 않는다. `.dockerignore`의 항목은 `.git`, `.env`, `.env.*`, `**/.env`, `**/.env.*`, `.venv`, `.cache`, `data`, `**/node_modules`, `frontend/dist`, `**/__pycache__`, `**/*.pyc`, `.pytest_cache`, `.ruff_cache`, `.research`, `.worktrees`, `.claude`, `docs`, `e2e`, `sample_raw_data`, `sample_ppt_watch`, `sample_raw_data_md`, `sample_ppt_watch_md`, `**/.DS_Store`다. 환경 파일은 루트뿐 아니라 하위 폴더의 것(`**/.env`, `**/.env.*`)도 뺀다. `COPY frontend/`와 `COPY backend/`는 폴더를 통째로 복사하고, Vite는 `frontend/.env*`의 값을 번들에 넣기 때문이다.
- **이미지 안의 테스트**: `dev` 이미지에는 `sample_raw_data/`, `sample_ppt_watch/`, `sample_raw_data_md/`, `sample_ppt_watch_md/`, `env.example`이 없다(`.dockerignore`). 테스트는 `tbg` 세트를 고정하지만(5.2) `md` 세트를 따로 검사하는 모듈도 있으므로, 이미지 안의 테스트에는 두 세트의 원본·PPT 폴더 넷과 `env.example`이 필요하다. 그래서 이 파일을 읽는 테스트는 이미지만으로는 통과하지 않고, `sample_ppt_watch.make_sample_deck`을 import하는 테스트 모듈 넷(`test_ppt_watcher.py`, `test_seed_first_tick.py`, `test_sample_data.py`, 그리고 `test_seed_first_tick.py`를 import하는 `test_vault_writes_only_through_writer.py`)과 `sample_ppt_watch_md`를 import하는 둘(`test_sample_data_md.py`, `test_seed_first_tick_md.py`)은 수집 단계에서 실패한다. `test_seed_first_tick_md.py`의 `requires_soffice` 테스트는 `sample_raw_data_md/`와 `sample_ppt_watch_md/`의 덱을 실제로 렌더링한다. 이미지 안의 테스트는 이미지를 바꾸지 않고, 저장소의 이 다섯 경로를 `/app` 아래 같은 이름으로 읽기 전용 마운트해서 돌린다. 저장소 전체를 마운트하지 않는 것은 이미지에 든 코드, Node 도구, 프런트엔드를 그대로 검사하기 위해서다(저장소를 마운트하면 체크아웃의 코드가 돌고, 실제 `knap`을 쓰는 테스트 때문에 호스트에 `backend/node_tools/node_modules`가 있어야 한다). 명령은 `Dockerfile`의 `dev` 단계 주석에 적은 것이고, 이미지 이름은 `docker-compose.dev.yml`로 빌드한 `lab-second-brain-web:dev`다. `/app`은 uid 1000이 쓸 수 없으므로 `-p no:cacheprovider`로 pytest 캐시를 끈다. 이 명령은 `LSB_REQUIRE_SOFFICE=1` 아래에서 건너뜀 없이 통과해야 한다(7장, 8장).

  ```bash
  docker compose -f docker-compose.yml -f docker-compose.dev.yml build app
  docker run --rm --network none \
    -v "$PWD/sample_raw_data:/app/sample_raw_data:ro" \
    -v "$PWD/sample_ppt_watch:/app/sample_ppt_watch:ro" \
    -v "$PWD/sample_raw_data_md:/app/sample_raw_data_md:ro" \
    -v "$PWD/sample_ppt_watch_md:/app/sample_ppt_watch_md:ro" \
    -v "$PWD/env.example:/app/env.example:ro" \
    lab-second-brain-web:dev pytest backend/tests -m requires_soffice -p no:cacheprovider -rs
  ```

- **건강 검사**: `HEALTHCHECK`의 `--start-interval=1s`는 시작 유예 30초 동안 1초마다 검사하게 한다(Docker Engine 25 이상. 그보다 낮은 엔진은 이 옵션을 무시하고 30초마다 검사한다). 그래서 `docker compose up --wait`는 `/api/health`가 답하는 대로 끝나고 첫 30초 간격을 기다리지 않는다. 빌드한 이미지의 `docker image inspect`에서 `StartInterval`이 1초로 보인다.
- **바이트 코드**: 기반 이미지가 표준 라이브러리의 `.pyc`를 지우고 이미지는 `PYTHONDONTWRITEBYTECODE=1`이며 분석 플러그인의 자식 프로세스는 `-B`로 뜬다(`03` 3.3). 그래서 플러그인 자식은 뜰 때마다 표준 라이브러리를 다시 컴파일한다. 이미지 빌드에서 표준 라이브러리를 미리 컴파일하지 않는다.

arm64(Apple Silicon, Docker Desktop)에서 이 Dockerfile을 빌드해 잰 값은 다음과 같다. 빈 캐시에서 `docker compose build`가 약 76초 걸렸다(2026-12-06, Docker Desktop 29.9.3, CPU 8개. 기반 이미지, Debian 패키지 184 MB, npm과 PyPI 패키지를 내려받는다. apt 설치 46초, `pip install` 42초가 병렬로 돈다). `backend/`만 바꾼 재빌드는 약 5초다. 배포 이미지는 풀린 층의 합이 약 1.41 GB이고, `docker image ls`는 압축된 층까지 더해 1.9 GB, 압축 크기 482 MB로 보인다. 큰 층은 apt 층 577 MB(LibreOffice 195 MB, Noto CJK 90 MB 포함), `/opt/venv` 509 MB, `node` 실행 파일 123 MB다. `dev` 이미지는 `docker image ls`에서 2.19 GB, 압축 크기 555 MB다. 이미지 안의 도구는 Python 3.11.18, Node 24.23.0, git 2.47.3, LibreOffice 26.8.3, `pdftoppm` 25.03.0이다. Debian은 LibreOffice의 보안 수정을 새 상위 버전으로 내보내므로(`trixie-security`) 기반 태그를 고정해도 다시 빌드하면 LibreOffice 버전이 바뀔 수 있다. 확인 항목과 결과는 다음과 같다. 재지 않은 항목은 결과 칸에 그렇다고 적고, 누가 재는지와 그때까지의 기본값을 함께 적는다.

| 항목 | 확인 방법 | 결과 |
|---|---|---|
| 이미지가 arm64와 amd64에서 빌드된다 | 로컬(Apple Silicon)과 CI(amd64)의 `docker compose build` | arm64는 빌드된다. amd64는 아직 빌드하지도 재지도 않았다. amd64 빌드는 CI의 `docker` 작업(`ubuntu-latest`, 8장)이 `main`으로의 push와 pull request마다 하고, 그 이미지로 이미지 안 테스트와 종단 테스트를 돌린다. 첫 CI 실행이 통과하기 전까지 확인된 플랫폼은 arm64뿐이고 amd64의 빌드 시간과 이미지 크기는 적지 않는다 |
| `soffice` 변환 명령과 `ExportHiddenSlides` 옵션(`03` 4장)이 Debian 패키지에서 동작한다 | 이미지 안의 `pytest -m requires_soffice` | 동작한다. 숨김 슬라이드가 PDF의 쪽으로 나와 쪽 수가 `python-pptx`의 슬라이드 수와 같다. 6장짜리 샘플 덱의 변환에 컨테이너 메모리가 70 MiB 넘게 들지 않았다 |
| 패키지된 poppler의 `pdftoppm` 출력 파일이 D-16의 이름(`slide-07.png`, 100번째부터 `slide-100.png`)으로 바뀐다 | 같은 테스트 | `pdftoppm`의 자릿수는 쪽 수에 따라 달라진다(6쪽은 `page-1.png`…`page-6.png`, 12쪽은 `page-01.png`…`page-12.png`). 앱이 번호를 읽어 `slide-NN.png`로 바꾸고 `test_real_render_twelve_pages_are_renamed_from_padded_names`가 확인한다 |
| 한글 슬라이드가 대체 글꼴 없이 그려진다 | `fc-list :lang=ko`가 비어 있지 않다(자동), 눈으로 확인(6.1) | `fc-list :lang=ko`가 30줄이고 `sans-serif:lang=ko`는 Noto Sans CJK KR로 풀린다. 샘플 덱의 한글 슬라이드가 빈 상자 없이 그려진다. 덱에 언어 지정이 없으면 LibreOffice가 Noto CJK의 SC 글꼴을 고르지만 한글 글자 모양은 같다. Calibri는 Carlito, Arial은 Liberation Sans로 대체되어 줄바꿈과 간격이 PowerPoint와 다를 수 있다 |
| `passwd`에 없는 uid(`PUID`가 1000이 아닐 때)로 `soffice`, `git`, 플러그인 실행기가 동작한다 | `PUID=1234`로 띄운 종단 테스트 1회 | uid 12345:12345로 `soffice`, `pdftoppm`, `git`, `node`, `knap`이 동작한다. 종단 테스트는 `PUID`, `PGID`를 호스트 사용자의 값으로 띄우므로(5.4), 그 값이 1000이 아닌 호스트(macOS 등)에서는 ④와 시드의 자동 분석이 플러그인 실행기를 `passwd`에 없는 uid로 돌린다 |
| 바인드 마운트에서 파일 이벤트가 전달되는지와 `poll`의 CPU 비용 | macOS의 Docker Desktop에서 재고 `WATCH_MODE` 기본값을 확정한다 | 재지 않았다. 재는 일은 사람이 macOS의 Docker Desktop에서 한다. CI의 Linux 러너는 macOS의 바인드 마운트를 재현하지 못하고, 종단 테스트는 파일 이벤트에 기대지 않는다(5.4). 그때까지 기본값은 `auto`다. 색인기와 PPT 수집기는 네이티브 감시기를 쓰고 시작에 실패하면 `poll`로 내려가며, 이벤트가 오지 않아도 볼트와 PPT 폴더 모두 60초 주기 대조가 변경을 찾는다(`02` 9.5, `03` 4.1). 앱 밖의 변경이 늦게 보이면 `WATCH_MODE=poll`로 바꾼다(9.1의 문제 해결) |
| `create_host_path: false`가 Docker Desktop에서 없는 폴더를 오류로 알린다 | 없는 `VAULT_PATH`로 `docker compose up` | 알린다. `bind source path does not exist: /host_mnt/…`로 멈추고 컨테이너를 만들지 않는다. 이름 있는 볼륨 `lab-second-brain_lsb_state`는 오류 전에 만들어져 남는다 |

### 4.2 `docker-compose.yml`

```yaml
name: lab-second-brain
services:
  app:
    build: {context: ., target: runtime}
    image: lab-second-brain-web:local
    container_name: ${LSB_CONTAINER_NAME:-lab-second-brain}
    user: "${PUID:-1000}:${PGID:-1000}"
    ports: ["127.0.0.1:${APP_PORT:-8080}:8080"]
    environment:
      ANTHROPIC_API_KEY: ${ANTHROPIC_API_KEY:-}
      CLAUDE_MODEL: ${CLAUDE_MODEL:-claude-sonnet-5-5}
      ACTIVE_PROFILE: ${ACTIVE_PROFILE:-computational-sim}
      SEED_SAMPLE_VAULT: ${SEED_SAMPLE_VAULT:-true}
      SEED_SAMPLE_SET: ${SEED_SAMPLE_SET:-md}
      TZ: ${TZ:-Asia/Seoul}
      WATCH_MODE: ${WATCH_MODE:-auto}
      ALLOWED_HOSTS: "${ALLOWED_HOSTS:-localhost,127.0.0.1,[::1]}"
      VAULT_HOST_PATH: ${VAULT_PATH:-}
      RAW_DATA_HOST_PATH: ${RAW_DATA_PATH:-./sample_raw_data_md}
      PPT_WATCH_HOST_PATH: ${PPT_WATCH_PATH:-./sample_ppt_watch_md}
      USER_PROFILES_HOST_PATH: ${USER_PROFILES_PATH:-./data/user_profiles}
    volumes:
      - {type: bind, source: "${VAULT_PATH:?Set VAULT_PATH in .env (see env.example)}", target: /data/vault, bind: {create_host_path: false}}
      - {type: bind, source: "${USER_PROFILES_PATH:-./data/user_profiles}", target: /data/user_profiles, bind: {create_host_path: false}}
      - {type: bind, source: "${RAW_DATA_PATH:-./sample_raw_data_md}", target: /data/raw, read_only: true, bind: {create_host_path: false}}
      - {type: bind, source: "${PPT_WATCH_PATH:-./sample_ppt_watch_md}", target: /data/ppt_watch, read_only: true, bind: {create_host_path: false}}
      - lsb_state:/data/state
    restart: unless-stopped
    stop_grace_period: 30s
volumes:
  lsb_state:
```

- 이 내용은 `docker compose config`(Compose v5.7.0)로 해석을 확인했다. 마운트 원본에서는 `~`, 한글, 공백이 든 경로가 절대 경로로 풀리고, `*_HOST_PATH`에는 `.env`의 문자열이 그대로 들어가며, 게시 주소가 `host_ip: 127.0.0.1`로 나온다. 컨테이너를 띄우면 uid 1000으로 시작하고, `/data/raw`와 `/data/ppt_watch`는 읽기 전용, `/data/vault`와 `/data/user_profiles`는 쓰기 가능으로 붙으며, `*_HOST_PATH`와 `ALLOWED_HOSTS`가 고쳐지지 않고 컨테이너에 들어간다. 새 `lsb_state` 볼륨은 이미지의 `/data/state` 모드(1777)를 물려받아 어떤 uid로도 쓸 수 있다. `VAULT_HOST_PATH`는 `${VAULT_PATH:-}`로 적는다. 값이 없을 때의 검사는 볼트 마운트의 `${VAULT_PATH:?…}` 한 곳이 맡고, 여기까지 `${VAULT_PATH}`로 적으면 그 오류 앞에 "variable is not set" 경고가 하나 더 나온다(4.4). 앱이 `healthy`가 되기를 기다리는 `docker compose up -d --wait`는 종단 테스트의 픽스처가 매번 쓰고(5.4), 저장 직후의 `docker compose down`이 그 편집을 `[human]` 커밋으로 남기는지는 6.2의 P9가 확인한다.
- 샘플 세트를 고르는 값(`SEED_SAMPLE_SET`, `ACTIVE_PROFILE`, 두 마운트 원본)의 기본값은 모두 `md` 세트다(2장). 이미지에는 두 시드 폴더가 모두 들어 있어(4.1) `SEED_SAMPLE_SET`만으로 시드를 고르고, 원본과 PPT 샘플은 마운트 원본으로 고른다. 종단 테스트는 `e2e/compose.env`로 네 값을 `tbg` 세트로 덮어쓴다(5.4).
- 컨테이너 이름의 기본값 `lab-second-brain`은 `04` 5.5의 stdio 연결 명령이 쓰는 이름이다. 프로젝트 이름도 `name`으로 고정해 저장소 폴더 이름이 달라도 상태 볼륨이 `lab-second-brain_lsb_state`로 같다.
- 건강 검사는 이미지의 `HEALTHCHECK`를 쓴다. `docker compose up -d --wait`가 이것으로 준비를 기다린다. `stop_grace_period`는 종료 때 워커가 기다리는 20초(`03` 1.3)와 `[human]` 종료 커밋(`02` 7.3)이 Docker의 기본 10초에 잘리지 않게 30초로 둔다(D-25). 기다림은 작업 감독자의 20초, 버린 작업의 자식 프로세스 그룹을 끝내는 2초, 종료 커밋이 배치 잠금을 기다리는 3초로 모두 25초이고 나머지는 커밋 한 번이다. 3초 뒤에도 버린 작업이 잠금을 쥐고 있으면 종료 커밋을 건너뛰고, 편집은 작업 트리에 남아 다음 기동 뒤에 커밋된다(D-25). 종료한 컨테이너의 종료 코드는 143이다. `uvicorn`이 정리를 마친 뒤 받은 SIGTERM을 다시 일으키기 때문이고, 로그는 `Application shutdown complete.`로 끝난다.
- `docker compose config`의 출력에는 API 키가 그대로 나온다. README의 문제 해결 절에 출력을 공유하지 말라고 적는다.

### 4.3 `docker-compose.dev.yml`

`docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build`로 쓰고 브라우저는 `http://localhost:5173`을 연다. 로컬에 Python과 Node를 두지 않고 개발할 때의 경로이며, 기본 개발 경로는 3장이다.

```yaml
services:
  app:
    build: {target: dev}
    image: lab-second-brain-web:dev
    command: ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8080",
              "--reload", "--reload-dir", "/app/backend", "--reload-dir", "/app/profiles", "--reload-dir", "/app/config"]
    environment:
      LSB_DEV: "1"
      WATCHFILES_FORCE_POLLING: ${WATCHFILES_FORCE_POLLING:-}
    volumes:
      - ./backend:/app/backend
      - ./profiles:/app/profiles
      - ./config:/app/config
      - ./sample_vault:/app/sample_vault:ro
      - ./sample_vault_md:/app/sample_vault_md:ro
      - lsb_node_tools:/app/backend/node_tools/node_modules
  web:
    image: node:24-trixie-slim
    working_dir: /app/frontend
    command: ["sh", "-c", "npm ci --ignore-scripts && npm run dev -- --host 0.0.0.0 --port 5173 --strictPort"]
    environment:
      VITE_API_PROXY_TARGET: http://app:8080
    ports: ["127.0.0.1:5173:5173"]
    volumes:
      - ./frontend:/app/frontend
      - lsb_web_node_modules:/app/frontend/node_modules
    depends_on: [app]
volumes:
  lsb_web_node_modules:
  lsb_node_tools:
```

`app`의 포트는 바꾸지 않으므로 `ports: !override`가 필요 없다. `app`의 이미지 이름을 `lab-second-brain-web:dev`로 따로 두어, `dev` 단계의 빌드가 `docker compose up`이 다시 빌드하지 않고 쓰는 배포 이미지 `lab-second-brain-web:local`을 덮어쓰지 않게 한다. `./backend` 마운트가 이미지의 `backend/node_tools/node_modules`를 가리므로 그 경로에 이름 있는 볼륨 `lsb_node_tools`를 겹친다. 빈 볼륨은 처음 붙을 때 이미지의 내용으로 채워지므로 호스트에 Node가 없어도 되고 호스트에서 `npm ci`를 하지 않아도 된다. `backend/node_tools/package-lock.json`을 바꾼 뒤에는 이미지를 다시 빌드하고 `docker volume rm lab-second-brain_lsb_node_tools`로 볼륨을 지운다.

### 4.4 기동 실패와 도구 능력 보고

| 상황 | 결과 |
|---|---|
| `.env`가 없거나 `VAULT_PATH`가 비어 있다 | `docker compose up`이 `required variable VAULT_PATH is missing a value: Set VAULT_PATH in .env (see env.example)`로 멈춘다. 다른 경고는 나오지 않는다(`VAULT_HOST_PATH`는 `${VAULT_PATH:-}`, 4.2) |
| 마운트 원본 폴더가 없다 | Docker가 그 경로를 적은 오류를 내고 컨테이너를 만들지 않는다. 잘못 적은 경로에 빈 볼트가 생겨 샘플이 복사되는 일을 막는다 |
| 볼트 폴더를 컨테이너 사용자가 쓸 수 없다 | 앱은 뜨고 볼트 상태가 `unavailable`이다(`02` 8.3). `PUID`, `PGID`를 맞춘다 |
| 볼트 폴더가 비어 있다 / 다른 노트가 들어 있다 | 시드 복사 / `adoption_required`(`02` 8.3). 이미 Git 저장소인 폴더는 작업 트리가 깨끗해야 편입되고 아니면 409 `adoption_dirty_worktree`다(`02` 7.2). 저장소 설정에 명령을 실행하게 하는 키가 있으면 409 `adoption_unsafe_git_config`로 편입하지 않는다(`02` 7.1, 7.2) |

렌더링 도구나 Node 도구가 없어도 앱은 뜬다. 기동할 때 한 번 판정한 결과(`03` 1.4)를 세 곳에 낸다: 로그 한 줄, `GET /api/capabilities`의 `tools`, 설정 화면(`06`). 로그 줄은 로거 `backend.main`이 INFO로 한 번 쓰는 `capabilities knap=<bool> clip_bridge=<bool> ppt_render=<bool>`이고 `<bool>`은 소문자 `true`·`false`다. 거짓인 항목이 있으면 그 이유를 knap, clip_bridge, ppt_render 순서로 괄호 안에 붙인다(예: `capabilities knap=true clip_bridge=true ppt_render=false (ppt_render: not_installed)`). 만드는 곳은 `ToolCapabilities.log_line()`이다.

| 항목 | 거짓일 때 사용자가 보는 것 |
|---|---|
| `ppt_render` | PPT는 텍스트만 가져오고 가져오기 노트가 `slides_rendered: false`다(D-16). 슬라이드 그림 자리에 이유를 적는다. 도구가 생긴 뒤 `POST /api/ppt/rescan`으로 다시 만든다 |
| `knap` | Quick-Capture, 일괄 가져오기, 템플릿 검증이 503 `knap_unavailable`이다. 노트를 코어 템플릿으로 만드는 PPT 가져오기와 주간 점검도 `knap_unavailable`로 실패한다 |
| `clip_bridge` | 웹 클리퍼가 503 `bridge_unavailable`이다 |

배포 이미지에서는 셋 다 참이어야 하고 종단 테스트가 이를 단언한다(6.2 P1). 로컬 실행에서 `ppt_render`가 거짓인 것은 정상이다.

## 5. 테스트 전략 (D-28)

### 5.1 계층

| 계층 | 실행 | 다루는 것 | 바깥 의존 |
|---|---|---|---|
| 1a 백엔드 | `pytest backend/tests` | 노트 모델과 패처, 정책 표, `VaultWriter`, Git 스냅샷과 롤백, 색인과 뷰, 프로파일 검증, 워커, API(ASGI 전송으로 앱을 직접 호출), MCP 도구 | 진짜 `git`, 진짜 `knap` CLI, 진짜 클립 브리지. Claude는 모의 전송 |
| 1b 프런트엔드 | `npm test`(vitest, jsdom) | OFM 렌더링, 위키링크 해석, 캔버스 매핑, 표, 편집기 상태, API 클라이언트(`06`) | 없음 |
| 2 API 종단 | `.venv/bin/pytest e2e -m e2e -rs` | 빌드한 이미지를 compose로 띄워 여섯 시나리오와 패키징 검사(6장) | Docker. 키 없음 |
| 3 화면 스모크 | `.venv/bin/pytest e2e -m ui -rs` | 같은 컨테이너에 헤드리스 Chromium으로 접속해 DOM을 단언하고 화면을 캡처한다 | Docker, Playwright |
| 4 사람 | `docs/manual-checklist.md` | 눈으로 봐야 하는 것(6.1의 넷째 열) | 브라우저. 선택으로 API 키 |

### 5.2 계층 1의 규칙

- 테스트 이름은 `test_<상황>_<기대결과>`다. 각 테스트의 목록은 그 기능을 소유한 문서에 있고 여기서는 실행 조건만 정한다. 조건은 `backend/tests/conftest.py`의 픽스처가 만든다. autouse 픽스처 넷이 네트워크를 막고(`04` 4장의 소켓 차단), `TZ`를 `Asia/Seoul`로 두고 API 키 변수를 지우며, 자식 프로세스의 HOME을 임시 폴더로 돌리고(`configure_tool_home()`, `03` 1.4), 시계를 `frozen_clock`으로 고정한다(2026-10-06 09:00 KST. `advance()`와 `set()`으로 옮긴다, `02` 10.1). 볼트와 상태 폴더는 `tmp_path` 아래의 빈 폴더를 주는 `vault_dir`, `state_dir` 픽스처다.
- **앱을 띄우는 픽스처**: `app_settings`는 빈 `vault_dir`(첫 기동이 시드를 복사한다), `state_dir`, 빈 `user_profiles_dir`과 함께 저장소의 `sample_raw_data/`, `sample_ppt_watch/`를 원본과 PPT 루트로 쓰고 `WATCH_MODE=poll`인 설정이다. 앱의 기본 샘플 세트는 `md`지만 테스트는 회귀용 `tbg` 세트를 고정한다. 설정을 만드는 `app_environ()`이 `SEED_SAMPLE_SET=tbg`, `ACTIVE_PROFILE=evidence-lab`과 위 두 경로를 늘 명시하므로 기본값이 바뀌어도 테스트의 시드와 활성 프로파일은 바뀌지 않는다(2장). `app_ctx`는 색인이 준비된 `AppContext`, `api_client`는 `create_app(app_settings)`를 수명 주기와 함께 띄운 클라이언트이고 같은 출처의 브라우저 헤더(`Origin`, `X-LSB-Request`)를 보낸다. `create_app`은 설치 목록을 받지 않으면 경로 설치 함수와 서비스 설치 함수를 하나도 실행하지 않는다. 기본 목록 `DEFAULT_ROUTE_INSTALLERS`, `DEFAULT_SERVICE_INSTALLERS`는 `uvicorn`이 서빙하는 모듈 수준의 `backend.main:app`만 쓴다. 서비스가 필요한 테스트는 `open_api_client(create_app(app_settings, service_installers=[...]))`로 필요한 것만 넣고, 앱 전체가 필요한 테스트(`test_seed_first_tick.py`)는 기본 목록을 넘긴다. 모든 워커가 붙은 앱은 종료 때마다 작업 감독자의 대기 시간을 써서, 기본 목록을 기본값으로 두면 테스트가 크게 느려진다.
- **진짜 도구 테스트**: `knap_runner.py`의 테스트는 `backend/node_tools/node_modules/.bin/knap`을, 클리퍼의 테스트는 `node backend/node_tools/clip-bridge.mjs`를 실제로 실행한다. 도구가 없으면 건너뛰지 않고 실패한다. 설치 명령은 3장 2)다.
- **LibreOffice가 없을 때 건너뛰는 것**: `requires_soffice` 마커가 붙은 테스트뿐이다. 실제 `soffice`와 `pdftoppm`으로 샘플 덱을 그려 숨김 슬라이드를 포함한 슬라이드마다 PNG 하나가 생기는지(`test_real_render_writes_one_png_per_slide_including_hidden`), `python-pptx`로 만든 12장짜리 임시 덱에서 `pdftoppm`이 자릿수를 채운 출력 이름이 `slide-NN.png`로 바뀌는지(`test_real_render_twelve_pages_are_renamed_from_padded_names`), 시드 볼트의 첫 틱이 PNG를 쓰는지(`test_seed_first_tick_with_slide_rendering_writes_one_png_per_slide`)가 여기에 든다. 첫째와 셋째는 커밋된 `sample_ppt_watch/TBG/LabMeeting-261006.pptx`를 쓰고, 테스트 모듈이 `sample_ppt_watch.make_sample_deck`을 import한다(4.1의 이미지 안의 테스트). 텍스트 추출, 해시, 가져오기 노트 생성, `slides_rendered: false` 경로는 도구 없이 돈다. 이미지 안에서는 건너뜀이 0건이어야 하며 `dev` 이미지의 `LSB_REQUIRE_SOFFICE=1`이 건너뜀을 실패로 바꾼다. 그 밖의 건너뜀은 파일 시스템의 성질에 따른 것(NFC와 NFD 이름을 같게 보는 파일 시스템, 대소문자를 가리는 임시 폴더, root로 실행해 폴더 권한이 무시될 때)뿐이다.
- **볼트 쓰기 금지 테스트(D-03)**: `test_vault_writes_only_through_writer.py`를 계층 1a에서 항상 돌린다. 검사는 둘이다. 정적 검사 `test_vault_writes_only_through_writer`는 `backend/` 아래 모든 모듈(테스트와 `node_tools` 제외)의 구문 트리에서 볼트 루트에서 나온 경로를 쓰기로 열거나 옮기거나 지우는 코드를 찾고, 허용 모듈 넷(`vault_writer.py`, `git_manager.py`, `vault_state.py`, `audit_log.py`. 목록은 `ALLOWED_WRITERS`) 밖에서 나오면 실패한다. 실행 중 검사는 `sys.addaudithook` 아래에서 볼트 안의 쓰기를 가장 안쪽의 앱 모듈로 돌려 세며 두 시나리오를 돈다: `VaultWriter`의 쓰기 경로를 한 번씩 쓰는 시나리오(`test_writer_scenario_touches_vault_only_from_allowed_modules`)와, 기본 설치 목록으로 띄운 앱이 시드를 복사하고 모든 워커의 첫 틱(PPT 가져오기, 지식 동기화, 플러그인 분석 두 건, 주간 점검)을 끝내는 시나리오(`test_seed_first_tick_touches_vault_only_from_allowed_modules`)다. 새 모듈은 정적 검사가 저절로 덮는다. 새 워커는 기본 설치 목록에 들어가면 첫 틱 시나리오에 들어가고, 첫 틱에 일하지 않는 워커나 새 변경 경로를 더하는 변경은 실행 중 검사의 시나리오에 그 호출을 더해야 병합한다.
- **프로파일과 템플릿**: 내장 프로파일 3종이 `01` 1.2의 두 단계 검증을 통과하고, 공통 엔티티의 정의와 템플릿이 세 프로파일에서 같으며(`test_builtin_profiles_share_only_common_entities`, 1장), `profiles/`와 `backend/core_templates/`(다섯 개, 1장)의 모든 템플릿이 `knap validate`를 통과하고, 템플릿에 `"now" | date`가 없다(`03` 2.1). `profile_loader.py`가 없는 Step 1에서는 `test_builtin_profiles_static.py`가 YAML과 선언만으로 볼 수 있는 규칙을 검사한다.
- **샘플 데이터**: `backend/tests/test_sample_data.py`가 6.3의 계약을 검사한다(단계별 범위는 6.3). `live` 테스트(`backend/tests/live/test_claude_live.py`, `04` 4장)는 `LSB_LIVE_CLAUDE=1`과 `ANTHROPIC_API_KEY`가 있을 때만 돌고 CI에서는 돌지 않는다. `conftest.py`는 `ANTHROPIC_AUTH_TOKEN`만 있어도 이 테스트를 통과시키지만, 앱은 그 변수를 쓰지 않으므로 테스트의 서비스 픽스처가 `ANTHROPIC_API_KEY`가 비었으면 건너뛴다. 사람이 손으로 `LSB_LIVE_CLAUDE=1 .venv/bin/pytest backend/tests/live -rs`로 돌린다. 이 테스트의 검사 함수는 `live/claude_live_cases.py`에 있고 `test_claude_live_helpers.py`가 모의 전송으로 네트워크 없이 돌린다.

### 5.3 pytest와 vitest가 함께 쓰는 적합성 벡터

파일은 한 벌이고 조사 폴더의 픽스처를 이름을 바꾸지 않고 옮긴 것이다. 위치와 이름은 이 표가 정하고 `05`와 `06`은 이 이름을 그대로 쓴다. vitest는 `frontend/src/test/shared.ts`의 `loadShared(rel)`로 `../backend/tests/data/`의 같은 파일을 읽는다(`06` 10.3). 복사본을 두지 않는다.

| 파일 | 내용 | pytest가 검사하는 것 | vitest가 검사하는 것 |
|---|---|---|---|
| `backend/tests/data/ofm/ofm_vectors.json` | OFM 벡터 77개: `wikilinks` 25, `embed_sizes` 6, `pdf_params` 3, `callouts` 28, `tags` 9, `block_ids` 6 | 77개 전부를 `vault_indexer.py`의 해석 함수로(`test_ofm_vectors.py`). 색인기의 링크 추출(`02` 9.3). 태그 추출 함수 `extract_tags`도 벡터를 통과하지만 태그는 색인에 저장하지 않는다(`02` 9.1) | `wikilinks`, `embed_sizes`, `callouts`의 59개. 나머지 묶음은 화면이 해석하지 않는다 |
| `backend/tests/data/canvas/canvas_cases.json` | 유효 22건, 무효 34건 | `backend/core/jsoncanvas.py`의 검증(`05` 5장) | 캔버스와 `@xyflow/react` 사이의 매핑이 유효 건을 왕복시키고, 문서 모양을 갖춘 무효 건도 고치지 않고 그대로 왕복시킨다 |
| `backend/tests/data/canvas/official-sample.canvas` | JSON Canvas 공식 샘플 | 읽어 다시 쓰면 바이트가 같다 | 매핑을 왕복해도 노드와 엣지가 같다 |

벡터를 고치는 변경은 두 쪽 테스트를 모두 통과해야 한다. 한쪽 구현만 벡터와 다르게 동작하면 Obsidian과 화면, 화면과 색인이 서로 다른 링크를 보게 된다.

벡터 말고도 두 쪽이 함께 쓰는 파일이 하나 있다. `backend/tests/data/api/routes.json`은 앱의 `/api` 경로 목록(`{method, path}`를 경로와 메서드 순으로 정렬한 배열)이다. pytest의 `test_api_route_list.py`는 이 파일이 앱의 경로와 같은지 검사하고, 다르면 다시 만드는 명령 `PYTHONPATH=. .venv/bin/python -m backend.tests.test_api_route_list`를 알린다. vitest는 `frontend/src/test/routes.ts`가 `loadSharedJson('api/routes.json')`으로 읽어, 모의 API에 등록한 경로와 테스트 중의 요청, `src/api/*.ts`에 적은 경로가 모두 이 목록에 있는지 확인한다. 백엔드에 `/api` 경로를 더하거나 이름을 바꾸는 변경은 이 파일을 다시 만들어 함께 커밋한다.

### 5.4 계층 2와 3의 실행 방식

- 계층 2는 `.venv/bin/pytest e2e -m e2e -rs`, 계층 3은 `.venv/bin/pytest e2e -m ui -rs`로 저장소 루트에서 실행한다(8장의 CI와 같은 명령). 두 계층 모두 예상 실패(`xfail`)로 표시한 테스트가 없다.
- `e2e/conftest.py`의 세션 픽스처가 먼저 `docker compose --env-file e2e/compose.env -p lsb-e2e down -v --remove-orphans`로 남은 것을 치우고, `data/e2e/`를 비운 뒤 같은 프로젝트로 `up -d --build --wait`를 해 컨테이너를 띄우고, 끝나면 `down -v`로 내린다(`LSB_E2E_KEEP=1`이면 내리지 않는다). 사용자의 `.env`, 볼트, 상태 볼륨은 읽지도 쓰지도 않는다. 실패한 테스트가 있으면 compose 로그를 `data/e2e/logs/`에 남긴다. `e2e/__init__.py`가 `e2e`를 패키지로 만들어 테스트 파일이 `e2e.conftest`의 도구를 가져다 쓰고, 전역 훅이나 `pytest_plugins`는 없어 백엔드 테스트의 수집은 바뀌지 않는다.
- `e2e/compose.env`의 값: `VAULT_PATH=./data/e2e/vault`, `USER_PROFILES_PATH=./data/e2e/user_profiles`, `APP_PORT=18080`, `LSB_CONTAINER_NAME=lsb-e2e`, `ANTHROPIC_API_KEY=`(빈 값), 그리고 `tbg` 세트를 고정하는 `SEED_SAMPLE_SET=tbg`, `ACTIVE_PROFILE=evidence-lab`, `RAW_DATA_PATH=./sample_raw_data`, `PPT_WATCH_PATH=./sample_ppt_watch`. compose의 기본값은 `md` 세트이므로(4.2) 이 네 값이 없으면 종단 테스트가 다른 시드로 뜬다. 픽스처는 `docker compose`를 실행하는 환경에 `PUID`, `PGID`를 현재 사용자의 값으로, `ANTHROPIC_API_KEY`를 빈 값으로 넣는다(셸 환경이 파일보다 우선하므로 셸에 키가 있어도 들어가지 않는다). 시작할 때 `data/e2e/`만 정리한다. 두 바인드 마운트 원본(`vault/`, `user_profiles/`)은 폴더를 지우지 않고 안만 비우고, 그 밖의 것은 지운다. macOS의 Docker Desktop은 지웠다가 같은 경로로 다시 만든 마운트 원본을 한동안 `bind source path does not exist`로 거부했기 때문이다.
- **안정 대기**: 기동 직후의 첫 틱이 시드를 대상으로 덱 가져오기, Track A 동기화, 주간 점검을 실행한다(`03` 1.1). `status: raw`인 Raman 노트 2건(`Raman-261007-01`, `Raman-261007-02`)의 분석(주체 `agent`)은 둘째 틱(기동 뒤 약 60초)에 돈다. 시드 복사가 파일을 지금 시각으로 쓰고, 분석기는 10초 안에 바뀐 노트를 다음 틱으로 미루기 때문이다(`03` 3.2). 주기 작업은 작업 기록에 없으므로 픽스처는 볼트의 상태로 끝을 판정한다. 1초 간격으로 180초까지 다음이 모두 참이 되기를 기다린다: `GET /api/status`의 `vault`가 `initialized`이고 `index`가 `ready`, `GET /api/measurements/pending`의 항목 가운데 `blocked`가 `null`인 것이 0건(막힌 노트는 스캔이 실행하지 않는다. ⑥에서 롤백한 노트가 `rollback_hold`로 계속 남는다), 샘플 덱의 가져오기 노트와 지식 노트가 있음, `{dashboards}/Weekly_Audit_<오늘>.md`가 있음, 호스트에서 본 볼트의 `git status --porcelain`이 비어 있음. 프로파일을 바꾼 뒤에는 `index: ready`, `blocked`가 `null`인 분석 대기 0건, 그리고 `status.active_profile`이 새 프로파일인 것을 같은 방식으로 기다린다(마지막 조건이 없으면 이전 프로파일의 목록으로 대기가 일찍 끝날 수 있다). 이 대기는 시드 런의 분석 결과가 파일에 쓰이고 색인되면 끝나고 그 `[agent]` 커밋은 몇 초 뒤에 올 수 있으므로, 전환 대기 직후에 HEAD를 비교하는 검사는 두지 않는다(⑤의 캔버스 검사는 HEAD 대신 그 캔버스를 담은 커밋이 있는지 본다). 시드의 노트는 이렇게 자동으로 분석되므로 ④의 수동 실행은 새로 만든 노트로 검증한다.
- 계층 2는 키 없이 돈다. 따라서 `develop.md`의 No-Key 요구(키가 없어도 나머지 기능이 동작한다)를 이 계층 전체가 검증한다.
- HTTP 클라이언트는 `httpx2`(`trust_env=False`)다. 변경 요청마다 `Origin: http://127.0.0.1:18080`과 `X-LSB-Request: 1`을 보낸다(`05` 2장). 응답 훅이 모든 응답에서 `Access-Control-*` 헤더를 찾아 모아 두고, P4가 이것이 비었는지 본다(6.2). 작업은 `GET /api/jobs/{job_id}`를 0.5초 간격으로 물어 끝을 기다리고 120초가 지나면 실패다.
- 볼트의 결과는 호스트의 `data/e2e/vault`에서 파일, `.labsb/audit_log.jsonl`, `git log`로 확인한다. 이때 호스트 git은 읽기만 한다(`02` 7.1). 파일 감시 이벤트의 전달에는 기대지 않는다. 일은 첫 틱, `POST /api/ppt/rescan`, `POST /api/measurements/run`으로만 시작된다.
- 테스트는 파일 이름순으로 한 컨테이너에서 이어서 돈다: `test_api_00_settle.py`의 안정 대기, `evidence-lab`에서 ①~④(`01`~`04`), `device-lineage-eln`으로 바꿔 ⑤(`05`), `computational-sim`을 거쳐 `evidence-lab`으로 돌아와 ⑥(`06`), P1~P8(`07`), P9(`08`), 마지막으로 P10과 실행 전체에 걸친 P4의 헤더 검사(`09`). 앞 시나리오가 남긴 값(노트 경로, 배치 id 등)은 세션 픽스처의 메모로 뒤 파일에 넘기고, 앞 시나리오가 끝나지 않았으면 뒤 테스트는 그 이유로 실패한다.
- 계층 3은 `pytest-playwright`의 동기 API를 쓴다. 브라우저는 `playwright install chromium`으로 `.cache/ms-playwright/`에 받는다. 화면 크기는 1600×900, 배율 2다. 캡처는 `data/e2e/shots/<id>.png`에 쓰고, 발표에 쓸 것만 Step 5에서 `docs/presentation/shots/`로 복사해 커밋한다.
- 계층 3의 DOM 단언은 `06`이 정한 계약에 건다: `div.mermaid-block` 안의 `svg`(`06` 4장), `a.internal-link[data-target]`과 `img.embed-image`(`06` 3.2), `.callout[data-callout]`(`06` 3.3), 주소는 `06` 2.1의 URL이다. 모든 테스트는 끝날 때 브라우저 콘솔 오류가 0건이고 CSP 위반 보고가 0건임을 단언한다.

## 6. Step 5 검증

### 6.1 여섯 시나리오

캡처 열의 번호는 10.5의 목록이다. 사람용 체크리스트의 항목은 `docs/manual-checklist.md`에 같은 번호로 적는다. 여섯 시나리오와 6.2의 검사는 모두 `tbg` 세트(`sample_vault/`, `sample_raw_data/`, `sample_ppt_watch/`, 처음 활성 프로파일 `evidence-lab`)로 돈다. 아래 노트 이름, 덱, CSV는 그 세트의 것이다(6.3). 기본 세트 `md`는 이 표의 검증 대상이 아니고 6.3의 계약을 `test_sample_data.py`가 검사한다.

| 시나리오 | API 종단(계층 2) | 화면 스모크(계층 3) | 사람이 보는 것 | 캡처 |
|---|---|---|---|---|
| ① 노트 작성, Mermaid, 위키링크 | `POST /api/notes`로 만들고 `PUT /api/notes/file`(`If-Match`)로 Mermaid 블록과 위키링크 두 개를 저장한다. 호스트 파일의 바이트가 보낸 본문과 같고, `GET /api/notes/links`에 두 링크가 해석돼 나오고, 감사 로그에 `human_edit`의 `allowed` 레코드가 있다. `[human]` 커밋은 10분 유휴 뒤에 생기므로(`02` 7.3) 기다리지 않는다. 이 편집은 ③의 `[agent-snapshot]` 커밋에 들어간다 | 프로젝트 노트를 열면 Mermaid 블록 안에 `svg`가 있다. 위키링크를 누르면 주소와 제목이 바뀐다. 편집기에 한 줄을 넣고 저장하면 저장 표시가 뜬다 | Mermaid 그림의 글자가 읽힌다. 한글 조합 중 글자가 깨지지 않는다. 수식이 그려진다 | S-03, S-04 |
| ② Quick-Capture | `GET /api/templates` → `POST /api/templates/preview` → `POST /api/templates/render`로 시료 노트를 만든다. 노트가 프로파일의 폴더와 파일 이름 규칙에 맞는 위치에 생기고, 링크 필드가 따옴표로 싸여 있고, 그 폼의 템플릿(`GET /api/profiles/evidence-lab/file`로 읽은 `templates/sample.knap.md`)이 `POST /api/templates/validate`를 통과한다. 필수 필드를 비운 노트는 측정 폼으로 만든다. 시료 폼의 필수 필드는 `date` 하나이고 파일 이름 토큰이자 오늘이 기본값이라 비울 수 없기 때문이다. 측정 폼에서 기본값도 이름 토큰도 아닌 필수 링크 `sample`을 비우고 `technique`를 `PL`(분석 플러그인이 없어 분석되지 않는다)로 만들면 거부되지 않고 `sample`이 `⟦?⟧`로 저장되며 응답의 `filled_keys`가 `["sample"]`이다(D-05, `02` 10.2) | 명령 팔레트에서 템플릿을 골라 폼을 채우고 만들면 새 노트가 열린다 | 필수 필드 안내와 오류 문구가 이해된다 | S-05, S-17 |
| ③ PPT 수집, 후보 검토, 승인, 반영 | 안정 대기 뒤 `{ppt_imports}/TBG/S-261006-01/LabMeeting-261006.import.md`가 `slides_rendered: true`이고 PNG가 숨김 슬라이드를 포함해 `slide-01.png`부터 `slide-06.png`까지 6개다(D-16). 수집 배치의 `[agent]` 커밋에 가져오기 노트는 있고 Git이 제외하는 PNG는 없다(`02` 7.3). `GET /api/attachments/slides/{content_hash}/1`이 `image/png`다. `{ppt_knowledge}` 노트에 Track A 연결이 2건(`explicit_link` 1: `Raman 2D band`, `direct_quote` 1: `@seo2025moire`) 있다. `POST /api/ppt/rescan`의 작업이 끝나도 볼트 쓰기와 새 커밋이 0건이다. `GET /api/approvals`에 시드 후보(6.3)가 `pending`, `invalidated: false`로 있다. `POST /api/approvals/decide`로 승인하면 돌아온 `sync` 작업 뒤 지식 노트의 연결이 3건이고, `[agent-snapshot]`(①, ②의 파일과 후보의 결정)과 `[agent]`(지식 노트) 커밋이 생긴다 | 승인 화면의 후보 카드에 슬라이드 그림과 근거 문장이 보인다. 승인을 누르면 카드 상태가 바뀌고 지식 노트에서 연결이 보인다 | 슬라이드 PNG의 한글이 깨지지 않았다. 키를 넣고 후보 제안을 실행하면 Track B 후보가 생긴다(선택) | S-06, S-07, S-08 |
| ④ `status: raw` 측정 분석 | 필수 필드를 채우고 `raw_path`를 `raman/practice.csv`로 적은 Raman 측정 노트를 `POST /api/templates/render`로 만들고 곧바로 `POST /api/measurements/run {paths}`를 보낸다(자동 스캔은 새 노트를 10초 미룬다, `03` 3.2). 작업 뒤 `status`가 `processed`이고 `peak_position`, `peak_width`, `intensity_ratio`가 유한한 숫자다(`01` 8.3). 바뀐 frontmatter 키는 그 셋과 `status`, `quality`뿐이고(분석 출처는 노트에 쓰지 않는다, D-18) 본문 바이트는 그대로다. 플롯이 `{attachments}/Analysis_Plots/<노트 이름>.<플롯 이름>.png`에 있다. `[agent-snapshot] analyze <노트 이름>`과 `[agent] analyze <노트 이름> (batch <id>)` 커밋이 있고 뒤 커밋은 노트만 담고 플롯 PNG는 담지 않으며(Git 제외 경로는 커밋에 넘기지 않는다, `02` 7.3) 트레일러가 `Lsb-Origin: human_triggered`, `Lsb-Origin-Detail: plugin:raman_spectrum`이다. `GET /api/measurements/result`의 `last_run.outcome`이 `written`이다. 원본 CSV의 SHA-256이 실행 전과 같다. 안정 대기에서 자동 분석된 시드 Raman 2건도 같은 필드 조건을 만족하고 그 커밋의 `Lsb-Origin`은 `agent`다 | Tables 화면을 연 채로 측정 노트를 API로 만들면 행이 나타난다. 10초 안에 그 행의 "분석 실행"을 누르면 `ResultDrawer`의 플롯 `img`가 로드된다(`naturalWidth > 0`) | 플롯의 축과 단위가 맞다. 표시된 피크가 눈으로 본 위치와 맞다 | S-09, S-10 |
| ⑤ 계보 `.canvas`, 교차 질의 | `PUT /api/profiles/active`로 `device-lineage-eln`으로 바꾸고 안정 대기를 한다. 그 사이 첫 틱이 시드의 `IV-gate` 런을 분석해 `Ic`, `Rn`, `IcRn`이 채워진다(`01` 9.5). `GET /api/canvas/file`의 내용을 그대로 `PUT`하면 `changed: false`이고, 파일 바이트, 감사 로그의 `allowed` 레코드 수가 그대로이며 그 캔버스를 담은 새 커밋이 없다. 노드 하나의 `x`를 바꿔 `PUT`하면 파일의 값 가운데 그 `x`만 바뀌고 스키마 검증을 통과한다. 시드의 `Device lineage.canvas`는 앱이 쓰는 Obsidian 배치(`05` 5.3)로 저장돼 있어서 첫 이동부터 바뀐 줄이 정확히 하나다(`backend/tests/test_seed_canvas_layout.py`). `POST /api/canvas/export-lineage`의 결과가 검증을 통과한다. `GET /api/tables/presets`의 모든 프리셋이 오류 없이 실행되고 `top_icrn_short`의 첫 행이 6.3의 기대와 같다 | 캔버스 화면의 노드 수가 파일의 노드 수와 같다. 노드를 끌고 저장한 뒤 다시 열면 위치가 유지된다. 프리셋 표의 행 수가 API 결과와 같다 | 엣지와 그룹이 겹치지 않고 읽힌다. 표의 정렬과 필터가 기대대로 움직인다 | S-11, S-12, S-13 |
| ⑥ 프로파일 전환, Git 롤백 | `computational-sim`으로 바꿨다가 `evidence-lab`으로 돌아온다. ⑤의 것을 포함한 세 번의 전환마다 직전에 볼트의 모든 `.md`, `.canvas` 파일의 SHA-256을 적어 두고 안정 대기 뒤에 비교한다. 없어지거나 옮겨진 파일이 없고, 해시가 달라진 파일은 새 프로파일의 시드 런 노트 하나(자동 분석)뿐이며 `evidence-lab`으로 돌아올 때는 0개다. 전환마다 템플릿과 프리셋 목록이 바뀌고, 세 프로파일 모두 `GET /api/templates`에 문헌, 개념, 프로젝트 템플릿이 있다(D-06). ④의 `batch_id`를 `GET /api/git/rollback/preview`로 본 뒤 `POST /api/git/rollback`하면 그 측정 노트가 분석 전 바이트로 돌아가고 `[rollback]` 커밋이 생긴다. 플롯 PNG는 남고(Git 제외 첨부, `02` 7.4) `GET /api/measurements/pending`에 그 노트가 `blocked: "rollback_hold"`로 나온다. ①의 노트는 그대로다 | 설정 화면에서 프로파일을 바꾸면 Quick-Capture 목록이 바뀐다. Overview의 스냅샷 목록에서 화면 ④의 배치를 골라 롤백 미리보기를 확인하고 실행하면 완료 알림이 뜬다 | 롤백 미리보기의 차이가 읽힌다. 전환 뒤 이전 프로파일의 항목이 화면에 남지 않는다 | S-14, S-15 |

`develop.md`는 ③의 "추론 후보"를 화면에서 확인하라고 했지만 추론 후보는 Claude 호출이 있어야 생기고, 계층 2는 키 없이 돌며 Claude 주소는 고정이라(`04` 1.2) 대역 서버를 끼울 수 없다. 그래서 샘플 볼트에 대기 후보 한 건을 미리 넣어 검토와 승인 경로를 검증한다(6.3). Track B의 요청과 응답 검증은 계층 1의 모의 전송 테스트(`04` 4장)가, 실제 호출은 `live` 테스트와 사람용 체크리스트가 맡는다. (검토 필요)

### 6.2 시나리오 밖의 종단 검사

| 번호 | 검사 |
|---|---|
| P1 | `GET /api/capabilities`의 `tools.knap`, `tools.clip_bridge`, `tools.ppt_render`가 모두 참이고 `dev`가 거짓이다 |
| P2 | `POST /api/approvals/suggest`가 409 `claude_disabled`다. 응답과 컨테이너 로그에 `sk-ant-`가 없다 |
| P3 | `docker exec -i lsb-e2e python -m backend.mcp_server.server`가 표준 입력의 `initialize`와 `tools/list`에 답하고 도구가 5개다. 같은 순서(`initialize`, `notifications/initialized`, `tools/list`)를 `/mcp`에 HTTP로 보내 받은 도구 이름 목록이 stdio의 것과 같다(`04` 5장) |
| P4 | `Origin`이 없거나 다른 출처인 변경 요청은 403 `origin_not_allowed`, `X-LSB-Request`가 없으면 403 `csrf_header_missing`이고 아무것도 쓰지 않는다. `Host: evil.example` 요청(`/api/health`, `/`)은 421 `host_not_allowed`다. `/mcp` 요청은 `X-LSB-Request` 없이 통과하지만 다른 `Host`는 421, 다른 `Origin`은 403이다. WebSocket 핸드셰이크(소켓으로 직접 보낸다)는 `X-LSB-Request` 없이 101과 `hello`를 받고, 다른 `Origin`, `Origin` 없음, 다른 `Host`는 403이다(D-01). `GET /`의 CSP 헤더는 `default-src 'self'`로 시작하고 `connect-src 'self' ws://127.0.0.1:18080`과 `frame-ancestors 'none'`을 담는다(`05` 2장). 다른 출처의 사전 요청(`OPTIONS`)은 404나 405다. 실행 전체의 모든 응답과 핸드셰이크 응답에 `Access-Control-*` 헤더가 없다. 이 마지막 검사는 P1~P8 사이에 한 번, 실행 끝(`09`)에 한 번 한다 |
| P5 | `docker compose port app 8080`의 출력이 `127.0.0.1:`로 시작한다 |
| P6 | 컨테이너의 이미지를 `docker run --rm --network none --entrypoint sh <이미지> -c "find / -xdev -name '.env*'"`로 따로 띄워 찾은 이름이 `.env`로 시작하는 파일이 없고, `docker history --no-trunc`의 출력에 `sk-ant-`가 없다 |
| P7 | 컨테이너 프로세스의 uid가 0이 아니고, 볼트에 새로 생긴 파일의 소유자가 `PUID`다 |
| P8 | 컨테이너 안에서 `/data/raw`와 `/data/ppt_watch`에 파일을 만들면 실패한다 |
| P9 | P10 앞에 실행한다. 노트 하나를 `PUT`으로 고친 직후 `docker compose down`을 하면 볼트의 마지막 커밋이 그 노트를 담은 `[human] edits (<n> files)`이고 볼트의 작업 트리가 깨끗하다(`02` 7.3의 종료 커밋). `down -v`로 `lsb_state` 볼륨을 지우고 `up -d --wait`로 다시 띄워 안정 대기를 하고, 60초 틱마다 도는 세 워커(측정 분석, PPT 감시, 지식 연결)의 `last_run_at`이 채워지기를 더 기다린다. 볼트 점검은 주간 일정이고 오늘의 보고서가 이미 있어 첫 틱에 돌지 않으므로(`03` 6.4) 이 대기에서 뺀다. 그 뒤 색인의 노트 트리 경로가 내리기 전과 같고, 볼트의 HEAD와 `.git` 밖 모든 파일(`.labsb/` 포함)의 해시가 그대로다(`02` 8.2). ⑥에서 되돌린 노트는 `blocked: "rollback_hold"`로 남아 있고 다시 분석되지 않는다(보류는 볼트의 `.labsb/`에 있고 5.4의 조건은 이 항목을 세지 않는다) |
| P10 | 전체 실행이 끝난 뒤 앱 저장소의 `git status --porcelain`이 세션을 시작할 때의 값과 같다. 깨끗한 체크아웃과 CI에서는 둘 다 비어 있다. 커밋하지 않은 파일이 있는 개발 중의 작업 트리에서도 실행 자체가 저장소를 바꾸지 않았는지를 보기 위해서다. 두 시드 폴더 `sample_vault/`, `sample_vault_md/` 안에 `.git`이 없다(D-27) |

### 6.3 샘플 데이터 계약

샘플 데이터는 두 세트다(D-33). 기본 세트 `md`는 실제 단백질 MD 데이터로 만든 새 사용자의 첫 화면이고, `tbg` 세트는 회귀 테스트의 입력이다. 세트는 `SEED_SAMPLE_SET`과 2장의 기본값 넷이 고른다. 식별자와 파일 이름은 `01`의 규칙을 따르고, 아래 수는 `tbg`는 `test_sample_data.py`, `md`는 `test_sample_data_md.py`가 검사한다. (검토 필요)

| 세트 | 시드 폴더 | 원본 폴더 | PPT 폴더 | 처음 활성 프로파일 | 쓰는 곳 |
|---|---|---|---|---|---|
| `md`(기본) | `sample_vault_md/` | `sample_raw_data_md/` | `sample_ppt_watch_md/` | `computational-sim` | 새 볼트의 첫 화면, README의 3분 시작 |
| `tbg`(회귀 테스트) | `sample_vault/` | `sample_raw_data/` | `sample_ppt_watch/` | `evidence-lab` | 계층 1~3의 테스트(5.2, 5.4, 6.1, 6.2). 테스트가 명시적으로 고정한다 |

#### `md` 세트(기본)

**데이터 출처와 라이선스.** 원본은 Zenodo 레코드 [10.5281/zenodo.7533587](https://doi.org/10.5281/zenodo.7533587)(만든 사람 Matti Javanainen, Tommi Kajander)이고 라이선스는 CC BY 4.0이다. 계와 결과는 Chernyaeva et al., "Reduced binding of apoE4 to complement factor H promotes amyloid-beta oligomerization and neuroinflammation", *EMBO Reports* 24(7): e56467 (2023), doi:10.15252/embr.202256467에 실렸다. CC BY 4.0은 복제, 재배포, 가공을 허용하는 대신 저작자, 출처, 라이선스, 그리고 원본을 바꿨다는 사실을 적도록 요구한다. 그래서 이 데이터를 담는 곳(가공한 CSV가 있는 `sample_raw_data_md/`, 시드의 문헌 노트, README의 라이선스 절)에 위 레코드, 만든 사람, 라이선스 이름과 링크, "원본 `.edr`과 궤적에서 열을 뽑아 반올림한 가공본"이라는 문장을 적는다. 앱 코드의 MIT 라이선스는 이 데이터에 적용되지 않는다.

**계와 실행 조건.** apoE2(모델에 든 잔기는 성숙 번호 23–162, 140 잔기)와 보체 인자 H의 CCP5–7 도메인(186 잔기)의 복합체이고, HADDOCK 도킹 모델의 cluster 5 structure 4(논문에서 가장 안정한 모델)에서 시작한다. TIP3P 물 약 55,000개, Cl⁻ 반대 이온 3개, 추가 염은 없다. GROMACS 2021, NPT 298 K(Nose–Hoover, τ 1 ps), 1 bar(Parrinello–Rahman, τ 5 ps), 시간 간격 2 fs, 수소 결합 LINCS 제약, PME, 250 ns이고 에너지는 100 ps마다 기록했다(2,501 프레임). `.mdp`의 `nsteps`는 500 ns에 해당하지만 공개된 파일은 250 ns까지라, 입력 노트의 `n_steps`는 125,000,000이다. 런은 역장만 다른 둘이다: `c36_clust5_4`(CHARMM36m), `ff14sb_clust5_4`(Amber ff14SB).

**쓰는 원본 파일.** 받는 주소는 `https://zenodo.org/api/records/7533587/files/<이름>/content`다.

| 파일 | 크기(바이트) | MD5 | 쓰임 |
|---|---|---|---|
| `c36_clust5_4.edr` | 1,621,424 | `6c5e1c7b03053ceb1344ca4ae1d79904` | 에너지, 온도, 압력, 밀도, 부피 열 |
| `ff14sb_clust5_4.edr` | 1,651,456 | `041a42b2ee372e0967b597da79d0bdf7` | 같음 |
| `c36_clust5_4.xtc` | 49,936,204 | `42f9468edee156a3ab095535b10a5aa2` | RMSD, 회전 반경 열 |
| `ff14sb_clust5_4.xtc` | 49,942,912 | `72dbfcd1b97876fdc91803aa3d5a6cf2` | 같음 |
| `c36_clust5_4.tpr` | 6,060,980 | `9142157ae54464ff81bbe02ec57809a4` | 궤적의 원자 정보(골격 원자, 사슬 구분) |
| `ff14sb_clust5_4.tpr` | 5,877,108 | `b3846f7ef14f055a10e13e91ee9d7964` | 같음 |
| `c36.mdp`, `ff14sb.mdp` | 1,062, 1,041 | — | 입력 노트의 실행 조건의 근거 |

`.top`(`c36.top`에 문법 오류가 있다), `.ndx`, `.gro`, `.cpt`는 쓰지 않는다. 50 MB 안팎의 궤적과 `.tpr`은 저장소에 넣지 않고, 저장소에는 가공한 런 CSV가 들어간다.

**런 CSV 형식.** `sample_raw_data_md/apoe-fh/<런>.csv`(`c36_clust5_4.csv`, `ff14sb_clust5_4.csv`). UTF-8, 첫 행이 헤더, 프레임마다 한 행으로 2,501행이다. 값은 열마다 알맞은 자릿수로 반올림해 파일 하나가 약 250~350 KB다. 열은 이 순서다.

| 열 | 단위 | 내용 |
|---|---|---|
| `time` | ps | 시각 |
| `potential_kJmol`, `kinetic_kJmol`, `total_kJmol`, `conserved_kJmol`, `enthalpy_kJmol` | kJ/mol | 퍼텐셜, 운동, 전체, 보존 에너지, 엔탈피 |
| `temperature_K` | K | 온도 |
| `pressure_bar` | bar | 압력 |
| `density_kgm3` | kg/m³ | 밀도 |
| `volume_nm3` | nm³ | 상자 부피 |
| `rmsd_backbone_nm` | nm | 복합체 골격을 맞춘 뒤 0번 프레임에 대한 복합체 골격 RMSD |
| `rmsd_fh_fit_apoe_nm` | nm | apoE2 골격을 맞춘 뒤의 FH5–7 골격 RMSD(논문의 지표) |
| `rg_nm` | nm | 단백질의 회전 반경 |

`trajectory_summary`(`01` 10장)가 이 CSV를 읽는다. MD 런 노트의 `observable`은 `potential_kJmol`이다(골격 RMSD를 관측량으로 두면 두 런 모두 품질이 `check`라서, 구조의 수렴은 분석 노트가 따로 본다). 새 출력 여덟 개의 열 이름은 플러그인 `params`의 `*_column`이 정한다. `rmsd_fh_fit_apoe_nm`은 출력 필드가 없고 사람이 분석 노트에서 쓴다.

| 위치 | 반드시 있는 것 | 쓰는 곳 |
|---|---|---|
| `sample_vault_md/`의 `computational-sim` 노트 | 코드베이스 1(`CODE-gromacs`), 프로토콜 1(`SPR-npt298-v1`), 시스템 2(`SYS-001` CHARMM36m, `SYS-002` ff14SB), 입력 2(`INP-261110-01`, `INP-261110-02`), 런 2(`kind: md`, `observable: potential_kJmol`. `SIM-261112-01`은 c36 런이고 플러그인이 CSV에서 계산한 값을 담은 `processed`, `SIM-261112-02`는 ff14SB 런이고 `raw`라서 첫 기동 뒤 자동으로 분석된다), 분석 1(`SAN-261115-01`, 두 역장의 비교. 측정값 표와 작성자의 해석을 나눠 적는다). `status: raw`는 `SIM-261112-02`뿐이다. `{dashboards}`에 이 여섯 타입 노트 아홉 개의 계보 캔버스 `Simulation lineage.canvas` 1개 | 첫 화면, 계보 보기, 자동 분석 |
| `sample_vault_md/`의 공통 엔티티(D-06) | 프로젝트 허브 1(`apoE2–FH 복합체 안정성`), 문헌 2(`literature_import` `@chernyaeva2023apoe.import`는 BibTeX 가져오기가 만든 그대로라 논문의 DOI와 URL을 담는다. 사람이 쓴 `literature` `@chernyaeva2023apoe`가 위 데이터 레코드, 만든 사람, 라이선스, 가공 사실을 적는다), 개념 4(`RMSD`, `Radius of gyration`, `Heat capacity from fluctuations`, `Isothermal compressibility`) | 첫 화면 |
| `sample_raw_data_md/apoe-fh/` | 위 형식의 런 CSV 2개. 원본 경로 필드가 채워진 모든 `md` 시드 노트의 경로에 파일이 있다. `status: raw`인 런의 CSV는 품질이 `ok`로 나온다 | 자동 분석 |
| `sample_ppt_watch_md/apoE-FH/LabMeeting-261118.pptx` | 슬라이드 6장이고 역할과 순서는 `tbg` 덱과 같다: 시스템 ID 하나(`SYS-001`. 덱 전체에서 유일한 대상 후보다)와 개념 노트의 `[[RMSD]]`를 적은 개요 슬라이드, `@chernyaeva2023apoe.import`의 `title`(논문 제목 전체)을 그대로 적은 슬라이드, 숨김 슬라이드, 한글 본문과 한글 발표자 노트가 있는 슬라이드, 시드 후보의 근거 문장이 있는 슬라이드, 어떤 노트와도 무관한 일정 슬라이드. 프로젝트 폴더 이름은 `apoE-FH`다 | PPT 수집, 지식 연결 |
| `sample_vault_md/`의 `{ppt_review}` | 위 덱의 근거 문장 슬라이드와 개념 노트 `Isothermal compressibility`를 잇는 대기 후보 1개. 필드와 스탬프는 `tbg`의 시드 후보와 같은 규칙이다(아래 표) | 승인 화면 |

`md` 시드에서 앱 코드가 만드는 세 파일은 `python -m sample_ppt_watch_md.make_seed_notes`가 앱의 함수로 다시 쓴다: 문헌 가져오기 노트(빈 임시 볼트에 BibTeX를 `BatchImportService`로 가져온 결과, `api:templates.batch` 스탬프), `processed` 런의 출력 필드(플러그인 실행과 측정 분석기의 `build_patch`), 계보 캔버스(`build_lineage_canvas`, `POST /api/canvas/export-lineage`와 같은 결과). 덱과 시드 후보는 `python -m sample_ppt_watch_md.make_sample_deck`(`tbg` 스크립트의 슬라이드 함수를 가져다 쓴다)가 만든다. `test_sample_data_md.py`가 이 넷을 다시 계산해 바이트로 비교하고 앱의 볼트 점검이 분석 대기 1, 미검토 후보 1 말고 아무것도 찾지 않는지 보며, `test_seed_first_tick_md.py`가 `md` 세트로 띄운 앱의 첫 틱(덱 가져오기와 Track A 링크 둘, `SIM-261112-02`의 분석, 점검 보고서, 대기 후보, 볼트 밖 파일 불변)을 본다.

#### `tbg` 세트(회귀 테스트)

테스트는 이 세트만 쓴다. 기본값이 `md`로 바뀐 뒤에도 백엔드 테스트(`conftest.py`의 `app_environ()`), 종단 테스트(`e2e/compose.env`), CI의 이미지 안 테스트(4.1의 마운트)가 이 세트를 명시적으로 고정한다(2장).

`test_sample_data.py`의 검사는 단계마다 늘어난다. Step 1은 노트 수, YAML 파싱, 캔버스 스키마다. 플러그인과 `plugin_api.py`가 Step 1에 있으므로 `status: raw` CSV의 품질 `ok`와, 프리셋의 조건을 Python으로 옮겨 계산한 `top_icrn_short`의 첫 행도 이때부터 본다. 프리셋을 실행하는 코드가 생기는 단계에서 첫 행을 실제 프리셋 실행으로도 확인한다. 시드 후보의 검사는 Step 3에서 후보를 넣을 때까지 `xfail`이다.

| 위치 | 반드시 있는 것 | 쓰는 곳 |
|---|---|---|
| `sample_vault/`의 공통 엔티티(D-06) | 프로젝트 허브 1(`트위스트 이중층 그래핀`. Mermaid 블록 1개, 수식 1개, 존재하는 노트로 가는 위키링크 3개 이상), 문헌 3(`literature_import` 2: `@seo2025moire.import`, `@park2024disorder.import`. 사람이 쓴 `literature` 1: `@seo2025moire`), 개념 3(`Magic angle`, `Raman 2D band`, `Fraunhofer pattern`). 세 내장 프로파일이 이 타입들을 똑같이 선언한다(`01` 8.4) | ①, ③ |
| `sample_vault/`의 `evidence-lab` 노트 | 시료 2(`S-261006-01`, `S-261006-02`), 측정 4(Raman 3: `Raman-261006-01`은 `processed`, `Raman-261007-01`과 `Raman-261007-02`는 `raw`. PL 1: `PL-261008-01`. `status: raw`는 Raman 2뿐이다), 분석 1(`AN-261012-01`), 장비 1(`Raman-Confocal-532`) | ②, ④, 프리셋 |
| `sample_vault/`의 `device-lineage-eln` 노트 | 프로토콜 1, 플레이크 3, 스택 2, 소자 2(하나는 사망 원인이 적힌 상태), 쿨다운 2, 런 4, `{dashboards}`의 계보 `.canvas` 1개. `status: raw`인 런은 `kind: IV-gate` 1건뿐이고 그 소자의 `L`은 500 이상이다 | ⑤ |
| `sample_vault/`의 `computational-sim` 노트 | 코드베이스 1, 프로토콜 1, 시스템 1, 입력 1, 런 2(`kind: md`, 하나는 `status: raw`), 분석 1 | ⑥ |
| `sample_raw_data/{raman,pl,iv,sim}/` | `sample_raw_data/make_sample_data.py`가 파일마다 고정 시드로 만들어, 다시 실행해도 바이트가 같다. 원본 경로 필드가 채워진 모든 시드 노트의 경로에 파일이 있다. `status: raw` 노트 넷의 CSV(`raman/` 2, `iv/` 1, `sim/` 1)는 `01` 8.3, 9.5, 10장의 플러그인 입력 형식이고 품질이 `ok`로 나온다. 어떤 노트도 가리키지 않는 `raman/practice.csv` 1개를 더 둔다 | ④, README |
| `sample_ppt_watch/TBG/LabMeeting-261006.pptx` | 슬라이드 6장: 시료 ID 하나(`S-261006-01`. 덱 전체에서 유일한 대상 후보이고 측정 ID는 쓰지 않는다)와 개념 노트의 `[[Raman 2D band]]`를 적은 슬라이드, `literature_import` 노트 `@seo2025moire.import`의 `title` 전체(20자 이상)를 그대로 적은 슬라이드, 숨김 슬라이드, 한글 본문 슬라이드, 시드 후보의 근거 문장이 있는 슬라이드, 어떤 노트와도 무관한 슬라이드. 프로젝트 폴더 이름 `TBG`는 (검토 필요) | ③ |
| `sample_vault/`의 `{ppt_review}` | 위 덱의 다섯째 슬라이드와 개념 노트 `Magic angle`을 잇는 대기 후보 1개(`decision: pending`, `link_method: llm_inferred`, `invalidated: false`, `confidence: 0.8`, `reason`이 "샘플 데이터"로 시작). 파일은 `{ppt_review}/LabMeeting-261006/LabMeeting-261006 s05 Magic angle <cid>.md`(`03` 5.3)이고, Track B가 쓴 그대로의 스탬프(`generated_by: "llm:track_b"`, `body_sha256`)를 가진다. Step 3에서 넣는다(7장) | ③ |

아래 세 항목은 두 세트에 모두 적용된다.

- 시드의 기계 소유 노트인 문헌 가져오기 노트(`tbg`는 둘, `md`는 하나)와 시드 후보는 `VaultWriter`의 스탬프(`generated_by`, `body_sha256`, `02` 4장)를 가진 채 들어 있다. 스탬프가 없으면 같은 문헌을 다시 클립할 때 `stamp_missing`으로 막힌다(`02` 8.3).
- 시드에는 PPT 가져오기 노트, 지식 노트, 점검 보고서를 넣지 않는다. 이 셋과 시드 `status: raw` 노트의 분석 결과는 첫 기동 뒤 몇 분 안에 워커가 만든다(5.4의 안정 대기).
- 시드 후보의 해시와 파일 경로는 그 세트의 커밋된 덱에서 `03`의 함수로 계산한다. 다음 항목은 `tbg` 덱의 스크립트를 적은 것이고, `md` 덱의 후보도 같은 함수로 `sample_ppt_watch_md/`의 커밋된 덱에서 계산한다.
- 시드 후보의 `slide_hash`, `content_hash`, `source_sha256`, `body_sha256`과 파일 경로는 `make_sample_deck.py`가 PPT 감시기와 같은 `03`의 함수(`extract_slides`, `content_hash`, `candidate_name`, `serialise_candidate`)로 디스크의 덱 파일에서 계산해 쓴다. `python-pptx`가 ZIP 항목에 저장 시각을 적으므로 `.pptx`는 다시 만들 때마다 바이트가 달라진다. 슬라이드 내용이 같으면 `content_hash`와 `slide_hash`는 그대로지만 `source_sha256`이 바뀌므로, 커밋된 파일이 기준이고 후보는 늘 그 파일에서 다시 계산한다. 스크립트는 저장소 루트에서 `python -m sample_ppt_watch.make_sample_deck`으로 실행하고, 기본 실행은 덱을 다시 만든 뒤 새 파일로 시드 후보를 다시 쓴다. `--candidate-only`는 덱을 건드리지 않고 커밋된 덱으로 후보만 다시 쓴다. 기본 실행은 덱 내용을 바꿀 때만 한다. `test_sample_data.py`의 `test_seed_candidate_file_is_derived_from_the_committed_deck`가 커밋된 후보 파일이 커밋된 덱에서 계산한 바이트와 같은지, `test_seed_candidate_carries_unedited_track_b_stamps`가 스탬프가 본문과 맞는지 확인한다. `test_seed_candidate_survives_sample_deck_import`가 임시 볼트에 시드를 복사하고 샘플 덱을 가져온 뒤 후보가 `pending`, `invalidated: false`로 남는지 확인한다.
- `top_icrn_short`의 첫 행이 될 소자(`L`이 500 미만이고 `IcRn`이 채워진 런을 가진 소자)는 `test_sample_data.py`에 이름으로 적는다. `status: raw`인 런의 소자는 이 프리셋의 조건 밖이라 결과가 자동 분석의 시점에 좌우되지 않는다.

## 7. 마일스톤과 Git 작업 방식

완료 조건의 명령은 모두 종료 코드 0이어야 한다. 앞 단계의 조건은 뒤 단계에서도 계속 통과해야 한다.

| 단계 | 브랜치 | 범위와 산출물 | 완료 조건 |
|---|---|---|---|
| 1 | `step-1-skeleton` | `.gitignore`, `env.example`, `pyproject.toml`, `requirements*.in`과 컴파일 결과, `backend/node_tools/`와 lockfile, 자리표시자 `App.tsx`만 있는 Vite 앱(`06` 1.2), 기반 모듈 `backend/core/{clock,paths,proc}.py`, `backend/plugin_api.py`(`01` 7장), `backend/core/schemas/jsoncanvas-1.0.schema.json`, `backend/tests/conftest.py`, 프로파일 3종(`profile.yaml`, 템플릿, 플러그인), `sample_vault/`(6.3의 시드 후보 제외), `sample_raw_data/`와 생성 스크립트, 샘플 덱과 생성 스크립트 | 3장 1)·2)의 설치 명령, `ruff check .`, `black --check .`, `pytest backend/tests`(모든 템플릿의 `knap validate`, 내장 프로파일의 정적 검사, 기반 모듈과 플러그인 3종의 테스트, 6.3의 Step 1 검사), `npm --prefix frontend run build` |
| 2 | `step-2-core` | `02` 전부(`config/rules.yaml`을 정책 표와 함께 여기서 만든다), `profile_loader.py`(`01`), `knap_runner.py`, `clip-bridge.mjs`, `jsoncanvas.py`, `claude_client.py`, 첫 기동의 시드 복사와 저장소 초기화, 이 범위의 라우터 | `pytest backend/tests`. `develop.md` Step 2의 네 항목(에이전트의 삭제·`@citekey.md` 쓰기·사람 수정본 덮어쓰기 차단, 사람 편집 허용과 스냅샷(`test_human_edit_allowed_and_human_commit_created`. 유휴 타이머를 기다리지 않고 `commit_human_edits()`를 직접 부른다, `02` 7.3), `.canvas` 왕복, `knap validate`·`render`)과 `test_vault_writes_only_through_writer`, 바이트 동일성 코퍼스, 5.3의 벡터가 포함된다 |
| 3 | `step-3-workers` | `03` 전부, `04` 전부, 나머지 라우터, `sample_vault/`의 `{ppt_review}` 시드 후보(6.3)와 `make_sample_deck.py`의 후보 기록 부분 | `pytest backend/tests`(`test_seed_candidate_survives_sample_deck_import`와 `test_sample_data.py`의 시드 후보 검사 포함). 로컬 실행으로 `GET /api/health`가 200이고 `python -m backend.mcp_server.server`가 `tools/list`에 답한다 |
| 4 | `step-4-frontend` | `06` 전부 | 8장 `frontend` 작업의 명령 전부(`frontend/`에서). 백엔드가 `frontend/dist`를 서빙해 `GET /`가 200이다 |
| 5 | `step-5-docker` | `Dockerfile`, compose 두 파일, `.dockerignore`, `e2e/`, `docs/manual-checklist.md`, `docs/presentation/numbers.md`와 `shots/` | `docker compose build`, `docker compose -f docker-compose.yml -f docker-compose.dev.yml build app`, 4.1의 `docker run --rm --network none -v "$PWD/sample_raw_data:/app/sample_raw_data:ro" -v "$PWD/sample_ppt_watch:/app/sample_ppt_watch:ro" -v "$PWD/sample_raw_data_md:/app/sample_raw_data_md:ro" -v "$PWD/sample_ppt_watch_md:/app/sample_ppt_watch_md:ro" -v "$PWD/env.example:/app/env.example:ro" lab-second-brain-web:dev pytest backend/tests -m requires_soffice -p no:cacheprovider -rs`(건너뜀 0건), `.venv/bin/pytest e2e -m e2e -rs`, `.venv/bin/pytest e2e -m ui -rs`, 4.1의 확인 표가 모두 채워짐. 체크리스트는 사람이 확인한 항목과 아직 확인하지 않은 항목을 단계 보고에 나눠 적고, 확인을 기다리느라 멈추지 않는다(D-28, 개요 9장) |
| 6 | `step-6-docs` | `README.md`, `CLAUDE.md`, `LICENSE`(MIT), `.github/workflows/ci.yml`, `develop.md`와 `schema.md`의 이동, push 명령과 동료용 체크리스트 보고, `develop.md`의 최종 보고 네 항목 | 8장의 모든 명령이 로컬에서 통과한다. 새로 복제한 폴더에서 README의 3분 시작을 그대로 따라 해 `GET /api/health`가 200이다. `git status --porcelain`이 비어 있고 `git log -p -S"sk-ant-"`가 찾는 값이 테스트의 가짜 키(`sk-ant-test` 등)와 키 형식을 설명하는 코드·문서뿐이다 |
| 7 | `step-7-presentation` | Figma Slides 덱, 확정한 `docs/presentation/outline.md` | 덱의 모든 숫자가 `numbers.md`에 있고, 모든 화면 캡처가 `shots/`에 있으며, 10.2~10.4의 규칙에서 벗어난 슬라이드가 없다. 구성안과 서식은 10장의 기본값으로 만든다(개요 9장 6) |

`develop.md`는 시드 부트스트랩을 Step 1에 두었지만 `VaultWriter`와 `GitSnapshotManager`가 있어야 하므로 Step 2로 옮긴다. Step 1에서는 시드의 내용만 만든다. 플러그인이 import하는 `plugin_api.py`, 샘플 `.canvas`를 검증할 스키마, 뒤 단계가 모두 쓰는 `clock.py`·`paths.py`·`proc.py`와 `conftest.py`는 Step 1에 둔다. 시드 후보는 해시와 경로를 `03`의 함수로 계산해야 하므로 Step 3에 둔다.

- `main`의 첫 커밋은 명세 문서(`develop.md`, `schema.md`, `docs/superpowers/specs/`)를 올리는 `docs:` 커밋이다. 단계 브랜치는 그 위에서 시작한다.
- 단계마다 구현 계획을 따로 쓰고 브랜치에서 작업한다. 완료 조건을 통과한 뒤 `git merge --no-ff`로 `main`에 병합한다. 라우터는 그 기능을 구현하는 단계에서 함께 만든다.
- 커밋 메시지는 Conventional Commits(`feat`, `fix`, `refactor`, `test`, `docs`, `chore`)이고 본문에 이유를 적는다. 한 커밋은 한 가지 변경만 담는다. 볼트 저장소의 접두어(`[agent]` 등, D-10)는 앱 저장소에 쓰지 않는다.
- 사용자가 요청하기 전에는 push하지 않는다. 강제 push, rebase, 이미 병합한 커밋의 수정은 하지 않는다.
- `develop.md` Step 6의 "깔끔한 초기 커밋"은 단계별 병합 기록과 함께 둘 수 없다. 기록을 다시 쓰지 않고, 처음부터 위 규칙으로 커밋을 정돈해 두는 것으로 대신한다.

## 8. CI (`.github/workflows/ci.yml`)

`main`으로의 push와 pull request에서 돈다. 권한은 `contents: read`이고 비밀 값은 쓰지 않는다. `ANTHROPIC_API_KEY`는 어느 작업에서도 설정하지 않는다.

| 작업 | 환경 | 실행하는 것 |
|---|---|---|
| `backend` | `ubuntu-latest`, `uv`, Python 3.11, Node 24 | `uv venv --python 3.11` → `uv pip sync backend/requirements.txt backend/requirements-dev.txt` → `npm ci --ignore-scripts --prefix backend/node_tools` → `ruff check .` → `black --check .` → `pytest backend/tests -rs` → 3장 5)의 두 명령을 다시 실행한 뒤 `git diff --exit-code backend/requirements.txt backend/requirements-dev.txt` |
| `frontend` | `ubuntu-latest`, Node 24 | `frontend/`에서 `npm ci --ignore-scripts` → `npm run typecheck`(`tsc --noEmit`) → `npm run lint` → `npx prettier --check .` → `npm test` → `npm run build` |
| `docker` | `ubuntu-latest`(amd64), `backend`와 `frontend`가 통과한 뒤 | `docker compose --env-file env.example build app` → `docker compose --env-file env.example -f docker-compose.yml -f docker-compose.dev.yml build app` → 4.1의 `docker run --rm --network none`(`tbg`와 `md` 세트의 원본·PPT 폴더 넷과 `env.example`을 읽기 전용으로 마운트) `lab-second-brain-web:dev pytest backend/tests -m requires_soffice -p no:cacheprovider -rs` → `.venv` 준비와 `playwright install --with-deps chromium` → `.venv/bin/pytest e2e -m e2e -rs` → `data/e2e/logs/`를 아티팩트로 올린다 → `.venv/bin/pytest e2e -m ui -rs` → `data/e2e/shots/`와 `data/e2e/logs/`를 아티팩트로 올린다 |

- `frontend` 작업도 저장소 전체를 체크아웃한다. vitest가 `../backend/tests/data/`의 벡터를 읽는다(5.3).
- `docker` 작업의 compose 명령에는 `--env-file env.example`을 준다. 저장소에 `.env`가 없고 `docker-compose.yml`은 `VAULT_PATH`가 없으면 파일을 읽지 못하기 때문이다(4.4). 빌드 자체는 변수를 읽지 않는다. 이미지 안의 테스트는 `docker-compose.dev.yml`이 붙이는 이름 `lab-second-brain-web:dev`의 이미지로 4.1의 명령을 그대로 쓴다. 각 `pytest e2e` 실행은 시작할 때 `data/e2e/`를 비우므로, 다음 실행 전에 로그를 올린다.
- `docker` 작업은 Linux에서 root가 아닌 uid와 바인드 마운트로 돌기 때문에 6.2의 P7을 실제 소유권으로 검사한다. arm64 빌드는 Step 5의 로컬 실행이 맡는다.
- 6.2의 P6(이미지에 `.env` 없음)과 P10(저장소가 깨끗함)은 `.venv/bin/pytest e2e -m e2e -rs` 안에 있어 따로 단계를 두지 않는다. `develop.md`가 요구한 "pytest, 프런트엔드 타입 검사와 빌드, docker build 검증"은 세 작업에 그대로 들어 있다.

## 9. 문서 구성

### 9.1 `README.md`

| 절 | 내용 |
|---|---|
| 소개 | 무엇을 하는 앱인지 세 문장, 화면 캡처 한 장(S-01) |
| 3분 시작 | 필요한 것(Docker와 compose v2, git). `git clone` → `cp env.example .env` → `mkdir -p data/vault data/user_profiles` → `docker compose up -d --build` → `http://localhost:8080`. 샘플은 기본 세트 `md`(apoE2–FH 단백질 복합체의 실제 MD 데이터, `computational-sim`)로 뜬다는 안내. 첫 기동 뒤 몇 분 안에 `raw` 런 1건(`SIM-261112-02`)의 분석과 샘플 덱 가져오기가 자동으로 끝난다는 안내. 샘플 볼트에서 해 볼 일 다섯 가지(노트 편집, Quick-Capture, 분석된 두 런의 값과 퀵룩 비교, PPT 후보 승인, 계보 보기). 회귀 테스트용 `tbg` 세트로 띄우는 `.env`의 네 값(2장). 첫 빌드 시간은 `numbers.md`의 N-11로 적는다 |
| 내 데이터 연결 | `.env`의 네 경로(실제 데이터는 절대 경로로 적는다. 화면은 적은 문자열을 그대로 보여 준다, 2장), 원본과 PPT 폴더가 읽기 전용이라는 점, PPT는 감시 폴더의 프로젝트별 하위 폴더에 둔다는 점(D-16), `raw_path`를 원본 루트 기준 상대 경로로 적는 규칙(D-13), `PUID`와 `PGID`, 이미 쓰던 Obsidian 볼트의 편입 절차(`02` 8.3. 이미 Git 저장소인 볼트는 먼저 커밋해 작업 트리를 깨끗하게 한다) |
| 동료 온보딩: 내 프로파일로 5분 안에 시작 | ① 복제와 `.env` ② 설정 화면에서 내장 프로파일 복제 ③ `data/user_profiles/<id>/profile.yaml`에서 엔티티, 폴더, 필드 고치기 ④ 설정 화면의 검증 결과를 보고 활성화 ⑤ Quick-Capture로 첫 노트. 프로파일의 `plugins/*.py`는 앱과 같은 권한으로 실행되므로 신뢰하는 사람의 프로파일만 설치하라는 경고(`01` 11장) |
| 화면 안내 | 일곱 화면과 명령 팔레트를 화면마다 한 단락으로 |
| Claude와 MCP | 키 설정(선택)과 키가 없을 때 꺼지는 기능, `04` 5.5의 연결 명령 세 개, 읽기 전용 도구 다섯 개 |
| Obsidian과 함께 쓰기 | 같은 폴더를 Obsidian으로 열 수 있다는 점. obsidian-skills 설치 명령 두 줄: `claude plugin marketplace add obsidianmd/obsidian-skills`, `claude plugin install obsidian@obsidian-skills --scope project`. 첫 명령은 등록만 하므로 둘 다 필요하다 |
| obsidian-headless(선택, 호스트 쪽 도구) | 이미지에 넣지 않는 이유(라이선스 표기가 UNLICENSED, 공개 베타, Sync 구독 필요, 네이티브 모듈). 호스트 명령 `npm install -g obsidian-headless` → `ob login` → `ob sync-list-remote` → `ob sync-setup --vault "<이름>" --path "$VAULT_PATH" --device-name lab-second-brain` → `ob sync --path "$VAULT_PATH" --continuous`. 주의: 먼저 백업한다, 같은 기기에서 데스크톱 Sync와 함께 돌리지 않는다, `.git`과 `.labsb`는 동기화되지 않는다, `.canvas`는 나중 수정이 이긴다, 동기화하는 기기끼리 볼트 Git을 push·pull하지 않는다 |
| 아키텍처 | 구성 그림 한 장(Mermaid), 구성요소 표, Obsidian 공개 도구 네 가지(JSON Canvas, knap, pele, defuddle)를 쓰는 위치, 보안 경계(루프백 게시, 읽기 전용 마운트, 쓰기 경로 하나) |
| 업데이트 | `git pull` → `docker compose up -d --build`. `.env`, `data/vault`, `data/user_profiles`는 Git이 무시하는 경로라 그대로 남는다. 상태 볼륨은 기동할 때 변환되고 지워도 다시 만들어진다(`02` 8.2). 볼트의 `format_version`이 앱보다 높으면 읽기 전용으로 열린다(`02` 8.1). 사용자 프로파일의 `schema_version`이 맞지 않으면 설정 화면의 검증 결과에 나온다(`01` 1.2) |
| 백업과 복구 | 볼트 Git의 스냅샷과 롤백, 호스트 git은 `log`, `diff`, `push`에만 쓴다는 규칙(`02` 7.1), 상태 볼륨은 지워도 된다는 점, 슬라이드 PNG와 플롯은 볼트 Git에 들어가지 않는다는 점(개요 9장 2) |
| 개발 | 3장의 명령 블록, 테스트 계층, 종단 테스트 실행 방법 |
| 문제 해결 | 포트 충돌(`APP_PORT`), 권한(`PUID`), 변경이 늦게 보임(`WATCH_MODE=poll`), 슬라이드 그림 없음(설정 화면의 도구 상태), `VAULT_PATH` 오류 문구, `docker compose config` 출력에 키가 보인다는 경고 |
| 라이선스 | MIT. 묶어 배포하는 도구의 라이선스 목록. `md` 샘플 데이터는 MIT가 아니라 CC BY 4.0이고, 6.3의 출처(Zenodo 레코드, 만든 사람, 논문)와 가공했다는 사실을 적는다 |

obsidian-headless는 `develop.md`가 통합 대상으로 들었지만 위 이유로 앱이 호출하지 않는다. README의 안내가 통합의 전부다.

### 9.2 `CLAUDE.md`(저장소 루트)

이 저장소에서 일하는 Claude Code가 읽는 규칙이다. 60줄을 넘기지 않고 다음 순서로 쓴다.

1. **기준 문서**: 명세의 위치와, 코드와 명세가 다르면 명세를 먼저 고친다는 규칙.
2. **명령**: 3장의 설치, 실행, 검사 명령.
3. **지켜야 하는 규칙**: 볼트 파일은 `VaultWriter`로만 쓴다(D-03). 현재 시각은 `now_local()`로만 얻는다. 폴더는 고정 경로가 아니라 역할로 부른다. frontmatter는 줄 단위 패처로만 고친다. 자식 프로세스는 `run_tool`로만 실행한다. Node 도구를 전역에 설치하지 않는다.
4. **형식 규칙과 obsidian-skills**: Obsidian Markdown, Bases, JSON Canvas, knap 템플릿, defuddle을 다룰 때는 `obsidian:obsidian-markdown`, `obsidian:obsidian-bases`, `obsidian:json-canvas`, `obsidian:knap`, `obsidian:defuddle` 스킬을 먼저 읽는다. `obsidian:obsidian-cli`는 데스크톱 앱이 있어야 해서 쓰지 않는다. 설치 명령은 README와 같다.
5. **테스트**: 이름 규칙, 새 함수마다 테스트 하나, 네트워크 금지, 적합성 벡터는 한 벌.
6. **Git**: Conventional Commits, 단계 브랜치, 요청 없이는 push하지 않는다.
7. **손대지 않는 것**: `.env`, `data/`, `backend/requirements*.txt`(컴파일로만 바꾼다), `sample_ppt_watch/*.pptx`(스크립트로만 다시 만든다).

## 10. 발표자료 준비 (Step 7, D-32)

덱은 Figma Slides로 만들고 한국어, 16:9, 1920×1080이다. 파일은 사용자의 팀 Drafts에 두고(개요 9장 6, 검토 필요) 분량은 참고 발표자료와 비슷하게 맞춘다. 사용자의 이전 덱이 볼트 설계를 소개한 방식(표지, 목차, 번호 붙은 섹션, 요약)으로 이 앱을 소개한다. 모든 본문 슬라이드는 섹션 태그, 쪽 번호, 출처 줄, "주제: 주장" 형식의 제목, 한 줄 리드, 그리고 카드·표·번호 단계 중 하나를 가진다. 서식은 장식 없이 글자의 크기와 굵기, 가는 선으로만 구분한다.

### 10.1 구성안 (검토 필요)

| # | 섹션 | 제목 | 목적 | 레이아웃 |
|---|---|---|---|---|
| 1 | — | Lab Second Brain Web: 브라우저에서 쓰는 연구 노트 | 표지. 제목, 발표자, 날짜 | L1 |
| 2 | — | 목차 | 네 섹션과 쪽 번호 | L2 |
| 3 | 01 배경과 원칙 | 배경: 볼트 설계는 있었지만 쓰는 환경이 사람마다 달랐다 | 이전 발표 뒤에 남은 문제(설치, 플러그인, 스크립트 의존) | L3 |
| 4 | 01 | 목표: 명령 한 줄로 띄우고 브라우저 하나로 쓴다 | 요구 다섯 가지(로컬 우선, Obsidian 호환, 프로파일 교체, AI는 제안만, 되돌릴 수 있음) | L3 |
| 5 | 01 | 공통 원칙: 사람이 쓴 것은 AI가 덮어쓰지 않는다 | 세 주체와 정책 표의 요약 | L4 |
| 6 | 02 구조 | 구성: 컨테이너 하나와 폴더 넷 | 브라우저, 앱, 볼트, 원본, PPT, 상태의 관계 | L6 |
| 7 | 02 | 도구: Obsidian 공개 도구 네 가지를 그대로 쓴다 | JSON Canvas, knap, pele, defuddle이 쓰이는 자리 | L4 |
| 8 | 02 | 볼트 구조: 폴더는 역할로 부른다 | 역할 목록과 `evidence-lab`의 실제 폴더 | L4 |
| 9 | 02 | 프로파일: 연구 분야는 폴더 하나로 바꾼다 | 프로파일 팩의 구성과 내장 세 가지의 비교 | L4 |
| 10 | 02 | 안전장치: 모든 쓰기는 한 길로 지나간다 | 정책 확인 → 스냅샷 → 쓰기 → 감사 기록 → 커밋 | L5 |
| 11 | 03 기능 | 작업 공간: 쓰면서 그림과 링크를 바로 본다 | 편집기, Mermaid, 위키링크 | L7 |
| 12 | 03 | Quick-Capture: 양식에서 노트가 만들어진다 | 템플릿, 폼, 생성된 노트 | L7 |
| 13 | 03 | 측정 분석: 원본은 읽기만 하고 결과만 적는다 | 분석 전 노트 → 플러그인 → 플롯과 YAML | L7 |
| 14 | 03 | PPT 수집: 발표자료가 슬라이드 단위 근거가 된다 | 감시, 해시, PNG, 가져오기 노트 | L7 |
| 15 | 03 | 지식 연결: 확실한 것은 자동으로, 추론은 승인으로 | 두 트랙과 승인 화면 | L7 |
| 16 | 03 | 계보와 교차 질의: 소자 하나에서 원재료까지 따라간다 | 계보 그래프, `.canvas`, 프리셋 표 | L7 |
| 17 | 03 | 되돌리기: AI의 작업은 묶음 단위로 되돌린다 | 스냅샷 목록과 롤백 미리보기 | L7 |
| 18 | 03 | AI의 역할: 읽고 제안하되 고치지 않는다 | 인용이 붙는 답변, 읽기 전용 MCP 도구, 키 없는 모드 | L4 |
| 19 | 03 | 사용 예: 측정 하나가 발표 슬라이드와 이어지기까지 | 다섯 단계의 흐름 | L5 |
| 20 | 04 검증과 확장 | 검증: 여섯 시나리오를 컨테이너에서 자동으로 확인했다 | 6.1 표의 요약과 테스트 수 | L4 |
| 21 | 04 | 확장: 동료는 프로파일을 복제해 5분 안에 시작한다 | 온보딩 다섯 단계 | L5 |
| 22 | 04 | 한계: 하지 않은 것을 분명히 한다 | Zotero 직접 연동과 원격 접속을 뺀 이유, 확인하지 못한 항목 | L3 |
| 23 | — | 요약 | 주장 세 줄 | L8 |

### 10.2 글자 규칙 (검토 필요)

크기는 1920×1080 화면의 px이다. 글꼴은 본문 `Noto Sans KR`, 식별자와 코드 `JetBrains Mono` 한 가지씩만 쓴다.

| 분류 | 크기 | 굵기 | 줄 높이 | 쓰는 곳 |
|---|---|---|---|---|
| 대제목 | 96 | Bold(700) | 110% | 표지 제목, 요약 슬라이드의 세 줄 |
| 중제목 | 56 | Bold(700) | 120% | 각 슬라이드의 제목 |
| 소제목 | 36 | SemiBold(600) | 130% | 카드 제목, 표 머리글, 단계 이름, 목차 항목 |
| 본문 | 28 | Regular(400) | 150% | 리드 문장, 카드 본문, 표 셀, 단계 설명 |
| 캡션 | 20 | Regular(400) | 140% | 섹션 태그, 쪽 번호, 출처 줄, 캡처 설명 |

다섯 가지 밖의 크기와 굵기는 쓰지 않는다. 강조는 굵기를 바꾸지 않고 강조색으로 한다. 한 슬라이드의 본문은 9줄을 넘기지 않고, 넘으면 슬라이드를 나눈다.

### 10.3 선, 간격, 색

- **영역**: 슬라이드를 머리(섹션 태그와 쪽 번호), 제목(제목과 리드), 본문, 바닥(출처 줄)의 네 영역으로 나눈다. 영역 사이에는 전체 폭의 1 px 선을 긋는다.
- **여백과 간격**: 좌우 96, 위 64, 아래 56. 본문은 12단 격자(단 사이 24)에 맞춘다. 간격은 8, 16, 24, 48, 96만 쓴다.
- **카드**: 배경, 테두리 상자, 그림자, 둥근 모서리를 쓰지 않는다. 카드는 위쪽 1 px 선, 소제목, 본문으로 이루어지고 카드 사이는 48을 띄운다.
- **표**: 가로 선만 쓴다. 머리글 아래는 글자색 1 px, 행 사이는 선색 1 px이다. 세로 선과 줄무늬 배경은 쓰지 않는다. 숫자 열만 오른쪽으로 맞춘다.
- **번호 단계**: 번호는 소제목 서식의 숫자이고 원이나 화살표 도형을 쓰지 않는다. 단계 사이는 세로 1 px 선으로 나눈다.
- **색**: 배경 `#FFFFFF`, 글자 `#1A1A1A`, 보조 글자 `#6B6B6B`, 선 `#D0D0D0`, 강조색 하나 `#1F5FBF`. 강조색은 슬라이드마다 한 곳(주장의 핵심 낱말, 표의 한 행, 캡처 위의 사각형 하나)에만 쓴다. (검토 필요)
- **화면 캡처**: 1 px 선색 테두리를 두르고 비율을 바꾸지 않는다. 그림자와 기기 틀을 쓰지 않는다. 캡처 아래에 캡션 한 줄을 둔다.
- **쓰지 않는 것**: 그라데이션, 아이콘 장식, 배경 그림, 이모지, 애니메이션, 가운데 정렬(표지 제외).

### 10.4 레이아웃

| 번호 | 이름 | 구성 |
|---|---|---|
| L1 | 표지 | 대제목, 본문 한 줄(부제), 캡션(발표자, 날짜). 선 하나 |
| L2 | 목차 | 섹션 번호와 이름(소제목), 쪽 번호(캡션)를 한 줄씩 |
| L3 | 카드 | 2~4열의 카드 |
| L4 | 표 | 전체 폭의 표 하나. 최대 7행 |
| L5 | 번호 단계 | 가로로 3~5단계 |
| L6 | 그림 | 왼쪽 8단에 구성 그림(선과 글자만), 오른쪽 4단에 설명 |
| L7 | 캡처와 설명 | 왼쪽 8단에 화면 캡처, 오른쪽 4단에 번호 붙은 설명 세 개 이하 |
| L8 | 요약 | 대제목 서식의 세 줄 |

### 10.5 Step 5에서 모을 화면 캡처

계층 3이 6.1의 흐름 중에 찍는다. 모두 샘플 볼트, 밝은 화면, 1600×900에 배율 2다. 화면 이름은 `develop.md`의 일곱 화면이다.

| 번호 | 화면 | 상태 | 슬라이드 |
|---|---|---|---|
| S-01 | Overview | 샘플 볼트로 처음 뜨고 안정 대기가 끝난 상태 | README |
| S-02 | Settings(`env` 탭) | 도구 세 가지가 모두 사용 가능, 호스트 경로 네 개가 보임 | 6 |
| S-03 | Workspace | 프로젝트 노트, 편집기와 미리보기가 나란히, Mermaid 그림이 보임 | 11 |
| S-04 | Workspace | 위키링크로 이동한 측정 노트, 백링크 패널이 열림 | 11 |
| S-05 | Workspace 위의 Quick-Capture 창 | 측정 템플릿의 폼을 채운 상태(만들기 전) | 12 |
| S-06 | Workspace | PPT 가져오기 노트, 슬라이드 PNG가 보임 | 14 |
| S-07 | Approvals | 대기 후보 1건, 슬라이드 그림과 근거 문장이 보임(승인 전) | 15 |
| S-08 | Workspace | 승인 뒤의 지식 노트, 연결 3건 | 15 |
| S-09 | Tables | 새로 만든 `status: raw` 측정 행과 "분석 실행" 버튼(누르기 전) | 13 |
| S-10 | Workspace | 분석 뒤의 측정 노트, 플롯과 채워진 YAML | 13 |
| S-11 | Lineage | `device-lineage-eln`, 소자 하나를 원재료까지 추적한 상태 | 16 |
| S-12 | Lineage | 계보 `.canvas`를 열고 노드 하나를 선택한 상태 | 16 |
| S-13 | Tables | `top_icrn_short` 프리셋의 결과 | 16 |
| S-14 | Settings(`profiles` 탭) | 프로파일 세 가지와 복제 버튼 | 9, 21 |
| S-15 | Overview | 스냅샷 목록과 롤백 미리보기 대화상자 | 17 |
| S-16 | Assistant | 인용이 붙은 답변. 키가 있어야 하므로 사람이 찍는다 | 18 |
| S-17 | 명령 팔레트 | 열린 상태, 검색어 한 낱말 | 12, 19 |

### 10.6 Step 5에서 모을 숫자

덱에 쓰는 숫자는 모두 `docs/presentation/numbers.md`에 값, 얻은 명령, 날짜, 앱 저장소의 커밋 해시와 함께 적는다. 덱의 출처 줄은 이 번호를 가리킨다. 재지 않은 숫자는 덱에 쓰지 않는다.

| 번호 | 숫자 | 얻는 방법 | 슬라이드 |
|---|---|---|---|
| N-01 | 백엔드 테스트의 통과 수와 전체 수 | `pytest backend/tests`의 마지막 줄 | 20 |
| N-02 | 프런트엔드 테스트의 통과 수 | `npm test`의 요약 | 20 |
| N-03 | 종단 테스트와 화면 스모크의 통과 수 | `.venv/bin/pytest e2e -m e2e -rs`, `.venv/bin/pytest e2e -m ui -rs` | 20 |
| N-04 | 적합성 벡터의 통과 수(OFM 77, 캔버스 유효 22와 무효 34) | 5.3의 테스트 | 7, 20 |
| N-05 | 이미지 크기(arm64, amd64) | `docker image inspect -f '{{.Size}}' lab-second-brain-web:local` | 6 |
| N-06 | 시작부터 준비까지 걸린 시간 | `docker compose up -d --wait`의 소요 시간 | 6 |
| N-07 | 샘플 볼트의 노트 수, 색인을 처음부터 다시 만드는 데 걸린 시간 | 안정 대기 뒤 호스트 볼트의 `.md` 파일 수, P9에서 기동부터 `index: ready`까지 잰 시간 | 8 |
| N-08 | 샘플 덱의 슬라이드 수, Track A 연결 수, 후보 수, 첫 기동부터 안정 대기가 끝날 때까지 걸린 시간 | ③의 결과, 5.4의 픽스처가 잰 시간 | 14, 15 |
| N-09 | 측정 분석 1건의 소요 시간과 채워진 필드 수 | ④의 `GET /api/measurements/result`의 `last_run.duration_ms`와 `fields` | 13 |
| N-10 | 롤백 한 번이 되돌린 파일 수와 소요 시간 | ⑥의 `RollbackResult.reverted`의 길이, 요청에 걸린 시간 | 17 |
| N-11 | 새로 복제한 폴더에서 첫 화면까지 걸린 시간(이미지 빌드 포함, 이미지가 있을 때) | README의 3분 시작을 그대로 수행 | 21 |

## 부록: 구현 반영 기록

승인된 설계와 구현이 다른 곳을 이 문서에 반영한 목록이다. 본문은 지금 동작만 적고, 무엇이 바뀌었는지는 여기에만 적는다.

| 절 | 바뀐 내용 | 이유 |
|---|---|---|
| 1. 저장소 구조(트리) | `backend/settings.py`, `app_context.py`, `api/deps.py`와 라우터 수 19, `core/`의 `audit_log.py`·`index_schema.py`·`profile_*`·`filter_expr.py`·`note_creation.py`·`table_service.py`·`lineage_service.py`, `workers/`의 `jobs.py`·`ppt_*`·`knowledge_*`, `tests/worker_fakes.py`와 `data/api/routes.json`, `frontend/`의 `.prettierignore`·`router.tsx`·`test/routes.ts`, `make_sample_deck.py`를 `-m`으로 실행한다는 점을 더했다 | 저장소의 실제 파일(`backend/`, step-4-frontend의 `frontend/`, `sample_ppt_watch/make_sample_deck.py`) |
| 1. 저장소 구조(볼트 쓰기 모듈) | 볼트 파일을 쓰는 모듈에 `audit_log.py`를 더했다 | `test_vault_writes_only_through_writer.py`의 `ALLOWED_WRITERS`, 개요 D-03 |
| 1. 저장소 구조(`.gitignore`) | `data/`를 `/data/`로 고치고 그 이유와 `.worktrees/`를 더했다 | 저장소의 `.gitignore`. 앵커 없는 `data/`가 `backend/tests/data/`를 무시했다(wave-2A, 개요 D-27) |
| 2. 환경 변수(공통 규칙) | 설정 로더 `build_settings`가 모든 변수를 한 번 읽고 오류를 모아 알린다는 점, 빈 값은 기본값이고 `ALLOWED_HOSTS`만 예외라는 점, 키는 `Settings` 밖이라는 점을 더했다 | `backend/settings.py`, `main.py`의 수명 주기. wave-2B가 빈 값의 처리를 물었다 |
| 2. 환경 변수(`APP_PORT` 행) | 로컬 실행에서는 형식만 검사하고 쓰지 않는다고 적었다 | `settings.py`의 `_parse_port`. `Settings.app_port`를 쓰는 코드가 없다 |
| 2. 환경 변수(`LSB_DEV`, `LSB_REQUIRE_SOFFICE` 행) | `LSB_DEV`의 `0`·빈 값과 그 밖의 값, `LSB_REQUIRE_SOFFICE`를 각 테스트가 본다는 점을 더했다 | `settings.py`의 `_parse_dev_flag`, `test_ppt_watcher.py`의 `real_renderer`, `test_seed_first_tick.py` |
| 4.1 Dockerfile(단계 표) | `frontend` 단계의 빌드 내용과 `/app/frontend/dist`, `runtime`이 넣지 않는 파일, `dev` 단계의 root 전환·`--no-deps`·`pyproject.toml` 복사를 적었다 | 저장소의 `Dockerfile`. pytest가 `pyproject.toml` 없이 마커를 몰랐다(docker-build.md 6장) |
| 4.1 Dockerfile(`.dockerignore`) | 목록을 실제 항목으로 고쳤다(`.env`·`.env.*`, `**/*.pyc`, `.worktrees`, `.claude`, `**/.DS_Store`) | 저장소의 `.dockerignore`. 빌드 문맥에 288 MB의 `.worktrees/`가 들어갔다(docker-build.md 6장) |
| 4.1 Dockerfile(이미지 안의 테스트) | 이미지에 `sample_raw_data/`, `sample_ppt_watch/`, `env.example`이 없어 네 테스트 모듈이 수집에서 실패하고, `requires_soffice` 테스트는 저장소를 마운트해 돌린다는 항목을 새로 넣었다 | docker-build.md 6장·7장 1, wave-3C 4장. 수집 실패는 이미지와 같은 파일 구성으로 재현했다 |
| 4.1 Dockerfile(빌드 결과와 확인 표) | "빌드해 보지 못했다"와 예상 크기 문단을 잰 값(빌드 시간, 이미지 크기, 도구 버전, LibreOffice 버전이 빌드마다 바뀔 수 있음)으로 바꾸고, 확인 표에 결과 열을 더했다 | docker-build.md 1~4장(arm64 빌드, `soffice`·`pdftoppm`·글꼴·uid·`create_host_path` 확인) |
| 4.2 `docker-compose.yml` | "컨테이너를 실제로 띄운 것은 아니다"를 컨테이너에서 확인한 마운트·변수·볼륨 모드와 Step 5에 남은 확인으로 바꾸고, 버려진 작업이 배치 잠금을 쥐면 30초 보장이 없다는 문장을 더했다 | docker-build.md 4장, 개요 D-25, `supervisor.py`의 `STOP_GRACE_S` |
| 4.3 `docker-compose.dev.yml` | `app`에 `image: lab-second-brain-web:dev`를 더하고 그 이유를 적었다 | 저장소의 `docker-compose.dev.yml`. 같은 태그면 dev 빌드가 배포 이미지를 덮었다(docker-build.md 6장) |
| 4.4 기동 실패와 도구 능력 보고(기동 실패 표) | `VAULT_PATH`가 없을 때 먼저 나오는 경고와 409 `adoption_unsafe_git_config`를 더했다 | docker-build.md 5장, `api/errors.py`, 개요 D-10 |
| 4.4 기동 실패와 도구 능력 보고(`knap` 행) | PPT 가져오기와 주간 점검도 `knap_unavailable`로 실패한다고 더했다 | `ppt_watcher.py`, `vault_auditor.py`의 `KnapError` 처리, wave-3C 4장 |
| 5.2 계층 1의 규칙(앱 픽스처) | `app_settings`, `app_ctx`, `api_client`와, `create_app`의 설치 목록 기본값은 비어 있고 모듈 수준 `app`만 기본 목록을 쓴다는 항목을 새로 넣었다 | `backend/tests/conftest.py`, `backend/main.py`. 기본값으로 두면 `test_api_git.py`가 25초에서 146초로 늘었다(wave-3C 2장 결정 1) |
| 5.2 계층 1의 규칙(LibreOffice) | `requires_soffice` 테스트를 실제 이름으로 적고, 샘플 덱을 쓴다는 점과 파일 시스템 때문에 건너뛰는 테스트를 적었다. "`sample_ppt_watch/`에 의존하지 않는다"를 지웠다 | `test_ppt_watcher.py`, `test_seed_first_tick.py`, `test_paths.py`·`test_api_notes.py`·`test_vault_writer.py`·`test_vault_state.py`의 건너뜀 |
| 5.2 계층 1의 규칙(D-03) | 테스트를 정적 검사 하나와 실행 중 검사 두 시나리오로 고쳐 적었다. 변경 API를 하나씩 부르는 시나리오는 없다 | `test_vault_writes_only_through_writer.py`, 개요 D-03 |
| 5.3 적합성 벡터(표) | 태그는 색인에 저장하지 않는다는 점과 vitest가 문서 모양의 무효 캔버스도 왕복시킨다는 점을 더했다 | `vault_indexer.py`의 `extract_tags`(쓰는 곳 없음), wave-2B, step-4-frontend의 `canvasFlow.test.ts` |
| 5.3 적합성 벡터(`routes.json`) | 두 쪽이 함께 쓰는 경로 목록 파일의 문단을 새로 넣었다 | step-4-frontend의 `frontend/src/test/routes.ts`, `backend/tests/test_api_route_list.py`(wave-4C2) |
| 5.4 계층 2와 3의 실행 방식(안정 대기) | 시드 Raman 2건의 분석은 첫 틱이 아니라 둘째 틱(약 60초 뒤)에 돈다고 고쳤다 | `measurement_analyzer.py`의 `RECENT_CHANGE`(10초), `supervisor.py`의 `TICK_INTERVAL_S`(60초). 실제 기동에서 약 78초에 커밋됐다(wave-3C 2장) |
| 6.3 샘플 데이터 계약(시드 후보 행, 스탬프 문장) | 후보의 `confidence`, 파일 경로, Track B 스탬프를 더하고 스탬프를 가진 시드 노트에 후보를 넣었다 | `sample_vault/00_Inbox/PPT_연결검토/…`, `make_sample_deck.py`의 `seed_candidate_text`, `test_seed_candidate_carries_unedited_track_b_stamps` |
| 6.3 샘플 데이터 계약(시드 후보 계산) | 덱을 다시 만들면 `source_sha256`만 바뀐다는 점, 후보를 늘 디스크의 덱에서 다시 계산한다는 점, `python -m` 실행, `--candidate-only`, 후보 파일을 검사하는 두 테스트를 적었다 | `sample_ppt_watch/make_sample_deck.py`, `test_sample_data.py`, wave-3C 1·2장 |
| 1. 저장소 구조(트리) | `backend/services.py`, `live/claude_live_cases.py`, `e2e/__init__.py`를 더했다 | `ServiceKey`를 쓰기 모듈 없이 불러오도록 나눈 모듈(Step 3 수정 3D의 F5), live 테스트(3E의 G5), e2e 패키지(T5.2) |
| 2. 환경 변수(`LSB_LIVE_CLAUDE` 행) | 키를 `ANTHROPIC_API_KEY`로 적었다 | `test_claude_live.py`가 `ANTHROPIC_API_KEY`가 없으면 건너뛴다 |
| 4.1 Dockerfile(`HEALTHCHECK`, 건강 검사) | `--start-interval=1s`와 그 효과를 더했다 | 없으면 첫 검사가 30초 간격 뒤에 와서 `up --wait`가 30초 넘게 걸렸다(Step 5 T5.1). `docker image inspect`의 `StartInterval` |
| 4.1 Dockerfile(키, `.dockerignore`) | `**/.env`, `**/.env.*`와 그 이유를 더했다 | 하위 폴더의 환경 파일이 `COPY`와 Vite 번들로 들어갈 수 있었다(Step 5 T5.1) |
| 4.1 Dockerfile(이미지 안의 테스트) | 이미지를 바꾸지 않고 세 경로를 `/app`에 읽기 전용으로 마운트해 돌리는 명령을 적었다 | 이미지에 샘플 폴더가 없어 테스트를 돌릴 방법이 정해지지 않았다. 소유자 쪽 결정으로 `Dockerfile`의 `dev` 단계 주석과 같은 명령을 설계로 둔다(T5.1) |
| 4.1 Dockerfile(바이트 코드) | 표준 라이브러리를 미리 컴파일하지 않아 플러그인 자식이 뜰 때마다 컴파일한다는 항목을 새로 넣었다 | 기반 이미지가 `.pyc`를 지우고(`docker history`) 자식이 `-B`로 뜬다(3D의 F3) |
| 4.1 Dockerfile(빌드 값, 확인 표) | 이미지 크기를 지금 이미지의 `docker image ls` 값으로 고치고, `passwd`에 없는 uid로 플러그인 실행기가 도는 경로를 적었다 | Step 5에서 다시 빌드한 이미지. 종단 테스트가 호스트 uid로 띄운다(`e2e/conftest.py`의 `docker_env()`) |
| 4.2 `docker-compose.yml` | `VAULT_HOST_PATH: ${VAULT_PATH:-}`, `--wait`와 종료 커밋을 확인하는 곳(5.4, P9), 종료의 25초 기다림과 건너뛴 종료 커밋, 종료 코드 143을 적고 "30초 보장이 없다"를 지웠다 | `docker-compose.yml`(T5.1), `proc.py`의 `KILL_GRACE_S`, `app_context.py`의 `FINAL_HUMAN_COMMIT_WAIT_S`(3D의 F5), `uvicorn`이 받은 신호를 다시 일으킨다(`uvicorn/server.py`) |
| 4.4 기동 실패와 도구 능력 보고 | `VAULT_PATH` 경고 문장을 지우고, 도구 능력 로그 줄의 형식(로거, 소문자, 이유의 괄호)을 적었다 | compose의 `${VAULT_PATH:-}`(T5.1), `ToolCapabilities.log_line()`과 `backend/main.py`(3E의 G1) |
| 5.2 계층 1의 규칙(샘플 데이터 문단) | live 테스트의 위치, 실행 조건, `ANTHROPIC_AUTH_TOKEN`의 처리, 손으로 돌리는 명령, 오프라인 도우미 테스트를 적었다 | `backend/tests/live/`, `conftest.py`의 `SECRET_ENV_NAMES`(3E의 G5) |
| 5.4 계층 2와 3의 실행 방식 | 시작 때의 `down -v`, `LSB_E2E_KEEP`, 실패 로그, `e2e/__init__.py`, 마운트 원본을 비우기만 하는 정리, 전환 대기의 `active_profile` 조건과 HEAD 비교를 두지 않는 이유, 응답 훅, 파일별 실행 순서를 적었다 | `e2e/conftest.py`와 `test_api_*.py`(T5.2). 다시 만든 마운트 원본을 Docker Desktop이 거부했다 |
| 6.1 여섯 시나리오(②, ⑤) | ②의 빈 필수 필드를 측정 폼의 `sample`로, 검증 대상을 폼의 템플릿 파일로 고치고, ⑤는 시드 캔버스가 앱의 배치로 저장돼 첫 이동도 한 줄만 바뀐다고 적었다 | 시료 폼의 유일한 필수 필드 `date`는 비울 수 없다(`profiles/evidence-lab/profile.yaml`). 시드 캔버스는 `05` 5.3 배치다(wave-7 P4, `test_seed_canvas_layout.py`. `e2e/test_api_02_quick_capture.py`, `test_api_05_lineage_canvas.py`) |
| 6.2 시나리오 밖의 종단 검사(P3, P4, P6, P9, P10) | P3의 HTTP 순서, P4의 상태 코드와 오류 코드·CSP 내용·사전 요청·두 번의 헤더 검사, P6의 검사 방법, P9의 틱 워커 대기와 해시 범위, P10을 시작 때와 비교하는 것으로 고쳤다 | `e2e/test_api_07_packaging.py`, `test_api_08_shutdown_restart.py`, `test_api_09_repository_clean.py`(T5.2) |
| 7. 마일스톤(Step 5 완료 조건) | `dev` 이미지 빌드 명령, 세 경로를 마운트한 이미지 안의 테스트 명령, 종단 테스트 명령을 Step 5의 실제 명령으로 고쳤다 | 이미지에 샘플 폴더가 없어 마운트 없는 명령은 수집 단계에서 실패한다(4.1, T5.1) |
| 7. 마일스톤(Step 6 완료 조건) | `git log -p -S"sk-ant-"`의 출력이 없다는 조건을, 찾는 값이 테스트의 가짜 키와 키 형식 설명뿐이라는 조건으로 바꿨다 | 마스킹 코드(`claude_client.py`의 `API_KEY_PATTERN`)와 테스트 픽스처(`claude_fakes.py`의 `TEST_API_KEY` 등)가 `sk-ant-`를 담고 있어 출력이 비는 일은 없다 |
| 8. CI(`docker` 작업) | compose 명령의 `--env-file env.example`, compose로 빌드한 `dev` 이미지, 4.1의 이미지 안 테스트 명령, 로그 아티팩트를 적었다 | `.env` 없이는 compose가 파일을 읽지 못하고, 마운트 없는 테스트 명령은 실패한다. `.github/workflows/ci.yml`과 맞췄다 |
| 3. 로컬 개발 환경(4) 검사) | 프런트엔드 검사에 `(cd frontend && npx prettier --check .)`를 더했다 | 8장 `frontend` 작업과 `.github/workflows/ci.yml`, `CLAUDE.md`가 같은 검사를 돌린다. 세 곳의 명령을 같게 맞췄다 |
| 8. CI(`frontend` 작업) | 타입 검사를 `npx tsc --noEmit`에서 같은 내용의 스크립트 `npm run typecheck`로 바꿔 적었다 | `frontend/package.json`의 `typecheck`가 `tsc --noEmit`이고 3장과 `ci.yml`이 이 스크립트를 쓴다 |
| 4.1(재지 않은 항목) | amd64 빌드와 바인드 마운트의 파일 이벤트·`poll` 비용을 재지 않았음을 적고, 누가 재는지(amd64는 CI `docker` 작업, 이벤트는 macOS의 사람)와 그때까지의 기본값(확인된 플랫폼 arm64, `WATCH_MODE=auto`)을 적음. 빈 캐시 빌드의 날짜, 엔진, 내려받는 것을 더함 | `.research/spec-review/docker-build.md`, wave-5 |
| 5.1, 5.4, 7, 8, 10.6(종단·화면 명령) | 종단과 화면 스모크 명령을 CI와 같은 `.venv/bin/pytest e2e -m e2e -rs`, `.venv/bin/pytest e2e -m ui -rs`로 맞추고, 화면 스모크에 예상 실패가 없다고 적음 | `.github/workflows/ci.yml`. 화면의 콘솔 오류 두 건이 고쳐져(wave-7 P1) 화면 스모크의 `xfail` 표시를 지웠다 |
| 1, 2, 4.1, 4.2, 4.3(샘플 세트) | 기본 샘플 세트를 `md`(`sample_vault_md/`, `sample_raw_data_md/`, `sample_ppt_watch_md/`)로 두고 `tbg`(기존 세 폴더)는 회귀 테스트용으로 남겼다. 트리에 새 폴더 셋, 환경 변수 표에 `SEED_SAMPLE_SET`과 바뀐 기본값(`RAW_DATA_PATH`, `PPT_WATCH_PATH`, `ACTIVE_PROFILE`), `env.example`, 이미지에 두 시드 폴더를 복사하고 `md`의 원본·PPT 폴더를 빼는 것, compose의 기본값, dev compose의 `sample_vault_md` 마운트를 적었다 | 소유자가 단백질 MD 연구자라 첫 화면을 실제 단백질 MD 데이터로 바꿨다(개요 D-33). `backend/settings.py`, `docker-compose.yml`, `docker-compose.dev.yml`, `Dockerfile`, `.dockerignore`, `env.example` |
| 5.2, 5.4, 6.1, 6.2 P10, 8(테스트의 세트 고정) | 백엔드 `app_environ()`, `e2e/compose.env`, CI의 이미지 안 테스트가 `tbg` 세트의 네 값을 명시적으로 고정하고, 여섯 시나리오가 `tbg`로 돈다고 적었다. P10은 두 시드 폴더를 본다 | 기본값이 `md`로 바뀌어도 기존 테스트의 입력이 바뀌지 않게 했다. `backend/tests/conftest.py`, `e2e/compose.env`, `.github/workflows/ci.yml` |
| 6.3 샘플 데이터 계약 | 두 세트의 표와 `md` 세트의 계약(Zenodo 레코드 10.5281/zenodo.7533587, CC BY 4.0과 출처 표기 의무, 계와 실행 조건, 쓰는 원본 파일과 MD5, 런 CSV의 열, 시드 노트, 덱, 시드 후보)을 새로 넣고 기존 내용을 `tbg` 세트 절로 옮겼다. 스탬프, 시드에 넣지 않는 노트, 후보 계산 항목은 두 세트에 적용된다고 적었다 | 개요 D-33 |
| 9.1 README | 3분 시작이 `md` 세트로 뜬다는 안내와 해 볼 일, `tbg`로 띄우는 값, 라이선스 절의 CC BY 4.0 표기를 적었다 | `md` 데이터의 라이선스가 출처 표기를 요구한다(6.3) |
| 6.3 `md` 세트 | apoE2 잔기를 모델에 든 23–162로 고치고, `n_steps`(250 ns), 관측량을 `potential_kJmol`로 둔 이유, 계보 캔버스 1개, 문헌 가져오기 노트는 BibTeX 가져오기 그대로라 DOI·URL만 담고 라이선스는 사람이 쓴 문헌 노트에 적는다는 점, 앱 코드로 만드는 시드 파일과 그 생성 모듈(`sample_ppt_watch_md/make_seed_notes.py`, `make_sample_deck.py`)과 두 테스트 파일을 적었다 | 원자료의 PDB와 `SOURCE.md`가 23–162이고, 골격 RMSD로는 두 런 모두 품질 `check`였으며, 기계 소유 노트의 본문을 손으로 고치면 스탬프가 깨진다 |
| 4.1(이미지 안의 테스트), 5장 단계 5, 8장 `docker` 작업 | 이미지 안 테스트의 `docker run`이 `md` 세트의 `sample_raw_data_md/`와 `sample_ppt_watch_md/`도 읽기 전용으로 마운트한다(`Dockerfile` `dev` 단계 주석, CI, README 같은 명령). 두 폴더는 계속 이미지에 넣지 않는다 | `test_sample_data_md.py`와 `test_seed_first_tick_md.py`가 모듈을 불러올 때 `sample_ppt_watch_md`를 import해 `pytest -m requires_soffice`가 이미지 안에서 수집 단계부터 실패했고(`ModuleNotFoundError`), `md` 첫 틱 테스트는 두 폴더의 덱을 렌더링한다 |
| 2(`SEED_SAMPLE_SET` 행) | `ACTIVE_PROFILE`이 다른 세트에만 적힌 내장 프로파일이면 시드하지 않고 `seed_profile_mismatch`라고 적음 | 예전 `.env`로 새 빈 볼트를 띄우면 `md` 노트가 `evidence-lab` 볼트에 시드됐다(`02` 8.3) |
