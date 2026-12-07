import {
  APP_AREAS,
  isPathKey,
  isVaultKey,
  isVaultListKey,
  keyPath,
  keys,
  VAULT_AREAS,
  vaultAreaPrefixes,
} from '@/api/keys'

describe('keys', () => {
  it('test_keys_have_area_resource_args_shape', () => {
    const samples = [
      keys.status(),
      keys.capabilities(),
      keys.settings(),
      keys.vaultAdoption(),
      keys.notifications(),
      keys.jobs(),
      keys.noteFile('a.md'),
      keys.search({ q: 'x' }),
      keys.tableQuery({ type: 'sample' }),
    ]
    const areas = new Set<string>([...VAULT_AREAS, ...APP_AREAS])
    for (const sample of samples) {
      expect(sample).toHaveLength(3)
      expect(areas.has(sample[0])).toBe(true)
      expect(typeof sample[1]).toBe('string')
      expect(typeof sample[2]).toBe('object')
    }
  })

  it('test_keys_drop_undefined_arguments_so_equal_requests_share_a_key', () => {
    expect(keys.search({ q: 'x', mode: undefined })).toEqual(keys.search({ q: 'x' }))
    expect(keys.noteResolve('a')).toEqual(['notes', 'resolve', { target: 'a' }])
  })

  it('test_keys_default_notifications_list_is_open_state', () => {
    expect(keys.notifications()).toEqual(['notifications', 'list', { state: 'open' }])
  })
})

describe('prefix helpers', () => {
  it('test_vault_area_prefixes_list_the_ten_vault_areas', () => {
    expect(vaultAreaPrefixes()).toEqual(VAULT_AREAS.map((area) => [area]))
    expect(VAULT_AREAS).toHaveLength(10)
  })

  it('test_vault_list_keys_cover_lists_but_not_single_files', () => {
    expect(isVaultListKey(keys.noteTree())).toBe(true)
    expect(isVaultListKey(keys.noteNames({ q: 'a' }))).toBe(true)
    expect(isVaultListKey(keys.search({ q: 'a' }))).toBe(true)
    expect(isVaultListKey(keys.approvals())).toBe(true)
    expect(isVaultListKey(keys.canvasList())).toBe(true)
    expect(isVaultListKey(keys.auditSummary())).toBe(true)
    expect(isVaultListKey(keys.snapshots())).toBe(true)
    expect(isVaultListKey(keys.noteFile('a.md'))).toBe(false)
    expect(isVaultListKey(keys.canvasFile('b.canvas'))).toBe(false)
    expect(isVaultListKey(keys.links('a.md'))).toBe(false)
    expect(isVaultListKey(keys.status())).toBe(false)
  })

  it('test_path_keys_match_note_file_links_and_canvas_file_of_that_path_only', () => {
    expect(isPathKey(keys.noteFile('a.md'), 'a.md')).toBe(true)
    expect(isPathKey(keys.links('a.md'), 'a.md')).toBe(true)
    expect(isPathKey(keys.relatedSlides('a.md'), 'a.md')).toBe(true)
    expect(isPathKey(keys.canvasFile('a.md'), 'a.md')).toBe(true)
    expect(isPathKey(keys.noteFile('b.md'), 'a.md')).toBe(false)
    expect(isPathKey(keys.lineageSummary('a.md'), 'a.md')).toBe(false)
    expect(keyPath(keys.approvalDetail('c.md'))).toBe('c.md')
  })

  it('test_is_vault_key_separates_vault_and_app_areas', () => {
    expect(isVaultKey(keys.gitStatus())).toBe(true)
    expect(isVaultKey(keys.profiles())).toBe(false)
    expect(isVaultKey(['unknown'])).toBe(false)
  })
})
