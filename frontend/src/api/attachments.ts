// 05 3.3 (attachments.py). Attachments are bytes for <img src> and download
// links, so this module builds URLs instead of fetching JSON. Errors (404
// attachment_not_found, 409 name_ambiguous, 404 slide_not_rendered) reach the
// screen as the image's error event.

import { segment } from '@/api/client'

const CONTENT_HASH = /^[0-9a-f]{64}$/

/** `![[name]]` target resolved by the server (06 3.2): /api/attachments/by-name?name=<encodeURIComponent(name)>. */
export function attachmentByNameUrl(name: string): string {
  return `/api/attachments/by-name?name=${encodeURIComponent(name)}`
}

/** A vault file that is not .md or .canvas, e.g. an image_path from a response. */
export function attachmentFileUrl(path: string): string {
  return `/api/attachments/file?path=${encodeURIComponent(path)}`
}

/** Rendered slide n (1-based, not zero-padded) of the deck with this 64-hex content hash. */
export function slideImageUrl(contentHash: string, n: number): string {
  if (!CONTENT_HASH.test(contentHash))
    throw new TypeError(`content hash must be 64 lowercase hex characters: ${contentHash}`)
  if (!Number.isInteger(n) || n < 1) throw new TypeError(`slide number must be an integer >= 1: ${n}`)
  return `/api/attachments/slides/${segment(contentHash)}/${n}`
}
