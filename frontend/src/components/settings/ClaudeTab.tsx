import { useQuery } from '@tanstack/react-query'
import { keys } from '@/api/keys'
import { getSettings } from '@/api/system'
import type { Settings } from '@/api/types'
import { ErrorPanel } from '@/components/common/ErrorPanel'
import { toneClass } from '@/components/common/styles'
import { CopyButton } from '@/components/settings/CopyButton'
import { codeMessage, hasCodeMessage, useLanguage, useT, type Language, type PlainMessageKey } from '@/i18n'

type SnippetId = Settings['mcp']['snippets'][number]['id']

const SNIPPET_KEYS: Readonly<Record<SnippetId, PlainMessageKey>> = {
  claude_code_http: 'settings.snippetClaudeCodeHttp',
  claude_code_stdio: 'settings.snippetClaudeCodeStdio',
  claude_desktop_json: 'settings.snippetClaudeDesktop',
}

/** 05 3.14: the snippets carry `{origin}`; the screen puts in window.location.origin. */
export function fillOrigin(text: string, origin: string = window.location.origin): string {
  return text.replaceAll('{origin}', origin)
}

/** `last_error` is a claude.<code> when the code is known, otherwise shown as it came. */
export function claudeErrorText(language: Language, code: string): string {
  return hasCodeMessage('claude', code) ? codeMessage(language, 'claude', code) : code
}

/** 06 6.8 Claude and MCP tab: state only. There is no screen for entering the API key (04 6). */
export function ClaudeTab() {
  const t = useT()
  const language = useLanguage()
  const settings = useQuery({ queryKey: keys.settings(), queryFn: ({ signal }) => getSettings(signal) })
  if (settings.isPending) return <p className="text-sm text-muted">{t('common.loading')}</p>
  if (settings.isError) return <ErrorPanel error={settings.error} onRetry={() => void settings.refetch()} />
  const { claude, mcp } = settings.data
  return (
    <div className="flex flex-col gap-6 text-sm">
      <section className="flex flex-col gap-2">
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
          <dt className="text-muted">{t('settings.claudeModel')}</dt>
          <dd className="font-mono text-xs">{claude.model}</dd>
          <dt className="text-muted">{t('settings.claudeState')}</dt>
          <dd className={claude.enabled ? 'text-success' : 'text-critical'}>
            {claude.enabled ? t('settings.claudeEnabled') : t('settings.claudeDisabled')}
          </dd>
          {claude.last_error !== null && (
            <>
              <dt className="text-muted">{t('settings.claudeLastError')}</dt>
              <dd>{claudeErrorText(language, claude.last_error)}</dd>
            </>
          )}
        </dl>
        {!claude.enabled && claude.reason === 'no_api_key' && (
          <p className={`rounded-md border px-3 py-2 ${toneClass.warning}`} role="status">
            {t('gate.claudeNoApiKey')}
          </p>
        )}
        <p className="text-xs text-muted">{t('settings.claudeKeyHint')}</p>
      </section>
      <section aria-labelledby="settings-mcp" className="flex flex-col gap-3">
        <h3 id="settings-mcp" className="text-base font-semibold">
          {t('settings.mcpSnippets')}
        </h3>
        <p className="text-xs text-muted">{t('settings.mcpPath', { path: mcp.http_path })}</p>
        {mcp.snippets.map((snippet) => {
          const text = fillOrigin(snippet.text)
          const label = t(SNIPPET_KEYS[snippet.id])
          return (
            <div key={snippet.id} className="flex flex-col gap-1" data-snippet={snippet.id}>
              <div className="flex items-center gap-2">
                <span className="mr-auto font-medium">{label}</span>
                <CopyButton text={text} label={`${t('settings.copy')}: ${label}`} />
              </div>
              <pre className="overflow-auto rounded-md border border-border bg-surface-alt p-2 font-mono text-xs whitespace-pre-wrap">
                {text}
              </pre>
            </div>
          )
        })}
      </section>
    </div>
  )
}
