<template>
  <el-drawer v-model="visible" :title="model.model" size="min(780px, 100%)" @closed="history = []; historyTotal = 0">
    <div class="drawer-top">
      <el-select v-model="channelId" class="channel-pick" :disabled="Boolean(busy)" @change="refresh">
        <el-option v-for="entry in model.channels" :key="entry.id" :value="entry.id" :label="entry.name" />
      </el-select>
      <span v-if="channel" class="actual">{{ t('probe.actualModel') }} <code>{{ channel.actual_model }}</code> · ×{{ channel.price_multiplier }}</span>
    </div>

    <el-tabs v-model="tab" class="probe-tabs" @tab-change="onTab">
      <el-tab-pane :label="t('probe.tabHealth')" name="health" />
      <el-tab-pane :label="t('probe.tabSvg')" name="svg" />
      <el-tab-pane :label="t('probe.tabQuestions')" name="capability" />
    </el-tabs>

    <!-- status of the selected check -->
    <section class="status-card" :class="{ off: !enabled }">
      <div class="status-line">
        <el-tag size="small" :type="enabled ? 'success' : 'info'" effect="light">{{ enabled ? t('probe.scheduleOn') : t('probe.scheduleOff') }}</el-tag>
        <span v-if="enabled">{{ t('probe.everyInterval', { every: intervalText }) }} · {{ t('probe.next') }} {{ when(nextAt) }}</span>
        <span v-else class="muted">{{ t(tab === 'health' ? 'probe.offHealth' : 'probe.offDegradation') }}</span>
        <el-button v-if="!enabled" text type="primary" size="small" @click="$emit('settings')">{{ t('probe.openSettings') }}</el-button>
      </div>
      <div class="stats">
        <div class="stat"><span>{{ t('probe.latest') }}</span>
          <strong v-if="latest && tab !== 'health'" :class="scoreClass(latest)">{{ latest.score ?? '—' }}</strong>
          <el-tag v-else-if="latest" size="small" :type="statusType(latest.status)">{{ statusLabel(latest.status) }}</el-tag>
          <strong v-else class="muted">—</strong>
          <em v-if="latest && tab !== 'health'"><el-tag size="mini" :type="statusType(latest.status)">{{ statusLabel(latest.status) }}</el-tag></em>
          <em v-if="latest?.status === 'inconclusive' && latest.error" class="reason" :title="latest.error">{{ latest.error }}</em></div>
        <div class="stat"><span>{{ t('probe.tokens') }}</span><strong>{{ latest ? tokensText(latest) : '—' }}</strong>
          <em v-if="latest?.usage?.reasoning">{{ t('probe.thinking', { n: latest.usage.reasoning }) }}</em></div>
        <div class="stat"><span>{{ t('probe.estCost') }}</span><strong>{{ latest ? costText(latest.cost) : '—' }}</strong><em>{{ t('probe.atSellingPrice') }}</em></div>
        <div class="stat"><span>{{ t('probe.duration') }}</span><strong>{{ latest ? seconds(latest.latency_ms) : '—' }}</strong></div>
      </div>
      <div class="run-row">
        <el-button type="primary" :loading="busy === tab" :disabled="Boolean(busy) || !supported" @click="run(tab)">{{ t(`probe.run_${tab}`) }}</el-button>
        <span class="muted">{{ busy ? t('probe.running') : t(`probe.hint_${tab}`) }}</span>
      </div>
      <p v-if="tab !== 'health'" class="muted small">{{ t(tab === 'svg' ? 'probe.limitationsSvg' : 'probe.limitationsQuestions') }}</p>
    </section>

    <!-- pelican gallery -->
    <template v-if="tab === 'svg'">
      <h4 class="section">{{ t('probe.gallery') }}</h4>
      <p class="muted small">{{ t('probe.galleryHint') }}</p>
      <div v-if="gallery.length" class="gallery">
        <figure v-for="item in gallery" :key="item.id" class="drawing" :class="{ old: isOldStandard(item) }" @click="zoom = item">
          <div class="canvas"><img v-if="item.src" :src="item.src" alt="" /><span v-else class="drawing-failed">{{ t('probe.drawingFailed') }}</span></div>
          <figcaption>
            <el-tag size="small" :type="isOldStandard(item) ? 'info' : item.status === 'passed' ? 'success' : 'warning'">{{ item.score ?? '—' }}</el-tag>
            <span>{{ isOldStandard(item) ? t('probe.oldStandard') + ' · ' : '' }}{{ new Date(item.created_at).toLocaleString() }}</span>
          </figcaption>
        </figure>
      </div>
      <p v-else class="muted">{{ t('probe.galleryEmpty') }}</p>
      <el-dialog :model-value="Boolean(zoom)" width="min(640px, 95%)" :title="zoom ? new Date(zoom.created_at).toLocaleString() : ''" @close="zoom = null">
        <div v-if="zoom" class="canvas zoomed"><img :src="zoom.src" alt="" /></div>
      </el-dialog>
    </template>

    <!-- latest question run, question by question -->
    <template v-if="tab === 'capability' && latest?.checks?.length">
      <h4 class="section">{{ t('probe.latestQuestions') }}</h4>
      <div class="question-grid">
        <div v-for="check in latest.checks" :key="check.name" class="question" :class="{ missed: !isFull(check), partial: isPartial(check) }">
          <span class="mark">{{ isFull(check) ? '✓' : isPartial(check) ? '◐' : '✗' }}</span>
          <span class="q-name">{{ checkLabel(check.name) }}<small> · {{ t(`probe.tier_${check.weight}` as any) }} · {{ credit(check) }}/{{ check.weight }}</small></span>
          <code v-if="!isFull(check)" :title="check.expected">{{ t('probe.expected') }} {{ check.expected }} · {{ t('probe.got') }} {{ check.actual || '—' }}</code>
        </div>
      </div>
    </template>

    <h4 class="section">{{ t('probe.history') }}</h4>
    <el-table :data="history" v-loading="loading" size="small" row-key="id" :row-class-name="rowClass" :empty-text="t('probe.noHistory')" @expand-change="onExpand">
      <el-table-column type="expand" width="32">
        <template #default="{ row }">
          <div class="probe-detail">
            <p v-if="row.error" class="probe-error">{{ row.error }}</p>
            <div v-if="row.kind === 'svg'" class="preview">
              <div v-if="previews[row.id]" class="canvas"><img :src="previews[row.id]" alt="" /></div>
              <p v-else-if="!row.has_artifact" class="muted small">{{ t('probe.drawingGone', { n: KEEP_DRAWINGS }) }}</p>
            </div>
            <template v-if="isGraded(row)">
              <div v-for="group in breakdown(row)" :key="group.name" class="score-group">
                <div class="score-head">
                  <strong>{{ group.label }}</strong>
                  <span>{{ group.points }} / {{ group.max }}</span>
                  <el-progress :percentage="group.max ? Math.round(100 * group.points / group.max) : 0" :show-text="false" :stroke-width="6" :status="group.points >= group.max * 0.8 ? 'success' : group.points >= group.max * 0.5 ? 'warning' : 'exception'" class="score-bar" />
                </div>
                <div v-for="check in group.checks" :key="check.name" class="check-line graded">
                  <span class="points" :class="{ full: isFull(check), cap: check.cap != null }">{{ check.cap != null ? `≤${check.cap}` : check.max ?? check.weight ? `${earned(check)}/${check.max ?? check.weight}` : 'ℹ' }}</span>
                  <span class="check-name">{{ checkLabel(check.name) }}</span>
                  <code :title="check.expected">{{ check.actual }}</code>
                </div>
              </div>
            </template>
            <div v-else v-for="check in row.checks" :key="check.name" class="check-line">
              <el-tag :type="check.passed ? 'success' : 'warning'" size="small">{{ check.passed ? t('probe.passed') : t('probe.review') }}</el-tag>
              <span>{{ check.name }}</span>
              <code>{{ check.actual }}</code>
            </div>
            <p class="detail-meta">{{ row.actual_model }} · {{ row.suite_version }}<template v-if="row.usage?.protocol"> · {{ t(row.usage.protocol === 'anthropic' ? 'channels.anthropic' : 'channels.openai') }}</template> · {{ usageText(row) }}</p>
          </div>
        </template>
      </el-table-column>
      <el-table-column :label="t('probe.colTime')" min-width="108">
        <template #default="{ row }">{{ shortTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column :label="t('probe.colResult')" width="112">
        <template #default="{ row }"><el-tag size="small" :type="statusType(row.status)">{{ statusLabel(row.status) }}</el-tag></template>
      </el-table-column>
      <el-table-column v-if="tab !== 'health'" :label="t('probe.colScore')" width="86" align="right">
        <template #default="{ row }">
          <el-tooltip v-if="isOldStandard(row)" :content="t('probe.oldStandardHint', { suite: row.suite_version })">
            <span class="old-score">{{ row.score ?? '—' }} <el-tag size="small" type="info" effect="plain">{{ t('probe.oldStandard') }}</el-tag></span>
          </el-tooltip>
          <template v-else>{{ row.score ?? '—' }}</template>
        </template>
      </el-table-column>
      <el-table-column :label="t('probe.colTokens')" width="116" align="right">
        <template #default="{ row }">{{ tokensText(row) }}</template>
      </el-table-column>
      <el-table-column :label="t('probe.colCost')" width="84" align="right">
        <template #default="{ row }">{{ costText(row.cost) }}</template>
      </el-table-column>
      <el-table-column :label="t('probe.colLatency')" width="64" align="right">
        <template #default="{ row }">{{ seconds(row.latency_ms) }}</template>
      </el-table-column>
      <el-table-column :label="t('probe.colSource')" width="72">
        <template #default="{ row }">{{ row.run_source === 'scheduled' ? t('probe.scheduled') : t('probe.manual') }}</template>
      </el-table-column>
    </el-table>
    <el-pagination v-if="historyTotal > pageSize" v-model:current-page="historyPage" class="history-pager" small background
      layout="total, prev, pager, next" :page-size="pageSize" :total="historyTotal" @current-change="loadHistory" />
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { modelsApi } from '@/api/models'
import { useI18n } from '@/i18n'

type Kind = 'health' | 'svg' | 'capability'
const props = withDefaults(defineProps<{ model: any; initialTab?: Kind; initialChannelId?: number | null; schedule?: any }>(), { initialTab: 'health', initialChannelId: null, schedule: null })
const emit = defineEmits<{ updated: []; settings: [] }>()
const visible = defineModel<boolean>({ default: false })
const { t } = useI18n()
const channelId = ref<number>(), history = ref<any[]>([]), loading = ref(false), busy = ref('')
const pageSize = 8
const tab = ref<Kind>(props.initialTab)
const historyPage = ref(1), historyTotal = ref(0)
// Mirrors KEEP_ARTIFACTS on the server: older runs keep their score but not their drawing.
const KEEP_DRAWINGS = 24
const gallery = ref<any[]>([]), zoom = ref<any>(null), previews = ref<Record<number, string>>({})
const toSrc = (svg: string) => 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg)
const channel = computed(() => props.model.channels.find((entry: any) => entry.id === channelId.value))

// ---- what the selected check is doing
const enabled = computed(() => Boolean(props.schedule?.[`${tab.value}_enabled`]))
const nextAt = computed(() => channel.value?.[`next_${tab.value}_at`] ?? null)
const supported = computed(() => Boolean(channel.value?.[`${tab.value}_supported`] ?? channel.value?.health_supported))
const latest = computed(() => history.value[0] ?? null)
// Scores from an older suite sit on a different scale (the first pelican rubric gave 85-95 to drawings the current one
// scores 65-75), so they are marked instead of being read next to new ones.
const isOldStandard = (row: any) => tab.value !== 'health' && Boolean(row.suite_version) && Boolean(latestSuite.value) && row.suite_version !== latestSuite.value
const latestSuite = computed(() => latest.value?.suite_version ?? '')
function intervalOf() { return Number(props.schedule?.[`${tab.value}_interval_seconds`] ?? 0) }
const intervalText = computed(() => {
  const s = intervalOf()
  if (s >= 86400 && s % 86400 === 0) return t('probe.unitDays', { n: s / 86400 })
  if (s >= 3600) return t('probe.unitHours', { n: Math.round((s / 3600) * 10) / 10 })
  return t('probe.unitMinutes', { n: Math.round(s / 60) })
})
const shortTime = (value: string) => new Date(value).toLocaleString(undefined, { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
function when(value: string | null) { return value ? new Date(value).toLocaleString() : t('probe.awaiting') }

// ---- formatting
const seconds = (ms: number) => (ms >= 1000 ? `${(ms / 1000).toFixed(ms >= 10000 ? 0 : 1)} s` : `${ms} ms`)
function costText(cost: number | null | undefined) {
  if (cost === null || cost === undefined) return '—'
  return '$' + (cost < 0.01 ? cost.toFixed(5) : cost.toFixed(4))
}
function tokensText(row: any) {
  const u = row?.usage
  return u && (u.prompt || u.completion) ? `${u.prompt ?? 0} → ${u.completion ?? 0}` : '—'
}
const usageText = (row: any) => t('probe.usageLine', { n: row.usage?.requests ?? 0, tokens: tokensText(row), cost: costText(row.cost) })
const statusLabel = (state: string) => t(`probe.${state}` as any)
const statusType = (state: string) => ['healthy', 'passed'].includes(state) ? 'success' : state === 'review' ? 'warning' : state === 'inconclusive' ? 'info' : 'danger'
const scoreClass = (row: any) => (row.score >= 80 ? 'good' : row.score >= 50 ? 'warn' : 'bad')

// ---- breakdown of a run (the pelican has points per check; questions have a weight per question)
const isGraded = (row: any) => row.kind !== 'health' && row.checks?.length > 0 &&
  row.checks.every((c: any) => typeof c.points === 'number' || typeof c.weight === 'number')
const PELICAN_ORDER = ['runs', 'pelican', 'bicycle', 'riding', 'limbs', 'proportion', 'motion']
// The pelican has points per check; a question has a tier weight and a credit between 0 and 1 (older records only had passed).
const credit = (c: any) => Math.round((c.credit ?? (c.passed ? 1 : 0)) * 10) / 10
const earned = (c: any) => Math.round((typeof c.points === 'number' ? c.points : credit(c) * c.weight) * 10) / 10
const total = (c: any) => (typeof c.max === 'number' ? c.max : c.weight)
const isFull = (c: any) => (c.credit ?? (c.passed ? 1 : 0)) >= 0.999 && (typeof c.points !== 'number' || c.points >= c.max - 0.05)
const isPartial = (c: any) => !isFull(c) && (c.credit ?? 0) > 0
function breakdown(row: any) {
  const groups = row.kind === 'svg'
    ? PELICAN_ORDER.map(name => ({ name, label: categoryLabel(name), checks: row.checks.filter((c: any) => c.category === name) }))
    : [2, 3, 4].map(tier => ({ name: String(tier), label: t(`probe.tier_${tier}` as any), checks: row.checks.filter((c: any) => c.weight === tier) }))
  return groups.filter(group => group.checks.length).map(group => ({
    ...group, points: Math.round(group.checks.reduce((s: number, c: any) => s + earned(c), 0) * 10) / 10, max: group.checks.reduce((s: number, c: any) => s + total(c), 0),
  }))
}
const checkLabel = (name: string) => { const key = `probe.chk_${name}`; const text = t(key as any); return text === key ? name : text }
const categoryLabel = (name: string) => t(`probe.cat_${name}` as any)

// ---- loading
let sequence = 0
async function loadHistory() {
  if (!channelId.value) return
  const ticket = ++sequence
  loading.value = true
  try {
    const data = await modelsApi.probes(channelId.value, props.model.model, historyPage.value, tab.value, pageSize)
    if (ticket === sequence) { history.value = data.items; historyTotal.value = data.total }
  } catch { ElMessage.error(t('models.loadFailed')) } finally { if (ticket === sequence) loading.value = false }
}
const reloadHistory = () => { historyPage.value = 1; return loadHistory() }
// The drawings go through <img>, so a hostile SVG cannot run script or load anything from the page.
let gallerySequence = 0
async function loadGallery() {
  if (!channelId.value) return
  const ticket = ++gallerySequence
  try {
    const data = await modelsApi.probes(channelId.value, props.model.model, 1, 'svg', 6)
    const kept = data.items.filter((item: any) => item.has_artifact)
    const drawings = await Promise.allSettled(kept.map((item: any) => modelsApi.artifact(item.id)))
    if (ticket !== gallerySequence) return
    gallery.value = kept.map((item: any, index: number) => ({ ...item, src: drawings[index].status === 'fulfilled' ? toSrc((drawings[index] as any).value.svg) : '' }))
  } catch { if (ticket === gallerySequence) gallery.value = [] }
}
const refresh = () => Promise.all([reloadHistory(), tab.value === 'svg' ? loadGallery() : undefined])
const onTab = () => { previews.value = {}; return refresh() }
async function onExpand(row: any, expanded: any) {
  const open = Array.isArray(expanded) ? expanded.some((entry: any) => entry.id === row.id) : expanded
  if (!open || row.kind !== 'svg' || !row.has_artifact || previews.value[row.id]) return
  try { previews.value[row.id] = toSrc((await modelsApi.artifact(row.id)).svg) } catch { ElMessage.error(t('probe.drawingFailed')) }
}
const rowClass = ({ row }: { row: any }) => (row.error || row.checks?.length ? '' : 'no-detail')
async function run(kind: Kind) {
  if (!channelId.value || busy.value) return
  busy.value = kind
  const model = props.model.model, id = channelId.value
  try {
    await modelsApi.probe(id, model, kind)
    if (model === props.model.model && id === channelId.value) await refresh()
    emit('updated')
  } catch (error: any) { ElMessage.error(typeof error?.response?.data?.detail === 'string' ? error.response.data.detail : t('probe.failed')) }
  finally { busy.value = '' }
}
watch(() => [visible.value, props.model.model, props.initialTab, props.initialChannelId], () => {
  if (visible.value) {
    channelId.value = props.model.channels.some((entry: any) => entry.id === props.initialChannelId) ? props.initialChannelId : props.model.channels[0]?.id
    tab.value = props.initialTab
    previews.value = {}
    refresh()
  }
}, { immediate: true })
</script>

<style scoped>
.drawer-top { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 4px; }
.channel-pick { width: 240px; max-width: 100%; }
.actual { font-size: 12px; color: var(--fa-text-3); }
.probe-tabs :deep(.el-tabs__header) { margin-bottom: 14px; }
.status-card { border: 1px solid var(--fa-border); border-radius: 8px; padding: 14px 16px; background: var(--fa-soft); }
.status-card.off { background: transparent; border-style: dashed; }
.status-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13px; }
.stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 10px; margin: 14px 0; }
.stat { display: flex; flex-direction: column; gap: 4px; padding: 10px 12px; border: 1px solid var(--fa-border); border-radius: 6px; background: var(--fa-bg); min-width: 0; }
.stat span { font-size: 12px; color: var(--fa-text-3); }
.stat strong { font-size: 18px; color: var(--fa-text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.stat strong.good { color: var(--el-color-success); }
.stat strong.warn { color: var(--el-color-warning); }
.stat strong.bad { color: var(--el-color-danger); }
.stat em { font-size: 11px; color: var(--fa-text-3); font-style: normal; }
.run-row { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.muted { color: var(--fa-text-3); }
.run-row .muted { font-size: 12px; }
.small { font-size: 12px; line-height: 1.6; }
.section { margin: 22px 0 10px; font-size: 14px; }
.gallery { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 12px; }
.drawing { margin: 0; cursor: zoom-in; }
.canvas { background: #fff; border: 1px solid var(--fa-border); border-radius: 6px; aspect-ratio: 4 / 3; display: grid; place-items: center; overflow: hidden; }
.canvas img { width: 100%; height: 100%; object-fit: contain; }
.drawing figcaption { display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-top: 6px; font-size: 12px; color: var(--fa-text-3); }
.drawing-failed { font-size: 12px; color: var(--fa-text-3); padding: 8px; text-align: center; }
.question-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 8px; }
.question { display: grid; grid-template-columns: 18px 1fr; gap: 2px 6px; padding: 8px 10px; border: 1px solid var(--fa-border); border-radius: 6px; font-size: 13px; }
.question .mark { color: var(--el-color-success); }
.question.missed { border-color: var(--el-color-warning); }
.question.missed .mark { color: var(--el-color-warning); }
.question.partial .mark { color: var(--el-color-warning); }
.drawing.old { opacity: 0.55; }
.old-score { color: var(--fa-text-3); }
.question code { grid-column: 2; font-size: 11px; color: var(--fa-text-3); overflow-wrap: anywhere; white-space: pre-wrap; }
.q-name small { color: var(--fa-text-3); }
.probe-detail { padding: 4px 16px 8px 40px; }
.preview { max-width: 360px; margin: 0 0 10px; }
.detail-meta { margin: 10px 0 0; color: var(--fa-text-3); font-size: 12px; }
.reason { display: block; max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-style: normal; font-size: 12px; color: var(--fa-text-3); }
.score-group { margin: 0 0 14px; }
.score-head { display: grid; grid-template-columns: 110px 60px 1fr; align-items: center; gap: 8px; font-size: 13px; }
.score-bar { min-width: 80px; }
.check-line { display: flex; gap: 8px; margin-top: 8px; align-items: flex-start; flex-wrap: wrap; font-size: 12px; }
.check-line code { overflow-wrap: anywhere; white-space: pre-wrap; line-height: 1.6; flex: 1; min-width: 120px; }
.check-line.graded { display: grid; grid-template-columns: 44px 130px 1fr; gap: 8px; margin-top: 6px; }
.check-line.graded .points { color: var(--el-color-warning); font-variant-numeric: tabular-nums; }
.check-line.graded .points.full { color: var(--el-color-success); }
.check-line.graded .points.cap { color: var(--el-color-danger); font-weight: 600; }
.check-line.graded .check-name { color: var(--fa-text-2); }
.probe-error { margin: 0 0 6px; color: #c83c3c; font-size: 13px; overflow-wrap: anywhere; }
.history-pager { margin-top: 12px; justify-content: flex-end; }
:deep(.no-detail .el-table__expand-icon) { visibility: hidden; pointer-events: none; }
</style>
