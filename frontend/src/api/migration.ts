/** 证书有效期迁移与轮换日期兼容的前端接口封装。 */
import { request } from './client'

export type ExpiryStatus = 'interpreted' | 'missing' | 'unparseable'

export type ExpiryComparison = {
  comparable: boolean
  state: 'valid' | 'expired' | 'unknown'
  now?: string
  now_date?: string
  expiry_date?: string | null
  zone_date?: string | null
  expires_at?: string | null
  days_remaining?: number | null
  basis?: string
  reason?: string | null
}

export type ExpiryInterpretation = {
  rule_version: string
  tz: string
  raw: string
  empty: boolean
  parseable: boolean
  kind: string
  written_date: string | null
  expiry_date: string | null
  zone_date: string | null
  expires_at: string | null
  instant_utc: string | null
  offset: string | null
  reason: string | null
  status: ExpiryStatus | string
  comparison?: ExpiryComparison
}

export type DateVersion = {
  version: number
  source: 'legacy' | 'admin_supplement' | string
  raw: string
  reported_by?: string
  note?: string
  recorded_at?: string
  reported_at?: string
}

export type MigrationBlock = {
  schema: string
  rule_version: string
  tz: string
  migrated_at: string
  raw: string
  version: number
  source: string
  status: ExpiryStatus | string
  parseable: boolean
  expiry_date: string | null
  zone_date: string | null
  expires_at: string | null
  instant_utc: string | null
  offset: string | null
  reason: string | null
  round_trip_ok: boolean
  interpretation: ExpiryInterpretation
}

export type PendingCert = {
  id: number
  证书编号: string
  有效期至: string
  status: string
  pending_reason: string
  date_version: number
}

export type MigrationRunRecord = {
  run_id: string
  started_at: string
  finished_at?: string
  codes: string[] | string
  interrupt_after?: number | null
  processed: number[]
  newly_processed: number
  status: string
}

export type MigrationStatus = {
  rule_version: string
  tz: string
  migrate_status: 'not_started' | 'running' | 'interrupted' | 'completed' | string
  switch_status: 'not_started' | 'running' | 'interrupted' | 'completed' | string
  compatibility_mode: 'legacy' | 'dual' | 'switched' | string
  processed_ids: number[]
  runs: MigrationRunRecord[]
  certificate_count: number
  summary: Record<string, number>
  pending_certificates: PendingCert[]
  compatibility: Record<string, string>
  updated_at?: string
}

export type MigrationActionResult = {
  ok: boolean
  status?: string
  message: string
  mode?: string
  run?: MigrationRunRecord
  job?: MigrationStatus
}

export type CertExpiryView = {
  id: number
  证书编号: string
  legacy_field: string
  legacy_value: string
  versions: DateVersion[]
  migration: MigrationBlock
  comparison?: ExpiryComparison
}

export type DateReportResult = {
  ok: boolean
  message: string
  entry?: {
    id: number
    证书编号: string
    有效期至: string
    date_versions: DateVersion[]
    expiry_migration: MigrationBlock
    date_report?: unknown
  } | null
}

export type EligibilityCheck = { code: string; ok: boolean; detail: string }
export type Eligibility = { continuable: boolean; checks: EligibilityCheck[]; blockers: string[] }

export type DateBasis = {
  stage?: string
  at?: string
  rule_version: string
  tz?: string
  cert_code: string
  cert_found: boolean
  cert_id?: number
  raw: string | null
  cert_version: number | null
  interpretation: ExpiryInterpretation | null
  migration_status?: string | null
  reason?: string
}

export type Adoption = {
  adopted_at: string
  source_action: string
  rule_version: string
  tz: string
  cert_code: string
  cert_id?: number | null
  cert_version: number | null
  original_raw: string | null
  original_version: number | null
  original_interpretation?: ExpiryInterpretation | null
  adopted_raw: string
  adopted_interpretation: ExpiryInterpretation
  canonical: Partial<ExpiryInterpretation>
  continuable: boolean
  eligibility: Eligibility
}

export type ConflictItem = { type: string; detail: string; [key: string]: unknown }

export type Reproduction = {
  rule_version: string
  raw: string
  recomputed: Record<string, unknown>
  reproducible: boolean
  diffs: { field: string; snapshot: unknown; recomputed: unknown }[]
}

export type RecheckResult = {
  has_adoption: boolean
  message?: string
  rotation_id?: number
  轮换编号?: string
  cert_code?: string
  adopted_version?: number | null
  adopted_raw?: string
  rule_version?: string
  adopted_canonical?: Partial<ExpiryInterpretation>
  continuable_at_confirm?: boolean
  adopted_reproduction?: Reproduction
  original_reproduction?: Reproduction
  reproduced: boolean
  current?: { cert_found: boolean; raw?: string; version?: number; migration_status?: string }
  conflict: boolean
  conflicts: ConflictItem[]
}

export type RotationReviewItem = {
  rotation_id: number
  轮换编号: string
  status: string
  旧证书号: string
  新证书号: string
  切换时间: string
  rule_version: string
  submission_basis: DateBasis
  original_date: { raw: string | null; version: number | null; interpretation: ExpiryInterpretation | null; captured_at?: string }
  interpreted_date: ExpiryInterpretation
  current_date_version: number | null
  pending_supplement: boolean
  pending_reason?: string | null
  pending_certificates: PendingCert[]
  eligibility: Eligibility
  continuable: boolean
  date_adoption?: Adoption
  recheck?: RecheckResult
}

export type PendingReviewBoard = {
  title: string
  rule_version: string
  pending_count: number
  pending: RotationReviewItem[]
  resolved_count: number
  resolved: { rotation_id: number; 轮换编号: string; status: string; 旧证书号: string; adoption: Adoption; recheck: RecheckResult }[]
  pending_certificates: PendingCert[]
}

export type ReproduceResult = {
  rule_version: string
  original: ExpiryInterpretation
  adopted: ExpiryInterpretation
  same_expiry_date: boolean | null
  reproducible: boolean
}

async function jsonRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  if (!response.ok) {
    let detail = `接口返回 ${response.status}`
    try {
      const body = await response.json()
      detail = body?.detail || body?.message || detail
    } catch {
      /* 忽略非 JSON 错误体 */
    }
    throw new Error(detail)
  }
  return (await response.json()) as T
}

function postJson<T>(path: string, body: unknown): Promise<T> {
  return jsonRequest<T>(path, { method: 'POST', body: JSON.stringify(body ?? {}) })
}

export const migrationApi = {
  status(): Promise<MigrationStatus> {
    return jsonRequest<MigrationStatus>('/api/certificate/migration/status')
  },
  run(codes?: string[], interruptAfter?: number | null): Promise<MigrationActionResult> {
    return postJson<MigrationActionResult>('/api/certificate/migration/run', {
      codes: codes ?? null,
      interrupt_after: interruptAfter ?? null,
    })
  },
  switchDeployment(interruptAfter?: number | null): Promise<MigrationActionResult> {
    return postJson<MigrationActionResult>('/api/certificate/migration/switch', {
      interrupt_after: interruptAfter ?? null,
    })
  },
  interpret(params: { raw: string; now?: string; tz?: string; rule_version?: string }): Promise<ExpiryInterpretation> {
    const query = new URLSearchParams()
    query.set('raw', params.raw)
    if (params.now) query.set('now', params.now)
    if (params.tz) query.set('tz', params.tz)
    if (params.rule_version) query.set('rule_version', params.rule_version)
    return jsonRequest<ExpiryInterpretation>(`/api/certificate/expiry/interpret?${query.toString()}`)
  },
  expiryView(certId: number): Promise<CertExpiryView> {
    return jsonRequest<CertExpiryView>(`/api/certificate/${certId}/expiry`)
  },
  reportDate(certId: number, value: string, reporter?: string, note?: string): Promise<DateReportResult> {
    return postJson<DateReportResult>(`/api/certificate/${certId}/date-report`, { value, reporter, note })
  },
  pendingReview(): Promise<PendingReviewBoard> {
    return jsonRequest<PendingReviewBoard>('/api/rotate/pending-review')
  },
  dateCheck(rotationId: number): Promise<RotationReviewItem> {
    return jsonRequest<RotationReviewItem>(`/api/rotate/${rotationId}/date-check`)
  },
  dateRecheck(rotationId: number): Promise<RecheckResult> {
    return jsonRequest<RecheckResult>(`/api/rotate/${rotationId}/date-recheck`)
  },
  reproduce(payload: { original_raw?: string; adopted_raw?: string; rule_version?: string; now?: string }): Promise<ReproduceResult> {
    return postJson<ReproduceResult>('/api/rotate/date-reproduce', payload)
  },
}
