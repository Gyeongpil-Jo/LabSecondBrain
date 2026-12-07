// Line diff without dependencies (06 5.4 item 4). The edit script is Myers'
// shortest one, so the kept lines are a longest common subsequence of the two
// texts. Common prefix and suffix are trimmed first; the trace keeps only the
// diagonals each round can reach, so memory grows with the number of edits.

export type DiffOp = 'equal' | 'add' | 'remove'

/** A run of lines with one op. Line numbers count from 1; `oldStart`/`newStart` is where the run sits on each side. */
export type DiffHunk = { op: DiffOp; lines: string[]; oldStart: number; newStart: number }

/** Over this many lines on either side DiffView shows the texts side by side instead (06 5.4, 검토 필요). */
export const DIFF_MAX_LINES = 5_000

/** Beyond this many edits the middle part is reported as removed then added. */
const MAX_EDIT_DISTANCE = 2_000

export function splitLines(text: string): string[] {
  if (text === '') return []
  const lines = text.split(/\r?\n/)
  if (lines[lines.length - 1] === '') lines.pop()
  return lines
}

export function exceedsDiffLimit(a: string, b: string): boolean {
  return splitLines(a).length > DIFF_MAX_LINES || splitLines(b).length > DIFF_MAX_LINES
}

type Step = 'equal' | 'add' | 'remove'

/** Snapshot of the furthest-reaching x per diagonal k in [-(d+1), d+1] at the start of round d. */
type Frontier = { values: Int32Array; offset: number }

function at(frontier: Frontier, k: number): number {
  return frontier.values[k + frontier.offset] ?? 0
}

/** Myers' greedy algorithm with backtracking; null when the edit distance exceeds the cap. */
function myers(a: readonly string[], b: readonly string[]): Step[] | null {
  const n = a.length
  const m = b.length
  const max = Math.min(n + m, MAX_EDIT_DISTANCE)
  const offset = max + 1
  const v = new Int32Array(2 * max + 3)
  const trace: Frontier[] = []
  let found = -1

  for (let d = 0; d <= max && found < 0; d += 1) {
    trace.push({ values: v.slice(offset - d - 1, offset + d + 2), offset: d + 1 })
    for (let k = -d; k <= d; k += 2) {
      const down = k === -d || (k !== d && (v[offset + k - 1] ?? 0) < (v[offset + k + 1] ?? 0))
      let x = down ? (v[offset + k + 1] ?? 0) : (v[offset + k - 1] ?? 0) + 1
      let y = x - k
      while (x < n && y < m && a[x] === b[y]) {
        x += 1
        y += 1
      }
      v[offset + k] = x
      if (x >= n && y >= m) {
        found = d
        break
      }
    }
  }
  if (found < 0) return null

  const steps: Step[] = []
  let x = n
  let y = m
  for (let d = found; d >= 0; d -= 1) {
    const frontier = trace[d] as Frontier
    const k = x - y
    const down = k === -d || (k !== d && at(frontier, k - 1) < at(frontier, k + 1))
    const prevK = down ? k + 1 : k - 1
    const prevX = at(frontier, prevK)
    const prevY = prevX - prevK
    while (x > prevX && y > prevY) {
      steps.push('equal')
      x -= 1
      y -= 1
    }
    if (d > 0) {
      if (x === prevX) {
        steps.push('add')
        y -= 1
      } else {
        steps.push('remove')
        x -= 1
      }
    }
  }
  return steps.reverse()
}

function middleSteps(a: readonly string[], b: readonly string[]): Step[] {
  if (a.length === 0) return b.map(() => 'add')
  if (b.length === 0) return a.map(() => 'remove')
  return myers(a, b) ?? [...a.map((): Step => 'remove'), ...b.map((): Step => 'add')]
}

/** Line diff of two texts as runs of equal, removed and added lines, in reading order. */
export function diffLines(before: string, after: string): DiffHunk[] {
  const a = splitLines(before)
  const b = splitLines(after)
  let prefix = 0
  while (prefix < a.length && prefix < b.length && a[prefix] === b[prefix]) prefix += 1
  let suffix = 0
  while (
    suffix < a.length - prefix &&
    suffix < b.length - prefix &&
    a[a.length - 1 - suffix] === b[b.length - 1 - suffix]
  ) {
    suffix += 1
  }
  const steps: Step[] = [
    ...Array.from({ length: prefix }, (): Step => 'equal'),
    ...middleSteps(a.slice(prefix, a.length - suffix), b.slice(prefix, b.length - suffix)),
    ...Array.from({ length: suffix }, (): Step => 'equal'),
  ]

  const hunks: DiffHunk[] = []
  let oldIndex = 0
  let newIndex = 0
  for (const step of steps) {
    const last = hunks[hunks.length - 1]
    const line = step === 'add' ? (b[newIndex] ?? '') : (a[oldIndex] ?? '')
    if (last !== undefined && last.op === step) last.lines.push(line)
    else hunks.push({ op: step, lines: [line], oldStart: oldIndex + 1, newStart: newIndex + 1 })
    if (step !== 'add') oldIndex += 1
    if (step !== 'remove') newIndex += 1
  }
  return hunks
}
