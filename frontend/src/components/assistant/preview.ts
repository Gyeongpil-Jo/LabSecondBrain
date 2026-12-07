// MarkdownPreview is its own chunk (06 2.1): the Assistant loads it on first use.

import { lazy } from 'react'

export const MarkdownPreview = lazy(() =>
  import('@/components/markdown/MarkdownPreview').then((module) => ({ default: module.MarkdownPreview })),
)
