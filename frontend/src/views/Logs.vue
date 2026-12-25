<template>
  <div>
    <div class="page-header">
      <div>
        <h3>{{ t('nav.logs') }}</h3>
        <p>{{ t('logs.subtitle') }}</p>
      </div>
    </div>

    <el-card shadow="never" class="filter-card">
      <el-form :inline="true" :model="filters" class="filter-form">
        <el-form-item :label="t('common.model')">
          <el-input v-model="filters.model" placeholder="gpt-4o" clearable style="width: 150px" />
        </el-form-item>
        <el-form-item :label="t('logs.tenant')">
          <el-input v-model="filters.tenant_name" clearable style="width: 150px" @keyup.enter="search" />
        </el-form-item>
        <el-form-item :label="t('logs.key')">
          <el-input
            v-model="filters.api_key_name"
            :placeholder="t('logs.keyPlaceholder')"
            clearable
            style="width: 180px"
            @keyup.enter="search"
          />
        </el-form-item>
        <el-form-item :label="t('logs.errorSource')">
          <el-select v-model="filters.error_origin" clearable :placeholder="t('common.all')" style="width: 140px">
            <el-option :label="t('origin.gateway')" value="gateway" />
            <el-option :label="t('origin.channel')" value="channel" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('logs.channel')">
          <el-select v-model="filters.channel_id" clearable filterable :placeholder="t('common.all')" style="width: 160px">
            <el-option v-for="channel in channelOptions" :key="channel.id" :label="channel.name" :value="channel.id" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('logs.result')">
          <el-select v-model="filters.result" clearable :placeholder="t('common.all')" style="width: 110px">
            <el-option :label="t('logs.resultSuccess')" value="success" />
            <el-option :label="t('logs.resultError')" value="error" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('logs.date')">
          <el-date-picker v-model="dateRange" type="daterange" :start-placeholder="t('logs.start')" :end-placeholder="t('logs.end')" style="width: 260px" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="search">{{ t('common.search') }}</el-button>
          <el-button :loading="exporting" @click="exportCsv">{{ t('tlog.export') }}</el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <el-card shadow="never">
      <el-table :data="logs" v-loading="loading" stripe @row-click="showDetail" style="cursor: pointer">
        <el-table-column prop="created_at" :label="t('common.time')" width="165">
          <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column :label="t('logs.recorded')" width="78" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.has_audit" size="small" type="warning" round>{{ t('common.yes') }}</el-tag>
            <span v-else class="muted">-</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('logs.tenant')" min-width="100" show-overflow-tooltip>
          <template #default="{ row }">{{ row.tenant_is_system ? t('keys.platformOwn') : (row.tenant_name || '-') }}</template>
        </el-table-column>
        <el-table-column prop="api_key_name" :label="t('logs.key')" min-width="80" show-overflow-tooltip />
        <el-table-column prop="model_requested" :label="t('common.model')" min-width="120" show-overflow-tooltip />
        <el-table-column prop="provider" :label="t('logs.provider')" width="90">
          <template #default="{ row }"><el-tag size="small" round>{{ row.provider }}</el-tag></template>
        </el-table-column>
        <el-table-column :label="t('logs.input')" width="80" align="right">
          <template #default="{ row }">
            <span class="token-input">{{ row.prompt_tokens.toLocaleString() }}</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('logs.output')" width="80" align="right">
          <template #default="{ row }">
            <span class="token-output">{{ row.completion_tokens.toLocaleString() }}</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('logs.cache')" width="90">
          <template #default="{ row }">
            <template v-if="row.cached_tokens > 0">
              <span class="token-cache">{{ row.cached_tokens.toLocaleString() }}</span>
              <el-tag size="small" type="success" round style="margin-left: 4px; font-size: 10px; padding: 0 4px">HIT</el-tag>
            </template>
            <span v-else class="token-miss">-</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('logs.cost')" width="86" align="right">
          <template #default="{ row }"><span style="font-weight: 500">${{ row.cost.toFixed(4) }}</span></template>
        </el-table-column>
        <el-table-column prop="latency_ms" :label="t('logs.latency')" width="76" align="right">
          <template #default="{ row }">{{ row.latency_ms }}ms</template>
        </el-table-column>
        <el-table-column :label="t('logs.mark')" width="88" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.keyword_hit" size="small" type="warning">{{ t('common.yes') }}</el-tag>
            <span v-else class="muted">-</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('logs.errorSource')" width="130">
          <template #default="{ row }">
            <el-tag v-if="row.error_origin" :type="originTag(row.error_origin)" size="small">{{ originLabel(row.error_origin) }}</el-tag>
            <span v-else class="muted">-</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('logs.requestId')" min-width="150">
          <template #default="{ row }">
            <span class="request-id">
              <code>{{ row.request_id }}</code>
              <el-button link type="primary" @click.stop="copyId(row.request_id)">{{ t('logs.copyId') }}</el-button>
            </span>
          </template>
        </el-table-column>
        <el-table-column :label="t('common.actions')" width="110" fixed="right">
          <template #default="{ row }">
            <el-button v-if="row.has_audit" link type="primary" @click.stop="viewBody(row)">{{ t('logs.viewRequest') }}</el-button>
            <span v-else class="muted">-</span>
          </template>
        </el-table-column>
        <el-table-column prop="status_code" :label="t('common.status')" width="72" align="center">
          <template #default="{ row }">
            <el-tag :type="row.status_code === 200 ? 'success' : 'danger'" size="small" round>{{ row.status_code }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="t('logs.failover')" width="82" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.failed_over" size="small" type="warning">{{ t('common.yes') }}</el-tag>
            <span v-else>-</span>
          </template>
        </el-table-column>
      </el-table>

      <el-pagination
        v-if="total > 0 && total <= 10000"
        style="margin-top: 16px; justify-content: flex-end"
        :current-page="page"
        :page-size="20"
        :total="total"
        layout="total, prev, pager, next"
        @current-change="(p: number) => { page = p; load() }"
      />
      <div v-else-if="total > 10000" class="cursor-pager">
        <span>{{ t('logs.deepPage', { total }) }}</span>
        <el-button :disabled="!cursorStack.length" @click="newerLogs">{{ t('logs.newer') }}</el-button>
        <el-button :disabled="logs.length < 20" @click="olderLogs">{{ t('logs.older') }}</el-button>
      </div>
    </el-card>

    <el-drawer v-model="drawerVisible" :title="t('logs.detail')" size="640px">
      <div v-loading="detailLoading">
        <template v-if="detail">
          <el-descriptions :column="1" border>
            <el-descriptions-item :label="t('logs.requestId')">
              <code style="font-size: 12px">{{ detail.request_id }}</code>
              <el-button link type="primary" @click="copyId(detail.request_id)">{{ t('logs.copyId') }}</el-button>
            </el-descriptions-item>
            <el-descriptions-item v-if="detail.upstream_request_id" :label="t('logs.upstreamRequestId')">{{ detail.upstream_request_id }}</el-descriptions-item>
            <el-descriptions-item :label="t('logs.auditTitle')">
              <el-button v-if="detail.has_audit" link type="primary" @click="openAudit">{{ t('logs.viewRequest') }}</el-button>
              <span v-else class="muted">{{ t('logs.auditEmpty') }}</span>
            </el-descriptions-item>
            <el-descriptions-item v-if="detail.client_request_id" :label="t('logs.clientRequestId')">{{ detail.client_request_id }}</el-descriptions-item>
            <el-descriptions-item :label="t('logs.usageSource')">{{ detail.usage_source }}</el-descriptions-item>
            <el-descriptions-item :label="t('logs.tenant')">{{ detail.tenant_is_system ? t('keys.platformOwn') : detail.tenant_name }} (#{{ detail.tenant_id }})</el-descriptions-item>
            <el-descriptions-item :label="t('logs.key')">{{ detail.api_key_name }} (#{{ detail.api_key_id }})</el-descriptions-item>
            <el-descriptions-item :label="t('logs.channel')">{{ detail.channel_name }}</el-descriptions-item>
            <el-descriptions-item :label="t('common.model')">{{ detail.model_requested }} &rarr; {{ detail.model_actual }}</el-descriptions-item>
            <el-descriptions-item :label="t('logs.provider')">{{ detail.provider }}</el-descriptions-item>
            <el-descriptions-item :label="t('logs.endpoint')">{{ detail.endpoint }}</el-descriptions-item>
            <el-descriptions-item :label="t('logs.stream')">{{ detail.is_stream ? t('common.yes') : t('common.no') }}</el-descriptions-item>
            <el-descriptions-item :label="t('common.status')">
              <el-tag :type="detail.status_code === 200 ? 'success' : 'danger'" size="small" round>{{ detail.status_code }}</el-tag>
            </el-descriptions-item>
            <el-descriptions-item :label="t('logs.failover')">{{ detail.failed_over ? t('common.yes') : t('common.no') }}</el-descriptions-item>
            <el-descriptions-item :label="t('logs.latency')">{{ detail.latency_ms }}ms</el-descriptions-item>
            <el-descriptions-item v-if="detail.first_token_ms" :label="t('logs.firstToken')">{{ detail.first_token_ms }}ms</el-descriptions-item>
            <el-descriptions-item :label="t('logs.ip')">{{ detail.ip_address }}</el-descriptions-item>
            <el-descriptions-item :label="t('common.time')">{{ detail.created_at }}</el-descriptions-item>
            <el-descriptions-item :label="t('logs.mark')">
              {{ detail.keyword_hit ? t('common.yes') : t('common.no') }}
            </el-descriptions-item>
            <el-descriptions-item :label="t('logs.errorSource')">
              <el-tag v-if="detail.error_origin" :type="originTag(detail.error_origin)" size="small">{{ originLabel(detail.error_origin) }}</el-tag>
              <span v-else>{{ t('common.none') }}</span>
            </el-descriptions-item>
          </el-descriptions>

          <!-- Token Usage -->
          <div class="token-section-title">{{ t('logs.tokenUsage') }}</div>
          <div class="token-grid">
            <div class="token-card">
              <div class="token-card-label">{{ t('logs.inputTokens') }}</div>
              <div class="token-card-value token-input">{{ detail.prompt_tokens.toLocaleString() }}</div>
            </div>
            <div class="token-card">
              <div class="token-card-label">{{ t('logs.outputTokens') }}</div>
              <div class="token-card-value token-output">{{ detail.completion_tokens.toLocaleString() }}</div>
            </div>
            <div class="token-card">
              <div class="token-card-label">{{ t('logs.cachedTokens') }}</div>
              <div class="token-card-value">
                <span :class="detail.cached_tokens > 0 ? 'token-cache' : 'token-miss'">
                  {{ detail.cached_tokens.toLocaleString() }}
                </span>
                <el-tag v-if="detail.cached_tokens > 0" size="small" type="success" round style="margin-left: 6px; font-size: 10px">HIT</el-tag>
                <el-tag v-else size="small" type="info" round style="margin-left: 6px; font-size: 10px">MISS</el-tag>
              </div>
            </div>
            <div class="token-card">
              <div class="token-card-label">{{ t('logs.totalTokens') }}</div>
              <div class="token-card-value" style="color: var(--fa-text)">{{ detail.total_tokens.toLocaleString() }}</div>
            </div>
          </div>

          <!-- Cache & Cost Summary -->
          <div class="cost-bar">
            <div class="cost-bar-item">
              <span class="cost-bar-label">{{ t('logs.hitRate') }}</span>
              <span class="cost-bar-value">
                <template v-if="detail.prompt_tokens > 0 && detail.cached_tokens > 0">
                  {{ (detail.cached_tokens / detail.prompt_tokens * 100).toFixed(1) }}%
                </template>
                <template v-else>
                  <span style="color: #cbd5e1">{{ t('models.na') }}</span>
                </template>
              </span>
            </div>
            <div class="cost-bar-item">
              <span class="cost-bar-label">{{ t('logs.cost') }}</span>
              <span class="cost-bar-value cost-highlight">${{ detail.cost.toFixed(6) }}</span>
            </div>
          </div>

          <template v-if="detail.cost_detail">
            <div class="token-section-title">{{ t('logs.costBreakdown') }}</div>
            <p class="error-hint">
              {{ t('logs.priceSource') }}: {{ t(`logs.source_${detail.cost_detail.price_source}` as 'logs.source_global') }} · {{ detail.cost_detail.model }}
              <template v-if="detail.channel_name"> · {{ detail.channel_name }}</template>
              <template v-if="priceMultiplier !== 1"> · {{ t('logs.channelMultiplier', { x: priceMultiplier }) }}</template>
              <template v-if="timeMultiplier !== 1"> · {{ t('logs.timeMultiplier', { x: timeMultiplier }) }}</template>
              <template v-if="detail.cost_detail.tier"> · {{ t('logs.tierUsed', { tokens: detail.cost_detail.tier.toLocaleString() }) }}</template>
            </p>
            <p v-if="detail.cost_detail.unpriced?.length" class="error-hint">
              {{ t('logs.unpricedBuckets', { list: detail.cost_detail.unpriced.join(', ') }) }}
            </p>
            <table class="breakdown">
              <tbody>
                <tr v-for="line in costLines" :key="line.key">
                  <td>{{ t(`logs.line_${line.key}` as 'logs.line_input') }}</td>
                  <td class="num">{{ line.units }}</td>
                  <td class="num muted">× {{ line.price }}</td>
                  <td class="num">${{ line.amount.toFixed(6) }}</td>
                </tr>
                <tr v-if="detail.cache_savings > 0" class="saving">
                  <td colspan="3">{{ t('logs.cacheSavings') }}</td>
                  <td class="num">-${{ detail.cache_savings.toFixed(6) }}</td>
                </tr>
              </tbody>
            </table>
          </template>

          <div class="token-section-title">{{ t('logs.downstream') }}</div>
          <p class="error-hint">{{ t('logs.downstreamHint') }}</p>
          <div class="error-panel">
            <div><span class="error-key">{{ t('common.status') }}</span> {{ detail.status_code }}</div>
            <div v-if="detail.error_message"><span class="error-key">{{ t('logs.message') }}</span> {{ detail.error_message }}</div>
            <div v-else class="muted">{{ t('logs.noClientError') }}</div>
          </div>

          <div class="token-section-title">{{ t('logs.upstream') }}</div>
          <p class="error-hint">{{ t('logs.upstreamHint') }}</p>
          <div class="error-panel">
            <template v-if="detail.upstream_status_code || detail.upstream_error">
              <div><span class="error-key">{{ t('common.status') }}</span> {{ detail.upstream_status_code || '-' }}</div>
              <div><span class="error-key">{{ t('logs.channel') }}</span> {{ detail.channel_name || '-' }} · {{ originLabel(detail.error_origin) }}</div>
              <pre class="audit-block">{{ shownUpstreamError }}</pre>
              <el-button v-if="(detail.upstream_error || '').length > 400" link type="primary" @click="errorOpen = !errorOpen">
                {{ errorOpen ? t('logs.collapse') : t('logs.expand') }}
              </el-button>
            </template>
            <div v-else class="muted">{{ t('logs.noUpstream') }}</div>
          </div>

        </template>
      </div>
    </el-drawer>

    <el-dialog v-model="auditVisible" :title="t('logs.auditTitle')" width="640px">
      <p class="error-hint">{{ t('logs.auditSeparate') }}</p>
      <pre v-loading="auditLoading" class="audit-block audit-dialog">{{ auditText }}</pre>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, onMounted } from 'vue'
import { logsApi } from '@/api/logs'
import { channelsApi } from '@/api/channels'
import { copyWithCommand } from '@/utils/copyText'
import { useI18n } from '@/i18n'

const { t, locale } = useI18n()
import { ElMessage } from 'element-plus'
import dayjs from 'dayjs'

const logs = ref<any[]>([])
const loading = ref(false)
const total = ref(0)
const page = ref(1)
const drawerVisible = ref(false)
const detailLoading = ref(false)
const detail = ref<any>(null)
const priceMultiplier = computed(() => Number(detail.value?.cost_detail?.multiplier ?? 1))
const timeMultiplier = computed(() => Number(detail.value?.cost_detail?.time_multiplier ?? 1))
const tokenMultiplier = computed(() => priceMultiplier.value * timeMultiplier.value)
const costLines = computed(() => {
  const cd = detail.value?.cost_detail
  if (!cd) return []
  const units: Record<string, number> = { ...cd.tokens, request: cd.tokens.request_units }
  return ['input', 'cache_read', 'cache_write', 'output', 'request']
    .filter((key) => units[key] > 0 && key in cd.lines)
    .map((key) => {
      const rate = cd.prices[key]
      const mult = key === 'request' ? priceMultiplier.value : tokenMultiplier.value
      return {
        key,
        units: units[key].toLocaleString(),
        price: (key === 'request' ? `$${rate}` : `$${rate}/1M`) + (mult !== 1 ? ` ×${mult}` : ''),
        amount: Number(cd.lines[key]),
      }
    })
})
const auditVisible = ref(false)
const auditLoading = ref(false)
const auditText = ref('')
const dateRange = ref<[Date, Date] | null>(null)

const filters = ref({
  model: '',
  api_key_name: '',
  tenant_name: '',
  channel_id: null as number | null,
  result: '' as '' | 'success' | 'error',
  error_origin: '',
})
const channelOptions = ref<{ id: number; name: string }[]>([])
const cursorStack = ref<(number | null)[]>([])
const beforeId = ref<number | null>(null)
const errorOpen = ref(false)
const shownUpstreamError = computed(() => {
  const text = detail.value?.upstream_error || ''
  return errorOpen.value || text.length <= 400 ? text : text.slice(0, 400) + '…'
})

function originLabel(origin: string) {
  if (origin === 'gateway') return t('origin.gateway')
  if (origin === 'channel') return t('origin.channel')
  return origin || '-'
}

function originTag(origin: string) {
  return origin === 'channel' ? 'warning' : 'info'
}

function formatTime(t: string) {
  return dayjs(t).format('YYYY-MM-DD HH:mm:ss')
}

async function load() {
  loading.value = true
  try {
    const params: any = { page: page.value, size: 20 }
    if (beforeId.value) params.before_id = beforeId.value
    if (filters.value.model) params.model = filters.value.model
    if (filters.value.api_key_name.trim()) params.api_key_name = filters.value.api_key_name.trim()
    if (filters.value.tenant_name.trim()) params.tenant_name = filters.value.tenant_name.trim()
    if (filters.value.channel_id) params.channel_id = filters.value.channel_id
    if (filters.value.result) params.result = filters.value.result
    if (filters.value.error_origin) params.error_origin = filters.value.error_origin
    if (dateRange.value) {
      params.start_date = dayjs(dateRange.value[0]).format('YYYY-MM-DDTHH:mm:ss')
      params.end_date = dayjs(dateRange.value[1]).endOf('day').format('YYYY-MM-DDTHH:mm:ss')
    }
    const res = await logsApi.list(params)
    logs.value = res.items
    total.value = res.total
  } catch {
    ElMessage.error(t('logs.loadFailed'))
  } finally {
    loading.value = false
  }
}

const exporting = ref(false)
// Same filters as the list; the server limits an export to 31 days and 100,000 rows (default: last 7 days).
async function exportCsv() {
  exporting.value = true
  try {
    const f = filters.value
    const params: any = {}
    if (f.model) params.model = f.model
    if (f.api_key_name.trim()) params.api_key_name = f.api_key_name.trim()
    if (f.tenant_name.trim()) params.tenant_name = f.tenant_name.trim()
    if (f.result) params.result = f.result
    if (f.error_origin) params.error_origin = f.error_origin
    if (f.channel_id) params.channel_id = f.channel_id
    if (dateRange.value) {
      params.start = dayjs(dateRange.value[0]).startOf('day').toISOString()
      params.end = dayjs(dateRange.value[1]).endOf('day').toISOString()
    }
    const blob = await logsApi.csv(params, locale.current)
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `five-api-logs-${dayjs().format('YYYYMMDD-HHmmss')}.csv`
    link.click()
    URL.revokeObjectURL(url)
  } catch (error: any) {
    // A rejected export carries the server's reason (range or row limit) in the blob body.
    let detail = ''
    try { detail = JSON.parse(await error?.response?.data?.text?.()).detail } catch { /* generic message */ }
    ElMessage.error(typeof detail === 'string' && detail ? detail : t('tlog.exportFailed'))
  } finally {
    exporting.value = false
  }
}

function search() {
  page.value = 1
  beforeId.value = null
  cursorStack.value = []
  load()
}

function olderLogs() {
  const last = logs.value[logs.value.length - 1]
  if (!last) return
  cursorStack.value.push(beforeId.value)
  beforeId.value = last.id
  load()
}

function newerLogs() {
  beforeId.value = cursorStack.value.pop() ?? null
  load()
}

function copyId(value: string) {
  if (copyWithCommand(value)) ElMessage.success(t('common.copied'))
  else ElMessage.error(t('logs.copyFailed'))
}

async function viewBody(row: any) {
  await showDetail(row)
  if (detail.value?.has_audit) await openAudit()
}

async function showDetail(row: any) {
  auditVisible.value = false
  auditText.value = ''
  errorOpen.value = false
  drawerVisible.value = true
  detailLoading.value = true
  try {
    detail.value = await logsApi.get(row.request_id)
  } catch {
    detail.value = row
  } finally {
    detailLoading.value = false
  }
}

async function openAudit() {
  if (!detail.value?.request_id) return
  auditVisible.value = true
  auditLoading.value = true
  auditText.value = ''
  try {
    const res = await logsApi.audit(detail.value.request_id)
    auditText.value = res.audit_request || t('common.empty')
  } catch {
    auditVisible.value = false
    ElMessage.error(t('logs.auditLoadFailed'))
  } finally {
    auditLoading.value = false
  }
}

onMounted(async () => {
  load()
  try {
    const first = await channelsApi.list(1, 100)
    const items = [...first.items]
    for (let next = 2; items.length < first.total && first.items.length; next++) {
      const pageResult = await channelsApi.list(next, 100)
      if (!pageResult.items.length) break
      items.push(...pageResult.items)
    }
    channelOptions.value = items.map((channel: any) => ({ id: channel.id, name: channel.name }))
  } catch { /* the filter stays empty */ }
})
</script>

<style scoped>
.muted { color: var(--fa-text-3); }

.error-hint {
  margin: -4px 0 8px;
  font-size: 13px;
  line-height: 1.5;
  color: var(--fa-text-2);
}

.error-panel {
  background: var(--fa-bg);
  border: 1px solid #e5e6eb;
  border-radius: 8px;
  padding: 12px 14px;
  font-size: 14px;
  line-height: 1.6;
  color: var(--fa-text);
}

.error-key {
  display: inline-block;
  min-width: 64px;
  margin-right: 8px;
  color: var(--fa-text-2);
  font-weight: 600;
}

.filter-card { margin-bottom: 16px; }
.filter-form { padding: 4px 2px 0; }
.token-input { color: #2563eb; font-variant-numeric: tabular-nums; }
.token-output { color: #0f766e; font-variant-numeric: tabular-nums; }
.token-cache { color: #b45309; font-variant-numeric: tabular-nums; font-size: 13px; }
.token-miss { color: var(--fa-border); }

.token-section-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--fa-text);
  margin: 24px 0 12px;
}

.token-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.token-card {
  background: var(--fa-soft);
  border-radius: 10px;
  padding: 14px 16px;
}

.token-card-label {
  font-size: 12px;
  color: var(--fa-text-2);
  margin-bottom: 4px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  font-weight: 600;
}

.token-card-value {
  font-size: 20px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  display: flex;
  align-items: center;
}

.cost-bar {
  display: flex;
  gap: 12px;
  margin-top: 12px;
}

.cost-bar-item {
  flex: 1;
  background: var(--fa-soft);
  border-radius: 10px;
  padding: 14px 16px;
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.cost-bar-label {
  font-size: 13px;
  color: var(--fa-text-2);
  font-weight: 500;
}

.cost-bar-value {
  font-size: 16px;
  font-weight: 700;
  color: var(--fa-text);
  font-variant-numeric: tabular-nums;
}

.cost-highlight {
  color: var(--fa-text);
}

.request-id { display: inline-flex; align-items: center; gap: 4px; max-width: 100%; }
.request-id code { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; }
.cursor-pager { display: flex; justify-content: flex-end; align-items: center; gap: 8px; margin-top: 16px; font-size: 13px; color: var(--fa-text-2); }

.breakdown {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.breakdown td {
  padding: 6px 4px;
  border-bottom: 1px solid var(--fa-border);
}

.breakdown .num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.breakdown .saving td {
  color: #0f766e;
}

.audit-label {
  font-size: 14px;
  font-weight: 650;
  color: var(--fa-text);
  margin: 12px 0 6px;
}

.audit-block {
  margin: 0;
  background: var(--fa-soft);
  border-radius: 10px;
  padding: 12px;
  font-size: 14px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 240px;
  overflow: auto;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  color: var(--fa-text);
}

.audit-dialog {
  max-height: 60vh;
}
</style>
