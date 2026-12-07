# frontend/src module map

What wave 4A (T4.1 API layer, T4.2 shell) and wave 4B (T4.2b preparation, T4.3–T4.8 screens) export, taken from
the code. Later cards build on these names instead of re-creating them. Design:
`docs/superpowers/specs/2026-12-06-lab-second-brain-web-design/06-frontend.md`; HTTP and WebSocket contract:
`05-api.md`.

## Ground rules that the code already enforces

- Only `src/api/**` and `src/test/**` touch `fetch` / `WebSocket` (ESLint). Screens call the functions below.
- Every GET function takes `signal?: AbortSignal` last: pass TanStack's `signal` from `queryFn`.
- Write functions that need a version take `ifMatch: string`: the `sha256` the server returned, unchanged.
- Paths are vault-relative strings; the API layer encodes them.
- Query keys come from `keys` (`api/keys.ts`), never hand-written arrays. `/ws/events` invalidation (`api/events.ts`)
  relies on the `[area, resource, args]` shape.
- `QueryClient` (main.tsx): `staleTime` 30 s, `refetchOnWindowFocus: false`, `retry: false` (apiGet already retries
  once on `client_network`).
- Pages are lazy route modules that export `Component` (`router.tsx`).
- Colours only through the tokens of 06 2.5 (`bg-surface`, `text-fg`, `text-muted`, `border-border`,
  `text-accent`, `text-critical`, `bg-warning/10`, ...); prefer the class helpers in `components/common/styles.ts`.

## Working rules for the screen cards

Several screen cards run at the same time; each one stays inside its own files.

- Messages: add keys only to your area's `i18n/parts/<area>.ts` (`markdown`, `editor`, `workspace`, `tables`,
  `lineage`, `approvals`, `assistant`, `overview`, `settings`, `capture`). Each file exports `<area>En` (`as const`,
  the source of keys) and `<area>Ko: Widen<typeof <area>En>` (`Widen` from `i18n/parts/types.ts`). They are mounted
  as the `<area>` namespace, so a new key is `t('<area>.<key>')` without touching `en.ts` / `ko.ts`; give both
  languages the same placeholders (`i18n.test.ts` checks it). `lineage` also holds the `lineage.<code>` messages:
  do not reuse a code name as a screen key.
- Styles: put area CSS in the area's file under `styles/` (`markdown.css`, `pele.css`, `editor.css`, `canvas.css`,
  `tables.css`, `assistant.css`, `capture.css`), all imported from `styles/index.css`. Colours still come only from
  the tokens.
- Links after a save: `vault.changed` skips the app's own writes, so after a successful save the saving screen
  invalidates `keys.links(path)` itself (and updates `notes.file` / `canvas.file` from the response). Links of other
  notes are refreshed by the batched 500 ms window.

## src/api

### client.ts

- `apiGet<T>(path, query?, { signal? }): Promise<T>`; `apiSend<T>(method: 'POST'|'PUT'|'PATCH'|'DELETE', path,
{ query?, body?, form?, ifMatch?, signal?, timeoutMs? }): Promise<T>` (adds `X-LSB-Request`, `If-Match: "<sha>"`).
- `ApiError` (`status`, `code`, `message`, `details`, `requestId`), `isApiError(e)`, `isAbortError(e)`,
  `errorFromResponse(res)`, `buildUrl(path, query?)`, `segment(value)`, `unsafeRequestHeaders()`.
- `CLIENT_NETWORK`, `CLIENT_TIMEOUT`, `CLIENT_BAD_RESPONSE`, `CLIENT_CODES`.
- Types: `Query`, `QueryValue`, `SendMethod`, `GetOptions`, `SendOptions`.

### types.ts

Type names are the `ts` block names of 05 (e.g. `Status`, `Capabilities`, `Job`, `NoteDoc`, `SaveResult`,
`Property`, `FieldDef`, `SearchHit`, `NameHit`, `Candidate`, `TableQuery`, `TableResult`, `PresetResult`,
`LineageGraph`, `CanvasDoc`, `AssistantEvent`, `Badge`, `ServerEvent`, `Notification`, `Settings`, ...).
Names given here to inline responses: `VaultAdoption`, `NoteTree`, `NoteLinks`, `LinkResolution`, `TemplatesInfo`,
`LinkOptions`, `ApprovalList`, `ApprovalSyncResult`, `MeasurementRunResult`, `PresetList`, `LineageTrace`,
`ProfileList`, `ProfileDetail`, `SetActiveProfileResult`, `GuardrailRules`, `AuditLogPage`,
`NotificationConfirmResult`, `JobResponse`, `ListPage<T>`, `ItemList<T>`. Error details: `WriteConflictDetails`
(409 `write_conflict`, 05 1.3), `BatchPartiallyCommittedDetails` (409 `batch_partially_committed`), `SizeLimitDetails`
(413 `size_limit`). `AdoptionPreview` has the backend's concrete preview fields (`md_count`,
`dirty_paths`, `adoptable`, ...); `TreeFile.ext` and `NameHit.ext` are lower case without the dot (`md`, `canvas`).
Request parameter types: `PageParams`,
`JobListParams`, `NotificationListParams`, `NoteTreeKind`, `SearchParams`, `NameParams`, `ApprovalListParams`,
`LineageTraceParams`, `SnapshotListParams`, `AuditLogParams`.

### keys.ts

- `keys.<factory>(...)` returns `[area, resource, args]`: `status()`, `vaultAdoption()`, `capabilities()`,
  `settings()`, `jobs(params?)`, `job(id)`, `notifications(params = OPEN_NOTIFICATIONS)`, `profiles()`,
  `profile(id)`, `profileFiles(id)`, `profileFile(id, path)`, `pluginTrust(id)`, `templates()`,
  `templateForm(form)`, `linkOptions(request)`, `renderPreview(request)`, `conversations(params?)`,
  `conversation(id)`, `assistantStatus()`, `guardrailRules()`, `guardrailAuditLog(params?)`, `noteTree(kinds?)`,
  `noteFile(path)`, `noteNames(params)`, `noteResolve(target, from?)`, `pending(id)`, `search(params)`,
  `links(path)`, `relatedSlides(path)`, `lineageSummary(path)`, `lineageGraph(filter?)`, `lineageTrace(params)`,
  `approvals(params?)`, `approvalDetail(path)`, `measurementsPending(params?)`, `measurementResult(path)`,
  `tableTypes()`, `tableQuery(query)`, `presets()`, `presetRun(id, params?)`, `canvasList()`, `canvasFile(path)`,
  `auditSummary()`, `auditReports(limit?)`, `gitStatus()`, `snapshots(params?)`, `snapshotFiles(sha)`,
  `snapshotDiff(sha, path)`, `rollbackPreview(batchId)`.
- `VAULT_AREAS`, `APP_AREAS`, `OPEN_NOTIFICATIONS`, `areaKey(area)`, `vaultAreaPrefixes()`, `keyArea(k)`,
  `keyResource(k)`, `keyPath(k)`, `isVaultKey(k)`, `isVaultListKey(k)`, `isPathKey(k, path)`.
- Types: `VaultArea`, `AppArea`, `Area`, `KeyArgs`, `ApiKey`.

### events.ts (/ws/events, mounted once by AppShell)

- `useServerEvents({ onJobSettled?, random? }): { connection, disconnectedLong, staleVersion }`.
- `applyServerEvent(client, event, lists)`, `createListInvalidation(client, delayMs?)`, `EventSocket`,
  `parseServerEvent(raw)`, `reconnectDelay(attempt, random?)`, `eventsUrl(location?)`.
- `RECONNECT_DELAYS_MS`, `RECONNECT_JITTER`, `DISCONNECTED_LONG_MS`, `LIST_BATCH_MS`, `EVENTS_PATH`.
- Types: `ConnectionState`, `ServerEventsState`, `UseServerEventsOptions`, `EventSocketOptions`, `AppliedEvent`,
  `ListInvalidation`.
- A save does not invalidate its own `notes.file` / `links(path)` / `canvas.file` (own-write skip, 06 2.3): the
  saving screen updates or invalidates those itself.
- `vault.changed` invalidates the changed paths' own keys at once; list-like vault keys and every key of the `links`
  area (backlinks of other notes change too) are invalidated together once per `LIST_BATCH_MS` window.

### sse.ts

- `askAssistant(body: AskRequest, { onEvent }: AskHandlers, signal?): Promise<AssistantEvent>` resolves with the
  terminal event (`done` / `error` / `disabled`). `ASK_PATH`. Fold events with `lib/streaming.ts`.

### codes.ts

`ERROR_CODES`, `NOTIFICATION_TYPES`, `CLAUDE_ERROR_CODES`, `RETRYABLE_CLAUDE_CODES`, `LINEAGE_CODES`,
`CLIP_WARNING_CODES`, `MERMAID_CODES`, `CODE_NAMESPACES` and types `ErrorCode`, `NotificationType`,
`ClaudeErrorCode`, `LineageCode`, `ClipWarningCode`, `MermaidCode`, `CodeNamespace`.

`ERROR_CODES` holds every code of `backend/api/errors.py` (checked by `i18n.test.ts` against
`src/test/backend-error-codes.json`), the worker codes of 03 (`Job.error.code`, `last_run.error_code`,
`ConfirmResult.reason`, the `code` param of the PPT and analysis notifications) and the `client_*` codes.
`CLAUDE_ERROR_CODES` adds the two local stream codes `conversation_not_found` and `index_not_ready` (retryable).

### Router modules

| Module           | Exports                                                                                                                                                                                                                                                                                                                                       |
| ---------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| system.ts        | `getHealth`, `getStatus`, `getCapabilities`, `getSettings`, `getVaultAdoption`, `postVaultAdoption(profileId)`, `listJobs(params?)`, `getJob(id)`                                                                                                                                                                                             |
| notes.ts         | `getNoteTree(kinds?)`, `getNote(path)`, `saveNote(path, text, ifMatch)`, `patchProperties(path, patch, ifMatch)`, `createNote(request)`, `trashNote(path, ifMatch)`, `searchNotes(params)`, `suggestNames(params)`, `getNoteLinks(path)`, `resolveLink(target, from?)`, `getRelatedSlides(path)`, `getLineageSummary(path)`, `getPending(id)` |
| attachments.ts   | `attachmentByNameUrl(name)`, `attachmentFileUrl(path)`, `slideImageUrl(contentHash, n)` (URLs for `<img src>`, no fetch)                                                                                                                                                                                                                      |
| templates.ts     | `getTemplates`, `getForm(form)`, `getLinkOptions(request)`, `previewRender(request)`, `renderTemplate(request, ifMatch?)`, `previewBatch(request)`, `commitBatch(jobId, skipInvalid)`, `validateTemplate(text)`; type `BatchPreviewRequest`                                                                                                   |
| clip.ts          | `previewClip(url)`, `saveClip(request)`, `CLIP_TIMEOUT_MS` (45 s), `CLIP_SERVER_MAX_MS` (40 s)                                                                                                                                                                                                                                                |
| approvals.ts     | `listApprovals(params?)`, `getApprovalDetail(path)`, `decideApproval(path, 'approved'\|'rejected', ifMatch)`, `suggestLinks(sourcePath)`, `unlinkAutoLink(request)`                                                                                                                                                                           |
| measurements.ts  | `listPendingMeasurements(params?)`, `runMeasurements(paths)`, `reanalyzeMeasurement(path, waive?)`, `getMeasurementResult(path)`                                                                                                                                                                                                              |
| tables.ts        | `listTableTypes`, `queryTable(query)`, `listPresets`, `runPreset(id, params?)`                                                                                                                                                                                                                                                                |
| lineage.ts       | `getLineageGraph(filter?)`, `traceLineage(params)`                                                                                                                                                                                                                                                                                            |
| canvas.ts        | `listCanvases`, `getCanvas(path)`, `saveCanvas(path, document, ifMatch)`, `createCanvas(request)`, `exportLineageCanvas(request)` (trash a canvas with `notes.trashNote`)                                                                                                                                                                     |
| assistant.ts     | `listConversations(params?)`, `getConversation(id)`, `deleteConversation(id)`, `getAssistantStatus`, `askAssistant` (re-export)                                                                                                                                                                                                               |
| profiles.ts      | `listProfiles`, `getProfile(id)`, `setActiveProfile(profileId)`, `cloneProfile(id, request)`, `listProfileFiles(id)`, `getProfileFile(id, path)`, `saveProfileFile(id, path, text, ifMatch?)`, `validateProfile(id, files?)`, `getPluginTrust(id)`, `trustPlugins(id, files)`, `reloadProfiles`                                               |
| git.ts           | `getGitStatus`, `listSnapshots(params?)`, `getSnapshotFiles(sha)`, `getSnapshotDiff(sha, path)`, `previewRollback(batchId)`, `rollbackBatch(batchId)`                                                                                                                                                                                         |
| audit.ts         | `getAuditSummary`, `runAudit`, `listAuditReports(limit?)`                                                                                                                                                                                                                                                                                     |
| ppt.ts           | `rescanPpt`                                                                                                                                                                                                                                                                                                                                   |
| guardrails.ts    | `getGuardrailRules`, `getGuardrailAuditLog(params?)`                                                                                                                                                                                                                                                                                          |
| notifications.ts | `listNotifications(params = OPEN_NOTIFICATIONS)`, `confirmNotification(id, ifMatch?)`, `dismissNotification(id)`                                                                                                                                                                                                                              |

## src/test (test-only)

- `api.ts`: `mockApi(routes?)` returns `{ requests, unhandled, calls(route), last(route?), set(routes), fetch }`;
  route keys look like `'GET /api/jobs/:id'`. Replies: `json(body, { status?, headers? })`,
  `envelope(status, code, { details?, message?, requestId? })`, `noContent()`, `text(body, status?, type?)`,
  `sse(chunks, status?)`, `sseFrame(event, data)`, `networkError()`, `hang()`, `sequence(...replies)`.
  `expectRoute({ route, call, reply?, query?, params?, body?, ifMatch? })` checks one API function's request.
  Types: `Reply`, `RecordedRequest`, `RouteHandler`, `Routes`, `MockApi`, `RouteExpectation`.
  Backend route guard: a mocked `/api` route key that matches no backend route throws at once (in `mockApi()` or
  `set()`), and a request to an `/api` path with no backend route fails the test when it finishes, even if the app
  swallowed the 404. Use real routes in mocks, never placeholders such as `/api/x`. `/ws/events`, `/assets/...` and
  root files are not checked.
- `routes.ts`: the backend route list and its matching. `backendRoutes()` reads
  `backend/tests/data/api/routes.json` (`{ method, path }[]`, FastAPI path syntax such as `/api/jobs/{job_id}`);
  `isApiPath(path)`, `patternSegments(mockPath)`, `requestSegments(pathname)`,
  `findBackendRoute(method, segments, routes?)`, `unknownRouteMessage(what, method, path)`, `BACKEND_ROUTES_FILE`,
  `REGENERATE_ROUTES_COMMAND`. Types `BackendRoute`, `PathSegment`. A backend `{name}` matches one non-empty
  segment, `{name:path}` the rest; a mock `:id` matches only a backend parameter. When the backend adds or renames
  a route, `backend/tests/test_api_route_list.py` fails until the list is regenerated from the repository root:

  ```sh
  PYTHONPATH=. .venv/bin/python -m backend.tests.test_api_route_list
  ```

- `src/api/backendRoutes.test.ts` reads every `src/api/*.ts` with the TypeScript syntax tree and checks each
  `apiGet` / `apiSend` / `fetch` path and `/api` URL literal against the same list. A call whose path or method it
  cannot read fails the test; write paths as literals, template literals, local constants or local helpers.
- `ws.ts`: `installFakeWebSocket(): { sockets, latest() }`; `FakeWebSocket` with `open()`, `receive(frame)`,
  `serverClose(code?, reason?)`, `sent`, `closedByClient`.
- `shared.ts`: `loadShared(rel)`, `loadSharedJson<T>(rel)`, `sharedPath(rel)`, `SHARED_DATA_DIR`.
- `backend-error-codes.json`: `{ source, codes }`, the sorted keys of `STATUS_BY_CODE` in `backend/api/errors.py`
  plus its generic `bad_request`. `i18n.test.ts` fails when one of them has no `error.<code>` message. Regenerate it
  from the repository root after the backend adds a code:

  ```sh
  PYTHONPATH=. .venv/bin/python -c "import json; from backend.api import errors; \
  codes = sorted(set(errors.STATUS_BY_CODE) | {errors._GENERIC_CLIENT_ERROR_CODE}); \
  print(json.dumps({'source': 'backend/api/errors.py', 'codes': codes}, indent=2))" \
  > frontend/src/test/backend-error-codes.json
  ```

- `setup.ts` calls `vi.unstubAllGlobals()` after each test, so `mockApi` / `installFakeWebSocket` need no manual
  restore (and must be installed per test, not in `beforeAll`). It also holds every jsdom stub (06 10.2 plus
  `SVGElement.prototype.getBBox` for React Flow and `Range.prototype.getClientRects` / `getBoundingClientRect` for
  CodeMirror); test files do not define their own.
- `components/shell/testing.tsx`: `statusFixture(overrides?)`, `capabilitiesFixture(overrides?)`,
  `createTestQueryClient()`, `seedShell(client, status?, capabilities?)`,
  `renderRoutes(routes, { client?, path? })`, `renderWithProviders(ui, { client?, path? })` (returns the Testing
  Library result plus `client` and `router`; binds nav.ts to a memory router). Types `RenderOptions`, `Rendered`.

## src/components/common

| Component      | Props                                                                                                                                                                    |
| -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `Dialog`       | `open`, `onClose`, `title`, `description?`, `children?`, `footer?`, `size?: 'sm'\|'md'\|'lg'\|'xl'`, `initialFocusRef?`, `closeOnBackdrop?` (default true), `className?` |
| `Drawer`       | `open`, `onClose`, `title`, `children?`, `actions?`, `side?: 'right'\|'left'`, `width?: 'sm'\|'md'\|'lg'`, `initialFocusRef?`, `className?`                              |
| `Tabs`         | `label`, `items: TabItem[]` (`{ id, label, badge?, disabledReason? }`), `value`, `onChange(id)`, `children?`, `className?`, `panelClassName?`                            |
| `DiffView`     | `before`, `after`, `beforeLabel?`, `afterLabel?`, `context?` (default 3), `className?`                                                                                   |
| `NoteLink`     | `name`, `path?: string \| null` (string opens it, null draws unresolved, undefined resolves `name` on click), `from?`, `children?`, `className?`                         |
| `NoteCombobox` | `value`, `onChange`, `label`, `types?`, `kind?`, `showType?`, `placeholder?`, `disabled?`, `onSelect?(hit)`, `id?`, `className?`                                         |
| `SlideImage`   | `path: string \| null`, `slideNumber?`, `text?`, `alt?`, `className?`                                                                                                    |
| `StatusBadge`  | `status`, `color?` (JSON Canvas preset `"1"`–`"6"`, anything else is neutral), `emptyLabel?`, `className?`. The only status badge (Tables, Lineage, Workspace)           |
| `PathText`     | `value`, `root?`, `copyable?` (default true), `warnAbsolute?` (default false), `className?`                                                                              |
| `EmptyState`   | `title`, `description?`, `action?: { label, to?, onClick?, disabledReason? }`, `icon?: LucideIcon`, `className?`                                                         |
| `ErrorPanel`   | `error: unknown`, `onRetry?`, `title?`, `className?`                                                                                                                     |

Other exports: `NAME_SUGGEST_DELAY_MS`, `suggestionValue(hit)` (NoteCombobox); `formatSlideNumber(n)`
(SlideImage); `presetColor(color)` (StatusBadge); `isAbsolutePathValue(value)`, `hostPath(root, value)` (PathText); prop types `DialogProps`,
`DrawerProps`, `TabItem`, `TabsProps`, `DiffViewProps`, `NoteLinkProps`, `NoteComboboxProps`, `SlideImageProps`,
`PathTextProps`, `EmptyStateAction`, `EmptyStateProps`, `ErrorPanelProps`.
Helpers: `styles.ts` (`buttonClass.{primary,secondary,ghost,danger}`, `iconButtonClass`, `inputClass`, `linkClass`,
`toneClass.{info,success,warning,critical}`, type `Tone`); `useModalFocus(open, containerRef, onClose,
initialFocusRef?)`; `useDebouncedValue(value, delayMs)`.

## src/components/shell

- `AppShell.tsx`: `AppShell` (route component), `ShellLoading`.
- `NavRail.tsx`: `NavRail`, `NAV_ITEMS`, type `NavItem`.
- `StatusBanner.tsx`: `StatusBanner({ status, events })`, `statusBanners(status, events, language, reload?)`,
  `writesSuspendedCause(status, language)`, `gitProblemText(language, gitState)` (also Settings > Git),
  `suspensionReasonText(language, reason)` (`vault_*`, `policy_error`, `audit_degraded`, `git_<state>`),
  `PROFILE_SETTINGS_URL`, types `Banner`, `BannerAction`, `StatusBannerProps`.
- `NotificationCenter.tsx`: `NotificationCenter({ count })`, `NotificationList({ limit?, className? })` (Overview
  uses `limit={5}`), `NotificationItem({ notification })`, `notificationText(language, n)` (an unknown `params.code`
  reads as `error.unknown` with the code), `pendingIdOf(n)`, `sourcePathOf(n)` (the deck of a pathless PPT
  notification), `confirmReasonText(language, reason)`.
- `JobTray.tsx`: `JobTray`, `JobRow({ job })`, `trackJob(client, job, language)` (put a job a screen just started
  into the tray), `announceSettledJob(language, job)`, `settledJobNotice(language, job)`, `jobKindLabel`,
  `jobStateLabel`, `isActiveJob`.
- `CommandPalette.tsx`: `CommandPalette`, `usePaletteCommands(query)`, `filterCommands(commands, query)`,
  `isPaletteShortcut(event, mac?)`, `isMacPlatform()`, `setPaletteSave(handler)`, `usePaletteSave(handler)` (the
  Markdown editor and `CanvasBoard` register their save while dirty and writable), `NOTE_QUERY_MIN`, type `PaletteCommand`.
- `AdoptionGate.tsx`: `AdoptionGate`, `dirtyPathsOf(preview, error)`, `unsafeConfigKeysOf(error)` (`details.keys`
  of 409 adoption_unsafe_git_config, shown for both GET and POST).
- `ModalHost.tsx`: `ModalHost` (renders `ui.modal`: `NoteChooser`, and through `React.lazy` `QuickCaptureModal`,
  `WebClipModal`, `BatchImportModal`, `PendingDiffDialog`, `RollbackDialog`, so they stay out of the entry chunk;
  a skeleton dialog while a chunk loads, an error dialog if it fails), `linkName(target)`, `linkHeading(target)`.
  The chooser's `target` may carry `#Heading`; the chosen note opens at that heading.
- `Notices.tsx`: `Notices`, `NOTICE_TIMEOUT_MS`.
- `useShellData.ts`: `useStatus()`, `useCapabilities()`, `statusQuery()`, `capabilitiesQuery()`.
- `useFeatureGates.ts`: `useFeatureGates(): FeatureGates`, `featureGates(status, capabilities, language)`,
  `FEATURE_GATE_NAMES`. Each gate is `string | null` (null = enabled, string = disabled reason):
  `write`, `index`, `quickCapture`, `batchImport`, `templateValidate`, `webClip`, `presets`, `lineage`, `analysis`,
  `auditRun`, `pptRescan`, `assistant`, `suggest`, `pptRender`.

## src/lib

- `store.ts` (UI state outside TanStack, persisted under `UI_STORAGE_KEY = 'lsb-ui'` except `paletteOpen`, `modal`,
  `notices`): `getUi()`, `setUi(patch)`, `useUi(select)`, `subscribeUi(listener)`, `initUi(overrides?)`,
  `resolveTheme(theme)`, `applyTheme(theme?)`, `applyLanguage(language?)`, `watchSystemTheme()`, `toggleTheme()`,
  `toggleLanguage()`, `pushNotice(tone, text): id`, `dismissNotice(id)`. Types: `Theme` (`'light'|'dark'|'system'`),
  `ResolvedTheme`, `NoticeTone`, `Notice`, `UiState` (`theme`, `language`, `panelWidths`, `paletteOpen`, `modal`,
  `notices`), `ModalState` (`quickCapture { form? }`, `webClip`, `batchImport`, `pendingDiff { pendingId,
notificationId }`, `rollbackPreview { batchId }`, `noteChooser { target }`, or `null`).
- `streaming.ts`: `createSseParser()`, `parseAssistantEvent(message)`, `applyAssistantEvent(state, event)`,
  `EMPTY_ANSWER`, `badgeKey(badge)`, `openFence(source)` (06 3.5; the preview and assistant cards reuse it),
  `fenceStep(open, line)` (one line of the same fence tracking; `sliceSlideSection` uses it); types `SseMessage`,
  `SseParser`, `AnswerSegment`, `StreamingAnswer`, `OpenFence`.
- `diff.ts`: `diffLines(before, after)`, `splitLines(text)`, `exceedsDiffLimit(a, b)`, `DIFF_MAX_LINES`; types
  `DiffOp`, `DiffHunk`.
- `ofm.ts` (06 3.2, shared vectors): `extractWikilinks(markdown)`, `splitWikilinks(text)`, `parseWikilink`,
  `embedSize(display)`, `isImageTarget`, `IMAGE_EXTENSIONS`, `canonicalCallout`, `matchCalloutMarker`,
  `parseCallout`, `CALLOUT_CANONICAL`; types `WikilinkRef`, `WikilinkSegment`, `EmbedSize`, `Callout`,
  `CalloutCanonical`, `CalloutFold`.
- `mermaid.ts` (the only module that imports `pele`): `MERMAID_OPTIONS`, `renderMermaid(source)`,
  `describeMermaidError`, `mountMermaid(host, source, hooks)`, `mermaidMountOptions`; types `Mounted`, `ZoomLabels`
  (re-exported from pele), `MermaidCode`, `MermaidFailure`, `MermaidRender`, `MermaidHooks`.
- `columns.ts` (06 9.2, pure): `columnKind`, `buildColumnSpecs`, `readEntityProfile`, `readAnalysisBlock`,
  `matchesFilter`, `matchesFilters`, `isEmptyFilter`, `toServerFilters`, `compareValues`, `sortsLast`, `sortRows`,
  `cellText`, `cellKey`, `isBlank`, `isUncertain`, `isGroupable`, `linkTargets`, `distinctValues`, `UNCERTAIN`,
  `routeFilters(state)` (router state from the Overview KPI cards); types `ColumnKind`, `ColumnSpec`, `SortSpec`,
  `SortEntry`, `FilterValue`, `ColumnFilterEntry`, `NumberRange`, `DateRange`, `StatusColors`, `EntityProfile`,
  `AnalysisBlock`, `TablesRouteState`. `AnalysisBlock` (`entity`, `stateField`, `pendingValue`, `doneValue`,
  `qualityField`) is the one type for the profile's analysis block, used by Tables and the Overview KPI cards.
- `canvasFlow.ts` (06 8.3): `canvasToFlow(doc): [nodes, edges]`, `flowToCanvas(doc, nodes, edges)`, `nodeToFlow`,
  `edgeToFlow`, `nodeGeometry`, `flowRect`, `autoSides`, `refreshAutoSides`, `moveNodes`, `moveGroup`,
  `containedIds`, `withKey`, `restyleEdge`, `sameElements`, `newCanvasId`, `cssColor`, `isSide`, `flowTypeOf`,
  `SIDES`, `CANVAS_FLOW_TYPES`; types `CanvasDocument`, `CanvasNode`, `CanvasEdge`, `FlowNode`, `FlowEdge`,
  `CanvasNodeData`, `CanvasEdgeData`, `Side`, `End`, `Rect`, `CanvasFlowType`.
- `lineageLayout.ts` (06 8.2): `layoutLineage(nodes, edges, opts?)`, `layoutByColumn`, `usesSimpleLayout(n)`,
  `lineageOf(id, edges)`, `lineageFromSets(id, ancestors, descendants)`, `LINEAGE_NODE_WIDTH` / `_HEIGHT` /
  `_RANK_GAP` / `_NODE_GAP`, `DAGRE_NODE_LIMIT`; types `XY`, `LayoutNode`, `LayoutEdge`, `LayoutOptions`, `Lineage`.

## Screen components (wave 4B)

Lazy-split modules (06 2.1; never import them statically from a page or the shell): `MarkdownPreview`,
`PeleMermaid`, `KatexMath`, `CodeEditor`, `LineageCanvas`, `CanvasBoard`. Use
`lazy(() => import('<module>').then((m) => ({ default: m.<Name> })))` inside `Suspense`.

- `components/markdown`: `MarkdownPreview({ source, variant: 'note'|'model', streaming?, className?, onOpenNote?,
noteExists?, scrollTarget? })` (06 3.1; `scrollTarget: { heading, key }` scrolls once per key);
  `PeleMermaid({ source, className?, onOpenNote?, onOpenExternal? })`;
  `KatexMath({ tex, display? })`; `previewPipeline({ variant, noteExists, streaming })` (`pipeline.ts`),
  `rehypeWikilinks`, `rehypeCallouts`, `PREVIEW_COMPONENTS` / `PreviewContext`, `scrollToHeading` and type
  `ScrollTarget` (`headings.ts`);
  types `MarkdownPreviewProps`, `PeleMermaidProps`, `KatexMathProps`, `PreviewVariant`.
- `components/editor`: `CodeEditor` (props exactly 06 5.1: `value`, `onChange`, `language: 'markdown'|'yaml'|'knap'`,
  `dark?`, `readOnly?`, `className?`, `searchNotes?`, `onSave?`, `diagnostics?`), plus `revealOffset(host, offset)`,
  `languageExtension`, `minimalChange`; `MarkdownEditor({ path, actions?, className? })`, `PropertiesEditor`,
  `ConflictDialog`, `PendingDiffDialog({ pendingId, notificationId?, onClose, onMergeInEditor? })`,
  `MarkdownEditor` also takes `scrollTarget?` (edit mode switches to preview, `modeShowingPreview`),
  `useNoteSession`, `useKnapDiagnostics` / `knapDiagnosticsToEditor` / `KNAP_VALIDATE_DELAY_MS`, `knapOverlay`,
  `wikilinkCompletionSource`, `searchNoteNames` / `nameHitSuggestion`, `setEditorCompare` / `useEditorCompare`,
  `rememberOwnWrite` / `isOwnWrite`, `propertyValues.ts` helpers. `fixtures.ts` is test-only.
- `components/workspace`: `FileTree({ selected })`, `SearchPanel({ initialQuery })`, `LinkPanel({ path })`,
  `LineageSummaryView`, `RelatedSlides`, `workspaceModel.ts` (`buildTree`, `splitSnippet`, `groupBacklinks`, ...).
- `components/tables`: `EntityTable({ type, profileId, initialFilters? })`, `NoteTable`, `FilterBar`,
  `PresetPanel({ preset })`, `PresetTable`, `BarChart`, `ResultDrawer`, `UncertainMark` / `CellValue` (`cells.tsx`),
  `analysis.ts` (`rowAnalysis`, `blockedText`, `MAX_RUN_PATHS`, `ROLLBACK_HOLD`).
- `components/lineage`: `LineageView`, `LineageCanvas({ graph, positions, selected, highlight, onSelect?,
onNodeMoved?, readOnly? })` (`readOnly`: no drag, connect or selection; the Tables lineage preset uses it),
  `CanvasBoard({ path })`, `LineageFilterBar`, `LineageDetail`, `ExportCanvasDialog`,
  `EntityNodeView`, `useColorMode()`, `filter.ts` (`toLineageFilter`, `filterKey`, `exportPath`,
  `exportPositions`), `canvasConflict.ts`, `canvasNodes.tsx`. `fixtures.ts` is test-only.
- `components/approvals`: `CandidateList`, `CandidateReview`, `EvidenceText`, `splitEvidence` (`evidence.ts`, code
  points), `SuggestDialog`, `useDecks` / `decksOf` (`decks.ts`). `testing.ts` is test-only.
- `components/assistant`: `ChatThread`, `AnswerView`, `CitationBadge`, `CitationDrawer`, `ConversationList`,
  `QuestionForm`, `LiveTurnStatus`, `useAskStream`, `MarkdownPreview` (lazy, `preview.ts`), `sliceSlideSection`,
  `wikilinkTargets` (`text.ts`). `testing.tsx` (fixtures, `FakeMarkdownPreview`) is test-only.
- `components/overview`: `KpiCards` (navigates to Tables with `TablesRouteState`; reads the analysis block with
  `readAnalysisBlock`), `AuditActions`, `AuditReports`,
  `SnapshotList`, `RollbackDialog({ batchId, onClose })`, `RollbackSummary`.
- `components/settings`: `ProfilesTab`, `ProfileFiles`, `ProfileErrors`, `PluginTrustDialog`, `GuardrailsTab`,
  `GitTab` (`pushCommand(vaultPath)`, `unsafeConfigCommand(vaultPath)`), `ClaudeTab`, `EnvTab`, `CopyButton`,
  `JsonView`, `settingsTableClass`.
- `components/capture`: `QuickCaptureModal({ form?, onClose })`, `WebClipModal({ onClose })` (elapsed seconds while
  fetching; a still-working note after `CLIP_SLOW_AFTER_MS`),
  `BatchImportModal({ onClose })`, `FormFields`, `formState.ts` (`initialValues`, `applyLinkDefault`,
  `renderRequest`, ...), `LINK_OPTIONS_DELAY_MS`, `PREVIEW_DELAY_MS`, `messages.ts`
  (`sizeLimitText(language, details)` for 413 size_limit, `partialCommitOf(error)` for 409
  batch_partially_committed, `rowCodeText(language, code)`: `capture.rowCode.<code>`, then `error.<code>`, then the code; `templateWarning(language, raw)`: knap warning
  `line:column CODE: message` as `capture.templateWarning.<CODE>`, unknown codes and free text as sent).

## src/nav.ts

`bindNavigation(router)` (main.tsx and test helpers), `navigateTo(to, state?)`, `workspaceUrl(path)`,
`canvasUrl(path)`, `openNote(path, heading?)`, `openVaultPath(path, heading?): boolean` (.md to Workspace, .canvas
to Lineage), `openNoteByName(target, from?, subpath?): Promise<OpenByNameResult>` (GET /api/notes/resolve;
ambiguous opens the chooser modal with `target#heading`, others report a notice), `headingOf(state)`.
A heading travels as router state `WorkspaceRouteState = { heading }` (not in the URL); the Workspace turns it
into the preview's `scrollTarget` keyed by `location.key`. `#^block` subpaths only open the note.
Types `NavigationTarget`, `OpenByNameResult`, `WorkspaceRouteState`.

## src/i18n/index.ts

`useT(): Translate` (`t(key, params?)`, type-checked keys and placeholders), `useLanguage()`,
`translate(language, key, ...args)`, `codeMessage(language, namespace, code, params?)`,
`errorMessage(language, error)`, `hasCodeMessage(namespace, code)`, `localize(text, language)` (for `LocalizedText`),
`isMessageKey(key)`, `placeholdersOf(text)`, `LANGUAGES`. Types: `Language` (`'ko'|'en'`), `Messages`,
`MessageKey`, `PlainMessageKey`, `ParamsOf`, `ParamValue`, `MessageParams`, `TranslateArgs`, `Translate`.
`i18n/parts/types.ts`: `Widen<T>`. Each `i18n/parts/<area>.ts` exports `<area>En` and `<area>Ko`.
Shell and shared strings go into both `ko.ts` and `en.ts` with the same placeholders (`i18n.test.ts` checks it);
screen strings go into `i18n/parts/<area>.ts` (see "Working rules for the screen cards").
