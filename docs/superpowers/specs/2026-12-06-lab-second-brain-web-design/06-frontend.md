# 06. 프론트엔드

이 문서는 `frontend/`의 구조와 고정 버전, 앱 셸, 일곱 화면과 공용 컴포넌트, Markdown 미리보기 파이프라인, vitest 단위 테스트를 소유한다.
HTTP·WebSocket 계약(`05-api.md`), 프로파일과 폼 규칙(`01-profiles.md`), 값 타입과 충돌 규칙(`02-vault-core.md`), 생성 노트 형식과 알림(`03-workers.md`), Claude 오류 코드와 배지(`04-claude-mcp.md`), 이미지 빌드·CI·Playwright 스모크(`07`)는 이름으로만 가리키고 다시 정의하지 않는다.

## 1. 스택과 프로젝트 구조

### 1.1 고정 버전

`frontend/package.json`은 모든 의존성을 범위 기호 없이 정확한 버전으로 적고 `package-lock.json`을 커밋한다. 설치는 `npm ci --ignore-scripts`만 쓴다(D-25). `engines.node`는 `>=24`다. 아래 조합은 조사 단계의 증명용 앱에서 `tsc --noEmit`, `vitest run`, `vite build`가 통과한 것이다.

| 패키지 | 버전 | 쓰임과 고정 이유 |
|---|---|---|
| `react`, `react-dom` | 19.3.1 | UI |
| `react-router` | 8.5.3 | 라우팅. `react-router-dom` 8은 없고 `RouterProvider`는 `react-router/dom`에서 가져온다. peer가 React 19.2.7 이상, Node 22.22.0 이상이다 |
| `@tanstack/react-query` | 5.108.5 | 서버 상태(2.3) |
| `@tanstack/react-table` | 9.3.1 | Tables(9장). v9는 `useTable()`과 모듈 범위의 `tableFeatures()`를 쓰고 v8 예제와 맞지 않는다 |
| `@xyflow/react` | 12.12.1 | 계보와 캔버스(8장). 최신 13.x는 API가 달라 12.x에 고정한다(D-23) |
| `@dagrejs/dagre` | 3.1.4 | 계층 배치. MIT, gzip 17 kB다. `elkjs`는 EPL 라이선스와 gzip 453 kB 때문에 쓰지 않는다 |
| `@codemirror/state`, `view`, `language`, `commands`, `autocomplete`, `search`, `lint` | 6.7.6, 6.44.2, 6.13.1, 6.11.2, 6.20.4, 6.7.3, 6.9.8 | 에디터(5장). 래퍼 라이브러리 없이 직접 통합한다(D-23). `lint`는 조사에서 설치만 확인했고 5.1의 진단 표시에 처음 쓴다 |
| `@codemirror/lang-markdown`, `@codemirror/lang-yaml`, `@lezer/highlight` | 6.5.3, 6.1.3, 1.2.5 | Markdown·YAML 문법과 `classHighlighter` |
| `knap` | 0.6.0 | `knap/codemirror`의 `knapStreamParser`만 쓴다. D-23의 고정이고 `backend/node_tools/`의 `knap`과 같은 버전이어야 강조와 서버 검증의 문법이 같다 |
| `react-markdown`, `remark-gfm`, `remark-math`, `remark-frontmatter`, `rehype-raw`, `rehype-sanitize`, `unist-util-visit-parents` | 10.1.0, 4.0.1, 6.0.0, 5.0.0, 7.0.0, 6.0.0, 6.1.0 | 미리보기 파이프라인(3장). 뒤의 셋은 원시 HTML 파싱, 정화, 자체 rehype 플러그인의 순회다 |
| `katex` | 0.19.1 | 수식. `rehype-katex`는 쓰지 않는다. `overrides`의 `"katex": "$katex"`로 한 벌만 둔다. `remark-math`의 하위 의존성이 0.16.47(GHSA-238p-pmpm-9mq7)을 따로 끌어오기 때문이다 |
| `pele` | 1.13.0 | Mermaid(4장). D-23의 고정이다. 전체 진입점 `pele`를 따로 불러오는 청크에서 쓴다 |
| `cmdk`, `lucide-react` | 1.1.1, 1.88.0 | 명령 팔레트, 아이콘 |
| `typescript` | 6.0.3 | `npm install typescript`는 7.0.2(네이티브 컴파일러, JS API 없음)를 설치하고 `typescript-eslint` 8.74.0의 peer는 `<6.1.0`이다. D-23이 정확히 이 버전으로 고정한다 |
| `vite`, `@vitejs/plugin-react` | 8.4.1, 6.3.1 | 번들러 |
| `tailwindcss`, `@tailwindcss/vite`, `@tailwindcss/typography` | 4.3.5, 4.3.5, 0.5.20 | 스타일. `overrides`의 `"postcss-selector-parser": "^6.1.5"`는 typography가 6.0.10(GHSA-rj75-hqrm-r3gf)에 묶여 있어서다 |
| `vitest`, `jsdom`, `@testing-library/react`, `dom`, `user-event`, `jest-dom` | 5.1.2, 29.1.1, 16.3.3, 10.4.2, 14.6.14, 8.0.0 | 테스트. `jsdom` 31은 Node 24.1.0에서 `EBADENGINE`이고 `jest-dom` 8의 peer는 vitest 5다 |
| `eslint`, `typescript-eslint`, `eslint-plugin-react-hooks`, `prettier`, `@types/react`, `@types/react-dom`, `@types/node`, `@types/hast` | 10.16.0, 8.74.0, 7.1.1, 3.10.2, 19.3.3, 19.3.0, 26.6.11, 3.0.5 | 린트, 포맷, 타입 선언 |

- 넣지 않는 것: 클라이언트 상태 라이브러리(조사의 증명용 앱은 `zustand` 5.1.0을 썼지만 D-23이 넣지 않기로 했으므로 2.5의 `src/lib/store.ts`를 직접 만든다), i18n 라이브러리(2.6), 차트 라이브러리(9.3), 코드 구문 강조 라이브러리(3.3), DOMPurify(4장), 가상 스크롤 라이브러리(9.2), 요청 모의 라이브러리(10.1).
- 글꼴, 아이콘, KaTeX 글꼴은 모두 번들에 들어가고 앱이 스스로 다른 출처에 보내는 요청은 없다. 예외는 노트 미리보기가 그리는 `https:` 그림뿐이다(3.2). 브라우저 하한은 Tailwind 4의 Chrome 111, Safari 16.4, Firefox 128이다.

### 1.2 디렉터리

```text
frontend/
  index.html                 인라인 스크립트 없음(05 2.3의 CSP)
  package.json  package-lock.json  tsconfig.json  vite.config.ts  eslint.config.js  .prettierrc.json  .prettierignore
  src/
    main.tsx  router.tsx  nav.ts   진입점(QueryClientProvider, RouterProvider), 라우트 표, 노트 열기(2.1)
    README.md                모듈 지도. 폴더마다 내보내는 이름과 props를 코드에서 뽑아 적는다
    pages/                   Overview, Workspace, Approvals, Tables, Lineage, Assistant, Settings (.tsx, 각각 Component를 export)
    components/
      shell/                 AppShell, NavRail, StatusBanner, NotificationCenter, JobTray, CommandPalette, AdoptionGate,
                             ModalHost, Notices, useShellData.ts, useFeatureGates.ts, testing.tsx(테스트 전용)
      markdown/              MarkdownPreview, PeleMermaid, KatexMath, pipeline.ts, previewComponents.tsx, headings.ts,
                             rehypeWikilinks.ts, rehypeCallouts.ts
      editor/                MarkdownEditor, CodeEditor, PropertiesEditor, ConflictDialog, PendingDiffDialog, useNoteSession.ts,
                             ownWrites.ts, compare.ts, noteSearch.ts, knapValidation.ts, propertyValues.ts,
                             wikilinkCompletion.ts, knapOverlay.ts
      capture/               QuickCaptureModal, WebClipModal, BatchImportModal, FormFields, formState.ts, messages.ts
      workspace/             FileTree, SearchPanel, LinkPanel, RelatedSlides, workspaceModel.ts
      lineage/               LineageView, LineageCanvas, EntityNode, CanvasBoard, canvasNodes.tsx, LineageFilterBar,
                             LineageDetail, ExportCanvasDialog, filter.ts, canvasConflict.ts, useColorMode.ts
      tables/                EntityTable, NoteTable, FilterBar, PresetPanel, BarChart, ResultDrawer, cells.tsx, analysis.ts
      approvals/             CandidateList, CandidateReview, EvidenceText, SuggestDialog, evidence.ts, decks.ts
      assistant/             ChatThread, AnswerView, CitationBadge, CitationDrawer, ConversationList, QuestionForm,
                             TurnStatus, useAskStream.ts, preview.ts, text.ts
      overview/              KpiCards, AuditActions, AuditReports, SnapshotList, RollbackDialog
      settings/              ProfilesTab, ProfileFiles, ProfileErrors, PluginTrustDialog, GuardrailsTab, GitTab, ClaudeTab,
                             EnvTab, CopyButton, JsonView
      common/                Dialog, Drawer, Tabs, DiffView, NoteLink, NoteCombobox, SlideImage, StatusBadge, PathText,
                             EmptyState, ErrorPanel, styles.ts, useModalFocus.ts, useDebouncedValue.ts
    api/                     client.ts, sse.ts, events.ts, keys.ts, codes.ts, types.ts와 라우터별 모듈 17개
                             (system, notes, attachments, templates, clip, approvals, measurements, tables, lineage,
                             canvas, assistant, profiles, git, audit, ppt, guardrails, notifications)
    lib/                     ofm.ts, mermaid.ts, canvasFlow.ts, lineageLayout.ts, columns.ts, diff.ts, streaming.ts, store.ts
    i18n/                    en.ts, ko.ts, index.ts, parts/<영역>.ts(markdown, editor, workspace, tables, lineage, approvals,
                             assistant, overview, settings, capture)와 parts/types.ts
    styles/                  index.css, tokens.css, markdown.css, editor.css, pele.css, canvas.css, tables.css, assistant.css,
                             capture.css
    test/                    setup.ts, api.ts, ws.ts, shared.ts, routes.ts, backend-error-codes.json
```

- `api/types.ts`는 `05`의 `ts` 블록을 같은 이름으로 옮긴 손으로 쓴 타입이다. 운영 빌드에는 OpenAPI 경로가 없으므로(`05` 2.3) 생성기를 쓰지 않는다. `api/codes.ts`는 `05` 1.2의 오류 코드와 `backend/api/errors.py`가 더한 코드, 백그라운드 작업만 보내는 `03`의 작업 코드(`Job.error.code`, `last_run.error_code`, 알림 확인의 `reason`, PPT·분석 알림의 `code`), `03` 8.2의 알림 종류, `04` 1.4의 Claude 오류 코드, `01` 5장의 무결성 코드를 상수 배열로 둔다. 프로파일이 정하는 `audit_checks[].id`는 고정 코드가 아니므로 넣지 않는다.
- `api/`만 `fetch`, `WebSocket`을 부른다(`test/`의 모의 구현은 예외다, 1.3). `lib/`는 네트워크를 모르는 순수 함수이고 `lib/store.ts`(2.5)만 React와 `localStorage`를 쓴다. 테스트 파일은 대상 옆에 `*.test.ts(x)`로 둔다. 화면 영역의 CSS는 `styles/` 아래 영역 파일에 두고 모두 `styles/index.css`가 가져온다. 상태 배지는 `common/StatusBadge` 하나를 Workspace, Tables, Lineage가 같이 쓰고, 분석 블록의 형태(`AnalysisBlock`)는 `lib/columns.ts`의 것 하나를 Tables와 Overview가 같이 쓴다. 컴포넌트 이름 `MarkdownEditor`, `PeleMermaid`, `PropertiesEditor`, `CommandPalette`, `QuickCaptureModal`, `WebClipModal`, `LineageCanvas`, `CitationDrawer`는 `develop.md` 7장의 이름 그대로다.

### 1.3 설정 파일과 스크립트

`tsconfig.json`은 하나다. create-vite의 solution 형식(`"files": []`와 `references`)은 쓰지 않는다. 그 형식에서는 `npx tsc --noEmit`이 아무 파일도 검사하지 않아 타입 오류가 있어도 종료 코드 0이다.

```json
{ "compilerOptions": {
    "target": "es2023", "lib": ["ES2023", "DOM", "DOM.Iterable"], "module": "esnext", "moduleResolution": "bundler", "jsx": "react-jsx",
    "types": ["vite/client", "node", "vitest/globals", "@testing-library/jest-dom"], "strict": true, "noEmit": true, "skipLibCheck": true,
    "allowImportingTsExtensions": true, "verbatimModuleSyntax": true, "moduleDetection": "force", "resolveJsonModule": true,
    "noUnusedLocals": true, "noUnusedParameters": true, "noFallthroughCasesInSwitch": true, "noUncheckedIndexedAccess": true,
    "erasableSyntaxOnly": true, "paths": { "@/*": ["./src/*"] } },
  "include": ["src", "vite.config.ts"] }
```

| 스크립트 | 명령 | 비고 |
|---|---|---|
| `dev` | `vite` | 포트 5173(`strictPort`). `server.proxy`가 `/api`, `/ws`(`ws: true`), `/mcp`를 `VITE_API_PROXY_TARGET`(기본값과 쓰임은 `07`)으로 넘기고 `changeOrigin`은 켜지 않는다(`05` 2.4) |
| `typecheck` | `tsc --noEmit` | `npx tsc --noEmit`과 같다. 테스트 파일과 `vite.config.ts`도 검사한다 |
| `build` | `tsc --noEmit && vite build` | 결과는 `frontend/dist`다(`05` 2.4가 서빙한다). `build.chunkSizeWarningLimit`는 800이다 |
| `test` | `vitest run` | `globals: true`, `environment: 'jsdom'`, `setupFiles: ['./src/test/setup.ts']`, `css: false` |
| `lint`, `format` | `eslint .`, `prettier --write .` | `tseslint.configs.recommended`와 `reactHooks.configs.flat.recommended`. `no-restricted-imports`와 `no-restricted-globals`로 `lib/mermaid.ts` 밖의 `pele`·`pele/*` 가져오기(4장)와 `fetch`·`WebSocket`을 막는다. 뒤의 것은 `src/api/**`와 `src/test/**`(10.1의 모의 구현)에는 걸지 않는다. Prettier는 `{"semi": false, "singleQuote": true, "printWidth": 120}` |

- `vite.config.ts`의 플러그인은 `react()`와 `tailwindcss()` 둘이고 별칭 `@`는 `./src`다. Tailwind 4는 `tailwind.config.js`와 PostCSS 설정이 없다.
- `styles/index.css`의 첫 줄은 `@layer theme, base, xyflow, components, utilities;`이고 React Flow의 CSS는 `@import '@xyflow/react/dist/style.css' layer(xyflow);`로 가져온다. v12의 CSS는 레이어가 없어서 그대로 가져오면 유틸리티 클래스를 이긴다.

## 2. 앱 셸

### 2.1 라우팅과 URL

`createBrowserRouter`에 셸 라우트 하나(`AppShell`)와 자식 일곱을 둔다. 자식은 모두 `lazy: () => import('@/pages/<이름>')`이고 페이지 모듈은 `Component`를 export한다. 셸 라우트에는 `HydrateFallback`을 둔다. 없으면 첫 페이지 청크가 올 때까지 빈 화면이다.

| 경로 | 페이지 | 질의 파라미터(모두 선택) |
|---|---|---|
| `/` | `Overview` | 없음 |
| `/workspace` | `Workspace` | `path`(볼트 기준 `.md` 경로), `q`(검색어) |
| `/approvals` | `Approvals` | `decision`, `source_path`, `path`(선택한 후보) |
| `/tables` | `Tables` | `type` 또는 `preset` |
| `/lineage` | `Lineage` | `root`(노트 경로), `canvas`(`.canvas` 경로) |
| `/assistant` | `Assistant` | `c`(대화 id) |
| `/settings` | `Settings` | `tab`(`profiles`, `guardrails`, `git`, `claude`, `env`), `profile` |

- 없는 경로는 셸 안의 `NotFound`다. 필터, 정렬, 패널 폭처럼 표에 없는 화면 상태는 URL에 넣지 않고 새로고침하면 사라진다. 다른 화면이 여는 순간에만 필요한 값은 URL 대신 react-router의 라우터 state로 넘긴다: `[[노트#제목]]`의 제목은 Workspace에 `{heading}`(3.2), Overview의 KPI 카드가 거는 필터는 Tables에 `{filters}`(6.3)로 간다.
- `CodeEditor`, `MarkdownPreview`, `PeleMermaid`, `KatexMath`, `LineageCanvas`, `CanvasBoard`는 `React.lazy`로 따로 나눈다. 셸의 `ModalHost`도 `QuickCaptureModal`, `WebClipModal`, `BatchImportModal`, `PendingDiffDialog`, `RollbackDialog`를 `React.lazy`로 불러오고, 청크를 받는 동안 골격만 있는 대화 상자를, 받지 못하면 `ErrorPanel`이 든 오류 대화 상자를 띄운다. 모호한 이름에서 고르는 `NoteChooser`만 진입 청크에 둔다. 진입 청크에는 CodeMirror, pele, KaTeX, React Flow, dagre, react-markdown이 들어가지 않는다. 진입 청크의 크기 한도는 정하지 않았다. 증명용 앱은 gzip 131 kB였고, 지금 빌드의 진입 청크는 590 kB, gzip 약 189 kB다(`vite build` 보고값, 589.69 kB / gzip 188.76 kB).
- 노트를 여는 코드는 `nav.ts`의 함수만 쓴다. `openNote(path, heading?)`는 `/workspace?path=`로 가고, `openVaultPath(path, heading?)`는 `.md`를 Workspace에서, `.canvas`를 `/lineage?canvas=`로 열며, `openNoteByName(target, from?, subpath?)`은 3.2의 해석을 거친다. `heading`은 URL에 넣지 않고 라우터 state `{heading}`로 넘긴다.

### 2.2 API 클라이언트

```ts
class ApiError extends Error { status: number; code: string; details: Record<string, unknown> | null; requestId: string | null }
function apiGet<T>(path: string, query?: Query, opts?: { signal?: AbortSignal }): Promise<T>
function apiSend<T>(method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string,
  opts?: { query?: Query; body?: unknown; form?: FormData; ifMatch?: string; signal?: AbortSignal; timeoutMs?: number }): Promise<T>
```

- 주소는 같은 출처의 상대 경로만 쓴다. `apiSend`는 항상 `X-LSB-Request: 1`을 붙인다(D-01). 요청에 주체나 출처 필드는 넣지 않는다(D-04). `ifMatch`는 `If-Match: "<sha256>"`이 되고 그 값은 서버가 돌려준 `sha256`만 쓴다. 보낸 텍스트의 해시를 화면에서 계산하지 않는다(`05` 1.3).
- 2xx가 아닌 응답은 `05` 1.2의 봉투를 `ApiError`로 바꾼다. 봉투가 아닌 응답과 연결 실패는 화면 쪽 코드 `client_network`, `client_timeout`, `client_bad_response`로 만든다. 화면 문구는 `code`로 고르고(2.6) `message`는 보여 주지 않는다. 오류 표시에는 `request_id`를 함께 적는다. 봉투에 `request_id`가 없으면 `X-Request-ID` 응답 헤더를 쓴다. 2xx인데 JSON이 아니거나 2xx가 아닌데 봉투가 없으면 `client_bad_response`, `timeoutMs`가 지나면 `client_timeout`, 그 밖의 `fetch` 실패는 상태 0의 `client_network`다. 호출자가 `signal`로 끊으면 `AbortError`를 그대로 다시 던진다(TanStack Query의 취소). 절대 주소와 `//`로 시작하는 주소는 거부한다.
- GET은 `client_network`일 때만 한 번 다시 시도한다. 4xx는 다시 시도하지 않고, 쓰기 요청은 자동으로 다시 보내지 않는다. 그래서 `QueryClient`의 `retry`는 조회와 변경 모두 `false`다. 503 `index_not_ready`는 다시 시도하지 않고 2.3의 `status.changed`를 기다린다.

### 2.3 서버 상태와 WebSocket 무효화

서버 값은 모두 TanStack Query가 갖는다. 기본값은 `staleTime: 30_000`, `refetchOnWindowFocus: false`, `retry: false`다. 키는 `api/keys.ts`의 팩토리만 만들고 형태는 `[영역, 자원, 인자]`다. 볼트 영역은 `notes`, `search`, `links`, `approvals`, `measurements`, `tables`, `lineage`, `canvas`, `audit`, `git`이고 그 밖은 `status`, `capabilities`, `settings`, `profiles`, `templates`, `assistant`, `guardrails`, `notifications`, `jobs`다. 쓰기 요청이 성공하면 응답으로 캐시를 바로 고치고 WebSocket을 기다리지 않는다. 자기 저장은 아래 `vault.changed`의 경로별 무효화를 건너뛰므로, 노트나 캔버스를 저장한 화면은 응답으로 `notes.file`·`canvas.file`을 고치고 그 경로의 `links`를 직접 무효화한다.

`AppShell`이 `ws://<location.host>/ws/events`(페이지가 `https:`이면 `wss:`)를 하나 연다(`05` 2.3의 CSP가 허용하는 주소가 이것뿐이다). 브라우저는 핸드셰이크에 헤더를 붙일 수 없으므로 `X-LSB-Request` 없이 열고 서버는 Host와 Origin만 검사한다(D-01, `05` 2.2). 끊기면 1, 2, 4, 8, 15초 간격(±20% 무작위)으로 다시 연결하고 `hello`를 받으면 간격을 처음으로 되돌린다. 연결이 열리는 것만으로는 되돌리지 않는다. 5초 넘게 끊겨 있으면(처음 연결도 같다) 상단에 "실시간 연결 끊김"을 띄운다. (검토 필요)

| 이벤트 | 처리 |
|---|---|
| `hello` | `['status']`를 `data.status`로 채우고 그 키를 뺀 모든 조회를 무효화한다. 열린 알림 목록도 이때 다시 받는다(`03` 8.3). `server_version`이 처음 받은 값과 다르면 "새 버전이 실행 중이다. 새로고침하라"를 띄운다 |
| `vault.changed` | 변경마다 캐시의 `sha256`이 `change.sha256`과 같으면 건너뛴다(자기 저장). 다르면 그 경로의 `notes.file`, `links`, `canvas.file`을 무효화한다. 목록 성격의 볼트 영역 키(트리, 검색, 이름 제안, 링크 해석, 승인, 측정, 표, 계보, 캔버스 목록, 점검 요약, Git)와 `links` 영역의 모든 키(노트 A가 바뀌면 노트 B의 백링크와 관련 슬라이드도 바뀐다)는 변경이 있는 첫 이벤트부터 500 ms 동안 모아 한 번 무효화한다. 자기 저장도 이 창을 연다. `overflow: true`면 볼트 영역 전부를 무효화한다. 열린 에디터는 5.4를 따른다 |
| `status.changed` | `['status']`를 바꾼다. `index`가 `building`에서 `ready`가 되면 볼트 영역 전부를 무효화한다 |
| `job.updated` | `['jobs']` 캐시의 같은 id를 바꾼다. 목록의 `state`·`kind` 필터에 맞지 않게 된 작업은 빼고, 새 작업은 첫 페이지 맨 앞에 넣는다. 끝난(`succeeded`, `failed`, `suspended`) 작업은 `kind`로 무효화한다: `analyze`와 `analysis_scan`은 `measurements`·`tables`, `ppt_import`·`ppt_rescan`·`knowledge_sync`·`track_b`는 `approvals`·`links`, `vault_audit`는 `audit`. `failed`와 `suspended`는 `error.code`의 문구로 알린다 |
| `notification.created`, `notification.updated`, `notification.closed` | 열린 알림 캐시에 넣거나, 바꾸거나, 뺀다 |
| `profiles.changed` | `profiles`, `templates`, `tables`, `lineage`, `measurements`, `audit`, `status`와 모든 `notes.file`(`entity`와 `fields`가 프로파일에서 온다)을 무효화한다 |

### 2.4 전역 상태 표시

`AppShell`은 `GET /api/status`와 `GET /api/capabilities`를 먼저 받고, 그 값으로 기능을 미리 끈다. 끈 버튼에는 이유를 툴팁으로 적는다.

| 조건 | 표시 |
|---|---|
| `status.vault`가 `adoption_required` | 라우트 대신 `AdoptionGate`를 그린다. `GET /api/vault/adoption`의 미리보기와 프로파일 선택을 보여 주고 확인을 받아 `POST`한다. 미리보기는 백엔드가 주는 필드(`md_count`, `canvas_count`, `git_layout`, `adoptable` 등)를 그대로 표로 보여 주고 빈 값은 `—`로 적는다. 기존 Git 저장소의 작업 트리가 깨끗하지 않으면 `preview.dirty_paths`의 경로 목록과 "먼저 커밋하거나 되돌려라"를 보여 주고 확인 버튼을 끈다. 작업 트리가 깨끗해도 `preview.adoptable`이 거짓이면 "지금은 편입할 수 없다"를 띄우고 확인 버튼을 끈다. `POST`의 409 `adoption_dirty_worktree`는 `details.paths`로 같은 목록을 다시 그린다(`05` 3.1). `GET`이나 `POST`가 409 `adoption_unsafe_git_config`이면 `details.keys`의 저장소 설정 키 목록과 "호스트에서 지운 뒤(`git config --unset <키>`) 다시 시도하라"를, "다시 시도" 버튼과 함께 보여 주고 확인 버튼은 끈 채로 둔다 |
| `status.vault`가 `unavailable` | 전체 화면 오류와 `GET /api/settings`의 `paths.vault`. 설명은 `status.reason`이 첫 기동 시드의 이유(`seed_source_missing`, `02` 8.3)면 그 이유의 문구(`vaultUnavailable.reason.seedSourceMissing`. 앱에 샘플 볼트 `sample_vault/`가 없으니 이미지를 다시 빌드하거나 `SEED_SAMPLE_VAULT=false`로 두고 다시 시작하라는 안내)이고, 그 밖에는 "없거나 폴더가 아니거나 쓸 수 없다"는 공통 문구다 |
| `status.vault`가 `read_only` | 상단 띠 "읽기 전용". 에디터와 모든 쓰기 버튼을 끈다 |
| `git`, `audit`, `policy` 중 하나가 정상이 아님 | 상단 띠 "자동 쓰기 중단"과 원인. 원인 문구는 Git 상태(`locked`, `detached_head`, `operation_in_progress`, `unsupported_layout`, `unsafe_config`)마다 하나씩이고, 감사 로그와 정책 오류를 덧붙인다. 사람의 저장은 시도하고 503 `writes_suspended`가 오면 그대로 알린다 |
| `status.index`가 `building` 또는 503 `index_not_ready` | 상단 띠 "색인 생성 중". 색인을 읽는 영역은 골격만 그리고 준비되면 다시 받는다 |
| `status.active_profile`이 `null` 또는 409 `no_active_profile` | Quick Capture, 프리셋, Lineage, 분석 버튼을 끄고 Settings의 프로파일 탭으로 가는 링크를 준다. 지운 내장 프로파일을 활성으로 적은 예전 볼트도 이 상태로 열린다(`01` 12장) |
| `status.claude.enabled`가 거짓 | Assistant 입력과 Approvals의 "추천 실행"을 끈다. 문구는 `reason`(`no_api_key`)으로 고른다. 키를 넣는 화면은 없다(`04` 6장) |
| `capabilities.tools.knap`, `tools.clip_bridge`가 거짓 | 각각 Quick Capture·일괄 가져오기·템플릿 검증, 웹 클립을 끈다 |
| `capabilities.tools.ppt_render`가 거짓 | 슬라이드 이미지 자리에 "렌더링 불가"와 `tools.reasons`의 이유를 적고 슬라이드 텍스트는 그대로 보여 준다 |
| `capabilities.roots.raw.mounted`, `roots.ppt_watch.mounted`가 거짓 | 각각 분석 실행 버튼, "PPT 재스캔"을 끈다 |

- 표의 조건은 `useFeatureGates()`가 기능별 비활성 이유(없으면 `null`)로 모은다. 한 기능에 조건이 여럿이면 처음 걸린 이유를 쓴다. 볼트에 쓰는 기능은 모두 `read_only`일 때 꺼진다: Quick Capture와 일괄 가져오기(`read_only`, 활성 프로파일, `knap`), 웹 클립(`read_only`, `clip_bridge`), 분석 실행(`read_only`, 활성 프로파일, 원본 폴더 마운트), 점검 실행(`read_only`, 활성 프로파일), PPT 재스캔(`read_only`, PPT 폴더 마운트), 추천 실행(`read_only`, Claude). 템플릿 검증은 `knap`만, 프리셋과 계보는 활성 프로파일만 본다. 상태를 아직 받지 못했을 때는 끄지 않고 서버의 거절에 맡긴다.
- `NotificationCenter`는 헤더의 종 아이콘과 서랍이다. 개수는 `status.open_notifications`, 목록은 `GET /api/notifications`다. 문구는 `type`과 `params`로 만들고(2.6) `actions`에 있는 버튼만 그린다. 문구에 쓰는 `params`는 `code`(`error.<code>` 문구. 문구가 없는 코드는 `error.unknown`에 코드를 넣은 문구), `reason`, `generated_blocked`의 `pending_id`이고 경로, 반복 횟수, 시각은 따로 적는다. `ppt_failed`의 `code`는 덱 오류 코드 말고도 가드레일의 거부 코드(`default_deny`, `rollback_hold` 등)일 수 있고 같은 규칙으로 문구가 된다(`03` 8.2). 볼트 경로가 없는 알림에 `params.source_path`가 있으면(`ppt_failed`) 그 덱 경로를 고정폭 글자로 한 줄 더 적어 어느 덱인지 알 수 있게 한다(`sourcePathOf()`). `writes_suspended`, `snapshot_failed`, `batch_commit_failed`의 `reason`(`vault_<조건>`, `policy_error`, `audit_degraded`, `git_<상태>`)은 상단 띠와 같은 문구로 바꾸고 모르는 값은 받은 그대로 적는다. 확인이 작업을 시작하지 못하면 응답의 `reason` 코드를 `error.<code>` 문구로 "실행하지 않음"과 함께 알린다. 확인으로 시작한 작업은 성공해야 알림이 닫히므로, 작업이 실패하거나 멈추면 알림은 확인 버튼과 함께 목록에 남고 다시 확인할 수 있다(`03` 8.2). 모르는 `type`은 `error.unknown`이다. `generated_blocked`의 확인은 5.4의 `PendingDiffDialog`를 먼저 연다. `audit_ready`는 보고서 노트를, `plugin_untrusted`는 Settings의 프로파일 탭을 여는 링크를 붙인다.
- `JobTray`는 `GET /api/jobs`와 `job.updated`로 진행 중인 작업과 최근에 끝난 작업(20건)을 보여 준다. `batch_ids`가 있는 끝난 작업에는 배치마다 롤백 미리보기(6.3) 링크를 붙인다. 화면이 방금 시작한 작업은 `trackJob()`으로 트레이에 넣고, `failed`와 `suspended`로 끝난 작업은 `error.code`의 문구로 알린다.
- 토스트(`Notices`)와 모달(`ModalHost`)은 셸이 한 번 그린다. React 밖의 코드(`nav.ts`, 알림, 작업)도 2.5의 저장소에 `pushNotice()`나 `modal`을 넣어 띄운다.

### 2.5 UI 상태와 테마

- 브라우저에만 있는 상태는 `lib/store.ts`의 저장소 하나가 갖는다. 라이브러리 없이 `useSyncExternalStore` 위에 만들고 `getUi(): UiState`, `setUi(patch: Partial<UiState>): void`, `useUi<T>(select: (s: UiState) => T): T`를 내놓는다. `theme`(`light`, `dark`, `system`), `language`(`ko`, `en`), `panelWidths`는 `localStorage`의 키 `lsb-ui`에 JSON으로 두고, `paletteOpen`, `modal`(열린 모달과 그 인자: `quickCapture`, `webClip`, `batchImport`, `pendingDiff`, `rollbackPreview`, `noteChooser`), `notices`(토스트, `pushNotice(tone, text)`)는 저장하지 않는다. `toggleTheme()`은 `system`이면 지금 보이는 테마의 반대로 정한다. 저장된 값을 읽지 못하면 기본값으로 시작한다. 서버 값을 이 저장소에 복사하지 않는다.
- `applyTheme()`가 `<html>`에 `dark` 또는 `light` 클래스를 단다. CSP 때문에 인라인 스크립트를 쓸 수 없으므로 `main.tsx`가 첫 렌더 전에 부른다. Tailwind의 다크 변형은 `@custom-variant dark (&:where(.dark, .dark *));`다.
- 색은 `styles/tokens.css`가 `:root`와 `.dark`에 정하는 CSS 변수이고 `@theme inline`으로 Tailwind 색 이름에 잇는다. 변수는 `--surface`, `--surface-alt`, `--fg`, `--muted`, `--border`, `--accent`, `--accent-fg`, `--critical`, `--warning`, `--success`, `--mark`, `--canvas-color-1`…`--canvas-color-6`이다. 컴포넌트는 색 값을 직접 적지 않는다. `--canvas-color-N`은 JSON Canvas의 프리셋 색(1 빨강, 2 주황, 3 노랑, 4 초록, 5 청록, 6 보라)이고 계보의 상태 배지, 캔버스의 노드·엣지 색, Properties와 Tables의 상태 색이 같은 변수를 쓴다.
- pele의 색은 `.mermaid-block`에서 한 번 잇는다. pele의 SVG가 변수를 참조하므로 테마를 바꿔도 다시 그리지 않는다. `--pele-bg`는 엣지 라벨 뒤 조각에 쓰이므로 블록의 실제 배경색과 같아야 한다. 다이어그램 원문에 적힌 색은 테마를 따르지 않는다.

```css
.mermaid-block { background: var(--surface); max-height: 80vh; overflow: auto; --pele-bg: var(--surface); --pele-fg: var(--fg);
  --pele-muted: var(--muted); --pele-line: var(--fg); --pele-surface: var(--surface-alt); --pele-surface-alt: var(--surface); --pele-border: var(--border);
  --pele-accent: var(--accent); --pele-critical: var(--critical); --pele-error: var(--critical); --pele-font: inherit; }
.mermaid-block .pele-host a { font-weight: inherit; text-decoration: none; }
```

### 2.6 언어

- 메시지는 객체 두 벌이다(D-23). `i18n/en.ts`가 `as const`로 키의 원본이고 `i18n/ko.ts`는 `Messages`(값을 `string`으로 넓힌 `typeof en`) 타입이다. 키가 빠지면 컴파일되지 않는다. 셸과 공용 문구는 두 파일에 직접 두고, 화면 영역의 문구는 `i18n/parts/<영역>.ts`가 `<영역>En`(`as const`)과 `<영역>Ko`(`Widen<typeof <영역>En>`, `parts/types.ts`)로 나눠 갖는다. `en.ts`와 `ko.ts`는 이것을 같은 이름의 이름공간으로 붙이므로 키는 `<영역>.<키>`다. `lineage` 이름공간은 화면 문구와 `lineage.<code>` 문구를 함께 가지므로 코드 이름을 화면 키로 쓰지 않는다.
- `i18n/index.ts`는 `MessageKey`, `ParamsOf<Key>`, `translate(language, key, ...args)`, `useT()`를 내놓는다. 자리표시는 `{name}` 형식이고, 없는 키와 빠지거나 남는 인자는 컴파일 오류다. 두 언어의 자리표시가 같은지는 단위 테스트가 본다.
- 백엔드는 문장을 만들지 않는다. 화면은 코드로 문구를 고른다: `error.<code>`(`05` 1.2), `notification.<type>`(`03` 8.2, `params`가 인자), `claude.<code>`(`04` 1.4), `lineage.<code>`(`01` 5장), `clipWarning.<code>`(`03` 7.4), `mermaid.<code>`(4장). `api/codes.ts`의 모든 코드에 두 언어의 문구가 있는지 테스트가 본다. 같은 테스트가 `src/test/backend-error-codes.json`(`backend/api/errors.py`의 `STATUS_BY_CODE` 키와 일반 코드 `bad_request`를 정렬한 목록)의 코드마다 `ERROR_CODES`에 있고 두 언어의 `error.<code>` 문구가 있는지 본다(`test_i18n_every_backend_error_code_has_message`). 이 파일은 손으로 고치지 않고 저장소 루트에서 아래 명령으로 다시 만든다(`src/README.md`에도 있다). 백엔드가 코드를 더하면, 다시 만든 파일로 테스트가 실패하다가 새 코드를 `api/codes.ts`의 `HTTP_CODES`의 상태별 묶음에 넣고 `i18n/en.ts`, `i18n/ko.ts`에 `error.<code>` 문구를 더하면 통과한다.

  ```sh
  PYTHONPATH=. .venv/bin/python -c "import json; from backend.api import errors; \
  codes = sorted(set(errors.STATUS_BY_CODE) | {errors._GENERIC_CLIENT_ERROR_CODE}); \
  print(json.dumps({'source': 'backend/api/errors.py', 'codes': codes}, indent=2))" \
  > frontend/src/test/backend-error-codes.json
  ```

- `claude.<code>`에는 `04` 1.4의 코드에 더해 어시스턴트 스트림이 보내는 `conversation_not_found`, `index_not_ready`가 있다. 목록에 없는 코드는 `error.unknown`에 코드를 넣어 보여 주고 `request_id`는 2.2대로 따로 적는다. 일괄 가져오기의 행 코드는 `capture.rowCode.<code>`, 그다음 `error.<code>`에서 찾고 없으면 코드를 그대로 적는다(7.3).
- 프로파일이 주는 `LocalizedText`(`01` 2장)는 `localize(text, language)`로 고른다. 문자열이면 그대로 쓴다. 노트 내용, 필드 키, 경로는 번역하지 않는다. 언어를 바꾸면 `<html lang>`도 바꾼다. 처음 값은 `navigator.language`가 `ko`로 시작하면 `ko`, 아니면 `en`이다.

### 2.7 명령 팔레트

`CommandPalette`는 `cmdk`의 `Command.Dialog`다. macOS에서는 `metaKey`+`k`, 그 밖에서는 `ctrlKey`+`k`의 `window` `keydown`에서 `preventDefault()`하고 여닫는다. macOS의 Ctrl+K는 에디터의 줄 끝 삭제라 가로채지 않는다. 고정 명령은 화면이 직접 거른다(`shouldFilter={false}`). 라벨과 두 언어의 `keywords`에 입력이 들어 있는지를 대소문자 없이 본다. 조건이 맞지 않는 명령은 숨기지 않고 `disabledReason`과 함께 흐리게 보여 준다.

```ts
interface PaletteCommand { id: string; label: string; keywords?: string[]; icon?: LucideIcon; disabledReason?: string; run: () => void }
```

| `id` | 동작 | 쓸 수 있는 조건 |
|---|---|---|
| `nav.overview`, `nav.workspace`, `nav.approvals`, `nav.tables`, `nav.lineage`, `nav.assistant`, `nav.settings` | 그 화면으로 간다 | 항상 |
| `note.open:<path>` | 입력이 2자 이상이면 `GET /api/notes/names?q=&limit=20`(150 ms 지연)의 결과를 따로 묶어 보여 주고, 고르면 노트를 연다 | 색인 준비 |
| `note.search` | 입력을 `q`로 `/workspace?q=`를 연다 | 색인 준비 |
| `note.save` | 열린 노트나 캔버스를 저장한다 | 쓰기 가능, 고친 내용이 있을 때 |
| `capture.new`, `capture.entity:<type>`, `action:<id>` | `QuickCaptureModal`을 연다. 둘째는 그 엔티티의 폼을(`GET /api/templates`의 `quick_capture: true`마다 하나), 셋째는 프로파일의 빠른 동작 폼을 바로 연다(7.4) | 쓰기 가능, 활성 프로파일, `knap` |
| `clip.new`, `import.batch` | `WebClipModal`, `BatchImportModal`을 연다 | 쓰기 가능과 각각 `clip_bridge`, 활성 프로파일과 `knap` |
| `audit.run`, `ppt.rescan` | `POST /api/audit/run`, `POST /api/ppt/rescan` | 쓰기 가능과 각각 활성 프로파일, PPT 폴더 마운트 |
| `theme.toggle`, `language.toggle` | 테마와 언어를 바꾼다 | 항상 |

## 3. Markdown 미리보기

### 3.1 파이프라인 순서

`MarkdownPreview`는 `react-markdown`에 아래 순서의 플러그인을 건다. 7번까지가 정화이고 그 뒤의 플러그인은 텍스트 노드에서 요소를 만들 뿐 문자열을 HTML로 해석하지 않는다(D-24). 순서가 바뀌면 `test_preview_plugin_order_sanitises_before_decorating`이 실패한다. `source`는 `useDeferredValue`를 거치므로 입력이 빨라도 에디터가 막히지 않는다. 플러그인 순서는 `components/markdown/pipeline.ts`의 `previewPipeline()`이 정하고, 10번의 `components` 표는 모듈 상수이며 미리보기마다 다른 값은 React 컨텍스트로 받는다. 그래서 props가 바뀌어도 컴포넌트 타입이 같아 `PeleMermaid`가 다시 마운트되지 않고 `update()`된다.

| 순서 | 단계 | 하는 일 |
|---|---|---|
| 1 | `remark-parse` | CommonMark 파싱 |
| 2 | `remark-frontmatter`(`yaml`) | 맨 앞의 YAML 블록을 노드로 떼어 내 아무것도 그리지 않는다. 닫는 `---`가 없으면 블록으로 보지 않고 본문으로 그린다(오류는 5.2의 띠가 알린다) |
| 3 | `remark-gfm` | 표, 취소선, 체크 목록, 각주, 자동 링크 |
| 4 | `remark-math` | `$…$`, `$$…$$`를 `code.language-math`로 만든다 |
| 5 | `remark-rehype` | `react-markdown` 10.1.0은 변형과 관계없이 `allowDangerousHtml: true`를 강제하므로 원시 HTML이 `raw` 노드로 남는다 |
| 6 | `rehype-raw` | `note` 변형만. 원문의 HTML을 노드로 파싱한다. `model` 변형에서는 돌지 않으므로 `raw` 노드는 7번이 지운다 |
| 7 | `rehype-sanitize` | `defaultSchema`를 고치지 않고 쓴다. `script`, `iframe`, `video`, `svg`, `math`, `form`, `style` 요소, `on*`과 `style` 속성, `language-*` 밖의 `class`, `data-*`, `javascript:`·`data:` 주소가 사라지고 `id`와 `name`에는 `user-content-`가 붙는다 |
| 8 | `rehypeWikilinks`(자체) | 텍스트 노드의 `[[…]]`, `![[…]]`를 요소로 바꾼다(3.2) |
| 9 | `rehypeCallouts`(자체) | `> [!type]` 인용문을 콜아웃으로 바꾼다(3.3) |
| 10 | `components` | `a`, `img`, `pre`, `code`를 앱 컴포넌트로 그린다(3.2–3.4) |

```ts
interface MarkdownPreviewProps {
  source: string; variant: 'note' | 'model'; streaming?: boolean; className?: string   // source는 파일 전체 또는 본문, variant는 3.4, streaming은 3.5
  onOpenNote?: (target: string, subpath: string | null) => void
  noteExists?: (target: string) => boolean | undefined   // undefined는 아직 모름
  scrollTarget?: { heading: string; key: string } | null   // 그린 뒤 그 제목으로 스크롤한다. key마다 한 번(3.2)
}
```

### 3.2 위키링크와 임베드

파싱은 `lib/ofm.ts`의 `extractWikilinks()`, `embedSize()`가 하고 10.3의 공유 벡터로 백엔드와 같은 결과임을 확인한다. `code`, `pre`, `a`, `kbd`, `samp` 안의 텍스트는 건드리지 않는다. 대상이 빈 `[[ ]]`는 글자로 남는다.

| 원문 | 결과 |
|---|---|
| `[[대상]]`, `[[대상\|별칭]]` | `<a class="internal-link" data-target="대상">`. 글자는 별칭, 없으면 쓴 그대로다 |
| `[[대상#제목]]`, `[[#제목]]` | 위와 같고 `data-subpath="제목"`. 대상이 비면 지금 노트이고, `onOpenNote`를 부르지 않고 그 미리보기 안에서 `textContent`가 제목과 같은 첫 heading으로 `scrollIntoView()`한다. 다른 노트면 `openNoteByName(target, from, subpath)`이 제목을 라우터 state `{heading}`로 넘기고, Workspace가 이것을 `location.key`를 단 `scrollTarget`으로 미리보기에 주어 그린 뒤 한 번 스크롤한다. 에디터가 `edit` 모드이면 `preview` 모드로 바꾼다. 같은 링크를 다시 누르면 새 `key`라 다시 스크롤하고, 제목이 없으면 텍스트가 그려진 뒤 요청을 버린다. `#^블록` 참조는 노트만 연다 |
| `![[그림.png]]`, `![[그림.png\|300]]`, `![[그림.png\|300x200]]` | 확장자가 `png`, `jpg`, `jpeg`, `gif`, `webp`이면 `<img class="embed-image" loading="lazy" width height>`이고 `src`는 `/api/attachments/by-name?name=<encodeURIComponent(대상)>`이다. 불러오지 못하면(404 `attachment_not_found`, 409 `name_ambiguous`) 이름이 적힌 자리표시로 바꾼다 |
| `![[노트]]`, `![[문서.pdf]]`, `![[보드.canvas]]` | 임베드 아이콘이 붙은 보통의 내부 링크다(`is-embed`). 노트 끼워 넣기는 v1에 없다 |

- 내부 링크 요소에는 `href`가 없어 눌러도 주소가 바뀌지 않는다. `role="link"`와 `tabIndex=0`을 달아 Enter로도 연다.
- `noteExists(target)`이 `false`인 링크에는 `is-unresolved` 클래스를 붙인다. Workspace에서는 `GET /api/notes/links`의 `outlinks`가 이 값을 준다(`path`가 `null`이면 끊겼거나 모호하다).
- 내부 링크를 누르면 `onOpenNote`만 부르고 `href`로 이동하지 않는다. `onOpenNote`가 없으면 `from` 없이 `openNoteByName(target, undefined, subpath)`을 부른다. `openNoteByName(target, from?, subpath?)`은 `GET /api/notes/resolve?target=<대상>&from=<링크가 든 노트의 경로>`를 부른다(`05` 3.2). `from`은 노트 안의 링크에만 붙이고 어시스턴트 답변과 클립 미리보기에서는 뺀다. 응답의 `path`가 `.md`면 `openNote(path)`로 열고 `.canvas`면 `/lineage?canvas=`로 간다. 그 밖의 파일은 열지 않고 이름만 알린다. `ambiguous`가 참이면 "같은 이름의 노트가 여럿이다"를 알리고 `GET /api/notes/names?q=<대상>&kind=any`의 항목에서 고르게 한다(`NoteChooser`. 고른 노트도 같은 제목에서 열린다). 둘 다 아니면 "노트를 찾을 수 없다"를 알린다. 해석은 서버의 색인기가 하고(`02` 9.3) 화면은 이름을 비교하지 않는다.
- Markdown 링크 `[글](주소)`는 `http`, `https`, `mailto`만 `target="_blank" rel="noopener noreferrer"`로 연다. `#`로 시작하는 주소(GFM 각주와 그 되돌아가기 링크)는 같은 페이지 안의 앵커로 둔다. `.md`로 끝나는 상대 주소는 디코딩하고 `.md`를 뗀 이름과 `#` 뒤의 조각을 `subpath`로 `onOpenNote`를 부르고, 그 밖의 주소는 글자로 그린다. Markdown 그림 `![대체](주소)`는 `note` 변형에서 `https:` 주소와 볼트 상대 주소(디코딩하고 앞의 `./`와 `/`를 떼어 `by-name`으로 바꾼다)만 그린다. `http:` 주소는 CSP가 막으므로 링크로 바꾼다. 불러오지 못한 그림은 임베드와 Markdown 그림 모두 이름이 적힌 자리표시(`span.embed-missing`)로 바꾼다.

### 3.3 콜아웃, 수식, 코드 펜스

- **콜아웃**: 첫 줄이 `[!type]`, `[!type]+`, `[!type]-`인 인용문이다. `parseCallout()`이 `type`, 정규 이름, 접힘, 제목을 준다. 접힘 표시가 없으면 `<div class="callout" data-callout="<정규 이름>">`, 있으면 `<details class="callout">`(`+`는 `open`)이고 제목은 `.callout-title`이다. 정규 이름은 Obsidian의 13종(`note`, `abstract`, `info`, `todo`, `tip`, `success`, `question`, `warning`, `failure`, `danger`, `bug`, `example`, `quote`)이고 모르는 타입은 `note` 모양으로 그린다.
- **수식**: `pre > code.language-math`는 블록, 혼자 있는 `code.language-math`는 인라인이다. `KatexMath { tex: string; display?: boolean }`가 `trust: false`, `throwOnError: false`로 그린다(D-24). React가 비워 둔 요소에 `katex.render()`가 DOM 노드를 만들어 넣으므로 HTML 문자열을 넣는 일이 없다. 틀린 수식은 KaTeX가 원문을 오류 색으로 보여 준다. KaTeX와 그 CSS는 수식이 처음 나올 때 불러오고, 그동안은 TeX 원문을 글자로 보여 준다.
- **코드 펜스**: 언어가 `mermaid`이면 `PeleMermaid`(4장), 그 밖은 `<pre><code class="language-…">`다. 구문 강조는 v1에 없다. Obsidian 문법 `==강조==`, `%%주석%%`, `#태그`, `^블록-id`는 그리지 않고 글자 그대로 보인다.

### 3.4 내용의 출처에 따른 변형

| 내용 | 그리는 방법 |
|---|---|
| 볼트의 노트, 웹 클립 미리보기의 `markdown`, 캔버스 `text` 노드 | `variant="note"` |
| 어시스턴트 답변 | `variant="model"`. 원시 HTML을 파싱하지 않는다(6번 생략, `raw` 노드는 7번이 지운다). `img`는 만들지 않는다. Markdown 그림은 `http(s)` 주소면 새 탭 링크, 그 밖은 대체 글자로 바꾼다. 클릭 없이 주소가 불려 볼트 내용이 새는 것을 막는다(`05` 2.3). `[[이름]]`과 `![[…]]`는 `noteExists`가 `true`인 것만 링크이고 나머지는 쓴 그대로의 글자다(`04` 3.3) |
| 후보의 `reason`·`evidence_sentence`, `slide_text`, 인용의 `cited_text`, 오류 문구, Git `patch`, 감사 로그의 `details` | Markdown으로 해석하지 않고 JSX 텍스트로 그린다 |

`dangerouslySetInnerHTML`은 앱 코드 어디에도 쓰지 않는다. pele의 `mount()`가 자기 호스트 요소에 SVG를 넣는 것이 유일한 예외다(4장).

### 3.5 스트리밍 답변

- `api/sse.ts`의 `askAssistant(body, handlers, signal)`이 `fetch`와 `ReadableStream`으로 `04` 3.3의 이벤트를 읽는다(`EventSource`는 POST를 못 한다). 이 요청에도 `X-LSB-Request: 1`을 붙인다. 끝 이벤트(`done`, `error`, `disabled`)를 받으면 읽기를 멈춘다. 끝 이벤트 없이 스트림이 끝나면 `client_bad_response`, 도중에 끊기면 `client_network`이고 다시 시도하지 않는다. 이벤트를 답변에 접는 일(배지 합치기, `discard_partial`)은 `lib/streaming.ts`의 `applyAssistantEvent()`가 한다. `useAskStream`이 `text` 이벤트를 `requestAnimationFrame`마다 모아 세그먼트(`seg`)별 문자열에 붙이고(끝 이벤트는 바로 적용한다), 세그먼트마다 `MarkdownPreview variant="model" streaming`으로 다시 그린다. 닫히지 않은 코드 펜스는 CommonMark 규칙대로 코드 블록으로 보인다.
- **mermaid 펜스는 닫는 펜스가 온 뒤에만 그린다.** `lib/streaming.ts`의 `openFence(source): { lang: string } | null`이 열린 펜스를 알려 주고(한 줄씩의 판정은 `fenceStep()`이다), 그것이 `mermaid`이면 `MarkdownPreview`가 원문 끝까지 이어지는 마지막 블록을 "다이어그램 수신 중" 표시가 붙은 코드(`div.mermaid-pending`)로 둔다. 답변 화면은 따로 표시를 더하지 않는다. 부분 원문 123개 중 90개가 파싱 오류였으므로 중간 상태를 그리면 오류 표시가 깜박인다.
- 스트리밍 중의 `[[이름]]`은 글자다. `done` 뒤에(저장된 차례도 같다) 서로 다른 대상을 `from` 없이 `GET /api/notes/resolve`로 확인해 `path`가 있는 것만 링크로 바꾼다. 임베드(`![[…]]`)와 `[[#제목]]`은 확인하지 않는다. 링크를 누르면 Workspace로 가지 않고 그 노트를 `CitationDrawer`(6.7)에 연다.
- `citation` 이벤트의 배지는 세그먼트 `seg`의 끝에 붙인다. 한 답변 안에서 같은 배지(`note`는 `path`, `slide`는 `path`와 `slide_number`, `raw_path`는 `path`와 `field`가 같은 것)는 하나로 합친다(`04` 3.4).
- `error`의 `discard_partial`이 참이면 그린 답변을 지우고 문구만 남긴다. 거짓이면 답변을 남기고 아래에 오류를, `retryable`이면 "다시 시도"를 붙인다. `done`의 `stop_reason`이 `max_tokens`이면 "길이 한도에서 끊겼다"를 붙인다. `disabled`는 2.4의 비활성 표시로 바꾼다. 사용자가 멈추면 요청을 `abort()`하고 부분 답변을 지운 뒤 대화를 다시 읽는다. 다른 대화로 옮겨도 진행 중인 요청을 끊는다. `done`이면 `?c=<id>`로 옮기고 대화 목록과 그 대화를 무효화하며, 다시 받은 대화에 그 차례가 들어올 때까지 진행 중인 차례를 화면에 남겨 깜박이지 않게 한다. `disabled`이면 `status`를 무효화한다. 목록은 사용자가 맨 아래를 보고 있을 때만 따라 내려간다.

## 4. PeleMermaid

- **진입점**: `lib/mermaid.ts`만 pele를 가져오고 전체 진입점 `pele`를 쓴다(D-23). 종류를 골라 `register()`하지 않으므로 pele 1.13.0의 33개 종류(`gitGraph`, `journey`, `quadrantChart` 포함)를 모두 그리고, Obsidian이 그리는 다이어그램은 여기서도 그려진다. 동기 렌더이고, 빌드한 `PeleMermaid` 청크는 gzip 약 265 kB다(`vite build` 보고값). `PeleMermaid`가 `React.lazy`로 나뉜 청크라(2.1) 첫 화면의 진입 청크는 늘지 않는다. `pele`와 `pele/core`는 서로 다른 사본이라 한쪽의 등록과 `PeleError`가 다른 쪽에 보이지 않으므로 진입점을 섞지 않고, 1.3의 린트 규칙이 `lib/mermaid.ts` 밖의 가져오기를 막는다. 종류를 알아내지 못한 원문(다이어그램이 아닌 글, pele에 없는 종류)은 아래의 `unsupported-diagram` 오류로 보인다.
- **고정 옵션**(D-24): 값은 모듈 상수이고 다이어그램 원문, 노트, 프로파일에서 만들지 않는다. 원격 이미지를 그리지 않고 링크는 세 스킴만 남긴다.

```ts
export const MERMAID_OPTIONS = Object.freeze({ images: false, linkSchemes: ['http', 'https', 'mailto'], linkRel: 'noopener noreferrer' })
export type MermaidFailure = { code: 'unsupported-diagram' | 'syntax' | 'semantic' | 'limit' | 'internal'; message: string; line: number; column: number; snippet: string }   // line·column은 1부터, 위치가 없으면 0과 ''
export function renderMermaid(source: string): { ok: true; svg: string; type: string } | { ok: false; failure: MermaidFailure }   // DOM 없이 동기로 돈다. 테스트용
export function mountMermaid(host: HTMLElement, source: string, hooks: { onResult(failure: MermaidFailure | null): void; zoomLabels: ZoomLabels }): Mounted
export function describeMermaidError(error: unknown): MermaidFailure
interface PeleMermaidProps { source: string; className?: string; onOpenNote?: (noteName: string) => void; onOpenExternal?: (href: string) => void }
```

- **그리기**: 화면의 다이어그램은 `mount()`로 그린다. `PeleMermaid`는 `div.mermaid-block > div.pele-host`를 만들고 안쪽 요소는 pele의 것이다. React 자식과 `style`을 주지 않는다. 원문이 바뀌면 `Mounted.update()`, 사라질 때 `destroy()`를 부른다. 폭이 바뀌면 pele가 `ResizeObserver`로 다시 배치한다. 확대 버튼의 라벨은 `zoom: { labels }`로 넘기고 그 객체는 언어가 바뀔 때만 새로 만든다. 라벨이 바뀌면 `update(source, 새 옵션)`, 아니면 `update(source)`로 pele의 확대 상태를 유지한다. `lib/mermaid.ts`는 `Mounted`, `ZoomLabels` 타입도 다시 내보내므로 `PeleMermaid`는 타입조차 pele에서 가져오지 않는다.
- **정화기를 더하지 않는다.** pele는 모든 글자를 이스케이프하고 주소와 스타일을 걸러 SVG를 만든다. 조사에서 악의적 원문 49종을 `innerHTML`로 넣어도 스크립트, 이벤트 속성, 살아 있는 `javascript:` 링크가 없었다. CSP의 `script-src 'self'`가 그 뒤를 받친다.
- **오류 표시**: 오류가 나면 pele가 호스트 안의 `.pele-error` 요소에 자기 메시지(영어)를 `textContent`로 넣고 마지막으로 성공한 그림을 흐리게(불투명도 0.4) 남긴다. `PeleMermaid`는 바깥 요소에 `data-mermaid-state="error"`를 달고, `PeleError.code`로 고른 `mermaid.<code>` 문구와 줄·열을 호스트 밖에 JSX 텍스트로 더한다. pele가 아닌 예외는 `internal`이다. 블록마다 "원문 보기"(`details.mermaid-source`)로 코드를 펼칠 수 있다. 정상일 때 바깥 요소는 `data-mermaid-state="ok"`다. 원문이 50,000자를 넘으면 pele가 `limit`으로 거절한다.
- **링크 가로채기**: `.mermaid-block`의 `click` 한 곳에서 `closest('a')`를 찾아 항상 `preventDefault()`한다. `a.internal-link`는 `data-href`의 노트 이름으로 `onOpenNote`를 부른다(3.2의 해석을 거친다). `http:`, `https:`, `mailto:`는 `onOpenExternal`로 넘기고 기본 구현은 `window.open(href, '_blank', 'noopener,noreferrer')`다. 그 밖의 주소(상대 주소 포함)는 무시한다. `data-href` 값은 URL로 걸러진 값이 아니므로 `location`이나 `window.open`에 넘기지 않는다.
- **v1에서 하지 않는 것**: 라벨 안의 `$$수식$$`은 TeX 원문으로, `fa:` 아이콘은 빠진 채 보인다. 수식과 아이콘 해석기를 등록하지 않는다. 테스트에 필요한 jsdom 스텁은 10.2에 있다.

## 5. 에디터

### 5.1 `CodeEditor`

```ts
type NoteSuggestion = { label: string; insert: string; detail?: string }
type NoteSearch = (query: string, opts: { embed: boolean; signal: AbortSignal }) => Promise<NoteSuggestion[]>
interface CodeEditorProps {
  value: string; onChange: (value: string) => void; language: 'markdown' | 'yaml' | 'knap'
  dark?: boolean; readOnly?: boolean; className?: string; searchNotes?: NoteSearch; onSave?: (value: string) => void
  diagnostics?: { from: number; to: number; severity: 'error' | 'warning'; message: string }[]
}
```

- `EditorView`는 한 번만 만든다. 밖에서 바뀐 `value`는 전용 `Annotation`을 단 트랜잭션으로 넣어 `onChange`가 되돌아오지 않게 한다. `language`, `dark`, `readOnly`는 `Compartment`로 바꾼다. 색은 `syntaxHighlighting(classHighlighter)`가 붙이는 `tok-*` 클래스에 `styles/editor.css`가 입힌다. `Mod-s`는 `onSave`를 부른다. `diagnostics`는 `@codemirror/lint`의 `setDiagnostics`로 표시한다. props로는 커서를 옮길 수 없으므로 모듈이 `revealOffset(host, offset)`을 따로 내보낸다. `PropertiesEditor`의 "원문에서 고치기"(5.3)가 모듈을 동적으로 불러와 이것으로 커서를 그 줄로 옮긴다. 모듈은 이름 export와 default export를 함께 둔다.

| `language` | 대상 | 확장 |
|---|---|---|
| `markdown` | 볼트의 `.md` | `yamlFrontmatter({ content: markdown({ base: markdownLanguage, completeHTMLTags: false }) })`. frontmatter는 YAML로, 본문은 Markdown으로 강조된다 |
| `yaml` | `profile.yaml` | `yaml()` |
| `knap` | `templates/*.knap.md` | `markdown`의 확장에 `knapOverlay`를 더한다. `knapStreamParser`를 줄마다 돌려 `cm-knap-*` 장식을 얹는 `StateField`다. `StreamLanguage.define(knapStreamParser)`만 쓰면 Markdown과 YAML 강조가 사라진다 |

- **위키링크 완성**: `wikilinkCompletionSource(search)`는 커서 앞이 `/!?\[\[[^[\]\n|#]*$/`일 때 켜진다. `!`가 있으면 `embed: true`다. 서버가 순위를 정하므로 `filter: false`이고, 입력이 이어지면 앞의 요청을 `signal`로 끊는다. 뒤에 `]]`가 이미 있으면 다시 넣지 않는다. `markdownLanguage.data.of()`와 `yamlLanguage.data.of()` 양쪽에 등록한다. 한쪽만 하면 frontmatter 안에서 켜지지 않는다.
- Workspace가 주는 `search`는 `GET /api/notes/names`(`[[`는 `kind=note`, `![[`는 `kind=file`, `limit=20`)다. 빈 질의는 서버에 보내지 않는다(`[[`만 친 상태에서는 제안이 없다). `insert`는 `unique`가 참이면 `name`, 거짓이면 `path`이고 노트(`ext`가 `md`)만 `.md`를 뗀다. 첨부 파일은 Obsidian에서 확장자가 있어야 풀리므로 확장자를 남긴다(`05` 3.2, `NoteCombobox`의 `suggestionValue()`와 같다). frontmatter의 범위는 줄 단위로 찾고 BOM을 허용한다. frontmatter 안에서 `[[` 앞에 따옴표가 없으면 `"[[이름]]"`로 넣는다. 따옴표 없는 위키링크는 `02` 2.2의 `unquoted_wikilink`가 되기 때문이다.
- **Knap**: 강조는 검증이 아니다. 템플릿을 고치면 800 ms 뒤 `POST /api/templates/validate`를 부르고 `diagnostics`의 `line`, `column`(1부터)을 문서 위치로 바꿔 넘긴다. `knap`이 없으면 검증 없이 강조만 한다. (검토 필요) 경로가 `.knap.md`로 끝나는 파일은 `knap` 모드로 열린다. 검증 훅 `useKnapDiagnostics(text, enabled)`와 변환 함수 `knapDiagnosticsToEditor()`는 Settings의 프로파일 파일 편집(6.8)도 같이 쓴다.

### 5.2 `MarkdownEditor`

- 위에서부터 상태 띠, `PropertiesEditor`(접을 수 있다), 편집 영역이다. 편집 영역은 `edit`, `split`, `preview` 세 모드이고 폭이 1280px 이상이면 `split`으로 시작한다. 왼쪽 `CodeEditor`는 frontmatter를 포함한 파일 전체를, 오른쪽 `MarkdownPreview`는 같은 텍스트를 받는다. (검토 필요)
- 상태 띠가 알리는 것: `fm_state: "error"`와 `fm_error`의 문구, `generated`가 있는 생성 파일(`generated_by`와 "본문을 고치면 이후의 자동 갱신이 보류된다", `pending_id`가 있으면 "대기 중인 새 버전 보기"), 디스크 변경(5.4), 저장 실패. `read_only`가 `encoding` 또는 `too_large`이면 에디터 대신 이유와 경로만 보여 준다. 가드레일이 거부한 저장(403)은 `error.<code>` 문구와 `details.guardrail.rule`을 보여 준다.
- 저장은 명시적이다(`Mod-s` 또는 버튼). 자동 저장은 없다. Obsidian과 같은 파일을 번갈아 쓰는 상황에서 충돌 창을 넓히지 않기 위해서다. 고친 내용이 있는 채로 노트를 바꾸거나 창을 닫으면 확인을 받는다. (검토 필요) 노트를 바꾸는 이동(경로나 `?path=`가 바뀌는 것)은 react-router의 `useBlocker`로, 창 닫기는 `beforeunload`로 막는다. 휴지통으로 옮긴 뒤의 이동만 막지 않는다.
- `PropertiesEditor`의 `PATCH`가 진행되는 동안(같은 `notes.file` 키의 변경 요청이 있는 동안) 편집 영역은 읽기 전용이다. Workspace는 `MarkdownEditor`와 `LinkPanel`을 노트 경로마다 새로 만든다.

### 5.3 `PropertiesEditor`

입력은 `NoteDoc.properties`와 `NoteDoc.entity.fields`다. 행은 파일의 키 순서이고, 선언됐지만 파일에 없는 필드는 아래에 "추가할 수 있는 필드"로 놓는다. 값을 확정할 때마다(blur, Enter, 선택) 키 하나짜리 `PATCH /api/notes/properties`를 `If-Match`와 함께 보내고, 응답의 `sha256`과 `properties`로 바꾼 뒤 노트를 다시 읽어 편집 영역의 텍스트를 맞춘다. frontmatter를 화면에서 다시 직렬화하지 않고 `02` 2.3의 줄 단위 패처에 맡기기 위해서다. `status_colors`는 `FieldDef`에 없으므로 `GET /api/profiles/{id}`(`id`는 `NoteDoc.entity.profile_id`)의 `profile.entities[<type>].status_colors`에서 읽는다(`05` 3.12).

| 타입(선언, 없으면 `Property.type`) | 입력 | 보내는 `value` |
|---|---|---|
| `text` | 한 줄 입력 | 문자열 |
| `number` | 숫자 입력과 `unit` 표시 | 숫자 또는 `null` |
| `date`, `datetime` | `<input type="date">`, `<input type="datetime-local" step="1">` | `YYYY-MM-DD`, `YYYY-MM-DDTHH:MM:SS` |
| `bool` | 예, 아니오, 미정 | `true`, `false`, `null` |
| `enum` | `values`의 드롭다운. 목록에 없는 현재 값은 경고와 함께 남긴다. `status` 필드는 `status_colors`의 색 점을 붙인다(값 목록은 `status_enum`, `05` 3.2) | 문자열 |
| `link`, `link_list` | `NoteCombobox`(`link_list`는 칩과 함께). `GET /api/notes/names?q=&types=<link_to>`로 완성한다. `link_to`가 `any`이면(프로젝트 허브의 `key_measurements`, `key_analyses`, `ideas`, `01` 8.4) `types`를 빼고 제안에 타입을 함께 적는다. 없는 노트 이름도 받고(Obsidian과 같다) "없는 노트" 표시를 붙인다 | `"[[이름]]"`, `["[[a]]", "[[b]]"]` |
| `list` | 칩 입력 | 문자열 배열 |
| `path` | 한 줄 입력. 아래에 호스트 루트를 붙인 표시 경로를 적는다(D-13) | 루트 기준 상대 경로 |
| `unsupported` | 읽기 전용으로 `raw`를 보여 준다 | 보내지 않는다 |

- 편집 영역에 저장하지 않은 내용이 있으면 Properties는 읽기 전용이고 "저장한 뒤 편집"을 안내한다. 두 편집기가 같은 파일의 서로 다른 판을 고치지 않게 한다.
- `owner`가 `plugin` 또는 `system`인 필드는 자물쇠 표시와 함께 읽기 전용이다. 원문 편집은 막지 않는다. (검토 필요)
- `issue`가 `nested`, `multiline`, `unquoted_wikilink`인 행은 읽기 전용이고 "원문에서 고치기"가 그 줄로 커서를 옮긴다(5.1의 `revealOffset`, 미리보기 모드였으면 편집 모드로 바꾼다). `type_mismatch`는 `raw`와 경고를 보이고 고칠 수 있다. `uncertain`(`⟦?⟧`)은 "확인 필요"로 강조하고 입력란은 비워 둔다.
- `fm_state`가 `error`이면 패널 대신 오류 문구를 보여 주고 원문 편집만 된다. `none`이면 "속성 추가"가 첫 `PATCH`로 블록을 만든다.
- "속성 추가"는 키와 타입(`text`, `number`, `bool`, `date`, `datetime`, `link`, `link_list`, `list`)을 받아 `set: [{key, value, type}]`을 보낸다. 첫 값은 타입별 빈 값이다: `text`는 `""`, `list`와 `link_list`는 `[]`, 그 밖은 `null`. 삭제는 `remove: [key]`다. 키와 값의 검사는 서버가 하고 422의 코드(`02` 2.3의 `invalid_key`, `invalid_value`, `target_multiline`, `target_nested`, `comment_between_key_and_value`, `verification_failed`)를 그 행에 보여 준다.

### 5.4 저장, 충돌, 외부 변경

열린 노트마다 `{path, baseSha256, baseText, text}`를 갖고 `text !== baseText`이면 고친 상태다. 서버의 `NoteDoc`은 조회 캐시에만 두고, 이 초안은 텍스트가 디스크와 달라질 때만 만든다. 고치지 않은 버퍼는 캐시를 그대로 따라간다.

1. 저장은 `PUT /api/notes/file?path=`에 `If-Match: "<baseSha256>"`과 `{text}`를 보낸다. 성공하면 응답의 `sha256`이 새 `baseSha256`이다. `changed: false`도 성공이다. 성공하면 `notes.file` 캐시를 응답의 `sha256`과 보낸 텍스트로 고치고, 그 경로의 `links`와 `notes.file`(Properties를 새로 받기 위해)을 무효화한다. 경로별로 마지막으로 저장한 `sha256`을 기억해(`ownWrites.ts`) 자기 저장과 남의 변경을 가른다. 응답의 `fm_state`가 `error`이면 저장은 됐다고 알리고 상태 띠에 오류를 띄운다.
2. 409 `write_conflict`는 `ConflictDialog`를 연다. `details.current.text`(디스크)와 내 텍스트의 줄 단위 차이를 보여 주고 선택지는 넷이다.
   - **디스크 버전 불러오기**: 내 변경을 버리고 `current`로 바꾼다.
   - **직접 합치기**: 내 텍스트를 둔 채 `baseSha256`을 `current.sha256`으로 바꾸고 디스크 버전을 옆에 읽기 전용으로 띄운다. 고친 뒤 보통의 저장을 한다.
   - **내 것으로 덮어쓰기**: 확인을 한 번 더 받고 `If-Match: "<current.sha256>"`으로 다시 보낸다. 또 충돌하면 대화 상자를 다시 연다.
   - **닫기**: 아무것도 바꾸지 않는다.
3. `current`가 `null`이면 파일이 사라진 것이다. "같은 경로에 다시 만들기"(`POST /api/notes`)와 "버리기"만 준다. 만든 응답의 `filled_keys`가 비어 있지 않으면 서버가 빈 필수 키에 `⟦?⟧`를 넣은 것이므로 노트를 다시 읽고 그 키를 알린다(`05` 3.2). 자동 병합은 v1에 없다(D-09는 차이를 보여 주는 데까지다).
4. 차이는 `lib/diff.ts`의 `diffLines(a, b): DiffHunk[]`(의존성 없는 줄 단위 LCS)로 만들고 `DiffView`가 그린다. 한쪽이 5,000줄을 넘으면 차이 없이 두 텍스트를 나란히 보여 준다. (검토 필요)
5. `vault.changed`가 열린 경로를 가리키고 `sha256`이 `baseSha256`과 다르면: 고친 내용이 없을 때는 조용히 다시 읽어 바꾸고(커서 위치는 유지) "디스크에서 갱신됨"을 잠깐 띄운다. 고친 내용이 있으면 텍스트를 건드리지 않고 상태 띠에 "디스크에서 바뀌었다"와 "차이 보기"를 띄운다. "디스크에서 갱신됨"은 남이 바꾼 경우에만 띄운다. `removed`이거나 다시 읽기가 404 `path_not_found`이면 "삭제되거나 옮겨졌다"를 띄우고 버퍼는 남긴다.
6. 휴지통은 확인을 받고 `POST /api/notes/trash`를 `If-Match`와 함께 보낸다. 확인 문구에 복원은 파일 관리자나 Obsidian에서 한다고 적는다(`02` 6.1). 이름 바꾸기는 없다(D-30).
7. `PendingDiffDialog`는 `GET /api/pending/{pending_id}`의 `current`와 `proposed`의 차이를 보여 준다. "새 것 채택"은 그 알림의 `confirm`을 `If-Match: "<current.sha256>"`과 함께, "내 것 유지"는 `dismiss`를 부른다(`05` 3.14). "편집기에서 합치기"는 노트를 열고 `proposed`를 옆에 띄운다. 알림 센터에서 열면 노트가 아직 열려 있지 않을 수 있으므로, 비교할 텍스트를 작은 외부 저장소(`compare.ts`)에 넣은 뒤 `openNote(path)`로 연다. 알림은 열린 목록에서 `type`이 `generated_blocked`이고 `params.pending_id`가 같은 것으로 찾고, 없으면 차이 보기와 합치기만 준다.

## 6. 화면

### 6.1 공통 상태

| 상태 | 판정 | 표시 |
|---|---|---|
| 불러오는 중 | 조회가 대기 | 그 영역만 골격으로 그린다. 전체 화면 스피너는 첫 `status` 조회에만 쓴다 |
| 비어 있음 | 2xx이고 항목이 없음 | `EmptyState`: 이유 한 줄과 다음 행동 하나 |
| 오류 | `ApiError` | `ErrorPanel`: `error.<code>` 문구, `request_id`, 읽기 요청이면 "다시 시도". 다른 영역은 계속 동작한다 |
| Claude 비활성 | 2.4 | 해당 버튼만 끄고 이유를 적는다. 나머지 기능은 그대로다(D-19) |
| 렌더링 불가 | `ppt_render`가 거짓, `image_path`가 `null`, 404 `slide_not_rendered`, 그림 로드 실패, pele 오류 | `SlideImage`와 그림 자리표시가 이유를 적고 텍스트 대안(슬라이드 텍스트, 다이어그램 원문)을 보여 준다 |

색인 생성 중, 활성 프로파일 없음, 쓰기 중단은 2.4의 표를 따른다. 아래 각 화면은 여기에 없는 것만 적는다.

### 6.2 Workspace

| 영역 | 컴포넌트와 엔드포인트 | 내용 |
|---|---|---|
| 왼쪽 "파일" 탭 | `FileTree`, `GET /api/notes/tree` | 폴더는 접힌 채 시작하고 펼친 폴더의 자식만 그린다. 항목에 타입 아이콘, `generated_by` 배지, `fm_state: "error"` 경고를 붙인다. `truncated`이면 알린다. `.canvas`를 고르면 `/lineage?canvas=`로 간다 |
| 왼쪽 "검색" 탭 | `SearchPanel`, `GET /api/search`, `POST /api/tables/query` | "본문" 모드는 `q`(250 ms 지연), `mode`, `types`, `folder`로 전문 검색을 한다. `snippet`의 U+E000–U+E001 구간은 문자열을 잘라 `<mark>` 요소로 그린다. "속성" 모드는 `{field, op, value}` 행을 `TableQuery.filters`로 보내 YAML 값으로 찾는다 |
| 가운데 | `MarkdownEditor`(5장), `GET`·`PUT /api/notes/file`, `PATCH /api/notes/properties`, `POST /api/notes/trash` | 머리줄에 경로, 저장 상태, 저장·휴지통 버튼, 새 노트(Quick Capture)·웹 클립·일괄 가져오기 버튼. 노트를 고르지 않았으면 `EmptyState`, `path`의 노트가 없으면(404 `path_not_found`) 그 사실을 알린다 |
| 오른쪽 | `LinkPanel`, `GET /api/notes/links`, `/api/notes/related-slides`, `/api/notes/lineage-summary`, `POST /api/approvals/unlink` | 네 구역: 백링크, 아웃링크, 관련 PPT 슬라이드(자동 연결의 "연결 해제" 포함), 계보 요약 |

- 파일 트리는 중첩 목록(`role="group"`)과 들여쓰기 클래스로 그리고 인라인 `style`을 쓰지 않는다. 트리 항목과 이름 제안의 `ext`는 점 없는 소문자(`md`, `canvas`)다. URL의 `q`가 바뀌면 왼쪽을 "검색" 탭으로 바꾼다.
- 백링크는 `kind`(`property`는 `field`와 함께, `body`, `embed`)로 묶는다. 아웃링크의 `path`가 `null`이면 "끊김", `ambiguous`이면 "모호"로 표시한다. 방향마다 `truncated`를 알린다.
- 관련 슬라이드는 `SlideImage`(`GET /api/attachments/file?path=<image_path>`) 축소판, 덱 이름, 슬라이드 번호, `link_method`, `evidence_sentence`다. 누르면 가져오기 노트를 열고, `candidate_path`가 있으면 그 후보의 Approvals 링크를 붙인다. `slide_number`는 정수로 오고 화면은 `Slide 07`처럼 두 자리 이상으로 채워 적는다(`String(n).padStart(2, '0')`, D-16). Approvals 목록과 6.7의 `slide` 배지도 같은 표기다. 그림 주소는 받은 `image_path`를 쓰고 파일 이름을 화면에서 만들지 않는다.
- **자동 연결 해제**(D-17): `candidate_path`가 `null`이고 `link_method`가 있는 항목(후보 파일이 없는 Track A 자동 연결)에는 "연결 해제" 버튼을 둔다. 확인을 받은 뒤 `POST /api/approvals/unlink {import_path, slide_number, target_note: <열린 노트의 path>}`를 보낸다(`05` 3.6). `slide_number`는 받은 정수 그대로다. 201이면 그 노트의 `related-slides` 조회와 `approvals` 영역을 무효화하고 응답의 `sync` 작업을 `JobTray`에 올린다. 작업 감독자가 없으면 `sync`가 `null`이고, 그때는 해제만 저장되고 올릴 작업이 없다. 409 `auto_link_not_found`는 "이미 해제됐다"로 알리고 목록을 다시 받는다. 409 `note_exists`는 `details.path`의 후보로 가는 Approvals 링크를 보여 준다. 404 `deck_not_found`를 비롯한 그 밖의 오류는 토스트로 알린다. 해제한 연결은 Approvals의 `rejected` 탭에서 되돌린다(6.4).
- 계보 요약은 부모(필드별, 상태 배지), 자식(타입별 `total`과 앞 20개), `warnings`의 `lineage.<code>` 문구다. "Lineage에서 보기"는 `/lineage?root=<path>`다. `in_active_profile`이 거짓이면 다른 프로파일의 타입이라고 적는다.

### 6.3 Overview

| 영역 | 컴포넌트와 엔드포인트 | 내용 |
|---|---|---|
| KPI 카드 | `KpiCards`, `GET /api/audit/summary` | 큰 카드 넷: `pending_analysis`(분석 대기), `quality_check`(품질 확인), `pending_candidates`(승인 대기), `lineage_warnings`(계보 경고). 작은 카드 넷: `broken_links`, `data_path_issues`, `orphans`, `profile_issues`. `vault.changed`의 묶음 무효화(2.3)로 다시 받는다 |
| 작업 버튼 | `POST /api/audit/run`, `POST /api/ppt/rescan` | 202의 `Job`을 `JobTray`에 넣는다. 같은 작업이 돌고 있으면(`deduplicated`) 그렇게 알린다 |
| Git 스냅샷 | `SnapshotList`, `GET /api/git/snapshots?limit=20`, `/files`, `/diff` | 시각, `kind` 배지, 제목, `files_changed`, `rolled_back` 표시. 펼치면 파일 목록, 파일을 고르면 `patch`를 줄 머리 글자(`+`, `-`, `@`)로만 색을 입힌 평문으로 보여 준다 |
| 롤백 | `GET /api/git/rollback/preview`, `POST /api/git/rollback` | `batch_id`가 있고 `kind`가 `agent`이며 `rolled_back`이 아닌 행에만 버튼이 있다 |
| 점검 보고서와 알림 | `GET /api/audit/reports?limit=5`, 열린 알림 5건 | 보고서는 Workspace에서 연다 |

- 카드를 누르면: `pending_analysis`와 `quality_check`는 `/tables?type=<analysis.entity>`로 가고, 라우터 state `{ filters: [{ field, value: { kind: 'enum', anyOf: [값] } }] }`로 `state_field = pending_value` 또는 `quality_field = check` 필터를 건다(`lib/columns.ts`의 `TablesRouteState`와 `routeFilters()`가 읽고, 형태가 틀린 state는 버린다). 활성 프로파일에 분석 블록이나 `quality_field`가 없으면 그 카드를 끈다. `pending_candidates`는 `/approvals?decision=pending`, 나머지는 가장 최근 점검 보고서다. 보고서가 없으면 "점검 실행"을 권한다. 보고서 목록의 `date`, `profile`, `sha256`이 `null`이면 `—`로 적는다.
- 롤백은 버튼 한 번으로 미리보기 대화 상자(`RollbackDialog`)를 열고 확인 한 번으로 실행한다. 같은 대화 상자를 `JobTray`(2.4), 일괄 가져오기 결과(7.3), 결과 서랍의 `batch_id`(9.4)도 `ModalHost`를 거쳐 연다. 미리보기는 열 때마다 새로 받되(`staleTime` 0) 실행 중과 실행이 성공한 뒤에는 그 배치의 미리보기를 다시 받지 않는다(성공 때 `['git']` 무효화에서 자기 미리보기 키를 빼고 쿼리를 끈다. 다른 Git 쿼리와 `['jobs']`는 새로 받는다. 실행이 실패하면 다시 받는다), 미리보기가 성공하기 전, 되돌릴 경로가 없을 때, 실행 중, 쓰기가 막혔을 때는 실행 버튼을 끈다. 미리보기는 `reverted`, `skipped`, `conflicts`를 `reason`의 문구와 함께 보여 준다. `conflicts`는 사람이 고쳐서 되돌리지 않는 파일이고 강제 옵션은 없다(`05` 3.13). 실행 결과도 같은 형태로 보여 준다.

### 6.4 Approvals

| 영역 | 컴포넌트와 엔드포인트 | 내용 |
|---|---|---|
| 필터 | `GET /api/approvals` | `decision` 탭(`pending`, `approved`, `rejected`, `all`)에 `counts`를 적는다. `counts`에는 `all`이 없으므로 `all` 탭은 `pending + approved + rejected`다. "무효 포함"(`invalidated`), `link_method`, 덱(`source_path`), `q`(250 ms 지연) |
| 목록 | 같은 응답, 50건씩 | 대상 이름, 슬라이드 번호, `link_method`, `confidence`, `invalidated` 표시 |
| 왼쪽 근거 | `GET /api/approvals/detail`, `SlideImage`(`slide_image_path`) | 슬라이드 PNG와 그 아래 `slide_text`. `evidence_span` 구간을 `<mark>`로 감싼다. `slide_text`가 `null`이면(가져오기 노트나 그 슬라이드가 없어졌다) 텍스트 대신 그 사실을 알린다 |
| 오른쪽 대상 | 같은 응답 | 대상 노트의 제목·타입·경로(Workspace 링크), `target_excerpt`(평문), `target_sha256`, `link_method`, `source_path`, `source_sha256`, `content_hash`, `slide_hash`. `confidence`와 `reason`은 "모델 출력"이라고 표시하고 평문으로 그린다(`04` 2.4) |
| 결정 | `POST /api/approvals/decide`, `If-Match: "<candidate.sha256>"` | "승인", "거절". 응답의 `candidate`로 상세 캐시를 바꾸고 목록을 무효화한 뒤(자기 쓰기는 `vault.changed`가 건너뛴다) 다음 후보(없으면 앞 후보)로 넘어간다. 응답의 `sync` 작업은 `JobTray`에 올리고, `null`이면(작업 감독자가 없다) 올리지 않는다. 409 `write_conflict`와 `evidence_not_found`는 후보를 다시 읽고 "후보 파일이 바뀌었다"를 알리며 결정은 다시 보내지 않는다. 결정 버튼은 `read_only`이면 꺼진다 |

- `evidence_span`은 서버가 돌려준 `slide_text`(NFC로 정규화한 지금의 슬라이드 텍스트)의 코드 포인트 기준 오프셋이다(Python 문자열). `evidence.ts`의 `splitEvidence()`가 `Array.from(slide_text)`로 나눠 자른다. UTF-16 인덱스로 자르면 BMP 밖 문자가 있을 때 어긋난다. 범위를 벗어나거나 뒤집힌 구간은 강조하지 않는다.
- `evidence_span`이 `null`이면 "근거 문장이 지금의 슬라이드에 없다"를 띄우고 "승인"을 끈다(서버도 409 `evidence_not_found`로 막는다). `invalidated`만 참인 후보는 경고만 붙이고 승인할 수 있다.
- 승인된 후보의 "연결 해제"는 `decision: "rejected"`, 거절된 후보의 "다시 승인"은 `"approved"`를 보낸다. `pending`으로 되돌리는 것은 "편집기에서 열기"로 한다(`05` 3.6). 후보 파일이 없는 Track A 자동 연결은 `GET /api/approvals`에 나오지 않으므로 "연결 해제" 버튼은 Workspace의 관련 슬라이드(6.2)에 둔다. 해제하면 `decision: rejected` 후보가 생겨 이 화면의 `rejected` 탭에 나오고 "다시 승인"으로 되돌린다. 이 후보는 `reason`이 비고 `confidence`가 `null`이므로(`03` 5.2) "모델 출력" 구역을 그리지 않는다.
- "추천 실행"은 덱을 골라 `POST /api/approvals/suggest {source_path}`를 부른다. 덱 목록은 `POST /api/tables/query {type: "ppt_knowledge"}`의 `title`, `source_path`, `track_b_status`다(`03` 5.6. 이 값은 가져오기 노트가 아니라 지식 노트에 있다). `not_run`, `disabled`, `incomplete`, `done`, 모르는 값의 순서로 놓고 같은 묶음 안에서는 제목순이다. `source_path`가 없는 행은 뺀다. 같은 목록을 덱 필터도 쓴다. Claude가 비활성이거나 `read_only`이면 끄고 이유를 툴팁과 안내 글로 적는다.

### 6.5 Tables와 6.6 Lineage

Tables의 구성과 동작은 9장, Lineage와 캔버스는 8장에 있다. 두 화면 모두 활성 프로파일이 없으면 프리셋과 계보 대신 2.4의 안내를 보여 주고, Tables의 타입별 표와 Lineage의 캔버스 열기는 그대로 동작한다.

### 6.7 Assistant

| 영역 | 컴포넌트와 엔드포인트 | 내용 |
|---|---|---|
| 왼쪽 | `GET /api/assistant/conversations`, `DELETE …/{id}` | 대화 목록과 "새 대화". 삭제는 확인을 받는다 |
| 가운데 | `ChatThread`, `AnswerView`, `GET …/conversations/{id}`, `POST /api/assistant/ask` | 저장된 차례는 `display.segments`로, 진행 중인 차례는 3.5로 그린다. 입력란은 Enter로 보내고 Shift+Enter로 줄을 바꾼다. 한글 입력의 조합을 끝내는 Enter는 보내지 않는다. 길이는 서버처럼 코드 포인트로 세어 `limits.question_max_chars`까지이고 남은 글자 수를 적는다. 넘으면 보내기를 끄고 넘친 만큼을 보여 주며 자르지 않는다. 진행 중에는 "멈춤" 버튼이 있다 |
| 오른쪽 | `CitationDrawer` | 배지나 답변 안의 링크를 누르면 열린다 |

| 배지 | 서랍의 내용 |
|---|---|
| `note` | 배지의 제목(색인의 제목, 없으면 이름. `NoteDoc`에는 제목이 없다)과 경로, `GET /api/notes/file`의 본문을 그린 `MarkdownPreview variant="note"`, "Workspace에서 열기". 서랍 안의 링크는 그 노트를 `from`으로 해석한다. `missing: true`인 배지(어느 종류든)는 눌리지 않는 "삭제된 노트" 칩이다 |
| `slide` | `SlideImage`(`image_path`)와, 가져오기 노트 본문에서 `## Slide NN` 구역을 잘라 낸 텍스트, "가져오기 노트 열기". 구역은 `components/assistant/text.ts`의 `sliceSlideSection()`이 `^## Slide (\d{2,})$`로 나누고 숫자를 정수로 비교해 `slide_number`와 같은 것을 고른다(번호는 두 자리 이상, `03` 4.5). 슬라이드 텍스트는 코드 펜스 안에 있으므로(`03` 4.5) 펜스를 여닫는 줄과 그 안의 줄은 제목으로 보지 않는다. 펜스 판정은 `openFence()`와 같은 `fenceStep()`이라 세 칸까지 들여 쓴 펜스와 더 긴 펜스를 알아보고, 백틱 펜스의 정보 문자열에 백틱이 있으면 펜스로 보지 않는다. 배지의 글자는 6.2의 표기(`Slide 07`)다 |
| `raw_path` | `PathText`: `capabilities.roots.raw.host_display`에 `value`를 붙인 호스트 경로와 복사 버튼(D-13). `host_display`는 env 파일에 적힌 문자열 그대로라 상대 경로일 수 있고 화면은 고치지 않고 붙인다. 절대 경로가 적힌 값은 그대로 보이고 경고를 붙인다. 브라우저는 그 파일을 열지 않는다 |

- 배지의 툴팁은 `cited_text`를 평문으로 보여 준다. 답변의 mermaid 펜스는 `PeleMermaid`로 그린다(3.5의 규칙).
- Claude가 비활성이면 입력란을 끄고 `ANTHROPIC_API_KEY`를 `.env`에 넣고 다시 시작하라는 안내를 띄운다. 저장된 대화는 읽을 수 있다. `stale`인 대화는 읽기 전용이고 "새 대화로 계속"을 준다.
- 오류는 `claude.<code>` 문구다. "다시 시도"는 `error.retryable`이 참이고 코드가 다시 시도할 수 있는 목록(`04` 1.4의 `rate_limited`, `overloaded`, `timeout`, `upstream_error`, `network`와 스트림의 `index_not_ready`)에 있을 때만 붙인다. 스트림이 시작되기 전의 `ApiError`는 `client_network`일 때만 다시 시도를 준다. `conversation_too_long`, `conversation_stale`, `conversation_busy`, `conversation_not_found`에는 "새 대화 시작"을 붙이고, 누르면 실패한 질문을 입력란에 되돌려 놓는다.

### 6.8 Settings

| 탭 | 엔드포인트 | 내용과 동작 |
|---|---|---|
| 프로파일 | `GET /api/profiles`, `PUT /api/profiles/active`, `POST …/{id}/clone`, `POST /api/profiles/reload` | 카드마다 이름, `source`, `valid`와 `errors`, `trust`, 활성 표시. "활성화"는 색인을 다시 만들고 노트는 건드리지 않는다는 확인(`01` 12장)을 받는다. "복제"는 `new_id`와 이름을 받는다. "다시 읽기"는 호스트에서 폴더를 고친 뒤에 쓴다. 내장 프로파일에는 저장 버튼이 없고 "복제해서 고치기"를 안내한다 |
| 프로파일 › 파일 | `GET …/{id}/files`, `GET`·`PUT …/{id}/file`, `POST …/{id}/validate`, `POST /api/templates/validate`, `GET …/{id}/plugins` | `profile.yaml`은 `yaml`, 템플릿은 `knap` 모드의 `CodeEditor`다. `editable`이 거짓이면 읽기 전용이다. "검증"은 저장하지 않은 텍스트를 `files`로 보내 `ProfileLoadReport`를 목록으로 보여 준다. 템플릿 편집은 5.1의 Knap 검증을 같이 쓴다. 저장은 `If-Match`를 쓰고 422 `profile_invalid`는 `details.report`를 보여 준다(파일은 그대로다). 로드 오류는 메시지 목록이 없으므로(`01` 1.2) 코드, 경로, 로더의 원문 메시지로 적는다. 409 `write_conflict`는 편집기 아래에 디스크 버전과 내 텍스트의 `DiffView`, "디스크 버전 불러오기", 한 번 더 누르면 디스크의 `sha256`으로 다시 보내는 "내 것으로 덮어쓰기"를 붙인다. 새 템플릿은 이름(`templates/<이름>.knap.md`)을 받아 `If-Match` 없이 만들고, 이미 있는 이름이면 409 `file_exists`의 문구를 보여 준다. `plugins/*.py`는 경로, 크기, SHA-256, 확인 시각만 보여 준다 |
| 가드레일 | `GET /api/guardrails/rules`, `GET /api/guardrails/audit-log` | 위쪽은 `policy`와 `load_error`, 그리고 `rules`(`EffectivePolicy.describe()`의 모양)의 세 덩어리(`read_only_roots`, 클래스별 패턴과 허용 연산의 표인 `classes`, `protected_classes`)를 표로 그린다. 그 밖의 키(`version`, `writable_extensions`, `limits` 등)는 평문만 그리는 범용 JSON 표로 보여 준다. 정책 오류일 때 `rules`는 `{}`다. 아래쪽은 감사 로그 표다: `ts`, `result`, `origin`, `origin_detail`, `op`, `path`, `rule`, `code`, `commit`. `result`와 `origin`으로 거르고 `next_before_seq`로 더 받는다. 행을 펼치면 `details`를 평문 JSON으로 보여 준다. 고치는 기능은 없다 |
| Git | `GET /api/git/status`, `SnapshotList`(6.3) | `state`, `branch`, `head`, `dirty_files`, `remotes`, `upstream`, `ahead`. 상태가 `ok`가 아니면 2.4의 띠와 같은 원인 문구를 적는다. `unsafe_config`이면 `/api/git/status`가 원인 키를 알려 주지 않으므로, 설명과 함께 그 설정을 출처와 함께 나열하는 호스트 명령 `git -C <paths.vault> config --list --show-scope --no-includes`를 복사할 수 있게 보여 준다(키 목록은 편입 때의 409에서만 보인다, 2.4). push 버튼은 없다. `remotes`가 있으면 `git -C <paths.vault> push` 명령을 복사할 수 있는 글자로 안내한다(`paths.vault`가 상대 경로이면 compose 폴더에서 실행하라고 적는다) |
| Claude·MCP | `GET /api/settings` | `model`, `enabled`, `reason`, `last_error`의 문구(아는 코드면 `claude.<code>`, 아니면 받은 그대로). 키가 없으면 키를 어디에 넣는지 안내하고 입력란은 두지 않는다. MCP 스니펫 셋(`claude_code_http`, `claude_code_stdio`, `claude_desktop_json`)을 `{origin}`을 `window.location.origin`으로 바꿔 보여 주고 각각 복사 버튼(`navigator.clipboard.writeText`)을 붙인다 |
| 환경 | `GET /api/settings`, `GET /api/capabilities` | `env`, `paths`, `version`, `tools`와 `reasons`, 테마와 언어 선택. `paths`의 네 값(`vault`, `raw`, `ppt_watch`, `user_profiles`)은 `VAULT_HOST_PATH`, `RAW_DATA_HOST_PATH`, `PPT_WATCH_HOST_PATH`, `USER_PROFILES_HOST_PATH`에서 온 env 파일의 문자열이다. 상대 경로일 수 있고 받은 대로 보여 준다(D-13) |

- 탭과 고른 프로파일은 URL(`?tab=`, `?profile=`)에 두고, 모르는 `tab` 값은 `profiles`로 본다.
- 활성화가 409 `plugin_trust_required`이면 `details.files`의 경로, 크기, SHA-256을 대화 상자로 보여 준다. 확인하면 그 목록으로 `POST …/{id}/trust`를 부르고 다시 활성화한다. 취소하면 아무것도 바뀌지 않는다. 409 `plugin_files_changed`는 새 목록으로 대화 상자를 다시 그린다(`01` 11장).

## 7. 모달

### 7.1 `QuickCaptureModal`

1. **선택**: `GET /api/templates`의 `quick_actions`를 위에, `quick_capture: true`인 엔티티를 아래에 놓는다.
2. **폼**: `GET /api/templates/form`의 `FormSchema`를 `FormFields`가 그린다. `widget`별 입력은 `text` 한 줄, `select` 드롭다운(`values`의 라벨), `path` 한 줄과 호스트 표시 경로, `date`·`datetime` 날짜 입력, `number` 숫자와 `unit`, `tristate` 예·아니오·미정, `note`는 거르기 입력과 단일 선택, `notes`는 거르기 입력과 확인란 묶음, `list` 칩이다. `note`와 `notes`는 볼트 전체를 찾는 `NoteCombobox`를 쓰지 않는다(아래 3의 규칙). `name_input`이 있으면 맨 위에 "노트 이름" 입력란을 두고 `example`을 자리표시로 쓴다. `required`와 `name_token`을 표시한다.
3. **동적 선택지**: `note`와 `notes`의 선택지는 `POST /api/templates/link-options`에서만 온다(폼에서는 없는 노트를 가리킬 수 없다). `dynamic_options`나 `dynamic_default`가 참인 필드는 다른 값이 바뀔 때마다 200 ms 뒤에 다시 부른다. `default`는 사용자가 그 필드를 건드리지 않았을 때만 넣고(`dynamic_default` 필드에서 `default`가 `null`이면 건드리지 않은 필드를 비운다) `preferred`는 선택지 맨 위에 "추천" 표시와 함께 올린다. `title`이 `null`인 선택지는 이름만 적는다. 지연은 요청 본문의 JSON 문자열에 건다. 계 드롭다운의 `options_filter`(`status != retired`)와 그 계의 입력을 기본값으로 넣는 `default_query`가 이 경로로 동작한다(`01` 2.6, 3.3).
4. **미리보기**: 값이 바뀌고 400 ms 뒤 `POST /api/templates/preview`를 부른다. 다만 `name_token` 필드나 (`name_input`이 있는 생성 폼의) 노트 이름이 비어 있으면 부르지 않는다. 판단은 400 ms 지연된 요청 본문으로 한다(`nameTokenMissing()`). 그동안은 이전 미리보기의 이름과 경로를 숨기고 `capture.nameTokenMissing` 안내만 보인다. 서버가 `name_token_missing`이나 `invalid_name`으로 답할 요청이기 때문이다. 예상 `name`과 `path`, `filled_keys`("필수 값 N개가 `⟦?⟧`로 채워진다"와 키 목록), `auto_filled`, `warnings`, 접힌 읽기 전용 `text`를 보여 준다. 이름 토큰이 아닌 필수 필드가 비어도 막지 않는다(D-05). (검토 필요) `warnings`는 코드 없는 문자열이므로 백엔드의 `줄:열 CODE: 메시지` 형식을 읽어, 아는 knap 경고 코드(`INVALID_FILTER_INPUT`, `FILTER_WARNING`)는 `capture.templateWarning.<CODE>` 문구(줄과 열이 있으면 함께)로 바꾸고 모르는 코드와 자유 글은 받은 그대로 적는다. 원문은 툴팁에만 둔다.
5. **만들기**: `name_token` 필드가 비었거나, 미리보기가 오류거나, 요청이 진행 중이면 버튼을 끈다. `POST /api/templates/render`가 201이면 모달을 닫고 `openNote(result.path)`로 연다. 응답의 `filled_keys`가 비어 있지 않으면 "필수 값 N개가 `⟦?⟧`로 저장됐다"와 키 목록을 알린다(D-05). 409 `name_conflict`와 422의 폼 코드는 `details.field`의 입력란에 붙인다. 이름 토큰이 비었을 때는 미리보기를 부르지 않으므로 `name_token_missing`이 입력란에 붙는 일은 미리보기 단계에서는 없다.

### 7.2 `WebClipModal`

1. **주소**: `POST /api/clip/preview {url}`. 서버는 최악의 경우 40초가 걸리므로(arXiv에서 20초 가져오기 두 번, `03` 7.4) 화면의 시간 제한은 45초(`CLIP_TIMEOUT_MS`, `CLIP_SERVER_MAX_MS` + 5초)이고 취소할 수 있다. 기다리는 동안 스피너와 지난 초를 보여 주고, 10초가 지나면 "아직 가져오는 중"을 덧붙인다.
2. **미리보기**: `ClipPreview.result`의 제목, 저자, 연도, 게재처, DOI, 사이트, `word_count`, `math_count`와 `warnings`의 `clipWarning.<code>` 문구(`03` 7.4의 다섯 코드)를 보여 주고 `markdown`을 `MarkdownPreview variant="note"`로 그린다. 저자 누락, 날짜 없음, 수식 수, 단어 수는 조용히 빠진 내용을 사람이 잡는 자리이므로 숨기지 않는다(`03` 7.5).
3. **저장 위치**: `literature` 또는 `inbox`이고 처음 값은 `suggested_target`이다(D-15). `develop.md`의 "폴더/템플릿 선택"은 이 둘 중 고르는 것이고 템플릿은 위치가 정한다. `literature`는 `@<citekey>.import.md`, `inbox`는 `suggested_name`을 만들 이름으로 보여 준다. `citekey_conflict`나 `name_conflict`이면 그 값을 바꿀 때까지 저장을 막는다. `overrides`의 일곱 값(`title`, `authors`, `year`, `venue`, `doi`, `citekey`, `name`)을 고칠 수 있고, 바꾼 값만 보낸다.
4. **만들기**: `POST /api/clip/save`가 201이면 노트를 연다. 404 `clip_expired`는 "미리보기가 만료됐다"와 다시 가져오기 버튼을 준다. `not_html`의 `details.detail`이 `pdf`이면 초록 페이지 주소를 넣으라고 안내한다. 그 밖의 `ClipError.code`는 `error.<code>` 문구다.

### 7.3 `BatchImportModal`

1. **파일**: `.csv`, `.json`, `.bib`를 받는다. `limits.batch_max_bytes`를 넘으면 보내지 않는다. 엔티티와 형식(`csv`, `json`, `bibtex`, `csl_json`)을 고른다. 형식의 처음 값은 확장자이고 `bibtex`와 `csl_json`은 엔티티를 받지 않는다.
2. **미리보기**: `POST /api/templates/batch/preview`(multipart)의 `total`, `ok`, `errors`, `conflicts`, 만료 시각을 적고 행 표(`row`, `status`, `name`, `filled_keys`, `warnings`, `errors`)를 상태로 걸러 200행까지 보여 준다. `ignored_columns`의 열마다 필드 키 또는 "무시"를 골라 `column_map`으로 미리보기를 다시 부를 수 있다. 행의 `errors`와 `warnings` 코드는 2.6의 행 코드 규칙(`capture.rowCode.<code>`, `bad_datetime` 포함)으로, 경고 문자열은 7.1의 템플릿 경고 규칙으로 적는다. 422 `entity_not_importable`(프로젝트 허브처럼 사람만 쓰는 위치의 엔티티, `03` 2.3)은 엔티티 선택 옆에 문구로 알린다. (검토 필요) 413 `size_limit`은 일반 `ErrorPanel` 대신 `sizeLimitText()`가 `details`의 모양으로 고른 문구를 보인다: `{limit_columns, columns}`는 열 수와 한도(1000), `{limit_rows, rows}`는 행 수와 한도(2000), `{limit_bytes, bytes}`는 파일 크기와 한도이고, 그 밖의 모양은 `error.size_limit`이다.
3. **실행**: `POST /api/templates/batch {job_id, skip_invalid}`. 오류(`error`)나 충돌(`conflict`) 행이 있으면 "문제 행 건너뛰기"를 켜야 버튼이 켜지고, 성공한 행(`ok`)이 없으면 꺼진다. 끝날 때까지 기다린다. 결과는 `created` 수, `skipped`의 행과 코드, 그리고 `batch_id`의 롤백 미리보기(6.3) 링크다. 미리보기는 한 번만 실행할 수 있으므로(`03` 2.3) 아래 두 응답에서는 받아 둔 미리보기를 지워 그 표와 실행 버튼을 없앤다. 두 경우 모두 "파일 다시 미리보기" 버튼이 같은 파일, 엔티티, 형식, 열 대응으로 미리보기를 다시 부른다. 서버의 `message`는 보여 주지 않는다.
   - 404 `import_expired`: "이미 쓴 미리보기이거나 만료됐다. 파일을 다시 미리보고 처음부터 하라"를 띄운다.
   - 409 `batch_partially_committed`: 경고 상자에 "노트 N개를 만든 뒤 가져오기가 멈췄다", 멈춘 이유(`details.cause`의 `error.<code>` 문구. `cause`가 없으면 `internal`), 만든 노트를 남기거나 되돌릴 수 있다는 안내, `details.created`의 경로 목록을 적는다. 경로는 링크가 아니라 고정폭 글자다(모달이 열린 채 다른 화면으로 가지 않게). 버튼은 `details.batch_id`의 "롤백 미리보기"(6.3)와 "파일 다시 미리보기"다. 다시 미리보면 이 상자는 사라지고, 그 배치는 Overview의 스냅샷 목록에서도 롤백할 수 있다.

### 7.4 프로파일 빠른 동작

`quick_actions[]`는 Quick Capture의 선택 단계와 명령 팔레트에 나온다. `create` 동작은 7.1과 같은 흐름을 `kind=action`으로 탄다. `patch` 동작(예: `01` 2.6의 `set_system_status`)은 맨 위에 대상 노트 선택(`target.entity` 타입의 `NoteCombobox`)을 두고, 대상을 읽어 얻은 `sha256`을 `If-Match`로 `POST /api/templates/render`를 보낸다. 요청의 `target`은 대상 노트의 볼트 경로다. Workspace에 열린 노트(`?path=`)의 타입이 `target.entity`이면 그 노트를 대상으로 미리 넣는다. 대상이 없거나 아직 `sha256`을 받지 못했으면 버튼을 끈다. 패치가 성공하면 노트를 새로 열지 않고(이미 Workspace에 열려 있다) 성공을 알리고 그 노트의 캐시를 새로 받은 뒤 모달을 닫는다. `target_filter`에 맞지 않는 대상은 서버가 422 `param_invalid`로 거절한다. `patch` 폼도 빈 필수 필드를 막지 않는다. 서버가 패치한 뒤의 값으로 필수 키를 구해 폼의 빈 필드에 `⟦?⟧`를 넣고 `filled_keys`로 알리므로(`03` 2.2) 화면은 7.1의 미리보기와 만들기처럼 그 키를 보여 준다.

## 8. 계보와 캔버스

### 8.1 계보 뷰

- Lineage 화면은 위쪽 도구 줄, 가운데 그래프, 오른쪽 상세로 이뤄진다. 도구 줄에는 `LineageFilter`의 입력(`types`, `statuses`, `q`, `root`, `direction`, `depth`, `include_ppt`), "새 `.canvas`로 저장", 그리고 계보와 `GET /api/canvas`의 캔버스 목록을 오가는 선택이 있다.
- 그래프는 `GET /api/lineage/graph`의 `LineageGraph`다. 화면은 엣지를 만들지 않는다(D-22). 노드는 `EntityNode = Node<EntityData, 'entity'>`이고 이름, 제목, 타입 라벨, 상태 배지를 그린다. 배지 색은 `color`의 `var(--canvas-color-N)`, `null`이면 중립색이다. 핸들은 왼쪽 `target`, 오른쪽 `source`다. 계보 뷰는 읽기 전용이다(`nodesConnectable={false}`, 삭제 키 없음). 노드를 끌어 옮길 수는 있고 그 위치는 필터가 바뀔 때까지 메모리에만 둔다(같은 필터로 다시 받아도 옮긴 위치는 남는다). 다음 그래프를 받는 동안에는 앞의 그래프를 두고 "갱신 중"을 띄운다. 배지는 2.5의 공용 `StatusBadge`이고 값이 없으면 "상태 없음"을 적는다. `LineageCanvas`의 `readOnly`를 켜면 끌기와 선택도 꺼지고 이동과 확대만 된다(9.3의 프리셋 미리보기).
- **강조**: 노드를 누르면 `lib/lineageLayout.ts`의 `lineageOf(id, edges)`(순환에 안전한 BFS)로 바로 강조하고, `GET /api/lineage/trace?path=`(방향과 깊이는 기본값)의 `ancestors`와 `descendants`가 오면 `lineageFromSets()`로 그것으로 바꾼다. 필터로 가려진 중간 노드를 건너는 관계는 서버만 안다. 선택한 노드에는 테두리를, 조상·자손이 아닌 노드에는 불투명도 0.25를, 경로 위의 엣지에는 강조색을 준다. 색은 인라인 값이 아니라 `styles/canvas.css`의 클래스로 준다. 빈 곳을 누르면 푼다.
- 오른쪽 상세는 선택한 노드의 제목, 타입, 상태, "Workspace에서 열기", `GET /api/notes/lineage-summary`의 경고, 그리고 그래프의 `missing` 목록이다. `truncated`이면 "노드 2,000개에서 잘렸다. 필터를 좁혀라"를 띄운다.

### 8.2 배치

```ts
function layoutLineage(nodes: { id: string; column: number; name?: string }[], edges: { source: string; target: string }[], opts?: { width?: number; height?: number; rankGap?: number; nodeGap?: number }): Record<string, { x: number; y: number }>
```

- dagre를 `rankdir: 'LR'`로 쓰되 열을 `LineageNode.column`에 묶는다. 보이지 않는 기준 노드에서 모든 노드로 `minlen: column + 1`인 엣지를 걸고, 실제 엣지는 `minlen: target.column - source.column`으로 넣는다. 이 방법으로 같은 열의 노드가 같은 x에 놓이는 것을 실행으로 확인했다(비어 있는 열이 있어도 순서가 유지된다). dagre의 결과는 중심 좌표이므로 왼쪽 위 좌표로 바꾼다. 부모의 열이 자식보다 앞이 아닌 엣지는 `01` 5장의 규칙상 없지만, 있으면 배치 입력에서 빼고 그리기만 한다.
- 상자는 320×140, `rankGap` 120, `nodeGap` 40이다. 상자 크기는 서버 배치(`05` 5.4)와 같아서 내보낸 캔버스와 화면이 같은 모양이다.
- 측정한 시간(Node 24, 엣지 수는 노드의 약 1.7배): 200개 0.24초, 600개 1.4초, 1,000개 3.6초, 2,000개 15초. 노드가 600개를 넘으면 dagre 대신 `layoutByColumn()`(x는 `column × 440`, y는 열 안에서 이름순 `행 × 180`)을 쓰고 "단순 배치"라고 알린다. (검토 필요) 이름순의 이름은 노드의 `name`이고 없으면 경로의 파일 이름이며, NFC로 바꾼 뒤 소문자로 비교한다(Python `casefold`의 근사). 화면은 `usesSimpleLayout(n)`으로 알림을 띄울지 정한다.
- **"새 `.canvas`로 저장"**: 볼트 기준 경로(선택)를 받아 `POST /api/canvas/export-lineage {path?, filter, positions}`를 보낸다. `.canvas`로 끝나지 않으면 붙이고, 비워 두면 `path`를 빼서 서버의 기본 경로를 쓴다. `positions`는 화면의 모든 노드에 대한 `{x, y, width: 320, height: 140}`이고 정수로 반올림한다. 전부 보내야 서버가 그대로 쓴다(`05` 5.4). 409 `note_exists`는 `details.path`와 함께 대화 상자 안에 알리고 다른 경로를 받는다. 201이면 그 캔버스를 연다. 기존 파일을 덮어쓰는 경로는 없다. 그래프가 잘렸거나(`truncated`, 서버가 `lineage_too_large`로 거절한다) 쓰기가 막혔으면 버튼을 끈다.

### 8.3 JSON Canvas와 React Flow의 대응

`lib/canvasFlow.ts`가 `canvasToFlow(doc)`, `flowToCanvas(original, nodes, edges)`, `autoSides()`, `containedIds()`, `moveGroup()`, `newCanvasId()`, `cssColor()`를 내놓는다. `canvasToFlow()`는 `[nodes, edges]` 튜플을 돌려주므로 `flowToCanvas(doc, ...canvasToFlow(doc))`로 왕복한다. 그 밖에 `refreshAutoSides()`(노드를 옮긴 뒤 그릴 변을 다시 계산), `withKey()`(키 순서를 지키며 `text`·`label`·`color`를 넣거나 뺀다), `restyleEdge()`, `moveNodes()`, `sameElements()`(객체 동일성으로 고친 상태 판정)도 있다. id가 없거나 비었거나 겹치는 요소는 화면에서만 쓰는 합성 id를 받고 파일의 id는 그대로 둔다. `ReactFlow`의 고정 속성은 `nodeOrigin={[0, 0]}`, `connectionMode={ConnectionMode.Loose}`, `elevateNodesOnSelect={false}`, `colorMode`(앱 테마)다. 부모 요소에는 폭과 높이를 명시한다.

| JSON Canvas | React Flow | 비고 |
|---|---|---|
| 노드 `x`, `y`, `width`, `height` | `position`, `width`, `height` | 배열 순서가 쌓임 순서다 |
| 노드 `type` | `canvas-text`, `canvas-file`, `canvas-link`, `canvas-group`, 그 밖은 `canvas-unknown` | 원본 객체는 `data.canvas`에 참조로, 배열 위치는 `data.canvasIndex`에 둔다 |
| 노드·엣지 `color` | `"1"`–`"6"`은 `var(--canvas-color-N)`, `#RRGGBB`는 그대로 | 엣지는 `style.stroke`와 마커 색 |
| `group` | 평면 노드. `parentId`를 쓰지 않는다 | `onNodeDragStart`에서 사각형 안에 완전히 든 노드를 `containedIds()`로 구해 같은 만큼 옮긴다. 새 그룹은 배열 맨 앞에 넣는다 |
| 엣지 `fromNode`, `toNode`, `fromSide`, `toSide` | `source`, `target`, `sourceHandle`, `targetHandle`(핸들 값은 변의 이름) | 노드마다 `<Handle type="source">` 넷(`top`, `right`, `bottom`, `left`)을 둔다. 엄격 모드에서는 `source`끼리 이을 수 없어 모든 엣지가 사라진다 |
| 변이 없거나 틀린 엣지 | `autoSides(from, to)`가 그릴 변을 정한다 | 계산한 변은 `data.autoFromSide`, `data.autoToSide`에만 두고 파일에 쓰지 않는다. 사용자가 그 끝을 다시 이었을 때만 변을 쓴다 |
| `fromEnd`, `toEnd`, `label` | `markerStart`는 `fromEnd`가 `arrow`일 때만, `markerEnd`는 `toEnd`가 `none`이 아닐 때, `label`은 `edge.label` | 기본값을 파일에 채우지 않는다 |

- `file` 노드는 `CanvasDoc.files[<file>].kind`로 그린다: `note`는 제목과 타입이 적힌 카드, `image`는 `GET /api/attachments/file`의 그림, `canvas`는 그 캔버스를 여는 카드, `other`는 파일 이름, `missing`은 자리표시 카드다.
- `link` 노드는 주소와 "새 탭에서 열기"가 있는 링크 카드다(`href`는 `http`, `https` 주소에만 단다). `frame-src 'none'`이라 iframe으로 그리지 않는다. `text` 노드는 `React.lazy`로 불러온 `MarkdownPreview variant="note"`로 그리고, 불러오는 동안은 평문이다. 그룹의 `background`는 `kind`가 `image`일 때 CSS 배경으로 그린다(`cover`는 `cover`, `ratio`는 `contain`, `repeat`는 반복). `canvas-unknown`은 타입 이름이 적힌 점선 상자이고 옮기기와 크기 조절만 된다.

### 8.4 캔버스 편집과 저장

- 편집은 옮기기, 크기 조절(`NodeResizer`), `text` 노드의 글 고치기(두 번 누름), 노드 추가(`text`, `file`은 노트 선택, `link`는 주소 입력, `group`), 엣지 잇기와 라벨, 색(프리셋 1–6), 삭제다. 노드를 지우면 그 노드의 엣지도 지운다(남기면 `dangling_edge` 위반이다). 새 id는 `newCanvasId()`(무작위 8바이트의 16자 hex)다. 새 카드는 보이는 영역의 가운데에 놓고 크기는 `text` 250×60, `file`과 `link` 400×400, `group` 400×300이다. 새 `file` 카드의 종류는 이름 제안의 `ext`로 정한다.
- **무손실 저장**(D-22): 읽은 `document`를 그대로 들고 있는다. 화면이 소유하는 필드는 노드의 `x`, `y`, `width`, `height`와 엣지의 `fromNode`, `toNode`, `fromSide`, `toSide`, 그리고 사용자가 고친 `text`, `label`, `color`뿐이다. 바뀌지 않은 요소는 같은 객체를 다시 쓰고, 바뀐 요소는 `{...original, ...changes}`다. 모르는 타입과 키, 문서 최상위의 모르는 키는 그대로 간다. `toEnd`, `fromEnd`, 계산한 변, `backgroundStyle`, 없던 `nodes: []`를 채우지 않는다. 좌표와 크기는 저장 직전에 `Math.round()`한다(`05` 5.2).
- 저장은 명시적이고 `PUT /api/canvas/file?path=`에 `If-Match`와 `{document}` 전체를 보낸다. 도구 막대의 저장 버튼과 명령 팔레트의 `note.save`(2.7)가 같은 저장을 부른다. `CanvasBoard`는 고친 내용이 있고 볼트에 쓸 수 있을 때만 팔레트 저장을 등록하고(`usePaletteSave`), 저장이 진행 중이면 팔레트의 저장은 무시한다. 고치지 않고 저장하면 서버가 쓰지 않는다(`changed: false`). 저장에 성공하면 `canvas.file` 캐시를 저장한 문서와 응답의 `sha256`, `mtime`(`null`이면 앞의 값), `warnings`로 고치고 그 경로의 `links`와 캔버스 목록을 무효화한다. 디스크에서 바뀐 캔버스는 고친 내용이 없으면 조용히 새 판을 따라가고, 있으면 "디스크에서 바뀌었다" 띠와 "디스크 버전 불러오기"를 띄운다. 보기 위치와 배율은 파일에 없으므로 처음 열 때 `fitView`를 하고 경로별로 메모리에 둔다. 캔버스 편집은 노트의 frontmatter를 바꾸지 않는다.
- 409 `write_conflict`는 `details.current.document`와 내 문서에서 id별로 추가, 삭제, 변경된 노드와 엣지의 수를 보여 주고 "디스크 버전 불러오기"와 "내 것으로 덮어쓰기"를 준다. `current`가 `null`이면(파일이 사라졌다) "다시 만들기"(`POST /api/canvas`)를 준다. 422 `canvas_invalid`는 `details.violations`를 서버의 영어 `message`가 아니라 `code`로 고른 문구의 목록으로 보여 주고, 누르면 `element_id`의 요소를 선택한다. 읽을 때 받은 `warnings`(이미 있던 위반)는 막지 않는 목록으로 보여 준다. 422 `canvas_unreadable`은 오류와 경로만 보여 준다.

## 9. Tables

### 9.1 구성과 데이터

- 위쪽에 타입 선택(`GET /api/tables/types`, 라벨과 개수, 선언 없는 타입 포함)과 프리셋 탭(`GET /api/tables/presets`)이 있다. 타입을 고르면 `POST /api/tables/query {type, limit: 5000}`으로 행을 한 번 받고 필터, 정렬, 그룹은 받은 행에 대해 화면이 한다(`05` 3.8). `truncated`이면 "5,000행까지만 받았다"를 띄우고, 그때부터는 걸린 필터 중 서버 연산자로 옮길 수 있는 것(`toServerFilters()`)을 `filters`에 실어 다시 받는다(400 ms 지연, 다시 받는 동안 앞의 결과를 둔다). 화면 필터는 그대로 한 번 더 건다. 서버가 화면이 남길 행을 잘라 내면 안 되므로 뜻이 똑같은 것만 옮긴다: 숫자 범위(`ge`, `le`), `date` 열의 날짜 범위, `bool`의 `eq`, 값 하나인 `enum`의 `eq`, 값 하나인 `list`의 `contains`, 빈 값 필터의 `exists`. 링크와 글자 필터(대소문자 무시 부분 문자열), 값이 여럿인 `enum`·`list`(OR), `datetime` 열의 날짜 범위는 화면에서만 건다. URL에 `type`이 없으면 목록의 첫 타입을 고른다. 타입 선택의 글은 선언된 타입이면 "라벨 (개수)", 선언 없는 타입이면 "타입 · 선언 없음 (개수)"다.
- 표는 TanStack Table v9다. `tableFeatures()`는 모듈 범위에서 한 번 만든다(필터, 정렬, 그룹, 집계 `count`·`mean`, 패싯, 펼침). 열은 `helper.columns([...])`로 감싸고 접근자는 함수와 명시적 `id`를 쓴다(키에 점이나 공백이 있을 수 있다).

### 9.2 열, 필터, 정렬, 그룹

첫 열은 항상 `name`(`NoteLink`)이고 그 링크는 Workspace로 간다. 행의 다른 곳을 누르면 9.4의 서랍이 열린다. 나머지 열은 `TableResult.columns` 전부이고 열 선택기로 숨길 수 있다(선택한 키로 열 배열을 다시 만든다. 숨긴 열의 필터와 그룹은 지운다). 머리글은 `label`과 `unit`이다. 종류는 `lib/columns.ts`의 `columnKind(column)`이 정한다.

| `columns[].type` | 셀 | 필터(`FilterValue`) | 정렬 |
|---|---|---|---|
| `number` | 오른쪽 정렬 숫자 | `{kind: 'number', range: [min, max]}`(한쪽만 줄 수 있다) | 숫자 |
| `bool` | 예, 아니오 | `{kind: 'boolean', value}` | 아니오가 먼저 |
| `date`, `datetime` | 값 그대로 | `{kind: 'date', range: [from, to]}` | 문자열(ISO 형식) |
| `enum` | 배지. `status`는 `status_colors`의 색이다(`types`의 `profile_id`로 `GET /api/profiles/{id}`를 읽는다. 5.3과 같다) | `{kind: 'enum', anyOf}`(패싯의 고유 값에서 다중 선택) | 선언한 `values`의 순서. `TableColumn`에 `values`가 없으므로 같은 프로파일의 `entities[<type>].fields[].values`와 `status_enum`에서 읽는다 |
| `link`, `link_list` | `NoteLink` 칩 | `{kind: 'link', target}` | 첫 대상의 이름 |
| `list` | 칩 | `{kind: 'list', anyOf}` | 이어 붙인 문자열 |
| `text`, `path`, `unsupported` | 글자(`path`는 `capabilities.roots.raw.host_display`에 값을 붙인 호스트 표시 경로를 툴팁으로, D-13) | `{kind: 'text', contains}`(대소문자 무시) | `localeCompare` |

- 필터는 열마다 하나이고 서로 AND다. 모든 열에서 값 필터 대신 "빈 값만"과 "빈 값 제외"를 고를 수 있다. 이것은 별도의 변형 `{kind: 'blank', only}`이고, 열마다 필터가 하나이므로 값 필터와 함께 걸지 않고 둘 중 하나를 고른다. `⟦?⟧`도 빈 값으로 본다(`01` 3.1). 순수 함수 `matchesFilter(value, filter)`와 `isEmptyFilter(filter)`가 판정하고 `filterFns: { typed }`로 등록한다.
- 빈 값(`null`, `""`, `[]`)과 `⟦?⟧`(표 조회는 확인 필요 값을 이 문자열로 준다)는 접근자(`cellKey()`)가 `undefined`를 돌려줘 오름·내림 어느 쪽에서도 맨 뒤에 온다(`sortUndefined: 'last'`). 숫자 열의 숫자가 아닌 값, `bool` 열의 참·거짓이 아닌 값도 맨 뒤다. 프리셋 표의 머리글 정렬도 같은 비교(`compareValues()`, `sortRows()`)를 쓴다. `⟦?⟧` 셀은 "확인 필요" 모양으로 그린다. 머리글을 누르면 오름, 내림, 해제 순이고 Shift를 누른 채 누르면 다중 정렬이다.
- 그룹은 `enum`, `bool`, `link`, `text` 열에서 하나 이상 고른다. 그룹 행은 값과 개수, 숫자 열의 평균을 보여 준다.
- 가상 스크롤이 없으므로 한 번에 100행을 그리고 "더 보기"로 100행씩 늘린다. 필터와 정렬은 받은 행 전부에 적용된다. (검토 필요)

### 9.3 프리셋

프리셋 탭은 `PresetInfo.title`이고 결과 위에 `params`의 입력란을 둔다(`number`와 `integer`는 `min`·`max`를 건 숫자 입력, `text`, `enum`은 `values`의 드롭다운, `date`, `note`는 `note_types`로 거른 `NoteCombobox`). `default`를 미리 넣고, 필수 파라미터가 모두 차 있으면 탭을 열 때 바로 실행한다. 실행은 `POST /api/tables/presets/{preset_id}/run {params}`이고 집계는 서버가 한다. 화면은 `PresetResult`를 그리기만 한다.

| `kind` | 그리는 방법 |
|---|---|
| `table`, `sql` | `columns`와 `rows`의 읽기 전용 표다. `note: true`인 열의 셀 `{name, path}`는 `NoteLink`이고 `path`가 `null`이면 끊긴 링크 모양이다. 머리글 정렬만 되고 필터와 그룹은 없다(이미 집계된 결과다). 열의 `type`은 9.2의 `columnKind()`로 읽는다(`integer`, `real`, `float`도 숫자이고 모르는 타입은 글자다). `view.type`이 `bar`이면 표 위에 `BarChart`를 그린다. `truncated`를 알린다 |
| `backlinks` | 같은 표다. 앞의 세 열(`note` 링크한 노트, `type` 그 타입, `link` 링크의 종류와 필드. `body` 또는 `property:topics` 같은 문자열)은 서버가 준 순서 그대로 둔다. 프리셋 표에는 열을 옮기는 기능이 없다(`01` 6장) |
| `lineage` | 높이 420px의 읽기 전용 `LineageCanvas`(`readOnly`, `graph`, `root`를 고르고 `lineageOf()`로 그 계보를 강조한다)와 노드 목록 표(이름, 타입, 상태), "Lineage에서 열기"(`/lineage?root=<root>`) |

- `BarChart`는 자체 SVG 컴포넌트다(D-23에 차트 라이브러리가 없다). `table`과 `sql` 결과를 프리셋의 `view` 키로 막대그래프로도 보여 준다는 D-21이 근거다. `view.x` 열이 범주, `view.y` 열이 숫자이고 막대마다 값을 적는다. 색은 `--accent` 하나다. 범주가 50개를 넘으면 그리지 않고 표만 보여 준다. (검토 필요)
- 422 `param_invalid`는 `details.param`의 입력란에 붙인다. 504 `query_timeout`은 문구와 "다시 실행", 404 `preset_not_found`는 프리셋 목록을 다시 받는다.

### 9.4 분석 버튼과 결과 서랍

- 분석 대상은 활성 프로파일의 `analysis` 블록(`GET /api/profiles/{id}`의 `profile.analysis`)으로 안다. 행의 타입이 `analysis.entity`이고 `state_field`의 값이 `pending_value`이면 "분석 실행" 버튼을 그린다(`computational-sim`에서는 `status: raw`인 `sim_run` 노트다). `GET /api/measurements/pending?limit=500`(한 페이지)의 `blocked`를 경로로 맞추고, 목록에 없는 대기 행은 막힌 조건이 없는 것으로 본다. `blocked`는 문자열 하나이므로 "`rollback_hold`만 걸린 행"은 `blocked === "rollback_hold"`인 행이다. 이런 행은 버튼을 켜 두고, 그런 행이 들어 있는 실행은 "롤백으로 되돌린 분석을 다시 실행한다"는 확인을 받은 뒤 보낸다. 수동 실행은 이 조건을 넘어 진행하고 성공하면 보류가 풀린다(`03` 3.2, `05` 3.7). `needs_path`를 비롯한 그 밖의 값이 걸린 행은 버튼을 끄고 조건의 문구를 툴팁과 행 아래 글자로 적는다. 막힘·거절·조건 코드의 문구는 `components/tables/analysis.ts`의 `blockedText()`가 고른다: `needs_path`, `missing_conditions`, `overwrite`, `rollback_hold`, `no_plugin`, `plugin_untrusted`, `not_analyzable`은 `tables.blocked.<code>`이고, 그 밖의 코드(`raw_*`와 모르는 코드)는 `error.<code>`다.
- "분석 실행"은 `POST /api/measurements/run {paths}`다. 여러 행을 골라 한 번에 100개까지 보낸다. 100개를 고르면 나머지 확인란을 끄고 이유를 적으며, 여러 요청으로 나눠 보내지 않는다. 작업마다 `JobTray`에 올린다. `rejected`의 행은 코드의 문구와 함께 알린다.
- 처리된 행의 "다시 분석"은 결과 서랍(아래)에 있고 `state`가 대기 값이 아닐 때 보인다. 누르면 `POST /api/measurements/reanalyze {path, waive: []}`를 먼저 보낸다. 409 `confirmation_required`이면 `details.conditions`를 확인란으로 보여 주고 사용자가 확인한 것을 `waive`에 담아 다시 보낸다. `needs_path`는 확인할 수 없고 "원본 경로를 먼저 적어라"를 안내한다(D-18).
- `ResultDrawer`는 `GET /api/measurements/result?path=`를 그린다: `state`, `quality` 배지와 `quality_reasons`, `fields` 표(키, 값, 단위), `plots`의 그림(`GET /api/attachments/file?path=`, `quicklook`이 먼저), `data_path.display`(호스트 경로, 복사 버튼)와 `data_path.error`의 문구(`data_path`가 `null`이면 없다), `last_run`(플러그인, 시작 시각, 걸린 시간(`duration_ms`가 `null`이면 `—`), `outcome`, `error_code`(작업 코드, `error.<code>` 문구), `batch_id`의 롤백 링크), "노트 열기". 분석 대상이 아닌 행의 서랍은 속성 표와 `React.lazy`로 불러온 `MarkdownPreview variant="note"`의 본문 미리보기다(불러오는 동안은 평문). 플롯이 없으면 "플롯 없음", `last_run`이 `null`이면 "아직 분석되지 않았다"를 적는다. `quality_reasons`, `plots`, `last_run`은 노트가 아니라 서버의 실행 기록(`analysis_runs`)에서 온다. 노트에는 출력 필드와 상태·품질만 있으므로 화면은 frontmatter에서 분석 출처를 찾지 않는다(D-18).

## 10. 테스트

### 10.1 범위

- 단위 테스트는 vitest와 jsdom, Testing Library로 한다(D-28의 1층). 테스트 이름은 `it('test_<상황>_<기대결과>')`다. 네트워크는 쓰지 않는다. `test/api.ts`의 `mockApi(routes)`가 `fetch`를, `test/ws.ts`의 `FakeWebSocket`이 `WebSocket`을 `vi.stubGlobal`로 바꾼다.
- 단위 테스트가 맡는 것: `lib/`의 순수 함수 전부, 미리보기 파이프라인의 정화와 장식, `PeleMermaid`의 옵션·오류·링크 가로채기, `CodeEditor`의 모드와 완성, `PropertiesEditor`의 타입별 요청, 저장과 충돌 흐름, API 클라이언트의 헤더와 오류 변환, WebSocket 무효화 표, 메시지 객체, 표의 필터와 정렬, 캔버스 왕복.
- 맡지 않는 것: 실제 배치와 픽셀, React Flow의 엣지 경로, pele의 좌표, KaTeX의 모양, 실제 브라우저의 CSP. 이것들은 `07`의 Playwright 스모크와 화면 캡처, 사람이 보는 체크리스트가 맡는다. CI가 돌리는 명령과 순서도 `07`이 소유하고, 이 문서는 그 명령(`npm run typecheck`(`tsc --noEmit`), `npm run lint`, `npx prettier --check .`, `npm test`, `npm run build`)이 1.3의 설정으로 통과하게 한다.

### 10.2 jsdom 스텁

`src/test/setup.ts`가 `@testing-library/jest-dom/vitest`를 가져오고 매 테스트 뒤 `cleanup()`을 부르며 아래를 둔다. `// @vitest-environment node`인 파일에서는 `HTMLElement`가 없으므로 건너뛴다. `vi.stubGlobal`로 바꾼 전역(`fetch`, `WebSocket`)은 어느 환경에서든 매 테스트 뒤 `vi.unstubAllGlobals()`로 되돌린다. 스텁 자체는 `test/setup.test.ts`가 확인한다.

| 스텁 | 값 | 필요한 곳 |
|---|---|---|
| `ResizeObserver` | `observe()`에서 콜백을 한 번 부르는 클래스 | React Flow, pele의 `mount()`, cmdk |
| `DOMMatrixReadOnly`, `HTMLElement.prototype.offsetWidth`·`offsetHeight` | `transform`의 `scale()`을 `m22`로 읽는 최소 클래스, 160과 48 | React Flow의 배율 읽기와 노드 측정. 없으면 사용자 노드가 그려지지 않는다 |
| `HTMLElement.prototype.clientWidth`, `HTMLCanvasElement.prototype.getContext` | 800, `null`을 돌려주는 함수 | pele. 폭이 0이면 `Mounted.update()`가 그리지 않고, `null`이면 글자 폭 측정이 내장 표를 쓴다 |
| `Element.prototype.scrollIntoView` | 빈 함수 | cmdk, heading으로 스크롤 |
| `SVGElement.prototype.getBBox` | 빈 `DOMRect`를 돌려주는 함수 | React Flow의 엣지 라벨 측정 |
| `Range.prototype.getClientRects`, `Range.prototype.getBoundingClientRect` | 빈 목록과 빈 `DOMRect` | CodeMirror의 선택·커서 층 |

- pele 테스트의 단언은 클래스, 라벨 글자, `data-id`에만 걸고 좌표에는 걸지 않는다. Gantt는 `now` 옵션을 고정한다.
- CodeMirror 테스트는 `EditorView.findFromDOM(host)`로 뷰를 얻어 트랜잭션을 직접 보낸다. jsdom에는 선택 영역의 좌표가 없으므로 키 입력 시뮬레이션에 기대지 않는다.

### 10.3 공유 형식 벡터

같은 파일을 pytest와 vitest가 읽어 두 구현이 어긋나지 않게 한다. 파일의 위치와 내용은 `07` 5.3이 소유한다. 백엔드 테스트 폴더에 한 벌만 있고 `test/shared.ts`의 `loadShared(rel)`(JSON은 `loadSharedJson(rel)`)이 `node:fs`로 `../backend/tests/data/` 아래에서 읽는다(복사본을 두지 않는다). 경로는 `node:path`로 풀어 jsdom 환경에서도 쓸 수 있고, 그 폴더 밖을 가리키는 `rel`과 없는 파일은 이유를 적은 오류로 멈춘다.

| 파일 | 내용 | vitest가 확인하는 것 |
|---|---|---|
| `backend/tests/data/ofm/ofm_vectors.json` | 조사의 77개 벡터(위키링크 25, 임베드 크기 6, PDF 파라미터 3, 콜아웃 28, 태그 9, 블록 id 6) | `wikilinks`, `embed_sizes`, `callouts` 묶음 59개가 `lib/ofm.ts`의 결과와 같다. 나머지 묶음은 화면이 해석하지 않으므로 백엔드만 쓴다 |
| `backend/tests/data/api/routes.json` | 백엔드의 `/api` 경로 목록(메서드와 경로). `backend/tests/test_api_route_list.py`가 만든다 | `mockApi`가 흉내 낸 경로와 실제 요청이 목록에 있는지(없는 흉내 경로는 바로, 없는 요청은 테스트가 끝날 때 실패시킨다), `src/api/backendRoutes.test.ts`가 `src/api/*.ts`에 적힌 호출 경로가 목록에 있는지 TypeScript 구문 트리로 확인한다. 화면이 백엔드에 없는 경로를 불러도 흉내 덕에 통과하는 일을 막는다. 백엔드가 `/api` 경로를 더하거나 바꾸면 `test_api_route_list.py`가 실패하고, 저장소 루트에서 `PYTHONPATH=. .venv/bin/python -m backend.tests.test_api_route_list`로 파일을 다시 만들어 함께 커밋한다(`07` 5.3) |
| `backend/tests/data/canvas/official-sample.canvas`, `backend/tests/data/canvas/canvas_cases.json` | 공식 샘플과 유효 22건, 무효 34건(`05` 5장) | 유효한 문서마다 `flowToCanvas(doc, …canvasToFlow(doc))`가 입력과 깊은 비교로 같고 바뀌지 않은 요소는 같은 객체다. 무효 문서도 화면이 고치지 않으므로 같은 왕복이 입력을 그대로 돌려준다(`test_canvas_invalid_vectors_roundtrip_without_repair`) |

### 10.4 반드시 두는 테스트

- 미리보기: `test_preview_plugin_order_sanitises_before_decorating`, `test_preview_script_iframe_and_event_attributes_removed`, `test_preview_frontmatter_block_not_rendered`, `test_preview_wikilink_alias_and_heading_become_internal_link`, `test_preview_image_embed_uses_attachment_endpoint_with_width`, `test_preview_wikilink_inside_code_left_as_text`, `test_preview_model_variant_renders_no_img_and_no_raw_html`, `test_preview_streaming_open_mermaid_fence_shown_as_code`, `test_wikilink_click_opens_path_from_notes_resolve_and_reports_ambiguous`.
- Mermaid: `test_mermaid_options_are_frozen_and_block_remote_images`, `test_mermaid_hostile_labels_produce_no_script_or_handler`, `test_mermaid_syntax_error_sets_error_state_and_shows_code_and_line_as_text`, `test_mermaid_source_change_updates_without_remount`, `test_mermaid_internal_link_click_calls_on_open_note_and_prevents_default`, `test_mermaid_gitgraph_and_journey_render_from_full_entry`, `test_mermaid_text_without_diagram_type_reports_unsupported_diagram`.
- 에디터: `test_editor_external_value_does_not_echo_on_change`, `test_editor_wikilink_completion_active_in_body_and_frontmatter`, `test_editor_frontmatter_completion_inserts_quoted_link`, `test_editor_knap_mode_keeps_markdown_and_adds_knap_classes`, `test_properties_status_change_sends_single_key_patch_with_if_match`, `test_properties_readonly_while_text_buffer_dirty`, `test_save_conflict_opens_dialog_with_disk_diff`, `test_save_overwrite_resends_with_current_sha256`, `test_external_change_reloads_clean_buffer_and_keeps_dirty_buffer`.
- 셸과 API: `test_api_send_adds_request_header_and_if_match`, `test_api_error_envelope_becomes_api_error_with_code`, `test_ws_vault_changed_skips_own_write_and_invalidates_others`, `test_ws_hello_invalidates_all_queries`, `test_ws_reconnect_backoff_resets_after_hello`, `test_i18n_ko_and_en_have_same_placeholders`, `test_i18n_every_known_code_has_message`, `test_palette_opens_on_mod_k_and_filters_by_keyword_in_both_languages`, `test_shell_claude_disabled_disables_assistant_input_only`, `test_adoption_gate_dirty_worktree_lists_paths_and_disables_confirm`.
- 계보와 캔버스: `test_layout_same_column_nodes_share_x`, `test_lineage_of_cyclic_edges_terminates`, `test_canvas_roundtrip_reuses_untouched_objects`, `test_canvas_move_changes_only_x_and_y_as_integers`, `test_canvas_unknown_type_and_keys_preserved`, `test_canvas_defaults_not_materialised`, `test_canvas_edge_without_sides_draws_but_saves_no_sides`, `test_canvas_group_drag_moves_contained_nodes`.
- 표와 화면: `test_table_blank_and_uncertain_values_sort_last_both_directions`, `test_table_number_range_and_enum_filters_combine_with_and`, `test_preset_note_cells_render_links_and_null_path_as_unresolved`, `test_approvals_evidence_span_highlight_uses_code_points`, `test_approvals_null_span_disables_approve`, `test_related_slide_unlink_calls_approvals_unlink`(`candidate_path`가 `null`인 자동 연결에만 버튼이 있고 `import_path`, `slide_number`, `target_note`를 보낸다), `test_slide_number_shown_with_at_least_two_digits`, `test_table_rollback_hold_row_runs_after_confirm_and_needs_path_row_disabled`, `test_quick_capture_default_not_overwriting_touched_field`, `test_quick_capture_preview_warns_filled_keys`, `test_sse_parser_handles_split_chunks_and_discard_partial`.
- 이 목록 밖에도 테스트가 있다. 예를 들어 `test_modal_host_has_no_static_import_of_modal_modules`(2.1의 청크 분리), 가져오기 노트의 코드 펜스 안 `## Slide NN`을 제목으로 보지 않는 `components/assistant/text.test.ts`, 클립의 "아직 가져오는 중" 안내를 확인하는 `WebClipModal` 테스트, `test/setup.test.ts`(10.2의 스텁), 10.3의 경로 목록 테스트, 일괄 가져오기의 부분 실행 상자(`test_batch_import_partial_commit_lists_created_notes_and_offers_rollback`), 팔레트의 캔버스 저장(`test_canvas_board_palette_save_saves_open_canvas_only_when_dirty`, `test_canvas_board_palette_save_off_in_read_only_vault`)이다. 테스트의 개수는 이 문서에 적지 않는다. 실행 결과는 `npm --prefix frontend test`의 보고로 본다.

## 부록: 구현 반영 기록

승인된 설계와 구현이 다른 곳을 이 문서에 반영한 목록이다. 본문은 지금 동작만 적고, 무엇이 바뀌었는지는 여기에만 적는다.

| 절 | 바뀐 내용 | 이유 |
|---|---|---|
| 1.2 | 디렉터리 나무를 지금의 파일(`workspace/`, `overview/`, `settings/`, `approvals/`, 라우터 모듈 17개, `i18n/parts`, 영역 CSS, `test/routes.ts` 등)로 고치고 `codes.ts`·공용 `StatusBadge`·`AnalysisBlock` 설명을 더함 | 빌드된 `frontend/src`와 `src/README.md`의 모듈 지도에 맞춤 |
| 2.1 | 라우터 state(`{heading}`, `{filters}`), `ModalHost`의 지연 로드 모달 다섯과 `NoteChooser`, 진입 청크의 실제 크기, `nav.ts` 함수 셋의 서명 | `router.tsx`, `nav.ts`, `ModalHost.tsx`와 `vite build` 결과 |
| 2.2 | `X-Request-ID` 대체, `client_*` 코드 규칙, `AbortError` 재던짐, 절대 주소 거부, `retry: false` | `api/client.ts`, `main.tsx` |
| 2.3 | 기본값 `retry: false`, 자기 저장 뒤 `links` 직접 무효화, `wss:`, 재연결 간격 되돌림 시점, 묶음 무효화 범위(링크 해석, `links` 영역), `job.updated`의 목록 규칙과 끝난 상태 | `api/events.ts`, `AppShell`, `useNoteSession.ts` |
| 2.4 | 편입 미리보기와 `adoption_unsafe_git_config` 표시, Git 상태별 원인 문구, `useFeatureGates()` 규칙, 알림 `params`와 `reason` 문구, `JobTray` 20건과 `trackJob()`, `Notices`·`ModalHost` | `AdoptionGate`, `StatusBanner`, `useFeatureGates.ts`, `NotificationCenter`, `JobTray` |
| 2.5 | 저장소의 `modal` 종류와 `notices`, `toggleTheme()`의 `system` 처리 | `lib/store.ts` |
| 2.6 | `i18n/parts` 분할, 백엔드 오류 코드 135개 대조 테스트, `claude.<code>`의 추가 코드, `error.unknown`, 행 코드 조회 순서 | `i18n/`, `test/backend-error-codes.json`, `backend/api/errors.py` |
| 2.7 | 팔레트 조건에 "쓰기 가능"과 `import.batch`의 활성 프로파일을 더함 | `CommandPalette`, `useFeatureGates.ts` |
| 3.1 | 5·6번 단계(react-markdown 10.1의 `allowDangerousHtml` 강제, `model`에서 `raw` 노드 제거), `previewPipeline()`과 상수 `components`, `scrollTarget` prop | `markdown/pipeline.ts`, `MarkdownPreview.tsx` |
| 3.2 | `[[대상#제목]]`의 라우터 state 흐름, `is-embed`, `href` 없는 내부 링크, `from` 없는 기본 해석, `NoteChooser`의 제목 유지, Markdown 링크·그림 규칙 | `rehypeWikilinks.ts`, `previewComponents.tsx`, `nav.ts` |
| 3.3 | `katex.render()`로 DOM 노드를 넣고 불러오는 동안 TeX 원문을 보임 | `KatexMath.tsx` |
| 3.4 | 어시스턴트 답변 행(원시 HTML 처리, 그림, 위키링크) | `MarkdownPreview.tsx`의 `model` 변형 |
| 3.5 | 끝 이벤트와 클라이언트 오류 코드, `applyAssistantEvent()`, rAF 묶음, `div.mermaid-pending`, `done` 뒤 링크 해석과 `CitationDrawer`, 대화 전환과 무효화 | `api/sse.ts`, `lib/streaming.ts`, `useAskStream.ts`, `AnswerView` |
| 4 | 청크 크기(gzip 약 265 kB), 라벨이 바뀔 때만 옵션을 넘기는 `update()`, 타입 재수출, `details.mermaid-source`, `data-mermaid-state="ok"` | `PeleMermaid.tsx`, `lib/mermaid.ts`, `vite build` 결과 |
| 5.1 | `revealOffset()`과 export 형태, 이름 제안의 `kind`·`limit`·빈 질의, `insert` 규칙(노트만 `.md` 뗌), BOM 허용, `.knap.md` 판정과 검증 훅 공유 | `CodeEditor.tsx`, `noteSearch.ts`, `wikilinkCompletion.ts`, `knapValidation.ts` |
| 5.2 | `useBlocker`·`beforeunload`와 휴지통 예외, `PATCH` 중 읽기 전용, 경로마다 새로 만드는 편집기 | `MarkdownEditor.tsx`, `pages/Workspace.tsx` |
| 5.3 | "속성 추가"의 첫 값, "원문에서 고치기"의 `revealOffset` | `PropertiesEditor`, `propertyValues.ts` |
| 5.4 | 초안과 캐시의 관계, 저장 성공 뒤 캐시·무효화·`ownWrites`, "디스크에서 갱신됨" 조건과 404 처리, `compare.ts` | `useNoteSession.ts`, `ownWrites.ts`, `compare.ts` |
| 6.2 | 파일 트리 표기와 `ext`, `q`로 검색 탭 전환, 해제 응답의 `sync`가 `null`인 경우, 그 밖의 오류 토스트 | `FileTree`, `pages/Workspace.tsx`, `RelatedSlides` |
| 6.3 | KPI 카드의 라우터 state 형태와 `check` 값, 카드 끄기, 보고서의 `null` 표시, `RollbackDialog`의 공유와 버튼 조건 | `KpiCards`, `lib/columns.ts`, `AuditReports`, `RollbackDialog` |
| 6.4 | `all` 개수 계산, `q` 지연, `slide_text`가 `null`일 때, 결정 뒤 이동과 `sync`, `evidence_not_found` 재읽기, NFC 코드 포인트와 `splitEvidence()`, 덱 목록 순서 | `pages/Approvals.tsx`, `CandidateReview`, `evidence.ts`, `decks.ts` |
| 6.7 | IME Enter, 코드 포인트 길이 제한, `note` 서랍의 제목과 `from`, `sliceSlideSection()`의 펜스 판정, 다시 시도와 새 대화 코드 | `QuestionForm`, `CitationDrawer`, `assistant/text.ts`, `TurnStatus.tsx`, `pages/Assistant.tsx` |
| 6.8 | 프로파일 파일의 인라인 충돌 패널과 `file_exists`, 로드 오류 표기, 가드레일 `rules`의 모양과 범용 JSON 표, Git `unsafe_config` 호스트 명령, Claude 탭 문구, 탭의 URL | `ProfileFiles`, `GuardrailsTab`, `GitTab.tsx`, `ClaudeTab.tsx`, `pages/Settings.tsx` |
| 7.1 | `note`·`notes` 위젯(거르기 입력과 선택), 기본값 규칙과 추천 표시, 미리보기 경고 파싱, 만들기 버튼 조건 | `FormFields`, `formState.ts`, `messages.ts`, `QuickCaptureModal` |
| 7.2 | 시간 제한 45초와 지난 초·"아직 가져오는 중", 충돌 시 저장 막기, 바꾼 `overrides`만 보냄 | `WebClipModal` |
| 7.3 | 행 코드와 경고 문구 규칙, 실행 버튼의 `ok` 조건 | `BatchImportModal`, `messages.ts` |
| 7.4 | `patch`의 `target` 경로, 버튼 조건, 성공 뒤 동작 | `QuickCaptureModal` |
| 8.1 | 옮긴 위치 유지, "갱신 중", 공용 배지, `readOnly`, `trace` 기본값과 `lineageFromSets()`, 강조의 CSS 클래스 | `LineageView`, `LineageCanvas`, `lib/lineageLayout.ts` |
| 8.2 | `layoutLineage`의 `name`, 단순 배치의 이름 비교와 `usesSimpleLayout()`, 내보내기의 경로 입력·`.canvas` 붙이기·`note_exists`·버튼 끄기 | `lib/lineageLayout.ts`, `ExportCanvasDialog` |
| 8.3 | `canvasToFlow()`의 튜플과 그 밖의 도우미, 합성 id, `ReactFlow` 고정 속성, 틀린 변의 처리, 링크 `href`와 `text` 노드의 지연 로드 | `lib/canvasFlow.ts`, `CanvasBoard.tsx`, `canvasNodes.tsx` |
| 8.4 | 새 카드의 위치와 크기, 저장 뒤 캐시·무효화, 디스크 변경 처리, "다시 만들기", 위반의 코드 문구 | `CanvasBoard.tsx`, `canvasConflict.ts` |
| 9.1 | `toServerFilters()`가 옮기는 필터와 다시 받기, 첫 타입 선택, 타입 선택의 글 | `pages/Tables.tsx`, `lib/columns.ts` |
| 9.2 | 열 숨김 때 필터·그룹 제거, `enum` 순서의 출처, `path` 툴팁, `blank` 필터 변형, 정렬의 맨 뒤 규칙과 공용 비교 | `lib/columns.ts`, `NoteTable`, `FilterBar` |
| 9.3 | 프리셋 표의 열 종류, `backlinks` 열 이름, `lineage`의 `readOnly` 캔버스 | `PresetPanel` |
| 9.4 | `pending` 조회 한도, `rollback_hold` 판정과 확인, `blockedText()`, 100개 선택 한도, "다시 분석"의 위치, 서랍의 `null` 처리와 지연 미리보기 | `analysis.ts`, `EntityTable`, `ResultDrawer` |
| 10.2 | `vi.unstubAllGlobals()`, `getBBox`·`Range` 스텁 행, `setup.test.ts` | `test/setup.ts` |
| 10.3 | `loadSharedJson()`과 경로 검사, `routes.json` 행, 무효 벡터 왕복 테스트 | `test/shared.ts`, `test/routes.ts`, `api/backendRoutes.test.ts`, `lib/canvasFlow.test.ts` |
| 10.4 | 목록 밖의 테스트 예시 | `ModalHost`, `assistant/text.test.ts`, `WebClipModal`, `test/setup.test.ts` 테스트 |
| 2.4(알림 문구) | 모든 `params.code`를 `error.<code>`로, 문구가 없는 코드는 `error.unknown`으로 적는다고 고치고, `ppt_failed`의 가드레일 코드와 `source_path` 줄, 실패한 확인 작업 뒤에도 알림이 남아 다시 확인할 수 있다는 것을 더함 | `NotificationCenter.tsx`의 `notificationText()`, `sourcePathOf()`. 백엔드의 `ppt_failed`가 정책 거부 코드를 보내고 `source_path`로 닫힌다(Step 3 수정 3D). 확인 작업의 실패는 알림을 닫지 않는다(`NotificationService.job_finished()`) |
| 2.6 | 백엔드 오류 코드 목록의 고정 개수를 지우고, 목록을 다시 만드는 명령과 새 코드를 `codes.ts`·두 언어 문구에 넣는 순서를 적음 | 백엔드가 `batch_partially_committed`를 더해 개수가 바뀌었다. 개수 대신 다시 만드는 방법을 둔다(`src/README.md`) |
| 7.3 | 413 `size_limit`의 `details` 모양별 문구, 미리보기를 한 번만 쓰는 규칙, 404 `import_expired`의 "이미 쓴 미리보기이거나 만료됨"과 다시 미리보기, 409 `batch_partially_committed`의 경고 상자를 적음 | `BatchImportModal.tsx`, `capture/messages.ts`의 `sizeLimitText()`, `partialCommitOf()`. 백엔드의 일회성 실행과 부분 실행 오류(3D의 F7) |
| 8.4 | 팔레트의 `note.save`가 열린 캔버스를 저장하는 조건을 적음 | `CanvasBoard.tsx`가 `usePaletteSave`를 등록한다(Step 4 후속 4C3) |
| 10.3 | `routes.json`을 다시 만드는 명령을 적음 | `backend/tests/test_api_route_list.py`의 `REGENERATE_COMMAND` |
| 10.4(테스트 예시와 개수) | 부분 실행 상자와 팔레트 캔버스 저장의 테스트를 예시에 더하고, 테스트 개수를 문서에 적지 않는다고 적음 | 4C3에서 더한 테스트(`BatchImportModal.test.tsx`, `CanvasBoard.test.tsx`). 개수는 변경마다 바뀐다 |
| 10.1(CI 명령) | 타입 검사 명령을 `npm run typecheck`로 적음 | `07` 3장, 8장과 `.github/workflows/ci.yml`이 같은 스크립트(`tsc --noEmit`)를 쓴다 |
| 7.1(미리보기 조건) | 이름 토큰이나 노트 이름이 빈 지연 요청은 미리보기를 부르지 않고 이전 미리보기를 숨긴다 | `QuickCaptureModal.tsx`, `formState.ts`의 `nameTokenMissing()`; wave-7 P1 |
| 6.3(롤백 미리보기) | 롤백 성공 뒤 자기 미리보기를 다시 받지 않는다(무효화 predicate와 `enabled`) | `RollbackDialog.tsx`; wave-7 P1 |
| 2.1(진입 청크 크기) | 진입 청크 크기를 590 kB, gzip 약 189 kB로 고침 | wave-7 통합 빌드의 `vite build` 보고값(589.69 kB, gzip 188.76 kB) |
| 2.4(`unavailable` 화면) | `status.reason`이 `seed_source_missing`이나 `seed_profile_mismatch`면 공통 설명 대신 그 이유의 문구를 보인다 | 시드 이유에는 공통 문구("없거나 폴더가 아니거나 쓸 수 없다")가 틀리고, `seed_profile_mismatch`는 사용자가 `.env`를 고쳐야 풀린다(`AppShell.vaultUnavailableReasonText`, `02` 8.3) |
| 2.4(`unavailable` 화면, 활성 프로파일 없음), 7.1(동적 선택지), 7.4(`patch` 동작), 9.4(분석 대상) | `seed_profile_mismatch`와 그 문구를 지우고 `seedSourceMissing` 문구의 안내를 적었다. 지운 프로파일을 적은 예전 볼트가 '활성 프로파일 없음' 표시로 열린다고 적고, 예를 `computational-sim`과 그 복제본(`01` 2.6)의 것으로 바꿨다 | 소유자의 요청으로 샘플 세트를 고르는 설정과 다른 내장 프로파일을 지웠다(개요 D-34). `frontend/src/components/shell/AppShell.tsx`의 `UNAVAILABLE_REASON`, `frontend/src/i18n/{en,ko}.ts` |
