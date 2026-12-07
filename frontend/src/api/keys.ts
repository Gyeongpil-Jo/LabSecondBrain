// Query key factories (06 2.3). Every key is [area, resource, args]; args is a
// plain object without undefined values, so equal requests give equal keys and
// a prefix [area] or [area, resource] matches a whole group.

import type { QueryKey } from '@tanstack/react-query'
import type {
  ApprovalListParams,
  AuditLogParams,
  FormRef,
  JobListParams,
  LineageFilter,
  LineageTraceParams,
  LinkOptionsRequest,
  NameParams,
  NotificationListParams,
  PageParams,
  RenderRequest,
  SearchParams,
  SnapshotListParams,
  TableQuery,
} from '@/api/types'

/** Areas whose data comes from the vault and changes with vault.changed (06 2.3). */
export const VAULT_AREAS = [
  'notes',
  'search',
  'links',
  'approvals',
  'measurements',
  'tables',
  'lineage',
  'canvas',
  'audit',
  'git',
] as const
export const APP_AREAS = [
  'status',
  'capabilities',
  'settings',
  'profiles',
  'templates',
  'assistant',
  'guardrails',
  'notifications',
  'jobs',
] as const

export type VaultArea = (typeof VAULT_AREAS)[number]
export type AppArea = (typeof APP_AREAS)[number]
export type Area = VaultArea | AppArea

export type KeyArgs = Readonly<Record<string, unknown>>
export type ApiKey<A extends Area = Area, R extends string = string, X extends KeyArgs = KeyArgs> = readonly [A, R, X]

function compact<X extends KeyArgs>(args: X): X {
  const out: Record<string, unknown> = {}
  for (const [name, value] of Object.entries(args)) if (value !== undefined) out[name] = value
  return out as X
}

function key<A extends Area, R extends string, X extends KeyArgs>(area: A, resource: R, args: X): ApiKey<A, R, X> {
  return [area, resource, compact(args)] as const
}

const NONE = Object.freeze({})

/** The default notification list of 06 2.4: open notifications. */
export const OPEN_NOTIFICATIONS: NotificationListParams = Object.freeze({ state: 'open' })

export const keys = {
  // App areas
  status: () => key('status', 'current', NONE),
  vaultAdoption: () => key('status', 'adoption', NONE),
  capabilities: () => key('capabilities', 'current', NONE),
  settings: () => key('settings', 'current', NONE),
  jobs: (params: JobListParams = {}) => key('jobs', 'list', params),
  job: (id: string) => key('jobs', 'detail', { id }),
  notifications: (params: NotificationListParams = OPEN_NOTIFICATIONS) => key('notifications', 'list', params),
  profiles: () => key('profiles', 'list', NONE),
  profile: (id: string) => key('profiles', 'detail', { id }),
  profileFiles: (id: string) => key('profiles', 'files', { id }),
  profileFile: (id: string, path: string) => key('profiles', 'file', { id, path }),
  pluginTrust: (id: string) => key('profiles', 'plugins', { id }),
  templates: () => key('templates', 'info', NONE),
  templateForm: (form: FormRef) => key('templates', 'form', { kind: form.kind, id: form.id }),
  linkOptions: (request: LinkOptionsRequest) => key('templates', 'link-options', { request }),
  renderPreview: (request: RenderRequest) => key('templates', 'preview', { request }),
  conversations: (params: PageParams = {}) => key('assistant', 'conversations', params),
  conversation: (id: string) => key('assistant', 'conversation', { id }),
  assistantStatus: () => key('assistant', 'status', NONE),
  guardrailRules: () => key('guardrails', 'rules', NONE),
  guardrailAuditLog: (params: AuditLogParams = {}) => key('guardrails', 'audit-log', params),

  // Vault areas
  noteTree: (kinds?: string[]) => key('notes', 'tree', { kinds }),
  noteFile: (path: string) => key('notes', 'file', { path }),
  noteNames: (params: NameParams) => key('notes', 'names', params),
  noteResolve: (target: string, from?: string) => key('notes', 'resolve', { target, from }),
  pending: (id: string) => key('notes', 'pending', { id }),
  search: (params: SearchParams) => key('search', 'results', params),
  links: (path: string) => key('links', 'links', { path }),
  relatedSlides: (path: string) => key('links', 'related-slides', { path }),
  lineageSummary: (path: string) => key('lineage', 'summary', { path }),
  lineageGraph: (filter: LineageFilter = {}) => key('lineage', 'graph', filter),
  lineageTrace: (params: LineageTraceParams) => key('lineage', 'trace', params),
  approvals: (params: ApprovalListParams = {}) => key('approvals', 'list', params),
  approvalDetail: (path: string) => key('approvals', 'detail', { path }),
  measurementsPending: (params: PageParams = {}) => key('measurements', 'pending', params),
  measurementResult: (path: string) => key('measurements', 'result', { path }),
  tableTypes: () => key('tables', 'types', NONE),
  tableQuery: (query: TableQuery) => key('tables', 'query', { query }),
  presets: () => key('tables', 'presets', NONE),
  presetRun: (id: string, params: Record<string, unknown> = {}) => key('tables', 'preset-run', { id, params }),
  canvasList: () => key('canvas', 'list', NONE),
  canvasFile: (path: string) => key('canvas', 'file', { path }),
  auditSummary: () => key('audit', 'summary', NONE),
  auditReports: (limit?: number) => key('audit', 'reports', { limit }),
  gitStatus: () => key('git', 'status', NONE),
  snapshots: (params: SnapshotListParams = {}) => key('git', 'snapshots', params),
  snapshotFiles: (sha: string) => key('git', 'snapshot-files', { sha }),
  snapshotDiff: (sha: string, path: string) => key('git', 'snapshot-diff', { sha, path }),
  rollbackPreview: (batchId: string) => key('git', 'rollback-preview', { batchId }),
} as const

// ---------------------------------------------------------------------------
// Prefix helpers

/** [area]: matches every query of the area. */
export function areaKey(area: Area): readonly [Area] {
  return [area]
}

/** The [area] prefixes of every vault area (06 2.3). */
export function vaultAreaPrefixes(): (readonly [VaultArea])[] {
  return VAULT_AREAS.map((area) => [area] as const)
}

/**
 * Resources whose result is a list over many notes, invalidated together 500 ms
 * after vault.changed: tree, search, name suggestions, approvals, measurements,
 * tables, lineage, canvas list, audit summary and git (06 2.3). 'all' means
 * every resource of the area, null none of them.
 */
const VAULT_LIST_RESOURCES: Readonly<Record<VaultArea, ReadonlySet<string> | 'all' | null>> = {
  notes: new Set(['tree', 'names', 'resolve']),
  search: 'all',
  links: null,
  approvals: 'all',
  measurements: 'all',
  tables: 'all',
  lineage: 'all',
  canvas: new Set(['list']),
  audit: 'all',
  git: 'all',
}

const VAULT_AREA_SET: ReadonlySet<string> = new Set(VAULT_AREAS)

export function keyArea(queryKey: QueryKey): string | undefined {
  const area = queryKey[0]
  return typeof area === 'string' ? area : undefined
}

export function keyResource(queryKey: QueryKey): string | undefined {
  const resource = queryKey[1]
  return typeof resource === 'string' ? resource : undefined
}

/** The `path` argument of a key, when it has one. */
export function keyPath(queryKey: QueryKey): string | undefined {
  const args = queryKey[2]
  if (typeof args !== 'object' || args === null) return undefined
  const path = (args as Record<string, unknown>).path
  return typeof path === 'string' ? path : undefined
}

export function isVaultKey(queryKey: QueryKey): boolean {
  const area = keyArea(queryKey)
  return area !== undefined && VAULT_AREA_SET.has(area)
}

export function isVaultListKey(queryKey: QueryKey): boolean {
  const area = keyArea(queryKey)
  if (area === undefined || !VAULT_AREA_SET.has(area)) return false
  const rule = VAULT_LIST_RESOURCES[area as VaultArea]
  if (rule === 'all') return true
  if (rule === null) return false
  const resource = keyResource(queryKey)
  return resource !== undefined && rule.has(resource)
}

/** Keys that hold one file at `path`: notes.file, every links resource of it, canvas.file (06 2.3). */
export function isPathKey(queryKey: QueryKey, path: string): boolean {
  if (keyPath(queryKey) !== path) return false
  const area = keyArea(queryKey)
  const resource = keyResource(queryKey)
  return (area === 'notes' && resource === 'file') || area === 'links' || (area === 'canvas' && resource === 'file')
}
