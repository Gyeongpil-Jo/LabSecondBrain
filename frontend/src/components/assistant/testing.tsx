// Test data and a MarkdownPreview stand-in for the Assistant tests. Not imported by app code.

import type { Badge, Conversation, NoteDoc } from '@/api/types'
import type { MarkdownPreviewProps } from '@/components/markdown/MarkdownPreview'

export const TS = '2026-12-06T10:00:00+09:00'
export const USAGE = { input_tokens: 1, output_tokens: 2, cache_read_input_tokens: 0, cache_creation_input_tokens: 0 }

export const noteBadge: Extract<Badge, { kind: 'note' }> = {
  kind: 'note',
  path: '40_Literature/@chernyaeva2023apoe.md',
  name: '@chernyaeva2023apoe',
  title: 'Reduced binding of apoE4 to complement factor H',
  note_type: 'literature',
}

export const slideBadge: Extract<Badge, { kind: 'slide' }> = {
  kind: 'slide',
  path: '60_PPT/Imports/deck.import.md',
  deck: 'Group meeting',
  slide_number: 7,
  image_path: '_attachments/PPT_Imports/abc/slide-07.png',
}

export const rawBadge: Extract<Badge, { kind: 'raw_path' }> = {
  kind: 'raw_path',
  path: '25_Sim_Runs/SIM-261112-01.md',
  field: 'data_path',
  value: 'apoe-fh/c36_clust5_4.csv',
}

export function conversationFixture(overrides: Partial<Conversation> = {}): Conversation {
  return {
    id: 'conv1',
    title: 'What is the RMSD?',
    model: 'claude-sonnet-5-5',
    prompt_version: '1',
    created_at: TS,
    updated_at: TS,
    stale: false,
    turns: [
      {
        seq: 1,
        question: 'What is the RMSD?',
        display: {
          segments: [{ text: 'RMSD is 1.2 nm.', citations: [{ cited_text: 'RMSD rises', badges: [noteBadge] }] }],
        },
        stop_reason: 'end_turn',
        created_at: TS,
      },
    ],
    ...overrides,
  }
}

export function noteDocFixture(path: string, text: string): NoteDoc {
  return {
    path,
    name: path.slice(path.lastIndexOf('/') + 1).replace(/\.md$/, ''),
    sha256: 'a'.repeat(64),
    mtime: TS,
    size: text.length,
    text,
    body_offset: 0,
    fm_state: 'none',
    fm_error: null,
    type: null,
    properties: [],
    entity: null,
    path_class: 'other_note',
    generated: null,
    read_only: null,
  }
}

const LINK = /\[\[([^\]|#]+)[^\]]*\]\]/g

/**
 * Stand-in for the real preview (owned by the markdown card): the source as
 * text, plus one button per `[[link]]` that noteExists() reports as existing.
 */
export function FakeMarkdownPreview({ source, variant, streaming, noteExists, onOpenNote }: MarkdownPreviewProps) {
  return (
    <div data-testid={`preview-${variant}`} data-streaming={streaming === true ? 'true' : 'false'}>
      <p className="whitespace-pre-wrap">{source}</p>
      {[...source.matchAll(LINK)].map((match, index) => {
        const target = match[1] ?? ''
        return noteExists?.(target) === true ? (
          <button key={index} type="button" onClick={() => onOpenNote?.(target, null)}>
            {`link:${target}`}
          </button>
        ) : null
      })}
    </div>
  )
}
