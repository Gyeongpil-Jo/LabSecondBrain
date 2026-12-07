// Every machine code the screen picks a message for (06 1.2, 2.6). The i18n
// catalogue has one message per entry under the namespace named in each
// comment; a code that is not listed falls back to `error.unknown`.

import { CLIENT_CODES } from '@/api/client'

/** 02 1.1 VaultPathError codes (05 1.2 writes them as `path_*`). */
const PATH_CODES = [
  'path_empty',
  'path_too_long',
  'path_control_char',
  'path_backslash',
  'path_absolute',
  'path_traversal',
  'path_dot_component',
  'path_symlink',
  'path_outside_root',
  'path_ambiguous',
  'path_not_found',
  'path_is_directory',
  'path_unsafe_name',
  'path_case_conflict',
  'ext_not_writable',
] as const

/** 02 1.2 ExternalPathError codes (05 1.2 writes them as `raw_*`). */
const RAW_PATH_CODES = [
  'raw_missing',
  'raw_absolute',
  'raw_backslash',
  'raw_traversal',
  'raw_control_char',
  'raw_outside_root',
  'raw_not_found',
] as const

/** 02 2.1 fm_error values and 02 2.3 FrontmatterPatchError codes. */
const FRONTMATTER_CODES = [
  'encoding',
  'unterminated_fence',
  'yaml_syntax',
  'not_block_mapping',
  'duplicate_key',
  'alias_or_tag',
  'target_multiline',
  'target_nested',
  'comment_between_key_and_value',
  'invalid_key',
  'invalid_value',
  'verification_failed',
] as const

/** 02 3.5 GuardrailViolationError codes. */
const GUARDRAIL_CODES = [
  'default_deny',
  'human_area',
  'delete_forbidden',
  'generated_file_edited',
  'patch_key_not_allowed',
  'patch_unknown_type',
  'not_generated',
  'llm_origin_forbidden',
  'candidate_decision_forged',
  'frontmatter_invalid',
  'rollback_hold',
  'restore_out_of_scope',
  'size_limit',
  'writes_suspended',
] as const

/**
 * The table of 05 1.2 by HTTP status, without the families above, plus the codes
 * backend/api/errors.py added (src/test/backend-error-codes.json is the full list).
 */
const HTTP_CODES = [
  // 400 (`bad_request`: any other 4xx Starlette raises itself)
  'invalid_if_match',
  'bad_request',
  // 403
  'origin_not_allowed',
  'csrf_header_missing',
  'profile_read_only',
  'file_not_editable',
  // 404
  'not_found',
  'profile_not_found',
  'form_not_found',
  'preset_not_found',
  'job_not_found',
  'notification_not_found',
  'conversation_not_found',
  'snapshot_not_found',
  'pending_not_found',
  'attachment_not_found',
  'slide_not_rendered',
  'deck_not_found',
  'clip_expired',
  'import_expired',
  // 405
  'method_not_allowed',
  // 409
  'write_conflict',
  'note_exists',
  'file_exists',
  'name_conflict',
  'name_ambiguous',
  'rollback_not_applicable',
  'sequence_exhausted',
  'no_active_profile',
  'plugin_trust_required',
  'plugin_files_changed',
  'profile_id_taken',
  'evidence_not_found',
  'confirmation_required',
  'claude_disabled',
  'vault_not_adoptable',
  'adoption_dirty_worktree',
  'adoption_unsafe_git_config',
  'auto_link_not_found',
  'notification_closed',
  'batch_partially_committed',
  // 413
  'payload_too_large',
  // 415
  'unsupported_media_type',
  // 421
  'host_not_allowed',
  // 422
  'validation_error',
  'unknown_link_target',
  'name_token_missing',
  'invalid_name',
  'name_pattern_mismatch',
  'bad_id',
  'param_invalid',
  'no_action',
  'canvas_invalid',
  'canvas_unreadable',
  'profile_invalid',
  'lineage_too_large',
  'lineage_empty',
  // 422, codes of 03
  'template_invalid',
  'template_data_error',
  'template_limit',
  'render_output_invalid',
  'entity_not_importable',
  'duplicate_column',
  'too_many_render_errors',
  'batch_has_errors',
  'not_analyzable',
  'no_plugin',
  'plugin_untrusted',
  'bad_input',
  'blocked_address',
  'not_html',
  'no_content',
  'too_large',
  // 428
  'precondition_required',
  // 500
  'internal',
  'knap_usage',
  // 502
  'fetch_failed',
  'http_error',
  // 503
  'vault_not_ready',
  'index_not_ready',
  'snapshot_failed',
  'knap_unavailable',
  'bridge_unavailable',
  'workers_unavailable',
  'frontend_not_built',
  // 504
  'timeout',
  'knap_timeout',
  'query_timeout',
] as const

/**
 * Codes that only background work sends (03): `Job.error.code`, `analysis_runs.error_code`
 * (MeasurementResult.last_run), `ConfirmResult.reason`, the `code` param of the analysis and
 * PPT notifications and the `ppt_import` result. Codes that are also HTTP codes are listed above.
 */
const WORKER_CODES = [
  // supervisor and jobs (03 1.1)
  'worker_disabled',
  'job_failed',
  'role_folder_missing',
  'folder_role_missing',
  // analysis verdicts and runs (03 3.2, 3.3)
  'needs_path',
  'missing_conditions',
  'overwrite',
  'same_failure',
  'recently_changed',
  'plugin_timeout',
  'plugin_unavailable',
  'plugin_input_error',
  'plugin_error',
  'result_invalid',
  'stale_input',
  'patch_keys_invalid',
  // PPT import and slide rendering (03 4)
  'ppt_watch_unavailable',
  'incomplete_or_corrupt',
  'source_changed',
  'unreadable',
  'unpacked_too_large',
  'too_many_slides',
  'extraction_failed',
  'render_unavailable',
  'soffice_unavailable',
  'soffice_timeout',
  'soffice_no_pdf',
  'pdftoppm_unavailable',
  'pdftoppm_timeout',
  'pdftoppm_failed',
  'page_count_mismatch',
  'image_unreadable',
] as const

/** `error.<code>`: every code of 05 1.2, the worker codes of 03 and the three client_* codes of 06 2.2. */
export const ERROR_CODES = [
  ...HTTP_CODES,
  ...PATH_CODES,
  ...RAW_PATH_CODES,
  ...FRONTMATTER_CODES,
  ...GUARDRAIL_CODES,
  ...WORKER_CODES,
  ...CLIENT_CODES,
] as const
export type ErrorCode = (typeof ERROR_CODES)[number]

/** `notification.<type>`: 03 8.2. */
export const NOTIFICATION_TYPES = [
  'analysis_needs_path',
  'analysis_missing_conditions',
  'analysis_overwrite',
  'analysis_path_invalid',
  'analysis_failed',
  'plugin_untrusted',
  'ppt_failed',
  'ppt_render_failed',
  'ppt_watch_unavailable',
  'track_b_incomplete',
  'generated_blocked',
  'writes_suspended',
  'snapshot_failed',
  'batch_commit_failed',
  'profile_invalid',
  'audit_ready',
] as const
export type NotificationType = (typeof NOTIFICATION_TYPES)[number]

/** `claude.<code>`: 04 1.4, plus the two local codes the assistant stream also sends (core/assistant.py). */
export const CLAUDE_ERROR_CODES = [
  'invalid_api_key',
  'billing',
  'permission_denied',
  'unknown_model',
  'bad_request',
  'request_too_large',
  'spend_limit',
  'rate_limited',
  'overloaded',
  'timeout',
  'upstream_error',
  'network',
  'refused',
  'conversation_too_long',
  'conversation_stale',
  'conversation_busy',
  'internal',
  'conversation_not_found',
  'index_not_ready',
] as const
export type ClaudeErrorCode = (typeof CLAUDE_ERROR_CODES)[number]

/** Claude errors that get "다시 시도" (06 6.7, 04 1.4); the stream marks index_not_ready retryable too. */
export const RETRYABLE_CLAUDE_CODES: ReadonlySet<string> = new Set<ClaudeErrorCode>([
  'rate_limited',
  'overloaded',
  'timeout',
  'upstream_error',
  'network',
  'index_not_ready',
])

/** `lineage.<code>`: the integrity codes of 01 5 (profile audit_checks ids are not fixed codes). */
export const LINEAGE_CODES = [
  'missing_parent',
  'broken_parent',
  'wrong_parent_type',
  'bad_cardinality',
  'inverse_mismatch',
  'required_field_missing',
  'enum_violation',
  'name_pattern_mismatch',
  'no_plugin',
] as const
export type LineageCode = (typeof LINEAGE_CODES)[number]

/** `clipWarning.<code>`: 03 7.4. */
export const CLIP_WARNING_CODES = ['no_authors', 'no_date', 'no_doi', 'short_content', 'arxiv_abstract_only'] as const
export type ClipWarningCode = (typeof CLIP_WARNING_CODES)[number]

/** `mermaid.<code>`: MermaidFailure.code of 06 4. */
export const MERMAID_CODES = ['unsupported-diagram', 'syntax', 'semantic', 'limit', 'internal'] as const
export type MermaidCode = (typeof MERMAID_CODES)[number]

/** Message namespaces that hold one message per code, keyed by the code lists above. */
export const CODE_NAMESPACES = {
  error: ERROR_CODES,
  notification: NOTIFICATION_TYPES,
  claude: CLAUDE_ERROR_CODES,
  lineage: LINEAGE_CODES,
  clipWarning: CLIP_WARNING_CODES,
  mermaid: MERMAID_CODES,
} as const
export type CodeNamespace = keyof typeof CODE_NAMESPACES
