<template>
  <div class="quality-page">
    <div class="page-header">
      <div><h3>{{ t('nav.modelQuality') }}</h3><p>{{ t('quality.subtitle') }}</p></div>
      <div class="header-actions">
        <el-button @click="settingsOpen = true">{{ t('probe.scheduleTitle') }}</el-button>
        <el-button :loading="loading" @click="load">{{ t('settlements.refresh') }}</el-button>
      </div>
    </div>

    <!-- the state of things at a glance -->
    <div class="overview">
      <div class="ov-card">
        <span>{{ t('quality.available') }}</span>
        <strong>{{ availableCount }}<small> / {{ rows.length }}</small></strong>
      </div>
      <div class="ov-card" :class="{ alert: attentionCount > 0 }">
        <span>{{ t('quality.attention') }}</span>
        <strong>{{ attentionCount }}</strong>
        <em>{{ t('quality.attentionHint') }}</em>
      </div>
      <div class="ov-card wide">
        <span>{{ t('probe.spent24') }}</span>
        <strong>{{ cost ? money(cost.cost) : '—' }}</strong>
        <em v-if="cost">{{ t('probe.spentRuns', { n: cost.runs }) }}</em>
        <div v-if="cost" class="chips">
          <span v-for="(item, kind) in cost.by_kind" :key="kind" class="chip">{{ kindName(String(kind)) }} · {{ item.runs }} · {{ money(item.cost) }}</span>
        </div>
      </div>
    </div>

    <div class="schedule-line">
      <span v-for="entry in scheduleEntries" :key="entry.kind" class="schedule-entry" :class="{ off: !entry.on }">
        <i class="dot" />{{ entry.name }} <b>{{ entry.on ? entry.every : t('probe.scheduleOff') }}</b>
      </span>
      <el-button text type="primary" size="small" @click="settingsOpen = true">{{ t('quality.change') }}</el-button>
    </div>

    <div class="toolbar">
      <el-input v-model="search" :placeholder="t('quality.search')" clearable class="search" />
      <el-radio-group v-model="view">
        <el-radio-button value="all">{{ t('common.all') }}</el-radio-button>
        <el-radio-button value="attention">{{ t('quality.onlyAttention') }}</el-radio-button>
      </el-radio-group>
    </div>

    <el-card shadow="never">
      <el-table :data="filtered" v-loading="loading" row-key="key" :empty-text="t(rows.length ? 'quality.nothingMatches' : 'quality.empty')" @row-click="(row: any) => open(row, firstKind(row))" class="quality-table">
        <el-table-column :label="t('quality.colModel')" min-width="170">
          <template #default="{ row }">
            <div class="model-cell"><strong>{{ row.model }}</strong><span v-if="row.actual !== row.model">→ {{ row.actual }}</span></div>
          </template>
        </el-table-column>
        <el-table-column :label="t('quality.colChannel')" min-width="150">
          <template #default="{ row }">
            <div class="model-cell"><strong>{{ row.channelName }}</strong>
              <span><el-tag v-for="protocol in row.protocols" :key="protocol" size="small" effect="plain" type="info" class="proto">{{ protocolName(protocol) }}</el-tag></span></div>
          </template>
        </el-table-column>
        <el-table-column :label="t('probe.tabHealth')" width="150">
          <template #default="{ row }">
            <div class="check-cell">
              <el-tag v-if="row.health" size="small" :type="row.health.status === 'healthy' ? 'success' : 'danger'">{{ t(row.health.status === 'healthy' ? 'probe.healthy' : 'probe.unavailable') }}</el-tag>
              <el-tag v-else size="small" type="info" effect="plain">{{ t('probe.unknown') }}</el-tag>
              <span v-if="row.health" class="when">{{ ago(row.health.created_at) }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column v-for="kind in (['svg', 'capability'] as const)" :key="kind" :label="kindName(kind)" min-width="190">
          <template #default="{ row }">
            <div v-if="row[kind + '_supported']" class="check-cell" @click.stop="open(row, kind)">
              <template v-if="row[kind]">
                <el-tag size="small" :type="scoreType(row[kind])" :effect="row[kind].stale ? 'plain' : 'light'">{{ row[kind].score ?? t(`probe.${row[kind].status}` as any) }}</el-tag>
                <span v-if="row[kind].status === 'inconclusive' && row[kind].error" class="reason" :title="row[kind].error">{{ row[kind].error }}</span>
                <el-tag v-if="row[kind].stale" size="small" type="info" effect="plain">{{ t('probe.oldStandard') }}</el-tag>
                <span class="when">{{ ago(row[kind].created_at) }}</span>
                <span v-if="row[kind].cost !== null && row[kind].cost !== undefined" class="cost">{{ money(row[kind].cost) }}</span>
              </template>
              <el-tag v-else size="small" type="info" effect="plain">{{ schedule?.[kind + '_enabled'] ? t('quality.waiting') : t('probe.scheduleOff') }}</el-tag>
            </div>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column width="86" align="right">
          <template #default="{ row }"><el-button text type="primary" size="small" @click.stop="open(row, firstKind(row))">{{ t('quality.details') }}</el-button></template>
        </el-table-column>
      </el-table>
    </el-card>

    <ModelCheckSettings v-model="settingsOpen" @updated="load" />
    <ModelCheckPanel v-if="selected" v-model="panelOpen" :model="selected" :initial-tab="tab" :initial-channel-id="channelId" :schedule="schedule" @updated="load" @settings="settingsOpen = true" />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { modelsApi } from '@/api/models'
import ModelCheckPanel from '@/components/ModelCheckPanel.vue'
import ModelCheckSettings from '@/components/ModelCheckSettings.vue'
import { useI18n } from '@/i18n'

type Kind = 'health' | 'svg' | 'capability'
const { t, locale } = useI18n()
const route = useRoute()
const items = ref<any[]>([]), schedule = ref<any>(null), cost = ref<any>(null)
const loading = ref(false), settingsOpen = ref(false), panelOpen = ref(false)
const search = ref(typeof route.query.model === 'string' ? route.query.model : '')
const view = ref<'all' | 'attention'>('all')
const selected = ref<any>(null), tab = ref<Kind>('health'), channelId = ref<number | null>(null)

// One row per channel and model: the same model can be healthy on one channel and degraded on another.
const rows = computed(() => items.value.flatMap(item => item.channels.map((channel: any) => ({
  key: `${channel.id}:${item.model}`, model: item.model, actual: channel.actual_model, item,
  channelId: channel.id, channelName: channel.name, protocols: channel.protocols ?? [channel.provider],
  health: channel.health, svg: channel.svg, capability: channel.capability,
  svg_supported: channel.svg_supported, capability_supported: channel.capability_supported,
}))))
const money = (value: number) => '$' + (value < 0.01 ? value.toFixed(4) : value.toFixed(2))
const protocolName = (protocol: string) => t(protocol === 'anthropic' ? 'channels.anthropic' : 'channels.openai')
const kindName = (kind: string) => t(kind === 'health' ? 'probe.tabHealth' : kind === 'svg' ? 'probe.tabSvg' : 'probe.tabQuestions')

// Something needs a look when the channel is down, or a current-standard score fell below the pass line.
const needsAttention = (row: any) => row.health?.status === 'unavailable'
  || (['svg', 'capability'] as const).some(kind => row[kind] && !row[kind].stale && row[kind].score !== null && row[kind].score !== undefined && row[kind].score < 60)
const availableCount = computed(() => rows.value.filter(row => row.health?.status === 'healthy').length)
const attentionCount = computed(() => rows.value.filter(needsAttention).length)
const filtered = computed(() => rows.value.filter(row => {
  const text = search.value.trim().toLowerCase()
  return (!text || `${row.model} ${row.channelName}`.toLowerCase().includes(text)) && (view.value === 'all' || needsAttention(row))
}))
const scoreType = (brief: any) => brief.stale || brief.status === 'inconclusive' ? 'info' : brief.score !== null && brief.score !== undefined && brief.score >= 60 ? 'success' : brief.status === 'unavailable' ? 'danger' : 'warning'
const firstKind = (row: any): Kind => (row.svg_supported ? 'svg' : 'health')

function everyText(seconds: number) {
  if (seconds >= 86400 && seconds % 86400 === 0) return t('probe.everyDays', { n: seconds / 86400 })
  if (seconds >= 3600) return t('probe.everyHours', { n: Math.round((seconds / 3600) * 10) / 10 })
  return t('probe.everyMinutes', { n: Math.round(seconds / 60) })
}
const scheduleEntries = computed(() => (['health', 'svg', 'capability'] as Kind[]).map(kind => ({
  kind, name: kindName(kind), on: Boolean(schedule.value?.[`${kind}_enabled`]),
  every: everyText(Number(schedule.value?.[`${kind}_interval_seconds`] ?? 0)),
})))
function ago(iso: string) {
  const seconds = Math.round((Date.parse(iso) - Date.now()) / 1000)
  const format = new Intl.RelativeTimeFormat(locale.current === 'zh' ? 'zh-CN' : 'en', { numeric: 'auto' })
  for (const [unit, size] of [['day', 86400], ['hour', 3600], ['minute', 60]] as const) {
    if (Math.abs(seconds) >= size) return format.format(Math.round(seconds / size), unit)
  }
  return format.format(seconds, 'second')
}
function open(row: any, kind: Kind) {
  selected.value = row.item
  tab.value = kind
  channelId.value = row.channelId
  panelOpen.value = true
}
async function load() {
  loading.value = true
  try {
    const [catalog, monitor] = await Promise.all([modelsApi.list(), modelsApi.checkSettings()])
    items.value = catalog.items
    schedule.value = monitor.config
    cost.value = monitor.cost_24h ?? null
    if (selected.value) selected.value = items.value.find(entry => entry.model === selected.value.model) ?? selected.value
  } catch { ElMessage.error(t('models.loadFailed')) } finally { loading.value = false }
}
onMounted(load)
</script>

<style scoped>
.quality-page { max-width: 1440px; margin: 0 auto; }
.header-actions { display: flex; gap: 8px; }
.overview { display: grid; grid-template-columns: 180px 220px minmax(260px, 1fr); gap: 12px; margin-bottom: 12px; }
.ov-card { display: flex; flex-direction: column; gap: 4px; padding: 14px 16px; border: 1px solid var(--fa-border); border-radius: 10px; background: var(--fa-bg); min-width: 0; }
.ov-card span { font-size: 12px; color: var(--fa-text-3); }
.ov-card strong { font-size: 24px; color: var(--fa-text); font-weight: 600; }
.ov-card strong small { font-size: 14px; color: var(--fa-text-3); font-weight: 400; }
.ov-card em { font-size: 11px; font-style: normal; color: var(--fa-text-3); }
.ov-card.alert { border-color: var(--el-color-warning); }
.ov-card.alert strong { color: var(--el-color-warning); }
.chips { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 4px; }
.chip { font-size: 12px; color: var(--fa-text-2); padding: 1px 8px; border: 1px solid var(--fa-border); border-radius: 10px; }
.schedule-line { display: flex; align-items: center; gap: 16px; flex-wrap: wrap; margin-bottom: 14px; font-size: 12px; color: var(--fa-text-3); }
.schedule-entry b { color: var(--fa-text-2); font-weight: 500; }
.schedule-entry .dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 6px; background: var(--el-color-success); }
.schedule-entry.off .dot { background: var(--fa-border); }
.toolbar { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; margin-bottom: 12px; }
.search { width: 280px; max-width: 100%; }
.quality-table :deep(.el-table__row) { cursor: pointer; }
.model-cell { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.model-cell strong { font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.model-cell span { font-size: 12px; color: var(--fa-text-3); }
.proto { margin-right: 4px; }
.check-cell { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.when, .cost { font-size: 12px; color: var(--fa-text-3); }
.reason { max-width: 160px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; color: var(--fa-text-3); }
.muted { color: var(--fa-text-3); }
@media (max-width: 900px) { .overview { grid-template-columns: minmax(0, 1fr); } }
</style>
