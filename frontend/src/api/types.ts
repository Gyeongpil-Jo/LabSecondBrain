// Hand-written types for the HTTP and WebSocket contract of 05-api.md.
// Types named in a 05 `ts` block keep that name. Types that 05 only references
// (02 VaultStatus, 03 Job, 04 Badge, ...) use the name of the owning document.
// Response shapes that 05 writes inline in a route table get a descriptive name
// next to the function that returns them. A field with no written type is a
// string (05 3, notation).

// ---------------------------------------------------------------------------
// Common

export type Json = null | boolean | number | string | Json[] | { [key: string]: Json }
export type JsonObject = { [key: string]: Json }

/** 05 1.1: LocalizedText is always a {ko, en} object in responses. */
export type LocalizedText = { ko: string; en: string }

/** 05 1.2: the body of every non-2xx response. */
export type ApiErrorEnvelope = {
  error: { code: string; message: string; details: Record<string, unknown> | null; request_id: string }
}

/** 05 1.4: a paged list; the request takes `limit` and `offset` query parameters. */
export type ListPage<T> = { items: T[]; total: number; limit: number; offset: number }

/**
 * 05 1.3: `details` of 409 write_conflict. `actual_sha256` and `current` are null once the file
 * is gone; `actual_mtime` is also null for profile files. Notes, canvases and profile files add
 * `current` (a canvas carries the parsed `document` instead of `text`; `text` or `document` is
 * null when the bytes on disk cannot be read as UTF-8 or JSON).
 */
export type WriteConflictDetails = {
  path: string
  expected_sha256: string
  actual_sha256: string | null
  actual_mtime: string | null
  current?: { sha256: string; text: string | null } | { sha256: string; document: JsonObject | null } | null
}

/** 02 3.1 / 05 1.5. */
export type WriteOrigin = 'human_edit' | 'human_triggered' | 'agent'

/** 02 3.3 path_classes. */
export type PathClass =
  | 'template'
  | 'lit_import'
  | 'lit_human'
  | 'project_hub'
  | 'candidate'
  | 'ppt_import'
  | 'ppt_knowledge'
  | 'audit_report'
  | 'canvas'
  | 'generated_attachment'
  | 'attachment'
  | 'inbox_note'
  | 'entity_note'
  | 'other_note'

// ---------------------------------------------------------------------------
// 3.1 Status, adoption, jobs (system.py)

/**
 * 02 7.1 / 8.3 plus `unsafe_config` (core/git_manager.py GitState): the repository's own
 * configuration can make git run commands. Neither /api/status nor /api/git/status names the
 * keys; only the adoption routes do (409 adoption_unsafe_git_config, `details.keys`).
 */
export type GitState =
  'ok' | 'locked' | 'detached_head' | 'operation_in_progress' | 'unsupported_layout' | 'unsafe_config'

/** 02 8.3. */
export type VaultStatus = {
  vault: 'initialized' | 'adoption_required' | 'unavailable' | 'read_only'
  git: GitState
  index: 'building' | 'ready'
  audit: 'ok' | 'degraded'
  policy: 'ok' | 'error'
  watch_mode: 'auto' | 'poll'
  /** Why the vault is `unavailable` or `read_only`; null otherwise. */
  reason: string | null
}

/** 04 1.1. */
export type ClaudeStatus = { enabled: boolean; model: string; reason: 'ok' | 'no_api_key'; last_error: string | null }

/** 03 1.1. */
export type WorkerStatus = {
  name: string
  state: 'idle' | 'running' | 'paused' | 'disabled'
  last_run_at: string | null
  last_error: string | null
}

export type Status = VaultStatus & {
  active_profile: string | null
  claude: ClaudeStatus
  workers: WorkerStatus[]
  open_notifications: number
}

export type RootInfo = { mounted: boolean; host_display: string | null }

export type Capabilities = {
  version: string
  dev: boolean
  tools: { knap: boolean; clip_bridge: boolean; ppt_render: boolean; reasons: Record<string, string> }
  roots: Record<'raw' | 'ppt_watch', RootInfo>
  /** The two policy limits are null while the guardrail policy failed to load. */
  limits: {
    max_note_bytes: number | null
    max_attachment_bytes: number | null
    batch_max_rows: number
    batch_max_bytes: number
    question_max_chars: number
  }
}

/**
 * 02 8.3 adoption preview (05 types it as `object`). The dirty fields and `git_branch` are set
 * only for an existing `.git` directory, the `initial_commit_*` fields only without `.git`.
 */
export type AdoptionPreview = {
  md_count: number
  canvas_count: number
  git_layout: 'absent' | 'directory' | 'file'
  git_branch: string | null
  dirty_count: number | null
  /** The first 200 uncommitted paths. */
  dirty_paths: string[]
  adoptable: boolean
  has_obsidian: boolean
  initial_commit_files: number | null
  initial_commit_bytes: number | null
  largest_files: { path: string; bytes: number }[]
  nfd_names: number
  symlinks: number
  frontmatter_errors: number
}

/** GET /api/vault/adoption. */
export type VaultAdoption = { preview: AdoptionPreview; profiles: ProfileInfo[] }

/** `details` of 409 adoption_unsafe_git_config (GET and POST /api/vault/adoption): the repository-local keys. */
export type AdoptionUnsafeConfigDetails = { keys: string[] }

/** 03 1.1 / 05 1.6. */
export type JobKind =
  'analyze' | 'ppt_import' | 'ppt_rescan' | 'knowledge_sync' | 'track_b' | 'vault_audit' | 'analysis_scan'
export type JobState = 'queued' | 'running' | 'succeeded' | 'failed' | 'suspended'

export type Job = {
  id: string
  kind: JobKind
  key: string
  state: JobState
  deduplicated: boolean
  created_at: string
  started_at: string | null
  finished_at: string | null
  batch_ids: string[]
  result: JsonObject | null
  error: { code: string; message: string } | null
}

/** 202 responses of 05 1.6. */
export type JobResponse = { job: Job }

// ---------------------------------------------------------------------------
// 3.2 Notes (notes.py)

/** 02 2.2. */
export type PropertyType =
  'text' | 'number' | 'date' | 'datetime' | 'bool' | 'enum' | 'link' | 'link_list' | 'list' | 'path' | 'unsupported'
export type PropertyScalar = string | number | boolean | null
export type PropertyValue = PropertyScalar | PropertyScalar[]
export type PropertyIssue = 'type_mismatch' | 'uncertain' | 'unquoted_wikilink' | 'nested' | 'multiline'

export type Property = {
  key: string
  type: PropertyType
  value: PropertyValue
  raw: string
  declared: boolean
  issue: PropertyIssue | null
}

/** 01 2.4 field declaration as sent in NoteDoc.entity.fields. */
export type FieldType = Exclude<PropertyType, 'unsupported'>
export type FieldEnumValue = string | { value: string; label: LocalizedText | null; file_label: string | null }

export type FieldDef = {
  key: string
  type: FieldType
  label: LocalizedText
  values: FieldEnumValue[] | null
  link_to: string[] | 'any' | null
  options_filter: string | null
  default: Json
  default_query: { entity: string; where: string } | null
  unit: string | null
  owner: 'human' | 'plugin' | 'system'
  in_form: boolean
  required_when: string | null
  inverse_of: string | null
}

export type FmState = 'ok' | 'none' | 'error'

export type TreeFile = {
  path: string
  name: string
  /** Lower case without the dot: `md`, `canvas`, `png` (the values of the tree's `kinds`). */
  ext: string
  type: string | null
  /** The note's title, or its name when it has none. */
  title: string
  mtime: string
  size: number
  generated_by: string | null
  fm_state: FmState | null
}

/** GET /api/notes/tree. */
export type NoteTree = { folders: string[]; items: TreeFile[]; truncated: boolean }

export type NoteDoc = {
  path: string
  name: string
  sha256: string
  mtime: string
  size: number
  text: string | null
  /** Where the body starts in `text`, in UTF-16 code units: `text.slice(body_offset)` is the body. */
  body_offset: number | null
  fm_state: FmState
  fm_error: string | null
  type: string | null
  properties: Property[]
  entity: { profile_id: string; type: string; label: LocalizedText; fields: FieldDef[] } | null
  /** Null while the guardrail policy failed to load. */
  path_class: PathClass | null
  generated: { generated_by: string; edited: boolean; pending_id: string | null } | null
  read_only: null | 'encoding' | 'too_large'
}

export type SaveResult = {
  path: string
  name: string
  sha256: string
  mtime: string
  changed: boolean
  fm_state: FmState
  fm_error: string | null
}

/** PATCH /api/notes/properties request. */
export type PropertiesPatch = {
  set: { key: string; value: PropertyValue; type?: PropertyType }[]
  remove: string[]
}
export type PropertiesPatchResult = SaveResult & { properties: Property[] }

/** POST /api/notes. */
export type CreateNoteRequest = { path: string; text?: string }
export type CreateNoteResult = SaveResult & { filled_keys: string[] }

/** POST /api/notes/trash. */
export type TrashResult = { path: string; trashed_to: string }

/** 02 9.4. */
export type SearchHit = {
  path: string
  name: string
  title: string
  type: string | null
  snippet: string
  score: number
  generated_by: string | null
}

/** `ext` is lower case without the dot (`md`, `png`), as in TreeFile. */
export type NameHit = { name: string; path: string; title: string; type: string | null; ext: string; unique: boolean }

export type LinkKind = 'property' | 'body' | 'embed'

export type Outlink = {
  name: string
  path: string | null
  field: string | null
  kind: LinkKind
  subpath: string | null
  display: string | null
  line: number | null
  ambiguous: boolean
  target_type: string | null
}

export type Backlink = {
  name: string
  path: string
  title: string
  type: string | null
  field: string | null
  kind: LinkKind
  line: number | null
}

/** GET /api/notes/links. */
export type NoteLinks = { outlinks: Outlink[]; backlinks: Backlink[]; truncated: boolean }

/** GET /api/notes/resolve. */
export type LinkResolution = { path: string | null; ambiguous: boolean }

export type RelatedSlide = {
  import_path: string
  deck: string
  slide_number: number
  image_path: string | null
  link_method: string | null
  evidence_sentence: string | null
  candidate_path: string | null
}

export type LineageSummary = {
  type: string | null
  profile_id: string | null
  in_active_profile: boolean
  parents: {
    field: string
    parent_type: string
    cardinality: 'one' | 'many'
    required: boolean
    items: { name: string; path: string | null; type: string | null; status: string | null }[]
  }[]
  children: {
    type: string
    field: string
    total: number
    items: { name: string; path: string; status: string | null }[]
  }[]
  warnings: { code: string; field: string | null }[]
}

export type PendingDetail = {
  id: string
  path: string
  reason: 'stamp_missing' | 'body_edited'
  created_at: string
  origin_detail: string
  action: string
  dismissed: boolean
  /** Null when the file is gone; `text` is null when it is not UTF-8. */
  current: { sha256: string; text: string | null } | null
  proposed: { sha256: string; text: string }
}

// ---------------------------------------------------------------------------
// 3.4 Templates and batch import (templates.py)

export type TemplateEntity = {
  type: string
  label: LocalizedText
  template: string
  quick_capture: boolean
  name_input: boolean
}
export type QuickAction = { id: string; title: LocalizedText; action: 'create' | 'patch'; entity: string }

/** GET /api/templates. */
export type TemplatesInfo = { profile_id: string; entities: TemplateEntity[]; quick_actions: QuickAction[] }

export type FormRef = { kind: 'entity' | 'action'; id: string }

export type FormWidget =
  'text' | 'select' | 'path' | 'date' | 'datetime' | 'number' | 'tristate' | 'note' | 'notes' | 'list'

export type FormField = {
  key: string
  type: string
  label: LocalizedText
  required: boolean
  required_when: string | null
  name_token: boolean
  widget: FormWidget
  values: { value: string; label: LocalizedText }[] | null
  unit: string | null
  link_to: string[] | 'any' | null
  default: Json | null
  dynamic_options: boolean
  dynamic_default: boolean
}

export type FormSchema = {
  form: FormRef
  action: 'create' | 'patch'
  entity: string
  title: LocalizedText
  name_input: { example: string | null; pattern: string | null } | null
  target: { entity: string; filter: string | null } | null
  fields: FormField[]
}

/** POST /api/templates/link-options. */
export type LinkOptionsRequest = {
  form: FormRef
  field: string
  values: Record<string, Json>
  q?: string
  limit?: number
}
/** `title` and `type` are null when the note has none. */
export type LinkOption = {
  name: string
  path: string
  title: string | null
  type: string | null
  status: string | null
}
export type LinkOptions = { options: LinkOption[]; preferred: string[]; default: string | null }

export type RenderRequest = { form: FormRef; name?: string; values: Record<string, Json>; target?: string }
export type RenderPreview = {
  name: string
  path: string
  text: string
  filled_keys: string[]
  auto_filled: string[]
  warnings: string[]
}
export type RenderResult = {
  op: 'create' | 'patch'
  path: string
  name: string
  sha256: string
  filled_keys: string[]
  auto_filled: string[]
  warnings: string[]
}

/** 03 2.3. */
export type BatchFormat = 'csv' | 'json' | 'bibtex' | 'csl_json'
export type BatchRow = {
  row: number
  status: 'ok' | 'error' | 'conflict'
  name: string | null
  path: string | null
  filled_keys: string[]
  warnings: string[]
  errors: { code: string; field: string | null; message: string }[]
}
export type BatchPreview = {
  job_id: string
  entity: string
  total: number
  ok: number
  errors: number
  conflicts: number
  ignored_columns: string[]
  expires_at: string
  rows: BatchRow[]
}
export type BatchCommitResult = { batch_id: string; created: string[]; skipped: { row: number; code: string }[] }

/**
 * `details` of 409 batch_partially_committed (POST /api/templates/batch): the commit stopped after
 * `created` (vault paths, in order) were written as batch `batch_id`; `cause` is the code that
 * stopped it (`internal` when it had none). The preview is used up.
 */
export type BatchPartiallyCommittedDetails = { batch_id: string; created: string[]; cause: string }

/**
 * `details` of 413 size_limit: the batch upload limits (bytes, rows or columns, 03 2.3) or, from
 * the write guardrails, `{size, limit}` (02 3.5).
 */
export type SizeLimitDetails =
  | { limit_bytes: number; bytes: number }
  | { limit_rows: number; rows: number }
  | { limit_columns: number; columns: number }
  | { size: number; limit: number }

/** 03 2.1. line, column and record count from 1. */
export type KnapDiagnostic = {
  severity: 'error' | 'warning'
  code: string
  message: string
  line: number
  column: number
  filter: string | null
  record: number | null
}

/** POST /api/templates/validate. */
export type TemplateValidation = { valid: boolean; diagnostics: KnapDiagnostic[] }

// ---------------------------------------------------------------------------
// 3.5 Web clip (clip.py)

export type ClipTarget = 'literature' | 'inbox'
export type ClipWarning = 'no_authors' | 'no_date' | 'no_doi' | 'short_content' | 'arxiv_abstract_only'

/** 03 7.4. */
export type ClipResult = {
  source_url: string
  requested_url: string
  title: string
  authors: string[]
  published: string | null
  year: number | null
  venue: string
  site: string
  doi: string | null
  arxiv_id: string | null
  pdf_url: string | null
  description: string
  language: string
  word_count: number
  markdown: string
  math_count: number
  warnings: ClipWarning[]
}

/** 03 7.5. */
export type ClipPreview = {
  clip_id: string
  expires_at: string
  result: ClipResult
  suggested_target: ClipTarget
  citekey: string | null
  citekey_conflict: boolean
  suggested_name: string
  name_conflict: boolean
}

export type ClipOverrides = {
  title?: string
  authors?: string[]
  year?: number
  venue?: string
  doi?: string
  citekey?: string
  name?: string
}
export type ClipSaveRequest = { clip_id: string; target: ClipTarget; overrides?: ClipOverrides }

/** 03 7.1. */
export type ClipSaveResult = { path: string; name: string; sha256: string; filled_keys: string[] }

// ---------------------------------------------------------------------------
// 3.6 Approvals (approvals.py)

export type Decision = 'pending' | 'approved' | 'rejected'

export type Candidate = {
  path: string
  sha256: string
  decision: Decision
  link_method: string
  slide_number: number
  evidence_sentence: string
  target_note: string
  reason: string
  confidence: number | null
  invalidated: boolean
  slide_hash: string
  source_path: string
  source_sha256: string
  content_hash: string
  target: { name: string; path: string | null; title: string | null; type: string | null }
  slide_image_path: string | null
  import_path: string | null
}

export type CandidateDetail = Candidate & {
  /** NFC text of the slide now; null when the import note or the slide is gone. */
  slide_text: string | null
  evidence_span: [number, number] | null
  target_excerpt: string | null
  target_sha256: string | null
}

export type ApprovalCounts = { pending: number; invalidated: number; approved: number; rejected: number }

/** GET /api/approvals. */
export type ApprovalList = ListPage<Candidate> & { counts: ApprovalCounts }

/** POST /api/approvals/decide and /unlink. `sync` is null when no worker supervisor runs (nothing was queued). */
export type ApprovalSyncResult = { candidate: Candidate; sync: Job | null }

export type UnlinkRequest = { import_path: string; slide_number: number; target_note: string }

// ---------------------------------------------------------------------------
// 3.7 Measurements (measurements.py)

export type DataPath = { field: string; value: string | null; display: string | null; error: string | null }

export type PendingMeasurement = {
  path: string
  name: string
  type: string | null
  selector: string | null
  plugin: string | null
  /** Null when the note could not be inspected for a data path. */
  data_path: DataPath | null
  /** 03 3.2 scan verdict: needs_path, missing_conditions, overwrite, rollback_hold, no_plugin, plugin_untrusted, raw_*. */
  blocked: string | null
}

export type MeasurementResult = {
  path: string
  name: string
  state: string | null
  quality: string | null
  quality_reasons: string[]
  fields: { key: string; value: number | null; unit: string | null }[]
  plots: { name: string; path: string }[]
  data_path: DataPath | null
  last_run: {
    id: string
    plugin_id: string
    origin: string
    started_at: string
    /** Null when the run never got as far as the plugin. */
    duration_ms: number | null
    outcome: 'written' | 'rejected' | 'failed' | 'stale'
    /** An `error.<code>` of api/codes.ts (plugin_timeout, result_invalid, stale_input, ...). */
    error_code: string | null
    batch_id: string | null
  } | null
}

/** POST /api/measurements/run. */
export type MeasurementRunResult = { jobs: Job[]; rejected: { path: string; code: string }[] }

export type Waiver = 'overwrite' | 'missing_conditions'

// ---------------------------------------------------------------------------
// 3.8 Tables and presets (tables.py)

export type TableTypeInfo = { type: string; label: LocalizedText | null; profile_id: string | null; count: number }

export type TableFilterOp = 'eq' | 'ne' | 'lt' | 'le' | 'gt' | 'ge' | 'contains' | 'exists'
export type TableFilter = { field: string; op: TableFilterOp; value: Json }
export type TableSort = { field: string; direction: 'asc' | 'desc' }

export type TableQuery = {
  type: string | null
  filters?: TableFilter[]
  columns?: string[] | null
  sort?: TableSort[]
  /** 1–5000, default 500. */
  limit?: number
  offset?: number
}

export type TableColumn = { key: string; type: string; label: LocalizedText; unit: string | null; declared: boolean }
/** A value is the 02 2.2 property value; a property marked uncertain is the string `⟦?⟧`. */
export type TableRow = { path: string; name: string; type: string | null; values: Record<string, Json> }
export type TableResult = { columns: TableColumn[]; rows: TableRow[]; total: number; truncated: boolean }

/** 01 6 params[]. */
export type ParamDef = {
  name: string
  label: LocalizedText | null
  type: 'number' | 'integer' | 'text' | 'enum' | 'date' | 'note'
  default: Json | null
  required: boolean
  values: string[] | null
  note_types: string[] | null
  min: number | null
  max: number | null
}

export type PresetView = { type: 'table' } | { type: 'bar'; x: string; y: string } | null

export type PresetInfo = {
  id: string
  title: LocalizedText
  description: LocalizedText | null
  kind: 'table' | 'sql' | 'lineage' | 'backlinks'
  params: ParamDef[]
  view: PresetView
}

/** GET /api/tables/presets. */
export type PresetList = { profile_id: string; items: PresetInfo[] }

export type PresetColumn = { key: string; label: string; type: string; note: boolean }
/** A cell of a `note: true` column. */
export type PresetNoteCell = { name: string; path: string | null }

export type PresetResult =
  | {
      kind: 'table' | 'sql' | 'backlinks'
      columns: PresetColumn[]
      rows: Json[][]
      total: number
      truncated: boolean
      view: PresetInfo['view']
    }
  | { kind: 'lineage'; root: string; graph: LineageGraph }

// ---------------------------------------------------------------------------
// 3.9 Lineage (lineage.py)

export type LineageDirection = 'ancestors' | 'descendants' | 'both'

export type LineageFilter = {
  types?: string[]
  statuses?: string[]
  q?: string
  root?: string
  direction?: LineageDirection
  /** 1–10, default 10. */
  depth?: number
  /** Default true. */
  include_ppt?: boolean
}

export type CanvasPresetColor = '1' | '2' | '3' | '4' | '5' | '6'

export type LineageNode = {
  path: string
  name: string
  type: string
  title: string
  status: string | null
  color: CanvasPresetColor | null
  column: number
}

export type LineageEdge = { source: string; target: string; field: string }

export type LineageGraph = {
  profile_id: string
  columns: { type: string; label: LocalizedText }[]
  nodes: LineageNode[]
  edges: LineageEdge[]
  missing: { from_path: string; field: string; target_name: string }[]
  truncated: boolean
}

/** GET /api/lineage/trace. */
export type LineageTrace = LineageGraph & { root: string; ancestors: string[]; descendants: string[] }

// ---------------------------------------------------------------------------
// 3.10 Canvas (canvas.py)

/** `name` is the file's basename with `.canvas`. */
export type CanvasListItem = { path: string; name: string; mtime: string; size: number; sha256: string }

export type CanvasViolation = {
  code: string
  scope: 'document' | 'node' | 'edge'
  element_id: string | null
  key: string | null
  value: string | null
  message: string
}

export type CanvasFileInfo = {
  path: string | null
  kind: 'note' | 'image' | 'canvas' | 'other' | 'missing'
  title: string | null
  type: string | null
}

export type CanvasDoc = {
  path: string
  sha256: string
  mtime: string
  document: JsonObject
  warnings: CanvasViolation[]
  files: Record<string, CanvasFileInfo>
}

export type CanvasSaveResult = {
  path: string
  sha256: string
  /** Null only when the file could not be read back after the write. */
  mtime: string | null
  changed: boolean
  warnings: CanvasViolation[]
}

export type Box = { x: number; y: number; width?: number; height?: number }

/** POST /api/canvas. */
export type CreateCanvasRequest = { path: string; document?: JsonObject }

/** POST /api/canvas/export-lineage. */
export type ExportLineageRequest = { path?: string; filter: LineageFilter; positions?: Record<string, Box> }
export type ExportLineageResult = CanvasSaveResult & { nodes: number; edges: number }

// ---------------------------------------------------------------------------
// 3.11 Assistant (assistant.py) and the stream events of 04 3.3

/** 04 3.4. */
export type Badge =
  | { kind: 'note'; path: string; name: string; title: string; note_type: string | null }
  | { kind: 'slide'; path: string; deck: string; slide_number: number; image_path: string | null }
  | { kind: 'raw_path'; path: string; field: 'raw_path' | 'data_path'; value: string }

/** Badges of a stored turn carry `missing: true` when the note left the index (05 3.11). */
export type StoredBadge = Badge & { missing?: boolean }

export type Citation = { cited_text: string; badges: Badge[] }

/** 04 3.5 display_json. */
export type TurnDisplay = { segments: { text: string; citations: { cited_text: string; badges: StoredBadge[] }[] }[] }

export type AskRequest = { conversation_id: string | null; question: string }

export type ConversationSummary = { id: string; title: string; updated_at: string; turns: number }

export type ConversationTurn = {
  seq: number
  question: string
  display: TurnDisplay
  stop_reason: string
  created_at: string
}

export type Conversation = {
  id: string
  title: string
  model: string
  prompt_version: string
  created_at: string
  updated_at: string
  stale: boolean
  turns: ConversationTurn[]
}

export type TokenUsage = {
  input_tokens: number
  output_tokens: number
  cache_read_input_tokens: number
  cache_creation_input_tokens: number
}

/** 04 3.3: the frame's `data` flattened next to its event `type`. */
export type AssistantTextEvent = { type: 'text'; seg: number; text: string }
export type AssistantCitationEvent = { type: 'citation'; seg: number; cited_text: string; badges: Badge[] }
export type AssistantDoneEvent = {
  type: 'done'
  conversation_id: string
  turn: number
  stop_reason: 'end_turn' | 'max_tokens'
  usage: TokenUsage
}
export type AssistantErrorEvent = {
  type: 'error'
  code: string
  retryable: boolean
  discard_partial: boolean
  request_id: string | null
}
export type AssistantDisabledEvent = { type: 'disabled'; reason: 'no_api_key' }

export type AssistantEvent =
  AssistantTextEvent | AssistantCitationEvent | AssistantDoneEvent | AssistantErrorEvent | AssistantDisabledEvent

// ---------------------------------------------------------------------------
// 3.12 Profiles (profiles.py)

export type ProfileTrust = 'not_required' | 'confirmed' | 'required'
export type ProfileError = { code: string; path: string; message: string }

export type ProfileInfo = {
  id: string
  name: LocalizedText
  description: LocalizedText | null
  source: 'builtin' | 'user'
  valid: boolean
  errors: ProfileError[]
  cloned_from: string | null
  active: boolean
  editable: boolean
  trust: ProfileTrust
}

/** GET /api/profiles and POST /api/profiles/reload. */
export type ProfileList = { active: string | null; items: ProfileInfo[] }

/** GET /api/profiles/{id}. `profile` is the ProfileSnapshot JSON of 01 2. */
export type ProfileDetail = ProfileInfo & { profile: JsonObject | null }

/** PUT /api/profiles/active. */
export type SetActiveProfileResult = { active: string | null; status: Status }

export type CloneProfileRequest = { new_id: string; name?: LocalizedText }

export type ProfileFileInfo = { path: string; size: number; sha256: string; editable: boolean }
export type ProfileFile = { path: string; text: string; sha256: string; editable: boolean }

/** 01 1.2. */
export type ProfileLoadReport = {
  id: string
  source: 'builtin' | 'user'
  dir: string
  valid: boolean
  errors: ProfileError[]
}

/** PUT /api/profiles/{id}/file. */
export type ProfileFileSaveResult = { path: string; sha256: string; report: ProfileLoadReport }

export type PluginFile = { path: string; size: number; sha256: string }

export type PluginTrust = {
  profile_id: string
  trust: ProfileInfo['trust']
  confirmed_at: string | null
  files: PluginFile[]
}

// ---------------------------------------------------------------------------
// 3.13 Git (git.py)

/** `unsupported_layout` and `unsafe_config` answer with no branch, head, remotes or dirty count. */
export type GitStatus = {
  state: GitState
  branch: string | null
  head: string | null
  dirty_files: number
  remotes: string[]
  upstream: string | null
  ahead: number | null
}

/** 02 7.4. */
export type SnapshotKind = 'agent-snapshot' | 'agent' | 'human' | 'rollback' | 'other'
export type SnapshotInfo = {
  sha: string
  committed_at: string
  subject: string
  kind: SnapshotKind
  batch_id: string | null
  origin_detail: string | null
  files_changed: number
  reverts: string | null
  rolled_back: boolean
}

export type SnapshotFile = { path: string; status: 'A' | 'M' | 'D' }
export type SnapshotDiff = { path: string; patch: string; truncated: boolean }

export type RollbackSkipReason = 'already_gone' | 'already_reverted'
export type RollbackConflictReason = 'modified_after_batch' | 'missing' | 'unsupported_change'

export type RollbackResult = {
  batch_id: string
  commit: string | null
  reverted: string[]
  skipped: { path: string; reason: RollbackSkipReason }[]
  conflicts: { path: string; reason: RollbackConflictReason }[]
}

// ---------------------------------------------------------------------------
// 3.14 Audit, PPT, guardrails, notifications, settings

/** 03 6.2 / 6.3. */
export type AuditSummary = {
  pending_analysis: number
  quality_check: number
  pending_candidates: number
  lineage_warnings: number
  broken_links: number
  data_path_issues: number
  orphans: number
  profile_issues: number
}

/** `date`, `profile` and `sha256` are null when the report note lacks them or cannot be read. */
export type AuditReport = {
  path: string
  name: string
  date: string | null
  profile: string | null
  mtime: string
  sha256: string | null
}

/** 02 5. */
export type AuditResult =
  | 'allowed'
  | 'denied'
  | 'blocked'
  | 'batch_committed'
  | 'batch_commit_failed'
  | 'snapshot_failed'
  | 'rollback'
  | 'stale_lock_removed'

export type AuditRecord = {
  seq: number
  ts: string
  result: AuditResult
  origin: string | null
  origin_detail: string | null
  batch_id: string | null
  action: string | null
  op: string | null
  path: string | null
  path_class: string | null
  rule: string | null
  code: string | null
  keys: string[] | null
  before_sha256: string | null
  after_sha256: string | null
  commit: string | null
  details: JsonObject | null
}

/** GET /api/guardrails/rules. */
export type GuardrailRules = { policy: 'ok' | 'error'; load_error: string | null; rules: JsonObject }

/** GET /api/guardrails/audit-log. */
export type AuditLogPage = { items: AuditRecord[]; next_before_seq: number | null }

/** 03 8.3. */
export type NotificationState = 'open' | 'resolved' | 'dismissed'
export type NotificationSeverity = 'info' | 'warning' | 'error'

export type Notification = {
  id: string
  type: string
  severity: NotificationSeverity
  state: NotificationState
  path: string | null
  params: Record<string, Json>
  actions: ('confirm' | 'dismiss')[]
  count: number
  created_at: string
  updated_at: string
}

/** 03 8.1. */
export type ConfirmResult = { executed: boolean; job_id: string | null; reason: string | null }

/** POST /api/notifications/{id}/confirm. */
export type NotificationConfirmResult = { notification: Notification; result: ConfirmResult }

export type Settings = {
  claude: ClaudeStatus
  mcp: {
    http_path: '/mcp'
    snippets: {
      id: 'claude_code_http' | 'claude_code_stdio' | 'claude_desktop_json'
      language: 'console' | 'json'
      text: string
    }[]
  }
  env: { tz: string; watch_mode: string; allowed_hosts: string[] }
  paths: Record<'vault' | 'raw' | 'ppt_watch' | 'user_profiles', string | null>
}

// ---------------------------------------------------------------------------
// 4 WebSocket /ws/events

export type VaultChange = {
  path: string
  change: 'created' | 'modified' | 'removed'
  origin: WriteOrigin | null
  batch_id: string | null
  sha256: string | null
}

type ServerFrame<Type extends string, Data> = { type: Type; ts: string; data: Data }

export type HelloEvent = ServerFrame<'hello', { status: Status; server_version: string }>
export type VaultChangedEvent = ServerFrame<'vault.changed', { changes: VaultChange[]; overflow: boolean }>
export type StatusChangedEvent = ServerFrame<'status.changed', { status: Status }>
export type JobUpdatedEvent = ServerFrame<'job.updated', { job: Job }>
export type NotificationCreatedEvent = ServerFrame<'notification.created', Notification>
export type NotificationUpdatedEvent = ServerFrame<'notification.updated', Notification>
export type NotificationClosedEvent = ServerFrame<
  'notification.closed',
  { id: string; state: Exclude<NotificationState, 'open'> }
>
export type ProfilesChangedEvent = ServerFrame<'profiles.changed', { active: string | null }>

export type ServerEvent =
  | HelloEvent
  | VaultChangedEvent
  | StatusChangedEvent
  | JobUpdatedEvent
  | NotificationCreatedEvent
  | NotificationUpdatedEvent
  | NotificationClosedEvent
  | ProfilesChangedEvent

export type ServerEventType = ServerEvent['type']

// ---------------------------------------------------------------------------
// Request parameters (query strings of 05 3) and small list wrappers

/** 05 1.4: a list returned in one piece. */
export type ItemList<T> = { items: T[]; truncated?: boolean }

export type PageParams = { limit?: number; offset?: number }
export type JobListParams = { state?: JobState; kind?: JobKind }
export type NotificationListParams = { state?: NotificationState | 'all'; limit?: number; before?: string }
export type NoteTreeKind = 'md' | 'canvas' | 'attachment'
export type SearchParams = {
  /** 1–200 characters. */
  q: string
  mode?: 'all' | 'any'
  types?: string[]
  folder?: string
  limit?: number
  offset?: number
}
export type NameParams = { q: string; types?: string[]; kind?: 'note' | 'file' | 'any'; limit?: number }
export type ApprovalListParams = PageParams & {
  decision?: Decision | 'all'
  invalidated?: boolean
  link_method?: string
  source_path?: string
  q?: string
}
export type LineageTraceParams = { path: string; direction?: LineageDirection; depth?: number }
export type SnapshotListParams = { limit?: number; kind?: SnapshotKind }
export type AuditLogParams = { limit?: number; before_seq?: number; result?: AuditResult; origin?: WriteOrigin }
