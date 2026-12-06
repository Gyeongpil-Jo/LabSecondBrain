// The plugin order of 06 3.1. Steps 1–7 parse and sanitise; 8 and 9 decorate the
// already sanitised tree. test_preview_plugin_order_sanitises_before_decorating
// pins this order.

import type { Options } from 'react-markdown'
import rehypeRaw from 'rehype-raw'
import rehypeSanitize, { defaultSchema } from 'rehype-sanitize'
import remarkFrontmatter from 'remark-frontmatter'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import { rehypeCallouts } from '@/components/markdown/rehypeCallouts'
import { rehypeWikilinks, type WikilinkOptions } from '@/components/markdown/rehypeWikilinks'

type PluginList = NonNullable<Options['rehypePlugins']>

export type PreviewPipeline = {
  remarkPlugins: PluginList
  remarkRehypeOptions: NonNullable<Options['remarkRehypeOptions']>
  rehypePlugins: PluginList
}

/** Steps 2–4 (remark-parse, step 1, is built into react-markdown). */
const REMARK_PLUGINS: PluginList = [[remarkFrontmatter, ['yaml']], remarkGfm, remarkMath]

/**
 * Steps 5–9. Only the `note` variant parses raw HTML (5 and 6); a model answer's
 * raw HTML nodes are dropped by the sanitiser. react-markdown always passes
 * `allowDangerousHtml: true` to remark-rehype, so the variant difference is
 * whether rehype-raw runs.
 */
export function previewPipeline(options: WikilinkOptions): PreviewPipeline {
  const decorate: PluginList = [[rehypeWikilinks, options], rehypeCallouts]
  const sanitise: PluginList = [[rehypeSanitize, defaultSchema]]
  return {
    remarkPlugins: REMARK_PLUGINS,
    remarkRehypeOptions: { allowDangerousHtml: options.variant === 'note' },
    rehypePlugins: options.variant === 'note' ? [rehypeRaw, ...sanitise, ...decorate] : [...sanitise, ...decorate],
  }
}
