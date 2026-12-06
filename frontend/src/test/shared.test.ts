// @vitest-environment node
import { sep } from 'node:path'
import { loadShared, loadSharedJson, SHARED_DATA_DIR, sharedPath } from '@/test/shared'

describe('loadShared', () => {
  it('test_shared_path_resolves_under_backend_tests_data', () => {
    expect(SHARED_DATA_DIR.endsWith(['backend', 'tests', 'data', ''].join(sep))).toBe(true)
    expect(SHARED_DATA_DIR).not.toContain(`${sep}frontend${sep}`)
    expect(sharedPath('ofm/ofm_vectors.json')).toBe(`${SHARED_DATA_DIR}ofm${sep}ofm_vectors.json`)
  })

  it('test_shared_path_outside_data_dir_rejected', () => {
    expect(() => sharedPath('../secrets.json')).toThrow(/outside/)
    expect(() => sharedPath('/etc/passwd')).toThrow(/relative/)
    expect(() => sharedPath('')).toThrow(/relative/)
  })

  it('test_load_shared_missing_file_gives_clear_error', () => {
    expect(() => loadShared('missing/does-not-exist.json')).toThrow(
      /shared test data 'missing\/does-not-exist\.json' not found/,
    )
    expect(() => loadSharedJson('missing/does-not-exist.json')).toThrow(/backend\/tests\/data/)
  })
})
