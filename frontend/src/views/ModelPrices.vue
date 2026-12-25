<template>
  <div>
    <div class="page-header">
      <div>
        <h3>{{ t('nav.pricing') }}</h3>
        <p>{{ t('prices.subtitle') }}</p>
      </div>
      <div v-if="auth.isPlatformAdmin" style="display: flex; gap: 8px">
        <el-button @click="exportPrices">{{ t('prices.export') }}</el-button>
        <el-button @click="pickImport">{{ t('prices.import') }}</el-button>
        <input ref="importInput" type="file" accept="application/json" hidden @change="importPrices" />
        <el-button type="primary" @click="openCreate">{{ t('prices.add') }}</el-button>
      </div>
    </div>

    <!-- Coverage / unpriced banner -->
    <el-card v-if="unpricedModels.length > 0" shadow="never" style="margin-bottom: 16px">
      <template #header>
        <div style="display: flex; align-items: center; gap: 8px; padding: 0 4px">
          <el-icon color="#f59e0b" :size="18"><WarningFilled /></el-icon>
          <span style="font-weight: 600; font-size: 14px">{{ t('prices.unpriced', { count: unpricedModels.length }) }}</span>
          <span style="font-size: 12px; color: #94a3b8">{{ t('prices.unpricedHint') }}</span>
        </div>
      </template>
      <div style="padding: 0 20px 8px; font-size: 12px; color: var(--fa-text-3)">
        {{ t('prices.coverageComplete', {
          complete: report.totals.models_complete, total: report.totals.models_total,
          ratio: Math.round(report.totals.complete_ratio * 100),
          spendRatio: Math.round(report.totals.spend_complete_ratio * 100) }) }}
      </div>
      <div class="unpriced-list" style="padding: 4px 20px 16px">
        <div v-for="item in unpricedModels" :key="item.model" class="unpriced-item">
          <div class="unpriced-model">
            <el-tag size="small" type="warning">{{ item.model }}</el-tag>
            <span class="unpriced-channels">
              <span v-for="ch in item.channels" :key="ch" class="channel-tag">{{ ch }}</span>
            </span>
            <el-tag v-for="bucket in item.missing" :key="bucket" size="small" type="info" effect="plain">
              {{ bucketLabel(bucket) }}
            </el-tag>
            <span v-if="item.unpriced_requests_7d" class="unpriced-usage">
              {{ t('prices.unpricedRequests', { requests: item.unpriced_requests_7d, cost: item.unpriced_cost_7d.toFixed(4) }) }}
            </span>
          </div>
          <el-button v-if="auth.isPlatformAdmin" text type="primary" size="small" @click="quickAdd(item.model)">{{ t('prices.add') }}</el-button>
        </div>
      </div>
    </el-card>

    <!-- Search + filter toolbar -->
    <div class="filter-bar">
      <el-input
        v-model="searchQ"
        :placeholder="t('common.search')"
        clearable
        style="width: 260px"
        @input="onSearch"
        @clear="onSearch"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>
      <el-select v-model="filterActive" clearable :placeholder="t('prices.active')" style="width: 130px" @change="onFilter">
        <el-option :label="t('common.on')" :value="true" />
        <el-option :label="t('common.off')" :value="false" />
      </el-select>
      <span v-if="total > 0" class="result-count">{{ total }} {{ t('prices.resultCount') }}</span>
    </div>

    <el-card shadow="never">
      <el-table :data="items" v-loading="loading" stripe>
        <el-table-column prop="model" :label="t('common.model')" min-width="200" show-overflow-tooltip />
        <el-table-column :label="t('models.input')" width="105" align="right">
          <template #default="{ row }"><span style="font-weight: 500">{{ fmt(row.prompt_price) }}</span></template>
        </el-table-column>
        <el-table-column :label="t('models.output')" width="105" align="right">
          <template #default="{ row }"><span style="font-weight: 500">{{ fmt(row.completion_price) }}</span></template>
        </el-table-column>
        <el-table-column :label="t('models.cached')" width="105" align="right">
          <template #default="{ row }">
            <span :style="{ fontWeight: 500, color: row.cached_price > 0 ? '#f59e0b' : 'var(--fa-text-4, #cbd5e1)' }">{{ fmt(row.cached_price) }}</span>
          </template>
        </el-table-column>
        <el-table-column v-if="hasCacheWrite" :label="t('prices.cacheWriteShort')" width="110" align="right">
          <template #default="{ row }">
            <span :style="{ fontWeight: 500, color: row.cache_write_price > 0 ? '#6366f1' : 'var(--fa-text-4, #cbd5e1)' }">{{ fmt(row.cache_write_price) }}</span>
          </template>
        </el-table-column>
        <el-table-column v-if="hasRequest" :label="t('prices.requestShort')" width="90" align="right">
          <template #default="{ row }">
            <span :style="{ fontWeight: 500, color: row.request_price > 0 ? '#6366f1' : 'var(--fa-text-4, #cbd5e1)' }">{{ fmt(row.request_price) }}</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('prices.tags')" min-width="140">
          <template #default="{ row }">
            <el-tag v-if="row.tiers" size="small" effect="plain">{{ t('prices.tagTiers') }}</el-tag>
            <el-tag v-if="row.time_windows?.length" size="small" effect="plain">{{ t('prices.tagWindows') }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="t('prices.active')" width="76" align="center">
          <template #default="{ row }">
            <el-switch v-model="row.is_active" :disabled="!auth.isPlatformAdmin" @change="toggleActive(row)" />
          </template>
        </el-table-column>
        <el-table-column v-if="auth.isPlatformAdmin" :label="t('common.actions')" width="130" fixed="right">
          <template #default="{ row }">
            <el-button text type="primary" size="small" @click="openEdit(row)">{{ t('common.edit') }}</el-button>
            <el-popconfirm :title="t('prices.deleteConfirm')" @confirm="handleDelete(row.id)">
              <template #reference>
                <el-button text type="danger" size="small">{{ t('common.delete') }}</el-button>
              </template>
            </el-popconfirm>
          </template>
        </el-table-column>
      </el-table>

      <el-pagination
        v-if="total > 0"
        style="margin-top: 16px; justify-content: flex-end"
        :current-page="page"
        :page-size="pageSize"
        :total="total"
        layout="total, prev, pager, next"
        @current-change="(p: number) => { page = p; load() }"
      />
    </el-card>

    <el-dialog v-model="dialogVisible" :title="editingId ? t('prices.edit') : t('prices.add')" width="600px" top="6vh">
      <el-form :model="form" label-position="top">
        <el-form-item :label="t('common.model')">
          <el-input v-model="form.model" placeholder="gpt-4o" :disabled="!!editingId" />
        </el-form-item>
        <PricingEditor ref="editor" :form="form" />
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="saving" @click="handleSave">{{ t('common.save') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { modelPricesApi, type ModelPrice, type PricingForm, type UnpricedReport } from '@/api/model_prices'
import PricingEditor from '@/components/PricingEditor.vue'
import { useAuthStore } from '@/stores/auth'
import { useI18n } from '@/i18n'
import { ElMessage } from 'element-plus'
import { WarningFilled, Search } from '@element-plus/icons-vue'

const { t } = useI18n()
const auth = useAuthStore()

const items = ref<ModelPrice[]>([])
const loading = ref(false)
const total = ref(0)
const page = ref(1)
const pageSize = 50
const searchQ = ref('')
const filterActive = ref<boolean | null>(null)
let searchTimer: ReturnType<typeof setTimeout> | undefined

const importInput = ref<HTMLInputElement | null>(null)
const dialogVisible = ref(false)
const saving = ref(false)
const editingId = ref<number | null>(null)
const editor = ref<InstanceType<typeof PricingEditor> | null>(null)
const unpricedModels = ref<UnpricedReport['items']>([])
const report = ref<UnpricedReport>({
  items: [],
  totals: { models_total: 0, models_complete: 0, complete_ratio: 1, spend_total_7d: 0, spend_complete_ratio: 1 },
})

// Columns with no non-zero value on the current page stay hidden.
const hasCacheWrite = computed(() => items.value.some(r => Number(r.cache_write_price || 0) > 0))
const hasRequest = computed(() => items.value.some(r => Number(r.request_price || 0) > 0))

const emptyForm = (): PricingForm => ({
  model: '', prompt_price: 0, completion_price: 0, cached_price: 0, cache_write_price: null,
  request_price: 0, tiers: [], time_windows: [],
})
const form = ref<PricingForm>(emptyForm())

function bucketLabel(bucket: string) {
  if (bucket === 'price') return t('prices.missing_price')
  return bucket
}

function fmt(value: number | null | undefined) {
  return Number(value ?? 0).toLocaleString(undefined, { maximumFractionDigits: 6 })
}

function fromRow(row: ModelPrice): PricingForm {
  return {
    model: row.model,
    prompt_price: row.prompt_price,
    completion_price: row.completion_price,
    cached_price: row.cached_price,
    cache_write_price: row.cache_write_price,
    request_price: row.request_price,
    tiers: (row.tiers?.bands || []).map(band => ({ ...band })),
    time_windows: (row.time_windows || []).map(w => ({ ...w })),
  }
}

async function load() {
  loading.value = true
  try {
    const res = await modelPricesApi.list(page.value, pageSize, searchQ.value || undefined,
      filterActive.value !== null ? filterActive.value : undefined)
    items.value = res.items
    total.value = res.total
  } catch {
    ElMessage.error(t('prices.loadFailed'))
  } finally {
    loading.value = false
  }
}

function onSearch() {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => { page.value = 1; load() }, 300)
}

function onFilter() {
  page.value = 1
  load()
}

async function loadUnpriced() {
  try {
    report.value = await modelPricesApi.unpriced()
    unpricedModels.value = report.value.items
  } catch { /* silent */ }
}

function quickAdd(model: string) {
  editingId.value = null
  form.value = { ...emptyForm(), model }
  dialogVisible.value = true
}

function openCreate() {
  editingId.value = null
  form.value = emptyForm()
  dialogVisible.value = true
}

function openEdit(row: ModelPrice) {
  editingId.value = row.id
  form.value = fromRow(row)
  dialogVisible.value = true
}

async function handleSave() {
  saving.value = true
  try {
    const payload = editor.value!.payload()
    if (editingId.value) {
      await modelPricesApi.update(editingId.value, payload)
    } else {
      await modelPricesApi.create(payload)
    }
    dialogVisible.value = false
    ElMessage.success(t('common.saved'))
    await load()
    await loadUnpriced()
  } catch {
    ElMessage.error(t('common.saveFailed'))
  } finally {
    saving.value = false
  }
}

async function handleDelete(id: number) {
  try {
    await modelPricesApi.remove(id)
    ElMessage.success(t('common.deleted'))
    await load()
    await loadUnpriced()
  } catch {
    ElMessage.error(t('common.deleteFailed'))
  }
}

async function toggleActive(row: ModelPrice) {
  try {
    await modelPricesApi.update(row.id, { is_active: row.is_active })
  } catch {
    row.is_active = !row.is_active
    ElMessage.error(t('common.updateFailed'))
  }
}

async function exportPrices() {
  try {
    const rows = await modelPricesApi.exportAll()
    const blob = new Blob([JSON.stringify(rows, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = 'five-api-model-prices.json'
    link.click()
    URL.revokeObjectURL(url)
  } catch {
    ElMessage.error(t('prices.loadFailed'))
  }
}

function pickImport() {
  importInput.value?.click()
}

async function importPrices(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  try {
    const parsed = JSON.parse(await file.text())
    const items = Array.isArray(parsed) ? parsed : parsed.items
    if (!Array.isArray(items) || !items.length) throw new Error('empty')
    const result = await modelPricesApi.bulk(items)
    ElMessage.success(t('prices.imported', result))
    await load()
    await loadUnpriced()
  } catch (error: any) {
    const detail = error?.response?.data?.detail
    ElMessage.error(typeof detail === 'string' ? detail : t('prices.importFailed'))
  }
}

onMounted(() => { load(); loadUnpriced() })
</script>

<style scoped>
.filter-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
  flex-wrap: wrap;
  padding: 12px;
  background: var(--fa-bg);
  border: 1px solid var(--fa-border);
  border-radius: 14px;
}
.result-count {
  font-size: 12px;
  color: var(--fa-text-3);
}
.unpriced-list { display: flex; flex-direction: column; gap: 8px; }
.unpriced-item { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 6px 0; border-bottom: 1px solid var(--fa-border); }
.unpriced-item:last-child { border-bottom: none; }
.unpriced-model { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.unpriced-channels { display: flex; gap: 4px; flex-wrap: wrap; }
.unpriced-usage { font-size: 12px; color: #f59e0b; }
.channel-tag { font-size: 11px; color: var(--fa-text-3); background: var(--fa-soft); padding: 1px 6px; border-radius: 3px; }
</style>
