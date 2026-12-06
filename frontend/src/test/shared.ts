// Shared format vectors (06 10.3, 07 5.3). pytest and vitest read the same files
// under backend/tests/data/; the frontend keeps no copy.

import { existsSync, readFileSync } from 'node:fs'
import { dirname, isAbsolute, relative, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * frontend/src/test/ -> <repo>/backend/tests/data/. Resolved with node:path, not the
 * global URL: under jsdom that is jsdom's URL, which resolves against http://localhost.
 */
export const SHARED_DATA_DIR = resolve(dirname(fileURLToPath(import.meta.url)), '../../../backend/tests/data') + sep

/** Absolute path of a shared data file. `rel` is relative to backend/tests/data and may not leave it. */
export function sharedPath(rel: string): string {
  if (rel === '' || isAbsolute(rel)) {
    throw new Error(`loadShared: expected a path relative to ${SHARED_DATA_DIR}, got '${rel}'`)
  }
  const full = resolve(SHARED_DATA_DIR, rel)
  const inside = relative(SHARED_DATA_DIR, full)
  if (inside === '' || inside.startsWith('..') || isAbsolute(inside)) {
    throw new Error(`loadShared: '${rel}' points outside ${SHARED_DATA_DIR}`)
  }
  return full
}

/** Reads a shared data file as UTF-8 text. */
export function loadShared(rel: string): string {
  const full = sharedPath(rel)
  if (!existsSync(full)) {
    throw new Error(
      `loadShared: shared test data '${rel}' not found at ${full}. ` +
        'The files live in backend/tests/data/ (07 5.3); merge the backend data before running this test.',
    )
  }
  return readFileSync(full, 'utf8')
}

/** Reads and parses a shared JSON file. */
export function loadSharedJson<T>(rel: string): T {
  return JSON.parse(loadShared(rel)) as T
}
