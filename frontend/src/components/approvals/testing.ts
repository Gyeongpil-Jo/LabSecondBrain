// Test data shared by the Approvals tests. Not imported by app code.

import type { Candidate, CandidateDetail, Job } from '@/api/types'

export const SHA = 'a'.repeat(64)
export const TS = '2026-12-06T10:00:00+09:00'

export function candidateFixture(overrides: Partial<Candidate> = {}): Candidate {
  return {
    path: '60_PPT/Review/deck/deck s01 @chernyaeva2023apoe 1a2b3c4d.md',
    sha256: SHA,
    decision: 'pending',
    link_method: 'llm_inferred',
    slide_number: 1,
    evidence_sentence: 'FH RMSD rises to 1.47 nm by the end of the run.',
    target_note: '@chernyaeva2023apoe',
    reason: 'The slide states the main result of this paper.',
    confidence: 0.82,
    invalidated: false,
    slide_hash: 'a1b2c3d4e5f60718',
    source_path: 'apoE-FH/LabMeeting-261118.pptx',
    source_sha256: 'b'.repeat(64),
    content_hash: 'c'.repeat(64),
    target: {
      name: '@chernyaeva2023apoe',
      path: '40_Literature/@chernyaeva2023apoe.md',
      title: 'apoE4–FH binding',
      type: 'literature',
    },
    slide_image_path: '_attachments/PPT_Imports/ccc/slide-01.png',
    import_path: '60_PPT/Imports/deck.import.md',
    ...overrides,
  }
}

export function detailFixture(overrides: Partial<CandidateDetail> = {}): CandidateDetail {
  return {
    ...candidateFixture(),
    slide_text: 'Intro\nFH RMSD rises to 1.47 nm by the end of the run.',
    evidence_span: [6, 53],
    target_excerpt: 'Excerpt of the paper note.',
    target_sha256: 'd'.repeat(64),
    ...overrides,
  }
}

export function jobFixture(overrides: Partial<Job> = {}): Job {
  return {
    id: 'job-1',
    kind: 'knowledge_sync',
    key: 'apoE-FH/LabMeeting-261118.pptx',
    state: 'queued',
    deduplicated: false,
    created_at: TS,
    started_at: null,
    finished_at: null,
    batch_ids: [],
    result: null,
    error: null,
    ...overrides,
  }
}
