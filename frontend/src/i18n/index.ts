// Typed messages without a library (06 2.6): en.ts is the source of keys,
// ko.ts must have the same keys, placeholders are `{name}` and are checked by
// the compiler for literal keys. Codes sent by the server are looked up at run
// time with codeMessage(); unknown codes fall back to `error.unknown`.

import { useCallback } from 'react'
import { isApiError } from '@/api/client'
import type { CodeNamespace } from '@/api/codes'
import type { LocalizedText } from '@/api/types'
import { en } from '@/i18n/en'
import { ko } from '@/i18n/ko'
import { useUi } from '@/lib/store'

export type Language = 'ko' | 'en'
export const LANGUAGES: readonly Language[] = ['ko', 'en']

type Widen<T> = { readonly [K in keyof T]: T[K] extends string ? string : Widen<T[K]> }
/** Shape every catalogue has: the keys of en.ts with any string values. */
export type Messages = Widen<typeof en>

type Leaves<T, Prefix extends string = ''> = {
  [K in keyof T & string]: T[K] extends string ? `${Prefix}${K}` : Leaves<T[K], `${Prefix}${K}.`>
}[keyof T & string]
/** Every dotted key, e.g. 'nav.workspace' | 'palette.goTo'. */
export type MessageKey = Leaves<typeof en>

type Lookup<T, Key extends string> = Key extends `${infer Head}.${infer Rest}`
  ? Head extends keyof T
    ? Lookup<T[Head], Rest>
    : never
  : Key extends keyof T
    ? T[Key]
    : never
type PlaceholdersOf<Text> = Text extends `${string}{${infer Name}}${infer Rest}` ? Name | PlaceholdersOf<Rest> : never

/** Placeholder names of a message, read from the English text. */
export type ParamsOf<Key extends MessageKey> = PlaceholdersOf<Lookup<typeof en, Key>>
export type ParamValue = string | number
export type MessageParams = Readonly<Record<string, ParamValue>>
/** `[]` for a message without placeholders, otherwise exactly one object with every placeholder. */
export type TranslateArgs<Key extends MessageKey> = [ParamsOf<Key>] extends [never]
  ? []
  : [params: Readonly<Record<ParamsOf<Key>, ParamValue>>]
/** Keys whose message has no placeholders. */
export type PlainMessageKey = { [K in MessageKey]: [ParamsOf<K>] extends [never] ? K : never }[MessageKey]
export type Translate = <Key extends MessageKey>(key: Key, ...args: TranslateArgs<Key>) => string

const catalogs: Readonly<Record<Language, Messages>> = { en, ko }
const PLACEHOLDER = /\{(\w+)\}/g
/** Shown for a placeholder the server-sent params did not fill. */
const MISSING_PARAM = '—'

function lookup(messages: Messages, key: string): string | undefined {
  let node: unknown = messages
  for (const part of key.split('.')) {
    if (typeof node !== 'object' || node === null || !Object.prototype.hasOwnProperty.call(node, part)) {
      return undefined
    }
    node = (node as Record<string, unknown>)[part]
  }
  return typeof node === 'string' ? node : undefined
}

function fill(template: string, params: MessageParams): string {
  return template.replace(PLACEHOLDER, (_whole, name: string) =>
    Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : MISSING_PARAM,
  )
}

/** Placeholder names in a message text, sorted; used by the catalogue tests. */
export function placeholdersOf(text: string): string[] {
  return [...text.matchAll(PLACEHOLDER)].map((match) => match[1] ?? '').sort()
}

export function translate<Key extends MessageKey>(language: Language, key: Key, ...args: TranslateArgs<Key>): string {
  const template = lookup(catalogs[language], key) ?? lookup(catalogs.en, key) ?? key
  const params: MessageParams = args[0] ?? {}
  return fill(template, params)
}

export function isMessageKey(key: string): key is MessageKey {
  return lookup(catalogs.en, key) !== undefined
}

export function hasCodeMessage(namespace: CodeNamespace, code: string): boolean {
  return isMessageKey(`${namespace}.${code}`)
}

/**
 * The message for a machine code sent by the server: `error.<code>`,
 * `notification.<type>`, `claude.<code>`, `lineage.<code>`, `clipWarning.<code>`
 * or `mermaid.<code>`. A code without a message gives `error.unknown` with the code.
 */
export function codeMessage(
  language: Language,
  namespace: CodeNamespace,
  code: string,
  params: MessageParams = {},
): string {
  const template = lookup(catalogs[language], `${namespace}.${code}`)
  if (template === undefined) return translate(language, 'error.unknown', { code })
  return fill(template, params)
}

/** `error.<code>` of an ApiError; anything else is `error.unknown` (06 2.2: `message` is never shown). */
export function errorMessage(language: Language, error: unknown): string {
  if (isApiError(error)) return codeMessage(language, 'error', error.code)
  const code = error instanceof Error ? error.name : 'unknown'
  return translate(language, 'error.unknown', { code })
}

/** 06 2.6: profile text is a string (used as is) or a {ko, en} object. */
export function localize(text: LocalizedText | string | null | undefined, language: Language): string {
  if (text === null || text === undefined) return ''
  if (typeof text === 'string') return text
  return text[language] || text.en || text.ko
}

export function useLanguage(): Language {
  return useUi((state) => state.language)
}

/** `const t = useT()`; the component re-renders when the language changes. */
export function useT(): Translate {
  const language = useLanguage()
  return useCallback(
    <Key extends MessageKey>(key: Key, ...args: TranslateArgs<Key>) => translate(language, key, ...args),
    [language],
  )
}
