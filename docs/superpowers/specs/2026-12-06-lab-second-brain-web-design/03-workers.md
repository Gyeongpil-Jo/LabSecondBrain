# 03. 워커와 서비스

이 문서는 워커 4종(측정 분석, PPT 수집, 지식 연결, 볼트 점검), 웹 클리퍼, `KnapRunner`, 알림, 그리고 코어가 만드는 노트의 형식(PPT 가져오기 노트, 연결 후보, PPT 지식 노트, 주간 점검 보고서, 인박스 웹 클립)을 소유한다.
프로파일 선언과 플러그인 계약은 `01-profiles.md`, 쓰기 정책·해시·Git·색인은 `02-vault-core.md`, Claude 호출과 후보 검증은 `04-claude-mcp.md`, HTTP·WebSocket 경로와 오류의 HTTP 상태는 `05-api.md`가 소유하고 여기서는 가리키기만 한다.

## 1. 워커 수명주기

### 1.1 구성과 기동

워커는 별도 프로세스가 아니다. `backend/workers/supervisor.py`의 `WorkerSupervisor`가 FastAPI lifespan 안에서 asyncio 태스크와 작업 스레드 하나로 모든 워커를 돌린다. 기동 순서는 색인 준비, MCP 세션 관리자, `start()`이고 종료는 역순이다(`04` 5.3).

```python
class WorkerSupervisor:
    async def start(self) -> None: ...
    async def stop(self, grace_s: float = 20.0) -> None: ...
    def submit(self, job: Job) -> JobHandle: ...        # Job(kind, key, origin: WriteOrigin, priority: 0 | 1, payload)
    def on_profile_changed(self, profile_id: str) -> None: ...
    def status(self) -> list[WorkerStatus]: ...         # {name, state: idle | running | paused | disabled, last_run_at, last_error}
```

| 구성 요소 | 형태 | 하는 일 |
|---|---|---|
| `tick` | asyncio 태스크, 60초 주기 | 순서대로 작업을 큐에 넣는다: ① 지식 연결 동기화(5.5) ② 분석 대기 스캔(3.2) ③ PPT 폴더 대조(4.1) ④ 60번째 틱마다 주간 점검 예정 확인(6.4). 기동 직후 첫 틱은 네 가지를 모두 한다 |
| `job_runner` | asyncio 태스크 + 단일 작업 스레드 | 큐의 작업을 한 번에 하나씩 실행한다. `priority` 0(사람이 기다리는 작업)이 1(주기 작업)보다 먼저다. 같은 `(kind, key)`가 이미 큐에 있으면 넣지 않는다 |
| `ppt_gate` | watchdog 옵저버 + 안정화 스레드 | `/data/ppt_watch`의 변경 힌트를 받아 안정된 파일만 작업으로 만든다(4.1) |
| 색인 구독 | `Indexer.subscribe()` 콜백 | `origin`이 `None`이거나 `human_edit`인 변경만 본다(`02` 9.5). 후보 파일과 가져오기 노트면 ①, 분석 대상 노트면 ②를 `priority` 0으로 넣는다 |

- 워커가 도는 조건은 `VaultStatus.vault == "initialized"`, `index == "ready"`, 활성 프로파일 있음이다. 하나라도 아니면 모든 워커가 `paused`이고 틱마다 다시 본다.
- 작업을 직렬로 두는 이유는 사람이 아닌 배치가 어차피 배치 뮤텍스로 하나씩만 열리고(`02` 6.2), `soffice`와 분석 플러그인이 동시에 돌면 메모리와 시간 제한을 예측할 수 없기 때문이다. Claude 호출처럼 볼트를 쓰지 않는 단계도 같은 스레드에서 차례로 한다.
- 워커가 읽을 노트는 폴더가 아니라 색인의 `type`으로 찾고, 새 파일은 활성 프로파일의 역할 경로에 쓴다. 역할 폴더 값이 다른 프로파일로 바꿔도 예전 위치의 가져오기 노트와 후보가 계속 처리된다(`01` 12장).

`Job`의 `kind`와 `key`는 아래 값이고 `05` 1.6의 작업 응답에 그대로 나간다. 작업 기록에는 사람이 기다리는 작업(`priority` 0)만 남기고 주기 작업은 남기지 않는다.

| `kind` | `key` | 넣는 곳 | `result` |
|---|---|---|---|
| `analyze` | 노트 경로 | 분석 스캔, `05` 3.7의 두 경로, 알림의 확인 | `{outcome, error_code, quality, batch_id}`(3.3) |
| `ppt_import` | `source_path` | 안정화 관문, 폴더 대조, 알림의 확인 | `{outcome: "imported" \| "unchanged" \| "failed", path, slides_rendered, error_code}` |
| `ppt_rescan` | 빈 문자열 | "PPT 폴더 재스캔" 버튼 | `{scanned, queued}`. 파일마다 `ppt_import`를 넣는다 |
| `knowledge_sync` | `source_path` 또는 빈 문자열(전체) | 틱, 승인·거절·연결 해제, 색인 변경, 가져오기 완료 | `{decks, written: [path], invalidated}` |
| `track_b` | `source_path` | 가져오기 완료(자동), "추천 실행", 알림의 확인 | `{track_b: "done" \| "incomplete" \| "disabled", created}` |
| `vault_audit` | 보고서 날짜 | 주간 예정, "주간 점검 즉시 실행" | `{path, written: boolean, summary: AuditSummary}` |
| `analysis_scan` | 빈 문자열 | 틱, 분석 대상 노트의 색인 변경 | `null`. 판정을 통과한 노트마다 `analyze`를 넣는다 |

`submit()`이 돌려주는 `JobHandle`의 필드는 아래가 전부이고 `05` 1.6이 이 이름 그대로 내보낸다.

| 필드 | 타입 | 내용 |
|---|---|---|
| `id` | str | `YYYYMMDDTHHMMSS-<6 hex>`(`now_local()` 기준) |
| `kind`, `key` | str | 위 표의 값 |
| `state` | str | `queued`, `running`을 거쳐 `succeeded`, `failed`, `suspended`(1.2) 중 하나로 끝난다 |
| `created_at`, `started_at`, `finished_at` | str \| None | `now_local()`의 ISO 8601. `started_at`과 `finished_at`은 그때가 되기 전까지 `None`이다 |
| `batch_ids` | list[str] | 이 작업이 연 쓰기 배치의 id(`02` 6.1). 쓰지 않았으면 빈 목록이고 `track_b`만 둘까지다(1.2) |
| `result` | 객체 \| None | 위 표의 `result`. 끝나기 전과 결과를 만들지 못하고 끝났을 때는 `None`이다 |
| `error` | `{code, message}` \| None | `failed`와 `suspended`의 이유. `result`의 `outcome`이 `failed`면 작업도 `failed`이고 `code`는 그 `error_code`다 |
| `deduplicated` | bool | 같은 `(kind, key)`가 이미 큐에 있어 그 작업의 핸들을 돌려줬으면 참이다 |

### 1.2 Git 큐와의 관계

- 워커는 `git`을 부르지 않고 볼트 파일을 직접 열어 쓰지 않는다. 쓰기는 `VaultWriter.batch(origin, origin_detail, action)` 하나로만 한다(D-03).
- 작업 하나는 계산 단계(렌더링, 플러그인, `soffice`, Claude)를 모두 끝낸 뒤 배치를 한 번 연다(`02` 6.2). 작업 하나가 만드는 커밋은 많아야 `[agent-snapshot]` 하나와 `[agent]` 하나다(D-10). `origin_detail`이 달라야 하는 `track_b`(5.4)만 배치를 둘 연다. Git이 제외하는 첨부(슬라이드 PNG, 분석 플롯)는 `[agent]` 커밋에 들어가지 않고 롤백도 되돌리지 않는다. 그런 첨부만 쓴 배치(4.6의 막힌 덮어쓰기)는 커밋 없이 정상으로 끝나고, 스냅샷 목록에 없어 롤백 대상이 아니다(`02` 7.3, 7.4).
- 결과가 디스크와 같으면 `VaultWriter`가 쓰지 않으므로(`02` 4장) 60초 틱은 바뀐 것이 없을 때 커밋을 만들지 않는다. 그래서 생성 노트의 내용은 입력만의 함수여야 하고, 현재 시각을 넣지 않는다.
- 배치가 `writes_suspended`나 `SnapshotFailedError`로 거부되면 작업은 `suspended`로 끝나고, `priority` 1 작업은 `VaultStatus`가 정상으로 돌아올 때까지 큐에 넣지 않는다. 알림은 `VaultWriter`가 올린다(8.2).
- 비용이 드는 계산 전에 `VaultWriter.is_held(path)`를 본다. 보류가 걸려 있으면 `agent` 작업은 건너뛰고 `human_triggered` 작업은 진행한다(`02` 7.4). `WriteConflictError`는 다시 읽어 3회까지 재시도한다(`02` 6.4).
- 생성 노트를 통째로 다시 쓸 때는 `write_generated()`를 쓰고, 사람이 고쳤는지는 `VaultWriter`가 잠금 안에서 본문 해시로 판정한다(`02` 4장). 그 밖에 읽은 내용을 바탕으로 파일 전체를 다시 쓰는 쓰기에는 읽을 때의 해시를 `if_match`로 넘긴다(`02` 6.4). 줄 단위 패치는 잠금 안에서 다시 읽으므로 넘기지 않는다.

### 1.3 종료와 프로파일 전환

- **종료**: 새 작업을 받지 않고 틱과 옵저버를 멈춘다. 실행 중인 작업은 `grace_s`(20초)까지 기다린다(compose의 `stop_grace_period: 30s`가 이 시간을 덮는다, `07` 4.2). 열린 배치는 커밋까지 끝낸다. 시간이 지나면 자식 프로세스 그룹을 종료하고 작업을 버린다. 큐에 남은 작업은 저장하지 않는다. 처리 상태가 볼트 파일에 있으므로(D-02) 다음 기동의 첫 틱이 같은 일을 다시 찾는다.
- **활성 프로파일 전환**: `ProfileRegistry.set_active()` 뒤에 `on_profile_changed()`가 불린다. 실행 중인 작업은 시작할 때 받은 프로파일 스냅샷으로 끝낸다(`01` 1.2). 큐의 `priority` 1 작업은 버린다. 색인 재구축이 끝나면(`index: ready`) 첫 틱을 다시 실행한다. 볼트 파일은 전환 때문에 바뀌지 않는다. 이미 만든 가져오기 노트, 후보, 지식 노트는 그대로 동기화되고, 분석 스캔과 점검 대상, 새 PPT의 대상 배정만 새 프로파일을 따른다.

### 1.4 자식 프로세스 공통 규칙

모든 외부 도구는 `backend/core/proc.py`의 `run_tool(argv, *, stdin: bytes | None = None, timeout_s: float, cwd: Path | None = None, extra_env: Mapping[str, str] | None = None) -> ToolResult(returncode, stdout, stderr, duration_s)`로만 띄운다. `stdout`과 `stderr`는 bytes다. 0이 아닌 종료 코드는 예외가 아니라 결과이고 호출자가 `returncode`를 본다. `git`만 `02` 7.1의 자체 규칙을 쓴다.

- 인자 배열로만 실행하고 셸을 쓰지 않는다. `start_new_session=True`로 띄우고, 시간이 지나면 프로세스 그룹에 SIGTERM, 2초 뒤 SIGKILL을 보낸 뒤 `ToolTimeoutError`(그때까지의 `stdout`, `stderr` 포함)를 낸다. 실행 파일이 없거나 실행할 수 없으면 `ToolUnavailableError`다. 예외는 이 둘뿐이고 둘 다 `ToolError`의 하위 클래스다.
- 환경은 허용 목록으로 새로 만든다: `PATH`, `HOME`(`<STATE_PATH>/home`), `XDG_CACHE_HOME`(그 아래 `.cache`), `MPLCONFIGDIR`(그 아래 `.matplotlib`), `LANG`·`LC_ALL`(`C.UTF-8`), `TZ`, `NO_COLOR=1`, 그리고 `extra_env`. API 키를 포함한 다른 변수는 넘기지 않는다(`04` 6장). 앱은 기동할 때 `configure_tool_home(state_path)`를 한 번 불러 `HOME`의 위치를 정하고, 세 폴더는 없으면 실행 직전에 만든다. 테스트는 autouse 픽스처가 임시 폴더로 정한다(`backend/tests/conftest.py`).
- 사용자 문자열(파일 이름, 제목, CSV 값)은 argv에 넣지 않고 표준 입력의 JSON이나 서버가 정한 ASCII 이름의 임시 파일로 넘긴다. 유일한 예외는 검증을 마친 URL이고 `--base-url=<url>`처럼 `=` 형식으로 넘긴다.

| 도구 | 실행 파일 | 임시 폴더(`<STATE_PATH>` 아래) | 시간 제한 |
|---|---|---|---|
| knap | `backend/node_tools/node_modules/.bin/knap` | `tmp/batch/<job_id>/` | 10초, `batch`는 60초 (검토 필요) |
| clip-bridge | `node backend/node_tools/clip-bridge.mjs` | 없음 | 20초 (검토 필요) |
| LibreOffice | `soffice`(없으면 `libreoffice`, 로컬 macOS는 `/Applications/LibreOffice.app/Contents/MacOS/soffice`) | `tmp/ppt/<job_id>/`, 프로파일은 `libreoffice/profile/` | 120초 + 슬라이드당 2초 (검토 필요) |
| pdftoppm | `pdftoppm` | `tmp/ppt/<job_id>/` | 60초 (검토 필요) |
| 분석 플러그인 | `sys.executable -m backend.plugin_runner <job_dir>` | `tmp/analysis/<job_id>/` | `analysis_plugins[].timeout_s` |

기동할 때 한 번 `Capabilities{knap: bool, clip_bridge: bool, ppt_render: bool, reasons: dict[str, str]}`를 만든다. `knap`은 `--version`이 `0.6.0`일 때(프런트엔드의 `knap/codemirror`도 같은 버전으로 고정한다, `06` 1.1), `clip_bridge`는 `node`와 `backend/node_tools/node_modules/defuddle`가 있을 때, `ppt_render`는 `soffice`와 `pdftoppm`이 있고 `soffice --version`이 10초 안에 0으로 끝날 때 참이다. 거짓인 항목은 `reasons`에 이유를 적고 `05` 3.1이 그대로 싣는다.

## 2. KnapRunner와 노트 생성

### 2.1 인터페이스와 호출

`backend/core/knap_runner.py`. knap은 "템플릿과 JSON을 받아 텍스트를 돌려주는 함수"로만 쓴다. 호출마다 프로세스 하나를 띄우고(약 50 ms) 볼트에는 쓰게 하지 않는다(D-14).

```python
class KnapRunner:
    def __init__(self, command: Sequence[str], *, timeout_s: float = 10.0, batch_timeout_s: float = 60.0) -> None: ...
    def version(self) -> str: ...
    def validate(self, template_path: Path) -> list[KnapDiagnostic]: ...       # []이면 유효. 템플릿 오류로는 예외를 내지 않는다
    def validate_text(self, template_text: str) -> list[KnapDiagnostic]: ...   # 저장하기 전의 편집기 내용
    def render(self, template_path: Path, variables: Mapping[str, JsonValue]) -> RenderResult: ...   # (output, warnings)
    def batch(self, template_path: Path, records: Sequence[Mapping[str, JsonValue]], *, staging_dir: Path) -> BatchResult: ...   # (files, warnings)
# KnapDiagnostic(severity: "error" | "warning", code, message, line, column, filter, record)   line, column, record는 1부터
def check_rendered(text: str, *, note_type: str, expected: Mapping[str, JsonValue], allowed_keys: Collection[str]) -> None: ...
```

| 메서드 | `knap` 뒤의 argv | 표준 입력 | 결과 |
|---|---|---|---|
| `version` | `--version` | 없음 | 표준 출력의 버전 문자열 |
| `validate` | `validate <템플릿 절대 경로>` | 없음 | 표준 오류의 진단 목록 |
| `validate_text` | `validate -` | 템플릿 본문 | 같음 |
| `render` | `render <템플릿 절대 경로> --data -` | JSON 객체 | 종료 코드 0이면 표준 출력 전체가 노트 텍스트다 |
| `batch` | `batch <템플릿 절대 경로> --data - --format json --output-dir <staging_dir>` | JSON 배열(1개 이상) | 종료 코드 0이면 `staging_dir`의 `1.md`…`N.md`가 레코드 순서의 결과다 |

- 쓰지 않는 옵션: `-o`, `--overwrite`, `--filename`, `--set`, `--data-json`, `--template`, `--dry-run`. 파일 이름은 Python이 만들고 스테이징 파일은 knap의 기본 이름(`<레코드 번호>.md`)을 쓴다. `--dry-run` 대신 스테이징 폴더에 실제로 렌더한다. 같은 검증을 하면서 결과물을 다시 파싱할 수 있기 때문이다.
- 표준 입력은 `json.dumps(v, ensure_ascii=False, allow_nan=False)`의 UTF-8이고, 출력은 엄격한 UTF-8로 디코딩한다. 빈 배열로는 `batch`를 부르지 않는다(knap이 오류를 낸다).
- 템플릿 경로는 서버가 정한다. 엔티티면 `<프로파일 폴더>/templates/<entity.template>`, 코어 타입이면 `backend/core_templates/<type>.knap.md`다(`ppt_import`, `ppt_link_candidate`, `ppt_knowledge`, `web_clip`, `weekly_audit` 다섯 개). 요청 문자열로 경로를 만들지 않고 볼트의 `{templates}` 폴더를 읽지 않는다.
- 시각은 `today`, `now` 변수로 넘긴다(`01` 3.1). 템플릿의 `"now" | date`는 금지하고 CI가 템플릿에서 그 문자열을 찾으면 실패한다.
- 표준 오류는 한 줄 정규식 `^(?P<source>.+?):(?P<line>\d+):(?P<column>\d+): (?P<severity>error|warning) (?P<code>[A-Z_]+)(?: \((?P<filter>[^)]+)\))?: (?P<message>.*)$`로 읽고, `source`의 `record (\d+)`가 일괄 처리의 레코드 번호다. `knap: `로 시작하는 줄은 CLI 오류다.

| 예외 | 조건 | 오류 `code` |
|---|---|---|
| `KnapUnavailableError` | 실행 파일 없음, 실행 실패, 버전이 `0.6.0`이 아님 | `knap_unavailable` |
| `KnapTimeoutError` | 시간 초과(템플릿의 정규식이 멈춘 경우 포함) | `knap_timeout` |
| `KnapTemplateError` | `PARSE_ERROR`, `UNKNOWN_FILTER`, `INVALID_FILTER_ARGUMENTS` | `template_invalid`(진단의 줄과 열 포함) |
| `KnapDataError` | `RENDER_ERROR`, `FILTER_ERROR`, `RESOLVE_ERROR` | `template_data_error`(일괄이면 `record` 포함) |
| `KnapLimitError` | `LIMIT_EXCEEDED`(값 하나 500만 자, 연산 10만 회) | `template_limit` |
| `KnapUsageError` | 그 밖의 `knap: …` 줄 | `knap_usage`(우리 쪽 결함) |
| `KnapOutputError` | `check_rendered()` 실패 | `render_output_invalid` |

경고(종료 코드 0과 `warning` 줄)는 예외가 아니고 결과의 `warnings`로 돌려줘 화면에 보인다. 코드의 HTTP 상태는 `05` 1.2가 정한다.

`check_rendered()`는 렌더 결과를 쓰기 전에 다시 읽어(`02` 2.1, 2.2) 다음을 확인한다(D-14): frontmatter가 있고 오류 상태가 아니다. 중첩 값이 없다. `type`이 `note_type`이다. 키가 `allowed_keys`와 `type`, `tags`, `aliases`, `cssclasses` 안에 있다. `expected`의 키마다 읽은 값이 넘긴 값과 같다. 마지막 검사가 템플릿의 인용 누락과 값 속 줄바꿈으로 `decision` 같은 키를 덧붙이는 위조를 막는다.

코어 예약 타입 다섯(`01` 2.3)은 프로파일 엔티티가 아니므로 만드는 워커가 `check_rendered()` 뒤에 `fill_required()`(`02` 10.2)를 자기 필수 키로 직접 부른다. 필수 키가 빌 수 있는 것은 `ppt_import`의 `project`, `target`뿐이고(4.4), 나머지 넷은 워커가 모든 키를 계산해 넣는다.

### 2.2 단일 노트 흐름

Quick-Capture와 `quick_actions`의 `create`가 쓴다(`05` 3.4의 `preview`와 `render`). `WriteOrigin`은 `human_edit`, `origin_detail`은 `api:templates.render`다. 폼, 단계의 순서, 이름 규칙은 `01` 3.2와 4장이 소유하고 여기서는 knap과 `VaultWriter`가 맞물리는 지점만 정한다.

1. 제출 값을 선언 타입으로 바꾸고 `default`와 `default_query`를 적용한다. 서버가 채운 키는 응답의 `auto_filled`에 담는다. 선언에 없는 키와 `owner`가 `plugin`·`system`인 키는 422로 거부한다. `link` 값은 대괄호 없는 이름이고 노트로 해석되어야 한다.
2. 변수 사전은 엔티티의 모든 `human`·`system` 필드(빈 값은 `01` 3.1의 표대로)와 `note_name`, `seq`, `today`, `now`다.
3. 이름에 `{seq}`가 없으면 이름을 확정해 4를 한 번 실행하고 `WriteBatch.create()`를 부른다. 있으면 `create_with_sequence(scope, render)`의 `render(seq)` 안에서 4를 실행한다(`02` 10.3).
4. `KnapRunner.render()`, `check_rendered()`(`expected`는 2의 필드 값, `allowed_keys`는 엔티티의 필드 키), `fill_required()`(`02` 10.2)를 이 순서로 부른다. 필수 표기는 렌더한 텍스트에 한다. 대상은 `required_fields`와 조건이 참인 `required_when` 필드이고, `link`와 `link_list`도 `[[ ]]`로 감싸지 않은 따옴표 문자열 `"⟦?⟧"`로 채운다. 엔티티의 폴더가 어느 경로 클래스든(`{literature}`, `{projects}` 포함) 같다.
5. 배타 생성한다. 필수 필드가 비어 있어도 거부하지 않고 `⟦?⟧`로 저장하며 채운 키를 `filled_keys`로 알린다. 파일 이름 토큰의 필드가 빈 경우만 422 `name_token_missing`이다(`01` 4장). 응답은 `{path, sha256, filled_keys, auto_filled, warnings}`이고 이름이 겹치면 409 `name_conflict`다. 미리보기(`preview`)는 4까지만 하고 쓰지 않는다.

`quick_actions`의 `patch`(소자 상태 변경)는 knap을 거치지 않는다. 폼 값을 타입 변환한 뒤 `WriteBatch.patch_frontmatter(path, changes, if_match=…)`를 `human_edit`으로 부르고, 선언한 `fields`의 줄만 바뀐다. 이 경로에서는 `fill_required()`가 불리지 않으므로 호출자가 필수 표기를 한다. 패치를 적용한 뒤의 값으로 `ProfileRegistry.required_keys(type, values)`(`01` 1.2)를 구하고, 그 가운데 폼의 `fields`에 있으면서 빈 값인 키는 `changes`에 `"⟦?⟧"`(목록은 한 항목)로 넣어 응답의 `filled_keys`에 담는다(`01` 3.2의 3). 예를 들어 `status: dead`를 고르고 `required_when`이 걸린 `death_cause`를 비우면 `death_cause: "⟦?⟧"`가 함께 쓰인다. `preview`는 같은 계산을 하되 쓰지 않는다.

### 2.3 일괄 가져오기 흐름

`backend/core/batch_import.py`의 `BatchImportService`가 맡는다. `WriteOrigin`은 `human_triggered`, `origin_detail`은 `api:templates.batch`이고 가져오기 한 번이 배치 하나다. 롤백 한 번으로 전부 되돌릴 수 있다.

```python
def preview(self, entity: str | None, upload: bytes, *, format: Literal["csv", "json", "bibtex", "csl_json"],
            column_map: Mapping[str, str | None] | None = None) -> BatchPreview: ...
def commit(self, job_id: str, *, skip_invalid: bool = False) -> BatchCommitResult: ...
# BatchPreview(job_id, entity, total, ok, errors, conflicts, ignored_columns, expires_at,
#              rows: [{row, status: "ok" | "error" | "conflict", name, path, filled_keys, warnings, errors: [{code, field, message}]}])
# BatchCommitResult(batch_id, created: list[str], skipped: [{row, code}])
```

1. **업로드 검사**: 대상 엔티티의 경로 클래스가 `human_triggered`의 생성을 허용해야 한다(`02` 3.2). `literature`, `project`처럼 사람 전용 클래스면 `entity_not_importable`이다. `bibtex`와 `csl_json`은 `entity`를 받지 않고 `literature.import_entity`로 만든다. 한도는 5 MiB와 2,000행이다. (검토 필요)
2. **파싱**: CSV는 Python `csv`로 읽는다(UTF-8, BOM 허용, 쉼표 구분, 첫 행이 헤더). JSON은 객체의 배열이다. CSL-JSON은 `id`, `title`, `author[].family`·`given`, `issued.date-parts`, `container-title`, `DOI`, `URL`을 읽는다. BibTeX는 `backend/core/bibtex.py`의 자체 파서로 읽는다. 중괄호 중첩과 따옴표 값을 처리하고 `@string`, `@comment`, `@preamble`은 건너뛰며 LaTeX 명령은 바깥 중괄호만 벗긴다. (검토 필요)
3. **헤더 매핑**(CSV, JSON): `column_map`(`{원본 열: 필드 키 | null}`)이 있으면 그것을 쓴다. 없으면 헤더가 필드의 `key`와 같거나 NFC와 casefold를 적용한 `label`(한국어, 영어)과 같은 열을 대응시킨다. `name`은 `filename_template`이 없는 엔티티의 노트 이름 열이다. 대응되지 않는 열은 `ignored_columns`에 담는다. 두 열이 한 필드에 대응되면 `duplicate_column`으로 전체를 거부한다. `owner`가 `plugin`·`system`인 필드의 열은 무시한다. 수치 출력 필드는 플러그인만 쓴다(D-05). 문헌 가져오기의 `system` 필드는 BibTeX·CSL 변환 코드가 채우고 citekey는 `01` 8.3의 규칙으로 정한다.
4. **타입 변환**(행마다, 실패는 그 행의 오류): `number`는 `int()`·`float()`가 되고 유한해야 한다(`bad_number`). `date`는 `YYYY-MM-DD`만(`bad_date`), `datetime`은 `02` 2.2의 형식만 받는다. `bool`은 `true`, `false`, `1`, `0`이다(`bad_bool`). `enum`은 허용 값과 정확히 같아야 한다(`enum_violation`). `link`는 `[[ ]]`를 벗긴 이름이 `link_to` 타입의 노트로 해석되어야 한다(`unknown_link_target`). `link_list`와 `list`는 `;`로 나눈다. `path`는 `02` 1.2의 문법 오류만 행 오류로 보고(`bad_path`) 파일이 없는 것은 경고다. 빈 셀에는 `default`와 `default_query`를 적용한다.
5. **이름과 충돌**: `01` 4장으로 이름을 만든다. `{seq}`는 범위마다 `VaultWriter.peek_sequence(scope)`(`02` 10.3)가 준 번호부터 행 순서대로 예측한다. 토큰이 비면 `name_token_missing`, 규칙에 어긋나면 `invalid_name`·`name_pattern_mismatch`다. 볼트의 노트(`Indexer.find_by_name()`, `02` 9.6)나 같은 업로드의 다른 행과 겹치면 그 행은 `conflict`(`name_conflict`, `duplicate_in_upload`)다.
6. **스테이징 렌더**: `ok`인 행만 `KnapRunner.batch()`로 `tmp/batch/<job_id>/out/`에 렌더하고 결과 파일마다 `check_rendered()`와 `fill_required()`를 적용한다. knap은 첫 실패 레코드만 알려 주므로, `KnapDataError`가 나면 그 `record`의 행을 `error`(`render_error`)로 표시하고 빼고 다시 실행한다. 10번을 넘으면 미리보기 전체가 `too_many_render_errors`다. (검토 필요)
7. **미리보기**: `BatchPreview`를 돌려준다. 여기까지 볼트에는 아무것도 쓰지 않았다. 업로드, 열 대응, 스테이징 결과는 `tmp/batch/<job_id>/`에 두고 30분 뒤와 재시작 때 지운다. 이 `job_id`는 미리보기의 id이고 1.1의 `Job`이 아니다. (검토 필요)
8. **확정**: 미리보기가 지워진 `job_id`면 `import_expired`다. `error`나 `conflict` 행이 있는데 `skip_invalid`가 거짓이면 `batch_has_errors`로 거부한다. 배치를 열고 `ok` 행을 순서대로 배타 생성한다. `{seq}`가 있는 행은 `create_with_sequence()`를 쓰고, 받은 번호가 예측과 같으면 스테이징 결과를, 다르면(그 사이 사람이 같은 범위에 노트를 만들었다) 그 행만 `KnapRunner.render()`로 다시 렌더한 결과를 돌려준다. `NoteExistsError`가 난 행은 `skipped`에 `name_conflict`로 담고 계속한다.

**테스트**(실제 knap CLI, D-28): `test_render_missing_binary_raises_unavailable`, `test_render_template_error_carries_line_and_column`, `test_check_rendered_injected_decision_key_rejected`, `test_check_rendered_unquoted_wikilink_rejected`, `test_quick_capture_empty_required_writes_uncertain_marker`, `test_quick_capture_existing_name_returns_conflict_and_keeps_file`, `test_quick_action_patch_empty_required_field_gets_uncertain_marker`, `test_new_run_links_single_active_cooldown`, `test_batch_preview_writes_nothing_to_vault`, `test_batch_preview_reports_every_bad_row`, `test_batch_commit_is_one_batch_and_rolls_back_as_one`, `test_batch_commit_sequence_race_rerenders_row`, `test_batch_plugin_owned_column_ignored`, `test_core_templates_pass_knap_validate`, `test_templates_do_not_use_now_filter`.

## 3. 측정 분석기

### 3.1 계약

| 항목 | 내용 |
|---|---|
| 모듈 | `backend/workers/measurement_analyzer.py`의 `MeasurementAnalyzer.scan()`, `precheck(path, *, waive=()) -> Verdict`, `analyze(path, *, origin, waive: Collection[str] = ())` |
| 트리거 | 60초 틱과 기동 직후(스캔), 분석 대상 노트의 색인 변경(스캔), `05` 3.7의 `run`·`reanalyze`와 알림의 확인(수동 실행) |
| 입력 | 활성 프로파일의 `analysis` 블록과 `analysis_plugins`(`01` 2.5), 대상 노트, `/data/raw` 아래의 원본 |
| 출력 | 노트 frontmatter의 선언 키 패치(3.3), `{attachments}/Analysis_Plots/<노트 이름>.<플롯 이름>.png`, `app.sqlite`의 `analysis_runs` 행 |
| `WriteOrigin` | 스캔은 `agent`, 수동 실행은 `human_triggered`. `origin_detail`은 둘 다 `plugin:<플러그인 id>`. 노트 하나가 배치 하나이고 `action`은 `analyze <노트 이름>`이다 |

스캔 대상은 활성 프로파일의 `analysis.entity` 타입이고 `state_field`가 `pending_value`인 노트다. 플러그인은 `selector_field` 값으로만 고른다(`when`). 기법 하나에 스크립트 하나다.

### 3.2 실행 전 판정

`precheck()`가 아래 표를 위에서부터 보고 `Verdict(plugin_id, error, conditions)`를 돌려준다. `error`는 실행할 수 없는 이유의 코드이고 `conditions`는 확인이 필요한 조건의 이름이다. 스캔의 "확인 요청"은 8.2의 알림이고 그 "확인 후 실행"이 `waive`에 이름을 넣어 다시 부른다. `precheck()`는 읽기만 하고 플러그인을 띄우지 않는다. 그래서 수동 실행은 `05` 3.7이 요청 안에서 `precheck()`를 부르고, `analyze()`가 실행 직전에 같은 판정을 다시 한다. `needs_path`는 면제할 수 없다. `rollback_hold`는 수동 실행에서 `error`도 `conditions`도 아니다. 사람이 되돌린 분석을 다시 돌리는 일이므로, 화면은 이 조건만 걸린 행의 "분석 실행"을 켜 두고 확인을 받은 뒤 보내며 `needs_path`가 걸린 행의 버튼은 끈다(`06` 9.4).

| 조건(이름) | 스캔 | 수동 실행 |
|---|---|---|
| 타입이 활성 프로파일의 `analysis.entity`가 아님, frontmatter 오류 | 대상이 아니다 | `error: not_analyzable` |
| selector 값을 맡는 플러그인이 없음 | 건너뛴다(점검이 `no_plugin`으로 보고) | `error: no_plugin` |
| 사용자 프로파일의 플러그인이 신뢰 확인 전(`01` 11장) | 건너뛰고 `plugin_untrusted` 알림 | `error: plugin_untrusted` |
| 원본 경로가 빈 값(`raw_missing`, 이름은 `needs_path`) | 실행하지 않고 확인 요청 `analysis_needs_path` | `conditions`에 남는다 |
| 원본 경로 오류(`02` 1.2의 나머지 코드) | 실행하지 않고 경고 알림 `analysis_path_invalid` | `error`가 그 `raw_*` 코드 |
| 필수 필드가 빈 값(`missing_conditions`) | 실행하지 않고 확인 요청 `analysis_missing_conditions` | `waive`에 있으면 진행 |
| `state_field`가 `done_value`이거나 이 플러그인의 출력 필드에 값이 있음(`overwrite`) | 실행하지 않고 확인 요청 `analysis_overwrite` | `waive`에 있으면 진행. 재분석이 이 경로다 |
| 롤백 보류가 걸린 경로(`rollback_hold`) | 건너뛴다 | 진행(화면이 먼저 확인을 받는다. 성공하면 보류가 풀린다) |
| 같은 노트 해시, 원본 서명, 플러그인 해시로 직전 실행이 실패 | 건너뛴다(같은 실패를 매분 되풀이하지 않는다) | 진행 |
| 노트 파일이 10초 안에 바뀜 | 다음 주기로 미룬다(사람이 아직 쓰는 중이다) | 진행 (검토 필요) |

### 3.3 실행과 기록

1. 노트를 읽어 파일 해시와 `properties`를 얻고 `resolve_external_path("raw", …)`로 원본을 연다.
2. `tmp/analysis/<job_id>/`에 `request.json`(`plugin_file`, `plugins_dir`, `AnalysisContext`의 필드)과 빈 `out/`을 만든다.
3. `python -m backend.plugin_runner <job_dir>`를 띄운다. 러너는 `plugins_dir`을 `sys.path` 맨 앞에 넣고 파일 경로로 모듈을 import해 `Plugin().run(ctx)`를 부른 뒤 `result.json`을 쓴다. `plots`의 값은 `out/` 기준 파일 이름이다(`quicklook` → `quicklook.png`). 종료 코드는 0(결과 있음), 3(`PluginInputError`), 그 밖(예외)이다. 표준 출력은 해석하지 않고 끝 4,000자만 기록에 남긴다.
4. 추가 환경은 `MPLBACKEND=Agg`, `OMP_NUM_THREADS=1`, `OPENBLAS_NUM_THREADS=1`, `MKL_NUM_THREADS=1`이다. 스레드 수를 고정하는 것은 결과를 결정론적으로 두기 위해서다. 시간 제한은 `timeout_s`이고, 프로세스별 메모리 한도는 걸지 않는다(`RLIMIT_AS`는 numpy의 가상 메모리 예약과 충돌한다). (검토 필요)
5. `result.json`을 `01` 7.1의 표로 검증한다. 프로파일과 파일을 보지 않아도 되는 검사(품질 값, `check`의 사유, 숫자 타입, 플롯의 수와 이름)는 `backend/plugin_api.py`의 `AnalysisResult.shape_errors()`와 상수 `QUALITY_VALUES`, `PLOT_NAME_PATTERN`, `MAX_PLOTS`를 쓴다. `output_fields` 밖의 키와 플롯 파일(`out/` 안의 PNG이고 `MAX_PLOT_BYTES` 이하)은 분석기가 본다. `PluginInputError`, 예외, 시간 초과, 결과 전체를 버리는 경우는 노트를 바꾸지 않고 `analysis_failed` 알림을 올린다.
6. 배치를 열어 노트를 다시 읽는다. `data_path_field`, `selector_field`, `state_field` 값이 1과 다르면 결과를 버린다(`stale_input`).
7. 플롯을 `write_attachment()`로 쓴다(`Analysis_Plots` 아래는 교체 허용, `02` 6.1). 파일 이름은 `safe_filename(<노트 이름>).<플롯 이름>.png`이고 노트 이름이 들어가 볼트에서 유일하다.
8. `patch_frontmatter()`로 아래 키만 바꾼다. 플롯을 먼저 쓰므로 "처리됨인데 플롯이 없는" 상태가 생기지 않는다.

| 패치하는 키 | 값 |
|---|---|
| 이 플러그인의 `output_fields` 중 결과에 유한한 숫자가 있는 것 | 그 숫자(`02` 2.3의 숫자 형식) |
| 이 플러그인의 `output_fields` 중 결과에 없거나 NaN·무한대인 것 | 빈 값(`key:`). 이전 값이 지워지고 품질이 `check`가 된다 |
| `state_field` | `done_value` |
| `quality_field` | `ok` 또는 `check` |

- 그 밖의 키와 본문은 바꾸지 않는다. 다른 플러그인의 출력 필드도 건드리지 않는다. 분석기는 본문에 플롯 임베드를 넣지 않는다. 사람이 `![[Raman-261006-01.quicklook.png]]`를 쓴다.
- **출처 기록은 노트 밖에 둔다.** `02` 3.2의 정책이 위 키만 허용하므로 플러그인 id나 입력 해시 같은 출처 키를 노트에 쓸 수 없다. 대신 세 곳에 남는다: 감사 로그(`origin_detail`, `keys`, 전후 해시), `[agent]` 커밋의 트레일러, `app.sqlite`의 `analysis_runs`.
- `analysis_runs`의 열: `id`, `note_path`, `plugin_id`, `plugin_sha256`, `params_sha256`, `data_path`, `data_signature`(파일은 `<크기>:<mtime_ns>`), `data_sha256`, `origin`, `started_at`, `duration_ms`, `outcome`(`written`, `rejected`, `failed`, `stale`), `error_code`, `quality`, `quality_reasons_json`, `fields_json`, `plots_json`, `batch_id`, `log_tail`. `05` 3.7의 `MeasurementResult`는 노트의 최신 행에서 품질 사유, 플롯 목록, `last_run`을 읽는다. 이 표는 지워져도 재분석으로 다시 만들어진다(플러그인이 결정론적이다). `data_sha256`은 256 MiB 이하 파일에만 채운다. (검토 필요)
- `outcome`의 `rejected`는 결과 전체를 버린 것, `stale`은 6에서 버린 것이다. `analyze` 작업의 `result`는 그 행의 `{outcome, error_code, quality, batch_id}`다. 쓰기가 `GuardrailViolationError`로 막히면 `failed`와 그 코드다.

**테스트**: `test_scan_raw_note_writes_declared_keys_only`(줄 단위 diff가 선언 키뿐), `test_analyze_nan_output_cleared_and_quality_check`, `test_analyze_missing_path_raises_confirmation_and_does_not_run`, `test_analyze_processed_note_requires_overwrite_waiver`, `test_analyze_missing_conditions_requires_waiver`, `test_analyze_absolute_path_warns_and_does_not_run`, `test_analyze_note_changed_during_run_discards_result`, `test_scan_does_not_repeat_same_failure`, `test_plugin_extra_field_discards_whole_result`, `test_plugin_runs_in_child_process_not_app_process`, `test_untrusted_user_plugin_is_not_executed`, `test_llm_origin_patch_entity_note_denied`(`02`와 공유), `test_profile_switch_changes_scan_target`.

## 4. PPT 수집기

### 4.1 계약과 안정화

| 항목 | 내용 |
|---|---|
| 모듈 | `backend/workers/ppt_watcher.py`의 `PptWatcher.poke(path)`, `rescan(*, origin, source_path=None)`, `import_file(source_path, *, origin)` |
| 트리거 | 옵저버 이벤트(힌트), 기동 직후와 60초 틱의 폴더 대조, Overview의 "PPT 폴더 재스캔" 버튼(`05` 3.14), 알림의 확인 |
| 입력 | `/data/ppt_watch` 아래의 `.pptx`(읽기 전용, `resolve_external_path("ppt_watch", …)`), 활성 프로파일의 `ppt_target_entities` |
| 출력 | `{ppt_imports}/<프로젝트>/<대상>/<덱 이름>.import.md`, `{attachments}/PPT_Imports/<content_hash>/slide-NN.png`(번호 표기는 4.3) |
| `WriteOrigin` | 자동은 `agent`, 재스캔과 알림의 확인은 `human_triggered`. `origin_detail`은 `worker:ppt_watcher`, `action`은 `import ppt <덱 이름>` |

- **옵저버**: `WATCH_MODE=auto`면 네이티브 옵저버를 쓰고 시작에 실패하면 `PollingObserver(timeout=5)`로 내려간다. `poll`이면 처음부터 폴링이다. 이벤트의 종류는 믿지 않고 경로만 `poke()`에 넘긴다. 기준은 틱마다 하는 폴더 대조(모든 `.pptx`를 `poke()`)다.
- **대상 파일**: 확장자가 `.pptx`(대소문자 무시)인 일반 파일이다. `~$*`, `.`으로 시작하는 이름, `.~lock.*#`, `*.tmp`, 0바이트 파일, 심링크는 무시한다. 덱의 동일성은 감시 루트 기준 상대 경로(NFC)인 `source_path`다.
- **안정화 관문**: `(size, mtime_ns)`가 2.0초 동안 변하지 않고 `zipfile.ZipFile`로 열려 `[Content_Types].xml`이 있을 때만 통과한다. 복사 중인 파일은 ZIP 목록이 없어 열리지 않는다. 120초가 지나도 열리지 않으면 `ppt_failed`(`incomplete_or_corrupt`)다. (검토 필요)
- **처리 여부 캐시**: `<STATE_PATH>/cache/ppt_seen.json`에 `{source_path: {size, mtime_ns, source_sha256, content_hash, outcome}}`를 둔다. `(size, mtime_ns)`가 같으면 파일을 읽지 않는다. 캐시가 지워져도 4.2의 2~4단계가 가져오기 노트의 frontmatter로 같은 결론을 낸다(D-02).

### 4.2 처리 순서

1. 원본을 `tmp/ppt/<job_id>/input.pptx`로 복사하면서 `source_sha256`(파일 바이트)을 구한다. 복사 뒤 원본의 `(size, mtime_ns)`가 달라졌으면 버리고 다시 `poke()`한다. 이후 단계는 모두 사본만 읽는다(D-16).
2. 색인에서 `type: ppt_import`이고 `source_path`가 같은 노트를 찾는다. 사람이 옮긴 위치에서도 찾는다. `source_sha256`이 같으면 끝낸다.
3. 한도를 본다: 파일 200 MiB, 압축을 푼 합계 1 GiB, 슬라이드 300장. 넘거나 `python-pptx`가 열지 못하면(손상, 암호) `ppt_failed`다. (검토 필요)
4. `content_hash`를 구한다. ZIP 멤버 가운데 `docProps/`와 디렉터리 항목을 뺀 것을 이름순으로 놓고 `이름 + NUL + 압축을 푼 바이트의 SHA-256`을 이어 해시한 64자다. 기존 노트의 값과 같으면 볼트에 쓰지 않고 캐시만 고친다(같은 내용을 다시 저장한 경우). 다만 `slides_rendered: false`이고 지금은 렌더링할 수 있으면 6과 9를 한다.
5. 슬라이드를 `prs.slides` 순서로 1부터 센다. 숨김 슬라이드(`slide._element.get("show") == "0"`)도 번호에 넣는다. 텍스트는 도형을 문서 순서로 돌며(그룹은 재귀) 텍스트 프레임의 문단을 줄바꿈으로 잇고, 표는 행마다 셀을 ` | `로 잇는다. `\x0b`는 줄바꿈으로 바꾼다. 발표자 노트는 `notes_slide.notes_text_frame.text`다. 차트와 SmartArt 안의 글자는 추출하지 않는다.
6. `Capabilities.ppt_render`가 참이면 렌더링한다(4.3). 거짓이거나 실패하면 `slides_rendered: false`와 `render_error`를 적고 텍스트만으로 계속한다.
7. 새 덱이면 프로젝트와 대상을 정하고(4.4) 경로를 만든다. 기존 덱이면 그 노트의 경로를 그대로 쓴다.
8. `backend/core_templates/ppt_import.knap.md`를 렌더하고 `check_rendered()`를 부른다.
9. 배치를 열어 PNG를 `write_attachment()`로 쓴 다음 `write_generated()`로 노트를 쓴다. 이미 있는 PNG는 건너뛴다(내용 해시마다 이미지를 보존한다).
10. 노트가 새로 쓰였으면 지식 연결기의 `sync(source_path)`와 Track B(5.4)를 큐에 넣는다. 임시 폴더를 지운다.

### 4.3 렌더링

```text
soffice --headless --norestore --nologo --nodefault --nolockcheck
  -env:UserInstallation=file://<STATE_PATH>/libreoffice/profile
  --convert-to pdf:impress_pdf_Export:{"ExportHiddenSlides":{"type":"boolean","value":"true"}}
  --outdir <job_dir> <job_dir>/input.pptx
pdftoppm -png -scale-to-x 1600 -scale-to-y -1 <job_dir>/input.pdf <job_dir>/page
```

- 성공은 종료 코드가 아니라 `input.pdf`가 있고 비어 있지 않은지로 판정한다. `soffice`는 한 번에 하나만 실행한다(프로파일 폴더를 공유한다).
- `pdftoppm`이 붙이는 번호의 자릿수는 쪽수에 따라 달라지므로 그 이름을 쓰지 않는다. `page-<숫자>.png`의 숫자를 읽어 정렬하고 직접 `slide-NN.png`로 이름을 붙인다. 번호는 슬라이드마다 두 자리 이상으로 채운다(`%02d`). 7번은 `slide-07.png`, 100번은 `slide-100.png`이고 가져오기 노트의 `## Slide NN`도 같다. 표기가 덱의 장수가 아니라 그 슬라이드의 번호만으로 정해지므로, 덱이 99장을 넘어도 이미 만든 `#Slide 07` 링크와 PNG 이름은 바뀌지 않는다. frontmatter의 `slide_number`처럼 기계가 읽는 값은 0을 채우지 않은 정수다.
- PNG 수가 4.2의 슬라이드 수와 다르면 이미지를 하나도 쓰지 않고 `render_error: "page_count_mismatch"`로 둔다. 번호가 어긋난 이미지를 근거로 보여 주지 않기 위해서다.
- 이 명령들은 조사 환경에 도구가 없어 실행하지 못했다. Step 5의 종단 검증에서 숨김 슬라이드와 한글 글꼴을 포함해 확인한다(`07`). 가로 1600 px는 기본값이다. (검토 필요)

### 4.4 프로젝트와 대상 배정

- **프로젝트**는 `source_path`의 첫 폴더 이름이다(D-16). 감시 루트 바로 아래의 파일이면 정하지 못한 것이다.
- **대상 후보**는 `ppt_target_entities`의 엔티티마다 색인에 있는 그 타입 노트의 이름이다. 이름이 텍스트에 나오고 앞뒤 글자가 문자나 숫자가 아니면(`str.isalnum()`) 일치다. 대소문자를 구분하고, 겹치는 일치는 가장 긴 이름만 남긴다. `via`가 있으면 그 `link` 필드가 가리키는 노트로 바꾼다(측정 ID가 나오면 그 시료).
- **대상 결정**: 파일 이름에서 찾은 후보가 정확히 하나면 그것이다. 둘 이상이면 정하지 못한 것이다. 하나도 없으면 모든 슬라이드의 텍스트와 발표자 노트에서 찾아 정확히 하나일 때만 그것이다.
- 정하지 못한 자리는 경로에서 `_Unassigned`, frontmatter에서 `"⟦?⟧"`다(`fill_required()`를 `project`, `target`으로 부른다). 대상마다 노트를 복제하지 않는다.
- **경로**: `{ppt_imports}/<safe_filename(프로젝트)>/<safe_filename(대상 이름)>/<덱 이름>.import.md`. 덱 이름은 `safe_filename(PPT 파일 이름에서 확장자를 뗀 것)`이고 원래 제목은 `title`에 남긴다. 같은 basename의 노트가 볼트에 이미 있고 그 `source_path`가 다르면 덱 이름 뒤에 ` (<source_path의 SHA-256 앞 8자>)`를 붙인다.
- `project`와 `target`은 사람 소유 키다(`02` 3.3). 한 번 적힌 뒤에는 사람만 바꾸고 다시 가져와도 유지된다. v1에는 파일 이동이 없으므로(D-30) 사람이 값을 고쳐도 폴더는 처음 배정한 자리에 남고, 기준은 frontmatter다.

### 4.5 가져오기 노트 형식

````markdown
---
type: ppt_import
title: "[그룹미팅] 2026-10-26 발표"
project: "TBG"
target: "[[S-261006-03]]"
source_path: "TBG/2026-10/[그룹미팅] 2026-10-26 발표.pptx"
source_sha256: "9c1e…(64자)"
content_hash: "3f9a…(64자)"
slide_count: 1
hidden_slides: []
slides_rendered: true
render_error: ""
source_missing: false
slide_hashes:
  - "a1b2c3d4e5f60718"
generated_by: "worker:ppt_watcher"
body_sha256: "…(64자)"
---
# 그룹미팅 2026-10-26 발표

## Slide 01

![[_attachments/PPT_Imports/3f9a…/slide-01.png]]

### 텍스트

```text
Tc rises to 1.7 K at the magic angle.
[[@cao2018unconventional]] 결과와 비교
```
````

- `target`은 링크(계보의 PPT 근거 엣지가 된다, `01` 5장), `project`는 폴더 이름 문자열이다. `hidden_slides`는 숨김 슬라이드 번호의 목록, `slide_hashes`는 슬라이드 순서의 목록이고 항목은 `normalize_evidence(텍스트 + "\n" + 발표자 노트)`(`04` 2.4)의 SHA-256 앞 16자다.
- 슬라이드 구역은 순서대로 숨김이면 `> [!note] 숨김 슬라이드`, `slides_rendered`가 참이면 이미지 임베드, `### 텍스트`, 발표자 노트가 있으면 같은 펜스 형식의 `### 발표자 노트`다. 본문의 제목 줄은 `title`이 아니라 덱 이름을 쓴다. 파일 이름의 `[[ ]]`가 링크가 되지 않는다.
- 슬라이드 텍스트는 코드 펜스 안에만 넣는다. 펜스는 내용의 가장 긴 백틱 연속보다 하나 긴 백틱(최소 3개)이다. 슬라이드에 적힌 `#`, `[[링크]]`, `![[임베드]]`, 콜아웃, HTML이 노트의 구조나 그래프의 링크가 되지 않는다. 해석, 개념, 핵심 데이터 문장은 만들지 않는다.
- `backend/core/ppt_format.py`의 `parse_import_note(text) -> ImportNote(frontmatter, slides: list[SlideSection(number, text, notes, hidden, image)])`가 이 형식을 읽는다. 지식 연결기, 승인 화면, 관련 슬라이드(`05` 3.2), Q&A 검색(`04` 3.1), MCP 읽기 계층(`04` 5.1)이 이 함수만 쓴다. `04`의 `SlideInput.text`는 `text`와 `notes`를 줄바꿈으로 이은 것이다. 구역은 `^## Slide (\d{2,})$` 줄로 시작하고 `number`는 그 숫자의 정수다. 화면의 슬라이드 인용 서랍도 같은 정규식으로 본문을 자르므로(`06` 6.7) 이 제목 형식을 바꾸면 함께 바꾼다. 형식이 깨졌으면 `ImportNoteFormatError`이고 그 덱은 동기화에서 빠지며 점검이 보고한다. Q&A는 그런 노트를 일반 노트로 발췌한다(`04` 3.1).

### 4.6 다시 가져오기와 실패

| 상황 | 동작 |
|---|---|
| `content_hash`가 다르고 노트 본문이 그대로 | 새 `<content_hash>/` 폴더에 PNG를 쓰고 노트를 덮어쓴다. `project`, `target`, `tags`는 유지되고 이전 해시 폴더는 남는다 |
| `content_hash`가 다르고 사람이 본문을 고침 | 덮어쓰지 않는다. 새 내용은 `.labsb/pending/`에 가고 `generated_blocked` 알림이 오른다(`02` 4장). PNG는 쓴다. 사람이 "새 것 채택"을 하면 그 `human_edit` 변경을 지식 연결기가 받아 처리한다 |
| 원본 파일이 감시 폴더에서 사라짐 | 폴더 목록을 정상적으로 읽은 대조에서만 `source_missing: true`를 패치한다. 후보와 지식 노트는 그대로 둔다. 이름을 바꾼 덱은 새 덱으로 가져온다 |
| `/data/ppt_watch`가 없거나 읽을 수 없음 | 수집기는 `disabled`이고 `ppt_watch_unavailable` 알림을 올린다 |
| 손상·암호·한도 초과·추출 예외 | 노트를 만들지 않고 `ppt_failed` 알림을 올린다. 캐시에 `outcome: failed`를 적어 같은 바이트로는 다시 시도하지 않는다 |
| 렌더링 실패나 시간 초과 | 텍스트만으로 노트를 쓰고 `ppt_render_failed` 알림을 올린다 |

"PPT 폴더 재스캔"은 캐시의 `failed` 표시를 지우고 모든 파일을 다시 넣으며, `slides_rendered: false`인 덱의 렌더링을 다시 시도한다. `human_triggered`이므로 롤백 보류가 걸린 덱도 다시 가져온다. 알림의 확인은 같은 일을 그 `source_path` 하나에 한다.

**테스트**: `test_gate_slow_copy_emits_one_stable_event`, `test_gate_ignores_office_owner_file`, `test_same_bytes_writes_nothing`, `test_resaved_same_content_writes_nothing`, `test_changed_content_overwrites_and_keeps_old_png_folder`, `test_human_edited_import_note_not_overwritten_and_pending_stored`, `test_source_changed_during_copy_is_retried`, `test_hidden_slide_keeps_numbering`, `test_page_count_mismatch_writes_no_images`, `test_render_unavailable_sets_slides_rendered_false`, `test_slide_number_is_two_digits_until_99_then_unpadded`, `test_target_single_filename_match_assigned`, `test_target_ambiguous_goes_to_unassigned_with_marker`, `test_measurement_id_resolves_to_sample_via_link`, `test_slide_text_with_markdown_stays_inside_fence`, `test_dash_prefixed_deck_name_never_reaches_argv`, `test_import_note_roundtrips_through_parser`. 렌더링 테스트는 `requires_soffice` 마커로 이미지 안에서만 돈다.

## 5. 지식 연결기

### 5.1 계약

| 항목 | 내용 |
|---|---|
| 모듈 | `backend/workers/knowledge_linker.py`의 `KnowledgeLinker.sync(source_path=None)`, `run_track_b(source_path, *, origin)`, `links_for(source_path) -> list[KnowledgeLink]` |
| 트리거 | 60초 틱, 승인·거절·연결 해제 직후의 즉시 요청(`priority` 0, `05` 3.6), 후보나 가져오기 노트의 색인 변경, 수집기의 가져오기 완료, 승인 화면의 "추천 실행" 버튼(Track B) |
| 입력 | `type: ppt_import` 노트(4.5의 파서), `type: ppt_link_candidate` 노트, `{literature}`와 `{concepts}`의 노트, `ClaudeService` |
| 출력 | `{ppt_review}/<덱 이름>/…md`(후보), `{ppt_knowledge}/<덱 이름>.knowledge.md`(지식 노트) |
| `WriteOrigin` | 동기화는 `agent`와 `worker:knowledge_linker`. Track B의 후보 생성은 `llm:track_b`이고 자동이면 `agent`, 사람이 깨웠으면 `human_triggered` |

연결의 근거는 두 가지뿐이다. Track A가 슬라이드에서 계산한 자동 연결과, 사람이 `decision: approved`로 바꾼 후보다. `KnowledgeLink`는 `(source_path, slide_number, evidence_sentence, target_note, link_method, source_sha256, candidate_path | None, stale)`이고 `05` 3.2의 관련 슬라이드가 `links_for()`로 읽는다.

### 5.2 Track A: 정확 일치(LLM 없음)

| `link_method` | 근거 문장 | 규칙 |
|---|---|---|
| `explicit_link` | 그 링크가 있는 줄 | 슬라이드 텍스트나 발표자 노트에 `[[이름]]`이 있다(`\|별칭`, `#구간` 허용). 이름을 `02` 9.3으로 해석해 노트가 정확히 하나일 때만 연결한다 |
| `direct_quote`(DOI) | DOI가 있는 줄 | 텍스트에서 `10\.\d{4,9}/[^\s"<>]+`를 찾아 끝의 `.,;)`를 떼고 소문자로 바꾼다. `doi` 속성(소문자, `https://doi.org/` 제거)이 같은 문헌 노트가 정확히 하나일 때만 연결한다 |
| `direct_quote`(제목) | 제목이 시작하는 줄 | 문헌 노트의 `title`을 `normalize_evidence()` 뒤 casefold한 문자열이 같은 방식으로 만든 슬라이드 텍스트의 부분 문자열이다. 그 제목의 문헌 노트가 정확히 하나이고 제목이 20자 이상이어야 한다 (검토 필요) |

- 대상이 없거나 둘 이상이면(모호) 연결하지 않고 후보도 만들지 않는다. 건수만 작업 결과에 남긴다.
- "문헌 노트"는 `ProfileRegistry.literature()`의 `import_entity` 타입 노트다. 연결 대상 이름은 같은 citekey의 `@<citekey>.md`가 있으면 `@<citekey>`, 없으면 `@<citekey>.import`다. 해석 노트가 나중에 생기면 다음 주기에 대상이 바뀐다.
- 자동 연결은 파일로 저장하지 않고 동기화 때마다 가져오기 노트에서 다시 계산한다. 사람이 아닌 주체는 `decision: pending`이 아닌 후보를 만들 수 없기 때문이다(`02` 3.2).
- **자동 연결의 해제**: 관련 슬라이드 패널의 "연결 해제"(`06` 6.2)가 그 `(source_path, slide_number, target_note)`에 대해 `decision: rejected`, `link_method`가 원래 방식인 후보 파일을 `human_edit`으로 만든다(`origin_detail`은 `api:approvals.unlink`, 경로는 `05` 3.6의 `POST /api/approvals/unlink`). 요청은 `source_path` 대신 가져오기 노트의 경로 `import_path`를 받고, 서버가 그 노트의 `source_path`로 `links_for()`에서 연결을 찾는다. 사람의 생성이라 `decision: rejected`가 정책에 걸리지 않는다(`02` 3.2). 파일 이름과 키는 5.3과 같되 `reason`은 빈 문자열, `confidence`는 빈 값이고, 사람이 만든 파일이라 스탬프(`generated_by`, `body_sha256`)가 없다. 그래서 5.5의 무효화 패치는 스탬프가 있는 후보에만 한다. 같은 세 값의 `rejected` 후보가 있으면 자동 연결을 적용하지 않는다. 이 후보는 승인 화면의 `rejected` 탭에 나오고, "다시 승인"으로 `decision`을 `approved`로 바꾸면 연결이 다시 적용된다.

### 5.3 후보 파일

경로는 `{ppt_review}/<덱 이름>/<덱 이름> s<NN> <safe_filename(대상 이름)> <cid>.md`다. `<NN>`은 4.3의 번호 표기다(`s07`, 100번째부터 `s100`). `<cid>`는 `source_path`, 슬라이드 번호, 대상 이름, 근거 문장을 줄바꿈으로 이은 문자열의 SHA-256 앞 8자다. 덱 이름과 대상 이름은 각각 60바이트에서 자른다. 이름이 내용에서 나오므로 같은 후보를 다시 만들면 배타 생성이 실패하고, 거절된 후보가 되살아나지 않는다.

```markdown
---
type: ppt_link_candidate
decision: pending
link_method: "llm_inferred"
slide_number: 1
evidence_sentence: "Tc rises to 1.7 K at the magic angle."
target_note: "@cao2018unconventional"
reason: "슬라이드의 임계온도 값이 이 논문의 주요 결과와 같다."
confidence: 0.82
invalidated: false
slide_hash: "a1b2c3d4e5f60718"
source_path: "TBG/2026-10/[그룹미팅] 2026-10-26 발표.pptx"
source_sha256: "9c1e…(64자)"
content_hash: "3f9a…(64자)"
generated_by: "llm:track_b"
body_sha256: "…(64자)"
---
# 연결 후보: 그룹미팅 2026-10-26 발표 · Slide 01

- 대상: `@cao2018unconventional`
- 근거 문장: `Tc rises to 1.7 K at the magic angle.`
- 이유(모델 출력): `슬라이드의 임계온도 값이 이 논문의 주요 결과와 같다.`
```

- 키는 개요 6장의 후보 레코드 키(`slide_hash` 포함)와 생성 파일의 공통 키다. `slide_hash`는 만들 때의 그 슬라이드 해시(4.5의 `slide_hashes` 항목)이고 5.5의 무효화 판정에 쓴다. `decision`의 값은 따옴표 없는 `pending`, `approved`, `rejected`다.
- `target_note`는 대괄호 없는 이름이고 본문에도 위키링크를 쓰지 않는다. 대기 중인 후보가 그래프와 역링크에 나타나지 않게 하기 위해서다. 슬라이드와 모델에서 온 문자열은 본문에 코드 스팬으로만 넣는다(공백을 줄인 한 줄, 내용의 백틱 연속보다 하나 긴 백틱).
- 사람이 바꾸는 키는 `decision`뿐이다(`02` 3.3의 사람 소유 키). 워커가 바꾸는 키는 `invalidated`와, 후보를 다시 유효로 돌릴 때(5.4의 8) 함께 고치는 `slide_hash`, `source_sha256`, `content_hash`뿐이다. 모두 `agent`의 기계 키 패치로 허용된다(`02` 3.2).
- 승인 화면은 근거 슬라이드 이미지를 후보의 `content_hash` 폴더에서 읽는다. 덱이 바뀌어도 후보를 만든 버전의 이미지가 남아 있다.

### 5.4 Track B: Claude 추론 후보

1. 실행 조건을 본다. 자동 실행은 수집기가 새 `content_hash`의 노트를 쓴 직후 한 번뿐이다. `ClaudeService.status().enabled`가 거짓이면 API를 부르지 않고 지식 노트에 `track_b_status: disabled`를 적는다. 알림은 올리지 않는다(`04` 1.2). 키 없이 가져온 덱과 `incomplete`인 덱은 승인 화면의 "추천 실행"(`05` 3.6)으로 실행하고, 키를 나중에 넣어도 지난 덱을 한꺼번에 보내지 않는다. (검토 필요)
2. 코퍼스를 만든다. 설치된 모든 프로파일의 `{literature}`와 `{concepts}` 아래 노트가 대상이다. 문헌은 citekey마다 문서 하나로 합치고(가져오기 노트의 제목과 본문, 해석 노트의 본문), 이름은 5.2의 대상 이름 규칙을 따른다. 본문은 문서당 앞 20,000자만 쓴다. (검토 필요)
3. 슬라이드마다 `SlideInput.text`로 BM25 상위 4개(점수가 0보다 큰 것)를 구한다. `backend/core/bm25.py`의 `Bm25Index(docs).top(query, k)`이고 Okapi BM25(`k1=1.5`, `b=0.75`)다. 토큰은 NFKC와 casefold 뒤의 2자 이상 ASCII 영숫자 연속, 그리고 한글·한자 연속의 글자 2-gram이다. 2-gram은 조사가 붙은 낱말과 붙여 쓴 복합어를 찾기 위한 것이다. (검토 필요)
4. 슬라이드를 번호순으로 8장씩 묶는다. 묶음의 후보 노트는 슬라이드별 결과의 합집합에서 최고 점수순 12개다. `CandidateNote`의 `name`은 2의 대상 이름, `path`·`type`·`title`은 그 노트의 색인 값, `summary`는 본문에서 제목 줄을 뺀 앞 600자다. 후보가 없는 묶음과 정규화 텍스트가 8자 미만인 슬라이드는 보내지 않는다(`04` 2.1).
5. 묶음마다 `ClaudeService.suggest_links()`를 차례로 부른다. `status`의 처리와 검증은 `04` 2.3과 2.4가 정한다.
6. `accepted`를 합쳐 `confidence` 내림차순 20건을 남긴다(`04` 2.4). 그중 Track A가 같은 슬라이드에서 같은 대상에 이미 연결한 것, 같은 `(source_path, slide_number, target_note)`와 같은 `slide_hash`의 `rejected` 후보가 있는 것, 같은 이름의 파일이 있는 것은 뺀다. 다만 그 파일이 `invalidated: true`인 `pending` 후보면 8에서 다시 유효로 돌릴 목록에 넣는다.
7. `llm:track_b` 배치를 열어 후보를 `backend/core_templates/ppt_link_candidate.knap.md`로 렌더한 결과로 배타 생성한다. `check_rendered()`의 `expected`에 후보 키 전부를 넣는다. 이 배치는 생성만 한다. `llm:` 배치에는 `candidate`의 `decision: pending` 생성만 허용되기 때문이다(`02` 3.2).
8. `worker:knowledge_linker` 배치로 6에서 모은 후보의 `slide_hash`, `source_sha256`, `content_hash`를 지금 값으로, `invalidated`를 `false`로 패치하고(해시를 그대로 두면 다음 동기화가 다시 무효로 돌린다), 지식 노트의 `track_b_status`와 `track_b_content_hash`를 갱신한다. 모든 묶음이 `ok`면 `done`, 하나라도 `refused`·`truncated`·`invalid`·`error`면 `incomplete`이고 `track_b_incomplete` 알림을 올린다. 자동으로는 다시 시도하지 않는다. 호출마다 비용이 들기 때문이다.

### 5.5 동기화: 60초 주기와 즉시 실행

1. 색인에서 `ppt_import` 노트와 `ppt_link_candidate` 노트를 읽는다. 덱의 입력 지문은 가져오기 노트의 `sha256`, 그 덱 후보들의 `(path, sha256)` 목록, 노트 집합의 세대 번호다. 세대 번호는 연결기가 색인 구독에서 노트 생성·삭제와 문헌 노트 변경을 셀 때마다 올린다. 지문이 지난 주기와 같은 덱은 건너뛴다.
2. **무효화**: `decision: pending`인 후보의 `slide_hash`가 가져오기 노트의 `slide_hashes[slide_number - 1]`과 다르거나 그 슬라이드가 없으면 `invalidated: true`로, 같으면 `false`로 맞춘다. 슬라이드 텍스트가 바뀐 후보만 다시 검토 대상이 된다. 판정이 후보에 적힌 해시만 보므로 중간에 멈췄다 다시 해도 결과가 같다.
3. **적용 집합**을 만든다: Track A의 자동 연결(5.2의 해제 규칙 적용)과, `decision: approved`이고 `target_note`가 노트 하나로 해석되는 후보다. `pending`과 `rejected`는 넣지 않는다. 같은 `(slide_number, target_note)`에 자동 연결과 승인된 후보가 함께 있으면(해제했다가 다시 승인한 경우) 연결 하나로 합치고 `candidate_path`는 그 후보다. `approved`였다가 `rejected`가 된 후보는 이 단계에서 빠지므로 다음 주기에 연결이 풀린다. 파일을 지우지 않는다.
4. `approved` 후보의 `slide_hash`가 현재와 다르면 연결은 유지하고 `stale`로 표시한다. 승인은 사람의 결정이므로 워커가 뒤집지 않고, 지식 노트와 주간 점검에 "근거 슬라이드가 바뀜"으로 보인다.
5. `backend/core_templates/ppt_knowledge.knap.md`로 지식 노트를 렌더해 `write_generated()`로 쓴다. 연결이 하나도 없어도 노트는 둔다. 결과가 같으면 쓰이지 않는다.
6. `decision` 값이 세 가지가 아니거나 frontmatter가 오류인 후보는 적용하지 않고 점검이 `candidate_invalid`로 보고한다.

승인 화면의 대기 목록, KPI, MCP의 `list_pending_candidates`는 `invalidated: true`인 후보를 기본으로 빼고 따로 센다. 사람이 지식 노트의 본문을 고쳤으면 덮어쓰지 않고 `generated_blocked` 알림을 올린다(`02` 4장).

### 5.6 PPT 지식 노트 형식

```markdown
---
type: ppt_knowledge
title: "[그룹미팅] 2026-10-26 발표"
import_note: "[[그룹미팅 2026-10-26 발표.import]]"
source_path: "TBG/2026-10/[그룹미팅] 2026-10-26 발표.pptx"
source_sha256: "9c1e…(64자)"
content_hash: "3f9a…(64자)"
links:
  - "[[@cao2018unconventional]]"
link_count: 1
track_b_status: "done"
track_b_content_hash: "3f9a…(64자)"
generated_by: "worker:knowledge_linker"
body_sha256: "…(64자)"
---
# 그룹미팅 2026-10-26 발표: 지식 연결

## Slide 01 → [[@cao2018unconventional]]

- 근거 슬라이드: [[그룹미팅 2026-10-26 발표.import#Slide 01|Slide 01]]
- 근거 문장: `[[@cao2018unconventional]] 결과와 비교`
- 연결 방식: explicit_link
- 원본 SHA256: `9c1e…(64자)`
```

- 연결 하나가 `##` 구역 하나이고 순서는 슬라이드 번호, 대상 이름, 연결 방식이다. 구역마다 근거 슬라이드, 근거 문장, 연결 방식, 원본 SHA256 네 줄이 있다. 승인된 후보에서 온 연결은 방식 뒤에 후보 노트 이름을 코드 스팬으로 붙이고, `stale`이면 `- 상태: 근거 슬라이드가 바뀜` 줄이 더 붙는다. 원본 SHA256은 후보의 `source_sha256`이고 자동 연결은 가져오기 노트의 값이다.
- `links`는 적용된 대상의 중복 없는 목록(이름순)이다. 그래프와 대상 노트의 역링크는 이 속성 링크에서 나온다. `track_b_status`는 `not_run`, `disabled`, `done`, `incomplete` 중 하나다. 파일 이름의 덱 이름은 가져오기 노트의 basename에서 `.import`를 뗀 것이다.

**테스트**: `test_track_a_explicit_link_unique_target_linked`, `test_track_a_ambiguous_or_missing_target_not_linked`, `test_track_a_doi_match_is_case_insensitive`, `test_track_a_short_title_not_matched`, `test_unlink_record_removes_auto_link_without_deleting_files`, `test_unlink_then_reapprove_yields_single_link`, `test_track_b_without_key_marks_disabled_and_calls_nothing`, `test_track_b_candidate_created_pending_by_llm_origin`, `test_track_b_rejected_candidate_not_recreated`, `test_track_b_refused_batch_raises_notification_and_marks_incomplete`, `test_candidate_file_contains_no_wikilink`, `test_sync_approved_candidate_appears_in_knowledge_note`, `test_sync_approved_then_rejected_removes_link_next_cycle`, `test_sync_changed_slide_invalidates_only_its_pending_candidates`, `test_sync_unchanged_inputs_writes_nothing_and_commits_nothing`, `test_sync_edited_knowledge_note_not_overwritten`, `test_forged_duplicate_decision_key_is_not_applied`, `test_bm25_finds_korean_term_with_particle`. Claude는 `04` 4장의 모의 전송 계층을 쓴다.

## 6. 볼트 점검기

### 6.1 계약

| 항목 | 내용 |
|---|---|
| 모듈 | `backend/workers/vault_auditor.py`의 `VaultAuditor.summary() -> AuditSummary`(쓰지 않는다. `05` 3.14의 KPI용), `run(*, origin) -> AuditRunResult`, `is_due() -> bool` |
| 트리거 | 주간 예정(6.4), Overview의 "주간 점검 즉시 실행" 버튼(`05` 3.14) |
| 입력 | 색인(`notes`, `props`, `links` 뷰와 `Indexer.unresolved_links()`), 활성 프로파일, `PendingStore`, 수집기 캐시 |
| 출력 | `{dashboards}/Weekly_Audit_YYYY-MM-DD.md`(날짜는 `today_local()`) |
| `WriteOrigin` | 예정 실행은 `agent`, 버튼은 `human_triggered`. `origin_detail`은 `worker:vault_auditor`, `action`은 `weekly audit <날짜>` |

점검은 읽기만 하고 보고서 하나만 쓴다. 노트를 고치거나 옮기지 않는다. 제외 경로는 `02` 9.5와 같다.

### 6.2 정의와 점검 항목

| 구역 | 정의 | 수준 |
|---|---|---|
| 분석 대기 | 활성 프로파일의 `analysis.entity` 노트 중 `state_field`가 `pending_value`인 것. selector를 맡는 플러그인이 없으면 `no_plugin`으로 따로 적는다 | info |
| 품질 확인 | 같은 엔티티에서 `quality_field`가 `check`인 것 | warning |
| 미검토 후보 | `decision: pending`이고 `invalidated`가 참이 아닌 후보. 무효화된 후보, `stale` 연결, `candidate_invalid`는 건수를 따로 적는다 | info |
| 계보 누락 | 활성 프로파일 타입의 노트에 `01` 5장의 표를 적용한 결과: `missing_parent`, `broken_parent`, `wrong_parent_type`, `bad_cardinality`, `required_field_missing`, `enum_violation`(warning)과 `inverse_mismatch`, `name_pattern_mismatch`(info) | 표대로 |
| 끊긴 링크 | `Indexer.unresolved_links()`가 돌려주는 링크 가운데 모호하지 않은 것(`02` 9.3). frontmatter 링크(`kind`가 `property`)는 하나씩 나열하고, 본문 링크와 임베드는 건수와 앞 20건만 적는다. 모호한 링크는 건수만 적는다 | property는 warning, 그 밖은 info |
| 빈 원본 경로 | 분석 대상 엔티티에서 `data_path_field`가 빈 값(`01` 3.1의 판정, `⟦?⟧` 포함)인 노트. 값이 있지만 `resolve_external_path()`가 거부하는 노트는 그 코드와 함께 "원본 경로 오류"로 적는다 | warning |
| 고아 노트 | 활성 프로파일의 엔티티 타입이고, 해석된 나가는 링크가 없고, 들어오는 링크도 없는 노트. 주간 점검 보고서에서 온 링크는 세지 않는다. 타입 없는 노트, 코어 타입, `.canvas`는 대상이 아니다 | info |
| 프로파일 점검 | 활성 프로파일의 `audit_checks`마다 구역 하나. 구역 제목은 그 `title`이고 행은 SQL의 `note`, `detail`이다 | 선언한 `severity` |
| 볼트 상태 | frontmatter 오류 노트, `type_mismatch` 값, `⟦?⟧` 값의 수. NFD 이름과 심링크의 수(`02` 1.1). 덮어쓰기가 막힌 생성 파일(`PendingStore`). `source_missing`·`slides_rendered: false`·형식이 깨진 가져오기 노트. `{attachments}/PPT_Imports`의 폴더 수와 총 바이트 | info |

- **장비 이슈**는 코어의 고정 검사가 아니다. 장비 엔티티가 있는 프로파일의 `audit_checks`가 돌려준 행이고, `evidence-lab`에서는 `instrument_issue`(`status: issue`인 `instrument` 노트)가 "프로파일 점검"에 제목 "장비 이슈"로 나온다. `device-lineage-eln`의 "활성 소자의 누락 기록"도 같은 방식이다(`cooldown_device_without_run`).
- `AuditSummary`의 필드는 보고서 frontmatter의 여덟 건수(`pending_analysis`부터 `profile_issues`까지, 6.3)와 같다. `lineage_warnings`는 계보 누락 가운데 warning인 것의 수, `broken_links`는 모호하지 않은 끊긴 링크 전체의 수, `data_path_issues`는 빈 경로와 경로 오류의 합, `profile_issues`는 프로파일 점검 행의 합이다.

### 6.3 보고서 형식

```markdown
---
type: weekly_audit
date: "2026-12-07"
profile: "evidence-lab"
pending_analysis: 3
quality_check: 1
pending_candidates: 7
lineage_warnings: 2
broken_links: 4
data_path_issues: 1
orphans: 5
profile_issues: 1
generated_by: "worker:vault_auditor"
body_sha256: "…(64자)"
---
# 주간 점검 2026-12-07

## 분석 대기 (3)

- [[Raman-261007-01]] · Raman · `raman/Raman-261007-01.csv`
```

- 보고서는 `backend/core_templates/weekly_audit.knap.md`를 렌더해 만든다. 점검기가 구역, 건수, 행을 계산해 변수로 넘기고 `check_rendered()`(2.1) 뒤 `write_generated()`로 쓴다.
- 구역은 6.2의 표 순서이고 제목에 건수를 적는다. 건수가 0인 구역도 제목과 "없음"을 적는다. 노트는 위키링크로, 경로와 값은 코드 스팬으로 적는다. 프로파일 점검의 구역 제목은 선언한 `title`이다(위 예라면 `## 장비 이슈 (1)`).
- 구역마다 50건까지 나열하고 나머지는 "외 N건"으로 적는다. 보고서의 문구는 한국어로 고정한다. (검토 필요)
- 본문에 실행 시각을 넣지 않는다. 같은 날 다시 실행해 결과가 같으면 파일이 바뀌지 않는다. 같은 날짜의 파일이 있으면 `write_generated()`로 덮어쓴다. 사람이 본문을 고쳤으면 덮어쓰지 않고 `generated_blocked` 알림을 올린다. 지난 보고서는 지우지 않는다.

### 6.4 실행 주기

- 60번째 틱(약 한 시간)마다, 그리고 기동 직후에 `is_due()`를 본다. 마지막 실행일은 볼트의 `type: weekly_audit` 노트의 `date` 중 가장 늦은 날이므로 컨테이너가 꺼져 있던 주는 다음 기동 때 보충된다. 보고서가 없거나 그 날이 오늘보다 7일 이상 전이면 실행한다. (검토 필요)
- 버튼은 날짜와 무관하게 실행한다. 실행이 끝나면 `audit_ready` 알림(info)을 올린다.

**테스트**: `test_broken_property_link_listed_and_body_links_counted`, `test_orphan_ignores_links_from_audit_reports`, `test_uncertain_marker_counts_as_empty_data_path`, `test_missing_parent_reported_for_required_link_only`, `test_profile_audit_check_rows_become_section`, `test_templates_folder_notes_are_not_audited`, `test_invalidated_candidates_excluded_from_pending_count`, `test_same_day_rerun_with_same_result_writes_nothing`, `test_edited_report_not_overwritten`, `test_schedule_runs_when_last_report_older_than_seven_days`, `test_schedule_reads_last_run_from_vault_not_state`. 날짜는 `backend/tests/conftest.py`의 `frozen_clock` 픽스처(`advance()`, `set()`)로 옮긴다.

## 7. 웹 클리퍼

### 7.1 계약

| 항목 | 내용 |
|---|---|
| 모듈 | `backend/workers/web_clipper.py`의 `WebClipper.preview(url) -> ClipPreview`(7.5), `save(clip_id, request) -> ClipSaveResult{path, name, sha256, filled_keys}`. 가져오기는 `backend/core/safe_fetch.py` |
| 트리거 | Web Clip 모달의 "미리보기"와 "저장"(`05` 3.5). 작업 큐를 거치지 않고 요청 안에서 실행한다 |
| 출력 | `{literature}/@<citekey>.import.md`(문헌) 또는 `{inbox}/<이름>.md`(참고 자료). `@<citekey>.md`는 만들지 않는다(D-15) |
| `WriteOrigin` | `human_triggered`, `origin_detail`은 `worker:web_clipper`, `action`은 `clip <도메인>` |

### 7.2 가져오기 가드

페이지는 Python이 가져오고 Node 브리지는 파싱만 한다. `safe_fetch.fetch_html(url) -> FetchedPage(final_url, content_type, body: bytes, redirects)`는 접속할 IP를 검증한 주소로 고정해야 하므로 표준 라이브러리(`socket`, `ssl`, `http.client`)로 구현한다. 실패는 `ClipError(code, message, status=None, detail=None)`다.

| 단계 | 실패 `code` | 규칙 |
|---|---|---|
| URL 검사 | `bad_input` | 2,048자 이하, 공백·제어 문자 없음, 스킴은 `http`·`https`, 호스트 있음, 사용자 정보(`user:pw@`) 없음 |
| 호스트 이름 | `blocked_address` | `localhost`, `*.localhost`, `*.local`, `*.internal`(`host.docker.internal` 포함)은 조회 전에 거부한다 |
| 주소 조회 | `blocked_address`, 조회 실패는 `fetch_failed` | `getaddrinfo()`가 돌려준 모든 주소가 공개 주소여야 한다. 하나라도 아래 대역이면 거부한다. IPv4-mapped IPv6는 IPv4로 풀어 본다 |
| 접속 | `fetch_failed` | 검증한 첫 주소로 소켓을 연다. TLS의 SNI와 인증서 검증, `Host` 헤더에는 원래 호스트 이름을 쓴다. 다시 조회하지 않는다(DNS rebinding 방지) |
| 리다이렉트 | `fetch_failed` | 자동으로 따라가지 않는다. `Location`을 현재 주소 기준으로 풀어 위 단계를 처음부터 다시 적용한다. 5회까지다 |
| 응답 | `http_error`(`status` 포함), `not_html` | 2xx만 받는다. `Content-Type`은 `text/html` 또는 `application/xhtml+xml`이어야 한다 |
| 한도 | `timeout`, `too_large` | 전체 20초(모든 홉과 본문 포함), 압축을 푼 본문 5 MiB. 읽는 도중에 넘으면 끊는다 (검토 필요) |

- 거부 대역: `0.0.0.0/8`, `10.0.0.0/8`, `100.64.0.0/10`, `127.0.0.0/8`, `169.254.0.0/16`, `172.16.0.0/12`, `192.0.0.0/24`, `192.0.2.0/24`, `192.168.0.0/16`, `198.18.0.0/15`, `198.51.100.0/24`, `203.0.113.0/24`, `224.0.0.0/4`, `240.0.0.0/4`, `::/128`, `::1/128`, `64:ff9b::/96`, `2001:db8::/32`, `fc00::/7`, `fe80::/10`, `ff00::/8`. 목록을 코드 상수로 둔다. `ipaddress.is_global`은 멀티캐스트와 NAT64 대역을 공개로 보기 때문에 쓰지 않는다.
- 보내는 헤더는 `User-Agent: Mozilla/5.0 (compatible; LabSecondBrain/1.0)`, `Accept: text/html,application/xhtml+xml`, `Accept-Language: ko,en;q=0.8`, `Accept-Encoding: gzip`뿐이다. 쿠키, 인증, `Referer`를 보내지 않고 프록시 환경 변수를 따르지 않는다. 사설 주소 허용 설정은 v1에 없다. 테스트만 생성자 인자 `allow_private=True`로 루프백 서버를 쓴다.

### 7.3 브리지 프로토콜

`node backend/node_tools/clip-bridge.mjs --base-url=<최종 URL> --content-type=<응답의 Content-Type> --max-bytes=5242880`. 표준 입력은 응답 본문 바이트이고 표준 출력은 JSON 객체 하나와 줄바꿈이다. 성공이면 `{"ok": true, url, title, author, published, description, site, domain, language, wordCount, contentMarkdown, metaTags: [{name, property, content}]}`, 실패면 `{"ok": false, "error": {code, message}}`다.

- 브리지는 `linkedom`의 `parseHTML()`로 문서를 만들고 `Defuddle(document, url, {separateMarkdown: true, useAsync: false, fetch: <항상 예외>})`를 부른다. 제3자 API로 나가는 요청이 없다. 문자 집합은 `--content-type`의 charset, `<meta charset>`, UTF-8 순서로 정한다. `console.log`는 표준 오류로 돌린다.
- 없는 메타데이터는 `null`이 아니라 빈 문자열이다. 정리된 HTML(`content`)과 `schemaOrgData`는 출력하지 않는다.
- 종료 코드는 0(성공), 2(`bad_input`), 7(`too_large`), 9(`no_content`: 단어가 0개이고 이미지·수식도 없음), 1(`internal`)이다. Python은 JSON을 먼저 읽고, JSON이 없으면 `internal`로 본다. `ClipError.code`는 가드의 `bad_input`, `blocked_address`, `fetch_failed`, `http_error`, `not_html`, `too_large`, `timeout`과 브리지의 `no_content`, `internal`, 그리고 `bridge_unavailable`(`Capabilities.clip_bridge`가 거짓)이다. 브리지의 `bad_input`은 `internal`로, 브리지의 시간 초과는 `timeout`으로 낸다. HTTP 상태는 `05` 3.5가 정한다.

### 7.4 정규화, arXiv와 PDF

`ClipResult`의 값은 모두 평면이다. `metaTags`는 여기서 쓰고 버린다.

| 필드 | 타입 | 출처(앞이 우선) |
|---|---|---|
| `source_url`, `requested_url` | str | 최종 주소, 입력 주소 |
| `title` | str | `title`을 `html.unescape()`하고 공백을 줄인 것. 비면 `Untitled` |
| `authors` | list[str] | `citation_author`(`성, 이름`을 `이름 성`으로), `dc.creator`, `author`를 쉼표로 나눈 것 |
| `published`, `year` | `YYYY-MM-DD` \| None, int \| None | `published`, `citation_publication_date`, `citation_date`, `citation_online_date`, `dc.date`, `prism.publicationdate`, `article:published_time`. 날짜 전체가 없으면 연도만 채운다 |
| `venue`, `site` | str | `citation_journal_title`(없으면 `site`), 브리지의 `site` |
| `doi` | str \| None | `citation_doi`, `prism.doi`, `dc.identifier`, `doi`에서 `10\.\d{4,9}/\S+` |
| `arxiv_id`, `pdf_url` | str \| None | `citation_arxiv_id`, `citation_pdf_url`(절대 주소로 바꾼다) |
| `description`, `language`, `word_count` | str, str, int | 브리지 값 |
| `markdown`, `math_count` | str, int | `contentMarkdown`과 그 안의 `$…$`·`$$…$$` 수 |
| `warnings` | list[str] | `no_authors`, `no_date`, `no_doi`, `short_content`(100단어 미만), `arxiv_abstract_only` |

- **arXiv**: `arxiv.org`의 `/abs/<id>`, `/pdf/<id>`(`.pdf` 포함), `/html/<id>`는 메타데이터를 `https://arxiv.org/abs/<id>`에서, 본문을 `https://arxiv.org/html/<id>`에서 가져온다. 초록 페이지에는 본문이, HTML 페이지에는 메타데이터가 없기 때문이다. HTML 판이 없으면(2xx가 아님) 초록 페이지의 본문을 쓰고 `arxiv_abstract_only`를 경고한다. 두 요청 모두 7.2를 거친다. (검토 필요)
- **PDF**: 응답이 `application/pdf`인 그 밖의 주소는 `not_html`과 `detail: "pdf"`로 거부한다. PDF 본문 추출은 v1에 없다. 화면은 논문의 초록 페이지 주소를 넣으라고 안내한다.

### 7.5 미리보기와 저장

1. `preview(url)`: 가져오고 파싱해 `ClipPreview{clip_id, expires_at, result: ClipResult, suggested_target, citekey, citekey_conflict, suggested_name, name_conflict}`를 돌려준다. 볼트에 쓰지 않는다. `suggested_target`은 `doi`나 `arxiv_id`가 있으면 `literature`, 아니면 `inbox`다. 화면이 보여 주는 저자 누락, 날짜 없음, 수식 수, 단어 수가 수식이나 짧은 목록이 조용히 빠진 것을 사람이 잡을 수 있는 유일한 지점이다. 결과는 메모리에 20건, 15분 동안 둔다. (검토 필요)
2. `save(clip_id, request)`: `request`는 `{target: "literature" | "inbox", overrides: {title, authors, year, venue, doi, citekey, name}}`이고 `overrides`의 키는 모두 선택이다. `clip_id`가 만료됐으면 `clip_expired`다. 다시 가져오지 않는다.
3. **citekey**는 `01` 8.3의 규칙으로 정한다. `{author}`는 `authors[0]`의 성(쉼표가 있으면 그 앞, 없으면 마지막 단어), `{year}`는 `year`, `{word}`는 `title`에서 나온다. 같은 키의 노트가 다른 자료인지는 DOI(소문자)로, 없으면 주소(스킴과 호스트를 소문자로, 조각과 끝의 `/` 제거)로 본다. 사람이 `overrides.citekey`를 주면 `pattern`만 검사한다(`name_pattern_mismatch`).
4. **문헌으로 저장**: `ProfileRegistry.literature()`의 `import_entity` 템플릿을 렌더한다. 필드는 `citekey`, `title`, `authors`, `year`, `venue`, `doi`, `url`(= `source_url`), `status: imported`이고 빈 필수 필드는 `fill_required()`가 채운다. 템플릿에는 예약 변수 `clip_markdown`, `clip_description`, `clip_published`, `clip_arxiv_id`, `clip_pdf_url`을 더 넘긴다(`01` 3.1, 일괄 가져오기에서는 빈 값이다). 본문은 템플릿의 `## 본문` 아래에 들어간다. `write_generated()`로 쓰므로 같은 자료를 다시 클립하면 본문이 그대로일 때만 덮어쓰고(`status`는 사람 소유 키라 유지된다, `02` 3.3의 `human_owned_keys`), 사람이 고쳤으면 `generated_file_edited`다. 승격은 사람만 한다.
5. **인박스로 저장**: `backend/core_templates/web_clip.knap.md`를 렌더해 `{inbox}/<safe_filename(제목)>.md`로 배타 생성한다. 이름이 겹치면 `name_conflict`이고 사람이 `overrides.name`으로 고친다.

```markdown
---
type: web_clip
title: "Josephson Junction Critical Current in Graphene"
url: "https://example.org/notes/jj-graphene"
authors:
  - "Minsu Kim"
published: "2024-03-15"
site: "Example Lab Notes"
clipped: "2026-12-06"
generated_by: "worker:web_clipper"
---
# Josephson Junction Critical Current in Graphene
```

- 제목 줄 아래에 추출한 Markdown이 온다. 인박스 클립은 기계 소유 클래스가 아니다(`02` 3.3의 `inbox_note`). `generated_by`는 템플릿이 적는 표시용 값이고 `body_sha256`은 없다. 만든 뒤에는 사람의 노트다. Q&A와 MCP는 이 값으로 웹에서 온 글임을 구분한다(`04` 3.2).
- 클립한 본문은 값으로만 템플릿에 넘긴다. 본문의 `{{ }}`는 다시 해석되지 않는다. 남은 HTML(`iframe`, `video`, 표)과 원격 이미지는 화면이 그릴 때 정화한다(D-24).

**테스트**: `test_fetch_file_scheme_rejected`, `test_fetch_loopback_and_private_literals_blocked`(`127.0.0.1`, `2130706433`, `[::1]`, `[::ffff:127.0.0.1]`, `169.254.169.254`), `test_fetch_redirect_to_private_address_blocked`, `test_fetch_connects_to_validated_address_only`, `test_fetch_pdf_returns_not_html`, `test_fetch_oversize_body_stopped_while_streaming`, `test_bridge_makes_no_network_request`(X 상태 주소의 HTML로도 요청 0건), `test_bridge_decodes_euc_kr`, `test_normalise_arxiv_meta_recovers_authors_and_date`, `test_arxiv_pdf_url_rewritten_to_abs_and_html`, `test_preview_writes_nothing`, `test_save_literature_creates_import_note_only`, `test_reclip_edited_import_note_not_overwritten`, `test_title_with_yaml_injection_stays_one_value`. 네트워크 없이 고정 HTML과 루프백 서버만 쓴다(`04` 4장의 소켓 차단).

## 8. 알림

### 8.1 저장과 인터페이스

알림은 상태 볼륨의 `app.sqlite`에 둔다(D-11). 볼트와 Git에는 들어가지 않는다. 표가 지워지면 열린 알림이 사라지지만, 원인이 볼트에 남아 있으므로 다음 틱에 워커가 다시 올린다.

```python
class NotificationService:                               # backend/core/notifications.py
    def notify(self, type: str, params: Mapping[str, JsonValue], fingerprint: str, *, path: str | None = None,
               action: NotificationAction | None = None) -> Notification | None: ...   # 수준은 8.2의 표가 type으로 정한다
    def list(self, *, state: str = "open", limit: int = 100, before: str | None = None) -> list[Notification]: ...
    def open_count(self) -> int: ...                                    # 05 3.1의 Status.open_notifications
    def confirm(self, notification_id: str, *, if_match: str | None = None) -> ConfirmResult: ...   # (executed: bool, job_id, reason)
    def dismiss(self, notification_id: str) -> None: ...
    def resolve(self, type: str, path: str | None) -> int: ...          # 원인이 사라졌을 때 올린 쪽이 부른다
    def subscribe(self, callback: Callable[[NotificationEvent], None]) -> Callable[[], None]: ...
```

- `notifications` 표의 열은 `id`(uuid4 hex), `type`, `severity`, `state`, `path`, `params_json`, `action_json`, `dedupe_key`, `count`, `created_at`, `updated_at`, `closed_at`(`now_local()`의 ISO 8601)이다. `state`는 `open`, `resolved`(원인이 사라졌거나 확인 후 실행이 성공함), `dismissed`(사람이 닫음)다.
- `params`는 문구에 넣을 값(코드, 건수, 이름)이다. 문구는 `06`의 메시지 객체가 `type`으로 고르고 백엔드는 문장을 만들지 않는다. `action_json`은 확인 후 실행할 동작 `{kind, args}`이고 서버가 알림을 만들 때 정한다. 클라이언트 입력으로 바꿀 수 없다.
- **중복 제거**: `dedupe_key`는 `type`, `path`, `fingerprint`를 줄바꿈으로 이은 문자열의 SHA-256이다. 같은 키의 행이 `open`이면 `count`만 올리고, `dismissed`면 아무것도 하지 않고, `resolved`면 새 행을 만든다. `fingerprint`는 노트 해시나 원본 서명 같은 원인의 지문이다. 60초 틱이 같은 확인 요청을 매분 쌓지 않고, 사람이 닫은 알림은 원인이 바뀔 때까지 다시 오지 않는다.
- 닫힌 지 30일이 지난 행은 기동할 때 지운다. (검토 필요)

### 8.2 종류와 동작

| `type` | 수준 | 올리는 곳과 조건 | 확인 후 실행(`action.kind`) |
|---|---|---|---|
| `analysis_needs_path` | warning | 분석기: 원본 경로가 빈 값 | `analyze`(다시 판정하고 경로가 있으면 실행) |
| `analysis_missing_conditions` | warning | 분석기: 필수 필드가 빈 값 | `analyze`, `waive: ["missing_conditions"]` |
| `analysis_overwrite` | warning | 분석기: 처리된 노트 또는 값이 있는 출력 필드 | `analyze`, `waive: ["overwrite"]` |
| `analysis_path_invalid` | warning | 분석기: 절대 경로, 루트 밖, 파일 없음(`params.code`) | 없음 |
| `analysis_failed` | error | 분석기: 플러그인 예외, 시간 초과, 규격 밖 결과 | `analyze`(다시 시도) |
| `plugin_untrusted` | warning | 분석기: 신뢰 확인 전이거나 무효가 된 플러그인(`01` 11장) | 없음(설정 화면에서 확인) |
| `ppt_failed` | error | 수집기: 손상, 암호, 한도 초과, 추출 예외(`params.code`) | `ppt_import`(그 파일을 다시 시도) |
| `ppt_render_failed` | warning | 수집기: 렌더링 실패 또는 시간 초과 | `ppt_import` |
| `ppt_watch_unavailable` | warning | 수집기: 감시 폴더를 읽을 수 없음 | 없음 |
| `track_b_incomplete` | warning | 지식 연결기: `refused`, `truncated`, `invalid`, `error`인 묶음(`04` 2.3) | `track_b`(그 덱을 다시 실행) |
| `generated_blocked` | warning | `VaultWriter`: 사람이 고친 생성 파일의 덮어쓰기가 막힘(`02` 4장). `params.pending_id`, 지문은 새 내용의 `new_sha256` | `adopt_pending`("새 것 채택") |
| `writes_suspended`, `snapshot_failed`, `batch_commit_failed` | error | `VaultWriter`와 `GitSnapshotManager`(`02` 6.2, 7.5). `params.reason`이 지문이다 | 없음 |
| `profile_invalid` | warning | `ProfileRegistry`: 오류가 있는 프로파일(`01` 1.2) | 없음 |
| `audit_ready` | info | 점검기: 보고서를 썼다 | 없음(보고서 열기) |

- **확인 후 실행**: `confirm(id)`는 저장된 `action_json`의 작업을 `human_triggered`, `priority` 0으로 큐에 넣는다. 작업이 성공하면 알림은 `resolved`가 된다. 면제할 수 없는 조건이 남아 있으면 넣지 않고 알림은 `open`으로 남으며 `ConfirmResult.reason`에 이유를 담는다. `action_json`이 없는 알림은 `no_action`, `open`이 아닌 알림은 `notification_closed`다.
- `generated_blocked`만 다르다. "새 것 채택"은 `WriteBatch.adopt_pending(pending_id, if_match=…)`(`human_edit`, `api:pending.adopt`)를 그 자리에서 실행하고, 화면이 차이를 보여 준 뒤 현재 파일의 해시를 `if_match`로 보낸다. 이 알림의 "닫기"는 `PendingStore.dismiss()`까지 부른다("내 것 유지").
- **닫기**: `dismiss(id)`는 상태만 `dismissed`로 바꾼다. 노트와 대기 내용은 그대로다.
- 확인 요청 세 가지(`analysis_needs_path`, `analysis_missing_conditions`, `analysis_overwrite`)가 D-18의 "자동 실행을 멈추고 확인을 받는" 경우의 전부다.

### 8.3 응답 형태와 WebSocket 전달

- `Notification`은 `{id, type, severity, state, path, params, actions, count, created_at, updated_at}`다. `actions`는 `action_json`이 있으면 `["confirm", "dismiss"]`, 없으면 `["dismiss"]`이고 `action_json`의 내용은 클라이언트에 보내지 않는다.
- `subscribe()`의 이벤트는 셋이고 `05` 4장이 그대로 내보낸다. `notification.created`는 새 `open` 행(`data`는 `Notification`), `notification.updated`는 `params` 변경과 `count` 증가(같은 행은 60초에 한 번까지, `data`는 `Notification`), `notification.closed`는 `resolved`나 `dismissed`(`data`는 `{id, state}`)다.
- WebSocket은 전달 보장이 없다. 화면은 연결할 때와 다시 연결할 때 `list()`로 열린 알림 전체를 받고, 이벤트는 그 뒤의 차이로만 쓴다.

**테스트**: `test_same_fingerprint_open_notification_not_duplicated`, `test_dismissed_notification_stays_silent_until_fingerprint_changes`, `test_confirm_runs_stored_action_as_human_triggered`, `test_confirm_ignores_client_supplied_action`, `test_confirm_unwaivable_condition_keeps_notification_open`, `test_adopt_pending_requires_if_match`, `test_resolve_closes_notification_when_cause_gone`, `test_subscriber_receives_created_and_closed_events`, `test_state_wipe_reraises_open_conditions_on_next_tick`.
