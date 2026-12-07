# Lab Second Brain Web — 설계 문서 (개요)

- 작성일: 2026-12-06
- 요구 사항 원문: [`develop.md`](../../requirements/develop.md), 스키마 기준: [`schema.md`](../../requirements/schema.md)
- 상태: 확정. 2026-12-06에 사용자가 검토 없이 구현을 진행하도록 지시했다. 9장의 항목은 기본값으로 구현한다.

이 문서는 전체 설계의 기준이다. 영역별 상세는 [7장](#7-문서-구성)의 하위 문서에 있고, 하위 문서는 이 문서의 결정(D-번호)과 이름 규칙을 따른다. 서로 어긋나면 이 문서가 우선한다.

## 1. 목적과 범위

연구자가 Obsidian 앱 없이 `http://localhost:8080` 하나로 노트 작성, 검색, 계보 시각화, PPT 근거 검토, 측정 분석, Claude Q&A를 하는 로컬 웹 애플리케이션을 만든다. 데이터는 Obsidian과 호환되는 볼트(Markdown + 평면 YAML + `.canvas`)이고, 연구 도메인(노트 유형, 계보, 템플릿, 질의, 분석 플러그인)은 교체 가능한 프로파일 팩으로 분리한다.

`develop.md` 1.2의 다섯 원칙을 코드로 강제한다: 원본 외부 보관(읽기 전용), 노트 1개 = 실물·사건 1개, 평면 YAML + 위키링크, 계산·제안과 판단의 분리, Git 변경 이력.

v1에 넣지 않는 것:

- 다중 사용자, 로그인, 원격 호스팅. 사용자마다 자기 컴퓨터에서 자기 볼트로 실행한다.
- Zotero 실시간 연동, Obsidian Sync 내장. 둘 다 문서로 안내한다(D-15, 9장).
- 노트 이름 바꾸기와 링크 일괄 갱신. 삭제는 사람만, 휴지통 이동으로 한다(D-30).
- 볼트 Git의 원격 push. 앱은 로컬 커밋만 만들고 push 명령은 문서로 안내한다.

## 2. 접근 방식

설계 전에 `knap`, `pele`, `defuddle`, JSON Canvas, Claude API, MCP, 백엔드·프론트엔드 스택을 실제로 실행해 확인했고, 요구 사항을 세 관점(일관성, 운영, 보안)으로 감사했다. 그 결과를 놓고 세 가지 방식을 비교했다.

| 방식 | 내용 | 평가 |
|---|---|---|
| A. 명세 그대로 | `develop.md`에 적힌 도구와 호출 방식을 그대로 구현한다. | 가장 빠르지만 실행해 보니 깨진다. `python-frontmatter`로 저장하면 한 필드를 바꿀 때 주석이 사라지고 키 순서와 따옴표가 바뀐다. `defuddle parse <url>`은 로컬 파일을 읽고 사설망 주소를 가져온다. `FastMCP`는 현재 `mcp` 패키지에 없다. 현재 Sonnet은 강제 `tool_choice`를 거부한다. `sample_vault/` 안에서 `git init`을 하면 앱 저장소가 오염된다. |
| **B. 의도 유지 + 검증 기반 교정 (채택)** | 사용자가 보는 기능과 명세가 지정한 도구는 모두 유지하고, 확인된 사실과 충돌하는 구현 방식만 바꾼다. 바뀌는 점은 5장에 모두 적는다. | 요구 사항을 전부 충족하면서 데이터 손상과 보안 문제를 피한다. |
| C. 한 프로파일 먼저 | 한 연구 분야의 프로파일을 끝까지 만든 뒤 일반화한다. | 초기 위험은 낮지만 폴더와 필드가 코어에 박혀, "코드는 공유하고 도메인은 갈아끼운다"는 목표를 위해 나중에 다시 뜯어야 한다. |

## 3. 전체 구조

```mermaid
flowchart LR
  subgraph Browser["브라우저 (React SPA)"]
    UI["7개 화면 + 커맨드 팔레트"]
  end
  subgraph App["FastAPI 프로세스 (컨테이너 1개, 127.0.0.1:8080)"]
    API["/api · /ws · /mcp"]
    W["워커 4종 + 클리퍼"]
    VW["VaultWriter"]
    IDX["Indexer"]
    PR["ProfileRegistry"]
    CL["ClaudeService"]
  end
  subgraph Tools["자식 프로세스"]
    K["knap CLI"]
    B["clip-bridge (defuddle + linkedom)"]
    S["soffice · pdftoppm"]
    G["git"]
  end
  V[("볼트: .md · .canvas · .labsb/")]
  ST[("상태 볼륨: index.sqlite · app.sqlite")]
  RAW[("원본 데이터 · PPT 폴더 (읽기 전용)")]
  UI --> API
  API --> VW
  W --> VW
  VW --> V
  VW --> G
  IDX --> V
  IDX --> ST
  API --> IDX
  W --> K
  W --> B
  W --> S
  W --> RAW
  API --> CL
  PR --> API
  PR --> W
```

- **VaultWriter**: 볼트에 쓰는 유일한 통로다. 경로 검증, 가드레일 판정, Git 스냅샷, 원자적 쓰기, 감사 기록을 한 순서로 처리한다.
- **Indexer**: 볼트 파일을 읽어 SQLite 색인을 만든다. 색인은 지워도 다시 만들 수 있다.
- **ProfileRegistry**: 내장 프로파일과 사용자 프로파일을 읽어 검증하고, 폴더 역할, 엔티티, 계보, 프리셋, 플러그인을 코어에 제공한다.
- **워커**: 측정 분석, PPT 수집, 지식 연결, 볼트 점검, 웹 클리퍼. 모두 VaultWriter로만 쓴다. 워커 4종은 `WorkerSupervisor`가 60초 틱과 작업 스레드 하나로 돌린다. 웹 클리퍼와 일괄 가져오기는 작업 큐를 거치지 않고 요청 안에서 실행한다.
- **ClaudeService**: Claude API 호출을 한곳에 모은다. 키가 없으면 비활성 상태로 응답한다.
- **서비스 조립**: 알림, 작업 감독자, 워커, 어시스턴트, MCP는 각 모듈의 `install(ctx)`가 만들어 `AppContext.services`에 `ServiceKey`로 등록한다. 키는 그 서비스 모듈의 상수이고, 상태 응답이 읽는 `WORKERS`와 `NOTIFICATIONS`만 `backend/app_context.py`에 있다. `ServiceKey`와 레지스트리(`ServiceRegistry`)는 앱의 다른 모듈을 import하지 않는 `backend/services.py`에 정의하고 `backend/app_context.py`가 다시 내보낸다. 키만 필요한 어시스턴트와 MCP 쪽 모듈이 쓰기 모듈과 Git을 불러오지 않게 하기 위해서다(D-05, `04` 1.1). 다른 서비스가 필요한 모듈은 `ctx.services.find()`로 찾고, 없으면 그 연결만 건너뛴다. 실행되는 앱(`backend/main.py`)의 설치 순서는 알림, 작업 감독자(작업 기록 포함), 측정 분석, PPT 수집, 지식 연결, 볼트 점검, 웹 클리퍼, 어시스턴트, MCP다. 설치는 색인 구축을 시작하기 전에 하고, 수명 주기가 있는 서비스는 색인이 준비된 뒤 이 순서로 시작해 종료 때 거꾸로 멈춘다. 볼트가 준비되지 않아 `ctx.writer`가 없어도 설치는 성공하고, 경로가 503으로 답한다.

## 4. 전역 결정 사항

### 사용 형태와 쓰기 통제

- **D-01 로컬 단일 사용자.** 인증은 없다. 포트는 `127.0.0.1`에만 게시하고, 모든 요청의 Host 헤더와 상태를 바꾸는 요청의 Origin을 허용 목록으로 검사한다. 상태를 바꾸는 요청에는 커스텀 헤더 `X-LSB-Request: 1`을 요구한다. `/mcp`와 WebSocket 핸드셰이크는 이 헤더를 붙일 수 없으므로 Host와 Origin 검사만 적용한다. 운영 빌드에는 CORS 미들웨어를 넣지 않는다.
- **D-02 볼트가 유일한 원본.** SQLite 색인은 캐시다. 캐시를 지워도 남아야 하는 사실(승인 상태, PPT 처리 이력, 생성 파일 해시)은 볼트 파일의 frontmatter에 둔다.
- **D-03 VaultWriter 단일 통로.** API, 워커, 캔버스 저장, 롤백 모두 `backend/core/vault_writer.py`를 거친다. 볼트 안에 쓰는 모듈은 넷뿐이다: 이 모듈, Git 관리자 `backend/core/git_manager.py`(롤백의 복원과 `.trash/` 이동, `.labsb/rollback_holds.json`, `.git/info/exclude`의 관리 구역), `.labsb/`의 `vault.yaml`·`pending/`과 첫 기동 시드 복사를 맡는 `backend/core/vault_state.py`, 감사 로그 파일 `.labsb/audit_log*.jsonl`만 쓰는 `backend/core/audit_log.py`. 이 밖에서 볼트 안의 파일을 쓰기 모드로 열거나 이름을 바꾸거나 지우거나 폴더를 만드는 코드가 있으면 실패하는 테스트를 둔다(`backend/` 전체의 정적 검사와 실행 중 감사 훅 검사, `test_vault_writes_only_through_writer.py`).
- **D-04 쓰기 주체는 서버가 정한다.** 요청 본문에 주체 필드를 두지 않는다. 각 라우트와 워커가 코드에 고정된 `WriteOrigin`을 넘긴다.

  | `WriteOrigin` | 해당 경로 | 명세의 `actor` |
  |---|---|---|
  | `human_edit` | 에디터 저장, Properties 편집, 승인·거절, 자동 연결 해제, 캔버스 저장, Quick-Capture(폼 1건), 빠른 동작의 필드 변경(`patch`), 휴지통 이동, 보류된 생성본 채택 | `human` |
  | `human_triggered` | 일괄 가져오기, 웹 클립 저장, 분석·점검·재스캔 버튼, 승인 화면의 추천 실행(Track B, 후보는 `llm:track_b`로 쓴다), 알림 확인으로 넣는 작업, 롤백 | `agent` 규칙 + 새 노트 생성 허용 |
  | `agent` | 자동 실행 워커(주기 틱과 색인 변경으로 시작한 작업), 그 플러그인 결과 기록과 LLM 후보 저장, 지식 노트 동기화(사람의 승인·해제 뒤의 동기화도 포함) | `agent` |

- **D-05 가드레일은 기본 거부.** `human_edit`이 아닌 쓰기는 허용 목록에 있는 것만 통과한다. 규칙은 리터럴 경로가 아니라 폴더 역할(D-06)로 쓴다.
  - 삭제는 어떤 경로에서도 불가. 롤백이 배치가 만든 파일을 되돌릴 때도 지우지 않고 `.trash/`로 옮긴다.
  - 새 파일 생성은 역할별 허용 위치에서만, 배타 생성(이미 있으면 실패)으로.
  - 기존 파일 덮어쓰기는 기계 소유 파일만, 사람이 고치지 않았을 때만(D-08의 해시 비교).
  - 측정·런 노트의 frontmatter는 프로파일이 선언한 플러그인 출력 필드와 상태·품질 필드만, 줄 단위로 바꾼다.
  - 사람 해석 영역(`{literature}/@*.md` 중 `.import.md`가 아닌 것, `{projects}` 아래 노트 전체(frontmatter와 새 파일 생성 포함), 분석 노트의 사람 작성 구역)은 쓰지 않는다.
  - LLM 출력이 측정·런 노트의 frontmatter 기록 경로에 닿는 코드 경로를 두지 않는다. 테스트로 고정한다. 어시스턴트(`backend/core/assistant.py`)와 MCP 서버의 읽기 쪽 모듈(`server.py`, `readers.py`, `schemas.py`)은 `vault_writer`와 `git_manager`를 불러오지 않으며, 새 인터프리터에서 import 그래프 전체를 보는 테스트가 이를 확인한다. `/mcp`를 앱에 붙이는 `mount.py`는 앱의 오류 모듈을 거쳐 둘을 불러오므로 이 검사에서 빠진다(`04` 1.1).
  - 필수 메타데이터가 비면 백엔드가 `⟦?⟧`를 넣는다(템플릿에 맡기지 않는다). 사람이 폼에서 필수 필드를 비워도 저장을 막지 않고 `⟦?⟧`로 채운 뒤, 채운 키를 응답으로 알려 준다.
  - 위반은 `GuardrailViolationError`로 막고 감사 로그에 남긴다. 허용된 쓰기도 감사 로그에 남긴다.

### 프로파일과 데이터 모델

- **D-06 프로파일은 역할과 엔티티를 선언한다.** 코어는 폴더 이름을 모른다.
  - 모든 프로파일이 선언하는 폴더 역할: `inbox`, `ppt_review`, `analysis`, `ppt_imports`, `ppt_knowledge`, `literature`, `concepts`, `projects`, `dashboards`, `templates`, `attachments`. 프로파일에 따라 `instruments`, `ideas` 등을 더 둔다.
  - 엔티티 폴더는 각 엔티티 정의에 둔다(`25_Sim_Runs/{kind}`처럼 필드로 하위 폴더를 나눌 수 있다).
  - 앱에 든 내장 프로파일은 `computational-sim` 하나다(D-34). 사용자 프로파일(내장 프로파일의 복제본 포함)을 더하면 여러 프로파일이 함께 설치되고, 볼트 하나에 여러 프로파일의 노트가 함께 있을 수 있다. 보호 규칙은 설치된 모든 프로파일의 합집합으로 항상 적용한다. 검증에 실패한 사용자 프로파일도 `folders` 블록을 읽을 수 있으면 그 역할 폴더를 합집합에 넣는다. 활성 프로파일은 Quick-Capture 템플릿, 프리셋, 계보 뷰, 분석·점검 대상만 바꾼다. 전환은 파일을 옮기거나 고치지 않는다. 지식 연결(후보와 지식 노트)과 웹 클리퍼(`{inbox}`)는 새 파일의 역할 폴더를 활성 프로파일에서 먼저 찾고, 활성 프로파일에 그 역할이 없으면 그 역할을 선언한 설치된 프로파일의 폴더를 쓴다. 어느 프로파일도 선언하지 않았을 때만 실패한다(지식 연결은 `role_folder_missing`, 웹 클리퍼는 `param_invalid`). PPT 가져오기와 볼트 점검은 활성 프로파일의 폴더만 쓰고, 없으면 `role_folder_missing`이다(`03` 1.1).
  - 문헌, 개념, 프로젝트 같은 공통 엔티티는 내장 프로파일이 `01` 8.4의 선언으로 갖고, 복제본은 같은 선언을 바이트 그대로 물려받는다(어느 쪽이 활성이어도 Quick-Capture로 만들 수 있다). 그 밖의 `type` 값과 엔티티 폴더는 한 프로파일 안에서 겹치지 않게 한다.
  - 같은 `type`을 여러 프로파일이 선언하면(복제본 포함) 활성 프로파일, 내장 프로파일, 사용자 프로파일 순서로 먼저 찾은 선언을 쓴다.
  - 활성 프로파일은 볼트의 `.labsb/vault.yaml`에 저장한다. `ACTIVE_PROFILE`은 처음 한 번의 기본값이다.
  - 내장 프로파일은 읽기 전용이다. 복제본은 `USER_PROFILES_PATH`에 다른 id로 저장한다. 웹 API는 `profile.yaml`과 `.knap.md`만 편집하고 `.py`는 만들거나 고치지 않는다(복제는 바이트 그대로 복사).
  - 프로파일의 플러그인은 코드다. 플러그인이 든 사용자 프로파일을 처음 활성화할 때 파일 목록과 SHA-256을 보여 주고 확인받는다. 확인한 뒤 파일이 더해지거나 바뀌면 다시 확인받는다. 사용자 프로파일의 `plugins/` 아래에는 `.py` 일반 파일만 둘 수 있고, 어느 프로파일이든 그 아래에 심볼릭 링크나 일반 파일이 아닌 것이 있으면 검증에 실패한다. 분석기는 실행 직전에 신뢰 상태와 해시를 다시 대조하고, 대조한 바이트를 그대로 실행한다.
- **D-07 계보 엣지는 링크 필드에서 나온다.** 엔티티의 `parent_link_fields`(필드명, 부모 타입, 단일/목록, 필수 여부) 한 곳에서 선언한다. `computational-sim`의 엣지는 `codebase→system`, `sim_protocol→system`, `system→sim_input`, `sim_input→sim_run`, `sim_run→sim_analysis`다. `data`는 노트가 아니라 `data_path`가 가리키는 외부 경로다. 일직선 표기(`codebase → … → sim_analysis`)는 화면의 열 배치 순서로만 쓴다.
- **D-08 노트 파일은 바이트를 보존한다.**
  - 읽기: frontmatter와 본문을 정확히 나누고, YAML은 안전 로더로 읽되 값의 타입은 프로파일 스키마가 정한다(파서의 추측을 쓰지 않는다). `python-frontmatter`의 `dumps()`는 쓰지 않는다.
  - 기존 노트 수정: 바꾸려는 키의 줄 범위만 교체하는 줄 단위 패처를 쓴다. 나머지 바이트(키 순서, 따옴표, 주석, 본문)는 그대로 둔다. "바꾸지 않고 읽고 쓰면 바이트가 같다"를 테스트한다.
  - 새 노트: knap 템플릿의 `yaml`, `yaml_property`, `wikilink` 필터로 만든다. 빈 필수 값의 `⟦?⟧`는 렌더한 뒤의 텍스트에 백엔드가 채운다(링크 필드 포함).
  - 쓰기 규칙: 평면 YAML만, 위키링크와 날짜·숫자로 오해될 수 있는 문자열은 큰따옴표, 날짜는 `YYYY-MM-DD` 문자열.
  - 기계 소유 파일(`.import.md`, PPT 지식 노트, 주간 점검 보고서, 연결 후보)은 frontmatter에 `generated_by`, `body_sha256`(정규화한 본문의 해시)을 갖는다. 현재 본문 해시가 다르면 사람이 고친 것으로 보고 덮어쓰지 않는다. 막힌 새 내용은 `.labsb/pending/`에 두고 알림을 올린다.
  - 경로와 이름은 NFC로 통일한다. 디스크의 원래 표기는 따로 보관해 기존 파일은 그 표기로 연다.
- **D-09 동시 편집은 해시로 막는다.** 노트를 읽을 때 내용 해시를 주고, 저장 요청은 그 해시를 조건으로 한다. 디스크 내용이 달라졌으면 409를 돌려주고 화면에서 차이를 보여 준다. 쓰기는 경로별 잠금 안에서 임시 파일에 쓴 뒤 원자적으로 교체한다.
- **D-13 원본 경로는 루트 기준 상대 경로로 적는다.** `raw_path`와 `data_path`는 `RAW_DATA_PATH` 루트 기준, `/` 구분자로 저장한다(예: `data_path: "apoe-fh/c36_clust5_4.csv"`). 백엔드는 `/data/raw`에 붙여 해석하고 루트 밖으로 나가는 경로는 거부한다. 화면에는 호스트 쪽 루트 문자열(`RAW_DATA_HOST_PATH`, 6장)을 앞에 붙여 보여 준다. 이 문자열은 `.env`에 적은 값 그대로라 상대 경로일 수 있고, 화면은 받은 대로 쓴다. 절대 경로가 적힌 기존 노트는 그대로 표시하되 분석은 실행하지 않고 경고한다.
- **D-29 시간은 한 곳에서 구한다.** 컨테이너 기본 시간대는 `TZ=Asia/Seoul`이다. "오늘"과 "지금"은 `backend/core/clock.py`의 `now_local()`(날짜는 `today_local()`) 하나로 구하고 테스트에서 고정한다. 다른 모듈의 `datetime.now`, `date.today`는 ruff 규칙이 막는다. 색인의 `mtime`과 API가 내보내는 시각은 오프셋을 붙인 로컬 ISO 8601(`2026-10-06T09:00:00+09:00`)이다.
- **D-30 삭제와 이름 바꾸기.** 사람은 노트를 볼트의 `.trash/`로 옮길 수 있다(Obsidian 관례). 이름 바꾸기는 v1에 없다.

### Git, 상태, 색인

- **D-10 Git은 자식 프로세스로 호출한다.** `GitPython`은 쓰지 않는다.
  - 에이전트 배치는 내용을 실제로 바꾸는 첫 쓰기 직전에, 작업 트리에 변경이 있으면 `[agent-snapshot] <action>`으로 지금 상태를 보존한다. 배치가 열려 있는 동안 사람이 저장한 경로를 배치가 처음 쓰게 되면 그 경로만 담은 `[agent-snapshot] <action>`을 먼저 만들고, 배치가 이미 쓴 경로를 사람이 그 뒤에 고쳤으면 그 경로에 다시 쓰는 것은 `write_conflict`로 거부한다. 그래서 `[agent]` 커밋의 부모에는 항상 사람의 마지막 내용이 있다. 배치가 끝나면 그 배치가 쓴 경로 중 내용이 아직 배치가 쓴 그대로이고 Git이 추적하는 것만 담아 `[agent] <action> (batch <id>)`로 커밋한다. 사람이 마지막 쓰기 뒤에 저장해서 뺀 경로의 수는 `Lsb-Excluded` 트레일러에 적는다. 추적 제외 폴더 아래의 첨부 경로는 `git`을 부르기 전에 앱이 목록에서 빼고, 사용자의 `.gitignore`에 걸리는 경로는 커밋 직전의 `git status --ignored=matching` 한 번으로 찾아 뺀다(롤백 커밋도 같다). 남는 경로가 없으면 커밋을 만들지 않으며 그 배치는 롤백 대상이 아니다. 사람의 편집은 마지막 저장 뒤 10분 유휴가 지나거나 앱이 종료될 때 `[human]` 커밋으로 묶는다.
  - 롤백은 배치 하나를 되돌리는 새 커밋(`[rollback] …`)이다. 배치가 쓴 파일 중 그 뒤로 바뀌지 않은 것만 이전 내용으로 되돌리고, 사람이 고친 파일은 건드리지 않고 충돌 목록으로 보여 준다. `reset`, 히스토리 재작성, push는 하지 않는다.
  - 커밋 주체는 앱 프로세스의 직렬 큐 하나다. 커밋 식별자는 호출마다 `-c user.name=… -c user.email=…`로 준다. 모든 `git` 호출은 전역·시스템 설정을 읽지 않고, 훅(`core.hooksPath=/dev/null`, `--no-verify`)과 fsmonitor를 끈 채로 실행한다.
  - 추적 제외는 `.git/info/exclude`의 앱 관리 구역(`# >>> labsb` … `# <<< labsb`)으로 한다: `.labsb/`, `.trash/`, `.obsidian/workspace*.json`, 앱의 임시 파일 `.lsb-*.tmp`, `.DS_Store`, 그리고 기본값으로 보호 규칙과 같은 합집합(D-06)의 모든 프로파일의 `{attachments}/PPT_Imports/`, `{attachments}/Analysis_Plots/`(내장 프로파일에서는 `_attachments/…`. `.labsb/vault.yaml`의 `git.track_generated_attachments: false`, 9장 검토 항목). 프로파일을 다시 읽거나 프로파일 파일을 저장·복제하거나 활성 프로파일을 바꾸면 이 폴더 목록을 다시 구하고 관리 구역을 바로 다시 쓴다.
  - 볼트가 이미 Git 저장소면 그 저장소의 현재 브랜치에 커밋한다. 원격은 건드리지 않는다. 이런 볼트는 작업 트리가 깨끗할 때만 편입한다(커밋하지 않은 변경이 첫 스냅샷에 섞이지 않게). 판정할 때 앱의 제외 목록을 임시 파일로 적용하므로(`-c core.excludesFile`, 저장소에는 아무것도 쓰지 않는다) 앱이 어차피 제외할 추적되지 않은 파일은 변경으로 세지 않고, 추적 중인 파일의 수정은 센다.
  - 저장소 자체 설정(local, worktree)에 `git`이 명령을 실행하거나 저장소가 지정한 파일을 읽게 하는 키(`filter.*`, `diff.*.textconv`·`diff.*.command`, `diff.external`, `include.*`, `includeIf.*`, `core.attributesFile`·`sshCommand`·`pager`·`editor`·`askPass`)가 있으면, 첫 `git status`보다 먼저(`config --list --no-includes`로 읽는다) 편입 미리보기와 편입을 409 `adoption_unsafe_git_config`(`details.keys`)로 거부한다. 이미 편입한 볼트에 이런 키가 생기면 Git 상태가 `unsafe_config`가 되고, 사람이 아닌 쓰기는 `writes_suspended`(사유 `git_unsafe_config`)로 멈춘다. Git 상태가 `ok`가 아닐 때도 사람의 저장은 막지 않는다. 다만 그동안 `[human]` 커밋은 실패하고 로그에만 남으며, 그 편집은 상태가 `ok`로 돌아온 뒤 다음 저장이 다시 건 유휴 타이머나 종료 때 커밋된다.
  - 쓰기와 Git의 실패 알림은 원인이 사라졌다는 증거가 있을 때 닫는다. `writes_suspended`는 사람이 아닌 배치가 멈춤 사유 없이 열릴 때와, 작업 감독자의 틱이 쓰기가 다시 정상인 것을 볼 때 닫힌다(사람의 배치는 Git, 감사 로그, 정책을 보지 않으므로 닫지 않는다). `snapshot_failed`는 다음 `[agent-snapshot]`이 성공하거나 롤백이 성공할 때, `batch_commit_failed`는 배치나 롤백이 실제로 커밋을 만들었을 때 닫힌다. Git 상태가 `ok`라는 것만으로는 커밋이 된다는 증거가 아니므로 상태 `ok`로는 닫지 않는다.
  - 앱이 읽을 수 없는 파일(권한이 없는 파일 등)이 볼트에 있으면 `[agent-snapshot]`의 `git add`가 실패해, 그 뒤의 에이전트 배치가 모두 `snapshot_failed` 알림과 함께 실패한다. 스냅샷에서 그 파일을 몰래 빼지 않고, 사람이 파일을 고칠 때까지 이렇게 눈에 보이게 멈추는 것이 설계다.
- **D-11 상태 저장 위치.**

  | 위치 | 내용 | 성격 |
  |---|---|---|
  | 볼트 `.labsb/` | `vault.yaml`(형식 버전, 볼트 id, 활성 프로파일, 생성 첨부의 Git 추적 여부), `audit_log.jsonl`(회전한 `audit_log.<시각>.jsonl` 포함), `pending/`, `rollback_holds.json`(롤백 보류) | 볼트와 함께 이동, Git 제외, API로 접근 불가 |
  | 상태 볼륨 `/data/state` | `index.sqlite`(색인), `app.sqlite`(저장된 볼트 id `app_meta`, 알림, 대화 기록, 분석 실행 기록 `analysis_runs`), `plugin_trust.json`(플러그인 신뢰 확인 기록), `instance.lock`(상태 폴더 하나에 앱 하나), `home/`(자식 도구의 `HOME`), LibreOffice 프로파일 `libreoffice/`, 캐시 `cache/`, 임시 폴더 `tmp/`(기동할 때 비운다. 기존 저장소 편입 판정용 제외 목록 파일, 일괄 가져오기 미리보기, PPT 사본, 분석 작업 폴더) | 색인은 재구축 가능 |

  작업(job) 기록은 어디에도 저장하지 않는다. 우선순위 0인 작업(사람이 기다리는 작업) 최근 200건을 메모리에만 두고, 앱을 다시 시작하면 사라진다. 주기 작업은 끝나면 기록에 남지 않는다. 처리 상태는 볼트 파일이 갖는다(D-02, `05` 1.6).

- **D-12 색인과 검색.** SQLite에 노트, 타입 있는 평면 속성, 링크(frontmatter 필드 링크와 본문 링크 구분), 전문(FTS5 trigram)을 둔다. 한두 글자 검색어는 `LIKE`로 처리한다. 파일 감시 이벤트는 "다시 보라"는 힌트로만 쓰고, 시작 시 전체 재스캔과 60초 주기 대조를 기준으로 삼는다. 점으로 시작하는 폴더와 파일(`.git/`, `.obsidian/`, `.trash/`, `.labsb/` 등), 보호 규칙과 같은 합집합(D-06)의 템플릿 폴더, 편집기·다운로드 임시 파일(`~$*`, `*.tmp`, `*.sb-*`, `*.crdownload`, `*.part`, `*~`)은 색인·감시·점검에서 제외한다.

### 외부 도구

- **D-14 knap은 CLI로, 볼트에는 직접 쓰지 않게.** 호출마다 자식 프로세스를 띄운다. 단일 노트는 표준 출력으로 받아 VaultWriter가 쓰고, 일괄 생성은 임시 폴더에 만든 뒤 VaultWriter가 하나씩 옮긴다. 일괄 가져오기의 미리보기는 한 번만 실행할 수 있다. 실행이 첫 쓰기 전에 미리보기를 꺼내 가므로 두 번째 실행과 동시 실행은 404 `import_expired`이고, 다시 시도해도 같은 행이 두 번 생기지 않는다. 실행이 몇 행을 만든 뒤 멈추면 만든 노트를 그대로 두고 409 `batch_partially_committed`로 배치 id, 만든 경로, 멈춘 원인 코드를 알린다. 사람이 그 배치를 롤백하거나 남기고, 나머지는 파일을 다시 올려 미리보기부터 한다(`03` 2.3). `--overwrite`는 쓰지 않는다. CSV 해석, 타입 변환, 헤더 매핑, 파일명 생성, 행 단위 사전 검증은 Python이 한다. 렌더 결과의 frontmatter는 다시 파싱해 평면 YAML인지 확인한 뒤 쓴다. 템플릿 확장자는 `.knap.md`다.
- **D-15 웹 클리퍼는 가져오기와 파싱을 나눈다.** 페이지는 Python이 가져온다(http/https만, 사설·루프백 주소 거부, 리다이렉트마다 재검사, 시간·크기 제한). 가져온 HTML은 Node 브리지(`defuddle/node` + `linkedom`, `useAsync: false`)가 표준 입력으로 받아 파싱한다. 가져오기와 파싱은 미리보기(`POST /api/clip/preview`)에서 한 번만 하고 그 결과를 메모리에 15분 둔다. 저장(`POST /api/clip/save`)은 페이지를 다시 가져오지 않고 사람이 미리보기에서 본 결과를 쓴다. 결과는 `{literature}/@<citekey>.import.md`(상태 `imported`) 또는 `{inbox}`에 저장한다. `@citekey.md`는 만들지 않는다. Zotero에는 직접 접속하지 않고, Zotero 내보내기 파일(BibTeX, CSL-JSON)을 일괄 가져오기로 받는다(9장 검토 항목).
- **D-16 PPT 수집.** 감시 폴더의 파일이 안정되면 컨테이너 안 임시 폴더로 복사해 그 사본으로 처리한다. 해시는 둘이다: 파일 바이트의 `source_sha256`(이미 처리했는지 판단)과 슬라이드 내용의 `content_hash`(버전 판단, 첨부 폴더 이름). 텍스트 추출은 항상 하고, 이미지 렌더링(LibreOffice → PDF → `pdftoppm`)은 도구가 있을 때만 한다. 없으면 가져오기 노트에 `slides_rendered: false`를 적는다. 슬라이드 번호는 슬라이드마다 두 자리 이상으로 채워 적는다(`slide-07.png`, `## Slide 07`, 100번째부터는 `slide-100.png`). 프로젝트는 감시 폴더의 첫 하위 폴더 이름, 대상 ID는 프로파일의 `ppt_target_entities` 패턴 중 볼트에 실제로 있는 것이다. 정하지 못하면 `_Unassigned`와 `⟦?⟧`로 표시한다.
- **D-17 지식 연결.** 후보는 파일 하나가 하나다(`{ppt_review}`에 저장, 사람은 `decision`만 바꾼다). PPT마다 지식 노트 하나를 `{ppt_knowledge}`에 두고, 자동 연결(명시 링크, DOI·제목 정확 일치)과 승인된 후보로 다시 생성한다. 자동 연결은 파일로 저장하지 않고 동기화할 때마다 다시 계산한다. 자동 연결을 풀 때는 사람이 그 연결에 대한 `decision: rejected` 후보 레코드를 만들고(Workspace의 관련 슬라이드 패널의 "연결 해제"), 지식 노트는 거절된 연결을 빼고 다시 생성된다. 이 후보는 승인 화면의 `rejected` 탭에 나오고 "다시 승인"으로 연결을 되돌린다. 파일 삭제는 필요 없다. 슬라이드 내용이 바뀌면 그 슬라이드의 `pending` 후보에 `invalidated: true`를 적는다.
- **D-18 측정 분석.** 플러그인(`BaseAnalysisPlugin`)이 `{fields, plots, quality, quality_reasons}`를 반환한다. 품질 기준은 플러그인이 정하고 임계값은 프로파일에 적는다. 분석기는 선언된 출력 필드 중 유한한 숫자와 상태·품질 필드만 노트에 기록한다. 분석 출처(플러그인 id와 코드 해시, 입력 해시, 실행 시각)는 `app.sqlite`의 `analysis_runs` 표, 감사 로그, 커밋 트레일러에 남기고 노트에는 쓰지 않는다(`schema.md`의 측정 노트 키를 그대로 유지한다). 플롯은 `{attachments}/Analysis_Plots/<노트 이름>.<플롯 이름>.png`에 저장하고 노트 본문은 고치지 않는다. 경로 누락이나 이미 `processed`인 노트는 자동 실행하지 않고 알림에 확인 요청을 올린다. 알림의 확인으로 넣은 작업이 성공하면 그 알림이 닫힌다. 작업이 실패하거나 멈추면 알림은 열린 채로 남고 다시 확인할 수 있다(`03` 8.2).

### Claude와 MCP

- **D-19 Claude.** 기본 모델은 `claude-sonnet-5-5`다. 키가 없으면 SDK 클라이언트를 만들지 않고 모든 Claude 기능이 "비활성"으로 응답한다(나머지 기능은 정상). 후보 추천은 JSON 구조화 출력으로 받고, 백엔드가 슬라이드 번호, 대상 노트(검색된 후보 집합 안인지), 근거 문장(정규화 후 슬라이드 원문의 부분 문자열인지, 빈 문자열이 아닌지)을 검증한다. Q&A는 검색 결과를 인용 가능한 블록으로 넘기고 스트리밍하며, 배지는 백엔드가 인용 정보로 만든다. Claude에게 쓰기 도구는 주지 않는다. 슬라이드, 클립, 노트 내용은 데이터로만 다룬다. 테스트는 네트워크 없이 모의 전송 계층으로 한다.
- **D-20 MCP.** `mcp` 2.x의 `MCPServer`로 읽기 전용 도구 5개(`search_notes`, `read_note`, `query_table`, `get_lineage`, `list_pending_candidates`)를 제공한다. 앱 안의 `/mcp`(HTTP)와 stdio 실행을 같은 팩토리(`build_mcp_server(reader)`)로 만든다. `/mcp`는 경로 설치 함수 `mount_mcp(app)`가 SPA 대체 경로보다 앞에 붙이고, 서비스 설치 함수 `install(ctx)`가 색인을 읽는 서버를 수명 주기 서비스로 등록한다. 세션 관리자는 색인이 준비된 뒤 다른 서비스들 다음에 시작하고, 그 전에는 `/mcp`가 503 `vault_not_ready` 또는 `index_not_ready`로 답한다. Host는 보안 미들웨어가 먼저 보고, MCP SDK가 Host와 Origin을 같은 `ALLOWED_HOSTS`(포트 무관)로 다시 검사한다. stdio 서버(`python -m backend.mcp_server.server [--app-url http://127.0.0.1:8080]`)는 실행 중인 앱의 `/mcp`를 대신 호출하는 얇은 프록시이고, 볼트나 SQLite를 열지 않는다. 앱이 꺼져 있으면 도구 오류로 기동 명령을 안내한다.

### 질의, 캔버스, 화면

- **D-21 교차 질의 프리셋은 네 종류다.** `table`(필터·정렬·그룹·상위 N), `sql`(읽기 전용 연결에서 문서화한 뷰에 대한 매개변수 SELECT; 타입 간 조인과 비율 집계용), `lineage`(루트 노트를 받아 계보도로 표시), `backlinks`(대상 노트를 받아 역링크 목록). `table`과 `sql`의 결과는 표이고, 프리셋의 `view` 키가 `{type: bar, x, y}`이면 막대그래프로도 보여 준다.
- **D-22 JSON Canvas는 무손실로 다룬다.** 네 가지 노드 타입(`text`, `file`, `link`, `group`)과 모든 엣지 속성을 지원한다. 파싱한 JSON을 유지하고 화면에서 바뀐 필드만 갱신하며, 모르는 타입과 키는 그대로 다시 쓴다. 저장 전에 스키마로 검증해 새로 생긴 위반은 거부하고(디스크에 이미 있던 내용은 그대로 둔다), 저장에도 해시 조건(D-09)을 적용한다. 계보 뷰는 항상 노트에서 계산하고, "`.canvas`로 저장"은 자동 배치한 결과를 새 파일로 쓴다.
- **D-23 프론트엔드 스택.** React 19, Vite 8, TypeScript 6.0.3(정확히 이 버전. 7.x는 JS API가 없어 `typescript-eslint`가 동작하지 않는다), Tailwind 4, react-router 8, `@tanstack/react-query`, `@tanstack/react-table` 9, `@xyflow/react` 12.x(고정), `@dagrejs/dagre`, CodeMirror 6(직접 통합), `knap` 0.6.0(`knap/codemirror`의 템플릿 강조용. `backend/node_tools/`의 `knap`과 같은 버전), `react-markdown` + sanitize, KaTeX, `pele` 1.13.0(고정. 따로 불러오는 청크에서 전체 진입점을 쓴다), `cmdk`, `lucide-react`. 클라이언트 상태 라이브러리는 넣지 않고, 브라우저에만 있는 UI 상태는 자체 저장소(`src/lib/store.ts`)가 갖는다. 다국어는 타입 있는 메시지 객체 두 벌로, 테마는 CSS 변수로 한다.
- **D-24 화면에 그리는 내용은 정화한다.** Markdown은 먼저 정화하고 그다음 위키링크·콜아웃을 입힌다. KaTeX는 `trust: false`, pele는 고정 옵션(원격 이미지 금지, 링크 스킴 제한)으로 그린다. 응답에 CSP 헤더를 붙인다.

### 패키징, 개발 환경, 검증

- **D-25 Docker.** `python:3.11-slim-trixie`(배포판 이름까지 고정한 태그) 기반에 Node 24를 넣는다. `knap`, `defuddle`, `linkedom`은 `backend/node_tools/`의 lockfile로 고정 설치한다(`npm ci --ignore-scripts`). LibreOffice, `poppler-utils`, 한글 폰트, `git`을 넣고 비루트 사용자로 실행한다. 원본 데이터와 PPT 폴더는 읽기 전용으로 마운트한다. compose는 `stop_grace_period: 30s`를 두어 종료 때의 워커 대기와 `[human]` 커밋이 잘리지 않게 한다. 종료 때 작업 감독자는 실행 중인 작업을 20초 기다린 뒤, 그 작업 스레드가 띄운 자식 프로세스 그룹에 SIGTERM을 보내고 2초 뒤에도 남은 것에 SIGKILL을 보내며 작업을 버린다. 마지막 `[human]` 커밋은 VaultWriter의 배치 잠금을 3초까지(`FINAL_HUMAN_COMMIT_WAIT_S`) 기다린다. 버린 작업이 그때도 잠금을 쥐고 있으면 경고 한 줄을 남기고 커밋을 건너뛴다. 그 편집은 작업 트리에 남고, 다음 기동이 거는 유휴 타이머나 그보다 먼저 오는 `[agent-snapshot]`이 커밋한다. 그래서 종료의 기다림은 모두 합쳐 25초이고 나머지는 커밋 한 번이다.
- **D-26 로컬 개발.** 저장소 루트에 `uv venv --python 3.11`로 `.venv`를 만들어 쓴다. 의존성은 `backend/requirements.in`에서 `uv pip compile`로 고정한 `backend/requirements.txt`와 `requirements-dev.txt`로 관리한다.
- **D-27 샘플 볼트는 시드다.** 시드 폴더 `sample_vault/`(D-34) 안에서는 `git init`을 하지 않는다. `VAULT_PATH`가 빈 폴더이고 `SEED_SAMPLE_VAULT`가 참이면 이 시드를 그곳으로 복사하고 거기서 저장소를 만든다. 기본 경로는 `./data/vault`이고 앱 저장소의 `.gitignore`에는 루트의 `data/`만 걸리도록 `/data/`로 넣는다(`backend/tests/data/`의 픽스처는 추적한다). 시드에는 `computational-sim` 노트와 공통 엔티티가 들어 있다.
- **D-28 검증은 세 층이다.** (1) pytest·vitest 단위·통합 테스트(실제 knap CLI와 클립 브리지 사용, Claude는 모의), (2) 기동한 컨테이너에 대한 API 수준 종단 테스트로 Step 5의 여섯 시나리오 확인(키 없이 돌리므로 ③의 추론 후보는 샘플 볼트에 넣어 둔 `llm_inferred` 대기 후보 한 건으로 검토·승인 경로를 확인한다), (3) Playwright 헤드리스 스모크 테스트와 화면 캡처. 사람이 눈으로 볼 항목은 체크리스트로 남긴다. 세 층 모두 번들된 단 하나의 샘플(D-34)과 `computational-sim`으로 돌고, 두 번째 프로파일이 필요한 검사는 테스트가 만든 그 복제본을 쓴다(`07` 5.2, 6.1).
- **D-32 발표자료.** 개발이 끝나면 Figma Slides로 발표자료를 만든다(Step 7). 개발 중에 구성안, 서식 규칙, 화면 캡처 목록을 준비한다.
- **D-33 샘플은 실제 단백질 MD 데이터(apoE2–FH, CC BY 4.0).** 샘플은 Zenodo 레코드 10.5281/zenodo.7533587(Matti Javanainen, Tommi Kajander, CC BY 4.0)의 apoE2(1–165)–보체 인자 H CCP5–7 복합체 런 두 개(CHARMM36m, Amber ff14SB)로 만든다. 데이터를 담는 곳에는 출처와 라이선스, 가공했다는 사실을 적는다. 처음에는 그래핀·소자 주제의 회귀 테스트용 세트(`tbg`)를 함께 두었으나 D-34가 그 부분을 대신한다.
- **D-34 번들 샘플과 내장 프로파일은 하나씩이다.** 소유자의 요청(2026-12-07)으로 앱은 단백질 MD 샘플(D-33) 하나와 내장 프로파일 `computational-sim` 하나만 담는다. 그래핀·트위스트 이중층(`tbg`)·소자 제작 샘플과 내장 프로파일 `evidence-lab`, `device-lineage-eln`(플러그인 `raman_spectrum`, `iv_transport` 포함)은 지웠다. 샘플 폴더는 `sample_vault/`, `sample_raw_data/`, `sample_ppt_watch/`이고, 기본값 `ACTIVE_PROFILE=computational-sim`, `RAW_DATA_PATH=./sample_raw_data`, `PPT_WATCH_PATH=./sample_ppt_watch`, `SEED_SAMPLE_VAULT=true`가 이 샘플을 가리킨다. 샘플 세트를 고르는 변수는 없다(예전 `.env`에 남은 `SEED_SAMPLE_SET`은 읽지 않으므로 오류도 없다). 기능은 그대로다: 프로파일 전환, 프로파일 복제, 여러 프로파일의 동시 설치(사용자 복제본이 그 예다), 플러그인, PPT 감시, 계보, 롤백, MCP, 어시스턴트, 일괄 가져오기, 웹 클립. 테스트와 종단 검증은 이 샘플과 `computational-sim`, 두 번째 프로파일이 필요하면 그 복제본으로 돈다. 지운 프로파일을 활성으로 적은 예전 볼트는 '활성 프로파일 없음' 상태(`01` 1.2, 12장)로 열린다. D-33의 `tbg` 회귀 세트 부분은 이 결정이 대신한다.

## 5. 명세와 달라지는 점

| `develop.md` | 이 설계 | 이유 |
|---|---|---|
| `python-frontmatter`로 노트 읽기·쓰기 | 자체 분리기 + 안전 YAML 로더로 읽고, 줄 단위 패처로 쓴다 | `dumps()`가 주석을 지우고 키 순서·따옴표·날짜 형식을 바꾼다. Git diff와 사람 편집 감지가 깨진다. |
| `GitPython` | `git` 자식 프로세스 래퍼 | 장기 실행 프로세스에서 자원이 새고 한글 경로 통계가 깨진다. |
| `defuddle parse <url>` CLI | Python이 가져오고 Node 브리지가 파싱 | CLI는 URL 아닌 인자를 로컬 파일로 읽고, 사설 주소와 리다이렉트를 검사 없이 따라가며, 일부 주소에서 제3자 API로 페이지 주소를 보낸다. 브리지는 명세가 허용한 대안이다. |
| `knap`, `defuddle` 전역 설치 | lockfile 기반 고정 설치 | 전역 설치는 하위 의존성 버전이 고정되지 않는다. |
| knap이 노트 파일을 직접 생성 | knap은 내용만 만들고 VaultWriter가 쓴다 | knap의 쓰기에는 가드레일, 스냅샷, 감사 기록이 걸리지 않고 `--overwrite`가 기존 노트를 지운다. |
| Track B "Tool Use / JSON Schema" | JSON 구조화 출력 | 현재 Sonnet은 강제 `tool_choice`를 거부한다. |
| `FastMCP`, stdio와 `/mcp`를 동등하게 | `MCPServer`; Claude Desktop은 stdio만 | `FastMCP`는 `mcp` 2.x에 없다. Claude Desktop은 localhost URL에 접속하지 못한다. |
| 코어가 `40_Literature` 등 고정 경로 사용 | 프로파일의 폴더 역할 | 고정 경로는 다른 프로파일에서 가드레일이 뚫리고 워커가 동작하지 않는다. |
| `raw_path`에 절대 경로 | 원본 루트 기준 상대 경로 | 컨테이너에서는 호스트 절대 경로를 열 수 없다. |
| SHA-256 하나로 PPT 버전 판단 | 바이트 해시 + 내용 해시 | 같은 내용을 다시 저장해도 파일 바이트가 달라진다. |
| `sample_vault/`에서 Git 초기화 | 시드를 `VAULT_PATH`로 복사한 뒤 초기화 | 앱 저장소 안에 중첩 저장소가 생기면 `git pull`이 막힌다. |
| 내장 프로파일 3종(`evidence-lab`, `device-lineage-eln`, `computational-sim`)과 플러그인(`raman_spectrum`, `iv_transport` 등), `device-lineage-eln`의 프리셋 예(`IcRn` 상위 5개, 고장 원인 분포, hBN 두께별 수율 등) | 내장 프로파일은 `computational-sim` 하나와 그 플러그인 `trajectory_summary`. 다른 분야의 엔티티(`schema.md`의 측정 노트 `type: measurement` 등)는 사용자가 내장 프로파일을 복제해 더한다(`01` 11장) | 소유자의 요청(2026-12-07, D-34). 프로파일 전환, 복제, 여러 프로파일의 동시 설치, 플러그인 같은 기능은 그대로이고 복제본으로 검증한다(`07` 5.2, 6.1). |
| `sample_vault/`(근거 연결 + 계보 6종 + 샘플 `.canvas`), `sample_raw_data/`(Raman·IV·시뮬레이션 CSV), `sample_ppt_watch/` | 같은 세 폴더에 실제 단백질 MD 데이터(apoE2–FH, CC BY 4.0) 한 벌. `computational-sim`의 계보 여섯 타입, 계보 `.canvas`, 런 CSV, 샘플 덱(`07` 6.3) | 소유자가 단백질 MD 연구자라 첫 화면을 자기 분야의 실제 데이터로 보여 준다. 소유자의 요청으로 다른 주제의 샘플은 두지 않는다(D-33, D-34). |
| React 18+, Node 22 | React 19, Node 24 | 현재 라우터가 React 19와 Node 22.22 이상을 요구한다. 명세의 "18+", "22+" 범위 안이다. |
| `@xyflow/react`, `@tanstack/react-table` 버전 미지정 | 12.x 고정, 9 | 최신 13은 API가 달라 캔버스 매핑 예제가 맞지 않는다. 표 라이브러리는 9가 현재 버전이다. |
| 포트 `8080:8080` | `127.0.0.1:8080:8080` | 기본 매핑은 같은 네트워크의 모든 기기에 인증 없는 쓰기 API를 연다. |
| Step 5를 브라우저에서 확인 | API 종단 테스트 + 헤드리스 스모크 + 사람용 체크리스트 | 사람이 화면을 봐야만 확인되는 항목을 자동화할 수 있는 만큼 자동화한다. |
| 저장소 이름 `lab-second-brain-web/` | 현재 저장소 `LabSecondBrain` 그대로 | 이미 등록된 원격 저장소 이름을 쓴다. |
| `folders`에 `samples`, `measurements`, `instruments`, `ideas` | 공통 역할 11개. 엔티티 폴더는 엔티티 정의의 `folder`로, 그 밖의 폴더는 프로파일이 더 선언하는 역할로 둔다 | 시료·측정 같은 엔티티는 연구 분야마다 달라 폴더를 엔티티 정의가 갖는다(D-06). 공통 역할에는 코어 워커와 가드레일이 쓰는 `ppt_review`, `ppt_imports`, `ppt_knowledge`, `attachments`가 더 필요하다(`01` 2.2). |
| `lineage_chain`이 방향성 엣지 정의 | 열 순서만 정하고 엣지는 `parent_link_fields`에서 나온다 | 계보가 일직선이 아니다(`codebase`와 `sim_protocol`이 모두 `system`의 부모다). 목록 하나로는 엣지의 필드, 단일/목록, 필수 여부를 적을 수 없다(D-07, `01` 5장). |
| `ACTIVE_PROFILE`로 프로파일 로드 | `.labsb/vault.yaml`을 처음 만들 때만 쓰고 그 뒤에는 화면에서만 전환한다 | 활성 프로파일은 볼트와 함께 옮겨지는 상태다(D-06, D-11). 환경 변수를 매번 읽으면 화면에서 한 전환이 다시 시작할 때 되돌아간다. |
| `POST /api/clip` 하나, 사용자가 고른 knap 템플릿 | `/api/clip/preview` + `/api/clip/save`, 템플릿은 저장 위치가 정한다 | 사람이 미리보기에서 본 추출 결과를 그대로 저장하고 페이지를 두 번 가져오지 않는다(`05` 3.5). 저장 위치는 `{literature}`와 `{inbox}` 둘뿐이고 위치마다 노트 형식이 하나다(D-15). |
| 새 버전 감지 시 이전 버전 `pending` 후보 무효화 | 내용이 바뀐 슬라이드의 `pending` 후보만 무효화한다 | 후보에 적힌 `slide_hash`로 판정하므로 텍스트가 그대로인 슬라이드의 후보는 다시 검토하지 않아도 된다(D-17, `03` 5.5). |
| 모든 에이전트 배치 직전 `[agent-snapshot]` 커밋 | 작업 트리에 변경이 있을 때만 만든다. 배치가 열린 동안 사람이 저장한 경로를 배치가 처음 쓰면 그 경로만 담은 `[agent-snapshot]`을 하나 더 만든다 | 변경이 없으면 직전 커밋이 이미 그 상태를 담고 있어 빈 커밋만 쌓인다. 사람의 저장은 배치를 기다리지 않으므로, 경로별 스냅샷이 없으면 그 저장이 `[agent]` 커밋에 섞여 롤백 때 함께 지워진다(D-10, `02` 7.3). |
| 사람 편집 시 Git 스냅샷 | 10분 유휴 뒤 또는 종료 때 `[human]` 커밋을 만든다 | 저장할 때마다 커밋하면 기록이 저장 횟수만큼 늘어난다. 그사이의 편집은 다음 `[agent-snapshot]`에도 담기므로 에이전트가 쓰기 전의 상태는 항상 남는다(`02` 7.3). |
| Step 1에 시드 Git 초기화 부트스트랩 | Step 2에서 구현한다 | `VaultWriter`와 `GitSnapshotManager`가 있어야 한다. Step 1에서는 시드의 내용만 만든다(`07` 7장). |
| Step 6에 `git init`과 깔끔한 초기 커밋 | 기존 저장소에 단계별로 커밋하고 기록을 다시 쓰지 않는다 | 저장소가 이미 있고, 초기 커밋 하나로 정리하는 것은 단계별 병합 기록, 히스토리 재작성 금지와 함께 둘 수 없다(`07` 7장). |
| Settings의 Git 푸시, Claude 모델 설정 | 상태 표시와 명령 안내만 한다. 값은 `.env`에서 바꾼다 | 앱은 원격에 push하지 않는다(1장, D-10). 키와 모델은 환경 변수로만 받고, 키를 읽거나 바꾸는 엔드포인트와 화면을 두지 않는다(`04` 1.2, 6장). |
| 1-Click Rollback | 버튼 → 미리보기 → 확인 | 롤백은 여러 파일을 한 번에 되돌린다. 되돌릴 파일과 사람이 고쳐서 건너뛸 파일을 실행 전에 보여 준다(D-10, `06` 6.3). |

## 6. 공통 이름 규칙

- **환경 변수**: `ANTHROPIC_API_KEY`, `CLAUDE_MODEL`, `ACTIVE_PROFILE`, `VAULT_PATH`, `RAW_DATA_PATH`, `PPT_WATCH_PATH`, `USER_PROFILES_PATH`(이상 명세), `STATE_PATH`, `TZ`, `APP_PORT`, `PUID`, `PGID`, `WATCH_MODE`(`auto`|`poll`), `ALLOWED_HOSTS`, `SEED_SAMPLE_VAULT`, `LSB_DEV`(개발 모드). 화면에 호스트 쪽 경로를 보여 주기 위해 compose가 `VAULT_PATH`, `RAW_DATA_PATH`, `PPT_WATCH_PATH`, `USER_PROFILES_PATH`의 값을 컨테이너에 `VAULT_HOST_PATH`, `RAW_DATA_HOST_PATH`, `PPT_WATCH_HOST_PATH`, `USER_PROFILES_HOST_PATH`로 넘긴다. 이 네 값은 `.env`에 적은 문자열 그대로라 상대 경로일 수 있고, 화면은 받은 대로 보여 준다. 환경 파일의 템플릿은 `env.example`이다(`cp env.example .env`). 전체 표는 `07`이 소유한다.
- **컨테이너 경로**: `/data/vault`, `/data/raw`(읽기 전용), `/data/ppt_watch`(읽기 전용), `/data/user_profiles`, `/data/state`, `/app/profiles`(내장).
- **폴더 역할 표기**: 문서에서 `{literature}`처럼 중괄호로 쓴다. 내장 프로파일의 실제 값은 `01`의 표가 소유한다.
- **생성 파일의 공통 frontmatter 키**: `generated_by`, `body_sha256`, `source_path`, `source_sha256`, `content_hash`.
- **후보 레코드의 키**: `decision`(`pending`|`approved`|`rejected`), `link_method`(`explicit_link`|`direct_quote`|`llm_inferred`), `slide_number`, `slide_hash`, `evidence_sentence`, `target_note`, `reason`, `confidence`, `invalidated`.
- **커밋 접두어**: `[agent-snapshot]`, `[agent]`, `[human]`, `[rollback]`.
- **불확실성 표기**: `⟦?⟧`(U+27E6, U+003F, U+27E7). 색인은 이 값을 빈 값(NULL)으로 두고 원문과 `issue: uncertain`을 따로 보관한다. 표 조회(`POST /api/tables/query`, MCP `query_table`)의 결과 행에는 그 자리에 `⟦?⟧`가 나가고(화면은 맨 뒤로 정렬하고 불확실로 표시한다), 필터와 정렬은 빈 값으로 다룬다. SQL 프리셋이 읽는 뷰에서는 NULL이다.
- **코드 스타일**: Python은 ruff + black + 타입 힌트, TypeScript는 strict + ESLint + Prettier. 테스트 이름은 `test_<상황>_<기대결과>`.

## 7. 문서 구성

하위 문서는 `2026-12-06-lab-second-brain-web-design/` 폴더에 있다. 각 문서는 자기 영역의 계약을 소유하고, 다른 영역의 계약은 다시 정의하지 않고 가리킨다.

| 문서 | 소유하는 내용 |
|---|---|
| `01-profiles.md` | `profile.yaml` 스키마, 폴더 역할, 엔티티·필드 정의, 계보 선언, 프리셋, 분석 플러그인 계약, 공통 엔티티와 내장 프로파일 `computational-sim`의 전체 정의, 프로파일 복제 규칙 |
| `02-vault-core.md` | 경로 해석, 노트 파일 모델과 패처, VaultWriter와 정책 표, `config/rules.yaml`, 생성 파일 해시, 감사 로그, Git 스냅샷·롤백, 동시성, 색인 스키마, 상태 위치 |
| `03-workers.md` | 워커 4종, 웹 클리퍼, knap 실행기, 알림, 생성 노트의 형식(가져오기 노트, 후보, 지식 노트, 점검 보고서) |
| `04-claude-mcp.md` | ClaudeService, 후보 추천과 Q&A의 요청·검증, MCP 서버와 연결 스니펫 |
| `05-api.md` | HTTP·WebSocket 경로와 요청·응답 형식, 오류 모델, 보안 미들웨어, 캔버스 백엔드 |
| `06-frontend.md` | 프론트엔드 구조, 고정 버전, 7개 화면과 공통 컴포넌트, 미리보기 파이프라인, 테스트 |
| `07-packaging-testing.md` | Dockerfile·compose, 환경 변수 표, 로컬 개발 환경, 저장소 구조, 테스트 전략과 Step 5 검증 표, 마일스톤, CI, README·CLAUDE.md 구성, 발표자료 준비 |

## 8. 마일스톤

`develop.md` 8장의 순서를 따르고, 단계마다 테스트를 통과한 뒤 다음으로 넘어간다. 단계별 완료 조건은 `07`에 있다.

1. 저장소 골격, 내장 프로파일, 샘플 데이터
2. 백엔드 코어, 가드레일, `knap`·클립 브리지·JSON Canvas 어댑터
3. 워커 4종, 웹 클리퍼, MCP 서버
4. React 워크스페이스
5. Docker 패키징과 종단 검증
6. 문서화, CI, 최종 보고(커밋 기록은 다시 쓰지 않는다)
7. 발표자료(Figma Slides)

단계마다 구현 계획을 따로 쓰고, 브랜치에서 작업해 테스트 통과 후 `main`에 병합한다. 원격 push는 요청이 있을 때만 한다.

## 9. 기본값으로 진행하는 항목

아래는 사용자의 선택에 따라 바뀔 수 있는 것이다. 사용자가 검토 없이 진행하도록 지시했으므로 기본값으로 구현하고, 하위 문서에 "(검토 필요)"로 표시한 값도 적힌 기본값을 쓴다. 대부분은 `profile.yaml`과 환경 변수로 나중에 바꿀 수 있다.

1. **Zotero 연동 범위.** 기본값: 직접 접속하지 않는다. 문헌 노트는 웹 클리퍼 또는 Zotero 내보내기 파일(BibTeX, CSL-JSON) 일괄 가져오기로 만든다. 실시간 연동을 원하면 워커와 설정이 추가된다.
2. **볼트 Git에 슬라이드 PNG와 분석 플롯을 넣을지.** 기본값: 넣지 않는다(원본에서 다시 만들 수 있고 저장소가 계속 커지는 것을 막는다). 볼트마다 `.labsb/vault.yaml`의 `git.track_generated_attachments`로 바꾼다. 넣으면 Git 원격 백업만으로 첨부까지 복원된다.
3. **`raw_path`를 상대 경로로 적는 규칙(D-13).** 발표자료의 예시는 `D:\…` 절대 경로였다.
4. **`computational-sim` 프로파일의 폴더 이름·추가 필드.** `01-profiles.md`에 "검토 필요"로 표시한 항목.
5. **`develop.md`, `schema.md`의 위치.** 기본값: Step 6에서 `docs/requirements/`로 옮겨 커밋한다.
6. **발표자료.** 기본값: 한국어, 16:9, 참고 발표자료와 비슷한 분량, 파일은 본인 팀의 Drafts. 서식 규칙은 `07`에 있다.

## 부록: 구현 반영 기록

승인된 설계와 구현이 다른 곳을 이 문서에 반영한 목록이다. 본문은 지금 동작만 적고, 무엇이 바뀌었는지는 여기에만 적는다.

| 절 | 바뀐 내용 | 이유 |
|---|---|---|
| 3. 전체 구조(워커) | 워커 4종을 `WorkerSupervisor`가 60초 틱과 작업 스레드 하나로 돌리고, 웹 클리퍼와 일괄 가져오기는 요청 안에서 실행한다는 문장을 더했다 | 구현된 작업 감독자의 구조(`backend/workers/supervisor.py`) |
| 3. 전체 구조(서비스 조립) | `install(ctx)`, `ServiceKey`, `ctx.services.find()`, 설치 순서, 수명 주기 시작·종료 순서를 적은 항목을 새로 넣었다 | 서비스 조립 방식이 설계에 없었다(`backend/main.py`의 `DEFAULT_SERVICE_INSTALLERS`, `backend/app_context.py`의 `ServiceRegistry`) |
| D-03 | 볼트 안에 쓰는 모듈에 `audit_log.py`(감사 로그 파일만)를 더하고, `git_manager.py`가 쓰는 것을 적고, 테스트가 정적 검사와 실행 중 감사 훅 검사 둘이라고 적었다 | 감사 로그와 롤백 보류를 각 모듈이 직접 쓴다(`test_vault_writes_only_through_writer.py`의 `ALLOWED_WRITERS`) |
| D-04 | `human_edit`에 보류된 생성본 채택을, `human_triggered`에 추천 실행(Track B)과 알림 확인 작업을 넣고, `agent` 행을 자동 실행 작업과 지식 노트 동기화로 고쳤다 | 코드가 고정한 주체(`api/approvals.py`, `core/notifications.py`, `workers/knowledge_linker.py`) |
| D-06 | 플러그인 신뢰 확인의 재확인, `plugins/` 아래 파일 제한, 실행 직전 해시 대조를 더했다 | Step 2 검토 api-security-1의 수정(`core/profile_files.py`, `plugin_runner.py`) |
| D-10(커밋) | "커밋 최대 두 개"를 경로별 `[agent-snapshot]`, 이미 쓴 경로의 `write_conflict`, `Lsb-Excluded`, 사용자 `.gitignore` 제외로 바꿨다 | Step 2 검토 paths-policy-1, writer-rollback-1, -2의 수정(`vault_writer.py`의 `_keep_foreign_change_out`, `git_manager.py`의 `snapshot_paths`, `_ignored_entries`) |
| D-10(호출 규칙) | 전역·시스템 설정을 읽지 않고 훅과 fsmonitor를 끈다는 문장을 더했다 | `git_manager.py`의 `_environment`, `_prefix` |
| D-10(추적 제외) | 고정 항목에 `.lsb-*.tmp`, `.DS_Store`를 더하고, 생성 첨부 폴더를 보호 규칙과 같은 합집합에 드는 모든 프로파일의 `{attachments}`로 적고, 프로파일 변경 때 다시 쓴다고 적었다 | `FIXED_EXCLUDE_ENTRIES`, `VaultState.refresh_git_excludes()`와 `AppContext.apply_profile_change()` |
| D-10(위험한 Git 설정) | 명령을 실행하게 하는 저장소 설정 키가 있으면 편입을 409 `adoption_unsafe_git_config`로 거부하고, 편입한 뒤에는 Git 상태 `unsafe_config`로 사람이 아닌 쓰기를 멈춘다는 항목을 새로 넣었다. `ok`가 아닐 때 `[human]` 커밋이 미뤄진다는 것도 적었다 | Step 2 검토 api-security-3의 수정(`git_manager.py`의 `_UNSAFE_CONFIG_KEY`, `vault_writer.py`의 `_suspension_reason`) |
| D-11 | `vault.yaml`의 볼트 id와 추적 여부, 회전한 감사 로그, `app_meta`, `instance.lock`, `home/`, `tmp/`의 쓰임을 더하고, 작업 기록은 메모리에 최근 200건만 둔다는 문단을 넣었다 | `vault_state.py`의 `StateLayout`과 마이그레이션, `workers/jobs.py`의 `HISTORY_LIMIT` |
| D-12 | 제외 대상을 점으로 시작하는 모든 경로, 합집합의 템플릿 폴더, 임시 파일 이름 패턴으로 고쳤다 | `vault_indexer.py`의 `_Exclusions`, `EXCLUDED_NAME_PATTERNS` |
| D-15 | 미리보기에서 한 번 가져와 15분 두고 저장은 그 결과를 쓴다는 문장을 더했다 | `POST /api/clip`을 미리보기와 저장으로 나눈 구현(`workers/web_clipper.py`의 `CLIP_TTL`) |
| D-18 | 분석 출처의 "버전"을 "코드 해시"로 고쳤다 | 플러그인 버전 필드는 없고 `analysis_runs.plugin_sha256`이 있다 |
| D-20 | `build_mcp_server`, 두 설치 함수, 세션 관리자 시작 시점과 503, SDK의 Host·Origin 검사, stdio 명령과 `--app-url`, 앱이 꺼졌을 때의 안내를 더했다 | `mcp_server/mount.py`, `mcp_server/server.py`, `mcp_server/readers.py` |
| D-25 | 종료 때 작업 감독자가 20초 기다린 뒤 자식 프로세스 그룹을 끝내고, 버린 작업이 배치 잠금을 쥐면 30초 보장이 없다는 문장을 더했다 | `supervisor.py`의 `STOP_GRACE_S`, `stop_runner`. 이 경우의 처리는 정해지지 않았다 |
| D-27 | `.gitignore` 항목을 루트에만 걸리는 `/data/`로 고쳤다 | 앵커 없는 `data/`가 `backend/tests/data/` 픽스처까지 무시했다(저장소의 `.gitignore`) |
| D-29 | `clock.py`, `today_local()`, ruff 금지 규칙, 오프셋이 붙은 시각 표기를 더했다 | `core/clock.py`, `pyproject.toml`, `vault_indexer.py`의 `_local_mtime`(Step 2 검토 뒤의 R3 수정) |
| 5. 명세와 달라지는 점(`[agent-snapshot]` 행) | 경로별 `[agent-snapshot]`과 그 이유를 더했다 | D-10과 같은 수정 |
| 6. 공통 이름 규칙(환경 변수) | `LSB_DEV`를 더했다 | 앱이 읽는 환경 변수다(`backend/settings.py`) |
| 6. 공통 이름 규칙(불확실성 표기) | 색인, 표 조회 결과 행, SQL 뷰에서 `⟦?⟧`가 어떻게 보이는지 적었다 | `table_service.py`가 결과 행에 `⟦?⟧`를 넣는다(`Indexer.raw_properties_of()`) |
| 9. 기본값으로 진행하는 항목(2번) | 바꾸는 곳이 `.labsb/vault.yaml`의 `git.track_generated_attachments`라고 적었다 | `vault_state.py`의 `new_vault_mapping` |
| 머리말 | 요구 사항 원문과 스키마 기준의 링크를 `docs/requirements/`의 파일로 바꿨다 | Step 6에서 `develop.md`, `schema.md`를 `docs/requirements/`로 옮긴다(9장 5) |
| D-05 | 어시스턴트와 MCP 읽기 쪽 모듈의 import 그래프 테스트와, 그 검사에서 빠지는 `mount.py`를 적었다 | 새 인터프리터로 확인하는 테스트(`test_importing_assistant_loads_no_vault_writer_or_git_manager`, `test_mcp_reader_modules_load_neither_vault_writer_nor_git_manager`). `mount.py`는 `backend.api.errors`를 거쳐 두 모듈을 불러온다 |
| D-06 | 새 파일의 역할 폴더를 활성 프로파일에서 먼저 찾고 없으면 그 역할을 선언한 설치된 프로파일에서 찾는다는 문장을 더했다 | 코드가 그렇게 한다(`knowledge_store.role_folder()`, `web_clipper.py`의 `_inbox_folder()`). 소유자 쪽 결정으로 이 동작을 설계로 둔다 |
| D-10(실패 알림) | `writes_suspended`, `snapshot_failed`, `batch_commit_failed`가 닫히는 때를 적은 항목을 새로 넣었다 | `vault_writer.py`의 `resolve()` 호출과 `WorkerSupervisor`의 `on_writes_recovered`(Step 3 수정 3E의 G1) |
| D-10(읽을 수 없는 파일) | 읽을 수 없는 볼트 파일이 `[agent-snapshot]`을 실패시키고 `snapshot_failed`로 보이게 멈추는 것을 설계로 적었다 | 스냅샷이 파일을 건너뛸지 정해지지 않았다(3E 열린 문제 2). 소유자 쪽 결정으로 눈에 보이는 실패를 설계로 둔다 |
| D-14 | 일괄 가져오기 미리보기는 한 번만 실행되고(404 `import_expired`), 중간에 멈추면 409 `batch_partially_committed`로 알린다는 문장을 더했다 | `batch_import.py`의 `BatchPreviewStore.take()`와 `BatchPartiallyCommittedError`(Step 3 수정 3D의 F7) |
| D-18 | 확인으로 넣은 작업이 실패하거나 멈추면 알림이 열린 채 남고 다시 확인할 수 있다는 문장을 더했다 | `NotificationService.job_finished()`는 성공만 알림을 닫는다. 소유자 쪽 결정으로 이 동작을 설계로 둔다 |
| D-25(종료 시간) | 자식 프로세스 그룹의 2초 SIGKILL 유예, 마지막 `[human]` 커밋의 3초 잠금 대기와 건너뛴 편집의 다음 기동 커밋을 적고, "30초 보장이 없다"를 지웠다 | `proc.py`의 `KILL_GRACE_S`, `app_context.py`의 `FINAL_HUMAN_COMMIT_WAIT_S`, `VaultWriter.commit_human_edits(wait_s=…)`, `arm_human_commit_timer()`(3D의 F5) |
| 3. 전체 구조(서비스 조립, `ServiceKey`의 위치) | `ServiceKey`와 `ServiceRegistry`가 `backend/services.py`에 있고 `app_context.py`가 다시 내보낸다고 적었다 | Step 3 수정(3D)에서 키를 쓰기 모듈 없이 불러오도록 모듈을 나눴다(`backend/services.py`의 docstring) |
| D-06(역할 폴더의 실패 코드) | 웹 클리퍼의 실패는 `param_invalid`이고 PPT 가져오기와 점검도 `role_folder_missing`으로 실패한다고 적음 | `web_clipper._inbox_folder()`, `ppt_watcher._ImportRun._folder()`, `vault_auditor`의 `NO_FOLDER_CODE`; `03` 1.1과 맞춤 |
| D-27, D-33, 5. 명세와 달라지는 점, 6. 공통 이름 규칙(환경 변수) | 결정 D-33(기본 샘플은 실제 단백질 MD 데이터 `md` 세트, CC BY 4.0, `tbg` 세트는 회귀 테스트용)을 새로 넣고, D-27을 두 시드 폴더와 `SEED_SAMPLE_SET`으로 고치고, 명세와 달라지는 점에 샘플 세트 행을, 환경 변수 목록에 `SEED_SAMPLE_SET`을 더했다 | 소유자의 연구 분야(단백질 MD)에 맞는 실제 데이터로 첫 화면을 바꾸면서 기존 테스트의 입력은 그대로 두기로 했다. `backend/settings.py`의 `SampleSet`, `backend/app_context.py`의 `SAMPLE_VAULT_DIRS` |
| D-34(새로 넣음), D-33, D-27, D-28, D-06, D-07, D-13, D-04, 2·5·6·7·8·9장 | 결정 D-34(번들 샘플은 단백질 MD 하나, 내장 프로파일은 `computational-sim` 하나. `tbg` 세트, `evidence-lab`, `device-lineage-eln`, `raman_spectrum`, `iv_transport` 삭제)를 넣고, D-33을 샘플 데이터의 출처만 적는 결정으로 줄였다(`tbg` 회귀 세트 부분은 D-34가 대신한다). D-27을 시드 폴더 `sample_vault/` 하나로, D-28에 세 층이 한 샘플과 `computational-sim`(필요하면 그 복제본)으로 돈다는 문장을, D-06에 내장 프로파일이 하나이고 여러 프로파일은 사용자 복제본으로 생긴다는 문장과 공통 엔티티 규칙을 고쳤다. D-07, D-13, D-04, 엔티티 폴더 예를 `computational-sim`의 것으로 바꾸고, 환경 변수 목록에서 `SEED_SAMPLE_SET`을, 명세와 달라지는 점의 샘플 행을 내장 프로파일 행과 샘플 행으로 고쳐 쓰고 `folders`·`lineage_chain` 행을 바꾸고, 문서 구성, 마일스톤, 9장 4번에서 지운 프로파일을 뺐다 | 소유자의 요청(2026-12-07). `backend/settings.py`(`SampleSet`과 `SEED_SAMPLE_SET` 삭제), `backend/app_context.py`의 `SAMPLE_VAULT_DIR`, `backend/core/profile_registry.py`의 `BUILTIN_ORDER = ("computational-sim",)`, `profiles/` |
