import { screen } from '@testing-library/react'
import { VaultUnavailable, vaultUnavailableReasonText } from '@/components/shell/AppShell'
import { renderWithProviders } from '@/components/shell/testing'
import { translate } from '@/i18n'
import { initUi } from '@/lib/store'
import { hang, mockApi } from '@/test/api'

beforeEach(() => {
  initUi({ language: 'ko' })
  mockApi({ 'GET /api/settings': hang() })
})

describe('VaultUnavailable', () => {
  it('test_seed_source_missing_has_its_own_message', () => {
    expect(vaultUnavailableReasonText('ko', 'seed_source_missing')).toContain('SEED_SAMPLE_VAULT=false')
    expect(vaultUnavailableReasonText('en', 'seed_source_missing')).toContain('sample_vault/')
  })

  it('test_removed_seed_profile_mismatch_has_no_message', () => {
    expect(vaultUnavailableReasonText('ko', 'seed_profile_mismatch')).toBeNull()
  })

  it('test_other_reasons_have_no_message', () => {
    expect(vaultUnavailableReasonText('ko', 'missing')).toBeNull()
    expect(vaultUnavailableReasonText('ko', 'toString')).toBeNull()
    expect(vaultUnavailableReasonText('ko', null)).toBeNull()
  })

  it('test_seed_source_missing_replaces_the_generic_description', () => {
    renderWithProviders(<VaultUnavailable reason="seed_source_missing" />)

    expect(screen.getByText(translate('ko', 'vaultUnavailable.reason.seedSourceMissing'))).toBeInTheDocument()
    expect(screen.queryByText(translate('ko', 'vaultUnavailable.description'))).toBeNull()
  })

  it('test_unknown_reason_keeps_the_generic_description', () => {
    renderWithProviders(<VaultUnavailable reason="not_writable" />)

    expect(screen.getByText(translate('ko', 'vaultUnavailable.description'))).toBeInTheDocument()
  })
})
