# 프로젝트 구현 지시서: Lab Second Brain Web (도메인 확장형 연구용 Second Brain · AI Agent 웹 애플리케이션)

너는 시니어 풀스택·AI 시스템 엔지니어다. 아래 명세에 따라 **본인과 실험실 동료들이 매일 웹 브라우저(`http://localhost:8080`)에서 직접 사용하는 연구용 Second Brain & AI Agent 애플리케이션**을 설계, 구현, 테스트하고, GitHub에서 누구나 클론해 Docker로 실행할 수 있는 완성형 저장소로 구축하라.

---

## 1. 프로젝트 목표 및 설계 철학

### 1.1 핵심 목표: "코드는 공유하고, 연구 도메인은 각자 갈아끼운다"
- **Obsidian 데스크톱 앱 비의존 (Web-First):** 사용자는 Obsidian 앱을 설치하거나 플러그인을 수동 설정하지 않고도, 로컬 웹 애플리케이션(`http://localhost:8080`) 하나만으로 **노트 작성·검색·계보 시각화·PPT 근거 검토·데이터 분석·Claude Q&A**까지 일상 연구 기록의 전 과정을 수행한다.
- **Obsidian 오픈 포맷 완전 호환:** 모든 데이터는 여전히 로컬 폴더의 일반 Markdown(`.md`) + 평면 YAML Frontmatter + 오픈 표준 `.canvas` 파일로 저장한다(Single Source of Truth = 파일 시스템). 따라서 기존 Obsidian 사용자는 같은 폴더를 Obsidian으로 열어도 호환된다.
- **실험실 동료 공유를 위한 도메인 프로파일 분리 (Domain-Agnostic Architecture):**
  - 실험실 동료마다 다루는 시료·장비·계산 모델·데이터 포맷이 다르다.
  - 따라서 **노트 유형, 계보(DAG) 단계, YAML 속성 스키마, 노트 생성 템플릿, 교차 질의 프리셋, Python 분석 플러그인**을 코어 코드에 하드코딩하지 않고, 교체 가능한 **Research Profile Pack (`profiles/<profile_name>/`)** 으로 완전히 분리한다.
  - 동료는 저장소를 클론한 뒤 코어 코드를 수정할 필요 없이 본인 연구에 맞는 프로파일을 선택·복제하고, `.env`에 본인 볼트/데이터 폴더 경로만 지정해 `docker compose up`으로 바로 사용한다.
  - 향후 코어 기능 업데이트 시 `git pull && docker compose up --build`만으로 개인 볼트나 커스텀 프로파일 충돌 없이 도구를 최신화할 수 있어야 한다.

### 1.2 발표자료 기반 5대 불변 원칙 (반드시 코드로 강제)
1. **원본 데이터 외부 보관(Read-Only):** 원본 측정/시뮬레이션 데이터와 원본 `.pptx` 파일은 볼트 밖에 두고 읽기 전용(`:ro`)으로만 접근한다. 노트에는 `raw_path` 또는 `data_path` 경로 문자열만 기록한다.
2. **노트 1개 = 실물·사건 1개:** 측정/실행 1회, 시료·공정·문헌 각각을 독립 Markdown 노트로 관리한다.
3. **평면 YAML 속성 + 위키링크 관계:** 구조화 데이터는 노트 상단 평면 YAML Frontmatter에 기록하고, 객체 간 관계는 `[[노트 이름]]` 링크 필드로 표현한다.
4. **계산·제안과 판단의 분리 (Human-in-the-Loop):**
   - **AI·스크립트 영역:** 등록된 Python 플러그인 수치 계산 및 플롯 생성, PPT 슬라이드 이미지·텍스트 자동 수집, 웹 URL 본문 정제 수집, 근거 문장이 첨부된 지식 연결 후보 제안, 계보 무결성 및 주간 점검 보고.
   - **사람 전용 영역:** 과학적·물리적 해석 작성, LLM 추론 연결 후보의 승인(`approved`)/거절(`rejected`), 프로젝트 허브 핵심 근거 선별, 문헌 처리 단계(`imported → annotated → distilled → applied`) 승격.
5. **Git 기반 변경 이력 보존:** 에이전트가 볼트 파일을 생성·수정하기 전 자동 Git 스냅샷 커밋을 생성해 웹 UI에서 1클릭 롤백이 가능해야 한다.

---

## 2. `obsidianmd` 공식 오픈소스 생태계 활용 지시

Obsidian 데스크톱 앱 대신 웹 애플리케이션의 완성도와 포맷 호환성을 높이기 위해, `https://github.com/orgs/obsidianmd/repositories`의 다음 공식 MIT 오픈소스 도구·표준을 명시적으로 채택하라.

1. **`obsidianmd/jsoncanvas` (JSON Canvas 1.0 오픈 스펙):**
   - 시료/실험 계보도 및 연구 근거 보드를 React Flow(`@xyflow/react`)로 렌더링하되, 파일 저장 및 불러오기는 반드시 공식 **JSON Canvas (`.canvas`)** 스펙(`nodes` 타입 `file`/`text`/`group`, `edges`의 `fromNode`/`toNode`/`label`/`color`)을 준수한다.
   - 웹에서 노드 위치를 옮기거나 그룹을 편집해 저장하면 볼트 내 `90_Dashboards/*.canvas` 파일이 스펙에 맞게 갱신된다.
2. **`obsidianmd/knap` (`npm: knap` 템플릿 엔진 & CLI):**
   - Obsidian Desktop의 `Templater`를 대체하는 공식 템플릿 엔진으로 사용한다.
   - 각 도메인 프로파일의 노트 템플릿을 `.knap.md` 형식으로 관리하고, 백엔드/웹 Quick-Capture에서 `knap render` 및 `knap validate`를 호출해 안전하게(임의 JS `eval` 없이) Markdown 노트를 생성한다.
   - CSV/JSON 실험 로그 파일로부터 다수의 노트를 한 번에 생성하는 **일괄 가져오기(`knap batch`)** 기능을 웹 UI에서 제공한다.
3. **`obsidianmd/pele` (`npm: pele` Mermaid 렌더러):**
   - 무거운 `mermaid.js` 대신 Obsidian 팀의 경량·무의존성 Mermaid→SVG 렌더러인 `pele`을 React 프론트엔드에 설치해 사용한다.
   - Markdown 노트 뷰어, 라이브 프리뷰, Claude Q&A 답변 내의 ` ```mermaid ` 코드 블록을 `pele`로 동기 렌더링하고, CSS 변수(`--pele-*`)를 앱의 다크/라이트 테마와 연동한다.
4. **`obsidianmd/defuddle` (`npm: defuddle` HTML-to-Markdown 파서):**
   - 웹 UI 상단에 **URL 클리퍼(Web Clip)** 기능을 제공한다. 연구자가 논문 웹페이지(arXiv, Nature 등), 문서, 프로토콜 URL을 입력하면 백엔드가 `defuddle` CLI(또는 Node 브리지 `defuddle` + `linkedom`)로 불필요한 내비게이션·광고를 제거하고 수식(MathML/LaTeX)·각주·메타데이터를 보존한 깨끗한 Markdown을 추출한다.
   - 추출된 JSON 메타데이터와 본문을 `knap` 문헌/참고자료 템플릿에 파이핑해 `00_Inbox/` 또는 `40_Literature/`에 즉시 저장한다.
5. **`obsidianmd/obsidian-skills` (개발 및 에이전트 포맷 기준):**
   - `CLAUDE.md`와 `README.md`에 `obsidianmd/obsidian-skills` (`claude plugin marketplace add obsidianmd/obsidian-skills`) 연동 가이드를 수록하고, 본 프로젝트가 생성·파싱하는 모든 `.md`(위키링크, 임베드, 콜아웃, YAML Properties), `.canvas`, `knap`, `defuddle` 출력이 해당 공식 포맷 규격과 어긋나지 않도록 테스트를 작성한다.
6. **`obsidianmd/obsidian-headless` (선택형 동기화 문서화):**
   - 기본 백업·동기화는 Git으로 구성하되, `README.md`의 고급 옵션 섹션에 Obsidian Sync 구독 사용자를 위한 `obsidian-headless` (`ob sync`) 연동 방법을 선택 사항으로 안내한다.

---

## 3. 기술 스택 및 Docker 배포 아키텍처

- **LLM 기본 제공자:** **Anthropic Claude** (`anthropic` Python SDK, `CLAUDE_MODEL` 환경변수 기본값은 최신 안정 Sonnet 계열 모델로 설정 가능).
  - `ANTHROPIC_API_KEY` 미설정 시에도 크래시 없이 웹 에디터, PPT 수집, Python 측정 분석, 계보 그래프, 교차 질의, 수동 승인/거절, Defuddle 클리핑, Knap 템플릿 렌더링이 모두 정상 동작하는 **No-Key / Local-Only 모드**를 지원한다.
  - Claude Code / Claude Desktop 사용자가 외부에서도 볼트를 조회·분석할 수 있도록 **선택형 로컬 MCP 서버**(`backend/mcp_server/server.py`, stdio 및 `/mcp` 엔드포인트)를 함께 제공한다.
- **백엔드:** Python 3.11+, FastAPI, Uvicorn, Pydantic v2, `watchdog`, `python-frontmatter`, `python-pptx`, `GitPython`, `numpy`/`scipy`/`matplotlib`, SQLite(빠른 검색·속성 필터링용 재구축 가능 캐시이며, 실제 SSOT는 항상 볼트 Markdown 파일).
- **Node 유틸리티 런타임 (컨테이너 내 포함):** Node.js 22+를 최종 런타임 이미지에 포함해 백엔드에서 `knap`과 `defuddle` CLI를 안정적으로 호출할 수 있게 한다.
- **PPT 이미지 렌더링:** Docker 이미지에 LibreOffice(headless) + `poppler-utils`(`pdftoppm`) 포함.
- **프론트엔드:** **React 18+**, TypeScript, Vite, Tailwind CSS, `lucide-react`, **CodeMirror 6**(`@codemirror/*` — Markdown/YAML/Knap 편집), **`pele`**(Mermaid 렌더링), `katex`(LaTeX 수식 렌더링), **`@xyflow/react`**(JSON Canvas 호환 계보도), **`@tanstack/react-table`**(Bases 스타일 다중 속성 필터·정렬 표).
- **Docker 단일 진입 배포:**
  - Multi-stage `Dockerfile`: Stage 1(Node 22로 React 빌드) → Stage 2(Python 3.11 + Node 22(`knap`, `defuddle` 전역 설치) + LibreOffice + Poppler + FastAPI).
  - FastAPI가 `frontend/dist` SPA와 `/api/*`, `/ws/*`를 **단일 포트 `http://localhost:8080`** 으로 서빙한다.
  - `docker-compose.yml`에서 `${RAW_DATA_PATH}:/data/raw:ro`, `${PPT_WATCH_PATH}:/data/ppt_watch:ro`로 마운트해 원본 변조를 컨테이너 레벨에서 차단한다.
  - `${VAULT_PATH}:/data/vault`와 `${USER_PROFILES_PATH}:/data/user_profiles`를 볼륨 마운트해 사용자 데이터·커스텀 프로파일이 컨테이너 재빌드 후에도 영구 보존되게 한다.
  - 개발 편의용 `docker-compose.dev.yml`(Vite HMR + Uvicorn reload)도 함께 제공한다.

---

## 4. 도메인 프로파일 시스템 (`profiles/`) — 동료 공유 핵심 설계

코어 앱은 `ACTIVE_PROFILE` 환경변수(또는 웹 UI 설정 화면의 프로파일 전환기)로 현재 연구자의 프로파일을 로드한다.

### 4.1 프로파일 패키지 구조
```text
profiles/
├── evidence-lab/                 # [내장 1] 발표자료 02장: 일반 실험·측정·PPT·문헌 중심
│   ├── profile.yaml              # 폴더 맵, 엔티티 타입, YAML 스키마, 교차 질의 프리셋, 분석 플러그인 매핑
│   ├── templates/                # *.knap.md (측정, 시료, 분석, 문헌, 프로젝트 허브 등)
│   └── plugins/                  # raman_spectrum.py 등 기법별 Python 분석 스크립트
├── device-lineage-eln/           # [내장 2] 발표자료 03장: protocol->flake->stack->device->cooldown->run 실물 계보
│   ├── profile.yaml
│   ├── templates/                # 6종 계보 노트 .knap.md 템플릿 + Quick-Capture 폼 정의
│   └── plugins/                  # iv_transport.py 등
└── computational-sim/            # [내장 3] 계산·시뮬레이션 연구 동료용 예시: codebase/protocol->system->input->sim_run->analysis
    ├── profile.yaml
    ├── templates/
    └── plugins/                  # trajectory_summary.py (CSV 시계열 통계·수렴 퀵룩 예시)
```

### 4.2 `profile.yaml` 선언 항목
- `id`, `name`, `description`
- `folders`: 숫자 폴더 체계 매핑 (`inbox`, `samples`, `measurements`, `analysis`, `literature`, `concepts`, `instruments`, `projects`, `ideas`, `dashboards`, `templates`)
- `entities`: 각 노트 타입별 `id_pattern`, `folder`, `template` (`.knap.md`), `required_fields`, `status_enum`, `parent_link_fields`(계보 방향성 정의)
- `lineage_chain`: 계보 무결성 검사 및 Canvas 자동 배치에 쓰이는 방향성 엣지 정의 (예: `protocol -> stack`, `flake -> stack`, `stack -> device`, `device -> run`, `cooldown -> run`)
- `query_presets`: 웹 UI 교차 질의 탭에 1클릭 버튼으로 표시할 필터/집계 쿼리 목록 (프로파일별로 자동 교체됨)
- `analysis_plugins`: `technique`/`kind` 값 → Python 플러그인 모듈 및 출력 YAML 필드 매핑
- **웹 UI 프로파일 복제/생성 위자드:** 동료가 웹 설정 화면에서 기존 프로파일을 복제(`Clone Profile`)해 본인 연구에 맞게 엔티티·속성·템플릿을 편집하고 `user_profiles/`에 저장할 수 있어야 한다.

---

## 5. 백엔드 코어, 가드레일 및 4대 워커 상세 명세

### 5.1 가드레일 정책 엔진 (`backend/core/guardrails.py`) — 최우선 구현
모든 에이전트/자동화 쓰기 요청은 이 미들웨어를 통과해야 하며, 위반 시 `GuardrailViolationError`를 발생시키고 감사 로그(`audit_log.jsonl`)에 기록한다. (단, 웹 에디터에서 **사람이 직접** 누르는 저장 요청은 `actor="human"`으로 구분해 사람 전용 노트 편집을 허용하되, `actor="agent"` 요청에는 아래 규칙을 엄격히 적용한다.)
- **노트 삭제 전면 금지 (`actor="agent"`):** 에이전트는 어떤 경로에서도 `.md` 파일 삭제 불가.
- **사람 해석 영역 보호 (`actor="agent"`):**
  - `40_Literature/@*.md`(`.import.md` 제외), `70_Projects/*.md` 본문, 분석 노트의 사람 작성 영역은 AI 쓰기 차단.
  - AI가 생성한 `.import.md`라도 상단 해시/수정 기록을 비교해 사람이 수동 편집했다면 덮어쓰기 차단.
- **수치 추정 금지:** LLM이 측정 YAML의 수치 필드를 직접 쓰는 API 호출을 차단하고, 등록된 Python 분석 플러그인의 결정론적 반환값만 YAML에 반영.
- **불확실성 표기 강제:** 파싱 실패·누락된 필수 메타데이터는 임의 추측 대신 `⟦?⟧`로 기록.
- **작업 전 자동 Git 스냅샷:** `GitSnapshotManager`가 모든 에이전트 배치 작업 직전 `git commit -m "[agent-snapshot] <action>"` 자동 실행.

### 5.2 워커 ①: 측정/실행 데이터 자동 분석 오케스트레이터 (`backend/workers/measurement_analyzer.py`)
- 볼트 내 `status: raw` 노트를 스캔하거나 웹 UI에서 사용자가 트리거할 때 실행.
- 활성 프로파일의 `analysis_plugins` 매핑에 따라 해당 Python 플러그인(`BaseAnalysisPlugin` 상속)을 실행해 수치 YAML 필드와 퀵룩 PNG(`_attachments/Analysis_Plots/`)를 생성하고 `status: processed`로 갱신.
- 품질 기준 미달 시 `quality: check`, 충족 시 `quality: ok` 설정.
- `raw_path`/`data_path` 누락 또는 이미 `processed` 상태인 노트의 덮어쓰기 시도 시 자동 실행을 중단하고 웹 알림 큐에 확인 요청을 등록.

### 5.3 워커 ②: PPT 자동 수집 감시기 (`backend/workers/ppt_watcher.py`)
- `watchdog`으로 `/data/ppt_watch`의 `.pptx` 생성·수정을 감지(파일 안정화 debouncing 적용).
- SHA256 해시 비교로 동일 내용 재저장 시 중복 실행 방지.
- `python-pptx`로 슬라이드 텍스트·발표자 노트를 추출하고, LibreOffice + `pdftoppm`으로 각 슬라이드를 `_attachments/PPT_Imports/<sha256>/slide-NN.png`로 저장(이전 버전 해시 폴더 보존).
- 파일명·본문에서 활성 프로파일의 ID 패턴을 파싱해 `30_Analysis/PPT_Imports/<프로젝트>/<대상ID>/<PPT이름>.import.md`로 생성(미확인 시 `_Unassigned` 분류 및 `⟦?⟧` 표시).

### 5.4 워커 ③: 2트랙 지식 연결 엔진 & 60초 승인 동기화 루프 (`backend/workers/knowledge_linker.py`)
- **트랙 A (자동 연결 — LLM 미개입):** PPT 본문에 직접 기재된 `[[위키링크]]` 및 Zotero 문헌의 DOI·전체 제목 정확 일치 항목을 대상 노트가 유일할 때만 `30_Analysis/PPT_Knowledge/`에 즉시 반영.
- **트랙 B (Claude 추론 후보 — 승인제):**
  - 볼트 내 `40_Literature`, `50_Concepts`를 로컬 검색(TF-IDF/BM25)해 상위 후보를 추출한 뒤 **Claude API**에 구조화 출력(Tool Use / JSON Schema)으로 연관성 후보를 요청.
  - Claude는 반드시 `slide_number`, `evidence_sentence`(슬라이드 원문 그대로), `target_note`, `reason`, `confidence`를 반환하며, 백엔드가 `evidence_sentence`가 실제 슬라이드 텍스트에 존재하는지 검증한 뒤 통과 항목만 `00_Inbox/PPT_연결검토/`에 `decision: pending`으로 저장.
- **60초 동기화 루프 + 즉시 웹 트리거:**
  - 60초마다(및 웹 UI 승인/거절 클릭 시 즉시) `decision`을 점검해 `approved`만 `30_Analysis/PPT_Knowledge/`에 반영, 기존 `approved`가 `rejected`로 바뀌면 다음 주기에 연결 해제.
  - 동일 PPT의 새 SHA256 버전 감지 시 이전 버전 `pending` 후보를 `invalidated: true`로 무효화.

### 5.5 워커 ④: 계보 무결성 검증 & 주간 볼트 점검 에이전트 (`backend/workers/vault_auditor.py`)
- 활성 프로파일의 `lineage_chain` 정의에 따라 전체 볼트의 방향성 그래프를 구축하고 ① 끊긴 링크, ② 계보 누락(예: 부모 링크 없음, 활성 소자의 누락 기록), ③ `raw_path`/`data_path` 공란, ④ 고아 노트를 탐지.
- 분석 대기(`raw`), 품질 확인(`quality: check`), 미검토 후보(`pending`), 계보 경고, 장비 이슈를 취합해 `90_Dashboards/Weekly_Audit_YYYY-MM-DD.md`로 저장.

### 5.6 웹 URL 클리퍼 & Knap 템플릿 서비스 (`backend/workers/web_clipper.py`, `backend/core/knap_runner.py`)
- `POST /api/clip`: URL을 받아 `defuddle parse <url> --json`으로 본문(Markdown)과 메타데이터(제목, 저자, 출판일, 수식 포함)를 추출하고, 사용자가 선택한 `knap` 템플릿으로 렌더링해 볼트에 저장.
- `POST /api/templates/render` 및 `POST /api/templates/batch`: `knap render` / `knap batch`를 통해 웹 폼 입력 또는 CSV/JSON 업로드로 규격화된 노트를 단일/일괄 생성.

---

## 6. React 웹 워크스페이스 상세 요구사항 (`http://localhost:8080`)

Obsidian 데스크톱 앱을 대체해 **매일 켜놓고 쓰는 연구 작업 공간**으로 설계한다. 다크/라이트 테마, 한국어/영어 전환, 전역 단축키 커맨드 팔레트(`Cmd/Ctrl + K`)를 지원한다.

1. **Daily Workspace & Note Editor (`/workspace`) — 메인 일상 작업 화면**
   - **3패널 레이아웃:** 좌측 볼트 폴더 트리 + 실시간 전문/YAML 검색 | 중앙 **Markdown + YAML Split 에디터/뷰어** | 우측 **백링크(Backlinks) · 아웃링크 · 관련 PPT 슬라이드 · 계보 요약 패널**.
   - **에디터/뷰어 기능:**
     - 상단 구조화 **YAML Properties 편집기** (평면 속성 추가/수정, 상태 드롭다운, `[[링크]]` 자동완성).
     - **CodeMirror 6** Markdown 편집 + 실시간 미리보기 (`[[위키링크]]` 클릭 이동, `![[이미지]]` 임베드, Callout, KaTeX 수식, **`pele` 기반 Mermaid 다이어그램 렌더링**).
     - `40_Literature/@citekey.md` 같은 사람 전용 노트는 웹에서 사용자가 직접 자유롭게 편집·저장(`actor="human"`).
   - **전역 빠른 생성 (`Cmd/Ctrl + K` 또는 상단 버튼):**
     - **Quick-Capture 모달 (`knap` 기반):** 활성 프로파일의 엔티티 템플릿 선택 → 필수 필드 입력(예: `status != dead` 소자만 드롭다운 제안 + 활성 쿨다운 자동 연결 + 파일명 규칙 자동 생성) → 노트 즉시 생성 및 열기.
     - **URL Web Clipper 모달 (`defuddle` + `knap`):** URL 붙여넣기 → 추출 결과 미리보기 → 저장 폴더/템플릿 선택 → 문헌/참고 노트 생성.
     - **CSV/JSON 일괄 노트 생성 (`knap batch`):** 실험 로그 CSV를 업로드해 측정/런 노트를 한 번에 생성.

2. **Overview & Weekly Audit (`/`)**
   - KPI 카드: 분석 대기(`raw`), 품질 재확인(`quality: check`), 승인 대기(`pending`), 계보 무결성 경고.
   - 원클릭 버튼: 주간 점검 즉시 실행, PPT 폴더 재스캔, 최근 Git 스냅샷 목록 및 Diff 미리보기 + 1-Click Rollback.

3. **PPT 근거 연결 검토 큐 (`/approvals`)**
   - `pending` / `approved` / `rejected` 필터링.
   - 좌측에 실제 렌더링된 **슬라이드 PNG 이미지**와 하이라이트된 **원문 근거 문장**, 우측에 대상 노트 내용 요약·SHA256 해시·연결 방식을 표시.
   - **승인(Approve)** / **거절(Reject)** 클릭 시 해당 마크다운 파일의 YAML `decision`을 갱신하고 즉시 `30_Analysis/PPT_Knowledge`에 동기화.

4. **데이터 분석 & Bases 교차 질의 테이블 (`/tables`)**
   - `@tanstack/react-table`로 선택한 노트 타입(측정, 런, 시료, 문헌 등)의 모든 평면 YAML 속성을 다중 필터·정렬·그룹핑 조회.
   - 활성 프로파일에 정의된 **교차 질의 프리셋**을 1클릭 탭으로 제공 (예: `device-lineage-eln` 프로파일에서는 `L < 500 nm 중 IcRn 상위 5개`, `고장 원인 분포`, `hBN 두께별 수율`, `레시피 버전별 수율 변화`, `특정 어휘 백링크 런` 등).
   - `status: raw` 행에서 바로 **Python 분석 실행** 버튼을 누르고, 사이드 드로어에서 퀵룩 그래프 PNG와 `raw_path`를 확인.

5. **계보도 & JSON Canvas 뷰어/에디터 (`/lineage`)**
   - `@xyflow/react`로 활성 프로파일의 계보 체인(`lineage_chain`)을 상태별 색상 배지와 함께 인터랙티브 시각화.
   - **공식 `.canvas` (`obsidianmd/jsoncanvas`) 양방향 입출력:** 볼트 내 `.canvas` 파일을 불러와 편집·저장하거나, 현재 계보 필터 결과를 새 `.canvas` 파일로 저장.
   - 특정 노드를 클릭하면 상위 조상(원인/프로토콜)과 하위 자손(파생 시료/측정/근거 PPT) 경로를 하이라이트.

6. **Claude 근거 Q&A 어시스턴트 (`/assistant`)**
   - 볼트 YAML 인덱스 + 본문/PPT/계보 검색 결과를 근거로 Claude와 대화하는 채팅 UI.
   - 답변에 포함된 `[[노트]]`, 슬라이드 번호, `raw_path` 배지를 클릭하면 우측 사이드 드로어에서 해당 노트 원문이나 슬라이드 PNG를 즉시 미리보기.
   - 답변 내 Mermaid 다이어그램은 `pele`로 즉시 렌더링.

7. **프로파일 · 가드레일 · 설정 (`/settings`)**
   - **Research Profile 관리:** 활성 프로파일 전환, 프로파일 복제(`Clone Profile`), `profile.yaml` 및 `.knap.md` 템플릿 구문 검증(`knap validate`) 및 편집.
   - **가드레일 시각화:** `config/rules.yaml`의 Read-Only 경로, AI Write 허용 경로, 금지 규칙, 최근 `audit_log.jsonl` 확인.
   - **동기화 · 연동 가이드:** Git 원격 저장소 푸시/스냅샷 상태, Claude 모델 설정, 로컬 MCP 연결 스니펫 복사 버튼.

---

## 7. GitHub 배포 저장소 구조

```text
lab-second-brain-web/
├── README.md                     # 3분 시작 가이드, 실험실 동료 온보딩(커스텀 프로파일 제작법), 아키텍처, MCP/Headless 안내
├── CLAUDE.md                     # Claude Code 유지보수 지침 및 obsidianmd/obsidian-skills 연계 규칙
├── LICENSE                       # MIT License
├── .gitignore
├── .env.example                  # ANTHROPIC_API_KEY, CLAUDE_MODEL, ACTIVE_PROFILE, VAULT_PATH, RAW_DATA_PATH, PPT_WATCH_PATH, USER_PROFILES_PATH
├── Dockerfile                    # Multi-stage (React build -> Python 3.11 + Node 22[knap,defuddle] + LibreOffice + Poppler)
├── docker-compose.yml            # 기본 실행 (http://localhost:8080, :ro 원본 마운트)
├── docker-compose.dev.yml        # 개발용 핫 리로드
├── config/
│   └── rules.yaml                # 전역 가드레일 정책
├── profiles/                     # 공유 가능한 도메인 프로파일 팩 (코어와 완전 분리)
│   ├── evidence-lab/
│   ├── device-lineage-eln/
│   └── computational-sim/
├── backend/
│   ├── main.py                   # FastAPI + SPA 서빙 + 백그라운드 워커 수명주기
│   ├── api/                      # notes, templates(knap), clip(defuddle), approvals, measurements, lineage(jsoncanvas), tables, assistant, profiles, git
│   ├── core/                     # guardrails.py, profile_loader.py, vault_indexer.py, git_manager.py, knap_runner.py, jsoncanvas.py, claude_client.py
│   ├── workers/                  # measurement_analyzer.py, ppt_watcher.py, knowledge_linker.py, vault_auditor.py, web_clipper.py
│   ├── mcp_server/               # server.py (선택형 Claude Code/Desktop MCP 인터페이스)
│   ├── requirements.txt
│   └── tests/                    # pytest (가드레일, JSON Canvas 스펙, Knap/Defuddle 래퍼, 워커, 프로파일 전환)
├── frontend/
│   ├── package.json              # react, vite, tailwindcss, @codemirror/*, pele, katex, @xyflow/react, @tanstack/react-table, lucide-react
│   ├── vite.config.ts
│   ├── tsconfig.json
│   └── src/
│       ├── pages/                # Workspace, Overview, Approvals, Tables, Lineage, Assistant, Settings
│       ├── components/           # MarkdownEditor, PeleMermaid, PropertiesEditor, CommandPalette, QuickCaptureModal, WebClipModal, LineageCanvas, CitationDrawer
│       └── api/
├── sample_vault/                 # 즉시 데모 가능한 샘플 볼트 (근거 연결 + 계보 6종 + 샘플 .canvas 포함)
├── sample_raw_data/              # 샘플 Raman CSV, IV CSV, 시뮬레이션 시계열 CSV
├── sample_ppt_watch/             # 테스트용 .pptx 생성 스크립트 + 샘플 .pptx
└── .github/
    └── workflows/
        └── ci.yml                # pytest + frontend typecheck/build + docker build 검증
```

---

## 8. 단계별 구현 및 검증 지시 (반드시 순서대로 진행)

각 단계를 구현한 뒤 테스트를 실행해 오류를 모두 해결하고 다음 단계로 넘어가라.

1. **Step 1 — 저장소 골격, 프로파일 3종 및 샘플 데이터 구축:**
   - 저장소 구조, `config/rules.yaml`, `.env.example`, 내장 프로파일 3종(`evidence-lab`, `device-lineage-eln`, `computational-sim`과 각 `.knap.md` 템플릿 및 Python 분석 플러그인), `sample_vault/`(샘플 `.canvas` 포함), `sample_raw_data/`, 샘플 `.pptx` 생성 스크립트를 작성한다.
   - `sample_vault/` 자동 Git 초기화 부트스트랩을 구현한다.
2. **Step 2 — 백엔드 코어, 가드레일 및 `obsidianmd` 어댑터(`knap`, `defuddle`, `jsoncanvas`) 구현:**
   - `guardrails.py`, `profile_loader.py`, `git_manager.py`, `vault_indexer.py`, `knap_runner.py`, `jsoncanvas.py`, `claude_client.py`를 구현한다.
   - pytest로 ① `actor="agent"` 노트 삭제·`@citekey.md` 쓰기·수동 수정본 덮어쓰기 차단, ② `actor="human"` 편집 허용 및 Git 스냅샷 생성, ③ `jsoncanvas` `.canvas` 직렬화/역직렬화 스펙 준수, ④ `knap validate`/`render` 동작을 검증한다.
3. **Step 3 — 4대 워커, Web Clipper 및 MCP 서버 구현:**
   - 측정 분석 오케스트레이터(프로파일별 플러그인 동적 로딩), PPT 감시·SHA256·PNG 추출기, 2트랙 지식 연결기 + 60초 승인 동기화 루프, 계보 무결성 검증 & 주간 점검기, `defuddle` 기반 URL 클리퍼, MCP 서버를 구현하고 pytest 통합 테스트를 통과시킨다(Claude API 호출은 Mock으로 스키마 검증).
4. **Step 4 — React 웹 워크스페이스 구현 (`pele` + CodeMirror + React Flow + TanStack Table):**
   - 7개 화면(`Workspace`, `Overview`, `Approvals`, `Tables`, `Lineage`, `Assistant`, `Settings`)과 `Cmd/Ctrl + K` 커맨드 팔레트, `QuickCaptureModal`(`knap`), `WebClipModal`(`defuddle`), `PeleMermaid`(`pele`), `.canvas` 양방향 연동 계보 뷰어를 구현한다.
   - `npx tsc --noEmit`과 `npm run build`를 무오류로 통과시킨다.
5. **Step 5 — Docker 패키징 및 End-to-End 시나리오 검증:**
   - Multi-stage `Dockerfile`과 `docker-compose.yml`을 빌드하고 컨테이너를 기동한다.
   - `http://localhost:8080`에서 ① 웹 에디터 노트 작성·Mermaid(`pele`) 렌더링·위키링크 이동, ② `knap` Quick-Capture 노트 생성, ③ 샘플 PPT 수집 → 추론 후보 검토 → 1클릭 승인 → `PPT_Knowledge` 반영, ④ `status: raw` 측정 분석 실행 → 플롯·YAML 갱신, ⑤ 계보 `.canvas` 로드/저장 및 교차 질의 프리셋, ⑥ 프로파일 전환 및 Git 롤백까지 전 과정을 검증한다.
6. **Step 6 — GitHub 배포 문서화 및 커밋 정리:**
   - `README.md`(실험실 동료가 본인 연구 프로파일을 만들어 5분 안에 시작하는 온보딩 가이드 포함), `CLAUDE.md`, `LICENSE`, `.github/workflows/ci.yml`을 완성한다.
   - 로컬 `git init` 및 깔끔한 초기 커밋을 생성하고, 사용자가 GitHub 원격 저장소에 푸시하는 명령어와 동료에게 공유할 체크리스트를 정리해 보고하라.

### 최종 보고 형식
구현 완료 후 다음을 요약해 보고하라:
1. 구현된 아키텍처와 `obsidianmd` 오픈소스(`jsoncanvas`, `knap`, `pele`, `defuddle`) 통합 내역
2. 테스트 및 빌드 검증 결과(`pytest`, `tsc`, `npm run build`, `docker compose`)
3. `docker compose up --build` 후 `http://localhost:8080`에서 확인할 핵심 일상 워크플로우 5가지
4. 본인이 먼저 운영한 뒤 실험실 동료가 본인 연구 데이터·프로파일을 연결해 쓰는 배포 가이드