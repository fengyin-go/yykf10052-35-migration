<template>
  <section class="page migration-page" data-testid="certificate-migration-page">
    <header class="page-head">
      <div>
        <h2>证书有效期迁移</h2>
        <p class="page-desc">
          把旧库「有效期至」自由文本迁移为可按时区解释的日期；原值始终保留，
          存量显示与轮换策略兼容入口继续可用，迁移可中断、可复跑。
        </p>
      </div>
      <div class="page-actions">
        <RouterLink class="btn ghost" to="/certificate">返回证书管理页</RouterLink>
        <RouterLink class="btn ghost" to="/rotate-review">轮换日期核对</RouterLink>
      </div>
    </header>

    <div v-if="errorMessage" class="error-banner" role="alert" data-testid="migration-error">{{ errorMessage }}</div>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">解释规则版本</span>
        <strong class="stat-value rule-value">{{ status?.rule_version ?? '—' }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">迁移状态</span>
        <strong class="stat-value">{{ migrateLabel(status?.migrate_status) }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">部署切换模式</span>
        <strong class="stat-value">{{ modeLabel(status?.compatibility_mode) }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已迁移 / 证书总数</span>
        <strong class="stat-value">{{ status?.summary?.migrated ?? 0 }} / {{ status?.certificate_count ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">仍待补/待核</span>
        <strong class="stat-value warn">{{ status?.pending_certificates.length ?? 0 }}</strong>
      </article>
    </div>

    <div class="panel migration-actions">
      <div class="action-group">
        <label class="inline-field">
          <span>中断点（新处理 N 条后模拟中断，留空则一次跑完）</span>
          <input
            v-model.number="interruptAfter"
            type="number"
            min="1"
            placeholder="例如 1"
            data-testid="migration-interrupt-after"
          />
        </label>
        <button class="btn primary" type="button" data-testid="migration-run" :disabled="busy !== ''" @click="runMigration">
          {{ busy === 'run' ? '迁移执行中…' : '执行迁移 / 中断复跑' }}
        </button>
      </div>
      <div class="action-group">
        <label class="inline-check">
          <input v-model="switchInterrupt" type="checkbox" data-testid="switch-interrupt" />
          <span>切换第一步后模拟中断</span>
        </label>
        <button class="btn" type="button" data-testid="migration-switch" :disabled="busy !== ''" @click="runSwitch">
          {{ busy === 'switch' ? '切换中…' : '执行部署切换 / 复跑' }}
        </button>
      </div>
      <button class="btn ghost" type="button" data-testid="migration-refresh" @click="reloadAll">刷新状态</button>
      <span v-if="lastMessage" class="action-message" data-testid="migration-message">{{ lastMessage }}</span>
    </div>

    <div class="panel">
      <h3>迁移核对：旧值（存量显示入口）与解释后日期（新入口）</h3>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>证书编号</th>
              <th>旧库有效期至（原值保留）</th>
              <th>解释到期日 / 时区瞬间</th>
              <th>迁移状态</th>
              <th>日期版本</th>
              <th>管理员补报</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in certRows" :key="row.id" :data-testid="`migration-row-${row.id}`">
              <td>{{ row['证书编号'] }}</td>
              <td class="raw-cell" :data-testid="`cert-raw-${row.id}`">
                {{ row['有效期至'] === '' || row['有效期至'] == null ? '（空）' : String(row['有效期至']) }}
              </td>
              <td>
                <template v-if="blockOf(row)?.parseable">
                  <div>{{ blockOf(row)?.expiry_date }}<span class="muted">（投影 {{ blockOf(row)?.zone_date }}）</span></div>
                  <div class="muted small">{{ blockOf(row)?.expires_at }}</div>
                </template>
                <span v-else class="muted">无日期依据</span>
              </td>
              <td>
                <span class="badge" :class="badgeClass(blockOf(row)?.status ?? liveStatus(row))">
                  {{ statusLabel(blockOf(row)?.status ?? liveStatus(row)) }}
                </span>
                <div v-if="!blockOf(row)?.parseable && reasonOf(row)" class="reason">{{ reasonOf(row) }}</div>
              </td>
              <td>v{{ blockOf(row)?.version ?? 1 }}<span class="muted small"> / {{ versionCount(row) }} 版</span></td>
              <td>
                <div v-if="needsReport(row)" class="report-form">
                  <input
                    v-model="reportValues[row.id]"
                    type="text"
                    placeholder="YYYY-MM-DD 或带时区日期"
                    :data-testid="`date-report-input-${row.id}`"
                  />
                  <button
                    class="btn primary small-btn"
                    type="button"
                    :data-testid="`date-report-${row.id}`"
                    :disabled="reportingId === row.id"
                    @click="submitReport(row)"
                  >
                    {{ reportingId === row.id ? '提交中…' : '补报日期' }}
                  </button>
                </div>
                <span v-else class="muted small">已具备日期依据</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="two-col">
      <div class="panel">
        <h3>C3 含时区日期：前后入口对照</h3>
        <div v-if="c3Row" class="compare-box" data-testid="c3-compare">
          <p>旧显示入口原值：<code data-testid="c3-raw">{{ c3Raw }}</code></p>
          <p>兼容解释入口：<code>{{ c3Before?.expires_at }}</code>（UTC {{ c3Before?.instant_utc }}）</p>
          <p>迁移后新入口：<code>{{ c3After?.expires_at }}</code>（UTC {{ c3After?.instant_utc }}）</p>
          <p class="compare-result" :class="{ ok: c3Same, bad: c3Same === false }" data-testid="c3-same">
            {{ c3Same === null ? '对照加载中…' : c3Same ? '✅ 两个入口指向同一到期日与同一瞬间' : '❌ 两个入口解释不一致' }}
          </p>
        </div>
        <p v-else class="muted">种子中未找到 C3 证书。</p>
      </div>

      <div class="panel">
        <h3>日期解释试算（兼容规则 tz-expiry-v1）</h3>
        <div class="interpret-form">
          <input v-model="trialRaw" type="text" placeholder="例如 2026-12-31 或 2026-12-31T16:00:00+00:00" data-testid="trial-raw" />
          <input v-model="trialNow" type="text" placeholder="比较基准 now（可空，如 2026-12-06）" data-testid="trial-now" />
          <button class="btn primary" type="button" data-testid="trial-run" @click="runTrial">解释</button>
        </div>
        <div v-if="trial" class="trial-result" data-testid="trial-result">
          <p>状态：<span class="badge" :class="badgeClass(trial.status)">{{ statusLabel(trial.status) }}</span></p>
          <p>到期日：{{ trial.expiry_date ?? '—' }}　解释时区投影：{{ trial.zone_date ?? '—' }}</p>
          <p>到期瞬间：{{ trial.expires_at ?? '—' }}（UTC {{ trial.instant_utc ?? '—' }}）</p>
          <p v-if="trial.comparison">
            有效期比较：{{ trial.comparison.comparable ? `${trial.comparison.state}，剩余 ${trial.comparison.days_remaining} 天` : '不可比较（无依据）' }}
          </p>
          <p v-if="trial.reason" class="reason">{{ trial.reason }}</p>
        </div>
      </div>
    </div>

    <div class="panel">
      <h3>仍待补报 / 待核证书（保留原值，不冒充到期依据）</h3>
      <div v-if="status?.pending_certificates.length" class="chip-list">
        <span v-for="item in status.pending_certificates" :key="item.id" class="pending-chip" :data-testid="`pending-chip-${item.id}`">
          <strong>{{ item['证书编号'] }}</strong>：{{ item['status'] }} — {{ item.pending_reason }}
        </span>
      </div>
      <p v-else class="muted">所有证书都已有可解释的日期依据。</p>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'

import { listEntries } from '@/api/backend-service'
import {
  migrationApi,
  type ExpiryInterpretation,
  type MigrationBlock,
  type MigrationStatus,
} from '@/api/migration'
import type { EntryRow } from '@/data/types'

type CertRow = EntryRow & {
  证书编号: string
  有效期至: string
  expiry_migration?: MigrationBlock | null
  date_versions?: unknown[]
}

const status = ref<MigrationStatus | null>(null)
const certRows = ref<CertRow[]>([])
const errorMessage = ref('')
const lastMessage = ref('')
const busy = ref<'' | 'run' | 'switch'>('')
const interruptAfter = ref<number | null>(null)
const switchInterrupt = ref(false)
const reportValues = ref<Record<number, string>>({})
const reportingId = ref<number | null>(null)

const trialRaw = ref('2026-12-31')
const trialNow = ref('2026-12-06T12:00:00+08:00')
const trial = ref<ExpiryInterpretation | null>(null)

const c3Row = computed(() => certRows.value.find((row) => row['证书编号'] === 'C3') ?? null)
const c3Raw = computed(() => String(c3Row.value?.['有效期至'] ?? ''))
const c3Before = ref<ExpiryInterpretation | null>(null)
const c3After = computed<ExpiryInterpretation | null>(() => c3Row.value?.expiry_migration?.interpretation ?? null)
const c3Same = computed<boolean | null>(() => {
  const before = c3Before.value
  const after = c3After.value
  if (!before || !after) return null
  return (
    before.status === after.status &&
    before.expiry_date === after.expiry_date &&
    before.expires_at === after.expires_at &&
    before.instant_utc === after.instant_utc
  )
})

function blockOf(row: CertRow): MigrationBlock | null {
  return row.expiry_migration ?? null
}

function liveStatus(row: CertRow): string {
  const raw = String(row['有效期至'] ?? '')
  if (!raw.trim()) return 'missing'
  return /^\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}/.test(raw) || /^\d{4}-\d{2}-\d{2}T/.test(raw) ? 'interpreted' : 'unparseable'
}

function reasonOf(row: CertRow): string {
  return blockOf(row)?.reason ?? ''
}

function versionCount(row: CertRow): number {
  return Array.isArray(row.date_versions) ? row.date_versions.length : blockOf(row)?.version ?? 1
}

function needsReport(row: CertRow): boolean {
  const block = blockOf(row)
  if (block) return !block.parseable
  return liveStatus(row) !== 'interpreted'
}

function migrateLabel(value?: string): string {
  return { not_started: '未开始', running: '迁移中', interrupted: '已中断（可复跑）', completed: '已完成' }[value ?? ''] ?? value ?? '—'
}

function modeLabel(value?: string): string {
  return { legacy: '旧模式（兼容）', dual: '新旧并存', switched: '已切换（兼容入口保留）' }[value ?? ''] ?? value ?? '—'
}

function statusLabel(value?: string): string {
  return { interpreted: '已解释', missing: '待补报', unparseable: '无法确认' }[value ?? ''] ?? value ?? '—'
}

function badgeClass(value?: string): string {
  if (value === 'interpreted') return 'badge-ok'
  if (value === 'missing') return 'badge-warn'
  if (value === 'unparseable') return 'badge-bad'
  return 'badge-muted'
}

async function reloadAll() {
  errorMessage.value = ''
  try {
    const [statusPayload, page] = await Promise.all([migrationApi.status(), listEntries('certificate')])
    status.value = statusPayload
    certRows.value = page.items as unknown as CertRow[]
    for (const row of certRows.value) {
      if (needsReport(row) && reportValues.value[row.id] === undefined) reportValues.value[row.id] = ''
    }
    if (c3Raw.value) {
      c3Before.value = await migrationApi.interpret({ raw: c3Raw.value })
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '迁移状态读取失败'
  }
}

async function runMigration() {
  busy.value = 'run'
  errorMessage.value = ''
  lastMessage.value = ''
  try {
    const result = await migrationApi.run(undefined, interruptAfter.value ? Number(interruptAfter.value) : null)
    lastMessage.value = result.message
    await reloadAll()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '迁移执行失败'
  } finally {
    busy.value = ''
  }
}

async function runSwitch() {
  busy.value = 'switch'
  errorMessage.value = ''
  lastMessage.value = ''
  try {
    const result = await migrationApi.switchDeployment(switchInterrupt.value ? 1 : null)
    lastMessage.value = result.message
    await reloadAll()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '部署切换失败'
  } finally {
    busy.value = ''
  }
}

async function submitReport(row: CertRow) {
  const value = (reportValues.value[row.id] ?? '').trim()
  if (!value) {
    errorMessage.value = `请先填写 ${row['证书编号']} 的补报日期`
    return
  }
  reportingId.value = row.id
  errorMessage.value = ''
  try {
    const result = await migrationApi.reportDate(row.id, value, '工作台管理员')
    if (!result.ok) throw new Error(result.message)
    lastMessage.value = result.message
    reportValues.value[row.id] = ''
    await reloadAll()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '补报失败'
  } finally {
    reportingId.value = null
  }
}

async function runTrial() {
  try {
    trial.value = await migrationApi.interpret({ raw: trialRaw.value, now: trialNow.value || undefined })
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '日期解释失败'
  }
}

onMounted(reloadAll)
</script>

<style scoped>
.migration-page .panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px 16px;
  margin-bottom: 14px;
}
.panel h3 { margin: 0 0 10px; font-size: 14px; }
.rule-value { font-size: 15px !important; word-break: break-all; }
.stat-value.warn { color: #b45309; }
.error-banner {
  background: #fef3f2; border: 1px solid #fecdca; color: #b42318;
  border-radius: 8px; padding: 10px 12px; font-size: 13px; margin-bottom: 12px;
}
.migration-actions { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 14px; }
.action-group { display: flex; align-items: flex-end; gap: 8px; }
.inline-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.inline-field input { width: 220px; border: 1px solid var(--border); border-radius: 6px; padding: 7px 9px; font-size: 13px; }
.inline-check { display: flex; align-items: center; gap: 6px; font-size: 13px; color: #334155; padding-bottom: 8px; }
.action-message { font-size: 12px; color: #175849; flex-basis: 100%; }
.muted { color: var(--muted); }
.small { font-size: 11px; }
.raw-cell { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }
.badge { display: inline-block; border-radius: 999px; padding: 2px 10px; font-size: 12px; white-space: nowrap; }
.badge-ok { background: #dcfce7; color: #166534; }
.badge-warn { background: #fef3c7; color: #92400e; }
.badge-bad { background: #fee2e2; color: #991b1b; }
.badge-muted { background: #e2e8f0; color: #475569; }
.reason { font-size: 11px; color: #991b1b; margin-top: 3px; max-width: 260px; }
.report-form { display: flex; flex-direction: column; gap: 5px; min-width: 190px; }
.report-form input { border: 1px solid var(--border); border-radius: 6px; padding: 6px 8px; font-size: 12px; }
.small-btn { padding: 4px 10px; font-size: 12px; }
.two-col { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
@media (max-width: 1100px) { .two-col { grid-template-columns: 1fr; } }
.compare-box p { margin: 6px 0; font-size: 13px; }
.compare-box code { background: #f1f5f9; padding: 1px 6px; border-radius: 4px; font-size: 12px; }
.compare-result.ok { color: #166534; font-weight: 700; }
.compare-result.bad { color: #991b1b; font-weight: 700; }
.interpret-form { display: flex; gap: 8px; flex-wrap: wrap; }
.interpret-form input { flex: 1; min-width: 160px; border: 1px solid var(--border); border-radius: 6px; padding: 7px 9px; font-size: 13px; }
.trial-result { margin-top: 10px; font-size: 13px; background: #f8fafc; border-radius: 8px; padding: 10px 12px; }
.trial-result p { margin: 5px 0; }
.chip-list { display: flex; flex-wrap: wrap; gap: 8px; }
.pending-chip { background: #fff7ed; border: 1px solid #fed7aa; color: #9a3412; border-radius: 8px; padding: 6px 10px; font-size: 12px; }
</style>
