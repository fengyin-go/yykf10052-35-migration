<template>
  <section class="page review-page" data-testid="rotation-review-page">
    <header class="page-head">
      <div>
        <h2>轮换日期兼容待审清单</h2>
        <p class="page-desc">
          按轮换日期兼容依据核对旧证书的原日期、解释后日期与仍待补证书；
          确认结果进入清单，已办轮换可按实际采用值回查，原值、采用值与解释规则均可复现。
        </p>
      </div>
      <div class="page-actions">
        <RouterLink class="btn ghost" to="/rotate">返回轮换策略页</RouterLink>
        <RouterLink class="btn ghost" to="/certificate-migration">证书日期迁移</RouterLink>
        <button class="btn" type="button" data-testid="review-refresh" :disabled="loading" @click="reload">刷新清单</button>
      </div>
    </header>

    <div v-if="errorMessage" class="error-banner" role="alert" data-testid="review-error">{{ errorMessage }}</div>
    <p v-if="lastMessage" class="action-message" data-testid="review-message">{{ lastMessage }}</p>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">待确认轮换</span>
        <strong class="stat-value warn">{{ board?.pending_count ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已办且有采用快照</span>
        <strong class="stat-value ok">{{ board?.resolved_count ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">仍待补日期证书</span>
        <strong class="stat-value warn">{{ board?.pending_certificates.length ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">解释规则</span>
        <strong class="stat-value rule-value">{{ board?.rule_version ?? '—' }}</strong>
      </article>
    </div>

    <h3 class="section-title">待审申请（原日期 / 解释后日期 / 待补证书核对）</h3>
    <div v-if="!board?.pending.length" class="panel empty-panel" data-testid="pending-empty">
      暂无待确认的轮换申请。
    </div>
    <article v-for="item in board?.pending ?? []" :key="item.rotation_id" class="panel review-card" :data-testid="`review-card-${item.rotation_id}`">
      <header class="review-card-head">
        <div>
          <strong data-testid="review-rota-no">{{ item.轮换编号 }}</strong>
          <span class="badge badge-warn">{{ item.status }}</span>
        </div>
        <div class="review-meta">
          旧证书 <code>{{ item.旧证书号 }}</code> → 新证书 <code>{{ item.新证书号 }}</code>
          ｜ 切换时间 <code>{{ item.切换时间 }}</code>
        </div>
      </header>

      <div class="check-grid">
        <div class="check-block">
          <h4>① 原日期（提交时冻结）</h4>
          <p class="date-value" data-testid="review-original-raw">
            {{ item.original_date.raw === null ? '—' : item.original_date.raw === '' ? '（空，未填日期）' : item.original_date.raw }}
          </p>
          <p class="muted small">版本 v{{ item.original_date.version ?? '—' }} ｜
            解释：{{ statusLabel(item.original_date.interpretation?.status) }}
          </p>
        </div>
        <div class="check-block">
          <h4>② 解释后日期（当前版本）</h4>
          <p class="date-value" data-testid="review-interpreted-date">
            {{ item.interpreted_date.expiry_date ?? '无到期日' }}
            <span v-if="item.interpreted_date.expires_at" class="muted small">（{{ item.interpreted_date.expires_at }}）</span>
          </p>
          <p class="muted small">
            版本 v{{ item.current_date_version ?? '—' }} ｜
            {{ statusLabel(item.interpreted_date.status) }}
            <span v-if="item.pending_reason">｜{{ item.pending_reason }}</span>
          </p>
        </div>
        <div class="check-block">
          <h4>③ 仍待补的证书</h4>
          <p v-if="item.pending_certificates.length" class="pending-codes">
            <span v-for="c in item.pending_certificates" :key="c.id" class="mini-chip" :data-testid="`review-pending-cert-${c['证书编号']}`">
              {{ c['证书编号'] }}（{{ statusLabel(c.status) }}）
            </span>
          </p>
          <p v-else class="ok-text">无：关联证书日期均已确认</p>
        </div>
      </div>

      <div class="eligibility">
        <h4>可接续资格核对</h4>
        <ul class="check-list">
          <li v-for="check in item.eligibility.checks" :key="check.code" :class="check.ok ? 'ok' : 'bad'">
            <span class="mark">{{ check.ok ? '✓' : '✗' }}</span>
            <span><strong>{{ check.code }}</strong>：{{ check.detail }}</span>
          </li>
        </ul>
        <p v-if="item.eligibility.blockers.length" class="blockers" data-testid="review-blockers">
          阻断：{{ item.eligibility.blockers.join('；') }}
        </p>
        <p v-else class="ok-text" data-testid="review-continuable">可接续资格通过</p>
      </div>

      <footer class="review-actions">
        <button
          class="btn primary"
          type="button"
          :data-testid="`review-confirm-${item.rotation_id}`"
          :disabled="confirmingId === item.rotation_id"
          @click="confirmRotation(item)"
        >
          {{ confirmingId === item.rotation_id ? '确认中…' : '按已提交申请确认轮换' }}
        </button>
        <button class="btn" type="button" :data-testid="`review-recheck-pending-${item.rotation_id}`" @click="reload">
          重新核对清单
        </button>
      </footer>
    </article>

    <h3 class="section-title">已办轮换：实际采用值与回查冲突</h3>
    <div v-if="!board?.resolved.length" class="panel empty-panel" data-testid="resolved-empty">
      暂无已确认且记录了日期采用快照的轮换。
    </div>
    <article v-for="r in board?.resolved ?? []" :key="r.rotation_id" class="panel review-card resolved-card" :data-testid="`resolved-card-${r.rotation_id}`">
      <header class="review-card-head">
        <div>
          <strong>{{ r.轮换编号 }}</strong>
          <span class="badge badge-ok">{{ r.status }}</span>
          <span class="muted small">旧证书 {{ r.旧证书号 }}</span>
        </div>
        <button class="btn" type="button" :data-testid="`recheck-${r.rotation_id}`" :disabled="recheckingId === r.rotation_id" @click="runRecheck(r.rotation_id)">
          {{ recheckingId === r.rotation_id ? '回查中…' : '按实际采用值回查' }}
        </button>
      </header>

      <div class="check-grid">
        <div class="check-block">
          <h4>采用快照（确认时冻结）</h4>
          <p class="date-value">
            采用值 <code data-testid="resolved-adopted-raw">{{ r.adoption.adopted_raw || '（空）' }}</code>
            ｜ 版本 v{{ r.adoption.cert_version ?? '—' }}
          </p>
          <p class="muted small">
            原日期：<code>{{ r.adoption.original_raw === null ? '—' : r.adoption.original_raw === '' ? '（空）' : r.adoption.original_raw }}</code>
            ｜ 规则 <code>{{ r.adoption.rule_version }}</code>
            ｜ 确认时可接续：{{ r.adoption.continuable ? '是' : '否' }}
          </p>
        </div>
        <div class="check-block">
          <h4>回查结论</h4>
          <template v-if="effectiveRecheck(r.rotation_id)">
            <p>
              <span class="badge" :class="effectiveRecheck(r.rotation_id)!.reproduced ? 'badge-ok' : 'badge-bad'" data-testid="recheck-reproduced">
                {{ effectiveRecheck(r.rotation_id)!.reproduced ? '原值/采用值/规则可复现' : '复现失败' }}
              </span>
              <span class="badge" :class="effectiveRecheck(r.rotation_id)!.conflict ? 'badge-bad' : 'badge-ok'" data-testid="recheck-conflict">
                {{ effectiveRecheck(r.rotation_id)!.conflict ? `回查冲突 ${effectiveRecheck(r.rotation_id)!.conflicts.length} 项` : '无回查冲突' }}
              </span>
            </p>
            <ul v-if="effectiveRecheck(r.rotation_id)!.conflicts.length" class="conflict-list">
              <li v-for="(c, idx) in effectiveRecheck(r.rotation_id)!.conflicts" :key="idx" class="bad">
                <strong>{{ c.type }}</strong>：{{ c.detail }}
                <span v-if="c.adopted_raw !== undefined">（采用 {{ String(c.adopted_raw) }} → 当前 {{ String(c.current_raw) }}）</span>
                <span v-if="c.adopted_version !== undefined">（采用 v{{ String(c.adopted_version) }} → 当前 v{{ String(c.current_version) }}）</span>
              </li>
            </ul>
            <p v-else class="muted small">证书当前版本与采用快照一致。</p>
          </template>
          <p v-else class="muted small">点击「按实际采用值回查」获取最新结论。</p>
        </div>
      </div>
    </article>

    <div class="panel reproduce-panel">
      <h3>复现工具：输入原值、采用值与日期解释规则</h3>
      <div class="reproduce-form">
        <label>原日期原值<input v-model="originalRaw" type="text" placeholder="例如空 或 2026-12-31" data-testid="reproduce-original" /></label>
        <label>实际采用值<input v-model="adoptedRaw" type="text" placeholder="例如 2027-06-30" data-testid="reproduce-adopted" /></label>
        <label>解释规则<input v-model="ruleVersion" type="text" data-testid="reproduce-rule" /></label>
        <button class="btn primary" type="button" data-testid="reproduce-run" @click="runReproduce">复现核对</button>
      </div>
      <div v-if="reproduce" class="trial-result" data-testid="reproduce-result">
        <p>原日期解释：{{ statusLabel(reproduce.original.status) }} {{ reproduce.original.expiry_date ?? '无到期日' }}</p>
        <p>采用值解释：{{ statusLabel(reproduce.adopted.status) }} {{ reproduce.adopted.expiry_date ?? '无到期日' }}
          ｜ 比较：{{ reproduce.adopted.comparison?.comparable ? `${reproduce.adopted.comparison.state}，剩余 ${reproduce.adopted.comparison.days_remaining} 天` : '不可比较' }}
        </p>
        <p v-if="reproduce.same_expiry_date === true" class="ok-text">两边到期日一致。</p>
        <p v-else-if="reproduce.same_expiry_date === false" class="blockers">两边到期日不同，请核对采用版本。</p>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'

import { runAction } from '@/api/backend-service'
import {
  migrationApi,
  type PendingReviewBoard,
  type RecheckResult,
  type ReproduceResult,
  type RotationReviewItem,
} from '@/api/migration'

const board = ref<PendingReviewBoard | null>(null)
const loading = ref(false)
const errorMessage = ref('')
const lastMessage = ref('')
const confirmingId = ref<number | null>(null)
const recheckingId = ref<number | null>(null)
const rechecks = ref<Record<number, RecheckResult>>({})

const originalRaw = ref('')
const adoptedRaw = ref('2027-06-30')
const ruleVersion = ref('tz-expiry-v1')
const reproduce = ref<ReproduceResult | null>(null)

function statusLabel(value?: string | null): string {
  return { interpreted: '已解释', missing: '待补报', unparseable: '无法确认' }[value ?? ''] ?? value ?? '—'
}

function effectiveRecheck(rotationId: number): RecheckResult | null {
  return rechecks.value[rotationId] ?? board.value?.resolved.find((r) => r.rotation_id === rotationId)?.recheck ?? null
}

async function reload() {
  loading.value = true
  errorMessage.value = ''
  try {
    board.value = await migrationApi.pendingReview()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '待审清单读取失败'
  } finally {
    loading.value = false
  }
}

async function confirmRotation(item: RotationReviewItem) {
  confirmingId.value = item.rotation_id
  errorMessage.value = ''
  lastMessage.value = ''
  try {
    const result = await runAction('rotate', item.rotation_id, '轮换确认')
    if (!result.ok) throw new Error(result.message)
    lastMessage.value = `轮换 ${item.轮换编号} 已确认，日期采用快照已写入`
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '轮换确认失败'
  } finally {
    confirmingId.value = null
  }
}

async function runRecheck(rotationId: number) {
  recheckingId.value = rotationId
  errorMessage.value = ''
  try {
    rechecks.value[rotationId] = await migrationApi.dateRecheck(rotationId)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回查失败'
  } finally {
    recheckingId.value = null
  }
}

async function runReproduce() {
  try {
    reproduce.value = await migrationApi.reproduce({
      original_raw: originalRaw.value,
      adopted_raw: adoptedRaw.value,
      rule_version: ruleVersion.value,
    })
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '复现失败'
  }
}

onMounted(reload)
</script>

<style scoped>
.section-title { font-size: 15px; margin: 18px 0 10px; }
.panel { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; margin-bottom: 14px; }
.empty-panel { color: var(--muted); font-size: 13px; text-align: center; padding: 24px; }
.error-banner { background: #fef3f2; border: 1px solid #fecdca; color: #b42318; border-radius: 8px; padding: 10px 12px; font-size: 13px; margin-bottom: 12px; }
.action-message { font-size: 12px; color: #175849; }
.stat-value.ok { color: #166534; }
.stat-value.warn { color: #b45309; }
.rule-value { font-size: 15px !important; }
.review-card-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }
.review-card-head strong { margin-right: 8px; font-size: 14px; }
.review-meta { font-size: 12px; color: var(--muted); }
code { background: #f1f5f9; padding: 1px 6px; border-radius: 4px; font-size: 12px; }
.check-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }
@media (max-width: 1100px) { .check-grid { grid-template-columns: 1fr; } }
.check-block { background: #f8fafc; border: 1px solid #eef2f7; border-radius: 8px; padding: 10px 12px; }
.check-block h4, .eligibility h4, .reproduce-panel h3 { margin: 0 0 8px; font-size: 13px; }
.date-value { font-size: 14px; margin: 4px 0; word-break: break-all; }
.muted { color: var(--muted); }
.small { font-size: 11px; }
.badge { display: inline-block; border-radius: 999px; padding: 2px 10px; font-size: 12px; margin-right: 6px; }
.badge-ok { background: #dcfce7; color: #166534; }
.badge-warn { background: #fef3c7; color: #92400e; }
.badge-bad { background: #fee2e2; color: #991b1b; }
.mini-chip { display: inline-block; background: #fff7ed; border: 1px solid #fed7aa; color: #9a3412; border-radius: 6px; padding: 2px 8px; font-size: 11px; margin: 0 4px 4px 0; }
.ok-text { color: #166534; font-size: 13px; }
.blockers { color: #991b1b; font-size: 12px; }
.eligibility { margin-top: 12px; }
.check-list { list-style: none; padding: 0; margin: 0; display: grid; grid-template-columns: 1fr 1fr; gap: 4px 16px; }
@media (max-width: 900px) { .check-list { grid-template-columns: 1fr; } }
.check-list li { font-size: 12px; display: flex; gap: 6px; align-items: flex-start; }
.check-list li.ok .mark { color: #16a34a; font-weight: 700; }
.check-list li.bad .mark { color: #dc2626; font-weight: 700; }
.review-actions { margin-top: 12px; display: flex; gap: 8px; }
.conflict-list { margin: 6px 0 0; padding-left: 18px; font-size: 12px; }
.conflict-list li.bad { color: #991b1b; margin-bottom: 4px; }
.reproduce-form { display: flex; gap: 10px; flex-wrap: wrap; align-items: flex-end; }
.reproduce-form label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); flex: 1; min-width: 180px; }
.reproduce-form input { border: 1px solid var(--border); border-radius: 6px; padding: 7px 9px; font-size: 13px; }
.trial-result { margin-top: 12px; background: #f8fafc; border-radius: 8px; padding: 10px 12px; font-size: 13px; }
.trial-result p { margin: 5px 0; }
</style>
