// @vitest-environment node
// Static check of the request paths written in src/api/*.ts against the backend
// route list (backend/tests/data/api/routes.json), for calls no test exercises.
// mockApi checks the requests the tests make at run time (test/routes.ts).
//
// The paths are read from the TypeScript syntax tree, not with regular
// expressions: a path is a string or template literal, a local constant
// (`ASK_PATH`) or a local arrow helper (`base(id)` in profiles.ts). Each `${...}`
// that is not one of those is a path parameter; the query string is dropped.
// The method comes from the call: apiGet is GET, apiSend's first argument,
// fetch's `method` property (default GET). A /api literal outside such a call
// is a URL the browser loads (attachments.ts: <img src>), so GET. A call whose
// path cannot be read this way fails the test instead of being skipped.

import { readdirSync, readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import ts from 'typescript'
import { findBackendRoute, isApiPath, unknownRouteMessage, type PathSegment } from '@/test/routes'

const API_DIR = dirname(fileURLToPath(import.meta.url))
/** The transport: its fetch takes the URL its callers built. */
const TRANSPORT_FILE = 'client.ts'
const PARAM = '\u0000'
const PARAM_TEXT = ':param'
const MAX_DEPTH = 8

type SourceCall = { where: string; method: string; path: string; segments: PathSegment[] }
type Extracted = { calls: SourceCall[]; unreadable: string[] }

function apiSourceFiles(): string[] {
  return readdirSync(API_DIR)
    .filter((name) => name.endsWith('.ts') && !name.endsWith('.test.ts'))
    .sort()
}

function toSegments(path: string): PathSegment[] {
  return path
    .split('/')
    .slice(1)
    .map((text) => ({ param: text.includes(PARAM), text }))
}

function stringText(node: ts.Node): string | null {
  return ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node) ? node.text : null
}

function extractCalls(fileName: string, source: string): Extracted {
  const file = ts.createSourceFile(fileName, source, ts.ScriptTarget.Latest, true)
  const definitions = new Map<string, ts.Expression>()
  const consumed = new Set<ts.Node>()
  const calls: SourceCall[] = []
  const unreadable: string[] = []
  const where = (node: ts.Node): string => `${fileName}:${file.getLineAndCharacterOfPosition(node.getStart()).line + 1}`

  const collect = (node: ts.Node): void => {
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer !== undefined) {
      const init = node.initializer
      if (ts.isArrowFunction(init)) {
        if (!ts.isBlock(init.body)) definitions.set(node.name.text, init.body)
      } else {
        definitions.set(node.name.text, init)
      }
    }
    ts.forEachChild(node, collect)
  }
  collect(file)

  /** The path an expression stands for, with PARAM for each parameter, or null. */
  const evaluate = (node: ts.Expression, depth = 0): string | null => {
    if (depth > MAX_DEPTH) return null
    const literal = stringText(node)
    if (literal !== null) {
      consumed.add(node)
      return literal
    }
    if (ts.isParenthesizedExpression(node)) return evaluate(node.expression, depth + 1)
    const local = localReference(node)
    if (local !== null) return evaluate(local, depth + 1)
    if (ts.isTemplateExpression(node)) {
      consumed.add(node)
      let text = node.head.text
      for (const span of node.templateSpans) {
        const known = localReference(span.expression)
        const part = known === null ? null : evaluate(known, depth + 1)
        if (part === null && text === '') return null
        text += (part ?? PARAM) + span.literal.text
      }
      return text
    }
    return null
  }

  /** The definition behind `NAME` or `NAME(...)` when NAME is declared in this file. */
  const localReference = (node: ts.Expression): ts.Expression | null => {
    if (ts.isIdentifier(node)) return definitions.get(node.text) ?? null
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression)) {
      return definitions.get(node.expression.text) ?? null
    }
    return null
  }

  const record = (node: ts.Node, method: string, pathNode: ts.Expression | undefined, required: boolean): void => {
    const raw = pathNode === undefined ? null : evaluate(pathNode)
    if (raw === null) {
      if (required) unreadable.push(`${where(node)} ${node.getText().slice(0, 80)}`)
      return
    }
    const path = raw.split('?')[0] ?? raw
    if (!isApiPath(path)) return
    calls.push({ where: where(node), method, path: path.replaceAll(PARAM, PARAM_TEXT), segments: toSegments(path) })
  }

  const fetchMethod = (init: ts.Expression | undefined): string | null => {
    if (init === undefined) return 'GET'
    if (!ts.isObjectLiteralExpression(init)) return null
    for (const property of init.properties) {
      if (ts.isPropertyAssignment(property) && property.name.getText() === 'method') {
        return stringText(property.initializer)
      }
    }
    return 'GET'
  }

  const visitCalls = (node: ts.Node): void => {
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression)) {
      const [first, second] = node.arguments
      const callee = node.expression.text
      if (callee === 'apiGet') {
        record(node, 'GET', first, true)
      } else if (callee === 'apiSend') {
        const method = first === undefined ? null : stringText(first)
        if (method === null) unreadable.push(`${where(node)} apiSend method is not a string literal`)
        else record(node, method, second, true)
      } else if (callee === 'fetch' && fileName !== TRANSPORT_FILE) {
        const method = fetchMethod(second)
        if (method === null) unreadable.push(`${where(node)} fetch method is not a string literal`)
        else record(node, method, first, true)
      }
    }
    ts.forEachChild(node, visitCalls)
  }
  visitCalls(file)

  // /api literals no call consumed (directly or through a local definition): browser URLs, so GET.
  const visitFree = (node: ts.Node): void => {
    if (consumed.has(node)) return
    if (stringText(node) !== null || ts.isTemplateExpression(node)) {
      record(node, 'GET', node as ts.Expression, false)
      return
    }
    ts.forEachChild(node, visitFree)
  }
  visitFree(file)

  return { calls, unreadable }
}

function scanApiSources(): Extracted {
  const calls: SourceCall[] = []
  const unreadable: string[] = []
  for (const name of apiSourceFiles()) {
    const found = extractCalls(name, readFileSync(join(API_DIR, name), 'utf8'))
    calls.push(...found.calls)
    unreadable.push(...found.unreadable)
  }
  return { calls, unreadable }
}

function unknownCalls(calls: SourceCall[]): string[] {
  return calls
    .filter((call) => findBackendRoute(call.method, call.segments) === undefined)
    .map((call) => `${call.where}: ${unknownRouteMessage('source call', call.method, call.path)}`)
}

describe('src/api request paths', () => {
  const scanned = scanApiSources()

  it('test_api_source_paths_are_all_readable', () => {
    expect(scanned.unreadable).toEqual([])
  })

  it('test_api_source_paths_match_backend_routes', () => {
    expect(unknownCalls(scanned.calls)).toEqual([])
  })

  it('test_api_source_scan_finds_every_call_style', () => {
    const found = new Set(scanned.calls.map((call) => `${call.method} ${call.path}`))
    expect(found).toContain('GET /api/status')
    expect(found).toContain('POST /api/notifications/:param/confirm')
    expect(found).toContain('PUT /api/profiles/:param/file')
    expect(found).toContain('POST /api/assistant/ask')
    expect(found).toContain('GET /api/attachments/slides/:param/:param')
    expect(found).toContain('GET /api/attachments/by-name')
  })

  it('test_api_source_call_to_path_not_in_route_list_is_reported', () => {
    const source = [
      'const base = (id: string): string => `/api/profiles/${segment(id)}`',
      "apiSend('POST', `${base(id)}/publish`)",
      "apiGet('/api/nope', { a: 1 })",
      "apiSend('DELETE', '/api/status')",
      'const url = `/api/missing/${n}?x=1`',
      "fetch('/api/status', { method: 'PATCH' })",
      "apiGet('/api/status')",
    ].join('\n')
    const { calls, unreadable } = extractCalls('fake.ts', source)
    expect(unreadable).toEqual([])
    expect(unknownCalls(calls).map((line) => line.split(' matches')[0])).toEqual([
      'fake.ts:2: source call POST /api/profiles/:param/publish',
      'fake.ts:3: source call GET /api/nope',
      'fake.ts:4: source call DELETE /api/status',
      'fake.ts:6: source call PATCH /api/status',
      'fake.ts:5: source call GET /api/missing/:param',
    ])
  })

  it('test_api_source_call_with_unreadable_path_is_reported', () => {
    const source = [
      'apiGet(pathFromElsewhere)',
      "apiSend(method, '/api/status')",
      "fetch(url, { method: 'POST' })",
    ].join('\n')
    const { unreadable } = extractCalls('fake.ts', source)
    expect(unreadable).toHaveLength(3)
    expect(unreadable[0]).toMatch(/^fake\.ts:1 apiGet\(pathFromElsewhere\)/)
  })
})
