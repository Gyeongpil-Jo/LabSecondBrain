// Shared Tailwind class strings so every screen draws controls the same plain
// way: neutral surfaces, one accent, thin borders. Colours come only from the
// token names of 06 2.5.

const BUTTON_BASE =
  'inline-flex items-center justify-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50'

export const buttonClass = {
  /** The one emphasised action of an area. */
  primary: `${BUTTON_BASE} bg-accent text-accent-fg hover:bg-accent/90`,
  /** Ordinary actions. */
  secondary: `${BUTTON_BASE} border border-border bg-surface text-fg hover:bg-surface-alt`,
  /** Low-emphasis actions inside lists and toolbars. */
  ghost: `${BUTTON_BASE} text-fg hover:bg-surface-alt`,
  /** Destructive confirmation. */
  danger: `${BUTTON_BASE} border border-critical/40 bg-surface text-critical hover:bg-critical/10`,
} as const

export const iconButtonClass =
  'inline-flex size-8 items-center justify-center rounded-md text-muted transition-colors hover:bg-surface-alt hover:text-fg disabled:cursor-not-allowed disabled:opacity-50'

export const inputClass =
  'w-full rounded-md border border-border bg-surface px-2.5 py-1.5 text-sm text-fg placeholder:text-muted focus:border-accent focus:outline-none disabled:cursor-not-allowed disabled:opacity-60'

export const linkClass = 'text-accent underline-offset-2 hover:underline'

/** Tone colours for banners, badges and notices. */
export const toneClass = {
  info: 'border-border bg-surface-alt text-fg',
  success: 'border-success/40 bg-success/10 text-fg',
  warning: 'border-warning/40 bg-warning/10 text-fg',
  critical: 'border-critical/40 bg-critical/10 text-fg',
} as const

export type Tone = keyof typeof toneClass
