# 05. HTTP·WebSocket API

이 문서는 `/api`의 모든 경로와 요청·응답 형식, 오류 모델, 보안 미들웨어, `/ws/events`의 이벤트, JSON Canvas 백엔드(`backend/core/jsoncanvas.py`)를 소유한다.
볼트 쓰기 규칙과 예외 타입은 `02-vault-core.md`, 프로파일 모델은 `01-profiles.md`, 워커의 동작과 작업 결과는 `03-workers.md`, Claude 스트림과 `/mcp`는 `04-claude-mcp.md`가 소유하고 여기서는 경로와 응답 형태만 정한다.

## 1. 공통 규칙

### 1.1 경로, 형식, 표기

- 모든 경로는 `/api` 아래에 있다. 예외는 `/ws/events`(4장)와 `/mcp`(`04` 5.3)다. 프론트엔드와 백엔드가 항상 같은 이미지로 배포되므로 버전 접두는 두지 않는다.
- 라우터는 모듈마다 `backend/api/<모듈>.py` 하나이고 3장의 절 제목에 파일 이름을 적는다. 공통 부분은 `backend/api/security.py`(2장), `errors.py`(1.2), `ws.py`(4장)에 둔다.
- 본문은 UTF-8 JSON이고 키는 snake_case다. 예외는 파일 업로드(`multipart/form-data`), 첨부 응답(바이너리), 어시스턴트 스트림(`text/event-stream`)이다.
- JSON 본문을 읽는 경로에 본문이 있는 요청을 보내면서 `Content-Type`이 `application/json`이 아니면 415 `unsupported_media_type`이다(2.1의 5번 검사). 본문이 있다는 것은 `Content-Length`가 0보다 크거나 `Transfer-Encoding` 헤더가 있다는 뜻이다. `application/json`은 대소문자를 가리지 않고 `; charset=utf-8` 같은 매개변수를 붙여도 된다. `Content-Type`이 없거나 `text/plain`, `application/*+json`이면 415다. 본문이 없는 요청(본문 없는 POST 포함), multipart 업로드 경로, JSON 본문을 읽지 않는 경로, `/mcp`(SDK가 따로 검사한다, `04` 5.3)는 이 검사를 받지 않는다.
- 요청 모델은 모두 Pydantic `extra="forbid"`라서 모르는 키는 422다. `backend/tests/test_api_request_models.py`가 앱의 모든 /api 라우트의 요청 모델(중첩 모델과 union 포함, 29개 라우트의 37개)을 검사한다. 모델이 없는 multipart 업로드(`POST /api/templates/batch/preview`)는 이 검사 밖이다. `actor`, `origin` 같은 주체 필드는 어떤 요청에도 없다(D-04).
- 값이 없는 응답 필드는 생략하지 않고 `null`로 보낸다. 시각은 `now_local()` 기준의 오프셋 포함 ISO-8601 문자열, 날짜는 `YYYY-MM-DD` 문자열이다. `LocalizedText`는 응답에서 항상 `{ko, en}` 객체다. 예외는 3.12의 `profile`(`ProfileSnapshot` 그대로)이고, 그 안의 값은 `profile.yaml`에 적힌 모양 그대로 문자열 또는 `{ko, en}`이다(`01` 1.2).
- 볼트 경로는 URL 경로 성분이 아니라 쿼리 `path`나 본문 필드로 받는다(`/`, 한글, 공백, `#`이 들어 있다). 서버는 NFC로 바꾼 뒤 `resolve_vault_path()`(`02` 1.1)에 넘긴다. 응답의 경로는 볼트 기준 NFC, `/` 구분이다.
- GET과 HEAD는 상태를 바꾸지 않는다. 볼트, `.labsb/`, `app.sqlite`, 프로파일 폴더를 바꾸는 동작은 POST, PUT, PATCH, DELETE로만 둔다. 2.2의 헤더 검사가 이 규칙에 기대고 있다.
- 요청 본문 한도는 JSON 1 MiB, 노트·캔버스의 저장과 생성 12 MiB, 일괄 가져오기 업로드 6 MiB(`03` 2.3의 파일 한도 5 MiB에 multipart 여유)다. 넘으면 413 `payload_too_large`다. (검토 필요)

### 1.2 오류 모델

2xx가 아닌 모든 응답은 아래 봉투 하나다. FastAPI 기본 형식(`{"detail": …}`)은 예외 처리기로 모두 바꾼다.

```json
{"error": {"code": "name_conflict", "message": "A note with this name already exists.",
           "details": {"path": "17_Systems/SYS-001.md"}, "request_id": "0f3c9a1e5b7d4c22"}}
```

- `code`는 기계가 읽는 식별자이고 화면 문구는 `06`의 메시지 객체가 `code`로 고른다. `message`는 로그와 개발자용 영어 문장이다. `details`는 객체 또는 `null`이다. `request_id`는 16자 hex이고 `X-Request-ID` 응답 헤더와 서버 로그에도 같은 값을 쓴다.
- `message`와 `details`에는 스택, 호스트 절대 경로, 환경 변수 값, SDK 예외의 원문을 넣지 않는다. 노트 내용이 들어가는 곳은 409 `write_conflict`의 `current`뿐이다(1.3).
- `GuardrailViolationError`(`02` 3.5)는 `code`를 그대로 쓰고, `details`에 예외의 `details`(예: `pending_id`, `keys`)와 `guardrail: {path, op, origin, path_class, rule}`를 싣는다.
- 다른 문서의 서비스가 정한 코드는 이름을 바꾸지 않고 `code`로 쓴다: `01`의 폼 코드, `02`의 경로·패치·가드레일 코드, `03`의 `KnapRunner`(2.1), 일괄 가져오기(2.3), 분석 판정(3.2), `ClipError.code`(7.3). 아래 표는 그 HTTP 상태를 정한다.

| HTTP | `code` | 원인 |
|---|---|---|
| 400 | `invalid_if_match`, `path_*`(`02` 1.1의 코드 중 아래에 따로 적지 않은 것), `ext_not_writable` | 헤더 형식 오류, `VaultPathError` |
| 403 | `origin_not_allowed`, `csrf_header_missing` | 2.2의 검사 |
| 403 | `02` 3.5의 코드 중 아래에 따로 적지 않은 것, `profile_read_only`, `file_not_editable` | 가드레일 거부, 내장 프로파일 쓰기, 편집 대상이 아닌 프로파일 파일 |
| 404 | `not_found`(없는 API 경로), `path_not_found`, `profile_not_found`, `form_not_found`, `preset_not_found`, `job_not_found`, `notification_not_found`, `conversation_not_found`, `snapshot_not_found`, `pending_not_found`, `attachment_not_found`, `slide_not_rendered`, `deck_not_found`, `clip_expired`, `import_expired` | 대상이 없음 |
| 405 | `method_not_allowed` | 경로는 있고 메서드가 다름 |
| 409 | `write_conflict`, `note_exists`, `file_exists`, `name_conflict`, `name_ambiguous`, `path_ambiguous`, `path_case_conflict`, `generated_file_edited`, `rollback_hold`, `rollback_not_applicable`, `sequence_exhausted`, `no_active_profile`, `plugin_trust_required`, `plugin_files_changed`, `profile_id_taken`, `evidence_not_found`, `confirmation_required`, `claude_disabled`, `vault_not_adoptable`, `adoption_dirty_worktree`, `adoption_unsafe_git_config`, `auto_link_not_found`, `notification_closed`, `batch_partially_committed` | 현재 상태와 충돌 |
| 413 | `payload_too_large`, `size_limit` | 요청 본문과 파일의 크기 한도 |
| 415 | `unsupported_media_type` | 1.1 |
| 421 | `host_not_allowed` | 2.2의 검사 |
| 422 | `validation_error`(`details.errors: [{loc, msg, type}]`), `FrontmatterPatchError`의 코드(`02` 2.3), `frontmatter_invalid`, `ExternalPathError`의 코드(`raw_*`, `02` 1.2), 폼 코드(`unknown_link_target`, `name_token_missing`, `invalid_name`, `name_pattern_mismatch`, `01` 3.2와 4장), `bad_id`, `param_invalid`, `no_action`, `canvas_invalid`, `canvas_unreadable`, `profile_invalid`, `lineage_too_large`, `lineage_empty` | 요청 내용이 규칙에 맞지 않음 |
| 422 | `template_invalid`, `template_data_error`, `template_limit`, `render_output_invalid`; `entity_not_importable`, `duplicate_column`, `too_many_render_errors`, `batch_has_errors`; `not_analyzable`, `no_plugin`, `plugin_untrusted`; `bad_input`, `blocked_address`, `not_html`, `no_content`, `too_large` | `03`의 코드: 템플릿 렌더, 일괄 가져오기, 분석 판정, 클립할 수 없는 주소나 페이지 |
| 428 | `precondition_required` | `If-Match`가 필요한 요청에 헤더가 없음 |
| 500 | `internal`, `knap_usage` | 처리되지 않은 예외와 우리 쪽 결함. 스택은 로그에만 남긴다 |
| 502 | `fetch_failed`, `http_error`(`details.status`) | 클립할 원격 페이지를 가져오지 못함 |
| 503 | `vault_not_ready`, `index_not_ready`(`Retry-After: 2`), `writes_suspended`, `snapshot_failed`, `knap_unavailable`, `bridge_unavailable`, `workers_unavailable`, `frontend_not_built` | 지금은 처리할 수 없음 |
| 504 | `timeout`(클립), `knap_timeout`, `query_timeout` | 시간 제한 초과 |

- 상태는 `errors.py`의 표(`STATUS_BY_CODE`)가 코드로 정한다. 표에 없는 코드로 오류를 만들려면 상태를 함께 줘야 하고, 그렇지 않으면 결함으로 보고 예외가 난다.
- Starlette와 FastAPI가 직접 내는 4xx 가운데 위 표에 없는 상태는 원래 상태를 그대로 두고 `code`만 `bad_request`로 바꾼다. `bad_request`는 `STATUS_BY_CODE`에 없는 일반 코드다. JSON 본문을 UTF-8로 풀 수 없는 경우가 여기에 들어 400 `bad_request`다. JSON 문법 오류는 FastAPI가 검증 오류로 내므로 422 `validation_error`(`type: "json_invalid"`)다.
- 값이 너무 깊게 중첩된 본문은 422 `validation_error`이고 `details`는 `{errors: [{loc: ["body"], msg: "The request nests values too deeply.", type: "json_too_deep"}]}`다. 본문 파싱이 `RecursionError`로 실패한 경우와, 파싱은 되었지만 라우트 코드가 재귀 한도에 걸린 경우가 모두 이것이고, 스택은 WARNING 로그에만 남긴다. 어느 경로에나 적용된다.
- 경로가 다루지 않는 종류의 파일(`.md`가 아닌 파일의 노트 읽기, `.canvas`가 아닌 경로의 캔버스 요청, 후보가 아닌 파일의 승인 요청 등)은 422 `validation_error`이고 `details.errors`에 그 위치를 싣는다.
- 413 `size_limit`는 두 곳에서 나온다. 일괄 가져오기 업로드의 한도(3.4)이면 `details`는 `{limit_bytes, bytes}`, `{limit_rows, rows}`, `{limit_columns, columns}` 중 하나다. 쓰기 정책의 크기 한도(`02` 3.5의 가드레일 코드)이면 `details`는 `{size, limit}`에 `guardrail`이 붙은 것이다. 428의 `details`는 `null`이고, 쓰기 계층이 판정한 경우(알림의 "새 것 채택" 등)는 `{path}`다.
- 422 `param_invalid`의 `details`는 경로마다 다르다. 예를 들어 템플릿 폼, 일괄 가져오기, 웹 클립은 `{field}`, 프리셋 실행은 `{param}`, 승인 큐의 `unlink`는 `{role}`(3.6)이다.
- 409 `batch_partially_committed`는 일괄 가져오기 실행이 노트 일부를 만든 뒤 멈춘 경우다(3.4). `details`는 `{batch_id, created: string[], cause}`이고, `cause`는 멈추게 한 오류의 코드(예: `index_not_ready`, `writes_suspended`. 코드가 없으면 `internal`)다.
- `job_failed`, `worker_disabled`는 HTTP 응답에 쓰이지 않는다. 1.6의 `Job.error.code`(`internal`도 같은 자리에 쓰인다)다. `bad_datetime`은 일괄 가져오기 미리보기 행의 코드다(`03` 2.3).

### 1.3 내용 해시 조건과 충돌 (D-09)

- 노트, 캔버스, 프로파일 파일의 읽기 응답은 본문의 `sha256`과 헤더 `ETag: "<sha256>"`을 준다. 값은 파일 전체 바이트의 SHA-256 소문자 hex다(`02` 6.4).
- 기존 파일을 바꾸는 요청(3장의 표에서 `IM`)은 `If-Match: "<sha256>"`이 필수다. 큰따옴표로 감싼 64자 hex 하나만 받는다. `*`, 약한 검증자(`W/`), 여러 값은 400 `invalid_if_match`이고 헤더가 없으면 428이다.
- 디스크의 해시가 다르면 쓰지 않고 409 `write_conflict`를 돌려준다. D-09가 409로 정했으므로 412는 쓰지 않는다. `details`는 `{path, expected_sha256, actual_sha256, actual_mtime, current: {sha256, text: string | null} | null}`이고 화면이 `current`로 차이를 보여 준다. `text`는 디스크의 파일을 UTF-8로 읽을 수 없으면 `null`이다. 캔버스는 `text` 대신 `document`(파싱한 JSON, 읽을 수 없으면 `null`)를 싣는다. 파일이 없어졌으면 `actual_sha256`, `actual_mtime`, `current`가 모두 `null`이다.
- 성공한 쓰기 응답은 새 `sha256`과 `ETag`를 준다. 클라이언트는 자기가 보낸 텍스트의 해시를 계산하지 않고 이 값을 다음 조건으로 쓴다. 서버가 BOM과 CRLF를 되살리기 때문에(`02` 6.1의 `envelope="keep"`) 두 값이 다를 수 있다.
- 새 파일은 `If-Match` 없이 보내고 배타 생성이다. 대상이 있으면 409 `note_exists`(프로파일 파일은 `file_exists`)다. 덮어쓰기로 바꾸는 옵션은 없다.

### 1.4 목록

- 페이지가 있는 목록은 `{"items": […], "total": n, "limit": n, "offset": n}`이고 쿼리 `limit`(기본 50, 최대 500), `offset`을 받는다. 표에서 "목록(`T`)"이라고 적는다. `total`은 자르기 전의 개수다.
- 한 번에 전부 주는 목록(트리, 프로파일, 프리셋, 캔버스)은 `{"items": […]}`만 주고, 한도에서 잘리면 `truncated: true`를 붙인다. 감사 로그는 `before_seq` 커서로, Git 스냅샷은 `limit`만으로 넘긴다(`02` 5장, 7.4의 인터페이스가 그렇다).

### 1.5 쓰기 주체 (D-04)

라우트 함수가 `WriteOrigin`과 `origin_detail`을 코드의 상수로 넘긴다. 3장 표의 "주체" 열이 그 값이다. API가 직접 여는 배치의 `origin_detail`은 `api:<모듈>.<동작>`이고, 워커를 깨우는 경로의 `origin_detail`은 워커가 정한다(`03`).

| `WriteOrigin` | 경로 |
|---|---|
| `human_edit` | `PUT /api/notes/file`, `PATCH /api/notes/properties`, `POST /api/notes`, `POST /api/notes/trash`, `POST /api/templates/render`, `POST /api/approvals/decide`, `POST /api/approvals/unlink`, `PUT /api/canvas/file`, `POST /api/canvas`, `POST /api/canvas/export-lineage`, `generated_blocked` 알림의 `POST /api/notifications/{id}/confirm`("새 것 채택") |
| `human_triggered` | `POST /api/templates/batch`, `POST /api/clip/save`, `POST /api/measurements/run`, `POST /api/measurements/reanalyze`, `POST /api/approvals/suggest`, `POST /api/audit/run`, `POST /api/ppt/rescan`, `POST /api/git/rollback`, 그 밖의 알림의 `POST /api/notifications/{id}/confirm` |
| `agent` | 없다. API 라우트가 여는 배치는 `agent`를 쓰지 않는다. 자동 실행 워커(주기 틱과 색인 변경으로 넣은 작업)와 지식 노트 동기화(아래)만 쓴다 |

- 계보 내보내기가 `human_edit`인 이유: `02` 3.2의 정책 표에서 `write_canvas`는 `human_edit`만 할 수 있고, 사용자가 누른 "저장"의 결과가 캔버스 파일 하나이기 때문이다.
- `decide`와 `unlink`(3.6)가 이어서 넣는 `knowledge_sync` 작업은 `Job(knowledge_sync, source_path, agent, priority 0)`이다. 지식 노트는 그 요청이 아니라 동기화가 쓰고, 동기화는 언제나 `agent` `worker:knowledge_linker`로 쓴다(`03` 5.1). 요청 자체의 배치(후보 파일의 패치와 생성)는 표대로 `human_edit`다. 이 배치는 `{ppt_review}`의 노트를 바꾸는 `human_edit` 색인 변경이기도 하므로, 지식 링커의 색인 구독이 모든 덱의 동기화 `Job(knowledge_sync, "", agent, priority 0)`을 하나 더 넣는다(`03` 1.1). 그래서 작업 목록에는 `knowledge_sync` 작업이 둘(그 덱의 것과 모든 덱의 것) 보일 수 있다. 키가 달라 1.6의 중복 제거로 합쳐지지 않는다.
- 주체 열이 `—`인 변경 요청은 볼트의 노트를 쓰지 않는다. 대상은 `.labsb/`의 상태 파일, `app.sqlite`, 프로파일 폴더이고 `VaultWriter`와 Git 커밋을 거치지 않는다. 예외는 `POST /api/vault/adoption`으로, `vault.yaml`을 쓰고 저장소가 없으면 `[agent-snapshot] bootstrap` 커밋을 하나 만든다(`02` 7.2, 3.1).
- 테스트: `test_request_models_forbid_origin_fields`(`backend/tests/test_api_request_models.py`, 모든 요청 모델에 `actor`, `origin`, `origin_detail` 키를 넣으면 422이고 볼트는 그대로다), `test_route_origins_match_spec_table`(`backend/tests/test_api_write_origins.py`, 샘플 볼트에서 쓰는 라우트를 모두 실제로 불러 감사 로그, 넣은 작업과 그 배치, 새 Git 커밋에 남은 주체를 위 표와 3장의 "주체" 열과 대조하고, 표의 라우트가 앱의 쓰는 라우트와 같은지 본다).

### 1.6 비동기 작업

워커를 깨우는 경로는 `WorkerSupervisor.submit()`(`03` 1.1)에 작업을 넣고 끝날 때까지 기다리지 않는다. 202와 `{"job": Job}`을 돌려준다.

```json
{"job": {"id": "20261206T101200-3fa9c1", "kind": "analyze", "key": "25_Sim_Runs/SIM-261112-02.md", "state": "queued",
         "deduplicated": false, "created_at": "2026-12-06T10:12:00+09:00", "started_at": null, "finished_at": null,
         "batch_ids": [], "result": null, "error": null}}
```

- `kind`와 `key`는 `03` 1.1의 `Job` 값 그대로다. `kind`는 `analyze`, `ppt_import`, `ppt_rescan`, `knowledge_sync`, `track_b`, `vault_audit`, `analysis_scan` 중 하나다. API가 직접 넣는 것은 `analyze`(3.7), `knowledge_sync`와 `track_b`(3.6), `vault_audit`와 `ppt_rescan`(3.14)이고, 알림의 확인은 저장된 동작의 작업을 넣는다. `state`는 `queued` → `running` 뒤에 `succeeded`, `failed`, `suspended`(쓰기가 중단된 상태라 끝냄, `03` 1.2) 중 하나다. `id`는 `YYYYMMDDTHHMMSS-<6자 hex>`다. `error`는 `{code, message}`다. `error.code`는 워커가 정한 코드(작업 실패나 가드레일 거부의 코드), 결과가 실패인데 코드가 없으면 `job_failed`, 처리되지 않은 예외는 `internal`, 꺼진 워커는 `worker_disabled`이고, `suspended`는 `writes_suspended` 또는 `snapshot_failed`다. `batch_ids`는 그 작업이 연 쓰기 배치의 id이고 3.13의 롤백에 쓴다. `kind`별 동작과 `result`의 형태는 `03`이 소유한다.
- 같은 `(kind, key)`가 이미 큐에 있으면 새로 넣지 않는다(`03` 1.1). 이때 응답은 그 작업과 `deduplicated: true`다. 예외로, 큐에 있는 것이 주기 실행 작업이면 사람이 넣은 작업이 그 자리를 대신한다. API가 넣는 작업은 모두 `priority` 0이다.
- 진행은 WebSocket의 `job.updated`로 알리고, 화면 없이 확인할 때는 `GET /api/jobs/{job_id}`를 쓴다. 작업 기록은 메모리에 최근 200건만 두고 재시작하면 사라진다. (검토 필요)
- 기록과 `job.updated`의 대상은 `priority` 0인 작업(API와 알림 확인이 넣은 것, 색인 변경을 본 워커가 바로 넣은 것, `03` 1.1)뿐이다. 주기 실행 작업(`priority` 1)은 `GET /api/jobs`에 나오지 않고 이벤트도 보내지 않는다.
- 작업을 넣는 경로는 감독자나 그 `kind`의 워커가 없거나 종료 중이어서 작업을 받지 못하면 503 `workers_unavailable`이다(3.6의 `suggest`, 3.7, 3.14의 `audit/run`, `ppt/rescan`). `decide`와 `unlink`가 덧붙이는 동기화 작업은 넣지 못해도 요청을 실패시키지 않고 응답의 `sync`가 `null`이다.

### 1.7 상태 전제

| 상태 | 영향받는 경로 | 응답 |
|---|---|---|
| `VaultStatus.vault`가 `adoption_required` 또는 `unavailable`(`02` 8.3) | 3.1 전부, 3.12의 GET, `GET /api/settings`를 뺀 모든 경로 | 503 `vault_not_ready`(`details.vault`) |
| `vault`가 `read_only`, 또는 `git`·`audit`·`policy`가 정상이 아님 | 읽기는 그대로다. 쓰기는 `VaultWriter`가 `02` 6.2의 규칙으로 거부한다 | 503 `writes_suspended`(`details.reason`) |
| `index`가 `building` | 색인을 읽는 경로: 3.2의 트리, 검색, 이름 제안, 링크, 링크 해석, 관련 슬라이드, 계보 요약, 노트 생성; 3.3의 `by-name`과 `file`; 3.4의 `link-options`, `preview`, `render`, `batch/preview`, `batch`; 3.5의 `save`; 3.6 전부; 3.7의 `pending`; 3.8 전부; 3.9 전부; 3.10의 목록과 계보 내보내기; 3.14의 점검 요약과 보고서 목록. 새 `.md`를 만드는 요청은 이름 유일성 검사와 순번 할당이 색인을 읽기 때문에 여기에 든다(`02` 6.3, 10.3). 클립 미리보기는 색인을 읽지 않는다 | 503 `index_not_ready` |
| 활성 프로파일 없음(`01` 1.2) | 3.4(`validate` 제외), 3.7, 3.8의 프리셋 목록과 실행, 3.9, 계보 내보내기, 점검 요약과 점검 실행 | 409 `no_active_profile` |
| 필요한 서비스가 설치되지 않음 | 작업을 넣는 경로와 3.7 전부(1.6) | 503 `workers_unavailable` |

- `writes_suspended`의 `details.reason`은 볼트 상태로 막힌 경우 `vault_<상태>`(예: `vault_read_only`)이고, `VaultWriter`가 거부한 경우 그 판정의 이유(`vault_*`, `policy_error`, `audit_degraded`, `git_<상태>`)다.
- 3.14의 알림 경로와 3.11의 어시스턴트 경로(`status` 제외)는 해당 서비스가 등록되지 않았으면 결선 결함으로 보고 500 `internal`이다.

## 2. 보안 미들웨어

### 2.1 구성과 순서

`backend/api/security.py`의 순수 ASGI 미들웨어 `SecurityMiddleware` 하나가 정적 파일, `/api`, `/ws`, `/mcp` 전부의 앞에 선다. HTTP 요청, SSE 스트림, WebSocket 핸드셰이크를 같은 코드로 검사한다. 요청마다 id를 붙이고(1.2) 아래 순서로 검사한 뒤 응답에 2.3의 헤더를 붙인다.

| 순서 | 검사 | 대상 | 실패 |
|---|---|---|---|
| 1 | Host 허용 목록 | 모든 HTTP 요청과 WebSocket 핸드셰이크 | 421 `host_not_allowed` |
| 2 | Origin | `/api/` 아래의 POST·PUT·PATCH·DELETE, WebSocket 핸드셰이크 | 403 `origin_not_allowed` |
| 3 | `X-LSB-Request: 1` | `/api/` 아래의 POST·PUT·PATCH·DELETE | 403 `csrf_header_missing` |
| 4 | 본문 크기(1.1) | 본문이 있는 요청. `Content-Length`가 없으면 읽으면서 센다 | 413 `payload_too_large` |
| 5 | 본문의 `Content-Type`(1.1) | 본문이 있고 `application/json`을 밝히지 않은 요청 가운데, 앱이 고를 경로가 JSON 본문을 읽는 것(FastAPI의 본문 필드가 있고 폼·업로드가 아님) | 415 `unsupported_media_type` |

5번은 라우팅 전에 돌므로, 앱의 경로(포함된 라우터를 펼친 것)를 라우팅 순서대로 맞춰 보고 처음으로 완전히 맞는 경로가 JSON 본문을 읽는지 본다. 이 조회는 본문이 있으면서 `application/json`을 밝히지 않은 요청에서만 한다. 4번의 선언된 크기가 먼저라서 너무 큰 `text/plain` 본문은 415가 아니라 413이다.

WebSocket은 실패하면 수락하지 않고 코드 1008로 닫는다(클라이언트는 HTTP 403을 받는다). Host 검사의 실패도 WebSocket에서는 421이 아니라 이 403이다. 거부는 메서드, 경로, Host, Origin과 함께 WARNING 로그에 남긴다. 볼트 쓰기 시도가 아니므로 감사 로그에는 남기지 않는다.

### 2.2 Host, Origin, 커스텀 헤더 (D-01)

- **Host**: `ALLOWED_HOSTS`는 쉼표로 나눈 호스트 이름이고 포트를 적지 않는다. 기본값은 `localhost,127.0.0.1,[::1]`이다. `*`와 빈 목록은 기동 오류다. Host 헤더를 소문자로 바꾸고 포트를 뗀 값이 목록에 있어야 한다. 포트는 어떤 값이든 받는다(`APP_PORT`, 개발 서버의 5173, SSH 터널의 포트가 다르다). Host가 없거나 형식이 틀리면 421이다. `X-Forwarded-Host`는 읽지 않는다.
- 클라이언트 IP로는 판정하지 않는다. 컨테이너 안에서는 모든 요청이 Docker 게이트웨이 주소에서 온 것으로 보인다. 경계는 포트를 `127.0.0.1`에만 게시하는 것(`07`)과 이 Host 검사(DNS rebinding 차단)다.
- **Origin**: 헤더가 있어야 하고 값이 `http://` + 요청의 Host 헤더 값과 정확히 같아야 한다. `null`, 다른 호스트, 다른 포트, 헤더 없음은 모두 거부한다. Host가 이미 허용 목록을 통과했으므로 Origin의 호스트도 허용 목록 안이다.
- **커스텀 헤더**: 값이 정확히 `1`이어야 한다. 이 헤더 때문에 교차 출처 요청은 preflight가 필요하고, 응답에 `Access-Control-*` 헤더가 없어 preflight가 실패한다. 본문 없는 POST(재스캔, 점검 실행, 알림 확인)와 multipart 업로드도 같은 검사를 받는다. 브라우저가 아닌 클라이언트(curl, `07`의 종단 테스트)도 변경 요청에는 `Origin`과 이 헤더를 둘 다 보낸다.
- **CORS 없음**: `CORSMiddleware`는 운영과 개발 어느 쪽에도 넣지 않는다. `/api`의 OPTIONS는 있는 경로면 405(`Allow` 헤더에 그 경로의 메서드), 없는 경로면 404 `not_found`다(2.4의 4번).
- **예외**: `/mcp`와 `/mcp/`, WebSocket 핸드셰이크는 3을 받지 않는다. MCP 클라이언트와 브라우저의 WebSocket은 이 헤더를 붙일 수 없기 때문이다(D-01). Host 검사는 둘 다 그대로 받는다. WebSocket의 Origin은 2가 검사한다. `/mcp`의 Origin은 같은 허용 목록으로 MCP SDK가 검사한다. 허용되지 않은 Origin과 `null`은 403이고, Origin 헤더가 없는 요청(CLI 클라이언트)은 통과한다. SDK는 Content-Type도 검사하고 모든 도구가 읽기 전용이다(`04` 5.3).
- 테스트: `test_unknown_host_returns_421`(정적 파일, `/api`, `/ws`, `/mcp` 각각), `test_unsafe_request_without_lsb_header_returns_403`, `test_every_json_body_route_rejects_text_plain_with_415_and_keeps_vault`, `test_json_body_route_without_content_type_returns_415`, `test_multipart_upload_route_is_not_media_checked`, `test_oversized_text_body_returns_413_before_415`, `test_unsafe_request_with_foreign_origin_returns_403`, `test_ws_handshake_with_foreign_or_missing_origin_rejected`, `test_every_unsafe_api_route_enforces_origin_and_header`(`app.routes`를 돌며 확인), `test_no_response_carries_access_control_headers`.

### 2.3 응답 헤더와 CSP (D-24)

| 헤더 | 값 | 대상 |
|---|---|---|
| `Content-Security-Policy` | 아래 값 | 모든 응답. 첨부 응답은 3.3의 값으로 바꾼다 |
| `X-Content-Type-Options`, `Referrer-Policy`, `Cross-Origin-Resource-Policy` | `nosniff`, `no-referrer`, `same-origin` | 모든 응답. 노트 경로가 든 주소가 외부 링크로 새지 않고, 다른 사이트가 `<img>` 등으로 응답을 끌어가지 못한다 |
| `Cache-Control` | `no-store`(`/api`의 JSON), `no-cache`(SSE, `index.html`), `public, max-age=31536000, immutable`(`/assets`) | 종류별. 첨부는 3.3 |

```text
default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https:;
font-src 'self' data:; connect-src 'self' ws://<Host>; frame-src 'none'; object-src 'none';
base-uri 'none'; form-action 'self'; frame-ancestors 'none'
```

- 헤더는 한 줄로 보낸다. `<Host>`는 2.2를 통과한 Host 헤더 값이다. Host 검사에서 거부된 응답은 믿을 Host가 없으므로 `connect-src 'self'`만 쓴다. `'self'`가 `ws:` 스킴까지 포함하는지는 브라우저마다 달랐으므로 명시한다.
- `Cache-Control`은 라우트가 정한 값이 있으면 그대로 둔다(3.3의 첨부). 없으면 SSE는 `no-cache`, `/assets`의 200 응답은 `immutable`, 그 밖의 HTML은 `no-cache`, `/api` 아래와 JSON 응답은 `no-store`다. `/assets`의 404는 `immutable`을 받지 않는다.
- `script-src 'self'`는 인라인 스크립트와 외부 스크립트를 막는다. 운영 빌드의 `index.html`에는 인라인 스크립트가 없어야 한다(`backend/tests/test_frontend_index_html.py`의 `test_index_html_has_no_inline_script`가 `frontend/index.html`과, 빌드돼 있으면 `frontend/dist/index.html`에서 인라인 스크립트, `on*` 속성, `javascript:` 주소를 찾는다). `frame-src 'none'`이므로 캔버스의 `link` 노드는 iframe이 아니라 링크 카드로 그린다(`06`).
- `style-src 'unsafe-inline'`은 `pele`의 SVG, KaTeX, CodeMirror, React Flow가 인라인 스타일을 쓰기 때문이다. 빼면 `pele` 다이어그램의 색과 모양이 사라지는 것을 조사에서 확인했다. `data:`는 Vite가 4 KB 미만의 글꼴과 이미지를 data URI로 넣기 때문이다.
- `img-src https:`는 클립한 문헌의 원격 그림을 노트 미리보기에 보이기 위한 것이다. 모델 출력(어시스턴트 답변, 후보의 `reason`)에서 원격 이미지를 그리지 않는 것은 `06`의 렌더러가 맡는다. (검토 필요)
- FastAPI의 문서 경로는 운영에서 끈다(`docs_url=None`, `redoc_url=None`, `openapi_url=None`). 개발 모드(`LSB_DEV=1`, `07`)에서만 `/api/docs`와 `/api/openapi.json`을 켜고 이 두 응답에는 CSP를 붙이지 않는다(Swagger UI가 CDN 스크립트를 쓴다).

### 2.4 개발 프록시와 SPA 폴백

개발에서도 브라우저는 한 출처만 본다. Vite의 `server.proxy`가 `/api`, `/ws`(`ws: true`), `/mcp`를 백엔드로 넘긴다. `changeOrigin`은 켜지 않는다. 켜면 Host가 백엔드 주소로 바뀌어 2.2의 검사가 실패하고, 끄면 Host가 브라우저가 보낸 값(`localhost:5173` 등) 그대로라 Origin과 같다. 개발 화면의 HTML은 Vite가 서빙하므로 위 CSP가 붙지 않는다. CSP는 운영 빌드와 Playwright 스모크 테스트(`07`)에서 확인한다.

라우트 등록 순서는 아래와 같고 위가 먼저다.

1. `/api`의 라우터 전부, 2. `/ws/events`, 3. `/mcp`와 `/mcp/`(`04` 5.3).
4. `/api/{rest:path}`와 `/ws/{rest:path}`의 모든 메서드: 404 `not_found`를 JSON으로 돌려준다. 없는 API 경로가 `index.html`로 떨어지지 않는다. 경로는 있고 메서드만 다른 `/api` 요청(OPTIONS 포함)은 405 `method_not_allowed`와 `Allow` 헤더다.
5. `/assets`: `StaticFiles(frontend/dist/assets)`. 없는 파일은 404다. 폴더가 없으면(프론트엔드를 빌드하지 않음) `/assets` 아래는 모두 404다.
6. `frontend/dist` 루트의 파일(`favicon.svg` 등): 기동할 때 읽은 이름과 정확히 같은 경로만 서빙한다. 이름은 `[A-Za-z0-9][A-Za-z0-9._-]*`에 맞는 파일만이다.
7. `GET /{path:path}`: `index.html`을 돌려준다. GET·HEAD가 아니면 405, `frontend/dist/index.html`이 없으면 503 `frontend_not_built`다.

테스트: `test_unknown_api_path_returns_json_404_not_index_html`, `test_deep_link_returns_index_html`, `test_spa_fallback_still_served_after_mcp_routes`(`04`와 같은 테스트).

### 2.5 API 키와 비밀 값이 응답에 드러나는 범위

- `ANTHROPIC_API_KEY`에 관해 응답이 말하는 것은 `ClaudeStatus`의 네 필드(`enabled`, `model`, `reason`, `last_error`)뿐이다(`04` 1.2, 6장). 키의 값, 일부, 길이, 해시, 읽어 온 위치를 내는 경로는 없다. 키나 모델을 받는 경로도 없다. 바꾸려면 `.env`를 고치고 다시 시작한다.
- `GET /api/settings`와 `GET /api/capabilities`는 정해진 항목만 낸다: `CLAUDE_MODEL`, `TZ`, `WATCH_MODE`, `ALLOWED_HOSTS`, 화면 표시용 호스트 경로 넷(`*_HOST_PATH`, D-13, 3.14). 환경 변수 전체를 내는 경로는 없다. Git 원격은 이름만 낸다(URL에는 토큰이 들어 있을 수 있다).
- 테스트 `test_api_responses_never_contain_api_key`: 키를 `sk-ant-test-SENTINEL`로 띄우고 모든 GET 경로와 대표 오류 응답에 `SENTINEL`이 없음을 확인한다.

## 3. 경로 표

표기: `Q`는 쿼리, `B`는 JSON 본문, `MP`는 multipart, `IM`은 `If-Match` 필수(1.3)다. 응답 열에 상태 코드가 없으면 200이다. 타입 정의에서 타입을 적지 않은 필드는 문자열이다. 오류 열에는 그 경로에 고유한 것만 적는다. 다음은 공통이라 적지 않는다: 2.1의 421·403·413, 422 `validation_error`, 1.7의 상태 전제, 경로를 받는 요청의 `path_*`, 볼트에 쓰는 요청의 가드레일 코드와 `writes_suspended`, `IM` 요청의 428과 409 `write_conflict`.

### 3.1 상태, 볼트 편입, 작업 (`system.py`)

| 메서드 | 경로 | 요청 | 응답 | 주체 | 오류 |
|---|---|---|---|---|---|
| GET | `/api/health` | 없음 | `{"status": "ok"}`. 프로세스가 떠 있으면 항상 200이다(컨테이너 헬스체크용) | — | 없음 |
| GET | `/api/status` | 없음 | `Status` | — | 없음 |
| GET | `/api/capabilities` | 없음 | `Capabilities` | — | 없음 |
| GET | `/api/vault/adoption` | 없음 | `{preview: AdoptionPreview, profiles: ProfileInfo[]}` | — | 409 `vault_not_adoptable`, `adoption_unsafe_git_config`(`details.keys`) |
| POST | `/api/vault/adoption` | `B {profile_id}` | `Status` | — | 404 `profile_not_found`; 409 `vault_not_adoptable`, `adoption_dirty_worktree`(`details.paths`), `adoption_unsafe_git_config`(`details.keys`) |
| GET | `/api/jobs` | `Q state?, kind?, limit?, offset?` | 목록(`Job`), 최근 것부터 | — | 없음 |
| GET | `/api/jobs/{job_id}` | 없음 | `{job: Job}` | — | 404 `job_not_found`(`details.job_id`) |

```ts
Status = VaultStatus /* 02 8.3의 필드 그대로 */ & { active_profile: string | null, claude: ClaudeStatus /* 04 1.1 */, workers: WorkerStatus[] /* 03 1.1 */, open_notifications: number }
Capabilities = { version, dev: boolean, tools: { knap: boolean, clip_bridge: boolean, ppt_render: boolean, reasons: Record<string, string> } /* 03 1.4 */, roots: Record<"raw" | "ppt_watch", { mounted: boolean, host_display: string }>, limits: { max_note_bytes: number | null, max_attachment_bytes: number | null, batch_max_rows: number, batch_max_bytes: number, question_max_chars: number } }
AdoptionPreview = { md_count: number, canvas_count: number, git_layout: "absent" | "directory" | "file", git_branch: string | null, dirty_count: number | null, dirty_paths: string[], adoptable: boolean, has_obsidian: boolean, initial_commit_files: number | null, initial_commit_bytes: number | null, largest_files: [{ path, bytes: number }], nfd_names: number, symlinks: number, frontmatter_errors: number }   // 02 8.3
```

- `Status`의 `VaultStatus` 부분에는 `02` 8.3의 `reason`도 들어 있다. `limits.max_note_bytes`와 `max_attachment_bytes`는 쓰기 정책이 오류 상태인 동안 `null`이다. `batch_max_rows`는 2,000, `batch_max_bytes`는 5 MiB, `question_max_chars`는 4,000이다.
- 작업 경로 둘은 `backend/api/jobs.py`에 있고 볼트 상태와 상관없이 답한다. 작업 서비스가 없으면 목록은 비어 있다.
- `tools`는 기동할 때 만든 `03` 1.4의 값이다. 거짓인 도구에 기대는 경로는 503(`knap_unavailable`, `bridge_unavailable`)으로 답하고 화면은 이 값으로 버튼을 미리 끈다. Claude 사용 가능 여부는 `Status.claude.enabled`다. Overview의 KPI는 3.14의 `GET /api/audit/summary`가 준다.
- `roots.raw.host_display`와 `roots.ppt_watch.host_display`는 compose가 넘긴 `RAW_DATA_HOST_PATH`, `PPT_WATCH_HOST_PATH`의 값이다(개요 6장). 값은 `.env`에 적힌 문자열 그대로라서 상대 경로일 수 있고, 화면은 받은 대로 보여 준다(`07` 2장). 호스트 쪽 경로를 화면에 보여 주는 데만 쓰고(상태 표시, 설정 화면, `raw_path` 배지, D-13) 서버는 이 값으로 파일을 열지 않는다. 변수가 없으면(로컬 실행) 그 루트의 절대 경로다(`02` 1.2). 그래서 값은 항상 문자열이다.
- 편입은 `adoption_required` 상태에서만 된다. POST는 `vault.yaml`을 만들고 저장소를 초기화하거나 편입한 뒤 색인을 시작한다(`02` 8.3). 볼트가 이미 Git 저장소이면 작업 트리가 깨끗해야 한다(D-10). 판정은 `02` 7.2의 것이다. 앱의 제외 블록을 `<STATE_PATH>/tmp/`의 임시 파일에 쓰고 `-c core.excludesFile=<그 파일>`을 더한 `status --porcelain=v1 -z --untracked-files=all`의 출력이 비어야 하며, 이때 저장소에는 아무것도 쓰지 않는다. 앱이 편입 뒤 어차피 제외할 경로(`.DS_Store`, `.obsidian/workspace*.json`, `.trash/` 등)의 추적되지 않은 파일은 변경으로 세지 않고, 추적 중인 파일의 수정은 센다. 깨끗하지 않으면 POST는 아무것도 쓰지 않고 409 `adoption_dirty_worktree`로 거부하며 `details.paths`에 바뀐 경로를 싣는다. GET은 이때도 200이고 `preview.dirty_paths`(앞 200개, `02` 8.3)에 같은 판정의 경로 목록이 있다. 이때 `preview.adoptable`은 `false`다. 화면은 그 목록을 보여 주고 먼저 커밋하거나 되돌리라고 안내한다. 저장소의 설정에 명령을 실행하게 하는 키가 있으면(`02` 7.1) GET과 POST 모두 409 `adoption_unsafe_git_config`이고 `details.keys`에 그 키를 싣는다. POST는 `profile_id`를 먼저 확인한다(없으면 404). 성공하면 `profiles.changed`와 `status.changed`를 보낸다. 테스트는 `02`와 함께 쓴다: `test_adopt_repo_with_only_app_excluded_untracked_files_is_clean`, `test_adopt_repo_with_modified_tracked_file_is_refused`.

### 3.2 노트 (`notes.py`)

| 메서드 | 경로 | 요청 | 응답 | 주체 | 오류 |
|---|---|---|---|---|---|
| GET | `/api/notes/tree` | `Q kinds?`(쉼표로 구분, 기본 `md,canvas`, `attachment`를 더할 수 있다) | `{folders: string[], items: TreeFile[], truncated}` | — | 없음 |
| GET | `/api/notes/file` | `Q path` | `NoteDoc`, `ETag` | — | 없음 |
| PUT | `/api/notes/file` | `Q path`, `IM`, `B {text}` | `SaveResult`, `ETag` | `human_edit` `api:notes.save` | 422 `encoding` |
| PATCH | `/api/notes/properties` | `Q path`, `IM`, `B {set: [{key, value, type?}], remove: string[]}` | `SaveResult & {properties: Property[]}` | `human_edit` `api:notes.properties` | 422 `FrontmatterPatchError`의 코드, `fm_error`의 코드 |
| POST | `/api/notes` | `B {path, text?}` | 201 `SaveResult & {filled_keys: string[]}` | `human_edit` `api:notes.create` | 409 `note_exists`, `name_conflict` |
| POST | `/api/notes/trash` | `IM`, `B {path}` | `{path, trashed_to}` | `human_edit` `api:notes.trash` | 없음 |
| GET | `/api/search` | `Q q`(1–200자), `mode?`(`all`\|`any`), `types?`, `folder?`, `limit?`(기본 20, 최대 100), `offset?`(최대 1,000,000) | 목록(`SearchHit`, `02` 9.4) | — | 없음 |
| GET | `/api/notes/names` | `Q q, types?, kind?`(`note`\|`file`\|`any`, 기본 `note`), `limit?`(기본 20, 최대 50) | `{items: NameHit[]}` | — | 없음 |
| GET | `/api/notes/links` | `Q path` | `{outlinks: Outlink[], backlinks: Backlink[], truncated}` | — | 없음 |
| GET | `/api/notes/resolve` | `Q target`(링크 글자), `from?`(그 링크가 든 노트의 경로) | `{path: string \| null, ambiguous: boolean}` | — | 없음 |
| GET | `/api/notes/related-slides` | `Q path` | `{items: RelatedSlide[]}` | — | 없음 |
| GET | `/api/notes/lineage-summary` | `Q path` | `LineageSummary` | — | 없음 |
| GET | `/api/pending/{pending_id}` | 없음 | `PendingDetail` | — | 404 `pending_not_found`(`details.pending_id`) |

```ts
TreeFile = { path, name, ext /* 점 없이: "md", "canvas", "png" */, type: string | null, title /* 없으면 name */, mtime, size: number, generated_by: string | null, fm_state: "ok" | "none" | "error" | null }
NoteDoc = { path, name, sha256, mtime, size: number, text: string | null, body_offset: number | null, fm_state: "ok" | "none" | "error", fm_error: string | null, type: string | null, properties: Property[], entity: { profile_id, type, label: LocalizedText, fields: FieldDef[] } | null, path_class: string | null, generated: { generated_by, edited: boolean, pending_id: string | null } | null, read_only: null | "encoding" | "too_large" }
SaveResult = { path, name, sha256, mtime, changed: boolean, fm_state, fm_error: string | null }
NameHit = { name, path, title, type: string | null, ext, unique: boolean }
Outlink = { name, path: string | null, field: string | null, kind: "property" | "body" | "embed", subpath: string | null, display: string | null, line: number | null, ambiguous: boolean, target_type: string | null }
Backlink = { name, path, title, type: string | null, field: string | null, kind: "property" | "body" | "embed", line: number | null }
RelatedSlide = { import_path, deck, slide_number: number, image_path: string | null, link_method: string | null, evidence_sentence: string | null, candidate_path: string | null }
LineageSummary = { type: string | null, profile_id: string | null, in_active_profile: boolean, parents: [{ field, parent_type, cardinality: "one" | "many", required: boolean, items: [{ name, path: string | null, type: string | null, status: string | null }] }], children: [{ type, field, total: number, items: [{ name, path, status: string | null }] }], warnings: [{ code, field: string | null }] }
PendingDetail = { id, path, reason: "stamp_missing" | "body_edited", created_at, origin_detail, action, dismissed: boolean, current: { sha256, text: string | null } | null, proposed: { sha256, text } }
```

- `Property`는 `02` 2.2의 속성 객체이고 파일의 키 순서로 온다. `FieldDef`는 `01` 2.4의 키를 그대로 쓰고 `status` 필드의 `values`에는 `status_enum`을 넣는다. `path_class`는 `02` 3.2의 클래스이고 쓰기 정책이 오류 상태이거나 어느 클래스에도 들지 않으면 `null`이다. `generated`는 `generated_by`가 비어 있지 않을 때만 있고 `generated.edited`는 `02` 4장의 본문 해시 비교 결과다. `pending_id`는 그 경로에 닫히지 않은(`dismissed`가 아닌) 대기 항목이 있을 때만 값이 있다. `body_offset`은 `text`에서 본문이 시작하는 위치이고 UTF-16 코드 단위로 센다(화면의 JavaScript 문자열 인덱스와 같다). `TreeFile`과 `NameHit`의 `ext`는 점 없는 확장자다.
- **트리**는 `Indexer.tree()`(`02` 9.6)가 색인에서 만든다. 파일이 없는 폴더와 색인 제외 폴더(`02` 9.5)는 나오지 않는다. 파일 20,000개에서 자른다. (검토 필요) `kinds`에 모르는 값이 있으면 422 `validation_error`다. `title`은 frontmatter의 제목이 없으면 `name`이다.
- **읽기**는 `.md`만 받고 다른 확장자는 422 `validation_error`다. 색인에 없는 파일(템플릿 폴더)도 경로가 해석되면 읽는다. `fm_error`가 `encoding`이거나 크기가 `limits.max_note_bytes`를 넘으면 `text`는 `null`이고 `read_only`에 이유를 적는다.
- **저장**(`PUT`)은 `overwrite(envelope="keep")`다(`02` 6.1). frontmatter가 오류 상태가 되는 텍스트도 저장하고 응답의 `fm_state`로 알린다(사람의 원문 편집, `02` 2.1). 디스크의 파일이 UTF-8이 아니면 422 `encoding`으로 거부한다.
- **Properties 편집**(`PATCH`)은 `patch_frontmatter()`만 부른다. `set`의 항목은 속성 객체에서 `key`, `value`, `type`만 읽는다. 타입은 프로파일의 선언, 요청의 `type`, 값의 JSON 타입(문자열은 `text`, 전체가 `[[…]]`이면 `link`, 숫자는 `number`, 불리언은 `bool`, 배열은 `list`) 순으로 정한다. `fm_state`가 `error`인 노트와 `issue`가 `nested`, `multiline`, `unquoted_wikilink`인 키는 422다. 코드는 앞의 것이 그 `fm_error`, 뒤의 것이 `target_nested`(`nested`, `unquoted_wikilink`)와 `target_multiline`이다. 같은 키가 `set`과 `remove`에 겹치면 `invalid_key`, 값이 정해진 타입에 맞지 않으면 `invalid_value`다(모두 422). `If-Match` 비교가 이 검사들보다 먼저라서 낡은 해시는 422가 아니라 409 `write_conflict`다.
- **생성**(`POST`)은 `.md` 경로와 선택적인 초기 텍스트를 받는 배타 생성이다. basename은 볼트에서 유일해야 한다(`01` 4장). `filled_keys`는 `WriteResult.filled_keys` 그대로이고, 내용의 `type`이 엔티티일 때 빈 필수 키에 `⟦?⟧`를 넣은 결과다(`02` 10.2). 값이 있으면 화면은 노트를 다시 읽는다. 템플릿으로 만드는 노트는 3.4를 쓴다. **휴지통**은 `.md`와 `.canvas`를 받는다(D-30). `trashed_to`는 `.trash/` 아래의 표시용 경로이고 복원 경로는 없다(`02` 6.1).
- **이름 제안**(`Indexer.suggest_names()`)은 `[[` 자동완성과 Properties의 링크 입력이 쓴다. `name_key`의 접두 일치, 부분 일치 순이고 같은 순위에서는 `mtime`이 최근인 것이 먼저다. `unique: false`면 편집기가 경로 형태(`[[폴더/이름]]`)로 넣는다. `kind=file`은 `.md`가 아닌 파일이다(`![[` 완성용). `q`는 필수지만 빈 문자열을 받고, 그때는 모든 이름이 일치한다(`[[`를 막 친 상태). 폼의 선택지(`options_filter` 적용)는 3.4의 `link-options`가 맡는다.
- **검색**의 `offset`은 1,000,000까지 받고 넘으면 422 `validation_error`다.
- **링크**는 `Indexer.links_of()`가 `idx_links`에서 읽고 방향마다 500개에서 자른다. `Outlink.path`가 `null`이면 끊겼거나 모호한 링크다.
- **링크 해석**(`resolve`)은 화면이 위키링크를 눌렀을 때 열 경로를 묻는 경로다(`06` 3.2). `target`은 `[[ ]]` 안의 글자이고, 서버가 `|` 뒤의 표시 이름과 `#` 뒤의 subpath를 떼고 NFC로 바꿔 `Indexer.resolve_link()`(`02` 9.6)에 넘긴다. 해석 절차는 색인기의 것 그대로다(`02` 9.3). 대상이 하나면 그 `path`(노트가 없으면 `.md`가 아닌 파일일 수 있다)이고, 없으면 `path: null`, 둘 이상이면 `path: null`에 `ambiguous: true`다. 찾지 못한 것은 오류가 아니라 200이다. `from`은 대상이 빈 링크(`[[#제목]]`)를 그 노트 자신으로 풀 때만 쓴다. 대상이 비었는데 `from`이 없으면 `path: null`이다. 해석은 볼트 전체의 이름으로 하므로 그 밖의 결과는 `from`과 무관하다. 테스트: `test_notes_resolve_returns_path_null_or_ambiguous`.
- **계보 요약**은 `entity_for_type()`으로 찾은 엔티티의 `parent_link_fields`와 이 노트를 부모로 가리키는 노트를 색인에서 읽는다. `children[].items`는 앞 20개이고 `warnings[].code`는 `01` 5장의 무결성 코드다. 활성 프로파일이 아닌 타입도 요약하고 `in_active_profile`로 구분한다. 계산은 `LineageService.summary()`이고 `.md`가 아닌 경로는 422 `validation_error`다.
- **관련 슬라이드**는 두 가지를 합친다: 이 노트를 대상으로 적은 `ppt_import` 노트의 슬라이드, 그리고 `{ppt_knowledge}` 노트에서 이 노트로 연결된 슬라이드(자동 연결과 승인된 후보). 읽는 필드는 `03`의 생성 노트 형식을 따른다. 앞의 것은 `link_method`, `evidence_sentence`, `candidate_path`가 모두 `null`이다. 자동 연결(Track A)은 `link_method`가 있고 `candidate_path`가 `null`인 항목이고, 화면은 이 항목에 "연결 해제"를 둔다(3.6의 `unlink`).
- **대기 항목**은 `02` 4장의 `PendingStore.get()`을 읽기만 하고 화면이 `current`와 `proposed`의 차이를 보여 준다. `pending_id`는 `NoteDoc.generated.pending_id`나 가드레일 오류의 `details.pending_id`에서 얻는다. "새 것 채택"과 "내 것 유지"는 `generated_blocked` 알림의 `confirm`과 `dismiss`다(3.14, `03` 8.2). 병합은 에디터에서 `PUT`으로 저장한다.

### 3.3 첨부 (`attachments.py`)

| 메서드 | 경로 | 요청 | 응답 | 주체 | 오류 |
|---|---|---|---|---|---|
| GET | `/api/attachments/by-name` | `Q name` | 파일 바이트 | — | 404 `attachment_not_found`, 409 `name_ambiguous`(`details.paths`) |
| GET | `/api/attachments/file` | `Q path` | 파일 바이트 | — | 404 `attachment_not_found` |
| GET | `/api/attachments/slides/{content_hash}/{n}` | 없음 | PNG | — | 404 `slide_not_rendered` |

- `by-name`은 `![[IV curve.png]]`의 대상을 `02` 9.3의 규칙으로 푼다(`Indexer.resolve_link()`, `02` 9.6). `/`가 있으면 경로, 없으면 파일 이름으로 `.md`가 아닌 색인 파일을 찾는다.
- `file`은 색인이 담을 `.md`·`.canvas`가 아닌 파일만 `resolve_vault_path(purpose="read")`로 연다. 색인의 행을 찾지 않고 `02` 9.5의 제외 규칙을 경로에 바로 적용하므로 Obsidian이 방금 저장한 파일도 다음 대조 전에 나온다. 제외된 경로, `.md`·`.canvas`, 일반 파일이 아닌 것은 404 `attachment_not_found`(`details.path`)다. 응답에 실린 `image_path`(슬라이드 이미지, 분석 플롯)는 이 경로로 가져온다.
- 세 경로는 HEAD와 `Range`도 받고, `If-None-Match`가 `ETag`와 같으면 304다. `slides`는 색인을 읽지 않는다. `content_hash`가 64자 hex가 아니거나 `n`이 1보다 작으면 422 `validation_error`다.
- `slides`는 `<attachments>/PPT_Imports/<content_hash>/slide-NN.png`를 설치된 모든 프로파일의 `{attachments}` 값에서 찾는다. `content_hash`는 64자 hex, `n`은 1 이상의 정수이고 주소에는 0을 채우지 않고 적는다. 파일 이름의 `NN`은 슬라이드마다 두 자리 이상으로 채운 번호다(D-16). `n`이 7이면 `slide-07.png`, 100이면 `slide-100.png`를 찾는다. 파일 이름은 `03` 4.3이 소유한다.
- `Content-Type`은 내용을 보지 않고 확장자로만 정한다. `.png`, `.jpg`·`.jpeg`, `.gif`, `.webp`는 해당 이미지 타입과 `Content-Disposition: inline`, 그 밖(`.svg`, `.html`, `.pdf` 포함)은 `application/octet-stream`과 `attachment`다. 모든 첨부 응답의 CSP는 `sandbox; default-src 'none'`이다. 볼트의 파일이 앱 출처에서 스크립트를 실행하는 문서로 열리지 않는다.
- 캐시는 `ETag: "<size>-<mtime_ns>"`와 `Cache-Control: private, no-cache`다. `slides`는 내용 해시 폴더라 `private, max-age=31536000, immutable`이다. 업로드 경로는 v1에 없다(`02` 1.1).
- 테스트: `test_attachment_svg_is_download_with_sandbox_csp`, `test_attachment_path_into_dot_folder_rejected`.

### 3.4 템플릿과 일괄 가져오기 (`templates.py`)

| 메서드 | 경로 | 요청 | 응답 | 주체 | 오류 |
|---|---|---|---|---|---|
| GET | `/api/templates` | 없음 | `{profile_id, entities: [{type, label, template, quick_capture, name_input: boolean}], quick_actions: [{id, title, action, entity}]}` | — | 없음 |
| GET | `/api/templates/form` | `Q kind`(`entity`\|`action`), `id` | `FormSchema` | — | 404 `form_not_found` |
| POST | `/api/templates/link-options` | `B {form: FormRef, field, values, q?, limit?}`(기본 50, 최대 500) | `{options: [{name, path, title: string \| null, type: string \| null, status: string \| null}], preferred: string[], default: string \| null}` | — | 404 `form_not_found` |
| POST | `/api/templates/preview` | `B RenderRequest` | `RenderPreview`. 쓰지 않는다 | — | 422 폼 코드와 템플릿 렌더 코드(1.2), 503 `knap_unavailable`, 504 `knap_timeout` |
| POST | `/api/templates/render` | `B RenderRequest`. `patch` 동작은 `IM` | `RenderResult`. 생성은 201, 패치는 200 | `human_edit` `api:templates.render` | `preview`의 오류, 409 `name_conflict`, `sequence_exhausted` |
| POST | `/api/templates/batch/preview` | `MP file, entity?, format?, column_map?` | `BatchPreview`(`03` 2.3) | — | 413 `size_limit`; 422 `param_invalid`(`details.field`), `entity_not_importable`, `duplicate_column`, `too_many_render_errors`; 503 `knap_unavailable` |
| POST | `/api/templates/batch` | `B {job_id, skip_invalid: boolean}` | `BatchCommitResult`(`03` 2.3) | `human_triggered` `api:templates.batch` | 404 `import_expired`, 409 `batch_partially_committed`(`details: {batch_id, created, cause}`), 422 `batch_has_errors`, 503 `knap_unavailable` |
| POST | `/api/templates/validate` | `B {text}` | `{valid: boolean, diagnostics: KnapDiagnostic[]}`(`03` 2.1) | — | 503 `knap_unavailable`, 504 `knap_timeout` |

```ts
FormRef = { kind: "entity" | "action", id }            // entity의 id는 타입 이름, action의 id는 quick_actions[].id
FormSchema = { form: FormRef, action: "create" | "patch", entity, title: LocalizedText, name_input: { example: string | null, pattern: string | null } | null, target: { entity, filter: string | null } | null, fields: FormField[] }
FormField = { key, type, label: LocalizedText, required: boolean, required_when: string | null, name_token: boolean, widget: "text" | "select" | "path" | "date" | "datetime" | "number" | "tristate" | "note" | "notes" | "list", values: [{ value, label: LocalizedText }] | null, unit: string | null, link_to: string[] | "any" | null, default: Json | null, dynamic_options: boolean, dynamic_default: boolean }
RenderRequest = { form: FormRef, name?: string, values: Record<string, Json>, target?: string }
RenderPreview = { name, path, text, filled_keys: string[], auto_filled: string[], warnings: string[] }
RenderResult = { op: "create" | "patch", path, name, sha256, filled_keys: string[], auto_filled: string[], warnings: string[] }
```

- `warnings`의 항목은 knap 진단을 `'<줄>:<열> <CODE>: <message>'` 형태로 적은 문자열이다.
- 폼은 활성 프로파일의 엔티티 선언에서 만든다(`01` 3.2). `name_input`은 `filename_template`이 없는 생성 폼에만, `target`은 `patch` 폼에만 있다. `values`의 값은 `01` 3.1의 "넘기는 값"이다(링크는 대괄호 없는 노트 이름). `default`는 `$today`, `$now`를 푼 값이다. `name_token`이 참인 필드는 파일 이름 토큰이라 비울 수 없다.
- `link-options`는 `options_filter`를 적용한 선택지와 `default_query`의 결과를 돌려준다(`01` 3.3). `default`는 조건에 맞는 노트가 정확히 하나일 때의 이름이고, 둘 이상이면 `preferred`에 담아 선택지 맨 위에 올린다. 폼의 다른 값이 바뀔 때마다 화면이 다시 부른다.
- `preview`와 `render`는 `03` 2.2의 같은 흐름을 거치고 `render`만 마지막의 배타 생성을 한다. `auto_filled`는 서버가 `default`와 `default_query`로 채운 키, `filled_keys`는 `⟦?⟧`를 넣은 필수 키다(D-05). `required_when`으로 필수가 된 키와 링크 필드도 들어간다. 필수 필드가 비어 있어도 거부하지 않으므로 화면은 `preview` 결과로 저장 전에 그 사실과 예상 이름을 보여 준다. 순번이 있는 이름은 `preview`에서 `VaultWriter.peek_sequence()`(`02` 10.3)가 준 "지금 만들면 받을 번호"이고 `render`에서 달라질 수 있다.
- 선언에 없는 키와 `owner`가 `plugin`·`system`인 키가 `values`에 있으면 422 `param_invalid`(`details.field`)다(`03` 2.2의 1번).
- `patch` 동작(`set_device_status` 등)은 `target`의 노트에서 폼의 키만 `patch_frontmatter()`로 바꾼다. `target`은 볼트 경로(`/`가 있고 `.md`로 끝남) 또는 노트 이름(대괄호는 뗀다)이고 노트 하나로 풀려야 한다. 풀리지 않거나 여럿이거나 `target_filter`에 맞지 않으면 422 `param_invalid`(`details.field: "target"`)다. `If-Match`가 없으면 428, 낡았으면 409 `write_conflict`(`current` 포함)다. `fill_required()`는 생성에만 쓰이므로 기존 노트의 패치에서는 호출자가 채운다(`03` 2.2). 패치를 적용한 뒤의 값으로 `ProfileRegistry.required_keys(type, values)`를 구하고, 그 가운데 폼의 필드이면서 빈 키를 `"⟦?⟧"`로 적어 `filled_keys`에 담는다.
- `develop.md` 5.6의 두 경로(`POST /api/templates/render`, `POST /api/templates/batch`)는 이름과 뜻을 그대로 두고 쓰지 않는 미리보기 경로 둘을 더했다. 테스트 `test_template_preview_routes_write_nothing`이 미리보기 뒤에 볼트와 Git이 그대로임을 확인한다.
- 일괄 가져오기의 요청은 `BatchImportService.preview()`와 `commit()`(`03` 2.3)의 인자 그대로다. `format`의 기본값은 확장자(`.csv`, `.json`, `.bib`)로 정한다. `bibtex`와 `csl_json`은 `entity`를 받지 않고 `ProfileRegistry.literature()`의 `import_entity`로 만든다. `column_map`은 `{원본 열: 필드 키 | null}`의 JSON 문자열이다. `format`이나 `column_map`이 틀리면 422 `param_invalid`(`details.field`), 업로드가 5 MiB나 2,000행이나 1,000열을 넘으면 413 `size_limit`(1.2의 세 `details` 모양), 고른 형식으로 읽을 수 없는 업로드(UTF-8이 아님, CSV·JSON 문법 오류, 너무 깊게 중첩된 JSON, 객체의 배열이 아닌 JSON)는 422 `validation_error`다. CSV는 머리 줄의 열 수를 행을 읽기 전에 보고, JSON은 객체마다 지금까지 나온 키의 합집합 크기를 본다. 미리보기의 `conflict` 행은 `Indexer.find_by_name()`(`02` 9.6)으로 미리 찾은 이름 충돌이다.
- 여기의 `job_id`는 가져오기 미리보기의 id이고 1.6의 `Job`이 아니다. 미리보기는 만든 뒤 30분 동안 남고 그 시각이 `BatchPreview.expires_at`이다(`03` 2.3). `expires_at`이 지났거나 재시작으로 스테이징이 사라졌으면 404 `import_expired`다. 열 대응을 바꾸려면 `preview`를 다시 부른다.
- 미리보기 하나는 한 번만 실행된다. 실행은 `batch_has_errors` 검사(이때는 미리보기를 그대로 두므로 `skip_invalid: true`로 다시 보낼 수 있다)를 통과하면 첫 쓰기 전에 미리보기를 저장소에서 꺼낸다. 그래서 이미 실행한 미리보기의 두 번째 실행이나 동시에 들어온 실행도 404 `import_expired`이고, 다시 보내도 같은 행이 두 번 만들어지지 않는다. 실행이 끝나면 성공과 실패에 상관없이 스테이징 폴더를 지우고 미리보기를 되돌려 놓지 않는다.
- 실행이 노트 일부를 만든 뒤 멈추면 409 `batch_partially_committed`다. `details.created`는 쓴 볼트 경로를 쓴 순서대로, `batch_id`는 3.13의 롤백에 넘길 배치 id, `cause`는 멈추게 한 오류의 코드다. 아무것도 쓰기 전에 멈추면 그 오류(예: 503 `index_not_ready`)를 그대로 돌려준다. 어느 쪽이든 미리보기는 이미 쓰였으므로 남은 행은 파일을 다시 올려 미리보기부터 한다.
- `POST /api/templates/batch`는 끝날 때까지 기다려 200으로 답한다. 만든 노트는 배치 하나로 묶여 3.13의 롤백 대상이 된다. 행 검사, 스테이징, 순번 경합의 처리는 `03` 2.3이 소유한다(D-14).
- `validate`는 편집 중인 템플릿 텍스트에 `KnapRunner.validate_text()`를 실행한다. 활성 프로파일과 색인 없이 knap만 있으면 된다. 템플릿 오류는 HTTP 오류가 아니라 `diagnostics`다. 프로파일 전체의 검증은 3.12에 있다.

### 3.5 웹 클립 (`clip.py`)

| 메서드 | 경로 | 요청 | 응답 | 주체 | 오류 |
|---|---|---|---|---|---|
| POST | `/api/clip/preview` | `B {url}` | `ClipPreview`(`03` 7.5) | — | `ClipError.code`(아래) |
| POST | `/api/clip/save` | `B {clip_id, target: "literature" \| "inbox", overrides?: {title?, authors?, year?, venue?, doi?, citekey?, name?}}` | 201 `ClipSaveResult`(`03` 7.1) | `human_triggered` `worker:web_clipper` | 404 `clip_expired`; 409 `name_conflict`, `generated_file_edited`; 422 `invalid_name`, `name_pattern_mismatch`, `param_invalid`(`details.field: "target"`) |

- `develop.md` 5.6의 `POST /api/clip` 하나를 `WebClipper.preview()`와 `save()`(`03` 7.1)에 맞춰 둘로 나눴다. `save`는 미리보기에서 본 추출 결과를 `clip_id`로 다시 쓴다. 페이지를 두 번 가져오지 않고, 사용자가 본 내용이 저장된다. `ClipPreview.expires_at`이 `clip_id`가 만료되는 시각이고 그 뒤의 `save`는 404 `clip_expired`다. `ClipPreview.suggested_target`은 화면이 `target`의 처음 값으로 쓴다(`03` 7.5).
- 두 경로는 결과를 기다려 답한다(202가 아니다). 가져오기 한 번의 전체 한도가 20초이고(`03` 7.2) arXiv 주소는 두 번 가져오므로 서버 쪽 최악은 약 40초다(DNS 조회 시간은 한도 밖이다). 화면의 요청 시간 제한은 45초로 둔다. (검토 필요)
- `ClipError.code`의 상태: 422는 `bad_input`, `blocked_address`, `not_html`(`details.detail`), `no_content`, `too_large`, 502는 `fetch_failed`, `http_error`(`details.status`), 504는 `timeout`, 503은 `bridge_unavailable`, 500은 `internal`이다. 원격 페이지가 큰 것은 요청 본문의 413과 구분해 422로 둔다. 웹 클리퍼 서비스가 없으면 두 경로 모두 503 `bridge_unavailable`이다.
- 해석할 수 없는 주소(잘못된 포트, 잘못된 IPv6 표기 등)는 422 `bad_input`이다. 리다이렉트의 `Location`을 해석할 수 없으면 페이지 쪽 문제로 보아 502 `fetch_failed`이고, 해석은 되지만 규칙을 어기는 `Location`은 그 단계의 코드(`http`·`https`가 아닌 주소는 `bad_input`, 막힌 주소는 `blocked_address`)다(`03` 7.2).
- `save`의 `target`에 필요한 프로파일 설정(`literature`는 문헌 블록과 그 가져오기 엔티티, `inbox`는 `{inbox}` 폴더 역할)은 활성 프로파일의 것을 먼저 쓰고, 활성 프로파일에 없으면 그것을 선언한 설치된 다른 프로파일의 것을 쓴다. 어느 프로파일에도 없으면 422 `param_invalid`(`details.field: "target"`)다.
- `target: "literature"`는 `{literature}/@<citekey>.import.md`, `"inbox"`는 `{inbox}` 아래에 만든다(D-15). `@citekey.md`를 만드는 값은 없다. 가져오기 가드, 추출 필드, citekey 규칙, 노트 형식은 `03` 7장이 소유한다.

### 3.6 승인 큐 (`approvals.py`)

| 메서드 | 경로 | 요청 | 응답 | 주체 | 오류 |
|---|---|---|---|---|---|
| GET | `/api/approvals` | `Q decision?`(`pending`\|`approved`\|`rejected`\|`all`, 기본 `pending`), `invalidated?`(기본 `false`), `link_method?`, `source_path?`, `q?`, `limit?`, `offset?` | 목록(`Candidate`)에 `counts: {pending, invalidated, approved, rejected}`를 더한 것 | — | 없음 |
| GET | `/api/approvals/detail` | `Q path` | `CandidateDetail` | — | 404 `path_not_found`, 422 `validation_error`(후보 파일이 아님) |
| POST | `/api/approvals/decide` | `IM`, `B {path, decision: "approved" \| "rejected"}` | `{candidate: Candidate, sync: Job \| null}` | `human_edit` `api:approvals.decide` | `detail`의 오류, 409 `evidence_not_found`(`details.path`) |
| POST | `/api/approvals/suggest` | `B {source_path}` | 202 `{job}` | `human_triggered` `llm:track_b`(후보 갱신과 `track_b_status` 기록은 같은 작업의 `worker:knowledge_linker` 배치, 1.5의 '워커가 정한다') | 404 `deck_not_found`(`details.source_path`), 409 `claude_disabled`, 503 `workers_unavailable` |
| POST | `/api/approvals/unlink` | `B {import_path, slide_number, target_note}` | 201 `{candidate: Candidate, sync: Job \| null}` | `human_edit` `api:approvals.unlink` | 404 `deck_not_found`(`details.import_path`); 409 `auto_link_not_found`(`details: {import_path, slide_number, target_note}`), `note_exists`; 422 `param_invalid`(`details.role`) |

```ts
Candidate = { path, sha256, decision, link_method, slide_number: number, evidence_sentence, target_note, reason, confidence: number | null, invalidated: boolean, slide_hash, source_path, source_sha256, content_hash, target: { name, path: string | null, title: string | null, type: string | null }, slide_image_path: string | null, import_path: string | null }
CandidateDetail = Candidate & { slide_text: string | null, evidence_span: [number, number] | null, target_excerpt: string | null, target_sha256: string | null }
```

- `decision`부터 `content_hash`까지는 후보 파일의 frontmatter 값 그대로다(개요 6장, `03` 5.3). 목록은 색인에서 `type: ppt_link_candidate` 노트를 읽는다. `invalidated: true`인 후보는 기본으로 빠지고 `counts.invalidated`로 따로 센다(`03` 5.5). 쿼리 `invalidated=true`는 "무효가 된 `pending` 후보도 함께 보이기"이고, 무효가 된 것만 거르는 뜻이 아니다. `counts`는 `link_method`, `source_path`, `q`를 적용한 뒤 `decision`과 `invalidated`와 상관없이 센다(무효가 된 `pending`은 `pending`이 아니라 `invalidated`로 센다). 정렬은 `confidence` 내림차순(`null`은 맨 뒤), 경로 순이다. `q`는 근거 문장과 대상 이름의 부분 일치(NFC, 대소문자 무시)다.
- 후보 파일은 심볼릭 링크를 따라가지 않고(`O_NOFOLLOW`) 읽는다. 앱이 읽을 수 없는 파일(읽기 권한이 없음, UTF-8이 아님 등)은 후보가 아닌 것으로 본다. 목록에서 빠지고, `detail`과 `decide`는 422 `validation_error`다. 요청한 경로가 폴더이면 경로 규칙(`02` 1.1)대로 400 `path_is_directory`다. 대상 노트를 읽을 수 없으면 `detail`은 200이고 `target_excerpt`와 `target_sha256`이 `null`이다.
- `evidence_span`은 조회할 때 `find_evidence_span(slide_text, evidence_sentence)`로 구한다(`04` 2.4). 값은 `slide_text`의 코드 포인트 오프셋 `[start, end)`이고 UTF-16 인덱스가 아니다. `slide_text`는 가져오기 노트에 있는 그 슬라이드의 지금 텍스트를 NFC로 바꾼 것이고 오프셋도 이 NFC 텍스트 기준이다. 가져오기 노트나 그 슬라이드가 없으면 `slide_text`와 `evidence_span`이 `null`이다. `target_excerpt`는 대상 노트 본문의 앞 1,200자이고 모델이 쓴 요약이 아니다. (검토 필요)
- `decide`는 후보 파일의 `decision` 줄만 `patch_frontmatter()`로 바꾼 뒤 `KnowledgeLinker.sync(source_path)` 작업을 넣어 돌려준다(`03` 5.1의 즉시 요청). 작업을 넣지 못하면(감독자가 없거나 거부) 결정은 저장된 채로 `sync`가 `null`이다. 받는 값은 `approved`와 `rejected`뿐이고, `pending`으로 되돌리려면 에디터에서 고친다.
- 근거 문장이 지금의 슬라이드에 없으면(`evidence_span`이 `null`) `approved`는 409 `evidence_not_found`다. `invalidated`만으로는 막지 않는다. 슬라이드의 다른 부분만 바뀐 후보는 승인할 수 있어야 하고 그 연결은 `stale`로 표시된다(`03` 5.5). `rejected`는 항상 받는다. (검토 필요)
- `suggest`는 승인 화면의 "추천 실행" 버튼이고 `KnowledgeLinker.run_track_b(source_path, origin=human_triggered)`를 넣는다(`03` 5.4). 검사는 이 순서다: `source_path`의 가져오기 노트가 없으면 404, `ClaudeStatus.enabled`가 거짓이면 아무것도 넣지 않고 409 `claude_disabled`, 작업을 넣지 못하면 503 `workers_unavailable`이다.
- `unlink`는 Workspace 관련 슬라이드 패널의 "연결 해제"이고(`06` 6.2), 후보 파일이 없는 Track A 자동 연결 하나를 푼다(D-17, `03` 5.2). 승인 화면의 목록은 후보 파일만 읽으므로 자동 연결은 거기에 나오지 않는다. `import_path`는 `ppt_import` 노트의 경로, `slide_number`는 0을 채우지 않은 1 이상의 정수, `target_note`는 대상 노트의 이름이나 경로다. 세 값은 3.2의 `RelatedSlide` 가운데 `link_method`가 있고 `candidate_path`가 `null`인 항목에 있다(대상은 조회한 노트다). 서버는 `import_path`의 가져오기 노트에서 그 슬라이드의 자동 연결을 다시 계산해(`03` 5.2) 대상이 같은 것을 찾는다. `target_note`는 볼트에서 노트 하나로 풀려야 하고, 같은 슬라이드와 대상에 이미 승인이나 거절된 후보가 있으면 자동 연결로 보지 않는다. 가져오기 노트가 없거나 앱이 읽을 수 없으면 404 `deck_not_found`, 그런 자동 연결이 없으면(이미 해제한 경우 포함) 409 `auto_link_not_found`다. 후보 파일을 쓸 `{ppt_review}` 폴더는 활성 프로파일의 것을 먼저 쓰고, 없으면 그 역할을 선언한 설치된 다른 프로파일의 것을 쓴다. 어느 프로파일에도 없으면 422 `param_invalid`(`details: {role: "ppt_review"}`)다. 링커가 낸 그 밖의 실패는 1.2 표에 있는 코드면 그 코드(예: 색인이 준비되지 않으면 503 `index_not_ready`)이고, 표에 없는 코드는 결함으로 보아 500 `internal`이다.
- 찾으면 `decision: rejected`인 후보 파일을 `human_edit` 배치에서 배타 생성한다. `link_method`, 근거 문장, 대상 이름, 해시는 요청이 아니라 찾은 연결에서 가져오고, 파일 이름과 키는 `03` 5.2와 5.3이 소유한다. 이어서 `decide`처럼 동기화 작업을 넣어 만든 후보와 함께 돌려준다. 같은 이름의 후보 파일이 이미 있으면 409 `note_exists`(`details.path`)이고, 그 후보를 `decide`로 거절하면 같은 결과가 된다. 지식 노트는 다음 동기화에서 이 연결을 빼고 다시 생성되며 지워지는 파일은 없다. 만든 후보는 승인 화면의 `rejected` 탭에 나오고, "다시 승인"(`decide`의 `approved`)이 연결을 되돌린다.
- `decide`와 `unlink`는 `human_edit`이므로 롤백 보류(`02` 7.4) 중인 후보 경로에도 쓸 수 있고, 쓴 뒤에도 보류는 그대로다. 보류를 푸는 것은 `human_triggered` 쓰기다.

### 3.7 측정 분석 (`measurements.py`)

| 메서드 | 경로 | 요청 | 응답 | 주체 | 오류 |
|---|---|---|---|---|---|
| GET | `/api/measurements/pending` | `Q limit?, offset?` | 목록(`PendingMeasurement`) | — | 없음 |
| POST | `/api/measurements/run` | `B {paths: string[]}`(1–100개) | 202 `{jobs: Job[], rejected: [{path, code}]}` | `human_triggered` `plugin:<id>` | 없음 |
| POST | `/api/measurements/reanalyze` | `B {path, waive: ("overwrite" \| "missing_conditions")[]}` | 202 `{job}` | `human_triggered` `plugin:<id>` | 422 `not_analyzable`, `no_plugin`, `plugin_untrusted`, `raw_*`; 409 `confirmation_required`(`details.conditions`) |
| GET | `/api/measurements/result` | `Q path` | `MeasurementResult` | — | 404 `path_not_found`, 422 `not_analyzable` |

```ts
DataPath = { field, value: string | null, display: string | null, error: string | null }      // error는 02 1.2의 ExternalPathError 코드
PendingMeasurement = { path, name, type: string | null, selector: string | null, plugin: string | null, data_path: DataPath | null, blocked: string | null }
MeasurementResult = { path, name, state: string | null, quality: string | null, quality_reasons: string[], fields: [{ key, value: number | null, unit: string | null }], plots: [{ name, path }], data_path: DataPath | null, last_run: { id, plugin_id, origin, started_at, duration_ms: number | null, outcome: "written" | "rejected" | "failed" | "stale", error_code: string | null, batch_id: string | null } | null }
```

- 대상은 활성 프로파일의 `analysis.entity`이고 `pending`은 `state_field`가 `pending_value`인 노트다. `blocked`는 `03` 3.2의 판정에서 걸린 조건이다: `no_plugin`, `plugin_untrusted`, `needs_path`, `missing_conditions`, `overwrite`, `rollback_hold`, 또는 `data_path.error`의 코드. `null`이면 다음 주기에 스캔이 실행한다. 이 값은 스캔 쪽 판정이라 수동 실행의 판정과 다를 수 있다. `rollback_hold`만 걸린 노트는 수동 실행을 막지 않는다. `run`이 면제 없이 시작하고 성공하면 보류가 풀린다(`03` 3.2). 화면은 이 행의 "분석 실행"을 켜 두고 확인을 받은 뒤 보내며, `needs_path`인 행은 끈다(`06` 9.4).
- 두 POST는 `03` 3.2의 "수동 실행" 판정을 요청 안에서 먼저 하고, 통과한 노트마다 `analyze()` 작업 하나를 넣는다(노트 하나가 배치 하나다, `03` 3.1).
- `run`은 면제를 받지 않는다. 통과하지 못한 노트는 `rejected`에 조건의 이름(위 `blocked`의 값 또는 `not_analyzable`)과 함께 담고 나머지만 시작한다. 처리된 노트는 `overwrite`로 거부된다(D-18).
- `reanalyze`는 화면이 확인을 받은 뒤 부르는 경로이고 `waive`가 사용자가 확인한 조건이다. 남은 조건이 있으면 409 `confirmation_required`와 그 목록을 돌려준다. `needs_path`는 면제할 수 없다. 알림의 "확인 후 실행"(3.14)은 서버에 저장된 `waive`로 같은 함수를 부른다.
- 네 경로 모두 측정 분석기 서비스가 필요하고 없으면 503 `workers_unavailable`이다. `run`과 `reanalyze`는 작업을 넣지 못해도 같은 503이다. `run`은 `paths`의 중복을 NFC로 바꾼 뒤 하나로 줄인다. `data_path`는 분석 대상으로 판정하지 못한 노트(활성 프로파일이나 분석 설정이 없음)에서 `null`이다.
- `result`는 노트가 없으면 404 `path_not_found`, 분석 대상 엔티티의 노트가 아니면 422 `not_analyzable`이다. 색인을 읽지 않는다.
- `fields`는 `output_fields`의 현재 frontmatter 값이다. `quality_reasons`, `plots`, `last_run`은 `analysis_runs`의 최신 행에서 읽는다(`03` 3.3). frontmatter에는 숫자, 상태, 품질만 있다. `plots[].path`는 3.3의 `file`로 가져온다.

### 3.8 표와 교차 질의 프리셋 (`tables.py`)

| 메서드 | 경로 | 요청 | 응답 | 주체 | 오류 |
|---|---|---|---|---|---|
| GET | `/api/tables/types` | 없음 | `{items: [{type, label: LocalizedText \| null, profile_id: string \| null, count}]}` | — | 없음 |
| POST | `/api/tables/query` | `B TableQuery` | `TableResult` | — | 422 `param_invalid`, 504 `query_timeout` |
| GET | `/api/tables/presets` | 없음 | `{profile_id, items: PresetInfo[]}` | — | 없음 |
| POST | `/api/tables/presets/{preset_id}/run` | `B {params: Record<string, Json>}` | `PresetResult` | — | 404 `preset_not_found`, 422 `param_invalid`(`details.param`), 504 `query_timeout` |

```ts
TableQuery = { type: string | null, filters?: [{ field, op: "eq" | "ne" | "lt" | "le" | "gt" | "ge" | "contains" | "exists", value: Json }], columns?: string[] | null, sort?: [{ field, direction: "asc" | "desc" }], limit?: number /* 1–5000, 기본 500 */, offset?: number }
TableResult = { columns: [{ key, type, label: LocalizedText, unit: string | null, declared: boolean }], rows: [{ path, name, type: string | null, values: Record<string, Json> }], total: number, truncated: boolean }
PresetInfo = { id, title: LocalizedText, description: LocalizedText | null, kind: "table" | "sql" | "lineage" | "backlinks", params: ParamDef[] /* 01 6장의 params[] 키 그대로 */, view: { type: "table" } | { type: "bar", x, y } | null }
PresetResult = { kind: "table" | "sql" | "backlinks", columns: [{ key, label /* 일반 문자열 */, type, note: boolean }], rows: Json[][], total: number, truncated: boolean, view: PresetInfo["view"] } | { kind: "lineage", root, graph: LineageGraph }
```

- `types`는 색인에 있는 모든 `type` 값과 그 개수다. 선언이 없는 타입은 `label`과 `profile_id`가 `null`이다. 코어의 예약 타입(`ppt_import`, `ppt_knowledge` 등)도 여기에 나오고 `query`로 조회된다.
- `query`는 `TableService.query()`가 처리한다. MCP의 `query_table`(`04` 5.2)도 같은 함수를 쓰고 `limit`만 200 이하로 좁힌다. 필터는 AND로 묶는다. 연산자의 뜻은 `01` 3.3의 필터 식과 같다: `eq`는 `==`, `ne`는 `!=`, `lt`·`le`·`gt`·`ge`는 `<`·`<=`·`>`·`>=`, `contains`는 `contains`, `exists`는 `value: true`가 `is not empty`, `false`가 `is empty`다. 비교는 `backend/core/filter_expr.py`의 평가기가 하고 같은 문법을 따로 구현하지 않는다. `field`는 속성 키 또는 `name`이다. 타입에 맞지 않는 연산은 422다.
- `columns`의 기본값은 그 타입의 선언 필드에 선언 없는 키를 처음 나온 순서로 더한 것이다. `type: null`이면 모든 노트가 대상이고 기본 열은 없다. `values`의 값은 `02` 2.2의 `value`와 같다(링크는 대괄호 포함). 다만 `issue`가 `uncertain`인 속성은 그 자리에 `"⟦?⟧"`를 넣는다. 스칼라면 값 전체, 목록이면 `⟦?⟧`인 항목만이다. 화면은 이 값을 맨 뒤로 정렬하고 불확실로 표시한다. SQL 뷰에서는 여전히 `NULL`이다. 화면의 다중 필터, 정렬, 그룹은 받은 행에 대해 `06`이 한다.
- 프리셋 실행의 `note` 파라미터는 노트 이름이나 경로를 받는다. `rows`는 `columns` 순서의 배열이다. `note: true`인 열의 셀은 `{name, path: string | null}` 객체이고 나머지 셀은 스칼라 또는 배열이다. `columns[].label`은 `LocalizedText`가 아니라 일반 문자열이다. `backlinks` 결과의 열은 `note`(노트 셀), `type`, `link`에 프리셋의 `columns`가 이어지고, `link` 셀은 `kind` 또는 `kind:field` 문자열이다. 행 수와 시간의 한도는 `01` 6장의 값이고, 시간을 넘기면 `query`와 프리셋 실행 모두 504 `query_timeout`이다.

### 3.9 계보 (`lineage.py`)

| 메서드 | 경로 | 요청 | 응답 | 주체 | 오류 |
|---|---|---|---|---|---|
| GET | `/api/lineage/graph` | `Q` `LineageFilter`의 필드(`types`, `statuses`는 쉼표로 구분) | `LineageGraph` | — | 504 `query_timeout` |
| GET | `/api/lineage/trace` | `Q path, direction?`(기본 `both`), `depth?`(1–10, 기본 10) | `LineageGraph & {root, ancestors: string[], descendants: string[]}` | — | 504 `query_timeout` |

```ts
LineageFilter = { types?: string[], statuses?: string[], q?: string, root?: string, direction?: "ancestors" | "descendants" | "both", depth?: number /* 1–10, 기본 10 */, include_ppt?: boolean /* 기본 true */ }
LineageGraph = { profile_id, columns: [{ type, label: LocalizedText }], nodes: LineageNode[], edges: [{ source, target, field }], missing: [{ from_path, field, target_name }], truncated: boolean }
LineageNode = { path, name, type, title, status: string | null, color: "1" | "2" | "3" | "4" | "5" | "6" | null, column: number }
```

- 그래프는 요청마다 색인에서 계산한다(D-22). 엣지는 `ProfileRegistry.lineage_edges()`(`01` 1.2)가 준 활성 프로파일의 `parent_link_fields`(D-07)와 코어가 더하는 `ppt_import` 엣지(`01` 5장)이고 `source`가 부모, `target`이 자식의 경로다. `LineageService`가 계산하고 MCP의 `get_lineage`(`04` 5.2)도 같은 서비스를 쓴다.
- `columns`는 `lineage_chain`의 순서이고 `ppt_import`는 마지막 열 뒤에 온다. `color`는 엔티티의 `status_colors`에서 온다.
- `types`, `statuses`, `q`(이름의 부분 일치)는 노드를 거르고 양 끝이 남은 엣지만 남긴다. 값의 비교는 3.8과 같은 `filter_expr.py`의 평가기를 쓴다(`01` 3.3). `root`가 있으면 그 노트에서 `direction`으로 `depth`까지 간 부분 그래프에 같은 필터를 건다. 노드는 2,000개에서 자른다. `trace`의 `ancestors`와 `descendants`는 노드 클릭 때 강조할 경로 목록이다. (검토 필요)
- `missing`에는 대상이 노트가 아닌 부모 링크(없는 노트, 노트가 아닌 파일, 둘 이상으로 모호한 이름)가 들어간다. `LineageGraph`에는 경고 필드가 없고 무결성 코드는 3.2의 `LineageSummary.warnings`로만 낸다. `root`나 `trace`의 `path`가 그래프에 없는 노트면 오류가 아니라 노드 없는 그래프다.

### 3.10 캔버스 (`canvas.py`, 5장)

| 메서드 | 경로 | 요청 | 응답 | 주체 | 오류 |
|---|---|---|---|---|---|
| GET | `/api/canvas` | 없음 | `{items: [{path, name, mtime, size, sha256}]}` | — | 없음 |
| GET | `/api/canvas/file` | `Q path` | `CanvasDoc`, `ETag` | — | 422 `canvas_unreadable` |
| PUT | `/api/canvas/file` | `Q path`, `IM`, `B {document}` | `CanvasSaveResult`, `ETag` | `human_edit` `api:canvas.save` | 422 `canvas_invalid`(`details.violations`) |
| POST | `/api/canvas` | `B {path, document?}` | 201 `CanvasSaveResult` | `human_edit` `api:canvas.create` | 409 `note_exists`, 422 `canvas_invalid` |
| POST | `/api/canvas/export-lineage` | `B {path?, filter: LineageFilter, positions?: Record<string, Box>}` | 201 `CanvasSaveResult & {nodes: number, edges: number}` | `human_edit` `api:canvas.export_lineage` | 409 `note_exists`, 422 `lineage_too_large`, `lineage_empty` |

```ts
CanvasDoc = { path, sha256, mtime, document: object, warnings: CanvasViolation[], files: Record<string, { path: string | null, kind: "note" | "image" | "canvas" | "other" | "missing", title: string | null, type: string | null }> }
CanvasSaveResult = { path, sha256, mtime: string | null, changed: boolean, warnings: CanvasViolation[] }
CanvasViolation = { code, scope: "document" | "node" | "edge", element_id: string | null, key: string | null, value: string | null, message }
Box = { x: number, y: number, width?: number, height?: number }
```

`document`는 파싱한 JSON 그대로이고 모델로 바꾸지 않는다. `files`의 키는 `file` 노드의 `file` 값과 그룹의 `background` 값이다. 캔버스의 휴지통 이동은 `POST /api/notes/trash`를 쓴다.

- 목록은 색인의 `.canvas`이고 `name`은 `.canvas`까지 든 파일 이름이다. `sha256`과 `size`는 디스크의 바이트에서 구하고, 그 사이 없어진 파일은 빠진다. `files`의 `title`과 `type`은 색인이 준비되지 않았으면 `null`이다.
- `.canvas`가 아닌 경로는 모든 경로에서 422 `validation_error`다. 요청 본문의 `NaN`·`Infinity`는 422 `canvas_invalid`(`details: {violations: [], reason: "non_finite_number"}`)다. 너무 깊게 중첩되어 읽을 수 없는 파일은 422 `canvas_unreadable`(`reason: "not_json"`)이다.
- `POST /api/canvas`에서 `document`를 빼면 `{}`를 쓴다. 계보 내보내기는 대상 경로가 이미 있으면 그래프를 계산하기 전에 409 `note_exists`다. `CanvasSaveResult.mtime`은 쓴 직후 파일을 찾지 못하면 `null`이다.

### 3.11 어시스턴트 (`assistant.py`)

| 메서드 | 경로 | 요청 | 응답 | 주체 | 오류 |
|---|---|---|---|---|---|
| POST | `/api/assistant/ask` | `B {conversation_id: string \| null, question}`(1–4,000자) | 200 `text/event-stream`. 이벤트는 `04` 3.3 | — | 없음 |
| GET | `/api/assistant/conversations` | `Q limit?, offset?` | 목록(`{id, title, updated_at, turns: number}`) | — | 없음 |
| GET | `/api/assistant/conversations/{id}` | 없음 | `{id, title, model, prompt_version, created_at, updated_at, stale: boolean, turns: [{seq, question, display, stop_reason, created_at}]}` | — | 404 `conversation_not_found` |
| DELETE | `/api/assistant/conversations/{id}` | 없음 | 204 | — | 404 `conversation_not_found` |
| GET | `/api/assistant/status` | 없음 | `ClaudeStatus` | — | 없음 |

- 요청 검증 실패만 스트림 전에 422 JSON으로 답한다. 스트림이 시작된 뒤의 실패는 HTTP 상태가 아니라 `error` 이벤트이고, 키가 없으면 200 스트림에 `disabled` 이벤트 하나다(`04` 1.2, 3.3).
- `display`는 `04` 3.5의 `display_json`이고 색인에 없는 노트의 배지에는 `missing: true`가 붙는다. `stale`은 저장된 `model`이나 `prompt_version`이 현재 값과 달라 이어 갈 수 없다는 뜻이다. 대화는 `app.sqlite`에만 있고 삭제는 그 행을 지운다.

### 3.12 프로파일 (`profiles.py`)

| 메서드 | 경로 | 요청 | 응답 | 주체 | 오류 |
|---|---|---|---|---|---|
| GET | `/api/profiles` | 없음 | `{active: string \| null, items: ProfileInfo[]}` | — | 없음 |
| GET | `/api/profiles/{id}` | 없음 | `ProfileInfo & {profile: object \| null}` | — | 404 `profile_not_found` |
| PUT | `/api/profiles/active` | `B {profile_id}` | `{active, status: Status}` | — | 404 `profile_not_found`, 422 `profile_invalid`, 409 `plugin_trust_required`(`details.files`) |
| POST | `/api/profiles/{id}/clone` | `B {new_id, name?: LocalizedText}` | 201 `ProfileInfo` | — | 409 `profile_id_taken`, 422 `bad_id` |
| GET | `/api/profiles/{id}/files` | 없음 | `{items: [{path, size, sha256, editable}]}` | — | 404 `profile_not_found` |
| GET | `/api/profiles/{id}/file` | `Q path` | `{path, text, sha256, editable}`, `ETag` | — | 403 `file_not_editable`, 404 `path_not_found` |
| PUT | `/api/profiles/{id}/file` | `Q path`, `B {text}`. 기존 파일은 `IM`, 새 템플릿은 헤더 없이 | `{path, sha256, report: ProfileLoadReport}` | — | 403 `profile_read_only`, `file_not_editable`; 409 `file_exists`; 422 `profile_invalid`(`details.report`) |
| POST | `/api/profiles/{id}/validate` | `B {files?: Record<string, string>}` | `ProfileLoadReport`(`01` 1.2) | — | 404 `profile_not_found` |
| GET | `/api/profiles/{id}/plugins` | 없음 | `PluginTrust` | — | 404 `profile_not_found` |
| POST | `/api/profiles/{id}/trust` | `B {files: [{path, sha256}]}` | `PluginTrust` | — | 409 `plugin_files_changed`(`details.files`), 422 `profile_invalid`(`details.report`) |
| POST | `/api/profiles/reload` | 없음 | `{active, items: ProfileInfo[]}` | — | 없음 |

```ts
ProfileInfo = { id, name: LocalizedText, description: LocalizedText | null, source: "builtin" | "user", valid: boolean, errors: [{ code, path, message }], cloned_from: string | null, active: boolean, editable: boolean, trust: "not_required" | "confirmed" | "required" }
PluginTrust = { profile_id, trust: ProfileInfo["trust"], confirmed_at: string | null, files: [{ path, size: number, sha256 }] }
```

- `profile`은 `ProfileSnapshot`(`01` 2장의 모델)을 JSON으로 낸 것이고 유효하지 않은 프로파일은 `null`이다. 화면은 여기서 엔티티, 필드, `lineage_chain`, `status_colors`를 읽는다. 키 이름은 `01` 2장의 표 그대로이고(`model_dump(mode="json")`, `01` 1.2) `entities`는 타입 이름을 키로 한 맵이다. 그래서 `profile.entities[<type>].status_colors`와 `profile.analysis.{entity, state_field, pending_value, quality_field}`로 읽는다.
- 이 절의 경로는 `ProfileRegistry`의 관리 함수(`01` 1.2)를 부른다: `clone`은 `clone()`, `files`는 `list_files()`, `file`의 GET과 PUT은 `read_file()`과 `save_file()`, `validate`는 `validate()`, `plugins`는 `trust_status()`, `trust`는 `confirm_trust()`, `reload`는 `reload()`다.
- 파일의 내용을 읽고 쓰는 대상은 `profile.yaml`과 `templates/<이름>.knap.md`뿐이다(`01` 11장). `plugins/*.py`는 `files`와 `plugins` 목록에만 나오고 내용 요청은 403 `file_not_editable`이다. 내장 프로파일은 읽기만 되고 쓰기는 403 `profile_read_only`다. 그 밖의 `path`는 422 `param_invalid`다.
- 파일 `PUT`의 충돌은 1.3과 같은 409 `write_conflict`이고 `actual_mtime`은 오프셋 포함 ISO-8601이다. 디스크의 파일을 글자로 읽을 수 없으면 `current`가 `null`이다. 있는 파일을 `If-Match` 없이 보내면 409 `file_exists`다. 응답과 `ProfileLoadReport`의 `dir`은 프로파일 루트 아래의 폴더 이름만이고 호스트 경로가 아니다.
- `trust`는 `plugins/`에 일반 `.py` 모듈 말고 다른 것이 든 팩이면 신뢰를 기록하지 않고 422 `profile_invalid`와 보고서를 돌려준다.
- `PUT`은 `01` 1.2의 1·2단계 검증을 통과해야 저장한다. 실패하면 파일은 그대로다. 저장 뒤 레지스트리를 다시 읽고, 필드 타입 선언이 달라졌으면 색인을 다시 만든다. `validate`의 `files`는 저장하지 않은 초안이고 디스크의 파일 대신 그 내용으로 검증한다.
- **활성 전환**: 대상이 `plugins/`에 `.py`가 있는 사용자 프로파일이고 `trust`가 `required`이면 409 `plugin_trust_required`와 파일 목록(`path`, `size`, `sha256`)을 돌려준다. 화면이 목록을 보여 주고 확인받아 `trust`를 부른 뒤 다시 전환한다. 취소하면 아무것도 바뀌지 않는다(`01` 11장).
- `trust`의 `files`는 화면에 보여 준 목록이다. 디스크의 현재 목록이나 해시와 하나라도 다르면 신뢰 기록(`/data/state/plugin_trust.json`, `02` 8.2)에 적지 않고 409 `plugin_files_changed`와 현재 목록을 돌려준다. 확인한 것과 실행되는 것이 같아야 하기 때문이다.
- 전환은 `vault.yaml`의 `active_profile`만 바꾸고 볼트의 노트를 건드리지 않는다(`01` 12장). 색인 재구축이 시작되어 응답의 `status.index`는 `building`이고, 끝나면 WebSocket의 `status.changed`가 알린다. 그동안 색인을 읽는 경로는 503 `index_not_ready`다(1.7). `reload`는 사용자가 호스트에서 프로파일 폴더를 넣거나 고친 뒤에 누른다.

### 3.13 Git (`git.py`)

| 메서드 | 경로 | 요청 | 응답 | 주체 | 오류 |
|---|---|---|---|---|---|
| GET | `/api/git/status` | 없음 | `GitStatus` | — | 없음 |
| GET | `/api/git/snapshots` | `Q limit?`(기본 50, 최대 200), `kind?` | `{items: SnapshotInfo[]}`(`02` 7.4의 필드 그대로) | — | 없음 |
| GET | `/api/git/snapshots/{sha}/files` | 없음 | `{items: [{path, status: "A" \| "M" \| "D"}]}` | — | 404 `snapshot_not_found` |
| GET | `/api/git/snapshots/{sha}/diff` | `Q path` | `{path, patch, truncated}` | — | 404 `snapshot_not_found`, `path_not_found` |
| GET | `/api/git/rollback/preview` | `Q batch_id`(1–64자) | `RollbackResult`(`commit`은 `null`) | — | 409 `rollback_not_applicable` |
| POST | `/api/git/rollback` | `B {batch_id}` | `RollbackResult` | `human_triggered` `system:rollback` | 409 `rollback_not_applicable`, 503 `snapshot_failed`(`details.reason`) |

```ts
GitStatus = { state: "ok" | "locked" | "detached_head" | "operation_in_progress" | "unsupported_layout" | "unsafe_config", branch: string | null, head: string | null, dirty_files: number, remotes: string[], upstream: string | null, ahead: number | null }
RollbackResult = { batch_id, commit: string | null, reverted: string[], skipped: [{ path, reason }], conflicts: [{ path, reason }] }
```

- `sha`는 `^[0-9a-f]{7,40}$`만 받고 맞지 않으면 422 `validation_error`다. `diff`의 `path`가 그 커밋이 바꾼 파일이 아니면 404 `path_not_found`다. 경로는 NFC로 비교하고 응답의 경로도 NFC다. `patch`는 unified diff 텍스트이고 UTF-8 1 MiB에서 글자 경계로 자른다. 화면은 평문으로 그린다.
- `status`는 git이 저장소를 읽지 못하면 오류 대신 `state: "unsupported_layout"`이다. `unsafe_config`는 명령을 실행하게 하는 저장소 설정이 있는 상태다(`02` 7.1).
- 롤백 커밋을 만들지 못하면 503 `snapshot_failed`이고 `details.reason`은 `batch_commit_failed`다. 롤백은 볼트 쓰기이므로 쓰기가 막힌 상태에서는 503 `writes_suspended`다(1.7).
- `preview`는 쓰지 않고 `02` 7.4의 표대로 분류만 한다. 실행은 배치 뮤텍스 안에서 끝까지 하고 200으로 답한다. `conflicts`는 사람이 고쳐서 건드리지 않은 파일이고 강제로 되돌리는 옵션은 없다. `reason`은 `02` 7.4의 값(`already_gone`, `already_reverted`, `modified_after_batch`, `missing`, `unsupported_change`)이다.
- 배치 커밋과 롤백 커밋은 Git이 추적하는 경로만 담는다(`02` 7.3). Git에서 제외된 첨부(슬라이드 PNG, 분석 플롯)는 `files`와 `reverted`에 나오지 않는다. 제외된 경로만 쓴 배치는 커밋이 없어서 스냅샷 목록에 없고, 그 `batch_id`의 `preview`와 롤백은 409 `rollback_not_applicable`이다.
- `remotes`는 이름만이다(2.5). `ahead`는 `upstream`이 있을 때 로컬 참조만으로 센 값이고 fetch는 하지 않는다. push 경로는 없다. 화면은 명령을 안내만 한다.

### 3.14 점검, PPT, 가드레일, 알림, 설정 (`audit.py`, `ppt.py`, `guardrails.py`, `notifications.py`, `settings.py`)

| 메서드 | 경로 | 요청 | 응답 | 주체 | 오류 |
|---|---|---|---|---|---|
| GET | `/api/audit/summary` | 없음 | `AuditSummary`(`03` 6.2의 여덟 건수) | — | 없음 |
| POST | `/api/audit/run` | 없음 | 202 `{job}` | `human_triggered` `worker:vault_auditor` | 503 `workers_unavailable` |
| GET | `/api/audit/reports` | `Q limit?`(기본 20, 최대 500) | `{items: [{path, name, date: string \| null, profile: string \| null, mtime, sha256: string \| null}]}`, 날짜 내림차순 | — | 없음 |
| POST | `/api/ppt/rescan` | 없음 | 202 `{job}` | `human_triggered` `worker:ppt_watcher` | 503 `workers_unavailable` |
| GET | `/api/guardrails/rules` | 없음 | `{policy: "ok" \| "error", load_error: string \| null, rules: object}` | — | 없음 |
| GET | `/api/guardrails/audit-log` | `Q limit?`(기본 200, 최대 1,000), `before_seq?, result?, origin?` | `{items: AuditRecord[], next_before_seq: number \| null}` | — | 없음 |
| GET | `/api/notifications` | `Q state?`(`open`\|`resolved`\|`dismissed`\|`all`, 기본 `open`), `limit?`(기본 100, 최대 500), `before?`(앞 응답의 마지막 `id`) | `{items: Notification[]}`(`03` 8.3의 형태) | — | 없음 |
| POST | `/api/notifications/{id}/confirm` | 본문 없음. `generated_blocked`는 `IM`(현재 파일의 해시) | `{notification: Notification, result: ConfirmResult}`(`03` 8.1) | `human_triggered`. `generated_blocked`는 `human_edit` `api:pending.adopt` | 404 `notification_not_found`, `pending_not_found`; 409 `notification_closed`(`details.state`); 422 `no_action` |
| POST | `/api/notifications/{id}/dismiss` | 없음 | `{notification: Notification}` | — | 404 `notification_not_found` |
| GET | `/api/settings` | 없음 | `Settings` | — | 없음 |

```ts
Settings = { claude: ClaudeStatus, mcp: { http_path: "/mcp", snippets: [{ id: "claude_code_http" | "claude_code_stdio" | "claude_desktop_json", language: "console" | "json", text }] }, env: { tz, watch_mode, allowed_hosts: string[] }, paths: Record<"vault" | "raw" | "ppt_watch" | "user_profiles", string> }
```

- `summary`는 `VaultAuditor.summary()`(`03` 6.1)를 요청마다 계산한 값이고 쓰지 않는다. Overview의 KPI 카드가 쓰고, 화면은 `vault.changed`를 받으면 다시 부른다. 점검 보고서 목록은 색인에서 `type: weekly_audit` 노트를 찾은 것이고 내용은 3.2로 읽는다. `date`, `profile`은 보고서의 frontmatter에 없으면, `sha256`은 파일을 읽지 못하면 `null`이다. 재스캔과 점검의 동작, 작업 결과는 `03` 4장과 6장이 소유한다. 두 POST는 날짜와 상관없이 사람의 작업으로 넣고, 작업을 넣지 못하면 503 `workers_unavailable`이다(1.6).
- `rules`는 `EffectivePolicy.describe()`(`02` 3.4)의 결과다: 읽기 전용 루트, 펼친 패턴별 허용 연산, 보호 클래스. `audit-log`는 `AuditLog.tail()`(`02` 5장)의 인자와 레코드를 그대로 쓴다. `rules.yaml`이나 감사 로그를 고치거나 지우는 경로는 없다.
- 알림의 종류, `params`, 저장된 동작은 `03` 8장이 소유한다. `confirm`은 본문을 받지 않는다. 실행할 동작은 알림을 만들 때 서버가 저장한 것이고 클라이언트가 고르거나 바꿀 수 없다. `actions`에 `confirm`이 없는 알림은 422 `no_action`이다. 면제할 수 없는 조건이 남으면 200이고 알림은 `open`으로 남으며 이유는 `result`에 있다. 작업을 받을 워커가 없으면 `result`는 `{executed: false, reason: "workers_unavailable"}`이다. 넣은 작업이 `succeeded`로 끝나야 알림이 `resolved`로 닫히고, `failed`나 `suspended`로 끝나면 `open`으로 남는다. 열려 있는 알림이므로 원인을 고친 뒤 같은 `confirm`을 다시 보낼 수 있고, 그때 저장된 동작의 작업을 새로 넣는다.
- `generated_blocked`의 `confirm`은 `adopt_pending(pending_id, if_match=…)`이고 화면은 그 전에 `GET /api/pending/{pending_id}`로 차이를 보여 준다. `If-Match`가 없으면 428(`details.path`), 낡았으면 409 `write_conflict`(`current` 포함), 볼트에 쓸 수 없으면 503 `writes_suspended`다. 채택에 성공하면 알림은 바로 `resolved`다. `dismiss`는 `PendingStore.dismiss()`까지 부른다(`03` 8.2). 이미 닫힌 알림의 `dismiss`는 오류 없이 그 알림을 그대로 돌려준다.
- `snippets`는 `04` 5.5의 세 개다. 주소 자리에 `{origin}`을 두고 화면이 `window.location.origin`으로 바꾼다. `paths`의 네 값은 `VAULT_HOST_PATH`, `RAW_DATA_HOST_PATH`, `PPT_WATCH_HOST_PATH`, `USER_PROFILES_HOST_PATH`다(D-13, `07` 2장). `.env`에 적힌 문자열 그대로라서 상대 경로일 수 있고 화면은 받은 대로 보여 준다. 변수가 없으면(로컬 실행) 그 폴더의 절대 경로다. `raw`와 `ppt_watch`는 3.1의 `roots[].host_display`와 같은 값이다. 설정을 바꾸는 경로는 없다(`04` 1.2).

## 4. WebSocket

경로는 `/ws/events` 하나다. 서버가 JSON 텍스트 프레임을 보내는 단방향 채널이고, 클라이언트가 보낸 프레임은 읽고 버린다. 핸드셰이크는 2.1의 Host와 Origin 검사를 받는다. 메시지는 `{"type": …, "ts": …, "data": {…}}`이고 노트 내용은 싣지 않는다.

| `type` | `data` | 보내는 때 |
|---|---|---|
| `hello` | `{status: Status, server_version}` | 연결 직후 한 번 |
| `vault.changed` | `{changes: [{path, change: "created" \| "modified" \| "removed", origin: WriteOrigin \| null, batch_id: string \| null, sha256: string \| null}], overflow: boolean}` | `Indexer.subscribe()`의 `IndexChange`(`02` 9.5)를 200 ms 동안 모아 한 번에 |
| `status.changed` | `{status: Status}` | `Status`의 필드가 바뀔 때. 초당 한 번까지 |
| `job.updated` | `{job: Job}` | 작업의 `state`가 바뀔 때. `priority` 0인 작업만(1.6) |
| `notification.created`, `notification.updated`, `notification.closed` | `03` 8.3의 `data` 그대로(`Notification`, 닫힘은 `{id, state}`) | `NotificationService.subscribe()`의 이벤트마다 |
| `profiles.changed` | `{active: string \| null}` | 활성 전환, 프로파일 파일 저장, `reload` 뒤 |

- `vault.changed`의 `origin`이 `null`이면 앱 밖(Obsidian)에서 바뀐 것이다. `sha256`은 바뀐 뒤의 색인 값이고 삭제면 `null`이다. 열린 에디터는 자기가 가진 해시와 다를 때만 다시 읽거나 충돌을 알린다(`06`). 한 메시지에 500건을 넘으면 `changes: []`, `overflow: true`로 보내고 화면은 볼트 관련 조회를 모두 다시 한다.
- 순번과 재전송은 없다. 클라이언트는 (재)연결의 `hello`에서 서버 상태 조회를 모두 무효화한다. 재연결 간격은 `06`이 정한다.
- 볼트를 처음 색인하는 기동 시의 빌드도 `vault.changed`를 보내고, 그 항목은 `change: "created"`, `origin: null`이다.
- `status.changed`는 브라우저가 하나라도 연결되어 있는 동안 1초마다 `Status`를 비교해 달라졌을 때 보낸다. 프로파일 전환, 편입처럼 상태를 바꾼 경로는 비교를 기다리지 않고 바로 보낸다.
- 연결마다 보낼 메시지 256개의 큐를 둔다. 넘치면 코드 1013으로 닫고 클라이언트가 다시 연결한다. 연결 유지는 uvicorn의 프로토콜 ping에 맡긴다. (검토 필요)
- 테스트: `test_ws_hello_carries_status`, `test_ws_own_write_emits_vault_changed_with_origin_and_sha256`, `test_ws_external_edit_emits_origin_null`, `test_ws_slow_consumer_is_closed_with_1013`.

## 5. JSON Canvas 백엔드

`backend/core/jsoncanvas.py`. 표준 `json`과 `jsonschema`(Draft 2020-12)만 쓴다. JSON Canvas에는 공식 스키마가 없으므로 조사에서 검증한 `.research/formats-assets/jsoncanvas-1.0.schema.json`을 `backend/core/schemas/jsoncanvas-1.0.schema.json`으로 옮겨 쓴다.

```python
class CanvasParseError(ValueError): ...     # reason: not_utf8 | not_json | duplicate_key | non_finite_number | not_object | bad_array
def loads_canvas(data: bytes) -> dict[str, Any]: ...
def dumps_canvas(doc: Mapping[str, Any]) -> str: ...
def json_equal(a: Any, b: Any) -> bool: ...
def find_violations(doc: Mapping[str, Any]) -> list[CanvasViolation]: ...
def reanchor(incoming: dict[str, Any], on_disk: Mapping[str, Any]) -> dict[str, Any]: ...
def plan_save(incoming: dict[str, Any], on_disk: Mapping[str, Any] | None) -> CanvasSavePlan: ...   # (text | None, new_violations, carried)
def build_lineage_canvas(graph: LineageGraph, positions: Mapping[str, Box] | None) -> dict[str, Any]: ...
```

### 5.1 문서 모델과 읽기 (D-22)

- 문서는 `json.loads`가 돌려준 `dict` 그대로다. Pydantic 모델로 바꾸지 않는다. `extra="allow"` 모델을 거치면 키 순서가 바뀌고 `color: None`이 생기는 것을 조사에서 확인했다. API의 `document`도 `dict[str, Any]`로 받는다.
- 읽기는 관대하다. UTF-8이고(BOM은 떼고 읽으며 다시 쓰지 않는다), 최상위가 JSON 객체이고, `nodes`와 `edges`가 있으면 객체의 배열이면 된다. 0바이트이거나 공백뿐인 파일은 `{}`로 읽는다.
- 값이 조용히 사라지는 입력은 거부한다: 중복 키(`object_pairs_hook`으로 검사), `NaN`과 `Infinity`(`parse_constant`). 이 경우와 위 조건을 어긴 경우는 422 `canvas_unreadable`(`details.reason`)이고 파일은 건드리지 않는다. 읽을 때 고치는 일은 없다.
- 네 가지 노드 타입(`text`, `file`, `link`, `group`)과 엣지의 모든 속성을 다룬다. 모르는 노드 `type`, 문서·노드·엣지의 모르는 키, 없는 선택 속성은 그대로 둔다. 기본값(`toEnd: "arrow"`, `fromEnd: "none"`, `backgroundStyle: "cover"`), 화면이 계산한 변, 원래 없던 `nodes: []`를 채워 넣지 않는다.
- `GET` 응답의 `warnings`는 `find_violations(document)`의 결과다. `files`는 `file` 노드의 `file`과 그룹의 `background`를 `resolve_vault_path(purpose="read")`와 색인으로 푼 것이다. 볼트 밖, 점으로 시작하는 성분, 없는 파일은 `kind: "missing"`이고 화면은 자리표시 카드로 그린다. 캔버스에 적힌 경로 문자열을 직접 여는 코드는 없다.

### 5.2 저장 전 검증

`find_violations()`는 스키마 오류와 스키마가 표현하지 못하는 규칙을 함께 돌려준다.

| `code` | 범위 | 조건 |
|---|---|---|
| `schema` | 문서, 노드, 엣지 | 스키마 오류 한 건. `key`는 요소 안의 위치와 키워드다(예: `width:required`, `color:pattern`, `type:enum`) |
| `duplicate_id` | 노드, 엣지 | 같은 `id`가 노드와 엣지를 통틀어 둘 이상 |
| `dangling_edge` | 엣지 | `fromNode`나 `toNode`가 가리키는 노드가 없음 |
| `non_positive_size` | 노드 | `width`나 `height`가 0 이하 |
| `bad_file_path` | 노드 | `file`이나 그룹의 `background`가 `/`로 시작, `\` 포함, `..` 성분, `.`으로 시작하는 성분 |

스키마의 요지: 노드는 `id`(빈 문자열 아님), `type`(네 값), 정수 `x`·`y`·`width`·`height`가 필수다. `text`는 `text`, `file`은 `file`, `link`는 `url`이 필수이고 `subpath`는 `#`로 시작한다. 그룹의 `backgroundStyle`은 `cover`, `ratio`, `repeat` 중 하나다. 엣지는 `id`, `fromNode`, `toNode`가 필수이고 `fromSide`·`toSide`는 `top`, `right`, `bottom`, `left`, `fromEnd`·`toEnd`는 `none`, `arrow`다. 색은 `"1"`–`"6"` 또는 `#RRGGBB`다. 세 수준 모두 추가 키를 허용한다.

- 위반 하나의 동일성은 `(code, scope, element_id, key, value)`이고 `value`는 문제가 된 값의 JSON 표기다. `schema` 위반의 `key`는 `<요소 안의 위치>:<키워드>`이고 위치 성분은 `/`로 잇는다. 필수 속성이 빠진 `required` 위반은 위치에 그 속성 이름을 붙이고 `value`가 `null`이다.
- **새 파일**(생성, 계보 내보내기): 위반이 하나라도 있으면 422 `canvas_invalid`다.
- **기존 파일**: 디스크 문서의 위반 집합에 없는 위반이 하나라도 있으면 422 `canvas_invalid`다. 디스크에 이미 있던 위반은 통과시키고 `warnings`로 돌려준다.
- 이 규칙으로 D-22의 두 요구가 함께 선다. 앱이 새로 만들거나 바꾼 내용은 항상 엄격한 스키마를 통과하고, Obsidian이나 플러그인이 넣은 모르는 타입의 노드는 그대로 다시 쓰인다. 모르는 타입의 노드를 옮기는 것도 된다(같은 위반이 이미 있었다).
- 좌표의 반올림은 화면이 한다(`06`). 정수가 아닌 새 좌표는 `schema` 위반이다.

### 5.3 저장 순서와 직렬화

`PUT /api/canvas/file`의 순서:

1. `resolve_vault_path(purpose="write")`로 경로를 확인한다. 확장자는 `.canvas`여야 한다.
2. 디스크의 파일을 읽어 해시가 `If-Match`와 같은지 본다. 다르면 409이고 `current.document`를 싣는다.
3. `reanchor(document, 디스크 문서)`로 요청을 디스크 문서에 맞추고 5.2의 검증을 한다.
4. `dumps_canvas(결과)`가 `dumps_canvas(디스크 문서)`와 같으면 쓰지 않고 `changed: false`로 답한다. 디스크의 파일이 다른 들여쓰기로 적혀 있어도 내용이 같으면 다시 쓰지 않는다. `sample_vault/`의 시드 `90_Dashboards/Simulation lineage.canvas`도 이 배치로 저장돼 있어 읽어 다시 쓰면 바이트가 같고, 첫 이동부터 한 줄만 바뀐다. 다른 배치로 적힌 파일의 무변경 저장은 `test_unchanged_save_of_canvas_in_foreign_layout_keeps_its_bytes`가 라우트 수준에서 확인한다(`backend/tests/test_seed_canvas_layout.py`).
5. `VaultWriter.batch(human_edit, "api:canvas.save", …)` 안에서 `write_canvas(path, text, if_match=…)`를 부른다. 해시는 경로 잠금 안에서 다시 확인된다(`02` 6.3).

`reanchor`의 규칙:

- 최상위 키는 디스크의 순서를 따르고 새 키는 뒤에 붙는다. 요청에 없는 키와 요소는 지워진 것이다. `nodes`와 `edges`의 배열 순서는 요청의 순서다(노드의 순서가 z-order다).
- 요소마다 같은 `id`의 디스크 요소가 하나 있고 `json_equal`이면 디스크의 객체를 그대로 쓴다. 값이 다르면 디스크 요소의 키 순서를 따르고, 값이 같은 키는 디스크의 값을 쓰고, 새 키는 뒤에 붙인다.
- `json_equal`은 객체의 키 순서를 무시하고, 배열은 순서대로 비교하고, 숫자는 수치로 비교한다(`100`과 `100.0`은 같다). 불리언은 숫자와 같지 않다(Python의 `True == 1`을 쓰지 않는다).
- 이 단계 때문에 브라우저가 정수 모양의 키를 앞으로 옮기거나 `100.0`을 `100`으로 보내도 손대지 않은 요소는 디스크 그대로 남는다. 편집 없이 저장하면 쓰기가 일어나지 않는 것과 노드 하나를 옮기면 한 줄만 바뀌는 것을 이 규칙의 시험 구현으로 확인했다.

직렬화는 Obsidian이 쓰는 배치를 따른다. 공식 샘플(`official-sample.canvas`)을 읽어 다시 쓰면 바이트가 같다. 아래는 배치의 예시이고 `→`는 탭 문자다.

```text
{
→"nodes":[
→→{"id":"754a8ef995f366bc","type":"group","x":-300,"y":-460,"width":610,"height":200,"label":"JSON Canvas"},
→→{"id":"8132d4d894c80022","type":"file","file":"readme.md","x":-280,"y":-200,"width":570,"height":560,"color":"6"}
→],
→"edges":[
→→{"id":"6fa11ab87f90b8af","fromNode":"8132d4d894c80022","fromSide":"right","toNode":"754a8ef995f366bc","toSide":"left"}
→]
}
```

- `nodes`와 `edges`의 요소는 한 줄에 하나이고 `json.dumps(item, ensure_ascii=False, separators=(",", ":"), allow_nan=False)`로 쓴다. 다른 최상위 키는 같은 방식으로 한 줄에 쓴다. 줄바꿈은 LF이고 파일 끝에 줄바꿈이 없다. 빈 배열은 `[]`, 빈 문서는 `{}`다. 키 순서는 `dict`의 순서다.
- 보존 범위: 값은 항상 보존된다. 바이트는 Obsidian이 쓴 파일에서 손대지 않은 줄이 그대로 남는다. `1.50`이나 `1e2`처럼 정규 표기가 아닌 숫자는 파일을 실제로 다시 쓸 때 `1.5`, `100.0`으로 적힌다(값은 같다).

### 5.4 계보를 새 캔버스로 내보내기

`POST /api/canvas/export-lineage`는 계보 뷰의 현재 필터 결과를 새 파일로 쓴다. 기존 캔버스를 덮어쓰는 내보내기는 없다.

1. `LineageService`로 `filter`의 그래프를 계산한다(3.9와 같은 결과). 잘렸으면 422 `lineage_too_large`, 노드가 없으면 422 `lineage_empty`다.
2. **배치 입력**: `positions`는 노트 경로를 키로 한 `Box`다. 모든 노드의 위치가 있으면 반올림해 그대로 쓴다. 화면이 dagre로 배치한 결과가 그대로 저장된다(D-23). 하나라도 빠졌으면 전부 서버 배치로 한다.
3. **서버 배치**: 열은 `LineageNode.column`, 열 안의 순서는 이름의 NFC casefold 순이다. `x = column × 440`, `y = row × 180`이고 크기는 320 × 140이다. `Box`에 크기가 없을 때도 이 크기를 쓴다. (검토 필요)
4. **노드**: `{"id", "type": "file", "file": <노트 경로>, "x", "y", "width", "height"}`에 색이 있으면 `"color"`를 붙인다. 키는 이 순서로 쓰고 배열은 열, 행 순이다. 위키링크를 담은 `text` 노드가 아니라 `file` 노드라서 Obsidian에서 노트가 그대로 보인다.
5. **엣지**: `{"id", "fromNode", "fromSide": "right", "toNode", "toSide": "left", "label": <링크 필드 이름>}`이다. 방향은 부모에서 자식이다. `toEnd`는 적지 않는다(기본값이 `arrow`다). 엣지에는 색을 넣지 않는다. `label`을 넣는 것은 기본값이다. (검토 필요)
6. **id**: 노드는 `sha256("node\n" + 경로)`, 엣지는 `sha256("edge\n" + 부모 경로 + "\n" + 필드 + "\n" + 자식 경로)`의 앞 16자 hex다. 같은 그래프는 같은 id를 받으므로 테스트가 재현되고 다시 내보낸 파일의 diff가 작다. 문서 안에서 겹치면 뒤의 것을 입력 끝에 `"\n1"`, `"\n2"`를 차례로 붙여 다시 계산한다.
7. **색**: `LineageNode.color`, 곧 엔티티 `status_colors`의 프리셋 `"1"`–`"6"`이다. 선언이 없거나 상태가 비었으면 `color` 키를 넣지 않는다. 상태 배지는 화면 표현이라 파일에 담지 않는다.
8. **경로**: `path`가 없으면 활성 프로파일의 `{dashboards}/Lineage_<YYYYMMDD-HHMMSS>.canvas`다. 5.2의 새 파일 규칙으로 검증한 뒤 `write_canvas(path, text)`로 배타 생성한다. 이미 있으면 409 `note_exists`이고, 이 검사는 1번의 그래프 계산보다 먼저 한다.
9. `missing`(끊긴 부모 링크)은 노드로 만들지 않는다. 저장한 파일은 그 시점의 보드이고 노트가 바뀌어도 따라가지 않는다. 캔버스를 편집해도 노트의 frontmatter는 바뀌지 않는다.

테스트(직렬화와 저장 계획은 `backend/tests/test_jsoncanvas.py`, 내보내기 문서는 `test_jsoncanvas_lineage.py`, 경로를 거치는 것은 `test_api_canvas.py`): 픽스처는 `backend/tests/data/canvas/official-sample.canvas`(JSON Canvas 공식 샘플)와 `backend/tests/data/canvas/canvas_cases.json`(유효 22건, 무효 34건)이고 조사의 파일을 옮긴 것이다. 이름과 위치는 `07` 5.3이 소유하고 vitest도 같은 파일을 읽는다. `test_dumps_official_sample_byte_identical`, `test_dumps_empty_document_and_empty_arrays`, `test_loads_rejects_duplicate_keys_and_nan`, `test_save_noop_after_browser_roundtrip_writes_nothing`(키 순서와 `100.0` → `100`이 바뀐 요청), `test_save_moved_node_changes_exactly_one_line`, `test_save_preserves_unknown_node_type_and_unknown_keys_at_three_levels`, `test_save_does_not_materialise_defaults`, `test_save_new_violation_rejected_and_preexisting_violation_carried`, `test_save_stale_if_match_returns_409_with_current_document`, `test_read_file_node_outside_vault_is_missing_and_not_opened`, `test_export_lineage_is_schema_valid_with_deterministic_ids`, `test_export_lineage_uses_given_positions_or_falls_back_entirely`, `test_export_lineage_existing_path_returns_409`.

## 부록: 구현 반영 기록

승인된 설계와 구현이 다른 곳을 이 문서에 반영한 목록이다. 본문은 지금 동작만 적고, 무엇이 바뀌었는지는 여기에만 적는다.

| 절 | 바뀐 내용 | 이유 |
|---|---|---|
| 1.1 | `LocalizedText`가 `{ko, en}`이 아닌 예외로 3.12의 `profile`(스냅샷 그대로)을 적음 | `profiles.py`의 `_snapshot_json`이 `model_dump(mode="json")`을 그대로 싣는다(`01` 1.2와 맞춤) |
| 1.2 | 409 `adoption_unsafe_git_config`, 503 `workers_unavailable`을 표에 더함 | `backend/api/errors.py`의 `STATUS_BY_CODE` |
| 1.2 | 상태 표의 역할, `bad_request`, 파일 종류 422, `size_limit`·428의 `details`, HTTP가 아닌 코드(`job_failed`, `worker_disabled`, `bad_datetime`)를 적음 | `errors.py`, `notes.py`, `canvas.py`, `approvals.py`, `templates.py`; wave-3-preface |
| 1.3 | `write_conflict`의 `current`·`text`·`actual_mtime`이 `null`일 수 있음을 적음 | `notes.py`의 `conflict_error`, `current_content` |
| 1.5 | 지식 노트 동기화 작업이 `agent` `worker:knowledge_linker`로 씀을 적고, `agent` 행에 색인 변경으로 넣은 작업을 더함 | `knowledge_linker.py`의 `sync_job`; wave-3B T3.9 |
| 1.6 | 작업 id 형식, `error.code` 값, 사람 작업의 대체, 기록·이벤트 대상(`priority` 0, 색인 변경으로 넣은 작업 포함), 503 `workers_unavailable`, `sync: null`을 적음 | `workers/jobs.py`, `supervisor.py`, `approvals.py`, `ppt.py`, `audit.py`, `measurements.py` |
| 1.7 | `index_not_ready`·`no_active_profile` 대상 경로를 코드대로 나열, 서비스 없음 행, `writes_suspended`의 `reason`, 서비스 미등록 500을 적음 | 각 라우터의 `IndexerDep`·`ActiveProfile`, `deps.py`의 `require_writes_allowed` |
| 2.1 | WebSocket 거부는 Host 실패도 403(닫기 코드 1008)임을 적음 | `security.py` |
| 2.2 | `/api`의 OPTIONS: 있는 경로 405와 `Allow`, 없는 경로 404 | `security.py`의 폴백; 임시 볼트에서 확인 |
| 2.3 | Host 거부 시 CSP의 `connect-src`, `Cache-Control` 적용 규칙을 적음 | `security.py`의 `content_security_policy`, `_default_cache_control` |
| 2.4 | 4번의 405와 `Allow`, 5번의 폴더 없음, 6번의 파일 이름 규칙을 적음 | `security.py` |
| 3.1 | 편입 오류에 `adoption_unsafe_git_config`, `AdoptionPreview` 타입, POST의 검사 순서와 이벤트, 작업 목록의 `limit`·`offset`과 `jobs.py`, `limits`의 `null`, `host_display`가 항상 문자열임을 반영 | `system.py`, `jobs.py`, `vault_state.py`의 `AdoptionPreview`; wave-3-preface |
| 3.2 | `kinds` 검증, `ext` 표기, `title` 대체값, `path_class` `null`, `generated`·`pending_id` 조건, `body_offset`의 UTF-16 단위, PATCH 오류 코드와 순서, 검색 `offset` 상한, 빈 `q`, 빈 대상 해석, 계보 요약의 422를 적음 | `notes.py`; wave-3-preface, wave-3B |
| 3.3 | `file`이 제외 규칙을 경로에 바로 적용함, HEAD·`Range`·304, `slides`의 422를 적음 | `attachments.py` |
| 3.4 | `link-options` 최대 500과 `null` 필드, 패치 200·428·409, `target` 형식, `warnings` 형식, 일괄 가져오기 오류(413 `size_limit`, `param_invalid`), knap 없음 503, `validate`의 전제를 반영 | `templates.py`, `note_creation.py` |
| 3.5 | 화면 요청 시간 제한을 45초로, 서버 최악 시간, 클리퍼 없음 503, `target`의 422 `param_invalid`를 반영 | `clip.py`, `safe_fetch.py`; 프론트엔드 `CLIP_TIMEOUT_MS` |
| 3.6 | `sync: Job \| null`, `slide_text` `null`과 NFC, `invalidated`·`counts` 뜻, 정렬의 `null`, `detail`·`decide`·`suggest`·`unlink`의 오류와 `details`, 자동 연결 판정 방식을 반영 | `approvals.py`, `knowledge_views.py`, `knowledge_linker.py`; wave-3-preface, wave-3B T3.9 |
| 3.7 | `type`·`data_path`·`duration_ms`의 `null`, `result`의 404·422, 분석기 없음 503, `paths` 중복 제거를 반영 | `measurements.py`, `measurement_analyzer.py` |
| 3.8 | `query`의 504, 불확실 값 `"⟦?⟧"`, 프리셋 열 `label`이 문자열, `backlinks` 열과 `link` 셀 형식을 반영 | `tables.py`, `table_service.py`; wave-3-preface |
| 3.9 | 두 경로의 504, `missing`의 범위, 경고 필드 없음, 없는 `root`의 빈 그래프를 적음 | `lineage.py`, `lineage_service.py`; wave-3-preface |
| 3.10 | `mtime` `null`, 목록의 `name`, 파일 종류·`NaN`·깊은 중첩의 422, 빈 문서 생성, 내보내기의 경로 검사 순서를 적음 | `canvas.py`, `jsoncanvas.py` |
| 3.12 | 그 밖의 `path`는 422 `param_invalid`, `trust`의 422, 충돌의 `actual_mtime`·`current`, `dir`의 표기를 적음 | `profiles.py`, `profile_registry.py`, `profile_model.py` |
| 3.13 | `GitStatus.state`에 `unsafe_config`, `sha` 422, `diff`의 404 `path_not_found`, `snapshot_failed`의 `reason`, `batch_id` 길이를 반영 | `git.py`, `git_manager.py` |
| 3.14 | 재스캔·점검 실행의 503, 보고서 `limit` 최대 500과 `null` 필드, 알림 `limit`·`before` 뜻, `confirm`의 오류·워커 없음·작업 결과에 따른 닫힘, 닫힌 알림의 `dismiss`, `paths`가 항상 문자열임을 반영 | `audit.py`, `ppt.py`, `notifications.py`, `core/notifications.py`, `vault_auditor.py`, `settings.py` |
| 4 | `job.updated` 대상, 기동 빌드의 `vault.changed`, `status.changed`의 비교 주기를 적음 | `api/ws.py`; wave-3-preface |
| 5.2 | `schema` 위반의 `key` 구성과 `required` 위반의 `value: null`을 적음 | `jsoncanvas.py`의 `_schema_violation` |
| 5.4 | 기존 경로 검사가 그래프 계산보다 먼저임, 테스트 파일 위치를 셋으로 나눠 적음 | `canvas.py`, `backend/tests/test_api_canvas.py`, `test_jsoncanvas_lineage.py` |
| 1.1 | 415의 판정 규칙(본문이 있음의 뜻, JSON 본문을 읽는 경로, 받는 `Content-Type`과 거절하는 것, 검사하지 않는 요청)을 적음 | wave-3E G3; `security.py` `_has_body()`, `_declares_json()`, `_reads_json_body()`, `tests/test_api_security.py` |
| 1.2 | 409 표에 `batch_partially_committed`를 더하고, `bad_request`가 되는 본문 오류(UTF-8 아님)와 JSON 문법 오류의 422, 깊은 중첩의 `json_too_deep`, `size_limit`의 `{limit_columns, columns}`와 가드레일 모양, `param_invalid`의 `details` 모양(`{role}` 포함), `batch_partially_committed`의 `details`를 적음. 상태 표는 `STATUS_BY_CODE`의 135개 코드와 다시 맞춰 봄 | wave-3D F7, wave-3E G2; `errors.py` `too_deep_error()`, `_from_http_exception()`, `batch_import.py` `_partially_committed()`, `_check_column_count()`, `guardrails.py` |
| 1.5 | `decide`·`unlink`의 배치가 색인 구독을 거쳐 모든 덱의 동기화 작업을 하나 더 넣음을 적음 | wave-3E G2; `knowledge_linker.py` `SYNC_ON_ORIGINS`, `_on_index_change()` |
| 2.1 | 다섯째 검사(본문의 `Content-Type`, 415)와 경로를 찾는 방식, 413이 415보다 먼저임, 415 테스트를 더함 | wave-3E G3; `security.py` `_body_rejection()`, `_matched_route_reads_json_body()` |
| 3.4 | 실행 오류에 409 `batch_partially_committed`, 이미 실행한 미리보기의 404 `import_expired`(한 번만 실행), 1,000열 한도와 업로드를 읽지 못하는 경우들을 더함 | wave-3D F7; `batch_import.py` `commit()`, `BatchPreviewStore.take()`, `MAX_COLUMNS`, `_json_array()`, `api/templates.py` `batch_commit()` |
| 3.5 | 해석할 수 없는 주소와 리다이렉트의 코드, `target`의 프로파일 설정을 활성 프로파일 먼저, 없으면 다른 설치 프로파일에서 찾음을 적음 | wave-3D F4; `safe_fetch.py` `check_url()`, `_redirect_target()`, `web_clipper.py` `_inbox_folder()`, `ProfileRegistry.literature()` |
| 3.6 | `unlink`의 422 `param_invalid`(`details.role`), 역할 폴더의 대체 순서, 링커 실패의 매핑, 읽을 수 없는 가져오기 노트의 404, 읽을 수 없는 후보·대상 노트의 처리, 폴더 경로의 400, 롤백 보류 중인 경로의 `decide`·`unlink`를 적음 | wave-3E G2; `approvals.py` `_unlink_error()`, `knowledge_store.py` `read_note_file()`, `role_folder()`, `vault_writer.py`의 보류 해제 조건 |
| 3.14 | 작업이 실패해 열린 채 남은 알림을 다시 확인할 수 있음을 적음 | `core/notifications.py` `confirm()`, `_require_open()` |
| 1.1(요청 모델 검사) | 모든 /api 요청 모델을 검사하는 테스트 파일과 범위(29개 라우트의 37개 모델), 검사 밖의 multipart 업로드를 적음 | `backend/tests/test_api_request_models.py`; wave-7 P2 |
| 1.5(주체 테스트) | 두 테스트의 파일과 관찰 방식(감사 로그, 작업과 배치, 새 커밋)을 적고, `—` 규칙의 예외로 편입의 bootstrap 커밋을 적음 | `test_api_request_models.py`, `test_api_write_origins.py`(`SPEC_TABLE`, `BOOTSTRAP_COMMIT`); wave-7 P2 |
| 2.3(index.html 테스트) | 인라인 스크립트 테스트의 파일과 검사 대상(`frontend/index.html`, 빌드돼 있으면 `frontend/dist/index.html`)을 적음 | `backend/tests/test_frontend_index_html.py`; wave-7 P2 |
| 3.6(`suggest`의 주체) | 후보 갱신과 `track_b_status` 기록이 같은 작업의 `worker:knowledge_linker` 배치임을 적음 | `test_api_write_origins.py`의 관찰(Track B가 `worker:knowledge_linker` 배치를 연다); wave-7 P2 |
| 5.3(시드 캔버스 배치) | 시드 `.canvas`가 앱의 배치로 저장돼 첫 이동부터 한 줄만 바뀌고, 다른 배치 파일의 무변경 저장을 확인하는 테스트를 적음 | `sample_vault/90_Dashboards/Device lineage.canvas`, `backend/tests/test_seed_canvas_layout.py`; wave-7 P4 |
| 1.2(오류 봉투의 예), 1.6(작업의 예), 5.3(시드 캔버스) | 예의 경로를 번들 MD 샘플의 노트(`17_Systems/SYS-001.md`, `25_Sim_Runs/SIM-261112-02.md`)로 바꾸고 시드 캔버스의 이름 `90_Dashboards/Simulation lineage.canvas`를 적었다 | 소유자의 요청으로 그래핀 샘플과 그 프로파일을 지웠다(개요 D-34). `backend/tests/test_seed_canvas_layout.py`의 `SEED_CANVAS` |
