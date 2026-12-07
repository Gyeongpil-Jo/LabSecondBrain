# 03. 워커와 서비스

이 문서는 워커 4종(측정 분석, PPT 수집, 지식 연결, 볼트 점검), 웹 클리퍼, `KnapRunner`, 알림, 그리고 코어가 만드는 노트의 형식(PPT 가져오기 노트, 연결 후보, PPT 지식 노트, 주간 점검 보고서, 인박스 웹 클립)을 소유한다.
프로파일 선언과 플러그인 계약은 `01-profiles.md`, 쓰기 정책·해시·Git·색인은 `02-vault-core.md`, Claude 호출과 후보 검증은 `04-claude-mcp.md`, HTTP·WebSocket 경로와 오류의 HTTP 상태는 `05-api.md`가 소유하고 여기서는 가리키기만 한다.

## 1. 워커 수명주기

### 1.1 구성과 기동

워커는 별도 프로세스가 아니다. `backend/workers/supervisor.py`의 `WorkerSupervisor`가 FastAPI lifespan 안에서 asyncio 태스크와 작업 스레드 하나로 모든 워커를 돌린다. 서비스는 `backend/main.py`의 설치 순서(알림, `WorkerSupervisor`, 측정 분석기, PPT 수집기, 지식 연결기, 볼트 점검기, 웹 클리퍼, Q&A 도우미, MCP 세션 관리자)대로 등록되고, 수명주기 서비스는 색인이 준비된 뒤 이 순서로 시작해 역순으로 멈춘다. 그래서 MCP 세션 관리자는 워커보다 늦게 시작하고 먼저 멈춘다(`04` 5.3).

```python
class WorkerSupervisor:
    async def start(self) -> None: ...
    async def stop(self, grace_s: float = 20.0) -> None: ...
    def register(self, worker: Worker) -> None: ...      # Worker: name, kinds, enabled(), on_tick(tick), run(job, context)
    def submit(self, job: Job) -> JobHandle: ...        # Job(kind, key, origin: WriteOrigin, priority: 0 | 1, payload)
    def request_tick(self) -> None: ...
    def on_profile_changed(self, profile_id: str | None = None) -> None: ...
    def status(self) -> list[WorkerStatus]: ...         # {name, state: idle | running | paused | disabled, last_run_at, last_error}
```

- `submit()`은 그 `kind`를 맡는 워커가 없으면 `ValueError`, 종료가 시작된 뒤면 `SupervisorClosedError`를 낸다. `WorkerStatus.last_error`는 마지막으로 실패한 작업의 오류 `code`다.
- 워커는 `BaseWorker`를 상속해 `run(job, context)`에서 `JobContext(job_id, submit, stopping)`를 받는다. 후속 작업은 `context.submit`으로 넣고, 긴 작업은 `context.should_stop()`으로 종료 요청을 본다. 틱은 `Tick(number, at)`이고 번호 0이 첫 틱, 60의 배수가 주간 점검을 보는 틱이다(`checks_audit`).

| 구성 요소 | 형태 | 하는 일 |
|---|---|---|
| `tick` | asyncio 태스크, 60초 주기 | 순서대로 작업을 큐에 넣는다: ① 지식 연결 동기화(5.5) ② 분석 대기 스캔(3.2, 활성 프로파일에 `analysis` 블록이 있을 때) ③ PPT 폴더 대조(4.1) ④ 60번째 틱마다 주간 점검 예정 확인(6.4). 기동 직후 첫 틱은 네 가지를 모두 한다 |
| `job_runner` | asyncio 태스크 + 단일 작업 스레드 | 큐의 작업을 한 번에 하나씩 실행한다. `priority` 0(사람이 기다리는 작업)이 1(주기 작업)보다 먼저다. 같은 `(kind, key)`가 이미 큐에 있으면 넣지 않고 그 작업의 핸들을 돌려준다. 다만 `priority` 0 작업은 큐에 있는 같은 `(kind, key)`의 `priority` 1 작업을 빼고 그 자리를 대신한다 |
| `ppt_gate` | watchdog 옵저버 + 안정화 스레드 | `/data/ppt_watch`의 변경 힌트를 받아 0.5초마다 관문을 보고 안정된 파일만 작업으로 만든다(4.1) |
| 색인 구독 | `Indexer.subscribe()` 콜백 | `origin`이 `None`(앱 밖의 변경)이거나 `human_edit`(편집기 저장)인 변경만 본다(`02` 9.5). PPT 폴더(`{ppt_review}`, `{ppt_imports}`, `{ppt_knowledge}`)의 노트면 ①(전체 덱, `agent`), 분석 대상 노트면 ②(`agent`)를 `priority` 0으로 넣는다. 워커 자신의 `agent` 쓰기로는 넣지 않는다. 승인·거절·연결 해제(`05` 3.6)도 `human_edit` 저장이므로, 그 경로가 넣는 덱 하나의 동기화와 함께 전체 덱의 동기화가 하나 더 들어간다. 두 번째 작업은 지문과 무변경 판정(5.5)으로 거의 바로 끝나고, 같은 전체 덱 작업은 큐에서 하나로 합쳐진다 |

- 워커가 도는 조건은 `VaultStatus.vault == "initialized"`, 색인 상태 `ready`(`index_ready` 이벤트 포함), 활성 프로파일 있음이다. 하나라도 아니면 모든 워커가 `paused`이고 1초마다 다시 본다. `paused` 동안 돌아온 틱은 워커가 다시 돌 수 있게 되자마자 실행한다. `enabled()`가 거짓인 워커는 `disabled`이고, 그 워커의 작업은 `failed`(`worker_disabled`)로 끝난다.
- 작업을 직렬로 두는 이유는 사람이 아닌 배치가 어차피 배치 뮤텍스로 하나씩만 열리고(`02` 6.2), `soffice`와 분석 플러그인이 동시에 돌면 메모리와 시간 제한을 예측할 수 없기 때문이다. Claude 호출처럼 볼트를 쓰지 않는 단계도 같은 스레드에서 차례로 한다.
- 워커가 읽을 노트는 폴더가 아니라 색인의 `type`으로 찾고, 새 파일은 역할 폴더에 쓴다. 역할 폴더는 활성 프로파일의 값을 먼저 쓴다. 활성 프로파일이 없거나 그 역할을 선언하지 않았을 때의 규칙은 워커마다 다르다. 지식 연결기(`ppt_review`, `ppt_knowledge`, `knowledge_store.role_folder()`, 5.1)와 웹 클리퍼(`inbox`, `_inbox_folder()`, 7.5)는 그 역할을 선언한 설치된 프로파일의 값 가운데 `ProfileRegistry.role_paths()`(`01` 1.2)의 첫 값, 곧 내장 프로파일을 사용자 프로파일보다 먼저 본 첫 값을 쓴다. 그런 프로파일이 하나도 없을 때만 실패한다(지식 연결기는 `role_folder_missing`, 웹 클리퍼는 `param_invalid`). PPT 수집기(4.2의 7)와 볼트 점검기(6.1)는 활성 프로파일의 값만 쓰고, 값이 없으면 작업이 `role_folder_missing`으로 `failed`다. 공통 역할 11개는 모든 프로파일이 선언하므로(`01` 2.2) 활성 프로파일이 있으면 언제나 그 값이고, 대체는 승인 화면처럼 활성 프로파일 없이도 불리는 경로에서만 쓰인다. 역할 폴더 값이 다른 프로파일로 바꿔도 예전 위치의 가져오기 노트와 후보가 계속 처리된다(`01` 12장).

`Job`의 `kind`와 `key`는 아래 값이고 `05` 1.6의 작업 응답에 그대로 나간다. 작업 기록에는 사람이 기다리는 작업(`priority` 0)만 남기고 주기 작업은 남기지 않는다. 색인 구독이 넣는 작업도 `priority` 0이므로 기록된다. 기록은 `JobService`가 메모리에 최근 200건만 두고 재시작하면 사라진다. `payload`는 작업의 추가 인자이고, 알림의 확인이 저장된 `args`를 그대로 넣는다(8.2).

| `kind` | `key` | 넣는 곳 | `result` |
|---|---|---|---|
| `analyze` | 노트 경로 | 분석 스캔, `05` 3.7의 두 경로, 알림의 확인 | `{outcome, error_code, quality, batch_id}`(3.3) |
| `ppt_import` | `source_path` | 안정화 관문, 폴더 대조, 알림의 확인 | `{outcome: "imported" \| "unchanged" \| "failed", path, slides_rendered, error_code}` |
| `ppt_rescan` | 빈 문자열 | 틱(폴더 대조, `agent`), "PPT 폴더 재스캔" 버튼 | `{scanned, queued}`. `queued`는 안정화 관문에 넘긴 덱의 수이고, 관문을 통과한 파일마다 `ppt_import`가 들어간다 |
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
| `batch_ids` | list[str] | 이 작업이 연 쓰기 배치의 id(`02` 6.1). 쓰지 않았으면 빈 목록이고 `track_b`만 셋까지다(1.2) |
| `result` | 객체 \| None | 위 표의 `result`. 끝나기 전과 결과를 만들지 못하고 끝났을 때는 `None`이다 |
| `error` | `{code, message}` \| None | `failed`와 `suspended`의 이유. `result`의 `outcome`이 `failed`면 작업도 `failed`이고 `code`는 그 `error_code`(없으면 `job_failed`)다. `writes_suspended`와 `SnapshotFailedError`는 `suspended`(`writes_suspended`, `snapshot_failed`), 그 밖의 `GuardrailViolationError`와 `JobFailedError`는 `failed`와 그 코드, 예상하지 못한 예외는 `failed`(`internal`)다 |
| `deduplicated` | bool | 같은 `(kind, key)`가 이미 큐에 있어 그 작업의 핸들을 돌려줬으면 참이다 |

### 1.2 Git 큐와의 관계

- 워커는 `git`을 부르지 않고 볼트 파일을 직접 열어 쓰지 않는다. 쓰기는 `VaultWriter.batch(origin, origin_detail, action)` 하나로만 한다(D-03).
- 작업 하나는 계산 단계(렌더링, 플러그인, `soffice`, Claude)를 모두 끝낸 뒤 배치를 한 번 연다(`02` 6.2). 작업 하나가 만드는 커밋은 많아야 `[agent-snapshot]` 하나와 `[agent]` 하나다(D-10). 다만 배치가 사람이 바꾼 경로를 쓰면 그 경로마다 `[agent-snapshot]`이 더 생길 수 있다(`02` 6.2). `origin_detail`이 달라야 하는 `track_b`(5.4)만 배치를 셋까지 연다. Git이 제외하는 첨부(슬라이드 PNG, 분석 플롯)는 `[agent]` 커밋에 들어가지 않고 롤백도 되돌리지 않는다. 그런 첨부만 쓴 배치(4.6의 막힌 덮어쓰기)는 커밋 없이 정상으로 끝나고, 스냅샷 목록에 없어 롤백 대상이 아니다(`02` 7.3, 7.4).
- 결과가 디스크와 같으면 `VaultWriter`가 쓰지 않으므로(`02` 4장) 60초 틱은 바뀐 것이 없을 때 커밋을 만들지 않는다. 그래서 생성 노트의 내용은 입력만의 함수여야 하고, 현재 시각을 넣지 않는다.
- 배치가 `writes_suspended`나 `SnapshotFailedError`로 거부되면 작업은 `suspended`로 끝나고 큐에 남은 `priority` 1 작업을 버린다. 그 뒤 `VaultStatus`가 정상으로 돌아올 때까지 `priority` 1 작업은 큐에 넣지 않고, `submit()`은 이미 `suspended`인 핸들을 돌려준다. 틱마다 볼트, Git, 감사 로그, 정책이 모두 정상인지 보고, 정상으로 돌아온 틱에서 이 제한을 풀고 `WorkerSupervisor(on_writes_recovered=…)`를 부른다. 앱은 여기에 `VaultWriter.resolve_suspension_if_recovered()`를 이어 `writes_suspended` 알림을 닫는다(배치 뮤텍스를 잡지 않는다). 알림은 `VaultWriter`가 올리고 닫는다(8.2).
- 비용이 드는 계산 전에 `VaultWriter.is_held(path)`를 본다. 보류가 걸려 있으면 `agent` 작업은 건너뛰고 `human_triggered` 작업은 진행한다(`02` 7.4). `WriteConflictError`는 다시 읽어 3회까지 재시도한다(`02` 6.4).
- 생성 노트를 통째로 다시 쓸 때는 `write_generated()`를 쓰고, 사람이 고쳤는지는 `VaultWriter`가 잠금 안에서 본문 해시로 판정한다(`02` 4장). 그 밖에 읽은 내용을 바탕으로 파일 전체를 다시 쓰는 쓰기에는 읽을 때의 해시를 `if_match`로 넘긴다(`02` 6.4). 줄 단위 패치는 잠금 안에서 다시 읽으므로 넘기지 않는다.

### 1.3 종료와 프로파일 전환

- **종료**: 새 작업을 받지 않고 틱과 옵저버를 멈춘다. 실행 중인 작업은 `grace_s`(`STOP_GRACE_S`, 20초)까지 기다린다. 열린 배치는 커밋까지 끝낸다. 시간이 지나면 그 작업 스레드가 `run_tool()`로 띄운 프로세스 그룹을 종료하고(`end_tool_process_groups(thread_id=…)`, SIGTERM 뒤 2초에 SIGKILL, 1.4) 작업을 버린다. 버린 작업이 배치 뮤텍스를 쥔 채 남아 있을 수 있으므로, 종료 때의 마지막 `[human]` 커밋은 뮤텍스를 `FINAL_HUMAN_COMMIT_WAIT_S`(3초)까지만 기다린다. 그 안에 풀리지 않으면 경고 한 줄을 남기고 커밋하지 않는다. 사람의 편집은 작업 트리에 남고, 다음 기동이 `[human]` 유휴 타이머를 바로 걸어(`arm_human_commit_timer()`) 커밋한다(그 전에 첫 `[agent-snapshot]`이 담을 수도 있다). 종료 예산은 유예 20초, 프로세스 그룹 종료 2초, 커밋 대기 3초와 커밋 자체이고, compose의 `stop_grace_period: 30s`(`07` 4.2) 안에 든다. 강제로 끝난 `git`은 `.git/index.lock`을 남길 수 있다. 큐에 남은 작업은 저장하지 않는다. 처리 상태가 볼트 파일에 있으므로(D-02) 다음 기동의 첫 틱이 같은 일을 다시 찾는다.
- **활성 프로파일 전환**: `AppContext.apply_profile_change()`(프로파일 다시 읽기, 활성 전환, 복제, 팩 파일 저장 때 불린다, `01` 12장)의 끝에서 감독자의 `on_profile_changed(활성 프로파일 id)`가 불린다. 실행 중인 작업은 시작할 때 받은 프로파일 스냅샷으로 끝낸다(`01` 1.2). 큐의 `priority` 1 작업은 버리고, 틱 번호를 0부터 다시 세며 틱을 바로 요청한다. 틱은 워커가 돌 수 있을 때 실행되므로 색인 재구축이 끝난 뒤(`index: ready`) 첫 틱이 다시 돈다. 감독자는 `on_profile_changed(profile_id)` 메서드가 있는 등록된 워커마다 그것을 부른다. 하나가 예외를 내도 로그만 남기고 나머지를 부른다. 지금 이 메서드가 있는 워커는 측정 분석기뿐이고 실패 기억을 지운다(3.2). 새 활성 프로파일에 `analysis` 블록이 없거나 활성 프로파일이 없으면, 분석기가 올린 열린 알림(노트 알림 네 가지, `analysis_failed`, `plugin_untrusted`)도 모두 닫는다. 정리할 스캔이 없기 때문이다. `analysis` 블록이 있으면 다음 스캔이 전처럼 정리한다. 볼트 파일은 전환 때문에 바뀌지 않는다. 이미 만든 가져오기 노트, 후보, 지식 노트는 그대로 동기화되고, 분석 스캔과 점검 대상, 새 PPT의 대상 배정만 새 프로파일을 따른다.

### 1.4 자식 프로세스 공통 규칙

모든 외부 도구는 `backend/core/proc.py`의 `run_tool(argv, *, stdin: bytes | None = None, timeout_s: float, cwd: Path | None = None, extra_env: Mapping[str, str] | None = None) -> ToolResult(returncode, stdout, stderr, duration_s)`로만 띄운다. `stdout`과 `stderr`는 bytes다. 0이 아닌 종료 코드는 예외가 아니라 결과이고 호출자가 `returncode`를 본다. `git`만 `02` 7.1의 자체 규칙을 쓴다.

- 인자 배열로만 실행하고 셸을 쓰지 않는다. `start_new_session=True`로 띄우고, 시간이 지나면 프로세스 그룹에 SIGTERM, 2초 뒤 SIGKILL을 보낸 뒤 `ToolTimeoutError`(그때까지의 `stdout`, `stderr` 포함)를 낸다. 실행 파일이 없거나 실행할 수 없으면 `ToolUnavailableError`다. 예외는 이 둘뿐이고 둘 다 `ToolError`의 하위 클래스다. 실행 중인 프로세스 그룹은 띄운 스레드별로 기록해 두고, `end_tool_process_groups(*, thread_id=None, grace_s=2.0)`가 같은 SIGTERM, SIGKILL 순서로 끝낸다(1.3).
- 환경은 허용 목록으로 새로 만든다: `PATH`, `HOME`(`<STATE_PATH>/home`), `XDG_CACHE_HOME`(그 아래 `.cache`), `MPLCONFIGDIR`(그 아래 `.matplotlib`), `LANG`·`LC_ALL`(`C.UTF-8`), `TZ`, `NO_COLOR=1`, 그리고 `extra_env`. API 키를 포함한 다른 변수는 넘기지 않는다(`04` 6장). 앱은 기동할 때 `configure_tool_home(state_path)`를 한 번 불러 `HOME`의 위치를 정하고, 세 폴더는 없으면 실행 직전에 만든다. 테스트는 autouse 픽스처가 임시 폴더로 정한다(`backend/tests/conftest.py`).
- 사용자 문자열(파일 이름, 제목, CSV 값)은 argv에 넣지 않고 표준 입력의 JSON이나 서버가 정한 ASCII 이름의 임시 파일로 넘긴다. 유일한 예외는 검증을 마친 URL이고 `--base-url=<url>`처럼 `=` 형식으로 넘긴다.

| 도구 | 실행 파일 | 임시 폴더(`<STATE_PATH>` 아래) | 시간 제한 |
|---|---|---|---|
| knap | `backend/node_tools/node_modules/.bin/knap` | `tmp/batch/<job_id>/` | 10초, `batch`는 60초 (검토 필요) |
| clip-bridge | `node backend/node_tools/clip-bridge.mjs` | 없음 | 20초 (검토 필요) |
| LibreOffice | `soffice`(없으면 `libreoffice`, 로컬 macOS는 `/Applications/LibreOffice.app/Contents/MacOS/soffice`) | `tmp/ppt/<job_id>/`, 프로파일은 `libreoffice/profile/` | 120초 + 슬라이드당 2초 (검토 필요) |
| pdftoppm | `pdftoppm` | `tmp/ppt/<job_id>/` | 60초 (검토 필요) |
| 분석 플러그인 | `sys.executable -B -m backend.plugin_runner <job_dir>` | `tmp/analysis/<job_id>/` | `analysis_plugins[].timeout_s` |

기동할 때 한 번 `ToolCapabilities{knap: bool, clip_bridge: bool, ppt_render: bool, reasons: dict[str, str]}`(`backend/app_context.py`)를 만든다. `knap`은 `--version`이 `0.6.0`일 때(프런트엔드의 `knap/codemirror`도 같은 버전으로 고정한다, `06` 1.1), `clip_bridge`는 `node`, `backend/node_tools/node_modules/defuddle`, `backend/node_tools/clip-bridge.mjs`가 모두 있을 때, `ppt_render`는 `soffice`와 `pdftoppm`이 있고 `soffice --version`이 10초 안에 0으로 끝날 때 참이다. 거짓인 항목은 `reasons`에 이유 코드(`not_installed`, `version_mismatch`, `failed`, `timeout`)를 적고 `05` 3.1이 `Capabilities.tools`로 그대로 싣는다. `backend.main`은 `build_context()` 직후 `ToolCapabilities.log_line()`을 INFO로 한 번 남긴다. 형식은 `capabilities knap=<true|false> clip_bridge=<true|false> ppt_render=<true|false>`이고, 거짓인 항목의 이유를 knap, clip_bridge, ppt_render 순서로 괄호 안에 붙인다(예: `capabilities knap=true clip_bridge=true ppt_render=false (ppt_render: not_installed)`). 로그 줄의 앞에는 로거 이름 `backend.main`이 붙는다(`07` 4.4).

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
def core_template_path(note_type: str) -> Path: ...   # 코어 예약 타입 다섯만. 그 밖은 ValueError
```

- 버전은 러너마다 첫 호출 때 한 번 `--version`으로 확인하고 기억한다. `0.6.0`이 아니면 그 호출이 `KnapUnavailableError`다.

| 메서드 | `knap` 뒤의 argv | 표준 입력 | 결과 |
|---|---|---|---|
| `version` | `--version` | 없음 | 표준 출력의 버전 문자열 |
| `validate` | `validate <템플릿 절대 경로>` | 없음 | 표준 오류의 진단 목록 |
| `validate_text` | `validate -` | 템플릿 본문 | 같음 |
| `render` | `render <템플릿 절대 경로> --data -` | JSON 객체 | 종료 코드 0이면 표준 출력 전체가 노트 텍스트다 |
| `batch` | `batch <템플릿 절대 경로> --data - --format json --output-dir <staging_dir>` | JSON 배열(1개 이상) | 종료 코드 0이면 `staging_dir`의 `1.md`…`N.md`가 레코드 순서의 결과다 |

- 쓰지 않는 옵션: `-o`, `--overwrite`, `--filename`, `--set`, `--data-json`, `--template`, `--dry-run`. 파일 이름은 Python이 만들고 스테이징 파일은 knap의 기본 이름(`<레코드 번호>.md`)을 쓴다. `--dry-run` 대신 스테이징 폴더에 실제로 렌더한다. 같은 검증을 하면서 결과물을 다시 파싱할 수 있기 때문이다.
- 표준 입력은 `json.dumps(v, ensure_ascii=False, allow_nan=False)`의 UTF-8이고, 출력은 엄격한 UTF-8로 디코딩한다. 빈 배열로는 `batch`를 부르지 않는다(knap이 오류를 낸다).
- 템플릿 경로는 서버가 정한다. 엔티티면 `<프로파일 폴더>/templates/<entity.template>`, 코어 타입이면 `core_template_path(type)`이 주는 `backend/core_templates/<type>.knap.md`다(`ppt_import`, `ppt_link_candidate`, `ppt_knowledge`, `web_clip`, `weekly_audit` 다섯 개). 요청 문자열로 경로를 만들지 않고 볼트의 `{templates}` 폴더를 읽지 않는다.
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
| `KnapOutputError` | `check_rendered()` 실패 | `render_output_invalid`(`reason`과 `key` 포함) |

경고(종료 코드 0과 `warning` 줄)는 예외가 아니고 결과의 `warnings`로 돌려줘 화면에 보인다. 오류 줄의 코드가 여러 종류면 템플릿, 한도, 데이터 순서로 앞의 예외를 내고, 셋에 들지 않으면 `KnapUsageError`다. 코드의 HTTP 상태는 `05` 1.2가 정한다.

`check_rendered()`는 렌더 결과를 쓰기 전에 `note_file.parse_note()`로 다시 읽어(`02` 2.1, 2.2) 다음을 확인한다(D-14). 실패한 검사는 `KnapOutputError.reason`(`no_frontmatter`, frontmatter 오류 코드, `nested_value`, `wrong_type`, `unexpected_key`, `value_mismatch`)과 `key`로 알린다: frontmatter가 있고 오류 상태가 아니다. 중첩 값이 없다. `type`이 `note_type`이다. 키가 `allowed_keys`와 `type`, `tags`, `aliases`, `cssclasses` 안에 있다. `expected`의 키마다 읽은 값이 넘긴 값과 같다. 마지막 검사가 템플릿의 인용 누락과 값 속 줄바꿈으로 `decision` 같은 키를 덧붙이는 위조를 막는다.

코어 예약 타입 다섯(`01` 2.3)은 프로파일 엔티티가 아니므로 만드는 워커가 `check_rendered()` 뒤에 `fill_required()`(`02` 10.2)를 자기 필수 키로 직접 부른다. 필수 키가 빌 수 있는 것은 `ppt_import`의 `project`, `target`뿐이고(4.4), 나머지 넷은 워커가 모든 키를 계산해 넣는다.

### 2.2 단일 노트 흐름

Quick-Capture와 `quick_actions`의 `create`가 쓴다(`05` 3.4의 `preview`와 `render`). `WriteOrigin`은 `human_edit`, `origin_detail`은 `api:templates.render`다. 폼, 단계의 순서, 이름 규칙은 `01` 3.2와 4장이 소유하고 여기서는 knap과 `VaultWriter`가 맞물리는 지점만 정한다.

1. 제출 값을 선언 타입으로 바꾸고 `default`와 `default_query`를 적용한다. 서버가 채운 키는 응답의 `auto_filled`에 담는다. 선언에 없는 키와 `owner`가 `plugin`·`system`인 키는 422로 거부한다. `link` 값은 대괄호 없는 이름이고 노트로 해석되어야 한다.
2. 변수 사전은 엔티티의 모든 `human`·`system` 필드(빈 값은 `01` 3.1의 표대로)와 `note_name`, `seq`, `today`, `now`다.
3. 이름에 `{seq}`가 없으면 이름을 확정해 4를 한 번 실행하고 `WriteBatch.create()`를 부른다. 있으면 `create_with_sequence(scope, render)`의 `render(seq)` 안에서 4를 실행한다(`02` 10.3).
4. `KnapRunner.render()`, `check_rendered()`(`expected`는 2의 필드 값, `allowed_keys`는 엔티티의 필드 키), `fill_required()`(`02` 10.2)를 이 순서로 부른다. 필수 표기는 렌더한 텍스트에 한다. 대상은 `required_fields`와 조건이 참인 `required_when` 필드이고, `link`와 `link_list`도 `[[ ]]`로 감싸지 않은 따옴표 문자열 `"⟦?⟧"`로 채운다. 엔티티의 폴더가 어느 경로 클래스든(`{literature}`, `{projects}` 포함) 같다.
5. 배타 생성한다. 필수 필드가 비어 있어도 거부하지 않고 `⟦?⟧`로 저장하며 채운 키를 `filled_keys`로 알린다. 파일 이름 토큰의 필드가 빈 경우만 422 `name_token_missing`이다(`01` 4장). 응답은 `{path, sha256, filled_keys, auto_filled, warnings}`이고 이름이 겹치면 409 `name_conflict`다. 미리보기(`preview`)는 4까지만 하고 쓰지 않는다.

`quick_actions`의 `patch`(예: `01` 2.6의 `set_system_status`)는 knap을 거치지 않는다. 폼 값을 타입 변환한 뒤 `WriteBatch.patch_frontmatter(path, changes, if_match=…)`를 `human_edit`으로 부르고, 선언한 `fields`의 줄만 바뀐다. 이 경로에서는 `fill_required()`가 불리지 않으므로 호출자가 필수 표기를 한다. 패치를 적용한 뒤의 값으로 `ProfileRegistry.required_keys(type, values)`(`01` 1.2)를 구하고, 그 가운데 폼의 `fields`에 있으면서 빈 값인 키는 `changes`에 `"⟦?⟧"`(목록은 한 항목)로 넣어 응답의 `filled_keys`에 담는다(`01` 3.2의 3). 예를 들어 `status: retired`를 고르고 `required_when`이 걸린 `retired_reason`을 비우면 `retired_reason: "⟦?⟧"`가 함께 쓰인다. `preview`는 같은 계산을 하되 쓰지 않는다.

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

1. **업로드 검사**: 대상 엔티티의 경로 클래스가 `human_triggered`의 생성을 허용해야 한다(`02` 3.2). 엔티티 폴더로 만든 시험 경로를 `VaultWriter`의 정책에 물어 본다. `literature`, `project`처럼 사람 전용 클래스이거나 활성 프로파일에 없는 엔티티면 `entity_not_importable`이다. CSV와 JSON은 `entity`가 있어야 한다(없으면 `param_invalid`). `bibtex`와 `csl_json`은 `entity`를 받지 않고 `literature.import_entity`로 만들며, 다른 `entity`를 주면 `param_invalid`다. 한도는 5 MiB, 2,000행, 1,000열(`MAX_COLUMNS`)이고 넘으면 `size_limit`(`details`는 `{limit_bytes, bytes}`, `{limit_rows, rows}`, `{limit_columns, columns}` 가운데 하나)다. CSV는 헤더의 열 수를 행을 읽기 전에 보고, JSON은 객체를 하나씩 읽으며 키의 합집합 크기를 본다. 행 수는 2,000행을 넘은 뒤로도 세기만 하고 저장하지 않는다. 선택한 형식으로 읽을 수 없는 파일(디코딩 실패, 형식 오류, 너무 깊이 중첩된 JSON)은 `validation_error`이고 BibTeX 오류는 `details.line`을 싣는다. (검토 필요)
2. **파싱**: CSV는 Python `csv`로 읽는다(UTF-8, BOM 허용, 쉼표 구분, 첫 행이 헤더). 행을 헤더 길이로 채우지 않고, 행 끝을 지난 칸은 빈 값으로 읽는다. JSON은 객체의 배열이다. CSL-JSON은 `id`, `title`, `author[].family`·`given`(또는 `literal`), `issued.date-parts`(없으면 `issued.raw`·`literal`), `container-title`, `DOI`, `URL`을 읽는다. BibTeX는 `backend/core/bibtex.py`의 자체 파서로 읽는다. 중괄호 중첩과 따옴표 값을 처리하고 `@string`, `@comment`, `@preamble`은 건너뛴다. 묶음용 중괄호는 벗기고 명령의 인자 중괄호는 남긴다(`{\emph{Graphene}}` → `\emph{Graphene}`). LaTeX 명령을 해석하거나 악센트를 바꾸지 않고 `@string` 매크로도 펼치지 않는다. (검토 필요)
3. **헤더 매핑**(CSV, JSON): `column_map`(`{원본 열: 필드 키 | null}`)이 있으면 그것을 쓴다. 없으면 헤더가 필드의 `key`와 같거나 NFC와 casefold를 적용한 `label`(한국어, 영어)과 같은 열을 대응시킨다. `name`은 `filename_template`이 없는 엔티티의 노트 이름 열이다. 대응되지 않는 열은 `ignored_columns`에 담는다. 두 열이 한 필드에 대응되면 `duplicate_column`으로 전체를 거부한다. `owner`가 `plugin`·`system`인 필드의 열은 무시한다. 수치 출력 필드는 플러그인만 쓴다(D-05). 문헌 가져오기의 `system` 필드는 BibTeX·CSL 변환 코드가 채우고 citekey는 `01` 8.3의 규칙으로 정한다.
4. **타입 변환**(행마다, 실패는 그 행의 오류): `number`는 `int()`·`float()`가 되고 유한해야 한다(`bad_number`). `date`는 `YYYY-MM-DD`만(`bad_date`), `datetime`은 `02` 2.2의 형식만 받는다(`bad_datetime`). `bool`은 `true`, `false`, `1`, `0`이다(`bad_bool`). `enum`은 허용 값과 정확히 같아야 한다(`enum_violation`). `link`는 `[[ ]]`를 벗긴 이름이 `link_to` 타입의 노트로 해석되어야 한다(`unknown_link_target`). `link_list`와 `list`는 `;`로 나눈다. `path`는 파일이 없는 것만 경고(`raw_not_found: <필드 키>`)이고 `02` 1.2의 나머지 오류는 행 오류(`bad_path`)다. 그 밖의 변환 실패는 `param_invalid`다. 빈 셀에는 `default`와 `default_query`를 적용한다.
5. **이름과 충돌**: `01` 4장으로 이름을 만든다. `{seq}`는 범위마다 `VaultWriter.peek_sequence(scope)`(`02` 10.3)가 준 번호부터 행 순서대로 예측한다. 토큰이 비면 `name_token_missing`, 규칙에 어긋나면 `invalid_name`·`name_pattern_mismatch`다. 볼트의 노트(`Indexer.find_by_name()`, `02` 9.6)나 같은 업로드의 다른 행과 겹치면 그 행은 `conflict`(`name_conflict`, `duplicate_in_upload`)다. 문헌 가져오기에서 citekey가 겹쳐 접미사를 붙였으면 그 행에 `citekey_suffixed: <citekey>` 경고를 단다.
6. **스테이징 렌더**: `ok`인 행만 `KnapRunner.batch()`로 `tmp/batch/<job_id>/out-<시도 번호>/`에 렌더하고 결과 파일마다 `check_rendered()`와 `fill_required()`를 적용한다. `check_rendered()`가 거부한 행은 `error`(`render_output_invalid`)다. knap은 첫 실패 레코드만 알려 주므로, `KnapDataError`가 나면 그 `record`의 행을 `error`(`render_error`)로 표시하고 빼고 새 폴더에 다시 실행한다. 10번을 넘으면 미리보기 전체가 `too_many_render_errors`다. (검토 필요)
7. **미리보기**: `BatchPreview`를 돌려준다. 여기까지 볼트에는 아무것도 쓰지 않았다. 업로드, 열 대응, 스테이징 결과는 `tmp/batch/<job_id>/`에 두고 30분 뒤와 재시작 때 지운다. 이 `job_id`는 미리보기의 id이고 1.1의 `Job`이 아니다. (검토 필요)
8. **확정**: `error`나 `conflict` 행이 있는데 `skip_invalid`가 거짓이면 `batch_has_errors`(`details.rows`에 행 번호)로 거부한다. 이 검사는 미리보기를 남긴 채 하므로 `skip_invalid: true`로 다시 확정할 수 있다. 그다음 미리보기를 저장소에서 꺼낸다(`BatchPreviewStore.take()`). 미리보기는 한 번만 확정되고, 확정이 어떻게 끝나든 돌아오지 않는다. 지워졌거나 이미 꺼낸 `job_id`(같은 미리보기의 두 번째 확정, 동시에 온 확정)는 `import_expired`이므로 같은 행이 두 번 만들어지지 않는다. 배치(`action`은 `batch import <행 수> <엔티티>`)를 열고 `ok` 행을 순서대로 배타 생성한다. `{seq}`가 있는 행은 `create_with_sequence()`를 쓰고, 받은 번호가 예측과 같으면 스테이징 결과를, 다르면(그 사이 사람이 같은 범위에 노트를 만들었다) 그 행만 `KnapRunner.render()`로 다시 렌더한 결과를 돌려준다. `NoteExistsError`가 난 행은 `name_conflict`, 번호가 바닥난 행은 `sequence_exhausted`, 다시 렌더나 생성이 실패한 행은 그 코드로 `skipped`에 담고 계속한다. `skip_invalid`로 건너뛴 미리보기의 `error`·`conflict` 행도 `skipped`에 들어가고 목록은 행 번호순이다. 확정이 끝나면 성공하든 실패하든 `tmp/batch/<job_id>/`를 지운다. 행 단위가 아닌 오류(색인 준비 안 됨, `writes_suspended`, 예상하지 못한 예외 등)로 확정이 멈추면, 그때까지 쓴 노트는 배치가 닫힐 때 커밋된 채 남는다. 한 행이라도 썼으면 `BatchPartiallyCommittedError`(`batch_partially_committed`, `details`는 `{batch_id, created, cause}`)를 낸다. `created`는 쓴 볼트 경로를 쓴 순서로, `cause`는 멈춘 오류의 코드(코드가 없으면 `internal`)다. 사람은 그 배치를 롤백하거나(`05`의 Git 롤백) 그대로 두고, 나머지는 파일을 다시 미리보기해 가져온다. 아무 행도 쓰지 않았으면 원래 오류를 그대로 낸다. HTTP 상태는 `05` 1.2가 정한다.

**테스트**(실제 knap CLI, D-28): `test_render_missing_binary_raises_unavailable`, `test_render_template_error_carries_line_and_column`, `test_check_rendered_injected_decision_key_rejected`, `test_check_rendered_unquoted_wikilink_rejected`, `test_quick_capture_empty_required_writes_uncertain_marker`, `test_quick_capture_existing_name_returns_conflict_and_keeps_file`, `test_quick_action_patch_empty_required_field_gets_uncertain_marker`, `test_new_run_links_single_input_of_system`, `test_batch_preview_writes_nothing_to_vault`, `test_batch_preview_reports_every_bad_row`, `test_batch_commit_is_one_batch_and_rolls_back_as_one`, `test_batch_commit_sequence_race_rerenders_row`, `test_batch_plugin_owned_column_ignored`, `test_core_templates_pass_knap_validate`, `test_templates_do_not_use_now_filter`.

## 3. 측정 분석기

### 3.1 계약

| 항목 | 내용 |
|---|---|
| 모듈 | `backend/workers/measurement_analyzer.py`의 `MeasurementAnalyzer.scan(submit)`, `precheck(path, *, waive=()) -> Verdict`, `analyze(path, *, origin, waive: Collection[str] = (), job_id=None) -> RunRow` |
| 트리거 | 60초 틱과 기동 직후(스캔, 활성 프로파일에 `analysis` 블록이 있을 때), 분석 대상 노트의 색인 변경(스캔, `agent`와 `priority` 0), `05` 3.7의 `run`·`reanalyze`와 알림의 확인(수동 실행) |
| 입력 | 활성 프로파일의 `analysis` 블록과 `analysis_plugins`(`01` 2.5), 대상 노트, `/data/raw` 아래의 원본 |
| 출력 | 노트 frontmatter의 선언 키 패치(3.3), `{attachments}/Analysis_Plots/<노트 이름>.<플롯 이름>.png`, `app.sqlite`의 `analysis_runs` 행 |
| `WriteOrigin` | 스캔은 `agent`, 수동 실행은 `human_triggered`. `origin_detail`은 둘 다 `plugin:<플러그인 id>`. 플러그인 id는 `^[a-z][a-z0-9_]*$`여야 하고 어긋나면 프로파일 검증이 `schema_error`로 거부한다(`01` 2.5). 노트 하나가 배치 하나이고 `action`은 `analyze <노트 이름>`이다 |

스캔 대상은 활성 프로파일의 `analysis.entity` 타입이고 `state_field`가 `pending_value`인 노트다. 플러그인은 `selector_field` 값으로만 고른다(`when`). 기법 하나에 스크립트 하나다.

### 3.2 실행 전 판정

`precheck()`가 아래 표를 위에서부터 보고 `Verdict(plugin_id, error, conditions)`를 돌려준다. `error`는 실행할 수 없는 이유의 코드이고 `conditions`는 확인이 필요한 조건의 이름이다. 스캔의 "확인 요청"은 8.2의 알림이고 그 "확인 후 실행"이 `waive`에 이름을 넣어 다시 부른다. `precheck()`는 읽기만 하고 플러그인을 띄우지 않는다. 그래서 수동 실행은 `05` 3.7이 요청 안에서 `precheck()`를 부르고, `analyze()`가 실행 직전에 같은 판정을 다시 한다. 이 재판정에서 `error`가 있으면 작업은 그 코드로, 남은 `conditions`가 있으면 `confirmation_required`로 `failed`다. 알림의 확인에는 `set_action_check("analyze", …)`로 등록한 `precheck_action()`이 같은 판정을 먼저 한다(8.2). `needs_path`는 면제할 수 없다. `rollback_hold`는 수동 실행에서 `error`도 `conditions`도 아니다. 사람이 되돌린 분석을 다시 돌리는 일이므로, 화면은 이 조건만 걸린 행의 "분석 실행"을 켜 두고 확인을 받은 뒤 보내며 `needs_path`가 걸린 행의 버튼은 끈다(`06` 9.4).

| 조건(이름) | 스캔 | 수동 실행 |
|---|---|---|
| 타입이 활성 프로파일의 `analysis.entity`가 아님, frontmatter 오류 | 대상이 아니다 | `error: not_analyzable` |
| selector 값을 맡는 플러그인이 없음 | 건너뛴다(점검이 `no_plugin`으로 보고) | `error: no_plugin` |
| 사용자 프로파일의 플러그인이 신뢰 확인 전이거나 플러그인 파일이 신뢰 목록에 없음(`01` 11장) | 건너뛰고 `plugin_untrusted` 알림 | `error: plugin_untrusted` |
| 원본 경로가 빈 값(`raw_missing`, 이름은 `needs_path`) | 실행하지 않고 확인 요청 `analysis_needs_path` | `conditions`에 남는다 |
| 원본 경로 오류(`02` 1.2의 나머지 코드) | 실행하지 않고 경고 알림 `analysis_path_invalid` | `error`가 그 `raw_*` 코드 |
| 필수 필드가 빈 값(`missing_conditions`) | 실행하지 않고 확인 요청 `analysis_missing_conditions` | `waive`에 있으면 진행 |
| `state_field`가 `done_value`이거나 이 플러그인의 출력 필드에 값이 있음(`overwrite`) | 실행하지 않고 확인 요청 `analysis_overwrite` | `waive`에 있으면 진행. 재분석이 이 경로다 |
| 롤백 보류가 걸린 경로(`rollback_hold`) | 건너뛴다 | 진행(화면이 먼저 확인을 받는다. 성공하면 보류가 풀린다) |
| 같은 노트 해시, 원본 서명, 플러그인 해시로 직전 실행이 실패 | 건너뛴다(같은 실패를 매분 되풀이하지 않는다). 이 실패 기억은 프로세스 메모리에만 있어 프로파일 전환과 재시작 때 사라진다 | 진행 |
| 노트 파일이 10초 안에 바뀜 | 다음 주기로 미룬다(사람이 아직 쓰는 중이다). 파일의 mtime으로 보므로 기동 직전에 만든 노트도 첫 틱에서는 미뤄진다 | 진행 (검토 필요) |

### 3.3 실행과 기록

1. 노트를 읽어 파일 해시와 `properties`를 얻고 `resolve_external_path("raw", …)`로 원본을 연다.
2. `tmp/analysis/<job_id>/`에 `request.json`(`plugin_file`, `plugin_sha256`, `plugins_dir`, `module`, `note_name`, `note_type`, `selector`, `data_path`, `properties`, `params`, `output_dir`)과 빈 `out/`을 만든다. 이 폴더는 실행이 끝나면 지운다.
3. `job_dir`을 작업 폴더로 `sys.executable -B -m backend.plugin_runner <job_dir>`를 띄운다. 러너는 `plugins_dir`을 `sys.path` 맨 앞에 넣고 소스 파일만 import하는 훅을 건다(팩의 `__pycache__`, `.pyc`, 확장 모듈은 읽지 않는다). 팩 밖의 모듈(표준 라이브러리, numpy, scipy, matplotlib, `backend.plugin_api`)은 보통 방식대로, 설치된 바이트 코드가 있으면 그것으로 읽는다. 플러그인 파일의 바이트를 읽어 SHA-256이 `plugin_sha256`과 같을 때만 그 바이트로 모듈을 만들고, `Plugin().run(ctx)`를 부른 뒤 `result.json`(`fields`, `plots`, `quality`, `quality_reasons`, `not_computed`)을 쓴다. `plots`의 값은 `out/` 기준 파일 이름이다(`quicklook` → `quicklook.png`). `not_computed`는 `AnalysisResult.not_computed`의 이름 목록이다(`01` 7.1). 분석기는 이 키가 없는 `result.json`을 빈 목록으로 읽고, 목록도 문자열도 아니면 읽을 수 없는 결과로 본다. 종료 코드는 0(결과 있음), 2(요청 파일 오류), 3(`PluginInputError`), 4(신뢰 확인 뒤 플러그인 파일이 바뀜), 1(그 밖의 예외)이다. 파일 기술자 1, 2는 `/dev/null`로 돌리고, Python 수준의 표준 출력과 표준 오류는 해석하지 않고 끝 4,000자만 `log.txt`를 거쳐 기록에 남긴다.
4. 추가 환경은 `MPLBACKEND=Agg`, `OMP_NUM_THREADS=1`, `OPENBLAS_NUM_THREADS=1`, `MKL_NUM_THREADS=1`, `PYTHONDONTWRITEBYTECODE=1`과 저장소 루트의 `PYTHONPATH`다. 자식은 바이트 코드를 어디에도 쓰지 않는다(`-B`와 `PYTHONDONTWRITEBYTECODE`). 신뢰의 근거는 소스 전용 훅과 해시를 확인한 바이트의 실행이다. 스레드 수를 고정하는 것은 결과를 결정론적으로 두기 위해서다. 시간 제한은 `timeout_s`이고, 프로세스별 메모리 한도는 걸지 않는다(`RLIMIT_AS`는 numpy의 가상 메모리 예약과 충돌한다). (검토 필요)
5. `result.json`을 `01` 7.1의 표로 검증한다. 프로파일과 파일을 보지 않아도 되는 검사(품질 값, `check`의 사유, 숫자 타입, 플롯의 수와 이름, `not_computed`가 이름 목록이고 `fields`와 겹치지 않음)는 `backend/plugin_api.py`의 `AnalysisResult.shape_errors()`와 상수 `QUALITY_VALUES`, `PLOT_NAME_PATTERN`, `MAX_PLOTS`를 쓴다. `output_fields` 밖의 키(`fields`와 `not_computed` 모두)와 플롯 파일(`out/` 안의 PNG이고 `MAX_PLOT_BYTES` 이하)은 분석기가 본다. 실패 코드는 시간 초과 `plugin_timeout`, 실행 불가 `plugin_unavailable`, 종료 코드 3 `plugin_input_error`, 4 `plugin_untrusted`, 그 밖의 종료 코드 `plugin_error`이고(`outcome: failed`), `result.json`을 읽을 수 없으면 `result_invalid`(`failed`), 검증에 걸려 결과 전체를 버리면 `result_invalid`(`rejected`)다. 자식이 끝난 뒤 결과를 처리하다 예상하지 못한 예외가 나도 로그를 남기고 `plugin_error`(`failed`)로 같은 길을 간다. 이 경우들은 노트를 바꾸지 않고 `analysis_runs` 행과 실패 기억(3.2)을 남기며 `analysis_failed` 알림을 올린다. 그래서 다음 스캔이 같은 실패를 다시 띄우지 않는다. `JobFailedError`, `GuardrailViolationError`, `SnapshotFailedError`는 이 길로 가지 않고 아래의 뜻을 그대로 지닌다.
6. 배치를 열어 노트를 다시 읽는다. `data_path_field`, `selector_field`, `state_field`, `quality_field`와 이 플러그인의 출력 필드 값 가운데 하나라도 1과 다르거나, 노트를 읽을 수 없거나 frontmatter가 오류면 아무것도 쓰지 않고 결과를 버린다(`outcome: stale`, `stale_input`, `batch_id`는 비어 있다). 출력 필드와 품질까지 보는 것은 실행 중에 사람이 적은 값을 덮어쓰기 확인 없이 덮지 않기 위해서다.
7. 플롯을 `write_attachment()`로 쓴다(`Analysis_Plots` 아래는 교체 허용, `02` 6.1). 파일 이름은 `safe_filename(<노트 이름>).<플롯 이름>.png`이고 노트 이름이 들어가 볼트에서 유일하다.
8. `patch_frontmatter()`로 아래 키만 바꾼다. 플롯을 먼저 쓰므로 "처리됨인데 플롯이 없는" 상태가 생기지 않는다.

| 패치하는 키 | 값 |
|---|---|
| 이 플러그인의 `output_fields` 중 결과에 유한한 숫자가 있는 것 | 그 숫자(`02` 2.3의 숫자 형식) |
| 이 플러그인의 `output_fields` 중 결과에 없거나 NaN·무한대이거나 float로 바꿀 수 없을 만큼 큰 정수이고 `not_computed`에도 없는 것 | 빈 값(`key:`). 이전 값이 지워지고 품질이 `check`가 되며 `<key>: no finite value`가 이유에 더해진다 |
| 이 플러그인의 `output_fields` 중 결과의 `not_computed`에 있는 것(플러그인이 입력에 그 열이 없어 계산하지 않았다고 알린 것, 3.4) | 빈 값(`key:`). 이전 값이 지워지고 품질과 이유는 바꾸지 않는다 |
| `state_field` | `done_value` |
| `quality_field` | `ok` 또는 `check` |

- 그 밖의 키와 본문은 바꾸지 않는다. 다른 플러그인의 출력 필드도 건드리지 않는다. 분석기는 본문에 플롯 임베드를 넣지 않는다. 사람이 `![[SIM-261112-01.quicklook.png]]`를 쓴다.
- **출처 기록은 노트 밖에 둔다.** `02` 3.2의 정책이 위 키만 허용하므로 플러그인 id나 입력 해시 같은 출처 키를 노트에 쓸 수 없다. 대신 세 곳에 남는다: 감사 로그(`origin_detail`, `keys`, 전후 해시), `[agent]` 커밋의 트레일러, `app.sqlite`의 `analysis_runs`.
- `analysis_runs`의 열: `id`, `note_path`, `plugin_id`, `plugin_sha256`, `params_sha256`, `data_path`, `data_signature`(파일은 `<크기>:<mtime_ns>`, 폴더는 안의 파일마다 `<상대 경로>:<크기>:<mtime_ns>`를 정렬해 줄바꿈으로 이은 SHA-256), `data_sha256`, `origin`, `started_at`, `duration_ms`, `outcome`(`written`, `rejected`, `failed`, `stale`), `error_code`, `quality`, `quality_reasons_json`, `fields_json`, `plots_json`, `batch_id`, `log_tail`. `05` 3.7의 `MeasurementResult`는 노트의 최신 행에서 품질 사유, 플롯 목록, `last_run`을 읽는다. 이 표는 지워져도 재분석으로 다시 만들어진다(플러그인이 결정론적이다). `data_sha256`은 256 MiB 이하 파일에만 채운다. (검토 필요)
- `outcome`의 `rejected`는 결과 전체를 버린 것, `stale`은 6에서 버린 것이다. `analyze` 작업의 `result`는 그 행의 `{outcome, error_code, quality, batch_id}`다. 쓰기가 `GuardrailViolationError`로 막히면 `failed`와 그 코드이고, 패치 키가 `agent_patch_keys` 밖이면 쓰지 않고 `failed`(`patch_keys_invalid`)다. 이 둘은 알림을 올리지 않는다. `writes_suspended`와 `SnapshotFailedError`는 작업을 `suspended`로 끝낸다(1.2). 작업 상태는 `outcome`이 `failed`나 `rejected`면 `failed`, `written`과 `stale`이면 `succeeded`다. `written`이면 그 노트의 분석 알림(확인 요청 세 가지, `analysis_path_invalid`, `analysis_failed`)을 `resolve()`하고 실패 기억을 지운다.

**테스트**: `test_scan_raw_note_writes_declared_keys_only`(줄 단위 diff가 선언 키뿐), `test_analyze_nan_output_cleared_and_quality_check`, `test_analyze_not_computed_output_cleared_and_quality_kept`, `test_analyze_missing_output_not_declared_not_computed_still_lowers_quality`, `test_analyze_result_without_not_computed_key_behaves_as_before`, `test_sim_run_without_thermo_columns_keeps_quality_ok_and_empties_them`, `test_analyze_missing_path_raises_confirmation_and_does_not_run`, `test_analyze_processed_note_requires_overwrite_waiver`, `test_analyze_missing_conditions_requires_waiver`, `test_analyze_absolute_path_warns_and_does_not_run`, `test_analyze_note_changed_during_run_discards_result`, `test_scan_does_not_repeat_same_failure`, `test_plugin_extra_field_discards_whole_result`, `test_plugin_runs_in_child_process_not_app_process`, `test_untrusted_user_plugin_is_not_executed`, `test_llm_origin_patch_entity_note_denied`(`02`와 공유), `test_profile_switch_changes_scan_target`.

### 3.4 `trajectory_summary`의 열역학·구조 출력

`computational-sim`의 런 노트(`sim_run`)에 분석기가 쓰는 출력은 `obs_*` 다섯 개(`01` 10장)와 아래 여덟 개다. 여덟 개는 모두 `obs_*`와 같은 평형 구간, 곧 플러그인이 찾은 평형 시점부터 끝까지의 프레임(찾지 못하면 뒤쪽 절반)에서 계산한다. 읽는 열의 이름은 플러그인 `params`의 `*_column`이고(`01` 10장), 기본값은 `md` 샘플 세트의 런 CSV 열이다(`07` 6.3). 아래 식에서 평균 ⟨x⟩와 분산 var(x)는 평형 구간의 프레임에 대한 것이고, 분산은 `obs_std`와 같은 표본분산(n − 1로 나눈다)이다.

| 필드 | 읽는 열(기본값) | 식 | 단위 |
|---|---|---|---|
| `temperature_mean` | `temperature_K` | T̄ = ⟨T⟩ | K |
| `pressure_mean` | `pressure_bar` | ⟨P⟩ | bar |
| `density_mean` | `density_kgm3` | ⟨ρ⟩ | kg/m³ |
| `energy_drift` | `conserved_kJmol` | 보존 에너지 E_cons를 시간 t(ps)에 최소제곱 직선으로 맞춘 기울기 × 1000 | kJ/mol/ns |
| `rmsd_mean` | `rmsd_backbone_nm` | ⟨RMSD⟩ | nm |
| `rg_mean` | `rg_nm` | ⟨R_g⟩ | nm |
| `heat_capacity` | `enthalpy_kJmol`, `temperature_K` | C_p = var(H) / (R · T̄²), R = 0.0083144626 kJ/(mol·K) | kJ/(mol·K) |
| `compressibility` | `volume_nm3`, `temperature_K` | κ_T = var(V) / (k_B · T̄ · ⟨V⟩) × 10⁻²², k_B = 1.380649 × 10⁻²³ J/K | 1/bar |

- **관측량**: 평형 구간을 정하는 관측량 열은 노트의 `observable`이고, 비어 있으면 `params.observable`의 후보(`[energy, potential_kJmol]`) 가운데 CSV 헤더에 있는 첫 열이다. 후보가 하나도 없으면 후보 이름을 모두 적은 입력 오류로 실행이 실패한다(`01` 7.2, 10장).
- **열용량**: NPT 앙상블의 엔탈피 요동식이다. H는 계 전체의 엔탈피(kJ/mol, 계 1몰당)이므로 C_p도 계 전체의 값이다. T̄는 같은 구간의 평균 온도다.
- **등온 압축률**: NPT 앙상블의 부피 요동식이다. V는 nm³이고 var(V)/⟨V⟩(nm³ = 10⁻²⁷ m³)를 k_B·T̄(J)로 나누면 1/Pa이 되며, 1/bar = 10⁵ × (1/Pa)이라 두 환산을 합쳐 10⁻²²을 곱한다. 상온의 물은 약 4.5 × 10⁻⁵ /bar다.
- **에너지 드리프트**: 시간 열(`time_column`)을 ps로 보고 기울기(kJ/mol/ps)에 1000을 곱해 ns당으로 적는다.
- **열이 없을 때**: 읽는 열이 CSV에 없는 출력은 계산하지 않는다. 플러그인은 그 필드를 결과에서 빼고 이름을 `AnalysisResult.not_computed`에 적어 분석기에 알리며(`result.json`의 `not_computed`), 분석기는 그 필드를 빈 값으로 두되 품질을 낮추지 않는다(3.3의 표, `01` 7.1). C_p와 κ_T는 온도 열도 있어야 한다. 그래서 이 열들이 없는 CSV(LAMMPS의 `thermo` 출력처럼 `time`과 `energy`만 있는 파일)는 `obs_*`만 채우고 품질은 이 출력들이 없을 때와 같다. 열은 있는데 유한한 값을 구하지 못하면 3.3의 표대로 빈 값이고 품질은 `check`다.
- **나쁜 행**: 열이 있는 출력은 그 열이 유한한 숫자인 행만으로 계산한다. 평형 구간 안(시간이 평형 시점 이상인 행)에서 읽는 열이 숫자가 아닌 행의 비율이 `max_bad_row_fraction`을 넘으면, 그 열마다 이유 `<열>: <비율> bad rows`(예: `pressure_bar: 2.5% bad rows`)를 더하고 품질은 `check`다. 출력 값은 그대로 남은 행으로 계산해 기록한다. 시간이 숫자가 아닌 행은 구간에 넣지 않는다(관측량 열의 나쁜 행으로 이미 세어진다). 열이 없는 출력은 위처럼 이 판정에서도 빠진다.
- 이 밖에 새 출력은 품질 판정을 바꾸지 않는다. 나머지 `quality: check`의 조건은 `01` 7.2 표의 `obs_*` 조건 그대로다.

## 4. PPT 수집기

### 4.1 계약과 안정화

| 항목 | 내용 |
|---|---|
| 모듈 | `backend/workers/ppt_watcher.py`의 `PptWatcher.poke(path)`, `rescan(*, origin, submit=None)`, `import_file(source_path, *, origin, job_id)`. 관문과 캐시는 `ppt_gate.py`, 덱 읽기는 `ppt_deck.py`, 렌더링은 `ppt_render.py`, 배정은 `ppt_assign.py` |
| 트리거 | 옵저버 이벤트(힌트), 기동 직후와 60초 틱의 폴더 대조, Overview의 "PPT 폴더 재스캔" 버튼(`05` 3.14), 알림의 확인 |
| 입력 | `/data/ppt_watch` 아래의 `.pptx`(읽기 전용, `resolve_external_path("ppt_watch", …)`), 활성 프로파일의 `ppt_target_entities` |
| 출력 | `{ppt_imports}/<프로젝트>/<대상>/<덱 이름>.import.md`, `{attachments}/PPT_Imports/<content_hash>/slide-NN.png`(번호 표기는 4.3) |
| `WriteOrigin` | 자동은 `agent`, 재스캔과 알림의 확인은 `human_triggered`. `origin_detail`은 `worker:ppt_watcher`, `action`은 `import ppt <덱 이름>` |

- **옵저버**: `WATCH_MODE=auto`면 네이티브 옵저버를 쓰고 시작에 실패하면 `PollingObserver(timeout=5)`로 내려간다. `poll`이면 처음부터 폴링이다. 이벤트의 종류는 믿지 않고 경로만 `poke()`에 넘긴다. 기준은 틱마다 하는 폴더 대조(모든 `.pptx`를 `poke()`)다.
- **대상 파일**: 확장자가 `.pptx`(대소문자 무시)인 일반 파일이다. `~$*`, `.`으로 시작하는 이름, `.~lock.*#`, `*.tmp`, 0바이트 파일, 심링크는 무시하고 `.`으로 시작하는 폴더와 심링크 폴더는 들어가지 않는다. 덱의 동일성은 감시 루트 기준 상대 경로(NFC)인 `source_path`다.
- **안정화 관문**: `(size, mtime_ns)`가 2.0초 동안 변하지 않고 `zipfile.ZipFile`로 열려 `[Content_Types].xml`이 있을 때만 통과한다. 복사 중인 파일은 ZIP 목록이 없어 열리지 않는다. 마지막으로 바뀐 뒤 120초가 지나도 열리지 않으면 `ppt_failed`(`incomplete_or_corrupt`)다. 같은 파일을 여러 번 찌르면 `human_triggered`가 이긴다. 통과한 파일의 `ppt_import`는 그 출처를 따라 `human_triggered`면 `priority` 0, 아니면 1이다. (검토 필요)
- **처리 여부 캐시**: `<STATE_PATH>/cache/ppt_seen.json`에 `{source_path: {size, mtime_ns, source_sha256, content_hash, outcome, error_code}}`를 둔다. `(size, mtime_ns)`가 같으면 파일을 읽지 않는다. 캐시가 지워져도 4.2의 2~4단계가 가져오기 노트의 frontmatter로 같은 결론을 낸다(D-02).

### 4.2 처리 순서

1. 복사하기 전에 관문이 본 파일 크기로 200 MiB 한도(3)를 먼저 본다. 넘으면 복사하지 않고 `ppt_failed`(`too_large`)다. 원본을 `tmp/ppt/<job_id>/input.pptx`로 복사하면서 `source_sha256`(파일 바이트)을 구한다. 복사가 `OSError`로 실패하면 `ppt_failed`(`unreadable`)이고 실패 기억(4.6)의 지문은 `<크기>:<mtime_ns>`다. 복사 뒤 원본의 `(size, mtime_ns)`가 달라졌으면 버리고 같은 출처로 다시 `poke()`한다(결과는 `outcome: "unchanged"`, `error_code: "source_changed"`). 이후 단계는 모두 사본만 읽는다(D-16).
2. 색인에서 `type: ppt_import`이고 `source_path`가 같은 노트를 찾는다. 사람이 옮긴 위치에서도 찾는다. 그런 노트가 여럿이면(사람이 노트를 복사한 경우) 수집기가 쓸 수 있는 자리(정책의 `ppt_import` 클래스, `02` 3.2)의 노트를, 그다음 경로순으로 앞선 노트를 쓴다. 사본(`<덱 이름>.import 1.md` 등)은 건드리지 않는다. `source_sha256`이 같으면 끝낸다. 다만 사람의 재스캔은 `slides_rendered: false`이고 지금 렌더링할 수 있으면 계속한다. `agent` 작업은 롤백 보류가 걸린 노트면 여기서 끝낸다.
3. 한도를 본다: 파일 200 MiB, 압축을 푼 합계 1 GiB, 슬라이드 300장. 넘거나 `python-pptx`가 열지 못하면(손상, 암호) `ppt_failed`다. `params.code`는 `too_large`, `unpacked_too_large`, `too_many_slides`, `unreadable`, `extraction_failed`다. 슬라이드 수는 5의 추출 때 센다. 3에서 5까지 사본을 읽다가 나는 오류는 모두 이 코드로 바뀐다. ZIP 멤버를 풀다 나는 오류(손상된 압축 스트림, 지원하지 않는 압축 방식, 암호화된 멤버, CRC 불일치, 잘린 파일)는 `unreadable`, 슬라이드 목록을 읽지 못하면 `extraction_failed`이고, 그 밖의 예상하지 못한 예외도 로그를 남기고 `unreadable`이 된다. 그래서 망가진 덱이 틱마다 다시 시도되는 예외로 남지 않고 기억된 실패가 된다(4.6). (검토 필요)
4. `content_hash`를 구한다. ZIP 멤버 가운데 `docProps/`와 디렉터리 항목을 뺀 것을 이름순으로 놓고 `이름 + NUL + 압축을 푼 바이트의 SHA-256`을 이어 해시한 64자다. 기존 노트의 값과 같으면 볼트에 쓰지 않고 캐시만 고친다(같은 내용을 다시 저장한 경우). 다만 `slides_rendered: false`이고 지금은 렌더링할 수 있으면 6과 9를 한다.
5. 슬라이드를 `prs.slides` 순서로 1부터 센다. 숨김 슬라이드(`slide._element.get("show") == "0"`)도 번호에 넣는다. 텍스트는 도형을 문서 순서로 돌며(그룹은 재귀) 텍스트 프레임의 문단을 줄바꿈으로 잇고, 표는 행마다 셀을 ` | `로 잇는다. `\x0b`는 줄바꿈으로 바꾼다. 발표자 노트는 `notes_slide.notes_text_frame.text`다. 차트와 SmartArt 안의 글자는 추출하지 않는다.
6. `Capabilities.ppt_render`가 참이고 `soffice`와 `pdftoppm`을 찾았으면 렌더링한다(4.3). 그렇지 않으면 `slides_rendered: false`, `render_error: "render_unavailable"`로 적고 알림 없이 텍스트만으로 계속한다. 렌더링이 실패하면 `slides_rendered: false`와 그 `render_error`를 적고 텍스트만으로 계속한다.
7. 새 덱이면 프로젝트와 대상을 정하고(4.4) 경로를 만든다. 기존 덱이면 그 노트의 경로, 덱 이름, `project`, `target`을 그대로 쓴다. `{ppt_imports}`와 `{attachments}`는 활성 프로파일의 폴더이고, 없으면 작업이 `role_folder_missing`(지식 연결기, 점검기와 같은 코드)으로 `failed`다.
8. `backend/core_templates/ppt_import.knap.md`를 렌더하고 `check_rendered()`와 `fill_required()`(`project`, `target`)를 부른다. `KnapError`면 작업이 그 코드로 `failed`다.
9. 배치를 열어 PNG를 `write_attachment()`로 쓴 다음 `write_generated()`로 노트를 쓴다. 이미 있는 PNG는 건너뛴다(내용 해시마다 이미지를 보존한다). 이름이 다른 노트와 겹치면 작업이 `name_conflict`로 `failed`다. 사람이 고친 노트의 막힌 덮어쓰기(`generated_file_edited`)는 4.6의 표대로 한다. `writes_suspended`는 작업을 `suspended`로 끝낸다(1.2). 노트나 이미지의 쓰기가 그 밖의 정책 코드(예: `default_deny`)로 거부되면 그 덱의 `ppt_failed`이고 `params.code`는 그 정책 코드다.
10. 9의 쓰기가 거부 없이 끝나거나, 2에서 `source_sha256`이 같아 끝나거나, 4에서 `content_hash`가 같아 다시 렌더링하지 않고 끝나면 이 덱의 열린 `ppt_failed`를 `source_path`로 닫는다(8.2, `PptWatcher._remember_good`). 2에서 `agent` 작업이 롤백 보류 노트를 만나 끝날 때와 복사 중 원본이 바뀐 경우(`source_changed`)는 닫지 않는다. 노트가 새로 쓰였으면 지식 연결기의 `knowledge_sync`(그 `source_path`)를, 새 덱이거나 `content_hash`가 바뀌었으면 Track B(5.4)도 큐에 넣는다. 후속 작업은 가져오기 작업의 `origin`과 `priority`를 물려받는다. 임시 폴더를 지운다.

### 4.3 렌더링

```text
soffice --headless --norestore --nologo --nodefault --nolockcheck
  -env:UserInstallation=file://<STATE_PATH>/libreoffice/profile
  --convert-to pdf:impress_pdf_Export:{"ExportHiddenSlides":{"type":"boolean","value":"true"}}
  --outdir <job_dir> <job_dir>/input.pptx
pdftoppm -png -scale-to-x 1600 -scale-to-y -1 <job_dir>/input.pdf <job_dir>/page
```

- 성공은 종료 코드가 아니라 남긴 파일로 판정한다. `input.pdf`가 있고 비어 있지 않아야 하고, `page-<숫자>.png`의 번호가 정확히 1부터 슬라이드 수까지여야 한다. `soffice`는 한 번에 하나만 실행한다(프로파일 폴더를 공유한다).
- `render_error` 값: `render_unavailable`(렌더링을 쓸 수 없음, 알림 없음), `soffice_unavailable`, `soffice_timeout`, `soffice_no_pdf`, `pdftoppm_unavailable`, `pdftoppm_timeout`, `pdftoppm_failed`(PNG가 하나도 없음), `page_count_mismatch`, `image_unreadable`. `render_unavailable`이 아닌 값은 `ppt_render_failed` 알림을 올린다.
- `pdftoppm`이 붙이는 번호의 자릿수는 쪽수에 따라 달라지므로 그 이름을 쓰지 않는다. `page-<숫자>.png`의 숫자를 읽어 정렬하고 직접 `slide-NN.png`로 이름을 붙인다. 번호는 슬라이드마다 두 자리 이상으로 채운다(`%02d`). 7번은 `slide-07.png`, 100번은 `slide-100.png`이고 가져오기 노트의 `## Slide NN`도 같다. 표기가 덱의 장수가 아니라 그 슬라이드의 번호만으로 정해지므로, 덱이 99장을 넘어도 이미 만든 `#Slide 07` 링크와 PNG 이름은 바뀌지 않는다. frontmatter의 `slide_number`처럼 기계가 읽는 값은 0을 채우지 않은 정수다.
- PNG 수가 4.2의 슬라이드 수와 다르면 이미지를 하나도 쓰지 않고 `render_error: "page_count_mismatch"`로 둔다. 번호가 어긋난 이미지를 근거로 보여 주지 않기 위해서다.
- 이 명령은 이미지 안의 `requires_soffice` 테스트 세 개가 실제 `soffice`와 `pdftoppm`으로 돌린다: 숨김 슬라이드가 든 덱(`test_real_render_writes_one_png_per_slide_including_hidden`), 12쪽 덱의 이름 바꾸기(`test_real_render_twelve_pages_are_renamed_from_padded_names`), 시드 덱의 첫 틱(`test_seed_first_tick_with_slide_rendering_writes_one_png_per_slide`). 실행 명령은 `07`이 정한다. 한글 글꼴은 이미지의 `fonts-noto-cjk`가 맡는다(`07` 4.1). 가로 1600 px는 기본값이다. (검토 필요)

### 4.4 프로젝트와 대상 배정

- **프로젝트**는 `source_path`의 첫 폴더 이름이다(D-16). 감시 루트 바로 아래의 파일이면 정하지 못한 것이다.
- **대상 후보**는 `ppt_target_entities`의 엔티티마다 색인에 있는 그 타입 노트의 이름이다. 이름이 텍스트에 나오고 앞뒤 글자가 문자나 숫자가 아니면(`str.isalnum()`) 일치다. 대소문자를 구분하고, 겹치는 일치는 가장 긴 이름만 남긴다. `via`가 있으면 그 `link` 필드가 가리키는 노트로 바꾼다(예: `{entity: sim_input, via: system}`이면 입력 ID가 나올 때 그 계).
- **대상 결정**: 파일 이름에서 찾은 후보가 정확히 하나면 그것이다. 둘 이상이면 정하지 못한 것이다. 하나도 없으면 모든 슬라이드의 텍스트와 발표자 노트에서 찾아 정확히 하나일 때만 그것이다.
- 정하지 못한 자리는 경로에서 `_Unassigned`, frontmatter에서 `"⟦?⟧"`다(`fill_required()`를 `project`, `target`으로 부른다). 대상마다 노트를 복제하지 않는다.
- **경로**: `{ppt_imports}/<safe_filename(프로젝트)>/<safe_filename(대상 이름)>/<덱 이름>.import.md`. 덱 이름은 `safe_filename(PPT 파일 이름에서 확장자를 뗀 것)`이고 원래 제목은 `title`에 남긴다. 같은 basename의 노트가 볼트에 이미 있고 그 `source_path`가 다르면 덱 이름 뒤에 ` (<source_path의 SHA-256 앞 8자>)`를 붙인다.
- `project`와 `target`은 사람 소유 키다(`02` 3.3). 한 번 적힌 뒤에는 사람만 바꾸고 다시 가져와도 유지된다. v1에는 파일 이동이 없으므로(D-30) 사람이 값을 고쳐도 폴더는 처음 배정한 자리에 남고, 기준은 frontmatter다.

### 4.5 가져오기 노트 형식

````markdown
---
type: ppt_import
title: "[그룹미팅] 2026-11-25 발표"
project: "apoE-FH"
target: "[[SYS-002]]"
source_path: "apoE-FH/2026-11/[그룹미팅] 2026-11-25 발표.pptx"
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
# 그룹미팅 2026-11-25 발표

## Slide 01

![[_attachments/PPT_Imports/3f9a…/slide-01.png]]

### 텍스트

```text
Many docked models dissociated quickly; cluster 5 was on average the most stable.
[[@chernyaeva2023apoe]] 결과와 비교
```
````

- `target`은 링크(계보의 PPT 근거 엣지가 된다, `01` 5장), `project`는 폴더 이름 문자열이다. `hidden_slides`는 숨김 슬라이드 번호의 목록, `slide_hashes`는 슬라이드 순서의 목록이고 항목은 `normalize_evidence(텍스트 + "\n" + 발표자 노트)`(`04` 2.4)의 SHA-256 앞 16자다.
- 슬라이드 구역은 순서대로 숨김이면 `> [!note] 숨김 슬라이드`, `slides_rendered`가 참이면 이미지 임베드, `### 텍스트`, 발표자 노트가 있으면 같은 펜스 형식의 `### 발표자 노트`다. 본문의 제목 줄은 `title`이 아니라 덱 이름을 쓴다. 파일 이름의 `[[ ]]`가 링크가 되지 않는다.
- 슬라이드 텍스트는 코드 펜스 안에만 넣는다. 펜스는 내용의 가장 긴 백틱 연속보다 하나 긴 백틱(최소 3개)이다. 슬라이드에 적힌 `#`, `[[링크]]`, `![[임베드]]`, 콜아웃, HTML이 노트의 구조나 그래프의 링크가 되지 않는다. 해석, 개념, 핵심 데이터 문장은 만들지 않는다.
- `backend/core/ppt_format.py`의 `parse_import_note(text) -> ImportNote(frontmatter: ImportFrontmatter, deck_name, slides: tuple[SlideSection(number, text, notes, hidden, image), ...])`가 이 형식을 읽는다. `slide_count`와 `hidden_slides`는 `slides`에서 계산한 값이다. 쓸 때는 같은 모듈의 `import_note_variables()`가 템플릿 변수를, `import_note_values()`가 `check_rendered()`의 `expected`를 만들고, 스탬프(`generated_by`, `body_sha256`)는 템플릿이 아니라 `write_generated()`가 붙인다. 지식 연결기, 승인 화면, 관련 슬라이드(`05` 3.2), Q&A 검색(`04` 3.1), MCP 읽기 계층(`04` 5.1)이 이 함수만 쓴다. `04`의 `SlideInput.text`는 `text`와 `notes`를 줄바꿈으로 이은 것이다. 구역은 코드 펜스 밖의 `^## Slide (\d{2,})$` 줄로 시작하고 `number`는 그 숫자의 정수다. 화면의 슬라이드 인용 서랍도 같은 정규식으로 본문을 자르므로(`06` 6.7) 이 제목 형식을 바꾸면 함께 바꾼다. 형식이 깨졌으면 `ImportNoteFormatError`이고 그 덱은 동기화에서 빠지며 점검이 보고한다. 앱이 읽을 수 없는 노트(심링크, 읽기 권한 없음, 폴더, UTF-8이 아님. `knowledge_store.read_note_file()`이 `None`을 돌려준다)도 형식이 깨진 노트와 같이 다룬다. 그 밖의 `OSError`(디스크 오류)는 예외로 올라간다. Q&A는 그런 노트를 일반 노트로 발췌한다(`04` 3.1).

### 4.6 다시 가져오기와 실패

| 상황 | 동작 |
|---|---|
| `content_hash`가 다르고 노트 본문이 그대로 | 새 `<content_hash>/` 폴더에 PNG를 쓰고 노트를 덮어쓴다. `project`, `target`, `tags`는 유지되고 이전 해시 폴더는 남는다 |
| `content_hash`가 다르고 사람이 본문을 고침 | 덮어쓰지 않는다. 새 내용은 `.labsb/pending/`에 가고 `generated_blocked` 알림이 오른다(`02` 4장). PNG는 쓴다. 작업 결과는 `outcome: "failed"`, `error_code: "generated_file_edited"`이고 캐시에 `failed`를 적는다. 사람이 "새 것 채택"을 하면 그 `human_edit` 변경을 지식 연결기가 받아 처리한다 |
| 원본 파일이 감시 폴더에서 사라짐 | 폴더 목록을 정상적으로 읽은 대조에서만 `source_missing`을 폴더와 맞춘다(사라지면 `true`, 다시 나타나면 `false`). 수집기가 쓸 수 있는 자리(정책의 `ppt_import` 클래스)의 노트만 고치고 사람이 만든 사본은 두며, 거부된 패치는 로그만 남긴다. `agent` 대조는 롤백 보류가 걸린 노트를 건너뛴다. 이 패치는 `action` `update ppt source_missing`의 배치 하나다. 후보와 지식 노트는 그대로 둔다. 이름을 바꾼 덱은 새 덱으로 가져온다 |
| `/data/ppt_watch`가 없거나 읽을 수 없음 | 수집기는 `disabled`이고 `ppt_watch_unavailable` 알림(`params.reason`은 `missing` 또는 `unreadable`)을 올린다. 폴더가 돌아오면 알림을 `resolve()`한다. 이때의 `ppt_rescan`은 `failed`(`ppt_watch_unavailable`)다 |
| 손상·암호·한도 초과·추출 예외, 복사 실패, 사본을 읽다 난 예상하지 못한 예외, 관문의 포기, 정책이 거부한 노트·이미지 쓰기 | 노트를 만들지 않고 `ppt_failed` 알림을 올린다(`params.code`는 4.2의 덱 코드, `incomplete_or_corrupt`, 또는 정책 거부 코드). 캐시에 `outcome: failed`와 `error_code`를 적어 같은 바이트로는 다시 시도하지 않는다. 그 뒤의 `agent` 작업은 캐시의 코드로 바로 `failed`를 돌려준다. 그 덱의 가져오기가 뒤에 4.2의 9를 거부 없이 마치거나, 같은 바이트(4.2의 2)나 같은 내용(4.2의 4)으로 끝나면(예: 사람이 이미 가져온 파일을 되돌려 놓은 경우) 그 `ppt_failed`를 닫는다 |
| 렌더링 실패나 시간 초과 | 텍스트만으로 노트를 쓰고 `ppt_render_failed` 알림을 올린다. 뒤에 렌더링에 성공하면 그 노트의 알림을 `resolve()`한다 |

"PPT 폴더 재스캔"은 캐시의 `failed` 표시를 지우고 모든 파일을 다시 넣으며, `slides_rendered: false`인 덱의 렌더링을 다시 시도한다. `human_triggered`이므로 롤백 보류가 걸린 덱도 다시 가져온다. 알림의 확인은 같은 일을 그 `source_path` 하나에 한다.

**테스트**: `test_gate_slow_copy_emits_one_stable_event`, `test_gate_ignores_office_owner_file`, `test_same_bytes_writes_nothing`, `test_resaved_same_content_writes_nothing`, `test_changed_content_overwrites_and_keeps_old_png_folder`, `test_human_edited_import_note_not_overwritten_and_pending_stored`, `test_source_changed_during_copy_is_retried`, `test_hidden_slide_keeps_numbering`, `test_page_count_mismatch_writes_no_images`, `test_render_unavailable_sets_slides_rendered_false`, `test_slide_number_is_two_digits_until_99_then_unpadded`, `test_target_single_filename_match_assigned`, `test_target_ambiguous_goes_to_unassigned_with_marker`, `test_input_id_resolves_to_system_via_link`, `test_slide_text_with_markdown_stays_inside_fence`, `test_dash_prefixed_deck_name_never_reaches_argv`, `test_import_note_roundtrips_through_parser`. 렌더링 테스트는 `requires_soffice` 마커로 이미지 안에서만 돈다.

## 5. 지식 연결기

### 5.1 계약

| 항목 | 내용 |
|---|---|
| 모듈 | `backend/workers/knowledge_linker.py`의 `KnowledgeLinker.sync(source_path=None)`, `run_track_b(source_path, *, origin)`, `links_for(source_path) -> list[KnowledgeLink]`, `unlink(import_path, slide_number, target_note, *, origin_detail)`. Track A는 `knowledge_track_a.py`, Track B의 입출력은 `knowledge_track_b.py`, 볼트 읽기는 `knowledge_store.py` |
| 트리거 | 60초 틱, 승인·거절·연결 해제 직후의 즉시 요청(`agent`, `priority` 0, `05` 3.6), PPT 폴더 노트의 색인 변경(앱 밖의 변경과 편집기 저장, 1.1), 수집기의 가져오기 완료, 승인 화면의 "추천 실행" 버튼(Track B) |
| 입력 | `type: ppt_import` 노트(4.5의 파서), `type: ppt_link_candidate` 노트, `{literature}`와 `{concepts}`의 노트, `ClaudeService` |
| 출력 | `{ppt_review}/<덱 이름>/…md`(후보), `{ppt_knowledge}/<덱 이름>.knowledge.md`(지식 노트) |
| `WriteOrigin` | 동기화는 `agent`와 `worker:knowledge_linker`(`action`은 `sync knowledge <덱 이름>`). Track B의 후보 생성은 `llm:track_b`, 되살리기와 기록은 `worker:knowledge_linker`이고, 세 배치 모두 작업의 `origin`을 쓴다. 자동이면 `agent`, 사람이 깨웠으면 `human_triggered`다 |

`sync()`는 `{decks, written, invalidated}`를 돌려준다. 이름을 준 덱이 없으면 `deck_not_found`, 쓸 역할 폴더(`ppt_review`, `ppt_knowledge`)를 1.1의 규칙으로 찾지 못하면 `RoleFolderMissingError`(코드 `role_folder_missing`, `.role`에 역할 이름)로 작업이 `failed`다. 동기화는 덱마다 따로 쓴다. 한 덱의 쓰기가 정책에 거부되면 로그만 남기고 그 덱을 건너뛰며 다른 덱은 계속한다. `writes_suspended`만 작업을 `suspended`로 끝낸다(1.2).

연결의 근거는 두 가지뿐이다. Track A가 슬라이드에서 계산한 자동 연결과, 사람이 `decision: approved`로 바꾼 후보다. `KnowledgeLink`는 `(source_path, slide_number, evidence_sentence, target_note, link_method, source_sha256, candidate_path | None, stale)`이고 `05` 3.2의 관련 슬라이드가 `links_for()`로 읽는다.

### 5.2 Track A: 정확 일치(LLM 없음)

| `link_method` | 근거 문장 | 규칙 |
|---|---|---|
| `explicit_link` | 그 링크가 있는 줄 | 슬라이드 텍스트나 발표자 노트에 `[[이름]]`이 있다(`\|별칭`, `#구간` 허용, 임베드 `![[ ]]`는 제외). 이름을 `02` 9.3으로 해석해 노트가 정확히 하나일 때만 연결한다 |
| `direct_quote`(DOI) | DOI가 있는 줄 | 텍스트에서 `10\.\d{4,9}/[^\s"<>]+`를 찾아 끝의 `.,;)`를 떼고 소문자로 바꾼다. `doi` 속성(소문자, `https://doi.org/` 제거)이 같은 문헌 노트가 정확히 하나일 때만 연결한다 |
| `direct_quote`(제목) | 제목이 마지막으로 나오는 곳이 시작하는 줄 | 문헌 노트의 `title`을 `normalize_evidence()` 뒤 casefold한 문자열이 같은 방식으로 만든 슬라이드 텍스트의 부분 문자열이다. 그 제목의 문헌 노트가 정확히 하나이고 제목이 20자 이상이어야 한다 (검토 필요) |

- 대상이 없거나 둘 이상이면(모호) 연결하지 않고 후보도 만들지 않으며 어디에도 세지 않는다.
- 슬라이드마다 세 방법을 표의 순서로 보고, 한 대상은 처음 찾은 방법으로 한 번만 연결한다. 근거 문장은 그 줄의 앞뒤 공백을 뗀 것이다.
- 제목 비교는 슬라이드마다 줄을 한 번만 `normalize_evidence()`와 casefold로 접고, 빈 줄을 뺀 나머지를 공백 하나로 이은 문자열과 줄마다의 시작 위치를 만든다. 제목마다 그 문자열에서 `rfind`로 찾고 시작 위치의 이진 탐색으로 줄을 고른다. 제목이 여러 줄에 걸쳐 끊겨 있어도 찾고, 근거는 그 첫 줄이다. 제목의 유일성은 한 번 센 표로 본다. 그래서 줄이 수천 개인 슬라이드도 줄 수의 제곱만큼 시간이 들지 않는다.
- "문헌 노트"는 `ProfileRegistry.literature()`의 `import_entity` 타입 노트다. 연결 대상 이름은 같은 citekey의 `@<citekey>.md`가 있으면 `@<citekey>`, 없으면 `@<citekey>.import`다. 해석 노트가 나중에 생기면 다음 주기에 대상이 바뀐다.
- 자동 연결은 파일로 저장하지 않고 동기화 때마다 가져오기 노트에서 다시 계산한다. 사람이 아닌 주체는 `decision: pending`이 아닌 후보를 만들 수 없기 때문이다(`02` 3.2).
- **자동 연결의 해제**: 관련 슬라이드 패널의 "연결 해제"(`06` 6.2)가 그 `(source_path, slide_number, target_note)`에 대해 `decision: rejected`, `link_method`가 원래 방식인 후보 파일을 `human_edit`으로 만든다(`origin_detail`은 `api:approvals.unlink`, 경로는 `05` 3.6의 `POST /api/approvals/unlink`). 요청은 `source_path` 대신 가져오기 노트의 경로 `import_path`를 받고, 서버가 그 노트의 `source_path`로 `links_for()`에서 연결을 찾는다. 사람의 생성이라 `decision: rejected`가 정책에 걸리지 않는다(`02` 3.2). 파일 이름과 키는 5.3과 같되 `reason`은 빈 문자열, `confidence`는 `null`이고, 사람이 만든 파일이라 스탬프(`generated_by`, `body_sha256`)가 없다. 그래서 5.5의 무효화 패치는 스탬프가 있는 후보에만 한다. 같은 세 값의 `rejected` 후보가 있으면 자동 연결을 적용하지 않는다. 가져오기 노트가 없으면 `deck_not_found`, 그 슬라이드에 적용된 자동 연결이 없거나 같은 쌍에 `approved`·`rejected` 후보가 이미 있으면 `auto_link_not_found`다. 이 후보는 승인 화면의 `rejected` 탭에 나오고, "다시 승인"으로 `decision`을 `approved`로 바꾸면 연결이 다시 적용된다.

### 5.3 후보 파일

경로는 `{ppt_review}/<덱 이름>/<덱 이름> s<NN> <safe_filename(대상 이름)> <cid>.md`다. `<NN>`은 4.3의 번호 표기다(`s07`, 100번째부터 `s100`). `<cid>`는 `source_path`, 슬라이드 번호, 대상 이름, 근거 문장을 줄바꿈으로 이은 문자열의 SHA-256 앞 8자다. 덱 이름과 대상 이름은 각각 60바이트에서 자른다. 이름이 내용에서 나오므로 같은 후보를 다시 만들면 배타 생성이 실패하고, 거절된 후보가 되살아나지 않는다.

```markdown
---
type: ppt_link_candidate
decision: pending
link_method: "llm_inferred"
slide_number: 1
evidence_sentence: "Many docked models dissociated quickly; cluster 5 was on average the most stable."
target_note: "@chernyaeva2023apoe"
reason: "슬라이드의 결합 안정성 결과가 이 논문의 주요 결과와 같다."
confidence: 0.82
invalidated: false
slide_hash: "a1b2c3d4e5f60718"
source_path: "apoE-FH/2026-11/[그룹미팅] 2026-11-25 발표.pptx"
source_sha256: "9c1e…(64자)"
content_hash: "3f9a…(64자)"
generated_by: "llm:track_b"
body_sha256: "…(64자)"
---
# 연결 후보: 그룹미팅 2026-11-25 발표 · Slide 01

- 대상: `@chernyaeva2023apoe`
- 근거 문장: `Many docked models dissociated quickly; cluster 5 was on average the most stable.`
- 이유(모델 출력): `슬라이드의 결합 안정성 결과가 이 논문의 주요 결과와 같다.`
```

- 키는 개요 6장의 후보 레코드 키(`slide_hash` 포함)와 생성 파일의 공통 키다. `slide_hash`는 만들 때의 그 슬라이드 해시(4.5의 `slide_hashes` 항목)이고 5.5의 무효화 판정에 쓴다. `decision`의 값은 `pending`, `approved`, `rejected`다. 만들 때는 따옴표 없이 적고, 승인 화면이나 편집기가 바꾸면 frontmatter 패치가 `"approved"`처럼 따옴표 문자열로 적는다. 둘 다 같은 문자열로 읽힌다.
- `target_note`는 대괄호 없는 이름이고 본문에도 위키링크를 쓰지 않는다. 대기 중인 후보가 그래프와 역링크에 나타나지 않게 하기 위해서다. 다만 색인은 문자열 속성 안의 `[[ ]]`를 속성 링크로 세므로(`02` 9장), 근거 문장에 위키링크가 든 후보(예: `explicit_link` 연결의 해제 기록)는 `evidence_sentence`에서 링크가 생긴다. 슬라이드와 모델에서 온 문자열은 본문에 코드 스팬으로만 넣는다(공백을 줄인 한 줄, 내용의 백틱 연속보다 하나 긴 백틱).
- 사람이 바꾸는 키는 `decision`뿐이다(`02` 3.3의 사람 소유 키). 워커가 바꾸는 키는 `invalidated`와, 후보를 다시 유효로 돌릴 때(5.4의 8) 함께 고치는 `slide_hash`, `source_sha256`, `content_hash`뿐이다. 모두 `agent`의 기계 키 패치로 허용된다(`02` 3.2).
- 승인 화면은 근거 슬라이드 이미지를 후보의 `content_hash` 폴더에서 읽는다(`05`의 `GET /api/attachments/slides/{content_hash}/{n}`). 덱이 바뀌어도 후보를 만든 버전의 이미지가 남아 있다.
- 이름은 `ppt_format.candidate_name()`이 만들고, 파일은 `ppt_format.read_candidate()`가 `CandidateRecord`로 읽는다. 키나 값이 형식에 맞지 않으면 `CandidateFormatError`(`candidate_invalid`)다.

### 5.4 Track B: Claude 추론 후보

1. 실행 조건을 본다. 자동 실행은 수집기가 새 `content_hash`의 노트를 쓴 직후 한 번뿐이다. `ClaudeService.status().enabled`가 거짓이면 API를 부르지 않고 지식 노트에 `track_b_status: disabled`를 적고 `track_b_content_hash`는 이전 값을 둔다. 결과는 `{track_b: "disabled", created: 0}`이고 알림은 올리지 않는다(`04` 1.2). 가져오기 노트가 없는 덱이면 `deck_not_found`다. 키 없이 가져온 덱과 `incomplete`인 덱은 승인 화면의 "추천 실행"(`05` 3.6)으로 실행하고, 키를 나중에 넣어도 지난 덱을 한꺼번에 보내지 않는다. (검토 필요)
2. 코퍼스를 만든다. 설치된 모든 프로파일의 `{literature}`와 `{concepts}` 아래 노트가 대상이다. 문헌은 citekey마다 문서 하나로 합치고(가져오기 노트의 제목과 본문, 해석 노트의 본문), 이름은 5.2의 대상 이름 규칙을 따른다. 본문은 문서당 앞 20,000자만 쓴다. (검토 필요)
3. 슬라이드마다 `SlideInput.text`로 BM25 상위 4개(점수가 0보다 큰 것)를 구한다. `backend/core/bm25.py`의 `Bm25Index(docs).top(query, k)`이고 Okapi BM25(`k1=1.5`, `b=0.75`)다. 토큰은 NFKC와 casefold 뒤의 2자 이상 ASCII 영숫자 연속, 그리고 한글·한자 연속의 글자 2-gram이다(한 글자짜리 연속은 2-gram이 없다). 2-gram은 조사가 붙은 낱말과 붙여 쓴 복합어를 찾기 위한 것이다. IDF는 `ln(1 + (N - df + 0.5) / (df + 0.5))`라 음수가 되지 않고, 질의의 같은 토큰은 한 번만 센다. (검토 필요)
4. 슬라이드를 번호순으로 8장씩 묶는다. 묶음의 후보 노트는 슬라이드별 결과의 합집합에서 최고 점수순 12개다. `CandidateNote`의 `name`은 2의 대상 이름, `path`·`type`·`title`은 그 노트의 색인 값, `summary`는 본문에서 첫 `# ` 제목 줄을 뺀 앞 600자다(문헌은 해석 노트가 있으면 그 본문, 없으면 가져오기 노트의 본문). 후보가 없는 묶음과 정규화 텍스트가 8자 미만인 슬라이드는 보내지 않는다(`04` 2.1).
5. 묶음마다 `ClaudeService.suggest_links()`를 차례로 부른다. `status`의 처리와 검증은 `04` 2.3과 2.4가 정한다.
6. `accepted`를 합쳐 `confidence` 내림차순 20건을 남긴다(`04` 2.4). 그중 Track A가 같은 슬라이드에서 같은 대상에 이미 연결한 것, 같은 `(source_path, slide_number, target_note)`와 같은 `slide_hash`의 `rejected` 후보가 있는 것, 같은 이름의 파일이 있는 것은 뺀다. 다만 그 파일이 `invalidated: true`인 `pending` 후보면 8에서 다시 유효로 돌릴 목록에 넣는다.
7. `llm:track_b` 배치(`action`은 `suggest links <덱 이름>`)를 열어 후보를 `backend/core_templates/ppt_link_candidate.knap.md`로 렌더한 결과로 배타 생성한다. 자동 실행(`agent`)은 렌더하기 전에 롤백 보류가 걸린 경로를 뺀다(`02` 7.4). 이미 있는 이름은 건너뛰고 `created`에 세지 않는다. 정책이 거부한 후보는 로그만 남기고 건너뛰며, `writes_suspended`만 작업을 `suspended`로 끝낸다. `check_rendered()`의 `expected`에 후보 키 전부를 넣는다. 이 배치는 생성만 한다. `llm:` 배치에는 `candidate`의 `decision: pending` 생성만 허용되기 때문이다(`02` 3.2).
8. `worker:knowledge_linker` 배치(`action`은 `track b <덱 이름>`)로 6에서 모은 후보의 `slide_hash`, `source_sha256`, `content_hash`를 지금 값으로, `invalidated`를 `false`로 패치한다(해시를 그대로 두면 다음 동기화가 다시 무효로 돌린다). 스탬프가 없는 후보는 건너뛰고, 자동 실행은 롤백 보류가 걸린 후보도 건너뛴다. 이어서 같은 `origin_detail`의 다른 배치로 지식 노트의 `track_b_status`와 `track_b_content_hash`를 패치한다. 지식 노트가 아직 없으면 동기화(5.5)처럼 노트 전체를 그 값으로 쓰고, 지식 노트에 보류가 걸려 있으면 자동 실행은 기록하지 않는다. 이 두 배치도 작업의 `origin`으로 쓰므로, 사람이 깨운 실행(`human_triggered`)은 보류가 걸린 후보와 지식 노트도 고치고 그 보류를 푼다(`02` 7.4). 1의 `disabled` 기록도 같은 길로 쓴다. 그래서 `track_b` 작업의 배치는 생성, 되살리기, 기록의 셋까지다. 모든 묶음이 `ok`면 `done`, 하나라도 `refused`·`truncated`·`invalid`·`error`면 `incomplete`이고 `track_b_incomplete` 알림을 올린다. `done`이면 그 덱의 알림을 `resolve()`한다. 자동으로는 다시 시도하지 않는다. 호출마다 비용이 들기 때문이다.

### 5.5 동기화: 60초 주기와 즉시 실행

1. 색인에서 `ppt_import` 노트와 `ppt_link_candidate` 노트를 읽는다. 덱의 입력 지문은 가져오기 노트의 `sha256`, 그 덱 후보들의 `(path, sha256)` 목록, 노트 집합의 세대 번호, 지식 노트의 `sha256`이다. 세대 번호는 연결기가 색인 구독에서 PPT 폴더(`{ppt_review}`, `{ppt_imports}`, `{ppt_knowledge}`) 밖의 `.md` 노트가 생기거나 지워질 때와 `{literature}`·`{concepts}` 아래 노트가 바뀔 때마다 올린다. 지문이 지난 주기와 같은 덱은 건너뛴다. 지문은 그 덱의 동기화가 바뀐 배치를 열지 않았고 보류 때문에 지식 노트를 건너뛰지 않았을 때만 기억하고, 덱 하나를 지정한 동기화는 지문과 상관없이 다시 계산한다. 같은 `source_path`를 주장하는 지식 노트가 여럿이면(사람이 복사한 경우) 정책의 `ppt_knowledge` 클래스 자리에 있는 노트, 이름이 `.knowledge.md`로 끝나는 노트, 경로순으로 앞선 노트 순서로 하나를 쓴다. 사람이 `ppt_knowledge` 밖으로 옮긴 노트가 유일한 노트면 그 쓰기는 정책에 거부되고(`default_deny`) 로그만 남는다. 이 경우의 알림 종류는 없다.
2. **무효화**: `decision: pending`인 후보의 `slide_hash`가 가져오기 노트의 `slide_hashes[slide_number - 1]`과 다르거나 그 슬라이드가 없으면 `invalidated: true`로, 같으면 `false`로 맞춘다. 슬라이드 텍스트가 바뀐 후보만 다시 검토 대상이 된다. 판정이 후보에 적힌 해시만 보므로 중간에 멈췄다 다시 해도 결과가 같다.
3. **적용 집합**을 만든다: Track A의 자동 연결(5.2의 해제 규칙 적용)과, `decision: approved`이고 `target_note`가 노트 하나로 해석되는 후보다. `pending`과 `rejected`는 넣지 않는다. 같은 `(slide_number, target_note)`에 자동 연결과 승인된 후보가 함께 있으면(해제했다가 다시 승인한 경우) 승인된 후보가 자동 연결을 대신해 연결 하나가 되고 `candidate_path`는 그 후보다. `approved`였다가 `rejected`가 된 후보는 이 단계에서 빠지므로 다음 주기에 연결이 풀린다. 파일을 지우지 않는다.
4. `approved` 후보의 `slide_hash`가 현재와 다르면 연결은 유지하고 `stale`로 표시한다. 승인은 사람의 결정이므로 워커가 뒤집지 않고, 지식 노트와 주간 점검에 "근거 슬라이드가 바뀜"으로 보인다.
5. `backend/core_templates/ppt_knowledge.knap.md`로 지식 노트를 렌더해 `write_generated()`로 쓴다. 연결이 하나도 없어도 노트는 둔다. 결과가 같으면 쓰이지 않는다. 연결기는 덱마다 마지막으로 쓴(또는 같다고 확인한) 지식 노트의 경로, 렌더한 텍스트의 SHA-256, 그 결과 파일의 SHA-256을 메모리에 기억한다. 지금 렌더한 텍스트와 디스크의 해시가 그 기록과 같고 고칠 `invalidated` 값이 없으면 배치를 열지 않는다(커밋도 Git 호출도 없다). 이 기록은 재시작하면 사라지므로 재시작 뒤 첫 동기화는 배치를 연다(바뀐 것이 없으면 커밋은 생기지 않는다). 동기화는 `agent`이므로 롤백 보류가 걸린 지식 노트는 렌더하지도 쓰지도 않고, 2의 무효화 패치는 후보마다 보류를 본다(`02` 7.4).
6. `decision` 값이 세 가지가 아니거나 frontmatter가 오류인 후보는 적용하지 않고 점검이 `candidate_invalid`로 보고한다. 앱이 읽을 수 없는 후보 파일(4.5의 마지막 항목과 같은 경우)도 같다.

승인 화면의 대기 목록, KPI, MCP의 `list_pending_candidates`는 `invalidated: true`인 후보를 기본으로 빼고 따로 센다. 사람이 지식 노트의 본문을 고쳤으면 덮어쓰지 않고 `generated_blocked` 알림을 올린다(`02` 4장).

### 5.6 PPT 지식 노트 형식

```markdown
---
type: ppt_knowledge
title: "[그룹미팅] 2026-11-25 발표"
import_note: "[[그룹미팅 2026-11-25 발표.import]]"
source_path: "apoE-FH/2026-11/[그룹미팅] 2026-11-25 발표.pptx"
source_sha256: "9c1e…(64자)"
content_hash: "3f9a…(64자)"
links:
  - "[[@chernyaeva2023apoe]]"
link_count: 1
track_b_status: "done"
track_b_content_hash: "3f9a…(64자)"
generated_by: "worker:knowledge_linker"
body_sha256: "…(64자)"
---
# 그룹미팅 2026-11-25 발표: 지식 연결

## Slide 01 → [[@chernyaeva2023apoe]]

- 근거 슬라이드: [[그룹미팅 2026-11-25 발표.import#Slide 01|Slide 01]]
- 근거 문장: `[[@chernyaeva2023apoe]] 결과와 비교`
- 연결 방식: explicit_link
- 원본 SHA256: `9c1e…(64자)`
```

- 연결 하나가 `##` 구역 하나이고 순서는 슬라이드 번호, 대상 이름, 연결 방식이다. 구역마다 근거 슬라이드, 근거 문장, 연결 방식, 원본 SHA256 네 줄이 있다. 승인된 후보에서 온 연결은 방식 뒤에 후보 노트 이름을 코드 스팬으로 붙이고, `stale`이면 `- 상태: 근거 슬라이드가 바뀜` 줄이 더 붙는다. 원본 SHA256은 후보의 `source_sha256`이고 자동 연결은 가져오기 노트의 값이다.
- `links`는 적용된 대상의 중복 없는 목록(이름순)이다. 그래프와 대상 노트의 역링크는 이 속성 링크에서 나온다. `link_count`는 `##` 구역의 수이므로 한 대상이 여러 슬라이드에 연결되면 `links`의 항목 수보다 크다. `track_b_status`는 `not_run`, `disabled`, `done`, `incomplete` 중 하나다. 파일 이름의 덱 이름은 가져오기 노트의 basename에서 `.import`를 뗀 것이다.

**테스트**: `test_track_a_explicit_link_unique_target_linked`, `test_track_a_ambiguous_or_missing_target_not_linked`, `test_track_a_doi_match_is_case_insensitive`, `test_track_a_short_title_not_matched`, `test_unlink_record_removes_auto_link_without_deleting_files`, `test_unlink_then_reapprove_yields_single_link`, `test_track_b_without_key_marks_disabled_and_calls_nothing`, `test_track_b_candidate_created_pending_by_llm_origin`, `test_track_b_rejected_candidate_not_recreated`, `test_track_b_refused_batch_raises_notification_and_marks_incomplete`, `test_candidate_file_contains_no_wikilink`, `test_sync_approved_candidate_appears_in_knowledge_note`, `test_sync_approved_then_rejected_removes_link_next_cycle`, `test_sync_changed_slide_invalidates_only_its_pending_candidates`, `test_sync_unchanged_inputs_writes_nothing_and_commits_nothing`, `test_sync_edited_knowledge_note_not_overwritten`, `test_forged_duplicate_decision_key_is_not_applied`, `test_bm25_finds_korean_term_with_particle`. Claude는 `04` 4장의 모의 전송 계층을 쓴다.

## 6. 볼트 점검기

### 6.1 계약

| 항목 | 내용 |
|---|---|
| 모듈 | `backend/workers/vault_auditor.py`의 `VaultAuditor.summary() -> AuditSummary`(쓰지 않는다. `05` 3.14의 KPI용), `run_audit(*, origin) -> AuditRunResult(path, written, summary, batch_ids)`, `is_due() -> bool`, `reports(limit=None) -> list[ReportListing]`(`05` 3.14의 보고서 목록) |
| 트리거 | 주간 예정(6.4), Overview의 "주간 점검 즉시 실행" 버튼(`05` 3.14) |
| 입력 | 색인(`notes`, `props`, `links` 뷰와 `Indexer.unresolved_links()`, `Indexer.raw_properties_of()`), 활성 프로파일, `PendingStore`, 코어가 만든 후보·지식 노트·가져오기 노트 파일(`knowledge_store`로 읽는다), 볼트 폴더 목록(NFD 이름과 심링크) |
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
| 끊긴 링크 | `Indexer.unresolved_links()`가 돌려주는 링크 가운데 모호하지 않은 것(`02` 9.3). frontmatter 링크(`kind`가 `property`)는 하나씩 나열하고, 본문 링크와 임베드는 건수와 앞 20건만 적는다. 모호한 링크는 건수만 적는다. 주간 점검 보고서에서 나간 링크는 끊긴 링크에도 모호한 링크에도 세지 않는다 | property는 warning, 그 밖은 info |
| 빈 원본 경로 | 분석 대상 엔티티에서 `data_path_field`가 빈 값(`01` 3.1의 판정, `⟦?⟧` 포함)인 노트. 값이 있지만 `resolve_external_path()`가 거부하는 노트는 그 코드와 함께 "원본 경로 오류"로 적는다 | warning |
| 고아 노트 | 활성 프로파일의 엔티티 타입이고, 해석된 나가는 링크가 없고, 들어오는 링크도 없는 노트. 주간 점검 보고서에서 온 링크와 자기 자신으로의 링크는 세지 않는다. 타입 없는 노트, 코어 타입, `.canvas`는 대상이 아니다 | info |
| 프로파일 점검 | 활성 프로파일의 `audit_checks`마다 구역 하나. 구역 제목은 그 `title`이고 행은 SQL의 `note`, `detail`이다 | 선언한 `severity` |
| 볼트 상태 | frontmatter 오류 노트, `type_mismatch` 값, `⟦?⟧` 값의 수. NFD 이름과 심링크의 수(`02` 1.1). 덮어쓰기가 막힌 생성 파일(`PendingStore`). `source_missing`·`slides_rendered: false`·형식이 깨진 가져오기 노트. `{attachments}/PPT_Imports`의 폴더 수와 총 바이트 | info |

- "수준" 열은 항목의 분류일 뿐이다. 보고서(본문과 frontmatter)와 `AuditSummary`는 수준을 표시하지 않고 수준으로 세지도 않는다. 프로파일 점검의 선언한 `severity`도 프로파일 검증만 거치는 분류이고, 보고서 모양이나 `profile_issues`에 영향이 없다. 예외는 계보 누락 하나다. 그 구역은 warning 행을 먼저, info 행을 나중에 나열하고(각각 노트 이름, 경로, 코드 순) `lineage_warnings`가 warning 행만 센다.
- **장비 이슈** 같은 분야별 점검은 코어의 고정 검사가 아니다. 프로파일의 `audit_checks`가 돌려준 행이 "프로파일 점검"에 그 `title`로 나온다(예: `01` 2.6의 복제본에 더한 `raw_run_of_retired_system`, 제목 "폐기한 계의 분석 대기 런"). 내장 `computational-sim`에는 `audit_checks`가 없어 이 구역이 나오지 않는다.
- `AuditSummary`의 필드는 보고서 frontmatter의 여덟 건수(`pending_analysis`부터 `profile_issues`까지, 6.3)와 같다. `lineage_warnings`는 계보 누락 가운데 warning인 것의 수(보고서의 "계보 누락" 구역 제목의 건수는 info까지 센 전체 수다), `broken_links`는 모호하지 않은 끊긴 링크 전체의 수, `data_path_issues`는 빈 경로와 경로 오류의 합, `profile_issues`는 프로파일 점검 행의 합이다.

### 6.3 보고서 형식

```markdown
---
type: weekly_audit
date: "2026-12-07"
profile: "my-sim"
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

- [[SIM-261112-02]] · md · `apoe-fh/ff14sb_clust5_4.csv`
```

- 보고서는 `backend/core_templates/weekly_audit.knap.md`를 렌더해 만든다. 점검기가 구역, 건수, 행을 계산해 변수로 넘기고 `check_rendered()`(2.1) 뒤 `write_generated()`로 쓴다.
- 구역은 6.2의 표 순서이고 제목에 건수를 적는다. 건수가 0인 구역도 제목과 "없음"을 적는다. 노트는 위키링크로, 경로와 값은 코드 스팬으로 적는다. 프로파일 점검의 구역 제목은 선언한 `title`이다(위 예라면 `## 폐기한 계의 분석 대기 런 (1)`).
- 구역마다 50건까지 나열하고 나머지는 마지막 항목 `- 외 N건`으로 적는다. 따로 세는 건수 줄(무효화된 후보, 본문 링크, 모호한 링크, 점검 SQL 오류 등)은 나열 행 앞에 온다. 보고서의 문구는 한국어로 고정한다. (검토 필요)
- 본문에 실행 시각을 넣지 않는다. 같은 날 다시 실행해 결과가 같으면 파일이 바뀌지 않는다. 같은 날짜의 파일이 있으면 `write_generated()`로 덮어쓴다. 사람이 본문을 고쳤으면 덮어쓰지 않고 `generated_blocked` 알림을 올린다. `agent` 실행은 롤백 보류가 걸린 보고서를 쓰지 않고 `written: false`로 끝난다. 템플릿 렌더가 실패하면 작업은 그 `KnapError` 코드로 `failed`다. 지난 보고서는 지우지 않는다.

### 6.4 실행 주기

- 60번째 틱(약 한 시간)마다, 그리고 기동 직후에(`Tick.checks_audit`) `is_due()`를 보고, 예정이면 `key`가 오늘 날짜인 `vault_audit` 작업을 `agent`, `priority` 1로 넣는다. 마지막 실행일은 볼트의 `type: weekly_audit` 노트의 `date` 중 가장 늦은 날이므로 컨테이너가 꺼져 있던 주는 다음 기동 때 보충된다. 보고서가 없거나 그 날이 오늘보다 7일 이상 전이면 실행한다. (검토 필요)
- 버튼은 날짜와 무관하게 실행한다(`audit_job(date)`, `human_triggered`, `priority` 0). 보고서를 실제로 썼을 때만 `audit_ready` 알림(info, `params`는 `{path, date}`, 지문은 새 파일의 SHA-256)을 올린다. 결과가 같아 쓰지 않았거나 덮어쓰기가 막혔으면 올리지 않는다.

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
| URL 검사 | `bad_input` | 2,048자 이하, 공백·제어 문자 없음, 스킴은 `http`·`https`, 호스트 있음, 사용자 정보(`user:pw@`) 없음. 호스트 이름은 ASCII여도 IDNA로 바꿔 본다. 해석할 수 없는 URL(대괄호 안이 IP 주소가 아님, 잘못된 포트, 빈 이름 조각이나 63자를 넘는 조각, 짝 없는 서로게이트 등)은 `bad_input`("the URL is not valid")이다 |
| 호스트 이름 | `blocked_address` | `localhost`, `*.localhost`, `*.local`, `*.internal`(`host.docker.internal` 포함)은 조회 전에 거부한다 |
| 주소 조회 | `blocked_address`, 조회 실패(조회기의 `UnicodeError` 포함)는 `fetch_failed` | `getaddrinfo()`가 돌려준 모든 주소가 공개 주소여야 한다. 하나라도 아래 대역이면 거부한다. IPv4-mapped IPv6는 IPv4로 풀어 본다 |
| 접속 | `fetch_failed` | 검증한 첫 주소로 소켓을 연다. TLS의 SNI와 인증서 검증, `Host` 헤더에는 원래 호스트 이름을 쓴다. 다시 조회하지 않는다(DNS rebinding 방지) |
| 리다이렉트 | `fetch_failed`, 그 밖은 각 단계의 코드 | 자동으로 따라가지 않는다. `Location`을 현재 주소 기준으로 풀어 위 단계를 처음부터 다시 적용한다. 5회까지다. 해석할 수 없는 `Location`은 페이지의 잘못이므로 `fetch_failed`("the page redirects to an invalid URL")이고, 해석은 되지만 규칙에 걸리는 주소는 그 단계의 코드(예: `file://`이면 `bad_input`, 사설 주소면 `blocked_address`)다 |
| 응답 | `http_error`(`status` 포함), `not_html` | 2xx만 받는다. `Content-Type`은 `text/html` 또는 `application/xhtml+xml`이어야 한다 |
| 한도 | `timeout`, `too_large` | `fetch_html()` 한 번에 전체 20초(모든 홉의 접속, 요청, 응답과 본문 포함. 주소 조회는 이 시간에 들지 않는다), 압축을 푼 본문 5 MiB. 읽는 도중에 넘으면 끊는다 (검토 필요) |

- 거부 대역: `0.0.0.0/8`, `10.0.0.0/8`, `100.64.0.0/10`, `127.0.0.0/8`, `169.254.0.0/16`, `172.16.0.0/12`, `192.0.0.0/24`, `192.0.2.0/24`, `192.168.0.0/16`, `198.18.0.0/15`, `198.51.100.0/24`, `203.0.113.0/24`, `224.0.0.0/4`, `240.0.0.0/4`, `::/128`, `::1/128`, `64:ff9b::/96`, `2001:db8::/32`, `fc00::/7`, `fe80::/10`, `ff00::/8`. 목록을 코드 상수로 둔다. `ipaddress.is_global`은 멀티캐스트와 NAT64 대역을 공개로 보기 때문에 쓰지 않는다.
- 보내는 헤더는 `User-Agent: Mozilla/5.0 (compatible; LabSecondBrain/1.0)`, `Accept: text/html,application/xhtml+xml`, `Accept-Language: ko,en;q=0.8`, `Accept-Encoding: gzip`뿐이다. 쿠키, 인증, `Referer`를 보내지 않고 프록시 환경 변수를 따르지 않는다. 사설 주소 허용 설정은 v1에 없다. 테스트만 생성자 인자 `allow_private=True`로 루프백 서버를 쓴다. 이 인자가 풀어 주는 것은 루프백 대역(`127.0.0.0/8`, `::1/128`)뿐이다.

### 7.3 브리지 프로토콜

`node backend/node_tools/clip-bridge.mjs --base-url=<최종 URL> --content-type=<응답의 Content-Type> --max-bytes=5242880`. 표준 입력은 응답 본문 바이트이고 표준 출력은 JSON 객체 하나와 줄바꿈이다. 성공이면 `{"ok": true, url, title, author, published, description, site, domain, language, wordCount, contentMarkdown, metaTags: [{name, property, content}]}`, 실패면 `{"ok": false, "error": {code, message}}`다.

- 브리지는 `linkedom`의 `parseHTML()`로 문서를 만들고 `Defuddle(document, url, {separateMarkdown: true, useAsync: false, fetch: <항상 예외>})`를 부른다. 제3자 API로 나가는 요청이 없다. 문자 집합은 `--content-type`의 charset, `<meta charset>`, UTF-8 순서로 정한다. `console.log`는 표준 오류로 돌린다.
- 없는 메타데이터는 `null`이 아니라 빈 문자열이다. 정리된 HTML(`content`)과 `schemaOrgData`는 출력하지 않는다.
- 종료 코드는 0(성공), 2(`bad_input`), 7(`too_large`), 9(`no_content`: 단어가 0개이고 이미지·수식도 없음), 1(`internal`)이다. Python은 JSON을 먼저 읽고, JSON이 없으면 `internal`로 본다. 표준 출력은 첫 줄바꿈(`\n`)에서만 자른다. `JSON.stringify`는 U+2028, U+2029, U+0085를 이스케이프하지 않고 문자열 안에 그대로 두므로, 이 문자들은 줄 끝으로 보지 않는다. `ClipError.code`는 가드의 `bad_input`, `blocked_address`, `fetch_failed`, `http_error`, `not_html`, `too_large`, `timeout`과 브리지의 `no_content`, `internal`, 그리고 `bridge_unavailable`(`Capabilities.clip_bridge`가 거짓)이다. 브리지의 `bad_input`은 `internal`로, 브리지의 시간 초과는 `timeout`으로 낸다. HTTP 상태는 `05` 3.5가 정한다.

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
| `arxiv_id`, `pdf_url` | str \| None | `citation_arxiv_id`, `citation_pdf_url`(절대 주소로 바꾼다. 해석할 수 없거나 `http`·`https`가 아니면 버린다) |
| `description`, `language`, `word_count` | str, str, int | 브리지 값 |
| `markdown`, `math_count` | str, int | `contentMarkdown`과 그 안의 `$…$`·`$$…$$` 수 |
| `warnings` | list[str] | `no_authors`, `no_date`, `no_doi`, `short_content`(100단어 미만), `arxiv_abstract_only` |

- **한 줄로 만들기와 길이 한도**: 메타데이터 문자열은 공백이 아닌 제어 문자와 짝 없는 서로게이트를 지우고, 모든 공백 연속(탭, 줄바꿈, U+0085, U+2028, U+2029 포함)을 공백 하나로 줄인다. 그 뒤 `title`은 300자, `site`와 `venue`는 200자, 저자 이름은 하나에 200자, 저자는 500명, `description`은 1,000자에서 자르고, 자른 값은 마지막 글자가 `…`이다(한도에 `…`도 센다). `doi`는 자르지 않는다. 300자를 넘는 DOI는 다른 작품을 가리키게 되므로 버리고 다음 출처를 본다. 사람이 저장할 때 준 `overrides` 값(7.5)은 한 줄로만 만들고 자르지 않는다.
- **arXiv**: `arxiv.org`의 `/abs/<id>`, `/pdf/<id>`(`.pdf` 포함), `/html/<id>`는 메타데이터를 `https://arxiv.org/abs/<id>`에서, 본문을 `https://arxiv.org/html/<id>`에서 가져온다. 초록 페이지에는 본문이, HTML 페이지에는 메타데이터가 없기 때문이다. HTML 판이 없으면(2xx가 아님) 초록 페이지의 본문을 쓰고 `arxiv_abstract_only`를 경고한다. 두 요청 모두 7.2를 거치고 각각 20초 한도를 가지므로 미리보기 하나가 가져오기에 최대 40초를 쓴다. (검토 필요)
- **PDF**: 응답이 `application/pdf`인 그 밖의 주소는 `not_html`과 `detail: "pdf"`로 거부한다. PDF 본문 추출은 v1에 없다. 화면은 논문의 초록 페이지 주소를 넣으라고 안내한다.

### 7.5 미리보기와 저장

1. `preview(url)`: 가져오고 파싱해 `ClipPreview{clip_id, expires_at, result: ClipResult, suggested_target, citekey, citekey_conflict, suggested_name, name_conflict}`를 돌려준다. 볼트에 쓰지 않는다. `suggested_target`은 `doi`나 `arxiv_id`가 있으면 `literature`, 아니면 `inbox`다. 화면이 보여 주는 저자 누락, 날짜 없음, 수식 수, 단어 수가 수식이나 짧은 목록이 조용히 빠진 것을 사람이 잡을 수 있는 유일한 지점이다. 결과는 메모리에 20건, 15분 동안 둔다. (검토 필요)
   - 미리보기는 색인 준비를 기다리지 않는다. 볼트가 아직 열리지 않았으면(`VaultWriter` 없음) citekey와 이름이 겹치는지 보지 않고 둘 다 겹치지 않은 것으로 낸다. 문헌을 선언한 프로파일이 없으면 `citekey`는 `null`, `citekey_conflict`는 거짓이다.
   - `citekey_conflict`는 쓸 수 있는 키가 없을 때만 참이고 그때 `citekey`는 `null`이다. 만든 키가 `pattern`에 맞지 않거나, 접미사 `a`부터 `z`까지 붙여도 모두 다른 자료가 쓰고 있는 경우다. 접미사를 붙여 찾은 키는 충돌이 아니다.
2. `save(clip_id, request)`: `request`는 `{target: "literature" | "inbox", overrides: {title, authors, year, venue, doi, citekey, name}}`이고 `overrides`의 키는 모두 선택이다. `clip_id`가 만료됐으면 `clip_expired`다. 다시 가져오지 않는다. 볼트가 열리지 않았거나, `literature`인데 문헌을 선언한 프로파일이 없거나, `inbox`인데 `inbox` 역할 폴더가 어느 프로파일에도 없으면 `param_invalid`(`field: "target"`)다.
3. **citekey**는 `01` 8.3의 규칙으로 정한다. `{author}`는 `authors[0]`의 성(쉼표가 있으면 그 앞, 없으면 마지막 단어. 없으면 `anon`), `{year}`는 `year`(없으면 `nd`), `{word}`는 `title`에서 `a`, `an`, `the`, `on`, `of`, `in`, `for`, `and`, `to`를 건너뛴 첫 낱말이다. 각 값은 NFKD로 풀어 결합 문자를 떼고 소문자 `[a-z0-9]`만 남긴다. 같은 키의 노트가 다른 자료인지는 DOI(소문자)로, 없으면 주소(스킴과 호스트를 소문자로, 조각과 끝의 `/` 제거)로 본다. 기존 노트의 `url`을 해석할 수 없으면 다른 자료로 본다. 다른 자료면 `a`부터 `z`까지 접미사를 붙여 본다. 저장 때 쓸 수 있는 키가 없으면, 모두 다른 자료가 썼으면 `name_conflict`, 패턴에 맞지 않으면 `name_pattern_mismatch`(`field: "citekey"`)다. 사람이 `overrides.citekey`를 주면 `pattern`만 검사한다(`name_pattern_mismatch`).
4. **문헌으로 저장**: `ProfileRegistry.literature()`의 `import_entity` 템플릿을 렌더한다. 필드는 `citekey`, `title`, `authors`, `year`, `venue`, `doi`, `url`(= `source_url`), `status: imported`이고 빈 필수 필드는 `fill_required()`가 채운다. 템플릿에는 예약 변수 `clip_markdown`, `clip_description`, `clip_published`, `clip_arxiv_id`, `clip_pdf_url`을 더 넘긴다(`01` 3.1, 일괄 가져오기에서는 빈 값이다). 본문은 템플릿의 `## 본문` 아래에 들어간다. `write_generated()`로 쓰므로 같은 자료를 다시 클립하면 본문이 그대로일 때만 덮어쓰고(`status`는 사람 소유 키라 유지된다, `02` 3.3의 `human_owned_keys`), 사람이 고쳤으면 `generated_file_edited`다. 승격은 사람만 한다.
5. **인박스로 저장**: `backend/core_templates/web_clip.knap.md`를 렌더해 `{inbox}/<safe_filename(제목)>.md`로 배타 생성한다. 이름이 겹치면 `name_conflict`이고 사람이 `overrides.name`으로 고친다.

```markdown
---
type: web_clip
title: "Block Averaging for Error Estimates in MD"
url: "https://example.org/notes/md-block-averaging"
authors:
  - "Minsu Kim"
published: "2024-03-15"
site: "Example Lab Notes"
clipped: "2026-12-06"
generated_by: "worker:web_clipper"
---
# Block Averaging for Error Estimates in MD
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
               action: NotificationAction | None = None) -> Notification | None: ...   # 수준은 8.2의 표가 type으로 정한다. 닫힌(dismissed) 같은 키가 있으면 None
    def list(self, *, state: str = "open", limit: int = 100, before: str | None = None) -> list[Notification]: ...   # 최신순, limit은 500까지
    def open_count(self) -> int: ...                                    # 05 3.1의 Status.open_notifications
    def confirm(self, notification_id: str, *, if_match: str | None = None) -> ConfirmResult: ...   # (executed: bool, job_id, reason)
    def dismiss(self, notification_id: str) -> Notification: ...
    def resolve(self, type: str, path: str | None) -> int: ...          # 원인이 사라졌을 때 올린 쪽이 부른다
    def resolve_param(self, type: str, key: str, value: str) -> int: ...   # params[key]가 value인 열린 행을 닫는다(path 없는 종류)
    def subscribe(self, callback: Callable[[NotificationEvent], None]) -> Callable[[], None]: ...
    def set_job_submitter(self, submitter: JobSubmitter | None) -> None: ...   # 확인 후 실행을 큐에 넣는 쪽(WorkerSupervisor.submit)
    def set_action_check(self, action_kind: str, check: ActionCheck | None) -> None: ...   # 워커의 사전 판정
    def job_finished(self, job_id: str, state: str) -> None: ...        # 작업이 끝나면 불린다(backend/main.py가 JobService 구독으로 잇는다)
```

- `state`는 `open`, `resolved`, `dismissed`, `all`이다. `before`는 앞 페이지 마지막 행의 `id`다. `app.sqlite`가 아직 없으면 `open_count()`, `resolve()`, `resolve_param()`은 0을 돌려준다.

- `notifications` 표의 열은 `id`(uuid4 hex), `type`, `severity`, `state`, `path`, `params_json`, `action_json`, `dedupe_key`, `count`, `created_at`, `updated_at`, `closed_at`(`now_local()`의 ISO 8601)이다. `state`는 `open`, `resolved`(원인이 사라졌거나 확인 후 실행이 성공함), `dismissed`(사람이 닫음)다.
- `params`는 문구에 넣을 값(코드, 건수, 이름)이다. 문구는 `06`의 메시지 객체가 `type`으로 고르고 백엔드는 문장을 만들지 않는다. `action_json`은 확인 후 실행할 동작 `{kind, key, args}`이고 서버가 알림을 만들 때 정한다. `kind`는 8.2의 표가 `type`으로 정하고, `key`는 올린 쪽이 주지 않으면 알림의 `path`, `args`에는 면제 조건(`waive`)이나 `pending_id`가 들어간다. 클라이언트 입력으로 바꿀 수 없다.
- **중복 제거**: `dedupe_key`는 `type`, `path`, `fingerprint`를 줄바꿈으로 이은 문자열의 SHA-256이다. 같은 키의 행이 `open`이면 `count`를 올리고 `params`와 `action_json`을 새 값으로 바꾸고, `dismissed`면 아무것도 하지 않고, `resolved`면 새 행을 만든다. `fingerprint`는 원인의 지문이다. 60초 틱이 같은 확인 요청을 매분 쌓지 않고, 사람이 닫은 알림은 원인이 바뀔 때까지 다시 오지 않는다. 지문은 종류마다 8.2의 표가 정한다. 분석기 스캔의 노트 알림 네 가지(`analysis_needs_path`, `analysis_missing_conditions`, `analysis_overwrite`, `analysis_path_invalid`)는 노트 해시가 아니라 원인 자체, 곧 `params`의 정렬된 JSON(경로 경고는 원본 경로 값까지)이 지문이다. 그래서 사람이 노트 본문을 고쳐 저장해도 닫은 알림이 돌아오지 않는다. 스캔은 한 번에 이 네 종류의 열린 행을 페이지로 읽어(`list()`) 노트와 원인마다 열린 행을 하나만 둔다. 원인이 같은 열린 행은 다시 올리지 않아 `count`도 오르지 않고, 원인이 바뀌면 이전 행을 닫고 새로 올린다. 스캔이 끝나면 대기 목록에서 빠진 노트(처리됨, 삭제, 타입 변경, 다른 프로파일)의 행을 닫는다. `analysis_failed`는 스캔이 닫지 않는다. `analysis` 블록이 없는 프로파일이나 활성 프로파일 없음으로 바뀌면 `on_profile_changed`가 이 네 종류의 행과 `analysis_failed`, `plugin_untrusted`를 모두 닫는다(1.3).
- 닫힌 지 30일이 지난 행은 기동할 때 지운다. (검토 필요)

### 8.2 종류와 동작

| `type` | 수준 | 올리는 곳과 조건 | 확인 후 실행(`action.kind`) |
|---|---|---|---|
| `analysis_needs_path` | warning | 분석기: 원본 경로가 빈 값(`params.field`) | `analyze`(다시 판정하고 경로가 있으면 실행) |
| `analysis_missing_conditions` | warning | 분석기: 필수 필드가 빈 값(`params.fields`) | `analyze`, `waive: ["missing_conditions"]` |
| `analysis_overwrite` | warning | 분석기: 처리된 노트 또는 값이 있는 출력 필드(`params.fields`) | `analyze`, `waive: ["overwrite"]` |
| `analysis_path_invalid` | warning | 분석기: 절대 경로, 루트 밖, 파일 없음(`params.code`, `params.field`) | 없음 |
| `analysis_failed` | error | 분석기: 플러그인 예외, 시간 초과, 규격 밖 결과(`params.code`, `params.plugin_id`). 지문은 노트 해시, 원본 서명, 플러그인 해시를 `:`로 이은 것이다 | `analyze`(다시 시도) |
| `plugin_untrusted` | warning | 분석기: 신뢰 확인 전이거나 무효가 된 플러그인(`01` 11장). `path` 없이 `params.profile_id`로 올리고 지문은 플러그인 파일 해시의 목록이다 | 없음(설정 화면에서 확인) |
| `ppt_failed` | error | 수집기: 손상, 암호, 한도 초과, 추출 예외, 복사 실패, 관문의 포기, 정책이 거부한 쓰기(`params.code`, `params.source_path`). `code`는 4.2의 덱 코드, `incomplete_or_corrupt`, 또는 정책 거부 코드(예: `default_deny`)다. `path` 없이 올리고 지문은 `source_path`와 `source_sha256`(없으면 `<크기>:<mtime_ns>`)이다 | `ppt_import`(그 파일을 다시 시도) |
| `ppt_render_failed` | warning | 수집기: 렌더링 실패 또는 시간 초과(`params.code`, `params.source_path`). `path`는 가져오기 노트, 지문은 `content_hash`다 | `ppt_import` |
| `ppt_watch_unavailable` | warning | 수집기: 감시 폴더를 읽을 수 없음(`params.reason`) | 없음 |
| `track_b_incomplete` | warning | 지식 연결기: `refused`, `truncated`, `invalid`, `error`인 묶음(`04` 2.3). `params`는 `{source_path, deck}`, `path`는 가져오기 노트, 지문은 `content_hash`다 | `track_b`(그 덱을 다시 실행) |
| `generated_blocked` | warning | `VaultWriter`: 사람이 고친 생성 파일의 덮어쓰기가 막힘(`02` 4장). `params.pending_id`, 지문은 새 내용의 `new_sha256` | `adopt_pending`("새 것 채택") |
| `writes_suspended`, `snapshot_failed`, `batch_commit_failed` | error | `VaultWriter`와 `GitSnapshotManager`(`02` 6.2, 7.5). `params.reason`이 지문이다. `writes_suspended`의 `reason`은 `vault_<상태>`, `policy_error`, `audit_degraded`, `git_<상태>` 중 하나다 | 없음 |
| `profile_invalid` | warning | `AppContext.report_profile_problems()`: 검증에 실패한 프로파일마다 하나(내장, 사용자 모두, `01` 1.2). `path`는 없고 `params`는 `{profile_id, source: "builtin" \| "user", codes}`(`codes`는 정렬한 중복 없는 오류 코드), 지문은 `params`의 정렬된 JSON이다 | 없음 |
| `audit_ready` | info | 점검기: 보고서를 썼다(`params`는 `{path, date}`) | 없음(보고서 열기) |

`NOTIFICATION_KINDS`가 이 16가지 `type`의 수준과 `action.kind`를 정하고, 표에 없는 `type`이나 표와 다른 `action.kind`로 올리면 `ValueError`다.

- **확인 후 실행**: `confirm(id)`는 저장된 `action_json`의 작업을 `human_triggered`, `priority` 0으로 큐에 넣고 `args`를 `Job.payload`로 넘긴다. 그 `kind`에 워커가 `set_action_check()`로 등록한 사전 판정이 있으면(현재 `analyze`의 `precheck_action()`) 먼저 부른다. 면제할 수 없는 조건이 남아 있으면 넣지 않고 알림은 `open`으로 남으며 `ConfirmResult.reason`에 이유를 담는다. 작업을 넣을 곳이 없거나(`set_job_submitter()` 전) 큐가 받지 않으면 `reason`은 `workers_unavailable`이다. 작업이 `succeeded`로 끝나면 `job_finished()`가 알림을 `resolved`로 닫는다. `failed`나 `suspended`로 끝나면 알림은 `open`으로 남고, 사람은 원인을 고친 뒤 같은 알림을 다시 확인할 수 있다. `action_json`이 없는 알림은 `no_action`, `open`이 아닌 알림은 `notification_closed`다.
- 원인이 사라지면 올린 쪽이 `resolve(type, path)`로 닫는다. `path` 없이 올리고 원인을 `params`에 담는 종류는 `resolve_param(type, key, value)`로 닫는다. 수집기는 덱의 가져오기가 4.2의 9를 거부 없이 마치거나 4.2의 2(같은 바이트)나 4(같은 `content_hash`)에서 바뀐 것 없이 끝나면 `resolve_param("ppt_failed", "source_path", <그 덱>)`으로 그 덱의 `ppt_failed`만 닫는다(`PptWatcher._remember_good`). 분석기는 1.3의 경우에 자기 알림을 `resolve(type, path)`와 `resolve("plugin_untrusted", None)`으로 닫는다. `profile_invalid`는 기동할 때, 볼트 편입 뒤, `apply_profile_change()`마다 `report_profile_problems()`가 프로파일 목록과 맞춘다. 같은 오류로 열린 행은 다시 올리지 않고, 프로파일이 유효해졌거나 없어졌거나 오류가 바뀌면 `resolve_param("profile_invalid", "profile_id", …)`로 닫는다(오류가 바뀌었으면 새로 올린다). 알림 서비스가 없거나 `vault.yaml`이 없으면 아무것도 하지 않는다.
- Git 쪽 세 알림은 원인이 실제로 사라졌을 때 닫는다. `writes_suspended`는 사람이 아닌 배치가 중단 이유 없이 열릴 때와 감독자의 회복 틱(1.2)에서 닫는다. 사람의 배치는 Git, 감사 로그, 정책을 보지 않으므로 이 알림을 닫지 않는다. `snapshot_failed`는 배치의 첫 `[agent-snapshot]`이 성공했을 때와 롤백이 성공했을 때(롤백도 스냅샷을 찍는다) 닫는다. `batch_commit_failed`는 배치나 롤백이 실제 커밋을 만들었을 때만 닫는다. Git이 제외하는 첨부만 쓴 배치는 커밋이 없으므로 아무것도 증명하지 않는다. Git 상태가 `ok`라는 것만으로는 커밋이 된다는 보장이 없으므로 상태 `ok`로는 닫지 않는다.
- 볼트에 앱이 읽을 수 없는 파일(예: 권한 000)이 있으면 `[agent-snapshot]`의 `git add`가 실패하므로, 사람이 그 파일을 고칠 때까지 사람이 아닌 배치는 모두 스냅샷에서 거부되고(작업은 `suspended`, 코드 `snapshot_failed`, 1.2) `snapshot_failed` 알림이 열린 채 남는다. 이것이 정한 동작이다. 스냅샷에서 그 파일을 조용히 빼지 않고, 실패를 보이게 두어 사람이 고치게 한다.
- `generated_blocked`만 다르다. "새 것 채택"은 `WriteBatch.adopt_pending(pending_id, if_match=…)`(`human_edit`, `api:pending.adopt`)를 그 자리에서 실행하고, 화면이 차이를 보여 준 뒤 현재 파일의 해시를 `if_match`로 보낸다. 이 알림의 "닫기"는 `PendingStore.dismiss()`까지 부른다("내 것 유지").
- **닫기**: `dismiss(id)`는 상태만 `dismissed`로 바꾸고 그 알림을 돌려준다. 이미 닫힌 알림은 바꾸지 않고 그대로 돌려준다. 노트와 대기 내용은 그대로다.
- 확인 요청 세 가지(`analysis_needs_path`, `analysis_missing_conditions`, `analysis_overwrite`)가 D-18의 "자동 실행을 멈추고 확인을 받는" 경우의 전부다.

### 8.3 응답 형태와 WebSocket 전달

- `Notification`은 `{id, type, severity, state, path, params, actions, count, created_at, updated_at}`다. `actions`는 `action_json`이 있으면 `["confirm", "dismiss"]`, 없으면 `["dismiss"]`이고 `action_json`의 내용은 클라이언트에 보내지 않는다.
- `subscribe()`의 이벤트는 셋이고 `05` 4장이 그대로 내보낸다. `notification.created`는 새 `open` 행(`data`는 `Notification`), `notification.updated`는 `params` 변경과 `count` 증가(같은 행은 60초에 한 번까지, `data`는 `Notification`), `notification.closed`는 `resolved`나 `dismissed`(`data`는 `{id, state}`)다.
- WebSocket은 전달 보장이 없다. 화면은 연결할 때와 다시 연결할 때 `list()`로 열린 알림 전체를 받고, 이벤트는 그 뒤의 차이로만 쓴다.

**테스트**: `test_same_fingerprint_open_notification_not_duplicated`, `test_dismissed_notification_stays_silent_until_fingerprint_changes`, `test_confirm_runs_stored_action_as_human_triggered`, `test_confirm_ignores_client_supplied_action`, `test_confirm_unwaivable_condition_keeps_notification_open`, `test_adopt_pending_requires_if_match`, `test_resolve_closes_notification_when_cause_gone`, `test_subscriber_receives_created_and_closed_events`, `test_state_wipe_reraises_open_conditions_on_next_tick`.

## 부록: 구현 반영 기록

승인된 설계와 구현이 다른 곳을 이 문서에 반영한 목록이다. 본문은 지금 동작만 적고, 무엇이 바뀌었는지는 여기에만 적는다.

| 절 | 바뀐 내용 | 이유 |
|---|---|---|
| 1.1 | 서비스 설치·기동 순서(알림부터 MCP까지)와 MCP가 워커보다 먼저 멈춤 | `backend/main.py`의 설치 순서와 `_ServiceRunner` |
| 1.1 | `register()`, `request_tick()`, `on_profile_changed(profile_id: str \| None = None)`, `submit()`의 예외, `last_error`가 코드임 | `supervisor.py`의 공개 API |
| 1.1 | `BaseWorker`, `JobContext`, `Tick`과 `checks_audit` | 워커 계약 |
| 1.1 | 사람의 작업이 큐의 같은 주기 작업을 대신함 | `submit()`의 중복 처리 |
| 1.1 | 워커 조건 재확인 1초, `paused` 중 밀린 틱 실행, `worker_disabled` | `RECHECK_INTERVAL_S`와 실행 루프 |
| 1.1 | 작업 기록이 메모리 200건, 색인 구독 작업도 기록됨, `payload`의 쓰임 | `jobs.py`의 `HISTORY_LIMIT`과 알림 확인 연결 |
| 1.1 | `ppt_rescan`을 틱도 넣음, `queued`의 뜻 | `PptWatcher.on_tick()`과 `rescan()` |
| 1.1 | `track_b`의 `batch_ids`가 셋까지, `error`의 코드 대응(`job_failed`, `internal`, `snapshot_failed`) | `_outcome_of_error()`와 `JobService` |
| 1.2 | 사람이 바꾼 경로의 추가 `[agent-snapshot]`, `track_b` 배치 셋 | `02` 6.2의 스냅샷 규칙과 지식 연결기의 배치 |
| 1.2 | 쓰기 중단 때 큐의 주기 작업을 버리고 주기 `submit()`이 `suspended` 핸들을 돌려줌 | 감독자의 중단 처리 |
| 1.3 | 종료 시 그 작업 스레드의 도구 그룹만 끝냄, 남은 배치를 기다리는 마지막 커밋, `index.lock` | `stop_runner()`와 `end_tool_process_groups()` |
| 1.3 | 프로파일 전환 때 틱 번호 초기화와 즉시 틱 요청, 분석기 실패 기억 삭제 | `on_profile_changed()` |
| 1.4 | 프로세스 그룹 기록과 `end_tool_process_groups()` | `proc.py` |
| 1.4 | 플러그인 argv의 `-B`, `ToolCapabilities` 이름, `clip-bridge.mjs` 조건, 이유 코드, `Capabilities.tools` | `measurement_analyzer.py`의 실행과 `app_context.py`의 도구 확인 |
| 2.1 | 첫 호출 때 한 번 하는 버전 확인, `core_template_path()` | `knap_runner.py` |
| 2.1 | 오류 분류의 우선순위, `KnapOutputError`의 `reason`·`key`, `parse_note()` 사용 | `_failure()`와 `check_rendered()` |
| 2.3 | 정책 시험 경로, `entity` 요구와 `param_invalid`, 활성 프로파일 밖 엔티티, `size_limit`·`validation_error`와 `details` | `batch_import.py`의 업로드 검사 |
| 2.3 | CSL-JSON의 `literal`·`issued.raw`, BibTeX 중괄호 규칙과 매크로 미확장 | `batch_import.py`와 `bibtex.py`의 파싱 |
| 2.3 | `bad_datetime`, `raw_not_found` 경고, 변환 실패 기본 코드 | 셀 변환 코드 |
| 2.3 | `citekey_suffixed` 경고 | 문헌 행의 citekey 처리 |
| 2.3 | `out-<시도 번호>/` 폴더, `render_output_invalid` 행 오류 | 스테이징 렌더 |
| 2.3 | 확정의 `action`, `skipped`의 구성과 순서, `sequence_exhausted`, 확정 뒤 미리보기 삭제 | `commit()` |
| 3.1 | `scan(submit)`, `analyze()`의 `job_id`와 반환값, 스캔 트리거의 조건과 우선순위 | `MeasurementAnalyzer`의 공개 API와 `on_tick()`·`on_index_change()` |
| 3.2 | 재판정의 `confirmation_required`, 알림 확인의 사전 판정 | `_check_runnable()`과 `precheck_action()` |
| 3.2 | 신뢰 목록에 없는 플러그인 파일, 실패 기억이 메모리에만 있음, mtime 기준 10초 규칙 | `blocked_reason()`과 `_failures` |
| 3.3 | `request.json`의 키, 작업 폴더 삭제 | `PluginRequest`와 `analyze()` |
| 3.3 | 소스 전용 import, 해시 확인, 종료 코드 2·4, `log.txt`와 `/dev/null` | `plugin_runner.py` |
| 3.3 | 추가 환경의 `PYTHONDONTWRITEBYTECODE`, `PYTHONPATH` | `launch_plugin()` |
| 3.3 | 실패 코드와 `failed`·`rejected` 구분, `stale`의 빈 `batch_id` | `_run_child()`, `_finish()`, `_write()` |
| 3.3 | 폴더의 `data_signature` | `data_signature()` |
| 3.3 | `patch_keys_invalid`, 알림 없는 실패, 작업 상태 대응, 성공 때 알림 해소 | `_write()`, `run()`, `_record_written()` |
| 4.1 | `rescan()`·`import_file()`의 인자, 모듈 구성 | `ppt_watcher.py`와 보조 모듈 |
| 4.1 | 점 폴더·심링크 폴더 제외, 포기 시간의 기준, 출처 병합과 우선순위, 캐시의 `error_code` | `ppt_gate.py` |
| 4.2 | `source_changed` 결과, 같은 바이트의 재시도·보류 조건, `ppt_failed` 코드 | `_ImportRun.run()`과 `ppt_deck.py` |
| 4.2 | `render_unavailable`(알림 없음), 기존 노트의 이름·`project`·`target` 유지, `fill_required()`, `name_conflict` | `_ImportRun`의 6~9단계 |
| 4.2 | 후속 작업의 조건과 `origin`·`priority` 상속 | `_after_write()`와 `_follow_up()` |
| 4.3 | PNG 번호가 정확히 1..N이어야 함, `render_error` 값 목록 | `ppt_render.py` |
| 4.5 | `ImportNote`의 `deck_name`과 튜플, 계산 값, 변수·기대값 함수, 스탬프, 펜스 밖 제목 | `ppt_format.py` |
| 4.6 | 막힌 덮어쓰기의 결과와 캐시, `source_missing` 양방향 패치와 보류, 감시 폴더 이유와 해소, 캐시된 실패, 렌더 알림 해소 | `ppt_watcher.py` |
| 5.1 | `unlink()`, 보조 모듈, 동기화와 Track B의 `action`, 결과와 오류 코드 | `knowledge_linker.py` |
| 5.2 | 임베드 제외, 모호한 대상을 세지 않음, 슬라이드당 대상 하나와 방법 순서 | `knowledge_track_a.py` |
| 5.2 | 해제 기록의 `confidence: null`, `deck_not_found`·`auto_link_not_found` | `unlink()` |
| 5.3 | `decision`의 따옴표 표기, `evidence_sentence`의 위키링크가 속성 링크가 됨 | 후보 템플릿, frontmatter 패치, 색인의 속성 링크 추출 |
| 5.3 | 슬라이드 이미지 경로, `candidate_name()`·`read_candidate()`와 `candidate_invalid` | `api/attachments.py`와 `ppt_format.py` |
| 5.4 | `disabled`일 때 해시 유지와 결과, `deck_not_found` | `run_track_b()`와 `_record_track_b()` |
| 5.4 | 한 글자 연속, IDF 식, 질의 토큰 한 번 | `bm25.py` |
| 5.4 | 요약의 출처 | `knowledge_track_b.py` |
| 5.4 | 생성·되살리기·기록 배치 셋과 `action`, 건너뛰는 후보, 알림 해소 | `_store_answers()`, `_revive()`, `_record_track_b()`, `_notify_track_b()` |
| 5.5 | 지문의 지식 노트 해시, 세대 번호의 조건, 지문 기억 조건 | `sync()`, `_fingerprint()`, `_on_index_change()` |
| 5.5 | 승인 후보가 자동 연결을 대신함 | `_applied()` |
| 5.6 | `link_count`가 구역 수 | `KnowledgeNote.link_count` |
| 6.1 | `run_audit()`, `reports()`, 입력 목록 | `vault_auditor.py`의 공개 API와 읽는 곳 |
| 6.2 | 보고서의 링크를 끊긴·모호한 링크에서 뺌, 자기 링크, 계보 구역 건수 | `broken_links()`, `orphans()`, `lineage_section()` |
| 6.3 | `외 N건` 줄의 위치와 건수 줄, 보류된 보고서, 렌더 실패 | `listed_section()`, 템플릿, `run_audit()`, `run()` |
| 6.4 | `checks_audit`와 작업의 키·우선순위, `audit_ready`는 썼을 때만 | `on_tick()`, `audit_job()`, `_notify_ready()` |
| 7.2 | 20초에 주소 조회가 들지 않음, `allow_private`는 루프백만 | `safe_fetch.py`의 `_Deadline`과 `LOOPBACK_NETWORKS` |
| 7.4 | arXiv 요청마다 20초, 최대 40초 | `_extract()` |
| 7.5 | 미리보기의 볼트·문헌 없음 처리, `citekey_conflict`의 뜻 | `preview()`와 `_choose_citekey()` |
| 7.5 | 저장의 `param_invalid`(`target`) 조건 | `save()`, `_save_literature()`, `_inbox_folder()` |
| 7.5 | `{author}`·`{year}` 기본값, `{word}`의 불용어, 키 정규화, 접미사와 저장 때 오류 | `generate_citekey()`와 `_final_citekey()` |
| 8.1 | `dismiss()`의 반환, `set_job_submitter()`, `set_action_check()`, `job_finished()`, `list()`의 상태·한도·`before`, `app.sqlite` 없을 때 | `notifications.py` |
| 8.1 | `action_json`의 `key`와 `args`, 열린 행의 `params` 갱신 | `NotificationAction`과 `_count_up()` |
| 8.2 | 종류별 `params`·지문·`path`, `writes_suspended`의 `reason` 값, 16가지 종류 | 각 워커의 `notify()` 호출과 `NOTIFICATION_KINDS`, `vault_writer.py` |
| 8.2 | 확인의 `payload`, 사전 판정, `workers_unavailable`, 실패한 작업의 알림 유지, `ppt_failed`의 해소 | `confirm()`, `_queue()`, `job_finished()` |
| 8.2 | 닫힌 알림의 `dismiss()` | `dismiss()` |
| 1.1 | 색인 구독이 편집기 저장(`human_edit`)에도 지식 연결기의 동기화를 넣음, 대상이 PPT 폴더 셋의 노트, 승인 경로의 두 번째 전체 동기화 | `knowledge_linker.SYNC_ON_ORIGINS`와 `_on_index_change()` |
| 1.1 | 역할 폴더는 활성 프로파일이 먼저이고 없으면 그 역할을 선언한 설치된 프로파일의 폴더, 수집기와 점검기는 활성 프로파일만 | 정한 설계(활성 프로파일 우선, 코드대로)와 `knowledge_store.role_folder()` |
| 1.2 | 회복 틱의 `on_writes_recovered`와 `writes_suspended` 해소 | `WorkerSupervisor(on_writes_recovered=…)`, `resolve_suspension_if_recovered()` |
| 1.3 | 종료 예산(유예 20초, 그룹 종료 2초, 마지막 커밋 대기 3초), 대기가 끝나면 커밋을 건너뛰고 다음 기동이 커밋 | `STOP_GRACE_S`, `KILL_GRACE_S`, `FINAL_HUMAN_COMMIT_WAIT_S`, `commit_human_edits(wait_s=…)` |
| 1.3 | `on_profile_changed()`가 모든 `apply_profile_change()` 뒤에 불리고 워커마다 전달됨 | `supervisor.on_profile_changed()`와 `install()`의 프로파일 리스너 |
| 1.4 | 기동 때 남기는 `capabilities …` 로그 줄의 형식 | `ToolCapabilities.log_line()`과 `backend/main.py`의 lifespan |
| 2.3 | 1,000열 한도와 `{limit_columns, columns}`, 깊은 JSON의 `validation_error`, 채우지 않는 CSV 행 | `MAX_COLUMNS`, `_parse_csv()`, `_parse_json()`, `_json_array()` |
| 2.3 | 미리보기를 한 번만 확정(`take()`), 확정 중간에 멈추면 `batch_partially_committed` | `commit()`, `_commit_rows()`, `BatchPartiallyCommittedError` |
| 3.1 | 플러그인 id의 형식과 `schema_error` | `profile_checks.py`의 `ITEM_ID_PATTERN` 검사 |
| 3.3 | 팩만 소스 전용이고 설치된 라이브러리는 바이트 코드를 읽음, `PYTHONPYCACHEPREFIX` 없음 | `plugin_runner.py`와 `launch_plugin()`(자식 기동 시간을 줄임) |
| 3.3 | 결과 처리 중 예상하지 못한 예외를 `plugin_error`로 기록, 너무 큰 정수를 빈 값으로 | `_finish_or_record()`와 `finite_number()` |
| 3.3 | `stale` 판정에 `quality_field`와 출력 필드, 읽을 수 없는 노트를 더함 | `_inputs_changed()`(실행 중 사람이 적은 값을 지킴) |
| 4.2 | 복사 전 크기 검사, 복사 실패의 `unreadable`, 노트가 여럿일 때 고르는 순서, 사본 읽기 오류를 모두 기억된 실패로, 정책 거부의 `ppt_failed`, `role_folder_missing`, `ppt_failed` 해소 | `_ImportRun.run()`, `_existing()`, `_read_step()`, `MEMBER_READ_ERRORS`, `_write_batch()`, `_after_write()` |
| 4.3 | 실제 도구로 도는 렌더링 테스트와 한글 글꼴 | `requires_soffice` 테스트 세 개와 이미지의 `fonts-noto-cjk` |
| 4.5 | 앱이 읽을 수 없는 노트는 형식이 깨진 노트로 다룸 | `knowledge_store.read_note_file()`의 `UNREADABLE_ERRNOS` |
| 4.6 | `source_missing`은 수집기 자리의 노트만 고침, 실패 행의 원인 목록과 해소 | `_sync_missing()`, `_fail()`, `_resolve_failed()` |
| 5.1 | 트리거의 색인 변경, Track B 세 배치가 작업의 `origin`, `RoleFolderMissingError`, 덱 단위 거부 처리 | `run_track_b()`, `_revive()`, `_record_track_b()`, `_sync_one()`, `_skip_refusal()` |
| 5.2 | 제목 비교 방식과 근거 줄(마지막으로 나오는 곳) | `knowledge_track_a._fold_slide()`, `_title_start_line()` |
| 5.4 | 자동 실행이 보류 후보를 건너뜀, 생성 거부의 처리, 사람이 깨운 실행이 보류를 풂 | `_create_candidates()`, `_revive()`, `_record_track_b()` |
| 5.5 | 지문 기억 조건의 보류, 지식 노트가 여럿일 때 고르는 순서, 무변경이면 배치를 열지 않음, 보류된 지식 노트, 읽을 수 없는 후보 | `sync()`, `_sync_deck()`, `_unchanged()`, `VaultSnapshot._knowledge_rank()` |
| 6.2 | "수준" 열은 분류일 뿐이고 계보 누락만 warning을 먼저 나열하고 `lineage_warnings`로 셈 | 정한 설계와 `LineageIssue.sort_key()`, `AuditSummary` 계산 |
| 7.2 | 해석할 수 없는 URL의 `bad_input`, ASCII 호스트의 IDNA 검사, 리다이렉트의 코드 구분 | `check_url()`, `_ascii_host()`, `_redirect_target()`, `_resolve()` |
| 7.3 | 브리지 출력을 첫 `\n`에서만 자름 | `_first_json()` |
| 7.4 | 메타데이터의 제어 문자 제거와 길이 한도, 잘못된 `citation_pdf_url` 버림 | `_collapse()`, `_capped()`, `MAX_*_CHARS`, `_absolute_web_url()` |
| 7.5 | 기존 노트의 해석할 수 없는 `url`은 다른 자료 | `_same_source()` |
| 8.1 | `resolve_param()`, 스캔 노트 알림의 원인 지문과 정리 방식 | `notifications.py`, `NoteNotice.fingerprint()`, `ScanNotices` |
| 8.2 | `ppt_failed`의 코드와 해소, `profile_invalid`를 올리는 곳과 `params`, Git 알림의 해소, 실패한 확인의 재확인, 읽을 수 없는 볼트 파일의 `snapshot_failed` | `ppt_watcher.py`, `sync_profile_problems()`, `vault_writer.py`, `confirm()`, 정한 설계 |
| 4.2, 4.6, 8.2 | 같은 바이트·같은 내용으로 끝난 가져오기도 `ppt_failed`를 닫는다 | `PptWatcher._remember_good`; wave-7 P3 |
| 1.3, 8.1 | 분석이 없는 프로파일로 바꾸면 분석기 알림을 닫는다 | `MeasurementAnalyzer.on_profile_changed`, `_resolve_owned_notifications`; wave-7 P3 |
| 1.1(역할 폴더 규칙) | 워커별 규칙을 한곳에 적음: 지식 연결기와 웹 클리퍼는 대체하고 실패 코드가 다르다(`role_folder_missing`, `param_invalid`), 수집기와 점검기는 활성 프로파일만 쓰고 `role_folder_missing` | `knowledge_store.role_folder()`, `web_clipper._inbox_folder()`, `ppt_watcher._ImportRun._folder()`, `vault_auditor`의 `NO_FOLDER_CODE`; `01` 12장과 같은 표현 |
| 3.3(패치 표), 3.4 | 입력에 열이 없어 계산하지 않은 출력은 빈 값이고 품질을 바꾸지 않는다는 행을 더하고, `trajectory_summary`의 열역학·구조 출력 여덟 개(`temperature_mean`, `pressure_mean`, `density_mean`, `energy_drift`, `rmsd_mean`, `rg_mean`, `heat_capacity`, `compressibility`)의 식, 단위, 계산 구간, 열이 없을 때의 처리를 적은 3.4를 새로 넣음 | 기본 샘플을 실제 단백질 NPT MD 데이터로 바꾸면서(개요 D-33, `07` 6.3) 런 요약에 열역학·구조 값이 필요해졌다. 이 열이 없는 `tbg` 세트의 LAMMPS CSV는 품질이 바뀌지 않아야 한다(`01` 10장) |
| 3.3(3, 5, 패치 표, 테스트), 3.4(열이 없을 때) | 열이 없어 계산하지 않은 출력을 알리는 통로를 `result.json`의 `not_computed`(`AnalysisResult.not_computed`)로 적고, 이 키가 없는 결과는 빈 목록, 목록도 문자열도 아니면 읽을 수 없는 결과, `output_fields` 밖의 이름이면 결과 전체를 버린다고 적음. 패치 표의 두 행을 `not_computed`에 있는지로 나누고 테스트 이름을 더함 | 이름을 정한 통로 없이는 분석기가 결과에 없는 출력마다 품질을 `check`로 낮춰 `tbg` 세트의 SIM 런(열역학 열 없음)이 `check`가 됐다(`plugin_runner.result_payload`, `measurement_analyzer.parse_result`·`result_errors`·`build_patch`, `01` 7.1) |
| 3.4(나쁜 행) | 열이 있는 열역학·구조 열에서 평형 구간 안의 숫자가 아닌 행 비율이 `max_bad_row_fraction`을 넘으면 이유 `<열>: <비율> bad rows`를 더하고 품질을 `check`로 한다. 값은 남은 행으로 계산하고, 열이 없는 출력은 품질을 낮추지 않는다. "새 출력은 품질 판정을 바꾸지 않는다"를 이 예외를 뺀 나머지로 좁힘 | 이 열의 나쁜 행이 아무 표시 없이 버려졌다(`max_bad_row_fraction`은 관측량 열만 셌다). `trajectory_summary.bad_row_fraction`·`bad_row_reasons`. `tbg`와 `md` 샘플 CSV에는 나쁜 행이 없어 시드 결과가 같다 |
| 3.4(관측량) | 관측량 열이 노트의 `observable`, 비어 있으면 `params.observable` 후보 중 헤더에 있는 첫 열이라고 적음 | 관측량을 비운 `md` 런이 `energy`를 찾다가 실패했다. 프로파일 값을 후보 목록 `[energy, potential_kJmol]`로 바꿨다(`01` 7.2, 10장, `trajectory_summary.choose_observable`) |
| 2.2, 3.3(테스트, 플롯 임베드의 예), 3.4(열이 없을 때), 4.4, 4.5, 5.3, 5.6, 6.2, 6.3, 7.5 | 지운 프로파일(`evidence-lab`, `device-lineage-eln`)과 `tbg` 샘플의 예를 `computational-sim`, 그 복제본(`01` 2.6), 번들 MD 샘플의 것으로 바꿨다: 빠른 동작 `patch`와 `required_when`의 예, `via`의 예, 플롯 임베드, 가져오기 노트, 점검 보고서와 프로파일 점검 구역, 지식 연결 후보, 지식 노트, 웹 클립. 열역학 열이 없는 CSV의 문장을 `tbg` 세트 대신 일반 CSV로 적고, 바뀐 테스트 이름(`test_new_run_links_single_input_of_system`, `test_input_id_resolves_to_system_via_link`, `test_sim_run_without_thermo_columns_keeps_quality_ok_and_empties_them`)을 적었다 | 소유자의 요청으로 번들 샘플과 내장 프로파일을 하나씩만 둔다(개요 D-34). 테스트는 `computational-sim`과 그 복제본으로 옮겼다(`backend/tests/test_note_creation.py`, `test_ppt_watcher.py`, `test_measurement_analyzer.py`) |
