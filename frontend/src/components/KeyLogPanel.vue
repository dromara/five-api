<template>
  <div>
    <div class="log-toolbar">
      <el-select v-model="filter.key_id" clearable :placeholder="t('tlog.key')" style="width: 180px" @change="search">
        <el-option v-for="key in keys" :key="key.id" :label="key.name" :value="key.id" />
      </el-select>
      <el-input v-model="filter.model" clearable :placeholder="t('tlog.model')" style="width: 160px" @keyup.enter="search" @clear="search" />
      <el-select v-model="result" :placeholder="t('tlog.result')" style="width: 120px" @change="search">
        <el-option :label="t('tlog.all')" value="" />
        <el-option :label="t('tlog.success')" value="success" />
        <el-option :label="t('tlog.error')" value="error" />
      </el-select>
      <el-input v-model="filter.request_id" clearable :placeholder="t('tlog.requestId')" style="width: 220px" @keyup.enter="search" @clear="search" />
      <el-date-picker v-model="range" type="datetimerange" :start-placeholder="t('bill.start')" :end-placeholder="t('bill.end')" @change="search" />
      <el-button type="primary" :loading="exporting" @click="exportCsv">{{ t('tlog.export') }}</el-button>
    </div>
    <p class="hint">{{ t('tlog.privacy') }} {{ t('tlog.exportHint') }}</p>
    <el-table :data="rows" v-loading="loading" stripe row-key="request_id" :empty-text="t('tlog.empty')">
      <el-table-column type="expand">
        <template #default="{ row }">
          <el-descriptions :column="3" size="small" border class="log-detail">
            <el-descriptions-item :label="t('tlog.requestId')">{{ row.request_id }}</el-descriptions-item>
            <el-descriptions-item :label="t('tlog.clientRequestId')">{{ row.client_request_id || '-' }}</el-descriptions-item>
            <el-descriptions-item :label="t('tlog.endpoint')">{{ row.endpoint }}</el-descriptions-item>
            <el-descriptions-item :label="t('tlog.prompt')">{{ row.prompt_tokens }}</el-descriptions-item>
            <el-descriptions-item :label="t('tlog.completion')">{{ row.completion_tokens }}</el-descriptions-item>
            <el-descriptions-item :label="t('tlog.cached')">{{ row.cached_tokens }}</el-descriptions-item>
            <el-descriptions-item :label="t('tlog.stream')">{{ row.is_stream ? '✓' : '-' }}</el-descriptions-item>
            <el-descriptions-item :label="t('tlog.usageSource')">{{ row.usage_source }}</el-descriptions-item>
            <el-descriptions-item :label="t('tlog.errorOrigin')">{{ row.error_origin || '-' }}</el-descriptions-item>
          </el-descriptions>
        </template>
      </el-table-column>
      <el-table-column :label="t('tlog.time')" min-width="170"><template #default="{ row }">{{ dayjs(row.created_at).format('YYYY-MM-DD HH:mm:ss') }}</template></el-table-column>
      <el-table-column prop="api_key_name" :label="t('tlog.keyName')" min-width="130" show-overflow-tooltip />
      <el-table-column prop="model_requested" :label="t('tlog.model')" min-width="150" show-overflow-tooltip />
      <el-table-column :label="t('tlog.status')" width="90">
        <template #default="{ row }"><el-tag :type="row.status_code < 400 ? 'success' : 'danger'" size="small">{{ row.status_code }}</el-tag></template>
      </el-table-column>
      <el-table-column prop="latency_ms" :label="t('tlog.latency')" width="120" />
      <el-table-column prop="total_tokens" :label="t('tlog.tokens')" width="100" />
      <el-table-column :label="t('tlog.cost')" width="120"><template #default="{ row }">${{ Number(row.cost).toFixed(6) }}</template></el-table-column>
    </el-table>
    <el-pagination v-if="total" v-model:current-page="page" :page-size="size" :total="total" layout="total, prev, pager, next"
      style="margin-top: 16px" @current-change="load" />
  </div>
</template>

<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import dayjs from 'dayjs'
import { ElMessage } from 'element-plus'
import { keysApi, type TenantLog, type TenantLogFilter } from '@/api/keys'
import { useI18n } from '@/i18n'

const props = defineProps<{ keys: { id: number, name: string }[], keyId?: number | null }>()
const { t, locale } = useI18n()
const filter = reactive<TenantLogFilter>({ key_id: props.keyId ?? undefined })
const result = ref<'' | 'success' | 'error'>('')
const range = ref<[Date, Date] | null>(null)
const rows = ref<TenantLog[]>([])
const page = ref(1), total = ref(0), size = 20
const loading = ref(false), exporting = ref(false)

function params(): TenantLogFilter {
  const out: TenantLogFilter = {}
  if (filter.key_id) out.key_id = filter.key_id
  if (filter.model?.trim()) out.model = filter.model.trim()
  if (filter.request_id?.trim()) out.request_id = filter.request_id.trim()
  if (result.value) out.result = result.value
  if (range.value) { out.start = range.value[0].toISOString(); out.end = range.value[1].toISOString() }
  return out
}

async function load() {
  loading.value = true
  try {
    const data = await keysApi.logs({ ...params(), page: page.value, size })
    rows.value = data.items
    total.value = data.total
  } catch {
    rows.value = []
    total.value = 0
    ElMessage.error(t('tlog.loadFailed'))
  } finally {
    loading.value = false
  }
}

function search() {
  page.value = 1
  load()
}

async function exportCsv() {
  exporting.value = true
  try {
    const blob = await keysApi.logsCsv(params(), locale.current)
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `five-api-logs-${dayjs().format('YYYYMMDD-HHmmss')}.csv`
    link.click()
    URL.revokeObjectURL(url)
  } catch (error: any) {
    // The blob body of a rejected export holds the server's reason (range or row limit).
    let detail = ''
    try { detail = JSON.parse(await error?.response?.data?.text?.()).detail } catch { /* keep the generic message */ }
    ElMessage.error(typeof detail === 'string' && detail ? detail : t('tlog.exportFailed'))
  } finally {
    exporting.value = false
  }
}

watch(() => props.keyId, (id) => { filter.key_id = id ?? undefined; search() })
search()
</script>

<style scoped>
.log-toolbar { display: flex; flex-wrap: wrap; gap: 12px; margin-bottom: 12px; }
.hint { color: var(--el-text-color-secondary); font-size: 13px; margin: 0 0 12px; }
.log-detail { margin: 8px 16px; }
</style>
