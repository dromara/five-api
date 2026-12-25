<template>
  <div class="model-hub">
    <div class="page-header"><div><h3>{{ t('nav.models') }}</h3><p>{{ t('models.subtitle') }}</p></div><el-button :loading="loading" @click="load">{{ t('settlements.refresh') }}</el-button></div>
    <div class="hub-summary">
      <div><strong>{{ items.length }}</strong><span>{{ t('models.total') }}</span></div>
      <div><strong>{{ items.filter(m => m.has_pricing).length }}</strong><span>{{ t('models.priced') }}</span></div>
      <div><strong>{{ items.filter(m => m.health === 'healthy').length }}</strong><span>{{ t('probe.healthy') }}</span></div>
    </div>
    <div class="hub-toolbar">
      <el-input v-model="search" :placeholder="t('models.search')" clearable class="model-search" />
      <el-select v-model="health" class="health-filter" :placeholder="t('common.all')"><el-option :label="t('common.all')" value="" /><el-option v-for="state in states" :key="state" :value="state" :label="healthLabel(state)" /></el-select>
      <span class="price-unit">{{ t('models.priceUnit') }}</span>
    </div>
    <el-skeleton v-if="loading && !items.length" :rows="6" animated />
    <div v-else-if="filtered.length" class="model-grid">
      <el-card v-for="model in filtered" :key="model.model" shadow="hover" class="model-card">
        <div class="model-heading">
          <div class="model-brand" :class="{ claude: model.model.includes('claude') }">{{ model.model.includes('claude') ? 'C' : model.model.startsWith('gpt') ? 'G' : 'M' }}</div>
          <div class="model-identity"><el-tooltip :content="model.model"><h4>{{ model.model }}</h4></el-tooltip><span>{{ model.providers.join(' · ') }} · {{ t('models.channelCount', { n: model.channel_count }) }}</span></div>
          <el-tag :type="model.health === 'healthy' ? 'success' : model.health === 'unavailable' ? 'danger' : 'info'" size="small">{{ healthLabel(model.health) }}</el-tag>
        </div>
        <div v-if="model.has_pricing" class="model-prices">
          <div><span>{{ t('logs.input') }}</span><strong>${{ price(model, 'prompt') }}</strong></div>
          <div><span>{{ t('logs.output') }}</span><strong>${{ price(model, 'completion') }}</strong></div>
          <div><span>{{ t('logs.cache') }}</span><strong>${{ price(model, 'cached') }}</strong></div>
        </div>
        <el-alert v-else :title="t('models.priceMissing')" type="warning" :closable="false" show-icon class="missing-price" />
        <ul v-if="model.pricing_varies" class="channel-prices">
          <li v-for="channel in model.channels" :key="channel.id">
            <span class="channel-name">{{ channel.name }}<template v-if="channel.pricing_source === 'channel'"> · {{ t('models.fixedPrice') }}</template><template v-else-if="channel.price_multiplier !== 1"> · ×{{ channel.price_multiplier }}</template></span>
            <span>{{ channel.pricing ? `$${format(channel.pricing.prompt)} / $${format(channel.pricing.completion)}` : '—' }}</span>
          </li>
        </ul>
        <div class="model-meta"><span v-if="requestPrice(model)">{{ t('prices.request') }} ${{ price(model, 'request') }}</span><span v-else>{{ t('models.effectivePrices') }}</span><el-tag v-if="model.pricing_varies" type="info" size="small">{{ t('models.varies') }}</el-tag></div>
        <div class="model-actions">
          <span class="channel-protocols">{{ protocolText(model) }}</span>
          <el-button text type="primary" size="small" @click="$router.push({ path: '/model-quality', query: { model: model.model } })">{{ t('models.viewQuality') }}</el-button>
        </div>
      </el-card>
    </div>
    <el-empty v-else :description="t('models.noResults')" />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { modelsApi } from '@/api/models'
import { useI18n } from '@/i18n'
const { t } = useI18n()
const items = ref<any[]>([]), loading = ref(false)
const search = ref(''), health = ref('')
const states = ['healthy', 'unavailable', 'unknown'] as const
const healthLabel = (state: typeof states[number]) => t(`probe.${state}`)
const filtered = computed(() => items.value.filter(model => model.model.toLowerCase().includes(search.value.toLowerCase()) && (!health.value || model.health === health.value)))
function format(value: number) { return Number(value).toLocaleString(undefined, { maximumFractionDigits: 6 }) }
function price(model: any, name: string) {
  const values: number[] = model.channels.filter((c: any) => c.pricing).map((c: any) => Number(c.pricing[name] || 0))
  if (!values.length) return '—'
  const low = Math.min(...values), high = Math.max(...values)
  return low === high ? format(low) : format(low) + '–' + format(high)
}
function requestPrice(model: any) { return model.channels.some((c: any) => c.pricing?.request > 0) }
const protocolText = (model: any) => (model.providers as string[]).map(name => t(name === 'anthropic' ? 'channels.anthropic' : 'channels.openai')).join(' · ')
async function load() {
  loading.value = true
  try {
    items.value = (await modelsApi.list()).items
  } catch { ElMessage.error(t('models.loadFailed')) } finally { loading.value = false }
}
onMounted(load)
</script>

<style scoped>
.model-hub { max-width: 1480px; margin: 0 auto; }
.hub-summary { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin-bottom: 16px; }
.hub-summary div { display: flex; flex-direction: column; gap: 6px; padding: 16px 18px; background: var(--fa-bg); border: 1px solid var(--fa-border); border-radius: 14px; box-shadow: var(--fa-shadow); }
.hub-summary strong { font-size: 26px; font-weight: 650; letter-spacing: -0.03em; color: var(--fa-text); }
.hub-summary span, .price-unit, .model-meta { color: var(--fa-text-3); font-size: 12px; }
.hub-toolbar { display: flex; gap: 12px; align-items: center; margin-bottom: 18px; flex-wrap: wrap; padding: 12px; background: var(--fa-bg); border: 1px solid var(--fa-border); border-radius: 14px; }
.model-search { width: 280px; } .health-filter { width: 150px; } .price-unit { margin-left: auto; }
.model-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 14px; }
.model-card { border-radius: 14px; } .model-card :deep(.el-card__body) { padding: 18px; }
.model-heading { display: flex; align-items: center; gap: 12px; min-width: 0; }
.model-brand { flex-shrink: 0; display: grid; place-items: center; width: 40px; height: 40px; background: #eff6ff; color: #2563eb; border-radius: 12px; font-size: 16px; font-weight: 650; }
.model-brand.claude { background: #fff7ed; color: #c2410c; }
.model-identity { flex: 1; min-width: 0; }
h4 { margin: 0 0 6px; font-size: 14px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.model-identity span { font-size: 12px; color: var(--fa-text-3); }
.model-prices { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin: 18px 0 14px; padding: 12px; background: var(--fa-soft); border-radius: 12px; }
.model-prices span { display: block; margin-bottom: 6px; color: var(--fa-text-3); font-size: 12px; }
.model-prices strong { font-size: 15px; font-weight: 650; color: var(--fa-text); font-variant-numeric: tabular-nums; }
.model-meta { display: flex; align-items: center; justify-content: space-between; min-height: 24px; }
.model-actions { display: flex; justify-content: space-between; align-items: center; border-top: 1px solid var(--fa-border); padding-top: 10px; margin-top: 14px; }
.channel-protocols { font-size: 12px; color: var(--fa-text-3); }
.missing-price { margin: 20px 0 14px; }
.channel-prices { list-style: none; margin: 0 0 12px; padding: 8px 10px; background: var(--fa-soft); border-radius: 6px; font-size: 12px; }
.channel-prices li { display: flex; justify-content: space-between; gap: 8px; padding: 2px 0; color: var(--fa-text-2); }
.channel-prices .channel-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--fa-text-3); }
@media (max-width: 600px) { .hub-summary { grid-template-columns: 1fr; } .hub-summary strong { font-size: 22px; } .model-search { width: 100%; } .price-unit { margin-left: 0; } .model-grid { grid-template-columns: minmax(0, 1fr); } }
</style>
